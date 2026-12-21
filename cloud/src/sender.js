// One Mac sends an account's songs at a time (one account signed in on two Macs). The Mac that sends keeps its turn
// while it checks in (each run renews it, every 10 minutes); another Mac takes over only once it has been quiet for
// TAKE_OVER (asleep, off or signed out). The turn lives beside how far the Mac is (users.mac_progress: by, label,
// until), so no new table. by: the start of the session's hash, never its token.
import {now, json, fail, body} from './util.js';
import {deviceLabel} from './profile.js';

export const TAKE_OVER = 1800;

/** POST /api/mac/sender {release?}: {ok: true} when this Mac sends now, else {ok: false, by: the sending Mac's name}. */
export async function turn(req, env, user) {
  const b = await body(req, 200);
  if (!b || typeof b !== 'object' || (b.release !== undefined && typeof b.release !== 'boolean')) return fail(400, 'bad request');
  const by = String(user.hash).slice(0, 16), t = now();
  if (b.release) {  // (this Mac leaves the cloud: another one can send at once)
    await env.DB.prepare(`UPDATE users SET mac_progress = json_remove(mac_progress, '$.by', '$.label', '$.until')
        WHERE id = ? AND json_valid(mac_progress) AND json_extract(mac_progress, '$.by') = ?`).bind(user.id, by).run();
    return json({ok: true});
  }
  const s = await env.DB.prepare('SELECT label FROM sessions WHERE hash = ?').bind(user.hash).first();
  const r = await env.DB.prepare(`UPDATE users SET mac_progress = json_set(
        CASE WHEN json_valid(mac_progress) THEN mac_progress ELSE '{}' END, '$.by', ?, '$.label', ?, '$.until', ?)
      WHERE id = ? AND (NOT json_valid(mac_progress) OR json_extract(mac_progress, '$.by') IS NULL
        OR json_extract(mac_progress, '$.by') = ? OR COALESCE(json_extract(mac_progress, '$.until'), 0) < ?)`)
    .bind(by, deviceLabel({label: String(s?.label || '').replace(/\.local$/i, ''), kind: 'mac'}), t + TAKE_OVER, user.id, by, t).run();
  if (r.meta.changes === 1) return json({ok: true});
  const u = await env.DB.prepare("SELECT json_extract(mac_progress, '$.label') AS label FROM users WHERE id = ?").bind(user.id).first();
  return json({ok: false, by: u?.label || 'Another Mac'});
}
