// Asking to join (src/signup.js): the front page's form, the administrator's Approve (the same one-use invite and /join
// as deploy.sh invite) and Decline, the limits on the form, and the same answer whoever asks.
import {test, before, after, beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn} from './harness.mjs';
import {PER_IP, PER_HOUR, MAX_OPEN} from '../src/signup.js';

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
  c('/join/ask', {method: 'POST', form, headers: {'CF-Connecting-IP': ip}});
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
  assert.match(r.data, /href="\/signin"/);
  assert.match(r.data, /width=device-width/);
  const signed = await jo('/');
  assert.equal(signed.status, 302);
  assert.equal(signed.headers.get('Location'), '/m/');
  assert.equal((await c('/signin')).status, 200);
  assert.match((await c("/signin")).data, /href="\/">Create an account/);
  assert.equal((await c('/link')).status, 302);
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
  // an address that can sign in already (an account, or one in INVITES) waits for no one: nothing is kept
  assert.equal((await rows()).filter(r => r.email === 'jo@example.com').length, 0);
  // JSON too: only {ok}
  const j = await env.client()('/join/ask', {method: 'POST', json: {name: 'Pat', email: 'boss@example.com'}, headers: {'CF-Connecting-IP': '198.51.100.7'}});
  assert.deepEqual(j.data, {ok: true});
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

test('Approve: a one-use invite (the same /join as deploy.sh invite), emailed when mail is set up; the account has no address on it', async () => {
  await askAs({name: 'Riya', email: 'riya@example.com'});
  const req = await open('riya@example.com');
  const r = await answer(boss, 'approve', req.id);
  assert.equal(r.status, 200);
  assert.equal(r.data.name, 'Riya');
  assert.equal(r.data.mailed, true);  // (DEV: the outbox stands in for the mail service)
  assert.ok(!r.data.requests.some(j => j.id === req.id));
  const link = new URL(r.data.link);
  assert.equal(link.pathname, '/join');
  const code = link.searchParams.get('c');
  const mail = await env.db.prepare('SELECT link FROM outbox WHERE email = ? ORDER BY id DESC').bind('riya@example.com').first();
  assert.equal(mail.link, r.data.link);
  // kept: the invite (hash only, her name as its label, no address), the answer, the log
  const inv = await env.db.prepare('SELECT * FROM invites WHERE label = ?').bind('Riya').first();
  assert.equal(inv.email, null);
  assert.equal(inv.user_id, null);
  assert.ok(inv.expires - inv.created === 14 * 86400);
  assert.doesNotMatch(JSON.stringify(inv), new RegExp(code));
  const done = await env.db.prepare('SELECT status, invite FROM join_requests WHERE id = ?').bind(req.id).first();
  assert.deepEqual({...done}, {status: 'approved', invite: inv.hash});
  const log = await env.db.prepare("SELECT action, detail FROM admin_log WHERE target = ?").bind(req.id).all();
  assert.deepEqual(log.results.map(l => [l.action, JSON.parse(l.detail).name]), [['approve', 'Riya']]);
  // answered twice: no second invite
  assert.equal((await answer(boss, 'approve', req.id)).status, 404);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM invites WHERE label = ?').bind('Riya').first()).n, 1);
  // she joins with it, once
  const riya = env.client();
  assert.match((await riya(link.pathname + link.search)).data, /You're invited/);
  const j = await riya('/join', {method: 'POST', form: {c: code, name: 'Riya'}});
  assert.equal(j.status, 303);
  assert.equal(j.headers.get('Location'), '/link');
  const acct = (await riya('/api/me')).data;
  assert.equal(acct.name, 'Riya');
  assert.equal(acct.email, null);  // (an address typed on the form is never verified: it never names an account)
  assert.equal((await env.client()('/join', {method: 'POST', form: {c: code}})).status, 400);
});

test("Approve for an address that has an account: a new account, never a way into that one", async () => {
  await env.db.prepare("DELETE FROM join_requests WHERE email = 'jo@example.com'").run();
  // (asking with an account's address keeps nothing now; a request made before that account existed still can be open)
  await askAs({name: 'Not Jo', email: 'jo@example.com'});
  assert.equal(await open('jo@example.com'), null);
  await env.db.prepare("INSERT INTO join_requests (id, name, email, created) VALUES ('0123456789abcdef0123456789abcdef', 'Not Jo', 'jo@example.com', ?)")
    .bind(Math.floor(Date.now() / 1000)).run();
  const r = await answer(boss, 'approve', (await open('jo@example.com')).id);
  const c = env.client(), code = new URL(r.data.link).searchParams.get('c');
  assert.equal((await c('/join', {method: 'POST', form: {c: code}})).status, 303);
  const joId = (await env.db.prepare("SELECT id FROM users WHERE email = 'jo@example.com'").first()).id;
  const me = (await c('/api/me')).data;
  assert.notEqual(me.email, 'jo@example.com');
  assert.equal((await env.db.prepare('SELECT count(*) n FROM sessions WHERE user_id = ? AND kind = ?').bind(joId, 'web').first()).n, 1);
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
