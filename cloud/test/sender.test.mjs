// One Mac sends an account's songs at a time (POST /api/mac/sender, sender.js): the first one keeps its turn while it
// checks in; a second Mac is told which Mac is sending; it takes over once the first is quiet or leaves. How far the
// sending Mac is (/api/mac/progress) keeps the turn beside it.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn} from './harness.mjs';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

async function macNamed(web, label) {
  const mac = env.client();
  const d = (await mac('/auth/device', {method: 'POST', json: {label}, headers: {Origin: undefined}})).data;
  await web('/link', {method: 'POST', form: {code: d.user_code}});
  const tok = (await mac('/auth/device/token', {method: 'POST', json: {device_code: d.device_code}})).data.token;
  return (path, o = {}) => mac(path, {...o, headers: {Authorization: `Bearer ${tok}`, ...(o.headers || {})}});
}
const turn = (mac, json = {}) => mac('/api/mac/sender', {method: 'POST', json}).then(r => r.data);

test('the first Mac sends; the second is told which one is; it takes over once the first is quiet', async () => {
  const web = await signIn(env, 'two@example.com'), a = await macNamed(web, 'Studio-iMac.local'), b = await macNamed(web, 'MacBook Air');
  assert.deepEqual(await turn(a), {ok: true});
  assert.deepEqual(await turn(b), {ok: false, by: 'Studio-iMac'});
  assert.deepEqual(await turn(a), {ok: true});  // (its next run: still its turn)
  await a('/api/mac/progress', {method: 'POST', json: {n: 5, N: 40, sending: true}});  // (how far keeps the turn)
  assert.deepEqual(await turn(b), {ok: false, by: 'Studio-iMac'});
  assert.deepEqual({n: (await web('/api/me')).data.mac.n, sending: (await web('/api/me')).data.mac.sending}, {n: 5, sending: true});
  await env.db.prepare("UPDATE users SET mac_progress = json_set(mac_progress, '$.until', 1) WHERE email = ?").bind('two@example.com').run();
  assert.deepEqual(await turn(b), {ok: true});  // (the first one quiet past its turn: asleep or off)
  assert.deepEqual(await turn(a), {ok: false, by: 'MacBook Air'});
  assert.equal((await web('/api/me')).data.mac.N, 40);  // (how far stays)
  assert.deepEqual(await turn(b, {release: true}), {ok: true});  // (Leave: the other one can send at once)
  assert.deepEqual(await turn(a), {ok: true});
});

test('a turn before any progress leaves the phone with none; another account is its own', async () => {
  const web = await signIn(env, 'solo@example.com'), a = await macNamed(web, 'Solo Mac');
  assert.deepEqual(await turn(a), {ok: true});
  assert.equal((await web('/api/me')).data.mac, null);
  const other = await signIn(env, 'else@example.com'), c = await macNamed(other, 'Their Mac');
  assert.deepEqual(await turn(c), {ok: true});
  assert.deepEqual(await turn(a, {release: true}), {ok: true});  // (releasing never touches another account's)
  assert.deepEqual(await turn(c), {ok: true});
});

test('only a connected Mac, and only a plain body', async () => {
  const web = await signIn(env, 'bad@example.com'), a = await macNamed(web, 'Mac');
  assert.equal((await web('/api/mac/sender', {method: 'POST', json: {}})).status, 401);
  assert.equal((await a('/api/mac/sender', {method: 'POST', json: {release: 'yes'}})).status, 400);
});
