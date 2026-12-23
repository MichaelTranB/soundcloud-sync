// Sync history away from home: the Mac tells its history (POST /api/mac/safe), the phone's Undo waits in the cloud,
// one at a time, for that Mac (GET /api/mac/state's safe), which says it took it; "needs your Mac" while it's away.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac} from './harness.mjs';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

const T = Date.now() / 1000;
const STATE = {rows: [{id: 's2', at: T, libs: ['rekordbox', 'USB'], sticks: ['LEXAR'], size: 3000, undone: false, redo: false, rest: false},
  {id: 's1', at: T - 60.5, libs: ['Engine DJ'], sticks: [], size: 2e6, undone: true, redo: true, rest: false}],
  rest: null, later: [], undo: {at: T - 30, running: false, said: '', redo: false, kept: 2, left: []}};
const report = (mac, body) => mac('/api/mac/safe', {method: 'POST', json: {mac: 'tag1', state: STATE, ...body}});
const undo = (web, id = 's2', redo = false) => web('/m/api/safe', {method: 'POST', json: {op: 'undo', id, redo}});

test('the Mac tells its history, the phone asks once, the Mac takes it once and answers', async () => {
  const web = await signIn(env, 'safe1@example.com'), mac = await connectMac(env, web);
  assert.deepEqual((await web('/m/api/safe')).data, {rows: [], rest: null, later: [], relay: true, ago: null, wait: null});
  const r0 = await undo(web);
  assert.equal(r0.status, 409);
  assert.match(r0.data.error, /needs your Mac/);  // (never told by a Mac: nothing kept)
  assert.equal((await report(mac)).status, 200);
  const seen = (await web('/m/api/safe')).data;
  assert.deepEqual(seen.rows, STATE.rows);
  assert.deepEqual(seen.undo, STATE.undo);
  assert.equal(seen.wait, null);
  assert.ok(seen.ago <= 2);
  const r = await undo(web, 's1', true);
  assert.equal(r.status, 200);
  assert.deepEqual([r.data.wait.op, r.data.wait.id, r.data.wait.redo], ['undo', 's1', true]);
  const again = await undo(web);  // (a second press while one waits: refused, the first kept as it was)
  assert.equal(again.status, 409);
  assert.equal((await web('/m/api/safe')).data.wait.id, 's1');
  const got = (await mac('/api/mac/state')).data.safe;
  assert.deepEqual([got.n, got.op, got.id, got.redo, got.mac], [r.data.wait.n, 'undo', 's1', true, 'tag1']);
  await report(mac, {took: {n: got.n}, state: {...STATE, undo: {...STATE.undo, at: T + 1, running: true, redo: true}}});
  assert.equal((await mac('/api/mac/state')).data.safe, undefined);  // (taken: never handed over twice)
  const after = (await web('/m/api/safe')).data;
  assert.equal(after.wait, null);
  assert.deepEqual(after.took, {n: got.n});
  assert.equal(after.undo.running, true);
  assert.equal((await undo(web)).data.error, 'An Undo is already running');
});

test('the Mac\'s reason it could not, back on the phone; the rest only while one stopped partway', async () => {
  const web = await signIn(env, 'safe2@example.com'), mac = await connectMac(env, web);
  await report(mac);
  assert.equal((await web('/m/api/safe', {method: 'POST', json: {op: 'rest'}})).data.error, 'Nothing left to undo');
  assert.equal((await undo(web, 'gone')).data.error, 'That sync can\'t be undone any more');
  const n = (await undo(web)).data.wait.n;
  await report(mac, {took: {n, error: 'Close rekordbox first'}});
  assert.deepEqual((await web('/m/api/safe')).data.took, {n, error: 'Close rekordbox first'});
  await report(mac, {state: {...STATE, rows: [{...STATE.rows[0], rest: true}], rest: 's2', later: [{id: 's3', at: T, n: 4}]}});
  const r = await web('/m/api/safe', {method: 'POST', json: {op: 'rest'}});
  assert.equal(r.status, 200);
  assert.deepEqual([r.data.wait.op, r.data.later], ['rest', [{id: 's3', at: T, n: 4}]]);
});

test('a Mac away for half an hour: "needs your Mac"; an ask no Mac took in a day is let go', async () => {
  const web = await signIn(env, 'safe3@example.com'), mac = await connectMac(env, web);
  await report(mac);
  const id = (await env.db.prepare('SELECT id FROM users WHERE email = ?').bind('safe3@example.com').first()).id;
  await env.db.prepare('UPDATE users SET safe_at = safe_at - 1801 WHERE id = ?').bind(id).run();
  const r = await undo(web);
  assert.equal(r.status, 409);
  assert.equal(r.data.error, 'That needs your Mac: open The Crate on it.');
  await report(mac);
  assert.equal((await undo(web)).status, 200);
  assert.equal((await undo(web)).status, 409);
  await env.db.prepare(`UPDATE users SET safe_ask = json_set(safe_ask, '$.at', json_extract(safe_ask, '$.at') - 86401) WHERE id = ?`).bind(id).run();
  assert.equal((await undo(web, 's1')).status, 200);
  assert.equal((await web('/m/api/safe')).data.wait.id, 's1');
});

test('two presses at once: one kept', async () => {
  const web = await signIn(env, 'safe4@example.com'), mac = await connectMac(env, web);
  await report(mac);
  const got = await Promise.all([undo(web), undo(web, 's1', true), undo(web)]);
  assert.deepEqual(got.map(r => r.status).sort(), [200, 409, 409]);
});

test('only the account\'s own; only its Mac reports and takes; bad bodies refused', async () => {
  const web = await signIn(env, 'safe5@example.com'), mac = await connectMac(env, web);
  const other = await signIn(env, 'safe6@example.com'), otherMac = await connectMac(env, other);
  await report(mac);
  assert.deepEqual((await other('/m/api/safe')).data.rows, []);  // (another account sees none of it)
  const n = (await undo(web)).data.wait.n;
  assert.equal((await otherMac('/api/mac/state')).data.safe, undefined);
  await report(otherMac, {took: {n}});  // (another account's Mac: no effect on this one's ask)
  assert.equal((await mac('/api/mac/state')).data.safe.n, n);
  assert.equal((await web('/api/mac/safe', {method: 'POST', json: {state: STATE}})).status, 401);
  assert.equal((await mac('/m/api/safe')).status, 401);
  assert.equal((await web('/m/api/safe', {method: 'POST', json: {op: 'undo', id: 's2'}, headers: {Origin: 'https://evil.test'}})).status, 403);
  for (const json of [{op: 'go'}, {op: 'undo'}, {op: 'undo', id: 'x'.repeat(81)}, {op: 'undo', id: 7}, 'x'])
    assert.equal((await web('/m/api/safe', {method: 'POST', json})).status, 400);
  for (const json of [{}, {state: []}, {state: STATE, took: {n: 'x'}}, {state: STATE, took: 5}, 'x'])
    assert.equal((await mac('/api/mac/safe', {method: 'POST', json})).status, 400);
  await mac('/api/mac/safe', {method: 'POST', json: {state: {rows: [{id: 'z', at: 'soon', libs: 'rekordbox', size: -1, extra: '<b>'}],
    undo: {said: 5, left: [1, 'a']}, held: [{rel: 'secret.aiff'}]}}});
  const s = (await web('/m/api/safe')).data;  // (kept only to what the phone shows, each as its kind)
  assert.deepEqual(s.rows, [{id: 'z', at: 0, libs: [], sticks: [], size: 0, undone: false, redo: false, rest: false}]);
  assert.deepEqual(s.undo, {at: 0, running: false, said: '', redo: false, kept: 0, left: ['a']});
  assert.equal(s.held, undefined);
});
