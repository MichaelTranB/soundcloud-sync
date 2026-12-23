// A local Workers runtime (Miniflare, from wrangler) with an in-memory D1 and R2, and fake Google/Apple/mail.
import {Miniflare, convertV4MiniflareOptions} from 'miniflare';
import {readFileSync, readdirSync} from 'node:fs';
import {webcrypto as crypto} from 'node:crypto';
import {buildSync} from 'esbuild';

const root = new URL('../', import.meta.url).pathname;
const b64u = b => Buffer.from(b).toString('base64url');

let built;
/** One file, as wrangler would bundle it at deploy. */
function bundle() {
  built ??= buildSync({entryPoints: [root + 'src/index.js'], bundle: true, format: 'esm', write: false, platform: 'neutral'})
    .outputFiles[0].text;
  return built;
}

export async function start(vars = {}) {
  const idp = {keys: await crypto.subtle.generateKey({name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048,
    publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256'}, true, ['sign', 'verify']), claims: null, calls: []};
  idp.jwk = {...(await crypto.subtle.exportKey('jwk', idp.keys.publicKey)), kid: 'k1', alg: 'RS256', use: 'sig'};
  idp.token = async (claims, kid = 'k1', key = idp.keys.privateKey) => {
    const h = b64u(JSON.stringify({alg: 'RS256', kid})), p = b64u(JSON.stringify(claims));
    const s = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', key, Buffer.from(`${h}.${p}`));
    return `${h}.${p}.${b64u(s)}`;
  };
  const mf = new Miniflare(convertV4MiniflareOptions({
    modules: true, script: bundle(), compatibilityDate: '2026-11-01',
    d1Databases: ['DB'], r2Buckets: ['BUCKET'],
    bindings: {DEV: '1', SESSION_KEY: 's'.repeat(40), MEDIA_KEY: 'm'.repeat(40), GOOGLE_CLIENT_ID: 'gid',
      GOOGLE_CLIENT_SECRET: 'gsecret', INVITE_ONLY: '0', ...vars},
    outboundService: async req => {
      const u = new URL(req.url);
      idp.calls.push(u.href);
      if (u.href === 'https://www.googleapis.com/oauth2/v3/certs') return Response.json({keys: [idp.jwk]});
      if (u.href === 'https://oauth2.googleapis.com/token') {
        idp.form = Object.fromEntries(new URLSearchParams(await req.text()));
        return idp.claims ? Response.json({id_token: await idp.token(idp.claims)}) : new Response('no', {status: 400});
      }
      if (u.pathname.endsWith('/TheCrate.dmg') && req.method === 'HEAD') {  // (release.js: idp.release true, a release
        // has it: off to the file store; 'empty', a release without it: to its own link, a 404, as GitHub does)
        idp.heads = (idp.heads || 0) + 1;
        if (idp.release === 'empty' && u.pathname.includes('/latest/'))
          return new Response(null, {status: 302, headers: {Location: '/MichaelTranB/soundcloud-sync/releases/download/v9/TheCrate.dmg'}});
        return idp.release === true ? new Response(null, {status: 302, headers: {Location: 'https://release-assets.example/TheCrate.dmg'}})
          : new Response('Not Found', {status: 404});
      }
      return new Response('blocked in tests', {status: 599});
    },
  }));
  const db = await mf.getD1Database('DB');
  for (const file of readdirSync(root + 'migrations').filter(n => n.endsWith('.sql')).sort()) {
    const sql = readFileSync(root + 'migrations/' + file, 'utf8').replace(/--.*$/gm, '');
    // (a trigger's body holds its own statements: CREATE TRIGGER ... END is one)
    const sts = sql.match(/\s*CREATE TRIGGER[\s\S]*?\bEND\s*;|[^;]+/g) || [];
    for (const st of sts.map(s => s.trim().replace(/;$/, '')).filter(Boolean)) await db.prepare(st).run();
  }
  return {mf, db, idp, bucket: await mf.getR2Bucket('BUCKET'), client: () => client(mf), stop: () => mf.dispose()};
}

const ORIGIN = 'https://crate.test';

/** A browser: keeps its cookies, sends Origin like one. */
export function client(mf) {
  const jar = {};
  const c = async (path, {method = 'GET', json, form, headers = {}, raw, redirect = 'manual'} = {}) => {
    const h = {...headers};
    if (!('Origin' in h) && method !== 'GET') h.Origin = ORIGIN;
    const ck = Object.entries(jar).map(([k, v]) => `${k}=${v}`).join('; ');
    if (ck) h.Cookie = ck;
    let body = raw;
    if (json !== undefined) { body = JSON.stringify(json); h['Content-Type'] = 'application/json'; }
    if (form) { body = new URLSearchParams(form).toString(); h['Content-Type'] = 'application/x-www-form-urlencoded'; }
    const r = await mf.dispatchFetch(ORIGIN + path, {method, headers: h, body, redirect, ...(body instanceof ReadableStream ? {duplex: 'half'} : {})});
    for (const line of r.headers.getSetCookie()) {
      const [kv, ...attrs] = line.split(';'), i = kv.indexOf('=');
      const name = kv.slice(0, i).trim(), val = kv.slice(i + 1).trim();
      if (/max-age=0/i.test(attrs.join(';'))) delete jar[name]; else jar[name] = val;
    }
    r.data = (r.headers.get('Content-Type') || '').includes('json') ? await r.json() : await r.text();
    return r;
  };
  c.jar = jar;
  return c;
}

/** Signs a new browser in by email (the link from the dev outbox). */
export async function signIn(env, email) {
  const c = env.client();
  await c('/auth/email', {method: 'POST', form: {email, next: '/m/'}});
  const {link} = await env.db.prepare('SELECT link FROM outbox WHERE email = ? ORDER BY id DESC LIMIT 1').bind(email).first();
  const r = await c('/auth/link', {method: 'POST', form: {t: new URL(link).searchParams.get('t')}});
  if (r.status !== 303) throw new Error('sign-in failed ' + r.status);
  return c;
}

/** Connects a Mac for a signed-in browser: returns a fetch with its bearer token. */
export async function connectMac(env, web) {
  const mac = env.client();
  const d = (await mac('/auth/device', {method: 'POST', json: {label: 'Test Mac'}, headers: {Origin: undefined}})).data;
  await web('/link', {method: 'POST', form: {code: d.user_code}});
  const tok = (await mac('/auth/device/token', {method: 'POST', json: {device_code: d.device_code}})).data.token;
  if (!tok) throw new Error('no token');
  return (path, o = {}) => mac(path, {...o, headers: {Authorization: `Bearer ${tok}`, ...(o.headers || {})}});
}

export const sha = async data => Buffer.from(await crypto.subtle.digest('SHA-256', Buffer.from(data))).toString('hex');
