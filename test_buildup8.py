"""Every Build-up exactly 8 (or 16) bars before its Drop (Michael, Dec 20: "it makes no sense to do build up 1 3
bars before drop 1"), on "Levity - Let's Get It Started"'s layout: 100 BPM, a bar 2.4 s, its cues from Dec 15 with
Build-ups 3, 4, 6 and 7 bars before their Drops. And a song whose only cue of his is on bar 1.1, whatever its name,
counts as untouched."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import cuelearn  # noqa: E402
import fix_buildups  # noqa: E402
import smartcues  # noqa: E402
import smartedit  # noqa: E402

BAR, DOWN = 2.4, 0.048
s = lambda x: round(DOWN + x * BAR, 3)  # noqa: E731 (x bars from 1.1: bar x+1)
REL = "Levity - Let's Get It Started (Levity x Crankdat Remix).mp3"


def levity(**more):
    pts = [("1", "Build-up 1", 21), ("2", "Drop 1", 24), ("3", "Build-up 2", 34), ("4", "Drop 2", 38),
           ("5", "Build-up 3", 46), ("6", "Drop 3", 52), ("8", "Breakdown", 60), ("7", "Build-up 4", 72),
           ("10", "Drop 4", 79), ("9", "Outro", 88)]
    song = {"points": [{"id": i, "label": lab, "s": s(x)} for i, lab, x in pts], "bar": BAR, "down": DOWN,
            "lead": DOWN, "bars": True, "barfmt": "({bar})", "v": 6, "re": 6, "rev": 3, "moved": 2, "placed": 17, "put": [str(i) for i in range(1, 10)],
            "done": ["engine@Lexar", "truth"], "number": True}
    song.update(more)
    return song


def gaps(points):
    """Each Build-up's gap in bars to the Drop after it."""
    head = lambda p: p["label"].split(" ")[0]  # noqa: E731
    drops = sorted(p["s"] for p in points if head(p) == "Drop" and not p["label"].endswith("Hit"))
    out = []
    for p in points:
        if head(p) == "Build-up":
            d = next((y for y in drops if y > p["s"] + 0.01), None)
            if d is not None:
                out.append(round((d - p["s"]) / BAR, 2))
    return out


class Spaced(unittest.TestCase):
    def test_levity_bars(self):
        got = smartcues.spaced([(0, "Start"), (21, "Build-up 1"), (24, "Drop 1"), (34, "Build-up 2"),
                                (38, "Drop 2"), (46, "Build-up 3"), (52, "Drop 3"), (72, "Build-up 4"), (79, "Drop 4")])
        self.assertIn((16, "Build-up 1"), got)  # (17.1, 8 bars before Drop 1 on 25.1)
        self.assertNotIn((21, "Build-up 1"), got)
        drops = [x for x, lab in got if lab.startswith("Drop")]
        for x, lab in got:
            if lab.startswith("Build-up"):
                d = min(y for y in drops if y > x)
                self.assertIn(round(d - x, 3), (8, 16), lab)

    def test_right_ones_stay(self):
        pts = [(0, "Start"), (16, "Build-up 1"), (24, "Drop 1"), (40, "Build-up 2"), (56, "Drop 2")]
        self.assertEqual(smartcues.spaced(pts), pts)

    def test_no_room_goes(self):  # (never 3 bars before its Drop: no Build-up there at all)
        self.assertEqual(smartcues.spaced([(0, "Start"), (1, "Build-up 1"), (4, "Drop 1")]), [(0, "Start"), (4, "Drop 1")])

    def test_taken_line_takes_16(self):
        got = smartcues.spaced([(0, "Start"), (8, "Intro"), (21, "Build-up 1"), (24, "Drop 1"), (16, "Breakdown")])
        self.assertIn((8, "Intro"), got)
        self.assertNotIn((21, "Build-up 1"), got)  # (8 and 16 before are both taken: it goes)
        got = smartcues.spaced([(0, "Start"), (21, "Build-up 1"), (32, "Drop 1"), (24, "Breakdown")])
        self.assertIn((16, "Build-up 1"), got)  # (8 before is the Breakdown's: 16 before)

    def test_hit_is_not_its_drop(self):  # (a Drop hit 2 bars late: the Build-up counts to the Drop's line)
        got = smartcues.spaced([(0, "Start"), (16, "Build-up 1"), (24, "Drop 1"), (26, "Drop 1 Hit")])
        self.assertIn((16, "Build-up 1"), got)


class Ruled(unittest.TestCase):
    def test_levity(self):
        out = smartcues.ruled(levity(), {"points": [], "till": 230.0, "bar": BAR})
        ups = {p["label"]: p["s"] for p in out["points"] if p["label"].startswith("Build-up")}
        self.assertEqual(ups["Build-up 1"], s(16))  # (17.1)
        self.assertEqual(next(p["s"] for p in out["points"] if p["label"] == "Drop 1"), s(24))  # (25.1)
        for g in gaps(out["points"]):
            self.assertIn(g, (8, 16))

    def test_no_room_no_wrong_gap(self):
        have = {"points": [{"id": "1", "label": "Build-up", "s": s(1)}, {"id": "2", "label": "Drop", "s": s(4)},
                           {"id": "3", "label": "Outro", "s": s(40)}],
                "bar": BAR, "down": DOWN, "placed": 1, "put": ["1", "2", "3"]}
        out = smartcues.ruled(have, {"points": [], "till": 120.0})
        self.assertEqual(gaps(out["points"]), [])

    def test_learnt_gap_is_8_or_16(self):
        out = smartcues.ruled(levity(), {"points": [], "till": 230.0}, {"up": 3})
        for g in gaps(out["points"]):
            self.assertIn(g, (8, 16))


class Learner(unittest.TestCase):
    def ex(self, up, drop):
        return ({"F": [0] * 100}, [{"bar": 1, "kinds": {"Start"}, "name": "1.1Bars"},
                                   {"bar": up, "kinds": {"Build-up"}, "name": "Build-up"},
                                   {"bar": drop, "kinds": {"Drop"}, "name": "Drop"}])

    def test_up_gap(self):
        self.assertEqual([cuelearn.up_gap(g) for g in (3, 4, 6, 7, 8, 16, 8.05, 24, None)],
                         [None, None, None, None, 8, 16, 8, None, None])

    def test_never_learns_3_4_or_6(self):
        for g in (3, 4, 6):
            ex = [self.ex(25 - g, 25)] * 5
            self.assertIsNone(cuelearn.shape(ex)["build_to_drop"], g)
            self.assertNotIn("bars before its Drop", cuelearn.habits(ex))
            self.assertNotIn("bars before its Drop", cuelearn.said(dict(cuelearn.shape(ex), build_to_drop=g)))

    def test_learns_8_over_wrong_ones(self):
        ex = [self.ex(22, 25)] * 4 + [self.ex(17, 25)] * 2  # (3 bars more often, but never learnt)
        self.assertEqual(cuelearn.shape(ex)["build_to_drop"], 8)
        self.assertIn("Build-up 8 bars before its Drop", cuelearn.habits(ex))
        ex = [self.ex(9, 25)] * 3
        self.assertEqual(cuelearn.shape(ex)["build_to_drop"], 16)


class OnlyOnOne(unittest.TestCase):
    """His only own cue on bar 1.1 (within half a beat of the first downbeat), whatever its name: untouched."""

    def test_none_own(self):
        pts = levity()["points"]
        self.assertTrue(smartedit.none_own([DOWN], pts, DOWN, BAR))
        self.assertTrue(smartedit.none_own([DOWN + 0.29], pts, DOWN, BAR))  # (half a beat at 100 BPM: 0.3 s)
        self.assertFalse(smartedit.none_own([DOWN + 0.29], pts, DOWN))  # (no bar known: START_S)
        self.assertFalse(smartedit.none_own([DOWN + 0.5], pts, DOWN, BAR))
        self.assertFalse(smartedit.none_own([DOWN, s(30)], pts, DOWN, BAR))

    def test_redo_groups(self):
        data = {"songs": {"a": levity(), "b": levity()}}
        seen = {"a": [[DOWN + 0.1, "Verse", ""]], "b": [[DOWN, "1.1Bars", ""], [s(30), "Vocal", ""]]}
        todo, yours, kept = smartedit.redo_groups(data, ["a", "b"], seen)
        self.assertNotIn("a", kept)
        self.assertIn("b", kept)

    def test_fix_tool_counts_it_untouched(self):
        self.assertFalse(fix_buildups.touched(levity(), [DOWN + 0.1]))
        self.assertTrue(fix_buildups.touched(levity(), [DOWN, s(30)]))
        self.assertEqual(len(fix_buildups.plan(levity(), [DOWN])), 4)
        self.assertEqual(fix_buildups.plan(levity(), [DOWN, s(30)]), [])


class FixTool(unittest.TestCase):
    def test_levity_plan(self):
        got = {m["label"]: (m["to"], m["gap"]) for m in fix_buildups.plan(levity(), [DOWN])}
        self.assertEqual(got, {"Build-up 1": (s(16), 8), "Build-up 2": (s(30), 8), "Build-up 3": (s(44), 8),
                               "Build-up 4": (s(71), 8)})
        new = fix_buildups.moved_song(levity(), fix_buildups.plan(levity(), [DOWN]))
        p = next(p for p in smartedit.ids(new) if p["id"] == "1")
        self.assertEqual(smartedit.shown(new, p), "Build-up 1 (17.1)")
        self.assertEqual(p["was"][-1], [s(21), "Build-up 1 (22.1)"])
        self.assertFalse(smartedit.his(new, p))  # (still The Crate's: a later redo may work it out again)

    def test_forced_when_touched(self):
        got = fix_buildups.plan(levity(), [DOWN, s(30)], (), fix_buildups.FORCE[REL])
        self.assertEqual([(m["label"], m["to"]) for m in got], [("Build-up 1", s(16))])

    def test_his_never_moved(self):
        song = levity()
        song["points"][0]["name"] = "my build"
        self.assertEqual(fix_buildups.plan(song, [DOWN]), [])
        self.assertEqual(fix_buildups.plan(levity(), [DOWN], {"3"}), [])  # (a deck shows one changed: his song)

    def test_not_on_deck(self):
        self.assertEqual(fix_buildups.plan(levity(placed=None, put=None, done=None), [DOWN]), [])

    def test_hit_counts_to_its_line(self):
        song = levity()
        song["points"][1]["s"] = s(26)  # (Drop 1's bass hits 2 bars after the 25.1 line)
        got = {m["label"]: m["to"] for m in fix_buildups.plan(song, [DOWN])}
        self.assertEqual(got["Build-up 1"], s(16))

    def test_old_song_stays_the_crates(self):
        song = levity()
        song.pop("re")
        new = fix_buildups.moved_song(song, fix_buildups.plan(song, [DOWN]))
        self.assertFalse(any(smartedit.his(new, p) for p in smartedit.ids(new)))


if __name__ == "__main__":
    unittest.main()
