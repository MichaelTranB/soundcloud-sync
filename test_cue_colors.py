"""A cue named after a part has the part's colour, whatever pad it sits on (cues.tint): 1.1 Bars green, Build-up
yellow, Drop red, Breakdown blue, Outro purple. A deck gives a cue without one its pad's own colour, and its own form
of rekordbox's; those are nobody's pick. A colour you picked, a cue's place, name and pad: never touched.
Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cue_colors

Libraries are in memory (test_smartcues.Fake) and temp folders: nothing of yours is read or written."""
import json, os, tempfile, unittest
from unittest import mock

import bartag, cues, smartcues, smartedit
from test_smartcues import Fake, fake_apply

REL = "song.wav"
GREEN, YELLOW, RED, BLUE, PURPLE, CYAN, PINK = "#28e214", "#c3af04", "#e62828", "#305aff", "#b432ff", "#00e0ff", "#ff127b"


class Names(unittest.TestCase):
    def test_the_colour_follows_the_name(self):
        for nm, want in {"1.1 Bars": GREEN, "1.1Bars": GREEN, "Intro (9.1)": CYAN, "Build-up 1 (19.1)": YELLOW,
                         "Drop 2": RED, "Drop 1 Hit (83.1)": PINK, "Breakdown 1 (35.1)": BLUE, "Outro (89.1)": PURPLE,
                         "Outro/ 73.1": PURPLE, "Drop - 25.1": RED, "Vocal drop": None, "drop": None, "Drop it": None,
                         "Drops 2": None, "(25.1)": None, "": None, None: None, "11 Bars": None}.items():
            self.assertEqual(smartedit.part_color(nm), want, nm)

    def test_in_the_bars_own_style(self):
        tpl = bartag.STYLES["space"]
        self.assertEqual(smartedit.part_color("Drop 1 25.1", None, (), tpl), RED)
        self.assertEqual(smartedit.part_color("1.1 Bars", None, (), tpl), GREEN)
        self.assertIsNone(smartedit.part_color("Drop 1 25.1"))

    def test_under_your_phrase_names(self):
        look = {"Drop": {"name": "Main", "color": "#00ff00"}}
        self.assertEqual(smartedit.part_color("Main 2 (25.1)", look), "#00ff00")
        self.assertEqual(smartedit.part_color("Drop 2 (25.1)", look), "#00ff00")
        self.assertEqual(smartedit.part_color("Main 2 (25.1)", None, [look]), RED)  # (an earlier look's name)


class Tint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.src, self.usb = os.path.join(self.dir, "lib"), os.path.join(self.dir, "STICK")
        os.makedirs(self.src), os.makedirs(self.usb)
        open(os.path.join(self.src, REL), "wb").close()
        self.places = [Fake("mac", "mac", {REL: {}}), Fake("usbdb@STICK", "usbdb", {REL: {}}),
                       Fake("engine@STICK", "engine", {REL: {}})]
        self.places[0].file = os.path.join(self.dir, "master.db")
        self.old = cues.gather, cues.apply
        cues.apply = fake_apply
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (self.places, [], [])

    def tearDown(self):
        cues.gather, cues.apply = self.old
        self.tmp.cleanup()

    def held(self, i=0):
        return self.places[i].have[REL]["cues"]

    def seed(self, truth, song=None):
        """The song's cues as an earlier run left them, in every library and the shared cues."""
        for p in self.places:  # (each in its own form: rekordbox its nearest colour, Engine none for its pad's own)
            p.have[REL]["cues"] = {k: c for k, v in truth.items() if (c := cues.project(p.kind, k, v, REL))}
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {REL: {
            "truth": truth, **{p.name: {k: dict(v) for k, v in self.held(i).items()}
                               for i, p in enumerate(self.places)}}}})
        if song:
            smartcues.save(self.dir, {"songs": {REL: song}, "since": 0, "bars": True})

    def sync(self, asked=True):
        """asked: as in a song he asked to redo, whose cues may all take their colours (tint_free)."""
        with mock.patch.object(cues, "tint_free", (lambda *a: None) if asked else cues.tint_free):
            return cues.sync(self.dir, self.src, self.usb, rels=[REL], is_open=lambda: False, keep=True)

    def file(self, f):
        return cues.load(os.path.join(self.dir, f), None)

    def truth(self):
        return self.file("cues-state.json")["tracks"][REL]["truth"]

    def colors(self, i=0):
        return {k[4:]: v.get("color") for k, v in self.held(i).items() if k.startswith("hot:")}

    def test_a_decks_own_colour_becomes_the_parts_everywhere(self):
        """The pads as decks left them: the pad's own colour, none, and Engine's form of the Outro's purple."""
        was = {"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]},
               "hot:B": {"ms": 9000, "name": "Build-up 1 (5.1)", "color": cues.ENGINE_DEFAULT[1]},
               "hot:C": {"ms": 18000, "name": "Drop 1 (9.1)"},
               "hot:D": {"ms": 27000, "name": "Breakdown 1 (13.1)", "color": cues.DECK_DEFAULT[3]},
               "hot:G": {"ms": 36000, "name": "Outro (17.1)", "color": "#c45fff"}}
        self.seed(was)
        self.sync()
        want = {"A": GREEN, "B": YELLOW, "C": RED, "D": BLUE, "G": PURPLE}
        for i in range(3):
            self.assertEqual(self.colors(i), want, self.places[i].name)
            self.assertEqual({k: (v["ms"], v["name"]) for k, v in self.held(i).items()},
                             {k: (v["ms"], v["name"]) for k, v in was.items()})  # (never moved or renamed)
        self.assertEqual({k: v["color"] for k, v in self.truth().items()}, {f"hot:{k}": c for k, c in want.items()})

    def test_a_second_run_writes_nothing(self):
        self.seed({"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]}})
        self.sync()
        n, had = len(self.file("cues-history.json")), json.dumps([p.have for p in self.places])
        self.sync()
        self.assertEqual(len(self.file("cues-history.json")), n)
        self.assertEqual(json.dumps([p.have for p in self.places]), had)

    def test_a_deck_giving_it_back_its_pad_colour_changes_nothing(self):
        """A stick away since, or a deck's save: the pad's colour again. The part's, on the next run at the latest."""
        self.seed({"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]}})
        self.sync()
        self.held(2)["hot:A"]["color"] = cues.ENGINE_DEFAULT[0]
        self.sync(), self.sync()
        self.assertEqual([self.colors(i)["A"] for i in range(3)], [GREEN] * 3)

    def test_a_sync_by_itself_leaves_your_cues_as_they_are(self):
        """Your "1.1Bars" in its pad's colour, a part you marked and named: only a redo or your click colours them."""
        was = {"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]},
               "hot:B": {"ms": 9000, "name": "Drop 1 (5.1)"}, "hot:G": {"ms": 36000, "name": "Outro (17.1)", "color": "#c45fff"}}
        self.seed(was)
        self.sync(asked=False)
        self.assertEqual(self.truth(), was)
        self.assertIsNone(self.file("cues-history.json"))

    def test_yours_stay(self):
        """A colour you picked, another name, a memory cue and a cue with no name: as they are."""
        was = {"hot:A": {"ms": 48, "name": "1.1Bars", "color": "#ff293d"},
               "hot:B": {"ms": 9000, "name": "Drop 1 (5.1)", "color": BLUE},
               "hot:C": {"ms": 18000, "name": "Vocal drop", "color": cues.DECK_DEFAULT[2]},
               "hot:D": {"ms": 27000, "color": cues.DECK_DEFAULT[3]},
               "mem:36000": {"ms": 36000, "name": "Outro (17.1)"}}
        self.seed(was)
        self.sync()
        self.assertEqual(self.truth(), was)
        self.assertIsNone(self.file("cues-history.json"))

    def test_a_colour_you_take_off_or_change_after_stays_so(self):
        self.seed({"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]},
                   "hot:B": {"ms": 9000, "name": "Drop 1 (5.1)"}})
        self.sync()
        self.held()["hot:A"].pop("color")  # (in rekordbox)
        self.held()["hot:B"]["color"] = BLUE
        self.sync(), self.sync()
        for i in range(3):
            self.assertEqual(self.colors(i), {"A": None, "B": BLUE}, self.places[i].name)

    def test_undo_puts_the_colours_back_and_they_stay(self):
        self.seed({"hot:A": {"ms": 48, "name": "1.1Bars", "color": cues.DECK_DEFAULT[0]},
                   "hot:B": {"ms": 9000, "name": "Drop 1 (5.1)", "color": "#00a8a9"}})
        self.sync()
        self.assertEqual(self.colors()["A"], GREEN)
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False)
        self.assertEqual([self.colors(i)["A"] for i in range(3)], [YELLOW, YELLOW, None])  # (as they were)
        self.sync()
        self.assertEqual(self.truth()["hot:A"]["color"], cues.DECK_DEFAULT[0])
        self.assertEqual([self.colors(i)["A"] for i in range(3)], [YELLOW, YELLOW, None])

    def outro(self, **p):
        song = {"points": [{"id": "0", "s": 36.0, "label": "Outro", **p}], "put": ["0"], "done": ["mac", "usbdb@STICK"],
                "bars": True, "bar": 2.0, "down": 0.0, "lead": 0, "v": smartedit.VERSION}
        self.seed({"hot:G": {"ms": 36000, "name": "Outro (19.1)", "color": "#c45fff"}}, song)
        return song

    def test_the_crates_own_in_a_decks_form_is_not_recoloured_by_you(self):
        """The Outro a deck saved in its own purple is still The Crate's (it was taken for your colour and kept)."""
        song = self.outro()
        self.assertEqual(cues.smart_lock(REL, song, self.places, self.truth()), set())
        self.sync(asked=False)  # (The Crate's own: put right by any sync)
        self.assertEqual([self.colors(i)["G"] for i in range(3)], [PURPLE] * 3)

    def test_undo_stands_for_the_crates_own_too(self):
        self.outro()
        self.sync()
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False)
        self.sync()
        self.assertEqual(self.truth()["hot:G"]["color"], "#c45fff")
        self.assertEqual(self.colors()["G"], cues.project("mac", "hot:G", self.truth()["hot:G"], REL)["color"])


if __name__ == "__main__":
    unittest.main()
