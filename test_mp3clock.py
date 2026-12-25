"""Checks for MP3 cues in Engine DJ: each file's start measured against rekordbox's (mp3clock.py) and the cue sync's
shift by it (cues.CLOCK). The measuring checks need the private Python (numpy) and ffmpeg:

    REKORDBOX_DB=/nonexistent ~/.local/share/crate-dj/python/bin/python3 -m unittest test_mp3clock

Made-up songs and libraries in a temp folder stand in: nothing of yours is read or written."""
import json, os, struct, subprocess, tempfile, unittest

os.environ.setdefault("REKORDBOX_DB", "/nonexistent/master.db")
import cues, mp3clock

try:
    import numpy as np
except ImportError:
    np = None


def ext_file(path, heights):
    """A rekordbox .EXT analysis holding only a PWV3 waveform (heights 0-31, 150 a second)."""
    body = bytes(int(h) & 31 for h in heights)
    sec = b"PWV3" + struct.pack(">II", 24, 24 + len(body)) + struct.pack(">I", 1) + struct.pack(">I", len(body)) \
        + bytes(4) + body
    with open(path, "wb") as f:
        f.write(b"PMAI" + struct.pack(">II", 28, 28 + len(sec)) + bytes(16) + sec)


@unittest.skipIf(np is None or not mp3clock.ffmpeg(), "needs numpy and ffmpeg")
class Measure(unittest.TestCase):
    """A made-up MP3 and a waveform drawn d samples later, as rekordbox would: measure() finds d exactly."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.mp3 = os.path.join(cls.tmp.name, "a.mp3")
        rng = np.random.default_rng(7)
        rate, n = 44100, 44100 * 20
        env = np.repeat(rng.uniform(0.05, 0.9, n // 2205 + 1), 2205)[:n]  # a loudness that steps every 50 ms
        wav = os.path.join(cls.tmp.name, "a.f32")
        (rng.uniform(-1, 1, n) * env).astype(np.float32).tofile(wav)
        ff = mp3clock.ffmpeg()
        subprocess.run([ff, "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", wav,
                        "-c:a", "libmp3lame", "-b:a", "320k", cls.mp3], check=True)
        p = subprocess.run([ff, "-v", "error", "-i", cls.mp3, "-f", "f32le", "-ac", "1", "-"], capture_output=True)
        cls.a = np.abs(np.frombuffer(p.stdout, np.float32).astype(np.float64))
        cls.head = mp3clock.header(cls.mp3)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def drawn(self, d):
        """rekordbox's waveform of the file if its time were Engine's + d samples."""
        w, out = 44100 / 150, []
        for i in range(int(19.5 * 150)):
            s = int(round(i * w)) - d
            seg = self.a[max(s, 0):max(s + int(round(w)), 0)]
            out.append(np.sqrt((seg ** 2).mean()) if len(seg) else 0.0)
        out = np.array(out)
        return np.round(out / out.max() * 31)

    def test_header_reads_ffmpegs_trim(self):
        self.assertEqual(self.head["rate"], 44100)
        self.assertEqual(self.head["spf"], 1152)
        self.assertGreaterEqual(self.head["trim"], 529)  # (Lavc/LAME tag: ffmpeg cuts the encoder's delay)

    def test_each_start_a_decoder_can_have_is_found_to_the_sample(self):
        for d in mp3clock.starts(self.head)[:6]:
            ext = os.path.join(self.tmp.name, f"{d}.EXT")
            ext_file(ext, self.drawn(d))
            got, res, r = mp3clock.measure(self.mp3, ext, self.head)
            self.assertEqual(got, d)
            self.assertLessEqual(abs(res), mp3clock.TOL)
            self.assertGreater(r, mp3clock.MIN_R)


    def test_an_analysis_of_another_copy_is_named(self):
        self.assertGreater(self.head["frames"], 0)
        ext = os.path.join(self.tmp.name, "long.EXT")
        ext_file(ext, np.concatenate([self.drawn(0)] * 3))  # (rekordbox's waveform: 54 s, the file: 20 s)
        with self.assertRaises(ValueError) as e:
            mp3clock.measure(self.mp3, ext, self.head)
        self.assertIn("analyse it again in rekordbox", str(e.exception))
        self.assertIn("0:58 long; this file is 0:20", str(e.exception))


class Clocks(unittest.TestCase):
    """mp3-clock.json: measured once per file and analysis; what can't be measured is said, never guessed."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.src = os.path.join(self.dir, "lib")
        os.makedirs(self.src)
        for n in ("a.mp3", "b.mp3", "c.m4a"):
            with open(os.path.join(self.src, n), "wb") as f:
                f.write(b"x" * 10)
        self.ext = os.path.join(self.dir, "ANLZ0000.EXT")
        open(self.ext, "wb").close()
        self.old = mp3clock.measure, mp3clock.header
        mp3clock.header = lambda path: {"rate": 44100, "spf": 1152, "trim": 1105}
        self.calls = []

    def tearDown(self):
        mp3clock.measure, mp3clock.header = self.old
        self.tmp.cleanup()

    def fake(self, d=1105, res=3, r=0.9, again=None):
        def measure(path, ext, head=None, at=0):
            self.calls.append(os.path.basename(path) + (f"@{at}" if at else ""))
            if at and isinstance(again, dict):
                return again.get(at, 9000 + at), res, r  # (each stretch its own reading)
            return (again if at and again is not None else d), res, r
        mp3clock.measure = measure

    def lame(self):
        mp3clock.header = lambda path: {"rate": 44100, "spf": 1152, "trim": 1105, "enc": "LAME", "frames": 0}

    def test_a_start_the_header_says_is_taken(self):
        self.lame()
        self.fake(d=1105 + 1152)  # (LAME: its delay and its tag frame)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)
        self.assertEqual(self.calls, ["a.mp3"])
        self.assertEqual(mp3clock.load(self.dir)["a.mp3"]["hdr"], 1)

    def test_another_start_is_taken_only_when_a_second_stretch_agrees(self):
        self.lame()
        self.fake(d=1105)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertAlmostEqual(got["a.mp3"], 1105 / 44100)
        self.assertEqual(self.calls, ["a.mp3", f"a.mp3@{mp3clock.AGAIN}"])
        self.assertEqual(mp3clock.load(self.dir)["a.mp3"]["two"], 1)
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(len(self.calls), 2)  # (kept)

    def test_a_start_kept_from_before_is_checked_against_the_header_once(self):
        self.fake(d=1105)
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext, "b.mp3": self.ext})
        data = mp3clock.load(self.dir)
        for e in data.values():
            e.pop("hdr", None), e.pop("v", None)
        data["b.mp3"].update(d=0, off=0.0)  # (kept before the check: not what the header says)
        mp3clock.save(self.dir, data)
        self.calls.clear()
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext, "b.mp3": self.ext})
        self.assertEqual(self.calls, ["b.mp3"])  # (only the one the header disputes)
        self.assertAlmostEqual(got["b.mp3"], 1105 / 44100)  # (measured again: the start the header says)
        self.assertEqual(mp3clock.load(self.dir)["a.mp3"]["hdr"], 1)
        self.calls.clear()
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext, "b.mp3": self.ext})
        self.assertEqual(self.calls, [])

    def test_a_song_not_measurable_the_old_way_is_measured_again_once(self):
        self.fake(res=60)
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        data = mp3clock.load(self.dir)
        data["a.mp3"].pop("v")
        mp3clock.save(self.dir, data)
        self.fake()
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertIn("a.mp3", got)
        self.fake(res=60)
        os.utime(self.ext, (3, 3))
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        n = len(self.calls)
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(len(self.calls), n)  # (once)

    def test_measured_once_then_kept(self):
        self.fake()
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertAlmostEqual(got["a.mp3"], 1105 / 44100)
        self.assertEqual(why, {})
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(self.calls, ["a.mp3"])  # (not again: same file, same analysis)
        os.utime(self.ext, (1, 1))
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(self.calls, ["a.mp3", "a.mp3"])  # rekordbox analysed it again: measured again

    def test_a_poor_match_keeps_its_reason_and_takes_the_header_start(self):
        mp3clock.header = lambda path: {"rate": 44100, "spf": 1152, "trim": 0, "enc": "", "frames": 0}  # (untagged)
        self.fake(res=60)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual((got, why), ({"a.mp3": 0.0}, {}))
        self.assertIn("couldn't be matched exactly", mp3clock.load(self.dir)["a.mp3"]["was"])

    def test_a_song_that_cant_be_matched_takes_the_start_its_header_says(self):
        self.lame()  # (Frostbite: analysed in rekordbox, a match of 0.71, a LAME header)
        self.fake(d=0, res=-575, r=0.71)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(why, {})
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)
        kept = mp3clock.load(self.dir)["a.mp3"]
        self.assertEqual((kept["said"], kept["d"]), (1, 2257))
        self.assertIn("couldn't be matched", kept["was"])
        self.calls.clear()
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual((self.calls, why), ([], {}))  # (kept, not measured or checked again)
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)

    def test_a_disputed_start_is_taken_only_when_two_readings_agree(self):
        self.lame()  # (header says 2257; the first reading says 1105)
        self.fake(d=1105, again={mp3clock.AGAIN: 3000, 2 * mp3clock.AGAIN: 2257})
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(why, {})
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)  # (the third stretch and the header agree)
        self.fake(d=1105, again={mp3clock.AGAIN: 3000, 2 * mp3clock.AGAIN: 1105})
        os.utime(self.ext, (4, 4))
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertAlmostEqual(got["a.mp3"], 1105 / 44100)  # (two stretches agree)

    def test_a_disputed_header_with_no_confirmation_waits_for_match_them_which_settles_it(self):
        self.lame()
        self.fake(d=1105, again={})  # (every stretch says something else)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual((got, why["a.mp3"]), ({}, mp3clock.DISPUTED))  # (no header start taken)
        self.assertFalse(mp3clock.in_rekordbox(why["a.mp3"]))
        self.calls.clear()
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual((self.calls, why["a.mp3"]), ([], mp3clock.DISPUTED))  # (kept until Match them)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext}, more=True)
        self.assertEqual(len(self.calls), 1 + len(mp3clock.STRETCHES + mp3clock.MORE))
        self.assertEqual(why, {})  # (still none agree: the start its header says, synced like any other)
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)
        kept = mp3clock.load(self.dir)["a.mp3"]
        self.assertEqual((kept["said"], kept["was"]), (1, mp3clock.SETTLED))
        self.fake(d=1105, again={mp3clock.MORE[1]: 1105})
        os.utime(self.ext, (5, 5))
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext}, more=True)
        self.assertAlmostEqual(got["a.mp3"], 1105 / 44100)  # (a further stretch agreed)

    def test_an_untagged_song_that_cant_be_matched_starts_at_0(self):
        mp3clock.header = lambda path: {"rate": 44100, "spf": 1152, "trim": 0, "enc": "", "frames": 0}  # (untagged)
        self.fake(d=500, res=-575, r=0.71)  # (no LAME/Lavf tag: it starts at 0, right on 79 of 79 measured)
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual((got, why), ({"a.mp3": 0.0}, {}))

    def test_a_song_with_no_mp3_sound_stays_apart(self):
        mp3clock.header = lambda path: None
        self.fake()
        mp3clock.measure = lambda *a, **k: (_ for _ in ()).throw(ValueError("no MP3 sound found in the file"))
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(got, {})
        self.assertFalse(mp3clock.in_rekordbox(why["a.mp3"]))

    def test_only_rekordbox_fixable_reasons_need_rekordbox(self):
        self.assertTrue(mp3clock.in_rekordbox(mp3clock.NOT_YET))
        self.assertTrue(mp3clock.in_rekordbox(mp3clock.MISSING))
        self.assertTrue(mp3clock.in_rekordbox(mp3clock.STALE.format("3:00", "3:10")))
        for w in ("its start couldn't be matched exactly with rekordbox's", "no MP3 sound found in the file", None):
            self.assertFalse(mp3clock.in_rekordbox(w))

    def test_m4a_and_unanalysed_songs_are_named(self):
        self.fake()
        got, why = mp3clock.clocks(self.dir, self.src, {"b.mp3": "", "c.m4a": self.ext})
        self.assertIn("isn't checked yet", why["c.m4a"])
        mp3clock.header = lambda path: None  # (no MP3 sound in it)
        os.utime(os.path.join(self.src, "b.mp3"), (8, 8))
        with open(os.path.join(self.src, "b.mp3"), "ab") as f:
            f.write(b"z")
        got, why = mp3clock.clocks(self.dir, self.src, {"b.mp3": ""})
        self.assertEqual(got, {})
        self.assertIn("not analysed", why["b.mp3"])
        self.assertEqual(self.calls, [])

    def test_a_song_rekordbox_hasnt_analysed_syncs_by_its_header_until_it_has(self):
        self.lame()
        self.fake()
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": ""})
        self.assertAlmostEqual(got["a.mp3"], 2257 / 44100)
        self.assertEqual((why, self.calls), ({}, []))
        self.assertEqual(mp3clock.load(self.dir)["a.mp3"]["was"], mp3clock.NOT_YET)
        self.fake(d=2257)  # rekordbox analysed it since: measured
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("said", mp3clock.load(self.dir)["a.mp3"])

    def test_missing_ffmpeg_keeps_nothing(self):
        def measure(path, ext, head=None, at=0):
            raise mp3clock.Missing("ffmpeg isn't on this Mac")
        mp3clock.measure = measure
        self.assertEqual(mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext}), ({}, {}))
        self.assertEqual(mp3clock.load(self.dir), {})  # measured once ffmpeg is here
        self.fake()
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertIn("a.mp3", got)

    def test_a_kept_start_survives_tag_edits_slow_runs_and_an_unread_library(self):
        self.fake()
        a = os.path.join(self.src, "a.mp3")
        mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        with open(a, "wb") as f:  # (a tag put in front: the sound itself is the same)
            f.write(b"ID3\x04\x00\x00\x00\x00\x00\x05" + b"TTTTT" + b"x" * 10)
        os.utime(a, (5, 5))
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertIn("a.mp3", got)
        self.assertEqual(self.calls, ["a.mp3"])  # not measured again
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": ""})  # (rekordbox's library not read this run)
        self.assertIn("a.mp3", got)
        os.utime(self.ext, (7, 7))  # analysed again, but no time left this run: the kept start still counts
        got, _ = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext}, budget=-1)
        self.assertIn("a.mp3", got)
        def slow(path, ext, head=None, at=0):
            raise subprocess.TimeoutExpired("ffmpeg", 120)
        mp3clock.measure = slow
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext})
        self.assertIn("a.mp3", got)
        self.assertEqual(why, {})
        self.assertNotIn("why", mp3clock.load(self.dir)["a.mp3"])  # (a slow run is never kept as a reason)
        with open(a, "wb") as f:  # other sound: the kept start no longer counts
            f.write(b"y" * 10)
        os.utime(a, (9, 9))
        got, why = mp3clock.clocks(self.dir, self.src, {"a.mp3": ""})
        self.assertEqual(mp3clock.load(self.dir)["a.mp3"]["was"], mp3clock.NOT_YET)  # (its header's, till measured)

    def test_over_budget_waits_for_the_next_run(self):
        self.fake()
        self.assertEqual(mp3clock.clocks(self.dir, self.src, {"a.mp3": self.ext}, budget=-1), ({}, {}))
        self.assertEqual(self.calls, [])


class Shift(unittest.TestCase):
    """cues.py: an MP3's cues sit on rekordbox's clock in Engine too, by its measured start."""
    def setUp(self):
        cues.CLOCK.clear()
        cues.WHY.clear()

    def tearDown(self):
        cues.CLOCK.clear()
        cues.WHY.clear()

    def test_engine_position_round_trips_to_the_ms(self):
        for rate in (44100, 48000):
            for off in (0.0, 92 / rate, 1105 / rate, 2257 / rate):
                for ms in (0, 1, 26, 999, 12345, 61234, 359999):
                    if ms / 1000 < off:
                        continue
                    self.assertEqual(cues.eng_ms(cues.eng_pos(ms, rate, off), rate, off), ms)

    def test_engine_blobs_carry_the_shift(self):
        rel, rate, off = "a.mp3", 44100, 2257 / 44100
        cues.CLOCK[rel] = off
        want = {"hot:A": {"ms": 51, "name": "In", "color": "#28e214"},
                "hot:C": {"ms": 30051, "name": "Drop", "color": "#e62828"},
                "mem:15000": {"ms": 15000, "end": 17000, "name": "Loop", "color": "#e62828"}}
        qc, lp, full = cues.engine_apply(None, None, rate, want, off)
        self.assertEqual(full, [])
        pads, _ = cues.quick_parse(qc)
        self.assertAlmostEqual(pads[2][1], (30.051 - off) * rate, places=3)  # Engine's own time: earlier by off
        got = cues.engine_cues(qc, lp, rate, rel)
        self.assertEqual({k: v["ms"] for k, v in got.items()}, {"hot:A": 51, "hot:C": 30051, "mem:15000": 15000})
        self.assertEqual(got["mem:15000"]["end"], 17000)

    def test_before_engines_start(self):
        rel = "a.mp3"
        cues.CLOCK[rel] = 0.0512
        self.assertEqual(cues.project("engine", "hot:A", {"ms": 10, "name": ""}, rel)["ms"], 51)  # nearest it has
        self.assertIsNone(cues.project("engine", "mem:10", {"ms": 10, "end": 4000, "name": ""}, rel))
        self.assertEqual(cues.project("engine", "hot:A", {"ms": 900, "name": ""}, rel)["ms"], 900)
        self.assertEqual(cues.project("usbdb", "hot:A", {"ms": 10, "name": ""}, rel)["ms"], 10)  # rekordbox: as is

    def test_only_unmeasured_songs_stay_apart(self):
        cues.CLOCK["a.mp3"] = 0.025
        self.assertFalse(cues.apart("a.mp3"))
        self.assertTrue(cues.apart("b.mp3"))
        self.assertTrue(cues.apart("c.m4a"))
        self.assertFalse(cues.apart("d.aiff"))
        self.assertIsNone(cues.project("engine", "hot:A", {"ms": 5000, "name": ""}, "b.mp3"))

    def test_smart_cues_go_on_the_measured_clock(self):
        cues.CLOCK["a.mp3"] = 0.025
        self.assertEqual(cues.smart_clock("engine", "a.mp3", 0.05)(10.0), 10000)
        self.assertEqual(cues.smart_back("engine", "a.mp3", 0.05)(10000), 10.0)
        self.assertEqual(cues.smart_clock("engine", "a.mp3", 0.05)(0.0), 25)  # never before Engine's 0


try:
    import test_smartcues
except ImportError:
    test_smartcues = None


@unittest.skipIf(test_smartcues is None, "needs the private Python")
class Join(unittest.TestCase):
    """An MP3 first kept in step with Engine: your cues there are kept, rekordbox's win a pad both have."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for n in ("a.mp3", "b.mp3"):
            open(os.path.join(self.src, n), "wb").close()
        self.old = cues.gather, cues.apply, cues.smart_find
        cues.apply = test_smartcues.fake_apply
        cues.smart_find = lambda dir, src, rels, places, budget, data=None, **k: data
        cues.CLOCK.clear()
        cues.WHY.clear()

    def tearDown(self):
        cues.gather, cues.apply, cues.smart_find = self.old
        cues.CLOCK.clear()
        cues.WHY.clear()
        self.tmp.cleanup()

    def run_sync(self, places):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart="off", keep=True,
                         is_open=lambda: False)

    def test_first_run_with_engine(self):
        Fake = test_smartcues.Fake
        A = {"ms": 1000, "name": "Mine", "color": "#28e214"}
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": A}, "b.mp3": {"hot:A": A}})
        self.run_sync([mac])
        eng = Fake("engine@X", "engine", {"a.mp3": {"hot:A": {**A, "ms": 1010}, "hot:B": {**A, "ms": 5000}}})
        eng.mp3 = {"b.mp3": {}}  # (b: its start couldn't be measured)
        cues.CLOCK["a.mp3"] = 0.05
        cues.WHY["b.mp3"] = "its start couldn't be matched exactly with rekordbox's"
        out = self.run_sync([mac, eng])
        self.assertEqual(eng.cues("a.mp3")["hot:A"]["ms"], 1000)  # rekordbox's cue wins the pad both had
        self.assertEqual(mac.cues("a.mp3")["hot:B"]["ms"], 5000)  # the one only on Engine comes in, never lost
        hist = json.dumps(cues.load(os.path.join(self.dir, "cues-history.json"), []))
        self.assertIn("1010", hist)  # the Engine value it replaced is kept for Undo
        self.assertTrue(any(u.startswith("b: its cues stay off Engine DJ") for u in out["unmapped"]))
        self.assertFalse(any(u.startswith("a:") for u in out["unmapped"]))
        self.assertFalse(any("MP3/M4A" in u for u in out["unmapped"]))


if __name__ == "__main__":
    unittest.main()
