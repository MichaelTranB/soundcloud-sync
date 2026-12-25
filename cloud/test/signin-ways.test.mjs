// Every way back in (Dec 21): an invite link with a stray mark after it, a used or old one (a Sign in button, never a
// dead end), an invite for an address that has an account (Sign in, for a day), Forgot password? (a line in the
// administrator's bell and on Your account, with Send new sign-in link), Ask to join then Approve then signed in on
// the web, the phone and the Mac, the cloud's day of reads used up said plainly, and gc reading only what it needs.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto as crypto} from 'node:crypto';
import {start, signIn, connectMac} from './harness.mjs';
import {linkCode, clientIp} from '../src/auth.js';
import {forgot} from '../src/password.js';
import {trouble} from '../src/index.js';
import {GC_UNUSED} from '../src/library.js';

let env, boss, bossMac;
before(async () => {
  env = await start({INVITE_ONLY: '1', INVITES: 'boss@example.com', ADMIN_EMAIL: 'boss@example.com'});
  boss = await signIn(env, 'boss@example.com');
  bossMac = await connectMac(env, boss);
});
after(() => env.stop());

let ipN = 0;
const ip = () => ({'CF-Connecting-IP': `192.0.2.${++ipN % 250}`});
const hex = b => Buffer.from(b).toString('hex');
const T = () => Math.floor(Date.now() / 1000);
/** What deploy.sh invite (--admin: with the address) makes: a random code, only its SHA-256 kept. */
async function invite({email = null, created = T(), days = 14} = {}) {
  const code = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString('base64url');
  await env.db.prepare('INSERT INTO invites (hash, label, created, expires, email) VALUES (?, ?, ?, ?, ?)')
    .bind(hex(await crypto.subtle.digest('SHA-256', Buffer.from(code))), email ? 'admin' : 'friend', created, created + days * 86400, email).run();
  return code;
}
const idOf = email => env.db.prepare('SELECT id FROM users WHERE email = ?').bind(email).first().then(r => r?.id);

test('a pasted link keeps working with the full stop, comma or bracket after it', async () => {
  assert.equal(linkCode(' abc_DEF-123. '), 'abc_DEF-123');
  assert.equal(linkCode('abc),'), 'abc');
  assert.equal(linkCode('abc”.'), 'abc');
  assert.equal(linkCode(null), '');
  for (const mark of ['.', ',', ')', ').']) {
    const c = env.client(), code = await invite();
    const page = await c('/join?c=' + encodeURIComponent(code + mark));
    assert.equal(page.status, 200, mark);
    assert.match(page.data, /You're invited/);
    assert.ok(page.data.includes(`value="${code}"`), mark);  // (the form carries the clean code)
    const r = await c('/join', {method: 'POST', form: {c: code + mark, name: 'Pat'}});
    assert.deepEqual([r.status, r.headers.get('Location')], [303, '/link'], mark);
  }
});

test('a used, run-out or broken invite link: a plain page with a Sign in button, never a dead end', async () => {
  const code = await invite();
  assert.equal((await env.client()('/join', {method: 'POST', form: {c: code}})).status, 303);
  const old = await invite({created: T() - 30 * 86400});
  for (const c of [code, old, 'short', '']) {
    for (const r of [await env.client()('/join?c=' + c), await env.client()('/join', {method: 'POST', form: {c}})]) {
      assert.equal(r.status, 400, c);
      assert.match(r.data, /That link has been used or has run out\./);
      assert.match(r.data, /<a class="btn go" href="\/signin">Sign in<\/a>/);
      assert.match(r.data, /New here\? <a href="\/">Create an account/);  // (and the way to ask, for someone without one)
    }
  }
});

test("an invite for an address that has an account: Sign in, once, within a day; older: the Sign in button", async () => {
  await env.db.prepare('DELETE FROM sessions WHERE user_id = ?').bind(await idOf('boss@example.com')).run();
  try {
    const c = env.client(), code = await invite({email: 'Boss@Example.com', days: 1});
    const page = await c('/join?c=' + code + '.');
    assert.equal(page.status, 200);
    assert.match(page.data, /<title>Sign in/);
    assert.doesNotMatch(page.data, /Your name/);  // (no Join form: the account is there)
    const r = await c('/join', {method: 'POST', form: {c: code}});
    assert.deepEqual([r.status, r.headers.get('Location')], [303, '/link']);
    assert.equal((await c('/api/me')).data.email, 'boss@example.com');
    assert.match((await env.client()('/join?c=' + code)).data, /href="\/signin">Sign in/);  // (once)
    const stale = await invite({email: 'boss@example.com', created: T() - 2 * 86400});
    assert.match((await env.client()('/join?c=' + stale)).data, /That link has been used or has run out/);
    assert.equal((await env.client()('/join', {method: 'POST', form: {c: stale}})).status, 400);
  } finally {
    boss = await signIn(env, 'boss@example.com');
    bossMac = await connectMac(env, boss);
  }
});

test('Forgot password?: on every sign-in page; the ask lands in the bell and on Your account; one link answers it', async () => {
  // Kim asks to join, is approved, and forgets the password
  await env.client()('/join/ask', {method: 'POST', form: {name: 'Kim', email: 'kim@example.com', password: 'kim-secret-1'}, headers: ip()});
  const req = await env.db.prepare("SELECT id FROM join_requests WHERE email = 'kim@example.com' AND status = 'open'").first();
  assert.equal((await boss('/api/admin/request', {method: 'POST', json: {op: 'approve', id: req.id}})).status, 200);
  const kim = await idOf('kim@example.com');
  assert.match((await env.client()('/signin')).data, /href="\/forgot">Forgot password\?/);
  const wrong = await env.client()('/auth/password', {method: 'POST', form: {email: 'kim@example.com', password: 'nope-nope-1'}, headers: ip()});
  assert.match(wrong.data, /href="\/forgot"/);  // (and after a wrong password)
  assert.match((await env.client()('/forgot')).data, /Ask for a new sign-in link/);
  // the same answer for an account and a stranger; only the account reaches the bell, once a day
  const asked = [];
  for (const email of ['Kim@example.com', 'kim@example.com', 'nobody@example.com']) {
    const r = await env.client()('/forgot', {method: 'POST', form: {email}, headers: ip()});
    asked.push([r.status, r.data.replace(/\s+/g, ' ')]);
  }
  assert.equal(asked[0][0], 200);
  assert.deepEqual(asked[1], asked[0]);
  assert.deepEqual(asked[2], asked[0]);
  assert.match(asked[0][1], /Michael will send you a link/);
  const bell = (await bossMac('/api/mac/inbox')).data.messages.filter(m => m.kind === 'forgot');
  assert.equal(bell.length, 1);
  assert.equal(bell[0].from, kim);
  assert.match(bell[0].text, /^Kim \(kim@example\.com\) forgot their password\.$/);
  assert.match((await boss('/link')).data, new RegExp(`Forgot their password[\\s\\S]*data-reset="${kim}">Send new sign-in link`));
  // read is not answered: the bell tapped, or Mark all read, and the ask still waits on Your account and in the bell
  assert.equal((await bossMac('/api/mac/inbox/read', {method: 'POST', json: {all: true}})).data.unread, 0);
  assert.match((await boss('/link')).data, new RegExp(`data-reset="${kim}">Send new sign-in link`));
  assert.equal((await bossMac('/api/mac/inbox')).data.messages.find(m => m.kind === 'forgot').from, kim);
  // Send new sign-in link (from the bell): emailed (the outbox here; shown with no mail service), and the ask is answered
  const r = await boss('/api/admin/reset', {method: 'POST', json: {id: kim, ask: true}});
  assert.deepEqual([r.status, r.data.mailed], [200, true]);
  const answered = (await bossMac('/api/mac/inbox')).data.messages.filter(m => m.kind === 'forgot');
  assert.deepEqual(answered.map(m => [m.from, m.sent]), [[undefined, true]]);  // (its button: Sent, off)
  // a second press, here or on the Mac, never replaces the link already sent
  const again = await boss('/api/admin/reset', {method: 'POST', json: {id: kim, ask: true}});
  assert.deepEqual([again.status, again.data.error], [409, 'Already answered.']);
  assert.equal((await bossMac('/api/mac/admin/reset', {method: 'POST', json: {id: kim, ask: true}})).status, 409);
  const out = await env.db.prepare("SELECT link FROM outbox WHERE email = 'kim@example.com' ORDER BY id DESC LIMIT 1").first();
  assert.equal(out.link, r.data.link);
  assert.equal((await bossMac('/api/mac/inbox')).data.messages.filter(m => m.kind === 'forgot' && !m.read).length, 0);
  assert.doesNotMatch((await boss('/link')).data, /Forgot their password/);
  // the link, pasted with a full stop: a new password and signed in; used: the Sign in button
  const code = new URL(r.data.link).searchParams.get('c'), c = env.client();
  assert.match((await c('/reset?c=' + code + '.')).data, /New password/);
  assert.equal((await c('/reset', {method: 'POST', form: {c: code + '.', password: 'kim-secret-2'}})).status, 303);
  assert.equal((await c('/m/api/songs')).status, 200);
  const used = await env.client()('/reset?c=' + code);
  assert.equal(used.status, 400);
  assert.match(used.data, /href="\/signin">Sign in[\s\S]*href="\/forgot"/);
  // the Mac's bell: the same button, through its own call
  const m = await bossMac('/api/mac/admin/reset', {method: 'POST', json: {id: kim}});
  assert.deepEqual([m.status, typeof m.data.link, m.data.mailed], [200, 'string', true]);
  // only the administrator; 5 asks an hour a network
  assert.equal((await c('/api/admin/reset', {method: 'POST', json: {id: kim}})).status, 403);
  const net = {'CF-Connecting-IP': '203.0.113.77'}, key = `forgot-ip:${await clientIp(new Request('https://crate.test/', {headers: net}))}`;
  const codes = [];
  for (let i = 0; i < 7; i++) codes.push((await env.client()('/forgot', {method: 'POST', form: {email: 'x@example.com'}, headers: net})).status);
  assert.deepEqual(codes, [200, 200, 200, 200, 200, 429, 429]);
  // (a refused try is never counted: it doesn't push its own lock-out further)
  assert.equal((await env.db.prepare('SELECT count(*) n FROM throttle WHERE key = ?').bind(key).first()).n, 5);
  // asked again after the answer (the same day too): a new ask, with its button
  await env.client()('/forgot', {method: 'POST', form: {email: 'kim@example.com'}, headers: ip()});
  const fresh = (await bossMac('/api/mac/inbox')).data.messages.filter(m => m.kind === 'forgot');
  assert.deepEqual(fresh.map(m => [m.from, m.sent]), [[kim, undefined], [undefined, true]]);
  assert.match((await boss('/link')).data, new RegExp(`data-reset="${kim}"`));
  assert.equal((await env.client()('/forgot', {method: 'POST', form: {email: 'not an address'}, headers: ip()})).status, 400);
});

test('Forgot password?: the same statements for an account and a stranger, and the bell note after the answer', async () => {
  const ask = async email => {
    const sql = [], later = [];
    const st = q => ({bind: () => st(q), run: async () => (sql.push(q), {meta: {}}),
      first: async () => (sql.push(q), /FROM users/.test(q) ? (email === 'kim@example.com' ? {id: 'a'.repeat(32), name: 'Kim'} : null) : {n: 0})});
    const req = new Request('https://crate.test/forgot', {method: 'POST', body: new URLSearchParams({email}).toString(),
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'CF-Connecting-IP': '198.51.100.9'}});
    const res = await forgot(req, {DB: {prepare: st}, ADMIN_EMAIL: 'boss@example.com'}, {waitUntil: p => later.push(p)});
    const kept = () => sql.filter(q => !q.startsWith('DELETE FROM throttle')), after = kept().length;  // (the now and then clean-up isn't counted)
    await Promise.all(later);
    return {status: res.status, text: await res.text(), sql: kept(), after, later: later.length};
  };
  const known = await ask('kim@example.com'), stranger = await ask('nobody@example.com');
  assert.deepEqual(stranger, known);
  assert.equal(known.later, 1);  // (the bell's note: after the answer, so its time says nothing)
  assert.equal(known.sql.filter(q => /INSERT INTO inbox/.test(q)).length, 1);
});

test('Ask to join, Approve, then signed in everywhere: the web, the phone and the Mac that asked', async () => {
  const mac = env.client();
  const asked = await mac('/join/ask', {method: 'POST', json: {name: 'Dev', email: 'dev@example.com', password: 'dev-secret-1', wait: true}, headers: ip()});
  assert.equal(asked.status, 200);
  assert.equal((await mac('/join/wait', {method: 'POST', json: {ticket: asked.data.ticket}, headers: ip()})).data.error, 'pending');
  // the administrator sees it on Your account and approves it there
  const page = (await boss('/link')).data;
  const id = page.match(/data-join="approve" data-id="([0-9a-f]{32})"/)?.[1];
  assert.ok(id && page.includes('dev@example.com'));
  assert.equal((await boss('/api/admin/request', {method: 'POST', json: {op: 'approve', id}})).data.in, true);
  // the web
  const web = env.client();
  const w = await web('/auth/password', {method: 'POST', form: {email: 'dev@example.com', password: 'dev-secret-1', next: '/link'}, headers: ip()});
  assert.deepEqual([w.status, w.headers.get('Location')], [303, '/link']);
  assert.equal((await web('/link')).status, 200);
  // the phone (/m/: JSON)
  const phone = env.client();
  const p = await phone('/auth/password', {method: 'POST', json: {email: 'DEV@example.com', password: 'dev-secret-1'}, headers: ip()});
  assert.equal(p.status, 200);
  assert.equal((await phone('/m/api/songs')).status, 200);  // (/m/ itself is a static file: the phone's own calls)
  assert.equal((await phone('/api/me')).data.email, 'dev@example.com');
  // the Mac that asked: its own token, once
  const got = await mac('/join/wait', {method: 'POST', json: {ticket: asked.data.ticket, label: 'Dev Mac'}, headers: ip()});
  assert.equal(got.status, 200);
  assert.match(got.data.token, /^[A-Za-z0-9_-]{20,}$/);
  assert.equal((await env.client()('/api/mac/state', {headers: {Authorization: `Bearer ${got.data.token}`}})).status, 200);
});

test("the cloud's day of reads used up: plain words, when it's back, a Try again button; anything else unchanged", async () => {
  const limit = new Error("D1_ERROR: Your account has exceeded D1's free tier daily row read limit. Upgrade to a paid plan or wait until tomorrow (midnight UTC) to continue.");
  const html = trouble(new Request('https://crate.test/signin', {headers: {Accept: 'text/html,*/*'}}), limit);
  assert.equal(html.status, 503);
  const text = await html.text();
  assert.match(text, /The cloud hit today's limit\. It's back in about \d+ hours?\. Songs on your Mac and phone still play\./);
  assert.match(text, /<a class="btn go" href="\/signin">Try again<\/a>/);
  assert.ok(Number(html.headers.get('Retry-After')) >= 3600);
  const api = trouble(new Request('https://crate.test/auth/password', {method: 'POST'}), limit);
  assert.equal(api.status, 503);
  assert.match((await api.json()).error, /today's limit/);
  // a form sent from a page (sign in, join, forgot, reset): the page too, its Try again back to the form's page
  const form = {'Content-Type': 'application/x-www-form-urlencoded'};
  for (const [path, headers, back] of [
    ['/auth/password', {...form, Accept: 'text/html,*/*', Referer: 'https://crate.test/signin?next=%2Fm%2F'}, '/signin?next=%2Fm%2F'],
    ['/join', {...form, Referer: 'https://crate.test/join?c=abc'}, '/join?c=abc'],
    ['/forgot', {...form, Accept: 'text/html', Referer: 'https://elsewhere.test/forgot'}, '/signin'],  // (never another site)
    ['/reset', {'Content-Type': 'multipart/form-data; boundary=x', Accept: 'text/html'}, '/signin']]) {
    const p = trouble(new Request('https://crate.test' + path, {method: 'POST', headers}), limit);
    assert.deepEqual([path, p.status, p.headers.get('Content-Type')], [path, 503, 'text/html; charset=utf-8']);
    const body = await p.text();
    assert.match(body, /The cloud hit today's limit/);
    assert.ok(body.includes(`href="${back.replace(/&/g, '&amp;')}">Try again`), `${path}: ${body}`);
  }
  // the phone's and the Mac's calls: JSON (a JSON body, or the API), whatever they accept
  for (const [path, headers] of [['/auth/password', {'Content-Type': 'application/json', Accept: 'text/html,*/*'}],
    ['/api/admin/reset', {...form, Accept: 'text/html'}], ['/api/mac/gc', {}]]) {
    const j = trouble(new Request('https://crate.test' + path, {method: 'POST', headers}), limit);
    assert.deepEqual([path, j.status, (await j.json()).error.slice(0, 30)], [path, 503, "The cloud hit today's limit. I"]);
  }
  const other = trouble(new Request('https://crate.test/signin', {headers: {Accept: 'text/html'}}), new Error('D1_ERROR: no such table'));
  assert.deepEqual([other.status, (await other.json()).error], [500, 'Something went wrong. Try again.']);
});

test('gc keeps every file a song uses and removes the rest, reading each table once (no per-file scan)', async () => {
  const u = await idOf('boss@example.com'), t = T(), sh = n => String(n).padStart(64, '0');
  const blobs = [[1, 0], [2, 0], [3, 0], [4, 0], [5, 1], [6, 0]];  // [sha, pending]
  await env.db.batch([
    env.db.prepare('DELETE FROM blobs WHERE user_id = ?').bind(u),
    env.db.prepare('DELETE FROM songs WHERE user_id = ?').bind(u),
    ...blobs.map(([n, p]) => env.db.prepare('INSERT INTO blobs (user_id, sha, kind, size, created, pending) VALUES (?, ?, ?, 10, ?, ?)')
      .bind(u, sh(n), 'aac', n === 6 ? t : t - 2 * 86400, p)),
    env.db.prepare("INSERT INTO songs (user_id, f, meta, aac, wave, cover, updated) VALUES (?, 'a.mp3', '{}', ?, ?, NULL, ?)").bind(u, sh(1), sh(2), t),
    env.db.prepare("INSERT INTO songs (user_id, f, meta, aac, wave, cover, updated) VALUES (?, 'b.mp3', '{}', NULL, NULL, ?, ?)").bind(u, sh(3), t)]);
  const {results} = await env.db.prepare(GC_UNUSED).bind(u, t - 600, t - 86400).all();
  // 4: no song uses it; 5: a send that never finished; 6: too new to judge
  assert.deepEqual(results.map(r => r.sha).sort(), [sh(4), sh(5)]);
  const plan = (await env.db.prepare('EXPLAIN QUERY PLAN ' + GC_UNUSED).bind(u, t - 600, t - 86400).all()).results.map(r => r.detail).join('\n');
  assert.doesNotMatch(plan, /CORRELATED/);  // (the songs list is built once, not once per file)
  // and each song read once for all three of its files (not once a kind): about songs + files rows, whatever the size
  await env.db.batch(Array.from({length: 60}, (_, i) => env.db.prepare("INSERT INTO songs (user_id, f, meta, aac, wave, cover, updated) VALUES (?, ?, '{}', ?, ?, ?, ?)")
    .bind(u, `s${i}.mp3`, sh(100 + i), sh(200 + i), sh(300 + i), t)));
  const {meta} = await env.db.prepare(GC_UNUSED).bind(u, t - 600, t - 86400).all();
  assert.ok(meta.rows_read <= 62 + 2 * blobs.length, `read ${meta.rows_read} rows for 62 songs and ${blobs.length} files`);
  await env.db.batch([env.db.prepare('DELETE FROM blobs WHERE user_id = ?').bind(u), env.db.prepare('DELETE FROM songs WHERE user_id = ?').bind(u)]);
});
