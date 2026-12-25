"""Hot cues come back from a deck as you set them (Bones, You Got Me, Ultraviolet, Let It Rock on "Lexar", Dec 21):
  1. a deck saving a song's cues again (its own colours, its own clock, a few ms of rounding) changes none of them
  2. a cue moved somewhere comes in whole: never one place's time with another's name
  3. The Crate's own write to an Engine track never makes a deck's older edit newer than yours (engineseen)
  4. The Crate's cues shifted by a deck's re-save are still The Crate's: the parts it still has to put go on the pads;
     a sync never moves them back (only Put them back does, ticked), a rename or move on the page still reaches them
  5. a part put on a free pad later, and The Crate's memory cues once a redo frees pads, keep the pads in song order
Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cue_keep

Libraries are in memory or in temp folders: nothing of yours is read or written."""
import os, sqlite3, struct, tempfile, unittest, zlib
from unittest import mock

import beats, cues, engineseen, smartcues, smartedit
import test_cue_redo
from test_cue_redo import at, BAR, DOWN

REL = "song.mp3"
OFF = 0.051179  # (where the Prime 4 starts an MP3 later than rekordbox: Bones and Let It Rock)


def places(truth, edits=None, mac_time=1.0, deck_time=2.0):
    """The Mac and the USB's Engine library as The Crate left them (truth in each one's own form), then edits
    {place: {key: cue in that place's form}} made there at its time."""
    out = []
    for name, kind, t in (("mac", "mac", mac_time), ("engine@LEXAR", "engine", deck_time)):
        have = {k: cues.project(kind, k, v, REL) for k, v in truth.items()}
        have = {k: v for k, v in have.items() if v}
        have.update((edits or {}).get(kind, {}))
        out.append(cues.Place(name, kind, {REL: {"cues": have, "time": t, "times": {}}}, True))
    bases = {p.name: {k: v for k, v in ((k, cues.project(p.kind, k, v, REL)) for k, v in truth.items()) if v}
             for p in out}
    return out, bases


def merged(truth, edits=None, **kw):
    ps, bases = places(truth, edits, **kw)
    truth = dict(truth)
    w, _ = cues.merge(REL, ps, truth, bases, [], set(), {})
    return truth, w


class DeckResave(unittest.TestCase):
    """1, 2, 3: what a Prime 4 does to cues it saves again, and newest-edit-wins on the real edit times."""

    def setUp(self):
        self.addCleanup(cues.CLOCK.clear)
        cues.CLOCK.clear()
        cues.CLOCK[REL] = OFF

    def test_the_decks_own_colours_read_as_the_crates(self):
        self.assertNotIn("color", cues.project("engine", "hot:A", {"ms": 62, "color": "#f4d338"}, REL))  # (its A)
        self.assertNotIn("color", cues.project("engine", "hot:H", {"ms": 62, "color": "#1571e2"}, REL))
        self.assertEqual(cues.project("engine", "hot:C", {"ms": 9, "color": "#c45fff"}, REL)["color"], "#b432ff")
        self.assertEqual(cues.project("engine", "hot:B", {"ms": 9, "color": "#cab923"}, REL)["color"], "#c3af04")

    def test_a_resave_by_the_deck_changes_none_of_your_cues(self):
        """Bones: A 1.1Bars at 62 ms with no colour; the deck put it at 113 in yellow, B and C 51 ms later, its
        purple for yours; the Mac got all of it back as your edits (and the shifted Crate cues counted as his)."""
        truth = {"hot:A": {"ms": 62, "name": "1.1Bars"},
                 "hot:B": {"ms": 33165, "name": "Build-up 1 (17.1)", "color": "#c3af04"},
                 "hot:C": {"ms": 125855, "name": "Outro (65.1)", "color": "#b432ff"}}
        first = cues.first(REL)
        deck = {"hot:A": {"ms": 62 + first, "name": "1.1Bars", "color": "#f4d338"},
                "hot:B": {"ms": 33165 + first + 3, "name": "Build-up 1 (17.1)", "color": "#cab923"},  # (+3: rounding)
                "hot:C": {"ms": 125855 + first, "name": "Outro (65.1)", "color": "#c45fff"}}
        got, w = merged(truth, {"engine": {k: cues.project("engine", k, v, REL) for k, v in deck.items()}})
        self.assertEqual(got, truth)
        self.assertFalse(w.get("mac"), w)

    def test_a_real_move_on_the_deck_still_comes_in(self):
        truth = {"hot:B": {"ms": 33165, "name": "Build-up 1 (17.1)", "color": "#c3af04"}}
        moved = {"ms": 33165 + 15000, "name": "Build-up 1 (17.1)", "color": "#c3af04"}
        got, _ = merged(truth, {"engine": {"hot:B": cues.project("engine", "hot:B", moved, REL)}})
        self.assertEqual(abs(got["hot:B"]["ms"] - 48165), 0)

    def test_a_cue_moved_somewhere_comes_in_whole(self):
        """You Got Me's F: you moved it and named it on the Mac; the deck's older copy (moved elsewhere, its name
        as it was) came in over it field by field: the deck's time with your name."""
        base = {"hot:F": {"ms": 82521, "name": "Breakdown 1 (50.1)", "color": "#305aff"}}
        mine = {"ms": 97732, "name": "Drop 2 (58.1)", "color": "#e62828"}
        deck = {"ms": 84018, "name": "Breakdown 1 (50.1)", "color": "#305aff"}
        edits = {"mac": {"hot:F": mine}, "engine": {"hot:F": cues.project("engine", "hot:F", deck, REL)}}
        got, _ = merged(base, edits, mac_time=1.0, deck_time=2.0)  # (the deck's the later: it wins, whole)
        self.assertEqual((got["hot:F"]["ms"], got["hot:F"]["name"]), (84018, "Breakdown 1 (50.1)"))
        got, _ = merged(base, edits, mac_time=2.0, deck_time=1.0)  # (yours the later: yours, whole)
        self.assertEqual(cues.clean(got["hot:F"]), cues.clean(mine))

    def test_a_rename_on_one_place_still_joins_a_move_on_another(self):
        base = {"hot:F": {"ms": 82521, "name": "Drop 2", "color": "#305aff"}}
        edits = {"mac": {"hot:F": {"ms": 82521, "name": "Drop 2 (58.1)", "color": "#305aff"}},
                 "engine": {"hot:F": cues.project("engine", "hot:F", dict(base["hot:F"], ms=97732), REL)}}
        got, _ = merged(base, edits, mac_time=2.0, deck_time=1.0)
        self.assertEqual((got["hot:F"]["ms"], got["hot:F"]["name"]), (97732, "Drop 2 (58.1)"))


class DeckSavesEarly(unittest.TestCase):
    """FEEL U LUV ME (Dec 25): the Prime 4 saved every hot cue of an MP3 one start (47 ms) early when he set new
    ones there: The Crate's three and his five, all off the beat by as much."""
    LEAD = 47

    def setUp(self):
        self.addCleanup(cues.CLOCK.clear)
        cues.CLOCK.clear()
        cues.CLOCK[REL] = self.LEAD / 1000
        beat = 60 / 140
        # (the grid's beats at 49 ms + n beats on rekordbox's clock; his cues sit on them once moved back)
        self.grid = {"bpm": 140.0, "first": 0.049 - beats.LATE - 0.0, "bar": 0, "lead": 0.0, "secs": 200.0}
        self.at = lambda n: round((0.049 + n * beat) * 1000)
        self.base = {"hot:A": {"ms": self.at(32), "name": "Intro (9.1)"},
                     "hot:D": {"ms": self.at(96), "name": "Build-up 1 (25.1)"},
                     "hot:G": {"ms": self.at(256), "name": "Build-up 2 (65.1)"}}

    def read(self, deck, grids=None, rate=None):
        have = {"cues": dict(deck), "time": 2.0, **({"rate": rate} if rate else {})}
        p = cues.Place("engine@LEXAR", "engine", {REL: have}, True)
        mac = cues.Place("mac", "mac", {REL: {"cues": dict(self.base), "time": 1.0}}, True)
        tracks = {REL: {"truth": dict(self.base), "mac": dict(self.base), "engine@LEXAR": dict(self.base)}}
        cues.resaved(None, [mac, p], tracks, grids={REL: {"grid": self.grid}} if grids is None else grids)
        truth = dict(self.base)
        w, got = cues.merge(REL, [mac, p], truth, {n: dict(self.base) for n in ("mac", "engine@LEXAR")}, [], set(), {})
        return truth, w, got

    def early(self, n, name):
        return {"ms": self.at(n) - self.LEAD, "name": name}

    def test_the_crates_cues_stay_and_yours_come_in_on_the_beat(self):
        deck = {"hot:A": self.early(32, "Intro (9.1)"), "hot:B": self.early(64, "Cue 2"),
                "hot:D": self.early(128, "Cue 4"), "hot:G": self.early(256, "Build-up 2 (65.1)")}
        truth, w, got = self.read(deck)
        self.assertEqual({k: v["ms"] for k, v in truth.items()},
                         {"hot:A": self.at(32), "hot:B": self.at(64), "hot:D": self.at(128), "hot:G": self.at(256)})
        self.assertEqual(got, {"engine@LEXAR": 2})  # (his two; not the ones the deck only saved again)
        self.assertEqual({k: v["ms"] for k, v in w["engine@LEXAR"].items()},  # (the deck gets all four put right)
                         {k: v["ms"] for k, v in truth.items()})
        self.assertEqual(sorted(w["mac"]), ["hot:B", "hot:D"])

    def test_new_cues_already_on_the_beat_stay_where_you_set_them(self):
        """BASS CANNON: The Crate's old cue was a start late; the deck's save put it on the beat, his new one too: it
        isn't pushed off the beat again."""
        self.base = {"hot:A": {"ms": self.at(4) + self.LEAD, "name": "1.1Bars"}}
        truth, w, _ = self.read({"hot:A": {"ms": self.at(4), "name": "1.1Bars"},
                                 "hot:B": {"ms": self.at(12), "name": "Cue 2"}})
        self.assertEqual((truth["hot:A"]["ms"], truth["hot:B"]["ms"]), (self.at(4), self.at(12)))

    def test_a_cue_you_drag_onto_the_beat_stays_there(self):
        """The song's one cue, a start off the beat, moved onto it by hand: no save of the deck's. Without a grid that
        can't be told, and it goes back as any such save does."""
        self.base = {"hot:A": {"ms": self.at(32) + self.LEAD, "name": "Drop"}}
        deck = {"hot:A": {"ms": self.at(32), "name": "Drop"}}
        truth, w, got = self.read(deck)
        self.assertEqual((truth["hot:A"]["ms"], got), (self.at(32), {"engine@LEXAR": 1}))
        self.assertNotIn("engine@LEXAR", {n for n, v in w.items() if v})
        truth, _, _ = self.read(deck, grids={})
        self.assertEqual(truth["hot:A"]["ms"], self.at(32) + self.LEAD)

    def test_a_start_measured_anew_is_no_save_of_the_decks(self):
        """The Crate read these with another start than it knows now: every cue reads as much earlier, none was saved
        again. The deck keeps its spots; the same with the start it was read with is put right."""
        deck = {k: self.early(n, self.base[k]["name"]) for k, n in (("hot:A", 32), ("hot:D", 96), ("hot:G", 256))}
        for was, right in ((0.0, False), (2 * self.LEAD, False), (self.LEAD + 1, True), (None, True)):
            p = cues.Place("engine@LEXAR", "engine", {REL: {"cues": dict(deck), "time": 2.0}}, True)
            cues.resaved(None, [p], {REL: {"engine@LEXAR": dict(self.base)}}, grids={REL: {"grid": self.grid}},
                         starts={"engine@LEXAR": {} if was is None else {REL: was}})
            self.assertEqual(p.cues(REL), self.base if right else deck, was)

    def test_each_new_cue_is_judged_alone(self):
        """The Crate's three came back early, but a new one already on the beat isn't pushed off it by them; one
        early beside it still moves, and one on no beat either way stays."""
        old = {k: self.early(n, self.base[k]["name"]) for k, n in (("hot:A", 32), ("hot:D", 96), ("hot:G", 256))}
        truth, _, _ = self.read({**old, "hot:B": {"ms": self.at(64), "name": "Cue 2"}})
        self.assertEqual(truth, {**self.base, "hot:B": {"ms": self.at(64), "name": "Cue 2"}})
        truth, _, _ = self.read({**old, "hot:B": {"ms": self.at(64), "name": "Cue 2"}, "hot:C": self.early(80, "Cue 3"),
                                 "hot:E": {"ms": self.at(128) + 200, "name": "Cue 5"}})
        self.assertEqual({k: truth[k]["ms"] for k in ("hot:B", "hot:C", "hot:E")},
                         {"hot:B": self.at(64), "hot:C": self.at(80), "hot:E": self.at(128) + 200})

    def test_one_cue_still_in_place_means_you_moved_the_others(self):
        deck = {"hot:A": self.early(32, "Intro (9.1)"), "hot:D": dict(self.base["hot:D"]),
                "hot:G": dict(self.base["hot:G"])}
        truth, _, got = self.read(deck)
        self.assertEqual(truth["hot:A"]["ms"], self.at(32) - self.LEAD)
        self.assertEqual(got, {"engine@LEXAR": 1})

    def test_a_few_cues_moved_beside_others_in_place_are_yours(self):
        """One cue or two nudged about a start either way, off the beat or on a song without a grid, the others still
        where they were: a deck's save moves them all, so these stay as you put them."""
        for rate in (None, 44100.0, 48000.0):
            for by in (-58, -52, -50, -48, -47, -46, 46, 47, 48, 50, 52):
                for pads in (("hot:A",), ("hot:A", "hot:D")):
                    deck = {k: dict(v, ms=v["ms"] + (by if k in pads else 0)) for k, v in self.base.items()}
                    for grids in (None, {}):
                        truth, w, _ = self.read(deck, grids, rate)
                        self.assertEqual((truth, w.get("engine@LEXAR")), (deck, None), (rate, by, pads, grids))

    def test_an_early_cue_you_move_onto_the_beat_stays_there(self):
        """One a start early, moved later onto its beat by hand, the others in place: it isn't put back off it."""
        right = {k: dict(v) for k, v in self.base.items()}
        self.base["hot:A"]["ms"] -= self.LEAD
        truth, w, got = self.read(right)
        self.assertEqual((truth, w.get("engine@LEXAR"), got), (right, None, {"engine@LEXAR": 1}))

    def test_a_songs_one_cue_holds_through_every_save(self):
        """Off the beat, or without a grid, beside one at the song's start or not: each save moves it by the song's
        own start again, and it never creeps."""
        for start in ({}, {"hot:A": {"ms": self.LEAD, "name": "1.1Bars"}}):
            for off, grids in ((150, None), (0, None), (0, {})):
                self.base = {**start, "hot:D": {"ms": self.at(32) + off, "name": "Drop"}}
                for by in (-self.LEAD, -self.LEAD - 1):
                    deck = {k: dict(v, ms=max(self.LEAD, v["ms"] + by)) for k, v in self.base.items()}
                    self.assertEqual(self.read(deck, grids, 48000.0)[0], self.base, (start, off, grids, by))

    def test_the_start_cue_stays_when_a_later_save_puts_the_others_right(self):
        """The others were a start early, the one at the song's start was not (Engine holds none earlier): all saved a
        start later, they're on the beat and stay, and it goes back to its own."""
        right = {**self.base, "hot:A": {"ms": self.at(0), "name": "1.1Bars"}}
        self.base = {k: dict(v, ms=v["ms"] - (self.LEAD if k != "hot:A" else 0)) for k, v in right.items()}
        deck = {k: dict(v, ms=v["ms"] + self.LEAD) for k, v in self.base.items()}
        truth, w, _ = self.read(deck)
        self.assertEqual((truth, w["engine@LEXAR"]), (right, {"hot:A": right["hot:A"]}))

    def test_a_pad_you_set_again_elsewhere_doesnt_hide_a_save(self):
        """Three came back a start early, and so did one you had just set again 32 beats on: the three go back, yours
        comes in on its beat, without a grid as the deck holds it."""
        self.base["hot:E"] = {"ms": self.at(160), "name": "Drop 2 (41.1)"}
        deck = {k: self.early(n, self.base[k]["name"]) for k, n in (("hot:A", 32), ("hot:D", 96), ("hot:G", 256))}
        deck["hot:E"] = self.early(192, "Drop 2 (41.1)")
        truth, w, got = self.read(deck)
        self.assertEqual(truth, {**self.base, "hot:E": {"ms": self.at(192), "name": "Drop 2 (41.1)"}})
        self.assertEqual(got, {"engine@LEXAR": 1})
        self.assertEqual(sorted(w["engine@LEXAR"]), ["hot:A", "hot:D", "hot:E", "hot:G"])
        self.assertEqual(sorted(w["mac"]), ["hot:E"])
        self.assertEqual(self.read(deck, grids={})[0], {**self.base, "hot:E": deck["hot:E"]})

    def saved(self, by=None, **more):
        """The deck as its save leaves it: every hot cue moved by BY, and MORE ({letter: ms}) by your own hand too."""
        by = -self.LEAD if by is None else by
        return {k: dict(v, ms=v["ms"] + by + more.get(k[4:], 0)) for k, v in self.base.items()}

    def test_a_pad_you_nudge_doesnt_hide_a_save(self):
        """One pad nudged in the session the deck then saved a start early (or late): yours stays where the deck has
        it, the others go back, on a grid or none."""
        self.base["hot:B"] = {"ms": self.at(64), "name": "Drop 1 (17.1)"}
        for by in (-self.LEAD, self.LEAD):
            for nudge in (20, -30, 120):
                for grids in (None, {}):
                    deck = self.saved(by, B=nudge)
                    truth, w, got = self.read(deck, grids)
                    self.assertEqual(truth, {**self.base, "hot:B": deck["hot:B"]}, (by, nudge, grids))
                    self.assertEqual((got, sorted(w["engine@LEXAR"]), sorted(w["mac"])),
                                     ({"engine@LEXAR": 1}, ["hot:A", "hot:D", "hot:G"], ["hot:B"]))

    def test_a_pad_nudged_by_the_beat_is_put_where_you_set_it(self):
        """10 ms from its beat by hand, then 47 early by the save: only the save's part is taken off it. One the deck
        has on a beat now never leaves it."""
        self.assertEqual(self.read(self.saved(D=10))[0],
                         {**self.base, "hot:D": dict(self.base["hot:D"], ms=self.at(96) + 10)})
        self.base["hot:D"]["ms"] = self.at(96) - 80
        deck = self.saved(D=80 + self.LEAD)
        self.assertEqual(self.read(deck)[0], {**self.base, "hot:D": deck["hot:D"]})

    def test_a_start_cue_you_nudge_doesnt_hide_a_save(self):
        self.base["hot:A"] = {"ms": self.at(0), "name": "1.1Bars"}
        for nudge in (10, 20, 60, 200, 400):
            for grids in (None, {}):
                deck = {**self.saved(), "hot:A": dict(self.base["hot:A"], ms=self.at(0) + nudge)}
                self.assertEqual(self.read(deck, grids)[0], {**self.base, "hot:A": deck["hot:A"]}, (nudge, grids))

    def test_a_cue_is_never_put_before_the_songs_start(self):
        """A beat 27 ms in, before the MP3's start (47): no deck can set a cue there, so the start cue you moved to 74
        wasn't, and stays, whatever the save did to the others."""
        self.grid["first"] -= 0.022
        self.base = {k: dict(v, ms=v["ms"] - 22) for k, v in self.base.items()}
        self.base["hot:A"] = {"ms": self.LEAD + 1, "name": "1.1Bars"}
        deck = {**self.saved(self.LEAD), "hot:A": {"ms": 74, "name": "1.1Bars"}}
        self.assertEqual(self.read(deck)[0], {**self.base, "hot:A": deck["hot:A"]})

    def test_a_nudge_in_every_save_never_adds_up_on_the_others(self):
        for start in (self.base["hot:A"], {"ms": self.at(0), "name": "1.1Bars"}):
            self.base["hot:A"] = start
            right = dict(self.base)
            for _ in range(4):
                deck = self.saved(A=20 + (self.LEAD if self.base["hot:A"]["ms"] < 1000 else 0))
                self.base = self.read(deck)[0]
                self.assertEqual({**self.base, "hot:A": None}, {**right, "hot:A": None})
                self.assertIn(self.base["hot:A"]["ms"] - deck["hot:A"]["ms"], (0, self.LEAD))  # (47: on its beat)
            held = self.base  # (and saved once more with no nudge: nothing moves)
            self.assertEqual(self.read({k: dict(v, ms=max(self.LEAD, v["ms"] - self.LEAD)) for k, v in held.items()})[0],
                             held)
            self.base = right

    def test_two_moved_alike_show_the_save_beside_two_of_yours(self):
        """Even where one of yours ends up a start later than it was, or a beat and more away."""
        self.base["hot:B"] = {"ms": self.at(64), "name": "Drop 1 (17.1)"}
        for mine in ((20, -30), (120, 60), (2 * self.LEAD, 2 * self.LEAD), (700, -30)):
            deck = self.saved(B=mine[0], D=mine[1])
            for grids in (None, {}):
                self.assertEqual(self.read(deck, grids)[0],
                                 {**self.base, "hot:B": deck["hot:B"], "hot:D": deck["hot:D"]}, (mine, grids))

    def test_one_in_place_makes_them_all_yours_whatever_the_rest_did(self):
        self.base["hot:B"] = {"ms": self.at(64), "name": "Drop 1 (17.1)"}
        for by in (-self.LEAD, self.LEAD):
            for still in (0, 1, -1):
                for more in ({}, {"D": 20}):
                    deck = {**self.saved(by, **more), "hot:B": dict(self.base["hot:B"], ms=self.at(64) + still)}
                    want = {**deck, "hot:B": self.base["hot:B"]}
                    self.assertEqual(self.read(deck)[0], want, (by, still, more))

    def test_a_save_goes_back_without_a_grid(self):
        for by in (-self.LEAD, self.LEAD):
            deck = {k: dict(v, ms=v["ms"] + by) for k, v in self.base.items()}
            self.assertEqual(self.read(deck, grids={})[0], self.base, by)

    def test_a_save_that_puts_only_some_on_the_beat_goes_back_whole(self):
        """The move takes two cues off the beat and puts one that was a start late (or early) on it: a deck's save
        moves none of them, whichever way they went."""
        for by in (-self.LEAD, self.LEAD):
            self.base["hot:A"]["ms"] = self.at(32) - by
            deck = {k: dict(v, ms=v["ms"] + by) for k, v in self.base.items()}
            truth, w, got = self.read(deck)
            self.assertEqual((truth, got, w.get("mac")), (self.base, {}, None), by)

    def test_a_cue_by_the_songs_start_shows_the_save_too(self):
        """One cue moved the whole start and one stopped by the song's own start: a save, on any grid or none."""
        self.base = {"hot:A": {"ms": self.LEAD + 20, "name": "Intro (1.1)"}, "hot:D": {"ms": 41342, "name": "Mine"}}
        deck = {k: dict(v, ms=max(self.LEAD, v["ms"] - self.LEAD)) for k, v in self.base.items()}
        for grids in (None, {}):
            self.assertEqual(self.read(deck, grids=grids)[0], self.base)

    def test_a_save_by_a_little_more_than_the_songs_start_goes_back(self):
        """As one was seen on a file starting at 1,105 samples: 1,187 earlier, the first cue stopped by the start."""
        cues.CLOCK[REL] = 1105 / 44100
        self.base = {"hot:A": {"ms": 39, "name": "Intro (1.1)"}, "hot:C": {"ms": 28839, "name": "Drop 1 (17.1)"}}
        deck = {"hot:A": {"ms": 25, "name": "Intro (1.1)"}, "hot:C": {"ms": 28812, "name": "Drop 1 (17.1)"}}
        for grids in (None, {}):
            self.assertEqual(self.read(deck, grids, 44100.0)[0], self.base)

    def test_a_save_that_puts_every_cue_on_the_beat_is_kept(self):
        for by in (-self.LEAD, self.LEAD):
            right = {k: dict(v) for k, v in self.base.items()}
            self.base = {k: dict(v, ms=v["ms"] - by) for k, v in right.items()}
            truth, w, _ = self.read(right)
            self.assertEqual((truth, w.get("engine@LEXAR")), (right, None), by)
            self.base = right

    def test_the_decks_own_figure_where_the_songs_start_is_another(self):
        """A deck moves an MP3's cues by 2,292 samples whatever start The Crate measured of it (0 here, or 25 ms)."""
        for start in (0.0, 0.025057):
            for rate, ms in ((44100.0, 52), (48000.0, 48)):
                for by in (-ms, ms):
                    cues.CLOCK[REL] = start
                    deck = {k: dict(v, ms=v["ms"] + by + (k == "hot:D")) for k, v in self.base.items()}  # (rounding)
                    self.assertEqual(self.read(deck, rate=rate)[0], self.base, (start, rate, by))
            self.assertEqual(self.read(deck)[0], deck)  # (its rate unknown: as ever)

    def test_an_edit_is_never_taken_for_a_save(self):
        """Cues moved a beat, by amounts of their own, or on a song whose start isn't known: yours, as is a name, a
        colour, a new cue, one taken off or one moved half a beat beside a save."""
        self.base["hot:B"] = {"ms": self.at(64), "name": "Drop 1 (17.1)"}
        beat, lead = self.at(33) - self.at(32), self.LEAD
        for ds in ((-beat,) * 4, (-30,) * 4, (-lead - 4,) * 4, (lead + 4,) * 4, (-lead, -lead, -lead, 0),
                   (-60, -30, 20, 70)):
            deck = {k: dict(v, ms=v["ms"] + d) for (k, v), d in zip(self.base.items(), ds)}
            self.assertEqual(self.read(deck, rate=48000.0)[0], deck, ds)
        deck = self.saved(B=lead - beat // 2)
        self.assertEqual(self.read(deck, rate=48000.0)[0], {**self.base, "hot:B": deck["hot:B"]})
        early = {k: dict(v, ms=v["ms"] - lead) for k, v in self.base.items()}
        deck = {**early, "hot:C": {"ms": self.at(80) + 100, "name": "Cue 3"}}
        deck["hot:A"], deck["hot:D"] = dict(deck["hot:A"], name="Mine"), dict(deck["hot:D"], color="#e62828")
        self.assertEqual(self.read(deck)[0], {
            **self.base, "hot:A": dict(self.base["hot:A"], name="Mine"),
            "hot:D": dict(self.base["hot:D"], color="#e62828"), "hot:C": deck["hot:C"]})
        cues.CLOCK.clear()
        with mock.patch.object(cues, "apart", lambda rel: False):
            self.assertEqual(self.read(early, rate=48000.0)[0], early)

    def test_without_a_grid_your_new_cue_is_left_as_you_set_it(self):
        deck = {k: self.early(n, self.base[k]["name"]) for k, n in (("hot:A", 32), ("hot:D", 96), ("hot:G", 256))}
        truth, _, _ = self.read({**deck, "hot:B": self.early(64, "Cue 2")}, grids={})
        self.assertEqual(truth["hot:B"]["ms"], self.at(64) - self.LEAD)
        self.assertEqual({k: v for k, v in truth.items() if k != "hot:B"}, self.base)

    def test_a_cue_at_the_songs_start_goes_back_too(self):
        self.base["hot:A"] = {"ms": self.at(0), "name": "1.1Bars"}  # (49 ms: the deck can't put it before its 0)
        deck = {"hot:A": {"ms": self.LEAD, "name": "1.1Bars"}, "hot:D": self.early(96, "Build-up 1 (25.1)"),
                "hot:G": self.early(256, "Build-up 2 (65.1)")}
        truth, _, got = self.read(deck)
        self.assertEqual((truth, got), (self.base, {}))


class Seen(unittest.TestCase):
    """3: engineseen keeps when a deck last changed a track's cues, whatever else stamps the track since."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.usb = os.path.join(self.tmp.name, "app"), os.path.join(self.tmp.name, "LEXAR")
        os.makedirs(self.dir)
        os.makedirs(os.path.dirname(engineseen.db(self.usb)))
        con = sqlite3.connect(engineseen.db(self.usb))
        con.executescript("CREATE TABLE Information (id INTEGER, uuid TEXT, schemaVersionMajor INTEGER);"
                          "INSERT INTO Information VALUES (1, 'lib-1', 3);"
                          "CREATE TABLE Track (id INTEGER PRIMARY KEY, lastEditTime INTEGER);"
                          "CREATE TABLE PerformanceData (trackId INTEGER, quickCues BLOB, loops BLOB);"
                          "INSERT INTO Track VALUES (7, 1000);")
        con.execute("INSERT INTO PerformanceData VALUES (7, ?, ?)", (self.qc(b"cues as the deck left them"), b""))
        con.commit()
        con.close()

    def qc(self, body):
        return struct.pack(">I", len(body)) + zlib.compress(body)

    def change(self, sql, *args):
        con = sqlite3.connect(engineseen.db(self.usb))
        con.execute(sql, args)
        con.commit()
        con.close()

    def test_a_stamp_on_the_track_keeps_its_cues_time(self):
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0})
        self.change("UPDATE Track SET lastEditTime = 5000 WHERE id = 7")  # (The Crate writes its grid: stamped)
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0})
        self.change("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 7", self.qc(b"cues moved on the deck"))
        self.change("UPDATE Track SET lastEditTime = 6000 WHERE id = 7")
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 6000.0})

    def test_a_stick_made_again_starts_over(self):
        engineseen.note(self.dir, self.usb)
        self.change("UPDATE Track SET lastEditTime = 5000 WHERE id = 7")
        self.change("UPDATE Information SET uuid = 'lib-2'")
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 5000.0})

    def test_the_cue_read_goes_by_it(self):
        con = sqlite3.connect(engineseen.db(self.usb))
        con.executescript("ALTER TABLE Track ADD COLUMN path TEXT; ALTER TABLE Track ADD COLUMN isAnalyzed INTEGER;"
                          "ALTER TABLE PerformanceData ADD COLUMN trackData BLOB;"
                          "UPDATE Track SET path = '../Music/song.aiff', isAnalyzed = 1, lastEditTime = 5000;")
        con.execute("UPDATE PerformanceData SET quickCues = NULL, trackData = ?",
                    (b"\0\0\0\x08" + zlib.compress(struct.pack(">d", 44100.0)),))
        con.commit()
        con.close()
        with mock.patch("place.web", return_value="Music"), \
                mock.patch("layout.places", return_value={"song.aiff": "song.aiff"}):
            self.assertEqual(cues.engine_read(self.usb, ["song.aiff"])[0]["song.aiff"]["time"], 5000.0)
            self.assertEqual(cues.engine_read(self.usb, ["song.aiff"], None, {7: 1000.0})[0]["song.aiff"]["time"],
                             1000.0)

    def test_the_crates_own_cue_write_is_never_a_decks_edit(self):
        """The Crate puts cues on track 7 (Engine stamps it 5000; merge_copies keeps the old stamp): its time stays
        the deck's last edit, 1000, till the deck changes its cues."""
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0})
        self.change("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 7", self.qc(b"cues The Crate put in"))
        self.change("UPDATE Track SET lastEditTime = 5000 WHERE id = 7")
        engineseen.ours(self.dir, self.usb, [7])
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0})
        self.change("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 7", self.qc(b"cues kept, stamp kept"))
        engineseen.ours(self.dir, self.usb, [7])
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0})
        self.change("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 7", self.qc(b"cues moved on the deck"))
        self.change("UPDATE Track SET lastEditTime = 6000 WHERE id = 7")
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 6000.0})

    def test_a_row_put_back_keeps_its_old_rows_time_and_a_new_one_has_none(self):
        engineseen.note(self.dir, self.usb)
        for tid, at in ((8, 9000), (9, 9500)):
            self.change("INSERT INTO Track VALUES (?, ?)", tid, at)
            self.change("INSERT INTO PerformanceData VALUES (?, ?, ?)", tid, self.qc(b"put in by The Crate"), b"")
        engineseen.ours(self.dir, self.usb, {8: 7})
        engineseen.ours(self.dir, self.usb, [9], fresh=[9])
        self.assertEqual(engineseen.note(self.dir, self.usb), {7: 1000.0, 8: 1000.0, 9: 0.0})

    def test_engine_dj_opened_mid_run_gets_no_cues_and_says_so(self):
        deck = cues.Place("engine@LEXAR", "engine", {REL: {"cues": {}}}, True)
        problems, w = [], {"engine@LEXAR": {REL: {"hot:A": {"ms": 1000}}}}
        with mock.patch.object(cues, "engine_write") as wrote:
            self.assertEqual(cues.apply([deck], self.usb, w, self.dir, problems, lambda: False, lambda: True), set())
        wrote.assert_not_called()
        self.assertEqual(problems, ["the Prime 4 couldn't take the cues: Engine DJ is open on this Mac (they go next run)"])

    def test_the_cues_it_puts_on_engine_are_noted_as_its_own(self):
        deck = cues.Place("engine@LEXAR", "engine", {REL: {"cues": {}}}, True)
        deck.have[REL]["id"], deck.dir = 7, self.dir
        calls = []
        with mock.patch.object(cues, "engine_write", lambda *a: calls.append("write") or []), \
                mock.patch.object(engineseen, "note", lambda *a: calls.append("note")), \
                mock.patch.object(engineseen, "ours", lambda d, usb, tids: calls.append(("ours", d, tids))):
            done = cues.apply([deck], self.usb, {"engine@LEXAR": {REL: {"hot:A": {"ms": 1000}}}}, self.dir, [],
                              lambda: False, lambda: False)
        self.assertEqual((done, calls), ({"engine@LEXAR"}, ["note", "write", ("ours", self.dir, [7])]))

    def test_a_song_a_deck_saved_since_it_was_read_is_never_written_over(self):
        """cues.engine_write reads each song's cues again inside its write: one changed since the run read it (the
        Prime 4 saved it meanwhile) is left as the deck saved it, said, and read again next run; the others are
        written."""
        self.change("INSERT INTO Track VALUES (8, 1000)")
        self.change("INSERT INTO PerformanceData VALUES (8, NULL, NULL)")
        start = [tuple(r) for r in sqlite3.connect(engineseen.db(self.usb)).execute(
            "SELECT trackId, quickCues, loops FROM PerformanceData ORDER BY trackId")]
        have = {REL: {"id": 7, "qc": start[0][1], "lp": start[0][2], "rate": 44100.0, "cues": {}},
                "two.mp3": {"id": 8, "qc": None, "lp": None, "rate": 44100.0, "cues": {}}}
        deck = cues.Place("engine@LEXAR", "engine", have, True)
        deck.dir = self.dir
        saved = self.qc(b"cues the Prime 4 saved meanwhile")
        self.change("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 7", saved)
        self.change("UPDATE Track SET lastEditTime = 9000 WHERE id = 7")  # (the deck's save, stamped)
        w = {"engine@LEXAR": {REL: {"hot:A": {"ms": 1000}}, "two.mp3": {"hot:A": {"ms": 2000}}}}
        problems = []
        with mock.patch.object(cues, "engine_apply", lambda qc, lp, rate, want, off=0.0: (b"put", lp, [])):
            done = cues.apply([deck], self.usb, w, os.path.join(self.dir, "dj-backups"), problems,
                              lambda: False, lambda: False)
        rows = dict(sqlite3.connect(engineseen.db(self.usb)).execute("SELECT trackId, quickCues FROM PerformanceData"))
        self.assertEqual((rows[7], rows[8]), (saved, b"put"))  # (the deck's save stays; the other song written)
        self.assertEqual((done, w["engine@LEXAR"]), ({"engine@LEXAR"}, {"two.mp3": {"hot:A": {"ms": 2000}}}))
        self.assertEqual(problems, [f"{REL}: its cues changed on the USB's Engine library while saving; "
                                    "read again next run"])
        self.assertEqual(engineseen.note(self.dir, self.usb)[7], 9000.0)  # (the deck's edit, at its own time)

    def test_no_engine_library_no_times(self):
        self.assertEqual(engineseen.note(self.dir, os.path.join(self.tmp.name, "NONE")), {})
        self.assertEqual(engineseen.note("", self.usb), {})

    def test_an_older_deck_edit_loses_to_yours(self):
        """You Got Me: your Mac edits of the 21st, the deck's of the 20th; the deck's time is its own again."""
        base = {"hot:B": {"ms": 15447, "name": "Build-up 1 (10.1)", "color": "#c3af04"}}
        mine = {"ms": 15447, "name": "Build-up 1 (10.1)", "color": "#e62828"}
        deck = cues.project("engine", "hot:B", {"ms": 15447, "name": "Cue 2", "color": "#305aff"}, REL)
        got, _ = merged(base, {"mac": {"hot:B": mine}, "engine": {"hot:B": deck}}, mac_time=2.0, deck_time=1.0)
        self.assertEqual(cues.clean(got["hot:B"]), cues.clean(mine))


class Pads(unittest.TestCase):
    """4, 5: The Crate's own cues, through cues.sync (in-memory libraries, as test_cue_redo)."""
    R = test_cue_redo.Redo
    setUp, tearDown, sync, placed, due = R.setUp, R.tearDown, R.sync, R.placed, R.due

    def song(self, rel):
        return smartcues.load(self.dir)["songs"][rel]

    def hots(self, place, rel):
        return [(k, v["name"], v["ms"]) for k, v in sorted(place.cues(rel).items()) if v and k.startswith("hot:")]

    def mems(self, place, rel):
        return [v["name"] for k, v in place.cues(rel).items() if v and k.startswith("mem:")]

    def in_order(self, place, rel):
        ms = [v["ms"] for k, v in sorted(place.cues(rel).items()) if v and k.startswith("hot:")]
        self.assertEqual(ms, sorted(ms), self.hots(place, rel))

    def test_crate_cues_a_deck_shifted_are_still_the_crates(self):
        """Bones: its cues 51 ms later after the Prime 4 saved them; The Crate still knows them as its own."""
        self.addCleanup(cues.CLOCK.clear)
        cues.CLOCK["pure.mp3"] = OFF
        song = {"points": [{"id": "0", "s": at(13), "label": "Build-up"}], "put": ["0"], "bar": round(BAR, 4),
                "down": DOWN, "lead": 0}
        ms = cues.smart_clock("mac", "pure.mp3", 0)(at(13)) + cues.first("pure.mp3")
        named = {"hot:B": {"ms": ms, "name": smartedit.shown(song, song["points"][0])}}
        self.assertEqual(cues.smart_ours(song, "mac", "pure.mp3", named, named), {"hot:B": "0"})

    def shifted(self):
        """pure.mp3 cued by The Crate; then a run took in a deck's save of its cues, each 51 ms later (its MP3's start),
        into the shared cues and both libraries (Rise, Dec 21 16:20)."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed()
        self.addCleanup(cues.CLOCK.clear)
        cues.CLOCK["pure.mp3"] = OFF
        d, path = int(round(OFF * 1000)), os.path.join(self.dir, "cues-state.json")
        later = lambda c: {k: dict(v, ms=v["ms"] + d) for k, v in c.items() if v}  # noqa: E731
        state = cues.load(path, {})
        track = state["tracks"]["pure.mp3"]
        for k in [k for k, v in track.items() if isinstance(v, dict)]:
            track[k] = later(track[k])
        cues.save(path, state)
        for p in (mac, usb):
            p.have["pure.mp3"]["cues"] = later(p.cues("pure.mp3"))
        return mac, usb

    def truth(self):
        return cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"]["pure.mp3"]["truth"]

    def test_the_crates_cues_a_deck_saved_later_stay_where_the_deck_left_them(self):
        """Rise (Dec 22 14:03): a sync moved The Crate's cues that a deck's save had put 51 ms later back onto the
        bars, on 787 songs, with no tick. Known as The Crate's at that time, they stay there: only Put them back moves
        them, on his click."""
        mac, usb = self.shifted()
        truth, held = self.truth(), {p.name: dict(p.cues("pure.mp3")) for p in (mac, usb)}
        song = self.song("pure.mp3")
        self.assertEqual(len(cues.smart_ours(song, "mac", "pure.mp3", truth)), len(truth))  # (still The Crate's)
        self.assertEqual(cues.smart_fix(song, "mac", "pure.mp3", truth), {})
        self.sync([mac, usb])
        self.assertEqual(self.truth(), truth)
        for p in (mac, usb):
            self.assertEqual(p.cues("pure.mp3"), held[p.name], p.name)

    def test_a_rename_on_the_page_reaches_them_where_the_deck_left_them(self):
        mac, usb = self.shifted()
        truth = self.truth()
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        key, pid = next(iter(cues.smart_ours(song, "mac", "pure.mp3", truth).items()))
        self.assertEqual(smartedit.apply(data, [{"op": "rename", "f": "pure.mp3", "id": pid, "name": "vocal"}]), 1)
        smartcues.save(self.dir, data)
        self.sync([mac, usb])
        self.assertEqual((self.truth()[key]["name"], self.truth()[key]["ms"]), ("vocal", truth[key]["ms"]))
        self.assertEqual(mac.cues("pure.mp3")[key]["ms"], truth[key]["ms"])

    def test_a_move_on_the_page_still_takes_it_to_its_new_spot(self):
        mac, usb = self.shifted()
        truth = self.truth()
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        key, pid = next((k, pid) for k, pid in cues.smart_ours(song, "mac", "pure.mp3", truth).items()
                        if k.startswith("hot:"))
        self.assertEqual(smartedit.apply(data, [{"op": "move", "f": "pure.mp3", "id": pid, "s": at(25)}]), 1)
        smartcues.save(self.dir, data)
        self.sync([mac, usb])
        self.assertIn(int(round(at(25) * 1000)), [v["ms"] for v in self.truth().values()], self.truth())

    def test_a_part_filled_in_later_takes_its_place_in_song_order(self):
        """Ultraviolet: a part put on the one free pad (H) after the song was cued, out of order with the rest."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed()
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        song["points"].append({"id": "9", "s": at(5), "label": "Build-up"})
        song["fill"] = ["9"]
        smartcues.save(self.dir, data)
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertIn(int(at(5) * 1000), [ms for _, _, ms in self.hots(p, "pure.mp3")], self.hots(p, "pure.mp3"))
            self.in_order(p, "pure.mp3")

    def test_a_redo_that_frees_pads_puts_the_crates_memory_cues_on_them(self):
        """Let It Rock: ten parts, two of them memory cues for want of pads; the redo took two parts off the pads,
        and The Crate's memory cues stayed memory cues beside the empty pads."""
        self.rels = ["pure.mp3"]
        ten = [{"s": at(b), "label": l} for b, l in ((1, "Intro"), (9, "Build-up 1"), (17, "Drop 1"),
                                                    (33, "Breakdown 1"), (41, "Build-up 2"), (49, "Drop 2"),
                                                    (65, "Breakdown 2"), (73, "Build-up 3"), (81, "Drop 3"),
                                                    (97, "Outro"))]
        mac, usb = self.placed(old=ten)
        self.assertEqual(len(self.mems(mac, "pure.mp3")), 2, mac.cues("pure.mp3"))
        self.new = [p for p in ten if p["label"] not in ("Build-up 1", "Build-up 3")]
        self.due()
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertEqual(self.mems(p, "pure.mp3"), [], p.cues("pure.mp3"))
            self.assertEqual(len(self.hots(p, "pure.mp3")), 8, self.hots(p, "pure.mp3"))
            self.in_order(p, "pure.mp3")

    def test_your_own_cues_keep_their_pads_when_the_crates_move_up(self):
        self.rels = ["pure.mp3"]
        ten = [{"s": at(b), "label": l} for b, l in ((1, "Intro"), (9, "Build-up 1"), (17, "Drop 1"),
                                                    (33, "Breakdown 1"), (41, "Build-up 2"), (49, "Drop 2"),
                                                    (65, "Breakdown 2"), (73, "Build-up 3"), (81, "Drop 3"),
                                                    (97, "Outro"))]
        mac, usb = self.placed(old=ten)
        k = next(k for k, v in mac.cues("pure.mp3").items() if v and v["name"].startswith("Drop 2"))
        mac.have["pure.mp3"]["cues"][k] = dict(mac.cues("pure.mp3")[k], name="my drop")  # (yours now)
        self.sync([mac, usb])
        self.new = [p for p in ten if p["label"] not in ("Build-up 1", "Build-up 3")]
        self.due()
        self.sync([mac, usb])
        self.assertEqual(mac.cues("pure.mp3")[k]["name"], "my drop")


if __name__ == "__main__":
    unittest.main()
