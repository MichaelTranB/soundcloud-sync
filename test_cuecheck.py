"""Every auto cue's name, bar number and colour agree, over a mixed set of songs through a whole cue sync, and the
sync's own check of it (cuecheck.py). Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cuecheck

Songs are made up (each bar's sound, no sound file), libraries in memory, folders temporary: nothing of yours."""
import json, os, tempfile, unittest
from unittest import mock

import bartag, cuecheck, cues, smartcues, smartedit
from test_smartcues import PHRASES, SHIFTED, Fake, bars, fake_apply

LOW, UP, FULL, GAP, END = (-14, -30, -25), (-9, -20, -18), (-3, -6, -11), (-12, -25, -25), (-14, -30, -25)


def spec(*parts):
    return [(n, *sound) for n, sound in parts]


# {song: (analyse()'s bars, the bars its bass comes in on)}
SONGS = {
    "shifted.wav": (bars(SHIFTED, PHRASES), (27, 53)),  # (rekordbox's first Drop 2 bars before the bass)
    "even.wav": (bars(spec((16, LOW), (8, UP), (16, FULL), (16, GAP), (8, UP), (16, FULL), (8, END)),
                      [(0, "Intro"), (16, "Build-up"), (24, "Drop"), (40, "Breakdown"), (56, "Build-up"), (64, "Drop"),
                       (80, "Outro")], 1.875), (25, 65)),
    "late.wav": (bars(spec((16, LOW), (8, UP), (2, (-8, -18, -16)), (16, FULL), (16, GAP), (8, UP), (24, FULL), (8, END)),
                      [(0, "Intro"), (24, "Drop"), (42, "Breakdown"), (66, "Drop")], 1.7143), (27, 67)),
    "second.wav": (bars(spec((16, LOW), (8, UP), (16, FULL), (16, GAP), (10, UP), (24, FULL), (8, END)),
                        [(0, "Intro"), (24, "Drop"), (40, "Breakdown"), (64, "Drop")], 2.0), (25, 67)),
    "long.wav": (bars(spec((8, LOW), (16, UP), (16, FULL), (16, GAP), (16, UP), (16, FULL), (16, END)),
                      [(0, "Intro"), (8, "Build-up"), (24, "Drop"), (40, "Breakdown"), (56, "Build-up"), (72, "Drop"),
                       (88, "Outro")], 1.6), (25, 73)),
    "sound.wav": (bars(spec((8, LOW), (16, UP), (16, FULL), (16, GAP), (8, UP), (16, FULL), (8, END)), (), 2.2), (25, 65)),
}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for rel in SONGS:
            open(os.path.join(self.src, rel), "wb").close()
        self.places = [Fake("mac", "mac", {r: {} for r in SONGS}), Fake("usbdb@X", "usbdb", {r: {} for r in SONGS}),
                       Fake("engine@X", "engine", {r: {} for r in SONGS})]
        self.places[0].file = os.path.join(self.dir, "master.db")
        for p in (mock.patch.object(cues, "apply", fake_apply),
                  mock.patch.object(cues, "gather", lambda *a, **k: (self.places, [], [])),
                  mock.patch.object(smartcues, "analyse", lambda path, *a, **k: dict(SONGS[os.path.basename(path)][0])),
                  mock.patch.object(smartcues, "learnt", lambda *a: {"start": True, "nine": True, "number": True})):
            p.start()
            self.addCleanup(p.stop)

    def sync(self, rels=tuple(SONGS), smart="all"):
        return cues.sync(self.dir, self.src, "", rels=list(rels), smart=smart, keep=True, is_open=lambda: False, bars=True)

    def file(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return json.load(f)


class Mixed(Case):
    def test_name_bar_and_colour_agree_and_drops_sit_on_the_bass(self):
        self.sync()
        for rel, (song, drops) in SONGS.items():
            for p in self.places:
                got = p.cues(rel)
                self.assertGreaterEqual(len(got), 6, (rel, p.name, got))
                at = {}
                for key, v in got.items():
                    name, said = bartag.split(v["name"])
                    bar = (v["ms"] / 1000 - song["at"][0]) / song["bar"] + 1
                    self.assertAlmostEqual(bar, round(bar), 1, (rel, p.name, v))
                    self.assertEqual(said, "" if name == "1.1 Bars" else f"{round(bar)}.1", (rel, p.name, v))
                    want = {"ms": v["ms"], "name": v["name"], "color": smartedit.part_color(name)}
                    self.assertTrue(want["color"], (rel, v))
                    self.assertEqual(v.get("color"), cues.project(p.kind, key, want, rel).get("color"), (rel, p.name, v))
                    at[name] = round(bar)
                self.assertEqual(at["1.1 Bars"], 1, (rel, at))
                self.assertEqual((at["Drop 1"], at["Drop 2"]), drops, (rel, at))
                for k in (1, 2):
                    # (10: a drop 2 bars late, its build on the song's own line: smartcues.build(), Dec 26)
                    self.assertIn(at[f"Drop {k}"] - at[f"Build-up {k}"], (8, 10, 16), (rel, at))
        self.assertEqual({w: self.file(cuecheck.FILE)[w] for w in ("crate", "yours")},
                         {w: {"songs": 0, "bar": 0, "color": 0} for w in ("crate", "yours")})


class Check(Case):
    def test_the_crates_own_put_right_and_yours_only_counted(self):
        """A deck's purple on The Crate's Outro, and cues of yours that say another bar or wear a pad's colour: the
        next sync puts the first right and counts the others, as they are."""
        self.sync(["even.wav"])
        state = self.file("cues-state.json")
        out = next(k for k, v in state["tracks"]["even.wav"]["truth"].items() if v["name"].startswith("Outro"))
        yours = {"hot:B": {"ms": 9000, "name": "Drop 1 (17.1)", "color": "#e62828"},  # (it's on 5.4)
                 "hot:C": {"ms": 20000, "name": "Vocal (99.1)", "color": "#123456"},  # (no part's name)
                 "hot:H": {"ms": 50, "name": "1.1Bars", "color": cues.DECK_DEFAULT[7]}}
        truth = {"even.wav": {**state["tracks"]["even.wav"]["truth"]}, "late.wav": yours}
        truth["even.wav"][out] = {**truth["even.wav"][out], "color": "#c45fff"}
        for rel, t in truth.items():
            for p in self.places:
                p.have[rel]["cues"] = {k: c for k, v in t.items() if (c := cues.project(p.kind, k, v, rel))}
            state["tracks"][rel] = {"truth": t, **{p.name: {k: dict(v) for k, v in p.have[rel]["cues"].items()}
                                                   for p in self.places}}
        cues.save(os.path.join(self.dir, "cues-state.json"), state)
        data = smartcues.load(self.dir)
        grid = {"late.wav": {"grid": {"bpm": 140.0, "first": 0.05, "bar": 0, "lead": 0.0}}}
        off = cuecheck.check(self.dir, state, data, grid)
        self.assertEqual((off["crate"], off["yours"]), ({"songs": 1, "bar": 0, "color": 1}, {"songs": 1, "bar": 1, "color": 1}))
        self.assertEqual(off["off"], {"even.wav": {out: ("crate", "color")},
                                      "late.wav": {"hot:B": ("yours", "bar"), "hot:H": ("yours", "color")}})
        with mock.patch.object(smartedit, "grids", lambda *a, **k: grid):
            got = self.sync(["even.wav", "late.wav"], smart=False)
            again = self.sync(["even.wav", "late.wav"], smart=False)
        now = self.file("cues-state.json")["tracks"]
        self.assertEqual(now["even.wav"]["truth"][out]["color"], "#b432ff")
        self.assertEqual(now["late.wav"]["truth"], yours)
        kept = self.file(cuecheck.FILE)
        self.assertEqual((kept["crate"]["songs"], kept["yours"]), (0, {"songs": 1, "bar": 1, "color": 1}))
        self.assertEqual(kept["off"], {"late.wav": {"hot:B": "bar", "hot:H": "color"}})
        self.assertEqual(got["note"], "1 of your cues say another bar than the one they're on, 1 have another color than "
                                      "their part's (1 songs)")
        self.assertEqual(again["note"], "")  # (said once, not on every run)
        self.assertEqual(got["problems"], [])

    def test_either_count_of_the_bars_is_right(self):
        """A song counted from half a bar before its grid (smartcues.anchor): the bar by its own count or the grid's."""
        song = {"points": [{"s": 1.0, "label": "Start"}], "bar": 2.0, "down": 1.0}
        where = cuecheck.cuename.counter({"bpm": 120.0, "first": 0.0, "bar": 0}, 0.0)
        cue = lambda nm: {"ms": 17000, "name": nm}  # noqa: E731
        self.assertEqual([cuecheck.bar_off(cue(f"Drop ({b})"), song, where) for b in ("9.1", "9.3", "9.2", "8.1")],
                         [False, False, True, True])
        self.assertFalse(cuecheck.bar_off(cue("Drop"), song, where))
        self.assertFalse(cuecheck.bar_off(cue("Drop (4.1)"), {}, None))  # (nothing to count by)

    def test_the_crates_left_off_are_a_problem_of_the_run(self):
        self.sync(["even.wav"])
        state = self.file("cues-state.json")
        for v in state["tracks"]["even.wav"]["truth"].values():
            v["color"] = None
        data = smartcues.load(self.dir)
        self.assertIn("on 1 song don't match", cuecheck.run(self.dir, state, data, None, {"even.wav"})[0])
        self.assertEqual(cuecheck.run(self.dir, state, data, None, {"late.wav"}), ("", ""))  # (not in this run)


if __name__ == "__main__":
    unittest.main()
