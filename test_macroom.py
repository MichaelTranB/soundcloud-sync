"""Checks for how much room this Mac has (macroom.py) and for what goes by it: the USB backup, the conversions, the
copies from another USB or a folder. And what a disk that fills up part way leaves behind. Run with the private Python
(the conversions need ffmpeg, LAME and mutagen):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_macroom

macOS's own figure is made up here. The full disk is a real one: a small disk image, mounted in a temp folder. Nothing
of yours is read or written."""
import os, shutil, sqlite3, subprocess, sys, tempfile, unittest, wave
from unittest import mock

CLOUD = os.environ.get("CRATE_ICLOUD") or tempfile.mkdtemp()  # one stand-in iCloud for every test file
os.environ["CRATE_ICLOUD"] = CLOUD

import aiff, backup, friend, macroom, mp3, starter, usb_mp3  # noqa: E402
backup.CLOUD = CLOUD

GB = 1 << 30
FF = mp3.tool("ffmpeg")


def mac(case, free, more, total=460):
    """A Mac with so many GB free, that macOS would make so many of (0: it doesn't say). Its asked() is returned."""
    usage = shutil._ntuple_diskusage(int(total * GB), int((total - free) * GB), int(free * GB))
    case.enterContext(mock.patch.dict(macroom._SAID, clear=True))
    case.enterContext(mock.patch.object(shutil, "disk_usage", return_value=usage))
    return case.enterContext(mock.patch.object(macroom, "asked", return_value=int(more * GB)))


def noise(path, secs=5):  # (made-up sound that doesn't pack small)
    import random
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(random.Random(1).randbytes(44100 * 4 * secs))


class Figure(unittest.TestCase):
    def setUp(self):
        self.home = os.path.expanduser("~")

    def test_the_bigger_of_the_two(self):
        mac(self, 1.8, 3.4)
        self.assertEqual(macroom.free(self.home), int(3.4 * GB))

    def test_a_figure_that_is_no_help_leaves_the_plain_one(self):
        for said in (0, 1.2, 461, -5):  # (none, less than what is free, more than the whole disk, nonsense)
            with self.subTest(said):
                mac(self, 1.8, said)
                self.assertEqual(macroom.free(self.home), int(1.8 * GB))

    def test_asked_once_for_a_loop(self):
        asked = mac(self, 1.8, 3.4)
        with mock.patch.object(macroom.time, "monotonic", return_value=1000) as now:
            for _ in range(50):
                macroom.free(self.home)
            self.assertEqual(asked.call_count, 1)
            now.return_value += macroom.KEEP
            macroom.free(self.home)
            self.assertEqual(asked.call_count, 2)

    def test_a_mac_that_cant_say_is_left_alone_longer(self):
        asked = mac(self, 1.8, 0)
        with mock.patch.object(macroom.time, "monotonic", return_value=1000) as now:
            macroom.free(self.home)
            now.return_value += macroom.KEEP
            macroom.free(self.home)
            self.assertEqual(asked.call_count, 1)

    def test_what_was_written_since_counts_at_once(self):
        mac(self, 1.8, 3.4)
        macroom.free(self.home)
        shutil.disk_usage.return_value = shutil._ntuple_diskusage(460 * GB, 459 * GB, int(1.3 * GB))
        self.assertAlmostEqual(macroom.free(self.home) / GB, 2.9, 3)

    def test_what_isnt_free_now_is_no_promise(self):
        """Many GB, or a run of songs that macOS makes no room for: only what is free counts."""
        asked = mac(self, 1.8, 300)
        self.assertEqual(macroom.free(self.home, 2 * GB), int(1.8 * GB))
        self.assertEqual(macroom.free(self.home, int(1.8 * GB) - macroom.LEAST + 1), int(1.8 * GB))
        asked.assert_not_called()
        self.assertEqual(macroom.free(self.home, GB), 300 * GB)

    def test_macos_that_doesnt_answer(self):
        done = lambda out, code=0: mock.Mock(return_value=subprocess.CompletedProcess([], code, out, ""))
        for run, said in ((done("3399000000\n"), 3399000000), (done(""), 0), (done("undefined\n"), 0), (done("", 1), 0),
                          (mock.Mock(side_effect=subprocess.TimeoutExpired("osascript", macroom.WAIT)), 0),
                          (mock.Mock(side_effect=FileNotFoundError(2, "no osascript")), 0)):
            with mock.patch.object(macroom.subprocess, "run", run):
                self.assertEqual(macroom.asked(self.home), said)
            self.assertLessEqual(run.call_args.kwargs["timeout"], 5)

    @unittest.skipUnless(sys.platform == "darwin", "macOS's own figure")
    def test_this_mac(self):
        self.assertGreaterEqual(macroom.free(self.home), 0)
        self.assertLessEqual(macroom.asked(self.home), shutil.disk_usage(self.home).total)


class ShortOfRoom(unittest.TestCase):
    """A Mac with 1.8 GB free that macOS would make 5: what is small goes ahead, what is big doesn't."""

    def setUp(self):
        self.tmp = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        self.dir, self.src, self.usb = (os.path.join(self.tmp, x) for x in ("app", "music", "Volumes/Lexar"))
        for d in (self.dir, self.src, os.path.join(self.usb, "Engine Library", "Database2")):
            os.makedirs(d)

    def library(self):
        with sqlite3.connect(os.path.join(self.usb, "Engine Library", "Database2", "m.db")) as db:
            db.execute("CREATE TABLE Track (id INTEGER PRIMARY KEY, path TEXT)")
        db.close()
        with open(os.path.join(self.usb, "only here.mp3"), "wb") as f:
            f.write(b"ID3" + b"x" * 5000)
        backup.save(self.dir, place="mac")

    def test_the_libraries_are_backed_up_and_the_songs_wait(self):
        self.library()
        mac(self, 1.8, 100)  # (even when macOS would make room for them all: that is a promise, and they can be many GB)
        fail = []
        got = backup.run(self.dir, self.usb, self.src, fail=fail)
        self.assertEqual(fail, [])
        self.assertEqual((got["ok"], got["libs"], got["songs"]), (True, ["Engine DJ"], 0))
        self.assertIn("1 songs that are only on it were left out", got["skipped"])

    def test_a_mac_that_is_really_full_backs_up_nothing(self):
        self.library()
        mac(self, 1.8, 1.9)
        fail = []
        self.assertIsNone(backup.run(self.dir, self.usb, self.src, fail=fail))
        self.assertEqual(fail, ["this Mac has no room left for it"])

    def convert(self, mod):
        noise(os.path.join(self.src, "a.wav"))
        with mock.patch.object(aiff, "safe", lambda d, s: {"a.aiff", "a.mp3"}), \
                mock.patch.object(aiff, "trash", lambda d, p, why: shutil.move(p, self.dir)), \
                mock.patch.object(aiff, "follow", lambda *a: None):
            return mod.run(self.dir, self.src, ["a.wav"])

    def test_one_song_becomes_an_aiff(self):
        mac(self, 1.8, 5)
        self.assertEqual(self.convert(aiff), (["a.aiff"], {}))

    @unittest.skipUnless(FF and mp3.tool("lame"), "needs ffmpeg and lame")
    def test_one_song_becomes_an_mp3(self):
        mac(self, 1.8, 5)
        self.assertEqual(self.convert(mp3), (["a.mp3"], {}))

    def test_no_room_even_so(self):
        mac(self, 1.8, 1.9)
        for mod in (aiff, mp3):
            done, why = self.convert(mod)
            self.assertEqual(done, [])
            self.assertIn("not enough room on this Mac (2 GB free)", why["a.wav"])
            self.assertEqual(os.listdir(self.src), ["a.wav"])

    def test_a_batch_of_the_usbs_songs(self):
        with mock.patch.object(usb_mp3, "give_back", side_effect=AssertionError("waited")):
            mac(self, 1.8, 5)
            self.assertTrue(usb_mp3.room(self.dir, self.usb, 100 << 20, {}))
        with mock.patch.object(usb_mp3, "give_back"), mock.patch.object(usb_mp3, "WAIT", -1):
            self.assertFalse(usb_mp3.room(self.dir, self.usb, 2 * GB, {}))  # (more than is free now)

    def test_songs_from_a_folder(self):
        with open(os.path.join(self.tmp, "Song.mp3"), "wb") as f:
            f.write(b"\0" * (600 << 10))
        os.makedirs(os.path.join(self.tmp, "mine"))
        shutil.move(os.path.join(self.tmp, "Song.mp3"), os.path.join(self.tmp, "mine"))
        mac(self, 1.8, 5)
        n = starter.bring(self.dir, os.path.join(self.tmp, "mine"), self.src)
        self.assertEqual((n["copied"], n["full"]), (1, 0))


def small_disk(where, mb=16):
    """A disk of its own, this small, mounted in WHERE (a temp folder). "" when this Mac can't make one. (Not APFS: that
    one gives back what was removed a while later.)"""
    img, mnt = os.path.join(where, "small.dmg"), os.path.join(where, "small")
    if sys.platform != "darwin" or not shutil.which("hdiutil") or \
            subprocess.run(["hdiutil", "create", "-size", f"{mb}m", "-fs", "HFS+", "-volname", "cratesmall", "-quiet", img],
                           capture_output=True).returncode or \
            subprocess.run(["hdiutil", "attach", "-nobrowse", "-mountpoint", mnt, "-quiet", img],
                           capture_output=True).returncode:
        return ""
    return mnt


class FullDisk(unittest.TestCase):
    """The disk fills up part way, whatever the check before said: nothing half made stays, nothing is marked bad, and
    it says so."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.disk = small_disk(cls.tmp)
        if not cls.disk:
            raise unittest.SkipTest("couldn't make a small disk")
        cls.addClassCleanup(subprocess.run, ["hdiutil", "detach", "-force", "-quiet", cls.disk], capture_output=True)

    def setUp(self):
        self.on = self.enterContext(tempfile.TemporaryDirectory(dir=self.disk))  # (on the small disk)
        self.off = self.enterContext(tempfile.TemporaryDirectory(dir=self.tmp))  # (on this Mac's)
        self.dir, self.src = os.path.join(self.on, "app"), os.path.join(self.on, "music")
        os.makedirs(self.dir), os.makedirs(self.src)

    def leave(self, kb):
        """Fills the small disk until about this much is left."""
        with open(os.path.join(self.on, "filler"), "wb") as f:
            while shutil.disk_usage(self.disk).free > (kb + 64) << 10:
                f.write(b"\0" * (64 << 10))
                f.flush()
                os.fsync(f.fileno())

    def roomy(self):  # (the check before said yes: something else took the room since)
        self.enterContext(mock.patch.object(macroom, "free", return_value=50 * GB))

    def file(self, path, size):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(os.urandom(size))
        return path

    def left(self, base):
        return sorted(os.path.relpath(os.path.join(at, f), base) for at, _, fs in os.walk(base) for f in fs)

    def test_another_disk_goes_by_what_is_free_on_it(self):
        with mock.patch.object(macroom, "asked", side_effect=AssertionError("asked")):
            self.assertEqual(macroom.free(self.disk), shutil.disk_usage(self.disk).free)

    def test_a_song_or_a_folder_moved_there(self):
        self.leave(1024)
        song = self.file(os.path.join(self.off, "a.aiff"), 3 << 20)
        self.file(os.path.join(self.off, "box", "one.db"), 100 << 10)
        self.file(os.path.join(self.off, "box", "two.db"), 3 << 20)
        for a, b in ((song, os.path.join(self.src, "a.aiff")), (os.path.join(self.off, "box"), os.path.join(self.src, "box"))):
            with self.assertRaises(OSError) as e:
                macroom.into(a, b)
            self.assertTrue(macroom.full(e.exception), repr(e.exception))
            self.assertFalse(os.path.exists(b))
        self.assertEqual(self.left(self.off), ["a.aiff", "box/one.db", "box/two.db"])  # (all still here)

    def convert(self, mod, src):
        with mock.patch.object(aiff, "safe", lambda d, s: self.fail("a half song got as far as the safety check")):
            done, why = mod.run(self.dir, src, ["a.wav", "b.wav"])
        self.assertEqual((done, list(why)), ([], ["a.wav"]))  # (and the next one isn't tried)
        self.assertIn("ran out of room", why["a.wav"])
        self.assertEqual(self.left(src), ["a.wav", "b.wav"])
        self.assertEqual(self.left(os.path.join(self.dir, mod.TMP)), [])
        self.assertEqual(mod.load(self.dir)["skip"], {})  # (tried again next time)

    def songs(self, src):
        for x in ("a.wav", "b.wav"):
            noise(os.path.join(src, x), 12)
        return src

    def test_an_aiff_cut_short(self):
        self.songs(self.src)
        self.leave(700)
        self.roomy()
        self.convert(aiff, self.src)

    @unittest.skipUnless(FF and mp3.tool("lame"), "needs ffmpeg and lame")
    def test_an_mp3_cut_short(self):
        self.songs(self.src)
        self.leave(200)
        self.roomy()
        self.convert(mp3, self.src)

    def test_an_aiff_that_doesnt_fit_in_the_music_folder(self):
        self.songs(self.src)
        self.leave(700)
        self.roomy()
        self.dir = os.path.join(self.off, "app")  # (made on this Mac's disk, the music folder is on the full one)
        os.makedirs(self.dir)
        self.convert(aiff, self.src)

    def test_a_backup_cut_short(self):
        usb, db = os.path.join(self.off, "Lexar"), "Engine Library/Database2/m.db"
        backup.save(self.dir, place="mac")
        self.file(os.path.join(usb, "PIONEER", "USBANLZ", "A.DAT"), 100 << 10)
        with mock.patch.object(backup, "RESERVE", 0), mock.patch.object(backup, "wrong", lambda *a: ""):
            first = backup.run(self.dir, usb, self.off + "/none")
            self.assertTrue(first["ok"], first)
            self.file(os.path.join(usb, *db.split("/")), 3 << 20)
            self.leave(1024)
            self.roomy()
            before, fail = self.left(os.path.join(self.dir, backup.ROOT, "Lexar")), []
            self.assertIsNone(backup.run(self.dir, usb, self.off + "/none", fail=fail))
            self.assertEqual(fail, ["this Mac has no room left for it"])
            with self.assertRaises(OSError) as e:  # (at plug-in: backup.py's own line says it, stopped())
                backup.run(self.dir, usb, self.off + "/none")
            self.assertTrue(backup.full(e.exception))
        self.assertEqual(self.left(os.path.join(self.dir, backup.ROOT, "Lexar")), before)
        self.assertEqual([s["id"] for s in backup.snaps(self.dir, "Lexar")], [first["id"]])  # (the last one stands)

    def test_a_song_for_icloud_cut_short(self):
        usb = os.path.join(self.off, "Lexar")
        self.file(os.path.join(usb, "PIONEER", "USBANLZ", "A.DAT"), 1 << 10)
        self.file(os.path.join(usb, "only here.mp3"), 3 << 20)
        with mock.patch.object(backup, "RESERVE", 0), mock.patch.object(backup, "FLOOR", 0), \
                mock.patch.object(backup, "quota", lambda *a: None), mock.patch.object(backup, "look", lambda *a, **k: {}):
            backup.save(self.dir, place="icloud")
            got = backup.run(self.dir, usb, self.off + "/none")
            self.assertEqual((got["place"], got["waiting"]), ("icloud", 1))
            self.leave(1024)
            skip = set()
            with mock.patch.object(backup, "fits", lambda *a: True):  # (the check before said yes)
                self.assertEqual(backup._songs(self.dir, usb, "Lexar", skip), (False, 1))
        self.assertEqual(backup.note(self.dir, "Lexar")["up"]["why"], "room")
        self.assertEqual(skip, set())  # (not "could not be read")
        self.assertFalse(os.path.exists(os.path.join(backup.home(self.dir, "Lexar"), ".up-song")))

    def test_an_original_kept_from_the_usb(self):
        usb = os.path.join(self.off, "Lexar")
        self.file(os.path.join(usb, "a.flac"), 3 << 20)
        self.leave(1024)
        with self.assertRaises(OSError) as e:
            usb_mp3.keep(self.dir, usb, "/a.flac")
        self.assertTrue(macroom.full(e.exception))
        self.assertEqual(self.left(self.dir), [])

    def test_songs_from_a_folder(self):
        for x in "ab":
            self.file(os.path.join(self.off, "mine", x + ".mp3"), 3 << 20)
        self.leave(1024)
        self.roomy()
        d = os.path.join(self.off, "app")
        os.makedirs(d)
        n = starter.bring(d, os.path.join(self.off, "mine"), self.src)
        self.assertEqual((n["copied"], n["failed"], n["full"]), (0, 0, 2))
        self.assertEqual(os.listdir(self.src), [])

    def test_songs_from_another_usb(self):
        for x in "ab":
            self.file(os.path.join(self.off, "Volumes", "Friend", x + ".mp3"), 3 << 20)
        self.leave(1024)
        self.roomy()
        d = os.path.join(self.off, "app")
        os.makedirs(d)
        with mock.patch.dict(os.environ, {"VOLUMES": os.path.join(self.off, "Volumes")}), \
                mock.patch.object(friend, "volumes", lambda d="": ["Friend"]):
            ids = [s["id"] for s in friend.songs(d, "Friend", n=10)["songs"]]
            n = friend.copy(d, self.src, "Friend", ids)
        self.assertEqual((n["copied"], n["failed"], n["full"]), (0, 0, 2))
        self.assertEqual(os.listdir(self.src), [])


if __name__ == "__main__":
    unittest.main()
