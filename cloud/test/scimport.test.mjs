// "Add a SoundCloud playlist" from the phone: the link waits in the cloud for the account's own Mac, which takes it
// (GET /api/mac/sc) and says how each playlist is coming along (POST /api/mac/sc), shown back on the phone.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac} from './harness.mjs';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

const SET = 'https://soundcloud.com/someone/sets/late-night-🌙';

test('the phone asks, its own Mac takes it once and reports; the phone sees it', async () => {
  const web = await signIn(env, 'sc1@example.com'), mac = await connectMac(env, web);
  assert.deepEqual((await web('/m/api/sc')).data, {asks: [], imports: []});
  const r = await web('/m/api/sc', {method: 'POST', json: {url: SET}});
  assert.equal(r.status, 200);
  assert.equal(r.data.asks.length, 1);
  assert.equal(r.data.asks[0].waiting, true);
  await web('/m/api/sc', {method: 'POST', json: {url: SET}});  // (the same link again: kept once)
  const got = (await mac('/api/mac/sc')).data.asks;
  assert.deepEqual(got.map(a => a.url), [SET]);
  const imports = [{id: '123', url: SET, title: 'Late Night 🌙 / B2B', n: 10, N: 14, coming: 2, unsure: 1, missing: 1,
    state: 'working', error: ''}];
  assert.equal((await mac('/api/mac/sc', {method: 'POST', json: {took: [{id: got[0].id}], imports}})).status, 200);
  assert.deepEqual((await mac('/api/mac/sc')).data.asks, []);  // (taken: never handed over twice)
  const seen = (await web('/m/api/sc')).data;
  assert.deepEqual(seen.asks, []);
  assert.deepEqual(seen.imports, imports);
});

test('a link the Mac could not add comes back to the phone with its reason', async () => {
  const web = await signIn(env, 'sc2@example.com'), mac = await connectMac(env, web);
  await web('/m/api/sc', {method: 'POST', json: {url: 'https://soundcloud.com/someone/a-single-track'}});
  const [a] = (await mac('/api/mac/sc')).data.asks;
  await mac('/api/mac/sc', {method: 'POST', json: {took: [{id: a.id, error: 'That link is one song, not a playlist.'}]}});
  const seen = (await web('/m/api/sc')).data;
  assert.equal(seen.asks[0].waiting, false);
  assert.equal(seen.asks[0].error, 'That link is one song, not a playlist.');
});

test('only SoundCloud links; only the account\'s own; only a Mac takes them', async () => {
  const web = await signIn(env, 'sc3@example.com'), mac = await connectMac(env, web);
  for (const url of ['', 'https://open.spotify.com/playlist/x', 'http://soundcloud.com/a/sets/b', 'https://soundcloud.com.evil.test/a', 42])
    assert.equal((await web('/m/api/sc', {method: 'POST', json: {url}})).status, 400);
  await web('/m/api/sc', {method: 'POST', json: {url: SET}});
  const other = await signIn(env, 'sc4@example.com'), otherMac = await connectMac(env, other);
  assert.deepEqual((await other('/m/api/sc')).data.asks, []);
  assert.deepEqual((await otherMac('/api/mac/sc')).data.asks, []);
  const [a] = (await mac('/api/mac/sc')).data.asks;
  await otherMac('/api/mac/sc', {method: 'POST', json: {took: [{id: a.id}]}});  // (another account's Mac: no effect)
  assert.equal((await mac('/api/mac/sc')).data.asks.length, 1);
  assert.equal((await web('/api/mac/sc')).status, 401);
  assert.equal((await mac('/m/api/sc')).status, 401);
  assert.equal((await web('/m/api/sc', {method: 'POST', json: {url: SET}, headers: {Origin: 'https://evil.test'}})).status, 403);
  for (const json of [{took: 'x'}, {imports: {}}, 'x'])
    assert.equal((await mac('/api/mac/sc', {method: 'POST', json})).status, 400);
});

test('at most 20 waiting; deleting the account takes them', async () => {
  const web = await signIn(env, 'sc5@example.com');
  for (let i = 0; i < 20; i++)
    assert.equal((await web('/m/api/sc', {method: 'POST', json: {url: SET + i}})).status, 200);
  assert.equal((await web('/m/api/sc', {method: 'POST', json: {url: SET + 'x'}})).status, 429);
  const id = (await env.db.prepare("SELECT id FROM users WHERE email = 'sc5@example.com'").first()).id;
  assert.equal((await web('/api/account/delete', {method: 'POST'})).status, 200);
  assert.equal((await env.db.prepare('SELECT count(*) n FROM sc_asks WHERE user_id = ?').bind(id).first()).n, 0);
});

test('the gray x clears an ask for good, only on its own account; taken asks go after 30 days', async () => {
  const web = await signIn(env, 'sc6@example.com'), mac = await connectMac(env, web);
  await web('/m/api/sc', {method: 'POST', json: {url: 'https://soundcloud.com/someone/one-song'}});
  const [a] = (await mac('/api/mac/sc')).data.asks;
  await mac('/api/mac/sc', {method: 'POST', json: {took: [{id: a.id, error: 'That link is one song, not a playlist.'}]}});
  const other = await signIn(env, 'sc7@example.com');
  assert.equal((await other('/m/api/sc/clear', {method: 'POST', json: {id: a.id}})).status, 404);  // (not theirs)
  assert.equal((await web('/m/api/sc')).data.asks.length, 1);
  for (const json of [{id: 'x'}, {}, 'x'])
    assert.equal((await web('/m/api/sc/clear', {method: 'POST', json})).status, 400);
  assert.equal((await web('/m/api/sc/clear', {method: 'POST', json: {id: a.id}, headers: {Origin: 'https://evil.test'}})).status, 403);
  const r = await web('/m/api/sc/clear', {method: 'POST', json: {id: a.id}});
  assert.equal(r.status, 200);
  assert.deepEqual(r.data.asks, []);
  assert.deepEqual((await web('/m/api/sc')).data.asks, []);
  assert.equal((await web('/m/api/sc/clear', {method: 'POST', json: {id: a.id}})).status, 404);
  await web('/m/api/sc', {method: 'POST', json: {url: SET}});
  const [b] = (await mac('/api/mac/sc')).data.asks;
  await mac('/api/mac/sc', {method: 'POST', json: {took: [{id: b.id}]}});
  await env.db.prepare('UPDATE sc_asks SET taken = taken - 31 * 86400 WHERE id = ?').bind(b.id).run();
  await mac('/api/mac/sc', {method: 'POST', json: {}});
  assert.equal((await env.db.prepare('SELECT count(*) n FROM sc_asks WHERE id = ?').bind(b.id).first()).n, 0);
});
