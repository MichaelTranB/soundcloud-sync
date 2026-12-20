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
        for g in (3, 4):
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
        self.assertEqual(len(fix_buildups.plan(levity(), [DOWN])), 6)
        self.assertEqual(fix_buildups.plan(levity(), [DOWN, s(30)]), [])


class FixTool(unittest.TestCase):
    def test_levity_plan(self):
        got = {m["label"]: (m["kind"], m["to"]) for m in fix_buildups.plan(levity(), [DOWN])}
        self.assertEqual(got, {"Build-up 1": ("Build-up", s(16)), "Drop 2": ("Drop", s(40)),  # (17.1; 39.1 -> 41.1)
                               "Build-up 2": ("Build-up", s(32)), "Build-up 3": ("Build-up", s(48)),  # (33.1, 49.1)
                               "Drop 3": ("Drop", s(56)), "Drop 4": ("Drop", s(80))})  # (57.1; 80.1 -> 81.1)
        self.assertTrue(all(m.get("nohit") for m in fix_buildups.plan(levity(), [DOWN]) if m["label"] in ("Drop 2", "Drop 4")))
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


def climb(up_at):
    """A bass curve (bar from 1.1 -> dB) quiet until up_at, full from there."""
    return lambda x: -6.0 if x >= up_at else -15.0


class DropLines(unittest.TestCase):
    """A Drop off the 8-bar lines (a fake drop's real hit) goes on its line, picked by the bass (Dec 17 and 20), and
    keeps a Drop Hit where it hit when a pad is free; then its Build-up 8 or 16 bars before that line."""

    def test_nearer_line(self):
        self.assertEqual(smartcues.drop_line(38), 40)  # (Levity's Drop 2: 39.1 -> 41.1)
        self.assertEqual(smartcues.drop_line(26), 24)
        self.assertEqual(smartcues.drop_line(24), 24)

    def test_tie_by_energy(self):
        self.assertEqual(smartcues.drop_line(36), 40)  # (no waveform: the later)
        self.assertEqual(smartcues.drop_line(36, bass=climb(32)), 32)  # (the bass steps up on 33.1)
        self.assertEqual(smartcues.drop_line(36, bass=climb(40)), 40)
        self.assertEqual(smartcues.drop_line(37, bass=climb(32)), 32)  # (nearer 41.1, but the bass came in on 33.1)
        self.assertEqual(smartcues.drop_line(38, bass=lambda x: -10.0), 40)  # (no step either way: the nearer)

    def test_levity_ruled(self):
        out = smartcues.ruled(levity(), {"points": [], "till": 230.0})
        at = {p["label"]: p["s"] for p in out["points"]}
        self.assertEqual((at["Build-up 2"], at["Drop 2"]), (s(32), s(40)))  # (33.1, 41.1)
        self.assertEqual((at["Build-up 3"], at["Drop 3"]), (s(48), s(56)))  # (49.1, 57.1)
        self.assertFalse(any(p["label"].endswith("Hit") for p in out["points"]))  # (no free pad: only the Drop)
        for g in gaps(out["points"]):
            self.assertIn(g, (8, 16))

    def test_ruled_by_the_waveform(self):
        have = {"points": [{"id": "1", "label": "Build-up 1", "s": s(8)}, {"id": "2", "label": "Drop 1", "s": s(16)},
                           {"id": "3", "label": "Build-up 2", "s": s(26)}, {"id": "4", "label": "Drop 2", "s": s(36)},
                           {"id": "5", "label": "Outro", "s": s(64)}],
                "bar": BAR, "down": DOWN, "placed": 1, "put": ["1", "2", "3", "4", "5"]}
        bass = [-15.0] * 16 + [-6.0] * 8 + [-15.0] * 8 + [-6.0] * 40  # (Drop 2's bass comes in on 33.1)
        out = smartcues.ruled(have, {"points": [], "till": 200.0, "bass": bass, "bass0": DOWN})
        at = {p["label"]: p["s"] for p in out["points"]}
        self.assertEqual((at["Build-up 2"], at["Drop 2"]), (s(24), s(32)))  # (25.1, 33.1: not 41.1, the later)
        out = smartcues.ruled(have, {"points": [], "till": 200.0})
        self.assertEqual({p["label"]: p["s"] for p in out["points"]}["Drop 2"], s(40))  # (no waveform: the later)

    def late(self, x):
        return {"points": [{"id": "1", "label": "Build-up", "s": s(16)}, {"id": "2", "label": "Drop", "s": s(x)},
                           {"id": "3", "label": "Outro", "s": s(56)}],
                "bar": BAR, "down": DOWN, "placed": 1, "put": ["1", "2", "3"]}

    def test_hit_kept_with_room(self):
        out = smartcues.ruled(self.late(26), {"points": [], "till": 200.0})  # (the bass 2 bars after 25.1)
        at = {p["label"]: p["s"] for p in out["points"]}
        self.assertEqual(at["Drop 1"], s(24))
        self.assertEqual(at["Drop 1 Hit"], s(26))
        self.assertEqual(next(v for k, v in at.items() if k.startswith("Build-up")), s(16))

    def test_early_hit_is_its_drops(self):
        out = smartcues.ruled(self.late(22), {"points": [], "till": 200.0})  # (the bass 2 bars before 25.1)
        at = {p["label"]: p["s"] for p in out["points"]}
        self.assertEqual(at["Drop 1"], s(24))
        self.assertEqual(at["Drop 1 Hit"], s(22))
        pts = [{"label": "Drop 1", "s": 10.0}, {"label": "Drop 1 Hit", "s": 52.0}, {"label": "Drop 2", "s": 57.0}]
        smartcues.renumber(pts, True)
        self.assertEqual(pts[1]["label"], "Drop 2 Hit")  # (the bass came in 2 bars before Drop 2's line)

    def test_no_hit_without_a_pad(self):
        have = self.late(26)
        for i, x in enumerate((0, 8, 32, 40, 44, 48, 52), 4):
            have["points"].append({"id": str(i), "label": "Breakdown" if x else "Start", "s": s(x)})
            have["put"].append(str(i))
        out = smartcues.ruled(have, {"points": [], "till": 200.0})
        self.assertFalse(any(p["label"].endswith("Hit") for p in out["points"]))
        self.assertTrue(any(p["label"] == "Drop" or p["label"] == "Drop 1" and p["s"] == s(24) for p in out["points"]))

    def test_learner_counts_to_the_line(self):
        ex = lambda up, drop: ({"F": [0] * 100}, [{"bar": 1, "kinds": {"Start"}, "name": "1.1Bars"},  # noqa: E731
                                                  {"bar": up, "kinds": {"Build-up"}, "name": "Build-up"},
                                                  {"bar": drop, "kinds": {"Drop"}, "name": "Drop"}])
        self.assertEqual(cuelearn.drop_gap(33, 39), 8)  # (his Drop where the bass hits, 2 bars before 41.1)
        self.assertEqual(cuelearn.drop_gap(17, 27), 8)  # (2 bars after 25.1)
        self.assertIsNone(cuelearn.drop_gap(22, 25))
        self.assertEqual(cuelearn.shape([ex(33, 39)] * 3)["build_to_drop"], 8)
        self.assertNotIn("6 bars", cuelearn.habits([ex(33, 39)] * 3))

    def test_fix_tool_hit_on_a_free_pad(self):
        moves = fix_buildups.plan(levity(), [DOWN], room=1)
        hit = next(m for m in moves if m["kind"] == "Hit")
        self.assertEqual((hit["label"], hit["to"]), ("Drop 2 Hit", s(38)))  # (where the bass hits: 39.1)
        new = fix_buildups.moved_song(levity(), moves)
        self.assertEqual(new["fill"], [hit["id"]])  # (it goes on the free pad at the next sync)
        p = next(p for p in smartedit.ids(new) if p["id"] == hit["id"])
        self.assertEqual(smartedit.shown(new, p), "Drop 2 Hit (39.1)")
        self.assertEqual(smartedit.color(p), smartedit.HIT)
        self.assertEqual(len([m for m in fix_buildups.plan(levity(), [DOWN], room=0) if m["kind"] == "Hit"]), 0)

    def test_fix_tool_by_the_waveform(self):
        song = levity()
        bass = [-15.0] * 36 + [-6.0] * 80  # (a song whose bass came in on 37.1: Drop 2 on 39.1 is 37.1's)
        moves = {m["label"]: m["to"] for m in fix_buildups.plan(song, [DOWN], sound={"bass": bass, "bass0": DOWN})}
        self.assertNotEqual(moves.get("Drop 2"), s(32))

    def test_fix_tool_never_his_drop(self):
        song = levity()
        song["points"][3]["name"] = "my drop"  # (Drop 2 renamed on the page: his song)
        self.assertEqual(fix_buildups.plan(song, [DOWN]), [])
        got = fix_buildups.plan(levity(), [DOWN, s(30)], (), fix_buildups.FORCE[REL])  # (his song: only pad B)
        self.assertEqual([m["label"] for m in got], ["Build-up 1"])


class Review(unittest.TestCase):
    """PR 233's review: the song's own lines (ruled()'s), Drops 4 bars off keep a Hit, his edits never written over,
    an Undo whatever got written, and a dry run that writes nothing."""

    def test_lines_from_the_fresh_look(self):  # (phrases starting on bar 3.1: Drops on 27.1 and 43.1 are on lines)
        song = levity()
        for p, x in zip(song["points"], [18, 26, 34, 42, 46, 52, 60, 72, 79, 88]):
            p["s"] = s(x)
        fresh = {"points": [{"s": s(26), "label": "Drop 1"}, {"s": s(42), "label": "Drop 2"}], "till": s(96)}
        self.assertEqual(smartcues.phase_of([26, 42], fresh, DOWN, BAR)[0], 2)
        got = {m["label"]: m["to"] for m in fix_buildups.plan(song, [DOWN], sound=fresh)}
        self.assertNotIn("Drop 1", got)
        self.assertNotIn("Drop 2", got)
        self.assertNotIn("Build-up 1", got)  # (19.1: 8 bars before 27.1)
        self.assertEqual(got["Drop 3"], s(50))  # (53.1 -> 51.1, its line from 3.1)
        self.assertEqual(fix_buildups.plan(song, [DOWN], sound=False), [m for m in fix_buildups.plan(
            song, [DOWN], sound=False) if m["kind"] != "Drop"])  # (waveform unread: its Drops stay)

    def test_four_bars_off_keeps_its_hit(self):  # (Drop 3 on 53.1, the fresh look hears 57.1)
        fresh = {"points": [{"s": s(24), "label": "Drop 1"}, {"s": s(56), "label": "Drop 3"}], "till": s(96)}
        moves = fix_buildups.plan(levity(), [DOWN], sound=fresh, room=3)
        d3 = next(m for m in moves if m["label"] == "Drop 3")
        self.assertEqual(d3["to"], s(56))
        self.assertIn(("Drop 3 Hit", s(52)), [(m["label"], m["to"]) for m in moves if m["kind"] == "Hit"])

    def tmp(self):
        import tempfile
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return t.name

    def run_main(self, *args, pending=(), during=None, undo=("done", True), clocked=None):
        import contextlib, json, tempfile
        from unittest import mock
        import cues, decklock
        d, usb = self.tmp(), self.tmp()
        os.makedirs(os.path.join(d, "dj-backups"))
        with open(os.path.join(d, "smart-cues.json"), "w") as f:
            json.dump({"songs": {REL: levity()}}, f)
        for name, v in (("cues-seen.json", {REL: [[DOWN]]}), ("cues-state.json", {"tracks": {}}),
                        ("cues-history.json", [])):
            with open(os.path.join(d, name), "w") as f:
                json.dump(v, f)
        locks, gathered = [], []

        @contextlib.contextmanager
        def held(path, exclusive=False, **kw):
            locks.append((path, exclusive))
            yield

        def sound(*a, **k):
            if during:
                during(d)
            return {"points": []}

        def gather(src, usb_, *a, **k):
            gathered.append(usb_)
            return [], [], []
        before = {n: os.path.getmtime(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".json")}
        with mock.patch.object(sys, "argv", ["fix", "--dir", d, "--src", d, "--usb", usb] + list(args)), \
                mock.patch.object(decklock, "held", held), mock.patch.object(cues, "running", lambda: False), \
                mock.patch.object(cues, "LABEL", cues.LABEL), \
                mock.patch.object(smartedit, "pending", lambda dir: list(pending)), \
                mock.patch.object(cues, "gather", gather), mock.patch.object(smartcues, "points", sound), \
                mock.patch.object(smartcues, "learnt", lambda *a: {}), \
                mock.patch.object(cuelearn, "pssi_of", lambda *a: {}), \
                mock.patch.object(cues, "clock", clocked or cues.clock), \
                mock.patch.object(cues, "undo_run", mock.Mock(return_value=undo)) as ran:
            try:
                fix_buildups.main()
                code = None
            except SystemExit as e:
                code = e.code
        load = lambda n: cues.load(os.path.join(d, n), None)  # noqa: E731
        return {"code": code, "locks": locks, "gathered": gathered, "ran": ran, "load": load, "dir": d,
                "before": before, "usb": usb}

    def test_waiting_page_edits_refuse(self):
        r = self.run_main(pending=[{"op": "rename", "f": REL}])
        self.assertIn("edits from the page", str(r["code"]))
        self.assertTrue(r["locks"] and r["locks"][0][1])  # (taken before planning)
        self.assertFalse(r["ran"].called)
        self.assertEqual(r["load"]("smart-cues.json")["songs"][REL], levity())

    def test_song_changed_meanwhile_is_left(self):
        import cues

        def change(d):
            song = levity()
            song["points"][0]["name"] = "mine"
            cues.save(os.path.join(d, "smart-cues.json"), {"songs": {REL: song}})
        r = self.run_main(during=change)
        self.assertEqual(r["load"]("smart-cues.json")["songs"][REL]["points"][0]["name"], "mine")
        self.assertFalse(r["ran"].called)
        self.assertEqual(r["load"]("cues-history.json"), [])

    def test_undo_kept_when_not_all_written(self):
        r = self.run_main(undo=("2 of 3", False))
        self.assertTrue(r["ran"].called)
        hist = r["load"]("cues-history.json")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["fix"], "buildups")
        self.assertIn(REL, hist[0]["redone"])  # (the page's Undo puts the song back)
        p = next(p for p in r["load"]("smart-cues.json")["songs"][REL]["points"] if p["id"] == "1")
        self.assertEqual(p["s"], s(16))

    def test_nothing_written_when_a_place_cant_be(self):
        import cues
        d = self.tmp()
        changes = [{"place": "mac"}]
        self.assertIn("mac", fix_buildups.blocked(d, "", [cues.Place("mac", "mac", {}, False, "rekordbox open")],
                                                  changes))
        self.assertIn("dj-backups", fix_buildups.blocked(d, "", [cues.Place("mac", "mac", {}, True)], changes))
        os.makedirs(os.path.join(d, "dj-backups"))
        self.assertEqual(fix_buildups.blocked(d, "", [cues.Place("mac", "mac", {}, True)], changes), "")
        self.assertIn("engine", fix_buildups.blocked(d, "", [], [{"place": "engine@Lexar"}]))

    def test_dry_run_writes_nothing(self):
        def never(*a, **k):
            raise AssertionError("timed an MP3 in a dry run")
        r = self.run_main("--dry-run", clocked=never)
        self.assertEqual(r["gathered"], [""])  # (the USB isn't read: no MP3 timings written)
        self.assertEqual(r["locks"], [])
        self.assertFalse(r["ran"].called)
        after = {n: os.path.getmtime(os.path.join(r["dir"], n)) for n in os.listdir(r["dir"]) if n.endswith(".json")}
        self.assertEqual(after, r["before"])
        self.assertEqual(os.listdir(os.path.join(r["dir"], "dj-backups")), [])


if __name__ == "__main__":
    unittest.main()
