// Asking to join (Create account): the front page (/) is a small form, a name, an email and a password (only its
// hash is kept, password.js). The administrator's own address is let in at once. Each request waits for the administrator
// (spend.js isAdmin), who approves or declines it with one tap on his phone or Your account. Approve makes the same
// one-use invite as deploy.sh invite (the invites row, the /join link) for him to send; with mail set up it's emailed
// too; with a password, Approve makes the account itself (no link needed: they sign in), and the Mac that asked is
// connected by itself (its ticket, POST /join/wait). Strangers never get an account on their own: each one costs real storage on Workers Free.
// Per address: 5 tries an hour; the whole cloud: 30 an hour and 50 waiting at most. The answer is the same whether the
// address has an account, has asked already or is new, so the form never tells which addresses are here.
import {now, random, sha256, newId, json, fail, esc, body} from './util.js';
import {who, page, tries, clientIp, EMAIL, mailOn, sendMail, INVITE_DAYS, listed} from './auth.js';
import {isAdmin} from './spend.js';
import {cleanName, NAME_MAX} from './profile.js';
import {hashPw, pwProblem, makeAccount, PW_MAX} from './password.js';

export const PER_IP = 5, PER_HOUR = 30, MAX_OPEN = 50, BODY_MAX = 2048;
const KEEP_DAYS = 30;  // answered requests kept this long, then gone
const ID = /^[0-9a-f]{32}$/;
const NO = () => json({error: 'Only the administrator can do that.'}, 403);

const form = (name = '', email = '', msg = '') => `${msg ? `<p class="warn">${esc(msg)}</p>` : ''}
  <form method="post" action="/join/ask">
  <label>Name<br><input name="name" maxlength="${NAME_MAX}" autocomplete="name" value="${esc(name)}" required></label>
  <label>Email<br><input type="email" name="email" maxlength="254" autocomplete="username" value="${esc(email)}" required></label>
  <label>Password<br><input type="password" name="password" minlength="8" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
  <button>Create account</button></form>
  <p class="small">Have an account? <a href="/signin">Sign in</a></p>`;

/** GET /: the form; signed in already, straight to the songs. */
export async function home(req, env) {
  const user = await who(req, env);
  if (user && user.kind === 'web') return new Response(null, {status: 302, headers: {Location: '/m/', 'Cache-Control': 'no-store'}});
  return page('Join The Crate', form());
}

/** POST /join/ask {name, email, password, wait}: kept for the administrator. wait (the Mac's sign-in screen, JSON):
 * {ok, ticket} for POST /join/wait; the same answer for every address. */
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
  const pwBad = b.password === undefined ? '' : pwProblem(b.password);
  if (pwBad) return say(400, pwBad, b);
  const t = now(), pw = typeof b.password === 'string' ? await hashPw(b.password) : null;
  const ticket = b.wait === true ? random(32) : null, tHash = ticket && await sha256('ticket|' + ticket);
  const done = () => asJson ? json(ticket ? {ok: true, ticket} : {ok: true}) :
    page('Asked', `<p>Thanks, ${esc(name)}. Michael will let you in soon. Then sign in with your email and password.</p><p><a href="/signin">Sign in</a></p>`);
  const u = await env.DB.prepare('SELECT id, pw FROM users WHERE email = ?').bind(email).first();
  // (the administrator's own address, or one in INVITES, with no account yet: made now, no waiting)
  if (pw && !u && (email === String(env.ADMIN_EMAIL || '').toLowerCase() || listed(env, email))) {
    await makeAccount(env, {email, name, pw});
    await env.DB.prepare(`INSERT INTO join_requests (id, name, email, created, status, decided, ticket) VALUES (?, ?, ?, ?, 'approved', ?, ?)`)
      .bind(newId(), name, email, t, t, tHash).run();
    return asJson ? json(ticket ? {ok: true, ticket} : {ok: true}) : page('Account made', '<p>Your account is ready.</p><p><a class="btn" href="/signin">Sign in</a></p>');
  }
  if ((await env.DB.prepare("SELECT count(*) n FROM join_requests WHERE status = 'open'").first()).n >= MAX_OPEN)
    return say(429, 'Too many people are waiting. Try again tomorrow.');
  // (an address that can sign in already, an account or one in INVITES: nothing kept, so a Mac's sign-in screen can
  // ask for everyone and only the new ones wait for the administrator; the same answer either way)
  // (an account made earlier without a password: its request waits like a new one, and Approve sets that password;
  // never for the administrator's own address, whose password is set from his Mac)
  const known = u ? (!!u.pw || !pw || email === String(env.ADMIN_EMAIL || '').toLowerCase()) : listed(env, email);
  if (!known) await env.DB.batch([
    env.DB.prepare("DELETE FROM join_requests WHERE status <> 'open' AND decided < ?").bind(t - KEEP_DAYS * 86400),
    // (asked again while one is open: nothing new kept, the same answer)
    env.DB.prepare('INSERT OR IGNORE INTO join_requests (id, name, email, created, pw, ticket) VALUES (?, ?, ?, ?, ?, ?)')
      .bind(newId(), name, email, t, pw, tHash),
    // (asked again, now with a password or from another Mac: the open one takes the newest)
    ...(pw ? [env.DB.prepare("UPDATE join_requests SET pw = ?, ticket = coalesce(?, ticket), name = ? WHERE email = ? AND status = 'open'")
      .bind(pw, tHash, name, email)] : [])]);
  return done();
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

/** POST /api/admin/request {id, op: approve | decline}. Approve: {ok, name, link, mailed, requests} (a request with a
 * password: {ok, name, link: null, account: true, requests}, the account made); the link is shown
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
    env.DB.prepare(`UPDATE join_requests SET status = 'declined', decided = ?, pw = NULL WHERE id = ? AND status = 'open'
      RETURNING name, email`).bind(t, id),
  ];
  const got = (await env.DB.batch(steps)).at(-1).results[0];
  if (!got) return fail(404, 'That one was answered already.');
  if (op === 'decline') return json({ok: true, requests: await openJoins(env)});
  const r = await env.DB.prepare('SELECT name, email, pw FROM join_requests WHERE id = ?').bind(id).first();
  // (with a password: the account itself, they sign in; the invite made too stays unused, for a request without one)
  const made = await makeAccount(env, r);
  if (r?.pw) await env.DB.prepare('UPDATE join_requests SET pw = NULL WHERE id = ?').bind(id).run();
  if (made) {
    return json({ok: true, name: got.name, link: null, account: true, requests: await openJoins(env)});
  }
  const link = `${new URL(req.url).origin}/join?c=${code}`;
  let mailed = false;
  if (mailOn(env)) {
    mailed = await sendMail(env, got.email, link, 'Join The Crate',
      `Michael said yes. Make your account on The Crate here:\n\n${link}\n\nThe link works once, for ${INVITE_DAYS} days.`)
      .then(() => true, e => { console.error('PROBLEM join mail not sent', e && e.message); return false; });
  }
  return json({ok: true, name: got.name, link, mailed, requests: await openJoins(env)});
}
