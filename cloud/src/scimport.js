// "Add a SoundCloud playlist" from the phone: the link waits here for the account's Mac (cloud.py), which brings the
// playlist onto the USB as its own playlist (scimport.py) and says how each one is coming along. Only ever the
// account's own asks and status.
import {json, fail, now, body} from './util.js';

const OPEN_MAX = 20;  // asks waiting for the Mac at once
const KEEP = 30 * 86400;  // a taken ask is kept this long, then deleted
const LINK = /^https:\/\/(on\.|m\.|www\.)?soundcloud\.com\/[^\s]{1,300}$/;
const parse = (s, d) => { try { return s == null ? d : JSON.parse(s); } catch { return d; } };

async function view(env, user) {
  const [{results}, u] = await Promise.all([
    env.DB.prepare(`SELECT id, url, at, taken, error FROM sc_asks WHERE user_id = ? AND (taken = 0 OR error IS NOT NULL)
        ORDER BY id DESC LIMIT 50`).bind(user.id).all(),
    env.DB.prepare('SELECT sc_status FROM users WHERE id = ?').bind(user.id).first()]);
  const imports = parse(u?.sc_status, []);
  return {asks: results.map(a => ({id: a.id, url: a.url, at: a.at, waiting: !a.taken, ...(a.error ? {error: a.error} : {})})),
    imports: Array.isArray(imports) ? imports : []};
}

/** The phone: GET {asks, imports}. */
export async function get(env, user) {
  return json(await view(env, user));
}

/** The phone: POST {url}: a SoundCloud playlist link, kept for the Mac. A link already waiting isn't kept twice. */
export async function add(req, env, user) {
  const b = await body(req, 4096), url = String(b?.url || '').trim();
  if (!LINK.test(url)) return fail(400, 'Paste a SoundCloud playlist link.');
  const open = await env.DB.prepare('SELECT count(*) AS n, sum(url = ?) AS same FROM sc_asks WHERE user_id = ? AND taken = 0')
    .bind(url, user.id).first();
  if (!open.same) {
    if (open.n >= OPEN_MAX) return fail(429, 'Your Mac has 20 playlists to add already. Open The Crate on your Mac.');
    await env.DB.prepare('INSERT INTO sc_asks (user_id, url, at) VALUES (?, ?, ?)').bind(user.id, url, now()).run();
  }
  return json({ok: true, ...(await view(env, user))});
}

/** The phone: POST {id}: the gray x on an ask (one the Mac couldn't add, or one still waiting): it's deleted. */
export async function clear(req, env, user) {
  const b = await body(req, 1024);
  if (!b || !Number.isInteger(b.id)) return fail(400, 'bad request');
  const r = await env.DB.prepare('DELETE FROM sc_asks WHERE id = ? AND user_id = ?').bind(b.id, user.id).run();
  if (!r.meta?.changes) return fail(404, 'not found');
  return json({ok: true, ...(await view(env, user))});
}

/** The Mac: GET {asks: [{id, url}]}, the links not taken yet, oldest first. */
export async function macAsks(env, user) {
  const {results} = await env.DB.prepare('SELECT id, url FROM sc_asks WHERE user_id = ? AND taken = 0 ORDER BY id LIMIT 50')
    .bind(user.id).all();
  return json({asks: results});
}

const str = (v, n) => typeof v === 'string' ? v.slice(0, n) : '';
const int = v => Number.isInteger(v) && v >= 0 && v <= 1e5 ? v : 0;

/**
 * The Mac: POST {took: [{id, error?}], imports: [{id, url, title, n, N, coming, unsure, missing, state, error}]}: the asks it took
 * (with its reason, when it couldn't add one) and how every playlist is coming along (50 at most).
 */
export async function macReport(req, env, user) {
  const b = await body(req, 64 * 1024);
  if (!b || typeof b !== 'object' || (b.took !== undefined && !Array.isArray(b.took)) ||
      (b.imports !== undefined && !Array.isArray(b.imports))) return fail(400, 'bad request');
  const t = now(), took = (b.took || []).filter(x => x && Number.isInteger(x.id)).slice(0, 50);
  const st = [env.DB.prepare('DELETE FROM sc_asks WHERE user_id = ? AND taken > 0 AND taken < ?').bind(user.id, t - KEEP)];
  for (const x of took) st.push(env.DB.prepare('UPDATE sc_asks SET taken = ?, error = ? WHERE id = ? AND user_id = ?')
    .bind(t, str(x.error, 200) || null, x.id, user.id));
  if (b.imports) {
    const imports = b.imports.filter(x => x && typeof x === 'object').slice(0, 50).map(x => ({id: str(x.id, 80), url: str(x.url, 400),
      title: str(x.title, 200), n: int(x.n), N: int(x.N), coming: int(x.coming), unsure: int(x.unsure),
      missing: int(x.missing), state: str(x.state, 20), error: str(x.error, 200)}));
    st.push(env.DB.prepare('UPDATE users SET sc_status = ? WHERE id = ?').bind(JSON.stringify(imports), user.id));
  }
  await env.DB.batch(st);
  return json({ok: true});
}
