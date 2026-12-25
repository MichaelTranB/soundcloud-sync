// One Mac sends an account's songs at a time (POST /api/mac/sender, sender.js): the first one keeps its turn while it
// sends; a second Mac is told which Mac is sending (and sees it in its state, asking nothing); it takes over once the
// first is quiet or leaves. A Mac is known by its own tag, so signing in again keeps its turn. How far the sending Mac
// is (/api/mac/progress) keeps the turn beside it. Two Macs' playlists: each replaces only its own (putLists).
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
const A = 'a'.repeat(16), B = 'b'.repeat(16);

test('the first Mac sends; the second is told which one is; it takes over once the first is quiet', async () => {
  const web = await signIn(env, 'two@example.com'), a = await macNamed(web, 'x'), b = await macNamed(web, 'y');
  const ta = {mac: A, label: 'Studio-iMac.local'}, tb = {mac: B, label: 'MacBook Air'};
  assert.equal((await a('/api/mac/state')).data.turn, undefined);  // (nobody sending)
  assert.deepEqual(await turn(a, ta), {ok: true});
  assert.deepEqual((await b('/api/mac/state')).data.turn, {by: A, label: 'Studio-iMac'});  // (seen without asking)
  assert.deepEqual(await turn(b, tb), {ok: false, by: 'Studio-iMac'});
  assert.deepEqual(await turn(a, ta), {ok: true});  // (its next batch: still its turn)
  await a('/api/mac/progress', {method: 'POST', json: {n: 5, N: 40, sending: true}});  // (how far keeps the turn)
  assert.deepEqual(await turn(b, tb), {ok: false, by: 'Studio-iMac'});
  assert.deepEqual({n: (await web('/api/me')).data.mac.n, sending: (await web('/api/me')).data.mac.sending}, {n: 5, sending: true});
  await env.db.prepare("UPDATE users SET mac_progress = json_set(mac_progress, '$.until', 1) WHERE email = ?").bind('two@example.com').run();
  assert.equal((await b('/api/mac/state')).data.turn, undefined);  // (past its turn: no one's)
  assert.deepEqual(await turn(b, tb), {ok: true});  // (the first one quiet past its turn: done, asleep or off)
  assert.deepEqual(await turn(a, ta), {ok: false, by: 'MacBook Air'});
  assert.equal((await web('/api/me')).data.mac.N, 40);  // (how far stays)
  assert.deepEqual(await turn(a, {release: true, mac: A}), {ok: true});  // (a release by a Mac not sending: nothing)
  assert.deepEqual(await turn(a, ta), {ok: false, by: 'MacBook Air'});
  assert.deepEqual(await turn(b, {release: true, mac: B}), {ok: true});  // (Leave: the other one can send at once)
  assert.deepEqual(await turn(a, ta), {ok: true});
});

test('a Mac signed in again keeps its own turn, never told it is the one sending', async () => {
  const web = await signIn(env, 'again@example.com'), a = await macNamed(web, 'first');
  assert.deepEqual(await turn(a, {mac: A, label: 'Studio-iMac'}), {ok: true});
  const a2 = await macNamed(web, 'second');  // (its token refused, so it signed in again: a new session, the same Mac)
  assert.deepEqual(await turn(a2, {mac: A, label: 'Studio-iMac'}), {ok: true});
  assert.equal((await a2('/api/mac/state')).data.turn.by, A);
  const b = await macNamed(web, 'other');
  assert.deepEqual(await turn(b, {mac: B, label: 'MacBook Air'}), {ok: false, by: 'Studio-iMac'});
  assert.deepEqual(await turn(b, {}), {ok: false, by: 'Studio-iMac'});  // (a Mac from before tags: known by its session)
  assert.deepEqual(await turn(a2, {mac: A}), {ok: true});  // (no name said: kept as "Mac")
  assert.deepEqual(await turn(b, {mac: B}), {ok: false, by: 'Mac'});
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
  for (const json of [{mac: 'ABC'}, {mac: 'g'.repeat(16)}, {mac: A, label: 3}, {mac: A, label: 'x'.repeat(101)}])
    assert.equal((await a('/api/mac/sender', {method: 'POST', json})).status, 400, JSON.stringify(json));
});

const sha = async s => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s)))]
  .map(x => x.toString(16).padStart(2, '0')).join('');
const put = async (mac, lists, tag) => (await mac('/api/mac/lists', {method: 'POST',
  json: {lists, hash: await sha(JSON.stringify(lists)), ...(tag ? {mac: tag} : {})}}));
const shown = async web => (await web('/api/dj/playlists')).data.lists.map(l => [l.name, l.files]);

test("two Macs' playlists: each replaces only its own; one both have shows both Macs' songs", async () => {
  const web = await signIn(env, 'lists2@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  let r = await put(a, [{name: 'All songs', files: ['a1.mp3', 'a2.mp3']}, {name: 'Techno', files: ['a1.mp3']}], A);
  assert.equal(r.status, 200);
  assert.equal(r.data.hash, (await a('/api/mac/state')).data.lists);  // (one Mac alone: its own hash)
  r = await put(b, [{name: 'All songs', files: ['b1.mp3', 'a2.mp3']}, {name: 'House', files: ['b1.mp3']}], B);
  assert.equal(r.status, 200);
  const h = (await a('/api/mac/state')).data.lists;
  assert.equal(r.data.hash, h);
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3', 'a2.mp3', 'b1.mp3']], ['Techno', ['a1.mp3']], ['House', ['b1.mp3']]]);
  // A sends its own again (the cloud's changed): the same file, so neither sends again after
  r = await put(a, [{name: 'All songs', files: ['a1.mp3', 'a2.mp3']}, {name: 'Techno', files: ['a1.mp3']}], A);
  assert.equal(r.data.hash, h);
  // A deletes a song and its Techno list: only A's part goes; B's songs and lists stay
  r = await put(a, [{name: 'All songs', files: ['a2.mp3']}], A);
  assert.deepEqual(await shown(web), [['All songs', ['a2.mp3', 'b1.mp3']], ['House', ['b1.mp3']]]);
  r = await put(b, [{name: 'House', files: ['b1.mp3', 'b2.mp3']}], B);  // (B's All songs gone: A's stays)
  assert.deepEqual(await shown(web), [['All songs', ['a2.mp3']], ['House', ['b1.mp3', 'b2.mp3']]]);
  const p = JSON.parse((await env.db.prepare('SELECT mac_progress FROM users WHERE email = ?').bind('lists2@example.com').first()).mac_progress);
  assert.deepEqual(p.lby, [A, B].sort());
  // the bytes counted are the file R2 keeps
  const u = await env.db.prepare('SELECT lists_bytes FROM users WHERE email = ?').bind('lists2@example.com').first();
  assert.equal(u.lists_bytes, new TextEncoder().encode(JSON.stringify((await web('/api/dj/playlists')).data)).byteLength);
});

test('a Mac from before tags replaces the lists as before; the first tagged copy replaces those', async () => {
  const web = await signIn(env, 'lists0@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  await put(a, [{name: 'Old', files: ['o.mp3']}]);
  assert.deepEqual(await shown(web), [['Old', ['o.mp3']]]);
  await put(a, [{name: 'All songs', files: ['a1.mp3']}], A);  // (the same Mac, updated: its old lists go)
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3']]]);
  await put(b, [{name: 'Mine', files: ['b1.mp3']}], B);
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3']], ['Mine', ['b1.mp3']]]);
  assert.equal((await a('/api/mac/lists', {method: 'POST', json: {lists: [], hash: 'c'.repeat(64), mac: 'nope'}})).status, 400);
});

test("two Macs' tags: the phone gets both Macs' names; each Mac replaces only its own; a Mac that leaves takes its own", async () => {
  const web = await signIn(env, 'tags2@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  const la = [{name: 'All songs', files: ['a1.mp3']}], lb = [{name: 'All songs', files: ['b1.mp3']}];
  const putT = async (mac, lists, tag, tags) => mac('/api/mac/lists', {method: 'POST',
    json: {lists, hash: await sha(JSON.stringify([lists, tags])), mac: tag, tags}});
  const names = async () => (await web('/api/dj/playlists')).data.tags;
  await putT(a, la, A, {'0a': 'Mood: Dark'});
  assert.deepEqual(await names(), {'0a': 'Mood: Dark'});
  let r = await putT(b, lb, B, {'0b': 'Set: Warmup'});
  assert.deepEqual(await names(), {'0a': 'Mood: Dark', '0b': 'Set: Warmup'});
  const h = r.data.hash;
  r = await putT(a, la, A, {'0a': 'Mood: Dark'});  // (A sends its own again: the same file, so neither sends again)
  assert.equal(r.data.hash, h);
  await putT(a, la, A, {'0a': 'Mood: Darker'});  // (A renames its tag: B's stays)
  assert.deepEqual(await names(), {'0a': 'Mood: Darker', '0b': 'Set: Warmup'});
  await putT(b, lb, B, {});  // (B's tags all gone: A's stay)
  assert.deepEqual(await names(), {'0a': 'Mood: Darker'});
  await putT(b, lb, B, {'0b': 'Set: Warmup'});
  assert.deepEqual(await turn(b, {release: true, mac: B}), {ok: true});  // (B's Disconnect)
  await putT(a, la, A, {'0a': 'Mood: Darker'});
  assert.deepEqual(await names(), {'0a': 'Mood: Darker'});
});

const progressOf = async email => JSON.parse((await env.db.prepare('SELECT mac_progress FROM users WHERE email = ?').bind(email).first()).mac_progress);

test('a Mac that leaves takes its playlists with it: the other Mac sends its own again; a Mac alone leaves the phone its last ones', async () => {
  const web = await signIn(env, 'lists3@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  const mine = [{name: 'All songs', files: ['a1.mp3']}, {name: 'Techno', files: ['a1.mp3']}];
  await put(a, mine, A);
  await put(b, [{name: 'All songs', files: ['b1.mp3']}, {name: 'House', files: ['b1.mp3']}], B);
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3', 'b1.mp3']], ['Techno', ['a1.mp3']], ['House', ['b1.mp3']]]);
  assert.deepEqual(await turn(b, {release: true, mac: B}), {ok: true});  // (B's Disconnect)
  assert.equal((await a('/api/mac/state')).data.lists ?? null, null);  // (so A sends its own again)
  let p = await progressOf('lists3@example.com');
  assert.deepEqual([p.lby, Object.keys(p.lat)], [[A], [A]]);
  const r = await put(a, mine, A);
  assert.equal(r.data.hash, await sha(JSON.stringify(mine)));  // (A alone now: its own lists, as one Mac's)
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3']], ['Techno', ['a1.mp3']]]);
  assert.deepEqual(await turn(a, {release: true, mac: A}), {ok: true});  // (the last Mac leaves: the phone keeps them)
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3']], ['Techno', ['a1.mp3']]]);
  p = await progressOf('lists3@example.com');
  assert.deepEqual([p.lby, p.lat], [[], {}]);
});

test("a Mac quiet for STALE_DAYS has its playlists go at the next Mac's put, never the Mac sending them", async () => {
  const web = await signIn(env, 'lists4@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  const mine = [{name: 'All songs', files: ['a1.mp3']}], theirs = [{name: 'All songs', files: ['b1.mp3']}, {name: 'House', files: ['b1.mp3']}];
  const day = Math.floor(Date.now() / 86400000), set = (k, v) => env.db.prepare(
    "UPDATE users SET mac_progress = json_set(mac_progress, '$.lat." + k + "', ?) WHERE email = ?").bind(v, 'lists4@example.com').run();
  await put(a, mine, A);
  await put(b, theirs, B);
  await env.db.prepare("UPDATE users SET mac_progress = json_remove(mac_progress, '$.lat') WHERE email = ?").bind('lists4@example.com').run();
  await put(a, [{name: 'All songs', files: ['a1.mp3', 'a2.mp3']}], A);  // (from before the days were kept: both stay)
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3', 'a2.mp3', 'b1.mp3']], ['House', ['b1.mp3']]]);
  assert.deepEqual((await progressOf('lists4@example.com')).lat, {[A]: day, [B]: day});
  await set(B, day - 59);  // (quiet, but not long enough)
  await put(a, mine, A);
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3', 'b1.mp3']], ['House', ['b1.mp3']]]);
  await set(B, day - 61);  // (that Mac given away, or set up again under a new install)
  await set(A, day - 100);  // (and the sending Mac itself long quiet: its own always stay)
  await put(a, mine, A);
  assert.deepEqual(await shown(web), [['All songs', ['a1.mp3']]]);
  const p = await progressOf('lists4@example.com');
  assert.deepEqual([p.lby, p.lat], [[A], {[A]: day}]);
});

test("the SoundCloud playlists' own track lists: in their order with the songs still on their way, each Mac's its own", async () => {
  const web = await signIn(env, 'imports2@example.com'), a = await macNamed(web, 'a'), b = await macNamed(web, 'b');
  assert.equal((await a('/api/mac/state')).data.imports, true);
  const way = {t: 'Second', a: 'Artist', url: 'https://soundcloud.com/artist/second'};
  const list = (id, name, items) => ({id, name, url: 'https://soundcloud.com/dj/sets/' + id, items});
  const send = async (mac, tag, imports) => mac('/api/mac/lists', {method: 'POST',
    json: {lists: [{name: 'All songs', files: ['a1.mp3']}], hash: await sha(JSON.stringify(imports) + tag), mac: tag, imports}});
  const shown = async w => ((await w('/api/dj/playlists')).data.imports || []).map(i => [i.name, i.items]);
  assert.equal((await send(a, A, [list('one', 'Preshow', [way, 'a1.mp3', 'a2.mp3'])])).status, 200);
  assert.deepEqual(await shown(web), [['Preshow', [way, 'a1.mp3', 'a2.mp3']]]);
  await send(b, B, [list('two', 'Late', ['b1.mp3'])]);
  assert.deepEqual((await shown(web)).map(x => x[0]).sort(), ['Late', 'Preshow']);
  await send(a, A, [list('one', 'Preshow', ['a3.mp3', 'a1.mp3', 'a2.mp3'])]);  // (it came in: in its place; B's stays)
  assert.deepEqual(new Map(await shown(web)).get('Preshow'), ['a3.mp3', 'a1.mp3', 'a2.mp3']);
  await send(a, A, null);  // (a Mac that couldn't read its own this time: its last ones stay, and the other's)
  assert.deepEqual(new Map(await shown(web)), new Map([['Preshow', ['a3.mp3', 'a1.mp3', 'a2.mp3']], ['Late', ['b1.mp3']]]));
  await send(a, A, []);
  assert.deepEqual((await shown(web)).map(x => x[0]), ['Late']);
  const alone = await signIn(env, 'imports4@example.com'), only = await macNamed(alone, 'only');  // (the same with one Mac)
  await send(only, A, [list('one', 'Preshow', ['a1.mp3'])]);
  assert.equal((await send(only, A, null)).status, 200);
  assert.deepEqual(await shown(alone), [['Preshow', ['a1.mp3']]]);
  await send(only, A, [list('one', 'Preshow', ['a2.mp3'])]);
  assert.deepEqual(await shown(alone), [['Preshow', ['a2.mp3']]]);
  const other = await signIn(env, 'imports3@example.com');  // (another account never sees them)
  assert.deepEqual((await other('/api/dj/playlists')).data.imports || [], []);
  for (const bad of ['x', [{id: 'a b', name: 'x', items: []}], [{id: 'a', name: '', items: []}], [{id: 'a', name: 'x'}]])
    assert.equal((await send(a, A, bad)).status, 400, JSON.stringify(bad));
  await send(a, A, [list('one', 'Preshow', ['', 'x'.repeat(5000), {t: 5}, {t: 'No link', a: '', url: 'javascript:1'}, 'ok.mp3'])]);
  assert.deepEqual(new Map(await shown(web)).get('Preshow'), [{t: 'No link', a: '', url: ''}, 'ok.mp3']);
});
