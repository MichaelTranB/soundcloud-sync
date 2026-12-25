// The Crate cloud: one Worker. The phone page and its API (cookie), the Mac's API (bearer token), sign-in, files.
import * as auth from './auth.js';
import * as lib from './library.js';
import {serve} from './media.js';
import {ask, isAdmin, meter, openAsks, Refused, watch} from './spend.js';
import * as admin from './admin.js';
import * as inbox from './inbox.js';
import * as scimport from './scimport.js';
import * as style from './style.js';
import * as profile from './profile.js';
import * as signup from './signup.js';
import * as password from './password.js';
import * as sender from './sender.js';
import * as safe from './safe.js';
import * as mylists from './mylists.js';
import {getPage, getMac, released} from './get.js';
import {json, fail, cookie, esc} from './util.js';

const CSP = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; " +
  "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'";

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

async function route(req, env, ctx) {
  const url = new URL(req.url), path = url.pathname, m = req.method, f = url.searchParams.get('f') || '';
  if (!env.SESSION_KEY || !env.MEDIA_KEY) return fail(500, 'not set up');
  if (url.protocol !== 'https:' && env.DEV !== '1') return fail(400, 'https only');

  // the front page (ask to join) and sign-in
  if (path === '/' && m === 'GET') return signup.home(req, env);
  if (path === '/signin' && m === 'GET') return auth.signinPage(req, env);
  if (path === '/get' && m === 'GET') return getPage(await auth.who(req, env), await released(env));  // (setting it up, once let in: the phone's steps, the Mac's)
  if (path === '/get/mac' && m === 'GET') return getMac(await auth.who(req, env), env, await released(env));  // (Download for Mac: signed in only)
  if (path === '/auth/apple/callback' && m === 'POST') return auth.oidcBack(req, env, 'apple');
  if (path === '/auth/device' && m === 'POST') return auth.deviceStart(req, env);
  if (path === '/auth/device/token' && m === 'POST') return auth.deviceToken(req, env);
  if (path.startsWith('/api/mac/')) return mac(req, env, path, m);
  if (path.startsWith('/media/') && m === 'GET') return serve(req, env);
  if ((m === 'POST' || m === 'DELETE' || m === 'PUT') && foreign(req)) return fail(403, 'wrong origin');
  if (path === '/auth/email' && m === 'POST') return auth.emailStart(req, env, ctx);
  if (path === '/auth/link' && m === 'GET') return auth.emailLinkPage(req, env);
  if (path === '/auth/link' && m === 'POST') return auth.emailLinkUse(req, env);
  const o = path.match(/^\/auth\/(google|apple)(\/callback)?$/);
  if (o && m === 'GET') return o[2] ? auth.oidcBack(req, env, o[1]) : auth.oidcStart(req, env, o[1]);
  if (path === '/auth/signout' && m === 'POST') return auth.signOut(req, env);
  if (path === '/auth/password' && m === 'POST') return password.signIn(req, env);
  if (path === '/reset') return m === 'POST' ? password.resetUse(req, env) : password.resetPage(req, env);
  if (path === '/forgot') return m === 'POST' ? password.forgot(req, env, ctx) : password.forgotPage();
  if (path === '/join' && m === 'GET') return auth.joinPage(req, env);
  if (path === '/join' && m === 'POST') return auth.joinUse(req, env);
  if (path === '/join/ask' && m === 'POST') return signup.ask(req, env);
  if (path === '/join/ask' && m === 'GET') return new Response(null, {status: 302, headers: {Location: '/'}});  // (the Asked page opened again)
  if (path === '/join/wait' && m === 'POST') return password.joinWait(req, env);  // (the Mac that asked, waiting)
  if (path === '/auth/code' && m === 'POST') return auth.codeUse(req, env);
  if (path === '/auth/code/new' && m === 'POST') return auth.codeNew(req, env, await auth.who(req, env));

  // the phone (and any browser) signed in with its cookie
  const web = ['/link', '/m/aac', '/play', '/art', '/m/art'].includes(path) || path.startsWith('/m/api/') || path.startsWith('/api/');
  if (!web) return env.ASSETS ? env.ASSETS.fetch(req) : fail(404, 'not found');
  if (m === 'GET' && path !== '/link' && foreign(req)) return fail(403, 'wrong origin');
  const user = await auth.who(req, env);
  if (path === '/link') return m === 'POST' ? auth.linkAllow(req, env, user) :
    auth.linkPage(req, env, user, isAdmin(env, user) ? await signup.openJoins(env) : null);
  if (!user || user.kind !== 'web') return fail(401, 'Sign in again.');
  if (m === 'GET') {
    if (path === '/m/api/songs') return lib.songs(env, user);
    if (path === '/m/api/pack') return lib.pack(env, user, f, url.searchParams.get('wave') === '0');
    if (path === '/api/dj/playlists') return lib.lists(env, user);
    if (path === '/m/aac' || path === '/play') return lib.media(req, env, user, f, 'aac');
    if (path === '/art' || path === '/m/art') return lib.media(req, env, user, f, 'cover');
    if (path === '/api/me') return json({name: await profile.nameOf(env, user.id), email: user.email, bytes: user.bytes_used, cost: await meter(env, user.id),
      unread: await inbox.unread(env, user.id), mac: await lib.macSeen(env, user), choice: await lib.choiceOf(env, user), ...(isAdmin(env, user) ? {admin: true, asks: await openAsks(env), joins: await signup.openJoins(env)} : {})});
    if (path === '/api/inbox') return inbox.messages(env, user);
    if (path === '/api/style') return style.get(env, user);
    if (path === '/api/admin/styles') return style.exportAll(env, user);
    if (path === '/api/admin/users') return admin.users(env, user);
    if (path === '/api/admin/user') return admin.preview(env, user, url.searchParams.get('id'));
    if (path === '/api/admin/requests') return signup.requests(env, user);
    if (path === '/api/admin/asks') return isAdmin(env, user) ? json({asks: await openAsks(env)}) : fail(403, 'Only the administrator can do that.');
    if (path === '/api/devices') return auth.devices(env, user);
    if (path === '/m/api/sc') return scimport.get(env, user);
    if (path === '/m/api/lists') return mylists.get(env, user, url.searchParams.get('v'));  // (your own playlists: read and changed with the Mac off)
    if (path === '/m/api/safe') return safe.get(env, user);  // (Sync history away from home: the Mac's, as it last told it)
  } else if (m === 'POST') {
    if (path === '/m/api/sync') return lib.sync(req, env, user);
    if (path === '/m/api/undo') return lib.undoOrSwap(req, env, user, false);
    if (path === '/m/api/swap') return lib.undoOrSwap(req, env, user, true);
    if (path === '/m/api/review') return lib.review(req, env, user);
    if (path === '/m/api/lists') return mylists.change(req, env, user);
    if (path === '/m/api/sc') return scimport.add(req, env, user);
    if (path === '/m/api/sc/clear') return scimport.clear(req, env, user);
    if (path === '/m/api/safe') return safe.ask(req, env, user);  // (its Undo, Redo, Undo the rest: kept for the Mac; Cancel)
    if (path === '/api/devices/revoke') return auth.deviceRevoke(req, env, user);
    if (path === '/api/account/name') return profile.setName(req, env, user);
    if (path === '/api/account/password') return password.webSet(req, env, user);
    if (path === '/api/admin/reset') return password.adminReset(req, env, user);
    if (path === '/api/account/songs') return lib.setChoice(req, env, user);
    if (path === '/api/ask') return ask(env, user);
    if (path === '/api/inbox/read') return inbox.read(req, env, user);
    if (path === '/api/admin/give') return admin.act(req, env, user, 'give');
    if (path === '/api/admin/act') return admin.act(req, env, user);
    if (path === '/api/admin/request') return signup.answer(req, env, user);
    if (path === '/api/account/delete') {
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
  if (m === 'POST' && path === '/api/mac/lists') return lib.putLists(req, env, user);
  if (m === 'GET' && path === '/api/mac/mylists') return mylists.macGet(env, user);  // (your own playlists, both ways)
  if (m === 'POST' && path === '/api/mac/mylists') return mylists.macPut(req, env, user);
  if (m === 'POST' && path === '/api/mac/progress') return lib.macProgress(req, env, user);
  if (m === 'POST' && path === '/api/mac/sender') return sender.turn(req, env, user);  // (one Mac sends at a time)
  if (m === 'GET' && path === '/api/mac/sc') return scimport.macAsks(env, user);
  if (m === 'POST' && path === '/api/mac/sc') return scimport.macReport(req, env, user);
  if (m === 'POST' && path === '/api/mac/safe') return safe.macReport(req, env, user);
  if (m === 'GET' && path === '/api/mac/safe') return safe.macWait(env, user);  // (the Mac page: one waiting, with Cancel)
  if (m === 'POST' && path === '/api/mac/safe/claim') return safe.macClaim(req, env, user);
  if (m === 'POST' && path === '/api/mac/safe/cancel') return safe.macCancel(req, env, user);
  if (m === 'POST' && path === '/api/mac/ask') return ask(env, user);
  if (m === 'POST' && path === '/api/mac/admin/give') return admin.act(req, env, user, 'give');
  if (m === 'POST' && path === '/api/mac/admin/act') return admin.act(req, env, user);
  if (m === 'GET' && path === '/api/mac/admin/users') return admin.users(env, user);
  if (m === 'GET' && path === '/api/mac/admin/user') return admin.preview(env, user, new URL(req.url).searchParams.get('id'));
  if (m === 'GET' && path === '/api/mac/admin/requests') return signup.requests(env, user);  // (asking to join: Approve, Decline)
  if (m === 'POST' && path === '/api/mac/admin/request') return signup.answer(req, env, user);
  if (m === 'GET' && path === '/api/mac/inbox') return inbox.messages(env, user);
  if (m === 'GET' && path === '/api/mac/style') return style.get(env, user);
  if (m === 'POST' && path === '/api/mac/style') return style.put(req, env, user);
  if (m === 'POST' && path === '/api/mac/style/share') return style.share(req, env, user);
  if (m === 'POST' && path === '/api/mac/style/unshare') return style.unshare(req, env, user);
  if (m === 'GET' && path === '/api/mac/admin/styles') return style.exportAll(env, user);
  if (m === 'POST' && path === '/api/mac/inbox/read') return inbox.read(req, env, user);
  if (m === 'POST' && path === '/api/mac/signout') return auth.signOut(req, env);
  if (m === 'POST' && path === '/api/mac/code') return auth.macCode(req, env, user);  // (Sign in your phone)
  if (m === 'POST' && path === '/api/mac/password') return password.macSet(req, env, user);
  if (m === 'POST' && path === '/api/mac/admin/reset') return password.adminReset(req, env, user);
  return fail(404, 'not found');
}

// D1's day of reads (or writes) used up: every query fails until midnight UTC, when it starts again (Dec 21: sign-in
// answered "Something went wrong" all day). Said plainly, with when it's back: a page to a browser (a page opened, or
// a form sent: sign in, join, forgot, reset), JSON to the apps and fetch calls (the API, or a JSON body).
const D1_DAY = /exceeded D1's free tier daily|daily row (read|write) limit/i;
const FORM = /application\/x-www-form-urlencoded|multipart\/form-data/i;
export function trouble(req, err) {
  if (!D1_DAY.test(String(err && err.message || err))) return fail(500, 'Something went wrong. Try again.');
  const hours = Math.max(1, Math.ceil((86400 - Date.now() / 1000 % 86400) / 3600));
  const words = `The cloud hit today's limit. It's back in about ${hours} hour${hours === 1 ? '' : 's'}. Songs on your Mac and phone still play.`;
  const headers = {'Retry-After': String(hours * 3600)};
  const url = new URL(req.url), ct = req.headers.get('Content-Type') || '';
  if (!url.pathname.startsWith('/api/') && !/json/i.test(ct) && (/text\/html/.test(req.headers.get('Accept') || '') || FORM.test(ct))) {
    return auth.page('Back soon', `<p>${words}</p><a class="btn go" href="${esc(again(req, url))}">Try again</a>`, 503, headers);
  }
  const res = fail(503, words);
  res.headers.set('Retry-After', headers['Retry-After']);
  return res;
}

// (Try again: the same page; after a form, the page the form was on, never another site's)
function again(req, url) {
  if (req.method === 'GET') return url.pathname + url.search;
  try {
    const r = new URL(req.headers.get('Referer') || '');
    if (r.origin === url.origin) return r.pathname + r.search;
  } catch (_) { /* (no Referer, or not a URL) */ }
  return '/signin';
}

export default {
  async fetch(req, env, ctx) {
    let res;
    try {
      res = req.method === 'GET' && new URL(req.url).pathname === '/m' ?
        new Response(null, {status: 302, headers: {Location: '/m/'}}) : await route(req, env, ctx);
    } catch (err) {
      if (err instanceof Refused) return secure(err.response);  // (over the R2 budget: no R2 call was made)
      console.error('PROBLEM', err && err.stack || err);
      res = trouble(req, err);
    }
    return secure(res);
  },
  // every 5 minutes (wrangler.toml [triggers]): the spending watch, apart from the request paths (spend.js)
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(watch(env).catch(err => { console.error('PROBLEM spending watch', err && err.stack || err); throw err; }));
  },
};
