// How far the Mac is in sending its songs: told by the Mac (POST /api/mac/progress), shown by the phone (/api/me's
// mac: {n, N, sending, ago}), only the account's own.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac} from './harness.mjs';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

test('the Mac says how far it is and the phone sees it; nothing before it ever did', async () => {
  const web = await signIn(env, 'pat@example.com'), mac = await connectMac(env, web);
  assert.equal((await web('/api/me')).data.mac, null);
  const r = await mac('/api/mac/progress', {method: 'POST', json: {n: 120, N: 2400, sending: true}});
  assert.equal(r.status, 200);
  const me = (await web('/api/me')).data.mac;
  assert.deepEqual({n: me.n, N: me.N, sending: me.sending}, {n: 120, N: 2400, sending: true});
  assert.ok(me.ago >= 0 && me.ago < 5);
  await mac('/api/mac/progress', {method: 'POST', json: {n: 2400, N: 2400, sending: false}});
  assert.equal((await web('/api/me')).data.mac.sending, false);
  const other = await signIn(env, 'kim@example.com');  // (another account never sees it)
  assert.equal((await other('/api/me')).data.mac, null);
});

test('only a connected Mac, and only plain numbers', async () => {
  const web = await signIn(env, 'lee@example.com'), mac = await connectMac(env, web);
  assert.equal((await web('/api/mac/progress', {method: 'POST', json: {n: 1, N: 2, sending: true}})).status, 401);
  for (const json of [{n: -1, N: 2, sending: true}, {n: 1, N: 'x', sending: true}, {n: 1, N: 2}, {n: 1.5, N: 2, sending: false}])
    assert.equal((await mac('/api/mac/progress', {method: 'POST', json})).status, 400);
  await mac('/api/mac/progress', {method: 'POST', json: {n: 9, N: 2, sending: true}});  // (never more than all)
  assert.equal((await web('/api/me')).data.mac.n, 2);
});
