"""python3 -m unittest test_buildup_lines   A Build-up goes on the line where its build really starts (smartcues.build(),
Michael, Dec 26: "basic math would tell you that you could just put the build up one on 9.1"), 8 bars before its Drop
where no line stands out. Made-up songs, a row a bar: no sound files."""
import unittest

import numpy as np

import smartcues
from test_smartcues import bars, on_bars

STEP = {"start": True, "nine": True, "number": True}
INTRO, UP, FULL, GAP, END = (-13, -30, -20), (-9, -18, -16), (-3, -5, -11), (-14, -32, -23), (-14, -30, -25)


def spec(*parts):
    return [(n, *v) for n, v in parts]


def placed(rows, parts, step=STEP):
    song = bars(rows, parts)
    return on_bars(song, smartcues.place(song, step))


# Its bass in on 9 and 69, its drops on 21 and 79, nothing new on 13 and 71 (as "WORK (CRANKDAT REMIX)" is)
WORK = spec((8, INTRO), (12, UP), (32, FULL), (16, GAP), (10, UP), (26, FULL), (12, END))
WORK_PARTS = [(0, "Intro"), (8, "Build-up"), (20, "Drop"), (52, "Breakdown"), (68, "Build-up"), (78, "Drop"), (104, "Outro")]


def gap(rows, drop, lo=9, base=8):
    """(bars back from the Drop on bar `drop` (1.1 is 1) to its Build-up, sure)"""
    F = bars(rows)["F"]
    return smartcues.build(F, [], drop - 1.0, lo - 1.0, 0.0, base)


class Lines(unittest.TestCase):
    def test_work(self):
        got = placed(WORK, WORK_PARTS)
        self.assertEqual((got["Build-up 1"], got["Drop 1"]), (9, 21), got)
        self.assertEqual((got["Build-up 2"], got["Drop 2"]), (69, 79), got)

    def test_eight_before_is_right(self):
        """The build comes in 8 bars before: there, though an earlier line is louder still."""
        got = placed(spec((8, INTRO), (8, GAP), (8, UP), (16, FULL), (16, GAP), (8, UP), (24, FULL), (8, END)),
                     [(0, "Intro"), (24, "Drop"), (40, "Breakdown"), (64, "Drop")])
        self.assertEqual((got["Build-up 1"], got["Drop 1"], got["Build-up 2"], got["Drop 2"]), (17, 25, 57, 65), got)
        self.assertEqual(gap(spec((8, INTRO), (4, UP), (8, FULL), (8, FULL)), 21), (8, True))

    def test_sixteen(self):
        self.assertEqual(gap(spec((16, INTRO), (16, UP), (16, FULL)), 33), (16, True))

    def test_no_line_stands_out(self):
        """The same sound all the way, or one rising a little every bar: 8 bars before, on the count or off it."""
        rise = [(1, -14 + k / 4, -24 + k / 2, -22 + k / 4) for k in range(24)]
        for drop in (21, 23, 25):
            self.assertEqual(gap(spec((drop - 1, INTRO), (16, FULL)), drop), (8, True))
            self.assertEqual(gap(rise[:drop - 1] + spec((16, FULL)), drop), (8, True))

    def test_a_drop_on_nine(self):
        """1.1 Bars is its build: no Build-up before it."""
        got = placed(spec((8, INTRO), (16, FULL), (16, GAP), (8, UP), (16, FULL), (8, END)),
                     [(0, "Intro"), (8, "Drop"), (24, "Breakdown"), (48, "Drop")])
        self.assertEqual((got["Drop 1"], got["Build-up 2"], got["Drop 2"]), (9, 41, 49), got)
        self.assertNotIn("Build-up 1", got)

    def test_something_happens_eight_before(self):
        """The bass comes in on 9, and 8 bars before the drop one bar hits, or the sound stops: he keeps the 8."""
        for v in ((-2, -4, -12), GAP):
            rows = spec((8, INTRO), (4, UP)) + [(1, *v)] + spec((7, UP if v is not GAP else GAP), (16, FULL))
            self.assertEqual(gap(rows, 21)[0], 8, v)

    def test_never_close_and_never_off_the_count(self):
        """Sound that comes in 1 to 7 bars before the drop, or on a bar that is no line of the song's: 8 bars (or
        16, lead())."""
        for at in range(2, 21):
            for drop in (21, 22, 23, 25):
                if at >= drop:
                    continue
                g = gap(spec((at - 1, INTRO), (drop - at, UP), (16, FULL)), drop)[0]
                self.assertTrue(g in (8, 16) or (10 <= g <= 16 and (drop - g - 1) % 4 == 0 and drop - g == at), (at, drop, g))

    def test_a_four_bar_line_takes_more(self):
        """A little new sound is enough on 9 (an 8-bar line) and not on 13 (a 4-bar line)."""
        some = (-9, -21, -18)  # (13 dB more)
        self.assertEqual(gap(spec((8, INTRO), (12, some), (16, FULL)), 21)[0], 12)
        self.assertEqual(gap(spec((12, INTRO), (12, some), (16, FULL)), 25)[0], 8)
        self.assertEqual(gap(spec((12, INTRO), (12, UP), (16, FULL)), 25)[0], 12)

    def test_two_lines_nearly_equal_is_unsure(self):
        mid = (-10, -21, -17)
        self.assertEqual(gap(spec((8, INTRO), (4, mid), (12, UP), (16, FULL)), 23)[1], True)
        close = spec((8, (-13, -35, -30)), (4, (-13, -21, -30)), (12, (-5, -9, -20)), (16, FULL))
        self.assertEqual(gap(close, 23), (10, False))


class Kept(unittest.TestCase):
    """What runs after it leaves the waveform's gap alone, and still moves any other."""

    def test_spaced(self):
        pts = [(0.0, "Start"), (8.0, "Build-up 1"), (20.0, "Drop 1")]
        self.assertEqual(smartcues.spaced(pts, 0.5, 60, [8.0]), pts)
        self.assertEqual(smartcues.spaced(pts, 0.5, 60), [pts[0], (12.0, "Build-up 1"), pts[2]])
        near = [(0.0, "Start"), (16.0, "Build-up 1"), (20.0, "Drop 1")]  # (4 bars: never, whoever says so)
        self.assertEqual(smartcues.spaced(near, 0.5, 60, [16.0]), [near[0], (12.0, "Build-up 1"), near[2]])

    def test_a_redo_that_keeps_the_drops(self):
        """ruled(): the drops stay where they are and the Build-up goes where the fresh look has its build start."""
        song = bars(WORK, WORK_PARTS)
        got = {"points": smartcues.place(song, STEP), "bar": song["bar"],  # (as points() gives it)
               "lines": smartcues.sections(song, STEP)}
        at = {p["label"]: p["s"] for p in got["points"]}
        have = {"points": [{"id": f"p{k}", "s": s, "label": lab} for k, (s, lab) in enumerate(
            [(at["Start"], "Start"), (at["Drop 1"] - 8 * song["bar"], "Build-up 1"), (at["Drop 1"], "Drop 1"),
             (at["Drop 2"] - 8 * song["bar"], "Build-up 2"), (at["Drop 2"], "Drop 2")])],
            "bar": song["bar"], "put": [f"p{k}" for k in range(5)]}
        new = on_bars(song, smartcues.ruled(have, got, STEP)["points"])
        self.assertEqual({k: new[k] for k in ("Build-up 1", "Drop 1", "Build-up 2", "Drop 2")},
                         {"Build-up 1": 9, "Drop 1": 21, "Build-up 2": 69, "Drop 2": 79})


if __name__ == "__main__":
    unittest.main()
