// Sync history away from home: the account's Mac (cloud.py's _safe) tells its Sync history here, and an Undo, Redo or
// Undo the rest pressed on the phone waits here, one at a time, until that Mac takes it on its next run (in GET
// /api/mac/state: safe), takes it just before it runs it (claim: Cancel works till then) and says so. Only ever the
// account's own; the phone signed in with its cookie, the Mac with its token (index.js).
import {json, fail, now, body} from './util.js';

export const LATE = 1800;  // the Mac not heard from for this long (it tells at least every 20 minutes): "That needs your Mac";
// an ask no Mac took in this long is too late (the Mac asleep for days must not undo on waking): let go, pressed again
export const NEEDS_MAC = 'That needs your Mac: open The Crate on it.';
export const TOO_LATE = 'Too late: press it again';
const STOPPED = 'That stopped: press it again';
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

// (an ask is let go LATE after it was pressed, or, once its Mac took it, LATE after that, with no word from the Mac)
const dead = (a, t) => (a.taken || a.at || 0) < t - LATE;
const DEAD = `coalesce(json_extract(safe_ask, '$.taken'), json_extract(safe_ask, '$.at'), 0) < ?`;
const waitOf = a => ({n: a.n, op: a.op, ...(a.id ? {id: a.id} : {}), redo: !!a.redo, at: a.at, taken: !!a.taken});

async function view(env, user) {
  const u = await env.DB.prepare('SELECT safe_status, safe_ask, safe_at FROM users WHERE id = ?').bind(user.id).first();
  const s = parse(u?.safe_status, null), a = parse(u?.safe_ask, null), t = now(), live = obj(a) && !dead(a, t);
  return {rows: [], rest: null, later: [], ...(obj(s) ? s : {}), relay: true,
    ago: u?.safe_at ? Math.max(0, t - u.safe_at) : null,  // (seconds since the Mac told it; null: never)
    ...(obj(a) && !live ? {took: {n: a.n, error: a.taken ? STOPPED : TOO_LATE}} : {}),  // (the phone that pressed it: why)
    wait: live ? waitOf(a) : null};
}

/** The phone: GET the Mac's Sync history, with the ask waiting for it (wait) and when the Mac last told it (ago). */
export async function get(env, user) {
  return json(await view(env, user));
}

/**
 * The phone: POST {op: "undo", id, redo} or {op: "rest", id}: kept for the Mac, one at a time (a second, while one
 * waits, is refused and never replaces it), and only while the Mac is about (else "That needs your Mac"). Undo the
 * rest names the sync it was pressed on, so the Mac runs it only for that one. {op: "cancel", n}: the one waiting goes,
 * unless the Mac took it already.
 */
export async function ask(req, env, user) {
  const b = await body(req, 2048), op = b?.op;
  if (op === 'cancel') return cancel(env, user, b.n, async () => json(await view(env, user)));
  if (op !== 'undo' && op !== 'rest') return fail(400, 'bad request');
  if (typeof b.id !== 'string' || !b.id || b.id.length > 80) return fail(400, 'bad request');
  const u = await env.DB.prepare('SELECT safe_status, safe_at FROM users WHERE id = ?').bind(user.id).first();
  const t = now(), s = parse(u?.safe_status, null);
  if (!u?.safe_at || t - u.safe_at > LATE || !obj(s)) return fail(409, NEEDS_MAC);
  if (s.undo?.running) return fail(409, 'An Undo is already running');
  if (op === 'rest' ? s.rest !== b.id : !(s.rows || []).some(r => r.id === b.id)) return fail(409, op === 'rest' ? 'Nothing left to undo' : 'That sync can\'t be undone any more');
  const a = {n: Date.now(), op, id: b.id, ...(op === 'undo' ? {redo: b.redo === true} : {}), at: t, ...(s.mac ? {mac: s.mac} : {})};
  const r = await env.DB.prepare(`UPDATE users SET safe_ask = ?1 WHERE id = ?2 AND (safe_ask IS NULL OR NOT json_valid(safe_ask)
      OR ${DEAD.replace('?', '?3')})`).bind(JSON.stringify(a), user.id, t - LATE).run();
  if (!r.meta?.changes) return fail(409, 'Your Mac has one waiting already.');
  return json(await view(env, user));
}

/** Cancel (the phone's, or the Mac page's): the ask n goes while no Mac has taken it; gone already is fine. */
async function cancel(env, user, n, ok) {
  if (!Number.isInteger(n)) return fail(400, 'bad request');
  const r = await env.DB.prepare(`UPDATE users SET safe_ask = NULL WHERE id = ? AND json_valid(safe_ask)
      AND json_extract(safe_ask, '$.n') = ? AND json_extract(safe_ask, '$.taken') IS NULL`).bind(user.id, n).run();
  if (!r.meta?.changes) {
    const a = askOf(await env.DB.prepare('SELECT safe_ask FROM users WHERE id = ?').bind(user.id).first());
    if (a && a.n === n && a.taken && !dead(a, now())) return fail(409, 'Your Mac has started it already.');
  }
  return ok();
}

/** The Mac (GET /api/mac/state): the ask waiting for it, or null; age: seconds since it was pressed (the cloud's clock),
 * so the Mac turns down one older than LATE (TOO_LATE) and never runs it. */
export const askOf = u => {
  const a = parse(u?.safe_ask, null);
  return obj(a) && Number.isInteger(a.n) ? {...a, age: Math.max(0, now() - (a.at || 0))} : null;
};

/** The Mac page: GET the ask waiting for this account's Mac (shown with Cancel), or null. */
export async function macWait(env, user) {
  const a = askOf(await env.DB.prepare('SELECT safe_ask FROM users WHERE id = ?').bind(user.id).first());
  return json({wait: a && !dead(a, now()) ? {...waitOf(a), ...(a.mac ? {mac: a.mac} : {}), age: a.age} : null});
}

/** The Mac page's Cancel: POST {n}. */
export async function macCancel(req, env, user) {
  const b = await body(req, 1024);
  return cancel(env, user, b?.n, () => json({ok: true}));
}

/** The Mac, just before it runs the ask n: POST {n, mac}: taken (a Cancel from now on is refused), unless it was
 * cancelled or let go meanwhile, or another Mac took it: ok false, and it isn't run. */
export async function macClaim(req, env, user) {
  const b = await body(req, 1024), t = now();
  if (!Number.isInteger(b?.n)) return fail(400, 'bad request');
  const mac = str(b.mac, 40);
  const r = await env.DB.prepare(`UPDATE users SET safe_ask = json_set(safe_ask, '$.taken', ?1, '$.by', ?2) WHERE id = ?3
      AND json_valid(safe_ask) AND json_extract(safe_ask, '$.n') = ?4 AND coalesce(json_extract(safe_ask, '$.at'), 0) >= ?5
      AND (json_extract(safe_ask, '$.taken') IS NULL OR json_extract(safe_ask, '$.by') = ?2)`)
    .bind(t, mac, user.id, b.n, t - LATE).run();
  return json({ok: !!r.meta?.changes});
}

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
