"""The beat grid of a song whose cues you set in rekordbox: the one you had in front of you there is the song's, in every
library, and your cues stay where you put them (gridedit.hand, yourwork.hands)."""
import json, os, shutil, struct, tempfile, time, unittest
from unittest import mock

import numpy as np

import anlz, beats, cues, gridedit, rekordbox_usb, safesync, smartcues, tempo, usbroles
from test_yourwork import SONG, Base, Before

STICK, MAC = (140.0, 909.1), (140.0, 280.7)
BEAT = 60000.0 / 140


def on(g, beat):
    return round(g[1] + beat * 60000.0 / g[0])


class Grids:
    """rekordbox here and on the stick, Engine and Serato, with their grids; the cues are a Base test's places."""

    def grids(self, places, usb=STICK, mac=MAC, main="rekordbox"):
        self.places, self.usb = places, os.path.join(self.dir, "X")
        os.makedirs(self.usb, exist_ok=True)
        self.have = {"mac": (*mac, 5), "usb@X": (*usb, 5), "engine@X": (*mac, 5), "serato@X": (*mac, 5)}
        self.main = main
        self.shut = True

    def place(self, name):
        def write(grids, backups):
            for rel, e in grids.items():
                self.have[name] = (e["bpm"], e["ms"], time.time())
        p = gridedit.Place(name, {SONG: self.have[name]}, write, self.shut or name[:3] not in ("mac", "usb"))
        return p

    def grid_run(self, **more):
        job = {"dir": self.dir, "src": self.src, "usb": self.usb, "songs": [{"rel": SONG}], "main": self.main,
               "label": "X", "cues": "X", "is_open": lambda: not self.shut, **more}
        places = self.places
        with mock.patch.object(gridedit, "mac_place", lambda *a: (self.place("mac"), (mock.Mock(), {}))), \
                mock.patch.object(gridedit, "usb_place", lambda *a: (self.place("usb@X"), mock.Mock())), \
                mock.patch.object(gridedit, "engine_place", lambda *a: self.place("engine@X")), \
                mock.patch.object(gridedit, "serato_place", lambda *a: self.place("serato@X")), \
                mock.patch.object(gridedit, "clocks", lambda *a, **k: {}), \
                mock.patch.object(usbroles, "guard", lambda *a, **k: True), \
                mock.patch.object(cues, "gather", lambda *a, **k: (places, [], [])):
            said = gridedit.run(job)
            gridedit.check(job)
        self.assertFalse([l for l in said if "PROBLEM" in l], said)
        return said

    def both_runs(self, want, ms=None, smart="all"):
        """The grid step, then the cues, three times: one grid, his cues to the ms, nothing changed after the first."""
        for i in range(3):
            was = json.dumps([self.have, [p.have for p in self.places]], sort_keys=True)
            said = self.grid_run()
            self.sync(self.places, smart=smart)
            for name, g in self.have.items():
                self.assertTrue(gridedit.same(g[:2], want), (i, name, g, want, said))
            for key, at in (ms or {}).items():
                self.assertEqual([p.cues(SONG)[key]["ms"] for p in self.places], [at] * 4, (i, key))
            if i:
                self.assertEqual(json.dumps([self.have, [p.have for p in self.places]], sort_keys=True), was)
            self.age()


class SetNow(Grids, Base):
    def setUp(self):
        Base.setUp(self)
        self.parts = {f"hot:{k}": {"ms": on(MAC, 32 * i), "name": f"Part {k}", "color": "#305aff"}
                      for i, k in enumerate("ABCDEFGH")}

    def drops(self, i, g):
        self.now(self.places[i])
        his = {"hot:D": on(g, 104), "hot:H": on(g, 232)}
        self.places[i].have[SONG]["cues"].update({k: {"ms": v} for k, v in his.items()})
        return his

    def test_drops_set_on_the_stick_keep_the_sticks_grid(self):
        self.grids(self.four(self.parts))
        self.both_runs(STICK, self.drops(3, STICK))

    def test_drops_set_in_the_macs_library_bring_its_grid_to_the_stick(self):
        self.grids(self.four(self.parts))
        self.both_runs(MAC, self.drops(0, MAC))

    def test_a_cue_taken_off_there_counts_too(self):
        self.grids(self.four(self.parts))
        self.now(self.places[3])
        self.places[3].have[SONG]["cues"].pop("hot:C")
        self.both_runs(STICK)

    def test_a_song_with_no_cue_of_yours_is_as_it_was(self):
        self.grids(self.four(self.parts))
        with mock.patch.object(gridedit, "hands", lambda *a: {}):
            self.grid_run()
        want = dict(self.have)
        for n in (gridedit.CARRY, gridedit.HISTORY, gridedit.CHECK):
            if os.path.exists(os.path.join(self.dir, n)):
                os.remove(os.path.join(self.dir, n))
        self.grids(self.places)
        self.grid_run()
        self.assertEqual({n: g[:2] for n, g in self.have.items()}, {n: g[:2] for n, g in want.items()})
        self.assertEqual(gridedit.load(self.dir), {})

    def test_a_grid_you_move_later_wins(self):
        self.grids(self.four(self.parts))
        his = self.drops(3, STICK)
        self.both_runs(STICK, his)
        new = (140.0, 950.0)
        self.have["mac"] = (*new, time.time() + 5)
        self.both_runs(new, his)

    def test_a_grid_moved_before_the_cue_was_set_on_it_wins_too(self):
        self.grids(self.four(self.parts), usb=MAC)
        self.grid_run()  # (every grid the same, noted)
        self.have["usb@X"] = (*STICK, time.time() - 5)
        self.both_runs(STICK, self.drops(3, STICK))

    def test_a_grid_you_moved_that_your_later_cue_sits_on_stays(self):
        """Moved on the Mac, the cue then set on the stick where that grid is: not the stick's old grid."""
        self.grids(self.four(self.parts), usb=MAC)
        self.grid_run()
        self.have["mac"] = (*STICK, time.time() - 5)
        self.both_runs(STICK, self.drops(3, STICK))

    def test_with_rekordbox_open_the_stick_is_never_written_and_the_mac_gets_it_after(self):
        self.grids(self.four(self.parts))
        his = self.drops(3, STICK)
        self.shut = False
        self.grid_run()
        self.assertEqual((self.have["mac"][:2], self.have["usb@X"][:2]), (MAC, STICK))
        self.shut = True
        self.both_runs(STICK, his)

    def test_a_cue_waiting_for_your_go_keeps_no_grid_back(self):
        self.grids(self.four(self.parts), usb=MAC)
        self.grid_run()
        self.addCleanup(setattr, cues, "GUARD", cues.GUARD)
        cues.GUARD = safesync.guard(self.dir, True)
        for i, ms in ((0, 5000), (3, 7000)):
            self.now(self.places[i])
            self.places[i].have[SONG]["changed"] = time.time()
            self.places[i].have[SONG]["cues"]["hot:D"] = {"ms": ms}
        self.have["usb@X"] = (*STICK, time.time() + 5)
        self.grid_run()
        self.sync(self.places, smart="off")
        for name, g in self.have.items():
            self.assertTrue(gridedit.same(g[:2], STICK), (name, g))
        got = [p.cues(SONG)["hot:D"]["ms"] for p in self.places]
        self.assertEqual((got[0], got[3]), (5000, 7000))  # (both sides of that cue as you left them)

    def test_undo_brings_the_other_grid_back_and_it_stays(self):
        self.grids(self.four(self.parts))
        his = self.drops(3, STICK)
        self.both_runs(STICK, his)
        gridedit.undo(self.dir, SONG)
        self.both_runs(MAC, his)

    def test_engine_as_the_main_app_too(self):
        self.grids(self.four(self.parts), main="engine")
        self.both_runs(STICK, self.drops(3, STICK))

    def test_the_look_changes_no_file(self):
        self.grids(self.four(self.parts))
        self.drops(3, STICK)
        names = ("cues-state.json", "cues-history.json", smartcues.FILE if hasattr(smartcues, "FILE") else "smart-cues.json")
        read = lambda: [open(os.path.join(self.dir, n)).read() for n in names if os.path.exists(os.path.join(self.dir, n))]
        was = read()
        self.grid_run()
        self.assertEqual(read(), was)


class SetBefore(Grids, Before):
    """Set before this version was in, with a run of the older one since."""

    def setUp(self):
        Before.setUp(self)
        self.D, self.H = on(STICK, 104), on(STICK, 232)

    def test_the_sticks_grid_is_still_there(self):
        for names in (self.OURS, None):
            with self.subTest(named=bool(names)):
                self.tearDown()
                self.setUp()
                places, _ = self.older("DH", names)
                self.grids(places)
                self.both_runs(STICK, {"hot:D": self.D, "hot:H": self.H})

    def test_the_older_version_already_wrote_over_the_sticks_grid(self):
        places, _ = self.older("DH")
        self.grids(places, usb=MAC)
        gridedit._keep(self.dir, [{"rel": SONG, "bpm": STICK[0], "ms": STICK[1], "t": time.time(), "why": "usb@X",
                                   "main": True}])
        self.both_runs(STICK, {"hot:D": self.D, "hot:H": self.H})

    def test_a_replaced_grid_your_cues_dont_sit_on_stays_replaced(self):
        self.D, self.H = on(MAC, 104), on(MAC, 232)
        places, _ = self.older("DH")
        self.grids(places, usb=MAC)
        gridedit._keep(self.dir, [{"rel": SONG, "bpm": STICK[0], "ms": STICK[1], "t": time.time(), "why": "usb@X",
                                   "main": True}])
        self.both_runs(MAC, {"hot:D": self.D, "hot:H": self.H})




class Fits(Grids, Base):
    """Cues The Crate set (none of yours) on the stick's grid, and rekordbox on the Mac analysed the song again."""

    def setUp(self):
        Base.setUp(self)
        self.at = [on(STICK, 32 * i) for i in range(1, 8)]
        self.auto = True
        self.grids(None)

    ours, moved = (), ()

    def place(self, name):
        p = super().place(name)
        if name == "engine@X":
            p.ours, p.moved = set(self.ours), set(self.moved)
        p.file = lambda rel: "/ANLZ0000.DAT"
        p.auto, p.cues = (lambda rel: self.auto), (lambda rel: list(self.at))
        return p

    def go(self, **more):
        self.places = []
        return self.grid_run(**more)

    def held(self):
        with open(os.path.join(self.dir, gridedit.CARRY)) as f:
            return json.load(f)[SONG]

    def differ(self):
        with open(os.path.join(self.dir, gridedit.CHECK)) as f:
            return json.load(f)["differ"]

    def all_at(self, want):
        for name, g in self.have.items():
            self.assertTrue(gridedit.same(g[:2], want), (name, g, want))

    def test_a_new_analysis_never_goes_over_the_grid_the_cues_sit_on(self):
        for engine in (MAC, STICK):
            with self.subTest(engine=engine):
                self.tearDown()
                self.setUp()
                self.have["engine@X"] = (*engine, 5)
                was = None
                for i in range(3):
                    said = self.go()
                    for name, g in self.have.items():
                        self.assertTrue(gridedit.same(g[:2], MAC if name == "mac" else STICK), (name, i, said))
                    self.assertIn(json.dumps(self.have), (was or json.dumps(self.have),), (i, said))
                    was = json.dumps(self.have)
                    self.assertTrue(any(SONG in l and "cues sit on" in l for l in said), said)
                    self.assertEqual(self.differ(), [SONG])
                    self.assertEqual(set(self.held()["back"]), {"usb@X"} | ({"engine@X"} if engine == STICK or i else set()) |
                                     ({"serato@X"} if i else set()))

    def test_with_engine_as_the_main_app_rekordbox_on_the_mac_keeps_its_own(self):
        self.main = "engine"
        for i in range(2):
            self.go()
            self.assertEqual([self.have[n][:2] for n in ("mac", "usb@X")], [MAC, STICK])

    def test_undo_gives_the_decks_the_analysis_back_and_it_stays(self):
        self.go()
        self.assertTrue(gridedit.can_undo(self.dir, SONG))
        gridedit.undo(self.dir, SONG)
        for i in range(3):
            self.go()
            self.assertEqual([self.have[n][:2] for n in ("mac", "usb@X", "engine@X", "serato@X")], [MAC, STICK, MAC, MAC])

    def test_a_grid_moved_on_a_deck_after_that_goes_everywhere(self):
        self.go()
        self.have["engine@X"], self.moved = (140.0, 300.0, time.time()), {SONG}
        self.go()
        self.all_at((140.0, 300.0))

    def test_one_stray_cue_makes_no_difference(self):
        self.at.append(on(STICK, 40) + 130)
        self.go()
        self.assertEqual(self.have["usb@X"][:2], STICK)

    def test_a_beat_off_the_bar_is_worse_too(self):
        self.have["mac"] = (STICK[0], STICK[1] + BEAT, 5)
        self.go()
        self.assertEqual(self.have["usb@X"][:2], STICK)

    def test_cues_that_fit_both_or_none_change_nothing_about_it(self):
        for at in ([], [on(MAC, 32), on(MAC, 64)], [on(STICK, 32) + 100]):
            with self.subTest(at=at):
                self.tearDown()
                self.setUp()
                self.at = at
                self.go()
                self.all_at(MAC)
                self.assertNotIn("back", self.held())

    def test_a_grid_you_moved_on_the_mac_goes_everywhere(self):
        self.go()
        self.auto = False
        self.have["mac"] = (140.0, 300.0, time.time())
        self.go()
        self.all_at((140.0, 300.0))
        self.assertNotIn("back", self.held())

    def test_match_them_gives_every_app_the_grid_the_cues_sit_on(self):
        self.go()
        gridedit.check_put(self.dir, match=True)
        self.go()
        self.all_at(STICK)
        was = json.dumps(self.have)
        self.go()
        self.assertEqual((json.dumps(self.have), self.differ()), (was, []))
        gridedit.undo(self.dir, SONG)
        self.go()
        self.assertEqual(self.have["mac"][:2], MAC)

    def test_no_other_step_puts_that_analysis_in(self):
        self.go()
        self.assertEqual(list(gridedit.back(self.dir)[SONG]), ["usb@X"])
        self.assertNotIn(SONG, gridedit.carried(self.dir))
        dat = os.path.join(self.dir, "ANLZ0000.DAT")
        new = {"bpm": MAC[0], "first": MAC[1] / 1000 - beats.LATE, "bar": 0, "lead": 0.0, "secs": 200}
        old = dict(new, first=STICK[1] / 1000 - beats.LATE)
        with open(dat, "wb") as f:
            f.write(anlz.files(new, np.zeros((3000, 5), np.float32), "/x/a.wav")[0])
        s = {"rel": SONG, "size": 5, "mtime": 7, "own_grid": old}
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({SONG: {"bpm": 140.0, "from": "rekordbox", "size": 5, "mtime": 7, "grid": old}}, f)

        def settled():
            with mock.patch.object(rekordbox_usb, "mac", lambda *a, **k: {SONG: {"anlz": dat, "bpm": 14000}}):
                tempo.settle({"dir": self.dir, "src": self.src, "usb": "", "songs": [dict(s)]})
            return tempo.load(self.dir)[SONG]["grid"]["first"]
        self.assertAlmostEqual(settled(), old["first"], places=3)
        os.remove(os.path.join(self.dir, gridedit.CARRY))
        self.assertNotAlmostEqual(settled(), old["first"], places=1)

    def test_a_row_the_crate_wrote_on_the_decks_gets_it_from_the_settled_grid(self):
        """The Mac's analysis reached Engine in an earlier run: The Crate's own row plays the stick's grid again."""
        self.ours = {SONG}
        s = {"rel": SONG, "size": 5, "mtime": 7}
        for path, g in ((os.path.join(self.dir, "ANLZ0000.DAT"), MAC), (os.path.join(self.usb, "ANLZ0000.DAT"), STICK)):
            new = {"bpm": g[0], "first": g[1] / 1000 - beats.LATE, "bar": 0, "lead": 0.0, "secs": 200}
            with open(path, "wb") as f:
                f.write(anlz.files(new, np.zeros((3000, 5), np.float32), "/x/a.wav")[0])
            s["own_grid"] = new if g == MAC else s["own_grid"]
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({SONG: {"bpm": 140.0, "from": "rekordbox", "size": 5, "mtime": 7, "grid": s["own_grid"]}}, f)
        mac = {SONG: {"anlz": os.path.join(self.dir, "ANLZ0000.DAT"), "bpm": 14000}}

        def run(n=2):  # (twice: Engine DJ was open the first time, its row still waits)
            for _ in range(n):
                self.go()
            with mock.patch.object(rekordbox_usb, "mac", lambda *a, **k: mac):
                tempo.settle({"dir": self.dir, "src": self.src, "usb": self.usb, "songs": [dict(s)]})
            g = tempo.load(self.dir)[SONG]["grid"]  # (what engine.py writes in The Crate's own row)
            self.have["engine@X"] = (g["bpm"], round((g["first"] + beats.LATE) * 1000 + (-g["bar"] % 4) * BEAT, 1), 5)
            return self.have["engine@X"][:2]
        for i in range(3):
            self.assertTrue(gridedit.same(run(), STICK), i)
        self.assertEqual(len([r for r in gridedit.history(self.dir) if r["why"] == "engine@X"]), 1)
        gridedit.undo(self.dir, SONG)
        for i in range(3):
            self.assertTrue(gridedit.same(run(), MAC), i)
        self.assertEqual((self.have["mac"][:2], self.have["usb@X"][:2]), (MAC, STICK))


class Analysed(unittest.TestCase):
    def test_a_grid_rekordbox_analysed_is_told_from_one_moved(self):
        g = {"bpm": 140.0, "first": 0.25, "bar": 0, "lead": 0.0, "secs": 60}
        dat, ext = anlz.files(g, np.zeros((3000, 5), np.float32), "/x/a.wav")
        q = rekordbox_usb.part(dat, b"PQTZ")
        n = struct.unpack(">I", q[20:24])[0]
        ends = q[24:32] + q[24 + 8 * (n - 1):32 + 8 * (n - 1)]
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "ANLZ0000.DAT")

        def told(tag, q=dat):
            for part, data in (("DAT", q), ("EXT", ext + tag)):
                with open(p[:-3] + part, "wb") as f:
                    f.write(data)
            return gridedit.analysed(p)
        own = b"PQT2" + struct.pack(">II", 56, 56) + b"\0" * 12 + ends + struct.pack(">I", n) + b"\0" * 12
        self.assertTrue(told(own))
        self.assertFalse(told(b""))  # (taken out: moved, or The Crate's)
        self.assertFalse(told(own[:24] + b"\0" * 32))  # (left empty)
        moved = anlz.files(dict(g, first=0.31), np.zeros((3000, 5), np.float32), "/x/a.wav")[0]
        self.assertFalse(told(own, moved))  # (moved since: the two say different things)
        os.remove(p[:-3] + "EXT")
        self.assertFalse(gridedit.analysed(p))


for n in [n for n in dir(Before) if n.startswith("test_")]:
    setattr(SetBefore, n, None)

if __name__ == "__main__":
    unittest.main()
