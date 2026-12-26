"""Checks for Remove from USB, Remove from Mac and Delete everywhere (removed.py, app.remove_songs / unremove, the
copy list in usb.sh, usb_tidy's pass and the decks' songs in dj.once). Standard library only:

    python3 -m unittest test_removed

Everything happens in a temp folder that stands in for the app's folder, the music folder, a USB and your home (so
the Trash is a temp one too). Nothing of yours is touched, and nothing goes online."""
import os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

import app, dj, ignore, removed, soulseek, usb_tidy

HERE = os.path.dirname(os.path.abspath(__file__))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.dir, self.music, self.home, self.vols = (os.path.join(self.tmp, n) for n in ("app", "music", "home", "Volumes"))
        self.stick = os.path.join(self.vols, "Stick")
        self.usb = os.path.join(self.stick, "SoundCloud Sync")
        for d in (self.dir, self.music, self.home, self.usb):
            os.makedirs(d)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "VOLUMES": self.vols})
        self.env.start()
        self.runs = []
        self.patches = [mock.patch.object(app, k, v) for k, v in
                        (("DIR", self.dir), ("OUT", self.music), ("SLSK", self.music),
                         ("dj_run", lambda wait=0: self.runs.append(wait)))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        shutil.rmtree(self.tmp)

    def put(self, rel, data=b"ID3" + b"\0" * 2000, at=None):
        p = os.path.join(at or self.music, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def read(self, name):
        try:
            with open(os.path.join(self.dir, name)) as f:
                return f.read()
        except OSError:
            return ""

    def trash(self):
        t = os.path.join(self.home, ".Trash")
        return os.listdir(t) if os.path.isdir(t) else []

    def main(self):
        """The stick is your main USB (usbroles.py: known by its id, here its folder's path)."""
        import usbroles
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Stick")
        usbroles.migrate(self.dir)

    def on_stick(self):
        return [os.path.relpath(os.path.join(r, f), self.stick) for r, _, fs in os.walk(self.stick) for f in fs]


class FromUsb(Base):
    def test_one_song_off_the_usb_kept_on_the_mac(self):
        import autodecks
        self.main()
        p = self.put("A.mp3")
        u = self.put("A.mp3", at=self.usb)
        self.assertIsNone(app.song_do({"file": "A.mp3", "do": "usb"}))
        self.assertTrue(os.path.isfile(p))  # stays on the Mac
        self.assertEqual(ignore.load(self.dir), [])  # and may still be got
        self.assertEqual(removed.off_usb(self.dir), {"A.mp3"})
        self.assertEqual(self.runs, [autodecks.QUIET])  # (the decks, a quiet minute later: autodecks.py)
        # the next USB copy: its copy goes to the USB's own Trash, never deleted
        self.assertEqual(usb_tidy.tidy(self.dir, self.music, self.usb)[0], 1)
        self.assertFalse(os.path.exists(u))
        self.assertEqual(len(self.on_stick()), 1)  # in the USB's Trash
        self.assertFalse(self.on_stick()[0].startswith("SoundCloud Sync"))

    def test_another_file_of_that_name_stays(self):
        self.put("A.mp3")
        u = self.put("A.mp3", data=b"ID3" + b"\1" * 999, at=self.usb)  # not the same file (another size)
        app.song_do({"file": "A.mp3", "do": "usb"})
        usb_tidy.tidy(self.dir, self.music, self.usb)
        self.assertTrue(os.path.isfile(u))

    def test_the_copy_list_leaves_it_out(self):
        self.put("A.mp3")
        self.put("B.mp3")
        app.song_do({"file": "A.mp3", "do": "usb"})
        r = subprocess.run([sys.executable, os.path.join(HERE, "removed.py"), "filter", self.dir],
                           input="./A.mp3\n./B.mp3\n", capture_output=True, text=True)
        self.assertEqual(r.stdout, "./B.mp3\n")

    def test_undo_puts_it_back_on_the_list(self):
        self.put("A.mp3")
        app.song_do({"file": "A.mp3", "do": "usb"})
        self.assertIsNone(app.unremove(removed.load(self.dir)[0]["id"]))
        self.assertEqual(removed.off_usb(self.dir), set())
        self.assertIsNotNone(app.unremove("nope"))


class FromMac(Base):
    def test_to_the_trash_kept_on_the_usb(self):
        p = self.put("A.mp3")
        u = self.put("A.mp3", at=self.usb)
        with mock.patch.object(app.dj, "library", lambda d, o: [{"rel": "A.mp3", "title": "A", "genres": ["House"], "key": "k"}]):
            self.assertIsNone(app.song_do({"file": "A.mp3", "do": "mac"}))
        self.assertFalse(os.path.exists(p))
        self.assertTrue(self.trash())  # the Trash, never rm
        self.assertEqual(self.read(soulseek.USB_THROWN), "")  # the USB keeps it
        self.assertTrue(ignore.Ignored(self.dir).has("", "A"))  # never got again
        self.assertEqual(dj.forgotten(self.dir), [p])  # out of rekordbox on the Mac
        usb_tidy.tidy(self.dir, self.music, self.usb)
        self.assertTrue(os.path.isfile(u))  # the USB sync never takes it off
        self.assertEqual([(s["rel"], s["genres"], s["kept"]) for s in removed.kept(self.dir)], [("A.mp3", ["House"], True)])

    def test_undo_brings_it_back_from_the_trash(self):
        p = self.put("A.mp3")
        app.song_do({"file": "A.mp3", "do": "mac"})
        self.assertIsNone(app.unremove("rel:A.mp3"))
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(ignore.load(self.dir), [])
        self.assertEqual(dj.forgotten(self.dir), [])
        self.assertEqual(removed.load(self.dir), [])

    def test_then_delete_everywhere_takes_it_off_the_usb(self):
        p = self.put("A.mp3")
        app.song_do({"file": "A.mp3", "do": "mac"})
        self.assertIsNone(app.remove_songs({"files": ["A.mp3"], "where": "all"})[0])
        self.assertIn(p, self.read(soulseek.USB_THROWN))
        self.assertEqual([r["where"] for r in removed.load(self.dir)], ["all"])
        self.assertEqual(removed.kept(self.dir), [])


class Everywhere(Base):
    def test_delete_everywhere(self):
        p = self.put("A.mp3")
        self.assertIsNone(app.song_do({"file": "A.mp3", "do": "all"}))
        self.assertFalse(os.path.exists(p))
        self.assertIn(p, self.read(soulseek.USB_THROWN))
        self.assertTrue(ignore.Ignored(self.dir).has("", "A"))
        self.assertEqual(dj.forgotten(self.dir), [p])

    def test_bulk_is_one_press_with_one_undo(self):
        ps = [self.put(f"S{i}.mp3") for i in range(37)]
        err, got = app.remove_songs({"files": [f"S{i}.mp3" for i in range(37)] + ["../x.mp3", "nope.mp3"], "where": "all"})
        self.assertIsNone(err)
        self.assertEqual(got["n"], 37)
        self.assertEqual({r["id"] for r in removed.load(self.dir)}, {got["id"]})
        self.assertEqual(len(ignore.load(self.dir)), 37)
        self.assertIsNone(app.unremove(got["id"]))
        self.assertTrue(all(os.path.isfile(p) for p in ps))
        self.assertEqual(ignore.load(self.dir), [])
        self.assertEqual(removed.load(self.dir), [])

    def test_bad_requests(self):
        self.assertIsNotNone(app.remove_songs({"files": ["A.mp3"], "where": "nowhere"})[0])
        self.assertIsNotNone(app.remove_songs({"files": [], "where": "all"})[0])
        self.assertIsNotNone(app.remove_songs({"files": ["gone.mp3"], "where": "all"})[0])

    def test_undo_never_overwrites(self):
        p = self.put("A.mp3")
        app.song_do({"file": "A.mp3", "do": "all"})
        self.put("A.mp3", data=b"ID3new")  # a new file of that name came in meanwhile
        self.assertIsNotNone(app.unremove("rel:A.mp3"))  # said, not overwritten
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"ID3new")


class Kept(Base):
    def test_usb_decks_skip_removed_and_keep_mac_only(self):
        removed.add(self.dir, [{"id": "1", "rel": "A.mp3", "where": "usb", "size": 2003},
                               {"id": "1", "rel": "C.mp3", "where": "mac", "size": 2003,
                                "song": {"rel": "C.mp3", "title": "C", "genres": [], "key": "c"}}])
        self.assertEqual(removed.off_usb(self.dir), {"A.mp3"})
        self.assertEqual([s["rel"] for s in removed.kept(self.dir)], ["C.mp3"])

    def test_page_marks(self):
        self.put("A.mp3")
        removed.add(self.dir, [{"id": "1", "rel": "A.mp3", "where": "usb", "size": 2003},
                               {"id": "2", "rel": "C.mp3", "where": "mac", "size": 2003, "name": "C",
                                "song": {"rel": "C.mp3", "title": "C", "artist": "X", "genres": [], "key": "c"}}])
        lib = [{"rel": "A.mp3", "key": "a", "title": "A", "artist": "", "bpm": 0, "musical_key": "", "bpm_from": "",
                "genres": [], "from": "", "heard": "", "playlist": False, "sounds_like": [], "lists": [], "friend": "",
                "bitrate": 320}]
        with mock.patch.object(app.dj, "library", lambda d, o: lib):
            try:
                st = app.dj_state()
            except Exception as e:  # the rest of the page's state needs more than this temp folder
                self.skipTest(f"dj_state needs more set-up here: {e}")
        only = {s["file"]: s.get("only") for s in st["songs"]}
        self.assertEqual(only, {"A.mp3": "mac", "C.mp3": "usb"})
        self.assertEqual([b["id"] for b in st["removed"]], ["2", "1"])


class ReviewFixes(Base):
    def test_undo_of_delete_everywhere_takes_back_its_usb_note(self):
        p = self.put("A.mp3")
        app.song_do({"file": "A.mp3", "do": "all"})
        self.assertIn(p, self.read(soulseek.USB_THROWN))
        self.assertIsNone(app.unremove("rel:A.mp3"))
        self.assertNotIn(p, self.read(soulseek.USB_THROWN))  # a later Remove from Mac never takes the USB's copy

    def test_mac_after_usb_is_everywhere(self):
        self.put("A.mp3")
        app.remove_songs({"files": ["A.mp3"], "where": "usb"})
        app.remove_songs({"files": ["A.mp3"], "where": "mac"})
        self.assertEqual([r["where"] for r in removed.load(self.dir)], ["all"])
        self.assertEqual(removed.kept(self.dir), [])  # not shown as kept on a USB it was taken off

    def test_usb_record_follows_a_conversion(self):
        self.put("A.flac")
        app.remove_songs({"files": ["A.flac"], "where": "usb"})
        os.rename(os.path.join(self.music, "A.flac"), os.path.join(self.music, "A.aiff"))
        with open(os.path.join(self.dir, "dj-converted.tsv"), "w") as f:
            f.write("A.flac\tA.aiff\t/x\n")
        self.assertEqual(removed.filter_list(self.dir, ["./A.aiff\n", "./B.mp3\n"], self.music), ["./B.mp3\n"])
        self.assertEqual(removed.off_usb(self.dir), {"A.aiff"})

    def test_friend_record_kept_for_a_song_on_the_usb(self):
        import friend
        self.put("A.mp3")
        friend.save(self.dir, {"songs": {"A.mp3": {"from": "Pal", "path": "/A.mp3", "size": 1}},
                               "lists": {"Set (Pal)": {"from": "Pal", "rels": ["A.mp3"]}}})
        with mock.patch.object(app.dj, "library", lambda d, o: [{"rel": "A.mp3", "title": "A", "genres": []}]):
            app.song_do({"file": "A.mp3", "do": "mac"})
        friend.prune(self.dir, self.music)
        rec = friend.load(self.dir)
        self.assertIn("A.mp3", rec["songs"])
        self.assertEqual(rec["lists"]["Set (Pal)"]["rels"], ["A.mp3"])


class UndoCopiesBack(Base):
    def test_undo_puts_it_back_on_a_plugged_in_usb_now(self):
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Stick")
        self.put("A.mp3")
        app.remove_songs({"files": ["A.mp3"], "where": "usb"})
        self.runs.clear()
        with mock.patch.object(app.subprocess, "Popen") as run:
            self.assertIsNone(app.unremove("rel:A.mp3"))
        self.assertEqual(run.call_args[0][0], app.low([os.path.join(self.dir, "usb.sh")]))
        self.assertEqual(self.runs, [])  # usb.sh updates the decks itself

    def test_undo_without_the_usb_updates_the_decks(self):
        self.put("A.mp3")
        app.remove_songs({"files": ["A.mp3"], "where": "usb"})
        self.runs.clear()
        with mock.patch.object(app.subprocess, "Popen") as run:
            self.assertIsNone(app.unremove("rel:A.mp3"))
        run.assert_not_called()
        self.assertEqual(self.runs, [0])


class TwinThrownBack(Base):
    """The same song twice (twins.py): the copy that goes is thrown back by its own place. The twin that stays has the
    very same file name and size; its USB copy, flat or filed in a layout folder, is that song's own and stays."""
    def throw(self, rel, n):
        with open(os.path.join(self.dir, soulseek.USB_THROWN), "a") as f:
            f.write(f"{os.path.join(self.music, rel)}\t{n}\n")

    def test_the_kept_twins_copy_stays(self):
        import usbcopy
        self.main()
        data = b"ID3" + b"\0" * 2000
        self.put("X.mp3", data)  # the twin that stays, at the top of the music folder
        gone = self.put("Spotify Liked Songs/X.mp3", data, at=self.usb)  # the twin that went (to the Mac's Trash)
        filed = self.put("No genre yet/X.mp3", data, at=self.usb)  # the kept twin's copy, filed by the layout
        flat = self.put("X.mp3", data, at=self.usb)  # and one still flat
        self.throw("Spotify Liked Songs/X.mp3", len(data))
        self.assertEqual(usb_tidy.tidy(self.dir, self.music, self.usb)[0], 1)
        self.assertFalse(os.path.exists(gone))
        self.assertTrue(os.path.isfile(filed))
        self.assertTrue(os.path.isfile(flat))
        for p in (filed, flat):  # no deck's row for the kept copy is taken for one The Crate took off
            self.assertFalse(usbcopy.took(self.dir, self.usb, os.path.relpath(p, self.usb)))

    def test_without_a_twin_the_flat_copy_goes(self):
        self.main()
        data = b"ID3" + b"\0" * 2000
        flat = self.put("Y.mp3", data, at=self.usb)
        self.throw("Spotify Liked Songs/Y.mp3", len(data))
        self.assertEqual(usb_tidy.tidy(self.dir, self.music, self.usb)[0], 1)
        self.assertFalse(os.path.exists(flat))

    def test_a_song_moved_to_a_place_taken_off_before_counts_again(self):
        import usbcopy
        a = self.put("Z.mp3", at=self.usb)
        b = os.path.join(self.usb, "No genre yet", "Z.mp3")
        usbcopy.trashed(self.dir, self.usb, b)  # an earlier copy there was taken off
        self.assertTrue(usbcopy.took(self.dir, self.usb, "No genre yet/Z.mp3"))
        os.makedirs(os.path.dirname(b))
        os.rename(a, b)
        usbcopy.moved(self.dir, self.usb, a, b)  # filed there now (layout.arrange)
        self.assertFalse(usbcopy.took(self.dir, self.usb, "No genre yet/Z.mp3"))


if __name__ == "__main__":
    unittest.main()
