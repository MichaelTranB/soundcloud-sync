"""Fill in from my drops (droplayout.py): you set Drop 1 on D and Drop 2 on H, the rest is counted back from them. Your
drops never move, to the millisecond, in any library. Libraries are in memory, songs invented.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_drop_layout"""
import copy, json, os, struct, unittest

import cues, droplayout, smartcues, smartedit, test_yourwork
from droplayout import Grid
from test_cue_redo import BAR, DOWN, at
from test_smartcues import Fake

SONG, PAD = test_yourwork.SONG, "hot:%s"
YELLOW, RED, BLUE, GREEN, INTRO = "#c3af04", "#e62828", "#305aff", "#28e214", "#00e0ff"
CRATES = [{"s": at(b), "label": l} for b, l in ((1, "Intro"), (9, "Build-up"), (17, "Drop"), (33, "Breakdown"),
                                                (49, "Build-up"), (57, "Drop"), (73, "Outro"))]


def ms(bar, late=0):
    return int(at(bar) * 1000) + late


def beats(first=0.0, bpm=128.0, n=600, down=1):
    return [(int((DOWN + first + i * 60 / bpm) * 1000), (i - (down - 1)) % 4 + 1) for i in range(n)]


class Song(unittest.TestCase):
    """song(): what the layout changes on one song."""

    def fill(self, hot, crates=(), grid=None, **k):
        got = droplayout.song({PAD % p: v for p, v in hot.items()}, {PAD % p for p in crates},
                              Grid(beats()) if grid is None else grid, look=None, tpl=None, **k)
        return got, {p[4:]: v and (v["ms"], v["name"], v["color"]) for p, v in got["fix"].items()}

    def test_the_layout(self):
        got, fix = self.fill({"D": {"ms": ms(33)}, "H": {"ms": ms(81)}})
        self.assertEqual(fix, {
            "A": (ms(1), "32 before Drop 1 (1.1)", GREEN), "B": (ms(17), "Intro (17.1)", INTRO),
            "C": (ms(25), "Buildup (25.1)", YELLOW), "D": (ms(33), "Drop 1 (33.1)", RED),
            "E": (ms(49), "32 before Drop 2 (49.1)", GREEN), "F": (ms(65), "Breakdown (65.1)", BLUE),
            "G": (ms(73), "Buildup (73.1)", YELLOW), "H": (ms(81), "Drop 2 (81.1)", RED)})
        self.assertEqual((got["why"], got["notes"]), ("", []))

    def test_no_room_leaves_the_pad_empty_and_the_crates_old_cue_goes(self):
        _, fix = self.fill({"A": {"ms": ms(1), "name": "Intro (1.1)"}, "D": {"ms": ms(25)}, "H": {"ms": ms(41)}}, "A")
        self.assertEqual({p for p, v in fix.items() if v is None}, {"A"})  # (before bar 1)
        self.assertNotIn("E", fix)
        self.assertNotIn("F", fix)  # (on Drop 1)
        self.assertEqual(fix["G"][0], ms(33))

    def test_a_pad_of_yours_stays_and_only_gets_its_name_bar_and_colour(self):
        got, fix = self.fill({"A": {"ms": ms(9)}, "C": {"ms": ms(25), "name": "my rise"}, "D": {"ms": ms(33)}})
        self.assertEqual(fix["A"], (ms(9), "24 before Drop 1 (9.1)", GREEN))
        self.assertEqual(fix["C"], (ms(25), "my rise (25.1)", YELLOW))
        self.assertIn("A is yours, 24 bars before, not 32", got["notes"])

    def test_a_typed_name_with_a_bar_stays_as_typed(self):
        _, fix = self.fill({"C": {"ms": ms(25), "name": "my rise (24.9)"}, "D": {"ms": ms(33), "name": "BIG DROP"}})
        self.assertEqual((fix["C"][1], fix["D"][1]), ("my rise (24.9)", "BIG DROP (33.1)"))

    def test_the_crates_old_names_go(self):
        _, fix = self.fill({"D": {"ms": ms(33), "name": "Build-up 2 (57.1)"}, "H": {"ms": ms(81), "name": "Drop (81.1)"}})
        self.assertEqual((fix["D"][1], fix["H"][1]), ("Drop 1 (33.1)", "Drop 2 (81.1)"))

    def test_only_one_drop_is_yours_the_other_half_is_left(self):
        hot = {"D": {"ms": ms(33)}, "F": {"ms": ms(49), "name": "x"}, "H": {"ms": ms(81), "name": "Outro (81.1)"}}
        got, fix = self.fill(hot, "FH")
        self.assertEqual(set(fix), set("ABCD"))
        self.assertIn("H isn't a drop you set: E to H left as they are", got["notes"])
        got, fix = self.fill({"D": {"ms": ms(33), "name": "Drop (33.1)"}, "H": {"ms": ms(81)}}, "D")
        self.assertEqual(set(fix), set("EFGH"))

    def test_neither_is_yours(self):
        got, fix = self.fill({"D": {"ms": ms(33)}, "H": {"ms": ms(81)}}, "DH")
        self.assertEqual((fix, got["why"]), ({}, "no drop of yours on D or H"))

    def test_your_own_layout_is_left_alone(self):
        got, fix = self.fill({"D": {"ms": ms(33), "name": "vocal"}, "H": {"ms": ms(81)}})
        self.assertEqual(fix, {})
        self.assertIn("vocal", got["why"])
        got, fix = self.fill({"B": {"ms": ms(20)}, "C": {"ms": ms(22)}, "D": {"ms": ms(33)}})
        self.assertEqual(fix, {})

    def test_off_the_bar_the_rest_is_counted_from_it(self):
        got, fix = self.fill({"D": {"ms": ms(33, 40)}})
        self.assertEqual({p: v[0] for p, v in fix.items()}, {p: ms(b, 40) for p, b in zip("ABCD", (1, 17, 25, 33))})
        self.assertIn("D at 33.1 +40 ms, not on a bar line", got["notes"])
        got, fix = self.fill({"D": {"ms": int((at(33) + 60 / 128) * 1000)}})
        self.assertEqual((fix["C"][1], fix["D"][1]), ("Buildup (25.2)", "Drop 1 (33.2)"))

    def test_no_grid(self):
        self.assertEqual(self.fill({"D": {"ms": ms(33)}}, grid=Grid([]))[0]["why"], "no beat grid in rekordbox")

    def test_bars_count_from_the_grids_first_downbeat(self):
        g = Grid(beats(down=3))
        self.assertEqual((g.at(2), g.at(6), g.on_bar(g.ms[6]), g.on_bar(g.ms[4])), ("1.1", "2.1", True, False))

    def test_the_grid_is_read_from_the_analysis_file(self):
        rows = beats(n=8)
        body = b"".join(struct.pack(">HHI", b, 12800, m) for m, b in rows)
        tag = b"PQTZ" + struct.pack(">II", 24, 24 + len(body)) + struct.pack(">III", 0, 0x80000, len(rows)) + body
        path = os.path.join(self.enterContext(__import__("tempfile").TemporaryDirectory()), "ANLZ0000.DAT")
        with open(path, "wb") as f:
            f.write(b"PMAI" + struct.pack(">II", 28, 28 + len(tag)) + b"\0" * 16 + tag)
        self.assertEqual(droplayout.beats_of(path), rows)
        self.assertEqual(droplayout.beats_of(path + "x"), [])

    def test_the_grid_your_drops_are_on_is_the_one_counted_on(self):
        usb, mac = Grid(beats(0.2)), Grid(beats())
        self.assertEqual(droplayout.pick({"usb": usb, "mac": mac}, [ms(33)]), (mac, True))
        self.assertEqual(droplayout.pick({"usb": mac, "mac": mac}, [ms(33)]), (mac, False))


class Four(test_yourwork.Base):
    """run(): on rekordbox, OneLibrary, the stick's own files and Engine."""

    def setUp(self):
        super().setUp()
        self.grid, write = Grid(beats()), cues.apply
        cues.apply = lambda places, usb, writes, *a: ({p.name for p in places if writes.get(p.name)} if cues.DRY
                                                      else write(places, usb, writes, *a))
        for name, to in (("grids", lambda places, rel: {"usb": self.grid, "mac": self.grid}),):
            self.addCleanup(setattr, droplayout, name, getattr(droplayout, name))
            setattr(droplayout, name, to)

    def crates(self):
        """A song with The Crate's own cues from before, on all of them."""
        smartcues.save(self.dir, {"songs": {SONG: {
            "points": [dict(p) for p in CRATES], "bar": round(BAR, 4), "lead": 0, "down": DOWN,
            "v": smartcues.VERSION, "size": 0, "rb": False}}, "since": 0})
        self.new = [dict(p) for p in CRATES]
        self.rels = [SONG]
        self.places = [Fake(n, k, {SONG: {}}) for n, k in (("mac", "mac"), ("engine@X", "engine"), ("usbdb@X", "usbdb"),
                                                           ("usbanlz@X", "usbanlz"))]
        self.places[0].file = os.path.join(self.dir, "master.db")
        self.sync(self.places)
        self.assertEqual([len(p.cues(SONG)) for p in self.places], [7] * 4)
        self.age()

    def set(self, i=3, **pads):
        """You set these pads there in rekordbox."""
        self.now(self.places[i])
        for p, v in pads.items():
            self.places[i].have[SONG]["cues"].update({PAD % p: v}) if v else self.places[i].have[SONG]["cues"].pop(PAD % p, None)

    def ask(self):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (self.places, [], [])
        return dict(dir=self.dir, src=self.src, usb="", rels=self.rels)

    def go(self):
        return droplayout.run(**self.ask(), is_open=lambda: False, deck_open=lambda: False)

    def now_on(self):
        return copy.deepcopy({p.name: p.cues(SONG) for p in self.places})

    def spots(self, place):
        return {k[4:]: v["ms"] for k, v in place.cues(SONG).items() if v}

    WANT = {"A": ms(5), "B": ms(21), "C": ms(29), "D": ms(37), "E": ms(53), "F": ms(69), "G": ms(77), "H": ms(85)}

    def test_filled_everywhere_and_your_drops_never_move(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        said, ok, got = self.go()
        self.assertEqual((said, ok), ("Cues filled in on 1 song", True), got)
        for p in self.places:
            self.assertEqual(self.spots(p), self.WANT, p.name)
            self.assertEqual({k[4:]: v["name"] for k, v in p.cues(SONG).items()}, {
                "A": "32 before Drop 1 (5.1)", "B": "Intro (21.1)", "C": "Buildup (29.1)", "D": "Drop 1 (37.1)",
                "E": "32 before Drop 2 (53.1)", "F": "Breakdown (69.1)", "G": "Buildup (77.1)", "H": "Drop 2 (85.1)"})

    def test_a_second_run_changes_nothing_and_adds_no_run(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        self.go()
        was, runs = self.now_on(), cues.load(os.path.join(self.dir, "cues-history.json"), [])
        self.age()
        said, ok, got = self.go()
        self.assertEqual((said, ok, got[SONG]["why"], self.now_on()), ("Nothing to fill in.", True, "", was))
        self.assertEqual(cues.load(os.path.join(self.dir, "cues-history.json"), []), runs)

    def test_undo_puts_back_exactly_what_was_there(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        self.ask()
        self.sync(self.places, smart="off")  # (your drops everywhere, as any update does)
        self.age()
        was = self.now_on()
        self.go()
        self.assertNotEqual(self.now_on(), was)
        self.assertTrue(droplayout.last(self.dir))
        cues.undo(self.dir, self.src, "", is_open=lambda: False, at=droplayout.last(self.dir))
        self.assertEqual(self.now_on(), was)
        self.assertEqual(droplayout.last(self.dir), "")

    def test_an_old_auto_cue_after_the_new_drop_shuffles_nothing(self):
        self.crates()  # (its Drop on C is at bar 17, its Breakdown on D at 33)
        self.set(D={"ms": ms(9)})
        self.go()
        for p in self.places:
            got = self.spots(p)
            self.assertEqual((got.get("A"), got.get("B"), got["C"], got["D"]), (None, None, ms(1), ms(9)), p.name)
            self.assertEqual({k: got.get(k) for k in "EFGH"}, {"E": ms(49), "F": ms(57), "G": ms(73), "H": None})

    def test_a_grid_you_moved_in_the_same_session(self):
        self.crates()
        self.grid = Grid(beats(0.1))
        late = ms(37, 100)
        self.set(D={"ms": late})
        self.go()
        for p in self.places:
            got = self.spots(p)
            self.assertEqual(got["D"], late)
            for k, bar in (("A", 5), ("B", 21), ("C", 29)):
                self.assertLessEqual(abs(got[k] - ms(bar, 100)), 1, (p.name, k))

    def test_a_drop_already_taken_in_before_your_changes_were_kept(self):
        """Dec 26: your D had reached every library with an older version, no mark said it was yours, and the update
        before the fill put The Crate's old cue back over it."""
        self.crates()
        self.set(D={"ms": ms(17), "name": "Drop 1 (17.1)", "color": "#ff0000"}, C={"ms": ms(9)})
        self.sync(self.places, smart="off")
        data = smartcues.load(self.dir)
        data.pop("pads", None), data.pop("yours", None)
        data["songs"][SONG].pop("touched", None)
        data["songs"][SONG]["gone"] = [[at(17), "Drop 1"], [at(17), "Drop 1 (17.1)"]]
        smartcues.save(self.dir, data)
        path = os.path.join(self.dir, "cues-history.json")
        hist = cues.load(path, [])
        hist[-1]["changes"] = [c for c in hist[-1]["changes"] if c["place"] == "engine@X"]
        cues.save(path, hist)
        self.age()
        self.assertEqual(droplayout.claim(self.dir, [SONG]), {SONG})
        self.go()
        self.assertEqual([self.spots(p).get("D") for p in self.places], [ms(17)] * 4)

    def test_a_song_you_set_nothing_in_is_left_alone(self):
        self.crates()
        was = self.now_on()
        said, ok, got = self.go()
        self.assertEqual((said, got[SONG]["why"], self.now_on()), ("Nothing to fill in.", "no drop of yours on D or H", was))

    def test_no_later_redo_changes_it(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        self.go()
        was = self.now_on()
        self.due()
        self.age()
        self.new = [{"s": at(3), "label": "Drop"}]
        self.sync(self.places)
        self.assertEqual(self.now_on(), was)

    def test_a_drop_you_move_later_takes_the_rest_along(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        self.go()
        self.age()
        self.set(D={"ms": ms(41), "name": "Drop 1 (37.1)"})
        self.go()
        for p in self.places:
            self.assertEqual({k: v for k, v in self.spots(p).items() if k in "ABCD"},
                             {"A": ms(9), "B": ms(25), "C": ms(33), "D": ms(41)}, p.name)
            self.assertEqual(p.cues(SONG)["hot:D"]["name"], "Drop 1 (41.1)")

    def test_plan_says_what_go_does_and_writes_nothing(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        was = self.now_on(), {f: open(os.path.join(self.dir, f), "rb").read() for f in os.listdir(self.dir) if f.endswith(".json")}
        plan = droplayout.plan(**self.ask())
        self.assertEqual((self.now_on(), {f: open(os.path.join(self.dir, f), "rb").read() for f in os.listdir(self.dir)
                                          if f.endswith(".json")}), was)
        self.assertEqual(json.dumps(plan, sort_keys=True), json.dumps(self.go()[2], sort_keys=True))

    def test_rekordbox_open_writes_nothing(self):
        self.crates()
        self.set(D={"ms": ms(37)})
        was = self.now_on()
        got = droplayout.run(**self.ask(), is_open=lambda: True, deck_open=lambda: False)
        self.assertEqual((got[1], self.now_on()), (False, was))

    def test_a_library_that_moved_a_drop_is_said(self):
        self.crates()
        self.set(D={"ms": ms(37)}, H={"ms": ms(85)})
        apply = cues.apply

        def bad(places, usb, writes, *a, **k):
            out = apply(places, usb, writes, *a, **k)
            self.places[2].have[SONG]["cues"]["hot:D"]["ms"] += 40
            return out
        cues.apply = bad
        said, ok, _ = self.go()
        self.assertFalse(ok)
        self.assertIn("moved", said)


if __name__ == "__main__":
    unittest.main()
