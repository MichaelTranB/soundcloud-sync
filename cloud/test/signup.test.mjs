// Asking to join (src/signup.js): the front page's form, the administrator's Approve (lets them in: no link; with no
// password, the first sign-in creates one) and Decline, the limits on the form, and the same answer whoever asks.
import {test, before, after, beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {start, signIn, connectMac} from './harness.mjs';
import {PER_IP, PER_HOUR, MAX_OPEN} from '../src/signup.js';
import {hashPw, CLAIM_BEFORE} from '../src/password.js';

let env, boss, jo;
before(async () => {
  env = await start({INVITE_ONLY: '1', INVITES: 'boss@example.com, jo@example.com', ADMIN_EMAIL: 'boss@example.com'});
  boss = await signIn(env, 'boss@example.com');
  jo = await signIn(env, 'jo@example.com');
});
after(() => env.stop());
beforeEach(() => env.db.prepare("DELETE FROM throttle WHERE key LIKE 'join:%'").run());

let ipN = 0;
const askAs = (form, ip = `203.0.113.${++ipN % 250}`, c = env.client()) =>
  c('/join/ask', {method: 'POST', form: {password: 'their-pass-1', ...form}, headers: {'CF-Connecting-IP': ip}});
const rows = () => env.db.prepare('SELECT * FROM join_requests ORDER BY created, rowid').all().then(r => r.results);
const open = async email => env.db.prepare("SELECT * FROM join_requests WHERE email = ? AND status = 'open'").bind(email).first();
const answer = (who, op, id) => who('/api/admin/request', {method: 'POST', json: {op, id}});

test('the front page: the form, and Sign in; signed in already, straight to the songs; the old paths still there', async () => {
  const c = env.client(), r = await c('/');
  assert.equal(r.status, 200);
  assert.match(r.data, /action="\/join\/ask"/);
  assert.match(r.data, /name="name"[^>]*required/);
  assert.match(r.data, /type="email" name="email"[^>]*required/);
  assert.match(r.data, /<button>Create account<\/button>/);
  assert.match(r.data, /type="password" name="password"[^>]*required/);
  assert.match(r.data, /href="\/signin\?next=\/get"/);  // (let in, the same link takes them on: sign in, then the setup steps)
  assert.match(r.data, /width=device-width/);
  const signed = await jo('/');
  assert.equal(signed.status, 302);
  assert.equal(signed.headers.get('Location'), '/m/');
  assert.equal((await c('/signin')).status, 200);
  assert.match((await c("/signin")).data, /href="\/">Create an account/);
  assert.equal((await c('/link')).status, 302);
  const back = await c('/join/ask', {redirect: 'manual'});  // (the asked page opened again, or reloaded from the address bar)
  assert.equal(back.status, 302);
  assert.equal(back.headers.get('Location'), '/');
  assert.equal((await c('/m/api/songs')).status, 401);
  assert.equal((await jo('/m/api/songs')).status, 200);
});

test('a request is kept for the administrator; no account, no invite, nothing else', async () => {
  const users = (await env.db.prepare('SELECT count(*) n FROM users').first()).n;
  const invites = (await env.db.prepare('SELECT count(*) n FROM invites').first()).n;
  const r = await askAs({name: '  Sam  Lee ', email: ' Sam@Example.com '});
  assert.equal(r.status, 200);
  assert.match(r.data, /Thanks, Sam Lee\./);
  const row = await open('sam@example.com');
  assert.equal(row.name, 'Sam Lee');
  assert.match(row.id, /^[0-9a-f]{32}$/);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM users').first()).n, users);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites').first()).n, invites);
});

test('the same answer whether the address has an account, asked already or is new; one request an address', async () => {
  const a = await askAs({name: 'Pat', email: 'jo@example.com'});        // (an account's address)
  const b = await askAs({name: 'Pat', email: 'pat-new@example.com'});   // (new)
  const c = await askAs({name: 'Pat', email: 'pat-new@example.com'});   // (asked again)
  assert.deepEqual([a.status, b.status, c.status], [200, 200, 200]);
  assert.equal(a.data, b.data);
  assert.equal(b.data, c.data);
  assert.equal((await rows()).filter(r => r.email === 'pat-new@example.com').length, 1);
  // (an account with no password yet: kept, shown as an existing account; Approve never sets it)
  assert.equal((await rows()).filter(r => r.email === 'jo@example.com').length, 1);
  await env.db.prepare("DELETE FROM join_requests WHERE email = 'jo@example.com'").run();
  // JSON too: only {ok}
  const j = await env.client()('/join/ask', {method: 'POST', json: {name: 'Pat', email: 'boss@example.com', password: 'their-pass-1'}, headers: {'CF-Connecting-IP': '198.51.100.7'}});
  assert.deepEqual(j.data, {ok: true});
  // never without a password: one could be claimed by whoever signs in first
  for (const form of [{name: 'Pat', email: 'nopw@example.com'}, {name: 'Pat', email: 'nopw@example.com', password: ''}]) {
    const n = await env.client()('/join/ask', {method: 'POST', json: form, headers: {'CF-Connecting-IP': '198.51.100.8'}});
    assert.deepEqual([n.status, n.data.error], [400, form.password === '' ? n.data.error : 'Pick a password.']);
  }
  assert.equal((await rows()).filter(r => r.email === 'nopw@example.com').length, 0);
});

test('the form refuses a bad address, no name, a body too big and another site', async () => {
  const bad = await askAs({name: 'Al', email: 'not-an-address'});
  assert.equal(bad.status, 400);
  assert.match(bad.data, /doesn&#39;t look right/);
  assert.match(bad.data, /value="Al"/);  // (what was typed stays)
  assert.equal((await askAs({name: '   ', email: 'al@example.com'})).status, 400);
  assert.equal((await askAs({name: 'Al', email: 'a'.repeat(250) + '@example.com'})).status, 400);
  assert.equal((await askAs({name: 'Al', email: 'al@example.com', pad: 'x'.repeat(3000)})).status, 413);
  const evil = await env.client()('/join/ask', {method: 'POST', form: {name: 'Al', email: 'al@example.com'}, headers: {Origin: 'https://evil.test'}});
  assert.equal(evil.status, 403);
  assert.equal(await open('al@example.com'), null);
  // a long name is cut to 40, never refused
  await askAs({name: 'N'.repeat(300), email: 'long@example.com'});
  assert.equal((await open('long@example.com')).name.length, 40);
});

test('only the administrator sees and answers requests; everyone else 403 and nothing changes', async () => {
  await askAs({name: 'Kim', email: 'kim@example.com'});
  const kim = await open('kim@example.com');
  const me = (await boss('/api/me')).data;
  assert.ok(me.joins.some(j => j.id === kim.id && j.name === 'Kim' && j.email === 'kim@example.com'));
  const page = (await boss('/link')).data;
  assert.match(page, /Asking to join/);
  assert.match(page, new RegExp(`data-join="approve" data-id="${kim.id}">Approve`));
  assert.match(page, new RegExp(`data-join="decline" data-id="${kim.id}">Decline`));
  assert.ok((await boss('/api/admin/requests')).data.requests.some(j => j.id === kim.id));
  // anyone else
  assert.equal((await jo('/api/me')).data.joins, undefined);
  assert.doesNotMatch((await jo('/link')).data, /Asking to join/);
  assert.equal((await jo('/api/admin/requests')).status, 403);
  for (const op of ['approve', 'decline']) {
    const r = await answer(jo, op, kim.id);
    assert.equal(r.status, 403);
    assert.equal(r.data.error, 'Only the administrator can do that.');
  }
  assert.equal((await env.client()('/api/admin/request', {method: 'POST', json: {op: 'approve', id: kim.id}})).status, 401);
  assert.equal((await open('kim@example.com')).status, 'open');
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites WHERE label = ?').bind('Kim').first()).n, 0);
  assert.equal((await answer(boss, 'other', kim.id)).status, 400);
  assert.equal((await answer(boss, 'approve', 'nope')).status, 400);
});

test('the Mac\'s Admin panel answers them too: the administrator\'s Mac only', async () => {
  await askAs({name: 'Lou', email: 'lou@example.com'});
  await askAs({name: 'Max', email: 'max@example.com'});
  const lou = await open('lou@example.com'), max = await open('max@example.com');
  const mine = await connectMac(env, boss), theirs = await connectMac(env, jo);
  const say = (mac, op, id) => mac('/api/mac/admin/request', {method: 'POST', json: {op, id}});
  assert.equal((await theirs('/api/mac/admin/requests')).status, 403);
  for (const op of ['approve', 'decline']) assert.equal((await say(theirs, op, lou.id)).status, 403);
  assert.equal((await env.client()('/api/mac/admin/requests')).status, 401);
  assert.equal((await open('lou@example.com')).status, 'open');
  const list = (await mine('/api/mac/admin/requests')).data.requests;
  assert.ok(list.some(j => j.id === lou.id && j.name === 'Lou' && j.email === 'lou@example.com' && !('pw' in j)));
  const yes = await say(mine, 'approve', lou.id);
  assert.equal(yes.status, 200);
  assert.equal(yes.data.name, 'Lou');
  assert.ok(!yes.data.requests.some(j => j.id === lou.id));
  const lous = env.client();  // (let in: the email and password they asked with)
  assert.equal((await lous('/auth/password', {method: 'POST', form: {email: 'lou@example.com', password: 'their-pass-1', next: '/get'}, redirect: 'manual'})).headers.get('Location'), '/get');
  assert.match((await lous('/get')).data, /Set up The Crate/);
  assert.equal((await say(mine, 'decline', max.id)).status, 200);
  assert.equal(await open('max@example.com'), null);
});

test('Invite a friend on every account\'s page: the front page\'s link, shared or copied; it lets no one in', async () => {
  const html = (await jo('/link')).data;
  assert.match(html, /<button class="btn" id="invite" type="button">Invite a friend<\/button>/);
  assert.match((await boss('/link')).data, /id="invite"/);
  const js = html.match(/\$\('invite'\)\.onclick = [\s\S]*?\n    \};/)[0];
  const press = async nav => {
    const b = {textContent: 'Invite a friend'};
    vm.runInNewContext(js, {$: () => b, location: {origin: 'https://crate.test'}, navigator: nav, setTimeout: () => 0, clearTimeout: () => {}});
    await b.onclick();
    return b.textContent;
  };
  let shared = [], copied = [];
  const clipboard = {writeText: async t => { copied.push(t); }}, err = name => async () => { throw Object.assign(new Error('no'), {name}); };
  assert.equal(await press({share: async o => { shared.push(o.url); }, maxTouchPoints: 5, clipboard}), 'Invite a friend');
  assert.deepEqual([shared, copied], [['https://crate.test/'], []]);
  assert.equal(await press({share: err('AbortError'), maxTouchPoints: 5, clipboard}), 'Invite a friend');  // (closed: nothing)
  assert.deepEqual(copied, []);
  assert.equal(await press({share: err('NotAllowedError'), maxTouchPoints: 5, clipboard}), 'Copied');
  assert.equal(await press({share: async o => { shared.push(o.url); }, maxTouchPoints: 0, clipboard}), 'Copied');  // (a Mac: copied)
  assert.deepEqual([shared.length, copied], [1, ['https://crate.test/', 'https://crate.test/']]);
  assert.equal(await press({maxTouchPoints: 0, clipboard: {writeText: err('NotAllowedError')}}), 'https://crate.test/');
});

test('a name or address with markup shows as text, on the thanks page and the administrator\'s; another site can\'t answer', async () => {
  const name = '<img src=x onerror=alert(1)>"\'', email = "o'brien&co@example.com";
  const r = await askAs({name, email});
  assert.equal(r.status, 200);
  assert.doesNotMatch(r.data, /<img src=x/);
  const row = await open(email);
  assert.ok(row);
  const page = (await boss('/link')).data;
  assert.doesNotMatch(page, /<img src=x/);
  assert.match(page, /&lt;img src=x onerror=alert\(1\)&gt;&quot;&#39;/);
  assert.match(page, /o&#39;brien&amp;co@example\.com/);
  for (const op of ['approve', 'decline'])
    assert.equal((await boss('/api/admin/request', {method: 'POST', json: {op, id: row.id}, headers: {Origin: 'https://evil.test'}})).status, 403);
  assert.equal((await open(email)).status, 'open');
  assert.equal((await answer(boss, 'decline', row.id)).status, 200);
});

const pwIn = (c, form) => c('/auth/password', {method: 'POST', json: form, headers: {'CF-Connecting-IP': `198.51.100.${++ipN % 250}`}});

// (a request from before the form asked for a password, approved with a /join invite: Alex's, Dec 20)
let legacyN = 0;
async function legacy(email, name, {created = CLAIM_BEFORE - 50000, invite = 'unused', decided} = {}) {
  const t = Math.floor(Date.now() / 1000), n = ++legacyN, hash = invite ? `${'h'.repeat(40)}${String(n).padStart(3, '0')}` : null;
  const id = (n + 1000).toString(16).padStart(32, 'a');
  if (invite) await env.db.prepare("INSERT INTO invites (hash, label, created, expires, user_id) VALUES (?, ?, ?, ?, ?)")
    .bind(hash, name, t, t + 14 * 86400, invite === 'used' ? '00000000000000000000000000000abc' : null).run();
  await env.db.prepare("INSERT INTO join_requests (id, name, email, created, status, decided, invite) VALUES (?, ?, ?, ?, 'approved', ?, ?)")
    .bind(id, name, email, created, decided ?? t - 30, hash).run();
  return {id, hash, t};
}

test('Approve lets them in with their own password: no link anywhere, "You\'re in" emailed, nothing left to claim', async () => {
  await askAs({name: 'Riya', email: 'riya@example.com', password: 'riya-secret-1'});
  const req = await open('riya@example.com');
  const invites = (await env.db.prepare('SELECT count(*) n FROM invites').first()).n;
  // (before Approve: the usual sign-in says she's waiting, not a wrong password)
  const early = await pwIn(env.client(), {email: 'riya@example.com', password: 'riya-secret-1'});
  assert.deepEqual([early.status, early.data.error], [403, 'Waiting for Michael to approve you.']);
  const r = await answer(boss, 'approve', req.id);
  assert.equal(r.status, 200);
  assert.deepEqual([r.data.name, r.data.in, r.data.account, r.data.mailed], ['Riya', true, true, true]);  // (DEV: the outbox)
  assert.ok(!r.data.requests.some(j => j.id === req.id));
  assert.equal('link' in r.data, false);
  assert.doesNotMatch(JSON.stringify(r.data), /\/join\?c=|https?:/);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites').first()).n, invites);  // (no invite made)
  const mail = await env.db.prepare('SELECT link FROM outbox WHERE email = ? ORDER BY id DESC').bind('riya@example.com').first();
  assert.equal(mail.link, 'https://crate.test/signin?next=/get');  // (then Download for Mac)
  const done = await env.db.prepare('SELECT status, invite, pw FROM join_requests WHERE id = ?').bind(req.id).first();
  assert.deepEqual({...done}, {status: 'joined', invite: null, pw: null});
  const log = await env.db.prepare("SELECT action, detail FROM admin_log WHERE target = ?").bind(req.id).all();
  assert.deepEqual(log.results.map(l => [l.action, JSON.parse(l.detail).name]), [['approve', 'Riya']]);
  assert.equal((await answer(boss, 'approve', req.id)).status, 404);
  assert.doesNotMatch((await boss('/link')).data, /Send link|\/join\?c=/);
  const riya = env.client();
  assert.equal((await pwIn(riya, {email: 'riya@example.com', password: 'riya-secret-1'})).status, 200);
  assert.equal((await riya('/api/me')).data.email, 'riya@example.com');
  // (the account deleted later: its address is never claimable from this approval)
  await env.db.prepare("UPDATE users SET email = 'gone@example.com' WHERE email = 'riya@example.com'").run();
  const take = await pwIn(env.client(), {email: 'riya@example.com', password: 'take-over-1', confirm: 'take-over-1', create: true});
  assert.equal(take.status, 401);
  assert.equal(await env.db.prepare("SELECT 1 FROM users WHERE email = 'riya@example.com'").first(), null);
});

test('an approval from before (no password, a /join invite unused): the first sign-in creates the password, once, and the old link stops', async () => {
  const {hash, t} = await legacy('alex-old@example.com', 'Alex');
  const c = env.client();
  const ask = await pwIn(c, {email: 'alex-old@example.com', password: 'whatever-1'});
  assert.deepEqual([ask.status, ask.data], [409, {error: 'Create your password.', create: true}]);
  assert.equal(await env.db.prepare("SELECT 1 FROM users WHERE email = 'alex-old@example.com'").first(), null);
  assert.equal((await pwIn(c, {email: 'alex-old@example.com', password: 'short', confirm: 'short', create: true})).status, 400);
  const typo = await pwIn(c, {email: 'alex-old@example.com', password: 'alex-secret-1', confirm: 'alex-secret-2', create: true});
  assert.deepEqual([typo.status, typo.data.error], [400, 'Those passwords don\'t match.']);
  assert.equal((await pwIn(c, {email: 'alex-old@example.com', password: 'alex-secret-1', confirm: 'alex-secret-1', create: true})).status, 200);
  assert.deepEqual([(await c('/api/me')).data.email, (await c('/api/me')).data.name], ['alex-old@example.com', 'Alex']);
  assert.ok((await env.db.prepare('SELECT expires FROM invites WHERE hash = ?').bind(hash).first()).expires <= t + 1);
  assert.equal((await env.db.prepare("SELECT status FROM join_requests WHERE email = 'alex-old@example.com'").first()).status, 'joined');
  // a second claim fails: the password stays his, and a different one is just wrong
  assert.equal((await pwIn(env.client(), {email: 'alex-old@example.com', password: 'take-over-1', confirm: 'take-over-1', create: true})).status, 401);
  assert.equal((await pwIn(env.client(), {email: 'alex-old@example.com', password: 'take-over-1'})).status, 401);
  assert.equal((await pwIn(env.client(), {email: 'alex-old@example.com', password: 'alex-secret-1'})).status, 200);
  // only this address's own approval counts
  assert.equal((await pwIn(env.client(), {email: 'not-alex@example.com', password: 'alex-secret-1', confirm: 'alex-secret-1', create: true})).status, 401);
});

test('only old approvals with an unused invite are claimable: never a new request, one with no invite, or a used one', async () => {
  await legacy('new-row@example.com', 'New', {created: CLAIM_BEFORE});
  await legacy('no-inv@example.com', 'NoInv', {invite: null});
  await legacy('used-inv@example.com', 'Used', {invite: 'used'});
  await legacy('stale@example.com', 'Stale', {decided: Math.floor(Date.now() / 1000) - 31 * 86400});
  for (const email of ['new-row@example.com', 'no-inv@example.com', 'used-inv@example.com', 'stale@example.com']) {
    const r = await pwIn(env.client(), {email, password: 'their-new-1', confirm: 'their-new-1', create: true});
    assert.equal(r.status, 401, email);
    assert.equal(await env.db.prepare('SELECT 1 FROM users WHERE email = ?').bind(email).first(), null, email);
  }
  // (an expired invite still counts: Alex's ran out on its own)
  const {hash} = await legacy('expired-inv@example.com', 'Exp');
  await env.db.prepare('UPDATE invites SET expires = 1 WHERE hash = ?').bind(hash).run();
  assert.equal((await pwIn(env.client(), {email: 'expired-inv@example.com', password: 'x'.repeat(9)})).status, 409);
});

test('failed claims count against the address: then Too many tries', async () => {
  await legacy('busy@example.com', 'Busy');
  let last;
  for (let i = 0; i < 12; i++) last = await pwIn(env.client(), {email: 'busy@example.com', password: 'abc-defg-1', confirm: 'nope-nope-1', create: true});
  assert.equal(last.status, 429);
});

test('the sign-in page form: Create your password for an approved address, then signed in', async () => {
  await legacy('web-person@example.com', 'Web Person');
  const c = env.client(), ip = {'CF-Connecting-IP': '198.51.100.250'};
  const p = await c('/auth/password', {method: 'POST', form: {email: 'web-person@example.com', password: 'first-try-1'}, headers: ip});
  assert.match(p.data, /<h1>Create your password<\/h1>/);
  assert.match(p.data, /name="create" value="1"/);
  assert.match(p.data, /name="confirm"/);
  assert.doesNotMatch(p.data, /<p class="warn"/);
  const s = await c('/auth/password', {method: 'POST', form: {email: 'web-person@example.com', password: 'web-secret-1', confirm: 'web-secret-1', create: '1'}, headers: ip});
  assert.equal(s.status, 303);
  assert.equal(s.headers.get('Location'), '/m/');
});

test('mail off: Approve still lets them in, nothing emailed; a mail service that fails: the same', async () => {
  for (const vars of [{DEV: '0'}, {DEV: '0', MAIL_MODE: 'brevo', BREVO_KEY: 'k', MAIL_FROM: 'crate@example.com'}]) {
    const e2 = await start({INVITE_ONLY: '1', ADMIN_EMAIL: 'boss@example.com', ...vars});
    try {
      const t = Math.floor(Date.now() / 1000);
      await e2.db.batch([
        e2.db.prepare("INSERT INTO users (id, email, pw, created) VALUES ('00000000000000000000000000000001', 'boss@example.com', ?, ?)")
          .bind(await hashPw('boss-secret-1'), t),
        e2.db.prepare("INSERT INTO join_requests (id, name, email, created) VALUES ('00000000000000000000000000000002', 'Off', 'off@example.com', ?)").bind(t)]);
      const admin = e2.client();
      assert.equal((await admin('/auth/password', {method: 'POST', json: {email: 'boss@example.com', password: 'boss-secret-1'}})).status, 200);
      const {status, data: r} = await answer(admin, 'approve', '00000000000000000000000000000002');
      assert.deepEqual([status, r.in, r.mailed, 'link' in r], [200, true, false, false]);
      if (vars.MAIL_MODE) assert.ok(e2.idp.calls.includes('https://api.brevo.com/v3/smtp/email'));
      assert.equal((await e2.db.prepare('SELECT status FROM join_requests WHERE id = ?').bind('00000000000000000000000000000002').first()).status, 'approved');
    } finally { await e2.stop(); }
  }
});

test("Approve for an address that has an account: nothing changed on it, no link, never a way into it", async () => {
  await env.db.prepare("DELETE FROM join_requests WHERE email = 'jo@example.com'").run();
  // (an account with no password yet: the request is kept, shown as an existing account)
  await askAs({name: 'Not Jo', email: 'jo@example.com'});
  const r = await answer(boss, 'approve', (await open('jo@example.com')).id);
  assert.deepEqual([r.data.existing, r.data.account, 'link' in r.data], [true, undefined, false]);
  const c = env.client();
  const take = await pwIn(c, {email: 'jo@example.com', password: 'take-over-1', confirm: 'take-over-1', create: true});
  assert.equal(take.status, 401);
  assert.equal((await env.db.prepare("SELECT pw FROM users WHERE email = 'jo@example.com'").first()).pw, null);
});

test('Decline: closed, no invite, gone from the list; then Approve finds it answered', async () => {
  await askAs({name: 'Spam', email: 'spam@example.com'});
  const req = await open('spam@example.com');
  const r = await answer(boss, 'decline', req.id);
  assert.equal(r.status, 200);
  assert.ok(!r.data.requests.some(j => j.id === req.id));
  assert.equal(r.data.link, undefined);
  assert.equal((await env.db.prepare('SELECT status FROM join_requests WHERE id = ?').bind(req.id).first()).status, 'declined');
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites WHERE label = ?').bind('Spam').first()).n, 0);
  assert.equal((await answer(boss, 'approve', req.id)).status, 404);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites WHERE label = ?').bind('Spam').first()).n, 0);
  const log = await env.db.prepare('SELECT action FROM admin_log WHERE target = ?').bind(req.id).all();
  assert.deepEqual(log.results.map(l => l.action), ['decline']);
  // declined, the address may ask again later
  assert.equal((await askAs({name: 'Spam', email: 'spam@example.com'})).status, 200);
  assert.equal((await open('spam@example.com')).status, 'open');
});

test(`rate limit: ${PER_IP} tries an hour from one address (bad ones count too), ${PER_HOUR} an hour in all`, async () => {
  const ip = '192.0.2.10';
  for (let i = 0; i < PER_IP; i++)
    assert.equal((await askAs({name: 'R', email: i ? `r${i}@example.com` : 'bad'}, ip)).status, i ? 200 : 400);
  const over = await askAs({name: 'R', email: 'r-last@example.com'}, ip);
  assert.equal(over.status, 429);
  assert.match(over.data, /Too many tries/);
  assert.equal(await open('r-last@example.com'), null);
  // (IPv6: one home network is one address)
  for (let i = 0; i < PER_IP; i++) await askAs({name: 'S', email: `s${i}@example.com`}, `2001:db8:5:6::${i + 1}`);
  assert.equal((await askAs({name: 'S', email: 's-last@example.com'}, '2001:db8:5:6::99')).status, 429);
  // another address is fine, until the whole hour's count is used
  assert.equal((await askAs({name: 'T', email: 't0@example.com'}, '192.0.2.11')).status, 200);
  const used = (await env.db.prepare("SELECT count(*) n FROM throttle WHERE key = 'join:all'").first()).n;
  for (let i = used; i < PER_HOUR; i++) await askAs({name: 'U', email: `u${i}@example.com`}, `198.18.${i}.1`);
  const all = await askAs({name: 'V', email: 'v@example.com'}, '198.19.0.1');
  assert.equal(all.status, 429);
  assert.equal(await open('v@example.com'), null);
});

test(`at most ${MAX_OPEN} waiting: past it the form says try tomorrow, and keeps nothing`, async () => {
  const n = (await env.db.prepare("SELECT count(*) n FROM join_requests WHERE status = 'open'").first()).n, t = Math.floor(Date.now() / 1000);
  for (let i = n; i < MAX_OPEN; i++)
    await env.db.prepare('INSERT INTO join_requests (id, name, email, created) VALUES (?, ?, ?, ?)')
      .bind(i.toString(16).padStart(32, '0'), 'Fill', `fill${i}@example.com`, t).run();
  const r = await askAs({name: 'W', email: 'w@example.com'});
  assert.equal(r.status, 429);
  assert.match(r.data, /Try again tomorrow/);
  assert.equal(await open('w@example.com'), null);
  assert.equal((await boss('/api/me')).data.joins.length, MAX_OPEN);
});
