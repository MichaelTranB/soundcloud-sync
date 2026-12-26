"""When the same song's cues change in two places, end to end: the phone (offline), through the cloud, to the Mac's
waiting edit, into rekordbox, Engine DJ and the USB (its cue table and analysis files) on the next deck run.
  1. the same cue changed in two places: the latest wins, the other goes to Undo (never dropped)
  2. different cues on one song: both kept
  4. a song gone on the Mac while the phone edits it: the edit is kept and goes in once the song is back
  5. two phones on one account: the same rules (the later edit wins, whichever reaches the Mac first)
  6. clock skew: an edit is never dated later than the cloud got it (and the phone dates it by the cloud's clock)
  7. after a run every place holds the same cues (cues.drift finds none)
(3, playlists, are the Mac's own: the phone never changes them.)"""
import json, os, tempfile, time, unittest
from unittest import mock

import cloud, cues, cueedit, phone
import test_cloud
from test_phone import A, B, C, keyed, pads

REL = "song.aiff"
D = {"ms": 4000, "name": "Deck"}
KINDS = [("mac", "mac"), ("usbdb@LEXAR", "usbdb"), ("usbanlz@LEXAR", "usbanlz"), ("engine@LEXAR", "engine")]


class Clash(unittest.TestCase):
    setUp, tearDown, fake_aac, current, listing, extra, connect, run_once, answer = (
        test_cloud.Cloud.setUp, test_cloud.Cloud.tearDown, test_cloud.Cloud.fake_aac, test_cloud.Cloud.current,
        test_cloud.Cloud.listing, test_cloud.Cloud.extra, test_cloud.Cloud.connect, test_cloud.Cloud.run_once,
        test_cloud.Automatic.answer)

    # ---- the Mac's side, as cues.sync does it for one song -------------------------------------------------------
    def places(self, usb=True):
        if not hasattr(self, "lib"):
            self.lib = {name: cues.Place(name, kind, {REL: {"cues": {k: cues.project(kind, k, v, REL)
                                                                     for k, v in self.mac[REL].items()},
                                                            "time": 1.0, "times": {}}}, True)
                        for name, kind in KINDS}
            self.state = {"truth": dict(self.mac[REL])}
        return [p for name, p in self.lib.items() if usb or name == "mac"]

    def deck(self, name, key, v, t):
        """A cue changed on a deck (the USB's cue table) or in rekordbox itself, at time t."""
        p = self.lib[name]
        p.have[REL]["cues"][key] = cues.project(p.kind, key, v, REL)
        p.have[REL]["times"][key] = t

    def mac_run(self, usb=True):
        places, t = self.places(usb), self.state
        truth = t["truth"]
        bases = {p.name: dict(t.get(p.name, {})) for p in places}
        writes, hist, held = {}, [], set()
        edit = cueedit.pending(self.dir).get(REL)
        whole = edit and cues.pad_apply(REL, edit, places, truth, bases, writes, hist, held, t)
        w, _ = cues.merge(REL, places, truth, bases, hist, held, {})
        cues.lost_merged(hist, lambda rel: truth)
        for name, keys in w.items():
            writes.setdefault(name, {}).setdefault(REL, {}).update(keys)
        self.assertEqual(cues.drift(REL, places, truth, writes), [])  # 7: what each place gets is the same
        for p in places:
            for k, v in writes.get(p.name, {}).get(REL, {}).items():
                if v is None:
                    p.have[REL]["cues"].pop(k, None)
                else:
                    p.have[REL]["cues"][k] = v
            t[p.name] = dict(p.cues(REL))
        self.assertEqual(cues.drift(REL, places, truth), [])
        if whole:
            cueedit.take(self.dir, {REL: edit.get("t")})
        self.mac[REL] = {k: v for k, v in truth.items() if v}
        self.hist = hist
        return hist

    def everywhere(self, key):
        """What every place holds in one slot, as the shared cue (each place's own form taken back to it)."""
        got = {name: p.cues(REL).get(key) for name, p in self.lib.items()}
        want = {name: cues.project(p.kind, key, self.state["truth"].get(key), REL) for name, p in self.lib.items()}
        self.assertEqual(got, want)
        return self.state["truth"].get(key)

    def phone_edit(self, seq, id, t, base, mine):
        self.fake.edits.append({"seq": seq, "id": id, "f": REL, "source": "phone", "t": t,
                                "base": {"pads": base, "mem": []}, "pads": mine, "mem": []})

    def start(self):
        self.connect()
        self.run_once()
        self.mac_run()  # the USB in step first

    # ---- the rules -------------------------------------------------------------------------------------------------
    def test_a_phone_edit_made_offline_reaches_every_place_and_the_usb(self):
        self.start()
        self.phone_edit(1, "e1", time.time() - 3600, pads(A=A), pads(A=A, B=B))  # made an hour ago, no signal
        self.assertTrue(self.run_once())
        self.mac_run(usb=False)  # the Mac: rekordbox (and Serato from it) get it with the USB out
        self.assertEqual(self.lib["mac"].cues(REL)["hot:B"], cues.project("mac", "hot:B", B, REL))
        self.assertNotIn("hot:B", self.lib["usbdb@LEXAR"].cues(REL))
        self.mac_run()  # the next deck run: the USB's table, its analysis files and Engine DJ
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(A))
        self.assertEqual(cueedit.pending(self.dir), {})
        self.run_once()  # and the cloud gets the Mac's cues back, the same
        self.assertEqual(cues.clean(self.fake.songs[REL]["cues"]["hot:B"]), cues.clean(B))

    def test_the_same_cue_changed_later_on_a_deck_wins_and_the_phones_goes_to_undo(self):
        self.start()
        t = time.time() - 600
        self.phone_edit(1, "e1", t, pads(A=A), pads(A=C))  # the phone moves A, offline
        self.run_once()
        self.deck("usbdb@LEXAR", "hot:A", D, t + 60)  # a minute later, on a CDJ
        hist = self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(D))  # the latest wins everywhere
        lost = [h for h in hist if h.get("lost")]
        self.assertEqual([(h["key"], cues.clean(h["old"])) for h in lost], [("hot:A", cues.clean(C))])
        self.undo(hist)  # Undo: the phone's goes in after all, everywhere the deck's is
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(C))

    def undo(self, hist):
        cues.save(os.path.join(self.dir, "cues-history.json"), [{"time": "2026-12-17 10:00:00", "changes": hist,
                                                                  "truth": {}}])
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {REL: self.state}})

        def apply(places, usb, writes, backups, problems, is_open):
            for p in places:
                for k, v in writes.get(p.name, {}).get(REL, {}).items():
                    p.have[REL]["cues"][k] = v
            return set(writes)
        with mock.patch.object(cues, "gather", lambda *a, **k: (list(self.lib.values()), [], [])), \
                mock.patch.object(cues, "apply", apply):
            cues.undo(self.dir, "/src", "/Volumes/LEXAR")
        self.state = cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"][REL]

    def test_undo_finds_a_loop_moved_on_engine_in_every_place(self):
        loop = {"ms": 1000, "end": 1500, "name": "Intro"}  # (Engine's hot cues have no loop end: merged, rekordbox keeps it)
        self.mac[REL] = {"hot:A": loop}
        self.start()
        t = time.time() - 600
        self.phone_edit(1, "e1", t, pads(A=loop), pads(A=C))
        self.run_once()
        self.deck("engine@LEXAR", "hot:A", {"ms": 1200, "name": "Intro"}, t + 60)  # moved on the Prime 4 a minute later
        hist = self.mac_run()
        self.assertEqual(self.everywhere("hot:A"), {"ms": 1200, "end": 1500, "name": "Intro"})  # (the loop's end kept)
        self.undo(hist)
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(C))

    def test_the_same_cue_changed_later_on_the_phone_wins_and_the_decks_goes_to_undo(self):
        self.start()
        self.deck("usbdb@LEXAR", "hot:A", D, time.time() - 600)
        self.phone_edit(1, "e1", time.time() - 60, pads(A=A), pads(A=C))
        self.run_once()
        hist = self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(C))
        self.assertIn(cues.clean(cues.project("usbdb", "hot:A", D, REL)),
                      [cues.clean(h["old"]) for h in hist if h["place"] == "usbdb@LEXAR" and h["key"] == "hot:A"])

    def test_different_cues_on_one_song_are_both_kept(self):
        self.start()
        t = time.time() - 600
        self.phone_edit(1, "e1", t, pads(A=A), pads(A=A, B=B))
        self.run_once()
        self.deck("engine@LEXAR", "hot:C", C, t + 60)  # the Prime 4 sets C meanwhile
        self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))
        self.assertEqual(cues.clean(self.everywhere("hot:C")), cues.clean(C))
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(A))

    # ---- an edit waiting for rekordbox to close, and rekordbox changed meanwhile ---------------------------------
    def page_edit(self, base, want, t):
        with mock.patch.object(cueedit.time, "time", lambda: t):
            full = dict.fromkeys(["hot:" + c for c in "ABCDEFGH"])  # (the page sends all eight pads)
            cueedit.queue(self.dir, REL, {**full, **base}, {**full, **want})

    def rekordbox_closed(self):
        """The run after rekordbox closes: the edits that lost to a newer cue."""
        hist = self.mac_run()
        return {h["key"]: cues.clean(h["old"]) for h in hist if h.get("lost")}

    def test_a_cue_changed_in_rekordbox_after_the_edit_wins_and_the_edits_other_pads_go_in(self):
        self.start()
        t = time.time() - 600
        self.page_edit({"hot:A": A}, {"hot:A": C, "hot:B": B}, t)
        self.deck("mac", "hot:A", D, t + 60)
        self.assertEqual(self.rekordbox_closed(), {"hot:A": cues.clean(C)})  # (kept in the run's history for Undo)
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(D))
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))

    def test_a_cue_changed_in_rekordbox_before_the_edit_gives_way_to_it(self):
        self.start()
        t = time.time() - 600
        self.deck("mac", "hot:A", D, t - 60)
        self.page_edit({"hot:A": A}, {"hot:A": C, "hot:B": B}, t)
        self.assertEqual(self.rekordbox_closed(), {})
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(C))
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))

    def test_a_later_edit_of_another_pad_never_makes_the_first_pads_edit_look_newer(self):
        """Pad A changed on the page, then in rekordbox, then pad B on the page: rekordbox's A is still the newest A."""
        self.start()
        t = time.time() - 600
        self.page_edit({"hot:A": A}, {"hot:A": C}, t)
        self.deck("mac", "hot:A", D, t + 60)
        self.page_edit({"hot:A": C}, {"hot:A": C, "hot:B": B}, t + 120)
        self.page_edit({"hot:A": C, "hot:B": B}, {"hot:A": C, "hot:B": B, "hot:C": C}, t + 180)
        self.assertEqual(self.rekordbox_closed(), {"hot:A": cues.clean(C)})
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(D))
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))
        self.assertEqual(cues.clean(self.everywhere("hot:C")), cues.clean(C))

    def test_the_same_pad_changed_again_on_the_page_after_rekordbox_wins(self):
        self.start()
        t = time.time() - 600
        self.page_edit({"hot:A": A}, {"hot:A": C}, t)
        self.deck("mac", "hot:A", D, t + 60)
        self.page_edit({"hot:A": C}, {"hot:A": B}, t + 120)
        self.assertEqual(self.rekordbox_closed(), {})
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(B))

    def test_a_cue_taken_out_on_the_page_keeps_its_own_time_too(self):
        self.start()
        t = time.time() - 600
        self.page_edit({"hot:A": A}, {"hot:A": None}, t)
        self.deck("mac", "hot:A", D, t + 60)
        self.page_edit({"hot:A": None}, {"hot:A": None, "hot:B": B}, t + 120)
        self.rekordbox_closed()
        self.assertEqual(cues.clean(self.everywhere("hot:A")), cues.clean(D))
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))

    def test_a_song_gone_on_the_mac_keeps_the_phones_edit_until_it_is_back(self):
        self.start()
        song = self.mac.pop(REL)
        self.phone_edit(1, "e1", time.time() - 60, pads(A=A), pads(A=A, B=B))
        self.run_once()
        self.assertEqual([e["id"] for e in cloud.load(self.dir)["held"]], ["e1"])
        self.run_once()  # still gone: still kept, never dropped
        self.assertEqual([e["id"] for e in cloud.load(self.dir)["held"]], ["e1"])
        self.mac[REL] = song  # back (out of the Trash, or downloaded again)
        self.run_once()
        self.assertEqual(cloud.load(self.dir)["held"], [])
        self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(B))

    def test_two_phones_the_later_edit_wins_whichever_reaches_the_mac_first(self):
        self.start()
        t = time.time() - 600
        self.phone_edit(1, "friend", t + 60, pads(A=A), pads(A=A, B=C))  # the later one, first in
        self.phone_edit(2, "mine", t, pads(A=A), pads(A=A, B=B))         # older, from the other phone
        self.run_once()
        self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(C))
        conf = [c for x in phone._load(self.dir, phone.SYNCS, []) for c in x.get("conflicts") or []]
        self.assertEqual([(c["key"], cues.clean(c["lost"]), c["mine"]) for c in conf], [("hot:B", cues.clean(B), False)])
        # and in two goes (the other phone's edit a run later): the same
        self.phone_edit(3, "friend2", t + 120, pads(A=A, B=C), pads(A=A, B=D))
        self.run_once()
        self.phone_edit(4, "mine2", t + 90, pads(A=A, B=C), pads(A=A, B=B))
        self.run_once()
        self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(D))

    def test_a_phone_clock_running_ahead_never_beats_a_later_edit(self):
        self.start()
        self.phone_edit(1, "ahead", time.time() + 86400, pads(A=A), pads(A=A, B=B))  # its clock a day ahead
        self.run_once()
        got = phone._load(self.dir, phone.SYNCS, [])[-1]
        self.assertLessEqual(got["edit_t"], time.time())  # dated no later than it came in
        self.phone_edit(2, "real", time.time(), pads(A=A), pads(A=A, B=C))  # made after it, by the real clock
        self.run_once()
        self.mac_run()
        self.assertEqual(cues.clean(self.everywhere("hot:B")), cues.clean(C))

    def test_held_edits_never_go_to_another_account(self):
        self.start()
        self.mac.pop(REL)
        self.phone_edit(1, "e1", time.time() - 60, pads(A=A), pads(A=A, B=B))
        self.run_once()
        self.assertEqual([e["id"] for e in cloud.load(self.dir)["held"]], ["e1"])
        cloud.disconnect(self.dir)
        self.connect()  # the same account again: still kept
        self.assertEqual([e["id"] for e in cloud.load(self.dir)["held"]], ["e1"])
        cloud.disconnect(self.dir)
        self.fake.email = "someone-else@example.test"
        self.connect()
        self.assertEqual(cloud.load(self.dir)["held"], [])

    def test_a_connected_macs_address_is_never_moved_by_one_looked_up(self):
        self.connect()
        calls = []
        with mock.patch.object(cloud, "URL", "http://localhost:8787"), self.answer("https://crate.example.workers.dev", calls):
            self.assertEqual(cloud.find(self.dir), self.url)
        self.assertEqual((calls, cloud.load(self.dir)["url"]), ([], self.url))
        self.assertFalse(os.path.exists(os.path.join(self.dir, cloud.KEPT)))

    def test_drift_is_found(self):
        self.start()
        self.lib["usbanlz@LEXAR"].have[REL]["cues"]["hot:A"] = cues.project("usbanlz", "hot:A", D, REL)
        got = cues.drift(REL, list(self.lib.values()), self.state["truth"])
        self.assertEqual([(name, key) for name, key, _, _ in got], [("usbanlz@LEXAR", "hot:A")])



class EngineLoopsStartingTogether(unittest.TestCase):
    """Two of Engine's saved loops that start at the same time: engine_cues shows the last one, so a change to that
    cue (Undo, a merge) changes that very loop, never the other."""

    def test_the_loop_shown_is_the_one_changed(self):
        rate, red = 44100, b"\xff" + bytes(cues.rgb("#ff0000"))
        lp = cues.loops_build([["Short", 8.0 * rate, 12.0 * rate, 1, 1, red], ["Long", 8.0 * rate, 16.0 * rate, 1, 1, red]]
                              + [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(6)])
        shown = cues.engine_cues(b"", lp, rate)["mem:8000"]
        self.assertEqual(shown["name"], "Long")
        _, lp2, full = cues.engine_apply(b"", lp, rate, {"mem:8000": dict(shown, end=20000, name="Mine")})
        after = cues.loops_parse(lp2)
        self.assertEqual([l[0] for l in after[:2]], ["Short", "Mine"])
        self.assertEqual(after[0][2], 12.0 * rate)

    def test_taking_off_the_loop_shown_leaves_the_other(self):
        """Undo of a deletion that lost to a newer deck loop takes that loop off: the other loop starting at the
        same time was never part of it and stays (Codex)."""
        rate, red = 44100, b"\xff" + bytes(cues.rgb("#ff0000"))
        lp = cues.loops_build([["Short", 8.0 * rate, 12.0 * rate, 1, 1, red], ["Long", 8.0 * rate, 16.0 * rate, 1, 1, red]]
                              + [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(6)])
        _, lp2, _ = cues.engine_apply(b"", lp, rate, {"mem:8000": None})
        self.assertEqual([l[0] for l in cues.loops_parse(lp2) if l[3] and l[4]], ["Short"])
        self.assertEqual(cues.engine_cues(b"", lp2, rate)["mem:8000"]["name"], "Short")


class UndoApart(unittest.TestCase):
    """Undo of an edit that lost to a newer one also reaches Engine's cues kept apart for an MP3 (its start there
    not measured): those are on Engine's own clock, where The Crate puts its cues by the song's lead."""
    REL, LEAD = "song.mp3", 0.05  # (rekordbox starts it 50 ms after ffmpeg: Engine's clock is 40 ms behind)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        cues.save(os.path.join(self.dir, "smart-cues.json"), {"songs": {self.REL: {"points": [], "lead": self.LEAD}}})

    def tearDown(self):
        self.tmp.cleanup()

    def run_undo(self, engine_has, writable=True, key="hot:A", new=None, old=None, at=None):
        new = new or {"ms": 8000, "name": "Deck"}  # (the newer one won; yours lost)
        old = old or {"ms": 4000, "name": "Mine"}
        mac = cues.Place("mac", "mac", {self.REL: {"cues": {key: dict(new)}, "time": 1.0}}, True)
        eng = cues.Place("engine@LEXAR", "engine", {}, writable)
        eng.mp3 = {self.REL: {"cues": {at or key: engine_has}, "time": 1.0}}
        cues.save(os.path.join(self.dir, "cues-history.json"), [{"time": "2026-12-17 10:00:00", "truth": {},
            "changes": [{"rel": self.REL, "key": key, "place": "page", "old": old, "new": new, "lost": True}]}])
        cues.save(os.path.join(self.dir, "cues-state.json"), {"tracks": {self.REL: {"truth": {key: new}}}})

        def apply(places, usb, writes, backups, problems, is_open):
            for p in places:
                for k, v in writes.get(p.name, {}).get(self.REL, {}).items():
                    (p.mp3[self.REL] if p.cues(self.REL) is None else p.have[self.REL])["cues"][k] = v
            return set(writes)
        with mock.patch.object(cues, "gather", lambda *a, **k: ([mac, eng], [], [])), \
                mock.patch.object(cues, "apply", apply):
            line = cues.undo(self.dir, "/src", os.path.join(self.dir, "LEXAR"))  # (a temp stick, never /Volumes)
        return mac, eng, line

    def test_undo_finds_a_memory_loop_by_its_time_on_engines_clock(self):
        """A saved loop there is known by its start on Engine's clock (mem:7960 for 8000 with a 50 ms lead)."""
        new, old = {"ms": 8000, "end": 12000, "name": "Deck"}, {"ms": 8000, "end": 16000, "name": "Mine"}
        mac, eng, line = self.run_undo({"ms": 7960, "end": 11960, "name": "Deck"}, key="mem:8000", new=new, old=old,
                                       at="mem:7960")
        self.assertEqual(eng.mp3[self.REL]["cues"]["mem:7960"], {"ms": 7960, "end": 15960, "name": "Mine"})

    def test_undo_never_moves_a_loop_onto_another_with_no_lead(self):
        """No lead (both clocks the same) and a loop that moved under its old key: Undo would put it in at another
        start, over whatever loop sits there, so it leaves Engine's loops as they are."""
        cues.save(os.path.join(self.dir, "smart-cues.json"), {"songs": {self.REL: {"points": [], "lead": 0}}})
        new, old = {"ms": 8000, "end": 12000, "name": "Deck"}, {"ms": 8100, "end": 12100, "name": "Mine"}
        mac, eng, line = self.run_undo(dict(new), key="mem:8000", new=new, old=old)
        self.assertEqual(eng.mp3[self.REL]["cues"], {"mem:8000": new})

    def test_undo_goes_by_the_lead_the_cue_was_placed_by_not_the_grids(self):
        """A song whose smart cues hold no lead: The Crate placed its Engine cues by none (smart_place), so Undo
        looks there too, even when the beat grid has a lead of its own."""
        cues.save(os.path.join(self.dir, "smart-cues.json"), {"songs": {self.REL: {"points": []}}})
        cues.save(os.path.join(self.dir, "dj-tempo.json"), {self.REL: {"grid": {"lead": 0.05}}})
        mac, eng, line = self.run_undo({"ms": 8000, "name": "Deck"})  # (placed with no lead: 8000 on Engine)
        self.assertEqual(eng.mp3[self.REL]["cues"]["hot:A"]["ms"], 4000)

    def test_undo_puts_the_lost_edit_on_engines_mp3_cues_kept_apart(self):
        mac, eng, line = self.run_undo({"ms": 7960, "name": "Deck"})  # the newer one, on Engine's clock
        self.assertEqual(mac.cues(self.REL)["hot:A"], {"ms": 4000, "name": "Mine"})
        self.assertEqual(eng.mp3[self.REL]["cues"]["hot:A"], {"ms": 3960, "name": "Mine"})  # yours, on its clock
        self.assertTrue(cues.load(os.path.join(self.dir, "cues-history.json"), [])[-1].get("undone"))
        self.assertTrue(line.startswith("2 cues put back"))

    def test_a_cue_set_since_on_engines_mp3_stays(self):
        mac, eng, line = self.run_undo({"ms": 1000, "name": "Later"})  # not the newer one: set there since
        self.assertEqual(eng.mp3[self.REL]["cues"]["hot:A"], {"ms": 1000, "name": "Later"})
        self.assertEqual(mac.cues(self.REL)["hot:A"], {"ms": 4000, "name": "Mine"})

    def test_a_newer_cue_before_engines_start_never_takes_your_cue_at_0(self):
        """The newer one at 20 ms is before Engine's start (-20 ms there): The Crate never put it there, so Engine's
        own cue at 0 of that name is yours, and stays (Codex)."""
        mine = {"ms": 0, "name": "Deck"}
        mac, eng, line = self.run_undo(dict(mine), new={"ms": 20, "name": "Deck"})
        self.assertEqual(eng.mp3[self.REL]["cues"]["hot:A"], mine)
        self.assertEqual(mac.cues(self.REL)["hot:A"], {"ms": 4000, "name": "Mine"})

    def test_engine_not_writable_waits(self):
        mac, eng, line = self.run_undo({"ms": 7960, "name": "Deck"}, writable=False)
        self.assertEqual(eng.mp3[self.REL]["cues"]["hot:A"], {"ms": 7960, "name": "Deck"})
        self.assertIn("wait until their library can be written", line)
        self.assertFalse(cues.load(os.path.join(self.dir, "cues-history.json"), [])[-1].get("undone"))

if __name__ == "__main__":
    unittest.main()
