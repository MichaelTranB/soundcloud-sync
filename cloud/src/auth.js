// Signing in: email and password first (password.js), then an invite link, a code from another signed-in device, an
// email link, Google, Apple; a cookie session on the phone, a token for the Mac. Invite-only unless INVITE_ONLY is "0": a new account needs an invite
// link (deploy.sh invite) or an address in INVITES.
// Only SHA-256 hashes of tokens are kept; every session names its user and nothing else.
import {now, random, sha256, sign, verify, equal, newId, json, fail, cookies, cookie, esc, body, b64url, unb64url} from './util.js';
import {ASKED, isAdmin, meter, meterWords, openAsks} from './spend.js';
import {cleanName, deviceLabel, deviceName, nameOf, NAME_MAX} from './profile.js';
import {form as pwForm, signupLine, forgotLine, hasPw, PW_MIN, PW_MAX} from './password.js';
import {ANSWERED} from './inbox.js';
import {released, getIt} from './release.js';

const WEB_DAYS = 30, MAC_DAYS = 365, LINK_MIN = 15, DEVICE_MIN = 10, CODE_MIN = 10;
export const INVITE_DAYS = 14;
const enc = new TextEncoder();

// ---- sessions ------------------------------------------------------------------------------------------------------

/** The signed-in user of a request ({id, email, bytes_used, liked, kind, hash}), or null (a blocked account too). A Mac's bearer token is
 * only ever a Mac session and a cookie only ever a web one. */
export async function who(req, env) {
  const auth = req.headers.get('Authorization') || '';
  let token, kind;
  if (auth.startsWith('Bearer ')) [token, kind] = [auth.slice(7).trim(), 'mac'];
  else [token, kind] = [cookies(req)['__Host-crate'], 'web'];
  if (!token || token.length > 128) return null;
  const hash = await sha256(token), t = now();
  const row = await env.DB.prepare(`SELECT s.user_id, s.kind, s.seen, u.email, u.bytes_used, u.liked
      FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.hash = ? AND s.kind = ? AND s.expires > ? AND u.blocked = 0`)
    .bind(hash, kind, t).first();
  if (!row) return null;
  if (!row.seen || t - row.seen > 3600) await env.DB.prepare('UPDATE sessions SET seen = ? WHERE hash = ?').bind(t, hash).run();
  return {id: row.user_id, email: row.email, bytes_used: row.bytes_used, liked: row.liked, kind, hash};
}

export async function newSession(env, user, kind, label = null) {
  const token = random(32), t = now(), days = kind === 'mac' ? MAC_DAYS : WEB_DAYS;
  await env.DB.prepare('INSERT INTO sessions (hash, user_id, kind, label, created, expires, seen) VALUES (?, ?, ?, ?, ?, ?, ?)')
    .bind(await sha256(token), user, kind, label, t, t + days * 86400, t).run();
  return token;
}

/** Signed in on this browser: a new session (the old one on this browser ends), then on to next. */
export async function signedIn(req, env, user, next) {
  const old = cookies(req)['__Host-crate'];
  if (old && old.length <= 128) await env.DB.prepare("DELETE FROM sessions WHERE hash = ? AND kind = 'web'").bind(await sha256(old)).run();
  const token = await newSession(env, user, 'web', deviceName(req.headers.get('User-Agent')));
  return new Response(null, {status: 303, headers: {Location: safeNext(next), 'Set-Cookie': cookie('crate', token, WEB_DAYS * 86400),
    'Cache-Control': 'no-store'}});
}

export async function signOut(req, env) {
  const s = await who(req, env);
  if (s) await env.DB.prepare('DELETE FROM sessions WHERE hash = ?').bind(s.hash).run();
  return json({ok: true}, 200, s && s.kind === 'web' ? {'Set-Cookie': cookie('crate', '', 0)} : {});
}

/** Where to go after signing in: only the phone page, a Mac's /link or /get (Download for Mac), never another site. */
export function safeNext(n) {
  return typeof n === 'string' && (n === '/m/' || n === '/link' || n === '/get' || /^\/link\?code=[A-Z0-9-]{1,12}$/.test(n)) ? n : '/m/';
}

export const inviteOnly = env => env.INVITE_ONLY !== '0';
/** An address in INVITES (commas or spaces between them). */
export const listed = (env, email) => !!email && String(env.INVITES || '').toLowerCase().split(/[\s,]+/).includes(email.toLowerCase());
const blocked = async (env, id) => !!(await env.DB.prepare('SELECT blocked FROM users WHERE id = ?').bind(id).first())?.blocked;

/** The account a provider's verified identity belongs to: the same sign-in, else the same verified email, else new
 * (invite-only: only for an address in INVITES). null: no account for it, or a blocked one. */
async function account(env, provider, subject, email) {
  const t = now();
  const got = await env.DB.prepare('SELECT user_id FROM identities WHERE provider = ? AND subject = ?').bind(provider, subject).first();
  if (got) return (await blocked(env, got.user_id)) ? null : got.user_id;
  email = email ? String(email).toLowerCase() : null;
  let user = email && (await env.DB.prepare('SELECT id FROM users WHERE email = ?').bind(email).first())?.id;
  if (user && await blocked(env, user)) return null;
  if (!user) {
    if (inviteOnly(env) && !listed(env, email)) return null;
    user = newId();
    await env.DB.prepare('INSERT INTO users (id, email, created) VALUES (?, ?, ?)').bind(user, email, t).run();
  }
  await env.DB.prepare('INSERT OR IGNORE INTO identities (provider, subject, user_id, created) VALUES (?, ?, ?, ?)')
    .bind(provider, subject, user, t).run();
  // (two first sign-ins at once: the identity that won names the account)
  return (await env.DB.prepare('SELECT user_id FROM identities WHERE provider = ? AND subject = ?').bind(provider, subject).first()).user_id;
}

// ---- email link ----------------------------------------------------------------------------------------------------

export const EMAIL = /^[^\s@<>()",;:\\]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/;

export async function clientIp(req) {
  let ip = req.headers.get('CF-Connecting-IP') || 'local';
  if (ip.includes(':')) {  // IPv6: one home network is a /64, so its first four groups count as one address
    const [l, r = ''] = ip.split('::'), L = l ? l.split(':') : [], R = r ? r.split(':') : [];
    ip = [...L, ...Array(Math.max(0, 8 - L.length - R.length)).fill('0'), ...R].slice(0, 4)
      .map(g => g.toLowerCase().replace(/^0+(?=.)/, '')).join(':') + '::/64';
  }
  return sha256('ip|' + ip);
}

// (a mail service: MAIL_MODE brevo (free, 300 a day, from one verified address, no domain needed: BREVO_KEY) or resend
// (needs a domain: RESEND_KEY), and MAIL_FROM; none set up, nothing is emailed)
const mailKey = env => env.MAIL_MODE === 'brevo' ? env.BREVO_KEY : env.MAIL_MODE === 'resend' ? env.RESEND_KEY : '';
export const mailOn = env => env.DEV === '1' || (!!mailKey(env) && !!env.MAIL_FROM);
const NOT_INVITED = '<p>The Crate is invite-only. <a href="/">Ask to join</a>, or sign in with a code from a device you\'re already signed in on.</p><p><a href="/signin">Back</a></p>';

export async function emailStart(req, env, ctx) {
  if (!mailOn(env)) return fail(404, 'not set up');
  const b = await body(req, 4096);
  const email = String(b?.email || '').trim().toLowerCase(), form = !(req.headers.get('Content-Type') || '').includes('json');
  if (!EMAIL.test(email) || email.length > 254) return form ? page('Sign in', '<p>That email address doesn\'t look right.</p><p><a href="/signin">Try again</a></p>', 400) : fail(400, 'That email address doesn\'t look right.');
  const t = now(), ip = await clientIp(req), many = () => form ?
    page('Sign in', '<p>Too many sign-in emails. Try again in an hour.</p>', 429) : fail(429, 'Too many sign-in emails. Try again in an hour.');
  if (await tries(env, `mail:${ip}`) >= 20) return many();
  await tries(env, `mail:${ip}`, true);
  // invite-only: mail goes only to an account's address or one in INVITES; the page is the same either way, and
  // only mail actually sent counts toward an address's 5 an hour (so asking for someone else's never locks them out)
  const may = !inviteOnly(env) || listed(env, email) ||
    !!(await env.DB.prepare('SELECT 1 FROM users WHERE email = ? AND blocked = 0').bind(email).first());
  const sent = may && (await env.DB.prepare('SELECT count(*) n FROM email_tokens WHERE email = ? AND created > ?').bind(email, t - 3600).first()).n;
  if (may && sent < 5) {
    const token = random(32), link = `${new URL(req.url).origin}/auth/link?t=${token}`;
    await env.DB.prepare('DELETE FROM email_tokens WHERE expires < ?').bind(t - 86400).run();
    await env.DB.prepare('INSERT INTO email_tokens (hash, email, next, ip, created, expires) VALUES (?, ?, ?, ?, ?, ?)')
      .bind(await sha256(token), email, safeNext(b.next), ip, t, t + LINK_MIN * 60).run();
    const send = sendMail(env, email, link);
    // (sent after the answer, so how long it takes never tells which addresses can sign in)
    if (ctx && env.DEV !== '1') ctx.waitUntil(send.catch(e => console.error('PROBLEM mail not sent', e && e.message)));
    else await send;
  }
  return form ? page('Check your email', `<p>If <b>${esc(email)}</b> can sign in here, a sign-in link is on its way. It works once, for ${LINK_MIN} minutes.</p>`) : json({ok: true});
}

/** One email with one link (a sign-in link unless told otherwise); in DEV, kept in the outbox table instead. */
export async function sendMail(env, email, link, subject = 'Sign in to The Crate',
  text = `Sign in to The Crate:\n\n${link}\n\nThe link works once, for ${LINK_MIN} minutes. If you didn't ask for it, ignore this email.`) {
  if (env.MAIL_MODE === 'brevo' && env.BREVO_KEY && env.MAIL_FROM) {
    const r = await fetch('https://api.brevo.com/v3/smtp/email', {method: 'POST',
      headers: {'api-key': env.BREVO_KEY, 'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({sender: {name: 'The Crate', email: env.MAIL_FROM}, to: [{email}], subject, textContent: text})});
    if (!r.ok) throw new Error(`mail not sent (${r.status})`);
  } else if (env.MAIL_MODE === 'resend' && env.RESEND_KEY && env.MAIL_FROM) {
    const r = await fetch('https://api.resend.com/emails', {method: 'POST',
      headers: {Authorization: `Bearer ${env.RESEND_KEY}`, 'Content-Type': 'application/json'},
      body: JSON.stringify({from: env.MAIL_FROM, to: [email], subject, text})});
    if (!r.ok) throw new Error(`mail not sent (${r.status})`);
  } else if (env.DEV === '1') {
    await env.DB.prepare('INSERT INTO outbox (email, link, created) VALUES (?, ?, ?)').bind(email, link, now()).run();
  } else {
    throw new Error('no mail service is set up (MAIL_MODE=brevo with BREVO_KEY, or resend with RESEND_KEY; and MAIL_FROM)');
  }
}

/** The link from the email opens a page with one button, so a mail scanner opening links never uses it up. */
export async function emailLinkPage(req, env) {
  const t = new URL(req.url).searchParams.get('t') || '';
  if (!/^[A-Za-z0-9_-]{20,64}$/.test(t)) return page('Sign in', '<p>That link isn\'t complete. <a href="/signin">Sign in again</a></p>', 400);
  const row = await env.DB.prepare('SELECT email FROM email_tokens WHERE hash = ? AND used = 0 AND expires > ?').bind(await sha256(t), now()).first();
  if (!row) return page('Sign in', '<p>That link has been used or has run out. <a href="/signin">Sign in again</a></p>', 400);
  // (the address is shown, so a link someone else sent can't quietly sign you into their account)
  return page('Sign in', `<p>Sign in as <b>${esc(row.email)}</b>?</p><form method="post" action="/auth/link">
    <input type="hidden" name="t" value="${esc(t)}"><button>Sign in to The Crate</button></form>
    <p class="small">Not your address? Close this page.</p>`);
}

export async function emailLinkUse(req, env) {
  const b = await body(req, 4096), t = String(b?.t || '');
  if (!/^[A-Za-z0-9_-]{20,64}$/.test(t)) return page('Sign in', '<p>That link isn\'t complete.</p>', 400);
  const row = await env.DB.prepare('UPDATE email_tokens SET used = 1 WHERE hash = ? AND used = 0 AND expires > ? RETURNING email, next')
    .bind(await sha256(t), now()).first();
  if (!row) return page('Sign in', '<p>That link was used already or has run out. <a href="/signin">Send a new one</a></p>', 400);
  const user = await account(env, 'email', row.email, row.email);
  return user ? signedIn(req, env, user, row.next) : page('Sign in', NOT_INVITED, 403);
}

// ---- Google and Apple (OpenID Connect) -------------------------------------------------------------------------------

const PROVIDERS = {
  google: {
    on: env => env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET,
    authorize: 'https://accounts.google.com/o/oauth2/v2/auth', token: 'https://oauth2.googleapis.com/token',
    jwks: 'https://www.googleapis.com/oauth2/v3/certs', iss: ['https://accounts.google.com', 'accounts.google.com'],
    client: env => env.GOOGLE_CLIENT_ID, scope: 'openid email',
  },
  apple: {
    on: env => env.APPLE_CLIENT_ID && env.APPLE_TEAM_ID && env.APPLE_KEY_ID && env.APPLE_KEY,
    authorize: 'https://appleid.apple.com/auth/authorize', token: 'https://appleid.apple.com/auth/token',
    jwks: 'https://appleid.apple.com/auth/keys', iss: ['https://appleid.apple.com'],
    client: env => env.APPLE_CLIENT_ID, scope: 'email',
  },
};

export const providers = env => Object.keys(PROVIDERS).filter(p => PROVIDERS[p].on(env));

/** Off to the provider: state, nonce and (Google) PKCE kept in a signed cookie for 10 minutes. */
export async function oidcStart(req, env, name) {
  const p = PROVIDERS[name];
  if (!p || !p.on(env)) return fail(404, 'not set up');
  const origin = new URL(req.url).origin, state = random(24), nonce = random(24), verifier = random(48);
  const payload = b64url(enc.encode(JSON.stringify({p: name, s: state, n: nonce, v: verifier,
    next: safeNext(new URL(req.url).searchParams.get('next')), e: now() + 600})));
  const q = new URLSearchParams({client_id: p.client(env), redirect_uri: `${origin}/auth/${name}/callback`,
    response_type: 'code', scope: p.scope, state, nonce});
  if (name === 'google') {
    q.set('code_challenge', b64url(await crypto.subtle.digest('SHA-256', enc.encode(verifier))));
    q.set('code_challenge_method', 'S256');
  } else {
    q.set('response_mode', 'form_post');  // (Apple posts back from its own site: that cookie must be SameSite=None)
  }
  return new Response(null, {status: 302, headers: {Location: `${p.authorize}?${q}`, 'Cache-Control': 'no-store',
    'Set-Cookie': cookie('oidc', `${payload}.${await sign(env.SESSION_KEY, 'oidc|' + payload)}`, 600, name === 'apple' ? 'None' : 'Lax')}});
}

export async function oidcBack(req, env, name) {
  const p = PROVIDERS[name];
  if (!p || !p.on(env)) return fail(404, 'not set up');
  const q = req.method === 'POST' ? (await body(req, 16384)) || {} : Object.fromEntries(new URL(req.url).searchParams);
  const bad = msg => page('Sign in', `<p>${msg} <a href="/signin">Try again</a></p>`, 400, {'Set-Cookie': cookie('oidc', '', 0, name === 'apple' ? 'None' : 'Lax')});
  const [payload, sig] = (cookies(req)['__Host-oidc'] || '').split('.');
  if (!payload || !sig || !(await verify(env.SESSION_KEY, 'oidc|' + payload, sig))) return bad('That sign-in took too long or came from somewhere else.');
  let st;
  try { st = JSON.parse(new TextDecoder().decode(unb64url(payload))); } catch { return bad('That sign-in didn\'t work.'); }
  if (st.p !== name || st.e < now() || !equal(String(q.state || ''), st.s)) return bad('That sign-in took too long or came from somewhere else.');
  if (q.error || !q.code) return bad('Sign-in was cancelled.');
  const origin = new URL(req.url).origin;
  const form = new URLSearchParams({grant_type: 'authorization_code', code: String(q.code),
    redirect_uri: `${origin}/auth/${name}/callback`, client_id: p.client(env),
    client_secret: name === 'google' ? env.GOOGLE_CLIENT_SECRET : await appleSecret(env)});
  if (name === 'google') form.set('code_verifier', st.v);
  const r = await fetch(p.token, {method: 'POST', body: form, headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json'}});
  const tok = r.ok ? await r.json().catch(() => null) : null;
  if (!tok || !tok.id_token) return bad('That sign-in didn\'t work.');
  let claims;
  try {
    claims = await verifyIdToken(tok.id_token, {jwks: p.jwks, iss: p.iss, aud: p.client(env), nonce: st.n});
  } catch {
    return bad('That sign-in didn\'t work.');
  }
  const verified = claims.email_verified === true || claims.email_verified === 'true';
  // Google vouches for an address only on Gmail or a Workspace domain (hd); any other is kept off the account, so a
  // Google account on an address that changed hands never opens the email-link account of the same address
  const trusted = verified && (name === 'apple' || /@gmail\.com$/i.test(String(claims.email || '')) || !!claims.hd);
  const user = await account(env, name, String(claims.sub), trusted ? claims.email : null);
  if (!user) return page('Sign in', NOT_INVITED, 403, {'Set-Cookie': cookie('oidc', '', 0, name === 'apple' ? 'None' : 'Lax')});
  const res = await signedIn(req, env, user, st.next);
  res.headers.append('Set-Cookie', cookie('oidc', '', 0, name === 'apple' ? 'None' : 'Lax'));
  return res;
}

/** Apple's client secret: an ES256 JWT signed with the .p8 key, five minutes. */
async function appleSecret(env) {
  const der = unb64url(env.APPLE_KEY.replace(/-----[^-]+-----/g, '').replace(/\s+/g, '').replace(/\+/g, '-').replace(/\//g, '_'));
  const key = await crypto.subtle.importKey('pkcs8', der, {name: 'ECDSA', namedCurve: 'P-256'}, false, ['sign']);
  const t = now(), part = o => b64url(enc.encode(JSON.stringify(o)));
  const head = `${part({alg: 'ES256', kid: env.APPLE_KEY_ID})}.${part({iss: env.APPLE_TEAM_ID, iat: t, exp: t + 300,
    aud: 'https://appleid.apple.com', sub: env.APPLE_CLIENT_ID})}`;
  return `${head}.${b64url(await crypto.subtle.sign({name: 'ECDSA', hash: 'SHA-256'}, key, enc.encode(head)))}`;
}

const keysCache = new Map();  // jwks url -> {at, keys}

async function jwk(url, kid) {
  for (const fresh of [false, true]) {
    let got = keysCache.get(url);
    if (fresh || !got || Date.now() - got.at > 3600e3) {
      const r = await fetch(url);
      if (!r.ok) throw new Error('keys unavailable');
      got = {at: Date.now(), keys: (await r.json()).keys || []};
      keysCache.set(url, got);
    }
    const k = got.keys.find(x => x.kid === kid && x.kty === 'RSA');
    if (k) return k;
  }
  throw new Error('unknown key');
}

/** An id_token's claims, once its RS256 signature, issuer, audience, time and nonce all check out. */
export async function verifyIdToken(token, {jwks, iss, aud, nonce}) {
  const parts = String(token).split('.');
  if (parts.length !== 3) throw new Error('not a JWT');
  const head = JSON.parse(new TextDecoder().decode(unb64url(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(unb64url(parts[1])));
  if (head.alg !== 'RS256' || !head.kid) throw new Error('wrong algorithm');
  const key = await crypto.subtle.importKey('jwk', await jwk(jwks, head.kid), {name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256'}, false, ['verify']);
  if (!(await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, unb64url(parts[2]), enc.encode(`${parts[0]}.${parts[1]}`))))
    throw new Error('bad signature');
  const t = now(), auds = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (!iss.includes(claims.iss)) throw new Error('wrong issuer');
  if (!auds.includes(aud) || (auds.length > 1 && claims.azp !== aud)) throw new Error('wrong audience');
  if (!(claims.exp > t - 60) || (claims.iat && claims.iat > t + 300)) throw new Error('expired');
  if (!nonce || !equal(String(claims.nonce || ''), nonce)) throw new Error('wrong nonce');
  if (!claims.sub) throw new Error('no subject');
  return claims;
}

// ---- an invite link, and a code from a device already signed in ------------------------------------------------------

/** Wrong tries (codes) under key in the last hour; one more counted when add. */
export async function tries(env, key, add = false) {
  const t = now();
  if (add) await env.DB.prepare('INSERT INTO throttle (key, created) VALUES (?, ?)').bind(key, t).run();
  if (Math.random() < 0.05) await env.DB.prepare('DELETE FROM throttle WHERE created < ?').bind(t - 7200).run();
  return (await env.DB.prepare('SELECT count(*) n FROM throttle WHERE key = ? AND created > ?').bind(key, t - 3600).first()).n;
}

const INVITE = /^[A-Za-z0-9_-]{32,64}$/;
/** A link's code as typed or pasted: a stray mark after it (the full stop of a sentence, a comma, a bracket) dropped. */
export const linkCode = c => String(c || '').trim().replace(/[.,;:!?)\]}>'"’”]+$/, '');
/** Every invite that can't be used any more: the way in is the sign-in page, never a dead end. */
const deadInvite = () => page('Join The Crate', `<p>That link has been used or has run out.</p>
  <a class="btn go" href="/signin">Sign in</a>${signupLine}`, 400);
const SIGNIN_LINK = 86400;  // (an invite for an address that has an account signs in to it, once, for a day)

/** The invite link (deploy.sh invite) opens a page with one button, so a link preview never uses it up. */
export async function joinPage(req, env) {
  const c = linkCode(new URL(req.url).searchParams.get('c')), t = now();
  const inv = INVITE.test(c) && await env.DB.prepare(`SELECT i.created, u.id IS NOT NULL AS had FROM invites i
      LEFT JOIN users u ON i.email IS NOT NULL AND u.email = lower(i.email) WHERE i.hash = ? AND i.user_id IS NULL AND i.expires > ?`)
    .bind(await sha256(c), t).first();
  if (!inv || (inv.had && inv.created <= t - SIGNIN_LINK)) return deadInvite();
  const hidden = `<input type="hidden" name="c" value="${esc(c)}">`;
  if (inv.had) return page('Sign in', `<form method="post" action="/join">${hidden}<button>Sign in</button></form>`);
  return page('Join The Crate', `<p>You're invited. Your songs and cues stay in your own private space: nobody else sees them.</p>
    <form method="post" action="/join">${hidden}
    <label>Your name<br><input name="name" maxlength="${NAME_MAX}" autocomplete="name" required></label><button>Join</button></form>
    <p class="small">Already have an account? <a href="/signin">Sign in</a>.</p>
    <p class="small">No Crate on your Mac yet? <a href="/get">${getIt(await released(env))}</a></p>`);
}

export async function joinUse(req, env) {
  const b = await body(req, 4096), c = linkCode(b?.c), name = cleanName(b?.name) || null;
  if (!INVITE.test(c)) return deadInvite();
  const hash = await sha256(c), user = newId(), t = now();
  // (the administrator's invite carries its address: one account per address, so when that account is already there the
  // invite signs in to it, once: the way back in when every browser session has run out and no other sign-in is set up)
  // (a sign-in link lasts a day from when it was made: an older admin invite, made before the account was there, never
  // signs in to it)
  const inv = await env.DB.prepare('SELECT email FROM invites WHERE hash = ? AND user_id IS NULL AND expires > ?').bind(hash, t).first();
  const email = inv?.email ? String(inv.email).toLowerCase() : null;
  const had = email && await env.DB.prepare('SELECT id, blocked FROM users WHERE email = ?').bind(email).first();
  if (had) {
    if (had.blocked) return page('Join The Crate', '<p>That account is blocked.</p>', 403);
    const used = await env.DB.prepare(`UPDATE invites SET user_id = ? WHERE hash = ? AND user_id IS NULL AND expires > ?
        AND created > ? RETURNING 1`).bind(had.id, hash, t, t - SIGNIN_LINK).first();
    if (!used) return deadInvite();
    if (name) await env.DB.prepare('UPDATE users SET name = ? WHERE id = ? AND name IS NULL').bind(name, had.id).run();
    return signedIn(req, env, had.id, '/link');
  }
  const got = await env.DB.prepare('UPDATE invites SET user_id = ? WHERE hash = ? AND user_id IS NULL AND expires > ? RETURNING label')
    .bind(user, hash, t).first();
  if (!got) return deadInvite();
  await env.DB.batch([
    env.DB.prepare('INSERT INTO users (id, email, name, created) VALUES (?, ?, ?, ?)').bind(user, email, name, t),
    env.DB.prepare('INSERT INTO identities (provider, subject, user_id, created) VALUES (?, ?, ?, ?)').bind('invite', hash, user, t)]);
  return signedIn(req, env, user, '/link');
}

/** A code that signs another device (the phone) into this account: 10 minutes, once; the account's newest only, and
 * 20 an hour (one count for its browser and its Mac). null: too many. */
async function signinCode(env, user) {
  if (await tries(env, `code-new:${user.id}`, true) > 20) return null;
  const code = userCode(), t = now();
  await env.DB.batch([
    env.DB.prepare('DELETE FROM signin_codes WHERE user_id = ? OR expires < ?').bind(user.id, t),
    env.DB.prepare('INSERT INTO signin_codes (hash, user_id, created, expires) VALUES (?, ?, ?, ?)')
      .bind(await sha256('signin|' + code), user.id, t, t + CODE_MIN * 60)]);
  return code;
}

/** POST /api/mac/code: the Mac's "Sign in your phone" (a Home Screen app keeps its own cookies, apart from Safari's,
 * so it has no signed-in browser to ask). Only a connected Mac's token: {code, url, minutes}. */
export async function macCode(req, env, user) {
  if (!user || user.kind !== 'mac') return fail(401, 'This Mac isn\'t connected.');
  const code = await signinCode(env, user);
  if (!code) return fail(429, 'Too many codes. Try again in an hour.');
  return json({code, url: `${new URL(req.url).origin}/m/`, minutes: CODE_MIN});
}

/** A signed-in browser asks for a code to sign in another device (the phone): 10 minutes, once. */
export async function codeNew(req, env, user) {
  if (!user || user.kind !== 'web') return page('Sign in your phone', '<p>Sign in first.</p>', 401);
  const code = await signinCode(env, user);
  if (!code) return page('Sign in your phone', '<p>Too many codes. Try again in an hour.</p>', 429);
  const origin = new URL(req.url).origin;
  return page('Sign in your phone', `<p>On your phone, open <b>${esc(origin)}/m/</b> and type this code:</p>
    <p class="code">${esc(code)}</p><p class="small">It works once, for ${CODE_MIN} minutes. Never give it to anyone: it opens your crate.</p>
    <p><a href="/link">Back</a></p>`);
}

/** The code typed on /signin: signed in as the account that made it. Ten wrong codes an hour per address. */
export async function codeUse(req, env) {
  const b = (await body(req, 4096)) || {}, code = normCode(b.code), ip = await clientIp(req);
  const bad = msg => page('Sign in', `<p>${msg}</p><p><a href="/signin">Try again</a></p>`, 400);
  if (await tries(env, `code:${ip}`) >= 10 || await tries(env, 'code:all') >= 10000) return page('Sign in', '<p>Too many wrong codes. Try again in an hour.</p>', 429);
  const row = code && await env.DB.prepare('DELETE FROM signin_codes WHERE hash = ? AND expires > ? RETURNING user_id')
    .bind(await sha256('signin|' + code), now()).first();
  if (!row) {
    await tries(env, `code:${ip}`, true);
    await tries(env, 'code:all', true);
    return bad('That code isn\'t right or has run out. Make a new one on the device you\'re signed in on.');
  }
  if (await blocked(env, row.user_id)) return page('Sign in', NOT_INVITED, 403);
  return signedIn(req, env, row.user_id, b.next);
}

// ---- connecting a Mac (device code) ------------------------------------------------------------------------------

const CODE_CHARS = 'BCDFGHJKLMNPQRSTVWXZ';

function userCode() {
  const b = crypto.getRandomValues(new Uint8Array(8));
  const s = [...b].map(x => CODE_CHARS[x % CODE_CHARS.length]).join('');  // (256 % 20 != 0: a tiny bias, fine for 10 minutes)
  return `${s.slice(0, 4)}-${s.slice(4)}`;
}

const normCode = c => {
  const s = String(c || '').toUpperCase().replace(/[^A-Z]/g, '');
  return s.length === 8 ? `${s.slice(0, 4)}-${s.slice(4)}` : '';
};

/** The Mac asks to be connected: it shows user_code and opens /link; it then collects its token. */
export async function deviceStart(req, env) {
  const b = (await body(req, 4096)) || {}, t = now(), device = random(32), code = userCode(), origin = new URL(req.url).origin;
  await env.DB.prepare('DELETE FROM device_codes WHERE expires < ?').bind(t - 3600).run();
  const ip = await clientIp(req);
  if ((await env.DB.prepare('SELECT count(*) n FROM device_codes WHERE ip = ? AND created > ?').bind(ip, t - 3600).first()).n >= 20)
    return fail(429, 'Too many tries. Wait an hour.');
  await env.DB.prepare('INSERT INTO device_codes (hash, user_code, label, created, expires, ip) VALUES (?, ?, ?, ?, ?, ?)')
    .bind(await sha256(device), code, String(b.label || 'Mac').slice(0, 60), t, t + DEVICE_MIN * 60, ip).run();
  return json({device_code: device, user_code: code, verification_uri: `${origin}/link`,
    verification_uri_complete: `${origin}/link`, expires_in: DEVICE_MIN * 60, interval: 5});
}

export async function deviceToken(req, env) {
  const b = (await body(req, 4096)) || {}, device = String(b.device_code || ''), t = now();
  if (!/^[A-Za-z0-9_-]{40,64}$/.test(device)) return fail(400, 'expired');
  const hash = await sha256(device);
  const row = await env.DB.prepare('SELECT user_id, label, expires, polled FROM device_codes WHERE hash = ?').bind(hash).first();
  if (!row || row.expires < t) return fail(400, 'expired');
  if (row.polled && t - row.polled < 4) return fail(400, 'slow_down');
  await env.DB.prepare('UPDATE device_codes SET polled = ? WHERE hash = ?').bind(t, hash).run();
  if (!row.user_id) return fail(400, 'pending');
  const got = await env.DB.prepare('DELETE FROM device_codes WHERE hash = ? AND user_id IS NOT NULL RETURNING user_id, label').bind(hash).first();
  if (!got) return fail(400, 'expired');
  return json({token: await newSession(env, got.user_id, 'mac', got.label)});
}

/** The Mac waiting to be connected that this browser may approve with one tap: a code asked for from this same
 * network (the same address, a home's IPv6 /64) in the last 10 minutes and not yet used. With ?code= (the Mac opened
 * this page itself) only that code; without one, the only such code (two or more: none, it's typed). A code from
 * anywhere else is typed, never filled in from a link: a link someone sends can't connect their computer to your
 * account. {code, label} or null. */
async function nearby(req, env) {
  const asked = normCode(new URL(req.url).searchParams.get('code')), ip = await clientIp(req);
  const {results} = await env.DB.prepare(`SELECT user_code, label FROM device_codes WHERE ip = ? AND user_id IS NULL
      AND expires > ? ORDER BY created DESC LIMIT 3`).bind(ip, now()).all();
  const mine = asked ? results.filter(r => r.user_code === asked) : results;
  return mine.length === 1 ? {code: mine[0].user_code, label: mine[0].label || 'Mac'} : null;
}

/** The administrator's unanswered Forgot your password? asks (the bell's, password.js forgot): the account and its line. */
async function forgotAsks(env, admin) {
  // (answered: its link sent (inbox.js ANSWERED); only read (the bell tapped, Mark all read) still waits here)
  const {results} = await env.DB.prepare(`SELECT text, ref FROM inbox WHERE user_id = ? AND kind = 'forgot'
    AND instr(ref, '${ANSWERED}') = 0 ORDER BY id DESC LIMIT 20`).bind(admin.id).all();
  const seen = new Set();
  return results.map(r => ({id: String(r.ref || '').split(':')[0], text: r.text}))
    .filter(r => /^[0-9a-f]{32}$/.test(r.id) && !seen.has(r.id) && seen.add(r.id));
}

// Only a signed-in browser connects a Mac (a Mac's own token never approves another).
// joins: the administrator's waiting requests to join (signup.js), each with Approve and Decline; else null.
export async function linkPage(req, env, user, joins = null) {
  if (!user || user.kind !== 'web') {
    const asked = normCode(new URL(req.url).searchParams.get('code'));  // (kept through sign-in: safeNext allows it)
    return new Response(null, {status: 302, headers: {Location: '/signin?next=' + encodeURIComponent(asked ? `/link?code=${asked}` : '/link')}});
  }
  const near = await nearby(req, env);
  const m = await meter(env, user.id);  // (this month's cost against its limit, and its one button: Ask for more)
  const asks = isAdmin(env, user) ? await openAsks(env) : null;  // (the administrator: the requests, each with its answer)
  const forgot = asks ? await forgotAsks(env, user) : [];  // (and who forgot their password, each with its new link)
  const name = await nameOf(env, user.id), devs = await deviceRows(env, user), pw = await hasPw(env, user.id);
  return page(near ? 'Connect your Mac' : 'Your account', `${near ? `<form method="post" action="/link" class="near">
    <input type="hidden" name="code" value="${esc(near.code)}"><p>Connect <b>${esc(near.label)}</b> to your account?</p>
    <button>Connect this Mac</button><p class="small">Code ${esc(near.code)}</p></form>` : ''}<div class="me"><span class="av" id="av" aria-hidden="true">${esc(initial(name))}</span>
    <form class="row" id="nameF"><input id="name" maxlength="${NAME_MAX}" autocomplete="name" value="${esc(name)}"
      placeholder="Your name" aria-label="Name" required><button id="save" disabled>Save</button></form></div>
    ${user.email ? `<p class="small">${esc(user.email)}</p>` : ''}
    <p class="${m.warn ? 'warn' : 'small'}" id="cost">${esc(meterWords(m))}</p>
    ${m.unlimited ? '' : `<button class="btn" id="ask" type="button"${m.asked ? ' disabled' : ''}>${m.asked ? ASKED : 'Ask for more'}</button>`}
    ${asks ? asks.map(a => `<p class="small"><span>${esc(a.line)}</span>
      <button class="btn" type="button" data-give="${esc(a.id)}">Give $5 more</button></p>`).join('') : ''}
    ${forgot.length ? `<h2>Forgot their password</h2>${forgot.map(f => `<div class="dev"><span>${esc(f.text)}</span>
      <button class="sm" type="button" data-reset="${esc(f.id)}">Send new sign-in link</button></div>`).join('')}` : ''}
    ${joins && joins.length ? `<h2>Asking to join</h2>${joins.map(j => `<div class="dev"><span>${esc(j.name)}
      <span class="small">${esc(j.email)}${j.existing ? ' · existing account' : ''}</span></span><button class="sm" type="button" data-join="approve" data-id="${esc(j.id)}">Approve</button>
      <button class="sm q" type="button" data-join="decline" data-id="${esc(j.id)}">Decline</button></div>`).join('')}` : ''}
    <p><a href="/m/">Open your songs</a></p>
    <button class="btn" id="invite" type="button">Invite a friend</button>
    <h2>Connect a Mac</h2><p class="small">In The Crate on your Mac: Options, Cloud, Connect. It shows a code. No Crate on it yet? <a href="/get">${getIt(await released(env))}</a></p>
    <form method="post" action="/link"><label>Type the code The Crate shows on your Mac<br>
    <input name="code" autocomplete="off" autocapitalize="characters" placeholder="ABCD-EFGH" required></label>
    <button>Connect this Mac</button></form>
    <p class="small">Only connect a Mac you're using right now. Someone who sends you a code is asking for your music.</p>
    <h2>Sign in your phone</h2><form method="post" action="/auth/code/new"><button class="btn">Show a code for my phone</button></form>
    <h2>${pw ? 'Change password' : 'Set a password'}</h2><form id="pwF">
    ${pw ? `<label>Current password<br><input type="password" id="pwCur" maxlength="${PW_MAX}" autocomplete="current-password" required></label>` : ''}
    <label>New password<br><input type="password" id="pwNew" minlength="${PW_MIN}" maxlength="${PW_MAX}" autocomplete="new-password" required></label>
    <button id="pwGo">Save password</button></form>
    <h2>Devices</h2>${devs.map(d => `<div class="dev"><span>${esc(d.label)}</span>
      <span class="small">${d.here ? 'This device' : esc(ago(d.seen || d.created))}</span>${d.here ? '' :
      `<button class="x" type="button" data-rev="${esc(d.id)}" aria-label="Sign out ${esc(d.label)}">×</button>`}</div>`).join('')}
    <button class="btn" id="out" type="button">Sign out</button>
    <script>
    const post = (u, b) => fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b || {})})
      .then(r => r.json()).catch(() => ({}));
    const $ = id => document.getElementById(id), ni = $('name'), sv = $('save');
    let was = ni.value;
    ni.oninput = () => { sv.textContent = 'Save'; sv.disabled = !ni.value.trim() || ni.value.trim() === was; };
    $('nameF').onsubmit = async e => {
      e.preventDefault(); sv.disabled = true; sv.textContent = 'Saving…';
      const r = await post('/api/account/name', {name: ni.value});
      if (r.ok) { was = ni.value = r.name; sv.textContent = 'Saved'; $('av').textContent = [...r.name][0].toUpperCase(); }
      else { sv.textContent = 'Try again'; sv.disabled = false; }
    };
    $('pwF').onsubmit = async e => {
      e.preventDefault(); const g = $('pwGo'), c = $('pwCur'); g.disabled = true; g.textContent = 'Saving…';
      const r = await post('/api/account/password', {current: c ? c.value : '', password: $('pwNew').value});
      g.disabled = false; g.textContent = r.ok ? 'Saved' : (r.error || 'Try again');
      if (r.ok) { $('pwNew').value = ''; if (c) c.value = ''; }
    };
    $('invite').onclick = async () => {  // (the front page's link: they ask there, and wait for the administrator's Approve)
      const b = $('invite'), l = location.origin + '/';
      if (navigator.share && navigator.maxTouchPoints > 1) try { await navigator.share({url: l}); return; } catch (e) { if (e.name === 'AbortError') return; }  // (closed: nothing)
      let ok = false; try { await navigator.clipboard.writeText(l); ok = true; } catch (e) {}
      b.textContent = ok ? 'Copied' : l; clearTimeout(b.t); if (ok) b.t = setTimeout(() => { b.textContent = 'Invite a friend'; }, 3000);
    };
    if ($('ask')) $('ask').onclick = async e => {  // (none for the administrator: no limit to ask past)
      const b = e.target, r = await post('/api/ask');
      if (r.ok) { b.textContent = r.text; b.disabled = true; }
    };
    for (const b of document.querySelectorAll('[data-give]')) b.onclick = async () => {
      const r = await post('/api/admin/give', {id: b.dataset.give});
      b.parentNode.textContent = r.ok ? 'Given: $' + r.cap + ' a month now.' : (r.error || 'Try again.');
    };
    // (Approve lets them in: they sign in on the usual page; emailed too, with a mail service)
    for (const b of document.querySelectorAll('[data-join]')) b.onclick = async () => {
      const row = b.parentNode; for (const x of row.querySelectorAll('button')) x.disabled = true;
      const r = await post('/api/admin/request', {op: b.dataset.join, id: b.dataset.id});
      if (!r.ok) { row.firstChild.textContent = r.error || 'Try again.'; for (const x of row.querySelectorAll('button')) x.disabled = false; return; }
      if (b.dataset.join === 'decline') return row.remove();
      row.textContent = r.name + (r.existing ? ' · has an account' : ' · let in') + (r.mailed ? ' · emailed' : '');
    };
    // (a one-time link to set a new password: emailed with a mail service, else shown here to send by hand)
    for (const b of document.querySelectorAll('[data-reset]')) b.onclick = async () => {
      b.disabled = true; const r = await post('/api/admin/reset', {id: b.dataset.reset, ask: true}), row = b.parentNode;
      if (r.error === 'Already answered.') { b.textContent = 'Sent'; return; }  // (answered elsewhere meanwhile: stays off)
      if (!r.ok) { b.disabled = false; b.textContent = r.error || 'Try again'; return; }
      if (r.mailed) { row.firstChild.textContent += ' · emailed'; return b.remove(); }
      const i = document.createElement('input'); i.readOnly = true; i.value = r.link; i.setAttribute('aria-label', 'Sign-in link'); i.style.cssText = 'margin:0;flex:1;min-width:0';
      b.textContent = 'Copy'; b.disabled = false;
      b.onclick = () => { i.select(); navigator.clipboard && navigator.clipboard.writeText(i.value); b.textContent = 'Copied'; };
      row.insertBefore(i, b);
    };
    for (const b of document.querySelectorAll('[data-rev]')) b.onclick = async () => {
      b.disabled = true;
      if ((await post('/api/devices/revoke', {id: b.dataset.rev})).ok) b.parentNode.remove(); else b.disabled = false;
    };
    $('out').onclick = async () => {  // (only once the cloud has ended this session: no signal, it stays and says so)
      const b = $('out'); b.disabled = true;
      if ((await post('/auth/signout')).ok) location.href = '/signin'; else { b.disabled = false; b.textContent = 'Try again'; }
    };
    </script>`);
}

const initial = name => ([...String(name || '')][0] || '?').toUpperCase();
const ago = t => { const s = now() - (t || 0); return s < 3600 ? Math.max(1, Math.round(s / 60)) + 'm ago' :
  s < 86400 ? Math.round(s / 3600) + 'h ago' : Math.round(s / 86400) + 'd ago'; };

export async function linkAllow(req, env, user) {
  if (!user || user.kind !== 'web') return page('Connect a Mac', '<p>Sign in first.</p>', 401);
  const t = now();
  const tries = await env.DB.prepare("SELECT count(*) n FROM email_tokens WHERE email = ? AND created > ?").bind(`link-fail:${user.id}`, t - 3600).first();
  if (tries.n >= 10) return page('Connect a Mac', '<p>Too many wrong codes. Try again in an hour.</p>', 429);
  const b = (await body(req, 4096)) || {}, code = normCode(b.code);
  const ok = code && (await env.DB.prepare('UPDATE device_codes SET user_id = ? WHERE user_code = ? AND user_id IS NULL AND expires > ?')
    .bind(user.id, code, t).run()).meta.changes === 1;
  if (!ok) {
    // (a wrong code counts against this account: ten an hour)
    await env.DB.prepare('INSERT INTO email_tokens (hash, email, created, expires, used) VALUES (?, ?, ?, ?, 1)')
      .bind(await sha256(random(16)), `link-fail:${user.id}`, t, t + 3600).run();
    return page('Connect a Mac', '<p>That code isn\'t right or has run out. Check the Mac and try again.</p><p><a href="/link">Back</a></p>', 400);
  }
  return page('Mac connected', '<p>Your Mac is connected. You can go back to it now.</p>');
}

/** This account's own signed-in devices, the most recently used first: {id (its session's first 16 hex), kind, label,
 * created, seen, here (this one)}. */
async function deviceRows(env, user) {
  const {results} = await env.DB.prepare(`SELECT hash, kind, label, created, seen FROM sessions WHERE user_id = ? AND expires > ?
      ORDER BY coalesce(seen, created) DESC LIMIT 100`).bind(user.id, now()).all();
  return results.map(r => ({id: r.hash.slice(0, 16), kind: r.kind, label: deviceLabel(r), created: r.created,
    seen: r.seen, here: r.hash === user.hash}));
}

export async function devices(env, user) {
  return json({devices: await deviceRows(env, user)});
}

export async function deviceRevoke(req, env, user) {
  const b = (await body(req, 4096)) || {}, id = String(b.id || '');
  if (!/^[0-9a-f]{16}$/.test(id)) return fail(400, 'bad id');
  const r = await env.DB.prepare('DELETE FROM sessions WHERE user_id = ? AND substr(hash, 1, 16) = ?').bind(user.id, id).run();
  return r.meta.changes ? json({ok: true}) : fail(404, 'That device is signed out already.');
}

// ---- pages ---------------------------------------------------------------------------------------------------------

export function signinPage(req, env) {
  const next = safeNext(new URL(req.url).searchParams.get('next')), on = providers(env), n = encodeURIComponent(next);
  const btn = {apple: 'Continue with Apple', google: 'Continue with Google'};
  const mail = mailOn(env) ? `<p class="or">or</p><form method="post" action="/auth/email"><input type="hidden" name="next" value="${esc(next)}">
    <label>Email<br><input type="email" name="email" autocomplete="email" required></label>
    <button>Email me a sign-in link</button></form>` : '';
  return page('Sign in', `${pwForm(next)}${forgotLine}${signupLine}
    <details class="more"><summary>Other ways</summary>
    ${on.map(p => `<a class="btn" href="/auth/${p}?next=${n}">${btn[p]}</a>`).join('')}
    <form method="post" action="/auth/code"><input type="hidden" name="next" value="${esc(next)}">
    <label>A code from The Crate on your Mac (Sign in your phone)<br>
    <input name="code" autocomplete="one-time-code" autocapitalize="characters" placeholder="ABCD-EFGH" required></label>
    <button>Sign in with the code</button></form>${mail}</details>
    <script>{const m=/[#&]email=([^&]*)/.exec(location.hash),f=document.querySelector('input[type=email]');
    if(m&&f){f.value=decodeURIComponent(m[1]).slice(0,254);f.form.scrollIntoView({block:'center'})}}</script>`);
}

export function page(title, inner, status = 200, headers = {}, head = '') {
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)} · The Crate</title>
<link rel="icon" href="/icon.svg">${head}<style>
:root{color-scheme:dark;--bg:#0c0c12;--fg:#f0eef8;--mut:#a4a2b6;--card:#15151d;--line:#282834;--acc:#c8102e;--link:#ff4d6a}
.brand{display:flex;align-items:center;gap:.75rem;margin:0 0 1.5rem}.brand img{width:2.75rem;height:2.75rem;flex:none}
.brand b{font-size:1.75rem;letter-spacing:-.02em}.brand b span{color:var(--acc)}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.45 -apple-system,system-ui,sans-serif}
main{max-width:380px;margin:12vh auto;padding:0 16px}h1{font-size:20px;margin:0 0 16px}
.btn,button{display:block;width:100%;box-sizing:border-box;padding:12px;margin:8px 0;border-radius:10px;border:1px solid var(--line);
background:var(--card);color:var(--fg);font:inherit;text-align:center;text-decoration:none;cursor:pointer}
button,.btn.go{background:var(--acc);color:#fff;border:0}input{width:100%;box-sizing:border-box;padding:11px;border-radius:10px;
border:1px solid var(--line);background:var(--card);color:var(--fg);font:inherit;font-size:16px;margin-top:4px}
label{display:block;margin:12px 0 4px;color:var(--mut);font-size:14px}.or{text-align:center;color:var(--mut)}
.small{color:var(--mut);font-size:13px}.warn{color:var(--link);font-size:14px}a{color:var(--link)}h2{font-size:17px;margin:26px 0 4px}
.code{font:600 30px/1.2 ui-monospace,Menlo,monospace;letter-spacing:2px;text-align:center;margin:18px 0}
button:disabled{opacity:.55;cursor:default}.near{margin:0 0 1.5rem}.near p{margin:0 0 .5rem}.me{display:flex;gap:.75rem;align-items:center}
.av{flex:none;width:2.5rem;height:2.5rem;border-radius:50%;background:var(--acc);color:#fff;display:grid;place-items:center;font-weight:600;font-size:1.1rem}
.more{margin:1.5rem 0 0}.more summary{color:var(--mut);font-size:14px;cursor:pointer}
.row{display:flex;gap:.5rem;align-items:center;flex:1;min-width:0;margin:0}.row input{margin:0;min-width:0}.row button{width:auto;margin:0;padding:.7rem .9rem;flex:none}
.dev{display:flex;gap:.5rem;align-items:center;padding:.4rem 0;border-top:1px solid var(--line)}
.dev span:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button.sm{width:auto;margin:0;padding:.45rem .8rem;flex:none}button.q{background:none;color:var(--mut);border:1px solid var(--line)}
button.x{width:auto;margin:0;padding:.1rem .5rem;background:none;color:var(--mut);font-size:1.2rem;line-height:1}</style></head>
<body><main><div class="brand"><img src="/icon.svg" alt=""><b>The <span>Crate</span></b></div><h1>${esc(title)}</h1>${inner}</main></body></html>`,
  {status, headers: {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', ...headers}});
}
