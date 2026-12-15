// Billing against a fake Stripe: plans by subscription, for life, founders' cap, one-off runs, refunds, Crew seats.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac, stripeEvent} from './harness.mjs';

const SECRET = 'whsec_' + 'w'.repeat(24);
const PRICES = {pro_month: 'price_pm', pro_year: 'price_py', pro_life: 'price_pl', founder: 'price_fo',
  crew_month: 'price_cm', fix: 'price_fx'};
let env;
before(async () => {
  env = await start({PLANS: '', OFFERS: JSON.stringify({founder: {cap: 2}}), STRIPE_KEY: 'rk_test_abc',
    STRIPE_WEBHOOK_SECRET: SECRET, STRIPE_PRICES: JSON.stringify(PRICES)});
});
after(() => env.stop());

const planOf = async email => (await env.db.prepare('SELECT plan, sub_plan, lifetime, fixes, stripe_customer c FROM users WHERE email = ?')
  .bind(email).first());
const lastCall = path => env.stripe.calls.filter(c => c.path === path).at(-1);
const event = (type, object, o) => stripeEvent(env, SECRET, type, object, o);

async function buy(web, offer) {
  const r = await web('/billing/checkout', {method: 'POST', form: {offer}});
  return {r, session: r.status === 303 ? new URL(r.headers.get('Location')).pathname.split('/').pop() : null};
}
const paid = (email, session, offer, pi) => planOf(email).then(u => event('checkout.session.completed',
  {id: session, mode: 'payment', payment_status: 'paid', customer: u.c, payment_intent: pi, metadata: {crate_offer: offer}}));
const subscribe = async (email, price, status = 'active') => {
  const u = await planOf(email);
  env.stripe.subs[u.c] = [{id: 'sub_' + price + u.c, status, items: {data: [{price: {id: price}}]}}];
  return event('customer.subscription.updated', {id: 'sub_x', customer: u.c});
};

test('free: no cloud, no phone; the pages show the plans, the headline and test mode', async () => {
  const web = await signIn(env, 'free@example.com'), mac = await connectMac(env, web);
  const st = (await mac('/api/mac/state')).data;
  assert.equal(st.plan, 'free');
  assert.deepEqual(st.features, []);
  const up = await mac(`/api/mac/blob?sha=${'a'.repeat(64)}&kind=aac`, {method: 'PUT', raw: 'abc', headers: {'Content-Length': '3'}});
  assert.equal(up.status, 402);
  assert.equal((await web('/m/api/songs')).status, 402);
  const land = (await env.client()('/')).data;
  assert.match(land, /before you leave for the gig/);
  assert.match(land, /\$149 once, for life: founders/);
  const acct = (await web('/account')).data;
  assert.match(acct, /Test mode/);
  for (const k of ['pro_month', 'pro_year', 'pro_life', 'founder', 'crew_month', 'fix'])
    assert.match(acct, new RegExp(`value="${k}"`));
});

test('webhooks: signed, fresh and handled once', async () => {
  const body = {id: 'cus_none'};
  assert.equal((await env.mf.dispatchFetch('https://crate.test/stripe/webhook', {method: 'POST', body: '{}',
    headers: {'Stripe-Signature': 't=1,v1=00'}})).status, 400);
  assert.equal((await event('invoice.paid', body, {t: Math.floor(Date.now() / 1000) - 400})).status, 400);
  assert.equal((await event('invoice.paid', body, {id: 'evt_once'})).status, 200);
  assert.equal((await (await event('invoice.paid', body, {id: 'evt_once'})).json()).had, true);
  assert.equal((await event('invoice.paid', body, {livemode: true})).status, 400);  // a live event never reaches a test key
});

test('back from Stripe or a sign-in elsewhere: the account page opens', async () => {
  const web = await signIn(env, 'back@example.com');
  const r = await web('/account?paid=1', {headers: {'Sec-Fetch-Site': 'cross-site'}});
  assert.equal(r.status, 200);
  assert.equal((await web('/api/me', {headers: {'Sec-Fetch-Site': 'cross-site'}})).status, 403);
  const csp = r.headers.get('Content-Security-Policy') || '';
  assert.match(csp, /form-action 'self' https:\/\/checkout\.stripe\.com https:\/\/billing\.stripe\.com/);
});

test('subscription: Checkout, then the plan follows Stripe both ways', async () => {
  const web = await signIn(env, 'sub@example.com');
  const {r} = await buy(web, 'pro_month');
  assert.equal(r.status, 303);
  assert.match(r.headers.get('Location'), /^https:\/\/checkout\.stripe\.com\//);
  const c = lastCall('checkout/sessions');
  assert.equal(c.form.mode, 'subscription');
  assert.equal(c.form['line_items[0][price]'], 'price_pm');
  assert.equal(c.form['metadata[crate_offer]'], 'pro_month');
  assert.ok(!Object.keys(c.form).some(k => k.startsWith('payment_method_types')));
  assert.match(c.key, /rk_test_abc/);
  await subscribe('sub@example.com', 'price_pm');
  assert.equal((await planOf('sub@example.com')).plan, 'pro');
  // already subscribed: Checkout sends to the portal instead
  assert.match((await buy(web, 'pro_year')).r.headers.get('Location'), /^https:\/\/billing\.stripe\.com\//);
  assert.equal((await web('/m/api/songs')).status, 200);
  await subscribe('sub@example.com', 'price_pm', 'canceled');
  assert.equal((await planOf('sub@example.com')).plan, 'free');
  assert.equal((await (await buy(web, 'nope')).r).status, 400);
});

test('for life: paid once, a covered subscription ends at its period end, refund takes it back', async () => {
  const web = await signIn(env, 'life@example.com');
  await buy(web, 'pro_month');
  await subscribe('life@example.com', 'price_pm', 'past_due');  // (its card failing: it still ends)
  const {session} = await buy(web, 'pro_life');
  const c = lastCall('checkout/sessions');
  assert.equal(c.form.mode, 'payment');
  assert.equal(c.form['invoice_creation[enabled]'], 'true');
  assert.ok(Number(c.form.expires_at) > Date.now() / 1000 + 25 * 60);
  assert.equal((await env.db.prepare('SELECT state FROM purchases WHERE session = ?').bind(session).first()).state, 'open');
  // not paid yet (a bank debit still processing): held, no plan yet
  const u = await planOf('life@example.com');
  await event('checkout.session.completed', {id: session, mode: 'payment', payment_status: 'unpaid', customer: u.c,
    metadata: {crate_offer: 'pro_life'}});
  assert.equal((await env.db.prepare('SELECT state FROM purchases WHERE session = ?').bind(session).first()).state, 'pending');
  assert.notEqual((await planOf('life@example.com')).lifetime, 'pro');
  // Stripe answers badly while the old subscription is ended: the retry still ends it
  env.stripe.fail = 'subscriptions';
  try { assert.equal((await paid('life@example.com', session, 'pro_life', 'pi_life')).status, 500); } finally { env.stripe.fail = false; }
  assert.notEqual(env.stripe.subs[u.c][0].cancel_at_period_end, true);
  await paid('life@example.com', session, 'pro_life', 'pi_life');
  await paid('life@example.com', session, 'pro_life', 'pi_life');  // (a second delivery under another event id)
  assert.equal((await env.db.prepare("SELECT count(*) n FROM purchases WHERE user_id = (SELECT id FROM users WHERE email = ?) AND state = 'paid'")
    .bind('life@example.com').first()).n, 1);
  assert.equal(env.stripe.subs[u.c][0].cancel_at_period_end, true);
  // the subscription ends: Pro for life stays
  await subscribe('life@example.com', 'price_pm', 'canceled');
  assert.equal((await planOf('life@example.com')).plan, 'pro');
  assert.equal((await buy(web, 'pro_month')).r.status, 409);
  assert.equal((await buy(web, 'founder')).r.status, 409);
  await event('charge.refunded', {id: 'ch_1', payment_intent: 'pi_life', refunded: true, customer: u.c});
  assert.equal((await planOf('life@example.com')).plan, 'free');
  // a part refund keeps it
  const again = await buy(web, 'pro_life');
  await paid('life@example.com', again.session, 'pro_life', 'pi_life2');
  await event('charge.refunded', {id: 'ch_2', payment_intent: 'pi_life2', refunded: false, customer: u.c});
  assert.equal((await planOf('life@example.com')).plan, 'pro');
  // a chargeback: won by us keeps it, lost takes it back
  await event('charge.dispute.closed', {id: 'dp_1', charge: 'ch_2', payment_intent: 'pi_life2', status: 'won'});
  assert.equal((await planOf('life@example.com')).plan, 'pro');
  await event('charge.dispute.closed', {id: 'dp_1', charge: 'ch_2', payment_intent: 'pi_life2', status: 'lost'});
  assert.equal((await planOf('life@example.com')).plan, 'free');
});

test('founders: only the first places; an expired Checkout gives its place back', async () => {
  const a = await signIn(env, 'f1@example.com'), b = await signIn(env, 'f2@example.com'), c = await signIn(env, 'f3@example.com');
  const one = await buy(a, 'founder');
  await paid('f1@example.com', one.session, 'founder', 'pi_f1');
  const two = await buy(b, 'founder');
  assert.equal(two.r.status, 303);
  const n = env.stripe.calls.length;
  assert.equal((await buy(c, 'founder')).r.status, 410);
  assert.equal(env.stripe.calls.filter(x => x.path === 'checkout/sessions').length,
    env.stripe.calls.slice(0, n).filter(x => x.path === 'checkout/sessions').length);
  const u = await planOf('f2@example.com');
  await event('checkout.session.expired', {id: two.session, mode: 'payment', customer: u.c, metadata: {crate_offer: 'founder'}});
  const three = await buy(c, 'founder');
  assert.equal(three.r.status, 303);
  // buying again closes the first Checkout: one person holds one place
  const again = await buy(c, 'founder');
  assert.equal(again.r.status, 303);
  assert.equal(lastCall(`checkout/sessions/${three.session}/expire`).method, 'POST');
  assert.equal((await env.db.prepare("SELECT count(*) n FROM purchases WHERE offer = 'founder' AND state = 'open'").first()).n, 1);
  // Stripe down: no purchase is left open
  env.stripe.fail = 'checkout/sessions';
  try { assert.equal((await buy(b, 'pro_life')).r.status, 500); } finally { env.stripe.fail = false; }
  assert.equal((await env.db.prepare("SELECT count(*) n FROM purchases WHERE offer = 'pro_life' AND user_id = (SELECT id FROM users WHERE email = 'f2@example.com')").first()).n, 0);
});

test('fix my whole library: bought, shown to the Mac, used once', async () => {
  const web = await signIn(env, 'fix@example.com'), mac = await connectMac(env, web);
  assert.equal((await mac('/api/mac/fix', {method: 'POST'})).status, 402);
  const {session} = await buy(web, 'fix');
  await paid('fix@example.com', session, 'fix', 'pi_fix');
  assert.equal((await mac('/api/mac/state')).data.fixes, 1);
  assert.equal((await planOf('fix@example.com')).plan, 'free');
  assert.equal((await mac('/api/mac/fix', {method: 'POST'})).status, 200);
  assert.equal((await mac('/api/mac/fix', {method: 'POST'})).status, 402);
  assert.equal((await mac('/api/mac/state')).data.fixes, 0);
});

test('Crew: the owner adds DJs by email (up to the seats); they get Pro while the plan is paid', async () => {
  const owner = await signIn(env, 'boss@example.com'), before = await signIn(env, 'dj1@example.com');
  assert.equal((await owner('/crew/add', {method: 'POST', form: {email: 'dj1@example.com'}})).status, 403);
  await buy(owner, 'crew_month');
  await subscribe('boss@example.com', 'price_cm');
  assert.equal((await planOf('boss@example.com')).plan, 'crew');
  assert.equal((await owner('/crew/add', {method: 'POST', form: {email: ' DJ1@Example.com '}})).status, 303);
  assert.equal((await planOf('dj1@example.com')).plan, 'pro');
  assert.equal((await before('/m/api/songs')).status, 200);
  for (const e of ['dj2@example.com', 'dj3@example.com', 'dj4@example.com'])
    assert.equal((await owner('/crew/add', {method: 'POST', form: {email: e}})).status, 303);
  assert.equal((await owner('/crew/add', {method: 'POST', form: {email: 'dj5@example.com'}})).status, 409);
  assert.equal((await owner('/crew/add', {method: 'POST', form: {email: 'not an email'}})).status, 400);
  // a DJ who signs in later finds the seat waiting
  await signIn(env, 'dj2@example.com');
  assert.equal((await planOf('dj2@example.com')).plan, 'pro');
  assert.match((await owner('/account')).data, /dj4@example\.com/);
  // another user can't remove the owner's crew
  await before('/crew/remove', {method: 'POST', form: {email: 'dj2@example.com'}});
  assert.equal((await planOf('dj2@example.com')).plan, 'pro');
  await owner('/crew/remove', {method: 'POST', form: {email: 'dj1@example.com'}});
  assert.equal((await planOf('dj1@example.com')).plan, 'free');
  await subscribe('boss@example.com', 'price_cm', 'canceled');
  assert.equal((await planOf('dj2@example.com')).plan, 'free');
  assert.equal((await planOf('boss@example.com')).plan, 'free');
});

test('deleting an account ends its subscriptions first', async () => {
  const web = await signIn(env, 'bye@example.com');
  await buy(web, 'pro_month');
  await subscribe('bye@example.com', 'price_pm');
  const u = await planOf('bye@example.com');
  assert.equal((await web('/api/account/delete', {method: 'POST'})).status, 200);
  assert.equal(env.stripe.subs[u.c][0].status, 'canceled');
  assert.equal(await planOf('bye@example.com'), null);
});

test('live keys are refused unless live is switched on; billing off without them', async () => {
  const live = await start({PLANS: '', STRIPE_KEY: 'sk_live_abc', STRIPE_WEBHOOK_SECRET: SECRET,
    STRIPE_PRICES: JSON.stringify(PRICES)});
  try {
    const web = await signIn(live, 'live@example.com');
    assert.equal((await web('/billing/checkout', {method: 'POST', form: {offer: 'pro_month'}})).status, 404);
    assert.equal((await stripeEvent(live, SECRET, 'invoice.paid', {})).status, 404);
    assert.equal(live.stripe.calls.length, 0);
    assert.doesNotMatch((await web('/account')).data, /value="pro_month"/);
  } finally { await live.stop(); }
});
