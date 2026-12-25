// Your own playlists on the account (table playlists): the phone reads and changes them here with the Mac off, and the
// Mac takes and gives them on its rounds (listsync.py). The rules when both changed one are in listops.js. Every write
// is one batch that holds only while users.lists_v is what was read, and moves it on: two phones, or a phone and the
// Mac, at the same moment never write over each other.
import {json, fail, now, body} from './util.js';
import {LISTS_MAX, LIST_SONGS, listItems, listOp, listClean} from './listops.js';

const OPS = 200;                 // changes in one request
const OPS_KEPT = 2 * OPS;        // the last changes a playlist remembers by id, of each phone (made(), below)
const PHONES = 10;               // the phones it remembers any of
const LIST_BYTES = 650_000;      // one playlist's songs, in characters (a D1 row holds 2 MB)
const ALL_BYTES = 8_000_000;     // an account's
const GONE_KEPT = 90 * 86400;    // a deleted playlist is remembered this long
const MINE = 'My playlists / ';  // (as the Mac names yours among the decks' playlists: the phone's choice goes by it)
const ID = /^[0-9a-f]{6,20}$/;       // (as the Mac makes them: a Smartlist's rule names one)
const parse = (s, d) => { try { return s == null ? d : JSON.parse(s); } catch { return d; } };
const clock = () => Date.now() / 1000;

/** {v, who, lists: [{id, name, usb, smart, t, items}]}: with ?v= as it still is, {v, who, same: true}. */
export async function get(env, user, had) {
  const [u, r] = await env.DB.batch([env.DB.prepare('SELECT lists_v v FROM users WHERE id = ?').bind(user.id),
    env.DB.prepare(`SELECT id, name, usb, smart, t, items FROM playlists WHERE user_id = ?1 AND gone = 0
        AND (SELECT lists_v FROM users WHERE id = ?1) IS NOT ?2 ORDER BY pos, id`).bind(user.id, had === null ? null : Number(had))]);
  const v = u.results[0]?.v || 0;
  if (had !== null && Number(had) === v) return json({v, who: user.id, same: true});
  return new Response(`{"v":${v},"who":${JSON.stringify(user.id)},"lists":[${r.results.map(row).join(',')}]}`,
    {headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}});
}
// (the songs as they are stored, never read and written again: a big account stays inside the free plan's CPU time)
const row = r => `{"id":${JSON.stringify(r.id)},"name":${JSON.stringify(r.name)},"usb":${!!r.usb},${r.smart ? '"smart":true,' : ''}"t":${r.t},"items":${r.items}}`;

/** One batch, held to version v: false when somebody else's change came first. */
async function commit(env, user, v, sts, choice) {
  if (choice !== undefined) sts.push(env.DB.prepare('UPDATE users SET phone_songs = ? WHERE id = ? AND lists_v = ?').bind(JSON.stringify(choice), user.id, v));
  sts.push(env.DB.prepare('UPDATE users SET lists_v = lists_v + 1 WHERE id = ? AND lists_v = ?').bind(user.id, v));
  const r = await env.DB.batch(sts);
  return r[r.length - 1].meta.changes === 1;
}

const HELD = 'WHERE (SELECT lists_v FROM users WHERE id = ?1) = ?2';
// (ops: none from the Mac, and the ones the playlist remembers stay)
const put = (env, user, v, p, items) => env.DB.prepare(`INSERT INTO playlists (user_id, id, name, usb, smart, items, n, pos, t, gone, ops)
    SELECT ?1, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, 0, COALESCE(?11, '[]') ${HELD}
    ON CONFLICT (user_id, id) DO UPDATE SET name = excluded.name, usb = excluded.usb, smart = excluded.smart, items = excluded.items,
      n = excluded.n, pos = excluded.pos, t = excluded.t, gone = 0, ops = COALESCE(?11, ops)`)
  .bind(user.id, v, p.id, p.name, p.usb ? 1 : 0, p.smart ? 1 : 0, items, p.items.length, p.pos, p.t, p.ops ? JSON.stringify(p.ops) : null);
const drop = (env, user, v, id, at, ops) => env.DB.prepare(`UPDATE playlists SET gone = ?4, ops = COALESCE(?5, ops) WHERE user_id = ?1 AND id = ?3
    AND (SELECT lists_v FROM users WHERE id = ?1) = ?2`).bind(user.id, v, id, at, ops ? JSON.stringify(ops) : null);
const tidy = (env, user) => env.DB.prepare('DELETE FROM playlists WHERE user_id = ? AND gone > 0 AND gone < ?').bind(user.id, now() - GONE_KEPT);

// The changes a playlist has taken, by id, so one whose answer never reached the phone isn't made twice when it is sent
// again: [[the phone, [ids]]], the phone heard from last at the end. A phone sends its oldest OPS and nothing newer until
// they are answered, so its own last OPS are all it can ever send again, however many other phones send meanwhile.
const made = p => p.made || (p.made = new Set(p.ops.flatMap(([, ids]) => ids)));
function remember(p, phone, id) {
  const ids = (p.ops.find(([x]) => x === phone) || [phone, []])[1];
  p.ops = [...p.ops.filter(([x]) => x !== phone), [phone, [...ids, id].slice(-OPS_KEPT)]].slice(-PHONES);
  made(p).add(id);
}

/** The phone's choice of songs after playlists were renamed ([was, now]) or deleted: undefined when it stays. */
function choiceAfter(c, renamed, gone) {
  if (!c || !Array.isArray(c.lists)) return undefined;
  const to = new Map(renamed.map(([a, b]) => [MINE + a, MINE + b])), out = gone.map(n => MINE + n);
  let l = [...new Set(c.lists.map(n => to.get(n) || n))];
  const left = l.filter(n => !out.includes(n));
  if (left.length) l = left;  // (the last one stays: no choice at all would ask which songs again)
  return JSON.stringify(l) === JSON.stringify(c.lists) ? undefined : {lists: l};
}

/**
 * The phone: POST {who, v, phone, ops: [{id, op, list, t, ...}]}, made in order (listops.js); phone: its own id, any
 * word it keeps. Answers {v, done: [ids], no: [{id, no, name}]}, and the playlists: only those changed (part: true,
 * gone: [ids]) when the phone had all the rest (v), else every one.
 */
export async function change(req, env, user) {
  const b = await body(req, 2_000_000);
  if (!b || !Array.isArray(b.ops) || !b.ops.length || b.ops.length > OPS) return fail(400, 'bad request');
  if (typeof b.who === 'string' && b.who && b.who !== user.id) return json({error: 'Signed in to another account.', account: user.id}, 409);
  const ops = b.ops.filter(o => o && typeof o === 'object' && typeof o.id === 'string' && o.id && o.id.length <= 64 && ID.test(o.list || ''));
  if (ops.length !== b.ops.length) return fail(400, 'bad request');
  if (env.LIMIT && !(await env.LIMIT.limit({key: `lists:${user.id}`})).success) return fail(429, 'Too many at once. Try again in a minute.');
  const ids = JSON.stringify([...new Set(ops.map(o => o.list))]), phone = typeof b.phone === 'string' ? b.phone.slice(0, 40) : '';
  for (let i = 0; i < 6; i++) {
    const [u, all, some] = await env.DB.batch([env.DB.prepare('SELECT lists_v v, phone_songs FROM users WHERE id = ?').bind(user.id),
      env.DB.prepare('SELECT id, name, usb, smart, pos, t, gone, length(items) size FROM playlists WHERE user_id = ? ORDER BY pos, id').bind(user.id),
      env.DB.prepare('SELECT id, items, ops FROM playlists WHERE user_id = ? AND id IN (SELECT value FROM json_each(?))').bind(user.id, ids)]);
    const v = u.results[0]?.v;
    if (v === undefined) return fail(401, 'Sign in again.');
    const full = new Map(some.results.map(r => [r.id, r])), lists = [], gone = {}, size = new Map(), was = new Map();
    for (const r of all.results) {
      const x = full.get(r.id), p = {id: r.id, name: r.name, usb: !!r.usb, ...(r.smart ? {smart: true} : {}), t: r.t, pos: r.pos,
        items: x ? parse(x.items, []) : [], ops: x ? parse(x.ops, []) : []};
      size.set(p.id, r.gone ? 0 : r.size);
      if (r.gone) gone[p.id] = {at: r.gone, list: p};
      else { lists.push(p); was.set(p.id, p.name); }
    }
    const done = [], no = [], hit = new Set(), t = clock();
    for (const o of ops) {
      done.push(o.id);
      const it = lists.find(p => p.id === o.list) || gone[o.list]?.list;
      if (it && made(it).has(o.id)) continue;  // (its answer never reached the phone)
      const r = listOp(lists, gone, o, t), p = r.list || (r.gone && gone[r.gone].list);
      if (r.no) no.push({id: o.id, no: r.no, name: r.name || ''});
      if (!p) continue;
      p.ops ||= [];
      remember(p, phone, o.id);
      hit.add(p.id);
    }
    if (!hit.size) return answer(env, user, b.v, v, done, no, [], []);
    let top = Math.min(0, ...all.results.map(r => r.pos));
    const sts = [], changed = [], left = [], renamed = [], lost = [];
    for (const p of lists.filter(p => hit.has(p.id)).reverse()) {  // (the newest gets the top place)
      if (p.pos === undefined || !was.has(p.id)) p.pos = --top;
      const items = JSON.stringify(p.items);
      size.set(p.id, items.length);
      if (items.length > LIST_BYTES) return fail(413, 'That playlist is too long.');
      sts.push(put(env, user, v, p, items));
      changed.push(row({...p, items}));
      if (was.has(p.id) && was.get(p.id) !== p.name) renamed.push([was.get(p.id), p.name]);
    }
    for (const id of hit) if (gone[id]) {
      sts.push(drop(env, user, v, id, gone[id].at, gone[id].list.ops)); left.push(id); size.set(id, 0);
      if (was.has(id)) lost.push(was.get(id));
    }
    if ([...size.values()].reduce((a, n) => a + n, 0) > ALL_BYTES) return fail(413, 'Your playlists are full. Delete one first.');
    if (all.results.some(r => r.gone && r.gone < now() - GONE_KEPT)) sts.unshift(tidy(env, user));
    const choice = choiceAfter(parse(u.results[0].phone_songs, null), renamed, lost);
    if (await commit(env, user, v, sts, choice)) return answer(env, user, b.v, v, done, no, changed, left, choice);
  }
  return fail(503, 'Busy. Try again.');
}

async function answer(env, user, had, v, done, no, changed, left, choice) {
  const head = `"done":${JSON.stringify(done)},"no":${JSON.stringify(no)}${choice ? `,"choice":${JSON.stringify(choice)}` : ''}`;
  if (had === v) return new Response(`{"v":${changed.length || left.length ? v + 1 : v},"who":${JSON.stringify(user.id)},"part":true,${head},` +
    `"gone":${JSON.stringify(left)},"lists":[${changed.join(',')}]}`, {headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}});
  const all = await (await get(env, user, null)).text();
  return new Response(`{${head},${all.slice(1)}`, {headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}});
}

/** The Mac: GET {v, who, lists, gone: {id: when}}. */
export async function macGet(env, user) {
  const [u, r] = await env.DB.batch([env.DB.prepare('SELECT lists_v v FROM users WHERE id = ?').bind(user.id),
    env.DB.prepare(`SELECT id, name, usb, smart, t, gone, CASE WHEN gone > 0 THEN '[]' ELSE items END items
        FROM playlists WHERE user_id = ? ORDER BY pos, id`).bind(user.id)]);
  const gone = Object.fromEntries(r.results.filter(x => x.gone).map(x => [x.id, x.gone]));
  return new Response(`{"v":${u.results[0]?.v || 0},"who":${JSON.stringify(user.id)},"gone":${JSON.stringify(gone)},"lists":[${r.results.filter(x => !x.gone).map(row).join(',')}]}`,
    {headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}});
}

/**
 * The Mac: POST {v, put: [{id, name, usb, smart, t, items}], gone: [ids], order: [ids]}: whole playlists, worked out
 * from the version it read (v). 409 {v} when that isn't the newest any more: it reads and works them out again.
 */
export async function macPut(req, env, user) {
  const b = await body(req, 8_000_000);
  if (!b || !Number.isInteger(b.v) || !Array.isArray(b.put) || !Array.isArray(b.gone) || (b.order !== undefined && !Array.isArray(b.order)) ||
      b.put.length > LISTS_MAX || b.gone.length > LISTS_MAX) return fail(400, 'bad request');
  if (!b.put.every(p => p && typeof p === 'object' && ID.test(p.id || '') && listClean(p.name) && Array.isArray(p.items)) || !b.gone.every(i => typeof i === 'string')) return fail(400, 'bad request');
  const [u, all] = await env.DB.batch([env.DB.prepare('SELECT lists_v v, phone_songs FROM users WHERE id = ?').bind(user.id),
    env.DB.prepare('SELECT id, name, pos, t, gone, length(items) size FROM playlists WHERE user_id = ? ORDER BY pos, id').bind(user.id)]);
  const v = u.results[0]?.v;
  if (v !== b.v) return json({error: 'changed', v}, 409);
  const had = new Map(all.results.map(r => [r.id, r])), names = all.results.filter(r => !r.gone && !b.gone.includes(r.id)).map(r => ({id: r.id, name: r.name}));
  const sts = [], renamed = [], lost = [], size = new Map(all.results.map(r => [r.id, r.gone ? 0 : r.size])), t = clock();
  let top = Math.min(0, ...all.results.map(r => r.pos));
  const at = new Map((b.order || []).map((id, i) => [id, i])), putting = new Set(b.put.map(p => p.id));
  for (const id of b.gone) {
    const r = had.get(id);
    if (!r || r.gone || putting.has(id)) continue;
    sts.push(drop(env, user, v, id, t)); lost.push(r.name); size.set(id, 0);
  }
  for (const x of b.put) {
    const r = had.get(x.id), items = listItems(x.items).slice(0, LIST_SONGS), raw = JSON.stringify(items);
    if (raw.length > LIST_BYTES) return fail(413, 'That playlist is too long.');
    const p = {id: x.id, name: listClean(x.name), usb: x.usb !== false, smart: !!x.smart, items,
      t: Math.min(x.t > 0 ? +x.t : r?.t || t, t), pos: at.has(x.id) ? at.get(x.id) : r && !r.gone ? r.pos : --top};
    const old = names.find(q => q.id === p.id);
    if (old) { if (old.name !== p.name) renamed.push([old.name, p.name]); old.name = p.name; } else names.push({id: p.id, name: p.name});
    size.set(p.id, raw.length);
    sts.push(put(env, user, v, p, raw));
  }
  for (const [id, i] of at) {
    const r = had.get(id);
    if (r && !r.gone && r.pos !== i && !putting.has(id)) sts.push(env.DB.prepare(`UPDATE playlists SET pos = ?4 WHERE user_id = ?1 AND id = ?3
        AND (SELECT lists_v FROM users WHERE id = ?1) = ?2`).bind(user.id, v, id, i));
  }
  if (names.length > LISTS_MAX || [...size.values()].reduce((a, n) => a + n, 0) > ALL_BYTES) return fail(413, 'Your playlists are full.');
  if (!sts.length) return json({v});
  sts.unshift(tidy(env, user));
  const choice = choiceAfter(parse(u.results[0].phone_songs, null), renamed, lost);
  if (!await commit(env, user, v, sts, choice)) return json({error: 'changed'}, 409);
  return json({v: v + 1});
}
