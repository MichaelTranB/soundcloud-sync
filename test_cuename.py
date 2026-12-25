"""Names for the hot cues you set on a deck without one (cuename.py, Michael, Dec 24): the part and the bar the deck
shows, only on cues with no name, never a change to a time, a colour or a name of yours; Undo and a name you took off
stay off. Run with the private Python (numpy):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cuename

Made-up sounds and libraries in temp folders: nothing of yours is read or written."""
import json, os, tempfile, unittest
from unittest import mock

import numpy as np

import cuelearn, cuename, cues, smartcues, smartedit
from test_engine_sync import sound
from test_smartcues import Fake, fake_apply

REL, TWIN = "song.flac", "song.mp3"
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
                               (smartedit, "grids", lambda d: {r: {"grid": GRID} for r in (REL, TWIN)}),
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

    def test_a_cue_added_later_renumbers_only_its_own_names(self):
        self.known()
        self.set("hot:G")
        self.run_sync()
        self.assertEqual(self.names()["hot:G"], "Drop 1 (44.1)")
        self.set("hot:D")
        self.run_sync()
        self.assertEqual((self.names()["hot:D"], self.names()["hot:G"]), ("Drop 1 (20.1)", "Drop 2 (44.1)"))
        self.mac.have[REL]["cues"]["hot:G"]["name"] = "BIG ONE"
        self.run_sync()
        self.set("hot:C")
        self.run_sync()
        self.assertEqual((self.names()["hot:C"], self.names()["hot:G"]), ("Build-up 1 (12.1)", "BIG ONE"))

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


if __name__ == "__main__":
    unittest.main()
