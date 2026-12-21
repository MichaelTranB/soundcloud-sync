"""Engine and rekordbox show the same song the same way (Michael, Dec 20: "everything needs to be synced properly
across all platforms"): the right artist and title, all 8 pads filled where the song has the parts, and drops read
from the whole sound. Run with the private Python (it has mutagen):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_engine_sync

Made-up sounds, records and WAVs in temp folders: nothing of yours is read or written."""
import os, shutil, tempfile, unittest, wave

import numpy as np

import cues, cuescore, naming, rownames, smartcues, smartedit, test_cue_redo
from test_smartcues import Fake


def sound(spans, n=96):
    """A made-up song's bars F (loudness, bass, highs, kick in dB): spans [(from bar, loud, bass, high)]."""
    F = np.full((n, 4), -30.0)
    for a, lo, ba, hi in spans:
        F[a:, 0], F[a:, 1], F[a:, 2], F[a:, 3] = lo, ba, hi, ba
    return F


class Drops(unittest.TestCase):
    """smartcues: a drop is the whole sound up, not the bass alone (_lit); a fake-out's full drop is its Drop Hit
    (_lifts); a long drop's switch-up fills a free pad (_switch)."""

    def test_bass_under_a_thin_top_is_no_drop(self):
        F = sound([(0, -20, -20, -30), (36, -9, -2, -16), (44, -3, -2, -6)])  # ("Name Drop": bass in from 37)
        lit = smartcues._lit(F)
        self.assertFalse(lit(36))
        self.assertTrue(lit(44))

    def test_a_fake_out_keeps_its_full_drop_as_a_hit(self):
        F = sound([(0, -20, -20, -30), (44, -6, -2, -6), (48, -3, -2, -5)])  # (4 bars of hits, then the drop)
        ltop = float(np.percentile(F[:, 0], 85))
        self.assertEqual(smartcues._lifts(F, 44, ltop), 4)
        whole = sound([(0, -20, -20, -30), (44, -3, -2, -5)])
        self.assertIsNone(smartcues._lifts(whole, 44, float(np.percentile(whole[:, 0], 85))))

    def test_a_long_drop_gets_its_switch_up(self):
        F = sound([(0, -20, -20, -30), (16, -3, -2, -5), (32, -3, -6, -2)])
        run = [{"L": float(L)} for L in (16, 24, 32, 40, 48)]
        self.assertEqual(smartcues._switch(F, run), 32.0)
        self.assertIsNone(smartcues._switch(F, run[:3]))  # (24 bars: no room for one)
        flat = sound([(0, -20, -20, -30), (16, -3, -2, -5)])
        self.assertIsNone(smartcues._switch(flat, run))  # (nothing changes: no cue made up)


class Fill(unittest.TestCase):
    """smartedit.backfill: the parts a song had worked out but never put on its deck go in its empty pads, once,
    only where none of its cues are yours."""

    def rec(self, **kw):
        return {"points": [{"id": str(i), "label": f"P{i}", "s": 10.0 * i} for i in range(8)], "done": 1,
                "put": ["0", "1", "2", "3"], **kw}

    def test_waiting_points_fill_empty_pads_once(self):
        s = self.rec()
        self.assertTrue(smartedit.backfill(s))
        self.assertEqual(s["fill"], ["4", "5", "6", "7"])
        s.pop("fill")
        self.assertFalse(smartedit.backfill(s))  # (once)
        self.assertNotIn("fill", s)

    def test_never_where_yours_or_cut(self):
        for kw in ({"cut": 1}, {"off": 1}, {"again": "mine"}):
            s = self.rec(**kw)
            smartedit.backfill(s)
            self.assertNotIn("fill", s, kw)
            self.assertNotIn("wf", s, kw)  # (its record as it is)
        s = self.rec()
        s["points"][1].update({"you": 1, "was": [[5.0, "P1"]], "s": 12.0})  # (one you moved)
        smartedit.backfill(s)
        self.assertNotIn("fill", s)

    def test_not_on_a_song_never_cued(self):
        s = self.rec(done=0)
        self.assertFalse(smartedit.backfill(s))


class Twins(unittest.TestCase):
    """cues.smart_twins: The Crate's cues on a song's other copy (the .flac of an .mp3) are its own, never yours."""

    def test_twins_by_name(self):
        songs = {"A/Name Drop.mp3": {"points": [1]}, "B/Name Drop.flac": {"points": [2]}, "Other.mp3": {"points": [3]}}
        tw = cues.smart_twins(songs)
        self.assertEqual(tw["A/Name Drop.mp3"], [songs["B/Name Drop.flac"]])
        self.assertNotIn("Other.mp3", tw)


class Swaps(unittest.TestCase):
    """naming.swap_right: a swap of artist and title only when the sound or a version in brackets says so; never
    on a catalogue's word."""

    def test_the_cases_from_his_library(self):
        r = naming.swap_right
        # (wrong swaps The Crate made: put back)
        self.assertFalse(r({"artist": "Weekend", "title": "Mac Miller (GRiZ flip)"},
                           {"artist": "Mac Miller (GRiZ flip)", "title": "Weekend"}))
        self.assertFalse(r({"artist": "Show Out", "title": "Show Out (GRiZ flip)"},
                           {"artist": "Show Out (GRiZ flip)", "title": "Show Out"}))
        # (right ones: a version on the details' artist)
        self.assertTrue(r({"artist": "Nevada (Remix)", "title": "Vicetone"}, {"artist": "Vicetone", "title": "Nevada (Remix)"}))
        # (the sound says)
        self.assertTrue(r({"artist": "Glitter", "title": "Tyler"}, {"artist": "Tyler", "title": "Glitter"},
                          heard=[("Tyler", "Glitter")]))
        self.assertFalse(r({"artist": "Tyler", "title": "Glitter"}, {"artist": "Glitter", "title": "Tyler"},
                           heard=[("Tyler", "Glitter")]))
        self.assertIsNone(r({"artist": "Light Up", "title": "Kai"}, {"artist": "Kai", "title": "Light Up"}))  # (asks)

    def test_recheck_puts_back_a_wrong_swap(self):
        d, src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(shutil.rmtree, src, True)
        rel = "GRiZ - Weekend.wav"
        with wave.open(os.path.join(src, rel), "wb") as w:
            w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
            w.writeframes(b"\0" * 44100 * 2)
        naming._set(os.path.join(src, rel), {"artist": "Mac Miller (GRiZ flip)", "title": "Weekend"})
        rec = naming.load(d)
        rec["fixed"][rel] = {"artist": ["Weekend", "Mac Miller (GRiZ flip)"],
                             "title": ["Mac Miller (GRiZ flip)", "Weekend"], "at": 0}
        naming.save(d, rec)
        self.assertEqual(naming.recheck(d, src, {rel: {}}), 1)
        tags = naming._tags(naming.details._open(os.path.join(src, rel)))[1]
        self.assertEqual((tags.get("artist"), tags.get("title")), ("Weekend", "Mac Miller (GRiZ flip)"))
        self.assertEqual(naming.recheck(d, src, {rel: {}}), 0)  # (once)

    def test_recheck_passes_a_file_that_is_gone(self):
        d, src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(shutil.rmtree, src, True)
        rec = naming.load(d)
        for rel in ("gone.wav", "unlisted.wav"):
            rec["fixed"][rel] = {"artist": ["Weekend", "Mac Miller (GRiZ flip)"],
                                 "title": ["Mac Miller (GRiZ flip)", "Weekend"], "at": 0}
        naming.save(d, rec)
        self.assertEqual(naming.recheck(d, src, {"gone.wav": {}}), 0)  # (no error: the names job goes on)
        self.assertEqual(set(naming.load(d)["fixed"]), {"gone.wav", "unlisted.wav"})


class Rows(unittest.TestCase):
    """rownames: a row still showing the file's own name was never typed (it follows the song); a name typed in
    one library is the song's name in the others too."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_the_file_name_is_not_yours(self):
        rel = "Mac Miller - Snooze.mp3"
        s = {"rel": rel, "artist": "AG, Mac Miller", "title": "Snooze (AG Flip)"}
        shown = {"rekordbox": {rel: ["Mac Miller", "Snooze"]}}
        todo = rownames.plan(self.d, [s], shown)
        self.assertEqual(set(todo["rekordbox"][rel]["follow"]), {"artist", "title"})
        self.assertFalse(rownames.load(self.d)["hand"].get("rekordbox", {}).get(rel))

    def test_a_name_you_typed_stays_even_if_it_is_the_file_name(self):
        rel = "Mac Miller - Snooze.mp3"
        s = {"rel": rel, "artist": "AG, Mac Miller", "title": "Snooze (AG Flip)"}
        rec = rownames.load(self.d)
        rec["hand"]["rekordbox"] = {rel: {"artist": "Mac Miller", "title": "Snooze"}}  # (typed before)
        rownames.save(self.d, rec)
        shown = {"rekordbox": {rel: ["Mac Miller", "Snooze"]}, "engine@X": {rel: ["Mac Miller", "Snooze"]}}
        todo = rownames.plan(self.d, [s], shown)
        self.assertEqual(rownames.load(self.d)["hand"]["rekordbox"][rel], {"artist": "Mac Miller", "title": "Snooze"})
        self.assertEqual(sorted(todo["rekordbox"][rel]["hand"]), ["artist", "title"])
        self.assertFalse(todo["rekordbox"][rel]["follow"])

    def test_a_name_typed_now_stays_even_if_it_is_the_file_name(self):
        rel = "Mac Miller - Snooze.mp3"
        s = {"rel": rel, "artist": "AG, Mac Miller", "title": "Snooze (AG Flip)"}
        rownames.remember(self.d, {"rekordbox": {rel: ["AG, Mac Miller", "Snooze (AG Flip)"]}})  # (The Crate wrote it)
        shown = {"rekordbox": {rel: ["Mac Miller", "Snooze"]}}  # (then you typed the file's own name over it)
        todo = rownames.plan(self.d, [s], shown)
        self.assertEqual(sorted(todo["rekordbox"][rel]["hand"]), ["artist", "title"])
        self.assertFalse(todo["rekordbox"][rel]["follow"])
        self.assertEqual(rownames.load(self.d)["hand"]["rekordbox"][rel], {"artist": "Mac Miller", "title": "Snooze"})

    def test_an_empty_row_is_never_typed_or_carried(self):
        rel = "Kai - Light Up.mp3"
        s = {"rel": rel, "artist": "Kai", "title": "Light Up (VIP)"}
        rownames.remember(self.d, {"engine@X": {rel: ["Kai", "Light Up (VIP)"]}})
        shown = {"engine@X": {rel: ["", ""]}, "rekordbox": {rel: ["Kai", "Light Up (VIP)"]}}
        todo = rownames.plan(self.d, [s], shown)
        self.assertFalse(rownames.load(self.d)["hand"].get("engine@X", {}).get(rel))
        self.assertNotIn("to", (todo.get("rekordbox") or {}).get(rel) or {})
        rec = rownames.load(self.d)  # (one stored empty before: never carried either)
        rec["hand"] = {"engine@X": {rel: {"artist": "", "title": ""}}}
        rownames.save(self.d, rec)
        todo = rownames.plan(self.d, [s], {"engine@X": {rel: ["", ""]}, "rekordbox": {rel: ["Kai", "Light Up (VIP)"]}})
        self.assertNotIn("to", (todo.get("rekordbox") or {}).get(rel) or {})

    def carried(self, at):
        rel = "Kai - Light Up.mp3"
        s = {"rel": rel, "artist": "Kai", "title": "Light Up"}
        rec = rownames.load(self.d)
        rec["hand"] = {"rekordbox": {rel: {"title": "Light Up (VIP)"}}, "engine@X": {rel: {"title": "Light Up VIP"}}}
        rec["at"] = at(rel)
        rownames.save(self.d, rec)
        shown = {"rekordbox": {rel: ["Kai", "Light Up (VIP)"]}, "engine@X": {rel: ["Kai", "Light Up VIP"]},
                 "rekordbox-usb@X": {rel: ["Kai", "Light Up"]}}
        todo = rownames.plan(self.d, [s], shown)
        row = {x["rel"]: x for x in rownames.ahead([s], todo.get("rekordbox-usb@X"))}[rel]
        self.assertEqual(rownames.load(self.d)["hand"]["engine@X"][rel], {"title": "Light Up VIP"})  # (both kept)
        return row["title"]

    def test_two_typed_names_the_newest_wins(self):
        self.assertEqual(self.carried(lambda rel: {"rekordbox": {rel: {"title": 100}},
                                                   "engine@X": {rel: {"title": 200}}}), "Light Up VIP")
        self.assertEqual(self.carried(lambda rel: {"rekordbox": {rel: {"title": 300}},
                                                   "engine@X": {rel: {"title": 200}}}), "Light Up (VIP)")

    def test_two_typed_names_times_unknown_or_the_same_rekordbox_wins(self):
        self.assertEqual(self.carried(lambda rel: {}), "Light Up (VIP)")
        self.assertEqual(self.carried(lambda rel: {"rekordbox": {rel: {"title": 200}},
                                                   "engine@X": {rel: {"title": 200}}}), "Light Up (VIP)")

    def test_a_typed_name_goes_to_every_library(self):
        rel = "TR3NVHN - the pump.mp3"
        s = {"rel": rel, "artist": "Mart & Under Sanctions, TR3NVHN", "title": "Pump up the Volume"}
        shown = {"rekordbox": {rel: ["Torro Torro", "The Pump (feat. Long Jawns)"]},
                 "engine@X": {rel: ["Mart & Under Sanctions, TR3NVHN", "Pump up the Volume"]}}
        rownames.plan(self.d, [s], shown)  # (first look: what rekordbox shows was typed there)
        todo = rownames.plan(self.d, [s], shown)
        row = {x["rel"]: x for x in rownames.ahead([s], todo.get("engine@X"))}[rel]
        self.assertEqual((row["artist"], row["title"]), ("Torro Torro", "The Pump (feat. Long Jawns)"))
        rb = {x["rel"]: x for x in rownames.ahead([s], todo.get("rekordbox"))}[rel]
        self.assertIn("artist", rb.get("hand") or [])  # (still yours there: left as you typed it)


class Score(unittest.TestCase):
    """cuescore: each detector scored on your cues, with a confidence; the ones not built yet say so."""

    def test_detectors_and_lengths(self):
        cuescore.use()
        self.assertIsNone(cuescore.score([], "vocals"))
        self.assertEqual(cuescore.lengths([(0, "Build-up"), (8, "Drop"), (10, "Hit"), (24, "Breakdown")]),
                         [("Build-up", 0, 8), ("Drop", 8, 16)])
        song = {"F": sound([(0, -20, -20, -30), (16, -3, -2, -5)]), "parts": [(16, "Drop")]}
        self.assertGreaterEqual(cuescore.conf_drop(song, 16), 0.9)
        self.assertLess(cuescore.conf_drop(song, 40), cuescore.UNSURE)


class UsbAway(unittest.TestCase):
    """A song's waiting parts (its "fill") go on no pad while the USB is away: cues of yours only there can't be
    seen yet (cues.sync, the same wait as smart_start's)."""
    setUp, tearDown = test_cue_redo.Redo.setUp, test_cue_redo.Redo.tearDown
    sync, placed, by_name = test_cue_redo.Redo.sync, test_cue_redo.Redo.placed, test_cue_redo.Redo.by_name

    def waiting(self):
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        song["points"].append({"id": "9", "s": test_cue_redo.at(65), "label": "Outro"})
        song["fill"] = ["9"]
        smartcues.save(self.dir, data)

    def test_the_fill_waits_for_the_usb(self):
        self.rels = ["pure.mp3"]
        mac, usb = self.placed()
        self.waiting()
        self.sync([mac])  # (only rekordbox on this Mac: the USB away)
        self.assertNotIn("Outro", " ".join(self.by_name(mac, "pure.mp3")))
        self.sync([mac, usb])
        self.assertIn("Outro", " ".join(self.by_name(mac, "pure.mp3")))


if __name__ == "__main__":
    unittest.main()
