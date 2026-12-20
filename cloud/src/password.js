// Email and password: the main way in, on the phone, in a browser and on the Mac (the Mac gets its own token in the
// same step, no code to type). Create account keeps the password's hash with the request to join (signup.js); the
// administrator's Approve makes the account with it, and the administrator's own address needs no Approve.
// Only a PBKDF2-SHA256 hash is kept (a salt each, ITER rounds: the most Workers' WebCrypto allows); a wrong password and
// an unknown address get the same answer, after the same work. 10 wrong tries an hour an address, 30 a network.
// Forgot it: set a new one from the Mac (its token is the proof) or from the administrator's one-time reset link.
// Passwords and hashes are never logged or sent back.
import {now, random, sha256, equal, json, fail, esc, body, b64url, unb64url, newId} from './util.js';
import {page, tries, clientIp, EMAIL, newSession, signedIn, safeNext} from './auth.js';
import {isAdmin} from './spend.js';

export const ITER = 100000, PW_MIN = 8, PW_MAX = 200, PER_EMAIL = 10, PER_IP = 30, RESET_HOURS = 24;
export const WRONG = 'That email and password don\'t match.';
const TOO_MANY = 'Too many tries. Try again in an hour.';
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

/** POST /auth/password {email, password, next} (a form or JSON): a web session; with mac: true (the Mac's sign-in
 * screen, JSON) a Mac token for that account instead: {token, email}. */
export async function signIn(req, env) {
  const b = (await body(req, 4096)) || {}, j = asJson(req);
  const email = String(b.email || '').trim().toLowerCase().slice(0, 254), pw = typeof b.password === 'string' ? b.password : '';
  const next = safeNext(b.next);
  const no = (status, msg) => j ? fail(status, msg) : page('Sign in', form(next, email, msg) + signupLine, status);
  const ip = await clientIp(req), byEmail = `pw:${await sha256('e|' + email)}`, byIp = `pw-ip:${ip}`;
  if (await tries(env, byEmail) >= PER_EMAIL || await tries(env, byIp) >= PER_IP) return no(429, TOO_MANY);
  if (!EMAIL.test(email) || !pw || pw.length > PW_MAX) {
    await checkPw(pw.slice(0, PW_MAX), null);
    await tries(env, byIp, true);
    return no(400, WRONG);
  }
  const u = await env.DB.prepare('SELECT id, pw, blocked FROM users WHERE email = ?').bind(email).first();
  const ok = await checkPw(pw, u?.pw) && !u.blocked;
  if (!ok) {
    await tries(env, byEmail, true);
    await tries(env, byIp, true);
    // (the address asked to join and is still waiting: said only to someone who has its password)
    const waiting = await env.DB.prepare("SELECT pw FROM join_requests WHERE email = ? AND status = 'open' AND pw IS NOT NULL")
      .bind(email).first();
    if (!u && waiting && await checkPw(pw, waiting.pw)) return no(403, 'Michael hasn\'t let you in yet.');
    return no(401, WRONG);
  }
  if (b.mac === true) return json({token: await newSession(env, u.id, 'mac', String(b.label || 'Mac').slice(0, 60)), email});
  if (j) {
    const res = await signedIn(req, env, u.id, next);
    return json({ok: true, next}, 200, {'Set-Cookie': res.headers.get('Set-Cookie'), 'Cache-Control': 'no-store'});
  }
  return signedIn(req, env, u.id, next);
}

export const signupLine = '<p class="small">New here? <a href="/">Create an account</a>.</p>';

async function setPw(env, id, pw) {
  await env.DB.prepare('UPDATE users SET pw = ? WHERE id = ?').bind(await hashPw(pw), id).run();
}

/** POST /api/mac/password {password}: the Mac connected to this account sets or changes its password (its token is
 * the proof: the way back in when the password is forgotten). */
export async function macSet(req, env, user) {
  if (!user || user.kind !== 'mac') return fail(401, 'This Mac isn\'t connected.');
  const b = (await body(req, 4096)) || {}, bad = pwProblem(b.password);
  if (bad) return fail(400, bad);
  if (await tries(env, `pw-set:${user.id}`, true) > 20) return fail(429, TOO_MANY);
  await setPw(env, user.id, b.password);
  return json({ok: true});
}

/** Has this account a password? (Your account's Change password asks for the current one only when it has.) */
export const hasPw = async (env, id) => !!(await env.DB.prepare('SELECT pw FROM users WHERE id = ?').bind(id).first())?.pw;

/** POST /api/account/password {current, password}: signed in on this browser; the current password first, once one is set. */
export async function webSet(req, env, user) {
  const b = (await body(req, 4096)) || {}, bad = pwProblem(b.password);
  if (bad) return fail(400, bad);
  if (await tries(env, `pw-cur:${user.id}`) >= PER_EMAIL) return fail(429, TOO_MANY);
  const u = await env.DB.prepare('SELECT pw FROM users WHERE id = ?').bind(user.id).first();
  if (u?.pw && !(await checkPw(typeof b.current === 'string' ? b.current.slice(0, PW_MAX) : '', u.pw))) {
    await tries(env, `pw-cur:${user.id}`, true);
    return fail(403, 'That isn\'t your current password.');
  }
  await setPw(env, user.id, b.password);
  return json({ok: true});
}

/** POST /api/admin/reset {id} (the administrator, on the phone or the Mac): a one-time link for that account to set a
 * new password, a day; shown this once (only its hash is kept). {ok, link}. */
export async function adminReset(req, env, user) {
  if (!isAdmin(env, user)) return fail(403, 'Only the administrator can do that.');
  const b = (await body(req, 4096)) || {}, id = String(b.id || '');
  if (!/^[0-9a-f]{32}$/.test(id) || !(await env.DB.prepare('SELECT 1 FROM users WHERE id = ?').bind(id).first()))
    return fail(404, 'No such account.');
  const code = random(32), t = now();
  await env.DB.batch([
    env.DB.prepare('DELETE FROM password_resets WHERE user_id = ? OR expires < ?').bind(id, t),
    env.DB.prepare('INSERT INTO password_resets (hash, user_id, created, expires) VALUES (?, ?, ?, ?)')
      .bind(await sha256('reset|' + code), id, t, t + RESET_HOURS * 3600),
    env.DB.prepare(`INSERT INTO admin_log (at, admin, action, target, detail) VALUES (?, ?, 'reset', ?, '{}')`).bind(t, user.id, id)]);
  return json({ok: true, link: `${new URL(req.url).origin}/reset?c=${code}`});
}

const RESET = /^[A-Za-z0-9_-]{40,64}$/;
const resetForm = (c, msg = '') => `${msg ? `<p class="warn" role="alert">${esc(msg)}</p>` : ''}
  <form method="post" action="/reset"><input type="hidden" name="c" value="${esc(c)}">
  <label>New password<br><input type="password" name="password" minlength="${PW_MIN}" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
  <button>Save and sign in</button></form>`;

/** GET /reset?c=: the reset link opens a page with the new password's box (a link preview never uses it up). */
export async function resetPage(req, env) {
  const c = new URL(req.url).searchParams.get('c') || '';
  const ok = RESET.test(c) && await env.DB.prepare('SELECT 1 FROM password_resets WHERE hash = ? AND expires > ?')
    .bind(await sha256('reset|' + c), now()).first();
  return ok ? page('New password', resetForm(c)) : page('New password', '<p>That link has been used or has run out. Ask for a new one.</p>', 400);
}

/** POST /reset {c, password}: the new password, then signed in on this browser. */
export async function resetUse(req, env) {
  const b = (await body(req, 4096)) || {}, c = String(b.c || ''), bad = pwProblem(b.password);
  if (!RESET.test(c)) return page('New password', '<p>That link isn\'t complete.</p>', 400);
  if (bad) return page('New password', resetForm(c, bad), 400);
  const got = await env.DB.prepare('DELETE FROM password_resets WHERE hash = ? AND expires > ? RETURNING user_id')
    .bind(await sha256('reset|' + c), now()).first();
  if (!got) return page('New password', '<p>That link has been used or has run out. Ask for a new one.</p>', 400);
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
  if (!r) return fail(400, 'expired');
  if (r.status === 'declined') return fail(403, 'declined');
  if (r.status !== 'approved') return fail(400, 'pending');
  const u = await env.DB.prepare('SELECT id FROM users WHERE email = ? AND blocked = 0').bind(r.email).first();
  // (once: the ticket goes as the token is made)
  const used = u && (await env.DB.prepare('UPDATE join_requests SET ticket = NULL WHERE id = ? AND ticket = ?').bind(r.id, hash).run()).meta.changes;
  if (!used) return fail(400, 'expired');
  return json({token: await newSession(env, u.id, 'mac', String(b.label || 'Mac').slice(0, 60)), email: r.email});
}

/** Approve (or the administrator's own address, at once) for a request to join that came with a password: the account
 * made with it, or, for an account made earlier with no password yet, that password set. An account with a password
 * already never has it changed this way. True when it can sign in now. */
export async function makeAccount(env, r) {
  if (!r?.pw) return false;
  const u = await env.DB.prepare('SELECT id, pw FROM users WHERE email = ?').bind(r.email).first();
  if (u) return u.pw ? false : (await env.DB.prepare('UPDATE users SET pw = ? WHERE id = ? AND pw IS NULL').bind(r.pw, u.id).run()).meta.changes > 0;
  await env.DB.prepare('INSERT OR IGNORE INTO users (id, email, name, pw, created) VALUES (?, ?, ?, ?, ?)')
    .bind(newId(), r.email, r.name || null, r.pw, now()).run();
  return true;
}
