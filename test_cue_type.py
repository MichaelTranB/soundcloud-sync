"""Change to (a cue's right-click or hold menu) and the parts numbered in time order after every edit, run in node.

Dec 20, Michael: "If I change something to build up, then it'll automatically be build up 2"; and with Build-up 1,
2 and 3, a Build-up added between 1 and 2 is Build-up 2, the old 2 and 3 become 3 and 4.
"""
import json, os, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
JS = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
PHONE = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()
START, END = "// ---- part names", "// ---- end of part names"


def run(code):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def block(src, start=START, end=END):
    return src[src.index(start):src.index(end) + len(end)]


BAR_START, BAR_END = "// ---- move to bar", "// ---- end of move to bar"


# the Cue Editor's own parts: its constants, its time helpers, Change to, change() and Undo
EDITOR = (JS[JS.index("  const LET ="):JS.index("  const JUMPS =")]
          + JS[JS.index("  const per = g =>"):JS.index("  const now =")]
          + JS[JS.index("  // Change to: the cue becomes"):JS.index("  function recolor(")]
          + JS[JS.index("  const snapshot ="):JS.index("  // A cue let go after a drag")]
          + JS[JS.index("  async function moveToBar("):JS.index("  // Move here:")]
          + JS[JS.index("  function undo(D)"):JS.index("  function undo(D)") + 400].split("\n  }\n")[0] + "\n  }\n")
G = {"bpm": 120, "t0": 0, "b0": 1}  # a bar: 2 s, bar n starts at 2(n-1)


def bar(n):
    return 2.0 * (n - 1)


def editor(setup, steps, opts=None):
    """Steps run on a deck D (pads A-H, memory cues); [name of each pad, names of the memory cues] after each."""
    return run("""
let S = { options: %s }; const said = [];
function drawPads() {} function drawTools() {} function save() {} function did(D, m) { said.push(m); }
%s
const D = { ready: true, undo: [], pads: Array(8).fill(null), mem: [], sel: -1, grid: %s };
const cue = (s, name, x) => Object.assign({ s, name, code: 22, color: '#28e214' }, x || {});
const names = () => [D.pads.map(c => c && c.name), D.mem.map(c => c.name)];
%s
const out = [];
for (const f of [%s]) { f(); out.push(names()); }
console.log(JSON.stringify({ out, pads: D.pads, said }));
""" % (json.dumps(opts or {}), EDITOR, json.dumps(G), setup, ",".join("() => { %s }" % s for s in steps)))


def ups(*bars):
    return "\n".join("D.pads[%d] = cue(%s, 'Build-up %d (%d.1)');" % (k, bar(b), k + 1, b) for k, b in enumerate(bars))


@unittest.skipUnless(NODE, "needs node")
class Numbering(unittest.TestCase):
    def test_the_middle_of_three_build_ups_becomes_a_drop(self):
        got = editor(ups(9, 17, 33), ["retype(D, 1, 'Drop')", "undo(D)"])
        self.assertEqual(got["out"][0][0][:3], ["Build-up 1 (9.1)", "Drop 1 (17.1)", "Build-up 2 (33.1)"])
        self.assertEqual(got["out"][1][0][:3], ["Build-up 1 (9.1)", "Build-up 2 (17.1)", "Build-up 3 (33.1)"])  # one Undo
        d = got["pads"][1]  # (after the Undo: the Build-up again)
        self.assertEqual(d["color"], "#28e214")

    def test_change_to_sets_its_colour_and_code(self):
        got = editor(ups(9, 17), ["retype(D, 0, 'Breakdown')"])
        self.assertEqual(got["pads"][0]["color"], "#305aff")
        self.assertEqual(got["pads"][0]["code"], 1)
        self.assertEqual(got["out"][0][0][:2], ["Breakdown 1 (9.1)", "Build-up 1 (17.1)"])  # (numbered, as yours are)
        for kind, code in (("Build-up", 32), ("Drop", 42), ("Outro", 56)):
            p = editor("D.pads[0] = cue(0, 'Intro'); D.pads[1] = cue(20, 'x', { smart: true });", ["retype(D, 1, '%s')" % kind])["pads"][1]
            self.assertEqual((p["code"], p["color"], "smart" in p), (code, {32: "#c3af04", 42: "#e62828", 56: "#b432ff"}[code], False))

    def test_a_build_up_added_between_1_and_2_is_2_and_the_rest_move_down(self):
        got = editor(ups(9, 25, 41), ["change(D, () => { D.pads[3] = cue(%s, 'Build-up (17.1)'); })" % bar(17), "undo(D)"])
        self.assertEqual(got["out"][0][0][:4], ["Build-up 1 (9.1)", "Build-up 3 (25.1)", "Build-up 4 (41.1)", "Build-up 2 (17.1)"])
        self.assertEqual(got["out"][1][0][:4], ["Build-up 1 (9.1)", "Build-up 2 (25.1)", "Build-up 3 (41.1)", None])

    def test_a_deleted_one_closes_the_gap(self):
        got = editor(ups(9, 17, 33), ["change(D, () => { D.pads[1] = null; })"])
        self.assertEqual(got["out"][0][0][:3], ["Build-up 1 (9.1)", None, "Build-up 2 (33.1)"])

    def test_a_move_past_another_renumbers_both(self):
        got = editor(ups(9, 17), ["change(D, () => { D.pads[0] = { ...D.pads[0], s: %s, name: 'Build-up 1 (25.1)' }; })" % bar(25)])
        self.assertEqual(got["out"][0][0][:2], ["Build-up 2 (25.1)", "Build-up 1 (17.1)"])

    def test_renamed_to_a_part_it_joins_their_numbering(self):
        got = editor(ups(9, 33) + "\nD.pads[2] = cue(%s, 'Vocal (17.1)');" % bar(17),
                     ["change(D, () => { D.pads[2] = { ...D.pads[2], name: 'build up (17.1)' }; })"])
        self.assertEqual(got["out"][0][0][:3], ["Build-up 1 (9.1)", "Build-up 3 (33.1)", "Build-up 2 (17.1)"])

    def test_other_names_are_left_alone_and_a_colour_renames_nothing(self):
        setup = ("D.pads[0] = cue(0, 'Start'); D.pads[1] = cue(2, '1.1Bars'); D.pads[2] = cue(4, 'Intro');"
                 "D.pads[3] = cue(%s, 'Build-up 2 (9.1)'); D.pads[4] = cue(%s, 'Drop 5');" % (bar(9), bar(17)))
        got = editor(setup, ["change(D, () => { D.pads[3] = { ...D.pads[3], color: '#e62828', code: 42 }; })",
                             "change(D, () => { D.pads[5] = cue(40, 'Vocal'); })"])
        self.assertEqual(got["out"][1][0][:6], ["Start", "1.1Bars", "Intro", "Build-up 2 (9.1)", "Drop 5", "Vocal"])

    def test_a_lone_outro_has_no_number_and_a_lone_one_keeps_its(self):
        got = editor("D.pads[0] = cue(2, 'Drop 1 (2.1)'); D.pads[1] = cue(4, 'Drop 2');",
                     ["change(D, () => { D.pads[1] = null; D.pads[2] = cue(90, 'Outro 3'); D.pads[3] = cue(60, 'Outro'); })",
                      "change(D, () => { D.pads[2] = null; })"])
        self.assertEqual(got["out"][0][0][:4], ["Drop 1 (2.1)", None, "Outro 2", "Outro 1"])
        self.assertEqual(got["out"][1][0][:4], ["Drop 1 (2.1)", None, None, "Outro 1"])  # (it had a number)
        lone = editor("D.pads[0] = cue(60, 'Outro'); D.pads[1] = cue(2, 'Drop 1');", ["retype(D, 1, 'Breakdown')"])
        self.assertEqual(lone["out"][0][0][:2], ["Outro", "Breakdown (2.1)"])

    def test_a_drop_hit_takes_its_drops_number(self):
        got = editor("D.pads[0] = cue(10, 'Drop 1'); D.pads[1] = cue(30, 'Drop 1 Hit'); D.pads[2] = cue(50, 'Drop 2');",
                     ["change(D, () => { D.pads[3] = cue(5, 'Drop'); })"])
        self.assertEqual(got["out"][0][0][:4], ["Drop 2", "Drop 2 Hit", "Drop 3", "Drop 1"])

    def test_a_memory_cue_at_a_pads_time_shares_its_number(self):
        got = editor(ups(9, 33) + "\nD.mem = [cue(%s, 'Build-up 1 (9.1)'), cue(%s, 'Build-up (25.1)')];" % (bar(9), bar(25)),
                     ["change(D, () => { D.mem = [...D.mem, cue(%s, 'Build-up')]; })" % bar(17)])
        self.assertEqual(got["out"][0][0][:2], ["Build-up 1 (9.1)", "Build-up 4 (33.1)"])
        self.assertEqual(got["out"][0][1], ["Build-up 1 (9.1)", "Build-up 3 (25.1)", "Build-up 2"])

    def test_the_bar_follows_the_bar_style_and_your_names(self):
        got = editor("D.pads[0] = cue(%s, 'Intro'); D.pads[1] = cue(%s, 'Hype / 17.1');" % (bar(1), bar(17)),
                     ["retype(D, 1, 'Build-up')"], {"barStyle": "slash", "smartLook": {"Build-up": {"name": "Hype", "color": "#ff127b"}}})
        self.assertEqual(got["out"][0][0][:2], ["Intro", "Hype / 17.1"])
        got = editor("D.pads[0] = cue(%s, 'Vocal / 17.1'); D.pads[1] = cue(%s, 'Hype / 33.1');" % (bar(17), bar(33)),
                     ["retype(D, 0, 'Build-up')"], {"barStyle": "slash", "smartLook": {"Build-up": {"name": "Hype", "color": "#ff127b"}}})
        self.assertEqual(got["out"][0][0][:2], ["Hype 1 / 17.1", "Hype 2 / 33.1"])
        self.assertEqual(got["pads"][0]["code"], 45)  # (your pink: rekordbox's nearest)
        off = editor("D.pads[0] = cue(%s, 'Vocal (17.1)');" % bar(17), ["retype(D, 0, 'Drop')"], {"smartBars": False})
        self.assertEqual(off["out"][0][0][0], "Drop (17.1)")

    def test_no_change_to_its_own_kind(self):
        got = editor(ups(9), ["retype(D, 0, 'Build-up')"])
        self.assertEqual(got["said"], [])


@unittest.skipUnless(NODE, "needs node")
class TheMenus(unittest.TestCase):
    def test_the_phone_and_the_mac_number_alike(self):
        self.assertEqual(block(JS).replace("\n  ", "\n").lstrip(), block(PHONE))

    def test_the_phone_renumbers_inside_its_change(self):
        part = PHONE[PHONE.index(START):PHONE.index("// ---- pads and memory cues")]
        got = run("""
%s
const barBeat = s => (Math.floor(s / 2) + 1) + '.1';
let cur = { grid: {}, pads: [{ s: 16, name: 'Build-up 1 (9.1)' }, { s: 48, name: 'Build-up 2 (25.1)' }, { s: 32, name: 'Vocal (17.1)', code: 3 }], mem: [] };
const was = { pads: cur.pads.map(c => ({ ...c })), mem: [] };
retype(cur.pads[2], 'Build-up'); partsFix(was);
console.log(JSON.stringify([cur.pads.map(c => c.name), cur.pads[2].color, cur.pads[2].code, partNow(cur.pads[2])]));
""" % part)
        self.assertEqual(got, [["Build-up 1 (9.1)", "Build-up 3 (25.1)", "Build-up 2 (17.1)"], "#c3af04", None, "Build-up"])
        change = PHONE[PHONE.index("async function change(fn)"):]
        self.assertIn("fn(); partsFix(was);", change[:600])  # (before it's queued: one edit, one Undo)

    def test_a_plain_drops_hit_stays_plain(self):  # (review: it was renamed "Drop 1 Hit")
        got = run("""
%s
const partSplit = n => { const m = /^(.*?)\\s*(\\(\\d+\\.\\d+\\))$/.exec(n); return m ? [m[1], m[2]] : [n, '']; };
const a = { s: 48, name: 'Drop (25.1)' }, h = { s: 52, name: 'Drop Hit (27.1)' }, b = { s: 80, name: 'Breakdown (41.1)' };
const names = partNames([a, h, b], ['Drop'], partSplit, {});
console.log(JSON.stringify([names.get(a) || a.name, names.get(h) || h.name]));
""" % block(PHONE))
        self.assertEqual(got, ["Drop (25.1)", "Drop Hit (27.1)"])

    def phone(self, code, look=None):
        part = PHONE[PHONE.index(START):PHONE.index("// ---- pads and memory cues")]
        return run("""
%s
const barBeat = s => (Math.floor(s / 2) + 1) + '.1';
let cur = { grid: %s, pack: { look: %s }, pads: [], mem: [] };
%s
""" % (part, json.dumps(G), json.dumps(look), code))

    def test_the_phone_uses_your_own_part_names(self):
        look = {"Build-up": {"name": "Hype", "color": "#ff127b"}}
        got = self.phone("""
cur.pads = [{ s: 16, name: 'Hype 1 (9.1)' }, { s: 32, name: 'Vocal (17.1)', code: 3 }];
const was = { pads: cur.pads.map(c => ({ ...c })), mem: [] };
retype(cur.pads[1], 'Build-up'); partsFix(was);
console.log(JSON.stringify([cur.pads.map(c => c.name), cur.pads[1].color, partNow(cur.pads[0])]));
""", look)
        self.assertEqual(got, [["Hype 1 (9.1)", "Hype 2 (17.1)"], "#ff127b", "Build-up"])
        self.assertIn("b.textContent = word; b.style.setProperty('--c', color);", PHONE)  # (the chips say it too)

    def test_the_phone_keeps_the_bar_without_a_grid(self):
        got = self.phone("""
cur.grid = null; cur.pads = [{ s: 32, name: 'Vocal (17.1)', code: 3 }];
retype(cur.pads[0], 'Drop'); console.log(JSON.stringify(cur.pads[0].name));
""")
        self.assertEqual(got, "Drop (17.1)")

    def test_the_mac_sends_your_part_names_with_the_song(self):
        app = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        self.assertIn('"look": dj.options(DIR)["smartLook"]', app)
        self.assertIn("if (pack.look) try { localStorage.setItem(lookKey(), JSON.stringify(pack.look)); } catch {}", PHONE)

    def test_each_menu_offers_the_other_three(self):
        self.assertIn("Object.keys(PARTS).filter(k => k !== partNow(c))", JS)
        self.assertIn("b.hidden = b.dataset.k === partNow(c)", PHONE)
        self.assertIn(".parts button[hidden] { display: none; }", PHONE)  # (its inline-flex would show it anyway)
        for k in ("Build-up", "Drop", "Breakdown", "Outro"):
            self.assertIn('data-a="part" data-k="%s"' % k, PHONE)

    def test_every_edit_on_the_mac_goes_through_change(self):
        body = JS[JS.index("  function change(D, f)"):JS.index("  // the parts an edit touched")]
        self.assertIn("f(); parts(D, was);", body)
        self.assertEqual(JS.count("D.undo.push("), 1)  # (no edit pushes its own Undo past the numbering)



@unittest.skipUnless(NODE, "needs node")
class MoveToBar(unittest.TestCase):
    """Dec 20, Michael: "also allow me to change it to a specific bar number as well easily"."""
    SETUP = """function say(D, m) { said.push(m); } const ask = async () => true; const cueName = (D, i) => LET[i];
D.pads[0] = cue(%s, 'Build-up 1 (17.1)'); D.pads[1] = cue(%s, 'Drop 1 (25.1)'); D.pads[2] = cue(%s, 'Build-up 2 (57.1)');""" % (bar(17), bar(25), bar(57))

    def test_the_phone_and_the_mac_read_bars_alike(self):
        self.assertEqual(block(JS, BAR_START, BAR_END).replace("\n  ", "\n").lstrip(), block(PHONE, BAR_START, BAR_END))

    def test_it_moves_renumbers_and_one_undo_puts_it_back(self):
        got = editor(self.SETUP, ["moveToBar(D, 2, parseBar('9', D.grid, 300))", "undo(D)"])
        self.assertEqual(got["out"][0][0][:3], ["Build-up 2 (17.1)", "Drop 1 (25.1)", "Build-up 1 (9.1)"])
        self.assertEqual(got["pads"][2]["s"], bar(57))  # (after the Undo)
        self.assertEqual(got["out"][1][0][:3], ["Build-up 1 (17.1)", "Drop 1 (25.1)", "Build-up 2 (57.1)"])

    def test_a_beat_in_the_bar(self):
        got = editor(self.SETUP, ["moveToBar(D, 1, parseBar('27.3', D.grid, 300))"])
        self.assertEqual((got["out"][0][0][1], got["pads"][1]["s"]), ("Drop 1 (27.3)", bar(27) + 1.0))

    def test_out_of_the_song_or_no_grid_says_why(self):
        got = editor(self.SETUP, ["out.push(parseBar('200', D.grid, 300), parseBar('19', null, 300), parseBar('19.5', D.grid, 300))"])
        whys = [x["why"] for x in got["out"][:3]]
        self.assertEqual(whys, ["The song ends at 151.1.", "This song has no beat grid yet.", "The beat is 1 to 4."])

    def test_no_grid_is_said_first_and_a_comma_is_a_dot(self):  # (review)
        got = editor(self.SETUP, ["out.push(parseBar('', null, 300), parseBar('19,3', D.grid, 300))"])
        self.assertEqual(got["out"][:2], [{"why": "This song has no beat grid yet."}, {"s": bar(19) + 1.0, "at": "19.3"}])

    def test_every_bar_style_follows_the_move(self):  # (review: "Drop / 17.1" and "Drop - 17.1", as on the phone)
        got = editor("""function say() {} const ask = async () => true; const cueName = (D, i) => LET[i];
D.pads[0] = cue(%s, 'Vocal / 17.1'); D.pads[1] = cue(%s, 'Hook - 25.1');""" % (bar(17), bar(25)),
                     ["moveToBar(D, 0, parseBar('9', D.grid, 300)); moveToBar(D, 1, parseBar('33', D.grid, 300))"])
        self.assertEqual(got["out"][0][0][:2], ["Vocal / 9.1", "Hook - 33.1"])

    def test_the_menu_row(self):
        menu = JS[JS.index("  function cueMenu("):JS.index("  function cueAt(")]
        self.assertIn("mk('span', { textContent: 'Move to bar' }), inp, go)", menu)
        self.assertIn("if (e.key === 'Enter') { e.preventDefault(); move(); }", menu)
        self.assertNotIn("Move to bar…", JS)
        css = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        self.assertIn("background: var(--hot)", css[css.index(".songmenu .ceMenuBar .ceBarGo"):][:200])

    def phone(self, code):
        part = (PHONE[PHONE.index("// ---- time and the grid"):PHONE.index("function seek(")]
                + PHONE[PHONE.index(START):PHONE.index("// ---- pads and memory cues")]
                + PHONE[PHONE.index("const sortMem ="):PHONE.index("function addMem(")]
                + PHONE[PHONE.index("function moveTo("):PHONE.index("// ---- the edit queue")])
        return run("""
const els = {}, $ = k => els[k] || (els[k] = { value: '', hidden: true, textContent: '', close() { this.open = false; }, showModal() {}, querySelectorAll: () => [] });
const A = { paused: false, duration: 300 }, LETTERS = 'ABCDEFGH'; let queued = 0, asked = [], yes = true;
const confirm = m => { asked.push(m); return yes; };
const cueName = c => c.name; function seek() {}
let cur = { grid: %s, cues: { shift: 0.025 }, W: { secs: 300 }, pads: Array(8).fill(null), mem: [] };
%s
function change(fn) { const was = { pads: JSON.parse(JSON.stringify(cur.pads)), mem: JSON.parse(JSON.stringify(cur.mem)) }; fn(); partsFix(was); queued++; }
cur.pads[0] = { s: %s, ms: 0, name: 'Build-up 1 (17.1)' }; cur.pads[1] = { s: %s, ms: 0, name: 'Build-up 2 (57.1)' };
%s
""" % (json.dumps(G), part, bar(17), bar(57), code))

    def test_the_phone_and_the_mac_set_grids_alike(self):
        a, b = "// ---- grid math", "// ---- end of grid math"
        self.assertEqual(block(JS, a, b).replace("\n  ", "\n").lstrip(), block(PHONE, a, b))

    def test_a_phone_grid_change_renames_bar_tags_and_never_moves_a_cue(self):
        regrid = PHONE[PHONE.index("function regrid("):PHONE.index("function drawGridRow(")]
        got = self.phone("""
%s
cur.pads[2] = { s: 64, ms: 0, name: 'Vocal' }; cur.mem = [{ s: 40, ms: 0, name: 'Drop (21.1)', smart: true }, { s: 0.2, ms: 0, name: 'Intro (1.1)' }];
cur.grid = gnorm({ ...cur.grid, t0: 1 }); change(() => { cur.pads.forEach(regrid); cur.mem.forEach(regrid); });
const one = [cur.pads.map(c => c && c.name), cur.mem[0].name, cur.mem[0].smart, cur.pads[0].s, queued, cur.mem[1].name];
cur.grid = retempo(cur.grid, 240); change(() => { cur.pads.forEach(regrid); cur.mem.forEach(regrid); });
console.log(JSON.stringify([one, cur.pads[0].name, cur.pads[1].s]));
""" % regrid)
        self.assertEqual(got[0], [["Build-up 1 (16.3)", "Build-up 2 (56.3)", "Vocal", None, None, None, None, None],
                                  "Drop (20.3)", True, bar(17), 1, "Intro (1.1)"])  # (before bar 1: its name stays)
        self.assertEqual(got[1:], ["Build-up 1 (33.1)", bar(57)])  # twice the tempo: twice the bars (bar 1 back at 0); times stay

    def test_the_phone_grid_goes_in_the_same_edit_as_the_cues(self):
        change = PHONE[PHONE.index("async function change(fn)"):PHONE.index("async function send(")]
        self.assertIn("wasDirty || (last && !last.sent && last.grid) ? {grid} : {}", change)
        self.assertIn("gbase: clone((last && last.grid) || song.cues.grid || null)", change)
        send = PHONE[PHONE.index("async function send("):]
        self.assertIn("...(grid ? {grid, gbase: gbase || null} : {})", send[:3000])
        for k in ("down", "early", "late", "narrow", "widen", "x2", "h2", "tap", "cue"):
            self.assertIn('data-g="%s"' % k, PHONE)
        self.assertIn("#gridRow button { flex: 1 0 auto;", PHONE)  # (44px tall: every button's min-height)

    def test_the_mac_grid_change_renames_bar_tags_in_one_edit(self):
        set_grid = JS[JS.index("  function setGrid(D, g, why)"):JS.index("  function sendGrid(D)")]
        self.assertIn("const fix = c => c && barBeat(c.s, D.grid) ? renumber(c, D.grid) : c;", set_grid)
        self.assertIn("change(D, () => { D.pads = D.pads.map(fix); D.mem = D.mem.map(fix); })", set_grid)
        got = editor("D.pads[0] = cue(32, 'Drop (17.1)'); D.pads[1] = cue(0.1, 'Count-in (1.1)');"
                     " D.mem = [cue(16, 'Intro (9.1)', { smart: true })];",
                     ["D.grid = { bpm: 120, t0: 0.5, b0: 1 }; const f = c => c && barBeat(c.s, D.grid) ? renumber(c, D.grid) : c;"
                      " change(D, () => { D.pads = D.pads.map(f); D.mem = D.mem.map(f); });"])
        self.assertEqual(got["out"][0][0][:2], ["Drop (16.4)", "Count-in (1.1)"])  # (before bar 1: its name stays)
        self.assertEqual(got["out"][0][1], ["Intro (8.4)"])
        self.assertEqual(got["pads"][0]["s"], 32)

    def test_the_phone_moves_and_renumbers_in_one_edit(self):
        got = self.phone("""
menu({ pad: 1 }); const was = $('#menuBarIn').value; $('#menuBarIn').value = '9'; barMove();
console.log(JSON.stringify([was, cur.pads[1].name, cur.pads[0].name, cur.pads[1].s, cur.pads[1].ms, queued]));
""")
        self.assertEqual(got, ["57.1", "Build-up 1 (9.1)", "Build-up 2 (17.1)", bar(9), 16025, 1])

    def test_the_phone_asks_before_landing_on_a_pad(self):  # (review: as the Mac asks)
        got = self.phone("""
yes = false; menu({ pad: 1 }); $('#menuBarIn').value = '17'; barMove(); const no = [cur.pads[1].s, queued];
yes = true; menu({ pad: 1 }); $('#menuBarIn').value = '17'; barMove();
console.log(JSON.stringify([no, cur.pads[1].s, queued, asked.length, asked[0]]));
""")
        self.assertEqual(got[:4], [[bar(57), 0], bar(17), 1, 2])
        self.assertIn("is already there. Both stay, on the same beat.", got[4])

    def test_the_phone_box_and_tick_are_finger_sized(self):
        self.assertIn(".barrow input { width: 5.5em; min-height: 44px;", PHONE)
        self.assertIn("dialog .barrow button { width: auto; margin: 0; min-height: 44px;", PHONE)

    def test_the_phone_says_why_and_changes_nothing(self):
        got = self.phone("""
const out = [];
for (const [g, t] of [[cur.grid, '200'], [null, '19'], [cur.grid, 'x']]) {
  cur.grid = g; menu({ pad: 0 }); $('#menuBarIn').value = t; barMove(); out.push($('#menuBarWhy').hidden ? '' : $('#menuBarWhy').textContent); }
console.log(JSON.stringify([out, cur.pads[0].name, queued]));
""")
        self.assertEqual(got, [["The song ends at 151.1.", "This song has no beat grid yet.", "A bar and a beat, like 19.1 or 20.4."], "Build-up 1 (17.1)", 0])
        self.assertIn('<form class="barrow" id="menuBar"', PHONE)
        self.assertIn("$('#menuBar').onsubmit = e => { e.preventDefault(); barMove(); };", PHONE)

if __name__ == "__main__":
    unittest.main()
