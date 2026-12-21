// The beat grid set on the phone (m.html's Grid row): checked, into the song at once for other phones, on to the Mac
// with the grid it started from; both changed: the newer wins, Swap gives the other; Undo puts it back.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac} from './harness.mjs';
import {slimGrid, sameGrid} from '../src/library.js';

let env;
before(async () => { env = await start(); });
after(() => env.stop());

const pad = (ms, name = '') => ({ms, name, color: '#28e214'});
const pads8 = (...xs) => [...xs, ...Array(8 - xs.length).fill(null)];
const G1 = {bpm: 124, t0: 0.1, b0: 1}, G2 = {bpm: 124, t0: 0.25, b0: 1}, G3 = {bpm: 126, t0: 0.3, b0: 2};

test('slimGrid keeps a grid and refuses what is not one; sameGrid as gridedit.same', () => {
  assert.deepEqual(slimGrid({bpm: 124.004, t0: 0.123456, b0: 2, x: 1}), {bpm: 124, t0: 0.1235, b0: 2});
  for (const bad of [null, 'x', {bpm: 19, t0: 0, b0: 1}, {bpm: 401, t0: 0, b0: 1}, {bpm: 120, t0: -1, b0: 1},
    {bpm: 120, t0: Infinity, b0: 1}, {bpm: 120, t0: 0, b0: 0}, {bpm: 120, t0: 0, b0: 5}, {bpm: 120, t0: 0, b0: 1.5},
    {bpm: '120', t0: 0, b0: 1}, {bpm: NaN, t0: 0, b0: 1}])
    assert.equal(slimGrid(bad), null, JSON.stringify(bad));
  assert.ok(sameGrid(G1, {...G1, t0: 0.1 + 4 * 60 / 124}));  // a bar on: the same grid
  assert.ok(sameGrid(G1, {...G1, t0: 0.1015}));               // within 2 ms
  assert.ok(!sameGrid(G1, G2) && !sameGrid(G1, {...G1, bpm: 124.02}) && !sameGrid(G1, null) && sameGrid(null, null));
});

test('phone grid: into the song for other phones, to the Mac with its base, kept on top of an older Mac push', async () => {
  const web = await signIn(env, 'grid@example.com'), mac = await connectMac(env, web);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'G.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}, grid: G1}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  const edit = (id, grid, gbase, t = Date.now() / 1000) => ({id, f: 'G.mp3', t, base, pads: base.pads, mem: [], grid, gbase});
  const hash = async () => (await env.db.prepare("SELECT hash FROM songs WHERE f = 'G.mp3'").first()).hash;
  const r = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('g1', G2, G1)]}});
  assert.deepEqual([r.data.done, r.data.conflicts], [['g1'], []]);
  assert.deepEqual(r.data.packs['G.mp3'].grid, G2);
  assert.deepEqual((await web('/m/api/pack?f=G.mp3')).data.cues.grid, G2);  // (another phone sees it)
  assert.equal(await hash(), null);  // (the Mac sends its own again once it has merged it)
  const eds = (await mac('/api/mac/edits?since=0')).data.edits;
  assert.equal(eds.length, 1);
  assert.deepEqual([eds[0].grid, eds[0].gbase, eds[0].source], [G2, G1, 'phone']);
  // the Mac pushes before it took g1: the phone's grid stays on top
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'G.mp3', hash: 'h1', cues: {'hot:A': pad(1000, 'A')}, grid: G1}]}});
  assert.deepEqual((await web('/m/api/pack?f=G.mp3')).data.cues.grid, G2);
  assert.equal(await hash(), null);
  // it took it: its own grid from then on
  await mac('/api/mac/songs', {method: 'POST', json: {ack: eds[0].seq, songs: [{f: 'G.mp3', hash: 'h2', cues: {'hot:A': pad(1000, 'A')}, grid: G2}]}});
  assert.equal(await hash(), 'h2');

  // a bad grid is never stored; the edit still goes in
  const bad = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('g2', {bpm: 900, t0: 0, b0: 1}, G2)]}});
  assert.deepEqual(bad.data.done, ['g2']);
  assert.deepEqual(bad.data.packs['G.mp3'].grid, G2);
  assert.equal((await mac('/api/mac/edits?since=0')).data.edits.filter(e => e.grid).length, 1);

  // the Mac changed it too: the newer wins, Swap gives the other
  await mac('/api/mac/songs', {method: 'POST', json: {ack: 999999, songs: [{f: 'G.mp3', hash: 'h3', cues: {'hot:A': pad(1000, 'A')}, grid: G3}]}});
  const c = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('g3', G1, G2)]}});
  assert.deepEqual(c.data.conflicts.map(x => [x.key, x.mine, x.kept, x.lost]), [['grid', true, G1, G3]]);
  assert.deepEqual(c.data.packs['G.mp3'].grid, G1);
  const old = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('g4', G2, G3, 1)]}});  // older than g3
  assert.deepEqual(old.data.conflicts.map(x => [x.key, x.mine, x.lost]), [['grid', false, G2]]);
  assert.deepEqual(old.data.packs['G.mp3'].grid, G1);
  const sw = await web('/m/api/swap', {method: 'POST', json: {id: 'g3', key: 'grid'}});
  assert.deepEqual(sw.data.packs['G.mp3'].grid, G3);
  // Undo: the grid the edit found goes back
  const g5 = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('g5', G2, G3)]}});
  assert.deepEqual([g5.data.conflicts, g5.data.packs['G.mp3'].grid], [[], G2]);
  const un = await web('/m/api/undo', {method: 'POST', json: {id: 'g5'}});
  assert.deepEqual(un.data.packs['G.mp3'].grid, G3);
  const last = (await mac('/api/mac/edits?since=0')).data.edits;
  const sent = last.filter(e => e.source === 'swap')[0];
  assert.deepEqual([sent.grid, sent.gbase], [G3, G1]);
});

test('the Mac grid time counts: a Mac grid set after the phone edit wins, and the Mac is told the same verdict', async () => {
  const web = await signIn(env, 'gridt@example.com'), mac = await connectMac(env, web), now = Date.now() / 1000;
  const push = (h, grid, times, ack) => mac('/api/mac/songs', {method: 'POST',
    json: {...(ack ? {ack} : {}), songs: [{f: 'T.mp3', hash: h, cues: {'hot:A': pad(1000, 'A')}, grid, ...(times ? {times} : {})}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  const edit = (id, grid, gbase, t) => ({id, f: 'T.mp3', t, base, pads: base.pads, mem: [], grid, gbase});
  const gt = async () => JSON.parse((await env.db.prepare("SELECT times FROM songs WHERE f = 'T.mp3'").first()).times).grid;
  await push('h', G1);
  await push('h1', G3, {grid: now - 10});  // (set on the Mac 10 s ago: its own time, not the push's)
  assert.equal(await gt(), now - 10);
  const lose = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('t1', G2, G1, now - 60)]}});
  assert.deepEqual(lose.data.conflicts.map(x => [x.key, x.mine, x.kept]), [['grid', false, G3]]);
  assert.deepEqual(lose.data.packs['T.mp3'].grid, G3);
  const win = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('t2', G2, G1, now)]}});
  assert.deepEqual(win.data.conflicts.map(x => [x.key, x.mine]), [['grid', true]]);
  const eds = (await mac('/api/mac/edits?since=0')).data.edits;
  assert.deepEqual(eds.map(e => [e.id, e.gwon]), [['t1', false], ['t2', true]]);
  // a Mac push with no grid time but a changed grid: dated now, so an older phone edit loses
  await push('h2', G1, null, 999999);
  assert.ok(await gt() >= Math.floor(now));
  const late = await web('/m/api/sync', {method: 'POST', json: {edits: [edit('t3', G3, G2, now - 5)]}});
  assert.deepEqual(late.data.conflicts.map(x => x.mine), [false]);
});

test('Undo of the first grid set on the phone: no grid again, here and on the Mac', async () => {
  const web = await signIn(env, 'gridn@example.com'), mac = await connectMac(env, web);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'N.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  const set = await web('/m/api/sync', {method: 'POST', json: {edits: [{id: 'n1', f: 'N.mp3', t: Date.now() / 1000, base,
    pads: base.pads, mem: [], grid: G1, gbase: null}]}});
  assert.deepEqual(set.data.packs['N.mp3'].grid, G1);
  const un = await web('/m/api/undo', {method: 'POST', json: {id: 'n1'}});
  assert.equal(un.data.packs['N.mp3'].grid ?? null, null);
  assert.equal((await env.db.prepare("SELECT grid FROM songs WHERE f = 'N.mp3'").first()).grid, null);
  const sent = (await mac('/api/mac/edits?since=0')).data.edits.filter(e => e.source !== 'phone');
  assert.deepEqual(sent.map(e => e.gclear), [true]);
  // the Mac pushes its old no-grid before it took the undo: still none, not the phone's grid back
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'N.mp3', hash: 'h1', cues: {'hot:A': pad(1000, 'A')}, grid: G1}]}});
  assert.equal((await web('/m/api/pack?f=N.mp3')).data.cues.grid ?? null, null);
});

test('Undo to no grid never drops a grid fixed on the Mac since: it stays, and the phone is told', async () => {
  const web = await signIn(env, 'gridk@example.com'), mac = await connectMac(env, web);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'K.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  await web('/m/api/sync', {method: 'POST', json: {edits: [{id: 'k1', f: 'K.mp3', t: Date.now() / 1000, base,
    pads: base.pads, mem: [], grid: G1, gbase: null}]}});
  const seq = (await mac('/api/mac/edits?since=0')).data.edits.at(-1).seq;
  await mac('/api/mac/songs', {method: 'POST', json: {ack: seq, songs: [{f: 'K.mp3', hash: 'h1', cues: {'hot:A': pad(1000, 'A')},
    grid: G3, times: {grid: Date.now() / 1000}}]}});  // (fixed on the Mac)
  const un = await web('/m/api/undo', {method: 'POST', json: {id: 'k1'}});
  assert.deepEqual([un.data.kept, un.data.packs['K.mp3'].grid], [['grid'], G3]);
  assert.ok(!(await mac(`/api/mac/edits?since=${seq}`)).data.edits.some(e => e.gclear));
});
