// Every R2 call goes through here. R2 is the one part Cloudflare bills past its free amounts, and it has no
// spending cap of its own, so each call is counted in D1 first (limits.js budget) and refused, with no R2 call at all,
// once the month's or the day's budget for every account together, or the day's for one account, is used up.
// In the same count, each account's estimated cost this month (limits.js cost: its peak storage and its operations at
// list price) is held under its own limit (PER_USER_USD, or its own from ./deploy.sh extend): past it, nothing more.
// The administrator's account (ADMIN_EMAIL) has no such limit: only the day's budgets and the whole cloud's stop hold it.
// The count is one row written per R2 call (the account's month row, which holds its day too: D1 Free writes 100,000
// rows a day); a request that makes no R2 call writes none.
// Apart from that counting, a cron (watch, every 5 minutes) reads the month's totals and stops the whole cloud at 90% of
// any of them or of ACCOUNT_USD (the halt row, read in the same count), walks the bucket for files D1 doesn't count
// (stops it on a mismatch), and ./deploy.sh stop stops it by hand.
import {json} from './util.js';
import {noteAdmin} from './inbox.js';
import {adminName, LABEL} from './profile.js';
import {bill, budget, cost, costSql, GB, limits, PRICE, WARN, WATCH} from './limits.js';

/** A paused account (the administrator's panel, admin.js): its words, everywhere it's refused. */
export const PAUSED = 'Your cloud is paused for now.';
const paused = () => json({error: PAUSED, paused: true}, 503, {'Retry-After': '3600'});

/** An R2 call that wasn't made: `response` is the answer to give (index.js sends it). */
export class Refused extends Error {
  constructor(response) { super('over the R2 budget'); this.response = response; }
}

const DAY = 86400_000;
const firstOfNextMonth = at => new Date(Date.UTC(at.getUTCFullYear(), at.getUTCMonth() + 1, 1));
const wait = (at, until) => ({'Retry-After': String(Math.max(1, Math.ceil((until - at) / 1000)))});

/** "January 1": when the month's budget starts again (UTC). */
export const restingUntil = at => firstOfNextMonth(at).toLocaleDateString('en-US', {month: 'long', day: 'numeric', timeZone: 'UTC'});

export const resting = (at = new Date()) =>
  json({error: `The Crate's cloud is resting until ${restingUntil(at)}.`}, 503, wait(at, firstOfNextMonth(at)));

const midnight = at => Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()) + DAY;
const tired = (at = new Date()) =>
  json({error: 'This account has used its share of the cloud for today. It is back tomorrow.'}, 429, wait(at, midnight(at)));
// (every account together at the day's budget: D1's and Workers' free days stay inside theirs)
const spent = (at = new Date()) =>
  json({error: "The Crate's cloud has done all it can for today. It is back tomorrow."}, 503, wait(at, midnight(at)));

/** An account past its month's limit: the words the app shows, beside its one button: Ask for more (spend.js ask). */
export const limitText = () => "You've reached this month's limit. The app's administrator is covering your costs for now.";
const admin = env => /^[^\s@<>"]+@[^\s@<>"]+\.[a-z]{2,}$/i.test(env.ADMIN_EMAIL || '') ? env.ADMIN_EMAIL : '';
/** The administrator's address, lower-case, to bind (or '' when there is none: it matches no account). */
const adminBind = env => admin(env).toLowerCase();
/** SQL: the account `id` is the administrator's, whose address is bound at `bind` (adminBind). He has no monthly limit:
 * only the whole cloud's stop (watch) and the day's budgets hold him. */
const freeSql = (id, bind) => `(${bind} <> '' AND coalesce((SELECT lower(email) FROM users WHERE id = ${id}) = ${bind}, 0))`;
export const limited = (env, at = new Date()) => json({error: limitText(env), limit: true}, 429, wait(at, firstOfNextMonth(at)));

/** The account's own SQL check: its month's cost, with its stored bytes at `bytes` and `a`, `b` more operations, still
 * within its limit (always, for the administrator: `user`). `id`, `bytes`: SQL (a bound parameter, a column); the rest
 * are numbers. */
export function withinLimit(env, at, id, bytes, a = 0, b = 0, user = null) {
  // (the administrator's month has no limit; its binds still named: D1 refuses a statement with one it doesn't use)
  if (isAdmin(env, user)) return `(1 OR (${bytes}) IS NULL OR ${id} IS NULL)`;
  const month = at.toISOString().slice(0, 7), mine = c => `coalesce((SELECT ${c} FROM spend WHERE period = '${month}' AND who = ${id}), 0)`;
  return `${costSql(`max(${mine('peak')}, ${bytes})`, `${mine('a')} + ${Number(a)}`, `${mine('b')} + ${Number(b)}`, at)}
    <= coalesce((SELECT cap_usd FROM users WHERE id = ${id}), ${limits(env).perUser})`;
}

/** "$4" or "$4.25". */
export const usd = v => '$' + (Number.isInteger(v) ? v : v.toFixed(2));
/** The account's month in words: "$0.12 of $5 this month" ("$0.12 this month": no limit), the 80% warning, or the
 * limit's words. */
export const meterWords = m => m.limited ? m.text : m.cap == null ? `${usd(m.usd)} this month` : m.warn ? `You've used ${usd(m.usd)} of your ${usd(m.cap)} this month.`
  : `${usd(m.usd)} of ${usd(m.cap)} this month`;

/** This account's month so far, for its page: {usd, cap, warn, limited, asked} (dollars; asked: Ask for more today;
 * paused: by the administrator, and limited with it). The administrator's: cap null and unlimited, never warned or
 * limited (unless he paused his own), so nothing offers him Ask for more. */
export async function meter(env, id, at = new Date()) {
  const r = await env.DB.prepare(`SELECT u.email, u.bytes_used, u.cap_usd, u.paused, s.peak, s.a, s.b,
        EXISTS (SELECT 1 FROM asks WHERE user_id = u.id AND day = ?3) AS asked FROM users u
      LEFT JOIN spend s ON s.period = ?1 AND s.who = u.id WHERE u.id = ?2`)
    .bind(at.toISOString().slice(0, 7), id, at.toISOString().slice(0, 10)).first() || {};
  const usd = cost({peak: Math.max(r.peak || 0, r.bytes_used || 0), a: r.a || 0, b: r.b || 0}, at);
  if (isAdmin(env, r)) return {usd: Math.round(usd * 100) / 100, cap: null, unlimited: true, warn: false, limited: !!r.paused,
    asked: false, ...(r.paused ? {paused: true, text: PAUSED} : {})};
  const cap = r.cap_usd ?? limits(env).perUser;
  const full = usd + PRICE.b > cap;  // (no room for one more read: where plays are refused too)
  return {usd: Math.round(usd * 100) / 100, cap, warn: usd >= WARN * cap, limited: full || !!r.paused, asked: !!r.asked,
    ...(r.paused ? {paused: true, text: PAUSED} : full ? {text: limitText(env)} : {})};
}

/** What the Ask for more button says once pressed (today's request kept, or one already kept today). */
export const ASKED = 'Sent. Michael will get back to you.';

/**
 * "Ask for more": the account's request kept in D1, one a day, for the administrator to answer inside the app (admin
 * below, and his Mac's notification) or with ./deploy.sh status and extend. No email: nothing leaves the cloud.
 * {ok, sent (false: one already kept today), text}.
 */
export async function ask(env, user, at = new Date()) {
  if (isAdmin(env, user)) return json({error: 'Your account has no limit.'}, 400);  // (the administrator: nothing to ask)
  const m = await meter(env, user.id, at);
  const r = await env.DB.prepare(`SELECT id, email, name, bytes_used, (SELECT count(*) FROM songs WHERE user_id = ?1) AS n,
      ${LABEL('?1')} AS label FROM users WHERE id = ?1`)
    .bind(user.id).first();
  if (!r) return json({error: 'Sign in again.'}, 401);
  const ins = await env.DB.prepare(`INSERT INTO asks (user_id, day, at, who, usd, cap, bytes, songs, limited)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (user_id, day) DO NOTHING`)
    .bind(user.id, at.toISOString().slice(0, 10), Math.floor(at / 1000), adminName(r), m.usd, m.cap,
      r.bytes_used, r.n, m.limited ? 1 : 0).run();
  if (ins.meta.changes === 1 && admin(env)) {  // (his bell: the request, with Give $5 more)
    const day = at.toISOString().slice(0, 10);
    await noteAdmin(env, admin(env), 'ask', askLine({who: adminName(r), usd: m.usd, cap: m.cap,
      bytes: r.bytes_used, songs: r.n, limited: m.limited}), `${user.id}:${day}`).run();
  }
  return json({ok: true, sent: ins.meta.changes === 1, text: ASKED});
}

/** The administrator: only the account whose address is ADMIN_EMAIL (a secret, never in the repo). */
export const isAdmin = (env, user) => !!admin(env) && !!user?.email && user.email.toLowerCase() === admin(env).toLowerCase();

/** The requests not yet answered, newest first, each with its line for the account section. */
export async function openAsks(env) {
  const {results} = await env.DB.prepare(`SELECT user_id AS id, max(day) AS day, at, who, usd, cap, bytes, songs, limited
      FROM asks WHERE closed IS NULL GROUP BY user_id ORDER BY at DESC LIMIT 50`).all();
  return results.map(r => ({...r, limited: !!r.limited, line: askLine(r)}));
}

/** "Jordan asked for more · $4.90 of $5 · 31.2 GB · 1,240 songs · limit reached" */
export const askLine = r => [`${r.who} asked for more`, `${money(r.usd)} of ${money(r.cap)}`, `${(r.bytes / GB).toFixed(1)} GB`,
  `${Number(r.songs).toLocaleString('en-US')} song${r.songs === 1 ? '' : 's'}`].concat(r.limited ? ['limit reached'] : []).join(' · ');
const money = v => '$' + (Number.isInteger(v) ? v : Number(v).toFixed(2));

const halted = (h, at) => h.mode === 'resting' ? resting(at)
  : h.mode === 'stopped' ? json({error: "The Crate's cloud is resting for now."}, 503, {'Retry-After': '3600'})
  : h.why === 'space' || h.why === 'cost' || h.why === 'mismatch' ? json({error: "The Crate's cloud is full for now: what's already there still plays."}, 503, {'Retry-After': '3600'})
  : json({error: `The Crate's cloud takes nothing new until ${restingUntil(at)}: what's already there still plays.`}, 503,
    wait(at, firstOfNextMonth(at)));

/**
 * Counts `a` Class A and `b` Class B operations for this account: null when they may go ahead, else the answer to give.
 * One upsert on the account's month row, made only when all hold: the cloud isn't stopped for this kind of call, every
 * account together is inside the month's and the day's budget, this account inside its day's, and its cost this month
 * (its stored bytes as they are now, with these calls) within its limit. So an account past its own cap or limit never
 * uses up anyone else's. Refused: one read says why. Any D1 error throws: no count, no R2 call.
 */
export async function spend(env, who, a, b, at = new Date()) {
  if (!a && !b) return null;
  const B = budget(env), iso = at.toISOString(), month = iso.slice(0, 7), day = iso.slice(0, 10);
  if (a > B.dayA || b > B.dayB) return tired(at);
  if (a > B.a || b > B.b || a > B.allA || b > B.allB) return resting(at);
  const open = `NOT EXISTS (SELECT 1 FROM halt WHERE mode <> 'readonly' OR ${a > 0 ? 1 : 0})`;
  // (the administrator's month, ?6 his address: no limit)
  const cap = 'coalesce((SELECT cap_usd FROM users WHERE id = ?2), ?7)', free = freeSql('?2', '?6'), bytes = 'coalesce((SELECT bytes_used FROM users WHERE id = ?2), 0)';
  const today = c => `CASE WHEN day = excluded.day THEN ${c} ELSE 0 END`;
  const take = () => env.DB.prepare(`INSERT INTO spend (period, who, a, b, day, da, db, peak)
        SELECT ?1, ?2, ?3, ?4, ?5, ?3, ?4, ${bytes}
        WHERE ${open} AND NOT coalesce((SELECT paused FROM users WHERE id = ?2), 0) AND ${within('a', '?3', '?10', a)}
          AND ${within('b', '?4', '?11', b)} AND ${within('da', '?3', '?12', a)} AND ${within('db', '?4', '?13', b)}
          AND ?3 <= ?8 AND ?4 <= ?9 AND (${free} OR ${costSql(bytes, '?3', '?4', at)} <= ${cap})
      ON CONFLICT (period, who) DO UPDATE SET a = a + excluded.a, b = b + excluded.b, peak = max(peak, excluded.peak),
        da = ${today('da')} + excluded.da, db = ${today('db')} + excluded.db, day = excluded.day
      WHERE ${today('da')} + excluded.da <= ?8 AND ${today('db')} + excluded.db <= ?9
        AND (${free} OR ${costSql('max(peak, excluded.peak)', 'a + excluded.a', 'b + excluded.b', at)} <= ${cap})
      RETURNING a`).bind(month, who, a, b, day, adminBind(env), limits(env).perUser, B.dayA, B.dayB, B.a, B.b, B.allA, B.allB).first();
  if (await take()) return null;
  // refused: never an R2 call without its count. The read says why; when it sees no reason (a halt lifted between the
  // two, or a cost a hair over the limit in one and not the other) the count is tried once more, then refused
  return await why(env, who, a, b, at) || (await take() ? null : limited(env, at));
}

// Every account together, read from spend_all (migrations/0005): one row, whatever the number of accounts. It holds
// each account's count in steps of STEP, so the true total is at least `lo` and at most `lo` + (STEP - 1) a row (n,
// or nd: today's);
// only between the two are the account rows themselves added up (`exact`). ?1: the month, ?5: today.
export const STEP = 40;  // (migrations/0005_spend_all.sql's triggers step by the same)
const lo = c => c === 'da' || c === 'db' ? `CASE WHEN day = ?5 THEN ${c} ELSE 0 END` : c;
const exact = c => `(SELECT coalesce(sum(${c === 'da' || c === 'db' ? `CASE WHEN day = ?5 THEN ${c} END` : c}), 0)
    FROM spend WHERE period = ?1 AND who <> '*')`;
const all = x => `coalesce((SELECT ${x} FROM spend_all WHERE period = ?1), 0)`;
/** SQL: every account's `c` together, with `ask` (`n` of them) more, within `max` (1) or not (0). None more always is:
 * a read never adds up the rows for the writes' budget, nor a write for the reads' (D1 Free's rows read a day). Its binds still
 * named, with no rows read: D1 refuses a statement with a bind it doesn't use. */
const rows = c => c === 'da' || c === 'db' ? 'CASE WHEN day = ?5 THEN nd ELSE 0 END' : 'n';
const within = (c, ask, max, n) => !n ? `(${ask} = 0 OR ${max} IS NULL)` : `(CASE WHEN ${all(lo(c))} + ${ask} > ${max} THEN 0
    WHEN ${all(`${lo(c)} + ${STEP - 1} * ${rows(c)}`)} + ${ask} <= ${max} THEN 1 ELSE ${exact(c)} + ${ask} <= ${max} END)`;

/** Why `a`, `b` more calls for this account would be refused now (the answer to give), or null: one read. */
async function why(env, who, a, b, at = new Date()) {
  const B = budget(env), iso = at.toISOString(), month = iso.slice(0, 7), day = iso.slice(0, 10);
  const r = await env.DB.prepare(`SELECT h.mode, h.why, s.a, s.b, s.peak, s.day, s.da, s.db, u.paused,
        coalesce(u.bytes_used, 0) AS bytes, coalesce(u.cap_usd, ?4) AS cap, (?3 <> '' AND coalesce(lower(u.email) = ?3, 0)) AS free,
        ${within('a', '?6', '?8', a)} AS ta, ${within('b', '?7', '?9', b)} AS tb,
        ${within('da', '?6', '?10', a)} AS tda, ${within('db', '?7', '?11', b)} AS tdb,
        ${all(lo('a'))} + ?6 <= ?8 AS sa, ${all(lo('b'))} + ?7 <= ?9 AS sb, ${all(lo('da'))} + ?6 <= ?10 AS sda, ${all(lo('db'))} + ?7 <= ?11 AS sdb
      FROM (SELECT 1) LEFT JOIN halt h ON h.id = 1 LEFT JOIN spend s ON s.period = ?1 AND s.who = ?2 LEFT JOIN users u ON u.id = ?2`)
    .bind(month, who, adminBind(env), limits(env).perUser, day, a, b, B.a, B.b, B.allA, B.allB).first();
  if (r.paused) return paused();
  if (r.mode && (r.mode !== 'readonly' || a > 0)) return halted(r, at);
  const da = r.day === day ? r.da : 0, db = r.day === day ? r.db : 0;
  if (da + a > B.dayA || db + b > B.dayB) return tired(at);
  if (!r.free && cost({peak: Math.max(r.peak || 0, r.bytes), a: (r.a || 0) + a, b: (r.b || 0) + b}, at) > r.cap + 1e-12) return limited(env, at);
  // (refused from the rows added up, not from spend_all's one row alone: that count settled, so the next is. Only the
  // count that ran out: the other still steps on as it was, and settling it too would count it over, and refuse sooner)
  const out = (...c) => c.filter(x => !r['t' + x] && r['s' + x]);
  if (!r.tda || !r.tdb) return (out('da', 'db').length && await settle(env, month, day, 'day', out('da', 'db'))), spent(at);
  if (!r.ta || !r.tb) return (out('a', 'b').length && await settle(env, month, day, 'month', out('a', 'b'))), resting(at);
  return null;
}

/** Every account's day's (or month's) budget used up: spend_all set to the true totals, once, so the refusals after
 * this one are decided from its one row (no more adding up every account's). It may count a little over from here
 * (each row's part under STEP once more as it steps on): only ever more, so it only ever refuses sooner. */
function settle(env, month, day, span, cols) {
  // (the day's other count kept as it steps, or 0 if spend_all's day was an earlier one)
  const set = (span === 'day' ? ['da', 'db'] : ['a', 'b']).map(c => cols.includes(c) ? `${c} = max(${lo(c)}, ${exact(c)})`
    : span === 'day' ? `${c} = ${lo(c)}` : null).filter(Boolean);
  return env.DB.prepare(`UPDATE spend_all SET ${span === 'day' ? 'day = ?5, ' : ''}${set.join(', ')}
    WHERE period = ?1 AND (${cols.map(c => `${exact(c)} > ${lo(c)}`).join(' OR ')})`).bind(...span === 'day' ? [month, null, null, null, day] : [month]).run();
}

/** The space every account holds together is rounded up to this for the month's peak between the watch's runs. */
export const PEAK_STEP = 100e6;

/**
 * Space just reserved for an upload: the month's peak of every account's bytes together ('*') raised to it, rounded up
 * to PEAK_STEP, so a file that comes and goes between two watches still counts toward the bill (R2 bills each day's
 * most) and the cost halt. Written only when it passes the peak kept: one row per 100 MB the cloud grows a month.
 */
export function notePeak(env, at = new Date()) {
  return env.DB.prepare(`INSERT INTO spend (period, who, peak)
      SELECT ?1, '*', (n + ${PEAK_STEP - 1}) / ${PEAK_STEP} * ${PEAK_STEP} FROM (SELECT (SELECT coalesce(sum(bytes_used), 0) FROM users)
        + (SELECT coalesce(sum(size), 0) FROM orphans) AS n)
      WHERE n > coalesce((SELECT peak FROM spend WHERE period = ?1 AND who = '*'), 0)
    ON CONFLICT (period, who) DO UPDATE SET peak = max(peak, excluded.peak)`).bind(at.toISOString().slice(0, 7)).run();
}

/** The words for why an upload from this account would be refused now, or null (the Mac waits instead of trying). */
export async function hold(env, who, at = new Date()) {
  const no = await why(env, who, 1, 0, at);
  return no ? (await no.json()).error : null;
}

/** The answer an upload from this account would get now, or null: one read, before anything is reserved for it. */
export const refusal = (env, who, at = new Date()) => why(env, who, 1, 0, at);

/**
 * The cron (wrangler.toml [triggers], every 5 minutes): reads the month's counts and the space kept, apart from the
 * request paths, and stops the whole cloud at 90% (WATCH) of any budget, of the space, or of ACCOUNT_USD (the month's
 * R2 bill with the most it has held all month, limits.js bill): reads -> resting (no R2 call at all) until the 1st;
 * writes, space or cost -> readonly (nothing new goes up for anyone; what's there still plays). Under 90% again (a new
 * month, files removed), it opens by itself; a stop by hand (./deploy.sh stop) stays until ./deploy.sh start.
 * Then it lets go of a deleted account's files still in R2 (orphans; deletes are free), a few thousand a run, and
 * walks on through the bucket (audit): files there that D1 doesn't count, past AUDIT_MAX bytes, stop uploads for
 * everyone (readonly, 'mismatch', until ./deploy.sh start).
 */
export async function watch(env, at = new Date()) {
  const B = budget(env), L = limits(env), month = at.toISOString().slice(0, 7), t = Math.floor(at / 1000);
  const [kept, h, ops] = await env.DB.batch([
    env.DB.prepare(`SELECT (SELECT coalesce(sum(bytes_used), 0) FROM users)
        + (SELECT coalesce(sum(size), 0) FROM orphans) AS n`),
    env.DB.prepare('SELECT mode, why FROM halt WHERE id = 1'),
    env.DB.prepare("SELECT coalesce(sum(a), 0) AS a, coalesce(sum(b), 0) AS b FROM spend WHERE period = ? AND who <> '*'").bind(month),
  ]);
  const n = kept.results[0].n, was = h.results[0], {a, b} = ops.results[0];
  // (the month's peak of every account's bytes together, as R2 bills the most held each day)
  const {peak} = await env.DB.prepare(`INSERT INTO spend (period, who, peak) VALUES (?1, '*', ?2)
      ON CONFLICT (period, who) DO UPDATE SET peak = max(peak, excluded.peak) RETURNING peak`).bind(month, n).first();
  const usd = bill({peak, a, b}, at), sticky = was?.mode === 'stopped' || was?.why === 'mismatch';
  const [mode, why] = b >= WATCH * B.b ? ['resting', 'reads'] : a >= WATCH * B.a ? ['readonly', 'writes']
    : n >= WATCH * L.total ? ['readonly', 'space'] : usd >= WATCH * L.usd ? ['readonly', 'cost'] : [null, ''];
  const state = {mode: sticky ? was.mode : mode, a, b, bytes: n, peak, usd: Math.round(usd * 100) / 100};
  if (!sticky && (was?.mode !== mode || (mode && was.why !== why))) {
    if (mode) {
      await stop(env, mode, why, t);
      console.error(`PROBLEM The Crate's cloud is now ${mode} (${why} past ${WATCH * 100}%):`, JSON.stringify(state));
    } else {
      await env.DB.prepare("DELETE FROM halt WHERE id = 1 AND mode <> 'stopped' AND why <> 'mismatch'").run();
      console.log('The Crate\'s cloud is open again:', JSON.stringify(state));
    }
  }
  // (each account at 80% of its limit, and at it, told once a month for each limit it has: its bell; never the
  // administrator, who has none)
  const mine = costSql('max(coalesce(s.peak, 0), u.bytes_used)', 'coalesce(s.a, 0)', 'coalesce(s.b, 0)', at), cap = 'coalesce(u.cap_usd, ?3)';
  await env.DB.batch([
    ['warn', `'You''ve used 80% of this month''s $' || printf('%g', ${cap}) || '.'`, `${mine} >= ${WARN} * ${cap}`],
    ['limit', `'You''ve reached this month''s $' || printf('%g', ${cap}) || ' limit.'`, `${mine} + ${PRICE.b} > ${cap}`],
  ].map(([kind, text, when]) => env.DB.prepare(`INSERT INTO inbox (user_id, at, kind, text, ref)
      SELECT u.id, ?2, '${kind}', ${text}, ?1 || ':' || ${cap} FROM users u LEFT JOIN spend s ON s.period = ?1 AND s.who = u.id
      WHERE ${cap} > 0 AND ${when} AND coalesce(lower(u.email) <> ?4, 1) ON CONFLICT (user_id, kind, ref) DO NOTHING`)
      .bind(month, t, L.perUser, adminBind(env))));
  // (rows older than last month go)
  const last = new Date(Date.UTC(at.getUTCFullYear(), at.getUTCMonth() - 1, 1)).toISOString().slice(0, 7);
  await env.DB.batch([env.DB.prepare('DELETE FROM spend WHERE period < ?').bind(last),
    env.DB.prepare('DELETE FROM spend_all WHERE period < ?').bind(last)]);
  // (a file on its way when its account went keeps its row, deleted again each run, until it can't land any more)
  const {results} = await env.DB.prepare('SELECT key, until FROM orphans ORDER BY until IS NOT NULL, key LIMIT 5000').all();
  for (let i = 0; i < results.length; i += 1000) {
    const some = results.slice(i, i + 1000);
    await env.BUCKET.delete(some.map(r => r.key));
    const done = some.filter(r => !r.until || r.until < t).map(r => r.key);
    if (done.length) await env.DB.prepare('DELETE FROM orphans WHERE key IN (SELECT value FROM json_each(?))').bind(JSON.stringify(done)).run();
  }
  const audit = sticky || (mode === 'resting') ? null : await walk(env, at);
  return {...state, orphans: results.length, ...(audit ? {audit} : {})};
}

const stop = (env, mode, why, t) => env.DB.prepare(`INSERT INTO halt (id, mode, why, at) VALUES (1, ?1, ?2, ?3)
    ON CONFLICT (id) DO UPDATE SET mode = ?1, why = ?2, at = ?3 WHERE halt.mode <> 'stopped'`).bind(mode, why, t).run();

/** Files in R2 that D1 doesn't count, at most this many bytes, before the watch stops uploads (200 MB: under the
 * 0.5 GB limits.js MARGIN_GB keeps free, so the month stays under ACCOUNT_USD even then). */
export const AUDIT_MAX = 200e6;
const AUDIT_PAGES = 3;  // (1,000 files a page, each listing one Class A: about 860 a day, counted as 'audit')
const SETTLED = 3600_000;  // (a file this new may still be on its way: its row comes with it)

/**
 * A few pages of the bucket, on from where the last run stopped: each file must be a blob row of its account's, its
 * lists.json while the account is there, or an orphan. The rest, if over an hour old, is space nobody counts: its bytes
 * added up over the walk, and past AUDIT_MAX the cloud takes nothing new (PROBLEM in the log; nothing is deleted).
 */
async function walk(env, at) {
  const t = Math.floor(at / 1000);
  let au = await env.DB.prepare('SELECT cursor, found FROM audit WHERE id = 1').first();
  if (!au) {
    await env.DB.prepare('INSERT OR IGNORE INTO audit (id, cursor, found, started) VALUES (1, NULL, 0, ?)').bind(t).run();
    au = {cursor: null, found: 0};
  }
  const bucket = r2(env, 'audit');
  let cursor = au.cursor || undefined, found = au.found, files = 0, stray = [];
  try {
    for (let p = 0; p < AUDIT_PAGES; p++) {
      const l = await bucket.list({cursor, limit: 1000});
      files += l.objects.length;
      if (l.objects.length) {
        const {results} = await env.DB.prepare(`SELECT value AS key FROM json_each(?1) k
            WHERE NOT EXISTS (SELECT 1 FROM orphans o WHERE o.key = k.value)
              AND NOT EXISTS (SELECT 1 FROM blobs b WHERE b.user_id = substr(k.value, 3, 32) AND b.sha = substr(k.value, 36))
              AND NOT (substr(k.value, 36) = 'lists.json' AND EXISTS (SELECT 1 FROM users WHERE id = substr(k.value, 3, 32)))`)
          .bind(JSON.stringify(l.objects.map(o => o.key))).all();
        const odd = new Set(results.map(r => r.key));
        for (const o of l.objects) if (odd.has(o.key) && at - new Date(o.uploaded) > SETTLED) { found += o.size; stray.push(o.key); }
      }
      cursor = l.truncated ? l.cursor : undefined;
      if (!cursor) break;
    }
  } catch (err) {
    if (!(err instanceof Refused)) throw err;
    return {skipped: 'over the R2 budget'};
  }
  if (stray.length) console.error('PROBLEM files in R2 that D1 does not count:', stray.length, stray.slice(0, 5).join(' '));
  if (found > Math.min(AUDIT_MAX, Number(env.AUDIT_MAX_BYTES) || AUDIT_MAX)) {  // (a var may lower it: the tests)
    await stop(env, 'readonly', 'mismatch', t);
    console.error(`PROBLEM The Crate's cloud is now readonly (mismatch): ${(found / 1e6).toFixed(0)} MB in R2 that D1 doesn't count. ` +
      'Look (./deploy.sh status), then ./deploy.sh start.');
  }
  await env.DB.prepare('UPDATE audit SET cursor = ?1, found = ?2, started = CASE WHEN ?1 IS NULL THEN ?3 ELSE started END WHERE id = 1')
    .bind(cursor || null, cursor ? found : 0, t).run();
  return {files, found, stray: stray.length};
}

/**
 * The bucket, counted for one account: get (Class B), put and list (Class A), delete (free at R2: never counted or
 * refused, so space can always be given back). Past the budget each throws Refused before any R2 call.
 * No multipart: one put takes a whole file (a Worker's request body tops out at 100 MB, under R2's 5 GB put).
 */
export function r2(env, who) {
  const counted = (a, b, call) => async (...args) => {
    const no = await spend(env, who, a, b);
    if (no) throw new Refused(no);
    return call(...args);
  };
  return {
    get: counted(0, 1, (key, opts) => env.BUCKET.get(key, opts)),
    put: counted(1, 0, (key, value, opts) => env.BUCKET.put(key, value, opts)),
    list: counted(1, 0, opts => env.BUCKET.list(opts)),
    delete: keys => env.BUCKET.delete(keys),
  };
}
