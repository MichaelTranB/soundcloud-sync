"""Redo auto cues (app.py redo_count / redo_do / redo_undo, smartedit "redo" / redo_pick, smartcues.find, cues.undo
only=): the smart cues of all songs, the selected ones or a playlist's are worked out again with today's rules, but
never on a song with any cue of yours, and Undo puts back the ones they had on those songs alone. Run with the private
Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_redo_auto

Libraries are in memory (test_smartcues.Fake) and the data folder is a temp folder: nothing of yours is read or
written."""
import json, os, shutil, subprocess, sys, unittest
from unittest import mock

import app, cueedit, cuelearn, cues, smartcues, smartedit
import test_cue_redo
from test_cue_redo import at


HERE = os.path.dirname(os.path.abspath(__file__))
HIS_PAD = {"ms": int(at(33) * 1000), "name": "vocal", "color": "#ffffff"}


def song(rel):
    """A library row as the page's state reads it (dj.library)."""
    return {"rel": rel, "key": rel, "title": rel, "artist": "", "bpm": 0, "musical_key": "", "bpm_from": "",
            "genres": [], "from": "", "heard": "", "playlist": False, "sounds_like": [], "lists": [], "friend": "",
            "bitrate": 320}


class Songs(unittest.TestCase):
    """mix.mp3 and pure.mp3: The Crate's cues alone. his.mp3: one of them renamed by you on the page. pad.mp3: a pad of yours
    beside The Crate's. off.mp3: smart cues taken off. (test_cue_redo.Redo's setting up, not its tests.)"""
    tearDown, sync, placed, by_name = (test_cue_redo.Redo.tearDown, test_cue_redo.Redo.sync,
                                       test_cue_redo.Redo.placed, test_cue_redo.Redo.by_name)

    def setUp(self):
        test_cue_redo.Redo.setUp(self)
        self.rels = self.rels + ["pad.mp3", "off.mp3"]
        for n in ("pad.mp3", "off.mp3"):
            open(os.path.join(self.src, n), "wb").close()

    def mixed(self):
        mac, usb = self.placed()
        drop = next(p["id"] for p in smartcues.load(self.dir)["songs"]["his.mp3"]["points"] if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "his.mp3", "id": drop, "name": "my drop"})  # (his() now)
        mac.have["pad.mp3"]["cues"]["hot:E"] = dict(HIS_PAD)
        smartedit.queue(self.dir, {"op": "remove", "files": ["off.mp3"]})
        self.sync([mac, usb])  # (your edits come in, the off song's cues go)
        return mac, usb

    def decks(self, places, rels=None):
        return {p.name: {r: {k: dict(v) for k, v in p.cues(r).items() if v} for r in rels or self.rels}
                for p in places}

    def seen(self):
        try:
            with open(os.path.join(self.dir, "cues-seen.json")) as f:
                return json.load(f)
        except OSError:
            return {}

    def pick(self, rels=None):
        return smartedit.redo_pick(smartedit.view(self.dir), rels or self.rels, self.seen())


class RedoAuto(Songs):
    def test_a_song_with_any_cue_of_his_is_skipped_and_never_changed(self):
        mac, usb = self.mixed()
        todo, mine = self.pick()
        self.assertEqual(todo, ["mix.mp3", "pure.mp3"])
        self.assertEqual(mine, ["his.mp3", "pad.mp3"])  # (off.mp3: in neither)
        before = self.decks([mac, usb])
        data = smartcues.load(self.dir)["songs"]
        his_song = json.dumps(data["his.mp3"], sort_keys=True)
        # every song asked for, as a selection might: the ones with his cues are left even so
        smartedit.queue(self.dir, {"op": "redo", "files": list(self.rels)})
        marked = smartedit.view(self.dir)["songs"]
        self.assertNotIn("again", marked["his.mp3"])  # (a cue of his on the page: never marked)
        self.assertNotIn("again", marked["off.mp3"])
        self.sync([mac, usb])
        after = self.decks([mac, usb])
        for p in (mac, usb):
            for r in ("his.mp3", "pad.mp3", "off.mp3"):
                self.assertEqual(after[p.name][r], before[p.name][r], (p.name, r))
            for r in todo:
                self.assertIn("Build-up (9.1)", self.by_name(p, r))
                self.assertNotIn("Build-up (13.1)", self.by_name(p, r))
        data = smartcues.load(self.dir)["songs"]
        self.assertEqual(json.dumps(data["his.mp3"], sort_keys=True), his_song)
        self.assertEqual(data["pad.mp3"].get("again"), "mine")  # (his pad, seen on the deck as it ran)
        self.assertNotIn("again", data["mix.mp3"])
        self.assertNotIn("again", data["pure.mp3"])
        for _ in range(2):  # the next runs leave every song as it is now
            self.sync([mac, usb])
            self.assertEqual(self.decks([mac, usb]), after)

    def test_a_cue_set_in_any_app_after_the_press_keeps_the_song_and_reaches_every_place(self):
        """Yours ticked and the redo waiting for the USB (Michael, Dec 25: he goes back and forth between Engine DJ and
        rekordbox and is never asked what he changed): a cue he then adds, moves, renames or colours in rekordbox, on
        the USB or in Engine DJ is seen as the redo runs. The song stays as he left it, the same everywhere, while
        one he didn't touch is redone."""
        rel, bar = "pure.mp3", int(test_cue_redo.BAR * 1000)
        ways = {"added": lambda h: h.update({"hot:G": {**HIS_PAD, "color": "#50b4ff"}}),
                "added with no name": lambda h: h.update({"hot:G": {"ms": int(at(9) * 1000) + 300, "name": None,
                                                                    "color": None}}),
                "moved": lambda h: h["hot:B"].update(ms=h["hot:B"]["ms"] + 2 * bar),
                "renamed": lambda h: h["hot:B"].update(name="my part"),
                "coloured": lambda h: h["hot:B"].update(color="#50b4ff"),
                "all moved": lambda h: [v.update(ms=v["ms"] + bar) for v in h.values()]}
        for where in range(3):
            for how, change in ways.items():
                with self.subTest(where=("rekordbox", "USB", "Engine DJ")[where], how=how), \
                        mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):  # (each MP3's start measured)
                    self.tearDown(), self.setUp()
                    places = list(self.placed())
                    places.append(test_cue_redo.Fake("engine@X", "engine", {
                        r: {k: dict(v) for k, v in places[0].cues(r).items() if v} for r in self.rels}))
                    self.sync(places), self.sync(places)
                    smartedit.queue(self.dir, {"op": "redo", "files": ["mix.mp3", rel], "yours": ["mix.mp3", rel]})
                    self.assertIs(smartedit.view(self.dir)["songs"][rel].get("again"), True)  # (waiting)
                    had = {k: dict(v) for k, v in places[where].cues(rel).items() if v}
                    places[where].have[rel]["cues"] = had
                    change(had)
                    seen = lambda p: {k: (v["ms"], v.get("name") or None, v.get("color"))
                                      for k, v in p.cues(rel).items() if v}
                    left = seen(places[where])
                    for _ in range(2):  # (and the next run leaves it so)
                        self.sync(places)
                        for p in places:
                            self.assertEqual(seen(p), left, p.name)
                    self.assertEqual(smartcues.load(self.dir)["songs"][rel].get("again"), "mine")
                    self.assertIn("Build-up (9.1)", self.by_name(places[0], "mix.mp3"))

    def crate_with_engine(self):
        """rekordbox, the USB and Engine DJ holding the same cues, two runs in."""
        self.tearDown(), self.setUp()
        places = list(self.placed())
        places.append(test_cue_redo.Fake("engine@X", "engine", {
            r: {k: dict(v) for k, v in places[0].cues(r).items() if v} for r in self.rels}))
        self.sync(places), self.sync(places)
        return places

    def change(self, place, rel, how):
        had = {k: dict(v) for k, v in place.cues(rel).items() if v}
        place.have[rel]["cues"] = had
        how(had)

    @staticmethod
    def held(p, rel):
        return {k: (v["ms"], v.get("name") or None, v.get("color")) for k, v in p.cues(rel).items() if v}

    # One of The Crate's own cues changed so that it still looks like The Crate's (these were missed, Dec 25)
    STILL_LOOKS_ITS_OWN = {
        "colour off": lambda h: h["hot:B"].update(color=None),
        "name cut to the part": lambda h: h["hot:B"].update(name="Build-up"),
        "moved by the MP3's start": lambda h: h["hot:B"].update(ms=h["hot:B"]["ms"] + 50),
        "two pads swapped": lambda h: h.update({"hot:B": h["hot:C"], "hot:C": h["hot:B"]}),
        "on another pad": lambda h: h.update({"hot:H": h.pop("hot:C")}),
        "one taken off": lambda h: h.pop("hot:B"),
        "all taken off": lambda h: h.clear()}

    def test_a_cue_of_the_crate_changed_in_any_way_makes_the_song_yours(self):
        """Changed while a redo waits, or changed and shared long before the redo is asked: the song is never redone."""
        rel = "pure.mp3"
        for late in (False, True):
            for where in range(3):
                for how, change in self.STILL_LOOKS_ITS_OWN.items():
                    with self.subTest(late=late, where=("rekordbox", "USB", "Engine DJ")[where], how=how), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places = self.crate_with_engine()
                        redo = {"op": "redo", "files": ["mix.mp3", rel], "yours": ["mix.mp3", rel]}
                        late or smartedit.queue(self.dir, redo)
                        self.change(places[where], rel, change)
                        left = self.held(places[where], rel)
                        self.sync(places), self.sync(places)
                        if late:
                            self.assertFalse(smartedit.redo_ok(smartcues.load(self.dir)["songs"][rel], True))
                            smartedit.queue(self.dir, redo)
                            self.sync(places), self.sync(places)
                        self.assertTrue(smartcues.load(self.dir)["songs"][rel].get("touched"))
                        self.assertFalse(smartcues.load(self.dir)["songs"]["mix.mp3"].get("touched"))
                        for p in places:
                            self.assertNotIn(int(at(41) * 1000), [v[0] for v in self.held(p, rel).values()], p.name)
                            if how in ("colour off", "two pads swapped"):  # (and it is the same everywhere)
                                self.assertEqual(self.held(p, rel), left, p.name)
                        self.assertIn("Build-up (9.1)", self.by_name(places[0], "mix.mp3"))

    def test_a_wiped_stick_and_an_untouched_song_are_no_change_of_yours(self):
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            for _ in range(2):
                self.sync(places)
            songs = smartcues.load(self.dir)["songs"]
            self.assertFalse([r for r in songs if songs[r].get("touched")])
        state = {"tracks": {f"{i}.mp3": {"usbdb@X": {"hot:A": {"ms": 5}}} for i in range(9)}}
        rels = list(state["tracks"])
        usb = test_cue_redo.Fake("usbdb@X", "usbdb", {r: {} for r in rels})
        self.assertEqual(cues.smart_wiped(rels, [usb], state), {"usbdb@X"})
        some = test_cue_redo.Fake("usbdb@X", "usbdb", {r: {} if i < 4 else {"hot:A": {"ms": 5}}
                                                       for i, r in enumerate(rels)})
        self.assertEqual(cues.smart_wiped(rels, [some], state), set())  # (you took them off four songs)

    def test_asked_for_auto_cues_again_the_song_is_the_crates_again(self):
        smartcues.save(self.dir, {**smartcues.load(self.dir), "songs": {"a.mp3": {"touched": 1, "points": []}}})
        smartedit.queue(self.dir, {"op": "add", "files": ["a.mp3"]})
        self.assertNotIn("touched", smartedit.view(self.dir)["songs"]["a.mp3"])

    def test_his_own_cue_seen_on_a_deck_counts_it_skipped(self):
        mac, usb = self.mixed()
        self.assertIn("pad.mp3", self.seen())  # (his pad, as the page knows it)
        self.assertEqual(self.pick(["pad.mp3"]), ([], ["pad.mp3"]))
        # and a lone start cue of his is no cue of his (none_own)
        start = smartedit.redo_pick(smartedit.view(self.dir), ["pure.mp3"], {"pure.mp3": [[at(1), "1.1 Bars", ""]]})
        self.assertEqual(start, (["pure.mp3"], []))

    def test_the_count_matches_what_the_redo_does(self):
        mac, usb = self.mixed()
        todo, mine = self.pick()
        before = self.decks([mac, usb])
        smartedit.queue(self.dir, {"op": "redo", "files": todo})
        self.sync([mac, usb])
        after = self.decks([mac, usb])
        changed = [r for r in self.rels if any(after[n][r] != before[n][r] for n in after)]
        self.assertEqual(changed, todo)
        songs = smartcues.load(self.dir)["songs"]
        self.assertEqual([r for r in todo if songs[r].get("again")], [])  # (every one done, none left over)
        self.assertEqual(len(self.rels) - len(todo) - len(mine), 1)  # (off.mp3)

    def test_undo_puts_back_the_old_auto_cues_on_those_songs_alone(self):
        mac, usb = self.mixed()
        todo, _ = self.pick()
        before = self.decks([mac, usb])
        old_points = {r: smartcues.load(self.dir)["songs"][r]["points"] for r in todo}
        smartedit.queue(self.dir, {"op": "redo", "files": todo})
        self.sync([mac, usb])
        redone = self.decks([mac, usb])
        # he adds a pad of his to a song after the redo, then presses Undo on pure.mp3 alone
        mac.have["his.mp3"]["cues"]["hot:F"] = dict(HIS_PAD)
        self.sync([mac, usb])
        his_now = self.decks([mac, usb], ["his.mp3", "pad.mp3"])
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["pure.mp3"])
        back = self.decks([mac, usb])
        for n in back:
            self.assertEqual(back[n]["pure.mp3"], before[n]["pure.mp3"])
            self.assertEqual(back[n]["mix.mp3"], redone[n]["mix.mp3"])  # (not asked: stays redone)
        self.assertEqual(self.decks([mac, usb], ["his.mp3", "pad.mp3"]), his_now)
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["mix.mp3"])
        back = self.decks([mac, usb])
        for n in back:
            self.assertEqual(back[n]["mix.mp3"], before[n]["mix.mp3"])
        songs = smartcues.load(self.dir)["songs"]
        for r in todo:
            self.assertEqual([(p["s"], p["label"]) for p in songs[r]["points"]],
                             [(p["s"], p["label"]) for p in old_points[r]])
            self.assertFalse(smartedit.due(songs[r]))
        self.assertEqual(self.decks([mac, usb], ["his.mp3", "pad.mp3"]), his_now)
        for _ in range(2):  # undone sticks: not redone again
            self.sync([mac, usb])
            self.assertEqual(self.decks([mac, usb]), back)
        self.assertEqual(cues.undo(self.dir, self.src, "", is_open=lambda: False, only=["mix.mp3"]),
                         "nothing to undo")


class Gone(Songs):
    """A marked song whose file or deck copy is gone is dropped from the redo, counted as skipped, so it finishes."""
    def test_a_song_gone_is_skipped_and_the_redo_finishes(self):
        mac, usb = self.mixed()
        smartedit.queue(self.dir, {"op": "redo", "files": ["pure.mp3", "mix.mp3"]})
        os.remove(os.path.join(self.src, "pure.mp3"))  # (its file gone from the Mac)
        for p in (mac, usb):  # (and mix.mp3 off every deck, nothing of it kept in step)
            p.have.pop("mix.mp3")
        path = os.path.join(self.dir, "cues-state.json")
        with open(path) as f:
            state = json.load(f)
        state["tracks"].pop("mix.mp3", None)
        with open(path, "w") as f:
            json.dump(state, f)
        self.sync([mac, usb])
        songs = smartcues.load(self.dir)["songs"]
        self.assertEqual((songs["pure.mp3"].get("again"), songs["mix.mp3"].get("again")), ("gone", "gone"))
        self.assertFalse(smartedit.due(songs["pure.mp3"]) or smartedit.due(songs["mix.mp3"]))
        with open(os.path.join(self.dir, "lib", "pure.mp3"), "wb"):  # (back again: a later Redo takes it)
            pass
        smartedit.queue(self.dir, {"op": "redo", "files": ["pure.mp3"]})
        self.assertIs(smartedit.view(self.dir)["songs"]["pure.mp3"].get("again"), True)


class Scopes(Songs):
    """app.py: the three scopes, the count the confirm shows, the redo's record, and Undo before it has run."""
    def setUp(self):
        super().setUp()
        lib = [{"rel": r} for r in self.rels]
        lists = [{"name": "All songs", "files": list(self.rels)},
                 {"name": "Dubstep", "files": ["pure.mp3", "his.mp3", "off.mp3", "pure.mp3", "gone.mp3"]}]
        self.patches = [mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.dj, "library", return_value=lib),
                        mock.patch.object(app, "deck_lists", return_value=lists),
                        mock.patch.object(app, "dj_run"), mock.patch.object(app.autodecks, "mark")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        Songs.tearDown(self)

    def undo(self):
        """app.redo_undo with its dj.py --cues-back-only run in this process (cues.undo, as cues_back passes it)."""
        def run(cmd, input=None, **k):
            job = json.loads(input)
            self.ran.append(job)
            cues.undo(self.dir, self.src, "", is_open=lambda: False, only=job["files"], since=job["since"])
            return mock.Mock(stderr="", returncode=0)
        self.ran = []
        with mock.patch.object(app.subprocess, "run", side_effect=run):
            return app.redo_undo()

    def count(self, body):
        got = app.redo_count(body)
        return got and (got["files"], got["n"], got["skipped"])

    def test_each_scope_picks_exactly_its_songs(self):
        self.mixed()
        self.assertEqual(self.count({"scope": "all"}), (["mix.mp3", "pure.mp3"], 2, 2))
        self.assertEqual(self.count({"scope": "files", "files": ["pure.mp3", "off.mp3", "his.mp3", "pure.mp3",
                                                                 "nope.mp3", 7]}), (["pure.mp3"], 1, 1))
        self.assertEqual(self.count({"scope": "files", "files": ["mix.mp3", "pad.mp3"]}), (["mix.mp3"], 1, 1))
        self.assertEqual(self.count({"scope": "list", "list": "Dubstep"}), (["pure.mp3"], 1, 1))
        self.assertEqual(self.count({"scope": "list", "list": "All songs"}), self.count({"scope": "all"}))
        self.assertIsNone(self.count({"scope": "list", "list": "No such list"}))
        self.assertIsNone(self.count({"scope": "files"}))
        self.assertIsNone(self.count({}))

    def rules(self, n):
        """The Crate's rules raised by n, for the rest of the test (every module reads VERSION where it is)."""
        for m in (smartedit, smartcues):
            p = mock.patch.object(m, "VERSION", smartedit.VERSION + n if m is smartedit else smartcues.VERSION + n)
            p.start()
            self.addCleanup(p.stop)

    def learn(self, full):
        """A style learnt from your songs, for every song (smart-learn.json, as cuelearn.learn writes it)."""
        cuelearn.save(self.dir, {"step": {"full": full}})

    def older(self):
        got = app.redo_count({"scope": "older"})
        n = app.redo_older(smartedit.view(self.dir), set(self.rels), app.redo_key())
        self.assertEqual(n, got["n"] + got["yours"])  # (the button's number is the confirm's)
        return sorted(got["files"] + got["yours_files"])

    def test_untouched_songs_with_older_cues_are_offered_and_only_they_are_redone(self):
        """Michael, Dec 25: "every time we learn ... we just redo on songs that need ... songs that I haven't touched"."""
        mac, usb = self.mixed()
        self.assertEqual(self.older(), [])  # (nothing learnt since: no button)
        smartedit.REDO_ON_DECK = False  # (as in the app: raised rules alone never redo a song on a deck)
        self.rules(1)
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])  # (never his.mp3, pad.mp3 or off.mp3)
        for _ in range(2):  # (a run moves "v" on, the cues as they were: still offered)
            self.sync([mac, usb])
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])
        before = self.decks([mac, usb])
        self.new[3] = {"s": at(49), "label": "Breakdown"}  # (the new rules put it elsewhere)
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.sync([mac, usb])
        after = self.decks([mac, usb])
        for n in after:
            self.assertEqual([r for r in self.rels if after[n][r] != before[n][r]], ["mix.mp3", "pure.mp3"])
        self.assertEqual(self.older(), [])  # (done: the button goes)
        self.assertEqual(app.redo_do({"scope": "older", "unused": True, "yours": True}), "No songs with auto cues there.")
        self.assertIsNone(self.undo())
        self.assertEqual(self.decks([mac, usb]), before)

    def test_a_song_a_deck_saved_in_its_own_shades_is_offered_and_redone(self):
        """A deck that saves a song again gives The Crate's cues its own nearest colours (cues.DECK): nobody's pick, so
        the button's number holds (an Outro's purple, the one shade with a rekordbox colour of its own: 357 songs were
        offered, then left as "yours", Dec 25)."""
        mac, usb = self.placed(old=test_cue_redo.OLD + [{"s": at(57), "label": "Outro"}])
        shade = {v: k for k, v in reversed(list(cues.DECK.items()))}
        state, n = cues.load(os.path.join(self.dir, "cues-state.json"), {}), 0
        for p in (mac, usb, None):  # (every deck's copy, and the shared cues)
            have = p.have["pure.mp3"]["cues"] if p else state["tracks"]["pure.mp3"]["truth"]
            for k, v in have.items():
                if v and v.get("color") in shade:
                    v, n = dict(v, color=shade[v["color"]]), n + 1
                    have[k] = cues.project(p.kind, k, v, "pure.mp3") if p else v  # (rekordbox: its nearest to the shade)
        for name, have in state["tracks"]["pure.mp3"].items():
            if name != "truth":
                have.update({k: dict(v) for k, v in {mac.name: mac, usb.name: usb}[name].cues("pure.mp3").items()})
        self.assertGreater(n, 3)
        self.assertIn("#aa72ff", [v.get("color") for v in mac.cues("pure.mp3").values()])  # (as on Michael's)
        cues.save(os.path.join(self.dir, "cues-state.json"), state)
        smartedit.REDO_ON_DECK = False
        self.rules(1)
        self.assertIn("pure.mp3", self.older())
        before = self.decks([mac, usb], ["pure.mp3"])
        self.new[3] = {"s": at(49), "label": "Breakdown"}
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.sync([mac, usb])
        self.assertNotEqual(self.decks([mac, usb], ["pure.mp3"]), before)
        song = smartedit.view(self.dir)["songs"]["pure.mp3"]
        self.assertEqual((song.get("again"), song.get("re")), (None, smartedit.VERSION))
        self.assertEqual(self.older(), [])

    def test_own_cues_file_of_the_wrong_shape_counts_as_none(self):
        self.mixed()
        data = smartedit.view(self.dir)
        for odd in (7, "x", {"a": 1}, None, [3, None, []]):
            self.assertEqual(smartedit.redo_groups(data, ["pure.mp3"], {"pure.mp3": odd}),
                             smartedit.redo_groups(data, ["pure.mp3"], {}))

    def test_a_style_learnt_since_offers_the_songs_cued_with_another(self):
        mac, usb = self.mixed()
        smartedit.REDO_ON_DECK = False
        data = smartcues.load(self.dir)
        for r in self.rels:  # (worked out with no style learnt; none said on pure.mp3: redone before "rst" was kept)
            data["songs"][r].pop("rst", None), data["songs"][r].pop("pst", None)
            if r != "pure.mp3":
                data["songs"][r]["pst"] = ""
        smartcues.save(self.dir, data)
        self.assertEqual(self.older(), [])  # (nothing learnt: a song with none said isn't older)
        self.learn(2.0)
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.sync([mac, usb])
        self.assertEqual(self.older(), [])  # (redone with it, whether or not a cue moved: not offered again)
        self.sync([mac, usb])
        self.assertEqual(self.older(), [])
        for r in ("mix.mp3", "pure.mp3"):  # (each redo says which style it was)
            self.assertEqual(smartcues.load(self.dir)["songs"][r].get("rst"), '{"full": 2.0}')
        self.learn(4.5)
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])

    def test_a_redo_that_finds_nothing_is_not_offered_again(self):
        mac, usb = self.mixed()
        self.learn(2.0)
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.new[:] = []
        for _ in range(smartcues.TRIES):
            self.sync([mac, usb])
        self.assertEqual(self.older(), [])
        self.assertEqual(smartcues.load(self.dir)["songs"]["mix.mp3"].get("rst"), '{"full": 2.0}')

    def test_one_songs_redo_says_its_style_too(self):
        self.mixed()
        self.learn(2.0)
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])
        got = smartcues.redo(self.dir, self.src, "mix.mp3", hold=True)  # (its cues stay, by the rule alone)
        self.assertEqual((got["re"], got["rst"], got.get("pst")), (smartedit.VERSION, '{"full": 2.0}', None))
        self.assertEqual(self.older(), ["pure.mp3"])
        self.assertEqual(smartcues.redo(self.dir, self.src, "pure.mp3")["pst"], '{"full": 2.0}')
        self.assertEqual(self.older(), [])

    def edit(self, rel):
        """A pad of yours put on the song in the Cue Editor (or on the phone), waiting for the next run."""
        cueedit.queue(self.dir, rel, {}, {"hot:G": dict(HIS_PAD)})

    def test_a_song_with_an_edit_on_its_way_is_yours(self):
        mac, usb = self.mixed()
        smartedit.REDO_ON_DECK = False
        self.rules(1)
        self.new[3] = {"s": at(49), "label": "Breakdown"}
        self.assertEqual(self.older(), ["mix.mp3", "pure.mp3"])
        self.edit("mix.mp3")  # (before the press)
        self.assertEqual(self.older(), ["pure.mp3"])
        got = app.redo_count({"scope": "all"})
        self.assertEqual((got["files"] + got["yours_files"], got["kept_files"]),
                         (["pure.mp3"], ["mix.mp3", "his.mp3", "pad.mp3"]))
        cueedit.take(self.dir, {"mix.mp3": cueedit.pending(self.dir)["mix.mp3"]["t"]})
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.edit("mix.mp3")  # (after it, the USB still out)
        before = self.decks([mac, usb])
        self.sync([mac, usb])
        after = self.decks([mac, usb])
        for n in after:
            pads = after[n]["mix.mp3"]
            self.assertTrue(any(v["name"] == "vocal" for v in pads.values()), pads)
            self.assertEqual({k: v for k, v in pads.items() if v["name"] != "vocal"}, before[n]["mix.mp3"])
            self.assertNotEqual(after[n]["pure.mp3"], before[n]["pure.mp3"])
        self.assertEqual(smartcues.load(self.dir)["songs"]["mix.mp3"].get("again"), "mine")
        state = app.redo_state(smartedit.view(self.dir))
        self.assertEqual((state["n"], state["left"], state["done"], state["mine"]), (2, 0, 1, 1))

    def test_an_edit_made_while_the_redo_runs_keeps_its_song(self):
        mac, usb = self.mixed()
        smartedit.queue(self.dir, {"op": "redo", "files": ["mix.mp3", "pure.mp3"]})
        before, worked = self.decks([mac, usb]), smartcues.points
        def points(path, *a, **k):  # (mix.mp3 being worked out as you edit pure.mp3, the next one)
            self.edit("pure.mp3")
            return worked(path, *a, **k)
        with mock.patch.object(smartcues, "points", points):
            self.sync([mac, usb])
        after = self.decks([mac, usb])
        for n in after:
            self.assertNotEqual(after[n]["mix.mp3"], before[n]["mix.mp3"])
            self.assertEqual({k: v for k, v in after[n]["pure.mp3"].items() if v["name"] != "vocal"},
                             before[n]["pure.mp3"])

    def off_decks(self, places, rel):
        """The song taken off every deck, nothing of it kept in step: the decks' own entries, to put back."""
        had = [p.have.pop(rel) for p in places]
        path = os.path.join(self.dir, "cues-state.json")
        with open(path) as f:
            state = json.load(f)
        state["tracks"].pop(rel, None)
        with open(path, "w") as f:
            json.dump(state, f)
        return had

    def test_a_song_on_no_deck_now_is_not_offered_till_it_is_on_one_again(self):
        mac, usb = self.mixed()
        smartedit.REDO_ON_DECK = False
        had = self.off_decks([mac, usb], "mix.mp3")
        self.sync([mac, usb])
        self.rules(1)
        self.assertEqual(self.older(), ["pure.mp3"])  # (nothing of it to put a cue on: the button would never go)
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.sync([mac, usb])
        self.assertEqual(self.older(), [])
        for p, h in zip((mac, usb), had):
            p.have["mix.mp3"] = h
        self.sync([mac, usb])
        self.assertEqual(self.older(), ["mix.mp3"])

    def test_a_song_off_the_decks_since_the_press_is_not_offered_again(self):
        mac, usb = self.mixed()
        smartedit.REDO_ON_DECK = False
        self.rules(1)
        self.assertIsNone(app.redo_do({"scope": "older", "unused": True, "yours": True}))
        self.off_decks([mac, usb], "mix.mp3")
        self.sync([mac, usb])
        self.assertEqual(smartcues.load(self.dir)["songs"]["mix.mp3"].get("again"), "gone")
        self.assertEqual(self.older(), [])
        self.sync([mac])  # (the USB out: nothing is told of a song by the Mac alone)
        self.assertEqual(self.older(), [])

    def test_undo_keeps_a_song_out_of_the_offer_till_something_newer_is_learnt(self):
        mac, usb = self.mixed()
        smartedit.REDO_ON_DECK = False
        ask = {"scope": "older", "unused": True, "yours": True}
        both = ["mix.mp3", "pure.mp3"]
        self.learn(2.0)
        for why, run in ((lambda: self.rules(1), False), (lambda: self.rules(1), True),  # (older rules, then an older
                         (lambda: self.learn(4.5), False), (lambda: self.learn(3.0), True)):  # style: the same)
            why()  # (run: undone after the redo ran, else before it)
            self.assertEqual(self.older(), both)
            self.assertIsNone(app.redo_do(ask))
            if run:
                self.sync([mac, usb])
            self.assertIsNone(self.undo())
            self.assertEqual(self.older(), [])
            self.sync([mac, usb])
            self.assertEqual(self.older(), [])

    def page(self):
        """The page's own number for the button (app.dj_state, no USB in)."""
        with mock.patch.object(app, "OUT", self.src), mock.patch.dict(os.environ, {"VOLUMES": self.dir}), \
                mock.patch.object(app.dj, "library", return_value=[song(r) for r in self.rels]):
            return app.dj_state()["fix"]["older"]

    def test_the_page_needs_no_numpy(self):
        """The app runs on a Python with no numpy (only the cue jobs' own has it)."""
        self.mixed()
        self.learn(2.0)
        code = """import json, sys
sys.modules["numpy"] = None
import app
app.DIR, app.OUT = sys.argv[1:3]
app.dj.library = lambda d, o: json.loads(sys.argv[3])
print(json.dumps([app.dj_state()["fix"]["older"], app.redo_count({"scope": "older"})["n"]]))"""
        r = subprocess.run([sys.executable, "-W", "ignore", "-c", code, self.dir, self.src,
                            json.dumps([song(x) for x in self.rels])], capture_output=True, text=True, timeout=60,
                           cwd=HERE, env={**os.environ, "VOLUMES": self.dir})
        self.assertEqual(r.stdout.strip(), "[2, 2]", r.stderr[-600:])

    def test_a_change_made_as_the_page_reads_is_counted_the_next_time(self):
        self.mixed()
        self.learn(2.0)
        view = smartedit.view
        def then(dir):  # (his next edit, just after the page read them)
            got = view(dir)
            smartedit.queue(dir, {"op": "remove", "files": ["pure.mp3"]})
            return got
        with mock.patch.object(smartedit, "view", then):
            self.assertEqual(self.page(), 2)
        self.assertEqual(self.page(), 1)

    def test_the_buttons_number_follows_every_file_it_comes_from(self):
        self.mixed()
        self.assertEqual(self.page(), 0)
        self.learn(2.0)
        self.assertEqual(self.page(), 2)
        self.edit("mix.mp3")
        self.assertEqual(self.page(), 1)
        cueedit.take(self.dir, {"mix.mp3": cueedit.pending(self.dir)["mix.mp3"]["t"]})
        self.assertEqual(self.page(), 2)
        seen = {**self.seen(), "mix.mp3": [[at(33), "vocal", ""]]}  # (a cue of yours seen on a deck)
        with open(os.path.join(self.dir, "cues-seen.json"), "w") as f:
            json.dump(seen, f)
        self.assertEqual(self.page(), 1)
        data = smartcues.load(self.dir)
        data["songs"]["pure.mp3"]["pst"] = '{"full": 4.5}'
        smartcues.save(self.dir, data)
        self.assertEqual(self.page(), 1)
        cuelearn.save_style(self.dir, {"all": {"step": {"full": 4.5}}}, at=1000)  # (style.json: before smart-learn's)
        self.assertEqual(self.page(), 0)
        with open(os.path.join(self.dir, cuelearn.CLOUD), "w") as f:  # (your account's, newer)
            json.dump({"version": 1, "updated": 2000, "style": {"all": {"step": {"full": 2.0}}}}, f)
        self.assertEqual(self.page(), 1)

    def test_genre_groups_that_cant_be_read_count_as_none(self):
        self.mixed()
        cuelearn.save_style(self.dir, {"all": {"step": {"full": 2.0}}, "groups": {"bass": {"step": {"full": 4.5}}}})
        for bad in (["bass"], "bass", 7, {"mix.mp3": ["bass"], "pure.mp3": {}}):
            cuelearn.save(self.dir, {"group_of": bad})
            self.assertEqual(cuelearn.tags(self.dir, self.rels), {r: '{"full": 2.0}' for r in self.rels}, bad)
            self.assertEqual(self.page(), 2)
            with mock.patch.object(cuelearn, "groups_of", return_value={r: "bass" for r in self.rels}):
                self.assertEqual(cuelearn.group_more(self.dir, self.src, ["mix.mp3"])["mix.mp3"], "bass")

    def test_each_song_is_held_to_its_own_genre_groups_style(self):
        self.mixed()
        cuelearn.save_style(self.dir, {"all": {"step": {"full": 2.0}}, "groups": {"bass": {"step": {"full": 4.5}}}})
        cuelearn.save(self.dir, {"group_of": {"mix.mp3": "bass", "pure.mp3": "open"}})
        self.assertEqual(cuelearn.tags(self.dir, ["mix.mp3", "pure.mp3", "new.mp3"]),
                         {"mix.mp3": '{"full": 4.5}', "pure.mp3": '{"full": 2.0}', "new.mp3": '{"full": 2.0}'})
        data = smartcues.load(self.dir)
        for r in self.rels:
            data["songs"][r]["pst"] = '{"full": 2.0}'
        smartcues.save(self.dir, data)
        self.assertEqual(self.older(), ["mix.mp3"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_confirm_counts_and_sends_both_groups(self):
        html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        js = """
const el = (tag, props = {}, ...kids) => Object.assign({tag, kids: kids.flat(),
  append(...k) { this.kids.push(...k); }, setAttribute() {}, remove() {}, close() {}, focus() {},
  showModal() { open = this; }}, props);
let open = null, now = 0; const Date = {now: () => now}, document = {activeElement: null, body: {append() {}}};
const num = String, sent = [], toasts = [], say = () => {}, draw = () => {}, redoUndo = () => {};
const toast = m => toasts.push(m), post = async (u, b) => { sent.push([u, b]); return true; };
const count = {n: 1, yours: 2, kept: 1, skipped: 3, files: ['a.mp3'], yours_files: ['b.mp3', 'c.mp3'],
  kept_files: ['d.mp3']}, fetch = async () => ({ok: true, json: async () => count});
""" + html[html.index("const songsWord = "):html.index("async function redoUndo()")] + """
const all = (n, tag) => (n && n.kids ? n.kids.flatMap(k => all(k, tag)) : []).concat(n && n.tag === tag ? [n] : []);
const tick = () => new Promise(r => setImmediate(r));
(async () => {
  const out = [];
  for (const scope of ['older', 'all']) for (const off of [false, true]) {
    now = 0; const asked = redoCues({scope}); await tick(); now = 1000;
    const boxes = all(open, 'input'), ok = all(open, 'button').find(b => b.className === 'ceDanger');
    if (off) { boxes[0].checked = false; boxes[0].onchange(); }
    out.push([boxes.length, all(open, 'h3')[0].textContent, !!ok.disabled]);
    if (off) all(open, 'button').find(b => b.textContent === 'Cancel').onclick(); else ok.onclick();
    await asked;
  }
  console.log(JSON.stringify({out, sent, toasts}));
})();"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        got = json.loads(r.stdout)
        ask = "Replace the cues on %s?"
        self.assertEqual(got["out"], [[1, ask % "3 songs", False], [1, ask % "0 songs", True],
                                      [2, ask % "1 song", False], [2, ask % "0 songs", True]])
        self.assertEqual(got["sent"], [["/api/dj/redo", {"scope": "older", "unused": True, "yours": True}],
                                       ["/api/dj/redo", {"scope": "all", "unused": True, "yours": False}]])
        self.assertEqual(got["toasts"], ["Replacing cues on 3 songs.", "Replacing cues on 1 song."])

    def test_the_button_is_there_only_when_there_is_something_to_redo(self):
        html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8").read()
        draw = html[html.index("function drawSmart()"):html.index("const more = songMenu('smart-cues'")]
        self.assertIn("if (how !== 'off' && !(R && !R.undone && R.left)) {", draw)
        self.assertIn("if (old) $('smSay').append(", draw)
        self.assertIn("redoCues({ scope: 'older' })", draw)

    def test_the_redo_marks_the_counted_songs_and_undo_before_it_runs_unmarks_them(self):
        mac, usb = self.mixed()
        self.assertIsNone(app.redo_do({"scope": "list", "list": "Dubstep"}))
        with open(os.path.join(self.dir, app.REDO)) as f:
            rec = json.load(f)
        self.assertEqual((rec["files"], rec["skipped"]), (["pure.mp3"], 1))
        self.assertEqual([o["files"] for o in smartedit.pending(self.dir) if o["op"] == "redo"], [["pure.mp3"]])
        app.dj_run.assert_called_once_with(0)
        state = app.redo_state(smartedit.view(self.dir))
        self.assertEqual({k: state[k] for k in ("n", "left", "mine", "skipped", "undone")},
                         {"n": 1, "left": 1, "mine": 0, "skipped": 1, "undone": False})
        before = self.decks([mac, usb])
        self.assertIsNone(self.undo())  # (the USB still out: nothing redone yet, so nothing on a deck to put back)
        self.assertTrue(app.redo_state(smartedit.view(self.dir))["undone"])
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)
        self.assertEqual(app.redo_undo(), "Nothing to undo.")

    def test_undo_leaves_an_older_redo_and_a_song_he_cued_after_the_count(self):
        mac, usb = self.mixed()
        self.assertIsNone(app.redo_do({"scope": "files", "files": ["pure.mp3", "mix.mp3"]}))
        self.sync([mac, usb])
        first = self.decks([mac, usb])
        with open(os.path.join(self.dir, "cues-history.json")) as f:  # (that redo was yesterday)
            runs = json.load(f)
        for run in runs:
            run["time"] = "2020-01-01 00:00:00"
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:
            json.dump(runs, f)
        self.new[3] = {"s": at(49), "label": "Breakdown"}  # (today's rules put it elsewhere)
        self.assertIsNone(app.redo_do({"scope": "files", "files": ["pure.mp3", "mix.mp3"]}))
        mac.have["mix.mp3"]["cues"]["hot:F"] = dict(HIS_PAD)  # (his pad on a deck after the count was shown)
        self.sync([mac, usb])
        second = self.decks([mac, usb])
        self.assertEqual(smartcues.load(self.dir)["songs"]["mix.mp3"].get("again"), "mine")
        for n in second:
            self.assertNotEqual(second[n]["pure.mp3"], first[n]["pure.mp3"])  # (redone again)
            self.assertEqual({k: v for k, v in second[n]["mix.mp3"].items() if k != "hot:F"},
                             first[n]["mix.mp3"])  # (his: The Crate's left as they were)
        self.assertIsNone(self.undo())
        self.assertEqual([j["files"] for j in self.ran], [["pure.mp3"]])  # (mix.mp3, his now: not asked)
        back = self.decks([mac, usb])
        for n in back:
            self.assertEqual(back[n]["pure.mp3"], first[n]["pure.mp3"])  # (as after the older redo, not before it)
            self.assertEqual(back[n]["mix.mp3"], second[n]["mix.mp3"])
        self.assertTrue(app.redo_state(smartedit.view(self.dir))["undone"])

    def test_the_result_stays_for_the_page_with_songs_gone_skipped(self):
        mac, usb = self.mixed()
        self.assertIsNone(app.redo_do({"scope": "all"}))  # (mix.mp3 and pure.mp3; his.mp3 and pad.mp3 skipped)
        self.sync([mac, usb])
        for _ in range(2):  # (the page opened again later, the USB out: the same result, with its Undo)
            state = app.redo_state(smartedit.view(self.dir), set(self.rels))
            self.assertEqual({k: state[k] for k in ("n", "left", "done", "gone", "skipped", "undone")},
                             {"n": 2, "left": 0, "done": 2, "gone": 0, "skipped": 2, "undone": False})
        state = app.redo_state(smartedit.view(self.dir), set(self.rels) - {"mix.mp3"})  # (taken out of the library)
        self.assertEqual((state["done"], state["gone"], state["skipped"]), (1, 1, 3))
        self.assertIsNone(self.undo())
        self.assertTrue(app.redo_state(smartedit.view(self.dir), set(self.rels))["undone"])

    def test_the_page_shows_waiting_progress_and_the_kept_result(self):
        html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8").read()
        draw = html[html.index("function drawSmart()"):html.index("const more = songMenu('smart-cues'")]
        for words in ("Waiting for rekordbox to close", "S.rbOpen", "Redo waits for your USB", "Redoing cues",
                      "'Cues redone on ' + songs(R.done)", "textContent: 'Undo', onclick: redoUndo"):
            self.assertIn(words, draw)
        self.assertLess(draw.index("S.rbOpen"), draw.index("Redoing cues"))  # (rekordbox open: no x of N)

    def test_nothing_to_redo_says_why(self):
        self.mixed()
        self.assertEqual(app.redo_do({"scope": "files", "files": ["his.mp3", "pad.mp3"]}),
                         "No songs to change: all 2 are yours.")
        self.assertEqual(app.redo_do({"scope": "files", "files": ["off.mp3"]}), "No songs with auto cues there.")
        self.assertEqual(app.redo_do({"scope": "nope"}), "Pick the songs first.")
        self.assertFalse(os.path.exists(os.path.join(self.dir, app.REDO)))
        app.dj_run.assert_not_called()

    def test_the_count_and_redo_are_guarded_like_every_dj_post(self):
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), encoding="utf-8").read()
        post = src[src.index("    def do_POST(self):"):]
        guard = post.index("Origin")
        self.assertLess(guard, post.index('"/api/dj/redo-count"'))
        self.assertLess(guard, post.index('self.path.startswith("/api/dj/")'))


if __name__ == "__main__":
    unittest.main()
