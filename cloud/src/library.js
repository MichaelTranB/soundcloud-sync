// A user's library in the cloud: the phone's routes (the same answers as app.py's /m/api/*) and the Mac's.
// Every query names the signed-in user's id; a song, edit or blob of another user is never read or written.
import {now, random, json, fail, body} from './util.js';
import {tidy, keyed, unkeyed, view, merge, changed, clean} from './cues.js';
import {limits} from './limits.js';
import {forget as forgetStyle} from './style.js';
import {signedUrl} from './media.js';
import {hold, isAdmin, limited, meter, notePeak, openAsks, r2, refusal, Refused, withinLimit} from './spend.js';
import {unread} from './inbox.js';
import {ownName} from './profile.js';
import {turnOf} from './sender.js';
import {askOf} from './safe.js';

const MAX_SONGS = 200, MAX_EDITS = 200, MAX_KEPT = 20000;  // MAX_KEPT: a user's stored edits

/** A phone cue with only the fields the Mac reads (phone.sync), so nothing else is ever stored. */
const slim = c => {
  if (!c || typeof c !== 'object') return null;
  const out = {}, num = v => typeof v === 'number' && Number.isFinite(v);
  if (num(c.s)) out.s = c.s;
  for (const k of ['ms', 'end', 'code']) if (Number.isInteger(c[k])) out[k] = c[k];
  if (typeof c.name === 'string') out.name = c.name.slice(0, 60);
  if (typeof c.color === 'string' && c.color.length <= 16) out.color = c.color;
  return out;
};
const slimAll = (pads, mem) => ({pads: Array.isArray(pads) ? pads.slice(0, 8).map(slim) : null,
  mem: Array.isArray(mem) ? mem.slice(0, 64).map(slim).filter(Boolean) : []});
/** The times a phone gives each slot it changed (ats: "hot:A", "mem:<ms on the player's clock>", "grid"), checked: none
 * later than now, anything else left out; null when there are none. */
const slimTimes = (ats, now) => {
  const ok = Object.entries(ats && typeof ats === 'object' ? ats : {}).slice(0, 512)
    .filter(([k, v]) => /^(hot:[A-H]|mem:-?\d{1,9}|grid)$/.test(k) && typeof v === 'number' && Number.isFinite(v) && v > 0);
  return ok.length ? Object.fromEntries(ok.map(([k, v]) => [k, Math.min(v, now)])) : null;
};
/** f(slot): when it was changed on the phone, by its own time, else the edit's (as app.slot_at: a memory cue is found
 * within a rounding of its place). */
const slotTime = (ats, shift, t) => k => {
  if (!ats || !k.startsWith('mem:')) return ats?.[k] || t;
  const off = x => Math.abs(Number(x.slice(4)) + shift * 1000 - Number(k.slice(4)));
  const near = Object.keys(ats).filter(x => x.startsWith('mem:') && off(x) <= 2).sort((a, b) => off(a) - off(b))[0];
  return near ? ats[near] : t;
};
/** A beat grid as the phone sends it ({bpm, t0, b0} on the player's clock), checked: else null, never stored. */
export const slimGrid = g => {
  if (!g || typeof g !== 'object' || typeof g.bpm !== 'number' || typeof g.t0 !== 'number') return null;
  const {bpm, t0, b0} = g;
  if (!Number.isFinite(bpm) || !Number.isFinite(t0) || bpm < 20 || bpm > 400 || t0 < 0 || t0 >= 36000) return null;
  if (!Number.isInteger(b0) || b0 < 1 || b0 > 4) return null;
  return {bpm: Math.round(bpm * 100) / 100, t0: Math.round(t0 * 10000) / 10000, b0};
};
/** Two grids the same, as gridedit.same: tempo to 0.01, downbeats within 2 ms (a bar apart counts as the same). */
export const sameGrid = (a, b) => {
  if (!a || !b) return !a && !b;
  if (Math.abs(a.bpm - b.bpm) > 0.005) return false;
  const ms = g => (g.t0 - (g.b0 - 1) * 60 / g.bpm) * 1000, bar = 240000 / a.bpm, d = (((ms(a) - ms(b)) % bar) + bar) % bar;
  return Math.min(d, bar - d) <= 2;
};
const parse = (s, d) => { try { return s == null ? d : JSON.parse(s); } catch { return d; } };
const okPath = f => typeof f === 'string' && f.length > 0 && f.length <= 1024 && !/[\u0000-\u001f]/.test(f);
const SHA = /^[0-9a-f]{64}$/;

async function song(env, user, f) {
  return okPath(f) ? env.DB.prepare('SELECT * FROM songs WHERE user_id = ? AND f = ?').bind(user.id, f).first() : null;
}

const packView = s => view(parse(s.cues, {}), {shift: s.shift, grid: parse(s.grid, null), smart: parse(s.smart, [])});

// ---- the phone ---------------------------------------------------------------------------------------------------

export async function songs(env, user) {
  // (v: the sound copy's version, so a phone drops a saved one replaced at the same path, and only there once its sound
  // is up: a song listed with no v is still on the Mac (the Mac's own v/v2 in its details are left out until then);
  // who: the account, so edits held on a phone are only ever sent to the account that made them)
  const {results} = await env.DB.prepare('SELECT f, meta, max(ok, 0) ok, aac FROM songs WHERE user_id = ? ORDER BY f').bind(user.id).all();
  const noV = ({v, v2, ...m}) => m;
  return json({songs: results.map(r => ({...(r.aac ? parse(r.meta, {}) : noV(parse(r.meta, {}))), f: r.f, ok: r.ok || 0,
    ...(r.aac ? {v: r.aac.slice(0, 16)} : {})})),
    liked: user.liked || 'Liked Songs', cloud: true, who: user.id});
}

/** The song's cues and its waveform (noWave: cues only, as wave=0 on the Mac). */
export async function pack(env, user, f, noWave = false) {
  const s = await song(env, user, f);
  if (!s) return fail(404, 'not found');
  let wave = null, cloud;
  if (s.wave && !noWave) {
    try {
      const o = await r2(env, user.id).get(`u/${user.id}/${s.wave}`);
      wave = o ? parse(await o.text(), null) : null;
    } catch (err) {  // (over the R2 budget: the cues still come, from D1, without the waveform)
      if (!(err instanceof Refused)) throw err;
      cloud = (await err.response.json()).error;
    }
  }
  return json({f: s.f, cues: packView(s), wave, ...(cloud ? {cloud} : {})});
}

/** /m/aac, /play, /art: a short-lived signed address of the song's own file. */
export async function media(req, env, user, f, kind) {
  const s = await song(env, user, f);
  const sha = s && s[kind];
  if (!sha) return fail(404, kind === 'aac' ? 'no copy' : 'not found');
  return new Response(null, {status: 302, headers: {Location: await signedUrl(env, user.id, sha, kind === 'cover' ? 'jpg' : 'm4a'),
    'Cache-Control': 'no-store'}});
}

export async function review(req, env, user) {
  const b = await body(req, 4096);
  if (!b || !okPath(b.f)) return fail(400, 'bad request');
  const r = await env.DB.prepare('UPDATE songs SET ok = ? WHERE user_id = ? AND f = ?')
    .bind(b.ok === false ? -now() : now(), user.id, b.f).run();  // (taken back: minus its time, so the Mac follows)
  return r.meta.changes ? json({ok: true}) : fail(404, 'not found');
}

/** Puts a song's new cues in, only if they are still what was read (else null: read again and redo); grid: its new
 * beat grid too (the hash goes, so the Mac sends its own again once it has merged it). */
async function put(env, user, s, want, times, grid) {
  const r = grid === undefined
    ? await env.DB.prepare('UPDATE songs SET cues = ?, times = ?, updated = ? WHERE user_id = ? AND f = ? AND cues = ?')
      .bind(JSON.stringify(want), JSON.stringify(times), now(), user.id, s.f, s.cues).run()
    : await env.DB.prepare(`UPDATE songs SET cues = ?, times = ?, grid = ?, hash = NULL, updated = ?
        WHERE user_id = ? AND f = ? AND cues = ? AND grid IS ?`)
      .bind(JSON.stringify(want), JSON.stringify(times), grid === null ? null : JSON.stringify(grid), now(), user.id, s.f, s.cues, s.grid).run();
  return r.meta.changes === 1;
}

/** phone.sync in the cloud: the phone's waiting edits merged in per pad, newest edit wins, each id merged once. */
export async function sync(req, env, user) {
  const b = await body(req, 2_000_000);
  if (!b || !Array.isArray(b.edits) || b.edits.length > MAX_EDITS) return fail(400, 'bad request');
  // (made for the account the phone's list said (who): another one signed in here since, in another tab, takes none of
  // them; the phone asks for its list again and keeps them for their own)
  if (typeof b.who === 'string' && b.who && b.who !== user.id) return json({error: 'Signed in to another account.', account: user.id}, 409);
  const kept = (await env.DB.prepare('SELECT count(*) n FROM edits WHERE user_id = ?').bind(user.id).first()).n;
  if (kept + b.edits.length > MAX_KEPT) return fail(429, 'Too many changes are waiting for your Mac. Open The Crate on your Mac first.');
  if (env.LIMIT && !(await env.LIMIT.limit({key: `sync:${user.id}`})).success) return fail(429, 'Too many at once. Try again in a minute.');
  const out = {done: [], bad: [], conflicts: [], files: new Set(), undo: [], songs: new Set()};
  for (const e of b.edits) {
    if (!e || typeof e !== 'object' || typeof e.id !== 'string' || !e.id || e.id.length > 64) continue;
    const t0 = now(), t = Math.min(Number.isFinite(Number(e.t)) && Number(e.t) > 0 ? Number(e.t) : t0, t0);
    const grid = slimGrid(e.grid), gbase = grid ? slimGrid(e.gbase) : null;  // (the grid it started from: one slot)
    const ats = slimTimes(e.ats, t0);  // (several changes made offline are one edit: each slot keeps its own time, here and on the Mac)
    const edit = {base: slimAll(e.base?.pads, e.base?.mem), ...slimAll(e.pads, e.mem), ...(grid ? {grid, gbase} : {}), ...(ats ? {ats} : {})};
    let raw = JSON.stringify(edit);
    // (the id is claimed first: a resend while the first is still being merged is answered as done)
    const claim = await env.DB.prepare(`INSERT OR IGNORE INTO edits (user_id, id, f, source, t, edit_t, raw)
        VALUES (?, ?, ?, 'phone', ?, ?, ?) RETURNING seq`).bind(user.id, e.id, String(e.f || '').slice(0, 1024), t0, t, raw).first();
    if (!claim) { out.done.push(e.id); continue; }
    let res;
    try {
      res = await apply(env, user, String(e.f || ''), e.base, {pads: e.pads, mem: e.mem}, t, ats);
    } catch (err) {
      await env.DB.prepare('DELETE FROM edits WHERE seq = ? AND user_id = ?').bind(claim.seq, user.id).run();
      throw err;
    }
    if (!res) {
      await env.DB.prepare('DELETE FROM edits WHERE seq = ? AND user_id = ?').bind(claim.seq, user.id).run();
      out.bad.push(e.id);
      continue;
    }
    const g = grid ? await applyGrid(env, user, res.f, grid, gbase, ats?.grid || t) : {conflicts: [], set: false};
    res.conflicts.push(...g.conflicts);
    // (for Undo, and kept on top of the Mac's; gwon: the winner told to the phone, which the Mac takes as is)
    if (g.set) raw = JSON.stringify({...edit, gset: true, gwas: g.was, gwon: true});
    else if (g.conflicts.length) raw = JSON.stringify({...edit, gwon: false});
    for (const c of res.conflicts) out.conflicts.push({...c, f: res.f, id: e.id});
    // (an edit that changed nothing keeps only its id, so a resend is still answered as done)
    const did = res.changed || g.set;
    await env.DB.prepare('UPDATE edits SET before = ?, after = ?, conflicts = ?, raw = ? WHERE seq = ? AND user_id = ?')
      .bind(did ? JSON.stringify(res.before) : null, did ? JSON.stringify(res.want) : null,
        JSON.stringify(res.conflicts), did || res.conflicts.length ? raw : null, claim.seq, user.id).run();
    if (did) out.undo.push(e.id);
    if (res.changed) out.files.add(res.f);
    out.songs.add(res.f);
    out.done.push(e.id);
  }
  return answer(env, user, {...out, files: [...out.files].sort(), songs: [...out.songs].sort()});
}

/** One edit merged into a song's cues: {f, want, before, conflicts, changed}, or null when it doesn't come through. */
async function apply(env, user, f, base, mine, t, ats) {
  for (let i = 0; i < 5; i++) {
    const s = await song(env, user, f);
    if (!s) return null;
    const shift = Number(s.shift) || 0;
    const kb = keyed(base?.pads, base?.mem, shift), km = keyed(mine.pads, mine.mem, shift);
    if (!kb || !km) return null;
    const cur = parse(s.cues, {}), times = parse(s.times, {}), at = slotTime(ats, shift, t);
    const {want, conflicts} = merge(kb, km, cur, at, k => times[k] || 0);
    for (const k of Object.keys(want)) if (want[k] == null) delete want[k];
    const diff = changed(cur, want);
    if (!diff.length) return {f, want, before: cur, conflicts, changed: false};
    for (const k of diff) times[k] = at(k);
    if (await put(env, user, s, want, times)) return {f, want, before: cur, conflicts, changed: true};
  }
  throw new Error('busy');
}

/** The phone's beat grid into the song at once (other phones see it), one slot as phone._grid: the grid still the
 * one it started from (base) takes it; both changed: the newer edit wins, the other is a conflict it can Swap.
 * {conflicts, set, was}. The song's hash goes, so the Mac sends its own grid again after it has merged this. */
async function applyGrid(env, user, f, mine, base, t) {
  for (let i = 0; i < 5; i++) {
    const s = await song(env, user, f);
    if (!s) return {conflicts: [], set: false};
    const cur = slimGrid(parse(s.grid, null)), times = parse(s.times, {}), conflicts = [];
    if (sameGrid(mine, cur)) return {conflicts, set: false};
    let win = true;
    if (cur && !(base && sameGrid(cur, base))) {
      win = t >= (times.grid || 0);
      conflicts.push({key: 'grid', kept: win ? mine : cur, lost: win ? cur : mine, mine: win});
    }
    if (!win) return {conflicts, set: false};
    if (await put(env, user, s, parse(s.cues, {}), {...times, grid: t}, mine)) return {conflicts, set: true, was: cur};
  }
  throw new Error('busy');
}

/** The phone's answer with each song's fresh cues (packs), as app.py's phone_post. */
async function answer(env, user, got) {
  const packs = {};
  for (const f of got.songs) {
    const s = await song(env, user, f);
    if (s) packs[f] = packView(s);
  }
  return json({...got, packs});
}

/** Undo of a whole sync, or one slot that both changed swapped: a new edit of its own, which the Mac takes too. */
export async function undoOrSwap(req, env, user, swap) {
  const b = await body(req, 4096), id = String(b?.id || '');
  const rec = id && await env.DB.prepare('SELECT * FROM edits WHERE user_id = ? AND id = ?').bind(user.id, id).first();
  const no = fail(400, 'That can\'t be taken back any more.');
  if (!rec) return no;
  let back, gridBack = null, gridNone = false;  // (gridBack: the grid that goes back in, the beat grid being one slot too)
  if (swap) {
    const x = parse(rec.conflicts, []).find(c => c.key === String(b.key || ''));
    if (!x) return no;
    if (x.key === 'grid') { gridBack = slimGrid(x.lost); back = {}; if (!gridBack) return no; } else back = {[x.key]: x.lost};
  } else {
    if (!rec.before) return no;
    const before = parse(rec.before, {}), after = parse(rec.after, {}), raw = parse(rec.raw, {});
    back = Object.fromEntries(changed(before, after).map(k => [k, before[k] ?? null]));
    if (raw.gset) gridBack = slimGrid(raw.gwas);
    gridNone = !!raw.gset && !gridBack && slimGrid(raw.grid);  // (the song had no grid before it: none again, if still the phone's)
  }
  for (let i = 0; i < 5; i++) {
    const s = await song(env, user, rec.f);
    if (!s) return no;
    const cur = parse(s.cues, {}), times = parse(s.times, {}), t = now(), want = {...cur};
    for (const [k, v] of Object.entries(back)) { if (v) want[k] = clean(v); else delete want[k]; }
    for (const k of changed(cur, want)) times[k] = t;
    const gNow = slimGrid(parse(s.grid, null)), regrid = gridBack && !sameGrid(gridBack, gNow);
    const unset = !!gridNone && !!gNow && sameGrid(gNow, gridNone), kept = !!gridNone && !!gNow && !unset;  // (kept: changed on the Mac since)
    if (regrid || unset) times.grid = t;
    if (!(await put(env, user, s, want, times, regrid ? gridBack : unset ? null : undefined))) continue;
    const from = unkeyed(cur), to = unkeyed(want);
    await env.DB.prepare(`INSERT INTO edits (user_id, id, f, source, t, edit_t, raw, before, after, conflicts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')`).bind(user.id, `${swap ? 's' : 'u'}-${random(12)}`, rec.f,
      swap ? 'swap' : 'undo', t, t, JSON.stringify({base: from, ...to, ...(regrid ? {grid: gridBack, gbase: gNow, gset: true, gwas: gNow, gwon: true} : unset ? {gclear: true, gwas: gNow} : {})}),
      JSON.stringify(cur), JSON.stringify(want)).run();
    return answer(env, user, {files: [rec.f], songs: [rec.f], kept: kept ? ['grid'] : []});
  }
  throw new Error('busy');
}

// ---- the Mac -----------------------------------------------------------------------------------------------------

export async function macState(env, user) {
  const L = limits(env);
  const {results: s} = await env.DB.prepare('SELECT f, hash FROM songs WHERE user_id = ?').bind(user.id).all();
  const {results: b} = await env.DB.prepare('SELECT sha FROM blobs WHERE user_id = ? AND pending = 0').bind(user.id).all();
  const last = await env.DB.prepare('SELECT max(seq) n FROM edits WHERE user_id = ?').bind(user.id).first();
  const u = await env.DB.prepare('SELECT lists_hash, style_at, name, email, pw IS NOT NULL AS has_pw, mac_progress, safe_ask, lists_v FROM users WHERE id = ?').bind(user.id).first();
  const safe = askOf(u);
  const turn = turnOf(parse(u?.mac_progress, null));
  return json({email: user.email, name: ownName(u), bytes: user.bytes_used, quota: L.bytes, maxSongs: L.songs, lists: u?.lists_hash || null,
    mine: {v: u?.lists_v || 0, who: user.id},  // (your own playlists' version: the Mac reads them only when it moved, mylists.js)
    imports: true,  // (takes the SoundCloud playlists' own track lists beside the decks': putLists)
    ...(turn ? {turn} : {}),  // (a Mac of the account sending now: {by, label}; another Mac waits, asking nothing: sender.js)
    audio: L.audio,  // (false: songs' sound and covers stay on the Mac; only waveforms and playlists come up)
    cost: await meter(env, user.id),  // (this month's estimate against its limit: {usd, cap, warn, limited})
    hold: await hold(env, user.id),  // (an upload would be refused now: its words, and the Mac sends no file until it's gone)
    unread: await unread(env, user.id),  // (the bell's count)
    password: !!u?.has_pw,  // (no password yet: the Mac offers Set a password)
    choice: await choiceOf(env, user),  // (whose sound goes up: {all}, {lists}, or null: details only until chosen)
    styleAt: u?.style_at || 0,  // (when the account's cue style was learnt: the Mac fetches it only when newer)
    ...(safe ? {safe} : {}),  // (an Undo pressed on the phone away from home, for this Mac to do: safe.js)
    ...(isAdmin(env, user) ? {admin: true, asks: await openAsks(env)} : {}),  // (the administrator's Mac: requests to answer, and a notification)
    songs: Object.fromEntries(s.map(r => [r.f, r.hash])), blobs: b.map(r => r.sha), last: last.n || 0});
}

/** How far the Mac is in sending its songs (cloud.py's progress): kept for the phone's one line (/api/me). */
export async function macProgress(req, env, user) {
  const b = await body(req, 1000), int = v => Number.isInteger(v) && v >= 0 && v <= 1e7;
  if (!b || !int(b.n) || !int(b.N) || typeof b.sending !== 'boolean') return fail(400, 'bad request');
  await env.DB.prepare(`UPDATE users SET mac_progress = json_set(CASE WHEN json_valid(mac_progress) THEN mac_progress ELSE '{}' END,
      '$.n', ?, '$.N', ?, '$.sending', json(?)), mac_at = ? WHERE id = ?`)  // (the sending turn beside it stays: sender.js)
    .bind(Math.min(b.n, b.N), b.N, b.sending ? 'true' : 'false', now(), user.id).run();
  return json({ok: true});
}

/** The phone's view of it: {n, N, sending, ago} (seconds since the Mac said so), or null before it ever did. */
export async function macSeen(env, user) {
  const u = await env.DB.prepare('SELECT mac_progress, mac_at FROM users WHERE id = ?').bind(user.id).first();
  const p = parse(u?.mac_progress, null);
  return p && typeof p === 'object' && Number.isInteger(p.N)  // (a turn taken before any progress: still none)
    ? {n: p.n | 0, N: p.N | 0, sending: !!p.sending, ago: Math.max(0, now() - (u.mac_at || 0))} : null;
}

/** Which songs the phone keeps (and the Mac sends the sound of): {all: true}, {lists: [names]}, or null before it's chosen. */
export async function choiceOf(env, user) {
  const u = await env.DB.prepare('SELECT phone_songs FROM users WHERE id = ?').bind(user.id).first();
  const c = parse(u?.phone_songs, null);
  return c && c.all === true ? {all: true} : c && Array.isArray(c.lists) && c.lists.length ? {lists: c.lists} : null;
}

/** The phone's answer to "Which songs on this phone?": All songs, or only these playlists (1 to 200 of them, by name). */
export async function setChoice(req, env, user) {
  const b = await body(req, 100_000), name = n => typeof n === 'string' && n.length > 0 && n.length <= 300;
  const c = b && b.all === true ? {all: true}
    : b && Array.isArray(b.lists) && b.lists.length > 0 && b.lists.length <= 200 && b.lists.every(name) ? {lists: [...new Set(b.lists)]} : null;
  if (!c) return fail(400, 'bad request');
  await env.DB.prepare('UPDATE users SET phone_songs = ? WHERE id = ?').bind(JSON.stringify(c), user.id).run();
  return json({choice: c});
}

/** No room for `n` more bytes: the account's month at its limit (its words, with the button), else its space or the cloud's. */
async function full(env, user, at, n) {
  const ok = await env.DB.prepare(`SELECT ${withinLimit(env, at, '?1', 'bytes_used + ?2', 1, 0, user)} AS ok FROM users WHERE id = ?1`)
    .bind(user.id, n).first();
  return ok && !ok.ok ? limited(env, at) : fail(413, 'Your cloud space is full.');
}

/** A file (small AAC, waveform JSON, cover) from the Mac: streamed to R2, which checks its sha256 (no hashing here:
 * the Workers free plan's CPU time); its size counted in D1 against the account's space and the cloud's whole ceiling
 * (limits.js, under R2's free 10 GB) before the put, and the put against the R2 budget (spend.js). */
export async function blob(req, env, user) {
  const q = new URL(req.url).searchParams, sha = q.get('sha') || '', kind = q.get('kind') || '';
  if (!SHA.test(sha) || !['aac', 'wave', 'cover'].includes(kind)) return fail(400, 'bad request');
  const max = kind === 'aac' ? 64 << 20 : 4 << 20, n = Number(req.headers.get('Content-Length') || 0);
  if (!n || n > max) return fail(413, 'too large');  // (the Mac tells this from a full space by the words)
  const L = limits(env);
  if (!L.audio && kind !== 'wave') return fail(413, 'Songs stay on your own Mac and iCloud.');
  let had = await env.DB.prepare('SELECT pending, size, created FROM blobs WHERE user_id = ? AND sha = ?').bind(user.id, sha).first();
  if (had && had.pending && had.created < now() - 86400) {  // (a put cut short a day ago: its place let go, and sent again)
    // (taken over with a token of this request's own, so its file, if R2 kept one, goes while the row still holds the
    // place: no other put of it can start meanwhile, and R2 never keeps a file nobody counts)
    const mine = 1 + crypto.getRandomValues(new Uint32Array(1))[0] % 2_000_000_000;
    // (and its lease started again with it: no other request takes it over too, nor gc lets it go, while this one works)
    const took = await env.DB.prepare('UPDATE blobs SET pending = ?, created = ? WHERE user_id = ? AND sha = ? AND pending = ?')
      .bind(mine, now(), user.id, sha, had.pending).run();
    if (took.meta.changes !== 1) return fail(409, 'That file is still on its way.');
    await r2(env, user.id).delete(`u/${user.id}/${sha}`);  // (DeleteObject is free at R2: never refused)
    const d = await env.DB.prepare('DELETE FROM blobs WHERE user_id = ? AND sha = ? AND pending = ?').bind(user.id, sha, mine).run();
    if (d.meta.changes === 1) await env.DB.prepare('UPDATE users SET bytes_used = max(0, bytes_used - ?) WHERE id = ?').bind(had.size, user.id).run();
    had = null;
  }
  if (had) return had.pending ? fail(409, 'That file is still on its way.') : json({ok: true, had: true});
  // (refused now, by the budget or a stop: said before anything is written for it; the put itself is counted again)
  const no = await refusal(env, user.id);
  if (no) return no;
  // (reserved before the put, so uploads at the same moment can't pass the ceilings together; refunded if it fails)
  // (and the account's month, with this file kept and its put, within its limit)
  const at = new Date(), room = await env.DB.prepare(`UPDATE users SET bytes_used = bytes_used + ?1 WHERE id = ?2
      AND bytes_used + ?1 <= ?3 AND ${withinLimit(env, at, '?2', 'bytes_used + ?1', 1, 0, user)}
      AND ((SELECT coalesce(sum(bytes_used), 0) FROM users) + (SELECT coalesce(sum(size), 0) FROM orphans)) + ?1 <= ?4`)
    .bind(n, user.id, L.bytes, L.total).run();
  if (room.meta.changes !== 1) return full(env, user, at, n);
  const refund = () => env.DB.prepare('UPDATE users SET bytes_used = max(0, bytes_used - ?) WHERE id = ?').bind(n, user.id).run();
  try { await notePeak(env, at); } catch (err) { await refund(); throw err; }  // (no put made: its space given back)
  // (its row says "on its way" with this put's own token until the put is done: gc and an account's delete leave it be)
  const tok = 1 + crypto.getRandomValues(new Uint32Array(1))[0] % 2_000_000_000;
  const ins = await env.DB.prepare('INSERT OR IGNORE INTO blobs (user_id, sha, kind, size, created, pending) VALUES (?, ?, ?, ?, ?, ?)')
    .bind(user.id, sha, kind, n, now(), tok).run();
  if (ins.meta.changes !== 1) { await refund(); return fail(409, 'That file is still on its way.'); }
  const drop = async () => {  // (refunded only if this put's row was still there: else whatever removed it refunded it)
    const d = await env.DB.prepare('DELETE FROM blobs WHERE user_id = ? AND sha = ? AND pending = ?').bind(user.id, sha, tok).run();
    if (d.meta.changes === 1) await refund();
  };
  const key = `u/${user.id}/${sha}`, bucket = r2(env, user.id);
  let obj;
  try {
    if (!req.body) throw new TypeError('no body');
    obj = await bucket.put(key, req.body, {sha256: sha, httpMetadata: {contentType:
      kind === 'aac' ? 'audio/mp4' : kind === 'cover' ? 'image/jpeg' : 'application/json'}});
  } catch (err) {  // (a checksum that doesn't match, or a body cut short: R2 keeps nothing; or over the R2 budget)
    await drop();
    if (err instanceof Refused) return err.response;
    console.error('upload refused', err && err.message);
    return fail(400, 'That file didn\'t arrive whole.');
  }
  if (!obj || obj.size !== n) {
    await bucket.delete(key);
    await drop();
    return fail(400, 'That file didn\'t arrive whole.');
  }
  // (its row and its account still there after the put: else gc or the account's delete let it go meanwhile, and the
  // file goes too, so R2 never keeps a file nobody counts)
  const kept = await env.DB.prepare(`UPDATE blobs SET pending = 0 WHERE user_id = ?1 AND sha = ?2 AND pending = ?3
      AND EXISTS (SELECT 1 FROM users WHERE id = ?1)`).bind(user.id, sha, tok).run();
  if (kept.meta.changes !== 1) {
    // (a newer put of the same file (its row, after this one's was let go) keeps the file: same sha256, same bytes)
    if (!await env.DB.prepare('SELECT 1 FROM blobs WHERE user_id = ? AND sha = ?').bind(user.id, sha).first()) await bucket.delete(key);
    await drop();
    return fail(409, 'Send that file again.');
  }
  return json({ok: true});
}

/** The Mac has taken the phone's edits up to `seq` (it asks for those after it): kept, so the administrator's delete
 * can tell the edits it hasn't taken yet (admin.js). Only ever forward, and never past the newest edit there is. */
const macTook = (env, user, seq) => seq > 0 && env.DB.prepare(`UPDATE users SET mac_seq = ?1 WHERE id = ?2 AND mac_seq < ?1
    AND ?1 <= coalesce((SELECT max(seq) FROM edits WHERE user_id = ?2), 0)`).bind(seq, user.id).run();

/**
 * The Mac's songs, changed or new: each as the Mac has it now, after the phone edits up to `ack` (seq) went in there.
 * Phone edits after `ack` stay on top until the Mac takes them.
 */
export async function putSongs(req, env, user) {
  const b = await body(req, 8_000_000);
  if (!b || !Array.isArray(b.songs) || b.songs.length > MAX_SONGS) return fail(400, 'bad request');
  const ack = Number.isInteger(b.ack) && b.ack >= 0 ? b.ack : 0, t = now(), p = limits(env);
  await macTook(env, user, ack);
  // (edits the Mac has taken, older than 30 days, go: undo stops there)
  await env.DB.prepare('DELETE FROM edits WHERE user_id = ? AND seq <= ? AND t < ?').bind(user.id, ack, t - 30 * 86400).run();
  if (typeof b.liked === 'string' && b.liked.length <= 200)
    await env.DB.prepare('UPDATE users SET liked = ? WHERE id = ?').bind(b.liked, user.id).run();
  const count = (await env.DB.prepare('SELECT count(*) n FROM songs WHERE user_id = ?').bind(user.id).first()).n;
  let added = 0;
  const bad = [];
  for (const x of b.songs) {
    try {
      if (!x || !okPath(x.f) || typeof x.hash !== 'string' || x.hash.length > 128) throw new TypeError('bad song');
      const meta = JSON.stringify(x.meta && typeof x.meta === 'object' && !Array.isArray(x.meta) ? x.meta : {});
      const grid = x.grid == null ? null : JSON.stringify(x.grid), smart = x.smart == null ? null : JSON.stringify(x.smart);
      if (meta.length > 16384 || (grid && grid.length > 262144) || (smart && smart.length > 16384)) throw new TypeError('too large');
      const mac = tidy(x.cues || {});
      for (const k of Object.keys(mac)) if (!mac[k]) delete mac[k];
      for (const kind of ['aac', 'wave', 'cover']) {
        if (x[kind] == null) continue;
        if (!SHA.test(x[kind]) || !(await env.DB.prepare('SELECT 1 FROM blobs WHERE user_id = ? AND sha = ? AND kind = ? AND pending = 0')
          .bind(user.id, x[kind], kind).first())) throw new TypeError(`${kind} not uploaded`);
      }
      const old = await song(env, user, x.f);
      if (!old && count + added >= p.songs) throw new RangeError('song limit');
      // the phone's edits the Mac hasn't taken yet go back on top of what it sent
      const {results: later} = await env.DB.prepare('SELECT after, before, raw FROM edits WHERE user_id = ? AND f = ? AND seq > ? AND after IS NOT NULL ORDER BY seq')
        .bind(user.id, x.f, ack).all();
      const cues = {...mac}, times = parse(old?.times, {}), was = parse(old?.mac, {});
      // (each slot dated by when the Mac really changed it, as phone.mac_times: an upload can come much later)
      const mt = x.times && typeof x.times === 'object' ? x.times : {};
      for (const k of changed(was, mac)) times[k] = Number.isFinite(mt[k]) && mt[k] > 0 && mt[k] <= t ? Math.floor(mt[k]) : t;
      let top = null, none = false;  // (a phone's beat grid the Mac hasn't taken yet, or its Undo to none: on top too, the hash let go till it has)
      for (const r of later) {
        const before = parse(r.before, {}), after = parse(r.after, {}), raw = parse(r.raw, {});
        for (const k of changed(before, after)) { if (after[k]) cues[k] = after[k]; else delete cues[k]; }
        if (raw.gset && slimGrid(raw.grid)) [top, none] = [slimGrid(raw.grid), false];
        if (raw.gclear) [top, none] = [null, true];
      }
      // the Mac's grid dated as its cues: when it was set there; changed with no date, now (a phone's on top keeps its own)
      if (!top && !none && Number.isFinite(mt.grid) && mt.grid > 0 && mt.grid <= t) times.grid = mt.grid;
      else if (!top && !none && old && !sameGrid(slimGrid(x.grid), slimGrid(parse(old.grid, null)))) times.grid = t;
      const shift = Number.isFinite(Number(x.shift)) ? Number(x.shift) : 0;
      await env.DB.prepare(`INSERT INTO songs (user_id, f, hash, meta, mac, cues, times, shift, grid, smart, aac, wave, cover, ok, updated)
          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          ON CONFLICT (user_id, f) DO UPDATE SET hash = excluded.hash, meta = excluded.meta, mac = excluded.mac,
            cues = excluded.cues, times = excluded.times, shift = excluded.shift, grid = excluded.grid, smart = excluded.smart,
            aac = CASE WHEN ? THEN songs.aac ELSE excluded.aac END, wave = excluded.wave, cover = excluded.cover, updated = excluded.updated,
            ok = CASE WHEN excluded.ok > abs(songs.ok) THEN excluded.ok ELSE songs.ok END`)
        .bind(user.id, x.f, top || none ? null : x.hash, meta, JSON.stringify(mac), JSON.stringify(cues), JSON.stringify(times), shift,
          top ? JSON.stringify(top) : none ? null : grid, smart,
          x.aac || null, x.wave || null, x.cover || null, Number(x.ok) > 0 && Number(x.ok) <= t ? Math.floor(Number(x.ok)) : 0, t,
          'aac' in x ? 0 : 1).run();  // (no aac said: the sound already up stays; only null takes it out)  // (a review: the newer one wins)
      if (!old) added++;
    } catch (err) {
      if (!(err instanceof TypeError || err instanceof RangeError)) throw err;
      bad.push({f: x && typeof x.f === 'string' ? x.f.slice(0, 1024) : null, error: err.message});
    }
  }
  return json({ok: true, bad});
}

export async function removeSongs(req, env, user) {
  const b = await body(req, 2_000_000);
  if (!b || !Array.isArray(b.files) || b.files.length > 5000) return fail(400, 'bad request');
  let n = 0;
  for (const f of b.files.filter(okPath))
    n += (await env.DB.prepare('DELETE FROM songs WHERE user_id = ? AND f = ?').bind(user.id, f).run()).meta.changes;
  return json({ok: true, removed: n});
}

/** Each Mac's playlists in the one file, when two Macs of the account send theirs: stored (the file's lists) with this
 * Mac's (mine) in place of its own from before, and every other Mac's left as they were. A list only one Mac has is
 * that Mac's (by); one both have (All songs, a genre) shows the songs of both (files), each Mac's part kept (parts) so
 * each changes or drops only its own. The order stays put (a new list goes last), so the same lists sent again make
 * the same file. A list from before tags (no by) goes with the first tagged copy, as a copy from before replaced it.
 * keep: the other Macs whose parts stay (a Mac that left, or sent nothing for STALE_DAYS, has its part go). */
export function mergeLists(stored, mine, tag, keep = null) {
  const out = [], at = new Map(), took = new Set(), kept = k => k !== tag && (!keep || keep.has(k));
  for (const l of Array.isArray(stored) ? stored : []) {
    if (!l || typeof l.name !== 'string' || !Array.isArray(l.files)) continue;
    const parts = {};
    if (l.parts && typeof l.parts === 'object') {
      for (const [k, v] of Object.entries(l.parts)) if (kept(k) && Array.isArray(v)) parts[k] = v;
    } else if (typeof l.by === 'string' && l.by && kept(l.by)) parts[l.by] = l.files;
    if (!at.has(l.name)) at.set(l.name, out.length);
    out.push({name: l.name, parts});
  }
  for (const l of mine) {
    if (!at.has(l.name)) {
      at.set(l.name, out.length);
      out.push({name: l.name, parts: {}});
    }
    const p = out[at.get(l.name)].parts;
    p[tag] = took.has(l.name) ? [...new Set([...p[tag], ...l.files])] : l.files;  // (two of its own by one name: as one)
    took.add(l.name);
  }
  return out.filter(l => Object.keys(l.parts).length).map(({name, parts}) => {
    const by = Object.keys(parts).sort();
    return by.length === 1 ? {name, files: parts[by[0]], by: by[0]}
      : {name, files: [...new Set(by.flatMap(k => parts[k]))], parts: Object.fromEntries(by.map(k => [k, parts[k]]))};
  });
}

/** The decks' playlists from the Mac (the phone's filter, in their order), kept as one file: u/<id>/lists.json. A Mac
 * that says which it is (mac) replaces only its own lists: another Mac's stay (mergeLists; who has lists there:
 * mac_progress.lby, so one Mac alone never reads the old file). {ok, hash}: the cloud's lists now (the Mac sends its
 * own again once another Mac's changed them, so both land whatever the order). The day each Mac last sent its own
 * (mac_progress.lat, written with lby): one that left (sender.js release) or sent nothing for STALE_DAYS (it sends
 * its own at least weekly while it's on: a Mac given away, or set up again under a new install id) has its part go
 * at the next Mac's put, never the sending Mac's own. The file is an object ({lists}), so more can sit beside lists. */
export const STALE_DAYS = 60;

/** The SoundCloud playlists' own track lists as a Mac sends them, cleaned: [{id, name, url, items}], in SoundCloud's
 * order. An item is a song's path, or {t, a, url} while the song is still on its way. null: not a list of them. */
export function cleanImports(v) {
  if (!Array.isArray(v) || v.length > 500) return null;
  const out = [], word = (x, n) => typeof x === 'string' ? x.slice(0, n) : '';
  for (const i of v) {
    if (!i || typeof i.id !== 'string' || !/^[\w-]{1,40}$/.test(i.id) || typeof i.name !== 'string' || !i.name
        || !Array.isArray(i.items)) return null;
    const link = u => typeof u === 'string' && u.length <= 500 && /^https:\/\//.test(u) ? u : '';
    out.push({id: i.id, name: i.name.slice(0, 300), url: link(i.url), items: i.items.slice(0, 5000).map(x => typeof x === 'string' ? (okPath(x) ? x : null)
      : x && typeof x === 'object' && typeof x.t === 'string' ? {t: word(x.t, 300), a: word(x.a, 200), url: link(x.url)} : null).filter(Boolean)});
  }
  return out;
}

export async function putLists(req, env, user) {
  const b = await body(req, 8_000_000);
  const h = b && b.hash, lists = b && b.lists, tag = b && b.mac;
  if (typeof h !== 'string' || !/^[0-9a-f]{64}$/.test(h) || !Array.isArray(lists) || lists.length > 2000
      || (tag !== undefined && (typeof tag !== 'string' || !/^[0-9a-f]{16}$/.test(tag)))) return fail(400, 'bad request');
  const clean = [];
  for (const l of lists) {
    if (!l || typeof l.name !== 'string' || l.name.length > 300 || !Array.isArray(l.files) || l.files.length > 100000)
      return fail(400, 'bad request');
    clean.push({name: l.name, files: l.files.filter(okPath)});
  }
  // (your tags' names by id, sent once here: each song row carries only its tags' ids, so a rename is one write)
  const tg = b.tags, tags = {};
  if (tg !== undefined && (!tg || typeof tg !== 'object' || Array.isArray(tg) || Object.keys(tg).length > 20000)) return fail(400, 'bad request');
  for (const [id, name] of Object.entries(tg || {}))
    if (/^[0-9a-f]{1,20}$/.test(id) && typeof name === 'string' && name.length <= 200) tags[id] = name;
  const last = b.imports === null;  // (this Mac couldn't read them this time: its last ones stay)
  const imports = b.imports === undefined || last ? [] : cleanImports(b.imports);  // (each kept with the Mac it's from: by)
  if (!imports) return fail(400, 'bad request');
  const L = limits(env);
  let text, n, hash, owners, seen, days;
  const make = async (u) => {  // (the file this put makes, from the lists there now: made again if they changed meanwhile)
    const lby = parse(u.lby, []), w = parse(u.lat, null), when = w && typeof w === 'object' && !Array.isArray(w) ? w : {};
    const day = Math.floor(t / 86400), sent = k => Number.isInteger(when[k]) ? when[k] : day;  // (none yet: from today)
    const keep = new Set((Array.isArray(lby) ? lby : []).filter(k => k !== tag && sent(k) >= day - STALE_DAYS));
    const others = keep.size > 0;
    // (by: each Mac's own tags, {mac: {id: name}}, kept like its lists: a Mac that leaves or goes quiet takes its own)
    const o = tag && (others || last) ? await r2(env, user.id).get(`u/${user.id}/lists.json`) : null, was = o ? parse(await o.text(), {}) : null;
    const had = (Array.isArray(was?.imports) ? was.imports : []).filter(i => i);
    let sc = last ? had.filter(i => i.by === tag) : imports.map(i => tag ? {...i, by: tag} : i);
    let out = clean, merged = false, by = tag && Object.keys(tags).length ? {[tag]: tags} : {};
    if (!tag) owners = [];  // (a Mac from before tags: its lists are the lists, as before)
    else if (!others) {  // (this Mac alone)
      out = clean.map(l => ({...l, by: tag}));
      owners = clean.length || by[tag] || sc.length ? [tag] : [];
    } else {
      out = mergeLists(was?.lists, clean, tag, keep);
      const wb = was?.tagsBy && typeof was.tagsBy === 'object' && !Array.isArray(was.tagsBy) ? was.tagsBy : {};
      for (const [k, v] of Object.entries(wb))
        if (k !== tag && keep.has(k) && v && typeof v === 'object' && !Array.isArray(v)) by[k] = v;
      sc = [...had.filter(i => i.by !== tag && keep.has(i.by)), ...sc]
        .sort((x, y) => x.by < y.by ? -1 : x.by > y.by ? 1 : 0);
      owners = [...new Set([...out.flatMap(l => l.by ? [l.by] : Object.keys(l.parts)), ...Object.keys(by), ...sc.map(i => i.by)])].sort();
      merged = true;
    }
    // (the phone reads one {id: name} map, every Mac's; in Mac order, so the same tags sent again make the same file)
    const macs = Object.keys(by).sort(), all = tag ? Object.assign({}, ...macs.map(k => by[k])) : tags;
    days = Object.fromEntries(owners.map(k => [k, k === tag ? day : sent(k)]));
    text = JSON.stringify({lists: out, ...(sc.length ? {imports: sc} : {}),
      ...(Object.keys(all).length ? {tags: all, ...(macs.length ? {tagsBy: Object.fromEntries(macs.map(k => [k, by[k]]))} : {})} : {})});
    const bytes = new TextEncoder().encode(text);
    n = bytes.byteLength;
    hash = merged ? [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(x => x.toString(16).padStart(2, '0')).join('') : h;
    seen = u.lists_hash || '';
  };
  // (its size in bytes_used, as the files': a smaller copy always fits, a larger one only within both ceilings; the
  // larger of the old and new counted until the put is done. One copy on its way at a time (lists_busy), and only over
  // the lists it was made from (lists_hash unchanged), so the size counted is always the copy R2 keeps and no Mac's
  // lists are put over another's landing meanwhile)
  const at = new Date(), t = now();
  let room, old;
  for (let i = 0; i < 3 && !room?.meta.changes; i++) {  // (old: the size counted before, put back if the put is refused)
    const u = await env.DB.prepare(`SELECT lists_bytes, lists_busy > ? AS busy, lists_hash,
        CASE WHEN json_valid(mac_progress) THEN json_extract(mac_progress, '$.lby') END AS lby,
        CASE WHEN json_valid(mac_progress) THEN json_extract(mac_progress, '$.lat') END AS lat FROM users WHERE id = ?`).bind(t, user.id).first();
    if (!u || u.busy) return fail(u ? 409 : 401, u ? 'Your playlists are already on their way.' : 'Sign in again.');
    old = u.lists_bytes;
    if (text === undefined || seen !== (u.lists_hash || '')) await make(u);
    room = await env.DB.prepare(`UPDATE users SET bytes_used = bytes_used - lists_bytes + max(lists_bytes, ?1),
        lists_bytes = max(lists_bytes, ?1), lists_busy = ?5 + 120 WHERE id = ?2 AND lists_busy <= ?5 AND lists_bytes = ?6
        AND coalesce(lists_hash, '') = ?7
        AND (?1 <= lists_bytes OR (bytes_used - lists_bytes + ?1 <= ?3
          AND ${withinLimit(env, at, '?2', 'bytes_used - lists_bytes + ?1', 1, 0, user)}
          AND ((SELECT coalesce(sum(bytes_used), 0) FROM users) + (SELECT coalesce(sum(size), 0) FROM orphans)) - lists_bytes + ?1 <= ?4))`)
      .bind(n, user.id, L.bytes, L.total, t, old, seen).run();
    if (!room.meta.changes && await env.DB.prepare("SELECT 1 FROM users WHERE id = ? AND lists_bytes = ? AND coalesce(lists_hash, '') = ?")
      .bind(user.id, old, seen).first()) break;
  }
  if (room.meta.changes !== 1) {
    if (await env.DB.prepare("SELECT 1 FROM users WHERE id = ? AND (lists_busy > ? OR coalesce(lists_hash, '') != ?)").bind(user.id, t, seen).first())
      return fail(409, 'Your playlists are already on their way.');
    return full(env, user, at, n);
  }
  let tried = false;
  try {  // (lists_hash unchanged either way, so the Mac sends it again)
    await notePeak(env, at);
    tried = true;
    await r2(env, user.id).put(`u/${user.id}/lists.json`, text, {httpMetadata: {contentType: 'application/json'}});
  } catch (err) {
    // (over the R2 budget, or the peak not noted: no put was made, so the old copy stays, counted at its own size again;
    // any other failure may have left either copy: counted at the larger)
    await (!tried || err instanceof Refused
      ? env.DB.prepare(`UPDATE users SET bytes_used = max(0, bytes_used - lists_bytes + ?1), lists_bytes = ?1, lists_busy = 0
          WHERE id = ?2`).bind(old, user.id)
      : env.DB.prepare('UPDATE users SET lists_busy = 0 WHERE id = ?').bind(user.id)).run();
    throw err;
  }
  await env.DB.prepare(`UPDATE users SET bytes_used = max(0, bytes_used - lists_bytes + ?1), lists_bytes = ?1, lists_hash = ?2,
      lists_busy = 0, mac_progress = json_set(CASE WHEN json_valid(mac_progress) THEN mac_progress ELSE '{}' END, '$.lby', json(?4),
        '$.lat', json(?5))
      WHERE id = ?3`).bind(n, hash, user.id, JSON.stringify(owners), JSON.stringify(days)).run();
  return json({ok: true, hash});
}

/** /api/dj/playlists for the phone, as the Mac answers it. */
export async function lists(env, user) {
  const o = await r2(env, user.id).get(`u/${user.id}/lists.json`);
  if (!o) return fail(404, 'not found');
  return new Response(o.body, {headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}});
}

/** The phone's edits after `since` (as the phone sent them: the Mac runs phone.sync on them) and every review. */
export async function macEdits(req, env, user) {
  const since = Math.max(0, Number.parseInt(new URL(req.url).searchParams.get('since') || '0', 10) || 0);
  await macTook(env, user, since);
  const {results} = await env.DB.prepare(`SELECT seq, id, f, source, edit_t, raw FROM edits
      WHERE user_id = ? AND seq > ? AND raw IS NOT NULL ORDER BY seq LIMIT 500`).bind(user.id, since).all();
  const {results: ok} = await env.DB.prepare('SELECT f, ok FROM songs WHERE user_id = ? AND ok != 0').bind(user.id).all();
  return json({edits: results.map(r => ({seq: r.seq, id: r.id, f: r.f, source: r.source, t: r.edit_t, ...parse(r.raw, {})})),
    reviews: Object.fromEntries(ok.map(r => [r.f, r.ok]))});
}

/** gc's files to let go (?1 the account, ?2 unused since, ?3 on its way since). The files its songs name are gathered
 * once: one pass over the songs (each row's three files at once) and one over the files. A lookup into the songs for
 * each file read songs x files rows, 1.4 million a run for one library, and spent D1's whole day of reads by itself
 * (Dec 21: every sign-in failed until midnight UTC); one pass a kind of file read the songs six times (three scans and
 * their union), and json_each counted each song's three files as rows too. */
export const GC_UNUSED = `SELECT sha, size, pending FROM blobs WHERE user_id = ?1
    AND ((pending = 0 AND created < ?2 AND sha NOT IN (
        SELECT x.sha FROM (SELECT CASE k.n WHEN 1 THEN s.aac WHEN 2 THEN s.wave ELSE s.cover END sha
            FROM songs s, (SELECT 1 n UNION ALL SELECT 2 UNION ALL SELECT 3) k WHERE s.user_id = ?1) x
        WHERE x.sha IS NOT NULL))
      OR (pending <> 0 AND created < ?3))`;

/** Files no song points at any more (older than 10 minutes: an upload just made waits for its song) leave R2. A file on
 * its way stays, unless a day old (its put long gone: if it ever lands, the upload takes it out again, blob). */
export async function gc(env, user) {
  const t = now(), {results} = await env.DB.prepare(GC_UNUSED)
    .bind(user.id, t - 600, t - 86400).all();
  for (const r of results) {
    const del = await env.DB.prepare('DELETE FROM blobs WHERE user_id = ? AND sha = ? AND pending = ?').bind(user.id, r.sha, r.pending).run();
    if (del.meta.changes !== 1) continue;
    await r2(env, user.id).delete(`u/${user.id}/${r.sha}`);  // (DeleteObject is free at R2: never refused)
    await env.DB.prepare('UPDATE users SET bytes_used = max(0, bytes_used - ?) WHERE id = ?').bind(r.size, user.id).run();
  }
  return json({ok: true, removed: results.length});
}

/** Everything of this user's gone: songs, edits, files, sessions, the account. */
export async function deleteAccount(env, user, first = []) {  // (first: statements in the same batch, before the rows go)
  // the rows first (with the files they name): an upload already on its way is then refused. The files stay counted in
  // the cloud's total (orphans) until R2 has let them go: here, or by the cron's watch if this is cut short. A file on
  // its way stays counted a day (until), deleted again by every watch: its put, landing late, finds no row and takes
  // it out itself (blob)
  const t = now(), [files] = (await env.DB.batch([...first,
    env.DB.prepare(`INSERT OR IGNORE INTO orphans (key, size, until)
        SELECT 'u/' || ?1 || '/' || sha, size, CASE WHEN pending <> 0 THEN ?2 + 86400 END FROM blobs WHERE user_id = ?1
        UNION ALL SELECT 'u/' || ?1 || '/lists.json', lists_bytes, CASE WHEN lists_busy > ?2 THEN ?2 + 86400 END
          FROM users WHERE id = ?1 RETURNING key, until`).bind(user.id, t)].concat(
    ['edits', 'songs', 'blobs', 'sessions', 'identities', 'signin_codes', 'device_codes', 'asks', 'inbox', 'password_resets', 'sc_asks', 'playlists'].map(tb =>
      env.DB.prepare(`DELETE FROM ${tb} WHERE user_id = ?`).bind(user.id)),
    env.DB.prepare('DELETE FROM invites WHERE user_id = ?').bind(user.id),  // (a used invite gone: never usable again)
    ...forgetStyle(env, user.id),  // (its installs' shared cue styles, and their claims)
    env.DB.prepare('DELETE FROM users WHERE id = ?').bind(user.id)))).slice(first.length);
  // the files by name (deletes are free at R2), then one listing for anything that landed meanwhile (Class A, counted;
  // past the budget it is skipped and logged: the files named in D1 are gone already)
  const keys = files.results.map(r => r.key), bucket = r2(env, user.id);
  for (let i = 0; i < keys.length; i += 1000) {
    const some = files.results.slice(i, i + 1000);
    await bucket.delete(some.map(r => r.key));
    const done = some.filter(r => !r.until).map(r => r.key);
    if (done.length) await env.DB.prepare('DELETE FROM orphans WHERE key IN (SELECT value FROM json_each(?))').bind(JSON.stringify(done)).run();
  }
  let cursor;
  try {
    do {
      const l = await bucket.list({prefix: `u/${user.id}/`, cursor});
      if (l.objects.length) await bucket.delete(l.objects.map(o => o.key));
      cursor = l.truncated ? l.cursor : undefined;
    } while (cursor);
  } catch (err) {
    if (!(err instanceof Refused)) throw err;
    console.error('PROBLEM account delete: over the R2 budget, no last listing of', `u/${user.id}/`);
  }
}
