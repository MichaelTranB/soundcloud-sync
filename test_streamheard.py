"""A Soulseek file whose names don't say it's the playlist's song is listened to (streamheard.py, soulseek.listen):

    python3 -m unittest test_streamheard

Temp folders and made-up sound stand in: nothing is fetched, nothing of yours is read or written and the real Trash is
never touched."""
import contextlib, csv, io, os, shutil, tempfile, unittest
from unittest import mock

import soulseek, streamcues, streamheard, swap

LINK = "https://soundcloud.com/whzly/crankthat"
FLIP = "https://soundcloud.com/griz/getyourfreakon"
SPOTIFY = "https://open.spotify.com/track/1"


class Listen(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.music = os.path.join(self.d, "music")
        self.bin = os.path.join(self.d, "bin")
        os.makedirs(self.music)
        os.makedirs(self.bin)
        self.asked, self.sound, self.tags = [], {}, {}
        moved = lambda d, p, word="thrown back": shutil.move(p, os.path.join(self.bin, os.path.basename(p)))
        for p in (mock.patch.object(soulseek, "trash", side_effect=moved), mock.patch.object(soulseek, "check_all"),
                  mock.patch.object(soulseek, "strays"), mock.patch.object(soulseek, "judge", return_value=""),
                  mock.patch.object(soulseek, "suspects", return_value={}),
                  mock.patch.object(soulseek, "inside", side_effect=lambda p: self.tags.get(p, (0.0, "", ""))),
                  mock.patch.object(streamheard, "of", side_effect=self.of)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.d)

    def of(self, d, link, path):
        self.asked.append((link, os.path.basename(path)))
        return self.sound.get(link)

    def got(self, link, artist, title, theirs, sound=None, tags=("", ""), at="someone"):
        """The playlist's song, and the file a peer gave for it (its name there, its tags, how much of it sounds
        like the song). Returns what record() kept."""
        p = os.path.join(self.music, f"{artist} - {title}.flac")
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        self.sound[link], self.tags[p] = sound, (133.0, *tags)
        with open(os.path.join(self.d, "to-buy.tsv"), "a") as f:
            f.write(f"{artist} - {title}\t{link}\t\t133\n")
        with open(os.path.join(self.music, ".index.sldl"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["filepath", "artist", "title", "state"])
            w.writerow([p, artist, title, "1"])
        self.said = io.StringIO()
        with mock.patch.object(soulseek, "sources", return_value={
                (artist.lower(), title.lower()): (at, theirs)}), contextlib.redirect_stdout(self.said):
            soulseek.record(self.d, self.music)
        return [os.path.basename(g[2]) for g in soulseek.load_got(self.d)]

    def test_another_artists_song_of_that_name_is_thrown_back(self):
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", r"Music\Sammy & Lesen - Crank That (2025).flac",
                                  sound=0.0), [])
        self.assertEqual(os.listdir(self.bin), ["WHZLY - Crank That.flac"])  # to the Trash, not deleted
        wrong = soulseek.load_wrong(self.d)
        self.assertEqual([(w[0], w[3], w[5], w[6]) for w in wrong], [(LINK, "someone", "check", soulseek.SOUND)])
        with open(os.path.join(self.d, "to-buy.tsv")) as f:
            self.assertIn(LINK, f.read())  # still to get
        self.assertIn("thrown back, not the playlist's song", self.said.getvalue())

    def test_the_song_itself_under_a_bare_name_is_kept(self):
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", "crank that final.flac", sound=0.95),
                         ["WHZLY - Crank That.flac"])
        self.assertEqual(self.asked, [(LINK, "WHZLY - Crank That.flac")])

    def test_when_it_cant_be_told_the_file_is_kept(self):
        # no internet, a private track, no tools: as before, the names and the length decide
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", "crank that.flac", sound=None),
                         ["WHZLY - Crank That.flac"])

    def test_an_unclear_score_keeps_it(self):
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", "crank that.flac", sound=streamheard.OTHER),
                         ["WHZLY - Crank That.flac"])

    def test_a_file_named_after_its_artist_is_never_listened_to(self):
        # a pool copy at another speed sounds unlike the upload and is still the song
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", r"x\WHZLY - Crank That (Clean).flac", sound=0.0),
                         ["WHZLY - Crank That.flac"])
        self.assertEqual(self.asked, [])

    def test_the_artist_in_its_tags_is_enough(self):
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", "01 crank.flac", 0.0, tags=("WHZLY", "Crank That")),
                         ["WHZLY - Crank That.flac"])
        self.assertEqual(self.asked, [])

    def test_a_folder_named_after_the_artist_says_nothing(self):
        self.assertEqual(self.got(LINK, "WHZLY", "Crank That", r"WHZLY\Sammy - Crank That.flac", sound=0.0), [])

    def test_a_remix_is_asked_for_its_maker_not_the_songs_artist(self):
        # the original names its artist: only the maker would say it's the remix
        self.assertEqual(self.got(LINK, "Soulja Boy", "Crank That (WHZLY Remix)",
                                  "Soulja Boy - Crank That.flac", sound=0.0), [])
        self.assertEqual(self.asked, [(LINK, "Soulja Boy - Crank That (WHZLY Remix).flac")])

    def test_a_spotify_song_has_nothing_to_compare_with(self):
        self.assertEqual(self.got(SPOTIFY, "WHZLY", "Crank That", "Sammy - Crank That.flac", sound=0.0),
                         ["WHZLY - Crank That.flac"])
        self.assertEqual(self.asked, [])

    def test_a_song_you_marked_ok_stays(self):
        with mock.patch.object(soulseek.okmark, "paths", return_value={
                os.path.realpath(os.path.join(self.music, "WHZLY - Crank That.flac"))}):
            self.assertEqual(self.got(LINK, "WHZLY", "Crank That", "Sammy - Crank That.flac", sound=0.0),
                             ["WHZLY - Crank That.flac"])

    def test_a_song_you_already_have_is_not_fetched_again(self):
        p = os.path.join(self.music, "WHZLY - Crank That.flac")
        with open(os.path.join(self.d, "free.tsv"), "w") as f:
            f.write(f"{FLIP}\tWHZLY - Crank That\t{p}\n")  # another track holds that very file
        self.got(LINK, "WHZLY", "Crank That", "Sammy - Crank That.flac", sound=0.0)
        self.assertEqual(self.asked, [])
        self.assertTrue(os.path.exists(p))

    def test_the_list_is_not_locked_while_a_song_is_fetched(self):
        # the page's own buttons write the same files: they don't wait for the internet
        free = []

        def of(d, link, path):
            import fcntl
            with open(os.path.join(d, ".to-buy.lock"), "a") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    free.append(True)
                except OSError:
                    free.append(False)
            return 0.0
        with mock.patch.object(streamheard, "of", side_effect=of):
            self.got(LINK, "WHZLY", "Crank That", "Sammy - Crank That.flac")
        self.assertEqual(free, [True])


class Kept(unittest.TestCase):
    """The files kept before the check was: listened to once, and only marked (the page asks)."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.asked, self.sound = [], {}
        p = mock.patch.object(streamheard, "of", side_effect=lambda d, link, path: (
            self.asked.append(link), self.sound.get(link))[1])
        p.start()
        self.addCleanup(p.stop)

    def kept(self, *songs):
        """songs: (link, name, the peer's file). Returns their files here."""
        out = [os.path.join(self.d, n + ".mp3") for _, n, _ in songs]
        for p in out:
            open(p, "w").close()
        soulseek.save_got(self.d, [(l, n, p) for (l, n, _), p in zip(songs, out)])
        soulseek.save_from(self.d, {p: ("someone", theirs) for (_, _, theirs), p in zip(songs, out)})
        return out

    def test_a_wrong_one_is_marked_not_thrown_back_and_heard_once(self):
        bad, good = self.kept((LINK, "WHZLY - Crank That", r"x\Sammy & Lesen - Crank That.flac"),
                              (FLIP, "GRiZ - Get Your Freak On", r"x\get ur freak on.flac"))
        self.sound.update({LINK: 0.0, FLIP: 0.9})
        soulseek.listen_kept(self.d)
        self.assertEqual(soulseek.suspects(self.d), {bad: soulseek.SOUND})
        self.assertTrue(os.path.exists(bad))
        soulseek.listen_kept(self.d)
        self.assertEqual(sorted(self.asked), sorted([LINK, FLIP]))

    def test_named_after_its_artist_or_no_soundcloud_song_or_marked_ok_isnt_heard(self):
        a, b, c = self.kept((LINK, "WHZLY - Crank That", r"x\WHZLY - Crank That.flac"),
                            (SPOTIFY, "WHZLY - Other", r"x\Sammy - Other.flac"),
                            (FLIP, "GRiZ - Get Your Freak On", r"x\Jaws - Freak.flac"))
        with mock.patch.object(soulseek.okmark, "paths", return_value={os.path.realpath(c)}):
            soulseek.listen_kept(self.d)
        self.assertEqual(self.asked, [])

    def test_one_that_couldnt_be_told_is_tried_again_after_a_week(self):
        self.kept((LINK, "WHZLY - Crank That", r"x\Sammy - Crank That.flac"))
        soulseek.listen_kept(self.d)
        soulseek.listen_kept(self.d)
        self.assertEqual(self.asked, [LINK])
        self.assertEqual(soulseek.suspects(self.d), {})
        heard = soulseek.load_heard(self.d)
        heard[LINK][2] -= 8 * 86400
        soulseek.dump(self.d, soulseek.HEARD, heard)
        soulseek.listen_kept(self.d)
        self.assertEqual(self.asked, [LINK, LINK])

    def test_a_new_file_for_the_song_is_heard_anew_and_the_old_score_says_nothing_of_it(self):
        self.kept((LINK, "WHZLY - Crank That", r"x\Sammy - Crank That.flac"))
        self.sound[LINK] = 0.0
        soulseek.listen_kept(self.d)
        self.kept((LINK, "WHZLY - Crank That", r"y\crank that.flac"))
        self.assertEqual(soulseek.suspects(self.d), {})
        self.sound[LINK] = 0.9
        soulseek.listen_kept(self.d)
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(soulseek.suspects(self.d), {})

    def test_turned_away_it_stops_asking_and_goes_on_the_next_time(self):
        self.kept(*[(f"https://soundcloud.com/a/{i}", f"WHZLY - Song {i}", f"x{i}.flac") for i in range(9)])
        soulseek.listen_kept(self.d)
        self.assertEqual(len(self.asked), 3)  # not all nine
        self.sound.update({f"https://soundcloud.com/a/{i}": 0.9 for i in range(9)})
        soulseek.listen_kept(self.d)
        self.assertEqual(len(self.asked), 9)

    def test_never_more_than_a_few_in_one_go_and_a_gone_song_is_forgotten(self):
        songs = [(f"https://soundcloud.com/a/{i}", f"WHZLY - Song {i}", f"x{i}.flac") for i in range(5)]
        self.kept(*songs)
        self.sound.update({s[0]: 0.9 for s in songs})
        with mock.patch.object(soulseek, "HEAR_MOST", 2):
            for n in (2, 4, 5, 5):
                soulseek.listen_kept(self.d)
                self.assertEqual(len(self.asked), n)
        self.assertEqual(len(soulseek.load_heard(self.d)), 5)
        self.kept(songs[0])
        soulseek.listen_kept(self.d)
        self.assertEqual(list(soulseek.load_heard(self.d)), [songs[0][0]])


    def test_out_of_time_no_more_are_started(self):
        self.kept(*[(f"https://soundcloud.com/a/{i}", f"WHZLY - Song {i}", f"x{i}.flac") for i in range(9)])
        self.sound.update({f"https://soundcloud.com/a/{i}": 0.9 for i in range(9)})
        clock = iter((0, 0, soulseek.HEAR_SECS + 1))
        with mock.patch.object(soulseek.time, "monotonic", side_effect=lambda: next(clock)):
            soulseek.listen_kept(self.d)
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(len(soulseek.load_heard(self.d)), 3)

    def test_a_full_disk_stops_nothing(self):
        self.kept((LINK, "WHZLY - Crank That", r"x\Sammy - Crank That.flac"))
        self.sound[LINK] = 0.9
        with mock.patch.object(soulseek, "dump", side_effect=OSError("No space left")), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            soulseek.listen_kept(self.d)
        self.assertIn("No space left", said.getvalue())

    def test_once_a_sync_after_its_searches_and_never_for_a_search_now(self):
        """record() runs after every search, so it isn't where the kept ones are heard; soulseek.sh's last step is."""
        self.kept((LINK, "WHZLY - Crank That", r"x\Sammy - Crank That.flac"))
        with mock.patch.object(soulseek, "listen_kept") as one, contextlib.redirect_stdout(io.StringIO()):
            soulseek.record(self.d, self.d)
        one.assert_not_called()
        with open(os.path.join(os.path.dirname(os.path.abspath(soulseek.__file__)), "soulseek.sh")) as f:
            lines = [x for x in f.read().splitlines() if x.strip()]
        asks = [i for i, x in enumerate(lines) if 'soulseek.py" listen' in x]
        self.assertEqual(asks, [len(lines) - 2])
        self.assertTrue(lines[asks[0]].startswith('[ -z "$SLSK_ONLY" ] && '))
        self.assertEqual(lines[-1], "exit 0")


class Of(unittest.TestCase):
    """What's fetched, and that no copy stays."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    @mock.patch.object(streamheard, "ready", new=lambda: True)
    def test_without_the_sign_in_first_and_the_copy_is_gone_after(self):
        calls = []

        def fetch(d, sid, into, signed=True, secs=600):
            calls.append((sid, signed))
            self.assertLessEqual(secs, 120)
            self.assertFalse(into.startswith(self.d))  # (a run stopped midway leaves nothing in the app's folder)
            if not signed:
                return ""  # a private track
            p = os.path.join(into, "a.mp3")
            open(p, "w").close()
            return p
        with mock.patch.object(streamcues, "fetch", side_effect=fetch), \
                mock.patch.object(streamheard, "measure", return_value=0.5) as m:
            self.assertEqual(streamheard.of(self.d, LINK, "/x.flac"), 0.5)
        self.assertEqual(calls, [(LINK, False), (LINK, True)])
        self.assertFalse(os.path.exists(m.call_args[0][0]))
        self.assertEqual(os.listdir(self.d), [])

    @mock.patch.object(streamheard, "ready", new=lambda: True)
    def test_nothing_fetched_or_not_soundcloud_is_none(self):
        with mock.patch.object(streamcues, "fetch", return_value="") as f:
            self.assertIsNone(streamheard.of(self.d, LINK, "/x.flac"))
            self.assertIsNone(streamheard.of(self.d, SPOTIFY, "/x.flac"))
        self.assertEqual(f.call_count, 2)  # (both for the SoundCloud one)

    def test_nothing_is_fetched_when_it_couldnt_be_measured(self):
        with mock.patch.object(swap, "ffmpeg", return_value=""), mock.patch.object(streamcues, "fetch") as f:
            self.assertIsNone(streamheard.of(self.d, LINK, "/x.flac"))
        with mock.patch.object(swap, "ffmpeg", return_value="/ffmpeg"), mock.patch.object(swap, "PY", ""), \
                mock.patch("importlib.util.find_spec", return_value=None), mock.patch.object(streamcues, "fetch") as g:
            self.assertIsNone(streamheard.of(self.d, LINK, "/x.flac"))
        f.assert_not_called()
        g.assert_not_called()

    def test_the_link_and_the_sign_in_reach_yt_dlp_as_asked(self):
        seen = []

        def run(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(returncode=1, stdout="", stderr="")
        with mock.patch.object(streamcues, "_auth", return_value=["--sign-in"]), \
                mock.patch.object(streamcues.subprocess, "run", side_effect=run):
            streamcues.fetch(self.d, LINK, self.d, signed=False)
            streamcues.fetch(self.d, LINK, self.d)
            streamcues.fetch(self.d, "123", self.d)
        if seen:  # (no yt-dlp on this computer: nothing is run)
            self.assertNotIn("--sign-in", seen[0])
            self.assertIn("--sign-in", seen[1])
            self.assertIn(LINK, seen[0])
            self.assertFalse(any(LINK in x for x in seen[2]))


class Score(unittest.TestCase):
    """The measuring itself, on made-up sound (needs numpy)."""
    @classmethod
    def setUpClass(cls):
        try:
            import numpy as np
        except ImportError:
            raise unittest.SkipTest("numpy isn't here: the analyser's Python runs these")
        cls.np = np
        r = np.random.default_rng(1)
        smooth = lambda x: np.convolve(x, np.ones(4) / 4, "same")
        cls.song = smooth(r.normal(0, 3000, 90 * streamheard.RATE)).astype("float64")
        cls.other = smooth(r.normal(0, 3000, 95 * streamheard.RATE)).astype("float64")

    def score(self, upload, file):
        with mock.patch.object(swap, "pcm", side_effect=lambda p, tool, secs=0, rate=0: {"u": upload, "f": file}[p]):
            return streamheard.score("u", "f", tool="ffmpeg")

    def test_the_same_song(self):
        self.assertEqual(self.score(self.song, self.song), 1.0)

    def test_quieter_noisy_later_and_upside_down_is_still_it(self):
        np = self.np
        late = np.concatenate([np.zeros(7 * streamheard.RATE), -0.4 * self.song])
        late = late + np.random.default_rng(2).normal(0, 200, len(late))
        self.assertGreater(self.score(self.song, late), 0.9)

    def test_another_song(self):
        self.assertLess(self.score(self.song, self.other), streamheard.OTHER)

    def test_half_of_it_is_unclear(self):
        half = self.np.concatenate([self.song[:45 * streamheard.RATE], self.other[:45 * streamheard.RATE]])
        self.assertTrue(streamheard.OTHER < self.score(self.song, half) < 0.8)

    def notes(self, seed, speed=1.0, pitch=1.0, secs=90):
        """A made-up tune: four notes and a beat at a time, changing five times a second. speed: how fast it goes by,
        pitch: how high it is."""
        np, rate = self.np, streamheard.RATE
        r = np.random.default_rng(seed)
        t = np.arange(int(secs * rate / speed)) / rate
        i = np.minimum((t * speed * 5).astype(int), secs * 5 - 1)
        out = np.zeros(len(t))
        for _ in range(4):
            tune, loud = r.uniform(100, 2500, secs * 5) * pitch, r.uniform(0, 1, secs * 5)
            out += loud[i] * np.sin(2 * np.pi * np.cumsum(tune[i]) / rate)
        return out * 3000

    def test_the_same_song_a_little_faster_or_slower_is_still_it(self):
        song = self.notes(5)
        for speed in (0.96, 0.98, 0.995, 1.005, 1.02, 1.04):
            for pitch in (speed, 1.0):  # (a record sped up goes higher with it, a DJ's tempo change doesn't)
                with self.subTest(speed=speed, pitch=pitch):
                    self.assertGreater(self.score(song, self.notes(5, speed, pitch)), 0.6)

    def test_another_tune_isnt_it_at_any_speed(self):
        self.assertLess(self.score(self.notes(5), self.notes(6)), streamheard.OTHER)

    def test_a_silent_or_nearly_silent_file_cant_be_told(self):
        # (its two sides cancel each other out in one channel, or it's a broken copy: judge()'s to say)
        np = self.np
        self.assertIsNone(self.score(self.song, np.zeros(90 * streamheard.RATE)))
        self.assertIsNone(self.score(self.song, np.random.default_rng(3).normal(0, 4, 90 * streamheard.RATE)))

    def test_only_the_first_fifteen_minutes_are_compared(self):
        asked = []
        with mock.patch.object(swap, "pcm", side_effect=lambda p, tool, secs, rate: asked.append(secs) or self.song):
            streamheard.score("u", "f", tool="ffmpeg")
        self.assertEqual(asked, [900, 900])

    def test_silence_or_a_few_seconds_cant_be_told(self):
        self.assertIsNone(self.score(self.np.zeros(60 * streamheard.RATE), self.song))
        self.assertIsNone(self.score(self.song[:3 * streamheard.RATE], self.song))
        self.assertIsNone(self.score(self.song, self.song[:3 * streamheard.RATE]))


if __name__ == "__main__":
    unittest.main()
