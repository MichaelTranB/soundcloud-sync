"""Checks for smart cues (smartcues.py, the smart parts of cues.py, Serato's markers in serato.py). Run with the
private Python (it has numpy, mutagen and pyrekordbox):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_smartcues

A made-up bass song (intro, build-up, drop, breakdown, build-up, drop, outro) stands in for music: nothing of yours
is read or written."""
import os, tempfile, unittest, wave

import numpy as np

import cues, serato, smartcues, smartedit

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
        cues.smart_find = lambda dir, src, rels, places, budget, data=None: data

    def tearDown(self):
        cues.gather, cues.apply, cues.smart_find = self.old
        self.tmp.cleanup()

    def run_sync(self, places, smart="all", keep=False):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=["a.mp3", "b.mp3"], smart=smart, keep=keep,
                         is_open=lambda: False)

    def seed(self, **extra):
        data = {"songs": {r: {"points": [dict(p) for p in PTS], "bar": 1.875, "lead": 0, **extra}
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

if __name__ == "__main__":
    unittest.main()
