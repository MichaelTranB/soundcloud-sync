"""What you do in rekordbox (this Mac's library or the USB's own) or on a deck always wins over what The Crate does by
itself (yourwork.py). Libraries are in memory (test_smartcues.Fake), songs invented: nothing of yours is touched.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_yourwork"""
import json, os, time, unittest

import cueedit, cues, smartcues, smartedit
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

    def test_changed_in_both_the_last_change_has_the_whole_song(self):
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
                want = json.loads(json.dumps(places[last].have[SONG]["cues"]))
                self.sync(places)
                self.assertEqual([self.names(p) for p in places], [{k: v["name"] for k, v in want.items()}] * 2)
                self.assertEqual(cues.YOURS.both, {SONG: (("mac", "usb")[last], ("mac", "usb")[first])})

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


if __name__ == "__main__":
    unittest.main()
