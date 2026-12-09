"""Checks for the ⋯ menu's Mark OK, its Undo, and Delete (okmark.py, app.song_do). Standard library only:

    python3 -m unittest test_okmark

Everything happens in a temp folder that stands in for the app's folder, the music folder and your home (so the
Trash is a temp one too). Nothing of yours is touched."""
import json, os, shutil, tempfile, unittest
from unittest import mock

import app, dj, okmark, soulseek


class MarkOK(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.dir, self.music, self.home = (os.path.join(self.tmp, n) for n in ("app", "music", "home"))
        for d in (self.dir, self.music, self.home):
            os.makedirs(d)
        self.song = self.put("Song A.mp3")
        self.env = mock.patch.dict(os.environ, {"HOME": self.home})
        self.env.start()
        self.patches = [mock.patch.object(app, k, v) for k, v in
                        (("DIR", self.dir), ("OUT", self.music), ("SLSK", self.music), ("dj_run", lambda wait=0: None))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        shutil.rmtree(self.tmp)

    def put(self, rel, data=b"ID3" + b"\0" * 2000):
        p = os.path.join(self.music, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def doubt(self, path, why="fake 320: cut off at 16 kHz"):
        with open(os.path.join(self.dir, soulseek.CHECKED), "w") as f:
            json.dump({path: [1, 1, why]}, f)

    def test_mark_hides_the_doubt_and_undo_brings_it_back(self):
        self.doubt(self.song)
        self.assertIn(self.song, soulseek.suspects(self.dir))
        self.assertIsNone(app.song_do({"file": "Song A.mp3", "do": "ok"}))
        self.assertEqual(okmark.rels(self.dir), {"Song A.mp3"})
        self.assertEqual(soulseek.suspects(self.dir), {})  # not shown, and bad(all) / the damaged check skip it
        self.assertIsNone(app.song_do({"file": "Song A.mp3", "do": "unok"}))
        self.assertEqual(okmark.rels(self.dir), set())
        self.assertIn(self.song, soulseek.suspects(self.dir))  # exactly as before

    def test_throw_them_all_back_leaves_a_song_marked_ok(self):
        other = self.put("Song B.mp3")
        soulseek.save_got(self.dir, [["https://soundcloud.com/a/a", "Song A", self.song],
                                     ["https://soundcloud.com/a/b", "Song B", other]])
        with open(os.path.join(self.dir, soulseek.CHECKED), "w") as f:
            json.dump({self.song: [1, 1, "fake 320"], other: [1, 1, "fake 320"]}, f)
        app.song_do({"file": "Song A.mp3", "do": "ok"})
        self.assertEqual(soulseek.bad(self.dir, self.music, "", ""), 1)  # "Throw them all back"
        self.assertTrue(os.path.exists(self.song))  # marked OK: stays
        self.assertFalse(os.path.exists(other))  # not marked: thrown back as before

    def test_only_songs_in_the_music_folder(self):
        outside = os.path.join(self.tmp, "elsewhere.mp3")
        open(outside, "wb").close()
        self.assertTrue(app.song_do({"file": "../elsewhere.mp3", "do": "ok"}))  # an error line
        self.assertTrue(app.song_do({"file": "Nope.mp3", "do": "ok"}))
        self.assertTrue(app.song_do({"file": "Song A.mp3", "do": "what"}))
        self.assertEqual(okmark.rels(self.dir), set())

    def test_the_mark_follows_a_move(self):
        app.song_do({"file": "Song A.mp3", "do": "ok"})
        os.makedirs(os.path.join(self.music, "Liked"))
        new = os.path.join(self.music, "Liked", "Song A.mp3")
        os.rename(self.song, new)
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("Song A.mp3\tLiked/Song A.mp3\n")
        dj.follow(self.dir, self.music)
        self.assertEqual(okmark.rels(self.dir), {"Liked/Song A.mp3"})
        self.assertEqual(okmark.paths(self.dir), {new})

    def test_a_song_thrown_back_loses_its_mark(self):
        app.song_do({"file": "Song A.mp3", "do": "ok"})
        self.assertTrue(soulseek.trash(self.dir, self.song))
        self.put("Song A.mp3")  # a new copy under the same name starts unmarked
        self.assertEqual(okmark.rels(self.dir), set())

    def test_delete_goes_to_the_trash_and_off_the_usb_but_is_not_looked_for(self):
        size = os.path.getsize(self.song)
        with mock.patch.object(app, "search_again") as again:
            self.assertIsNone(app.song_do({"file": "Song A.mp3", "do": "delete"}))
        again.assert_not_called()
        self.assertFalse(os.path.exists(self.song))
        trash = os.listdir(os.path.join(self.home, ".Trash"))
        self.assertEqual(len(trash), 1)
        self.assertTrue(trash[0].startswith("Song A (deleted "))
        with open(os.path.join(self.dir, soulseek.USB_THROWN)) as f:
            self.assertEqual(f.read(), f"{self.song}\t{size}\n")  # its USB copy goes too
        self.assertFalse(os.path.exists(os.path.join(self.dir, soulseek.WRONG)))  # nobody banned, nothing re-looked for

    def test_marks_made_at_once_all_stay(self):
        import threading
        names = [f"Song {i}.mp3" for i in range(12)]
        for n in names:
            self.put(n)
        ts = [threading.Thread(target=okmark.mark, args=(self.dir, self.music, n)) for n in names]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(okmark.rels(self.dir), set(names))

    def test_delete_of_a_missing_file(self):
        self.assertTrue(app.song_do({"file": "Gone.mp3", "do": "delete"}))
        self.assertFalse(os.path.exists(os.path.join(self.dir, soulseek.USB_THROWN)))


if __name__ == "__main__":
    unittest.main()
