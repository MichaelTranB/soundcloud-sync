"""The Cue Editor on a busy Mac (Dec 26: a song's cues saved from two places while every answer took 20 seconds, the
next song's deck stayed blank and "Put them back" showed nothing). A song always loads, one slow answer never holds
the others, a refused or lost save sorts itself out, what you did is kept until the app has it, and nothing automatic
changes a song you are at.

    python3 -m unittest test_editor_safe

Temp folders only."""
import io, json, os, shutil, subprocess, tempfile, threading, time, unittest
from unittest import mock

import app, cueedit, oneflight, smartedit

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")


def cue(s, name):
    return {"ms": int(s * 1000), "s": s, "name": name, "code": 1}


def names(pads):
    return [c and c["name"] for c in pads]


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        open(os.path.join(self.tmp, "a.aiff"), "wb").close()
        kept = {"out": None, "dir": None, "of": 0, "press": 0, "at": 0.0, "took": 0.0, "soon": False, "built": 0,
                "busy": False, "err": None}
        for p in (mock.patch.object(app, "DIR", self.tmp), mock.patch.object(app, "OUT", self.tmp),
                  mock.patch.object(app, "dj_run"), mock.patch.object(app, "rb_running", return_value=True),
                  mock.patch.dict(app._dj_kept, kept)):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, method, path, body=None):
        h = app.Handler.__new__(app.Handler)
        h.path, h.command = path, method
        raw = json.dumps(body or {}).encode()
        host = f"localhost:{app.PORT}"
        h.headers = {"Host": host, "Origin": "http://" + host, "Content-Length": str(len(raw))}
        h.rfile, got = io.BytesIO(raw), {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_GET() if method == "GET" else h.do_POST()
        return got["code"], got["reply"]

    def save(self, pads, base=(), v=0, mem=(), **more):
        full = lambda x: list(x) + [None] * (8 - len(x))
        return self.ask("POST", "/api/dj/padcues", {"file": "a.aiff", "base": full(base), "baseMem": [],
                                                    "pads": full(pads), "mem": list(mem), "v": v, **more})

    def now(self):
        return names(app.pad_cues("a.aiff")["pads"])[:4]


class TheSamePadTwice(Server):
    def test_an_old_page_and_another_save_on_the_same_song(self):
        """What happened: the page has the song open, another program saves it, then the page saves on its old copy.
        Never turned away: the pads you changed are yours, the ones you didn't touch take the newer cue."""
        self.assertEqual(self.save([cue(1, "Old A"), cue(2, "Old B")])[0], 200)
        old = [cue(1, "Old A"), cue(2, "Old B")]
        self.assertEqual(self.save([cue(5, "Their A"), cue(2, "Old B"), cue(6, "Their C")], old, v=1)[0], 200)
        code, r = self.save([cue(7, "My A"), cue(2, "Old B"), None, cue(8, "My D")], old, v=1, slim=1, id="x1")
        self.assertEqual(code, 200)
        self.assertEqual(self.now(), ["My A", "Old B", "Their C", "My D"])
        self.assertEqual(names(r["merged"]["pads"])[:4], self.now())  # (the page takes in what it didn't have)

    def test_a_save_sent_again_goes_in_once(self):
        """The answer got lost, the page sends the same save again; meanwhile another screen changed that pad."""
        self.assertEqual(self.save([cue(1, "Mine")], id="one", slim=1)[0], 200)
        self.assertEqual(self.save([cue(2, "Theirs")], [cue(1, "Mine")], v=1, id="two")[0], 200)
        code, r = self.save([cue(1, "Mine")], id="one", slim=1, again=1)
        self.assertEqual((code, r["v"], names(r["merged"]["pads"])[0]), (200, 2, "Theirs"))
        self.assertEqual((self.now()[0], oneflight.version(self.tmp, "cue:a.aiff")), ("Theirs", 2))

    def test_a_save_kept_in_the_browser_gives_way_to_a_change_made_after_it(self):
        made = time.time() - 3000
        self.assertEqual(self.save([cue(2, "Newer A")])[0], 200)
        code, _ = self.save([cue(1, "Kept A"), cue(3, "Kept B")], v=0, id="k", at=made, again=1)
        self.assertEqual((code, self.now()[:2]), (200, ["Newer A", "Kept B"]))
        times = cueedit._read(self.tmp)["a.aiff"]["times"]
        self.assertAlmostEqual(times["hot:B"], made, delta=1)  # (a deck's own change since then still wins)

    def test_a_save_made_just_now_has_no_older_time(self):
        self.assertEqual(self.save([cue(2, "Newer A")])[0], 200)
        self.assertEqual(self.save([cue(1, "Mine")], v=0, id="k", at=time.time() - 5)[0], 200)
        self.assertEqual(self.now()[0], "Mine")

    def test_the_pages_save_never_waits_for_the_whole_page(self):
        with mock.patch.object(app, "dj_state", side_effect=AssertionError("worked out")):
            self.assertEqual(self.save([cue(1, "One")], slim=1, id="q"), (200, {"v": 1}))
            grid = {"file": "a.aiff", "bpm": 128, "t0": 0.05, "b0": 0, "v": 0, "slim": 1}
            code, r = self.ask("POST", "/api/dj/grid", grid)
        self.assertIn(code, (200, 400))  # (no beat grid in an empty file: said, not worked out)


class OneAnswer(Server):
    """dj_answer(): however many pages ask, one is worked out at a time, and a slow one never holds the page."""
    def test_many_looks_at_once_work_it_out_once(self):
        ran, go = [], threading.Event()

        def slow():
            ran.append(1)
            go.wait(5)
            return {"n": len(ran)}
        got = []
        with mock.patch.object(app, "dj_state", side_effect=slow):
            ts = [threading.Thread(target=lambda: got.append(app.dj_answer())) for _ in range(8)]
            [t.start() for t in ts]
            time.sleep(.2)
            go.set()
            [t.join(5) for t in ts]
        self.assertEqual((len(ran), got), (1, [{"n": 1}] * 8))

    def test_a_slow_answer_gives_the_kept_one_and_the_next_look_gets_the_new_one(self):
        with mock.patch.object(app, "dj_state", return_value={"n": 1}):
            app.dj_answer()
        go = threading.Event()
        with mock.patch.object(app, "dj_state", side_effect=lambda: (go.wait(5), {"n": 2})[1]), \
                mock.patch.object(app, "DJ_WAIT", .1):
            t0 = time.time()
            self.assertEqual(app.dj_answer(), {"n": 1})
            self.assertLess(time.time() - t0, 1)
            go.set()
            time.sleep(.2)
            self.assertEqual(app.dj_answer(), {"n": 2})

    def test_after_a_press_the_answer_is_worked_out_since(self):
        go = threading.Event()
        with mock.patch.object(app, "dj_state", return_value={"n": 1}):
            app.dj_answer()
        with mock.patch.object(app, "dj_state", side_effect=lambda: (go.wait(5), {"n": 2})[1]), \
                mock.patch.object(app, "DJ_WAIT", .05):
            app.dj_pressed()
            threading.Timer(.3, go.set).start()
            self.assertEqual(app.dj_answer(), {"n": 2})

    def test_an_error_is_passed_on_and_the_next_look_tries_again(self):
        with mock.patch.object(app, "dj_state", side_effect=OSError("busy")):
            self.assertRaises(OSError, app.dj_answer)
        with mock.patch.object(app, "dj_state", return_value={"n": 3}):
            self.assertEqual(app.dj_answer(), {"n": 3})


class OpenSongs(Server):
    def test_loading_and_using_a_song_says_it_is_open(self):
        self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
        self.assertEqual(self.ask("GET", "/api/dj/padcues?f=a.aiff")[0], 200)
        self.assertTrue(cueedit.is_open(self.tmp, "a.aiff"))
        with mock.patch.object(cueedit.time, "time", return_value=time.time() + cueedit.OPEN_SECS + 1):
            self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
            self.assertEqual(self.ask("GET", "/api/dj/open?f=a.aiff&f=gone.aiff")[0], 200)
            self.assertTrue(cueedit.is_open(self.tmp, "a.aiff"))
        self.assertFalse(cueedit.is_open(self.tmp, "gone.aiff"))

    def test_a_note_that_cant_be_read_or_written_holds_nothing_up(self):
        with open(os.path.join(self.tmp, cueedit.OPEN), "w") as f:
            f.write("{half")
        self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
        with mock.patch.object(cueedit.os, "replace", side_effect=OSError("full")):
            cueedit.opened(self.tmp, "a.aiff")

    def test_a_redo_left_for_an_open_song_goes_on_later(self):
        with open(os.path.join(self.tmp, os.path.basename(smartedit.FILE)), "w") as f:
            json.dump({"songs": {"a.aiff": {"again": True}}}, f)
        made = []
        with mock.patch.dict(app._dj, {"redo": None, "timer": None}), \
                mock.patch.object(app.threading, "Timer",
                                  side_effect=lambda s, go: made.append((s, go)) or mock.Mock()):
            app.redo_later()
            self.assertEqual(made, [])  # (not open: the run did it)
            cueedit.opened(self.tmp, "a.aiff")
            app.redo_later()
            app.redo_later()
            self.assertEqual(len(made), 1)
            self.assertGreater(made[0][0], cueedit.OPEN_SECS)
            made[0][1]()
            app.dj_run.assert_called_once_with(0)


class LowPriority(unittest.TestCase):
    def test_every_sync_copy_and_decks_update_the_app_starts_is_niced(self):
        import re
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        jobs = [m for m in re.findall(r"Popen\((.{0,90})", src)
                if re.search(r"(sync|usb|soulseek-now)\.sh\"|autodecks\.py|dj\.py|kind \+", m)]
        self.assertGreater(len(jobs), 10)
        self.assertEqual([j for j in jobs if not j.startswith("low(")], [])
        self.assertEqual(subprocess.run(app.low(["/bin/sh", "-c", "ps -o ni= -p $$"]), capture_output=True,
                                        text=True).stdout.strip(), str(min(20, os.nice(0) + 10)))


# Names a cut-out piece of the page doesn't have are functions that do nothing: only what a test is about is real.
AROUND = r"""
const said = [], calls = [], decks = [], noop = () => {};
const store = {}; const localStorage = new Proxy(store, { get: (o, k) => k === 'getItem' ? x => (x in o ? o[x] : null) :
  k === 'setItem' ? (x, v) => { o[x] = String(v); } : k === 'removeItem' ? x => { delete o[x]; } : o[k] });
const nap = ms => new Promise(go => setTimeout(go, ms));
const answer = (status, j) => ({ ok: status < 400, status, json: async () => j, text: async () => JSON.stringify(j) });
const base = { said, calls, decks, localStorage, console, setTimeout, clearTimeout, setInterval: noop, quant: false,
  isUsb: f => /^usb/.test(f), onMac: f => ({ file: f, title: f }), S: { songs: [] }, FAST: 1,
  say: (D, t, bad) => said.push((bad ? '! ' : '') + t), leave: async () => true,
  document: { dispatchEvent: noop, hidden: false }, CustomEvent: function () {}, addEventListener: noop,
  deckAudio: src => { const a = { src, currentTime: 0, duration: 0, paused: true, close() { a.closed = true; }, setLock: noop };
    base.fetch(src).then(r => { if (r.ok) { a.duration = 200; a.onloadedmetadata && a.onloadedmetadata(); } else a.onerror && a.onerror(); },
      () => a.onerror && a.onerror()); return a; },
  bandWave: w => w, withV: (D, k, f, b) => ({ ...b, v: (D.vs || {})[k + f] || 0 }),
  seen: (D, k, f, v) => { if (v != null) (D.vs = D.vs || {})[k + f] = v; }, tick: () => false };
const page = js => { const env = new Proxy(base, { has: (o, k) => k in o || !(k in globalThis), get: (o, k) => k === Symbol.unscopables ?
  undefined : k in o ? o[k] : noop }); return new Function('env', 'with (env) { ' + js + ' }')(env); };
const pads = (...x) => [...x, ...Array(8 - x.length).fill(null)], c = (s, name) => ({ s, ms: s * 1000, name, code: 1 });
const deck = more => { const D = { n: 0, busy: { hidden: true }, undo: [], naming: -1, notes: [], saving: 0, pads: pads(), mem: [], ...more };
  decks.push(D); return D; };
const n = p => p.map(x => x && x.name).slice(0, 4);
"""


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8") as f:
            js = f.read()
        cut = lambda a, b: js[(i := js.index(a)):js.index(b, i)]
        load = cut("  const rest = ms =>", "  const WHEEL = ")
        edits = cut("  const per = g =>", "  const now =") + cut("  function setGrid(D, g, why)", "  function sendGrid(D)") + \
            cut("  const snapshot = D =>", "  // ---- the waveforms")
        # (the page's own waits, a hundred times shorter)
        cls.js = (load + edits + "\nreturn { load, refresh, change, save, reload, resend, stale, away, keptEdits, pending, waiting };")\
            .replace("setTimeout(go, ", "setTimeout(go, .01 * ").replace("rest(3000)", "rest(300)")

    def run_js(self, scenario):
        code = AROUND + "const P = page(%s); base.drawHead = P.waiting;\n(async () => { %s })().then(() => process.exit(0), e => { console.error(e.stack); " \
            "process.exit(1); });" % (json.dumps(self.js), scenario)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        return json.loads(r.stdout)

    def test_each_part_shows_as_it_comes_and_loading_says_so_until_all_are_in(self):
        got = self.run_js("""
let wave; base.fetch = async u => { if (u.startsWith('/wave')) { await new Promise(go => { wave = go; }); return answer(200, { w: 1 }); }
  if (u.startsWith('/play')) return answer(200); return answer(200, { pads: pads(c(1, 'A')), mem: [], v: 4 }); };
const D = deck(), out = {}; const l = P.load(D, { file: 'b.aiff' }); await nap(0); out.start = D.busy.hidden;
await l; out.cues = [n(D.pads)[0], D.ready, D.audio.duration, D.busy.hidden];
wave(); await nap(20); out.end = [!!D.wave, D.busy.hidden]; console.log(JSON.stringify(out));""")
        self.assertEqual(got, {"start": False, "cues": ["A", True, 200, False], "end": [True, True]})

    def test_what_didnt_answer_is_asked_again_until_it_comes(self):
        got = self.run_js("""
const t = {}; base.fetch = async u => { const k = u.split('?')[0]; t[k] = (t[k] || 0) + 1;
  if (t[k] < 3) { if (t[k] === 1) throw new Error('no answer'); return answer(503, {}); }
  return answer(200, k === '/api/dj/padcues' ? { pads: pads(c(1, 'A')), mem: [], v: 1 } : { w: 1 }); };
const D = deck(); await P.load(D, { file: 'b.aiff' }); for (let i = 0; i < 200 && !D.busy.hidden; i++) await nap(10);
console.log(JSON.stringify([n(D.pads)[0], !!D.wave, D.audio.duration, D.busy.hidden, D.cant, said]));""")
        self.assertEqual(got, ["A", True, 200, True, "", []])

    def test_a_song_that_isnt_there_stops_loading_and_says_so(self):
        got = self.run_js("""
base.fetch = async () => answer(404, {}); const D = deck(); await P.load(D, { file: 'b.aiff' }); await nap(30);
console.log(JSON.stringify([D.busy.hidden, said]));""")
        self.assertEqual(got, [True, ["! This song isn't on your Mac any more."]])

    def test_the_song_before_never_lands_on_the_next_one(self):
        got = self.run_js("""
let slow; base.fetch = async u => { if (/padcues.*a\\.aiff/.test(u)) { await new Promise(go => { slow = go; }); return answer(200, { pads: pads(c(1, 'OfA')), mem: [] }); }
  return answer(200, u.startsWith('/api') ? { pads: pads(c(2, 'OfB')), mem: [] } : { w: 1 }); };
const D = deck(); const a = P.load(D, { file: 'a.aiff' }); await nap(5); await P.load(D, { file: 'b.aiff' }); slow(); await a; await nap(5);
console.log(JSON.stringify([D.song.file, n(D.pads)[0]]));""")
        self.assertEqual(got, ["b.aiff", "OfB"])

    # what you did, on an app that loses answers: the server here takes a save's id once, as app.py does
    APP = r"""
const db = { pads: pads(c(1, 'A')), mem: [], v: 1, ids: [] }, posts = []; let mode = [];
base.fetch = async (u, o) => { if (!o || !o.method) return u.startsWith('/api/dj/padcues') ? answer(200, JSON.parse(JSON.stringify(db))) : answer(200, { w: 1 });
  const b = JSON.parse(o.body), m = mode.shift(); posts.push(b.id);
  if (m === 'down') throw new Error('no answer'); if (m === 'no') return answer(400, { error: 'No.' });
  if (!db.ids.includes(b.id)) { db.ids.push(b.id); db.v++; b.pads.forEach((p, i) => { if (JSON.stringify(p) !== JSON.stringify(b.base[i])) db.pads[i] = p; }); }
  if (m === 'lost') throw new Error('no answer');
  return answer(200, { v: db.v, merged: { pads: db.pads, mem: db.mem } }); };
const A = { file: 'a.aiff', title: 'Song A' }, B = { file: 'b.aiff', title: 'Song B' };
const settle = async () => { for (let i = 0; i < 300; i++) { await nap(5); if (!P.pending('a.aiff').length) break; } await nap(20); };
"""

    def test_a_save_whose_answer_got_lost_goes_in_once_and_nothing_is_said(self):
        got = self.run_js(self.APP + """
const D = deck(); await P.load(D, A); mode = ['lost', 'down'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); const kept = P.keptEdits().length; await settle();
console.log(JSON.stringify([kept, new Set(posts).size, posts.length, db.v, n(db.pads), P.keptEdits().length, !!D.stale, said.filter(x => x[0] === '!')]));""")
        self.assertEqual(got, [1, 1, 3, 2, ["A", "Mine", None, None], 0, False, []])

    def test_the_other_places_pads_come_onto_the_page_with_no_message(self):
        got = self.run_js(self.APP + """
const D = deck(); await P.load(D, A); db.pads[0] = c(9, 'Theirs'); db.v++;
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await settle();
console.log(JSON.stringify([n(D.pads), n(db.pads), said.filter(x => x[0] === '!')]));""")
        self.assertEqual(got, [["Theirs", "Mine", None, None]] * 2 + [[]])

    def test_after_a_crash_what_was_kept_goes_in_by_itself(self):
        got = self.run_js(self.APP + """
let D = deck(); await P.load(D, A); mode = Array(99).fill('down');
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(30); const before = n(db.pads);
decks.length = 0; const kept = { ...store }; const Q = page(%s);  // (the page opened again: nothing but what the browser kept)
D = deck(); mode = []; await Q.load(D, B); await nap(60);
console.log(JSON.stringify([before, Object.keys(kept).length, n(db.pads), Q.keptEdits().length]));""" % json.dumps(self.js))
        self.assertEqual(got, [["A", None, None, None], 1, ["A", "Mine", None, None], 0])

    def test_put_them_back_ends_with_the_song_on_the_deck_and_your_cues_on_it(self):
        """A save turned down while the next song is on: one message, and its button brings the song back with yours."""
        got = self.run_js(self.APP + """
let button; base.mk = (t, o, ...k) => ({ t, ...o, k });
base.$ = id => id === 'ceSaid' ? { append: (x, b) => { button = b; } } : null;
const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await P.load(D, B); await settle();
const told = said.filter(x => x[0] === '!'), kept = P.keptEdits().length;
await button.onclick(); await nap(20); await settle(); const at = [D.song.file, n(D.pads), D.ready, D.busy.hidden];
console.log(JSON.stringify([told, kept, at, n(db.pads), said.includes('✓ Your changes are back.'), said[said.length - 1], P.keptEdits().length]));""")
        self.assertEqual(got[0], ["! Your changes to Song A weren't saved."])
        self.assertEqual(got[1:3], [1, ["a.aiff", ["A", "Mine", None, None], True, True]])
        self.assertEqual(got[3], ["A", "Mine", None, None])
        self.assertEqual((got[4], got[5][:7], got[6]), (True, "✓ Saved", 0))

    def test_a_usb_save_turned_down_says_why_and_isnt_sent_over_and_over(self):
        got = self.run_js(self.APP + """
const D = deck(), U = { file: 'usb:1', title: 'Song U' }; await P.load(D, U); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(60); await P.resend(); await P.resend();
console.log(JSON.stringify([said.filter(x => x[0] === '!'), posts.length, P.keptEdits().length]));""")
        self.assertEqual(got, [["! No. Your changes to Song U weren't saved."], 1, 1])

    def test_a_browser_that_keeps_nothing_still_saves(self):
        got = self.run_js(self.APP + """
base.localStorage = new Proxy({}, { get() { throw new Error('blocked'); }, ownKeys() { throw new Error('blocked'); } });
const D = deck(); await P.load(D, A); P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await settle();
console.log(JSON.stringify(n(db.pads)));""")
        self.assertEqual(got, ["A", "Mine", None, None])

    def test_a_slow_page_answer_never_holds_the_next_song(self):
        """The cause on Dec 26: /api/dj took 22 seconds and was asked for every 4, so its waiting answers and the save's
        held all six of the browser's connections, and the next song's sound, waveform and cues weren't even asked for."""
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("async function load(first) {")
        poll = html[html.rindex("\n\n", 0, i):html.index("\n}\n", i) + 3]
        code = """
const document = { hidden: false }; let saving = 0, raw = '', S = {}; const draw = () => {}, unskel = () => {};
let free = 6; const line = [], began = {}; const next = () => { while (free && line.length) { free--; line.shift()(); } };
globalThis.fetch = u => new Promise(res => { line.push(() => { began[u] = Date.now(); setTimeout(() => { free++; next();
  res({ ok: true, text: async () => '{}' }); }, u === '/api/dj' || u === 'save' ? 660 : 1); }); next(); });  // (22 s, thirty times faster)
%s
const poll = setInterval(load, 120); setTimeout(fetch, 1000, 'save');
setTimeout(() => { clearInterval(poll); const t0 = Date.now(); for (const u of ['/play', '/wave', '/padcues']) fetch(u);
  setTimeout(() => { console.log(JSON.stringify(Object.keys(began).filter(u => /^.(play|wave|pad)/.test(u) && began[u] - t0 < 50))); process.exit(0); }, 60); }, 1290);
""" % poll
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, '["/play","/wave","/padcues"]'), r.stderr[-600:])


@unittest.skipUnless(NODE, "no node")
class PhoneOpens(unittest.TestCase):
    """m.html: a song kept on the phone opens from there when the Mac takes long; what's newer comes onto it after."""
    STUBS = """
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v)), wait0 = setTimeout, nap = ms => new Promise(go => wait0(go, ms));
globalThis.setTimeout = (f, ms, ...a) => wait0(f, ms / 25, ...a);  // (the page's own waits, 25 times as fast)
const kept = {}, said = [], els = {}, get = async (s, k) => clone(kept[k]) || null, savePack = async p => { kept[p.f] = clone(p); };
const put = async (s, v) => { kept[v.f] = clone(v); }, kv = async (k, d) => d, online = () => {}, toast = x => said.push(x);
const $ = id => els[id] = els[id] || {textContent: '', classList: {toggle() {}}, open: false, close() {}};
const document = {body: {classList: {add() {}, remove() {}, contains: () => false}}}, history = {replaceState() {}}, A = {src: '', pause() {}};
const editsFor = async () => [], bandWave = w => w, no = () => {}, notes = no, draw = no, drawPads = no, loopShow = no, gridFlush = no, drawGridRow = no, drawMixes = no;
const soundUp = () => true, undoKey = () => 'u', AUDIO = 'a', aacUrl = f => f, enc = encodeURIComponent, API = '', PACK_WAIT = 1, URL = {createObjectURL: no, revokeObjectURL: no};
const caches = {open: async () => ({match: async () => null})}, cues = name => ({pads: [{ms: 1, name}], mem: []});
let isOn = true, cur = null, view = [{f: 'a', t: 'A'}], url = null, asked = 0, to = -1, idx = -1, acct = 'me', gridT = 0, ms = 0;
const api = async () => { await nap(ms); return {f: 'a', wave: [1], cues: cues('new')}; };
"""

    def opens(self, js):
        html = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()
        def grab(start):
            i = html.index(start)
            return html[i:html.index("\n}\n", i) + 3]
        code = self.STUBS + grab("let opening = 0;") + grab("async function newer(") + grab("async function takePacks(")
        r = subprocess.run([NODE, "-e", code + "(async () => {" + js + "})().catch(e => { console.error(e); process.exit(1); });"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_kept_song_opens_before_a_slow_mac_answers_and_takes_the_newer_cues_after(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 400; const t = Date.now(); await openSong(0);
    const first = [Date.now() - t < 350, cur.pads[0].name, said[0]]; await nap(500);
    console.log(JSON.stringify([...first, cur.pads[0].name, kept.a.cues.pads[0].name]));""")
        self.assertEqual(got, [True, "old", "Loading\u2026", "new", "new"])

    def test_a_late_answer_never_goes_over_cues_changed_on_the_phone_meanwhile(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 400; await openSong(0);
    kept.a.cues = cues('mine'); cur.pads = cues('mine').pads; await nap(500);
    console.log(JSON.stringify([cur.pads[0].name, kept.a.cues.pads[0].name]));""")
        self.assertEqual(got, ["mine", "mine"])

    def test_a_quick_answer_opens_as_before(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 5; await openSong(0);
    console.log(JSON.stringify([cur.pads[0].name, said]));""")
        self.assertEqual(got, ["new", []])



if __name__ == "__main__":
    unittest.main()
