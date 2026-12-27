"""Checks for The Crate's own analysis (beats.py, anlz.py, the grid parts of engine.py, tempo.py, rekordbox_usb.py).
Run with the private Python (it has numpy and pyrekordbox):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_beats

A made-up song (a kick each beat at 128 BPM, louder on each bar's first beat) stands in for music: nothing of yours
is read or written."""
import os, sqlite3, struct, tempfile, unittest, wave, zlib
from unittest import mock

import numpy as np

import anlz, beats, engine, rekordbox_usb, tempo

BPM, FIRST, SECS = 128.0, 0.25, 40


def song(path):
    """A WAV: a kick (a short 60 Hz thump) and a hat on every beat from FIRST, the bar's first beat twice as loud."""
    r = beats.RATE
    y = np.zeros(int(SECS * r), np.float32)
    t = np.arange(int(0.12 * r)) / r
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 30)
    hat = np.random.default_rng(1).standard_normal(int(0.02 * r)) * np.exp(-np.arange(int(0.02 * r)) / r * 200) * 0.2
    for i, at in enumerate(np.arange(FIRST, SECS - 0.2, 60 / BPM)):
        a = int(at * r)
        y[a:a + len(kick)] += kick * (1.0 if i % 4 == 0 else 0.5)
        y[a:a + len(hat)] += hat
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(r)
        w.writeframes((np.clip(y, -1, 1) * 32000).astype("<i2").tobytes())


class Analysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.wav = os.path.join(cls.tmp.name, "beat.wav")
        song(cls.wav)
        cls.g, cls.W = beats.analyse(cls.wav, 44100)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_tempo_and_first_beat(self):
        self.assertEqual(self.g["bpm"], BPM)
        first = beats.times(self.g)[0][0]  # (on the kick, within a few ms: LATE is set by rekordbox on real music)
        self.assertLess(abs(first - FIRST), 0.02)
        self.assertEqual(self.g["lead"], 0.0)
        self.assertEqual(self.g["samples"], SECS * 44100)

    def test_beat_times(self):
        t = beats.times({"bpm": 120.0, "first": 0.7, "bar": 1, "lead": 0.0, "secs": 3.0})
        self.assertAlmostEqual(t[0][0], 0.7 + beats.LATE - 0.5)
        self.assertEqual([n for _, n in t[:5]], [3, 4, 1, 2, 3])  # the bar starts on the 2nd beat after 0.7 s
        self.assertTrue(all(b - a > 0.499 for (a, _), (b, _) in zip(t, t[1:])))
        e = beats.times({"bpm": 120.0, "first": 0.7, "bar": 0, "lead": 0.048, "secs": 3.0}, "engine")
        self.assertAlmostEqual(e[0][0], 0.2 + beats.LATE + beats.ENGINE_MP3)

    def test_rekordbox_files(self):
        dat, ext = anlz.files(self.g, self.W, "/Contents/beat.wav", self.wav)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "ANLZ0000.DAT")
            for name, data in (("ANLZ0000.DAT", dat), ("ANLZ0000.EXT", ext)):
                with open(os.path.join(d, name), "wb") as f:
                    f.write(data)
            from pyrekordbox.anlz import AnlzFile
            a = AnlzFile.parse_file(p)
            self.assertEqual(str(a.get("path")), "/Contents/beat.wav")
            bpm = a.get("beat_grid")[1]
            self.assertTrue(np.allclose(bpm, BPM))
            AnlzFile.parse_file(os.path.join(d, "ANLZ0000.EXT"))
            self.assertEqual(tempo.grid(p), int(BPM * 100))
            # rekordbox's grid read back as The Crate keeps one: the same beats
            back = anlz.rekordbox_grid(p, self.g)
            self.assertEqual(back["bpm"], BPM)
            self.assertLess(abs(back["first"] - self.g["first"]) % (60 / BPM), 0.002)
            self.assertEqual(back["bar"], self.g["bar"])
            # moved to the song's place on a USB: only the place changes
            moved = rekordbox_usb.repath(dat, "/The Crate/beat.wav")
            self.assertEqual(moved[-200:], dat[-200:])

    def test_engine_rows(self):
        wave_ = anlz.engine_overview(self.W, self.g["samples"])
        self.assertEqual(len(wave_), 3099)
        cols = engine.analysed(self.g, "Am", wave_)
        rate, samples, key = struct.unpack(">dqi", zlib.decompress(cols["trackData"][4:])[:20])
        self.assertEqual((rate, samples), (44100.0, SECS * 44100))
        self.assertEqual(key, engine.KEYS["Am"])
        b = zlib.decompress(cols["beatData"][4:])
        self.assertEqual(struct.unpack(">ddB", b[:17]), (44100.0, SECS * 44100, 1))
        n = struct.unpack(">q", b[17:25])[0]
        self.assertEqual(n, 2)
        (s0, i0, u0, _), (s1, i1, u1, _) = [struct.unpack("<dqii", b[25 + 24 * k:49 + 24 * k]) for k in range(2)]
        self.assertEqual(i0, -4)
        self.assertEqual(u0, i1 + 4)
        self.assertAlmostEqual((s1 - s0) / (i1 - i0), 44100 * 60 / BPM, places=3)
        self.assertEqual(len(zlib.decompress(cols["quickCues"][4:])), 129)
        self.assertEqual(len(cols["loops"]), 192)


def pulses(bpm, secs=196, every=0.5, off=0.0):
    """Hits (beats.hits summed) as sharp as a song's, one each `every` beats: 0.5, as in dubstep, says little of the
    beat itself. off: a second, quieter pattern at another tempo beside it (a vocal, a build)."""
    e = np.random.default_rng(3).random(int(secs * beats.FPS)) * 0.2
    for b, step, loud in ((bpm, every, 1.0), *(((off, 1, 0.12),) if off else ())):
        for at in np.arange(0.37, secs - 1, 60 / b * step):
            e[int(round(at * beats.FPS))] += loud
    return e


class Tempo(unittest.TestCase):
    """The tempo found is where the hits line up over the whole song. The beat's own line alone can be weak and lean
    to a side: Pinky Up (147) was drawn at 146.84, its grid half a beat off at the end."""

    def test_eighths_beside_another_tempo(self):
        for bpm, off in ((147, 146.8), (130, 129.8), (126, 126.2), (150, 149.8), (125, 124.8)):
            self.assertEqual(beats.tempo(pulses(bpm, off=off)), bpm, (bpm, off))

    def test_a_half_stays_a_half(self):
        self.assertEqual(beats.tempo(pulses(97.5)), 97.5)
        self.assertEqual(beats.tempo(pulses(123.5, every=1)), 123.5)

    def test_a_song_between_two_tempos_stays_there(self):
        for bpm in (154.53, 144.12, 178.9, 95.69, 161.2):  # (slowed, or played by hand: never rounded to a whole one)
            self.assertAlmostEqual(beats.tempo(pulses(bpm, every=1)), bpm, delta=0.011)

    def test_one_close_to_a_whole_or_a_half_stays_there_too(self):
        """However close: 0.02 off is 58 ms at the end of six minutes. Also in a song with a lot between its hits."""
        for bpm in (123.52, 123.48, 140.02, 146.84, 146.87, 127.95):
            for floor in (0, 5):
                self.assertAlmostEqual(beats.tempo(pulses(bpm, secs=360, every=1) + floor), bpm, delta=0.0101, msg=(bpm, floor))

    def test_it_stays_under_180(self):
        """Counted in [90, 180): a tempo found a hair under 180 isn't rounded up out of it."""
        for bpm, want in ((90, 90), (180, 90), (90.01, 90.01), (89.99, 179.98), (179.99, 179.99), (179.5, 179.5)):
            got = beats.tempo(pulses(bpm, secs=360))
            self.assertTrue(90 <= got < 180, (bpm, got))
            self.assertAlmostEqual(got, want, delta=0.0101)

    def test_silence_and_a_few_seconds(self):
        for e in (np.zeros(2), np.zeros(5000), np.ones(5000), pulses(128, secs=3)):
            got = beats.tempo(e)
            self.assertTrue(90 <= got < 180, got)
            self.assertTrue(0 <= beats.first(e, got) < 60 / got)


class First(unittest.TestCase):
    """Between two beats as loud as on them (an off-beat bass): the beat is where the file starts, as an export does."""

    def at(self, bpm, start, off, secs=120):
        e, P = np.full(int(secs * beats.FPS), 0.1), 60 / bpm
        for t0, loud in ((start, 1.0), (start + P / 2, off)):
            for t in np.arange(t0 % P, secs - 1, P):
                e[int(round(t * beats.FPS))] += loud
        return beats.first(e, bpm), P

    def test_the_beat_the_file_starts_on(self):
        t0, P = self.at(147, -beats.LATE, 1.15)
        self.assertLess(abs((t0 + beats.LATE + P / 2) % P - P / 2), 0.006)

    def test_a_clearly_louder_beat_stays(self):
        t0, P = self.at(147, -beats.LATE, 1.6)
        self.assertGreater(abs((t0 + beats.LATE + P / 2) % P - P / 2), 0.19)

    def test_one_hit_a_beat_is_the_beat(self):
        """What lies between the hits is no second one, however loud it is beside them."""
        P = 0.5
        for start in (0.25 - beats.LATE, 0.25):
            e = np.ones(int(120 * beats.FPS))
            for t in np.arange(start, 119, P):
                e[int(round(t * beats.FPS))] += 0.3
            self.assertLess(abs(beats.first(e, 120) - start), 0.006, start)

    def test_a_file_that_starts_elsewhere_goes_by_the_loudest(self):
        t0, P = self.at(147, 0.1, 1.15)
        self.assertLess(abs(t0 - 0.1 - P / 2), 0.006)

    def test_two_all_but_even_go_by_the_older_reading(self):
        """146.9 with the beat loud in the first half and an off-beat bass to the end, a hair louder on the whole: the
        older reading (147) has the beat. Not with the bass clearly over it, nor where that reading is another tempo."""
        bpm, P = 146.9, 60 / 146.9
        for bass, older, on in ((1.05, 147, True), (1.2, 147, False), (1.05, 110.2, False)):
            e = np.full(int(120 * beats.FPS), 0.1)
            for t0, loud, end in ((0.1, 2.0, 60), (0.1 + P / 2, bass, 119)):
                for t in np.arange(t0, end, P):
                    e[int(round(t * beats.FPS))] += loud
            with mock.patch.object(beats, "leaning", return_value=older):
                self.assertLess(abs(beats.first(e, bpm) - (0.1 if on else 0.1 + P / 2)), 0.01, (bass, older))


class Rules(unittest.TestCase):
    def test_check_tempo(self):
        self.assertFalse(tempo.check({"bpm_from": "grid", "bpm": 128.0, "own_bpm": 128.0}))
        self.assertTrue(tempo.check({"bpm_from": "grid", "bpm": 128.0, "own_bpm": 64.0}))
        self.assertTrue(tempo.check({"bpm_from": "grid", "bpm": 128.0, "own_bpm": 128.0, "bpm3": 170.0}))
        self.assertFalse(tempo.check({"bpm_from": "rekordbox", "bpm": 128.0, "own_bpm": 64.0}))

    def test_octave_by_genre_and_tap(self):
        g = {"bpm": 172.0}
        self.assertEqual(tempo.octave({"genres": ["Hip Hop"], "own_grid": g}, {}), (0.5, "genre"))
        self.assertEqual(tempo.octave({"genres": ["Drum & Bass"], "own_grid": {"bpm": 87.0}}, {}), (2, "genre"))
        self.assertEqual(tempo.octave({"genres": ["Drum & Bass"], "own_grid": g}, {}), (1, ""))
        self.assertEqual(tempo.octave({"genres": ["House"], "own_grid": g}, {}), (1, ""))
        self.assertEqual(tempo.octave({"key": "k", "genres": ["Hip Hop"], "own_grid": g}, {"k": 1}), (1, "you"))
        # the genre settled the octave: a second count at half is no reason to check, one off by a third is
        song = {"bpm_from": "grid", "bpm": 86.0, "own_bpm": 172.0, "octave": "genre"}
        self.assertFalse(tempo.check(song))
        self.assertTrue(tempo.check({**song, "own_bpm": 120.0}))
        self.assertFalse(tempo.check({**song, "own_bpm": 120.0, "octave": "you"}))
        with tempfile.TemporaryDirectory() as d:
            tempo.tap(d, "k", 2)
            self.assertEqual(tempo.taps(d), {"k": 2})
            tempo.tap(d, "k", None)
            self.assertEqual(tempo.taps(d), {})

    def test_fold_keeps_the_bars(self):
        g = {"bpm": 140.0, "first": 0.1, "bar": 3, "lead": 0.0, "secs": 30.0}
        one = lambda grid: [round(t, 3) for t, n in beats.times(grid) if n == 1]
        half, double = tempo.fold(g, 0.5), tempo.fold(g, 2)
        self.assertEqual((half["bpm"], double["bpm"]), (70.0, 280.0))
        self.assertTrue(set(one(half)) <= set(one(g)))  # every bar of the slow count starts on one of the fast's
        self.assertLessEqual(abs(len(one(half)) - len(one(g)) / 2), 1)  # (every other one)
        self.assertTrue(set(one(g)) <= {round(t, 3) for t in one(double)})  # a fast bar starts on each slow one
        self.assertIs(tempo.fold(g, 1), g)

    def test_grid_swapped_into_our_file(self):
        g = {"bpm": 87.0, "first": 0.2, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}
        dat, _ = anlz.files(g, np.zeros((3000, 5), np.float32), "/Contents/a.wav")
        g2 = tempo.fold(g, 2)
        moved = rekordbox_usb.regrid(dat, g2)
        with tempfile.TemporaryDirectory() as d:
            mine, usb = os.path.join(d, "mine.DAT"), os.path.join(d, "usb")
            os.makedirs(usb + "/P")
            with open(mine, "wb") as f:
                f.write(dat)
            with open(usb + "/P/ANLZ0000.DAT", "wb") as f:
                f.write(rekordbox_usb.repath(dat, "/x/a.wav"))
            self.assertTrue(rekordbox_usb.ours(usb, "/P/ANLZ0000.DAT", mine, "/x/a.wav"))
            self.assertFalse(rekordbox_usb.ours(usb, "/P/ANLZ0000.DAT", mine, "/x/a.wav", g2))  # (so it's filled)
            with open(usb + "/P/ANLZ0000.DAT", "wb") as f:
                f.write(rekordbox_usb.regrid(rekordbox_usb.repath(dat, "/x/a.wav"), g2))
            # (a grid The Crate has no note of writing is left alone: rekordbox may have moved it on the USB)
            self.assertFalse(rekordbox_usb.ours(usb, "/P/ANLZ0000.DAT", mine, "/x/a.wav"))
            made = set()
            rekordbox_usb.analysis(usb, mine, "/x/a.wav", g2, "/P/ANLZ0000.DAT", made)
            self.assertTrue(rekordbox_usb.ours(usb, "/P/ANLZ0000.DAT", mine, "/x/a.wav", made=made))
            self.assertTrue(rekordbox_usb.ours(usb, "/P/ANLZ0000.DAT", mine, "/x/a.wav", g2, made))
            self.assertEqual(tempo.grid(usb + "/P/ANLZ0000.DAT"), 17400)
        self.assertEqual(len(moved) - len(dat), 8 * (len(beats.times(g2)) - len(beats.times(g))))

    def test_crate_only_where_nothing_else(self):
        with tempfile.NamedTemporaryFile(suffix=".DAT") as f:
            songs = [{"rel": "a.wav", "grid_anlz": f.name, "own_grid": {"bpm": 140.0}, "musical_key": "Dm"},
                     {"rel": "b.wav", "grid_anlz": f.name, "own_grid": {"bpm": 140.0}}]
            known = {"b.wav": {**rekordbox_usb.BLANK, "anlz": "/elsewhere/ANLZ0000.DAT", "bpm": 13900}}
            k = rekordbox_usb.crate({"songs": songs}, known)
            self.assertEqual((k["a.wav"]["anlz"], k["a.wav"]["bpm"], k["a.wav"]["key"]), (f.name, 14000, "Dm"))
            self.assertTrue(k["a.wav"]["ours"])
            self.assertEqual(k["b.wav"]["anlz"], "/elsewhere/ANLZ0000.DAT")  # rekordbox's own stays

    def test_engine_tells_ours_from_a_decks(self):
        with tempfile.TemporaryDirectory() as d:
            usb, backups = os.path.join(d, "usb"), os.path.join(d, "app", "dj-backups")
            os.makedirs(os.path.join(usb, "Engine Library", "Database2")), os.makedirs(backups)
            con = sqlite3.connect(engine.db_path(usb))
            con.executescript("CREATE TABLE Track (id INTEGER PRIMARY KEY, path TEXT, bpmAnalyzed REAL, isAnalyzed INT);"
                              "CREATE TABLE PerformanceData (trackId INT, beatData BLOB);"
                              "INSERT INTO Track VALUES (1, '../The Crate/a.wav', 128, 1), (2, '../The Crate/b.wav', 140, 1);"
                              "INSERT INTO PerformanceData VALUES (1, x'01'), (2, x'02');")
            con.commit(), con.close()
            engine.remember(backups, {engine.print_of(b"\x01")})
            self.assertEqual(engine.theirs(usb, backups), {"../The Crate/b.wav": 140})


class LeadTest(unittest.TestCase):
    def test_info_in_the_tags_is_not_the_encoders_tag(self):
        import tempfile
        text = b"TXXX" + (40).to_bytes(4, "big") + b"\0\0" + b"\0Booking Info: someone@example.com".ljust(40, b" ")
        tag = b"ID3\x04\0\0" + bytes([0, 0, 0, len(text)]) + text
        frame = b"\xff\xfb\x90\x64" + bytes(32) + b"Xing" + bytes(116) + b"LAME3.100" + bytes(300)
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            f.write(tag + frame)
        try:
            self.assertEqual(beats.lead(f.name), 0.048)
        finally:
            os.unlink(f.name)

    def test_a_cover_over_a_megabyte_doesnt_hide_the_encoders_tag(self):
        import tempfile
        n = (3 << 20) + 77
        size = bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127])
        for enc, want in ((b"LAME3.100", 0.048), (b"Lavc62.11", 0.022), (bytes(9), 0.0)):
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
                f.write(b"ID3\x04\0\0" + size + b"\xff\xfb" * (n // 2) + bytes(n % 2)
                        + b"\xff\xfb\x90\x64" + bytes(32) + b"Xing" + bytes(116) + enc + bytes(300))
            try:
                self.assertEqual(beats.lead(f.name), want)
            finally:
                os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
