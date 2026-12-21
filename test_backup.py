"""backup.py: a lost or broken USB comes back from what this Mac (or iCloud Drive) kept of it.
python3 -m unittest test_backup"""
import json, os, shutil, sqlite3, tempfile, unittest
from unittest import mock

import backup


class Room(unittest.TestCase):
    """Songs pass through this Mac on their way to iCloud Drive: a Mac short of RESERVE still sends them, a batch at a
    time, and FLOOR always stays free."""

    def test_rules(self):
        G = 1024 ** 3
        with mock.patch.multiple(backup, RESERVE=20 * G, FLOOR=5 * G, THROUGH=2 * G):
            self.assertTrue(backup.fits(40 * G, G, 10 * G))  # plenty of room: no batch limit
            self.assertTrue(backup.fits(15 * G, G, 0))  # short of RESERVE, nothing waiting: it goes
            self.assertTrue(backup.fits(15 * G, G, G))  # ... and fills the batch
            self.assertFalse(backup.fits(15 * G, G, 1.5 * G))  # ... but no more than THROUGH waits here
            self.assertTrue(backup.fits(15 * G, 3 * G, 0))  # a song bigger than a batch still goes, alone
            self.assertFalse(backup.fits(5.5 * G, G, 0))  # FLOOR always stays free


class Default(unittest.TestCase):
    def test_icloud_when_on_else_mac(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(backup, "CLOUD", t):
                self.assertEqual(backup.load(t)["place"], "icloud")
            with mock.patch.object(backup, "CLOUD", os.path.join(t, "none")):
                self.assertEqual(backup.load(t)["place"], "mac")
                with open(os.path.join(t, backup.SET), "w") as f:
                    json.dump({"place": "own"}, f)
                self.assertEqual(backup.load(t)["place"], "own")  # a choice made stands


class Libraries(unittest.TestCase):
    """Only songs leave this Mac once in iCloud: the decks' libraries (small, but thousands of files iCloud hands back
    slowly) stay, so a repair takes minutes."""

    def test_only_songs_are_freed(self):
        asked = []
        def look(dir, paths, free=False):
            asked.append((sorted(os.path.basename(p) for p in paths), free))
            return {p: "u" for p in paths}
        rows = {"PIONEER/rekordbox/exportLibrary.db": [10, 1, "rekordbox", "d1"], "Mix/song.mp3": [20, 1, "song", "d1"]}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(backup, "look", look):
            backup._ASKED.pop("Lexar", None)
            got = backup.tally(t, "Lexar", t, [{"id": "d1"}], {"d1": rows})
        self.assertIn((["song.mp3"], True), asked)
        self.assertIn((["exportLibrary.db"], False), asked)
        self.assertEqual(got["here"], 1)  # the song still waits to leave; the library is where it belongs
        with tempfile.TemporaryDirectory() as t, mock.patch.object(backup, "look", lambda d, ps, free=False: {p: "w" for p in ps}):
            backup._ASKED.pop("Lexar", None)
            self.assertEqual(backup.tally(t, "Lexar", t, [{"id": "d1"}], {"d1": rows})["here"], 2)  # not up yet: both wait


class Restore(unittest.TestCase):
    """A USB with its decks' libraries and a song only it has is backed up; a blank stick, even one with another
    name, gets all of it back."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        t = self.t.name
        self.dir, self.src, vol = os.path.join(t, "app"), os.path.join(t, "music"), os.path.join(t, "Volumes")
        for d in (self.dir, self.src):
            os.makedirs(d)
        self.usb, self.new = os.path.join(vol, "Lexar"), os.path.join(vol, "NewStick")
        os.makedirs(self.new)
        self.put("Engine Library/Database2/m.db", None)
        db = sqlite3.connect(os.path.join(self.usb, "Engine Library", "Database2", "m.db"))
        db.execute("CREATE TABLE Track (id INTEGER PRIMARY KEY, path TEXT)")
        db.execute("INSERT INTO Track (path) VALUES ('../SoundCloud Sync/a.mp3')")
        db.commit()
        db.close()
        self.put("PIONEER/USBANLZ/P01/0001/ANLZ0000.DAT", b"PMAI" + b"\0" * 60)  # rekordbox cues and grid
        self.put("From a friend/only here.mp3", b"ID3" + b"x" * 5000)  # a song this Mac doesn't have
        self.put("SoundCloud Sync/a.mp3", b"ID3" + b"a" * 4000)  # one it has: it comes back with the usual copy
        with open(os.path.join(self.src, "a.mp3"), "wb") as f:
            f.write(b"ID3" + b"a" * 4000)
        # (no iCloud Drive, and this Mac counts as roomy whatever this test machine has free)
        self.cloud = mock.patch.multiple(backup, CLOUD=os.path.join(t, "no-icloud"), RESERVE=0)
        self.cloud.start()

    def tearDown(self):
        self.cloud.stop()
        self.t.cleanup()

    def put(self, rel, data):
        p = os.path.join(self.usb, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if data is not None:
            with open(p, "wb") as f:
                f.write(data)

    def read(self, root, rel):
        with open(os.path.join(root, *rel.split("/")), "rb") as f:
            return f.read()

    def test_blank_stick_gets_it_all_back(self):
        backup.save(self.dir, place="mac")
        got = backup.run(self.dir, self.usb, self.src)
        self.assertTrue(got and got.get("ok", True))
        day = got["id"]
        said = backup.restore(self.dir, self.new, self.src, "Lexar", day)
        self.assertNotIn("PROBLEM", said)
        for rel in ("Engine Library/Database2/m.db", "PIONEER/USBANLZ/P01/0001/ANLZ0000.DAT", "From a friend/only here.mp3"):
            self.assertEqual(self.read(self.new, rel), self.read(self.usb, rel), rel)
        self.assertFalse(os.path.exists(os.path.join(self.new, "SoundCloud Sync", "a.mp3")))  # (usb.sh's copy)

    def test_old_false_marks_are_not_carried_on(self):
        backup.save(self.dir, place="mac")
        self.put("PIONEER/USBANLZ/USBMNG.DAT", b"PMNG")
        old = lambda dir, rel, path: "damaged" if rel.endswith("USBMNG.DAT") else ""  # (the rule before Dec 9)
        with mock.patch.object(backup, "wrong", old), mock.patch.object(backup, "looked", lambda rel: True):
            self.assertFalse(backup.run(self.dir, self.usb, self.src).get("ok", True))
        got = backup.run(self.dir, self.usb, self.src)  # (nothing changed: still a new backup, not the marked one)
        self.assertTrue(got.get("ok", True), got.get("why"))
        self.put("From a friend/new.mp3", b"ID3" + b"n" * 3000)
        got = backup.run(self.dir, self.usb, self.src)
        self.assertTrue(got.get("ok", True), got.get("why"))

    def test_icloud_off_keeps_the_libraries_on_this_mac(self):
        backup.save(self.dir, place="icloud")
        with mock.patch.object(backup, "cloud", return_value=""):
            got = backup.run(self.dir, self.usb, self.src)
        self.assertIn("iCloud Drive could not be opened", got.get("skipped", ""))
        files = backup.files_of(self.dir, "Lexar", got["id"])
        self.assertIn("Engine Library/Database2/m.db", files)  # the cues and playlists are kept at once
        self.assertNotIn("From a friend/only here.mp3", files)  # the songs wait for iCloud: this Mac keeps its room


class Wrong(unittest.TestCase):
    def test_sidecars_are_not_damage(self):
        d = tempfile.mkdtemp()
        for name, data, bad in [("ANLZ0000.DAT", b"PMAI", False), ("._ANLZ0000.DAT", b"\0\5\26\7", False),
                                ("USBMNG.DAT", b"PMNG", False), ("ANLZ0000.EXT", b"junk", True)]:
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
            self.assertEqual(bool(backup.wrong(d, "PIONEER/USBANLZ/P01/0001/" + name, os.path.join(d, name))), bad, name)



class EjectAll(unittest.TestCase):
    """A USB Eject all USBs is ejecting (ejectall.ejecting) is never backed up or repaired from under it."""
    setUp, tearDown, put = Restore.setUp, Restore.tearDown, Restore.put

    def ejecting(self):
        import ejectall, time
        fd = ejectall._lock(self.dir)  # (held here, the way its run holds it)
        self.addCleanup(os.close, fd)
        ejectall._save(self.dir, {"pid": os.getpid(), "phase": "ejecting", "at": time.time(),
                                  "sticks": [{"name": "Lexar", "state": "waiting", "said": ""}]})

    def test_its_backup_leaves_it_alone(self):
        import decklock
        backup.save(self.dir, place="mac")
        self.ejecting()
        fail = []
        self.assertIsNone(backup.run(self.dir, self.usb, self.src, fail=fail))
        self.assertEqual(fail, [backup.EJECTING])
        with self.assertRaises(decklock.Busy):  # (the plug-in's backup: usb.sh then copies nothing either)
            backup.run(self.dir, self.usb, self.src)
        self.assertFalse(backup.snaps(self.dir, "Lexar"))
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertIn('USB "Lexar": not backed up, Eject all USBs is ejecting it', f.read())
        backup.songs(self.dir, self.usb, self.src)  # (its songs carry on at the next plug-in)
        self.assertFalse([n for n in os.listdir(self.dir) if n.startswith(".backup-songs-")])

    def test_its_songs_going_up_stop_at_the_next_turn(self):  # (pressed while they wait: no day-long wait for them)
        import ejectall, time
        backup.save(self.dir, place="mac")
        fd = ejectall._lock(self.dir)
        self.addCleanup(os.close, fd)
        turns, seen = [], []

        def turn(dir, usb, name, skip):
            turns.append(name)
            return 0, 3  # (nothing moved, 3 songs left: it would wait and try again, for up to a day)

        def nap(sec):  # (between turns Eject all USBs is pressed, and is waiting for its quiet time)
            seen.append(ejectall.busy(self.dir))  # (unheld while it waits: never what the eject waits for)
            ejectall._save(self.dir, {"pid": os.getpid(), "phase": "waiting", "at": time.time(),
                                      "sticks": [{"name": "Lexar", "state": "waiting", "said": ""}]})
        with mock.patch.object(backup, "_songs", turn), mock.patch.object(backup.time, "sleep", nap):
            backup.songs(self.dir, self.usb, self.src)
        self.assertEqual((turns, seen), (["Lexar"], [""]))
        self.assertFalse([n for n in os.listdir(self.dir) if n.startswith(".backup-songs-")])
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertIn('"Lexar": its songs stopped going up for Eject all USBs', f.read())

    def test_another_usb_is_backed_up_as_ever(self):
        backup.save(self.dir, place="mac")
        self.ejecting()
        got = backup.run(self.dir, self.new, self.src)  # (NewStick: not one it is ejecting)
        self.assertTrue(got is None or got.get("ok", True))

    def test_a_repair_looks_too(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "backup.py")) as f:
            src = f.read()
        body = src[src.index("\ndef restore("):]
        body = body[:body.index("\ndef ", 1)]
        self.assertLess(body.index("if not still():"), body.index("if ejecting(dir, usb):"))


class DiskFull(unittest.TestCase):
    def test_full_disk_stops_cleanly(self):
        import errno, subprocess, sys
        d = tempfile.mkdtemp()
        path = os.path.join(d, "state.json")
        with mock.patch("json.dump", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(OSError) as e:
                backup.write(path, {"a": 1})
        self.assertTrue(backup.full(e.exception))
        self.assertFalse(os.path.exists(path + ".tmp"))
        backup.stopped(d, "/Volumes/Lexar")
        with open(os.path.join(d, "dj.log")) as f:
            self.assertIn('BACKUP PROBLEM: "Lexar" was not backed up: this Mac has no room left', f.read())
        self.assertFalse(backup.full(OSError(errno.EIO, "x")))

if __name__ == "__main__":
    unittest.main()
