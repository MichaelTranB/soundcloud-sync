// "Which songs on this phone?": the account's answer, kept in the cloud (POST /api/account/songs), seen by the phone
// (/api/me's choice) and the Mac (/api/mac/state's choice), null until it's chosen; only the account's own.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac, sha} from './harness.mjs';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

test('nothing chosen at first; a choice is kept and seen by the phone and the Mac', async () => {
  const web = await signIn(env, 'pat@example.com'), mac = await connectMac(env, web);
  assert.equal((await web('/api/me')).data.choice, null);
  assert.equal((await mac('/api/mac/state')).data.choice, null);
  let r = await web('/api/account/songs', {method: 'POST', json: {lists: ['JL 🐉', 'JL 🐉', 'House']}});
  assert.equal(r.status, 200);
  assert.deepEqual(r.data.choice, {lists: ['JL 🐉', 'House']});
  assert.deepEqual((await web('/api/me')).data.choice, {lists: ['JL 🐉', 'House']});
  assert.deepEqual((await mac('/api/mac/state')).data.choice, {lists: ['JL 🐉', 'House']});
  await web('/api/account/songs', {method: 'POST', json: {all: true}});
  assert.deepEqual((await mac('/api/mac/state')).data.choice, {all: true});
  const other = await signIn(env, 'kim@example.com');  // (another account's stays its own)
  assert.equal((await other('/api/me')).data.choice, null);
});

test('only the phone chooses, and only all or some playlists by name', async () => {
  const web = await signIn(env, 'lee@example.com'), mac = await connectMac(env, web);
  assert.equal((await mac('/api/account/songs', {method: 'POST', json: {all: true}})).status, 401);
  for (const json of [{}, {all: false}, {lists: []}, {lists: ['']}, {lists: [3]}, {lists: 'JL'}, {lists: Array(201).fill('x')}])
    assert.equal((await web('/api/account/songs', {method: 'POST', json})).status, 400);
  assert.equal((await web('/api/me')).data.choice, null);
});

test('a song sent again with no aac keeps the sound already up (a new Mac before the choice); only null takes it out', async () => {
  const web = await signIn(env, 'kit@example.com'), mac = await connectMac(env, web);
  const data = 'aac-bytes-of-kit', s = await sha(data);
  await mac(`/api/mac/blob?sha=${s}&kind=aac`, {method: 'PUT', raw: data,
    headers: {'Content-Type': 'application/octet-stream', 'Content-Length': String(Buffer.byteLength(data))}});
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'K.aiff', hash: 'h1', aac: s}]}});
  assert.equal((await web('/m/aac?f=K.aiff')).status, 302);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'K.aiff', hash: 'h2'}]}});
  assert.equal((await web('/m/aac?f=K.aiff')).status, 302);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'K.aiff', hash: 'h3', aac: null}]}});
  assert.equal((await web('/m/aac?f=K.aiff')).status, 404);
});
