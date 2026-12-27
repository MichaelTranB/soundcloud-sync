"""One order for a playlist in every library (listorder.py): put its songs in another order in rekordbox on the Mac, on
the USB or in Engine DJ, and the next run gives every other library that order; the newest change wins, and no song
goes in or out for it. Temp folders only, never a real library or USB.

    python3 -m unittest test_listorder                                    # Engine and Serato
    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_listorder  # also both rekordbox libraries"""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import test_handmade as hand

import dj
import listorder

A, B, C, D = "a.mp3", "b.mp3", "c.mp3", "d.mp3"


class Engine(hand.EngineHand):
    name = "engine@1"

    def runTest(self):
        pass

    def send(self, rels, order):
        import engine
        songs = [self.s[r] for r in sorted(set(rels) | {A, B, C, D})]
        return engine.write(self.usb, songs, [("JL", [self.s[r] for r in rels])], self.backups, (), order)

    def look(self):
        import engine
        return engine.orders_there(self.usb, list(self.s.values()), self.dir)

    def sort(self, rels, t):
        top = self.q("SELECT id FROM Playlist WHERE title='The Crate' AND parentListId=0")[0][0]
        lid = self.q("SELECT id FROM Playlist WHERE title='JL' AND parentListId=?", top)[0][0]
        self.his("DELETE FROM PlaylistEntity WHERE listId=?", lid)
        for r in rels:
            self.add("JL", r)
        self.his("UPDATE Playlist SET lastEditTime=? WHERE id=?", int(t), lid)

    def now(self):
        return self.members("JL")


class Serato(hand.SeratoHand):
    name = "serato@1"

    def runTest(self):
        pass

    def send(self, rels, order):
        return self.se.write(self.usb, [hand.song(r, self.g[r]) for r in (A, B, C, D)], [["JL", rels]], self.dir, None,
                             (), order)

    def look(self):
        return self.se.orders_there(self.usb, [hand.song(r) for r in self.g], ["JL"], self.dir)

    def sort(self, rels, t):
        self.set("JL", rels)
        os.utime(os.path.join(self.sub, "The Crate%%JL.crate"), (t, t))

    def now(self):
        return self.listed("JL")


class Usb(hand.RekordboxUsbHand):
    name = "rekordbox@1"

    def runTest(self):
        pass

    def job(self, rels=(), order=None):
        return {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
                "songs": [hand.song(r, self.g[r]) for r in (A, B, C, D)], "lists": [["JL", rels]], "order": order or {}}

    def send(self, rels, order):
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            return self.rb.one(self.job(rels, order), is_open=lambda: False)

    def look(self):
        return self.rb.orders_there(self.job())

    def sort(self, rels, t):
        self.sql("DELETE FROM playlist_content WHERE playlist_id = :p", p=self.pid("JL"))
        for r in rels:
            self.add("JL", r)
        for f in (self.db, self.db + "-wal"):
            if os.path.exists(f):
                os.utime(f, (t, t))

    def now(self):
        return self.members("JL")


class Mac(hand.RekordboxMacHand):
    name = "rekordbox"

    def runTest(self):
        pass

    def send(self, rels, order):
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "order": order or {},
               "songs": [hand.song(r, self.g[r]) for r in (A, B, C, D)], "lists": [["JL", rels]]}
        said = self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        return said

    def look(self):
        from pyrekordbox import MasterDatabase
        self.db.session.commit()
        with mock.patch.object(self.rb, "opened", lambda f: MasterDatabase(path=self.file, unlock=False)):
            return self.rb.orders_there({"dir": self.dir, "src": self.src, "rels": list(self.g)})

    def sort(self, rels, t):
        import datetime
        rows, at = {sp.ContentID: sp for sp in self.pl("JL").Songs}, datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
        for i, r in enumerate(rels, 1):
            rows[self.cid(r)].TrackNo = i
        self.db.session.commit()
        from sqlalchemy import text
        self.db.session.execute(text("UPDATE djmdSongPlaylist SET updated_at = :t"),
                                {"t": at.strftime("%Y-%m-%d %H:%M:%S.000 +00:00")})
        self.db.session.commit()
        self.db.session.expire_all()

    def now(self):
        return self.members("JL")


class Together(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="crate-order-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.libs = []
        for cls in (Mac, Usb, Engine, Serato):
            lib = cls()
            try:
                lib.setUp()
            except ImportError:  # (without the private Python: no rekordbox libraries)
                lib.tearDown()
                continue
            self.addCleanup(lib.doCleanups)
            self.addCleanup(lib.tearDown)
            self.libs.append(lib)
        self.rels = [A, B, C, D]
        self.t = time.time()
        self.run_()

    def run_(self):
        """One deck update: each library read before anything is written, then written."""
        self.t += 1000
        order, self.took = listorder.agree(self.dir, {l.name: l.look() or {} for l in self.libs}, [("JL", self.rels)],
                                           self.t)
        self.said = [l.send(self.rels, order) for l in self.libs]

    def everywhere(self, *want):
        self.assertEqual({l.name: l.now() for l in self.libs}, {l.name: list(want) for l in self.libs})

    def test_an_order_from_any_library_reaches_every_other(self):
        for l, new in zip(self.libs, ([D, A, C, B], [B, A, D, C], [C, D, B, A], [A, D, B, C])):
            with self.subTest(l.name):
                l.sort(new, self.t + 500)
                self.run_()
                self.everywhere(*new)
                self.assertEqual(self.took, [("JL", l.name)])
                self.run_()  # nothing changed: nothing to do, and no other order wins later
                self.everywhere(*new)
                self.assertEqual(self.took, [])

    def test_changed_in_two_places_the_newest_wins(self):
        one, two = self.libs[0], self.libs[-1]
        one.sort([D, C, B, A], self.t + 700)
        two.sort([B, A, D, C], self.t + 300)
        self.run_()
        self.everywhere(D, C, B, A)
        one.sort([A, B, C, D], self.t + 100)
        two.sort([C, A, B, D], self.t + 600)
        self.run_()
        self.everywhere(C, A, B, D)
        self.run_()
        self.everywhere(C, A, B, D)

    def test_no_song_goes_in_or_out_for_it(self):
        one, two = self.libs[0], self.libs[-1]
        self.assertIsNot(one, two)
        keep = two.now()
        two.sort([A, C, D], self.t + 200)  # he took b out there only
        self.run_()
        self.assertEqual((one.now(), two.now()), (keep, [A, C, D]))
        one.sort([D, C, B, A], self.t + 500)
        self.run_()
        self.assertEqual((one.now(), two.now()), ([D, C, B, A], [D, C, A]))

    def test_a_new_song_goes_to_the_end_of_his_order(self):
        self.rels = [A, B, C]
        for l in self.libs:  # (as before d was on the list)
            l.sort([A, B, C, D], self.t)
        self.libs[0].sort([D, B, A, C], self.t + 500)
        self.run_()
        first = self.libs[0].now()
        self.assertEqual([r for r in first if r in (A, B, C)], [B, A, C])
        for l in self.libs:
            self.assertEqual([r for r in l.now() if r in (A, B, C)], [B, A, C], l.name)

    def test_a_library_that_was_away_takes_it_when_it_is_back(self):
        one, away = self.libs[0], self.libs.pop()
        one.sort([D, C, B, A], self.t + 500)
        self.run_()
        self.assertEqual(away.now(), [A, B, C, D])
        self.libs.append(away)
        self.run_()
        self.everywhere(D, C, B, A)


class Agree(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="crate-order-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def lib(self, order, moved=False, his=False, t=0):
        return {"L": {"order": list(order), "moved": moved, "his": his, "t": t}}

    def test_a_list_nobody_reordered_has_no_order_of_its_own(self):
        self.assertEqual(listorder.agree(self.dir, {"a": self.lib("123"), "b": self.lib("132")}, [("L", "123")], 100),
                         ({}, []))

    def test_one_reordered_before_this_existed(self):
        order, took = listorder.agree(self.dir, {"a": self.lib("321", his=True, t=50), "b": self.lib("123")},
                                      [("L", "123")], 100)
        self.assertEqual((order, took), ({"L": ["3", "2", "1"]}, [("L", "a")]))

    def test_a_time_from_before_the_last_look_counts_as_now(self):
        listorder.agree(self.dir, {"a": self.lib("123"), "b": self.lib("123")}, [], 100)
        order, took = listorder.agree(self.dir, {"a": self.lib("321", True, t=60), "b": self.lib("213", True, t=150)}, [], 200)
        self.assertEqual(took, [("L", "a")])  # (its library keeps no time for a reorder: first seen now, at 200)

    def test_a_song_the_others_have_keeps_its_neighbour(self):
        self.assertEqual(listorder.join(["a", "b", "d"], ["a", "b", "c", "d"]), ["a", "b", "c", "d"])
        self.assertEqual(listorder.join(["d", "b", "a"], ["a", "b", "c", "d"]), ["d", "b", "a", "c"])

    def test_the_run_asks_every_library_and_hands_the_order_on(self):
        import engine
        import serato
        new = {"JL": {"order": ["2", "1"], "moved": True, "his": False, "t": 50}}
        songs = [{"rel": "1"}, {"rel": "2"}]
        with mock.patch.object(dj, "PY", "/no/such/python"), mock.patch.object(engine, "orders_there", lambda *a: new), \
                mock.patch.object(serato, "orders_there", mock.Mock(side_effect=ValueError("torn"))), \
                mock.patch.object(dj.usbroles, "info", lambda *a: {"id": "u"}):
            got = dj.list_orders(self.dir, self.dir, songs, songs, [("JL", songs)], [("JL", songs)], self.dir, "LEXAR")
        self.assertEqual(got, {"JL": ["2", "1"]})
        with open(os.path.join(self.dir, "dj.log")) as f:
            said = f.read()
        self.assertIn('JL: put in the order you gave it in Engine DJ on "LEXAR"', said)
        self.assertIn("order in serato couldn't be read (torn)", said)


def load_tests(loader, tests, pattern):  # (only the tests written here, not those of the classes they build on)
    return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (Together, Agree))


if __name__ == "__main__":
    unittest.main()
