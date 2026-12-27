"""The one-time redo of smart cues still as The Crate put them (smartedit.redo_due, smartcues.rerun, cues.smart_lock):
yours (set by you anywhere, or The Crate's that you moved or renamed on a deck or the page) never change. Run with the
private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cue_redo

Libraries are in memory (test_smartcues.Fake): nothing of yours is read or written."""
import json, os, tempfile, time, unittest

import cues, smartcues, smartedit
from test_smartcues import Fake, fake_apply

BAR, DOWN = 4 * 60 / 128.0, 0.05
at = lambda b: round(DOWN + (b - 1) * BAR, 3)  # noqa: E731  (where bar b starts, in seconds)
OLD = [{"s": at(1), "label": "Intro"}, {"s": at(13), "label": "Build-up"}, {"s": at(17), "label": "Drop"},
       {"s": at(49), "label": "Breakdown"}]


class Redo(unittest.TestCase):
    def setUp(self):
        smartedit.REDO_ON_DECK = True  # (the old redo of songs on a deck, kept under test for Undo: smartedit.on_deck)
        self.addCleanup(setattr, smartedit, "REDO_ON_DECK", False)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.src = self.tmp.name, os.path.join(self.tmp.name, "lib")
        os.makedirs(self.src)
        self.rels = ["mix.mp3", "his.mp3", "pure.mp3"]
        for n in self.rels:
            open(os.path.join(self.src, n), "wb").close()
        self.old = cues.gather, cues.apply, smartcues.points
        cues.apply = fake_apply
        self.new = [{"s": at(1), "label": "Intro"}, {"s": at(9), "label": "Build-up"}, {"s": at(17), "label": "Drop"},
                    {"s": at(41), "label": "Breakdown"}]
        smartcues.points = lambda path, pssi=None, step=None, **k: {
            "points": [dict(p) for p in self.new], "bar": round(BAR, 4), "lead": 0, "from": "sound",
            "down": DOWN}

    def tearDown(self):
        cues.gather, cues.apply, smartcues.points = self.old
        self.tmp.cleanup()

    def sync(self, places, keep=True, smart="all"):
        cues.gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
        return cues.sync(self.dir, self.src, "", rels=self.rels, smart=smart, keep=keep, is_open=lambda: False,
                         bars=True)

    def placed(self, keep=True, old=OLD):
        """Every song cued by an earlier version (before the redo): The Crate's cues on rekordbox and the USB."""
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in old], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        usb = Fake("usbdb@X", "usbdb", {r: {} for r in self.rels})
        self.sync([mac, usb], keep)
        return mac, usb

    def due(self):
        """As every song was before this version: cued, not redone yet."""
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song.pop("re", None)
        smartcues.save(self.dir, data)

    def by_name(self, place, rel):
        return {v["name"]: v["ms"] for v in place.cues(rel).values() if v}

    def test_only_untouched_crate_cues_move_and_the_usb_gets_them(self):
        mac, usb = self.placed()
        # mix.mp3: you moved The Crate's Drop on the USB and renamed its Breakdown in rekordbox
        k = next(k for k, v in usb.cues("mix.mp3").items() if v["name"].startswith("Drop"))
        usb.have["mix.mp3"]["cues"][k] = dict(usb.cues("mix.mp3")[k], ms=int(at(18) * 1000))
        self.sync([mac, usb])  # (the edits come in first)
        m = next(k for k, v in mac.cues("mix.mp3").items() if v["name"].startswith("Breakdown"))
        mac.have["mix.mp3"]["cues"][m] = dict(mac.cues("mix.mp3")[m], name="vocal")
        self.sync([mac, usb])
        # his.mp3: every cue The Crate put, you changed
        for v in mac.have["his.mp3"]["cues"].values():
            v["name"] = "my " + v["name"]
        self.sync([mac, usb])
        self.due()
        data = smartcues.load(self.dir)
        self.assertTrue(all(smartedit.redo_due(s) for s in data["songs"].values() if s is not data["songs"]["his.mp3"]))
        his_before = json.dumps({p.name: p.cues("his.mp3") for p in (mac, usb)}, sort_keys=True)
        his_song = json.dumps(data["songs"]["his.mp3"], sort_keys=True)
        mix_before = {p.name: dict(p.cues("mix.mp3")) for p in (mac, usb)}
        self.assertFalse(smartedit.redo_due({**data["songs"]["his.mp3"], "put": []}))
        self.new.append({"s": at(65), "label": "Outro"})  # (a part it hadn't had: only a song with none of yours gets it)
        self.sync([mac, usb])
        for p in (mac, usb):  # your Drop move and your Breakdown name stay as you set them, everywhere they were
            got = p.cues("mix.mp3")
            drop = [v for v in got.values() if v["name"].startswith("Drop")]
            self.assertEqual(len(drop), 1, (p.name, got))
            self.assertEqual(drop[0]["ms"], int(at(18) * 1000) if p is usb else mix_before["mac"][
                next(k for k, v in mix_before["mac"].items() if v["name"].startswith("Drop"))]["ms"])
            self.assertIn("vocal", {v["name"] for v in got.values()}) if p is mac else None
            names = self.by_name(p, "mix.mp3")
            bu = [n for n in names if n.startswith("Build-up")]
            self.assertEqual([names[n] for n in bu], [int(at(9) * 1000)], (p.name, names))  # moved: 13.1 to 9.1
            self.assertIn("Build-up (9.1)", names)
        self.assertEqual(json.dumps({p.name: p.cues("his.mp3") for p in (mac, usb)}, sort_keys=True), his_before)
        after = smartcues.load(self.dir)["songs"]
        self.assertEqual(json.dumps({k: v for k, v in after["his.mp3"].items() if k not in ("re", "rst")}, sort_keys=True),
                         json.dumps({k: v for k, v in json.loads(his_song).items() if k != "re"}, sort_keys=True))
        for p in (mac, usb):  # pure.mp3, all The Crate's: moved on both libraries
            names = self.by_name(p, "pure.mp3")
            self.assertEqual(names.get("Build-up (9.1)"), int(at(9) * 1000), (p.name, names))
            self.assertEqual(names.get("Breakdown (41.1)"), int(at(41) * 1000), (p.name, names))
            self.assertNotIn("Build-up (13.1)", names)
            self.assertEqual(names.get("Outro (65.1)"), int(at(65) * 1000), (p.name, names))
            self.assertNotIn("Outro (65.1)", self.by_name(p, "mix.mp3"))
        self.assertFalse(any(smartedit.redo_due(s) for s in after.values()))
        before = {p.name: {r: dict(p.cues(r)) for r in self.rels} for p in (mac, usb)}
        self.new = [{"s": at(5), "label": "Drop"}]  # (worked out differently later: done once, not again)
        self.sync([mac, usb])
        self.assertEqual({p.name: {r: dict(p.cues(r)) for r in self.rels} for p in (mac, usb)}, before)

    def test_a_redo_puts_the_crates_pads_in_song_order(self):
        """FIXION's "6 Foot 7 Foot" (Dec 19): the redo's new Build-up 1 went on the pad after the last one, Drop 1
        staying on B. After a redo The Crate's pads read in song order, on every library, kept or not kept in step;
        a cue of yours keeps its pad."""
        for keep in (True, False):
            with self.subTest(keep=keep):
                old = [{"s": at(1), "label": "Intro"}, {"s": at(17), "label": "Drop"}, {"s": at(49), "label": "Breakdown"}]
                mac, usb = self.placed(keep, old)
                for p in (mac, usb):
                    self.assertEqual(self.pads(p, "pure.mp3"), [("A", at(1)), ("B", at(17)), ("C", at(49))])
                    p.have["his.mp3"]["cues"]["hot:H"] = {"ms": int(at(25) * 1000), "name": "vocal"}  # (yours)
                self.due()
                self.sync([mac, usb], keep)
                for p in (mac, usb):
                    self.assertEqual(self.pads(p, "pure.mp3"), [("A", at(1)), ("B", at(9)), ("C", at(17)),
                                                                ("D", at(41))], p.name)
                    self.assertEqual(self.pads(p, "his.mp3")[-1], ("H", at(25)))
                    self.assertEqual(self.pads(p, "his.mp3")[:3], [("A", at(1)), ("B", at(17)), ("C", at(41))])
                self.tearDown()
                self.setUp()

    def test_serato_keeps_the_pads_of_a_song_you_set_in_the_cue_editor(self):
        """A redo in the same run as pads you set in the Cue Editor: Serato's copy isn't put in song order for that
        song either, as rekordbox's and the USB's aren't (your pads go on as you set them)."""
        import cueedit
        for keep in (True, False):
            with self.subTest(keep=keep):
                self.serato_order(keep, cueedit)
                self.tearDown()
                self.setUp()

    def serato_order(self, keep, cueedit):
        mac, usb = self.placed(keep)
        self.due()
        cueedit._write(self.dir, {"pure.mp3": {"t": 1.0, "base": {}, "cues": {"hot:H": {"ms": 150000, "name": "mine"}}}})
        seen, was = [], cues.smart_serato
        cues.smart_serato = lambda *a, **k: seen.append(set(k.get("order", a[12] if len(a) > 12 else ())))
        try:
            self.sync([mac, usb], keep)
        finally:
            cues.smart_serato = was
        self.assertTrue(seen)
        for order in seen:
            self.assertNotIn("pure.mp3", order)
            self.assertIn("mix.mp3", order)

    def pads(self, place, rel):
        return [(k[4:], round(v["ms"] / 1000, 3)) for k, v in sorted(place.cues(rel).items())
                if v and k.startswith("hot:")]

    def test_a_song_all_yours_is_left_byte_for_byte(self):
        mac, usb = self.placed()
        for p in (mac, usb):
            for v in p.have["his.mp3"]["cues"].values():
                v["ms"] += 700  # (each one moved on its deck)
        self.sync([mac, usb])
        self.due()
        song = json.dumps(smartcues.load(self.dir)["songs"]["his.mp3"], sort_keys=True)
        decks = json.dumps({p.name: p.cues("his.mp3") for p in (mac, usb)}, sort_keys=True)
        self.sync([mac, usb])
        self.assertEqual(json.dumps({p.name: p.cues("his.mp3") for p in (mac, usb)}, sort_keys=True), decks)
        got = smartcues.load(self.dir)["songs"]["his.mp3"]
        self.assertEqual(got.pop("re"), smartedit.VERSION)
        self.assertEqual(got.pop("rst"), "")  # (looked at with the built-in style: smartedit.older)
        self.assertEqual(json.dumps(got, sort_keys=True), song)

    def test_a_cue_of_his_moved_by_an_older_version_stays(self):
        """A song all his whose Crate cues an older version moved (they carry "was"), each moved by him a little, so
        next to it on the decks: not taken off as a cue moved onto one of his would be (cues.smart_clear)."""
        mac, usb = self.placed()
        for p in (mac, usb):
            for v in p.have["his.mp3"]["cues"].values():
                v["ms"] += 700  # (each one moved a little on its deck: his, and within a bar of where it was)
        self.sync([mac, usb])
        data = smartcues.load(self.dir)
        song = data["songs"]["his.mp3"]
        for p in song["points"]:
            p["was"] = [[p["s"] - 8 * BAR, p["label"]]]
        song["moved"] = song["rev"]  # (as a work-out leaves it: the moves are The Crate's)
        smartcues.save(self.dir, data)
        self.due()
        before = smartcues.load(self.dir)["songs"]["his.mp3"]
        self.sync([mac, usb])
        got = smartcues.load(self.dir)["songs"]["his.mp3"]
        self.assertEqual(got.pop("re"), smartedit.VERSION)
        self.assertEqual(got.pop("rst"), "")  # (looked at with the built-in style: smartedit.older)
        self.assertEqual(json.dumps(got, sort_keys=True), json.dumps(before, sort_keys=True))

    def test_every_crate_cue_moved_in_one_library_makes_them_all_his(self):
        """He moved every one of The Crate's cues on the USB (a bar later), or in rekordbox, or dragged one and took
        the rest off, or renamed them all (moved too: the last sync shows that library had them): no library still shows them all as The Crate put them, so none is The Crate's to move; his
        times and The Crate's old names stay on every library (a redo once renamed them where he'd moved them)."""
        for where, how in (("usb", "moved"), ("mac", "moved"), ("usb", "one moved, rest off"), ("mac", "renamed"),
                           ("usb", "moved and renamed")):
            with self.subTest(where=where, how=how):
                self.tearDown(), self.setUp()
                mac, usb = self.placed()
                self.due()  # (the redo is due when he edits: the next run is the redo)
                p = usb if where == "usb" else mac
                keys = sorted(k for k, v in p.cues("pure.mp3").items() if v)
                old = {k: dict(v) for k, v in p.cues("pure.mp3").items() if v}
                for i, k in enumerate(keys):
                    if how == "renamed":
                        p.have["pure.mp3"]["cues"][k] = dict(old[k], name=f"mine {i}")
                    elif how == "moved and renamed":
                        p.have["pure.mp3"]["cues"][k] = dict(old[k], ms=old[k]["ms"] + int(BAR * 1000), name=f"mine {i}")
                    elif how == "moved" or i == 0:
                        p.have["pure.mp3"]["cues"][k] = dict(old[k], ms=old[k]["ms"] + int(BAR * 1000))
                    else:
                        p.have["pure.mp3"]["cues"].pop(k)
                his = {k: (v["ms"], v["name"]) for k, v in p.cues("pure.mp3").items() if v}
                self.new.append({"s": at(65), "label": "Outro"})  # (a new part: no fill on a song all his)
                self.sync([mac, usb])
                got = {k: (v["ms"], v["name"]) for k, v in p.cues("pure.mp3").items() if v}
                self.assertEqual({k: got.get(k) for k in his}, his)  # (his times, The Crate's old names)
                for q in (mac, usb):
                    names = self.by_name(q, "pure.mp3")
                    self.assertFalse({"Build-up (9.1)", "Breakdown (41.1)", "Outro (65.1)"} & set(names),
                                     (q.name, names))
                self.sync([mac, usb])  # (and it stays so)
                self.assertEqual({k: (v["ms"], v["name"]) for k, v in p.cues("pure.mp3").items() if v and k in his},
                                 his)

    def test_the_redo_waits_while_rekordbox_is_open(self):
        """rekordbox open on this Mac: no song is redone (so no library takes a move rekordbox can't), with smart cues
        set for every song too; once it's closed, they are. With no rekordbox on this Mac, they're redone too."""
        mac, usb = self.placed()
        self.due()
        shut = Fake("mac", "mac", {r: dict(mac.cues(r)) for r in self.rels}, writable=False)
        shut.file = mac.file
        self.sync([shut, usb])
        self.assertIn("Build-up (13.1)", self.by_name(usb, "pure.mp3"))
        self.assertTrue(smartedit.redo_due(smartcues.load(self.dir)["songs"]["pure.mp3"]))
        self.sync([mac, usb])
        self.assertIn("Build-up (9.1)", self.by_name(usb, "pure.mp3"))
        self.tearDown(), self.setUp()
        mac, usb = self.placed()
        self.due()
        self.sync([usb])
        self.assertIn("Build-up (9.1)", self.by_name(usb, "pure.mp3"))

    def test_a_cue_taken_off_on_the_page_stays_off(self):
        """He took The Crate's Breakdown off on the page: the redo that hears it again doesn't put it back, and his
        song gets no new part on an empty pad."""
        mac, usb = self.placed()
        self.due()
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        pid = next(p["id"] for p in smartedit.ids(song) if p["label"] == "Breakdown")
        smartedit.apply(data, [{"op": "delete", "f": "pure.mp3", "id": pid}])
        smartcues.save(self.dir, data)
        self.new.append({"s": at(65), "label": "Outro"})
        for _ in range(2):
            self.sync([mac, usb])
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertFalse([n for n in names if n.startswith(("Breakdown", "Outro"))], (p.name, names))

    def test_a_cue_taken_off_before_cut_was_kept_stays_off(self):
        """Taken off on the page before this version (only "gone" kept it): the redo that hears it again still
        doesn't put it back."""
        mac, usb = self.placed()
        self.due()
        data = smartcues.load(self.dir)
        song = data["songs"]["pure.mp3"]
        pid = next(p["id"] for p in smartedit.ids(song) if p["label"] == "Breakdown")
        smartedit.apply(data, [{"op": "delete", "f": "pure.mp3", "id": pid}])
        song.pop("cut")
        smartcues.save(self.dir, data)
        for _ in range(2):
            self.sync([mac, usb])
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertFalse([n for n in names if n.startswith("Breakdown")], (p.name, names))
        new = Fake("usbdb@Y", "usbdb", {r: {} for r in self.rels})  # (nor on a deck plugged in later, Codex)
        self.sync([mac, usb, new], keep=False)
        self.assertFalse([n for n in self.by_name(new, "pure.mp3") if n.startswith("Breakdown")])
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        self.assertFalse([p for p in smartedit.ids(song) if p["label"].startswith("Breakdown")])

    def test_a_cue_taken_off_on_the_page_goes_off_a_usb_with_no_names(self):
        """A USB with only its analysis files (no names on its cues): The Crate's Breakdown taken off on the page
        goes off it too, and the run goes through (Codex)."""
        smartcues.save(self.dir, {"songs": {"pure.mp3": {"points": [dict(p) for p in OLD], "bar": round(BAR, 4),
                                                         "lead": 0, "down": DOWN, "v": smartcues.VERSION, "size": 0,
                                                         "rb": False}}, "since": 0})
        mac = Fake("mac", "mac", {"pure.mp3": {}})
        mac.file = os.path.join(self.dir, "master.db")
        dat = Fake("usbanlz@X", "usbanlz", {"pure.mp3": {}})
        self.rels = ["pure.mp3"]
        self.sync([mac, dat])
        ms = cues.smart_clock("usbanlz", "pure.mp3", 0)(at(49))
        self.assertIn(ms, [v["ms"] for v in dat.cues("pure.mp3").values() if v])
        for k, v in dat.have["pure.mp3"]["cues"].items():
            dat.have["pure.mp3"]["cues"][k] = {"ms": v["ms"]}  # (as its DAT file has them: no names, no colours)
        data = smartcues.load(self.dir)
        pid = next(p["id"] for p in smartedit.ids(data["songs"]["pure.mp3"]) if p["label"] == "Breakdown")
        smartedit.apply(data, [{"op": "delete", "f": "pure.mp3", "id": pid}])
        smartcues.save(self.dir, data)
        self.sync([mac, dat])
        self.assertNotIn(ms, [v["ms"] for v in dat.cues("pure.mp3").values() if v])
        self.assertFalse([n for n in self.by_name(mac, "pure.mp3") if n.startswith("Breakdown")])

    def test_a_cue_made_a_loop_on_the_deck_is_yours(self):
        """The Crate's Build-up cue turned into a saved loop on the deck is his: the redo leaves it where it is, both
        when cues are kept apart and when they're kept in step (Codex)."""
        for keep in (False, True):
            with self.subTest(keep=keep):
                self.dir = tempfile.mkdtemp(dir=self.tmp.name)
                mac, usb = self.placed(keep)
                key = next(k for k, v in mac.cues("pure.mp3").items() if v and v.get("name", "").startswith("Build"))
                loop = dict(mac.cues("pure.mp3")[key])
                loop["end"] = loop["ms"] + 8000
                mac.have["pure.mp3"]["cues"][key] = loop
                song = smartcues.load(self.dir)["songs"]["pure.mp3"]
                truth = {key: loop} if keep else {}
                pid = next(p["id"] for p in smartedit.ids(song) if p["label"] == "Build-up")
                self.assertIn(pid, cues.smart_lock("pure.mp3", song, [mac, usb], truth))

    def test_undo_puts_back_the_redo_on_engines_own_mp3_cues(self):
        """An MP3 whose start on Engine DJ isn't measured yet keeps its cues apart there: the redo moving them is in
        the history, and Undo puts them back (Codex)."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed()
        eng = Fake("engine@X", "engine", {})
        eng.mp3 = {"pure.mp3": {"cues": {}}}

        def put(places, usb_, writes, backups, problems, is_open):
            done = fake_apply(places, usb_, {n: w for n, w in writes.items() if n != eng.name}, backups, problems,
                              is_open)
            for rel, keys in writes.get(eng.name, {}).items():
                for k, v in keys.items():
                    eng.mp3[rel]["cues"].pop(k, None) if v is None else eng.mp3[rel]["cues"].update({k: v})
            return done | ({eng.name} if eng.name in writes else set())
        cues.apply = put
        self.sync([mac, usb, eng])
        names = lambda: sorted((v.get("name"), v["ms"]) for v in eng.mp3["pure.mp3"]["cues"].values() if v)
        first = names()
        self.assertIn("Build-up (13.1)", [n for n, _ in first])
        self.due()
        self.sync([mac, usb, eng])
        self.assertIn("Build-up (9.1)", [n for n, _ in names()])
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        self.assertEqual(names(), first)

    def test_every_cue_moved_and_renamed_on_one_deck_makes_the_song_his(self):
        """Cues kept apart: he moved and renamed every one of The Crate's cues on the USB. The USB got them (it's in
        the song's record), so they're all his, and the redo leaves rekordbox's as they are too (Codex)."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed(keep=False)
        for k, v in usb.have["pure.mp3"]["cues"].items():
            usb.have["pure.mp3"]["cues"][k] = dict(v, ms=v["ms"] + 3000, name=f"mine {k}")
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        self.assertIn(usb.name, song.get("done") or [])
        self.assertEqual(cues.smart_lock("pure.mp3", song, [mac, usb], {}), smartedit.placed(song))
        before = self.by_name(mac, "pure.mp3")
        self.due()
        self.sync([mac, usb], keep=False)
        self.assertEqual(self.by_name(mac, "pure.mp3"), before)

    def test_his_1_1bars_gets_no_second_one_at_its_spot(self):
        """His own "1.1Bars" on bar 1: The Crate's cue there doesn't become a "1.1 Bars" beside it (one name, spelt
        two ways); it comes off, and his stays (review: GRiZ, FUNKONAUT)."""
        mac, usb = self.placed()
        mac.have["pure.mp3"]["cues"]["hot:H"] = {"ms": int(at(1) * 1000), "name": "1.1Bars"}
        self.sync([mac, usb]), self.sync([mac, usb])
        self.assertIsNone(mac.cues("pure.mp3")["hot:H"].get("color"))  # (his: a sync leaves it as it is)
        self.due()
        self.new[0] = {"s": at(1), "label": "Start"}
        self.sync([mac, usb])
        for p in (mac, usb):
            there = [v["name"] for v in p.cues("pure.mp3").values() if v and abs(v["ms"] - at(1) * 1000) <= 150]
            self.assertEqual(there, ["1.1Bars"], (p.name, p.cues("pure.mp3")))
            self.assertIn("Build-up (9.1)", self.by_name(p, "pure.mp3"))
            self.assertEqual(next(v["color"] for v in p.cues("pure.mp3").values() if v["name"] == "1.1Bars"),
                             "#28e214")  # (the redo gives it the start's green)

    def test_no_crate_cue_of_a_part_within_8_bars_of_his(self):
        """His own Breakdown on 43.1: The Crate's doesn't go to 41.1, two bars from it (review: Disco Lines, Swim)."""
        mac, usb = self.placed()
        mac.have["pure.mp3"]["cues"]["hot:H"] = {"ms": int(at(43) * 1000), "name": "Breakdown (43.1)"}
        self.sync([mac, usb])
        self.due()
        self.sync([mac, usb])
        for p in (mac, usb):
            names = self.by_name(p, "pure.mp3")
            self.assertEqual([n for n in names if n.startswith("Breakdown")], ["Breakdown (43.1)"], (p.name, names))
            self.assertEqual(names["Breakdown (43.1)"], int(at(43) * 1000))
            self.assertIn("Build-up (9.1)", names)

    def test_a_song_on_no_deck_here_waits_for_its_redo(self):
        """Plugged in: another USB without the song, rekordbox away. Its cues can't be read anywhere, so its redo
        waits for a run that can, not marked done (Codex)."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed(keep=False)
        self.due()
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        other = Fake("usbdb@Z", "usbdb", {})
        self.assertIsNone(cues.smart_lock("pure.mp3", song, [other], {}))
        self.sync([other], keep=False)
        self.assertTrue(smartedit.due(smartcues.load(self.dir)["songs"]["pure.mp3"]))
        self.sync([mac, usb], keep=False)
        self.assertIn("Build-up (9.1)", self.by_name(mac, "pure.mp3"))

    def test_a_new_part_filled_in_is_the_crates_at_once(self):
        """The redo's new part, put in the shared cues, counts as The Crate's in that same run: the page doesn't show
        it among his cues (Codex)."""
        self.rels = ["pure.mp3"]
        mac, usb = self.placed()
        self.due()
        self.new.append({"s": at(65), "label": "Outro"})
        self.sync([mac, usb])
        self.assertIn("Outro", " ".join(self.by_name(mac, "pure.mp3")))
        seen = cues.load(os.path.join(self.dir, "cues-seen.json"), {})
        self.assertFalse([c for c in json.dumps(seen).split('"') if c.startswith("Outro")], seen)

    def test_a_song_filled_everywhere_isnt_looked_at_again(self):
        """Once each place has had a redo's new part, later runs don't read the song's Serato tags again (Codex)."""
        mac, usb = self.placed()
        self.due()
        self.new.append({"s": at(65), "label": "Outro"})
        self.sync([mac, usb])
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        self.assertTrue(song.get("fill") and song.get("filled"), song)
        truth = cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"]["pure.mp3"]["truth"]
        cues.smart_refill("pure.mp3", song, [mac, usb], truth, {}, [], True, lambda: self.fail("Serato read"))

    def test_smart_cues_off_moves_them_but_puts_in_no_new_part(self):
        """Smart cues switched off: the redo still moves The Crate's cues, but its new part (Outro) goes on no pad."""
        for keep in (True, False):
            with self.subTest(keep=keep):
                mac, usb = self.placed(keep)
                self.due()
                self.new.append({"s": at(65), "label": "Outro"})
                self.sync([mac, usb], keep, smart="off")
                for p in (mac, usb):
                    names = self.by_name(p, "pure.mp3")
                    self.assertIn("Build-up (9.1)", names)
                    self.assertNotIn("Outro (65.1)", names)
                self.new.pop()

    def test_a_song_added_since_learn_gets_its_groups_style(self):
        import cuelearn
        cuelearn.save_style(self.dir, {"all": {"step": {"full": 2.0}}, "groups": {"bass": {"step": {"full": 4.5}}}})
        old, pts, seen = cuelearn.groups_of, smartcues.points, []
        cuelearn.groups_of = lambda d, s: {r: "bass" for r in self.rels}
        smartcues.points = lambda path, pssi=None, step=None, **k: seen.append(dict(step or {})) or pts(path, pssi, step)
        try:
            smartcues.find(self.dir, self.src, ["pure.mp3"], {})
            smartcues.find(self.dir, self.src, ["mix.mp3"], {})
        finally:
            cuelearn.groups_of, smartcues.points = old, pts
        self.assertEqual([s.get("full") for s in seen], [4.5, 4.5])
        self.assertEqual(cuelearn.load(self.dir)["group_of"]["pure.mp3"], "bass")

    def test_a_replace_after_the_redo_works_the_song_out_afresh(self):
        """The redo's points are kept by his cues, so Replace (smartcues.fresh) doesn't take them for the setter's."""
        mac, usb = self.placed()
        k = next(k for k, v in usb.cues("mix.mp3").items() if v["name"].startswith("Drop"))
        usb.have["mix.mp3"]["cues"][k] = dict(usb.cues("mix.mp3")[k], ms=int(at(18) * 1000))
        self.sync([mac, usb])
        self.due()
        self.sync([mac, usb])
        data = smartcues.load(self.dir)
        data["songs"]["mix.mp3"]["rb"] = True
        smartcues.save(self.dir, data)
        calls, pts = [], smartcues.points
        smartcues.points = lambda *a, **k: calls.append(a) or pts(*a[:3])
        try:
            smartcues.fresh(self.dir, self.src, "mix.mp3")
        finally:
            smartcues.points = pts
        self.assertEqual(len(calls), 1)

    def test_points_from_an_older_version_put_in_are_still_redone(self):
        """A song not cued yet whose points an older version worked out (this run's time ran out before it): put in
        as they are, then redone once, not taken as worked out by this version."""
        for v, due in ((smartedit.VERSION - 1, True), (smartedit.VERSION, False)):
            song = {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0, "down": DOWN, "v": v}
            mac = Fake("mac", "mac", {"pure.mp3": {}})
            cues.smart_place("pure.mp3", song, [mac], {}, {}, [], True)
            song["done"], song["put"] = ["truth"], [p["id"] for p in song["points"]]
            self.assertEqual(smartedit.redo_due(song), due, v)

    def test_a_colour_only_change_is_his(self):
        """He only recoloured The Crate's Build-up on the USB: it's his, so it stays where it is, named as it was."""
        mac, usb = self.placed()
        self.due()
        k = next(k for k, v in usb.cues("pure.mp3").items() if v and v["name"].startswith("Build-up"))
        usb.have["pure.mp3"]["cues"][k] = dict(usb.cues("pure.mp3")[k], color="#28e214")
        self.sync([mac, usb])
        for p in (mac, usb):
            names = self.by_name(p, "pure.mp3")
            self.assertEqual(names.get("Build-up (13.1)"), int(at(13) * 1000), (p.name, names))
            self.assertNotIn("Build-up (9.1)", names)
            self.assertEqual(names.get("Breakdown (41.1)"), int(at(41) * 1000), (p.name, names))  # (the rest move)

    def test_undo_after_a_redo_sticks(self):
        """Undo of the run that redid the songs puts their cues back, takes off the new ones it added, and the next
        runs leave them so: not redone again for this VERSION."""
        mac, usb = self.placed()
        self.due()
        self.new.append({"s": at(65), "label": "Outro"})
        before = {p.name: {r: {k: dict(v) for k, v in p.cues(r).items() if v} for r in self.rels} for p in (mac, usb)}
        self.sync([mac, usb])
        self.assertIn("Build-up (9.1)", self.by_name(usb, "pure.mp3"))
        self.assertIn("Outro (65.1)", self.by_name(usb, "pure.mp3"))
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        back = lambda: {p.name: {r: {k: dict(v) for k, v in p.cues(r).items() if v} for r in self.rels}  # noqa: E731
                        for p in (mac, usb)}
        self.assertEqual(back(), before)
        data = smartcues.load(self.dir)
        self.assertFalse(any(smartedit.due(s) for s in data["songs"].values()))
        for _ in range(2):
            self.sync([mac, usb])
            self.assertEqual(back(), before)

    def test_undo_after_two_redos_puts_back_what_was_there_before_the_first(self):
        """Dec 20: a Redo, then a later run that works the same songs out again (a raised VERSION): Undo of the Redo
        puts back what was there before the first, not just what the newest wrote over."""
        mac, usb = self.placed()
        before = {p.name: {r: {k: dict(v) for k, v in p.cues(r).items() if v} for r in self.rels} for p in (mac, usb)}
        since = int(time.time()) - 1
        self.due()
        self.sync([mac, usb])
        self.new = [{"s": at(1), "label": "Intro"}, {"s": at(5), "label": "Build-up"}, {"s": at(17), "label": "Drop"},
                    {"s": at(33), "label": "Breakdown"}]
        self.due()
        self.sync([mac, usb])
        self.assertIn("Build-up (5.1)", self.by_name(usb, "pure.mp3"))
        cues.undo(self.dir, self.src, "", is_open=lambda: False, only=list(self.rels), since=since)
        back = lambda: {p.name: {r: {k: dict(v) for k, v in p.cues(r).items() if v} for r in self.rels}  # noqa: E731
                        for p in (mac, usb)}
        self.assertEqual(back(), before)
        for _ in range(2):
            self.sync([mac, usb])
            self.assertEqual(back(), before)

    def test_undo_after_a_redo_puts_back_what_it_took_off_and_keeps_your_pad(self):
        """The redo took The Crate's Breakdown off (no such part now) while a pad you set in the Cue Editor went on in
        the same run: Undo puts the Breakdown back everywhere and leaves your pad."""
        import cueedit
        mac, usb = self.placed()
        self.due()
        self.new = [p for p in self.new if p["label"] != "Breakdown"]
        cueedit._write(self.dir, {"pure.mp3": {"t": 1.0, "base": {}, "cues": {"hot:H": {"ms": 150000, "name": "mine"}}}})
        self.sync([mac, usb])
        for p in (mac, usb):
            names = self.by_name(p, "pure.mp3")
            self.assertFalse([n for n in names if n.startswith("Breakdown")], (p.name, names))
            self.assertIn("mine", names)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for p in (mac, usb):
            names = self.by_name(p, "pure.mp3")
            self.assertEqual(names.get("Breakdown (49.1)"), int(at(49) * 1000), (p.name, names))
            self.assertEqual(names.get("mine"), 150000, (p.name, names))
        truth = cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"]["pure.mp3"]["truth"]
        self.assertEqual((truth.get("hot:H") or {}).get("name"), "mine")  # (in the shared cues too, Codex)

    def test_undo_after_a_redo_rekordbox_opened_in_the_middle_of(self):
        """rekordbox opened as the redo was being written: the USB got it, the Mac next run. Undo of that next run
        puts the Mac's back too, the part it took off included (review)."""
        mac, usb = self.placed()
        self.due()
        self.new = [p for p in self.new if p["label"] != "Breakdown"]

        def opened(places, usb_, writes, backups, problems, is_open):
            mac.writable = False
            try:
                return fake_apply(places, usb_, writes, backups, problems, is_open)
            finally:
                mac.writable = True
        cues.apply = opened
        self.sync([mac, usb])
        self.assertIn("Breakdown (49.1)", self.by_name(mac, "pure.mp3"))  # (not written yet)
        self.assertNotIn("Breakdown (49.1)", self.by_name(usb, "pure.mp3"))
        cues.apply = fake_apply
        self.sync([mac, usb])
        names = self.by_name(mac, "pure.mp3")
        self.assertNotIn("Breakdown (49.1)", names)
        self.assertIn("Build-up (9.1)", names)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        names = self.by_name(mac, "pure.mp3")
        self.assertEqual(names.get("Breakdown (49.1)"), int(at(49) * 1000), names)
        self.assertEqual(names.get("Build-up (13.1)"), int(at(13) * 1000), names)
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        self.assertEqual([p["label"] for p in song["points"]], [p["label"] for p in OLD])  # (as before the redo)
        self.assertNotIn("redid", song)
        for _ in range(2):  # (and it sticks: the shared cues went back too, from before the redo's first run, Codex)
            self.sync([mac, usb])
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertEqual(names.get("Build-up (13.1)"), int(at(13) * 1000), (p.name, names))
                self.assertNotIn("Build-up (9.1)", names)
                self.assertEqual(names.get("Breakdown (49.1)"), int(at(49) * 1000), (p.name, names))

    def test_undo_of_a_redo_in_two_runs_says_whose_a_nameless_cue_is(self):
        """The Crate's nameless cue, named on the USB as the redo's first run went out: Undo of the run that finished
        the redo puts it back as it was, and its mark (cues.nameless_note) with it."""
        mac, usb = self.placed()
        path, bare = os.path.join(self.dir, "cues-state.json"), {"ms": 200000, "name": "", "color": ""}
        state = cues.load(path, {})
        t = state["tracks"]["pure.mp3"]
        for d in (t["truth"], t[mac.name], t[usb.name], mac.cues("pure.mp3"), usb.cues("pure.mp3")):
            d["hot:H"] = dict(bare)
        state["nameless"] = {"pure.mp3": {"hot:H": 200000}}
        cues.save(path, state)
        usb.cues("pure.mp3")["hot:H"] = {**bare, "name": "mine"}
        self.due()

        def opened(places, usb_, writes, backups, problems, is_open):
            mac.writable = False
            try:
                return fake_apply(places, usb_, writes, backups, problems, is_open)
            finally:
                mac.writable = True
        cues.apply = opened
        self.sync([mac, usb])
        cues.apply = fake_apply
        self.sync([mac, usb])
        state = cues.load(path, {})
        self.assertEqual(state["tracks"]["pure.mp3"]["truth"]["hot:H"]["name"], "mine")
        self.assertFalse(state.get("nameless"))
        self.assertNotIn("rednames", smartcues.load(self.dir)["songs"]["pure.mp3"])
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        state = cues.load(path, {})
        self.assertEqual(state["tracks"]["pure.mp3"]["truth"]["hot:H"], bare)
        self.assertEqual(state.get("nameless"), {"pure.mp3": {"hot:H": 200000}})

    def test_a_mac_library_there_but_unreadable_holds_the_redo(self):
        """rekordbox's library on this Mac is there but can't be read: not taken for no rekordbox; the redo waits,
        and the problems line says so (review)."""
        mac, usb = self.placed()
        self.due()
        old = cues.mac_open

        def broken(path):
            raise RuntimeError("file is not a database")
        cues.mac_open = broken
        try:
            problems, unread = [], set()
            places, closers, waiting = self.old[0](self.src, "", [], "", lambda: False, problems, unread=unread)
            self.assertEqual((places, unread), ([], {"mac"}))
            self.assertIn("the cue redo waits", problems[0])

            def gather(src, usb_, rels, mac_db, is_open, problems, dir=None, unread=None, **k):
                problems.append("rekordbox on this Mac couldn't be read: x (the cue redo waits until it can be)")
                unread.add("mac")
                return [usb], [], []
            cues.gather = gather
            cues.sync(self.dir, self.src, "", rels=self.rels, smart="all", keep=True, is_open=lambda: False, bars=True)
        finally:
            cues.mac_open = old
        self.assertIn("Build-up (13.1)", self.by_name(usb, "pure.mp3"))  # (not moved)
        self.assertTrue(smartedit.redo_due(smartcues.load(self.dir)["songs"]["pure.mp3"]))

    def test_a_usb_library_there_but_unreadable_holds_the_redo(self):
        """The USB's Engine or rekordbox library is there but can't be read: an edit of yours there can't be seen,
        so the redo waits for it, as with the Mac's (Codex)."""
        mac, usb = self.placed()
        self.due()

        def gather(src, usb_, rels, mac_db, is_open, problems, dir=None, unread=None, **k):
            problems.append("the USB's rekordbox library couldn't be read: x")
            unread.add("usb")
            return [mac], [], []
        cues.gather = gather
        cues.sync(self.dir, self.src, "/nowhere", rels=self.rels, smart="all", keep=True, is_open=lambda: False,
                  bars=True)
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))  # (not moved)
        self.assertTrue(smartedit.redo_due(smartcues.load(self.dir)["songs"]["pure.mp3"]))
        self.sync([mac, usb])  # (read again: redone)
        self.assertIn("Build-up (9.1)", self.by_name(usb, "pure.mp3"))

    def test_a_kept_sticks_run_holds_the_redo(self):
        """A run for a USB kept up to date (FOLLOW) can't see your main USB's cues: the redo waits for it (Codex)."""
        from unittest import mock
        mac, usb = self.placed()
        self.due()
        with mock.patch.object(cues, "FOLLOW", True):
            self.sync([mac, usb])
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))
        self.assertTrue(smartedit.redo_due(smartcues.load(self.dir)["songs"]["pure.mp3"]))

    def test_undo_after_a_redo_with_cues_not_kept_in_step(self):
        """Cues not kept in step (each library on its own): the redo still goes to Undo, and Undo puts it back
        (Codex)."""
        mac, usb = self.placed(keep=False)
        self.due()
        self.sync([mac, usb], keep=False)
        for p in (mac, usb):
            self.assertIn("Build-up (9.1)", self.by_name(p, "pure.mp3"), p.name)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for _ in range(2):
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertEqual(names.get("Build-up (13.1)"), int(at(13) * 1000), (p.name, names))
                self.assertNotIn("Build-up (9.1)", names)
            self.sync([mac, usb], keep=False)

    def test_undo_after_a_redo_with_cues_not_kept_in_step_puts_serato_back_too(self):
        """Cues not kept in step, a Serato USB: the redo moves The Crate's cues in Serato's tags too, and Undo puts
        those back as well (a pad changed in Serato since stays as it is, Codex)."""
        import place, serato
        usb = os.path.join(self.dir, "usb")
        os.makedirs(os.path.join(usb, "_Serato_"))
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        folder = place.folder(usb, self.dir)
        os.makedirs(folder)
        for r in self.rels:
            with open(os.path.join(folder, r), "wb") as f:
                f.write(b"\xff\xfb\x90\x00" + b"\x00" * 4000)
            serato.add_cues(os.path.join(folder, r), {})  # (a tag with spare room, as Serato leaves one)

        def run(places):
            cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
            cues.sync(self.dir, self.src, usb, rels=self.rels, smart="all", keep=False, is_open=lambda: False,
                      bars=True)
        names = lambda r: {v["name"]: v["ms"] for v in serato.cues(os.path.join(folder, r)).values()}  # noqa: E731
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        new, self.new = self.new, [dict(p) for p in OLD]  # (placed by an earlier version: Serato's first)
        run([])
        run([mac])
        before = {r: names(r) for r in self.rels}
        self.assertIn("Build-up (13.1)", before["pure.mp3"])
        self.due()
        self.new = [p for p in new if p["label"] != "Breakdown"]
        run([mac])
        self.assertIn("Build-up (9.1)", names("pure.mp3"))
        self.assertNotIn("Breakdown (49.1)", names("pure.mp3"))
        f = os.path.join(folder, "mix.mp3")  # (changed in Serato since: that pad stays as you set it)
        k = next(i for i, v in serato.cues(f).items() if v["name"].startswith("Build-up"))
        serato.add_cues(f, {k: {"ms": 1234, "name": "his", "color": "#000000"}}, replace=True)
        cues.undo(self.dir, self.src, usb, is_open=lambda: False)
        self.assertEqual(names("pure.mp3"), before["pure.mp3"])
        self.assertEqual(names("mix.mp3").get("his"), 1234)
        self.assertEqual(names("mix.mp3").get("Breakdown (49.1)"), int(at(49) * 1000))
        for _ in range(2):  # (and it sticks)
            run([mac])
            self.assertEqual(names("pure.mp3"), before["pure.mp3"])

    def truth(self, rel):
        return cues.load(os.path.join(self.dir, "cues-state.json"), {})["tracks"][rel]["truth"]

    def test_undo_keeps_a_pad_you_added_in_the_shared_cues(self):
        """A pad set on an empty slot in the Cue Editor, no redo: Undo leaves it on the decks (only what was replaced
        goes back), so the shared cues keep it too and the Cue Editor still shows it (Codex)."""
        import cueedit, time
        mac, usb = self.placed()
        cueedit._write(self.dir, {"pure.mp3": {"t": time.time(), "base": {"hot:H": None},
                                               "cues": {"hot:H": {"ms": 150000, "name": "mine"}}}})
        self.sync([mac, usb])
        self.assertEqual((self.truth("pure.mp3").get("hot:H") or {}).get("name"), "mine")
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for _ in range(2):
            self.assertEqual((self.truth("pure.mp3").get("hot:H") or {}).get("name"), "mine")
            for p in (mac, usb):
                self.assertEqual(self.by_name(p, "pure.mp3").get("mine"), 150000, p.name)
            self.sync([mac, usb])

    def test_undo_after_a_redo_held_twice_with_cues_not_kept_in_step(self):
        """Cues not kept in step: rekordbox opened as the redo was written and stayed open for the next run (its
        edit held, nothing written there): the redo stays marked till the Mac gets it, so Undo takes it back
        there too (Codex)."""
        mac, usb = self.placed(keep=False)
        self.due()
        self.new = [p for p in self.new if p["label"] != "Breakdown"]

        def opened(places, usb_, writes, backups, problems, is_open):
            mac.writable = False
            try:
                return fake_apply(places, usb_, writes, backups, problems, is_open)
            finally:
                mac.writable = True
        cues.apply = opened
        self.sync([mac, usb], keep=False)
        cues.apply = fake_apply
        mac.writable = False
        self.sync([mac, usb], keep=False)
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))  # (still open: not written)
        mac.writable = True
        self.sync([mac, usb], keep=False)
        self.assertIn("Build-up (9.1)", self.by_name(mac, "pure.mp3"))
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for p in (mac, usb):
            names = self.by_name(p, "pure.mp3")
            self.assertEqual(names.get("Build-up (13.1)"), int(at(13) * 1000), (p.name, names))
            self.assertEqual(names.get("Breakdown (49.1)"), int(at(49) * 1000), (p.name, names))

    def test_undo_of_a_first_sync_that_replaced_a_cue_sticks(self):
        """First sync of two libraries with different cues on one pad: the newer wins on both. Undo puts the older
        one back on its deck, and the next run leaves it there (it was replaced, not added: Codex)."""
        old = {"ms": 10000, "name": "older", "color": "#FF0000"}
        mac = Fake("mac", "mac", {r: {"hot:A": dict(old)} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        usb = Fake("usbdb@X", "usbdb", {r: {"hot:A": {"ms": 20000, "name": "newer", "color": "#FF0000"},
                                            "hot:B": {"ms": 40000, "name": "added", "color": "#FF0000"}}
                                        for r in self.rels})
        for r in self.rels:
            mac.have[r]["time"], usb.have[r]["time"] = 1.0, 2.0
        self.sync([mac, usb], smart=False)
        self.assertEqual(mac.cues("pure.mp3")["hot:A"]["name"], "newer")
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for _ in range(2):
            self.assertEqual(mac.cues("pure.mp3")["hot:A"]["name"], "older")
            self.assertEqual(self.truth("pure.mp3")["hot:B"]["name"], "added")  # (only added: it stays)
            self.sync([mac, usb], smart=False)

    def test_renaming_a_cue_put_back_by_a_first_sync_undo_keeps_all_of_it(self):
        """After that Undo the pad has no shared cue; renaming the older cue put back (its time kept) is taken whole,
        time and colour too, and reaches the other library (Codex)."""
        mac = Fake("mac", "mac", {r: {"hot:A": {"ms": 10000, "name": "older", "color": "#FF0000"}} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        usb = Fake("usbdb@X", "usbdb", {r: {"hot:A": {"ms": 20000, "name": "newer", "color": "#FF0000"}}
                                        for r in self.rels})
        for r in self.rels:
            mac.have[r]["time"], usb.have[r]["time"] = 1.0, 2.0
        self.sync([mac, usb], smart=False)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        self.assertNotIn("hot:A", self.truth("pure.mp3"))
        mac.have["pure.mp3"]["cues"]["hot:A"] = dict(mac.cues("pure.mp3")["hot:A"], name="mine")
        mac.have["pure.mp3"]["time"] = 3.0
        self.sync([mac, usb], smart=False)
        for p in (mac, usb):
            self.assertEqual((p.cues("pure.mp3")["hot:A"]["name"], p.cues("pure.mp3")["hot:A"]["ms"]),
                             ("mine", 10000), p.name)

    def serato_stick(self, name="usb"):
        """A USB Serato has used, each song's copy with a tag that has spare room (as Serato leaves one)."""
        import place, serato
        usb = os.path.join(self.dir, name)
        os.makedirs(os.path.join(usb, "_Serato_"))
        open(os.path.join(usb, "_Serato_", "database V2"), "wb").close()
        folder = place.folder(usb, self.dir)
        os.makedirs(folder, exist_ok=True)
        for r in self.rels:
            with open(os.path.join(folder, r), "wb") as f:
                f.write(b"\xff\xfb\x90\x00" + b"\x00" * 4000)
            serato.add_cues(os.path.join(folder, r), {})
        return usb, folder

    def test_undo_of_a_first_sync_conflict_leaves_what_serato_was_given(self):
        """First sync: the newer of two cues on one pad wins and goes to Serato's empty pad too. Undo puts the older
        one back on its deck; Serato's copy, only added there, stays (Codex)."""
        import serato
        usb, folder = self.serato_stick()
        mac = Fake("mac", "mac", {r: {"hot:A": {"ms": 10000, "name": "older", "color": "#FF0000"}} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        other = Fake("usbdb@X", "usbdb", {r: {"hot:A": {"ms": 20000, "name": "newer", "color": "#FF0000"}}
                                          for r in self.rels})
        for r in self.rels:
            mac.have[r]["time"], other.have[r]["time"] = 1.0, 2.0

        def run():
            cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: ([mac, other], [], [])
            cues.sync(self.dir, self.src, usb, rels=self.rels, smart=False, keep=True, is_open=lambda: False)
        pads = lambda: {v["name"] for v in serato.cues(os.path.join(folder, "pure.mp3")).values()}  # noqa: E731
        run()
        self.assertEqual(pads(), {"newer"})
        cues.undo(self.dir, self.src, usb, is_open=lambda: False)
        for _ in range(2):
            self.assertEqual(mac.cues("pure.mp3")["hot:A"]["name"], "older")
            self.assertEqual(pads(), {"newer"})
            run()

    def test_undo_of_a_redo_takes_its_new_pad_off_serato_too(self):
        """Cues kept in step: a redo adds a part (Outro) to an empty pad, Serato's too. Undo takes it off; Serato's
        copy is the redo's, not Serato's own, so it comes off there as well and stays off (Codex)."""
        import serato
        usb, folder = self.serato_stick()

        def run(places):
            cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
            cues.sync(self.dir, self.src, usb, rels=self.rels, smart="all", keep=True, is_open=lambda: False,
                      bars=True)
        names = lambda r: {v["name"] for v in serato.cues(os.path.join(folder, r)).values()}  # noqa: E731
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        new, self.new = self.new, [dict(p) for p in OLD]
        run([])
        run([mac])
        self.due()
        self.new = new + [{"s": at(65), "label": "Outro"}]
        run([mac])
        self.assertIn("Outro (65.1)", names("pure.mp3"))
        cues.undo(self.dir, self.src, usb, is_open=lambda: False)
        for _ in range(2):
            run([mac])
            self.assertNotIn("Outro (65.1)", names("pure.mp3"))
            self.assertNotIn("Outro (65.1)", self.by_name(mac, "pure.mp3"))

    def test_undo_after_a_redo_whose_serato_write_was_retried(self):
        """Cues not kept in step: the redo's write to Serato's tags fails once (the other libraries take it) and
        goes in on the next run: that run's Serato change is the redo's too, so Undo puts it back (Codex)."""
        from unittest import mock
        import serato, seratoswap
        usb, folder = self.serato_stick()

        def run(places):
            cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
            cues.sync(self.dir, self.src, usb, rels=self.rels, smart="all", keep=False, is_open=lambda: False,
                      bars=True)
        names = lambda r: {v["name"]: v["ms"] for v in serato.cues(os.path.join(folder, r)).values()}  # noqa: E731
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        new, self.new = self.new, [dict(p) for p in OLD]
        run([])
        run([mac])
        before = {r: names(r) for r in self.rels}
        self.assertIn("Build-up (13.1)", before["pure.mp3"])
        self.due()
        self.new = new
        with mock.patch.object(seratoswap, "write", side_effect=OSError(5, "Input/output error")):
            run([mac])
        self.assertIn("Build-up (9.1)", self.by_name(mac, "pure.mp3"))
        self.assertEqual(names("pure.mp3"), before["pure.mp3"])  # (not in Serato yet)
        run([mac])
        self.assertIn("Build-up (9.1)", names("pure.mp3"))
        cues.undo(self.dir, self.src, usb, is_open=lambda: False)
        self.assertEqual(names("pure.mp3"), before["pure.mp3"])
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))

    def test_a_redo_whose_serato_write_failed_waits_for_that_usb(self):
        """Cues not kept in step: the redo's write to Main's Serato tags fails, the next run is without Main, and
        the one after has it back: that Serato change is still the redo's, so Undo puts it back too (Codex)."""
        from unittest import mock
        import serato, seratoswap
        usb, folder = self.serato_stick()

        def run(places, usb_=usb):
            cues.gather = lambda src, u, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
            cues.sync(self.dir, self.src, usb_, rels=self.rels, smart="all", keep=False, is_open=lambda: False,
                      bars=True)
        names = lambda r: {v["name"]: v["ms"] for v in serato.cues(os.path.join(folder, r)).values()}  # noqa: E731
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        new, self.new = self.new, [dict(p) for p in OLD]
        run([])
        run([mac])
        before = {r: names(r) for r in self.rels}
        self.due()
        self.new = new
        with mock.patch.object(seratoswap, "write", side_effect=OSError(5, "Input/output error")):
            run([mac])
        run([mac], "")  # (Main out)
        self.assertEqual(names("pure.mp3"), before["pure.mp3"])
        run([mac])
        self.assertIn("Build-up (9.1)", names("pure.mp3"))
        cues.undo(self.dir, self.src, usb, is_open=lambda: False)
        self.assertEqual(names("pure.mp3"), before["pure.mp3"])
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))

    def failed_serato_redo(self):
        """A redo whose write to Main's Serato tags failed: returns run(places, usb) and the stick."""
        from unittest import mock
        import seratoswap
        usb, _ = self.serato_stick()

        def run(places, usb_=usb):
            cues.gather = lambda src, u, rels, mac_db, is_open, problems, dir=None, **k: (places, [], [])
            cues.sync(self.dir, self.src, usb_, rels=self.rels, smart="all", keep=False, is_open=lambda: False,
                      bars=True)
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")
        new, self.new = self.new, [dict(p) for p in OLD]
        run([])
        run([mac])
        self.due()
        self.new = new
        with mock.patch.object(seratoswap, "write", side_effect=OSError(5, "Input/output error")):
            run([mac])
        return run, mac

    def waiting(self):
        return sorted(r for r, s in smartcues.load(self.dir)["songs"].items() if "redid" in s)

    def runs(self):
        return len(cues.load(os.path.join(self.dir, "cues-history.json"), []))

    def test_a_redo_waiting_on_a_usb_adds_no_history_while_nothing_changes(self):
        """Runs without that USB change nothing: no history entry each time; Undo still takes the redo back."""
        run, mac = self.failed_serato_redo()
        n = self.runs()
        for _ in range(3):
            run([mac], "")
        self.assertEqual(self.runs(), n)
        self.assertEqual(self.waiting(), sorted(self.rels))

    def test_a_redo_stops_waiting_on_a_forgotten_usb(self):
        """The USB it waits for is forgotten in Options: it stops waiting (and the next run is the redo's last)."""
        run, mac = self.failed_serato_redo()
        roles = os.path.join(self.dir, "usb-roles.json")
        with open(roles, "w") as f:
            json.dump({"sticks": {"id-usb": {"name": "usb", "role": "keep"},
                                  "id-main": {"name": "DJ", "role": "main", "tag": "DJ"}}}, f)
        run([mac], "")
        self.assertEqual(self.waiting(), sorted(self.rels))  # (still known: it waits)
        with open(roles, "w") as f:
            json.dump({"sticks": {"id-main": {"name": "DJ", "role": "main", "tag": "DJ"}}}, f)
        run([mac], "")
        self.assertEqual(self.waiting(), [])

    def test_a_redo_stops_waiting_after_30_days(self):
        from unittest import mock
        run, mac = self.failed_serato_redo()
        later = __import__("time").time() + 31 * 86400
        with mock.patch.object(cues.time, "time", return_value=later):
            run([mac], "")
        self.assertEqual(self.waiting(), [])

    def test_a_redo_waits_on_main_listed_under_another_name(self):
        """Main is listed as "Lexar" while its folder is named otherwise: known by its id, it isn't taken for
        forgotten (reviewer)."""
        from unittest import mock
        stick = os.path.join(self.dir, "usb")
        with mock.patch.dict(os.environ, {"CRATE_UUIDS": json.dumps({os.path.realpath(stick): "id-lexar"})}):
            run, mac = self.failed_serato_redo()
            with open(os.path.join(self.dir, "usb-roles.json"), "w") as f:
                json.dump({"sticks": {"id-lexar": {"name": "Lexar", "role": "main", "tag": "Lexar"}}}, f)
            run([mac], "")
        self.assertEqual(self.waiting(), sorted(self.rels))

    def test_a_late_serato_write_after_the_wait_ends_is_undone(self):
        """The redo stopped waiting (30 days); the USB comes back and its Serato tags get the redo's points then:
        that write is in the history, so Undo takes it back (reviewer)."""
        from unittest import mock
        import place, serato
        run, mac = self.failed_serato_redo()
        folder = place.folder(os.path.join(self.dir, "usb"), self.dir)
        names = lambda: {v["name"] for v in serato.cues(os.path.join(folder, "pure.mp3")).values()}  # noqa: E731
        before = names()
        later = __import__("time").time() + 31 * 86400
        with mock.patch.object(cues.time, "time", return_value=later):
            run([mac], "")
            self.assertEqual(self.waiting(), [])
            run([mac])
        self.assertIn("Build-up (9.1)", names())
        cues.undo(self.dir, self.src, os.path.join(self.dir, "usb"), is_open=lambda: False)
        self.assertEqual(names(), before)
        self.assertFalse(smartcues.load(self.dir)["songs"]["pure.mp3"].get("redlate"))
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))  # (the Mac's redo goes back with it: the
        run([mac])  # stick and the Mac stay in step, and the next run leaves both so)
        self.assertEqual(names(), before)
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))

    def test_a_failed_serato_redo_reads_the_sticks_id_once_a_run(self):
        """Every song's Serato write fails on one run: the stick's id is read once, not once per song (reviewer)."""
        from unittest import mock
        import usbroles
        stick, real, calls = os.path.realpath(os.path.join(self.dir, "usb")), usbroles.info, []

        def info(path, vol=None):
            if os.path.realpath(path) == stick:
                calls.append(path)
            return real(path, vol)
        with mock.patch.object(usbroles, "info", info):
            self.failed_serato_redo()
        self.assertEqual(len(calls), 1)

    def test_a_new_redo_drops_an_older_redos_late_write(self):
        """A redo stopped waiting on a USB, then the song is worked out again: the new redo starts clean, so its
        Undo puts the song back one version, not two (reviewer)."""
        from unittest import mock
        run, mac = self.failed_serato_redo()
        later = __import__("time").time() + 31 * 86400
        with mock.patch.object(cues.time, "time", return_value=later):
            run([mac], "")
            self.assertTrue(smartcues.load(self.dir)["songs"]["pure.mp3"].get("latewas"))
            self.due()
            self.new = [dict(p, s=p["s"] + 4 * BAR) if p["label"] == "Breakdown" else dict(p) for p in self.new]
            run([mac])  # (the USB in: the song is worked out again)
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        for k in ("redlate", "latewas", "latehist"):
            self.assertNotIn(k, song)
            self.assertNotIn(k, song.get("redid") or {})
        cues.undo(self.dir, self.src, os.path.join(self.dir, "usb"), is_open=lambda: False)
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        self.assertFalse(song.get("redlate") or song.get("latewas") or song.get("latehist"))

    def test_undo_after_a_redo_a_kept_sticks_run_went_into_finishes(self):
        """Cues not kept in step: a redo held on the Mac (rekordbox open), then a kept stick's run puts it in that
        stick's Serato tags: those are the stick's, never Main's to put back, so Main's Undo of the redo finishes
        (Codex)."""
        from unittest import mock
        main, _ = self.serato_stick("main")
        stick, _ = self.serato_stick("kept")
        mac = Fake("mac", "mac", {r: {} for r in self.rels})
        mac.file = os.path.join(self.dir, "master.db")

        def run(usb, follow=False):
            cues.gather = lambda src, usb_, rels, mac_db, is_open, problems, dir=None, **k: ([mac], [], [])
            with mock.patch.object(cues, "FOLLOW", follow), mock.patch.object(cues, "LABEL", "KEPT" if follow else ""):
                cues.sync(self.dir, self.src, usb, rels=self.rels, smart="all", keep=False, is_open=lambda: False,
                          bars=True)
        smartcues.save(self.dir, {"songs": {r: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0,
                                                "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}
                                            for r in self.rels}, "since": 0})
        new, self.new = self.new, [dict(p) for p in OLD]
        run(main)
        run(stick, follow=True)
        self.due()
        self.new = new

        def opened(places, usb_, writes, backups, problems, is_open):
            mac.writable = False
            try:
                return fake_apply(places, usb_, writes, backups, problems, is_open)
            finally:
                mac.writable = True
        cues.apply = opened
        run(main)  # (rekordbox opened as the redo was written: held)
        mac.writable = False
        run(stick, follow=True)  # (the kept stick's run, rekordbox still open)
        cues.apply = fake_apply
        mac.writable = True
        run(main)  # (the redo goes in on the Mac)
        self.assertIn("Build-up (9.1)", self.by_name(mac, "pure.mp3"))
        cues.undo(self.dir, self.src, main, is_open=lambda: False)
        self.assertIn("Build-up (13.1)", self.by_name(mac, "pure.mp3"))
        last = cues.load(os.path.join(self.dir, "cues-history.json"), [])[-1]
        self.assertTrue(last.get("undone"), [c for c in last["changes"] if c["place"].startswith("serato@")])

    def test_undo_with_cues_not_kept_in_step_puts_back_what_the_cue_editor_shows(self):
        """Cues not kept in step: Undo of a redo puts back what the Cue Editor shows for the song too, not only
        the libraries (Codex)."""
        mac, usb = self.placed(keep=False)
        self.due()
        self.sync([mac, usb], keep=False)
        alone = lambda: {v["name"] for v in cues.load(os.path.join(self.dir, "cues-state.json"), {})  # noqa: E731
                         ["tracks"]["pure.mp3"]["alone"].values()}
        self.assertIn("Build-up (9.1)", alone())
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        self.assertIn("Build-up (13.1)", alone())
        self.assertNotIn("Build-up (9.1)", alone())

    def test_undo_of_a_pad_you_replaced_sticks(self):
        """A pad replaced in the Cue Editor, no redo: Undo puts the old cue back in the shared cues too, so the next
        run doesn't put your replacement back (Codex)."""
        import cueedit, time
        mac, usb = self.placed()
        truth = self.truth("pure.mp3")
        k = next(k for k, v in truth.items() if v["name"].startswith("Drop"))
        cueedit._write(self.dir, {"pure.mp3": {"t": time.time(), "base": {k: truth[k]},
                                               "cues": {k: dict(truth[k], name="mine")}}})
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertIn("mine", self.by_name(p, "pure.mp3"), p.name)
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for _ in range(2):
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertNotIn("mine", names, p.name)
                self.assertIn(truth[k]["name"], names, p.name)
            self.sync([mac, usb])

    def test_a_pad_that_lost_to_a_deck_isnt_put_over_it_on_a_later_run(self):
        """Two pads changed on the page; one was changed later on a deck (that one wins, yours goes to Undo) and
        rekordbox was open, so the edit stays for the other pad: the next run never puts yours over the deck's
        (Codex)."""
        import cueedit, time
        mac, usb = self.placed()
        truth = self.truth("pure.mp3")
        a, b = sorted(k for k in truth if k.startswith("hot:"))[:2]
        t = time.time() - 100
        cueedit._write(self.dir, {"pure.mp3": {"t": t, "base": {a: truth[a], b: truth[b]},
                                               "cues": {a: dict(truth[a], name="mineA"),
                                                        b: dict(truth[b], name="mineB")}}})
        usb.have["pure.mp3"]["cues"][a] = dict(usb.cues("pure.mp3")[a], name="deck")
        usb.have["pure.mp3"]["times"] = {a: t + 50}
        mac.writable = False
        self.sync([mac, usb])
        self.assertIn("pure.mp3", cueedit.pending(self.dir))  # (rekordbox open: the edit waits for it)
        mac.writable = True
        for _ in range(2):
            self.sync([mac, usb])
            for p in (mac, usb):
                names = self.by_name(p, "pure.mp3")
                self.assertIn("deck", names, (p.name, names))
                self.assertNotIn("mineA", names, (p.name, names))
                self.assertIn("mineB", names, (p.name, names))
        self.assertEqual(cueedit.pending(self.dir), {})

    def test_a_pad_you_took_out_that_lost_to_a_deck_goes_to_undo(self):
        """A pad taken out on the page that a deck changed later: the deck's stays, and Undo takes it out after all
        (your edit is never dropped, Codex)."""
        import cueedit, time
        mac, usb = self.placed()
        truth = self.truth("pure.mp3")
        a = sorted(k for k in truth if k.startswith("hot:"))[0]
        t = time.time() - 100
        cueedit._write(self.dir, {"pure.mp3": {"t": t, "base": {a: truth[a]}, "cues": {}}})
        usb.have["pure.mp3"]["cues"][a] = dict(usb.cues("pure.mp3")[a], name="deck")
        usb.have["pure.mp3"]["times"] = {a: t + 50}
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertIn("deck", self.by_name(p, "pure.mp3"), p.name)
        lost = [c for c in cues.load(os.path.join(self.dir, "cues-history.json"), [])[-1]["changes"] if c.get("lost")]
        self.assertEqual([(c["key"], c["old"]) for c in lost], [(a, None)])
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        for p in (mac, usb):
            self.assertNotIn(a, p.cues("pure.mp3"), p.name)
        self.assertNotIn(a, self.truth("pure.mp3"))

    def test_a_nameless_usb_cue_on_a_crate_time_is_his_unless_its_pad_says_so(self):
        song = {"points": [{"id": "0", "s": at(13), "label": "Build-up"}], "put": ["0"], "bar": round(BAR, 4),
                "down": DOWN, "lead": 0}
        ms = cues.smart_clock("usbanlz", "pure.mp3", 0)(at(13))
        named = {"hot:B": {"ms": ms, "name": smartedit.shown(song, song["points"][0])}}
        self.assertEqual(cues.smart_ours(song, "usbanlz", "pure.mp3", {"hot:B": {"ms": ms}}, named), {"hot:B": "0"})
        self.assertEqual(cues.smart_ours(song, "usbanlz", "pure.mp3", {"hot:E": {"ms": ms}}, named), {})  # (quantised
        # onto The Crate's time on the deck: his)
        self.assertEqual(cues.smart_ours(song, "usbanlz", "pure.mp3", {"hot:E": {"ms": ms}}, None), {"hot:E": "0"})

    def test_kept_apart_too(self):
        """Cues not kept in step: each library moves its own."""
        mac, usb = self.placed(keep=False)
        self.due()
        self.sync([mac, usb], keep=False)
        for p in (mac, usb):
            self.assertEqual(self.by_name(p, "pure.mp3").get("Build-up (9.1)"), int(at(9) * 1000), p.name)

    def test_his_rule(self):
        song = {"points": [{"id": "0", "s": 1, "label": "Drop", "was": [[3, "Drop"]]}], "put": ["0"], "rev": 3,
                "moved": 2}
        self.assertTrue(smartedit.his(song, song["points"][0]))  # (moved, from before "you": no work-out since)
        self.assertFalse(smartedit.his({**song, "moved": 3}, song["points"][0]))
        self.assertFalse(smartedit.his({**song, "re": 5}, song["points"][0]))
        self.assertTrue(smartedit.his(song, {"id": "1", "s": 2, "label": "Drop", "name": "mine"}))
        self.assertTrue(smartedit.his(song, {"id": "1", "s": 2, "label": "Drop", "you": True, "deck": True}))

    def test_the_crates_own_changes_are_never_his(self):
        """The Crate's own renames and moves aren't yours (live: 828 songs left out of Redo auto cues): its numbering
        ("Drop" to "Drop 1") and bar names ("Drop (10.1)") keep the point where it was, its 8-bar snap moves it with
        "re" set, and a deck's "you" from an earlier redo on a point never moved is told by the decks again."""
        song = {"points": [], "put": ["0"], "rev": 3, "moved": 2, "re": 5}
        numbered = {"id": "0", "s": 15.0, "label": "Drop 1", "was": [[15.0, "Drop"], [15.0, "Drop (10.1)"]]}
        self.assertFalse(smartedit.his(song, numbered))
        self.assertFalse(smartedit.his({k: v for k, v in song.items() if k != "re"}, numbered))  # (no move: no edit)
        self.assertFalse(smartedit.his(song, {"id": "0", "s": 0.05, "label": "Intro", "you": True}))  # (its start cue)
        snapped = {"id": "0", "s": 32.6, "label": "Build-up 1", "was": [[30.2, "Build-up"], [30.2, "Build-up (17.1)"]]}
        self.assertFalse(smartedit.his(song, snapped))  # (v5's 8-bar snap)
        self.assertFalse(smartedit.his({**song, "re": None, "moved": 3}, snapped))
        self.assertTrue(smartedit.redo_ok({**song, "points": [dict(numbered, you=True)], "put": ["0"]}))

    def test_a_real_hand_rename_or_move_stays_his(self):
        """Renamed on the page ("name"), or moved there ("you" and "was" somewhere else): yours, the song skipped."""
        data = {"songs": {"a.mp3": {"points": [{"id": "0", "s": at(17), "label": "Drop"},
                                               {"id": "1", "s": at(33), "label": "Breakdown"}],
                                    "put": ["0", "1"], "bar": round(BAR, 4), "down": DOWN, "re": 5, "v": 5}}}
        smartedit.apply(data, [{"op": "rename", "f": "a.mp3", "id": "0", "name": "big one"}])
        smartedit.apply(data, [{"op": "move", "f": "a.mp3", "id": "1", "s": at(41)}])
        song = data["songs"]["a.mp3"]
        self.assertTrue(smartedit.his(song, song["points"][0]))
        self.assertTrue(smartedit.his(song, song["points"][1]))
        self.assertFalse(smartedit.redo_ok(song))
        self.assertTrue(smartedit.his({**song, "re": 5, "moved": 9, "rev": 1}, song["points"][1]))  # (any work-out)

    def test_his_1_1bars_on_the_crates_start_cue_isnt_a_change_of_its(self):
        """Kept in step, his "1.1Bars" took the pad of The Crate's "Intro (1.1)" on the first downbeat: The Crate's
        start cue wasn't changed, so it's no lock; one he renamed anything else is."""
        mac, usb = self.placed()
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        intro = next(p["id"] for p in song["points"] if p["label"] == "Intro")
        for p in (mac, usb):
            k = next(k for k, v in p.cues("pure.mp3").items() if v["name"].startswith("Intro"))
            p.have["pure.mp3"]["cues"][k] = {"ms": p.cues("pure.mp3")[k]["ms"], "name": "1.1Bars"}
        truth = lambda: {k: dict(v) for k, v in mac.cues("pure.mp3").items()}  # noqa: E731  (kept in step)
        self.assertEqual(cues.smart_lock("pure.mp3", song, [mac, usb], truth()), set())
        for p in (mac, usb):
            k = next(k for k, v in p.cues("pure.mp3").items() if v["name"] == "1.1Bars")
            p.have["pure.mp3"]["cues"][k]["name"] = "vocal in"
        self.assertEqual(cues.smart_lock("pure.mp3", song, [mac, usb], truth()), {intro})

    def test_a_memory_cue_engine_cant_hold_isnt_his(self):
        """The Crate's memory cue is in rekordbox and on the USB but not in Engine DJ (hot cues only there): that's
        no change of his; gone from rekordbox too, it is."""
        mac, usb = self.placed()
        song = smartcues.load(self.dir)["songs"]["pure.mp3"]
        brk = next(p for p in song["points"] if p["label"] == "Breakdown")
        for p in (mac, usb):
            k = next(k for k, v in p.cues("pure.mp3").items() if v["name"].startswith("Breakdown"))
            v = p.have["pure.mp3"]["cues"].pop(k)
            p.have["pure.mp3"]["cues"][f"mem:{v['ms']}"] = dict(v, color="#305aff")
        eng = Fake("engine@X", "engine", {"pure.mp3": {k: dict(v) for k, v in mac.cues("pure.mp3").items()
                                                       if k.startswith("hot:")}})
        self.assertIsNone(cues.smart_want(song, brk, "engine", f"mem:{int(brk['s'] * 1000)}", "pure.mp3", 0))
        song["done"] = ["truth", eng.name]
        truth = lambda: {k: dict(v) for k, v in mac.cues("pure.mp3").items()}  # noqa: E731  (kept in step)
        self.assertEqual(cues.smart_lock("pure.mp3", song, [mac, usb, eng], truth()), set())
        for p in (mac, usb):
            p.have["pure.mp3"]["cues"].pop(f"mem:{int(brk['s'] * 1000)}")
        self.assertEqual(cues.smart_lock("pure.mp3", song, [mac, usb, eng], truth()), {brk["id"]})

    def test_a_colour_from_a_part_it_marked_before_isnt_his(self):
        """A work-out made The Crate's Drop a Build-up, its cue keeping the Drop's red: no colour of his. One it never
        gave, he did."""
        song = {"points": [{"id": "0", "s": at(17), "label": "Build-up", "was": [[at(17), "Drop"],
                                                                            [at(17), "Drop (17.1)"]]}],
                "put": ["0"], "bar": round(BAR, 4), "down": DOWN, "lead": 0}
        p = song["points"][0]
        v = {"ms": int(at(17) * 1000), "name": "Build-up (17.1)", "color": smartedit.COLORS["Drop"]}
        self.assertFalse(cues.smart_recolored(song, p, "mac", "hot:C", "pure.mp3", v))
        self.assertTrue(cues.smart_recolored(song, p, "mac", "hot:C", "pure.mp3", dict(v, color="#28e214")))

    def test_the_crates_take_off_after_its_move_is_no_edit_of_his(self):
        """From before "you": the one count past "moved" from The Crate's own take-off next to a cue of his
        (cues.smart_clear: "gone", no "pst") isn't his; a page edit leaves "pst", a take-off "cut", both count on."""
        p = {"id": "0", "s": 1, "label": "Drop", "was": [[3, "Drop"]]}
        song = {"points": [p], "put": ["0"], "rev": 3, "moved": 2, "gone": [[5, "Intro"]]}
        self.assertFalse(smartedit.his(song, p))
        self.assertTrue(smartedit.redo_ok(song))
        self.assertTrue(smartedit.his({**song, "pst": ""}, p))  # (a move of his after The Crate's)
        self.assertTrue(smartedit.his({**song, "rev": 4}, p))  # (one count more: his)
        self.assertTrue(smartedit.his({**song, "cut": [[5, "Intro"]]}, p))
        self.assertTrue(smartedit.his({k: v for k, v in song.items() if k != "gone"}, p))

    def test_settle_proves_a_redos_you_from_the_song_before_it(self):
        """A redo before Dec 19 kept a moved point as yours for a deck's word; the song before it, moved by The
        Crate with no edit since and no "you", proves it The Crate's ("crate"): Redo works it out again. Anything
        else, or a move on the page since, stays his."""
        was = [[30.2, "Build-up"], [30.2, "Build-up (17.1)"]]
        def make(**kw):
            pt = {"id": "0", "s": 32.6, "label": "Build-up", "was": [list(w) for w in was], "you": True}
            return {"points": [pt], "put": ["0"], "rev": 7, "moved": 7, "re": 5, **kw}
        before = {"points": [{"id": "0", "s": 32.6, "label": "Build-up", "was": [list(w) for w in was]}],
                  "put": ["0"], "rev": 2, "moved": 2, "pst": ""}
        runs = [{"changes": []}, {"redone": {"a.mp3": before, "b.mp3": {**before, "rev": 3},
                                             "c.mp3": {**before, "points": [dict(before["points"][0], you=True)]},
                                             "d.mp3": before, "e.mp3": {**before, "rev": 3, "pst": None, "gone": [[1, "x"]]}}},
                {"redone": {"a.mp3": {**before, "re": 5, "points": [dict(before["points"][0], you=True)]}}}]
        data = {"songs": {r: make() for r in ("a.mp3", "b.mp3", "c.mp3", "d.mp3", "e.mp3")}}
        data["songs"]["d.mp3"]["points"][0]["s"] = 34.0  # (moved since)
        runs[1]["redone"]["e.mp3"].pop("pst")
        self.assertEqual(smartedit.settle(data, []), 0)
        self.assertNotIn("settled", data)
        self.assertEqual(smartedit.settle(data, runs), 2)
        got = {r: smartedit.his(s, s["points"][0]) for r, s in data["songs"].items()}
        self.assertEqual(got, {"a.mp3": False, "b.mp3": True, "c.mp3": True, "d.mp3": True, "e.mp3": False})
        self.assertTrue(smartedit.redo_ok(data["songs"]["a.mp3"]))
        self.assertEqual(smartedit.settle(data, runs), 0)  # (once)
        smartedit.apply(data, [{"op": "move", "f": "a.mp3", "id": "0", "s": 40.0}])
        song = data["songs"]["a.mp3"]
        self.assertTrue(smartedit.his(song, song["points"][0]))  # (moved on the page since: his)
        self.assertNotIn("crate", song["points"][0])
        data["songs"]["a.mp3"] = make(points=[dict(make()["points"][0], crate=32.6, deck=True)])
        self.assertTrue(smartedit.his(data["songs"]["a.mp3"], data["songs"]["a.mp3"]["points"][0]))  # (a deck's word)

    def test_the_page_count_settles_as_the_next_run_will(self):
        song = {"points": [{"id": "0", "s": 32.6, "label": "Drop", "was": [[30.2, "Drop"]], "you": True}],
                "put": ["0"], "placed": 1, "rev": 7, "moved": 7, "re": 5}
        before = {"points": [{"id": "0", "s": 32.6, "label": "Drop", "was": [[30.2, "Drop"]]}], "rev": 2,
                  "moved": 2, "pst": ""}
        with open(os.path.join(self.dir, "smart-cues.json"), "w") as f:
            json.dump({"songs": {"a.mp3": song}}, f)
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:
            json.dump([{"redone": {"a.mp3": before}}], f)
        self.assertEqual(smartedit.redo_pick(smartedit.view(self.dir), ["a.mp3"]), (["a.mp3"], []))
        os.remove(os.path.join(self.dir, "cues-history.json"))
        self.assertEqual(smartedit.redo_pick(smartedit.view(self.dir), ["a.mp3"]), ([], ["a.mp3"]))

    def test_rerun_keeps_locked_points(self):
        have = {"points": [dict(p, id=str(i)) for i, p in enumerate(OLD)], "put": ["0", "1", "2", "3"],
                "bar": round(BAR, 4), "down": DOWN}
        got = {"points": [dict(p) for p in self.new], "bar": round(BAR, 4), "down": DOWN, "lead": 0}
        out = smartcues.rerun(have, got, lock={"2"})
        drop = [p for p in out["points"] if p["id"] == "2"]
        self.assertEqual(drop, [dict(OLD[2], id="2", you=True, deck=True)])  # (a deck's word: his from now on)
        self.assertEqual(len([p for p in out["points"] if p["label"].startswith("Drop")]), 1)  # (no second Drop)
        self.assertIn("2", out["put"])
        self.assertEqual(out["fill"], [])  # (a song with yours gets no new points)
        self.assertIsNone(smartcues.rerun(have, got, lock={"0", "1", "2", "3"}))


    def test_learn_runs_once_before_the_redo(self):
        """dj.relearn: Learn runs by itself once per VERSION, only while a redo is due; a failed one isn't retried."""
        import subprocess
        from unittest import mock
        import cuelearn, dj
        mac, usb = self.placed()
        songs = [{"rel": r} for r in self.rels]
        ran = []
        fake = lambda cmd, **k: (ran.append(cmd), subprocess.CompletedProcess(cmd, 0, '{"line": "Learnt"}', ""))[1]  # noqa: E731
        with mock.patch.object(dj.subprocess, "run", side_effect=fake), mock.patch.object(dj, "PY", __file__):
            dj.relearn(self.dir, self.src, songs)
            self.assertEqual(ran, [])  # (nothing due)
            self.due()
            dj.relearn(self.dir, self.src, songs)
            self.assertEqual([c[2:] for c in ran], [["learn", self.dir, self.src]])
            self.assertIsNone(cuelearn.load(self.dir).get("for"))  # (it didn't note it learnt: tried again, TRIES at most)
            cuelearn.save(self.dir, {**cuelearn.load(self.dir), "for": smartedit.VERSION})  # (as run() notes it)
            dj.relearn(self.dir, self.src, songs)
            self.assertEqual(len(ran), 1)

    def test_a_failed_learn_isnt_noted_as_done(self):
        """A Learn that fails doesn't note "for" (the version it learnt for): tried again while a redo is due, at most
        dj.LEARN_TRIES runs; and cuelearn.run notes it only once it learnt."""
        import subprocess
        from unittest import mock
        import cuelearn, dj
        self.placed()
        self.due()
        songs = [{"rel": r} for r in self.rels]
        ran = []
        bad = lambda cmd, **k: (ran.append(cmd), subprocess.CompletedProcess(cmd, 1, "", "boom"))[1]  # noqa: E731
        with mock.patch.object(dj.subprocess, "run", side_effect=bad), mock.patch.object(dj, "PY", __file__):
            dj.relearn(self.dir, self.src, songs)
            self.assertIsNone(cuelearn.load(self.dir).get("for"))
            for _ in range(dj.LEARN_TRIES + 2):
                dj.relearn(self.dir, self.src, songs)
            self.assertEqual(len(ran), dj.LEARN_TRIES)
        self.assertIsNone(cuelearn.load(self.dir).get("for"))
        with mock.patch.object(cuelearn, "marked", lambda d: ["pure.mp3"]), \
                mock.patch.object(cuelearn, "others", lambda d, m: {}), mock.patch.object(cuelearn, "pssi_of", lambda s, e: {}), \
                mock.patch.object(cuelearn, "examples", side_effect=RuntimeError("can't read")):
            with self.assertRaises(RuntimeError):
                cuelearn.run(self.dir, self.src)
        self.assertIsNone(cuelearn.load(self.dir).get("for"))


class Lines(unittest.TestCase):
    """Michael's hard rule (Dec 17): every cue The Crate puts sits on an 8-bar line, 1+8k from 1.1 (or 4 bars on for
    a whole song whose drops sit there); a Drop hit, where a fake drop's real drop lands, only on a free pad."""

    def song(self, n, full, dips=()):
        import numpy as np
        F = np.full((n, 4), -30.0)
        F[:, 0] = -12
        for a, b in full:
            F[a:b, 1], F[a:b, 0] = 0.0, -6
        for d in dips:  # (the sound is cut for a bar or two where the drop should land: a fake drop)
            F[d, 1], F[d, 0] = -30, -17
        return {"F": F, "at": [2.0 * i for i in range(n + 1)], "parts": []}

    def bars(self, pts):
        return {p["label"]: p["s"] / 2.0 + 1 for p in pts}

    def test_fake_drop_gets_a_drop_hit_on_a_free_pad(self):
        pts = smartcues.phrased(self.song(96, [(32, 64), (72, 96)], dips=(32, 33)), {"number": True})
        b = self.bars(pts)
        self.assertEqual((b["Drop 1"], b["Drop 1 Hit"], b["Build-up 1"]), (33.0, 35.0, 25.0))
        self.assertEqual(smartcues.off_lines(pts, 0.0, 2.0), [])
        s = self.song(96, [(34, 64), (72, 96)])  # (nothing at all happens on 33: the drop is where the bass comes in)
        b2 = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b2["Drop 1"], b2["Build-up 1"], b2["Drop 2"]), (35.0, 27.0, 73.0))
        self.assertNotIn("Drop 1 Hit", b2)
        self.assertTrue(all((x - 1) % 8 == 0 for l, x in b.items() if not l.endswith("Hit")))

    def test_lines_count_from_1_1_when_the_first_bar_heard_is_later(self):
        s = self.song(96, [(32, 64), (72, 96)])  # (drops on 1.1's 33 and 73)
        late = {"F": s["F"][1:], "at": [a for a in s["at"][1:]], "parts": [(-1.0, "Intro")]}  # (heard from 2.1:
        # 1.1 at 0 s, where rekordbox's first phrase starts)
        self.assertEqual(smartcues.carried(late)["at"][0], 0.0)
        self.assertEqual(smartcues.carried(late)["parts"], [(0.0, "Intro")])
        self.assertEqual(smartcues.carried(dict(late, parts=[(-0.5, "Intro")]))["at"][0], 2.0)  # (anchor(): as it is)
        pts = smartcues.phrased(smartcues.carried(late), {"number": True})
        self.assertEqual(smartcues.off_lines(pts, 0.0, 2.0), [])
        self.assertEqual(self.bars(pts)["Drop 1"], 33.0)
        self.assertEqual(self.bars(pts)["Build-up 1"], 25.0)

    def test_no_free_pad_no_drop_hit(self):
        full = [(8 * k, "Drop %d" % (k + 1)) for k in range(8)]
        self.assertEqual(smartcues.lines(full + [(2, "Drop 1 Hit")]), full)
        self.assertIn((2, "Drop 1 Hit"), smartcues.lines(full[:7] + [(2, "Drop 1 Hit")]))

    def test_clashes(self):
        self.assertEqual(smartcues.lines([(16, "Drop 1"), (16, "Build-up 2"), (32, "Outro")]),
                         [(8, "Build-up 2"), (16, "Drop 1"), (32, "Outro")])  # (a Build-up goes a line back)
        self.assertEqual(smartcues.lines([(16, "Build-up 1"), (16, "Breakdown 1"), (24, "Drop 1")]),
                         [(16, "Build-up 1"), (24, "Drop 1")])  # (no free line: it goes)

    def test_two_cues_a_hair_apart_are_on_one_line(self):
        out = smartcues.lines([(16.0, "Drop 1"), (16.002, "Breakdown 1")])
        self.assertEqual(len(out), 2)
        self.assertGreaterEqual(abs(out[0][0] - out[1][0]), 7.9, out)

    def test_four_bar_offset_for_the_whole_song(self):
        s = self.song(96, [(20, 52), (60, 92)])
        self.assertEqual(smartcues.phase(s["F"], []), 4)
        pts = smartcues.phrased(s, {"number": True})
        b = self.bars(pts)
        self.assertEqual((b["Build-up 1"], b["Drop 1"], b["Drop 2"]), (13.0, 21.0, 61.0))
        self.assertEqual(smartcues.off_lines(pts, 0.0, 2.0), [])
        self.assertEqual(smartcues.phase(self.song(96, [(16, 48), (56, 88)])["F"], []), 0)
        self.assertEqual(smartcues.phase(s["F"], [(20.0, "Drop"), (40.0, "Breakdown"), (64.0, "Drop")]), 4)  # (one
        # drop on 1.1's lines by rekordbox, three 4 bars on (its other one, and both where the waveform's bass comes in):
        # the drops' lines, Dec 19)

    def test_snaps_a_drop_off_the_lines(self):
        have = {"bar": 2.0, "down": 0.0, "lead": 0, "from": "rekordbox", "done": ["truth"], "put": ["0", "1", "2"],
                "points": [{"id": "0", "s": 16 * 2.0, "label": "Drop 1"}, {"id": "1", "s": 36 * 2.0, "label": "Drop 2"},
                           {"id": "2", "s": 30 * 2.0, "label": "Build-up 2"}]}
        heard = {"points": [{"s": 32 * 2.0, "label": "Drop 2"}]}  # (a fresh look's drops sit on its lines)
        b = self.bars(smartcues.ruled(dict(have, points=[dict(p) for p in have["points"]]), heard, {})["points"])
        self.assertEqual((b["Drop 2"], b["Build-up 2"]), (33.0, 25.0))  # (37.1 is 4 off: the drop the sound hears)
        b = self.bars(smartcues.ruled(dict(have, points=[dict(p) for p in have["points"]]), {"points": []}, {})["points"])
        self.assertEqual(b["Drop 2"], 41.0)  # (none heard: the later line)


class RealDrop(unittest.TestCase):
    """Dec 19 (Michael: "the real drop woudl be likely at the first very tall peak form. as well as take in the 8 bar
    froms"): the 8-bar lines go where the song's drops really hit, by rekordbox's Drop phrases and the waveform's
    bass, any bar on from 1.1; 1.1's lines only when no drop says otherwise."""

    song = Lines.song
    bars = Lines.bars

    def setUp(self):
        smartedit.REDO_ON_DECK = True  # (the old redo of songs on a deck, kept under test for Undo: smartedit.on_deck)
        self.addCleanup(setattr, smartedit, "REDO_ON_DECK", False)

    def test_a_two_bar_gap_before_a_drop_is_its_build(self):
        """Dec 20 ("Champagne Drip - Me and You" on 33): 1 or 2 quiet bars right before the drop end its build; only a
        3-bar dip is a fake drop, its line where the dip starts."""
        import numpy as np
        s = self.song(96, [(32, 64), (72, 96)])
        s["F"][16:30, 1] = -5.0  # (the bass near full, then out for 2 bars, then the drop on 33)
        self.assertEqual(smartcues._lined(s["F"], 32), 32)
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Drop 1"], b["Build-up 1"]), (33.0, 17.0))  # (the build's bass comes in on 17: build())
        self.assertNotIn("Drop 1 Hit", b)
        F = np.array(s["F"])
        F[16:29, 1], F[29, 1] = -5.0, -30.0  # (out for 3 bars: a fake drop, its line on 30)
        self.assertEqual(smartcues._lined(F, 32), 29)

    def test_a_half_bar_grid_drop_both_hear_wins_a_tie(self):
        """Dec 20 ("John Summit - LIGHTS GO OUT (DENNETT REMIX)" on 29): rekordbox's grid half a bar off, its Drop on
        27 with the bass only coming in halfway through that bar: the line a bar on, as the waveform hears it; that
        first drop, both agreeing, wins a tie with a later one on another line."""
        s = self.song(96, [(28, 43), (71, 87)])
        s["F"][27, 1] = -8.0  # (half in)
        parts = [(-0.5, "Intro"), (23.0, "Build-up"), (27.0, "Drop"), (43.0, "Breakdown"), (67.0, "Build-up"),
                 (71.0, "Drop"), (87.0, "Outro")]
        self.assertEqual(smartcues.phase(s["F"], parts, -0.5), 4)

    def tipsy(self, dips=()):
        """As "Capochino - Tipsy" is heard: the bass comes in on 19.1 and 43.1, rekordbox's Drops there too."""
        s = self.song(64, [(18, 34), (42, 58)], dips)
        s["parts"] = [(0.0, "Intro"), (2.0, "Build-up"), (14.0, "Build-up"), (18.0, "Drop"), (34.0, "Build-up"),
                      (42.0, "Drop"), (58.0, "Outro")]
        return s

    def test_lines_from_the_real_drop(self):
        s = self.tipsy()
        self.assertEqual(smartcues.rises(s["F"]), [18, 42])
        self.assertEqual(smartcues.phase(s["F"], s["parts"]), 2)
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Start"], b["Build-up 1"], b["Drop 1"], b["Drop 2"]), (1.0, 11.0, 19.0, 43.0))
        self.assertTrue(all((x - 19) % 8 == 0 for l, x in b.items() if l != "Start"), b)  # (8k bars apart)
        self.assertEqual(smartcues.phase(s["F"], []), 2)  # (the waveform alone says so too)

    def test_drops_on_1_1s_lines_stay(self):
        s = self.song(64, [(16, 32), (40, 56)])
        s["parts"] = [(0.0, "Intro"), (8.0, "Build-up"), (16.0, "Drop"), (32.0, "Build-up"), (40.0, "Drop")]
        self.assertEqual(smartcues.phase(s["F"], s["parts"]), 0)
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Build-up 1"], b["Drop 1"], b["Drop 2"]), (9.0, 17.0, 41.0))

    def test_a_fake_drop_keeps_its_line_and_gets_its_hit(self):
        s = self.song(64, [(16, 32), (40, 56)], dips=(16, 17))  # (its sub-bass holds back 2 bars, then hits)
        s["parts"] = [(0.0, "Intro"), (8.0, "Build-up"), (16.0, "Drop"), (32.0, "Build-up"), (40.0, "Drop")]
        self.assertEqual(smartcues.phase(s["F"], s["parts"]), 0)
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Drop 1"], b["Drop 1 Hit"], b["Drop 2"]), (17.0, 19.0, 41.0))
        full = [(8 * k, "Drop %d" % (k + 1)) for k in range(8)]  # (no pad free: no hit, the line only)
        self.assertNotIn((10, "Drop 1 Hit"), smartcues.lines(full + [(10, "Drop 1 Hit")]))

    def test_a_held_song_follows_the_fresh_looks_lines(self):
        have = {"bar": 2.0, "down": 0.0, "lead": 0, "from": "rekordbox", "done": ["truth"], "put": ["0", "1", "2"],
                "points": [{"id": "0", "s": 8 * 2.0, "label": "Build-up 1"}, {"id": "1", "s": 16 * 2.0,
                           "label": "Drop 1"}, {"id": "2", "s": 40 * 2.0, "label": "Drop 2"}]}
        heard = {"points": [{"s": 18 * 2.0, "label": "Drop 1"}]}  # (the fresh look: lines 2 bars on)
        b = self.bars(smartcues.ruled(have, heard, {})["points"])
        self.assertEqual((b["Build-up 1"], b["Drop 1"], b["Drop 2"]), (11.0, 19.0, 43.0))

    def test_redo_fills_free_pads_past_a_start_cue_of_yours(self):
        """Tipsy (Dec 19): its only cue of yours is "1.1Bars" on the song's start; the redo's new parts still go on
        its free pads (cues.smart_refill), as for a song with none of yours. One of yours mid-song: none do."""
        old = [(0, "Intro"), (8, "Build-up 1"), (16, "Drop 1"), (40, "Drop 2"), (56, "Outro")]
        have = {"bar": 2.0, "down": 0.0, "lead": 0, "from": "rekordbox", "done": ["truth"], "re": 5, "v": 5,
                "put": ["0", "1", "2", "3", "4"], "placed": 1,
                "points": [{"id": str(i), "s": b * 2.0, "label": l} for i, (b, l) in enumerate(old)]}
        have["points"][0].update(you=True, name="1.1Bars")
        self.assertTrue(smartedit.redo_due(have))  # (VERSION raised: once more, all but yours)
        got = {"points": smartcues.phrased(self.tipsy(), {"number": True}), "bar": 2.0, "down": 0.0, "lead": 0}
        out = smartcues.rerun(have, got)
        b = {p["label"]: (p["s"] / 2.0 + 1, p["id"]) for p in out["points"]}
        self.assertEqual(b["Intro"], (1.0, "0"))  # (yours, exactly as it was)
        self.assertEqual((b["Drop 1"][0], b["Drop 2"][0], b["Build-up 1"][0]), (19.0, 43.0, 11.0))
        self.assertEqual(b["Build-up 2"][0], 35.0)  # (8 bars before Drop 2: its Build-up, Dec 19)
        self.assertEqual(out["fill"], [b["Build-up 2"][1]])
        self.assertTrue([p for p in out["points"] if p["id"] == "0"][0]["you"])
        have["points"][2].update(you=True, name="Drop 1")  # (your Drop 1 mid-song, renamed by you: it stays, and no
        # new parts for the pads)
        out = smartcues.rerun(have, got)
        self.assertEqual(out["fill"], [])
        self.assertEqual([p["s"] for p in out["points"] if p["id"] == "2"], [32.0])
        self.assertFalse(smartedit.redo_due({**have, "points": [dict(p, you=True, name=p["label"])
                                                                  for p in have["points"]]}))


class BuildUps(unittest.TestCase):
    """Dec 19 (Michael: "it makes no sense to have just a drop queue without a build-up queue before"; "it hsoudl be
    either 8 or 16 bars really jsut depedns on what actauly makes sens for the sogn given teh wave form"): every Drop
    has its Build-up, 8 or 16 bars before it where the waveform says (8 when it doesn't say), numbered in song order;
    Drop 1's never left off for space."""

    song = Lines.song
    bars = Lines.bars

    def fixion(self):
        """"FIXION - 6 Foot 7 Foot (FIXION REMIX)" as The Crate had it (Dec 19): no Build-up before Drop 1 on 25.1,
        and its "Build-up 1" on 65.1, after it."""
        old = [(1, "Intro"), (9, "Intro"), (25, "Drop 1"), (57, "Breakdown 1"), (65, "Build-up 1"), (73, "Drop 2"),
               (81, "Build-up 2"), (89, "Drop 3"), (137, "Outro")]
        return {"bar": 2.0, "down": 0.0, "lead": 0, "from": "rekordbox", "done": ["truth"],
                "points": [{"id": str(i), "s": (b - 1) * 2.0, "label": l} for i, (b, l) in enumerate(old)],
                "put": [str(i) for i in range(len(old))]}

    def test_a_build_up_before_every_drop(self):
        pts = smartcues.phrased(self.song(96, [(16, 32), (40, 56), (64, 80)]), {"number": True})
        b = self.bars(pts)
        for k in (1, 2, 3):
            self.assertEqual(b[f"Drop {k}"] - b[f"Build-up {k}"], 8, pts)
        self.assertEqual((b["Build-up 1"], b["Build-up 2"], b["Build-up 3"]), (9.0, 33.0, 57.0))

    def test_numbered_in_song_order(self):
        """Each Build-up k comes just before Drop k: never a "Build-up 1" after Drop 1 (FIXION, Dec 19)."""
        have = self.fixion()
        got = smartcues.remap(dict(have), smartcues.ruled(have, {"points": []}, {"number": True}))
        b = [(p["s"] / 2.0 + 1, p["label"]) for p in got["points"]]
        self.assertEqual([x for x in b if x[1].split(" ")[0] in ("Build-up", "Drop", "Breakdown")],
                         [(17.0, "Build-up 1"), (25.0, "Drop 1"), (57.0, "Breakdown 1"), (65.0, "Build-up 2"),
                          (73.0, "Drop 2"), (81.0, "Build-up 3"), (89.0, "Drop 3")])
        ids = {l: p["id"] for p, (_, l) in zip(got["points"], b)}
        self.assertEqual((ids["Build-up 2"], ids["Build-up 3"]), ("4", "6"))  # (the same cues, renamed)
        self.assertNotIn(ids["Build-up 1"], have["put"])  # (new: on a free pad, a Fill)
        smartcues.renumber(pts := [{"s": 10.0, "label": "Drop"}, {"s": 2.0, "label": "Build-up"},
                                   {"s": 30.0, "label": "Drop"}, {"s": 22.0, "label": "Build-up"}])
        self.assertEqual([p["label"] for p in sorted(pts, key=lambda p: p["s"])],
                         ["Build-up", "Drop", "Build-up 2", "Drop 2"])  # (unnumbered: the first has no number)

    def test_drop_1s_build_up_kept_when_pads_are_short(self):
        import cues
        pts = smartcues.phrased(self.song(160, [(24, 40), (48, 64), (88, 104), (128, 144)]), {"number": True})
        labels = [p["label"] for p in pts]
        self.assertEqual(len(pts), smartcues.PADS)
        self.assertIn("Build-up 1", labels)
        self.assertLess(labels.index("Build-up 1"), labels.index("Drop 1"))
        rank = lambda l: cues.importance({"label": l})  # noqa: E731 (on a deck's free pads, a new one on a Fill)
        self.assertEqual(rank("Build-up"), rank("Build-up 1"))
        self.assertTrue(rank("Build-up 1") < min(rank(l) for l in ("Breakdown 1", "Drop 2 Hit", "Build-up 3")))

    def test_a_drop_9_bars_in_or_more_gets_its_build_up(self):
        """Dec 20 (Rumble, Victory Lap, Beautiful Life): Drop 1 on 13.1 still gets Build-up 1 8 bars before it, on 5.1,
        a few bars after 1.1; a Drop 1 on 9.1 has 1.1 for its build-up."""
        b = self.bars(smartcues.phrased(self.song(64, [(12, 28), (36, 52)]), {"number": True}))
        self.assertEqual((b["Build-up 1"], b["Drop 1"]), (5.0, 13.0))
        b = self.bars(smartcues.phrased(self.song(64, [(8, 24), (32, 48)]), {"number": True}))
        self.assertEqual(b["Drop 1"], 9.0)
        self.assertNotIn("Build-up 1", b)

    def test_a_16_bar_riser_picks_16(self):
        import numpy as np
        s = self.song(64, [(32, 48)])
        s["F"][:16, 0], s["F"][:16, 2] = -20, -40  # (a quiet intro)
        s["F"][16:32, 0], s["F"][16:32, 2] = -14, np.linspace(-30, -10, 16)  # (a riser from 17.1)
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Build-up 1"], b["Drop 1"]), (17.0, 33.0))
        self.assertEqual(smartcues.lead(s["F"], [], 32, 8), 16)

    def test_a_plain_intro_picks_8(self):
        s = self.song(64, [(32, 48)])
        b = self.bars(smartcues.phrased(s, {"number": True}))
        self.assertEqual((b["Build-up 1"], b["Drop 1"]), (25.0, 33.0))
        self.assertEqual(smartcues.lead(s["F"], [], 32, 8), 8)
        self.assertEqual(smartcues.lead(s["F"], [], 32, 8, base=16), 16)  # (your style: 16 when the waveform agrees)
        self.assertEqual(smartcues.lead(s["F"], [(16.0, "Intro"), (24.0, "Build-up")], 32, 8, base=16), 16)
        self.assertEqual(smartcues.lead(s["F"], [(8.0, "Intro"), (16.0, "Build-up")], 32, 8), 8)  # (rekordbox's
        # alone, the waveform flat: 8)
        s["F"][16:, 2] = -27  # (the highs come up some on 17.1, where rekordbox starts its Build-up: 16)
        self.assertEqual(smartcues.lead(s["F"], [(8.0, "Intro"), (16.0, "Build-up")], 32, 8), 16)

    def test_a_breakdown_lands_on_the_waveform_change(self):
        """Where the bass leaves, on the nearest 8-bar line from the drop (3 bars on: that line; 5 on: the next)."""
        for leaves, at in ((35, 33.0), (37, 41.0)):
            b = self.bars(smartcues.phrased(self.song(96, [(16, leaves), (56, 72)]), {"number": True}))
            self.assertEqual((b["Drop 1"], b["Breakdown 1"], b["Drop 2"]), (17.0, at, 57.0), leaves)
            self.assertEqual((b["Breakdown 1"] - b["Drop 1"]) % 8, 0)
            self.assertEqual(b["Drop 2"] - b["Build-up 2"], 8)

    def test_learn_keeps_your_build_up_gap(self):
        import cuelearn
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, {"all": {"flags": {"number": True}, "shape": {"songs": 4, "build_to_drop": 16}}},
                                at=1000)
            self.assertEqual(cuelearn.styled(d)[1]["up"], 16)
            self.assertEqual(smartcues.learnt(d)["up"], 16)
            cuelearn.save_style(d, {"all": {"flags": {"number": True}, "shape": {"songs": 4, "build_to_drop": 8}}},
                                at=2000)
            self.assertNotIn("up", smartcues.learnt(d))  # (8 is the default: other songs' tags stay as they were)


class Style(unittest.TestCase):
    """The style learnt, as one small portable file (style.json): bars and part names only."""

    def tru(self, cues):
        import cuelearn
        out = cuelearn.truth([(2.0 * (b - 1), n, None) for b, n, *_ in cues], [2.0 * i for i in range(129)])
        for t, c in zip(out, cues):
            t["pad"] = c[2] if len(c) > 2 else None
        return out

    def test_learns_the_8_bar_habit_and_the_hit(self):
        import cuelearn
        song = {"F": [[0, 0]] * 96}
        ex = [(song, self.tru([(1, "1.1 Bars"), (9, "Intro", "hot:B"), (25, "Build-up 1", "hot:C"), (33, "Drop 1", "hot:D"),
                               (35, "Drop 1 hit"), (81, "Outro")])),
              (song, self.tru([(1, "Intro", "hot:B"), (17, "Build-up 1", "hot:C"), (25, "Drop 1", "hot:D"), (81, "Outro")])),
              (song, self.tru([(3, "Intro"), (18, "Drop 1")]))]
        sh = cuelearn.shape(ex)
        self.assertEqual((sh["songs"], sh["eight"], sh["lines"], sh["hit"]), (3, 2, 8, 1))
        self.assertEqual(sh["build_to_drop"], 8)
        self.assertEqual(sh["pads"]["Drop"], "D")
        self.assertEqual(sh["outro_left"], 16)
        self.assertEqual((sh["cues"], sh["on8"]), (10, 8))
        self.assertIn("8 of your 10 cues sit on 8-bar lines (bar 1, 9, 17...); cues every 8 bars: yes, every cue on them in 2"
                      " of 3 songs", cuelearn.said(sh))

    def test_style_file_cloud_newer_wins_and_summary_is_anonymous(self):
        import cuelearn
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(cuelearn.load_style(d))
            cuelearn.save_style(d, {"all": {"step": {"full": 2.0}, "flags": {"number": True},
                                            "shape": {"songs": 4, "names": ["Intro", "Drop"], "at": {"Drop": 33}}},
                                    "groups": {"bass": {"step": {"full": 4.5}, "shape": {"songs": 5}}}}, at=1000)
            self.assertEqual(cuelearn.load_style(d)["style"]["all"]["step"], {"full": 2.0})
            self.assertEqual(cuelearn.styled(d)[0], {"full": 2.0})
            stale = {"version": 1, "updated": 500, "style": {"all": {"step": {"full": 4.5}}}}
            self.assertEqual(cuelearn.load_style(d, stale)["updated"], 1000)  # (an older cloud copy loses)
            newer = {"version": 1, "updated": 2000, "style": {"all": {"step": {"outro": 8}}}}
            with open(os.path.join(d, cuelearn.CLOUD), "w") as f:
                json.dump(newer, f)
            self.assertEqual(cuelearn.load_style(d)["updated"], 2000)  # (the account's newer one wins...)
            with open(os.path.join(d, cuelearn.STYLE)) as f:
                self.assertEqual(json.load(f)["style"]["all"]["step"], {"outro": 8})  # (...and is kept here)
            self.assertIsNone(cuelearn.load_style(d, {"version": 99, "updated": 9999, "style": {}})["style"].get("x"))
            cuelearn.save_style(d, {"all": {"shape": {"songs": 3, "names": ["Drop", "/Users/x/Music/a.mp3"],
                                                      "path": "~/Music/song.mp3"}},
                                    "groups": {"bass": {"shape": {"songs": 3}}, "Some Song.mp3": {}}}, at=3000)
            out = json.dumps(cuelearn.summary(d))
            self.assertNotIn("Music", out)
            self.assertNotIn(".mp3", out)
            self.assertIn('"bass"', out)

    def test_the_accounts_style_taken_after_style_json_is_the_one_used(self):
        """Another Mac learnt since: the account's style (cloud._take_style: smart-learn.json, newer) is the one used,
        not the older style.json left here (Codex). An older one taken stays behind style.json."""
        import cloud, cuelearn
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, {"all": {"step": {"full": 2.0}}}, at=1000)
            cloud._take_style(d, {"step": {"full": 4.5}}, 2000)
            self.assertEqual(cuelearn.styled(d)[0], {"full": 4.5})
            cloud._take_style(d, {"step": {"full": 4.5}}, 500)
            self.assertEqual(cuelearn.styled(d)[0], {"full": 2.0})

    def test_reset_isnt_undone_by_the_accounts_copy(self):
        """Reset goes back to the built-in settings, and the account's older copy of the style doesn't bring the
        learnt one back."""
        import cuelearn
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, {"all": {"step": {"full": 2.0}}}, at=1000)
            with open(os.path.join(d, cuelearn.CLOUD), "w") as f:
                json.dump({"version": 1, "updated": 2000, "style": {"all": {"step": {"full": 4.5}}}}, f)
            cuelearn.reset(d)
            self.assertEqual(cuelearn.styled(d)[0], {})
            self.assertEqual(cuelearn.styled(d, "a.mp3")[0], {})

    def test_style_file_keeps_only_known_keys_and_numbers(self):
        """style.json is an allow-list: a song name, a path or an email can't get in, wherever it's put."""
        import cuelearn
        junk = "Artist - Song Name", "me@example.com", "Music/Artist - Title.mp3"
        sty = {"all": {"step": {"full": 2.0, "names": "Artist - Song Name", "evil": junk[2], "snap": True},
                       "flags": {"number": True, junk[1]: True, "bars": "yes"},
                       "shape": {"songs": 4, "names": ["Intro", junk[0], junk[1], "Drop"],
                                 "at": {"Drop": 33, junk[0]: 9}, "pads": {"Drop": "D", "Intro": junk[0]},
                                 "colors": {"Drop": "#e62828", "Intro": junk[1]}, "secret": junk[0], "intro": junk[2]},
                       "songs": 4, "rel": junk[2]},
               "groups": {"bass": {"step": {"full": 4.5}, "shape": {"songs": 5}}, junk[0]: {"songs": 3}},
               "counts": {"bass": 5, junk[1]: 2}, "rel": junk[2], "email": junk[1]}
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, sty, at=1000)
            with open(os.path.join(d, cuelearn.STYLE)) as f:
                text = f.read()
            for bad in junk + ("Artist", "Song", "@", ".mp3", "evil", "secret", "rel", "email"):
                self.assertNotIn(bad, text)
            got = cuelearn.load_style(d)["style"]
            self.assertEqual(got["all"]["step"], {"full": 2.0})
            self.assertEqual(got["all"]["flags"], {"number": True})
            self.assertEqual(got["all"]["shape"]["names"], ["Intro", "Drop"])
            self.assertEqual((got["all"]["shape"]["at"], got["all"]["shape"]["pads"], got["all"]["shape"]["colors"]),
                             ({"Drop": 33}, {"Drop": "D"}, {"Drop": "#e62828"}))
            self.assertEqual((list(got["groups"]), got["counts"]), (["bass"], {"bass": 5}))
            cloud = {"version": 1, "updated": 2000, "style": {"all": {"step": {"outro": 8}, "x": junk[0]}}}
            self.assertNotIn("Artist", json.dumps(cuelearn.load_style(d, cloud)))  # (an account's copy too)
            self.assertNotIn("Artist", json.dumps(cuelearn.summary(d)))

    def test_genre_groups(self):
        import cuelearn
        self.assertEqual([cuelearn.group(g) for g in ("Dubstep", "riddim", "Tech House", "House", "Hip Hop", "", None)],
                         ["bass", "bass", "open", "house", "hiphop", "open", "open"])
        with tempfile.TemporaryDirectory() as d:
            cuelearn.save_style(d, {"all": {"step": {"full": 2.0}}, "groups": {"bass": {"step": {"full": 4.5}}}})
            cuelearn.save(d, {"group_of": {"wub.mp3": "bass", "pop.mp3": "open"}})
            self.assertEqual(smartcues.learnt(d, "wub.mp3")["full"], 4.5)
            self.assertEqual(smartcues.learnt(d, "pop.mp3")["full"], 2.0)  # (too few of its own: the overall style)
            self.assertEqual(smartcues.learnt(d, "new.mp3")["full"], 2.0)

    def test_a_songs_group_by_its_tags_folder_and_tempo_else_the_librarys_own(self):
        import cuelearn
        from unittest import mock
        sg = cuelearn.song_group
        self.assertEqual(sg({"genres": [], "guess": ["Dubstep"]}), "bass")  # (a Liked Song not filed yet)
        self.assertEqual(sg({"genres": ["Electro"], "tag_genre": "Electro/Dubstep/Dance"}), "bass")
        self.assertEqual(sg({"genres": ["Bass House"]}), "house")
        self.assertEqual(sg({"genres": [], "rel": "Riddim/x.mp3"}), "bass")  # (its folder)
        self.assertEqual(sg({"genres": [], "bpm": 145.0}), "bass")  # (half-time, nothing else said)
        self.assertEqual(sg({"genres": ["Pop"], "bpm": 145.0}), "open")
        self.assertIsNone(sg({"genres": ["Electro"], "bpm": 124.0}))
        lib = [{"rel": "a.mp3", "genres": ["Dubstep"]}, {"rel": "b.mp3", "genres": ["Riddim"]},
               {"rel": "c.mp3", "genres": ["House"]}, {"rel": "d.mp3", "genres": ["Electro"]}, {"rel": "e.mp3", "genres": []}]
        with mock.patch("dj.library", return_value=lib):
            self.assertEqual(cuelearn.groups_of("x", "y"), {"a.mp3": "bass", "b.mp3": "bass", "c.mp3": "house",
                                                            "d.mp3": "bass", "e.mp3": "bass"})  # (unclear: the main one)
        with mock.patch("dj.library", return_value=[dict(x, genres=["House"]) for x in lib[:3]] + lib[3:]):
            self.assertEqual(cuelearn.groups_of("x", "y")["e.mp3"], "house")  # (another DJ's library: its own)
        with mock.patch("dj.library", return_value=lib[3:]):
            self.assertEqual(set(cuelearn.groups_of("x", "y").values()), {"open"})


if __name__ == "__main__":
    unittest.main()
