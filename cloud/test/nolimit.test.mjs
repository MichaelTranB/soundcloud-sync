// The administrator's own account (ADMIN_EMAIL) has no monthly limit: no cap in meter(), uploads and reads never
// refused for his month, no 80% or limit message, no Ask for more anywhere. Everyone else keeps theirs, and the whole
// cloud's stop (the watch at 90%) holds him too.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac, sha} from './harness.mjs';
import {meterWords, watch} from '../src/spend.js';

const TEXT = "You've reached this month's limit. The app's administrator is covering your costs for now.";
const ADMIN = 'Boss@Example.com';  // (any case: matched as isAdmin does)
let env, boss, pal;
before(async () => {
  env = await start({PER_USER_USD: '0.00002', ADMIN_EMAIL: ADMIN});  // (each account's $0.00002: four uploads)
  boss = await account('boss@example.com');
  pal = await account('pal@example.com');
});
after(() => env.stop());

async function account(email) {
  const web = await signIn(env, email), mac = await connectMac(env, web);
  return {web, mac, id: (await env.db.prepare('SELECT id FROM users WHERE email = ?').bind(email).first()).id};
}
async function upload(mac, data) {
  const s = await sha(data);
  const r = await mac(`/api/mac/blob?sha=${s}&kind=cover`, {method: 'PUT', raw: data,
    headers: {'Content-Type': 'application/octet-stream', 'Content-Length': String(Buffer.byteLength(data))}});
  return {s, r};
}
const w = () => watch({DB: env.db, BUCKET: env.bucket, ADMIN_EMAIL: ADMIN, PER_USER_USD: '0.00002'});
const inbox = id => env.db.prepare("SELECT kind FROM inbox WHERE user_id = ? AND kind IN ('warn', 'limit')").bind(id).all()
  .then(r => r.results.map(x => x.kind).sort());

test('a normal account is still limited: the 5th upload refused, its reads stop, Ask for more offered', async () => {
  for (let i = 0; i < 4; i++) assert.equal((await upload(pal.mac, `pal-${i}`)).r.status, 200);
  const {r} = await upload(pal.mac, 'pal-4');
  assert.equal(r.status, 429);
  assert.equal(r.data.error, TEXT);
  await pal.mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'P.mp3', hash: 'h', cover: (await upload(pal.mac, 'pal-0')).s}]}});
  let last;
  for (let n = 0; n < 10; n++) { last = await pal.web((await pal.web('/art?f=P.mp3')).headers.get('Location')); if (last.status !== 200) break; }
  assert.equal(last.status, 429);
  const c = (await pal.web('/api/me')).data.cost;
  assert.equal(c.cap, 0.00002);
  assert.equal(c.limited, true);
  assert.equal(c.unlimited, undefined);
  assert.match((await pal.web('/link')).data, /id="ask" type="button">Ask for more</);
  assert.equal((await pal.web('/api/ask', {method: 'POST'})).data.sent, true);
  await w();
  assert.deepEqual(await inbox(pal.id), ['limit', 'warn']);
});

test("the administrator's account: no monthly limit for uploads, reads, the meter, the cron or Ask for more", async () => {
  // far past what anyone else may: every upload and every read goes
  const up = [];
  for (let i = 0; i < 12; i++) { const x = await upload(boss.mac, `boss-${i}`); assert.equal(x.r.status, 200, `upload ${i}`); up.push(x.s); }
  await boss.mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'B.mp3', hash: 'h', cover: up[0]}]}});
  for (let n = 0; n < 2; n++) {  // (OPS_B_DAY stays: the day's budget is not the month's limit)
    const art = await boss.web('/art?f=B.mp3');
    assert.equal((await boss.web(art.headers.get('Location'))).status, 200, `read ${n}`);
  }
  // his playlists file goes up too (the putLists room check)
  const lists = {hash: 'b'.repeat(64), lists: [{name: 'A', files: ['a.mp3']}]};
  assert.equal((await boss.mac('/api/mac/lists', {method: 'POST', json: lists})).status, 200);
  const row = await env.db.prepare('SELECT a FROM spend WHERE who = ?').bind(boss.id).first();
  assert.ok(row.a >= 12, `${row.a} writes counted, past his share`);
  // his meter: what he spent, no cap, never warned or limited, nothing to ask
  const me = (await boss.web('/api/me')).data;
  assert.equal(me.admin, true);
  assert.equal(me.cost.cap, null);
  assert.equal(me.cost.unlimited, true);
  assert.equal(me.cost.warn, false);
  assert.equal(me.cost.limited, false);
  assert.ok(me.cost.usd >= 0);
  const st = (await boss.mac('/api/mac/state')).data;
  assert.deepEqual(st.cost, me.cost);
  assert.equal(st.hold, null);  // (his Mac never waits for a month's limit)
  assert.equal(meterWords(me.cost), `$${me.cost.usd} this month`);
  // his account page: the month with no "of $", no Ask for more button; his friends' requests still there to answer
  const page = (await boss.web('/link')).data;
  assert.doesNotMatch(page, /id="ask"/);
  assert.match(page, /id="cost">\$[\d.]+ this month</);
  assert.match(page, /pal@example\.com asked for more/);
  assert.match(page, /data-give="[0-9a-f]{32}">Give \$5 more/);
  assert.equal((await boss.web('/api/ask', {method: 'POST'})).status, 400);  // (and nothing kept if pressed anyway)
  assert.equal((await env.db.prepare('SELECT count(*) n FROM asks WHERE user_id = ?').bind(boss.id).first()).n, 0);
  // the cron: no 80% or limit message for him
  await w();
  assert.deepEqual(await inbox(boss.id), []);
  // his panel: his own row shows no limit, his friend's still does; Give $5 more still lifts the friend
  const panel = (await boss.web('/api/admin/users')).data.users;
  assert.deepEqual(['cap', 'status'].map(k => panel.find(u => u.id === boss.id)[k]), [null, 'ok']);
  assert.deepEqual(['cap', 'status'].map(k => panel.find(u => u.id === pal.id)[k]), [0.00002, 'limited']);
  const give = await boss.web('/api/admin/give', {method: 'POST', json: {id: pal.id, ask: true}});
  assert.equal(give.status, 200);
  assert.ok(give.data.cap > 1);
  assert.equal((await upload(pal.mac, 'pal-4')).r.status, 200);
});

test("the whole cloud's stop holds the administrator too", async () => {
  await env.db.prepare("INSERT INTO halt (id, mode, why, at) VALUES (1, 'readonly', 'cost', 0)").run();
  const {r} = await upload(boss.mac, 'boss-after-halt');
  assert.equal(r.status, 503);
  await env.db.prepare('DELETE FROM halt WHERE id = 1').run();
  assert.equal((await upload(boss.mac, 'boss-after-halt')).r.status, 200);
});

test('a paused administrator is still paused (an explicit pause, not a limit)', () => {
  assert.equal(meterWords({usd: 1, cap: null, unlimited: true, limited: true, paused: true, text: 'Your cloud is paused for now.'}),
    'Your cloud is paused for now.');
});
