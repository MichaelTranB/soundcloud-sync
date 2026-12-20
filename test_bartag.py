"""The bar number in cue names (Michael, Dec 20: "right click and then add like the bar number in parentheses
afterwards ... in settings allow the user to prefer if they want it without parentheses or a slash"): one style
everywhere The Crate writes a bar (bartag.py, cueeditor.js), read back in every style so none is ever doubled."""
import json, os, shutil, subprocess, tempfile, unittest

import bartag, dj, smartedit

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
JS = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()


class Styles(unittest.TestCase):
    def test_each_style_writes_its_own(self):
        got = [bartag.add("Drop", "25.1", bartag.template(s, "[{bar}]")) for s in ("paren", "slash", "dash", "space", "custom")]
        self.assertEqual(got, ["Drop (25.1)", "Drop / 25.1", "Drop - 25.1", "Drop 25.1", "Drop [25.1]"])
        self.assertEqual(bartag.add("", "9.1"), "(9.1)")
        self.assertEqual(bartag.template("nope"), "({bar})")
        self.assertEqual(bartag.template("custom", "no bar here"), "({bar})")

    def test_each_style_reads_back(self):
        for tpl in ("({bar})", "/ {bar}", "- {bar}", "{bar}", "[{bar}]", "@{bar}!"):
            name = bartag.add("Drop 1", "25.1", tpl)
            self.assertEqual(bartag.split(name, tpl), ("Drop 1", "25.1"), name)
        self.assertEqual(bartag.split("(17.1)"), ("", "17.1"))
        self.assertEqual(bartag.split("Drop  /17.1"), ("Drop", "17.1"))

    def test_a_new_style_never_doubles_the_bar(self):
        for old in ("Drop (17.1)", "Drop / 17.1", "Drop - 17.1"):
            for tpl in bartag.STYLES.values():
                self.assertEqual(bartag.strip(bartag.add(old, "25.1", tpl), tpl), "Drop")
        self.assertEqual(bartag.add("Drop [17.1]", "25.1", "[{bar}]"), "Drop [25.1]")
        self.assertEqual(bartag.add("Drop 17.1", "25.1", "{bar}"), "Drop 25.1")

    def test_names_of_yours_stay(self):
        for nm in ("A/B 17.1", "Drop (17.1) edit", "Big drop", "Vocal 2", "Drop [17.1]"):
            self.assertEqual(bartag.split(nm), (nm, ""))  # (25.1 alone and your own style: only while picked)
        self.assertEqual(bartag.split("Vox/Dub (VIP) Drop (17.1)"), ("Vox/Dub (VIP) Drop", "17.1"))

    def test_your_own_style_needs_bar_once_and_stays_short(self):
        self.assertEqual(bartag.custom("  [ {bar} ] "), "[ {bar} ]")
        for bad in ("[bar]", "{bar}{bar}", "{x} {bar}", "x" * 20 + "{bar}", None, 5):
            self.assertIsNone(bartag.custom(bad), bad)

    def test_forms_know_the_song_s_own_style_and_parentheses_only(self):
        self.assertEqual(bartag.forms("Drop (17.1)", "17.1", "[{bar}]"),
                         {"Drop", "Drop (17.1)", "Drop (17.1) [17.1]"})
        self.assertEqual(bartag.forms("Drop [17.1]", "17.1", "[{bar}]"), {"Drop", "Drop [17.1]", "Drop [17.1] (17.1)"})
        self.assertNotIn("Drop - 17.1", bartag.forms("Drop", "17.1", "/ {bar}"))  # (a dash of yours is never The Crate's)

    def test_your_own_style_refuses_control_characters_and_counts_like_the_page(self):
        for bad in ("[{bar}]\x00", "\t{bar}", "{bar}\u2028", "\x85{bar}"):
            self.assertIsNone(bartag.custom(bad), repr(bad))
        self.assertEqual(bartag.custom("\U0001f525" * 11 + "{bar}"), "\U0001f525" * 11 + "{bar}")  # (16 letters)
        self.assertIsNone(bartag.custom("\U0001f525" * 12 + "{bar}"))


class Unchanged(unittest.TestCase):
    """With the default style every name The Crate gives or knows is the same, byte for byte, as before the style
    could be picked (origin/main's smartedit.shown, forms and labels), names of yours with slashes, dashes,
    numbers or their own (17.1) included: nothing on a deck is renamed or moved at the next run."""
    NAMES = ["Drop", "", "Drop (17.1)", "Drop (12.1)", "Intro - 2.1", "A/B 17.1", "Vox / 3.1", "Mix 2 (1.1) (17.1)",
             "Drop(17.1)", "Drop  (17.1)", "Drop (17.1) edit", "Drop - 17.1", "Drop / 17.1", "17.1", "(17.1)"]

    @staticmethod
    def old_forms(nm, at):
        out = {nm}
        if at:
            out.add(nm[:-len(f" ({at})")] if nm.endswith(f" ({at})") else f"{nm} ({at})")
        return out

    def test_names_given(self):
        for nm in self.NAMES:
            for fmt in (None, "({bar})"):
                self.assertEqual(bartag.tag(nm, "17.1", fmt), f"{nm} (17.1)", nm)

    def test_names_known(self):
        for nm in self.NAMES:
            for at in ("17.1", "2.1", ""):
                for fmt in (None, "({bar})"):
                    self.assertEqual(bartag.forms(nm, at, fmt), self.old_forms(nm, at), (nm, at))

    def test_shown_and_labels(self):
        import re
        song = {"points": [{"s": 0.25, "label": "Intro"}, {"s": 32.25, "label": "Drop"}], "bar": 2.0, "down": 0.25,
                "bars": True, "look": {"Drop": {"name": "Big - 2.1"}}}
        p = song["points"][1]
        self.assertEqual(smartedit.shown(song, p), "Big - 2.1 (17.1)")
        self.assertEqual(smartedit.shown({**song, "barfmt": "({bar})"}, p), "Big - 2.1 (17.1)")
        for nm in self.NAMES:
            self.assertEqual(bartag.unbar(nm), re.sub(r" \(\d+\.\d+\)$", "", nm), nm)


class SmartCueNames(unittest.TestCase):
    SONG = {"points": [{"s": 0.25, "label": "Intro"}, {"s": 32.25, "label": "Drop"}], "bar": 2.0, "down": 0.25, "bars": True}

    def test_a_song_keeps_the_style_it_was_cued_with(self):
        p = self.SONG["points"][1]
        self.assertEqual(smartedit.shown(self.SONG, p), "Drop (17.1)")  # (cued before the pick: as named then)
        self.assertEqual(smartedit.shown({**self.SONG, "barfmt": "/ {bar}"}, p), "Drop / 17.1")
        self.assertEqual(smartedit.shown({**self.SONG, "bars": False, "barfmt": "/ {bar}"}, p), "Drop")

    def test_a_deck_cue_in_its_own_style_is_known(self):
        song = {**self.SONG, "barfmt": "- {bar}"}
        self.assertEqual(smartedit.forms(song, 32.25, "Drop"), {"Drop", "Drop (17.1)", "Drop - 17.1"})
        self.assertIn("Drop", smartedit.labels(song, {"label": "Intro", "was": [[32.25, "Drop - 17.1"]]}))
        self.assertIn("Drop / 17.1", smartedit.labels(song, {"label": "Intro", "was": [[32.25, "Drop / 17.1"]]}))

    def test_worked_out_again_its_names_are_the_same(self):
        import smartcues
        have = {**self.SONG, "barfmt": "/ {bar}", "done": True, "points": [{**p, "id": str(i)} for i, p in enumerate(self.SONG["points"])]}
        got = {"points": [dict(p) for p in self.SONG["points"]], "bar": 2.0, "down": 0.25, "lead": 0}
        out = smartcues.remap(have, got)
        self.assertFalse([p for p in out["points"] if p.get("was")])  # (nothing to rename: its style stays)


class Setting(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_default_is_today_s_parentheses(self):
        o = dj.options(self.dir)
        self.assertEqual((o["barStyle"], o["barCustom"], o["smartBars"]), ("paren", "", True))
        self.assertEqual(bartag.chosen(self.dir), "({bar})")

    def test_a_style_is_saved_and_read(self):
        self.assertIsNone(dj.set_options(self.dir, {"barStyle": "slash"}))
        self.assertEqual(dj.options(self.dir)["barStyle"], "slash")
        self.assertEqual(bartag.chosen(self.dir), "/ {bar}")
        self.assertIsNone(dj.set_options(self.dir, {"barStyle": "custom", "barCustom": "[{bar}]"}))
        self.assertEqual(bartag.chosen(self.dir), "[{bar}]")

    def test_a_wrong_one_is_said_and_nothing_changes(self):
        self.assertEqual(dj.set_options(self.dir, {"barStyle": "curly"}), "That isn't one of the options.")
        self.assertEqual(dj.set_options(self.dir, {"barStyle": "custom", "barCustom": "[bar]"}),
                         "That isn't one of the options.")
        self.assertIn("{bar}", dj.set_options(self.dir, {"barCustom": "nope"}))
        self.assertFalse(os.path.exists(os.path.join(self.dir, dj.OPTS)))

    def test_the_options_endpoint_takes_it(self):
        app = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        at = app.index('if path == "/api/dj/options":')
        self.assertIn("dj.set_options(", app[at:at + 600])


class Stamp(unittest.TestCase):
    """Changing the style renames nothing: songs cued before keep theirs, new ones take the pick."""

    def test_songs_cued_before_keep_their_style(self):
        src = open(os.path.join(HERE, "cues.py"), encoding="utf-8").read()
        part = src[src.index("    def stamp(data):"):src.index("    stamp(data)\n")]
        import smartcues
        ns = {"bartag": bartag, "smartcues": smartcues}
        exec("def make(barfmt):\n" + part + "    return stamp\n", ns)
        stamp = ns["make"]("/ {bar}")
        data = {"songs": {"old.mp3": {"v": 1}}}
        stamp(data)
        self.assertEqual(data["songs"]["old.mp3"]["barfmt"], "({bar})")
        data["songs"]["new.mp3"] = {"v": 1}
        stamp(data)
        self.assertEqual(data["songs"]["new.mp3"]["barfmt"], "/ {bar}")
        self.assertEqual(data["songs"]["old.mp3"]["barfmt"], "({bar})")
        data["songs"]["cued.mp3"] = {"v": 1, "done": True}  # (on a deck already, named (17.1) then)
        stamp(data)
        self.assertEqual(data["songs"]["cued.mp3"]["barfmt"], "({bar})")
        import smartcues
        self.assertIn("barfmt", smartcues.KEEP)  # (worked out again: the style stays)


def cue_js(expr, options=None):
    part = JS[JS.index("  const per = g =>"):JS.index("  const now =")]
    code = "let S = %s;\n%s\nconsole.log(JSON.stringify(%s));" % (json.dumps({"options": options} if options else None), part, expr)
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "needs node")
class PageHelpers(unittest.TestCase):
    """cueeditor.js writes and reads the bar as bartag.py does."""
    NAMES = ["Drop (17.1)", "Drop / 17.1", "Drop - 17.1", "Drop 17.1", "Drop [17.1]", "A/B 17.1", "Drop (17.1) edit",
             "(9.1)", "Big drop", ""]

    def test_same_as_python_in_every_style(self):
        for style, own in (("paren", ""), ("slash", ""), ("dash", ""), ("space", ""), ("custom", "[{bar}]")):
            o = {"barStyle": style, "barCustom": own}
            tpl = bartag.template(style, own)
            got = cue_js("[barTpl(), %s.map(n => splitBar(n)), %s.map(n => addBar(n, '25.1'))]" % (
                json.dumps(self.NAMES), json.dumps(self.NAMES)), o)
            self.assertEqual(got[0], tpl)
            self.assertEqual([tuple(x) for x in got[1]], [bartag.split(n, tpl) for n in self.NAMES], style)
            self.assertEqual(got[2], [bartag.add(n, "25.1", tpl) for n in self.NAMES], style)

    def test_custom_check_matches(self):
        vals = ["  [ {bar} ] ", "[bar]", "{bar}{bar}", "{x} {bar}", "x" * 20 + "{bar}"]
        self.assertEqual(cue_js("%s.map(barCustom)" % json.dumps(vals)), [bartag.custom(v) for v in vals])

    def test_a_moved_cue_keeps_its_style_and_the_rest_of_its_name(self):
        g = json.dumps({"bpm": 128, "t0": 0.2, "b0": 1})
        got = cue_js("[renumber({name: 'Drop - 17.1', s: 0.2 + 24 * 1.875}, G).name,"
                     " renumber({name: 'Drop (17.1)', s: 0.2 + 24 * 1.875}, G).name,"
                     " renumber({name: 'Drop (17.1)', s: 0.2 + 16 * 1.875}, G).name,"
                     " renumber({name: 'Mix 2 (1.1) (17.1)', s: 0.2 + 24 * 1.875}, G).name,"
                     " renumber({name: 'Vox / 17.1', s: 0.2 + 24 * 1.875}, G).name,"
                     " withBar('Build', 0.2 + 16 * 1.875, G)]".replace("G", g), {"barStyle": "dash"})
        self.assertEqual(got, ["Drop - 25.1", "Drop (25.1)", "Drop (17.1)", "Mix 2 (1.1) (25.1)", "Vox / 17.1",
                               "Build - 17.1"])  # (a slash of yours, not the picked style: left as you named it)

    def test_custom_check_matches_for_odd_letters(self):
        vals = ["[{bar}]\x00", "\t{bar}", "{bar}\u2028", "\x85{bar}", "\U0001f525" * 11 + "{bar}",
                "\U0001f525" * 12 + "{bar}", "a\u00a0{bar}"]
        self.assertEqual(cue_js("%s.map(barCustom)" % json.dumps(vals)), [bartag.custom(v) for v in vals])

    def test_odd_names_split_the_same(self):
        names = ["Dr\rop (17.1)", "Drop (17.1)\n", "Drop (\u0661\u0667.\u0661)", "x\n- 3.1", "\u00a0(2.1)"]
        got = cue_js("%s.map(n => splitBar(n))" % json.dumps(names))
        self.assertEqual([tuple(x) for x in got], [bartag.split(n) for n in names])


@unittest.skipUnless(NODE, "needs node")
class AddBarItem(unittest.TestCase):
    """Right-click a cue: Add bar (25.1) puts its bar on its name; Update bar when the name has another; hidden when
    it's right. Saved as your rename (no ✦), with Undo."""
    G = {"bpm": 120, "t0": 0.25, "b0": 1}  # a bar: 2 s, bar 1 at 0.25

    def run_js(self, body, options=None):
        part = JS[JS.index("  const per = g =>"):JS.index("  const tint =")] + \
            JS[JS.index("  const FULL ="):JS.index("  let menu = null;")] + \
            JS[JS.index("  const snapshot = D =>"):JS.index("  // One save at a time per deck")]
        code = """
let S = %s, quant = true; const LET = 'ABCDEFGH', HEX = {}, NEW_CODE = 22, saved = [], said = [];
const $ = () => null; function drawPads() {} function drawTools() {} function save(D) { saved.push(D.pads.map(c => c && { ...c })); }
function say(D, t) { said.push(t); } const askFirst = () => Promise.resolve(true);
%s
const pad = (s, name, smart) => ({ s, name, code: 38, color: '#e0641b', ...(smart ? { smart: true } : {}) });
const D = { song: { file: 'a.mp3' }, ready: true, grid: %s, mem: [], undo: [], sel: 0,
  pads: [pad(48.25, 'Drop', true), pad(42.25, 'Build-up 1 (17.1)'), pad(60.25, 'Drop 2 (31.1)'), pad(0.1, 'Start'), null, null, null, null] };
(async () => { %s })();
""" % (json.dumps({"options": options} if options else None), part, json.dumps(self.G), body)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_labels_add_update_hidden_and_none_before_bar_1(self):
        out = self.run_js("console.log(JSON.stringify(D.pads.slice(0, 4).map(c => barItem(D, c))));")
        self.assertEqual(out, ["Add bar (25.1)", "Update bar (22.1)", None, None])

    def test_add_saves_it_as_your_rename_and_undo_puts_it_back(self):
        out = self.run_js("""tagBar(D, 0); tagBar(D, 1); const after = [D.pads[0], D.pads[1].name, said, saved.length];
undo(D); undo(D); console.log(JSON.stringify([after, D.pads[0].name, D.pads[1].name]));""")
        after, n0, n1 = out
        self.assertEqual(after[0], {"s": 48.25, "name": "Drop (25.1)", "code": 38, "color": "#e0641b"})  # (no ✦: yours now)
        self.assertEqual(after[1], "Build-up 1 (22.1)")  # (replaced, never a second one)
        self.assertEqual(after[2], ['✓ A is now "Drop (25.1)".', '✓ B is now "Build-up 1 (22.1)".'])
        self.assertEqual(after[3], 2)  # the same save as every edit: rekordbox, the USB and the Prime 4 get it
        self.assertEqual([n0, n1], ["Drop", "Build-up 1 (17.1)"])

    def test_it_uses_the_picked_style(self):
        out = self.run_js("tagBar(D, 0); tagBar(D, 1); console.log(JSON.stringify([D.pads[0].name, D.pads[1].name, barItem(D, D.pads[1])]));",
                          {"barStyle": "custom", "barCustom": "[{bar}]"})
        self.assertEqual(out, ["Drop [25.1]", "Build-up 1 (22.1)", None])  # (Update keeps the style it has)

    def test_the_menu_has_it_next_to_move_to_bar(self):
        menu = JS[JS.index("  function cueMenu("):JS.index("  function cueAt(")]
        self.assertIn("...(tagIt ? [item(tagIt, () => { closeMenu(true); tagBar(D, i); })] : [])", menu)  # (item: still())
        self.assertLess(menu.index("Move to bar…"), menu.index("...(tagIt ?"))
        self.assertLess(menu.index("...(tagIt ?"), menu.index("item('Rename'"))


if __name__ == "__main__":
    unittest.main()
