// One change to your own playlists, the same code in the cloud (mylists.js) and on the phone (m.html carries this file
// word for word: test/mylists.test.mjs). listsync.py does the same on the Mac.
//
// How two sides' changes come together, so nothing is lost:
//  - The phone sends each change (add these, take this out, move this after that), never a whole playlist: it is made
//    to the playlist as it is by then, so songs added on two phones, or on the Mac and a phone, are all in it.
//  - A playlist deleted before somebody changed it stays, with the change. One changed after it was deleted comes back.
//    A change made before the delete goes with it.
//  - A name already taken gets " (2)". Of two new names, two orders or two "On my USB", the last one to arrive counts.
//  - The Mac compares with what both had last time (listsync.py): a song either side took out is out, a song either
//    side added is in; it deletes only what the other side hasn't changed since.
//  - A song is known by its path, and by the one it had before (was) when its file was renamed or converted.
const LISTS_MAX = 500, LIST_SONGS = 5000, LIST_NAME = 80;
const listKey = i => typeof i === 'string' ? i : (i && (i.rel || i.link || i.url)) || '';
const listIs = (i, k) => listKey(i) === k || (typeof i === 'object' && i.was === k);
const listClean = s => [...String(s == null ? '' : s).normalize('NFC').replace(/[\ud800-\udfff]/gu, '').replace(/[\x00-\x1f\x7f]/g, ' ')
  .replace(/\s+/g, ' ').trim()].slice(0, LIST_NAME).join('').trim();
/** The name, or "name (2)", "name (3)"... when another playlist has it. */
function listFree(lists, name, skip) {
  const base = listClean(name) || 'New playlist', taken = new Set(lists.filter(p => p.id !== skip).map(p => p.name.normalize('NFC').toLowerCase()));
  let out = base;
  for (let n = 2; taken.has(out.toLowerCase()); n++) out = [...base].slice(0, LIST_NAME - ` (${n})`.length).join('') + ` (${n})`;
  return out;
}
/** Songs as a playlist keeps them, each once: a path, or one still on its way. */
function listItems(items) {
  const out = [], seen = new Set(), s = v => typeof v === 'string' ? v.normalize('NFC').slice(0, 1024) : '';
  for (const i of Array.isArray(items) ? items : []) {
    let it = s(i);
    if (i && typeof i === 'object') {
      const on = i.rel ? {rel: s(i.rel), ...(i.was ? {was: s(i.was)} : {})} : {...(i.link ? {link: s(i.link)} : {}), ...(i.url ? {url: s(i.url)} : {}),
        ...(i.artist ? {artist: s(i.artist).slice(0, 200)} : {}), ...(i.title ? {title: s(i.title).slice(0, 200)} : {}), ...(i.secs > 0 ? {secs: +i.secs} : {})};
      it = on.rel && !on.was ? on.rel : on;
    }
    const k = listKey(it);
    if (!k || /[\x00-\x1f]/.test(k) || seen.has(k)) continue;
    seen.add(k); out.push(it);
  }
  return out;
}
/** Makes one change ({op, list, t, ...}) to lists ([{id, name, usb, smart, t, items}], in order) and gone ({id: {at, list}}):
 *  {list} changed, {gone: id}, {} when there was nothing to do, or {no: why} (full, name, smart, gone, edited). clock: now. */
function listOp(lists, gone, op, clock) {
  const t = Math.min(op.t > 0 ? +op.t : clock, clock), keys = (Array.isArray(op.keys) ? op.keys : []).map(k => String(k).normalize('NFC'));
  let p = lists.find(q => q.id === op.list);
  if (op.op === 'create') {
    if (p || gone[op.list]) return {};
    if (lists.length >= LISTS_MAX) return {no: 'full'};
    p = {id: op.list, name: listFree(lists, op.name), usb: op.usb !== false, t, items: listItems(op.items).slice(0, LIST_SONGS)};
    lists.unshift(p);
    return {list: p};
  }
  if (!p) {
    const g = gone[op.list];
    if (op.op === 'delete') return {};
    if (!g || op.op === 'usb' || !(t > g.at) || lists.length >= LISTS_MAX) return {no: 'gone', name: g && g.list.name};
    p = {...g.list, name: listFree(lists, g.list.name)};
    lists.unshift(p); delete gone[op.list];
  }
  if (p.smart && op.op !== 'usb') return {no: 'smart', name: p.name};
  if (op.op === 'delete') {
    if (t < p.t) return {no: 'edited', name: p.name};
    lists.splice(lists.indexOf(p), 1); gone[p.id] = {at: t, list: p};
    return {gone: p.id};
  }
  if (op.op === 'usb') { p.usb = !!op.on; return {list: p}; }
  if (op.op === 'rename') {
    if (!listClean(op.name)) return {no: 'name', name: p.name};
    p.name = listFree(lists, op.name, p.id);
  } else if (op.op === 'add') {
    const more = listItems(op.items).filter(i => !p.items.some(x => listIs(x, listKey(i))));
    if (p.items.length + more.length > LIST_SONGS) return {no: 'full', name: p.name};
    p.items = p.items.concat(more);
  } else if (op.op === 'remove') {
    p.items = p.items.filter(i => !keys.some(k => listIs(i, k)));
  } else if (op.op === 'move') {  // (keys[0] goes right after the song `after`, first when it's empty; one gone since: at the place `at`)
    const from = p.items.findIndex(i => keys.length && listIs(i, keys[0]));
    if (from < 0) return {list: p};
    const [it] = p.items.splice(from, 1), after = op.after ? p.items.findIndex(i => listIs(i, String(op.after).normalize('NFC'))) + 1 : 0;
    p.items.splice(op.after && !after ? Math.max(0, Math.min(op.at | 0, p.items.length)) : after, 0, it);
  } else return {no: 'bad'};
  p.t = Math.max(p.t || 0, t);
  return {list: p};
}
export {LISTS_MAX, LIST_SONGS, listKey, listFree, listItems, listOp, listClean};
