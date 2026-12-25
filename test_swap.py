"""A song's file swapped for a good copy (swap.py, dj.better, the health check): on scratch folders only; the real
music folder, USB, Trash and rekordbox are never touched. Run in the analyser's Python (numpy, for lining up)."""
import json, os, random, shutil, struct, tempfile, unittest, wave
from unittest import mock

import cueedit, dj, friend, gridedit, health, soulseek, swap


def setUpModule():  # no song is fetched to be listened to in here (test_streamheard.py)
    p = mock.patch.object(soulseek.streamheard, "of", return_value=None)
    p.start()
    unittest.addModuleCleanup(p.stop)


def noise(path, secs=8, lead=0.0, seed=1):
    """A WAV of noise (the same noise for the same seed), with lead seconds of silence in front."""
    r = random.Random(seed)
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b"\0\0" * int(22050 * lead) +
                      b"".join(struct.pack("<h", r.randint(-12000, 12000)) for _ in range(22050 * secs)))


def beats(path, intro=45, music=60, lead=0.0, seed=3, dither=1):
    """A WAV whose first intro seconds are a kick every half second only (fading in over its first two seconds, as
    an intro does), then music seconds of sound found nowhere else; lead seconds of silence in front. dither: a
    whisper of noise of its own, as two encodings of one master differ."""
    import numpy as np
    rate = 22050
    t = np.arange(int(rate * 0.1)) / rate
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 30) * 12000
    x = np.zeros(int(rate * (intro + music)))
    for n in range(int(intro / 0.5)):
        at = int(n * 0.5 * rate)
        x[at:at + len(kick)] += kick * min(1.0, 0.2 + 0.4 * n * 0.5)
    x[int(intro * rate):] = np.random.RandomState(seed).uniform(-9000, 9000, int(music * rate))
    x += np.random.RandomState(100 + dither).uniform(-30, 30, len(x))
    x = np.concatenate([np.zeros(int(rate * lead)), x])
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.clip(x, -32000, 32000).astype("<i2").tobytes())


def wav24(path, secs=2, bits=3, rate=44100):
    """A lossless WAV of quiet noise, bits*8 bits deep."""
    r = random.Random(7)
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(bits), w.setframerate(rate)
        w.writeframes(b"".join(r.randint(0, 40).to_bytes(bits, "little") for _ in range(rate * secs)))


def read(path):
    with open(path) as f:
        return f.read()


class Swap(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.dir, self.src = os.path.join(self.t, "app"), os.path.join(self.t, "music")
        os.makedirs(self.dir), os.makedirs(self.src)
        self.old, self.new = os.path.join(self.src, "A - Song.wav"), os.path.join(self.src, "A - Song (1).wav")
        noise(self.old), noise(self.new)
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"A - Song.wav": {"truth": {"hot:A": {"ms": 1000, "name": "Drop"},
                                                              "hot:B": {"ms": 9000}}}}}, f)
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"A - Song.wav": {"grid": {"bpm": 120.0, "first": 0.5, "bar": 0, "lead": 0.0,
                                                 "from": "rekordbox"}}}, f)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_the_two_copies_are_lined_up_by_their_sound(self):
        if not swap.ffmpeg():
            self.skipTest("no ffmpeg on this Mac")
        late = os.path.join(self.src, "late.wav")
        noise(late, lead=0.05)
        self.assertAlmostEqual(swap.offset(self.old, late), 0.05, delta=0.0005)
        self.assertAlmostEqual(swap.offset(self.old, self.new), 0.0, delta=0.0005)
        other = os.path.join(self.src, "other.wav")
        noise(other, seed=2)
        self.assertIsNone(swap.offset(self.old, other))  # another recording: never lined up by chance

    def test_cues_and_grid_move_with_a_copy_that_starts_later(self):
        said = swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: 0.05)
        self.assertIn("moved +50 ms", said)
        self.assertEqual(swap.rows(self.dir)[0][:3], ["A - Song.wav", "A - Song (1).wav", "50.0"])
        edit = cueedit.pending(self.dir)["A - Song (1).wav"]
        self.assertEqual(edit["cues"]["hot:A"], {"ms": 1050, "name": "Drop"})
        self.assertEqual(edit["cues"]["hot:B"]["ms"], 9050)
        g = gridedit.load(self.dir)["A - Song (1).wav"]
        self.assertAlmostEqual(g["bpm"], 120.0)
        was = swap.grid_of(self.dir, "A - Song.wav")[1]  # (rekordbox's clock: the decks' beat lag included)
        self.assertAlmostEqual(g["ms"] % 500, (was + 50) % 500, delta=0.5)  # the beat lines 50 ms later

    def test_a_copy_that_starts_together_keeps_the_grid_its_rows_have(self):
        said = swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: 0.0)
        self.assertIn("kept", said)
        self.assertNotIn("A - Song (1).wav", gridedit.load(self.dir))  # the deck rows' own grid follows the file
        self.assertEqual(cueedit.pending(self.dir)["A - Song (1).wav"]["cues"]["hot:A"]["ms"], 1000)

    def test_a_beat_only_intro_is_lined_up_by_the_music_not_a_beat_off(self):
        a, b = os.path.join(self.t, "intro.wav"), os.path.join(self.t, "intro late.wav")
        beats(a), beats(b, lead=1.7, dither=2)
        self.assertAlmostEqual(swap.offset(a, b), 1.7, delta=0.001)

    def test_a_loop_that_cannot_tell_one_beat_from_the_next_is_not_lined_up(self):
        a, b = os.path.join(self.t, "loop.wav"), os.path.join(self.t, "loop late.wav")
        beats(a, intro=60, music=0), beats(b, intro=60, music=0, lead=1.7, dither=2)
        self.assertIsNone(swap.offset(a, b))

    def test_his_own_grid_moves_to_the_new_file(self):
        gridedit.put(self.dir, "A - Song.wav", 121.0, 300.0, was=(120.0, 500.0))
        swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: -0.02)
        self.assertIn("A - Song.wav", gridedit.load(self.dir))  # (kept until the swap is done: a retry finds it)
        swap.done(self.dir, self.src, self.old, self.new)
        edits = gridedit.load(self.dir)
        self.assertNotIn("A - Song.wav", edits)
        self.assertAlmostEqual(edits["A - Song (1).wav"]["ms"] % (60000 / 121), 280.0 % (60000 / 121), delta=0.5)

    def test_copies_that_cannot_be_lined_up_wait_for_his_word_then_keep_cues_where_they_were(self):
        for _ in range(2):  # (asked once: a run tried again doesn't ask anew)
            with self.assertRaises(swap.Unsure):
                swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: None)
        self.assertEqual(swap.rows(self.dir), [])
        self.assertNotIn("A - Song (1).wav", cueedit.pending(self.dir))
        self.assertEqual(swap.asks(self.dir)["A - Song.wav"]["new"], "A - Song (1).wav")
        self.assertTrue(swap.allow(self.dir, "A - Song.wav"))
        said = swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: None)
        self.assertIn("use it anyway", said)
        self.assertEqual(swap.rows(self.dir)[0][2], "")
        self.assertEqual(cueedit.pending(self.dir)["A - Song (1).wav"]["cues"]["hot:A"]["ms"], 1000)
        swap.done(self.dir, self.src, self.old, self.new)
        self.assertEqual(swap.asks(self.dir), {})

    def test_with_nothing_timed_to_move_an_unsure_swap_goes_ahead(self):
        os.remove(os.path.join(self.dir, "cues-state.json")), os.remove(os.path.join(self.dir, "dj-tempo.json"))
        swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: None)
        self.assertEqual(swap.rows(self.dir)[0][:2], ["A - Song.wav", "A - Song (1).wav"])
        self.assertEqual(swap.asks(self.dir), {})

    def test_every_record_follows_the_swap_once_the_old_file_is_gone(self):
        swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: 0.0)
        self.assertNotIn("A - Song (1).wav", dj.follow(self.dir, self.src))  # (old still there: not yet)
        os.remove(self.old)
        self.assertEqual(dj.follow(self.dir, self.src).get("A - Song (1).wav"), "A - Song.wav")
        swap.replace(self.dir, self.src, self.old, self.new, measure=lambda a, b: 0.0)
        self.assertEqual(len(swap.rows(self.dir)), 1)  # noted once


class Damaged(unittest.TestCase):
    """A song that doesn't play through: the health check asks Soulseek for a good copy, dj.better swaps it in."""

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.dir, self.src = os.path.join(self.t, "app"), os.path.join(self.t, "music")
        os.makedirs(self.dir), os.makedirs(self.src)
        self.bad = os.path.join(self.src, "A - Song.mp3")
        with open(self.bad, "wb") as f:
            f.write(b"\xff\xfb" + os.urandom(1500))
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/song\tA - Song\t{self.bad}\n")
        self.trashed = []
        for p in (mock.patch.object(soulseek, "trash", self.trash),
                  mock.patch.object(health, "MASTER", os.path.join(self.t, "no-master.db"))):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def trash(self, d, path, why=""):
        to = os.path.join(self.t, "Trash", os.path.basename(path))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(path, to)
        self.trashed.append(path)
        return to

    def test_the_health_check_asks_for_a_good_copy_once(self):
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}):
            out = health.run(self.dir, self.src, os.path.join(self.t, "Volumes"), rb_open=False, workers=2,
                             master_db=os.path.join(self.t, "no-master.db"))
            health.run(self.dir, self.src, os.path.join(self.t, "Volumes"), rb_open=False, workers=2,
                       master_db=os.path.join(self.t, "no-master.db"))
        self.assertEqual(out["items"][0]["fix"], "fixable")
        self.assertIn("good copy", out["items"][0]["what"])
        rows = friend.wanted(self.dir)
        self.assertEqual(rows, [["A - Song", "better:A - Song.mp3", swap.DAMAGED, "201", "", "", "A - Song.mp3", ""]])
        self.assertEqual(soulseek.to_get(self.dir)[-1][:2], ("better:A - Song.mp3", "A - Song"))
        self.assertTrue(os.path.exists(self.bad))  # kept to play until the good one is in
        self.assertEqual(self.trashed, [])

    def test_a_look_only_run_asks_for_nothing(self):
        out = health.run(self.dir, self.src, os.path.join(self.t, "Volumes"), rb_open=False, read_only=True,
                         workers=2, master_db=os.path.join(self.t, "no-master.db"))
        self.assertEqual(out["items"][0]["fix"], "yours")
        self.assertEqual(friend.wanted(self.dir), [])

    def check(self, **kw):
        return health.run(self.dir, self.src, os.path.join(self.t, "Volumes"), rb_open=False, workers=2,
                          master_db=os.path.join(self.t, "no-master.db"), **kw)

    def test_his_own_file_is_asked_about_never_queued_by_itself(self):
        """Bought, placed by hand or edited (here: picked up from Downloads): one tap, "Get a good copy"."""
        os.remove(os.path.join(self.dir, "soulseek.tsv"))
        with open(os.path.join(self.dir, "free.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/song\tA - Song\t{self.bad}\n")
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}):
            out = self.check()
            self.assertEqual((out["items"][0]["fix"], out["items"][0]["file"]), ("ask", "A - Song.mp3"))
            self.assertIn("Get a good copy?", out["items"][0]["do"])
            self.assertEqual(friend.wanted(self.dir), [])
            import app  # (his tap on the page)
            health.write(os.path.join(self.dir, "health.json"), out)
            with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.src), \
                    mock.patch.object(app, "soulseek_ready", lambda: True), \
                    mock.patch.object(app, "search_again", lambda new=True: None):
                self.assertIsNone(app.dj_post("/api/dj/health-get", {"file": "A - Song.mp3"}))
        self.assertEqual(friend.wanted(self.dir)[0][2:4], [swap.DAMAGED, "201"])
        self.assertEqual(json.load(open(os.path.join(self.dir, "health.json")))["items"][0]["fix"], "fixable")
        self.assertTrue(os.path.exists(self.bad))

    def test_a_file_the_crate_fetched_itself_is_still_replaced_by_itself(self):
        """The sync's originals are noted in fetched.tsv by name (an AIFF made from one keeps its name)."""
        os.remove(os.path.join(self.dir, "soulseek.tsv"))
        with open(os.path.join(self.dir, "fetched.tsv"), "w") as f:
            f.write("a - song\n")
        with open(os.path.join(self.dir, ".listing"), "w") as f:
            f.write(json.dumps({"webpage_url": "https://soundcloud.com/a/song", "title": "Song", "uploader": "A"}) + "\n")
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}):
            out = self.check()
        self.assertEqual(out["items"][0]["fix"], "fixable")
        self.assertEqual(friend.wanted(self.dir)[0][3], "201")

    def test_no_copy_is_looked_for_by_the_damaged_files_own_length(self):
        """A cut-off file's length is wrong: with no SoundCloud or Spotify length, nothing is guessed."""
        with mock.patch.object(soulseek, "lengths", lambda d: {}):
            out = self.check()
        self.assertEqual(out["items"][0]["fix"], "yours")
        self.assertIn("won't guess", out["items"][0]["what"])
        self.assertEqual(friend.wanted(self.dir), [])
        self.assertFalse(health.want_good(self.dir, self.src, self.bad))

    def test_a_got_spotify_or_apple_song_keeps_its_own_length(self):
        """Off the to-get list once got: Spotify's length from the songs it read, an Apple Music one as once seen."""
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:
            f.write(f"https://open.spotify.com/track/abc\tA - Song\t{self.bad}\n")
        with open(os.path.join(self.dir, ".spotify-cache.json"), "w") as f:
            json.dump({"abc": {"artist": "A", "title": "Song", "secs": 201}}, f)
        out = self.check()
        self.assertEqual(out["items"][0]["fix"], "fixable")
        self.assertEqual(friend.wanted(self.dir)[0][3], "201")
        apple = "https://music.apple.com/us/song/x/1"
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            f.write(f"B - Tune\t{apple}\t\t187\tB\tTune\n")
        self.assertEqual(soulseek.lengths(self.dir)[apple], 187.0)
        os.remove(os.path.join(self.dir, "to-buy.tsv"))  # (got: off the list)
        self.assertEqual(soulseek.lengths(self.dir)[apple], 187.0)

    def test_a_look_only_run_says_a_good_copy_is_coming_when_the_length_is_known(self):
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}):
            out = self.check(read_only=True)
        self.assertNotIn("won't guess", out["items"][0]["what"])
        self.assertIn("good copy", out["items"][0]["what"])
        self.assertEqual(friend.wanted(self.dir), [])

    def test_his_taps_come_first_on_the_card(self):
        """The page shows the first 8: a "Get a good copy" is never below them."""
        os.remove(os.path.join(self.dir, "soulseek.tsv"))
        with open(os.path.join(self.dir, "free.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/song\tA - Song\t{self.bad}\n")
        for n in range(9):
            with open(os.path.join(self.src, f"0{n} - Other.mp3"), "wb") as f:
                f.write(b"\xff\xfb" + os.urandom(1500))
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}):
            out = self.check()
        self.assertEqual((out["items"][0]["fix"], out["items"][0].get("file")), ("ask", "A - Song.mp3"))

    def test_running_out_of_time_is_not_damage(self):
        with mock.patch.object(soulseek, "lengths", lambda d: {"https://soundcloud.com/a/song": 201.0}), \
                mock.patch.object(health, "decode", lambda p, tool=None: "took over 15 minutes to play through"):
            out = self.check()
        self.assertEqual(out["items"][0]["fix"], "yours")
        self.assertIn("couldn't be played through this time", out["items"][0]["what"])
        self.assertEqual(friend.wanted(self.dir), [])
        self.assertEqual(json.load(open(os.path.join(self.dir, "health-cache.json"))) if os.path.exists(
            os.path.join(self.dir, "health-cache.json")) else {}, {})  # (looked at again next run)

    def test_a_copy_that_came_in_slowly_is_kept_waiting_not_thrown_back(self):
        new = self.arrive()
        with mock.patch.object(health, "decode", lambda p: "took over 2 minutes to open"):
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [])
        self.assertEqual(len(friend.wanted(self.dir)), 1)
        self.assertTrue(os.path.exists(new) and os.path.exists(self.bad))

    def test_a_lower_quality_copy_never_replaces_the_song(self):
        """A 24-bit WAV that doesn't play through is never swapped for a 16-bit (or a lossy) copy."""
        os.remove(self.bad)
        self.bad = os.path.join(self.src, "A - Song.wav")
        wav24(self.bad)
        friend.save_wanted(self.dir, [["A - Song", "better:A - Song.wav", swap.DAMAGED, "2", "", "", "A - Song.wav", ""]])
        new = os.path.join(self.src, "A - Song (1).wav")
        wav24(new, bits=2)
        with open(os.path.join(self.dir, "soulseek.tsv"), "a") as f:
            f.write(f"better:A - Song.wav\tA - Song\t{new}\n")
        with mock.patch.object(health, "decode", lambda p: ""):
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [new])  # (thrown back: to the Trash, another looked for)
        self.assertTrue(os.path.exists(self.bad))
        self.assertEqual(swap.rows(self.dir), [])
        self.assertEqual(len(friend.wanted(self.dir)), 1)
        self.assertIn("lower quality", read(os.path.join(self.dir, "dj.log")))

    def test_quality_is_compared_as_the_decks_hear_it(self):
        hi, lo = os.path.join(self.t, "hi.wav"), os.path.join(self.t, "lo.wav")
        wav24(hi), wav24(lo, bits=2)
        aac = os.path.join(self.t, "lo.m4a")
        import subprocess
        subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "128000", hi, aac], check=True)
        self.assertIn("16-bit", swap.worse(lo, hi))
        self.assertEqual(swap.worse(hi, lo), "")  # (better is fine)
        self.assertEqual(swap.worse(aac, hi), "lossy, for a lossless file")
        self.assertEqual(swap.worse(hi, os.path.join(self.t, "gone.mp3")), "")  # (unreadable: no bar)

    def arrive(self, good=True):
        friend.save_wanted(self.dir, [["A - Song", "better:A - Song.mp3", swap.DAMAGED, "8", "", "", "A - Song.mp3", ""]])
        new = os.path.join(self.src, "A - Song (1).wav")
        if good:
            noise(new)
        else:
            with open(new, "wb") as f:
                f.write(b"RIFF" + os.urandom(3000))
        with open(os.path.join(self.dir, "soulseek.tsv"), "a") as f:
            f.write(f"better:A - Song.mp3\tA - Song\t{new}\n")
        return new

    def test_the_good_copy_takes_its_place_cues_kept_old_one_to_the_trash_and_off_the_usb(self):
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"A - Song.mp3": {"truth": {"hot:A": {"ms": 1000}}}}}, f)
        new = self.arrive()
        with mock.patch.object(swap, "offset", lambda a, b, tool=None, drift=0.0: 0.0):
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [self.bad])
        self.assertEqual(friend.wanted(self.dir), [])
        self.assertIn(self.bad, read(os.path.join(self.dir, soulseek.USB_THROWN)))
        self.assertEqual(swap.rows(self.dir)[0][:2], ["A - Song.mp3", "A - Song (1).wav"])
        self.assertIn("hot:A", cueedit.pending(self.dir)["A - Song (1).wav"]["cues"])
        self.assertEqual(dj.follow(self.dir, self.src).get("A - Song (1).wav"), "A - Song.mp3")
        self.assertTrue(os.path.exists(new))

    def test_a_copy_that_cannot_be_lined_up_waits_and_his_file_stays_until_he_says_use_it(self):
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"A - Song.mp3": {"truth": {"hot:A": {"ms": 1000}}}}}, f)
        new = self.arrive()
        with mock.patch.object(swap, "offset", lambda a, b, tool=None, drift=0.0: None):
            dj.better(self.dir, self.src)
            self.assertEqual(self.trashed, [])
            self.assertTrue(os.path.exists(self.bad))
            self.assertEqual(len(friend.wanted(self.dir)), 1)  # (still waiting, so it isn't looked for again)
            self.assertEqual(swap.rows(self.dir), [])
            self.assertIn("A - Song.mp3", swap.asks(self.dir))
            swap.allow(self.dir, "A - Song.mp3")
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [self.bad])
        self.assertEqual(cueedit.pending(self.dir)["A - Song (1).wav"]["cues"]["hot:A"]["ms"], 1000)
        self.assertEqual(swap.asks(self.dir), {})
        self.assertTrue(os.path.exists(new))

    def test_a_copy_waiting_for_his_word_is_no_song_of_its_own_and_is_not_played_again(self):
        """Until "Use it anyway": not in the library, not on the USB, not converted (so the ask still names it), and
        not decoded or lined up again each run."""
        import removed, usb_tidy
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"A - Song.mp3": {"truth": {"hot:A": {"ms": 1000}}}}}, f)
        new = self.arrive()
        with open(os.path.join(self.dir, "safety-ok.tsv"), "w") as f:
            f.write("A - Song.mp3\t1\nA - Song (1).wav\t1\n")
        with mock.patch.object(swap, "offset", lambda a, b, tool=None, drift=0.0: None):
            dj.better(self.dir, self.src)
        self.assertEqual(dj.tracks(self.dir, self.src), ["A - Song.mp3"])
        self.assertEqual(usb_tidy.checked(self.dir, self.src), ["A - Song.mp3"])  # (what aiff.py and mp3.py convert)
        self.assertEqual(removed.filter_list(self.dir, ["./A - Song.mp3\n", "./A - Song (1).wav\n"], self.src),
                         ["./A - Song.mp3\n"])
        with mock.patch.object(health, "decode", lambda p, tool=None: self.fail("played again")), \
                mock.patch.object(swap, "offset", lambda a, b, tool=None, drift=0.0: self.fail("lined up again")):
            dj.better(self.dir, self.src)
        self.assertEqual(len(friend.wanted(self.dir)), 1)
        swap.allow(self.dir, "A - Song.mp3")
        self.assertEqual(dj.tracks(self.dir, self.src), ["A - Song.mp3", "A - Song (1).wav"])
        with mock.patch.object(swap, "offset", lambda a, b, tool=None, drift=0.0: None):
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [self.bad])
        self.assertEqual(dj.follow(self.dir, self.src).get("A - Song (1).wav"), "A - Song.mp3")
        self.assertTrue(os.path.exists(new))

    def test_records_never_move_onto_a_copy_while_the_old_song_is_still_here(self):
        """The Trash said no to X.mp3 (the swap isn't done), and the good FLAC became an AIFF meanwhile."""
        with open(os.path.join(self.dir, "dj-analysis.json"), "w") as f:
            json.dump({"A - Song.mp3": {"bpm": 124}}, f)
        with open(os.path.join(self.dir, swap.REPLACED), "w") as f:
            f.write("A - Song.mp3\tA - Song.flac\t0\t1\n")
        noise(os.path.join(self.src, "A - Song.aiff"))
        with open(os.path.join(self.dir, "dj-converted.tsv"), "w") as f:
            f.write("A - Song.flac\tA - Song.aiff\n")
        self.assertNotEqual(dj.follow(self.dir, self.src).get("A - Song.aiff"), "A - Song.mp3")
        self.assertIn("A - Song.mp3", json.load(open(os.path.join(self.dir, "dj-analysis.json"))))

    def test_a_good_flac_that_becomes_an_aiff_takes_every_record_from_the_mp3(self):
        """mp3 (damaged) -> the good FLAC (dj.better) -> its AIFF (dj.convert, before any deck run saw the FLAC)."""
        for name, data in (("dj-analysis.json", {"A - Song.mp3": {"bpm": 124}}),
                           ("dj-tempo.json", {"A - Song.mp3": {"grid": {"bpm": 124.0, "first": 0.2, "bar": 0,
                                                                        "lead": 0.0, "from": "rekordbox"}}}),
                           ("dj-written.json", {"rekordbox": {"A - Song.mp3": "House"}}),
                           ("cues-state.json", {"tracks": {"A - Song.mp3": {"truth": {"hot:A": {"ms": 1000}}}}})):
            with open(os.path.join(self.dir, name), "w") as f:
                json.dump(data, f)
        friend.save_wanted(self.dir, [["A - Song", "better:A - Song.mp3", swap.DAMAGED, "8", "", "", "A - Song.mp3", ""]])
        flac = os.path.join(self.src, "A - Song.flac")
        noise(flac)
        with open(os.path.join(self.dir, "soulseek.tsv"), "a") as f:
            f.write(f"better:A - Song.mp3\tA - Song\t{flac}\n")
        with mock.patch.object(swap, "offset", lambda a, b, drift=0.0: 0.05), mock.patch.object(health, "decode", lambda p: ""):
            dj.better(self.dir, self.src)
        self.assertIn("A - Song.flac", cueedit.pending(self.dir))
        aiff = os.path.join(self.src, "A - Song.aiff")  # (what aiff.py does: the FLAC to the Trash, noted)
        shutil.move(flac, aiff)
        with open(os.path.join(self.dir, "dj-converted.tsv"), "a") as f:
            f.write("A - Song.flac\tA - Song.aiff\n")
        was = dj.follow(self.dir, self.src)
        self.assertEqual(was.get("A - Song.aiff"), "A - Song.mp3")  # (the decks' rows of the MP3 follow)
        load = lambda n: json.load(open(os.path.join(self.dir, n)))
        self.assertIn("A - Song.aiff", load("dj-analysis.json"))
        self.assertIn("A - Song.aiff", load("dj-tempo.json"))
        self.assertEqual(load("dj-written.json")["rekordbox"], {"A - Song.aiff": "House"})
        shift = float(swap.rows(self.dir)[0][2])  # (the MP3's own start trim taken off the 50 ms)
        self.assertEqual(cueedit.pending(self.dir)["A - Song.aiff"]["cues"]["hot:A"]["ms"], round(1000 + shift))
        self.assertNotIn("A - Song.flac", cueedit.pending(self.dir))
        self.assertIn("A - Song.aiff", gridedit.load(self.dir))

    def test_his_grid_survives_a_swap_tried_again_after_the_trash_said_no(self):
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:  # (the analysed grid: never over his)
            json.dump({"A - Song.mp3": {"grid": {"bpm": 124.0, "first": 0.2, "bar": 0, "lead": 0.0, "from": "x"}}}, f)
        gridedit.put(self.dir, "A - Song.mp3", 125.0, 300.0)
        new = self.arrive()
        tries = []
        with mock.patch.object(swap, "offset", lambda a, b, drift=0.0: 0.05), mock.patch.object(health, "decode", lambda p: ""), \
                mock.patch.object(soulseek, "trash", lambda d, path, why="": (tries.append(path), None)[1]
                                  if len(tries) < 1 else self.trash(d, path, why)):
            dj.better(self.dir, self.src)
            self.assertEqual(len(friend.wanted(self.dir)), 1)  # (the Trash said no: tried again)
            self.assertIn("A - Song.mp3", gridedit.load(self.dir))  # (his grid kept until the swap is done)
            dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [self.bad])
        e = gridedit.load(self.dir)
        shift = float(swap.rows(self.dir)[0][2])
        self.assertEqual(e["A - Song (1).wav"]["bpm"], 125.0)
        self.assertAlmostEqual(e["A - Song (1).wav"]["ms"], 300.0 + shift, places=1)
        self.assertNotIn("A - Song.mp3", e)  # (done: the old file's edit goes)

    def test_a_copy_that_does_not_play_through_either_is_thrown_back_and_looked_for_again(self):
        new = self.arrive(good=False)
        dj.better(self.dir, self.src)
        self.assertEqual(self.trashed, [new])
        self.assertTrue(os.path.exists(self.bad))
        self.assertEqual(len(friend.wanted(self.dir)), 1)
        self.assertNotIn("better:A - Song.mp3", {g[0] for g in soulseek.load_got(self.dir)})
        self.assertIn("better:A - Song.mp3", read(os.path.join(self.dir, soulseek.WRONG)))
        self.assertEqual(swap.rows(self.dir), [])


class Original(unittest.TestCase):
    """The artist's own file arrives where a Soulseek copy is (soulseek.prepare): it replaces the copy only when it
    plays through itself."""

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.dir, self.src = os.path.join(self.t, "app"), os.path.join(self.t, "music")
        os.makedirs(self.dir), os.makedirs(self.src)
        self.copy, self.orig = os.path.join(self.src, "A - Song (slsk).wav"), os.path.join(self.src, "A - Song.wav")
        noise(self.copy), noise(self.orig)
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/song\tA - Song\t{self.copy}\n")
        self.trashed = []
        p = mock.patch.object(soulseek, "trash", self.trash)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def trash(self, d, path, why=""):
        to = os.path.join(self.t, "Trash", os.path.basename(path))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(path, to)
        self.trashed.append(path)
        return to

    def prepare(self, bad=()):
        with mock.patch.object(health, "decode", lambda p, tool=None: "error at 1:02" if p in bad else ""), \
                mock.patch.object(swap, "offset", lambda a, b, drift=0.0: 0.0):
            soulseek.prepare(self.dir, self.src)

    def test_a_good_original_replaces_the_soulseek_copy(self):
        self.prepare()
        self.assertEqual(self.trashed, [self.copy])
        self.assertEqual(swap.rows(self.dir)[0][:2], ["A - Song (slsk).wav", "A - Song.wav"])

    def test_a_damaged_original_never_replaces_a_good_copy(self):
        self.prepare(bad=(self.orig,))
        self.assertEqual(self.trashed, [self.orig])  # (one song, the file that plays: as the health check does)
        self.assertTrue(os.path.exists(self.copy))
        self.assertEqual(swap.rows(self.dir), [])
        self.assertEqual([g[2] for g in soulseek.load_got(self.dir)], [self.copy])

    def test_an_original_waiting_for_his_word_is_not_played_or_lined_up_again(self):
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"A - Song (slsk).wav": {"truth": {"hot:A": {"ms": 1000}}}}}, f)
        with mock.patch.object(health, "decode", lambda p, tool=None: ""), \
                mock.patch.object(swap, "offset", lambda a, b, drift=0.0: None):
            soulseek.prepare(self.dir, self.src)
        self.assertEqual(self.trashed, [])
        self.assertIn("A - Song.wav", swap.pending(self.dir))
        with mock.patch.object(health, "decode", lambda p, tool=None: self.fail("played again")), \
                mock.patch.object(swap, "offset", lambda a, b, drift=0.0: self.fail("lined up again")):
            soulseek.prepare(self.dir, self.src)
        self.assertEqual([g[2] for g in soulseek.load_got(self.dir)], [self.copy])

    def test_when_neither_plays_both_stay_and_the_original_is_not_played_again_until_it_changes(self):
        self.prepare(bad=(self.orig, self.copy))
        self.assertEqual(self.trashed, [])
        self.assertEqual(swap.rows(self.dir), [])
        with mock.patch.object(health, "decode", lambda p, tool=None: self.fail("played again")):
            soulseek.prepare(self.dir, self.src)
        self.assertTrue(os.path.exists(self.copy) and os.path.exists(self.orig))


if __name__ == "__main__":
    unittest.main()
