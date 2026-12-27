"""Checks for smart cues (smartcues.py, the smart parts of cues.py, Serato's markers in serato.py). Run with the
private Python (it has numpy, mutagen and pyrekordbox):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_smartcues

A made-up bass song (intro, build-up, drop, breakdown, build-up, drop, outro) stands in for music: nothing of yours
is read or written."""
import json, os, struct, tempfile, unittest, wave
from unittest import mock

import numpy as np

import beats, cueedit, cuelearn, cues, dj_analyze, serato, smartcues, smartedit

BPM, RATE = 128.0, 44100
BAR = 4 * 60 / BPM
PARTS = [("Intro", 16), ("Build-up", 8), ("Drop", 16), ("Breakdown", 16), ("Build-up", 8), ("Drop", 16), ("Outro", 16)]


def setUpModule():
    """No song is really listened to here (test_barear): the cues go by their grids, on a Mac with the model too."""
    p = mock.patch.object(dj_analyze, "BEAT_THIS", os.path.join(tempfile.gettempdir(), "no-model"))
    p.start()
    unittest.addModuleCleanup(p.stop)


def song(path):
    """Kick, hats, bass and pads as each part has them; the drops loud with a heavy sub."""
    beat = 60 / BPM
    secs = sum(n for _, n in PARTS) * BAR
    y = np.zeros(int(secs * RATE), np.float32)
    rng = np.random.default_rng(1)
    t = np.arange(int(0.12 * RATE)) / RATE
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-t * 25)
    hat = rng.standard_normal(int(0.02 * RATE)) * np.exp(-np.arange(int(0.02 * RATE)) / RATE * 200) * 0.15
    at = 0.0
    for name, n in PARTS:
        a, b = int(at * RATE), int((at + n * BAR) * RATE)
        tt = np.arange(b - a) / RATE
        if name == "Drop":
            y[a:b] += 0.6 * np.sign(np.sin(2 * np.pi * 45 * tt)) * (0.6 + 0.4 * np.sin(2 * np.pi * tt / beat) ** 2)
        if name == "Breakdown":
            y[a:b] += 0.12 * (np.sin(2 * np.pi * 330 * tt) + np.sin(2 * np.pi * 440 * tt))
        if name == "Build-up":
            y[a:b] += 0.1 * rng.standard_normal(b - a) * np.linspace(0.1, 1, b - a)
        for i in range(int(n * 4)):
            s = int((at + i * beat) * RATE)
            if name in ("Intro", "Drop", "Outro"):
                y[s:s + len(kick)] += kick * (1.0 if name == "Drop" else 0.5)
            if name != "Breakdown":
                y[s:s + len(hat)] += hat
        at += n * BAR
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes((np.clip(y / max(1.0, np.abs(y).max()), -1, 1) * 30000).astype("<i2").tobytes())


def starts():
    out, at = [], 0.0
    for name, n in PARTS:
        out.append((at, name))
        at += n * BAR
    return out


SHIFTED = [  # (bars, loudness, bass, highs dB): a song whose phrases shift by 2 bars twice; the bass in on 27, 39, 53, 79
    (4, -20, -50, -27), (4, -15, -18, -33), (13, -7, -9, -18), (3, -9.5, -15, -18), (2, -8, -13, -15.5),
    (8, -3, -5.7, -11.7), (4, -6.5, -14.5, -15), (6, -3.8, -6, -13), (8, -7, -11.5, -15), (10, -3.2, -5.5, -12.3),
    (8, -15, -21, -28), (8, -9, -14.7, -16.5), (3, -3.6, -6.3, -11), (1, -4.5, -9.3, -11.4), (6, -2.8, -5.7, -10.7),
    (2, -4.4, -9, -11), (1, -14, -22, -22), (1, -31, -41, -42)]
PHRASES = [(0, "Intro"), (4, "Build-up"), (24, "Drop"), (34, "Build-up"), (38, "Drop"), (46, "Build-up"),
           (52, "Drop"), (60, "Build-up"), (72, "Breakdown"), (88, "Outro")]  # (rekordbox's: a Drop 2 bars before the bass)


def bars(spec, parts=(), bar=2.4):
    """A song as analyse() gives it, from (bars, loudness, bass, highs) stretches: no sound file."""
    F = np.array([[a, b, c, 3.0] for n, a, b, c in spec for _ in range(n)], dtype=float)
    return {"F": F, "at": [round(0.05 + i * bar, 3) for i in range(len(F))], "parts": list(parts), "bar": bar, "lead": 0.05}


def on_bars(song, pts):
    return {p["label"]: round((p["s"] - song["at"][0]) / song["bar"] + 1, 2) for p in pts}


class Sections(unittest.TestCase):
    """Each section counts from its own real drop (Dec 25), when a song's drops share no 8-bar line."""
    STEP = {"start": True, "nine": True, "number": True}

    def test_each_section_from_its_own_drop(self):
        for full in (2.0, 3.0):
            song = bars(SHIFTED, PHRASES)
            got = on_bars(song, smartcues.place(song, {**self.STEP, "full": full}))
            self.assertEqual((got["Build-up 1"], got["Drop 1"], got["Breakdown 1"]), (19, 27, 35), got)
            self.assertEqual((got["Build-up 2"], got["Drop 2"]), (45, 53), got)
            self.assertEqual((got["Start"], got["Intro"], got["Outro"]), (1, 9, 89), got)
            self.assertFalse(any(b in (22, 25, 61) for b in got.values()), got)

    def test_a_build_up_is_a_phrase_before_its_drop(self):
        song = bars(SHIFTED, PHRASES)
        with mock.patch.object(smartcues, "PADS", 16):  # (every part, not the eight that fit)
            got = on_bars(song, smartcues.place(song, self.STEP))
        self.assertEqual((got["Breakdown 2"], got["Build-up 3"], got["Drop 3"]), (63, 71, 79), got)
        for k in (1, 2, 3):
            self.assertIn(got[f"Drop {k}"] - got[f"Build-up {k}"], (8, 16), got)

    def test_one_drop_off_the_bass_goes_to_it(self):
        """The bass comes in 2 or 3 bars after rekordbox's first Drop: the cue goes there. A bar late keeps its line
        (one quiet bar before the hit: how a DJ's own cues sit, by the songs that have them)."""
        for late in (0, 2, 3):
            spec = [(16, -14, -30, -25), (8, -9, -20, -18), (late, -8, -18, -16), (16, -3, -6, -11), (16, -12, -25, -25),
                    (8, -9, -20, -17), (24, -3, -6, -11), (8, -14, -30, -25)]
            song = bars([x for x in spec if x[0]], [(0, "Intro"), (24, "Drop"), (40 + late, "Breakdown"), (64 + late, "Drop")])
            got = on_bars(song, smartcues.place(song, self.STEP))
            self.assertEqual((got["Drop 1"], got["Drop 2"]), (25 + late, 65 + late), (late, got))
            self.assertEqual((got["Build-up 1"], got["Build-up 2"]), (17 + late, 57 + late), (late, got))

    QUIET, UP, HOLD, LOUD, END = (-12, -25, -25), (-9, -20, -17), (-8, -18, -16), (-3, -6, -11), (-14, -30, -25)

    def placed(self, spec, parts):
        song = bars([(n, *v) for n, v in spec], parts)
        return on_bars(song, smartcues.place(song, self.STEP))

    def test_a_last_drop_near_the_end_has_its_line_once(self):
        """Its last drop moved with no 8 bars after it: no Outro there, and no line of the song's twice (11 songs'
        were: nine got a cue on a wrong bar)."""
        spec, parts = [(16, self.END), (8, self.UP), (4, self.LOUD), (8, self.UP), (8, self.LOUD), (2, self.END)], \
            [(0, "Intro"), (24, "Drop"), (36, "Drop")]
        self.assertEqual(self.placed(spec, parts), {"Start": 1, "Intro": 9, "Build-up 1": 29, "Drop 1": 37})
        for end in range(1, 13):
            song = bars([(n, *v) for n, v in spec[:-1] + [(end, self.END)]], parts)
            at = smartcues.starts(song["F"], parts)
            self.assertEqual(at, sorted(set(at)), end)

    def test_the_outro_goes_where_the_sound_falls(self):
        """Counted from its last real drop, not on the whole song's line 4 bars before the end of it."""
        got = self.placed([(16, self.END), (8, self.UP), (4, self.LOUD), (8, self.UP), (16, self.LOUD), (12, self.END)],
                          [(0, "Intro"), (24, "Drop"), (36, "Drop")])
        self.assertEqual((got["Drop 1"], got["Outro"]), (37, 53), got)

    def test_a_drop_with_no_room_before_the_next_stays(self):
        """Its bass 2 bars late and the next drop 16 bars on: moved, there'd be no 8 bars for a Build-up between."""
        got = self.placed([(16, self.END), (8, self.UP), (2, self.HOLD), (6, self.LOUD), (8, self.UP), (24, self.LOUD), (12, self.END)],
                          [(0, "Intro"), (24, "Drop"), (40, "Drop")])
        self.assertEqual((got["Drop 1"], got["Drop 1 Hit"], got["Build-up 2"], got["Drop 2"]), (25, 27, 33, 41), got)

    def test_a_moved_drop_that_would_be_lost_stays(self):
        """Four loud bars, 3 bars late: moved there no block of it is full, and Drop 1 would go to the next one."""
        got = self.placed([(16, self.END), (8, self.UP), (3, self.HOLD), (4, self.LOUD), (16, self.QUIET), (8, self.UP),
                           (2, self.HOLD), (8, self.LOUD), (12, self.END)],
                          [(0, "Intro"), (24, "Drop"), (31, "Breakdown"), (55, "Drop")])
        self.assertEqual((got["Drop 1"], got["Breakdown 1"], got["Drop 2"]), (25, 33, 57), got)

    def test_only_the_drop_that_disagrees_moves(self):
        """Drop 1 is right on the song's count and Drop 2's bass comes in 2 bars after it: only Drop 2's section moves."""
        song = bars([(16, -14, -30, -25), (8, -9, -20, -18), (16, -3, -6, -11), (16, -12, -25, -25), (10, -9, -20, -17),
                     (24, -3, -6, -11), (8, -14, -30, -25)],
                    [(0, "Intro"), (24, "Drop"), (40, "Breakdown"), (64, "Drop")])
        got = on_bars(song, smartcues.place(song, self.STEP))
        self.assertEqual((got["Build-up 1"], got["Drop 1"], got["Breakdown 1"]), (17, 25, 41), got)
        self.assertEqual((got["Build-up 2"], got["Drop 2"]), (59, 67), got)

    def test_a_song_on_one_count_has_no_lines_of_its_own(self):
        even = bars([(8, -14, -30, -25), (16, -9, -20, -18), (16, -3, -6, -11), (16, -12, -25, -25), (24, -3, -6, -11), (8, -14, -30, -25)],
                    [(0, "Intro"), (24, "Drop"), (40, "Breakdown"), (56, "Drop")])
        self.assertEqual(smartcues.sections(even, self.STEP), [])
        song = bars(SHIFTED, PHRASES)
        at = [round((t - song["at"][0]) / song["bar"] + 1) for t in smartcues.sections(song, self.STEP)]
        for b in (9, 19, 27, 35, 45, 53, 63, 71, 79, 89):
            self.assertIn(b, at)
        self.assertEqual(smartcues.sections(bars(SHIFTED, PHRASES), {**self.STEP, "grid": "free"}), [])

    def test_drop_line_on_its_own_lines(self):
        on = [0, 8, 18, 26, 34, 44, 52]
        self.assertEqual([smartcues.drop_line(b, on) for b in (0, 18, 24, 27, 38, 46, 52)], [0, 18, 26, 26, 34, 44, 52])
        self.assertEqual([smartcues.drop_line(b, on) for b in (60, 61.5, 69)], [60, 60, 68])  # (past the last: by 8)
        self.assertEqual(smartcues.drop_line(1, [2, 10]), 2)
        self.assertEqual(smartcues.drop_line(22, on, None, [27]), 26)  # (a tie: the one a fresh look hears)

    def test_cues_kept_by_the_rule_go_on_its_own_lines(self):
        """ruled() (a song a fresh look would hear a drop less in): each saved cue on its own section's line."""
        song = bars(SHIFTED, PHRASES)
        s = lambda b: round(song["at"][0] + (b - 1) * song["bar"], 3)  # noqa: E731
        have = {"points": [{"id": str(i), "label": lab, "s": s(b)} for i, (b, lab) in enumerate(
            [(1, "Start"), (17, "Build-up 1"), (25, "Drop 1"), (33, "Breakdown 1"), (45, "Build-up 2"), (53, "Drop 2"), (89, "Outro")])],
            "bar": song["bar"], "down": song["at"][0], "placed": 1, "put": [str(i) for i in range(7)], "number": True}
        look = {"points": smartcues.place(song, self.STEP), "till": s(94), "lines": smartcues.sections(song, self.STEP)}
        got = on_bars(song, smartcues.ruled(have, look, self.STEP)["points"])
        self.assertEqual((got["Build-up 1"], got["Drop 1"], got["Breakdown 1"]), (19, 27, 35), got)
        self.assertEqual((got["Build-up 2"], got["Drop 2"], got["Outro"]), (45, 53, 89), got)


class Smart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.wav = os.path.join(cls.tmp.name, "song.wav")
        song(cls.wav)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_finds_the_drops(self):
        r = smartcues.points(self.wav)
        got = [(p["s"], p["label"]) for p in r["points"]]
        self.assertTrue(all(l.split(" ")[0] in smartcues.COLORS for _, l in got[1:]), got)
        self.assertEqual(got[0][1], "Start")  # (1.1 Bars, always)
        self.assertFalse(any(l in ("Chorus", "Verse") for _, l in got))
        for s, name in starts():
            if name == "Drop":
                self.assertTrue(any(abs(t - s) < BAR and l.startswith("Drop") for t, l in got), (s, got))

    def test_the_start_it_is_given(self):
        """(A song that keeps its old start, smartedit.start: not the one its file says.)"""
        a, b = smartcues.points(self.wav), smartcues.points(self.wav, lead=0.048)
        self.assertEqual((a["lead"], b["lead"]), (0.0, 0.048))
        for p, q in zip(a["points"], b["points"], strict=True):
            self.assertAlmostEqual(q["s"] - p["s"], 0.048, places=3)

    def test_settled_grid_without_rekordbox(self):
        """No rekordbox grid: the parts start on the downbeats of the grid the Cue Editor shows (dj-tempo.json's)."""
        import beats
        grid = {"bpm": BPM, "first": 0.3, "bar": 1, "lead": 0.0}
        r = smartcues.points(self.wav, grid=grid)
        secs = sum(n for _, n in PARTS) * BAR
        downs = [t for t, k in beats.times({**grid, "secs": secs}, "rekordbox") if k == 1]
        self.assertAlmostEqual(r["down"], downs[0], places=3)
        self.assertEqual(round(r["bar"], 4), round(BAR, 4))
        for p in r["points"]:
            self.assertTrue(any(abs(p["s"] - t) < 0.002 for t in downs), p)
        song = {**r, "bars": True}
        self.assertTrue(all(smartedit.bar(song, p["s"]).endswith(".1") for p in r["points"]), r["points"])

    def test_rekordbox_phrases_win(self):
        """A song rekordbox analysed: its phrases, named for a bass DJ (Up is a Build-up, Chorus a Drop)."""
        names = {1: "Intro", 2: "Build-up", 5: "Drop", 3: "Breakdown", 6: "Outro"}
        self.assertEqual([smartcues.HIGH[k] for k in names], list(names.values()))
        r = smartcues.merge(["Intro", "Build-up", "Drop", "Drop", "Breakdown", "Drop", "Outro"],
                            [0.0, 30.0, 45.0, 60.0, 75.0, 90.0, 120.0])
        self.assertEqual([p["label"] for p in r], ["Intro", "Build-up", "Drop", "Breakdown", "Drop 2", "Outro"])

    def test_own_cues_never_moved(self):
        pts = [{"s": 0.0, "label": "Intro"}, {"s": 30.0, "label": "Build-up"}, {"s": 45.0, "label": "Drop"},
               {"s": 90.0, "label": "Outro"}]
        mine = [("hot:A", {"ms": 45500, "name": "mine"}), ("hot:C", {"ms": 1000})]
        add, left = cues.smart_fill(pts, mine, lambda s: int(s * 1000), 1875, memory=True)
        self.assertNotIn("hot:A", add)
        self.assertNotIn("hot:C", add)
        self.assertEqual({v["name"] for v in add.values()}, {"Build-up", "Outro"})  # Intro and Drop: his cue is there
        self.assertEqual(left, 0)
        self.assertEqual(add["hot:B"]["ms"], 30000)  # the first empty pad, in time order

    def test_free_pads_go_to_what_matters_most(self):
        """With some pads his, the free ones go by importance (cues.IMPORTANCE), not by time."""
        pts = [{"s": 0.0, "label": "Start"}, {"s": 20.0, "label": "Intro"}, {"s": 40.0, "label": "Build-up 1"},
               {"s": 60.0, "label": "Drop 1"}, {"s": 90.0, "label": "Breakdown"}, {"s": 120.0, "label": "Build-up 2"},
               {"s": 140.0, "label": "Drop 2"}, {"s": 150.0, "label": "Drop 2 Hit"}, {"s": 200.0, "label": "Outro"}]
        mine = [(f"hot:{x}", {"ms": 300000 + i * 5000}) for i, x in enumerate(cues.LETTERS[:4])]  # 4 pads his
        add, left = cues.smart_fill(pts, mine, lambda s: int(s * 1000), 1875, memory=True)
        hot = {k: v["ms"] for k, v in add.items() if k.startswith("hot:")}
        self.assertEqual(hot, {"hot:E": 0, "hot:F": 40000, "hot:G": 60000, "hot:H": 140000})  # 1.1 Bars, Drop 1,
        # Build-up 1, Drop 2 chosen, on the pads in time order
        self.assertEqual(left, 5)
        self.assertEqual(sorted(k for k in add if k.startswith("mem:")),
                         sorted(f"mem:{ms}" for ms in (20000, 90000, 120000, 200000)))  # (no free pad for
        # the Drop 2 Hit: left out, never a memory cue off the 8-bar lines)
        self.assertEqual([cues.importance({"label": x}) for x in ("Drop", "Build-up", "Drop 1 Hit", "Intro",
                                                                  "Breakdown 1", "Start", "Drop 1", "Drop 2", None)],
                         [1, 2, 9, 8, 6, 0, 1, 3, 8])  # (a Drop hit last)
        put = []
        ided = [dict(p, id=f"p{n}") for n, p in enumerate(pts)]
        add, _ = cues.smart_fill(ided, mine, lambda s: int(s * 1000), 1875, memory=True, put=put)
        self.assertEqual([v["ms"] for v in add.values()], [int(ided[int(i[1:])]["s"] * 1000) for i in put])
        add, _ = cues.smart_fill(pts, [], lambda s: int(s * 1000), 1875, memory=True)
        self.assertEqual([v["ms"] for v in add.values()][:3], [0, 20000, 40000])  # no pad his: time order

    def test_full_pads(self):
        pts = [{"s": 10.0, "label": "Drop"}, {"s": 60.0, "label": "Outro"}]
        full = [(f"hot:{x}", {"ms": 100000 + i * 5000}) for i, x in enumerate(cues.LETTERS)]
        add, left = cues.smart_fill(pts, full, lambda s: int(s * 1000), 1875, memory=True)
        self.assertEqual(left, 2)
        self.assertEqual(sorted(add), ["mem:10000", "mem:60000"])  # rekordbox: memory cues
        add, _ = cues.smart_fill(pts + [{"s": 90.0, "label": "Drop 1 Hit"}], full, lambda s: int(s * 1000), 1875, memory=True)
        self.assertEqual(sorted(add), ["mem:10000", "mem:60000"])  # (a Hit only on a pad left free)
        add, left = cues.smart_fill(pts, full, lambda s: int(s * 1000), 1875, memory=False)
        self.assertEqual((add, left), ({}, 2))  # Engine DJ and Serato: skipped

    def test_serato_markers(self):
        """Serato's markers round trip, and only empty pads are filled."""
        self.assertEqual(serato.cues(self.wav), {})
        serato.add_cues(self.wav, {0: {"ms": 1234, "name": "Intro", "color": "#00e0ff"}})
        serato.add_cues(self.wav, {0: {"ms": 9, "name": "X", "color": "#000000"},
                                   2: {"ms": 65000, "name": "Drop", "color": "#e62828"}})
        self.assertEqual(serato.cues(self.wav), {0: {"ms": 1234, "name": "Intro", "color": "#00e0ff"},
                                                 2: {"ms": 65000, "name": "Drop", "color": "#e62828"}})
        e = [("COLOR", b"\x00\xff\xff\xff"), ("CUE", b"\x00\x01\x00\x00\x04\xd2\x00\xcc\x00\x00\x00\x00Hi\x00")]
        self.assertEqual(serato._entries(serato._blob(e)), e)

    def test_serato_usb_in_place(self):
        """On a Serato USB only the copies there get the points, in their tag's spare room, swapped in whole: same
        size, its time moved on (so the backups see it) and still The Crate's own copy on record; your own pads stay;
        a copy with no room is left exactly as it was; the Mac's file isn't touched; a second run adds nothing."""
        import place, shutil, usbcopy
        d, src, usb = (os.path.join(self.tmp.name, n) for n in ("app", "lib", "usb"))
        for p in (d, src, os.path.join(usb, "_Serato_")):
            os.makedirs(p, exist_ok=True)
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        folder = place.folder(usb, d)
        os.makedirs(folder, exist_ok=True)
        for n in ("a.wav", "b.wav", "c.wav"):
            with wave.open(os.path.join(src, n), "wb") as w:  # a second of silence: only the tags matter here
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
                w.writeframes(b"\x00\x00" * RATE)
            shutil.copy2(os.path.join(src, n), os.path.join(folder, n))
        serato.add_cues(os.path.join(folder, "a.wav"), {})  # a tag with spare room, as Serato leaves one
        mine = {5: {"ms": 777, "name": "Mine", "color": "#000000"}}
        serato.add_cues(os.path.join(folder, "b.wav"), mine)
        for n in ("a.wav", "b.wav", "c.wav"):
            usbcopy.put(d, folder, os.path.join(folder, n), n)  # (The Crate's own copies)
        before = {n: os.stat(os.path.join(folder, n)) for n in ("a.wav", "b.wav", "c.wav")}
        c = open(os.path.join(folder, "c.wav"), "rb").read()
        mac = open(os.path.join(src, "a.wav"), "rb").read()
        pts = {"points": [{"s": 1.0, "label": "Intro"}, {"s": 3.0, "label": "Drop"}], "bar": 1.0, "lead": 0}
        data = {"songs": {n: dict(pts) for n in ("a.wav", "b.wav", "c.wav")}}
        marks, problems = [], []
        cues.smart_serato(d, src, usb, ["a.wav", "b.wav", "c.wav"], data, marks, problems)
        self.assertEqual(problems, [])
        a, b = serato.cues(os.path.join(folder, "a.wav")), serato.cues(os.path.join(folder, "b.wav"))
        self.assertEqual(sorted(v["name"] for v in a.values()), ["Drop", "Intro"])
        self.assertEqual(b[5], mine[5])
        self.assertEqual(sorted(v["name"] for v in b.values()), ["Drop", "Mine"])  # Intro: within a bar of yours
        self.assertEqual(serato.cues(os.path.join(folder, "c.wav")), {})  # no spare room: left as it was
        for n, st in before.items():
            now = os.stat(os.path.join(folder, n))
            self.assertEqual(now.st_size, st.st_size)
            if n == "c.wav":
                self.assertEqual(now.st_mtime_ns, st.st_mtime_ns)
            else:
                self.assertGreaterEqual(now.st_mtime_ns, st.st_mtime_ns + 2 * 10 ** 9)  # (FAT keeps time to 2 s)
            self.assertTrue(usbcopy.mine(d, folder, os.path.join(folder, n)), n)  # (still swapped, filed, taken off)
        self.assertEqual(open(os.path.join(folder, "c.wav"), "rb").read(), c)
        self.assertEqual(sorted(f for f in os.listdir(folder) if f.startswith(".")), [])  # (no copy, no ._ left)
        self.assertEqual(open(os.path.join(src, "a.wav"), "rb").read(), mac)
        self.assertEqual(sorted((m[0], m[2], m[3]) for m in marks), [("a.wav", 2, 0), ("b.wav", 1, 0),
                                                                     ("c.wav", 0, 2)])
        cues.smart_mark(data, marks, {m[1] for m in marks})
        marks = []
        cues.smart_serato(d, src, usb, ["a.wav", "b.wav", "c.wav"], data, marks, problems)
        self.assertEqual(marks, [])  # this USB is done: a cue taken out in Serato isn't put back
        a = data["songs"]["a.wav"]  # a redo's new part (fill): not with smart cues off, then with them on
        a["points"] = a["points"] + [{"id": "9", "s": 6.0, "label": "Outro"}]
        a["fill"], a["rev"] = ["9"], a.get("rev", 0) + 1
        cues.smart_serato(d, src, usb, ["a.wav"], data, marks, problems, refill=False)
        self.assertEqual(sorted(v["name"] for v in serato.cues(os.path.join(folder, "a.wav")).values()),
                         ["Drop", "Intro"])
        cues.smart_serato(d, src, usb, ["a.wav"], data, marks, problems)  # (switched on: nothing else changed)
        self.assertEqual(sorted(v["name"] for v in serato.cues(os.path.join(folder, "a.wav")).values()),
                         ["Drop", "Intro", "Outro"])
        cues.smart_mark(data, marks, {m[1] for m in marks})
        marks, read = [], serato.cues
        serato.cues = lambda f: self.fail("read again")  # (in: the next runs leave this copy be)
        try:
            cues.smart_serato(d, src, usb, ["a.wav"], data, marks, problems)
        finally:
            serato.cues = read

    def test_held_without_rekordbox(self):
        """With rekordbox's library missing or unreadable, worked-out songs stay waiting for it."""
        data = {"songs": {"a.mp3": {"points": [{"s": 1.0, "label": "Drop"}], "done": ["engine@X"]},
                          "b.mp3": {"points": [{"s": 1.0, "label": "Drop"}], "done": ["mac"]}}, "held": []}
        cues.smart_held(data, [], {}, set(), [], ["a.mp3", "b.mp3"])
        self.assertEqual(data["held"], ["a.mp3"])


class GridFollow(unittest.TestCase):
    """A beat grid you set (the Cue Editor, the phone): the bars a song's smart cue names count follow it."""
    def test_names_count_bars_on_the_new_grid(self):
        song = {"points": [{"s": 0.5, "label": "Intro"}, {"s": 16.5, "label": "Drop"}], "down": 0.5, "bar": 2.0}
        self.assertEqual(smartedit.bar(song, 16.5), "9.1")
        data = {"songs": {"a.mp3": song}}
        self.assertEqual(smartedit.apply(data, [{"op": "grid", "f": "a.mp3", "bpm": 120, "ms": 4500}]), 0)  # the same bars
        self.assertEqual((song["down"], song["bar"]), (0.5, 2.0))  # (4.5 s is a downbeat of the same bars)
        self.assertEqual(smartedit.apply(data, [{"op": "grid", "f": "a.mp3", "bpm": 120, "ms": 1000}]), 1)
        self.assertEqual((song["down"], smartedit.bar(song, 16.5)), (1.0, "8.4"))  # the cue stays, its bar follows
        self.assertEqual([p["s"] for p in song["points"]], [0.5, 16.5])
        for bad in ({"bpm": 9000, "ms": 0}, {"bpm": "x", "ms": 0}, {"ms": 0}, {"bpm": 120, "ms": 0, "f": "b.mp3"}):
            self.assertEqual(smartedit.apply(data, [{"op": "grid", "f": "a.mp3", **bad}]), 0, bad)


class Fake(cues.Place):
    """A library in memory: {rel: {key: cue}}."""
    def __init__(self, name, kind, have, writable=True):
        super().__init__(name, kind, {r: {"cues": dict(c)} for r, c in have.items()}, writable)


def fake_apply(places, usb, writes, backups, problems, is_open):
    by = {p.name: p for p in places}
    for name, w in writes.items():
        if by[name].writable:
            for rel, keys in w.items():
                for k, v in keys.items():
                    by[name].have[rel]["cues"].pop(k, None) if v is None else by[name].have[rel]["cues"].update({k: v})
    return {n for n in writes if by[n].writable}


PTS = [{"s": 0.0, "label": "Intro"}, {"s": 30.0, "label": "Build-up"}, {"s": 45.0, "label": "Drop"}]


class Aim(unittest.TestCase):
    """Smart cues only where you have none, by your choice, and your edits of them on the page (smartedit.py)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for n in ("a.mp3", "b.mp3"):
            open(os.path.join(self.src, n), "wb").close()
        self.old = cues.gather, cues.apply, cues.smart_find
        cues.apply = fake_apply
        cues.smart_find = lambda dir, src, rels, places, budget, data=None, **k: data

    def tearDown(self):
        cues.gather, cues.apply, cues.smart_find = self.old
        self.tmp.cleanup()

    def run_sync(self, places, smart="all", keep=False, bars=False, look=None):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart=smart, keep=keep,
                         is_open=lambda: False, bars=bars, look=look)

    def seed(self, **extra):
        data = {"songs": {r: {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "v": smartcues.VERSION, **extra}
                          for r in ("a.mp3", "b.mp3")}, "since": 0}
        smartcues.save(self.dir, data)

    def test_none_own(self):
        self.assertTrue(smartedit.none_own([], PTS))
        self.assertTrue(smartedit.none_own([0.1], PTS))  # one at the very start counts as none
        self.assertTrue(smartedit.none_own([0.1, 0.12], PTS))  # (the same spot in two libraries)
        self.assertFalse(smartedit.none_own([0.1, 40.0], PTS))
        self.assertFalse(smartedit.none_own([40.0], PTS))

    def test_modes(self):
        self.assertEqual([smartedit.mode(v) for v in (True, False, None, "all", "x")], ["new", "off", "new", "all", "new"])
        data = {"songs": {"a.mp3": {"asked": True}, "b.mp3": {"off": True}}, "since": 2e9}
        a, b = (os.path.join(self.src, n) for n in ("a.mp3", "b.mp3"))
        self.assertTrue(smartedit.wanted(data, "a.mp3", "off", a))  # asked for: always
        self.assertFalse(smartedit.wanted(data, "b.mp3", "all", b))  # taken off: not again
        self.assertFalse(smartedit.wanted(data, "c.mp3", "new", a))  # older than the choice
        self.assertTrue(smartedit.wanted(data, "c.mp3", "all", a))
        data["since"] = 0
        self.assertTrue(smartedit.wanted(data, "c.mp3", "new", a))
        self.assertFalse(smartedit.wanted(data, "c.mp3", "off", a))

    def test_song_cued_anywhere_is_skipped_everywhere(self):
        """a.mp3 has one cue of yours on the USB only: no smart cues anywhere. b.mp3 has one at its start only."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {"hot:C": {"ms": 40000, "name": "mine"}},
                                       "b.mp3": {"hot:A": {"ms": 0, "name": ""}}})
        self.run_sync([mac, usb])
        self.assertEqual(mac.cues("a.mp3"), {})
        self.assertEqual(usb.cues("a.mp3"), {"hot:C": {"ms": 40000, "name": "mine"}})
        self.assertEqual(sorted(v["name"] for v in mac.cues("b.mp3").values()), ["Build-up", "Drop", "Intro"])
        self.assertEqual(usb.cues("b.mp3")["hot:A"], {"ms": 0, "name": ""})  # yours, never moved
        data = smartcues.load(self.dir)
        self.assertTrue(data["songs"]["a.mp3"].get("own"))

    def test_off_and_asked(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {"hot:C": {"ms": 40000, "name": "mine"}}, "b.mp3": {}})
        self.run_sync([mac], smart="off")
        self.assertEqual(mac.cues("b.mp3"), {})
        smartedit.queue(self.dir, {"op": "add", "files": ["a.mp3"]})  # "Add smart cues" on a song with yours
        self.run_sync([mac], smart="off")
        got = mac.cues("a.mp3")
        self.assertEqual(got["hot:C"], {"ms": 40000, "name": "mine"})
        self.assertEqual(sorted(v["name"] for v in got.values()), ["Build-up", "Drop", "Intro", "mine"])
        self.assertEqual(mac.cues("b.mp3"), {})

    def test_edits_reach_every_place_and_remove_only_ours(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb])
        pts = {p["name"] if "name" in p else p["label"]: p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"])}
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pts["Drop"], "name": "Big drop"})
        smartedit.queue(self.dir, {"op": "move", "f": "a.mp3", "id": pts["Build-up"], "s": 30.8})
        smartedit.queue(self.dir, {"op": "delete", "f": "a.mp3", "id": pts["Intro"]})
        self.run_sync([mac, usb])
        for p in (mac, usb):
            got = sorted((v["ms"], v["name"]) for v in p.cues("a.mp3").values())
            self.assertEqual(got, [(30000, "Build-up"), (45000, "Big drop")], p.name)  # 31 s: the nearest bar
        # on a deck you rename one: it's yours now, and "Remove smart cues" leaves it
        k = next(k for k, v in usb.cues("b.mp3").items() if v["name"] == "Drop")
        usb.have["b.mp3"]["cues"][k] = {**usb.cues("b.mp3")[k], "name": "My drop"}
        smartedit.queue(self.dir, {"op": "remove", "files": ["b.mp3"]})
        self.run_sync([mac, usb])
        self.assertEqual(mac.cues("b.mp3"), {})
        self.assertEqual([v["name"] for v in usb.cues("b.mp3").values()], ["My drop"])
        self.assertTrue(smartedit.load(self.dir)["songs"]["b.mp3"].get("off"))
        self.run_sync([mac, usb])  # taken off: not put back
        self.assertEqual(mac.cues("b.mp3"), {})

    def test_edits_wait_for_rekordbox(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac])
        smartedit.queue(self.dir, {"op": "remove", "files": ["a.mp3"]})
        mac.writable = False  # rekordbox open
        self.run_sync([mac])
        self.assertEqual(len(mac.cues("a.mp3")), 3)
        self.assertIn("a.mp3", smartedit.load(self.dir)["held"])
        mac.writable = True
        self.run_sync([mac])
        self.assertEqual(mac.cues("a.mp3"), {})

    def test_both_asked_once(self):
        """Songs that got smart cues before and have yours too: listed once, until Take them off or Keep."""
        self.seed(done=["mac"], placed=3)
        mine = {"hot:H": {"ms": 50000, "name": "mine"}}
        mac = Fake("mac", "mac", {"a.mp3": {**mine, "hot:A": {"ms": 0, "name": "Intro", "color": "#00e0ff"}},
                                 "b.mp3": {"hot:A": {"ms": 0, "name": "Intro"}}})
        self.run_sync([mac])
        self.assertEqual(smartcues.load(self.dir)["both"], ["a.mp3"])
        smartedit.queue(self.dir, {"op": "takeoff", "files": ["a.mp3"]})
        self.run_sync([mac])
        self.assertEqual(mac.cues("a.mp3"), mine)
        self.assertEqual(len(mac.cues("b.mp3")), 1)
        data = smartcues.load(self.dir)
        self.assertTrue(data["bothAsked"])
        self.assertEqual(data["both"], [])

    def test_kept_in_step(self):
        """With cues kept in step, smart cues go through the shared cues; a delete still reaches every place."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb], keep=True)
        self.assertEqual(len(usb.cues("a.mp3")), 3)
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "delete", "f": "a.mp3", "id": pid})
        self.run_sync([mac, usb], keep=True)
        for p in (mac, usb):
            self.assertEqual(sorted(v["name"] for v in p.cues("a.mp3").values()), ["Build-up", "Intro"], p.name)


    def test_only_cues_it_put_are_ours(self):
        """A cue of yours with a smart cue's name and time is still yours when The Crate never put that point."""
        self.seed(done=["mac"], put=[])
        drop = {"hot:A": {"ms": 45000, "name": "Drop", "color": "#e62828"}}
        mac = Fake("mac", "mac", {"a.mp3": dict(drop), "b.mp3": {}})
        self.assertEqual(cues.smart_ours(smartedit.load(self.dir)["songs"]["a.mp3"], "mac", "a.mp3", drop), {})
        smartedit.queue(self.dir, {"op": "remove", "files": ["a.mp3"]})
        self.run_sync([mac])
        self.assertEqual(mac.cues("a.mp3"), drop)

    def test_placed_points_are_noted(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {"hot:A": {"ms": 0, "name": "x"}}})
        self.run_sync([mac])
        self.assertEqual(smartedit.load(self.dir)["songs"]["a.mp3"]["put"], ["0", "1", "2"])
        self.assertEqual(smartedit.load(self.dir)["songs"]["b.mp3"]["put"], ["1", "2"])  # the start had a cue

    def test_kept_in_step_edit_waits_for_rekordbox(self):
        """A rename while rekordbox is open (cues kept in step) waits, and reaches it once it's closed."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], keep=True)
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pid, "name": "Big drop"})
        mac.writable = False
        self.run_sync([mac], keep=True)
        self.assertIn("a.mp3", smartedit.load(self.dir)["held"])
        mac.writable = True
        self.run_sync([mac], keep=True)
        self.assertIn("Big drop", [v["name"] for v in mac.cues("a.mp3").values()])

    def test_web_app_needs_no_numpy(self):
        import subprocess, sys
        r = subprocess.run([sys.executable, "-c", "import sys; sys.modules['numpy'] = None; import app"],
                           cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])

    def test_move_keeps_your_memory_cue(self):
        song = {"points": [{"s": 40.0, "label": "Drop", "id": "0"}], "put": ["0"], "done": ["mac"], "bar": 1.875}
        have = {"mem:40000": {"ms": 40000, "name": "Drop"}, "mem:45000": {"ms": 45000, "name": "User memory"}}
        song["points"][0]["was"], song["points"][0]["s"] = [[40.0, "Drop"]], 45.0
        self.assertEqual(cues.smart_fix(song, "mac", "a.mp3", have), {"mem:40000": None})

    def test_keep_switched_on_later(self):
        """Smart cues put while cues weren't kept in step: an edit after switching it on still reaches them."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac])
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pid, "name": "Big drop"})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb], keep=True)
        for p in (mac, usb):
            self.assertIn("Big drop", [v["name"] for v in p.cues("a.mp3").values()], p.name)

    def test_kept_in_step_new_cues_are_ours_at_once(self):
        """Put in the shared cues this run: The Crate's straight away (Serato and the page don't take them for yours)."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        seen, old = [], cues.smart_serato
        cues.smart_serato = lambda *a, **k: seen.append(a[7]("a.mp3", []))  # what Serato's check takes for yours
        try:
            self.run_sync([mac], keep=True)
        finally:
            cues.smart_serato = old
        self.assertEqual(seen, [[]])
        self.assertEqual(smartcues.load(self.dir)["songs"]["a.mp3"]["put"], ["0", "1", "2"])

    def test_bar_in_names_and_switching_it_renames_without_duplicates(self):
        """"Bar number in cue names" on: Drop (25.1). Switched off and on: each cue is renamed in place, never put twice."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb], bars=True)
        for p in (mac, usb):
            self.assertEqual(sorted(v["name"] for v in p.cues("a.mp3").values()),
                             ["Build-up (17.1)", "Drop (25.1)", "Intro (1.1)"], p.name)
        self.run_sync([mac, usb], bars=False)
        for p in (mac, usb):
            self.assertEqual(sorted(v["name"] for v in p.cues("a.mp3").values()), ["Build-up", "Drop", "Intro"], p.name)
        self.run_sync([mac, usb], bars=True)
        self.run_sync([mac, usb], bars=True)
        for p in (mac, usb):
            self.assertEqual(sorted(v["name"] for v in p.cues("a.mp3").values()),
                             ["Build-up (17.1)", "Drop (25.1)", "Intro (1.1)"], p.name)

    def test_bar_switch_renames_only_untouched_cues_and_still_knows_them(self):
        """"Bar number in cue names" off: The Crate's own cues lose the bar from the next update; one you renamed on
        the deck keeps your name. The renamed-by-the-switch ones are still The Crate's (placed, smart_ours), so a
        later switch, Fill or Replace finds them; nothing is put twice."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], bars=True)
        drop = next(k for k, v in mac.cues("a.mp3").items() if v["name"] == "Drop (25.1)")
        mac.have["a.mp3"]["cues"][drop]["name"] = "Big drop"  # renamed by hand on the deck
        self.run_sync([mac], bars=False)
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()), ["Big drop", "Build-up", "Intro"])
        self.assertEqual(sorted(v["name"] for v in mac.cues("b.mp3").values()), ["Build-up", "Drop", "Intro"])
        data = smartcues.load(self.dir)
        for rel in ("a.mp3", "b.mp3"):
            song = data["songs"][rel]
            self.assertEqual(len(smartedit.placed(song)), 3, rel)
            ours = cues.smart_ours(song, "mac", rel, mac.cues(rel))
            names = {mac.cues(rel)[k]["name"] for k, pid in ours.items() if pid is not None}
            self.assertEqual(names, {"Build-up", "Intro"} if rel == "a.mp3" else {"Build-up", "Drop", "Intro"}, rel)
        self.run_sync([mac], bars=True)
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()), ["Big drop", "Build-up (17.1)", "Intro (1.1)"])
        self.assertEqual(sorted(v["name"] for v in mac.cues("b.mp3").values()), ["Build-up (17.1)", "Drop (25.1)", "Intro (1.1)"])

    def test_phrase_names_and_colours_follow_customize_without_duplicates(self):
        """Customize: Drop renamed Peak and made pink: The Crate's cues follow, in place; Reset puts them back."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], bars=True)
        look = smartedit.look({"Drop": {"name": "Peak", "color": "#ff127b"}})
        self.run_sync([mac], bars=True, look=look)
        got = {v["name"]: v for v in mac.cues("a.mp3").values()}
        self.assertEqual(sorted(got), ["Build-up (17.1)", "Intro (1.1)", "Peak (25.1)"])
        self.assertEqual(cueedit.code(got["Peak (25.1)"]["color"]), cueedit.code("#ff127b"))
        self.run_sync([mac], bars=True, look={})
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()),
                         ["Build-up (17.1)", "Drop (25.1)", "Intro (1.1)"])

    def test_a_colour_you_gave_one_smart_cue_stays(self):
        """Drop recoloured purple in the Cue Editor: next sync keeps it; Customize's colours still reach the rest."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], bars=True)
        drop = next(v for v in mac.cues("a.mp3").values() if v["name"] == "Drop (25.1)")
        drop["color"] = "#6473ff"
        self.run_sync([mac], bars=True)
        self.run_sync([mac], bars=True, look=smartedit.look({"Intro": {"color": "#ff127b"}}))
        got = {v["name"]: v for v in mac.cues("a.mp3").values()}
        self.assertEqual(cueedit.code(got["Drop (25.1)"]["color"]), cueedit.code("#6473ff"))
        self.assertEqual(cueedit.code(got["Intro (1.1)"]["color"]), cueedit.code("#ff127b"))

    def held(self, places, at=45000):
        """The Drop's colour in each library and in the shared cues, by its time (each keeps its own names)."""
        rows = [p.cues("a.mp3") for p in places] + [cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"]["a.mp3"]["truth"]]
        return [cueedit.code(c) if (c := next(v for v in r.values() if abs(v["ms"] - at) < 100).get("color")) else None for r in rows]

    def four(self, points=PTS):
        """The Drop on all four libraries, kept in step."""
        self.dir = tempfile.mkdtemp(dir=self.tmp.name)  # (nothing kept from the last one)
        self.seed(points=[dict(p) for p in points])
        clock = mock.patch.dict(cues.CLOCK, {"a.mp3": 0.051})  # (an mp3's time on Engine: known, so its cues go there)
        clock.start()
        self.addCleanup(clock.stop)
        places = [Fake(k if k == "mac" else k + "@X", k, {"a.mp3": {}, "b.mp3": {}}) for k in ("mac", "usbdb", "usbanlz", "engine")]
        for _ in range(2):
            self.run_sync(places, keep=True, bars=True)
        return places

    def drop_on(self, place):
        return next(v for v in place.have["a.mp3"]["cues"].values() if abs(v["ms"] - 45000) < 100)

    def paint(self, places, i, color, at=45000):
        """That cue's colour changed (None: taken off) on library i, as it keeps colours, and the next sync."""
        key, v = next((k, v) for k, v in places[i].have["a.mp3"]["cues"].items() if abs(v["ms"] - at) < 100)
        v.pop("color", None)
        if color:
            v.update(color=cues.project(places[i].kind, key, {"ms": at, "color": color}, "")["color"])
        self.run_sync(places, keep=True, bars=True)

    def resave(self, places, late=0):
        """A player saves the whole stick again: its database in the player's own colours, the pad's default where a
        cue had none, its times later by the file's start."""
        for k, v in places[1].have["a.mp3"]["cues"].items():
            old = next((d for d, m in cues.DECK.items() if m == v.get("color")), v.get("color"))
            v.update(ms=v["ms"] + late, color=cues.project("usbdb", k, {"ms": v["ms"], "color": old or cues.DECK_DEFAULT[cues.letter(k)]}, "")["color"])
        for _ in range(3):
            self.run_sync(places, keep=True, bars=True)

    def test_a_colour_put_back_to_the_parts_own_stays(self):
        """Blue on a library, then red again, or taken off and then red: red is the Drop's own colour, and yours."""
        for i, kind in enumerate(("mac", "usbdb", "usbanlz", "engine")):
            for first in ("#305aff", None):
                with self.subTest(kind=kind, first=first):
                    places = self.four()
                    self.paint(places, i, first)
                    self.assertEqual(set(self.held(places)), {cueedit.code(first) if first else None})
                    self.paint(places, i, "#e62828")
                    for _ in range(2):
                        self.run_sync(places, keep=True, bars=True)
                    self.assertEqual(set(self.held(places)), {cueedit.code("#e62828")}, self.held(places))

    def test_every_colour_you_can_pick_stays(self):
        """Any of rekordbox's 16 colours on the Outro, in any library, reaches the others and stays (its purple changed
        to lavender went back: a player's own save of that purple, but only on the stick)."""
        from smartedit import MENU
        self.assertIn("#aa72ff", MENU)
        for i, kind in enumerate(("mac", "usbdb", "usbanlz", "engine")):
            for color in MENU:
                if (kind, color) == ("usbdb", "#aa72ff"):  # (a player's own save of the purple looks the same there)
                    continue
                with self.subTest(kind=kind, color=color):
                    places = self.four([*PTS, {"s": 60.0, "label": "Outro"}])
                    self.paint(places, i, color, 60000)
                    self.run_sync(places, keep=True, bars=True)
                    self.assertEqual(set(self.held(places, 60000)), {cueedit.code(color)})

    def test_a_colour_taken_off_a_late_cue_stays_off(self):
        """The player saved the cues later by the file's start: the note to leave it goes by the shared cues' time."""
        places = self.four()
        for v in places[1].have["a.mp3"]["cues"].values():
            v["ms"] += 51
        for _ in range(4):
            self.paint(places, 1, None)
            self.assertEqual(set(self.held(places)), {None}, self.held(places))

    def test_the_parts_colour_where_there_was_none_is_not_your_pick(self):
        """You made the Drop blue; one library had no colour for it at the last run and has the part's own red now (an
        older copy put back): no pick of yours, and your blue stays."""
        places = self.four()
        self.paint(places, 0, "#305aff")
        path = os.path.join(self.dir, "cues-state.json")
        st = cues.load(path, {})
        next(v for v in st["tracks"]["a.mp3"]["usbdb@X"].values() if v and abs(v["ms"] - 45000) < 100).pop("color")
        cues.save(path, st)
        self.paint(places, 1, "#e62828")
        self.run_sync(places, keep=True, bars=True)
        self.assertEqual(set(self.held(places)), {cueedit.code("#305aff")}, self.held(places))

    def test_a_players_save_changes_no_colour(self):
        """Nobody edited anything: the Outro keeps its purple (a player's own purple is another colour code), and a cue
        whose colour you took off doesn't come back in the pad's default."""
        points = [*PTS, {"s": 60.0, "label": "Outro"}]
        for late in (0, 51):
            with self.subTest(late=late):
                places = self.four(points)
                self.paint(places, 0, None)
                before = [self.held(places, at) for at in (0, 30000, 45000, 60000)]
                self.assertEqual(before[2:], [[None] * 5, [cueedit.code("#b432ff")] * 5])
                self.resave(places, late)
                self.assertEqual([self.held(places, at) for at in (0, 30000, 45000, 60000)], before)

    def test_a_colour_changed_or_taken_off_in_any_library_stays(self):
        """Kept in step: a smart cue's colour picked on one library reaches the others; one taken off stays off, three
        syncs on (Dec 25: it came back, as The Crate read it as its own and gave the part's colour again)."""
        for i, kind in enumerate(("mac", "usbdb", "usbanlz", "engine")):
            for color in ("#305aff", None):
                with self.subTest(kind=kind, color=color):
                    places = self.four()
                    self.assertEqual(set(self.held(places)), {cueedit.code("#e62828")})
                    self.drop_on(places[i]).pop("color")
                    if color:
                        self.drop_on(places[i]).update(cues.project(kind, "hot:C", {"ms": 45000, "color": color}, "") or {})
                    for _ in range(3):
                        self.run_sync(places, keep=True, bars=True)
                        got = self.held(places)
                        self.assertEqual(set(got), {cueedit.code(color) if color else None}, got)

    def test_a_decks_own_colour_is_not_your_edit(self):
        """A player that saves a pad in its default colour (its times later by the file's start) hasn't recoloured it, and a stick
        never seen before can't: the part's colour stays."""
        for new in (False, True):
            with self.subTest(new=new):
                places = self.four()
                if new:
                    st = cues.load(os.path.join(self.dir, "cues-state.json"), {})
                    st["tracks"]["a.mp3"].pop("usbdb@X")
                    cues.save(os.path.join(self.dir, "cues-state.json"), st)
                    self.drop_on(places[1])["color"] = "#305aff"
                else:
                    for k, v in places[1].have["a.mp3"]["cues"].items():
                        v.update(ms=v["ms"] + 51, color=cues.DECK_DEFAULT[cues.letter(k)])
                for _ in range(3):
                    self.run_sync(places, keep=True, bars=True)
                self.assertEqual(self.held(places)[-1], cueedit.code("#e62828"), self.held(places))

    def test_cues_taken_off_with_the_usb_out_still_go_by_every_name_they_had(self):
        """Bar numbers on, then off, then the song's smart cues taken off before the USB comes back: its cues there
        ("Drop (25.1)", or under an earlier Customize name) are still known as The Crate's and go (Codex)."""
        song = {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "bar": 1.875, "bars": True, "done": True,
                "lead": 0, "looks": [smartedit.look({"Drop": {"name": "Peak"}})]}
        numbered = smartedit.shown(song, song["points"][2])
        self.assertEqual(numbered, "Drop (25.1)")
        song["bars"] = False
        smartedit._off(song)
        usb = {"hot:C": {"ms": 45000, "name": "Drop (25.1)"}, "hot:D": {"ms": 45000, "name": "Peak (25.1)"},
               "hot:E": {"ms": 45000, "name": "Peak"}}
        self.assertEqual(cues.smart_ours(song, "usb", "a.mp3", usb), {"hot:C": None, "hot:D": None, "hot:E": None})

    def test_a_usb_away_for_many_customize_changes_still_knows_its_cues(self):
        """Ten phrase renames while a USB is out: its cue under the first name is still The Crate's (Codex)."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        first = smartedit.look({"Drop": {"name": "First peak"}})
        self.run_sync([mac], look=first)
        for i in range(10):
            self.run_sync([mac], look=smartedit.look({"Drop": {"name": "Peak %d" % i}}))
        self.run_sync([mac], look=smartedit.look({"Drop": {"name": "Peak 3"}}))  # (one used before: kept once)
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertIn(first, song["looks"])
        self.assertEqual(len(song["looks"]), len({json.dumps(x, sort_keys=True) for x in song["looks"]}))
        drop = next(p for p in song["points"] if p["label"].startswith("Drop"))
        ours = cues.smart_ours(song, "usb", "a.mp3", {"hot:C": {"ms": int(drop["s"] * 1000), "name": "First peak"}})
        self.assertEqual(ours, {"hot:C": drop["id"]})

    def test_a_point_renamed_on_the_page_still_owns_its_cue_under_an_earlier_phrase_name(self):
        """USB out through a Customize rename (Drop called Peak, then Drop again), then the point renamed on the page:
        the USB's "Peak (25.1)" is still The Crate's (Codex)."""
        song = {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "bar": 1.875, "bars": True, "done": True,
                "lead": 0, "look": {}, "looks": [smartedit.look({"Drop": {"name": "Peak"}})]}
        usb = {"hot:C": {"ms": 45000, "name": "Peak (25.1)"}}
        self.assertEqual(cues.smart_ours(song, "usb", "a.mp3", usb), {"hot:C": "2"})
        smartedit.apply({"songs": {"a.mp3": song}}, [{"op": "rename", "f": "a.mp3", "id": "2", "name": "Big drop"}])
        self.assertEqual(cues.smart_ours(song, "usb", "a.mp3", usb), {"hot:C": "2"})
        smartedit.apply({"songs": {"a.mp3": song}}, [{"op": "move", "f": "a.mp3", "id": "2", "s": 52.5}])
        self.assertEqual(cues.smart_ours(song, "usb", "a.mp3", usb), {"hot:C": "2"})

    def test_cues_again_still_knows_the_old_cues_by_every_name(self):
        """A song cued again: the old Drop (gone) and the moved Intro are still found by the names they had on a deck
        that was away, numbered or under an earlier Customize name."""
        have = {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "bar": 1.875, "bars": True, "done": True,
                "lead": 0, "look": {}, "looks": [smartedit.look({"Drop": {"name": "Peak"}, "Intro": {"name": "Open"}})]}
        got = {"points": [{"s": 1.875, "label": "Intro"}], "bar": 1.875, "lead": 0}
        got = smartcues.remap(have, got)
        got.update(bars=True, done=True, lead=0, look={}, looks=have["looks"])
        deck = {"hot:A": {"ms": 0, "name": "Open (1.1)"}, "hot:C": {"ms": 45000, "name": "Peak (25.1)"}}
        self.assertEqual(cues.smart_ours(got, "usb", "a.mp3", deck), {"hot:A": "0", "hot:C": None})

    def test_the_old_drop_pad_goes_to_the_drop_not_its_hit(self):
        """The old Drop snapped back a bar onto its line, with a Drop Hit where it was: the Drop keeps the old Drop's
        pad (the Hit, nearer, takes only a spare one) (Codex)."""
        have = {"points": [{"id": "0", "s": 0.0, "label": "Intro"}, {"id": "1", "s": 34.0, "label": "Drop"}],
                "bar": 2.0, "done": True, "lead": 0}
        got = {"points": [{"s": 0.0, "label": "Intro"}, {"s": 32.0, "label": "Drop"}, {"s": 34.0, "label": "Drop Hit"}],
               "bar": 2.0, "lead": 0}
        got = smartcues.remap(have, got)
        self.assertEqual({p["label"]: p["id"] for p in got["points"]}["Drop"], "1")
        self.assertEqual({p["label"]: p["id"] for p in got["points"]}["Drop Hit"], "2")

    def test_a_drop_heard_only_where_yours_is_still_loses_one(self):
        """Old Drops at 17 and 49, the one at 17 yours; a fresh look hears only 17: that's a drop lost, so the
        untouched Drop at 49 stays (Codex)."""
        bar = 2.0
        have = {"points": [{"id": "0", "s": 16 * bar, "label": "Drop"}, {"id": "1", "s": 48 * bar, "label": "Drop"}],
                "bar": bar, "done": True, "lead": 0, "down": 0.0}
        got = {"points": [{"s": 16 * bar, "label": "Drop"}], "bar": bar, "lead": 0, "down": 0.0}
        out = smartcues.rerun(have, got, lock={"0"})
        self.assertIn(("1", 48 * bar), {(p["id"], p["s"]) for p in out["points"]})

    def test_build_up_is_rekordbox_colour_32(self):
        """Build-up's colour is exactly rekordbox's hot cue colour 32, in the app and on the page."""
        self.assertEqual(smartedit.COLORS["Build-up"].lower(), cues.HOT[32])
        page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8").read()
        self.assertIn("'Build-up': '" + cues.HOT[32] + "'", page)

    def test_a_smart_memory_cue_follows_customize_in_its_own_palette(self):
        """A smart cue on a memory cue keeps rekordbox's 8 memory colours: Drop blue there, then made cyan in
        Customize, still changes (it's The Crate's colour, not yours) (Codex)."""
        song = {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "done": True, "lead": 0,
                "look": smartedit.look({"Drop": {"color": "#00e0ff"}}), "looks": [smartedit.look({"Drop": {"color": "#6473ff"}})]}
        had = cues.project("mac", "mem:45000", {"ms": 45000, "name": "Drop", "color": "#6473ff"}, "")
        want = cues.project("mac", "mem:45000", {"ms": 45000, "name": "Drop", "color": "#00e0ff"}, "")
        self.assertNotEqual(cueedit.code(had["color"]), cueedit.code(want["color"]))
        got = cues.smart_fix(song, "mac", "a.mp3", {"mem:45000": had})
        self.assertEqual(cueedit.code(got["mem:45000"]["color"]), cueedit.code(want["color"]))

    def test_a_song_worked_out_for_the_first_time_gets_the_bar_and_your_names(self):
        def find(dir, src, rels, places, budget, data=None, **k):  # (like smartcues.find: records made afresh)
            for r in rels:
                data["songs"][r] = {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "v": smartcues.VERSION}
            return data
        cues.smart_find = find
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], bars=True, look=smartedit.look({"Drop": {"name": "Peak"}}))
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()),
                         ["Build-up (17.1)", "Intro (1.1)", "Peak (25.1)"])

    def test_a_song_worked_out_in_a_sync_reads_your_cues_off_the_decks(self):
        """A 1.1 you set since the last sync says where bar 1 is in this one, not only in the one after it."""
        seen = {}
        def find(dir, src, rels, places, budget, data=None, own=None, **k):
            for r in rels:
                seen[r] = own(r, data["songs"].get(r) or {})
                data["songs"][r] = {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "v": smartcues.VERSION}
            return data
        cues.smart_find = find
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": {"ms": 1020, "name": "1.1Bars", "color": "#00ff00"}}, "b.mp3": {}})
        self.run_sync([mac], bars=True)
        self.assertEqual(seen, {"a.mp3": [1.02], "b.mp3": []})

    def test_a_song_on_no_deck_is_worked_out_again_when_your_cues_say_another_bar_1(self):
        """Nothing of its file changed since, but the cue you set did: its points count from another bar 1 now. Once
        its auto cues are on a deck, only you move them."""
        cues.smart_find = self.old[2]
        rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
        def run(**extra):
            path = os.path.join(self.src, "a.mp3")
            self.seed(size=os.path.getsize(path), rb=True, early="music", **{"from": "rekordbox", **extra})
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: worked.append(1) or {
                        "points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "down": 1.0, "from": "rekordbox",
                        "early": "yours"}), \
                    mock.patch.object(smartcues, "rb_grid", return_value=rb):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x.EXT", "x.DAT")}, own=lambda r, s, lead=None: mine)
        with open(os.path.join(self.src, "x.DAT"), "wb"):
            pass
        for mine, extra, want in (([1.02], {}, 1), ([], {}, 0), ([1.02], {"done": ["truth"], "put": ["0"]}, 0)):
            worked = []
            run(**extra)
            self.assertEqual((mine, extra, len(worked)), (mine, extra, want))
        self.assertEqual(smartcues.load(self.dir)["songs"]["a.mp3"]["early"], "music")

    def voted(self, places, truth, bases=None, **state):
        """What bar 1 is judged by, for a.mp3 kept in step: truth, the shared cues of the last sync."""
        t = {"truth": truth, **{p.name: dict(truth) for p in places}, **(bases or {})}
        return cues.smart_vote(self.dir, "a.mp3", {}, places, {"tracks": {"a.mp3": t}, **state}, {})

    def test_a_cue_you_moved_counts_only_where_it_is_now(self):
        """Pad A at 0 s in the shared cues and on the USB, moved to 1 s in rekordbox since: only 1 s says where bar 1
        is, and nothing is taken in or written by asking."""
        was, now = ({"ms": ms, "name": "1.1", "color": "#28e214"} for ms in (0, 1000))
        mac, usb = Fake("mac", "mac", {"a.mp3": {"hot:A": now}}), Fake("usbdb@X", "usbdb", {"a.mp3": {"hot:A": was}})
        truth = {"hot:A": dict(was)}
        self.assertEqual(self.voted([mac, usb], truth), [1.0])
        self.assertEqual(truth, {"hot:A": was})
        self.assertEqual((mac.cues("a.mp3")["hot:A"], usb.cues("a.mp3")["hot:A"]), (now, was))
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": was}})
        self.assertEqual(self.voted([mac, usb], truth), [0.0])  # (moved nowhere)
        self.assertEqual(sorted(self.voted([Fake("mac", "mac", {"a.mp3": {"hot:A": was, "hot:B": now}}), usb], truth)),
                         [0.0, 1.0])  # (a new one beside it: both)

    def test_a_cue_you_moved_in_serato_counts_only_where_it_is_now(self):
        was, now = ({"ms": ms, "name": "1.1", "color": "#28e214"} for ms in (0, 1000))
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": was}})
        t = {"truth": {"hot:A": was}, "mac": {"hot:A": was}, "serato@X": {"0": was}}
        def vote(cue, read=True):
            state = {"tracks": {"a.mp3": t}, "seratoAt": {"serato@X": {"a.mp3": 1} if read else {}}}
            got = cues.smart_vote(self.dir, "a.mp3", {}, [mac], state, {}, [("serato", {"hot:A": cue})], "/x/X")
            self.assertEqual(t["truth"], {"hot:A": was})
            return got
        self.assertEqual(vote(now), [1.0])
        self.assertEqual(vote(was), [0.0])
        self.assertEqual(vote(now, read=False), [0.0])  # (its first read: it waits for you, as in the sync)

    def test_a_first_reading_you_said_yes_to_counts_and_one_that_waits_does_not(self):
        """Traktor, VirtualDJ or Serato's cues, first read in this very sync: once you said yes they go in, so they say
        where bar 1 is already now, not only in the next one."""
        import safesync
        old = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", old)
        was, now = ({"ms": ms, "name": "1.1", "color": "#28e214"} for ms in (0, 1000))
        t = {"truth": {"hot:A": was}, "mac": {"hot:A": was}}
        with mock.patch.object(safesync, "sig", return_value="this one"):
            for ok, want in (((), [0.0]), (("this one",), [1.0])):
                mac = Fake("mac", "mac", {"a.mp3": {"hot:A": dict(was)}})
                state = {"tracks": {"a.mp3": t}, "seratoAt": {"serato@X": {}}}
                before = json.dumps(state, sort_keys=True)
                cues.GUARD = safesync.Guard(ok=ok)
                got = cues.smart_vote(self.dir, "a.mp3", {}, [mac], state, {}, [("serato", {"hot:A": dict(now)})], "/x/X")
                self.assertEqual((ok, got), (ok, want))
                self.assertEqual((json.dumps(state, sort_keys=True), mac.cues("a.mp3")), (before, {"hot:A": was}))

    def test_a_first_reading_that_waits_does_not_count_on_a_song_without_shared_cues_either(self):
        import safesync
        old = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", old)
        cue = {"ms": 1000, "name": "1.1", "color": "#28e214"}
        with mock.patch.object(safesync, "sig", return_value="this one"):
            for t in ({}, {"truth": {}}, {"truth": {"hot:A": None}, "mac": {"hot:A": None}}):
                for ok, want in (((), []), (("this one",), [1.0])):
                    mac = Fake("mac", "mac", {"a.mp3": {}})
                    cues.GUARD = safesync.Guard(ok=ok)
                    got = cues.smart_vote(self.dir, "a.mp3", {}, [mac], {"tracks": {"a.mp3": t}, "seratoAt": {}}, {},
                                          [("serato", {"hot:A": dict(cue)})], "/x/X")
                    self.assertEqual((t, ok, got), (t, ok, want))
        cues.GUARD = old
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": dict(cue)}})  # (never in step yet: what its apps have)
        self.assertEqual(cues.smart_vote(self.dir, "a.mp3", {}, [mac], {}, {}), [1.0])

    def test_an_edit_on_the_page_not_on_a_deck_yet_counts(self):
        """You moved pad A on the page since the last sync: this sync goes by where it is now, and changes nothing."""
        was = {"ms": 0, "name": "1.1", "color": "#28e214"}
        mac = Fake("mac", "mac", {"a.mp3": {"hot:A": dict(was)}})
        state = {"tracks": {"a.mp3": {"truth": {"hot:A": was}, "mac": {"hot:A": was}}}}
        before = json.dumps(state, sort_keys=True)
        cueedit.queue(self.dir, "a.mp3", {"hot:A": was}, {"hot:A": dict(was, ms=1000)})
        pads = cueedit.pending(self.dir)
        self.assertEqual(cues.smart_vote(self.dir, "a.mp3", {}, [mac], state, pads), [1.0])
        self.assertEqual((json.dumps(state, sort_keys=True), mac.cues("a.mp3")), (before, {"hot:A": was}))

    def test_a_vote_asks_you_nothing_and_leaves_what_waits_alone(self):
        import safesync
        old = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", old)
        cues.GUARD = g = safesync.Guard(ask=True)
        was, a, b = ({"ms": ms, "name": "1.1", "color": "#28e214"} for ms in (0, 1000, 2000))
        mac, usb = Fake("mac", "mac", {"a.mp3": {"hot:A": a}}), Fake("usbdb@X", "usbdb", {"a.mp3": {"hot:A": b}})
        self.voted([mac, usb], {"hot:A": dict(was)})
        self.assertIs(cues.GUARD, g)
        self.assertEqual((g.found, g.held), ([], set()))

    def test_points_your_cues_moved_on_from_go_on_no_deck_while_there_is_no_time(self):
        """Out of time before the song could be worked out again: its old points wait, and the next run clears that."""
        cues.smart_find = self.old[2]
        path = os.path.join(self.src, "a.mp3")
        with open(os.path.join(self.src, "x.DAT"), "wb"):
            pass
        self.seed(size=os.path.getsize(path), rb=True, early="music", v=smartcues.VERSION, **{"from": "rekordbox"})
        rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
        new = {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "down": 1.0, "from": "rekordbox",
               "early": "yours"}
        def find(budget, mine=(1.02,)):
            asked.clear()
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(new)), \
                    mock.patch.object(smartcues, "pssi_parts", return_value=([(0.0, "Intro"), (33.0, "Drop")], 1)), \
                    mock.patch.object(smartcues, "rb_grid", return_value=rb):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": (os.path.join(self.src, "x.DAT"),) * 2},
                               budget, own=lambda r, s, lead=None: asked.append(r) or list(mine))
            return smartcues.load(self.dir)["songs"]["a.mp3"]
        asked = []
        self.assertIsNone(find(-1, (0.02,)).get("stale"))  # (a preview has no time at all, but the check reads two
        # small files: bar 1 as yours say, so it shows as going on, as the sync does it)
        self.assertEqual(asked, ["a.mp3"])
        self.assertTrue(find(-1)["stale"])  # (yours say another: not before it's worked out again)
        self.assertIsNone(find(-1, (0.02,)).get("stale"))
        song = find(-1 - smartcues.CHECKS)
        self.assertTrue(song["stale"])
        self.assertEqual(asked, [])  # (long out of time: your cues aren't read for it either)
        self.assertTrue(smartedit.waiting(song, None, path))
        song = find(60)
        self.assertNotIn("stale", song)
        self.assertEqual(song["early"], "yours")
        self.assertEqual(find(60, ())["early"], "yours")  # (you took yours off: worked out again)
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(stale=True, early="music")
        smartcues.save(self.dir, data)
        with mock.patch.object(smartcues, "on_bars", side_effect=OSError):  # (rekordbox's files can't be read)
            self.assertTrue(find(60)["stale"])  # (not told to be right: it goes on waiting)
        self.assertEqual(asked, ["a.mp3"])  # (asked once)
        self.assertTrue(find(60, (0.02,)).get("stale") is None)  # (yours say the same bar 1: it goes on the decks)
        new.update({"from": "sound", "early": ""})  # (rekordbox's phrases can't be read just now: heard by ear)
        for i in range(1, smartcues.TRIES):
            song = find(60)
            self.assertEqual((song["stale"], song["from"], song["early"], song["tries"]), (True, "rekordbox", "music", i))
        new.update({"from": "rekordbox", "early": "yours"})
        song = find(60)
        self.assertEqual((song.get("stale"), song["early"], song.get("tries")), (None, "yours", None))
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(early="music", tries=smartcues.TRIES - 1)
        smartcues.save(self.dir, data)
        new.update({"from": "sound", "early": ""})
        self.assertEqual(find(60)["from"], "sound")  # (never readable again: by ear, as a new song without them)

    def test_points_from_another_analysis_or_file_wait_while_there_is_no_time(self):
        """Heard by ear, one bar 1: rekordbox has analysed the song since (or its file is another one), so which bar 1
        is right isn't known till it's worked out again."""
        cues.smart_find = self.old[2]
        path = os.path.join(self.src, "a.mp3")
        ear = {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "down": 1.0, "from": "sound", "early": ""}
        def find(budget, **was):
            if was:
                self.seed(**{"size": os.path.getsize(path), "rb": True, "early": "", "from": "sound", **was})
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(ear)):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x", "y")}, budget, own=lambda *a, **k: [])
            return smartcues.load(self.dir)["songs"]["a.mp3"]
        for was in ({"rb": False}, {"size": 5}):
            song = find(-1 - smartcues.CHECKS, **was)
            self.assertTrue(song.get("stale"), was)
            self.assertTrue(smartedit.waiting(song, None, path), was)
            self.assertNotIn("stale", find(60), was)
        self.assertNotIn("stale", find(-1 - smartcues.CHECKS, rb=True))  # (nothing changed: it goes on)

    def test_a_new_song_whose_phrases_cant_be_read_waits(self):
        """rekordbox has the song, but its analysis files can't be read just now, aren't there or have lost their end: by
        ear it has one bar 1, so it goes on no deck till they can be (TRIES runs at most)."""
        cues.smart_find = self.old[2]
        path, at = os.path.join(self.src, "a.mp3"), [os.path.join(self.src, n) for n in ("x.EXT", "x.DAT")]
        def tag(name, head, body=b""):
            return name + struct.pack(">II", 12 + len(head), 12 + len(head) + len(body)) + head + body
        grid = tag(b"PQTZ", struct.pack(">III", 0, 0x80000, 400),
                   b"".join(struct.pack(">HHI", i % 4 + 1, 12000, 1000 + i * 500) for i in range(400)))
        head = tag(b"PPTH", struct.pack(">I", 2), b"\0\0")
        ext, dat = (b"PMAI" + struct.pack(">II", 28, 28 + len(b)) + b"\0" * 16 + b
                    for b in (head + tag(b"PWV3", struct.pack(">III", 1, 100, 0x960000), b"\1" * 100), head + grid))
        def find(ext, dat):
            for p, data in zip(at, (ext, dat)):
                if os.path.exists(p):
                    os.remove(p)
                if data is not None:
                    with open(p, "wb") as f:
                        f.write(data)
            g = {"lead": 0.0, "secs": 200.0}
            with mock.patch.object(smartcues.beats, "analyse", return_value=(g, None)), \
                    mock.patch.object(smartcues, "bars", return_value=([1.0 + 2 * i for i in range(99)], 0.5)), \
                    mock.patch.object(smartcues, "profile", side_effect=lambda W, s, n: smartcues.np.zeros((len(s), 4))), \
                    mock.patch.object(smartcues, "place", side_effect=lambda *a: [dict(p) for p in PTS]):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": tuple(at)}, own=lambda *a, **k: [])
            return smartcues.load(self.dir)["songs"]["a.mp3"]
        for why, bad in {"no .DAT": (ext, None), "no .EXT": (None, dat), "a broken .DAT": (ext, b"x" * 99),
                         "a .DAT cut before its grid": (ext, dat[:-len(grid)]),
                         "an .EXT cut where a part ends": (ext[:28 + len(head)], dat)}.items():
            smartcues.save(self.dir, {"songs": {}, "since": 0})
            for i in range(1, smartcues.TRIES):
                song = find(*bad)
                self.assertEqual((song.get("stale"), song.get("tries"), len(song["points"])), (True, i, 3), why)
                self.assertTrue(smartedit.waiting(song, None, path), why)
                self.assertNotIn("unread", song)
            song = find(*bad)  # (never readable: by ear, for good)
            self.assertEqual((song.get("stale"), song.get("tries"), song["rb"]), (None, None, True), why)
        smartcues.save(self.dir, {"songs": {}, "since": 0})
        self.assertNotIn("stale", find(ext, dat))  # (read, and rekordbox has no phrases for it: nothing to wait for)

    def test_points_that_cant_be_checked_just_now_go_on_no_deck(self):
        """Your cues, or rekordbox's files, can't be read for a while: the points may be from another bar 1 than yours
        say, so they wait, and after TRIES runs the song is worked out afresh."""
        cues.smart_find = self.old[2]
        path = os.path.join(self.src, "a.mp3")
        self.seed(size=os.path.getsize(path), rb=True, early="yours", v=smartcues.VERSION, **{"from": "rekordbox"})
        new = {"points": [dict(p) for p in PTS], "bar": 2, "lead": 0, "down": 0, "from": "rekordbox", "early": "music"}
        def find(ok=None, budget=60):
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(new)), \
                    mock.patch.object(smartcues, "same_one", return_value=ok):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x", "y")}, budget)
            return smartcues.load(self.dir)["songs"]["a.mp3"]
        for i in range(1, smartcues.TRIES):
            song = find()
            self.assertEqual((song["stale"], song["tries"], song["early"]), (True, i, "yours"))
            self.assertTrue(smartedit.waiting(song, None, path))
        self.assertEqual(find(budget=-1)["tries"], smartcues.TRIES - 1)  # (a preview doesn't use a try up)
        song = find()
        self.assertEqual((song.get("stale"), song.get("tries"), song["early"]), (None, None, "music"))
        self.assertTrue(find()["stale"])
        self.assertEqual(find(True).get("stale", find(True).get("tries")), None)  # (readable, and right: they go on)

    def test_points_wait_while_rekordboxs_library_cant_be_read(self):
        """No analysis files are found for a song worked out from rekordbox's phrases: not by ear instead, on no deck
        till they're back, and by ear only after TRIES runs."""
        cues.smart_find = self.old[2]
        path = os.path.join(self.src, "a.mp3")
        got = {"points": [dict(p, s=p["s"] + 1) for p in PTS], "bar": 2, "lead": 0, "down": 0, "from": "sound", "early": ""}
        def find():
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(got)):
                smartcues.find(self.dir, self.src, ["a.mp3"], {})
            return smartcues.load(self.dir)["songs"]["a.mp3"]
        for extra in ({}, {"stale": True}):
            self.seed(size=os.path.getsize(path), rb=True, early="music", **{"from": "rekordbox", **extra})
            for i in range(1, smartcues.TRIES):
                song = find()
                self.assertEqual((song["stale"], song["tries"], song["from"], song["rb"]), (True, i, "rekordbox", True))
                self.assertEqual([p["s"] for p in song["points"]], [p["s"] for p in PTS])
                self.assertTrue(smartedit.waiting(song, None, path))
            song = find()
            self.assertEqual((song["from"], song.get("stale"), song["rb"]), ("sound", None, False))
        self.seed(size=os.path.getsize(path), rb=False, early="", gs="old", **{"from": "sound"})
        self.assertEqual(find()["points"][0]["s"], 1.0)  # (one heard by ear before: nothing to wait for)

    def test_your_cues_not_readable_is_not_none_of_yours(self):
        """cues-state.json can't be read: the points go on waiting as they are, not worked out as if you'd taken yours
        off; no file at all is none of yours."""
        cues.smart_find = self.old[2]
        path, state = os.path.join(self.src, "a.mp3"), os.path.join(self.dir, "cues-state.json")
        rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
        self.seed(size=os.path.getsize(path), rb=True, early="yours", **{"from": "rekordbox"})
        have = smartcues.load(self.dir)["songs"]["a.mp3"]
        with mock.patch.object(smartcues, "rb_grid", return_value=rb):
            for bad in ("{", "[]"):
                with open(state, "w") as f:
                    f.write(bad)
                self.assertIsNone(smartcues.same_one(dict(have), ("e", "d"), smartcues.yours_at(self.dir, "a.mp3")), bad)
                self.assertEqual(cuelearn.yours(self.dir, "a.mp3"), [])  # (Learn goes on without)
            os.remove(state)
            self.assertIs(smartcues.same_one(dict(have), ("e", "d"), smartcues.yours_at(self.dir, "a.mp3")), False)

    def test_a_nameless_smart_cue_only_in_the_usbs_files_is_no_vote(self):
        """The USB's DAT files keep no names: one of The Crate's for another format of the song, only there, is The
        Crate's still once the shared cues take it in; one of yours there counts."""
        twin = {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "bar": 1.875, "lead": 0, "put": ["0", "1", "2"],
                "placed": 3, "done": ["truth"]}
        def vote(ms, twins, *more):
            at = [Fake("usbdb@X", "usbdb", {"a.mp3": dict(*more)}), Fake("usbanlz@X", "usbanlz", {"a.mp3": {
                "hot:A": {"ms": ms, "name": "", "color": ""}}})]
            return cues.smart_vote(self.dir, "a.mp3", {}, at, {"tracks": {}}, {}, twins=twins)
        put = int(cues.smart_marks(twin, "usbanlz", "a.mp3")[1][0])
        self.assertEqual(vote(put, [twin]), [])
        self.assertEqual(vote(put, []), [put / 1000])  # (no twin has it: yours)
        self.assertEqual(vote(put + 5000, [twin]), [put / 1000 + 5])
        self.assertEqual(vote(put, [twin], {"hot:A": {"ms": put, "name": "mine", "color": ""}}), [put / 1000])

    def test_your_cues_lost_half_way_are_not_taken_as_none(self):
        """Your cues could be read when the points were checked, but not when they were worked out: that's not known,
        not none of yours, so nothing goes on a deck till they can be read again (TRIES runs at most)."""
        cues.smart_find = self.old[2]
        path = os.path.join(self.src, "a.mp3")
        rb = [(1.0 + i * 0.5, i % 4 + 1) for i in range(400)]
        def points(path, pssi=None, step=None, grid=None, own=None, lead=0.5):
            try:
                early = "yours" if own(lead) else "music"
            except OSError:
                early = "music"
            return {"points": [dict(p, s=p["s"] + 1) for p in PTS], "bar": 1.875, "lead": lead, "down": 1.0,
                    "from": "rekordbox", "early": early}
        def find(reads, lead=0.5):
            asked = []
            def own(rel, song, lead=None):
                asked.append(lead)
                if not reads[min(len(asked), len(reads)) - 1]:
                    raise OSError("locked")
                return [1.0]
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: points(*a, lead=lead, **k)), \
                    mock.patch.object(smartcues, "rb_grid", return_value=rb):
                smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x", "y")}, own=own)
            return smartcues.load(self.dir)["songs"]["a.mp3"], asked
        seed = dict(size=os.path.getsize(path), rb=True, early="music", **{"from": "rekordbox"})
        self.seed(**seed)
        for i in range(1, smartcues.TRIES):
            song, _ = find([True, False])
            self.assertEqual((song.get("stale"), song.get("tries"), song["points"][0]["s"]), (True, i, 0.0))
            self.assertTrue(smartedit.waiting(song, None, path))
        song, _ = find([True, True])
        self.assertEqual((song.get("stale"), song.get("tries"), song["early"]), (None, None, "yours"))
        self.seed(**seed)
        song, asked = find([True, False], lead=0)  # (heard on the same clock: read once, and both go by it)
        self.assertEqual((song.get("stale"), song["early"], asked), (None, "yours", [0]))
        smartcues.save(self.dir, {"songs": {}, "since": 0})  # (a new song: kept, but on no deck)
        song, _ = find([False])
        self.assertEqual((song.get("stale"), song.get("tries"), len(song["points"])), (True, 1, 3))
        self.assertTrue(smartedit.waiting(song, None, path))
        song, _ = find([True])
        self.assertEqual((song.get("stale"), song.get("tries"), song["early"]), (None, None, "yours"))

    def test_songs_put_off_come_first_next_run(self):
        """Out of time each run after one song (each fails to say a bar 1, and the first ones never settle): the next
        run goes on where this one stopped, so every song gets its turn; the page's still come first."""
        rels = [c + ".mp3" for c in "abcde"]
        for r in rels:
            open(os.path.join(self.src, r), "wb").close()
        def run(both=(), rels=rels):
            clock, seen = [0.0], []
            def points(path, *a, **k):
                seen.append(os.path.basename(path)[0])
                clock[0] += 100
                raise OSError("not just now")
            data = smartcues.load(self.dir)
            data["both"] = list(both)
            for r in data["songs"].values():  # (as its file changing each time would)
                r["size"] = -1
            smartcues.save(self.dir, data)
            with mock.patch.object(smartcues, "points", side_effect=points), \
                    mock.patch.object(smartcues.time, "time", side_effect=lambda: clock[0]):
                smartcues.find(self.dir, self.src, rels, {}, 150, own=lambda *a: [])
            return "".join(seen)
        self.assertEqual([run() for _ in range(4)], ["ab", "cd", "ea", "bc"])
        self.assertEqual(run(["b.mp3"]), "bd")  # (the page's song first, then on from where it was)
        self.assertEqual(run(rels=["a.mp3"]), "a")  # (another run, of one song: the place is kept)
        self.assertEqual([run(), run(rels=rels[:3]), run()], ["ea", "bc", "ab"])

    def test_a_replace_waits_for_your_cues_too(self):
        path = os.path.join(self.src, "a.mp3")
        self.seed(size=os.path.getsize(path), rb=True, early="yours", **{"from": "rekordbox"})
        before = smartcues.load(self.dir)["songs"]["a.mp3"]
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            f.write("{")
        def points(path, pssi=None, step=None, grid=None, own=None):
            try:
                own(0)
            except Exception:
                pass
            return {"points": [dict(PTS[0])], "bar": 2, "lead": 0, "down": 0, "from": "rekordbox", "early": "music"}
        with mock.patch.object(smartcues, "points", side_effect=points):
            self.assertIsNone(smartcues.redo(self.dir, self.src, "a.mp3"))
            self.assertEqual(smartcues.load(self.dir)["songs"]["a.mp3"], before)
            os.remove(os.path.join(self.dir, "cues-state.json"))
            self.assertEqual(len(smartcues.redo(self.dir, self.src, "a.mp3")["points"]), 1)

    def test_a_replace_on_the_page_never_goes_without_your_cues(self):
        """The Cue Editor's Replace all cues, on points to work out again (stale): your cues unreadable is an error
        for the page (app.smart_for), never points as if you had none; readable, both steps go by one reading."""
        path, state = os.path.join(self.src, "a.mp3"), os.path.join(self.dir, "cues-state.json")
        self.seed(size=os.path.getsize(path), rb=True, early="yours", stale=True, pst="", **{"from": "rekordbox"})
        def points(path, pssi=None, step=None, grid=None, own=None, **k):
            try:
                own(0)
            except Exception:
                pass
            return {"points": ["afresh"]}
        with open(state, "w") as f:
            f.write("{")
        with mock.patch.object(smartcues, "points", side_effect=points), \
                mock.patch.object(smartcues, "rb_grid", return_value=[]), \
                mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": ("e", "d")}):
            with self.assertRaises(OSError):
                smartcues.fresh(self.dir, self.src, "a.mp3")
            os.remove(state)
            with mock.patch.object(cuelearn, "yours", wraps=cuelearn.yours) as read:
                self.assertEqual(smartcues.fresh(self.dir, self.src, "a.mp3"), {"points": ["afresh"]})
            self.assertEqual(read.call_count, 1)

    def test_a_replace_never_takes_points_worked_out_before_while_your_cues_cant_be_read(self):
        """Not stale: unreadable cues are an error too, with rekordbox's phrases there or not; phrases alone gone, the
        points stay (your cues say nothing new)."""
        path, state = os.path.join(self.src, "a.mp3"), os.path.join(self.dir, "cues-state.json")
        self.seed(size=os.path.getsize(path), rb=True, early="music", pst="", **{"from": "rekordbox"})
        for pssi in ({"a.mp3": ("e", "d")}, {}):
            with mock.patch.object(smartcues, "points", return_value="by ear"), \
                    mock.patch.object(smartcues, "rb_grid", return_value=[]), \
                    mock.patch.object(cuelearn, "pssi_of", return_value=pssi):
                with open(state, "w") as f:
                    f.write("{")
                with self.assertRaises(OSError, msg=pssi):
                    smartcues.fresh(self.dir, self.src, "a.mp3")
                os.remove(state)
                self.assertEqual(len(smartcues.fresh(self.dir, self.src, "a.mp3")["points"]), 3, pssi)

    def test_a_replace_waits_for_rekordboxs_phrases(self):
        """rekordbox has the song's phrases but they can't be read just now: by ear its bar 1 may be another one, so a
        redo leaves the song as it was and the page gets an error; readable again, both go on."""
        path = os.path.join(self.src, "a.mp3")
        files = tuple(os.path.join(self.dir, "ANLZ0000." + x) for x in ("EXT", "DAT"))
        for p in files:
            open(p, "w").close()
        self.seed(size=os.path.getsize(path), rb=True, early="music", stale=True, pst="",
                  v=smartcues.VERSION - 1, **{"from": "rekordbox"})
        before = smartcues.load(self.dir)["songs"]["a.mp3"]
        got = {"points": [dict(PTS[0])], "bar": 2, "lead": 0, "down": 0, "from": "sound", "early": "music"}
        with mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": files}):
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: {**got, "unread": True}):
                self.assertIsNone(smartcues.redo(self.dir, self.src, "a.mp3", files))
                self.assertEqual(smartcues.load(self.dir)["songs"]["a.mp3"], before)
                with self.assertRaisesRegex(OSError, "rekordbox"):
                    smartcues.fresh(self.dir, self.src, "a.mp3")
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(got)):
                self.assertEqual(len(smartcues.fresh(self.dir, self.src, "a.mp3")["points"]), 1)
                self.assertEqual(len(smartcues.redo(self.dir, self.src, "a.mp3", files)["points"]), 1)

    def test_a_replace_never_waits_for_phrases_that_wont_come_back(self):
        """rekordbox's files of the song aren't there (cleaned up, or never made), or its points were by ear already:
        a Replace and a Redo go by the sound at once. "Can't be read just now" for good was all you ever got."""
        path, there = os.path.join(self.src, "a.mp3"), tuple(os.path.join(self.dir, "ANLZ0000." + x) for x in ("EXT", "DAT"))
        for p in there:
            open(p, "w").close()
        got = {"points": [dict(PTS[0])], "bar": 2, "lead": 0, "down": 0, "from": "sound", "early": "music", "unread": True}
        for files, was in ((("e", "d"), "rekordbox"), ((there[0], "d"), "rekordbox"), (there, "sound")):
            self.seed(size=os.path.getsize(path), rb=True, early="music", stale=True, pst="",
                      v=smartcues.VERSION - 1, **{"from": was})
            with mock.patch.object(cuelearn, "pssi_of", return_value={"a.mp3": files}), \
                    mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: dict(got)):
                new = smartcues.fresh(self.dir, self.src, "a.mp3")
                self.assertEqual((len(new["points"]), "unread" in new), (1, False), (files, was))
                song = smartcues.redo(self.dir, self.src, "a.mp3", files)
                self.assertEqual((len(song["points"]), "unread" in song), (1, False), (files, was))

    def test_what_waits_for_rekordboxs_phrases(self):
        for got, waits in (({"from": "rekordbox"}, False), ({"from": "sound"}, True),
                           ({"from": "sound", "gridoff": [1, 0]}, False),  # (read; the sound had the last word)
                           ({"from": "sound", "gridoff": [1, 0], "unread": False}, False),
                           ({"from": "sound", "gridoff": [1, 0], "unread": True}, True)):
            self.assertEqual(smartcues.by_ear(got), waits, got)

    def test_points_of_an_older_version_go_on_no_deck(self):
        """A run out of time before it works a song out again: the older points aren't put on a deck, where they'd stay
        for good (on_deck()); one already there keeps its own."""
        song = {"points": [dict(PTS[0])], "gs": ""}
        for v, waits in ((smartedit.VERSION, False), (6, True), (smartedit.FIX, True), (None, True)):
            self.assertEqual(smartedit.waiting({**song, "v": v}, None, "a.mp3"), waits, v)
        for on in ({"put": ["1"]}, {"done": ["truth"]}, {"placed": 1}):
            self.assertFalse(smartedit.waiting({**song, "v": 6, **on}, None, "a.mp3"), on)

    def test_a_nameless_smart_cue_stays_no_vote_once_the_shared_cues_have_it(self):
        """The run after: the shared cues took it in without a name, and it is The Crate's still, for a sync, a Replace
        and Learn; once you name it or move it, it's yours."""
        self.seed()
        data = smartcues.load(self.dir)
        data["songs"] = {"a.flac": {"points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "bar": 1.875, "lead": 0,
                                    "v": smartcues.VERSION, "put": ["0", "1", "2"], "placed": 3, "done": ["truth"]}}
        smartcues.save(self.dir, data)
        twin = data["songs"]["a.flac"]
        put = int(cues.smart_marks(twin, "usbanlz", "a.mp3")[1][0])
        at = [Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}}), Fake("usbanlz@X", "usbanlz", {"a.mp3": {
            "hot:A": {"ms": put, "name": "", "color": ""}, "hot:B": {"ms": put + 9000, "name": "", "color": ""}}, "b.mp3": {}})]
        def state():
            with open(os.path.join(self.dir, "cues-state.json")) as f:
                return json.load(f)
        def vote():
            return sorted(cues.smart_vote(self.dir, "a.mp3", {}, at, state(), {}, twins=[twin]))
        def yours():
            with mock.patch("dj.options", return_value={"cues": True}):
                return sorted(c["ms"] for c in cuelearn.yours(self.dir, "a.mp3", strict=True))
        mine = put + 9000
        for i in range(2):
            self.run_sync(at, smart="off", keep=True)
            self.assertEqual(set(state()["tracks"]["a.mp3"]["truth"]), {"hot:A", "hot:B"})
            self.assertEqual((vote(), yours()), ([mine / 1000], [mine]), i)
        at[0].have["a.mp3"]["cues"]["hot:A"] = {"ms": put, "name": "my build", "color": ""}
        self.assertEqual(vote(), [put / 1000, mine / 1000])  # (named on a deck: yours at once)
        self.run_sync(at, smart="off", keep=True)
        self.assertEqual((vote(), yours()), ([put / 1000, mine / 1000], [put, mine]))
        self.assertNotIn("a.mp3", state().get("nameless") or {})

    def test_a_nameless_smart_cue_is_no_vote_with_cues_not_kept_in_step(self):
        """Every deck has it once it was shared: with sharing off since, it's The Crate's in each of them still."""
        _, at, put = self.twin_nameless()
        at.append(Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}}))
        self.run_sync(at, smart="off", keep=True)
        for p in at:
            self.assertEqual(p.cues("a.mp3")["hot:A"]["ms"], put, p.name)
        data = smartcues.load(self.dir)
        data["songs"].pop("a.flac")  # (the .flac gone since: its note alone says whose it is)
        smartcues.save(self.dir, data)
        got = {}
        def find(dir, src, rels, places, budget, data=None, own=None, **k):
            got.update({r: sorted(set(own(r, data["songs"].get(r) or {}))) for r in rels})
            return data
        cues.smart_find = find
        for keep in (True, False):
            self.run_sync(at, keep=keep)
            self.assertEqual(got["a.mp3"], [], keep)
        at[2].have["a.mp3"]["cues"]["hot:A"] = {"ms": put + 9000, "name": "", "color": ""}
        self.run_sync(at)
        self.assertEqual(got["a.mp3"], [(put + 9000) / 1000])  # (moved in one: yours there)
        engine = Fake("engine@X", "engine", {"a.mp3": {"hot:A": {"ms": cues.smart_clock("engine", "a.mp3", 0.5)(
            put / 1000), "name": "", "color": ""}}})  # (on its own clock there)
        for state, n in (({"nameless": {"a.mp3": {"hot:A": put}}}, 0), (None, 1)):
            self.assertEqual(len(cues.smart_own("a.mp3", {"lead": 0.5}, [engine], {}, state=state)), n)

    def test_a_nameless_smart_cue_you_moved_is_yours(self):
        state = {"nameless": {"a.mp3": {"hot:A": 30000}}}
        for cue, want in (({"ms": 30000, "name": ""}, {"hot:A"}), ({"ms": 31000, "name": ""}, set()),
                          ({"ms": 30000, "name": "x"}, set()), ({"ms": 30000, "name": "", "end": 34000}, set()),
                          ({"ms": 30000, "name": "", "end": None}, {"hot:A"}), (None, set())):
            self.assertEqual(cues.nameless_kept(state, "a.mp3", {"hot:A": cue}), want, cue)

    def test_a_library_that_cant_be_read_is_not_one_without_your_cues(self):
        """rekordbox's, the USB's, Traktor's or Serato's cues can't be read just now: which bar 1 yours say isn't known,
        kept in step or not, so the songs wait (find() asks again next run); songs Serato can read go on."""
        got = {}
        def find(dir, src, rels, places, budget, data=None, own=None, **k):
            for r in rels:
                try:
                    got[r] = own(r, data["songs"].get(r) or {})
                except OSError:
                    got[r] = None
            return data
        cues.smart_find = find
        def run(keep, missing=(), failed=()):
            got.clear()
            self.seed()
            state = os.path.join(self.dir, "cues-state.json")
            if os.path.exists(state):  # (each case on its own)
                os.remove(state)
            mac = Fake("mac", "mac", {"a.mp3": {"hot:A": {"ms": 1020, "name": "1.1Bars", "color": ""}}, "b.mp3": {}})
            def gather(src, usb, rels, mac_db, is_open, problems, dir=None, unread=None, **k):
                unread |= set(missing)
                return [mac], [], []
            def reader(dir, usb, rels):
                def read(rel):
                    return []
                read.failed = set(failed)
                return read
            cues.gather = gather
            with mock.patch.object(cues, "serato_reader", reader):
                cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart="all", keep=keep, is_open=lambda: False)
            return dict(got)
        for keep in (True, False):
            self.assertEqual(run(keep), {"a.mp3": [1.02], "b.mp3": []}, keep)
            for kind in ("mac", "usb", "other"):
                self.assertEqual(run(keep, [kind]), {"a.mp3": None, "b.mp3": None}, (keep, kind))
            self.assertEqual(run(keep, failed=["a.mp3"]), {"a.mp3": None, "b.mp3": []}, keep)

    def test_one_songs_unreadable_usb_file_makes_only_that_song_wait(self):
        """Its analysis file on the USB is cut off, so a cue of yours there can't be seen: not the same as none."""
        got, usb = {}, os.path.join(self.dir, "USB")
        os.makedirs(usb)
        with open(os.path.join(usb, "a.DAT"), "wb") as f:
            f.write(b"PMAI")
        have = lambda *a: {"a.mp3": {"anlz": "/a.DAT", "cues": {}},  # noqa: E731
                           "b.mp3": {"anlz": "/none.DAT", "cues": {}}}
        def find(dir, src, rels, places, budget, data=None, own=None, **k):
            for r in rels:
                try:
                    got[r] = own(r, data["songs"].get(r) or {})
                except OSError:
                    got[r] = None
            return data
        cues.smart_find, cues.gather = find, self.old[0]
        with mock.patch.object(cues, "usb_db", return_value=os.path.join(usb, "a.DAT")), \
                mock.patch("rekordbox_usb.opened", return_value=mock.Mock()), \
                mock.patch.object(cues, "usbdb_read", side_effect=have), \
                mock.patch.object(cues, "mac_open", side_effect=FileNotFoundError):
            for keep in (True, False):
                got.clear()
                self.seed()
                cues.sync(self.dir, self.src, usb, rels=["a.mp3", "b.mp3"], smart="all", keep=keep, is_open=lambda: False)
                self.assertEqual(got, {"a.mp3": None, "b.mp3": []}, keep)
        for bad in (OSError, ValueError):  # (whole, but it can't be read or made out)
            failed = set()
            with mock.patch.object(cues, "anlz_short", return_value=False), \
                    mock.patch.object(cues, "anlz_merged", side_effect=bad):
                self.assertEqual((cues.anlz_read(usb, have(), failed), failed), ({}, {"a.mp3"}))

    def test_a_new_song_waits_while_rekordbox_cant_be_read(self):
        """rekordbox's library on this Mac is there but can't be read: its phrases aren't known, so a new song worked
        out by ear goes on no deck, however many runs that takes, nor once it can be read till it's worked out again."""
        cues.smart_find = self.old[2]
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        def sync(missing=(), kind="sound", budget=60, mac=None):
            def gather(src, usb_, rels, mac_db, is_open, problems, dir=None, unread=None, **k):
                unread |= set(missing)
                return ([mac] if mac else []) + [usb], [], []
            cues.gather = gather
            got = {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, "down": 0, "from": kind, "early": ""}
            with mock.patch.object(smartcues, "points", side_effect=lambda *a, **k: json.loads(json.dumps(got))), \
                    mock.patch.object(cues, "analyses", return_value={"a.mp3": "x.DAT"} if mac else {}):
                cues.sync(self.dir, self.src, "", rels=["a.mp3"], smart="all", keep=True, budget=budget,
                          is_open=lambda: False)
            return len(usb.cues("a.mp3"))
        for i in range(smartcues.TRIES + 1):
            self.assertEqual(sync(["mac"]), 0, i)
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.assertEqual(sync(mac=mac, budget=-1), 0)  # (readable, no time left to work it out again)
        self.assertEqual(sync(mac=mac, kind="rekordbox"), 3)
        self.assertEqual(sync(["mac"]), 3)  # (on a deck: it stays)

    def test_a_new_song_without_rekordbox_here_goes_by_ear(self):
        self.seed(**{"from": "sound", "early": ""})
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([usb])  # (no rekordbox on this Mac: nothing to wait for)
        self.assertEqual(len(usb.cues("a.mp3")), 3)

    def twin_nameless(self):
        """a.flac's smart cue on a.mp3's pad A, in the USB's analysis file alone: (the .flac's record, places, its ms)."""
        self.seed()
        data = smartcues.load(self.dir)
        twin = data["songs"]["a.flac"] = {"points": [dict(PTS[2], id="0")], "bar": 1.875, "lead": 0, "placed": 1,
                                          "v": smartcues.VERSION, "put": ["0"], "done": ["truth"]}
        smartcues.save(self.dir, data)
        put = int(cues.smart_marks(twin, "usbanlz", "a.mp3")[0][0])
        return twin, [Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}}), Fake("usbanlz@X", "usbanlz", {
            "a.mp3": {"hot:A": {"ms": put, "name": "", "color": ""}}, "b.mp3": {}})], put

    def test_a_nameless_smart_cue_is_known_though_this_run_adds_others(self):
        """The Crate's own cues for other pads go into the shared cues first: the nameless one is no less its own."""
        twin, at, put = self.twin_nameless()
        def place(rel, song, places, truth, writes, marks, keep=False, serato=None):
            if rel == "a.mp3":
                truth["hot:B"] = {"ms": 1000, "name": "Intro", "color": ""}
        with mock.patch.object(cues, "smart_place", side_effect=place):
            self.run_sync(at, keep=True)
        with open(os.path.join(self.dir, "cues-state.json")) as f:
            state = json.load(f)
        self.assertEqual(set(state["tracks"]["a.mp3"]["truth"]), {"hot:A", "hot:B"})
        self.assertEqual(state["nameless"], {"a.mp3": {"hot:A": put}})
        self.assertEqual(cues.smart_vote(self.dir, "a.mp3", {}, at, state, {}, twins=[twin]), [1.0])

    def test_undo_brings_back_whose_a_nameless_cue_is(self):
        """You name it or move it on a deck and take that run back: The Crate's again, no vote (the mark that says so
        went with the edit). Put them back too, and its own Undo leaves it yours again."""
        twin, at, put = self.twin_nameless()
        def load(name):
            with open(os.path.join(self.dir, name)) as f:
                return json.load(f)
        def now():
            state = load("cues-state.json")
            return (state["tracks"]["a.mp3"]["truth"]["hot:A"]["ms"], state.get("nameless") or {},
                    cues.smart_vote(self.dir, "a.mp3", {}, at, state, {}, twins=[twin]))
        self.run_sync(at, smart="off", keep=True)
        crates = (put, {"a.mp3": {"hot:A": put}}, [])
        self.assertEqual(now(), crates)
        for ms, name in ((put, "my build"), (put + 5000, "")):
            at[0].have["a.mp3"]["cues"]["hot:A"] = {"ms": ms, "name": name, "color": ""}
            self.run_sync(at, smart="off", keep=True)
            yours = (ms, {}, [ms / 1000])
            self.assertEqual(now(), yours)
            run = load("cues-history.json")[-1]["time"]
            cues.sync(self.dir, self.src, "", rels=["a.mp3"], smart="off", keep=True, is_open=lambda: False,
                      mend={"run": run, "fix": {"a.mp3": {"hot:A": {"ms": put, "name": "", "color": ""}}}})
            self.assertEqual(now(), crates)
            cues.undo(self.dir, self.src, "", is_open=lambda: False)
            self.assertEqual(now(), yours)
            cues.undo(self.dir, self.src, "", is_open=lambda: False)
            self.assertEqual(now(), crates)

    def test_a_nameless_smart_cue_is_no_vote_beside_your_edit(self):
        """Your cue on another pad, set on the page since the last sync, counts; the nameless one still doesn't."""
        twin, at, put = self.twin_nameless()
        cueedit.queue(self.dir, "a.mp3", {}, {"hot:B": {"ms": 1000, "name": "mine", "color": ""}})
        pads = cueedit.pending(self.dir)
        self.assertEqual(cues.smart_vote(self.dir, "a.mp3", {}, at, {}, pads, twins=[twin]), [1.0])
        cueedit.queue(self.dir, "a.mp3", {}, {"hot:A": {"ms": put, "name": "", "color": ""}})  # (set there by you)
        pads = cueedit.pending(self.dir)
        self.assertIn(put / 1000, cues.smart_vote(self.dir, "a.mp3", {}, at, {}, pads, twins=[twin]))

    def test_serato_tags_that_cant_be_read_are_told_from_none(self):
        import serato
        usb = os.path.join(self.dir, "USB")
        os.makedirs(os.path.join(usb, "_Serato_"))
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        with mock.patch("place.folder", return_value=self.src), \
                mock.patch("layout.places", side_effect=lambda folder, rels: {r: r for r in rels}):
            read = cues.serato_reader(self.dir, usb, ["a.mp3", "gone.mp3"])
        with mock.patch.object(serato, "cues", side_effect=OSError("I/O error")):
            self.assertEqual((read("a.mp3"), read("gone.mp3"), read.failed), ([], [], {"a.mp3"}))
        with mock.patch.object(serato, "cues", return_value={0: {"ms": 5, "name": "x"}}):
            self.assertEqual((read("a.mp3"), read.failed), ([("serato", {"hot:A": {"ms": 5, "name": "x"}})], set()))
        self.assertEqual(cues.serato_reader(self.dir, "", ["a.mp3"]).failed, set())

    def test_another_formats_smart_cue_on_this_files_clock_is_no_vote(self):
        """An .flac's smart cue shared with its .mp3 is on the .mp3's clock there, which starts 38 ms later: still The
        Crate's, in Serato's tags as in the shared cues; a cue of yours elsewhere counts."""
        twin = {"points": [{"s": 1.0, "label": "Start", "id": "0"}], "bar": 1.875, "lead": 0, "put": ["0"], "placed": 1,
                "done": ["truth"]}
        ms, names, _ = cues.smart_marks({**twin, "lead": 0.038}, "serato", "a.mp3")[0]
        self.assertGreater(abs(ms - cues.smart_marks(twin, "serato", "a.mp3")[0][0]), smartedit.NEAR_MS)
        def vote(ms):
            return cues.smart_own("a.mp3", {}, [], {}, [("serato", {"hot:A": {"ms": ms, "name": sorted(names)[0]}})],
                                  twins=[twin], lead=0.038)
        self.assertEqual(vote(ms), [])
        self.assertEqual(len(vote(ms + 5000)), 1)

    TWIN = {"points": [{"s": 1.0, "label": "Start", "id": "0"}], "bar": 1.875, "lead": 0, "put": ["0"], "placed": 1,
            "done": ["truth"]}

    def test_another_formats_smart_cue_in_serato_is_never_taken_for_your_edit(self):
        """On the .flac's clock or the .mp3's, on a copy read before or for the first time: known as The Crate's where
        Serato has it, before it's turned to rekordbox's clock (there it'd be 28 ms off its own time)."""
        import safesync
        self.addCleanup(setattr, cues, "GUARD", cues.GUARD)
        name = sorted(cues.smart_marks(self.TWIN, "serato", "a.mp3")[0][1])[0]
        for ms, want in ((1000, []), (1000 - 28, []), (6000, [6.028])):
            for read in (True, False):
                state = {"tracks": {"a.mp3": {"truth": {}, **({"serato@X": {}} if read else {})}},
                         "seratoAt": {"serato@X": {"a.mp3": 1} if read else {}}}
                with mock.patch.object(safesync, "sig", return_value="this one"):
                    cues.GUARD = safesync.Guard(ok=["this one"])
                    got = cues.smart_vote(self.dir, "a.mp3", {}, [Fake("mac", "mac", {"a.mp3": {}})], state, {},
                                          [("serato", {"hot:A": {"ms": ms, "name": name, "color": ""}})], "/x/X",
                                          twins=[self.TWIN], lead=0.038)
                self.assertEqual([round(s, 3) for s in got], want, (ms, read))

    def serato_usb(self, have):
        """A USB Serato has used, its copy of a.mp3 with these pads: (the USB, what add_cues() is asked to write)."""
        import serato
        usb, got = os.path.join(self.dir, "USB"), []
        os.makedirs(os.path.join(usb, "_Serato_"), exist_ok=True)
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        for p in (mock.patch("place.folder", return_value=self.src), mock.patch("layout.places", return_value={}),
                  mock.patch.object(serato, "cues", return_value=have),
                  mock.patch.object(serato, "add_cues", side_effect=lambda f, fix, **k: got.append(fix)),
                  mock.patch("seratoswap.write", side_effect=lambda copy, do, *a: do(copy))):
            p.start()
            self.addCleanup(p.stop)
        return usb, got

    def test_another_formats_smart_cue_in_serato_comes_in_nowhere(self):
        """The sync's own reading: a twin's isn't yours to share, and the shared cue on its pad goes over it; with none
        there it stays as it is."""
        name = sorted(cues.smart_marks(self.TWIN, "serato", "a.mp3")[0][1])[0]
        yours = {"ms": 6000, "name": "mine", "color": "#cc0000"}
        usb, got = self.serato_usb({0: {"ms": 1000, "name": name, "color": ""}, 1: yours})
        songs = {"a.flac": self.TWIN, "a.mp3": {"lead": 0.038}}
        for read in (True, False):
            state = {"tracks": {"a.mp3": {"truth": {}, "serato@USB": {}}},
                     "seratoAt": {"serato@USB": {"a.mp3": 1} if read else {}}}
            mine = cues.serato_in(self.dir, usb, ["a.mp3"], state, songs, [])["a.mp3"][1]
            self.assertEqual(mine, {1: yours}, read)
        for truth, want in (({"hot:C": yours}, [2]), ({"hot:A": yours, "hot:B": yours}, [0])):
            del got[:]
            cues.pad_serato(self.dir, usb, ["a.mp3"], {"a.mp3": {"truth": truth, "serato@USB": {}}}, lambda rel: truth,
                            {}, songs, [])
            self.assertEqual([k for fix in got for k in fix], want)

    def test_a_pad_that_got_another_formats_smart_cue_is_put_right(self):
        """The copy was given the shared cue, and Serato now holds a twin's there: the shared one goes back on the pad."""
        name = sorted(cues.smart_marks(self.TWIN, "serato", "a.mp3")[0][1])[0]
        mine, twins = {"ms": 6000, "name": "mine", "color": "#cc0000"}, {"ms": 1000, "name": name, "color": ""}
        have = {}
        usb, got = self.serato_usb(have)
        songs, truth = {"a.flac": self.TWIN, "a.mp3": {"lead": 0.038}}, {"hot:A": mine, "hot:B": mine}
        state = {"tracks": {"a.mp3": {"truth": truth}}, "seratoAt": {"serato@USB": {"a.mp3": 1}}}
        def pad():
            del got[:]
            cues.pad_serato(self.dir, usb, ["a.mp3"], state["tracks"], lambda rel: truth, {}, songs, [])
            for fix in got:
                have.update(fix)
            return sorted(k for fix in got for k in fix)
        self.assertEqual(pad(), [0, 1])
        given = dict(have)
        self.assertEqual(cues.serato_in(self.dir, usb, ["a.mp3"], state, songs, []), {})
        self.assertEqual(pad(), [])
        have[0] = twins
        state["seratoAt"]["serato@USB"]["a.mp3"] = 1  # (its file changed since it was read)
        self.assertEqual(cues.serato_in(self.dir, usb, ["a.mp3"], state, songs, []), {})
        self.assertEqual((pad(), have), ([0], given))
        self.assertEqual(pad(), [])

    def test_smart_cues_you_put_on_other_pads_in_serato_stay_there(self):
        """The song's own, or a twin's the copy was given, on another pad: your order. Swapped with a cue of yours too,
        which comes in as your edit."""
        def cue(song, i):
            ms, names, _ = cues.smart_marks(song, "serato", "a.mp3")[i]
            return {"ms": round(ms), "name": sorted(names)[0], "color": ""}
        twin = {**self.TWIN, "points": [dict(p, id=str(i)) for i, p in enumerate(PTS)], "put": ["0", "1", "2"]}
        own, yours = {**twin, "lead": 0.038}, {"ms": 60000, "name": "mine", "color": "#cc0000"}
        have = {}
        usb, got = self.serato_usb(have)
        for songs, song in (({"a.mp3": own}, own), ({"a.flac": twin, "a.mp3": {"lead": 0.038}}, twin)):
            for one, two, new in ((cue(song, 0), cue(song, 1), {}), (yours, cue(song, 0), {1: yours})):
                state = {"tracks": {"a.mp3": {"truth": {}, "serato@USB": {"0": one, "1": two}}},
                         "seratoAt": {"serato@USB": {"a.mp3": 1}}}
                have.update({0: two, 1: one})
                out = cues.serato_in(self.dir, usb, ["a.mp3"], state, songs, [])
                self.assertEqual(out.get("a.mp3", (0, {}))[1], new, list(songs))
                self.assertEqual(state["tracks"]["a.mp3"]["serato@USB"], {"0": one, "1": two}, list(songs))

    def test_a_smart_cue_on_engines_old_clock_comes_in_nowhere(self):
        """Put on an Engine MP3 before its start was measured, so 22 ms off there: The Crate's, the song's own or a
        twin's; merge() would share it at that time, where nothing tells it from yours."""
        self.addCleanup(cues.CLOCK.clear)
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:  # (its start, for the .mp3 with none worked out)
            json.dump({"a.mp3": {"grid": {"lead": 0.038}}}, f)
        own = {**self.TWIN, "lead": 0.038, "v": smartcues.VERSION, "done": ["engine@X", "truth"]}
        for songs in ({"a.mp3": own}, {"a.flac": self.TWIN}, {"a.flac": self.TWIN, "a.mp3": {"lead": 0.038}}):
            cues.CLOCK["a.mp3"] = 0.05
            song, twins = songs.get("a.mp3") or {}, [s for r, s in songs.items() if r != "a.mp3"]
            one = {**(twins or [own])[0], "lead": 0.038}
            ms, names, _ = next(m for m in cues.smart_marks(one, "engine", "a.mp3", False) if m[0] != 1000)
            engine = Fake("engine@X", "engine", {"a.mp3": {
                "hot:A": {"ms": ms, "name": sorted(names)[0], "color": ""},
                "hot:B": {"ms": 9000, "name": "mine", "color": ""}}, "b.mp3": {}})
            for t in ({"truth": {}}, {"truth": {}, "engine@X": {}}):
                self.assertEqual(cues.smart_vote(self.dir, "a.mp3", song, [engine], {"tracks": {"a.mp3": t}}, {},
                                                 twins=twins, lead=0.038), [9.0], (list(songs), t))
            smartcues.save(self.dir, {"songs": json.loads(json.dumps(songs)), "since": 0})
            with mock.patch.object(cues, "clock", side_effect=lambda *a, **k: cues.CLOCK.update({"a.mp3": 0.05})):
                self.run_sync([Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}}), engine], smart="off", keep=True)
            with open(os.path.join(self.dir, "cues-state.json")) as f:
                truth = json.load(f)["tracks"]["a.mp3"]["truth"]
            self.assertEqual({k: v["ms"] for k, v in truth.items()}, {"hot:B": 9000}, list(songs))
            os.remove(os.path.join(self.dir, "cues-state.json"))

    def test_a_replace_never_takes_points_known_to_be_from_another_bar_1(self):
        path = os.path.join(self.src, "a.mp3")
        self.seed(size=os.path.getsize(path), rb=True, early="yours", pst="", v=smartcues.VERSION,
                  **{"from": "rekordbox"})
        def fresh(ok, **more):
            data = smartcues.load(self.dir)
            data["songs"]["a.mp3"].pop("stale", None)
            data["songs"]["a.mp3"].update(more)
            smartcues.save(self.dir, data)
            with mock.patch.object(smartcues, "points", return_value={"points": []}) as p, \
                    mock.patch.object(smartcues, "same_one", return_value=ok):
                smartcues.fresh(self.dir, self.src, "a.mp3")
            return p.called
        self.assertEqual([fresh(True), fresh(None), fresh(False)], [False, False, True])
        self.assertEqual([fresh(ok, stale=True) for ok in (True, None, False)], [False, True, True])

    def test_look_keeps_only_rekordbox_colours_and_known_parts(self):
        self.assertEqual(smartedit.look({"Drop": {"name": "  Peak ", "color": "#FF127B"}}),
                         {"Drop": {"name": "Peak", "color": "#ff127b"}})
        self.assertEqual(smartedit.look({"Drop": {"name": "Drop", "color": smartedit.COLORS["Drop"]}}), {})
        self.assertIsNone(smartedit.look({"Drop": {"color": "#123456"}}))
        self.assertIsNone(smartedit.look({"Chorus": {"name": "x"}}))
        self.assertIsNone(smartedit.look("pink"))

    def test_renamed_point_keeps_your_name_without_the_bar(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac], bars=True)
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pid, "name": "Big drop"})
        self.run_sync([mac], bars=True)
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()),
                         ["Big drop", "Build-up (17.1)", "Intro (1.1)"])

    def test_bar_counts_from_the_first_downbeat(self):
        song = {"points": [{"s": 2.0, "label": "Intro"}], "bar": 2.0}
        self.assertEqual(smartedit.bar(song, 2.0), "2.1")  # 0.0 is a whole bar earlier: bar 1
        self.assertEqual(smartedit.bar(song, 3.5), "2.4")
        self.assertEqual(smartedit.bar({"points": []}, 3.0), "")
        self.assertEqual(smartedit.forms(song, 2.0, "Drop (2.1)"), {"Drop (2.1)", "Drop"})

    def test_failed_edit_write_waits(self):
        """rekordbox opened between reading and writing: the rename is tried again."""
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac])
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pid, "name": "Big drop"})
        cues.apply = lambda *a: set()
        self.run_sync([mac])
        self.assertIn("a.mp3", smartedit.load(self.dir)["held"])
        cues.apply = fake_apply
        self.run_sync([mac])
        self.assertIn("Big drop", [v["name"] for v in mac.cues("a.mp3").values()])

    def test_new_place_gets_your_names(self):
        self.seed()
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac])
        pid = next(p["id"] for p in smartedit.ids(smartedit.load(self.dir)["songs"]["a.mp3"]) if p["label"] == "Drop")
        smartedit.queue(self.dir, {"op": "rename", "f": "a.mp3", "id": pid, "name": "Big drop"})
        self.run_sync([mac])
        usb = Fake("usbdb@X", "usbdb", {"a.mp3": {}, "b.mp3": {}})
        self.run_sync([mac, usb])
        self.assertIn("Big drop", [v["name"] for v in usb.cues("a.mp3").values()])
        self.assertNotIn("Drop", [v["name"] for v in usb.cues("a.mp3").values()])

    def test_asked_songs_not_worked_out_run_again(self):
        """Add smart cues on more songs than one run works out: the rest run next time, even with the choice off."""
        import dj
        smartcues.save(self.dir, {"songs": {"a.mp3": {"asked": True, "done": []},
                                            "b.mp3": {"points": [], "v": 1, "asked": True}}, "since": 0})
        songs = [{"rel": "a.mp3"}, {"rel": "b.mp3"}]
        self.assertTrue(dj.smart_due(self.dir, self.src, songs, "off"))
        self.assertFalse(dj.smart_due(self.dir, self.src, songs[1:], "off"))

class Upgrade(unittest.TestCase):
    """Songs cued before smartedit.FIX (an Intro on a pickup beat, "Drop (17.3)"): a sync puts The Crate's cues on bar
    1's downbeats once and counts their bars from it; yours stay, and a lone cue on bar 1 is no cue of yours."""
    BAR, DOWN = 4 * 60 / 138.0, 0.894  # (rekordbox's grid starts two beats before bar 1: "I RUN")

    def setUp(self):
        smartedit.REDO_ON_DECK = True  # (the old redo of songs on a deck, kept under test for Undo: smartedit.on_deck)
        self.addCleanup(setattr, smartedit, "REDO_ON_DECK", False)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        for n in ("a.mp3", "b.mp3"):
            open(os.path.join(self.src, n), "wb").close()
        self.old = cues.gather, cues.apply, smartcues.points
        cues.apply = fake_apply
        self.new = [{"s": self.DOWN, "label": "Intro"}, {"s": round(self.DOWN + 16 * self.BAR, 3), "label": "Drop"}]
        smartcues.points = lambda path, pssi=None, step=None, **k: {
            "points": [dict(p) for p in self.new], "bar": round(self.BAR, 4), "lead": 0, "from": "rekordbox",
            "down": self.DOWN}

    def tearDown(self):
        cues.gather, cues.apply, smartcues.points = self.old
        self.tmp.cleanup()

    def run_sync(self, places):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart="all", keep=False,
                         is_open=lambda: False, bars=True)

    def usb(self):
        """The USB plugged in (the move waits for it): its Engine library, no cues on it yet."""
        return Fake("engine@X", "engine", {"a.mp3": {}, "b.mp3": {}})

    def placed(self, start=True, **extra):
        """Smart cues as an earlier version put them: the Intro on the grid's first beat, two beats before bar 1."""
        old = [{"s": 0.025, "label": "Intro"}, {"s": round(self.DOWN + 16 * self.BAR, 3), "label": "Drop"}]
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in old], "bar": round(self.BAR, 4),
                                                "lead": 0, "v": smartcues.VERSION, "size": 0, "rb": False, **extra}
                                            for r in ("a.mp3", "b.mp3")}, "since": 0})
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        mac.file = os.path.join(self.dir, "master.db")  # (nothing analysed by rekordbox here)
        self.run_sync([mac])
        self.assertEqual(sorted((v["ms"], v["name"]) for v in mac.cues("a.mp3").values()),
                         [(25, "Intro (1.1)"), (28720, "Drop (17.3)")])
        for r in ("a.mp3", "b.mp3") if start else ():  # your start cue on bar 1, as rekordbox or you put it
            mac.have[r]["cues"]["hot:H"] = {"ms": 894, "name": "1.1Bars", "color": "#00ff00"}
        mac.have["b.mp3"]["cues"]["hot:G"] = {"ms": 60000, "name": "my drop"}  # and a real cue of yours on b
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song["v"] = 2
        smartcues.save(self.dir, data)
        return mac

    def test_lone_start_cue_on_bar_one_is_none(self):
        pts = [{"s": 0.025, "label": "Intro"}, {"s": 28.72, "label": "Drop"}]
        self.assertFalse(smartedit.none_own([0.894], pts))  # (counted from the earliest point, as before)
        self.assertTrue(smartedit.none_own([0.894], pts, self.DOWN))
        self.assertTrue(smartedit.none_own([0.9], pts, self.DOWN))
        self.assertFalse(smartedit.none_own([0.894, 40.0], pts, self.DOWN))
        song = {"points": pts, "bar": self.BAR}
        self.assertEqual(smartedit.bar(song, 28.72), "17.3")  # the old count
        self.assertEqual(smartedit.bar({**song, "down": self.DOWN}, 28.72), "17.1")
        self.assertEqual(smartedit.bar({**song, "down": self.DOWN}, 0.025), "1.1")  # (a whole bar back from bar 2)
        self.assertEqual(smartedit.snap({**song, "down": self.DOWN}, 29.0), 28.72)

    def test_cued_songs_move_onto_bar_one_once(self):
        mac = self.placed()
        self.assertTrue(smartedit.upgrade(smartcues.load(self.dir)["songs"]["a.mp3"]))
        self.run_sync([mac, self.usb()])
        for r in ("a.mp3", "b.mp3"):
            got = sorted((v["ms"], v["name"]) for v in mac.cues(r).values())
            # (The Crate's Intro would land on your start cue: it comes off instead, never two cues at one time)
            self.assertEqual([n for ms, n in got if ms < 2000], ["1.1Bars"], r)
            self.assertIn((28720, "Drop (17.1)"), got, r)
            self.assertNotIn(25, [ms for ms, _ in got])
            self.assertFalse(any("17.3" in n for _, n in got), got)
            self.assertEqual(mac.cues(r)["hot:H"], {"ms": 894, "name": "1.1Bars", "color": "#00ff00"})  # yours
        self.assertEqual(mac.cues("b.mp3")["hot:G"], {"ms": 60000, "name": "my drop"})
        data = smartcues.load(self.dir)
        self.assertEqual(data["both"], ["b.mp3"])  # only the song with a real cue of yours is asked about
        self.assertFalse(any(smartedit.upgrade(s) for s in data["songs"].values()))
        before = {r: dict(mac.cues(r)) for r in ("a.mp3", "b.mp3")}
        self.new = [{"s": 5.0, "label": "Drop"}]  # (worked out differently later: a cued song isn't touched again)
        self.run_sync([mac, self.usb()])
        self.assertEqual({r: dict(mac.cues(r)) for r in ("a.mp3", "b.mp3")}, before)

    def test_without_a_start_cue_the_intro_moves_onto_bar_one(self):
        mac = self.placed(start=False)
        self.run_sync([mac, self.usb()])
        self.assertEqual(sorted((v["ms"], v["name"]) for v in mac.cues("a.mp3").values()),
                         [(894, "Intro (1.1)"), (28720, "Drop (17.1)")])

    def test_your_start_cue_is_never_taken_for_ours(self):
        """A deck's file with no names (the USB's analysis files) knows a cue by its time alone: nothing of ours may
        be at, or have been at, the time of your start cue, or a later "Take smart cues off" would take it."""
        mac = self.placed()
        self.run_sync([mac])
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual(set(cues.smart_ours(song, "usbanlz", "a.mp3", {"hot:A": {"ms": 894}})), set())
        self.assertEqual(set(cues.smart_ours(song, "usbanlz", "a.mp3", {"hot:B": {"ms": 28720}})), {"hot:B"})
        data = smartcues.load(self.dir)
        smartedit.apply(data, [{"op": "takeoff", "files": ["a.mp3"]}])
        smartcues.save(self.dir, data)
        self.run_sync([mac])
        self.assertEqual(mac.cues("a.mp3"), {"hot:H": {"ms": 894, "name": "1.1Bars", "color": "#00ff00"}})

    def test_not_used_up_when_it_cannot_be_worked_out(self):
        """rekordbox's phrases not readable (or the file not) this run: the song waits, its cues as they are."""
        self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"]["rb"] = True  # (cued from rekordbox's phrases; none to read here)
        smartcues.save(self.dir, data)
        for n in range(1, smartcues.TRIES):
            smartcues.find(self.dir, self.src, ["a.mp3"], {})
            song = smartcues.load(self.dir)["songs"]["a.mp3"]
            self.assertTrue(smartedit.upgrade(song))
            self.assertEqual((song["tries"], [p["s"] for p in song["points"]]), (n, [0.025, 28.72]))
        smartcues.find(self.dir, self.src, ["a.mp3"], {})  # (after TRIES runs: it stays as it is, asked no more)
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertFalse(smartedit.upgrade(song))
        self.assertEqual(([p["s"] for p in song["points"]], "tries" in song), ([0.025, 28.72], False))
        smartcues.points = lambda *a, **k: 1 / 0  # (a file that can't be read: the same)
        smartcues.find(self.dir, self.src, ["b.mp3"], {})
        self.assertEqual(smartcues.load(self.dir)["songs"]["b.mp3"]["tries"], 1)

    def test_not_by_ear_for_a_song_cued_from_rekordbox(self):
        """rekordbox's file for the song is there but can't be read: worked out by ear, which doesn't count."""
        self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"]["rb"] = True
        smartcues.save(self.dir, data)
        fake = smartcues.points
        smartcues.points = lambda *a, **k: {**fake(*a, **k), "from": "sound"}
        smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x.EXT", "x.DAT")})
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual((song["tries"], [p["s"] for p in song["points"]]), (1, [0.025, 28.72]))

    def test_cued_by_ear_is_moved_by_ear(self):
        """rekordbox had the song but no phrases for it: cued by ear then, so worked out by ear now is fine."""
        self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(rb=True, **{"from": "sound"})
        smartcues.save(self.dir, data)
        fake = smartcues.points
        smartcues.points = lambda *a, **k: {**fake(*a, **k), "from": "sound"}
        smartcues.find(self.dir, self.src, ["a.mp3"], {"a.mp3": ("x.EXT", "x.DAT")})
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertFalse(smartedit.upgrade(song))
        self.assertEqual([p["s"] for p in song["points"]], [self.DOWN, 28.72])

    def test_old_bar_names_kept_with_the_bar_hidden(self):
        """"Show the bar" off now: a deck away since still has "Drop (17.3)", so that name is kept to know it by."""
        self.placed()
        data = smartcues.load(self.dir)
        data["bars"] = data["songs"]["a.mp3"]["bars"] = False
        smartcues.save(self.dir, data)
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        drop = next(p for p in song["points"] if p["label"] == "Drop")
        self.assertIn("Drop (17.3)", [w[1] for w in drop.get("was") or []])

    def test_a_renamed_smart_cue_beside_yours_stays(self):
        """Only a cue moved onto yours comes off: one only renamed ("17.3" to "17.1") was there already."""
        mac = self.placed(start=False)
        mac.have["a.mp3"]["cues"]["hot:H"] = {"ms": 29000, "name": "my drop"}
        data, _ = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac], "all", 60)
        self.assertEqual([p["label"] for p in data["songs"]["a.mp3"]["points"]], ["Intro", "Drop"])

    def test_your_cue_kept_in_step_counts_too(self):
        """Cues kept in step: a cue of yours from a deck not plugged in now (the shared cues) counts as well."""
        mac = self.placed(start=False)
        data, _ = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 60,
                                   truth=lambda rel: {"hot:A": {"ms": 894, "name": "1.1Bars"}})
        self.assertEqual([p["label"] for p in data["songs"]["a.mp3"]["points"]], ["Drop"])

    def test_given_up_is_not_taken_as_worked_out(self):
        self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(rb=True, tries=smartcues.TRIES - 1, pst="")
        smartcues.save(self.dir, data)
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual((song["v"], "pst" in song), (smartcues.VERSION, False))

    def test_given_up_goes_on_no_new_deck(self):
        """Old points kept after giving up stay on the decks that have them; a newly plugged-in deck gets none."""
        mac = self.placed(start=False)
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(rb=True, tries=smartcues.TRIES - 1, pst="")
        smartcues.save(self.dir, data)
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        self.assertTrue(smartcues.load(self.dir)["songs"]["a.mp3"].get("old"))
        _, wanted = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 60)
        self.assertNotIn("a.mp3", wanted)

    def test_fill_after_giving_up_works_it_out_again(self):
        self.placed(start=False)
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(old=True)
        smartedit.apply(data, [{"op": "add", "files": ["a.mp3"]}])
        self.assertEqual(("old" in data["songs"]["a.mp3"], "v" in data["songs"]["a.mp3"]), (False, False))

    def test_edited_before_the_fix_is_worked_out_afresh_on_replace(self):
        self.placed(start=False)
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(v=2, pst="", moved=True)
        smartcues.save(self.dir, data)
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        self.assertNotIn("pst", smartcues.load(self.dir)["songs"]["a.mp3"])

    def test_none_matched_counts_as_none_placed(self):
        self.placed()
        real = smartcues.points
        smartcues.points = lambda *a, **k: {"points": [{"s": 99.0, "label": "Outro"}], "bar": self.BAR, "lead": 0,
                                            "from": "sound"}
        try:
            smartcues.find(self.dir, self.src, ["a.mp3"], {})
        finally:
            smartcues.points = real
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual((song.get("put") or [], song.get("placed", 0)), ([], 0))

    def test_grid_of_another_file_not_taken(self):
        """Same size but another time: not this file's grid (as tempo.grid_said)."""
        path = os.path.join(self.src, "a.mp3")
        st = os.stat(path)
        e = {"grid": {"first": 0.9, "bpm": 128}, "size": st.st_size, "mtime": int(st.st_mtime)}
        self.assertEqual(smartcues.on(e, path), {"grid": e["grid"]})
        self.assertEqual(smartcues.on({**e, "mtime": int(st.st_mtime) - 60}, path), {})

    def test_moved_and_taken_off_saved_together(self):
        """The move and the cue it takes off beside yours are in one save: a stop between can't lose the check."""
        mac = self.placed(start=False)
        saves = []
        real = smartcues.save
        smartcues.save = lambda d, data: (saves.append(1), real(d, data))
        try:
            cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 60,
                             truth=lambda rel: {"hot:A": {"ms": 894, "name": "1.1Bars"}})
        finally:
            smartcues.save = real
        self.assertEqual([p["label"] for p in smartcues.load(self.dir)["songs"]["a.mp3"]["points"]], ["Drop"])
        self.assertEqual(len(saves), 1)
        self.assertNotIn("pst", smartcues.load(self.dir)["songs"]["a.mp3"])  # (a Replace works it out afresh)

    def test_your_cues_read_only_for_songs_this_run_gets_to(self):
        mac = self.placed(start=False)
        asked = []
        cues.smart_start(self.dir, self.src, ["a.mp3", "b.mp3"], [mac], "all", 0,
                         more=lambda rel: asked.append(rel) or [])
        self.assertEqual(asked, [])

    def test_the_move_waits_for_the_usb(self):
        """USB away: cues of yours only there can't be seen, so nothing moves till it's back."""
        import dj
        mac = self.placed(start=False)
        mac.kind = "mac"
        data, _ = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac], "all", 60)
        self.assertTrue(smartedit.upgrade(data["songs"]["a.mp3"]))
        songs = [{"rel": "a.mp3"}]
        self.assertFalse(dj.smart_due(self.dir, self.src, songs, "off"))
        self.assertTrue(dj.smart_due(self.dir, self.src, songs, "off", usb=True))
        data, _ = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac], "all", 60, usb=True)  # (Serato only)
        self.assertFalse(smartedit.upgrade(data["songs"]["a.mp3"]))

    def test_a_grid_settled_later_works_an_uncued_song_out_again(self):
        path = os.path.join(self.src, "a.mp3")
        st = os.stat(path)
        e = {"grid": {"first": 0.9, "bpm": 128}, "size": st.st_size, "mtime": int(st.st_mtime)}
        self.assertEqual(smartcues.gridtag(None, path), "")
        self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"].update(v=smartcues.VERSION, rb=True, pst="", pgs=smartcues.gridtag(e, path))
        smartcues.save(self.dir, data)
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"a.mp3": e}, f)
        kept = smartcues.fresh(self.dir, self.src, "a.mp3")["points"]
        self.assertEqual(kept, data["songs"]["a.mp3"]["points"])  # (same grid: what it had)
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"a.mp3": {**e, "grid": {"first": 0.4, "bpm": 128}}}, f)
        smartcues.points = lambda *a, **k: {"points": [{"s": 0.4, "label": "Intro"}], "bar": 1.875, "lead": 0}
        self.assertEqual(smartcues.fresh(self.dir, self.src, "a.mp3")["points"], [{"s": 0.4, "label": "Intro"}])
        self.assertNotEqual(smartcues.gridtag(e, path), smartcues.gridtag({**e, "grid": {"first": 0.4, "bpm": 128}}, path))

    def test_not_cued_with_its_grid_moved_waits_to_be_worked_out(self):
        path = os.path.join(self.src, "a.mp3")
        st = os.stat(path)
        smartcues.save(self.dir, {"songs": {"a.mp3": {"points": [{"s": 0.025, "label": "Intro"}], "bar": 1.875,
                                                      "lead": 0, "v": smartcues.VERSION, "size": st.st_size,
                                                      "rb": False, "gs": ""}}, "since": 0})
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"a.mp3": {"grid": {"first": 0.9, "bpm": 128}, "size": st.st_size, "mtime": int(st.st_mtime)}}, f)
        mac = Fake("mac", "mac", {"a.mp3": {}})
        mac.file = os.path.join(self.dir, "master.db")
        _, wanted = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 0)  # (no time left)
        self.assertNotIn("a.mp3", wanted)

    def test_a_song_that_keeps_its_old_start_is_worked_out_on_it(self):
        """Another app holds cues for it (cues.held_elsewhere), so its grid keeps the start it had: its smart cues are
        worked out on that start too, not on its file's. Any other song's: on its file's, as ever."""
        from test_otherdj import big
        path = os.path.join(self.src, "a.mp3")
        big(path)
        st = os.stat(path)
        at = {"size": st.st_size, "mtime": int(st.st_mtime)}
        g = {"first": 0.0, "bpm": 128, "bar": 1}
        for kind in ("own", "grid"):
            old, new = ({kind: {**g, "lead": lead}, **at} for lead in (0.0, 0.048))
            self.assertEqual((smartedit.start(old, path), smartedit.start(new, path)), ({"lead": 0.0}, {}))
            self.assertEqual(smartcues.by(old, path), {"grid": old[kind], "lead": 0.0})
        for e in (None, {}, {**at}, {"own": {**g, "lead": 0.0}, **at, "size": 1}):  # (no grid, or another file's)
            self.assertEqual(smartedit.start(e, path), {}, e)
        self.assertEqual(smartedit.start({"own": {**g, "lead": 0.0}, "size": 0, "mtime": int(os.stat(
            os.path.join(self.src, "b.mp3")).st_mtime)}, os.path.join(self.src, "b.mp3")), {})  # (the same either way)

    def test_a_start_found_behind_a_big_cover_is_the_one_everywhere(self):
        """Marked (dj_analyze.mark): that start, whatever its smart cues or grid note. Not marked: theirs, as ever."""
        memo = cues.lead_of.__defaults__[0]
        self.addCleanup(memo.clear)
        for far in (0.048, None):
            with open(os.path.join(self.dir, "dj-analysis.json"), "w") as f:
                json.dump({"a.mp3": {"far": far} if far else {}}, f)
            for kind in ("own", "grid"):
                memo.clear()
                with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
                    json.dump({"a.mp3": {kind: {"lead": 0.022}}}, f)
                for song, lead in ((None, 0.022 if kind == "grid" else 0), ({"lead": 0.0, "put": ["1"]}, 0.0), ({"lead": 0.022}, 0.022)):
                    self.assertEqual(cues.lead_of(self.dir, "a.mp3", {"a.mp3": song} if song else {}), far or lead, (kind, song))
            for lead in (0.0, 0.048):
                gone = 38 if far or lead else 0
                self.assertEqual(cues.smart_clock("serato", "a.mp3", lead)(4.0), 4000 - gone)
                self.assertAlmostEqual(cues.smart_back("serato", "a.mp3", lead)(4000), 4.0 + gone / 1000)
                self.assertEqual(cues.smart_clock("engine", "a.mp3", lead)(4.0), 4000 - (38 if lead else 0))  # (its own)
                self.assertEqual(cues.smart_clock("mac", "a.mp3", lead)(4.0), 4000)

    def test_not_cued_with_its_own_grid_drawn_again_is_worked_out_again(self):
        """Points worked out before The Crate knew the MP3's start (its lead), and its own grid drawn again with it: they
        wait and are worked out again, once; the ones of a song on a deck stay."""
        import dj
        path = os.path.join(self.src, "a.mp3")
        st = os.stat(path)
        old = {"points": [{"s": 0.025, "label": "Intro"}], "bar": 1.875, "lead": 0.0, "v": smartcues.VERSION, "size": st.st_size,
               "rb": False, "gs": "", "down": 0.031}
        known = {**old, "lead": 0.048, "down": 0.079}  # (worked out on the grid as it is now)
        e = {"own": {"first": 0.0, "bpm": 128, "lead": 0.048}, "size": st.st_size, "mtime": int(st.st_mtime)}
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"a.mp3": e}, f)
        self.assertEqual(smartedit.on(smartedit.grids(self.dir)["a.mp3"], path), {})  # (its own: no settled grid)
        for song, waits in ((old, True), (known, False), ({**old, "points": []}, False),
                            *(({**old, **on}, False) for on in ({"put": ["1"]}, {"done": ["truth"]}, {"placed": 1}))):
            self.assertEqual(smartedit.waiting(song, e, path), waits, song)
        for other in (None, {**e, "own": {**e["own"], "lead": 0.0}}, {**e, "size": 1}):  # (another file's: not told)
            self.assertFalse(smartedit.waiting(old, other, path), other)
        smartcues.save(self.dir, {"songs": {"a.mp3": dict(old)}, "since": 1})
        self.assertTrue(dj.smart_due(self.dir, self.src, [{"rel": "a.mp3"}], "all"))
        heard = []

        def points(p, *a, **k):
            heard.append(p)
            return {"points": [{"s": 0.073, "label": "Intro"}], "bar": 1.875, "lead": 0.048, "down": 0}
        smartcues.points = points
        for _ in range(2):
            song = smartcues.find(self.dir, self.src, ["a.mp3"], {}, own=lambda *a: [])["songs"]["a.mp3"]
            self.assertEqual((song["points"][0]["s"], song["lead"], len(heard)), (0.073, 0.048, 1))
        self.assertFalse(dj.smart_due(self.dir, self.src, [{"rel": "a.mp3"}], "all"))
        smartcues.save(self.dir, {"songs": {"a.mp3": {**old, "put": ["1"]}}, "since": 1})
        song = smartcues.find(self.dir, self.src, ["a.mp3"], {}, own=lambda *a: [])["songs"]["a.mp3"]
        self.assertEqual(([p["s"] for p in song["points"]], len(heard)), ([0.025], 1))
        for song, s in ((old, 0.073), (known, 0.025)):  # (Replace all cues: on a deck or not)
            smartcues.save(self.dir, {"songs": {"a.mp3": {**song, "put": ["1"], "rb": True, "pst": "", "pgs": ""}}, "since": 1})
            with mock.patch.object(smartcues, "same_one", lambda *a: True), mock.patch.object(smartcues, "phrases_later", lambda *a: False):
                self.assertEqual(smartcues.fresh(self.dir, self.src, "a.mp3")["points"][0]["s"], s)

    def own(self, **g):
        """A song's note with only The Crate's own grid (dj-tempo.json), saved for a.mp3: its entry."""
        st = os.stat(os.path.join(self.src, "a.mp3"))
        e = {"from": "grid", "own": {"first": 0.169, "bpm": 147.0, "bar": 1, "lead": 0.0, "secs": 60.0, **g}, "size": st.st_size,
             "mtime": int(st.st_mtime)}
        with open(os.path.join(self.dir, "dj-tempo.json"), "w") as f:
            json.dump({"a.mp3": e}, f)
        return e

    def test_worked_out_on_its_own_grid_not_on_a_new_count(self):
        """A song that keeps the grid The Crate drew earlier (dj_analyze.coarse: a whole tempo) while a new count puts
        the beat half a beat on (an off-beat bass), or the tempo beside it: its cues go on the grid its decks have."""
        path, W = os.path.join(self.src, "a.mp3"), np.random.default_rng(1).uniform(0, 1, (60 * 150, 5))
        e, smartcues.points = self.own(), self.old[2]  # (the real one)
        on = [t for t, k in beats.times(e["own"], "rekordbox") if k == 1]
        for new in ({"first": 0.373}, {"first": 0.373, "bpm": 146.87, "bar": 3}):
            with mock.patch.object(beats, "analyse", lambda p: ({**e["own"], **new}, W)):
                got = smartcues.analyse(path, **smartcues.by(e, path))
                self.assertLess(max(min(abs(t - x) for x in on) for t in got["at"]), 0.002, new)
                self.assertEqual(got["bar"], round(240 / 147, 4))
                song = smartcues.find(self.dir, self.src, ["a.mp3"], {}, own=lambda *a: [])["songs"]["a.mp3"]
                self.assertTrue(song["points"])
                self.assertLess(max(min(abs(p["s"] - x) for x in on) for p in song["points"]), 0.002, new)
                os.remove(os.path.join(self.dir, smartcues.FILE))
        mine = {**e, "grid": {"first": 0.3, "bpm": 100}}  # (a settled one is the one it goes by, as ever)
        self.assertEqual(smartcues.by(mine, path)["grid"], mine["grid"])
        self.assertNotIn("mine", smartcues.by({**e, "from": "you"}, path))
        self.assertEqual(smartcues.by({**e, "size": 1}, path), {})  # (another file's)

    def test_not_cued_with_its_own_grid_moved_is_worked_out_again(self):
        """Points worked out on The Crate's own grid at 146.84, and the grid drawn again at 147: on no deck yet they
        wait and are worked out on the new one, once, also ones from before that was noted ("gs": ""). A song on a deck
        stays exactly as it is, and so does one with a cue you changed."""
        import dj
        path = os.path.join(self.src, "a.mp3")
        was = self.own(bpm=146.84, first=0.135)
        on = lambda e: round(beats.times(e["own"], "rekordbox")[1][0], 3)  # noqa: E731  (bar 1)
        old = {"points": [{"s": on(was), "label": "Intro", "id": "1"}], "bar": round(240 / 146.84, 4), "lead": 0.0, "down": on(was),
               "v": smartcues.VERSION, "size": was["size"], "rb": False, "pst": ""}
        tags = ("", smartcues.gridtag(was, path))
        self.assertNotEqual(*tags)
        for tag in tags:
            song = {**old, "gs": tag, "pgs": tag}
            self.assertFalse(smartedit.waiting(song, was, path), tag)  # (the grid it has: nothing to do)
            e = self.own(bpm=147.0, first=0.373)
            you = {**song, "points": [{**song["points"][0], "you": True, "was": [[1.0, "Intro"]]}]}
            for s, waits in ((song, True), (you, False), *(({**song, **d}, False) for d in ({"put": ["1"]}, {"done": ["truth"]}, {"placed": 1}))):
                self.assertEqual(smartedit.waiting(s, e, path), waits, s)
            for half in ({"first": 0.135 + 30 / 146.84}, {"bar": 3}, {"lead": 0.048}):  # (the same tempo, other beats)
                self.assertTrue(smartedit.waiting(song, {**was, "own": {**was["own"], **half}}, path), half)
            smartcues.save(self.dir, {"songs": {"a.mp3": song}, "since": 1})
            self.assertTrue(dj.smart_due(self.dir, self.src, [{"rel": "a.mp3"}], "all"))
            heard = []

            def points(p, *a, **k):
                heard.append(k["grid"]["bpm"])
                return {"points": [{"s": on(e), "label": "Intro"}], "bar": round(240 / 147, 4), "lead": 0.0, "down": on(e)}
            with mock.patch.object(smartcues, "points", points):
                for _ in range(2):
                    got = smartcues.find(self.dir, self.src, ["a.mp3"], {}, own=lambda *a: [])["songs"]["a.mp3"]
                    self.assertEqual((got["points"][0]["s"], heard), (on(e), [147.0]))
                self.assertFalse(dj.smart_due(self.dir, self.src, [{"rel": "a.mp3"}], "all"))
                for s in (you, {**song, "put": ["1"]}, {**song, "done": ["truth"]}, {**song, "placed": 1}):
                    smartcues.save(self.dir, {"songs": {"a.mp3": s}, "since": 1})
                    for _ in range(2):
                        got = smartcues.find(self.dir, self.src, ["a.mp3"], {}, own=lambda *a: [])["songs"]["a.mp3"]
                        self.assertEqual((got["points"], got["bar"], got["down"], heard), (s["points"], s["bar"], s["down"], [147.0]))
                smartcues.save(self.dir, {"songs": {"a.mp3": {**song, "rb": True}}, "since": 1})  # (Replace: on the new one)
                with mock.patch.object(smartcues, "same_one", lambda *a: True), mock.patch.object(smartcues, "phrases_later", lambda *a: False):
                    self.assertEqual(smartcues.fresh(self.dir, self.src, "a.mp3")["points"][0]["s"], on(e))
            was = self.own(bpm=146.84, first=0.135)

    def test_not_cued_from_before_the_fix_waits_and_is_due(self):
        """A song not on a deck yet, worked out before the downbeat fix: its old points never go in, and a run is due
        for it without the USB."""
        import dj
        st = os.stat(os.path.join(self.src, "a.mp3"))
        smartcues.save(self.dir, {"songs": {"a.mp3": {"points": [{"s": 0.025, "label": "Intro"}], "bar": 1.875,
                                                      "lead": 0, "v": 2, "size": st.st_size, "rb": False}},
                                  "since": 1})
        self.assertTrue(dj.smart_due(self.dir, self.src, [{"rel": "a.mp3"}], "all"))
        mac = Fake("mac", "mac", {"a.mp3": {}})
        mac.file = os.path.join(self.dir, "master.db")
        _, wanted = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 0)  # (no time left)
        self.assertNotIn("a.mp3", wanted)

    def test_all_taken_off_counts_as_none_placed(self):
        data = {"songs": {"a.mp3": {"points": [{"s": 10.0, "label": "Drop", "id": "d", "was": [[9.2, "Drop (5.3)"]]}],
                                    "bar": 1.875, "moved": True, "put": ["d"], "placed": 1, "v": 3,
                                    "re": smartedit.VERSION}}}  # (moved just now: redone)
        self.assertTrue(cues.smart_clear(data, {"a.mp3": [10.5]}))
        self.assertEqual((data["songs"]["a.mp3"]["put"], data["songs"]["a.mp3"]["placed"]), ([], 0))

    def test_a_move_not_done_this_run_puts_nothing_on_a_deck(self):
        mac = self.placed(start=False)
        _, wanted = cues.smart_start(self.dir, self.src, ["a.mp3"], [mac, self.usb()], "all", 0)  # (no time left)
        self.assertNotIn("a.mp3", wanted)

    def test_kept_in_step_a_new_deck_gets_no_old_smart_cues(self):
        """Cues kept in step: a song still to be worked out again keeps its old smart cues where they are, but a deck
        plugged in meanwhile gets none of them, and gets the new ones once the song is worked out."""
        mac = Fake("mac", "mac", {"a.mp3": {}, "b.mp3": {}})
        mac.file = os.path.join(self.dir, "master.db")
        self.placed(start=False)  # (the old points, now before the fix)
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            for k in ("put", "placed", "done", "marks"):
                song.pop(k, None)
            song["v"] = smartcues.VERSION
        smartcues.save(self.dir, data)
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        go = lambda budget: cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart="all", keep=True,
                                      is_open=lambda: False, bars=True, budget=budget)
        places = [mac]
        go(60)  # (kept in step: the shared cues hold them too)
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()), ["Drop (17.3)", "Intro (1.1)"])
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song["v"] = 2
        smartcues.save(self.dir, data)
        self.assertTrue(smartedit.upgrade(smartcues.load(self.dir)["songs"]["a.mp3"]))
        new = Fake("usbdb", "usbdb", {"a.mp3": {}, "b.mp3": {}})  # a USB plugged in since
        places = [mac, new]
        go(0)  # (no time left: not worked out this run)
        self.assertEqual(new.cues("a.mp3"), {})
        self.assertEqual(sorted(v["name"] for v in mac.cues("a.mp3").values()), ["Drop (17.3)", "Intro (1.1)"])
        self.assertTrue(smartedit.upgrade(smartcues.load(self.dir)["songs"]["a.mp3"]))
        go(60)
        got = sorted(v["name"] for v in new.cues("a.mp3").values())
        self.assertTrue(got and all(n.endswith(".1)") for n in got), got)
        self.assertEqual(got, sorted(v["name"] for v in mac.cues("a.mp3").values()))

    def test_a_held_smart_cue_changed_still_reaches_decks_that_have_it(self):
        """Held (still to be redone): a deck without the cue gets none, but one with it follows a change (a rename)."""
        old, now = {"ms": 25, "name": "Intro (1.1)"}, {"ms": 25, "name": "Start"}
        has = Fake("mac", "mac", {"a.mp3": {"hot:A": old}})
        new = Fake("usbdb", "usbdb", {"a.mp3": {}})
        bases = {"mac": {"hot:A": old}}
        w, _ = cues.merge("a.mp3", [has, new], {"hot:A": now}, bases, [], None, {"hot:A": now})
        self.assertEqual(w, {"mac": {"hot:A": cues.project("mac", "hot:A", now, "a.mp3")}})

    def test_your_serato_start_cue_counts_too(self):
        """A start cue only in the USB copy's Serato tag: The Crate's Intro doesn't move onto it either."""
        mac = self.placed(start=False)
        serato = {"a.mp3": [("serato", {"hot:A": {"ms": 894, "name": "1.1Bars"}})]}
        data, _ = cues.smart_start(self.dir, self.src, ["a.mp3", "b.mp3"], [mac, self.usb()], "all", 60,
                                   more=lambda rel: serato.get(rel, []))
        a, b = data["songs"]["a.mp3"], data["songs"]["b.mp3"]
        self.assertEqual([p["label"] for p in a["points"]], ["Drop"])
        self.assertEqual([w[0] for w in a["gone"]][:1], [0.025])
        self.assertEqual([p["label"] for p in b["points"]], ["Intro", "Drop"])

    def test_smart_cues_changed_on_the_page_stay(self):
        mac = self.placed()
        data = smartcues.load(self.dir)
        data["songs"]["a.mp3"]["points"][1]["name"] = "Big drop"
        smartcues.save(self.dir, data)
        self.assertFalse(smartedit.upgrade(data["songs"]["a.mp3"]))
        smartcues.find(self.dir, self.src, ["a.mp3"], {})
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertEqual([p["s"] for p in song["points"]], [0.025, 28.72])
        self.assertEqual(song["v"], smartcues.VERSION)

    def test_taken_off_stays_off(self):
        self.placed()
        song = smartcues.load(self.dir)["songs"]["a.mp3"]
        self.assertFalse(smartedit.upgrade({**song, "off": True}))
        self.assertFalse(smartedit.upgrade({**song, "moved": 1}))  # (worked out again when you asked: yours now)


if __name__ == "__main__":
    unittest.main()



class Takeoff(unittest.TestCase):
    """Michael, Dec 14: a song that has his cues is never touched. Songs cued before "put" was noted count every
    point as placed: taking The Crate's cues off must not take his nameless cue on the USB's analysis files that
    sits where a point was left out for it."""

    def test_a_nameless_usb_cue_on_a_pad_of_yours_stays(self):
        song = {"done": ["truth"], "bars": True, "points": [{"id": "0", "label": "Intro", "s": 1.738},
                                                            {"id": "1", "label": "Drop", "s": 42.881}]}
        drop = smartedit.shown(song, song["points"][1])
        truth = {"hot:B": {"ms": 1738, "color": "#1aff00"},  # his, nameless: Intro was left out for it
                 "hot:C": {"ms": 42881, "name": drop}}
        data = {"songs": {"a.mp3": song}}
        smartedit.apply(data, [{"op": "takeoff", "files": ["a.mp3"]}])
        usb = {"hot:B": {"ms": 1738, "color": "#1aff00"}, "hot:C": {"ms": 42881, "color": "#e62828"}}
        self.assertEqual(cues.smart_fix(song, "usbanlz", "a.mp3", usb, truth), {"hot:C": None})  # his hot:B stays
        self.assertEqual(cues.smart_fix(song, "mac", "a.mp3", truth), {"hot:C": None})
        self.assertEqual(set(cues.smart_fix(song, "usbanlz", "a.mp3", usb)), {"hot:B", "hot:C"})  # (without: as before)
