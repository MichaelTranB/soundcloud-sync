"""Names for the hot cues you set on a deck without one (cuename.py, Michael, Dec 24): the part and the bar the deck
shows, only on cues with no name, never a change to a time, a colour or a name of yours; Undo and a name you took off
stay off. Run with the private Python (numpy):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cuename

Made-up sounds and libraries in temp folders: nothing of yours is read or written."""
import json, os, tempfile, time, unittest
from unittest import mock

import numpy as np

import beats, cuelearn, cuename, cues, dj, rekordbox_usb, safesync, smartcues, smartedit, tempo
from test_engine_sync import sound
from test_smartcues import Fake, fake_apply

try:
    import sqlalchemy
except ImportError:
    sqlalchemy = None

REL, TWIN = "song.flac", "song.mp3"
GRIDS = smartedit.grids
# 100 BPM, its first downbeat 1.252 s in, half a bar in front of it: the deck calls that short bar bar 1
GRID = {"bpm": 100.0, "bar": 2, "eng": 0.051, "first": -0.027, "lead": 0.048, "secs": 158.0}
AT = [1.252 + 2.4 * i for i in range(64)]
F = sound([(0, -16, -20, -20), (11, -10, -14, -8), (19, -3, -2, -5), (27, -17, -24, -20), (35, -10, -14, -8),
           (43, -3, -2, -5), (51, -14, -12, -25)], 64)
SPOTS = {"hot:A": 0, "hot:B": 8452, "hot:C": 27652, "hot:D": 46852, "hot:E": 66052, "hot:F": 85252, "hot:G": 104452,
         "hot:H": 123652}
NAMES = {"hot:A": "1.1 Bars", "hot:B": "Intro (4.1)", "hot:C": "Build-up 1 (12.1)", "hot:D": "Drop 1 (20.1)",
         "hot:E": "Breakdown 1 (28.1)", "hot:F": "Build-up 2 (36.1)", "hot:G": "Drop 2 (44.1)", "hot:H": "Outro (52.1)"}


def bare(*pads):
    return {k: {"ms": SPOTS[k]} for k in pads or SPOTS}


class Names(unittest.TestCase):
    def names(self, cues, grid=GRID, tpl="({bar})", **k):
        return cuename.names({"F": F, "at": AT}, cues, grid, grid["lead"], tpl=tpl, **k)

    def all(self):
        return {k: (ms / 1000, None, None, True) for k, ms in SPOTS.items()}

    def test_eight_cues_as_the_deck_counts(self):
        self.assertEqual(self.names(self.all()), NAMES)

    def test_no_bar_number(self):
        self.assertEqual(self.names(self.all(), tpl=None)["hot:D"], "Drop 1")

    def test_a_name_of_yours_is_no_open_one_and_counts(self):
        cues = {**self.all(), "hot:D": (46.852, "Drop", None, False)}
        got = self.names(cues)
        self.assertNotIn("hot:D", got)
        self.assertEqual(got["hot:G"], "Drop 2 (44.1)")

    def test_a_cue_you_only_coloured_counts_as_its_part(self):
        """A red "20.1" of yours is a Drop, as Learn reads it: the next one is Drop 2."""
        for color, want in (("#e62828", "Drop 2 (44.1)"), ("#305aff", "Drop 1 (44.1)"), (None, "Drop 1 (44.1)")):
            got = self.names({"hot:D": (46.852, "20.1", color, False), "hot:G": (104.452, None, None, True)})
            self.assertEqual(got, {"hot:G": want}, color)

    def test_a_cue_alone_is_told_by_what_starts_there(self):
        want = {k: nm.split(" ")[0] for k, nm in NAMES.items() if k != "hot:A"}
        for k in want:
            self.assertEqual(self.names({k: self.all()[k]})[k].split(" ")[0], want[k], k)

    def test_a_drop_that_rises_again_within_8_bars_is_the_build_up(self):
        flat = np.zeros((40, F.shape[1]))
        up = flat.copy()
        up[16:, 0] = 1.0  # (a little louder from bar 17)
        for bars, d, got in ((up, 16, "Build-up"), (flat, 16, "Drop"), (up, 24, "Drop"), (-up, 16, "Drop")):
            self.assertEqual(cuename.rising(bars, [8, d], ["Drop", "Drop"]), [got, "Drop"])
        self.assertEqual(cuename.rising(up, [8, 16], ["Drop", "Drop"], {8: "Drop"})[0], "Drop")  # (yours stays)

    def test_a_song_that_starts_on_the_beat(self):
        where = cuename.counter({"bpm": 100.0, "bar": 0, "first": 0.0, "lead": 0, "eng": 0.0}, 0)
        self.assertEqual((where(0.0), where(2.4), where(3.0)), ((1, 1), (2, 1), (2, 2)))
        # (its first beat a hair before the file's start on Engine's clock)
        where = cuename.counter({"bpm": 120.0, "bar": 0, "first": -0.028, "lead": 0.048, "eng": 0.0512}, 0.048)
        self.assertEqual((where(0.05), where(2.05)), ((1, 1), (2, 1)))


class Sync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for n in (REL, TWIN):
            open(os.path.join(self.src, n), "wb").close()
        self.heard = mock.Mock(side_effect=lambda *a: {"F": F, "at": AT})
        for what, name, to in ((cues, "apply", fake_apply), (smartcues, "analyse", self.heard),
                               (cues, "gather", lambda *a, **k: (self.places, [], [])),
                               (cues, "smart_find", lambda dir, src, rels, places, budget, data=None, **k: data),
                               (smartedit, "grids", lambda d, **k: {r: {"grid": GRID} for r in (REL, TWIN)}),
                               (cuelearn, "pssi_of", lambda src, rels: {})):
            p = mock.patch.object(what, name, to)
            p.start()
            self.addCleanup(p.stop)
        self.mac, self.deck, self.usb = (Fake(n, k, {REL: {}}) for n, k in (("mac", "mac"), ("engine@X", "engine"),
                                                                             ("usbanlz@X", "usbanlz")))
        self.places = [self.mac, self.deck, self.usb]

    def run_sync(self, names=True, smart=False, **k):
        return cues.sync(self.dir, self.src, "", rels=[REL], smart=smart, keep=True, is_open=lambda: False, names=names, **k)

    def on(self, place, key):
        return (place.cues(REL) or {}).get(key) or {}

    def names(self, place=None):
        return {k: v.get("name") for k, v in (place or self.mac).cues(REL).items()}

    def state(self):
        return cues.load(os.path.join(self.dir, "cues-state.json"), {})

    def known(self):
        """The decks read once before, with a cue of yours in the song."""
        for p in self.places:
            p.have[REL]["cues"]["mem:500"] = {"ms": 500, "name": "mine"}
        self.run_sync()

    def set(self, *pads, **more):
        for k, v in bare(*pads).items():
            self.deck.have[REL]["cues"][k] = {**v, **more}

    def test_new_cues_get_names_everywhere_and_nothing_else_changes(self):
        self.known()
        self.set()
        out = self.run_sync()
        self.assertIn("8 cues named", out["line"])
        self.assertEqual({k: v for k, v in self.names().items() if k != "mem:500"}, NAMES)
        for k, ms in SPOTS.items():
            self.assertEqual(self.on(self.deck, k).get("name"), NAMES[k])
            self.assertLessEqual(abs(self.on(self.mac, k)["ms"] - ms), 60)
            self.assertEqual(self.on(self.deck, k)["ms"], ms)
        self.assertEqual(self.on(self.mac, "mem:500"), {"ms": 500, "name": "mine"})
        was = json.dumps([p.have for p in self.places], sort_keys=True)
        self.heard.reset_mock()
        self.assertNotIn("named", self.run_sync()["line"] or "")  # (once: the next run has nothing to do)
        self.assertEqual(json.dumps([p.have for p in self.places], sort_keys=True), was)
        self.heard.assert_not_called()

    def test_a_cue_a_hair_before_the_start_is_the_start(self):
        """The deck snapped Cue 1 to a beat 0.8 ms before the song ("KAI WACHI - Summer Love"): 0, never below."""
        pads = cues.quick_build([("Cue 1", -35.8, bytes((255, 1, 2, 3))), ("Cue 2", 423360.0, bytes((255, 1, 2, 3)))] +
                                [("", -1.0, bytes(4))] * 6, cues.EMPTY_TAIL)
        got = cues.engine_cues(pads, None, 44100, REL)
        self.assertEqual({k: v["ms"] for k, v in got.items()}, {"hot:A": 0, "hot:B": 9600})

    def twin(self, *rels, **k):
        return cues.sync(self.dir, self.src, "", rels=list(rels) or [TWIN], smart=False, keep=True,
                         is_open=lambda: False, names=True, **k)

    def pads(self, start, samples):
        """What Engine's library reads as with this start: the deck's own spots, in samples."""
        cues.CLOCK[TWIN] = start / 44100
        return cues.engine_cues(cues.quick_build([(n, x, bytes((255, 1, 2, 3))) for n, x in samples] +
                                                 [("", -1.0, bytes(4))] * (8 - len(samples)), cues.EMPTY_TAIL),
                                None, 44100, TWIN)

    def test_a_start_measured_anew_moves_nothing_on_the_deck(self):
        """An MP3's start was the header's (2257 samples) and is measured later (1105): the deck's cues are where they
        were, on the beats; the other libraries follow them, and the next run has nothing to do."""
        self.addCleanup(cues.CLOCK.clear)
        spots = [("Build", 27652 * 44.1), ("Drop", 46852 * 44.1)]
        for p in self.places:
            p.have = {TWIN: {"cues": {}}}
        self.mac.have[TWIN]["cues"]["mem:500"] = {"ms": 500, "name": "mine"}
        cues.CLOCK[TWIN] = 2257 / 44100
        self.twin()
        self.deck.have[TWIN]["cues"].update(self.pads(2257, spots))
        self.twin()
        self.assertEqual(self.mac.cues(TWIN)["hot:B"]["ms"], 46903)
        self.deck.have[TWIN]["cues"].update(self.pads(1105, spots))
        self.twin()
        for k, (_, x) in zip(("hot:A", "hot:B"), spots):
            self.assertLessEqual(abs(cues.eng_pos(self.deck.cues(TWIN)[k]["ms"], 44100, 1105 / 44100) - x), 23)
            self.assertEqual(self.mac.cues(TWIN)[k]["ms"], self.deck.cues(TWIN)[k]["ms"])
            self.assertEqual(self.usb.cues(TWIN)[k]["ms"], self.deck.cues(TWIN)[k]["ms"])
        self.assertFalse(self.twin()["line"])

    def saved(self, start, ms, early=0.0):
        """The deck's cues at `ms`, all saved again `early` ms earlier, read with this start (samples)."""
        self.deck.have[TWIN] = {"cues": self.pads(start, [("mine", cues.eng_pos(v - early, 44100, start / 44100))
                                                           for v in ms])}

    def three(self, late=0.0, start=2257):
        """An MP3 with three cues of yours set on the deck, the last `late` ms off the beat, all in step."""
        self.addCleanup(cues.CLOCK.clear)
        for p in self.places:
            p.have = {TWIN: {"cues": {}}}
        self.mac.have[TWIN]["cues"]["mem:500"] = {"ms": 500, "name": "mine"}
        self.saved(start, [])
        self.twin()
        at = [t * 1000 for t, _ in beats.times(GRID)]
        ms = [at[40], at[80], at[120] + late]
        self.saved(start, ms)
        self.twin()
        return ms, {k: v["ms"] for k, v in self.mac.cues(TWIN).items()}

    def test_a_deck_save_moves_none_of_your_cues_even_one_off_the_beat(self):
        """The deck saved all three a start earlier. One was off the beat and lands on it by that: still the deck's
        save, not a move of yours, and it goes back with the others."""
        lead = 2257 / 44.1
        for late in (0, lead):
            with self.subTest(late=late):
                self.setUp()
                ms, was = self.three(late)
                self.saved(2257, ms, lead)
                self.twin()
                for p in self.places:
                    for k, v in p.cues(TWIN).items():
                        self.assertLessEqual(abs(v["ms"] - was[k]), 1, (p.name, k))

    def test_a_song_not_read_on_the_deck_keeps_its_start(self):
        """Its start is measured anew in a run that couldn't read it on the deck (or knew no start for it): the start it
        was last read with counts, so nothing is taken for a save of the deck's, and a real one is still put right."""
        lead = 2257 / 44.1
        ms, was = self.three()
        spots = [("mine", cues.eng_pos(v, 44100, 2257 / 44100)) for v in ms]
        cues.CLOCK[TWIN] = 1105 / 44100
        self.deck.have.pop(TWIN)
        self.twin()
        self.assertEqual(self.state()["starts"]["engine@X"], {TWIN: 51})
        self.deck.have[TWIN] = {"cues": self.pads(1105, spots)}
        self.twin()
        for k, (_, x) in zip(("hot:A", "hot:B", "hot:C"), spots):  # (the deck's own spots, not a start later)
            self.assertLessEqual(abs(cues.eng_pos(self.deck.cues(TWIN)[k]["ms"], 44100, 1105 / 44100) - x), 23, k)
        self.setUp()
        ms, was = self.three()
        cues.CLOCK.clear()
        self.deck.mp3 = {TWIN: self.deck.have.pop(TWIN)}
        self.twin()
        self.deck.mp3 = {}
        self.saved(2257, ms, lead)
        self.twin()
        for k, v in self.mac.cues(TWIN).items():
            self.assertLessEqual(abs(v["ms"] - was[k]), 1, k)

    def test_an_mp3_kept_apart_stays_so_over_a_run_without_it(self):
        """A whole run in which the deck's library didn't show the song: its old cues are old all the same."""
        with mock.patch.object(cues, "crate", lambda src: [REL, TWIN]):
            go = lambda: cues.sync(self.dir, self.src, "", rels=None, smart=False, keep=True,  # noqa: E731
                                   is_open=lambda: False, names=True)
            self.apart()
            for p in self.places:
                p.have[REL] = {"cues": {"hot:A": {"ms": 60, "name": "mine"}}}
            go()
            go()
            mp3, self.deck.mp3 = self.deck.mp3, {}
            go()
            self.assertEqual(self.state()["apart"]["engine@X"], [TWIN])
            self.deck.mp3 = mp3
            rel = self.deck.have[REL]
            self.joins()
            self.deck.have[REL] = rel
            self.assertNotIn("named", go()["line"] or "")
            self.assertEqual({v.get("name") for v in self.deck.cues(TWIN).values()}, {None})
            self.assertEqual(self.state()["apart"]["engine@X"], [])

    def test_two_usbs_each_know_their_own_songs(self):
        """An older state, two USBs with Engine: the MP3 joins the first one's, then the second's. What only the second
        had is no less old for that."""
        other = Fake("engine@Y", "engine", {REL: {}})
        self.addCleanup(cues.CLOCK.clear)
        for p in (self.mac, self.usb):
            p.have = {REL: {"cues": {}}, TWIN: {"cues": {}}}
        for p in (self.deck, other):
            p.have = {REL: {"cues": {"hot:A": {"ms": 60, "name": "mine"}}}}
            p.mp3 = {TWIN: {"cues": {"hot:C": {"ms": 27652}}}}
        other.mp3[TWIN]["cues"]["hot:E"] = {"ms": 66052}

        def go(engine):
            self.places = [self.mac, engine, self.usb]
            return self.twin(REL, TWIN)["line"] or ""
        go(self.deck)
        go(other)
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": self.state()["tracks"]})
        cues.CLOCK[TWIN] = 0.051
        for p in (self.deck, other):
            p.have[TWIN] = {"cues": {k: {"ms": v["ms"] + 51} for k, v in p.mp3[TWIN]["cues"].items()}}
            p.mp3 = {}
        for p in (self.deck, other):
            self.assertNotIn("named", go(p), p.name)
        self.assertEqual({k: v.get("name") for k, v in other.cues(TWIN).items()}, {"hot:C": None, "hot:E": None})

    def apart(self):
        """An MP3 of whose start nothing is known, with cues you once set on the deck and never named."""
        self.addCleanup(cues.CLOCK.clear)
        self.mac.have, self.usb.have, self.deck.have = {TWIN: {"cues": {}}}, {TWIN: {"cues": {}}}, {}
        self.deck.mp3 = {TWIN: {"cues": {k: {"ms": ms} for k, ms in SPOTS.items() if ms > 100}}}

    def joins(self):
        """Its start is known from now on: Engine is in step with it."""
        cues.CLOCK[TWIN] = 0.051
        self.deck.have = {TWIN: {"cues": {k: {"ms": v["ms"] + 51} for k, v in self.deck.mp3[TWIN]["cues"].items()}}}
        self.deck.mp3 = {}

    def test_old_cues_of_an_mp3_that_joins_engine_are_not_new(self):
        for old in (False, True):
            with self.subTest(state_from_before=old):
                self.apart()
                self.twin()
                self.twin()
                if old:  # (a state no run of this version has been in)
                    st = {k: v for k, v in self.state().items() if k not in ("met", "apart", "starts")}
                    cues.save(os.path.join(self.dir, "cues-state.json"), st)
                self.joins()
                out = self.twin()
                self.assertNotIn("named", out["line"] or "")
                self.assertEqual({v.get("name") for v in self.deck.cues(TWIN).values()}, {None})
                self.assertEqual(len(self.mac.cues(TWIN)), 7)  # (they come in all the same)
                self.deck.have[TWIN]["cues"]["hot:A"] = {"ms": 4000}  # (one set there since: new)
                self.assertIn("1 cue named", self.twin()["line"])
                cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {}})
                cues.save(os.path.join(self.dir, "cues-history.json"), [])  # (else: a name you took off there)
                cues.CLOCK.clear()

    def test_a_song_new_in_the_library_brings_old_cues(self):
        """Added with cues without names from before: they stay so; those set after that run are named."""
        self.known()
        for p in self.places:
            p.have[TWIN] = {"cues": {}}
        cues.CLOCK[TWIN] = 0.0
        self.addCleanup(cues.CLOCK.clear)
        self.mac.have[TWIN]["cues"]["hot:D"] = {"ms": 46852}
        self.assertNotIn("named", self.twin(REL, TWIN)["line"])
        self.assertEqual(self.mac.cues(TWIN)["hot:D"].get("name"), None)
        self.mac.have[TWIN]["cues"]["hot:C"] = {"ms": 27652}
        self.assertIn("1 cue named", self.twin(REL, TWIN)["line"])

    def test_a_song_just_copied_to_the_deck_gets_its_first_cues_named(self):
        """New in the library, on the USB's Engine from the next run on, its start measured by then: what you set there
        in between is new."""
        self.known()
        self.addCleanup(cues.CLOCK.clear)
        self.mac.have[TWIN] = {"cues": {}}
        self.twin(REL, TWIN)
        cues.CLOCK[TWIN] = 0.051
        self.deck.have[TWIN] = {"cues": {"hot:D": {"ms": 46852}}}
        self.assertIn("1 cue named", self.twin(REL, TWIN)["line"])

    def test_a_run_on_some_songs_forgets_no_other(self):
        """The cue editor's run on one song: the others are known as before."""
        self.known()
        for p in self.places:
            p.have[TWIN] = {"cues": {}}
        cues.CLOCK[TWIN] = 0.0
        self.addCleanup(cues.CLOCK.clear)
        self.twin()
        self.assertEqual(self.state()["met"], sorted([REL, TWIN]))
        self.set("hot:D")
        self.assertIn("1 cue named", self.run_sync()["line"])

    def test_an_mp3_whose_start_is_measured(self):
        """The Prime 4 counts an MP3's time from another start (here 51 ms): the same spot all the same."""
        for p in self.places:
            p.have = {TWIN: {"cues": {}}}
        cues.CLOCK[TWIN] = 0.051
        self.addCleanup(cues.CLOCK.clear)
        self.mac.have[TWIN]["cues"]["mem:500"] = {"ms": 500, "name": "mine"}
        go = lambda: cues.sync(self.dir, self.src, "", rels=[TWIN], smart=False, keep=True,  # noqa: E731
                               is_open=lambda: False, names=True)
        go()
        there = {**SPOTS, "hot:A": 51}  # (the deck's own start of the song)
        self.deck.have[TWIN]["cues"].update({k: {"ms": ms} for k, ms in there.items()})
        for _ in range(3):
            go()
            for p in self.places:
                got = p.cues(TWIN)
                self.assertEqual({k: got[k].get("name") for k in SPOTS}, NAMES, p.name)
            self.assertEqual({k: self.deck.cues(TWIN)[k]["ms"] for k in SPOTS}, there)

    def test_an_mp3_kept_apart_from_the_deck_is_left(self):
        self.assertIsNone(cues.project("engine", "hot:D", {"ms": 46852, "name": "Drop"}, TWIN))

    def test_off_names_nothing(self):
        self.known()
        self.set()
        self.run_sync(names=False)
        self.assertEqual({v for k, v in self.names().items() if k != "mem:500"}, {None})

    def test_yours_loops_and_colours_stay(self):
        self.known()
        self.set("hot:A", "hot:C", "hot:D")
        d = self.deck.have[REL]["cues"]
        d["hot:C"] = {"ms": 27652, "name": "sing here", "color": "#e62828"}
        d["hot:D"] = {"ms": 46852, "color": "#28e214"}
        d["hot:E"] = {"ms": 66052, "end": 70852}
        self.run_sync()
        got = self.mac.cues(REL)
        self.assertEqual((got["hot:C"]["name"], got["hot:C"]["color"]), ("sing here", "#e62828"))
        self.assertEqual((got["hot:D"]["name"], got["hot:D"]["color"]), ("Drop 1 (20.1)", "#28e214"))
        self.assertFalse(got["hot:E"].get("name"))
        self.assertEqual(got["hot:E"]["end"] - got["hot:E"]["ms"], 4800)

    def test_older_ones_only_when_asked(self):
        self.set("hot:D")
        self.run_sync(names=False)
        self.run_sync()
        self.assertFalse(self.names()["hot:D"])
        self.run_sync(names="all")
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")

    def test_a_cue_added_later_renumbers_nothing(self):
        """The song is yours (yourwork.py): the new cue gets its name, no name that's there is numbered anew."""
        self.known()
        self.set("hot:G")
        self.run_sync()
        self.assertEqual(self.names()["hot:G"], "Drop 1 (44.1)")
        self.set("hot:D")
        self.run_sync()
        self.assertEqual((self.names()["hot:D"], self.names()["hot:G"]), ("Drop 1 (20.1)", "Drop 1 (44.1)"))
        self.mac.have[REL]["cues"]["hot:G"]["name"] = "BIG ONE"
        self.run_sync()
        self.set("hot:C")
        self.run_sync()
        self.assertEqual((self.names()["hot:C"], self.names()["hot:G"]), ("Build-up 1 (12.1)", "BIG ONE"))

    def test_a_cue_waiting_for_your_go_is_left(self):
        """Two apps moved the same cue: it waits for your Go, and no name goes over either edit."""
        self.set("hot:D")
        self.run_sync(names=False)
        self.mac.have[REL]["cues"]["hot:D"], self.deck.have[REL]["cues"]["hot:D"] = {"ms": 49252}, {"ms": 44452}
        with mock.patch.object(cues, "GUARD", safesync.Guard()):
            self.run_sync(names="all")
            self.assertEqual(cues.GUARD.held, {(REL, "hot:D")})
        self.assertEqual((self.on(self.mac, "hot:D"), self.on(self.deck, "hot:D")), ({"ms": 49252}, {"ms": 44452}))

    def test_a_name_waiting_for_your_go_is_not_renumbered(self):
        self.known()
        self.set("hot:G")
        self.run_sync()
        self.assertEqual(self.names()["hot:G"], "Drop 1 (44.1)")
        self.mac.have[REL]["cues"]["hot:G"]["ms"], self.deck.have[REL]["cues"]["hot:G"]["ms"] = 109252, 99652
        was = dict(self.on(self.mac, "hot:G")), dict(self.on(self.deck, "hot:G"))
        self.set("hot:D")
        with mock.patch.object(cues, "GUARD", safesync.Guard()):
            self.run_sync()
            self.assertEqual(cues.GUARD.held, {(REL, "hot:G")})
        self.assertEqual((self.on(self.mac, "hot:G"), self.on(self.deck, "hot:G")), was)
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")  # (the new one is named all the same)

    def test_undo_takes_the_names_off_and_they_stay_off(self):
        self.known()
        self.set("hot:C", "hot:D")
        self.run_sync()
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for _ in range(2):
            for p in self.places:
                for k in ("hot:C", "hot:D"):
                    self.assertFalse(self.on(p, k).get("name"), (p.name, k))
            self.assertEqual(self.on(self.deck, "hot:D")["ms"], 46852)
            self.run_sync()

    def test_undo_of_a_later_name_keeps_the_earlier_one_the_crates(self):
        """A drop set in front of a named one gets its name, "Drop 1" beside it stays as it is; Undo takes the new name
        off and leaves the first The Crate's, no name of yours."""
        self.smart()
        self.known()
        self.set("hot:G")
        self.run_sync(smart="all")
        first = self.state()["labels"][REL]["gave"]
        self.set("hot:D")
        self.run_sync(smart="all")
        self.assertEqual((self.names()["hot:G"], self.names()["hot:D"]), ("Drop 1 (44.1)", "Drop 1 (20.1)"))
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        note, songs = self.state()["labels"][REL], smartcues.load(self.dir)["songs"]
        self.assertEqual(note["gave"], first)
        self.assertEqual(note["leave"], [self.on(self.mac, "hot:D")["ms"]])
        for one in (songs[REL], songs[TWIN]):
            self.assertIn(first["hot:G"], one["labeled"][REL])
        for _ in range(2):
            self.assertEqual((self.names()["hot:G"], self.names()["hot:D"]), ("Drop 1 (44.1)", None))
            self.run_sync(smart="all")
        self.assertIsNone({c["pad"]: c.get("name") for c in cuelearn.yours(self.dir, REL)}["hot:G"])
        self.deck.have[REL]["cues"]["hot:D"].update(name="Drop", color="#e62828")  # (yours now)
        self.set("hot:C")
        self.run_sync(smart="all")
        self.assertEqual((self.names()["hot:D"], self.names()["hot:G"]), ("Drop", "Drop 1 (44.1)"))

    def test_the_sheet_counts_the_names_first(self):
        """"What will change" (preview): the cues the sync then names, with no song listened to and nothing kept."""
        def counting(places, usb, writes, backups, problems, is_open):
            done = ({p.name for p in places if writes.get(p.name) and p.writable} if cues.DRY
                    else fake_apply(places, usb, writes, backups, problems, is_open))
            cues.WROTE.update((rel, k) for n in done for rel, ks in writes[n].items() for k in ks)
            return done

        def count(new, all):
            with mock.patch.object(dj, "options", lambda d: {**dj.DEFAULTS, "cueNames": new, "cueNamesAll": all}), \
                    mock.patch.object(dj.otherdj, "active", lambda d: []):
                job = dj.cue_job(self.dir, self.src, "", [REL])
            return cues.preview(self.dir, self.src, "", is_open=lambda: False, **cues.chosen(job))["cues"]

        def kept():
            files = {n: open(os.path.join(self.dir, n), "rb").read() for n in os.listdir(self.dir)
                     if os.path.isfile(os.path.join(self.dir, n))}
            return files, json.dumps([p.have for p in self.places], sort_keys=True)
        self.smart()
        self.set("hot:B", "hot:D")
        self.run_sync(names=False)  # (two from before this feature)
        self.set("hot:G")
        with mock.patch.object(cuename.Namer, "song", lambda *a, **k: {}):
            self.run_sync()  # (and a new one, in every library by now, whose name waits for a later run)
        was = kept()
        with mock.patch.object(cues, "apply", counting):
            self.assertEqual([count(*o) for o in ((False, False), (False, True), (True, False), (True, True))], [0, 0, 1, 3])
            self.assertEqual(kept(), was)
            self.heard.assert_not_called()
            dry = set(cues.WROTE)
            self.run_sync(names="all")
            self.assertEqual(set(cues.WROTE), dry)
            self.assertEqual(count(True, True), 0)

    def test_a_song_only_the_crate_analysed(self):
        """No rekordbox or deck grid: The Crate's own, the one the decks play it with, names its cues all the same."""
        own = {k: v for k, v in GRID.items() if k != "eng"}
        path = os.path.join(self.src, REL)
        song = {"rel": REL, "size": 0, "mtime": int(os.stat(path).st_mtime), "own_grid": own}
        with mock.patch.object(rekordbox_usb, "mac", lambda *a, **k: {}):
            note = tempo.settle({"dir": self.dir, "src": self.src, "songs": [song]})[0]
        self.assertIsNone(tempo.grid_said(note, song))
        self.assertEqual({r: (smartedit.on(e, path), smartedit.gridtag(e, path)) for r, e in GRIDS(self.dir).items()},
                         {REL: ({}, "")})  # (no settled one: everything else goes on as before)
        self.known()
        self.set("hot:D")
        with mock.patch.object(smartedit, "grids", GRIDS):
            self.assertEqual(cues.off_beat(REL, {"hot:D": {"ms": 46852 + 47}, "hot:G": {"ms": 104452}}, 47, self.dir), ["hot:D"])
            with open(path, "wb") as f:
                f.write(b"x")  # (another file since: its grid isn't this one's)
            self.run_sync()
            self.assertFalse(self.names()["hot:D"])
            open(path, "wb").close()
            os.utime(path, (song["mtime"], song["mtime"]))
            self.run_sync()
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")
        self.assertEqual(self.heard.call_args.args[2], own)

    def test_a_name_you_take_off_stays_off(self):
        self.known()
        self.set("hot:D")
        self.run_sync()
        self.mac.have[REL]["cues"]["hot:D"].pop("name")
        for _ in range(3):
            self.run_sync()
            self.assertFalse(self.on(self.mac, "hot:D").get("name"))
            self.assertFalse(self.on(self.deck, "hot:D").get("name"))

    def test_set_again_on_the_deck_is_named_again(self):
        self.known()
        self.set("hot:D")
        self.run_sync()
        self.deck.have[REL]["cues"]["hot:D"] = {"ms": 46852}  # (the deck writes a cue over: "Cue 4" again)
        self.run_sync()
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")

    def test_rekordbox_open_gets_its_names_later(self):
        self.known()
        self.set("hot:D")
        self.mac.writable = False
        self.run_sync()
        self.assertEqual(self.on(self.deck, "hot:D")["name"], "Drop 1 (20.1)")
        self.mac.writable = True
        self.run_sync()
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")

    def test_a_name_you_type_while_the_filled_one_waits_wins_everywhere(self):
        """rekordbox was open, so the name The Crate gave isn't in it yet, and you type your own there."""
        self.known()
        self.set("hot:D")
        self.run_sync()
        self.mac.writable = False
        self.set("hot:G")
        self.run_sync()
        self.assertEqual((self.on(self.mac, "hot:G"), self.on(self.deck, "hot:G")["name"]), ({}, "Drop 2 (44.1)"))
        self.mac.have[REL]["cues"]["hot:G"] = {"ms": 104452, "name": "BIG ONE", "at": time.time()}
        for open_ in (True, False, False):
            self.mac.writable = not open_
            self.run_sync()
        self.assertEqual({p.name: self.on(p, "hot:G")["name"] for p in self.places if p.kind != "usbanlz"},
                         {"mac": "BIG ONE", "engine@X": "BIG ONE"})
        self.assertEqual({self.on(p, "hot:G")["ms"] for p in self.places}, {104452})

    def test_a_filled_name_never_wins_over_what_you_did_since(self):
        """A name filled in is The Crate's change: in the history as that, the spot, colour and pad left as they were,
        and a move you made on a library not in at the time (older than the naming) still goes everywhere."""
        self.known()
        self.set("hot:D")
        stick, self.places = self.usb, [self.mac, self.deck]
        self.run_sync()
        hist = cues.load(os.path.join(self.dir, "cues-history.json"), [])[-1]
        self.assertTrue(hist["labels"][REL])
        self.assertEqual(self.on(self.deck, "hot:D"), {"ms": 46852, "name": "Drop 1 (20.1)"})
        self.places = [self.mac, self.deck, stick]
        self.run_sync()
        stick.have[REL]["cues"]["hot:D"] = {"ms": 47000}
        for _ in range(2):
            self.run_sync()
            self.assertEqual({p.name: self.on(p, "hot:D")["ms"] for p in self.places}, dict.fromkeys(
                [p.name for p in self.places], 47000))
        self.assertEqual(self.on(self.mac, "hot:D")["name"], "Drop 1 (20.1)")

    def test_a_song_that_cant_be_read_is_left_after_three_tries(self):
        self.known()
        self.set("hot:D")
        self.heard.side_effect = OSError("no sound")
        for _ in range(5):
            self.run_sync()
        self.assertEqual(self.heard.call_count, cuename.TRIES)
        self.assertFalse(self.names()["hot:D"])

    def test_no_time_left_waits_for_the_next_run(self):
        self.known()
        self.set("hot:D")
        real = cuename.time.time
        with mock.patch.object(cuename.Namer, "song", lambda *a, **k: {}):  # (what a run out of time gives)
            self.run_sync()
        self.assertIs(cuename.time.time, real)
        self.run_sync()
        self.assertEqual(self.names()["hot:D"], "Drop 1 (20.1)")

    def smart(self, **kw):
        """The song and its copy had smart cues at two of these very spots, under the same names; taken off since."""
        gone = [[27.652, "Build-up 1 (12.1)"], [27.652, "Build-up"], [85.252, "Build-up 2 (36.1)"], [85.252, "Breakdown"]]
        rec = {"points": [], "gone": gone, "bar": 2.4, "lead": 0.048, "v": smartcues.VERSION, "off": True, "placed": 0,
               "done": ["mac", "engine@X", "usbanlz@X", "truth"], **kw}
        smartcues.save(self.dir, {"songs": {REL: dict(rec), TWIN: json.loads(json.dumps(rec))}, "since": 0})

    def test_never_taken_for_the_crates_own(self):
        self.smart()
        self.known()
        self.set()
        for _ in range(3):
            self.run_sync(smart="all")
            self.assertEqual({k: v for k, v in self.names().items() if k != "mem:500"}, NAMES)
            self.assertEqual(set(self.deck.cues(REL)) - {"mem:500"}, set(SPOTS))
        songs = smartcues.load(self.dir)["songs"]
        have = {k: v for k, v in self.mac.cues(REL).items() if k in SPOTS}
        for one in (songs[REL], songs[TWIN]):
            self.assertEqual(cues.smart_ours(one, "mac", REL, have), {})
            self.assertEqual(cues.smart_ours(one, "usbanlz", REL, bare()), {})

    def test_learn_takes_the_spot_never_the_guess(self):
        self.known()
        self.set("hot:D")
        self.run_sync()
        yours = {c["pad"]: c.get("name") for c in cuelearn.yours(self.dir, REL)}
        self.assertEqual(yours["hot:D"], None)
        self.assertNotIn(REL, cuelearn.others(self.dir))


class OnlyTheName(unittest.TestCase):
    """A name put on a cue that is there already changes its name: its spot stays to the last sample, and its colour
    as that app saved it. A cue you moved or coloured anew is written as ever."""
    RATE = 44100

    def test_engine(self):
        red, yellow = bytes((255, 0xea, 0x4b, 0x4b)), bytes((255, 0xf4, 0xd3, 0x38))
        pads = [["Cue 1", -35.8, yellow], ["Cue 2", 100000.5, red], ["", 200000.25, bytes(4)]] + \
            [["", -1.0, bytes(4)] for _ in range(5)]
        loops = [["", 300000.7, 400000.3, 1, 1, red]] + [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(7)]
        qc, lp = cues.quick_build(pads, cues.EMPTY_TAIL), cues.loops_build(loops)
        have = cues.engine_cues(qc, lp, self.RATE)
        loop = next(k for k in have if k.startswith("mem:"))
        qc2, lp2, _ = cues.engine_apply(qc, lp, self.RATE, {k: dict(v, name="N") for k, v in have.items()})
        self.assertEqual(cues.quick_parse(qc2), ([["N", *p[1:]] if i < 3 else p for i, p in enumerate(pads)],
                                                 cues.quick_parse(qc)[1]))
        self.assertEqual(cues.loops_parse(lp2), [["N", *loops[0][1:]]] + loops[1:])
        moved = {"hot:B": {"ms": 5000, "color": "#28e214"}, loop: dict(have[loop], end=9500, color="#28e214")}
        qc2, lp2, _ = cues.engine_apply(qc, lp, self.RATE, moved)
        self.assertEqual(cues.quick_parse(qc2)[0][1], ["Cue 2", 220500.0, bytes((255, 0x28, 0xe2, 0x14))])
        self.assertEqual(cues.loops_parse(lp2)[0], ["", 300000.7, 418950.0, 1, 1, bytes((255, 0x28, 0xe2, 0x14))])

    def test_engine_with_a_measured_start(self):
        off = 0.0512
        cues.CLOCK[TWIN] = off
        self.addCleanup(cues.CLOCK.clear)
        pads = [["", 0.4, bytes((255, 1, 2, 3))], ["", 100000.5, bytes((255, 1, 2, 3))]] + [["", -1.0, bytes(4)]] * 6
        qc = cues.quick_build(pads, cues.EMPTY_TAIL)
        have = cues.engine_cues(qc, None, self.RATE, TWIN)
        got = cues.engine_apply(qc, None, self.RATE, {k: dict(v, name="N") for k, v in have.items()}, off)[0]
        self.assertEqual(cues.quick_parse(got)[0][:2], [["N", *p[1:]] for p in pads[:2]])

    @unittest.skipUnless(sqlalchemy, "needs the analyser's Python (sqlalchemy)")
    def test_rekordbox(self):
        from types import SimpleNamespace
        from sqlalchemy.orm import Session
        ses = Session(sqlalchemy.create_engine("sqlite://"))
        self.addCleanup(ses.close)
        run = lambda sql, **p: ses.execute(sqlalchemy.text(sql), p)  # noqa: E731
        lib = SimpleNamespace(session=ses)
        # the USB's library (µs): a cue 0.4 ms past the ms, coloured with a code outside the menu's 16, and a loop
        run("CREATE TABLE content (content_id INTEGER, path TEXT, analysisDataFilePath TEXT, cueUpdateCount INTEGER)")
        run("CREATE TABLE cue (cue_id INTEGER PRIMARY KEY, content_id INTEGER, kind INTEGER, colorTableIndex INTEGER, "
            "cueComment TEXT, inUsec INTEGER, outUsec INTEGER, in150FramePerSec INTEGER, out150FramePerSec INTEGER)")
        run("INSERT INTO content VALUES (1, :p, '', 0)", p="/" + cues.place.NAME + "/" + REL)
        run("INSERT INTO cue VALUES (1, 1, 1, 43, '', 1000400, -1, 151, NULL), (2, 1, 0, NULL, '', 2000400, 3000300, 301, 451)")
        have = cues.usbdb_read(lib, [REL])
        w = {k: dict(v, name="N") for k, v in have[REL]["cues"].items()}
        cues.usbdb_write(lib, have, {REL: w})
        self.assertEqual([tuple(r) for r in run("SELECT * FROM cue")],
                         [(1, 1, 1, 43, "N", 1000400, -1, 151, None), (2, 1, 0, None, "N", 2000400, 3000300, 301, 451)])
        cues.usbdb_write(lib, have, {REL: {"hot:A": {"ms": 4000, "name": "N", "color": "#28e214"}}})
        self.assertEqual(tuple(run("SELECT colorTableIndex, inUsec, in150FramePerSec FROM cue WHERE cue_id = 1").one()),
                         (22, 4000000, 600))
        # rekordbox on this Mac: the same code, and its own count of frames
        run("CREATE TABLE agentRegistry (registry_id TEXT, int_1 INTEGER, updated_at TEXT)")
        run("CREATE TABLE contentCue (ID, ContentID, Cues, rb_cue_count, UUID, rb_data_status, rb_local_data_status, "
            "rb_local_deleted, rb_local_synced, rb_local_usn, created_at, updated_at)")
        run("CREATE TABLE djmdContent (ID, FolderPath, UUID, AnalysisDataPath, CueUpdated, rb_local_usn, updated_at, "
            "rb_local_deleted)")
        run("CREATE TABLE djmdCue (ID, ContentID, Kind, InMsec, InFrame, OutMsec, OutFrame, Color, ColorTableIndex, "
            "Comment, updated_at, created_at, rb_local_usn, rb_local_deleted)")
        run("INSERT INTO djmdContent VALUES ('1', :p, 'u', '', '0', 1, '', 0)", p="/m/" + REL)
        run("INSERT INTO djmdCue VALUES ('7', '1', 1, 1000, 151, -1, 0, -1, 43, '', '', '', 1, 0)")
        have = cues.mac_read(lib, "/m", [REL])
        cues.mac_write(lib, have, {REL: {k: cues.project("mac", k, dict(v, name="N"), REL)
                                         for k, v in have[REL]["cues"].items()}})
        get = "SELECT InMsec, InFrame, OutMsec, OutFrame, Color, ColorTableIndex, Comment FROM djmdCue"
        self.assertEqual(tuple(run(get).one()), (1000, 151, -1, 0, -1, 43, "N"))
        cues.mac_write(lib, have, {REL: {"hot:A": {"ms": 4000, "end": 5000, "name": "N", "color": "#28e214"}}})
        self.assertEqual(tuple(run(get).one()), (4000, 600, 5000, 750, -1, 22, "N"))


if __name__ == "__main__":
    unittest.main()
