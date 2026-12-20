"""Checks for File Convert (file_convert.py): its names never leave Downloads, nothing is overwritten, and the songs
it makes are never taken in as new downloads (freedl.py). Run with the private Python, with ffmpeg installed:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_file_convert

A temp folder stands in for Downloads: nothing of yours is touched."""
import io, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock

import file_convert as fc

FF = fc.encoder()


class Names(unittest.TestCase):
    def test_names_stay_in_the_folder(self):
        for bad in ("../../etc/passwd", "..", "a/b\\c:d.wav", "\x00\x1f.flac", " . "):
            name = fc.output_name(bad, False)
            self.assertNotIn("/", name)
            self.assertNotIn("\x00", name)
            self.assertNotIn(name, ("", ".", ".."))
        self.assertEqual(fc.output_name("Song.wav", True), "Song (converted)")
        self.assertLessEqual(len(fc.output_name("é" * 400 + ".flac", False).encode()), 170)

    def test_singles_are_known(self):
        self.assertTrue(fc.is_single("Song (converted).mp3"))
        self.assertTrue(fc.is_single("Song (converted) (2).mp3"))
        self.assertFalse(fc.is_single("Song.mp3"))

    def test_batch_folders_are_only_its_own(self):
        with self.assertRaises(fc.Problem):
            fc.batch_folder("../Desktop")
        with self.assertRaises(fc.Problem):
            fc.batch_folder("The Crate Converted 2026-12-19 abc/../../x")
        fc.batch_folder("The Crate Converted 2026-12-19 0123456789ab")

    def test_bad_asks_are_refused(self):
        for args in ((10, "a.wav", "exe"), (0, "a.wav", "mp3"), (fc.MAX_UPLOAD + 1, "a.wav", "mp3"), (10, "", "mp3")):
            with self.assertRaises(fc.Problem):
                fc.convert(io.BytesIO(b"x" * 10), *args)

    def test_no_ffmpeg_fetches_it_in_the_background(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(fc, "DOWNLOADS", Path(d)), \
                mock.patch.object(fc.mp3tools, "find", lambda n: ""), mock.patch.object(fc.mp3tools, "busy", lambda: False), \
                mock.patch.object(fc.threading, "Thread") as thread:
            with self.assertRaises(fc.Problem):
                fc.convert(io.BytesIO(b"x" * 10), 10, "a.wav", "mp3")
            thread.assert_called_once()
            self.assertEqual(os.listdir(d), [])

    def test_only_formats_its_ffmpeg_can_make(self):
        # Homebrew's ffmpeg has no libvorbis: Ogg isn't offered, and asked for anyway it says why (not "unreadable")
        no_vorbis = {spec[2][1] for spec in fc.FORMATS.values()} - {"libvorbis"}
        with mock.patch.object(fc, "encoder", lambda: "/x/ffmpeg"), mock.patch.object(fc, "encoders", lambda ff: no_vorbis):
            self.assertNotIn("ogg", fc.formats())
            self.assertIn("mp3", fc.formats())
            with self.assertRaisesRegex(fc.Problem, "can't make Ogg"):
                fc.convert(io.BytesIO(b"x" * 10), 10, "a.wav", "ogg")
        with mock.patch.object(fc, "encoder", lambda: ""):
            self.assertEqual(set(fc.formats()), set(fc.FORMATS))  # (still being fetched: all of them)

    @unittest.skipUnless(FF, "needs ffmpeg")
    def test_encoders_are_read_from_ffmpeg(self):
        self.assertTrue({"flac", "pcm_s24le", "pcm_s24be"} <= fc.encoders(FF))
        self.assertEqual(fc.encoders("/no/such/ffmpeg"), set())

    def test_reveal_only_inside_downloads(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(fc, "DOWNLOADS", Path(d)):
            for folder, file in (("", "../x (converted).mp3"), ("", "Song.mp3"), ("../Desktop", "")):
                with self.assertRaises(fc.Problem):
                    fc.reveal(folder, file)


@unittest.skipUnless(FF, "needs ffmpeg")
class Convert(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.down = Path(self.tmp.name) / "Downloads"
        self.down.mkdir()
        p = mock.patch.object(fc, "DOWNLOADS", self.down)
        p.start()
        self.addCleanup(p.stop)
        self.wav = Path(self.tmp.name) / "in.wav"
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:d=2", "-ac", "2", str(self.wav)],
                       check=True)

    def go(self, name, fmt="flac", batch=""):
        data = self.wav.read_bytes()
        return fc.convert(io.BytesIO(data), len(data), name, fmt, batch)

    def test_never_overwrites_and_leaves_no_work_files(self):
        self.assertEqual(self.go("Song.wav"), {"file": "Song (converted).flac", "folder": ""})
        self.assertEqual(self.go("Song.wav"), {"file": "Song (converted) (2).flac", "folder": ""})
        self.assertEqual(self.go("../../Song.wav"), {"file": "_.._Song (converted).flac", "folder": ""})
        self.assertEqual(sorted(os.listdir(self.down)),
                         ["Song (converted) (2).flac", "Song (converted).flac", "_.._Song (converted).flac"])

    def test_batch_goes_in_its_folder(self):
        batch = "The Crate Converted 2026-12-19 0123456789ab"
        self.assertEqual(self.go("a.wav", "mp3", batch), {"file": "a.mp3", "folder": batch})
        self.assertTrue((self.down / batch / "a.mp3").is_file())

    def test_not_audio_is_refused(self):
        with self.assertRaises(fc.Problem):
            fc.convert(io.BytesIO(b"#!/bin/sh\necho hi\n"), 18, "x.wav", "mp3")
        self.assertEqual(os.listdir(self.down), [])

    def test_freedl_skips_what_it_made(self):
        import freedl  # its Downloads walk leaves out these folders and files (its inbox step)
        self.assertIs(freedl.BATCH_NAME, fc.BATCH_NAME)
        self.assertIs(freedl.is_single, fc.is_single)
        self.assertTrue(fc.is_single(self.go("Song.wav", "mp3")["file"]))
        self.assertTrue(fc.BATCH_NAME.fullmatch("The Crate Converted 2026-12-19 0123456789ab"))  # file-convert.js

if __name__ == "__main__":
    unittest.main()
