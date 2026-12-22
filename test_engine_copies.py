"""The Engine DJ library on a USB (engine.py), the same song listed twice (Dec 22: Engine DJ read a rekordbox
export in, its copies under /Contents, then The Crate brought the same songs): a song new to the library whose copy
the deck has bare gets no second row; one listed twice already is never made one on a sync, only listed (a dry run)
and made one when asked, backed up first, with Undo; and a library that fails its check after a change says so,
never "closed database". Temp folders only; never a real USB.

    python3 -m unittest test_engine_copies"""
import os, sqlite3, struct, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import engine  # noqa: E402
from test_handmade import ENGINE, Base  # noqa: E402

DECK = "../Contents/Emrys/CyberStep/CyberStep.mp3"
EMPTY = engine.pack(struct.pack(">q", 8) + (b"\0" + struct.pack(">d", -1) + bytes(4)) * 8 + struct.pack(">dBd", 0, 0, 0))


class Copies(Base):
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

    def test_a_new_song_whose_bare_copy_the_deck_has_gets_no_second_row(self):
        deck = self.deck_row(DECK)
        cols = self.q("SELECT * FROM Track WHERE id=?", deck)
        self.write()
        self.assertEqual(self.q("SELECT count(*) FROM Track"), [(1,)])  # (no second row)
        self.assertEqual(self.crate_list(), [deck])  # (The Crate's list uses the deck's row)
        self.assertEqual(self.bass(), ["CyberStep.mp3"])
        self.assertEqual(self.q("SELECT * FROM Track WHERE id=?", deck), cols)  # (its own columns as they were)
        self.assertEqual(self.q("SELECT beatData FROM PerformanceData WHERE trackId=?", deck), [(None,)])
        self.write()
        self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))
        con = sqlite3.connect(self.db, isolation_level=None)  # (the deck analysed it since: still the one it uses)
        con.execute("UPDATE Track SET isAnalyzed=1 WHERE id=?", (deck,))
        con.execute("UPDATE PerformanceData SET beatData=? WHERE trackId=?", (b"his grid", deck))
        con.close()
        self.write()
        self.assertEqual((self.q("SELECT count(*) FROM Track"), self.crate_list()), ([(1,)], [deck]))

    def test_a_copy_with_its_own_grid_or_another_song_leaves_the_crate_its_own_row(self):
        kept = [self.deck_row(DECK, beat=b"his grid"),  # (a grid of its own: his work)
                self.deck_row("../Contents/Emrys/CyberStep/CyberStep VIP.mp3", title="CyberStep (VIP)"),
                self.deck_row("../Contents/Other/CyberStep.mp3", artist="Somebody Else"),
                self.deck_row("../Contents/Emrys/Long/CyberStep.mp3", length=209)]  # (4 seconds longer)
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


if __name__ == "__main__":
    unittest.main()
