"""The beat grid editor (gridedit.py, the Cue Editor's GRID): a grid you set is kept, undone and reset; it goes into
rekordbox's analysis files, the USB's rekordbox library, Engine DJ's beatData and Serato's BeatGrid tag exactly, and
reads back the same from each; a grid moved in one of them later is the newest edit and goes everywhere. Only
scratch copies: never rekordbox on this Mac, never a real USB. Run with:

    REKORDBOX_DB=/nonexistent ~/.local/share/crate-dj/python/bin/python3 -m unittest test_gridedit"""
import json, os, shutil, sqlite3, struct, tempfile, time, unittest, wave, zlib
from unittest import mock

os.environ["REKORDBOX_DB"] = "/nonexistent/master.db"  # (never rekordbox's own library)

import numpy as np

import anlz, beats, engine, gridedit, place, rekordbox_usb, serato, tempo

G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}


def ms_of(g):  # a crate grid's downbeat on rekordbox's clock
    return (g["first"] + beats.LATE + g.get("lead", 0)) * 1000


def wav(path, secs=2.0, rate=44100):
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.zeros(int(secs * rate) * 2, np.int16).tobytes())


class Edits(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_put_undo_reset(self):
        self.assertFalse(gridedit.can_undo(self.d, "a.wav"))
        gridedit.put(self.d, "a.wav", 128, 512.5, was=(127.5, 100))
        e = gridedit.load(self.d)["a.wav"]
        self.assertEqual((e["bpm"], e["ms"], e["base"]), (128.0, 512.5, [127.5, 100.0]))
        self.assertTrue(gridedit.can_undo(self.d, "a.wav"))  # (back to the analysed grid)
        gridedit.put(self.d, "a.wav", 128, 513.5)
        gridedit.put(self.d, "a.wav", 128, 513.5)  # the same again: no new step
        self.assertEqual(gridedit.undo(self.d, "a.wav")["ms"], 512.5)
        self.assertEqual(gridedit.undo(self.d, "a.wav")["bpm"], 127.5)
        self.assertIsNone(gridedit.undo(self.d, "a.wav"))
        gridedit.put(self.d, "a.wav", 130, 40)
        self.assertEqual((gridedit.reset(self.d, "a.wav")["bpm"]), 127.5)  # Reset: the grid it came with
        self.assertEqual(gridedit.undo(self.d, "a.wav")["bpm"], 130.0)  # and Undo takes the Reset back
        self.assertIsNone(gridedit.reset(self.d, "b.wav"))
        with self.assertRaises(ValueError):
            gridedit.put(self.d, "a.wav", 900, 0)

    def test_reset_of_a_grid_tapped_in_lets_it_go(self):
        gridedit.put(self.d, "a.wav", 128, 40)  # (the song had no grid)
        self.assertEqual(gridedit.reset(self.d, "a.wav"), {})
        self.assertNotIn("a.wav", gridedit.load(self.d))

    def test_a_bar_apart_is_the_same_grid(self):
        bar = 240000 / 128
        self.assertEqual(gridedit.norm(128, 500 + 3 * bar), (128.0, 500.0))
        self.assertEqual(gridedit.norm(128, 500 - bar), (128.0, 500.0))
        self.assertTrue(gridedit.same((128, 1.0), (128, bar - 0.5)))  # (1.5 ms apart, across the bar line)
        self.assertFalse(gridedit.same((128, 500), (128, 503)))
        self.assertFalse(gridedit.same((128, 500), (128.02, 500)))

    def test_page_round_trip(self):
        for shift in (0.0, 0.048):
            for bpm, ms in ((128, 500.0), (174, 3.0), (87.5, 1999.0), (140, 0.0)):
                p = gridedit.page({"bpm": bpm, "ms": ms}, shift)
                self.assertTrue(0 <= p["t0"] < 60 / bpm and 1 <= p["b0"] <= 4, p)
                back = gridedit.norm(*gridedit.from_page(p["bpm"], p["t0"], p["b0"], shift))
                self.assertTrue(gridedit.same(back, (bpm, ms)), (back, bpm, ms, shift))
                self.assertLess(abs((back[1] - ms + 1) % (240000 / bpm) - 1), 0.11)

    def test_crate_grid_for_tempo_and_engine(self):
        g = gridedit.crate({"bpm": 124.0, "ms": 250.0}, {"lead": 0.026, "secs": 300}, eng=0.0371)
        self.assertAlmostEqual(beats.times(g, "rekordbox")[0][0], 0.25, places=6)
        self.assertEqual(beats.times(g, "rekordbox")[0][1], 1)
        self.assertEqual((g["from"], g["eng"], g["secs"]), ("you", 0.0371, 300))
        # an edit just after 0 with Engine's clock later: its beats still start at or after 0
        g = gridedit.crate({"bpm": 124.0, "ms": 5.0}, {"lead": 0.026, "secs": 10}, eng=0.05)
        t = beats.times(g, "engine")
        self.assertGreaterEqual(t[0][0], 0)
        self.assertEqual([k for _, k in t[:5]], [2, 3, 4, 1, 2])


class Rekordbox(unittest.TestCase):
    def test_analysis_files_round_trip(self):
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.wav")
        self.assertTrue(gridedit.same(gridedit.pqtz_of(dat), (120.0, ms_of(G))))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "ANLZ0000.DAT")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(p[:-3] + part, "wb") as f:
                    f.write(data)
            secs = gridedit._secs(p)
            self.assertGreater(secs, 19)
            e = {"bpm": 121.37, "ms": 437.0}
            done = gridedit.regrid_files(p, gridedit.rb_grid(e, {}, secs))
            self.assertIn("ANLZ0000.DAT", [os.path.basename(f) for f in done])
            for part in ("DAT", "EXT"):
                with open(p[:-3] + part, "rb") as f:
                    data = f.read()
                if part == "EXT" and not rekordbox_usb.part(data, b"PQTZ"):
                    continue  # (The Crate's own .EXT has no grid; rekordbox's has PQT2, taken out)
                got = gridedit.pqtz_of(data)  # (rekordbox keeps each beat in whole ms)
                self.assertEqual(got[0], 121.37)
                self.assertLess(abs(got[1] - 437.0), 0.5)
                self.assertEqual(rekordbox_usb.part(data, b"PQT2"), b"")  # (one grid there: yours)
                self.assertEqual(int.from_bytes(data[8:12], "big"), len(data))
                beats_ = struct.unpack(">I", rekordbox_usb.part(data, b"PQTZ")[20:24])[0]
                self.assertGreaterEqual(beats_ * 60 / 121.37, secs - 1.5)  # (to the song's end)
            self.assertEqual(os.listdir(d).count("ANLZ0000.DAT.grid"), 0)


class Engine(unittest.TestCase):
    def test_blob_round_trip(self):
        for g, rate in ((G, 44100), (dict(G, bpm=174.0, first=0.003), 48000), (dict(G, bpm=87.33, first=1.2), 44100)):
            blob = engine.pack(engine.beat_blob(g, rate, 20 * rate)[0])
            bpm, t = engine.beat_read(blob)
            self.assertAlmostEqual(bpm, g["bpm"], places=6)
            self.assertTrue(gridedit.same(gridedit.norm(bpm, t * 1000), gridedit.norm(g["bpm"], ms_of(g))))
        self.assertIsNone(engine.beat_read(b"\0\0\0\0junk"))

    def test_the_decks_bar_1_is_rekordboxs(self):
        """A song starting partway through a bar: its bar 1 on the deck is the first full bar, as in rekordbox."""
        for first, bar in ((0.1, 0), (0.1, 1), (0.1, 2), (0.1, 3)):  # (the first beat's place in its bar)
            g = dict(G, bpm=120.0, first=first, bar=bar, lead=0.0)
            raw = engine.beat_blob(g, 44100, 20 * 44100)[0]
            at, n, count, _ = struct.unpack("<dqii", raw[25:49])
            end, last = struct.unpack("<dq", raw[49:65])
            zero = at / 44100 + 4 * 0.5  # (beat 0: bar 1 on the deck)
            down = [t for t, k in beats.times(g, "engine") if k == 1][0]
            self.assertEqual((n, count), (-4, last + 4))
            self.assertAlmostEqual(zero, down, places=6)
            self.assertLessEqual(at, 0.1 * 44100)  # (the grid still starts before the song's first beat)
            self.assertAlmostEqual((end - at) / 44100, (last + 4) * 0.5, places=6)

    def test_a_first_beat_a_hair_before_the_mp3s_start_in_engine(self):
        """rekordbox's 1.1 is 50 ms into it, on Engine's clock just before 0: still the deck's bar 1, not the next."""
        g = dict(G, bpm=120.0, first=-0.028, bar=0, lead=0.048, eng=0.0512)
        self.assertEqual((beats.times(g)[0][1], beats.times(g, "engine")[0][1]), (1, 2))
        at = struct.unpack("<dq", engine.beat_blob(g, 44100, 20 * 44100)[0][25:41])
        zero = at[0] / 44100 + 4 * 0.5
        self.assertEqual(at[1], -4)
        self.assertAlmostEqual(zero, beats.one(g) - 0.0512, places=6)
        self.assertLess(zero, 0)


class Serato(unittest.TestCase):
    def test_tag_round_trip_in_the_spare_room(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.wav")
            wav(p)
            self.assertIsNone(serato.grid(p))
            serato.set_grid(p, 128.0, 0.25)
            bpm, pos = serato.grid(p)
            self.assertAlmostEqual(bpm, 128.0, places=4)
            self.assertAlmostEqual(pos, 0.25, places=6)
            size = os.path.getsize(p)
            serato.set_grid(p, 127.95, 0.2513, same_size=True)
            self.assertEqual(os.path.getsize(p), size)
            bpm, pos = serato.grid(p)
            self.assertAlmostEqual(bpm, 127.95, places=4)
            self.assertAlmostEqual(pos, 0.2513, places=6)


def engine_db(usb, rows):
    """A scratch Engine library: rows of (id, path, beatData)."""
    d = os.path.join(usb, "Engine Library", "Database2")
    os.makedirs(d)
    con = sqlite3.connect(os.path.join(d, "m.db"))
    con.executescript("CREATE TABLE Track (id INTEGER PRIMARY KEY, path TEXT, lastEditTime INT, bpm INT, "
                      "bpmAnalyzed REAL); CREATE TABLE PerformanceData (trackId INT, beatData BLOB);")
    for i, path, blob in rows:
        con.execute("INSERT INTO Track VALUES (?, ?, 0, 120, 120.0)", (i, path))
        con.execute("INSERT INTO PerformanceData VALUES (?, ?)", (i, blob))
    con.commit()
    con.close()
    return os.path.join(d, "m.db")


def engine_grid(db, tid=1):
    con = sqlite3.connect(db)
    try:
        blob, = con.execute("SELECT beatData FROM PerformanceData WHERE trackId = ?", (tid,)).fetchone()
        bpm, = con.execute("SELECT bpmAnalyzed FROM Track WHERE id = ?", (tid,)).fetchone()
    finally:
        con.close()
    b, t = engine.beat_read(blob)
    return gridedit.norm(b, t * 1000), bpm


class Run(unittest.TestCase):
    """A whole run on a scratch USB with Engine DJ and Serato (rekordbox on this Mac stood in for)."""
    rel = "a.wav"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "USB"), os.path.join(self.d, "music")
        os.makedirs(self.src)
        os.makedirs(os.path.join(self.usb, "_Serato_"))
        open(os.path.join(self.usb, "_Serato_", "database V2"), "wb").close()
        self.song = os.path.join(place.folder(self.usb), self.rel)
        os.makedirs(os.path.dirname(self.song))
        wav(self.song, secs=20)
        wav(os.path.join(self.src, self.rel), secs=20)
        deck = dict(G, first=0.2)  # the deck's own analysis: a little off
        serato.set_grid(self.song, 120.0, 0.2 + beats.LATE)  # (Serato has read the USB's copy: its tag is there)
        self.db = engine_db(self.usb, [(1, f"../{place.web(self.usb)}/{self.rel}",
                                        engine.pack(engine.beat_blob(deck, 44100, 20 * 44100)[0]))])
        self.mac = {"have": {self.rel: (120.0, ms_of(G), 0)}, "written": []}
        self.job = {"dir": self.d, "src": self.src, "usb": self.usb, "is_open": lambda: False,
                    "songs": [{"rel": self.rel, "own_grid": dict(G)}]}

    def fake_mac(self, job, songs, problems, is_open):
        m = self.mac

        def write(grids, backups):
            for rel, e in grids.items():
                m["have"][rel] = (e["bpm"], e["ms"], time.time())
                m["written"].append((rel, e["bpm"], e["ms"]))
        return gridedit.Place("mac", dict(m["have"]), write, not is_open()), (mock.Mock(), {})

    def read(self, p):
        with open(p, "rb") as f:
            return f.read()

    def go(self):
        with mock.patch.object(gridedit, "mac_place", self.fake_mac):
            return gridedit.run(dict(self.job))

    def test_nothing_set_nothing_touched(self):
        before = self.read(self.db)
        self.assertEqual(self.go(), [])
        self.assertEqual(self.read(self.db), before)

    def test_your_grid_reaches_every_library_then_rests(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0, was=(120.0, ms_of(G)))
        said = self.go()
        self.assertFalse([l for l in said if "PROBLEM" in l], said)
        self.assertEqual(self.mac["written"], [(self.rel, 120.0, 140.0)])
        got, bpm = engine_grid(self.db)
        self.assertTrue(gridedit.same(got, (120.0, 140.0)), got)
        self.assertEqual(bpm, 120.0)
        sbpm, spos = serato.grid(self.song)
        self.assertTrue(gridedit.same(gridedit.norm(sbpm, spos * 1000), (120.0, 140.0)))
        self.assertTrue(any(f.startswith("USB-m-") for f in os.listdir(os.path.join(self.d, "dj-backups"))))
        why = {r["why"] for r in gridedit.history(self.d)}
        self.assertIn("engine@USB", why)  # (what Engine held went to the history)
        e = gridedit.load(self.d)[self.rel]
        self.assertEqual(set(e["done"]), {"mac", "engine@USB", "serato@USB"})
        db, song = self.read(self.db), self.read(self.song)
        self.assertEqual([l for l in self.go() if "set in" in l], [])  # once is enough
        self.assertEqual((self.read(self.db), self.read(self.song)), (db, song))

    def test_a_usb_you_keep_up_to_date_only_follows(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go()
        time.sleep(0.01)
        con = sqlite3.connect(self.db)  # an older grid on a kept stick, newer on its clock
        moved = dict(G, first=0.145 - beats.LATE + 0.005)
        con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = 1",
                    (engine.pack(engine.beat_blob(moved, 44100, 20 * 44100)[0]),))
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) + 5,))
        con.commit(), con.close()
        done = dict(gridedit.load(self.d)[self.rel]["done"])
        self.job["follow"] = True
        said = self.go()
        self.assertFalse(any("follows the grid moved" in l for l in said), said)
        e = gridedit.load(self.d)[self.rel]
        self.assertTrue(gridedit.same((e["bpm"], e["ms"]), (120.0, 140.0)), e)
        self.assertTrue(gridedit.same(self.mac["written"][-1][1:], (120.0, 140.0)))
        self.assertEqual({k: v for k, v in e["done"].items() if k != "mac"},
                         {k: v for k, v in done.items() if k != "mac"})  # (Main's marks, under its name, untouched)

    def test_a_grid_moved_on_a_deck_later_wins_everywhere(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go()
        time.sleep(0.01)
        con = sqlite3.connect(self.db)  # a deck moves the grid 5 ms, after your edit
        moved = dict(G, first=0.145 - beats.LATE + 0.005)
        con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = 1",
                    (engine.pack(engine.beat_blob(moved, 44100, 20 * 44100)[0]),))
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) + 5,))
        con.commit(), con.close()
        said = self.go()
        self.assertTrue(any("follows the grid moved in engine@USB" in l for l in said), said)
        e = gridedit.load(self.d)[self.rel]
        self.assertTrue(gridedit.same((e["bpm"], e["ms"]), (120.0, 150.0)), e)
        self.assertTrue(gridedit.same(self.mac["written"][-1][1:], (120.0, 150.0)))
        sbpm, spos = serato.grid(self.song)
        self.assertTrue(gridedit.same(gridedit.norm(sbpm, spos * 1000), (120.0, 150.0)))
        self.assertEqual(gridedit.undo(self.d, self.rel)["ms"], 140.0)  # Undo: yours back

    def test_one_damaged_file_does_not_stop_serato_for_the_others(self):
        bad = "broken.wav"
        with open(os.path.join(os.path.dirname(self.song), bad), "wb") as f:
            f.write(b"\0" * 5000)
        self.job["songs"] = self.job["songs"] + [dict(self.job["songs"][0], rel=bad)]
        for rel in (self.rel, bad):
            gridedit.put(self.d, rel, 120.0, 140.0)
        said = self.go()
        self.assertTrue(gridedit.same(gridedit.norm(*[x * m for x, m in zip(serato.grid(self.song), (1, 1000))]),
                                      (120.0, 140.0)))
        self.assertEqual(len([l for l in said if bad in l]), 1, said)

    def test_a_copy_serato_has_not_read_waits_quietly(self):
        wav(self.song, secs=20)  # no tag yet: one put in would grow the file
        size = os.path.getsize(self.song)
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        said = self.go()
        self.assertFalse([l for l in said if "PROBLEM" in l or "serato" in l], said)
        self.assertEqual(os.path.getsize(self.song), size)
        self.assertNotIn("serato@USB", gridedit.load(self.d)[self.rel]["done"])

    def test_rekordbox_open_waits(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.job["is_open"] = lambda: True
        self.go()
        self.assertEqual(self.mac["written"], [])
        self.assertNotIn("mac", gridedit.load(self.d)[self.rel].get("done", {}))
        self.assertTrue(gridedit.same(engine_grid(self.db)[0], (120.0, 140.0)))  # (the USB's Engine isn't rekordbox)

    def test_a_grid_saved_while_a_run_writes_is_kept(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        real = gridedit.serato_place

        def slow(*a):
            gridedit.put(self.d, self.rel, 120.0, 300.0)  # the page saves mid-run
            return real(*a)
        with mock.patch.object(gridedit, "serato_place", slow):
            self.go()
        self.assertEqual(gridedit.load(self.d)[self.rel]["ms"], 300.0)
        self.go()  # and the next run carries it
        self.assertTrue(gridedit.same(engine_grid(self.db)[0], (120.0, 300.0)))

    def test_an_mp3_start_measured_later_is_not_a_deck_edit(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) + 1000,))
        con.commit(), con.close()
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        with mock.patch.object(gridedit, "clocks", lambda *a: {}):
            self.go()
        with mock.patch.object(gridedit, "clocks", lambda *a: {self.rel: 0.020}):
            said = self.go()
        self.assertFalse([l for l in said if "follows" in l], said)
        e = gridedit.load(self.d)[self.rel]
        self.assertEqual((e["bpm"], e["ms"]), (120.0, 140.0))

    def test_a_deck_edit_after_yours_wins_whatever_its_clock(self):
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go()
        con = sqlite3.connect(self.db)  # a deck moves it, its clock an hour behind the Mac's
        moved = dict(G, first=0.145 - beats.LATE + 0.005)
        con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = 1",
                    (engine.pack(engine.beat_blob(moved, 44100, 20 * 44100)[0]),))
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) - 3600,))
        con.commit(), con.close()
        said = self.go()
        self.assertTrue(any("follows the grid moved in engine@USB" in l for l in said), said)

    def test_serato_history_only_for_what_it_took(self):
        wav(self.song, secs=20)  # (no tag: Serato waits)
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go(), self.go()
        self.assertNotIn("serato@USB", {r["why"] for r in gridedit.history(self.d)})

    def test_the_crates_own_engine_rows_are_left_to_engine_py(self):
        blob = engine.pack(engine.beat_blob(G, 44100, 20 * 44100)[0])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET beatData = ?", (blob,))
        con.commit(), con.close()
        engine.remember(os.path.join(self.d, "dj-backups"), {engine.print_of(blob)})
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go()
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT beatData FROM PerformanceData").fetchone()[0], blob)
        con.close()


class RunMp3(unittest.TestCase):
    """A grid set by hand on an MP3 whose start was read as 0 behind its big cover, through the run that measures it:
    on the same sound in rekordbox, Engine DJ and Serato, before and after (cues.held_elsewhere)."""
    rel, fake_mac, go = "a.mp3", Run.fake_mac, Run.go

    def setUp(self):
        from test_otherdj import big
        from test_safesync import song
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "USB"), os.path.join(self.d, "music")
        os.makedirs(self.src)
        big(os.path.join(self.src, self.rel))
        with open(os.path.join(self.d, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"other.mp3": {"truth": {}}}}, f)  # (its notes of cues are there, and none is of this song)
        self.song = os.path.join(place.folder(self.usb), self.rel)
        song(self.song)
        serato.set_grid(self.song, 120.0, ms_of(G) / 1000)
        self.db = engine_db(self.usb, [(1, f"../{place.web(self.usb)}/{self.rel}",
                                        engine.pack(engine.beat_blob(dict(G, first=0.2), 44100, 20 * 44100)[0]))])
        self.mac = {"have": {self.rel: (120.0, ms_of(G), 0)}, "written": []}
        self.job = {"dir": self.d, "src": self.src, "usb": self.usb, "is_open": lambda: False,
                    "songs": [{"rel": self.rel, "own_grid": dict(G, lead=0.0)}]}

    def measured(self):
        """The first part of a run (dj_analyze.py); the grids go by what it found."""
        from test_otherdj import measure
        lead = measure(self.d, self.src, [self.rel], self.d)[0][self.rel]
        self.job["songs"] = [{"rel": self.rel, "own_grid": dict(G, lead=lead)}]
        return lead

    def serato(self, on=True):
        at = os.path.join(self.usb, "_Serato_", "database V2")
        if on:
            os.makedirs(os.path.dirname(at), exist_ok=True)
            open(at, "wb").close()
        elif os.path.exists(at):
            os.remove(at)

    def clock(self, off):
        """Engine's own start for it, measured (mp3clock.py) or not yet (None)."""
        import mp3clock
        if off is not None:
            mp3clock.save(self.d, {self.rel: {"off": off}})
        p = mock.patch.object(gridedit, "clocks", lambda *a: {} if off is None else {self.rel: off})
        p.start(), self.addCleanup(p.stop)

    def deck(self, ms):
        """The grid moved on a deck, after the last run."""
        time.sleep(0.01)
        con = sqlite3.connect(self.db)
        moved = dict(G, first=ms / 1000 - beats.LATE)
        con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = 1", (engine.pack(engine.beat_blob(moved, 44100, 20 * 44100)[0]),))
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) + 5,))
        con.commit(), con.close()

    def ms(self):
        """Where each has its first beat, on its own clock: rekordbox, Engine DJ, Serato."""
        return tuple(round(x, 1) for x in (self.mac["have"][self.rel][1], engine_grid(self.db)[0][1], serato.grid(self.song)[1] * 1000))

    def still(self, lead, ms):
        for _ in range(3):
            self.assertEqual(self.measured(), lead)
            said = self.go()
            self.assertEqual((self.ms(), [l for l in said if "set in" in l or "follows" in l]), (ms, []))

    def test_one_taken_from_serato(self):
        self.serato()
        self.clock(0.038)
        gridedit.put(self.d, self.rel, 120.0, 140.0)
        self.go()
        time.sleep(0.01)
        serato.set_grid(self.song, 120.0, 0.310, same_size=True)
        os.utime(self.song, (time.time() + 5, time.time() + 5))
        self.assertTrue([l for l in self.go() if "follows the grid moved in serato@USB" in l])
        self.assertEqual(self.ms(), (310.0, 272.0, 310.0))
        self.still(0.0, (310.0, 272.0, 310.0))
        self.serato(False)  # (its USB is out: where the grid came from is noted)
        self.assertEqual(self.measured(), 0.0)

    def test_one_set_in_rekordbox(self):
        for off in (0.038, None):  # (Engine's start measured, or not yet)
            self.setUp()
            self.clock(off)
            gridedit.put(self.d, self.rel, 120.0, 140.0)
            self.go()
            self.assertEqual(self.ms()[:2], (140.0, 102.0 if off else 140.0))
            self.assertEqual(self.measured(), 0.048)
            self.go()  # (with no start of its own Engine had it 38 ms off: now it's the same sound)
            serato_ = self.ms()[2]
            self.still(0.048, (140.0, 102.0, serato_))
            self.serato()  # (Serato first used now)
            self.go()
            self.still(0.048, (140.0, 102.0, 102.0))

    def test_one_set_on_engine(self):
        for off, lead in ((0.038, 0.048), (None, 0.0)):  # (no start measured there: it keeps the one it has)
            self.setUp()
            self.clock(off)
            gridedit.put(self.d, self.rel, 120.0, 140.0)
            self.go()
            self.deck(250.0)
            self.assertTrue([l for l in self.go() if "follows the grid moved in engine@USB" in l])
            here = 288.0 if off else 250.0
            serato_ = self.ms()[2]
            self.assertEqual(self.ms()[:2], (here, 250.0))
            self.still(lead, (here, 250.0, serato_))

    def test_engine_holds_it_only_while_it_must(self):
        import cues, mp3clock
        held = lambda: bool(cues.held_elsewhere(self.d, [self.rel], self.src, self.d))  # noqa: E731
        edit = {"bpm": 120.0, "ms": 140.0, "t": 1, "done": {"engine@USB": [120.0, 140.0]}}
        for name, note, want in ((gridedit.EDITS, edit, False), (gridedit.EDITS, {**edit, "by": "usb@USB"}, False),
                                 (gridedit.EDITS, {**edit, "by": "engine@USB"}, True), (gridedit.EDITS, {**edit, "keep": {"engine@USB": [120, 1]}}, True),
                                 (gridedit.CARRY, {"from": "mac", "seen": {"engine@USB": [120, 1]}}, False), (gridedit.CARRY, {"from": "engine@USB"}, True),
                                 (gridedit.CARRY, {"from": "mac", "keep": {"engine@USB": [120, 1]}}, True)):
            at = os.path.join(self.d, name)
            with open(at, "w") as f:
                json.dump({self.rel: note}, f)
            mp3clock.save(self.d, {})
            self.assertEqual(held(), want, (name, note))
            mp3clock.save(self.d, {self.rel: {"off": 0.038, "why": "x"}})
            self.assertEqual(held(), want, (name, note))
            mp3clock.save(self.d, {self.rel: {"off": 0.038}})
            self.assertFalse(held(), (name, note))
            os.remove(at)


class UsbRekordbox(unittest.TestCase):
    """The USB's own rekordbox library (exportLibrary.db and its analysis files), made as The Crate makes it."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "music")
        mac = os.path.join(self.d, "share", "PIONEER", "USBANLZ", "abc", "def", "ANLZ0000.DAT")
        for p in (self.usb, self.src, os.path.dirname(mac)):
            os.makedirs(p)
        self.rel = "House/a.mp3"
        song = os.path.join(place.folder(self.usb), self.rel)
        os.makedirs(os.path.dirname(song))
        with open(song, "wb") as f:
            f.write(b"\0" * 1000)
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(mac[:-3] + part, "wb") as f:
                f.write(data)
        job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
               "songs": [{"rel": self.rel, "bpm": 120}], "lists": []}
        known = {self.rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=mac, bpm=tempo.grid(mac))}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            rekordbox_usb.one(job, is_open=lambda: False)
        self.job = dict(job, songs=[{"rel": self.rel, "own_grid": dict(G)}], is_open=lambda: False)

    def usb_grid(self):
        from sqlalchemy import text
        lib = rekordbox_usb.opened(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"))
        try:
            a, b = lib.session.execute(text("SELECT analysisDataFilePath, bpmx100 FROM content")).fetchone()
        finally:
            lib.close()
        with open(self.usb + a, "rb") as f:
            return gridedit.pqtz_of(f.read()), b

    def test_round_trip(self):
        g, b = self.usb_grid()
        self.assertTrue(gridedit.same(g, (120.0, ms_of(G))))
        gridedit.put(self.d, self.rel, 121.5, 333.0)
        with mock.patch.object(gridedit, "mac_place", lambda *a: (None, None)):
            said = gridedit.run(dict(self.job))
        self.assertIn("grid: 1 song set in usb@LEXAR", said)
        self.assertFalse([l for l in said if "PROBLEM" in l], said)
        self.assertEqual(self.usb_grid(), (gridedit.norm(121.5, 333.0), 12150))
        self.assertTrue(any(f.startswith("grid-") or "grid" in f for f in os.listdir(self.job["backups"])))
        # The Crate's own write: rekordbox_usb notes it as its copy, so a later Mac fix still follows
        self.assertTrue(rekordbox_usb.copies(self.job)[0])
        with mock.patch.object(gridedit, "mac_place", lambda *a: (None, None)):
            self.assertFalse([l for l in gridedit.run(dict(self.job)) if "set in" in l])


class Page(unittest.TestCase):
    """app.py's /api/dj/grid: the page's grid kept, Undo and Reset."""
    def test_save_undo_reset(self):
        import app
        with tempfile.TemporaryDirectory() as d:
            music = os.path.join(d, "music")
            os.makedirs(music)
            open(os.path.join(music, "song.mp3"), "wb").close()
            with open(os.path.join(d, "dj-tempo.json"), "w") as f:
                json.dump({"song.mp3": {"grid": dict(G, lead=0.048)}}, f)
            with mock.patch.object(app, "DIR", d), mock.patch.object(app, "OUT", music), \
                    mock.patch.object(app, "dj_run", lambda wait=0: None), \
                    mock.patch.object(app, "pad_shift", lambda r: 0.048):
                g0, mine = app.song_grid("song.mp3", 0.048)
                self.assertFalse(mine)
                self.assertIsNone(app.grid_save({"file": "song.mp3", "bpm": 120, "t0": g0["t0"] + 0.003, "b0": g0["b0"]}))
                e = gridedit.load(d)["song.mp3"]
                self.assertAlmostEqual(e["ms"], ms_of(dict(G, lead=0.048)) + 3, places=1)
                self.assertTrue(gridedit.same(e["base"], (120.0, ms_of(dict(G, lead=0.048)))))
                g1, mine = app.song_grid("song.mp3", 0.048)
                self.assertTrue(mine)
                self.assertAlmostEqual(g1["t0"], g0["t0"] + 0.003, places=3)
                self.assertIsNone(app.grid_save({"file": "song.mp3", "bpm": 126, "t0": 1.0, "b0": 3}))
                self.assertIsNone(app.grid_save({"file": "song.mp3", "undo": True}))
                self.assertAlmostEqual(app.song_grid("song.mp3", 0.048)[0]["t0"], g1["t0"], places=3)
                self.assertIsNone(app.grid_save({"file": "song.mp3", "reset": True}))
                g2, mine = app.song_grid("song.mp3", 0.048)
                self.assertAlmostEqual(g2["t0"], g0["t0"], places=3)
                self.assertFalse(mine)  # (put back as it came: not marked yours)
                self.assertIn("isn't in your music folder", app.grid_save({"file": "../x.mp3", "bpm": 120, "t0": 0}))
                self.assertIn("didn't come through", app.grid_save({"file": "song.mp3", "bpm": 9000, "t0": 0}))
                self.assertIn("nothing to undo", app.grid_save({"file": "song.mp3", "undo": True}) or "nothing to undo")


if __name__ == "__main__":
    unittest.main()
