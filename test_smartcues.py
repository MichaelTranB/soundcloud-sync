"""Checks for smart cues (smartcues.py, the smart parts of cues.py, Serato's markers in serato.py). Run with the
private Python (it has numpy, mutagen and pyrekordbox):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_smartcues

A made-up bass song (intro, build-up, drop, breakdown, build-up, drop, outro) stands in for music: nothing of yours
is read or written."""
import os, tempfile, unittest, wave

import numpy as np

import cues, serato, smartcues

BPM, RATE = 128.0, 44100
BAR = 4 * 60 / BPM
PARTS = [("Intro", 16), ("Build-up", 8), ("Drop", 16), ("Breakdown", 16), ("Build-up", 8), ("Drop", 16), ("Outro", 16)]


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
        self.assertTrue(all(l.split(" ")[0] in smartcues.COLORS for _, l in got), got)
        self.assertFalse(any(l in ("Chorus", "Verse") for _, l in got))
        for s, name in starts():
            if name == "Drop":
                self.assertTrue(any(abs(t - s) < BAR and l.startswith("Drop") for t, l in got), (s, got))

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

    def test_full_pads(self):
        pts = [{"s": 10.0, "label": "Drop"}, {"s": 60.0, "label": "Outro"}]
        full = [(f"hot:{x}", {"ms": 100000 + i * 5000}) for i, x in enumerate(cues.LETTERS)]
        add, left = cues.smart_fill(pts, full, lambda s: int(s * 1000), 1875, memory=True)
        self.assertEqual(left, 2)
        self.assertEqual(sorted(add), ["mem:10000", "mem:60000"])  # rekordbox: memory cues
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
        """On a Serato USB only the copies there get the points, in their tag's spare room (same size, same time);
        your own pads stay; a copy with no room is skipped; the Mac's file isn't touched; a second run adds nothing."""
        import place, shutil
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
        before = {n: os.stat(os.path.join(folder, n)) for n in ("a.wav", "b.wav", "c.wav")}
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
            self.assertEqual((now.st_size, now.st_mtime_ns), (st.st_size, st.st_mtime_ns))
        self.assertEqual(open(os.path.join(src, "a.wav"), "rb").read(), mac)
        self.assertEqual(sorted((m[0], m[2], m[3]) for m in marks), [("a.wav", 2, 0), ("b.wav", 1, 0),
                                                                     ("c.wav", 0, 2)])
        cues.smart_mark(data, marks, {m[1] for m in marks})
        marks = []
        cues.smart_serato(d, src, usb, ["a.wav", "b.wav", "c.wav"], data, marks, problems)
        self.assertEqual(marks, [])  # this USB is done: a cue taken out in Serato isn't put back

    def test_held_without_rekordbox(self):
        """With rekordbox's library missing or unreadable, worked-out songs stay waiting for it."""
        data = {"songs": {"a.mp3": {"points": [{"s": 1.0, "label": "Drop"}], "done": ["engine@X"]},
                          "b.mp3": {"points": [{"s": 1.0, "label": "Drop"}], "done": ["mac"]}}, "held": []}
        cues.smart_held(data, [], {}, set(), [], ["a.mp3", "b.mp3"])
        self.assertEqual(data["held"], ["a.mp3"])


if __name__ == "__main__":
    unittest.main()
