"""The Library Manager's tour never draws a step's highlight over the other tab.

tour.js runs in node against a small stand-in page: two tabs (`main.cues` shows the Cue Editor, as dj.html's CSS does),
where a Cue Editor element and a Library card sit at the same height, so a highlight left behind on the wrong tab lands
on something else (Michael's report: "Edit a cue" outlining the USB folders card). Every step is walked, then the page
goes to the Library under "Edit a cue" the way a tab click would. "Smart cues here" (Michael's second report) is then
held through page refreshes (scroll, resize, a stray switch to the Library between them) and fast Next/Back clicks.
"""
import json
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")

HARNESS = r"""
const vm = require('vm'), fs = require('fs');
const [W, F] = process.argv.slice(-2), WIDTH = +W, SRC = fs.readFileSync(F, "utf8");
const sleep = ms => new Promise(r => setTimeout(r, ms));
const watchers = [];
let scrollY = 0;

class El {
  constructor(tag, opt = {}) {
    this.tagName = tag.toUpperCase(); this.id = opt.id || ''; this.children = []; this.parentElement = null;
    this.style = {}; this.attrs = {}; this.open = !!opt.open; this.hidden = false; this.pane = opt.pane || null;
    this.y = opt.y; this._cls = new Set((opt.cls || '').split(' ').filter(Boolean));
    const me = this;
    this.classList = {
      add: c => { me._cls.add(c); me._changed(); }, remove: c => { me._cls.delete(c); me._changed(); },
      contains: c => me._cls.has(c),
      toggle: (c, f) => { const on = f === undefined ? !me._cls.has(c) : !!f; const was = me._cls.has(c);
        if (on) me._cls.add(c); else me._cls.delete(c); if (was !== on) me._changed(); return on; },
    };
  }
  set className(v) { this._cls = new Set(String(v).split(' ').filter(Boolean)); }
  get className() { return [...this._cls].join(' '); }
  _changed() { for (const w of watchers) if (w.el === this) queueMicrotask(() => w.cb([])); }
  append(...ns) { for (const n of ns) if (n instanceof El) { n.parentElement = this; this.children.push(n); } }
  appendChild(n) { this.append(n); return n; }
  replaceChildren(...ns) { this.children = []; this.append(...ns); }
  remove() { const p = this.parentElement; if (p) p.children = p.children.filter(c => c !== this); this.parentElement = null; }
  after() {}
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return this.attrs[k]; } removeAttribute(k) { delete this.attrs[k]; }
  focus() {} addEventListener() {} removeEventListener() {}
  get previousElementSibling() { const p = this.parentElement; if (!p) return null; const i = p.children.indexOf(this); return i > 0 ? p.children[i - 1] : null; }
  matches(sel) {
    if (sel === 'details:not([open])') return this.tagName === 'DETAILS' && !this.open;
    if (sel[0] === '#') return this.id === sel.slice(1);
    if (sel[0] === '.') return this._cls.has(sel.slice(1));
    return this.tagName === sel.toUpperCase();
  }
  closest(sel) { for (let e = this; e; e = e.parentElement) if (e.matches(sel)) return e; return null; }
  all(sel, out = []) { for (const c of this.children) { if (c.matches(sel)) out.push(c); c.all(sel, out); } return out; }
  querySelector(sel) { return this.all(sel)[0] || null; }
  querySelectorAll(sel) { return this.all(sel); }
  contains(n) { for (let e = n; e; e = e.parentElement) if (e === this) return true; return false; }
  // On screen only while it is in the page and its tab is the one painted (dj.html: main.cues hides the Library).
  painted() {
    if (this.y === undefined) return false;
    for (let e = this; e; e = e.parentElement) {
      if (e.pane && e.pane !== (main.classList.contains('cues') ? 'cues' : 'lib')) return false;
      if (e === doc.body) return true;
    }
    return false;
  }
  getClientRects() { return this.painted() ? [this.getBoundingClientRect()] : []; }
  getBoundingClientRect() {
    if (!this.painted()) return { top: 0, left: 0, bottom: 0, right: 0, width: 0, height: 0 };
    const top = this.y - scrollY, w = this.empty ? 0 : 600;  // an empty flex item: laid out, no width
    return { top, left: 20, right: 20 + w, bottom: top + 100, width: w, height: 100 };
  }
}
const mk = (tag, opt, ...kids) => { const e = new El(tag, opt); e.append(...kids); return e; };

// The page: the Library and the Cue Editor, #ceTools at the very height of the USB folders card.
const main = mk('main', {},
  mk('header', { y: 0 }),
  mk('div', { cls: 'strip', pane: 'lib', y: 60 }),
  mk('details', { id: 'deckFold', open: true, pane: 'lib', y: 200 }, mk('summary', { y: 200 }), mk('div', { cls: 'hd', y: 220 }), mk('div', { id: 'decks', y: 260 }, mk('div', { y: 260 }))),
  mk('div', { id: 'smartBar', pane: 'lib', y: 400 }),
  mk('details', { id: 'moreUsb', pane: 'lib', y: 600 }, mk('summary', { y: 600 }), mk('div', { cls: 'hd', y: 860 }), mk('div', { id: 'folders', y: 900 }),
    mk('div', { id: 'club', y: 1100 }), mk('div', { id: 'backup', y: 1300 }), mk('div', { id: 'other', y: 1500 })),
  mk('div', { cls: 'hd', pane: 'lib', y: 1700 }), mk('div', { id: 'pills', pane: 'lib', y: 1720 }),
  mk('div', { cls: 'doit', pane: 'lib', y: 1900 }, mk('button', { id: 'doAiff', y: 1900 })),
  mk('input', { id: 'q', pane: 'lib', y: 2100 }),
  mk('button', { id: 'tabCues', y: 40 }),
  mk('div', { id: 'cueEditor', pane: 'cues', y: 100 }, mk('div', { id: 'ceDecks', y: 100 }), mk('div', { id: 'ceTools', y: 900 }), mk('div', { id: 'ceSmart', y: 1100 })),
  mk('button', { id: 'run', pane: 'lib', y: 2300 }), mk('button', { id: 'optsOpen', pane: 'lib', y: 2500 }), mk('a', { id: 'faqLink', pane: 'lib', y: 2700 }));
const doc = {
  head: mk('head', {}), body: mk('body', {}, main), documentElement: { scrollHeight: 5000 }, readyState: 'complete', hidden: false,
  activeElement: null, createElement: t => new El(t), addEventListener() {}, removeEventListener() {},
  getElementById: id => doc.body.querySelector('#' + id),
  querySelector: s => (s.includes(' ') || s.includes('[') ? null : doc.body.querySelector(s)),
  contains: n => doc.body.contains(n),
};

// dj.html's tab switch (cueeditor.js show()), counted: a real switch stops the music and redraws.
let tab = 'lib', switches = [];
// The Smart cues choice (#ceSmart) is empty until the Cue Editor first comes up, as cueeditor.js's top() fills it.
const crateTab = name => { if (name === 'cues') smart.empty = false; if (name && name !== tab) { switches.push(name); tab = name; main.classList.toggle('cues', name === 'cues'); } return tab; };

const smart = doc.body.querySelector('#ceSmart'); smart.empty = true;
const ctx = {
  document: doc, crateTab, innerWidth: WIDTH, innerHeight: 800, console,
  get scrollY() { return scrollY; },
  scrollTo: o => { scrollY = Math.max(0, Math.min(typeof o === 'object' ? o.top : o, 5000 - 800)); },
  matchMedia: () => ({ matches: true }),  // reduced motion: no glides, same placement
  requestAnimationFrame: cb => setTimeout(() => cb(performance.now()), 1), cancelAnimationFrame: clearTimeout,
  performance, setTimeout, clearTimeout, queueMicrotask,
  MutationObserver: class { constructor(cb) { this.cb = cb; this.on = []; }
    observe(el) { const w = { el, cb: this.cb }; this.on.push(w); watchers.push(w); }
    disconnect() { for (const w of this.on) watchers.splice(watchers.indexOf(w), 1); this.on = []; } },
  location: { pathname: '/dj', hash: '', search: '', href: '/dj' }, history: { replaceState() {} },
  fetch: () => Promise.resolve({ json: () => ({ dj: 'seen' }) }),
  addEventListener: (t, f) => (on[t] = on[t] || []).push(f),
  removeEventListener: (t, f) => { if (on[t]) on[t] = on[t].filter(g => g !== f); },
};
const on = {}, fire = t => (on[t] || []).slice().forEach(f => f({ type: t }));
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(SRC, ctx);

const root = () => doc.body.querySelector('.tour-root');
const spot = () => root().querySelector('.tour-spot');
const title = () => root().querySelector('h2').textContent;
const n = v => parseFloat(v);
// Where the highlight is and what is painted under it.
function check() {
  const s = spot(), st = s.style, want = STEP_TAB[title()] || 'lib';
  const r = { tab: crateTab(), painted: main.classList.contains('cues') ? 'cues' : 'lib', want, none: s.classList.contains('none'), under: null };
  if (!r.none) {
    const cx = n(st.left) + n(st.width) / 2, cy = n(st.top) + n(st.height) / 2;
    const every = (e, out = []) => { for (const c of e.children) { out.push(c); every(c, out); } return out; };
    const hit = every(doc.body).filter(e => e.id && e.getClientRects().length)  // the innermost one under the middle of the highlight
      .filter(e => { const b = e.getBoundingClientRect(); return cx >= b.left && cx <= b.right && cy >= b.top && cy <= b.bottom; }).pop();
    r.under = hit ? hit.id : null;
  }
  return r;
}
const STEP_TAB = { 'Two decks': 'cues', 'Edit a cue': 'cues', 'Smart cues here': 'cues' };

(async () => {
  const out = { steps: [], switches: null, forced: null, held: [] };
  ctx.CrateTour.start(0); await sleep(60);
  for (let i = 0; i < 40; i++) {
    out.steps.push(Object.assign({ title: title(), count: root().querySelector('.tour-count').textContent }, check()));
    const next = root().querySelector('.tour-next');
    if (title() === 'Edit a cue') {
      // The page goes to the Library under the step, as a tab click or the page itself would do it.
      crateTab('lib'); await sleep(80);
      out.forced = Object.assign({ title: title() }, check());
    }
    if (title() === 'Smart cues here' && !out.held.length) {
      // The page refreshes every few seconds; a scroll, a resize and a stray switch to the Library come in between.
      for (let k = 0; k < 4; k++) {
        fire('scroll'); fire('resize');
        if (k % 2) crateTab('lib');
        await sleep(30); fire('resize'); await sleep(50);
        out.held.push(Object.assign({ title: title(), how: 'refresh ' + k }, check()));
      }
      // Next and Back clicked fast, with no time for the steps to settle in between, ending back on this step.
      const back = () => root().querySelector('.tour-back');
      for (let k = 0; k < 5; k++) { root().querySelector('.tour-next').onclick(); back().onclick(); }
      await sleep(5); root().querySelector('.tour-next').onclick(); await sleep(2); back().onclick();
      await sleep(120);
      out.held.push(Object.assign({ title: title(), how: 'next/back' }, check()));
    }
    if (next.textContent === 'Done') break;
    next.onclick(); await sleep(60);
  }
  out.switches = switches;
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "needs node")
class TourTabs(unittest.TestCase):
    def walk(self, width):
        p = subprocess.run([NODE, "-e", HARNESS, "--", str(width), os.path.join(HERE, "tour.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.strip().splitlines()[-1])

    def check(self, width):
        out = self.walk(width)
        titles = [s["title"] for s in out["steps"]]
        self.assertEqual(len(titles), 19, titles)  # every Library Manager step with something to point at
        # The count is the same from the first step, before the Cue Editor has ever been opened.
        self.assertEqual({s["count"].split(" of ")[1] for s in out["steps"]}, {"19"}, [s["count"] for s in out["steps"]])
        targets = {"Two decks": "ceDecks", "Edit a cue": "ceTools", "Smart cues here": "ceSmart", "USB folders": "folders",
                   "Club check": "club", "Update DJ apps & USB": "run", "Find a song": "q"}
        self.assertEqual(len(out["held"]), 5, out["held"])
        self.assertTrue(all(s["title"] == "Smart cues here" for s in out["held"]), out["held"])
        for s in out["steps"] + [out["forced"]] + out["held"]:
            with self.subTest(width=width, step=s["title"], how=s.get("how")):
                self.assertEqual(s["tab"], s["want"], "the step's tab is up")
                self.assertEqual(s["painted"], s["want"], "the step's tab is the one painted")
                if s["title"] in targets:
                    self.assertFalse(s["none"], "the step is highlighted")
                    self.assertEqual(s["under"], targets[s["title"]], "the highlight is on what the step talks about")
        # Measuring the steps never flips the page's tab: it switches only when a step on the other tab comes up
        # (and once more to bring the Cue Editor back after each stray switch to the Library: 1 under "Edit a cue",
        # 2 under "Smart cues here"; and once per fast Next or Back: 6 of each).
        want = ["cues", "lib", "cues"] + ["lib", "cues"] * 2 + ["lib", "cues"] * 6 + ["lib"]
        self.assertEqual(out["switches"], want, out["switches"])

    def test_desktop(self):
        self.check(1280)

    def test_phone(self):
        self.check(375)


if __name__ == "__main__":
    unittest.main()
