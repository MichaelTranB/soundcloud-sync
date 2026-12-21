// Email and password (src/password.js): only a PBKDF2 hash kept, the same answer for an unknown address and a wrong
// password, the throttle, Create account waiting for Approve (every address), never setting an existing account's, the
// Mac signing in and waiting with its ticket, setting and changing the password, the administrator's reset link.
import {test, before, after, beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac} from './harness.mjs';
import {hashPw, checkPw, ITER, PER_EMAIL, WRONG, signIn as pwSignIn} from '../src/password.js';

let env, boss, bossMac;
before(async () => {
  env = await start({INVITE_ONLY: '1', INVITES: 'boss@example.com', ADMIN_EMAIL: 'boss@example.com'});
  boss = await signIn(env, 'boss@example.com');
  bossMac = await connectMac(env, boss);
});
after(() => env.stop());
beforeEach(() => env.db.prepare("DELETE FROM throttle WHERE key LIKE 'pw%' OR key LIKE 'join:%'").run());

let ipN = 0;
const ip = () => ({'CF-Connecting-IP': `198.51.100.${++ipN % 250}`});
const mac = (path, json) => env.client()(path, {method: 'POST', json, headers: ip()});
const pwOf = email => env.db.prepare('SELECT pw FROM users WHERE email = ?').bind(email).first().then(r => r?.pw);
const approve = async email => {
  const r = await env.db.prepare("SELECT id FROM join_requests WHERE email = ? AND status = 'open'").bind(email).first();
  return boss('/api/admin/request', {method: 'POST', json: {op: 'approve', id: r.id}});
};
const signInPw = (c, email, password, more = {}) => c('/auth/password', {method: 'POST', form: {email, password, next: '/m/', ...more}, headers: ip()});

test('only a salted PBKDF2-SHA256 hash is kept, 100000 rounds, checked in constant time', async () => {
  const a = await hashPw('correct horse'), b = await hashPw('correct horse');
  assert.match(a, new RegExp(`^pbkdf2-sha256\\$${ITER}\\$[A-Za-z0-9_-]{22}\\$[A-Za-z0-9_-]{43}$`));
  assert.equal(ITER, 100000);
  assert.notEqual(a, b);  // (a salt each)
  assert.equal(await checkPw('correct horse', a), true);
  assert.equal(await checkPw('correct horsf', a), false);
  assert.equal(await checkPw('anything', null), false);
  assert.equal(await checkPw('x', 'md5$1$a$b'), false);
});

test('Create account waits for Approve; then email and password sign in and the Mac that asked is connected', async () => {
  const c = env.client();
  const asked = await mac('/join/ask', {name: 'Alex', email: 'Alex@Example.com', password: 'alex-secret-1', wait: true});
  assert.equal(asked.status, 200);
  assert.match(asked.data.ticket, /^[A-Za-z0-9_-]{43}$/);
  const row = await env.db.prepare("SELECT pw, ticket FROM join_requests WHERE email = 'alex@example.com'").first();
  assert.match(row.pw, /^pbkdf2-sha256\$/);
  assert.doesNotMatch(JSON.stringify(row), /alex-secret-1/);
  assert.equal(await pwOf('alex@example.com'), undefined);  // (no account yet)
  // waiting: the Mac hears pending; signing in says not yet, only to someone with the password
  assert.equal((await mac('/join/wait', {ticket: asked.data.ticket})).data.error, 'pending');
  const early = await c('/auth/password', {method: 'POST', json: {email: 'alex@example.com', password: 'alex-secret-1'}, headers: ip()});
  assert.deepEqual([early.status, early.data.error], [403, 'Waiting for Michael to approve you.']);
  assert.equal((await c('/auth/password', {method: 'POST', json: {email: 'alex@example.com', password: 'wrong-one-1'}, headers: ip()})).data.error, WRONG);
  const ok = await approve('alex@example.com');
  assert.equal(ok.data.account, true);
  assert.equal('link' in ok.data, false);
  assert.match(await pwOf('alex@example.com'), /^pbkdf2-sha256\$/);
  assert.equal((await env.db.prepare("SELECT pw FROM join_requests WHERE email = 'alex@example.com'").first()).pw, null);
  // the Mac: its token, once
  const got = await mac('/join/wait', {ticket: asked.data.ticket, label: 'Alex Mac'});
  assert.equal(got.status, 200);
  assert.match(got.data.token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal((await mac('/join/wait', {ticket: asked.data.ticket})).status, 400);
  const st = await env.client()('/api/mac/state', {headers: {Authorization: `Bearer ${got.data.token}`}});
  assert.equal(st.data.email, 'alex@example.com');
  assert.equal(st.data.password, true);
  // the phone: a session cookie, straight to the songs
  const r = await signInPw(c, 'alex@example.com', 'alex-secret-1');
  assert.equal(r.status, 303);
  assert.equal(r.headers.get('Location'), '/m/');
  assert.match(r.headers.get('Set-Cookie'), /__Host-crate=/);
  assert.equal((await c('/m/api/songs')).status, 200);
});

test('exactly one PBKDF2 each sign-in try, whatever the address and password', async () => {
  const good = await hashPw('right-pass-1');
  // (a stand-in D1: the throttle is empty; users and open requests as each case says)
  const fake = (user, request) => ({DB: {prepare: sql => ({bind() { return this; },
    first: async () => /count\(\*\)/.test(sql) ? {n: 0} : /FROM users/.test(sql) ? user : /FROM join_requests/.test(sql) ? request : null,
    run: async () => ({meta: {changes: 1}})})}});
  const subtle = globalThis.crypto.subtle, real = subtle.deriveBits;
  let n = 0;
  subtle.deriveBits = function (...a) { n++; return real.apply(this, a); };
  try {
    const cases = [
      [null, null, 'a@example.com', 'right-pass-1', 401],
      [null, {pw: good}, 'a@example.com', 'right-pass-1', 403],
      [null, {pw: good}, 'a@example.com', 'wrong-pass-1', 401],
      [{id: 'u', pw: good, blocked: 0}, null, 'a@example.com', 'wrong-pass-1', 401],
      [{id: 'u', pw: null, blocked: 0}, null, 'a@example.com', 'right-pass-1', 401],
      [{id: 'u', pw: good, blocked: 1}, null, 'a@example.com', 'right-pass-1', 401],
      [null, null, 'not-an-address', 'right-pass-1', 400],
      [null, null, 'a@example.com', '', 400],
    ];
    for (const [user, request, email, password, status] of cases) {
      n = 0;
      const req = new Request('https://crate.test/auth/password', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({email, password})});
      const r = await pwSignIn(req, fake(user, request));
      assert.deepEqual([r.status, n], [status, 1], JSON.stringify({user, request, email}));
    }
  } finally { subtle.deriveBits = real; }
});

test('a wrong password and an unknown address get the same answer', async () => {
  await mac('/join/ask', {name: 'Kim', email: 'kim@example.com', password: 'kim-secret-1'});
  await approve('kim@example.com');
  const c = env.client();
  const wrong = await c('/auth/password', {method: 'POST', json: {email: 'kim@example.com', password: 'nope-nope-1'}, headers: ip()});
  const none = await c('/auth/password', {method: 'POST', json: {email: 'nobody@example.com', password: 'nope-nope-1'}, headers: ip()});
  const nopw = await c('/auth/password', {method: 'POST', json: {email: 'boss@example.com', password: 'nope-nope-1'}, headers: ip()});
  assert.deepEqual([wrong.status, none.status, nopw.status], [401, 401, 401]);
  assert.deepEqual([wrong.data, none.data, nopw.data], [{error: WRONG}, {error: WRONG}, {error: WRONG}]);
  const form = await signInPw(c, 'kim@example.com', 'nope-nope-1');
  assert.equal(form.status, 401);
  assert.match(form.data, /That email and password don&#39;t match|That email and password don't match/);
  assert.match(form.data, /value="kim@example.com"/);
});

test('10 wrong tries an hour an address, then refused even with the right password; 30 a network', async () => {
  await mac('/join/ask', {name: 'Lee', email: 'lee@example.com', password: 'lee-secret-1'});
  await approve('lee@example.com');
  const c = env.client();
  for (let i = 0; i < PER_EMAIL; i++) await c('/auth/password', {method: 'POST', json: {email: 'lee@example.com', password: 'bad-bad-bad' + i}, headers: ip()});
  const r = await c('/auth/password', {method: 'POST', json: {email: 'lee@example.com', password: 'lee-secret-1'}, headers: ip()});
  assert.equal(r.status, 429);
  await env.db.prepare("DELETE FROM throttle WHERE key LIKE 'pw%'").run();
  const net = {'CF-Connecting-IP': '192.0.2.9'};
  for (let i = 0; i < 30; i++) await c('/auth/password', {method: 'POST', json: {email: `x${i}@example.com`, password: 'bad-bad-bad'}, headers: net});
  assert.equal((await c('/auth/password', {method: 'POST', json: {email: 'lee@example.com', password: 'lee-secret-1'}, headers: net})).status, 429);
  assert.equal((await c('/auth/password', {method: 'POST', json: {email: 'lee@example.com', password: 'lee-secret-1'}, headers: ip()})).status, 200);
});

test('the Mac signs in with email and password and gets its own token, no code', async () => {
  const r = await mac('/auth/password', {email: 'lee@example.com', password: 'lee-secret-1', mac: true, label: 'Lee Mac'});
  assert.equal(r.status, 200);
  assert.equal(r.data.email, 'lee@example.com');
  const s = await env.db.prepare("SELECT kind, label FROM sessions WHERE label = 'Lee Mac'").first();
  assert.deepEqual({...s}, {kind: 'mac', label: 'Lee Mac'});
  assert.equal(r.headers.get('Set-Cookie'), null);
});

test('every address waits for Approve, the administrator\'s own and INVITES too, with the same answer; a blocked account can\'t sign in', async () => {
  const env2 = await start({INVITE_ONLY: '1', ADMIN_EMAIL: 'chief@example.com', INVITES: 'pal@example.com'});
  try {
    const c = env2.client(), h = n => ({'CF-Connecting-IP': `198.51.100.${n}`});
    const said = [];
    for (const [i, email] of ['chief@example.com', 'pal@example.com', 'new@example.com'].entries()) {
      const a = await c('/join/ask', {method: 'POST', json: {name: 'Pat', email, password: 'pat-secret-1', wait: true}, headers: h(i + 1)});
      said.push([a.status, Object.keys(a.data).sort()]);
      assert.equal((await c('/join/wait', {method: 'POST', json: {ticket: a.data.ticket}, headers: h(9)})).data.error, 'pending');
      assert.equal((await env2.db.prepare('SELECT 1 FROM users WHERE email = ?').bind(email).first()), null);
      const form = await c('/join/ask', {method: 'POST', form: {name: 'Pat', email, password: 'pat-secret-1'}, headers: h(i + 4)});
      said.push([form.status, form.data.replace(email, '')]);
    }
    assert.deepEqual(said[0], said[2]); assert.deepEqual(said[2], said[4]);
    assert.deepEqual(said[1], said[3]); assert.deepEqual(said[3], said[5]);
    assert.match(said[1][1], /Michael will let you in soon/);
    assert.equal((await env2.db.prepare("SELECT count(*) n FROM join_requests WHERE status = 'open'").first()).n, 3);
    await env2.db.prepare("INSERT INTO users (id, email, pw, created, blocked) SELECT '0123456789abcdef0123456789abcde1', email, pw, 1, 1 FROM join_requests WHERE email = 'pal@example.com'").run();
    assert.equal((await c('/auth/password', {method: 'POST', json: {email: 'pal@example.com', password: 'pat-secret-1'}, headers: h(8)})).status, 401);
  } finally { await env2.stop(); }
});

test('Approve never sets a password on an account that exists: shown as an existing account, nothing changed, no Mac connected', async () => {
  const before = await pwOf('lee@example.com');
  await mac('/join/ask', {name: 'Mallory', email: 'lee@example.com', password: 'mallory-pass'});
  assert.equal(await pwOf('lee@example.com'), before);
  assert.equal(await env.db.prepare("SELECT 1 FROM join_requests WHERE email = 'lee@example.com' AND status = 'open'").first(), null);
  // an account made earlier with no password (the administrator's own, or an invite's): someone else's Create account
  // waits, is shown as an existing account, and Approve leaves the account as it was
  for (const email of ['boss@example.com', 'old@example.com']) {
    if (email === 'old@example.com')
      await env.db.prepare("INSERT INTO users (id, email, created) VALUES ('0123456789abcdef0123456789abcdee', 'old@example.com', 1)").run();
    const t = await mac('/join/ask', {name: 'Mallory', email, password: 'mallory-pass', wait: true});
    assert.match(t.data.ticket, /^[A-Za-z0-9_-]{43}$/);
    const list = (await boss('/api/admin/requests')).data.requests;
    assert.equal(list.find(r => r.email === email).existing, true);
    assert.match((await boss('/link')).data, /existing account/);
    const ok = await approve(email);
    assert.deepEqual([ok.data.existing, ok.data.account, 'link' in ok.data], [true, undefined, false]);
    assert.equal(await pwOf(email), null);
    assert.equal((await mac('/auth/password', {email, password: 'mallory-pass', mac: true})).status, 401);
    const w = await mac('/join/wait', {ticket: t.data.ticket});
    assert.deepEqual([w.status, w.data.error], [400, 'pending']);
    assert.equal(await env.db.prepare('SELECT ticket FROM join_requests WHERE email = ? AND ticket IS NOT NULL').bind(email).first(), null);
  }
  assert.equal((await env.client()('/join/wait', {method: 'POST', json: {ticket: 'x'.repeat(43)}, headers: ip()})).data.error, 'pending');
});

test('asked again while one is open: the first request is kept as it was, its password and its Mac', async () => {
  const first = await mac('/join/ask', {name: 'Sam', email: 'sam@example.com', password: 'sam-secret-1', wait: true});
  const row = await env.db.prepare("SELECT pw, ticket, name FROM join_requests WHERE email = 'sam@example.com'").first();
  const again = await mac('/join/ask', {name: 'Eve', email: 'sam@example.com', password: 'eve-secret-1', wait: true});
  assert.deepEqual(Object.keys(again.data).sort(), Object.keys(first.data).sort());
  assert.deepEqual({...(await env.db.prepare("SELECT pw, ticket, name FROM join_requests WHERE email = 'sam@example.com'").first())}, {...row});
  assert.equal((await approve('sam@example.com')).data.account, true);
  const eve = await mac('/join/wait', {ticket: again.data.ticket});
  assert.deepEqual([eve.status, eve.data.error], [400, 'pending']);
  assert.equal((await mac('/auth/password', {email: 'sam@example.com', password: 'eve-secret-1', mac: true})).status, 401);
  assert.match((await mac('/join/wait', {ticket: first.data.ticket})).data.token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal((await mac('/auth/password', {email: 'sam@example.com', password: 'sam-secret-1', mac: true})).status, 200);
});

test('the connected Mac sets the first password with no current one, then changes it only with it; Your account the same', async () => {
  assert.equal((await bossMac('/api/mac/state')).data.password, false);
  assert.equal((await bossMac('/api/mac/password', {method: 'POST', json: {password: 'short'}})).status, 400);
  assert.equal((await bossMac('/api/mac/password', {method: 'POST', json: {password: 'boss-secret-1'}})).data.ok, true);
  assert.equal((await bossMac('/api/mac/state')).data.password, true);
  assert.equal((await boss('/api/mac/password', {method: 'POST', json: {password: 'boss-secret-2'}})).status, 401);  // (a browser can't)
  // once set, the Mac's token alone can't change it
  assert.equal((await bossMac('/api/mac/password', {method: 'POST', json: {password: 'boss-secret-x'}})).status, 403);
  assert.equal((await bossMac('/api/mac/password', {method: 'POST', json: {password: 'boss-secret-x', current: 'nope-nope'}})).status, 403);
  assert.equal((await signInPw(env.client(), 'boss@example.com', 'boss-secret-1')).status, 303);
  const other = env.client(); assert.equal((await signInPw(other, 'boss@example.com', 'boss-secret-1')).status, 303);
  assert.equal((await bossMac('/api/mac/password', {method: 'POST', json: {password: 'boss-secret-1b', current: 'boss-secret-1'}})).data.ok, true);
  // a change signs the account's browsers out, never its Macs
  assert.equal((await other('/m/api/songs')).status, 401);
  assert.equal((await bossMac('/api/mac/state')).status, 200);
  const c = env.client();
  assert.equal((await signInPw(c, 'boss@example.com', 'boss-secret-1b')).status, 303);
  const page = await c('/link');
  assert.match(page.data, /Change password/);
  assert.match(page.data, /id="pwCur"/);
  assert.equal((await c('/api/account/password', {method: 'POST', json: {current: 'nope', password: 'boss-secret-2'}})).status, 403);
  const elsewhere = env.client(); await signInPw(elsewhere, 'boss@example.com', 'boss-secret-1b');
  assert.equal((await c('/api/account/password', {method: 'POST', json: {current: 'boss-secret-1b', password: 'boss-secret-2'}})).data.ok, true);
  assert.equal((await c('/m/api/songs')).status, 200);  // (this browser stays signed in)
  assert.equal((await elsewhere('/m/api/songs')).status, 401);
  assert.equal((await bossMac('/api/mac/state')).status, 200);
  assert.equal((await signInPw(env.client(), 'boss@example.com', 'boss-secret-2')).status, 303);
  // with none set yet, Your account sets one with no current password
  const kim = await signInPw(env.client(), 'kim@example.com', 'kim-secret-1');
  assert.equal(kim.status, 303);
  await env.db.prepare("UPDATE users SET pw = NULL WHERE email = 'kim@example.com'").run();
  const fresh = await signIn(env, 'kim@example.com');
  assert.match((await fresh('/link')).data, /Set a password/);
  assert.doesNotMatch((await fresh('/link')).data, /id="pwCur"/);
  assert.equal((await fresh('/api/account/password', {method: 'POST', json: {password: 'kim-secret-2'}})).data.ok, true);
});

test('forgot it: the administrator\'s one-time reset link sets a new one and signs in', async () => {
  const kim = await env.db.prepare("SELECT id FROM users WHERE email = 'kim@example.com'").first();
  const alex = await signInPw(env.client(), 'alex@example.com', 'alex-secret-1');
  assert.equal(alex.status, 303);
  const notAdmin = env.client(); await signInPw(notAdmin, 'alex@example.com', 'alex-secret-1');
  assert.equal((await notAdmin('/api/admin/reset', {method: 'POST', json: {id: kim.id}})).status, 403);
  const r = await bossMac('/api/mac/admin/reset', {method: 'POST', json: {id: kim.id}});
  assert.equal(r.status, 200);
  const link = new URL(r.data.link);
  assert.equal(link.pathname, '/reset');
  const c = env.client();
  assert.match((await c(link.pathname + link.search)).data, /New password/);
  const set = await c('/reset', {method: 'POST', form: {c: link.searchParams.get('c'), password: 'kim-secret-3'}});
  assert.equal(set.status, 303);
  assert.equal((await c('/m/api/songs')).status, 200);
  assert.equal((await env.client()('/reset', {method: 'POST', form: {c: link.searchParams.get('c'), password: 'kim-secret-4'}})).status, 400);
  assert.equal((await signInPw(env.client(), 'kim@example.com', 'kim-secret-3')).status, 303);
});

test('the sign-in page: email and password first, Create an account, the other ways behind one link', async () => {
  const r = await env.client()('/signin');
  assert.match(r.data, /action="\/auth\/password"/);
  assert.match(r.data, /type="password" name="password"/);
  assert.match(r.data, /href="\/">Create an account/);
  assert.match(r.data, /<details class="more"><summary>Other ways<\/summary>[\s\S]*action="\/auth\/code"[\s\S]*<\/details>/);
  assert.ok(r.data.indexOf('/auth/password') < r.data.indexOf('/auth/code'));
});
