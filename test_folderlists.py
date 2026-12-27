"""folderlists.py: a folder of playlists made from a file, made again from another, and taken away."""
import json, os, unittest
from unittest import mock

import folderlists as fl
import myplaylists as mp
import test_handmade as th

SONGS = [f"House/{n}.mp3" for n in "abcdef"]
FILE = {"Openers/Warm": [{"n": 1, "rel": "House/c.mp3"}, {"n": 2, "rel": "House/a.mp3"}], "Hard": ["House/b.mp3"],
        "Rest": ["House/d.mp3", "House/a.mp3"]}


class FolderLists(unittest.TestCase):
    def setUp(self):
        th.Base.setUp(self)
        self.addCleanup(th.Base.tearDown, self)
        import app
        self.app, self.asked = app, []
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "dj_change", lambda *a: None),
                  mock.patch.object(app.dj, "library", lambda d, o: [{"rel": r} for r in SONGS])):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, body=None):  # (as the app answers a press, less the network)
        if body is None:
            return {"lists": self.app.my_lists_view(), "folders": self.app.my_folders_view(), "problem": "", "v": "1"}
        self.asked.append(body["op"])
        got, err = self.app.my_lists_do(body)
        if err:
            raise fl.Stop(err)
        return got

    def file(self, v):
        at = os.path.join(self.dir, "in.json")
        with open(at, "w") as f:
            json.dump(v, f)
        return fl.wanted(at)

    def go(self, v, folder="Show"):
        self.asked.clear()
        return fl.go(folder, self.file(v), set(SONGS), self.dir, self.ask)

    def now(self):
        at = {f["id"]: f["name"] for f in self.app.my_folders_view()}
        return [(at.get(p["folder"], ""), p["name"], fl.songs(p)) for p in self.app.my_lists_view()]

    def test_as_the_file_has_them(self):
        mine = mp.create(self.dir, "Warm up", ["House/f.mp3"])[0]["id"]
        self.go(FILE)
        want = [("Show", "Openers/Warm", ["House/c.mp3", "House/a.mp3"]), ("Show", "Hard", ["House/b.mp3"]),
                ("Show", "Rest", ["House/d.mp3", "House/a.mp3"]), ("", "Warm up", ["House/f.mp3"])]
        self.assertEqual(self.now(), want)
        self.assertEqual(self.go(FILE)["same"], list(FILE))
        self.assertEqual(self.asked, [])  # (a second time: nothing to do)
        self.assertEqual(fl.undo("Show", self.dir, self.ask), (["Openers/Warm", "Hard", "Rest"], []))
        self.assertEqual(self.now(), want[3:])
        self.assertEqual((self.app.my_lists_view()[0]["id"], self.app.my_folders_view()), (mine, []))

    def test_another_file(self):
        self.go(FILE)
        ids = {p["name"]: p["id"] for p in self.app.my_lists_view()}
        self.go({"Late": ["House/e.mp3"], "Rest": ["House/a.mp3", "House/d.mp3"], "Hard": ["House/b.mp3"]})
        self.assertEqual(self.now(), [("Show", "Late", ["House/e.mp3"]),
                                      ("Show", "Rest", ["House/a.mp3", "House/d.mp3"]),
                                      ("Show", "Hard", ["House/b.mp3"])])
        got = {p["name"]: p["id"] for p in self.app.my_lists_view()}
        self.assertEqual((got["Rest"], got["Hard"]), (ids["Rest"], ids["Hard"]))

    def test_a_list_you_changed_is_yours(self):
        self.go(FILE)
        ids = {p["name"]: p["id"] for p in self.app.my_lists_view()}
        mp.add(self.dir, ids["Hard"], ["House/f.mp3"])
        mp.add(self.dir, ids["Rest"], ["House/f.mp3"])
        todo = self.go({"Hard": ["House/c.mp3"], "Openers/Warm": ["House/a.mp3"]})
        self.assertEqual((sorted(todo["yours"]), todo["fill"]), (["Hard", "Rest"], ["Openers/Warm"]))
        got = {n: s for _, n, s in self.now()}
        self.assertEqual((got["Hard"], got["Rest"]), (["House/b.mp3", "House/f.mp3"], ["House/d.mp3", "House/a.mp3",
                                                                                      "House/f.mp3"]))
        self.assertEqual(fl.undo("Show", self.dir, self.ask)[0], ["Openers/Warm"])
        self.assertEqual(sorted(n for _, n, _ in self.now()), ["Hard", "Rest"])

    def test_never_takes_over_yours(self):
        mp.create(self.dir, "heavy", ["House/f.mp3"])
        was = self.now()
        with self.assertRaisesRegex(fl.Stop, "already have a playlist"):
            self.go(FILE)
        self.assertEqual((self.now(), self.asked), (was, []))
        mp.folder_create(self.dir, "Main")
        with self.assertRaisesRegex(fl.Stop, "already have a folder"):
            self.go({"Late": ["House/e.mp3"]}, "Main")
        self.assertEqual((self.now(), self.asked), (was, []))

    def test_a_song_not_there_stops_it_first(self):
        with self.assertRaisesRegex(fl.Stop, "Not in your library: House/zz.mp3"):
            self.go({"Late": ["House/e.mp3", "House/zz.mp3"]})
        self.assertEqual((self.now(), self.asked), ([], []))

    def test_undo_only_what_it_made(self):
        mp.folder_create(self.dir, "Main")
        with self.assertRaises(fl.Stop):
            fl.undo("Main", self.dir, self.ask)
        self.assertEqual(len(self.app.my_folders_view()), 1)


if __name__ == "__main__":
    unittest.main()
