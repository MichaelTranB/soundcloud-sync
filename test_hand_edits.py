"""What you change by hand in rekordbox (on the Mac or the USB) or Engine DJ wins: The Crate reads it first and never
writes its own value back over it. One test per field; beat grids and the decks' own analysis are in
test_grid_carry (Carry, Own). Run with:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_hand_edits"""
import json, os, shutil, tempfile, unittest
from unittest import mock

import numpy as np
from sqlalchemy import text

import anlz, cues, dj, genres, naming, place, rekordbox_usb, tempo

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)

G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}


class Usb(unittest.TestCase):
    """The USB's own rekordbox library, written by rekordbox_usb.one(), then changed by hand."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "music")
        self.mac = os.path.join(self.d, "share", "PIONEER", "USBANLZ", "abc", "def", "ANLZ0000.DAT")
        for p in (self.usb, self.src, os.path.dirname(self.mac)):
            os.makedirs(p)
        self.rel = "a.mp3"
        os.makedirs(place.folder(self.usb))
        with open(os.path.join(place.folder(self.usb), self.rel), "wb") as f:
            f.write(b"\0" * 1000)
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(self.mac[:-3] + part, "wb") as f:
                f.write(data)
        self.song = {"rel": self.rel, "bpm": 120, "genres": ["House"], "title": "Song", "artist": "Maker",
                     "key": "k1", "tag_genre": "", "named": {"title": ["Song"], "artist": ["Maker"]}}
        self.run_once()

    def run_once(self, lists=None):
        job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
               "songs": [dict(self.song)], "lists": lists if lists is not None else [["House", [self.rel]]]}
        known = {self.rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=self.mac, bpm=tempo.grid(self.mac))}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            return rekordbox_usb.one(job, is_open=lambda: False)

    def sql(self, q, **p):
        lib = rekordbox_usb.opened(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"))
        try:
            r = lib.session.execute(text(q), p)
            rows = r.fetchall() if r.returns_rows else None
            lib.session.commit()
            return rows
        finally:
            lib.close()

    def test_genre_typed_on_the_usb_becomes_his_pick_and_stays(self):
        with open(os.path.join(self.d, dj.WRITTEN), "w") as f:  # what the last run left there
            json.dump({"rekordbox-usb": rekordbox_usb.genres_there({"usb": self.usb, "songs": [self.song]})}, f)
        self.sql("INSERT INTO genre (genre_id, name) VALUES (9, 'Techno')")
        self.sql("UPDATE content SET genre_id = 9")
        there = {"rekordbox-usb": rekordbox_usb.genres_there({"usb": self.usb, "songs": [self.song]})}
        self.assertEqual(there["rekordbox-usb"], {self.rel: "Techno"})
        self.assertEqual(dj.adopt(self.d, [self.song], there), 1)
        self.assertEqual(genres.load(self.d)["songs"]["k1"], ["Techno"])
        self.song["genres"] = ["Techno"]  # (the page and every library now go by his pick)
        self.run_once()
        self.assertEqual(self.sql("SELECT g.name FROM content c JOIN genre g ON g.genre_id = c.genre_id"),
                         [("Techno",)])

    def test_a_new_name_waits_for_rekordbox_to_close(self):
        """(a rename due while rekordbox was open stopped the whole update: KeyError 'rel')"""
        import waiting
        self.song.update(title="Song (Extended Mix)")
        job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
               "songs": [dict(self.song)], "lists": [["House", [self.rel]]]}
        self.assertEqual(rekordbox_usb.one(job, is_open=lambda: True), rekordbox_usb.OPEN)
        self.assertEqual(waiting.load(self.d)["parts"]["usb"], 1)
        self.assertEqual(self.sql("SELECT title FROM content"), [("Song",)])  # (open: nothing written)
        self.run_once()
        self.assertEqual(self.sql("SELECT title FROM content"), [("Song (Extended Mix)",)])

    def test_a_row_with_no_file_is_left_out_and_named(self):
        self.song.update(title="Song (Extended Mix)")
        job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
               "songs": [{"title": "Lost\nOne"}, dict(self.song), {"rel": None, "key": "k9"}, None],
               "lists": [["House", [self.rel]]]}
        with mock.patch("usbroles.guard", return_value=True):
            said = rekordbox_usb.write(job, is_open=lambda: False)
        self.assertEqual(said.splitlines()[-1], "PROBLEM: 3 songs were left out, with no file to play: Lost One, k9, no name")
        r = mock.Mock(returncode=0, stderr="", stdout=said + "\n")
        with mock.patch("dj.subprocess.run", return_value=r), mock.patch("dj.PY", __file__):
            dj.rekordbox_usb(self.d, self.src, [], [], self.usb, "STICK")
        log = dj.read(self.d, "dj.log")
        self.assertIn('rekordbox on "STICK": 1 track', log)  # (what was written, still said)
        self.assertLess(log.index("PROBLEM"), log.index('rekordbox on "STICK"'))  # (app.apps_left reads the last one)
        import autodecks  # (and the run isn't counted as complete)
        self.assertEqual(autodecks.problems(log), "3 songs were left out, with no file to play: Lost One, k9, no name")
        self.assertEqual(self.sql("SELECT title FROM content"), [("Song (Extended Mix)",)])  # (the others went on)

    def test_title_typed_on_the_usb_stays_when_the_song_is_renamed(self):
        self.sql("UPDATE content SET title = 'My Edit'")
        self.song.update(title="Song (Extended Mix)", named={"title": ["Song"], "artist": ["Maker"]})
        self.run_once()
        self.assertEqual(self.sql("SELECT title FROM content"), [("My Edit",)])

    def test_rating_colour_and_comment_set_on_the_usb_stay(self):
        self.sql("UPDATE content SET rating = 5, color_id = 3, djComment = 'peak time'")
        self.song.update(genres=["Trap"])  # (a run that does change the row)
        self.run_once()
        self.assertEqual(self.sql("SELECT rating, color_id, djComment FROM content"), [(5, 3, "peak time")])

    def test_his_own_playlist_outside_the_crates_folder_stays(self):
        self.sql("INSERT INTO playlist (playlist_id, sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (50, 9, 'Saturday set', 0, 0, 0)")
        self.sql("INSERT INTO playlist_content (playlist_id, content_id, sequenceNo) "
                 "SELECT 50, content_id, 1 FROM content")
        self.run_once(lists=[["House", [self.rel]], ["Techno", [self.rel]]])
        self.assertEqual(self.sql("SELECT name, playlist_id_parent FROM playlist WHERE playlist_id = 50"),
                         [("Saturday set", 0)])
        self.assertEqual(len(self.sql("SELECT * FROM playlist_content WHERE playlist_id = 50")), 1)


class MacAndEngine(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.song = {"rel": "a.mp3", "key": "k1", "genres": ["House"], "title": "Song", "artist": "Maker",
                     "tag_genre": "House"}

    def test_genre_typed_in_rekordbox_or_engine_becomes_his_pick(self):
        for where in ("rekordbox", "engine"):
            with self.subTest(where=where):
                if os.path.exists(os.path.join(self.d, "genres.json")):
                    os.remove(os.path.join(self.d, "genres.json"))
                dj.remember(self.d, {where: {"a.mp3": "House"}})
                self.assertEqual(dj.adopt(self.d, [self.song], {where: {"a.mp3": "House"}}), 0)  # unchanged
                self.assertEqual(dj.adopt(self.d, [self.song], {where: {"a.mp3": ""}}), 0)  # emptied: not a pick
                self.assertEqual(dj.adopt(self.d, [self.song], {where: {"a.mp3": "Techno"}}), 1)
                self.assertEqual(genres.load(self.d)["songs"]["k1"], ["Techno"])

    def test_name_typed_on_a_deck_stays(self):
        song = {"title": "Song (Extended Mix)", "artist": "Maker", "named": {"title": ["Song"], "artist": ["Maker"]}}
        self.assertEqual(naming.follows(song, "Song", "Maker"), {"title": "Song (Extended Mix)"})  # ours: follows
        self.assertEqual(naming.follows(song, "My Edit", "Maker"), {})  # typed by hand: stays


    def test_a_usb_library_is_compared_only_with_what_that_stick_showed(self):
        dj.remember(self.d, {"engine@LEXAR": {"a.mp3": "House"}, "rekordbox-usb@LEXAR": {"a.mp3": "House"}})
        old = {"engine@OLDSTICK": {"a.mp3": "Trap"}, "rekordbox-usb@OLDSTICK": {"a.mp3": "Trap"}}
        self.assertEqual(dj.adopt(self.d, [self.song], old), 0)  # a stick synced months ago: not his edit
        dj.remember(self.d, old)
        self.assertEqual(dj.adopt(self.d, [self.song], {"engine@OLDSTICK": {"a.mp3": "Techno"}}), 1)  # typed there
        self.assertEqual(genres.load(self.d)["songs"]["k1"], ["Techno"])

    def test_the_one_record_from_before_sticks_were_kept_apart_still_counts(self):
        with open(os.path.join(self.d, dj.WRITTEN), "w") as f:
            json.dump({"engine": {"a.mp3": "House"}}, f)
        self.assertEqual(dj.adopt(self.d, [self.song], {"engine@LEXAR": {"a.mp3": "Techno"}}), 1)
        dj.remember(self.d, {"engine@LEXAR": {"a.mp3": "Techno"}})
        self.assertEqual(json.load(open(os.path.join(self.d, dj.WRITTEN))), {"engine@LEXAR": {"a.mp3": "Techno"}})


class Run(unittest.TestCase):
    """dj.once() on a stick with only the USB's rekordbox library (no Engine, no rekordbox on the Mac): a genre The
    Crate wrote there is remembered as written, so it's never taken back as a hand edit over his next pick."""
    def test_a_genre_the_crate_wrote_on_the_usb_is_not_taken_for_his(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        vols, src = os.path.join(d, "Volumes"), os.path.join(d, "music")
        os.makedirs(os.path.join(vols, "LEXAR"))
        with open(os.path.join(d, "usb.txt"), "w") as f:
            f.write("LEXAR")
        usb_lib, page = {"a.mp3": "House"}, ["House"]

        def library(dir, src):
            return [{"rel": "a.mp3", "key": "k1", "genres": list(genres.load(dir)["songs"].get("k1") or page),
                     "title": "Song", "artist": "Maker", "tag_genre": ""}]

        def write_usb(dir, src, songs, lists, stick, usb, mine=()):
            usb_lib["a.mp3"] = songs[0]["genres"][0]

        quiet = dict(follow=None, better=None, convert=None, analyse=None, place=None, grids=None, settle=None, grid_check=None,
                     smart_due=False, cues=None, rekordbox=False, playlists=[])
        with mock.patch.multiple(dj, library=library, rekordbox_usb=write_usb,
                                 seen=lambda dir, src, songs, stick: {"rekordbox-usb@LEXAR": dict(usb_lib)},
                                 **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()}), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: True), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch("engine.write", lambda *a: ""), mock.patch("serato.write", lambda *a: ""):
            dj.once(d, src, vols)  # House everywhere
            genres.save(d, {**genres.load(d), "songs": {"k1": ["Trap"]}})  # his pick on the page
            dj.once(d, src, vols)  # Trap goes to the USB
            self.assertEqual(usb_lib["a.mp3"], "Trap")
            genres.save(d, {**genres.load(d), "songs": {"k1": ["Techno"]}})  # and then another
            dj.once(d, src, vols)
        self.assertEqual(genres.load(d)["songs"]["k1"], ["Techno"])
        self.assertEqual(usb_lib["a.mp3"], "Techno")

class Cues(unittest.TestCase):
    """cues.merge: a cue moved by hand in one place reaches the others; when two places were changed since the
    last run, the newest edit wins; a cue is never deleted."""
    def place(self, name, kind, have, t):
        return cues.Place(name, kind, {"a.mp3": {"cues": have, "time": t}}, True)

    def test_newest_hand_edit_wins_everywhere(self):
        base = {"hot:A": {"ms": 1000}}
        mac = self.place("rekordbox", "mac", {"hot:A": {"ms": 2000}}, 100.0)  # moved on the Mac first
        usb = self.place("usb", "usbdb", {"hot:A": {"ms": 3000}}, 200.0)  # then on the USB
        truth, hist = dict(base), []
        writes, brought = cues.merge("a.mp3", [mac, usb], truth, {"rekordbox": dict(base), "usb": dict(base)}, hist)
        self.assertEqual(truth["hot:A"]["ms"], 3000)
        self.assertEqual(writes, {"rekordbox": {"hot:A": {"ms": 3000}}})
        self.assertEqual(brought, {"usb": 1})
        self.assertEqual(hist[0]["old"], {"ms": 2000})  # (the one replaced is kept for Undo)

    def test_a_cue_only_one_place_has_is_sent_never_deleted(self):
        mac = self.place("rekordbox", "mac", {"hot:A": {"ms": 2000}, "hot:B": {"ms": 5000}}, 100.0)
        usb = self.place("usb", "usbdb", {"hot:A": {"ms": 2000}}, 100.0)
        truth = {"hot:A": {"ms": 2000}}
        writes, _ = cues.merge("a.mp3", [mac, usb], truth, {"rekordbox": {"hot:A": {"ms": 2000}},
                                                             "usb": {"hot:A": {"ms": 2000}}}, [])
        self.assertEqual(writes, {"usb": {"hot:B": {"ms": 5000}}})
        self.assertNotIn("rekordbox", writes)


if __name__ == "__main__":
    unittest.main()
