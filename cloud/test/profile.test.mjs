// Profiles: each account's own name (typed at Join, changed on Your account, capped and cleaned, always escaped), its
// signed-in devices with a × that signs only its own out, and the name on the administrator's list and the Mac.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto as crypto} from 'node:crypto';
import {start, signIn, connectMac} from './harness.mjs';
import {cleanName, deviceName} from '../src/profile.js';

let env;
before(async () => { env = await start({ADMIN_EMAIL: 'boss@example.com'}); });
after(() => env.stop());

const hex = b => Buffer.from(b).toString('hex');
async function join(name, label = 'friend') {
  const code = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString('base64url'), t = Math.floor(Date.now() / 1000);
  await env.db.prepare('INSERT INTO invites (hash, label, created, expires) VALUES (?, ?, ?, ?)')
    .bind(hex(await crypto.subtle.digest('SHA-256', Buffer.from(code))), label, t, t + 86400).run();
  const c = env.client();
  assert.match((await c('/join?c=' + code)).data, /name="name"/);
  const r = await c('/join', {method: 'POST', form: name == null ? {c: code} : {c: code, name},
    headers: {'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'}});
  assert.equal(r.status, 303);
  return c;
}
const userOf = async c => (await c('/api/me')).data;

test('a name: one line, no invisible or right-to-left characters, at most 40, never empty', () => {
  assert.equal(cleanName('  Sam \n  Lee\t'), 'Sam Lee');
  assert.equal(cleanName('a\u202Eb\u200Bc\u0000'), 'a b c');
  assert.equal([...cleanName('é'.repeat(60))].length, 40);
  assert.equal(cleanName('😀'.repeat(50)), '😀'.repeat(40));
  assert.equal(cleanName(' \u202E '), '');
  assert.equal(cleanName(42), '');
  // blank-looking fillers, half a surrogate pair, marks with nothing under them: nothing visible, so no name
  assert.equal(cleanName('\u3164 \u115F'), '');
  assert.equal(cleanName('\u0301\u0301'), '');
  assert.equal(cleanName('Sam\uD800'), 'Sam');
  assert.equal(cleanName('x'.repeat(39) + '😀'), 'x'.repeat(39) + '😀');  // (cut by characters, never mid-emoji)
  assert.equal(cleanName('❤️ Sam'), '❤️ Sam');  // (an emoji's own selector stays)
  assert.equal(deviceName('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15'), 'Mac · Safari');
  assert.equal(deviceName(''), null);
});

test('the name typed at Join is the account\'s, shown escaped; changed on Your account; only its own row', async () => {
  const a = await join('<img src=x onerror=alert(1)> Sam'), b = await join('Jo');
  assert.equal((await userOf(a)).name, '<img src=x onerror=alert(1)> Sam');
  const page = (await a('/link')).data;
  assert.match(page, /&lt;img src=x onerror=alert\(1\)&gt; Sam/);
  assert.doesNotMatch(page, /<img src=x/);
  assert.match(page, /Your account/);
  // changed: cleaned and capped, only this account
  const r = await a('/api/account/name', {method: 'POST', json: {name: '  Samira\u202E ' + 'x'.repeat(80)}});
  assert.equal(r.status, 200);
  assert.equal([...r.data.name].length, 40);
  assert.equal((await userOf(a)).name, r.data.name);
  assert.equal((await userOf(b)).name, 'Jo');
  assert.equal((await a('/api/account/name', {method: 'POST', json: {name: ' \n '}})).status, 400);
  // from another site, signed out, or with a Mac's token: refused, nothing changed
  assert.equal((await a('/api/account/name', {method: 'POST', json: {name: 'Evil'}, headers: {Origin: 'https://evil.test'}})).status, 403);
  assert.equal((await env.client()('/api/account/name', {method: 'POST', json: {name: 'Evil'}})).status, 401);
  const mac = await connectMac(env, b);
  assert.equal((await mac('/api/account/name', {method: 'POST', json: {name: 'Evil'}})).status, 401);
  assert.equal((await userOf(b)).name, 'Jo');
  assert.equal((await mac('/api/mac/state')).data.name, 'Jo');
});

test('no name typed (an older account, or email sign-in): its email\'s first part', async () => {
  const c = await signIn(env, 'pat.k@example.com');
  assert.equal((await userOf(c)).name, 'pat.k');
  const old = await join(null);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM users WHERE name IS NULL').first()).n >= 2, true);
  assert.equal((await userOf(old)).name, '');
  assert.match((await old('/link')).data, /placeholder="Your name"/);
});

test('devices: each sign-in named, the × signs out only this account\'s own', async () => {
  const phone = await join('Ana'), other = await join('Ben');
  // a second sign-in for this account (by its email, on another browser)
  const id = (await env.db.prepare("SELECT id FROM users WHERE name = 'Ana'").first()).id;
  await env.db.prepare("UPDATE users SET email = 'ana@example.com' WHERE id = ?").bind(id).run();
  const lap = await signIn(env, 'ana@example.com');
  const list = (await phone('/api/devices')).data.devices;
  assert.equal(list.length, 2);
  const here = list.find(d => d.here), there = list.find(d => !d.here);
  assert.equal(here.label, 'iPhone · Safari');
  assert.equal(there.label, 'Browser');
  // another account's device: not found, still signed in
  const bens = (await other('/api/devices')).data.devices[0];
  assert.equal((await phone('/api/devices/revoke', {method: 'POST', json: {id: bens.id}})).status, 404);
  assert.equal((await other('/api/me')).status, 200);
  assert.equal((await phone('/api/devices/revoke', {method: 'POST', json: {id: there.id}, headers: {Origin: 'https://evil.test'}})).status, 403);
  assert.equal((await lap('/api/me')).status, 200);
  // its own: signed out there, here untouched
  assert.equal((await phone('/api/devices/revoke', {method: 'POST', json: {id: there.id}})).status, 200);
  assert.equal((await lap('/api/me')).status, 401);
  assert.equal((await phone('/api/me')).status, 200);
  // the page lists them with the ×, never on this device
  const page = (await phone('/link')).data;
  assert.match(page, /This device/);
  assert.doesNotMatch(page, /data-rev=/);
});

test('the administrator\'s list: each account\'s own name first, else its invite label, else its email', async () => {
  const boss = await signIn(env, 'boss@example.com'), c = await join('Riya', 'riya invite');
  await join(null, 'kai invite');
  const users = (await boss('/api/admin/users')).data.users, names = users.map(u => u.name);
  assert.ok(names.includes('Riya'));
  assert.ok(names.includes('kai invite'));
  assert.ok(names.includes('boss@example.com'));
  await c('/api/account/name', {method: 'POST', json: {name: 'Riya S'}});
  assert.ok((await boss('/api/admin/users')).data.users.some(u => u.name === 'Riya S'));
  const bm = await connectMac(env, boss);
  assert.ok((await bm('/api/mac/admin/users')).data.users.some(u => u.name === 'Riya S'));
});

test('devices: a Mac\'s own label is cleaned too; a Mac\'s token can neither list nor sign out devices', async () => {
  const web = await join('Lee'), mac = await connectMac(env, web);
  const id = (await env.db.prepare("SELECT id FROM users WHERE name = 'Lee'").first()).id;
  await env.db.prepare("UPDATE sessions SET label = ? WHERE user_id = ? AND kind = 'mac'").bind('Lee\u202E caM', id).run();
  const list = (await web('/api/devices')).data.devices, m = list.find(d => d.kind === 'mac');
  assert.equal(m.label, 'Lee caM');
  assert.doesNotMatch((await web('/link')).data, /\u202E/);
  assert.equal((await mac('/api/devices')).status, 401);
  const w = list.find(d => d.here);
  assert.equal((await mac('/api/devices/revoke', {method: 'POST', json: {id: w.id}})).status, 401);
  assert.equal((await web('/api/me')).status, 200);
});

test('Sign out ends this session in the cloud, not only the cookie; the others stay', async () => {
  const a = await join('Max'), id = (await env.db.prepare("SELECT id FROM users WHERE name = 'Max'").first()).id;
  const mac = await connectMac(env, a);
  const cookie = a.jar['__Host-crate'];
  assert.equal((await a('/auth/signout', {method: 'POST', json: {}})).status, 200);
  assert.equal((await a('/api/me')).status, 401);
  // the old cookie sent again (kept by another copy of the browser): refused too
  const again = env.client(); again.jar['__Host-crate'] = cookie;
  assert.equal((await again('/api/me')).status, 401);
  assert.equal((await mac('/api/mac/state')).status, 200);
  assert.equal((await env.db.prepare("SELECT count(*) n FROM sessions WHERE user_id = ? AND kind = 'web'").bind(id).first()).n, 0);
  // the page's Sign out only leaves once the cloud said so
  assert.match((await (await join('Nia'))('/link')).data, /\(await post\('\/auth\/signout'\)\)\.ok\) location\.href/);
});
