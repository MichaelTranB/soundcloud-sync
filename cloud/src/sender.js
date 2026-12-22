// One Mac sends an account's songs at a time (one account signed in on two Macs). A Mac takes the turn only when it
// has songs to send, and keeps it while it sends (renewed every 5 minutes); another Mac takes over once it has been
// quiet for TAKE_OVER (done, asleep, off or signed out). The turn lives beside how far the Mac is (users.mac_progress:
// by, label, until), so no new table. by: the Mac's own tag (from its install id: the same Mac after signing in again),
// never its token; label: the name the Mac gives itself.
import {now, json, fail, body} from './util.js';
import {deviceLabel} from './profile.js';

export const TAKE_OVER = 1800;
const TAG = /^[0-9a-f]{16}$/;

/** The turn in users.mac_progress while it lasts: {by, label}, else null (the Mac's state: it asks nothing to see it). */
export function turnOf(p) {
  return p && typeof p === 'object' && typeof p.by === 'string' && (p.until || 0) >= now()
    ? {by: p.by, label: typeof p.label === 'string' && p.label ? p.label : 'Another Mac'} : null;
}

/** POST /api/mac/sender {mac, label?, release?}: {ok: true} when this Mac sends now, else {ok: false, by: the sending
 * Mac's name}. A Mac from before tags (no mac) is known by its session. */
export async function turn(req, env, user) {
  const b = await body(req, 500);
  if (!b || typeof b !== 'object' || (b.release !== undefined && typeof b.release !== 'boolean')
      || (b.mac !== undefined && !TAG.test(String(b.mac))) || (b.label !== undefined && (typeof b.label !== 'string' || b.label.length > 100)))
    return fail(400, 'bad request');
  const by = b.mac || String(user.hash).slice(0, 16), t = now();
  if (b.release) {  // (this Mac leaves the cloud: another one can send at once)
    await env.DB.prepare(`UPDATE users SET mac_progress = json_remove(mac_progress, '$.by', '$.label', '$.until')
        WHERE id = ? AND json_valid(mac_progress) AND json_extract(mac_progress, '$.by') = ?`).bind(user.id, by).run();
    return json({ok: true});
  }
  const r = await env.DB.prepare(`UPDATE users SET mac_progress = json_set(
        CASE WHEN json_valid(mac_progress) THEN mac_progress ELSE '{}' END, '$.by', ?, '$.label', ?, '$.until', ?)
      WHERE id = ? AND (NOT json_valid(mac_progress) OR json_extract(mac_progress, '$.by') IS NULL
        OR json_extract(mac_progress, '$.by') = ? OR COALESCE(json_extract(mac_progress, '$.until'), 0) < ?)`)
    .bind(by, deviceLabel({label: String(b.label || '').replace(/\.local$/i, ''), kind: 'mac'}), t + TAKE_OVER, user.id, by, t).run();
  if (r.meta.changes === 1) return json({ok: true});
  const u = await env.DB.prepare("SELECT json_extract(mac_progress, '$.label') AS label FROM users WHERE id = ?").bind(user.id).first();
  return json({ok: false, by: u?.label || 'Another Mac'});
}
