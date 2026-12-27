"""Put them back (cuemend.py): the cues a deck import changed by mistake (Dec 21, 16:20: a Prime 4's save of the
same cues taken for edits) go back as they were, for any library and any such run:
  1. a deck's re-save (its rounding, or its MP3's start the way the song's other cues moved; its own colours) goes
     back to the cue as it was
  2. a cue the deck really added stays, and so does any other move made there, a fine-tune too (yours)
  3. an older copy, or one library's time with another's name, goes back to yours ("as you set it on <date>");
     a Cue Editor edit that lost that run wins, a cue you took out there comes off every library
  4. a cue changed since, a song worked out again since, a Cue Editor save on its way: left as they are
  5. only with rekordbox and Engine DJ closed and the USB in, the list he looked over (less the songs he left out);
     a backup first; one Undo takes back exactly what it put back, where still as it left it
  6. the alert: under way, done (till its X or its Undo), the X on the alert itself
  7. moved together by the deck: a deck's save that moved every cue on a song by one sample count, its grid as it
     was (a Prime 4's, Dec 21 04:45), goes back to the copy The Crate kept before it (or, that copy pruned, to the
     run's own record of it), only when he ticks it, and stays proved once both are pruned; a fine-tune of a cue or
     two, a grid moved, a cue set since: never
  8. set by him on a deck: a song with a cue moved there by hand beside a re-save, listed apart, unticked
  9. a cue on a beat of its song's grid now is never moved off it, whatever the run did; only its colour or name goes
     back (but for 10: that cue's name says another bar)
  10. one library's time under this Mac's name goes back whole where that run's own record proves the mix: Engine and
     the rekordbox USB both held the time under another name just before it, this Mac the name at its old time. Beside
     a cue set on a deck too. A move or a new name by hand, before, in or after that run: never
Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cue_mend

Libraries are in memory (test_smartcues.Fake) and temp folders: nothing of yours is read or written."""
import json, os, sqlite3, struct, tempfile, unittest
from unittest import mock

import beats, cues, cuemend, smartcues
from test_smartcues import Fake, fake_apply

RUN = "2026-12-21 16:20:04"
MAC, DECK, ENGINE = "mac", "usbdb@LEXAR", "engine@LEXAR"
YELLOW, RED, DECK_RED, PURPLE, DECK_PURPLE = "#f4d338", "#e62828", "#ea4b4b", "#b432ff", "#c45fff"


class Mend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.src, self.usb = os.path.join(self.dir, "lib"), os.path.join(self.dir, "LEXAR")
        os.makedirs(self.src)
        os.makedirs(self.usb)
        self.rels = ["bones.mp3", "ygm.mp3", "moved.mp3", "later.mp3", "dbi.mp3", "pp.mp3", "two.mp3", "lamp.mp3",
                     "kite.m4a", "reed.flac"]
        for r in self.rels:
            open(os.path.join(self.src, r), "wb").close()
        with open(os.path.join(self.dir, "mp3-clock.json"), "w") as f:  # (where a deck starts each MP3 later)
            json.dump({r: {"off": 0.051 if r.endswith(".mp3") else 0.023} for r in self.rels if r != "reed.flac"}, f)
        self.mac = Fake(MAC, "mac", {r: {} for r in self.rels})
        self.mac.file = os.path.join(self.dir, "master.db")
        self.deck = Fake(DECK, "usbdb", {r: {} for r in self.rels})
        self.eng = Fake(ENGINE, "engine", {r: {} for r in self.rels})
        self.places = [self.mac, self.deck]  # (rule 10's tests add the USB's Engine library)
        self.old = cues.gather, cues.apply
        cues.apply = fake_apply
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (list(self.places), [], [])
        cuemend._memo.clear()

    def tearDown(self):
        cues.gather, cues.apply = self.old
        cuemend._memo.clear()
        self.tmp.cleanup()

    def path(self, f):
        return os.path.join(self.dir, f)

    def put(self, place, rel, truth):
        place.have[rel]["cues"] = {k: cues.project(place.kind, k, v, rel) for k, v in truth.items()}

    def seed(self, before):
        """Each song's cues as you set them, in both libraries and the shared cues."""
        if not os.path.exists(self.path("cues-state.json")):  # (names with bars in them and no record: lost, yourwork)
            cues.save(self.path("cues-state.json"), {"tracks": {}})
        for rel, truth in before.items():
            for p in self.places:
                self.put(p, rel, truth)
        cues.sync(self.dir, self.src, self.usb, rels=list(before), is_open=lambda: False, keep=True)
        runs = cues.load(self.path("cues-history.json"), [])
        for r in runs:  # (set before the import)
            r["time"] = "2026-12-19 10:00:00"
        cues.save(self.path("cues-history.json"), runs)
        for rel, truth in before.items():
            self.assertEqual(cues.load(self.path("cues-state.json"), {})["tracks"][rel]["truth"], truth)

    def hurt(self, after, lost=(), more=(), time=RUN):
        """The deck import of Dec 21 as cues.py did it before PR 263: every library and the shared cues as after,
        the run in the history with each library's cues before and after (lost: Cue Editor edits that lost)."""
        state = cues.load(self.path("cues-state.json"), {"tracks": {}})
        before = {r: json.loads(json.dumps(state["tracks"][r]["truth"])) for r in after}
        changes = []
        for rel, truth in after.items():
            for p in self.places:
                had = dict(p.have[rel]["cues"])
                self.put(p, rel, truth)
                for k in sorted(set(had) | set(p.have[rel]["cues"])):
                    if had.get(k) != p.have[rel]["cues"].get(k):
                        changes.append({"rel": rel, "key": k, "place": p.name, "old": had.get(k),
                                        "new": p.have[rel]["cues"].get(k)})
                state["tracks"][rel][p.name] = dict(p.have[rel]["cues"])
            state["tracks"][rel]["truth"] = json.loads(json.dumps(truth))
        changes += [{"rel": r, "key": k, "place": "page", "old": old, "new": after[r].get(k), "lost": True}
                    for r, k, old in lost]
        cues.save(self.path("cues-state.json"), state)
        runs = cues.load(self.path("cues-history.json"), [])
        runs += list(more) + [{"time": time, "usb": "LEXAR", "changes": changes,
                               "truth": before}]
        cues.save(self.path("cues-history.json"), runs)

    def bones(self):
        """Bones: A 1.1Bars at 62 ms with no colour, B and its Outro; the deck saved them 51 ms later in its own
        yellow, red and purple, and added a D of its own (the deck really had it)."""
        before = {"hot:A": {"ms": 62, "name": "1.1Bars"},
                  "hot:B": {"ms": 33165, "name": "Drop 1 (21.1)", "color": RED},
                  "hot:C": {"ms": 125855, "name": "Outro (77.1)", "color": PURPLE}}
        after = {"hot:A": {"ms": 113, "name": "1.1Bars", "color": YELLOW},
                 "hot:B": {"ms": 33216, "name": "Drop 1 (21.1)", "color": DECK_RED},
                 "hot:C": {"ms": 125906, "name": "Outro (77.1)", "color": DECK_PURPLE},
                 "hot:D": {"ms": 150000, "name": "my deck cue", "color": RED}}
        return before, after

    def mend(self, **kw):
        kw = {"smart": False, "keep": True, "is_open": lambda: False, "deck_open": lambda: False,
              "backups": self.path("bk"), **kw}
        return cuemend.mend(self.dir, self.src, kw.pop("usb", self.usb), **kw)

    def truth(self, rel):
        return cues.load(self.path("cues-state.json"), {})["tracks"][rel]["truth"]

    def held(self, place, rel):
        return {k: (v["ms"], v.get("name"), v.get("color")) for k, v in place.cues(rel).items() if v}

    # ---- 1, 2: what it puts back, and what stays ----

    def test_a_decks_resave_goes_back_as_it_was(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["run"], p["date"], p["n"]), (RUN, "Dec 21", 1))
        song = p["songs"][0]
        self.assertEqual(song["fix"], before)  # (A at 62 with no colour, the Outro purple again)
        self.assertNotIn("hot:D", song["fix"])  # (the deck's own D stays)
        self.assertEqual({b["key"]: b["kind"] for b in song["back"]}, {k: "shift" for k in before})
        self.assertEqual(next(b for b in song["back"] if b["key"] == "hot:A")["what"], "51 ms earlier, no colour")
        self.assertEqual(song["yours"], "")

        said, ok = self.mend()
        self.assertTrue(ok, said)
        self.assertEqual(said, "Cues put back on 1 song")
        want = {**before, "hot:D": after["hot:D"]}
        self.assertEqual(self.truth("bones.mp3"), want)
        for p in (self.mac, self.deck):
            self.assertEqual(p.cues("bones.mp3"), {k: cues.project(p.kind, k, v, "bones.mp3") for k, v in want.items()})
        self.assertIsNone(cuemend.plan(self.dir, smart=False))  # (nothing left: the alert goes)

    def test_a_song_the_deck_only_moved_stays_yours(self):
        before = {"hot:B": {"ms": 30000, "name": "Drop", "color": RED}}
        after = {"hot:B": {"ms": 45000, "name": "Drop", "color": RED}}  # (moved on the Prime 4: a new spot)
        self.seed({"moved.mp3": before})
        self.hurt({"moved.mp3": after})
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    def test_a_nameless_copy_at_a_spot_the_cue_had_goes_back(self):
        """Bones with F: Build-up 1 moved from 29269 to 15447 on the Mac (Dec 20); the deck brought back a nameless
        copy in its orange at the old 29269 over the named F: a copy, it goes back."""
        before, after = self.bones()
        f, old = {"ms": 15447, "name": "Build-up 1", "color": RED}, {"ms": 29269, "name": "Build-up 1", "color": RED}
        self.seed({"bones.mp3": {**before, "hot:F": f}})
        set_on = {"time": "2026-12-20 00:26:17", "usb": "", "truth": {}, "changes": [
            {"rel": "bones.mp3", "key": "hot:F", "place": MAC, "old": old, "new": f}]}
        self.hurt({"bones.mp3": {**after, "hot:F": {"ms": 29269, "color": "#ef8130"}}}, more=[set_on])
        p = cuemend.plan(self.dir, smart=False)
        song = p["songs"][0]
        self.assertEqual((song["fix"]["hot:F"], p["his"]), (f, []))
        self.assertEqual(next(b for b in song["back"] if b["key"] == "hot:F")["what"], "as you set it")

    def test_beside_the_damage_a_cue_set_on_the_deck_makes_the_song_his(self):
        """You Got Me (Dec 21): beside cues a deck re-saved, E moved on the deck to a new spot and F set nameless at a
        spot it never had over a named F, by hand on the Prime 4: the whole song is his, listed apart and unticked."""
        before, after = self.bones()
        e, f = {"ms": 80000, "name": "Build-up 2 (49.1)", "color": RED}, {"ms": 15447, "name": "Build-up 1", "color": RED}
        self.seed({"bones.mp3": {**before, "hot:E": e, "hot:F": f}})
        self.hurt({"bones.mp3": {**after, "hot:E": {**e, "ms": 96000}, "hot:F": {"ms": 29269, "color": "#ef8130"}}})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["n"], p["songs"], p["deck"]), (1, [], []))
        song = p["his"][0]
        self.assertEqual(song["fix"], before)  # (only what the deck re-saved, if he ticks it)
        self.assertEqual({b["key"]: b["kind"] for b in song["back"] if b["kind"] == "kept"}, {"hot:E": "kept", "hot:F": "kept"})

    def test_a_fine_tune_on_the_deck_in_its_own_colour_stays_yours(self):
        """A move no MP3 start explains (30 ms later, 14 ms earlier like Bass Down Low's A), however small and in a
        deck's colour: his, never put back."""
        b, a = {"ms": 30000, "name": "Drop", "color": RED}, {"ms": 39, "name": "1.1Bars"}
        self.seed({"moved.mp3": {"hot:B": b}, "later.mp3": {"hot:A": a}})
        self.hurt({"moved.mp3": {"hot:B": {**b, "ms": 30030, "color": DECK_RED}},
                   "later.mp3": {"hot:A": {**a, "ms": 25, "color": YELLOW}}})
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    def his_song(self):
        """Bones re-saved 51 ms later (its MP3's start), and his E moved 30 ms on the deck the same run."""
        before, after = self.bones()
        e = {"ms": 70000, "name": "Build", "color": RED}
        self.seed({"bones.mp3": {**before, "hot:E": e}})
        now = {**after, "hot:E": {**e, "ms": 70030, "color": DECK_RED}}
        self.hurt({"bones.mp3": now})
        return before, now

    def test_beside_a_resave_a_fine_tune_makes_the_song_his_and_unticked_it_stays(self):
        before, now = self.his_song()
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["n"], p["songs"], p["deck"]), (1, [], []))
        song = p["his"][0]
        self.assertEqual((song["rel"], song["fix"]), ("bones.mp3", before))
        self.assertEqual({b["key"]: b["kind"] for b in song["back"]}["hot:E"], "kept")
        self.assertTrue(song["yours"])
        self.assertNotEqual(cuemend.digest(p), cuemend.digest({**p, "his": []}))
        self.assertEqual(self.mend(h=cuemend.digest(p)), ("Nothing to put back.", False))
        self.assertEqual(self.truth("bones.mp3"), now)  # (as he left it, and not offered again for that run)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_ticked_its_resaved_cues_go_back_and_his_stays(self):
        before, now = self.his_song()
        self.assertEqual(self.mend(take=["bones.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("bones.mp3"), {**now, **before})  # (A to C back; the deck's D and his E stay)

    def ygm(self, resaved=True):
        """You Got Me (Dec 21): an older A, an older F's time under his F's name, his Cue Editor take-out of G that
        lost, B set by hand on the deck at a new spot, and (resaved) C saved 51 ms later (its MP3's start)."""
        mine = {"hot:A": {"ms": 18, "name": "1.1Bars", "color": "#28e214"},
                "hot:B": {"ms": 15447, "name": "Build-up 1 (10.1)", "color": RED},
                "hot:C": {"ms": 29161, "name": "Drop 1 (18.1)", "color": RED},
                "hot:F": {"ms": 97732, "name": "Drop 2 (58.1)", "color": RED},
                "hot:G": {"ms": 96241, "name": "Drop 2 (57.1)", "color": RED}}
        was_a, was_f = {"ms": 240, "name": "1.1Bars"}, {"ms": 58100, "name": "Drop 2 (35.1)", "color": RED}
        self.seed({"ygm.mp3": mine})
        set_on = {"time": "2026-12-20 00:26:17", "usb": "", "truth": {}, "changes": [
            {"rel": "ygm.mp3", "key": "hot:A", "place": MAC, "old": was_a, "new": mine["hot:A"]},
            {"rel": "ygm.mp3", "key": "hot:F", "place": MAC, "old": was_f, "new": mine["hot:F"]}]}
        now = {"hot:A": {**was_a, "ms": 235}, "hot:B": {"ms": 29269, "color": "#ef8130"},
               "hot:C": {**mine["hot:C"], "ms": 29212 if resaved else 29161, "color": DECK_RED if resaved else RED},
               "hot:F": {**mine["hot:F"], "ms": 58100}, "hot:G": mine["hot:G"]}
        self.hurt({"ygm.mp3": now}, lost=[("ygm.mp3", "hot:G", None)], more=[set_on])
        return mine, now

    def test_ticked_a_his_song_gets_back_only_what_the_decks_resave_moved(self):
        """Ticked, only C goes back: the older A, the mixed F, the G his take-out lost on and his B stay as they are;
        none is taken off. The row counts the one cue it changes."""
        mine, now = self.ygm()
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["n"], p["songs"], p["deck"]), (1, [], []))
        song = p["his"][0]
        self.assertEqual((song["fix"], song["fill"], song["order"]), ({"hot:C": mine["hot:C"]}, [], False))
        self.assertEqual({b["key"]: b["kind"] for b in song["back"]}, {"hot:C": "shift", "hot:B": "kept"})
        self.assertEqual(self.mend(h=cuemend.digest(p), take=["ygm.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("ygm.mp3"), {**now, "hot:C": mine["hot:C"]})
        for pl in (self.mac, self.deck):
            self.assertEqual(set(pl.cues("ygm.mp3")), set(now), pl.name)  # (G on each library still)

    def test_a_his_song_with_no_cue_a_decks_resave_moved_is_not_offered(self):
        self.ygm(resaved=False)
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    def test_a_cue_with_no_part_changed_is_nothing_to_put_back(self):
        self.assertEqual(cuemend.judge("bones.mp3", "hot:A", {"ms": 1000, "name": "x", "color": ""},
                                       {"ms": 1000, "name": "x"}, (), None, {}), (None, None))

    def test_an_add_that_was_the_usbs_own_cue_resaved_goes_back_to_the_usbs(self):
        """A pad empty in the shared cues but held on the USB: the deck's save of it a few ms off is the USB's."""
        usb_own = {"ms": 20000, "name": "Build-up", "color": RED}
        mem = {"mem:1000": {"ms": 1000, "name": "Intro"}}
        self.seed({"bones.mp3": mem})
        self.put(self.deck, "bones.mp3", {**mem, "hot:E": usb_own})
        state = cues.load(self.path("cues-state.json"), {})
        state["tracks"]["bones.mp3"][DECK] = dict(self.deck.have["bones.mp3"]["cues"])
        cues.save(self.path("cues-state.json"), state)
        before = {"hot:B": {"ms": 33165, "name": "Drop", "color": RED}}
        self.hurt({"bones.mp3": {**mem, "hot:E": {**usb_own, "ms": 20051, "color": DECK_RED},
                                  "hot:B": before["hot:B"]}})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual(p["songs"][0]["fix"], {"hot:E": usb_own})  # (B, a real add, stays)

    # ---- 3: yours, as you set them ----

    def test_an_older_copy_or_a_mix_goes_back_to_yours_with_the_day_you_set_it(self):
        """You Got Me: A and F set on the Mac on Dec 20; the deck brought back an older A, and its older F's time
        under your F's name. Your Cue Editor take-out of G lost to the deck's G: G comes off every library."""
        mine = {"hot:A": {"ms": 18, "name": "1.1Bars", "color": "#28e214"},
                "hot:F": {"ms": 97732, "name": "Drop 2 (58.1)", "color": RED},
                "hot:G": {"ms": 96241, "name": "Drop 2 (57.1)", "color": RED}}
        was_a, was_f = {"ms": 240, "name": "1.1Bars"}, {"ms": 58100, "name": "Drop 2 (35.1)", "color": RED}
        self.seed({"ygm.mp3": mine})
        set_on = {"time": "2026-12-20 00:26:17", "usb": "", "truth": {}, "changes": [
            {"rel": "ygm.mp3", "key": "hot:A", "place": MAC, "old": was_a, "new": mine["hot:A"]},
            {"rel": "ygm.mp3", "key": "hot:F", "place": MAC, "old": was_f, "new": mine["hot:F"]}]}
        after = {"hot:A": {**was_a, "ms": 235}, "hot:F": {**mine["hot:F"], "ms": 58100},
                 "hot:G": mine["hot:G"]}
        self.hurt({"ygm.mp3": after}, lost=[("ygm.mp3", "hot:G", None)], more=[set_on])
        p = cuemend.plan(self.dir, smart=False)
        song = p["songs"][0]
        self.assertEqual(song["fix"], {"hot:A": mine["hot:A"], "hot:F": mine["hot:F"], "hot:G": None})
        self.assertEqual({b["key"]: b["what"] for b in song["back"]},
                         {"hot:A": "as you set it", "hot:F": "as you set it", "hot:G": "taken off"})
        self.assertEqual(song["yours"], "Dec 21")  # (the day of your Cue Editor edit that lost)

        said, ok = self.mend()
        self.assertTrue(ok, said)
        want = {"hot:A": mine["hot:A"], "hot:F": mine["hot:F"]}
        self.assertEqual(self.truth("ygm.mp3"), want)
        for p in (self.mac, self.deck):
            self.assertEqual(set(p.cues("ygm.mp3")), set(want), p.name)  # (G off each library)

    def test_a_mix_gets_the_day_you_last_set_the_song(self):
        mine = {"hot:F": {"ms": 97732, "name": "Drop 2 (58.1)", "color": RED}}
        self.seed({"ygm.mp3": mine})
        set_on = {"time": "2026-12-20 00:26:17", "usb": "", "truth": {}, "changes": [
            {"rel": "ygm.mp3", "key": "hot:F", "place": MAC, "old": {"ms": 58100, "name": "Drop 2"}, "new": mine["hot:F"]}]}
        self.hurt({"ygm.mp3": {"hot:F": {**mine["hot:F"], "ms": 58100}}}, more=[set_on])
        song = cuemend.plan(self.dir, smart=False)["songs"][0]
        self.assertEqual((song["fix"], song["back"][0]["kind"], song["yours"]), (mine, "mixed", "Dec 20"))

    def test_a_song_with_none_of_your_cues_is_never_called_yours(self):
        """The same mix on a song The Crate alone cued (a lone 1.1 aside): its own cues go back "as it was", never
        under "Your cues as you set them"."""
        mine = {"hot:F": {"ms": 97732, "name": "Drop 2 (58.1)", "color": RED}}
        self.seed({"ygm.mp3": mine})
        set_on = {"time": "2026-12-20 00:26:17", "usb": "", "truth": {}, "changes": [
            {"rel": "ygm.mp3", "key": "hot:F", "place": MAC, "old": {"ms": 58100, "name": "Drop 2"}, "new": mine["hot:F"]}]}
        self.hurt({"ygm.mp3": {"hot:F": {**mine["hot:F"], "ms": 58100}}}, more=[set_on])
        smartcues.save(self.dir, {"songs": {"ygm.mp3": {"points": [], "put": [], "bar": 1.875, "down": 0.0, "wf": 1}},
                                  "since": 0})
        with mock.patch.object(cuemend, "_untouched", lambda rel, song, truth: True):
            song = cuemend.plan(self.dir, smart=False, fresh=True)["songs"][0]
        self.assertEqual((song["fix"], song["yours"], song["back"][0]["what"].split(",")[0]), (mine, "", "as it was"))

    # ---- 10: a mix the run's own record proves ----

    NEW, OLD = "Build-up 1 (31.1)", "Build-up 1 (34.1)"

    LATE = {"lamp.mp3": 51, "kite.m4a": 23, "reed.flac": 0}

    def mixed(self, rel="lamp.mp3", mac=None, eng=None, usb=None, after=None, also=None, rest=None, held=None):
        """One sync that mixed a cue: this Mac's F, set at 41477 ms while the USB was out, the USB's two libraries still
        with an older F at 45666 (rekordbox's part of it the MP3's start earlier), and all three after with the older
        time under the Mac's name. also: other cues before, rest: the same ones after; held: what this Mac holds just
        before that run, where not the shared cue. Returns (the song's cues before, after)."""
        self.places = [self.mac, self.deck, self.eng]
        cues.CLOCK.update({r: ms / 1000 for r, ms in self.LATE.items() if ms})
        self.addCleanup(cues.CLOCK.clear)
        for f in ("cues-history.json", "cues-state.json", cuemend.FILE):  # (each case on its own)
            if os.path.exists(self.path(f)):
                os.remove(self.path(f))
        mine = mac or {"ms": 41477, "name": self.NEW, "color": PURPLE}
        late = self.LATE[rel]
        eng = {"ms": 45666, "name": self.OLD, "color": DECK_PURPLE} if eng is None else eng
        usb = {**eng, "ms": eng["ms"] - late, "color": PURPLE} if usb is None else usb
        before = {"hot:F": mine, **(also or {})}
        now = {"hot:F": after or {**mine, "ms": 45666}, **(also or {}), **(rest or {})}
        self.seed({rel: before})
        state = cues.load(self.path("cues-state.json"), {})
        for p, v in ((self.eng, eng), (self.deck, usb), (self.mac, held)):
            if v:
                self.put(p, rel, {**before, "hot:F": v})
                state["tracks"][rel][p.name] = dict(p.have[rel]["cues"])
        cues.save(self.path("cues-state.json"), state)
        self.hurt({rel: now})
        return before, now

    def since(self, rel, was, new, place=MAC, day="2026-12-22 09:00:00", **more):
        """A later run that changed the song's F, in every library."""
        state = cues.load(self.path("cues-state.json"), {})
        truth = state["tracks"][rel]["truth"]
        run = {"time": day, "usb": "LEXAR", "truth": {rel: dict(truth)}, "changes": [
            {"rel": rel, "key": "hot:F", "place": place, "old": was, "new": new}], **more}
        state["tracks"][rel]["truth"] = {**truth, "hot:F": new}
        for p in self.places:
            self.put(p, rel, state["tracks"][rel]["truth"])
            state["tracks"][rel][p.name] = dict(p.have[rel]["cues"])
        cues.save(self.path("cues-state.json"), state)
        cues.save(self.path("cues-history.json"), cues.load(self.path("cues-history.json"), []) + [run])

    def test_a_mix_the_run_itself_proves_goes_back_whole_and_undo_takes_it_back(self):
        for rel in self.LATE:  # (an MP3 a deck starts 51 ms in, an M4A 23, a FLAC with no such start)
            before, now = self.mixed(rel)
            p = cuemend.plan(self.dir, smart=False, fresh=True)
            self.assertEqual((p["n"], p["deck"], p["his"]), (1, [], []), rel)
            song = p["songs"][0]
            self.assertEqual((song["rel"], song["fix"], song["yours"]), (rel, before, "Dec 21"))
            self.assertEqual([(b["key"], b["kind"], b["what"]) for b in song["back"]], [("hot:F", "mixed", "as you set it")])
            self.assertEqual(self.mend(h=cuemend.digest(p)), ("Cues put back on 1 song", True))
            self.assertEqual(self.truth(rel), before)
            for pl in self.places:
                self.assertEqual(pl.cues(rel), {k: cues.project(pl.kind, k, v, rel) for k, v in before.items()}, pl.name)
            cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
            self.assertEqual(self.truth(rel), now)
            for pl in self.places:
                self.assertEqual(pl.cues(rel), {k: cues.project(pl.kind, k, v, rel) for k, v in now.items()}, pl.name)
            self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"], p["songs"])  # (offered again)

    def test_beside_a_cue_set_on_the_deck_a_proven_mix_goes_back_only_when_ticked(self):
        e = {"ms": 70000, "name": "Build", "color": RED}
        before, now = self.mixed(also={"hot:E": e}, rest={"hot:E": {**e, "ms": 70030}})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["n"], p["songs"], p["deck"]), (1, [], []))
        song = p["his"][0]
        self.assertEqual((song["fix"], song["fill"], song["order"]), ({"hot:F": before["hot:F"]}, [], False))
        self.assertEqual({b["key"]: b["kind"] for b in song["back"]}, {"hot:F": "mixed", "hot:E": "kept"})
        self.assertEqual(self.mend(take=["lamp.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("lamp.mp3"), {**now, "hot:F": before["hot:F"]})

    def test_a_move_by_hand_to_a_time_another_library_had_stays(self):
        """Moved on a deck: its library holds the cue there under its own name, whatever another one held; or its copy
        had an older name and it was moved there by hand, no other library with it at that spot, or not as the same
        cue."""
        moved = {"ms": 45666, "name": self.NEW, "color": DECK_PURPLE}
        older = {"ms": 45666, "name": self.OLD, "color": DECK_PURPLE}
        for i, (eng, usb) in enumerate([(moved, {**older, "ms": 45615}), (older, {**moved, "ms": 45615}),
                                        (moved, {**moved, "ms": 45615}), (older, {**older, "ms": 58000}),
                                        ({**older, "ms": 58000}, {**older, "ms": 45666}),
                                        (older, {"ms": 45615, "name": "Vocals", "color": PURPLE}),
                                        ({**moved, "ms": 45662}, {**moved, "ms": 45615})]):
            self.mixed(eng=eng, usb=usb)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), i)

    def test_a_name_or_a_spot_set_on_this_mac_before_the_run_stays(self):
        """This Mac's own copy no longer the shared cue: renamed or moved in rekordbox just before; or the run left a
        name neither had."""
        mine = {"ms": 41477, "name": self.NEW, "color": PURPLE}
        for i, (held, after) in enumerate([({**mine, "name": "Vocals"}, {**mine, "name": "Vocals", "ms": 45666}),
                                           ({**mine, "ms": 43000}, None), (None, {**mine, "name": "Vocals", "ms": 45666})]):
            self.mixed(held=held, after=after)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), i)

    def test_a_nameless_cue_is_no_proof_of_a_mix(self):
        bare, old = {"ms": 41477, "color": PURPLE}, {"ms": 45666, "color": DECK_PURPLE}
        for i, kw in enumerate([{"mac": bare}, {"mac": bare, "eng": old}, {"eng": old},
                                {"usb": {"ms": 45615, "color": PURPLE}}]):
            self.mixed(**kw)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), i)

    def test_no_proof_without_both_of_the_usbs_libraries_or_with_an_offset_nothing_explains(self):
        """A FLAC's two copies 51 ms apart are two cues; an M4A whose start is not known has no cues in Engine, and one
        library's word could be a hand's."""
        self.mixed("reed.flac", usb={"ms": 45615, "name": self.OLD, "color": PURPLE})
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        self.mixed("kite.m4a")
        runs = cues.load(self.path("cues-history.json"), [])
        whole = list(runs[-1]["changes"])
        for place in (ENGINE, DECK, MAC):
            runs[-1]["changes"] = [c for c in whole if c["place"] != place]
            cues.save(self.path("cues-history.json"), runs)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), place)

    def test_a_colour_or_a_loop_set_on_the_deck_that_run_stays_with_its_cue(self):
        """One no library had before it, at the new time; or a new colour alone, the cue where it was."""
        mine = {"ms": 41477, "name": self.NEW, "color": PURPLE}
        for i, kw in enumerate([{"after": {**mine, "ms": 45666, "color": "#305aff"}},
                                {"after": {**mine, "ms": 45666, "end": 49000}},
                                {"eng": {"ms": 41477, "name": self.OLD, "color": DECK_RED}, "after": {**mine, "color": RED},
                                 "usb": {"ms": 41426, "name": self.OLD, "color": RED}}]):
            self.mixed(**kw)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), i)

    def test_a_cue_editor_edit_that_lost_to_the_mix_wins(self):
        g = {"ms": 60000, "name": "Vocals", "color": RED}
        self.mixed(also={"hot:G": g}, rest={"hot:G": {**g, "ms": 60051}})
        runs = cues.load(self.path("cues-history.json"), [])
        page = {"ms": 43000, "name": "Vocals", "color": PURPLE}
        runs[-1]["changes"].append({"rel": "lamp.mp3", "key": "hot:F", "place": "page", "old": page, "new": {
            "ms": 45666, "name": self.NEW, "color": PURPLE}, "lost": True})
        cues.save(self.path("cues-history.json"), runs)
        song = cuemend.plan(self.dir, smart=False)["songs"][0]
        self.assertEqual((song["fix"], [b.get("mix") for b in song["back"]]), ({"hot:F": page, "hot:G": g}, [None, None]))

    def test_a_proven_mix_adds_nothing_else_to_its_song(self):
        """No waiting parts in its empty pads and no cue to another pad, untouched as the song may be."""
        self.mixed()
        cues.save(self.path("smart-cues.json"), {"songs": {"lamp.mp3": {"points": [{"id": "0", "s": 41.477}]}}})
        with mock.patch.object(cuemend, "_untouched", lambda *a: True), mock.patch.object(cuemend, "_order", lambda *a: True), \
                mock.patch.object(cuemend, "_waiting", lambda s: ["1"]):
            song = cuemend.plan(self.dir, fresh=True)["songs"][0]
        self.assertEqual((list(song["fix"]), song["fill"], song["order"], song["yours"]), (["hot:F"], [], False, ""))

    def test_a_mixed_cue_edited_since_stays(self):
        """Moved, renamed, coloured, looped or taken off after it, even by a few ms or by just an MP3's start, in the
        Cue Editor or an app; a song worked out again or a Cue Editor save on its way."""
        for i, (new, more) in enumerate([({"ms": 47000}, {}), ({"name": "Vocals"}, {}), ({"color": "#305aff"}, {}),
                                         (None, {}), ({"ms": 45618}, {"place": "page"}),
                                         ({}, {"redone": {"lamp.mp3": 1}}), ({"ms": 45690}, {}),
                                         ({"ms": 45671}, {}), ({"ms": 45717}, {}), ({"ms": 45717}, {"place": ENGINE}),
                                         ({"ms": 45618, "color": DECK_PURPLE}, {"place": ENGINE}),
                                         ({"end": 49666}, {}), ({"color": DECK_PURPLE}, {})]):
            _, now = self.mixed()
            f = now["hot:F"]
            self.since("lamp.mp3", f, new if new is None else {**f, **new}, **more)
            cuemend.hide(self.dir, "2026-12-22 09:00:00")  # (that run's own alert, put away)
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True), i)
        self.mixed()
        with mock.patch.object(cuemend, "_pending", lambda d: {"lamp.mp3"}):
            self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        # (changed, or changed back, where no run saw it; or set in one library since, a run bringing back what the others had)
        _, now = self.mixed()
        self.since("lamp.mp3", now["hot:F"], {**now["hot:F"], "ms": 47000})
        cues.save(self.path("cues-history.json"), cues.load(self.path("cues-history.json"), [])[:-1])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        self.since("lamp.mp3", now["hot:F"], {**now["hot:F"], "ms": 47000})
        self.since("lamp.mp3", {}, now["hot:F"], day="2026-12-22 10:00:00")
        cues.save(self.path("cues-history.json"), cues.load(self.path("cues-history.json"), [])[:-1])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        _, now = self.mixed()
        self.since("lamp.mp3", {**now["hot:F"], "name": "Vocals"}, now["hot:F"], place=DECK)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        # (moved, then moved back to the same spot: his too)
        _, now = self.mixed()
        f = now["hot:F"]
        self.since("lamp.mp3", f, {**f, "ms": 47000})
        self.since("lamp.mp3", {**f, "ms": 47000}, f, day="2026-12-22 10:00:00")
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_a_mixed_cue_only_its_shade_or_an_undone_run_touched_still_goes_back(self):
        """No run since: the deck's shade of its colour, or The Crate's own colour on it; moved by a run since undone."""
        for shade in (DECK_PURPLE, PURPLE):
            before, now = self.mixed()
            state = cues.load(self.path("cues-state.json"), {})
            state["tracks"]["lamp.mp3"]["truth"]["hot:F"]["color"] = shade
            cues.save(self.path("cues-state.json"), state)
            self.assertEqual(cuemend.plan(self.dir, smart=False, fresh=True)["songs"][0]["fix"], before, shade)
        before, now = self.mixed()
        f = now["hot:F"]
        self.since("lamp.mp3", f, {**f, "ms": 47000}, undone=True)
        self.since("lamp.mp3", {**f, "ms": 47000}, f, day="2026-12-22 10:00:00", undone=True)
        self.assertEqual(cuemend.plan(self.dir, smart=False, fresh=True)["songs"][0]["fix"], before)
        self.assertTrue(self.mend()[1])
        self.assertEqual(self.truth("lamp.mp3"), before)

    def test_a_mixed_cue_changed_in_an_app_no_sync_has_seen_stays_as_changed(self):
        """Renamed, looped, moved a little or coloured in rekordbox, on the USB or in Engine DJ, then Put them back
        before any sync: yours, everywhere. One you took off in rekordbox, here or on the USB, stays off everywhere
        (yourwork.py); one missing in an Engine library no deck ever changed is put back in."""
        g = {"hot:G": {"ms": 60000, "name": "Vocals", "color": RED}}
        for at in ("mac", "deck", "eng"):
            for change in ({"name": "My name"}, {"end": 49666}, {"ms": 45690}, {"color": "#305aff"}, None):
                if at == "eng" and change == {"end": 49666}:
                    continue  # (Engine's own loops are no hot cue's end)
                _, now = self.mixed(also=g)
                p = getattr(self, at)
                h = cuemend.digest(cuemend.plan(self.dir, smart=False, fresh=True))
                have = dict(p.cues("lamp.mp3"))
                held = have.pop("hot:F")
                self.put(p, "lamp.mp3", have if change is None else {**have, "hot:F": {**held, **change}})
                self.assertEqual(self.mend(h=h), ("Nothing to put back.", False), (at, change))
                self.assertFalse((cuemend.status(self.dir, False) or {}).get("done"), (at, change))
                got = self.truth("lamp.mp3")
                self.assertEqual(got.get("hot:G"), g["hot:G"])
                if change is None and at != "eng":
                    self.assertIsNone(got.get("hot:F"), at)
                    self.assertEqual([pl.name for pl in self.places if pl.cues("lamp.mp3").get("hot:F")], [], at)
                    continue
                change = change or {}
                self.assertEqual({k: got["hot:F"].get(k) for k in change}, change, (at, change))
                self.assertEqual(got["hot:F"]["name"], change.get("name", self.NEW), (at, change))
                self.assertGreater(got["hot:F"]["ms"], 45000, (at, change))
                for pl in self.places:
                    f = pl.cues("lamp.mp3")["hot:F"]
                    self.assertEqual(f.get("name"), got["hot:F"]["name"], (at, change, pl.name))
                    self.assertGreater(f["ms"], 45000, (at, change, pl.name))

    def test_a_mix_changed_in_an_app_stays_while_another_song_goes_back_and_only_that_one_counts(self):
        """Two songs, one renamed in rekordbox since the last sync: the other goes back and is the one counted; Undo
        takes back that one alone."""
        before, _ = self.mixed()
        one = {f: cues.load(self.path(f), None) for f in ("cues-history.json", "cues-state.json")}
        have = {p.name: dict(p.cues("lamp.mp3")) for p in self.places}
        other, _ = self.mixed("kite.m4a")
        hist, state = one["cues-history.json"], cues.load(self.path("cues-state.json"), {})
        now2 = cues.load(self.path("cues-history.json"), [])
        hist[-1]["changes"] += now2[-1]["changes"]
        hist[-1]["truth"].update(now2[-1]["truth"])
        state["tracks"]["lamp.mp3"] = one["cues-state.json"]["tracks"]["lamp.mp3"]
        cues.save(self.path("cues-history.json"), hist)
        cues.save(self.path("cues-state.json"), state)
        for p in self.places:
            self.put(p, "lamp.mp3", have[p.name])
        cues.CLOCK.update({r: ms / 1000 for r, ms in self.LATE.items() if ms})
        self.assertEqual(cuemend.plan(self.dir, smart=False, fresh=True)["n"], 2)
        mine = {**self.mac.cues("lamp.mp3")["hot:F"], "name": "My name"}
        self.put(self.mac, "lamp.mp3", {**self.mac.cues("lamp.mp3"), "hot:F": mine})
        self.assertEqual(self.mend(), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("kite.m4a"), other)
        got = self.truth("lamp.mp3")["hot:F"]
        self.assertEqual((got["name"], got["ms"]), ("My name", mine["ms"]))
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        self.assertGreater(self.truth("kite.m4a")["hot:F"]["ms"], 45000)
        self.assertEqual(self.truth("lamp.mp3")["hot:F"]["name"], "My name")

    def test_a_record_with_odd_rows_keeps_its_alert(self):
        """A row with no time, or one that is no cue: no proof of a mix there, and the other song's alert stays."""
        for old, songs in ((None, 2), ({"name": "a"}, 1), ({"ms": "12", "name": "a"}, 1), ("x", 1)):
            with self.subTest(old=old):
                self.mixed("kite.m4a")
                files = [self.path(f) for f in ("cues-history.json", "cues-state.json")]
                kite, held = [cues.load(f, None) for f in files]
                self.mixed()
                hist, state = [cues.load(f, None) for f in files]
                row = next(c for c in hist[-1]["changes"] if c["key"] == "hot:F" and c["place"].startswith("engine@"))
                row["old"] = old or row["old"]
                hist[-1]["changes"] += kite[-1]["changes"]
                hist[-1]["truth"].update(kite[-1]["truth"])
                state["tracks"]["kite.m4a"] = held["tracks"]["kite.m4a"]
                for f, v in zip(files, (hist, state)):
                    cues.save(f, v)
                got = [s["rel"] for s in cuemend.plan(self.dir, smart=False, fresh=True)["songs"]]
                self.assertEqual(sorted(got), ["kite.m4a", "lamp.mp3"][:songs])

    def test_a_mixed_cue_goes_back_off_a_beat_its_name_does_not_say(self):
        at = self.grid("lamp.mp3")
        mine = {"ms": at(80) + 20, "name": self.NEW, "color": PURPLE}
        before, _ = self.mixed(mac=mine, eng={"ms": at(90), "name": self.OLD, "color": DECK_PURPLE},
                               after={**mine, "ms": at(90)})
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"], before)

    def test_a_cue_no_proof_covers_stays_as_it_was_beside_a_proven_mix(self):
        """The proof is for its own cue: the song's other cues are planned as without it."""
        ad, g = {"ms": 90000, "name": "my deck cue", "color": RED}, {"ms": 60000, "name": "Vocals", "color": RED}
        before, now = self.mixed(also={"hot:G": g}, rest={"hot:D": ad})
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"], {"hot:F": before["hot:F"]})
        self.assertTrue(self.mend()[1])
        self.assertEqual(self.truth("lamp.mp3"), {**now, "hot:F": before["hot:F"]})

    # ---- 4: left as they are ----

    def test_what_changed_since_is_left_as_it_is(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before, "later.mp3": before})
        self.hurt({"bones.mp3": after, "later.mp3": after})
        since = {"time": "2026-12-22 09:00:00", "usb": "LEXAR", "truth": {"bones.mp3": after}, "changes": [
            {"rel": "bones.mp3", "key": "hot:B", "place": MAC, "old": after["hot:B"], "new": {**after["hot:B"], "ms": 1}}]}
        cues.save(self.path("cues-history.json"), cues.load(self.path("cues-history.json"), []) + [since])
        with mock.patch.object(cuemend, "_pending", lambda d: {"later.mp3"}):  # (a Cue Editor save on its way)
            p = cuemend.plan(self.dir, smart=False, fresh=True)
        self.assertEqual([s["rel"] for s in p["songs"]], ["bones.mp3"])
        self.assertNotIn("hot:B", p["songs"][0]["fix"])

    def test_a_run_hidden_or_undone_or_on_the_mac_alone_is_not_one_to_heal(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        cuemend.hide(self.dir, RUN)
        self.assertIsNone(cuemend.plan(self.dir, smart=False))
        cuemend.note(self.dir, hidden=None)
        runs = cues.load(self.path("cues-history.json"), [])
        for r in runs:
            r["changes"] = [c for c in r["changes"] if c["place"] == MAC]
        cues.save(self.path("cues-history.json"), runs)
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    # ---- 5: only when it's safe; a backup; one Undo ----

    def test_never_with_rekordbox_or_engine_open_or_the_usb_out(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        keep = json.dumps(self.mac.have)
        self.assertEqual(self.mend(is_open=lambda: True), ("Close rekordbox and Engine DJ first.", False))
        self.assertEqual(self.mend(deck_open=lambda: True), ("Close rekordbox and Engine DJ first.", False))
        self.assertEqual(self.mend(usb=self.path("gone")), ("Plug in your USB first.", False))
        self.assertFalse(self.mend(keep=False)[1])
        self.assertEqual(json.dumps(self.mac.have), keep)
        self.assertEqual(cuemend.plan(self.dir, smart=False)["run"], RUN)  # (still there to press)

    def test_the_parts_colours_given_since_hide_no_song_and_stay(self):
        """The deck's yellow and purple got their parts' own colours (cues.tint, asked for) before he pressed Put
        them back: the song is still offered, its cues go back to their times, the colours stay."""
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        with mock.patch.object(cues, "tint_free", lambda *a: None):
            cues.sync(self.dir, self.src, self.usb, rels=["bones.mp3"], is_open=lambda: False, keep=True)
        green = {**before["hot:A"], "color": "#28e214"}
        self.assertEqual(self.truth("bones.mp3")["hot:A"], {**after["hot:A"], "color": "#28e214"})
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"],
                         {"hot:A": green, "hot:B": before["hot:B"], "hot:C": before["hot:C"]})
        self.assertTrue(self.mend()[1])
        self.assertEqual(self.truth("bones.mp3"), {**before, "hot:A": green, "hot:D": after["hot:D"]})
        cues.sync(self.dir, self.src, self.usb, rels=["bones.mp3"], is_open=lambda: False, keep=True)
        self.assertEqual(self.truth("bones.mp3")["hot:A"], green)

    def test_a_backup_first_and_one_undo_puts_all_of_it_back(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        hist = open(self.path("cues-history.json")).read()
        self.assertTrue(self.mend()[1])
        saved = [os.path.join(r, f) for r, _, fs in os.walk(self.path("bk")) for f in fs]
        self.assertLessEqual({"cues-history.json", "cues-state.json"}, {os.path.basename(f) for f in saved})
        self.assertEqual(open(next(f for f in saved if f.endswith("history.json"))).read(), hist)
        done = cuemend.status(self.dir, False)
        self.assertEqual((done["done"], done["n"]), ("Cues put back on 1 song", 1))

        # you set B again on the Mac after: Undo leaves it
        b = {"ms": 40000, "name": "my B", "color": RED}
        self.put(self.mac, "bones.mp3", {**self.truth("bones.mp3"), "hot:B": b})
        cues.sync(self.dir, self.src, self.usb, rels=["bones.mp3"], is_open=lambda: False, keep=True)
        self.assertEqual(self.truth("bones.mp3")["hot:B"], b)

        said = cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=done["at"])
        self.assertIn("what you set since stays on bones", said)
        want = {**after, "hot:B": b}
        self.assertEqual(self.truth("bones.mp3"), want)
        for p in (self.mac, self.deck):
            self.assertEqual(p.cues("bones.mp3"), {k: cues.project(p.kind, k, v, "bones.mp3") for k, v in want.items()},
                             p.name)
        self.assertNotIn("done", cuemend.status(self.dir, False) or {})  # (undone: the alert offers it again)
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"], {k: before[k] for k in ("hot:A", "hot:C")})

    def test_undo_puts_the_songs_smart_cue_notes_back(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        smartcues.save(self.dir, {"songs": {"bones.mp3": {"points": []}}, "since": 0})
        with mock.patch.object(cuemend, "_waiting", lambda song: ["9"]), \
                mock.patch.object(cuemend, "_untouched", lambda rel, song, truth: True):
            self.assertEqual(cuemend.plan(self.dir, smart=True, fresh=True)["songs"][0]["fill"], ["9"])
            self.assertTrue(self.mend(smart=True)[1])
        self.assertEqual(smartcues.load(self.dir)["songs"]["bones.mp3"]["fill"], ["9"])
        run = cues.load(self.path("cues-history.json"), [])[-1]
        self.assertEqual(run["mend"]["notes"]["bones.mp3"]["fill"], {"now": ["9"]})  # (the parts it changed alone)
        data = smartcues.load(self.dir)
        mine = [{"id": "7", "s": 30.0, "label": "My drop"}]
        data["songs"]["bones.mp3"]["points"] = mine  # (a part he set after it: stays)
        smartcues.save(self.dir, data)
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=run["time"])
        song = smartcues.load(self.dir)["songs"]["bones.mp3"]
        self.assertNotIn("fill", song)
        self.assertEqual(song["points"], mine)

    def test_undo_takes_back_only_the_cues_it_put_back(self):
        """He moves the deck's own D (150000 to 160000) on the deck, then presses Put them back, which brings his move
        in with it: its Undo puts back A, B and C alone, and his D stays where he moved it, everywhere."""
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        d = {"ms": 160000, "name": "my deck cue", "color": RED}
        self.put(self.deck, "bones.mp3", {**after, "hot:D": d})
        self.assertTrue(self.mend()[1])
        self.assertEqual(self.truth("bones.mp3"), {**before, "hot:D": d})
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        want = {**after, "hot:D": d}
        self.assertEqual(self.truth("bones.mp3"), want)
        for p in (self.mac, self.deck):
            self.assertEqual(p.cues("bones.mp3"), {k: cues.project(p.kind, k, v, "bones.mp3") for k, v in want.items()},
                             p.name)
        cues.sync(self.dir, self.src, self.usb, rels=["bones.mp3"], is_open=lambda: False, keep=True)
        self.assertEqual(self.truth("bones.mp3"), want)

    def test_undo_also_takes_back_what_its_own_smart_cue_step_did(self):
        """In its run The Crate's own steps after the fix change a cue too (its smart cues to their notes, Tipsy's
        Drop 1): part of it, so its Undo takes that back as well, everywhere."""
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        drop = {"ms": 125804, "name": "Outro (77.1)", "color": PURPLE}
        edit = lambda rel, song, places, truth, *a: truth.__setitem__("hot:C", drop) if rel == "bones.mp3" else None
        with mock.patch.object(cues, "smart_edit", edit):
            self.assertTrue(self.mend()[1])
        self.assertEqual(self.truth("bones.mp3")["hot:C"], drop)
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        self.assertEqual(self.truth("bones.mp3"), after)
        for p in (self.mac, self.deck):
            self.assertEqual(p.cues("bones.mp3"), {k: cues.project(p.kind, k, v, "bones.mp3") for k, v in after.items()},
                             p.name)

    def test_only_the_list_he_looked_over_goes(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        h = cuemend.digest(cuemend.plan(self.dir, smart=False))
        self.assertEqual(self.mend(h="an older list"), (cuemend.CHANGED, False))
        self.assertEqual(self.truth("bones.mp3"), after)
        self.assertTrue(self.mend(h=h)[1])
        self.assertEqual(self.truth("bones.mp3"), {**before, "hot:D": after["hot:D"]})

    def test_a_song_he_left_out_stays_as_it_is_and_is_not_offered_again(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before, "ygm.mp3": before})
        self.hurt({"bones.mp3": after, "ygm.mp3": after})
        self.assertEqual(cuemend.plan(self.dir, smart=False)["n"], 2)
        self.assertTrue(self.mend(skip=["ygm.mp3"])[1])
        self.assertEqual(self.truth("ygm.mp3"), after)
        self.assertEqual(self.truth("bones.mp3"), {**before, "hot:D": after["hot:D"]})
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        p = cuemend.plan(self.dir, smart=False, fresh=True)  # (undone: offered again, without the one left out)
        self.assertEqual([s["rel"] for s in p["songs"]], ["bones.mp3"])

    def test_a_cue_set_after_the_list_was_made_keeps_its_parts_out(self):
        """The plan saw Bones with no cue of his; he sets one on the Mac before pressing Put them back: the song is
        his whole from then on (yourwork.py), so its waiting parts don't go in at all, and his cue is everywhere."""
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        smartcues.save(self.dir, {"songs": {"bones.mp3": {"points": [{"id": "9", "s": 60.0, "label": "Drop 2"}],
                                                          "put": [], "bar": 1.875, "down": 0.05, "wf": 1}},
                                  "since": 0})
        seen = []
        with mock.patch.object(cuemend, "_untouched", lambda rel, song, truth: True), \
                mock.patch.object(cuemend, "_waiting", lambda song: ["9"]), \
                mock.patch.object(cues, "smart_refill", lambda *a, **k: seen.append(a[-1]) or True):
            self.assertEqual(cuemend.plan(self.dir, smart=True, fresh=True)["songs"][0]["fill"], ["9"])
            self.put(self.mac, "bones.mp3", {**after, "hot:E": {"ms": 70000, "name": "mine", "color": RED}})
            self.assertTrue(self.mend(smart=True)[1])
        self.assertEqual(seen, [])
        self.assertEqual([(p.cues("bones.mp3").get("hot:E") or {}).get("name") for p in self.places],
                         ["mine"] * len(self.places))
        held = [p.cues("bones.mp3") for p in self.places]  # (nor by a later sync, which drops them)
        cues.sync(self.dir, self.src, self.usb, rels=["bones.mp3"], is_open=lambda: False, keep=True)
        self.assertEqual([p.cues("bones.mp3") for p in self.places], held)
        self.assertFalse(smartcues.load(self.dir)["songs"]["bones.mp3"].get("fill"))

    def test_its_waiting_parts_go_in_and_the_pads_in_song_order(self):
        """Bones, Ultraviolet, Let It Rock: smart_refill told the song is yours-free (its cues as put back), and the
        pads put in song order, yours keeping theirs."""
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        smartcues.save(self.dir, {"songs": {"bones.mp3": {"points": [{"id": "9", "s": 60.0, "label": "Drop 2"}],
                                                          "put": [], "bar": 1.875, "down": 0.05, "wf": 1}},
                                  "since": 0})
        seen = []
        with mock.patch.object(cuemend, "_untouched", lambda rel, song, truth: True), \
                mock.patch.object(cuemend, "_order", lambda rel, song, truth: True), \
                mock.patch.object(cues, "smart_refill", lambda *a, **k: seen.append(("fill", a[0], a[1].get("fill"),
                                                                                      a[-1])) or True), \
                mock.patch.object(cues, "smart_reorder", lambda rel, *a, **k: seen.append(("order", rel))):
            p = cuemend.plan(self.dir, smart=True, fresh=True)
            self.assertEqual((p["songs"][0]["fill"], p["songs"][0]["order"]), (["9"], True))
            self.assertTrue(self.mend(smart=True)[1])
        self.assertIn(("fill", "bones.mp3", ["9"], True), seen)
        self.assertIn(("order", "bones.mp3"), seen)

    # ---- 6: the alert ----

    def test_the_alert_under_way_then_done_till_its_x(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        self.assertEqual(cuemend.status(self.dir, False), None)  # (worked out on the side the first time)
        for _ in range(200):
            if cuemend.status(self.dir, False):
                break
            __import__("time").sleep(0.01)
        self.assertEqual(cuemend.status(self.dir, False), {"run": RUN, "date": "Dec 21", "n": 1})
        cuemend.note(self.dir, doing={"pid": os.getpid(), "n": 1})
        self.assertEqual(cuemend.status(self.dir, False), {"doing": 1})
        cuemend.note(self.dir, doing=None)
        self.assertTrue(self.mend()[1])
        done = cuemend.status(self.dir, False)
        self.assertEqual(done["done"], "Cues put back on 1 song")
        cuemend.hide(self.dir, done["at"])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_a_failed_one_says_so_on_the_alert(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        bad = lambda *a, **k: {"problems": ["rekordbox on this Mac couldn't take the cues: locked"]}  # noqa: E731
        said, ok = self.mend(sync=bad)
        self.assertFalse(ok)
        cuemend.plan(self.dir, smart=False, fresh=True)
        self.assertEqual(cuemend.status(self.dir, False)["failed"], said)
        self.assertIsNone(cues.load(self.path(cuemend.FILE), {}).get("doing"))

    # ---- 9: a cue on the beat now stays on it ----

    def grid(self, *rels, first=0.1):
        """Settled grids at 120 BPM, a beat at `first` seconds: at(n) is beat n in ms."""
        with open(self.path("dj-tempo.json"), "w") as f:
            json.dump({r: {"grid": {"bpm": 120.0, "first": first - beats.LATE, "bar": 0, "lead": 0.0, "secs": 200.0}}
                       for r in rels}, f)
        return lambda n: round(first * 1000) + 500 * n

    def test_a_cue_on_the_beat_now_keeps_its_place_and_only_its_colour_goes_back(self):
        """Two cues were a start early and a deck's save put them on the beat; it took a third off it, and saved
        another song's only cue onto the beat."""
        at = self.grid("two.mp3", "pp.mp3")
        a, b, c = ({"ms": at(8) - 51, "name": "Mine"}, {"ms": at(40) - 51, "name": "Drop", "color": RED},
                   {"ms": at(80), "name": "Outro", "color": PURPLE})
        self.seed({"two.mp3": {"hot:A": a, "hot:B": b, "hot:C": c}, "pp.mp3": {"hot:B": b}})
        now = {"hot:A": {**a, "ms": at(8), "color": YELLOW}, "hot:B": {**b, "ms": at(40)},
               "hot:C": {**c, "ms": at(80) + 51, "color": DECK_PURPLE}}
        self.hurt({"two.mp3": now, "pp.mp3": {"hot:B": now["hot:B"]}})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual([x["rel"] for x in p["songs"]], ["two.mp3"])
        self.assertEqual((p["n"], p["songs"][0]["fix"]), (1, {"hot:A": {"ms": at(8), "name": "Mine"}, "hot:C": c}))
        self.assertEqual({b["key"]: (b["back"], b["what"]) for b in p["songs"][0]["back"]}, {
            "hot:A": ("A 0:04.1 Mine", "no colour"), "hot:C": ("C 0:40.1 Outro", "51 ms earlier, its colour")})
        self.assertEqual(self.mend(h=cuemend.digest(p)), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("two.mp3"), {**now, "hot:A": {"ms": at(8), "name": "Mine"}, "hot:C": c})
        self.assertEqual(self.truth("pp.mp3"), {"hot:B": now["hot:B"]})

    def test_without_a_grid_or_off_the_beat_either_way_every_cue_goes_back(self):
        before, after = self.bones()
        self.seed({"bones.mp3": before})
        self.hurt({"bones.mp3": after})
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"], before)
        self.grid("bones.mp3", first=0.3)
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"], before)
        self.grid("bones.mp3", first=0.216)  # (B on the beat now: the plan is worked out again for the new grid)
        self.assertEqual(cuemend.plan(self.dir, smart=False)["songs"][0]["fix"],
                         {**before, "hot:B": {**before["hot:B"], "ms": after["hot:B"]["ms"]}})

    def test_beside_a_cue_he_set_one_on_the_beat_stays_too(self):
        before, now = self.his_song()
        self.grid("bones.mp3", first=0.216)
        song = cuemend.plan(self.dir, smart=False)["his"][0]
        self.assertEqual(song["fix"], {**before, "hot:B": {**before["hot:B"], "ms": now["hot:B"]["ms"]}})

    def test_a_song_a_deck_moved_together_onto_the_beat_is_not_offered(self):
        now = self.deck_run({"dbi.mp3": self.dbi()})["dbi.mp3"]
        self.grid("dbi.mp3", first=now["hot:B"]["ms"] % 500 / 1000)
        song = cuemend.plan(self.dir, smart=False)["deck"][0]
        on = {k for k, v in now.items() if abs((v["ms"] - now["hot:B"]["ms"] + 250) % 500 - 250) <= cues.ON_BEAT}
        self.assertEqual((set(song["fix"]), {b["key"] for b in song["back"]}), (set(now) - on, set(now) - on))
        self.assertIn("hot:B", on)

    # ---- 7: moved together by the deck ----

    RATE, OFF, SAVE = 44100.0, 0.051, -1187  # (the Prime 4's save of Dec 21: every cue 1,187 samples earlier)

    def pos(self, ms):
        return (ms / 1000 - self.OFF) * self.RATE

    def copy(self, stamp, songs, grid=b"grid", uuid="lib-1"):
        """An Engine library The Crate kept (engine.backup's dj-backups/<USB>-m-<time>.db): {rel: {letter: (name,
        samples)}}."""
        folder = self.path("dj-backups")
        os.makedirs(folder, exist_ok=True)
        con = sqlite3.connect(os.path.join(folder, f"LEXAR-m-{stamp}.db"))
        con.executescript("CREATE TABLE Information (uuid TEXT); CREATE TABLE Track (id INTEGER, path TEXT);"
                          "CREATE TABLE PerformanceData (trackId INTEGER, trackData BLOB, quickCues BLOB,"
                          " beatData BLOB);")
        con.execute("INSERT INTO Information VALUES (?)", (uuid,))
        for rel, pads in songs.items():
            tid = self.rels.index(rel) + 1
            q = [[pads[c][0], pads[c][1], bytes([255, 230, 40, 40])] if c in pads else ["", -1.0, bytes(4)]
                 for c in cues.LETTERS]
            con.execute("INSERT INTO Track VALUES (?, ?)", (tid, "../Music/" + rel))
            con.execute("INSERT INTO PerformanceData VALUES (?, ?, ?, ?)",
                        (tid, cues.z(struct.pack(">d", self.RATE)), cues.quick_build(q, cues.EMPTY_TAIL),
                         grid.get(rel, b"grid") if isinstance(grid, dict) else grid))
        con.commit()
        con.close()

    def saved(self, was, by=None):
        """A deck's save of was ({rel: truth}): each song's cues moved by by[rel] samples (SAVE for all by default),
        as the next run read them in (never before the song's start); and the two libraries The Crate kept, before
        it (Dec 20 01:45) and after (Dec 21 16:00)."""
        by, now, b4, af = by or {}, {}, {}, {}
        for rel, truth in was.items():
            d, now[rel] = by.get(rel, self.SAVE), {}
            for k, v in truth.items():
                d1 = (d[k] if isinstance(d, dict) else d) or 0  # (None or 0: a cue the save left where it was)
                if not k.startswith("hot:"):
                    now[rel][k] = v
                    continue
                c = k[4:]
                b4.setdefault(rel, {})[c] = (v.get("name", ""), self.pos(v["ms"]))
                af.setdefault(rel, {})[c] = (v.get("name", ""), self.pos(v["ms"]) + d1)
                now[rel][k] = {**v, "ms": max(cues.eng_ms(self.pos(v["ms"]) + d1, self.RATE, self.OFF), 51)} \
                    if d1 else v
        return now, b4, af

    def dbi(self):
        return {"hot:A": {"ms": 200, "name": "1.1 Bars", "color": RED},
                "hot:B": {"ms": 68648, "name": "Build-up 1 (41.1)", "color": "#c3af04"},
                "hot:C": {"ms": 82362, "name": "Drop 1 (49.1)", "color": RED},
                "hot:D": {"ms": 109790, "name": "Breakdown 1 (65.1)", "color": PURPLE}}

    def deck_run(self, was, by=None, grid=None, before=True):
        now, b4, af = self.saved(was, by)
        self.seed(was)
        if before:
            self.copy("20261220-014500", b4)
        self.copy("20261221-160000", af, **({"grid": grid} if grid is not None else {}))
        self.hurt(now)
        return now

    def test_a_save_that_moved_every_cue_together_is_offered_unticked_and_goes_back_ticked(self):
        was = {"dbi.mp3": self.dbi()}
        now = self.deck_run(was)
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual((p["n"], p["songs"]), (1, []))  # (a move no MP3 start explains: his, never in the list)
        song = p["deck"][0]
        self.assertEqual((song["rel"], song["fix"], song["yours"]), ("dbi.mp3", was["dbi.mp3"], ""))
        self.assertEqual({b["key"]: (b["kind"], b["what"]) for b in song["back"]},
                         {k: ("deck", "27 ms later") for k in was["dbi.mp3"]})
        h = cuemend.digest(p)
        self.assertEqual(self.mend(h=h, take=["dbi.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("dbi.mp3"), was["dbi.mp3"])
        for pl in (self.mac, self.deck):
            self.assertEqual(pl.cues("dbi.mp3"), {k: cues.project(pl.kind, k, v, "dbi.mp3")
                                                  for k, v in was["dbi.mp3"].items()}, pl.name)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        self.assertEqual(self.truth("dbi.mp3"), now["dbi.mp3"])  # (the same one Undo: exactly as the save left it)
        self.assertEqual(cuemend.plan(self.dir, smart=False, fresh=True)["deck"][0]["fix"], song["fix"])

    def test_left_unticked_it_stays_as_it_is_and_is_not_offered_again(self):
        was = {"dbi.mp3": self.dbi()}
        now = self.deck_run(was)
        self.assertEqual(self.mend(h=cuemend.digest(cuemend.plan(self.dir, smart=False))),
                         ("Nothing to put back.", False))
        self.assertEqual(self.truth("dbi.mp3"), now["dbi.mp3"])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_a_fine_tune_of_one_or_two_cues_never_lands_there(self):
        """Beside a song the save moved (dbi), his own fine-tunes in the same run: one cue of four, two of four, a
        song's only two cues alike by another amount, three cues by three amounts: none is offered."""
        two = {"hot:B": {"ms": 30000, "name": "Drop", "color": RED}, "hot:C": {"ms": 60000, "name": "Out", "color": RED}}
        four = {f"hot:{c}": {"ms": 10000 * (i + 1), "name": c, "color": RED} for i, c in enumerate("ABCD")}
        was = {"dbi.mp3": self.dbi(), "two.mp3": two, "moved.mp3": four, "later.mp3": four,
               "pp.mp3": {k: four[k] for k in ("hot:A", "hot:B", "hot:C")}}
        self.deck_run(was, by={"two.mp3": -1500,
                               "moved.mp3": {"hot:A": None, "hot:B": self.SAVE, "hot:C": None, "hot:D": None},
                               "later.mp3": {"hot:A": None, "hot:B": self.SAVE, "hot:C": self.SAVE, "hot:D": None},
                               "pp.mp3": {"hot:A": self.SAVE, "hot:B": -1800, "hot:C": -2600}})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual([x["rel"] for x in p["deck"]], ["dbi.mp3"])
        self.assertEqual(p["songs"], [])

    def test_a_songs_only_two_cues_go_when_the_same_save_moved_another_song_alike(self):
        """Bass Down Low (Dec 21): its A and C, 1,187 samples earlier like Don't Believe It's."""
        two = {"hot:A": {"ms": 100, "name": "1.1Bars"}, "hot:C": {"ms": 28839, "name": "Drop", "color": RED}}
        self.deck_run({"dbi.mp3": self.dbi(), "two.mp3": two})
        deck = cuemend.plan(self.dir, smart=False)["deck"]
        self.assertEqual([x["rel"] for x in deck], ["dbi.mp3", "two.mp3"])
        self.assertEqual(deck[1]["fix"], two)

    def test_a_grid_moved_with_them_or_no_copy_from_before_it_is_never_the_deck_alone(self):
        self.deck_run({"dbi.mp3": self.dbi()}, grid=b"another grid")
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    def plain(self, first=0.1):
        """A grid as the deck's analysis left it (test_grid_main's), or as he moved it on a deck (first)."""
        import engine, test_gridedit
        from test_grid_main import hand
        g = test_gridedit.G
        return engine.pack(engine.beat_blob(g, 44100, 20 * 44100)[0]) if first == g["first"] else \
            hand(g, dict(g, first=first))

    def test_its_copy_from_before_pruned_the_runs_own_record_shows_the_save(self):
        """engine.backup keeps 20 copies: the one from before the Dec 21 save is gone. The run's record holds each
        cue before and after it; with the grid as the deck analysed it, that's the same save."""
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was, before=False, grid=self.plain())
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual(([x["rel"] for x in p["deck"]], p["deck"][0]["fix"]), (["dbi.mp3"], was["dbi.mp3"]))
        self.assertEqual({b["what"] for b in p["deck"][0]["back"]}, {"27 ms later"})

    def test_a_copy_from_before_the_crate_last_set_the_song_leaves_it_to_the_runs_record(self):
        """Paper Planes (Dec 22): the one copy kept from before the save is older than The Crate's last cues on the
        song (Dec 15: its cues not named yet, or elsewhere): not the song as the run found it, so the run's own record
        shows the save. A copy that is the song as the run found it, but under another grid: never."""
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was, before=False, grid=self.plain())
        stale = self.path("dj-backups/LEXAR-m-20261215-223900.db")
        for pads in ({k[4:]: (f"Cue {cues.letter(k) + 1}", self.pos(v["ms"])) for k, v in was["dbi.mp3"].items()},
                     {k[4:]: (v["name"], self.pos(v["ms"] - 4000)) for k, v in was["dbi.mp3"].items()}):
            self.copy("20261215-223900", {"dbi.mp3": pads})
            p = cuemend.plan(self.dir, smart=False, fresh=True)
            self.assertEqual([(x["rel"], x["fix"]) for x in p["deck"]], [("dbi.mp3", was["dbi.mp3"])])
            self.assertEqual(p["deck"][0]["back"][0]["what"], "27 ms later")
            cuemend.note(self.dir, deck_proof=None)
            os.remove(stale)
        self.copy("20261220-014500", self.saved(was)[1])  # (as the run found it, its grid another)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_every_cue_later_by_just_its_mp3s_start_between_two_copies_is_the_main_lists(self):
        """A re-save of every cue 51 ms later (the MP3's start) with both copies kept: the run's own list puts it
        back; no deck save is kept for it, so none is offered once the run is pruned."""
        four = {f"hot:{c}": {"ms": 10000 * (i + 1), "name": c, "color": RED} for i, c in enumerate("ABCD")}
        self.deck_run({"dbi.mp3": self.dbi(), "pp.mp3": four}, by={"pp.mp3": round(51 * self.RATE / 1000)})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual(([x["rel"] for x in p["deck"]], [x["rel"] for x in p["songs"]]), (["dbi.mp3"], ["pp.mp3"]))
        self.assertEqual(sorted(cues.load(self.path(cuemend.FILE), {})["deck_proof"][RUN]), ["dbi.mp3"])

    def test_a_cue_mend_json_that_wont_read_is_never_written_over(self):
        """plan() runs on every look at the page: a cue-mend.json cut off mid-write stays as it is (what he hid or
        left out kept for a fix by hand); the next gray X keeps it aside as cue-mend.json.bad."""
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was)
        path, bad = self.path(cuemend.FILE), '{"hidden": ["2026-12-01 10:00:00"], "left": {"2026-12-0'
        with open(path, "w") as f:
            f.write(bad)
        self.assertEqual(cuemend.plan(self.dir, smart=False)["deck"][0]["fix"], was["dbi.mp3"])
        with open(path) as f:
            self.assertEqual(f.read(), bad)
        cuemend.hide(self.dir, RUN)
        with open(path + ".bad") as f:
            self.assertEqual(f.read(), bad)
        self.assertEqual(cues.load(path, {})["hidden"], [RUN])
        with open(path, "w") as f:  # (a second one: never over the first)
            f.write("{cut off")
        cuemend.hide(self.dir, RUN)
        for name, had in ((".bad", bad), (".bad2", "{cut off")):
            with open(path + name) as f:
                self.assertEqual(f.read(), had)

    def test_a_cue_mend_json_that_cant_be_opened_is_kept_whole_and_the_x_still_works(self):
        path, had = self.path(cuemend.FILE), '{"hidden": ["2026-12-01 10:00:00"]}'
        with open(path, "w") as f:
            f.write(had)
        os.chmod(path, 0)
        cuemend.hide(self.dir, RUN)
        self.assertEqual(cues.load(path, {})["hidden"], [RUN])
        os.chmod(path + ".bad", 0o644)
        with open(path + ".bad") as f:
            self.assertEqual(f.read(), had)

    def test_with_no_copy_before_it_a_grid_moved_or_unread_or_no_copy_at_all_offers_nothing(self):
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was, before=False, grid=self.plain(0.25))  # (a grid he moved on a deck)
        self.assertIsNone(cuemend.plan(self.dir, smart=False))
        after = self.path("dj-backups/LEXAR-m-20261221-160000.db")
        os.remove(after)
        self.copy("20261221-160000", self.saved(was)[2], grid=b"grid")  # (a grid that can't be read: no proof)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        os.remove(after)  # (and no copy of the library at all)
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_from_its_record_only_one_move_of_them_all_by_a_deck_and_not_its_mp3s_start(self):
        """With only the run's record: a fine-tune of one cue, two cues by two amounts, every cue 51 ms later (a
        re-save, the main list's), every cue 100 ms earlier (a hand, more than a deck moves them): none here."""
        four = {f"hot:{c}": {"ms": 10000 * (i + 1), "name": c, "color": RED} for i, c in enumerate("ABCD")}
        three = {k: four[k] for k in ("hot:A", "hot:B", "hot:C")}
        ms = lambda n: round(n * self.RATE / 1000)  # noqa: E731  (n ms in samples)
        was = {"dbi.mp3": self.dbi(), "moved.mp3": four, "later.mp3": four, "pp.mp3": three, "two.mp3": four}
        self.deck_run(was, before=False, grid={r: self.plain() for r in was},
                      by={"moved.mp3": {"hot:A": None, "hot:B": self.SAVE, "hot:C": None, "hot:D": None},
                          "later.mp3": {"hot:A": self.SAVE, "hot:B": -1800, "hot:C": self.SAVE, "hot:D": -1800},
                          "pp.mp3": ms(51), "two.mp3": -ms(100)})
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual([x["rel"] for x in p["deck"]], ["dbi.mp3"])

    def test_a_songs_first_cue_held_at_its_start_moves_back_with_the_rest(self):
        """Don't Believe It (Dec 21): A at 44 ms read in at the song's start (25 ms on a Prime 4: 51 less 27), the
        rest 27 ms earlier; Bass Down Low's only two, its A at the start too, beside it: both, from the record."""
        dbi = {**self.dbi(), "hot:A": {"ms": 44, "name": "1.1 Bars", "color": RED}}
        two = {"hot:A": {"ms": 39, "name": "1.1Bars"}, "hot:C": {"ms": 28839, "name": "Drop", "color": RED}}
        now = self.deck_run({"dbi.mp3": dbi, "two.mp3": two}, before=False,
                            grid={"dbi.mp3": self.plain(), "two.mp3": self.plain()})
        self.assertEqual((now["dbi.mp3"]["hot:A"]["ms"], now["two.mp3"]["hot:A"]["ms"]), (51, 51))
        deck = cuemend.plan(self.dir, smart=False)["deck"]
        self.assertEqual([(x["rel"], x["fix"]) for x in deck], [("dbi.mp3", dbi), ("two.mp3", two)])

    def test_once_worked_out_no_pruning_drops_it(self):
        """The save is kept in cue-mend.json the first time it's worked out: the copies pruned after, and then the
        run itself (the history keeps 50), it is still offered, and still goes back ticked."""
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was)
        self.assertEqual(len(cuemend.plan(self.dir, smart=False)["deck"]), 1)
        self.assertIn("dbi.mp3", cues.load(self.path(cuemend.FILE), {})["deck_proof"][RUN])
        for f in os.listdir(self.path("dj-backups")):
            os.remove(os.path.join(self.path("dj-backups"), f))
        self.assertEqual(cuemend.plan(self.dir, smart=False, fresh=True)["deck"][0]["fix"], was["dbi.mp3"])
        runs = cues.load(self.path("cues-history.json"), [])
        cues.save(self.path("cues-history.json"), [r for r in runs if r["time"] != RUN])  # (pruned from the front)
        p = cuemend.plan(self.dir, smart=False, fresh=True)
        self.assertEqual((p["run"], p["songs"], [x["fix"] for x in p["deck"]]), (RUN, [], [was["dbi.mp3"]]))
        self.assertEqual(self.mend(h=cuemend.digest(p), take=["dbi.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("dbi.mp3"), was["dbi.mp3"])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_a_kept_save_left_unticked_or_its_run_hidden_is_not_offered_again(self):
        was = {"dbi.mp3": self.dbi()}
        self.deck_run(was)
        cuemend.plan(self.dir, smart=False)
        runs = cues.load(self.path("cues-history.json"), [])
        cues.save(self.path("cues-history.json"), [r for r in runs if r["time"] != RUN])
        self.assertEqual(self.mend(h=cuemend.digest(cuemend.plan(self.dir, smart=False, fresh=True))),
                         ("Nothing to put back.", False))
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))
        cuemend.note(self.dir, deck_left=None, hidden=[RUN])
        self.assertIsNone(cuemend.plan(self.dir, smart=False, fresh=True))

    def test_a_copy_of_another_library_is_not_one_to_go_back_to(self):
        was = {"dbi.mp3": self.dbi()}
        now, b4, af = self.saved(was)
        self.seed(was)
        self.copy("20261220-014500", b4, uuid="another USB's")
        self.copy("20261221-160000", af)
        self.hurt(now)
        self.assertIsNone(cuemend.plan(self.dir, smart=False))

    def test_a_cue_set_since_stays_and_the_rest_go_back(self):
        was = {"dbi.mp3": self.dbi()}
        now = self.deck_run(was)
        b = {"ms": 70000, "name": "my B", "color": RED}
        self.put(self.mac, "dbi.mp3", {**now["dbi.mp3"], "hot:B": b})
        cues.sync(self.dir, self.src, self.usb, rels=["dbi.mp3"], is_open=lambda: False, keep=True)
        song = cuemend.plan(self.dir, smart=False, fresh=True)["deck"][0]
        self.assertEqual(set(song["fix"]), {"hot:A", "hot:C", "hot:D"})
        self.assertTrue(self.mend(take=["dbi.mp3"])[1])
        self.assertEqual(self.truth("dbi.mp3"), {**was["dbi.mp3"], "hot:B": b})

    def test_beside_its_own_list_a_song_gets_the_cues_it_kept_as_they_were_in_one(self):
        """Paper Planes (Dec 21): A a deck's re-save in the list, B to D the save's move it kept as his; in the
        group with just B to D, ticked or not apart from the list, one song, one Undo."""
        a = {"ms": 55, "name": "1.1Bars"}
        was = {"pp.mp3": {"hot:A": a, **{k: v for k, v in self.dbi().items() if k != "hot:A"}}}
        now = self.deck_run(was)
        p = cuemend.plan(self.dir, smart=False)
        self.assertEqual(p["n"], 1)
        self.assertEqual(([x["fix"] for x in p["songs"]], p["songs"][0]["yours"]), ([{"hot:A": a}], "Dec 21"))
        self.assertEqual([b["key"] for b in p["songs"][0]["back"]], ["hot:A"])  # (B to D shown once: below)
        self.assertEqual(set(p["deck"][0]["fix"]), {"hot:B", "hot:C", "hot:D"})
        self.assertNotEqual(cuemend.digest(p), cuemend.digest({**p, "deck": []}))
        self.assertEqual(cuemend.digest({**p, "deck": []}), cuemend.digest({k: v for k, v in p.items() if k != "deck"}))

        self.assertTrue(self.mend(h=cuemend.digest(p))[1])  # (the group unticked: A alone)
        self.assertEqual(self.truth("pp.mp3"), {**now["pp.mp3"], "hot:A": a})
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        p = cuemend.plan(self.dir, smart=False, fresh=True)  # (undone: the list again, the group left out for it)
        self.assertEqual(([x["rel"] for x in p["songs"]], p["deck"]), (["pp.mp3"], []))

    def test_both_ticked_it_is_one_song_with_both(self):
        a = {"ms": 55, "name": "1.1Bars"}
        was = {"pp.mp3": {"hot:A": a, **{k: v for k, v in self.dbi().items() if k != "hot:A"}}}
        now = self.deck_run(was)
        self.assertEqual(self.mend(take=["pp.mp3"]), ("Cues put back on 1 song", True))
        self.assertEqual(self.truth("pp.mp3"), was["pp.mp3"])
        cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, at=cuemend.status(self.dir, False)["at"])
        self.assertEqual(self.truth("pp.mp3"), now["pp.mp3"])

    def test_its_song_left_out_of_the_list_and_the_group_ticked_gets_the_groups_alone(self):
        a = {"ms": 55, "name": "1.1Bars"}
        was = {"pp.mp3": {"hot:A": a, **{k: v for k, v in self.dbi().items() if k != "hot:A"}}}
        now = self.deck_run(was)
        self.assertTrue(self.mend(skip=["pp.mp3"], take=["pp.mp3"])[1])
        self.assertEqual(self.truth("pp.mp3"), {**was["pp.mp3"], "hot:A": now["pp.mp3"]["hot:A"]})



class Page(unittest.TestCase):
    """The page's Put them back, its Undo and its X (app.cue_mend_post): never with rekordbox or Engine DJ open,
    never on a list other than the one the confirm showed."""
    def setUp(self):
        import app
        self.app, self.tmp = app, tempfile.TemporaryDirectory()
        self.started, self.procs = [], []
        self.plan = {"run": RUN, "songs": [{"rel": "bones.mp3", "fix": {"hot:A": {"ms": 62}}, "fill": [], "order": False}]}
        self.patches = [mock.patch.object(app, "DIR", self.tmp.name),
                        mock.patch.object(app.subprocess, "Popen", lambda *a, **k: self.started.append(a[0]) or
                                          self.procs.append(mock.Mock(pid=os.getpid(), returncode=0,
                                                                      communicate=lambda: ("", ""))) or self.procs[-1]),
                        mock.patch.object(cuemend, "plan", lambda d, s=True, **k: self.plan),
                        mock.patch.object(app.subprocess, "run", lambda *a, **k: self.started.append(a[0])),
                        mock.patch.object(cuemend, "status", lambda d, s=True: {"run": RUN, "date": "Dec 21", "n": 3}),
                        mock.patch.object(app.dj, "options", lambda d: {"smartCues": "on"})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def post(self, body, open_=()):
        with mock.patch.object(self.app, "apps_open", lambda: set(open_)):
            return self.app.cue_mend_post(body)

    def test_never_with_rekordbox_or_engine_dj_open(self):
        for app_name in ("rekordbox", "Engine DJ"):
            self.assertIn("Close rekordbox and Engine DJ first", self.post({"go": RUN}, [app_name]))
            self.assertIn("Close rekordbox and Engine DJ first", self.post({"undo": "2026-12-22 10:00:00"}, [app_name]))
        self.assertEqual(self.started, [])

    def test_only_the_list_the_confirm_showed(self):
        h = cuemend.digest(self.plan)
        self.assertIn("The list changed", self.post({"go": "2026-12-20 09:00:00", "h": h}))
        self.assertIn("The list changed", self.post({"go": RUN}))
        self.assertIn("The list changed", self.post({"go": RUN, "h": cuemend.digest({**self.plan, "songs": []})}))
        self.assertEqual(self.started, [])
        self.assertIsNone(self.post({"go": RUN, "h": h, "skip": ["ygm.mp3"]}))
        self.assertEqual(self.started[0][-1], "--cue-mend")
        self.assertEqual(json.loads(self.procs[0].stdin.write.call_args[0][0]), {"h": h, "skip": ["ygm.mp3"], "take": []})
        self.assertIsNone(self.post({"go": RUN, "h": h, "take": ["dbi.mp3", 3]}))  # (the deck's group he ticked)
        self.assertEqual(json.loads(self.procs[1].stdin.write.call_args[0][0]), {"h": h, "skip": [], "take": ["dbi.mp3"]})
        self.assertEqual(cues.load(os.path.join(self.tmp.name, cuemend.FILE), {})["doing"]["n"], 3)  # (under way at once)

    def test_the_x_hides_it(self):
        self.assertIsNone(self.post({"hide": RUN}))
        self.assertEqual(cues.load(os.path.join(self.tmp.name, cuemend.FILE), {})["hidden"], [RUN])


if __name__ == "__main__":
    unittest.main()
