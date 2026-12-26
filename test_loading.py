"""The loading screen's red logo and its one line: nothing for a quick start, then what The Crate is really doing
(get_ready's step, through /api/ready), then "Taking a bit longer than usual" (alive.js, run in node)."""
import json, os, re, shutil, subprocess, threading, unittest
from unittest import mock

import app
from test_startup import Server

HERE = os.path.dirname(os.path.abspath(__file__))


def shapes(svg):
    """The drawing itself: its elements, with comments, spacing and the screen's aria-hidden left out."""
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S).replace(' aria-hidden="true"', "")
    return re.findall(r"<[^>]+>", svg)


class Logo(unittest.TestCase):
    def test_the_screen_shows_the_apps_own_icon(self):
        with open(os.path.join(HERE, "icon.svg"), encoding="utf-8") as f:
            icon = shapes(f.read())
        with open(os.path.join(HERE, "alive.js"), encoding="utf-8") as f:
            js = f.read()
        logo = "".join(re.findall(r"'(<[^']*>)'", js[js.index("const LOGO"):js.index("const SLOW")]))
        self.assertEqual(shapes(logo), icon)
        self.assertIn("#crateWait svg { display: block; width: 64px; height: 64px;", js)  # small and centred
        self.assertIn("prefers-reduced-motion", js)


class Doing(unittest.TestCase):
    def test_each_start_up_step_says_what_it_is_doing(self):
        seen = []
        with mock.patch.object(app, "_ready", threading.Event()), mock.patch.object(app, "_doing", [""]), \
             mock.patch.object(app, "_qfill", lambda *a: seen.append(app._doing[0])), \
             mock.patch.object(app, "_qsave", lambda: None), mock.patch.object(app, "folder_songs", lambda *a: []), \
             mock.patch.object(app, "song_folders", lambda: []), mock.patch.object(app, "AGAIN", "/nonexistent/again"), \
             mock.patch.object(app.dj, "PY", "/nonexistent/py"), \
             mock.patch.object(app, "state", lambda: seen.append(app._doing[0])), \
             mock.patch.object(app, "dj_state", lambda: seen.append(app._doing[0])):
            app.get_ready()
            self.assertEqual(seen, ["Reading your library…", "Reading your library…", "Preparing your decks…"])
            self.assertEqual(app._doing[0], "")  # done: nothing left to say
            self.assertTrue(app._ready.is_set())

    def test_ready_answer_carries_the_step(self):
        with Server() as s, mock.patch.object(app, "_doing", ["Preparing your decks…"]):
            self.assertEqual(json.loads(s.get("/api/ready")[3]),
                             {"ready": False, "boot": app.BOOT, "doing": "Preparing your decks…"})


NODE = r"""
const assert = require('assert');
const fs = require('fs');
const els = {}, timers = [];
let now = 1000, reloads = 0, answer = { ready: false, doing: 'Preparing your decks…' }, up = true;
Date.now = () => now;
const el = tag => ({ tag, children: [], attrs: {}, append(...c) { this.children.push(...c); c.forEach(x => { if (x.id) els[x.id] = x; }); }, setAttribute(k, v) { this.attrs[k] = v; } });
globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'), documentElement: el('html') };
globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
globalThis.setTimeout = (f, ms) => { timers.push({ f, ms }); return timers.length; };
globalThis.fetch = async url => {
  if (!up) throw new TypeError('Failed to fetch');
  return { ok: true, headers: { get: () => null }, json: async () => answer };
};
globalThis.window = globalThis;
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
window.crateReload = () => { reloads++; };
const poll = async () => { const t = timers.filter(x => x.f.name === 'again').pop(); await t.f(); };
const fire = ms => timers.filter(x => x.ms === ms).forEach(x => x.f());
(async () => {
  window.crateWait();
  const box = els.crateWait.children[0], line = box.children[3];
  assert.ok(box.children[0].innerHTML.includes('#c8102e'), 'the red logo first');
  assert.strictEqual(box.children[1].textContent, 'The Crate');
  assert.strictEqual(line.tag, 'p');
  assert.deepStrictEqual(timers.map(t => t.ms), [400, 3000, 15000]);
  await poll();
  assert.strictEqual(line.textContent, '', 'a quick start says nothing');
  now += 3000; fire(3000);
  assert.strictEqual(line.textContent, 'Preparing your decks…', 'past 3 s: what The Crate says it is doing');
  answer = { ready: false }; await poll();
  assert.strictEqual(line.textContent, 'Starting The Crate…');
  up = false; await poll();
  assert.strictEqual(line.textContent, 'Waiting for The Crate to start…');
  up = true; answer = { ready: false, doing: 'Reading your library…' }; await poll();
  assert.strictEqual(line.textContent, 'Reading your library…');
  now += 12000; fire(15000);
  assert.strictEqual(line.textContent, 'Taking a bit longer than usual. Please wait.');
  await poll();
  assert.strictEqual(line.textContent, 'Taking a bit longer than usual. Please wait.');
  answer = { ready: true }; await poll();
  assert.strictEqual(reloads, 1);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


OPEN = r"""
const assert = require('assert');
const fs = require('fs');
let els = {}, timers = [], now = 1000, on = {};
Date.now = () => now;
const cls = () => { const s = new Set(); return { add: c => s.add(c), remove: c => s.delete(c), contains: c => s.has(c) }; };
const el = tag => ({ tag, children: [], attrs: {}, classList: cls(), parent: null,
  append(...c) { this.children.push(...c); c.forEach(x => { x.parent = this; if (x.id) els[x.id] = x; }); },
  setAttribute(k, v) { this.attrs[k] = v; },
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(x => x !== this); if (els[this.id] === this) delete els[this.id]; } });
const run = (meta) => {
  els = {}; timers = []; on = {};
  globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'),
    documentElement: el('html'), querySelector: q => meta && q === 'meta[name="crate-loading"]' ? {} : null,
    addEventListener(ev, f) { (on[ev] = on[ev] || []).push(f); } };
  globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
  globalThis.setTimeout = (f, ms) => { timers.push({ f, ms }); return timers.length; };
  globalThis.clearTimeout = n => { if (timers[n - 1]) timers[n - 1].f = () => {}; };
  globalThis.fetch = async () => ({ ok: true, headers: { get: () => null }, json: async () => ({}) });
  globalThis.window = globalThis;
  eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
};
const fire = ms => timers.filter(x => x.ms === ms).forEach(x => x.f());
const hidden = () => document.documentElement.classList.contains('crateHold');
(async () => {
  run(true);  // a quick open: the page stays hidden a moment, no screen ever shows
  assert.ok(hidden(), 'hidden until the first data is in');
  await crateLoading.until(Promise.resolve(1), 'Reading your library…');
  assert.ok(!hidden());
  fire(300);
  assert.strictEqual(els.crateWait, undefined, 'never flashes the screen');

  run(true);  // a slow open: the screen after 300 ms, words only past 3 s, then it fades away
  let done; const p = crateLoading.until(new Promise(r => { done = r; }), 'Reading your library…');
  now += 300; fire(300);
  const d = els.crateWait, line = d.children[0].children[3];
  assert.strictEqual(line.textContent, '', 'a quick wait says nothing');
  now += 2700; fire(2700);
  assert.strictEqual(line.textContent, 'Reading your library…');
  now += 12000; fire(14700);
  assert.strictEqual(line.textContent, 'Taking a bit longer than usual. Please wait.');
  done(); await p;
  assert.ok(!hidden() && d.classList.contains('cwGone'), 'fades out');
  fire(260);
  assert.strictEqual(els.crateWait, undefined, 'then gone');

  run(true);  // The Crate restarts while the page opens: the restart's screen stays
  const q = crateLoading.until(new Promise(r => { done = r; }));
  now += 300; fire(300); window.crateWait();
  done(); await q;
  assert.ok(els.crateWait && !els.crateWait.classList.contains('cwGone'), 'kept for the reload');

  run(true);  // a first load that fails: the page shows (its own catch says nothing)
  await crateLoading.until(Promise.reject(new Error('500'))).catch(() => {});
  assert.ok(!hidden(), 'a failed load shows the page');

  run(true);  // a first load that never answers (a hung request): the page shows after 20 s, never hidden for good
  crateLoading.until(new Promise(() => {}));
  now += 300; fire(300);
  assert.ok(hidden() && els.crateWait);
  fire(20000);
  assert.ok(!hidden() && els.crateWait.classList.contains('cwGone'), 'shown after 20 s');

  run(true);  // a script error before the page asked: shown once the page is read
  on.DOMContentLoaded.forEach(f => f());
  assert.ok(!hidden(), 'a page that broke before asking shows');

  run(false);  // a page that never asked: nothing hidden, until just passes the answer on
  assert.ok(!hidden());
  assert.strictEqual(await crateLoading.until(Promise.resolve(5)), 5);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "node not on this Mac")
class Opening(unittest.TestCase):
    def test_screen_until_the_first_data_only_when_slow(self):
        r = subprocess.run(["node", "-e", OPEN, "--", os.path.join(HERE, "alive.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip(), "ok")

    def test_both_pages_ask_for_it(self):
        for page, words in (("index.html", "Reading your library…"), ("dj.html", "Preparing your decks…")):
            with open(os.path.join(HERE, page)) as f:
                html = f.read()
            self.assertIn('<meta name="crate-loading">\n<script src="/alive.js"></script>', html)
            self.assertIn(f"crateLoading.until(firstLoad, '{words}')", html)
        with open(os.path.join(HERE, "dj.html")) as f:
            dj = f.read()  # the first load runs in a background tab too, so switching to it never shows gray bars
        self.assertIn("const firstLoad = load(true);", dj)
        self.assertIn("if ((document.hidden && first !== true) || saving || asking) return;", dj)
        with open(os.path.join(HERE, "index.html")) as f:
            self.assertNotIn('class="skel"', f.read())  # no gray bars on opening: the loading screen instead

@unittest.skipUnless(shutil.which("node"), "node not on this Mac")
class Line(unittest.TestCase):
    def test_words_only_when_slow_and_only_what_is_true(self):
        r = subprocess.run(["node", "-e", NODE, "--", os.path.join(HERE, "alive.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
