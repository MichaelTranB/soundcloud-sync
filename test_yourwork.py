"""What you do in rekordbox (this Mac's library or the USB's own) or on a deck always wins over what The Crate does by
itself (yourwork.py). Libraries are in memory (test_smartcues.Fake), songs invented: nothing of yours is touched.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_yourwork"""
import json, os, time, unittest
from unittest import mock

import cueedit, cues, safesync, smartcues, smartedit, yourwork
import test_cue_redo
from test_cue_redo import BAR, DOWN, OLD, at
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
        out[0].file = os.path.join(self.dir, "master.db")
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

    def test_a_name_colour_or_spot_set_on_the_page_stays_with_another_pad_changed_in_rekordbox(self):
        """Saved before the sync that brings the other pad in, or after it: the same."""
        for i in (0, 3):
            for new in ({"name": "Page"}, {"color": "#28e214"}, {"ms": 9100}):
                for first in (True, False):
                    with self.subTest(place=i, new=new, before_the_sync=first):
                        self.tearDown()
                        self.setUp()
                        places = self.four()
                        places[i].have[SONG]["cues"]["hot:C"]["name"] = "Mine"
                        places[i].have[SONG].update(time=time.time() - 30, changed=time.time() - 30)
                        if not first:
                            self.sync(places, smart="off")
                            self.age(5)
                        cueedit.queue(self.dir, SONG, {"hot:B": B}, {"hot:B": {**B, **new}}, time.time() - 2)
                        for _ in range(2):
                            self.sync(places, smart="off")
                            for p in places:
                                got = p.cues(SONG)
                                self.assertEqual({k: got["hot:B"].get(k) for k in new}, new, p.name)
                                self.assertEqual((got["hot:B"]["ms"], got["hot:C"]["name"]), (new.get("ms", 9000), "Mine"))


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

    def test_a_name_the_crate_filled_in_is_no_side(self):
        """The Crate named the cue in two libraries, the others don't have the name yet; you then move it there."""
        places = self.four({"hot:A": A, "hot:B": {"ms": 9000}, "hot:C": C})
        for p in places[:2]:
            p.have[SONG]["cues"]["hot:B"] = cues.project(p.kind, "hot:B", {"ms": 9000, "name": "Drop (5.1)"}, SONG)
        state = cues.load(os.path.join(self.dir, "cues-state.json"), {})
        state["tracks"][SONG]["truth"]["hot:B"] = {"ms": 9000, "name": "Drop (5.1)"}
        for p in places[:2]:
            state["tracks"][SONG][p.name]["hot:B"] = p.cues(SONG)["hot:B"]
        cues.save(os.path.join(self.dir, "cues-state.json"), state)
        self.age()
        self.edit(places[3], "hot:B", ms=12000)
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


class Before(Base):
    """What you set before this version was in: an older one took your cue in as its own, so what it noted of the last
    run (cues-state.json) no longer says that it's yours."""
    D, H = 41200, 109772
    OURS = {"D": "Drop 1 (25.1)", "H": "Drop 2 (65.1)"}

    def older(self, pads=("D", "H"), names=OURS):
        """The Crate's cues on every pad, its first drops at D and H since given up ("gone"). You set those spots on
        the stick yourself, and a run of the older version carried them to Engine only."""
        crate = {f"hot:{k}": {"ms": 1000 + 13714 * i, "name": f"Part {k}", "color": "#305aff"}
                 for i, k in enumerate("ABCDEFG")}
        his = {f"hot:{k}": {"ms": getattr(self, k), **({"name": names[k], "color": "#e62828"} if names else {})} for k in pads}
        places = self.four(crate)
        for p in places[1::2]:  # (Engine, the stick's files)
            p.have[SONG]["cues"].update({k: cues.project(p.kind, k, v, SONG) for k, v in his.items()})
        self.now(places[3])
        data = smartcues.load(self.dir)
        pts = [{"s": v["ms"] / 1000, "label": v["name"], "id": str(i + 1), "pad": k[4:]} for i, (k, v) in enumerate(crate.items())]
        data.setdefault("songs", {})[SONG] = {
            "points": pts, "bar": 1.714, "lead": 0, "v": smartcues.VERSION, "size": 0, "rb": False, "hand": 1,
            "put": [p["id"] for p in pts], "placed": len(pts), "gone": [[getattr(self, k) / 1000, self.OURS[k]] for k in "DH"]}
        data.pop("yours", None)
        smartcues.save(self.dir, data)
        state = cues.load(self.file("cues-state.json"), {})
        for k in ("by", "readAt", "rbCount"):
            state.pop(k, None)
        t = state["tracks"][SONG]
        for p in places:
            t[p.name] = json.loads(json.dumps(p.have[SONG]["cues"]))
        t["truth"] = {**t["truth"], **his}
        cues.save(self.file("cues-state.json"), state)
        rows = [{"rel": SONG, "key": k, "place": p.name, "old": None, "new": cues.project(p.kind, k, v, SONG)}
                for p in places for k, v in crate.items()]
        rows += [{"rel": SONG, "key": k, "place": "engine@X", "old": None, "new": cues.project("engine", k, v, SONG)}
                 for k, v in his.items()]
        cues.save(self.file("cues-history.json"), [{"time": 1, "usb": "", "changes": rows}])
        return places, {**crate, **his}

    def file(self, name):
        return os.path.join(self.dir, name)

    def stays(self, places, want, smart="all"):
        for i in range(3):
            was = [json.dumps(p.have, sort_keys=True) for p in places]
            self.sync(places, smart=smart)
            for p in places:
                self.assertEqual({k: v["ms"] for k, v in p.cues(SONG).items()}, {k: v["ms"] for k, v in want.items()},
                                 (p.name, i))
            if i:
                self.assertEqual([json.dumps(p.have, sort_keys=True) for p in places], was)
            self.age()

    def test_a_drop_you_set_where_the_crate_once_had_one_stays(self):
        for pads in ("D", "H", "DH"):
            for names in (self.OURS, None):
                with self.subTest(pads=pads, named=bool(names)):
                    self.tearDown()
                    self.setUp()
                    self.stays(*self.older(pads, names))

    def test_a_cue_the_older_run_took_out_everywhere_else_comes_back_from_the_stick(self):
        """It never had it in the shared cues: only the stick's files have yours."""
        places, want = self.older("D")
        runs = cues.load(self.file("cues-history.json"), [])
        runs[0]["changes"] = [h for h in runs[0]["changes"] if not (h["key"] == "hot:D" and h["new"]["ms"] == self.D)]
        cues.save(self.file("cues-history.json"), runs)
        state = cues.load(self.file("cues-state.json"), {})
        old = {"ms": 1000 + 13714 * 3, "name": "Part D", "color": "#305aff"}
        state["tracks"][SONG]["truth"]["hot:D"] = old
        places[1].have[SONG]["cues"]["hot:D"] = cues.project("engine", "hot:D", old, SONG)
        state["tracks"][SONG]["engine@X"]["hot:D"] = dict(places[1].have[SONG]["cues"]["hot:D"])
        cues.save(self.file("cues-state.json"), state)
        self.stays(places, want)

    def put_back(self, new):
        """An older run carried your D to Engine, the next one took it out again for this cue of its own (or none)."""
        places, want = self.older("DH")
        state, runs = cues.load(self.file("cues-state.json"), {}), cues.load(self.file("cues-history.json"), [])
        eng, t = places[1].have[SONG]["cues"], state["tracks"][SONG]
        his = eng.pop("hot:D")
        t["truth"].pop("hot:D")
        if new:
            t["truth"]["hot:D"] = new
            eng["hot:D"] = cues.project("engine", "hot:D", new, SONG)
        t["engine@X"] = json.loads(json.dumps(eng))
        runs.append({"time": 2, "usb": "", "changes": [
            {"rel": SONG, "key": "hot:D", "place": "engine@X", "old": his, "new": eng.get("hot:D")}]})
        cues.save(self.file("cues-state.json"), state)
        cues.save(self.file("cues-history.json"), runs)
        return places, want

    def test_your_cue_wins_over_the_auto_cue_an_older_run_put_back_in_engine(self):
        """The auto cue D had, or the one on F given D as well."""
        auto = {"ms": 1000 + 13714 * 3, "name": "Part D", "color": "#305aff"}
        for new in (auto, {**auto, "ms": 1000 + 13714 * 5, "name": "Part F"}, None):
            for smart in ("all", "off"):
                with self.subTest(new=new, smart=smart):
                    self.tearDown()
                    self.setUp()
                    self.stays(*self.put_back(new), smart=smart)

    def test_nor_does_one_its_points_no_longer_have(self):
        """The song was worked out again since, so only cues-history.json knows the auto cue D had."""
        places, want = self.put_back({"ms": 1000 + 13714 * 3, "name": "Part D", "color": "#305aff"})
        data = smartcues.load(self.dir)
        song = data["songs"][SONG]
        song["points"] = [p for p in song["points"] if p["pad"] != "D"]
        smartcues.save(self.dir, data)
        self.stays(places, want, smart="off")

    def test_a_pad_you_changed_since_isnt_taken_back_by_the_file_that_lags(self):
        """Your D of the stick, changed on the deck after: the older run couldn't write the stick's files."""
        places, want = self.older("D")
        new = {"ms": 50000, "name": "Mine", "color": "#e62828"}
        state, runs = cues.load(self.file("cues-state.json"), {}), cues.load(self.file("cues-history.json"), [])
        for p in places[:3]:
            p.have[SONG]["cues"]["hot:D"] = cues.project(p.kind, "hot:D", new, SONG)
            state["tracks"][SONG][p.name] = json.loads(json.dumps(p.have[SONG]["cues"]))
        state["tracks"][SONG]["truth"]["hot:D"] = new
        runs.append({"time": 2, "usb": "", "changes": [
            {"rel": SONG, "key": "hot:D", "place": p.name, "old": None, "new": p.have[SONG]["cues"]["hot:D"]}
            for p in (places[0], places[2])]})
        cues.save(self.file("cues-state.json"), state)
        cues.save(self.file("cues-history.json"), runs)
        self.stays(places, {**want, "hot:D": new}, smart="off")

    def test_a_pad_you_changed_in_engine_after_the_last_run_still_wins(self):
        places, want = self.put_back({"ms": 1000 + 13714 * 3, "name": "Part D", "color": "#305aff"})
        places[1].have[SONG]["cues"]["hot:D"] = {"ms": 50000, "name": "Mine", "color": "#e62828"}
        places[1].have[SONG]["time"] = time.time() + 5
        self.stays(places, {**want, "hot:D": {"ms": 50000}})

    def test_the_crates_own_cues_are_no_change_of_yours(self):
        places, _ = self.older("")
        self.sync(places)
        self.assertNotIn(SONG, smartcues.load(self.dir).get("yours", {}))

    def test_what_the_crate_put_there_in_another_way_is_no_change_of_yours(self):
        """Its bar number, its colour as a deck shows it, a run that was undone, one that was stopped halfway."""
        shown, full = next((d, f) for d, f in cues.DECK.items() if d != f)
        for case in ("bar", "shade", "undone", "stopped"):
            with self.subTest(case):
                self.tearDown()
                self.setUp()
                places, _ = self.older("")
                p, key = places[3], "hot:B"
                was = dict(p.cues(SONG)[key])
                runs = cues.load(self.file("cues-history.json"), [])
                row = next(h for h in runs[0]["changes"] if h["place"] == p.name and h["key"] == key)
                if case == "bar":
                    p.have[SONG]["cues"][key] = {**was, "name": "Part B (9.1)"}
                elif case == "shade":
                    row["new"] = {**was, "color": full}
                    p.have[SONG]["cues"][key] = {**was, "color": shown}
                else:
                    now = {**was, "ms": was["ms"] + 5000}
                    if case == "undone":
                        runs.append({"time": 2, "usb": "", "undone": True, "changes": [{**row, "old": was, "new": now}]})
                    else:
                        p.have[SONG]["cues"][key] = now
                        cues.save(self.file("cues-sending.json"), {p.name: {SONG: {key: [now]}}})
                cues.save(self.file("cues-history.json"), runs)
                state = cues.load(self.file("cues-state.json"), {})
                state["tracks"][SONG][p.name] = json.loads(json.dumps(p.have[SONG]["cues"]))
                got = yourwork.recall(self.dir, state, places, [SONG], cues.sending(self.dir))
                self.assertEqual(got, {})

    def test_a_library_that_only_lags_behind_is_no_change_of_yours(self):
        """The stick's files have what The Crate itself wrote there last, the other libraries what came after."""
        places, want = self.older("")
        new = {"ms": 60000, "name": "Later", "color": "#305aff"}
        runs = cues.load(self.file("cues-history.json"), [])
        runs.append({"time": 2, "usb": "", "changes": [
            {"rel": SONG, "key": "hot:C", "place": p.name, "old": None, "new": cues.project(p.kind, "hot:C", new, SONG)}
            for p in places[:3]]})
        cues.save(self.file("cues-history.json"), runs)
        state = cues.load(self.file("cues-state.json"), {})
        t = state["tracks"][SONG]
        for p in places[:3]:
            p.have[SONG]["cues"]["hot:C"] = cues.project(p.kind, "hot:C", new, SONG)
            t[p.name]["hot:C"] = dict(p.have[SONG]["cues"]["hot:C"])
        t["truth"]["hot:C"] = new
        cues.save(self.file("cues-state.json"), state)
        self.stays(places, {**want, "hot:C": new}, smart="off")
        self.assertNotIn(SONG, smartcues.load(self.dir).get("yours", {}))

    def test_a_run_of_the_older_version_in_between_is_noticed(self):
        places, _ = self.older("D")
        with mock.patch.object(cues, "crate", lambda src, every=self.rels: every):  # (a run over every song)
            self.rels = None
            self.sync(places)
        state, names = cues.load(self.file("cues-state.json"), {}), {p.name for p in places}
        self.assertEqual(yourwork.signed(state), names)
        state["tracks"][SONG]["mac"]["hot:A"]["ms"] += 1
        self.assertEqual(yourwork.signed(state), names - {"mac"})

    def test_what_you_change_on_the_page_later_is_no_longer_held(self):
        places, _ = self.older("D")
        self.sync(places)
        song, v = smartcues.load(self.dir)["songs"][SONG], places[0].cues(SONG)["hot:D"]
        self.assertTrue(yourwork.is_own(song, "mac", "hot:D", SONG, v))
        smartedit._cut_at(song, [[self.D / 1000]])
        self.assertFalse(yourwork.is_own(song, "mac", "hot:D", SONG, v))


class Pads(Base):
    """Only D and H set by you, with no name, somewhere among The Crate's: every pad stays where it is."""

    def test_new_drops_earlier_or_later_than_the_cues_around_them(self):
        base = {f"hot:{k}": {"ms": 10000 * (i + 1), "name": f"Part {i}", "color": "#305aff"} for i, k in enumerate("ABCDEFGH")}
        for d, h in ((25000, 64000), (52500, 75500), (5000, 95000), (30010, 70020)):
            for i in (0, 3):
                with self.subTest(d=d, h=h, place=i):
                    self.tearDown()
                    self.setUp()
                    places = self.four(base)
                    self.now(places[i])
                    places[i].have[SONG]["cues"].update({"hot:D": {"ms": d}, "hot:H": {"ms": h}})
                    want = {k: v["ms"] for k, v in base.items()} | {"hot:D": d, "hot:H": h}
                    for smart in ("all", "new", "all"):
                        self.sync(places, smart=smart)
                        self.assertEqual([{k: v["ms"] for k, v in p.cues(SONG).items()} for p in places], [want] * 4)
                        self.age()


class First(Base):
    """The first cues of a song that had none: yours like any other, so no auto cue comes in beside them."""
    def test_the_first_cues_you_set_make_the_song_yours(self):
        for i in range(4):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places = self.four({})
                self.now(places[i])
                places[i].have[SONG]["cues"].update({"hot:D": {"ms": 33000}, "hot:H": {"ms": 97000}})
                for _ in range(2):
                    self.sync(places)
                    self.assertEqual([{k: v["ms"] for k, v in p.cues(SONG).items() if v} for p in places],
                                     [{"hot:D": 33000, "hot:H": 97000}] * 4)
                    self.age(5)
                self.assertIn(SONG, smartcues.load(self.dir)["yours"])


class Asked(Base):
    """What you ask for on the page, in a song you changed yourself (yours, whole)."""
    def his(self, i=3):
        places = self.four()
        self.now(places[i])
        places[i].have[SONG]["cues"]["hot:B"] = dict(places[i].cues(SONG)["hot:B"], ms=9700)
        for _ in range(2):
            self.sync(places)
            self.assertEqual([p.cues(SONG)["hot:B"]["ms"] for p in places], [9700] * 4)
            self.assertEqual([len(self.names(p)) for p in places], [3] * 4)  # (no auto cue by itself)
            self.age(5)
        return places

    def test_add_auto_cues_fills_the_empty_pads_and_leaves_yours(self):
        for i in (0, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places = self.his(i)
                smartedit.queue(self.dir, {"op": "add", "files": [SONG]})
                for _ in range(2):
                    self.sync(places)
                    got = places[0].cues(SONG)
                    self.assertGreater(len(self.names(places[0])), 3)
                    for k, ms, name in (("hot:A", A["ms"], "One"), ("hot:B", 9700, "Two"), ("hot:C", C["ms"], "Three")):
                        self.assertEqual((got[k]["ms"], got[k]["name"]), (ms, name))
                    for p in places[1:]:
                        self.assertEqual({k: v["ms"] for k, v in p.cues(SONG).items() if v and k.startswith("hot:")},
                                         {k: v["ms"] for k, v in got.items() if v and k.startswith("hot:")}, p.name)
                    self.age(5)

    def test_your_cues_stay_yours_after_add_auto_cues(self):
        """The Crate cued the song, you set D and H and took C out, then pressed Add auto cues: only the new ones are
        The Crate's. No later run, redo or new rule touches yours, and the one you took out doesn't come back."""
        parts = [{"s": at(b), "label": n} for b, n in ((1, "Intro"), (13, "Build-up"), (17, "Drop"), (49, "Breakdown"))]
        spots = {"a name": ((at(18), "my drop"), (at(66), "2nd")), "none": ((at(18), None), (at(66), None)),
                 "on its own": ((at(17), "Drop (17.1)"), (at(41), "Breakdown (41.1)"))}
        for i in (0, 3):
            for case, yours in spots.items():
                with self.subTest(place=i, case=case):
                    self.tearDown()
                    self.setUp()
                    places = self.four({})
                    smartcues.save(self.dir, {"songs": {SONG: {"points": parts, "bar": round(BAR, 4), "lead": 0,
                                                              "down": DOWN, "v": smartcues.VERSION, "size": 0, "rb": False}},
                                              "since": 0})
                    self.sync(places)
                    self.age()
                    have = places[i].have[SONG]["cues"]
                    have.pop("hot:C")
                    want = {}
                    for k, (s, name) in zip("DH", yours):
                        v = have[f"hot:{k}"] = {"ms": round(s * 1000), "color": "#e62828", **({"name": name} if name else {})}
                        want[f"hot:{k}"] = v["ms"]
                    self.now(places[i])
                    self.sync(places)
                    names = self.names(places[0])
                    smartedit.queue(self.dir, {"op": "add", "files": [SONG]})
                    for step in range(5):
                        if step in (1, 3):  # (a new rule: every part sits elsewhere, and there are more of them)
                            self.new = [{"s": at(b + step), "label": n} for b, n in (
                                (1, "Intro"), (9, "Build-up"), (17, "Drop"), (41, "Breakdown"), (65, "Drop"), (81, "Outro"))]
                            self.due()
                        if step == 4:  # (a run by the version before this one wrote the state in between)
                            path = os.path.join(self.dir, "cues-state.json")
                            state = cues.load(path, {})
                            state.pop("by", None)
                            cues.save(path, state)
                            data = smartcues.load(self.dir)
                            data.pop("yours", None)
                            smartcues.save(self.dir, data)
                        self.sync(places)
                        for p in places:
                            got = p.cues(SONG)
                            self.assertEqual({k: got[k]["ms"] for k in want}, want, (p.name, step))
                            self.assertEqual([got[k].get("name") for k in want], [names.get(k) for k in want], (p.name, step))
                            self.assertEqual([got[k]["color"] for k in want], ["#e62828"] * 2 if p.kind != "usbanlz" else
                                             [got[k]["color"] for k in want], (p.name, step))
                        self.age()

    def test_redo_auto_cues_leaves_the_song(self):
        places = self.his()
        want = [dict(p.cues(SONG)) for p in places]
        smartedit.queue(self.dir, {"op": "redo", "files": [SONG], "yours": [SONG]})
        for _ in range(2):
            self.sync(places)
            self.assertEqual([p.cues(SONG) for p in places], want)


class Undo(Base):
    """Undo takes back what The Crate did with a cue of yours, never the cue: the next run carries it again."""

    def undo(self):
        return cues.undo(self.dir, self.src, "", is_open=lambda: False)

    def stays(self, places, want, line=True):
        self.age(5)
        said = self.undo()
        self.assertEqual("the cues you set yourself stay (1 song)" in said, line, said)
        for _ in range(2):
            got = self.sync(places, smart="off")
            self.assertEqual([p.cues(SONG) for p in places], want, got)
            self.age(5)
        self.assertEqual(got["out"], {})

    def ran(self, i, do):
        places = self.four()
        self.now(places[i])
        do(places[i].have[SONG]["cues"])
        self.sync(places, smart="off")
        return places, [json.loads(json.dumps(p.cues(SONG))) for p in places]

    def each(self, do, line=True):
        for i in (0, 1, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places, want = self.ran(i, do)
                self.assertEqual({len(w) for w in want}, {len(want[i])})
                self.stays(places, want, line)

    def test_a_cue_you_moved(self):
        self.each(lambda c: c.update({"hot:B": dict(c["hot:B"], ms=9700)}))

    def test_a_cue_you_added(self):  # (one only added stays in every place, as ever)
        self.each(lambda c: c.update({"hot:D": {"ms": 25000, "name": "Four"}}), line=False)

    def test_a_cue_you_took_out(self):
        self.each(lambda c: c.pop("hot:B"))

    def test_a_song_you_emptied_stays_empty(self):
        self.each(lambda c: c.clear())

    def test_a_later_change_still_goes_everywhere(self):
        for i in (0, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places, want = self.ran(i, lambda c: c.update({"hot:B": dict(c["hot:B"], ms=9700)}))
                self.stays(places, want)
                self.now(places[i])
                places[i].have[SONG]["cues"]["hot:B"] = dict(places[i].cues(SONG)["hot:B"], ms=9900)
                self.sync(places, smart="off")
                self.assertEqual([p.cues(SONG)["hot:B"]["ms"] for p in places], [9900] * 4)

    def test_an_edit_on_the_page_that_lost_to_rekordbox_never_goes_over_it(self):
        for i in (0, 3):
            for do in (lambda c: c.update({"hot:B": dict(c["hot:B"], ms=9700)}), lambda c: c.pop("hot:B")):
                with self.subTest(place=i):
                    self.tearDown()
                    self.setUp()
                    places = self.four()
                    cueedit.queue(self.dir, SONG, {"hot:B": B}, {"hot:B": {"ms": 9100, "name": "Page"}}, time.time() - 60)
                    do(places[i].have[SONG]["cues"])
                    places[i].have[SONG].update(time=time.time() - 30, changed=time.time() - 30)
                    self.sync(places, smart="off")
                    want = [json.loads(json.dumps(p.cues(SONG))) for p in places]
                    self.stays(places, want)

    def test_a_pad_you_took_out_on_the_page_that_lost_to_a_deck_comes_out(self):
        places = self.four()
        cueedit.queue(self.dir, SONG, {"hot:B": B}, {}, time.time() - 60)
        places[1].have[SONG]["cues"]["hot:B"] = {"ms": 9700, "name": "Deck"}
        places[1].have[SONG].update(time=time.time() - 30, changed=time.time() - 30)
        self.sync(places, smart="off")
        self.assertEqual([p.cues(SONG)["hot:B"]["ms"] for p in places], [9700] * 4)
        self.age(5)
        self.undo()
        for _ in range(2):
            self.sync(places, smart="off")
            self.assertEqual([p.cues(SONG).get("hot:B") for p in places], [None] * 4)

    def test_an_edit_on_the_page_is_still_undone(self):
        places = self.four()
        was = [json.loads(json.dumps(p.cues(SONG))) for p in places]
        cueedit.queue(self.dir, SONG, {"hot:B": B}, {"hot:B": {"ms": 9100, "name": "Page"}})
        self.sync(places, smart="off")
        self.assertEqual(self.names(places[0])["hot:B"], "Page")
        self.stays(places, was, line=False)

    def test_a_pad_taken_along_with_one_you_took_out(self):
        """An older run noted your D of the stick as in step, though the others kept the auto one: taking A out there
        carries D along, and after Undo the old auto D never goes over yours."""
        places = self.placed()
        self.age()
        path, stick = os.path.join(self.dir, "cues-state.json"), places[1]
        his = dict(stick.cues(SONG)["hot:D"], ms=stick.cues(SONG)["hot:D"]["ms"] - 6857)
        stick.have[SONG]["cues"]["hot:D"] = his
        state = cues.load(path, {})
        state["tracks"][SONG][stick.name]["hot:D"] = dict(his)
        state["by"] = yourwork._marks(state)
        cues.save(path, state)
        stick.have[SONG]["cues"].pop("hot:A")
        self.now(stick)
        self.sync(places, smart="off")
        want = [json.loads(json.dumps(p.cues(SONG))) for p in places]
        self.assertEqual([(p["hot:D"]["ms"], "hot:A" in p) for p in want], [(his["ms"], False)] * 2)
        self.stays(places, want)

    def test_after_a_run_of_the_older_version(self):
        """Its history doesn't say what you set."""
        for i in (0, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places, want = self.ran(i, lambda c: c.update({"hot:B": dict(c["hot:B"], ms=9700)}))
                path = os.path.join(self.dir, "cues-history.json")
                runs = cues.load(path, [])
                self.assertIn(SONG, runs[-1].pop("yours"))
                cues.save(path, runs)
                self.stays(places, want)


class Lost(Base):
    """The Crate's record of the last run is damaged or gone: nothing tells who changed what, so where the libraries
    differ each stays as it is, and what you change afterwards goes everywhere again."""
    OURS = {"ms": 60000, "name": "Drop 1 (33.1)", "color": "#e62828"}

    def file(self, name):
        return os.path.join(self.dir, name)

    def damaged(self):
        with open(self.file("cues-state.json")) as f:
            half = f.read()
        with open(self.file("cues-state.json"), "w") as f:
            f.write(half[:len(half) // 2])

    def gone(self, *names):
        for name in names or ("cues-state.json", "cues-history.json", "smart-cues.json"):
            if os.path.exists(self.file(name)):
                os.replace(self.file(name), self.file(name + ".was"))

    def differ(self, *lose):
        """You moved B and took C out on the stick; an older cue of The Crate's is on the Mac's pad D."""
        places = self.four()
        self.sync(places, smart="off")
        for p in places[2:]:
            p.have[SONG]["cues"]["hot:B"]["ms"] += 700
            del p.have[SONG]["cues"]["hot:C"]
        places[0].have[SONG]["cues"]["hot:D"] = dict(self.OURS)
        self.now(*places)
        points = [{"s": 5.0 * i, "label": f"Part {i}", "id": i, "pad": k} for i, k in enumerate("ABCDEFGH", 1)]
        cues.save(self.file("smart-cues.json"), {"songs": {SONG: {
            "points": points, "bar": 2.0, "lead": 0, "v": smartcues.VERSION, "size": 0, "rb": False, "hand": 1}}})
        cues.save(self.file("cues-history.json"), [{"time": 1, "usb": "", "changes": [
            {"rel": SONG, "key": "hot:B", "place": p.name, "old": None, "new": cues.project(p.kind, "hot:B", B, SONG)}
            for p in places]}])
        return places

    def left(self, places, line=True):
        was = [json.loads(json.dumps(p.cues(SONG))) for p in places]
        for i in range(3):
            got = self.sync(places, smart="all")
            self.assertEqual([p.cues(SONG) for p in places], was, i)
            if line is not None:
                self.assertEqual(any("1 song with different cues" in x for x in got["problems"]), line and not i, got["problems"])
        self.age(5)

    def test_a_half_written_record_changes_nothing_where_they_differ(self):
        places = self.differ()
        self.damaged()
        self.left(places)

    def test_nor_does_one_that_is_gone(self):
        places = self.differ()
        self.gone("cues-state.json")
        self.left(places)

    def test_nor_do_no_records_at_all(self):
        places = self.differ()
        self.gone()
        self.left(places)

    def test_a_cue_you_set_later_goes_everywhere_the_rest_stays(self):
        for i in (0, 1, 3):
            with self.subTest(place=i):
                self.tearDown()
                self.setUp()
                places = self.differ()
                self.damaged()
                self.left(places)
                was = [json.loads(json.dumps(p.cues(SONG))) for p in places]
                new = {"ms": 91000, "name": "Mine"}
                places[i].have[SONG]["cues"]["hot:B"] = cues.project(places[i].kind, "hot:B", new, SONG)
                self.now(places[i])
                for _ in range(2):
                    self.sync(places, smart="all")
                    self.assertEqual([p.cues(SONG)["hot:B"]["ms"] for p in places],
                                     [cues.project(p.kind, "hot:B", new, SONG)["ms"] for p in places])
                    for p, w in zip(places, was):
                        self.assertEqual({k: v for k, v in p.cues(SONG).items() if k != "hot:B"},
                                         {k: v for k, v in w.items() if k != "hot:B"})

    def test_a_page_save_that_waited_goes_only_where_its_cue_still_is(self):
        """(You moved B on the stick after or before it: nothing tells. C, which you took out there, stays out.)"""
        for open_ in (False, True):
            with self.subTest(rekordbox_open=open_):
                self.tearDown()
                self.setUp()
                places = self.differ()
                on = places[0].cues(SONG)
                for k in ("hot:B", "hot:C"):
                    cueedit.queue(self.dir, SONG, {k: on[k]}, {k: {"ms": 9100, "name": "Page"}}, time.time() - 5)
                self.damaged()
                was = [json.loads(json.dumps(p.cues(SONG))) for p in places]
                places[0].writable = not open_
                for i in range(3):
                    self.sync(places, smart="all")
                    places[0].writable = True
                for i, (p, w) in enumerate(zip(places, was)):
                    for k in ("hot:B", "hot:C"):
                        self.assertEqual(p.cues(SONG).get(k), cues.project(p.kind, k, {"ms": 9100, "name": "Page"}, SONG)
                                         if i < 2 else w.get(k), (i, k))
                self.assertEqual(cueedit.pending(self.dir), {})
                was = [json.loads(json.dumps(p.cues(SONG))) for p in places]
                self.sync(places, smart="all")
                self.assertEqual([p.cues(SONG) for p in places], was)

    def test_a_page_save_made_afterwards_goes_everywhere(self):
        places = self.differ()
        self.damaged()
        self.left(places)
        cueedit.queue(self.dir, SONG, {"hot:B": places[0].cues(SONG)["hot:B"]}, {"hot:B": {"ms": 9100, "name": "Page"}},
                      time.time() + 1)
        for _ in range(2):
            self.sync(places, smart="all")
            self.assertEqual([p.cues(SONG)["hot:B"]["name"] for p in places], ["Page"] * 4)

    def test_a_stick_that_was_out_then_is_left_too(self):
        places = self.differ()
        self.damaged()
        self.sync(places[:1], smart="all")
        self.left(places)

    def test_an_undo_first_does_not_make_it_whole(self):
        places = self.differ()
        self.damaged()
        cues.undo(self.dir, self.src, "", is_open=lambda: False)
        self.left(places)

    def test_an_empty_stick_still_gets_them(self):
        places = self.four()
        self.damaged()
        for p in places[2:]:
            p.have[SONG]["cues"].clear()
        self.sync(places, smart="off")
        self.assertEqual([sorted(p.cues(SONG)) for p in places], [["hot:A", "hot:B", "hot:C"]] * 4)

    def test_the_same_everywhere_stays_so_and_no_line(self):
        places = self.four()
        self.damaged()
        self.left(places, line=False)

    def test_a_song_you_emptied_stays_empty_without_any_record(self):
        places = self.differ()
        for p in places:
            p.have[SONG]["cues"].clear()
        places[0].have[self.rels[0]] = {"cues": {"hot:D": dict(self.OURS)}, "time": 1}
        self.gone()
        cues.save(self.file("smart-cues.json"), {"songs": {}})
        self.left(places, line=None)

    def test_damaged_notes_on_the_auto_cues_bring_none_back(self):
        places = self.differ()
        self.sync(places, smart="off")
        with open(self.file("smart-cues.json"), "w") as f:
            f.write('{"songs": {"')
        self.left(places, line=False)
        self.assertIn(SONG, smartcues.load(self.dir)["yours"])

    def test_a_new_install_still_brings_them_together(self):
        places = self.four({})
        self.gone()
        places[0].have[SONG]["cues"]["hot:A"] = dict(A)
        places[2].have[SONG]["cues"]["hot:B"] = dict(B)
        self.sync(places, smart="off")
        self.assertEqual([sorted(p.cues(SONG)) for p in places], [["hot:A", "hot:B"]] * 4)


if __name__ == "__main__":
    unittest.main()
