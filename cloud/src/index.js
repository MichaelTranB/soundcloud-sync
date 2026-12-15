// The Crate cloud: one Worker. The phone page and its API (cookie), the Mac's API (bearer token), sign-in, files.
import * as auth from './auth.js';
import * as lib from './library.js';
import {serve} from './media.js';
import * as billing from './billing.js';
import {allows} from './plans.js';
import {json, fail, cookie} from './util.js';

const CSP = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; " +
  "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://checkout.stripe.com https://billing.stripe.com; object-src 'none'";

function secure(res) {
  const r = new Response(res.body, res);
  r.headers.set('Content-Security-Policy', CSP);
  r.headers.set('X-Content-Type-Options', 'nosniff');
  r.headers.set('Referrer-Policy', 'same-origin');  // (no-referrer makes Chrome send Origin: null on our own forms)
  r.headers.set('Strict-Transport-Security', 'max-age=31536000; includeSubDomains');
  r.headers.set('Cross-Origin-Opener-Policy', 'same-origin');
  r.headers.set('Cross-Origin-Resource-Policy', 'same-origin');
  return r;
}

/** A browser request from another site (only Apple's own sign-in posts back cross-site, and it carries its state). */
function foreign(req) {
  const origin = req.headers.get('Origin'), site = req.headers.get('Sec-Fetch-Site');
  if (origin && origin !== new URL(req.url).origin) return true;
  return !!site && site !== 'same-origin' && site !== 'none';
}

async function route(req, env) {
  const url = new URL(req.url), path = url.pathname, m = req.method, f = url.searchParams.get('f') || '';
  if (!env.SESSION_KEY || !env.MEDIA_KEY) return fail(500, 'not set up');
  if (url.protocol !== 'https:' && env.DEV !== '1') return fail(400, 'https only');

  // sign-in
  if (path === '/signin' && m === 'GET') return auth.signinPage(req, env);
  if (path === '/auth/apple/callback' && m === 'POST') return auth.oidcBack(req, env, 'apple');
  if (path === '/auth/device' && m === 'POST') return auth.deviceStart(req, env);
  if (path === '/auth/device/token' && m === 'POST') return auth.deviceToken(req, env);
  if (path.startsWith('/api/mac/')) return mac(req, env, path, m);
  if (path.startsWith('/media/') && m === 'GET') return serve(req, env);
  if (path === '/stripe/webhook' && m === 'POST') return billing.webhook(req, env);  // Stripe's signature, no cookie
  if (path === '/' && m === 'GET') return billing.landing(env);
  if ((m === 'POST' || m === 'DELETE' || m === 'PUT') && foreign(req)) return fail(403, 'wrong origin');
  if (path === '/auth/email' && m === 'POST') return auth.emailStart(req, env);
  if (path === '/auth/link' && m === 'GET') return auth.emailLinkPage(req, env);
  if (path === '/auth/link' && m === 'POST') return auth.emailLinkUse(req, env);
  const o = path.match(/^\/auth\/(google|apple)(\/callback)?$/);
  if (o && m === 'GET') return o[2] ? auth.oidcBack(req, env, o[1]) : auth.oidcStart(req, env, o[1]);
  if (path === '/auth/signout' && m === 'POST') return auth.signOut(req, env);

  // the phone (and any browser) signed in with its cookie
  const web = ['/link', '/account', '/billing/checkout', '/billing/portal', '/crew/add', '/crew/remove', '/m/aac', '/play', '/art', '/m/art'].includes(path) || path.startsWith('/m/api/') || path.startsWith('/api/');
  if (!web) return env.ASSETS ? env.ASSETS.fetch(req) : fail(404, 'not found');
  // (/link and /account are pages people arrive at from elsewhere: back from Stripe, from a sign-in; both only show)
  if (m === 'GET' && path !== '/link' && path !== '/account' && foreign(req)) return fail(403, 'wrong origin');
  const user = await auth.who(req, env);
  if (path === '/link') return m === 'POST' ? auth.linkAllow(req, env, user) : auth.linkPage(req, env, user);
  if (path === '/account' && m === 'GET') return user && user.kind === 'web' ? billing.account(req, env, user) :
    new Response(null, {status: 303, headers: {Location: '/signin?next=/account'}});
  if (!user || user.kind !== 'web') return fail(401, 'Sign in again.');
  if ((path.startsWith('/m/api/') || ['/m/aac', '/play', '/art', '/m/art'].includes(path)) && !allows(env, user.plan, 'phone'))
    return fail(402, 'The Crate on your phone is part of Pro. Upgrade on your account page.');
  if (m === 'GET') {
    if (path === '/m/api/songs') return lib.songs(env, user);
    if (path === '/m/api/pack') {
      if (url.searchParams.get('take') === '1' && !allows(env, user.plan, 'offline'))
        return fail(402, 'Taking songs along is part of Pro. Upgrade on your account page.');
      return lib.pack(env, user, f);
    }
    if (path === '/m/aac' || path === '/play') return lib.media(req, env, user, f, 'aac');
    if (path === '/art' || path === '/m/art') return lib.media(req, env, user, f, 'cover');
    if (path === '/api/me') return json({email: user.email, plan: user.plan, bytes: user.bytes_used,
      offline: allows(env, user.plan, 'offline')});
    if (path === '/api/devices') return auth.devices(env, user);
  } else if (m === 'POST') {
    if (path === '/m/api/sync') return lib.sync(req, env, user);
    if (path === '/m/api/undo') return lib.undoOrSwap(req, env, user, false);
    if (path === '/m/api/swap') return lib.undoOrSwap(req, env, user, true);
    if (path === '/m/api/review') return lib.review(req, env, user);
    if (path === '/api/devices/revoke') return auth.deviceRevoke(req, env, user);
    if (path === '/billing/checkout') return billing.checkout(req, env, user);
    if (path === '/billing/portal') return billing.portal(req, env, user);
    if (path === '/crew/add' || path === '/crew/remove') return billing.crew(req, env, user, path === '/crew/add');
    if (path === '/api/account/delete') {
      try { await billing.cancelAll(env, user); } catch (err) {
        console.error('PROBLEM billing: could not end the plan before deleting', err);
        return fail(502, 'Couldn\'t end your plan with the payment service, so nothing was deleted. Try again.');
      }
      await lib.deleteAccount(env, user);
      return json({ok: true}, 200, {'Set-Cookie': cookie('crate', '', 0)});
    }
  }
  return fail(404, 'not found');
}

async function mac(req, env, path, m) {
  const user = await auth.who(req, env);
  if (!user || user.kind !== 'mac') return fail(401, 'This Mac isn\'t connected. Connect it again from The Crate\'s Options.');
  if (m === 'GET' && path === '/api/mac/state') return lib.macState(env, user);
  if (m === 'GET' && path === '/api/mac/edits') return lib.macEdits(req, env, user);
  if (m === 'PUT' && path === '/api/mac/blob') return lib.blob(req, env, user);
  if (m === 'POST' && path === '/api/mac/songs') return lib.putSongs(req, env, user);
  if (m === 'POST' && path === '/api/mac/remove') return lib.removeSongs(req, env, user);
  if (m === 'POST' && path === '/api/mac/gc') return lib.gc(env, user);
  if (m === 'POST' && path === '/api/mac/fix') return lib.useFix(env, user);
  if (m === 'POST' && path === '/api/mac/signout') return auth.signOut(req, env);
  return fail(404, 'not found');
}

export default {
  async fetch(req, env) {
    let res;
    try {
      res = req.method === 'GET' && new URL(req.url).pathname === '/m' ?
        new Response(null, {status: 302, headers: {Location: '/m/'}}) : await route(req, env);
    } catch (err) {
      console.error('PROBLEM', err && err.stack || err);
      res = fail(500, 'Something went wrong. Try again.');
    }
    return secure(res);
  },
};
