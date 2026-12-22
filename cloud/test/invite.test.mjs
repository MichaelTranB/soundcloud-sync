// Invite-only (the default), invite links, a code from a signed-in device, blocked accounts, the cloud's whole ceiling,
// the decks' playlists and cues-only packs: each user only ever sees their own.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, connectMac, sha} from './harness.mjs';
import {webcrypto as crypto} from 'node:crypto';
import {readFileSync} from 'node:fs';

let env;
before(async () => { env = await start({INVITE_ONLY: '1', INVITES: 'listed@example.com, other@example.com', TOTAL_GB: '0.00005'}); });
after(() => env.stop());

const hex = b => Buffer.from(b).toString('hex');
/** What deploy.sh invite does: a random code, only its SHA-256 in the database. */
async function invite(days = 14) {
  const code = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString('base64url');
  const t = Math.floor(Date.now() / 1000);
  await env.db.prepare('INSERT INTO invites (hash, label, created, expires) VALUES (?, ?, ?, ?)')
    .bind(hex(await crypto.subtle.digest('SHA-256', Buffer.from(code))), 'friend', t, t + days * 86400).run();
  return code;
}
async function join() {
  const c = env.client(), code = await invite();
  assert.match((await c('/join?c=' + code)).data, /Join/);
  const r = await c('/join', {method: 'POST', form: {c: code}});
  assert.equal(r.status, 303);
  assert.equal(r.headers.get('Location'), '/link');
  return c;
}

test('invite-only: no account without an invite or a listed address; no mail to strangers', async () => {
  const c = env.client();
  await c('/auth/email', {method: 'POST', form: {email: 'stranger@example.com'}});
  assert.equal((await env.db.prepare("SELECT count(*) n FROM outbox WHERE email = 'stranger@example.com'").first()).n, 0);
  // a Google account on a Gmail address that isn't invited: no account made
  env.idp.claims = {iss: 'https://accounts.google.com', aud: 'gid', sub: 'g-stranger', email: 'stranger@gmail.com',
    email_verified: true, exp: Math.floor(Date.now() / 1000) + 600};
  const s = await c('/auth/google?next=/m/');
  const st = new URL(s.headers.get('Location')).searchParams;
  env.idp.claims.nonce = st.get('nonce');
  const back = await c(`/auth/google/callback?code=x&state=${st.get('state')}`);
  assert.equal(back.status, 403);
  assert.match(back.data, /invite-only/);
  assert.equal((await env.db.prepare("SELECT count(*) n FROM users").first()).n, 0);
  // a listed address does get its mail and an account
  await c('/auth/email', {method: 'POST', form: {email: 'listed@example.com'}});
  const {link} = await env.db.prepare("SELECT link FROM outbox WHERE email = 'listed@example.com'").first();
  assert.equal((await c('/auth/link', {method: 'POST', form: {t: new URL(link).searchParams.get('t')}})).status, 303);
  assert.equal((await c('/m/api/songs')).status, 200);
});

test('an invite link works once, and its page never uses it up', async () => {
  const code = await invite(), a = env.client(), b = env.client();
  await a('/join?c=' + code); await a('/join?c=' + code);  // (a link preview opening it twice)
  assert.equal((await a('/join', {method: 'POST', form: {c: code}})).status, 303);
  assert.equal((await b('/join', {method: 'POST', form: {c: code}})).status, 400);
  assert.equal((await b('/m/api/songs')).status, 401);
  const old = await invite(-1);
  assert.equal((await b('/join', {method: 'POST', form: {c: old}})).status, 400);
  // from another site: refused
  assert.equal((await b('/join', {method: 'POST', form: {c: await invite()}, headers: {Origin: 'https://evil.test'}})).status, 403);
});

test("the administrator's invite makes the account with admin.txt's address; never a second one", async () => {
  const mk = async () => {
    const code = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString('base64url'), t = Math.floor(Date.now() / 1000);
    await env.db.prepare("INSERT INTO invites (hash, label, created, expires, email) VALUES (?, 'admin', ?, ?, 'boss@example.com')")
      .bind(hex(await crypto.subtle.digest('SHA-256', Buffer.from(code))), t, t + 86400).run();
    return code;
  };
  const c = env.client();
  assert.equal((await c('/join', {method: 'POST', form: {c: await mk()}})).status, 303);
  assert.equal((await env.db.prepare("SELECT count(*) n FROM users WHERE email = 'boss@example.com'").first()).n, 1);
  // (every browser session run out, no other sign-in set up: ./deploy.sh invite --admin again signs in to that account, once)
  const boss = (await env.db.prepare("SELECT id FROM users WHERE email = 'boss@example.com'").first()).id;
  await env.db.prepare('DELETE FROM sessions WHERE user_id = ?').bind(boss).run();
  const again = env.client(), code = await mk();
  assert.equal((await again('/join', {method: 'POST', form: {c: code}})).status, 303);
  assert.equal((await again('/api/me')).data.email, 'boss@example.com');
  assert.equal((await env.db.prepare("SELECT count(*) n FROM users WHERE email = 'boss@example.com'").first()).n, 1);
  assert.match((await env.client()('/join', {method: 'POST', form: {c: code}})).data, /used or has run out/);  // (once)
  // (an admin invite made before the account was there, still unused: never signs in to it once it's over a day old)
  const old = await mk(), t = Math.floor(Date.now() / 1000);
  await env.db.prepare("UPDATE invites SET created = ?, expires = ? WHERE user_id IS NULL AND email = 'boss@example.com'")
    .bind(t - 2 * 86400, t + 12 * 86400).run();
  assert.match((await env.client()('/join', {method: 'POST', form: {c: old}})).data, /used or has run out/);
  // (./deploy.sh invite --admin lets every older unused admin invite run out before it makes the new one)
  const fresh = await mk();
  const line = readFileSync(new URL('../deploy.sh', import.meta.url), 'utf8').split('\n')
    .find(l => /sql "UPDATE invites SET expires = unixepoch\(\)/.test(l));
  assert.ok(line, "deploy.sh's line");
  await env.db.prepare(line.match(/sql "([^"]+)"/)[1].replace('$lo', 'boss@example.com')).run();
  assert.match((await env.client()('/join', {method: 'POST', form: {c: fresh}})).data, /used or has run out/);
  // (a blocked account stays out)
  await env.db.prepare('UPDATE users SET blocked = 1 WHERE id = ?').bind(boss).run();
  try {
    assert.equal((await env.client()('/join', {method: 'POST', form: {c: await mk()}})).status, 403);
  } finally { await env.db.prepare('UPDATE users SET blocked = 0 WHERE id = ?').bind(boss).run(); }
});

test('a code from a signed-in device signs in the phone, once; wrong codes are limited', async () => {
  const web = await join(), phone = env.client();
  const page = (await web('/auth/code/new', {method: 'POST'})).data;
  const code = page.match(/class="code">([A-Z]{4}-[A-Z]{4})</)[1];
  assert.equal((await phone('/auth/code', {method: 'POST', form: {code, next: '/m/'}})).status, 303);
  assert.equal((await phone('/m/api/songs')).status, 200);
  const again = env.client();
  assert.equal((await again('/auth/code', {method: 'POST', form: {code}})).status, 400);
  // a signed-out browser can't make one
  assert.equal((await env.client()('/auth/code/new', {method: 'POST'})).status, 401);
  // ten wrong codes from one address: the right one is refused too for an hour
  const code2 = (await web('/auth/code/new', {method: 'POST'})).data.match(/class="code">([A-Z]{4}-[A-Z]{4})</)[1];
  const guess = env.client();
  for (let i = 0; i < 10; i++) await guess('/auth/code', {method: 'POST', form: {code: 'BBBB-BBBB'}, headers: {'CF-Connecting-IP': '9.9.9.9'}});
  assert.equal((await guess('/auth/code', {method: 'POST', form: {code: code2}, headers: {'CF-Connecting-IP': '9.9.9.9'}})).status, 429);
  await env.db.prepare('DELETE FROM throttle').run();
});

test('a blocked account: its sessions stop working and it cannot sign in again', async () => {
  const web = await join(), mac = await connectMac(env, web);
  const code = (await web('/auth/code/new', {method: 'POST'})).data.match(/class="code">([A-Z]{4}-[A-Z]{4})</)[1];
  const id = (await env.db.prepare('SELECT user_id FROM signin_codes WHERE hash = ?').bind(await sha('signin|' + code)).first()).user_id;
  await env.db.prepare('UPDATE users SET blocked = 1 WHERE id = ?').bind(id).run();
  assert.equal((await web('/m/api/songs')).status, 401);
  assert.equal((await mac('/api/mac/state')).status, 401);
  assert.equal((await env.client()('/auth/code', {method: 'POST', form: {code}})).status, 403);
});

test('playlists and cues-only packs: each account sees only its own', async () => {
  const webA = await join(), macA = await connectMac(env, webA), webB = await join();
  assert.equal((await webA('/api/dj/playlists')).status, 404);  // (none sent yet: the phone keeps its own)
  const lists = [{name: 'All songs', files: ['A.mp3']}];
  const h = await sha(JSON.stringify(lists));
  assert.equal((await macA('/api/mac/lists', {method: 'POST', json: {lists, hash: h}})).status, 200);
  assert.equal((await macA('/api/mac/state')).data.lists, h);
  assert.deepEqual((await webA('/api/dj/playlists')).data, {lists});
  assert.equal((await webB('/api/dj/playlists')).status, 404);
  // (your tags' names come once with them, by id: a bad map is refused, a bad entry dropped)
  const tags = {'0a1b2c3d4e': 'Mood: Dark', 'NOT-AN-ID': 'x', 'ff': 7};
  assert.equal((await macA('/api/mac/lists', {method: 'POST', json: {lists, hash: h, tags}})).status, 200);
  assert.deepEqual((await webA('/api/dj/playlists')).data, {lists, tags: {'0a1b2c3d4e': 'Mood: Dark'}});
  assert.equal((await macA('/api/mac/lists', {method: 'POST', json: {lists, hash: h, tags: ['x']}})).status, 400);
  assert.equal((await macA('/api/mac/lists', {method: 'POST', json: {lists, hash: h}})).status, 200);
  assert.deepEqual((await webA('/api/dj/playlists')).data, {lists});
  // cues only (wave=0), and the songs answer says it is the cloud
  const wave = JSON.stringify({rate: 75, n: 1, bands: 'AAAAAA=='});
  const ws = await sha(wave);
  await macA(`/api/mac/blob?sha=${ws}&kind=wave`, {method: 'PUT', raw: wave, headers: {'Content-Length': String(wave.length)}});
  await macA('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'A.mp3', hash: 'h', wave: ws, cues: {}}]}});
  assert.equal((await webA('/m/api/songs')).data.cloud, true);
  assert.ok((await webA('/m/api/pack?f=A.mp3')).data.wave);
  assert.equal((await webA('/m/api/pack?f=A.mp3&wave=0')).data.wave, null);
  assert.equal((await webB('/m/api/pack?f=A.mp3')).status, 404);
  assert.equal((await webA('/m/api/pack?wave=0')).status, 404);  // (the phone's "is it there" ping)
});

test('the whole cloud has a ceiling (TOTAL_GB) over every account together', async () => {
  const web = await join(), mac = await connectMac(env, web);
  const used = (await env.db.prepare('SELECT coalesce(sum(bytes_used), 0) n FROM users').first()).n;
  const big = 'z'.repeat(60_000 - used);
  const s = await sha(big);
  const r = await mac(`/api/mac/blob?sha=${s}&kind=aac`, {method: 'PUT', raw: big, headers: {'Content-Length': String(big.length)}});
  assert.equal(r.status, 413);
});

test('the sign-in page offers email only when mail is set up', async () => {
  const off = await start({DEV: '0', INVITE_ONLY: '1'});
  try {
    const page = await off.mf.dispatchFetch('https://crate.test/signin');
    const html = await page.text();
    assert.match(html, /\/auth\/code/);
    assert.doesNotMatch(html, /\/auth\/email/);
    const r = await off.mf.dispatchFetch('https://crate.test/auth/email', {method: 'POST', headers: {Origin: 'https://crate.test',
      'Content-Type': 'application/x-www-form-urlencoded'}, body: 'email=a%40b.co'});
    assert.equal(r.status, 404);
  } finally { await off.stop(); }
});

test('asking for sign-in emails to someone else\'s address never locks them out', async () => {
  const c = env.client();
  for (let i = 0; i < 8; i++)  // (a stranger's address: nothing sent, so nothing counted against it)
    assert.equal((await c('/auth/email', {method: 'POST', form: {email: 'nobody@example.com'}, headers: {'CF-Connecting-IP': `10.0.0.${i}`}})).status, 200);
  assert.equal((await env.db.prepare("SELECT count(*) n FROM email_tokens WHERE email = 'nobody@example.com'").first()).n, 0);
  // one IPv6 home network (/64) counts as one address: 20 an hour
  let last;
  for (let i = 0; i < 21; i++)
    last = await c('/auth/email', {method: 'POST', form: {email: 'nobody@example.com'}, headers: {'CF-Connecting-IP': `2001:db8:1:2::${i.toString(16)}`}});
  assert.equal(last.status, 429);
});
