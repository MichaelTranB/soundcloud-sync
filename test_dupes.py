"""Duplicates (dupes.py): one list of the same song twice; Merge keeps the better file and moves your cues, grid, tags
and playlists onto it, the other to the Trash; Undo brings it all back.

Every test runs on temp folders with HOME pointed at one, so nothing reaches the real Trash, music folder or decks."""
import json, os, shutil, tempfile, threading, time, unittest, wave
from unittest import mock

import dj, dupes, freedl, gridedit, health, myplaylists, tags, twins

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
        kept = {"hot:A": cue(10000, "Vocal "), "hot:B": cue(40000, "Drop 2 (33.1)")}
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

    def test_a_cue_of_another_name_or_loop_is_kept_beside_one_of_yours(self):
        kept = {"hot:A": cue(10000, "mine"), "hot:B": dict(cue(40000), end=44000)}
        new, n = dupes.layout(kept, {"hot:E": cue(10050), "hot:F": dict(cue(40000), end=42000)}, 0)
        self.assertEqual(n, 2)
        self.assertEqual(sorted((c["ms"], c["name"], c.get("end")) for c in new.values()),
                         [(10000, "mine", None), (10050, "vocal", None), (40000, "vocal", 42000), (40000, "vocal", 44000)])

    def test_a_loop_made_a_memory_cue_keeps_its_end_and_never_takes_another_ones_place(self):
        kept = {f"hot:{c}": cue(1000 * (i + 1), "mine " + c) for i, c in enumerate("ABCDEFGH")}
        kept["mem:60000"] = cue(60000, "my mem")
        new, n = dupes.layout(kept, {"hot:A": dict(cue(60000), end=64000)}, 0)
        self.assertEqual(n, 1)
        self.assertEqual(new["mem:60000"]["name"], "my mem")  # (his, as it was)
        self.assertEqual((new["mem:60001"]["name"], new["mem:60001"]["end"]), ("vocal", 64001))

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
        dupes._heard.clear()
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

    def by_hand(self):
        """The copy that would go got for a SoundCloud repost, not for a Spotify song (one whose clean cut its names
        can't tell: never a safe one)."""
        new = "Downloads/SoDown - Gold.mp3"
        os.makedirs(os.path.join(self.src, "Downloads"))
        os.replace(os.path.join(self.src, self.sp), os.path.join(self.src, new))
        self.sp = self.gone = new
        self.put("safety-ok.tsv", f"{self.sc}\n{new}\n")
        self.put("soulseek.tsv", f"{SC}\tSoDown - Gold\t{os.path.join(self.src, self.sc)}\n"
                                 f"{SC}-repost\tSoDown - Gold\t{os.path.join(self.src, new)}\n")
        self.put("liked.json", json.dumps({"ids": [], "at": 0}))
        self.put(dj.CACHE, json.dumps({r: {"length": 200.0, "title": "Gold", "artist": "SoDown", "bitrate": 320}
                                       for r in (self.sc, new)}))
        self.cues({new: {"hot:A": cue(30000), "hot:C": cue(90000, "break")}})

    def test_a_copy_got_for_a_spotify_song_is_never_a_safe_one(self):
        g, = self.ask()  # (its clean cut and the explicit one have the same names: only Spotify's flag tells them)
        self.assertEqual((g["chip"], g["safe"], g["can"]), ("Your cues move over", False, True))
        n, left = dupes.merge_all(self.d, self.src, self.lib(), [[g["keep"], g["gone"], g["seen"]]], None, QUIET, LINED)
        self.assertEqual(n, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")  # (his click)

    def test_one_row_the_copy_that_stays_first_and_safe(self):
        self.by_hand()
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
        self.by_hand()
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
        self.assertEqual(g["grid"], "moves")
        self.assertFalse(g["safe"])  # (a grid is never one of the safe ones)
        with mock.patch("swap.measure", return_value=0.012):
            self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET), "")
        e = gridedit.load(self.d)[self.keep]
        self.assertEqual((e["bpm"], round(e["ms"], 1)), (128.0, 52.0))  # lined up with the kept copy's sound
        twins.undo(self.d, self.src, self.gone)
        self.assertNotIn(self.keep, {r for r, e in gridedit.load(self.d).items() if isinstance(e, dict) and e.get("bpm")})

    def test_a_grid_on_the_copy_that_stays_is_never_written_over_unasked(self):
        gridedit.put(self.d, self.gone, 128.0, 40.0)
        gridedit.put(self.d, self.keep, 126.0, 10.0)
        g, = self.ask()
        self.assertEqual((g["grid"], g["chip"], g["safe"]), ("two", "Two beat grids", False))
        n, left = dupes.merge_all(self.d, self.src, self.lib(), [[g["keep"], g["gone"], g["seen"]]], None, QUIET, LINED)
        self.assertEqual(n, 0)  # (never in Merge all)
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        e = gridedit.load(self.d)[self.keep]
        self.assertEqual((e["bpm"], e["ms"]), (126.0, 10.0))

    def test_the_other_grid_goes_over_on_his_pick_and_undo_puts_his_back(self):
        gridedit.put(self.d, self.gone, 128.0, 40.0)
        gridedit.put(self.d, self.keep, 126.0, 10.0)
        self.ask()
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED, grid=True), "")
        self.assertEqual(gridedit.load(self.d)[self.keep]["bpm"], 128.0)
        self.assertEqual(twins.undo(self.d, self.src, self.gone), "")
        e = gridedit.load(self.d)[self.keep]
        self.assertEqual((e["bpm"], e["ms"]), (126.0, 10.0))

    def test_undo_gives_the_copy_back_its_own_cues_and_grid_once_rekordbox_let_its_row_go(self):
        self.put(twins.FACTS, json.dumps({"songs": {self.gone: {"grid": [128.0, 40.0]}}}))
        g, = self.ask()
        self.assertEqual(g["grid"], "moves")
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        self.cues({})  # (rekordbox let its row go with the file: no cues read for it)
        self.put(twins.FACTS, json.dumps({"songs": {}}))
        self.assertEqual(twins.undo(self.d, self.src, self.gone), "")
        v = dupes.view_of(self.d, self.gone)
        self.assertEqual(sorted((c["ms"], c["name"]) for c in v.values()), [(30000, "vocal"), (90000, "break")])
        e = gridedit.load(self.d)[self.gone]
        self.assertEqual((e["bpm"], e["ms"]), (128.0, 40.0))
        self.assertEqual(dupes.view_of(self.d, self.keep), {})
        self.assertNotIn(self.keep, gridedit.load(self.d))
        with open(os.path.join(self.d, dj.REVIVE)) as f:  # (its rekordbox row gets back the rest: rekordbox.revived)
            self.assertIn(os.path.abspath(os.path.join(self.src, self.gone)), f.read().splitlines())

    def test_undo_once_the_trash_was_emptied_takes_nothing_off_the_copy_that_stayed(self):
        self.ask()
        keep_key = self.key(self.keep)
        self.put(tags.FILE, json.dumps({"groups": [{"id": "g", "name": "Vibe", "tags": [{"id": "t1", "name": "Dark"}]}],
                                        "songs": {self.key(self.gone): ["t1"]}}))
        self.put(myplaylists.FILE, json.dumps({"lists": [{"id": "p1", "name": "Warm up", "items": [{"rel": self.gone}]}]}))
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        m = twins.load(self.d)["merged"][-1]
        os.replace(m["trash"], os.path.join(self.home, "emptied"))  # (the Trash emptied since)
        app = self.app(set())
        self.assertEqual(app.dj_post("/api/dj/twins", {"undo": self.gone}), twins.EMPTIED)
        self.assertEqual(twins.undo(self.d, self.src, self.gone), twins.EMPTIED)
        for cleared in (False, True):  # (asked, then cleared: neither takes a thing off the copy that stayed)
            self.assertEqual(sorted(c["ms"] for c in dupes.view_of(self.d, self.keep).values()), [30000, 90000])
            self.assertEqual(tags.load(self.d)["songs"].get(keep_key), ["t1"])
            self.assertEqual([[i["rel"] for i in p["items"]] for p in myplaylists.load(self.d)["lists"]], [[self.keep]])
            self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))
            if not cleared:
                self.assertEqual(twins.undoable(self.d), {self.keep: (self.gone, True)})  # (the menu says so)
                self.assertIsNone(app.dj_post("/api/dj/twins", {"undo": self.gone, "clear": True}))
        self.assertEqual(twins.undoable(self.d), {})  # (off the menu)
        self.assertEqual([r["gone"] for r in twins.load(self.d)["merged"]], [self.gone])  # (kept: never fetched again)
        self.assertEqual(twins.undo(self.d, self.src, self.gone), "That copy wasn't merged.")

    def test_the_list_says_which_copy_stays_and_merge_does_just_that(self):
        g, = self.ask()
        self.assertEqual(g["keep"], self.keep)
        with mock.patch.object(health, "plays", lambda d, p: not p.endswith(".wav")):  # (the WAV doesn't play through)
            g2, = dupes.groups(self.d, self.src, self.lib(), wait=True)
            self.assertEqual((g2["keep"], g2["gone"]), (self.gone, self.keep))
            said = dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED)  # (the old way round)
            self.assertEqual(said, dupes.CHANGED)
            said = dupes.merge(self.d, self.src, self.lib(), self.gone, self.keep, QUIET, LINED, seen="not that one")
            self.assertEqual(said, dupes.CHANGED)
            self.assertTrue(all(os.path.isfile(os.path.join(self.src, r)) for r in (self.keep, self.gone)))
        dupes._heard.clear()
        with mock.patch.object(health, "plays", lambda d, p: False):
            g3, = dupes.groups(self.d, self.src, self.lib(), wait=True)
            self.assertEqual((g3["chip"], g3["can"], g3["safe"]), ("Neither plays", False, False))
            self.assertIn("Neither", dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED))
        self.assertEqual(twins.load(self.d)["merged"], [])

    def app(self, open_now):
        import app
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app, "apps_open", side_effect=lambda: set(open_now)),
                  mock.patch.object(app, "dj_run"), mock.patch("swap.measure", LINED)):
            p.start()
            self.addCleanup(p.stop)
        return app

    def test_with_rekordbox_open_a_merge_waits_and_is_done_once_it_closes(self):
        g, = self.ask()
        now = {"rekordbox"}
        app = self.app(now)
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"merge": [g["keep"], g["gone"]], "seen": g["seen"]}))
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))  # (nothing to the Trash...)
        self.assertEqual(dupes.view_of(self.d, self.keep), {})  # (...no cues written)
        g2, = dupes.groups(self.d, self.src, self.lib())
        self.assertEqual((g2["chip"], g2["waits"], g2["safe"]), ("Waits for rekordbox to close", True, False))
        app.dupes_flush()
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))  # (still open)
        now.clear()
        app.dupes_flush()
        self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))
        self.assertEqual(dupes.waiting(self.d), [])
        self.assertEqual(sorted(c["ms"] for c in dupes.view_of(self.d, self.keep).values()), [30000, 90000])

    def test_a_waiting_merge_let_go_does_nothing(self):
        g, = self.ask()
        app = self.app({"Engine DJ"})
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"merge": [g["keep"], g["gone"]], "seen": g["seen"]}))
        self.assertEqual(dupes.groups(self.d, self.src, self.lib())[0]["chip"], "Waits for Engine DJ to close")
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"unwait": [g["keep"], g["gone"]]}))
        self.assertEqual(dupes.waiting(self.d), [])

    def test_with_a_deck_open_undo_waits_and_is_done_once_it_closes(self):
        self.ask()
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        now = {"rekordbox"}
        app = self.app(now)
        self.assertIsNone(app.dj_post("/api/dj/twins", {"undo": self.gone}))
        self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))  # (still in the Trash...)
        self.assertEqual(sorted(c["ms"] for c in dupes.view_of(self.d, self.keep).values()), [30000, 90000])  # (...cues as they were)
        self.assertEqual([(w["gone"], w["undo"], w["for"]) for w in dupes.waiting(self.d)], [(self.gone, True, "rekordbox")])
        self.assertEqual(dupes.groups(self.d, self.src, self.lib()), [])  # (not listed as a merge waiting)
        app.dupes_flush()
        self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))
        now.clear()
        app.dupes_flush()
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))
        self.assertEqual(dupes.view_of(self.d, self.keep), {})
        self.assertEqual(dupes.waiting(self.d), [])

    def test_undo_waits_while_a_run_has_the_libraries(self):
        import decklock
        self.ask()
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        app = self.app(set())
        lock = decklock.acquire(os.path.join(self.d, ".dj.lock"), exclusive=True, wait=0, what="a run")
        try:
            self.assertEqual(app.dj_post("/api/dj/twins", {"undo": self.gone}), app.BUSY)
            self.assertFalse(os.path.exists(os.path.join(self.src, self.gone)))
        finally:
            decklock.release(lock)
        held = []
        undo = twins.undo
        with mock.patch.object(twins, "undo", lambda *a, **k: held.append(dj.busy(self.d)) or undo(*a, **k)):
            self.assertIsNone(app.dj_post("/api/dj/twins", {"undo": self.gone}))
        self.assertEqual(held, [True])  # (done with the libraries held, as a merge)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.gone)))

    def test_a_deck_opening_midway_leaves_the_rest_waiting(self):
        now, done = set(), []
        app = self.app(now)
        dupes.wait(self.d, "a.wav", "a.mp3")
        dupes.wait(self.d, "b.wav", "b.mp3")
        with mock.patch.object(dupes, "merge", lambda d, s, l, k, g, *a, **kw: done.append(g) or now.add("rekordbox") or ""):
            app.dupes_flush()
        self.assertEqual(done, ["a.mp3"])  # (rekordbox opened after the first: the second wasn't touched)
        self.assertEqual([w["gone"] for w in dupes.waiting(self.d)], ["b.mp3"])

    def test_undo_brings_back_a_grid_rekordbox_drew_by_itself_as_its_own_never_as_yours(self):
        self.put(twins.FACTS, json.dumps({"songs": {self.gone: {"grid": [128.0, 40.0]}, self.keep: {"grid": [128.0, 40.0]}}}))
        self.ask()
        self.assertEqual(dupes.merge(self.d, self.src, self.lib(), self.keep, self.gone, QUIET, LINED), "")
        self.assertEqual(twins.undo(self.d, self.src, self.gone), "")
        self.assertNotIn(self.gone, gridedit.load(self.d))  # (rekordbox's, back with its row: never a grid you set)

    def test_merge_all_runs_in_the_background_with_the_libraries_held(self):
        self.by_hand()
        g, = self.ask()
        app, held, merge = self.app(set()), [], dupes.merge
        with mock.patch.object(dupes, "merge", lambda *a, **k: held.append(dj.busy(self.d)) or merge(*a, **k)):
            self.assertIsNone(app.dj_post("/api/dj/dupes", {"all": [[g["keep"], g["gone"], g["seen"]]]}))
            for _ in range(200):
                if not app._dupes_job.get("running"):
                    break
                time.sleep(0.05)
        self.assertEqual(held, [True])
        self.assertEqual({k: app._dupes_job[k] for k in ("done", "of", "n")}, {"done": 1, "of": 1, "n": 1})
        self.assertFalse(dj.busy(self.d))  # (let go after)

    def test_a_merge_the_page_sent_the_other_way_round_does_nothing(self):
        g, = self.ask()
        app = self.app(set())
        self.assertEqual(app.dj_post("/api/dj/dupes", {"merge": [g["gone"], g["keep"]]}), dupes.CHANGED)
        self.assertTrue(all(os.path.isfile(os.path.join(self.src, r)) for r in (self.keep, self.gone)))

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
        self.by_hand()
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

    def test_on_a_tie_the_copy_with_your_cues_stays_and_a_clean_cut_is_another_song(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        songs = [self.song("a.mp3", 200.0, "Song"), dict(self.song("b.mp3", 200.0, "Song"), mtime=5),
                 self.song("c.mp3", 180.0, "Song (Clean)"), self.song("e.mp3", 180.0, "Song (Explicit)")]
        with open(os.path.join(d, "recognised.json"), "w") as f:
            json.dump({r: {"id": "r1" if r < "c" else "r2", "size": 10} for r in ("a.mp3", "b.mp3", "c.mp3", "e.mp3")}, f)
        self.assertEqual(dupes.groups(d, d, songs)[0]["keep"], "a.mp3")  # (the older, all else even)
        gridedit.put(d, "b.mp3", 128.0, 40.0)  # (yours: twins.cued)
        got = dupes.groups(d, d, songs)
        self.assertEqual([(g["keep"], g["gone"]) for g in got], [("b.mp3", "a.mp3")])  # (and no clean/explicit pair)


class Versions(unittest.TestCase):
    """A clean cut and an explicit one are two songs; explicit or Original Mix says nothing on its own."""

    def test_clean_explicit_and_original_mix(self):
        v = freedl.version_of
        self.assertNotEqual(v("Song (Clean)"), v("Song (Explicit)"))
        self.assertEqual(v("Song (Explicit)"), v("Song"))
        self.assertEqual(v("Song [Dirty Version]"), v("Song"))
        self.assertEqual(v("Song (Clean Edit)"), v("Song (Censored)"))
        self.assertEqual(v("Song (Original Mix)"), v("Song"))
        self.assertNotEqual(twins.clean({"rel": "A - Song (Clean).mp3", "title": "Song (Clean)"}),
                            twins.clean({"rel": "A - Song (Explicit).mp3", "title": "Song (Explicit)"}))

    def test_the_grid_question_says_the_copy_that_stays_keeps_its_own(self):
        self.assertNotIn("keeps the other copy's grid", twins.GRID)
        self.assertIn("keeps its own grid", twins.GRID)


if __name__ == "__main__":
    unittest.main()
