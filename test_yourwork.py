"""What you do in rekordbox (this Mac's library or the USB's own) or on a deck always wins over what The Crate does by
itself (yourwork.py). Libraries are in memory (test_smartcues.Fake), songs invented: nothing of yours is touched.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_yourwork"""
import json, os, time, unittest

import cueedit, cues, safesync, smartcues, smartedit, yourwork
import test_cue_redo
from test_cue_redo import OLD, at
from test_smartcues import Fake

A, B, C = ({"ms": ms, "name": n} for ms, n in ((1000, "One"), (9000, "Two"), (17000, "Three")))
SONG = "his.aiff"  # (an MP3's cues on Engine are kept apart until its clock is measured)


class Base(unittest.TestCase):
    tearDown = test_cue_redo.Redo.tearDown
    sync, placed, due = test_cue_redo.Redo.sync, test_cue_redo.Redo.placed, test_cue_redo.Redo.due

    def setUp(self):
        test_cue_redo.Redo.setUp(self)
        self.rels[1] = SONG
        open(os.path.join(self.src, SONG), "wb").close()

    def four(self, pads=None):
        """The song with these pads on rekordbox, Engine and the stick's database and files, in step."""
        pads = {"hot:A": A, "hot:B": B, "hot:C": C} if pads is None else pads
        out = [Fake(n, k, {SONG: {q: cues.project(k, q, v, SONG) for q, v in pads.items()}})
               for n, k in (("mac", "mac"), ("engine@X", "engine"), ("usbdb@X", "usbdb"), ("usbanlz@X", "usbanlz"))]
        self.sync(out, smart="off")
        self.age()
        return out

    def age(self, by=100):
        """The last run was a while ago."""
        path = os.path.join(self.dir, "cues-state.json")
        state = cues.load(path, {})
        state["readAt"] = {n: t - by for n, t in (state.get("readAt") or {}).items()}
        cues.save(path, state)
        os.utime(path, (time.time() - by,) * 2)

    def now(self, *places):
        for p in places:  # (a deck's or a stick's files' own time)
            p.have[SONG]["time"] = time.time()

    def names(self, p, rel=SONG):
        return {k: v.get("name") for k, v in p.cues(rel).items() if v}


class Deleted(Base):
    def gone_everywhere(self, places, key="hot:B"):
        for _ in range(2):  # (and it never comes back)
            got = self.sync(places, smart="off")
            self.assertEqual([p.name for p in places if key in p.cues(SONG)], [], got["problems"])
        self.assertEqual(self.names(places[0]), {"hot:A": "One", "hot:C": "Three"})

    def test_a_cue_you_delete_in_rekordbox_on_the_mac_goes_everywhere(self):
        places = self.four()
        places[0].have[SONG]["cues"].pop("hot:B")
        self.gone_everywhere(places)

    def test_one_you_delete_on_the_stick_goes_everywhere_too(self):
        places = self.four()
        self.now(places[3])
        places[3].have[SONG]["cues"].pop("hot:B")  # (its files: rekordbox writes its database later)
        self.gone_everywhere(places)

    def test_one_you_delete_on_the_deck_goes_everywhere_too(self):
        places = self.four()
        self.now(places[1])
        places[1].have[SONG]["cues"].pop("hot:B")
        self.gone_everywhere(places)

    def test_with_the_stick_away_it_comes_off_when_its_in_again(self):
        places = self.four()
        places[0].have[SONG]["cues"].pop("hot:B")
        self.sync(places[:1], smart="off")
        self.assertNotIn("hot:B", places[0].cues(SONG))
        self.gone_everywhere(places)

    def test_deleted_while_rekordbox_is_open_it_comes_off_the_stick_once_its_closed(self):
        places = self.four()
        places[0].have[SONG]["cues"].pop("hot:B")
        for p in (places[0], *places[2:]):
            p.writable = False
        self.sync(places, smart="off")
        for p in places:
            p.writable = True
        self.gone_everywhere(places)

    def test_a_place_that_never_had_it_still_gets_it(self):
        places = self.four()
        new = Fake("engine@Y", "engine", {SONG: {}})
        self.sync(places + [new], smart="off")
        self.assertEqual(self.names(new), {"hot:A": "One", "hot:B": "Two", "hot:C": "Three"})

    def test_a_write_that_failed_last_time_is_sent_again(self):
        places = self.four()
        places[0].have[SONG]["cues"]["hot:D"] = {"ms": 25000, "name": "Four"}
        places[2].writable = places[3].writable = False
        self.sync(places, smart="off")
        self.assertNotIn("hot:D", places[3].cues(SONG))
        places[2].writable = places[3].writable = True
        self.age()
        self.now(places[3])
        self.sync(places, smart="off")
        self.assertIn("hot:D", places[3].cues(SONG))

    def test_a_song_put_in_the_library_again_gets_its_cues_back(self):
        places = self.four()
        places[0].have[SONG]["cues"].clear()
        places[0].have[SONG]["created"] = time.time()
        self.sync(places, smart="off")
        self.assertEqual(self.names(places[0]), {"hot:A": "One", "hot:B": "Two", "hot:C": "Three"})

    def test_when_it_cant_be_told_rekordbox_keeps_its_song_as_it_is_and_its_said(self):
        places = self.four()
        path = os.path.join(self.dir, "cues-state.json")
        cues.save(path, {**cues.load(path, {}), "rbCount": 7})
        places[0].count = 7  # (rekordbox changed nothing since)
        places[0].have[SONG]["cues"].pop("hot:B")
        got = self.sync(places, smart="off")
        self.assertEqual(self.names(places[0]), {"hot:A": "One", "hot:C": "Three"})
        self.assertTrue(any("left exactly as rekordbox has" in p for p in got["problems"]), got["problems"])

    def test_a_stick_wiped_says_nothing(self):
        places = self.four()
        both = {r: {"cues": dict(places[0].have[SONG]["cues"])} for r in self.rels}
        self.rels += [f"n{i}.mp3" for i in range(6)]
        for p in places:
            p.have = {r: json.loads(json.dumps(p.have[SONG])) for r in self.rels}
        self.sync(places, smart="off")
        self.age()
        for h in places[3].have.values():
            h["cues"], h["time"] = {}, time.time()
        self.sync(places, smart="off")
        self.assertEqual(self.names(places[0]), {k: v["name"] for k, v in both[SONG]["cues"].items()})
        self.assertEqual(self.names(places[3]), self.names(places[0]))


class Whole(Base):
    """A song you changed is yours as a whole."""

    def changed(self, i, do):
        mac, usb = places = self.placed()
        self.due()
        self.age()
        do(places[i].have[SONG]["cues"])
        want = json.loads(json.dumps(places[i].have[SONG]["cues"]))
        for _ in range(2):
            self.sync([mac, usb])
            self.assertEqual(mac.cues(SONG), want)
            self.assertEqual({k: cues.project("mac", k, v, SONG) for k, v in usb.cues(SONG).items()}, want)
        self.assertNotEqual([v["ms"] for v in mac.cues("pure.mp3").values()],
                            [v["ms"] for v in want.values()][:4])  # (the redo went on in the others)
        song = smartcues.load(self.dir)["songs"][SONG]
        self.assertFalse(song.get("fill") or song.get("redid"))

    def test_moved_in_rekordbox(self):
        self.changed(0, lambda c: c["hot:B"].update(ms=c["hot:B"]["ms"] + 470))

    def test_renamed(self):
        self.changed(0, lambda c: c["hot:C"].update(name="Mine"))

    def test_added(self):
        self.changed(0, lambda c: c.update({"hot:G": {"ms": 60000, "name": "Mine"}}))

    def test_deleted(self):
        self.changed(0, lambda c: c.pop("hot:A"))

    def test_recoloured(self):
        self.changed(0, lambda c: c["hot:C"].update(color="#28e214"))

    def test_moved_on_the_stick(self):
        self.changed(1, lambda c: c["hot:B"].update(ms=c["hot:B"]["ms"] + 470))

    def test_deleted_on_the_stick(self):
        self.changed(1, lambda c: c.pop("hot:A"))

    def test_changed_in_both_each_cue_goes_everywhere(self):
        """A cue changed on the Mac and another on the stick: both go in, whichever was last."""
        for first, last in ((0, 1), (1, 0)):
            with self.subTest(last=last):
                self.tearDown()
                self.setUp()
                places = self.placed()
                self.age()
                for i, when, pad, name in ((first, 50, "hot:A", "Early"), (last, 20, "hot:B", "Late")):
                    h = places[i].have[SONG]
                    h["cues"][pad]["name"], h["time"] = name, time.time() - when
                places[first].have[SONG]["cues"]["hot:G"] = {"ms": 60000, "name": "Early too"}
                want = {**self.names(places[last]), "hot:A": "Early", "hot:G": "Early too"}
                for _ in range(2):
                    self.sync(places)
                    self.assertEqual([self.names(p) for p in places], [want] * 2)
                    self.age()

    def test_every_cue_taken_out_the_song_stays_empty(self):
        """Emptied by you is no song without cues: no auto cue fills it, now or on a later run."""
        for i in (0, 1):
            for smart in ("all", "new"):
                with self.subTest(place=("mac", "stick")[i], smart=smart):
                    self.tearDown()
                    self.setUp()
                    places = self.placed()
                    self.due()
                    self.age()
                    places[i].have[SONG]["cues"].clear()
                    self.now(places[i])
                    for _ in range(3):
                        got = self.sync(places, smart=smart)
                        self.assertEqual([p.cues(SONG) for p in places], [{}, {}])
                        self.age()
                    self.assertTrue(places[0].cues("pure.mp3"))
                    self.assertEqual(got["yours"], "")  # (said once, on the run that took it in)

    def test_a_cue_out_that_an_earlier_run_saw_but_never_took_in(self):
        """A version before this one read the stick while rekordbox was open: a cue you had taken out of its file was
        noted ("held"), but stayed in the shared cues and the other libraries, where another cue had its old name again.
        The file has the whole song, names too. And an emptied one stays empty."""
        for i, kind in ((1, "usbanlz"), (0, "mac")):
            for emptied in (False, True):
                with self.subTest(place=kind, emptied=emptied):
                    self.tearDown()
                    self.setUp()
                    mac, usb = self.placed()
                    places = [mac, usb]
                    engine = Fake("engine@X", "engine", {SONG: {k: cues.project("engine", k, v, SONG)
                                                               for k, v in mac.cues(SONG).items()}})
                    self.due()
                    self.sync(places + [engine], smart="off")
                    src, path = places[i], os.path.join(self.dir, "cues-state.json")
                    have = src.have[SONG]["cues"]
                    have.clear() if emptied else have.pop("hot:B")
                    src.have[SONG]["time"] = time.time() - 50
                    state = cues.load(path, {})
                    for k, v in have.items():  # (named in the file, as it was in step; the shared one has another)
                        v["name"] = "Drop 1 (25.1)" if k == "hot:C" else v["name"]
                        state["tracks"][SONG][src.name][k]["name"] = v["name"]
                    state.setdefault("held", {}).setdefault(src.name, {})[SONG] = json.loads(json.dumps(have))
                    state.pop("readAt", None)
                    cues.save(path, state)
                    want = {k: (v["ms"], v["name"]) for k, v in have.items()}
                    for _ in range(3):
                        self.sync([mac, usb, engine])
                        for p in (mac, usb, engine):
                            self.assertEqual({k: (v["ms"], v["name"]) for k, v in p.cues(SONG).items() if v}, want, p.name)

    def test_the_log_says_what_was_kept(self):
        places = self.placed()
        self.age()
        self.assertEqual(self.sync(places)["yours"], "")
        self.age()
        places[0].have[SONG]["cues"]["hot:C"]["name"] = "Mine"
        self.assertIn("1 song you changed kept as you left it", self.sync(places)["yours"])

    def test_a_decks_own_save_of_the_stick_isnt_yours(self):
        """Every cue later by the file's start, or in the deck's own colour, and nothing else: one cue off by itself,
        or by more, is yours."""
        base = {"hot:A": A, "hot:B": B, "hot:C": C}
        base = {k: dict(v, color="#10b176") for k, v in base.items()}
        for want, by in ((False, dict.fromkeys(base, 51)), (True, {"hot:B": 51}), (True, dict.fromkeys(base, 400))):
            with self.subTest(by=by):
                have = {k: dict(v, ms=v["ms"] + by.get(k, 0)) for k, v in base.items()}
                got = yourwork._players_save(Fake("usbdb@X", "usbdb", {}), SONG, set(by), have, base, base)
                self.assertEqual(got, set() if want else set(by))

    def test_add_auto_cues_hands_it_back(self):
        mac, usb = self.placed()
        self.age()
        mac.have[SONG]["cues"]["hot:C"]["name"] = "Mine"
        self.sync([mac, usb])
        self.assertIn(SONG, smartcues.load(self.dir)["yours"])
        data = smartcues.load(self.dir)
        smartedit.apply(data, [{"op": "add", "files": [SONG]}])
        self.assertNotIn(SONG, data["yours"])


class Page(Base):
    """A slot you set in the Cue Editor before you took its cue out in rekordbox: out it stays."""

    def edit(self, when):
        cueedit.queue(self.dir, SONG, {"hot:B": A}, {"hot:B": {"ms": 9100, "name": "Page"}})
        got = cueedit.pending(self.dir)
        got[SONG]["t"] = when
        got[SONG].pop("times", None)
        cueedit.pending, self.was = (lambda d: got), cueedit.pending
        self.addCleanup(setattr, cueedit, "pending", self.was)

    def run_it(self, when):
        places = self.four()
        self.edit(when)
        places[0].have[SONG]["cues"].pop("hot:B")
        places[0].have[SONG]["changed"] = time.time() - 30
        self.sync(places, smart="off")
        return [self.names(p).get("hot:B") for p in places]

    def test_an_older_edit_stays_out(self):
        self.assertEqual(self.run_it(time.time() - 60), [None] * 4)

    def test_a_newer_edit_goes_in(self):
        self.assertEqual(self.run_it(time.time()), ["Page"] * 4)

    def page_pad(self, i, half, *, age=60, do=None, want=None, lost=False):
        """The page's edit of B age seconds ago, then do() to the song in rekordbox 30 s ago (i: which place; half:
        rekordbox was open, so the page's edit reached Engine alone and waits for the rest)."""
        self.tearDown()
        self.setUp()
        places = self.four()
        cueedit.queue(self.dir, SONG, {"hot:B": B}, {"hot:B": {"ms": 9100, "name": "Page"}}, time.time() - age)
        if half:
            for p in (places[0], *places[2:]):
                p.writable = False
            self.sync(places, smart="off")
            self.assertEqual(self.names(places[1])["hot:B"], "Page")
            for p in places:
                p.writable = True
            self.age()
        do(places[i].have[SONG]["cues"])
        places[i].have[SONG].update(time=time.time() - 30, changed=time.time() - 30)
        for _ in range(2):
            self.sync(places, smart="off")
            self.assertEqual([self.names(p) for p in places], [want] * 4)
        self.assertEqual(cueedit.pending(self.dir), {})
        kept = [c for r in cues.load(os.path.join(self.dir, "cues-history.json"), []) for c in r["changes"]
                if c.get("lost") and c["key"] == "hot:B" and (c["old"] or {}).get("name") == "Page"]
        self.assertEqual(bool(kept), lost)  # (for Undo)

    def each(self, **k):
        for i, half in ((0, False), (0, True), (3, False), (3, True)):  # (on this Mac, on the stick)
            with self.subTest(place=i, half=half):
                self.page_pad(i, half, **k)

    def test_another_cue_changed_in_rekordbox_leaves_the_pages_pad(self):
        """Each pad by its own time: the page's stays, older or newer than what you did to another cue there."""
        for age in (60, 10):
            self.each(age=age, do=lambda c: c["hot:C"].update(name="Mine"),
                      want={"hot:A": "One", "hot:B": "Page", "hot:C": "Mine"})

    def test_the_same_pad_changed_later_in_rekordbox_wins(self):
        self.each(do=lambda c: c["hot:B"].update(name="Mine"), lost=True,
                  want={"hot:A": "One", "hot:B": "Mine", "hot:C": "Three"})

    def test_the_same_pad_taken_out_later_in_rekordbox_stays_out(self):
        self.each(do=lambda c: c.pop("hot:B"), lost=True, want={"hot:A": "One", "hot:C": "Three"})

    def test_taken_out_in_the_sticks_files_an_old_copy_elsewhere_never_brings_it_back(self):
        """The page moved H and it reached Engine; then G was moved and H taken out in rekordbox on the stick. Its files
        have that, while this Mac's library and the stick's database still list the old H."""
        pads = {"hot:A": A, "hot:G": {"ms": 107118, "name": "Break"}, "hot:H": {"ms": 134547, "name": "Out (79.1)"}}
        places = self.four(pads)
        cueedit.queue(self.dir, SONG, {"hot:H": pads["hot:H"]}, {"hot:H": {"ms": 138833, "name": "Out (81.1)"}},
                      time.time() - 60)
        for p in (places[0], *places[2:]):
            p.writable = False
        self.sync(places, smart="off")
        self.assertEqual([p.cues(SONG)["hot:H"]["ms"] for p in places], [134547, 138833, 134547, 134547])
        for p in places:
            p.writable = True
        self.age()
        files = places[3].have[SONG]
        files["cues"]["hot:G"]["ms"] = 125118
        files["cues"].pop("hot:H")
        files.update(time=time.time() - 30, changed=time.time() - 30)
        for _ in range(3):
            self.sync(places, smart="off")
            self.assertEqual([{k: v["ms"] for k, v in p.cues(SONG).items()} for p in places],
                             [{"hot:A": 1000, "hot:G": 125118}] * 4)
            self.age()

    def test_each_pad_by_its_own_time(self):
        """One pad set on the page before your change in rekordbox, one after it: the later one alone goes in. And a
        cue taken out in rekordbox after its own edit stays out, with a newer edit of another pad waiting."""
        for i in (0, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places = self.four()
                cueedit.queue(self.dir, SONG, {"hot:B": A}, {"hot:B": {"ms": 9100, "name": "Page"}}, time.time() - 60)
                cueedit.queue(self.dir, SONG, {"hot:A": A}, {"hot:A": {"ms": 9200, "name": "Later"}}, time.time() - 10)
                places[i].have[SONG]["cues"]["hot:C"]["name"] = "Mine"
                places[i].have[SONG]["cues"].pop("hot:B")
                places[i].have[SONG].update(time=time.time() - 30, changed=time.time() - 30)
                for _ in range(2):
                    self.sync(places, smart="off")
                    self.assertEqual([self.names(p) for p in places], [{"hot:A": "Later", "hot:C": "Mine"}] * 4)



class Clash(Base):
    """One cue changed in two libraries since the last run, each differently: it waits for your Go, and only it."""

    def setUp(self):
        Base.setUp(self)
        self.addCleanup(setattr, cues, "GUARD", cues.GUARD)

    def go(self, places, ask=True):
        """One run as dj.py does it; the cues waiting on the chip."""
        cues.GUARD = safesync.guard(self.dir, ask)
        self.sync(places, smart="off")
        safesync.held_put(self.dir, "X", cues.GUARD)
        got = safesync.held(self.dir)
        self.age(5)
        return got

    def edit(self, p, key, when=30, **new):
        h = p.have[SONG]
        if new:
            h["cues"][key] = {**h["cues"].get(key, {}), **new}
        else:
            h["cues"].pop(key)
        h["time"] = h["changed"] = time.time() - when
        if p.kind == "mac":
            p.count = getattr(p, "count", 1) + 1  # (rekordbox's own count of its changes)
        else:
            p.touched = h["time"]

    def pad(self, places, key="hot:B"):
        return [(p.cues(SONG).get(key) or {}).get("ms") for p in places]

    def same(self, places):
        """A run more changes nothing, and nothing waits."""
        was = [json.dumps(p.have[SONG]["cues"], sort_keys=True) for p in places]
        self.assertEqual(self.go(places), [])
        self.assertEqual([json.dumps(p.have[SONG]["cues"], sort_keys=True) for p in places], was)
        self.assertNotIn("clash", cues.load(os.path.join(self.dir, "cues-state.json"), {}))

    def test_only_that_cue_waits_and_go_settles_it(self):
        for deck in (1, 3):  # (Engine, the stick's files)
            with self.subTest(deck=deck):
                self.tearDown()
                Base.setUp(self)
                places = self.four()
                self.edit(places[0], "hot:B", 40, ms=8000)
                self.edit(places[deck], "hot:B", 20, ms=12000)
                self.edit(places[0], "hot:C", 40, name="Mac")
                self.edit(places[deck], "hot:A", 20, name="Deck")
                want = self.pad(places)
                sigs = set()
                for _ in range(3):  # (it goes on waiting, as one question, though the song's files are written)
                    got = self.go(places)
                    self.assertEqual([(g["rel"], g["key"]) for g in got], [(SONG, "hot:B")])
                    self.assertEqual({got[0]["win"]["ms"], got[0]["lose"][0]["ms"]}, {8000, 12000})
                    sigs.add(got[0]["sig"])
                    self.assertEqual(self.pad(places), want)
                    self.assertEqual([[self.names(p)[k] for k in ("hot:A", "hot:C")] for p in places],
                                     [["Deck", "Mac"]] * 4)
                self.assertEqual(len(sigs), 1)
                safesync.approve(self.dir, sigs)
                self.assertEqual(self.go(places), [])
                self.assertEqual(self.pad(places), [12000] * 4)
                self.same(places)

    def test_changed_in_one_and_taken_out_in_the_other_waits(self):
        for cut, set_, last in ((0, 1, "cut"), (0, 1, "set"), (1, 0, "cut"), (1, 0, "set"), (3, 0, "cut"), (3, 1, "set")):
            with self.subTest(cut=cut, set=set_, last=last):
                self.tearDown()
                Base.setUp(self)
                places = self.four()
                self.edit(places[cut], "hot:B", 20 if last == "cut" else 40)
                self.edit(places[set_], "hot:B", 40 if last == "cut" else 20, ms=12000)
                want = self.pad(places)
                for _ in range(3):
                    got = self.go(places)
                    self.assertEqual([g["key"] for g in got], ["hot:B"])
                    self.assertEqual(self.pad(places), want)
                safesync.approve(self.dir, [got[0]["sig"]])
                self.assertEqual(self.go(places), [])
                self.assertEqual(self.pad(places), [None if last == "cut" else 12000] * 4)
                self.same(places)

    def test_a_change_in_one_place_never_waits(self):
        for i in range(4):
            with self.subTest(place=i):
                self.tearDown()
                Base.setUp(self)
                places = self.four()
                self.edit(places[i], "hot:B", ms=12000)
                self.assertEqual(self.go(places), [])
                self.assertEqual(self.pad(places), [12000] * 4)
                self.same(places)

    def test_the_same_change_in_both_isnt_one(self):
        places = self.four()
        for i in (0, 1):
            self.edit(places[i], "hot:B", ms=12000)
        self.assertEqual(self.go(places), [])
        self.assertEqual(self.pad(places), [12000] * 4)
        self.same(places)

    def test_what_the_crate_put_there_is_no_side(self):
        """The page's edit reached Engine while rekordbox was open: Engine's cue is The Crate's write. What you then do
        to the cue in rekordbox goes in by itself."""
        for i in (0, 3):
            with self.subTest(place=i):
                self.tearDown()
                Base.setUp(self)
                places = self.four()
                cueedit.queue(self.dir, SONG, {"hot:B": B}, {"hot:B": {"ms": 9500, "name": "Page"}}, time.time() - 90)
                for p in (places[0], *places[2:]):
                    p.writable = False
                self.assertEqual(self.go(places), [])
                self.assertEqual(self.pad(places)[1], 9500)
                for p in places:
                    p.writable = True
                self.edit(places[i], "hot:B", 2, ms=12000)
                self.assertEqual(self.go(places), [])
                self.assertEqual(self.pad(places), [12000] * 4)
                self.same(places)

    def test_without_asking_the_newest_wins(self):
        places = self.four()
        self.edit(places[0], "hot:B", 40, ms=8000)
        self.edit(places[1], "hot:B", 20, ms=12000)
        self.go(places, ask=False)
        self.assertEqual(self.pad(places), [12000] * 4)
        self.same(places)

    def test_it_goes_on_waiting_with_the_stick_away(self):
        places = self.four()
        self.edit(places[0], "hot:B", 40, ms=8000)
        self.edit(places[3], "hot:B", 20, ms=12000)
        self.go(places)
        self.edit(places[0], "hot:C", 1, name="Mac")
        self.go(places[:1])
        self.assertEqual(self.pad(places), [8000, 9000, 9000, 12000])
        got = self.go(places)
        self.assertEqual([g["key"] for g in got], ["hot:B"])
        self.assertEqual([self.names(p)["hot:C"] for p in places], ["Mac"] * 4)
        safesync.approve(self.dir, [got[0]["sig"]])
        self.go(places)
        self.assertEqual(self.pad(places), [12000] * 4)
        self.same(places)

    def test_put_back_in_one_place_it_waits_no_more(self):
        places = self.four()
        self.edit(places[0], "hot:B", 40, ms=8000)
        self.edit(places[1], "hot:B", 20, ms=12000)
        self.assertEqual(len(self.go(places)), 1)
        self.edit(places[0], "hot:B", 1, ms=12000)  # (you did there what the deck has)
        self.assertEqual(self.go(places), [])
        self.assertEqual(self.pad(places), [12000] * 4)
        self.same(places)


class OnTheWay(Base):
    """A cue you changed on the page or a deck, not in rekordbox yet (it was open): what you then do there to another
    cue never takes the first one back."""

    def test_a_deck_edit_of_an_auto_cue(self):
        for i in (0, 1):
            with self.subTest(place=("mac", "stick")[i]):
                self.tearDown()
                self.setUp()
                places = list(self.placed())
                deck = Fake("engine@X", "engine", {SONG: {}})
                places.append(deck)
                self.sync(places, smart="off")
                self.age()
                deck.have[SONG]["cues"]["hot:B"]["ms"] += 5000
                deck.have[SONG]["time"] = time.time() - 50
                want = deck.have[SONG]["cues"]["hot:B"]["ms"]
                places[0].writable = places[1].writable = False
                self.sync(places, smart="off")
                places[0].writable = places[1].writable = True
                self.age()
                places[i].have[SONG]["cues"]["hot:A"]["name"] = "Mine"
                places[i].have[SONG]["time"] = time.time() - 5
                for _ in range(2):
                    self.sync(places, smart="off")
                    self.assertEqual([(p.cues(SONG)["hot:A"]["name"], p.cues(SONG)["hot:B"]["ms"]) for p in places],
                                     [("Mine", want)] * 3)
                self.assertNotIn("way", cues.load(os.path.join(self.dir, "cues-state.json"), {}))


if __name__ == "__main__":
    unittest.main()
