"""Safe sync (safesync.py): Send to decks' "What will change" sheet and every sync's restore point.
  1. a cue two apps changed, where the newer edit would replace yours, waits for your Go (in every place), and
     asks again on every run until you say Go (never a loop that writes it); "Don't ask again for cues": it goes
  2. the playlists a sync would change are counted from the ones it last sent
  3. every sync is a row of Sync history; Undo puts rekordbox, the USB's libraries, Engine DJ and The Crate's
     Serato crates back as they were before it, Redo takes the Undo back; never with a DJ app open
  4. after an Undo the automatic syncs wait for your press (a day at most), so it isn't redone behind your back
  5. the sheet's asks are options that never start a sync
  6. Serato hot cues you set or moved in Serato come into the shared cues (so every other app gets them)"""
import json, os, shutil, tempfile, time, unittest
from unittest import mock

import cues, dj, safesync

REL = "song.aiff"
A = {"ms": 4000, "name": "Deck"}


def place(name, kind, have, t=1.0):
    return cues.Place(name, kind, {REL: {"cues": {k: cues.project(kind, k, v, REL) for k, v in have.items()},
                                         "time": t, "times": {}}}, True)


class Guarded(unittest.TestCase):
    """1: the cue of yours a newer edit would replace."""

    def setUp(self):
        self.was = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", self.was)

    def both_changed(self):
        mac, eng = place("mac", "mac", {"hot:A": A}), place("engine@LEXAR", "engine", {"hot:A": A})
        truth = {"hot:A": dict(A)}
        bases = {p.name: {"hot:A": cues.project(p.kind, "hot:A", A, REL)} for p in (mac, eng)}
        mac.have[REL]["cues"]["hot:A"] = cues.project("mac", "hot:A", {"ms": 8000, "name": "Mine"}, REL)
        mac.have[REL]["times"]["hot:A"] = 10.0
        eng.have[REL]["cues"]["hot:A"] = cues.project("engine", "hot:A", {"ms": 12000, "name": "Deck"}, REL)
        eng.have[REL]["times"]["hot:A"] = 20.0
        return [mac, eng], truth, bases

    def test_a_cue_of_yours_waits_and_is_asked_again_until_go(self):
        for run in range(3):  # (every run: still held, nothing written, no loop)
            cues.GUARD = safesync.Guard()
            places, truth, bases = self.both_changed()
            w, _ = cues.merge(REL, places, truth, bases, [], set(), {})
            self.assertEqual(w, {}, run)
            self.assertEqual(truth["hot:A"], A)
            self.assertEqual(cues.GUARD.held, {(REL, "hot:A")})
            f = cues.GUARD.found[0]
            self.assertEqual((f["win"]["app"], [x["app"] for x in f["lose"]]), ("Engine DJ", ["rekordbox"]))
        cues.GUARD = safesync.Guard(ok={f["sig"]})  # Go: the newer edit wins, as without asking
        places, truth, bases = self.both_changed()
        w, _ = cues.merge(REL, places, truth, bases, [], set(), {})
        self.assertEqual(truth["hot:A"]["ms"], 12000)
        self.assertIn("hot:A", w["mac"])
        self.assertFalse(cues.GUARD.held)

    def test_dont_ask_again_for_cues_and_counting_never_hold(self):
        for g in (safesync.Guard(ask=False), safesync.Guard(plan=True)):
            cues.GUARD = g
            places, truth, bases = self.both_changed()
            cues.merge(REL, places, truth, bases, [], set(), {})
            self.assertEqual(truth["hot:A"]["ms"], 12000)
            self.assertFalse(g.held)
            self.assertEqual(len(g.found), 1)  # (still listed on the sheet)

    def test_one_app_changing_a_cue_never_asks(self):
        cues.GUARD = safesync.Guard()
        places, truth, bases = self.both_changed()
        places[0].have[REL]["cues"]["hot:A"] = bases["mac"]["hot:A"]  # (only Engine changed it)
        cues.merge(REL, places, truth, bases, [], set(), {})
        self.assertEqual(truth["hot:A"]["ms"], 12000)
        self.assertEqual(cues.GUARD.found, [])

    def test_a_new_edit_is_a_new_question(self):
        s1 = safesync.sig(REL, "hot:A", [("mac", {"ms": 8000})])
        self.assertEqual(s1, safesync.sig(REL, "hot:A", [("mac", {"ms": 8000})]))
        self.assertNotEqual(s1, safesync.sig(REL, "hot:A", [("mac", {"ms": 9000})]))


class Records(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_held_then_go_holds_a_day(self):
        g = safesync.Guard()
        g.check(REL, "hot:A", ("engine@LEXAR", {"ms": 1}), [("mac", {"ms": 2})])
        safesync.held_put(self.d, "LEXAR", g)
        got = safesync.held(self.d)
        self.assertEqual([(x["rel"], x["usb"]) for x in got], [(REL, "LEXAR")])
        safesync.approve(self.d, [got[0]["sig"]])
        self.assertIn(got[0]["sig"], safesync.guard(self.d).ok)
        safesync.held_put(self.d, "LEXAR", safesync.Guard())  # (a run with nothing held clears the chip)
        self.assertEqual(safesync.held(self.d), [])
        t0 = time.time()
        with mock.patch.object(safesync.time, "time", lambda: t0 + safesync.OK_FOR + 5):
            self.assertNotIn(got[0]["sig"], safesync.guard(self.d).ok)  # (then a sync asks again)

    def test_playlists_changed_count_from_what_was_sent(self):
        lists = [("House", [{"rel": "a.aiff"}, {"rel": "b.aiff"}]), ("Techno", [{"rel": "c.aiff"}])]
        mine = [(1, "Gig", ["a.aiff"])]
        self.assertEqual(safesync.lists_changed(self.d, lists, mine, known=["House"]), 1)  # (no record yet)
        safesync.lists_sent(self.d, lists, mine)
        self.assertEqual(safesync.lists_changed(self.d, lists, mine), 0)
        lists[1][1].append({"rel": "d.aiff"})
        self.assertEqual(safesync.lists_changed(self.d, lists, [(1, "Gig", ["a.aiff", "b.aiff"])]), 2)
        safesync.lists_sent(self.d, lists, None)  # (a run that couldn't read your playlists keeps their record)
        self.assertEqual(safesync.lists_changed(self.d, lists, mine), 0)

    def test_status_asks_default_on(self):
        st = safesync.status(self.d, {"askCues": False})
        self.assertEqual(st["ask"], {"adds": True, "cues": False, "lists": True})
        self.assertEqual((st["rows"], st["held"], st["paused"]), ([], [], False))


class History(unittest.TestCase):
    """3 and 4, on a test USB (VOLUMES) and a test rekordbox library (REKORDBOX_DB)."""

    def setUp(self):
        self.d, self.v, self.m = (tempfile.mkdtemp() for _ in range(3))
        for p in (self.d, self.v, self.m):
            self.addCleanup(shutil.rmtree, p, True)
        self.stick = os.path.join(self.v, "LEXAR")
        self.mac = os.path.join(self.m, "master.db")
        env = {"REKORDBOX_DB": self.mac, "CRATE_UUIDS": json.dumps({os.path.realpath(self.stick): "AAAA-1111"})}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(safesync, "apps_open", lambda: [])
        p.start()
        self.addCleanup(p.stop)
        os.makedirs(os.path.join(self.d, "dj-backups"))
        self.files = {"mac": self.mac, "usb": os.path.join(self.stick, "PIONEER/rekordbox/exportLibrary.db"),
                      "pdb": os.path.join(self.stick, "PIONEER/rekordbox/export.pdb"),
                      "engine": os.path.join(self.stick, "Engine Library/Database2/m.db"),
                      "crate": os.path.join(self.stick, "_Serato_/Subcrates/The Crate%%House.crate"),
                      "yours": os.path.join(self.stick, "_Serato_/Subcrates/My own.crate"),
                      "rec": os.path.join(self.d, "dj-written.json"),
                      "anlz": os.path.join(self.stick, "PIONEER/USBANLZ/P001/0001/ANLZ0000.DAT")}
        for k, f in self.files.items():
            self.put(f, k + " 1")

    def put(self, f, text):
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as out:
            out.write(text)

    def text(self, k):
        with open(self.files[k]) as f:
            return f.read()

    def sync(self, n, stamp):
        """One sync as dj.py makes it: each writer backs its library up first, then writes it."""
        mark = safesync.begin(self.d, self.v)
        b = os.path.join(self.d, "dj-backups")
        for k, name in (("mac", f"rekordbox-master-{stamp}.db"), ("usb", f"rekordbox-usb-LEXAR-{stamp}.db"),
                        ("pdb", f"rekordbox-usb-LEXAR-{stamp}.pdb"), ("engine", f"LEXAR-m-{stamp}.db")):
            shutil.copy2(self.files[k], os.path.join(b, name))
        a = os.path.join(b, f"cues-anlz-LEXAR-{stamp}", os.path.relpath(self.files["anlz"], self.stick))
        os.makedirs(os.path.dirname(a))
        shutil.copy2(self.files["anlz"], a)
        for k in ("mac", "usb", "pdb", "engine", "crate", "rec", "anlz"):
            self.put(self.files[k], f"{k} {n}")
        self.put(self.files["mac"] + "-wal", f"wal {n}")  # (a write-ahead log of the new library)
        return safesync.end(self.d, mark, self.v)

    def test_undo_puts_every_library_back_and_redo_takes_it_back(self):
        sid = self.sync(2, "20261222-101010")
        row = safesync.history(self.d)[0]
        self.assertEqual(row["id"], sid)
        self.assertEqual(sorted(row["libs"]), ["Engine DJ", "Serato", "USB", "rekordbox"])
        self.assertEqual(row["sticks"], ["LEXAR"])
        self.assertEqual(safesync.undo(self.d, sid, self.v), "")
        for k in ("mac", "usb", "pdb", "engine", "crate", "rec", "anlz"):
            self.assertEqual(self.text(k), f"{k} 1", k)
        self.assertFalse(os.path.exists(self.mac + "-wal"))  # (a newer log never replayed on the older library)
        self.assertEqual(self.text("yours"), "yours 1")  # (your own crate: never touched)
        self.assertTrue(safesync.paused(self.d))
        st = safesync.status(self.d)
        self.assertEqual((st["rows"][0]["undone"] is not None, bool(st["rows"][0]["redo"])), (True, True))
        self.assertEqual(safesync.redo(self.d, sid, self.v), "")
        for k in ("mac", "usb", "pdb", "engine", "crate", "rec", "anlz"):
            self.assertEqual(self.text(k), f"{k} 2", k)
        self.assertFalse(safesync.paused(self.d))
        self.assertFalse(safesync.history(self.d)[0].get("undone"))

    def test_undo_takes_the_syncs_since_with_it(self):
        first = self.sync(2, "20261222-101010")
        with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
            self.sync(3, "20261222-101015")
        self.assertEqual(len(safesync.history(self.d)), 2)
        self.assertEqual(safesync.undo(self.d, first, self.v), "")
        self.assertEqual(self.text("usb"), "usb 1")
        self.assertTrue(all(r.get("undone") for r in safesync.history(self.d)))
        self.assertEqual(safesync.undo(self.d, first, self.v), "That sync can't be undone any more")

    def test_a_sync_after_an_undo_keeps_that_undo(self):
        sid = self.sync(2, "20261222-101010")
        safesync.undo(self.d, sid, self.v)
        with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
            self.sync(3, "20261222-101015")
        rows = safesync.history(self.d)
        self.assertEqual(len(rows), 1)  # (the undone one is gone, and its Redo with it)
        self.assertFalse(safesync.paused(self.d))
        self.assertEqual(sorted(os.listdir(safesync._root(self.d))), [rows[0]["id"]])

    def test_never_with_a_dj_app_open_or_the_usb_away(self):
        sid = self.sync(2, "20261222-101010")
        with mock.patch.object(safesync, "apps_open", lambda: ["rekordbox"]):
            self.assertEqual(safesync.undo(self.d, sid, self.v), "Close rekordbox first")
        os.rename(self.stick, self.stick + "-away")
        self.assertEqual(safesync.undo(self.d, sid, self.v), "Plug in LEXAR first")
        os.rename(self.stick + "-away", self.stick)
        for k in ("mac", "usb", "engine"):
            self.assertEqual(self.text(k), f"{k} 2")  # (nothing was put back)
        self.assertFalse(safesync.paused(self.d))

    def test_a_sync_that_wrote_nothing_adds_no_row(self):
        mark = safesync.begin(self.d, self.v)
        self.assertIsNone(safesync.end(self.d, mark, self.v))
        self.assertEqual(safesync.history(self.d), [])

    def test_ten_syncs_are_kept(self):
        for n in range(safesync.KEEP + 2):
            with mock.patch.object(safesync.time, "time", lambda n=n: 1.8e9 + n):
                self.sync(n + 2, f"20270115-0800{n:02d}")
        rows = safesync.history(self.d)
        self.assertEqual(len(rows), safesync.KEEP)
        self.assertEqual(sorted(os.listdir(safesync._root(self.d))), sorted(r["id"] for r in rows))

    def test_after_an_undo_the_automatic_syncs_wait_for_your_press(self):
        safesync.undo_said(self.d, "")
        with safesync._lock(self.d):
            st = safesync.load(self.d)
            st["paused"] = time.time()
            safesync.save(self.d, st)
        ran = []
        with mock.patch.object(dj, "once", lambda *a, **k: ran.append(1)), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None), mock.patch.object(dj, "rb_open", lambda: False), \
                mock.patch.dict(os.environ, {"VOLUMES": self.v}):
            os.environ.pop(dj.usbroles.PRESS, None)
            dj.run(self.d, self.m, self.v)
            self.assertEqual(ran, [])
            self.assertIn("sync waits after your Undo", dj.read(self.d, "dj.log"))
            self.assertFalse(os.path.exists(os.path.join(self.d, ".dj-again")))  # (never a loop)
            with mock.patch.dict(os.environ, {dj.usbroles.PRESS: "1"}):
                dj.run(self.d, self.m, self.v)
            self.assertTrue(ran)
            self.assertFalse(safesync.paused(self.d))
        t0 = time.time()
        with mock.patch.object(safesync.time, "time", lambda: t0 + safesync.PAUSE + 5):
            self.assertFalse(safesync.paused(self.d))  # (a day at most)


class Options(unittest.TestCase):
    """5: the sheet's asks are options that never start a sync; Go runs one as your press."""

    def test_asks_never_start_a_sync(self):
        import app
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        runs, fixes = [], []
        with mock.patch.object(app, "DIR", d), mock.patch.object(app, "dj_run", lambda w=0, press=False: runs.append(press)), \
                mock.patch.object(app, "sync_fix_usb", lambda: fixes.append(1)):
            self.assertIsNone(app.dj_post("/api/dj/options", {"askAdds": False}))
            self.assertFalse(dj.options(d)["askAdds"])
            self.assertEqual(runs, [])
            self.assertIsNone(app.dj_post("/api/dj/sync-answer", {"never": ["lists", "bogus"], "sigs": ["x1"], "go": True}))
            self.assertFalse(dj.options(d)["askLists"])
            self.assertTrue(dj.options(d)["askCues"])
            self.assertIn("x1", safesync.guard(d).ok)
            self.assertEqual((runs, fixes), ([], [1]))
            self.assertEqual(app.dj_post("/api/dj/sync-undo", {"id": "nope"}), "That sync can't be undone any more")
            st = app.safe_state(dj.options(d))
            self.assertEqual(st["ask"], {"adds": False, "cues": True, "lists": False})
            # a Redo left running by an app that quit says Redo, not Undo
            safesync.undo_said(d, "", running=True, redo=True)
            with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 1000):
                self.assertEqual(app.safe_state(dj.options(d))["undo"]["said"], "Redo stopped: try again")


class SeratoCues(unittest.TestCase):
    """6: a hot cue set or moved in Serato comes into the shared cues; one changed in another app as well stands."""

    def test_moved_or_renamed_is_an_edit_a_colour_alone_is_not(self):
        self.assertTrue(cues.serato_moved({"ms": 5000}, None))
        self.assertTrue(cues.serato_moved({"ms": 5000}, {"ms": 4000}))
        self.assertTrue(cues.serato_moved({"ms": 4000, "name": "Drop"}, {"ms": 4000}))
        self.assertFalse(cues.serato_moved({"ms": 4001, "color": "#ff0000"}, {"ms": 4000}))

    def test_a_serato_pad_comes_in(self):
        mac = place("mac", "mac", {"hot:A": A})
        bases = {"mac": {"hot:A": cues.project("mac", "hot:A", A, REL)}}
        truth = {"hot:A": dict(A)}
        t = {"serato@LEXAR": {"0": {"ms": 4000, "name": "Deck"}}}
        got = ("serato@LEXAR", {0: {"ms": 9000, "name": "Drop"}, 1: {"ms": 20000, "name": "Out"}})
        self.assertEqual(cues.serato_take(REL, t, truth, [mac], bases, got, 0), 2)
        self.assertEqual((truth["hot:A"]["ms"], truth["hot:A"]["name"]), (9000, "Drop"))
        self.assertEqual(truth["hot:B"]["ms"], 20000)
        w, _ = cues.merge(REL, [mac], truth, bases, [], set(), {})  # (then rekordbox gets it, like any edit)
        self.assertEqual(w["mac"]["hot:A"]["ms"], 9000)

    def test_one_changed_in_another_app_as_well_stands(self):
        mac = place("mac", "mac", {"hot:A": A})
        bases = {"mac": {"hot:A": cues.project("mac", "hot:A", A, REL)}}
        mac.have[REL]["cues"]["hot:A"] = cues.project("mac", "hot:A", {"ms": 7000}, REL)
        truth = {"hot:A": dict(A)}
        t = {"serato@LEXAR": {"0": {"ms": 4000, "name": "Deck"}}}
        self.assertEqual(cues.serato_take(REL, t, truth, [mac], bases, ("serato@LEXAR", {0: {"ms": 9000}}), 0), 0)
        self.assertEqual(truth["hot:A"], A)


if __name__ == "__main__":
    unittest.main()
