// The bell: each account's messages, kept in D1 (inbox) so none is missed, with the count of the unread.
import {json, now} from './util.js';

/** A statement keeping one message for an account (once per `ref`, when given), for a D1 batch. */
export const note = (env, userId, kind, text, ref = null) => env.DB.prepare(`INSERT INTO inbox (user_id, at, kind, text, ref)
    VALUES (?, ?, ?, ?, ?) ON CONFLICT (user_id, kind, ref) DO NOTHING`).bind(userId, now(), kind, String(text).slice(0, 300), ref);

/** The same, for the administrator's own account (the one whose address is ADMIN_EMAIL), if it has one yet. */
export const noteAdmin = (env, email, kind, text, ref = null) => env.DB.prepare(`INSERT INTO inbox (user_id, at, kind, text, ref)
    SELECT id, ?2, ?3, ?4, ?5 FROM users WHERE email = lower(?1) ON CONFLICT (user_id, kind, ref) DO NOTHING`)
  .bind(email, now(), kind, String(text).slice(0, 300), ref);

// A Forgot your password? ask (ref `<their id>:<day>`) is answered once its link was sent (password.js adminReset):
// `:sent:<when>` added to its ref, apart from read. OPEN_FORGOT: the administrator's (?1) unanswered ones from one
// account (?2 `<id>:`, ?3 `<id>;`: its refs, by the index).
export const ANSWERED = ':sent:';
export const OPEN_FORGOT = `user_id = ?1 AND kind = 'forgot' AND ref >= ?2 AND ref < ?3 AND instr(ref, '${ANSWERED}') = 0`;
const answered = m => m.kind === 'forgot' && String(m.ref || '').includes(ANSWERED);

export async function unread(env, userId) {
  return (await env.DB.prepare('SELECT count(*) AS n FROM inbox WHERE user_id = ? AND read = 0').bind(userId).first()).n;
}

/**
 * GET: {unread, messages}: every unread one, then the newest read ones, 50 in all (id, at, kind, text, read, and for a
 * request for more still open, the account it's from: answered anywhere, its Give $5 more goes; for a forgotten
 * password not answered yet, the account its Send new sign-in link is for; answered: sent, its button Sent).
 */
export async function messages(env, user) {
  const {results} = await env.DB.prepare(`SELECT id, at, kind, text, ref, read,
        kind = 'ask' AND EXISTS (SELECT 1 FROM asks a WHERE a.user_id = substr(ref, 1, instr(ref, ':') - 1)
          AND a.closed IS NULL) AS open
      FROM inbox WHERE user_id = ? ORDER BY read, id DESC LIMIT 50`).bind(user.id).all();
  results.sort((a, b) => b.id - a.id);
  return json({unread: await unread(env, user.id), messages: results.map(m => ({id: m.id, at: m.at, kind: m.kind, text: m.text,
    read: !!m.read, ...((m.open || (m.kind === 'forgot' && !answered(m))) && m.ref ? {from: m.ref.split(':')[0]} : {}),
    ...(answered(m) ? {sent: true} : {})}))});
}

/** POST {id} or {all: true}: opened, so read. {unread} back. */
export async function read(req, env, user) {
  const b = await req.json().catch(() => ({}));
  if (b.all === true) await env.DB.prepare('UPDATE inbox SET read = 1 WHERE user_id = ? AND read = 0').bind(user.id).run();
  else if (Number.isInteger(b.id)) await env.DB.prepare('UPDATE inbox SET read = 1 WHERE id = ? AND user_id = ?').bind(b.id, user.id).run();
  else return json({error: 'Which message?'}, 400);
  return json({ok: true, unread: await unread(env, user.id)});
}
