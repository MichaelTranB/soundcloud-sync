// Small shared pieces: random ids, hashes, signatures, responses, cookies.

const enc = new TextEncoder();

export const now = () => Math.floor(Date.now() / 1000);

export function b64url(bytes) {
  let s = '';
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function unb64url(s) {
  const t = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4));
  return Uint8Array.from(t, c => c.charCodeAt(0));
}

export const random = (n = 32) => b64url(crypto.getRandomValues(new Uint8Array(n)));
export const hex = bytes => [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('');
export const newId = () => hex(crypto.getRandomValues(new Uint8Array(16)));

export async function sha256(data) {
  return hex(await crypto.subtle.digest('SHA-256', typeof data === 'string' ? enc.encode(data) : data));
}

async function hmacKey(secret) {
  if (!secret || secret.length < 32) throw new Error('a signing secret of 32+ characters is needed');
  return crypto.subtle.importKey('raw', enc.encode(secret), {name: 'HMAC', hash: 'SHA-256'}, false, ['sign', 'verify']);
}

export async function sign(secret, text) {
  return b64url(await crypto.subtle.sign('HMAC', await hmacKey(secret), enc.encode(text)));
}

export async function verify(secret, text, sig) {
  try {
    return await crypto.subtle.verify('HMAC', await hmacKey(secret), unb64url(sig), enc.encode(text));
  } catch {
    return false;
  }
}

/** Constant-time compare of two strings. */
export function equal(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {status, headers: {'Content-Type': 'application/json',
    'Cache-Control': 'no-store', ...headers}});
}

export const fail = (status, error) => json({error}, status);

export function cookies(req) {
  const out = {};
  for (const part of (req.headers.get('Cookie') || '').split(';')) {
    const i = part.indexOf('=');
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  }
  return out;
}

/** A __Host- cookie: Secure, Path=/, no Domain. sameSite 'None' only for Apple's cross-site form post back. */
export function cookie(name, value, maxAge, sameSite = 'Lax') {
  return `__Host-${name}=${value}; Path=/; HttpOnly; Secure; SameSite=${sameSite}; Max-Age=${maxAge}`;
}

export const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

/** A body read with a size cap (null when larger or not JSON). */
export async function body(req, max = 1 << 20) {
  const text = await raw(req, max);
  return text === null ? null : parseBody(req, text);
}

/** The body as text, never held past `max` bytes (null when larger). */
export async function raw(req, max = 1 << 20) {
  const n = Number(req.headers.get('Content-Length') || 0);
  if (n > max) return null;
  if (!req.body) return '';
  // (read with a running count: a body sent without its length is never held whole past the limit)
  const reader = req.body.getReader(), parts = [];
  let got = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    got += value.byteLength;
    if (got > max) { await reader.cancel().catch(() => {}); return null; }
    parts.push(value);
  }
  const buf = new Uint8Array(got);
  let at = 0;
  for (const p of parts) { buf.set(p, at); at += p.byteLength; }
  return new TextDecoder().decode(buf);
}

function parseBody(req, text) {
  const type = req.headers.get('Content-Type') || '';
  if (type.startsWith('application/x-www-form-urlencoded')) return Object.fromEntries(new URLSearchParams(text));
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
