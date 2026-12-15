// Sign-in, one user never reaching another's songs, sync with conflicts, undo/swap, quota, media, account delete.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {start, signIn, connectMac, sha} from './harness.mjs';

let env;
before(async () => { env = await start({PLANS: JSON.stringify({free: {bytes: 50_000, songs: 3, features: ['cloud', 'phone', 'offline']}})}); });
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

test('plan limits: space and songs, checked on the server; space comes back', async () => {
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
  for (const t of ['songs', 'blobs', 'sessions', 'edits'])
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
  // edits the Mac took, over 30 days old, go
  await env.db.prepare('UPDATE edits SET t = t - 40 * 86400').run();
  const seq = (await mac('/api/mac/state')).data.last;
  await mac('/api/mac/songs', {method: 'POST', json: {ack: seq, songs: []}});
  const id = (await env.db.prepare("SELECT id FROM users WHERE email = 'more@example.com'").first()).id;
  assert.equal((await env.db.prepare('SELECT count(*) n FROM edits WHERE user_id = ?').bind(id).first()).n, 0);
});
