"""Checks for learning from your own cues (cuelearn.py) and for songs worked out again after a change (smartcues.find
moving the cues The Crate put, never yours). Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cuelearn

Made-up songs and libraries in memory: nothing of yours is read or written."""
import json, os, tempfile, unittest
from unittest import mock

import numpy as np

import cuelearn, cues, smartcues, smartedit
from test_smartcues import Fake, fake_apply, PTS


class Names(unittest.TestCase):
    def test_kinds(self):
        k = cuelearn.kinds
        self.assertEqual(k("Build up 1"), {"Build-up"})
        self.assertEqual(k("Build-up 1 (21.1)"), {"Build-up"})
        self.assertEqual(k("Drop 1 (37.1)"), {"Drop"})
        # ("Drop N hit" is the late real hit after a fake-out: a marker under Drop N, never a Drop of its own)
        self.assertEqual(k("Drop 2 hit"), {"Hit"})
        self.assertEqual(k("Drop 2 Hit (53.1)"), {"Hit"})
        self.assertEqual(k("Breakdown 2"), {"Breakdown"})
        self.assertEqual(k("Breakdown/ Build up/ 49.1"), {"Breakdown", "Build-up"})
        self.assertEqual(k("1.1 Bars"), {"Start"})
        self.assertEqual(k("Hit"), {"Hit"})
        self.assertEqual(k("Gas Pedal"), {"Other"})
        self.assertEqual(k("(53.1)", 1), {"Breakdown"})  # a bar alone: its colour says the part

    def test_style(self):
        st = cuelearn.style(["1.1 Bars", "Intro", "Build up 1 (17.1)", "Drop 1 (25.1)", "Drop 2 (57.1)", "Outro (73.1)"])
        self.assertEqual(st, {"number": True, "bars": True, "start": True, "nine": None})
        self.assertEqual(cuelearn.style(["Intro", "Drop", "Drop 2"]),
                         {"number": None, "bars": False, "start": False, "nine": None})
        self.assertTrue(cuelearn.style(["1.1 Bars", "Intro (9.1)", "Build-up 1 (17.1)", "Drop 1 (25.1)"])["nine"])
        self.assertTrue(cuelearn.style(["Intro ( 9.1)", "Drop 1"])["nine"])  # (his own spacing)
        self.assertIsNone(cuelearn.style(["Build-up 1 (9.1)", "Drop 1 (17.1)"])["nine"])  # (9.1, but not an intro)

    def test_numbered(self):
        got = smartcues.merge(["Intro", "Drop", "Breakdown", "Drop", "Outro"], [0, 10, 20, 30, 40], number=True)
        self.assertEqual([p["label"] for p in got], ["Intro", "Drop 1", "Breakdown", "Drop 2", "Outro"])
        got = smartcues.merge(["Intro", "Drop", "Outro"], [0, 10, 40], number=True)
        self.assertEqual([p["label"] for p in got], ["Intro", "Drop", "Outro"])  # (one drop: no number)


class Score(unittest.TestCase):
    def test_score(self):
        tru = [{"bar": 1.0, "kinds": {"Start"}}, {"bar": 9.0, "kinds": {"Intro"}}, {"bar": 25.0, "kinds": {"Drop"}},
               {"bar": 41.0, "kinds": {"Breakdown"}}, {"bar": 51.0, "kinds": {"Hit"}}]
        pred = [(1.0, "Intro"), (25.0, "Drop"), (41.0, "Build-up"), (51.0, "Drop"), (60.0, "Outro")]
        self.assertEqual(cuelearn.score(pred, tru), {"hit": 1, "wrong": 1, "miss": 1, "extra": 1, "n": 3})

    def test_barno(self):
        at = [0.0, 2.0, 4.0, 6.0]
        self.assertAlmostEqual(cuelearn.barno(4.0, at), 3.0)
        self.assertAlmostEqual(cuelearn.barno(5.0, at), 3.5)

    def song(self, drop_at):
        """An analysed song of 48 bars: quiet, then a drop with a heavy sub from drop_at; rekordbox calls the start
        of the drop a Build-up (as it does with a pulsing drop)."""
        F = np.zeros((48, 4))
        F[:, 0], F[:, 1], F[:, 2], F[:, 3] = -20, -30, -25, 1.5
        F[drop_at:40, 0], F[drop_at:40, 1], F[drop_at:40, 3] = -6, -8, 4
        return {"F": F, "at": [i * 2.0 for i in range(49)], "parts": [(0, "Intro"), (drop_at, "Build-up"),
                                                                       (40, "Outro")], "named": True}

    def test_learns_and_keeps_only_better(self):
        ex = [(self.song(16), cuelearn.truth([(0.0, "Intro", 9), (32.0, "Drop 1", 42), (80.0, "Outro", 56)],
                                              self.song(16)["at"]))]
        with tempfile.TemporaryDirectory() as d:
            old, grid = smartcues.STEP["names"], smartcues.STEP["grid"]
            smartcues.STEP["names"] = "all"  # (rekordbox's names as they are: its Build-up is the miss here)
            smartcues.STEP["grid"] = "free"  # (the free grid, as before Dec 15: Learn never picks it now)
            try:
                line = cuelearn.learn(d, ex, ["Intro", "Drop 1", "Outro"], ["a.mp3"])
                self.assertIn("2 → 3 of your 3", line)
                self.assertEqual(cuelearn.load(d)["last"]["from"], ["a.mp3"])  # (the deck's Learnt ✓: this song)
                self.assertEqual(cuelearn.step(d)["names"], "ends")
                self.assertEqual(cuelearn.load(d)["style"], {"number": True, "bars": False, "start": False})
                self.assertIn("as good as it gets", cuelearn.learn(d, ex, []))  # nothing better: kept as it is
                cuelearn.reset(d)
                self.assertEqual(cuelearn.step(d), {})
            finally:
                smartcues.STEP["names"], smartcues.STEP["grid"] = old, grid

    def test_held_out(self):
        ex = [(self.song(n), cuelearn.truth([(0.0, "Intro", 9), (n * 2.0, "Drop", 42)], self.song(n)["at"]))
              for n in (8, 16, 24)]
        got, was = cuelearn.held_out(ex, {"names": "all"})
        self.assertGreaterEqual(got["hit"], was["hit"])

    def test_marks(self):
        with tempfile.TemporaryDirectory() as d:
            cuelearn.mark(d, "b.mp3"), cuelearn.mark(d, "a.mp3"), cuelearn.mark(d, "a.mp3")
            self.assertEqual(cuelearn.marked(d), ["a.mp3", "b.mp3"])
            cuelearn.save(d, {**cuelearn.load(d), "step": {"gap": 8}})
            cuelearn.reset(d)
            self.assertEqual(cuelearn.marked(d), ["a.mp3", "b.mp3"])  # (reset keeps the marks)
            cuelearn.mark(d, "a.mp3", False)
            self.assertEqual(cuelearn.marked(d), ["b.mp3"])
        self.assertEqual(cuelearn.code("#E62828"), 42)
        self.assertIsNone(cuelearn.code("#123456"))

    def test_bad_settings_file(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, cuelearn.FILE), "w") as f:
                f.write('{"step": {"names": "nonsense", "gap": 8}}')
            self.assertEqual(cuelearn.step(d), {"gap": 8})


class Grid(unittest.TestCase):
    def test_bar_from_rekordboxs_grid(self):
        """rekordbox plays the song at 70 BPM where the detector hears 140: the bar is rekordbox's (3.43 s)."""
        from unittest import mock
        import beats
        rb = [(i * 60 / 70, i % 4 + 1) for i in range(200)]  # (70 BPM, a beat every 0.857 s)
        g = {"lead": 0.0, "secs": 170.0}
        with mock.patch.object(smartcues, "rb_grid", return_value=rb), \
                mock.patch.object(beats, "analyse", return_value=(g, None)), \
                mock.patch.object(smartcues, "bars", return_value=([i * 60 / 140 * 4 for i in range(99)], 60 / 140)), \
                mock.patch.object(smartcues, "profile", side_effect=lambda W, st, secs: np.zeros((len(st), 4))), \
                mock.patch.object(smartcues.os.path, "isfile", side_effect=lambda f: f == "x.DAT"):
            got = smartcues.analyse("x.mp3", ("x.EXT", "x.DAT"))
        self.assertAlmostEqual(got["bar"], 4 * 60 / 70, places=3)
        self.assertAlmostEqual(got["at"][1] - got["at"][0], got["bar"], places=3)


class Again(unittest.TestCase):
    """A sync never works a cued song out again (a new version, settings learnt). Asked for (redo), the cues The
    Crate put move to the new parts; yours, and ones you renamed or moved on a deck, stay. A song you changed there
    before the redo reached it stays whole (yourwork.py): Add auto cues hands it back, and its other cues move."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for n in ("a.mp3", "b.mp3"):
            open(os.path.join(self.src, n), "wb").close()
        self.old = cues.gather, cues.apply, cues.smart_find, smartcues.points
        cues.apply = fake_apply
        cues.smart_find = lambda dir, src, rels, places, budget, data=None, **k: data

    def tearDown(self):
        cues.gather, cues.apply, cues.smart_find, smartcues.points = self.old
        self.tmp.cleanup()

    def run_sync(self, places, keep=False, bars=False):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart="all", keep=keep,
                         is_open=lambda: False, bars=bars)

    def worked_out(self, pts):
        smartcues.points = lambda path, pssi=None, step=None, **k: {"points": [dict(p) for p in pts], "bar": 1.875,
                                                               "lead": 0, "from": "sound"}

    def again(self, pts):  # (you asked, in the Cue Editor, for both songs)
        self.worked_out(pts)
        for rel in ("a.mp3", "b.mp3"):
            smartcues.redo(self.dir, self.src, rel)

    def test_sync_leaves_cued_songs(self):
        """Every song already cued stays exactly as it is through a new version, learnt settings and a new file."""
        mac, usb = self.placed()
        before = smartcues.load(self.dir)["songs"]
        decks = {p.name: {r: sorted((v["ms"], v["name"]) for v in p.cues(r).values()) for r in ("a.mp3", "b.mp3")}
                 for p in (mac, usb)}
        self.worked_out([{"s": 10.0, "label": "Drop"}])
        self.addCleanup(setattr, smartedit, "FIX", smartedit.FIX)
        smartedit.FIX = 0  # (a later version than the one-time fix of cues off the downbeat: test_smartcues.Upgrade)
        data = smartcues.load(self.dir)
        for s in data["songs"].values():
            s["v"] = smartcues.VERSION - 1
        smartcues.save(self.dir, data)
        cuelearn.save(self.dir, {"step": {"gap": 8}, "style": {"number": True}})
        with open(os.path.join(self.src, "a.mp3"), "wb") as f:
            f.write(b"x")
        smartcues.find(self.dir, self.src, ["a.mp3", "b.mp3"], {})
        after = smartcues.load(self.dir)["songs"]
        for r in ("a.mp3", "b.mp3"):
            self.assertEqual(after[r]["points"], before[r]["points"])
            self.assertEqual({k: after[r].get(k) for k in ("put", "done", "placed", "gone")},
                             {k: before[r].get(k) for k in ("put", "done", "placed", "gone")})
            self.assertEqual(after[r]["v"], smartcues.VERSION)  # (and not looked at again next time)
        self.run_sync([mac, usb])
        self.assertEqual({p.name: {r: sorted((v["ms"], v["name"]) for v in p.cues(r).values())
                                   for r in ("a.mp3", "b.mp3")} for p in (mac, usb)}, decks)

    def placed(self, keep=False):
        data = {"songs": {r: {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "v": smartcues.VERSION,
                              "size": 0, "rb": False} for r in ("a.mp3", "b.mp3")}, "since": 0}
        smartcues.save(self.dir, data)
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb], keep)
        return mac, usb

    def check(self, keep):
        mac, usb = self.placed(keep)
        # on a deck you rename The Crate's Intro on b: it's yours now
        k = next(k for k, v in usb.cues("b.mp3").items() if v["name"] == "Intro")
        usb.have["b.mp3"]["cues"][k] = {**usb.cues("b.mp3")[k], "name": "My intro"}
        new = [{"s": 0.0, "label": "Intro"}, {"s": 45.0, "label": "Drop"}, {"s": 75.0, "label": "Breakdown"}]
        self.again(new)  # the Build-up is gone, the Breakdown new
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual(sorted(song["put"]), ["0", "2"])
        self.assertIn([30.0, "Build-up"], song["gone"])
        self.assertEqual({w[0] for w in song["gone"]}, {30.0})
        self.run_sync([mac, usb], keep)
        for p in (mac, usb):
            self.assertEqual(sorted((v["ms"], v["name"]) for v in p.cues("a.mp3").values()),
                             [(0, "Intro"), (45000, "Drop")], p.name)
        for p in (mac, usb) if keep else (usb,):  # (b: yours since the rename, so the redo that waited let it go)
            self.assertEqual(sorted((v["ms"], v["name"]) for v in p.cues("b.mp3").values()),
                             [(0, "My intro"), (30000, "Build-up"), (45000, "Drop")], p.name)
        self.run_sync([mac, usb], keep)  # (again: nothing more changes)
        self.assertEqual(sorted(v["ms"] for v in mac.cues("a.mp3").values()), [0, 45000])
        data = smartcues.load(self.dir)  # Add auto cues on b: The Crate's own cues move again, your intro stays
        self.assertEqual(smartedit.apply(data, [{"op": "add", "files": ["b.mp3"]}]), 1)
        smartcues.save(self.dir, data)
        smartcues.redo(self.dir, self.src, "b.mp3")
        self.run_sync([mac, usb], keep)
        got = [(v["ms"], v["name"]) for v in usb.cues("b.mp3").values()]
        self.assertIn((0, "My intro"), got)
        self.assertNotIn(30000, [ms for ms, _ in got])

    def test_moves_only_ours(self):
        self.check(False)

    def test_moves_only_ours_kept_in_step(self):
        self.check(True)

    def test_moved_and_renamed(self):
        mac, usb = self.placed()
        self.again([{"s": 0.0, "label": "Intro"}, {"s": 31.875, "label": "Build-up"}, {"s": 46.875, "label": "Drop"}])
        self.run_sync([mac, usb])
        self.assertEqual(sorted((v["ms"], v["name"]) for v in usb.cues("a.mp3").values()),
                         [(0, "Intro"), (31875, "Build-up"), (46875, "Drop")])

    def test_redo_finding_nothing_keeps_the_cues(self):
        mac, usb = self.placed()
        before = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.worked_out([])
        self.assertIsNone(smartcues.redo(self.dir, self.src, "a.mp3"))
        self.assertEqual(smartcues.load(self.dir)["songs"]["a.mp3"], before)

    def test_your_cues_never_touched(self):
        mac, usb = self.placed()
        usb.have["a.mp3"]["cues"]["mine"] = {"ms": 52000, "name": "Drop 2 hit", "kind": "memory"}
        self.again([{"s": 10.0, "label": "Drop"}])
        self.run_sync([mac, usb])
        self.assertIn((52000, "Drop 2 hit"), [(v["ms"], v["name"]) for v in usb.cues("a.mp3").values()])

    def test_not_placed_worked_out_fresh(self):
        smartcues.save(self.dir, {"songs": {"a.mp3": {"points": [dict(p) for p in PTS], "bar": 1.875, "v": 1,
                                                      "size": 0, "rb": False}}})
        self.again([{"s": 10.0, "label": "Drop"}])
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual(song["points"], [{"s": 10.0, "label": "Drop"}])
        self.assertNotIn("put", song)

    def test_learnt_settings_work_uncued_songs_out_again(self):
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in PTS], "bar": 1.875, "v": smartcues.VERSION,
                                                "size": 0, "rb": False} for r in ("a.mp3",)}})
        seen = []
        smartcues.points = lambda path, pssi=None, step=None, **k: seen.append(step) or {
            "points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "from": "sound"}
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        self.assertEqual(seen, [])  # nothing learnt: nothing to do
        cuelearn.save(self.dir, {"step": {"gap": 8}, "style": {"number": True}})
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        self.assertEqual(seen, [{"gap": 8, "number": True}])
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        self.assertEqual(len(seen), 1)
        smartcues.redo(self.dir, self.src, "a.mp3")  # (asked for: the learnt settings again)
        self.assertEqual(seen[-1], {"gap": 8, "number": True})


if __name__ == "__main__":
    unittest.main()


class Learning(unittest.TestCase):
    """Settings › Smart cues: songs marked in the Cue Editor, Learn on them, Reset; the 1.1 Bars start cue."""

    def test_marks_survive_a_learn_running(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            cuelearn.mark(d, "a.mp3")
            sg = Score().song(16)
            ex = [(sg, cuelearn.truth([(0.0, "Intro", 9), (32.0, "Drop 1", 42)], sg["at"]))]

            def fit(examples, start=None, tick=None):  # (marked meanwhile, as you might on the page)
                cuelearn.mark(d, "b.mp3")
                return {**{k: smartcues.STEP[k] for k in cuelearn.CHOICES}, "gap": 8}, {"hit": 9, "wrong": 0, "miss": 0, "extra": 0, "n": 9}
            with mock.patch.object(cuelearn, "fit", side_effect=fit):
                line = cuelearn.learn(d, ex, ["Intro", "Drop 1 (17.1)", "1.1 Bars"])
            self.assertEqual(cuelearn.marked(d), ["a.mp3", "b.mp3"])
            self.assertEqual(cuelearn.load(d)["last"]["line"], line)
            self.assertTrue(cuelearn.load(d)["style"]["start"])
            cuelearn.reset(d)
            self.assertEqual(cuelearn.step(d), {})
            self.assertEqual(cuelearn.marked(d), ["a.mp3", "b.mp3"])  # (marks stay)
            cuelearn.mark(d, "a.mp3", False)
            self.assertEqual(cuelearn.marked(d), ["b.mp3"])

    def test_learn_says_how_far_it_has_got(self):
        """Reading the songs (one of N each), then trying settings (to the end even when it settles early): the page
        shows it while it learns (app.learn_state "progress"), and nothing once it's done (Michael, Dec 14)."""
        from unittest import mock
        import app
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as src:
            for r in ("a.mp3", "b.mp3", "c.mp3"):
                open(os.path.join(src, r), "w").close()
                cuelearn.mark(d, r)
            seen = []
            sg = Score().song(16)
            ex = [(sg, cuelearn.truth([(0.0, "Intro", 9), (32.0, "Drop 1", 42)], sg["at"]))]

            def examples(src_, rels, pssi, mine, tick=None, used=None):
                for n in range(len(rels)):
                    tick(n, len(rels))
                    seen.append(cuelearn.how_far(d))
                return ex, ["Intro", "Drop 1"]
            with mock.patch.object(cuelearn, "examples", side_effect=examples), \
                    mock.patch.object(cuelearn, "pssi_of", return_value={}):
                line = cuelearn.run(d, src)
            self.assertIn("2 of 4 of your cues", line)  # (each song once, not a marked one WEIGHT times)
            reading = [p for p in seen if p and p["step"] == "Reading your songs"]
            self.assertEqual([(p["done"], p["total"]) for p in reading], [(0, 3), (1, 3), (2, 3)])
            got = cuelearn.how_far(d)
            self.assertEqual(got["step"], "Trying settings")
            self.assertEqual(got["done"], got["total"])  # (it settled: the bar ends full)
            self.assertGreater(got["total"], 0)
            with mock.patch.object(app, "DIR", d):
                self.assertIsNone(app.learn_state()["progress"])  # (done: no bar)
                app._learning.acquire()
                try:
                    self.assertEqual(app.learn_state()["progress"], got)
                finally:
                    app._learning.release()

    def test_quick_learn_presses_make_one_learn_and_one_update(self):
        """The Cue Editor's Learn (Michael, Dec 14: "a button ... and then it learns and gets updated"): presses close
        together make one Learn; presses while it learns make one more after it; the update runs once, at the end."""
        import threading, time, types
        from unittest import mock
        import app
        calls, started, gate, updated = [], threading.Event(), threading.Event(), []

        def run(*a, **k):
            calls.append(time.time())
            if len(calls) == 1:
                started.set()
                gate.wait(5)
            return types.SimpleNamespace(stdout='{"line": "ok"}', stderr="")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "DIR", d), \
                mock.patch.object(app.subprocess, "run", side_effect=run), \
                mock.patch.object(app, "dj_run", side_effect=lambda *a: updated.append(1)):
            self.assertTrue(app.learn_go(True, quiet=0.3))
            self.assertTrue(app.learn_go(True, quiet=0.3))  # (a second song, straight after)
            self.assertTrue(app.learn_state()["busy"])
            self.assertTrue(started.wait(5))
            self.assertEqual(len(calls), 1)
            self.assertFalse(app.learn_go())  # (Options' Learn while it learns: "It's learning already.")
            app.learn_go(True, quiet=0.3)
            app.learn_go(True, quiet=0.3)  # (two more while it learns: one more Learn)
            gate.set()
            for _ in range(100):
                if updated:
                    break
                time.sleep(0.05)
            time.sleep(0.3)
            self.assertEqual(len(calls), 2)
            self.assertEqual(updated, [1])
            self.assertFalse(app.learn_state()["busy"])

    def test_the_cue_editors_learn_marks_the_song_and_learns(self):
        from unittest import mock
        import app
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            open(os.path.join(out, "a.mp3"), "w").close()
            with mock.patch.object(app, "DIR", d), mock.patch.object(app, "OUT", out), \
                    mock.patch.object(app, "learn_go") as go:
                self.assertIsNone(app.dj_post("/api/dj/learn", {"op": "teach", "f": "a.mp3"}))
                self.assertEqual(cuelearn.marked(d), ["a.mp3"])
                go.assert_called_once_with(True, quiet=3)
                self.assertEqual(app.dj_post("/api/dj/learn", {"op": "teach", "f": "../x.mp3"}), "not found")

    def test_fit_ticks_up_to_the_most_it_could_try(self):
        sg = Score().song(16)
        ex = [(sg, cuelearn.truth([(0.0, "Intro", 9), (32.0, "Drop 1", 42)], sg["at"]))]
        ticks = []
        cuelearn.fit(ex, None, lambda done, most: ticks.append((done, most)))
        most = ticks[0][1]
        self.assertEqual(most, cuelearn.ROUNDS * sum(len(v) - 1 for v in cuelearn.CHOICES.values()))
        self.assertEqual([t[0] for t in ticks], sorted(t[0] for t in ticks))  # (never goes back)
        self.assertEqual(ticks[-1], (most, most))
        self.assertTrue(all(m == most for _, m in ticks))

    def test_a_progress_file_that_cant_be_read_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(cuelearn.how_far(d))
            with open(os.path.join(d, cuelearn.PROGRESS), "w") as f:
                f.write("{not json")
            self.assertIsNone(cuelearn.how_far(d))
            cuelearn.progress(d, "Reading your songs", 2, 5)
            self.assertEqual(cuelearn.how_far(d), {"step": "Reading your songs", "done": 2, "total": 5})

    def test_yours_leaves_out_the_smart_cues_the_crate_put(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            smartedit_song = {"points": [{"id": "0", "s": 10.0, "label": "Drop 1"}], "put": ["0"], "bar": 2.0}
            with open(os.path.join(d, smartedit.FILE), "w") as f:
                json.dump({"songs": {"a.mp3": smartedit_song}}, f)
            truth = {"hot:A": {"ms": 10000, "name": "Drop 1", "color": "#e62828"},
                     "hot:B": {"ms": 20000, "name": "Drop 2 (11.1)", "color": "#e62828"},
                     "mem:1": {"ms": 30000, "name": "", "color": None}}
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {"a.mp3": {"truth": truth}}}, f)
            self.assertEqual(sorted(c["ms"] for c in cuelearn.yours(d, "a.mp3")), [20000, 30000])
            self.assertEqual(cuelearn.yours(d, "nothing.mp3"), [])

    def test_a_loop_on_a_smart_cue_is_yours(self):
        """The Crate puts no loops: one you made of its cue, still under its name and at its time, is yours."""
        import json
        with tempfile.TemporaryDirectory() as d:
            song = {"points": [{"id": "0", "s": 10.0, "label": "Drop 1"}], "put": ["0"], "bar": 2.0}
            with open(os.path.join(d, smartedit.FILE), "w") as f:
                json.dump({"songs": {"a.mp3": song}}, f)
            cue = {"ms": 10004, "name": "Drop 1", "color": "#e62828"}  # (a hair off: known by its name and time alone)
            truth = {"hot:A": {**cue, "end": 14000}, "hot:B": cue, "hot:C": {**cue, "end": None}}
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {"a.mp3": {"truth": truth}}}, f)
            self.assertEqual([c["pad"] for c in cuelearn.yours(d, "a.mp3")], ["hot:A"])

    def test_learn_with_nothing_marked_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("Mark songs", cuelearn.run(d, d))
            self.assertIn("Mark songs", cuelearn.load(d)["last"]["line"])

    def test_a_song_you_say_not_to_learn_from_stays_out(self):
        """The × on a song ("Don't learn from this song") keeps it out of Learn's other songs too, until it's marked
        again (Codex)."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            cuelearn.mark(d, "a.mp3")
            cuelearn.mark(d, "a.mp3", False)
            with mock.patch.object(cuelearn, "others", return_value={}) as o:
                cuelearn.run(d, d)
            self.assertIn("a.mp3", o.call_args[0][1])
            cuelearn.mark(d, "a.mp3")
            with mock.patch.object(cuelearn, "others", return_value={}) as o:
                cuelearn.run(d, d)
            self.assertEqual(cuelearn.load(d).get("never") or [], [])

    def test_a_mark_made_while_groups_are_read_stays(self):
        """group_more() reads the library (slow): a song marked meanwhile isn't lost when it saves (Codex)."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, {"all": {}, "groups": {"bass": {}}})

            def scan(dir, src):
                cuelearn.mark(dir, "b.mp3")
                return {"a.mp3": "bass"}
            with mock.patch.object(cuelearn, "groups_of", side_effect=scan):
                self.assertEqual(cuelearn.group_more(d, d, ["a.mp3"]).get("a.mp3"), "bass")
            self.assertEqual(cuelearn.marked(d), ["b.mp3"])
            self.assertEqual(cuelearn.load(d)["group_of"], {"a.mp3": "bass"})

    def test_learn_runs_on_the_marked_songs(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.mp3"), "w").close()
            cuelearn.mark(d, "a.mp3")
            cuelearn.mark(d, "gone.mp3")  # (a song no longer there is left out)
            with mock.patch.object(cuelearn, "pssi_of", return_value={}) as ps, \
                    mock.patch.object(cuelearn, "examples", side_effect=lambda *a: (
                        a[5].extend(a[1]), (["x"] * len(a[1]), ["Drop"] * len(a[1])))[1]) as ex, \
                    mock.patch.object(cuelearn, "habits", return_value="Intro 9.1"), \
                    mock.patch.object(cuelearn, "learn", return_value="Learnt") as le:
                self.assertEqual(cuelearn.run(d, d), "Learnt")
            ps.assert_called_once_with(d, ["a.mp3"])
            self.assertEqual(ex.call_args_list[0][0][1], ["a.mp3"])
            le.assert_called_once_with(d, ["x"] * cuelearn.WEIGHT, ["Drop"], ["a.mp3"], (1, 0), "Intro 9.1", ["x"])

    def test_learns_from_every_song_with_cues_you_set(self):
        """Besides the songs you marked: every song with a part cue you set yourself on any deck, never a cue The
        Crate put (in that song or a copy of it in another format), nor a song with only a start cue."""
        import smartcues
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.mp3", "b.mp3", "c.mp3", "d.wav", "d.mp3", "m.mp3"):
                open(os.path.join(d, n), "w").close()
            cuelearn.mark(d, "m.mp3")
            crate = {"points": [{"id": "0", "s": 30.0, "label": "Drop"}], "put": ["0"], "bar": 2.0, "done": ["truth"]}
            smartcues.save(d, {"songs": {"a.mp3": crate, "d.wav": crate}, "since": 0})
            ours = {"ms": 30000, "name": "Drop"}
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {
                    "a.mp3": {"truth": {"hot:A": ours, "hot:B": {"ms": 60000, "name": "drop 2"}}},  # one of yours
                    "b.mp3": {"truth": {"hot:A": {"ms": 900, "name": "1.1Bars"}}},  # a start cue only
                    "c.mp3": {"truth": {"hot:A": {"ms": 12000, "name": "build up"}}},
                    "d.mp3": {"truth": {"hot:A": ours}},  # (The Crate's, carried from its .wav copy)
                    "m.mp3": {"truth": {"hot:A": {"ms": 12000, "name": "Intro"}}}}}, f)
            got = cuelearn.others(d, {"m.mp3"})
            self.assertEqual(sorted(got), ["a.mp3", "c.mp3"])
            self.assertEqual(got["a.mp3"], [{"ms": 60000, "name": "drop 2", "pad": "hot:B"}])
            seen = []
            with mock.patch.object(cuelearn, "pssi_of", return_value={}), \
                    mock.patch.object(cuelearn, "examples", side_effect=lambda *a: (
                        a[5].extend(a[1]), seen.append(list(a[1])), (["x"] * len(a[1]), []))[2]), \
                    mock.patch.object(cuelearn, "habits", return_value=""), \
                    mock.patch.object(cuelearn, "learn", return_value="Learnt") as le:
                cuelearn.run(d, d)
            self.assertEqual(seen, [["m.mp3"], ["a.mp3", "c.mp3"]])
            self.assertEqual(le.call_args[0][1], ["x"] * (cuelearn.WEIGHT + 2))  # (the song you marked counts most)
            self.assertEqual(le.call_args[0][4], (1, 2))

    def test_never_learns_from_a_nameless_cue_of_the_crates(self):
        """One it knows only by its note (cues.nameless_note), as a cue of yours beside it: yours alone is learnt from."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {"a.mp3": {"truth": {"hot:A": {"ms": 30000, "name": ""}, "hot:B": {
                    "ms": 60000, "name": "drop"}, "hot:C": {"ms": 90000, "name": ""}, "hot:D": None}}},
                    "nameless": {"a.mp3": {"hot:A": 30000, "hot:C": 80000, "hot:D": 5}}}, f)
            self.assertEqual([c["pad"] for c in cuelearn.others(d)["a.mp3"]], ["hot:B", "hot:C"])

    def test_habits(self):
        at = lambda bars: [{"bar": b, "kinds": {k}, "name": k} for b, k in bars]  # noqa: E731
        ex = [(None, at([(1, "Start"), (9, "Intro"), (25, "Build-up"), (33, "Drop")])),
              (None, at([(9, "Intro"), (41, "Build-up"), (49, "Drop")])), (None, at([(17, "Intro")]))]
        self.assertEqual(cuelearn.habits(ex), "Intro 9.1, Build-up 8 bars before its Drop")

    def test_learnt_from_only_the_songs_with_your_cues(self):
        from unittest import mock
        import smartcues
        with mock.patch.object(smartcues, "analyse", return_value={"F": [1], "at": []}), \
                mock.patch.object(cuelearn, "truth", return_value=[]):
            took = []
            got, _ = cuelearn.examples("/x", ["mine.mp3", "none.mp3"], {},
                                       lambda rel: [{"ms": 1000, "name": "Drop"}] if rel == "mine.mp3" else [], None, took)
        self.assertEqual((len(got), took), (1, ["mine.mp3"]))

    def test_start_cue_when_learnt(self):
        from unittest import mock
        song = Score().song(16)
        song.update({"bar": 2.0, "lead": 0.0})
        with mock.patch.object(smartcues, "analyse", return_value=song):
            plain = smartcues.points("x.mp3", None, {"grid": "free"})["points"]
            got = smartcues.points("x.mp3", None, {"grid": "free", "start": True})["points"]
        self.assertNotIn("Start", [p["label"] for p in plain])
        if plain[0]["s"] < 1.0:  # (a part already on the first downbeat: no second cue there)
            self.assertEqual(got, plain)
        else:
            self.assertEqual(got[0], {"s": 0.0, "label": "Start"})
        p = {"s": 0.0, "label": "Start"}
        self.assertEqual(smartedit.shown({"bars": True, "bar": 2.0, "points": [p]}, p), "1.1 Bars")
        self.assertEqual(cuelearn.code(smartedit.color(p)), 22)

    def test_learnt_style_turns_the_start_cue_on(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, cuelearn.FILE), "w") as f:
                json.dump({"style": {"start": True, "number": True}}, f)
            self.assertTrue(smartcues.learnt(d)["start"])
            self.assertTrue(smartcues.learnt(d)["number"])

    def test_replace_works_out_with_what_was_learnt(self):
        """Replace in the Cue Editor: stored parts when they're current, else worked out now with the learnt settings."""
        import json
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            stored = {"points": [{"s": 4.0, "label": "Drop"}], "bar": 2.0, "lead": 0.0, "v": smartcues.VERSION, "rb": True,
                      "pst": ""}
            smartcues.save(d, {"songs": {"a.mp3": stored}})
            new = {"points": [{"s": 8.0, "label": "Drop"}], "bar": 2.0, "lead": 0.0, "from": "rekordbox"}
            with mock.patch.object(smartcues, "points", return_value=new) as pt, \
                    mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": ("e", "d")}):
                self.assertEqual(smartcues.fresh(d, d, "a.mp3")["points"], stored["points"])
                pt.assert_not_called()
                with open(os.path.join(d, cuelearn.FILE), "w") as f:
                    json.dump({"step": {"gap": 8}}, f)
                self.assertEqual(smartcues.fresh(d, d, "a.mp3")["points"], new["points"])
                pt.assert_called_once_with(os.path.join(d, "a.mp3"), ("e", "d"), smartcues.learnt(d), own=mock.ANY)
            self.assertEqual(smartcues.load(d)["songs"]["a.mp3"], stored)  # (nothing saved)

    def test_replace_after_learn_on_a_cued_song_works_it_out_again(self):
        """find() moves a cued song's settings tag on without working it out: Replace still works it out anew."""
        import json
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, cuelearn.FILE), "w") as f:
                json.dump({"step": {"gap": 8}}, f)
            tag = json.dumps(smartcues.learnt(d), sort_keys=True)
            stored = {"points": [{"s": 4.0, "label": "Drop"}], "bar": 2.0, "lead": 0.0, "v": smartcues.VERSION,
                      "rb": True, "st": tag, "pst": ""}
            smartcues.save(d, {"songs": {"a.mp3": stored}})
            new = {"points": [{"s": 8.0, "label": "Drop"}], "bar": 2.0, "lead": 0.0}
            with mock.patch.object(smartcues, "points", return_value=new), \
                    mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": ("e", "d")}):
                self.assertEqual(smartcues.fresh(d, d, "a.mp3")["points"], new["points"])

    def test_yours_reads_what_the_cue_editor_shows(self):
        """Cues not kept in step: rekordbox's own; and an edit not carried yet is already in."""
        import json, cueedit
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "dj-settings.json"), "w") as f:
                json.dump({"cues": False}, f)
            alone = {"hot:A": {"ms": 10000, "name": "Intro", "color": "#00e0ff"}}
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {"a.mp3": {"truth": {}, "alone": alone}}}, f)
            self.assertEqual([c["ms"] for c in cuelearn.yours(d, "a.mp3")], [10000])
            edit = {"base": alone, "cues": {**alone, "hot:B": {"ms": 20000, "name": "Drop 1", "color": "#e62828"}}}
            cueedit._write(d, {"a.mp3": edit})
            self.assertEqual(sorted(c["ms"] for c in cuelearn.yours(d, "a.mp3")), [10000, 20000])


class Phrased(unittest.TestCase):
    """The setter on the 8-bar lines, as Michael cues his bass songs (his 12 cued songs, Dec 14)."""
    def song(self, full, hit=None, parts=None, n=96):
        """n bars, quiet except the bars in full (ranges); hit: a bar the bass holds back before (a fake-out)."""
        F = np.zeros((n, 4))
        F[:, 0], F[:, 1], F[:, 2], F[:, 3] = -20, -30, -25, 1.5
        for a, b in full:
            F[a:b, 0], F[a:b, 1], F[a:b, 3] = -6, -6, 4
        if hit is not None:
            F[hit - 2:hit, 1] = -30
        return {"F": F, "at": [10.0 + i * 2.0 for i in range(n + 1)], "parts": parts or [(0, "Intro")], "named": True}

    def labels(self, song, **step):
        return [(cuelearn.barno(p["s"], song["at"]), p["label"]) for p in smartcues.place(song, {"number": True, **step})]

    def test_his_layout(self):
        """1.1 Bars; Build-up the 8 bars before each Drop; Breakdown after a drop; Outro where the full sound ends."""
        song = self.song([(16, 32), (56, 80)])
        self.assertEqual(self.labels(song), [(1.0, "Start"), (9.0, "Build-up 1"), (17.0, "Drop 1"),
                                             (33.0, "Breakdown 1"), (49.0, "Build-up 2"), (57.0, "Drop 2"),
                                             (81.0, "Outro")])

    def test_23_whethan_remix(self):
        """Michael's song (Dec 15): rekordbox's phrases on 4, 12, 20 but its drops on 25 and 65 (bass per bar as the
        analyser hears it). Lines from 1.1: 9.1 for the intro's next phrase, each Build-up the 8 bars before its Drop
        (17.1, 57.1, never 20.1 or 61.1), the Outro on the last full 8 bars, not the 3-bar tail."""
        bass = [-18, -19, -17, -18, -17, -18, -17, -18, -16, -17, -10, -12, -10, -9, -4, -4, -5, -15, -20, -26, -25,
                -24, -24, -29, -2, -2, -3, -2, -2, -2, -3, -2, -1, -1, -3, -2, -1, -1, -2, -3, -1, -2, -2, -2, -3, -2,
                -3, -2, -14, -13, -14, -12, -9, -9, -2, -5, -7, -14, -20, -25, -25, -23, -24, -27, -3, -4, -4, -7, -3,
                -3, -3, -5, -3, -3, -3, -5, -3, -3, -3, -8, -13, -25, -48]
        F = np.zeros((len(bass), 4))
        F[:, 0], F[:, 1], F[:, 2], F[:, 3] = -8, bass, -20, 3
        parts = [(0, "Intro"), (3, "Build-up"), (11, "Build-up"), (19, "Build-up"), (24, "Drop"), (34, "Drop"),
                 (48, "Build-up"), (64, "Drop"), (68, "Drop"), (72, "Outro")]
        song = {"F": F, "at": [i * 2.0 for i in range(len(bass) + 1)], "parts": parts, "named": True}
        self.assertEqual(smartcues.phase(F, parts), 0)
        self.assertEqual(self.labels(song), [(1.0, "Start"), (9.0, "Intro"), (17.0, "Build-up 1"), (25.0, "Drop 1"),
                                             (49.0, "Breakdown 1"), (57.0, "Build-up 2"), (65.0, "Drop 2"),
                                             (73.0, "Outro")])
        self.assertNotIn("Intro", [l for _, l in self.labels(song, nine=False)])

    def take_it_off(self, parts):
        """ALLEYCVT's Take It Off (Dec 15) as the analyser hears it: the bass full from bar 4 to the outro, the
        highs telling the parts apart (low intro, build-ups, then full from 33; a dip 57-64 and 89-104)."""
        F = np.zeros((128, 4))
        F[:, 0], F[:, 1], F[:, 2], F[:, 3] = -12, -5, -12, 3
        F[:4, 1], F[120:, 1] = -30, -30
        F[:4, 2], F[4:16, 2], F[16:32, 2], F[56:64, 2], F[88:104, 2], F[120:, 2] = -30, -21, -16, -18, -18, -28
        F[:4, 0], F[4:32, 0], F[56:64, 0], F[88:104, 0], F[120:, 0] = -30, -18, -16, -16, -24
        return {"F": F, "at": [i * 2.0 for i in range(129)], "parts": parts, "named": True}

    def test_flat_bass_takes_rekordbox_drops(self):
        """A song whose bass is full all through gets its drops from rekordbox's phrases, not just a Start."""
        parts = [(0, "Intro"), (4, "Build-up"), (8, "Build-up"), (16, "Build-up"), (20, "Build-up"),
                 (28, "Build-up"), (32, "Drop"), (48, "Drop"), (56, "Build-up"), (64, "Drop"), (80, "Drop"),
                 (88, "Build-up"), (96, "Build-up"), (100, "Drop"), (104, "Drop"), (120, "Outro")]
        got = self.labels(self.take_it_off(parts))
        self.assertIn((17.0, "Build-up 1"), got)  # (the highs step up 16 bars before the drop: its build-up, Dec 19)
        self.assertIn((33.0, "Drop 1"), got)
        self.assertIn((65.0, "Drop 2"), got)
        self.assertTrue(all((b - 1) % 8 == 0 for b, _ in got), got)
        from unittest import mock
        with mock.patch.object(smartcues, "PADS", 16):  # (every drop with its Build-up takes more than 8 pads: the
            more = self.labels(self.take_it_off(parts))  # eight that matter most go on, FIRST)
        self.assertGreaterEqual(len([l for _, l in more if l.startswith("Drop")]), 3, more)

    def test_flat_bass_without_phrases_goes_by_the_highs(self):
        """No rekordbox phrases: the highs and loudness find the drops, still on the 8-bar lines."""
        got = self.labels(self.take_it_off([(0, "Intro")]))
        drops = [b for b, l in got if l.startswith("Drop")]
        self.assertGreaterEqual(len(drops), 2, got)
        self.assertEqual(drops[0], 33.0, got)
        self.assertTrue(all((b - 1) % 8 == 0 for b, _ in got), got)

    def test_full_bass_drop_still_by_the_bass(self):
        """A plain drop (the bass full only in its drops) is not taken for a flat one."""
        self.assertFalse(smartcues.flat([{"L": 0, "full": False}, {"L": 16, "full": True}, {"L": 32, "full": False},
                                          {"L": 56, "full": True}, {"L": 80, "full": False}], 0))
        self.assertTrue(smartcues.flat([{"L": l, "full": 0 < l < 120} for l in range(0, 128, 8)], 0))

    def test_intro_keeps_its_place_when_pads_are_short(self):
        """Over 8 cues, the 9.1 Intro ranks after Build-up 2 (FIRST), above a second Breakdown or a third Drop."""
        self.assertLess(smartcues.rank("Intro"), smartcues.rank("Breakdown 2"))
        self.assertLess(smartcues.rank("Intro"), smartcues.rank("Drop 3"))
        self.assertGreater(smartcues.rank("Intro"), smartcues.rank("Build-up 2"))

    def test_lines_follow_drops_off_1_1(self):
        """Only rekordbox's drops move the lines, and only when most of them land off 1.1's: a tie stays on 1.1."""
        F = np.zeros((96, 4))
        self.assertEqual(smartcues.phase(F, [(0, "Intro"), (4, "Up"), (20, "Drop"), (60, "Drop")]), 4)
        self.assertEqual(smartcues.phase(F, [(0, "Intro"), (4, "Up"), (16, "Drop"), (36, "Up"), (52, "Drop")]), 0)
        self.assertEqual(smartcues.phase(F, [(0, "Intro"), (3, "Build-up"), (11, "Build-up"), (19, "Build-up")]), 0)

    def test_every_cue_on_the_8_bar_lines(self):
        song = self.song([(16, 32), (48, 72)])
        self.assertTrue(all((b - 1) % 8 == 0 for b, _ in self.labels(song)), self.labels(song))

    def test_fake_out_keeps_the_line_and_the_hit(self):
        """The sound is cut for 2 bars: the cue stays on the line (Drop 1) and the real hit gets its own cue."""
        song = self.song([(18, 32), (56, 80)], hit=18)
        got = self.labels(song)  # (no cut, only a build that goes on over the line: the drop is where the bass comes in)
        self.assertIn((19.0, "Drop 1"), got)
        self.assertIn((11.0, "Build-up 1"), got)
        song["F"][16:18, 0] = -26
        got = self.labels(song)
        self.assertIn((17.0, "Drop 1"), got)
        self.assertIn((19.0, "Drop 1 Hit"), got)
        import smartedit
        self.assertEqual(smartedit.color({"label": "Drop 1 Hit"}), smartedit.HIT)
        self.assertEqual(smartedit.color({"label": "Drop 1"}), smartedit.COLORS["Drop"])

    def test_lines_from_rekordbox_phrase(self):
        """rekordbox's drop after a 4-bar pickup sets the lines: it lands on 21, so they go on 5, 13, 21."""
        song = self.song([(20, 36), (60, 84)], parts=[(0, "Intro"), (4, "Up"), (20, "Chorus")])
        got = self.labels(song)
        self.assertIn((21.0, "Drop 1"), got)
        self.assertTrue(all((b - 5) % 8 == 0 for b, _ in got[1:]), got)

    def test_half_bar_off_grid(self):
        """rekordbox's grid half a bar off the music (its first phrase at -0.5): 1.1 Bars and the lines go with it."""
        song = self.song([(16, 32), (56, 80)], parts=[(-0.5, "Intro"), (15.5, "Chorus")])
        got = self.labels(song)
        self.assertEqual(got[0], (0.5, "Start"))
        self.assertIn((16.5, "Drop 1"), got)

    def test_half_bar_grid_rekordbox_drops_still_vote(self):
        """rekordbox's first phrase half a bar early (a0 -0.5), its drops on its own whole bars: they still set the
        lines (they were all thrown out, the bars counted from a0 never whole, Dec 20)."""
        F = np.zeros((96, 4))
        parts = [(-0.5, "Intro"), (2, "Up"), (18, "Drop"), (34, "Up"), (58, "Drop")]
        self.assertEqual(smartcues.phase(F, parts, smartcues.anchor(parts)), 2)

    def test_drops_that_dont_agree_keep_1_1(self):
        """rekordbox's drops scattered over the lines ("Dabin - Worlds Away"'s on 6, 2, 6, 4), the waveform's first
        drop on 9 + 1: no line has most of them, the waveform's first drop not on the most, so 1.1's own lines hold."""
        song = self.song([(9, 16), (43, 60)])
        for a in (6, 18, 30):  # (some bass under rekordbox's drops: a Drop phrase over none gets no vote)
            song["F"][a:a + 3, 1] = -14
        parts = [(0, "Intro"), (6, "Drop"), (10, "Up"), (18, "Drop"), (24, "Up"), (30, "Drop"), (40, "Up"), (44, "Drop")]
        self.assertEqual(smartcues.rises(song["F"], 3.0), [9, 43])
        self.assertEqual(smartcues.phase(song["F"], parts), 0)
        self.assertEqual(smartcues.phase(np.zeros((96, 4)), parts), 6)  # (rekordbox's alone: its most and first)

    def test_first_drop_a_little_under_the_last(self):
        """The first drop 2.5 dB under the song's fullest ("ARMNHMR - Falling Apart"'s 25): with his learnt full of
        2 dB it is still Drop 1, the bass jumping in from nothing."""
        song = self.song([(24, 32), (56, 80)])
        song["F"][24:32, 0], song["F"][24:32, 1] = -7, -8.5
        got = self.labels(song, full=2.0)
        self.assertIn((25.0, "Drop 1"), got)
        self.assertIn((57.0, "Drop 2"), got)

    def test_drop_out_of_a_verse_with_bass(self):
        """A drop out of a verse that already has some bass ("Tove Lo - Talking Body"'s 37): the bass and loudness
        both step up, so the waveform hears it and the lines go on 5, 13, 21, 29, 37."""
        song = self.song([(36, 52), (68, 84)])
        song["F"][8:36, 0], song["F"][8:36, 1] = -10, -10
        song["F"][52:68, 0], song["F"][52:68, 1] = -10, -10
        self.assertIn(36, smartcues.rises(song["F"], 3.0))
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 4)
        self.assertIn((37.0, "Drop 1"), self.labels(song))

    def test_fake_drop_lines_where_the_bass_dips(self):
        """A build-up with some bass, the sub-bass gone 3 bars, then the drop: the line goes where it dips (Drop 1 on
        16, its Hit on 19), not on the hit. Gone only 2 bars, that's the end of the build (Dec 20, "Champagne Drip -
        Me and You"'s 33): Drop 1 on the drop, 19, its Build-up 8 bars before."""
        song = self.song([(18, 32), (58, 80)])
        song["F"][8:15, 1], song["F"][48:55, 1] = -11, -11
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 7)
        got = self.labels(song)
        self.assertIn((16.0, "Drop 1"), got)
        self.assertIn((19.0, "Drop 1 Hit"), got)
        song["F"][15, 1], song["F"][55, 1] = -11, -11
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 2)
        got = self.labels(song)
        self.assertIn((19.0, "Drop 1"), got)
        self.assertIn((11.0, "Build-up 1"), got)
        self.assertNotIn("Drop 1 Hit", [lab for _, lab in got])

    def test_half_bar_grid_drop_half_in_its_bar(self):
        """rekordbox's grid half a bar off ("MIND G4ME - STUPID BOI"): the drop starts halfway through bar 8, so
        the waveform hears it half in there; its line is the half bar after, Drop 1 on 8.5, not 7.5."""
        song = self.song([(8, 32), (56, 80)], parts=[(-0.5, "Intro")])
        song["F"][7, 1], song["F"][55, 1] = -8, -8
        self.assertIn((8.5, "Drop 1"), self.labels(song))

    def test_one_quiet_bar_before_a_drop_is_no_fake_out(self):
        """One quiet bar before the drop out of a verse is only its gap, not a fake drop's dip ("Maroon 5 - What
        Lovers Do"'s 21, Dec 20: it went on 25): the line is the drop's own."""
        song = self.song([(20, 40), (60, 80)])
        F = song["F"]
        F[12:20, 1], F[52:60, 1] = -10, -10
        F[19, 1], F[59, 1] = -30, -30
        self.assertEqual(smartcues.phase(F, song["parts"]), 4)
        self.assertIn((21.0, "Drop 1"), self.labels(song))

    def test_drop_after_a_short_quiet_intro(self):
        """A drop 7 bars in after a quiet intro is Drop 1, not the beat from the start ("LEVEL UP - Drop That"'s 8,
        Dec 20: it went on 32); nor after a one-bar gap out of a lower intro ("Chris Lorenzo - In This Bih'"'s 7)."""
        song = self.song([(7, 40), (56, 80)], parts=[(0, "Intro"), (7, "Drop"), (39, "Breakdown"), (55, "Drop")])
        self.assertIn((8.0, "Drop 1"), self.labels(song))
        song = self.song([(6, 30), (54, 80)])
        song["F"][0:5, 1] = -10
        song["F"][5, 1] = -30
        self.assertIn((7.0, "Drop 1"), self.labels(song))

    def test_first_drop_four_db_over_its_build(self):
        """A first drop 4.5 dB over its build and 2.5 dB under the song's fullest ("Seven Lions - Light In The
        Dark"'s 50, Dec 20: it went on 74) is Drop 1 with his learnt full of 2, and its next 8 bars at that level stay
        in it (no Breakdown on 57)."""
        song = self.song([(48, 64), (72, 88)])
        F = song["F"]
        F[40:48, 1] = -13
        F[48:64, 1] = -8.5
        got = self.labels(song, full=2.0)
        self.assertIn((49.0, "Drop 1"), got)
        self.assertNotIn(57.0, [x for x, _ in got])

    def test_rekordbox_drop_on_a_step_to_near_full(self):
        """rekordbox's Drop on a line where the bass steps 4 dB up to near full ("Throttle - Cities"'s 9, Dec 20: it
        went on 33, where nothing happens): that block is the drop."""
        song = self.song([], parts=[(-0.25, "Intro"), (8, "Drop"), (16, "Breakdown"), (24, "Up"), (28, "Drop"),
                                    (48, "Breakdown"), (60, "Up"), (64, "Drop")])
        F = song["F"]
        F[0:8, 1], F[8:12, 1], F[12:28, 1], F[28, 1], F[29:48, 1], F[48:64, 1], F[64:80, 1] = -11.5, -7, -10, -30, -6, -11, -6
        F[:, 0] = np.where(F[:, 1] >= -8, -6, -12)
        self.assertEqual(smartcues.phase(F, song["parts"], 0.0, 2.0), 0)
        self.assertIn((9.0, "Drop 1"), self.labels(song, full=2.0))

    def test_rekordbox_drop_over_no_bass_gets_no_vote(self):
        """rekordbox's Drop where the bass hasn't come in yet ("SLANDER - Getting Late"'s 11, its bass 15 dB under)
        sets no line: the waveform's first drop does (19, Dec 20: it went on 15)."""
        song = self.song([(18, 34), (50, 66)], parts=[(0, "Intro"), (11, "Drop"), (16, "Up"), (43, "Drop")])
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 2)
        self.assertIn((19.0, "Drop 1"), self.labels(song))

    def test_waveform_drops_half_a_line_apart_go_by_the_first(self):
        """Only the waveform's drops, on 29 and 57 (lines 4 bars apart, a tie): the first drop's line, not 1.1's
        ("ILLENIUM - Worst Day"'s 29, Dec 20: it went on 33); 1 to 3 bars after 1.1's line it stays a fake-out."""
        song = self.song([(28, 44), (56, 72)])
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 4)
        self.assertIn((29.0, "Drop 1"), self.labels(song))

    def test_first_drop_keeps_its_line_when_the_phrases_shift_later(self):
        """rekordbox's Drop on 25 where the bass steps up, the later drops 2 bars off its lines ("Subtronics -
        Cyclops Rocks"'s 25 and 59, Dec 20: Drop 1 went on 35): the first drop's line."""
        song = self.song([(24, 40), (58, 66), (74, 90)], parts=[(0, "Intro"), (15, "Up"), (24, "Drop"), (40, "Up"),
                                                           (58, "Drop"), (66, "Up"), (74, "Drop")])
        self.assertEqual(smartcues.rises(song["F"], 3.0), [24, 58, 74])  # (most on 2 bars after the lines)
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 0)
        self.assertIn((25.0, "Drop 1"), self.labels(song))

    def test_rekordbox_drop_after_a_short_intro_is_drop_1(self):
        """The bass already in from 1.1, a bit under, then rekordbox's Drop on 5 where it steps up ("SETH DAVID -
        KEYGLOCK26"'s 5, Dec 20: the run counted as the intro, Drop 1 went on 29)."""
        song = self.song([(4, 24), (36, 56)], parts=[(0, "Intro"), (4, "Drop"), (24, "Up"), (36, "Drop")])
        song["F"][0:4, 1] = -12
        self.assertIn((5.0, "Drop 1"), self.labels(song))

    def test_rekordbox_drop_on_a_pumping_bass(self):
        """The bass pumping every other bar, 4 to 5 dB apart, on rekordbox's Drop: by its 2-bar peaks it is full, Drop 1
        ("Surfaces - Good Day"'s 25, Dec 20: its median was just under, Drop 1 went on 57)."""
        song = self.song([(24, 40), (56, 72)], parts=[(0, "Intro"), (8, "Up"), (24, "Drop"), (40, "Up"), (56, "Drop")])
        song["F"][25:40:2, 1] = -13
        self.assertIn((25.0, "Drop 1"), self.labels(song))

    def test_a_drop_out_of_a_long_quiet_intro_is_on_its_own_line(self):
        """16 bars of a quiet bass, two quieter, then the drop: no fake-out (its bass was never near full before),
        the line is the drop's ("CHANEL FLIP"'s 19, Dec 20: it went on 17)."""
        song = self.song([(18, 34), (50, 66)])
        song["F"][2:16, 1], song["F"][16:18, 1] = -16, -19
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 2)

    def test_first_drop_rekordbox_and_the_waveform_agree_on(self):
        """Both hear the first drop on 31, the bass stepping to full there; later drops split between two lines (a
        fake-out on the last): the first drop's line, not 1.1's ("Zedd - Beautiful Now"'s 31, Dec 20: it went on 33)."""
        song = self.song([(30, 46), (66, 82), (98, 106)], n=112,
                         parts=[(0, "Intro"), (22, "Up"), (30, "Drop"), (50, "Up"), (66, "Drop"), (90, "Up"), (98, "Drop")])
        song["F"][94, 1] = -10
        self.assertEqual(smartcues.phase(song["F"], song["parts"]), 6)

    def test_eight_pads_most_important_first(self):
        """More than 8: 1.1, the Drops and their Build-ups and the Outro come before Breakdowns and hits."""
        song = self.song([(16, 24), (40, 48), (64, 72), (88, 96)], n=112)
        got = self.labels(song)
        self.assertEqual(len(got), smartcues.PADS)
        self.assertEqual([b for b, _ in got], sorted(b for b, _ in got))
        names = [l for _, l in got]
        for want in ("Start", "Drop 1", "Build-up 1", "Drop 2", "Build-up 2", "Outro"):
            self.assertIn(want, names)

    def test_full_all_along_gets_an_outro(self):
        # (the beat from bar 1 to the end, nothing to swap into: 1.1 and the last 8 bars to mix out on)
        self.assertEqual(self.labels(self.song([(0, 64)], n=64)), [(1, "Start"), (57, "Outro")])

    def test_eight_pads_unnumbered_keep_the_first_drop(self):
        got = self.labels(self.song([(16, 24), (40, 48), (64, 72), (88, 96)], n=112), number=False)
        self.assertEqual(len(got), 8)
        self.assertIn((17, "Drop"), got)
        self.assertIn((9, "Build-up"), got)

    def test_silent_song_only_1_1(self):
        song = self.song([], n=40)
        song["F"][:] = -120
        self.assertEqual(self.labels(song), [(1, "Start")])

    def test_bars_counted_from_1_1_half_a_bar_early(self):
        song = self.song([(16, 32)], parts=[(-0.5, "Intro"), (15.5, "Drop")])
        song["at"], song["bar"], song["lead"] = [1.0 + i * 2.0 for i in range(97)], 2.0, 0.0
        with mock.patch.object(smartcues, "analyse", return_value=song):
            got = smartcues.points("x.mp3", step={"number": True})
        self.assertEqual(got["down"], 1.0)  # (1.1 is the grid's first downbeat, not rekordbox's phrase before it)
        drop = next(p for p in got["points"] if p["label"] == "Drop 1")
        self.assertEqual((smartedit.bar(got, drop["s"]), drop["s"]), ("17.1", 33.0))
        for p in got["points"]:  # (Dec 26, "You Make Me Feel": every one sat two beats before its bar line)
            self.assertEqual((p["s"] - 1.0) % 2.0, 0.0, p)

    def test_your_own_cues_say_which_1_1_is_right(self):
        """rekordbox's first phrase half a bar early, your 1.1 cue on rekordbox's own bar 1 ("Levity - Postman",
        Dec 24) or none of yours (Dec 26): the auto cues are on the grid's bars, never two beats before them."""
        def got(*own):
            song = self.song([(16, 32)], parts=[(-0.5, "Intro"), (16, "Drop")])
            song["at"], song["bar"], song["lead"] = [1.0 + i * 2.0 for i in range(97)], 2.0, 0.0
            with mock.patch.object(smartcues, "analyse", return_value=song):
                out = smartcues.points("x.mp3", step={"number": True}, own=lambda lead: own)
            return out["down"], next(p["s"] for p in out["points"] if p["label"] == "Drop 1")
        self.assertEqual(got(1.02), (1.0, 33.0))  # (on rekordbox's bar 1: its bars hold)
        self.assertEqual(got(1.02, 17.0, 32.0), (1.0, 33.0))  # (most of yours on its bars)
        self.assertEqual(got(0.0)[0], 0.0)  # (yours half a bar before: as rekordbox's first phrase)
        self.assertEqual(got(), (1.0, 33.0))  # (none of yours: the grid's bars)
        self.assertEqual(got(1.0, 2.0), (1.0, 33.0))  # (one each way)
        self.assertEqual(got(1.5), (1.0, 33.0))  # (on neither)

    def test_your_cues_unreadable_count_from_the_grid(self):
        song = self.song([(16, 32)], parts=[(-0.5, "Intro"), (16, "Drop")])
        song["at"] = [1.0 + i * 2.0 for i in range(97)]
        for own in (lambda lead: 1 / 0, None):
            self.assertEqual(smartcues.by_yours(song, own)["parts"], [(0.0, "Intro"), (16, "Drop")])
        plain = self.song([(16, 32)], parts=[(0, "Intro"), (16, "Drop")])  # (no half bar: yours aren't even read)
        self.assertIs(smartcues.by_yours(plain, lambda lead: 1 / 0), plain)

    def test_a_tempo_that_drifts_still_counts_your_cues_on_its_bars(self):
        """Later bars longer than the first: each cue goes by the bars around it, not by the first bar's length."""
        at = [1.0]
        for i in range(96):
            at.append(at[-1] + 2.0 + i * 0.02)
        self.assertGreater(((at[41] - at[0]) / (at[1] - at[0])) % 1, 0.125)  # (by the first bar's length: off it)
        self.assertFalse(smartcues.half_off([at[41]], at))
        self.assertFalse(smartcues.half_off([at[41], at[60], at[60] + 0.03, at[70]], at))
        self.assertTrue(smartcues.half_off([(at[41] + at[42]) / 2], at))
        self.assertFalse(smartcues.half_off([at[41], (at[60] + at[61]) / 2], at))  # (one each way)
        self.assertFalse(smartcues.half_off([], at))

    def test_a_cue_seen_in_two_libraries_counts_once(self):
        at = [1.0 + i * 2.0 for i in range(97)]
        self.assertFalse(smartcues.half_off([2.0, 2.02, 2.04, 5.0], at))  # (one half a bar off, one on a bar)
        bars = [1.0 + 2 * i for i in range(20)]
        self.assertTrue(smartcues.half_off([2.0, 2.05, 2.1, 3.0], bars))  # (0.1 s from the first is another cue)
        self.assertFalse(smartcues.half_off([2.0, 2.06, 3.0], bars))  # (60 ms, to the millisecond: the same one)

    def test_points_say_what_bar_1_went_by(self):
        def early(parts, *own):
            song = self.song([(16, 32)], parts=parts)
            song["at"], song["bar"], song["lead"] = [1.0 + i * 2.0 for i in range(97)], 2.0, 0.0
            with mock.patch.object(smartcues, "analyse", return_value=song):
                return smartcues.points("x.mp3", step={"number": True}, own=lambda lead: own)["early"]
        half = [(-0.5, "Intro"), (16, "Drop")]
        self.assertEqual(early(half, 1.0), "yours")
        self.assertEqual(early(half), "yours")
        self.assertEqual(early(half, 0.0), "music")
        self.assertEqual(early([(0, "Intro"), (16, "Drop")], 1.0), "")

    def same(self, own, early=None, first=0.0, **over):
        """same_one() for a song on a grid of 2 s bars from 1 s, its first phrase at `first`."""
        have = {"from": "rekordbox", **({} if early is None else {"early": early}), **over}
        rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
        with mock.patch.object(smartcues, "rb_grid", return_value=rb), \
                mock.patch.object(smartcues, "pssi_parts", return_value=([(first, "Intro"), (33.0, "Drop")], 1)):
            return smartcues.same_one(have, ("e", "d"), lambda lead: own), have.get("early")

    def test_points_kept_only_while_your_cues_say_the_same_bar_1(self):
        self.assertEqual(self.same([1.0]), (False, None))  # (from before it was kept: half a bar early, yours isn't)
        self.assertEqual(self.same([1.0], "music"), (False, "music"))
        self.assertEqual(self.same([1.0], "yours"), (True, "yours"))
        self.assertEqual(self.same([], "yours"), (True, "yours"))  # (none of yours: the grid's bars)
        self.assertEqual(self.same([], "music"), (False, "music"))  # (worked out half a bar early before Dec 26)
        self.assertEqual(self.same([0.0], "yours"), (False, "yours"))
        self.assertEqual(self.same([0.0], "music"), (True, "music"))
        self.assertEqual(self.same([]), (False, None))
        self.assertEqual(self.same([1.0], first=1.0), (True, ""))  # (its first phrase on a bar: never asked again)
        self.assertEqual(self.same([1.0], "music", **{"from": "sound"}), (True, "music"))
        short = [(1.0 + i * 0.5, i % 4 + 1) for i in range(32)]  # (8 downbeats: rekordbox's grid isn't gone by)
        for was, want in (("music", (True, "")), (None, (True, "")), ("yours", (False, "yours"))):
            have = {"from": "rekordbox", **({"early": was} if was else {})}
            with mock.patch.object(smartcues, "rb_grid", return_value=short):
                self.assertEqual((smartcues.same_one(have, ("e", "d"), lambda lead: [1.0]), have.get("early")), want)
        with mock.patch.object(smartcues, "rb_grid", side_effect=OSError):
            self.assertIsNone(smartcues.same_one({"from": "rekordbox"}, ("e", "d"), lambda lead: [1.0]))
        self.assertIsNone(smartcues.same_one({"from": "rekordbox"}, None, lambda lead: [1.0]))  # (can't be told now)
        self.assertIsNone(smartcues.same_one({"from": "rekordbox"}, ("e", "d"), lambda lead: 1 / 0))

    def test_your_cues_are_asked_for_with_the_lead_just_heard(self):
        """An MP3 worked out for the first time has no lead saved yet: yours would be read 38 ms off."""
        song = self.song([(16, 32)], parts=[(-0.5, "Intro"), (16, "Drop")])
        song["at"], song["bar"], song["lead"] = [1.0 + i * 2.0 for i in range(97)], 2.0, 0.038
        asked = []
        smartcues.by_yours(song, lambda lead: asked.append(lead) or [1.0])
        self.assertEqual(asked, [0.038])

    def test_on_another_grid_than_rekordboxs_your_cues_leave_bar_1_alone(self):
        """rekordbox's grid is 8 bars or less: the song goes by another, and same_one() has only rekordbox's to go by."""
        song = self.song([(16, 32)], parts=[(-0.5, "Intro"), (16, "Drop")])
        song["at"], song["bar"], song["lead"] = [1.0 + i * 2.0 for i in range(97)], 2.0, 0.0
        there = dict(song, rb=True)
        self.assertIs(smartcues.by_yours(there, lambda lead: [0.0]), there)  # (yours are half a bar off its bars)
        heard = dict(song, rb=False)
        self.assertEqual(smartcues.by_yours(heard, lambda lead: 1 / 0)["parts"][0], (0.0, "Intro"))  # (never asked)
        with mock.patch.object(smartcues, "analyse", return_value=heard):
            self.assertEqual(smartcues.points("a.mp3", own=lambda lead: [1.0])["early"], "")

    def test_stored_points_are_worked_out_again_when_your_cues_say_another_bar_1(self):
        """"Postman": worked out before you set 1.1, so the points stored for it still counted half a bar early."""
        import json
        with tempfile.TemporaryDirectory() as d:
            tag = json.dumps(smartcues.learnt(d), sort_keys=True) if smartcues.learnt(d) else ""
            stored = {"points": [{"s": 0.0, "label": "Start"}], "bar": 2.0, "lead": 0.0, "v": smartcues.VERSION,
                      "rb": True, "st": tag, "pst": tag, "from": "rekordbox"}
            smartcues.save(d, {"songs": {"a.mp3": stored}})
            new = {"points": [{"s": 1.0, "label": "Start"}], "bar": 2.0, "lead": 0.0}
            rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
            def fresh(ms):
                with mock.patch.object(smartcues, "points", return_value=new), \
                        mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": ("e", "d")}), \
                        mock.patch.object(cuelearn, "yours", return_value=[{"ms": ms}] if ms is not None else []), \
                        mock.patch.object(smartcues, "rb_grid", return_value=rb), \
                        mock.patch.object(smartcues, "pssi_parts", return_value=([(0.0, "Intro")], 1)):
                    return smartcues.fresh(d, d, "a.mp3")["points"][0]["s"]
            self.assertEqual(fresh(1000), 1.0)
            self.assertEqual((fresh(0), fresh(None)), (0.0, 1.0))  # (yours say the same: the stored ones; none: afresh)

    def test_auto_cues_shared_from_another_format_are_not_yours(self):
        """The .flac's auto cues are on its .mp3 too (the decks share them): none of them says where bar 1 is."""
        import json
        with tempfile.TemporaryDirectory() as d:
            smartcues.save(d, {"songs": {
                "a.flac": {"points": [{"id": "1", "s": 1.0, "label": "Start"}, {"id": "2", "s": 33.0, "label": "Drop"}],
                           "bar": 2.0, "down": 1.0, "lead": 0, "v": smartcues.VERSION, "done": ["truth"], "put": ["1", "2"]},
                "a.mp3": {"points": [{"id": "1", "s": 0.0, "label": "Start"}], "bar": 2.0, "down": 0.0, "lead": 0,
                          "v": smartcues.VERSION}}})
            song = smartcues.load(d)["songs"]["a.flac"]
            put = {"hot:" + "AB"[i]: {"ms": int(p["s"] * 1000), "name": smartedit.shown(song, p), "color": "#00e0ff"}
                   for i, p in enumerate(song["points"])}
            with open(os.path.join(d, "cues-state.json"), "w") as f:
                json.dump({"tracks": {"a.mp3": {"truth": {**put, "hot:C": {"ms": 9000, "name": "mine", "color": ""}}}}}, f)
            self.assertEqual([c["pad"] for c in cuelearn.yours(d, "a.mp3")], ["hot:C"])

    def test_auto_cues_of_another_format_or_an_earlier_name_are_not_yours(self):
        """The .mp3 has none worked out itself but holds its .flac's; and one renamed since is still The Crate's."""
        import json
        put = {"hot:A": {"ms": 1000, "name": "mine", "color": ""}, "hot:B": {"ms": 32000, "name": "Heavy", "color": ""}}
        song = {"points": [{"id": "1", "s": 32.0, "label": "Drop"}], "down": 0.0, "bar": 2.0, "lead": 0, "put": ["1"],
                "look": {"Drop": {"name": "Peak"}}, "looks": [{"Drop": {"name": "Heavy"}}], "v": smartcues.VERSION}
        for name in ("a.mp3", "a.flac"):
            with tempfile.TemporaryDirectory() as d:
                smartcues.save(d, {"songs": {name: song}})
                with open(os.path.join(d, "cues-state.json"), "w") as f:
                    json.dump({"tracks": {"a.mp3": {"truth": put}}}, f)
                self.assertEqual([c["pad"] for c in cuelearn.yours(d, "a.mp3")], ["hot:A"], name)

    def test_stored_points_that_need_no_check_never_read_rekordboxs_library(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            tag = json.dumps(smartcues.learnt(d), sort_keys=True) if smartcues.learnt(d) else ""
            smartcues.save(d, {"songs": {"a.mp3": {
                "points": [{"s": 0.0, "label": "Start"}], "bar": 2.0, "lead": 0.0, "v": smartcues.VERSION, "rb": True,
                "st": tag, "pst": tag, "from": "rekordbox", "early": ""}}})
            with mock.patch.object(cuelearn, "pssi_of", side_effect=AssertionError("read")):
                self.assertEqual(smartcues.fresh(d, d, "a.mp3")["points"][0]["s"], 0.0)

    def test_free_grid_still_there(self):
        song = self.song([(16, 32), (56, 80)])
        self.assertNotIn("Start", [l for _, l in self.labels(song, grid="free")])


class Ruled(unittest.TestCase):
    """Michael's rule on cues as they are (Dec 15), for a song a fresh look would hear worse: drops stay, each
    Build-up the 8 bars before its Drop, a 9.1 Intro, nothing taken off."""
    def have(self, pts, put=None):
        return {"bar": 2.0, "down": 0.0, "lead": 0, "from": "rekordbox", "done": ["truth"],
                "points": [{"id": str(i), "s": (b - 1) * 2.0, "label": l} for i, (b, l) in enumerate(pts)],
                "put": put if put is not None else [str(i) for i in range(len(pts))]}

    def bars(self, song):
        return [((p["s"] / 2.0) + 1, p["label"], p.get("id")) for p in song["points"]]

    def test_23_kind(self):
        have = self.have([(1, "Intro"), (20, "Build-up 1"), (25, "Drop 1"), (49, "Breakdown"), (61, "Build-up 2"),
                          (65, "Drop 2"), (73, "Outro")])
        got = smartcues.remap(dict(have), smartcues.ruled(have, {"points": []}, {"number": True}))
        self.assertEqual([(b, l) for b, l, _ in self.bars(got)],
                         [(1.0, "Start"), (9.0, "Intro"), (17.0, "Build-up 1"), (25.0, "Drop 1"), (49.0, "Breakdown 1"),
                          (57.0, "Build-up 2"), (65.0, "Drop 2"), (73.0, "Outro")])
        ids = {l: i for _, l, i in self.bars(got)}
        self.assertEqual((ids["Intro"], ids["Build-up 1"], ids["Build-up 2"]), ("0", "1", "4"))  # (the cues move)
        self.assertNotIn(ids["Start"], have["put"])  # (new: waits for a Fill)
        self.assertFalse(got.get("gone"))

    def test_drops_off_the_lines_go_onto_them_and_nothing_goes(self):
        """Dec 17, the hard rule: every cue on 1+8k; where a drop really hit (1 to 3 bars on) stays as its Drop hit."""
        have = self.have([(1, "Intro"), (11, "Build-up 1"), (18, "Drop 1"), (23, "Breakdown"), (46, "Build-up 2"),
                          (51, "Drop 2")])
        got = smartcues.remap(dict(have), smartcues.ruled(have, {"points": []}, {"number": True}))
        b = {l: x for x, l, _ in self.bars(got)}
        self.assertEqual((b["Drop 1"], b["Drop 2"], b["Build-up 1"], b["Build-up 2"], b["Breakdown 1"]),  # (numbered
        # as you number yours, Dec 19)
                         (17.0, 49.0, 9.0, 41.0, 25.0))
        self.assertEqual((b["Drop 1 Hit"], b["Drop 2 Hit"]), (18.0, 51.0))
        self.assertNotIn("Start", b)  # (first drop under 24 bars in: no 9.1 Intro)
        self.assertEqual(len(got["points"]), 8)
        self.assertFalse(got.get("gone"))
        self.assertEqual(smartcues.off_lines(got["points"], 0.0, 2.0), [])

    def test_no_cue_goes_past_the_songs_end(self):
        """An Outro on bar 62 of a 63-bar song goes back to 57.1, not on to 65.1 past the end (Codex)."""
        have = self.have([(1, "Intro"), (9, "Build-up"), (17, "Drop"), (62, "Outro")])
        got = smartcues.ruled(have, {"points": [], "till": 63 * 2.0}, {"number": False})
        self.assertEqual({l: b for b, l, _ in self.bars(got)}["Outro"], 57.0)
        self.assertTrue(all(b <= 62.0 for b, _, _ in self.bars(got)), self.bars(got))

    def test_a_first_drop_with_its_hit_gets_no_second_hit(self):
        """Unnumbered: a Drop off the line that has its "Drop 1 Hit" already doesn't get another one (Codex)."""
        have = self.have([(1, "Intro"), (9, "Build-up"), (18, "Drop"), (19, "Drop 1 Hit")])
        b = [l for _, l, _ in self.bars(smartcues.ruled(have, {"points": []}, {"number": False}))]
        self.assertEqual(b.count("Drop 1 Hit"), 1, b)

    def test_breakdown_only_where_the_fresh_look_agrees(self):
        have = self.have([(1, "Start"), (17, "Build-up 1"), (25, "Drop 1"), (65, "Drop 2"), (81, "Outro")])
        sure = {"points": [{"s": 48.0, "label": "Drop 1"}, {"s": 96.0, "label": "Breakdown 1"},
                           {"s": 128.0, "label": "Drop 2"}]}
        unsure = {"points": [{"s": 96.0, "label": "Breakdown 1"}, {"s": 128.0, "label": "Drop 2"}]}
        b = [l for _, l, _ in self.bars(smartcues.ruled(have, sure, {"number": True}))]
        self.assertIn("Breakdown 1", b)
        self.assertIn("Intro", b)
        b = [l for _, l, _ in self.bars(smartcues.ruled(have, unsure, {"number": True}))]
        self.assertNotIn("Breakdown 1", b)

    def test_only_the_cues_the_crate_put(self):
        have = self.have([(1, "Intro"), (20, "Build-up 1"), (25, "Drop 1")], put=["0", "2"])
        got = smartcues.ruled(have, {"points": []}, {"number": True})
        self.assertNotIn(17.0, [x for x, _, _ in self.bars(got)])  # (its Build-up is yours: it stays out of this)
