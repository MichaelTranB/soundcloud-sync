// Setting The Crate up (src/get.js, GET /get), once let in. Signed out: Sign in (back here after) or Create account, and
// never a step or the install line. Signed in on a Mac: once a release has the disk image (src/release.js), one Download
// for Mac button and four short steps with a picture each, the Terminal line under Other ways; before any release, the
// Terminal line and its three steps. Signed in on a phone: Add to Home Screen's three steps, Open The Crate, Share link.
// Every way in links to it (asking to join, signing in from the front page, Connect a Mac, the approve email, the
// phone's Your account).
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, existsSync} from 'node:fs';
import vm from 'node:vm';
import {start, signIn} from './harness.mjs';
import {LINE, DMG} from '../src/get.js';
import {getIt} from '../src/release.js';
import {safeNext} from '../src/auth.js';
import {inText, inLink} from '../src/signup.js';

let env, jo;
before(async () => {
  env = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'}); env.idp.release = true;
  jo = await signIn(env, 'jo@example.com');
});
after(() => env.stop());

const signedOut = async c => {
  const r = await c('/get');
  assert.equal(r.status, 200);
  assert.match(r.data, /<title>Get The Crate/);
  assert.match(r.data, /<a class="btn go" href="\/signin\?next=\/get">Sign in<\/a>/);
  assert.match(r.data, /<a class="btn" href="\/">Create account<\/a>/);
  assert.doesNotMatch(r.data, /curl|get\.sh|\/get\/mac|<ol|<script|Home Screen|Download/);
};
test('/get signed out (a stranger with the link): Sign in, back to /get, or Create account; no line, no step, no download', async () => {
  await signedOut(env.client());
});

const macPart = html => html.slice(html.indexOf('<div id="mac">'), html.indexOf('<script>'));
const phonePart = html => html.slice(html.indexOf('<div id="phone" hidden>'), html.indexOf('<div id="mac">'));

test('/get signed in: Download for Mac, four steps with a picture each, worded as macOS words its buttons', async () => {
  const r = await jo('/get');
  assert.equal(r.status, 200);
  assert.match(r.data, /<a class="btn go" id="dl" href="\/get\/mac">Download for Mac<\/a>/);
  assert.doesNotMatch(r.data, /Sign in to download/);
  const mac = macPart(r.data), steps = mac.match(/<li>[\s\S]*?<\/li>/g);
  assert.equal(steps.length, 4);
  for (const li of steps) assert.match(li, /<svg /);
  assert.match(steps[0], /<b>Open TheCrate\.dmg<\/b><span>In Downloads\. Drag The Crate onto Applications\.<\/span>/);
  assert.match(steps[1], /<b>Open The Crate<\/b><span>In Applications\. When it says “The Crate” Not Opened, click Done\.<\/span>/);
  assert.match(steps[1], />Move to Trash<[\s\S]*>Done</);  // (macOS's two buttons, Done the red one)
  assert.match(steps[2], /<b>Click Open Anyway<\/b><span>In System Settings, <a href="x-apple\.systempreferences:com\.apple\.preference\.security">Privacy &amp; Security<\/a>, near the bottom\. Type your Mac password\. If it asks once more, click Open\.<\/span>/);
  assert.match(steps[3], /<b>Sign in<\/b><span>In The Crate, click Sign in with your browser, then Connect this Mac\.<\/span>/);
  assert.equal(steps[0].match(/<circle [^>]*r="2" fill="#3a3a48"\/>/g).length, 3);  // (the disk image window's dots: grey)
  assert.doesNotMatch(r.data, /9be36b|28c840|febc2e|ff5f57/);  // (brand red and white, never green or amber)
  assert.match(r.data, /<details class="more"><summary>Other ways<\/summary>\s*<code class="cmd" id="line">/);
  assert.match(r.data, /<button id="copy" class="q" type="button">Copy<\/button>/);
  assert.deepEqual(mac.match(/<a class="btn go"[^>]*>/g), ['<a class="btn go" id="dl" href="/get/mac">']);  // (one red action)
  assert.match(mac, /On your phone too: <a href="\/link">Sign in your phone<\/a>/);
  assert.doesNotMatch(r.data, /Full Disk Access|again/);
});

test('/get/mac: signed in, on to the disk image; signed out, Sign in first', async () => {
  const out = await env.client()('/get/mac', {redirect: 'manual'});
  assert.equal(out.status, 302);
  assert.equal(out.headers.get('Location'), '/signin?next=/get');
  const r = await jo('/get/mac', {redirect: 'manual'});
  assert.equal(r.status, 302);
  assert.equal(r.headers.get('Location'), DMG);
  assert.equal(r.headers.get('Cache-Control'), 'no-store');
  assert.equal(DMG, 'https://github.com/MichaelTranB/soundcloud-sync/releases/latest/download/TheCrate.dmg');  // (mac/release.sh's)
  assert.match(readFileSync(new URL('../../mac/release.sh', import.meta.url), 'utf8'), /TheCrate\.dmg/);
  const own = await start({MAC_DMG: 'https://example.com/own/TheCrate.dmg'});
  own.idp.release = true;
  try {
    const c = await signIn(own, 'any@example.com');
    assert.equal((await c('/get/mac', {redirect: 'manual'})).headers.get('Location'), 'https://example.com/own/TheCrate.dmg');
  } finally { await own.stop(); }
});

test('Sign in comes back to /get, never another site', async () => {
  assert.equal(safeNext('/get'), '/get');
  for (const n of ['/get/mac', '//evil.example/get', 'https://evil.example/get', '/get?x=1']) assert.equal(safeNext(n), '/m/');
  const c = env.client();
  await c('/auth/email', {method: 'POST', form: {email: 'jo@example.com', next: '/get'}});
  const {link} = await env.db.prepare('SELECT link FROM outbox WHERE email = ? ORDER BY id DESC LIMIT 1').bind('jo@example.com').first();
  const r = await c('/auth/link', {method: 'POST', form: {t: new URL(link).searchParams.get('t')}, redirect: 'manual'});
  assert.equal(r.status, 303);
  assert.equal(r.headers.get('Location'), '/get');
  assert.match((await c('/get')).data, /Download for Mac/);
  assert.match((await c('/signin?next=/get')).data, /name="next" value="\/get"/);
});

test('the line is get.sh\'s, from main, and the README\'s', () => {
  assert.equal(LINE, 'curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh');
  assert.ok(existsSync(new URL('../../get.sh', import.meta.url)));
  assert.ok(readFileSync(new URL('../../README.md', import.meta.url), 'utf8').includes(`\n${LINE}\n`));
});

// the page's own script, run on made-up phones and Macs
const script = async () => (await jo('/get')).data.match(/<script>(\{const b=[\s\S]*?)<\/script>/)[1];
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)', MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)';
const run = (js, nav, more = {}) => {
  const els = {copy: {textContent: 'Copy'}, line: {textContent: LINE}, share: {textContent: 'Share link'}, phone: {hidden: true},
    mac: {hidden: false}, add: {hidden: false}, ios: {hidden: false}, android: {hidden: true}};
  vm.runInNewContext(js, {navigator: {userAgent: MAC, maxTouchPoints: 0, ...nav}, location: {origin: 'https://crate.test'},
    document: {getElementById: id => els[id], ...more.document}, setTimeout: () => 0, clearTimeout: () => {}, ...more.global});
  return els;
};

test('Copy says Copied ✓ only when a copy worked; else the line is selected: Press ⌘C', async () => {
  const js = await script();
  const press = async (clip, exec) => {
    let copied = null, picked = null;
    const els = run(js, {clipboard: {writeText: async t => { if (!clip) throw new Error('not allowed'); copied = t; }}}, {
      document: {createRange: () => ({selectNodeContents(n) { this.n = n; }}),
        execCommand: () => { if (exec === 'throws') throw new Error('no'); return exec; }},
      global: {getSelection: () => ({removeAllRanges() {}, addRange(r) { picked = r.n; }})},
    });
    await els.copy.onclick();
    return [els.copy.textContent, copied, picked === els.line];
  };
  assert.deepEqual(await press(true), ['Copied ✓', LINE, false]);
  assert.deepEqual(await press(false, true), ['Copied ✓', null, true]);  // (the older way worked)
  assert.deepEqual(await press(false, false), ['Press ⌘C', null, true]);
  assert.deepEqual(await press(false, 'throws'), ['Press ⌘C', null, true]);
});

test('a phone: Add to Home Screen in three steps, Open The Crate, and this page\'s link for their Mac; no install line', async () => {
  const html = (await jo('/get')).data, part = phonePart(html);
  const [ios, android] = part.match(/<ol[\s\S]*?<\/ol>/g);
  assert.match(ios, /id="ios">[\s\S]*<b>Tap Share<\/b>[\s\S]*<b>Tap Add to Home Screen<\/b>[\s\S]*<b>Open The Crate<\/b><span>From your Home Screen\. Sign in there once\./);
  assert.match(ios, /Tap ≡ or ••• by the address first\.[\s\S]*Tap View More, or scroll down\./);  // (iOS 27's Safari, and older)
  assert.match(android, /id="android" hidden>[\s\S]*<b>Tap ⋮<\/b>[\s\S]*<b>Tap Add to Home screen<\/b>[\s\S]*<b>Open The Crate<\/b>/);
  for (const l of [ios, android]) assert.equal(l.match(/<li><svg /g).length, 3);
  assert.deepEqual(part.match(/<a class="btn go"[^>]*>[^<]*/g), ['<a class="btn go" href="/m/">Open The Crate']);  // (one red action)
  assert.doesNotMatch(part, /curl|\/get\/mac/);
  assert.match(html, /<link rel="manifest" href="\/m\/manifest\.webmanifest">/);  // (added from here, it opens the songs)
  assert.equal(JSON.parse(readFileSync(new URL('../../manifest.webmanifest', import.meta.url), 'utf8')).start_url, '/m/');

  const js = await script(), at = (ua, touch, nav = {}) => run(js, {userAgent: ua, maxTouchPoints: touch, ...nav});
  const shows = e => [!e.phone.hidden, !e.mac.hidden, !e.add.hidden && (!e.ios.hidden ? 'ios' : 'android')];
  assert.deepEqual(shows(at(IPHONE, 5)), [true, false, 'ios']);
  assert.deepEqual(shows(at(MAC, 5)), [true, false, 'ios']);  // (an iPad says it's a Mac)
  assert.deepEqual(shows(at('Mozilla/5.0 (Linux; Android 16; Pixel 10)', 5)), [true, false, 'android']);
  assert.deepEqual(shows(at(IPHONE, 5, {standalone: true})), [true, false, false]);  // (already on the Home Screen)
  assert.deepEqual(shows(at('Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 0)), [true, false, false]);
  assert.equal(at(MAC, 0).phone.hidden, true);
  assert.equal(at(MAC, 0).mac.hidden, false);

  let shared = null, copied = null;
  const err = name => async () => { throw Object.assign(new Error('no'), {name}); };
  const press = async nav => { const e = at(IPHONE, 5, nav); shared = copied = null; await e.share.onclick(); return e.share.textContent; };
  const clipboard = {writeText: async t => { copied = t; }};
  await press({share: async o => { shared = o; }, clipboard});
  assert.equal(shared.url, 'https://crate.test/get');  // (the share sheet: AirDrop, Messages, Mail)
  assert.equal(copied, null);
  assert.equal(await press({share: err('AbortError'), clipboard}), 'Share link');  // (closed: nothing happens)
  assert.equal(copied, null);
  assert.equal(await press({share: err('NotAllowedError'), clipboard}), 'Copied ✓');
  assert.equal(copied, 'https://crate.test/get');
  assert.equal(await press({clipboard}), 'Copied ✓');
  assert.equal(await press({clipboard: {writeText: err('NotAllowedError')}}), 'https://crate.test/get');  // (neither works: the link itself, to read off)
});

test('a page\'s fields are 16px: an iPhone zooms in on anything smaller', async () => {
  for (const path of ['/', '/signin'])
    assert.match((await env.client()(path)).data, /input[^{}]*\{[^}]*font:inherit;font-size:16px/, path);
});

test('every way in links to it', async () => {
  const c = env.client();
  const front = (await c('/')).data;  // (the link to share: a stranger sees the form and Sign in, never how to install)
  assert.match(front, /Have an account\? <a href="\/signin\?next=\/get">Sign in<\/a>/);
  assert.doesNotMatch(front, /href="\/get"|Download|curl/);
  const asked = await c('/join/ask', {method: 'POST', form: {name: 'Sam', email: 'sam@example.com', password: 'their-pass-1'},
    headers: {'CF-Connecting-IP': '203.0.113.9'}});
  assert.match(asked.data, /will let you in soon\. Then come back to this link and sign in to set it up\.<\/p>\s*<a class="btn go" href="\/signin\?next=\/get">Sign in<\/a>/);
  assert.doesNotMatch(asked.data, /href="\/get"/);  // (not let in yet: nothing to download)
  assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Download for Mac<\/a>/);
  assert.equal(inLink('https://crate.test'), 'https://crate.test/signin?next=/get');
  assert.equal(inText('https://crate.test', true), 'You\'re in on The Crate. Sign in with this email (the first time, you pick your password), then click Download for Mac:\n\nhttps://crate.test/signin?next=/get');
  assert.equal(inText('https://crate.test', false), 'You\'re in on The Crate. Sign in, then click Download for Mac:\n\nhttps://crate.test/signin?next=/get');
  const src = readFileSync(new URL('../src/auth.js', import.meta.url), 'utf8');
  assert.ok(src.slice(src.indexOf('export async function joinPage')).includes('No Crate on your Mac yet? <a href="/get">${getIt(await released(env))}</a>'));
  assert.equal(getIt(true), 'Download for Mac');
  const m = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');  // (the phone's Your account, on the cloud)
  assert.match(m, /<button id="acctMac" type="button">Set up The Crate<\/button>/);
  assert.match(m, /<button class="go" id="macGet" type="button">Set up<\/button>/);
  assert.match(m, /\$\('#acctMac'\)\.onclick = \$\('#macGet'\)\.onclick = \(\) => \{ location\.href = API \+ '\/get'; \};/);
});

test('before any release, signed in on a Mac: the Terminal line, its Copy and three steps; no Download for Mac anywhere', async () => {
  const none = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'});  // (GitHub: 404, no release has the disk image)
  try {
    await signedOut(none.client());
    const jo = await signIn(none, 'jo@example.com');
    const r = await jo('/get'), mac = macPart(r.data);
    assert.ok(mac.includes(`<code class="cmd" id="line">${LINE}</code>\n<button id="copy" type="button">Copy</button>`));
    const steps = mac.match(/<li>[\s\S]*?<\/li>/g);
    assert.equal(steps.length, 3);
    for (const li of steps) assert.match(li, /<svg /);
    assert.match(steps[0], /<b>Open Terminal<\/b><span>Press ⌘ Space, type Terminal, press Return\.<\/span>/);
    assert.match(steps[1], /<b>Paste it<\/b><span>Press ⌘ V, then Return\.<\/span>/);
    assert.match(steps[2], /<b>Wait for The Crate to open<\/b><span>5 to 15 minutes/);
    assert.doesNotMatch(r.data, /Download for Mac|\/get\/mac|Other ways|class="q" type="button">Copy/);
    assert.match(phonePart(r.data), /<b>Tap Share<\/b>/);
    for (const c of [none.client(), jo]) {  // (never on to a disk image that isn't there: back to the line)
      const m = await c('/get/mac', {redirect: 'manual'});
      assert.equal(m.status, 302);
      assert.equal(m.headers.get('Location'), '/get');
    }
    // every way in, worded as before the button
    assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Get it<\/a>/);
    const asked = await none.client()('/join/ask', {method: 'POST', form: {name: 'Sam', email: 'sam@example.com', password: 'their-pass-1'},
      headers: {'CF-Connecting-IP': '203.0.113.10'}});
    assert.match(asked.data, /come back to this link and sign in/);
    assert.doesNotMatch(asked.data, /Download for Mac|curl/);
    assert.equal(inText('https://crate.test', false, false), 'You\'re in on The Crate. Sign in, then get The Crate on your Mac:\n\nhttps://crate.test/signin?next=/get');
    assert.equal(inText('https://crate.test', true, false), 'You\'re in on The Crate. Sign in with this email (the first time, you pick your password), then get The Crate on your Mac:\n\nhttps://crate.test/signin?next=/get');
    // asked of GitHub once (HEAD), then the answer kept: not on every page
    assert.equal(none.idp.heads, 1);
    assert.ok(none.idp.calls.includes(DMG));
    none.idp.release = true;
    assert.match((await jo('/get')).data, /<button id="copy" type="button">Copy<\/button>/);
    assert.equal(none.idp.heads, 1);
  } finally { await none.stop(); }
});

test('a release made without the disk image yet: still as before the button', async () => {
  const empty = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'});
  empty.idp.release = 'empty';
  try {
    const jo = await signIn(empty, 'jo@example.com');
    assert.doesNotMatch((await jo('/get')).data, /Download for Mac/);
    assert.equal((await jo('/get/mac', {redirect: 'manual'})).headers.get('Location'), '/get');
    assert.equal(empty.idp.heads, 2);  // (the latest link, then the release's own: a 404)
  } finally { await empty.stop(); }
});

test('a release made: Download for Mac once GitHub has the disk image', async () => {
  const fresh = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'});
  fresh.idp.release = true;
  try {
    const jo = await signIn(fresh, 'jo@example.com');
    assert.match((await jo('/get')).data, /<a class="btn go" id="dl" href="\/get\/mac">Download for Mac<\/a>/);
    assert.equal((await jo('/get/mac', {redirect: 'manual'})).headers.get('Location'), DMG);
    assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Download for Mac<\/a>/);
    assert.equal(fresh.idp.heads, 1);
  } finally { await fresh.stop(); }
});
