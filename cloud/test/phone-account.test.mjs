// The phone's Sign out (m.html signOut): it leaves only once the cloud has ended the session. With no signal it says
// so and stays signed in (never a sign-in page that only looks signed out). Signed out, the kept song list and
// playlists go so nothing of the account shows; saved sounds and edits still waiting stay for its next sign-in.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };

function phone(answer) {
  const btn = {disabled: false}, toasts = [], calls = [], location = {href: '/m/'};
  const kv = new Map([['songs', {songs: [1]}], ['lists', {lists: []}], ['taken', {a: 1}], ['skew', 0]]), edits = [{n: 1, f: 'a'}];
  const api = async (path, body) => { calls.push([path, body]); return answer(); };
  const del = async (st, k) => { assert.equal(st, 'kv'); kv.delete(k); };
  const signOut = new Function('$', 'api', 'del', 'toast', 'location', 'API', cut('async function signOut()', "$('#acctOut').onclick") +
    '\nreturn signOut;')(() => btn, api, del, t => toasts.push(t), location, '');
  return {signOut, btn, toasts, calls, location, kv, edits};
}

test('no signal: says so, stays signed in, keeps everything', async () => {
  const p = phone(() => { throw new TypeError('Failed to fetch'); });
  await p.signOut();
  assert.deepEqual(p.calls, [['/auth/signout', {}]]);
  assert.equal(p.location.href, '/m/');
  assert.equal(p.btn.disabled, false);
  assert.match(p.toasts[0], /needs the cloud/);
  assert.ok(p.kv.has('songs') && p.kv.has('lists'));
});

test('signed out in the cloud: the list goes, the sounds and waiting edits stay, on to sign in', async () => {
  const p = phone(() => ({ok: true}));
  await p.signOut();
  assert.equal(p.location.href, '/signin?next=/m/');
  assert.ok(!p.kv.has('songs') && !p.kv.has('lists'));
  assert.ok(p.kv.has('taken'));
  assert.equal(p.edits.length, 1);
  assert.equal(p.toasts.length, 0);
});
