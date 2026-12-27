"""Cues and grids set on the decks while streaming SoundCloud (streamcues.py): read from every Engine DJ library
found and never written there, brought to the same song in your library by itself, only when it surely is that song,
lined up with your file; where you have another cue or grid of yours, the newest edit wins and the other is kept.
Also: the decks' every-minute write (engine.write) keeps the streamed songs' rows it didn't make.

    python3 -m unittest test_streamcues

Temp folders only: drives come in through VOLUMES (never /Volumes), Engine DJ's Mac library is a temp folder, and
the stream, its line-up and the length check (afinfo) are replaced."""
import hashlib, json, os, shutil, sqlite3, struct, sys, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import cueedit, cues, cuetimes, decklock, engine, gridedit, health, streamcues, swap  # noqa: E402
import test_handmade as th  # noqa: E402  (its Engine library's tables; no test of its own runs from here)

RATE = 44100.0
URL = "https://soundcloud.com/aevonmusic/blue-remix"
URL2 = "https://soundcloud.com/someone/other-song"
SET = 1_794_821_448  # when the deck's cues were set (streamed()'s default), and a day before and after
NAME = "David Guetta x Bebe Rexha - Blue (AEVON Remix)"
BEFORE, AFTER = SET - 86400, SET + 86400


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
        for cache in (cuetimes._read, streamcues._seen, streamcues._finder, streamcues._lengths, streamcues._run,
                      streamcues._looking):
            cache.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)  # (its own temp folder: nothing is left behind, in the Trash or anywhere)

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
                 edited=SET, title="Blue (AEVON Remix)", artist="David Guetta x Bebe Rexha"):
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

    def ready(self):
        """The songs that come in by themselves at the next look."""
        return [p["id"] for p in streamcues.plan(self.dir, self.src) if p["state"] == "ready"]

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
        self.assertEqual(self.ready(), ["691940995"])
        self.assertIsNone(streamcues.offer(self.dir, self.src))  # (nothing to press: it comes in by itself)

    def test_by_the_file_got_for_its_link(self):
        p = self.song("Some other name.m4a")
        self.write("soulseek.tsv", f"{URL}\tx\t{p}\n")
        with open(os.path.join(self.dir, ".listing"), "w") as f:
            f.write(json.dumps({"id": 691940995, "webpage_url": URL, "title": "Blue", "uploader": "Aevon"}) + "\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.ready(), ["691940995"])

    def test_never_by_name_alone(self):
        self.song("Aevon - Blue (AEVON Remix).m4a")
        with open(os.path.join(self.dir, ".listing"), "w") as f:  # (on a playlist, but never got from SoundCloud)
            f.write(json.dumps({"id": 691940995, "webpage_url": URL, "title": "Blue (AEVON Remix)", "uploader": "Aevon"}) + "\n")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(streamcues.plan(self.dir, self.src), [])

    def test_not_in_your_library(self):
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(streamcues.plan(self.dir, self.src), [])

    def test_a_few_seconds_apart_asks_same_song(self):
        self.song("Aevon - Blue (AEVON Remix).m4a", 197.0)
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")
        self.streamed(self.db, "691940995", pads={"A": (10.0, "", "#ff0000")})
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual(got["same"], [{"id": "691940995", "title": NAME, "file": "Aevon - Blue (AEVON Remix)"}])
        self.assertEqual(self.ready(), [])
        self.assertIsNone(streamcues.answer(self.dir, self.src, "691940995", same=True))
        self.assertEqual(self.ready(), ["691940995"])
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
        self.assertIn("--ignore-no-formats-error", run.call_args[0][0])  # (else a protected song's link isn't given)
        self.assertEqual(self.json(streamcues.FILE)["links"]["691940995"]["url"], URL)
        self.assertEqual(self.ready(), ["691940995"])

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
        self.assertIn(path, self.lengths)
        return self.shift

    def bring(self, **kw):
        """A look's bring-in: the names of the songs something went in for."""
        got = streamcues.bring(self.dir, self.src, get=self.get, measure=kw.pop("measure", self.measure),
                               follow=lambda rel, e: self.follows.append((rel, e["bpm"])), **kw)
        self.said = got
        return got["songs"]

    def mine(self, cues_now, libs=(), rel=None):
        """The song's cues as every library has them now (cues-state.json), libs: the ones it's in."""
        tracks = self.json("cues-state.json").get("tracks") or {}
        tracks[rel or self.REL] = {"truth": cues_now, **{p: cues_now for p in libs}}
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": tracks}, f)

    def ran(self):
        """The decks' run took the waiting edits everywhere (cues.py)."""
        for rel, e in self.json("cue-edits.json").items():
            self.mine(e["cues"], ("mac", "engine@LEXAR"), rel)
        with open(os.path.join(self.dir, "cue-edits.json"), "w") as f:
            f.write("{}")

    def set_mine(self, at, **pads):
        """Your own cues on these pads (A=5000), saved in the Cue Editor at that time and taken everywhere since."""
        now = swap.cues_of(self.dir, self.REL)
        with mock.patch.object(cueedit.time, "time", return_value=at):
            cueedit.queue(self.dir, self.REL, now, dict(now, **{f"hot:{k}": {"ms": ms, "name": "Mine"}
                                                               for k, ms in pads.items()}))
        self.ran()

    def on_the_deck(self, tid, pads, later=1):
        """Changed on the deck again."""
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", (quick(pads), tid))
        con.execute("UPDATE Track SET lastEditTime=lastEditTime+? WHERE id=?", (later, tid))
        con.commit()
        con.close()

    def runs(self, *runs):
        """The cue runs so far (cues-history.json): [(when, {place: (pad, the cue's ms before or None, and after)})]."""
        cue = lambda ms: None if ms is None else {"ms": ms}
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:
            json.dump([{"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), "changes": [
                {"rel": self.REL, "key": f"hot:{k}", "place": place, "old": cue(old), "new": cue(new)}
                for place, (k, old, new) in went.items()]} for at, went in runs], f)

    def deck_grid(self, tid, bpm, later=1):
        """The grid moved on the deck again."""
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET beatData=? WHERE trackId=?",
                    (beat_data((bpm, 0.75), (120.0, 0.5)), tid))
        con.execute("UPDATE Track SET lastEditTime=lastEditTime+? WHERE id=?", (later, tid))
        con.commit()
        con.close()

    def held(self):
        """What the page asks about: [(pads, grid)]."""
        return [(h["pads"], h["grid"]) for h in (streamcues.offer(self.dir, self.src) or {}).get("held") or []]

    def lost(self):
        """The cues kept in the history because a newer one won: [(pad, the one that lost, the one that stayed)]."""
        with open(os.path.join(self.dir, "cues-history.json")) as f:
            return [(c["key"], c["old"]["ms"], c["new"]["ms"]) for run in json.load(f) for c in run["changes"]
                    if c.get("lost")]

    def waiting(self):
        return self.json("cue-edits.json").get(self.REL)

    def test_cues_and_grid_come_in_on_your_files_clock(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "Drop", "#ff0000")}, spans=[(20.0, 24.0)],
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.assertEqual(self.bring(), [NAME])
        e = self.waiting()
        self.assertEqual(e["base"], {})
        self.assertEqual(e["cues"]["hot:A"], {"ms": 10250, "name": "Drop", "color": "#ff0000"})
        self.assertEqual((e["cues"]["mem:20250"]["ms"], e["cues"]["mem:20250"]["end"]), (20250, 24250))
        g = gridedit.load(self.dir)[self.REL]
        self.assertEqual((g["bpm"], g["ms"]), gridedit.norm(124.0, 1000.0))
        self.assertEqual(self.follows, [(self.REL, 124.0)])
        self.assertFalse(any(os.path.exists(p) for p in self.copies))  # (the stream's copy is gone once measured)
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((self.ready(), got["last"]), ([], {"songs": [NAME]}))

    def test_once_until_the_decks_change_it(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.ran()
        self.assertEqual(self.bring(), [])
        self.on_the_deck(tid, {"A": (12.0, "", "#ff0000")})  # (the deck's newer cue takes its pad, no asking)
        self.assertEqual(self.ready(), [self.ID])
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])
        self.assertEqual(len(self.copies), 1)  # (measured once: the same file, no stream needed again)

    def test_the_decks_newer_cue_wins_and_yours_is_kept(self):
        self.set_mine(BEFORE, A=5000, C=30000)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "C": (29.75, "", "#0000ff")})
        self.assertEqual(self.bring(), [NAME])
        e = self.waiting()
        self.assertEqual((e["cues"]["hot:A"]["ms"], e["cues"]["hot:C"]["ms"]), (10250, 30000))
        self.assertEqual(e["base"]["hot:A"]["ms"], 5000)  # (what the run's history keeps, for Undo)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    def test_your_newer_cue_wins_and_the_decks_is_kept(self):
        self.set_mine(AFTER, A=5000)
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:
            json.dump([{"time": f"2026-11-{day} 10:00:00", "changes": []} for day in (20, 21)], f)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")})
        self.assertEqual(self.bring(), [NAME])
        e = self.waiting()
        self.assertEqual((e["cues"]["hot:A"]["ms"], e["cues"]["hot:B"]["ms"]), (5000, 40250))
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])
        self.assertEqual(self.lost(), [("hot:A", 10250, 5000)])
        runs = self.json("cues-history.json")
        self.assertEqual([bool(r.get("deck")) for r in runs], [False, True, False])  # (the page's Undo: the run first)
        self.ran()
        self.assertEqual((self.bring(), len(self.lost())), ([], 1))  # (once)

    def test_undo_reaches_the_decks_cue_that_lost(self):
        self.set_mine(AFTER, A=5000)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), [])  # (nothing went in: no line about it)
        self.assertIsNone(streamcues.offer(self.dir, self.src))
        self.assertIsNone(self.waiting())
        mine = {"hot:A": cues.project("mac", "hot:A", {"ms": 5000, "name": "Mine"}, self.REL)}
        rekordbox = mock.Mock(kind="mac", writable=True, cues=lambda rel: mine if rel == self.REL else None,
                              have={self.REL: {"id": 1}}, mp3={})
        rekordbox.name = "mac"
        with mock.patch.object(cues, "gather", return_value=([rekordbox], [], None)), \
                mock.patch.dict(sys.modules, smartcues=mock.Mock(load=lambda dir: {"songs": {}})), \
                mock.patch.object(cues, "apply", return_value={}) as wrote:
            cues.undo(self.dir, self.src, "")
        self.assertEqual(wrote.call_args[0][2]["mac"][self.REL]["hot:A"]["ms"], 10250)

    def test_a_cue_taken_off_since_stays_off(self):
        self.set_mine(BEFORE, A=5000)
        with mock.patch.object(cueedit.time, "time", return_value=AFTER):
            cueedit.queue(self.dir, self.REL, swap.cues_of(self.dir, self.REL), {})
        self.ran()
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")})
        self.bring()
        self.assertEqual(sorted(self.waiting()["cues"]), ["hot:B"])

    def test_known_only_since_the_first_run_kept(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}}, ("mac", "engine@LEXAR"))
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": BEFORE}))
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})  # (nothing of yours since: yours is older)
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)

    def test_older_than_what_is_known_is_asked_about(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}}, ("mac", "engine@LEXAR"))
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": AFTER}))
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        got = streamcues.offer(self.dir, self.src)["held"]
        self.assertEqual(got, [{"id": self.ID, "title": NAME, "pads": ["A"], "grid": False}])

    def test_a_deck_whose_clock_isnt_set_asks(self):
        self.set_mine(BEFORE, A=5000)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, edited=int(time.time()) + 9_000_000)
        self.bring()
        self.assertEqual([h["pads"] for h in streamcues.offer(self.dir, self.src)["held"]], [["A"]])

    def test_a_question_goes_once_you_move_that_cue(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.assertEqual(len(streamcues.offer(self.dir, self.src)["held"]), 1)
        self.set_mine(time.time(), A=6000)
        self.assertEqual(self.bring(), [])
        self.assertIsNone(streamcues.offer(self.dir, self.src))
        self.assertEqual(self.lost(), [("hot:A", 10250, 6000)])

    def test_a_question_the_decks_win_later_goes_in_by_itself(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}}, ("mac", "engine@LEXAR"))
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": AFTER}))
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), [])
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": BEFORE}))
        self.assertEqual(self.bring(), [NAME])  # (named, so the decks' run starts and the done line says it)
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)
        offer = streamcues.offer(self.dir, self.src)
        self.assertFalse((offer or {}).get("held"))

    def test_a_song_with_an_edit_still_waiting_is_left_until_it_went(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        cueedit.queue(self.dir, self.REL, {}, {"hot:F": {"ms": 7000}})
        before = self.waiting()
        self.assertEqual(self.bring(), [])
        self.assertEqual((self.waiting(), self.copies), (before, []))
        self.assertFalse(streamcues.page(self.dir, self.src)[1])  # (the page doesn't start it over and over)
        self.ran()
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(sorted(self.waiting()["cues"]), ["hot:A", "hot:F"])

    def test_an_edit_made_while_it_is_lined_up_is_left_alone(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})

        def measure(copy, path):
            cueedit.queue(self.dir, self.REL, {}, {"hot:A": {"ms": 7000}})
            return 0.25
        self.assertEqual(self.bring(measure=measure), [])
        self.assertEqual(self.waiting()["cues"], {"hot:A": {"ms": 7000}})
        self.ran()
        self.assertEqual(self.bring(), [])  # (yours is the newest)
        self.assertEqual(self.lost(), [("hot:A", 10250, 7000)])

    def two(self):
        """A second streamed song of yours: (its id, its path)."""
        rel = "Other - Song.m4a"
        self.song(rel)
        self.listed("77", URL2, "Other", "Song")
        self.streamed(self.db, "77", pads={"B": (20.0, "", "#00ff00")}, title="Song", artist="Other")
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        return rel

    def test_stopped_in_the_middle_goes_on_with_the_rest(self):
        rel = self.two()
        self.assertEqual(self.bring(wait=lambda: bool(self.waiting())), [NAME])  # (a sync, once the first is in)
        self.assertTrue(self.said["left"])
        self.assertEqual(self.ready(), ["77"])
        self.assertEqual(self.bring(), ["Other - Song"])
        self.assertFalse(self.said["left"])
        self.assertEqual(self.json("cue-edits.json")[rel]["cues"]["hot:B"]["ms"], 20250)
        self.assertEqual(len(self.copies), 2)
        self.assertEqual(streamcues.offer(self.dir, self.src)["last"], {"songs": [NAME, "Other - Song"]})

    def test_a_run_writing_your_decks_is_never_joined(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        going, done = threading.Event(), threading.Event()

        def run():
            with decklock.held(os.path.join(self.dir, ".dj.lock"), exclusive=True, wait=5):
                going.set()
                done.wait(10)

        def measure(copy, path):  # (a run starts while the song is lined up)
            t.start()
            self.assertTrue(going.wait(5))
            return 0.25
        t = threading.Thread(target=run)
        try:
            self.assertEqual(self.bring(measure=measure), [])
            self.assertTrue(self.said["left"])
            self.assertIsNone(self.waiting())
        finally:
            done.set()
            t.join(10)
        streamcues._run.clear()  # (the app started again)
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)
        self.assertEqual(len(self.copies), 1)  # (lined up already: not got again)

    def test_one_that_fails_never_holds_up_the_others(self):
        self.two()

        def measure(copy, path):
            if path == self.path:
                raise OSError("no room")
            return 0.0
        self.assertEqual(self.bring(measure=measure), ["Other - Song"])
        self.assertIsInstance(self.said["error"], OSError)
        got = streamcues.offer(self.dir, self.src)
        self.assertEqual((got["stopped"], got["last"]), ([NAME], {"songs": ["Other - Song"]}))
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(streamcues.offer(self.dir, self.src)["stopped"], [])

    def test_offline_it_tries_again_then_names_the_song(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        now = time.time()
        for n in range(streamcues.TRIES):
            self.assertIsNone(streamcues.offer(self.dir, self.src))
            with mock.patch.object(streamcues.time, "time", return_value=now + n * 4000):
                self.assertEqual(self.ready(), [self.ID])
                streamcues.bring(self.dir, self.src, get=lambda *a: "", measure=self.measure)
                self.assertEqual(self.ready(), [])
        with mock.patch.object(streamcues.time, "time", return_value=now + 3 * 4000):
            self.assertEqual(streamcues.offer(self.dir, self.src)["unsure"], [{"id": self.ID, "title": NAME}])

    def test_a_protected_stream_is_asked_about_at_once(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        said = mock.Mock(stdout="", stderr=f"ERROR: [soundcloud] {self.ID}: This video is DRM protected")
        with mock.patch.object(streamcues, "_tool", return_value="/bin/yt-dlp"), \
                mock.patch.object(streamcues.subprocess, "run", return_value=said):
            self.assertEqual(streamcues.bring(self.dir, self.src, measure=self.measure)["songs"], [])
        self.assertEqual(streamcues.offer(self.dir, self.src)["unsure"], [{"id": self.ID, "title": NAME}])
        streamcues.anyway(self.dir, self.src)
        self.assertEqual(self.bring(), [NAME])

    def test_undo_puts_yours_back(self):
        self.set_mine(BEFORE, A=5000)
        gridedit.put(self.dir, self.REL, 126.0, 300.0, t=BEFORE)
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00"),
                                                    "C": (50.0, "", "#00ff00")},
                         played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.bring()
        self.ran()
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 124.0)
        self.set_mine(time.time(), C=55000)  # (you moved one since: that one stays)
        self.assertTrue(streamcues.undo(self.dir))
        now = swap.cues_of(self.dir, self.REL)
        self.assertEqual({k: v["ms"] for k, v in now.items()}, {"hot:A": 5000, "hot:C": 55000})
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 126.0)
        self.assertIsNone(streamcues.offer(self.dir, self.src))
        self.ran()
        self.assertEqual(self.bring(), [])  # (not again, until it's changed on the deck)
        self.on_the_deck(tid, {"A": (10.0, "", "#ff0000"), "B": (41.0, "", "#00ff00"), "C": (50.0, "", "#00ff00")},
                         int(time.time()) - SET + 60)
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual({k: v["ms"] for k, v in swap.cues_of(self.dir, self.REL).items()},
                         {"hot:A": 5000, "hot:B": 41250, "hot:C": 55000})

    def test_brought_in_before_this_version_and_unchanged_since_is_done(self):
        """An edit brought in by the version that asked first, whose cues this one reads a little differently."""
        self.streamed(self.db, self.ID, pads={"A": (0.067, "", "#ff0000")})
        self.mine({"hot:A": {"ms": 50, "name": "1.1 Bars", "color": "#28e214"}})
        old = {"at": SET, "from": "LEXAR", "fp": "36ec5c3a932903f9", "rel": self.REL, "t": SET + 5}
        self.write(streamcues.FILE, json.dumps({
            "done": {self.ID: dict(old, cues={"hot:A": {"ms": 72}}, grid=None)},
            "last": {"n": 1, "t": SET}}))
        self.assertEqual(self.ready(), [])
        self.assertIsNone(streamcues.offer(self.dir, self.src))  # (nor the old done line, a count without a name)
        self.assertEqual(self.bring(), [])
        self.assertIsNone(self.waiting())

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
        self.assertEqual(self.bring(), [])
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

    def grid_of(self, at, why="you"):
        """Your grid (126) set at that time, and the deck's (124) moved on it; the bpm that stays."""
        with mock.patch.object(gridedit.time, "time", return_value=at):
            gridedit.put(self.dir, self.REL, 126.0, 300.0, was=(127.0, 300.0), why=why)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10250)
        return gridedit.load(self.dir)[self.REL]["bpm"]

    def test_the_decks_newer_grid_wins_and_yours_is_kept(self):
        self.assertEqual(self.grid_of(BEFORE), 124.0)
        self.assertEqual(self.follows, [(self.REL, 124.0)])
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])
        gridedit.undo(self.dir, self.REL)
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 126.0)

    def test_your_newer_grid_wins_and_the_decks_is_kept(self):
        self.assertEqual(self.grid_of(AFTER), 126.0)
        self.assertEqual(self.follows, [])
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])
        self.assertEqual([r["why"] for r in gridedit.history(self.dir)][-1], "deck-lost")

    def test_a_grid_whose_time_isnt_known_is_asked_about(self):
        self.assertEqual(self.grid_of(AFTER, why="adopted"), 126.0)  # (taken over by a run: set some time before it)
        held = streamcues.offer(self.dir, self.src)["held"]
        self.assertEqual([(h["pads"], h["grid"]) for h in held], [([], True)])
        self.ran()
        streamcues.answer(self.dir, self.src, self.ID, replace=True,
                          follow=lambda rel, e: self.follows.append((rel, e["bpm"])))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 124.0)
        self.assertEqual(self.follows, [(self.REL, 124.0)])

    def test_couldnt_line_up_asks_by_name(self):
        self.shift = None
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), [])
        self.assertIsNone(self.waiting())
        self.assertEqual(streamcues.offer(self.dir, self.src)["unsure"], [{"id": self.ID, "title": NAME}])
        self.assertEqual((self.ready(), self.bring(), len(self.copies)), ([], [], 1))  # (not tried over and over)
        streamcues.anyway(self.dir, self.src)
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10000)  # (at your file's own start)
        self.assertEqual(streamcues.offer(self.dir, self.src)["unsure"], [])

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
                if streamcues._run.get("title"):
                    break
                time.sleep(0.01)
            self.assertEqual(streamcues.offer(self.dir, self.src)["run"], NAME)
            self.assertIsNone(streamcues.bring(self.dir, self.src, get=self.get, measure=slow))
        finally:
            gate.set()
            t.join(5)
        self.assertEqual([g["songs"] for g in seen], [[NAME]])
        self.assertFalse(streamcues.running())

    def test_hide_the_done_line(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.assertEqual(streamcues.offer(self.dir, self.src)["last"]["songs"], [NAME])
        streamcues.hide(self.dir)
        self.assertIsNone(streamcues.offer(self.dir, self.src))

    def test_an_older_copy_never_undoes_the_decks_newer_cue(self):
        mac = self.library(streamcues.DESKTOP)  # (the same song in Engine DJ on the Mac, from before)
        self.streamed(mac, self.ID, pads={"A": (10.0, "", "#ff0000")}, edited=1000)
        self.streamed(self.db, self.ID, pads={"A": (12.0, "", "#ff0000")}, edited=2000)
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)
        shutil.move(os.path.join(self.vols, "LEXAR"), os.path.join(self.tmp, "unplugged"))
        self.ran()
        self.assertEqual((self.ready(), streamcues.offer(self.dir, self.src)["held"]), ([], []))
        self.assertEqual((self.bring(), self.waiting()), ([], None))
        self.assertEqual(swap.cues_of(self.dir, self.REL)["hot:A"]["ms"], 12250)

    def test_a_new_edit_on_a_deck_whose_clock_is_behind_still_comes_in(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, edited=2000)
        self.bring()
        self.ran()
        self.on_the_deck(tid, {"A": (12.0, "", "#ff0000")}, -1000)
        self.assertEqual(self.ready(), [self.ID])
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 12250)

    def test_replace_puts_in_only_what_it_asked_about(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}, "hot:C": {"ms": 30000}})
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "C": (29.75, "", "#0000ff")},
                      played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.bring()
        self.assertEqual([h["pads"] for h in streamcues.offer(self.dir, self.src)["held"]], [["A"]])
        now = swap.cues_of(self.dir, self.REL)
        cueedit.queue(self.dir, self.REL, now, dict(now, **{"hot:C": {"ms": 35000}}))  # (then you move pad C)
        gridedit.put(self.dir, self.REL, 126.0, 500.0)  # (and set the grid in the Cue Editor)
        self.assertIsNone(streamcues.answer(self.dir, self.src, self.ID, replace=True))
        e = self.waiting()
        self.assertEqual((e["cues"]["hot:A"]["ms"], e["cues"]["hot:C"]["ms"]), (10250, 35000))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 126.0)
        self.assertEqual(streamcues.offer(self.dir, self.src)["held"], [])

    # ---- whose edit is newer: never a guess ----

    def test_a_cue_you_took_off_before_the_first_look_stays_off(self):
        self.set_mine(BEFORE, A=5000)
        with mock.patch.object(cueedit.time, "time", return_value=AFTER):
            cueedit.queue(self.dir, self.REL, swap.cues_of(self.dir, self.REL), {})
        self.ran()
        self.runs((BEFORE + 60, {"mac": ("A", None, 5000), "usbdb": ("A", None, 5000)}),
                  (AFTER + 60, {"mac": ("A", 5000, None), "usbdb": ("A", 5000, None)}))
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), [])
        self.assertIsNone(self.waiting())

    def test_a_run_while_your_edit_still_waits_never_takes_its_time(self):
        self.mine({"hot:A": {"ms": 4000}}, ("mac", "usbdb"))
        with mock.patch.object(cueedit.time, "time", return_value=AFTER):
            cueedit.queue(self.dir, self.REL, swap.cues_of(self.dir, self.REL), {"hot:A": {"ms": 5000}})
        self.runs((AFTER + 60, {"usbdb": ("A", None, 4000)}))  # (a run that began before your edit)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual(self.bring(), [])
        self.ran()
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(self.lost(), [("hot:A", 10250, 5000)])

    def test_an_old_cue_first_copied_after_another_songs_run_is_asked_about(self):
        self.mine({"hot:A": {"ms": 5000}}, ("mac", "usbdb"))
        self.runs((SET + 1000, {}), (SET + 2000, {"usbdb": ("A", None, 5000)}))  # (a new USB: the cue may be years old)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual((self.bring(), self.held()), ([], [(["A"], False)]))

    def test_a_cue_moved_in_rekordbox_since_a_run_is_newer_than_that_run(self):
        self.mine({"hot:A": {"ms": 5000}}, ("mac", "usbdb", "engine@LEXAR"))
        first = (SET + 1000, {"mac": ("A", None, 4000), "usbdb": ("A", None, 4000), "engine@LEXAR": ("A", None, 4000)})
        self.runs(first, (SET + 2000, {"usbdb": ("A", 4000, 5000), "engine@LEXAR": ("A", 4000, 5000)}))
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(self.lost(), [("hot:A", 10250, 5000)])

    def test_a_cue_a_deck_may_have_moved_before_that_run_is_asked_about(self):
        self.mine({"hot:A": {"ms": 5000}}, ("mac", "usbdb", "engine@LEXAR"))
        self.runs((SET + 1000, {"mac": ("A", None, 4000), "usbdb": ("A", None, 4000)}),
                  (SET + 2000, {"usbdb": ("A", 4000, 5000)}))  # (rekordbox open, so not written: its own, or a deck's?)
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.assertEqual((self.bring(), self.held()), ([], [(["A"], False)]))

    def test_a_songs_times_follow_its_new_name_the_first_one_wins(self):
        self.write("cue-times.json", json.dumps({"songs": {
            "a.flac": {"hot:A": [2, 2, 5000, False]}, "a.mp3": {"hot:A": [1, 1, 4000, False]}}}))
        cueedit.follow(self.dir, [("a.aiff", "a.flac"), ("a.aiff", "a.mp3")])  # (dj.follow: got again, then converted)
        self.assertEqual(self.json("cue-times.json")["songs"]["a.aiff"], {"hot:A": [2, 2, 5000, False]})

    # ---- a question keeps its own time ----

    def test_a_pad_asked_about_keeps_its_own_time(self):
        self.mine({"hot:A": {"ms": 5000, "name": "Mine"}})
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.on_the_deck(tid, {"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")}, 3 * 86400)  # (only B)
        self.assertEqual((self.bring(), self.held()), ([NAME], [(["A"], False)]))
        self.ran()
        self.set_mine(AFTER, A=6000)  # (your phone's, made in between and only here now)
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(swap.cues_of(self.dir, self.REL)["hot:A"]["ms"], 6000)
        self.assertEqual(self.lost(), [("hot:A", 10250, 6000)])

    def test_a_grid_asked_about_keeps_its_own_time(self):
        with mock.patch.object(gridedit.time, "time", return_value=AFTER):
            gridedit.put(self.dir, self.REL, 126.0, 300.0, was=(127.0, 300.0), why="adopted")
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, played=(124.0, 0.75),
                            analysed=(124.0, 0.5))
        self.bring()
        self.ran()
        self.on_the_deck(tid, {"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")}, 3 * 86400)
        self.assertEqual((self.bring(), self.held()), ([NAME], [([], True)]))
        self.ran()
        gridedit.put(self.dir, self.REL, 128.0, 300.0, why="phone", t=AFTER + 60)
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 128.0)

    def test_two_answers_at_different_times_each_keep_theirs(self):
        self.mine({"hot:A": {"ms": 5000}, "hot:B": {"ms": 6000}}, ("mac", "engine@LEXAR"))
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": SET + 5 * 86400}))
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.on_the_deck(tid, {"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")}, 3 * 86400)
        self.assertEqual((self.bring(), self.held()), ([], [(["A", "B"], False)]))
        self.write("cue-times.json", json.dumps({"songs": {}, "run": AFTER, "since": BEFORE}))
        self.assertEqual((self.bring(), self.held()), ([NAME], []))
        e = self.waiting()
        self.assertEqual({k: v["ms"] for k, v in e["cues"].items()}, {"hot:A": 10250, "hot:B": 40250})
        self.assertEqual({k: v["ms"] for k, v in e["base"].items()}, {"hot:A": 5000, "hot:B": 6000})
        self.assertEqual(e["times"], {"hot:A": SET, "hot:B": SET + 3 * 86400})

    def test_a_pad_settled_isnt_asked_about_again(self):
        self.mine({"hot:A": {"ms": 5000}, "hot:B": {"ms": 6000}})
        pads = {"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")}
        tid = self.streamed(self.db, self.ID, pads=pads)
        self.bring()
        self.assertEqual(self.held(), [(["A", "B"], False)])
        self.set_mine(AFTER, A=7000)
        self.bring()
        self.assertEqual(self.held(), [(["B"], False)])
        self.on_the_deck(tid, dict(pads, C=(50.0, "", "#0000ff")), 60)
        self.assertEqual((self.bring(), self.held()), ([NAME], [(["B"], False)]))

    # ---- a sync that starts while a song is lined up ----

    def test_a_sync_that_starts_while_it_is_lined_up_is_let_go_first(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")}, played=(124.0, 0.75), analysed=(124.0, 0.5))
        self.assertEqual(self.bring(wait=lambda: bool(self.copies)), [])
        self.assertTrue(self.said["left"])
        self.assertEqual((self.waiting(), gridedit.load(self.dir)), (None, {}))
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual((self.waiting()["cues"]["hot:A"]["ms"], len(self.copies)), (10250, 1))  # (its place was kept)

    def test_a_file_replaced_while_it_is_lined_up_is_lined_up_again(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        for gone in (False, True):
            with self.subTest(gone=gone):
                def measure(copy, path):
                    os.replace(path, path + ".old") if gone else os.utime(path, (1, 1))
                    return 0.25
                self.assertEqual(self.bring(measure=measure), [])
                self.assertEqual((self.said["left"], self.said["error"], self.waiting()), (True, None, None))
        os.replace(self.path + ".old", self.path)
        os.utime(self.path, (2, 2))
        self.shift = 0.5
        self.bring()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10500)

    # ---- Undo ----

    def edit(self, k, at=None, **kv):
        """Your change of a cue in the Cue Editor (its name, its colour), taken everywhere."""
        now = swap.cues_of(self.dir, self.REL)
        cueedit.queue(self.dir, self.REL, now, dict(now, **{f"hot:{k}": dict(now[f"hot:{k}"], **kv)}), when=at)
        self.ran()

    def test_undo_leaves_a_cue_you_named_or_coloured_since(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00"),
                                              "C": (50.0, "Drop", "#0000ff")})
        self.bring()
        self.ran()
        self.edit("A", name="My drop")
        self.edit("B", color="#ff8c00")
        self.assertTrue(streamcues.undo(self.dir))
        now = swap.cues_of(self.dir, self.REL)
        self.assertEqual((sorted(now), now["hot:A"]["name"], now["hot:B"]["color"]),
                         (["hot:A", "hot:B"], "My drop", "#ff8c00"))

    def test_undo_takes_a_cue_the_crate_named_and_coloured_along(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.ran()
        want = cues.part_color({"name": "Drop"}, {})
        self.mine({"hot:A": {"ms": 10250, "name": "Drop", "color": want}}, ("mac",))
        state = self.json("cues-state.json")
        state.update(labels={self.REL: {"gave": {"hot:A": [10250, "Drop"]}}}, tint={self.REL: {"gave": [10250]}})
        self.write("cues-state.json", json.dumps(state))
        self.assertTrue(streamcues.undo(self.dir))
        self.assertEqual(swap.cues_of(self.dir, self.REL), {})

    def test_an_older_deck_edit_never_takes_a_cue_you_named_since(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000")})
        self.bring()
        self.ran()
        self.edit("A", at=AFTER, name="My drop")
        self.on_the_deck(tid, {"A": (12.0, "", "#ff0000")}, 60)
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(self.lost(), [("hot:A", 12250, 10250)])

    def test_a_cue_named_in_rekordbox_since_is_asked_about(self):
        self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")})
        self.set_mine(BEFORE, A=5000)
        self.mine({"hot:A": {"ms": 5000, "name": "Mine too"}}, ("mac", "engine@LEXAR"))
        self.assertEqual((self.bring(), self.held()), ([NAME], [(["A"], False)]))

    def test_undo_after_two_goes_back_to_yours_from_in_between(self):
        tid = self.streamed(self.db, self.ID, pads={"A": (10.0, "", "#ff0000"), "B": (40.0, "", "#00ff00")})
        self.bring()
        self.ran()
        self.set_mine(SET + 50, A=7000)
        self.on_the_deck(tid, {"A": (12.0, "", "#ff0000"), "B": (41.0, "", "#00ff00")}, 100)
        self.assertEqual(self.bring(), [NAME])
        self.ran()
        self.assertTrue(streamcues.undo(self.dir))
        self.assertEqual({k: v["ms"] for k, v in swap.cues_of(self.dir, self.REL).items()}, {"hot:A": 7000})

    def undone(self):
        """Undo: the grids the song's smart cues were told to follow."""
        told = []
        streamcues.undo(self.dir, follow=lambda rel, e: told.append(e))
        return [(e or {}).get("bpm") for e in told]

    def test_undo_takes_the_grid_off_a_song_that_had_none(self):
        self.streamed(self.db, self.ID, played=(124.0, 0.75), analysed=(120.0, 0.5))
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(self.undone(), [None])
        self.assertEqual(gridedit.load(self.dir), {})
        self.assertEqual(self.bring(), [])  # (not again, until it's changed on the deck)
        gridedit.undo(self.dir, self.REL)
        self.assertEqual(gridedit.load(self.dir), {})

    def test_undo_after_two_grids_goes_back_to_yours(self):
        gridedit.put(self.dir, self.REL, 126.0, 300.0, was=(127.0, 300.0), t=BEFORE)
        tid = self.streamed(self.db, self.ID, played=(124.0, 0.75), analysed=(120.0, 0.5))
        self.bring()
        self.deck_grid(tid, 125.0)
        self.assertEqual(self.bring(), [NAME])
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 125.0)
        self.assertEqual(self.undone(), [126.0])
        e = gridedit.load(self.dir)[self.REL]
        self.assertEqual((e["bpm"], e["ms"], e["base"]), (126.0, 300.0, [127.0, 300.0]))

    def test_an_older_deck_grid_never_takes_one_you_nudged_since(self):
        tid = self.streamed(self.db, self.ID, played=(124.0, 0.75), analysed=(120.0, 0.5))
        self.bring()
        ms = gridedit.load(self.dir)[self.REL]["ms"]
        gridedit.put(self.dir, self.REL, 124.0, ms + 1, t=AFTER)
        self.deck_grid(tid, 125.0)
        self.assertEqual((self.bring(), self.held()), ([], []))
        self.assertEqual(gridedit.load(self.dir)[self.REL]["bpm"], 124.0)

    def test_undo_leaves_a_grid_you_set_since(self):
        gridedit.put(self.dir, self.REL, 126.0, 300.0, t=BEFORE)
        self.streamed(self.db, self.ID, played=(124.0, 0.75), analysed=(120.0, 0.5))
        self.bring()
        ms = gridedit.load(self.dir)[self.REL]["ms"]
        gridedit.put(self.dir, self.REL, 124.0, ms + 1)  # (a nudge)
        self.assertEqual(self.undone(), [])
        self.assertEqual(gridedit.load(self.dir)[self.REL]["ms"], ms + 1)


class App(Base):
    """The page's side (app.py): the card in /api/dj, and /api/dj/deckcues."""
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app, "_deck_said", set()), mock.patch.object(app, "sync_running",
                                                                                         lambda: self.syncing),
                  mock.patch.object(app, "_deck", {"on": False, "after": 0.0, "seen": None}),
                  mock.patch.object(app, "dj_change", lambda *a: self.runs.append(a)),
                  mock.patch.object(streamcues, "fetch", self.get), mock.patch.object(swap, "measure", self.measure)):
            p.start()
            self.addCleanup(p.stop)
        self.runs, self.on, self.syncing, self.gate, self.names = [], [], False, None, []
        self.song("Aevon - Blue (AEVON Remix).m4a")
        self.listed("691940995", URL, "Aevon", "Blue (AEVON Remix)")

    def get(self, dir, sid, into):
        self.on.append(threading.current_thread())
        if self.gate:
            self.gate.wait(10)
        os.makedirs(into, exist_ok=True)
        p = os.path.join(into, sid + ".m4a")
        with open(p, "wb") as f:
            f.write(b"stream")
        return p

    def measure(self, copy, path):
        if self.shift is None:
            raise OSError("no room")
        return self.shift
    shift = 0.0

    def plug_in(self):
        self.streamed(self.library(os.path.join(self.vols, "LEXAR")), "691940995", pads={"A": (10.0, "", "#ff0000")})

    def settled(self):
        for _ in range(1000):
            if not self.app._deck["on"]:
                return
            time.sleep(0.01)
        self.fail("still bringing in")

    def waiting(self):
        return self.json("cue-edits.json").get("Aevon - Blue (AEVON Remix).m4a")

    def test_plugged_in_they_come_in_with_nothing_pressed(self):
        self.app.deck_cues_look()  # (the half minute's look: no USB yet)
        self.settled()
        self.assertEqual(self.runs, [])
        self.plug_in()
        self.app.deck_cues_look()
        self.settled()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10000)
        self.assertEqual(self.runs, [("cue", 8)])  # (then on to every deck, like a Cue Editor save)
        self.assertEqual(self.app.deck_cues()["last"], {"songs": [NAME]})
        self.app.deck_cues_look()
        self.settled()
        with mock.patch.object(streamcues, "bring") as b:  # (nothing changed since: not even looked at)
            self.app.deck_cues_look()
        self.assertFalse(b.called)
        self.assertEqual(len(self.on), 1)

    def test_the_pages_look_starts_it_and_never_waits_for_it(self):
        self.plug_in()
        self.gate = threading.Event()
        try:
            self.assertIsNone(self.app.deck_cues())  # (back at once, the stream not even got yet)
            for _ in range(500):
                got = self.app.deck_cues()
                if got:
                    break
                time.sleep(0.01)
            self.assertEqual(got["run"], NAME)
        finally:
            self.gate.set()
        self.settled()
        self.assertEqual(len(self.on), 1)
        self.assertIsNot(self.on[0], threading.current_thread())
        self.assertEqual(self.app.deck_cues()["last"], {"songs": [NAME]})

    def test_never_while_a_sync_or_a_run_writes(self):
        self.plug_in()
        self.syncing = True
        self.app.deck_cues_look()
        self.assertIsNone(self.app.deck_cues())
        self.settled()
        self.assertEqual((self.on, self.waiting()), ([], None))
        self.syncing = False
        self.app.deck_cues_look()  # (the next look)
        self.settled()
        self.assertEqual(self.waiting()["cues"]["hot:A"]["ms"], 10000)

    def test_undo_and_the_x(self):
        self.plug_in()
        self.app.deck_cues_look()
        self.settled()
        self.assertIsNone(self.app.deck_cues_post({"undo": True}))
        self.assertEqual(swap.cues_of(self.dir, "Aevon - Blue (AEVON Remix).m4a"), {})
        self.assertIsNone(self.app.deck_cues())
        self.assertEqual(self.runs, [("cue", 8)] * 2)

    def test_an_unreadable_library_is_logged_once_and_the_page_goes_on(self):
        with mock.patch.object(streamcues, "page", side_effect=sqlite3.DatabaseError("file is not a database")):
            for _ in range(3):
                self.assertIsNone(self.app.deck_cues())
        with open(os.path.join(self.dir, "dj.log")) as f:
            said = [l for l in f if "DECK CUES" in l]
        self.assertEqual(len(said), 1)
        self.assertNotIn("PROBLEM", said[0])  # (no banner: nothing on it to press)

    def test_answers_need_a_song_on_the_decks(self):
        self.assertEqual(self.app.deck_cues_post({"id": "../x", "same": True}), "That song isn't on your decks any more.")
        self.assertEqual(self.app.deck_cues_post({"id": "123"}), "bad request")

    def test_one_that_fails_waits_and_try_again_tries_at_once(self):
        self.plug_in()
        self.shift = None
        self.app.deck_cues_look()
        self.settled()
        self.assertEqual(self.app.deck_cues()["stopped"], [NAME])
        self.settled()
        self.assertEqual(len(self.on), 1)  # (not over and over: in ten minutes)
        self.shift = 0.0
        self.assertIsNone(self.app.deck_cues_post({"bring": True}))
        self.settled()
        got = self.app.deck_cues()
        self.assertEqual((got["stopped"], got["last"]), ([], {"songs": [NAME]}))
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertEqual(sum("DECK CUES" in l for l in f), 1)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Alert(unittest.TestCase):
    """dj.html's deckAlert(): what the page says, run in node on a stand-in page."""
    def says(self, **kw):
        import subprocess
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        fn = page[page.index("function deckAlert(D)"):page.index("// cues a deck import moved by mistake")]
        js = """
        const el = (tag, p = {}, ...kids) => ({ tag, ...p, kids: kids.filter(k => k != null), setAttribute() {} });
        const box = { dataset: {}, replaceChildren(...k) { this.kids = k; } }, $ = () => box;
        const num = String, post = 0, say = 0, text = n => typeof n === 'string' ? n :
          [n.textContent || '', ...(n.kids || []).map(text)].filter(Boolean).join(' | ');
        """ + fn + "deckAlert(%s); console.log(JSON.stringify(box.kids.map(text)));" % json.dumps(
            dict({"run": None, "last": None, "same": [], "held": [], "unsure": [], "stopped": []}, **kw))
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)

    def test_the_songs_by_name(self):
        self.assertEqual(self.says(run="A - One"), ["Bringing in your deck cues for A - One | Keep The Crate open"])
        self.assertEqual(self.says(last={"songs": ["A - One"]}), ["Brought in your deck cues for A - One | Undo | ×"])
        self.assertEqual(self.says(last={"songs": ["A - One", "B - Two"]}),
                         ["Brought in your deck cues for A - One and B - Two | Undo | ×"])
        self.assertEqual(self.says(last={"songs": ["A - One", "B - Two", "C - Three", "D - Four"]}),
                         ["Brought in your deck cues for A - One, B - Two and 2 more"
                          " | A - One | B - Two | C - Three | D - Four | Undo | ×"])
        self.assertEqual(self.says(stopped=["A - One"]), ["Couldn't bring in your deck cues for A - One | Try again"])

    def test_every_question_names_its_song(self):
        q = {"id": "1", "title": "A - One"}
        self.assertEqual(self.says(unsure=[q]),
                         ["Couldn't line up your deck cues exactly for A - One | Bring in anyway"])
        self.assertEqual(self.says(same=[dict(q, file="One (final)")]),
                         ["Same song? A - One | Yours: One (final) | Same song | Not the same"])
        self.assertEqual(self.says(held=[dict(q, pads=["A"], grid=True)]),
                         ["Replace your cue on pad A and your beat grid with the deck's? A - One"
                          " | Replace | Keep mine"])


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
