// Sign-in, one user never reaching another's songs, sync with conflicts, undo/swap, quota, media, account delete.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac, sha} from './harness.mjs';

let env;
before(async () => { env = await start({MAX_GB: '0.00005', MAX_SONGS: '3'}); });  // (about 53 kB, 3 songs)
after(() => env.stop());

const pad = (ms, name = '') => ({ms, name, color: '#28e214'});
const pads8 = (...xs) => [...xs, ...Array(8 - xs.length).fill(null)];

async function upload(mac, data, kind) {
  const s = await sha(data);
  const r = await mac(`/api/mac/blob?sha=${s}&kind=${kind}`, {method: 'PUT', raw: data,
    headers: {'Content-Type': 'application/octet-stream', 'Content-Length': String(Buffer.byteLength(data))}});
  return {s, r};
}

async function user(email) {
  const web = await signIn(env, email), mac = await connectMac(env, web);
  return {web, mac};
}

test('sign-in: email link works once; another site cannot post; next stays on this site', async () => {
  const c = env.client();
  await c('/auth/email', {method: 'POST', form: {email: 'once@example.com', next: 'https://evil.test/'}});
  const {link} = await env.db.prepare("SELECT link FROM outbox WHERE email = 'once@example.com'").first();
  const t = new URL(link).searchParams.get('t');
  const r = await c('/auth/link', {method: 'POST', form: {t}});
  assert.equal(r.status, 303);
  assert.ok(!r.headers.get('Location').includes('evil'));
  assert.equal((await env.client()('/auth/link', {method: 'POST', form: {t}})).status, 400);
  const x = await c('/m/api/review', {method: 'POST', json: {f: 'a'}, headers: {Origin: 'https://evil.test'}});
  assert.equal(x.status, 403);
  const y = await c('/m/api/songs', {headers: {'Sec-Fetch-Site': 'cross-site'}});
  assert.equal(y.status, 403);
  assert.equal((await env.client()('/m/api/songs')).status, 401);
});

test('Google sign-in: state, nonce and audience are checked', async () => {
  const go = async (claims, {state} = {}) => {
    const c = env.client();
    const r = await c('/auth/google?next=/m/');
    const q = new URL(r.headers.get('Location')).searchParams;
    assert.equal(q.get('code_challenge_method'), 'S256');
    env.idp.claims = {iss: 'https://accounts.google.com', aud: 'gid', sub: 'g-1', email: 'g@example.com', email_verified: true,
      iat: Math.floor(Date.now() / 1000), exp: Math.floor(Date.now() / 1000) + 300, nonce: q.get('nonce'), ...claims};
    return c(`/auth/google/callback?code=x&state=${state ?? q.get('state')}`);
  };
  assert.equal((await go({})).status, 303);
  assert.equal(env.idp.form.code_verifier.length > 40, true);
  assert.equal((await go({nonce: 'other'})).status, 400);
  assert.equal((await go({aud: 'someone-else'})).status, 400);
  assert.equal((await go({}, {state: 'forged'})).status, 400);
  assert.equal((await go({iss: 'https://evil.test'})).status, 400);
  // Google vouches only for Gmail and Workspace (hd) addresses: any other is kept off the account
  const other = await env.db.prepare("SELECT count(*) n FROM users WHERE email = 'g@example.com'").first();
  assert.equal(other.n, 0);
  assert.equal((await go({sub: 'g-2', email: 'w@corp.test', hd: 'corp.test'})).status, 303);
  const a = await signIn(env, 'w@corp.test');
  const ids = await env.db.prepare("SELECT count(*) n FROM users WHERE email = 'w@corp.test'").first();
  assert.equal(ids.n, 1);
  assert.equal((await a('/api/me')).data.email, 'w@corp.test');
});

test('a token is only for the Mac and a cookie only for the phone', async () => {
  const {web, mac} = await user('kinds@example.com');
  assert.equal((await mac('/m/api/songs')).status, 401);
  assert.equal((await web('/api/mac/state')).status, 401);
  assert.equal((await mac('/api/mac/state')).status, 200);
});

test('one account never reaches another account\'s songs, files or edits', async () => {
  const a = await user('a1@example.com'), b = await user('b1@example.com');
  const {s: aac} = await upload(a.mac, 'aac-bytes-of-a', 'aac');
  const put = await a.mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'Secret.aiff', hash: 'h1', meta: {t: 'Secret'},
    cues: {'hot:A': pad(1000)}, aac}]}});
  assert.deepEqual(put.data.bad, []);
  // B sees nothing of A's
  assert.deepEqual((await b.web('/m/api/songs')).data.songs, []);
  assert.equal((await b.web('/m/api/pack?f=Secret.aiff')).status, 404);
  assert.equal((await b.web('/m/aac?f=Secret.aiff')).status, 404);
  const sy = await b.web('/m/api/sync', {method: 'POST', json: {edits: [{id: 'b-e1', f: 'Secret.aiff', t: 1,
    base: {pads: pads8(), mem: []}, pads: pads8(pad(5)), mem: []}]}});
  assert.deepEqual(sy.data.bad, ['b-e1']);
  // B's Mac can't point a song at A's uploaded file, nor take A's state
  const steal = await b.mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'x', hash: 'h', aac}]}});
  assert.equal(steal.data.bad[0].error, 'aac not uploaded');
  assert.deepEqual((await b.mac('/api/mac/state')).data.songs, {});
  assert.deepEqual((await b.mac('/api/mac/edits?since=0')).data.edits, []);
  // A's signed file address doesn't open with B's id in it
  const loc = (await a.web('/m/aac?f=Secret.aiff')).headers.get('Location');
  const bId = (await env.db.prepare("SELECT id FROM users WHERE email = 'b1@example.com'").first()).id;
  assert.equal((await b.web(loc.replace(/u=[0-9a-f]+/, `u=${bId}`))).status, 403);
  assert.equal((await a.web(loc)).data, 'aac-bytes-of-a');
});

test("a phone's edits made for one account are taken by no other signed in there since (another tab)", async () => {
  const a = await user('tab-a@example.com'), b = await user('tab-b@example.com');
  await b.mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'Same.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}}]}});
  const aId = (await a.web('/m/api/songs')).data.who, bId = (await b.web('/m/api/songs')).data.who;
  const e = id => ({id, f: 'Same.mp3', t: Date.now() / 1000, base: {pads: pads8(pad(1000, 'A')), mem: []},
    pads: pads8(pad(1000, 'A'), pad(2000, 'B')), mem: []});
  const r = await b.web('/m/api/sync', {method: 'POST', json: {who: aId, edits: [e('ta1')]}});
  assert.equal(r.status, 409);
  assert.equal(r.data.account, bId);  // (the phone asks for its list again: its edits then wait for their own account)
  assert.equal((await env.db.prepare("SELECT count(*) n FROM edits WHERE id = 'ta1'").first()).n, 0);
  assert.equal((await b.web('/m/api/pack?f=Same.mp3')).data.cues.pads[1], null);
  // its own (and an older phone's, saying none): taken
  assert.deepEqual((await b.web('/m/api/sync', {method: 'POST', json: {who: bId, edits: [e('tb1')]}})).data.done, ['tb1']);
  assert.deepEqual((await b.web('/m/api/sync', {method: 'POST', json: {edits: [e('tb2')]}})).data.done, ['tb2']);
});

test('phone sync: merged per pad, each edit once, conflicts newest wins, undo and swap', async () => {
  const {web, mac} = await user('sync@example.com');
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'S.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  const e1 = {id: 'e1', f: 'S.mp3', t: Date.now() / 1000, base, pads: pads8(pad(1000, 'A'), pad(2000, 'B')), mem: []};
  const r1 = await web('/m/api/sync', {method: 'POST', json: {edits: [e1]}});
  assert.deepEqual(r1.data.done, ['e1']);
  assert.equal(r1.data.packs['S.mp3'].pads[1].s, 2);
  const again = await web('/m/api/sync', {method: 'POST', json: {edits: [e1]}});
  assert.deepEqual(again.data.done, ['e1']);
  assert.equal((await env.db.prepare("SELECT count(*) n FROM edits WHERE id = 'e1'").first()).n, 1);

  // the Mac moves pad A (it took e1: ack), and a phone that was offline moved it too, later: the phone wins
  const ed = (await mac('/api/mac/edits?since=0')).data;
  assert.equal(ed.edits.length, 1);
  await mac('/api/mac/songs', {method: 'POST', json: {ack: ed.edits[0].seq,
    songs: [{f: 'S.mp3', hash: 'h2', cues: {'hot:A': pad(1500, 'A'), 'hot:B': pad(2000, 'B')}}]}});
  const e2 = {id: 'e2', f: 'S.mp3', t: Date.now() / 1000 + 5, base: {pads: pads8(pad(1000, 'A'), pad(2000, 'B')), mem: []},
    pads: pads8(pad(3000, 'A'), pad(2000, 'B')), mem: []};
  const r2 = await web('/m/api/sync', {method: 'POST', json: {edits: [e2]}});
  assert.equal(r2.data.conflicts.length, 1);
  assert.equal(r2.data.conflicts[0].key, 'hot:A');
  assert.equal(r2.data.conflicts[0].lost.ms, 1500);
  assert.equal(r2.data.packs['S.mp3'].pads[0].ms, 3000);
  // an older phone edit loses to the Mac's newer one
  const e3 = {id: 'e3', f: 'S.mp3', t: 1, base: {pads: pads8(pad(1000, 'A'), pad(2000, 'B')), mem: []},
    pads: pads8(pad(1000, 'A'), pad(2500, 'B2')), mem: []};
  await mac('/api/mac/songs', {method: 'POST', json: {ack: 999999,
    songs: [{f: 'S.mp3', hash: 'h3', cues: {'hot:A': pad(3000, 'A'), 'hot:B': pad(2200, 'B')}}]}});
  const r3 = await web('/m/api/sync', {method: 'POST', json: {edits: [e3]}});
  assert.equal(r3.data.conflicts[0].mine, false);
  assert.equal(r3.data.packs['S.mp3'].pads[1].ms, 2200);

  // swap takes the other value of that slot; undo puts the whole edit back
  const sw = await web('/m/api/swap', {method: 'POST', json: {id: 'e3', key: 'hot:B'}});
  assert.equal(sw.data.packs['S.mp3'].pads[1].ms, 2500);
  const un = await web('/m/api/undo', {method: 'POST', json: {id: 'e2'}});
  assert.equal(un.data.packs['S.mp3'].pads[0].ms, 1500);
  assert.equal((await web('/m/api/undo', {method: 'POST', json: {id: 'nope'}})).status, 400);
  // the Mac gets the undo and swap as edits of their own, in the phone's form
  const all = (await mac('/api/mac/edits?since=0')).data.edits.map(e => e.source);
  assert.deepEqual(all, ['phone', 'phone', 'phone', 'swap', 'undo']);

  // a Mac push that hasn't taken the newest phone edits keeps them on top
  const last = (await mac('/api/mac/edits?since=0')).data.edits;
  await mac('/api/mac/songs', {method: 'POST', json: {ack: last[2].seq,
    songs: [{f: 'S.mp3', hash: 'h4', cues: {'hot:A': pad(3000, 'A'), 'hot:B': pad(2200, 'B')}}]}});
  const p = (await web('/m/api/pack?f=S.mp3')).data.cues.pads;
  assert.equal(p[0].ms, 1500);
  assert.equal(p[1].ms, 2500);

  // reviews
  assert.equal((await web('/m/api/review', {method: 'POST', json: {f: 'S.mp3', ok: true}})).status, 200);
  assert.ok((await mac('/api/mac/edits?since=0')).data.reviews['S.mp3'] > 0);
});

test('limits: space and songs, checked on the server; space comes back', async () => {
  const {mac} = await user('quota@example.com');
  const big = 'x'.repeat(30_000);
  assert.equal((await upload(mac, big, 'aac')).r.status, 200);
  assert.equal((await upload(mac, big.replace(/^x/, 'y'), 'aac')).r.status, 413);
  // a file that doesn't match its sha is refused and its space given back
  const bad = await mac(`/api/mac/blob?sha=${'0'.repeat(64)}&kind=wave`, {method: 'PUT', raw: 'abc',
    headers: {'Content-Length': '3'}});
  assert.equal(bad.status, 400);
  assert.equal((await mac('/api/mac/state')).data.bytes, 30_000);
  const songs = [1, 2, 3, 4].map(i => ({f: `${i}.mp3`, hash: 'h'}));
  const r = await mac('/api/mac/songs', {method: 'POST', json: {songs}});
  assert.deepEqual(r.data.bad.map(b => b.error), ['song limit']);
  // gc: an unused file older than 10 minutes leaves R2 and its space comes back
  await env.db.prepare('UPDATE blobs SET created = created - 3600').run();
  const g = await mac('/api/mac/gc', {method: 'POST'});
  assert.equal(g.data.removed, 1);
  assert.equal((await mac('/api/mac/state')).data.bytes, 0);
});

test('media: ranges, expiry, and every response has the security headers', async () => {
  const {web, mac} = await user('media@example.com');
  const {s: aac} = await upload(mac, '0123456789', 'aac');
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'M.m4a', hash: 'h', aac}]}});
  const loc = (await web('/play?f=M.m4a')).headers.get('Location');
  const part = await web(loc, {headers: {Range: 'bytes=2-5'}});
  assert.equal(part.status, 206);
  assert.equal(part.data, '2345');
  assert.equal(part.headers.get('Content-Range'), 'bytes 2-5/10');
  const tail = await web(loc, {headers: {Range: 'bytes=-3'}});  // (the last 3 bytes: Safari asks this way)
  assert.equal(tail.data, '789');
  assert.equal(tail.headers.get('Content-Range'), 'bytes 7-9/10');
  assert.equal(tail.headers.get('Content-Length'), '3');
  assert.equal((await web(loc.replace(/e=\d+/, 'e=1'))).status, 403);
  assert.match(part.headers.get('Content-Security-Policy'), /frame-ancestors 'none'/);
  assert.equal(part.headers.get('X-Content-Type-Options'), 'nosniff');
});

test('deleting an account takes every row and file with it', async () => {
  const {web, mac} = await user('gone@example.com');
  const {s: aac} = await upload(mac, 'gone-bytes', 'aac');
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'G.mp3', hash: 'h', aac}]}});
  const id = (await env.db.prepare("SELECT id FROM users WHERE email = 'gone@example.com'").first()).id;
  assert.equal((await web('/api/account/delete', {method: 'POST'})).status, 200);
  assert.equal(await env.bucket.get(`u/${id}/${aac}`), null);
  for (const t of ['songs', 'blobs', 'sessions', 'edits', 'device_codes'])
    assert.equal((await env.db.prepare(`SELECT count(*) n FROM ${t} WHERE user_id = ?`).bind(id).first()).n, 0);
  assert.equal((await mac('/api/mac/state')).status, 401);
});

test('connecting a Mac: the code is typed, never filled in; a Mac token cannot approve; one address is limited', async () => {
  const {web, mac} = await user('link@example.com');
  const page = await web('/link?code=WXYZ-KLMN');
  assert.equal(page.status, 200);
  assert.ok(!page.data.includes('WXYZ-KLMN'));
  assert.equal((await mac('/link', {method: 'POST', form: {code: 'WXYZ-KLMN'}})).status, 401);
  // the email link page shows which address it signs into
  const c = env.client();
  await c('/auth/email', {method: 'POST', form: {email: 'shown@example.com'}});
  const {link} = await env.db.prepare("SELECT link FROM outbox WHERE email = 'shown@example.com'").first();
  assert.match((await c(new URL(link).pathname + new URL(link).search)).data, /shown@example\.com/);
  // more than 20 codes an hour from one address: refused
  const d = env.client();
  let last;
  for (let i = 0; i < 21; i++) last = await d('/auth/device', {method: 'POST', json: {}, headers: {Origin: undefined}});
  assert.equal(last.status, 429);
  await env.db.prepare("UPDATE device_codes SET ip = 'elsewhere'").run();  // (the other tests share this address)
});

test('connecting a Mac from the same network: one tap; from anywhere else the code is still typed', async () => {
  const web = await signIn(env, 'onetap@example.com'), mac = env.client();
  const home = {'CF-Connecting-IP': '2001:db8:5:6::10'}, phone = {'CF-Connecting-IP': '2001:db8:5:6:aaaa::7'};
  const d = (await mac('/auth/device', {method: 'POST', json: {label: 'Alex Mac'}, headers: {Origin: undefined, ...home}})).data;
  // not signed in yet: sign-in comes back to this same code
  const out = await env.client()(`/link?code=${d.user_code}`, {headers: phone});
  assert.equal(out.headers.get('Location'), '/signin?next=' + encodeURIComponent(`/link?code=${d.user_code}`));
  // the same home network (IPv6 /64): its code is filled in with one Connect button, with the code or without
  for (const path of [`/link?code=${d.user_code}`, '/link']) {
    const p = (await web(path, {headers: phone})).data;
    assert.match(p, /<input type="hidden" name="code" value="[A-Z]{4}-[A-Z]{4}">/);
    assert.ok(p.includes(d.user_code) && p.includes('Alex Mac') && p.includes('Connect this Mac'));
  }
  // anywhere else: nothing filled in, not even when the link names the code (someone else's code can't be slipped in)
  for (const path of [`/link?code=${d.user_code}`, '/link'])
    assert.ok(!(await web(path, {headers: {'CF-Connecting-IP': '198.51.100.9'}})).data.includes(d.user_code));
  // the one tap connects it
  assert.equal((await web('/link', {method: 'POST', form: {code: d.user_code}, headers: phone})).status, 200);
  assert.ok((await mac('/auth/device/token', {method: 'POST', json: {device_code: d.device_code}})).data.token);
  assert.ok(!(await web('/link', {headers: phone})).data.includes(d.user_code));  // (used: gone from the page)
  // two Macs waiting on one network: neither is guessed
  const a = (await mac('/auth/device', {method: 'POST', json: {label: 'A'}, headers: {Origin: undefined, ...home}})).data;
  const b = (await mac('/auth/device', {method: 'POST', json: {label: 'B'}, headers: {Origin: undefined, ...home}})).data;
  const both = (await web('/link', {headers: phone})).data;
  assert.ok(!both.includes(a.user_code) && !both.includes(b.user_code));
  assert.ok((await web(`/link?code=${b.user_code}`, {headers: phone})).data.includes(b.user_code));
  await env.db.prepare('DELETE FROM device_codes WHERE user_id IS NULL').run();
});

test('the sign-in page fills in the email the Mac sent along (in the #fragment, never sent to the cloud)', async () => {
  const p = (await env.client()('/signin?next=' + encodeURIComponent('/link?code=ABCD-EFGH'))).data;
  assert.match(p, /location\.hash/);
  assert.match(p, /name="next" value="\/link\?code=ABCD-EFGH"/);
});

test("Sign in your phone from the Mac: only a Mac's token; one use, 10 minutes, 20 an hour; the phone is that account", async () => {
  const {web, mac} = await user('phonein@example.com');
  // a browser's session, or nothing at all: refused (it is the Mac's; a browser has /auth/code/new)
  assert.equal((await web('/api/mac/code', {method: 'POST', json: {}})).status, 401);
  assert.equal((await env.client()('/api/mac/code', {method: 'POST', json: {}, headers: {Origin: undefined}})).status, 401);
  const r = await mac('/api/mac/code', {method: 'POST', json: {}});
  assert.equal(r.status, 200);
  assert.match(r.data.code, /^[A-Z]{4}-[A-Z]{4}$/);
  assert.equal(r.data.url, 'https://crate.test/m/');
  assert.equal(r.data.minutes, 10);
  const row = await env.db.prepare('SELECT user_id, created, expires FROM signin_codes WHERE hash = ?').bind(await sha('signin|' + r.data.code)).first();
  assert.equal(row.expires - row.created, 600);
  // typed on the phone: signed in as this account, once
  const ph = env.client();
  assert.equal((await ph('/auth/code', {method: 'POST', form: {code: r.data.code, next: '/m/'}})).status, 303);
  assert.equal((await ph('/api/me')).data.email, 'phonein@example.com');
  assert.equal((await env.client()('/auth/code', {method: 'POST', form: {code: r.data.code}})).status, 400);
  // run out: refused
  const old = (await mac('/api/mac/code', {method: 'POST', json: {}})).data.code;
  await env.db.prepare('UPDATE signin_codes SET expires = ? WHERE hash = ?').bind(Math.floor(Date.now() / 1000) - 1, await sha('signin|' + old)).run();
  assert.equal((await env.client()('/auth/code', {method: 'POST', form: {code: old}})).status, 400);
  // a new one replaces the one before
  const a = (await mac('/api/mac/code', {method: 'POST', json: {}})).data.code, b = (await mac('/api/mac/code', {method: 'POST', json: {}})).data.code;
  assert.equal((await env.client()('/auth/code', {method: 'POST', form: {code: a}})).status, 400);
  // 20 an hour, the Mac's and the browser's together
  let last;
  for (let i = 0; i < 20; i++) last = await mac('/api/mac/code', {method: 'POST', json: {}});
  assert.equal(last.status, 429);
  assert.equal((await web('/auth/code/new', {method: 'POST'})).status, 429);
  assert.ok(b);
  await env.db.prepare("DELETE FROM throttle WHERE key LIKE 'code%'").run();
});

test('cloud edits: no-op edits are not sent to the Mac; taken-back reviews reach it; Mac times date its slots; old taken edits pruned', async () => {
  const {web, mac} = await user('more@example.com');
  const t0 = Math.floor(Date.now() / 1000);
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'T.mp3', hash: 'h', cues: {'hot:A': pad(1000, 'A')}}]}});
  const base = {pads: pads8(pad(1000, 'A')), mem: []};
  await web('/m/api/sync', {method: 'POST', json: {edits: [{id: 'n1', f: 'T.mp3', t: t0, base, pads: base.pads, mem: [],
    junk: 'x'.repeat(1000)}]}});
  assert.equal((await mac('/api/mac/edits?since=0')).data.edits.length, 0);
  // the Mac says when it changed pad A: an older phone edit made after that upload still loses only if older than that
  await mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'T.mp3', hash: 'h2', cues: {'hot:A': pad(1500, 'A')},
    times: {'hot:A': t0 - 100}}]}});
  const r = await web('/m/api/sync', {method: 'POST', json: {edits: [{id: 'n2', f: 'T.mp3', t: t0 - 50, base,
    pads: pads8(pad(3000, 'A')), mem: []}]}});
  assert.equal(r.data.packs['T.mp3'].pads[0].ms, 3000);
  // review, then take it back: the Mac sees the taking back as a negative time
  await web('/m/api/review', {method: 'POST', json: {f: 'T.mp3', ok: true}});
  await web('/m/api/review', {method: 'POST', json: {f: 'T.mp3', ok: false}});
  assert.ok((await mac('/api/mac/edits?since=0')).data.reviews['T.mp3'] < 0);
  assert.equal((await web('/m/api/songs')).data.songs[0].ok, 0);
  // the list says whose it is and each sound copy's version (a phone drops one replaced at the same path)
  // ... and none until its sound is up, whatever version the Mac's own details carry (the phone waits for those)
  await env.db.prepare("UPDATE songs SET meta = ? WHERE f = 'T.mp3'").bind(JSON.stringify({t: 'T', v: 'cd'.repeat(8), v2: 'cd'.repeat(8) + '.ef'})).run();
  const before = (await web('/m/api/songs')).data.songs[0];
  assert.deepEqual([before.t, before.v, before.v2], ['T', undefined, undefined]);
  await env.db.prepare("UPDATE songs SET aac = ? WHERE f = 'T.mp3'").bind('ab'.repeat(32)).run();
  const listed = (await web('/m/api/songs')).data;
  assert.equal(listed.songs[0].v, 'ab'.repeat(8));
  assert.match(listed.who, /^[0-9a-f]{32}$/);
  // edits the Mac took, over 30 days old, go
  await env.db.prepare('UPDATE edits SET t = t - 40 * 86400').run();
  const seq = (await mac('/api/mac/state')).data.last;
  await mac('/api/mac/songs', {method: 'POST', json: {ack: seq, songs: []}});
  const id = (await env.db.prepare("SELECT id FROM users WHERE email = 'more@example.com'").first()).id;
  assert.equal((await env.db.prepare('SELECT count(*) n FROM edits WHERE user_id = ?').bind(id).first()).n, 0);
});

test('cloud edits: each slot of an edit goes by its own time, here and on the Mac', async () => {
  const {web, mac} = await user('slots@example.com');
  const now = Date.now() / 1000, shift = 0.05, t = now - 10, day = now - 86400, G = b => ({bpm: 124, t0: b, b0: 1});
  const mem = (s, name) => ({s, name, color: '#28e214'});
  const put = (hash, cues, grid, times) => mac('/api/mac/songs', {method: 'POST', json: {songs: [{f: 'O.mp3', hash, cues, grid, shift, times}]}});
  await put('h', {'hot:A': pad(1000, 'A'), 'mem:5000': pad(5000, 'M'), 'mem:9000': pad(9000, 'N')}, G(0.1));
  await put('h2', {'hot:A': pad(1500, 'Mac A'), 'mem:5000': pad(5000, 'Mac M'), 'mem:9000': pad(9000, 'Mac N')}, G(0.2),
    {'hot:A': now - 100, 'mem:5000': now - 100, 'mem:9000': now - 100, grid: now - 100});
  const base = {pads: pads8(pad(1000, 'A')), mem: [mem(4.95, 'M'), mem(8.95, 'N')]};
  const sent = (id, name, ats, at = t) => web('/m/api/sync', {method: 'POST', json: {edits: [{id, f: 'O.mp3', t: at, ats, base, grid: G(0.3), gbase: G(0.1),
    pads: pads8(pad(3000, name + ' A'), pad(4000, name + ' B')), mem: [mem(4.95, name + ' M'), mem(8.95, name + ' N')]}]}});
  const names = r => { const p = r.data.packs['O.mp3']; return [p.pads[0].name, p.pads[1].name, ...p.mem.map(c => c.name), p.grid.t0]; };
  // pad A, a memory cue and the grid from yesterday, the rest just now: only the rest is newer than the Mac's
  const one = await sent('o1', 'One', {'hot:A': day, 'hot:B': t, 'mem:4951': day, 'mem:8950': t, grid: day, 'hot:Z': t, x: 1, 'hot:C': 'soon'});
  assert.deepEqual(names(one), ['Mac A', 'One B', 'Mac M', 'One N', 0.2]);
  assert.deepEqual(one.data.conflicts.map(c => [c.key, c.mine]), [['hot:A', false], ['mem:5000', false], ['mem:9000', true], ['grid', false]]);
  const [got] = (await mac('/api/mac/edits?since=0')).data.edits;
  assert.deepEqual(got.ats, {'hot:A': day, 'hot:B': t, 'mem:4951': day, 'mem:8950': t, grid: day});
  // what went in is dated by its own time too: another phone's later change to pad B wins, its older one to N doesn't
  assert.deepEqual(names(await sent('o2', 'Two', {'hot:A': day, 'hot:B': now + 999, 'mem:4950': day, 'mem:8950': now - 50, grid: day})),
    ['Mac A', 'Two B', 'Mac M', 'One N', 0.2]);
  // a page from before the times: one for all of it, as before
  assert.deepEqual(names(await sent('o3', 'Three', undefined, now + 5)), ['Three A', 'Three B', 'Three M', 'Three N', 0.3]);
});
