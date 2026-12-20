// Profiles: each account's own name (set at Join, changed on Your account) and what its devices are called.
import {json, fail, body} from './util.js';

export const NAME_MAX = 40;

/** A name as kept: one line, no control or invisible characters (no right-to-left tricks), spaces closed up, at
 * most NAME_MAX characters. '' when nothing is left. */
export function cleanName(v) {
  if (typeof v !== 'string') return '';
  const s = v.slice(0, 400).normalize('NFC').replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ').replace(/\s+/g, ' ').trim();
  return [...s].slice(0, NAME_MAX).join('').trim();
}

/** The name an account sees for itself: its own, else its email's first part. */
export const ownName = r => (r && r.name) || (r && r.email ? String(r.email).split('@')[0] : '');

/** The name the administrator sees: its own, else its invite's label, else its email, else its id. */
export const adminName = r => r.name || r.label || r.email || r.id;

/** SQL: an account's invite label (the one deploy.sh invite gave it), for `id` (a column or a bound parameter). */
export const LABEL = id => `(SELECT label FROM invites WHERE user_id = ${id} AND label IS NOT NULL AND label <> '' LIMIT 1)`;

export async function nameOf(env, id) {
  const r = await env.DB.prepare('SELECT name, email FROM users WHERE id = ?').bind(id).first();
  return ownName(r);
}

/** POST {name}: this account's own name (the signed-in account's row only). {ok, name}. */
export async function setName(req, env, user) {
  const b = await body(req, 4096), name = cleanName(b?.name);
  if (!name) return fail(400, 'Type a name.');
  await env.DB.prepare('UPDATE users SET name = ? WHERE id = ? AND name IS NOT ?').bind(name, user.id, name).run();
  return json({ok: true, name});
}

/** A browser's sign-in named for the devices list ("iPhone · Safari"), from its User-Agent; null: not told. */
export function deviceName(ua) {
  ua = String(ua || '').slice(0, 512);
  const os = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad' : /Android/.test(ua) ? 'Android' :
    /Macintosh|Mac OS X/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : /CrOS|Linux/.test(ua) ? 'Computer' : '';
  const br = /Edg\//.test(ua) ? 'Edge' : /CriOS|Chrome\//.test(ua) ? 'Chrome' : /FxiOS|Firefox\//.test(ua) ? 'Firefox' :
    /Safari\//.test(ua) ? 'Safari' : '';
  return [os, br].filter(Boolean).join(' · ') || null;
}

/** What a device is called in the list: its own label, else Mac or Browser. */
export const deviceLabel = r => r.label || (r.kind === 'mac' ? 'Mac' : 'Browser');
