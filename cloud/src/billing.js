// Plans and payment through Stripe: Checkout to start a plan, the Customer Portal to change or cancel it, and
// Stripe's signed webhooks to set the plan. Stripe is the record: every event re-reads the customer's subscriptions.
// Sold: plans by subscription, a plan for life (founders: the first `cap` only) and one-off runs (plans.js OFFERS).
// users.plan is worked out by `recompute` from Stripe's subscriptions, paid one-time purchases and a Crew seat.
// Only test keys work unless STRIPE_LIVE is "1" (that switch, and the live keys, are the owner's step).
import {json, fail, now, esc, equal, raw} from './util.js';
import {plans, plan, offers, better, FEATURES, FREE_LINE} from './plans.js';
import {page} from './auth.js';

const API = 'https://api.stripe.com/v1/';
const VERSION = '2026-11-18.endive';
const TOLERANCE = 300;  // seconds a webhook's signature stays good
const PAID = new Set(['active', 'trialing', 'past_due']);  // past_due: Stripe is still retrying the card
const SYNC = new Set(['checkout.session.completed', 'checkout.session.async_payment_succeeded',
  'checkout.session.async_payment_failed', 'customer.subscription.created', 'customer.subscription.updated',
  'customer.subscription.deleted', 'customer.subscription.paused', 'customer.subscription.resumed',
  'invoice.paid', 'invoice.payment_failed', 'checkout.session.expired', 'charge.refunded', 'charge.dispute.closed']);
const ALERT = new Set(['charge.dispute.created', 'charge.dispute.closed', 'charge.refunded', 'radar.early_fraud_warning.created']);

/** The API key, only a test one unless live is switched on. */
export function key(env) {
  const k = env.STRIPE_KEY || '';
  if (/^(sk|rk)_test_\w+$/.test(k)) return k;
  if (/^(sk|rk)_live_\w+$/.test(k) && env.STRIPE_LIVE === '1') return k;
  return null;
}
export const test = env => /^(sk|rk)_test_/.test(key(env) || '');

/** {offer: Stripe price id}, only offers that exist. */
export function prices(env) {
  let p = {};
  try { p = JSON.parse(env.STRIPE_PRICES || '{}'); } catch { /* none */ }
  const known = offers(env), ps = plans(env);
  return Object.fromEntries(Object.entries(p).filter(([k, v]) => known[k] && /^price_\w+$/.test(v) &&
    (!known[k].plan || (ps[known[k].plan] && known[k].plan !== 'free'))));
}
export const on = env => !!key(env) && (env.STRIPE_WEBHOOK_SECRET || '').length >= 16 && Object.keys(prices(env)).length > 0;

function form(v, pre = '', out = new URLSearchParams()) {
  if (Array.isArray(v)) v.forEach((x, i) => form(x, `${pre}[${i}]`, out));
  else if (v && typeof v === 'object') for (const [k, x] of Object.entries(v)) form(x, pre ? `${pre}[${k}]` : k, out);
  else if (v !== undefined && v !== null) out.append(pre, String(v));
  return out;
}

async function stripe(env, method, path, params, idem) {
  const k = key(env);
  if (!k) throw new Error('billing is not set up');
  const q = method === 'GET' && params ? '?' + form(params) : '';
  const headers = {Authorization: `Bearer ${k}`, 'Stripe-Version': VERSION};
  if (method !== 'GET') headers['Content-Type'] = 'application/x-www-form-urlencoded';
  if (idem) headers['Idempotency-Key'] = idem;
  const r = await fetch(API + path + q, {method, headers, body: method === 'GET' ? undefined : form(params || {}).toString()});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`Stripe ${method} ${path}: ${r.status} ${d.error && d.error.message || ''}`);
  return d;
}

async function customerOf(env, user) {
  const row = await env.DB.prepare('SELECT stripe_customer FROM users WHERE id = ?').bind(user.id).first();
  return row && row.stripe_customer || null;
}

/** The user's Stripe customer, made once (two clicks at once still make one: Stripe's idempotency key). */
async function customer(env, user) {
  const had = await customerOf(env, user);
  if (had) return had;
  const c = await stripe(env, 'POST', 'customers', {email: user.email || undefined, metadata: {crate_user: user.id}},
    `crate-customer-${user.id}`);
  await env.DB.prepare('UPDATE users SET stripe_customer = ? WHERE id = ? AND stripe_customer IS NULL').bind(c.id, user.id).run();
  return customerOf(env, user);
}

const go = url => new Response(null, {status: 303, headers: {Location: url, 'Cache-Control': 'no-store'}});
const stripeUrl = (u, host) => typeof u === 'string' && u.startsWith(`https://${host}/`);
const HOLD = 33 * 60;  // a founders' place is held while its Checkout is open (expires at 31 minutes; Stripe needs 30+)

/** The plan bought for life, from the paid one-time purchases (a refunded one no longer counts). */
async function lifetime(env, userId) {
  const {results} = await env.DB.prepare("SELECT offer FROM purchases WHERE user_id = ? AND state = 'paid'").bind(userId).all();
  const os = offers(env);
  return results.reduce((best, r) => (os[r.offer] && os[r.offer].life ? better(env, best, os[r.offer].plan) : best), 'free');
}

/** The plan a Crew seat gives this email (the owner's Crew subscription must be paid), else free. */
async function seat(env, email) {
  if (!email) return 'free';
  const {results} = await env.DB.prepare(`SELECT u.sub_plan FROM crew c JOIN users u ON u.id = c.owner_id
    WHERE c.email = ?`).bind(email).all();
  return results.reduce((best, r) => better(env, best, plan(env, r.sub_plan).member || 'free'), 'free');
}

/** Sets users.plan to the best of the subscription, a plan for life and a Crew seat; an owner's crew follows. */
export async function recompute(env, userId, members = true) {
  const u = await env.DB.prepare('SELECT email, sub_plan FROM users WHERE id = ?').bind(userId).first();
  if (!u) return;
  let best = better(env, plans(env)[u.sub_plan] ? u.sub_plan : 'free', await lifetime(env, userId));
  best = better(env, best, await seat(env, u.email));
  await env.DB.prepare('UPDATE users SET plan = ? WHERE id = ?').bind(best, userId).run();
  if (!members) return;
  const {results} = await env.DB.prepare(`SELECT u.id FROM crew c JOIN users u ON u.email = c.email
    WHERE c.owner_id = ?`).bind(userId).all();
  for (const r of results) await recompute(env, r.id, false);
}

/** POST /billing/checkout (offer=pro_month): Stripe Checkout for that offer; a plan already paying: the portal. */
export async function checkout(req, env, user) {
  if (!on(env)) return fail(404, 'not found');
  const name = new URLSearchParams(await raw(req, 4096) || '').get('offer') || '', price = prices(env)[name], o = offers(env)[name];
  if (!price) return fail(400, 'No such plan.');
  const me = await env.DB.prepare('SELECT sub_plan FROM users WHERE id = ?').bind(user.id).first();
  const life = await lifetime(env, user.id);
  if (o.plan && better(env, life, o.plan) === life && life !== 'free') return fail(409, `You already have ${plan(env, life).name} for life.`);
  if (o.mode === 'subscription' && me.sub_plan !== 'free') return portal(req, env, user);
  if (o.plan && o.mode === 'payment' && better(env, me.sub_plan, o.plan) === me.sub_plan && me.sub_plan !== 'free' &&
      me.sub_plan !== o.plan) return fail(409, `Your ${plan(env, me.sub_plan).name} plan already has more.`);
  const origin = new URL(req.url).origin, t = now(), cust = await customer(env, user);
  // a one-time purchase is noted before Checkout opens; for a capped offer that note holds the place
  const held = `hold_${crypto.randomUUID().replace(/-/g, '')}`;
  if (o.mode === 'payment') {
    // one open Checkout per person and offer: an earlier one is closed, so nobody holds many places
    const {results: old} = await env.DB.prepare("SELECT session FROM purchases WHERE user_id = ? AND offer = ? AND state = 'open'")
      .bind(user.id, name).all();
    for (const {session} of old) {
      if (!session.startsWith('hold_')) await stripe(env, 'POST', `checkout/sessions/${session}/expire`).catch(() => {});
      await env.DB.prepare("UPDATE purchases SET state = 'expired' WHERE session = ? AND state = 'open'").bind(session).run();
    }
    const r = await env.DB.prepare(`INSERT INTO purchases (session, user_id, offer, state, created)
      SELECT ?, ?, ?, 'open', ? WHERE ? IS NULL OR (SELECT count(*) FROM purchases WHERE offer = ? AND
      (state IN ('paid', 'pending') OR (state = 'open' AND created > ?))) < ?`)
      .bind(held, user.id, name, t, o.cap ?? null, name, t - HOLD, o.cap ?? 0).run();
    if (r.meta.changes !== 1) return fail(410, 'That offer is sold out.');
  }
  let s;
  try {
    s = await stripe(env, 'POST', 'checkout/sessions', {
      mode: o.mode === 'payment' ? 'payment' : 'subscription', customer: cust, client_reference_id: user.id,
      line_items: [{price, quantity: 1}], success_url: `${origin}/account?paid=1`, cancel_url: `${origin}/account`,
      metadata: {crate_offer: name, crate_user: user.id}, integration_identifier: 'crate-plans-qmzvtrkw',
      ...(o.mode === 'payment' ? {expires_at: t + 31 * 60, invoice_creation: {enabled: true}} : {}),
    });
  } catch (err) {
    if (o.mode === 'payment') await env.DB.prepare('DELETE FROM purchases WHERE session = ?').bind(held).run();
    throw err;
  }
  if (o.mode === 'payment') await env.DB.prepare('UPDATE purchases SET session = ? WHERE session = ?').bind(s.id, held).run();
  return stripeUrl(s.url, 'checkout.stripe.com') ? go(s.url) : fail(502, 'Payment page unavailable. Try again.');
}

/** POST /billing/portal: Stripe's own page to change the card, switch or cancel the plan, see invoices. */
export async function portal(req, env, user) {
  if (!on(env)) return fail(404, 'not found');
  const c = await customerOf(env, user);
  if (!c) return go('/account');
  const s = await stripe(env, 'POST', 'billing_portal/sessions', {customer: c, return_url: `${new URL(req.url).origin}/account`});
  return stripeUrl(s.url, 'billing.stripe.com') ? go(s.url) : fail(502, 'Billing page unavailable. Try again.');
}

const hexOf = async (secret, text) => {
  const k = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret), {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
  return [...new Uint8Array(await crypto.subtle.sign('HMAC', k, new TextEncoder().encode(text)))]
    .map(b => b.toString(16).padStart(2, '0')).join('');
};

/** Stripe-Signature: t=<time>,v1=<hex>[,v1=...]: HMAC-SHA256 of "<t>.<body>" with the endpoint's signing secret. */
export async function signed(env, header, text) {
  const parts = (header || '').split(',').map(p => p.split('=')), t = Number((parts.find(p => p[0] === 't') || [])[1]);
  if (!Number.isInteger(t) || Math.abs(now() - t) > TOLERANCE) return false;
  const want = await hexOf(env.STRIPE_WEBHOOK_SECRET, `${t}.${text}`);
  return parts.some(p => p[0] === 'v1' && equal(p[1], want));
}

/** The best plan among a customer's subscriptions, read from Stripe (the record), then the plan in effect. */
async function settle(env, cust) {
  const u = await env.DB.prepare('SELECT id FROM users WHERE stripe_customer = ?').bind(cust).first();
  if (!u) return null;
  const os = offers(env), byPrice = {};
  for (const [k, v] of Object.entries(prices(env))) if (os[k].mode === 'subscription') byPrice[v] = os[k].plan;
  const subs = await stripe(env, 'GET', 'subscriptions', {customer: cust, status: 'all', limit: 100});
  let best = 'free';
  for (const s of subs.data || []) {
    if (!PAID.has(s.status)) continue;
    for (const it of (s.items && s.items.data) || []) {
      const p = byPrice[it.price && it.price.id];
      if (p) best = better(env, best, p);
    }
  }
  await env.DB.prepare('UPDATE users SET sub_plan = ? WHERE id = ?').bind(best, u.id).run();
  await recompute(env, u.id);
  return u.id;
}

/** A paid one-time Checkout: noted once, then the plan for life or the one-off run is added. */
async function fulfil(env, o, userId) {
  const name = o.metadata && o.metadata.crate_offer, of = offers(env)[name];
  if (!of || of.mode !== 'payment' || o.payment_status !== 'paid') return;
  const pi = typeof o.payment_intent === 'string' ? o.payment_intent : o.payment_intent && o.payment_intent.id;
  // in one go: the credit (only the first time), the note marked paid, or noted now when there was none
  await env.DB.batch([
    env.DB.prepare(`UPDATE users SET fixes = fixes + ? WHERE id = ? AND ? > 0 AND NOT EXISTS
      (SELECT 1 FROM purchases WHERE session = ? AND state IN ('paid', 'refunded'))`).bind(of.fix || 0, userId, of.fix || 0, o.id),
    env.DB.prepare(`UPDATE purchases SET state = 'paid', payment_intent = ? WHERE session = ? AND user_id = ?
      AND state IN ('open', 'pending', 'expired')`).bind(pi || null, o.id, userId),
    env.DB.prepare(`INSERT OR IGNORE INTO purchases (session, user_id, offer, state, payment_intent, created)
      VALUES (?, ?, ?, 'paid', ?, ?)`).bind(o.id, userId, name, pi || null, now()),
  ]);
  const row = await env.DB.prepare('SELECT state FROM purchases WHERE session = ? AND user_id = ?').bind(o.id, userId).first();
  if (!row || row.state !== 'paid') return;
  // (also on a retry: both steps are safe twice, so a failure here is put right when Stripe sends it again)
  await recompute(env, userId);
  if (of.life) await endCovered(env, userId, of.plan);
}

/** Bought for life: a subscription it covers ends at the close of the period already paid, so nobody pays twice. */
async function endCovered(env, userId, life) {
  const c = await customerOf(env, {id: userId});
  if (!c) return;
  const byPrice = {}, os = offers(env);
  for (const [k, v] of Object.entries(prices(env))) if (os[k].mode === 'subscription') byPrice[v] = os[k].plan;
  const subs = await stripe(env, 'GET', 'subscriptions', {customer: c, status: 'all', limit: 100});
  for (const s of (subs.data || []).filter(s => PAID.has(s.status))) {
    const ps = ((s.items && s.items.data) || []).map(it => byPrice[it.price && it.price.id]).filter(Boolean);
    if (!s.cancel_at_period_end && ps.length && ps.every(p => better(env, life, p) === life))
      await stripe(env, 'POST', `subscriptions/${s.id}`, {cancel_at_period_end: true}, `crate-life-end-${s.id}`);
  }
}

/** A payment refunded in full: what it bought is taken back (the owner refunds in Stripe). */
async function refunded(env, pi) {
  const row = await env.DB.prepare("SELECT session, user_id, offer FROM purchases WHERE payment_intent = ? AND state IN ('paid', 'refunded')")
    .bind(pi).first();
  if (!row) return null;
  const fix = (offers(env)[row.offer] || {}).fix || 0;
  await env.DB.batch([  // the credit back and the note, together and once
    env.DB.prepare(`UPDATE users SET fixes = max(0, fixes - ?) WHERE id = ? AND ? > 0 AND EXISTS
      (SELECT 1 FROM purchases WHERE session = ? AND state = 'paid')`).bind(fix, row.user_id, fix, row.session),
    env.DB.prepare("UPDATE purchases SET state = 'refunded' WHERE session = ? AND state = 'paid'").bind(row.session),
  ]);
  await recompute(env, row.user_id);  // (also on a retry)
  return row.user_id;
}

/** POST /stripe/webhook: checked, handled once, answered 200 only when done (Stripe retries otherwise). */
export async function webhook(req, env) {
  if (!on(env)) return fail(404, 'not found');
  const text = await raw(req, 1 << 20);
  if (text === null || !(await signed(env, req.headers.get('Stripe-Signature'), text))) return fail(400, 'bad signature');
  let ev;
  try { ev = JSON.parse(text); } catch { return fail(400, 'bad request'); }
  if (!ev || typeof ev.id !== 'string' || typeof ev.type !== 'string') return fail(400, 'bad request');
  if (typeof ev.livemode === 'boolean' && ev.livemode === test(env)) return fail(400, 'wrong mode');  // a test key takes test events only
  if (await env.DB.prepare('SELECT 1 FROM stripe_events WHERE id = ?').bind(ev.id).first()) return json({ok: true, had: true});
  const o = (ev.data && ev.data.object) || {};
  let cust = typeof o.customer === 'string' ? o.customer : o.customer && o.customer.id, user = null;
  const alert = ALERT.has(ev.type);
  if (alert && !cust && typeof o.charge === 'string') cust = (await stripe(env, 'GET', `charges/${o.charge}`)).customer;
  const owner = cust && (await env.DB.prepare('SELECT id FROM users WHERE stripe_customer = ?').bind(cust).first() || {}).id || null;
  if (ev.type.startsWith('checkout.session.') && o.mode === 'payment') {
    user = owner;
    const done = ev.type === 'checkout.session.completed' || ev.type === 'checkout.session.async_payment_succeeded';
    if (owner && done && o.payment_status === 'paid') await fulfil(env, o, owner);
    else if (owner && done)  // a slow payment (a bank debit): its place stays held until it clears or fails
      await env.DB.prepare("UPDATE purchases SET state = 'pending' WHERE session = ? AND state = 'open'").bind(o.id).run();
    else if (owner) await env.DB.prepare("UPDATE purchases SET state = 'expired' WHERE session = ? AND state IN ('open', 'pending')").bind(o.id).run();
  } else if (ev.type === 'charge.refunded' || ev.type === 'charge.dispute.closed') {
    // refunded in full, or a chargeback lost: what it bought is taken back
    const pi = typeof o.payment_intent === 'string' ? o.payment_intent : o.payment_intent && o.payment_intent.id;
    const back = ev.type === 'charge.refunded' ? o.refunded : o.status === 'lost';
    user = (back && pi && await refunded(env, pi)) || owner;
  } else if (SYNC.has(ev.type) && cust) user = await settle(env, cust);
  else user = owner;
  if (alert) console.error('PROBLEM billing:', ev.type, ev.id, 'customer', cust);  // the owner looks in Stripe
  await env.DB.prepare('INSERT OR IGNORE INTO stripe_events (id, type, user_id, created, alert) VALUES (?, ?, ?, ?, ?)')
    .bind(ev.id, ev.type, user, now(), alert ? 1 : 0).run();
  return json({ok: true});
}

/** Before an account is deleted: its subscriptions end now, and its crew loses the seats it gave. */
export async function cancelAll(env, user) {
  const c = await customerOf(env, user);
  if (c && key(env)) {
    const subs = await stripe(env, 'GET', 'subscriptions', {customer: c, status: 'all', limit: 100});
    for (const s of subs.data || []) if (!['canceled', 'incomplete_expired'].includes(s.status)) await stripe(env, 'DELETE', `subscriptions/${s.id}`);
  }
  const {results} = await env.DB.prepare('SELECT u.id FROM crew c JOIN users u ON u.email = c.email WHERE c.owner_id = ?').bind(user.id).all();
  await env.DB.batch([env.DB.prepare('DELETE FROM crew WHERE owner_id = ?').bind(user.id),
    env.DB.prepare('DELETE FROM purchases WHERE user_id = ?').bind(user.id)]);
  for (const r of results) await recompute(env, r.id, false);
}

// ---- Crew: the owner names the other DJs by the email they sign in with -------------------------------------------

const EMAIL = /^[^\s@<>"]{1,64}@[^\s@<>"]{1,190}\.[a-z]{2,}$/i;

async function crewOf(env, user) {
  const me = await env.DB.prepare('SELECT sub_plan FROM users WHERE id = ?').bind(user.id).first();
  return plan(env, me && me.sub_plan).seats > 1 ? plan(env, me.sub_plan) : null;
}

/** POST /crew/add (email) and /crew/remove (email): only on a paid Crew plan, up to its seats. */
export async function crew(req, env, user, add) {
  const p = await crewOf(env, user), email = (new URLSearchParams(await raw(req, 4096) || '').get('email') || '').trim().toLowerCase();
  if (add && !p) return fail(403, 'Adding DJs is part of the Crew plan.');
  if (!EMAIL.test(email) || email === user.email) return fail(400, 'Type the email that DJ signs in with.');
  if (add) {
    const r = await env.DB.prepare(`INSERT OR IGNORE INTO crew (owner_id, email, added) SELECT ?, ?, ?
      WHERE (SELECT count(*) FROM crew WHERE owner_id = ?) < ?`).bind(user.id, email, now(), user.id, p.seats - 1).run();
    if (r.meta.changes !== 1 && !(await env.DB.prepare('SELECT 1 FROM crew WHERE owner_id = ? AND email = ?').bind(user.id, email).first()))
      return fail(409, `Your Crew plan has room for ${p.seats - 1} other DJs.`);
  } else await env.DB.prepare('DELETE FROM crew WHERE owner_id = ? AND email = ?').bind(user.id, email).run();
  const them = await env.DB.prepare('SELECT id FROM users WHERE email = ?').bind(email).first();
  if (them) await recompute(env, them.id, false);
  return go('/account');
}

// ---- pages ---------------------------------------------------------------------------------------------------------

const gb = n => n >= 1024 ** 3 ? `${Math.round(n / 1024 ** 3)} GB` : `${Math.round(n / 1024 ** 2)} MB`;

/** One plan: its name, what it costs (the offers that sell it) and what it has. */
function planCard(env, k, p, sold) {
  const feats = k === 'free' ? [FREE_LINE] : [...(p.features || []).map(f => FEATURES[f] || f),
    ...(p.bytes ? [`${gb(p.bytes)} of private cloud space`] : []), ...(p.seats > 1 ? [`Up to ${p.seats} DJs, each with their own space`] : [])];
  if (k !== 'free' && plans(env).free) feats.push(FREE_LINE);
  const ways = sold.map(([, o]) => o.label).filter(Boolean);
  return `<div class="plan"><b>${esc(p.name)}</b>${k === 'free' ? ' <span class="price">free</span>' : ''}
    ${ways.length ? `<div class="price">${ways.map(esc).join(' · ')}</div>` : ''}
    <ul>${feats.map(f => `<li>${esc(f)}</li>`).join('')}</ul></div>`;
}

/** The offers that can be bought now ([name, offer]); with billing off, every offer (the page shows the prices). */
const forSale = env => Object.entries(offers(env)).filter(([k]) => !on(env) || prices(env)[k]);

/** GET /: what it is, the plans, Get started. */
export function landing(env) {
  const sale = forSale(env), ps = Object.entries(plans(env));
  const fix = sale.filter(([, o]) => o.fix);
  return page('The Crate', `<p><b>Know your USB will play before you leave for the gig.</b> The Crate checks your stick
    against the venue's decks (format, file types, rekordbox and Engine libraries) and keeps your library in step
    across rekordbox, Engine DJ and Serato, with smart cues on every song.</p>
    ${ps.map(([k, p]) => planCard(env, k, p, sale.filter(([, o]) => o.plan === k && !o.fix))).join('')}
    ${fix.map(([, o]) => `<div class="plan"><b>Fix my whole library</b> <span class="price">${esc(o.label)}</span></div>`).join('')}
    <a class="btn go" href="/signin?next=/account">Get started</a>
    <p class="small">No password. Your music stays in your own private space; nobody else can see or play it.</p>`,
  200, {}, STYLE);
}

const buy = (k, o, words) => `<form method="post" action="/billing/checkout"><input type="hidden" name="offer" value="${esc(k)}">
  <button>${esc(words)} · ${esc(o.label || '')}</button></form>`;

/** GET /account: the plan, the space used, what can be bought, the crew, Manage billing, the phone, sign out. */
export async function account(req, env, user) {
  const p = plan(env, user.plan), paid = new URL(req.url).searchParams.get('paid') === '1';
  const me = await env.DB.prepare('SELECT sub_plan, fixes FROM users WHERE id = ?').bind(user.id).first();
  const life = await lifetime(env, user.id), sale = on(env) ? forSale(env) : [];
  const rank = k => plan(env, k).rank || 0;
  const can = sale.filter(([, o]) => o.fix ? !(p.features || []).includes('smartcues') :
    rank(o.plan) > rank(user.plan) || (o.mode === 'payment' && o.plan === user.plan && life === 'free'));
  const hasCust = on(env) && await customerOf(env, user), cr = await crewOf(env, user);
  const team = cr ? (await env.DB.prepare('SELECT email FROM crew WHERE owner_id = ? ORDER BY added').bind(user.id).all()).results : [];
  return page('Your account', `<p>${esc(user.email || '')}</p>
    ${paid ? '<p class="note">Payment received. It switches on in a moment: reload this page.</p>' : ''}
    <div class="plan"><b>${esc(p.name)}</b>${life !== 'free' ? ' · for life' : ''}${p.bytes ? ` · ${gb(user.bytes_used)} of ${gb(p.bytes)} used` : ''}
      ${me.fixes ? `<div class="price">${me.fixes} whole-library smart-cue run${me.fixes > 1 ? 's' : ''} ready on your Mac</div>` : ''}</div>
    ${can.map(([k, o]) => buy(k, o, o.fix ? 'Fix my whole library' : `Get ${plan(env, o.plan).name}`)).join('')}
    ${cr ? `<h2>Your crew</h2><p class="small">Each DJ signs in with this email and gets ${esc(plan(env, cr.member || 'pro').name)},
      with their own space. ${team.length} of ${cr.seats - 1} places used.</p>
      ${team.map(r => `<form method="post" action="/crew/remove" class="row"><span>${esc(r.email)}</span>
        <input type="hidden" name="email" value="${esc(r.email)}"><button class="plain">Remove</button></form>`).join('')}
      ${team.length < cr.seats - 1 ? `<form method="post" action="/crew/add" class="row"><input name="email" type="email"
        required placeholder="their sign-in email" autocomplete="off"><button>Add</button></form>` : ''}` : ''}
    ${hasCust ? '<form method="post" action="/billing/portal"><button class="plain">Manage billing and invoices</button></form>' : ''}
    ${test(env) ? '<p class="small">Test mode: no real money. Card 4242 4242 4242 4242, any future date, any CVC.</p>' : ''}
    ${(p.features || []).includes('phone') ? '<a class="btn" href="/m/">Open The Crate on this phone</a>' : ''}
    <form method="post" action="/auth/signout"><button class="plain">Sign out</button></form>`, 200, {}, STYLE);
}

const STYLE = `.plan{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:12px 0;background:var(--card)}
.plan ul{margin:8px 0 0;padding-left:18px;color:var(--mut);font-size:14px}.price{color:var(--mut)}
.go{background:var(--acc);color:#fff;border:0}button.plain{background:var(--card);color:var(--fg);border:1px solid var(--line)}
.note{background:var(--card);border-left:3px solid var(--acc);padding:8px 12px}
.row{display:flex;gap:8px;align-items:center;margin:6px 0}.row span,.row input{flex:1}h2{font-size:17px;margin:20px 0 4px}`;
