"""The same recording twice on a USB becomes one (usb_dedupe.py): a made-up user's USB with rekordbox's newer
library, Engine DJ and Serato on it. Temp folders only; never the real rekordbox library or a real USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usb_dedupe"""
import os, random, shutil, sqlite3, struct, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import engine, serato, usb_dedupe, usb_tidy, usbcopy  # noqa: E402
import rekordbox_pdb as pdb  # noqa: E402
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


THREE = "/Contents/Artist/1777 - Song.mp3"


def older(tracks, lists, plays=(), more={}):
    """A small export.pdb: tracks {id: path}, lists {id: (name, [track, ...])}, plays [(track, history list, place)],
    more {track: what else its row says}."""
    n, page = 20, pdb.PAGE
    d = bytearray(page * (2 * n + 1))
    struct.pack_into("<6I", d, 0, 0, page, n, 2 * n + 1, 5, 1)
    for k in range(n):  # (each table: its index page, and the page set aside for its first rows)
        first = 2 * k + 1
        struct.pack_into("<4I", d, 0x1C + 16 * k, k, first + 1, first, first)
        struct.pack_into("<4I", d, first * page, 0, first, k, first + 1)
        d[first * page + 0x1B] = 0x64
        struct.pack_into("<I", d, first * page + 0x2C, 0x03FFFFFF)
    p = pdb.Pdb(bytes(d))
    for i, path in tracks.items():
        p.add(pdb.TRACKS, lambda shift: pdb.track_row({"id": i, "path": path, "title": "Song", "fileName": "x"} | more.get(i, {}), shift))
    for i, (name, songs) in lists.items():
        p.add(pdb.TREE, lambda shift: pdb.tree_row({"parent": 0, "seq": i, "id": i, "folder": 0, "name": name}, shift))
        for at, t in enumerate(songs, 1):
            p.add(pdb.ENTRIES, lambda shift: pdb.entry_row({"n": at, "track": t, "list": i}, shift))
    for row in plays:
        p.add(usb_dedupe.PLAYS, lambda shift: struct.pack("<3I", *row))
    return p.done()


class Order(unittest.TestCase):
    """One list's order through a merge and its Undo."""

    def test_both_copies_in_one_list_leave_one_in_the_keepers_place(self):
        self.assertEqual(usb_dedupe.fold(["x", "a", "b", "k", "c"], [("x", "k")]), ["a", "b", "k", "c"])

    def test_alone_in_a_list_the_copy_that_stays_takes_its_very_spot(self):
        self.assertEqual(usb_dedupe.fold(["a", "x", "b"], [("x", "k")]), ["a", "k", "b"])

    def test_undo_brings_any_list_back_as_it_was(self):
        r = random.Random(4)
        for _ in range(500):
            songs = [f"s{i}" for i in range(12)]
            before = r.sample(songs, r.randint(0, 12))
            extra = r.sample(songs, 4)
            moves = [(e, r.choice([s for s in songs if s not in extra])) for e in extra]
            now = usb_dedupe.fold(before, moves)
            self.assertEqual(len(now), len(set(now)))
            self.assertEqual({dict(moves).get(s, s) for s in before}, set(now))
            self.assertEqual(usb_dedupe.unfold(now, before, moves, set(extra)), before)

    def test_undo_keeps_what_was_changed_in_the_list_since(self):
        moves, before = [("x", "k"), ("y", "m")], ["a", "x", "b", "m", "y"]
        now = usb_dedupe.fold(before, moves)
        self.assertEqual(now, ["a", "k", "b", "m"])
        self.assertEqual(usb_dedupe.unfold(["new", "b", "a", "k", "m"], before, moves, {"x", "y"}),
                         ["new", "b", "a", "x", "m", "y"])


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
        with open(self.pdbf, "wb") as f:  # (the older library: the same songs and lists, and a play of each)
            f.write(older({1: ONE, 2: TWO, 9: "/Contents/Other.mp3"}, {1: ("Warmup", [1, 2]), 2: ("Peak", [2, 9])},
                          [(9, 1, 1), (2, 1, 2), (1, 1, 3)]))

    def older_now(self):
        with open(self.pdbf, "rb") as f:
            p = pdb.Pdb(f.read())
        return ({t: path for _, _, _, t, path in pdb.tracks(p)},
                {i: [r[1] for r in sorted(rows)] for i, rows in pdb.entries(p).items()},
                sorted(struct.unpack_from("<3I", p.d, at) for _, _, at in p.rows(usb_dedupe.PLAYS)))

    def all_now(self):
        """Every library as a deck reads it: each song with what hangs on it, each list in its order."""
        rows = lambda sql: sorted(map(repr, self.rb(sql)))
        out = {t: rows(f"SELECT * FROM {t}") for t in ("content", "cue", "myTag_content", "history_content", "playlist")}
        out["lists"] = self.rb("SELECT playlist_id, content_id, sequenceNo FROM playlist_content ORDER BY 1, 3")
        con = sqlite3.connect(f"file:{self.mdb}?mode=ro", uri=True)
        try:
            path = dict(con.execute("SELECT id, path FROM Track"))
            out["tracks"] = sorted(con.execute("SELECT path, title, rating, quickCues, beatData FROM Track LEFT JOIN "
                                               "PerformanceData ON trackId = id"), key=repr)
            ents = {e: (n, t) for e, t, n in con.execute("SELECT id, trackId, nextEntityId FROM PlaylistEntity")}
            out["order"] = [path[ents[e][1]] for e in engine.chain([(e, n) for e, (n, _) in ents.items()])]
        finally:
            con.close()
        with open(os.path.join(self.ser, "Subcrates", "Warmup.crate"), "rb") as f:
            out["crate"] = f.read()
        out["older"] = self.older_now()
        return out

    def state(self):
        out = {}
        for f in (self.lib, self.pdbf, os.path.join(self.ser, "Subcrates", "Warmup.crate")):
            with open(f, "rb") as h:
                out[f] = h.read()
        con = sqlite3.connect(f"file:{self.mdb}?mode=ro", uri=True)  # (Engine's library: put back the sqlite way,
        try:                                                           #  so its rows, not its bytes, are the same)
            out[self.mdb] = list(con.iterdump())
        finally:
            con.close()
        return out

    def go(self, check=lambda *a: ""):
        """The two merged as usb_twins.py does with the very same sound twice."""
        decks = usb_dedupe.Decks(self.dir, self.usb, look=True)
        try:
            two, no = usb_dedupe.copies(decks, [self.usb + ONE, self.usb + TWO])
        finally:
            decks.close()
        return {"done": [], "unsure": no, "why": ""} if no else \
            usb_dedupe.merge(self.dir, self.usb, two, check, {e for e, _ in two})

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
        # the older library: the same lists, and what was played stays played
        self.assertEqual(self.older_now(), ({1: ONE, 9: "/Contents/Other.mp3"}, {1: [1], 2: [1, 9]},
                                            [(1, 1, 2), (1, 1, 3), (9, 1, 1)]))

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
        self.assertEqual(got["unsure"], [(self.usb + TWO, "the copies hold different cues")])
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

    def test_one_library_that_cant_be_kept_after_others_were_puts_all_back(self):
        self.made(cues_one=(1000,))
        before = self.state()
        with mock.patch.object(usb_dedupe.Serato, "keep", side_effect=OSError("the stick came out")):
            with self.assertRaises(OSError):  # (rekordbox's two and Engine's were written by then)
                self.asked()
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + ONE) and os.path.isfile(self.usb + TWO))
        self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])  # (nothing was made one: no Undo of it)

    # ---- someone else at the libraries meanwhile, a USB pulled out, The Crate killed ----

    def test_a_dj_app_opened_while_the_songs_were_read_stops_it(self):
        self.made(cues_one=(1000,))
        before, open_ = self.state(), []
        run = lambda cmd, **k: mock.Mock(returncode=0 if cmd[-1] in open_ else 1)
        with mock.patch.object(rekordbox_usb, "running", lambda: "rekordbox" in open_), \
                mock.patch.object(usb_dedupe.subprocess, "run", run):
            for app in ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite"):
                with self.subTest(app):
                    open_.clear()
                    got = self.asked(check=lambda *a: open_.append(app) or "")
                    self.assertEqual((got["done"], got["unsure"], got["why"], got["undo"]), ([], [], f"{app} is open", ""))
                    self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + TWO))
        self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    def write_too(self, lib):
        """Another program puts a new song in this library."""
        if lib == "export.pdb":
            with open(self.pdbf, "wb") as f:
                f.write(older({1: ONE, 2: TWO, 9: "/Contents/Other.mp3", 30: "/Contents/New.mp3"},
                              {1: ("Warmup", [1, 2, 30]), 2: ("Peak", [2, 9])}))
        elif lib == "Serato":
            with open(os.path.join(self.ser, "Subcrates", "Warmup.crate"), "wb") as f:
                f.write(serato.crate([TWO.lstrip("/"), "Contents/Other.mp3", "Contents/New.mp3"]))
        elif lib == "Engine DJ":
            con = sqlite3.connect(self.mdb, timeout=1)
            con.execute("INSERT INTO Track (id, path, filename) VALUES (30, '../Contents/New.mp3', 'n')")
            con.commit()
            con.close()
        else:
            self.rb("INSERT INTO content (content_id, title, path) VALUES (30, 'New', '/Contents/New.mp3')")
        return ""

    def test_a_library_someone_else_wrote_meanwhile_is_never_written_over(self):
        real = usb_dedupe.Undo.start
        for lib in ("rekordbox", "export.pdb", "Engine DJ", "Serato"):
            for late in (False, True):  # (while the songs were read, and once the new libraries were ready to be kept)
                if late and lib in ("rekordbox", "Engine DJ"):  # (sqlite lets nobody else in by then)
                    continue
                with self.subTest(lib, late=late):
                    self.setUp()
                    self.made(cues_one=(1000,))
                    was, now = self.all_now(), []
                    other = lambda: self.write_too(lib) or now.append(self.all_now())
                    with mock.patch.object(usb_dedupe.Undo, "start", lambda u, p: (real(u, p), late and other())):
                        got = self.asked(check=lambda *a: "" if late else other() or "")
                    self.assertEqual((got["done"], got["why"]), ([], f"{'rekordbox' if lib == 'export.pdb' else lib}'s "
                                                                     "library changed meanwhile: try again"))
                    self.assertEqual(self.all_now(), now[0])
                    self.assertNotEqual(now[0], was)
                    self.assertTrue(os.path.isfile(self.usb + TWO))
                    self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])
                    self.assertEqual(len(self.asked()["done"]), 1)  # (and the next press does it)

    def test_the_usb_pulled_out_while_the_libraries_are_written_keeps_its_undo(self):
        for lib in (usb_dedupe.Rekordbox, usb_dedupe.Older, usb_dedupe.EngineDJ, usb_dedupe.Serato):
            for kept in (False, True):  # (before that one was kept, and just after)
                with self.subTest(lib.__name__, kept=kept):
                    self.setUp()
                    self.made(cues_two=(3000,))
                    self.tagged()
                    before, real = self.all_now(), lib.keep

                    def gone(l):
                        if kept:
                            real(l)
                        os.rename(self.usb, self.usb + ".out")
                        raise OSError(6, "Device not configured")
                    with mock.patch.object(lib, "keep", gone):
                        got = self.asked()
                    os.rename(self.usb + ".out", self.usb)
                    self.assertEqual((got["done"], got["unsure"], got["why"]), ([], [], usb_dedupe.PARTWAY))
                    self.assertTrue(os.path.isfile(self.usb + ONE) and os.path.isfile(self.usb + TWO))
                    self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb, clear=True)], [got["undo"]])
                    self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"]),
                                     {"back": [self.usb + TWO], "gone": [], "why": ""})
                    self.assertEqual(self.all_now(), before)

    def test_an_undo_with_the_usb_pulled_out_can_be_pressed_again(self):
        self.made(cues_two=(3000,))
        before, name = self.all_now(), self.asked()["undo"]

        def gone(l):
            os.rename(self.usb, self.usb + ".out")
            raise OSError(6, "Device not configured")
        with mock.patch.object(usb_dedupe.Serato, "keep", gone):
            got = usb_dedupe.undo(self.dir, self.usb, name)
        os.rename(self.usb + ".out", self.usb)
        self.assertEqual((got["back"], got["why"]), ([], usb_dedupe.PARTWAY + " again"))
        self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb, clear=True)], [name])
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])
        self.assertEqual(self.all_now(), before)

    def test_an_undo_killed_once_the_file_was_back_is_still_offered_and_finishes(self):
        self.made(cues_two=(3000,))
        before, name = self.all_now(), self.asked()["undo"]
        for p in usb_dedupe.Undo.load(self.dir, name).d["pairs"]:
            os.rename(self.usb + p["trash"], self.usb + p["extra"])
        self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb, clear=True)], [name])
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])
        self.assertEqual(self.all_now(), before)
        self.assertTrue(os.path.isfile(self.usb + TWO))

    # ---- a stick with only the older rekordbox library ----

    def older_only(self, more):
        """more: what each song's row says too, by its number."""
        self.made()
        os.remove(self.lib)
        shutil.rmtree(os.path.join(self.usb, "Engine Library"))
        shutil.rmtree(self.ser)
        with open(self.pdbf, "wb") as f:
            f.write(older({1: ONE, 2: TWO, 9: "/Contents/Other.mp3"}, {1: ("Warmup", [1, 2]), 2: ("Peak", [2, 9])}, more=more))

    def marks(self):
        with open(self.pdbf, "rb") as f:
            p = pdb.Pdb(f.read())
        return {t: tuple(p.d[at + 0x58:at + 0x5A]) for _, _, at, t, _ in pdb.tracks(p)}

    def test_older_library_alone_the_copys_analysis_is_kept_while_its_undo_stands(self):
        self.older_only({2: {"anlz": "/PIONEER/USBANLZ/P02/0002/ANLZ0000.DAT"}})
        name = self.asked()["undo"]
        kept = {(self.usb + "/PIONEER/USBANLZ/P02/0002/ANLZ0000").casefold()}
        self.assertEqual(usb_dedupe.analysis_kept(self.dir, self.usb), kept)
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])
        self.assertEqual(usb_dedupe.analysis_kept(self.dir, self.usb), set())

    def test_older_library_alone_the_rating_and_colour_pass_over_and_undo_takes_them_back(self):
        for one, two, now in (({}, {"color": 4, "rating": 3}, (4, 3)), ({"rating": 5}, {"color": 4}, (4, 5)),
                              ({"color": 1, "rating": 5}, {}, (1, 5))):
            with self.subTest(now):
                self.setUp()
                self.older_only({1: one, 2: two})
                before, marks = self.older_now(), self.marks()
                name = self.asked()["undo"]
                self.assertEqual(self.marks(), {1: now, 9: (0, 0)})
                self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])
                self.assertEqual((self.older_now(), self.marks()), (before, marks))

    # ---- a rating or colour on each, not the same ----

    def test_two_ratings_or_colours_that_differ_keep_both_in_any_library(self):
        def rekordbox(what, one, two):
            self.made()
            self.rb("UPDATE content SET rating = 0")
            col = {"ratings": "rating", "colours": "color_id"}[what]
            for i, v in ((1, one), (2, two)):
                self.rb(f"UPDATE content SET {col} = :v WHERE content_id = :i", v=v, i=i)

        def older_one(what, one, two):
            self.older_only({i: {{"ratings": "rating", "colours": "color"}[what]: v} for i, v in ((1, one), (2, two))})

        def engine_(what, one, two):
            self.made()
            for i, v in ((1, one), (2, two)):
                self.engine("UPDATE Track SET rating = ? WHERE id = ?", v, i)
        for lib, kinds in ((rekordbox, ("ratings", "colours")), (older_one, ("ratings", "colours")), (engine_, ("ratings",))):
            for what in kinds:
                for one, two, stay in ((2, 5, True), (5, 5, False), (0, 5, False), (5, 0, False)):
                    with self.subTest(f"{lib.__name__} {what} {one} {two}"):
                        self.setUp()
                        lib(what, one, two)
                        now = self.older_now if lib is older_one else self.all_now
                        before, got = now(), self.asked()
                        if stay:
                            self.assertEqual((got["done"], got["unsure"]),
                                             ([], [(self.usb + TWO, f"the copies have different {what}")]))
                            self.assertEqual(now(), before)
                            self.assertTrue(os.path.isfile(self.usb + TWO))
                        else:
                            self.assertEqual(got["done"], [(self.usb + TWO, self.usb + ONE)])

    def test_a_third_copy_is_held_against_what_the_second_filled_in(self):
        self.made()
        shutil.copy2(self.usb + TWO, self.usb + THREE)
        self.rb("UPDATE content SET rating = 0 WHERE content_id = 1")  # (song 2 has 3 stars)
        self.rb("INSERT INTO content (content_id, title, path, rating, color_id) VALUES (3, 'Song', :p, 5, 0)", p=THREE)
        self.engine("INSERT INTO Track (id, path, filename) VALUES (7, '..' || ?, 'g')", THREE)
        got = usb_dedupe.merge(self.dir, self.usb, [(self.usb + TWO, self.usb + ONE), (self.usb + THREE, self.usb + ONE)],
                               lambda *a: "")
        self.assertEqual((got["done"], got["unsure"]), ([(self.usb + TWO, self.usb + ONE)],
                                                        [(self.usb + THREE, "the copies have different ratings")]))
        self.assertEqual(self.rb("SELECT content_id, rating FROM content WHERE content_id IN (1, 3) ORDER BY 1"), [(1, 3), (3, 5)])

    # ---- the USB taken out during an Undo ----

    def test_the_usb_taken_out_at_any_moment_of_an_undo_never_loses_it(self):
        real = {k: getattr(usb_dedupe, k) for k in ("Decks", "put_back")}

        def out():
            os.rename(self.usb, self.usb + ".out")

        def read(*a, **k):  # (before a library was read)
            out()
            return real["Decks"](*a, **k)

        def reads(kind):  # (once this library's file was seen, before it was read)
            init = kind.__init__

            def one(s, *a, **k):
                out()
                return init(s, *a, **k)
            return mock.patch.object(kind, "__init__", one)

        def written(*a, **k):  # (once every library is as it was)
            real["put_back"](*a, **k)
            out()
        for name, pull in [("before", lambda: mock.patch.object(usb_dedupe, "Decks", read)),
                           *((k.name, lambda k=k: reads(k)) for k in (usb_dedupe.Rekordbox, usb_dedupe.Older,
                                                                      usb_dedupe.EngineDJ, usb_dedupe.Serato)),
                           ("written", lambda: mock.patch.object(usb_dedupe, "put_back", written))]:
            with self.subTest(name):
                self.setUp()
                self.made(cues_two=(3000,))
                self.write_too("export.pdb")
                before, undo = self.all_now(), self.asked()["undo"]
                with pull():
                    got = usb_dedupe.undo(self.dir, self.usb, undo)
                self.assertEqual((got["back"], got["gone"]), ([], []))
                self.assertEqual(got["why"], usb_dedupe.PARTWAY + " again" if name == "written" else "the USB was taken out")
                os.rename(self.usb + ".out", self.usb)
                self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb, clear=True)], [undo])
                self.assertEqual(usb_dedupe.undo(self.dir, self.usb, undo), {"back": [self.usb + TWO], "gone": [], "why": ""})
                self.assertEqual(self.all_now(), before)
                self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    # ---- a move to the Trash that stops halfway ----

    def test_a_song_whose_move_to_the_trash_fails_halfway_is_back_in_its_place_with_its_rows(self):
        move = shutil.move

        def no_room(*a, **k):
            raise OSError(28, "No space left on device")
        fails = {"note": mock.patch.object(usbcopy, "trashed", no_room),
                 "shadow": mock.patch.object(usb_tidy.shutil, "move", lambda a, b: no_room()
                                             if os.path.basename(a).startswith("._") else move(a, b))}
        for what, fail in fails.items():
            with self.subTest(what):
                self.setUp()
                self.made()
                with open(usb_tidy.shadow(self.usb + TWO), "wb") as f:
                    f.write(b"finder's")
                before = self.all_now()
                with fail:
                    got = self.asked()
                self.assertEqual(got["done"], [])
                self.assertTrue(os.path.isfile(self.usb + TWO) and os.path.isfile(usb_tidy.shadow(self.usb + TWO)))
                self.assertEqual(self.all_now(), before)
                self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    def test_a_song_that_cant_come_back_out_of_the_trash_keeps_its_undo(self):
        def no_room(*a, **k):
            raise OSError(28, "No space left on device")
        self.made()
        before = self.all_now()
        with mock.patch.object(usbcopy, "trashed", no_room), mock.patch.object(usb_tidy, "rename", no_room):
            got = self.asked()
        self.assertEqual(got["done"], [(self.usb + TWO, self.usb + ONE)])
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"])["back"], [self.usb + TWO])
        self.assertEqual(self.all_now(), before)

    # ---- an analysis nobody can read ----

    def test_an_analysis_that_cant_be_read_keeps_both(self):
        self.made(cues_one=(1000,))
        self.rb("UPDATE content SET analysisDataFilePath = '/PIONEER/USBANLZ/P02/0002/ANLZ0000.DAT' WHERE content_id = 2")
        self.assertEqual(usb_dedupe.anlz_read(self.usb, "/PIONEER/USBANLZ/P02/0002/ANLZ0000.DAT"), (set(), b"", False))
        d = os.path.join(self.usb, "PIONEER", "USBANLZ", "P02", "0002")
        os.makedirs(d)
        for name, data in (("ANLZ0000.DAT", b""), ("ANLZ0000.EXT", b"\0" * 4096)):
            with self.subTest(name):
                with open(os.path.join(d, name), "wb") as f:
                    f.write(data)
                before = self.state()
                self.assertEqual({w for _, w in self.go()["unsure"]}, {"its cues couldn't be read"})
                self.assertEqual(self.state(), before)
                os.rename(os.path.join(d, name), os.path.join(self.t, name))
        self.assertEqual(len(self.go()["done"]), 1)

    def test_engine_cues_that_differ_keep_both(self):
        self.made()
        con = sqlite3.connect(self.mdb)
        con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (1, x'02')")
        con.commit()
        con.close()
        before = self.state()
        self.assertEqual({w for _, w in self.go()["unsure"]}, {"the copies hold different cues"})
        self.assertEqual(self.state(), before)

    # ---- one a person asked for (another encode of the song), and its Undo ----

    def asked(self, **kw):
        kw.setdefault("check", lambda *a: "")
        return usb_dedupe.merge(self.dir, self.usb, [(self.usb + TWO, self.usb + ONE)], **kw)

    def tagged(self):
        self.rb("INSERT INTO myTag_content (myTag_id, content_id) VALUES (5, 2)")
        self.rb("INSERT INTO history_content (history_id, content_id, sequenceNo) VALUES (1, 9, 1), (1, 2, 2)")

    def test_undo_puts_every_library_and_the_file_back(self):
        self.made(cues_two=(3000,))
        self.tagged()
        before = self.all_now()
        got = self.asked()
        self.assertEqual(got["done"], [(self.usb + TWO, self.usb + ONE)])
        self.assertFalse(os.path.exists(self.usb + TWO))
        self.assertEqual(self.rb("SELECT playlist_id, content_id FROM playlist_content ORDER BY 1, sequenceNo"),
                         [(1, 1), (2, 1), (2, 9)])
        self.assertEqual(self.rb("SELECT content_id FROM history_content ORDER BY sequenceNo"), [(9,), (1,)])
        self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb)], [got["undo"]])
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"]),
                         {"back": [self.usb + TWO], "gone": [], "why": ""})
        self.assertTrue(os.path.isfile(self.usb + TWO))
        self.assertEqual(self.all_now(), before)
        self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    def test_a_merge_someone_asked_for_never_gives_the_other_copys_engine_cues(self):
        self.made()  # (another encode can start a moment later: its cues would sit off the beat)
        self.asked()
        con = sqlite3.connect(self.mdb)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT quickCues FROM PerformanceData WHERE trackId = 1").fetchall(), [])

    def engine(self, sql, *a):
        con = sqlite3.connect(self.mdb)
        try:
            got = con.execute(sql, a).fetchall()
            con.commit()
            return got
        finally:
            con.close()

    def test_the_very_same_sound_gives_its_engine_cues_and_undo_gives_the_old_ones_back(self):
        self.made(cues_one=(1000,))
        self.engine("INSERT INTO PerformanceData (trackId, trackData) VALUES (1, x'0909')")  # (ONE: no cues in Engine)
        before = self.all_now()
        got = self.go()
        self.assertEqual(got["done"], [(self.usb + TWO, self.usb + ONE)])
        self.assertEqual(self.engine("SELECT trackId, quickCues FROM PerformanceData"), [(1, b"\x01")])
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"])["why"], "")
        self.assertEqual(self.all_now(), before)
        self.assertEqual(self.engine("SELECT quickCues, trackData FROM PerformanceData ORDER BY trackId"),
                         [(None, b"\x09\x09"), (b"\x01", None)])

    def test_cues_set_on_the_copy_that_stayed_since_are_kept_by_undo(self):
        self.made(cues_one=(1000,))
        got = self.go()
        self.engine("UPDATE PerformanceData SET quickCues = x'07' WHERE trackId = 1")
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"])["back"], [self.usb + TWO])
        self.assertEqual(self.engine("SELECT quickCues FROM PerformanceData ORDER BY trackId"), [(b"\x07",), (b"\x01",)])

    def test_a_file_changed_while_it_was_checked_stays(self):
        self.made(cues_one=(1000,))
        before = self.state()

        def check(decks, e, k):
            with open(e, "ab") as f:
                f.write(b"more")
            return ""
        got = self.go(check)
        self.assertEqual((got["done"], got["unsure"]), ([], [(self.usb + TWO, usb_dedupe.CHANGED)]))
        self.assertEqual(self.state(), before)
        self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    def test_a_file_changed_once_the_libraries_were_written_stays_with_its_rows_and_places(self):
        for which, told in ((TWO, True), (ONE, True), (TWO, False)):  # (the one that would go, the one that would
            with self.subTest((which, told)):                         # stay, then one only its sound tells)
                self.setUp()
                self.made(cues_one=(1000,))
                before, real = self.all_now(), usb_dedupe.Decks.write

                def write(decks, *a):
                    real(decks, *a)
                    was = os.stat(self.usb + which)
                    with open(self.usb + which, "ab" if told else "r+b") as f:
                        f.write(b"more")
                    if not told:
                        os.utime(self.usb + which, ns=(was.st_atime_ns, was.st_mtime_ns))
                with mock.patch.object(usb_dedupe.Decks, "write", write):
                    got = self.go()
                self.assertEqual((got["done"], got["unsure"], got["undo"]), ([], [(self.usb + TWO, usb_dedupe.CHANGED)], ""))
                self.assertTrue(os.path.isfile(self.usb + ONE) and os.path.isfile(self.usb + TWO))
                self.assertEqual(self.all_now(), before)
                self.assertEqual(usb_dedupe.standing(self.dir, self.usb), [])

    def test_another_usb_in_its_place_is_never_written(self):
        import usbsongs
        self.made(cues_one=(1000,))
        before = self.state()
        self.assertEqual(self.asked(who="another")["why"], "this is another USB now")
        now = [usbsongs.ident(self.usb)]
        with mock.patch.object(usbsongs, "ident", lambda usb: now[0]):  # (swapped while the songs were read)
            self.assertEqual(self.asked(check=lambda *a: now.__setitem__(0, "another") or "")["why"], "this is another USB now")
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(self.usb + TWO))

    def test_the_usb_taken_out_before_the_files_moved_keeps_its_undo(self):
        import usbsongs
        self.made(cues_one=(1000,))
        before, real, now = self.all_now(), usb_dedupe.Decks.write, [usbsongs.ident(self.usb)]
        mine = now[0]
        with mock.patch.object(usbsongs, "ident", lambda usb: now[0]):
            with mock.patch.object(usb_dedupe.Decks, "write", lambda *a: (real(*a), now.__setitem__(0, "another"))):
                got = self.asked()
            self.assertEqual((got["done"], got["unsure"]), ([], [(self.usb + TWO, "the USB was taken out")]))
            self.assertTrue(os.path.isfile(self.usb + TWO))
            now[0] = mine
            self.assertEqual(usb_dedupe.undo(self.dir, self.usb, got["undo"])["back"], [self.usb + TWO])
        self.assertEqual(self.all_now(), before)

    def test_a_write_that_fails_leaves_no_file_of_its_own_on_the_usb(self):
        p = os.path.join(self.usb, "database.crate")
        for what in ("fsync", "replace"):
            with self.subTest(what):
                with open(p, "wb") as f:
                    f.write(b"old")
                with mock.patch.object(usb_dedupe.os, what, side_effect=OSError(28, "No space left on device")):
                    self.assertRaises(OSError, usb_dedupe.put, p, b"new")
                self.assertEqual([f for f in os.listdir(self.usb) if f.startswith("database.crate")], ["database.crate"])
                with open(p, "rb") as f:
                    self.assertEqual(f.read(), b"old")

    def test_undo_keeps_a_song_added_to_a_playlist_since(self):
        self.made()
        name = self.asked()["undo"]
        self.rb("INSERT INTO content (content_id, title, path) VALUES (20, 'New', '/Contents/New.mp3')")
        self.rb("INSERT INTO playlist_content VALUES (1, 20, 2)")
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])
        self.assertEqual(self.rb("SELECT content_id FROM playlist_content WHERE playlist_id = 1 ORDER BY sequenceNo"),
                         [(1,), (2,), (20,)])

    def test_undo_with_rekordbox_open_changes_nothing_and_can_be_tried_again(self):
        self.made()
        name = self.asked()["undo"]
        before = self.state()
        with mock.patch.object(rekordbox_usb, "running", lambda: True):
            self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["why"], "rekordbox is open")
        self.assertEqual(self.state(), before)
        self.assertFalse(os.path.exists(self.usb + TWO))
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["back"], [self.usb + TWO])

    def test_an_undo_that_fails_leaves_the_merge_as_it_was(self):
        self.made()
        name, before = self.asked()["undo"], self.state()
        with mock.patch.object(usb_dedupe.Serato, "keep", side_effect=OSError("the stick came out")):
            self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["why"], "the stick came out")
        self.assertEqual(self.state(), before)
        self.assertFalse(os.path.exists(self.usb + TWO))
        self.assertEqual([u.name for u in usb_dedupe.standing(self.dir, self.usb)], [name])

    def test_once_the_usbs_trash_is_emptied_there_is_no_undo(self):
        self.made()
        self.rb("UPDATE content SET analysisDataFilePath = '/PIONEER/USBANLZ/P01/0001/ANLZ0000.DAT' WHERE content_id = 2")
        name = self.asked()["undo"]
        self.assertEqual(usb_dedupe.analysis_kept(self.dir, self.usb),
                         {(self.usb + "/PIONEER/USBANLZ/P01/0001/ANLZ0000").casefold()})
        shutil.rmtree(os.path.join(self.usb, ".Trashes"))
        self.assertEqual(usb_dedupe.standing(self.dir, self.usb, clear=True), [])
        self.assertEqual(usb_dedupe.analysis_kept(self.dir, self.usb), set())
        self.assertEqual(usb_dedupe.undo(self.dir, self.usb, name)["why"], "its Undo is no longer kept")

    def test_a_copy_the_check_refuses_stays_and_says_why(self):
        self.made(cues_two=(3000,))
        before = self.state()
        got = self.asked(check=lambda decks, e, k: "your cues are on this copy"
                         if usb_dedupe.look(decks, e)["cues"] else "")
        self.assertEqual((got["done"], got["unsure"]), ([], [(self.usb + TWO, "your cues are on this copy")]))
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
