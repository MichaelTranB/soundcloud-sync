// A user's library in the cloud: the phone's routes (the same answers as app.py's /m/api/*) and the Mac's.
// Every query names the signed-in user's id; a song, edit or blob of another user is never read or written.
import {now, random, json, fail, body} from './util.js';
import {tidy, keyed, unkeyed, view, merge, changed, clean} from './cues.js';
import {plan, allows} from './plans.js';
import {signedUrl} from './media.js';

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
const parse = (s, d) => { try { return s == null ? d : JSON.parse(s); } catch { return d; } };
const okPath = f => typeof f === 'string' && f.length > 0 && f.length <= 1024 && !/[\u0000-\u001f]/.test(f);
const SHA = /^[0-9a-f]{64}$/;

async function song(env, user, f) {
  return okPath(f) ? env.DB.prepare('SELECT * FROM songs WHERE user_id = ? AND f = ?').bind(user.id, f).first() : null;
}

const packView = s => view(parse(s.cues, {}), {shift: s.shift, grid: parse(s.grid, null), smart: parse(s.smart, [])});

// ---- the phone ---------------------------------------------------------------------------------------------------

export async function songs(env, user) {
  const {results} = await env.DB.prepare('SELECT f, meta, max(ok, 0) ok FROM songs WHERE user_id = ? ORDER BY f').bind(user.id).all();
  return json({songs: results.map(r => ({...parse(r.meta, {}), f: r.f, ok: r.ok || 0})), liked: user.liked || 'Liked Songs'});
}

export async function pack(env, user, f) {
  const s = await song(env, user, f);
  if (!s) return fail(404, 'not found');
  let wave = null;
  if (s.wave) {
    const o = await env.BUCKET.get(`u/${user.id}/${s.wave}`);
    wave = o ? parse(await o.text(), null) : null;
  }
  return json({f: s.f, cues: packView(s), wave});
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

/** Puts a song's new cues in, only if they are still what was read (else null: read again and redo). */
async function put(env, user, s, want, times) {
  const r = await env.DB.prepare('UPDATE songs SET cues = ?, times = ?, updated = ? WHERE user_id = ? AND f = ? AND cues = ?')
    .bind(JSON.stringify(want), JSON.stringify(times), now(), user.id, s.f, s.cues).run();
  return r.meta.changes === 1;
}

/** phone.sync in the cloud: the phone's waiting edits merged in per pad, newest edit wins, each id merged once. */
export async function sync(req, env, user) {
  const b = await body(req, 2_000_000);
  if (!b || !Array.isArray(b.edits) || b.edits.length > MAX_EDITS) return fail(400, 'bad request');
  const kept = (await env.DB.prepare('SELECT count(*) n FROM edits WHERE user_id = ?').bind(user.id).first()).n;
  if (kept + b.edits.length > MAX_KEPT) return fail(429, 'Too many changes are waiting for your Mac. Open The Crate on your Mac first.');
  if (env.LIMIT && !(await env.LIMIT.limit({key: `sync:${user.id}`})).success) return fail(429, 'Too many at once. Try again in a minute.');
  const out = {done: [], bad: [], conflicts: [], files: new Set(), undo: [], songs: new Set()};
  for (const e of b.edits) {
    if (!e || typeof e !== 'object' || typeof e.id !== 'string' || !e.id || e.id.length > 64) continue;
    const t0 = now(), t = Math.min(Number.isFinite(Number(e.t)) && Number(e.t) > 0 ? Number(e.t) : t0, t0);
    const raw = JSON.stringify({base: slimAll(e.base?.pads, e.base?.mem), ...slimAll(e.pads, e.mem)});
    // (the id is claimed first: a resend while the first is still being merged is answered as done)
    const claim = await env.DB.prepare(`INSERT OR IGNORE INTO edits (user_id, id, f, source, t, edit_t, raw)
        VALUES (?, ?, ?, 'phone', ?, ?, ?) RETURNING seq`).bind(user.id, e.id, String(e.f || '').slice(0, 1024), t0, t, raw).first();
    if (!claim) { out.done.push(e.id); continue; }
    let res;
    try {
      res = await apply(env, user, String(e.f || ''), e.base, {pads: e.pads, mem: e.mem}, t);
    } catch (err) {
      await env.DB.prepare('DELETE FROM edits WHERE seq = ? AND user_id = ?').bind(claim.seq, user.id).run();
      throw err;
    }
    if (!res) {
      await env.DB.prepare('DELETE FROM edits WHERE seq = ? AND user_id = ?').bind(claim.seq, user.id).run();
      out.bad.push(e.id);
      continue;
    }
    for (const c of res.conflicts) out.conflicts.push({...c, f: res.f, id: e.id});
    // (an edit that changed nothing keeps only its id, so a resend is still answered as done)
    await env.DB.prepare('UPDATE edits SET before = ?, after = ?, conflicts = ?, raw = ? WHERE seq = ? AND user_id = ?')
      .bind(res.changed ? JSON.stringify(res.before) : null, res.changed ? JSON.stringify(res.want) : null,
        JSON.stringify(res.conflicts), res.changed || res.conflicts.length ? raw : null, claim.seq, user.id).run();
    if (res.changed) { out.files.add(res.f); out.undo.push(e.id); }
    out.songs.add(res.f);
    out.done.push(e.id);
  }
  return answer(env, user, {...out, files: [...out.files].sort(), songs: [...out.songs].sort()});
}

/** One edit merged into a song's cues: {f, want, before, conflicts, changed}, or null when it doesn't come through. */
async function apply(env, user, f, base, mine, t) {
  for (let i = 0; i < 5; i++) {
    const s = await song(env, user, f);
    if (!s) return null;
    const shift = Number(s.shift) || 0;
    const kb = keyed(base?.pads, base?.mem, shift), km = keyed(mine.pads, mine.mem, shift);
    if (!kb || !km) return null;
    const cur = parse(s.cues, {}), times = parse(s.times, {});
    const {want, conflicts} = merge(kb, km, cur, t, k => times[k] || 0);
    for (const k of Object.keys(want)) if (want[k] == null) delete want[k];
    const diff = changed(cur, want);
    if (!diff.length) return {f, want, before: cur, conflicts, changed: false};
    for (const k of diff) times[k] = t;
    if (await put(env, user, s, want, times)) return {f, want, before: cur, conflicts, changed: true};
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
  let back;
  if (swap) {
    const x = parse(rec.conflicts, []).find(c => c.key === String(b.key || ''));
    if (!x) return no;
    back = {[x.key]: x.lost};
  } else {
    if (!rec.before) return no;
    const before = parse(rec.before, {}), after = parse(rec.after, {});
    back = Object.fromEntries(changed(before, after).map(k => [k, before[k] ?? null]));
  }
  for (let i = 0; i < 5; i++) {
    const s = await song(env, user, rec.f);
    if (!s) return no;
    const cur = parse(s.cues, {}), times = parse(s.times, {}), t = now(), want = {...cur};
    for (const [k, v] of Object.entries(back)) { if (v) want[k] = clean(v); else delete want[k]; }
    for (const k of changed(cur, want)) times[k] = t;
    if (!(await put(env, user, s, want, times))) continue;
    const from = unkeyed(cur), to = unkeyed(want);
    await env.DB.prepare(`INSERT INTO edits (user_id, id, f, source, t, edit_t, raw, before, after, conflicts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')`).bind(user.id, `${swap ? 's' : 'u'}-${random(12)}`, rec.f,
      swap ? 'swap' : 'undo', t, t, JSON.stringify({base: from, ...to}), JSON.stringify(cur), JSON.stringify(want)).run();
    return answer(env, user, {files: [rec.f], songs: [rec.f]});
  }
  throw new Error('busy');
}

// ---- the Mac -----------------------------------------------------------------------------------------------------

export async function macState(env, user) {
  const p = plan(env, user.plan);
  const {results: s} = await env.DB.prepare('SELECT f, hash FROM songs WHERE user_id = ?').bind(user.id).all();
  const {results: b} = await env.DB.prepare('SELECT sha FROM blobs WHERE user_id = ?').bind(user.id).all();
  const last = await env.DB.prepare('SELECT max(seq) n FROM edits WHERE user_id = ?').bind(user.id).first();
  const fx = await env.DB.prepare('SELECT fixes FROM users WHERE id = ?').bind(user.id).first();
  return json({email: user.email, plan: user.plan, planName: p.name, bytes: user.bytes_used, quota: p.bytes, maxSongs: p.songs,
    features: p.features || [], fixes: (fx && fx.fixes) || 0,
    songs: Object.fromEntries(s.map(r => [r.f, r.hash])), blobs: b.map(r => r.sha), last: last.n || 0});
}

/** A file (small AAC, waveform JSON, cover) from the Mac: checked against its sha256, counted against the plan. */
export async function blob(req, env, user) {
  const q = new URL(req.url).searchParams, sha = q.get('sha') || '', kind = q.get('kind') || '';
  if (!SHA.test(sha) || !['aac', 'wave', 'cover'].includes(kind)) return fail(400, 'bad request');
  const max = kind === 'aac' ? 64 << 20 : 4 << 20, n = Number(req.headers.get('Content-Length') || 0);
  if (!n || n > max) return fail(413, 'too large');  // (the Mac tells this from a full space by the words)
  if (await env.DB.prepare('SELECT 1 FROM blobs WHERE user_id = ? AND sha = ?').bind(user.id, sha).first()) return json({ok: true, had: true});
  const quota = plan(env, user.plan).bytes;
  if (!allows(env, user.plan, 'cloud') || !quota) return fail(402, 'The cloud comes with Pro. Upgrade on your account page.');
  const room = await env.DB.prepare('UPDATE users SET bytes_used = bytes_used + ? WHERE id = ? AND bytes_used + ? <= ?')
    .bind(n, user.id, n, quota).run();
  if (room.meta.changes !== 1) return fail(413, 'Your cloud space is full.');
  const refund = () => env.DB.prepare('UPDATE users SET bytes_used = max(0, bytes_used - ?) WHERE id = ?').bind(n, user.id).run();
  try {
    const data = await req.arrayBuffer();
    const got = [...new Uint8Array(await crypto.subtle.digest('SHA-256', data))].map(x => x.toString(16).padStart(2, '0')).join('');
    if (data.byteLength !== n || got !== sha) { await refund(); return fail(400, 'That file didn\'t arrive whole.'); }
    const ins = await env.DB.prepare('INSERT OR IGNORE INTO blobs (user_id, sha, kind, size, created) VALUES (?, ?, ?, ?, ?)')
      .bind(user.id, sha, kind, n, now()).run();
    if (ins.meta.changes !== 1) { await refund(); return json({ok: true, had: true}); }
    await env.BUCKET.put(`u/${user.id}/${sha}`, data, {httpMetadata: {contentType:
      kind === 'aac' ? 'audio/mp4' : kind === 'cover' ? 'image/jpeg' : 'application/json'}});
    return json({ok: true});
  } catch (err) {
    await env.DB.prepare('DELETE FROM blobs WHERE user_id = ? AND sha = ?').bind(user.id, sha).run();
    await refund();
    throw err;
  }
}

/**
 * The Mac's songs, changed or new: each as the Mac has it now, after the phone edits up to `ack` (seq) went in there.
 * Phone edits after `ack` stay on top until the Mac takes them.
 */
export async function putSongs(req, env, user) {
  const b = await body(req, 8_000_000);
  if (!b || !Array.isArray(b.songs) || b.songs.length > MAX_SONGS) return fail(400, 'bad request');
  const ack = Number.isInteger(b.ack) && b.ack >= 0 ? b.ack : 0, t = now(), p = plan(env, user.plan);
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
        if (!SHA.test(x[kind]) || !(await env.DB.prepare('SELECT 1 FROM blobs WHERE user_id = ? AND sha = ? AND kind = ?')
          .bind(user.id, x[kind], kind).first())) throw new TypeError(`${kind} not uploaded`);
      }
      const old = await song(env, user, x.f);
      if (!old && count + added >= p.songs) throw new RangeError('song limit');
      // the phone's edits the Mac hasn't taken yet go back on top of what it sent
      const {results: later} = await env.DB.prepare('SELECT after, before FROM edits WHERE user_id = ? AND f = ? AND seq > ? AND after IS NOT NULL ORDER BY seq')
        .bind(user.id, x.f, ack).all();
      const cues = {...mac}, times = parse(old?.times, {}), was = parse(old?.mac, {});
      // (each slot dated by when the Mac really changed it, as phone.mac_times: an upload can come much later)
      const mt = x.times && typeof x.times === 'object' ? x.times : {};
      for (const k of changed(was, mac)) times[k] = Number.isFinite(mt[k]) && mt[k] > 0 && mt[k] <= t ? Math.floor(mt[k]) : t;
      for (const r of later) {
        const before = parse(r.before, {}), after = parse(r.after, {});
        for (const k of changed(before, after)) { if (after[k]) cues[k] = after[k]; else delete cues[k]; }
      }
      const shift = Number.isFinite(Number(x.shift)) ? Number(x.shift) : 0;
      await env.DB.prepare(`INSERT INTO songs (user_id, f, hash, meta, mac, cues, times, shift, grid, smart, aac, wave, cover, ok, updated)
          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          ON CONFLICT (user_id, f) DO UPDATE SET hash = excluded.hash, meta = excluded.meta, mac = excluded.mac,
            cues = excluded.cues, times = excluded.times, shift = excluded.shift, grid = excluded.grid, smart = excluded.smart,
            aac = excluded.aac, wave = excluded.wave, cover = excluded.cover, updated = excluded.updated,
            ok = CASE WHEN excluded.ok > abs(songs.ok) THEN excluded.ok ELSE songs.ok END`)
        .bind(user.id, x.f, x.hash, meta, JSON.stringify(mac), JSON.stringify(cues), JSON.stringify(times), shift, grid, smart,
          x.aac || null, x.wave || null, x.cover || null, Number(x.ok) > 0 && Number(x.ok) <= t ? Math.floor(Number(x.ok)) : 0, t).run();  // (a review: the newer one wins)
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

/** The phone's edits after `since` (as the phone sent them: the Mac runs phone.sync on them) and every review. */
export async function macEdits(req, env, user) {
  const since = Math.max(0, Number.parseInt(new URL(req.url).searchParams.get('since') || '0', 10) || 0);
  const {results} = await env.DB.prepare(`SELECT seq, id, f, source, edit_t, raw FROM edits
      WHERE user_id = ? AND seq > ? AND raw IS NOT NULL ORDER BY seq LIMIT 500`).bind(user.id, since).all();
  const {results: ok} = await env.DB.prepare('SELECT f, ok FROM songs WHERE user_id = ? AND ok != 0').bind(user.id).all();
  return json({edits: results.map(r => ({seq: r.seq, id: r.id, f: r.f, source: r.source, t: r.edit_t, ...parse(r.raw, {})})),
    reviews: Object.fromEntries(ok.map(r => [r.f, r.ok]))});
}

/** Files no song points at any more (older than 10 minutes: an upload just made waits for its song) leave R2. */
export async function gc(env, user) {
  const {results} = await env.DB.prepare(`SELECT sha, size FROM blobs b WHERE user_id = ? AND created < ? AND NOT EXISTS
      (SELECT 1 FROM songs s WHERE s.user_id = b.user_id AND (s.aac = b.sha OR s.wave = b.sha OR s.cover = b.sha))`)
    .bind(user.id, now() - 600).all();
  for (const r of results) {
    const del = await env.DB.prepare('DELETE FROM blobs WHERE user_id = ? AND sha = ?').bind(user.id, r.sha).run();
    if (del.meta.changes !== 1) continue;
    await env.BUCKET.delete(`u/${user.id}/${r.sha}`);
    await env.DB.prepare('UPDATE users SET bytes_used = max(0, bytes_used - ?) WHERE id = ?').bind(r.size, user.id).run();
  }
  return json({ok: true, removed: results.length});
}

/** Everything of this user's gone: songs, edits, files, sessions, the account. */
/** POST /api/mac/fix: the Mac starts a bought whole-library smart-cue run, using one up (never below none). */
export async function useFix(env, user) {
  const r = await env.DB.prepare('UPDATE users SET fixes = fixes - 1 WHERE id = ? AND fixes > 0').bind(user.id).run();
  return r.meta.changes === 1 ? json({ok: true}) : fail(402, 'No whole-library run left. Buy one on your account page.');
}

export async function deleteAccount(env, user) {
  let cursor;
  do {
    const l = await env.BUCKET.list({prefix: `u/${user.id}/`, cursor});
    if (l.objects.length) await env.BUCKET.delete(l.objects.map(o => o.key));
    cursor = l.truncated ? l.cursor : undefined;
  } while (cursor);
  await env.DB.batch(['edits', 'songs', 'blobs', 'sessions', 'identities'].map(tb =>
    env.DB.prepare(`DELETE FROM ${tb} WHERE user_id = ?`).bind(user.id)).concat(
    env.DB.prepare('DELETE FROM users WHERE id = ?').bind(user.id)));
}
