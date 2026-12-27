// The phone's own playlists (m.html ownLists): a change is there at once, kept while there is no signal, sent when there
// is, by the account that made it; what the account answers is taken with the changes not sent yet on top.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };
const code = cut('const LISTS_MAX', '</script>') + cut('window.ownLists = ', '</script>') + '\nreturn window.ownLists;';
const tick = () => new Promise(r => setTimeout(r, 5));

function phone(server, store = {}, acct = 'a') {
  const said = [], win = {}, at = {};
  // (one object store of IndexedDB, as far as opsTx goes)
  const db = Promise.resolve({transaction: () => {
    const t = {objectStore: () => ({get: k => { const r = {result: store[k]}; queueMicrotask(() => { r.onsuccess(); setTimeout(() => t.oncomplete()); }); return r; }, put: (v, k) => { store[k] = structuredClone(v); }})};
    return t; }});
  const g = {acct, songs: ['A/1.mp3', 'A/2.mp3', 'A/3.mp3', 'A/4.mp3'].map(f => ({f})), imports: [], lists: null, choice: null, me: null, on: true};
  const names = ['window', 'db', 'kv', 'put', 'api', 'toast', 'g', 'document', 'addEventListener', 'setInterval', 'fillFilter', 'refreshNet', 'render', 'persist', 'full', 'fill', 'online', 'enc'];
  const body = `let acct = g.acct, songs = g.songs, imports = g.imports, lists = g.lists, choice = null, me = null, isOn = true, skew = 0;
    const clone = v => JSON.parse(JSON.stringify(v == null ? null : v)), rid = () => Math.random().toString(36).slice(2), mine = e => !e.who || e.who === acct;
    const stamp = rows => Math.max(Date.now() / 1000, ...rows.map(e => (e.t || 0) + 0.001));
    g.switch = a => { acct = a; }; g.now = () => ({lists, choice});\n` + code;
  const own = new Function(...names, body)(win, db, async (k, d) => store[k] ?? d, async (s, v, k) => { store[k] = structuredClone(v); },
    server, t => said.push(t), g, {hidden: false, body: {classList: {contains: () => false}}, querySelector: () => null, addEventListener() {}}, (k, f) => { at[k] = f; }, () => 0,
    () => {}, () => {}, () => {}, () => {}, () => false, () => {}, () => {}, encodeURIComponent);
  return {own, store, said, g, at};
}
const gone = () => { throw new TypeError('Failed to fetch'); };
const refuse = status => { const e = new Error('No.'); e.status = status; throw e; };

test('with no signal: made, filled, ordered and renamed at once, kept, then sent in order when it is back', async () => {
  let up = false; const got = [];
  const server = async (path, body) => { if (!up) gone(); got.push(body); return {v: 'v1', who: 'a', done: body.ops.map(o => o.id), no: [],
    lists: [{id: 'abcdef012345', name: 'Set', usb: true, t: 5, items: ['A/3.mp3', 'A/1.mp3']}]}; };
  const p = phone(server), id = 'abcdef012345';
  await p.own.change({op: 'create', list: id, name: 'New', items: ['A/1.mp3', 'A/2.mp3']});
  await p.own.change({op: 'add', list: id, items: ['A/3.mp3']});
  await p.own.change({op: 'move', list: id, keys: ['A/3.mp3'], after: '', at: 0});
  await p.own.change({op: 'remove', list: id, keys: ['A/2.mp3']});
  await p.own.change({op: 'rename', list: id, name: 'Set'});
  await tick();
  assert.deepEqual([p.own.look()[0].name, p.own.look()[0].items], ['Set', ['A/3.mp3', 'A/1.mp3']]);
  assert.equal(p.own.waiting(), 5);
  const again = phone(server, p.store);  // (the page closed and opened again, still no signal)
  await again.own.send();
  assert.deepEqual(again.own.look()[0].items, ['A/3.mp3', 'A/1.mp3']);
  up = true; await again.own.send();
  assert.deepEqual(got[0].ops.map(o => o.op), ['create', 'add', 'move', 'remove', 'rename']);
  assert.ok(got[0].ops.every((o, i, a) => !('who' in o) && (!i || o.t > a[i - 1].t)));
  assert.deepEqual([again.own.waiting(), again.store.mylistops, again.store.mylists.v], [0, [], 'v1']);
});

test('one the cloud will never take is dropped and said, and holds up none of the others', async () => {
  const sent = [];
  const p = phone(async (path, body) => { if (body.ops.some(o => o.name === 'Bad')) refuse(400); sent.push(...body.ops.map(o => o.name)); return {v: 'v', who: 'a', done: body.ops.map(o => o.id), no: [], lists: []}; });
  p.store.mylistops = ['One', 'Bad', 'Two'].map((name, i) => ({id: 'o' + i, who: 'a', t: i + 1, op: 'create', list: '00000' + i + 'a', name, items: []}));
  await p.own.send();
  assert.deepEqual([sent, p.store.mylistops, p.said], [['One', 'Two'], [], ['No.']]);
});

test('a Mac or cloud that cannot take or give them now (503): every change waits and the playlists stay, then all is sent', async () => {
  let down = true; const got = [], L = {id: 'aaaaaa', name: 'Set', usb: true, t: 1, items: ['A/1.mp3', 'A/2.mp3']};
  const p = phone(async (path, body) => { if (down) refuse(503); if (body) got.push(body); return {v: 'v2', who: 'a', done: body ? body.ops.map(o => o.id) : [], no: [], lists: [{...L, items: ['A/2.mp3']}]}; },
    {mylists: {who: 'a', v: 'v1', lists: [L]}});
  await p.own.load();
  assert.deepEqual([p.own.look().map(l => l.name), p.store.mylists.v, p.own.can()], [['Set'], 'v1', true]);
  for (const f of ['A/3.mp3', 'A/4.mp3']) await p.own.change({op: 'add', list: 'aaaaaa', items: [f]});
  await p.own.change({op: 'remove', list: 'aaaaaa', keys: ['A/1.mp3']});
  await p.own.send(); await p.own.load(); await p.own.send();
  assert.deepEqual([p.own.waiting(), p.store.mylistops.length, p.own.look()[0].items, p.said], [3, 3, ['A/2.mp3', 'A/3.mp3', 'A/4.mp3'], ['No.']]);
  down = false; await p.own.send();
  assert.deepEqual([got.map(b => b.ops.map(o => o.op)), p.own.waiting(), p.own.look()[0].items], [[['add', 'add', 'remove']], 0, ['A/2.mp3']]);
});

test('the phone says which one it is, the same after a reload, and sends no newer change before the oldest are answered', async () => {
  let lost = 1; const got = [];
  const server = async (path, body) => { got.push([body.phone, body.ops.map(o => o.id)]); if (lost-- > 0) gone(); return {v: 'v', who: 'a', done: body.ops.map(o => o.id), no: [], lists: []}; };
  const store = {mylistops: Array.from({length: 450}, (_, i) => ({id: 'o' + i, who: 'a', t: i + 1, op: 'usb', on: true, list: 'aaaaaa'}))}, ids = store.mylistops.map(o => o.id);
  await phone(server, store).own.send();
  await phone(server, store).own.send();
  assert.deepEqual(got.map(g => g[1]), [ids.slice(0, 200), ids.slice(0, 200), ids.slice(200, 400), ids.slice(400)]);
  assert.ok(got[0][0] && got.every(g => g[0] === got[0][0]));
  assert.equal(store.phoneId, got[0][0]);
});

test("another account's changes stay for it, and its playlists are never shown", async () => {
  const p = phone(async () => gone(), {mylists: {who: 'b', v: 'x', lists: [{id: 'bbbbbb', name: "B's", t: 1, items: []}]},
    mylistops: [{id: 'o', who: 'b', t: 9, op: 'create', list: 'cccccc', name: 'B too', items: []}]});
  await p.own.send();
  assert.deepEqual([p.own.look(), p.own.has(), p.own.waiting()], [[], false, 0]);
  assert.equal(p.store.mylistops.length, 1);
  p.g.switch('b');
  assert.deepEqual([p.own.look().map(l => l.name), p.own.waiting()], [['B too', "B's"], 1]);
});

test('only what changed comes back: taken in its place, a new one first, a deleted one out; "same" changes nothing', async () => {
  const L = (id, name) => ({id, name, usb: true, t: 1, items: ['A/1.mp3']}); let answer = {v: 'v2', who: 'a', part: true, gone: ['aaaaaa'], done: ['o'], no: [], lists: [L('bbbbbb', 'B2'), L('dddddd', 'D'), L('eeeeee', 'E')]};
  const p = phone(async () => answer, {mylists: {who: 'a', v: 'v1', lists: [L('aaaaaa', 'A'), L('bbbbbb', 'B'), L('cccccc', 'C')]},
    mylistops: [{id: 'o', who: 'a', t: 1, op: 'usb', on: true, list: 'bbbbbb'}]});
  await p.own.send();
  assert.deepEqual(p.own.look().map(l => l.name), ['E', 'D', 'B2', 'C']);
  answer = {v: 'v2', who: 'a', same: true}; await p.own.load();
  assert.deepEqual([p.own.look().length, p.store.mylists.v], [4, 'v2']);
});

test('folders: as the Mac says them, and none from an account, which keeps none', async () => {
  let answer = {v: 'h1', who: '', lists: [], folders: [{id: 'f1', name: 'Show', lists: ['l1']}]};
  const p = phone(async () => answer, {}, '');
  await p.own.load();
  assert.deepEqual(p.own.folders(), answer.folders);
  answer = {v: 'h1', who: '', same: true};
  await p.own.load();
  assert.equal(p.own.folders().length, 1);
  p.g.switch('b');
  assert.deepEqual(p.own.folders(), []);
  answer = {v: 'c1', who: 'b', lists: []};
  await p.own.load();
  assert.deepEqual(p.own.folders(), []);
});

test("the decks' lists carry yours as they are now: renamed, off the USB too, a renamed file in its place", async () => {
  const p = phone(async () => gone(), {mylists: {who: 'a', v: 'v1', lists: [{id: 'aaaaaa', name: 'New name', usb: false, t: 1, items: [{rel: 'A/2.mp3', was: 'A/2.wav'}, {url: 'u', title: 'T'}, 'A/9.mp3', 'A/1.mp3']}]}});
  await p.own.send();
  assert.deepEqual(p.own.over([{name: 'All songs', files: []}, {name: 'My playlists / Old name', files: ['A/1.mp3']}]),
    [{name: 'All songs', files: []}, {name: 'My playlists / New name', label: 'New name', mine: 'aaaaaa', files: ['A/2.mp3', 'A/1.mp3']}]);
});

// The Playlists screen's own list (m.html plists.all, count)
const screen = ({imports = null, lists = [], songs = [], yours = null, own = {}}) => {
  const src = cut("  // (a USB list's name beside the playlist's:", '  const kept = p =>') + cut('  let byOf = null, by = null;', '  const cover = f =>');
  const rows = songs.map(s => typeof s === 'string' ? {f: s} : s);
  return new Function('imports', 'lists', 'songs', 'ownLists', 'many', `const MINE = 'My playlists / ';\n${src}\nreturn {all, count};`)(imports, lists, rows,
    {can: () => !!yours, folders: () => [], look: () => yours || [], songOf: x => rows.find(s => s.f === (typeof x === 'string' ? x : x && x.rel)), ...own}, String);
};
const row = p => [p.name, p.kind, p.usb];

test('no playlist is left out for having the name of another: yours, two imports, the decks\'', () => {
  const s = screen({songs: ['A/1.mp3', 'A/2.mp3', 'B/1.mp3', 'B/2.mp3', 'C/1.mp3'],
    imports: [{id: 'i1', name: 'Set', items: ['A/1.mp3', {t: 'Way'}, 'A/2.mp3']}, {id: 'i2', name: 'Set', items: ['B/1.mp3', 'B/2.mp3']}],
    yours: [{id: 'm1', name: 'Set', items: [{rel: 'A/2.mp3'}], usb: false}, {id: 'm2', name: 'Set', items: []}],
    lists: [{name: 'All songs', files: ['A/1.mp3', 'C/1.mp3']}, {name: 'Set', files: ['A/1.mp3', 'A/2.mp3']}, {name: 'Set (2)', files: ['B/1.mp3', 'B/2.mp3']}, {name: 'Set (genre)', files: ['C/1.mp3']},
      {name: 'My playlists / Set', mine: 'm1', files: ['A/2.mp3']}]});
  const all = s.all();
  assert.deepEqual(all.map(row), [['Set', 'Mine', false], ['Set', 'Mine', true], ['Set', 'SoundCloud', true], ['Set', 'SoundCloud', true], ['Set (genre)', 'USB', true], ['All songs', 'USB', true]]);
  assert.equal(new Set(all.map(p => p.key)).size, all.length);
  assert.deepEqual(all.map(p => p.pick), [['My playlists / Set'], ['My playlists / Set'], ['Set'], ['Set', 'Set (2)'], ['Set (genre)'], ['All songs']]);
});

test('a USB playlist of the same name with other songs in it is its own', () => {
  const s = screen({songs: ['A/1.mp3', 'B/1.mp3'], imports: [{id: 'i1', name: 'Set', items: ['A/1.mp3']}], lists: [{name: 'Set', files: ['B/1.mp3']}]});
  assert.deepEqual(s.all().map(row), [['Set', 'SoundCloud', false], ['Set', 'USB', true]]);
});

test('how many: the songs that open, of the rows shown', () => {
  const s = screen({songs: ['A/1.mp3', 'A/2.mp3'], yours: [{id: 'm1', name: 'Mine', items: [{rel: 'A/1.mp3'}, {rel: 'gone.mp3'}, {url: 'u', title: 'Way'}]}],
    imports: [{id: 'i1', name: 'Sc', items: ['A/1.mp3', {t: 'Way'}, 'gone.mp3', 'A/2.mp3']}], lists: [{name: 'Usb', files: ['A/1.mp3', 'gone.mp3']}]});
  assert.deepEqual(s.all().map(p => [p.items.length, s.count(p)]), [[3, '1 of 3 songs'], [4, '2 of 4 songs'], [1, '1 song']]);
});
