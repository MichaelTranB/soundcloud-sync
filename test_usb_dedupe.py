"""The same recording twice on a USB becomes one (usb_dedupe.py): a made-up user's USB with rekordbox's newer
library, Engine DJ and Serato on it. Temp folders only; never the real rekordbox library or a real USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usb_dedupe"""
import os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import serato, usb_dedupe  # noqa: E402
from test_handmade import ENGINE  # noqa: E402

try:
    import rekordbox_usb
    from sqlalchemy import text
    rekordbox_usb.opened  # noqa: B018
    import pyrekordbox  # noqa: F401
    HAVE_RB = True
except ImportError:
    HAVE_RB = False

ONE, TWO = "/Contents/Artist/1405 - Song.mp3", "/Contents/Artist/1665 - Song.mp3"


@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class Dedupe(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.dir, self.usb = os.path.join(self.t, "app"), os.path.join(self.t, "Volumes", "Someones Stick")
        os.makedirs(self.dir)
        for rel in (ONE, TWO):
            os.makedirs(os.path.dirname(self.usb + rel), exist_ok=True)
            with open(self.usb + rel, "wb") as f:
                f.write(b"\xff\xfb" + b"same bytes" * 500)
        self.lib, self.pdbf, self.mdb, self.ser = usb_dedupe.files(self.usb)
        p = mock.patch.object(rekordbox_usb, "running", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(usb_dedupe.subprocess, "run", lambda *a, **k: mock.Mock(returncode=1))  # (no Engine DJ)
        q.start()
        self.addCleanup(q.stop)

    def rb(self, sql, **kw):
        db = rekordbox_usb.opened(self.lib)
        try:
            got = db.session.execute(text(sql), kw)
            rows = got.fetchall() if got.returns_rows else None
            db.session.commit()
            return rows
        finally:
            db.close()

    def made(self, cues_one=(), cues_two=()):
        """Song 1 (ONE): in "Warmup" only. Song 2 (TWO): in "Peak" and "Warmup". Engine and Serato list both."""
        rekordbox_usb.fresh(self.lib, "Someones Stick", 1)
        for cid, rel in ((1, ONE), (2, TWO)):
            self.rb("INSERT INTO content (content_id, title, path, rating, color_id) VALUES (:c, 'Song', :p, :r, 0)",
                    c=cid, p=rel, r=0 if cid == 1 else 3)
        self.rb("INSERT INTO playlist (playlist_id, sequenceNo, name, attribute, playlist_id_parent) VALUES "
                "(1, 1, 'Warmup', 0, 0), (2, 2, 'Peak', 0, 0)")
        self.rb("INSERT INTO playlist_content VALUES (1, 1, 1), (1, 2, 2), (2, 2, 1), (2, 9, 2)")
        self.rb("INSERT INTO content (content_id, title, path) VALUES (9, 'Other', '/Contents/Other.mp3')")
        for cid, cues in ((1, cues_one), (2, cues_two)):
            for i, at in enumerate(cues):
                self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (:c, :k, :a)", c=cid, k=i + 1, a=at)
        os.makedirs(os.path.dirname(self.mdb))
        con = sqlite3.connect(self.mdb)
        con.executescript(ENGINE)
        con.execute("INSERT INTO Track (id, path, filename) VALUES (1, '..' || ?, 'a'), (2, '..' || ?, 'b'), "
                    "(3, '../Contents/Other.mp3', 'c')", (ONE, TWO))
        con.execute("INSERT INTO Playlist (id, title, parentListId, isPersisted, nextListId) VALUES "
                    "(1, 'Warmup', 0, 1, 0)")
        con.execute("INSERT INTO PlaylistEntity (id, listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES (1, 1, 2, 'u-1', 2, 0), (2, 1, 3, 'u-1', 3, 0), (3, 1, 1, 'u-1', 0, 0)")
        con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (2, x'01')")
        con.commit()
        con.close()
        os.makedirs(os.path.join(self.ser, "Subcrates"))
        with open(os.path.join(self.ser, "Subcrates", "Warmup.crate"), "wb") as f:
            f.write(serato.crate([TWO.lstrip("/"), "Contents/Other.mp3"]))

    def state(self):
        out = {}
        for f in (self.lib, os.path.join(self.ser, "Subcrates", "Warmup.crate")):
            with open(f, "rb") as h:
                out[f] = h.read()
        con = sqlite3.connect(f"file:{self.mdb}?mode=ro", uri=True)  # (Engine's library: put back the sqlite way,
        try:                                                           #  so its rows, not its bytes, are the same)
            out[self.mdb] = list(con.iterdump())
        finally:
            con.close()
        return out

    def go(self):
        return usb_dedupe.merge(self.dir, self.usb, [[self.usb + ONE, self.usb + TWO]])

    def test_the_copy_with_his_cues_stays_and_every_library_points_at_it(self):
        self.made(cues_one=(1000, 2000))  # (TWO is in more lists, but ONE carries his cues: his cues win)
        got = self.go()
        self.assertEqual(got["done"], [(self.usb + TWO, self.usb + ONE)])
        self.assertTrue(os.path.isfile(self.usb + ONE))
        self.assertFalse(os.path.exists(self.usb + TWO))
        self.assertEqual(os.listdir(os.path.join(self.usb, ".Trashes", str(os.getuid()))), ["1665 - Song.mp3"])
        # rekordbox: both lists now hold ONE, once each, in order; TWO's rating passed over; his cues kept
        self.assertEqual(self.rb("SELECT playlist_id, content_id, sequenceNo FROM playlist_content ORDER BY 1, 3"),
                         [(1, 1, 1), (2, 1, 1), (2, 9, 2)])
        self.assertEqual(self.rb("SELECT content_id, rating FROM content ORDER BY 1"), [(1, 3), (9, None)])
        self.assertEqual(self.rb("SELECT count(*) FROM cue WHERE content_id = 1"), [(2,)])
        # Engine: one entry for the song in the list, the chain whole (2 -> 3 -> end)
        con = sqlite3.connect(self.mdb)
        self.assertEqual(con.execute("SELECT id FROM Track ORDER BY id").fetchall(), [(1,), (3,)])
        self.assertEqual(con.execute("SELECT trackId, quickCues FROM PerformanceData").fetchall(), [(1, b"\x01")])
        self.assertEqual(con.execute("SELECT id, trackId, nextEntityId FROM PlaylistEntity ORDER BY id").fetchall(),
                         [(2, 3, 3), (3, 1, 0)])
        con.close()
        # Serato: the crate names the copy that stays
        with open(os.path.join(self.ser, "Subcrates", "Warmup.crate"), "rb") as f:
            self.assertEqual(serato.tracks(f.read()), [ONE.lstrip("/"), "Contents/Other.mp3"])

    def test_with_no_cues_the_copy_in_more_playlists_stays(self):
        self.made()
        self.assertEqual(self.go()["done"], [(self.usb + ONE, self.usb + TWO)])
        self.assertEqual(self.rb("SELECT playlist_id, content_id FROM playlist_content ORDER BY 1, sequenceNo"),
                         [(1, 2), (2, 2), (2, 9)])

    def test_two_copies_with_different_cues_are_listed_and_nothing_is_touched(self):
        self.made(cues_one=(1000,), cues_two=(5000,))
        before = self.state()
        got = self.go()
        self.assertEqual(got["done"], [])
        self.assertEqual({p for p, _ in got["unsure"]}, {self.usb + ONE, self.usb + TWO})
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + ONE) and os.path.isfile(self.usb + TWO))

    def test_nothing_is_touched_while_rekordbox_is_open(self):
        self.made(cues_one=(1000,))
        before = self.state()
        with mock.patch.object(rekordbox_usb, "running", lambda: True):
            got = self.go()
        self.assertEqual((got["done"], got["why"]), ([], "rekordbox is open"))
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + TWO))

    def test_a_library_that_lists_only_the_copy_that_would_go_keeps_both(self):
        self.made(cues_one=(1000,))
        con = sqlite3.connect(self.mdb)
        con.execute("DELETE FROM PlaylistEntity WHERE trackId = 1")
        con.execute("DELETE FROM Track WHERE id = 1")  # (Engine knows only TWO)
        con.commit()
        con.close()
        got = self.go()
        self.assertEqual(got["done"], [])
        self.assertEqual(got["unsure"], [(self.usb + TWO, "Engine DJ lists only this copy")])
        self.assertTrue(os.path.isfile(self.usb + TWO))

    def test_any_failure_puts_every_library_back_and_both_files_stay(self):
        self.made(cues_one=(1000,))
        before = self.state()
        with mock.patch.object(usb_dedupe, "serato_merge", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.go()
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + ONE) and os.path.isfile(self.usb + TWO))
        self.assertTrue(os.listdir(os.path.join(self.dir, usb_dedupe.SAVED)))  # (the copies set aside are kept)


if __name__ == "__main__":
    unittest.main()
