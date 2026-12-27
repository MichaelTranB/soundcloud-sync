"""One beat grid in every app: rekordbox's grid lands in Engine DJ exactly (an MP3's start in Engine measured,
mp3clock.py), and the main app's grid (Options: Main app) goes to the other apps on the USB; a grid moved by hand
in any app wins and goes everywhere, the newest when two apps moved it; the self-check lists what still differs.
Only scratch copies in a temporary folder: never rekordbox on this Mac, never a real USB. Run with:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_grid_main"""
import json, os, shutil, sqlite3, struct, sys, tempfile, time, unittest, zlib
from unittest import mock

os.environ["REKORDBOX_DB"] = "/nonexistent/master.db"  # (never rekordbox's own library)

import numpy as np

import anlz, beats, engine, gridedit, mp3clock, place, rekordbox_usb, serato, tempo
import test_gridedit as T

G = T.G


def hand(analysed, moved):
    """An Engine row whose grid was moved on a deck: its first grid (the analysis) kept, the second moved."""
    a, m = engine.beat_blob(analysed, 44100, 20 * 44100)[0], engine.beat_blob(moved, 44100, 20 * 44100)[0]
    n = 8 + 24 * struct.unpack(">q", a[17:25])[0]
    return engine.pack(a[:17 + n] + m[17 + n:17 + 2 * n] + a[17 + 2 * n:])


class Clock(unittest.TestCase):
    """rekordbox's grid on Engine DJ's clock: Engine's beat = rekordbox's minus the measured offset, exactly."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.mac = os.path.join(self.d, "ANLZ0000.DAT")
        g = dict(G, lead=0.048)
        dat, ext = anlz.files(g, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(self.mac[:-3] + part, "wb") as f:
                f.write(data)
        self.song = {"rel": "a.mp3", "size": 1, "mtime": 1, "own_grid": g}

    def settle(self, starts):
        seen = {}

        def measured(dir, src, ext, budget):
            seen.update(ext)
            return {r: starts[r] for r in ext if r in starts}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {
                "a.mp3": dict(rekordbox_usb.BLANK, anlz=self.mac, bpm=tempo.grid(self.mac))}), \
                mock.patch.object(tempo, "engine_starts", measured):
            note = tempo.settle({"dir": self.d, "src": self.d, "songs": [self.song]})[0]
        return note["a.mp3"]["grid"], seen

    def test_engine_plays_rekordboxs_beats_exactly(self):
        g, seen = self.settle({"a.mp3": 0.0512})
        self.assertEqual(seen, {"a.mp3": self.mac[:-3] + "EXT"})  # (measured against rekordbox's own waveform)
        self.assertEqual(g["from"], "rekordbox")
        self.assertAlmostEqual(g["eng"], 0.0512)
        rb, eng = beats.times(g, "rekordbox"), beats.times(g, "engine")
        for (a, _), (b, _) in zip(rb[1:9], eng[1:9]):
            self.assertAlmostEqual(a - b, 0.0512, places=6)

    def test_unmeasured_keeps_the_usual_mp3_start(self):
        g, _ = self.settle({})
        self.assertNotIn("eng", g)

    def test_a_main_app_other_than_rekordbox_is_what_engine_plays(self):
        with open(os.path.join(self.d, gridedit.CARRY), "w") as f:
            json.dump({"a.mp3": {"from": "serato@USB", "grid": [120.0, 200.0]}}, f)
        g, _ = self.settle({"a.mp3": 0.02})
        self.assertEqual(g["from"], "main")
        self.assertAlmostEqual(T.ms_of(g), 200.0, places=3)
        self.assertAlmostEqual(g["eng"], 0.02)

    def alone(self, starts, song=None):
        """A song rekordbox hasn't analysed: (the note, what was asked to be measured)."""
        seen = {}

        def measured(dir, src, ext, budget):
            seen.update(ext)
            return {r: starts[r] for r in ext if r in starts}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {}), \
                mock.patch.object(tempo, "engine_starts", measured):
            return tempo.settle({"dir": self.d, "src": self.d, "songs": [song or self.song]})[0], seen

    def test_a_grid_of_the_crates_own_gets_engines_start_too(self):
        own = json.loads(json.dumps(self.song["own_grid"]))
        note, seen = self.alone({"a.mp3": 0.0512})
        self.assertEqual(seen, {"a.mp3": ""})  # (no waveform of rekordbox's: as the file's header says)
        self.assertNotIn("grid", note["a.mp3"])
        self.assertEqual(self.song["own_grid"], own)  # (the analysis itself is left as it was)
        g = tempo.plays(note, self.song)
        for (a, _), (b, _) in zip(beats.times(g, "rekordbox")[1:9], beats.times(g, "engine")[1:9]):
            self.assertAlmostEqual(a - b, 0.0512, places=6)
        self.assertEqual(tempo.plays(note, dict(self.song, size=2)), own)  # (another file since: not its start)
        half = tempo.fold(own, 0.5)  # (a tap just now, before the note is settled again)
        self.assertEqual(tempo.plays(note, dict(self.song, own_grid=half)), {**half, "eng": 0.0512})
        self.assertEqual(self.alone({"a.mp3": 0.0512})[0], note)  # (settled again: the same)

    def test_a_start_the_lead_tells_otherwise_isnt_taken_for_the_crates_own(self):
        """An MP3 whose header speaks of an encoder's start that wasn't heard as its lead (two ID3 tags, a stream
        copy): Engine's start from the header alone would put the beats 50 ms off."""
        for lead, start, taken in ((0.048, 0.0512, True), (0.022, 0.0251, True), (0.0, 0.0, True), (0.0, 0.0512, False), (0.0, 0.0251, False),
                                   (0.048, 0.0251, False)):
            song = dict(self.song, own_grid={**self.song["own_grid"], "lead": lead})
            note, _ = self.alone({"a.mp3": start}, song)
            self.assertEqual(tempo.plays(note, song).get("eng"), start if taken else None, (lead, start))

    def test_a_settled_grid_that_keeps_its_old_start_gets_no_other_for_engine(self):
        """(Another app holds its cues: cues.held_elsewhere.) No waveform to measure it by: as it was before."""
        with open(os.path.join(self.d, gridedit.CARRY), "w") as f:
            json.dump({"a.mp3": {"from": "serato@USB", "grid": [120.0, 200.0]}}, f)
        for lead, taken in ((0.0, False), (0.048, True)):
            note, _ = self.alone({"a.mp3": 0.0512}, dict(self.song, own_grid={**self.song["own_grid"], "lead": lead}))
            self.assertEqual((note["a.mp3"]["grid"]["from"], note["a.mp3"]["grid"].get("eng")), ("main", 0.0512 if taken else None))

    def test_a_grid_of_the_crates_own_without_a_start_or_lossless_is_as_it_was(self):
        note, _ = self.alone({})
        self.assertEqual(tempo.plays(note, self.song), self.song["own_grid"])
        wav = dict(self.song, rel="a.wav")
        note, seen = self.alone({"a.wav": 0.0512}, wav)
        self.assertEqual((tempo.plays(note, wav), seen), (wav["own_grid"], {}))

    def test_a_lossless_song_needs_no_measuring(self):
        self.song = dict(self.song, rel="a.wav")
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {
                "a.wav": dict(rekordbox_usb.BLANK, anlz=self.mac, bpm=tempo.grid(self.mac))}), \
                mock.patch.object(tempo, "engine_starts", lambda *a: a[2] and self.fail("measured a WAV") or {}):
            tempo.settle({"dir": self.d, "src": self.d, "songs": [self.song]})


class BigCover(unittest.TestCase):
    """An MP3 with a cover over 1 MB was read as one without an encoder's start: its grid is drawn again, once."""

    def test_only_a_grid_with_a_wrong_start_is_drawn_again(self):
        import dj_analyze, io
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src, n = os.path.join(d, "music"), 1 << 21
        os.makedirs(src)
        frame = b"\xff\xfb\x90\x64" + bytes(32) + b"Xing" + bytes(116)
        tag = b"ID3\x04\0\0" + bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127]) + bytes(n)
        files = {"big.mp3": tag + frame + b"LAME3.100", "plain.mp3": tag + frame + bytes(9), "right.mp3": frame + b"LAME3.100",
                 "flat.wav": bytes(64)}
        cache = {}
        for i, (rel, data) in enumerate(files.items()):
            with open(os.path.join(src, rel), "wb") as f:
                f.write(data + bytes(400))
            st = os.stat(os.path.join(src, rel))
            cache[rel] = {"size": st.st_size, "mtime": int(st.st_mtime), "v": dj_analyze.VERSION, "bpm": 100, "bpm2": 100, "rate": 44100,
                          "comment": "kept", "grid_id": f"{i:016x}", "bpm3": 100,
                          "grid": {**G, "lead": 0.048 if rel == "right.mp3" else 0.0, "v": dj_analyze.GRID_VERSION}}
        note = os.path.join(d, "dj-analysis.json")
        with open(note, "w") as f:
            json.dump(cache, f)
        drawn = []

        def draw(path, rate, home, gid, near=False):
            self.assertFalse(near)
            drawn.append((os.path.basename(path), rate, gid))
            return {"grid": {**G, "lead": beats.lead(path), "v": dj_analyze.GRID_VERSION}, "grid_id": gid}

        class Here:
            def __init__(self, n): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            imap_unordered = staticmethod(map)
        for _ in range(2):
            with mock.patch.object(dj_analyze, "draw", draw), mock.patch.object(dj_analyze, "Pool", Here), \
                    mock.patch.object(sys, "argv", ["dj_analyze.py", src, note, d]), \
                    mock.patch.object(sys, "stdin", io.StringIO("\n".join(files) + "\n")), mock.patch("builtins.print"):
                dj_analyze.main()
        self.assertEqual(drawn, [("big.mp3", 44100, f"{0:016x}")])  # (in the same folder, and not a second time)
        with open(note) as f:
            now = json.load(f)
        self.assertEqual(now.pop("big.mp3"), {**cache.pop("big.mp3"), "far": 0.048, "grid": {**G, "lead": 0.048, "v": dj_analyze.GRID_VERSION}})
        self.assertEqual(now, cache)

    def test_an_own_tempo_between_two_is_found_again_once(self):
        """beats.tempo leaned to a side (147 drawn as 146.84): a grid it drew between two tempos is drawn again, once,
        and only where the song goes by it: never under rekordbox's grid, a deck's or one set by hand."""
        import dj_analyze, io
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "music")
        os.makedirs(src)
        songs = {"off.mp3": (146.84, "grid"), "whole.mp3": (147.0, "grid"), "half.mp3": (97.5, "grid"), "rb.mp3": (146.84, "rekordbox"),
                 "you.mp3": (146.84, "you"), "deck.mp3": (146.84, "engine"), "none.mp3": (146.84, None), "main.mp3": (146.84, "grid"),
                 "set.mp3": (146.84, "grid"), "carried.mp3": (146.84, "grid")}
        cache, tempos = {}, {}
        for i, (rel, (bpm, by)) in enumerate(songs.items()):
            with open(os.path.join(src, rel), "wb") as f:
                f.write(bytes(400))
            st = os.stat(os.path.join(src, rel))
            cache[rel] = {"size": st.st_size, "mtime": int(st.st_mtime), "v": dj_analyze.VERSION, "bpm": 147, "bpm2": 147, "rate": 44100,
                          "grid_id": f"{i:016x}", "bpm3": 147, "grid": {**G, "bpm": bpm, "v": dj_analyze.GRID_VERSION}}
            if by:
                tempos[rel] = {"from": by}
        tempos["main.mp3"]["grid"] = {**G, "from": "main"}  # (the main app's grid, carried: tempo.settle)
        with open(os.path.join(d, gridedit.EDITS), "w") as f:
            json.dump({"set.mp3": {"bpm": 146.84, "ms": 48}}, f)  # (set by hand since the tempo was last settled)
        with open(os.path.join(d, gridedit.CARRY), "w") as f:
            json.dump({"carried.mp3": {"grid": [146.84, 48], "from": "serato"}}, f)  # (and one carried since)
        note = os.path.join(d, "dj-analysis.json")
        for path, data in ((note, cache), (os.path.join(d, "dj-tempo.json"), tempos)):
            with open(path, "w") as f:
                json.dump(data, f)
        drawn = []

        def draw(path, rate, home, gid, near=False):  # (still between two: not drawn a second time all the same)
            drawn.append(os.path.basename(path))
            return {"grid": {**G, "bpm": 146.9, "v": dj_analyze.GRID_VERSION}, "grid_id": gid, "fine": dj_analyze.FINE}

        class Here:
            def __init__(self, n): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            imap_unordered = staticmethod(map)
        for _ in range(2):
            with mock.patch.object(dj_analyze, "draw", draw), mock.patch.object(dj_analyze, "Pool", Here), \
                    mock.patch.object(sys, "argv", ["dj_analyze.py", src, note, d]), \
                    mock.patch.object(sys, "stdin", io.StringIO("\n".join(songs) + "\n")), mock.patch("builtins.print"):
                dj_analyze.main()
        self.assertEqual(drawn, ["off.mp3"])
        with open(note) as f:
            now = json.load(f)
        self.assertEqual(now.pop("off.mp3")["grid"]["bpm"], 146.9)
        cache.pop("off.mp3")
        self.assertEqual(now, cache)

    def test_a_tempo_found_again_keeps_the_start_another_app_holds(self):
        """A tempo drawn again isn't a start measured anew: with Serato used here (cues.held_elsewhere: every song) it's
        still done, once, and the song keeps the start it had, so no cue moves. One whose start isn't in doubt isn't
        even asked about."""
        import anlz, cues, dj_analyze, io
        from test_otherdj import big
        for held in (True, False):
            d = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, d, True)
            src = os.path.join(d, "music")
            os.makedirs(src)
            big(os.path.join(src, "big.mp3"))
            big(os.path.join(src, "right.mp3"))
            with open(os.path.join(src, "a.wav"), "wb") as f:
                f.write(bytes(400))
            leads, cache = {"big.mp3": 0.0, "right.mp3": 0.048, "a.wav": 0.0}, {}
            for i, (rel, lead) in enumerate(leads.items()):
                st = os.stat(os.path.join(src, rel))
                cache[rel] = {"size": st.st_size, "mtime": int(st.st_mtime), "v": dj_analyze.VERSION, "bpm": 147, "bpm2": 147, "rate": 44100,
                              "grid_id": f"{i:016x}", "grid": {**G, "bpm": 146.84, "lead": lead, "v": dj_analyze.GRID_VERSION}}
            note = os.path.join(d, "dj-analysis.json")
            for path, data in ((note, cache), (os.path.join(d, "dj-tempo.json"), {r: {"from": "grid"} for r in leads})):
                with open(path, "w") as f:
                    json.dump(data, f)
            drawn, asked, W = [], [], np.zeros((3000, 5), np.float32)

            def analyse(path, rate=0):
                drawn.append(os.path.basename(path))
                return {**G, "bpm": 146.9, "lead": beats.lead(path)}, W

            def ask(dir, rels, *a):
                asked.append(sorted(rels))
                return set(rels) if held else set()

            class Here:
                def __init__(self, n): pass
                def __enter__(self): return self
                def __exit__(self, *a): pass
                imap_unordered = staticmethod(map)
            for _ in range(3):
                with mock.patch.object(beats, "analyse", analyse), mock.patch.object(dj_analyze, "third", lambda p: None), \
                        mock.patch.object(dj_analyze, "Pool", Here), mock.patch.object(cues, "held_elsewhere", ask), \
                        mock.patch.object(sys, "argv", ["dj_analyze.py", src, note, d]), \
                        mock.patch.object(sys, "stdin", io.StringIO("\n".join(leads) + "\n")), mock.patch("builtins.print"):
                    dj_analyze.main()
            with open(note) as f:
                now = json.load(f)
            self.assertEqual(drawn, ["big.mp3", "right.mp3", "a.wav"], held)  # (each once)
            self.assertEqual({r: (c["grid"]["bpm"], c["grid"]["lead"], c.get("far")) for r, c in now.items()},
                             {"big.mp3": (146.9, 0.0, None) if held else (146.9, 0.048, 0.048), "right.mp3": (146.9, 0.048, None),
                              "a.wav": (146.9, 0.0, None)}, held)
            self.assertEqual(asked[0], ["big.mp3"])

    def test_a_song_another_app_holds_cues_for_keeps_its_start(self):
        """cues.held_elsewhere: not drawn again for its start; what else is due for it is still done, on that start."""
        import cues, dj_analyze
        from test_otherdj import big
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        big(os.path.join(d, "a.mp3"))
        grid = lambda lead: {"grid": {**G, "lead": lead, "v": dj_analyze.GRID_VERSION}}  # noqa: E731
        whole = {"bpm": 100, "bpm2": 100, **grid(0.0)}
        for had, now, redo, want in (
                (whole, whole, True, None),  # (nothing else to do)
                ({"bpm": 100, **grid(0.0)}, {"bpm": 100, **grid(0.0)}, True, (False, True)),  # (its second count is)
                ({"bpm": 100, "bpm2": 100}, {"bpm": 100, "bpm2": 100}, False, (False, True)),  # (a grid that failed)
                (None, whole, False, (False, True)), (None, {**whole, **grid(0.048)}, False, (False, False))):  # (its file changed)
            job, cache = (d, "a.mp3", had, d, "e" * 16, redo, False), {"a.mp3": now}
            asked = []
            for held in (True, False):
                def ask(dir, rels, src, volumes, lost):
                    asked.append((dir, rels, src, volumes))
                    return set(rels) if held else set()
                with mock.patch.object(cues, "held_elsewhere", ask):
                    out = dj_analyze.settled([job], cache, d, "/v")
                self.assertEqual(out, [job] if not held else [job[:5] + want] if want else [], (had, now, held))
            self.assertEqual(asked, [(d, ["a.mp3"], d, "/v")] * 2)
        fresh = (d, "a.mp3", None, d, "", False, False)
        for cache, tempo_, near in (({}, {}, True), ({}, {"grid": {"lead": 0.048}}, False), ({}, {"own": {"lead": 0.048}}, False),
                                    ({"a.mp3": {**whole, "far": 0.048}}, {}, False)):  # (measured before: it stays so)
            with open(os.path.join(d, "dj-tempo.json"), "w") as f:
                json.dump({"a.mp3": tempo_}, f)
            with mock.patch.object(cues, "held_elsewhere", lambda dir, rels, *a: set(rels)):
                self.assertEqual(dj_analyze.settled([fresh], cache, d, "/v"), [fresh[:6] + (near,)], (cache, tempo_))
        with mock.patch.object(cues, "held_elsewhere", mock.Mock(side_effect=AssertionError("asked"))):
            with open(os.path.join(d, "b.mp3"), "wb") as f:
                f.write(bytes(4000))
            job = (d, "b.mp3", None, d, "", False, False)  # (its start was never in doubt)
            self.assertEqual(dj_analyze.settled([job], {}, d, None), [job])
        W = np.zeros((3000, 5), np.float32)
        with mock.patch.object(beats, "analyse", lambda p, rate=0: ({**G, "lead": beats.lead(p)}, W)), \
                mock.patch.object(dj_analyze, "third", lambda p: None):
            self.assertEqual([dj_analyze.draw(os.path.join(d, "a.mp3"), 44100, os.path.join(d, "g"), "f" * 16, near)["grid"]["lead"]
                              for near in (True, False)], [0.0, 0.048])

    def test_only_a_start_found_behind_a_cover_is_marked(self):
        """dj_analyze.mark, for cues.starts: Serato, Traktor and VirtualDJ go by it. An MP3 read right all along isn't."""
        import cues, dj_analyze
        from test_otherdj import big
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        big(os.path.join(d, "big.mp3"))
        with open(os.path.join(d, "big.mp3"), "rb") as f, open(os.path.join(d, "right.mp3"), "wb") as to:
            to.write(f.read()[10 + (1 << 20):])
        g = lambda lead, **k: {"grid": {**G, "lead": lead}, **k}  # noqa: E731
        for rel, was, now, far in (
                ("big.mp3", {}, g(0.048), 0.048), ("big.mp3", g(0.0), g(0.048), 0.048),  # (new; and measured anew)
                ("big.mp3", {}, g(0.0), None), ("big.mp3", g(0.0), g(0.0), None),  # (left as it was read before)
                ("big.mp3", g(0.048, far=0.048), g(0.048, far=0.048), 0.048), ("big.mp3", g(0.048, far=0.048), g(0.048), 0.048),
                ("big.mp3", {"far": 0.048}, {"grid_error": "x"}, 0.048), ("big.mp3", g(0.048), g(0.048), None),
                ("right.mp3", {}, g(0.048), None), ("right.mp3", g(0.0), g(0.048), None),
                ("right.mp3", g(0.048, far=0.048), g(0.048), 0.048), ("right.mp3", g(0.048, far=0.048), g(0.0, far=0.048), None)):
            self.assertEqual(dj_analyze.mark(os.path.join(d, rel), was, dict(now)).get("far"), far, (rel, was, now))
        for was, now, want in ((g(0.048, far=0.048), g(0.0), {"left": 0.048}), (g(0.0, left=0.048), g(0.0), {"left": 0.048}),
                               (g(0.0), g(0.0), {}), (g(0.048, far=0.048), g(0.048), {"far": 0.048})):
            got = dj_analyze.mark(os.path.join(d, "gone.aiff"), was, dict(now))  # (made lossless again: rekordbox.lag)
            self.assertEqual({k: got[k] for k in ("far", "left") if k in got}, want, (was, now))
        for was, now, want in (({"held": True}, g(0.0), True), ({"held": True}, {"grid_error": "x"}, True), ({"held": True}, g(0.048), None),
                               (g(0.0, held=True), g(0.0, held=True), True), (g(0.0), g(0.0), None)):  # (until it's measured)
            self.assertEqual(dj_analyze.mark(os.path.join(d, "big.mp3"), was, dict(now)).get("held"), want, (was, now))
        note = os.path.join(d, "dj-analysis.json")
        for n, (data, want) in enumerate((({"e\u0301.mp3": {"far": 0.048}, "b.mp3": {}, "c.mp3": None, "d.mp3": {"far": "x"}},
                                           {"e\u0301.mp3": 0.048, "\u00e9.mp3": 0.048}), ([], {}), ({"b.mp3": {"far": 0.022}}, {"b.mp3": 0.022}))):
            with open(note, "w") as f:
                json.dump(data, f)
            self.assertEqual(cues.starts(d), want)
        os.remove(note)
        self.assertEqual((cues.starts(d), cues.starts(None)), ({}, {}))

    def test_a_run_tells_it_where_the_usbs_are(self):
        import dj
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for vols in (None, "/v"):
            with mock.patch.object(dj, "PY", __file__), mock.patch.object(dj.subprocess, "run") as run:
                run.return_value = mock.Mock(stdout="", stderr="", returncode=0)
                dj.analyse(d, d, vols)
            self.assertEqual(run.call_args[0][0][2:], [d, os.path.join(d, dj.CACHE)] + ([vols] if vols else []))

    def test_a_grid_that_cant_be_drawn_again_stays(self):
        """A full disk midway: the song keeps the grid and the files it has, and is tried again a day on."""
        import anlz, dj_analyze, io
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src, note, gid = os.path.join(d, "music"), os.path.join(d, "dj-analysis.json"), "b" * 16
        os.makedirs(src)
        with open(os.path.join(src, "a.mp3"), "wb") as f:
            f.write(bytes(4000))
        st, home = os.stat(os.path.join(src, "a.mp3")), []
        had = {"size": st.st_size, "mtime": int(st.st_mtime), "v": dj_analyze.VERSION, "bpm": 100, "bpm2": 100, "rate": 44100,
               "grid_id": gid, "grid": {**G, "lead": 0.0, "v": dj_analyze.GRID_VERSION}}
        with open(note, "w") as f:
            json.dump({"a.mp3": had}, f)

        class Here:
            def __init__(self, n): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass

            @staticmethod
            def imap_unordered(fn, jobs):
                for job in jobs:
                    home.append(os.path.join(job[3], job[4]))
                    if len(home) == 1:
                        os.makedirs(home[0])
                        for name in anlz.NAMES + (anlz.ENGINE,):
                            with open(os.path.join(home[0], name), "w") as f:
                                f.write("before " + name)
                    yield fn(job)

        def run(now, full=True):
            W, new = np.zeros((3000, 5), np.float32), {**G, "lead": 0.048}
            view = mock.Mock(side_effect=OSError("No space left on device")) if full else mock.Mock(return_value=b"new")
            files = mock.Mock(return_value=(b"new", b"new"))
            real = open

            def disk(p, *a, **k):  # (the .EXT can't be written: the .DAT before it could)
                if full and str(p).endswith("EXT.tmp") and dj_analyze.WAS not in str(p).split(os.sep):
                    raise OSError("No space left on device")
                return real(p, *a, **k)
            with mock.patch.object(dj_analyze, "Pool", Here), mock.patch.object(beats, "lead", lambda p, far=True: 0.048), \
                    mock.patch.object(beats, "analyse", lambda p, rate=0: (dict(new), W)), \
                    mock.patch.object(anlz, "files", files), mock.patch.object(anlz, "engine_overview", lambda *a: b"new"), \
                    mock.patch.object(dj_analyze, "third", lambda p: None), mock.patch("builtins.open", disk), \
                    mock.patch.object(dj_analyze.time, "time", lambda: now), \
                    mock.patch.object(sys, "argv", ["dj_analyze.py", src, note, d]), \
                    mock.patch.object(sys, "stdin", io.StringIO("a.mp3\n")), mock.patch("builtins.print"):
                dj_analyze.main()
            with real(note) as f:
                return json.load(f)["a.mp3"]
        t = int(time.time())
        now = run(t)
        self.assertEqual(now, {**had, "grid_error": "No space left on device", "grid_at": t})
        for name in anlz.NAMES + (anlz.ENGINE,):
            with open(os.path.join(home[0], name)) as f:
                self.assertEqual(f.read(), "before " + name)
        self.assertEqual((run(t + 3600), len(home)), (now, 1))  # (not each run)
        now = run(t + 90000, full=False)
        self.assertEqual((now["grid"]["lead"], "grid_error" in now, len(home)), (0.048, False, 2))
        with open(os.path.join(home[0], anlz.NAMES[0])) as f:
            self.assertEqual(f.read(), "new")


    def test_a_changed_files_grid_from_before_is_kept(self):
        """The file changed too (a tag typed in): listened to from the start, in the same folder. What was there stays
        known as The Crate's, so the USB's copy with cues set on a deck still gets the new grid (rekordbox_usb.ours)."""
        import anlz, dj_analyze
        d, gid = tempfile.mkdtemp(), "c" * 16
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "a.mp3"), "wb") as f:
            f.write(bytes(4000))
        home = os.path.join(d, "grids", gid)
        os.makedirs(home)
        for name in anlz.NAMES:
            with open(os.path.join(home, name), "w") as f:
                f.write("before " + name)
        W = np.zeros((3000, 5), np.float32)
        with mock.patch.object(beats, "analyse", lambda p, rate=0: ({**G, "lead": 0.048}, W)), \
                mock.patch.object(anlz, "files", lambda *a, **k: (b"new", b"new")), \
                mock.patch.object(anlz, "engine_overview", lambda *a: b"new"), \
                mock.patch.object(dj_analyze, "third", lambda p: None), mock.patch.object(dj_analyze, "tags", lambda p: {}), \
                mock.patch.object(dj_analyze, "listen", lambda p: {"bpm": 100, "bpm2": 100}):
            out = dj_analyze.one((d, "a.mp3", None, os.path.join(d, "grids"), gid, False, False))[1]
        self.assertEqual((out["grid"]["lead"], out["grid_id"]), (0.048, gid))
        for name in anlz.NAMES:
            with open(os.path.join(home, name)) as now, open(os.path.join(home, dj_analyze.WAS, name)) as was:
                self.assertEqual((now.read(), was.read()), ("new", "before " + name))


class Moved(unittest.TestCase):
    def test_a_deck_move_is_told_from_the_analysis(self):
        plain = engine.pack(engine.beat_blob(G, 44100, 20 * 44100)[0])
        self.assertFalse(engine.moved(plain))
        blob = hand(G, dict(G, first=0.25))
        self.assertTrue(engine.moved(blob))
        self.assertAlmostEqual(engine.beat_read(blob)[1] - engine.beat_read(blob, analysed=True)[1], 0.15, places=4)
        self.assertFalse(engine.moved(b"junk"))


class Main(unittest.TestCase):
    """A whole run on a scratch USB with Engine DJ and Serato; rekordbox on this Mac stood in for."""
    rel = "a.wav"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "USB"), os.path.join(self.d, "music")
        os.makedirs(self.src)
        os.makedirs(os.path.join(self.usb, "_Serato_"))
        open(os.path.join(self.usb, "_Serato_", "database V2"), "wb").close()
        self.song = os.path.join(place.folder(self.usb), self.rel)
        os.makedirs(os.path.dirname(self.song))
        T.wav(self.song, secs=20)
        T.wav(os.path.join(self.src, self.rel), secs=20)
        serato.set_grid(self.song, 120.0, 0.3 + beats.LATE)  # Serato's own: 331 ms
        self.deck = dict(G, first=0.2)  # the deck's own analysis: 231 ms
        self.db = T.engine_db(self.usb, [(1, f"../{place.web(self.usb)}/{self.rel}",
                                          engine.pack(engine.beat_blob(self.deck, 44100, 20 * 44100)[0]))])
        self.mac = {"have": {self.rel: (120.0, T.ms_of(G), 0)}, "written": []}  # rekordbox's: 131 ms
        self.job = {"dir": self.d, "src": self.src, "usb": self.usb, "is_open": lambda: False, "main": "rekordbox",
                    "songs": [{"rel": self.rel, "own_grid": dict(G, first=0.05)}]}

    def fake_mac(self, job, songs, problems, is_open):
        m = self.mac

        def write(grids, backups):
            for rel, e in grids.items():
                m["have"][rel] = (e["bpm"], e["ms"], time.time())
                m["written"].append((rel, e["bpm"], e["ms"]))
        return gridedit.Place("mac", dict(m["have"]), write, not is_open()), (mock.Mock(), {})

    def go(self, check=False):
        with mock.patch.object(gridedit, "mac_place", self.fake_mac):
            return (gridedit.check if check else gridedit.run)(dict(self.job))

    def serato_ms(self):
        b, pos = serato.grid(self.song)
        return gridedit.norm(b, pos * 1000)

    def check(self):
        self.go(check=True)
        with open(os.path.join(self.d, gridedit.CHECK)) as f:
            return json.load(f)

    def deck_moves(self, first, later=5):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = 1", (hand(self.deck, dict(G, first=first)),))
        con.execute("UPDATE Track SET lastEditTime = ?", (int(time.time()) + later,))
        con.commit(), con.close()

    def test_main_rekordbox_reaches_engine_and_serato_then_rests(self):
        self.assertEqual(self.check()["differ"], [self.rel])
        said = self.go()
        self.assertFalse([l for l in said if "PROBLEM" in l], said)
        self.assertEqual(self.mac["written"], [])  # (rekordbox is the source: never written)
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 131.0)))  # (the deck's own analysis)
        self.assertTrue(any(f.startswith("USB-m-") for f in os.listdir(os.path.join(self.d, "dj-backups"))))
        # Serato's grid may have been moved there by hand before The Crate kept track: never replaced unasked
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 331.0)))
        self.assertIn("grid: 1 song in serato@USB kept as it is until you press Match them", said)
        self.assertEqual(self.check()["differ"], [self.rel])
        gridedit.check_put(self.d, match=True)  # Match them
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 131.0)))
        self.assertNotIn("match", self.check())  # (asked once)
        why = {r["why"] for r in gridedit.history(self.d)}
        self.assertTrue({"engine@USB", "serato@USB"} <= why, why)  # (what each held is kept)
        with open(os.path.join(self.d, gridedit.CARRY)) as f:
            held = json.load(f)[self.rel]
        self.assertEqual(held["from"], "mac")
        self.assertTrue(gridedit.same(held["was"]["engine@USB"], (120.0, 231.0)))
        self.assertEqual(gridedit.load(self.d), {})  # (no grid of yours made up)
        db, song = T.Run.read(self, self.db), T.Run.read(self, self.song)
        self.assertEqual([l for l in self.go() if "set in" in l or "kept as" in l], [])
        self.assertEqual((T.Run.read(self, self.db), T.Run.read(self, self.song)), (db, song))
        self.assertEqual(self.check()["differ"], [])
        # Undo: each app gets back its own grid The Crate replaced, and keeps it; rekordbox's (the main app) stays
        self.assertTrue(gridedit.can_undo(self.d, self.rel))
        u = gridedit.undo(self.d, self.rel)
        self.assertEqual({k: gridedit.norm(*v) for k, v in u["keep"].items()},
                         {"serato@USB": (120.0, 331.0), "engine@USB": (120.0, 231.0)})
        self.assertFalse(gridedit.can_undo(self.d, self.rel))
        self.assertEqual(gridedit.load(self.d), {})  # (no grid of yours made up)
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 331.0)))
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 231.0)))
        self.assertEqual(self.mac["written"], [])
        self.assertEqual(self.mac["have"][self.rel][:2], (120.0, T.ms_of(G)))
        self.assertEqual(self.check()["differ"], [])  # (kept as you had them: not told again)
        db, song = T.Run.read(self, self.db), T.Run.read(self, self.song)
        gridedit.check_put(self.d, match=True)  # (Match them again: still yours, never taken back unasked)
        self.go()
        self.assertEqual((T.Run.read(self, self.db), T.Run.read(self, self.song)), (db, song))
        # rekordbox's grid moved since Undo: told at once, and every app follows it
        self.mac["have"][self.rel] = (120.0, 181.0, time.time())
        self.assertEqual(self.check()["differ"], [self.rel])
        said = self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 181.0)), said)
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 181.0)))
        self.assertEqual(self.mac["written"], [])
        self.assertEqual(self.check()["differ"], [])
        with open(os.path.join(self.d, gridedit.CARRY)) as f:
            self.assertNotIn("keep", json.load(f)[self.rel])

    def test_the_crates_own_grid_in_serato_is_replaced_unasked(self):
        serato.set_grid(self.song, 120.0, 0.081, same_size=True)  # (what serato.py wrote: The Crate's own grid)
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 131.0)))

    def test_main_engine_reaches_rekordbox(self):
        self.job["main"] = "engine"
        self.go()
        self.assertEqual(self.mac["written"], [])  # (rekordbox's may be moved by hand: asked first)
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 331.0)))
        gridedit.check_put(self.d, match=True)  # (picking Engine DJ in Options, then Use Engine DJ)
        self.go()
        self.assertEqual(len(self.mac["written"]), 1)
        self.assertTrue(gridedit.same(self.mac["written"][0][1:], (120.0, 231.0)))
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 231.0)))
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 231.0)))  # (the source, untouched)

    def test_main_engine_waits_for_rekordbox_to_close(self):
        self.job["main"], self.job["is_open"], self.job["match"] = "engine", lambda: True, True
        self.go()
        self.assertEqual(self.mac["written"], [])

    def test_a_grid_moved_on_a_deck_goes_everywhere(self):
        self.go()
        self.deck_moves(0.25)  # 281 ms, by hand on the deck
        said = self.go()
        self.assertTrue(any("follows the grid moved in engine@USB" in l for l in said), said)
        e = gridedit.load(self.d)[self.rel]
        self.assertTrue(gridedit.same((e["bpm"], e["ms"]), (120.0, 281.0)), e)
        self.assertTrue(gridedit.same(self.mac["written"][-1][1:], (120.0, 281.0)))
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 281.0)))
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 281.0)))
        u = gridedit.undo(self.d, self.rel)  # Undo: rekordbox's back
        self.assertTrue(gridedit.same((u["bpm"], u["ms"]), (120.0, 131.0)), u)

    def test_moved_in_two_apps_the_newest_wins_and_is_listed(self):
        self.go()
        gridedit.check_put(self.d, match=True)
        self.go()
        st = os.stat(self.song)
        serato.set_grid(self.song, 120.0, 0.4 + beats.LATE, same_size=True)  # moved in Serato: 431 ms, earlier
        os.utime(self.song, (st.st_atime, time.time() - 100))
        self.deck_moves(0.25, later=50)  # and on a deck, later
        self.go()
        e = gridedit.load(self.d)[self.rel]
        self.assertTrue(gridedit.same((e["bpm"], e["ms"]), (120.0, 281.0)), e)
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 281.0)))
        both = self.check()["both"]
        self.assertEqual([(b["rel"], b["kept"]) for b in both], [(self.rel, "engine@USB")])
        self.assertEqual(sorted(both[0]["places"]), ["engine@USB", "serato@USB"])
        self.assertEqual({k: gridedit.norm(*v) for k, v in both[0]["lost"].items()}, {"serato@USB": (120.0, 431.0)})
        # the alert's Undo: Serato gets its own move back and keeps it; the deck's stays, never rekordbox's everywhere
        self.assertTrue(gridedit.keep_lost(self.d, self.rel, both[0]["lost"]))
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 431.0)))
        self.assertTrue(gridedit.same(T.engine_grid(self.db)[0], (120.0, 281.0)))
        self.assertTrue(gridedit.same(self.mac["written"][-1][1:], (120.0, 281.0)))
        self.assertEqual([l for l in self.go() if "set in" in l or "follows" in l], [])  # (it rests)
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 431.0)))
        self.assertEqual(self.check()["differ"], [])
        gridedit.put(self.d, self.rel, 120.0, 300.0)  # (a new grid of yours: every app plays it again)
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 300.0)))

    def test_the_crates_own_engine_rows_are_left_to_engine_py(self):
        blob = engine.pack(engine.beat_blob(G, 44100, 20 * 44100)[0])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE PerformanceData SET beatData = ?", (blob,))
        con.commit(), con.close()
        engine.remember(os.path.join(self.d, "dj-backups"), {engine.print_of(blob)})
        self.mac["have"][self.rel] = (120.0, 140.0, 0)
        self.go()
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT beatData FROM PerformanceData").fetchone()[0], blob)
        con.close()

    def test_no_rekordbox_the_crates_grid(self):
        self.mac["have"] = {}
        self.job["main"] = "rekordbox"
        con = sqlite3.connect(self.db)
        con.execute("DELETE FROM PerformanceData")
        con.commit(), con.close()
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 331.0)))  # (Serato's: asked first)
        gridedit.check_put(self.d, match=True)
        self.go()
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 81.0)))  # (The Crate's own: first 0.05)

    def test_without_a_main_app_only_your_grids(self):
        self.job.pop("main")
        self.assertEqual(self.go(), [])
        self.assertTrue(gridedit.same(self.serato_ms(), (120.0, 331.0)))


class Untimed(unittest.TestCase):
    """An MP3 whose start in Engine DJ isn't measured yet: measured at the next sync (against the USB's own
    rekordbox export when rekordbox isn't on this Mac), and counted in the self-check until it is."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "USB"))
        self.job = {"dir": self.d, "src": self.d, "usb": os.path.join(self.d, "USB"), "is_open": lambda: False,
                    "main": "rekordbox", "songs": [{"rel": "a.mp3"}, {"rel": "b.wav"}]}
        have = {"a.mp3": (120.0, 131.0, 0), "b.wav": (120.0, 131.0, 0)}
        self.places = [gridedit.Place("mac", dict(have), None), gridedit.Place("engine@USB", dict(have), None)]

    def check(self, clock, whys=None):
        def clocks(*a, whys=None, **k):
            whys is not None and whys.update(why or {})
            return clock
        why = whys
        with mock.patch.object(gridedit, "mac_place", lambda *a: (self.places[0], (mock.Mock(), {}))), \
                mock.patch.object(gridedit, "usb_place", lambda *a: None), \
                mock.patch.object(gridedit, "engine_place", lambda *a: self.places[1]), \
                mock.patch.object(gridedit, "serato_place", lambda *a: None), \
                mock.patch.object(gridedit, "clocks", clocks):
            said = gridedit.check(dict(self.job))
        return said, gridedit._read(self.d, gridedit.CHECK)

    def test_counted_until_measured(self):
        said, c = self.check({})
        self.assertEqual((c["differ"], c["untimed"]), (["a.mp3"], ["a.mp3"]))
        self.assertIn("1 not timed for Engine DJ", said)
        said, c = self.check({"a.mp3": 0.05})
        self.assertEqual((c["differ"], c["untimed"], said), ([], [], ""))

    def test_one_only_rekordbox_can_fix_has_its_own_chip(self):
        said, c = self.check({}, {"a.mp3": "rekordbox analysed another copy of this song"})
        self.assertEqual((c["differ"], c["untimed"], c["analyse"]), ([], [], ["a.mp3"]))  # (not under Match them)
        self.assertIn("1 song to analyse in rekordbox", said)
        said, c = self.check({"a.mp3": 0.05})
        self.assertEqual((c["differ"], c["analyse"], said), ([], [], ""))

    def test_one_nothing_can_time_keeps_engines_own_analysis_and_counts_as_matched(self):
        said, c = self.check({}, {"a.mp3": "no MP3 sound found in the file"})
        self.assertEqual((c["differ"], c["untimed"], c["analyse"], said), ([], [], [], ""))  # (no chip without a fix)
        self.assertEqual(gridedit.untimeable({"a.mp3": "x", "c.m4a": "x", "d.mp3": mp3clock.NOT_YET,
                                                "e.mp3": mp3clock.DISPUTED}), {"a.mp3"})

    def test_a_disputed_start_is_under_match_them_until_settled(self):
        said, c = self.check({}, {"a.mp3": mp3clock.DISPUTED})
        self.assertEqual((c["differ"], c["untimed"], c["analyse"]), (["a.mp3"], ["a.mp3"], []))
        said, c = self.check({"a.mp3": 2257 / 44100})  # (after Match them: the header's start, synced)
        self.assertEqual((c["differ"], c["untimed"], c["analyse"], said), ([], [], [], ""))

    def test_match_them_measures_more_stretches(self):
        seen = {}

        def measured(dir, src, ext, budget, more=False):
            seen["more"] = more
            return {}, {}
        with mock.patch("mp3clock.clocks", measured):
            gridedit.clocks(self.d, self.d, {"a.mp3": {}}, {}, 60.0, {}, True)
        self.assertTrue(seen["more"])

    def test_measured_against_the_usbs_own_analysis(self):
        dat = os.path.join(self.d, "USB", "ANLZ0000.DAT")
        for x in ("DAT", "EXT"):
            open(dat[:-3] + x, "wb").close()
        seen = {}

        def measured(dir, src, ext, budget):
            seen.update(ext=ext, budget=budget)
            return {}, {}
        with mock.patch("mp3clock.clocks", measured):
            gridedit.clocks(self.d, self.d, {"a.mp3": {"anlz": dat}, "c.mp3": {}}, {}, 60.0)
        self.assertEqual(seen, {"ext": {"a.mp3": dat[:-3] + "EXT", "c.mp3": ""}, "budget": 60.0})


class Option(unittest.TestCase):
    def setUp(self):
        import dj
        self.dj = dj
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_the_app_here_until_picked(self):
        with mock.patch.object(self.dj.glob, "glob", lambda p: ["x"] if "Engine" in p else []):
            self.assertEqual(self.dj.options(self.d)["mainApp"], "engine")
            self.assertIsNone(self.dj.set_options(self.d, {"cues": False}))
            with open(os.path.join(self.d, self.dj.OPTS)) as f:
                self.assertNotIn("mainApp", json.load(f))  # (not picked: still follows what's installed)
        with mock.patch.object(self.dj.glob, "glob", lambda p: ["x"] if "rekordbox" in p else []):
            self.assertEqual(self.dj.options(self.d)["mainApp"], "rekordbox")
        with mock.patch.object(self.dj.glob, "glob", lambda p: []):
            self.assertEqual(self.dj.options(self.d)["mainApp"], "rekordbox")

    def test_picked_is_kept(self):
        self.assertIsNone(self.dj.set_options(self.d, {"mainApp": "serato"}))
        self.assertIsNone(self.dj.set_options(self.d, {"cues": True}))
        self.assertEqual(self.dj.options(self.d)["mainApp"], "serato")
        self.assertTrue(self.dj.set_options(self.d, {"mainApp": "traktor"}))


if __name__ == "__main__":
    unittest.main()
