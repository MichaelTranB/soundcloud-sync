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
    open(os.path.join(d, "soulseek-started.csv"), "w").close()
    open(os.path.join(d, "bin", "prepares"), "a").write("x")
    n = os.path.getsize(os.path.join(d, "bin", "prepares"))
    open(os.path.join(d, "soulseek-searched.tsv"), "w").write(f"L{n}\tNobody\tNoise\t1\n")
    if os.environ.get("OTHER_WAYS"):  # (songs with other ways to write them: a second turn to come)
        open(os.path.join(d, "bin", "second-turn"), "w").close()
        open(os.path.join(d, "soulseek-searched.tsv"), "w").write("L\tNobody\tNoise 1\t1\nL\tNobody\tNoise 2\t0\n")
elif sys.argv[1] == "record" and os.environ.get("RECORD_BREAKS"):
    sys.exit("disk full")
elif sys.argv[1] == "turn":  # (a second turn only when a test leaves songs for it)
    more = os.path.join(d, "bin", "second-turn")
    asked = open(os.path.join(d, "bin", "turns"), "a+")
    asked.write(sys.argv[4])
    open(os.path.join(d, "bin", "cut"), "a").write(" ".join(sys.argv[4:]) + "\n")
    asked.seek(0)
    if sys.argv[4] == "2" and os.path.exists(os.path.join(d, "bin", "turn-breaks")):
        sys.exit("no list")
    come = os.path.exists(os.path.join(d, "bin", "comes-in-the-wait")) and asked.read().count("2") > 1
    started = os.path.join(d, "soulseek-started.csv")
    tried = open(started).read().count("Noise 2") if os.path.exists(started) else 0  # (its other ways, one a turn)
    more = os.path.exists(more) and not come and tried < int(os.environ.get("WAYS", "1"))
    print(os.environ.get("ROWS", "7") if sys.argv[4] == "1" or (sys.argv[4] == "2" and more) or (
        sys.argv[4] == "3" and os.path.exists(os.path.join(d, "bin", "third-turn"))) else 0)
    open(os.path.join(d, "soulseek-turn.csv"), "w").write("artist,title\nNobody,Noise " + sys.argv[4] + "\n")
elif sys.argv[1] == "ways":  # (WAYS_LEFT 0: an earlier sync searched them all)
    print(os.environ.get("WAYS_LEFT", "1" if os.environ.get("OTHER_WAYS") else "0"))
elif sys.argv[1] == "tally":
    print(0, 1)
elif sys.argv[1] == "missed":
    open(os.path.join(d, "missed-args"), "w").write(" ".join(sys.argv[4:]))
'''
STUB_SOCKSEEK = '#!/bin/sh\necho "$@" >>"$(dirname "$0")/sockseek-args"\necho "Job List: "\n'
STUB_SECURITY = '#!/bin/sh\ncase "$*" in *-w*) echo pass ;; *) echo \'    "acct"<blob>="someone"\' ;; esac\n'


class Passes(unittest.TestCase):
    """soulseek.sh run in a temp folder with stand-ins for sockseek, the Keychain and the Python steps."""
    def run_sh(self, fast_setting=None, searches=False, env_more=None, sock=None):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(os.path.join(HERE, "soulseek.sh"), d)
        shutil.copy(os.path.join(HERE, "slskshare.py"), d)  # (its BUSY note: claim and unclaim)
        open(os.path.join(d, "soulseek.py"), "w").write(STUB_PY)
        open(os.path.join(d, "safety.py"), "w").write("")
        bin_ = os.path.join(d, "bin")
        os.makedirs(bin_)
        sock = STUB_SOCKSEEK.replace('echo "Job List: "', 'date +%s >>"$(dirname "$0")/sockseek-times"\n'
                                     'echo "[info] [jobs] [1] SongJob: searching: A - B"\necho "Job List: "'
                                     ) if searches else (sock or STUB_SOCKSEEK)
        for name, text in (("sockseek", sock), ("security", STUB_SECURITY)):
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
        env.update(env_more or {})
        self.dir = d
        # (its exit status isn't read by sync.sh, and is 1 when the last grep finds no problem)
        subprocess.run(["zsh", os.path.join(d, "soulseek.sh")], env=env, capture_output=True, timeout=60)
        calls = open(os.path.join(bin_, "sockseek-args")).read().splitlines()
        missed = os.path.join(d, "missed-args")  # (not written after a failed pass: nothing counts as missed)
        return calls, open(missed).read().split() if os.path.exists(missed) else None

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

    def test_a_search_by_name_stands_in_line_longer_than_a_sync(self):
        """A song only one person had was given up on after 30 seconds in the line at their computer (Dec 23)."""
        calls, _ = self.run_sh(env_more={"SLSK_ONLY": "/songs-asked-for"})
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertIn("--max-stale-time 1800000 ", c)
        # its other spellings mostly bring up the same people's files: a shorter wait
        calls, _ = self.run_sh(True, sock=self.TWICE + 'echo "Job List: "\n', env_more={
            "SLSK_ONLY": "/songs-asked-for", "ROWS": "1"})
        self.assertEqual([c.split("--max-stale-time ")[1].split()[0] for c in calls], ["1800000", "300000"])
        for c in self.run_sh(env_more={"SLSK_ONLY": ""})[0]:  # a sync, with hundreds of songs
            self.assertNotIn("--max-stale-time", c)

    def test_nobody_is_asked_for_two_files_at_once(self):
        """Six songs from the same two people, asked for all together, were all turned down (Dec 23)."""
        for env in ({}, {"SLSK_ONLY": "/songs-asked-for"}):
            calls, _ = self.run_sh(env_more=env)
            self.assertEqual(len(calls), 2)
            for c in calls:
                self.assertIn("--concurrent-jobs 1 ", c)
                self.assertEqual(c.count("--concurrent-jobs"), 1)

    def test_searches_stay_under_soulseeks_limit_across_passes(self):
        # Soulseek bars a name that searches too fast (~30 min): 34 searches per window, and a pass that searched
        # makes the next one wait out the window (SLSK_WINDOW, 220 s for real).
        calls, _ = self.run_sh(searches=True, env_more={"SLSK_WINDOW": "3"})
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertIn("--searches-per-time 34 --searches-renew-time 3 --concurrent-searches 2", c)
        t = [int(x) for x in open(os.path.join(self.dir, "bin", "sockseek-times")).read().split()]
        self.assertGreaterEqual(t[1] - t[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".soulseek-busy")))  # sharing may start again

    def test_searches_are_noted_while_the_pass_runs(self):
        """A pass stopped midway (the Mac shut, The Crate killed) still made its searches: the wait counts them."""
        sock = ('#!/bin/sh\nB="$(dirname "$0")"\necho "$@" >>"$B/sockseek-args"\n'
                'echo "[info] [jobs] [1] SongJob: searching: A - B"\n'
                'for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do\n'
                '  [ -f "$B/../.soulseek-searched" ] && { echo yes >>"$B/seen-live"; break; }\n  sleep 0.5\ndone\n'
                'echo "Job List: "\n')
        calls, _ = self.run_sh(sock=sock, env_more={"SLSK_WINDOW": "1"})
        self.assertEqual(len(calls), 2)
        with open(os.path.join(self.dir, "bin", "seen-live")) as f:
            self.assertEqual(f.read().split(), ["yes", "yes"])

    TWICE = ('#!/bin/sh\nB="$(dirname "$0")"\necho "$@" >>"$B/sockseek-args"\ntail -1 "$1" >>"$B/asked"\n'
             'date +%s >>"$B/sockseek-times"\ntouch "$B/second-turn"\n')

    def test_each_pass_asks_for_other_spellings_in_a_second_turn(self):
        """All of a song's spellings went in one go: one found was fetched again under each of the others (Dec 24)."""
        calls, _ = self.run_sh(True, sock=self.TWICE + 'echo "[1] SongJob: searching: A - B"\necho "Job List: "\n',
                               env_more={"SLSK_WINDOW": "3"})
        self.assertEqual(len(calls), 2)
        with open(os.path.join(self.dir, "bin", "asked")) as f:
            self.assertEqual(f.read().split("\n")[:2], ["Nobody,Noise 1", "Nobody,Noise 2"])
        with open(os.path.join(self.dir, "bin", "sockseek-times")) as f:
            t = [int(x) for x in f.read().split()]
        self.assertGreaterEqual(t[1] - t[0], 2)  # (its searches wait out the first turn's, as between passes)
        with open(os.path.join(self.dir, "soulseek-run.log")) as f:
            self.assertEqual(f.read().count("SongJob: searching:"), 2)  # both turns are in the run's log, once each

    def test_a_songs_other_spellings_go_one_turn_each_without_needless_waits(self):
        """They went out together, so the rest were still fetched after one had brought the song. A song or two makes
        too few searches to need Soulseek's wait before each."""
        def times(rows, window):
            self.run_sh(True, sock=self.TWICE + 'echo "[1] SongJob: searching: A - B"\necho "Job List: "\n',
                        env_more={"SLSK_WINDOW": window, "ROWS": rows, "WAYS": "3"})
            with open(os.path.join(self.dir, "bin", "turns")) as f:
                turns = f.read()
            with open(os.path.join(self.dir, "bin", "sockseek-times")) as f:
                t = [int(x) for x in f.read().split()]
            with open(os.path.join(self.dir, "soulseek-started.csv")) as f:
                self.assertEqual(f.read().split(), ["Nobody,Noise", "1"] + ["Nobody,Noise", "2"] * 3)
            return turns, len(t), t[-1] - t[0]
        turns, n, took = times("1", "60")
        self.assertEqual((turns, n), ("122223", 4))
        self.assertLess(took, 30)
        turns, n, took = times("3", "3")  # 15 searches a turn: two turns fit in one window, the third waits
        self.assertEqual((turns, n), ("1222223", 4))
        self.assertGreaterEqual(took, 2)

    def test_a_second_turn_that_never_started_is_a_failed_pass(self):
        _, missed = self.run_sh(True, sock=self.TWICE + '[ "$(grep -c . "$B/asked")" -gt 1 ] || echo "Job List: "\n',
                                env_more={"SLSK_WINDOW": "1"})
        self.assertIsNone(missed)
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            self.assertIn("320 MP3 pass: FAILED, see soulseek-run.log", f.read())

    def crashes_once(self, last):
        """A sockseek that has listed its songs, then stops by itself the first time it runs."""
        sock = ('#!/bin/sh\nB="$(dirname "$0")"\necho "$@" >>"$B/sockseek-args"\necho "Job List: "\n'
                '[ -f "$B/ran" ] && exit 0\ntouch "$B/ran"\n' + last + '\n')
        calls, _ = self.run_sh(True, sock=sock)
        self.assertEqual(len(calls), 2)  # (run again, with the exact searches only)
        self.assertIn("--desperate", calls[0])
        self.assertNotIn("--desperate", calls[1])

    def test_a_second_turn_whose_list_cant_be_made_is_a_failed_pass(self):
        """It was left out without a word, and the pass said it had looked for everything."""
        calls, missed = self.run_sh(True, sock=self.TWICE + 'touch "$B/turn-breaks"\necho "Job List: "\n',
                                    env_more={"SLSK_WINDOW": "1"})
        self.assertEqual(len(calls), 1)
        self.assertIsNone(missed)
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            self.assertIn("320 MP3 pass: FAILED, see soulseek-run.log", f.read())

    def test_a_long_first_turn_leaves_time_for_the_second(self):
        """It took the whole pass: the first songs never had their other ways tried, so none was ever done with and
        every sync began with the same songs. The wait before the second one's searches is left out of its time too."""
        calls, missed = self.run_sh(True, env_more=self.SHORT, sock=self.LONG + 'echo "Job List: "\n')
        self.assertEqual(len(calls), 2)
        self.assertEqual(missed, ["soulseek-pass.log"])  # (the songs both turns finished are done with for some days)
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            self.assertIn("320 MP3 pass: stopped at its time limit", f.read())
        with open(os.path.join(self.dir, "bin", "cut")) as f:
            self.assertEqual(f.read().split("\n")[:4], ["1", "2", "2", "2"])

    def test_ways_an_earlier_sync_searched_never_cut_the_first_turn_short(self):
        """With none left to try, the first turn was still ended early: its download lost its place in the line, and
        the same search was made again in the last turn."""
        self.run_sh(True, env_more={**self.SHORT, "WAYS_LEFT": "0"}, sock=self.LONG)
        with open(os.path.join(self.dir, "bin", "turns")) as f:
            self.assertEqual(f.read(), "1")  # (it had the whole pass)

    def test_songs_a_cut_first_turn_never_came_to_get_the_time_that_is_left(self):
        """With no other ways to try for the songs it did finish, a third of the pass's time went unused."""
        calls, _ = self.run_sh(True, env_more={**self.SHORT, "SLSK_WINDOW": "2"}, sock=self.LONG.replace(
            "echo x", 'mv "$B/second-turn" "$B/third-turn" 2>/dev/null; echo x', 1) + 'echo "Job List: "\n')
        self.assertEqual(len(calls), 2)
        with open(os.path.join(self.dir, "bin", "cut")) as f:
            self.assertEqual(f.read().split("\n")[:4], ["1", "2", "3", "3"])
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            self.assertIn("320 MP3 pass: stopped at its time limit", f.read())

    # 10 seconds for the pass, 4 of them the wait between two turns' searches; the first turn never ends by itself
    SHORT = {"OTHER_WAYS": "1", "SLSK_WINDOW": "4", "SLSK_HOURS": "0.00278", "SLSK_TICK": "0.2"}
    LONG = ('#!/bin/sh\nB="$(dirname "$0")"\necho x >>"$B/sockseek-args"\n[ "$(grep -c . "$B/sockseek-args")" -gt 1 ] || '
            '{ echo "Job List: "; echo "[1] SongJob: searching: A - B"; exec sleep 40; }\n')

    def test_a_first_turn_cut_short_never_hides_a_second_that_never_started(self):
        calls, missed = self.run_sh(True, env_more=self.SHORT, sock=self.LONG)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(missed)
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            self.assertIn("320 MP3 pass: FAILED, see soulseek-run.log", f.read())

    def test_a_pass_whose_files_couldnt_be_checked_is_a_failed_pass(self):
        calls, missed = self.run_sh(True, env_more={"OTHER_WAYS": "1", "RECORD_BREAKS": "1", "SLSK_WINDOW": "1"})
        self.assertEqual(len(calls), 1)  # (no second turn: what came in may be the song it would look for)
        self.assertIsNone(missed)
        with open(os.path.join(self.dir, "soulseek.log")) as f:
            log = f.read()
        self.assertIn("disk full", log)
        self.assertIn("320 MP3 pass: FAILED (couldn't check what came in", log)

    def test_a_song_that_came_in_during_the_wait_is_not_searched_again(self):
        calls, missed = self.run_sh(True, sock=self.TWICE + 'touch "$B/comes-in-the-wait"\n'
                                    'echo "[1] SongJob: searching: A - B"\necho "Job List: "\n',
                                    env_more={"SLSK_WINDOW": "2"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(missed, ["soulseek-pass.log"])
        with open(os.path.join(self.dir, "bin", "turns")) as f:
            self.assertEqual(f.read(), "1223")  # its list is made again once the wait is over

    def test_out_of_memory_is_a_crash_and_is_tried_again(self):
        """It says only "Out of memory." (Dec 23): the pass read as finished, so songs it never reached weren't
        searched that night."""
        self.crashes_once('echo "Out of memory."')

    def test_an_unhandled_cli_error_is_a_crash_and_is_tried_again(self):
        self.crashes_once('echo "[error] Unhandled CLI error"')

    def test_a_crash_that_says_nothing_is_tried_again(self):
        self.crashes_once("kill -ABRT $$")

    def test_each_try_of_a_pass_says_what_it_searched(self):
        """prep writes the list again before the second try, and the run's log keeps both: read by the later list
        alone, the first try's results were put down to other songs."""
        self.run_sh(sock='#!/bin/sh\nB="$(dirname "$0")"\necho "$@" >>"$B/sockseek-args"\necho "Job List: "\n'
                         '[ -f "$B/ran" ] && exit 0\ntouch "$B/ran"\nkill -ABRT $$\n')
        def said(log):
            with open(os.path.join(self.dir, log)) as f:
                return [line.split("\t")[0].rstrip() for line in f if line.startswith(("(searched) ", "Job List: "))]
        first, again, mp3 = (["(searched) L%d" % n, "Job List:"] for n in (1, 2, 3))
        self.assertEqual(said("soulseek-lossless.log"), first + again)
        self.assertEqual(said("soulseek-pass.log"), mp3)
        self.assertEqual(said("soulseek-run.log"), first + again + mp3)

    def test_a_song_called_out_of_memory_is_no_crash(self):
        calls, _ = self.run_sh(True, sock='#!/bin/sh\necho "$@" >>"$(dirname "$0")/sockseek-args"\n'
                                          'echo "[1] SongJob: searching: A - Out of memory"\necho "Job List: "\n',
                               env_more={"SLSK_WINDOW": "1"})
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
