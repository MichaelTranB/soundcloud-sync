"""The phone page updating itself (m.html's "a newer page" part, app.py phone_page): an app left open on a Home Screen
asks which page the server has, takes a newer one by itself once nothing is going on, and never loads in a loop."""
import hashlib, json, os, shutil, subprocess, tempfile, unittest, unittest.mock

import app

NODE = shutil.which("node") or next((p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if os.path.exists(p)), None)
HERE = os.path.dirname(os.path.abspath(__file__))

# The page around it: a clock and timers moved by hand, and a server whose page can change, fail or be away.
STUBS = r"""
const OLD = '0'.repeat(16), NEW = '1'.repeat(16), NEW2 = '2'.repeat(16);
let clock = 1e12, timers = [], server, asked, loads = [], says, opened, classes, order;
Date.now = () => clock;
globalThis.setTimeout = (f, ms) => { const t = {f, at: clock + (ms || 0)}; timers.push(t); return t; };
globalThis.setInterval = (f, ms) => { timers.push({f, at: clock + ms, every: ms}); };
globalThis.clearTimeout = t => { timers = timers.filter(x => x !== t); };
const settle = async () => { for (let i = 0; i < 60; i++) await null; await new Promise(r => setImmediate(r)); for (let i = 0; i < 60; i++) await null; };
const pass = async ms => { for (const end = clock + ms; ;) { await settle();
  const t = timers.filter(x => x.at <= end).sort((a, b) => a.at - b.at)[0]; if (!t) { clock = end; break; }
  clock = Math.max(clock, t.at); if (t.every) t.at += t.every; else timers = timers.filter(x => x !== t); t.f(); } await settle(); };
const store = o => ({getItem: k => k in o ? o[k] : null, setItem: (k, v) => { if (o.full) throw new Error('full'); o[k] = String(v); }, removeItem: k => { delete o[k]; }});
const local = {}, tab = {}, shell = new Map(), sound = new Map([['song', 1]]);
Object.defineProperty(globalThis, 'navigator', {value: {onLine: true}, configurable: true});
Object.assign(globalThis, {localStorage: store(local), sessionStorage: store(tab),
  caches: {keys: async () => ['crate-shell-v3', 'crate-audio'], open: async k => ({put: async (u, r) => { order.push('kept'); (k === 'crate-audio' ? sound : shell).set(u, await r.text()); }})}});
const page = v => `<title>x</title><meta name="crate-page" content="${v}">`;
globalThis.fetch = async (u, o) => { asked.push(u); const a = server(u); if (a instanceof Error) throw a;
  return {ok: true, status: 200, redirected: false, ...a, text: async () => a.text}; };
const up = v => u => ({text: u === '/m/' ? page(v) : JSON.stringify({v})});
"""

# One page load: the block as it is in m.html, around a page with this fingerprint.
OPEN = r"""
function open(mark) {
  const on = {}, els = {'#q': {id: 'q', value: ''}, '#rows': {scrollTop: 0}, '#plRows': {scrollTop: 0}, '#signin': {hidden: true}, '#toastBtn': {hidden: true},
    '#toast': {classList: {contains: c => c === 'stays' ? !!says.stays : says.on}}};
  opened = {A: {paused: true, pause() { this.paused = true; }}, dialog: null, active: null, busy: false, own: false, els, on};
  timers = []; says = {on: false, all: []}; classes = new Set(); asked = []; order = []; loads.length = 0;
  const document = {hidden: false, body: {classList: {contains: c => classes.has(c)}}, get activeElement() { return opened.active; },
    querySelector: s => s.startsWith('meta') ? (mark === null ? null : {content: mark}) : s === 'dialog[open]' ? opened.dialog : null, querySelectorAll: () => [],
    addEventListener: (k, f) => { on[k] = f; }};
  opened.document = document;
  globalThis.plists = {busy: () => opened.busy}; globalThis.ownLists = {busy: () => opened.own};
  const toast = (text, btn, fn) => { says.on = true; els['#toastBtn'].hidden = !btn; says.all.push(text + (btn ? ' / ' + btn : '')); says.fn = fn; };
  const make = new Function('document', 'addEventListener', '$', 'A', 'location', 'toast', 'gridFlush', 'render', `
    let opening = 0, writing = 0, flushing = null, filling = false, keeping = false, gridT = 0, makeWay = () => false;
    ${BLOCK}
    return {set: o => { if ('writing' in o) writing = o.writing; if ('filling' in o) filling = o.filling; if ('opening' in o) opening = o.opening; }, makeWay: () => makeWay(), askPage, updateNow, putBack, start: () => { putBack(); askReady = true; return askPage(); }};`);
  return Object.assign(opened, make(document, (k, f) => { on[k] = f; }, s => els[s], opened.A, {reload: () => { order.push('load'); loads.push(clock); timers = []; }}, toast, () => { order.push('grid'); }, () => { order.push('list'); }));
}
const back = async () => { opened.document.hidden = true; opened.on.visibilitychange(); opened.document.hidden = false; opened.on.visibilitychange(); await settle(); };
const fresh = () => { for (const o of [local, tab]) for (const k of Object.keys(o)) delete o[k]; shell.clear(); };
"""

SCENARIOS = r"""
(async () => {
  const out = {};
  // brought back on screen with a newer page out: kept on the phone first, then loaded, by itself; its songs' cache untouched
  fresh(); server = up(OLD); let p = open(OLD); p.start(); await settle(); out.same = {asked: [...asked], loads: loads.length};
  server = up(NEW); await pass(60e3); await back(); out.soon = {asked: asked.length, loads: loads.length};  // (a minute later: not asked again yet)
  await pass(150e3); out.due = {asked: asked.slice(1), loads: loads.length, order: [...order], kept: shell.get('/m/') === page(NEW), sound: sound.size, says: says.all};
  p = open(NEW); p.start(); await settle(); await pass(3600e3); out.after = {loads: loads.length, says: says.all};
  // never left: asked every 15 minutes, no more
  fresh(); server = up(OLD); p = open(OLD); p.start(); await settle(); await pass(3600e3 + 60e3); out.hour = asked.length;
  opened.document.hidden = true; asked = []; await pass(3600e3); out.away = asked.length;
  // no page in the answer: nothing at all
  out.nothing = {};
  const bad = {offline: () => new Error('Failed to fetch'), 500: () => ({ok: false, status: 500, text: ''}), 429: () => ({ok: false, status: 429, text: ''}),
    'signed out': u => ({redirected: true, text: '<h1>Sign in</h1>'}), 'sent elsewhere': u => ({redirected: true, ...up(NEW)(u)}), 'a sign-in page': () => ({text: '<h1>Sign in</h1>'}), 'no mark': () => ({text: '{"v": "__PAGE__"}'}), 'null': () => ({text: 'null'}),
    'the page not out yet': u => ({text: u === '/m/' ? page(OLD) : JSON.stringify({v: NEW})}),
    'the page fails': u => u === '/m/' ? {ok: false, status: 503, text: page(NEW)} : {text: JSON.stringify({v: NEW})}};
  for (const [k, f] of Object.entries(bad)) { fresh(); server = f; p = open(OLD); p.start(); await settle(); await pass(1200e3); await back(); await pass(60e3);
    out.nothing[k] = [loads.length, says.all.length, shell.size]; }
  fresh(); server = up(NEW); p = open('__PAGE__'); p.start(); await pass(1200e3); out.unmarked = [asked.length, loads.length];
  fresh(); p = open(OLD); navigator.onLine = false; Object.defineProperty(globalThis, 'navigator', {value: {onLine: false}, configurable: true}); p.start(); await pass(1200e3); out.offline = asked.length;
  Object.defineProperty(globalThis, 'navigator', {value: {onLine: true}, configurable: true}); await pass(31e3); out.online = loads.length;
  // in the middle of something: it waits, and goes once that is over
  out.waits = {};
  const mid = {'a song playing': [o => { o.A.paused = false; }, o => { o.A.paused = true; }], 'a song open': [() => classes.add('song'), () => classes.delete('song')],
    'a box open': [o => { o.dialog = {}; }, o => { o.dialog = null; }], 'words typed': [o => { o.active = {id: 'x', value: 'My set', matches: () => true}; }, o => { o.active = null; }],
    'a playlist edited': [o => { o.busy = true; }, o => { o.busy = false; }], 'a playlist sent': [o => { o.own = true; }, o => { o.own = false; }],
    'an edit written': [o => o.set({writing: 1}), o => o.set({writing: 0})], 'a song saving': [o => o.set({filling: true}), o => o.set({filling: false})],
    'a song on its way': [o => o.set({opening: 1}), o => o.set({opening: 0})],
    'an Undo': [o => { says.on = true; o.els['#toastBtn'].hidden = false; }, () => { says.on = false; }]};
  for (const [k, [start, end]] of Object.entries(mid)) { fresh(); server = up(NEW); p = open(OLD); start(p); p.start(); await pass(600e3); const held = loads.length, way = p.makeWay();
    const said = [...says.all]; end(p); if (k !== 'an Undo') says.on = false; await pass(13e3); out.waits[k] = [held, loads.length, said, way]; }
  // the note at the month's limit stays until it's tapped: it holds neither the update nor, with a song on, its button
  fresh(); server = up(NEW); p = open(OLD); says.on = says.stays = true; p.els['#toastBtn'].hidden = false; p.start(); await pass(30e3); out.limit = [loads.length];
  fresh(); server = up(NEW); p = open(OLD); says.on = says.stays = true; p.els['#toastBtn'].hidden = false; p.A.paused = false; p.start(); await pass(30e3); out.limit.push(loads.length, says.all);
  // a finger on it: ten quiet seconds first
  fresh(); server = up(NEW); p = open(OLD); p.on.pointerdown(); p.start(); await pass(8e3); out.finger = [loads.length]; await pass(6e3); out.finger.push(loads.length);
  // Update pressed with a song on: the song stops, what is being written is finished, then it loads
  fresh(); server = up(NEW); p = open(OLD); p.A.paused = false; p.start(); await pass(1e3); p.set({writing: 1}); const go = says.fn(); await pass(5e3); out.pressed = [p.A.paused, loads.length, p.makeWay()];
  p.set({writing: 0}); await pass(1e3); await go; out.pressed.push(loads.length, order.join(' '));
  // the page that came up is still the old one (the server slow, an old copy): once by itself, then only its button
  fresh(); server = up(NEW); let n = 0; for (let i = 0; i < 6; i++) { p = open(OLD); p.start(); await pass(60e3); says.on = false; await pass(600e3); n += loads.length; } out.loop = [n, says.all];
  server = up(NEW2); p = open(OLD); p.start(); await pass(60e3); out.nextOne = loads.length;
  // ... and nowhere to note it was tried: never by itself
  fresh(); local.full = 1; server = up(NEW); p = open(OLD); p.start(); await pass(600e3); out.unnoted = [loads.length, says.all]; delete local.full;
  // the list where it was
  fresh(); server = up(NEW); p = open(OLD); p.els['#q'].value = 'house'; p.els['#rows'].scrollTop = 900; p.start(); await pass(5e3);
  p = open(NEW); p.putBack(); out.place = [p.els['#q'].value, p.els['#rows'].scrollTop, order.join()]; p = open(NEW); p.putBack(); out.placeOnce = p.els['#q'].value;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "needs node")
class PhoneUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("// ---- a newer page")
        block = html[i:html.index("// ---- start ----", i)]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "update.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"const BLOCK = {json.dumps(block)};\n" + STUBS + OPEN + SCENARIOS)
            r = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_newer_page_loads_by_itself_when_the_app_is_back_on_screen(self):
        self.assertEqual(self.out["same"], {"asked": ["/m/version.json"], "loads": 0})
        self.assertEqual(self.out["soon"], {"asked": 1, "loads": 0})
        o = self.out["due"]
        self.assertEqual((o["asked"], o["loads"]), (["/m/version.json", "/m/"], 1))
        self.assertEqual((o["order"], o["kept"], o["sound"], o["says"]), (["kept", "load"], True, 1, []))
        self.assertEqual(self.out["after"], {"loads": 0, "says": []})

    def test_it_asks_every_15_minutes_and_only_on_screen(self):
        self.assertEqual((self.out["hour"], self.out["away"]), (5, 0))

    def test_no_answer_or_no_page_does_nothing(self):
        for k, v in self.out["nothing"].items():
            with self.subTest(k):
                self.assertEqual(v, [0, 0, 0])
        self.assertEqual((self.out["unmarked"], self.out["offline"], self.out["online"]), ([0, 0], 0, 1))

    def test_it_waits_for_what_is_going_on(self):
        for k, (held, then, said, way) in self.out["waits"].items():
            with self.subTest(k):
                self.assertEqual((held, then), (0, 1))
                self.assertEqual(said, ["New version / Update"] if k in ("a song playing", "a song open") else [])
                # (songs being saved stop for it between two, only when the page itself is all it waits for)
                self.assertEqual(way, k in ("a playlist sent", "an edit written", "a song saving"))
        self.assertEqual(self.out["finger"], [0, 1])

    def test_a_note_that_stays_holds_nothing_back(self):
        self.assertEqual(self.out["limit"], [1, 0, ["New version / Update"]])

    def test_update_finishes_what_is_being_written_first(self):
        self.assertEqual(self.out["pressed"], [True, 0, True, 1, "kept grid load"])

    def test_never_a_loop(self):
        self.assertEqual(self.out["loop"], [1, ["New version / Update"]])
        self.assertEqual(self.out["nextOne"], 1)
        self.assertEqual(self.out["unnoted"], [0, ["New version / Update"]])

    def test_the_list_is_where_it_was(self):
        self.assertEqual((self.out["place"], self.out["placeOnce"]), (["house", 900, "list"], ""))


class PageMark(unittest.TestCase):
    def test_the_page_says_which_one_it_is(self):
        page, v = app.phone_page()
        raw = b""
        for name in ("m.html", "sw.js"):
            with open(os.path.join(HERE, name), "rb") as f:
                raw += f.read()
        self.assertEqual(v, hashlib.sha256(raw).hexdigest()[:16])  # (cloud/test/phone-update.test.mjs: the cloud's is the same)
        self.assertEqual(page.count(f'<meta name="crate-page" content="{v}">'.encode()), 1)
        self.assertNotIn(b"__PAGE__", page)

    def test_a_change_to_the_page_or_its_worker_is_a_new_one(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(app, "DIR", d):
            seen = set()
            for m, sw in ((b"a __PAGE__", b"b"), (b"a2 __PAGE__", b"b"), (b"a __PAGE__", b"b2")):
                for name, data in (("m.html", m), ("sw.js", sw)):
                    with open(os.path.join(d, name), "wb") as f:
                        f.write(data)
                seen.add(app.phone_page()[1])
            self.assertEqual(len(seen), 3)

    def test_the_mac_serves_both(self):
        sent = []
        h = app.Handler.__new__(app.Handler)
        h.headers, h.send = {}, lambda code, body, *a: sent.append((code, body))
        for path in ("/m/", "/m/version.json"):
            h.path = path
            h.phone_get()
        page, v = app.phone_page()
        self.assertEqual(sent, [(200, page), (200, {"v": v})])


if __name__ == "__main__":
    unittest.main()
