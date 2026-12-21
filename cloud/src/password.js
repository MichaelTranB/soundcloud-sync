// Email and password: the main way in, on the phone, in a browser and on the Mac (the Mac gets its own token in the
// same step, no code to type). Create account keeps the password's hash with the request to join (signup.js); the
// administrator's Approve makes the account with it (every address, his own too). A password is only ever set on an
// account by itself: its Mac (the first one; a change needs the current one), its browser (the current one) or a reset link.
// Only a PBKDF2-SHA256 hash is kept (a salt each, ITER rounds: the most Workers' WebCrypto allows); a wrong password and
// an unknown address get the same answer, after the same work. 10 wrong tries an hour an address, 30 a network.
// Forgot it: set a new one from the Mac (its token is the proof) or from the administrator's one-time reset link
// (Forgot password? on the sign-in page puts the ask in the administrator's bell, with its Send new sign-in link).
// An address approved without a password (asked before the form had one) and with no account yet: its first sign-in
// on the usual page shows Create your password, once (claim); asked and not answered yet: Waiting for Michael.
// Passwords and hashes are never logged or sent back.
import {now, random, sha256, equal, json, fail, esc, body, b64url, unb64url, newId} from './util.js';
import {page, tries, clientIp, EMAIL, newSession, signedIn, safeNext, linkCode, mailOn, sendMail} from './auth.js';
import {ANSWERED, OPEN_FORGOT} from './inbox.js';
import {isAdmin} from './spend.js';

export const ITER = 100000, PW_MIN = 8, PW_MAX = 200, PER_EMAIL = 10, PER_IP = 30, RESET_HOURS = 24;
export const WRONG = 'That email and password don\'t match.';
const TOO_MANY = 'Too many tries. Try again in an hour.';
export const WAIT = 'Waiting for Michael to approve you.', CREATE = 'Create your password.';
const CLAIM_DAYS = 30;  // (an approved address with no password can be claimed this long: signup.js keeps the answer as long)
const enc = new TextEncoder();

/** 'pbkdf2-sha256$ITER$salt$hash' for a password. */
export async function hashPw(pw, salt = crypto.getRandomValues(new Uint8Array(16)), iter = ITER) {
  const key = await crypto.subtle.importKey('raw', enc.encode(pw), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({name: 'PBKDF2', hash: 'SHA-256', salt, iterations: iter}, key, 256);
  return `pbkdf2-sha256$${iter}$${b64url(salt)}$${b64url(new Uint8Array(bits))}`;
}

// (an address with no password still does the same work, against this, so the time taken tells nothing)
const DUMMY = 'pbkdf2-sha256$100000$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';

/** True when pw matches the kept hash (compared in constant time). */
export async function checkPw(pw, stored) {
  const [kind, iter, salt, want] = String(stored || DUMMY).split('$');
  const n = Number(iter);
  if (kind !== 'pbkdf2-sha256' || !Number.isInteger(n) || n < 1 || n > ITER || !salt || !want) return false;
  const got = (await hashPw(pw, unb64url(salt), n)).split('$')[3];
  return equal(got, want) && !!stored;
}

/** The words for a password that can't be used, or ''. */
export const pwProblem = pw => typeof pw !== 'string' || pw.length < PW_MIN ? `Use at least ${PW_MIN} characters.`
  : pw.length > PW_MAX ? 'That password is too long.' : '';

const asJson = req => (req.headers.get('Content-Type') || '').includes('json');

/** The sign-in form (the /signin page and the join page share it). */
export const form = (next = '/m/', email = '', msg = '') => `${msg ? `<p class="warn" role="alert">${esc(msg)}</p>` : ''}
  <form method="post" action="/auth/password"><input type="hidden" name="next" value="${esc(next)}">
  <label>Email<br><input type="email" name="email" maxlength="254" autocomplete="username" value="${esc(email)}" required></label>
  <label>Password<br><input type="password" name="password" maxlength="${PW_MAX}" autocomplete="current-password" required></label>
  <button>Sign in</button></form>`;

/** Create your password: the sign-in form for an approved address with no account yet (claim). */
const createForm = (next, email, msg = '') => `${msg ? `<p class="warn" role="alert">${esc(msg)}</p>` : ''}
  <form method="post" action="/auth/password"><input type="hidden" name="next" value="${esc(next)}"><input type="hidden" name="create" value="1">
  <label>Email<br><input type="email" name="email" maxlength="254" autocomplete="username" value="${esc(email)}" readonly required></label>
  <label>New password<br><input type="password" name="password" minlength="${PW_MIN}" maxlength="${PW_MAX}" autocomplete="new-password" required autofocus></label>
  <label>Type it again<br><input type="password" name="confirm" minlength="${PW_MIN}" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
  <button>Create password</button></form>`;

/** The approved request an address can still claim (approved without a password, no account for it yet), or null. */
// (only requests from before the form asked for a password, Dec 20 2026, which Approve gave a /join invite still unused)
export const CLAIM_BEFORE = 1797817000;
const claimable = (env, email) => env.DB.prepare(`SELECT id, name, invite FROM join_requests WHERE email = ? AND status = 'approved'
    AND pw IS NULL AND created < ? AND decided > ? AND NOT EXISTS (SELECT 1 FROM users WHERE email = ?)
    AND EXISTS (SELECT 1 FROM invites WHERE hash = join_requests.invite AND user_id IS NULL) ORDER BY decided DESC LIMIT 1`)
  .bind(email, CLAIM_BEFORE, now() - CLAIM_DAYS * 86400, email).first();

/** The account for an approved address, with this password: once (the users row is made only while none has its
 * address, and the request is marked joined with it); its old /join invite, if any, stops working. The account's id,
 * or null when it was claimed meanwhile. */
async function claim(env, r, email, pw) {
  const id = newId(), t = now(), hash = await hashPw(pw);
  const [made] = await env.DB.batch([
    env.DB.prepare(`INSERT INTO users (id, email, name, pw, created) SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS
        (SELECT 1 FROM users WHERE email = ?) AND EXISTS (SELECT 1 FROM join_requests WHERE id = ? AND status = 'approved' AND pw IS NULL)`)
      .bind(id, email, r.name || null, hash, t, email, r.id),
    env.DB.prepare("UPDATE join_requests SET status = 'joined' WHERE id = ? AND EXISTS (SELECT 1 FROM users WHERE id = ?)").bind(r.id, id),
    env.DB.prepare('UPDATE invites SET expires = ? WHERE hash = ? AND user_id IS NULL AND expires > ? AND EXISTS (SELECT 1 FROM users WHERE id = ?)')
      .bind(t, r.invite || '', t, id)]);
  return made.meta.changes > 0 ? id : null;
}

/** POST /auth/password {email, password, next} (a form or JSON): a web session; with mac: true (the Mac's sign-in
 * screen, JSON) a Mac token for that account instead: {token, email}. An approved address with no account yet: 409
 * {error: CREATE, create: true} (a form: the Create your password form), then {create: true, password, confirm} makes
 * the account and signs in the same way. */
export async function signIn(req, env) {
  const b = (await body(req, 4096)) || {}, j = asJson(req);
  const email = String(b.email || '').trim().toLowerCase().slice(0, 254), pw = typeof b.password === 'string' ? b.password : '';
  const next = safeNext(b.next), create = b.create === true || b.create === '1';
  const no = (status, msg) => j ? fail(status, msg) : page('Sign in', form(next, email, msg) + forgotLine + signupLine, status);
  const ip = await clientIp(req), byEmail = `pw:${await sha256('e|' + email)}`, byIp = `pw-ip:${ip}`;
  if (await tries(env, byEmail) >= PER_EMAIL || await tries(env, byIp) >= PER_IP) return no(429, TOO_MANY);
  if (!EMAIL.test(email) || !pw || pw.length > PW_MAX) {
    await checkPw(pw.slice(0, PW_MAX), null);
    await tries(env, byIp, true);
    return no(400, WRONG);
  }
  let u = await env.DB.prepare('SELECT id, pw, blocked FROM users WHERE email = ?').bind(email).first();
  const r = !u && await claimable(env, email);
  if (r) {
    // (approved, no account yet: the first sign-in sets the password, once; only this address's own request counts)
    const ask = (status, msg) => j ? json({error: msg, create: true}, status) : page(CREATE.slice(0, -1), createForm(next, email, msg === CREATE ? '' : msg), status);
    // (the Mac's sign-in screen has no Create your password: it says where)
    await tries(env, byIp, true);
    if (!create) { await checkPw(pw, null); return ask(409, b.mac === true ? `Create your password at ${new URL(req.url).origin}/signin first.` : CREATE); }
    const bad = pwProblem(pw) || (b.confirm !== pw ? 'Those passwords don\'t match.' : '');
    if (bad) { await tries(env, byEmail, true); return ask(400, bad); }
    const id = await claim(env, r, email, pw);
    if (!id) { await tries(env, byEmail, true); return no(401, WRONG); }
    u = {id, blocked: 0};
  } else {
    // (exactly one PBKDF2 each try: the account's hash, else, for an address with no account, its open request's, else
    // the dummy; the address still waiting is told so by someone who has its password, or, for a request from before
    // the form asked for one, by anyone)
    const waiting = u ? null : await env.DB.prepare("SELECT pw FROM join_requests WHERE email = ? AND status = 'open'")
      .bind(email).first();
    const match = await checkPw(pw, u ? u.pw : waiting?.pw);
    if (!u || !match || u.blocked) {
      await tries(env, byEmail, true);
      await tries(env, byIp, true);
      return waiting && (match || !waiting.pw) ? no(403, WAIT) : no(401, WRONG);
    }
  }
  if (b.mac === true) return json({token: await newSession(env, u.id, 'mac', String(b.label || 'Mac').slice(0, 60)), email});
  if (j) {
    const res = await signedIn(req, env, u.id, next);
    return json({ok: true, next}, 200, {'Set-Cookie': res.headers.get('Set-Cookie'), 'Cache-Control': 'no-store'});
  }
  return signedIn(req, env, u.id, next);
}

export const signupLine = '<p class="small">New here? <a href="/">Create an account</a>.</p>';
export const forgotLine = '<p class="small"><a href="/forgot">Forgot password?</a></p>';

const FORGOT = 'Forgot password', FORGOT_IP = 5;
const forgotForm = (email = '', msg = '') => `${msg ? `<p class="warn" role="alert">${esc(msg)}</p>` : ''}
  <form method="post" action="/forgot"><label>Email<br><input type="email" name="email" maxlength="254" autocomplete="username"
  value="${esc(email)}" required></label><button>Ask for a new sign-in link</button></form>
  <p class="small"><a href="/signin">Back to sign in</a></p>`;

// (the administrator's account and theirs in one go: nothing written for an address with no account, the same work)
const FORGOT_NOTE = `INSERT INTO inbox (user_id, at, kind, text, ref)
  SELECT a.id, ?3, 'forgot', substr(CASE WHEN coalesce(u.name, '') <> '' THEN u.name || ' (' || ?1 || ')' ELSE ?1 END
    || ' forgot their password.', 1, 300), u.id || ':' || ?4
  FROM users u, users a WHERE u.email = ?1 AND u.blocked = 0 AND a.email = lower(?2)
  ON CONFLICT (user_id, kind, ref) DO NOTHING`;

/** GET /forgot: the address, and one button that asks the administrator for a new sign-in link. */
export const forgotPage = () => page(FORGOT, forgotForm());

/** POST /forgot {email}: a message in the administrator's bell (once a day an account), with its Send new sign-in link.
 * The same answer whether or not the address has an account, so it never tells which do: one statement either way
 * (the account looked up inside it), run after the answer, so how long it takes says nothing. 5 an hour a network
 * (counted only when it goes through: a refused try never adds to its own lock-out). */
export async function forgot(req, env, ctx) {
  const b = (await body(req, 4096)) || {}, email = String(b.email || '').trim().toLowerCase().slice(0, 254);
  if (!EMAIL.test(email)) return page(FORGOT, forgotForm(email, 'That email address doesn\'t look right.'), 400);
  const key = `forgot-ip:${await clientIp(req)}`;
  if (await tries(env, key) >= FORGOT_IP) return page(FORGOT, forgotForm(email, TOO_MANY), 429);
  await tries(env, key, true);
  if (env.ADMIN_EMAIL) {
    const t = now(), note = env.DB.prepare(FORGOT_NOTE).bind(email, env.ADMIN_EMAIL, t, Math.floor(t / 86400)).run();
    if (ctx && env.DEV !== '1') ctx.waitUntil(note.catch(e => console.error('PROBLEM forgot note', e && e.message)));
    else await note;
  }
  return page(FORGOT, '<p>Asked. Michael will send you a link to set a new password.</p><a class="btn" href="/signin">Back to sign in</a>');
}

/** The new password, and this account's other browser sessions signed out (keep: this browser's own); its Macs stay
 * connected, and an unused reset link goes. */
async function setPw(env, id, pw, keep = '') {
  await env.DB.batch([
    env.DB.prepare('UPDATE users SET pw = ? WHERE id = ?').bind(await hashPw(pw), id),
    env.DB.prepare("DELETE FROM sessions WHERE user_id = ? AND kind = 'web' AND hash <> ?").bind(id, keep || ''),
    env.DB.prepare('DELETE FROM password_resets WHERE user_id = ?').bind(id)]);
}

/** Is current this account's password? True when it has none yet. Wrong ones count: 10 an hour. */
async function current(env, id, given) {
  if (await tries(env, `pw-cur:${id}`) >= PER_EMAIL) return 429;
  const u = await env.DB.prepare('SELECT pw FROM users WHERE id = ?').bind(id).first();
  if (!u?.pw) return true;
  if (await checkPw(typeof given === 'string' ? given.slice(0, PW_MAX) : '', u.pw)) return true;
  await tries(env, `pw-cur:${id}`, true);
  return false;
}

/** POST /api/mac/password {password, current}: the Mac connected to this account sets its first password (its token is
 * the proof), or changes it with the current one. */
export async function macSet(req, env, user) {
  if (!user || user.kind !== 'mac') return fail(401, 'This Mac isn\'t connected.');
  const b = (await body(req, 4096)) || {}, bad = pwProblem(b.password);
  if (bad) return fail(400, bad);
  if (await tries(env, `pw-set:${user.id}`, true) > 20) return fail(429, TOO_MANY);
  const ok = await current(env, user.id, b.current);
  if (ok === 429) return fail(429, TOO_MANY);
  if (!ok) return fail(403, 'That isn\'t your current password.');
  await setPw(env, user.id, b.password);
  return json({ok: true});
}

/** Has this account a password? (Your account's Change password asks for the current one only when it has.) */
export const hasPw = async (env, id) => !!(await env.DB.prepare('SELECT pw FROM users WHERE id = ?').bind(id).first())?.pw;

/** POST /api/account/password {current, password}: signed in on this browser; the current password first, once one is set. */
export async function webSet(req, env, user) {
  const b = (await body(req, 4096)) || {}, bad = pwProblem(b.password);
  if (bad) return fail(400, bad);
  const ok = await current(env, user.id, b.current);
  if (ok === 429) return fail(429, TOO_MANY);
  if (!ok) return fail(403, 'That isn\'t your current password.');
  await setPw(env, user.id, b.password, user.hash);
  return json({ok: true});
}

/** POST /api/admin/reset {id} (the administrator, on the phone or the Mac): a one-time link for that account to set a
 * new password, a day; shown this once (only its hash is kept). {ok, link}. */
export async function adminReset(req, env, user) {
  if (!isAdmin(env, user)) return fail(403, 'Only the administrator can do that.');
  const b = (await body(req, 4096)) || {}, id = String(b.id || '');
  const u = /^[0-9a-f]{32}$/.test(id) && await env.DB.prepare('SELECT email FROM users WHERE id = ?').bind(id).first();
  if (!u) return fail(404, 'No such account.');
  // (from their ask (ask: true: the bell or Your account) only while it's unanswered: a second press, or one after it
  // was answered anywhere else, never replaces the link already sent)
  if (b.ask === true && !await env.DB.prepare(`SELECT 1 FROM inbox WHERE ${OPEN_FORGOT}`).bind(user.id, `${id}:`, `${id};`).first()) {
    return json({error: 'Already answered.'}, 409);
  }
  const code = random(32), t = now();
  await env.DB.batch([
    env.DB.prepare('DELETE FROM password_resets WHERE user_id = ? OR expires < ?').bind(id, t),
    env.DB.prepare('INSERT INTO password_resets (hash, user_id, created, expires) VALUES (?, ?, ?, ?)')
      .bind(await sha256('reset|' + code), id, t, t + RESET_HOURS * 3600),
    env.DB.prepare(`INSERT INTO admin_log (at, admin, action, target, detail) VALUES (?, ?, 'reset', ?, '{}')`).bind(t, user.id, id),
    // (their Forgot your password? asks are answered, wherever the link was sent from: marked in the ref (ANSWERED),
    // apart from read, so tapping the bell or Mark all read never drops an ask that's still waiting; read as well)
    env.DB.prepare(`UPDATE OR IGNORE inbox SET ref = ref || '${ANSWERED}' || ?4, read = 1 WHERE ${OPEN_FORGOT}`)
      .bind(user.id, `${id}:`, `${id};`, t)]);
  const link = `${new URL(req.url).origin}/reset?c=${code}`;
  // (with a mail service, emailed to them as well; without one, the administrator sends the link by hand)
  const mailed = !!u.email && mailOn(env) && await sendMail(env, u.email, link, 'A new sign-in link for The Crate',
    `Set a new password for The Crate and you're signed in:\n\n${link}\n\nThe link works once, for a day.`)
    .then(() => true, e => { console.error('PROBLEM reset mail not sent', e && e.message); return false; });
  return json({ok: true, link, mailed: !!mailed});
}

const RESET = /^[A-Za-z0-9_-]{40,64}$/;
const deadReset = () => page('New password', `<p>That link has been used or has run out.</p>
  <a class="btn go" href="/signin">Sign in</a>${forgotLine}`, 400);
const resetForm = (c, msg = '') => `${msg ? `<p class="warn" role="alert">${esc(msg)}</p>` : ''}
  <form method="post" action="/reset"><input type="hidden" name="c" value="${esc(c)}">
  <label>New password<br><input type="password" name="password" minlength="${PW_MIN}" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
  <button>Save and sign in</button></form>`;

/** GET /reset?c=: the reset link opens a page with the new password's box (a link preview never uses it up). */
export async function resetPage(req, env) {
  const c = linkCode(new URL(req.url).searchParams.get('c'));
  const ok = RESET.test(c) && await env.DB.prepare('SELECT 1 FROM password_resets WHERE hash = ? AND expires > ?')
    .bind(await sha256('reset|' + c), now()).first();
  return ok ? page('New password', resetForm(c)) : deadReset();
}

/** POST /reset {c, password}: the new password, then signed in on this browser. */
export async function resetUse(req, env) {
  const b = (await body(req, 4096)) || {}, c = linkCode(b.c), bad = pwProblem(b.password);
  if (!RESET.test(c)) return deadReset();
  if (bad) return page('New password', resetForm(c, bad), 400);
  const got = await env.DB.prepare('DELETE FROM password_resets WHERE hash = ? AND expires > ? RETURNING user_id')
    .bind(await sha256('reset|' + c), now()).first();
  if (!got) return deadReset();
  await setPw(env, got.user_id, b.password);
  return signedIn(req, env, got.user_id, '/m/');
}

/** POST /join/wait {ticket, label}: the Mac that asked to join, waiting: its token once the administrator said yes.
 * 400 pending; 403 declined. */
export async function joinWait(req, env) {
  const b = (await body(req, 4096)) || {}, ticket = String(b.ticket || '');
  if (!/^[A-Za-z0-9_-]{40,64}$/.test(ticket)) return fail(400, 'expired');
  const hash = await sha256('ticket|' + ticket);
  const r = await env.DB.prepare('SELECT id, email, status FROM join_requests WHERE ticket = ?').bind(hash).first();
  // (no such ticket: still waiting, the same as one kept, so the answer never tells which addresses asked)
  if (!r) return fail(400, 'pending');
  if (r.status === 'declined') return fail(403, 'declined');
  if (r.status !== 'approved' && r.status !== 'joined') return fail(400, 'pending');
  const u = await env.DB.prepare('SELECT id FROM users WHERE email = ? AND blocked = 0').bind(r.email).first();
  // (once: the ticket goes as the token is made)
  const used = u && (await env.DB.prepare('UPDATE join_requests SET ticket = NULL WHERE id = ? AND ticket = ?').bind(r.id, hash).run()).meta.changes;
  if (!used) return fail(400, 'expired');
  return json({token: await newSession(env, u.id, 'mac', String(b.label || 'Mac').slice(0, 60)), email: r.email});
}

/** Approve for a request to join that came with a password: the account made with it. 'made'; 'existing' when the address
 * has an account already (never given this password: its owner sets one from their Mac or a reset link); false
 * without a password. */
export async function makeAccount(env, r) {
  if (!r?.pw) return false;
  const made = await env.DB.prepare('INSERT OR IGNORE INTO users (id, email, name, pw, created) VALUES (?, ?, ?, ?, ?)')
    .bind(newId(), r.email, r.name || null, r.pw, now()).run();
  return made.meta.changes > 0 ? 'made' : 'existing';
}
