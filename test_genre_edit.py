"""Checks for editing genres on the Library Manager page: rename (and merge), delete, and ticked songs added to or
moved into a genre (genres.py, app.dj_post). Standard library only:

    python3 -m unittest test_genre_edit

Everything happens in a temp folder that stands in for the app's folder. No music file is touched: genres are
only names in genres.json."""
import os, shutil, tempfile, unittest
from unittest import mock

import app, dj, genres, layout, tempo


def fresh(**songs):
    return {"list": ["Dubstep", "Riddim", "Drum & Bass", "Rock"], "songs": dict(songs), "also": {}}


class Rename(unittest.TestCase):
    def test_rename_follows_every_song_and_keeps_the_main_genre_first(self):
        g = fresh(a=["Riddim", "Dubstep"], b=["Dubstep", "Riddim"])
        self.assertIsNone(genres.rename(g, "riddim", "Heavy Riddim"))
        self.assertEqual(g["list"], ["Dubstep", "Heavy Riddim", "Drum & Bass", "Rock"])
        self.assertEqual(g["songs"], {"a": ["Heavy Riddim", "Dubstep"], "b": ["Dubstep", "Heavy Riddim"]})

    def test_a_renamed_genre_still_catches_what_its_old_name_caught(self):
        g = fresh()
        genres.rename(g, "Drum & Bass", "DnB")
        table = genres.table_of(g)
        self.assertEqual(genres.match("jungle", table), "DnB")
        self.assertEqual(genres.match("Drum & Bass", table), "DnB")
        self.assertEqual(genres.decide({"key": "x", "sc_genre": "Drum & Bass"}, g), (["DnB"], "SoundCloud"))

    def test_renaming_into_an_existing_genre_merges_them(self):
        g = fresh(a=["Riddim", "Dubstep"], b=["Riddim"])
        self.assertIsNone(genres.rename(g, "Riddim", "dubstep"))
        self.assertEqual(g["list"], ["Dubstep", "Drum & Bass", "Rock"])
        self.assertEqual(g["songs"], {"a": ["Dubstep"], "b": ["Dubstep"]})
        self.assertEqual(genres.match("riddim", genres.table_of(g)), "Dubstep")

    def test_only_the_capitals_change(self):
        g = fresh(a=["Rock"])
        self.assertIsNone(genres.rename(g, "Rock", "ROCK"))
        self.assertEqual(g["list"][3], "ROCK")
        self.assertEqual(g["songs"]["a"], ["ROCK"])
        self.assertEqual(g["also"], {})
        self.assertEqual(genres.match("indie", genres.table_of(g)), "ROCK")  # Rock's other names still count

    def test_a_renamed_genre_keeps_its_tempo_range(self):
        g = fresh()
        genres.rename(g, "Drum & Bass", "DnB")
        genres.rename(g, "DnB", "Jungle")
        song = {"genres": ["Jungle"], "own_grid": {"bpm": 87.0}}
        self.assertEqual(tempo.octave(song, {}, g["was"]), (2, "genre"))  # 87 counted as 174, as before
        genres.rename(g, "Jungle", "dubstep")  # merged into Dubstep: Dubstep's own (none)
        self.assertEqual(tempo.octave({"genres": ["Dubstep"], "own_grid": {"bpm": 87.0}}, {}, g["was"]), (1, ""))

    def test_bad_names(self):
        g = fresh()
        self.assertTrue(genres.rename(g, "Jazz", "Swing"))
        self.assertTrue(genres.rename(g, "Rock", "  "))
        self.assertTrue(genres.rename(g, "Rock", genres.NONE))


class Remove(unittest.TestCase):
    def test_songs_keep_their_other_genres_and_none_is_left_pinned_empty(self):
        g = fresh(a=["Riddim", "Dubstep"], b=["Riddim"], c=[])
        genres.remove(g, "riddim")
        self.assertNotIn("Riddim", g["list"])
        self.assertEqual(g["songs"], {"a": ["Dubstep"], "c": []})  # b is automatic again; c was your own "none"


class Bulk(unittest.TestCase):
    def test_add_keeps_the_main_genre_and_move_replaces(self):
        g = fresh()
        now = {"a": ["Dubstep"], "b": [], "c": ["Rock", "Dubstep"]}
        genres.bulk(g, now, ["a", "b"], "riddim", "add")
        self.assertEqual(g["songs"], {"a": ["Dubstep", "Riddim"], "b": ["Riddim"]})
        genres.bulk(g, now, ["c"], "Drum & Bass", "move")
        self.assertEqual(g["songs"]["c"], ["Drum & Bass"])

    def test_a_new_name_joins_the_list_and_adding_twice_is_once(self):
        g = fresh()
        genres.bulk(g, {"a": ["Melodic Bass"]}, ["a"], "Melodic Bass", "add")
        self.assertEqual(g["list"][-1], "Melodic Bass")
        self.assertEqual(g["songs"]["a"], ["Melodic Bass"])

    def test_adding_a_genre_a_song_already_has_changes_nothing(self):
        g = fresh()
        genres.bulk(g, {"a": ["Dubstep", "Riddim"]}, ["a"], "dubstep", "add")
        self.assertEqual(g["songs"]["a"], ["Dubstep", "Riddim"])  # Dubstep stays the main genre

    def test_add_never_pushes_out_a_genre(self):
        g, eight = fresh(), [f"G{i}" for i in range(8)]
        self.assertTrue(genres.bulk(g, {"a": eight, "b": []}, ["a", "b"], "Riddim", "add"))
        self.assertEqual(g["songs"], {})  # nothing changed
        self.assertIsNone(genres.bulk(g, {"a": eight}, ["a"], "G3", "add"))


class Page(unittest.TestCase):
    """The page's calls, end to end through app.dj_post, with a stand-in library."""

    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        lib = [{"key": "a", "genres": ["Dubstep"]}, {"key": "b", "genres": []}, {"key": "c", "genres": ["Rock"]}]
        self.patches = [mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "dj_run", lambda wait=0: None),
                        mock.patch.object(dj, "library", lambda d, o: lib)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir)

    def test_ticked_songs_move_into_a_genre(self):
        self.assertIsNone(app.dj_post("/api/dj/genres", {"keys": ["a", "b", "gone"], "move": "Riddim"}))
        self.assertEqual(genres.load(self.dir)["songs"], {"a": ["Riddim"], "b": ["Riddim"]})
        self.assertIsNone(app.dj_post("/api/dj/genres", {"keys": ["c"], "add": "Trap"}))
        self.assertEqual(genres.load(self.dir)["songs"]["c"], ["Rock", "Trap"])
        self.assertTrue(app.dj_post("/api/dj/genres", {"keys": ["gone"], "add": "Trap"}))
        self.assertTrue(app.dj_post("/api/dj/genres", {"keys": ["a"]}))

    def test_one_song_pick_still_works(self):
        self.assertIsNone(app.dj_post("/api/dj/genres", {"key": "a", "genres": ["Trap", "Dubstep"]}))
        self.assertEqual(genres.load(self.dir)["songs"]["a"], ["Trap", "Dubstep"])

    def test_rename_a_not_edm_genre_stays_not_edm(self):
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "Rock", "to": "Indie Rock"}))
        g = genres.load(self.dir)
        self.assertIn("Indie Rock", g["list"])
        self.assertNotIn("Rock", g["list"])
        self.assertIn("Indie Rock", layout.load(self.dir)["other"])
        self.assertFalse(layout.edm(["Indie Rock"], layout.load(self.dir)))

    def test_an_old_name_used_again_starts_as_edm(self):
        app.dj_post("/api/dj/list", {"rename": "Rock", "to": "Guitar"})
        app.dj_post("/api/dj/list", {"rename": "Dubstep", "to": "Rock"})
        cfg = layout.load(self.dir)
        self.assertTrue(layout.edm(["Rock"], cfg))
        self.assertFalse(layout.edm(["Guitar"], cfg))
        app.dj_post("/api/dj/list", {"remove": "Pop"})
        app.dj_post("/api/dj/list", {"add": "Pop"})
        self.assertTrue(layout.edm(["Pop"], layout.load(self.dir)))

    def test_delete_into_another_genre_and_plain_delete(self):
        app.dj_post("/api/dj/genres", {"key": "c", "genres": ["Rock"]})
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "Rock", "to": "Pop"}))  # delete, songs to Pop
        g = genres.load(self.dir)
        self.assertNotIn("Rock", g["list"])
        self.assertEqual(g["songs"]["c"], ["Pop"])
        self.assertIsNone(app.dj_post("/api/dj/list", {"remove": "Pop"}))
        self.assertNotIn("c", genres.load(self.dir)["songs"])

    def test_playlists_follow_a_rename(self):
        app.dj_post("/api/dj/list", {"rename": "Dubstep", "to": "Brostep"})
        g = genres.load(self.dir)
        songs = [{"rel": "a.mp3", "key": "a", "playlist": "", "mtime": 1, "index": 0,
                  "genres": genres.decide({"key": "a", "tag_genre": "dubstep"}, g)[0]}]
        names = [n for n, _ in dj.playlists(songs, g)]
        self.assertIn("Brostep", names)
        self.assertNotIn("Dubstep", names)


if __name__ == "__main__":
    unittest.main()
