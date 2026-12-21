// The phone's Sign out (m.html signOut): it leaves only once the cloud has ended the session. With no signal it says
// so and stays signed in (never a sign-in page that only looks signed out). Signed out, the kept song list and
// playlists go so nothing of the account shows; saved sounds and edits still waiting stay for its next sign-in; the
// email and password form shows in the app itself.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };

function phone(answer) {
  const btn = {disabled: false}, toasts = [], calls = [], location = {href: '/m/'}, shown = [];
  const kv = new Map([['songs', {songs: [1]}], ['lists', {lists: []}], ['taken', {a: 1}], ['skew', 0]]), edits = [{n: 1, f: 'a'}];
  const api = async (path, body) => { calls.push([path, body]); return answer(); };
  const del = async (st, k) => { assert.equal(st, 'kv'); kv.delete(k); };
  const signOut = new Function('$', 'api', 'del', 'toast', 'location', 'API', 'signedOut', cut('async function signOut()', "$('#acctOut').onclick") +
    '\nreturn signOut;')(() => btn, api, del, t => toasts.push(t), location, '', () => shown.push(1));
  return {signOut, btn, toasts, calls, location, kv, edits, shown};
}

test('no signal: says so, stays signed in, keeps everything', async () => {
  const p = phone(() => { throw new TypeError('Failed to fetch'); });
  await p.signOut();
  assert.deepEqual(p.calls, [['/auth/signout', {}]]);
  assert.equal(p.location.href, '/m/');
  assert.equal(p.shown.length, 0);
  assert.equal(p.btn.disabled, false);
  assert.match(p.toasts[0], /needs the cloud/);
  assert.ok(p.kv.has('songs') && p.kv.has('lists'));
});

test('signed out in the cloud: the list goes, the sounds and waiting edits stay, on to sign in', async () => {
  const p = phone(() => ({ok: true}));
  await p.signOut();
  assert.equal(p.shown.length, 1);  // (the email and password form, in the app itself)
  assert.equal(p.location.href, '/m/');
  assert.ok(!p.kv.has('songs') && !p.kv.has('lists'));
  assert.ok(p.kv.has('taken'));
  assert.equal(p.edits.length, 1);
  assert.equal(p.toasts.length, 0);
});

test('the in-app form signs in with email and password, then reloads', async () => {
  const el = {}, $ = id => (el[id] ||= {hidden: true, value: '', textContent: '', disabled: false, focus() {}});
  const calls = [], location = {reloaded: 0, reload() { this.reloaded++; }};
  $('#siEmail').value = ' dj@example.com '; $('#siPw').value = 'right password';
  const api = async (path, body) => { calls.push([path, body]); if (body.password !== 'right password') { const e = new Error("That email and password don't match."); e.status = 401; throw e; } return {ok: true}; };
  new Function('$', 'api', 'location', 'localStorage', cut("$('#siF').onsubmit", 'async function openInbox()'))($, api, location, {setItem() {}});
  await $('#siF').onsubmit({preventDefault() {}});
  assert.deepEqual(calls, [['/auth/password', {email: 'dj@example.com', password: 'right password'}]]);
  assert.equal(location.reloaded, 1);
  assert.equal($('#siPw').value, '');
  $('#siPw').value = 'wrong';
  await $('#siF').onsubmit({preventDefault() {}});
  assert.equal($('#siErr').hidden, false);
  assert.match($('#siErr').textContent, /don't match/);
  assert.equal($('#siGo').disabled, false);
});

test('signed out (401) shows the form, never a page to leave to', () => {
  assert.ok(html.includes("if (r.status === 401 && !path.startsWith('/auth/')) signedOut();"));
  assert.ok(!html.includes("'/signin?next=/m/'"));
  assert.match(html, /<section id="signin" hidden><form id="siF">/);
});

test('an approved address with no password: the form turns into Create password, typed twice, then signs in', async () => {
  const el = {}, $ = id => (el[id] ||= {hidden: true, value: '', textContent: '', disabled: false, focus() {}});
  const calls = [], location = {reloaded: 0, reload() { this.reloaded++; }};
  $('#siEmail').value = 'new@example.com'; $('#siPw').value = 'a guess';
  const api = async (path, body) => {
    calls.push(body);
    if (!body.create) { const e = new Error('Create your password.'); e.status = 409; e.data = {error: 'Create your password.', create: true}; throw e; }
    return {ok: true};
  };
  new Function('$', 'api', 'location', 'localStorage', cut("$('#siF').onsubmit", 'async function openInbox()'))($, api, location, {setItem() {}});
  await $('#siF').onsubmit({preventDefault() {}});
  assert.deepEqual([$('#siPw2').hidden, $('#siPw').value, $('#siGo').textContent, $('#siErr').textContent], [false, '', 'Create password', 'Create your password.']);
  assert.equal(location.reloaded, 0);
  $('#siPw').value = $('#siPw2').value = 'new-secret-1';
  await $('#siF').onsubmit({preventDefault() {}});
  assert.deepEqual(calls[1], {email: 'new@example.com', password: 'new-secret-1', create: true, confirm: 'new-secret-1'});
  assert.equal(location.reloaded, 1);
});

test('Create password refused (claimed meanwhile): back to the usual sign-in form', async () => {
  const el = {}, $ = id => (el[id] ||= {hidden: true, value: '', textContent: '', disabled: false, focus() {}});
  $('#siEmail').value = 'new@example.com'; $('#siPw').value = 'a guess';
  const api = async (path, body) => {
    const e = new Error(body.create ? "That email and password don't match." : 'Create your password.');
    e.status = body.create ? 401 : 409; e.data = body.create ? {} : {create: true}; throw e;
  };
  new Function('$', 'api', 'location', 'localStorage', cut("$('#siF').onsubmit", 'async function openInbox()'))($, api, {reload() {}}, {setItem() {}});
  await $('#siF').onsubmit({preventDefault() {}});
  $('#siPw').value = $('#siPw2').value = 'new-secret-1';
  await $('#siF').onsubmit({preventDefault() {}});
  assert.deepEqual([$('#siF').create, $('#siPw2').hidden, $('#siEmail').readOnly, $('#siGo').textContent, $('#siPw').placeholder],
    [false, true, false, 'Sign in', 'Password']);
  assert.match($('#siErr').textContent, /don't match/);
});

test('Approve shows no link to send anywhere: the phone page and Your account', () => {
  // (the one link on Your account is Forgot their password's Send new sign-in link, on purpose: its handler left out)
  const auth = readFileSync(new URL('../src/auth.js', import.meta.url), 'utf8');
  const rest = auth.replace(/for \(const b of document\.querySelectorAll\('\[data-reset\]'\)\)[\s\S]*?\n    \};\n/, '');
  assert.ok(rest.length < auth.length, 'the reset handler');
  assert.doesNotMatch(html + rest, /Send link|data-link|r\.link\b/);
});
