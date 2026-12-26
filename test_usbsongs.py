"""Every song on the USB in the Cue Editor (usbsongs.py, usbedit.py): the index of the stick's songs and its
libraries; each song's cues and grid read from rekordbox on the USB (its library and analysis files), rekordbox on
this Mac, Engine DJ and Serato, the newest shown and a difference said; a Save written into every library that can
take it now, backed up first, read back by another parser, other songs' rows untouched; the rest kept until the
app closes. Temp folders only: never a real USB, never rekordbox's own library.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usbsongs"""
import time, json, os, shutil, sqlite3, struct, sys, tempfile, unittest, zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["REKORDBOX_DB"] = "/nonexistent/master.db"  # (never rekordbox's own library)

import numpy as np  # noqa: E402

import anlz, beats, cues, engine, place, rekordbox_usb, serato, tempo, usb_ask, usbedit, usbroles, usbsongs, waiting  # noqa: E402
from test_gridedit import G, wav  # noqa: E402
from test_handmade import ENGINE  # noqa: E402

KEY = "Contents/A/x.wav"
OTHER = "Contents/B/y.wav"
PAD = {"ms": 1500, "name": "Drop", "color": "#28e214"}


def engine_pads(qc):
    """Engine's hot cues read straight from the blob (not through cues.py): [(name, samples)] for the set ones."""
    d = zlib.decompress(qc[4:])
    n, i, out = struct.unpack(">q", d[:8])[0], 8, []
    for _ in range(n):
        L = d[i]
        name = d[i + 1:i + 1 + L].decode()
        i += 1 + L
        pos = struct.unpack(">d", d[i:i + 8])[0]
        i += 12
        out.append((name, round(pos)) if pos >= 0 else None)
    return out


class Stick(unittest.TestCase):
    """A USB with two songs outside The Crate's folder, in Engine DJ's library, one tagged by Serato."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.dir = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "app")
        os.makedirs(self.dir)
        for k in (KEY, OTHER):
            os.makedirs(os.path.dirname(os.path.join(self.usb, k)))
            wav(os.path.join(self.usb, k), secs=20.0)
        serato.set_grid(os.path.join(self.usb, KEY), 120.0, 0.5)  # (Serato has read it)
        self.db = cues.engine_db(self.usb)
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        con.executescript(ENGINE)
        for n, k in enumerate((KEY, OTHER), 1):
            con.execute("INSERT INTO Track (id, path, filename, title, artist, isAnalyzed, bpmAnalyzed, length, "
                        "lastEditTime) VALUES (?, ?, ?, ?, 'Someone', 1, 120, 20, 0)",
                        (n, "../" + k, os.path.basename(k), "Song " + k[-5]))
            cols = engine.analysed(G, "Am", b"")
            con.execute("INSERT INTO PerformanceData (trackId, trackData, beatData, quickCues, loops) "
                        "VALUES (?, ?, ?, ?, ?)", (n, cols["trackData"], cols["beatData"], cols["quickCues"],
                                                   cols["loops"]))
        con.commit()
        con.close()
        self.open = set()
        for p in (mock.patch.object(usbsongs, "running", lambda app: app in self.open),
                  mock.patch.object(usb_ask, "ready", lambda d, u: True),
                  mock.patch.object(waiting, "put", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        self.job = {"usb": self.usb, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups")}
        s = usbsongs.Song(dict(self.job, key=KEY))  # (Serato's grid the same as Engine's: one song, agreeing)
        bpm, ms = s.places["engine"]["grid"]
        serato.set_grid(os.path.join(self.usb, KEY), bpm, ms / 1000.0 - s.serato_off())
        s.close()

    def song(self, key=KEY):
        return usbsongs.song(dict(self.job, key=key))

    def save(self, **more):
        more.setdefault("loaded", time.time())  # (as the page sends it: when it read the song)
        return usbsongs.save(dict(self.job, key=KEY, **more))

    def rows(self, tid):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT * FROM PerformanceData WHERE trackId = ?", (tid,)).fetchone(), \
                con.execute("SELECT * FROM Track WHERE id = ?", (tid,)).fetchone()
        finally:
            con.close()


class Index(Stick):
    def test_every_song_outside_the_crates_folder_with_its_libraries(self):
        crate = os.path.join(place.folder(self.usb), "c.wav")
        os.makedirs(os.path.dirname(crate))
        wav(crate)
        for junk in ("PIONEER/x.wav", "Contents/A/._x.wav", "Contents/A/notes.txt"):
            os.makedirs(os.path.dirname(os.path.join(self.usb, junk)), exist_ok=True)
            open(os.path.join(self.usb, junk), "wb").close()
        got = usbsongs.index(dict(self.job))
        self.assertEqual([s["f"] for s in got["songs"]], ["usb:" + KEY, "usb:" + OTHER])
        a = got["songs"][0]
        self.assertEqual((a["title"], a["artist"], a["file"]), ("Song x", "Someone", "x.wav"))
        self.assertEqual(a["libs"], ["engine"])  # (Serato is in the file's tag, not a crate here)
        self.assertFalse(a["mac"])
        self.assertEqual(usbsongs.index(dict(self.job))["at"], got["at"])  # (kept a while)

    def test_only_real_songs_on_the_stick(self):
        ok = usbsongs.key_ok
        self.assertEqual(ok(self.usb, KEY), os.path.join(self.usb, KEY))
        for bad in ("", "../x.wav", "Contents/../../x.wav", "/etc/hosts", "PIONEER/rekordbox/exportLibrary.db",
                    "Engine Library/Database2/m.db", "Contents/A/none.wav", "Contents/A/x.txt", "a\x00.wav"):
            self.assertIsNone(ok(self.usb, bad), bad)
        out = os.path.join(self.d, "elsewhere.wav")
        wav(out)
        os.symlink(out, os.path.join(self.usb, "Contents", "link.wav"))
        self.assertIsNone(ok(self.usb, "Contents/link.wav"))  # (a link off the stick)


class EngineAndSerato(Stick):
    def test_reads_each_place(self):
        got = self.song()
        self.assertEqual(got["places"], ["engine", "serato"])
        self.assertEqual(got["cues"], {})
        self.assertEqual(got["differ"], [])
        self.assertIsNotNone(got["grid"])

    def test_a_cue_in_engine_is_known_when_no_note_tells(self):
        """cues.cued (see UsbRekordbox): a cue in Engine DJ's library on this USB."""
        asked = lambda: cues.cued(os.path.join(self.d, "music"), ["A/x.wav", "B/y.wav"], self.d)  # noqa: E731
        self.assertTrue(self.save(base={}, want={"hot:A": PAD})["ok"])
        self.assertEqual(asked(), set())  # (songs outside The Crate's folder)
        con = sqlite3.connect(self.db)
        for n, rel in ((1, "A/x.wav"), (2, "B/y.wav")):
            con.execute("UPDATE Track SET path = ? WHERE id = ?", (f"../{place.web(self.usb)}/{rel}", n))
        con.commit()
        con.close()
        self.assertEqual(asked(), {"A/x.wav"})

    def test_save_goes_into_both_and_reads_back(self):
        other = self.rows(2)
        size = os.path.getsize(os.path.join(self.usb, KEY))
        before = self.song()
        res = self.save(base=before["cues"], want={"hot:A": PAD}, grid=[121.5, 333.0])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["places"], {"engine": "ok", "serato": "ok"})
        after = self.song()
        self.assertEqual(after["differ"], [], after)
        self.assertEqual((after["cues"]["hot:A"]["ms"], after["cues"]["hot:A"]["name"]), (1500, "Drop"))
        self.assertTrue(usbsongs.gridsame(after["grid"], (121.5, 333.0)))
        # read back another way: Engine's blob by hand, Serato's tag through its own reader
        qc = self.rows(1)[0][4]
        pads = engine_pads(qc)
        self.assertEqual(pads[0][0], "Drop")
        self.assertAlmostEqual(pads[0][1] / 44100, 1.5 - usbsongs.Song(dict(self.job, key=KEY)).places["engine"]
                               ["off"], delta=0.003)
        self.assertEqual(engine.beat_read(self.rows(1)[0][3])[0], 121.5)
        self.assertEqual(serato.cues(os.path.join(self.usb, KEY))[0]["name"], "Drop")
        self.assertAlmostEqual(serato.grid(os.path.join(self.usb, KEY))[0], 121.5, places=3)
        self.assertEqual(self.rows(2), other)  # (the other song's rows byte for byte)
        self.assertEqual(os.path.getsize(os.path.join(self.usb, KEY)), size)  # (Serato's tag in its spare room)
        made = os.listdir(self.job["backups"])
        self.assertTrue([f for f in made if f.endswith(".db")], made)
        self.assertTrue([f for f in made if f.startswith("serato-file-LEXAR-")], made)

    def test_an_edit_in_one_place_is_the_newest_and_said(self):
        self.save(base={}, want={"hot:A": PAD})
        t = time.time() - 60  # (a minute ago)
        os.utime(os.path.join(self.usb, KEY), (t, t))
        s = usbsongs.Song(dict(self.job, key=KEY))
        h = s.places["engine"]
        qc, lp, _ = cues.engine_apply(h["qc"], h["lp"], h["rate"], {"hot:B": {"ms": 4000, "name": "Out"}}, h["off"])
        s.close()
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 1", (qc,))
        con.execute("UPDATE Track SET lastEditTime = ? WHERE id = 1", (4e9,))
        con.commit()
        con.close()
        got = self.song()
        self.assertEqual(got["from"], "engine")
        self.assertIn("hot:B", got["cues"])
        self.assertEqual(got["differ"], ["serato"])
        self.assertTrue(any("differ in Serato" in n for n in got["notes"]), got["notes"])
        # Save makes them agree, without touching the pad you left alone
        res = self.save(base=got["cues"], want=got["cues"])
        self.assertEqual(res["places"], {}, res)  # (nothing you changed)
        want = dict(got["cues"], **{"hot:C": dict(PAD, ms=8000)})
        self.save(base=got["cues"], want=want)
        self.assertEqual(self.song()["differ"], [])
        self.assertEqual(sorted(serato.cues(os.path.join(self.usb, KEY))), [0, 1, 2])

    def test_an_app_that_is_open_waits_and_the_edit_follows(self):
        self.open.add("engine")
        res = self.save(base={}, want={"hot:A": PAD})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["places"], {"engine": "Engine DJ is open", "serato": "ok"})
        kept = usbsongs.load_edits(self.dir)[usbsongs.qkey(self.usb, KEY)]
        self.assertEqual(kept["places"], ["engine"])
        got = self.song()
        self.assertTrue(got["waiting"])
        self.assertIn("hot:A", got["cues"])  # (shown as you left it)
        self.assertIsNone(engine_pads(self.rows(1)[0][4])[0])
        self.assertEqual(usbsongs.flush(dict(self.job))["done"][KEY]["engine"], "Engine DJ is open")
        self.open.clear()
        self.assertEqual(usbsongs.flush(dict(self.job))["done"][KEY], {"engine": "ok"})
        self.assertEqual(usbsongs.load_edits(self.dir), {})
        self.assertEqual(engine_pads(self.rows(1)[0][4])[0][0], "Drop")
        self.assertEqual(self.song()["differ"], [])

    def test_a_newer_edit_while_one_waits_is_kept_whole(self):
        self.open.add("engine")
        self.save(base={}, want={"hot:A": PAD})
        self.save(base={"hot:A": PAD}, want={"hot:A": PAD, "hot:B": dict(PAD, ms=3000, name="Two")})
        kept = usbsongs.load_edits(self.dir)[usbsongs.qkey(self.usb, KEY)]
        self.assertEqual(kept["base"], {})  # (what Engine still holds)
        self.assertEqual(sorted(kept["want"]), ["hot:A", "hot:B"])
        self.open.clear()
        usbsongs.flush(dict(self.job))
        self.assertEqual([p and p[0] for p in engine_pads(self.rows(1)[0][4])[:2]], ["Drop", "Two"])

    def test_its_engine_write_is_never_read_as_a_decks_cue_edit(self):
        """engineseen: the cues saved here are The Crate's, so the deck's last edit time stays, whatever Engine
        stamps the track with."""
        import engineseen
        was = engineseen.note(self.dir, self.usb)[1]
        self.assertTrue(self.save(base=self.song()["cues"], want={"hot:A": PAD})["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE Track SET lastEditTime = ? WHERE id = 1", (was + 9000,))  # (Engine's own stamp on it)
        con.commit()
        con.close()
        self.assertEqual(engineseen.note(self.dir, self.usb)[1], was)

    def test_not_analysed_by_engine_waits_for_it(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE Track SET isAnalyzed = 0 WHERE id = 1")
        con.commit()
        con.close()
        got = self.song()
        self.assertTrue(any("hasn't analysed" in n for n in got["notes"]))
        res = self.save(base={}, want={"hot:A": PAD})
        self.assertEqual(res["places"]["engine"], "Engine DJ hasn't analysed it yet")

    def test_no_go_ahead_no_change(self):
        before = open(self.db, "rb").read(), open(os.path.join(self.usb, KEY), "rb").read()
        with mock.patch.object(usb_ask, "ready", lambda d, u: False):
            res = self.save(base={}, want={"hot:A": PAD})
        self.assertEqual(res, {"ok": False, "error": "Say Go ahead for this USB first."})
        self.assertEqual((open(self.db, "rb").read(), open(os.path.join(self.usb, KEY), "rb").read()), before)
        self.assertFalse(os.path.exists(self.job["backups"]))

    def test_while_the_crate_writes_the_decks_it_waits(self):
        import fcntl
        with open(os.path.join(self.dir, ".dj.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            res = self.save(base={}, want={"hot:A": PAD})
        self.assertEqual(set(res["places"].values()), {"The Crate is writing the decks' libraries"})
        self.assertEqual(sorted(usbsongs.load_edits(self.dir)[usbsongs.qkey(self.usb, KEY)]["places"]), ["engine", "serato"])

    def test_a_grid_out_of_range_is_refused(self):
        before = open(self.db, "rb").read()
        for g in ([10, 0], [500, 0], [120, -5000], [120, 4e7]):
            self.assertEqual(self.save(grid=g), {"ok": False, "error": "That beat grid is out of range."})
        self.assertEqual(open(self.db, "rb").read(), before)

    def test_a_song_gone_from_the_stick(self):
        with self.assertRaises(LookupError):
            usbsongs.song(dict(self.job, key="Contents/A/gone.wav"))


class MacRekordbox(Stick):
    """The same song in rekordbox on this Mac (its name and size): a scratch master.db, never the real one."""
    def setUp(self):
        super().setUp()
        import logging, sqlalchemy
        from pyrekordbox.masterdb import models
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        p = mock.patch("pyrekordbox.masterdb.database.get_rekordbox_pid", lambda: 0)
        p.start()
        self.addCleanup(p.stop)
        self.master = os.path.join(self.d, "rekordbox", "master.db")
        os.makedirs(os.path.dirname(self.master))
        cols = [c for tb in models.Base.metadata.tables.values() for c in tb.columns
                if not c.primary_key and not c.nullable]
        for c in cols:
            c.nullable = True
        try:
            eng = sqlalchemy.create_engine("sqlite:///" + self.master)
            models.Base.metadata.create_all(eng)
        finally:
            for c in cols:
                c.nullable = False
        music = os.path.join(self.d, "music")
        rel = "/PIONEER/USBANLZ/abc/def/ANLZ0000.DAT"
        self.dat = os.path.join(os.path.dirname(self.master), "share") + rel
        os.makedirs(os.path.dirname(self.dat))
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), os.path.join(music, "x.wav"))
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(self.dat[:-3] + part, "wb") as f:
                f.write(data)
        size = os.path.getsize(os.path.join(self.usb, KEY))
        t = sqlalchemy.text
        with eng.begin() as con:
            con.execute(t("INSERT INTO agentRegistry (registry_id, int_1) VALUES ('localUpdateCount', 5)"))
            for i, (name, n) in enumerate((("x.wav", size), ("z.wav", 99)), 1):
                con.execute(t("INSERT INTO djmdContent (ID, FolderPath, FileNameL, FileSize, UUID, AnalysisDataPath, "
                              "BPM, rb_local_deleted, created_at, updated_at) VALUES (:i, :f, :n, :s, :u, :a, 12000, "
                              "0, '2026-01-01 00:00:00.000 +00:00', '2026-01-01 00:00:00.000 +00:00')"),
                            {"i": str(i), "f": os.path.join(music, name), "n": name, "s": n, "u": f"u-{i}",
                             "a": rel if i == 1 else ""})
            con.execute(t("INSERT INTO djmdCue (ID, ContentID, Kind, InMsec, OutMsec, Comment, ColorTableIndex, "
                          "rb_local_deleted, UUID, ContentUUID, created_at, updated_at) VALUES ('9', '2', 1, 700, -1, "
                          "'his', 0, 0, 'c-9', 'u-2', '2026-01-01 00:00:00.000 +00:00', "
                          "'2026-01-01 00:00:00.000 +00:00')"))
        eng.dispose()
        from pyrekordbox import MasterDatabase  # (a scratch library isn't enciphered as rekordbox's own is)
        p = mock.patch.object(cues, "mac_open", lambda m: MasterDatabase(path=m, unlock=False))
        p.start()
        self.addCleanup(p.stop)
        self.job = dict(self.job, master=self.master)

    def other(self):
        con = sqlite3.connect(self.master)
        try:
            return con.execute("SELECT * FROM djmdCue WHERE ContentID = '2'").fetchall(), \
                con.execute("SELECT * FROM djmdContent WHERE ID = '2'").fetchall()
        finally:
            con.close()

    def test_save_reaches_rekordbox_here_too(self):
        from pyrekordbox.anlz import AnlzFile
        before = self.other()
        got = self.song()
        self.assertIn("mac", got["places"])
        res = self.save(base=got["cues"], want={"hot:A": PAD}, grid=[121.5, 333.0])
        self.assertEqual(res["places"], {"engine": "ok", "serato": "ok", "mac": "ok"}, res)
        con = sqlite3.connect(self.master)  # (read back straight from the file)
        rows = con.execute("SELECT Kind, InMsec, Comment FROM djmdCue WHERE ContentID = '1' AND "
                           "rb_local_deleted = 0").fetchall()
        bpm, usn = con.execute("SELECT BPM, rb_local_usn FROM djmdContent WHERE ID = '1'").fetchone()
        con.close()
        self.assertEqual([(r[1], r[2]) for r in rows], [(1500, "Drop")])
        self.assertEqual(bpm, 12150)
        self.assertGreater(usn, 5)
        q = AnlzFile.parse_file(self.dat).get_tag("PQTZ").get()
        self.assertAlmostEqual(float(q[1][0]), 121.5, places=2)
        self.assertEqual(self.other(), before)  # (another song's rows as they were)
        self.assertEqual(self.song()["differ"], [])
        made = os.listdir(self.job["backups"])
        self.assertTrue([f for f in made if "master" in f], made)

    def test_a_cue_taken_out_in_rekordbox_after_your_save_stays_out(self):
        two = {"hot:A": PAD, "hot:B": dict(PAD, ms=4000, name="B")}
        self.save(base={}, want=two)
        self.open.add("rekordbox")
        loaded = time.time()
        self.save(base=two, want=dict(two, **{"hot:C": dict(PAD, ms=6000, name="C")}), loaded=loaded)  # (it waits)
        con = sqlite3.connect(self.master)  # (then he takes pad B out in rekordbox: its row goes, no time is left)
        con.execute("DELETE FROM djmdCue WHERE ContentID = '1' AND Comment = 'B'")
        con.commit()
        con.close()
        os.utime(self.master, (time.time() + 5,) * 2)
        self.open.clear()
        usbsongs._libs.clear()  # (each flush is its own process)
        usbsongs.flush(dict(self.job))
        con = sqlite3.connect(self.master)
        self.assertEqual(sorted(r[0] for r in con.execute(
            "SELECT Comment FROM djmdCue WHERE ContentID = '1' AND rb_local_deleted = 0")), ["C", "Drop"])
        con.close()

    def test_rekordbox_open_keeps_it_for_later(self):
        was = open(self.master, "rb").read()
        self.open.add("rekordbox")
        res = self.save(base={}, want={"hot:A": PAD})
        self.assertEqual(res["places"]["mac"], "rekordbox is open")
        self.assertEqual(open(self.master, "rb").read(), was)
        self.open.clear()
        self.assertEqual(usbsongs.flush(dict(self.job))["done"][KEY], {"mac": "ok"})

    def test_a_problem_here_puts_the_library_and_the_analysis_back(self):
        files = {x: open(self.dat[:-3] + x, "rb").read() for x in ("DAT", "EXT")}

        def broken(*a, **k):
            raise RuntimeError("locked")
        with mock.patch.object(cues, "mac_write", broken):
            res = self.save(base={}, want={"hot:A": PAD}, grid=[121.5, 333.0])
        self.assertIn("locked", res["places"]["mac"])
        self.assertEqual({x: open(self.dat[:-3] + x, "rb").read() for x in ("DAT", "EXT")}, files)
        con = sqlite3.connect(self.master)
        self.assertEqual(con.execute("SELECT BPM FROM djmdContent WHERE ID = '1'").fetchone()[0], 12000)
        self.assertEqual(con.execute("SELECT count(*) FROM djmdCue WHERE ContentID = '1'").fetchone()[0], 0)
        con.close()

    def test_two_rows_for_the_file_here_none_is_guessed(self):
        con = sqlite3.connect(self.master)
        con.execute("UPDATE djmdContent SET FileNameL = 'x.wav', FileSize = (SELECT FileSize FROM djmdContent "
                    "WHERE ID = '1') WHERE ID = '2'")
        con.commit()
        con.close()
        self.assertNotIn("mac", self.song()["places"])


class Rules(unittest.TestCase):
    def test_diff_and_full(self):
        a, b = {"ms": 1000}, {"ms": 2000}
        self.assertEqual(usbsongs.diff({"hot:A": a, "hot:B": b}, {"hot:A": a, "hot:C": b}),
                         {"hot:C": b, "hot:B": None})
        h = {"cues": {"hot:A": a, "hot:D": a, "mem:5001": a, "mem:9000": a}}
        self.assertEqual(usbsongs.full(h, {"hot:A": b, "mem:5000": a}),
                         {"hot:A": b, "mem:5000": a, "hot:D": None, "mem:9000": None})

    def test_placed_matches_a_memory_cue_within_2_ms(self):
        h = {"cues": {"mem:5001": {"ms": 5001}}}
        got = usbsongs.placed(h, {"mem:5000": {"ms": 5000, "color": "#28e214"}}, "usbdb", "x.wav")
        self.assertEqual(got["mem:5001"], None)
        self.assertEqual(got["mem:5000"]["ms"], 5000)
        self.assertEqual(usbsongs.placed(h, {"mem:7000": {"ms": 7000}}, "serato", "x.wav"), {})  # (pads only)

    def test_close_and_gridsame(self):
        self.assertTrue(usbsongs.close({"hot:A": (1000, None, "x")}, {"hot:A": (1002, None, "")}))
        self.assertFalse(usbsongs.close({"hot:A": (1000, None, "x")}, {"hot:A": (1003, None, "x")}))
        self.assertFalse(usbsongs.close({"hot:A": (1000, None, "x")}, {"hot:B": (1000, None, "x")}))
        self.assertFalse(usbsongs.close({"hot:A": (1000, None, "x")}, {"hot:A": (1000, None, "y")}))
        self.assertTrue(usbsongs.gridsame((120, 100), (120, 100 + 500 * 3 + 1)))  # (a whole beat later: the same)
        self.assertFalse(usbsongs.gridsame((120, 100), (120.02, 100)))
        self.assertFalse(usbsongs.gridsame((120, 100), (120, 110)))


class UsbRekordbox(unittest.TestCase):
    """The USB's own rekordbox library (exportLibrary.db and the song's analysis files), as The Crate makes it."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, src = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "music")
        self.dir = os.path.join(self.d, "app")
        mac = os.path.join(self.d, "share", "PIONEER", "USBANLZ", "abc", "def", "ANLZ0000.DAT")
        for p in (self.usb, src, self.dir, os.path.dirname(mac)):
            os.makedirs(p)
        rel = "House/a.mp3"
        song = os.path.join(place.folder(self.usb), rel)
        os.makedirs(os.path.dirname(song))
        with open(song, "wb") as f:
            f.write(b"\0" * 1000)
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(mac[:-3] + part, "wb") as f:
                f.write(data)
        job = {"usb": self.usb, "src": src, "dir": self.dir, "backups": os.path.join(self.d, "made"),
               "songs": [{"rel": rel, "bpm": 120}], "lists": []}
        known = {rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=mac, bpm=tempo.grid(mac))}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            rekordbox_usb.one(job, is_open=lambda: False)
        # (a song rekordbox itself exported: outside The Crate's folder, its row pointing there)
        self.key = "Contents/House/a.mp3"
        os.makedirs(os.path.join(self.usb, "Contents/House"))
        os.rename(song, os.path.join(self.usb, self.key))
        from sqlalchemy import text
        lib = rekordbox_usb.opened(cues.usb_db(self.usb))
        try:
            lib.session.execute(text("UPDATE content SET path = :p"), {"p": "/" + self.key})
            lib.session.commit()
        finally:
            lib.close()
        self.open = set()
        for p in (mock.patch.object(usbsongs, "running", lambda app: app in self.open),
                  mock.patch.object(usb_ask, "ready", lambda d, u: True),
                  mock.patch.object(waiting, "put", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        self.job = {"usb": self.usb, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
                    "key": self.key}

    def read(self):
        from sqlalchemy import text
        lib = rekordbox_usb.opened(cues.usb_db(self.usb))
        try:
            a, b, cid = lib.session.execute(text("SELECT analysisDataFilePath, bpmx100, content_id FROM content")
                                            ).fetchone()
            rows = lib.session.execute(text("SELECT kind, inUsec, cueComment FROM cue WHERE content_id = :c"),
                                       {"c": cid}).fetchall()
        finally:
            lib.close()
        return self.usb + a, b, [tuple(r) for r in rows]

    def test_save_into_its_library_and_analysis_and_read_back(self):
        from pyrekordbox.anlz import AnlzFile
        got = usbsongs.song(dict(self.job))
        self.assertEqual(got["places"], ["usbanlz", "usbdb"])
        res = usbsongs.save(dict(self.job, base=got["cues"], want={"hot:A": PAD, "mem:9000": {"ms": 9000}},
                                 grid=[121.5, 333.0]))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["places"], {"usbdb": "ok"})
        dat, bpm, rows = self.read()
        self.assertEqual(bpm, 12150)
        self.assertEqual(sorted((r[1] // 1000, r[2] or "") for r in rows), [(1500, "Drop"), (9000, "")])
        for part, tag in (("DAT", "PCOB"), ("EXT", "PCO2")):  # (pyrekordbox's own parser)
            a = AnlzFile.parse_file(dat[:-3] + part)
            times = sorted(e.time for t in a.tags if t.type == tag for e in t.struct.content.entries)
            self.assertEqual(times, [1500, 9000], part)
        q = AnlzFile.parse_file(dat).get_tag("PQTZ").get()
        self.assertAlmostEqual(float(q[1][0]), 121.5, places=2)
        after = usbsongs.song(dict(self.job))
        self.assertEqual(after["differ"], [])
        self.assertTrue(usbsongs.gridsame(after["grid"], (121.5, 333.0)))
        made = os.listdir(self.job["backups"])
        self.assertTrue([f for f in made if f.startswith("rekordbox-usb-LEXAR-")], made)
        self.assertTrue([f for f in made if f.startswith("edit-anlz-LEXAR-")], made)

    def test_a_song_whose_big_cover_hid_its_start_keeps_the_one_its_pads_went_by(self):
        """An MP3 by LAME that starts 48 ms later than it was read here, behind a cover over 1 MB. A pad and a grid set
        before stay where they are in every library, and one added now goes by the same start: never two in one file."""
        from mutagen.id3 import APIC, ID3
        from test_otherdj import big
        song = os.path.join(self.usb, self.key)
        big(song)
        cover = ID3()
        cover.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=bytes(1_300_000)))
        cover.save(song, padding=lambda info: 40000)
        serato.set_grid(song, 120.0, 0.5)
        real = beats.lead
        self.assertEqual((real(song), real(song, far=False)), (0.048, 0.0))
        with mock.patch.object(beats, "lead", lambda path, far=False: real(path, far=False)):  # (as it was read then)
            had = usbsongs.song(dict(self.job))["cues"]
            res = usbsongs.save(dict(self.job, base=had, want=dict(had, **{"hot:A": PAD}), grid=[121.5, 333.0], loaded=time.time()))
        self.assertEqual((res["ok"], res["places"]), (True, {"usbdb": "ok", "serato": "ok"}), res)

        def everywhere():
            s = usbsongs.Song(dict(self.job))
            try:
                return {p: ({k: v["ms"] for k, v in h["cues"].items() if k.startswith("hot:")}, round(h["grid"][1]) if h["grid"] else None)
                        for p, h in s.places.items()}, s.truth()[4]
            finally:
                s.close()
        raw = lambda: {i: c["ms"] for i, c in serato.cues(song).items()}  # noqa: E731
        grid = serato.grid(song)
        at, differ = everywhere()
        self.assertEqual(sorted(at), ["serato", "usbanlz", "usbdb"])
        self.assertEqual(([v[0] for v in at.values()], differ, raw()), ([{"hot:A": 1500}] * 3, [], {0: 1500}))
        self.assertEqual({v[1] for v in at.values()} - {None}, {333})
        had = usbsongs.song(dict(self.job))["cues"]
        res = usbsongs.save(dict(self.job, base=had, want=dict(had, **{"hot:B": {"ms": 5000, "name": "Out"}}), loaded=time.time()))
        self.assertTrue(res["ok"], res)
        at, differ = everywhere()
        self.assertEqual(([v[0] for v in at.values()], differ, raw()), ([{"hot:A": 1500, "hot:B": 5000}] * 3, [], {0: 1500, 1: 5000}))
        self.assertEqual(({v[1] for v in at.values()} - {None}, serato.grid(song)), ({333}, grid))
        self.assertEqual(sorted(r[1] // 1000 for r in self.read()[2]), [1500, 5000])

    def test_a_cue_in_its_library_is_known_when_no_note_tells(self):
        """cues.cued, which a song's start hangs on when the cue notes are lost: The Crate's own songs on this USB, a cue
        in its library or only in the analysis files, and files that can't be read (it can't tell: as if it had one)."""
        from sqlalchemy import text
        rel = "House/a.mp3"
        asked = lambda *more: cues.cued(os.path.join(self.d, "music"), [rel, "House/new.mp3"], *(more or [self.d]))  # noqa: E731
        had = usbsongs.song(dict(self.job))["cues"]

        def run(*sql):
            lib = rekordbox_usb.opened(cues.usb_db(self.usb))
            try:
                for q in sql:
                    lib.session.execute(text(q), {"p": f"/{place.web(self.usb)}/{rel}"} if ":p" in q else {})
                lib.session.commit()
            finally:
                lib.close()
        run("UPDATE content SET path = :p")
        self.assertEqual(asked(), set())
        run(f"UPDATE content SET path = '/{self.key}'")
        self.assertTrue(usbsongs.save(dict(self.job, base=had, want={"hot:A": PAD}))["ok"])
        self.assertEqual(asked(), set())  # (a song outside The Crate's folder: no name of ours)
        run("UPDATE content SET path = :p")
        self.assertEqual(asked(), {rel})
        self.assertEqual(asked(os.path.join(self.d, "nowhere")), set())  # (the USB is out)
        run("DELETE FROM cue")
        self.assertEqual(asked(), {rel})  # (still in the analysis files)
        dat = self.read()[0]
        for part in ("DAT", "EXT"):
            with open(dat[:-3] + part, "r+b") as f:
                f.truncate(60)
        self.assertEqual(asked(), {rel})
        os.remove(dat), os.remove(dat[:-3] + "EXT")
        self.assertEqual(asked(), set())
        with open(cues.usb_db(self.usb), "wb") as f:
            f.write(b"no library" * 100)
        with self.assertRaises(Exception):
            asked()

    def test_rekordbox_open_waits_then_follows(self):
        before = open(cues.usb_db(self.usb), "rb").read()
        self.open.add("rekordbox")
        res = usbsongs.save(dict(self.job, base={}, want={"hot:A": PAD}))
        self.assertEqual(res["places"], {"usbdb": "rekordbox is open"})
        self.assertEqual(open(cues.usb_db(self.usb), "rb").read(), before)
        self.assertTrue(usbedit.waiting(self.dir))
        self.open.clear()
        usbsongs.flush(dict(self.job))
        self.assertEqual(self.read()[2][0][2], "Drop")
        self.assertEqual(usbsongs.load_edits(self.dir), {})

    def test_closing_the_library_shuts_its_connection(self):
        # pyrekordbox leaves the sqlite connection to the garbage collector, whose late close could fold the -wal
        # into a library a failed write had just put back: rekordbox_usb.opened shuts it at close
        import gc
        from sqlalchemy import text
        db = cues.usb_db(self.usb)
        gc.disable()
        try:
            lib = rekordbox_usb.opened(db)
            lib.session.execute(text("UPDATE content SET bpmx100 = 12000"))
            lib.session.commit()
            lib.close()
            self.assertFalse(os.path.exists(db + "-wal"))  # the last connection's close folds it in, at once
            lib.close()  # a second close is harmless
        finally:
            gc.enable()

    def test_a_failed_write_puts_the_library_back_with_a_full_backups_folder(self):
        # 20 newer copies already on the Mac and a library last changed yesterday: the copy just made used to be
        # pruned at once, and the failed write then removed the USB's library
        db = cues.usb_db(self.usb)
        old = time.time() - 86400
        os.utime(db, (old, old))
        bk = self.job["backups"]
        os.makedirs(bk, exist_ok=True)
        for i in range(20):
            p = os.path.join(bk, f"rekordbox-usb-{usbsongs.stick(self.usb)}-20260101-1200{i:02d}.db")
            open(p, "wb").write(b"x")
            os.utime(p, (time.time() + 600, time.time() + 600))
        was = open(db, "rb").read()
        with mock.patch.object(cues, "usbdb_write", side_effect=RuntimeError("boom")):
            res = usbsongs.save(dict(self.job, base={}, want={"hot:A": PAD}))
        self.assertFalse(res["ok"]); self.assertIn("boom", res["error"])
        self.assertEqual(open(db, "rb").read(), was)

    def test_a_failed_write_puts_everything_back(self):
        dat = self.read()[0]
        was = {p: open(dat[:-3] + p, "rb").read() for p in ("DAT", "EXT")}
        db = open(cues.usb_db(self.usb), "rb").read()
        with mock.patch.object(cues, "usbdb_write", side_effect=RuntimeError("boom")):
            res = usbsongs.save(dict(self.job, base={}, want={"hot:A": PAD}))
        self.assertFalse(res["ok"])
        self.assertIn("boom", res["error"])
        self.assertEqual({p: open(dat[:-3] + p, "rb").read() for p in ("DAT", "EXT")}, was)
        self.assertEqual(open(cues.usb_db(self.usb), "rb").read(), db)
        self.assertEqual(usbsongs.load_edits(self.dir), {})  # (a problem is said, not kept to retry for ever)


class Page(unittest.TestCase):
    def test_paths_and_the_stick(self):
        with tempfile.TemporaryDirectory() as d:
            vol = os.path.join(d, "Volumes")
            os.makedirs(os.path.join(vol, "LEXAR", "Contents"))
            wav(os.path.join(vol, "LEXAR", "Contents", "x.wav"))
            with open(os.path.join(d, "usb.txt"), "w") as f:
                f.write("LEXAR\n")
            with mock.patch.dict(os.environ, {"VOLUMES": vol}):
                self.assertEqual(usbedit.stick(d), os.path.join(vol, "LEXAR"))
                self.assertTrue(usbedit.path(d, "usb:Contents/x.wav").endswith("LEXAR/Contents/x.wav"))
                self.assertEqual(usbedit.path(d, "usb:../usb.txt"), "")
                self.assertEqual(usbedit.path(d, "Contents/x.wav"), "")  # (a Mac song isn't a USB one)
                for bad in ("../x", ".hidden", "a/b"):  # (your main USB is known by its id: a name leads nowhere)
                    with open(os.path.join(d, "usb.txt"), "w") as f:
                        f.write(bad)
                    self.assertEqual(usbedit.stick(d), os.path.join(vol, "LEXAR"))
                usbroles.save(d, {"sticks": {}})  # (no Main known: none by a name alone)
                self.assertEqual(usbedit.stick(d), "")
                with open(os.path.join(d, "usb.txt"), "w") as f:
                    f.write("LEXAR")
                self.assertEqual(usbedit.grid(d, {"file": "usb:Contents/x.wav", "undo": True}),
                                 "Undo and Reset work on your Mac's songs; on a USB song, set the grid again.")

    def test_keyed(self):
        pads = [None] * 8
        pads[0] = {"ms": 1500, "name": "Drop", "code": 0}
        got = usbedit.keyed(pads, [{"s": 9.0}], 0.0)
        self.assertEqual(got["hot:A"]["ms"], 1500)
        self.assertEqual([k for k in got if k.startswith("mem:")], ["mem:9000"])
        self.assertIsNone(usbedit.keyed([None] * 7, [], 0.0))
        self.assertEqual(usbedit.mine("usb:x"), True)
        self.assertEqual(usbedit.mine("x"), False)


class Deck(Stick):
    """What the data-loss review asked for: an edit made on a deck is never lost to an older one from the page, and a
    waiting edit reaches only the stick and the file it was made for."""
    def deck_sets(self, change, when):
        """A cue set on a deck (Engine DJ's library), at time when."""
        s = usbsongs.Song(dict(self.job, key=KEY))
        h = s.places["engine"]
        qc, _, _ = cues.engine_apply(h["qc"], h["lp"], h["rate"], change, h["off"])
        s.close()
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 1", (qc,))
        con.execute("UPDATE Track SET lastEditTime = ? WHERE id = 1", (when,))
        con.commit()
        con.close()

    def names(self):
        return [p and p[0] for p in engine_pads(self.rows(1)[0][4])[:3]]

    def test_a_cue_set_on_a_deck_after_the_page_read_the_song_stays(self):
        loaded = time.time() - 60
        self.deck_sets({"hot:B": {"ms": 4000, "name": "Deck"}}, time.time() - 30)
        res = self.save(base={}, want={"hot:A": PAD}, loaded=loaded)  # (the page never saw pad B)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.names(), ["Drop", "Deck", None])

    def test_a_waiting_edit_never_overwrites_a_pad_set_on_the_deck_since(self):
        self.open.add("engine")
        self.save(base={}, want={"hot:A": PAD, "hot:C": dict(PAD, ms=6000, name="Mine")})
        self.deck_sets({"hot:A": {"ms": 2500, "name": "Deck"}}, time.time() + 5)  # (on the deck, after your Save)
        self.open.clear()
        self.assertEqual(usbsongs.flush(dict(self.job))["done"][KEY], {"engine": "ok"})
        self.assertEqual(self.names(), ["Deck", None, "Mine"])  # (its pad A stays; your C, which it left, goes in)

    def test_a_grid_set_on_a_deck_after_your_save_stays(self):
        class S:
            places = {"engine": {"time": 200.0, "grid": (126.0, 10.0)}, "serato": {"time": 50.0, "grid": (120.0, 0)}}
        g, gbase = [124.0, 0.0], (120.0, 0.0)
        self.assertIsNone(usbsongs.grid_for(S, "engine", g, gbase, saved=100.0))  # (moved there since)
        self.assertEqual(usbsongs.grid_for(S, "serato", g, gbase, saved=100.0), g)
        self.assertEqual(usbsongs.grid_for(S, "engine", g, gbase, saved=None), g)  # (a Save from the page)
        S.places["engine"]["grid"] = (120.0, 500.0)  # (later, but the same beats as when you saved)
        self.assertEqual(usbsongs.grid_for(S, "engine", g, gbase, saved=100.0), g)

    def test_a_place_that_keeps_failing_stays_waiting_then_is_let_go_said(self):
        self.open.add("engine")
        self.save(base={}, want={"hot:A": PAD})
        self.open.clear()

        def broken(*a):
            raise RuntimeError("disk full")
        writers = tuple((p, broken if p == "engine" else f) for p, f in usbsongs.WRITERS)
        with mock.patch.object(usbsongs, "WRITERS", writers):
            got = usbsongs.flush(dict(self.job))
            self.assertIn("disk full", got["problems"][KEY]["engine"])
            kept = usbsongs.load_edits(self.dir)[usbsongs.qkey(self.usb, KEY)]
            self.assertEqual((kept["places"], kept["tries"]), (["engine"], {"engine": 1}))
            self.assertTrue(any("couldn't be written into Engine DJ" in n for n in self.song()["notes"]))
            for _ in range(usbsongs.TRIES - 1):
                got = usbsongs.flush(dict(self.job))
        self.assertIn("let go", got["problems"][KEY]["engine"])
        self.assertEqual(usbsongs.load_edits(self.dir), {})

    def test_a_flush_problem_reaches_dj_log(self):
        logged = []
        with mock.patch.object(usbedit, "stick", lambda d: self.usb), \
                mock.patch.object(usbedit, "waiting", lambda d: True), \
                mock.patch.object(usbedit, "run", lambda *a, **k: {"done": {}, "problems": {
                    KEY: {"engine": "disk full"}}}), \
                mock.patch.object(usbedit.dj, "log", lambda d, t: logged.append(t)):
            usbedit.flush(self.dir, now=True)
        self.assertEqual(logged, ['USB CUES PROBLEM: "x.wav": Engine DJ: disk full'])

    def test_another_stick_with_the_same_name_is_not_written(self):
        self.open.add("engine")
        self.save(base={}, want={"hot:A": PAD})
        self.open.clear()
        with mock.patch.object(usbsongs, "ident", lambda usb: "id:another"):
            self.assertEqual(usbsongs.flush(dict(self.job))["done"], {})
        self.assertEqual(self.names()[0], None)
        self.assertTrue(usbsongs.load_edits(self.dir))  # (kept for its own stick)
        self.assertEqual(usbsongs.flush(dict(self.job))["done"][KEY], {"engine": "ok"})

    def test_a_waiting_edit_for_a_file_that_changed_is_let_go(self):
        self.open.add("engine")
        self.save(base={}, want={"hot:A": PAD})
        self.open.clear()
        with open(os.path.join(self.usb, KEY), "ab") as f:
            f.write(b"\0" * 10)  # (another file under that name now)
        got = usbsongs.flush(dict(self.job))
        self.assertIn("changed", got["problems"][KEY]["*"])
        self.assertEqual(usbsongs.load_edits(self.dir), {})
        self.assertEqual(self.names()[0], None)

    def test_serato_written_whole_its_time_moves_on(self):
        path = os.path.join(self.usb, KEY)
        st = os.stat(path)
        self.save(base={}, want={"hot:A": PAD})
        now = os.stat(path)
        self.assertEqual(now.st_size, st.st_size)
        self.assertNotEqual(now.st_mtime_ns, st.st_mtime_ns)  # (so the backups see it changed)
        self.assertEqual([f for f in os.listdir(os.path.dirname(path)) if f.startswith(".")], [])

    def test_serato_failing_halfway_leaves_the_file_as_it_was(self):
        path = os.path.join(self.usb, KEY)
        was = open(path, "rb").read()

        def half(p, *a, **k):
            with open(p, "r+b") as f:
                f.seek(100)
                f.write(b"broken")
            raise OSError("pulled out")
        with mock.patch.object(serato, "add_cues", half):
            res = self.save(base={}, want={"hot:A": PAD})
        self.assertIn("pulled out", res["places"]["serato"])
        self.assertEqual(open(path, "rb").read(), was)
        self.assertEqual([f for f in os.listdir(os.path.dirname(path)) if f.startswith(".")], [])

    def test_only_songs_the_picker_lists_can_be_written(self):
        ok = usbsongs.key_ok
        self.assertTrue(ok(self.usb, KEY))
        crate = place.folder(self.usb)
        for rel, data in ((os.path.join(crate, "c.wav"), b"x"), ("Contents/.hid/h.wav", b"x"),
                          ("Contents/A/._x.wav", b"\0\5\26\7"), ("Contents/notes.txt", b"hi"),
                          ("PIONEER/p.wav", b"x")):
            p = os.path.join(self.usb, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        os.symlink(os.path.join(self.usb, "Contents/notes.txt"), os.path.join(self.usb, "Contents/link.wav"))
        os.symlink(os.path.join(self.usb, "PIONEER/p.wav"), os.path.join(self.usb, "Contents/lib.wav"))
        os.symlink(os.path.join(crate, "c.wav"), os.path.join(self.usb, "Contents/crate.wav"))
        for bad in (os.path.relpath(os.path.join(crate, "c.wav"), self.usb), "Contents/.hid/h.wav",
                    "Contents/A/._x.wav", "Contents/notes.txt", "PIONEER/p.wav", "Contents/link.wav",
                    "Contents/lib.wav", "Contents/crate.wav"):
            self.assertIsNone(ok(self.usb, bad), bad)
        self.assertNotIn("Contents/A/._x.wav", usbsongs.walk(self.usb))

    def test_an_analysis_path_outside_pioneer_is_never_used(self):
        at = usbsongs.anlz_at
        good = "/PIONEER/USBANLZ/P01/0001/ANLZ0000.DAT"
        self.assertEqual(at(self.usb, good), self.usb + good)
        for bad in ("/Contents/A/x.wav", "/PIONEER/../Contents/A/x.DAT", "/PIONEER/USBANLZ/a.EXT", "", "x.DAT",
                    "/../../etc/x.DAT"):
            self.assertEqual(at(self.usb, bad), "", bad)
        os.makedirs(os.path.join(self.usb, "PIONEER"))
        os.symlink(os.path.join(self.usb, "Contents"), os.path.join(self.usb, "PIONEER", "out"))
        self.assertEqual(at(self.usb, "/PIONEER/out/A/x.DAT"), "")

    def test_save_refused_when_the_song_could_not_be_read(self):
        calls, said = [], [{"ok": False, "error": "The USB took too long to answer."}]

        def run(d, cmd, job, timeout=120):
            calls.append(cmd)
            return said[0] if cmd == "song" else {"ok": True}
        body = {"file": "usb:" + KEY, "pads": [PAD] + [None] * 7, "mem": [], "base": [None] * 8, "baseMem": []}
        gbody = {"file": "usb:" + KEY, "bpm": 120, "t0": 0, "b0": 0}
        with mock.patch.object(usbedit, "stick", lambda d: self.usb), mock.patch.object(usbedit, "run", run):
            self.assertEqual(usbedit.save(self.dir, body), "The USB took too long to answer.")
            self.assertEqual(usbedit.grid(self.dir, gbody), "The USB took too long to answer.")
            said[0] = {"cues": {}}  # (its start not read: every cue would land off)
            self.assertIn("Load it again", usbedit.save(self.dir, body))
            self.assertIn("Load it again", usbedit.grid(self.dir, gbody))
        self.assertNotIn("save", calls)

    def test_the_page_says_when_it_read_the_song_and_save_passes_it_on(self):
        jobs = []

        def run(d, cmd, job, timeout=120):
            jobs.append((cmd, job))
            return {"cues": {}, "lead": 0.0, "grid": None, "notes": [], "places": ["engine"]} if cmd == "song" \
                else {"ok": True}
        with mock.patch.object(usbedit, "stick", lambda d: self.usb), mock.patch.object(usbedit, "run", run):
            t = time.time()
            got = usbedit.cues(self.dir, "usb:" + KEY)
            self.assertTrue(t <= got["loaded"] <= time.time())
            usbedit.save(self.dir, {"file": "usb:" + KEY, "pads": [PAD] + [None] * 7, "mem": [],
                                    "base": [None] * 8, "baseMem": [], "loaded": got["loaded"]})
        self.assertEqual(jobs[-1][0], "save")
        self.assertEqual(jobs[-1][1]["loaded"], got["loaded"])

class Halfway(unittest.TestCase):
    def test_a_save_past_its_time_is_left_to_finish(self):
        with tempfile.TemporaryDirectory() as d:
            done = os.path.join(d, "done")
            py = os.path.join(d, "py")
            with open(py, "w") as f:
                f.write(f"#!/bin/sh\ncat > /dev/null\nsleep 1\ntouch '{done}'\necho '{{\"ok\": true}}'\n")
            os.chmod(py, 0o755)
            with mock.patch.object(usbedit.dj, "PY", py):
                got = usbedit.run(d, "save", {}, timeout=0.2)
                self.assertIn("still being written", got["error"])
                for _ in range(50):
                    if os.path.exists(done):
                        break
                    time.sleep(0.1)
                self.assertTrue(os.path.exists(done))  # (never stopped halfway)
                self.assertEqual(usbedit.run(d, "song", {}, timeout=0.2)["error"], "The USB took too long to answer.")


if __name__ == "__main__":
    unittest.main()
