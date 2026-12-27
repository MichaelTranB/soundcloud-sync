"""Nothing writes rekordbox from a read older than what you did there, and nothing before the whole library is copied
(yourwork.Since, safe_copies). Scratch libraries in temp folders only: never this Mac's rekordbox, never a real USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_yourwork_writers"""
import json, os, shutil, tempfile, time, unittest
from unittest import mock

os.environ["REKORDBOX_DB"] = "/nonexistent/master.db"  # (never rekordbox's own library)

import dj, gridedit, rekordbox_usb, usbedit, yourwork
import test_grid_main, test_gridedit, test_rekordbox_dead as dead


def first_open():
    """rekordbox open at the first look, closed at every one after."""
    looks = iter([True])
    return lambda: next(looks, False)


class StickGrid(test_gridedit.UsbRekordbox):
    """The beat grids' write into the USB's rekordbox library."""

    def put(self, meanwhile=lambda anlz, db: None, is_open=lambda: False):
        from sqlalchemy import text
        songs = {s["rel"]: s for s in self.job["songs"]}
        p, lib = gridedit.usb_place(self.job, songs, [], is_open)
        try:
            anlz = self.usb + lib.session.execute(text("SELECT analysisDataFilePath FROM content")).scalar()
            meanwhile(anlz, os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"))
            p.write({self.rel: {"bpm": 121.5, "ms": 333.0}}, self.job["backups"])
        finally:
            lib.close()
        return self.usb_grid()[1]

    def test_nothing_changed_it_goes_in(self):
        self.assertEqual(self.put(), 12150)

    def test_rekordbox_open_when_it_was_read(self):
        self.assertEqual(self.put(is_open=first_open()), 12000)

    def test_the_songs_file_changed_since_it_was_read(self):
        self.assertEqual(self.put(lambda anlz, db: os.utime(anlz, (1, 1))), 12000)

    def test_the_library_changed_since_it_was_read(self):
        self.assertEqual(self.put(lambda anlz, db: os.utime(db, (1, 1))), 12000)

    def test_no_safety_copy_no_write(self):
        with mock.patch.dict(os.environ, {yourwork.HOLD: "1"}):
            self.assertEqual(self.put(), 12000)

    def test_the_library_itself_waits_when_rekordbox_was_open_as_it_was_read(self):
        job = dict(self.job, lists=[["All songs", [self.rel]]])
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {}):
            self.assertIn(rekordbox_usb.OPEN, rekordbox_usb.one(dict(job), is_open=first_open()))
            self.assertNotIn(rekordbox_usb.OPEN, rekordbox_usb.one(dict(job), is_open=lambda: False))


    def test_a_name_to_fix_while_rekordbox_is_open_waits_and_never_stops_the_run(self):  # (KeyError: 'rel', Dec 26)
        song = {"rel": self.rel, "bpm": 120, "title": "New", "artist": "Them"}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {}), \
                mock.patch.object(rekordbox_usb.naming, "follows", lambda s, t, a: {"title": "New"}):
            self.assertIn(rekordbox_usb.OPEN, rekordbox_usb.one(dict(self.job, songs=[song]), is_open=lambda: True))


class MacGrid(unittest.TestCase):
    """The beat grids' write into rekordbox's library on this Mac: only what was read a moment ago."""

    def put(self, meanwhile=lambda db: None, is_open=lambda: False):
        import cues, rekordbox
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        file = os.path.join(d, "master.db")
        with open(file, "wb") as f:
            f.write(b"x")
        db, copied = mock.MagicMock(), []
        db.session.execute.return_value.scalar.return_value = 1
        have = {"a.aiff": {"id": "1", "cues": {}}}
        with mock.patch.object(cues, "mac_open", lambda *a: db), mock.patch.object(cues, "mac_file", lambda *a: file), \
                mock.patch.object(cues, "mac_read", lambda *a, **k: have), \
                mock.patch.object(cues, "analyses", lambda *a: {"a.aiff": os.path.join(d, "ANLZ0000.DAT")}), \
                mock.patch.object(rekordbox, "backup", lambda *a, **k: copied.append(a)), \
                mock.patch.object(gridedit, "newer", lambda *a: None), mock.patch.object(gridedit, "_parts", lambda *a: []):
            p, _ = gridedit.mac_place({"master": file, "src": d}, {"a.aiff": {"rel": "a.aiff"}}, [], is_open)
            meanwhile(file)
            grids = {"a.aiff": {"bpm": 121.5, "ms": 333.0}}
            p.write(grids, d)
        self.assertEqual(bool(grids), bool(copied))
        return bool(grids)

    def test_only_while_nothing_changed_since_it_was_read(self):
        self.assertTrue(self.put())
        self.assertFalse(self.put(lambda file: os.utime(file, (1, 1))))
        self.assertFalse(self.put(is_open=first_open()))


class GridIsYours(test_grid_main.Main):
    """A grid you move in rekordbox makes the whole song yours (yourwork.find takes it at the cue run)."""

    def marked(self):
        return yourwork._load(os.path.join(self.d, yourwork.GRIDS))

    def test_moved_in_rekordbox_on_the_mac(self):
        self.go()
        self.assertEqual(self.marked(), {})
        self.mac["have"][self.rel] = (120.0, 180.0, 5000.0)
        self.go()
        self.assertEqual(self.marked(), {self.rel: [5000.0, "mac"]})

    def test_moved_on_a_deck_isnt_rekordboxs(self):
        self.go()
        self.deck_moves(0.35)
        self.go()
        self.assertEqual(self.marked(), {})


class MacLibrary(dead.DeadRows):
    def test_rekordbox_open_when_its_library_was_read(self):
        self.put("n.mp3", 11, where=self.src)
        self.assertIn("rekordbox is open", self.write(["n.mp3"], running=first_open(), dir=self.dir))
        self.assertNotIn("rekordbox is open", self.write(["n.mp3"], dir=self.dir))

    def test_the_library_changed_since_it_was_read(self):
        self.put("n.mp3", 11, where=self.src)
        looks = iter([0])

        def running():
            if next(looks, 1):  # (at the second look: a change landed after the read)
                os.utime(self.file, (1, 1))
            return 0
        self.assertIn("rekordbox is open", self.write(["n.mp3"], running=running, dir=self.dir))


class Copies(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lib = os.path.join(self.d, "rb", "master.db")
        self.stick = os.path.join(self.d, "vol", "STICK")
        self.usb_lib = os.path.join(self.stick, "PIONEER", "rekordbox", "exportLibrary.db")
        for f in (self.lib, self.lib + "-wal", self.lib + "-shm", self.usb_lib, self.usb_lib + "-wal"):
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w") as h:
                h.write(os.path.basename(f))
        env = mock.patch.dict(os.environ, {"REKORDBOX_DB": self.lib})
        env.start()
        self.addCleanup(env.stop)

    def held(self, open_=False):
        """What dj.once's run sees: (is rekordbox held back, the copies there by then)."""
        got = []

        def run(*a):
            home = os.path.join(self.d, "dj-backups")
            got.extend((yourwork.hold(), sorted(os.path.basename(f) for _, _, fs in os.walk(home) for f in fs
                                                if f != "last.json")))
        with mock.patch.object(dj, "_once", run), mock.patch.object(dj, "rb_open", lambda: open_), \
                mock.patch.object(dj.usbroles, "which", lambda *a: ("id", "main")):
            dj.once(self.d, self.d, os.path.join(self.d, "vol"), usb="STICK", keep=False)
        self.assertFalse(yourwork.hold())  # (only for that run)
        return tuple(got)

    def test_the_whole_library_is_copied_before_a_run_starts(self):
        want = ["exportLibrary.db", "exportLibrary.db-wal", "master.db", "master.db-shm", "master.db-wal"]
        self.assertEqual(self.held(), (False, want))
        self.assertEqual(self.held(), (False, want))  # (unchanged since: the same copy stands)

    def test_no_whole_copy_no_write(self):
        real = shutil.copy2
        with mock.patch.object(yourwork.shutil, "copy2", lambda a, b: (real(a, b), open(b, "a").write("x"))):
            self.assertTrue(self.held()[0])
        with open(os.path.join(self.d, "dj.log")) as f:
            self.assertIn("REKORDBOX PROBLEM: the safety copy", f.read())

    def test_a_run_that_starts_while_rekordbox_is_open_never_writes_it(self):
        self.assertEqual(self.held(open_=True), (True, []))

    def flush(self, busy=False, copy=True):
        ran = []
        with mock.patch.object(usbedit, "stick", lambda d: self.stick), \
                mock.patch.object(usbedit, "waiting", lambda d: True), \
                mock.patch.object(usbedit, "job", lambda d: {}), \
                mock.patch.object(usbedit.dj, "busy", lambda d: busy), \
                mock.patch.object(usbedit.dj, "rb_open", lambda: False), \
                mock.patch.object(usbedit, "run", lambda *a, **k: ran.append(
                    os.path.isdir(os.path.join(self.d, "dj-backups", yourwork.COPIES))) or {}):
            if copy:
                usbedit.flush(self.d, now=True)
            else:
                with mock.patch.object(yourwork, "safe_copy", side_effect=OSError("full")):
                    usbedit.flush(self.d, now=True)
        return ran

    def test_waiting_page_edits_go_after_the_copy_and_never_during_a_run(self):
        self.assertEqual(self.flush(busy=True), [])
        self.assertEqual(self.flush(copy=False), [])
        self.assertEqual(self.flush(), [True])


def load_tests(loader, tests, pattern):  # (only the tests written here, not those of the classes they build on)
    return unittest.TestSuite(c(n) for c in list(globals().values())
                              if isinstance(c, type) and issubclass(c, unittest.TestCase) and c.__module__ == __name__
                              for n in vars(c) if n.startswith("test_"))


class Tempo(unittest.TestCase):
    def test_the_tempo_step_reads_the_library_it_is_given(self):
        """tempo.py as dj.py starts it: REKORDBOX_DB, never the Mac's own library beside it."""
        import io, runpy, sys
        import rekordbox_usb
        got = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"REKORDBOX_DB": os.path.join(d, "copy.db")}), \
                mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: got.append(master) or {}), \
                mock.patch.object(rekordbox_usb, "edited", lambda *a: {}), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps({"dir": d, "songs": []}))), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tempo.py"), run_name="__main__")
            self.assertEqual(got, [os.environ["REKORDBOX_DB"]])


if __name__ == "__main__":
    unittest.main()
