"""The Crate starting up and restarting: the port answers at once with the loading screen, the real pages come once
the first round of answers is ready (get_ready, never longer than READY_MAX), and an open page that loses The Crate
shows the same screen and reloads itself when it's back (alive.js, run in node)."""
import http.client, json, os, random, shutil, subprocess, threading, time, unittest
from unittest import mock

import app
import club

HERE = os.path.dirname(os.path.abspath(__file__))


class Server:
    """main() on a free port, with the background jobs stubbed out and get_ready held until `go` is set."""
    def __init__(self, ready_steps=None):
        self.go = threading.Event()
        self.made = threading.Event()
        self.srv = None
        real = app.ThreadingHTTPServer
        def bind(addr, handler):
            self.srv = real(("127.0.0.1", 0), handler)
            self.made.set()
            return self.srv
        def ready():
            self.go.wait(5)
            app._ready.set()
        self.patches = [mock.patch.object(app, "ThreadingHTTPServer", bind),
                        mock.patch.object(app, "watch_downloads", lambda: None),
                        mock.patch.object(app, "rekordbox_closes", lambda: None),
                        mock.patch.object(app.soulseek, "check_all", lambda *a: None),
                        # (never the real Soulseek sharing: it would sign in with this Mac's saved Soulseek name)
                        mock.patch.object(app.SHARE, "run", lambda: None),
                        mock.patch.object(app.SHARE, "clear_stale", lambda: None),  # (nor this Mac's own slskd)
                        mock.patch.object(app, "tools", lambda *a: None),
                        mock.patch.object(app, "get_ready", ready),
                        mock.patch.object(app, "_ready", threading.Event()),
                        # (the pages themselves, not the sign-in screen a fresh checkout with no account shows)
                        mock.patch.dict(os.environ, {"CRATE_NO_GATE": "1"})]

    def __enter__(self):
        for p in self.patches:
            p.start()
        threading.Thread(target=app.main, daemon=True).start()
        assert self.made.wait(5)
        return self

    def __exit__(self, *a):
        self.go.set()
        self.srv.shutdown()
        self.srv.server_close()
        for p in reversed(self.patches):
            p.stop()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        c.request("GET", path, headers={"Host": f"localhost:{app.PORT}"})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r.getheader("Content-Type"), r.getheader("X-Crate-Boot"), body

    def post(self, path, body, origin=None, kind="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        c.request("POST", path, body=json.dumps(body), headers={
            "Host": f"localhost:{app.PORT}", "Origin": origin or f"http://localhost:{app.PORT}", "Content-Type": kind})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status


class StartUp(unittest.TestCase):
    def test_port_answers_with_the_loading_screen_until_ready(self):
        with Server() as s:
            code, kind, boot, body = s.get("/")
            self.assertEqual((code, kind), (200, "text/html; charset=utf-8"))
            self.assertIn(b"crateWait()", body)
            self.assertEqual(boot, app.BOOT)
            self.assertIn(b"crateWait()", s.get("/dj")[3])
            self.assertEqual(json.loads(s.get("/api/ready")[3]), {"ready": False, "boot": app.BOOT})
            s.go.set()
            for _ in range(100):
                if app._ready.is_set():
                    break
                time.sleep(0.02)
            self.assertEqual(json.loads(s.get("/api/ready")[3])["ready"], True)
            for path, page in (("/", "index.html"), ("/dj", "dj.html")):
                with open(os.path.join(HERE, page), "rb") as f:
                    raw = f.read()
                got = s.get(path)[3]
                self.assertEqual(got, app.booted(raw))
                self.assertIn(b'window.crateBoot = "%s";' % app.BOOT.encode(), got)  # the page knows its run
                self.assertEqual(got.replace(b'<script>window.crateBoot = "%s";</script>' % app.BOOT.encode(), b""), raw)
            self.assertIn(b"crateWait()", s.get("/loading")[3])  # kept by the service worker, always served

    def test_an_open_page_says_so_and_only_from_the_crate(self):
        """alive.js says a page is open (sharing on Soulseek runs only then); its last word uses sendBeacon."""
        o = app.slskshare.Open(None)
        with mock.patch.object(app, "OPEN", o), Server() as s:
            self.assertFalse(o())
            self.assertEqual(s.post("/api/alive", {"page": "p1"}, origin="https://evil.example"), 403)
            self.assertFalse(o())
            self.assertEqual(s.post("/api/alive", {"page": ""}), 400)
            self.assertEqual(s.post("/api/alive", {"page": "p1"}), 200)
            self.assertTrue(o())
            self.assertEqual(s.post("/api/alive", {"page": "p1", "gone": True}, kind="text/plain"), 200)
            self.assertFalse(o())

    def test_get_started_buttons_still_open_their_page(self):
        """/api/open {what} is the Get started buttons' (Full Disk Access, SoundCloud sign-in, virus scanner), never
        taken for an open page's heartbeat (that is /api/alive)."""
        asked = []
        o = app.slskshare.Open(None)
        with mock.patch.object(app, "OPEN", o), mock.patch.object(app, "state", lambda: {}), \
                mock.patch.object(app, "open_for_setup", lambda what: asked.append(what)), Server() as s:
            for what in ("fda", "soundcloud", "virus"):
                self.assertEqual(s.post("/api/open", {"what": what}), 200)
            self.assertEqual(asked, ["fda", "soundcloud", "virus"])
            self.assertFalse(o())  # (and nothing said a page is open)

    def test_a_page_asked_with_a_query_is_still_that_page(self):
        """The main page's "Open in Cue Editor" goes to /dj?cue=<file>#cues: never a 404, starting or ready."""
        with Server() as s:
            self.assertIn(b"crateWait()", s.get("/dj?cue=a%20b.mp3")[3])
            s.go.set()
            for _ in range(100):
                if app._ready.is_set():
                    break
                time.sleep(0.02)
            for path, page in (("/dj?cue=Artist%20-%20Song.mp3", "dj.html"), ("/?x=1", "index.html")):
                code, kind, _, body = s.get(path)
                with open(os.path.join(HERE, page), "rb") as f:
                    self.assertEqual((code, body), (200, app.booted(f.read())), path)
            self.assertEqual(s.get("/djx?cue=a")[0], 404)

    def test_scripts_are_served_and_the_worker_is_versioned(self):
        with Server() as s:
            code, kind, _, body = s.get("/alive.js")
            self.assertEqual((code, kind), (200, "text/javascript; charset=utf-8"))
            self.assertIn(b"crateWait", body)
            sw = s.get("/crate-sw.js")[3].decode()
            self.assertNotIn("__V__", sw)
            self.assertIn("crate-wait-", sw)
            self.assertIn("'/loading'", sw)

    def test_other_requests_are_answered_while_starting(self):
        with Server() as s, mock.patch.object(app, "state", lambda: {"ok": 1}):
            self.assertEqual(json.loads(s.get("/api/state")[3]), {"ok": 1})

    def test_both_pages_load_the_reconnect_script(self):
        for page in ("index.html", "dj.html"):
            with open(os.path.join(HERE, page), encoding="utf-8") as f:
                self.assertIn('<script src="/alive.js"></script>\n</head>', f.read(), page)

    def test_loading_page_keeps_its_script_whole(self):
        with mock.patch("builtins.open", mock.mock_open(read_data="var s = '</script>';")):
            page = app.loading_page().decode()
        self.assertIn("'<\\/script>'", page)
        self.assertEqual(page.count("</script>"), 2)


class GetReady(unittest.TestCase):
    def setUp(self):
        p = [mock.patch.object(app, "_ready", threading.Event()),
             mock.patch.object(app, "_qfill", lambda *a: None), mock.patch.object(app, "_qsave", lambda: None),
             mock.patch.object(app, "folder_songs", lambda *a: []), mock.patch.object(app, "song_folders", lambda: []),
             mock.patch.object(app, "AGAIN", "/nonexistent/again"), mock.patch.object(app.dj, "PY", "/nonexistent/py")]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def test_warms_both_pages_answers_then_is_ready(self):
        ran = []
        with mock.patch.object(app, "state", lambda: ran.append("state")), \
             mock.patch.object(app, "dj_state", lambda: ran.append("dj") or self.assertFalse(app._ready.is_set())):
            app.get_ready()
        self.assertEqual(ran, ["state", "dj"])
        self.assertTrue(app._ready.is_set())

    def test_quick_starters_go_before_the_song_scan(self):
        ran = []
        with mock.patch.object(app, "AGAIN", __file__), mock.patch.object(app.dj, "PY", __file__), \
             mock.patch.object(app.tempo, "NOTE", "/nonexistent/note"), \
             mock.patch.object(app, "dj_run", lambda *a: ran.append("dj_run")), \
             mock.patch.object(app, "search_again", lambda **k: ran.append("again")), \
             mock.patch.object(app, "_qfill", lambda *a: ran.append("scan")), \
             mock.patch.object(app, "state", lambda: ran.append("state")), \
             mock.patch.object(app, "dj_state", lambda: ran.append("dj")):
            app.get_ready()
        self.assertEqual(ran, ["dj_run", "again", "scan", "state", "dj"])

    def test_a_failing_step_never_keeps_the_pages_waiting(self):
        ran = []
        def boom():
            raise RuntimeError("no")
        with mock.patch.object(app, "state", boom), mock.patch.object(app, "dj_state", lambda: ran.append("dj")), \
             mock.patch("sys.stderr"):
            app.get_ready()
        self.assertEqual(ran, ["dj"])
        self.assertTrue(app._ready.is_set())

    def test_a_slow_step_waits_at_most_ready_max(self):
        hold = threading.Event()
        with mock.patch.object(app, "READY_MAX", 0.1), mock.patch.object(app, "state", lambda: hold.wait(5)), \
             mock.patch.object(app, "dj_state", lambda: None):
            t = threading.Thread(target=app.get_ready, daemon=True)
            t.start()
            self.assertTrue(app._ready.wait(2))
            self.assertTrue(t.is_alive())
            hold.set()
            t.join(5)


class ClubFinder(unittest.TestCase):
    def test_same_answer_as_searching_the_whole_file(self):
        rnd = random.Random(7)
        words = ["Song", "Mix", "Ünï", "a", "b.c", "x", "Remix (Edit)", "ä"]
        names = ["".join(rnd.choice(words) for _ in range(rnd.randint(1, 4))) + rnd.choice([".mp3", ".flac", ".MP3", "", ".x"])
                 for _ in range(300)] + [".mp3", "nope.mp3", "x"]
        kept = rnd.sample(names, 120)
        data = b"\x00".join(n.encode("utf-16-le") if i % 2 else n.encode("utf-8") for i, n in enumerate(kept))
        has = club._finder(data)
        for n in names:
            for enc in ("utf-16-le", "ascii"):
                if enc == "ascii" and not n.isascii():
                    continue
                b = n.encode(enc)
                self.assertEqual(has(b, enc, n), b in data, (n, enc))


NODE = r"""
const assert = require('assert');
const fs = require('fs');
const shown = [], els = {};
let reloads = 0, ready = [], boots = [], fail = [], calls = [], readyBoot = 'A';
const el = tag => ({ tag, children: [], attrs: {}, append(...c) { this.children.push(...c); c.forEach(x => { if (x.id) els[x.id] = x; }); },
  setAttribute(k, v) { this.attrs[k] = v; } });
globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'), documentElement: el('html') };
globalThis.location = { href: 'http://localhost:4780/dj', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
const realTimeout = setTimeout;
globalThis.setTimeout = f => realTimeout(f, 0);
const res = (body, boot) => ({ ok: true, headers: { get: k => k === 'X-Crate-Boot' ? boot : null }, json: async () => body });
globalThis.fetch = async (url) => {
  calls.push(String(url));
  if (String(url).endsWith('/api/ready')) {
    const r = ready.shift();
    if (r === 'down') throw new TypeError('Failed to fetch');
    return res({ ready: r }, readyBoot);
  }
  const f = fail.shift();
  if (f) throw f;
  return res({}, boots.shift());
};
globalThis.window = globalThis;
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
window.crateReload = () => { reloads++; };
const tick = () => new Promise(r => realTimeout(r, 20));
const until = async (f) => { for (let i = 0; i < 200 && !f(); i++) await tick(); assert.ok(f()); };

(async () => {
  // 1. same run: nothing happens
  boots = ['A', 'A'];
  await fetch('/api/state'); await fetch('/api/state');
  await tick();
  assert.strictEqual(els.crateWait, undefined);

  // 2. an aborted request is never a restart
  const abort = new Error('aborted'); abort.name = 'AbortError';
  fail = [abort];
  await fetch('/api/dj').catch(() => {});
  await tick();
  assert.strictEqual(els.crateWait, undefined);

  // 3. one blip, but The Crate is there and ready: nothing shows
  fail = [new TypeError('Failed to fetch')]; ready = [true];
  await fetch('/api/state').catch(() => {});
  await tick(); await tick();
  assert.strictEqual(els.crateWait, undefined);

  // 4. a request to another site failing is not The Crate going away
  fail = [new TypeError('Failed to fetch')];
  const before = calls.length;
  await fetch('https://example.com/x').catch(() => {});
  await tick();
  assert.strictEqual(calls.length, before + 1);
  assert.strictEqual(els.crateWait, undefined);

  // 5. The Crate goes away: the screen shows, it waits while down and while starting, then reloads once
  fail = [new TypeError('Failed to fetch')];
  ready = ['down', 'down', 'down', false, false, true];
  await fetch('/api/state').catch(() => {});
  await until(() => els.crateWait);
  assert.strictEqual(els.crateWait.attrs.role, 'status');
  assert.strictEqual(els.crateWait.children[0].children[1].textContent, 'The Crate');  // under the red logo
  await until(() => reloads === 1);
  assert.strictEqual(ready.length, 0);
  await tick(); await tick();
  assert.strictEqual(reloads, 1);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""

NODE_BOOT = r"""
const assert = require('assert');
const fs = require('fs');
const els = {};
let reloads = 0;
const el = tag => ({ children: [], attrs: {}, append(...c) { this.children.push(...c); c.forEach(x => { if (x.id) els[x.id] = x; }); }, setAttribute(k, v) { this.attrs[k] = v; } });
globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'), documentElement: el('html') };
globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
const realTimeout = setTimeout;
globalThis.setTimeout = f => realTimeout(f, 0);
let boots = ['A', 'B'], ready = [false, true];
const res = (body, boot) => ({ ok: true, headers: { get: k => k === 'X-Crate-Boot' ? boot : null }, json: async () => body });
globalThis.fetch = async url => String(url).endsWith('/api/ready') ? res({ ready: ready.shift() }, 'B') : res({}, boots.shift());
globalThis.window = globalThis;
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
window.crateReload = () => { reloads++; };
(async () => {
  await fetch('/api/state');
  assert.strictEqual(els.crateWait, undefined);
  await fetch('/api/state');  // answered by a new run of The Crate: it restarted between two polls
  assert.ok(els.crateWait);
  for (let i = 0; i < 100 && !reloads; i++) await new Promise(r => realTimeout(r, 20));
  assert.strictEqual(reloads, 1);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


# A page served by one run whose first request is answered by the next (a restart in between) still reloads.
NODE_EARLY = r"""
const assert = require('assert');
const fs = require('fs');
const els = {};
let reloads = 0;
const el = tag => ({ children: [], attrs: {}, append(...c) { this.children.push(...c); c.forEach(x => { if (x.id) els[x.id] = x; }); }, setAttribute(k, v) { this.attrs[k] = v; } });
globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'), documentElement: el('html') };
globalThis.location = { href: 'http://localhost:4780/dj', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
const realTimeout = setTimeout;
globalThis.setTimeout = f => realTimeout(f, 0);
const res = (body, boot) => ({ ok: true, headers: { get: k => k === 'X-Crate-Boot' ? boot : null }, json: async () => body });
globalThis.fetch = async url => String(url).endsWith('/api/ready') ? res({ ready: true }, 'B') : res({}, 'B');
globalThis.window = globalThis;
window.crateBoot = 'A';
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
window.crateReload = () => { reloads++; };
(async () => {
  await fetch('/api/state');
  assert.ok(els.crateWait);
  for (let i = 0; i < 100 && !reloads; i++) await new Promise(r => realTimeout(r, 20));
  assert.strictEqual(reloads, 1);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""

# A page that keeps landing back on the screen though The Crate is ready never reloads in a quick loop.
NODE_LOOP = r"""
const assert = require('assert');
const fs = require('fs');
const els = {}, store = {}, delays = [];
let reloads = 0;
const el = tag => ({ children: [], attrs: {}, append(...c) { this.children.push(...c); c.forEach(x => { if (x.id) els[x.id] = x; }); }, setAttribute(k, v) { this.attrs[k] = v; } });
globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'), documentElement: el('html') };
globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
globalThis.sessionStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const realTimeout = setTimeout;
globalThis.setTimeout = (f, ms) => { delays.push(ms); return realTimeout(f, 0); };
const res = body => ({ ok: true, headers: { get: () => null }, json: async () => body });
globalThis.fetch = async () => res({ ready: true });
globalThis.window = globalThis;
const load = () => { eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8')); window.crateReload = () => { reloads++; }; };
(async () => {
  for (let i = 1; i <= 4; i++) {  // each pass is the page loaded afresh onto the screen
    delete els.crateWait; delays.length = 0;
    load(); window.crateWait();
    assert.strictEqual(delays[0], i <= 3 ? 400 : 30000, 'pass ' + i);
    for (let j = 0; j < 100 && reloads < i; j++) await new Promise(r => realTimeout(r, 5));
    assert.strictEqual(reloads, i);
  }
  assert.strictEqual(JSON.parse(store.crateWait).length, 4);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""

# The service worker: the screen only when The Crate is away, never for a page that fails while it is up.
NODE_SW = r"""
const assert = require('assert');
const fs = require('fs');
const on = {};
let up = true;
const SCREEN = { screen: true }, ERROR = { error: true };
globalThis.self = { addEventListener: (k, f) => { on[k] = f; } };
globalThis.location = { origin: 'http://localhost:4780' };
globalThis.Response = { error: () => ERROR };
globalThis.caches = { match: async () => SCREEN };
globalThis.fetch = async u => { if (String(u).endsWith('/api/ready') && up) return { ok: true }; throw new TypeError('Failed to fetch'); };
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
const nav = async (path, mode = 'navigate') => {
  let got = 'network';
  on.fetch({ request: { mode, url: 'http://localhost:4780' + path }, respondWith: p => { got = p; } });
  return got === 'network' ? got : await got;
};
(async () => {
  assert.strictEqual(await nav('/free'), ERROR);       // The Crate is up, the page failed: the browser's own error
  up = false;
  assert.strictEqual(await nav('/dj'), SCREEN);        // The Crate is away: the loading screen
  assert.strictEqual(await nav('/m/'), 'network');     // the phone page has its own worker
  assert.strictEqual(await nav('/api/state', 'cors'), 'network');
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


# A page says it's open: once on opening, every minute, again when back from the page cache, and as it closes.
NODE_OPEN = r"""
const assert = require('assert');
const fs = require('fs');
const posts = [], beacons = [], on = {}, every = [];
globalThis.document = { getElementById: () => null };
globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', reload() {} };
globalThis.fetch = async (url, init) => { posts.push([String(url), init]); return { ok: true, headers: { get: () => null } }; };
globalThis.setInterval = (f, ms) => { every.push([f, ms]); };
globalThis.addEventListener = (k, f) => { on[k] = f; };
Object.defineProperty(globalThis, 'navigator', { value: { sendBeacon: (u, b) => { beacons.push([u, b]); return true; } } });
globalThis.window = globalThis;
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
(async () => {
  assert.strictEqual(posts.length, 1);
  const [url, init] = posts[0];
  assert.strictEqual(url, '/api/alive');
  assert.strictEqual(init.method, 'POST');
  const page = JSON.parse(init.body).page;
  assert.ok(page.length > 8);
  assert.deepStrictEqual(every.map(e => e[1]), [60000]);
  every[0][0]();
  on.pageshow({ persisted: false });
  on.pageshow({ persisted: true });
  assert.strictEqual(posts.length, 3);
  assert.ok(posts.every(p => JSON.parse(p[1].body).page === page));
  on.pagehide();
  assert.strictEqual(beacons.length, 1);
  assert.strictEqual(beacons[0][0], '/api/alive');
  assert.deepStrictEqual(JSON.parse(await beacons[0][1].text()), { page, gone: true });
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "node not on this Mac")
class Reconnect(unittest.TestCase):
    def run_node(self, script, path="alive.js"):
        r = subprocess.run(["node", "-e", script, "--", os.path.join(HERE, path)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip(), "ok")

    def test_server_away_shows_the_screen_and_reloads_when_back(self):
        self.run_node(NODE)

    def test_a_restart_between_polls_reloads_too(self):
        self.run_node(NODE_BOOT)

    def test_a_restart_before_the_first_request_reloads_too(self):
        self.run_node(NODE_EARLY)

    def test_never_a_quick_reload_loop(self):
        self.run_node(NODE_LOOP)

    def test_an_open_page_says_so_every_minute_and_as_it_closes(self):
        self.run_node(NODE_OPEN)

    def test_worker_shows_the_screen_only_when_the_crate_is_away(self):
        self.run_node(NODE_SW, "crate-sw.js")


if __name__ == "__main__":
    unittest.main()
