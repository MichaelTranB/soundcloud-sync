"""Every page's JavaScript parses. One stray quote (Dec 14: "won't" in faq.html) blanked the whole FAQ page."""
import glob, json, os, re, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "needs node")
class PagesParse(unittest.TestCase):
    def check(self, name, code):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(code)
        try:
            r = subprocess.run([NODE, "--check", f.name], capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        self.assertEqual(r.returncode, 0, name + ": " + r.stderr.strip()[-400:])

    def test_inline_scripts(self):
        for page in glob.glob(os.path.join(HERE, "*.html")):
            html = open(page, encoding="utf-8").read()
            for n, code in enumerate(re.findall(r"<script>([\s\S]*?)</script>", html)):
                self.check("%s script %d" % (os.path.basename(page), n + 1), code)

    def test_script_files(self):
        for js in glob.glob(os.path.join(HERE, "*.js")):
            self.check(os.path.basename(js), open(js, encoding="utf-8").read())



class Chips(unittest.TestCase):
    """A button or tab named in the tour, the Library Manager's "How it works" or the FAQ is drawn like it (a chip), and
    every chip is a label the pages really show, so a renamed button can't leave the help pointing at nothing."""
    def labels(self):
        text = ""
        for f in ("index.html", "dj.html", "cueeditor.js", "songmenu.js", "cueplaylist.js"):
            path = os.path.join(HERE, f)
            if os.path.exists(path):
                page = open(path, encoding="utf-8").read()
                # Only real controls count: the help dialog and the "?" help blocks are prose (and hold chips
                # themselves), so a chip there must not vouch for a button that no longer exists.
                page = re.sub(r'<dialog id="faq".*?</dialog>', "", page, flags=re.S)
                page = re.sub(r'<div class="help".*?</div>', "", page, flags=re.S)
                text += page
        # A label put together in code: "✨ Have " + the helper's name + " download them" (index.html).
        text += "'✨ Have Claude download them'"
        return text.replace("&amp;", "&").replace("&#8943;", "⋯").replace("&#9654;", "▶").replace("&times;", "×")

    def shown(self, names, where):
        text = self.labels()
        for n in names:
            self.assertTrue(re.search(r"[>'\"]" + re.escape(n) + r"[<'\"]", text), "%s names a button no page shows: %r" % (where, n))

    def test_tour_chips(self):
        js = open(os.path.join(HERE, "tour.js"), encoding="utf-8").read()
        steps = js[js.index("const STEPS"):js.index("// ---- helpers")]
        words = " ".join(re.findall(r"(?:text|note): '((?:[^'\\]|\\.)*)'", steps))
        chips = re.findall(r"\{([!^#@]?)([^{}]+)\}", words)
        self.assertGreater(len(chips), 25)
        self.assertNotIn("<b>", steps)
        self.shown(sorted({n for k, n in chips if k != "@"}), "tour.js")  # @: a key on the keyboard
        self.assertEqual({n for k, n in chips if k == "@"}, {"Space"})
        for t in re.findall(r"(?:text|note): '((?:[^'\\]|\\.)*)'", steps):
            lines = t.split("\\n")
            self.assertLessEqual(len(lines), 5, "a step reads as a block: " + t[:60])
            self.assertLessEqual(len(lines[0]), 90, "a step's lead is one short line: " + lines[0])

    def test_help_dialog_chips(self):
        html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        d = html[html.index('<dialog id="faq"'):]
        d = d[:d.index("</dialog>")]
        names = [n.replace("&#8943;", "⋯").replace("&#9654;", "▶").replace("&amp;", "&") for n in re.findall(r'<b class="ui[^"]*">([^<]+)</b>', d)]
        self.assertGreater(len(names), 15)
        self.shown(sorted(set(names)), "dj.html How it works")
        self.assertFalse(re.search(r"<b>(Undo|Options|Cue Editor|Add before|Add after|One folder|Go ahead)</b>", d))

    def test_faq_chips(self):
        html = open(os.path.join(HERE, "faq.html"), encoding="utf-8").read()
        ui = html[html.index("const UI = {"):html.index("const UI_KIND")]
        names = [n for part in re.findall(r"\[([^\]]*)\]", ui) for n in re.findall(r"'([^']+)'", part)]
        self.assertGreater(len(names), 30)
        self.shown(sorted(set(names)), "faq.html")


def bar_beat(times, grid):
    """The Cue Editor's own bar.beat readout (cueeditor.js barBeat) for each time, run in node."""
    return cue_js("%s.map(s => barBeat(s, %s))" % (json.dumps(times), json.dumps(grid)))


def cue_js(expr):
    """An expression run on cueeditor.js's time helpers in node (S: the page's options)."""
    js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
    part = js[js.index("  const per = g =>"):js.index("  const now =")]
    code = "let S = null;\n" + part + "\nconsole.log(JSON.stringify(%s));" % expr
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "needs node")
class Bars(unittest.TestCase):
    def test_bar_1_is_the_first_downbeat(self):
        g = {"bpm": 128, "t0": 0.2, "b0": 1}  # a bar: 1.875 s
        self.assertEqual(bar_beat([0.2, 0.2 + 16 * 1.875, 0.2 + 32 * 1.875 + 0.47 * 3], g), ["1.1", "17.1", "33.4"])

    def test_grid_starting_late_still_counts_from_the_songs_start(self):
        g = {"bpm": 128, "t0": 0.2 + 4 * 1.875 + 0.46875, "b0": 2}  # rekordbox's first marker on bar 5, beat 2
        self.assertEqual(bar_beat([0.2, 0.2 + 16 * 1.875], g), ["1.1", "17.1"])

    def test_the_editor_and_smart_cues_count_bars_alike(self):
        import smartedit
        g = {"bpm": 128, "t0": 0.2 + 4 * 1.875 + 0.46875, "b0": 2}
        song = {"points": [{"s": 0.2 + 8 * 1.875}, {"s": 0.2 + 40 * 1.875}], "bar": 1.875}
        times = [0.2, 0.2 + 16 * 1.875, 0.2 + 40 * 1.875, 0.2 + 33 * 1.875 + 0.46875 * 2]
        self.assertEqual(bar_beat(times, g), [smartedit.bar(song, t) for t in times])

    def test_a_moved_cue_takes_its_new_bar_and_yours_stay(self):
        g = {"bpm": 128, "t0": 0.2, "b0": 1}
        got = cue_js("[renumber({name: 'Drop (17.1)', s: 0.2 + 24 * 1.875}, %s).name,"
                     " renumber({name: '(1.1)', s: 0.2 + 4 * 1.875}, %s).name,"
                     " renumber({name: 'Big drop', s: 9}, %s).name,"
                     " renumber({name: 'Vox/Dub (VIP) Drop (17.1)', s: 0.2 + 24 * 1.875}, %s).name,"
                     " renumber({name: 'Drop (17.1) edit', s: 9}, %s).name,"
                     " renumber({name: 'A/B 17.1', s: 9}, %s).name,"
                     " withBar('', 0.2 + 16 * 1.875, %s), barsOn()]" % ((json.dumps(g),) * 7))
        self.assertEqual(got, ["Drop (25.1)", "(5.1)", "Big drop", "Vox/Dub (VIP) Drop (25.1)", "Drop (17.1) edit",
                               "A/B 17.1", "(17.1)", True])


class Replace(unittest.TestCase):
    """Replace all cues only from its own dialog: Cancel first and focused, Enter never replaces."""
    js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()

    def test_replace_runs_only_from_the_dialogs_button(self):
        import re
        self.assertEqual(len(re.findall(r"(?<!function )\breplace\(D\)", self.js)), 1)
        self.assertIn("yes: 'Replace', working: 'Working out its parts…', go: () => replace(D) });", self.js)

    def test_cancel_is_the_default_and_enter_does_not_replace(self):
        html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        ask = html[html.index("function askFirst("):]
        ask = ask[:ask.index("\n}\n")]
        self.assertIn("no = el('button', { className: 'ghost', textContent: 'Cancel' })", ask)
        self.assertIn("dlg.showModal(); no.focus();", ask)  # (Cancel is the default)
        self.assertIn("if (e.key === 'Enter' && document.activeElement !== no && document.activeElement !== ok) e.preventDefault();", ask)


class AskFirst(unittest.TestCase):
    """Michael, Dec 14: "maybe a confirmation too if it does any writing or overwriting": what overwrites or takes off
    something he has asks first; adding into empty space doesn't (a ✓ and Undo). Nothing starts from a pick alone."""
    js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
    html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()

    def test_overwrites_and_removes_ask_first(self):
        for s in ("title: 'Delete cue ' + cueName(D, i) + '?'", "title: 'Move ' + cueName(D, i) + ' to ' + LET[j] + '?'"):
            self.assertIn(s, self.js)
        for s in ("title: 'Delete the smart cue \"' + p.name + '\"?'", "title: 'Convert ' + num(toAiff.length)",
                  "title: 'Fix ' + num(toName.length)", "title: 'Put the last cue changes back?'",
                  "title: 'Delete the genre \"' + g + '\"?'", "title: 'Stop recognising songs by their sound?'"):
            self.assertIn(s, self.html)
        self.assertNotIn("confirm(", self.html)  # (one small confirm style, not the browser's)

    def test_no_pick_starts_anything(self):
        self.assertIn("m.onchange = mode; mode();", self.js)  # (picking a letter only turns Move here into Move)
        mode = self.js[self.js.index("    const mode = () =>"):self.js.index("    m.onchange = mode;")]
        self.assertNotIn("moveTo(", mode)
        self.assertNotIn("moveTo(D, D.sel, +m.value)", self.js)

    def test_every_action_shows_it_is_going_then_done_or_why_not(self):
        post = self.html[self.html.index("async function post("):]
        post = post[:post.index("\n}\n")]
        for s in ("className: 'spin'", "b.disabled = true", "toast(", "The app didn\\'t answer"):
            self.assertIn(s, post)
        self.assertIn('id="toast" role="status"', self.html)
        self.assertIn(".ceSaid.bad", self.html)

    def test_the_tick_never_repeats_an_old_line_and_enter_never_cancels(self):
        post = self.html[self.html.index("async function post("):]
        post = post[:post.index("\n}\n")]
        self.assertIn("Date.now() - saidAt < 1000 && !n0.classList.contains('bad')", post)  # not an old line or an error
        self.assertIn("if (!r.ok || !j) throw", post)  # a reply that isn't JSON is said, never drawn
        self.assertIn("load failed", post)  # Safari's word for no answer
        self.assertIn("if (e.key === 'Enter') { e.preventDefault(); renameGenre(); }", self.html)
        ask = self.html[self.html.index("function askFirst("):]
        ask = ask[:ask.index("\n}\n")]
        self.assertIn("Date.now() - shown > 200", ask)  # the key that opened it can't press Cancel
        self.assertIn("catch (e) { close(false);", ask)  # a failed go() says why, never "yes"
        self.assertIn("if (!busy) close(false)", ask)  # Esc while it works leaves it working


@unittest.skipUnless(NODE, "needs node")
class CueNames(unittest.TestCase):
    def test_each_choice_is_one_click_and_posts_only_itself(self):
        """Name unlabeled cues: New ones, All, Off. Each pick starts a deck run, so Off never goes by All, and the one
        that is on already posts nothing."""
        html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        item = html[html.index("const namesOf ="):]
        code = """
let sent = []; const setOpt = (body, done) => { sent.push(body); }, barEg = (o, n) => n + ' (17.1)';
%s
const out = [{}, { cueNames: true, cueNamesAll: false }, { cueNames: true, cueNamesAll: true }, { cueNames: false, cueNamesAll: true }].map(o => {
  const it = namesItem(o), list = it.sub();
  return [it.label, 'run' in it, list.map(x => x.label), list.map(x => { sent = []; x.run(); return sent; })]; });
console.log(JSON.stringify(out));
""" % item[:item.index("})) });\n") + 7]
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        new, all, off = [{"cueNames": True, "cueNamesAll": False}], [{"cueNames": True, "cueNamesAll": True}], [{"cueNames": False}]
        first = ["Name unlabeled cues: New ones ▸", False, ["✓ New ones", "All", "Off"], [[], all, off]]
        self.assertEqual(json.loads(r.stdout), [
            first, first,
            ["Name unlabeled cues: All ▸", False, ["New ones", "✓ All", "Off"], [new, [], off]],
            ["Name unlabeled cues: Off ▸", False, ["New ones", "All", "✓ Off"], [new, all, []]]])
        more = html[html.index("const more = songMenu('smart-cues'"):]
        self.assertIn("namesItem(o),", more[:more.index("more.title")])


@unittest.skipUnless(NODE, "needs node")
class QuickBars(unittest.TestCase):
    """The Cue Editor's −16 −8 +8 +16: a new cue on a bar's first beat, the playhead on the same beat, pads in time order."""
    G = {"bpm": 120, "t0": 0.25, "b0": 1}  # a bar: 2 s, bar 1 at 0.25

    def bar(self, n, beat=1):
        return 0.25 + (n - 1) * 2 + (beat - 1) * 0.5

    def test_a_cue_16_bars_before_37_1_is_on_21_1(self):
        out = cue_js("[downbeat(%r, -16, G), downbeat(%r, 8, G), downbeat(%r, -8, G)].map(s => barBeat(s, G))"
                     .replace("G", json.dumps(self.G)) % (self.bar(37), self.bar(37), self.bar(76, 3)))
        self.assertEqual(out, ["21.1", "45.1", "68.1"])

    def test_the_playhead_jumps_8_bars_on_the_same_beat(self):
        out = cue_js("[barsAway(%r, 8, G), barsAway(%r, -16, G), barsAway(%r, 8, G)].map(s => barBeat(s, G))"
                     .replace("G", json.dumps(self.G)) % (self.bar(37), self.bar(37), self.bar(76, 3) + 0.07))
        self.assertEqual(out, ["45.1", "21.1", "84.3"])

    def test_bar_1_a_hair_before_the_start_is_still_beat_1(self):
        g = json.dumps({"bpm": 120, "t0": 0.49, "b0": 2})  # bar 1 starts at -0.01 s, the grid's first marker on beat 2
        out = cue_js("[barsAway(15.99, -8, G), barBeat(barsAway(15.99, -8, G), G), barBeat(barsAway(16.49, -8, G), G), "
                     "barBeat(barsAway(0, 8, G), G), downbeat(15.99, -8, G)]".replace("G", g))
        self.assertEqual(out[:4], [0, "1.1", "1.2", "9.1"])
        self.assertAlmostEqual(out[4], -0.01)  # quick() takes this as the start

    def test_a_cue_a_hair_before_bar_1_counts_as_bar_1(self):
        """A cue at 0:00 with bar 1 at 0.015 s: "+8 bars" landed on 8.1, and the page called it 0.4"""
        for bpm in (70, 100, 128, 174):
            for t0 in (0.001, 0.015, 0.02):
                g = json.dumps({"bpm": bpm, "t0": t0, "b0": 1})
                self.assertEqual(cue_js("[barBeat(0, G), barBeat(downbeat(0, 8, G), G), barBeat(downbeat(0, 16, G), G)]".replace("G", g)),
                                 ["1.1", "9.1", "17.1"], (bpm, t0))
                with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:  # the phone counts the same
                    phone = f.read()
                js = "\n".join(re.search(rx, phone, re.M | re.S).group(0) for rx in
                               (r"^const per = [^\n]*", r"^const firstDown = .*?return f; };", r"^const barOf = [^\n]*"))
                self.assertEqual(json.loads(subprocess.run([NODE, "-e", "%s\nconsole.log(JSON.stringify([barOf(0, %s), barOf(-0.5, %s)]))" % (js, g, g)],
                                                           capture_output=True, text=True, check=True).stdout), [1, 0], (bpm, t0))

    def test_a_new_cue_slots_in_by_time_and_the_rest_move_down(self):
        pads = [{"s": 1}, {"s": 9}, {"s": 41}, {"s": 73}, None, None, None, None]
        out = cue_js("[slot(P, 20), slide(P, slot(P, 20), {s: 20}).map(c => c && c.s), slot(P, 99), slide(P, 8, {s: 1})]"
                     .replace("P", json.dumps(pads)))
        self.assertEqual(out, [2, [1, 9, 20, 41, 73, None, None, None], 4, None])

    def test_all_eight_full_takes_nothing_off(self):
        pads = [{"s": n} for n in range(8)]
        self.assertEqual(cue_js("slide(%s, 3, {s: 2.5})" % json.dumps(pads)), None)


@unittest.skipUnless(NODE, "needs node")
class Saves(unittest.TestCase):
    def test_quick_edits_save_one_at_a_time_newest_last(self):
        """Three edits fast, the first save slow: the server gets them in order, the last with the newest pads (Codex)."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  const per = g =>"):js.index("  const now =")] + js[js.index("  const snapshot = D =>"):js.index("  // ---- the waveforms")]  # (with the part names change() numbers)
        code = """
const sent = []; let slow = true; const quant = false; const $ = () => null; function drawPads() {} function drawTools() {} function say() {}
global.fetch = (u, o) => new Promise(res => { const b = JSON.parse(o.body); sent.push(b.pads[0].n);
  const wait = slow ? 50 : 1; slow = false;
  setTimeout(() => res({ ok: true, json: async () => ({}) }), wait); });
%s
const D = { song: { file: 'a.mp3' }, ready: true, pads: [null], mem: [], undo: [], saving: 0, saved: [null], savedMem: [] };
change(D, () => { D.pads = [{ n: 'A1' }]; }); change(D, () => { D.pads = [{ n: 'A2' }]; }); change(D, () => { D.pads = [{ n: 'A3' }]; });
setTimeout(() => console.log(JSON.stringify([sent, D.saved])), 300);
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [["A1", "A3"], [{"n": "A3"}]])


    def test_a_save_waiting_its_turn_keeps_its_song_when_you_load_another(self):
        """Song A edited twice while its first save is out, then song B loaded: A's newest edit still goes, for A (Codex)."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  const per = g =>"):js.index("  const now =")] + js[js.index("  const snapshot = D =>"):js.index("  // ---- the waveforms")]  # (with the part names change() numbers)
        code = """
const sent = []; let slow = true; const quant = false; const $ = () => null; function drawPads() {} function drawTools() {} function say() {}
global.fetch = (u, o) => new Promise(res => { const b = JSON.parse(o.body); sent.push([b.file, b.base[0] && b.base[0].n, b.pads[0] && b.pads[0].n]);
  const wait = slow ? 50 : 1; slow = false;
  setTimeout(() => res({ ok: true, json: async () => ({}) }), wait); });
%s
const A = { file: 'a.mp3' }, B = { file: 'b.mp3' };
const D = { song: A, ready: true, pads: [null], mem: [], undo: [], saving: 0, saved: [null], savedMem: [] };
change(D, () => { D.pads = [{ n: 'A1' }]; }); change(D, () => { D.pads = [{ n: 'A2' }]; });
Object.assign(D, { song: B, pads: [null], saved: [null], savedMem: [] });  // load(): song B
setTimeout(() => console.log(JSON.stringify(sent)), 300);
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [["a.mp3", None, "A1"], ["a.mp3", "A1", "A2"]])

    def test_a_change_turned_away_is_kept_and_put_back_before_another_song_loads(self):
        """Another screen changed the same pad: your save is turned away (409). What you did is kept with it, so even
        after the deck's pads are read again it goes back on; loading another song asks first, and Keep mine puts it
        on the newer copy (theirs stays) before the song goes. Closing the page asks too."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  const per = g =>"):js.index("  const now =")] + js[js.index("  const snapshot = D =>"):js.index("  // ---- the waveforms")]
        code = """
const posts = []; let refuse = true; const quant = false, decks = [], isUsb = () => false, tick = () => false;
const $ = () => null; function drawPads() {} function drawTools() {} function say() {}
global.fetch = (u, o) => { posts.push(JSON.parse(o.body).pads.map(c => c && c.n)); const no = refuse; refuse = false;
  return Promise.resolve(no ? { ok: false, status: 409, json: async () => ({ stale: true, v: 1 }) } : { ok: true, status: 200, json: async () => ({ v: 2 }) }); };
const theirs = () => [{ n: 'Theirs', s: 1 }, null];
async function refresh(D) { Object.assign(D, { pads: theirs(), base: theirs(), saved: theirs(), mem: [], baseMem: [], savedMem: [], ready: true }); return true; }
let asked = null; const ask = async o => { asked = o.yes; await o.go(); return true; };
%s
(async () => {
  const A = { file: 'a.mp3', title: 'Song A' }, B = { file: 'b.mp3' };
  const D = { song: A, ready: true, pads: [null, null], mem: [], undo: [], saving: 0, saved: [null, null], savedMem: [] };
  change(D, () => { D.pads = [null, { n: 'Mine', s: 2 }]; });
  await new Promise(r => setTimeout(r, 20));
  const kept = D.stale && D.stale.sent.pads[1].n;
  D.pads = [null, null];  // (the deck's pads read again)
  const go = await leave(D, B);
  await new Promise(r => setTimeout(r, 20));
  console.log(JSON.stringify([kept, go, asked, posts, D.stale, await leave(D, B)]));
})();
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), ["Mine", True, "Keep mine", [[None, "Mine"], ["Theirs", "Mine"]], None, True])
        load = js[js.index("  async function load(D, s"):js.index("  async function refresh(D")]
        self.assertIn("if (!sure && !await leave(D, s)) return;", load)
        self.assertIn("addEventListener('beforeunload', e => { if (decks.some(D => D.stale || D.gridStale", js)


class DragUndo(unittest.TestCase):
    def test_undo_after_a_drag_brings_the_cue_back_with_its_own_time(self):
        """A dragged cue let go, then Undo: it goes back with its rekordbox ms, so the save never snaps it (review)."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  const per = g =>"):js.index("  const now =")] + js[js.index("  const snapshot = D =>"):js.index("  // One save at a time per deck")]  # (with the part names change() numbers)
        code = """
const sent = []; function drawPads() {} function drawTools() {}
function save(D) { sent.push(D.pads.map(c => c && { ...c })); }
%s
const D = { ready: true, pads: [{ s: 10.003, ms: 10051, name: 'Mine' }], mem: [], undo: [], sel: 0 };
D.pads[0].s = 12.0; delete D.pads[0].ms;  // the drag, as pointermove does it
dropped(D, 0, 10.003, 10051); undo(D);
console.log(JSON.stringify(sent));
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        moved, back = json.loads(r.stdout)
        self.assertEqual(moved[0], {"s": 12.0, "name": "Mine"})  # moved: no ms, so the save puts it on the beat
        self.assertEqual(back[0], {"s": 10.003, "ms": 10051, "name": "Mine"})  # Undo: exactly where it was

class Fill(unittest.TestCase):
    def test_after_fill_the_loaded_song_shows_its_smart_cues_once_the_update_is_done(self):
        """Fill empty pads, song left loaded: when the update that did it finishes, the deck shows them (Codex)."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  async function refresh(D"):js.index("  const WHEEL")] + \
            js[js.index("  async function fill(D)"):js.index("  function askReplace(D)")] + \
            js[js.index("  function seen(D"):js.index("  function stale(D)")]  # (the versions refresh notes)
        code = """
let S = { running: false, lastRun: 'run 1' }; const said = []; let pads = [{ n: 'A' }, null];
function drawHead() {} function drawPads() {} function drawTools() {} function busy() {} function say(D, t) { said.push(t); }
global.fetch = async (u, o) => ({ ok: true, json: async () => (u.startsWith('/api/dj/padcues') ? { pads, mem: [], grid: null, shift: 0 } : {}) });
%s
(async () => {
  const A = { file: 'a.mp3' };
  const D = { song: A, pads: [{ n: 'A' }, null], naming: -1, undo: [1] };
  await fill(D);
  pads = [{ n: 'A' }, { n: 'Drop (17.1)' }];
  S = { running: true, lastRun: 'run 1' }; await filled(D);
  const before = D.pads[1];
  S = { running: false, lastRun: 'run 2' }; await filled(D);
  console.log(JSON.stringify([before, D.pads, D.undo.length, !!D.fill, said[said.length - 1]]));
})();
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [None, [{"n": "A"}, {"n": "Drop (17.1)"}], 0, False, "✓ Smart cues are in its empty pads. Undo (↶) takes them off."])
        self.assertIn("decks.forEach(filled)", js)


    def test_an_edit_while_the_fill_refresh_is_on_its_way_wins(self):
        """The answer to the post-Fill re-read predates an edit made meanwhile: it is dropped and asked for again (Codex)."""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  async function refresh(D"):js.index("  const WHEEL")] + \
            js[js.index("  async function fill(D)"):js.index("  function askReplace(D)")] + \
            js[js.index("  function seen(D"):js.index("  function stale(D)")]  # (the versions refresh notes)
        code = """
let S = { running: false, lastRun: 'run 1' }; let pads = [{ n: 'A' }, { n: 'Drop (17.1)' }]; let hold = null;
function drawHead() {} function drawPads() {} function drawTools() {} function busy() {} function say() {}
global.fetch = async (u, o) => {
  if (u.startsWith('/api/dj/padcues')) { const got = pads.slice(); if (hold) await new Promise(r => { hold = r; });
    return { ok: true, json: async () => ({ pads: got, mem: [], grid: null, shift: 0 }) }; }
  return { ok: true, json: async () => ({}) }; };
%s
(async () => {
  const A = { file: 'a.mp3' };
  const D = { song: A, pads: [{ n: 'A' }, null], naming: -1, undo: [] };
  await fill(D);
  S = { running: false, lastRun: 'run 2' };
  hold = true; const going = filled(D);
  await new Promise(r => setTimeout(r, 10));
  D.pads = [{ n: 'Mine' }, null]; D.rev = (D.rev || 0) + 1; pads = [{ n: 'Mine' }, { n: 'Drop (17.1)' }];  // an edit, saved
  hold(); await going;
  const kept = D.pads[0].n, again = !!D.fill;
  hold = null; await filled(D);
  console.log(JSON.stringify([kept, again, D.pads, !!D.fill]));
})();
""" % part
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), ["Mine", True, [{"n": "Mine"}, {"n": "Drop (17.1)"}], False])
        self.assertIn("D.rev = (D.rev || 0) + 1", js[js.index("  function change(D, f)"):js.index("  function undo(D)")])


@unittest.skipUnless(NODE, "needs node")
class Busy(unittest.TestCase):
    """A spinner wherever something is still going: a Learn (how far it has got), a Fill waiting for its update,
    a save (Michael, Dec 14: "spinners or something so i know its running? progress bar too")."""
    js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()

    def run_js(self, setup, expr):
        part = self.js[self.js.index("  function say(D, text, bad, spin)"):self.js.index("  // ---- saving")]
        code = """
const els = {}; const $ = id => els[id] || (els[id] = { kids: [], dataset: {}, classList: { toggle() {} },
  set textContent(t) { this.kids = t ? [t] : []; }, prepend(k) { this.kids.unshift(k); } });
const mk = (tag, o) => ({ tag, ...(o || {}) }); let S = null; const decks = [{}, {}]; function drawLearn() {} function smartRow() {}
%s
%s
console.log(JSON.stringify(%s)); process.exit(0);""" % (part, setup, expr)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        return json.loads(r.stdout)

    def test_learning_shows_how_far_with_a_spinner(self):
        got = self.run_js("S = { learn: { busy: true, progress: { step: 'Reading your songs', done: 2, total: 5 } } }; busy();",
                          "$('ceBusy').kids")
        self.assertEqual(got, [{"tag": "span", "className": "spin"},
                               "Learning from your cues: 2 of 5 · In the background: use The Crate or close this page, just keep the Mac on."])
        got = self.run_js("S = { learn: { busy: true, progress: null } }; busy();", "$('ceBusy').kids")
        self.assertEqual(got[1], "Learning from your cues… · In the background: use The Crate or close this page, just keep the Mac on.")

    def test_a_fill_waiting_shows_until_it_is_in_and_then_nothing(self):
        got = self.run_js("const s = { file: 'a.mp3' }; decks[1].song = s; decks[1].fill = { s }; busy(); const was = $('ceBusy').kids.slice();"
                          " decks[1].fill = null; busy();", "[was, $('ceBusy').kids]")
        self.assertEqual(got, [[{"tag": "span", "className": "spin"}, "Filling empty pads…"], []])

    def test_learn_says_what_changed_once_it_is_done(self):
        got = self.run_js("S = { learn: { busy: true, songs: ['a.mp3'] } }; decks[0].taught = 1; busy();"
                          " S = { learn: { busy: false, songs: ['a.mp3'], line: 'Learnt from 1 songs: 2 → 5 of your 6 cues right.' } }; busy();",
                          "[$('ceSaid').kids, decks[0].taught, $('ceBusy').kids]")
        # (and beside Learn, a ✓ with the same line for a little while: Dec 14)
        self.assertEqual(got, [["Learnt from 1 songs: 2 → 5 of your 6 cues right."], 0, ["✓ Learnt from 1 songs: 2 → 5 of your 6 cues right."]])

    def test_a_pressed_learn_spins_at_once_and_gives_up_after_20_s(self):
        got = self.run_js("S = { learn: { busy: false, songs: ['a.mp3'], line: 'L' } }; decks[0].taught = 1; decks[0].taughtAt = Date.now(); busy();"
                          " const was = decks[0].taught; decks[0].taughtAt -= 21000; busy();", "[was, decks[0].taught, $('ceSaid').kids]")
        self.assertEqual(got, [1, 0, ["L"]])

    def test_learn_is_a_button_on_each_deck(self):
        """Michael, Dec 14: "if there learn right there it should be like a button": one press marks the song and
        learns (op teach, app.learn_go); no trip to Options, no Learn hidden in the Smart cues list."""
        self.assertIn("r.append(learnBtn(D));", self.js)  # (Michael, Dec 14: Learn sits with the song, apart from Smart cues)
        self.assertNotIn("Cued your way?", self.js)  # (Michael, Dec 15: no explainer line beside it)
        self.assertIn("D.title, D.meta, D.learnRow, D.note", self.js)
        self.assertIn("op: 'teach'", self.js)
        self.assertIn("on && l.learnt && (l.from || []).includes(D.song.file)", self.js)  # (learnt from THIS song)
        self.assertIn("done && !wait ? 'Learnt ✓' : 'Learn from my cues'", self.js)
        self.assertIn("k = [!!l.busy, !!l.learnt, l.songs || [], l.from || [], decks.map(D => [D.taught || 0, filling(D)])]", self.js)  # (Reset redraws it too)
        self.assertIn("const wait = D.taught === 1 || (on && l.busy);", self.js)  # (spinner the moment it's pressed, not 3 s later)
        self.assertNotIn("'unmark'", self.js)  # (taking a song off: the × in Options)
        self.assertIn("if (wait) b.prepend(mk('span', { className: 'spin' }));", self.js)  # (spinner on the button, label kept)
        self.assertNotIn("Learn from this song", self.js)
        self.assertNotIn("Learn in Options", self.js)
        self.assertNotIn("function smartSel", self.js)  # (Michael, Dec 14: a select that acted on pick read like a filter)
        self.assertNotIn("ceBtn ceLearn", self.js)  # (Learn is not the red button beside it, which read as its Go)
        self.assertNotIn("smartMenu", self.js)  # (Michael, Dec 14: Smart cues are their own buttons, nothing from a pick)
        self.assertIn("mk('b', { textContent: 'Smart cues' }), f,", self.js)
        self.assertIn("b('Replace all cues…', () => askReplace(D)", self.js)

    def test_saving_spins_and_saved_doesnt(self):
        got = self.run_js("say(null, 'Saving…', false, true); const a = $('ceSaid').kids.slice(); say(null, 'Saved.');",
                          "[a, $('ceSaid').kids]")
        self.assertEqual(got, [[{"tag": "span", "className": "spin"}, "Saving…"], ["Saved."]])
        self.assertIn("say(D, 'Saving…', false, true)", self.js)
        self.assertIn("busy(); return r;", self.js)  # (each background update)


class LearnOptions(unittest.TestCase):
    """Options › Smart cues while it learns: a spinner, "Reading your songs: 2 of 5" and a thin bar; after, the line."""
    html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()

    def test_spinner_and_bar_while_learning(self):
        body = self.html[self.html.index("const learnB = "):self.html.index("if (l.songs.length) box.append")]
        self.assertIn("el('span', { className: 'spin' })", body)
        self.assertIn("p.step + ': ' + num(p.done) + ' of ' + num(p.total)", body)
        self.assertIn("el('progress', { max: p.total, value: p.done })", body)
        self.assertIn("l.busy ? '' : l.line", body)  # (after: what changed)
        self.assertIn(".other progress, .opt progress", self.html)

    def test_how_to_apply_says_what_really_happens(self):
        """After Learn, dj_run(0); cues.py (smartcues.find) works out again only songs not cued yet, and only when it
        runs: with the USB in (or new songs to do). Cued songs never change; Replace all cues uses it on one."""
        self.assertIn("Next update with your USB in: smart cues on songs not cued yet follow it. Cued songs stay; "
                      "Replace all cues redoes one.", self.html)


class Customize(unittest.TestCase):
    def test_a_background_update_doesnt_redraw_options_while_you_type(self):
        """Options is redrawn on each background update, except while a box in it has your cursor (Codex)."""
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        body = page[page.index("function draw()"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("if (!typing($('optList'))) drawOpts();", body)
        self.assertNotIn("\n  drawOpts();", body)


class SmartSetup(unittest.TestCase):
    """Smart cues: asked once at the start (unless you already chose), the bar switch and Customize in Options."""
    def setUp(self):
        self.html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()

    def test_setup_card_shows_only_until_answered(self):
        self.assertIn("box.hidden = o.smartAsked !== false;", self.html)
        self.assertIn("smartAsked: true }", self.html)

    def test_customize_offers_rekordboxs_16_colours(self):
        import sys; sys.path.insert(0, HERE)
        import smartedit
        menu = re.search(r"const MENU16 = \[([^\]]*)\]", self.html).group(1)
        self.assertEqual(tuple(re.findall(r"#[0-9a-f]{6}", menu)), smartedit.MENU)
        for k, c in smartedit.COLORS.items():
            self.assertIn("%s: '%s'" % (k if k.isalpha() else "'%s'" % k, c), self.html)


class SmartOptions(unittest.TestCase):
    def setUp(self):
        import sys; sys.path.insert(0, HERE)
        import dj
        self.dj, self.tmp = dj, tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, d):
        json.dump(d, open(os.path.join(self.tmp.name, self.dj.OPTS), "w"))

    def test_bars_on_and_asked_once_by_default(self):
        o = self.dj.options(self.tmp.name)
        self.assertEqual((o["smartBars"], o["smartAsked"], o["smartLook"]), (True, False, {}))

    def test_someone_who_already_chose_is_not_asked(self):
        self.save({"smartCues": "all"})
        o = self.dj.options(self.tmp.name)
        self.assertEqual((o["smartCues"], o["smartAsked"], o["smartBars"]), ("all", True, True))

    def test_helper_is_kept_in_the_options(self):
        """Claude or Codex, picked once (index.html asks when both are installed): kept on the Mac, not only in
        one browser; Options changes it; anything else is refused."""
        self.assertEqual(self.dj.options(self.tmp.name)["helper"], "")
        self.assertIsNone(self.dj.set_options(self.tmp.name, {"helper": "codex"}))
        self.assertEqual(self.dj.options(self.tmp.name)["helper"], "codex")
        self.assertIsNotNone(self.dj.set_options(self.tmp.name, {"helper": "gemini"}))
        self.assertIsNotNone(self.dj.set_options(self.tmp.name, {"helper": True}))
        self.assertEqual(self.dj.options(self.tmp.name)["helper"], "codex")
        self.save({"helper": "someone"})
        self.assertEqual(self.dj.options(self.tmp.name)["helper"], "")

    def test_helper_choice_on_the_page(self):
        """The only one installed is used without asking; with both, it asks once and the label names the pick."""
        page = open(os.path.join(HERE, "index.html"), encoding="utf-8").read()
        self.assertIn("const chosen = s => (s.agents || []).length === 1 ? s.agents[0] : AGENT[s.agent] ? s.agent", page)
        self.assertIn("'Which should do it?'", page)
        self.assertIn("call('/api/dj/options', { helper: w })", page)
        self.assertNotIn("localStorage.setItem('crateAgent'", page)
        self.assertNotIn("'or Codex'", page)
        load = page.index("  paintSetup(s); last = s; draw(); paintStart(s); paintHelper(); scplLine(s);")
        self.assertIn("adoptOldPick(s);", page[load:page.index("\n}", load)])  # whichever tab is open
        self.assertNotIn("(adoptOldPick(s),", page)  # (not only with the Free links button)
        self.assertIn("line('Helper',", open(os.path.join(HERE, "dj.html"), encoding="utf-8").read())

    def test_look_is_checked_before_it_is_saved(self):
        self.assertIsNotNone(self.dj.set_options(self.tmp.name, {"smartLook": {"Drop": {"color": "#123456"}}}))
        self.assertIsNone(self.dj.set_options(self.tmp.name, {"smartLook": {"Drop": {"name": "Peak"}}}))
        self.assertEqual(self.dj.options(self.tmp.name)["smartLook"], {"Drop": {"name": "Peak"}})
        self.assertIsNone(self.dj.set_options(self.tmp.name, {"smartBars": False}))
        self.assertFalse(self.dj.options(self.tmp.name)["smartBars"])


@unittest.skipUnless(NODE, "needs node")
class LearnRunsOnItsOwn(unittest.TestCase):
    """Michael, Dec 14: while it learns, one short line: keep using The Crate, just don't close it. A Learn runs in
    The Crate's background service (app.py's thread), so closing the page is fine; only a shutdown stops it."""

    def test_the_line_shows_in_both_places_and_a_tick_after(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        line = "In the background: use The Crate or close this page, just keep the Mac on."
        self.assertIn(line, js)
        self.assertIn(line, page)
        self.assertIn("if (tick) t = failed ? l.line : '✓ ' + (l.line", js)  # (a failed Learn: red, no ✓)
        self.assertNotIn(".ceBusy { color: var(--dim); font-size: 13px; margin-left: auto; white-space: nowrap", page)


class MoveToBar(unittest.TestCase):
    """Michael, Dec 14: "right click on a cue and change it to an exact bar that i set like 19.1 or 20.4 ensure input
    validation correctly too": bar.beat on the song's own grid, as the labels count it; anything else is said, in red."""
    G = {"bpm": 120, "t0": 0.25, "b0": 1}  # a bar: 2 s, bar 1 at 0.25; 200 s long: it ends in bar 100

    def parse(self, texts, length=200):
        return cue_js("%s.map(t => parseBar(t, %s, %r))" % (json.dumps(texts), json.dumps(self.G), length))

    def test_bar_and_beat_land_exactly_on_that_beat(self):
        out = self.parse(["19.1", "20.4", "19", " 37.1 ", "1.1", "100.4", "019.2"])
        self.assertEqual([o["at"] for o in out], ["19.1", "20.4", "19.1", "37.1", "1.1", "100.4", "19.2"])
        self.assertEqual([o["s"] for o in out], [36.25, 39.75, 36.25, 72.25, 0.25, 199.75, 36.75])
        # and the label reads it back the same: the same numbering
        self.assertEqual(cue_js("%s.map(s => barBeat(s, %s))" % (json.dumps([o["s"] for o in out]), json.dumps(self.G))),
                         ["19.1", "20.4", "19.1", "37.1", "1.1", "100.4", "19.2"])

    def test_anything_else_is_said_and_never_moves(self):
        bad = {"": "Type a bar", "   ": "Type a bar", "0": "Bars start at 1", "0.1": "Bars start at 1", "-3": "Bars start at 1",
               "−3.1": "Bars start at 1", "19.0": "The beat is 1 to 4", "19.5": "The beat is 1 to 4", "19.10": "The beat is 1 to 4",
               "abc": "A bar and a beat", "19a": "A bar and a beat", "19.1.2": "A bar and a beat", "19,1,2": "A bar and a beat",
               "19.": "A bar and a beat", ".4": "A bar and a beat", "1e3": "A bar and a beat", "+19": "A bar and a beat",
               "１９": "A bar and a beat", "101.1": "The song ends at 100.4", "99999": "The song ends at 100.4"}
        out = self.parse(list(bad))
        for (text, why), o in zip(bad.items(), out):
            self.assertNotIn("s", o, text)
            self.assertTrue(o["why"].startswith(why), (text, o))

    def test_no_grid_no_move(self):
        self.assertEqual(cue_js("parseBar('19.1', null, 200)"), {"why": "This song has no beat grid yet."})
        # its length not here yet: nothing past the end can slip through
        self.assertEqual(cue_js("parseBar('99999', {bpm: 120, t0: 0.25, b0: 1}, 0)"), {"why": "Still loading this song: try again in a moment."})

    def test_bar_1_a_hair_before_the_start_is_the_start(self):
        self.assertEqual(cue_js("parseBar('1.1', {bpm: 120, t0: -0.01, b0: 1}, 200)"), {"s": 0, "at": "1.1"})
        # a grid whose first marker is beat 2: bar 1 is the downbeat before it, as the labels count
        self.assertEqual(cue_js("parseBar('2.1', {bpm: 120, t0: 1.99, b0: 2}, 200)"), {"s": 3.49, "at": "2.1"})

    def test_a_move_keeps_the_name_and_its_bar_follows(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        self.assertIn("const n = renumber({ ...c, s: r.s }, D.grid); delete n.ms; delete n.smart;", js)
        out = cue_js("[renumber({ s: 39.75, name: 'Drop 1 (37.1)' }, %s).name, renumber({ s: 39.75, name: 'My drop' }, %s).name]"
                     % (json.dumps(self.G), json.dumps(self.G)))
        self.assertEqual(out, ["Drop 1 (20.4)", "My drop"])

    def test_the_menu_asks_before_landing_on_a_cue_and_before_delete(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        self.assertIn("' is already there. Both stay, on the same beat.'", js)
        self.assertIn("item('Delete', () => { closeMenu(); D.sel = i; del(D); }, 'risky')", js)
        self.assertIn("why.hidden = !r.why; if (r.why) { place(); inp.focus(); return; }", js)  # nothing moves till it's right
        self.assertIn("did(D, '✓ Moved ' + LET[i] + ' to ' + r.at + '.')", js)
        self.assertIn("el.addEventListener('contextmenu'", js)
        self.assertIn("e.pointerType !== 'touch'", js)  # a finger held on a cue opens it too


@unittest.skipUnless(NODE, "needs node")
class DoublesOnTheUsb(unittest.TestCase):
    """The Merge confirm says which file goes to the USB's Trash (its folder and name), not only the song."""
    def run_js(self, body):
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        lines = [l for n in ("const num =", "const size =", "const many =") for l in page.splitlines() if l.startswith(n)]
        code = """
let S = {}, view = '', asked = null, told = []; const DUPES = 'd', say = t => { told.push(t); }, draw = () => {}, post = async () => false;
const dupOpen = new Set(), dupKey = g => g.where, link = () => '', $ = () => null;
const askFirst = async o => { asked = o; return false; };
const text = e => typeof e === 'string' ? e : (e.textContent || '') + (e.kids || []).map(text).join('');
function el(tag, props = {}, ...kids) { return { tag, ...props, kids, setAttribute() {}, append(...k) { this.kids.push(...k); } }; }
%s
%s
(async () => { %s })();
""" % ("\n".join(lines), page[page.index("const dupN = all"):page.index("async function dupAll(")]
            + page[page.index("function dupJob()"):page.index("function dupRow(")], body)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_the_confirm_shows_the_file_that_goes_beside_each_song(self):
        got = self.run_js("""S = { dupes: [{ where: 'twins', n: 2, bytes: 9e6, left: [], names: ['Ann - One', 'Bo - Two'],
  extras: ['/Contents/Ann/1405 - One.mp3', '/Two.mp3'] }] }; await twinsAsk();
console.log(JSON.stringify(asked.list.kids.map(l => [text(l), l.title])));""")
        self.assertEqual(got, [["✓Ann - One · Ann/1405 - One.mp3", "/Contents/Ann/1405 - One.mp3"], ["✓Bo - Two · /Two.mp3", "/Two.mp3"]])

    def row(self, busy=False, **g):
        """[its words, its buttons, how many songs it counts for, what it opens to]"""
        g = {"where": "twins", "n": 0, "names": [], "extras": [], "left": [], "cut": [], "undo": 0, "bytes": 1} | g
        return self.run_js("""const g = %s; S = { dupes: [g], dupesJob: { running: %s } };
const flat = e => typeof e === 'string' ? [] : [e, ...(e.kids || []).flatMap(flat)], li = dupTwins(g);
const name = flat(li).find(e => e.className === 'n'); dupOpen.add('twins');
console.log(JSON.stringify([name.kids.map(text), flat(li).filter(e => e.tag === 'button').map(text), dupN([g]),
  dupTwins(g).kids.slice(1).map(text)]));""" % (json.dumps(g), json.dumps(busy)))

    def test_a_merge_that_stopped_partway_shows_only_its_undo(self):
        cut = [["Ann - One", "/Contents/One.mp3"]]
        self.assertEqual(self.row(cut=cut, undo=1),
                         [["1 song", "Merge stopped partway"], ["Undo"], 1, ["UndoAnn - One"]])
        self.assertEqual(self.row(cut=cut, undo=1, n=2, names=["Bo - Two", "Cy - Three"], extras=["/2.mp3", "/3.mp3"]),
                         [["2 songs", "Twice on your USB · 1 stopped partway"], ["Merge", "Undo", "×"], 3,
                          ["MergeBo - Two · Cy - Three", "UndoAnn - One"]])
        self.assertEqual(self.row(busy=True, cut=cut, undo=1)[:2], [["1 song", "Twice on your USB"], []])
        self.assertEqual(self.row(undo=1)[:2], [["1 song merged", "The other copies are in the USB's Trash"], ["Undo"]])

    def test_merge_them_with_only_that_left_opens_duplicates(self):
        got = self.run_js("""S = { dupes: [{ where: 'twins', n: 0, left: [], names: [], extras: [], cut: [['Ann - One', '/1.mp3']], undo: 1 }] };
await twinsAsk(); const one = [view, told, asked]; S = { dupes: [] }; view = ''; told = []; await twinsAsk();
console.log(JSON.stringify([one, [view, told, asked]]));""")
        self.assertEqual(got, [["d", [], None], ["", ["Plug in your USB first."], None]])

    def test_undo_says_how_many_its_trash_no_longer_had(self):
        got = self.run_js("""const said = [0, 1, 2].map(gone => { S = { dupesJob: { back: true, n: 3, gone } }; return text(dupJob()); });
console.log(JSON.stringify(said));""")
        self.assertEqual(got, ["Put back 3 songs.", "Put back 3 songs. 1 song is no longer in the USB's Trash.",
                               "Put back 3 songs. 2 songs are no longer in the USB's Trash."])


@unittest.skipUnless(NODE, "needs node")
class MoveHere(unittest.TestCase):
    """Michael, Dec 20: B "Build-up 1 (22.1)", the waveform moved to 17.1: right-click B (or Move here, ⌃M) and it is
    B "Build-up 1 (17.1)", same colour, on the beat as a new cue lands; Undo puts it back."""
    G = {"bpm": 120, "t0": 0.25, "b0": 1}  # a bar: 2 s, bar 1 at 0.25

    def run_js(self, body, answer=True):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  const per = g =>"):js.index("  const tint =")] + \
            js[js.index("  const FULL ="):js.index("  let menu = null;")] + \
            js[js.index("  const snapshot = D =>"):js.index("  // One save at a time per deck")]
        code = """
let S = null, quant = true; const LET = 'ABCDEFGH', HEX = {}, NEW_CODE = 22, asked = [], saved = [], said = [];
const $ = () => null; function drawPads() {} function drawTools() {} function save(D) { saved.push(D.pads.map(c => c && { ...c })); }
function say(D, t) { said.push(t); } const askFirst = o => { asked.push(o.text); return Promise.resolve(%s); };
%s
const pad = (s, name) => ({ s, name, code: 38, color: '#e0641b' });
const D = { song: { file: 'a.mp3' }, ready: true, grid: %s, mem: [], undo: [], sel: 1,
  pads: [pad(0.25, 'Intro (1.1)'), pad(42.25, 'Build-up 1 (22.1)'), pad(60.25, 'My drop'), null, null, null, null, null] };
(async () => { %s })();
""" % ("true" if answer else "false", part, json.dumps(self.G), body)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_it_moves_to_the_playheads_beat_and_the_bar_in_its_name_follows(self):
        out = self.run_js("""D.scrub = 32.4; const label = hereText(D); await moveHere(D);
D.sel = 2; await moveHere(D); console.log(JSON.stringify([label, D.pads.slice(0, 3), said, saved.length]));""")
        label, pads, said, saves = out
        self.assertEqual(label, "Move here (17.1)")
        self.assertEqual(pads[1], {"s": 32.25, "name": "Build-up 1 (17.1)", "code": 38, "color": "#e0641b"})  # B stays B
        self.assertEqual(pads[2], {"s": 32.25, "name": "My drop", "code": 38, "color": "#e0641b"})  # a name of yours stays
        self.assertEqual(pads[0]["name"], "Intro (1.1)")
        self.assertEqual(said[0], "✓ Moved B to 17.1.")
        self.assertEqual(saves, 2)  # the same save as every edit: rekordbox, the USB, Engine and Serato get it

    def test_undo_puts_it_back(self):
        out = self.run_js("""D.scrub = 32.4; await moveHere(D); undo(D); console.log(JSON.stringify([D.pads[1], D.sel, saved.length]));""")
        self.assertEqual(out, [{"s": 42.25, "name": "Build-up 1 (22.1)", "code": 38, "color": "#e0641b"}, 1, 2])

    def test_on_another_cues_beat_it_asks_first_and_no_leaves_it(self):
        out = self.run_js("""D.scrub = 0.3; await moveHere(D); console.log(JSON.stringify([D.pads[1].s, asked, saved.length]));""", answer=False)
        self.assertEqual(out[0], 42.25)
        self.assertEqual(out[1], ['A "Intro (1.1)" is already there. Both stay, on the same beat.'])
        self.assertEqual(out[2], 0)

    def test_off_while_the_playhead_is_on_it_and_with_no_pad_picked(self):
        out = self.run_js("""const b = { dataset: { here: '1' }, textContent: '', disabled: false };
D.scrub = 42.3; paint(D, b, 1); const on = [b.textContent, b.disabled];
D.scrub = 50.1; paint(D, b, 1); const off = [b.textContent, b.disabled];
paint(D, b, 5); const none = [b.textContent, b.disabled];
D.sel = -1; await moveHere(D);
console.log(JSON.stringify([on, off, none, said, saved.length]));""")
        self.assertEqual(out[:3], [["Move here (22.1)", True], ["Move here (26.1)", False], ["Move here", True]])
        self.assertEqual(out[3:], [["Pick a pad first."], 0])

    def test_names_with_other_numbers_and_bars_past_100_and_before_bar_1(self):
        out = self.run_js("""D.pads[1].name = 'Drop 2 (22.1)'; D.pads[2].name = 'Build 3 (130.4)'; D.pads[0].name = 'Intro (5.1)';
D.scrub = 250.3; await moveHere(D); D.sel = 2; D.scrub = 32.4; await moveHere(D);
D.sel = 0; quant = false; D.scrub = 0.1; await moveHere(D);
console.log(JSON.stringify(D.pads.slice(0, 3).map(c => [c.s, c.name])));""")
        # (its bar follows it; the song's only Drop is Drop 1, as the parts number in time order: test_cue_type.py)
        self.assertEqual(out, [[0.1, "Intro"], [250.25, "Drop 1 (126.1)"], [32.25, "Build 3 (17.1)"]])

    def test_the_quantize_switch_repaints_the_label(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        self.assertIn("quant = !quant; qb.setAttribute('aria-pressed', quant); decks.forEach(D => { D.dirty = true; });", js)

    def test_the_menu_row_and_key_all_use_it(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        menu = js[js.index("  function cueMenu(D"):js.index("  // the cue under the pointer")]
        self.assertIn("box.append(head(), hereBtn, ...barRow(),", menu)  # its first item
        self.assertIn("if (m.value === '') return moveHere(D);", js)  # the row's Move, no letter picked
        self.assertIn("    here: D => moveHere(D),", js)
        self.assertIn("live(D); D.dirty = false;", js)  # the label follows the playhead
        keys = open(os.path.join(HERE, "keys.js"), encoding="utf-8").read()
        self.assertEqual(keys.count("...OWN,"), 2)  # Performance 1 and 2


class DecksFold(unittest.TestCase):
    """Your decks on /dj hides and shows on its name, like the USB section, and stays as he left it after a reload."""
    page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()

    def test_the_name_is_the_fold_and_the_list_its_body(self):
        from html.parser import HTMLParser
        found = {}

        class P(HTMLParser):
            stack = []
            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag not in ("br", "img", "input", "meta", "link"): self.stack.append((tag, a.get("id")))
                if a.get("id") in ("decks", "hDecks", "smBoth"): found[a["id"]] = [i for _, i in self.stack]
                if tag == "button" and a.get("data-help") == "hDecks": found["q"] = [t for t, _ in self.stack]
            def handle_endtag(self, tag):
                while self.stack and self.stack.pop()[0] != tag: pass
        P().feed(self.page)
        for k in ("decks", "hDecks", "smBoth"):
            self.assertIn("deckList", found[k], k + " is inside the Your decks fold")
        self.assertIn("summary", found["q"], "the ? sits on the fold's name")
        self.assertRegex(self.page, r'<details class="deckList" id="deckList" open>\s*<summary class="hd"><b>Your decks</b>')

    def test_shut_or_open_is_kept_in_this_browser(self):
        self.assertIn("localStorage.getItem('crate-decks-hidden') === '1') $('deckList').open = false", self.page)
        self.assertIn("$('deckList').addEventListener('toggle', () => { try { localStorage.setItem('crate-decks-hidden', $('deckList').open ? '0' : '1')", self.page)

    def test_the_question_mark_never_shuts_the_fold(self):
        self.assertIn("if (fold) { e.preventDefault(); if (!fold.open) { fold.open = true;", self.page)


@unittest.skipUnless(NODE, "needs node")
class DeckChip(unittest.TestCase):
    """The one chip beside the update button (dj.html) says how the decks stand: a run in flight is Updating…, whoever
    started it (the run itself, or the copy to your main USB before it), never "Up to date" with a spinner."""
    page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()

    def chip(self, S, K):
        part = self.page[self.page.index("  const sending = "):self.page.index("  // One short plain line")]
        code = """
const els = {}; const $ = id => els[id] || (els[id] = { kids: [], dataset: {}, hidden: true, className: '', title: '',
  replaceChildren(...k) { this.kids = k; } });
const el = (tag, o) => ({ tag, ...(o || {}) });
const S = %s, K = %s, main = { label: 'Lexar' };
%s
const c = $('decksSay'); console.log(JSON.stringify([c.hidden, c.className, c.kids, c.title])); process.exit(0);""" % (
            json.dumps(S), json.dumps(K), part)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        return json.loads(r.stdout)

    def test_each_state(self):
        up = {"say": "Up to date", "busy": False, "fail": "", "tip": ""}
        self.assertEqual(self.chip({}, up), [False, "deckChip", [{"tag": "span", "className": "dot ok"}, "Up to date"], "Lexar"])
        wait = {"say": "1 change waits for Lexar", "busy": False, "fail": "", "tip": "They go on the next time you plug it in"}
        self.assertEqual(self.chip({}, wait), [False, "deckChip", [{"tag": "span", "className": "dot warn"}, "1 change waits for Lexar"],
                                               "They go on the next time you plug it in\nLexar"])
        fail = {"say": "", "busy": False, "tip": "",
                "fail": "Couldn't update your DJ apps & USB: Engine DJ on your USB wasn't brought up to date."}
        self.assertEqual(self.chip({}, fail), [False, "deckChip bad", ["Couldn't update"], fail["fail"] + "\nLexar"])
        self.assertEqual(self.chip({}, {}), [True, "deckChip", [{"tag": "span", "className": "dot warn"}, ""], "Lexar"])
        spin = [False, "deckChip", [{"tag": "span", "className": "spin"}, "Updating\u2026"], "Lexar"]
        self.assertEqual(self.chip({}, {"say": "Updating\u2026", "busy": True, "fail": "", "tip": ""}), spin)
        # a run started elsewhere (a sync, a plug-in, Update DJ apps & USB' own usb.sh): the page's busy, not autodecks'
        self.assertEqual(self.chip({"busy": True}, up), spin)
        self.assertEqual(self.chip({"busy": True}, fail), spin)  # (a new run is trying again)
        self.assertEqual(self.chip({"usbCopy": {"total": 3, "kept": False}}, up), spin)  # (Main's copy, before the decks' run)
        self.assertEqual(self.chip({"usbCopy": {"total": 3, "usb": "Lexar 1", "kept": True}}, up)[2][1], "Up to date")  # (a backup's)


@unittest.skipUnless(NODE, "needs node")
class KeepOpen(unittest.TestCase):
    """The main page's line up top while work needs the Mac on (app.keep_open): shown with its words, gone with none;
    one line under the name, a red dot, never orange or green."""
    page = open(os.path.join(HERE, "index.html"), encoding="utf-8").read()

    def line(self, s):
        part = self.page[self.page.index("function keepOpen(s)"):self.page.index("let version = ''")]
        code = """const k = { hidden: true, firstElementChild: { hidden: false }, lastElementChild: { textContent: '' } };
const $ = id => id === 'keepOpen' ? k : null;
%s
keepOpen(%s); console.log(JSON.stringify([k.hidden, k.lastElementChild.textContent, k.firstElementChild.hidden]));""" % (part, json.dumps(s))
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        return json.loads(r.stdout)

    def test_each_state(self):
        say = "Sending songs to your phone · 12 of 80 · keep your Mac on, lid open"
        self.assertEqual(self.line({"keepOpen": say}), [False, say, False])
        self.assertEqual(self.line({"keepOpen": "✓ All done · you can close the lid"}),
                         [False, "✓ All done · you can close the lid", True])  # (its done line: no live dot)
        self.assertEqual(self.line({"keepOpen": ""})[:2], [True, ""])
        self.assertEqual(self.line({})[:2], [True, ""])

    def test_one_quiet_line_drawn_every_refresh(self):
        self.assertIn('<div class="keep" id="keepOpen" role="status" hidden><i class="dot live"></i><span></span></div>', self.page)
        self.assertIn("function render(s) {\n  keepOpen(s);", self.page)
        css = self.page[self.page.index("  .keep {"):self.page.index("\n", self.page.index("  .keep span"))]
        self.assertIn("white-space: nowrap", css)
        self.assertNotRegex(css, "orange|green|--ok|--warn")


class UpdateButton(unittest.TestCase):
    """Update DJ apps & USB: one name everywhere, with its "?"."""

    def test_its_old_names_are_gone_everywhere(self):
        gone = ("send " + "to decks", "sending " + "to your decks", "sending " + "in a moment")
        old = re.compile("|".join(gone), re.I)
        left = []
        for name in sorted(os.listdir(HERE)):
            if name.endswith((".html", ".js", ".py", ".sh")):
                with open(os.path.join(HERE, name), encoding="utf-8") as f:
                    text = re.sub(r"\bk: '[^']*'", "", f.read())  # (the FAQ's search still knows the old name)
                left += [f"{name}: {m.group()}" for m in old.finditer(text)]
        self.assertEqual(left, [])

    def test_a_question_mark_beside_it_says_what_it_does(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertRegex(page, r'id="run"[^>]*>Update DJ apps & USB</button>\s*<button class="q" data-help="hRun"')
        said = re.search(r'id="hRun" hidden>\s*<p>(.*?)</p>', page, re.S).group(1)
        for word in ("rekordbox", "Engine DJ", "Serato", "USB", "by itself"):
            self.assertIn(word, said)
        self.assertLessEqual(len(said), 260)


class UsbButtons(unittest.TestCase):
    """New USB puts a backup on a fresh stick; a damaged stick's own row and alert say Put back the last good backup,
    the button that puts it back on that stick; the update button checks songs. No note names a button that does
    something else, and no button only presses another."""
    def test_each_note_names_the_button_that_does_it(self):
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        self.assertIn("plug in a new one and press New USB", page.replace("Plug", "plug"))
        self.assertNotIn("New USB puts back", page)  # (it doesn't: the damaged stick's own button does)
        self.assertIn("textContent: 'Put back the last good backup', disabled: !S.usbIn", page)
        self.assertNotRegex(page, r"press Repair[:'\s]|'Repair puts|'Repair USB'|Repair USB checks")
        self.assertNotIn("$('run').click();  // the same as", page)  # (no second button that only runs that one)
        tour = open(os.path.join(HERE, "tour.js"), encoding="utf-8").read()
        self.assertNotIn("{Repair USB}", tour)
        src = open(os.path.join(HERE, "backup.py"), encoding="utf-8").read()
        self.assertNotIn("New USB on the Library Manager page", src)
        self.assertNotIn("to repair it from its last backup", src)
        self.assertIn("""'press Put back the last good backup." with title""", src)  # (the Mac notification)
        self.assertIn('"press Put back the last good backup on the Library Manager page."', src)

    def test_the_backup_help_box_has_no_extra_explainer(self):
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        box = page[page.index("notes2('backup', ["):]
        box = box[:box.index("]));")]
        self.assertEqual(box.count("\n      '"), 3)  # (its four lines: none added for a second button)
        self.assertNotIn("Damaged songs?", box)

    def test_the_damaged_usb_alert_button_says_what_it_does(self):
        """Its one button puts the last good backup back on the USB plugged in (app.repair_usb), as the health
        check's own button says."""
        import app
        self.assertEqual(app.DOES["repair"], "Put back the last good backup")
        self.assertIn('"Put back the last good backup" if acts == {"repair"}', open(os.path.join(HERE, "app.py"), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
