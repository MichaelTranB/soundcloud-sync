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
        self.assertNotIn("again", marked["pad.mp3"])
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
        self.assertNotIn("again", data["pad.mp3"])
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

    def crate_with_engine(self, keep=True):
        """rekordbox, the USB and Engine DJ holding the same cues, two runs in (keep: cues kept in step)."""
        self.tearDown(), self.setUp()
        places = list(self.placed(keep))
        places.append(test_cue_redo.Fake("engine@X", "engine", {
            r: {k: dict(v) for k, v in places[0].cues(r).items() if v} for r in self.rels}))
        self.sync(places, keep), self.sync(places, keep)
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

    def run_on(self, places, usb="", **kw):
        """One run, with the settings given (sync() above knows only in step or not)."""
        cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, usb, **{"rels": self.rels, "smart": "all", "keep": True, "bars": True,
                                                     "is_open": lambda: False, **kw})

    def marked(self):
        return sorted(r for r, s in smartcues.load(self.dir)["songs"].items() if s.get("touched"))

    def ask(self, *rels):
        rels = list(rels or ("mix.mp3", "pure.mp3"))
        smartedit.queue(self.dir, {"op": "redo", "files": rels, "yours": rels})

    def stopped(self, places, written, usb="", **kw):
        """A run that stops (quit, crash, the 15-minute kill) once that many libraries are written."""
        real = cues.apply

        def some(places, usb, writes, *a, **k):
            real(places, usb, {p.name: writes[p.name] for p in places[:written] if p.name in writes}, *a, **k)
            raise KeyboardInterrupt
        with mock.patch.object(cues, "apply", some), self.assertRaises(KeyboardInterrupt):
            self.run_on(places, usb, **kw)

    WHERE = ("rekordbox", "USB", "Engine DJ")

    def test_a_run_stopped_after_a_library_was_written_is_no_change_of_yours(self):
        """Its own new cues are in the libraries, the state still says the old ones."""
        rel = "pure.mp3"
        for keep in (True, False):
            for written in (1, 2, 3):
                for what in ("redo", "bar numbers off"):
                    with self.subTest(keep=keep, written=written, what=what), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places, kw = self.crate_with_engine(keep), {"keep": keep, "bars": what == "redo"}
                        what == "redo" and self.ask()
                        self.stopped(places, written, **kw)
                        self.assertTrue(os.path.exists(os.path.join(self.dir, "cues-sending.json")))
                        for _ in range(2):
                            self.run_on(places, **kw)
                            self.assertEqual(self.marked(), [])
                        self.assertFalse(os.path.exists(os.path.join(self.dir, "cues-sending.json")))  # (all noted)
                        self.assertTrue(smartedit.redo_ok(smartcues.load(self.dir)["songs"][rel], True))
                        if what == "redo":
                            for p in places:
                                self.assertIn("Build-up (9.1)", self.by_name(p, rel), p.name)

    def test_a_change_after_a_stopped_run_is_still_yours(self):
        """What that run was putting in, or left as it was, and you then changed."""
        rel = "pure.mp3"
        for keep in (True, False):
            for where in range(3):
                for written in (0, 3):
                    for how in ("colour off", "two pads swapped", "one taken off"):
                        with self.subTest(keep=keep, where=self.WHERE[where], written=written, how=how), \
                                mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                            places = self.crate_with_engine(keep)
                            self.ask()
                            self.stopped(places, written, keep=keep)
                            self.change(places[where], rel, self.STILL_LOOKS_ITS_OWN[how])
                            self.run_on(places, keep=keep), self.run_on(places, keep=keep)
                            self.assertEqual(self.marked(), [rel])

    def undo(self, usb=""):
        return cues.undo(self.dir, self.src, usb, is_open=lambda: False)

    def noted(self, name="cues-sending.json"):
        return cues.load(os.path.join(self.dir, name), {})

    def test_an_undo_after_a_stopped_run_is_no_change_of_yours(self):
        """It takes back the run before that one; what the stopped one left stays noted till a run in step."""
        for keep in (True, False):
            for written in (1, 2, 3):
                for what in ("redo", "bar numbers on"):
                    with self.subTest(keep=keep, written=written, what=what), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places = self.crate_with_engine(keep)
                        self.run_on(places, keep=keep, bars=False)
                        what == "redo" and self.ask()
                        self.stopped(places, written, keep=keep)
                        self.undo()
                        for _ in range(2):
                            self.run_on(places, keep=keep)
                            self.assertEqual(self.marked(), [])
                        self.assertEqual(self.noted(), {})
                        self.run_on(places)
                        self.assertEqual(self.marked(), [])
                        self.assertFalse(any(self.noted("cues-state.json")["held"].values()))
                        self.assertEqual(len({str(self.held(p, "pure.mp3")) for p in places}), 1)

    def test_a_change_before_or_after_an_undo_is_still_yours(self):
        """The Undo looks for none itself: one made since the last run is there for the next to see."""
        rel, stops = "pure.mp3", (None, 0, 1, 3)
        for keep in (True, False):
            for where in range(3):
                for written in stops:
                    for first in (True, False):
                        with self.subTest(keep=keep, where=self.WHERE[where], written=written, first=first), \
                                mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                            places = self.crate_with_engine(keep)
                            self.run_on(places, keep=keep, bars=False)
                            if written is not None:
                                self.ask()
                                self.stopped(places, written, keep=keep)
                            first or self.undo()
                            self.change(places[where], rel, self.STILL_LOOKS_ITS_OWN["two pads swapped"])
                            first and self.undo()
                            self.run_on(places, keep=keep), self.run_on(places, keep=keep)
                            self.assertEqual(self.marked(), [rel])

    def test_a_redos_undo_keeps_the_song_yours(self):
        """Changed after the redo, seen, and then the redo is undone: the change is still there."""
        rel = "pure.mp3"
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine(False)
            self.ask()
            self.run_on(places, keep=False)
            self.change(places[0], rel, self.STILL_LOOKS_ITS_OWN["colour off"])
            self.run_on(places, keep=False)
            self.assertEqual(self.marked(), [rel])
            self.undo()
            self.assertEqual(self.marked(), [rel])

    def test_what_a_stopped_run_left_stays_noted_where_the_next_couldnt_say(self):
        """A library that isn't here, or whose write fails (some of it may be in); one that's only locked was read,
        so what it holds is in the state."""
        real = cues.apply
        for keep in (True, False):
            for how in ("the stick out", "the write fails", "rekordbox open"):
                with self.subTest(keep=keep, how=how), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places = self.crate_with_engine(keep)
                    self.run_on(places, keep=keep, bars=False)
                    self.stopped(places, 3, keep=keep)
                    left = {"the stick out": places[1:], "the write fails": places[:1]}.get(how, [])
                    places[0].writable = how != "rekordbox open"

                    def some(places, usb, writes, *a, **k):
                        return real(places, usb, {n: w for n, w in writes.items() if n != "mac"}, *a, **k)
                    with mock.patch.object(cues, "apply", some if how == "the write fails" else real):
                        self.run_on(places[:1] if how == "the stick out" else places, keep=keep, bars=False)
                    places[0].writable = True
                    self.assertEqual(sorted(self.noted()), sorted(p.name for p in left))
                    for _ in range(2):
                        self.run_on(places, keep=keep, bars=False)
                        self.assertEqual((self.marked(), self.noted()), ([], {}))

    def test_a_note_of_the_wrong_shape_counts_as_none(self):
        for bad in ("", "{", "null", "[]", "3", '{"mac": null}', '{"mac": []}', '{"mac": {"pure.mp3": null}}',
                    '{"mac": {"pure.mp3": {"hot:A": null}}}', '{"mac": {"pure.mp3": {"hot:A": [3]}}}',
                    '{"mac": {"pure.mp3": {"hot:A": [{}]}}}'):
            with self.subTest(bad=bad), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places = self.crate_with_engine()
                with open(os.path.join(self.dir, "cues-sending.json"), "w") as f:
                    f.write(bad)
                self.ask()
                self.run_on(places)
                self.assertEqual(self.marked(), [])
                self.assertIn("Build-up (9.1)", self.by_name(places[2], "pure.mp3"))
                self.assertFalse(os.path.exists(os.path.join(self.dir, "cues-sending.json")))

    def test_the_syncs_own_undo_puts_the_note_back_too(self):
        """The libraries go back to what a stopped run had left in them, so what it left is noted again."""
        import safesync
        self.assertIn(cues.SENDING, safesync.RECORDS)

    def test_a_dry_run_notes_nothing(self):
        places = self.crate_with_engine()
        self.ask()
        with mock.patch.object(cues, "DRY", True):
            self.run_on(places, keep=True)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "cues-sending.json")))

    def test_cues_not_kept_in_step_any_more_are_no_change_of_yours(self):
        """In step, then off, then on again: The Crate's own new names, and a redo, are its own."""
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            for keep, bars, redo in ((False, True, 0), (False, False, 0), (False, False, 0), (False, True, 0),
                                     (False, True, 0), (False, False, 0), (True, False, 0), (True, True, 1),
                                     (True, True, 0), (False, False, 0), (True, True, 0), (True, True, 0)):
                redo and self.ask()
                self.run_on(places, keep=keep, bars=bars)
                self.assertEqual(self.marked(), [], (keep, bars, redo))
            self.assertIn("Build-up (9.1)", self.by_name(places[2], "pure.mp3"))

    def test_a_state_from_before_marks_no_song(self):
        """An older version's, cues not kept in step any more: it says nothing of what the USB and Engine held."""
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            self.run_on(places, keep=False, bars=False)
            path = os.path.join(self.dir, "cues-state.json")
            state = cues.load(path, {})
            del state["rows"], state["held"]
            cues.save(path, state)
            for keep in (False, True, True):
                self.run_on(places, keep=keep, bars=False)
                self.assertEqual(self.marked(), [])
            self.change(places[1], "pure.mp3", self.STILL_LOOKS_ITS_OWN["colour off"])
            self.run_on(places, bars=False)
            self.assertEqual(self.marked(), ["pure.mp3"])

    def test_a_change_with_cues_not_kept_in_step_is_still_yours(self):
        """Made while they are off after The Crate renamed its own there; seen while off, or once they are on again."""
        rel = "pure.mp3"
        ways = {**self.STILL_LOOKS_ITS_OWN, "the old name back": lambda h: h["hot:B"].update(name="Build-up (13.1)")}
        del ways["name cut to the part"]  # (its name there by then)
        for on in (False, True):
            for where in range(3):
                for how, change in ways.items():
                    if not on and where == 2 and how == "moved by the MP3's start":
                        continue  # (a deck saves them so itself: near(); resaved() tells one alone, in step only)
                    with self.subTest(on=on, where=self.WHERE[where], how=how), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places = self.crate_with_engine()
                        self.run_on(places, keep=False, bars=False)
                        self.change(places[where], rel, change)
                        self.run_on(places, keep=on, bars=False), self.run_on(places, keep=on, bars=False)
                        self.assertEqual(self.marked(), [rel])

    def test_a_change_with_cues_never_kept_in_step_is_yours_in_any_library(self):
        rel = "pure.mp3"
        for where in range(2):
            with self.subTest(where=self.WHERE[where]), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                self.tearDown(), self.setUp()
                places = list(self.placed(keep=False))
                self.run_on(places, keep=False)
                self.assertEqual(self.marked(), [])
                self.change(places[where], rel, self.STILL_LOOKS_ITS_OWN["two pads swapped"])
                self.run_on(places, keep=False), self.run_on(places, keep=False)
                self.assertEqual(self.marked(), [rel])

    def test_auto_cues_asked_for_again_stay_the_crates_after_a_change_seen_while_not_in_step(self):
        """The change was seen once; Add auto cues makes the song The Crate's again, and it stays so."""
        rel = "pure.mp3"
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            self.run_on(places, keep=False)
            self.change(places[1], rel, self.STILL_LOOKS_ITS_OWN["colour off"])
            self.run_on(places, keep=False)
            self.assertEqual(self.marked(), [rel])
            smartedit.queue(self.dir, {"op": "add", "files": [rel]})
            self.run_on(places, keep=False), self.run_on(places, keep=False)
            self.assertEqual(self.marked(), [])

    def test_an_mp3s_start_measured_anew_is_no_change_of_yours(self):
        """Engine's cues are read on its own clock: a start found 20 ms later moves every one of them as read."""
        rel, bar = "pure.mp3", int(test_cue_redo.BAR * 1000)
        ways = {"nothing": None, "moved": lambda h: h["hot:B"].update(ms=h["hot:B"]["ms"] + 2 * bar),
                **{k: self.STILL_LOOKS_ITS_OWN[k] for k in ("colour off", "name cut to the part", "two pads swapped",
                                                            "on another pad", "one taken off")}}
        for keep in (True, False):
            for late in (20, -20):
                for how, change in ways.items():
                    with self.subTest(keep=keep, late=late, how=how):
                        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                            places = self.crate_with_engine(keep)
                        for r in self.rels:  # (the same samples in Engine, read with the new start)
                            self.change(places[2], r, lambda h: [v.update(ms=v["ms"] + late) for v in h.values()])
                        change and self.change(places[2], rel, change)
                        with mock.patch.dict(cues.CLOCK, {r: 0.05 + late / 1000 for r in self.rels}):
                            self.run_on(places, keep=keep), self.run_on(places, keep=keep)
                        self.assertEqual(self.marked(), [rel] if change else [])

    def test_a_start_measured_anew_after_a_stopped_run_is_no_change_of_yours(self):
        """Engine has that run's cues, read 20 ms later than it noted them."""
        rel = "pure.mp3"
        for keep in (True, False):
            for change in (False, True):
                with self.subTest(keep=keep, change=change), \
                        mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places = self.crate_with_engine(keep)
                    self.ask()
                    self.stopped(places, 3, keep=keep)
                    cues.CLOCK[rel] = 0.07
                    self.change(places[2], rel, lambda h: [v.update(ms=v["ms"] + 20) for v in h.values()])
                    change and self.change(places[2], rel, self.STILL_LOOKS_ITS_OWN["two pads swapped"])
                    self.run_on(places, keep=keep), self.run_on(places, keep=keep)
                    self.assertEqual(self.marked(), [rel] * change)

    def test_a_decks_own_save_is_no_change_of_yours(self):
        """Every cue in Engine by the MP3's start (50), later, or earlier as far as that start; in step or not."""
        for keep in (True, False):
            for late in (50, -50):
                with self.subTest(keep=keep, late=late), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places = self.crate_with_engine(keep)
                    self.change(places[2], "pure.mp3", lambda h: [
                        v.update(ms=max(v["ms"] + late, 50)) for v in h.values()])
                    self.run_on(places, keep=keep), self.run_on(places, keep=keep)
                    self.assertEqual(self.marked(), [])
                    self.change(places[1], "pure.mp3", self.STILL_LOOKS_ITS_OWN["two pads swapped"])
                    self.run_on(places, keep=keep)
                    self.assertEqual(self.marked(), ["pure.mp3"])

    def test_a_song_back_in_a_library_without_cues_is_no_change_of_yours(self):
        """Gone from it and back, or put in it anew between two runs: its cues are just put back there."""
        rel = "pure.mp3"
        for keep in (True, False):
            for where in range(3):
                for seen_gone in (True, False):
                    with self.subTest(keep=keep, where=self.WHERE[where], seen_gone=seen_gone), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places = self.crate_with_engine()
                        p = places[where]
                        for i, r in enumerate(self.rels):
                            p.have[r]["id"] = i + 1
                        self.run_on(places, keep=keep)
                        had = self.held(p, rel)
                        del p.have[rel]
                        seen_gone and self.run_on(places, keep=keep)
                        p.have[rel] = {"cues": {}, "id": 99}
                        self.run_on(places, keep=keep)
                        self.assertEqual(self.marked(), [])
                        if keep:
                            self.assertEqual(self.held(p, rel), had)
                        self.change(p, "mix.mp3", self.STILL_LOOKS_ITS_OWN["all taken off"])  # (the same entry)
                        self.run_on(places, keep=keep)
                        self.assertEqual(self.marked(), ["mix.mp3"])

    def test_a_song_back_without_cues_in_a_library_not_written_is_no_change_of_yours(self):
        """rekordbox open, a stick locked or the write failing: its cues go back there on a later run. And taken off
        in the same entry they're yours, there too."""
        rel, real = "pure.mp3", cues.apply
        for keep in (True, False):
            for where in range(3):
                for how in ("locked", "the write fails", "an Undo first"):
                    with self.subTest(keep=keep, where=self.WHERE[where], how=how), \
                            mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                        places = self.crate_with_engine()
                        p = places[where]
                        for i, r in enumerate(self.rels):
                            p.have[r]["id"] = i + 1
                        self.run_on(places, keep=keep, bars=False), self.run_on(places, keep=keep, bars=False)
                        p.have[rel] = {"cues": {}, "id": 99}

                        def some(places, usb, writes, *a, **k):  # (nothing gets in that library)
                            return real(places, usb, {n: w for n, w in writes.items() if n != p.name}, *a, **k)
                        p.writable = how != "locked"
                        with mock.patch.object(cues, "apply", some if how == "the write fails" else real):
                            for _ in range(2):
                                self.undo() if how == "an Undo first" else self.run_on(places, keep=keep, bars=False)
                        p.writable = True
                        self.run_on(places, keep=keep, bars=False), self.run_on(places, keep=keep, bars=False)
                        self.assertEqual(self.marked(), [])
                        keep and self.assertEqual(self.held(p, rel), self.held(places[where - 1], rel))
                        p.writable = how != "locked"
                        self.change(p, "mix.mp3", self.STILL_LOOKS_ITS_OWN["all taken off"])  # (the same entry)
                        self.run_on(places, keep=keep, bars=False)
                        self.assertEqual(self.marked(), ["mix.mp3"])

    def test_all_cues_taken_off_a_song_whose_entry_was_never_noted_are_yours(self):
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            for i, r in enumerate(self.rels):
                places[0].have[r]["id"] = i + 1
            path = os.path.join(self.dir, "cues-state.json")
            state = cues.load(path, {})
            del state["rows"]
            cues.save(path, state)
            places[0].writable = False
            self.change(places[0], "pure.mp3", self.STILL_LOOKS_ITS_OWN["all taken off"])
            self.run_on(places)
            self.assertEqual(self.marked(), ["pure.mp3"])

    def test_a_song_back_with_its_cues_changed_is_still_yours(self):
        rel = "pure.mp3"
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places = self.crate_with_engine()
            entry = places[1].have.pop(rel)
            self.run_on(places)
            places[1].have[rel] = entry
            self.change(places[1], rel, self.STILL_LOOKS_ITS_OWN["colour off"])
            self.run_on(places)
            self.assertEqual(self.marked(), [rel])

    def with_serato(self, keep=True):
        """As crate_with_engine, with a USB Serato has used too: (libraries, the USB, its song folder)."""
        places = self.crate_with_engine(keep)
        usb, folder = test_cue_redo.Redo.serato_stick(self)
        for _ in range(2):
            self.run_on(places, usb, keep=keep)
        return places, usb, folder

    def in_serato(self, folder, rel, how=lambda pads: None):
        """how(pads) done to a song's pads in Serato, which saves its file; the pads it then holds."""
        import serato
        path = os.path.join(folder, rel)
        pads = {i: dict(c) for i, c in serato.cues(path).items()}
        how(pads)
        serato.add_cues(path, pads, replace=True)
        s = os.stat(path)
        os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns + 5_000_000_000))
        return {i: (c["ms"], c.get("name")) for i, c in serato.cues(path).items()}

    SWAP = staticmethod(lambda pads: pads.update({1: pads[2], 2: pads[1]}))

    def test_two_pads_swapped_in_serato_make_the_song_yours(self):
        """Before the redo is asked for or while it waits: the redo leaves the song and Serato's pads alone."""
        rel = "pure.mp3"
        for keep in (True, False):
            for late in (False, True):
                with self.subTest(keep=keep, late=late), \
                        mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places, usb, folder = self.with_serato(keep)
                    late or self.ask()
                    left = self.in_serato(folder, rel, self.SWAP)
                    self.run_on(places, usb, keep=keep), self.run_on(places, usb, keep=keep)
                    if late:
                        self.ask()
                        self.run_on(places, usb, keep=keep), self.run_on(places, usb, keep=keep)
                    self.assertEqual(self.marked(), [rel])
                    self.assertEqual(self.in_serato(folder, rel), left)
                    self.assertNotIn("Build-up (9.1)", self.by_name(places[0], rel))
                    self.assertIn("Build-up (9.1)", self.by_name(places[0], "mix.mp3"))

    def test_the_crates_own_pads_in_serato_are_no_change_of_yours(self):
        """A redo's, new names, a stopped run's, an Undo's; Serato saving its files; a stick away and back; a first
        read. And a swap after any of them is seen."""
        rel = "pure.mp3"

        def redo(places, usb, folder, keep):
            self.ask()
            self.run_on(places, usb, keep=keep)

        def names(places, usb, folder, keep):
            self.run_on(places, usb, keep=keep, bars=False)
            self.run_on(places, usb, keep=keep)

        def stopped(places, usb, folder, keep):
            self.ask()
            with mock.patch.object(cues, "alone_seen", side_effect=KeyboardInterrupt), \
                    mock.patch.object(cues, "read_now", side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):  # (Serato's files written too, the state not)
                self.run_on(places, usb, keep=keep)

        def undo(places, usb, folder, keep):
            redo(places, usb, folder, keep)
            cues.undo(self.dir, self.src, usb, is_open=lambda: False)

        def away(places, usb, folder, keep):
            self.ask()
            self.run_on(places, "", keep=keep)

        def new_stick(places, usb, folder, keep):  # (nothing noted of it yet)
            path = os.path.join(self.dir, "cues-state.json")
            state = cues.load(path, {})
            for t in state["tracks"].values():
                [t.pop(n) for n in list(t) if n.startswith("serato@")]
            [state.pop(k, None) for k in ("held", "seratoAt")]
            cues.save(path, state)
            self.ask()
        for keep in (True, False):
            for what in (redo, names, stopped, undo, away, new_stick):
                with self.subTest(keep=keep, what=what.__name__), \
                        mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places, usb, folder = self.with_serato(keep)
                    what(places, usb, folder, keep)
                    for _ in range(2):
                        for r in self.rels:
                            self.in_serato(folder, r)  # (Serato saves its file again)
                        self.run_on(places, usb, keep=keep)
                        self.assertEqual(self.marked(), [])
                    self.in_serato(folder, rel, self.SWAP)
                    self.ask()  # (its pads are read when it's to be redone)
                    self.run_on(places, usb, keep=keep)
                    self.assertEqual(self.marked(), [rel])

    def test_a_stopped_runs_pads_in_serato_are_no_change_of_yours(self):
        """Stopped before Serato's files, or with some or all of them written; then an Undo, another look, or both:
        the next run takes none of its pads for yours, and its cues don't come back in the other libraries."""
        rel, look = "pure.mp3", {"Build-up": {"name": "Rise", "color": "#305aff"}}
        for keep in (True, False):
            for at in ("alone_seen" if not keep else "read_now", "smart_mark", "apply"):
                for what in ("redo", "look"):
                    for then in ("undo", "none", "stopped again"):
                        with self.subTest(keep=keep, at=at, what=what, then=then), \
                                mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                            places, usb, folder = self.with_serato(keep)
                            self.run_on(places, usb, keep=keep, bars=False)
                            kw = {"keep": keep, "bars": False}
                            what == "redo" and self.ask()
                            for k in [{"look": look} if what == "look" else {}] + [{}] * (then == "stopped again"):
                                if at == "apply":
                                    self.stopped(places, 3, usb, **kw, **k)
                                    continue
                                with mock.patch.object(cues, at, side_effect=KeyboardInterrupt), \
                                        self.assertRaises(KeyboardInterrupt):
                                    self.run_on(places, usb, **kw, **k)
                            then == "undo" and self.undo(usb)
                            for _ in range(2):
                                self.run_on(places, usb, **kw)
                                self.assertEqual(self.marked(), [])
                            if keep:
                                self.assertEqual({v[1] for v in self.in_serato(folder, rel).values()},
                                                 {v[1] for v in self.held(places[0], rel).values()})
                            self.assertEqual(self.noted(), {})
                            if keep:
                                self.in_serato(folder, rel, lambda pads: pads[2].update(name="my part"))
                            else:
                                self.in_serato(folder, rel, self.SWAP)
                                self.ask()
                            self.run_on(places, usb, **kw)
                            self.assertEqual(self.marked(), [rel])

    def test_a_stopped_runs_pads_in_serato_stay_known_till_theyre_read(self):
        """The next run doesn't keep cues in step (it reads no pads), or can't read the song's file."""
        import serato
        rel, real = "pure.mp3", serato.cues

        def locked(path):
            if path.endswith(rel):
                raise OSError("locked")
            return real(path)
        for then in ("out of step", "not read", "undone, not read"):
            for late in (0, -20, 20):  # (ms its start is measured anew by: every pad moves)
                with self.subTest(then=then, late=late), \
                        mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                    places, usb, folder = self.with_serato()
                    self.run_on(places, usb, bars=False)
                    look = {"Build-up": {"name": "Rise", "color": "#305aff"}} if not late else None
                    cues.CLOCK[rel] += late / 1000
                    for v in places[2].have[rel]["cues"].values():  # (Engine's are read by its start)
                        v["ms"] += late
                    then[:6] == "undone" and self.ask()
                    with mock.patch.object(cues, "read_now", side_effect=KeyboardInterrupt), \
                            self.assertRaises(KeyboardInterrupt):
                        self.run_on(places, usb, bars=False, look=look)
                    if then[-8:] == "not read":
                        with mock.patch.object(serato, "cues", locked):
                            then[:6] == "undone" and self.undo(usb)
                            self.run_on(places, usb, bars=False)
                    else:
                        self.run_on(places, usb, bars=False, keep=False)
                        self.run_on(places, usb, bars=False, keep=False)
                    for _ in range(2):
                        self.run_on(places, usb, bars=False)
                        self.assertEqual(self.marked(), [])
                    self.assertEqual(self.noted(), {})
                    if not late:
                        self.in_serato(folder, rel, lambda pads: pads[2].update(name="my part"))
                        self.run_on(places, usb, bars=False)
                        self.assertEqual(self.marked(), [rel])

    def test_a_change_in_serato_after_a_stopped_run_is_still_yours(self):
        """Made before or after an Undo too."""
        rel = "pure.mp3"
        for undo in (None, "before", "after"):
            with self.subTest(undo=undo), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places, usb, folder = self.with_serato()
                self.run_on(places, usb, bars=False)
                self.ask()
                with mock.patch.object(cues, "read_now", side_effect=KeyboardInterrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    self.run_on(places, usb)
                undo == "before" and self.undo(usb)
                self.in_serato(folder, rel, lambda pads: pads[1].update(name="my part"))
                undo == "after" and self.undo(usb)
                self.run_on(places, usb)
                self.assertEqual(self.marked(), [rel])

    def stopped_at(self, at, places, usb="", **kw):
        """A run that stops there: that many libraries written, or as it calls that function of cues.py."""
        if isinstance(at, int):
            return self.stopped(places, at, usb, **kw)
        with mock.patch.object(cues, at, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_on(places, usb, **kw)

    def test_a_change_a_stopped_run_took_in_is_still_yours(self):
        """A cue of The Crate's you moved or renamed in one app, on a song with something else to write too: what the
        stopped run noted as its own never holds it, so it stays, everywhere, and the next run marks the song."""
        rel, look = "pure.mp3", {"look": {what: {"name": "Hit", "color": "#305aff"} for what in ("Drop", "Build-up")}}
        ways = {"moved": lambda c: c.update(ms=c["ms"] + 3750), "renamed": lambda c: c.update(name="my part")}
        for where in (*self.WHERE, "Engine DJ, its start measured anew", "Serato"):
            for how, change in ways.items():
                for at in (0, 1, 3, "pad_serato", "read_now"):
                    for undo in (False, True) if at == "read_now" and where in self.WHERE else (False,):
                        with self.subTest(where=where, how=how, at=at, undo=undo), \
                                mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                            places, usb, folder = self.with_serato()
                            self.run_on(places, usb, bars=False)
                            if where == "Serato":
                                ms, name = self.in_serato(folder, rel, lambda pads: change(pads[1]))[1]
                            else:
                                place = places[min(2, [*self.WHERE, where].index(where))]
                                self.change(place, rel, lambda had: change(had["hot:B"]))
                                ms, name = self.held(place, rel)["hot:B"][:2]
                            if where[-4:] == "anew":
                                cues.CLOCK[rel] += 0.02
                                for v in places[2].have[rel]["cues"].values():
                                    v["ms"] += 20
                            self.stopped_at(at, places, usb, bars=False, **look)
                            undo and self.undo(usb)
                            self.run_on(places, usb, bars=False)
                            self.assertEqual(self.marked(), [rel])
                            self.ask()
                            for _ in range(2):
                                self.run_on(places, usb, bars=False)
                            for held in (*(self.held(p, rel) for p in places), self.in_serato(folder, rel)):
                                self.assertTrue([v for v in held.values() if abs(v[0] - ms) < 50 and (
                                    how == "moved" or v[1] == name)], held)

    def test_a_library_only_the_second_stopped_run_wrote_is_no_change_of_yours(self):
        """What the first left in the others is known for its own there, so the second still notes all it writes."""
        for what in ("redo", "look"):
            with self.subTest(what=what), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places, usb, folder = self.with_serato()
                self.run_on(places, usb, bars=False)
                what == "redo" and self.ask()
                look = {"look": {"Drop": {"name": "Hit", "color": "#305aff"}}} if what == "look" else {}
                self.stopped_at("read_now", places[::2], "", bars=False, **look)
                self.stopped_at("read_now", places, usb, bars=False, **look)
                for _ in range(2):
                    self.run_on(places, usb, bars=False, **look)
                    self.assertEqual(self.marked(), [])

    def named(self):
        """hot:G gets a name from The Crate when it has none (cuename.py, the listening left out)."""
        import cuename

        def name(namer, rel, truth, note, *a, **k):
            v = truth.get("hot:G")
            if not v or v.get("name"):
                return {}
            note["gave"] = {"hot:G": [v["ms"], "Drop 3"]}
            namer.count += 1
            return {"hot:G": "Drop 3"}
        return mock.patch.object(cuename.Namer, "song", name)

    @staticmethod
    def nameless(had):
        had["hot:G"] = {"ms": 60000, "name": "", "color": None}

    def nameless_before(self, places, rel):
        """A cue of yours without a name, in step since before the last run (one set since makes the song yours whole,
        its names too: yourwork.py)."""
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        for p in places:
            self.nameless(p.have[rel]["cues"])
            state["tracks"][rel][p.name]["hot:G"] = dict(p.have[rel]["cues"]["hot:G"])
        state["tracks"][rel]["truth"]["hot:G"] = dict(places[0].have[rel]["cues"]["hot:G"])
        cues.save(path, state)

    def test_a_named_cue_and_an_undo_after_a_stopped_redo_are_no_change_of_yours(self):
        """The Undo takes back the run that named a cue of yours; what the redo stopped after it left stays noted."""
        rel = "his.mp3"
        for at in (1, 2, 3):
            with self.subTest(at=at), self.named(), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places = self.crate_with_engine()
                self.nameless_before(places, rel)
                self.run_on(places, names=True, bars=False)
                self.assertEqual(self.held(places[1], rel)["hot:G"][1], "Drop 3")
                before = self.marked()
                self.ask()
                self.stopped(places, at, names=True)
                self.undo()
                for _ in range(2):
                    self.run_on(places, names=True)
                    self.assertEqual(self.marked(), before)

    def test_what_a_stopped_run_left_on_a_new_stick_is_not_asked_about(self):
        """The name it gave a cue of yours in Serato is The Crate's, though that song's file is first read now, or
        couldn't be in a run between, cues not kept in step: the cue moves in Serato as you move it in rekordbox."""
        import serato
        rel, real = "pure.mp3", serato.cues

        def locked(path):
            if path.endswith(rel):
                raise OSError("locked")
            return real(path)
        for between in (False, True):
            with self.subTest(between=between), self.named(), \
                    mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places, usb, folder = self.with_serato()
                self.nameless_before(places, rel)
                self.run_on(places, usb)
                path = os.path.join(self.dir, "cues-state.json")
                state = cues.load(path, {})
                for t in state["tracks"].values():  # (as a stick it doesn't know)
                    [t.pop(n) for n in list(t) if n.startswith("serato@")]
                state.pop("seratoAt")
                cues.save(path, state)
                self.stopped_at("read_now", places, usb, names=True)
                self.assertEqual(self.in_serato(folder, rel)[6][1], "Drop 3")
                if between:
                    with mock.patch.object(serato, "cues", locked):
                        self.run_on(places, usb, names=True, keep=False)
                self.assertEqual(self.marked(), [])
                self.change(places[0], rel, lambda had: had["hot:G"].update(ms=62000))
                self.run_on(places, usb, names=True)
                self.assertEqual(self.in_serato(folder, rel)[6], (62000, "Drop 3"))
                self.assertEqual((self.marked(), self.noted()), ([rel], {}))  # (moved by you: yours whole)

    def test_what_a_stopped_run_took_off_is_no_change_of_yours_in_a_library_read_later(self):
        """A cue you took off on the page: a library that can't be read in the next run is seen in the one after."""
        rel = "pure.mp3"
        for i, where in enumerate(self.WHERE):
            with self.subTest(where=where), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places = self.crate_with_engine()
                self.run_on(places)
                song = smartcues.load(self.dir)["songs"][rel]
                last = [p["id"] for p in smartedit.ids(song) if p["id"] in smartedit.placed(song)][-1]
                smartedit.queue(self.dir, {"op": "delete", "f": rel, "id": last})
                self.stopped(places, 3)
                had = places[i].have.pop(rel)
                with mock.patch.object(places[i], "failed", {rel}):
                    self.run_on(places)
                places[i].have[rel] = had
                for _ in range(2):
                    self.run_on(places)
                    self.assertEqual((self.marked(), self.noted()), ([], {}))

    def test_the_songs_a_stopped_run_gave_pads_are_read_first(self):
        """A big stick is read a part at a time: theirs come before the rest, whatever their names."""
        import serato
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places, usb, folder = self.with_serato()
            self.run_on(places, usb, bars=False)
            self.ask("pure.mp3")
            self.stopped_at("read_now", places, usb, bars=False)
            for r in self.rels:
                self.in_serato(folder, r)
            state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
            with mock.patch.object(serato, "cues", side_effect=serato.cues) as read:
                cues.serato_in(self.dir, usb, self.rels, state, smartcues.load(self.dir)["songs"], [])
            self.assertEqual([os.path.basename(c.args[0]) for c in read.call_args_list],
                             ["pure.mp3", *(r for r in self.rels if r != "pure.mp3")])

    def test_a_stopped_redos_pads_on_other_places_are_its_own(self):
        """It may have put its cues in song order in Serato: that is no swap of yours (smart_swapped)."""
        rel = "pure.mp3"
        with mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
            places, usb, folder = self.with_serato(False)
            self.ask()
            self.stopped(places, 3, usb, keep=False)
            self.in_serato(folder, rel, self.SWAP)  # (as that run would have)
            self.ask()  # (its pads are looked at only when the song's to be redone)
            self.run_on(places, usb, keep=False)
            self.assertEqual(self.marked(), [])
            self.in_serato(folder, rel, self.SWAP)
            self.ask()
            self.run_on(places, usb, keep=False)
            self.assertEqual(self.marked(), [rel])

    def test_a_crate_pad_renamed_or_moved_in_serato_makes_the_song_yours(self):
        rel = "pure.mp3"
        for how, change in {"renamed": lambda c: c[1].update(name="my part"),
                            "moved": lambda c: c[1].update(ms=c[1]["ms"] + 3750)}.items():
            with self.subTest(how=how), mock.patch.dict(cues.CLOCK, {r: 0.05 for r in self.rels}):
                places, usb, folder = self.with_serato()
                self.assertEqual(self.marked(), [])
                left = self.in_serato(folder, rel, change)
                self.run_on(places, usb)
                self.assertEqual(self.marked(), [rel])
                self.ask()
                self.run_on(places, usb)
                self.assertEqual(self.in_serato(folder, rel), left)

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
