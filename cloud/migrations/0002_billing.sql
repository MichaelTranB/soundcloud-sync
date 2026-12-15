-- Billing (Stripe): the user's Stripe customer, what they bought, their crew, and each Stripe event handled once.
-- users.plan is the plan in effect: the best of sub_plan (from Stripe's subscriptions), lifetime and a crew seat.

ALTER TABLE users ADD COLUMN stripe_customer TEXT;
ALTER TABLE users ADD COLUMN sub_plan TEXT NOT NULL DEFAULT 'free';
ALTER TABLE users ADD COLUMN lifetime TEXT;              -- a plan bought for life, while that payment stands
ALTER TABLE users ADD COLUMN fixes INTEGER NOT NULL DEFAULT 0;  -- one-off whole-library smart-cue runs not yet used
CREATE UNIQUE INDEX users_stripe ON users(stripe_customer);

-- one-time payments (for life, founders, the one-off run): opened at Checkout, paid by webhook, refunded by webhook
CREATE TABLE purchases (
  session TEXT PRIMARY KEY,               -- Stripe Checkout session id
  user_id TEXT NOT NULL,
  offer TEXT NOT NULL,
  state TEXT NOT NULL,                    -- open, paid, expired, refunded
  payment_intent TEXT,
  created INTEGER NOT NULL
);
CREATE INDEX purchases_offer ON purchases(offer, state, created);
CREATE INDEX purchases_user ON purchases(user_id, state);
CREATE INDEX purchases_pi ON purchases(payment_intent);

-- a Crew plan's other DJs, by their sign-in email (they get the member plan while the owner's Crew plan is paid)
CREATE TABLE crew (
  owner_id TEXT NOT NULL,
  email TEXT NOT NULL,
  added INTEGER NOT NULL,
  PRIMARY KEY (owner_id, email)
);
CREATE INDEX crew_email ON crew(email);

CREATE TABLE stripe_events (
  id TEXT PRIMARY KEY,                    -- Stripe's event id
  type TEXT NOT NULL,
  user_id TEXT,                           -- the user it was about, when known
  created INTEGER NOT NULL,
  alert INTEGER NOT NULL DEFAULT 0        -- 1: a dispute, refund or fraud warning for the owner to look at
);
