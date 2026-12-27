"""Fill in from my drops (droplayout.py): you set Drop 1 on D and Drop 2 on H, the rest is counted back from them. Your
drops never move, to the millisecond, in any library. Libraries are in memory, songs invented.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_drop_layout"""
import contextlib, copy, json, os, re, shutil, struct, subprocess, tempfile, time, unittest
from unittest import mock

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

    def test_the_grid_of_the_library_you_set_them_in_is_the_one_counted_on(self):
        usb, mac = Grid(beats(0.2)), Grid(beats())
        both = {"usb": usb, "mac": mac}
        self.assertEqual([droplayout.pick(both, by) for by in ("usb", "mac", "")], [usb, mac, usb])
        self.assertEqual(droplayout.pick({"usb": Grid([]), "mac": mac}, "usb"), mac)
        self.assertTrue(droplayout.apart(both))
        self.assertFalse(droplayout.apart({"usb": usb, "mac": Grid(beats(0.2))}))
        self.assertTrue(droplayout.apart({"usb": Grid(beats(bpm=128.2)), "mac": mac}))  # (it drifts along the song)
        self.assertTrue(droplayout.apart({"usb": Grid(beats(down=2)), "mac": mac}))  # (the same beats, another bar 1)

    def test_a_layout_of_your_own_is_left_alone_whatever_its_name(self):
        two = {"B": {"ms": ms(21)}, "C": {"ms": ms(29)}, "D": {"ms": ms(33)}}  # (12 and 4 bars before)
        self.assertIn("B, C", self.fill(two)[0]["why"])
        two["A"] = {"ms": ms(1)}  # (two of three)
        self.assertIn("B, C", self.fill(two)[0]["why"])
        half = {"D": {"ms": ms(33)}, "E": {"ms": ms(41)}, "F": {"ms": ms(45)}, "G": {"ms": ms(61)}, "H": {"ms": ms(67)}}
        self.assertIn("E, F, G", self.fill(half)[0]["why"])
        three = {"A": {"ms": ms(9)}, "B": {"ms": ms(17)}, "C": {"ms": ms(25)}, "D": {"ms": ms(33)}}
        self.assertEqual(self.fill(three)[0]["why"], "")  # (one of three: the layout, with a 24)


class Four(test_yourwork.Base):
    """run(): on rekordbox, OneLibrary, the stick's own files and Engine."""

    def setUp(self):
        super().setUp()
        self.grid, self.mac_grid, write = Grid(beats()), None, cues.apply
        cues.apply = lambda places, usb, writes, *a: ({p.name for p in places if writes.get(p.name)} if cues.DRY
                                                      else write(places, usb, writes, *a))
        for name, to in (("grids", lambda places, rel: {"usb": self.grid, "mac": self.mac_grid or self.grid}),):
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

    def two_grids(self, i):
        """The Crate analysed it with bar 1 elsewhere on the Mac; the drops set in library i. Runs twice, an ordinary
        update between, returns the plan's answer."""
        self.crates()
        self.grid, self.mac_grid = Grid(beats(0.6284)), Grid(beats())
        self.set(i, D={"ms": self.grid.ms[36 * 4] if i else ms(37)}, H={"ms": self.grid.ms[84 * 4] if i else ms(85)})
        plan = droplayout.plan(**self.ask())[SONG]
        self.assertEqual(self.go()[2][SONG]["fix"], plan["fix"])
        was = self.now_on()
        self.age()
        self.sync(self.places, smart="off")
        self.go()
        self.assertEqual(self.now_on(), was)
        self.assertTrue(plan["apart"])
        self.assertEqual(plan["notes"], [])
        return plan

    def test_another_grid_on_the_stick_counts_for_drops_set_there(self):
        self.two_grids(3)
        for p in self.places:
            self.assertEqual(self.spots(p), {k: self.grid.ms[(b - 1) * 4] for k, b in zip(
                "ABCDEFGH", (5, 21, 29, 37, 53, 69, 77, 85))}, p.name)
            self.assertEqual(p.cues(SONG)["hot:C"]["name"], "Buildup (29.1)")

    def test_the_sticks_grid_even_when_the_drops_sit_on_the_macs_bars(self):
        self.crates()
        self.grid, self.mac_grid = Grid(beats(0.6284)), Grid(beats())
        self.set(D={"ms": ms(37)})  # (off the stick's beat: said, never counted on the Mac's)
        got = self.go()[2][SONG]
        self.assertIn("not on a bar line", got["notes"][0])
        i, _ = self.grid.near(ms(37))
        self.assertEqual(self.places[0].cues(SONG)["hot:D"]["name"], f"Drop 1 ({self.grid.at(i)})")

    def test_the_macs_grid_for_drops_set_on_the_mac(self):
        self.two_grids(0)
        self.assertEqual([self.spots(p) for p in self.places], [self.WANT] * 4)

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


DEAD = 2 ** 22 + 7  # (no such process)
RAN = "2020-12-26 21:00:00"


class Auto(Four):
    """lay(): the layout as auto cues, for a song sure of its drops (smartcues.find's "lay")."""

    def crates(self):  # (from before the layout was picked)
        for f in ("cues-state.json", "cues-history.json", "smart-cues.json"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(self.dir, f))
        self.pick("parts")
        super().crates()
        self.pick("drops")

    def pick(self, layout):
        with open(os.path.join(self.dir, "dj-settings.json"), "w") as f:
            json.dump({"cueLayout": layout}, f)

    def note(self, sure=True, **found):
        """What find() left on the song: its drops, as sure as this."""
        data = smartcues.load(self.dir)
        song = data["songs"][SONG]
        song["found"] = {**{k: [v, sure] for k, v in found.items()}, "sure": sure}
        song["re"], song["rst"] = smartcues.VERSION, "x"
        if sure:
            song["lay"] = True
        smartcues.save(self.dir, data)
        return copy.deepcopy(song)

    def lay(self):
        a = self.ask()
        return droplayout.lay(a["dir"], a["src"], self.dir, is_open=lambda: False, deck_open=lambda: False,
                              backups=self.dir)

    def rec(self):
        return smartcues.load(self.dir)["songs"][SONG]

    def runs(self):
        return cues.load(os.path.join(self.dir, "cues-history.json"), [])

    def test_every_library_gets_exactly_the_layout(self):
        self.crates()
        self.note(D=at(37), H=at(85))
        self.assertEqual(self.lay(), "cues from the drops on 1 song")
        for p in self.places:
            self.assertEqual(self.spots(p), self.WANT, p.name)
            self.assertEqual(p.cues(SONG)["hot:H"]["name"], "Drop 2 (85.1)")
            self.assertEqual([p.cues(SONG)[PAD % x]["color"] for x in "ABCDF"], [GREEN, INTRO, YELLOW, RED, BLUE])
        self.assertNotIn("lay", self.rec())

    def test_no_room_leaves_the_pad_empty_and_the_old_cue_on_it_goes(self):
        self.crates()
        self.note(D=at(9), H=at(33))
        self.lay()
        for p in self.places:
            self.assertEqual(self.spots(p), {"C": ms(1), "D": ms(9), "F": ms(17), "G": ms(25), "H": ms(33)}, p.name)

    def test_one_drop_gets_a_to_d_only(self):
        self.crates()
        self.note(D=at(37))
        self.lay()
        for p in self.places:
            self.assertEqual(sorted(self.spots(p)), list("ABCD"), p.name)

    def test_not_sure_changes_nothing(self):
        self.crates()
        was, runs = self.now_on(), self.runs()
        self.note(sure=False, D=at(37), H=at(85))
        self.assertEqual((self.lay(), self.now_on(), self.runs()), ("", was, runs))

    def test_a_drop_off_the_grid_changes_nothing_and_is_listed(self):
        self.crates()
        was = self.now_on()
        self.note(D=at(37) + .1, H=at(85))
        self.assertEqual((self.lay(), self.now_on()), ("", was))
        self.assertEqual([x["f"] for x in droplayout.to_check(self.dir, smartcues.load(self.dir), [SONG])], [SONG])

    def test_the_drops_to_check_in_order_each_with_its_best_guess(self):
        self.pick("drops")
        one = {"D": [10.5, True, 25], "H": [70.5, False, 73], "sure": False}
        data = {"songs": {"sure.mp3": {"found": {**one, "sure": True}}, "h.mp3": {"found": one},
                          "d.mp3": {"found": {"D": [10.5, False, 25], "H": [70.5, True, 73], "sure": False}},
                          "none.mp3": {"found": {"sure": False}}, "off.mp3": {"found": one, "off": True},
                          "unread.mp3": {"found": {}}, "old.mp3": {"points": []}, "filled.mp3": {"found": one},
                          "four.mp3": {"found": one}, "three.mp3": {"found": one}, "nobar.mp3": {"found": {"D": [3.5, False, 0], "sure": False}}},
                droplayout.NOTE: {"filled.mp3": 1}}
        seen = {"four.mp3": [[1, "", ""]] * 4, "three.mp3": [[1, "", ""]] * 3}
        order = ["three.mp3", "none.mp3", "gone.mp3", "d.mp3", "h.mp3"] + sorted(set(data["songs"]) - {"three.mp3", "none.mp3", "d.mp3", "h.mp3"})
        got = droplayout.to_check(self.dir, data, order, seen)
        self.assertEqual([(x["f"], x["say"], x["s"]) for x in got], [
            ("three.mp3", "Drop 2 around bar 73?", 70.5), ("none.mp3", "Drop 1?", 0), ("d.mp3", "Drop 1 around bar 25?", 10.5),
            ("h.mp3", "Drop 2 around bar 73?", 70.5), ("nobar.mp3", "Drop 1?", 3.5), ("unread.mp3", "Drop 1?", 0)])
        self.pick("parts")  # (another layout: nothing to check)
        self.assertEqual(droplayout.to_check(self.dir, data, order, seen), [])

    def test_a_cue_of_yours_anywhere_keeps_the_song(self):
        for i in range(4):
            with self.subTest(place=i):
                self.crates()
                self.set(i, H={"ms": ms(41), "name": "Mine"})
                was = self.now_on()
                self.note(D=at(37), H=at(85))
                self.assertEqual((self.lay(), self.now_on()), ("", was))
                self.assertNotIn("lay", self.rec())

    def test_one_of_the_crates_you_moved_or_took_off_keeps_the_song(self):
        for pads in ({"C": {"ms": ms(18), "name": "Drop 1"}}, {"C": None}):
            with self.subTest(pads=pads):
                self.crates()
                self.set(1, **pads)
                was = self.now_on()
                self.note(D=at(37), H=at(85))
                self.assertEqual((self.lay(), self.now_on()), ("", was))

    def test_a_second_run_changes_nothing(self):
        self.crates()
        self.note(D=at(37), H=at(85))
        self.lay()
        was, runs = self.now_on(), self.runs()
        self.assertEqual(self.lay(), "")
        for how in ("off", "new"):
            self.age()
            self.sync(self.places, smart=how)
            self.assertEqual((self.now_on(), len(self.runs())), (was, len(runs)))
        self.note(D=at(37), H=at(85))  # (a redo that finds the same)
        self.lay()
        self.assertEqual(self.now_on(), was)

    def test_undo_puts_back_the_cues_and_the_songs_record(self):
        for how in ("all", "redo"):
            with self.subTest(how=how):
                self.crates()
                was, rec = self.now_on(), self.note(D=at(37), H=at(85))
                self.lay()
                self.assertNotEqual(self.now_on(), was)
                kw = {} if how == "all" else {"only": [SONG], "since": time.time() - 5}
                said = cues.undo(self.dir, self.src, "", is_open=lambda: False, **kw)
                self.assertEqual(self.now_on(), was, said)
                back = self.rec()
                self.assertEqual([p["s"] for p in back["points"]], [p["s"] for p in rec["points"]])
                self.assertFalse(back.get("lay") or smartedit.laid(back))
                self.age()
                self.sync(self.places, smart="new")
                self.assertEqual(self.now_on(), was)

    def test_a_stick_away_gets_them_on_its_pads_later(self):
        self.crates()
        self.note(D=at(37), H=at(85))
        stick, self.places = self.places[2:], self.places[:2]
        self.lay()
        self.places += stick
        self.age()
        self.sync(self.places, smart="new")
        for p in self.places:
            self.assertEqual(self.spots(p), self.WANT, p.name)

    def test_a_new_library_gets_them_on_their_pads(self):
        self.crates()
        self.note(D=at(9), H=at(33))
        self.lay()
        self.places.append(Fake("engine@Y", "engine", {SONG: {}}))
        self.age()
        self.sync(self.places, smart="new")
        self.assertEqual(self.spots(self.places[-1]), self.spots(self.places[0]))

    def test_your_own_drop_on_a_laid_song_moves_the_rest_with_the_button(self):
        self.crates()
        self.note(D=at(33), H=at(85))
        self.lay()
        self.age()
        self.set(D={"ms": ms(37)})
        self.go()
        for p in self.places:
            self.assertEqual({k: v for k, v in self.spots(p).items() if k in "ABCD"},
                             {k: v for k, v in self.WANT.items() if k in "ABCD"}, p.name)

    def test_your_start_cue_stays_and_the_rest_is_set(self):
        self.crates()
        for p in self.places:
            for k in list(p.have[SONG]["cues"]):
                p.have[SONG]["cues"].pop(k)
            p.have[SONG]["cues"]["hot:A"] = {"ms": ms(1), "name": "1.1 Bars"}
            p.have[SONG]["time"] = 0
        data = smartcues.load(self.dir)
        for k in ("done", "put", "placed"):
            data["songs"][SONG].pop(k, None)
        smartcues.save(self.dir, data)
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {}})
        self.sync(self.places, smart="off")
        self.age()
        self.note(D=at(37), H=at(85))
        self.lay()
        for p in self.places:
            self.assertEqual(self.spots(p), {**self.WANT, "A": ms(1)}, p.name)
            self.assertEqual(p.cues(SONG)["hot:A"]["name"].split(" (")[0], "1.1 Bars")

    def hears(self, sure=True, **found):
        """What working the song out says of its drops from now on (the parts as ever)."""
        heard = smartcues.points
        smartcues.points = lambda *a, **k: {**heard(*a, **k), "found": {
            **{d: [v, sure] for d, v in found.items()}, "sure": sure}}

    def test_a_redo_leaves_the_cues_to_the_layouts_own_run(self):
        for sure in (True, False):
            with self.subTest(sure=sure):
                self.crates()
                was = self.now_on()
                heard = smartcues.points
                self.hears(sure, D=at(37), H=at(85))
                data = smartcues.load(self.dir)
                data["songs"][SONG]["again"] = True
                smartcues.save(self.dir, data)
                self.sync(self.places)
                smartcues.points = heard
                self.assertEqual(self.now_on(), was)
                self.assertNotIn("again", self.rec())
                self.lay()
                self.assertEqual(self.now_on() == was, not sure)
                self.assertEqual(self.spots(self.places[3]) == self.WANT, sure)

    def test_a_new_song_gets_the_layout_or_nothing(self):
        for sure in (True, False):
            with self.subTest(sure=sure):
                self.crates()
                for f in ("cues-state.json", "cues-history.json", "smart-cues.json"):
                    os.remove(os.path.join(self.dir, f))
                self.places = [Fake(p.name, p.kind, {SONG: {}}) for p in self.places]
                self.places[0].file = os.path.join(self.dir, "master.db")
                heard = smartcues.points
                self.hears(sure, D=at(37), H=at(85))
                self.sync(self.places)
                self.assertEqual([p.cues(SONG) for p in self.places], [{}] * 4)
                self.lay()
                self.assertEqual([self.spots(p) for p in self.places], [self.WANT if sure else {}] * 4)
                self.age()
                was = self.now_on()
                self.sync(self.places)
                self.lay()
                self.assertEqual(self.now_on(), was)
                self.assertIs(self.rec().get("found", {}).get("sure", True), sure)
                if sure:
                    cues.undo(self.dir, self.src, "", is_open=lambda: False)
                    self.assertEqual([self.spots(p) for p in self.places], [{}] * 4)
                smartcues.points = heard

    def test_only_with_the_layout_picked_and_rekordbox_closed(self):
        self.crates()
        self.note(D=at(37), H=at(85))
        was, a = self.now_on(), self.ask()
        self.assertEqual(droplayout.lay(a["dir"], a["src"], self.dir, is_open=lambda: True,
                                        deck_open=lambda: False), "")
        self.pick("parts")
        self.assertEqual((self.lay(), self.now_on()), ("", was))


# (its own tests only, not Four's again)
for _n in [n for n in dir(Four) if n.startswith("test_") and n not in vars(Auto)]:
    setattr(Auto, _n, None)


class Button(unittest.TestCase):
    """Its line on the page, and what the page's app does with it."""

    def setUp(self):
        import app
        self.app, tmp = app, tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.started, self.sent, self.logged = tmp.name, [], [], []
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "apps_open", lambda: self.open),
                  mock.patch.object(app, "redo_songs", lambda b: list(b.get("files") or ()) or None),
                  mock.patch.object(app.dj, "log", lambda d, line, *a: self.logged.append(line)),
                  mock.patch.object(app.subprocess, "Popen", self.popen), mock.patch.object(app.threading, "Thread")):
            p.start()
            self.addCleanup(p.stop)
        self.open = set()

    def popen(self, args, **k):
        self.started.append(args)
        p = mock.Mock(pid=os.getpid())
        p.stdin.write = self.sent.append
        return p

    def history(self, *places, undone=False, at=RAN, mend=True):
        runs = cues.load(os.path.join(self.dir, "cues-history.json"), [])
        cues.save(os.path.join(self.dir, "cues-history.json"), [r for r in runs if r["time"] != at] + [
            {"time": at, "changes": [{"place": p} for p in places], **({"undone": True} if undone else {}),
             **({"mend": {"run": at, "cues": {"a.mp3": 1, "b.mp3": 2}, "drops": True}} if mend else {})}])

    def line(self):
        return droplayout.status(self.dir)

    def test_nothing_to_say(self):
        self.assertIsNone(self.line())
        open(os.path.join(self.dir, droplayout.FILE), "w").write("[1")  # (cut off halfway)
        self.assertIsNone(self.line())

    def test_under_way_only_while_its_run_is_alive(self):
        droplayout.doing(self.dir, os.getpid(), 3)
        self.assertEqual(self.line(), {"doing": 3, "undo": False})
        droplayout.doing(self.dir, DEAD, 3)
        self.assertIsNone(self.line())
        droplayout.said(self.dir, pid=1, failed="x", at="1")  # (another run's word)
        self.assertIsNone(self.line())
        droplayout.said(self.dir, pid=DEAD, failed="That didn't work.", at="1")
        self.assertEqual(self.line(), {"failed": "That didn't work.", "at": "1"})

    def test_done_has_its_undo_until_another_run_or_its_x(self):
        self.history("mac")
        droplayout.said(self.dir, done="Cues filled in on 2 songs", at=RAN)
        self.assertEqual(self.line(), {"done": "Cues filled in on 2 songs", "at": RAN})
        droplayout.hide(self.dir, "another")
        self.assertIn("done", self.line())
        self.history("mac", undone=True)  # (undone from Recent changes)
        self.assertIsNone(self.line())
        self.history("mac")
        self.assertIsNone(self.app.drop_fill({"hide": RAN}))
        self.assertIsNone(self.line())

    def test_undone_says_serato_follows_only_when_it_was_written_there(self):
        self.history("mac", "usbanlz@X", undone=True)
        got = droplayout.undone(self.dir, RAN)
        droplayout.said(self.dir, **got)
        self.assertEqual(self.line(), {"undone": "Undone on 2 songs", "at": RAN, "serato": False})
        self.history("mac", "serato@X", undone=True)
        droplayout.said(self.dir, **droplayout.undone(self.dir, RAN))
        self.assertTrue(self.line()["serato"])
        self.history("mac", at="2999-01-01 10:00:00", mend=False)  # (an update that wrote none of Serato's)
        self.assertTrue(self.line()["serato"])
        self.history("serato@X", at="2999-01-01 11:00:00", mend=False)
        self.assertFalse(self.line()["serato"])

    def test_an_undo_that_put_nothing_back_never_says_undone(self):
        self.history("mac")
        self.assertEqual(droplayout.undone(self.dir, RAN), {"failed": "Nothing could be put back.", "at": RAN})

    def test_never_with_rekordbox_or_engine_dj_open(self):
        self.history("mac")
        droplayout.said(self.dir, done="x", at=RAN)
        for name in ("rekordbox", "Engine DJ"):
            self.open = {name}
            for body in ({"go": ["a.mp3"]}, {"undo": RAN}):
                self.assertEqual(self.app.drop_fill(body), droplayout.OPEN)
        self.assertEqual((self.started, self.line()["done"]), ([], "x"))

    def test_go_sends_the_ticked_songs_and_shows_at_once(self):
        self.assertEqual(self.app.drop_fill({"go": []}), "Pick the songs first.")
        self.assertIsNone(self.app.drop_fill({"go": ["a.mp3", "b.mp3"]}))
        self.assertEqual(self.started[0][-1], "--drop-fill")
        self.assertEqual(json.loads(self.sent[0]), {"do": "go", "rels": ["a.mp3", "b.mp3"]})
        self.assertEqual(self.app.drop_state(), {"doing": 2, "undo": False})
        self.assertIsNone(self.app.drop_fill({"go": ["c.mp3"]}))  # (pressed again: one run)
        self.assertEqual(len(self.started), 1)

    def test_undo_only_of_the_run_the_line_shows(self):
        self.history("mac")
        self.assertEqual(self.app.drop_fill({"undo": RAN}), "Nothing to undo.")
        droplayout.said(self.dir, done="x", at=RAN)
        self.assertIsNone(self.app.drop_fill({"undo": RAN}))
        self.assertEqual(json.loads(self.sent[0]), {"do": "undo", "at": RAN})

    def test_the_confirms_list(self):
        got = {"L/one.mp3": {"fix": {"hot:C": {"ms": 1, "name": "Buildup (17.1)", "color": YELLOW}, "hot:A": None}, "why": "",
                             "notes": ["A is yours, 24 bars before, not 32"]},
               "L/two.mp3": {"fix": {}, "why": "no drop of yours on D or H", "notes": []},
               "L/three.mp3": {"fix": {}, "why": "", "notes": []}}
        with mock.patch.object(self.app.dj, "drop_layout", lambda *a, **k: {"ok": True, "songs": got, "line": ""}):
            self.assertEqual(self.app.drop_count({"files": ["x"]}), {
                "n": 1, "songs": [{"rel": "L/one.mp3", "name": "one", "yours": ["A"], "cues": [
                    {"pad": "A", "name": "", "color": ""}, {"pad": "C", "name": "Buildup (17.1)", "color": YELLOW}]}],
                "left": [{"name": "two", "why": "no drop of yours on D or H"}]})
        self.assertIsNone(self.app.drop_count({}))

    def test_a_layout_picked_starts_no_run(self):
        self.assertLessEqual({"cueLayout"}, self.app.NOT_DECKS)

    def test_drops_to_check_go_in_the_playlists_order_on_the_players_clock(self):
        found = lambda s: {"found": {"D": [s, False, 25], "sure": False}}
        with mock.patch.object(self.app.smartedit, "view", lambda d: {"songs": {f: found(s) for f, s in (("lib", 5), ("own", 6), ("two", 7), ("one", 0.01))}}), \
             mock.patch.object(self.app.smartedit, "layout", lambda d: "drops"), \
             mock.patch.object(self.app.dj, "library", lambda *a: [{"rel": f} for f in ("lib", "one", "own", "two")]), \
             mock.patch.object(self.app, "pad_shift", lambda f: 0.026), mock.patch.object(self.app, "jload", lambda *a: {}):
            got = self.app.drops_to_check([{"name": "All songs", "files": ["lib"]}, {"name": "x", "mine": "m1", "files": ["own"]}],
                                          [{"items": [{"t": "to come"}, "one", "two"]}])
        self.assertEqual([(r["f"], r["s"]) for r in got], [("one", 0), ("two", 6.974), ("own", 5.974), ("lib", 4.974)])

    def test_what_a_run_came_to(self):
        import dj
        for got, said in ((("Cues filled in on 1 song", True, {"a": {"fix": {"hot:C": 1}}}), "done"),
                          (("Nothing to fill in.", True, {"a": {"fix": {}}}), "failed"), ((droplayout.OPEN, False, {}), "failed")):
            self.history("mac")
            with mock.patch.object(dj, "drop_layout", lambda *a, **k: dict(zip(("line", "ok", "songs"), got))):
                dj.drop_fill(self.dir, "", "", {"do": "go", "rels": ["a"]})
            self.assertEqual(self.line()[said], got[0])

    def test_closing_rekordbox_first_is_no_problem_to_report(self):
        """(It put a second yellow line on the page, "Some cues didn't reach every deck".)"""
        import dj
        for line, n in ((droplayout.OPEN, 0), ("The USB couldn't be read.", 1)):
            self.logged.clear()
            ran = mock.Mock(stdout=json.dumps({"line": line, "ok": False, "songs": {}}), stderr="", returncode=0)
            with mock.patch.object(dj, "PY", __file__), mock.patch.object(dj, "cue_job", lambda *a, **k: {}), \
                 mock.patch.object(dj.usbroles, "main_name", lambda *a: ""), \
                 mock.patch.object(dj.subprocess, "run", lambda *a, **k: ran):
                self.assertEqual(dj.drop_layout(self.dir, self.dir, "", "go", ["a"])["line"], line)
            self.assertEqual(len([x for x in self.logged if "CUES PROBLEM" in x]), n, line)


class Pages(unittest.TestCase):
    HERE = os.path.dirname(os.path.abspath(__file__))

    def read(self, name):
        with open(os.path.join(self.HERE, name)) as f:
            return f.read()

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_pages_scripts_parse(self):
        """(A name used twice in dj.html left the whole page blank.)"""
        with tempfile.TemporaryDirectory() as tmp:
            for page in ("dj.html", "m.html", "cueplaylist.js", "cueeditor.js"):
                t = self.read(page)
                for js in re.findall(r"<script(?![^>]*(?:src|json))[^>]*>(.*?)</script>", t, re.S) if page.endswith("html") else [t]:
                    with open(os.path.join(tmp, "x.js"), "w") as f:
                        f.write(js)
                    r = subprocess.run(["node", "--check", os.path.join(tmp, "x.js")], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, page + r.stderr[:400])

    def test_it_is_on_the_mac_and_the_phone(self):
        mac, phone, lists = self.read("dj.html"), self.read("m.html"), self.read("cueplaylist.js")
        for page in (mac, phone, lists):
            self.assertIn("Fill in from my drops", page)
        for page in (mac, phone):
            self.assertIn("Serato follows at the next update", page)
            self.assertIn("yours, stays put", page)
        for page in (phone, lists):
            self.assertIn("Drops to check", page)
        for page in (mac, phone):
            for word in ("Cue layout", "Parts in order", "From the drops"):
                self.assertIn(word, page)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_phones_list_in_its_order_each_with_its_guess(self):
        t = self.read("m.html")
        def cut(a, b):
            return t[t.index(a):t.index(b, t.index(a))]
        js = """
const esc = x => x, enc = x => x, API = '', taken = {}, tagChips = () => '', needs = () => false;
const songs = ['a', 'b', 'c'].map(f => ({f, t: 'T' + f, a: 'Artist'}));
let lists = null, checks = new Map([['c', {say: 'Drop 1 around bar 25?', s: 9}], ['gone', {say: '', s: 0}], ['a', {say: 'Drop 2 around bar 73?', s: 99}]]);
""" + cut("const songRow =", "function render()") + cut("function inOrder(", "\n}\n") + """
}
const v = inOrder('check'); console.log(JSON.stringify([v.map(s => s.f), v.map(s => songRow(s, 0, 0, checks.get(s.f).say)).map(h => [h.includes('Drop'), h.includes('Artist')]), songRow(songs[1], 0).includes('Artist')]));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [["c", "a"], [[True, False], [True, False]], True])


if __name__ == "__main__":
    unittest.main()
