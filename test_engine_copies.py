"""The Engine DJ library on a USB (engine.py), the same song listed twice (Dec 22: Engine DJ read a rekordbox
export in, its copies under /Contents, then The Crate brought the same songs): a song new to the library whose copy
the deck has bare gets no second row: that row becomes The Crate's (Dec 25: at The Crate's file, so its grid and cues
reach it), also one an older version used as it was; one with something of its own is left as it is. One listed twice
already is never made one on a sync, only listed (a dry run) and made one when asked, backed up first, with Undo; and
a library that fails its check after a change says so, never "closed database". Temp folders only; never a real USB.

    python3 -m unittest test_engine_copies"""
import os, shutil, sqlite3, struct, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import engine  # noqa: E402
from test_handmade import ENGINE, Base  # noqa: E402

DECK = "../Contents/Emrys/CyberStep/CyberStep.mp3"
PADS = struct.pack(">q", 8) + (b"\0" + struct.pack(">d", -1) + bytes(4)) * 8
EMPTY = engine.pack(PADS + struct.pack(">dBd", 0, 0, 0))
MAIN = engine.pack(PADS + struct.pack(">dBd", 44100, 1, 44100))  # (only a main cue, one he set)
HOT = engine.pack(struct.pack(">q", 8) + b"\2Hi" + struct.pack(">d", 88200) + b"\xff\1\2\3" + PADS[21:]
                  + struct.pack(">dBd", 0, 0, 0))  # (a hot cue he set, "Hi" on pad A)


class Lib(Base):
    """A USB with an Engine DJ library and one song of The Crate's."""

    def setUp(self):
        super().setUp()
        self.db = engine.db_path(self.usb)
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        con.executescript(ENGINE)
        con.close()
        self.backups = os.path.join(self.dir, "dj-backups")
        self.put("Emrys - CyberStep.mp3", 1)
        self.song = {"rel": "Emrys - CyberStep.mp3", "title": "CyberStep", "artist": "Emrys", "length": 205.0,
                     "genres": ["Dubstep"]}

    def q(self, sql, *a):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(sql, a).fetchall()
        finally:
            con.close()

    def deck_row(self, path, title="CyberStep", artist="Emrys", length=204, beat=None):
        """A row the deck made for its own copy (its file on the USB too), and his list "Bass" holding it."""
        os.makedirs(os.path.dirname(os.path.join(self.usb, path[3:])), exist_ok=True)
        with open(os.path.join(self.usb, path[3:]), "wb") as f:
            f.write(b"\xff\xfb" + b"deck" * 900)
        con = sqlite3.connect(self.db, isolation_level=None)
        tid = con.execute("INSERT INTO Track (path, filename, title, artist, length, isAnalyzed, rating) "
                          "VALUES (?, ?, ?, ?, ?, 0, 3)", (path, os.path.basename(path), title, artist, length)).lastrowid
        con.execute("INSERT INTO PerformanceData (trackId, beatData, quickCues, loops) VALUES (?, ?, ?, ?)",
                    (tid, beat, EMPTY, None))
        lid = (con.execute("SELECT id FROM Playlist WHERE title='Bass'").fetchone() or [None])[0]
        if lid is None:
            lid = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                              "isExplicitlyExported) VALUES ('Bass', 0, 1, 0, 0, 1)").lastrowid
        e = con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                        "VALUES (?, ?, 'u-1', 0, 0)", (lid, tid)).lastrowid
        con.execute("UPDATE PlaylistEntity SET nextEntityId=? WHERE listId=? AND nextEntityId=0 AND id<>?", (e, lid, e))
        con.close()
        return tid

    def bass(self):
        lid = self.q("SELECT id FROM Playlist WHERE title='Bass' AND parentListId=0")[0][0]
        ents = self.q("SELECT id, nextEntityId, trackId FROM PlaylistEntity WHERE listId=?", lid)
        t = {e: x for e, _, x in ents}
        names = dict(self.q("SELECT id, filename FROM Track"))
        return [names.get(t[e]) for e in engine.chain([(e, n) for e, n, _ in ents])]

    def write(self, songs=None):
        songs = songs or [self.song]
        return engine.write(self.usb, songs, [("All songs", songs)], self.backups)

    def test_rows_already_there_get_rekordboxs_bar_count_and_keep_their_cues(self):
        import beats
        g = {"bpm": 120.0, "first": 0.1, "bar": 1, "lead": 0.0, "secs": 20, "rate": 44100, "samples": 20 * 44100}
        song = {**self.song, "grid": g, "grid_dir": self.dir}
        new = engine.beat_blob

        def before(g, rate, samples):  # (as it counted: the short bar was bar 1)
            raw, t0 = new(g, rate, samples)
            k = beats.times(g, "engine")[0][1]
            if k == 1:
                return raw, t0
            P, out = 60 / g["bpm"] * rate, raw[:17]
            for o in (17, 17 + 8 + 48):
                m = [list(struct.unpack("<dqii", raw[o + 8 + 24 * i:o + 32 + 24 * i])) for i in (0, 1)]
                m[0][0], m[0][2], m[1][1] = m[0][0] - 4 * P, m[0][2] + 4, m[1][1] + 4
                out += raw[o:o + 8] + b"".join(struct.pack("<dqii", *x) for x in m)
            return out + raw[len(out):], t0
        engine.beat_blob = before
        try:
            self.write([song])
        finally:
            engine.beat_blob = new
        tid, was = self.q("SELECT trackId, beatData FROM PerformanceData")[0]
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", (b"yours", tid))
        con.close()
        self.write([song])
        self.assertEqual(self.q("SELECT trackId, quickCues FROM PerformanceData"), [(tid, b"yours")])
        now = self.q("SELECT beatData FROM PerformanceData")[0][0]
        self.assertNotEqual(now, was)
        self.assertEqual(now, engine.pack(new(g, 44100, 20 * 44100)[0]))
        self.assertAlmostEqual(engine.beat_read(now)[1] - engine.beat_read(was)[1], 2.0)  # (one bar, no beat moved)

    def crate_list(self):
        """The Crate's own list "All songs" (in its folder), by row."""
        return [t for (t,) in self.q("SELECT e.trackId FROM PlaylistEntity e JOIN Playlist p ON p.id = e.listId "
                                     "WHERE p.title='All songs' AND p.parentListId IN (SELECT id FROM Playlist WHERE "
                                     "title=? AND parentListId=0)", engine.FOLDER)]

    def at(self, path):
        return self.q("SELECT id FROM Track WHERE path=?", path)

    def two(self):
        """Two songs listed twice: The Crate's rows first, the deck's own copies after (in his list "Bass")."""
        self.put("Someone - Else.mp3", 2)
        self.other = {"rel": "Someone - Else.mp3", "title": "Else", "artist": "Someone", "length": 205.0}
        self.write([self.song, self.other])
        return self.deck_row(DECK), self.deck_row("../Contents/Someone/Else/Else.mp3", title="Else", artist="Someone")

    def seen(self):
        import engineseen
        return engineseen.note(self.dir, self.usb)

    def ledger(self):
        return engine.ledger.one(self.dir, "engine@u-1")

    def used(self, deck, songs=None):
        """The library as an older version of The Crate left it (before Dec 25): its lists on the deck's bare row,
        nothing in the row changed, the row and its file noted (deck_rows, deck_files)."""
        def rows():
            return [(t, c, self.q(f"SELECT * FROM {t} WHERE {c}=?", deck)[0])
                    for t, c in (("Track", "id"), ("PerformanceData", "trackId"))]
        was = rows()
        self.write(songs)
        self.assertEqual(self.crate_list(), [deck])
        con = sqlite3.connect(self.db, isolation_level=None)
        for t, c, r in was:
            cols = [x[1] for x in con.execute(f"PRAGMA table_info({t})")]
            con.execute(f"UPDATE {t} SET {', '.join(x + '=?' for x in cols)} WHERE {c}=?", (*r, deck))
        path, size, length = con.execute("SELECT path, fileBytes, length FROM Track WHERE id=?", (deck,)).fetchone()
        con.close()
        self.assertEqual(rows(), was)
        data = engine.ledger.load(self.dir)
        data["engine@u-1"].pop("deck_was")
        data["engine@u-1"].update(deck_rows={(songs or [self.song])[0]["rel"]: deck},
                                  deck_files={str(deck): [path, size, length]})
        engine.ledger.save(self.dir, data)
        os.remove(os.path.join(self.dir, "engine-seen.json"))
        self.assertIn(deck, self.seen())  # (its cues noted as the deck's own, when Engine DJ wrote the row)
        return deck


class Copies(Lib):
    MINE = "../SoundCloud Sync/Emrys - CyberStep.mp3"
    GRID = {"bpm": 120.0, "first": 0.1, "bar": 1, "lead": 0.0, "secs": 20, "rate": 44100, "samples": 20 * 44100}

    def row(self, tid):
        cols = [c for (_, c, *_) in self.q("PRAGMA table_info(Track)")]
        return dict(zip(cols, self.q("SELECT * FROM Track WHERE id=?", tid)[0]))

    def is_crates(self, deck):
        """The deck's row is The Crate's now: the only row, at The Crate's file, once in each list that held it."""
        file = os.path.join(self.usb, self.MINE[3:])
        self.assertEqual(self.q("SELECT id, path, filename, fileType, fileBytes, length FROM Track"),
                         [(deck, self.MINE, os.path.basename(file), "mp3", os.path.getsize(file), 205)])
        self.assertEqual((self.crate_list(), self.bass()), ([deck], ["Emrys - CyberStep.mp3"]))
        self.assertFalse({"deck_rows", "deck_files"} & set(self.ledger()))
        self.assertTrue(os.path.isfile(os.path.join(self.usb, DECK[3:])))  # (the deck's own file stays)

    def test_a_new_song_whose_bare_copy_the_deck_has_takes_its_row(self):
        deck = self.deck_row(DECK)
        said = self.write()
        self.is_crates(deck)
        self.assertIn("(0 new,", said)
        self.assertIn("1 of the deck's own rows now The Crate's", said)
        r = self.row(deck)
        self.assertEqual((r["rating"], r["genre"], r["isMetadataImported"], r["pdbImportKey"]), (3, "Dubstep", 1, 0))
        was = self.q("SELECT * FROM Track"), self.q("SELECT * FROM PlaylistEntity"), self.ledger()
        self.assertEqual(self.write(), "")  # (nothing more to do)
        self.assertEqual((self.q("SELECT * FROM Track"), self.q("SELECT * FROM PlaylistEntity"), self.ledger()), was)
        self.analysed(deck)  # (the deck analysed it since: its own from then on, as any row of The Crate's)
        self.write()
        self.is_crates(deck)
        self.assertEqual(self.q("SELECT beatData FROM PerformanceData"), [(b"his grid",)])

    def test_a_row_used_before_and_still_bare_becomes_the_crates(self):
        deck = self.used(self.deck_row(DECK))
        self.assertEqual(self.row(deck)["path"], DECK)
        self.write()
        self.is_crates(deck)
        self.assertEqual(self.write(), "")

    def test_a_row_used_before_with_something_of_its_own_is_left_as_it_is(self):
        """The deck analysed it, he played it or set a cue (the main one too), or it isn't as long as The Crate's
        file."""
        deck = self.used(self.deck_row(DECK))
        shutil.copy2(self.db, self.db + ".as-it-was")
        kept = self.ledger()
        for sql in ("UPDATE Track SET isAnalyzed=1", "UPDATE Track SET isPlayed=1", "UPDATE Track SET length=300",
                    "UPDATE PerformanceData SET beatData=x'01'", "UPDATE PerformanceData SET quickCues=x'01'",
                    f"UPDATE PerformanceData SET quickCues=x'{MAIN.hex()}'"):
            with self.subTest(sql[:60]):
                shutil.copy2(self.db + ".as-it-was", self.db)
                engine.ledger.save(self.dir, {"engine@u-1": kept})
                con = sqlite3.connect(self.db, isolation_level=None)
                con.execute(sql)
                con.close()
                was = self.q("SELECT * FROM Track"), self.q("SELECT * FROM PerformanceData")
                self.write()
                self.assertEqual((self.q("SELECT * FROM Track"), self.q("SELECT * FROM PerformanceData")), was)
                self.assertEqual((self.crate_list(), self.bass()), ([deck], ["CyberStep.mp3"]))
                self.assertEqual({k: self.ledger()[k] for k in ("deck_rows", "deck_files")},
                                 {k: kept[k] for k in ("deck_rows", "deck_files")})

    def test_a_row_used_before_waits_for_the_crates_file(self):
        """The song's file not on the USB yet: the deck's row stays as it is, in The Crate's lists too."""
        deck = self.used(self.deck_row(DECK))
        file = os.path.join(self.usb, self.MINE[3:])
        os.rename(file, file + ".away")
        self.write()
        self.assertEqual((self.row(deck)["path"], self.crate_list(), self.ledger()["deck_rows"]),
                         (DECK, [deck], {self.song["rel"]: deck}))
        os.rename(file + ".away", file)
        self.write()
        self.is_crates(deck)

    def test_a_row_made_the_crates_gets_its_grid_and_cues(self):
        """As any row of The Crate's: analysed, read by cues.py, and its cues of before (none) never the newer edit,
        whenever Engine DJ read the row in."""
        import cues
        deck = self.deck_row(DECK)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET lastEditTime=5000000000 WHERE id=?", (deck,))
        con.close()
        song = {**self.song, "grid": self.GRID, "grid_dir": self.dir}
        self.used(deck, [song])
        rels = [self.song["rel"]]
        self.assertEqual(self.seen()[deck], 5000000000.0)
        self.assertEqual(cues.engine_read(self.usb, rels, {}, self.seen()), ({}, []))  # (not seen at all before)
        self.assertIn("1 analysed by The Crate", self.write([song]))
        self.assertEqual(self.row(deck)["isAnalyzed"], 1)
        self.assertEqual(engine.beat_read(self.q("SELECT beatData FROM PerformanceData")[0][0])[0], 120.0)
        seen, mp3 = self.seen(), {}
        got, waiting = cues.engine_read(self.usb, rels, mp3, seen)
        have = {**got, **mp3}
        self.assertEqual((waiting, have[rels[0]]["id"], have[rels[0]]["cues"], have[rels[0]]["time"]), ([], deck, {}, 0.0))
        cue = {"ms": 2000, "end": None, "name": "Drop 1", "color": None}
        self.assertEqual(cues.engine_write(self.usb, have, {rels[0]: {"hot:A": cue}}, self.backups), [])
        mp3 = {}
        got = cues.engine_read(self.usb, rels, mp3, seen)[0]
        now = {**got, **mp3}[rels[0]]["cues"]
        self.assertEqual([(k, round(c["ms"]), c["name"]) for k, c in now.items()], [("hot:A", 2000, "Drop 1")])
        self.write([song])  # (a sync after leaves them)
        mp3 = {}
        got = cues.engine_read(self.usb, rels, mp3, seen)[0]
        self.assertEqual({**got, **mp3}[rels[0]]["cues"], now)

    def test_a_change_that_fails_leaves_the_deck_row_as_it_was(self):
        deck = self.used(self.deck_row(DECK))
        was, kept = self.q("SELECT * FROM Track"), self.ledger()
        with mock.patch.object(engine, "lists_in", side_effect=RuntimeError("stopped")):
            with self.assertRaises(RuntimeError):
                self.write()
        self.assertEqual((self.q("SELECT * FROM Track"), self.ledger()), (was, kept))
        self.write()
        self.is_crates(deck)

    def taken_over(self):
        """The deck's bare row made The Crate's, with a cue and a list of his given to it since; and another song, so
        The Crate's folder still has one when this one goes. Returns (its id, how it was before, his list Friday)."""
        self.put("Someone - Else.mp3", 2)
        self.other = {"rel": "Someone - Else.mp3", "title": "Else", "artist": "Someone", "length": 205.0}
        deck = self.sized(self.deck_row(DECK))
        self.do("UPDATE Track SET fileType='mp3', bitrate=320, dateCreated=1234, isMetadataImported=0, pdbImportKey=77")
        was = self.row(deck)
        self.write([self.song, self.other])
        self.assertEqual(self.row(deck)["path"], self.MINE)
        self.do("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", b"HIS CUES", deck)
        return deck, was, self.add_to("Friday", deck)

    def do(self, sql, *a):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute(sql, a)
        con.close()

    def is_the_decks(self, deck, was, friday):
        """The row is at the deck's own file again, as it was, in his lists with his rating and cues; it left only
        The Crate's list."""
        now = self.row(deck)
        self.assertEqual({c: now[c] for c in engine.DECK_FILE}, {c: was[c] for c in engine.DECK_FILE})
        self.assertEqual((now["path"], now["rating"]), (DECK, 3))
        self.assertEqual(self.q("SELECT quickCues FROM PerformanceData WHERE trackId=?", deck), [(b"HIS CUES",)])
        self.assertEqual((self.bass(), self.q("SELECT trackId FROM PlaylistEntity WHERE listId=?", friday)),
                         (["CyberStep.mp3"], [(deck,)]))
        self.assertEqual(self.crate_list(), [self.at("../SoundCloud Sync/Someone - Else.mp3")[0][0]])
        self.assertEqual(self.q("SELECT count(*) FROM Track"), [(2,)])
        self.assertTrue(os.path.isfile(os.path.join(self.usb, DECK[3:])))

    def trash(self):
        """The Crate takes its file off the USB (a song thrown back, or Remove from USB). Returns where it is now."""
        file = os.path.join(self.usb, self.MINE[3:])
        os.rename(file, os.path.join(self.tmp, "trashed.mp3"))
        engine.usbcopy.trashed(self.dir, engine.place.folder(self.usb), file)
        return os.path.join(self.tmp, "trashed.mp3")

    def test_a_song_thrown_back_gives_the_deck_its_row_back(self):
        deck, was, friday = self.taken_over()
        self.trash()
        self.assertIn("1 back to the deck's own file", self.write([self.other]))
        self.is_the_decks(deck, was, friday)
        self.assertEqual(self.write([self.other]), "")  # (nothing more to do)
        self.is_the_decks(deck, was, friday)

    def test_a_file_deleted_by_hand_gives_the_deck_its_row_back(self):
        deck, was, friday = self.taken_over()
        os.rename(os.path.join(self.usb, self.MINE[3:]), os.path.join(self.tmp, "gone.mp3"))
        said = self.write([self.song, self.other])  # (The Crate still has the song)
        self.assertIn("1 back to the deck's own file", said)
        self.assertNotIn("PROBLEM", said)
        self.is_the_decks(deck, was, friday)
        self.assertEqual(self.write([self.song, self.other]), "")

    def test_a_song_back_on_the_usb_takes_the_same_row_again(self):
        """Whatever is on the row by now (The Crate's grid, his cues): one row, its places and cues as they were."""
        deck, was, friday = self.taken_over()
        file = self.trash()
        self.write([self.other])
        self.analysed(deck)
        os.rename(file, os.path.join(self.usb, self.MINE[3:]))
        self.assertIn("1 of the deck's own rows now The Crate's", self.write([self.song, self.other]))
        self.assertEqual((self.at(self.MINE), self.q("SELECT count(*) FROM Track")), ([(deck,)], [(2,)]))
        self.assertEqual((self.bass(), self.q("SELECT trackId FROM PlaylistEntity WHERE listId=?", friday)),
                         (["Emrys - CyberStep.mp3"], [(deck,)]))
        self.assertIn(deck, self.crate_list())
        self.assertEqual(self.q("SELECT beatData, quickCues FROM PerformanceData WHERE trackId=?", deck),
                         [(b"his grid", b"HIS CUES")])
        self.assertEqual(self.write([self.song, self.other]), "")
        self.trash()  # (and the deck's again)
        self.write([self.other])
        self.is_the_decks(deck, was, friday)

    def test_undo_of_the_sync_that_gave_it_back(self):
        """With The Crate's file on the USB again the row is The Crate's as before that sync; without it, it stays at
        the deck's file (at The Crate's it would only show as missing). His lists keep it either way."""
        import safesync
        for there in (True, False):
            with self.subTest(there=there), mock.patch.object(safesync, "apps_open", lambda: []), \
                    mock.patch.dict(os.environ, {"CRATE_SAFESYNC_IN": "1"}):
                deck, was, friday = self.taken_over()
                before, lists = self.row(deck), self.q("SELECT * FROM PlaylistEntity ORDER BY id")
                mark = safesync.begin(self.dir, self.tmp)
                file = self.trash()
                self.write([self.other])
                sid = safesync.end(self.dir, mark, self.tmp)
                self.is_the_decks(deck, was, friday)
                if there:
                    os.rename(file, os.path.join(self.usb, self.MINE[3:]))
                self.assertEqual(safesync.undo(self.dir, sid, self.tmp)[0], "")
                if there:
                    now = self.row(deck)
                    self.assertEqual({c: now[c] for c in engine.DECK_FILE}, {c: before[c] for c in engine.DECK_FILE})
                    self.assertEqual(self.q("SELECT * FROM PlaylistEntity ORDER BY id"), lists)
                    self.assertEqual(self.write([self.song, self.other]), "")
                else:
                    self.is_the_decks(deck, was, friday)
                self.tearDown()
                self.setUp()

    def test_the_row_given_back_is_taken_again_after_an_undo(self):
        """Its note says it went back to the deck's file ("back") until it is The Crate's again. An Undo puts the
        note back with the rest: without The Crate's file the row stays the deck's, and The Crate's grid on it tells."""
        import safesync
        self.song.update(grid=self.GRID, grid_dir=self.dir)
        with mock.patch.object(safesync, "apps_open", lambda: []), \
                mock.patch.dict(os.environ, {"CRATE_SAFESYNC_IN": "1"}):
            deck, was, friday = self.taken_over()

            def back():
                return self.ledger()["deck_was"][str(deck)].get("back")
            self.assertIsNone(back())
            mark = safesync.begin(self.dir, self.tmp)
            file = self.trash()
            self.write([self.other])
            sid = safesync.end(self.dir, mark, self.tmp)
            self.assertEqual(back(), 1)
            self.write([self.other])
            self.assertEqual(back(), 1)
            self.assertEqual(safesync.undo(self.dir, sid, self.tmp)[0], "")
            self.is_the_decks(deck, was, friday)
            os.rename(file, os.path.join(self.usb, self.MINE[3:]))
            self.write([self.song, self.other])
            self.assertEqual((self.at(self.MINE), self.q("SELECT count(*) FROM Track")), ([(deck,)], [(2,)]))
            self.assertIsNone(back())
            # the sync that took it again undone: the deck's row once more, and its note with it
            self.trash()
            self.write([self.other])
            self.analysed(deck)
            os.rename(file, os.path.join(self.usb, self.MINE[3:]))
            mark = safesync.begin(self.dir, self.tmp)
            self.write([self.song, self.other])
            sid = safesync.end(self.dir, mark, self.tmp)
            self.assertEqual((self.row(deck)["path"], back()), (self.MINE, None))
            self.assertEqual(safesync.undo(self.dir, sid, self.tmp)[0], "")
            self.assertEqual((self.row(deck)["path"], back()), (DECK, 1))
            self.write([self.song, self.other])
            self.assertEqual((self.at(self.MINE), self.q("SELECT count(*) FROM Track")), ([(deck,)], [(2,)]))
            self.assertEqual(self.q("SELECT beatData, quickCues FROM PerformanceData WHERE trackId=?", deck),
                             [(b"his grid", b"HIS CUES")])

    def left_alone(self, deck, cues=HOT):
        """The deck's row, not analysed but with a cue of his, stays as it is: The Crate's song gets its own row."""
        self.do("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", cues, deck)
        was = self.row(deck), self.q("SELECT * FROM PerformanceData WHERE trackId=?", deck)
        for _ in range(2):
            self.write([{**self.song, "grid": self.GRID, "grid_dir": self.dir}])
            self.assertEqual((self.row(deck), self.q("SELECT * FROM PerformanceData WHERE trackId=?", deck)), was)
            self.assertEqual((was[0]["path"], self.bass()), (DECK, ["CyberStep.mp3"]))
            self.assertEqual(len(self.at(self.MINE)), 1)

    def test_a_cue_set_on_the_row_given_back_is_never_written_over(self):
        """Not analysed when it went back (the song had no grid yet), and the song returns with one."""
        deck = self.deck_row(DECK)
        self.put("Someone - Else.mp3", 2)
        other = {"rel": "Someone - Else.mp3", "title": "Else", "artist": "Someone", "length": 205.0}
        self.write([self.song, other])
        file = self.trash()
        self.write([other])
        self.assertEqual(self.row(deck)["path"], DECK)
        os.rename(file, os.path.join(self.usb, self.MINE[3:]))
        self.left_alone(deck)

    def test_a_run_stopped_before_the_row_was_made_the_crates_leaves_his_cue(self):
        """The row's note is kept just before the change is: a run stopped in between leaves the note, not the row."""
        deck = self.deck_row(DECK)
        with mock.patch.object(engine.energy, "pending", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.write()
        self.assertEqual((self.row(deck)["path"], list(self.ledger()["deck_was"])), (DECK, [str(deck)]))
        self.left_alone(deck)

    def copied(self):
        """The USB's library and /Contents as they are now, for another USB: a copied one has the same library id, so
        the same record on the Mac. Returns what plugs the other one of the two in."""
        kept = os.path.join(self.tmp, "copied")
        for d in ("Engine Library", "Contents"):
            if os.path.isdir(os.path.join(self.usb, d)):
                shutil.copytree(os.path.join(self.usb, d), os.path.join(kept, d))

        def plug():
            for d in os.listdir(kept):
                here, there = os.path.join(self.usb, d), os.path.join(kept, d)
                os.rename(here, here + ".away")
                os.rename(there, here)
                os.rename(here + ".away", there)
        return plug

    def test_a_copied_usb_keeps_the_cue_he_set_on_its_own_row(self):
        """The row made The Crate's on one USB, his cue on the same row of the other: that one isn't The Crate's."""
        deck = self.deck_row(DECK)
        plug = self.copied()
        self.write()
        self.assertEqual(self.row(deck)["path"], self.MINE)
        plug()
        self.assertEqual(self.row(deck)["path"], DECK)
        self.left_alone(deck)

    def test_a_copied_usbs_row_of_another_song_never_goes_to_the_decks_file(self):
        """The same row id is another song's there, one The Crate added: thrown back, it goes as any of The Crate's."""
        plug = self.copied()
        file = self.put("Someone - Else.mp3", 2)
        self.write([{"rel": "Someone - Else.mp3", "title": "Else", "artist": "Someone", "length": 205.0}])
        plug()
        deck, _, _ = self.taken_over()
        plug()
        self.assertEqual(self.at("../SoundCloud Sync/Someone - Else.mp3"), [(deck,)])
        self.assertEqual(self.ledger()["deck_was"][str(deck)]["path"], DECK)
        self.assertTrue(os.path.isfile(os.path.join(self.usb, DECK[3:])))
        os.rename(file, os.path.join(self.tmp, "else.mp3"))
        engine.usbcopy.trashed(self.dir, engine.place.folder(self.usb), file)
        self.assertIn("1 taken out", self.write([self.song]))
        self.assertEqual(self.q("SELECT path, title FROM Track"), [(self.MINE, "CyberStep")])

    def test_both_files_gone_the_row_goes_as_any_of_the_crates(self):
        deck, _, _ = self.taken_over()
        self.trash()
        os.rename(os.path.join(self.usb, DECK[3:]), os.path.join(self.tmp, "decks.mp3"))
        self.assertIn("1 taken out", self.write([self.other]))
        self.assertEqual(self.q("SELECT filename FROM Track"), [("Someone - Else.mp3",)])
        self.assertNotIn("deck_was", self.ledger())

    def test_a_deck_file_read_in_again_since_takes_his_places(self):
        """Another row at the deck's own file by then: that one gets what he gave the row that goes."""
        deck, _, friday = self.taken_over()
        self.do("INSERT INTO Track (path, filename, title, artist, length, isAnalyzed, rating) VALUES "
                "(?, 'CyberStep.mp3', 'CyberStep', 'Emrys', 204, 0, 0)", DECK)
        again = self.at(DECK)[0][0]
        self.trash()
        self.assertIn("1 taken out", self.write([self.other]))
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertEqual((self.bass(), self.q("SELECT trackId FROM PlaylistEntity WHERE listId=?", friday)),
                         (["CyberStep.mp3"], [(again,)]))
        self.assertEqual(self.q("SELECT rating FROM Track WHERE id=?", again), [(3,)])

    def test_a_run_stopped_once_the_row_was_made_the_crates_still_knows_the_decks_file(self):
        real, calls = engine.ledger.keep, []

        def keep(d, key, lib, **kw):
            calls.append(key)
            if len(calls) > 1:  # (the first is just before the change is kept)
                raise OSError("stopped")
            return real(d, key, lib, **kw)
        with mock.patch.object(engine.ledger, "keep", keep), self.assertRaises(OSError):
            self.taken_over()
        deck = self.at(self.MINE)[0][0]
        self.trash()
        self.write([self.other])
        self.assertEqual((self.at(DECK), self.bass()), ([(deck,)], ["CyberStep.mp3"]))

    def test_the_decks_own_tags_are_never_blanked(self):
        """The Crate has no genre or tempo for the song: the deck's stay, on the first sync and the ones after."""
        deck = self.deck_row(DECK)
        self.do("UPDATE Track SET genre='Riddim', bpm=140, bpmAnalyzed=140.0")
        song = {k: v for k, v in self.song.items() if k != "genres"}
        for _ in range(2):
            self.write([song])
            r = self.row(deck)
            self.assertEqual((r["path"], r["genre"], r["bpm"], r["bpmAnalyzed"]), (self.MINE, "Riddim", 140, 140.0))

    def test_a_copy_with_its_own_grid_or_another_song_leaves_the_crate_its_own_row(self):
        kept = [self.deck_row(DECK, beat=b"his grid"),  # (a grid of its own: his work)
                self.deck_row("../Contents/Emrys/Main/CyberStep.mp3"),  # (a main cue he set, below)
                self.deck_row("../Contents/Emrys/CyberStep/CyberStep VIP.mp3", title="CyberStep (VIP)"),
                self.deck_row("../Contents/Other/CyberStep.mp3", artist="Somebody Else"),
                self.deck_row("../Contents/Emrys/Long/CyberStep.mp3", length=209)]  # (4 seconds longer)
        self.do("UPDATE PerformanceData SET quickCues=? WHERE trackId=?", MAIN, kept[1])
        before = [self.q("SELECT * FROM Track WHERE id=?", t) for t in kept]
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual(len(mine), 1)
        self.assertEqual(self.crate_list(), [mine[0][0]])
        self.assertEqual([self.q("SELECT * FROM Track WHERE id=?", t) for t in kept], before)

    def test_a_sync_never_makes_the_two_one(self):
        deck, _ = self.two()
        said = self.write([self.song, self.other])
        self.assertNotIn("twice", said or "")
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])

    def test_the_dry_run_lists_them_and_changes_nothing(self):
        deck, deck2 = self.two()
        with open(self.db, "rb") as f:
            was = f.read()
        got = engine.copies_of(self.usb)
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        self.assertEqual([(g["deck"], g["lists"]) for g in got], [(deck, ["Bass"]), (deck2, ["Bass"])])
        self.assertEqual((got[0]["crate"], got[0]["title"], got[0]["artist"], got[0]["deck_file"], got[0]["crate_file"]),
                         (crate, "CyberStep", "Emrys", DECK[3:], "SoundCloud Sync/Emrys - CyberStep.mp3"))
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), was)
        self.assertEqual(engine.copies_of(os.path.join(self.tmp, "nothing")), [])

    def test_one_made_one_then_put_back(self):
        deck, deck2 = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        cols = dict(zip([c for (_, c, *_) in self.q("PRAGMA table_info(Track)")],
                        self.q("SELECT * FROM Track WHERE id=?", deck)[0]))
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        self.assertEqual((got["merged"], got["why"]), ([(deck, crate)], ""))
        self.assertTrue(os.path.isfile(got["backup"]))  # (the library copied to the Mac first)
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck2))  # (only the one picked)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])  # (his list: the same song, same spot)
        self.assertEqual(self.q("SELECT rating FROM Track WHERE id=?", crate), [(3,)])
        self.assertTrue(os.path.isfile(os.path.join(self.usb, DECK[3:])))  # (its file stays, untouched)
        self.assertEqual([g["deck"] for g in engine.copies_of(self.usb)], [deck2])
        back = engine.unmerge(self.usb, self.backups, got["undo"])
        self.assertEqual(back, {"back": 1, "why": ""})
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])
        now = dict(zip(cols, self.q("SELECT * FROM Track WHERE path=?", DECK)[0]))
        self.assertEqual({c: v for c, v in now.items() if c != "id"}, {c: v for c, v in cols.items() if c != "id"})
        self.assertEqual(self.q("SELECT rating FROM Track WHERE id=?", crate), [(0,)])
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["why"], "that merge's Undo is no longer kept")

    def test_its_own_changes_are_never_read_as_a_decks_cue_edit(self):
        """engineseen: each change made here is noted just before it (the deck's own, up to then) and as The Crate's
        just after it, by row (a row put back by the row it was), so no stamp of its own reads as a deck's edit."""
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        calls = []
        with mock.patch("engineseen.note", lambda d, usb: calls.append("note")), \
                mock.patch("engineseen.ours", lambda d, usb, tids, fresh=(), at=None: calls.append(("ours", tids))):
            got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
            engine.unmerge(self.usb, self.backups, got["undo"])
            back = self.at(DECK)[0][0]
            self.write()
        self.assertEqual(calls[:4], ["note", ("ours", [crate]), "note", ("ours", {back: deck})])
        self.assertEqual((calls[4], calls[-1][0]), ("note", "ours"))

    def stamps(self):
        """Engine DJ's own triggers (as in a real library): a change to a track's tags or its cues stamps its
        lastEditTime with the time now."""
        con = sqlite3.connect(self.db, isolation_level=None)
        con.executescript("""
            CREATE TRIGGER trigger_after_update_only_Track_timestamp AFTER UPDATE OF length, bpm, year, filename,
                bitrate, bpmAnalyzed, albumArtId, title, artist, album, genre, comment, label, composer, remixer, key,
                rating, albumArt, fileType, isAnalyzed, isBeatgridLocked, explicitLyrics ON Track FOR EACH ROW
            BEGIN UPDATE Track SET lastEditTime = strftime('%s') WHERE ROWID=NEW.ROWID; END;
            CREATE TRIGGER trigger_PerformanceData_after_update_Track_timestamp AFTER UPDATE OF trackData, isAnalyzed,
                overviewWaveFormData, beatData, quickCues, loops, activeOnLoadLoops ON PerformanceData FOR EACH ROW
            BEGIN UPDATE Track SET lastEditTime = strftime('%s') WHERE id = NEW.trackId; END;""")
        con.close()

    def test_its_own_merge_never_reads_as_a_deck_edit_on_the_next_sync(self):
        """Engine stamps The Crate's row (its rating, its play history) when a copy is made one with it: the next
        sync still has its cues from when they last changed, even with nothing noted before (a new install)."""
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET lastEditTime=1000 WHERE id=?", (crate,))  # (its cues: last changed then)
        con.close()
        self.stamps()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "engine-seen.json")))  # (nothing noted yet)
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        self.assertEqual(got["merged"], [(deck, crate)])
        self.assertGreater(self.q("SELECT lastEditTime FROM Track WHERE id=?", crate)[0][0], 1000)  # (stamped)
        self.assertEqual(self.seen()[crate], 1000.0)

    def test_its_own_unmerge_never_reads_as_a_deck_edit_on_the_next_sync(self):
        """The deck copy's row put back (a new id) keeps the time its cues last changed on the deck, as noted before
        the merge; never the stamp a write of The Crate's left on the row it was."""
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET lastEditTime=1000 WHERE id=?", (deck,))  # (the deck's cue edit)
        con.close()
        self.assertEqual(self.seen()[deck], 1000.0)
        con = sqlite3.connect(self.db, isolation_level=None)  # (a later write of The Crate's stamped the row)
        con.execute("UPDATE Track SET lastEditTime=5000 WHERE id=?", (deck,))
        con.close()
        self.assertEqual(self.seen()[deck], 1000.0)
        mine = self.seen()[crate]
        self.stamps()
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 1)
        back = self.at(DECK)[0][0]
        self.assertNotEqual(back, deck)
        self.assertEqual(self.seen()[back], 1000.0)
        self.assertEqual(self.seen()[crate], mine)  # (The Crate's row: its rating put back, its time as it was)

    def test_all_made_one_one_already_in_the_list_not_put_twice(self):
        deck, deck2 = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        con = sqlite3.connect(self.db, isolation_level=None)  # (The Crate's row is in "Bass" too, first)
        lid = con.execute("SELECT id FROM Playlist WHERE title='Bass'").fetchone()[0]
        head = con.execute("SELECT id FROM PlaylistEntity WHERE listId=? AND id NOT IN (SELECT nextEntityId FROM "
                           "PlaylistEntity WHERE listId=?)", (lid, lid)).fetchone()[0]
        con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES (?, ?, 'u-1', ?, 0)", (lid, crate, head))
        con.close()
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "CyberStep.mp3", "Else.mp3"])
        got = engine.merge_copies(self.usb, self.backups)
        self.assertEqual(sorted(d for d, _ in got["merged"]), [deck, deck2])
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Someone - Else.mp3"])
        self.assertEqual(engine.copies_of(self.usb), [])
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 2)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "CyberStep.mp3", "Else.mp3"])

    def test_one_changed_since_or_engine_open_is_left_alone(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        with mock.patch("usbsongs.running", lambda app: True):
            got = engine.merge_copies(self.usb, self.backups)
        self.assertEqual((got["merged"], got["why"]), ([], "Engine DJ is open on this Mac"))
        con = sqlite3.connect(self.db, isolation_level=None)  # (he set a cue on the deck's copy since the list)
        con.execute("UPDATE PerformanceData SET beatData=? WHERE trackId=?", (b"his grid", deck))
        con.close()
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        self.assertEqual(got["merged"], [])
        self.assertIn("changed since", got["why"])
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))

    def analysed(self, tid):
        """The deck analysed its row since, and he set a grid on it."""
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET isAnalyzed=1 WHERE id=?", (tid,))
        con.execute("UPDATE PerformanceData SET beatData=? WHERE trackId=?", (b"his grid", tid))
        con.close()

    def test_a_song_thrown_back_after_it_was_made_one_gives_his_lists_back_to_the_deck_copy(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])
        os.remove(os.path.join(self.usb, "SoundCloud Sync", "Emrys - CyberStep.mp3"))  # (The Crate threw it back)
        with mock.patch("usbcopy.took", lambda d, dest, at: at == "Emrys - CyberStep.mp3"):
            self.assertIn("1 taken out", self.write([self.other]))
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE id=?", crate))
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])  # (his list keeps it: the deck's file is there)
        self.assertEqual(self.q("SELECT rating, isAnalyzed FROM Track WHERE path=?", DECK), [(3, 0)])
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 0)  # (back already)
        self.assertEqual((self.bass(), len(self.at(DECK))), (["CyberStep.mp3", "Else.mp3"], 1))

    def test_a_song_thrown_back_whose_deck_copy_the_deck_read_in_again_passes_its_places_to_that_row(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        again = self.deck_row(DECK)  # (the deck read its file in again since, and he put it in "Bass" too)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3", "CyberStep.mp3"])
        os.remove(os.path.join(self.usb, "SoundCloud Sync", "Emrys - CyberStep.mp3"))
        with mock.patch("usbcopy.took", lambda d, dest, at: at == "Emrys - CyberStep.mp3"):
            self.assertIn("1 taken out", self.write([self.other]))
        self.assertEqual(self.at(DECK), [(again,)])
        self.assertEqual(self.bass(), ["Else.mp3", "CyberStep.mp3"])  # (never twice in one list)

    def add_to(self, title, tid):
        """His own list made on the deck since (top level), holding one row."""
        con = sqlite3.connect(self.db, isolation_level=None)
        lid = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                          "isExplicitlyExported) VALUES (?, 0, 1, 0, 0, 1)", (title,)).lastrowid
        con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES (?, ?, 'u-1', 0, 0)", (lid, tid))
        con.close()
        return lid

    def prepared(self):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("CREATE TABLE IF NOT EXISTS PreparelistEntity (id INTEGER PRIMARY KEY AUTOINCREMENT, trackId "
                    "INTEGER REFERENCES Track (id) ON DELETE CASCADE, trackNumber INTEGER)")
        con.close()

    def throw_back(self):
        os.remove(os.path.join(self.usb, "SoundCloud Sync", "Emrys - CyberStep.mp3"))  # (The Crate threw it back)
        with mock.patch("usbcopy.took", lambda d, dest, at: at == "Emrys - CyberStep.mp3"):
            self.assertIn("1 taken out", self.write([self.other]))

    def test_a_song_thrown_back_after_it_was_made_one_keeps_what_he_gave_it_since(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        friday = self.add_to("Friday", crate)  # (since the merge: a list of his, his cues, a new rating)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (?, ?) ON CONFLICT(trackId) DO UPDATE "
                    "SET quickCues=excluded.quickCues", (crate, b"HIS CUES"))
        con.execute("UPDATE Track SET rating=5 WHERE id=?", (crate,))
        con.close()
        self.throw_back()
        back = self.at(DECK)[0][0]
        self.assertEqual(self.q("SELECT trackId FROM PlaylistEntity WHERE listId=?", friday), [(back,)])
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])
        self.assertEqual(self.q("SELECT quickCues FROM PerformanceData WHERE trackId=?", back), [(b"HIS CUES",)])
        self.assertEqual(self.q("SELECT rating FROM Track WHERE id=?", back), [(5,)])
        self.assertNotIn(back, self.crate_list())  # (The Crate's own list: the song left it)

    def test_a_song_thrown_back_leaves_the_deck_copys_own_cues_as_they_are(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        again = self.deck_row(DECK, beat=b"his grid")  # (the deck read it in again, and he set a grid on it)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (?, ?) ON CONFLICT(trackId) DO UPDATE "
                    "SET quickCues=excluded.quickCues", (crate, b"OTHER CUES"))
        con.close()
        self.throw_back()
        self.assertEqual(self.q("SELECT beatData, quickCues FROM PerformanceData WHERE trackId=?", again),
                         [(b"his grid", EMPTY)])

    def test_an_undo_that_puts_nothing_back_keeps_its_record_and_a_throw_back_still_keeps_his_list(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        con = sqlite3.connect(self.db, isolation_level=None)  # (the deck read its file in again, in no list)
        again = con.execute("INSERT INTO Track (path, filename, title, artist, length, isAnalyzed, rating) VALUES "
                            "(?, 'CyberStep.mp3', 'CyberStep', 'Emrys', 204, 0, 0)", (DECK,)).lastrowid
        con.close()
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"]), {"back": 0, "why": ""})
        self.assertIn(got["undo"], engine._merged(self.dir))  # (kept: nothing came back)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])
        self.throw_back()
        self.assertEqual(self.at(DECK), [(again,)])
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])  # (his list keeps the song, same spot)

    def test_an_undo_keeps_the_part_not_put_back(self):
        deck, deck2 = self.two()
        got = engine.merge_copies(self.usb, self.backups)
        self.assertEqual(len(got["merged"]), 2)
        con = sqlite3.connect(self.db, isolation_level=None)  # (one of the two read in again by the deck)
        con.execute("INSERT INTO Track (path, filename, title, artist, length, isAnalyzed, rating) VALUES "
                    "(?, 'CyberStep.mp3', 'CyberStep', 'Emrys', 204, 0, 0)", (DECK,))
        con.close()
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 1)
        rows = engine._merged(self.dir)[got["undo"]]["rows"]
        self.assertEqual([r["track"]["path"] for r in rows], [DECK])  # (only the one not back yet)

    def test_a_song_prepared_again_after_it_was_made_one_is_prepared_once(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        self.prepared()
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("INSERT INTO PreparelistEntity (trackId, trackNumber) VALUES (?, 1)", (deck,))
        con.close()
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        again = self.deck_row(DECK)  # (the deck read its file in again since, and he prepared it)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("INSERT INTO PreparelistEntity (trackId, trackNumber) VALUES (?, 2)", (again,))
        con.close()
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 0)
        self.throw_back()
        self.assertEqual(self.q("SELECT trackId FROM PreparelistEntity"), [(again,)])

    def test_the_prepare_list_never_holds_a_song_twice_after_an_undo(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        self.prepared()
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("INSERT INTO PreparelistEntity (trackId, trackNumber) VALUES (?, 1)", (deck,))
        con.close()
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        row = engine._merged(self.dir)[got["undo"]]["rows"][0]
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("PRAGMA foreign_keys=ON")
        tid = con.execute("INSERT INTO Track (path, title) VALUES ('../Contents/x.mp3', 'x')").lastrowid
        con.execute("INSERT INTO PreparelistEntity (trackId, trackNumber) VALUES (?, 3)", (tid,))
        engine._put_prep(con, tid, crate, row["prep"][0])  # (a row prepared already gets no second spot)
        self.assertEqual(con.execute("SELECT count(*) FROM PreparelistEntity WHERE trackId=?", (tid,)).fetchone(), (1,))
        self.assertEqual(con.execute("SELECT count(*) FROM PreparelistEntity").fetchone(), (1,))
        con.close()

    def test_a_remembered_deck_row_pointed_at_another_file_is_not_used(self):
        deck = self.deck_row(DECK)
        self.used(deck)
        other = "../Contents/Nobody/Else/Something Else.mp3"  # (the deck's row moved to another song's file)
        os.makedirs(os.path.dirname(os.path.join(self.usb, other[3:])))
        with open(os.path.join(self.usb, other[3:]), "wb") as f:
            f.write(b"\xff\xfb" + b"else" * 700)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET path=?, filename='Something Else.mp3' WHERE id=?", (other, deck))
        con.close()
        self.analysed(deck)  # (no longer bare either: only the one remembered could be used)
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual((len(mine), self.crate_list()), (1, [mine[0][0]]))
        self.assertEqual(self.q("SELECT path FROM Track WHERE id=?", deck), [(other,)])  # (left as it is)
        lib = engine.ledger.one(self.dir, "engine@u-1")
        self.assertNotIn("Emrys - CyberStep.mp3", lib.get("deck_rows") or {})
        self.assertNotIn(str(deck), lib.get("deck_files") or {})

    def sized(self, tid):
        """The deck's row has its file's size, as Engine DJ writes it."""
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET fileBytes=? WHERE id=?", (os.path.getsize(os.path.join(self.usb, DECK[3:])), tid))
        con.close()
        return tid

    def test_a_remembered_deck_row_whose_file_changed_size_and_length_is_not_used(self):
        deck = self.sized(self.deck_row(DECK))
        self.used(deck)
        con = sqlite3.connect(self.db, isolation_level=None)  # (another song's file put at the same path)
        con.execute("UPDATE Track SET fileBytes=99, length=300 WHERE id=?", (deck,))
        con.close()
        self.analysed(deck)
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual((len(mine), self.crate_list()), (1, [mine[0][0]]))

    def test_a_remembered_deck_row_with_no_file_kept_is_not_taken_as_it_is(self):
        deck = self.sized(self.deck_row(DECK))
        self.used(deck)
        data = engine.ledger.load(self.dir)  # (a record with the row and no file kept for it)
        data["engine@u-1"].pop("deck_files", None)
        engine.ledger.save(self.dir, data)
        other = "../Contents/Nobody/Else/Something Else.mp3"  # (the deck has since pointed it at another file)
        os.makedirs(os.path.dirname(os.path.join(self.usb, other[3:])))
        with open(os.path.join(self.usb, other[3:]), "wb") as f:
            f.write(b"\xff\xfb" + b"else" * 700)
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET path=?, filename='Something Else.mp3' WHERE id=?", (other, deck))
        con.close()
        self.analysed(deck)
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual(len(mine), 1)  # (The Crate's own row: the one remembered isn't taken as it is)
        self.assertEqual(self.crate_list(), [mine[0][0]])
        self.assertEqual(self.q("SELECT path FROM Track WHERE id=?", deck), [(other,)])  # (left as it is)

    def test_a_remembered_row_at_another_file_still_bare_becomes_the_crates(self):
        deck = self.used(self.sized(self.deck_row(DECK)))
        moved = "../Contents/Emrys/CyberStep/CyberStep (1).mp3"  # (the deck pointed it at its own second file)
        shutil.copy2(os.path.join(self.usb, DECK[3:]), os.path.join(self.usb, moved[3:]))
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET path=?, filename='CyberStep (1).mp3' WHERE id=?", (moved, deck))
        con.close()
        self.write()  # (no longer the one remembered, but bare and the same song for sure)
        self.is_crates(deck)

    def test_a_remembered_deck_row_stays_through_any_rename_of_the_song(self):
        deck = self.sized(self.deck_row(DECK, title="Emrys", artist="CyberStep"))  # (both named the wrong way round)
        self.song = dict(self.song, title="Emrys", artist="CyberStep")
        self.used(deck)
        self.analysed(deck)  # (his grid on it now)
        for title, artist in (("CyberStep", "Emrys"),  # (The Crate puts its name the right way round)
                              ("CyberStep (GRiZ Flip)", "Emrys, Someone")):  # (another version's name, by mistake)
            self.song = dict(self.song, title=title, artist=artist)
            self.write()
            self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))
        con = sqlite3.connect(self.db, isolation_level=None)  # (a tag of his written into the deck's file: its size)
        con.execute("UPDATE Track SET fileBytes=fileBytes+512, title='CyberStep (my edit)' WHERE id=?", (deck,))
        con.close()
        self.write()
        self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))
        self.assertEqual(self.bass(), ["CyberStep.mp3"])

    def test_undo_puts_every_list_place_back(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        con = sqlite3.connect(self.db, isolation_level=None)  # (its place in "Bass" left the list since)
        con.execute("DELETE FROM PlaylistEntity WHERE trackId=? AND listId=(SELECT id FROM Playlist WHERE "
                    "title='Bass')", (crate,))
        con.close()
        self.assertEqual(self.bass(), ["Else.mp3"])
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 1)
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])

    def test_the_deck_row_used_is_followed_through_a_rename_and_a_run_it_was_missing(self):
        deck = self.used(self.deck_row(DECK))
        self.analysed(deck)  # (no longer bare: only the one used before may be used)
        old = os.path.join(self.usb, "SoundCloud Sync", "Emrys - CyberStep.mp3")
        new = os.path.join(self.usb, "SoundCloud Sync", "Emrys - CyberStep (Original Mix).mp3")
        os.rename(old, new)  # (renamed in The Crate)
        s = dict(self.song, rel="Emrys - CyberStep (Original Mix).mp3", was="Emrys - CyberStep.mp3")
        self.write([s])
        self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))
        s.pop("was")
        os.rename(new, new + ".away")  # (its file off the USB for one run)
        self.write([s])
        os.rename(new + ".away", new)
        self.write([s])
        self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))
        self.assertEqual(self.bass(), ["CyberStep.mp3"])

    def test_a_deck_row_whose_file_is_gone_is_never_used(self):
        deck = self.deck_row(DECK)
        os.remove(os.path.join(self.usb, DECK[3:]))
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual((len(mine), self.crate_list()), (1, [mine[0][0]]))
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))  # (the deck's row as it was)
        self.assertEqual(engine.copies_of(self.usb), [])  # (not offered to make one either)
        with open(os.path.join(self.usb, DECK[3:]), "wb") as f:  # (its file back on the USB)
            f.write(b"\xff\xfb" + b"deck" * 900)
        self.assertEqual([g["deck"] for g in engine.copies_of(self.usb)], [deck])

    def test_undo_on_another_version_of_the_library_changes_nothing(self):
        deck, _ = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        got = engine.merge_copies(self.usb, self.backups, [(deck, crate)])
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Information SET schemaVersionMajor=4")
        con.close()
        back = engine.unmerge(self.usb, self.backups, got["undo"])
        self.assertEqual(back, {"back": 0, "why": "this Engine library is version 4; The Crate knows version 3"})
        self.assertFalse(self.at(DECK))
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Information SET schemaVersionMajor=3")
        con.close()
        self.assertEqual(engine.unmerge(self.usb, self.backups, got["undo"])["back"], 1)  # (its Undo still kept)

    def test_an_undo_that_cant_be_saved_leaves_the_library_as_it_was(self):
        deck, _ = self.two()
        with mock.patch.object(engine, "_keep_merged", mock.Mock(side_effect=OSError("disk full"))):
            got = engine.merge_copies(self.usb, self.backups)
        self.assertEqual((got["merged"], got["undo"], got["why"]), ([], "", "disk full"))
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])

    def test_a_failed_check_says_why(self):
        real = sqlite3.connect

        class Con:  # (the library's check fails after the change)
            def __init__(self, *a, **k):
                self.c = real(*a, **k)

            def execute(self, sql, *a):
                return self.c.execute("SELECT 'bad'" if sql.startswith("PRAGMA integrity_check") else sql, *a)

            def __getattr__(self, n):
                return getattr(self.c, n)

        with mock.patch.object(engine.sqlite3, "connect", Con):
            with self.assertRaisesRegex(RuntimeError, "didn't pass its check"):
                self.write()
        self.assertFalse(self.q("SELECT 1 FROM Track"))  # (put back as it was)


class Copied(Lib):
    """The library's copy on the Mac and its putting back (engine.backup, engine.restore): sqlite's own copy, so a
    change still in m.db-wal (Engine DJ or a player that kept it open) is in it, never a bare file copy."""

    def wal(self):
        """The library in WAL mode, a change of the deck's (deck2 rated 5) still only in its -wal: held open by a
        player, nothing checkpointed."""
        deck, deck2 = self.two()
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.close()
        held = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(held.close)
        held.execute("PRAGMA wal_autocheckpoint=0")
        held.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        held.execute("UPDATE Track SET rating=5 WHERE id=?", (deck2,))
        self.assertGreater(os.path.getsize(self.db + "-wal"), 0)
        return deck, deck2, held

    def header(self, path):
        with open(path, "rb") as f:
            return f.read(20)[18:]

    def test_the_copy_holds_a_change_still_in_the_wal(self):
        _, deck2, _ = self.wal()
        saved = engine.backup(self.db, self.backups, "USB")
        con = sqlite3.connect(saved)
        try:
            self.assertEqual(con.execute("SELECT rating FROM Track WHERE id=?", (deck2,)).fetchone(), (5,))
        finally:
            con.close()
        self.assertEqual(self.header(saved), b"\x01\x01")  # (one file of its own, never left in WAL mode)
        self.assertEqual([f for f in os.listdir(self.backups) if not f.endswith(".db")], [])  # (no -wal or -shm)

    def test_a_failed_check_puts_back_the_library_with_what_was_in_the_wal(self):
        deck, deck2, held = self.wal()
        real = sqlite3.connect

        class Con:  # (the library's check fails after the merge)
            def __init__(self, *a, **k):
                self.c = real(*a, **k)

            def execute(self, sql, *a):
                return self.c.execute("SELECT 'bad'" if sql.startswith("PRAGMA integrity_check") else sql, *a)

            def __getattr__(self, n):
                return getattr(self.c, n)

        with mock.patch.object(engine.sqlite3, "connect", Con):
            got = engine.merge_copies(self.usb, self.backups)
        self.assertIn("didn't pass its check", got["why"])
        self.assertEqual(self.q("SELECT rating FROM Track WHERE id=?", deck2), [(5,)])  # (the deck's change kept)
        self.assertEqual(held.execute("SELECT rating FROM Track WHERE id=?", (deck2,)).fetchone(), (5,))
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))  # (the merge taken back)
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])
        self.assertEqual(self.q("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.header(self.db), b"\x02\x02")  # (still the WAL library it was)

    def test_a_library_without_a_wal_stays_that_way(self):
        deck, _ = self.two()
        saved = engine.backup(self.db, self.backups, "USB")
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("DELETE FROM Track WHERE id=?", (deck,))
        con.close()
        engine.restore(saved, self.db)
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertEqual((self.header(saved), self.header(self.db)), (b"\x01\x01", b"\x01\x01"))
        self.assertFalse(os.path.exists(self.db + "-wal"))
        with self.assertRaisesRegex(RuntimeError, "missing"):  # (no copy: the library left as it is)
            engine.restore(saved + "-gone", self.db)
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))

    def test_a_library_too_broken_to_copy_into_has_its_wal_moved_aside_first(self):
        deck, _ = self.two()
        saved = engine.backup(self.db, self.backups, "USB")
        with open(self.db, "wb") as f:
            f.write(b"not a library " * 300)
        with open(self.db + "-wal", "wb") as f:
            f.write(b"left over" * 50)
        engine.restore(saved, self.db)
        self.assertFalse(os.path.exists(self.db + "-wal"))
        with open(saved + ".was-wal", "rb") as f:  # (moved beside the copy, never deleted)
            self.assertEqual(f.read(), b"left over" * 50)
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", deck))
        self.assertEqual(self.q("PRAGMA integrity_check"), [("ok",)])


class Played(Lib):
    """A deck copy he played (Engine DJ's play history: isPlayed, timeLastPlayed, playedIndicator)."""

    def play(self, tid, when, mark):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET isPlayed=1, timeLastPlayed=?, playedIndicator=? WHERE id=?", (when, mark, tid))
        con.close()

    def played(self, tid):
        return self.q("SELECT isPlayed, timeLastPlayed, playedIndicator FROM Track WHERE id=?", tid)[0]

    def test_a_deck_copy_he_played_is_never_taken_as_bare_nor_listed(self):
        deck = self.deck_row(DECK)
        self.play(deck, 1797828329, 42)
        before = self.q("SELECT * FROM Track WHERE id=?", deck)
        self.write()
        mine = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")
        self.assertEqual(len(mine), 1)  # (The Crate's own row; the played one left as it was)
        self.assertEqual(self.crate_list(), [mine[0][0]])
        self.assertEqual(self.q("SELECT * FROM Track WHERE id=?", deck), before)
        self.assertEqual(engine.copies_of(self.usb), [])

    def fold(self, deck, crate):
        con = sqlite3.connect(self.db, isolation_level=None)
        try:
            uuid = con.execute("SELECT uuid FROM Information").fetchone()[0]
            con.execute("BEGIN")
            r = engine._fold(con, uuid, deck, crate)
            con.execute("COMMIT")
            return uuid, r
        finally:
            con.close()

    def put_back(self, uuid, r):
        con = sqlite3.connect(self.db, isolation_level=None)
        try:
            con.execute("BEGIN")
            engine._put_back(con, uuid, r)
            con.execute("COMMIT")
        finally:
            con.close()

    def test_made_one_the_crates_row_takes_its_play_history_and_undo_gives_it_back(self):
        deck, deck2 = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        self.play(deck, 1797828329, 42)
        self.play(crate, 1794820051, 7)  # (played before the deck copy last was)
        uuid, r = self.fold(deck, crate)
        self.assertEqual(self.played(crate), (1, 1797828329, 42))  # (the newer last play, with its mark)
        self.put_back(uuid, r)
        self.assertEqual(self.played(crate), (1, 1794820051, 7))
        self.assertEqual(self.played(self.at(DECK)[0][0]), (1, 1797828329, 42))

    def test_the_crates_newer_play_stays_and_one_played_since_isnt_undone(self):
        deck, deck2 = self.two()
        crate = self.at("../SoundCloud Sync/Emrys - CyberStep.mp3")[0][0]
        self.play(deck, 1794820051, 42)
        self.play(crate, 1797828329, 7)
        uuid, r = self.fold(deck, crate)
        self.assertEqual(self.played(crate), (1, 1797828329, 7))  # (the Crate's own play is the newer)
        crate2 = self.at("../SoundCloud Sync/Someone - Else.mp3")[0][0]
        self.play(deck2, 1797828329, 9)
        uuid, r2 = self.fold(deck2, crate2)
        self.assertEqual(self.played(crate2), (1, 1797828329, 9))  # (never played: it takes the deck copy's)
        self.play(crate2, 1797900000, 11)  # (played again since)
        self.put_back(uuid, r2)
        self.assertEqual(self.played(crate2), (1, 1797900000, 11))


if __name__ == "__main__":
    unittest.main()
