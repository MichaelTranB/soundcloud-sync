"""Checks for the fake-320 check (audio.fake), how Soulseek files meet it (soulseek.judge, check_all) and the Best / Fast
choice for Soulseek (dj.py's options, soulseek.sh). Run with ffmpeg installed (it makes the stand-in songs):

    python3 -m unittest test_fake

Made-up songs (pink noise, which has sound all the way up like music does) and temp folders stand in: nothing of
yours is read or written, Soulseek is never asked, and the Keychain is never read."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import audio, dj, soulseek

FF = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if os.path.exists(p)), None)
HERE = os.path.dirname(os.path.abspath(__file__))


def ff(*args):
    subprocess.run([FF, "-v", "error", "-y", *args], check=True)


class Cutoff(unittest.TestCase):
    """The cliff rule on its own, on made-up band levels (dB, one a 500 Hz band from 11 kHz)."""
    def levels(self, cut_khz=None, fall=1.0, floor=-60.0):
        out = []
        for lo in audio.EDGES:
            if cut_khz and lo >= cut_khz * 1000:
                out.append(floor + (lo % 1000) / 1000)  # flat noise floor (under 1 dB of ripple)
            else:
                out.append(-20 - fall * (lo - 11000) / 500)
        return out

    def test_full_band_is_fine(self):
        self.assertEqual(audio.cutoff(self.levels()), 0)

    def test_gentle_fall_is_fine(self):  # a song that is only quiet up top: it falls, but there's no flat floor
        self.assertEqual(audio.cutoff(self.levels(fall=3)), 0)

    def test_cliff_at_16(self):
        self.assertEqual(audio.cutoff(self.levels(16)), 16)

    def test_cliff_at_185(self):  # a ~192 kbps file saved again as 320
        self.assertEqual(audio.cutoff(self.levels(18.5)), 18.5)

    def test_cliff_at_19_is_fine(self):  # a real 320 (LAME's own lowpass sits at 19.5-20 kHz)
        self.assertEqual(audio.cutoff(self.levels(19.5)), 0)

    def test_unreadable(self):
        self.assertEqual(audio.cutoff(None), 0)
        self.assertEqual(audio.fake("/no/such/file.mp3"), "")


@unittest.skipUnless(FF, "needs ffmpeg")
class RealFiles(unittest.TestCase):
    """A true 320 made from lossless, against a 128 kbps MP3 saved again as 320 and as FLAC."""
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.mkdtemp()
        cls.src = os.path.join(cls.t, "src.wav")
        ff("-f", "lavfi", "-i", "anoisesrc=color=pink:d=8:a=0.3:r=44100", "-ac", "2", cls.src)
        cls.true = os.path.join(cls.t, "true.mp3")
        ff("-i", cls.src, "-c:a", "libmp3lame", "-b:a", "320k", cls.true)
        low = os.path.join(cls.t, "low.mp3")
        ff("-i", cls.src, "-c:a", "libmp3lame", "-b:a", "128k", low)
        cls.fake = os.path.join(cls.t, "fake.mp3")
        ff("-i", low, "-c:a", "libmp3lame", "-b:a", "320k", cls.fake)
        cls.fake_flac = os.path.join(cls.t, "fake.flac")
        ff("-i", low, "-c:a", "flac", cls.fake_flac)
        cls.quiet = os.path.join(cls.t, "quiet.wav")  # dark but real: it falls gently up top
        ff("-i", cls.src, "-af", "lowpass=f=6000:p=1", cls.quiet)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.t, ignore_errors=True)

    def test_true_320_and_lossless_pass(self):
        self.assertEqual(audio.fake(self.true), "")
        self.assertEqual(audio.fake(self.src), "")

    def test_fakes_caught(self):
        for f in (self.fake, self.fake_flac):
            why = audio.fake(f)
            self.assertIn("lower-quality", why, f)
            self.assertTrue(15 <= audio.cutoff(audio.bands(f)) <= 18.5)

    def test_dark_song_passes(self):
        self.assertEqual(audio.fake(self.quiet), "")

    def test_judge_throws_back_a_fake(self):
        self.assertIn("lower-quality", soulseek.judge(self.fake, "Nobody - Noise", 8))
        self.assertEqual(soulseek.judge(self.true, "Nobody - Noise", 8), "")
        # two fakes already thrown back for the track: the next one is kept (the page asks instead)
        self.assertEqual(soulseek.judge(self.fake, "Nobody - Noise", 8, sound=False), "")


class KeptFiles(unittest.TestCase):
    """Soulseek files kept before the fake check existed are looked at once; then not again while they're the same."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.song = os.path.join(self.d, "Nobody - Noise.mp3")
        with open(self.song, "wb") as f:
            f.write(b"\0" * 1000)
        st = os.stat(self.song)
        with open(os.path.join(self.d, "soulseek.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/b\tNobody - Noise\t{self.song}\n")
        with open(os.path.join(self.d, soulseek.CHECKED), "w") as f:  # as an older check left it: no fake mark
            json.dump({self.song: [st.st_size, int(st.st_mtime), ""]}, f)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_looked_at_once(self):
        with mock.patch.object(audio, "fake", return_value="made from a lower-quality file") as fake:
            soulseek.check_all(self.d, self.d)
            soulseek.check_all(self.d, self.d)
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(soulseek.suspects(self.d), {self.song: "made from a lower-quality file"})

    def test_older_why_kept(self):
        seen = soulseek.load_checked(self.d)
        seen[self.song][2] = "another version: x"
        soulseek.dump(self.d, soulseek.CHECKED, seen)
        with mock.patch.object(audio, "fake", return_value="made from a lower-quality file"):
            soulseek.check_all(self.d, self.d)
        self.assertEqual(soulseek.suspects(self.d)[self.song], "another version: x")


class Strikes(unittest.TestCase):
    def test_fakes_never_rest_a_track(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        now = int(time.time())
        fake = soulseek.FAKE + ": nothing above 16 kHz"
        with open(os.path.join(d, soulseek.WRONG), "w") as f:
            for i in range(3):
                f.write(f"L\t{now}\t{100 + i}\tpeer\tx.mp3\tcheck\t{fake}\n")
            f.write(f"M\t{now}\t5\tpeer\tx.mp3\tcheck\tit is 3:00 long, the playlist's song is 4:00\n")
        got = soulseek.strikes(d)
        self.assertNotIn("L", got)
        self.assertEqual(got["M"][0], 1)


class Option(unittest.TestCase):
    def test_best_to_start_and_fast_saved(self):
        d = tempfile.mkdtemp()
        self.assertIs(dj.options(d)["fast"], False)
        self.assertIsNone(dj.set_options(d, {"fast": True}))
        self.assertIs(dj.options(d)["fast"], True)
        self.assertIsNotNone(dj.set_options(d, {"fast": "yes"}))
        shutil.rmtree(d, ignore_errors=True)


STUB_PY = r'''import os, sys
d = sys.argv[2]
if sys.argv[1] == "prepare":
    open(os.path.join(d, "soulseek.csv"), "w").write("artist,title\nNobody,Noise\n")
elif sys.argv[1] == "missed":
    open(os.path.join(d, "missed-args"), "w").write(" ".join(sys.argv[4:]))
'''
STUB_SOCKSEEK = '#!/bin/sh\necho "$@" >>"$(dirname "$0")/sockseek-args"\necho "Job List: "\n'
STUB_SECURITY = '#!/bin/sh\ncase "$*" in *-w*) echo pass ;; *) echo \'    "acct"<blob>="someone"\' ;; esac\n'


class Passes(unittest.TestCase):
    """soulseek.sh run in a temp folder with stand-ins for sockseek, the Keychain and the Python steps."""
    def run_sh(self, fast_setting=None):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(os.path.join(HERE, "soulseek.sh"), d)
        open(os.path.join(d, "soulseek.py"), "w").write(STUB_PY)
        open(os.path.join(d, "safety.py"), "w").write("")
        bin_ = os.path.join(d, "bin")
        os.makedirs(bin_)
        for name, text in (("sockseek", STUB_SOCKSEEK), ("security", STUB_SECURITY)):
            p = os.path.join(bin_, name)
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
        if fast_setting is not None:
            with open(os.path.join(d, "dj-settings.json"), "w") as f:
                json.dump({"fast": fast_setting}, f)
        env = {**os.environ, "SLSK": os.path.join(d, "music"), "SOCKSEEK": os.path.join(bin_, "sockseek"),
               "PATH": bin_ + ":" + os.environ["PATH"]}
        env.pop("SLSK_FAST", None)
        # (its exit status isn't read by sync.sh, and is 1 when the last grep finds no problem)
        subprocess.run(["zsh", os.path.join(d, "soulseek.sh")], env=env, capture_output=True, timeout=60)
        calls = open(os.path.join(bin_, "sockseek-args")).read().splitlines()
        return calls, open(os.path.join(d, "missed-args")).read().split()

    def test_best_looks_for_lossless_first(self):
        calls, logs = self.run_sh()
        self.assertEqual(len(calls), 2)
        self.assertIn("--format flac,wav,aiff,aif,alac", calls[0])
        self.assertIn("--format mp3 --min-bitrate 320 --strict-conditions", calls[1])
        self.assertEqual(logs, ["soulseek-lossless.log", "soulseek-pass.log"])

    def test_fast_takes_320_mp3s_only(self):
        calls, logs = self.run_sh(True)
        self.assertEqual(len(calls), 1)
        self.assertIn("--format mp3 --min-bitrate 320 --strict-conditions", calls[0])
        self.assertEqual(logs, ["soulseek-pass.log"])


if __name__ == "__main__":
    unittest.main()
