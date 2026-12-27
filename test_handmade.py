"""His hand edits are never undone (ledger.py, usbcopy.py): a song he adds to or takes out of a playlist, even one
inside The Crate's own folder; a list he deletes; a file he moves, renames or deletes on the USB or in the music
folder. Each deck library gets a full writer run after his edits, and what he changed must stay as he left it.
Temp folders only; never the real rekordbox library (REKORDBOX_DB is a scratch path) or a real USB.

    python3 -m unittest test_handmade                                    # Engine, Serato, the USB, the Mac folder
    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_handmade  # also both rekordbox libraries"""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import engine, ledger, layout, twins, usb_tidy, usbcopy  # noqa: E402

ENGINE = """
CREATE TABLE Information (id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT, schemaVersionMajor INTEGER,
  schemaVersionMinor INTEGER, schemaVersionPatch INTEGER, currentPlayedIndiciator INTEGER,
  lastRekordBoxLibraryImportReadCounter INTEGER);
CREATE TABLE AlbumArt (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT, albumArt BLOB);
CREATE TABLE Track (id INTEGER PRIMARY KEY AUTOINCREMENT, playOrder INTEGER, length INTEGER, bpm INTEGER,
  year INTEGER, path TEXT, filename TEXT, bitrate INTEGER, bpmAnalyzed REAL, albumArtId INTEGER, fileBytes INTEGER,
  title TEXT, artist TEXT, album TEXT, genre TEXT, comment TEXT, label TEXT, composer TEXT, remixer TEXT,
  key INTEGER, rating INTEGER, albumArt TEXT, timeLastPlayed DATETIME, isPlayed BOOLEAN, fileType TEXT,
  isAnalyzed BOOLEAN, dateCreated DATETIME, dateAdded DATETIME, isAvailable BOOLEAN,
  isMetadataOfPackedTrackChanged BOOLEAN, isPerfomanceDataOfPackedTrackChanged BOOLEAN, playedIndicator INTEGER,
  isMetadataImported BOOLEAN, pdbImportKey INTEGER, streamingSource TEXT, uri TEXT, isBeatGridLocked BOOLEAN,
  originDatabaseUuid TEXT, originTrackId INTEGER, streamingFlags INTEGER, explicitLyrics BOOLEAN,
  lastEditTime DATETIME, albumArtSourceHash CHAR(40), CONSTRAINT C_path UNIQUE (path),
  FOREIGN KEY (albumArtId) REFERENCES AlbumArt (id) ON DELETE RESTRICT);
CREATE TABLE PerformanceData (trackId INTEGER PRIMARY KEY, trackData BLOB, overviewWaveFormData BLOB,
  beatData BLOB, quickCues BLOB, loops BLOB, thirdPartySourceId INTEGER, activeOnLoadLoops INTEGER,
  FOREIGN KEY(trackId) REFERENCES Track(id) ON DELETE CASCADE ON UPDATE CASCADE);
CREATE TABLE Playlist (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, parentListId INTEGER,
  isPersisted BOOLEAN, nextListId INTEGER, lastEditTime DATETIME, isExplicitlyExported BOOLEAN,
  CONSTRAINT C_NAME_UNIQUE_FOR_PARENT UNIQUE (title, parentListId),
  CONSTRAINT C_NEXT_LIST_ID_UNIQUE_FOR_PARENT UNIQUE (parentListId, nextListId));
CREATE TRIGGER trigger_before_insert_List BEFORE INSERT ON Playlist FOR EACH ROW BEGIN
  UPDATE Playlist SET nextListId = -(1 + nextListId) WHERE nextListId = NEW.nextListId
  AND parentListId = NEW.parentListId; END;
CREATE TRIGGER trigger_after_insert_List AFTER INSERT ON Playlist FOR EACH ROW BEGIN
  UPDATE Playlist SET nextListId = NEW.id WHERE nextListId = -(1 + NEW.nextListId)
  AND parentListId = NEW.parentListId; END;
CREATE TRIGGER trigger_after_delete_List AFTER DELETE ON Playlist FOR EACH ROW BEGIN
  UPDATE Playlist SET nextListId = OLD.nextListId WHERE nextListId = OLD.id;
  DELETE FROM Playlist WHERE parentListId = OLD.id; END;
CREATE TABLE PlaylistEntity (id INTEGER PRIMARY KEY AUTOINCREMENT, listId INTEGER, trackId INTEGER,
  databaseUuid TEXT, nextEntityId INTEGER, membershipReference INTEGER,
  CONSTRAINT C_NAME_UNIQUE_FOR_LIST UNIQUE (listId, databaseUuid, trackId),
  FOREIGN KEY (listId) REFERENCES Playlist (id) ON DELETE CASCADE);
CREATE TRIGGER trigger_before_delete_PlaylistEntity BEFORE DELETE ON PlaylistEntity WHEN OLD.trackId > 0 BEGIN
  UPDATE PlaylistEntity SET nextEntityId = OLD.nextEntityId WHERE nextEntityId = OLD.id AND listId = OLD.listId; END;
INSERT INTO Information (uuid, schemaVersionMajor, schemaVersionMinor) VALUES ('u-1', 3, 0);
"""


def song(rel, *genres):
    return {"rel": rel, "title": os.path.splitext(rel)[0], "artist": "X", "genres": list(genres)}


def his_lists(d):
    """The lists the ledger now holds as his (dj-lists-written.json)."""
    try:
        with open(os.path.join(d, "dj-lists-written.json")) as f:
            data = json.load(f)
    except OSError:
        return set()
    out = set()
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if isinstance(v, dict) and v.get("his") is True:
                    out.add(k)
                walk(v)
    walk(data)
    return out


def ours(d, name):
    """The songs the ledger holds as The Crate's own in the list of that name, in any library."""
    with open(os.path.join(d, "dj-lists-written.json")) as f:
        data = json.load(f)
    return {k for lib in data.values() if isinstance(lib, dict)
            for k in ((lib.get("lists") or {}).get(name) or {}).get("ours", [])}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="crate-hand-")
        self.dir = os.path.join(self.tmp, "app")
        self.src = os.path.join(self.tmp, "music")
        self.usb = os.path.join(self.tmp, "LEXAR")
        self.crate = os.path.join(self.usb, "SoundCloud Sync")
        for p in (self.dir, self.src, self.crate):
            os.makedirs(p)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)  # (its own temp folder: nothing is left behind, in the Trash or anywhere)

    def put(self, rel, n, where=None):
        for base in ([where] if where else [self.src, self.crate]):
            p = os.path.join(base, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"\xff\xfb" + bytes([n]) * (1000 * n))
            os.utime(p, (1_700_000_000 + n, 1_700_000_000 + n))
        return os.path.join(where or self.crate, rel)


class DeckCopies(unittest.TestCase):
    """A deck's own second copy of one of The Crate's lists ("Pop (1)": rekordbox makes one when its two libraries on
    the USB differ) stays until he presses Remove it; a song of his only in the copy joins the real list; songs The
    Crate placed elsewhere since, or he took out of the real list, don't come back."""
    def lib(self):
        return {"made": ["A", "B"], "lists": {"A": {"ours": ["1", "2"], "dropped": ["4"], "last": ["1", "2"]},
                                               "B": {"ours": ["3"], "dropped": [], "last": ["3"]}},
                "order": ["A", "B"]}

    def test_a_deck_copy_stays_and_his_songs_join_the_real_list(self):
        lib = self.lib()
        final, delete = ledger.plan(lib, [("A", ["1", "2"]), ("B", ["3"]), ("A (1)", ["1", "3", "4", "5", "5"])],
                                    [("A", ["1", "2"]), ("B", ["3"])])
        kept = [("A", ["1", "2", "5"]), ("B", ["3"]), ("A (1)", ["1", "3", "4", "5", "5"])]
        self.assertEqual((final, delete), (kept, []))
        self.assertEqual(lib["lists"]["A"]["last"], ["1", "2", "5"])
        self.assertEqual(ledger.plan(lib, final, [("A", ["1", "2"]), ("B", ["3"])]), (kept, []))  # his song stays

    def test_a_song_taken_out_of_the_real_list_does_not_come_back_from_the_copy(self):
        lib, new = self.lib(), [("A", ["1", "2"]), ("B", ["3"])]
        ledger.plan(lib, new + [("A (1)", ["1", "2", "5"])], new)
        final, _ = ledger.plan(lib, [("A", ["1", "2"]), ("B", ["3"]), ("A (1)", ["1", "2", "5"])], new)
        self.assertEqual(dict(final)["A"], ["1", "2"])

    def test_remove_takes_the_copy_off_only_with_the_same_songs(self):
        new = [("A", ["1", "2"]), ("B", ["3"])]
        final, delete = ledger.plan(self.lib(), new + [("A (1)", ["2", "1"])], new, drop=["A (1)"])
        self.assertEqual((final, delete), (new, ["A (1)"]))
        both = new + [("A (1)", ["2", "1", "3"])]
        self.assertEqual(ledger.plan(self.lib(), both, new, drop=["A (1)"]), (both, []))
        self.assertEqual(ledger.plan(self.lib(), new, new, back={"A (1)": ["2", "1"]}), ([("A", ["1", "2"]), ("A (1)", ["2", "1"]), ("B", ["3"])], []))

    def test_his_own_lists_and_the_crates_numbered_lists_stay(self):
        lib = self.lib()
        cur = [("A", ["1", "2"]), ("B", ["3"]), ("Mine (1)", ["1"]), ("C (2)", ["2"])]
        final, delete = ledger.plan(lib, cur, [("A", ["1", "2"]), ("B", ["3"]), ("C (2)", ["2"])])
        self.assertEqual(delete, [])
        self.assertIn(("Mine (1)", ["1"]), final)
        self.assertIn(("C (2)", ["2"]), final)

    def test_the_first_run_touches_nothing(self):
        final, delete = ledger.plan({}, [("A", ["1"]), ("A (1)", ["9"])], [("A", ["1"])])
        self.assertEqual(delete, [])
        self.assertIn(("A (1)", ["9"]), final)


class EngineHand(Base):
    def setUp(self):
        super().setUp()
        self.db = engine.db_path(self.usb)
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        con.executescript(ENGINE)
        con.close()
        self.backups = os.path.join(self.dir, "dj-backups")
        self.s = {r: song(r, g) for r, g in (("a.mp3", "House"), ("b.mp3", "House"), ("c.mp3", "Techno"),
                                             ("d.mp3", "House"))}
        for n, r in enumerate(["a.mp3", "b.mp3", "c.mp3", "d.mp3"], 1):
            self.put(r, n)

    def write(self, rels):
        songs = [self.s[r] for r in rels]
        lists = [("All songs", songs), ("JL", [s for s in songs if s["rel"] in ("a.mp3", "b.mp3", "d.mp3")]),
                 ("House", [s for s in songs if "House" in s["genres"]]),
                 ("Techno", [s for s in songs if "Techno" in s["genres"]])]
        return engine.write(self.usb, songs, lists, self.backups)

    def q(self, sql, *a):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(sql, a).fetchall()
        finally:
            con.close()

    def tid(self, name):
        return self.q("SELECT id FROM Track WHERE filename=?", name)[0][0]

    def members(self, title, parent=None):
        con = sqlite3.connect(self.db)
        try:
            top = parent if parent is not None else con.execute(
                "SELECT id FROM Playlist WHERE title=? AND parentListId=0", (engine.FOLDER,)).fetchone()[0]
            lid = con.execute("SELECT id FROM Playlist WHERE title=? AND parentListId=?", (title, top)).fetchone()[0]
            ents = con.execute("SELECT id, nextEntityId, trackId FROM PlaylistEntity WHERE listId=?", (lid,)).fetchall()
            t = {e: x for e, _, x in ents}
            names = dict(con.execute("SELECT id, filename FROM Track"))
            return [names[t[e]] for e in engine.chain([(e, n) for e, n, _ in ents])]
        finally:
            con.close()

    def titles(self):
        top = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=0", engine.FOLDER)[0][0]
        return [dict(self.q("SELECT id, title FROM Playlist"))[i]
                for i in engine.chain(self.q("SELECT id, nextListId FROM Playlist WHERE parentListId=?", top))]

    def his(self, sql, *a):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("PRAGMA foreign_keys=ON")  # (as a deck keeps them)
        con.execute(sql, a)
        con.close()

    def add(self, title, name, parent=None):
        """He adds a song at the end of a list (as a deck does: the last one points to it)."""
        top = parent if parent is not None else self.q(
            "SELECT id FROM Playlist WHERE title=? AND parentListId=0", engine.FOLDER)[0][0]
        lid = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=?", title, top)[0][0]
        con = sqlite3.connect(self.db, isolation_level=None)
        e = con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                        "VALUES (?, ?, 'u-1', 0, 0)", (lid, self.tid(name))).lastrowid
        con.execute("UPDATE PlaylistEntity SET nextEntityId=? WHERE listId=? AND nextEntityId=0 AND id<>?", (e, lid, e))
        con.close()

    def drop(self, title, name):
        top = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=0", engine.FOLDER)[0][0]
        lid = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=?", title, top)[0][0]
        self.his("DELETE FROM PlaylistEntity WHERE listId=? AND trackId=?", lid, self.tid(name))

    def test_his_playlist_edits_stay(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "b.mp3"])
        # his own list outside The Crate's folder, and one inside it
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Mine', 0, 1, 0, 0, 1)")
        self.add("Mine", "a.mp3", parent=0)
        top = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=0", engine.FOLDER)[0][0]
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Warm up', ?, 1, 0, 0, 1)", top)
        self.add("Warm up", "b.mp3")
        self.add("JL", "c.mp3")      # he adds to The Crate's own list
        self.drop("JL", "b.mp3")     # and takes one out
        self.drop("House", "a.mp3")
        self.his("DELETE FROM Playlist WHERE title='Techno' AND parentListId=?", top)  # deletes a list
        before = self.titles()
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])  # a full run, with a new song
        self.assertEqual(self.members("JL"), ["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("House"), ["b.mp3", "d.mp3"])
        self.assertEqual(self.members("Warm up"), ["b.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3"])
        self.assertEqual(self.members("All songs"), ["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.titles(), before)  # Techno not made again; his order kept
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])  # and again: nothing moves
        self.assertEqual(self.members("JL"), ["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("House"), ["b.mp3", "d.mp3"])

    def test_file_moved_renamed_or_deleted_on_the_usb(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        a, b = self.tid("a.mp3"), self.tid("b.mp3")
        os.rename(os.path.join(self.crate, "a.mp3"), os.path.join(self.crate, "my a.mp3"))  # renamed in Finder
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.tmp, "b.mp3"))  # deleted in Finder
        said = self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertIn("PROBLEM", said)
        self.assertEqual(self.q("SELECT path FROM Track WHERE id=?", a)[0][0], "../SoundCloud Sync/my a.mp3")
        self.assertTrue(self.q("SELECT 1 FROM Track WHERE id=?", b))  # kept, and in its lists
        self.assertIn("my a.mp3", self.members("JL"))
        self.assertIn("b.mp3", self.members("JL"))
        self.assertNotIn("PROBLEM", self.write(["a.mp3", "b.mp3", "c.mp3"]) or "")  # said once
        # a file The Crate itself took off (thrown back on the page): its row goes
        usb_tidy.trash(self.crate, os.path.join(self.crate, "c.mp3"), self.dir)
        self.s["a.mp3"]["at"] = "my a.mp3"  # (where dj.place finds it by the USB record)
        self.write(["a.mp3", "b.mp3"])
        self.assertEqual(self.q("SELECT path FROM Track WHERE id=?", a)[0][0], "../SoundCloud Sync/my a.mp3")
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE filename='c.mp3'"))

    def test_the_copy_that_stays_takes_his_playlist_places(self):
        # the same song twice (twins.py): b went, d stays; b's place in his list passes to d, same spot
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Mine', 0, 1, 0, 0, 1)")
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Mine", r, parent=0)
        self.his("UPDATE Track SET rating=80 WHERE filename='b.mp3'")
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.q("SELECT rating FROM Track WHERE filename='d.mp3'"), [(80,)])
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE filename='b.mp3'"))

    def test_a_list_in_the_crates_folder_keeps_the_copy_that_stays_at_its_spot(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        top = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=0", engine.FOLDER)[0][0]
        last = self.q("SELECT id FROM Playlist WHERE parentListId=? AND nextListId=0", top)[0][0]
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Warm up', ?, 1, 0, 0, 1)", top)
        warm = self.q("SELECT id FROM Playlist WHERE title='Warm up'")[0][0]
        self.his("UPDATE Playlist SET nextListId=? WHERE id=?", warm, last)
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Warm up", r)
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Warm up"), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])
        self.assertEqual(his_lists(self.dir), set())  # the handover is no edit of his
        self.assertIn(str(self.tid("d.mp3")), ours(self.dir, "JL"))  # and the copy that stays is The Crate's there

    def test_a_copy_waits_for_the_copy_that_stays(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Mine', 0, 1, 0, 0, 1)")
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Mine", r, parent=0)
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        d = os.path.join(self.crate, "d.mp3")
        shutil.move(d, d + ".away")
        self.write(["a.mp3", "c.mp3", "d.mp3"])  # d isn't copied to the USB yet: b's row keeps its place
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "b.mp3", "c.mp3"])
        shutil.move(d + ".away", d)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE filename='b.mp3'"))

    def test_a_copy_whose_kept_copy_left_the_library_does_not_wait_for_ever(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3"])  # d was deleted on the page since: nothing will come to take b's places
        self.assertFalse(self.q("SELECT 1 FROM Track WHERE filename='b.mp3'"))

    def test_both_copies_in_one_list_is_no_edit_of_his(self):
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])  # b before d in All songs and JL
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(his_lists(self.dir), set())
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])


def analyser():
    try:
        import sqlalchemy, pyrekordbox  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(analyser(), "needs the analyser's Python (pyrekordbox)")
class RekordboxUsbHand(Base):
    """The USB's own rekordbox library (exportLibrary.db)."""
    def setUp(self):
        super().setUp()
        import rekordbox_usb
        self.rb = rekordbox_usb
        self.db = os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db")
        self.g = {"a.mp3": "House", "b.mp3": "House", "c.mp3": "Techno", "d.mp3": "House"}
        for n, r in enumerate(self.g, 1):
            self.put(r, n)

    def write(self, rels, at=None):
        songs = [dict(song(r, self.g[r]), **({"at": at[r]} if at and r in at else {})) for r in rels]
        lists = [["All songs", rels], ["JL", [r for r in rels if r in ("a.mp3", "b.mp3", "d.mp3")]],
                 ["House", [r for r in rels if self.g[r] == "House"]], ["Techno", [r for r in rels if self.g[r] == "Techno"]]]
        job = {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": songs, "lists": lists}
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            return self.rb.one(job, is_open=lambda: False)

    def sql(self, q, **p):
        from sqlalchemy import text
        lib = self.rb.opened(self.db)
        try:
            r = lib.session.execute(text(q), p)
            rows = r.fetchall() if r.returns_rows else None
            lib.session.commit()
            return rows
        finally:
            lib.close()

    def top(self):
        return self.sql("SELECT playlist_id FROM playlist WHERE name = :n AND playlist_id_parent = 0",
                        n=self.rb.FOLDER)[0][0]

    def pid(self, name, parent=None):
        return self.sql("SELECT playlist_id FROM playlist WHERE name = :n AND playlist_id_parent = :t", n=name,
                        t=self.top() if parent is None else parent)[0][0]

    def members(self, name, parent=None):
        return [r[0] for r in self.sql("SELECT c.fileName FROM playlist_content pc JOIN content c ON c.content_id = "
                                       "pc.content_id WHERE pc.playlist_id = :p ORDER BY pc.sequenceNo",
                                       p=self.pid(name, parent))]

    def cid(self, name):
        return self.sql("SELECT content_id FROM content WHERE fileName = :n", n=name)[0][0]

    def add(self, name, file, parent=None):
        p = self.pid(name, parent)
        n = self.sql("SELECT coalesce(max(sequenceNo), 0) + 1 FROM playlist_content WHERE playlist_id = :p", p=p)[0][0]
        self.sql("INSERT INTO playlist_content (playlist_id, content_id, sequenceNo) VALUES (:p, :c, :s)", p=p,
                 c=self.cid(file), s=n)

    def drop(self, name, file):
        self.sql("DELETE FROM playlist_content WHERE playlist_id = :p AND content_id = :c", p=self.pid(name),
                 c=self.cid(file))

    def titles(self):
        return [r[0] for r in self.sql("SELECT name FROM playlist WHERE playlist_id_parent = :t ORDER BY sequenceNo",
                                       t=self.top())]

    def test_his_playlist_edits_stay(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "b.mp3"])
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (99, 'Mine', 0, 0, 0)")
        self.add("Mine", "a.mp3", parent=0)
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (99, 'Warm up', 0, 0, :t)", t=self.top())
        self.add("Warm up", "b.mp3")
        self.add("JL", "c.mp3")
        self.drop("JL", "b.mp3")
        self.drop("House", "a.mp3")
        tech = self.pid("Techno")
        self.sql("DELETE FROM playlist_content WHERE playlist_id = :p", p=tech)
        self.sql("DELETE FROM playlist WHERE playlist_id = :p", p=tech)
        before = self.titles()
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("House"), ["b.mp3", "d.mp3"])
        self.assertEqual(self.members("Warm up"), ["b.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3"])
        self.assertEqual(self.members("All songs"), ["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.titles(), before)
        self.assertEqual(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]), "")  # in step: nothing to do

    def test_rekordboxs_own_copy_of_a_list_stays(self):
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (99, 'House (1)', 0, 0, :t)", t=self.top())
        for f in ("a.mp3", "c.mp3"):
            self.add("House (1)", f)
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("House (1)"), ["a.mp3", "c.mp3"])
        self.assertEqual(self.members("House"), ["a.mp3", "b.mp3", "d.mp3"])  # (c is The Crate's, in Techno)
        self.assertEqual(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]), "")

    def test_a_stick_renamed_in_finder_keeps_his_deleted_list(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        tech = self.pid("Techno")
        self.sql("DELETE FROM playlist_content WHERE playlist_id = :p", p=tech)
        self.sql("DELETE FROM playlist WHERE playlist_id = :p", p=tech)  # he deleted The Crate's Techno list
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        renamed = os.path.join(self.tmp, "LEXAR 2")
        os.rename(self.usb, renamed)  # then renamed the stick in Finder
        self.usb, self.crate = renamed, os.path.join(renamed, "SoundCloud Sync")
        self.db = os.path.join(renamed, "PIONEER", "rekordbox", "exportLibrary.db")
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertNotIn("Techno", self.titles())

    def test_file_moved_renamed_or_deleted_on_the_usb(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        a, b = self.cid("a.mp3"), self.cid("b.mp3")
        os.rename(os.path.join(self.crate, "a.mp3"), os.path.join(self.crate, "my a.mp3"))
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.tmp, "b.mp3"))
        said = self.write(["a.mp3", "b.mp3", "c.mp3"], at={"a.mp3": "a.mp3"})
        self.assertIn("PROBLEM", said)
        self.assertEqual(self.sql("SELECT path FROM content WHERE content_id = :i", i=a)[0][0],
                         "/SoundCloud Sync/my a.mp3")
        self.assertTrue(self.sql("SELECT 1 FROM content WHERE content_id = :i", i=b))
        self.assertEqual(self.members("JL"), ["my a.mp3", "b.mp3"])
        self.assertNotIn("PROBLEM", self.write(["a.mp3", "b.mp3", "c.mp3"], at={"a.mp3": "my a.mp3"}))
        usb_tidy.trash(self.crate, os.path.join(self.crate, "c.mp3"), self.dir)  # The Crate took it off
        self.write(["a.mp3", "b.mp3"], at={"a.mp3": "my a.mp3"})
        self.assertFalse(self.sql("SELECT 1 FROM content WHERE fileName = 'c.mp3'"))

    def test_the_copy_that_stays_takes_his_playlist_places(self):
        # the same song twice (twins.py): b went, d stays; b's place in his list passes to d, same spot
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        mine = self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                        "VALUES (9, 'Mine', 0, 0, 0) RETURNING playlist_id")[0][0]
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Mine", r, parent=0)
        self.sql("UPDATE content SET rating = 4, color_id = 2 WHERE fileName = 'b.mp3'")
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.sql("SELECT rating, color_id FROM content WHERE fileName = 'd.mp3'"), [(4, 2)])
        self.assertTrue(mine)

    def test_a_list_in_the_crates_folder_keeps_the_copy_that_stays_at_its_spot(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (99, 'Warm up', 0, 0, :t)", t=self.top())
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Warm up", r)
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Warm up"), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])
        self.assertEqual(his_lists(self.dir), set())  # the handover is no edit of his
        self.assertIn(str(self.cid("d.mp3")), ours(self.dir, "JL"))  # and the copy that stays is The Crate's there

    def test_a_copy_waits_for_the_copy_that_stays(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (9, 'Mine', 0, 0, 0)")
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.add("Mine", r, parent=0)
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        d = os.path.join(self.crate, "d.mp3")
        shutil.move(d, d + ".away")
        self.write(["a.mp3", "c.mp3", "d.mp3"])  # d isn't copied to the USB yet: b's row keeps its place
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "b.mp3", "c.mp3"])
        shutil.move(d + ".away", d)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("Mine", parent=0), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertFalse(self.sql("SELECT 1 FROM content WHERE fileName = 'b.mp3'"))

    def test_a_copy_whose_kept_copy_left_the_library_does_not_wait_for_ever(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3"])  # d was deleted on the page since: nothing will come to take b's places
        self.assertFalse(self.sql("SELECT 1 FROM content WHERE fileName = 'b.mp3'"))

    def test_both_copies_in_one_list_is_no_edit_of_his(self):
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])  # b before d in All songs and JL
        twins.save(self.dir, {"merged": [{"keep": "d.mp3", "gone": "b.mp3", "link": ""}], "ask": [], "no": [],
                              "yes": []})
        usb_tidy.trash(self.crate, os.path.join(self.crate, "b.mp3"), self.dir)
        self.write(["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(his_lists(self.dir), set())
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])


class SeratoHand(Base):
    """Serato's crates on the USB (serato.py)."""
    def setUp(self):
        super().setUp()
        import serato
        self.se = serato
        self.g = {"a.mp3": "House", "b.mp3": "House", "c.mp3": "Techno", "d.mp3": "House"}
        for n, r in enumerate(self.g, 1):
            self.put(r, n)
        self.sub = os.path.join(self.usb, "_Serato_", "Subcrates")

    def write(self, rels):
        lists = [["JL", [r for r in rels if r in ("a.mp3", "b.mp3", "d.mp3")]],
                 ["House", [r for r in rels if self.g[r] == "House"]], ["Techno", [r for r in rels if self.g[r] == "Techno"]]]
        return self.se.write(self.usb, [song(r, self.g[r]) for r in rels], lists, self.dir)

    def listed(self, name):
        f = os.path.join(self.sub, "The Crate.crate" if not name else f"The Crate%%{name}.crate")
        with open(f, "rb") as fh:
            return [os.path.basename(p) for p in self.se.tracks(fh.read())]

    def set(self, name, rels, head=None):
        f = os.path.join(self.sub, f"The Crate%%{name}.crate")
        data = self.se.crate(["SoundCloud Sync/" + r for r in rels])
        with open(f, "wb") as fh:
            fh.write(data)

    def test_his_crate_edits_stay(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3", "b.mp3"])
        self.set("JL", ["a.mp3", "c.mp3"])          # he took b out and put c in
        self.set("Warm up", ["b.mp3"])               # a crate of his own inside The Crate
        self.set("House", ["b.mp3"])                 # he took a out of House
        os.rename(os.path.join(self.sub, "The Crate%%Techno.crate"), os.path.join(self.tmp, "Techno.crate"))  # deleted
        mine = os.path.join(self.sub, "Mine.crate")  # and one outside it
        with open(mine, "wb") as fh:
            fh.write(self.se.crate(["SoundCloud Sync/a.mp3"]))
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.listed("House"), ["b.mp3", "d.mp3"])
        self.assertEqual(self.listed("Warm up"), ["b.mp3"])
        self.assertFalse(os.path.exists(os.path.join(self.sub, "The Crate%%Techno.crate")))
        self.assertTrue(os.path.exists(mine))
        self.assertEqual(self.listed(""), ["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]), "")  # in step

    def test_a_song_the_crate_took_off_leaves_its_crates(self):
        import usbcopy, json
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        gone = os.path.join(self.crate, "b.mp3")
        usbcopy.trashed(self.dir, self.crate, gone)  # The Crate took it off the USB (a song he threw back)
        os.rename(gone, os.path.join(self.tmp, "b-trashed.mp3"))
        self.write(["a.mp3", "c.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3"])
        self.assertEqual(self.listed(""), ["a.mp3", "c.mp3"])

    def test_a_spare_copy_taken_off_keeps_his_line_on_the_song_that_stays(self):
        import usbcopy
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.put("From Soulseek/b.mp3", 2, self.crate)  # a second copy, in an older folder
        self.set("Warm up", ["a.mp3", "From Soulseek/b.mp3"])  # he put that one in a crate of his
        spare = os.path.join(self.crate, "From Soulseek", "b.mp3")
        usbcopy.trashed(self.dir, self.crate, spare, "b.mp3")  # The Crate took the spare off; b.mp3 itself stays
        os.rename(spare, os.path.join(self.tmp, "b-spare.mp3"))
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        with open(os.path.join(self.sub, "The Crate%%Warm up.crate"), "rb") as fh:
            self.assertEqual([p.split("/", 1)[1] for p in self.se.tracks(fh.read())], ["a.mp3", "b.mp3"])

    def test_the_same_song_twice_hands_its_crate_places_to_the_copy_that_stays(self):
        import usbcopy, json
        os.remove(os.path.join(self.crate, "d.mp3"))  # d.mp3 isn't on the USB yet
        self.put("Liked/d.mp3", 4)
        w = lambda rels: self.se.write(self.usb, [song(r, "House") for r in rels], [["Set", rels]], self.dir)
        w(["a.mp3", "Liked/d.mp3"])
        self.assertEqual(self.listed("Set"), ["a.mp3", "d.mp3"])
        with open(os.path.join(self.dir, "twins.json"), "w") as f:  # Liked/d.mp3 was the same song as d.mp3
            json.dump({"merged": [{"keep": "d.mp3", "gone": "Liked/d.mp3", "size": 4000}]}, f)
        gone = os.path.join(self.crate, "Liked", "d.mp3")
        usbcopy.trashed(self.dir, self.crate, gone)  # The Crate took the gone copy off the USB
        os.rename(gone, os.path.join(self.tmp, "d-trashed.mp3"))
        os.remove(os.path.join(self.src, "Liked", "d.mp3"))
        w(["a.mp3", "d.mp3"])  # the kept copy isn't on the USB yet: its line waits
        self.assertEqual(self.listed("Set"), ["a.mp3", "d.mp3"])
        self.put("d.mp3", 4, self.crate)  # now it is: the place passes to it
        w(["a.mp3", "d.mp3"])
        with open(os.path.join(self.sub, "The Crate%%Set.crate"), "rb") as fh:
            self.assertEqual([p.split("/", 1)[1] for p in self.se.tracks(fh.read())], ["a.mp3", "d.mp3"])

    # a line that waits for its song's file (thrown back, made another kind of file): one crate "Set", b's file in a
    # genre folder of the USB; while it isn't there the layout gives b the top folder, so its line is at another place
    def set_run(self, rels, **at):
        at = {k + ".mp3": v for k, v in at.items()}
        return self.se.write(self.usb, [dict(song(r, "House"), at=at.get(r, r)) for r in rels], [["Set", rels]],
                             self.dir, self.src)

    def lines(self):
        with open(os.path.join(self.sub, "The Crate%%Set.crate"), "rb") as fh:
            return [p.split("/", 1)[1] for p in self.se.tracks(fh.read())]

    def off(self, at):  # The Crate takes this file off the USB
        f = os.path.join(self.crate, at)
        usbcopy.trashed(self.dir, self.crate, f)
        os.rename(f, os.path.join(self.tmp, "off-" + os.path.basename(at)))

    def back(self, at, n=2):
        self.put(at, n, self.crate)

    def filed(self, rels=("a.mp3", "b.mp3", "d.mp3")):
        os.makedirs(os.path.join(self.crate, "EDM"), exist_ok=True)
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.crate, "EDM", "b.mp3"))
        self.set_run(list(rels), b="EDM/b.mp3")
        self.assertEqual(self.lines(), ["EDM/b.mp3" if r == "b.mp3" else r for r in rels])

    def stays(self, want, rels, **at):  # over three more runs
        for _ in range(3):
            self.set_run(rels, **at)
            self.assertEqual(self.lines(), want)

    def test_a_song_thrown_back_and_right_again_keeps_the_crates_order(self):
        self.filed()
        self.off("EDM/b.mp3")
        for _ in range(3):  # (two runs in between: the line stays as it is, where it is)
            self.set_run(["a.mp3", "b.mp3", "d.mp3"])
            self.assertEqual(self.lines(), ["a.mp3", "EDM/b.mp3", "d.mp3"])
        self.back("EDM/b.mp3")  # the right file, at the same place; c is new, first in the playlist
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"], ["c.mp3", "a.mp3", "b.mp3", "d.mp3"], b="EDM/b.mp3")
        self.assertEqual(self.set_run(["c.mp3", "a.mp3", "b.mp3", "d.mp3"], b="EDM/b.mp3"), "")
        self.stays(["d.mp3", "EDM/b.mp3", "a.mp3", "c.mp3"], ["d.mp3", "b.mp3", "a.mp3", "c.mp3"], b="EDM/b.mp3")

    def test_a_song_new_while_another_waits_takes_its_place(self):
        self.filed()
        self.off("EDM/b.mp3")
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"], ["c.mp3", "a.mp3", "b.mp3", "d.mp3"])

    def test_a_song_back_in_another_folder_or_as_another_kind_keeps_the_crates_order(self):
        rels = ["c.mp3", "a.mp3", "b.mp3", "d.mp3"]
        self.filed()
        self.off("EDM/b.mp3")
        self.set_run(["a.mp3", "b.mp3", "d.mp3"])
        self.back("Other/b.mp3")
        self.stays(["c.mp3", "a.mp3", "Other/b.mp3", "d.mp3"], rels, b="Other/b.mp3")
        self.back("b.aiff")  # (its place on this USB for now is the lossless file it was)
        self.off("Other/b.mp3")
        self.set_run(rels, b="b.aiff")
        self.off("b.aiff")
        self.set_run(rels)
        self.assertEqual(self.lines(), ["c.mp3", "a.mp3", "b.aiff", "d.mp3"])
        self.back("b.mp3")
        self.stays(["d.mp3", "c.mp3", "a.mp3", "b.mp3"], ["d.mp3", "c.mp3", "a.mp3", "b.mp3"])

    def test_a_song_made_another_kind_while_its_line_waits_keeps_the_crates_order(self):
        self.put("e.flac", 5)
        self.set_run(["a.mp3", "e.flac", "d.mp3"])
        with open(os.path.join(self.dir, usb_tidy.MOVES), "a") as fh:
            fh.write("e.flac\te.mp3\n")
        os.rename(os.path.join(self.src, "e.flac"), os.path.join(self.src, "e.mp3"))
        self.off("e.flac")
        self.set_run(["a.mp3", "e.mp3", "d.mp3"])
        self.assertEqual(self.lines(), ["a.mp3", "e.flac", "d.mp3"])
        self.back("e.mp3", 5)
        self.stays(["b.mp3", "a.mp3", "e.mp3", "d.mp3"], ["b.mp3", "a.mp3", "e.mp3", "d.mp3"])

    def test_the_same_song_twice_waiting_for_the_copy_that_stays_keeps_the_crates_order(self):
        os.rename(os.path.join(self.crate, "d.mp3"), os.path.join(self.tmp, "d-later.mp3"))
        self.put("Liked/d.mp3", 4)
        self.set_run(["a.mp3", "Liked/d.mp3", "b.mp3"])
        with open(os.path.join(self.dir, "twins.json"), "w") as f:
            json.dump({"merged": [{"keep": "d.mp3", "gone": "Liked/d.mp3", "size": 4000}]}, f)
        self.off("Liked/d.mp3")
        for _ in range(2):
            self.set_run(["a.mp3", "d.mp3", "b.mp3"])
            self.assertEqual(self.lines(), ["a.mp3", "Liked/d.mp3", "b.mp3"])
        self.back("d.mp3", 4)
        self.stays(["c.mp3", "a.mp3", "d.mp3", "b.mp3"], ["c.mp3", "a.mp3", "d.mp3", "b.mp3"])

    def test_his_edits_while_a_song_waits_stay(self):
        four = ["c.mp3", "a.mp3", "b.mp3", "d.mp3"]
        cases = {  # {what he did: (the crate as he left it, what it holds from then on, c new)}
            "his order": (["d.mp3", "EDM/b.mp3", "a.mp3"], ["d.mp3", "EDM/b.mp3", "a.mp3", "c.mp3"]),
            "he moved the waiting one": (["EDM/b.mp3", "a.mp3", "d.mp3"], ["EDM/b.mp3", "a.mp3", "d.mp3", "c.mp3"]),
            "he took the waiting one out": (["a.mp3", "d.mp3"], ["c.mp3", "a.mp3", "d.mp3"]),
            "he took another out": (["a.mp3", "EDM/b.mp3"], ["c.mp3", "a.mp3", "EDM/b.mp3"]),
            "he put one of his in": (["a.mp3", "x.mp3", "EDM/b.mp3", "d.mp3"],
                                     ["a.mp3", "x.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"])}
        for when in ("waiting", "the run it is back"):
            for what, (left, then) in cases.items():
                with self.subTest(what, when=when):
                    self.tearDown()
                    self.setUp()
                    self.back("x.mp3", 6)  # (a file of his on the USB)
                    self.filed()
                    self.off("EDM/b.mp3")
                    self.set_run(["a.mp3", "b.mp3", "d.mp3"])
                    self.set("Set", left)
                    if when == "waiting":
                        for _ in range(2):
                            self.set_run(["a.mp3", "b.mp3", "d.mp3"])
                            self.assertEqual(self.lines(), left)
                    self.back("EDM/b.mp3")
                    if when == "waiting" or "took" not in what:
                        self.set_run(["a.mp3", "b.mp3", "d.mp3"], b="EDM/b.mp3")
                        self.assertEqual(self.lines(), left)
                    self.stays_in_the_end(then, four)

    def stays_in_the_end(self, then, rels):  # (a song he took out in the very run: in step a run later)
        self.set_run(rels, b="EDM/b.mp3")
        self.stays(then, rels, b="EDM/b.mp3")

    def test_a_song_he_took_out_and_put_back_elsewhere_while_another_waits_stays_there(self):
        self.filed()
        self.off("EDM/b.mp3")
        self.set_run(["a.mp3", "b.mp3", "d.mp3"])
        self.set("Set", ["EDM/b.mp3", "d.mp3"])
        self.set_run(["a.mp3", "b.mp3", "d.mp3"])
        self.set("Set", ["EDM/b.mp3", "d.mp3", "a.mp3"])
        self.set_run(["a.mp3", "b.mp3", "d.mp3"])
        self.back("EDM/b.mp3")
        self.stays(["EDM/b.mp3", "d.mp3", "a.mp3", "c.mp3"], ["c.mp3", "a.mp3", "b.mp3", "d.mp3"], b="EDM/b.mp3")

    # records from before a waiting line kept its song: b not The Crate's own any more, for good
    def rec(self, change=None):
        d = ledger.load(self.dir)
        (lib,) = [v for k, v in d.items() if k.startswith("serato")]
        e = lib["lists"]["The Crate%%Set.crate"]
        if change:
            change(e)
            ledger.save(self.dir, d)
        return e

    def synced(self, n):  # (Sync history keeps the record as it was before each sync: safesync.begin)
        to = os.path.join(self.dir, "dj-backups", "syncs", f"20260101-10000{n}", "crate")
        os.makedirs(to)
        shutil.copy2(os.path.join(self.dir, ledger.FILE), to)

    def lost(self, *last, ours=("a.mp3", "d.mp3"), **more):
        self.rec(lambda e: (e.update(last=list(last), ours=list(ours), **more), e.get("his") or e.pop("his", None)))

    WAIT = "path:SoundCloud Sync/EDM/b.mp3"

    def broken(self, waited=("a.mp3", WAIT, "d.mp3"), back=("a.mp3", "b.mp3", "d.mp3"), history=True, **more):
        """b's line written, waiting for its file, then b again: each state kept with a sync, as it was before."""
        self.filed(back)
        if history:
            self.synced(1)
        self.lost(*waited, **more)
        if history:
            self.synced(2)
        self.lost(*back, **more)

    FOUR = ["c.mp3", "a.mp3", "b.mp3", "d.mp3"]

    def test_a_list_that_lost_its_order_this_way_gets_it_back(self):
        self.broken()
        self.synced(3)
        self.assertNotIn("b.mp3", self.rec()["ours"])
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"], self.FOUR, b="EDM/b.mp3")
        self.assertIn("b.mp3", self.rec()["ours"])
        self.assertEqual(self.set_run(self.FOUR, b="EDM/b.mp3"), "")

    def test_a_list_that_lost_its_order_gets_it_back_with_the_songs_put_at_its_end_since(self):
        self.broken()
        self.synced(3)
        self.set("Set", ["a.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"])
        self.lost("a.mp3", "b.mp3", "d.mp3", "c.mp3", ours=("a.mp3", "c.mp3", "d.mp3"))
        self.synced(4)
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"], self.FOUR, b="EDM/b.mp3")

    def test_a_list_gets_its_order_back_though_another_of_its_songs_left_and_came_back_since(self):
        self.filed(["a.mp3", "c.mp3", "b.mp3", "d.mp3"])
        self.synced(1)
        self.lost("a.mp3", "c.mp3", self.WAIT, "d.mp3", ours=("a.mp3", "c.mp3", "d.mp3"))
        self.synced(2)
        self.lost("a.mp3", "b.mp3", "d.mp3")  # c thrown back meanwhile, its line gone with its file
        self.synced(3)
        for what, ours, then in (("The Crate put it in again, at the end", ("a.mp3", "c.mp3", "d.mp3"), self.FOUR),
                                 ("he did", ("a.mp3", "d.mp3"), ["a.mp3", "b.mp3", "d.mp3", "c.mp3"])):
            with self.subTest(what):
                self.set("Set", ["a.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"])
                self.lost("a.mp3", "b.mp3", "d.mp3", "c.mp3", ours=ours)
                self.stays(["EDM/b.mp3" if r == "b.mp3" else r for r in then], self.FOUR, b="EDM/b.mp3")

    def test_a_big_list_with_a_song_no_record_proves_is_still_quick(self):
        """It stays as it is and is looked at again every sync: 3,000 songs took 9 s each time, 8,000 took 45"""
        rels = [f"s{i}.mp3" for i in range(4000)]
        was, f = "serato", "Set.crate"
        rec = {"paths": {"SoundCloud Sync/" + r: r for r in rels}, "lists": {f: {"last": rels, "ours": rels[1:]}}}
        for n in range(3):
            to = os.path.join(self.dir, "dj-backups", "syncs", f"20260101-10000{n}", "crate")
            os.makedirs(to)
            with open(os.path.join(to, ledger.FILE), "w") as fh:
                json.dump({was: rec}, fh)
        for r in rels[:200]:  # (some he threw back: the USB's record of those is read once, not for each)
            usbcopy.trashed(self.dir, self.crate, os.path.join(self.crate, r))
        seen, reads, load = [], [], usbcopy.load
        real, self.se.own_again = self.se.own_again, lambda *a: seen.append(a[5])
        try:  # (the real `then` of write(), over these records)
            self.set_run(["a.mp3"])
        finally:
            self.se.own_again = real
        lib = json.loads(json.dumps(rec))  # (none of them still in the library: the slowest there is)
        usbcopy.load = lambda d: reads.append(d) or load(d)
        self.addCleanup(setattr, usbcopy, "load", load)
        began = time.process_time()
        real(self.dir, was, lib, [(f, rels)], [(f, rels)], seen[0])
        self.assertLess(time.process_time() - began, 3)
        self.assertLessEqual(len(reads), 1)
        self.assertEqual(lib, rec)

    def test_a_line_waiting_when_the_records_were_the_old_ones_gets_its_order_back(self):
        self.filed()
        self.synced(1)
        self.lost("a.mp3", self.WAIT, "d.mp3")
        self.off("EDM/b.mp3")
        self.set_run(["a.mp3", "b.mp3", "d.mp3"])
        self.assertEqual(self.lines(), ["a.mp3", "EDM/b.mp3", "d.mp3"])
        self.back("EDM/b.mp3")
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"], self.FOUR, b="EDM/b.mp3")

    def test_a_list_he_may_have_changed_is_never_put_in_order(self):
        plain = ["a.mp3", "b.mp3", "d.mp3"]
        kept = {  # {what the records show: how they are made}
            "no history": lambda: self.broken(history=False),
            "his order, on record": lambda: self.broken(his=True),
            "he moved it as it came back": lambda: self.broken(waited=("a.mp3", "d.mp3", self.WAIT)),
            "he took it out and put it back": lambda: self.broken(waited=("a.mp3", "d.mp3")),
            "never seen waiting": lambda: self.broken(waited=plain),
        }
        for what, make in kept.items():
            with self.subTest(what):
                self.tearDown()
                self.setUp()
                make()
                self.stays(["a.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"], self.FOUR, b="EDM/b.mp3")
                self.assertNotIn("b.mp3", self.rec()["ours"])

    def test_a_song_he_put_in_himself_that_waited_is_never_taken_for_the_crates(self):
        self.filed()
        self.lost("a.mp3", "b.mp3", "d.mp3")  # (b his from the start)
        self.synced(1)
        self.lost("a.mp3", self.WAIT, "d.mp3")
        self.synced(2)
        self.lost("a.mp3", "b.mp3", "d.mp3")
        self.stays(["a.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"], self.FOUR, b="EDM/b.mp3")

    def test_a_list_put_in_order_again_keeps_his_other_songs_and_what_he_took_out(self):
        self.broken()
        self.set("Set", ["a.mp3", "EDM/b.mp3"])  # he took d out since
        self.set_run(["a.mp3", "b.mp3", "d.mp3"], b="EDM/b.mp3")
        self.stays(["c.mp3", "a.mp3", "EDM/b.mp3"], self.FOUR, b="EDM/b.mp3")
        self.tearDown()
        self.setUp()
        self.back("x.mp3", 6)
        self.broken()
        self.set("Set", ["x.mp3", "a.mp3", "EDM/b.mp3", "d.mp3"])  # one of his own first: his order
        self.stays(["x.mp3", "a.mp3", "EDM/b.mp3", "d.mp3", "c.mp3"], self.FOUR, b="EDM/b.mp3")

    def test_a_waiting_line_whose_file_the_crate_never_took_off_proves_nothing(self):
        self.filed()
        self.synced(1)
        os.rename(os.path.join(self.crate, "EDM", "b.mp3"), os.path.join(self.crate, "b.mp3"))  # (his own doing)
        self.lost("a.mp3", self.WAIT, "d.mp3")
        self.synced(2)
        self.lost("a.mp3", "b.mp3", "d.mp3")
        self.stays(["a.mp3", "b.mp3", "d.mp3", "c.mp3"], self.FOUR)

    def test_his_columns_stay(self):
        self.write(["a.mp3", "b.mp3"])
        f = os.path.join(self.sub, "The Crate%%JL.crate")
        with open(f, "rb") as fh:
            data = fh.read()
        mark = self.se.field("tvcn", self.se.text("comment")) + self.se.field("tvcw", self.se.text("77"))
        with open(f, "wb") as fh:  # a column width he set in Serato
            fh.write(self.se.field("ovct", mark) + data)
        self.write(["a.mp3", "b.mp3", "d.mp3"])
        with open(f, "rb") as fh:
            data = fh.read()
        self.assertIn(mark, data)
        self.assertEqual(self.listed("JL"), ["a.mp3", "b.mp3", "d.mp3"])

    def test_songs_the_crate_moved_stay_in_their_crates(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels)
        self.set("JL", ["b.mp3", "a.mp3"])  # his order
        os.makedirs(os.path.join(self.crate, "EDM"))
        for r in rels:  # The Crate files them into folders (a layout switch, or a move on the Mac followed here)
            os.rename(os.path.join(self.crate, r), os.path.join(self.crate, "EDM", r))
        songs = [dict(song(r, self.g[r]), at="EDM/" + r) for r in rels]
        lists = [["JL", ["a.mp3", "b.mp3"]], ["House", ["a.mp3", "b.mp3"]], ["Techno", ["c.mp3"]]]
        self.se.write(self.usb, songs, lists, self.dir)
        f = os.path.join(self.sub, "The Crate%%JL.crate")
        with open(f, "rb") as fh:
            self.assertEqual(self.se.tracks(fh.read()), ["SoundCloud Sync/EDM/b.mp3", "SoundCloud Sync/EDM/a.mp3"])
        self.assertEqual(self.listed("Techno"), ["c.mp3"])
        self.assertEqual(self.se.write(self.usb, songs, lists, self.dir), "")
        # a line left at a place with no file and no record of it, though only one song has its name: never
        # re-pointed by a name alone (another album's "01 Intro.mp3"), it stays as he left it
        with open(f, "wb") as fh:
            fh.write(self.se.crate(["SoundCloud Sync/Old/b.mp3", "SoundCloud Sync/EDM/a.mp3"]))
        self.se.write(self.usb, songs, lists, self.dir)
        with open(f, "rb") as fh:
            self.assertEqual(self.se.tracks(fh.read()), ["SoundCloud Sync/Old/b.mp3", "SoundCloud Sync/EDM/a.mp3"])

    def test_a_line_it_wrote_follows_its_song_moved_on_the_mac_since(self):
        """The ledger proves which song a line was; the song then moved on the Mac (and on the USB): its line
        goes with it, though the old place isn't the song's own name."""
        rels = ["a.mp3", "b.mp3"]
        lists = [["JL", rels], ["House", rels]]
        os.makedirs(os.path.join(self.crate, "EDM"))
        for r in rels:  # (filed into a folder of the layout on the USB)
            os.rename(os.path.join(self.crate, r), os.path.join(self.crate, "EDM", r))
        self.se.write(self.usb, [dict(song(r, "House"), at="EDM/" + r) for r in rels], lists, self.dir, self.src)
        os.makedirs(os.path.join(self.src, "Set"))
        os.rename(os.path.join(self.src, "a.mp3"), os.path.join(self.src, "Set", "a.mp3"))
        with open(os.path.join(self.dir, usb_tidy.MOVES), "a") as fh:
            fh.write("a.mp3\tSet/a.mp3\n")
        os.makedirs(os.path.join(self.crate, "Set"))
        os.rename(os.path.join(self.crate, "EDM", "a.mp3"), os.path.join(self.crate, "Set", "a.mp3"))
        now = [dict(song("Set/a.mp3", "House"), at="Set/a.mp3"), dict(song("b.mp3", "House"), at="EDM/b.mp3")]
        self.se.write(self.usb, now, [["JL", ["Set/a.mp3", "b.mp3"]], ["House", ["Set/a.mp3", "b.mp3"]]],
                      self.dir, self.src)
        with open(os.path.join(self.sub, "The Crate%%JL.crate"), "rb") as fh:
            self.assertEqual(self.se.tracks(fh.read()), ["SoundCloud Sync/Set/a.mp3", "SoundCloud Sync/EDM/b.mp3"])

    def test_a_line_follows_a_soulseek_move_kept_with_full_paths(self):
        self.write(["a.mp3", "b.mp3"])
        f = os.path.join(self.sub, "The Crate%%JL.crate")
        with open(f, "wb") as fh:  # (his line, at the place Soulseek's folder had the song before it was flattened)
            fh.write(self.se.crate(["SoundCloud Sync/From Soulseek/a.mp3", "SoundCloud Sync/b.mp3"]))
        with open(os.path.join(self.dir, "soulseek-moved.tsv"), "a") as fh:
            fh.write(f"{self.src}/From Soulseek/a.mp3\t{self.src}/a.mp3\n")
        lists = [["JL", ["a.mp3", "b.mp3"]], ["House", ["a.mp3", "b.mp3"]], ["Techno", []]]
        self.se.write(self.usb, [song(r, self.g[r]) for r in ("a.mp3", "b.mp3")], lists, self.dir, self.src)
        with open(f, "rb") as fh:
            self.assertEqual(self.se.tracks(fh.read()), ["SoundCloud Sync/a.mp3", "SoundCloud Sync/b.mp3"])

    def test_a_library_made_anew_gets_the_crates_again(self):
        self.write(["a.mp3", "b.mp3"])
        os.rename(os.path.join(self.sub, "The Crate%%JL.crate"), os.path.join(self.tmp, "JL.crate"))  # he deleted it
        self.write(["a.mp3", "b.mp3"])
        self.assertFalse(os.path.exists(os.path.join(self.sub, "The Crate%%JL.crate")))
        os.rename(os.path.join(self.usb, "_Serato_"), os.path.join(self.tmp, "_Serato_ old"))  # Serato's made anew
        self.write(["a.mp3", "b.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3", "b.mp3"])

    def test_a_stick_renamed_in_finder_keeps_his_deleted_crate(self):
        jl = os.path.join(self.sub, "The Crate%%JL.crate")
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB"):
            self.write(["a.mp3", "b.mp3"])
            os.rename(jl, os.path.join(self.tmp, "JL.crate"))  # he deleted it in Serato
            self.write(["a.mp3", "b.mp3"])
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB 2"):  # then renamed the stick in Finder
            self.write(["a.mp3", "b.mp3"])
        self.assertFalse(os.path.exists(jl))
        # a record kept by the stick's name and size (before this): read once, moved over to the stick's id
        data = ledger.load(self.dir)
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB 2"):
            new, old = self.se.library(self.usb), self.se.library(self.usb, old=True)
        data[old] = data.pop(new)
        ledger.save(self.dir, data)
        with open(os.path.join(self.crate, ".thecrate"), "w") as fh:  # (and since then he said Go ahead: its id)
            fh.write("abc123\n")
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB 2"):
            self.write(["a.mp3", "b.mp3"])
        self.assertFalse(os.path.exists(jl))
        keys = [k for k in ledger.load(self.dir) if k.startswith("serato@")]
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys[0].startswith("serato@id:abc123@"))
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB 3"):
            self.assertEqual(self.write(["a.mp3", "b.mp3"]), "")
        self.assertFalse(os.path.exists(jl))

    def test_his_line_to_a_file_outside_the_crates_folder_stays(self):
        self.write(["a.mp3", "b.mp3"])
        his = self.put("a.mp3", 9, where=os.path.join(self.usb, "Mine"))  # his own file, the same name as a song
        jl = os.path.join(self.sub, "The Crate%%JL.crate")
        with open(jl, "rb") as fh:
            paths = self.se.tracks(fh.read()) + ["Mine/a.mp3"]
        with open(jl, "wb") as fh:  # he put it in The Crate's JL crate
            fh.write(self.se.crate(paths))
        self.write(["a.mp3", "b.mp3"])
        os.rename(his, os.path.join(self.tmp, "his a.mp3"))  # then his file left the stick
        self.write(["a.mp3", "b.mp3"])
        with open(jl, "rb") as fh:
            self.assertEqual(self.se.tracks(fh.read()), paths)


@unittest.skipUnless(analyser(), "needs the analyser's Python (pyrekordbox)")
class OlderLibraryHand(Base):
    """The USB's older rekordbox library (export.pdb): a playlist change made there by hand (an older rekordbox, a
    deck) that the newer library doesn't share is never written over. The file's own reading and writing is
    rekordbox_pdb.py's; here it is stood in for, so only the rule is tried."""
    def setUp(self):
        super().setUp()
        import rekordbox_usb, rekordbox_pdb
        self.ru, self.pdb = rekordbox_usb, rekordbox_pdb
        rb = os.path.join(self.usb, "PIONEER", "rekordbox")
        os.makedirs(rb)
        for n in ("exportLibrary.db", "export.pdb"):
            with open(os.path.join(rb, n), "wb") as fh:
                fh.write(b"old")
        self.file = os.path.join(rb, "export.pdb")
        self.newer = [("JL", ["/SoundCloud Sync/a.mp3", "/SoundCloud Sync/b.mp3", "/SoundCloud Sync/d.mp3"])]
        self.job = {"usb": self.usb, "backups": os.path.join(self.dir, "dj-backups")}
        want = {"roots": ["/SoundCloud Sync/"], "folder": "The Crate", "top": {"id": 1, "seq": 0},
                "tracks": [{"id": i, "path": p} for i, p in enumerate(self.newer[0][1], 2)],
                "lists": [(9, "JL", [2, 3, 4])]}
        for p in (mock.patch.object(rekordbox_usb, "opened", lambda f: mock.Mock()),
                  mock.patch.object(rekordbox_usb, "mirror", lambda run, roots, own=None: want),
                  mock.patch.object(rekordbox_pdb, "fitted", lambda w: w)):
            p.start()
            self.addCleanup(p.stop)
        self.wrote = []
        self.update = mock.patch.object(rekordbox_pdb, "update", lambda *a, **k: self.wrote.append(1) or {})
        self.update.start()
        self.addCleanup(self.update.stop)

    def run_with(self, pdb_lists):
        with mock.patch.object(self.pdb, "lists", lambda data, folder: pdb_lists), \
             mock.patch.object(self.pdb, "sync", lambda data, want: (b"new", {"new": 1, "changed": 0, "gone": 0})):
            return self.ru.older(self.job, is_open=lambda: False)

    def test_his_edit_in_the_older_library_stays(self):
        last = [("JL", ["/SoundCloud Sync/a.mp3", "/SoundCloud Sync/b.mp3"])]
        ledger.keep(self.dir, "pdb@LEXAR@", {"lists": [[n, ps] for n, ps in last]})
        self.run_with(last)  # the usual run: the older library lags by The Crate's own new song; brought in step
        self.assertEqual(len(self.wrote), 1)
        his = [("JL", ["/SoundCloud Sync/b.mp3"])]  # then he took a song out there alone
        with self.assertRaises(RuntimeError) as e:
            self.run_with(his)
        self.assertIn("kept", str(e.exception))
        self.assertEqual(len(self.wrote), 1)  # left as it was
        with open(self.file, "rb") as fh:
            self.assertEqual(fh.read(), b"old")

    def test_what_the_newer_library_also_lists_is_no_hand_change(self):
        last = [("JL", ["/SoundCloud Sync/a.mp3"])]
        ledger.keep(self.dir, "pdb@LEXAR@", {"lists": [[n, ps] for n, ps in last]})
        both = [("JL", ["/SoundCloud Sync/a.mp3", "/SoundCloud Sync/b.mp3"])]  # what both libraries listed before
        # this run (rekordbox's own export, or his edit in both); this run The Crate then added d to the newer one
        with mock.patch.object(self.pdb, "lists", lambda data, folder: both), \
             mock.patch.object(self.pdb, "sync", lambda data, want: (b"new", {"new": 1, "changed": 0, "gone": 0})):
            self.ru.older(self.job, is_open=lambda: False, before=both)
        self.assertEqual(len(self.wrote), 1)
        self.assertEqual(ledger.one(self.dir, f"pdb@{usbcopy.ident(self.crate)}@")["lists"],
                         [[n, ps] for n, ps in self.newer])

    def test_a_stick_renamed_in_finder_keeps_its_record(self):
        last = [("JL", ["/SoundCloud Sync/a.mp3", "/SoundCloud Sync/b.mp3"])]
        ledger.keep(self.dir, "pdb@LEXAR@", {"lists": [[n, ps] for n, ps in last]})  # (kept by the stick's name)
        self.run_with(last)
        self.assertNotIn("pdb@LEXAR@", ledger.load(self.dir))  # moved over to the stick's own id, once
        renamed = os.path.join(self.tmp, "LEXAR 2")
        os.rename(self.usb, renamed)  # he renamed the stick in Finder
        self.usb, self.crate, self.job["usb"] = renamed, os.path.join(renamed, "SoundCloud Sync"), renamed
        with self.assertRaises(RuntimeError):  # his edit in the older library alone is still told apart
            self.run_with([("JL", ["/SoundCloud Sync/b.mp3"])])
        self.assertEqual(len(self.wrote), 1)


@unittest.skipUnless(analyser(), "needs the analyser's Python (pyrekordbox)")
class RekordboxMacHand(Base):
    """rekordbox on the Mac (master.db): a scratch library in a temp folder, never the real one."""
    def setUp(self):
        super().setUp()
        import logging, sqlalchemy
        import rekordbox
        from pyrekordbox import MasterDatabase
        from pyrekordbox.masterdb import models
        logging.disable(logging.WARNING)
        self.rb, self.models = rekordbox, models
        p = mock.patch("pyrekordbox.masterdb.database.get_rekordbox_pid", lambda: 0)
        p.start()
        self.addCleanup(p.stop)
        self.file = os.path.join(self.tmp, "rekordbox", "master.db")
        os.makedirs(os.path.dirname(self.file))
        # (a bare library: every column may be empty, as in rekordbox's own file, which pyrekordbox's models are
        # stricter than; and the update count rekordbox keeps)
        cols = [c for tb in models.Base.metadata.tables.values() for c in tb.columns if not c.primary_key and not c.nullable]
        for c in cols:
            c.nullable = True
        try:
            eng = sqlalchemy.create_engine("sqlite:///" + self.file)
            models.Base.metadata.create_all(eng)
        finally:
            for c in cols:
                c.nullable = False
        with eng.begin() as con:
            con.execute(sqlalchemy.text("INSERT INTO agentRegistry (registry_id, int_1) VALUES ('localUpdateCount', 0)"))
            con.execute(sqlalchemy.text("INSERT INTO djmdMenuItems (ID, Class, Name) VALUES ('1', 0, 'TRACK')"))
            con.execute(sqlalchemy.text("INSERT INTO djmdDevice (ID, MasterDBID, Name) VALUES ('1', '7', 'Mac')"))
            con.execute(sqlalchemy.text("INSERT INTO djmdProperty (DBID) VALUES ('100')"))
        eng.dispose()
        self.db = MasterDatabase(path=self.file, unlock=False)
        unused = self.db.generate_unused_id
        self.db.generate_unused_id = lambda *a, **k: str(unused(*a, **k))
        self.addCleanup(self.db.close)
        self.g = {"a.mp3": "House", "b.mp3": "House", "c.mp3": "Techno", "d.mp3": "House"}
        for n, r in enumerate(self.g, 1):
            self.put(r, n, where=self.src)

    def write(self, rels):
        lists = [["All songs", rels], ["JL", [r for r in rels if r in ("a.mp3", "b.mp3", "d.mp3")]],
                 ["House", [r for r in rels if self.g[r] == "House"]], ["Techno", [r for r in rels if self.g[r] == "Techno"]]]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [song(r, self.g[r]) for r in rels], "lists": lists}
        said = self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        return said

    def top(self):
        return self.db.get_playlist(Name=self.rb.FOLDER, ParentID="root", Attribute=1).first()

    def pl(self, name, parent=None):
        return self.db.get_playlist(Name=name, ParentID=(parent or self.top()).ID if parent != "root" else "root").first()

    def members(self, name, parent=None):
        return [os.path.basename(sp.Content.FolderPath) for sp in sorted(self.pl(name, parent).Songs, key=lambda x: x.TrackNo)]

    def cid(self, name):
        return self.db.get_content(FolderPath=os.path.join(self.src, name)).one().ID

    def titles(self):
        return [p.Name for p in sorted(self.db.get_playlist(ParentID=self.top().ID).all(), key=lambda p: p.Seq)]

    def test_his_playlist_edits_stay(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "b.mp3"])
        mine = self.db.create_playlist("Mine")  # his own list, outside The Crate's folder
        self.db.add_to_playlist(mine, self.cid("a.mp3"))
        warm = self.db.create_playlist("Warm up", parent=self.top())  # and one inside it
        self.db.add_to_playlist(warm, self.cid("b.mp3"))
        self.db.add_to_playlist(self.pl("JL"), self.cid("c.mp3"))
        for n, r in (("JL", "b.mp3"), ("House", "a.mp3")):
            self.rb.drop_song(self.db, self.models, next(sp for sp in self.pl(n).Songs if sp.ContentID == self.cid(r)))
        self.db.delete_playlist(self.pl("Techno"))
        self.db.commit()
        self.db.session.expire_all()
        before = self.titles()
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("House"), ["b.mp3", "d.mp3"])
        self.assertEqual(self.members("Warm up"), ["b.mp3"])
        self.assertEqual(self.members("Mine", "root"), ["a.mp3"])
        self.assertEqual(self.members("All songs"), ["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.titles(), before)
        self.assertEqual(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]), "")  # in step: nothing to do

    def test_the_copy_that_stays_takes_his_playlist_places_and_marks(self):
        # the same song twice (twins.py): b.mp3 went, d.mp3 stays; b's places in his lists, at the same position,
        # and its rating, colour and My Tag pass to d before b's row goes
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        mine = self.db.create_playlist("Mine")
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.db.add_to_playlist(mine, self.cid(r))
        b = self.db.get_content(ID=self.cid("b.mp3"))
        b.Rating, b.ColorID = 5, "3"
        tag = self.models.DjmdMyTag.create(ID="77", Seq=1, Name="Peak", Attribute=0, ParentID="root",
                                            UUID="u-77")
        self.db.add(tag)
        self.db.add(self.models.DjmdSongMyTag.create(ID="78", MyTagID="77", ContentID=str(b.ID), TrackNo=1,
                                                      UUID="u-78"))
        self.db.commit()
        gone, keep = os.path.join(self.src, "b.mp3"), os.path.join(self.src, "d.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        rels = ["a.mp3", "c.mp3", "d.mp3"]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "forget": [gone],
               "handover": {gone: keep}, "songs": [song(r, self.g[r]) for r in rels],
               "lists": [["All songs", rels], ["JL", ["a.mp3", "d.mp3"]]]}
        self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertEqual(self.members("Mine", "root"), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])
        d = self.db.get_content(ID=self.cid("d.mp3"))
        self.assertEqual((d.Rating, str(d.ColorID)), (5, "3"))
        self.assertEqual([t.ContentID for t in self.db.query(self.models.DjmdSongMyTag).all()], [str(d.ID)])
        self.assertIsNone(self.db.get_content(FolderPath=gone).first())

    def test_a_list_in_the_crates_folder_keeps_the_copy_that_stays_at_its_spot(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        warm = self.db.create_playlist("Warm up", parent=self.top())
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.db.add_to_playlist(warm, self.cid(r))
        self.db.commit()
        gone, keep = os.path.join(self.src, "b.mp3"), os.path.join(self.src, "d.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        rels = ["a.mp3", "c.mp3", "d.mp3"]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "forget": [gone],
               "handover": {gone: keep}, "songs": [song(r, self.g[r]) for r in rels],
               "lists": [["All songs", rels], ["JL", ["a.mp3", "d.mp3"]], ["House", ["a.mp3", "d.mp3"]],
                         ["Techno", ["c.mp3"]]]}
        self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertEqual(self.members("Warm up"), ["a.mp3", "d.mp3", "c.mp3"])
        self.assertEqual(self.members("JL"), ["a.mp3", "d.mp3"])
        self.assertEqual(his_lists(self.dir), set())  # the handover is no edit of his
        self.assertIn(str(self.cid("d.mp3")), ours(self.dir, "JL"))  # and the copy that stays is The Crate's there

    def test_a_copy_whose_kept_copy_has_no_row_stays(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        mine = self.db.create_playlist("Mine")
        for r in ("a.mp3", "b.mp3", "c.mp3"):
            self.db.add_to_playlist(mine, self.cid(r))
        self.db.commit()
        gone = os.path.join(self.src, "b.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        keep = self.put("d.ogg", 9, where=self.src)  # a kind of file rekordbox doesn't take: no row for it
        rels = ["a.mp3", "c.mp3"]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "forget": [gone],
               "handover": {gone: keep}, "songs": [song(r, self.g[r]) for r in rels] + [song("d.ogg", "House")],
               "lists": [["All songs", rels + ["d.ogg"]]]}
        said = self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIn("PROBLEM", said)
        self.assertEqual(self.members("Mine", "root"), ["a.mp3", "b.mp3", "c.mp3"])

    def twins_job(self, rels, gone, keep, sure=()):
        return {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "forget": [gone],
                "handover": {gone: keep}, "songs": [song(r, self.g[r]) for r in rels],
                "lists": [["All songs", rels]], "dir": self.dir, "facts": os.path.join(self.dir, "facts.json"),
                "sure": list(sure), "twins": [gone]}

    def bank(self, name):
        m = self.models
        b = m.DjmdHotCueBanklist(ID=self.db.generate_unused_id(m.DjmdHotCueBanklist), Name="Set", Attribute=0,
                                 ParentID="root", Seq=1)
        self.db.add(b)
        self.db.add(m.DjmdSongHotCueBanklist(ID=self.db.generate_unused_id(m.DjmdSongHotCueBanklist),
                                             HotCueBanklistID=b.ID, ContentID=self.cid(name), TrackNo=1, InMsec=1000))
        self.db.commit()

    def banked(self):
        return {os.path.basename(r.Content.FolderPath) for r in self.db.query(self.models.DjmdSongHotCueBanklist).all()}

    def test_a_copy_in_a_bank_list_stays_until_his_yes_then_its_place_moves(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.put("d.mp3", 9, where=self.src)
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.bank("b.mp3")
        gone, keep = os.path.join(self.src, "b.mp3"), os.path.join(self.src, "d.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        rels = ["a.mp3", "c.mp3", "d.mp3"]
        said = self.rb.sync(self.db, self.twins_job(rels, gone, keep), self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIn("asked on the page", said)
        self.assertEqual(self.banked(), {"b.mp3"})  # the row and its bank-list place stay
        with open(os.path.join(self.dir, "facts.json")) as f:
            got = json.load(f)
        self.assertEqual(got["held"], {"b.mp3": twins.BANK})
        self.assertEqual(got["songs"]["b.mp3"], {"bank": 1})
        # his Yes: the row goes, its place in the bank list now the copy that stays
        self.rb.sync(self.db, self.twins_job(rels, gone, keep, [gone]), self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertEqual(self.banked(), {"d.mp3"})
        self.assertIsNone(self.db.get_content(FolderPath=gone).first())

    def test_a_leftover_row_of_a_file_that_became_another_is_joined_like_any_old_row(self):
        # (shown.left, not twins: never just forgotten; a place in a hot cue bank list holds that file's own cue
        # points, so that row stays beside its song, as any old row does: Health shows it as his)
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.put("d.mp3", 9, where=self.src)
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.bank("b.mp3")
        gone, keep = os.path.join(self.src, "b.mp3"), os.path.join(self.src, "d.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        job = dict(self.twins_job(["a.mp3", "c.mp3", "d.mp3"], gone, keep), twins=[])
        self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIsNotNone(self.db.get_content(FolderPath=gone).first())
        self.assertEqual(self.banked(), {"b.mp3"})

    def test_a_copy_with_his_own_grid_keeps_its_row(self):
        import numpy as np, anlz
        self.write(["a.mp3", "b.mp3"])
        self.put("d.mp3", 9, where=self.src)
        self.write(["a.mp3", "b.mp3", "d.mp3"])
        share = os.path.join(self.tmp, "share")
        env = mock.patch.dict(os.environ, {"REKORDBOX_SHARE": share})
        env.start()
        self.addCleanup(env.stop)
        G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}
        for name, first in (("b.mp3", 0.1), ("d.mp3", 0.3)):  # 200 ms apart: not the same grid
            dat, _ = anlz.files(dict(G, first=first), np.zeros((3000, 5), np.float32), "/x/" + name)
            os.makedirs(os.path.join(share, name), exist_ok=True)
            with open(os.path.join(share, name, "ANLZ0000.DAT"), "wb") as f:
                f.write(dat)
            c = self.db.get_content(FolderPath=os.path.join(self.src, name)).one()
            c.AnalysisDataPath = "/" + name + "/ANLZ0000.DAT"
        self.db.commit()
        gone, keep = os.path.join(self.src, "b.mp3"), os.path.join(self.src, "d.mp3")
        shutil.move(gone, os.path.join(self.tmp, "b-in-the-trash.mp3"))
        self.rb.sync(self.db, self.twins_job(["a.mp3", "d.mp3"], gone, keep), self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIsNotNone(self.db.get_content(FolderPath=gone).first())
        with open(os.path.join(self.dir, "facts.json")) as f:
            self.assertEqual(json.load(f)["held"], {"b.mp3": twins.GRID})

    def test_a_library_made_anew_gets_the_folder_again(self):
        self.write(["a.mp3", "b.mp3"])
        self.db.delete_playlist(self.top())  # he deleted The Crate's folder: it stays deleted
        self.db.commit()
        self.db.session.expire_all()
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertIsNone(self.top())
        import sqlalchemy  # then the library is made anew (rekordbox reset, a new Mac): another library id
        self.db.session.execute(sqlalchemy.text("UPDATE djmdProperty SET DBID = '200'"))
        self.db.session.commit()
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertIsNotNone(self.top())
        self.assertEqual(self.members("JL"), ["a.mp3", "b.mp3"])


class FinderMoveHand(Base):
    """A song he moved or renamed in Finder inside the music folder is followed (dj.moved/follow), not added again;
    and a Liked Song he moved out of its folder is not filed back in (liked.file_away)."""
    def test_moved_and_renamed_are_followed(self):
        import dj
        x = self.put("Spotify Liked Songs/x.mp3", 3, where=self.src)
        y = self.put("y.mp3", 4, where=self.src)
        cache = {}
        for rel, p in (("Spotify Liked Songs/x.mp3", x), ("y.mp3", y)):
            st = os.stat(p)
            cache[rel] = {"size": st.st_size, "mtime": int(st.st_mtime), "length": 10.0, "bpm": 120.0}
        with open(os.path.join(self.dir, dj.CACHE), "w") as fh:
            json.dump(cache, fh)
        os.rename(x, os.path.join(self.src, "x.mp3"))            # moved from Liked Songs to the top
        os.rename(y, os.path.join(self.src, "y (my edit).mp3"))  # renamed
        self.put("z.mp3", 5, where=self.src)                     # a new song of another size: not taken for either
        went = dj.follow(self.dir, self.src)
        self.assertEqual(went, {"x.mp3": "Spotify Liked Songs/x.mp3", "y (my edit).mp3": "y.mp3"})
        with open(os.path.join(self.dir, dj.CACHE)) as fh:
            now = json.load(fh)
        self.assertEqual(sorted(now), ["x.mp3", "y (my edit).mp3"])  # the notes went along: nothing listened to again

    def test_two_lookalikes_are_not_guessed(self):
        import dj
        y = self.put("y.mp3", 4, where=self.src)
        st = os.stat(y)
        with open(os.path.join(self.dir, dj.CACHE), "w") as fh:
            json.dump({"y.mp3": {"size": st.st_size, "mtime": int(st.st_mtime)}}, fh)
        os.rename(y, os.path.join(self.src, "y one.mp3"))
        shutil.copy2(os.path.join(self.src, "y one.mp3"), os.path.join(self.src, "y two.mp3"))
        self.assertEqual(dj.follow(self.dir, self.src), {})

    def test_liked_song_he_moved_out_stays_out(self):
        import liked
        link = "https://open.spotify.com/track/abc"
        with open(os.path.join(self.dir, liked.FILE), "w") as fh:
            json.dump({"ids": ["abc"]}, fh)
        with open(os.path.join(self.dir, liked.FILED), "w") as fh:
            json.dump([], fh)  # (the record is kept already: not its first run)
        p = self.put("x.mp3", 3, where=self.src)
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as fh:
            fh.write(f"{link}\tX - x\t{p}\n")
        self.assertEqual(liked.file_away(self.dir, self.src, say=lambda *a: None), 1)  # filed once, as it landed
        inside = os.path.join(self.src, "Spotify Liked Songs", "x.mp3")
        self.assertTrue(os.path.isfile(inside))
        os.rename(inside, p)  # he moved it back out to the top
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as fh:
            fh.write(f"{link}\tX - x\t{p}\n")  # (the records follow his move)
        self.assertEqual(liked.file_away(self.dir, self.src, say=lambda *a: None), 0)
        self.assertTrue(os.path.isfile(p))


    def test_an_older_grid_goes_with_its_song_and_is_offered_only_on_the_same_clock(self):
        """Use it follows a song he moved or renamed (and a FLAC made an AIFF: both lossless, the same clock); one
        made an MP3 keeps the grid but not the offer (the MP3's lead moves the clock); a new file at the old name
        never inherits it."""
        import dj, gridedit
        for rel in ("m.mp3", "f.flac", "w.wav"):
            self.put(rel, 3, where=self.src)
        cache = {r: {"size": 1, "mtime": 1, "length": 10.0, "bpm": 120.0} for r in ("m.mp3", "f.flac", "w.wav")}
        with open(os.path.join(self.dir, dj.CACHE), "w") as fh:
            json.dump(cache, fh)
        gridedit.keep_older(self.dir, [{"why": "older", "rel": r, "bpm": 124.0, "ms": 100.0, "row": str(i)}
                                       for i, r in enumerate(("m.mp3", "f.flac", "w.wav"))])
        os.makedirs(os.path.join(self.src, "Set"))
        os.rename(os.path.join(self.src, "m.mp3"), os.path.join(self.src, "Set", "m.mp3"))
        os.rename(os.path.join(self.src, "f.flac"), os.path.join(self.src, "f.aiff"))
        os.rename(os.path.join(self.src, "w.wav"), os.path.join(self.src, "w.mp3"))
        with open(os.path.join(self.dir, "dj-converted.tsv"), "w") as fh:
            fh.write("f.flac\tf.aiff\nw.wav\tw.mp3\n")
        dj.follow(self.dir, self.src)
        self.put("m.mp3", 5, where=self.src)  # (another song, later, at the old name)
        self.assertIsNotNone(gridedit.older(self.dir, "Set/m.mp3"))
        self.assertIsNone(gridedit.older(self.dir, "m.mp3"))
        self.assertIsNotNone(gridedit.older(self.dir, "f.aiff"))
        self.assertIsNone(gridedit.older(self.dir, "w.mp3"))
        self.assertEqual(len([r for r in gridedit.history(self.dir) if r.get("why") == "older"]), 3)  # (all kept)


class LedgerFile(Base):
    """The lists' record has its own file, written under a lock: a page request rewriting dj-written.json (dj.follow)
    or another library's writer can never put an older copy back."""
    def test_a_rewrite_of_the_genres_file_leaves_the_lists(self):
        ledger.keep(self.dir, "engine@u-1", {"lists": {"JL": {"ours": ["1"]}}})
        stale = os.path.join(self.dir, "dj-written.json")  # (dj.follow's read-modify-write, from before the run)
        with open(stale, "w") as fh:
            json.dump({"engine@u-1": {"1": "House"}, "lists": {}}, fh)
        self.assertEqual(ledger.one(self.dir, "engine@u-1"), {"lists": {"JL": {"ours": ["1"]}}})

    def test_two_writers_at_once_both_stay(self):
        import threading
        def run(k):
            for i in range(40):
                ledger.keep(self.dir, k, {"n": i})
        ts = [threading.Thread(target=run, args=(k,)) for k in ("rekordbox@1", "serato@x", "engine@u")]
        for x in ts:
            x.start()
        for x in ts:
            x.join()
        self.assertEqual({k: ledger.one(self.dir, k) for k in ("rekordbox@1", "serato@x", "engine@u")},
                         {k: {"n": 39} for k in ("rekordbox@1", "serato@x", "engine@u")})


class UsbCopyHand(Base):
    """The USB copy record (usbcopy.py): usb.sh, usb_tidy and layout.arrange change only The Crate's own copies."""
    def setUp(self):
        super().setUp()
        self.rels = ["a.mp3", "b.mp3", "c.mp3"]
        for n, r in enumerate(self.rels, 1):
            self.put(r, n)
        usbcopy.note(self.dir, self.src, self.crate, self.rels)  # usb.sh copied them
        for x in (mock.patch.object(usb_tidy, "decks_open", set),  # (no DJ app open; the Mac's files play through)
                  mock.patch.object(usb_tidy, "sound", lambda d, mine: True)):
            x.start()
            self.addCleanup(x.stop)

    def test_a_song_he_deleted_is_not_copied_again(self):
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.tmp, "b.mp3"))  # he took it off the USB
        os.makedirs(os.path.join(self.crate, "Mine"))
        os.rename(os.path.join(self.crate, "c.mp3"), os.path.join(self.crate, "Mine", "c (gig).mp3"))  # moved, renamed
        self.put("d.mp3", 4, where=self.src)  # a new song
        missing = ["b.mp3", "c.mp3", "d.mp3"]  # (not on the USB by name: what usb.sh would copy)
        out, off, followed = usbcopy.keep(self.dir, self.src, self.crate, missing)
        self.assertEqual(out, ["d.mp3"])
        self.assertEqual((off, followed), (["b.mp3"], 1))
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, missing)[0], ["d.mp3"])  # and never after
        self.assertTrue(usbcopy.took(self.dir, self.crate, "b.mp3") is False)  # (he took it off, not The Crate)

    def test_another_stick_of_the_same_name_gets_every_song(self):
        os.rename(self.crate, os.path.join(self.tmp, "old stick"))  # another stick called LEXAR, or this one formatted
        os.makedirs(self.crate)
        out, off, _ = usbcopy.keep(self.dir, self.src, self.crate, self.rels)
        self.assertEqual((out, off), (self.rels, []))
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, self.rels)[0], self.rels)
        for r in self.rels:  # (copied, then he takes every song off by hand: that stays his)
            self.put(r, self.rels.index(r) + 1, where=self.crate)
        usbcopy.note(self.dir, self.src, self.crate, self.rels)
        for r in self.rels:
            os.rename(os.path.join(self.crate, r), os.path.join(self.tmp, "off-" + r))
        out, off, _ = usbcopy.keep(self.dir, self.src, self.crate, self.rels)
        self.assertEqual((out, off), ([], self.rels))

    def test_a_stick_renamed_in_finder_keeps_his_delete(self):
        data = usbcopy.load(self.dir)  # (a record kept by the stick's name and size, from before: moved over once)
        data[usbcopy.volume(self.crate)] = data.pop(usbcopy.ident(self.crate))
        usbcopy.save(self.dir, data)
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.tmp, "b.mp3"))  # he took it off the USB
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["b.mp3"])[1], ["b.mp3"])
        self.assertEqual(list(usbcopy.load(self.dir)), [usbcopy.ident(self.crate)])
        with mock.patch.object(usbcopy, "label", lambda dest: "DJ USB 2"):  # then renamed the stick in Finder
            self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["b.mp3"])[0], [])

    def test_two_writers_at_once_both_stay(self):
        import threading
        names = {k: [f"{k}{i}.mp3" for i in range(25)] for k in "xyz"}
        for k, rels in names.items():
            for r in rels:
                self.put(r, 5)
        def run(rels):  # (usb.sh noting its copies while dj.py notes what it trashed or moved)
            for r in rels:
                usbcopy.put(self.dir, self.crate, os.path.join(self.crate, r), r)
        ts = [threading.Thread(target=run, args=(rels,)) for rels in names.values()]
        for x in ts:
            x.start()
        for x in ts:
            x.join()
        got = usbcopy.entry(usbcopy.load(self.dir), self.crate)["files"]
        self.assertEqual(set(got), set(self.rels) | {r for rels in names.values() for r in rels})

    def test_his_usb_delete_stays_when_the_song_moves_on_the_mac(self):
        os.rename(os.path.join(self.crate, "b.mp3"), os.path.join(self.tmp, "b.mp3"))  # he took it off the USB
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["b.mp3"])[1], ["b.mp3"])
        os.makedirs(os.path.join(self.src, "JL"))  # then the song moves on the Mac (into JL by the page)
        os.rename(os.path.join(self.src, "b.mp3"), os.path.join(self.src, "JL", "b.mp3"))
        with open(os.path.join(self.dir, usb_tidy.MOVES), "a") as fh:
            fh.write("b.mp3\tJL/b.mp3\n")
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["JL/b.mp3"])[0], [])
        # and a copy he renamed on the USB, then moved on the Mac, isn't copied a second time
        os.rename(os.path.join(self.crate, "c.mp3"), os.path.join(self.crate, "c (gig).mp3"))
        os.rename(os.path.join(self.src, "c.mp3"), os.path.join(self.src, "JL", "c.mp3"))
        with open(os.path.join(self.dir, usb_tidy.MOVES), "a") as fh:
            fh.write("c.mp3\tJL/c.mp3\n")
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["JL/c.mp3"])[0], [])

    def test_a_file_he_replaced_is_not_swapped(self):
        p = os.path.join(self.crate, "a.mp3")
        with open(p, "wb") as fh:  # he put his own edit there under the song's name
            fh.write(b"\xff\xfb" + b"his" * 900)
        mac = self.put("b.mp3", 9, where=self.src)  # the library's b changed since it was copied: The Crate's to swap
        with open(os.path.join(self.dir, usb_tidy.CHECKED), "w") as fh:  # (the safety check passed it as it is now)
            st = os.stat(mac)
            fh.write(f"b.mp3\t{st.st_size}\t{int(st.st_mtime)}\t1\n")
        b = os.path.join(self.crate, "b.mp3")
        with open(os.path.join(self.crate, "c.flac"), "wb") as fh:  # and he keeps c as another kind of file too
            fh.write(b"fLaC" + b"\x00" * 50)
        swapped, off, stuck = usb_tidy.doubles(self.src, self.crate, self.rels, d=self.dir)
        with open(p, "rb") as fh:
            self.assertTrue(fh.read().startswith(b"\xff\xfbhis"))
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "c.flac")))
        self.assertEqual(os.path.getsize(b), os.path.getsize(mac))
        self.assertEqual((swapped, off, stuck), (1, 0, 0))

    def test_a_spare_copy_is_marked_as_a_songs_only_when_its_record_says_so(self):
        """Same stem, another kind of file: taken off as a double, but the song it was copied for is the record's,
        never the name's (a copy made for "Live/a.flac" isn't a.mp3's; one for a FLAC since made an MP3 is)."""
        import dj
        for r, was in (("a.flac", "Live/a.flac"), ("b.flac", "b.flac")):
            p = os.path.join(self.crate, r)
            with open(p, "wb") as fh:
                fh.write(b"fLaC" + b"\x00" * 50)
            usbcopy.put(self.dir, self.crate, p, was)
        with open(os.path.join(self.dir, "dj-converted.tsv"), "a") as fh:
            fh.write("b.flac\tb.mp3\n")
        swapped, off, stuck = usb_tidy.doubles(self.src, self.crate, self.rels, d=self.dir)
        self.assertEqual((off, stuck), (2, 0))
        self.assertEqual(usbcopy.took_for(self.dir, self.crate, "a.flac"), "")
        self.assertEqual(usbcopy.took_for(self.dir, self.crate, "b.flac"), "b.mp3")
        self.assertEqual(dj.moves(self.dir, self.src), {"b.flac": "b.mp3"})

    def test_moves_kept_with_full_paths_are_read_inside_the_music_folder(self):
        import dj
        with open(os.path.join(self.dir, "soulseek-moved.tsv"), "w") as fh:
            fh.write(f"{self.src}/From Soulseek/a.mp3\t{self.src}/a.mp3\n/elsewhere/x.mp3\t{self.src}/x.mp3\n")
        self.assertEqual(dj.moves(self.dir, self.src), {"From Soulseek/a.mp3": "a.mp3"})

    def test_arrange_leaves_his_move_and_his_copy(self):
        os.makedirs(os.path.join(self.crate, "Mine"))
        os.rename(os.path.join(self.crate, "a.mp3"), os.path.join(self.crate, "Mine", "a.mp3"))  # his filing
        usbcopy.keep(self.dir, self.src, self.crate, ["a.mp3"])  # (usb.sh's look: the record follows his move)
        os.makedirs(os.path.join(self.crate, "Other"))
        shutil.copy2(os.path.join(self.crate, "b.mp3"), os.path.join(self.crate, "Other", "b.mp3"))  # his 2nd copy
        cfg = dict(layout.load(self.dir), mode="group")
        songs = [song(r, "House") for r in self.rels]
        moved, stuck, twice, at = layout.arrange(self.crate, songs, cfg, d=self.dir)
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "Mine", "a.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "Other", "b.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "EDM", "b.mp3")))  # The Crate's own copies filed
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "EDM", "c.mp3")))
        self.assertEqual((moved, twice), (2, 0))
        # (a folder of his own isn't one arrange looks in: the record says where the song is, for the decks' rows,
        # and usb.sh doesn't copy it again)
        self.assertEqual(usbcopy.where(self.dir, self.crate, "a.mp3"), os.path.join("Mine", "a.mp3"))
        self.assertEqual(usbcopy.keep(self.dir, self.src, self.crate, ["a.mp3"])[0], [])


if __name__ == "__main__":
    unittest.main()
