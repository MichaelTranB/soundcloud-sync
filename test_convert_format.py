"""Checks for Options, "Lossless songs become" (MP3 320, AAC 256 M4A, AIFF, or left as they are). Run with the private
Python, with ffmpeg installed:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_convert_format

Made-up songs on temp folders, and a temp folder for iCloud Drive: nothing of yours is touched."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

CLOUD = os.environ.get("CRATE_ICLOUD") or tempfile.mkdtemp()  # one stand-in iCloud for every test file
os.environ["CRATE_ICLOUD"] = CLOUD

import aiff, backup, mp3, usb_mp3  # noqa: E402
backup.CLOUD = CLOUD

FF = mp3.tool("ffmpeg")


class Setting(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_mp3_unless_another_is_picked(self):
        self.assertEqual(mp3.load(self.dir)["to"], "mp3")
        mp3.save(self.dir, {"on": True, "to": "m4a"})
        self.assertEqual(mp3.load(self.dir)["to"], "m4a")
        mp3.save(self.dir, {"on": True, "to": "../wav"})  # anything else: MP3, as before
        self.assertEqual(mp3.load(self.dir)["to"], "mp3")

    def test_usb_songs_stay_lossless_while_m4a_is_picked(self):
        mp3.save(self.dir, {"on": True, "to": "m4a"})
        with mock.patch.object(usb_mp3, "waiting", side_effect=AssertionError("USB songs looked at")), \
                mock.patch.object(usb_mp3, "same", lambda d, u: True), mock.patch.object(usb_mp3, "give_back", lambda *a: None):
            self.assertEqual(usb_mp3.run(self.dir, tempfile.mkdtemp()), 0)

    def test_page_sets_both_files(self):
        import app
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.dj, "library", lambda d, o: []), \
                mock.patch.object(app.dj, "PY", sys.executable), mock.patch.object(app, "fix_start") as start, \
                mock.patch.object(mp3, "waiting", lambda d, s: ["a.flac"]):
            self.assertEqual(app.fix_post("/api/dj/mp3", {"to": "wav"}), "Pick one of the formats shown.")
            self.assertEqual(app.fix_post("/api/dj/mp3", {"to": ["mp3"]}), "Pick one of the formats shown.")
            self.assertIsNone(app.fix_post("/api/dj/mp3", {"to": "m4a"}))
            self.assertEqual((mp3.load(self.dir)["on"], mp3.load(self.dir)["to"], aiff.load(self.dir)["auto"]),
                             (True, "m4a", False))
            self.assertEqual(app.lossless_to(aiff.load(self.dir)), "m4a")
            start.assert_called_once_with("mp3", "pick", json.dumps(["a.flac"]))
            self.assertIsNone(app.fix_post("/api/dj/mp3", {"to": "m4a"}))  # the same pick again: nothing restarts
            self.assertEqual(start.call_count, 1)
            self.assertIsNone(app.fix_post("/api/dj/mp3", {"to": "aiff"}))
            self.assertEqual((mp3.load(self.dir)["on"], aiff.load(self.dir)["auto"]), (False, True))
            self.assertEqual(app.lossless_to(aiff.load(self.dir)), "aiff")
            self.assertIsNone(app.fix_post("/api/dj/mp3", {"to": "keep"}))
            self.assertEqual(app.lossless_to(aiff.load(self.dir)), "keep")
            self.assertIsNone(app.fix_post("/api/dj/mp3", {"on": True}))  # the old switch: on, in the format last picked
            self.assertEqual(app.lossless_to(aiff.load(self.dir)), "m4a")


@unittest.skipUnless(FF, "needs ffmpeg")
class M4a(unittest.TestCase):
    def setUp(self):
        self.dir, self.src = tempfile.mkdtemp(), tempfile.mkdtemp()
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=f=220:d=6:r=44100,volume='0.2+0.6*sin(t)':eval=frame", "-ac", "2", "-c:a", "flac",
                        "-metadata", "title=Swell", "-metadata", "artist=Nobody", os.path.join(self.src, "a.flac")],
                       check=True)
        for p in (mock.patch.object(aiff, "safe", lambda d, s: {"a.flac", "a.m4a"}),
                  mock.patch.object(mp3.usb_tidy, "checked", lambda d, s: [
                      r for r in ("a.flac",) if os.path.exists(os.path.join(s, r))])):
            p.start()
            self.addCleanup(p.stop)

    def test_becomes_an_m4a_and_undoes(self):
        mp3.save(self.dir, {"on": True, "to": "m4a"})
        self.assertEqual(mp3.waiting(self.dir, self.src), ["a.flac"])
        for name in ("free.tsv", "library.tsv"):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(f"https://soundcloud.com/x/a\tNobody - Swell\t{os.path.join(self.src, 'a.flac')}\n")
        noted = lambda: [r[2] for name in ("free.tsv", "library.tsv") for r in aiff.soulseek.rows_of(self.dir, name, 3)]
        done, why = mp3.run(self.dir, self.src, ["a.flac"])
        self.assertEqual((done, why), (["a.m4a"], {}))
        self.assertEqual(noted(), [os.path.join(self.src, "a.m4a")] * 2)  # the song still counts as got, under its new name
        from mutagen.mp4 import MP4
        m = MP4(os.path.join(self.src, "a.m4a"))
        self.assertGreaterEqual(m.info.bitrate, 200_000)
        self.assertEqual((m.tags["\xa9nam"], m.tags["\xa9ART"]), (["Swell"], ["Nobody"]))
        self.assertFalse(os.path.exists(os.path.join(self.src, "a.flac")))
        self.assertEqual({new: old for old, new, _, _ in aiff.rows(self.dir)}["a.m4a"], "a.flac")  # records follow
        self.assertIn("a.m4a", mp3.undoable(self.dir))
        with mock.patch.object(aiff, "trash", lambda d, p, why: os.replace(p, os.path.join(self.dir, "t.m4a")) or
                               os.path.join(self.dir, "t.m4a")):
            done, why = mp3.run(self.dir, self.src, ["a.m4a"], back=True)
        self.assertEqual((done, why), (["a.flac"], {}))
        self.assertTrue(os.path.isfile(os.path.join(self.src, "a.flac")))
        self.assertEqual(noted(), [os.path.join(self.src, "a.flac")] * 2)


if __name__ == "__main__":
    unittest.main()
