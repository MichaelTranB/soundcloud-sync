// The page to send a friend (src/get.js, GET /get): one Copy button for the install line, three short steps with a
// picture each, and every way in links to it (the front page, Asked, the invite page, Connect a Mac, the approve email).
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, existsSync} from 'node:fs';
import vm from 'node:vm';
import {start, signIn} from './harness.mjs';
import {LINE} from '../src/get.js';
import {inText} from '../src/signup.js';

let env;
before(async () => { env = await start({INVITE_ONLY: '1', INVITES: 'jo@example.com'}); });
after(() => env.stop());

test('/get: the line, one Copy button, three steps with a picture each; no sign-in needed', async () => {
  const r = await env.client()('/get');
  assert.equal(r.status, 200);
  assert.match(r.data, /<title>Get The Crate on your Mac/);
  assert.ok(r.data.includes(`<code class="cmd" id="line">${LINE}</code>`));
  assert.equal(r.data.match(/<button/g).length, 1);
  assert.match(r.data, /<button id="copy" type="button">Copy<\/button>/);
  const steps = r.data.match(/<li>[\s\S]*?<\/li>/g);
  assert.equal(steps.length, 3);
  for (const li of steps) assert.match(li, /<svg /);
  assert.match(steps[0], /⌘ Space, type Terminal, press Return/);
  assert.match(steps[1], /⌘ V, then Return/);
  assert.match(steps[2], /Wait for The Crate to open/);
  assert.match(steps[2], /5 to 15 minutes, longer if Apple’s tools need to download\. If a window asks, click Install, then Agree\./);
  assert.doesNotMatch(r.data, /9be36b|28c840|febc2e|ff5f57|About 5 minutes/);  // (brand red and white, never green or amber; an honest time)
  assert.equal(steps[1].match(/<circle [^>]*r="2" fill="#3a3a48"\/>/g).length, 3);  // (Terminal's window dots: grey)
  assert.match(r.data, /navigator\.clipboard\.writeText/);
  assert.match(r.data, /Copied ✓/);
  assert.match(r.data, /id="notMac" hidden>Open this page on your Mac/);  // (a phone: says so, once)
  assert.doesNotMatch(r.data, /Full Disk Access|again/);  // (the page asks for that switch itself, only if needed)
});

test('the line is get.sh\'s, from main, and the README\'s', () => {
  assert.equal(LINE, 'curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh');
  assert.ok(existsSync(new URL('../../get.sh', import.meta.url)));
  assert.ok(readFileSync(new URL('../../README.md', import.meta.url), 'utf8').includes(`\n${LINE}\n`));
});

test('Copy says Copied ✓ only when a copy worked; else the line is selected: Press ⌘C', async () => {
  const js = (await env.client()('/get')).data.match(/<script>(\{const b=document\.getElementById\('copy'\)[\s\S]*?)<\/script>/)[1];
  const press = async (clip, exec) => {
    const els = {copy: {textContent: 'Copy'}, line: {textContent: LINE}, notMac: {hidden: true}};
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

test('every way in links to it', async () => {
  const c = env.client();
  assert.match((await c('/')).data, /href="\/get">Get The Crate on your Mac/);
  const asked = await c('/join/ask', {method: 'POST', form: {name: 'Sam', email: 'sam@example.com', password: 'their-pass-1'},
    headers: {'CF-Connecting-IP': '203.0.113.9'}});
  assert.match(asked.data, /<a class="btn" href="\/get">Get The Crate on your Mac<\/a>/);
  const jo = await signIn(env, 'jo@example.com');
  assert.match((await jo('/link')).data, /No Crate on it yet\? <a href="\/get">Get it<\/a>/);
  for (const first of [true, false]) {
    const t = inText('https://crate.test', first);
    assert.match(t, /https:\/\/crate\.test\/signin/);
    assert.match(t, /Get The Crate on your Mac:\n\nhttps:\/\/crate\.test\/get$/);
  }
  const src = readFileSync(new URL('../src/auth.js', import.meta.url), 'utf8');
  assert.match(src.slice(src.indexOf('export async function joinPage')), /No Crate on your Mac yet\? <a href="\/get">Get it<\/a>/);
});
