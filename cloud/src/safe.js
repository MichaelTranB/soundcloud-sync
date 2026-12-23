// Sync history away from home: the account's Mac (cloud.py's _safe) tells its Sync history here, and an Undo, Redo or
// Undo the rest pressed on the phone waits here, one at a time, until that Mac takes it on its next run (in GET
// /api/mac/state: safe) and says so. Only ever the account's own; the phone signed in with its cookie, the Mac with
// its token (index.js).
import {json, fail, now, body} from './util.js';

export const LATE = 1800;  // the Mac not heard from for this long (it tells at least every 20 minutes): "That needs your Mac"
const STALE = 86400;  // an ask no Mac took in a day is let go, so the phone can ask again
export const NEEDS_MAC = 'That needs your Mac: open The Crate on it.';
const parse = (s, d) => { try { return s == null ? d : JSON.parse(s); } catch { return d; } };
const str = (v, n) => typeof v === 'string' ? v.slice(0, n) : '';
const num = v => typeof v === 'number' && Number.isFinite(v) && v >= 0 && v < 1e13 ? v : 0;
const strs = (v, n, k) => Array.isArray(v) ? v.filter(x => typeof x === 'string').slice(0, n).map(x => x.slice(0, k)) : [];
const obj = v => v && typeof v === 'object' && !Array.isArray(v);

/** The Mac's word, kept to what the phone shows of it (safesync.status: each sync, the one stopped partway, the syncs
 * after it, the Undo running or just done). */
function clean(s) {
  const u = obj(s.undo) ? s.undo : null;
  return {
    rows: (Array.isArray(s.rows) ? s.rows : []).filter(r => obj(r) && typeof r.id === 'string' && r.id).slice(0, 50)
      .map(r => ({id: str(r.id, 80), at: num(r.at), libs: strs(r.libs, 8, 40), sticks: strs(r.sticks, 8, 80), size: num(r.size),
        undone: !!r.undone, redo: !!r.redo, rest: !!r.rest})),
    rest: str(s.rest, 80) || null,
    later: (Array.isArray(s.later) ? s.later : []).filter(obj).slice(0, 50).map(x => ({id: str(x.id, 80), at: num(x.at), n: num(x.n)})),
    ...(u ? {undo: {at: num(u.at), running: !!u.running, said: str(u.said, 300), redo: !!u.redo, kept: num(u.kept),
      left: strs(u.left, 20, 200)}} : {}),
  };
}

async function view(env, user) {
  const u = await env.DB.prepare('SELECT safe_status, safe_ask, safe_at FROM users WHERE id = ?').bind(user.id).first();
  const s = parse(u?.safe_status, null), a = parse(u?.safe_ask, null);
  return {rows: [], rest: null, later: [], ...(obj(s) ? s : {}), relay: true,
    ago: u?.safe_at ? Math.max(0, now() - u.safe_at) : null,  // (seconds since the Mac told it; null: never)
    wait: obj(a) ? {n: a.n, op: a.op, ...(a.id ? {id: a.id} : {}), redo: !!a.redo, at: a.at} : null};
}

/** The phone: GET the Mac's Sync history, with the ask waiting for it (wait) and when the Mac last told it (ago). */
export async function get(env, user) {
  return json(await view(env, user));
}

/**
 * The phone: POST {op: "undo", id, redo} or {op: "rest"}: kept for the Mac, one at a time (a second, while one waits,
 * is refused and never replaces it), and only while the Mac is about (else "That needs your Mac").
 */
export async function ask(req, env, user) {
  const b = await body(req, 2048), op = b?.op;
  if (op !== 'undo' && op !== 'rest') return fail(400, 'bad request');
  if (op === 'undo' && (typeof b.id !== 'string' || !b.id || b.id.length > 80)) return fail(400, 'bad request');
  const u = await env.DB.prepare('SELECT safe_status, safe_at FROM users WHERE id = ?').bind(user.id).first();
  const t = now(), s = parse(u?.safe_status, null);
  if (!u?.safe_at || t - u.safe_at > LATE || !obj(s)) return fail(409, NEEDS_MAC);
  if (s.undo?.running) return fail(409, 'An Undo is already running');
  if (op === 'rest' ? !s.rest : !(s.rows || []).some(r => r.id === b.id)) return fail(409, op === 'rest' ? 'Nothing left to undo' : 'That sync can\'t be undone any more');
  const a = {n: Date.now(), op, ...(op === 'undo' ? {id: b.id, redo: b.redo === true} : {}), at: t, ...(s.mac ? {mac: s.mac} : {})};
  const r = await env.DB.prepare(`UPDATE users SET safe_ask = ?1 WHERE id = ?2 AND (safe_ask IS NULL OR NOT json_valid(safe_ask)
      OR coalesce(json_extract(safe_ask, '$.at'), 0) < ?3)`).bind(JSON.stringify(a), user.id, t - STALE).run();
  if (!r.meta?.changes) return fail(409, 'Your Mac has one waiting already.');
  return json(await view(env, user));
}

/** The Mac (GET /api/mac/state): the ask waiting for it, or null. */
export const askOf = u => { const a = parse(u?.safe_ask, null); return obj(a) && Number.isInteger(a.n) ? a : null; };

/**
 * The Mac: POST {state: safesync.status's rows, rest, later, undo; mac: which Mac; took: {n, error?}}: its Sync history
 * for the phone, and its answer to the ask it took (that ask then goes: taken, never handed over twice).
 */
export async function macReport(req, env, user) {
  const b = await body(req, 64 * 1024);
  if (!obj(b) || !obj(b.state) || (b.took !== undefined && !(obj(b.took) && Number.isInteger(b.took.n)))) return fail(400, 'bad request');
  const s = {...clean(b.state), mac: str(b.mac, 40), ...(b.took ? {took: {n: b.took.n, ...(b.took.error ? {error: str(b.took.error, 200)} : {})}} : {})};
  const st = [env.DB.prepare('UPDATE users SET safe_status = ?, safe_at = ? WHERE id = ?').bind(JSON.stringify(s), now(), user.id)];
  if (b.took) st.push(env.DB.prepare(`UPDATE users SET safe_ask = NULL WHERE id = ? AND json_valid(safe_ask)
      AND json_extract(safe_ask, '$.n') = ?`).bind(user.id, b.took.n));
  await env.DB.batch(st);
  return json({ok: true});
}
