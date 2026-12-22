"""The Engine DJ library on a USB (engine.py): a deck's own copy of one of The Crate's songs (Engine DJ reads a
rekordbox export in, its copies under /Contents) is made one with The Crate's row, his playlists kept in place; and a
library that fails its check after a change says so, never "closed database" (Dec 22). Temp folders only; never a
real USB.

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

    def write(self):
        return engine.write(self.usb, [self.song], [("All songs", [self.song])], self.backups)

    def test_the_decks_own_copy_joins_the_crates_row(self):
        gone = self.deck_row(DECK)
        other = self.deck_row("../Contents/Someone/Else/Else.mp3", title="Else", artist="Someone")
        said = self.write()
        self.assertIn("listed twice made one", said)
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE id=?", gone))
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])  # (his list: the same song, same spot)
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", other))
        self.assertEqual(self.q("SELECT rating FROM Track WHERE filename='Emrys - CyberStep.mp3'"), [(3,)])
        self.assertTrue(os.path.isfile(os.path.join(self.usb, DECK[3:])))  # (its file stays, untouched)
        self.assertNotIn("listed twice", self.write() or "")  # (once)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])

    def test_one_already_in_the_list_is_not_put_twice(self):
        self.write()
        con = sqlite3.connect(self.db, isolation_level=None)
        lid = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                          "isExplicitlyExported) VALUES ('Bass', 0, 1, 0, 0, 1)").lastrowid
        mine = con.execute("SELECT id FROM Track WHERE filename='Emrys - CyberStep.mp3'").fetchone()[0]
        con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES (?, ?, 'u-1', 0, 0)", (lid, mine))
        con.close()
        self.deck_row(DECK)  # (the deck's copy comes in later, in the same list)
        self.write()
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3"])

    def test_a_copy_with_its_own_grid_or_another_song_stays(self):
        kept = [self.deck_row(DECK, beat=b"his grid"),  # (a grid of its own: his work, never folded)
                self.deck_row("../Contents/Emrys/CyberStep/CyberStep VIP.mp3", title="CyberStep (VIP)"),
                self.deck_row("../Contents/Other/CyberStep.mp3", artist="Somebody Else"),
                self.deck_row("../Contents/Emrys/Long/CyberStep.mp3", length=209)]  # (4 seconds longer)
        self.assertNotIn("listed twice", self.write() or "")
        for tid in kept:
            self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", tid), tid)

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
