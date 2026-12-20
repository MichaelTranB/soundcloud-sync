"""The main page's answer (/api/state) comes back quickly: a volume's id is asked once while nothing is plugged in or
out, the Soulseek check list is worked out again only when its files change, and Claude's sign-in is re-asked in the
background. The answer itself is the same as before."""
import os, shutil, tempfile, threading, time, unittest
from unittest import mock

import app, soulseek, usbroles

HD = "/Volumes/Macintosh HD"


class Fake:
    def __init__(self, uid="UUID-1"):
        self.calls, self.uid = [], uid

    def __call__(self, path, vol=None):
        self.calls.append(path)
        return {"id": self.uid, "size": 5, "usb": True}


@unittest.skipUnless(os.path.isdir(HD), "no /Volumes on this computer")
class VolumeIds(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.p = [mock.patch.object(app, "_fresh_info", self.fake),
                  mock.patch.dict(app._vols, {"key": app._vol_key(), "gen": 7, "at": time.time(), "seen": {}}),
                  mock.patch.dict(os.environ, {}, clear=False)]
        for p in self.p:
            p.start()
        os.environ.pop("CRATE_UUIDS", None)
        app._quick.on = True

    def tearDown(self):
        app._quick.on = False
        for p in reversed(self.p):
            p.stop()

    def test_asked_once_inside_the_answer(self):
        a = app._info(HD + "/Contents")
        b = usbroles.info(HD)  # (usbroles' own calls go the same way)
        self.assertEqual(a, b)
        self.assertEqual(len(self.fake.calls), 1)
        b["id"] = "changed"
        self.assertEqual(app._info(HD)["id"], "UUID-1")  # a copy each time

    def test_a_volume_in_or_out_asks_again(self):
        app._info(HD)
        with mock.patch.object(app, "_vol_key", lambda base="/Volumes": (("Lexar", 1, 2),)):
            app._vol_tick()
        app._info(HD)
        self.assertEqual(len(self.fake.calls), 2)

    def test_fresh_everywhere_else(self):
        app._quick.on = False
        app._info(HD), app._info(HD)
        self.assertEqual(len(self.fake.calls), 2)

    def test_never_kept_when_the_watcher_stopped(self):
        app._vols["at"] = time.time() - 10
        app._info(HD), app._info(HD)
        self.assertEqual(len(self.fake.calls), 2)

    def test_no_id_is_never_kept(self):
        self.fake.uid = ""
        app._info(HD), app._info(HD)
        self.assertEqual(len(self.fake.calls), 2)

    def test_test_folders_are_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            app._info(d), app._info(d)
        self.assertEqual(len(self.fake.calls), 2)


class Suspects(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.song = os.path.join(self.tmp, "Artist - Song.flac")
        open(self.song, "wb").close()
        self.n = 0

        def suspects(d):
            self.n += 1
            return {self.song: "wrong"}
        self.p = [mock.patch.object(app, "DIR", self.tmp), mock.patch.object(soulseek, "suspects", suspects),
                  mock.patch.dict(app._sus, {"key": None, "out": {}})]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        shutil.rmtree(self.tmp)

    def test_worked_out_again_only_on_a_change(self):
        folders = [(self.tmp, "")]
        self.assertEqual(app._suspects(folders), {self.song: "wrong"})
        self.assertEqual(app._suspects(folders), {self.song: "wrong"})
        self.assertEqual(self.n, 1)
        with open(os.path.join(self.tmp, soulseek.CHECKED), "w") as f:
            f.write("{}")
        app._suspects(folders)
        self.assertEqual(self.n, 2)
        os.rename(self.song, self.song + ".x")  # a file gone is never listed, even before the folder looks changed
        self.assertEqual(app._suspects(folders), {})


class ClaudeSignIn(unittest.TestCase):
    def test_first_answer_at_once_then_in_the_background(self):
        go = threading.Event()

        def signed(app_, strict=False):
            go.wait(5)
            return True
        with mock.patch.dict(app._auth, {"at": 0.0, "ok": False, "busy": False}), \
             mock.patch.object(app, "agent_app", lambda n: "/x/claude"), \
             mock.patch.object(app, "claude_signed_in", lambda a, strict=False: False):
            self.assertFalse(app.claude_ready())  # the first time: asked there and then
            app._auth["at"] = time.time() - 100
            with mock.patch.object(app, "claude_signed_in", signed):
                t = time.time()
                self.assertFalse(app.claude_ready())  # the old answer at once, never waiting on claude
                self.assertLess(time.time() - t, 0.5)
                self.assertTrue(app._auth["busy"])
                go.set()
                for _ in range(100):
                    if not app._auth["busy"]:
                        break
                    time.sleep(0.02)
                self.assertTrue(app.claude_ready())


class SameAnswer(unittest.TestCase):
    """state() gives exactly what the plain work-out (_state, nothing kept) gives."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.dir, self.music, self.home = (os.path.join(self.tmp, n) for n in ("app", "music", "home"))
        for d in (self.dir, self.music, self.home):
            os.makedirs(d)
        for n in ("Artist - Song A.flac", "Artist - Song B.mp3"):
            with open(os.path.join(self.music, n), "wb") as f:
                f.write(b"ID3" + b"\0" * 2000)
        b = os.path.join(self.music, "Artist - Song B.mp3")
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/b\tArtist - Song B\t{b}\n")
        with open(os.path.join(self.dir, soulseek.CHECKED), "w") as f:
            f.write('{"%s": [2003, 1, "it looks like another song"]}' % b)
        self.p = [mock.patch.dict(os.environ, {"HOME": self.home})]
        self.p += [mock.patch.object(app, k, v) for k, v in
                   (("DIR", self.dir), ("OUT", self.music), ("SLSK", self.music))]
        self.p.append(mock.patch.object(soulseek, "inside", lambda p: (200.0, 0)))
        self.p.append(mock.patch.dict(app._sus, {"key": None, "out": {}}))
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        shutil.rmtree(self.tmp)

    def test_unchanged(self):
        plain = app._state()
        self.assertEqual(app.state(), plain)
        self.assertEqual(app.state(), plain)  # (the second from what was kept)
        self.assertIn(os.path.join(self.music, "Artist - Song B.mp3"), app._sus["out"])


if __name__ == "__main__":
    unittest.main()
