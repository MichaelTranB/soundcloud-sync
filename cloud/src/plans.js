// Plans and what is sold, as config. PLANS and OFFERS (JSON) in the environment override these defaults field by
// field, so prices and space change without code. Which Stripe price is which offer: STRIPE_PRICES (JSON,
// {"pro_month": "price_..."}). The amounts in `label` are only words on the page: Stripe's price is what is charged.
// Starting values from the market report; not yet confirmed by the owner.
const GB = 1024 ** 3;
const PAID = ['cloud', 'phone', 'offline', 'smartcues', 'gigcheck'];
export const DEFAULT_PLANS = {
  free: {name: 'Free', rank: 0, bytes: 0, songs: 0, features: [], seats: 1},
  pro: {name: 'Pro', rank: 1, bytes: 16 * GB, songs: 20000, features: PAID, seats: 1},
  crew: {name: 'Crew', rank: 2, bytes: 16 * GB, songs: 20000, features: PAID, seats: 5, member: 'pro'},
};

/** Each thing sold: a plan by subscription, a plan for life (one payment), or a one-off run. */
export const DEFAULT_OFFERS = {
  pro_month: {plan: 'pro', mode: 'subscription', label: '$8 a month'},
  pro_year: {plan: 'pro', mode: 'subscription', label: '$69 a year'},
  pro_life: {plan: 'pro', mode: 'payment', life: true, label: '$199 once, yours for life'},
  founder: {plan: 'pro', mode: 'payment', life: true, cap: 500, label: '$149 once, for life: founders, first 500 only'},
  crew_month: {plan: 'crew', mode: 'subscription', label: '$19 a month for up to 5 DJs'},
  fix: {mode: 'payment', fix: 1, label: '$29 once: smart cues for your whole library'},
};

/** What a paid feature is called on the pages; the first is the headline. */
export const FEATURES = {
  gigcheck: 'Pre-gig check: will this USB play on the venue\'s decks? Format, file types, libraries, before you leave',
  smartcues: 'Smart cues on every song (Intro, Drop, Breakdown, Outro)',
  phone: 'The Crate on your phone: review and set cues, Mac on or off',
  offline: 'Take songs along: play and set cues with no signal',
  cloud: 'Your cues and songs kept in your own private cloud space',
};
export const FREE_LINE = 'Sync and convert your library across rekordbox, Engine DJ and Serato';

function merged(defaults, raw) {
  if (!raw) return defaults;
  try {
    const mine = JSON.parse(raw), out = {...defaults};
    for (const [k, v] of Object.entries(mine)) {
      if (v === null) delete out[k];
      else if (v && typeof v === 'object') out[k] = {...(defaults[k] || {}), ...v};
    }
    return out;
  } catch {
    console.error('PROBLEM config: PLANS or OFFERS is not valid JSON; the defaults are used');
    return defaults;
  }
}

export const plans = env => {
  const p = merged(DEFAULT_PLANS, env.PLANS);
  return p.free ? p : {...p, free: DEFAULT_PLANS.free};
};
export const offers = env => merged(DEFAULT_OFFERS, env.OFFERS);

/** A user's plan (an unknown plan name counts as free). */
export const plan = (env, name) => plans(env)[name] || plans(env).free;

/** Whether a plan includes a paid feature. */
export const allows = (env, name, feature) => (plan(env, name).features || []).includes(feature);

/** The better of two plan names. */
export const better = (env, a, b) => ((plan(env, b).rank || 0) > (plan(env, a).rank || 0) ? b : a);
