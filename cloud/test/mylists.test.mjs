// Your own playlists on the account: changed from the phone with the Mac off, taken and given by the Mac, both at once,
// never another account's.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {start, signIn, connectMac} from './harness.mjs';
import {listOp, listItems, listFree} from '../src/listops.js';

let env, n = 0;
before(async () => { env = await start(); });
after(async () => { await env.stop(); });

const fresh = async () => { const web = await signIn(env, `lists${++n}@example.com`); return {web, mac: await connectMac(env, web)}; };
let k = 0;
const now = () => Date.now() / 1000;
const op = (kind, list, more = {}) => ({id: `op${++k}`, op: kind, list, t: now(), ...more});
const send = (web, ops, more = {}) => web('/m/api/lists', {method: 'POST', json: {ops, ...more}});
const all = async web => (await web('/m/api/lists')).data;
const one = async (web, id) => (await all(web)).lists.find(p => p.id === id);
const macPut = (mac, v, put = [], gone = [], order) => mac('/api/mac/mylists', {method: 'POST', json: {v, put, gone, ...(order ? {order} : {})}});
const A = 'aaaaaa01', B = 'bbbbbb02', C = 'cccccc03';

test('made, filled, moved, renamed and deleted from the phone, no Mac connected', async () => {
  const web = await signIn(env, 'lists-alone@example.com');
  assert.deepEqual((await all(web)).lists, []);
  let r = await send(web, [op('create', A, {name: '  Set   one ', items: ['a.aiff', 'b.aiff', 'a.aiff']}), op('add', A, {items: ['c.aiff', 'b.aiff']})], {v: 0});
  assert.equal(r.status, 200);
  assert.equal(r.data.part, true);
  assert.deepEqual(r.data.lists[0], {id: A, name: 'Set one', usb: true, t: r.data.lists[0].t, items: ['a.aiff', 'b.aiff', 'c.aiff']});
  await send(web, [op('move', A, {keys: ['c.aiff'], after: '', at: 0})]);
  assert.deepEqual((await one(web, A)).items, ['c.aiff', 'a.aiff', 'b.aiff']);
  await send(web, [op('move', A, {keys: ['c.aiff'], after: 'a.aiff', at: 1})]);
  assert.deepEqual((await one(web, A)).items, ['a.aiff', 'c.aiff', 'b.aiff']);
  await send(web, [op('move', A, {keys: ['a.aiff'], after: 'not-there.aiff', at: 9})]);
  assert.deepEqual((await one(web, A)).items, ['c.aiff', 'b.aiff', 'a.aiff'], 'the song it went after is gone: the place it had');
  await send(web, [op('remove', A, {keys: ['b.aiff']}), op('usb', A, {on: false}), op('rename', A, {name: 'Opening'})]);
  const p = await one(web, A);
  assert.deepEqual([p.name, p.usb, p.items], ['Opening', false, ['c.aiff', 'a.aiff']]);
  r = await send(web, [op('create', B, {name: 'opening'})]);
  assert.deepEqual(r.data.lists.map(p => p.name), ['opening (2)', 'Opening'], 'a taken name gets (2), the newest first');
  r = await send(web, [op('rename', B, {name: '   '})]);
  assert.equal(r.data.no[0].no, 'name');
  const v = (await all(web)).v;
  r = await send(web, [op('delete', A)], {v});
  assert.deepEqual([r.data.gone, r.data.lists], [[A], []]);
  assert.deepEqual((await all(web)).lists.map(p => p.id), [B]);
  assert.equal((await web(`/m/api/lists?v=${v + 1}`)).data.same, true);
  assert.equal((await web(`/m/api/lists?v=${v}`)).data.lists.length, 1);
});

test('a change sent twice counts once', async () => {
  const {web} = await fresh();
  await send(web, [op('create', A, {name: 'Set', items: ['a', 'b']})]);
  const take = op('remove', A, {keys: ['a']});
  await send(web, [take]);
  await send(web, [op('add', A, {items: ['a']})]);
  const r = await send(web, [take]);
  assert.deepEqual(r.data.done, [take.id]);
  assert.deepEqual((await one(web, A)).items, ['b', 'a']);
});

test('two phones at once: every song is in, one write never over the other', async () => {
  const {web} = await fresh();
  await send(web, [op('create', A, {name: 'Set', items: ['0']})]);
  const rs = await Promise.all(Array.from({length: 5}, (_, i) => send(web, [op('add', A, {items: [`s${i}`]})])));
  assert.deepEqual(rs.map(r => r.status), [200, 200, 200, 200, 200]);
  assert.deepEqual((await one(web, A)).items.sort(), ['0', 's0', 's1', 's2', 's3', 's4']);
});

test('a delete never takes a playlist changed after it; an older change goes with it', async () => {
  const {web} = await fresh(), t = now();
  await send(web, [{...op('create', A, {name: 'Set', items: ['a']}), t: t - 100}]);
  await send(web, [{...op('add', A, {items: ['b']}), t: t - 10}]);
  let r = await send(web, [{...op('delete', A), t: t - 50}]);
  assert.deepEqual(r.data.no.map(x => [x.no, x.name]), [['edited', 'Set']]);
  assert.ok(await one(web, A));
  r = await send(web, [{...op('delete', A), t: t - 5}]);
  assert.equal(await one(web, A), undefined);
  r = await send(web, [{...op('add', A, {items: ['c']}), t: t - 7}]);
  assert.equal(r.data.no[0].no, 'gone');
  assert.equal(await one(web, A), undefined);
  r = await send(web, [{...op('add', A, {items: ['c']}), t: t - 1}]);
  assert.deepEqual((await one(web, A)).items, ['a', 'b', 'c'], 'changed after the delete: it is back, with the change');
  r = await send(web, [{...op('delete', A), t: t + 9e6}]);
  assert.equal(await one(web, A), undefined, "a phone's clock ahead is the server's now");
});

test('the Mac takes and gives them, held to the version it read', async () => {
  const {web, mac} = await fresh();
  assert.equal((await mac('/api/mac/state')).data.mine.v, 0);
  let r = await macPut(mac, 0, [{id: A, name: 'From the Mac', usb: true, items: ['a', {url: 'https://soundcloud.com/x/y', artist: 'X', title: 'Y'}], t: 5},
    {id: B, name: 'Techno', smart: true, items: ['t'], t: 6}], [], [B, A]);
  assert.equal(r.data.v, 1);
  let got = await all(web);
  assert.deepEqual(got.lists.map(p => [p.name, !!p.smart]), [['Techno', true], ['From the Mac', false]]);
  r = await send(web, [op('add', B, {items: ['z']}), op('add', A, {items: ['z']})]);
  assert.deepEqual(r.data.no.map(x => x.no), ['smart'], 'a Smartlist fills itself on the Mac');
  assert.equal((await macPut(mac, 1, [{id: A, name: 'Old', items: ['a']}])).status, 409, 'read before the phone changed it');
  const now2 = (await mac('/api/mac/mylists')).data;
  assert.equal(now2.v, 2);
  assert.deepEqual(now2.lists.find(p => p.id === A).items.at(-1), 'z');
  assert.equal((await macPut(mac, 2, [{id: A, name: 'New', usb: false, items: [{rel: 'a.mp3', was: 'a.wav'}, 'z']}], [B])).data.v, 3);
  got = await all(web);
  assert.deepEqual(got.lists.map(p => [p.name, p.usb]), [['New', false]]);
  await send(web, [op('remove', A, {keys: ['a.wav']})]);
  assert.deepEqual((await one(web, A)).items, ['z'], 'the song by the name it had before');
  assert.ok((await mac('/api/mac/mylists')).data.gone[B]);
  assert.equal((await macPut(mac, 4)).data.v, 4, 'nothing to change: nothing written');
  assert.equal((await mac('/api/mac/state')).data.mine.v, 4);
});

test("a renamed or deleted playlist stays right in the phone's choice of songs", async () => {
  const {web, mac} = await fresh();
  const choice = async () => (await web('/api/me')).data.choice;
  await send(web, [op('create', A, {name: 'One'}), op('create', B, {name: 'Two'})]);
  await web('/api/account/songs', {method: 'POST', json: {lists: ['My playlists / One', 'My playlists / Two', 'House']}});
  const r = await send(web, [op('rename', A, {name: 'First'})]);
  assert.deepEqual(r.data.choice, {lists: ['My playlists / First', 'My playlists / Two', 'House']});
  await send(web, [op('delete', B)]);
  assert.deepEqual(await choice(), {lists: ['My playlists / First', 'House']});
  const v = (await all(web)).v;
  await macPut(mac, v, [{id: A, name: 'Second', items: []}]);
  assert.deepEqual(await choice(), {lists: ['My playlists / Second', 'House']});
  await web('/api/account/songs', {method: 'POST', json: {lists: ['My playlists / Second']}});
  await send(web, [op('delete', A)]);
  assert.deepEqual(await choice(), {lists: ['My playlists / Second']}, 'the last one stays');
});

test("never another account's: not read, not changed, not by a phone still on the account before", async () => {
  const a = await fresh(), b = await fresh();
  await send(a.web, [op('create', A, {name: 'Mine', items: ['a']})]);
  await send(b.web, [op('create', A, {name: 'Theirs', items: ['b']}), op('add', A, {items: ['c']})]);
  assert.deepEqual((await all(a.web)).lists.map(p => [p.name, p.items]), [['Mine', ['a']]]);
  assert.deepEqual((await b.mac('/api/mac/mylists')).data.lists.map(p => p.name), ['Theirs']);
  await send(b.web, [op('delete', A)]);
  await macPut(b.mac, (await all(b.web)).v, [{id: C, name: 'Three', items: []}], [A]);
  assert.deepEqual((await all(a.web)).lists.map(p => p.name), ['Mine']);
  const who = (await all(a.web)).who, r = await send(b.web, [op('delete', C)], {who});
  assert.equal(r.status, 409);
  assert.notEqual(r.data.account, who);
  assert.equal((await all(b.web)).lists.length, 1);
  const out = env.client();
  assert.equal((await out('/m/api/lists')).status, 401);
  assert.equal((await out('/api/mac/mylists')).status, 401);
  assert.equal((await a.web('/api/mac/mylists')).status, 401, "a browser is not the account's Mac");
  assert.equal((await a.web('/m/api/lists', {method: 'POST', json: {ops: [op('delete', A)]}, headers: {Origin: 'https://evil.example'}})).status, 403);
  await b.web('/api/account/delete', {method: 'POST', json: {}});
  const left = await env.db.prepare('SELECT count(*) n FROM playlists p LEFT JOIN users u ON u.id = p.user_id WHERE u.id IS NULL').first();
  assert.equal(left.n, 0, 'the account deleted, its playlists with it');
  assert.equal((await all(a.web)).lists.length, 1);
});

test('limits: names, songs, playlists, changes at once, and what makes no sense', async () => {
  const {web, mac} = await fresh();
  await send(web, [op('create', A, {name: 'n'.repeat(300), items: Array.from({length: 6000}, (_, i) => `s${i}`)})]);
  const p = await one(web, A);
  assert.deepEqual([p.name.length, p.items.length], [80, 5000]);
  assert.equal((await send(web, [op('add', A, {items: ['more']})])).data.no[0].no, 'full');
  assert.equal((await send(web, [op('create', B, {name: 'Long', items: Array.from({length: 5000}, (_, i) => `${i}`.padEnd(300, 'x'))})])).status, 413);
  assert.equal((await one(web, B)), undefined);
  for (const bad of [{}, {ops: []}, {ops: 'x'}, {ops: [null]}, {ops: [{id: 'x', op: 'add'}]}, {ops: [op('add', '../../x', {items: ['a']})]},
    {ops: Array.from({length: 201}, () => op('usb', A, {on: true}))}])
    assert.equal((await web('/m/api/lists', {method: 'POST', json: bad})).status, 400, JSON.stringify(bad).slice(0, 80));
  assert.equal((await send(web, [op('nothing', A)])).data.no[0].no, 'bad');
  for (const bad of [{}, {v: 1}, {v: 1, put: [{id: A, name: '', items: []}], gone: []}, {v: 1, put: [{id: 'x', name: 'x', items: []}], gone: []}])
    assert.equal((await mac('/api/mac/mylists', {method: 'POST', json: bad})).status, 400);
  const {web: w2, mac: m2} = await fresh(), id = i => `abc${String(i).padStart(4, '0')}`;
  assert.equal((await macPut(m2, 0, Array.from({length: 500}, (_, i) => ({id: id(i), name: `L${i}`, items: ['a']})))).status, 200);
  assert.equal((await send(w2, [op('create', A, {name: 'One more'})])).data.no[0].no, 'full');
  assert.equal((await macPut(m2, 1, [{id: B, name: 'One more', items: []}])).status, 413);
});

test('a write is a row or two, a look at nothing new is none', async () => {
  const {web} = await fresh();
  await send(web, Array.from({length: 20}, (_, i) => op('create', `abcdef${i}`, {name: `L${i}`, items: ['a', 'b']})));
  const uid = (await all(web)).who, rows = async () => (await env.db.prepare('SELECT id, t, ops FROM playlists WHERE user_id = ?').bind(uid).all()).results;
  const was = await rows();
  await send(web, [op('add', 'abcdef3', {items: ['c']})]);
  const now2 = await rows(), moved = now2.filter(r => JSON.stringify(r) !== JSON.stringify(was.find(w => w.id === r.id)));
  assert.deepEqual(moved.map(r => r.id), ['abcdef3']);
});

test('listops: names and songs made clean', () => {
  assert.equal(listFree([{id: 1, name: 'Café'}], 'cafe\u0301'), 'café (2)');
  assert.equal(listFree([], '\u0000 '), 'New playlist');
  assert.deepEqual(listItems(['a', '', null, 4, {rel: 'b'}, {rel: 'c', was: 'd'}, {url: 'u', artist: 'A', x: 1}, 'a', 'e\u0301']),
    ['a', 'b', {rel: 'c', was: 'd'}, {url: 'u', artist: 'A'}, 'é']);
  const lists = [], gone = {};
  listOp(lists, gone, {op: 'create', list: 'x', name: 'X', items: [{rel: 'a.mp3', was: 'a.wav'}, 'b'], t: 1}, 9);
  listOp(lists, gone, {op: 'add', list: 'x', items: ['a.wav', 'c'], t: 2}, 9);
  assert.deepEqual(lists[0].items, [{rel: 'a.mp3', was: 'a.wav'}, 'b', 'c'], 'known by the name it had before');
});

test("the phone's copy of listops.js is this one", () => {
  const top = new URL('../../', import.meta.url).pathname, page = readFileSync(top + 'm.html', 'utf8');
  const here = readFileSync(top + 'cloud/src/listops.js', 'utf8').replace(/^export .*\n?/m, '').trim();
  const from = page.indexOf('<script id="listops">');
  assert.ok(from > 0);
  assert.equal(page.slice(from + 21, page.indexOf('</script>', from)).trim(), here);
});
