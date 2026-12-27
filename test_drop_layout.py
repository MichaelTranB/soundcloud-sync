"""Fill in from my drops (droplayout.py): you set Drop 1 on D and Drop 2 on H, the rest is counted back from them. Your
drops never move, to the millisecond, in any library; on a song with other cues of yours only a missing name is put.
Libraries are in memory, songs invented.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_drop_layout"""
import contextlib, copy, io, json, os, re, shutil, struct, subprocess, tempfile, time, unittest
from unittest import mock

import numpy as np

import beats as clock
import app, cues, dj, dropear, droplayout, myplaylists, smartcues, smartedit, test_yourwork
from droplayout import Grid
from test_cue_redo import BAR, DOWN, at
from test_smartcues import Fake

SONG, PAD = test_yourwork.SONG, "hot:%s"
YELLOW, RED, BLUE, GREEN, INTRO, PURPLE = "#c3af04", "#e62828", "#305aff", "#28e214", "#00e0ff", "#b432ff"
CRATES = [{"s": at(b), "label": l} for b, l in ((1, "Intro"), (9, "Build-up"), (17, "Drop"), (33, "Breakdown"),
                                                (49, "Build-up"), (57, "Drop"), (73, "Outro"))]


def ms(bar, late=0):
    return int(at(bar) * 1000) + late


def beats(first=0.0, bpm=128.0, n=600, down=1):
    return [(int((DOWN + first + i * 60 / bpm) * 1000), (i - (down - 1)) % 4 + 1) for i in range(n)]


class Song(unittest.TestCase):
    """song(): what the layout changes on one song with only your drops."""

    def fill(self, hot, had=(), grid=None, **k):
        """hot: D and H as you set them; had: more pads with an old cue in the libraries."""
        drops = {PAD % p: v for p, v in hot.items()}
        old = {PAD % p: {"ms": ms(3), "name": "Intro (3.1)"} for p in had}
        got = droplayout.song(drops, {**old, **drops}, Grid(beats()) if grid is None else grid, look=None, tpl=None, **k)
        return got, {p[4:]: v and (v["ms"], v["name"], v.get("color")) for p, v in got["fix"].items()}

    def test_the_layout(self):
        got, fix = self.fill({"D": {"ms": ms(33)}, "H": {"ms": ms(81)}})
        self.assertEqual(fix, {
            "A": (ms(1), "32 before Drop 1 (1.1)", GREEN), "B": (ms(17), "Intro (17.1)", INTRO),
            "C": (ms(25), "Buildup (25.1)", YELLOW), "D": (ms(33), "Drop 1 (33.1)", RED),
            "E": (ms(49), "32 before Drop 2 (49.1)", GREEN), "F": (ms(65), "Breakdown (65.1)", BLUE),
            "G": (ms(73), "Buildup (73.1)", YELLOW), "H": (ms(81), "Drop 2 (81.1)", RED)})
        self.assertEqual((got["why"], got["notes"], got["look"]), ("", [], []))

    def test_h_where_the_song_winds_down_is_the_outro(self):
        got, fix = self.fill({"D": {"ms": ms(35), "name": "Drop (35.1)"}, "H": {"ms": ms(67)}}, "EFG", end="outro")
        self.assertEqual({p: v[1] if v else v for p, v in fix.items()}, {
            "A": "32 before Drop 1 (3.1)", "B": "Intro (19.1)", "C": "Buildup (27.1)", "D": "Drop 1 (35.1)",
            "E": None, "F": None, "G": None, "H": "Outro (67.1)"})
        self.assertEqual((fix["H"][0], fix["H"][2], got["look"]), (ms(67), PURPLE, []))

    def test_h_is_the_outro_only_where_a_short_song_surely_winds_down(self):
        """(Drop 2 otherwise, and never a question about it.)"""
        long, short = Grid(beats()), Grid(beats(n=370))
        drops = {PAD % "D": {"ms": ms(35)}, PAD % "H": {"ms": ms(67)}}
        for grid, heard, end in ((short, "outro", "outro"), (short, "", "drop"), (short, "drop", "drop"), (long, "outro", "drop")):
            with mock.patch.object(droplayout, "hear", lambda p, g, d, spots, sharp=False: dict.fromkeys(spots, heard)):
                self.assertEqual(droplayout.end_of("x", drops, grid), end, (heard, len(grid.ms)))
        named = {**drops, PAD % "H": {"ms": ms(67), "name": "Outro"}}  # (your own word is the word)
        self.assertEqual(droplayout.end_of("x", named, long), "outro")

    def test_no_room_leaves_the_pad_empty_and_an_old_cue_there_goes(self):
        _, fix = self.fill({"D": {"ms": ms(25)}, "H": {"ms": ms(41)}}, "A")
        self.assertEqual({p for p, v in fix.items() if v is None}, {"A"})  # (before bar 1)
        self.assertNotIn("E", fix)
        self.assertNotIn("F", fix)  # (on Drop 1)
        self.assertEqual(fix["G"][0], ms(33))

    def test_a_drop_set_a_bit_early_or_late_is_still_on_its_beat(self):
        for off in (-53, 53):
            _, fix = self.fill({"D": {"ms": ms(25, off)}, "H": {"ms": ms(57)}})
            self.assertEqual(set(fix), set("BCDFGH"), off)  # (32 before Drop 2 is Drop 1 itself)

    def test_one_drop(self):
        _, fix = self.fill({"D": {"ms": ms(33)}}, "FH")
        self.assertEqual({p for p, v in fix.items() if v}, set("ABCD"))
        self.assertEqual({p for p, v in fix.items() if v is None}, set("FH"))
        got, fix = self.fill({"H": {"ms": ms(81)}})
        self.assertEqual((got["why"], fix), ("no Drop 1 on D", {}))

    def test_a_name_you_typed_stays_and_gets_its_bar(self):
        _, fix = self.fill({"D": {"ms": ms(33), "name": "BIG DROP"}, "H": {"ms": ms(81), "name": "drop! (80.9)"}})
        self.assertEqual((fix["D"][1], fix["H"][1]), ("BIG DROP (33.1)", "drop! (80.9)"))

    def test_the_crates_old_names_go(self):
        for old in ("Build-up 2 (57.1)", "Drop 2 (33.1)", "Drop (33.1)"):
            _, fix = self.fill({"D": {"ms": ms(33), "name": old}, "H": {"ms": ms(81), "name": "Drop (81.1)"}})
            self.assertEqual((fix["D"][1], fix["H"][1]), ("Drop 1 (33.1)", "Drop 2 (81.1)"), old)

    def test_not_a_drop(self):
        for d, h, why in (({"ms": ms(33), "name": "vocal"}, {"ms": ms(81)}, 'D is "vocal", not a drop'),
                          ({"ms": ms(33), "end": ms(37)}, {"ms": ms(81)}, "D is a loop"),
                          ({"ms": ms(81)}, {"ms": ms(33)}, "Drop 1 isn't before Drop 2")):
            got, fix = self.fill({"D": d, "H": h})
            self.assertEqual((got["why"], fix), (why, {}))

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
        self.assertEqual([droplayout.pick(both, by) for by in ("usb", "mac")], [usb, mac])
        self.assertEqual(droplayout.pick({"usb": Grid([]), "mac": mac}, "usb"), mac)
        self.assertTrue(droplayout.apart(both))
        self.assertFalse(droplayout.apart({"usb": usb, "mac": Grid(beats(0.2))}))
        self.assertTrue(droplayout.apart({"usb": Grid(beats(bpm=128.2)), "mac": mac}))  # (it drifts along the song)
        self.assertTrue(droplayout.apart({"usb": Grid(beats(down=2)), "mac": mac}))  # (the same beats, another bar 1)


class Names(unittest.TestCase):
    """unnamed(): what a pad without a name is, on a song with other cues of yours."""

    def of(self, heard=None, grid=None, **pads):
        """heard: {bar: what the music does there}. A pad is its bar, or (bar, name)."""
        grid, self.asked = Grid(beats()) if grid is None else grid, []
        hot = {PAD % p: v if isinstance(v, dict) else {"ms": ms(v)} if isinstance(v, int) else {"ms": ms(v[0]), "name": v[1]}
               for p, v in pads.items()}

        def hear(drop, spots):
            self.asked.append((drop is not None, len(spots)))
            return {i: (heard or {}).get(float(grid.at(i)), "") for i in spots}
        names, blank = droplayout.unnamed(hot, grid, hear)
        return {k[4:]: v for k, v in names.items()}, [k[4:] for k in blank]

    def test_counted_back_from_the_next_drop(self):
        got = self.of(A=(7, "32 before Drop"), D=(39, "Drop1"), E=53, F=69, G=77, H=(85, "Drop2"))
        self.assertEqual(got, ({"E": "32 before Drop 2 (53.1)", "F": "Breakdown (69.1)", "G": "Buildup (77.1)"}, []))
        self.assertEqual(self.of(A=1, B=17, C=25, D=(33, "Drop"))[0], {
            "A": "32 before Drop 1 (1.1)", "B": "Intro (17.1)", "C": "Buildup (25.1)"})

    def test_within_a_beat_is_on_the_spot(self):
        got = self.of(B={"ms": ms(18, 108)}, C=(18, "Drop 1"), D={"ms": ms(10, -300)}, E={"ms": ms(10, 1200)})
        self.assertEqual(got, ({"B": "Drop 1 (18.1)", "D": "Buildup (9.4)", "E": "7 before Drop 1 (10.4)"}, []))

    def test_the_songs_first_beat(self):
        self.assertEqual(self.of(A=1, B=(9, "vocal")), ({"A": smartedit.START}, []))

    def test_blank_d_is_drop_1(self):
        self.assertEqual(self.of({}, D=9, E=(65, "Drop 1 Hit (65.1)"), F=(73, "Outro (73.1)")), ({"D": "Drop 1 (9.1)"}, []))
        self.assertEqual(self.of({}, B=(17, "Drop 1"), D=49), ({}, ["D"]))  # (Drop 1 is another pad's)

    def test_off_the_count_by_its_letter(self):
        self.assertEqual(self.of({}, A=3, C=(25, "x"), G=30, D=(33, "Drop 1")), (
            {"A": "30 before Drop 1 (3.1)", "G": "Buildup (30.1)"}, []))

    def test_after_the_last_drop(self):
        for heard, want in (("drop", "Drop 2 (65.1)"), ("outro", "Outro (65.1)"), ("", None)):
            names, blank = self.of({65.1: heard}, D=(33, "Drop 1"), E=65)
            self.assertEqual((names.get("E"), blank), (want, [] if want else ["E"]), heard)

    def test_a_blank_d_is_drop_1_and_a_blank_h_drop_2(self):
        for heard in ("drop", "outro", ""):
            self.assertEqual(self.of({65.1: heard}, B=(17, "vocal"), D=33, H=65)[0], {"D": "Drop 1 (33.1)", "H": "Drop 2 (65.1)"}, heard)
        for heard, want in (("drop", "Drop 2 (65.1)"), ("outro", "Outro (65.1)"), ("", "Drop 2 (65.1)")):
            got = self.of({65.1: heard}, Grid(beats(n=370)), B=(17, "vocal"), D=33, H=65)
            self.assertEqual(got, ({"D": "Drop 1 (33.1)", "H": want}, []), heard)
        self.assertEqual(self.of(D=33, H=(65, "Drop"), G=57)[0], {"D": "Drop 1 (33.1)", "G": "Buildup (57.1)"})
        self.assertEqual(self.of(B=9, C=(17, "Drop 1"), D=33, G=(65, "Drop 2"))[0], {
            "B": "Buildup (9.1)", "D": "32 before Drop 2 (33.1)"})  # (your names say where the drops are)

    def test_any_other_pad_by_its_letter_and_its_real_bar(self):
        got = self.of(A=5, B=15, C=26, D=33, E=41, F=50, G=61, H=65)
        self.assertEqual(got, ({"A": "28 before Drop 1 (5.1)", "B": "Intro (15.1)", "C": "Buildup (26.1)", "D": "Drop 1 (33.1)",
                                "E": "24 before Drop 2 (41.1)", "F": "Breakdown (50.1)", "G": "Buildup (61.1)", "H": "Drop 2 (65.1)"}, []))
        self.assertEqual(self.of(A=17, B=25, C=17, D=33)[0], {  # (your letter, wherever you put it)
            "A": "16 before Drop 1 (17.1)", "B": "Intro (25.1)", "C": "Buildup (17.1)", "D": "Drop 1 (33.1)"})
        self.assertEqual(self.of(A=40, D=33, H=65)[0]["A"], "25 before Drop 2 (40.1)")  # (the drop it comes before)
        self.assertEqual(self.of(B=70, D=33, H=65), ({"D": "Drop 1 (33.1)", "H": "Drop 2 (65.1)"}, ["B"]))
        self.assertEqual(self.of(E=50, F=57, D=33), ({"D": "Drop 1 (33.1)", "F": "Breakdown (57.1)"}, ["E"]))

    def test_the_drop_missing_before_the_first_one_named(self):
        for heard in ({25.1: "drop"}, {}):  # (heard, or A is 16 bars before it)
            self.assertEqual(self.of(heard, A=9, B=13, C=25, F=(91, "Drop 2")), (
                {"A": "Intro (9.1)", "B": "12 before Drop 1 (13.1)", "C": "Drop 1 (25.1)"}, []))
        self.assertEqual(self.of({}, A=(1, "1.1 Bars"), B=4, D=(29, "Drop 2")), ({"B": "Intro (4.1)"}, []))

    def test_h_after_the_last_drop_named(self):
        for heard, want in (("drop", "Drop 3 (91.1)"), ("outro", "Outro (91.1)"), ("", "Drop 3 (91.1)")):
            got = self.of({91.1: heard}, C=(17, "Drop 1"), F=(57, "Drop 2"), H=91)
            self.assertEqual(got, ({"H": want}, []), heard)

    def test_a_part_once_before_a_drop(self):
        self.assertEqual(self.of({}, A=3, C=(25, "Buildup"), G=30, D=(33, "Drop 1"))[0], {
            "A": "30 before Drop 1 (3.1)", "G": "3 before Drop 1 (30.1)"})

    def test_the_next_drop_counts_for_the_pads_before_it(self):
        self.assertEqual(self.of({65.1: "drop"}, D=(33, "Drop 1"), G=57, H=65)[0], {"G": "Buildup (57.1)", "H": "Drop 2 (65.1)"})

    def test_a_song_without_any_name(self):
        self.assertEqual(self.of({27.1: "drop"}, G=11, A=19, B=27), (
            {"G": "Intro (11.1)", "A": "Buildup (19.1)", "B": "Drop 1 (27.1)"}, []))
        self.assertEqual(self.asked[0], (False, 3))
        self.assertEqual(self.of({27.1: "drop"}, A=20, B=27), ({}, ["A", "B"]))  # (nothing counts back from it)
        self.assertEqual(self.of({}, G=11, A=19, B=27), ({}, ["G", "A", "B"]))

    def test_a_loop_and_a_song_with_no_grid_stay_blank(self):
        self.assertEqual(self.of(C={"ms": ms(25), "end": ms(29)}, D=(33, "Drop")), ({}, ["C"]))
        self.assertEqual(self.of(D={"ms": ms(33), "end": ms(37)}, H=65)[0], {})
        self.assertEqual(self.of(grid=Grid([]), C=25, D=(33, "Drop"))[0], {})

    def test_what_a_name_says(self):
        for nm in ("Drop", "Drop 2", "drop!", "BIG DROP"):
            self.assertTrue(droplayout.is_drop(nm), nm)
        for nm in ("", "32 before Drop 1", "Pre-drop", "Fake drop", "Drop 1 Hit", "vocal", "No drop"):
            self.assertFalse(droplayout.is_drop(nm), nm)


# A short remix at 140, bar by bar in dB (loudness, bass): Drop 1 at 35, winds down from 67.
SHORT = ([-26, -24, -26, -23, -24, -22, -22, -20, -19, -18, -17, -15, -15, -15, -15, -14, -7, -6, -6, -5, -6, -6, -6, -5, -5, -5,
          -5, -5, -5, -5, -4, -7, -9, -10, -2, -2, -2, -2, -4, -2, -3, -3, -3, -3, -3, -3, -8, -7, -3, -3, -3, -3, -4, -3, -4,
          -3, -4, -3, -3, -3, -3, -3, -3, -3, -8, -9, -10, -8, -10, -10, -10, -9, -10, -10, -10, -9, -10, -10, -10, -17, -22,
          -32, -37, -41, -47, -53, -59, -79],
         [-51, -56, -53, -48, -53, -51, -53, -52, -57, -57, -55, -54, -54, -44, -42, -33, -10, -10, -10, -10, -10, -10, -10, -10,
          -10, -11, -11, -10, -10, -10, -7, -11, -15, -26, -4, -4, -4, -4, -6, -4, -5, -5, -5, -4, -5, -5, -12, -14, -5, -5, -5,
          -5, -7, -6, -8, -5, -6, -5, -4, -5, -6, -5, -6, -5, -15, -14, -14, -11, -14, -14, -14, -11, -14, -14, -14, -11, -14,
          -14, -14, -33, -34, -51, -68, -60, -70, -79, -79, -96])


class Ear(unittest.TestCase):
    """dropear.py: a second drop, or where the song winds down."""

    def on(self, loud, bass, fn, *bars, bpm=140.0, **k):
        n = round(240 / bpm * clock.PER)
        W = np.zeros((n * (len(loud) + 1), 3))
        for i, two in enumerate(zip(loud, bass)):
            W[i * n:(i + 1) * n, 1:] = [10 ** (v / 20) for v in two]
        grid = [i * n / 4 / clock.PER * 1000 for i in range(4 * len(loud) + 4)]
        return fn(W, 0, grid, *(4 * (b - 1) for b in bars), **k)

    def shape(self, *parts):
        """(bars, dB) after another, bass and all alike"""
        got = [v for n, v in parts for _ in range(n)]
        return got, got

    def test_the_short_remix_winds_down(self):
        self.assertEqual(self.on(*SHORT, dropear.judge, 35, 67), "outro")
        self.assertEqual(self.on(*SHORT, dropear.judge, 35, 67, sharp=True), "outro")

    def test_a_second_drop(self):
        loud = self.shape((16, -20), (16, -5), (16, -15), (16, -6), (8, -20))
        self.assertEqual(self.on(*loud, dropear.judge, 17, 49), "drop")
        self.assertEqual(self.on(*loud, dropear.judge, 17, 57), "")  # (halfway into it: nothing comes in)

    def test_quieter_but_the_drop_comes_after_is_no_outro(self):
        self.assertEqual(self.on(*self.shape((16, -20), (16, -5), (16, -15), (16, -6), (8, -20)), dropear.judge, 17, 33), "")

    def test_a_little_quieter_is_not_clear(self):
        self.assertEqual(self.on(*self.shape((16, -20), (16, -5), (24, -8.5)), dropear.judge, 17, 33), "")

    def test_too_near_the_end_is_not_clear(self):
        self.assertEqual(self.on(*self.shape((16, -20), (16, -5), (3, -20)), dropear.judge, 17, 33), "")

    def test_the_first_drop(self):
        loud = self.shape((16, -20), (16, -5), (16, -15), (16, -5), (8, -20))
        self.assertEqual([self.on(*loud, dropear.first, 1, b) for b in (9, 17, 25, 49)], ["", "drop", "", ""])

    def test_a_file_that_cant_be_read(self):
        self.assertEqual(dropear.hear("/no/such.mp3", [0, 500], 0, [1]), {1: ""})


class Four(test_yourwork.Base):
    """run(): on rekordbox, OneLibrary, the stick's own files and Engine."""

    def setUp(self):
        super().setUp()
        self.grid, self.mac_grid, write, self.sound = Grid(beats()), None, cues.apply, {}
        cues.apply = lambda places, usb, writes, *a: ({p.name for p in places if writes.get(p.name)} if cues.DRY
                                                      else write(places, usb, writes, *a))
        for name, to in (("grids", lambda places, rel: {"usb": self.grid, "mac": self.mac_grid or self.grid}),
                         ("hear", lambda path, grid, drop, spots, sharp=False: {
                             i: self.sound.get(float(grid.at(i)), "drop" if drop is not None else "") for i in spots})):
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
            self.places[i].have[SONG]["cues"].update({PAD % p: dict(v)}) if v else self.places[i].have[SONG]["cues"].pop(PAD % p, None)

    def only(self, i=3, **pads):
        """You cleared the song's pads there and set these."""
        self.set(i, **{**dict.fromkeys("ABCDEFGH"), **pads})

    def mapped(self, **pads):
        """A song you mapped yourself, the same in all of them: (bar, name, colour)."""
        self.crates()
        self.only(**{p: {"ms": ms(b), **({"name": n} if n else {}), "color": c} for p, (b, n, c) in pads.items()})
        self.ask()
        for _ in range(2):
            self.sync(self.places, smart="off")
            self.age()

    def files(self):
        out = {}
        for f in os.listdir(self.dir):
            if f.endswith(".json"):
                with open(os.path.join(self.dir, f), "rb") as h:
                    out[f] = h.read()
        return out

    def ask(self):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (self.places, [], [])
        return dict(dir=self.dir, src=self.src, usb="", rels=self.rels)

    def go(self):
        return droplayout.run(**self.ask(), is_open=lambda: False, deck_open=lambda: False)

    def runs(self):
        return cues.load(os.path.join(self.dir, "cues-history.json"), [])

    def undo(self):
        cues.undo(self.dir, self.src, "", is_open=lambda: False, at=droplayout.last(self.dir))

    def now_on(self):
        return copy.deepcopy({p.name: p.cues(SONG) for p in self.places})

    def spots(self, place):
        return {k[4:]: v["ms"] for k, v in place.cues(SONG).items() if v}

    def names_on(self, place):
        return {k[4:]: v.get("name") for k, v in place.cues(SONG).items() if v}

    WANT = {"A": ms(5), "B": ms(21), "C": ms(29), "D": ms(37), "E": ms(53), "F": ms(69), "G": ms(77), "H": ms(85)}
    NAMES = {"A": "32 before Drop 1 (5.1)", "B": "Intro (21.1)", "C": "Buildup (29.1)", "D": "Drop 1 (37.1)",
             "E": "32 before Drop 2 (53.1)", "F": "Breakdown (69.1)", "G": "Buildup (77.1)", "H": "Drop 2 (85.1)"}
    DH = {"D": {"ms": ms(37)}, "H": {"ms": ms(85)}}

    def test_filled_everywhere_and_no_old_cue_comes_back(self):
        """(Cleared on the stick; the Mac, Engine and the stick's database still had The Crate's old ones.)"""
        self.crates()
        self.only(**self.DH)
        said, ok, got = self.go()
        self.assertEqual((said, ok), ("Cues filled in on 1 song", True), got)
        self.assertEqual(droplayout.told(got), "1 filled, 0 got missing names (0 pads), 0 left alone, 0 to look at")
        for _ in range(2):  # (and after any later update)
            for p in self.places:
                self.assertEqual((self.spots(p), self.names_on(p)), (self.WANT, self.NAMES), p.name)
            self.age()
            self.sync(self.places)

    def test_a_short_song_ends_in_its_outro(self):
        self.crates()
        self.sound, self.grid = {85.1: "outro"}, Grid(beats(n=370))
        self.only(D={"ms": ms(37), "name": "Drop 2 (37.1)"}, H={"ms": ms(85)})
        self.go()
        for p in self.places:
            self.assertEqual(self.spots(p), {k: self.WANT[k] for k in "ABCDH"}, p.name)
            self.assertEqual(self.names_on(p), {**{k: self.NAMES[k] for k in "ABCD"}, "H": "Outro (85.1)"})
        self.assertEqual(self.places[0].cues(SONG)["hot:H"]["color"], PURPLE)

    def test_not_clear_is_drop_2_and_nothing_to_look_at(self):
        self.sound, self.grid = {85.1: ""}, Grid(beats(n=370))
        self.crates()
        self.only(**self.DH)
        self.assertEqual(droplayout.told(self.go()[2]), "1 filled, 0 got missing names (0 pads), 0 left alone, 0 to look at")
        for p in self.places:
            self.assertEqual((self.spots(p), self.names_on(p)), (self.WANT, self.NAMES), p.name)

    def test_one_drop_fills_a_to_c(self):
        self.crates()
        self.only(D={"ms": ms(37)})
        self.go()
        for p in self.places:
            self.assertEqual(self.spots(p), {k: self.WANT[k] for k in "ABCD"}, p.name)

    def test_a_song_with_other_cues_is_left_alone(self):
        """Every pad named, with its bar: not one byte, not even in step with the other libraries."""
        self.crates()
        self.set(**self.DH, B={"ms": ms(20), "name": "vocal 20.1"})
        for p in self.places[3].have[SONG]["cues"].values():
            p.setdefault("name", "mine (1.1)")
        was = self.now_on(), self.files()
        said, ok, got = self.go()
        self.assertEqual((said, ok, got[SONG]["why"]), ("Nothing to fill in.", True, droplayout.FULL))
        self.assertEqual((self.now_on(), self.files()), was)
        self.assertEqual(droplayout.told(got), "0 filled, 0 got missing names (0 pads), 1 left alone, 0 to look at")

    MINE = dict(A=(7, "32 before Drop", "#e62828"), B=(23, "Intro", "#00e0ff"), D=(39, "Drop1", "#305aff"), E=(53, "", "#ff8800"),
                F=(69, "", "#ff8800"), G=(77, "", "#b432ff"), H=(85, "Drop2", "#28e214"))

    def test_only_the_missing_names_on_a_song_you_mapped(self):
        self.mapped(**self.MINE)
        was, smart = self.now_on(), smartedit.load(self.dir)
        said, ok, got = self.go()
        self.assertEqual((said, ok), ("Missing names on 1 song", True))
        self.assertEqual(droplayout.told(got), "0 filled, 1 got missing names (7 pads), 0 left alone, 0 to look at")
        for name, before in was.items():
            for k, nm in (("A", "32 before Drop (7.1)"), ("B", "Intro (23.1)"), ("D", "Drop1 (39.1)"), ("H", "Drop2 (85.1)"), ("E", "32 before Drop 2 (53.1)"), ("F", "Breakdown (69.1)"), ("G", "Buildup (77.1)")):
                before[PAD % k]["name"] = nm
        self.assertEqual(self.now_on(), was)
        now = smartedit.load(self.dir)
        for k in ("hands", "yours"):
            self.assertEqual(now.get(k), smart.get(k), k)
        for k in ("mine", "touched", "gone"):
            self.assertEqual(now["songs"][SONG].get(k), smart["songs"][SONG].get(k), k)
        runs = self.runs()
        self.age()
        self.assertEqual((self.go()[0], self.now_on(), self.runs()), ("Nothing to fill in.", was, runs))

    def named_by_an_update(self, **gave):
        """An update came first and named pads you left without (cuename.py)."""
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        for k, nm in gave.items():
            state["tracks"][SONG]["truth"][PAD % k]["name"] = nm
            for p in self.places:
                p.have[SONG]["cues"][PAD % k]["name"] = nm
                state["tracks"][SONG][p.name][PAD % k]["name"] = nm
        state["labels"] = {SONG: {"gave": {PAD % k: [ms({**self.HIS, **self.MINE}[k][0]), nm] for k, nm in gave.items()}}}
        cues.save(path, state)
        self.age()

    def test_a_name_an_update_gave_is_none_of_yours(self):
        self.mapped(**self.MINE)
        self.named_by_an_update(F="Breakdown 1 (69.1)", G="Build-up 4 (77.1)")
        got = self.go()[2]
        self.assertEqual(droplayout.told(got), "0 filled, 1 got missing names (7 pads), 0 left alone, 0 to look at")
        for p in self.places:
            self.assertEqual([self.names_on(p)[k] for k in "EFG"], [self.NAMES[k] for k in "EFG"], p.name)

    def test_a_pad_that_says_it_already_keeps_its_bar(self):
        """The grid moved a beat since: one pad named by it alone is off from the others."""
        self.mapped(**{**self.MINE, "E": (53, "E", BLUE), "F": (69, "F", BLUE), "G": (77, "G", BLUE)})
        self.go()
        was = self.names_on(self.places[0])
        self.named_by_an_update(G="Buildup (76.4)")
        self.go()
        for p in self.places:
            self.assertEqual(self.names_on(p), {**was, "G": "Buildup (76.4)"}, p.name)

    def test_the_same_name_typed_by_you_stays(self):
        self.mapped(**{**self.MINE, "E": (53, "E", BLUE), "F": (69, "Breakdown 1", BLUE), "G": (77, "Build-up 4", BLUE)})
        self.go()
        for p in self.places:
            self.assertEqual([self.names_on(p)[k] for k in "EFG"], ["E (53.1)", "Breakdown 1 (69.1)", "Build-up 4 (77.1)"])

    def test_the_undo_of_names(self):
        self.mapped(**self.MINE)
        was = self.now_on()
        self.go()
        self.assertNotEqual(self.now_on(), was)
        self.undo()
        self.assertEqual(self.now_on(), was)

    def test_a_pad_off_the_counts_gets_its_letters_name_and_never_moves(self):
        self.mapped(D=(39, "Drop1 (39.1)", RED), E=(50, "", GREEN), F=(60, "", BLUE), H=(85, "", RED))
        was = self.now_on()
        self.go()
        for name, before in was.items():
            for k, nm in (("E", "35 before Drop 2 (50.1)"), ("F", "Breakdown (60.1)"), ("H", "Drop 2 (85.1)")):
                before[PAD % k]["name"] = nm
        self.assertEqual(self.now_on(), was)

    def test_a_pad_that_fits_nowhere_stays_blank_and_is_said(self):
        self.mapped(D=(39, "Drop1 (39.1)", RED), B=(90, "", BLUE), H=(85, "Drop2 (85.1)", RED))
        self.sound = {90.1: ""}
        was = self.now_on()
        got = self.go()[2]
        self.assertEqual((self.now_on(), droplayout.to_see(got[SONG])), (was, ["no name fits B at 90.1"]))
        self.assertEqual(droplayout.told(got), "0 filled, 0 got missing names (0 pads), 0 left alone, 1 to look at")

    def test_beside_an_untouched_song(self):
        self.crates()
        self.only(**self.DH)
        for p in self.places:
            p.have["b.mp3"] = {"cues": {"hot:A": {"ms": 1234, "name": "x 1.1"}, "hot:D": {"ms": ms(9), "name": "y 9.1"}}}
        self.rels = [SONG, "b.mp3"]
        was = copy.deepcopy([p.cues("b.mp3") for p in self.places])
        got = self.go()[2]
        self.assertEqual([p.cues("b.mp3") for p in self.places], was)
        self.assertEqual(droplayout.told(got), "1 filled, 0 got missing names (0 pads), 1 left alone, 0 to look at")

    def test_no_hot_cue_and_memory_cues(self):
        self.crates()
        self.only()
        self.assertEqual(self.go()[2][SONG]["why"], droplayout.NONE)
        self.only(**self.DH)
        self.places[3].have[SONG]["cues"][f"mem:{ms(3)}"] = {"ms": ms(3), "name": "mine"}
        self.go()
        for p in self.places:
            self.assertEqual({k[4:]: v["ms"] for k, v in p.cues(SONG).items() if v and k[:3] == "hot"}, self.WANT, p.name)

    def test_without_the_usb_this_mac_counts(self):
        self.crates()
        self.places = self.places[:1]
        self.only(0, **self.DH)
        self.go()
        self.assertEqual(self.spots(self.places[0]), self.WANT)

    def test_a_second_run_changes_nothing_and_adds_no_run(self):
        self.crates()
        self.only(**self.DH)
        self.go()
        was, runs = self.now_on(), self.runs()
        self.age()
        said, ok, got = self.go()
        self.assertEqual((said, ok, got[SONG]["why"], self.now_on()), ("Nothing to fill in.", True, droplayout.FULL, was))
        self.assertEqual(self.runs(), runs)

    def test_undo_puts_back_exactly_what_was_there(self):
        self.crates()
        self.only(**self.DH)
        self.ask()
        for _ in range(2):
            self.sync(self.places, smart="off")  # (your drops everywhere, as any update does)
            self.age()
        was = self.now_on()
        self.go()
        self.assertNotEqual(self.now_on(), was)
        self.assertTrue(droplayout.last(self.dir))
        self.undo()
        self.assertEqual(self.now_on(), was)
        self.assertEqual(droplayout.last(self.dir), "")

    def as_before(self, go=None):
        """go, Undo: each library holds what it held (they weren't the same), the state too; go again comes to the same,
        and an update after an Undo brings what it would have brought without them. Returns the run's answer."""
        go, path = go or self.go, os.path.join(self.dir, "cues-state.json")
        self.ask()
        was, state = self.now_on(), cues.load(path, {})
        self.assertGreater(len({json.dumps(v, sort_keys=True) for v in was.values()}), 1)  # (or it proves nothing)
        kept = {f: v for f, v in self.files().items() if f in ("cues-state.json", "cues-history.json", "smart-cues.json")}
        self.sync(self.places, smart="off")
        update = self.now_on()
        for p in self.places:
            p.have[SONG]["cues"] = copy.deepcopy(was[p.name])
        for f, v in kept.items():
            with open(os.path.join(self.dir, f), "wb") as h:
                h.write(v)
        got = go()
        self.assertTrue(got[1], got)
        done = self.now_on()
        for p in self.places:  # (each is newer once written, the stick no longer the newest)
            p.have[SONG]["time"] = time.time() + (p.kind == "engine")
        for _ in range(2):
            self.assertNotEqual(self.now_on(), was)
            self.undo()
            self.assertEqual(self.now_on(), was)
            now = cues.load(path, {})
            self.assertEqual(now["tracks"][SONG]["truth"], state["tracks"][SONG]["truth"])
            self.assertEqual((now.get("labels") or {}).get(SONG), (state.get("labels") or {}).get(SONG))
            self.assertEqual([r for r in self.runs()[-2:] if not r.get("undone")], [])
            self.age()
            self.assertTrue(go()[1])
            self.assertEqual(self.now_on(), done)
            self.age()
        self.undo()
        self.sync(self.places, smart="off")
        self.assertEqual(self.now_on(), update)
        return got

    def test_undo_of_drops_set_on_the_stick_alone(self):
        """(The others still have The Crate's old cues.)"""
        self.crates()
        self.only(**self.DH)
        self.as_before()

    def test_undo_of_drops_set_on_the_mac_with_others_on_the_deck(self):
        self.crates()
        self.places = self.places[:2]
        self.set(1, B={"ms": ms(13), "name": "Deck"})
        self.age()
        self.only(0, **self.DH)
        self.as_before()

    def test_undo_of_a_short_songs_outro(self):
        self.crates()
        self.only(D={"ms": ms(37)}, H={"ms": ms(85)})
        self.sound = {85.1: "outro"}
        self.as_before()

    def test_undo_of_names_the_libraries_hadnt_alike(self):
        self.mapped(**self.MINE)
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        for i, k in ((1, "E"), (0, "F")):  # (named in one library alone, and known so)
            p = self.places[i]
            for at in (p.have[SONG]["cues"], state["tracks"][SONG][p.name]):
                at[PAD % k] = {**at[PAD % k], "name": "Old"}
        self.places[2].have[SONG]["cues"].pop("hot:G")
        state["tracks"][SONG]["usbdb@X"].pop("hot:G")
        cues.save(path, state)
        self.age()
        self.assertEqual(self.as_before()[0], "Missing names on 1 song")

    def test_undo_of_the_bar_number_leaves_the_sticks_pad_unnamed(self):
        """(An update had named the pad in Engine alone.)"""
        self.mapped(**self.HIS)
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        said = "Drop 2 (25.1)"
        for at in (self.places[1].have[SONG]["cues"], state["tracks"][SONG]["engine@X"], state["tracks"][SONG]["truth"]):
            at["hot:C"] = {**at["hot:C"], "name": said}
        state["labels"] = {SONG: {"gave": {"hot:C": [ms(25), said]}}}
        cues.save(path, state)
        self.age()
        self.assertEqual([self.names_on(p).get("C") or "" for p in self.places], ["", said, "", ""])
        self.as_before(self.bars)

    def test_undo_with_a_full_history(self):
        """(It keeps the last 50 runs: the first half is undone with it there too.)"""
        self.crates()
        cues.save(os.path.join(self.dir, "cues-history.json"),
                  [{"time": "2026-01-01 00:00:%02d" % i, "usb": "", "changes": [], "truth": {}} for i in range(50)])
        self.only(**self.DH)
        self.go()
        self.assertEqual((len(self.runs()), len(self.runs()[-1]["mend"]["was"]["first"])), (50, 1))
        self.undo()
        self.assertEqual([bool(r.get("undone")) for r in self.runs()[-3:]], [False, True, True])

    def test_undo_puts_seratos_pads_back_too(self):
        """(In the song files on the USB: The Crate's old ones there, your drops only on the stick.)"""
        import place, serato
        self.crates()
        usb = os.path.join(self.dir, "usb")
        os.makedirs(os.path.join(usb, "_Serato_"))
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        os.makedirs(place.folder(usb, self.dir), exist_ok=True)
        f = os.path.join(place.folder(usb, self.dir), SONG)
        sound = b"SSND" + struct.pack(">I", 4008) + b"\0" * 4008
        body = b"AIFFCOMM" + struct.pack(">IhIh", 18, 2, 1000, 16) + b"\x40\x0e\xac\x44" + b"\0" * 6 + sound
        with open(f, "wb") as h:
            h.write(b"FORM" + struct.pack(">I", len(body)) + body)
        serato.add_cues(f, {})
        self.ask()
        cues.sync(self.dir, self.src, usb, rels=self.rels, smart="off", keep=True, is_open=lambda: False)
        self.age()
        self.only(**self.DH)
        was, tags = self.now_on(), serato.cues(f)
        self.assertEqual(len(tags), 7)
        ask = {**self.ask(), "usb": usb}
        for _ in range(2):
            self.assertTrue(droplayout.run(**ask, is_open=lambda: False, deck_open=lambda: False)[1])
            self.assertEqual({v["name"] for v in serato.cues(f).values()}, set(self.NAMES.values()))
            for can in (False, True):  # (the Mac's can't be written at first: the rest is as it was already then)
                self.places[0].writable = can
                said = cues.undo(self.dir, self.src, usb, is_open=lambda: False, at=droplayout.last(self.dir))
                self.assertNotIn("what you set since", said)
                self.assertEqual(serato.cues(f), tags)
            self.assertEqual((self.now_on(), serato.cues(f), droplayout.last(self.dir)), (was, tags, ""))
            self.age()

    def test_undo_keeps_what_you_set_since(self):
        self.crates()
        self.only(**self.DH)
        self.ask()
        was = self.now_on()
        self.go()
        self.age()
        yours = {"ms": ms(9), "name": "Yours", "color": RED}
        self.set(B=yours)
        said = cues.undo(self.dir, self.src, "", is_open=lambda: False, at=droplayout.last(self.dir))
        self.assertIn("what you set since stays on " + os.path.splitext(SONG)[0], said)
        self.assertEqual(self.now_on(), {**was, "usbanlz@X": {**was["usbanlz@X"], "hot:B": yours}})
        self.sync(self.places, smart="off")
        for p in self.places:
            self.assertEqual(p.cues(SONG)["hot:B"]["name"], "Yours", p.name)
            self.assertEqual(self.spots(p)["D"], ms(37))

    def test_undo_with_a_library_that_cant_be_written_waits_for_it(self):
        self.crates()
        self.only(**self.DH)
        self.ask()
        was = self.now_on()
        self.go()
        self.places[0].writable = False
        self.undo()
        self.assertTrue(droplayout.last(self.dir))
        self.assertEqual([n for n, v in self.now_on().items() if v != was[n]], ["mac"])
        self.places[0].writable = True
        self.undo()
        self.assertEqual((self.now_on(), droplayout.last(self.dir)), (was, ""))

    def test_a_grid_you_moved_in_the_same_session(self):
        self.crates()
        self.grid = Grid(beats(0.1))
        late = ms(37, 100)
        self.only(D={"ms": late})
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
        self.places = self.places if i else self.places[:2]
        self.only(i, D={"ms": self.grid.ms[36 * 4] if i else ms(37)}, H={"ms": self.grid.ms[84 * 4] if i else ms(85)})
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
        self.only(D={"ms": ms(37)})  # (off the stick's beat: said, never counted on the Mac's)
        got = self.go()[2][SONG]
        self.assertIn("not on a bar line", got["notes"][0])
        i, _ = self.grid.near(ms(37))
        self.assertEqual(self.places[0].cues(SONG)["hot:D"]["name"], f"Drop 1 ({self.grid.at(i)})")

    def test_the_macs_grid_for_drops_set_on_the_mac(self):
        self.two_grids(0)
        self.assertEqual([self.spots(p) for p in self.places], [self.WANT] * 2)

    def test_a_drop_moved_in_another_app_too_is_yours_to_look_at(self):
        self.crates()
        self.only(**self.DH)
        self.ask()
        for _ in range(2):
            self.sync(self.places, smart="off")
            self.age()
        self.set(3, D={"ms": ms(37)})
        self.set(1, D={"ms": ms(41)})
        got = self.go()[2][SONG]
        self.assertEqual((got["fix"], got["why"]), ({}, "you moved D in another app too"))

    def test_no_later_redo_changes_it(self):
        self.crates()
        self.only(**self.DH)
        self.go()
        was = self.now_on()
        self.due()
        self.age()
        self.new = [{"s": at(3), "label": "Drop"}]
        self.sync(self.places)
        self.assertEqual(self.now_on(), was)

    HIS = dict(A=(1, "1.1 Bars", RED), B=(9, "Drop 1 (9.1)", RED), C=(25, "", GREEN), D=(41, "Breakdown", BLUE),
               E=(51, "Drop 2", RED), F=(65, "Breakdown", BLUE), G=(73, "Outro", PURPLE))
    BARRED = {"A": "1.1 Bars", "B": "Drop 1 (9.1)", "C": "25.1", "D": "Breakdown (41.1)", "E": "Drop 2 (51.1)",
              "F": "Breakdown (65.1)", "G": "Outro (73.1)"}

    def bars(self, do=droplayout.run, only=(SONG,)):
        k = dict(is_open=lambda: False, deck_open=lambda: False) if do is droplayout.run else {}
        return do(**self.ask(), only=only, **k)

    def test_only_the_bar_number(self):
        self.mapped(**self.HIS)
        was = self.now_on()
        said, ok, got = self.bars()
        self.assertEqual((said, ok), ("Missing names on 1 song", True))
        for p in self.places:
            self.assertEqual(self.names_on(p), self.BARRED, p.name)
            for k, v in p.cues(SONG).items():  # (no spot, no colour)
                self.assertEqual({**v, "name": ""}, {**was[p.name][k], "name": ""}, (p.name, k))
        now, runs = self.now_on(), self.runs()
        self.age()
        for again in (self.go, self.bars):  # (kept for the song: said once)
            self.assertEqual((again()[0], self.now_on(), self.runs()), ("Nothing to fill in.", now, runs))
        self.sync(self.places, smart="off")
        self.assertEqual(self.now_on(), now)
        self.undo()
        self.assertEqual(self.now_on(), was)
        self.age()
        self.go()
        self.assertEqual(self.now_on(), now)

    def test_only_the_bar_number_not_a_name_an_update_gave(self):
        self.mapped(**self.HIS)
        self.named_by_an_update(C="Drop 2 (25.1)")
        self.bars()
        for p in self.places:
            self.assertEqual(self.names_on(p), self.BARRED, p.name)

    def test_only_the_bar_number_on_your_two_drops_fills_nothing(self):
        self.crates()
        self.only(D={"ms": ms(37), "name": "Drop 1"}, H={"ms": ms(85)})
        self.bars()
        for p in self.places:
            self.assertEqual(self.names_on(p), {"D": "Drop 1 (37.1)", "H": "85.1"}, p.name)

    def test_the_sticks_names_win_over_older_ones(self):
        self.mapped(**self.HIS)
        self.set(D={**self.places[3].cues(SONG)[PAD % "D"], "name": "Quiet"})
        self.bars()
        for p in self.places:
            self.assertEqual(self.names_on(p), {**self.BARRED, "D": "Quiet (41.1)"}, p.name)

    def test_a_typed_name_on_any_song_you_mapped_gets_its_bar(self):
        """The words stay, and every pad: a name with a bar isn't touched, a wrong one neither, and the song isn't
        kept to its bar numbers from then on."""
        self.mapped(**{**self.HIS, "B": (9, "Drop 1 (8.1)", RED)})
        was = self.now_on()
        self.bars(only=())
        for p in self.places:
            self.assertEqual({**self.names_on(p), "C": ""}, {**self.BARRED, "B": "Drop 1 (8.1)", "C": ""}, p.name)
            for k, v in p.cues(SONG).items():
                self.assertEqual({**v, "name": ""}, {**was[p.name][k], "name": ""}, (p.name, k))
        self.assertEqual(droplayout.bars_only(self.dir, self.src), set())

    def test_no_bar_on_a_typed_name_with_that_option_off(self):
        self.mapped(**{**self.MINE, "E": (53, "E", BLUE), "F": (69, "F", BLUE), "G": (77, "G", BLUE)})
        was = self.now_on()
        got = droplayout.run(**self.ask(), bars=False, is_open=lambda: False, deck_open=lambda: False)[2]
        self.assertEqual((got[SONG]["why"], self.now_on()), (droplayout.FULL, was))

    def test_only_these_songs(self):
        """--only: a text file with the songs' file names; the playlist's others never reach the run."""
        import dj
        seen, path = [], os.path.join(self.dir, "these.txt")

        def said(text, skip=(), bars=()):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return dj.drop_layout_said(self.dir, self.src, "", "go", "Set", skip, bars, path)
        with mock.patch.multiple(dj, library=lambda *a: [], playlists=lambda *a: [("Set", [
                {"rel": x} for x in ("x/One.mp3", "Two.mp3", "Caf\u00e9.mp3", "a/Same.mp3", "b/Same.mp3")])],
                drop_layout=lambda *a, **k: seen.append((a[4], k["only"])) or {"ok": True, "songs": {}, "line": ""}):
            self.assertIsNone(said("cafe\u0301.mp3\n\nOne.mp3\n", bars=["One.mp3"]))
            self.assertEqual(seen.pop(), (["Caf\u00e9.mp3", "x/One.mp3"], ["x/One.mp3"]))
            self.assertIsNone(said("One.mp3\nThree.mp3"))  # (taken out of the playlist since)
            self.assertEqual(seen.pop(), (["x/One.mp3"], []))
            self.assertIsNone(said("One.mp3\nThree.mp3", bars=["Three.mp3"]))  # (nor does its own choice stop the others)
            self.assertEqual(seen.pop(), (["x/One.mp3"], []))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertIsNone(said("one.aiff\nTwo.wav"))  # (taken out, then in again: another file of it)
            self.assertEqual(seen.pop(), (["x/One.mp3", "Two.mp3"], []))
            self.assertIn("3 songs in that playlist aren't in that file: Caf\u00e9.mp3, Same.mp3, Same.mp3", out.getvalue())
            self.assertEqual(said("Three.mp3"), "No song of that file is in that playlist.")
            self.assertEqual(said("Same.mp3"), 'More than one song in that playlist is called "Same.mp3".')
            self.assertEqual(said("One.mp3", bars=["Two.mp3"]), 'No song in that playlist is called "Two.mp3".')
            self.assertEqual(said("\n"), "No song is in that file.")
            os.remove(path)
            self.assertEqual(dj.drop_layout_said(self.dir, self.src, "", "go", "Set", (), (), path), "That file can't be read.")
        self.assertEqual(seen, [])

    def test_plan_of_bar_numbers_writes_and_keeps_nothing(self):
        self.mapped(**self.HIS)
        was = self.now_on(), self.files()
        plan = self.bars(droplayout.plan)
        self.assertEqual((self.now_on(), self.files()), was)
        self.assertEqual(json.dumps(plan, sort_keys=True), json.dumps(self.bars()[2], sort_keys=True))

    def test_the_choice_follows_a_renamed_song(self):
        droplayout.keep_bars(self.dir, ["old.mp3"])
        with mock.patch("dj.moves", lambda *a: {"old.mp3": "new.mp3"}):
            self.assertEqual(droplayout.bars_only(self.dir, self.src), {"new.mp3"})

    def test_the_command_takes_a_file_name(self):
        import dj
        seen = []
        with mock.patch.multiple(dj, library=lambda *a: [], playlists=lambda *a: [("Set", [{"rel": "x/One.mp3"}, {"rel": "Two.mp3"}])],
                                 drop_layout=lambda *a, **k: seen.append(k["only"]) or {"ok": True, "songs": {}, "line": ""}):
            said = lambda *bars: dj.drop_layout_said(self.dir, self.src, "", "plan", "Set", (), bars)
            self.assertEqual(said("Three.mp3"), 'No song in that playlist is called "Three.mp3".')
            self.assertIsNone(said("one.mp3"))
        self.assertEqual(seen, [["x/One.mp3"]])

    def test_the_commands_other_choices(self):
        import dj
        seen = []
        with mock.patch.multiple(dj, library=lambda *a: [{"rel": "z.mp3"}], playlists=lambda *a: [("Set", [{"rel": "x/One.mp3"}, {"rel": "Two.mp3"}])],
                                 drop_layout=lambda *a, **k: seen.append(k) or {"ok": True, "songs": {}, "line": ""}):
            said = lambda **k: dj.drop_layout_said(self.dir, self.src, "", "plan", "Set", **k)  # noqa: E731
            self.assertIsNone(said(outro=["one.mp3"], up=["Two.mp3"], since="2026-01-31 18:00"))
            self.assertEqual(said(up=["No.mp3"]), 'No song in that playlist is called "No.mp3".')
            self.assertIn("is no time", said(since="yesterday"))
            self.assertIsNone(said())
        self.assertEqual([(k["outro"], k["up"], k["more"]) for k in seen], [(["x/One.mp3"], ["Two.mp3"], ["z.mp3"]), ([], [], ())])
        self.assertEqual(seen[0]["since"], time.mktime((2026, 1, 31, 18, 0, 0, 0, 0, -1)))

    def test_the_lock_the_caller_holds(self):
        """--held: no second wait for the deck lock its starter holds; a lock nobody holds is taken all the same."""
        import decklock, dj, fcntl
        took, path = [], os.path.join(self.dir, ".dj.lock")
        done = mock.Mock(stdout='{"line": "Done", "ok": true, "songs": {}}', stderr="", returncode=0)
        real = decklock.held
        with mock.patch.multiple(dj, PY=self.dir, cue_job=lambda *a, **k: {}), mock.patch.object(dj.usbroles, "main_name", return_value=""), \
                mock.patch.object(dj.subprocess, "run", return_value=done), \
                mock.patch.object(decklock, "held", side_effect=lambda *a, **k: took.append(1) or real(*a, **k)):
            go = lambda **k: dj.drop_layout(self.dir, self.src, "", "go", [], **k)["line"]  # noqa: E731
            with open(path, "a") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                self.assertEqual((go(held=True), took), ("Done", []))
            self.assertEqual((go(held=True), took), ("Done", [1]))

    def test_filled_in_around_the_pads_you_set(self):
        """--fill-up: A to D stay as they are, H becomes Drop 2, F and G go where they were free; E's spot is before Drop 1."""
        self.crates()
        mine = dict(A={"ms": ms(1), "name": "1.1 Bars", "color": GREEN}, B={"ms": ms(10), "name": "Intro (10.1)", "color": BLUE},
                    C={"ms": ms(18), "name": "Build-up (18.1)", "color": YELLOW}, D={"ms": ms(26), "name": "Drop (26.1)", "color": RED})
        self.only(**mine, H={"ms": ms(50), "color": "#ffe800"})
        plan = self.more(droplayout.plan, up=[SONG])
        self.assertEqual({k: v["name"] for k, v in plan[SONG]["fix"].items()},
                         {"hot:F": "Breakdown (34.1)", "hot:G": "Build-up (42.1)", "hot:H": "Drop 2 (50.1)"})
        self.assertTrue(self.more(up=[SONG])[1])
        for _ in range(2):
            for p in self.places:
                now = p.cues(SONG)
                self.assertEqual({k: (now[PAD % k]["ms"], now[PAD % k]["name"], now[PAD % k]["color"]) for k in mine},
                                 {k: (v["ms"], v["name"], v["color"]) for k, v in mine.items()}, p.name)
                self.assertEqual((self.names_on(p).get("E"), self.names_on(p)["H"], now[PAD % "H"]["color"], self.spots(p)["H"]),
                                 (None, "Drop 2 (50.1)", RED, ms(50)), p.name)
            self.age()
            self.sync(self.places)
        self.assertEqual(self.more(up=[SONG])[0], "Nothing to fill in.")

    def more(self, do=droplayout.run, outro=(), since=0, up=()):
        k = dict(is_open=lambda: False, deck_open=lambda: False) if do is droplayout.run else {}
        return do(**self.ask(), outro=outro, up=up, since=since, **({"more": [SONG]} if since else {}), **k)

    def test_a_song_that_ends_on_e(self):
        """Your D and E stay, named; a buildup goes on C; every other pad stays empty, in every library, for good."""
        self.crates()
        self.only(D={"ms": ms(37, 3), "color": BLUE}, E={"ms": ms(53, -2), "color": GREEN})
        plan = self.more(droplayout.plan, [SONG])
        said, ok, got = self.more(outro=[SONG])
        self.assertTrue(ok, said)
        self.assertEqual(json.dumps(plan, sort_keys=True), json.dumps(got, sort_keys=True))
        for _ in range(2):
            for p in self.places:
                self.assertEqual(self.names_on(p), {"C": "Buildup (29.1)", "D": "Drop 1 (37.1)", "E": "Outro (53.1)"}, p.name)
                self.assertEqual((self.spots(p)["D"], self.spots(p)["E"]), (ms(37, 3), ms(53, -2)), p.name)
                self.assertEqual([p.cues(SONG)[PAD % k]["color"] for k in "CDE"], [YELLOW, RED, GREEN], p.name)
            self.age()
            self.sync(self.places)

    def test_a_song_that_ends_on_e_with_another_pad_is_left(self):
        self.mapped(D=(37, "", RED), E=(53, "", GREEN), F=(61, "", BLUE))
        was = self.now_on()
        got = self.more(outro=[SONG])[2]
        self.assertEqual((got[SONG]["fix"], got[SONG]["why"], self.now_on()), ({}, "F is set too", was))
        self.assertIn(SONG, droplayout.lines(got, [SONG])[0] + SONG)

    def test_no_room_for_a_buildup_before_a_drop_by_then_e(self):
        g = Grid(beats())
        got = droplayout.outro_on_e({"hot:D": {"ms": ms(5)}, "hot:E": {"ms": ms(21)}}, g)
        self.assertEqual({k: v["name"] for k, v in got["fix"].items()}, {"hot:D": "Drop 1 (5.1)", "hot:E": "Outro (21.1)"})

    def stale(self):
        """You moved D on the stick, took F off and gave C a name; an update never brought it to the others."""
        self.mapped(**self.HIS)
        self.set(C={"ms": ms(25), "name": "Mine (25.1)", "color": YELLOW}, D={"ms": ms(33), "name": "Drop 1 (33.1)", "color": RED}, F=None)
        t = self.places[3].have[SONG]["time"] = time.time() - 50
        self.places[1].have[SONG]["time"] = time.time() + 50  # (a deck's own clock says newer: the stick counts all the same)
        return t

    def test_changed_on_the_usb_goes_to_every_library(self):
        t = self.stale()
        want = {**self.spots(self.places[3])}
        self.assertNotEqual(self.spots(self.places[1]), want)
        self.assertTrue(droplayout.readback(self.dir, self.src, "", [SONG])[SONG]["off"])
        was = self.now_on()
        said, ok, got = self.more(since=t - 1)
        self.assertTrue(ok, said)
        for p in self.places:
            self.assertEqual(self.spots(p), want, p.name)
        self.assertEqual({k: v for k, v in self.names_on(self.places[1]).items() if k in "CD"}, {"C": "Mine (25.1)", "D": "Drop 1 (33.1)"})
        self.assertEqual(droplayout.readback(self.dir, self.src, "", [SONG])[SONG]["off"], [])
        now, runs = self.now_on(), self.runs()
        self.age()
        self.assertEqual((self.more(since=t - 1)[0], self.now_on(), self.runs()), ("Nothing to fill in.", now, runs))
        self.sync(self.places, smart="off")
        self.assertEqual(self.now_on(), now)
        self.undo()
        self.assertEqual(self.now_on(), was)

    def test_an_mp3_the_same_everywhere_is_nothing_to_do(self):
        """Engine's start of a carried MP3 is known again when it's compared, whatever songs were read since."""
        cue = {"ms": 5000, "name": "Drop 1 (3.1)", "color": RED}
        carry = {"a.mp3": ({"hot:D": cue}, {"engine": ("engine", {"hot:D": cue})}, 0.05)}
        cues.CLOCK.pop("a.mp3", None)
        self.addCleanup(cues.CLOCK.pop, "a.mp3", None)
        got = droplayout.bring({}, carry, {"tracks": {"a.mp3": {"truth": {"hot:D": cue}}}})
        self.assertEqual(got["a.mp3"]["fix"], {})

    def test_an_older_change_on_the_usb_is_not_carried(self):
        t = self.stale()
        self.assertEqual(droplayout.carried(self.dir, self.src, "", [SONG], t + 1), {})
        cues.gather = lambda *a, **k: (self.places, [], [])
        self.assertEqual(droplayout.carried(self.dir, self.src, "", [SONG], t - 1, skip=[SONG[:5]]), {})
        self.assertIn(SONG, droplayout.carried(self.dir, self.src, "", [SONG], t - 1))

    def test_no_cues_on_the_usb_takes_none_away(self):
        self.mapped(**self.HIS)
        self.only()
        self.places[3].have[SONG]["time"] = time.time()
        was = self.now_on()
        got = self.more(since=time.time() - 5)[2]
        self.assertEqual((got[SONG]["fix"], self.now_on()), ({}, was))
        self.assertIn("no hot cues on the USB", droplayout.lines(got, [SONG])[0])

    def test_filled_and_carried_in_one_go(self):
        self.crates()
        self.only(**self.DH)
        self.places[3].have[SONG]["time"] = time.time()
        t = time.time() - 5
        plan = self.more(droplayout.plan, since=t)
        got = self.more(since=t)[2]
        self.assertEqual(json.dumps(plan, sort_keys=True), json.dumps(got, sort_keys=True))
        self.assertEqual(droplayout.count(got)["fill"], 1)
        for p in self.places:
            self.assertEqual((self.spots(p), self.names_on(p)), (self.WANT, self.NAMES), p.name)
        self.assertEqual(droplayout.readback(self.dir, self.src, "", [SONG])[SONG], {"off": [], "pads": 8})

    def test_readback_names_what_differs(self):
        self.mapped(**self.HIS)
        self.places[1].have[SONG]["cues"][PAD % "D"]["ms"] += 200
        self.places[0].have[SONG]["cues"].pop(PAD % "B")
        self.mac_grid = Grid(beats(.4))
        self.ask()
        self.assertEqual(droplayout.readback(self.dir, self.src, "", [SONG])[SONG]["off"],
                         ["rekordbox on this Mac: B missing", "Engine: D time", "rekordbox on this Mac: grid"])

    def test_engines_grid_against_rekordboxs(self):
        g, first = Grid(beats()), DOWN
        self.assertTrue(droplayout.same_beats(g, (128.0, first)))
        self.assertTrue(droplayout.same_beats(g, (128.0, first - .049), None))
        self.assertTrue(droplayout.same_beats(g, (128.0, first - .03), 30))
        self.assertFalse(droplayout.same_beats(g, (128.0, first - .049)))
        self.assertFalse(droplayout.same_beats(g, (128.0, first + 60 / 128)))  # (a beat off)
        self.assertFalse(droplayout.same_beats(g, (128.2, first)))

    def plan_is_go(self):
        was = self.now_on(), self.files()
        plan = droplayout.plan(**self.ask())
        self.assertEqual((self.now_on(), self.files()), was)
        self.assertTrue(plan[SONG]["fix"])
        self.assertEqual(json.dumps(plan, sort_keys=True), json.dumps(self.go()[2], sort_keys=True))

    def test_plan_says_what_go_does_and_writes_nothing(self):
        self.crates()
        self.only(**self.DH)
        self.plan_is_go()

    def test_plan_of_names_says_what_go_does_and_writes_nothing(self):
        self.mapped(**self.MINE)
        self.plan_is_go()

    def test_rekordbox_open_writes_nothing(self):
        self.crates()
        self.only(D={"ms": ms(37)})
        was = self.now_on()
        got = droplayout.run(**self.ask(), is_open=lambda: True, deck_open=lambda: False)
        self.assertEqual((got[1], self.now_on()), (False, was))

    def otherwise(self, bad):
        """A library that doesn't take what was written."""
        self.crates()
        self.only(D={"ms": ms(37)})
        apply = cues.apply

        def write(places, usb, writes, *a, **k):
            out = apply(places, usb, writes, *a, **k)
            if not cues.DRY and "hot:C" in ((writes.get("usbdb@X") or {}).get(SONG) or {}):
                bad(self.places[2].have[SONG]["cues"])
            return out
        cues.apply = write
        said, ok, _ = self.go()
        self.assertFalse(ok)
        self.assertIn("press Undo", said)

    def test_a_cue_that_came_out_elsewhere_is_said(self):
        self.otherwise(lambda have: have["hot:D"].update(ms=have["hot:D"]["ms"] + 40))

    def test_a_cue_that_stayed_behind_is_said(self):
        self.otherwise(lambda have: have.update({"hot:F": {"ms": ms(3)}}))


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

    def lay(self, **kw):
        a = self.ask()
        return droplayout.lay(a["dir"], a["src"], self.dir, is_open=lambda: False, deck_open=lambda: False,
                              backups=self.dir, **kw)

    def test_a_song_of_a_playlist_that_keeps_its_cues_stays(self):
        self.crates()
        was, runs = self.now_on(), self.runs()
        self.note(D=at(37), H=at(85))
        self.assertEqual((self.lay(kept=[SONG]), self.now_on(), self.runs()), ("", was, runs))
        self.assertNotIn("lay", self.rec())
        self.note(D=at(37), H=at(85))
        self.assertEqual(self.lay(kept=["other.mp3"]), "cues from the drops on 1 song")

    def test_a_song_you_chose_only_the_bar_number_for_stays(self):
        self.crates()
        was, runs = self.now_on(), self.runs()
        self.note(D=at(37), H=at(85))
        droplayout.keep_bars(self.dir, [SONG])
        data = smartcues.load(self.dir)  # (the choice holds by itself, without its mark as a song of yours)
        data.pop("yours")
        smartcues.save(self.dir, data)
        self.assertEqual((self.lay(), self.now_on(), self.runs()), ("", was, runs))
        os.remove(os.path.join(self.dir, droplayout.FILE))  # (it was that choice alone)
        self.assertEqual(self.lay(), "cues from the drops on 1 song")

    def test_undo_of_the_auto_cues_where_the_libraries_differed(self):
        self.crates()
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        self.places[1].have[SONG]["cues"] = {}  # (Engine hasn't had them yet)
        state["tracks"][SONG].pop("engine@X")
        cues.save(path, state)
        data = smartcues.load(self.dir)
        data["songs"][SONG]["done"] = [n for n in data["songs"][SONG]["done"] if n != "engine@X"]
        smartcues.save(self.dir, data)
        self.age()
        was = self.now_on()
        self.note(D=at(37), H=at(85))
        self.assertEqual(self.lay(), "cues from the drops on 1 song")
        self.assertNotEqual(self.now_on(), was)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        self.assertEqual(self.now_on(), was)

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
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:  # (its fill undone: to check again)
            json.dump([{"time": "1", "undone": True, "mend": {"run": 1, "drops": True}}], f)
        self.assertIn("filled.mp3", [x["f"] for x in droplayout.to_check(self.dir, data, order, seen)])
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

    def test_your_own_drop_on_a_laid_song_moves_the_rest_once_the_other_pads_are_clear(self):
        self.crates()
        self.note(D=at(33), H=at(85))
        self.lay()
        self.age()
        self.set(D={"ms": ms(37)})
        self.go()  # (cues on its other pads: left as they are)
        for p in self.places:
            self.assertEqual(self.spots(p)["C"], ms(25), p.name)
        self.set(**{k: None for k in "ABCEFG"})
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


class Keep(unittest.TestCase):
    """Keep its cues as they are, on a playlist (dj.kept_songs)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.came = {"Set": {"url": "https://soundcloud.com/x/sets/set/s-secret", "rels": ["a.mp3"]}, "Two": {"rels": ["b.mp3"]}}
        self.mine = [("p1", "Set", ["c.mp3"])]
        song = lambda r: dict(rel=r, playlist="", index=1, mtime=1, genres=[])  # noqa: E731
        for p in (mock.patch.object(dj, "library", return_value=[song(r) for r in ("a.mp3", "b.mp3", "c.mp3", "d.mp3")]),
                  mock.patch.object(dj, "came_lists", side_effect=lambda d: self.came),
                  mock.patch.object(myplaylists, "load", side_effect=lambda d: {"lists": [{"id": i, "name": n} for i, n, _ in self.mine]}),
                  mock.patch.object(myplaylists, "deck", side_effect=lambda *a, **k: self.mine)):
            p.start()
            self.addCleanup(p.stop)

    def keep(self, name, on=True):
        return dj.set_options(self.dir, {"cueKeep": {"list": name, "on": on}})

    def songs(self):
        return dj.kept_songs(self.dir, "")

    def test_off_until_picked_and_off_again(self):
        self.assertEqual(self.songs(), set())
        self.assertNotIn("kept", dj.cue_job(self.dir, "", "", smart="new"))
        self.assertIsNone(self.keep("Set"))
        self.assertEqual(self.songs(), {"a.mp3"})
        self.assertIsNone(self.keep("My playlists / Set"))
        self.assertEqual(self.songs(), {"a.mp3", "c.mp3"})
        self.assertEqual(dj.cue_job(self.dir, "", "", smart="new")["kept"], ["a.mp3", "c.mp3"])
        self.keep("Set", False)
        self.assertEqual(self.songs(), {"c.mp3"})
        self.assertTrue(dj.set_options(self.dir, {"cueKeep": ["Set"]}))  # (only one playlist, on or off)

    def test_a_renamed_playlist_stays_kept(self):
        self.keep("Set"), self.keep("My playlists / Set")
        self.came = {"Set v2": self.came["Set"]}
        self.mine = [("p1", "Mine now", ["c.mp3"])]
        self.assertEqual(self.songs(), {"a.mp3", "c.mp3"})

    def test_a_private_link_is_not_kept(self):
        self.keep("Set")
        with open(os.path.join(self.dir, "dj-settings.json")) as f:
            self.assertNotIn("secret", f.read())

    def test_no_redo_takes_its_songs(self):
        self.keep("Set")
        song = {"points": [{"s": 1, "label": "Drop", "id": "1"}], "v": smartcues.VERSION}
        smartcues.save(self.dir, {"songs": {"a.mp3": dict(song), "b.mp3": dict(song)}})
        with mock.patch.object(app, "DIR", self.dir):
            got = app.redo_count({"scope": "all"})
            self.assertEqual((got["files"], got["kept_files"]), (["b.mp3"], ["a.mp3"]))
            with mock.patch.object(smartedit, "older", return_value=True):
                self.assertEqual(app.redo_untouched(smartedit.view(self.dir), ["a.mp3", "b.mp3"]), ["b.mp3"])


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
        no = {"fix": {}, "notes": [], "look": []}
        got = {"L/one.mp3": {**no, "fix": {"hot:C": {"ms": 1, "name": "Buildup (17.1)", "color": YELLOW}, "hot:A": None}, "why": ""},
               "L/two.mp3": {**no, "why": "no Drop 1 on D"}, "L/three.mp3": {**no, "why": droplayout.FULL},
               "L/four.mp3": {**no, "fix": {"hot:H": {"ms": 9, "name": "Outro (9.1)"}}, "why": "", "named": True,
                              "look": ["no name fits B at 3.1"]}, "L/five.mp3": {**no, "why": droplayout.NONE}}
        with mock.patch.object(self.app.dj, "drop_layout", lambda *a, **k: {"ok": True, "songs": got, "line": ""}):
            self.assertEqual(self.app.drop_count({"files": ["x"]}), {
                "n": 2, "fill": 1, "named": 1, "left": 2, "full": 1, "songs": [
                    {"rel": "L/one.mp3", "name": "one", "cues": [
                        {"pad": "A", "name": "", "color": ""}, {"pad": "C", "name": "Buildup (17.1)", "color": YELLOW}]},
                    {"rel": "L/four.mp3", "name": "four", "cues": [{"pad": "H", "name": "Outro (9.1)", "color": ""}]}],
                "look": [{"name": "two", "why": "no Drop 1 on D"}, {"name": "four", "why": "no name fits B at 3.1"}]})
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
            self.assertIn("Your own cues don", page)
            self.assertIn("to look at", page)
            self.assertNotRegex(page, r"c\.left\.(length|map)")
        for page in (phone, lists):
            self.assertIn("Drops to check", page)
        for page in (mac, phone):
            for word in ("Cue layout", "Song parts", "Count back from the drops"):
                self.assertIn(word, page)

    def test_the_fill_shows_only_with_count_back_from_the_drops(self):
        """(test_cue_menu.py runs a song's own menu.)"""
        mac, phone, lists = self.read("dj.html"), self.read("m.html"), self.read("cueplaylist.js")
        self.assertIn("$('bulkDrops').hidden = !dropsOn();", mac)
        self.assertIn("...(window.crateDrops && window.crateDrops.on() ? [{ label: 'Fill in from my drops'", lists)
        self.assertIn("$('#plDrops').hidden = cueLay !== 'drops';", phone)
        self.assertIn("HOME === 'the Mac' && cueLay === 'drops' && (", phone)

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
