// The page to send a friend (src/get.js, GET /get): once a release has the disk image (src/release.js), signed in (so
// let in), one Download for Mac button and four short steps with a picture each; signed out, Sign in to download,
// which comes back here; the Terminal line under Other ways. Before any release: the Terminal line for everyone, as it
// was before the button. Every way in links to it (the front page, the invite page, Connect a Mac, the approve email,
// the phone's Your account).
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, existsSync} from 'node:fs';
import vm from 'node:vm';
import {start, signIn} from './harness.mjs';
import {LINE, DMG} from '../src/get.js';
import {getIt} from '../src/release.js';
import {safeNext} from '../src/auth.js';
import {inText, inLink} from '../src/signup.js';

let env;
before(async () => { env = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'}); env.idp.release = true; });
after(() => env.stop());

test('/get signed out: Sign in to download, back to /get; no download link', async () => {
  const r = await env.client()('/get');
  assert.equal(r.status, 200);
  assert.match(r.data, /<title>Get The Crate on your Mac/);
  assert.match(r.data, /<a class="btn go" id="dl" href="\/signin\?next=\/get">Sign in to download<\/a>/);  // (id dl: a phone hides it, so Share link is its one red button)
  assert.match(r.data, /New here\? <a href="\/">Create account<\/a>/);
  assert.doesNotMatch(r.data, /\/get\/mac|<ol/);
  assert.ok(r.data.includes(`<code class="cmd" id="line">${LINE}</code>`));
});

test('/get signed in: Download for Mac, four steps with a picture each, worded as macOS words its buttons', async () => {
  const jo = await signIn(env, 'jo@example.com');
  const r = await jo('/get');
  assert.equal(r.status, 200);
  assert.match(r.data, /<a class="btn go" id="dl" href="\/get\/mac">Download for Mac<\/a>/);
  assert.doesNotMatch(r.data, /Sign in to download/);
  const steps = r.data.match(/<li>[\s\S]*?<\/li>/g);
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
  assert.deepEqual(r.data.match(/<a class="btn go"[^>]*>/g), ['<a class="btn go" id="dl" href="/get/mac">']);  // (one red action)
  assert.match(r.data, /<div id="notMac" hidden><p class="warn">Open this page on your Mac\.<\/p><button id="share" type="button">Share link<\/button><\/div>/);
  assert.doesNotMatch(r.data, /Full Disk Access|again/);
});

test('/get/mac: signed in, on to the disk image; signed out, Sign in first', async () => {
  const out = await env.client()('/get/mac', {redirect: 'manual'});
  assert.equal(out.status, 302);
  assert.equal(out.headers.get('Location'), '/signin?next=/get');
  const jo = await signIn(env, 'jo@example.com');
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

test('Sign in to download comes back to /get, never another site', async () => {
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

test('Copy says Copied ✓ only when a copy worked; else the line is selected: Press ⌘C', async () => {
  const js = (await env.client()('/get')).data.match(/<script>(\{const b=document\.getElementById\('copy'\)[\s\S]*?)<\/script>/)[1];
  const press = async (clip, exec) => {
    const els = {copy: {textContent: 'Copy'}, line: {textContent: LINE}, notMac: {hidden: true}, share: {}};
    let copied = null, picked = null;
    vm.runInNewContext(js, {
      navigator: {userAgent: 'Macintosh', maxTouchPoints: 0,
        clipboard: {writeText: async t => { if (!clip) throw new Error('not allowed'); copied = t; }}},
      document: {getElementById: id => els[id], createRange: () => ({selectNodeContents(n) { this.n = n; }}),
        execCommand: () => { if (exec === 'throws') throw new Error('no'); return exec; }},
      getSelection: () => ({removeAllRanges() {}, addRange(r) { picked = r.n; }}),
      setTimeout: () => 0, clearTimeout: () => {},
    });
    await els.copy.onclick();
    return [els.copy.textContent, copied, picked === els.line];
  };
  assert.deepEqual(await press(true), ['Copied ✓', LINE, false]);
  assert.deepEqual(await press(false, true), ['Copied ✓', null, true]);  // (the older way worked)
  assert.deepEqual(await press(false, false), ['Press ⌘C', null, true]);
  assert.deepEqual(await press(false, 'throws'), ['Press ⌘C', null, true]);
});

test('a phone (the account sheet links here): no download, Open this page on your Mac with Share link', async () => {
  const js = (await (await signIn(env, 'jo@example.com'))('/get')).data
    .match(/<script>(\{const b=document\.getElementById\('copy'\)[\s\S]*?)<\/script>/)[1];
  const open = (nav, ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)', touch = 5) => {
    const els = {copy: {}, line: {textContent: LINE}, notMac: {hidden: true}, share: {textContent: 'Share link'},
      dl: {gone: false, remove() { this.gone = true; }}};
    vm.runInNewContext(js, {navigator: {userAgent: ua, maxTouchPoints: touch, ...nav}, location: {origin: 'https://crate.test'},
      document: {getElementById: id => els[id]}, setTimeout: () => 0, clearTimeout: () => {}});
    return els;
  };
  let shared = null;
  const a = open({share: async o => { shared = o; }});
  assert.equal(a.notMac.hidden, false);
  assert.equal(a.dl.gone, true);
  await a.share.onclick();
  assert.equal(shared.url, 'https://crate.test/get');  // (the share sheet: AirDrop, Messages, Mail)
  let copied = null;
  const b = open({clipboard: {writeText: async t => { copied = t; }}});
  await b.share.onclick();
  assert.equal(copied, 'https://crate.test/get');
  assert.equal(b.share.textContent, 'Copied ✓');
  const c = open({clipboard: {writeText: async () => { throw new Error('no'); }}});
  await c.share.onclick();
  assert.equal(c.share.textContent, 'https://crate.test/get');  // (neither works: the link itself, to read off)
  const ipad = open({}, 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 5);
  assert.equal(ipad.notMac.hidden, false);
  const mac = open({}, 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 0);
  assert.equal(mac.notMac.hidden, true);
  assert.equal(mac.dl.gone, false);
});

test('every way in links to it', async () => {
  const c = env.client();
  assert.match((await c('/')).data, /href="\/get">Download for Mac/);
  const asked = await c('/join/ask', {method: 'POST', form: {name: 'Sam', email: 'sam@example.com', password: 'their-pass-1'},
    headers: {'CF-Connecting-IP': '203.0.113.9'}});
  assert.match(asked.data, /click Download for Mac\.<\/p><p><a href="\/signin\?next=\/get">Sign in<\/a>/);
  assert.doesNotMatch(asked.data, /href="\/get"/);  // (not let in yet: nothing to download)
  const jo = await signIn(env, 'jo@example.com');
  assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Download for Mac<\/a>/);
  assert.equal(inLink('https://crate.test'), 'https://crate.test/signin?next=/get');
  assert.equal(inText('https://crate.test', true), 'You\'re in on The Crate. Sign in with this email (the first time, you pick your password), then click Download for Mac:\n\nhttps://crate.test/signin?next=/get');
  assert.equal(inText('https://crate.test', false), 'You\'re in on The Crate. Sign in, then click Download for Mac:\n\nhttps://crate.test/signin?next=/get');
  const src = readFileSync(new URL('../src/auth.js', import.meta.url), 'utf8');
  assert.ok(src.slice(src.indexOf('export async function joinPage')).includes('No Crate on your Mac yet? <a href="/get">${getIt(await released(env))}</a>'));
  assert.equal(getIt(true), 'Download for Mac');
  const m = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');  // (the phone's Your account, on the cloud)
  assert.match(m, /<button id="acctMac" type="button">Download for Mac<\/button>/);
  assert.match(m, /\$\('#acctMac'\)\.onclick = \(\) => \{ location\.href = API \+ '\/get'; \};/);
});

test('before any release: the Terminal line for everyone, its Copy and three steps; no Download for Mac anywhere', async () => {
  const none = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'});  // (GitHub: 404, no release has the disk image)
  try {
    const out = await none.client()('/get');
    assert.equal(out.status, 200);
    assert.ok(out.data.includes(`<code class="cmd" id="line">${LINE}</code>\n<button id="copy" type="button">Copy</button>`));
    const steps = out.data.match(/<li>[\s\S]*?<\/li>/g);
    assert.equal(steps.length, 3);
    for (const li of steps) assert.match(li, /<svg /);
    assert.match(steps[0], /<b>Open Terminal<\/b><span>Press ⌘ Space, type Terminal, press Return\.<\/span>/);
    assert.match(steps[1], /<b>Paste it<\/b><span>Press ⌘ V, then Return\.<\/span>/);
    assert.match(steps[2], /<b>Wait for The Crate to open<\/b><span>5 to 15 minutes/);
    assert.match(out.data, /<p class="small">Have an account\? <a href="\/signin">Sign in<\/a><\/p>/);
    assert.doesNotMatch(out.data, /Download for Mac|\/get\/mac|Sign in to download|Other ways|class="btn go"|class="q"/);
    assert.match(out.data, /<div id="notMac" hidden><p class="warn">Open this page on your Mac\.<\/p><button id="share" type="button">Share link<\/button><\/div>/);
    const jo = await signIn(none, 'jo@example.com');
    const r = await jo('/get');
    assert.ok(r.data.includes(`<code class="cmd" id="line">${LINE}</code>\n<button id="copy" type="button">Copy</button>`));
    assert.equal(r.data.match(/<li>/g).length, 3);
    assert.doesNotMatch(r.data, /Download for Mac|\/get\/mac|Have an account/);
    for (const c of [none.client(), jo]) {  // (never on to a disk image that isn't there: back to the line)
      const m = await c('/get/mac', {redirect: 'manual'});
      assert.equal(m.status, 302);
      assert.equal(m.headers.get('Location'), '/get');
    }
    // every way in, worded as before the button
    assert.match((await none.client()('/')).data, /<a href="\/get">Get The Crate on your Mac<\/a>/);
    assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Get it<\/a>/);
    const asked = await none.client()('/join/ask', {method: 'POST', form: {name: 'Sam', email: 'sam@example.com', password: 'their-pass-1'},
      headers: {'CF-Connecting-IP': '203.0.113.10'}});
    assert.match(asked.data, /and\s+get The Crate on your Mac\.<\/p><p><a href="\/signin\?next=\/get">Sign in<\/a>/);
    assert.doesNotMatch(asked.data, /Download for Mac/);
    assert.equal(inText('https://crate.test', false, false), 'You\'re in on The Crate. Sign in, then get The Crate on your Mac:\n\nhttps://crate.test/signin?next=/get');
    assert.equal(inText('https://crate.test', true, false), 'You\'re in on The Crate. Sign in with this email (the first time, you pick your password), then get The Crate on your Mac:\n\nhttps://crate.test/signin?next=/get');
    // asked of GitHub once (HEAD), then the answer kept: not on every page
    assert.equal(none.idp.heads, 1);
    assert.ok(none.idp.calls.includes(DMG));
    none.idp.release = true;
    assert.match((await none.client()('/get')).data, /<button id="copy" type="button">Copy<\/button>/);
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
    assert.match((await fresh.client()('/')).data, /<a href="\/get">Download for Mac<\/a>/);
    assert.equal(fresh.idp.heads, 1);
  } finally { await fresh.stop(); }
});
