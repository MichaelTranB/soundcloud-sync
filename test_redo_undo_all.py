"""Undo of Redo auto cues puts back every cue the redo replaced (Dec 20): a pad that more than one run since the Redo
wrote (test_cue_redo has the real runs), a run that couldn't write every place. And no cue time a library can't
hold is ever written (the USB's "'I' format requires 0 <= number <= 4294967295"). Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_redo_undo_all

Libraries are in memory (test_smartcues.Fake): nothing of yours is read or written."""
import os, struct, sys, tempfile, time, unittest
from unittest import mock

import cues, smartcues, smartedit
from test_smartcues import Fake, fake_apply

HIS = {"hot:A": {"ms": 168, "name": "Intro (1.1)", "color": "#00e0ff"},
       "hot:B": {"ms": 60023, "name": "Build-up 1 (33.1)", "color": "#ff127b"}}
RUN1 = {"hot:A": {"ms": 168, "name": "Intro (1.1)", "color": "#00e0ff"},
        "hot:B": {"ms": 45023, "name": "Build-up (25.1)", "color": "#c3af04"}}
RUN2 = {"hot:A": {"ms": -1772, "name": "Intro (1.1)", "color": "#00e0ff"},
        "hot:B": {"ms": 45023, "name": "Build-up (25.1)", "color": "#c3af04"}}


class Chain(unittest.TestCase):
    """cues-history.json as it was on Dec 20: two runs since the Redo wrote the same pads, the newest alone can't
    put them back (the place no longer holds its "new")."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        open(os.path.join(self.src, "a.mp3"), "wb").close()
        self.old = cues.gather, cues.apply
        cues.apply = fake_apply

    def tearDown(self):
        cues.gather, cues.apply = self.old
        self.tmp.cleanup()

    def history(self, now, usb_new=RUN2):
        stamp = lambda s: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s))  # noqa: E731
        song = {"points": [{"id": "0", "s": 0.168, "label": "Intro"}], "re": 5, "v": 5, "done": ["truth"]}
        ch = lambda place, old, new, redo=True: [  # noqa: E731
            {"rel": "a.mp3", "place": place, "key": k, "old": old.get(k), "new": new.get(k), **({"redo": True} if redo else {})}
            for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
        runs = [{"time": stamp(now - 7200), "changes": ch("mac", {}, HIS, False), "truth": {}},  # (before the Redo)
                {"time": stamp(now - 60), "changes": ch("mac", HIS, RUN1) + ch("usbdb@X", HIS, RUN1),
                 "truth": {"a.mp3": dict(HIS)}, "redone": {"a.mp3": song}},
                {"time": stamp(now - 30), "changes": ch("mac", RUN1, RUN2) + ch("usbdb@X", RUN1, usb_new),
                 "truth": {"a.mp3": dict(RUN1)}, "redone": {"a.mp3": {**song, "re": 6}}}]
        cues.save(os.path.join(self.dir, "cues-history.json"), runs)
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {"a.mp3": {
            "truth": dict(RUN2), "mac": dict(RUN2), "usbdb@X": dict(RUN2)}}})
        smartcues.save(self.dir, {"songs": {"a.mp3": {**song, "re": 6, "points": [{"id": "0", "s": -1.772,
                                                                                   "label": "Intro"}]}}})

    def places(self, mac, usb, usb_ok=True):
        places = [Fake("mac", "mac", {"a.mp3": mac}), Fake("usbdb@X", "usbdb", {"a.mp3": usb}, writable=usb_ok)]
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return places

    def test_every_pad_any_run_since_wrote_goes_back_to_his(self):
        now = time.time()
        self.history(now)
        mac, usb = self.places(dict(RUN2), dict(RUN1))  # (the USB kept run 1's: its write in run 2 failed)
        said = cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        self.assertEqual(mac.cues("a.mp3"), HIS)
        self.assertEqual(usb.cues("a.mp3"), HIS)
        self.assertIn("put back as they were", said)
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        self.assertEqual(state["tracks"]["a.mp3"]["truth"], HIS)  # (the next run keeps them: truth and bases agree)
        self.assertEqual(state["tracks"]["a.mp3"]["mac"], HIS)
        song = smartedit.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual(song["re"], smartedit.VERSION)  # (as before the first redo, not redone again)
        self.assertEqual(song["points"][0]["s"], 0.168)
        runs = cues.load(os.path.join(self.dir, "cues-history.json"), [])
        self.assertTrue(all(r.get("undone") for r in runs[1:]))
        self.assertFalse(runs[0].get("undone"))  # (a run before the Redo is not this Undo's)
        self.assertEqual(cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120),
                         "nothing to undo")

    def test_a_pad_he_set_since_stays_and_keeps_his_shared_cue(self):
        now = time.time()
        self.history(now)
        mine = {"ms": 90000, "name": "Mine", "color": "#ffffff"}
        mac, usb = self.places({**RUN2, "hot:B": mine}, {**RUN2, "hot:B": mine})
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        state["tracks"]["a.mp3"]["truth"]["hot:B"] = mine
        cues.save(os.path.join(self.dir, "cues-state.json"), state)
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        self.assertEqual(mac.cues("a.mp3"), {"hot:A": HIS["hot:A"], "hot:B": mine})
        self.assertEqual(usb.cues("a.mp3"), {"hot:A": HIS["hot:A"], "hot:B": mine})
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        self.assertEqual(state["tracks"]["a.mp3"]["truth"]["hot:B"], mine)

    def test_a_nameless_cue_put_back_is_the_crates_again(self):
        """Its mark (cues.nameless_note) from before the first run comes back with it; another song's stays noted."""
        now, bare = time.time(), {"ms": 70000, "name": "", "color": ""}
        self.history(now)
        path = os.path.join(self.dir, "cues-history.json")
        runs = cues.load(path, [])
        runs[1]["truth"]["a.mp3"]["hot:C"] = bare
        runs[1]["changes"] += [{"rel": "a.mp3", "place": p, "key": "hot:C", "old": bare, "new": None, "redo": True}
                               for p in ("mac", "usbdb@X")]
        runs[1]["nameless"] = {"a.mp3": {"hot:C": 70000}, "b.mp3": {"hot:A": 1000}}
        runs[2]["nameless"] = {"a.mp3": {"hot:C": 80000}}
        cues.save(path, runs)
        with mock.patch.object(sys, "path", [os.path.join(os.path.dirname(os.path.abspath(cues.__file__)), "tools")] + sys.path):
            import restore_cues  # (it puts runs together from more than one history: the marks with them)
        self.assertEqual([r.get("nameless") for r in restore_cues.merged([path, path], "")], [r.get("nameless") for r in runs])
        self.places(dict(RUN2), dict(RUN2))
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        self.assertEqual(state["tracks"]["a.mp3"]["truth"], {**HIS, "hot:C": bare})
        self.assertEqual(state.get("nameless"), {"a.mp3": {"hot:C": 70000}})
        self.assertEqual([r.get("nameless") for r in cues.load(path, [])[1:]], [{"b.mp3": {"hot:A": 1000}}, {}])

    def test_a_place_that_cant_be_written_keeps_the_runs_for_the_next_undo(self):
        now = time.time()
        self.history(now)
        mac, usb = self.places(dict(RUN2), dict(RUN2), usb_ok=False)
        said = cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        self.assertIn("wait until their library can be written", said)
        self.assertEqual(mac.cues("a.mp3"), HIS)
        runs = cues.load(os.path.join(self.dir, "cues-history.json"), [])
        self.assertFalse(any(r.get("undone") for r in runs))  # (nothing given up: the next Undo finishes it)
        usb.writable = True
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        self.assertEqual(usb.cues("a.mp3"), HIS)
        self.assertEqual(mac.cues("a.mp3"), HIS)


    def restore(self, runs, state):
        """tools/restore_cues.py's way: every change of the runs since, in one chain."""
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {"a.mp3": state}})
        smartcues.save(self.dir, {"songs": {}})
        return cues.undo_run(self.dir, self.src, "", cues.chain(runs, {"a.mp3"}, every=True), None, lambda: False)

    def test_the_shared_cues_go_back_to_before_the_first_run_a_recolour_too(self):
        """Dec 20: the recolour at 00:50 (no redo) came before the redo of the song: the shared cues go back to his,
        as the libraries do, not to the recoloured copy the redo's run kept (the next sync would put it back)."""
        recol = {**HIS, "hot:B": {**HIS["hot:B"], "color": "#c3af04"}}
        ch = lambda place, old, new, redo: [  # noqa: E731
            {"rel": "a.mp3", "place": place, "key": k, "old": old.get(k), "new": new.get(k), **({"redo": True} if redo else {})}
            for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
        runs = [{"time": "2026-12-20 00:50:08", "changes": ch("mac", HIS, recol, False) + ch("usbdb@X", HIS, recol, False),
                 "truth": {"a.mp3": dict(HIS)}},
                {"time": "2026-12-20 01:43:47", "changes": ch("mac", recol, RUN1, True) + ch("usbdb@X", recol, RUN1, True),
                 "truth": {"a.mp3": dict(recol)}, "redone": {"a.mp3": {"points": [], "re": 5}}}]
        mac, usb = self.places(dict(RUN1), dict(RUN1))
        out, ok = self.restore(runs, {"truth": dict(RUN1), "mac": dict(RUN1), "usbdb@X": dict(RUN1)})
        self.assertTrue(ok, out)
        self.assertEqual(mac.cues("a.mp3"), HIS)
        self.assertEqual(usb.cues("a.mp3"), HIS)
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        self.assertEqual(state["tracks"]["a.mp3"]["truth"], HIS)

    def test_a_pad_he_set_since_in_one_library_stays_in_every_library(self):
        """A cue he set since in rekordbox alone (the USB not synced yet): no library's copy of it goes back, so the
        next sync takes his, never the older one over it."""
        now = time.time()
        self.history(now)
        mine = {"ms": 90000, "name": "Mine", "color": "#ffffff"}
        mac, usb = self.places({**RUN2, "hot:B": mine}, dict(RUN2))
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["a.mp3"], since=now - 120)
        self.assertEqual(mac.cues("a.mp3"), {"hot:A": HIS["hot:A"], "hot:B": mine})
        self.assertEqual(usb.cues("a.mp3"), {"hot:A": HIS["hot:A"], "hot:B": RUN2["hot:B"]})
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        self.assertEqual(state["tracks"]["a.mp3"]["truth"]["hot:A"], HIS["hot:A"])
        self.assertNotEqual(state["tracks"]["a.mp3"]["truth"]["hot:B"], HIS["hot:B"])

    def test_a_library_that_only_caught_up_keeps_what_every_library_holds(self):
        """Dec 20 02:46: a run that only caught the USB's analysis files up to what rekordbox holds. Its "before" is
        an older run's: going back would put a stale cue (an earlier redo's) on the USB alone."""
        ch = lambda place, old, new, redo: [  # noqa: E731
            {"rel": "a.mp3", "place": place, "key": k, "old": old.get(k), "new": new.get(k), **({"redo": True} if redo else {})}
            for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
        for runs in ([{"time": "2026-12-20 02:46:05", "changes": ch("usbdb@X", RUN1, HIS, False), "truth": {}}],
                     [{"time": "2026-12-20 02:00:06", "changes": ch("mac", HIS, RUN1, True), "truth": {"a.mp3": dict(HIS)},
                       "redone": {"a.mp3": {"points": [], "re": 5}}},
                      {"time": "2026-12-20 02:06:25", "changes": ch("mac", RUN1, HIS, False), "truth": {}},
                      {"time": "2026-12-20 02:46:05", "changes": ch("usbdb@X", RUN1, HIS, False), "truth": {}}]):
            mac, usb = self.places(dict(HIS), dict(HIS))
            self.restore(runs, {"truth": dict(HIS), "mac": dict(HIS), "usbdb@X": dict(HIS)})
            self.assertEqual(mac.cues("a.mp3"), HIS)
            self.assertEqual(usb.cues("a.mp3"), HIS)
            state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
            self.assertEqual(state["tracks"]["a.mp3"]["truth"], HIS)


class NoBadTimes(unittest.TestCase):
    """A cue before the song's start (or past what a file holds) is never written, and never stops the rest."""

    def test_no_library_but_engine_holds_a_cue_before_its_start(self):
        for place in ("mac", "usbdb", "usbanlz"):
            self.assertIsNone(cues.project(place, "hot:A", {"ms": -1772, "name": "Intro"}, "a.mp3"))
            self.assertEqual(cues.project(place, "hot:A", {"ms": 0, "name": "Intro"}, "a.mp3")["ms"], 0)

    def test_the_usb_analysis_file_leaves_out_a_bad_time_and_keeps_the_rest(self):
        head = b"PMAI" + struct.pack(">II", 28, 28) + bytes(16)
        some = {"hot:A": {"ms": -1772, "name": "Intro"}, "hot:B": {"ms": 45023, "name": "Drop"},
                "mem:1": {"ms": 1, "end": 2 ** 33}}
        got = cues.anlz_apply(head, some, True)
        self.assertIn(b"PCOB", got)
        self.assertEqual(got.count(b"PCP2"), 1)  # (hot:B alone; the .EXT's old list holds only hot cues D to H)
        self.assertEqual(struct.unpack(">I", got[8:12])[0], len(got))
        got = cues.anlz_apply(head, some, False)
        self.assertEqual(got.count(b"PCPT"), 1)  # (the .DAT: hot:B alone)
        self.assertEqual(struct.unpack(">I", got[8:12])[0], len(got))

    def test_the_8_bar_lines_never_put_a_cue_before_1_1(self):
        size = 1.94
        have = {"bar": size, "down": 0.168, "put": ["0", "1"], "points": [{"id": "0", "s": 1.219, "label": "Intro"},
                                                       {"id": "1", "s": 0.168 + 15 * size, "label": "Drop 1"}]}
        got = {"points": [{"s": 0.168 + 15 * size, "label": "Drop 1"}]}  # (the fresh look's drop on the 7th's line)
        out = smartcues.ruled(have, got)
        self.assertTrue(out and all(p["s"] >= 0 for p in out["points"]), out)


if __name__ == "__main__":
    unittest.main()
