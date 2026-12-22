"""Cues and grids set on the decks while streaming SoundCloud (streamcues.py): read from every Engine DJ library
found and never written there, brought to the same song in your library only when it surely is that song, lined up
with your file, and your own cues and grid never replaced without asking. Also: the decks' every-minute write
(engine.write) keeps the streamed songs' rows it didn't make.

    python3 -m unittest test_streamcues

Temp folders only: drives come in through VOLUMES (never /Volumes), Engine DJ's Mac library is a temp folder, and
the stream, its line-up and the length check (afinfo) are replaced."""
import hashlib, json, os, shutil, sqlite3, struct, sys, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import cueedit, cues, engine, gridedit, health, streamcues  # noqa: E402
import test_handmade as th  # noqa: E402  (its Engine library's tables; no test of its own runs from here)

RATE = 44100.0
URL = "https://soundcloud.com/aevonmusic/blue-remix"
URL2 = "https://soundcloud.com/someone/other-song"


def track_data(rate=RATE, secs=191):
    return engine.pack(struct.pack(">dq", rate, int(secs * rate)) + bytes(60))


def grid(bpm, down, rate=RATE):
    spb = 60 * rate / bpm
    p1 = down * rate - 4 * spb
    return struct.pack(">q", 2) + struct.pack("<dqii", p1, -4, 400, 0) + struct.pack("<dqii", p1 + 404 * spb, 400, 0, 0)


def beat_data(played, analysed=None, rate=RATE, secs=191):
    """analysed: the deck's own grid; played: the one it plays (a grid moved on a deck when they differ)."""
    a = grid(*(analysed or played), rate=rate)
    return engine.pack(struct.pack(">ddB", rate, secs * rate, 1) + a + grid(*played, rate=rate) + bytes(9))


def quick(pads, rate=RATE):
    """pads: {letter: (seconds, name, "#rrggbb")}."""
    rows = [["", -1.0, bytes(4)] for _ in range(8)]
    for k, (s, name, color) in pads.items():
        rows["ABCDEFGH".index(k)] = [name, s * rate, b"\xff" + bytes.fromhex(color[1:])]
    return cues.quick_build(rows, cues.EMPTY_TAIL)


def loops(spans=(), rate=RATE):
    rows = [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(8)]
    for i, (s, e) in enumerate(spans):
        rows[i] = ["Loop", s * rate, e * rate, 1, 1, b"\xff\x00\x80\xff"]
    return cues.loops_build(rows)


def _journal_of(old):
    """A hot rollback journal that puts back the whole of an older copy of a database (SQLite's file format, 2.4)."""
    page = struct.unpack(">H", old[16:18])[0] or 65536
    pages = len(old) // page
    head = (bytes.fromhex("d9d505f920a163d7") + struct.pack(">IIIII", pages, 7, pages, 512, page)).ljust(512, b"\0")
    out = bytearray(head)
    for n in range(pages):
        data = old[n * page:(n + 1) * page]
        check = 7
        for i in range(page - 200, 0, -200):
            check += data[i]
        out += struct.pack(">I", n + 1) + data + struct.pack(">I", check & 0xFFFFFFFF)
    return bytes(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="crate-stream-")
        self.dir = os.path.join(self.tmp, "app")
        self.src = os.path.join(self.tmp, "music")
        self.vols = os.path.join(self.tmp, "Volumes")
        for p in (self.dir, self.src, self.vols):
            os.makedirs(p)
        for p in (mock.patch.dict(os.environ, {"VOLUMES": self.vols}),
                  mock.patch.object(streamcues, "DESKTOP", os.path.join(self.tmp, "Engine Library")),
                  mock.patch.object(streamcues, "_look_later", lambda d, ids: self.asked.extend(ids)),
                  mock.patch.object(health, "secs", lambda p: self.lengths.get(p))):
            p.start()
            self.addCleanup(p.stop)
        self.asked, self.lengths = [], {}
        for cache in (streamcues._seen, streamcues._finder, streamcues._lengths, streamcues._run, streamcues._looking):
            cache.clear()

    def tearDown(self):
        to = os.path.expanduser("~/.Trash")  # (temp folders only: moved to the Trash, never deleted)
        if os.path.isdir(self.tmp):
            shutil.move(self.tmp, os.path.join(to, os.path.basename(self.tmp) + f"-{time.time_ns()}"))

    def library(self, at):
        """An Engine DJ library at the given drive folder (or Engine DJ's Mac folder): its m.db."""
        db = os.path.join(at, "Engine Library", "Database2", "m.db") if not at.endswith("Engine Library") else \
            os.path.join(at, "Database2", "m.db")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db)
        con.executescript(th.ENGINE)
        con.commit()
        con.close()
        return db

    def streamed(self, db, sid, pads=None, spans=(), played=(120.0, 0.5), analysed=(120.0, 0.5), secs=191,
                 edited=1_794_821_448, title="Blue (AEVON Remix)", artist="David Guetta x Bebe Rexha"):
        """A SoundCloud song the decks streamed, as Engine OS keeps it (its own copy's path in the deck's cache)."""
        con = sqlite3.connect(db)
        cur = con.execute(
            "INSERT INTO Track (path, filename, title, artist, length, fileType, streamingSource, uri, isAnalyzed, "
            "lastEditTime, streamingFlags) VALUES (?, ?, ?, ?, ?, 'HIGHHLS.m4a', 'SoundCloud', ?, 1, ?, 1)",
            (f"../../../data/downloads/SoundCloud/{hashlib.sha1(sid.encode()).hexdigest()}.HIGHHLS.m4a",
             f"{title}.HIGHHLS.m4a", title, artist, secs, streamcues.URI + sid, edited))
        con.execute("INSERT INTO PerformanceData (trackId, trackData, beatData, quickCues, loops) VALUES (?, ?, ?, ?, ?)",
                    (cur.lastrowid, track_data(secs=secs), beat_data(played, analysed, secs=secs), quick(pads or {}),
                     loops(spans)))
        con.commit()
        con.close()
        return cur.lastrowid

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def song(self, rel, secs=191.0):
        """A song in the music folder (and the sync's list of songs)."""
        p = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(self.dir, "safety-ok.tsv"), "a") as f:
            f.write(f"{rel}\t1\t1\t1\n")
        self.lengths[p] = secs
        return p

    def listed(self, sid, url, uploader, title):
        """The track on one of your SoundCloud playlists, as the sync read it (.listing), and got (archive.txt)."""
        with open(os.path.join(self.dir, ".listing"), "a") as f:
            f.write(json.dumps({"id": int(sid), "webpage_url": url, "title": title, "uploader": uploader}) + "\n")
        with open(os.path.join(self.dir, "archive.txt"), "a") as f:
            f.write(f"soundcloud {sid}\n")

    def json(self, name):
        try:
            with open(os.path.join(self.dir, name)) as f:
                return json.load(f)
        except OSError:
            return {}


class Reading(Base):
    def test_streamed_songs_with_something_set_and_nothing_else(self):
        db = self.library(os.path.join(self.vols, "LEXAR"))
        self.streamed(db, "691940995", pads={"A": (10.0, "Drop", "#ff0000")}, spans=[(20.0, 24.0)],
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.streamed(db, "111", pads={})  # (played, nothing set: the grid as the deck analysed it)
        con = sqlite3.connect(db)
        con.execute("INSERT INTO Track (path, filename, title, uri) VALUES ('../SoundCloud Sync/a.mp3', 'a.mp3', 'a', NULL)")
        con.execute("INSERT INTO PerformanceData (trackId, trackData, quickCues) VALUES (?, ?, ?)",
                    (con.execute("SELECT max(id) FROM Track").fetchone()[0], track_data(), quick({"A": (1.0, "", "#ff0000")})))
        con.commit()
        con.close()
        got = streamcues.scan()
        self.assertEqual(sorted(got), ["691940995"])
        row = got["691940995"]
        self.assertEqual(row["cues"]["hot:A"]["ms"], 10000)
        self.assertEqual(row["cues"]["hot:A"]["name"], "Drop")
        self.assertEqual((row["cues"]["mem:20000"]["ms"], row["cues"]["mem:20000"]["end"]), (20000, 24000))
        self.assertAlmostEqual(row["grid"][0], 124.0, places=3)
        self.assertAlmostEqual(row["grid"][1], 0.75, places=4)
        self.assertEqual((row["secs"], row["drive"]), (191.0, "LEXAR"))

    def test_grid_only_when_moved_on_a_deck(self):
        db = self.library(os.path.join(self.vols, "LEXAR"))
        self.streamed(db, "5", pads={"B": (3.0, "", "#00ff00")})
        self.assertIsNone(streamcues.scan()["5"]["grid"])

    def test_every_library_the_newest_edit_wins(self):
        usb = self.library(os.path.join(self.vols, "SD"))
        mac = self.library(streamcues.DESKTOP)
        self.streamed(usb, "9", pads={"A": (5.0, "", "#ff0000")}, edited=100)
        self.streamed(mac, "9", pads={"A": (7.0, "", "#ff0000")}, edited=200)
        got = streamcues.scan()["9"]
        self.assertEqual((got["cues"]["hot:A"]["ms"], got["drive"]), (7000, "Engine DJ"))

    def test_never_written(self):
        db = self.library(os.path.join(self.vols, "LEXAR"))
        self.streamed(db, "9", pads={"A": (5.0, "", "#ff0000")})
        def body():
            with open(db, "rb") as f:
                return f.read()
        before = body()
        streamcues.scan()
        self.assertEqual(body(), before)
        self.assertFalse(os.path.exists(db + "-journal") or os.path.exists(db + "-wal"))

    def test_a_library_in_wal_mode_gets_nothing_made_beside_it(self):
        db = self.library(os.path.join(self.vols, "LEXAR"))
        con = sqlite3.connect(db)
        con.execute("PRAGMA journal_mode=WAL")
        con.close()
        self.streamed(db, "9", pads={"A": (5.0, "", "#ff0000")})
        folder = sorted(os.listdir(os.path.dirname(db)))
        self.assertEqual(sorted(streamcues.scan()), ["9"])
        self.assertEqual(sorted(os.listdir(os.path.dirname(db))), folder)  # (no -wal or -shm made by reading it)
        writer = sqlite3.connect(db)  # (Engine DJ with it open: its newest changes still in the -wal)
        try:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("SELECT 1 FROM Track").fetchall()
            self.streamed(db, "10", pads={"B": (6.0, "", "#00ff00")})
            folder = sorted(os.listdir(os.path.dirname(db)))
            with open(db, "rb") as f:
                before = f.read()
            self.assertEqual(sorted(streamcues.scan()), ["10", "9"])  # (read again: its -wal changed)
            self.assertEqual(sorted(os.listdir(os.path.dirname(db))), folder)
            with open(db, "rb") as f:
                self.assertEqual(f.read(), before)
        finally:
            writer.close()

    def test_a_write_cut_off_is_read_as_before_it(self):
        db = self.library(os.path.join(self.vols, "LEXAR"))
        self.streamed(db, "9", pads={"A": (5.0, "", "#ff0000")})
        with open(db, "rb") as f:
            before = f.read()
        self.streamed(db, "10", pads={"B": (6.0, "", "#00ff00")})
        with open(db + "-journal", "wb") as f:  # (the drive pulled mid-write: the old pages still in its journal)
            f.write(_journal_of(before))
        self.assertEqual(sorted(streamcues.scan()), ["9"])
        self.assertTrue(os.path.getsize(db + "-journal") > 0)  # (left as it was, for Engine DJ to roll back)

    def test_a_library_it_cant_read_is_skipped(self):
        bad = os.path.join(self.vols, "BROKEN", "Engine Library", "Database2", "m.db")
        os.makedirs(os.path.dirname(bad))
        with open(bad, "wb") as f:
            f.write(b"not a database" * 100)
        good = self.library(os.path.join(self.vols, "LEXAR"))
        self.streamed(good, "9", pads={"A": (5.0, "", "#ff0000")})
        self.assertEqual(sorted(streamcues.scan()), ["9"])


class Matching(Base):
    def setUp(self):
        super().setUp()
        self.db = self.library(os.path.join(self.vols, "LEXAR"))

    def test_your_song_by_its_link(self):
        self.song("Aevon - Blue (AEVON Remix).m4a", 191.5)
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], got["same"], got["held"], got["unsure"]), (1, [], [], 0))

    def test_by_the_file_got_for_its_link(self):
        p = self.song("Some other name.m4a")
        self.write("soulseek.tsv", f"{URL}\tx\t{p}\n")
        with open(os.path.join(self.dir, ".listing"), "w") as f:
            f.write(json.dumps({"id": 691940995, "webpage_url": URL, "title": "Blue", "uploader": "Aevon"}) + "\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(streamcues.offer(self.dir, self.src)["n"], 1)

    def test_never_by_name_alone(self):
        self.song("Aevon - Blue (AEVON Remix).m4a")
        with open(os.path.join(self.dir, ".listing"), "w") as f:  # (on a playlist, but never got from SoundCloud)
            f.write(json.dumps({"id": 691940995, "webpage_url": URL, "title": "Blue (AEVON Remix)", "uploader": "Aevon"}) + "\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_not_in_your_library(self):
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_a_few_seconds_apart_asks_same_song(self):
        self.song("Aevon - Blue (AEVON Remix).m4a", 197.0)
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], [s["id"] for s in got["same"]]), (0, ["691940995"]))
        self.assertIsNone(streamcues.answer(self.dir, self.src, "691940995", same=True))
        self.assertEqual(streamcues.offer(self.dir, self.src)["n"], 1)
        self.assertEqual(streamcues.answer(self.dir, self.src, "691940995", same=False),
                         "That question has already been answered.")

    def test_not_the_same_song_is_never_asked_again(self):
        self.song("Aevon - Blue (AEVON Remix).m4a", 197.0)
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        streamcues.answer(self.dir, self.src, "691940995", same=False)
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_another_version_is_left_out(self):
        self.song("Aevon - Blue (AEVON Remix).m4a", 230.0)
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_a_song_not_on_your_playlists_is_looked_up(self):
        self.song("Aevon - Blue (AEVON Remix).m4a")
        self.write("archive.txt", "soundcloud 691940995\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertIsNone(streamcues.offer(self.dir, self.src))
        self.assertEqual(self.asked, ["691940995"])
        said = mock.Mock(stdout=f"{URL}?si=x\tAevon\tBlue (AEVON Remix)\n")
        with mock.patch.object(streamcues, "_tool", return_value="/bin/yt-dlp"), \
                mock.patch.object(streamcues.subprocess, "run", return_value=said) as run:
            streamcues.look_up(self.dir, ["691940995"])
        self.assertIn("https://api.soundcloud.com/tracks/691940995", run.call_args[0][0])
        self.assertEqual(self.json(streamcues.FILE)["links"]["691940995"]["url"], URL)
        self.assertEqual(streamcues.offer(self.dir, self.src)["n"], 1)

    def test_a_lookup_that_failed_waits_a_day(self):
        self.write("archive.txt", "soundcloud 691940995\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        with mock.patch.object(streamcues, "_tool", return_value=""):
            streamcues.look_up(self.dir, ["691940995"])
        streamcues.offer(self.dir, self.src)
        self.assertEqual(self.asked, [])


class Bringing(Base):
    REL = "Aevon - Blue (AEVON Remix).m4a"
    ID = "691940995"

    def setUp(self):
        super().setUp()
        self.db = self.library(os.path.join(self.vols, "LEXAR"))
        self.path = self.song(self.REL)
        self.listed(self.ID, URL, "Aevon", "Blue (AEVON Remix)")
        self.copies, self.shift, self.follows = [], 0.25, []

    def get(self, dir, sid, into):
        os.makedirs(into, exist_ok=True)
        p = os.path.join(into, sid + ".m4a")
        with open(p, "wb") as f:
            f.write(b"stream")
        self.copies.append(p)
        return p

    def measure(self, copy, path):
        self.assertTrue(os.path.isfile(copy))
        self.assertEqual(path, self.path)
        return self.shift

    def bring(self, anyway=False):
        return streamcues.bring(self.dir, self.src, anyway=anyway, get=self.get, measure=self.measure,
                                follow=lambda rel, e: self.follows.append((rel, e["bpm"])))

    def mine(self, cues_now):
        """The song's cues as every library has them now (cues-state.json)."""
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {self.REL: {"truth": cues_now}}}, f)

    def waiting(self):
        return self.json("cue-edits.json").get(self.REL)

    def test_cues_and_grid_come_in_on_your_files_clock(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "Drop", "#ff0000")}, spans=[(20.0, 24.0)],
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.assertEqual(self.bring(), 1)
        e = self.waiting()
        self.assertEqual(e["base"], {})
        self.assertEqual(e["cues"]["hot:A"], {"ms": 10250, "name": "Drop", "color": "#ff0000"})
        self.assertEqual((e["cues"]["mem:20250"]["ms"], e["cues"]["mem:20250"]["end"]), (20250, 24250))
        g = gridedit.load(self.dir)[self.REL]
        self.assertEqual((g["bpm"], g["ms"]), gridedit.norm(124.0, 1000.0))
        self.assertEqual(self.follows, [(self.REL, 124.0)])
        self.assertFalse(any(os.path.exists(p) for p in self.copies))  # (the stream's copy is gone once measured)
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], got["last"]["n"]), (0, 1))

    def test_once_until_the_decks_change_it(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.assertEqual(self.bring(), 0)
        self.assertEqual(len(self.copies), 1)
        con = sqlite3.connect(self.db)  # (moved on a deck again: the deck's newer cue takes its pad, no asking)
        con.execute("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", (quick({"A": (12.0, "", "#ff0000")}), tid))
        con.execute("UPDATE Track SET lastEditTime=lastEditTime+1 WHERE id=?", (tid,))
        con.commit()
        con.close()
        self.mine(self.waiting()["cues"])  # (the run took the first one everywhere)
        self.assertEqual(streamcues.offer(self.dir, self.src)["n"], 1)
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    def test_your_own_cue_on_a_pad_is_asked_about(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}, "hot:C": {"ms": 30000}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00"),
                                              "C": (29.75, "", "#0000ff")})
        self.bring()
        e = self.waiting()
        self.assertEqual(e["cues"]["hot:A"], {"ms": 5000, "name": "Mine"})  # (yours: kept until you say)
        self.assertEqual(e["cues"]["hot:B"]["ms"], 40250)  # (an empty pad: in at once)
        self.assertEqual(e["cues"]["hot:C"], {"ms": 30000})  # (the same cue: left as it is)
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual([(h["id"], h["pads"], h["grid"]) for h in got["held"]], [(self.ID, ["A"], False)])
        self.assertIsNone(streamcues.answer(self.dir, self.src, self.ID, replace=True))
        e = self.waiting()
        self.assertEqual(e["cues"]["hot:A"]["ms"], 10250)
        self.assertEqual(e["base"]["hot:A"], {"ms": 5000, "name": "Mine"})  # (Undo puts yours back)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    def test_keep_mine(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        streamcues.answer(self.dir, self.src, self.ID, replace=False)
        self.assertIsNone(streamcues.offer(self.dir, self.src))
        self.assertEqual(self.bring(), 0)
        self.assertIsNone(self.waiting())

    def test_a_smart_cue_of_ours_isnt_yours_to_keep(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Drop"}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        with mock.patch.object(cues, "smart_ours", return_value={"hot:A": "p1"}), \
                mock.patch("smartedit.load", return_value={"songs": {self.REL: {"points": []}}}):
            self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    def test_a_loop_goes_beside_yours(self):
        self.mine({"mem:20250": {"ms": 20250, "end": 24250}, "mem:1000": {"ms": 1000}})
        self.streamed(self.db, self.ID, pads={}, spans=[(20.0, 24.0), (60.0, 62.0)])
        self.bring()
        e = self.waiting()
        self.assertEqual(sorted(e["cues"]), ["mem:1000", "mem:20250", "mem:60250"])

    def test_your_grid_is_asked_about(self):
        gridedit.put(self.dir, self.REL, 126.0, 300.0)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.bring()
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 126.0)
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)
        held = streamcues.offer(self.dir, self.src)["held"]
        self.assertEqual([(h["pads"], h["grid"]) for h in held], [([], True)])
        streamcues.answer(self.dir, self.src, self.ID, replace=True,
                          follow=lambda rel, e: self.follows.append((rel, e["bpm"])))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 124.0)
        self.assertEqual(self.follows, [(self.REL, 124.0)])

    def test_couldnt_line_up_asks_first(self):
        self.shift = None
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), 0)
        self.assertIsNone(self.waiting())
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], got["unsure"]), (0, 1))
        self.assertEqual(self.bring(anyway=True), 1)
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10000)  # (at your file's own start)
        self.assertEqual(streamcues.offer(self.dir, self.src)["unsure"], 0)

    def test_one_at_a_time(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        gate, seen = threading.Event(), []

        def slow(copy, path):
            gate.wait(5)
            return 0.0
        t = threading.Thread(target=lambda: seen.append(streamcues.bring(self.dir, self.src, get=self.get, measure=slow)))
        t.start()
        try:
            for _ in range(500):
                if streamcues._run.get("n"):
                    break
                time.sleep(0.01)
            self.assertEqual(streamcues.offer(self.dir, self.src)["run"], {"i": 0, "n": 1})
            self.assertIsNone(streamcues.bring(self.dir, self.src, get=self.get, measure=slow))
        finally:
            gate.set()
            t.join(5)
        self.assertEqual(seen, [1])
        self.assertFalse(streamcues.running())

    def test_hide_the_done_line(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.assertEqual(streamcues.offer(self.dir, self.src)["last"]["n"], 1)
        streamcues.answer(self.dir, self.src, "", hide=True)
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_an_older_copy_never_undoes_the_decks_newer_cue(self):
        mac = self.library(streamcues.DESKTOP)  # (the same song in Engine DJ on the Mac, from before)
        self.streamed(mac, self.ID, pads={"A": (10.0, "", "#ff0000")}, edited=1000)
        self.streamed(self.db, self.ID, pads={"A": (12.0, "", "#ff0000")}, edited=2000)
        self.assertEqual(self.bring(), 1)
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)
        shutil.move(os.path.join(self.vols, "LEXAR"), os.path.join(self.tmp, "unplugged"))
        self.mine(self.waiting()["cues"])
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], got["held"]), (0, []))
        self.assertEqual(self.bring(), 0)
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)

    def test_a_new_edit_on_a_deck_whose_clock_is_behind_still_comes_in(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, edited=2000)
        self.bring()
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", (quick({"A": (12.0, "", "#ff0000")}), tid))
        con.execute("UPDATE Track SET lastEditTime=1000 WHERE id=?", (tid,))
        con.commit()
        con.close()
        self.mine(self.waiting()["cues"])
        self.assertEqual(streamcues.offer(self.dir, self.src)["n"], 1)
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)

    def test_replace_puts_in_only_what_it_asked_about(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}, "hot:C": {"ms": 30000}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "C": (29.75, "", "#0000ff")},
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.bring()
        self.assertEqual([h["pads"] for h in streamcues.offer(self.dir, self.src)["held"]], [["A"]])
        import swap
        now = swap.cues_of(self.dir, self.REL)
        cueedit.queue(self.dir, self.REL, now, dict(now, **{"hot:C": {"ms": 35000}}))  # (then you move pad C)
        gridedit.put(self.dir, self.REL, 126.0, 500.0)  # (and set the grid in the Cue Editor)
        self.assertIsNone(streamcues.answer(self.dir, self.src, self.ID, replace=True))
        e = self.waiting()
        self.assertEqual((e["cues"]["hot:A"]["ms"], e["cues"]["hot:C"]["ms"]), (10250, 35000))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 126.0)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    def test_one_that_stopped_says_so_until_tried_again(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        streamcues.stopped(self.dir)  # (app.deck_cues_post, when a bring-in raised)
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["n"], got["stopped"]), (1, True))
        self.assertEqual(self.bring(), 1)
        self.assertFalse(streamcues.offer(self.dir, self.src)["stopped"])


class App(Base):
    """The page's side (app.py): the card in /api/dj, and /api/dj/deckcues."""
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app, "_deck_said", set())):
            p.start()
            self.addCleanup(p.stop)

    def test_an_unreadable_library_is_logged_once_and_the_page_goes_on(self):
        with mock.patch.object(streamcues, "offer", side_effect=sqlite3.DatabaseError("file is not a database")):
            for _ in range(3):
                self.assertIsNone(self.app.deck_cues())
        with open(os.path.join(self.dir, "dj.log")) as f:
            said = [l for l in f if "DECK CUES" in l]
        self.assertEqual(len(said), 1)
        self.assertNotIn("PROBLEM", said[0])  # (no banner: nothing on it to press)

    def test_answers_need_a_song_on_the_decks(self):
        self.assertEqual(self.app.deck_cues_post({"id": "../x", "same": True}), "That song isn't on your decks any more.")
        self.assertEqual(self.app.deck_cues_post({"id": "123"}), "bad request")

    def test_a_bring_in_that_raises_shows_try_again(self):
        self.streamed(self.library(os.path.join(self.vols, "LEXAR")), "691940995", pads={"A": (10.0, "", "#ff0000")})
        done = threading.Event()

        def boom(*a, **k):
            done.set()
            raise OSError("no room")
        with mock.patch.object(streamcues, "bring", boom):
            self.assertIsNone(self.app.deck_cues_post({"bring": True}))
            self.assertTrue(done.wait(5))
            for _ in range(500):
                if streamcues.load(self.dir).get("stopped"):
                    break
                time.sleep(0.01)
        self.assertTrue(streamcues.load(self.dir).get("stopped"))


class StreamRowsKept(th.Base):
    """The decks' every-minute write (engine.write) never drops or changes a streamed song's row it didn't make, nor
    its place in a playlist made on the decks."""

    def test_streamed_rows_stay(self):
        db = engine.db_path(self.usb)
        os.makedirs(os.path.dirname(db))
        con = sqlite3.connect(db)
        con.executescript(th.ENGINE)
        con.commit()
        con.close()
        Base.streamed(self, db, "1489613701", pads={"A": (10.0, "Drop", "#ff0000")}, spans=[(20.0, 24.0)],
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        con = sqlite3.connect(db)
        con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                    "isExplicitlyExported) VALUES ('Prime set', 0, 1, 0, 0, 1)")
        con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES ((SELECT id FROM Playlist WHERE title='Prime set'), 1, 'u-1', 0, 0)")
        con.commit()
        con.close()

        def rows():
            c = sqlite3.connect(db)
            try:
                return (c.execute("SELECT * FROM Track WHERE uri LIKE 'streaming://%'").fetchall(),
                        c.execute("SELECT p.* FROM PerformanceData p JOIN Track t ON t.id = p.trackId "
                                  "WHERE t.uri LIKE 'streaming://%'").fetchall(),
                        c.execute("SELECT e.listId, e.trackId FROM PlaylistEntity e JOIN Track t ON t.id = e.trackId "
                                  "WHERE t.uri LIKE 'streaming://%'").fetchall())
            finally:
                c.close()
        before = rows()
        songs = [th.song(r, "House") for r in ("a.mp3", "b.mp3")]
        for n, s in enumerate(songs, 1):
            self.put(s["rel"], n)
        backups = os.path.join(self.dir, "dj-backups")
        for _ in range(2):  # (made, then the next minute's run)
            engine.write(self.usb, songs, [("All songs", songs), ("House", songs)], backups)
        self.assertEqual(rows(), before)
        self.assertEqual(len(before[0]), 1)
        self.assertEqual(len(before[2]), 1)


if __name__ == "__main__":
    unittest.main()
