// Asking to join: the front page (/) is a small form, a name and an email. Each request waits for the administrator
// (spend.js isAdmin), who approves or declines it with one tap on his phone or Your account. Approve makes the same
// one-use invite as deploy.sh invite (the invites row, the /join link) for him to send; with mail set up it's emailed
// too. Strangers never get an account on their own: each one costs real storage on Workers Free.
// Per address: 5 tries an hour; the whole cloud: 30 an hour and 50 waiting at most. The answer is the same whether the
// address has an account, has asked already or is new, so the form never tells which addresses are here.
import {now, random, sha256, newId, json, fail, esc, body} from './util.js';
import {who, page, tries, clientIp, EMAIL, mailOn, sendMail, INVITE_DAYS, listed} from './auth.js';
import {isAdmin} from './spend.js';
import {cleanName, NAME_MAX} from './profile.js';

export const PER_IP = 5, PER_HOUR = 30, MAX_OPEN = 50, BODY_MAX = 2048;
const KEEP_DAYS = 30;  // answered requests kept this long, then gone
const ID = /^[0-9a-f]{32}$/;
const NO = () => json({error: 'Only the administrator can do that.'}, 403);

const form = (name = '', email = '', msg = '') => `${msg ? `<p class="warn">${esc(msg)}</p>` : ''}
  <form method="post" action="/join/ask">
  <label>Name<br><input name="name" maxlength="${NAME_MAX}" autocomplete="name" value="${esc(name)}" required></label>
  <label>Email<br><input type="email" name="email" maxlength="254" autocomplete="email" value="${esc(email)}" required></label>
  <button>Ask to join</button></form>
  <p class="or">or</p><a class="btn" href="/signin">Sign in</a>`;

/** GET /: the form; signed in already, straight to the songs. */
export async function home(req, env) {
  const user = await who(req, env);
  if (user && user.kind === 'web') return new Response(null, {status: 302, headers: {Location: '/m/', 'Cache-Control': 'no-store'}});
  return page('Join The Crate', form());
}

/** POST /join/ask {name, email}: kept for the administrator. */
export async function ask(req, env) {
  const asJson = (req.headers.get('Content-Type') || '').includes('json');
  const say = (status, msg, b) => asJson ? fail(status, msg) :
    page('Join The Crate', form(typeof b?.name === 'string' ? b.name.slice(0, NAME_MAX) : '',
      typeof b?.email === 'string' ? b.email.slice(0, 254) : '', msg), status);
  const ip = await clientIp(req);
  if (await tries(env, `join:${ip}`) >= PER_IP || await tries(env, 'join:all') >= PER_HOUR)
    return say(429, 'Too many tries. Try again in an hour.');
  await tries(env, `join:${ip}`, true);
  await tries(env, 'join:all', true);
  const b = await body(req, BODY_MAX);
  if (!b || typeof b !== 'object') return say(413, 'That\'s too long.');
  const name = cleanName(b.name), email = String(b.email || '').trim().toLowerCase();
  if (!name) return say(400, 'Type your name.', b);
  if (email.length > 254 || !EMAIL.test(email)) return say(400, 'That email address doesn\'t look right.', b);
  const t = now();
  if ((await env.DB.prepare("SELECT count(*) n FROM join_requests WHERE status = 'open'").first()).n >= MAX_OPEN)
    return say(429, 'Too many people are waiting. Try again tomorrow.');
  // (an address that can sign in already, an account or one in INVITES: nothing kept, so a Mac's sign-in screen can
  // ask for everyone and only the new ones wait for the administrator; the same answer either way)
  const known = listed(env, email) || await env.DB.prepare('SELECT 1 FROM users WHERE email = ?').bind(email).first();
  if (!known) await env.DB.batch([
    env.DB.prepare("DELETE FROM join_requests WHERE status <> 'open' AND decided < ?").bind(t - KEEP_DAYS * 86400),
    // (asked again while one is open: nothing new kept, the same answer)
    env.DB.prepare('INSERT OR IGNORE INTO join_requests (id, name, email, created) VALUES (?, ?, ?, ?)').bind(newId(), name, email, t)]);
  return asJson ? json({ok: true}) :
    page('Asked', `<p>Thanks, ${esc(name)}. Michael will send you a link to join once he says yes.</p><p><a href="/signin">Sign in</a></p>`);
}

/** The requests waiting, newest first: [{id, name, email, created}]. */
export async function openJoins(env) {
  const {results} = await env.DB.prepare(`SELECT id, name, email, created FROM join_requests WHERE status = 'open'
      ORDER BY created DESC LIMIT ${MAX_OPEN}`).all();
  return results;
}

/** GET /api/admin/requests. */
export async function requests(env, user) {
  return isAdmin(env, user) ? json({requests: await openJoins(env)}) : NO();
}

/** POST /api/admin/request {id, op: approve | decline}. Approve: {ok, name, link, mailed, requests}; the link is shown
 * this once (only its hash is kept, as with deploy.sh invite). Each answer goes in admin_log. */
export async function answer(req, env, user) {
  if (!isAdmin(env, user)) return NO();
  const b = (await body(req, 4096)) || {}, id = String(b.id || ''), op = b.op;
  if (!ID.test(id) || (op !== 'approve' && op !== 'decline')) return fail(400, 'bad request');
  const t = now(), code = random(32), hash = await sha256(code);
  const OPEN = 'FROM join_requests WHERE id = ? AND status = \'open\'';
  const log = env.DB.prepare(`INSERT INTO admin_log (at, admin, action, target, detail)
      SELECT ?, ?, ?, id, json_object('name', name, 'email', email) ${OPEN}`).bind(t, user.id, op, id);
  // (one batch, one transaction: the invite, the log and the answer together, or none; answered twice at once, the
  // second finds it answered)
  const steps = op === 'approve' ? [
    env.DB.prepare(`INSERT INTO invites (hash, label, created, expires) SELECT ?, name, ?, ? ${OPEN}`)
      .bind(hash, t, t + INVITE_DAYS * 86400, id),
    log,
    env.DB.prepare(`UPDATE join_requests SET status = 'approved', decided = ?, invite = ? WHERE id = ? AND status = 'open'
      RETURNING name, email`).bind(t, hash, id),
  ] : [
    log,
    env.DB.prepare(`UPDATE join_requests SET status = 'declined', decided = ? WHERE id = ? AND status = 'open'
      RETURNING name, email`).bind(t, id),
  ];
  const got = (await env.DB.batch(steps)).at(-1).results[0];
  if (!got) return fail(404, 'That one was answered already.');
  if (op === 'decline') return json({ok: true, requests: await openJoins(env)});
  const link = `${new URL(req.url).origin}/join?c=${code}`;
  let mailed = false;
  if (mailOn(env)) {
    mailed = await sendMail(env, got.email, link, 'Join The Crate',
      `Michael said yes. Make your account on The Crate here:\n\n${link}\n\nThe link works once, for ${INVITE_DAYS} days.`)
      .then(() => true, e => { console.error('PROBLEM join mail not sent', e && e.message); return false; });
  }
  return json({ok: true, name: got.name, link, mailed, requests: await openJoins(env)});
}
