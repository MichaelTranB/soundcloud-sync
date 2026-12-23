// Asking to join (Create account): the front page (/) is a small form, a name, an email and a password (only its
// hash is kept, password.js). Each request, the administrator's own address too, waits for the administrator
// (spend.js isAdmin), who approves or declines it with one tap on his phone or Your account. Approve lets them in, no
// link to send: with a password, the account is made with it and the Mac that asked is connected by itself (its ticket,
// POST /join/wait); a request from before the form asked for one leaves the address approved, and its first sign-in on
// the usual page sets the password (password.js claim). With mail set up they're emailed "You're in". Strangers never
// get an account on their own: each one costs real storage on Workers Free.
// Per address: 5 tries an hour; the whole cloud: 30 an hour and 50 waiting at most. The answer is the same whether the
// address has an account, has asked already or is new, so the form never tells which addresses are here.
import {now, random, sha256, newId, json, fail, esc, body} from './util.js';
import {who, page, tries, clientIp, EMAIL, mailOn, sendMail} from './auth.js';
import {isAdmin} from './spend.js';
import {released, getIt} from './release.js';
import {cleanName, NAME_MAX} from './profile.js';
import {hashPw, pwProblem, makeAccount, PW_MAX} from './password.js';

export const PER_IP = 5, PER_HOUR = 30, MAX_OPEN = 50, BODY_MAX = 2048;
export const KEEP_DAYS = 30;  // answered requests kept this long, then gone
const ID = /^[0-9a-f]{32}$/;
const NO = () => json({error: 'Only the administrator can do that.'}, 403);

const form = (name = '', email = '', msg = '', rel = false) => `${msg ? `<p class="warn">${esc(msg)}</p>` : ''}
  <form method="post" action="/join/ask">
  <label>Name<br><input name="name" maxlength="${NAME_MAX}" autocomplete="name" value="${esc(name)}" required></label>
  <label>Email<br><input type="email" name="email" maxlength="254" autocomplete="username" value="${esc(email)}" required></label>
  <label>Password<br><input type="password" name="password" minlength="8" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
  <button>Create account</button></form>
  <p class="small">Have an account? <a href="/signin">Sign in</a> · <a href="/get">${getIt(rel, 'Get The Crate on your Mac')}</a></p>`;

/** The "You're in" email: one link, sign in (first: with no password yet), then on to /get (its Download for Mac once
 * released: release.js). */
export const inLink = origin => `${origin}/signin?next=/get`;
export const inText = (origin, first, rel = true) => (first
  ? 'You\'re in on The Crate. Sign in with this email (the first time, you pick your password), then '
  : 'You\'re in on The Crate. Sign in, then ') + (rel ? 'click Download for Mac:' : 'get The Crate on your Mac:') + `\n\n${inLink(origin)}`;

/** GET /: the form; signed in already, straight to the songs. */
export async function home(req, env) {
  const user = await who(req, env);
  if (user && user.kind === 'web') return new Response(null, {status: 302, headers: {Location: '/m/', 'Cache-Control': 'no-store'}});
  return page('Join The Crate', form('', '', '', await released(env)));
}

/** POST /join/ask {name, email, password, wait} (the password is required): kept for the administrator. wait (the Mac's sign-in screen, JSON):
 * {ok, ticket} for POST /join/wait; the same answer for every address. */
export async function ask(req, env) {
  const asJson = (req.headers.get('Content-Type') || '').includes('json');
  const rel = !asJson && await released(env);  // (the page's words for /get: release.js)
  const say = (status, msg, b) => asJson ? fail(status, msg) :
    page('Join The Crate', form(typeof b?.name === 'string' ? b.name.slice(0, NAME_MAX) : '',
      typeof b?.email === 'string' ? b.email.slice(0, 254) : '', msg, rel), status);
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
  // (a password always: a request without one could be claimed by whoever signs in first, password.js claimable)
  const pwBad = typeof b.password === 'string' ? pwProblem(b.password) : 'Pick a password.';
  if (pwBad) return say(400, pwBad, b);
  const t = now(), pw = await hashPw(b.password);
  // (a ticket only with a password: only Approve's new account is ever handed to the Mac that asked)
  const ticket = b.wait === true && pw ? random(32) : null, tHash = ticket && await sha256('ticket|' + ticket);
  const done = () => asJson ? json(ticket ? {ok: true, ticket} : {ok: true}) :
    page('Asked', `<p>Thanks, ${esc(name)}. Michael will let you in soon. Then sign in with your email and password, and
      ${rel ? 'click Download for Mac' : 'get The Crate on your Mac'}.</p><p><a href="/signin?next=/get">Sign in</a></p>`);
  if ((await env.DB.prepare("SELECT count(*) n FROM join_requests WHERE status = 'open'").first()).n >= MAX_OPEN)
    return say(429, 'Too many people are waiting. Try again tomorrow.');
  const u = await env.DB.prepare('SELECT pw FROM users WHERE email = ?').bind(email).first();
  // (every address waits for Approve, the administrator's own and those in INVITES too. An account that has a password
  // already, or a request with none for an account: nothing kept. An account made earlier with no password: kept and
  // shown as an existing account, whose Approve never sets this password. The same answer every time.)
  if (!u || (!u.pw && pw)) await env.DB.batch([
    env.DB.prepare("DELETE FROM join_requests WHERE status <> 'open' AND decided < ?").bind(t - KEEP_DAYS * 86400),
    // (asked again while one is open: the first is kept as it was, its password and its Mac's ticket)
    env.DB.prepare('INSERT OR IGNORE INTO join_requests (id, name, email, created, pw, ticket) VALUES (?, ?, ?, ?, ?, ?)')
      .bind(newId(), name, email, t, pw, tHash)]);
  return done();
}

/** The requests waiting, newest first: [{id, name, email, created, existing}] (existing: the address has an account). */
export async function openJoins(env) {
  const {results} = await env.DB.prepare(`SELECT id, name, email, created,
      EXISTS (SELECT 1 FROM users u WHERE u.email = join_requests.email) existing FROM join_requests WHERE status = 'open'
      ORDER BY created DESC LIMIT ${MAX_OPEN}`).all();
  return results.map(r => ({...r, existing: !!r.existing}));
}

/** GET /api/admin/requests. */
export async function requests(env, user) {
  return isAdmin(env, user) ? json({requests: await openJoins(env)}) : NO();
}

/** POST /api/admin/request {id, op: approve | decline}. Approve: {ok, name, in: true, mailed, requests}, and account:
 * true when the account was made with the request's password, existing: true when the address had one already (nothing
 * changed on it). No link: they sign in on the usual page. Each answer goes in admin_log. */
export async function answer(req, env, user) {
  if (!isAdmin(env, user)) return NO();
  const b = (await body(req, 4096)) || {}, id = String(b.id || ''), op = b.op;
  if (!ID.test(id) || (op !== 'approve' && op !== 'decline')) return fail(400, 'bad request');
  const t = now();
  const OPEN = 'FROM join_requests WHERE id = ? AND status = \'open\'';
  const log = env.DB.prepare(`INSERT INTO admin_log (at, admin, action, target, detail)
      SELECT ?, ?, ?, id, json_object('name', name, 'email', email) ${OPEN}`).bind(t, user.id, op, id);
  // (one batch, one transaction: the log and the answer together, or neither; answered twice at once, the second finds
  // it answered)
  const steps = op === 'approve' ? [
    log,
    env.DB.prepare(`UPDATE join_requests SET status = 'approved', decided = ? WHERE id = ? AND status = 'open'
      RETURNING name, email`).bind(t, id),
  ] : [
    log,
    env.DB.prepare(`UPDATE join_requests SET status = 'declined', decided = ?, pw = NULL WHERE id = ? AND status = 'open'
      RETURNING name, email`).bind(t, id),
  ];
  const got = (await env.DB.batch(steps)).at(-1).results[0];
  if (!got) return fail(404, 'That one was answered already.');
  if (op === 'decline') return json({ok: true, requests: await openJoins(env)});
  const r = await env.DB.prepare('SELECT name, email, pw FROM join_requests WHERE id = ?').bind(id).first();
  // (with a password: the account itself; without one, the address stays approved and its first sign-in sets one)
  const made = await makeAccount(env, r);
  // (the Mac that asked gets a token only for the account made here: else its ticket goes)
  const had = made === 'existing' || (!made && !!(await env.DB.prepare('SELECT 1 FROM users WHERE email = ?').bind(got.email).first()));
  // (an account for it, made here or already there: joined, so a later deleted account never leaves it claimable)
  await env.DB.prepare(`UPDATE join_requests SET pw = NULL${made === 'made' ? '' : ', ticket = NULL'}${made || had ? ", status = 'joined'" : ''}
    WHERE id = ?`).bind(id).run();
  const origin = new URL(req.url).origin, site = inLink(origin), text = inText(origin, !made && !had, await released(env));
  // (no mail service: no email, and they're let in all the same)
  const mailed = mailOn(env) && await sendMail(env, got.email, site, 'You\'re in on The Crate', text)
    .then(() => true, e => { console.error('PROBLEM approve mail not sent', e && e.message); return false; });
  return json({ok: true, name: got.name, in: true, mailed: !!mailed, ...(made === 'made' ? {account: true} : {}),
    ...(had ? {existing: true} : {}), requests: await openJoins(env)});
}
