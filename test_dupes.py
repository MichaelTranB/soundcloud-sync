"""Duplicates (dupes.py): one list of the same song twice; Merge keeps the better file and moves your cues, grid, tags
and playlists onto it, the other to the Trash; Undo brings it all back.

Every test runs on temp folders with HOME pointed at one, so nothing reaches the real Trash, music folder or decks."""
import json, os, shutil, tempfile, unittest, wave
from unittest import mock

import dj, dupes, gridedit, health, myplaylists, tags, twins

SC = "https://soundcloud.com/sodown/gold"
SPOT = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
QUIET = lambda m: None
LINED = lambda a, b: 0.0  # (the two copies' sound lines up exactly)


def wav(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(b"\0" * 44100 * 4)


def cue(ms, name="vocal"):
    return {"ms": ms, "name": name}


class Layout(unittest.TestCase):
    """Where your cues from the other copy land on the copy that stays: never lost, never over one of yours."""

    def test_your_pad_keeps_its_letter_or_takes_the_first_free_one(self):
        kept = {"hot:A": cue(1000, "my start"), "hot:B": cue(5000, "Drop 1 (9.1)")}  # A yours, B an auto cue
        new, n = dupes.layout(kept, {"hot:A": cue(20000), "hot:B": cue(30000)}, 0)
        self.assertEqual(n, 2)
        self.assertEqual(new["hot:A"]["ms"], 1000)  # yours on this copy stays as it is
        self.assertEqual(new["hot:C"]["ms"], 20000)  # the other A: the first free pad
        self.assertEqual(new["hot:B"]["ms"], 30000)  # your B takes its letter back from the auto cue
        self.assertEqual(new["hot:D"]["name"], "Drop 1 (9.1)")  # which moves to a free pad

    def test_a_cue_already_there_is_not_added_twice_and_an_auto_one_makes_way(self):
        kept = {"hot:A": cue(10000, "mine"), "hot:B": cue(40000, "Drop 2 (33.1)")}
        new, n = dupes.layout(kept, {"hot:E": cue(10050), "hot:F": cue(40080)}, 0)
        self.assertEqual(n, 1)
        self.assertNotIn("hot:E", new)  # (within 150 ms of one of yours: the same cue)
        self.assertEqual(new["hot:F"]["ms"], 40080)
        self.assertFalse(any(v.get("name") == "Drop 2 (33.1)" for v in new.values()))

    def test_no_free_pad_makes_it_a_memory_cue_and_the_shift_moves_it(self):
        kept = {f"hot:{c}": cue(1000 * (i + 1), "mine " + c) for i, c in enumerate("ABCDEFGH")}
        new, n = dupes.layout(kept, {"hot:A": cue(60000), "mem:70000": cue(70000)}, -250)
        self.assertEqual(n, 2)
        self.assertEqual(new["mem:59750"]["ms"], 59750)
        self.assertEqual(new["mem:69750"]["ms"], 69750)
        self.assertEqual(sum(k.startswith("hot:") for k in new), 8)

    def test_a_cue_only_on_bar_one_counts_as_untouched(self):
        song = {"points": [{"s": 0.5}], "down": 0.5, "bar": 1.875}
        self.assertFalse(dupes.yours({"hot:A": cue(500, "")}, song))
        self.assertTrue(dupes.yours({"hot:A": cue(500, ""), "hot:B": cue(60000)}, song))
        self.assertTrue(dupes.yours({"hot:A": cue(60000)}, song))
        self.assertFalse(dupes.yours({"hot:A": cue(500, "1.1Bars"), "hot:B": cue(9000, "Drop 1 (9.1)")}, song))


class Lists(unittest.TestCase):
    """A SoundCloud song and a Spotify Liked Song that are the same, the copy that would go holding his things."""

    def setUp(self):
        self.home, self.d, self.src = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
        for p in (self.home, self.d, self.src):
            self.addCleanup(shutil.rmtree, p, True)
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        plays = mock.patch.object(health, "plays", lambda d, p: True)
        plays.start()
        self.addCleanup(plays.stop)
        # (the WAV stays: it is lossless; his cues are on the MP3, which would go)
        self.sc, self.sp = "SoDown - Gold.wav", "Spotify Liked Songs/SoDown - Gold.mp3"
        for rel in (self.sc, self.sp):
            wav(os.path.join(self.src, rel))
        os.utime(os.path.join(self.src, self.sc), (1, 1))
        self.put("safety-ok.tsv", f"{self.sc}\n{self.sp}\n")
        self.put("soulseek.tsv", f"{SC}\tSoDown - Gold\t{os.path.join(self.src, self.sc)}\n"
                                 f"{SPOT}\tSoDown - Gold\t{os.path.join(self.src, self.sp)}\n")
        self.put("liked.json", json.dumps({"ids": [SPOT.rsplit("/", 1)[1]], "at": 0}))
        self.put(".listing", json.dumps({"webpage_url": SC, "uploader": "SoDown", "title": "Gold"}) + "\n")
        self.put(dj.CACHE, json.dumps({r: {"length": 200.0, "title": "Gold", "artist": "SoDown", "bitrate": 320}
                                       for r in (self.sc, self.sp)}))
        self.keep, self.gone = self.sc, self.sp
        self.cues({self.gone: {"hot:A": cue(30000), "hot:C": cue(90000, "break")}})

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def lib(self):
        return dj.library(self.d, self.src)

    def cues(self, by):
        self.put("cues-state.json", json.dumps({"tracks": {r: {"truth": v} for r, v in by.items()}}))

    def ask(self):
        self.assertEqual(twins.run(self.d, self.src, self.lib(), say=QUIET), 0)  # (his cues on it: asked, not merged)
        return dupes.groups(self.d, self.src, self.lib())

    def key(self, rel):
        return next(s["key"] for s in self.lib() if s["rel"] == rel)

    def test_one_row_the_copy_that_stays_first_and_safe(self):
        g, = self.ask()
        self.assertEqual((g["where"], g["keep"], g["gone"]), ("mac", self.keep, self.gone))
        self.assertEqual(g["chip"], "Your cues move over")
        self.assertTrue(g["safe"] and g["can"])
        self.assertEqual([c["cues"] for c in g["copies"]], [0, 2])

    def test_cues_of_yours_on_the_copy_that_stays_make_it_not_safe(self):
        self.cues({self.gone: {"hot:A": cue(30000)}, self.keep: {"hot:B": cue(64000, "mine")}})
        g, = self.ask()
        self.assertFalse(g["safe"])
        self.assertTrue(g["can"])  # (Merge one by one still works: nothing of yours is lost)

    def test_a_cue_on_bar_one_alone_still_counts_as_untouched(self):
        self.cues({self.gone: {"hot:A": cue(30000)}, self.keep: {"hot:A": cue(500, "")}})
        self.ask()
        sm = {"songs": {self.keep: {"points": [{"s": 0.5}], "down": 0.5, "bar": 1.875}}}
        g, = dupes.groups(self.d, self.src, self.lib(), sm)
        self.assertTrue(g["safe"])

    def test_merge_moves_cues_tags_and_playlists_and_trashes_the_other(self):
        self.ask()
        self.put(tags.FILE, json.dumps({"groups": [{"id": "g", "name": "Vibe", "tags": [{"id": "t1", "name": "Dark"}]}],
                                        "songs": {self.key(self.gone): ["t1"]}}))
        self.put(myplaylists.FILE, json.dumps({"lists": [{"id": "p1", "name": "Warm up", "items": [{"rel": "x.mp3"}, {"rel": self.gone}]},
                                                         {"id": "p2", "name": "Peak", "items": [{"rel": self.keep}, {"rel": self.gone}]}]}))
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))
        m = twins.load(self.d)["merged"][-1]
        self.assertTrue(m["trash"].startswith(os.path.join(self.home, ".Trash")))  # the Trash, never deleted
        v = dupes.view_of(self.d, self.keep)
        self.assertEqual(sorted(c["ms"] for c in v.values()), [30000, 90000])  # his cues, on the kept copy
        self.assertEqual(v["hot:A"]["name"], "vocal")
        self.assertEqual(tags.load(self.d)["songs"].get(self.key(self.keep)), ["t1"])
        lists = {p["id"]: [i["rel"] for i in p["items"]] for p in myplaylists.load(self.d)["lists"]}
        self.assertEqual(lists, {"p1": ["x.mp3", self.keep], "p2": [self.keep]})  # (in its place; never twice)
        self.assertEqual(dupes.groups(self.d, self.src, self.lib()), [])

    def test_undo_brings_the_copy_back_with_all_of_it(self):
        self.ask()
        self.put(tags.FILE, json.dumps({"groups": [{"id": "g", "name": "Vibe", "tags": [{"id": "t1", "name": "Dark"}]}],
                                        "songs": {self.key(self.gone): ["t1"]}}))
        self.put(myplaylists.FILE, json.dumps({"lists": [{"id": "p1", "name": "Warm up", "items": [{"rel": "x.mp3"}, {"rel": self.gone}]},
                                                         {"id": "p2", "name": "Peak", "items": [{"rel": self.keep}, {"rel": self.gone}]}]}))
        gone_key = self.key(self.gone)
        dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED)
        self.assertEqual(twins.undo(self.d, self.src, self.gone), "")
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))
        self.assertEqual(dupes.view_of(self.d, self.keep), {})  # the cues Merge put there go back off
        self.assertEqual(tags.load(self.d)["songs"], {gone_key: ["t1"]})
        lists = {p["id"]: [i["rel"] for i in p["items"]] for p in myplaylists.load(self.d)["lists"]}
        self.assertEqual(lists, {"p1": ["x.mp3", self.gone], "p2": [self.keep, self.gone]})
        self.assertIn(twins.pair_of(self.keep, self.gone), [twins.pair_of(*p) for p in twins.load(self.d)["no"]])

    def test_your_grid_moves_over_and_undo_takes_it_back(self):
        gridedit.put(self.d, self.gone, 128.0, 40.0)
        self.cues({})
        g, = self.ask()
        self.assertEqual(g["chip"], "Your cues move over")  # (a grid you set counts as yours: twins.cued)
        with mock.patch("swap.measure", return_value=0.012):
            self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET), "")
        e = gridedit.load(self.d)[self.keep]
        self.assertEqual((e["bpm"], round(e["ms"], 1)), (128.0, 52.0))  # lined up with the kept copy's sound
        twins.undo(self.d, self.src, self.gone)
        self.assertNotIn(self.keep, {r for r, e in gridedit.load(self.d).items() if isinstance(e, dict) and e.get("bpm")})

    def test_sound_that_cant_be_lined_up_leaves_both(self):
        self.ask()
        said = dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, lambda a, b: None)
        self.assertIn("couldn't be lined up", said)
        self.assertTrue(all(os.path.isfile(os.path.join(self.src, r)) for r in (self.keep, self.gone)))
        self.assertEqual(twins.load(self.d)["merged"], [])

    def test_two_songs_not_listed_are_never_merged(self):
        wav(os.path.join(self.src, "Other - Song.wav"))
        self.put("safety-ok.tsv", f"{self.sc}\n{self.sp}\nOther - Song.wav\n")
        said = dupes.merge(self.d, self.src, self.lib(), self.keep, "Other - Song.wav", QUIET, LINED)
        self.assertIn("aren't listed", said)
        self.assertTrue(os.path.isfile(os.path.join(self.src, "Other - Song.wav")))

    def test_merge_all_does_only_the_safe_ones(self):
        g, = self.ask()
        self.cues({self.gone: {"hot:A": cue(30000)}, self.keep: {"hot:B": cue(64000, "mine")}})  # (since the list was drawn)
        n, left = dupes.merge_all(self.d, self.src, self.lib(), [[g["keep"], g["gone"]]], None, QUIET, LINED)
        self.assertEqual((n, len(left)), (0, 1))
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))
        self.cues({self.gone: {"hot:A": cue(30000)}})
        n, left = dupes.merge_all(self.d, self.src, self.lib(), [[g["keep"], g["gone"]]], None, QUIET, LINED)
        self.assertEqual((n, left), (1, []))
        self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))

    def test_keep_both_and_its_undo(self):
        g, = self.ask()
        dupes.apart(self.d, self.keep, self.gone)
        self.assertEqual(dupes.groups(self.d, self.src, self.lib()), [])
        twins.run(self.d, self.src, self.lib(), say=QUIET)
        self.assertEqual(dupes.groups(self.d, self.src, self.lib()), [])  # never listed again
        self.assertEqual(dupes.unapart(self.d, self.keep, self.gone, g["asked"]), "")
        g2, = dupes.groups(self.d, self.src, self.lib())
        self.assertEqual((g2["keep"], g2["gone"], g2["why"]), (g["keep"], g["gone"], g["why"]))

    def test_a_merge_made_by_itself_carries_your_tags_and_playlists_too(self):
        self.cues({})
        self.put(tags.FILE, json.dumps({"groups": [{"id": "g", "name": "Vibe", "tags": [{"id": "t1", "name": "Dark"}]}],
                                        "songs": {self.key(self.gone): ["t1"]}}))
        self.put(myplaylists.FILE, json.dumps({"lists": [{"id": "p1", "name": "Warm up", "items": [{"rel": self.gone}]}]}))
        keep_key = self.key(self.keep)
        self.assertEqual(twins.run(self.d, self.src, self.lib(), say=QUIET), 1)  # sure: made one by itself
        self.assertEqual(tags.load(self.d)["songs"].get(keep_key), ["t1"])
        self.assertEqual([i["rel"] for i in myplaylists.load(self.d)["lists"][0]["items"]], [self.keep])
        twins.undo(self.d, self.src, self.gone)
        self.assertEqual([i["rel"] for i in myplaylists.load(self.d)["lists"][0]["items"]], [self.gone])

    def test_the_usbs_own_are_listed_until_fixed(self):
        items = [{"part": "Songs twice on the USB", "where": "EDM/A - Song (1).mp3", "what": "the same file twice",
                  "fix": "fixable", "do": ""},
                 {"part": "Songs twice on the USB", "where": "EDM/B.mp3", "what": "x", "fix": "fixed"},
                 {"part": "Covers", "where": "c.mp3", "what": "no cover", "fix": "fixable"}]
        self.cues({})
        twins.run(self.d, self.src, self.lib(), say=QUIET)
        got = dupes.groups(self.d, self.src, self.lib(), None, items)
        self.assertEqual([(g["where"], g["id"], g["chip"]) for g in got], [("usb", "EDM/A - Song (1).mp3", "Made one next run")])


class Fingerprint(unittest.TestCase):
    """Two files one recording by their sound: listed at the same length only (a radio edit is another song)."""

    def song(self, rel, length, title):
        return {"rel": rel, "artist": "X", "title": title, "length": length, "size": 10, "bitrate": 320, "mtime": 0,
                "friend": "", "key": "file:" + rel}

    def test_same_sound_same_length_is_listed_other_lengths_never(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        songs = [self.song("a.mp3", 200.0, "Song"), self.song("b.mp3", 200.5, "Track 01"),
                 self.song("c.mp3", 320.0, "Song (Extended Mix)"), self.song("e.mp3", 200.0, "Other")]
        with open(os.path.join(d, "recognised.json"), "w") as f:
            json.dump({"a.mp3": {"id": "r1", "size": 10}, "b.mp3": {"id": "r1", "size": 10},
                       "c.mp3": {"id": "r1", "size": 10}, "e.mp3": {"id": "r2", "size": 10}}, f)
        got = dupes.groups(d, d, songs)
        self.assertEqual([(set(g["id"]), g["chip"], g["safe"]) for g in got], [({"a.mp3", "b.mp3"}, "Same sound", False)])


if __name__ == "__main__":
    unittest.main()
