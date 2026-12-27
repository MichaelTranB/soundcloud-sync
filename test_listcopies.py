"""rekordbox's second copy of a playlist on the USB ("Pop (1)") stays until Remove it is pressed, and what he changes
in the USB's older rekordbox library alone reaches the newer one. Scratch libraries in a temp folder, songs invented.
Run: python3 -B -m unittest test_listcopies"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import ledger
import listcopies
import listorder
import place
import test_handmade as hand
import usbcopy

A, B, C, D = "a.mp3", "b.mp3", "c.mp3", "d.mp3"
ALL = [A, B, C, D]


class Carry(unittest.TestCase):
    def test_the_one_side_that_changed_is_taken_over(self):
        for was, there, here, want in (
                ("abcd", "abcd", "dabc", "dabc"),      # only the newer one moved: nothing to take over
                ("abcd", "dabc", "abcd", "dabc"),      # a new order in the older one alone
                ("abcd", "dabc", "abdc", "abdc"),      # both moved: the newer library's order
                ("abcd", "abd", "abcde", "abde"),      # taken out there, one added here
                ("abc", "abxc", "abc", "abxc"),        # put in there, where he put it
                ("abc", "abx", "abx", "abx"),          # the same change in both
                ("abc", "cbad", "cbad", "cbad")):
            self.assertEqual("".join(ledger.carry(was, there, here)), want, (was, there, here))


class Record(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="crate-copies-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.rec = {"made": ["Pop", "Rock"], "lists": {}}

    def settle(self, lists, gone=None, did=None):
        listcopies.settle(self.d, "stick", self.rec, lists, gone or {}, did or {"drop": [], "back": {}})

    def test_only_a_copy_with_the_same_songs_is_asked_about(self):
        self.settle([("Pop", [1, 2]), ("Pop (1)", [2, 1]), ("Rock", [1]), ("Rock (1)", [1, 3]), ("Mine", [1]), ("Mine (1)", [1])])
        self.assertEqual(listcopies.view(self.d, "stick"), {"names": ["Pop"], "copies": 1})
        self.assertIsNone(listcopies.view(self.d, "another stick"))

    def test_a_copy_that_was_there_from_the_start_is_no_new_order(self):
        # a library The Crate meets for the first time already holds "Pop (1)" in an older order: Pop's own order stays
        lib, there, rel_of = {}, [("Pop", ["2", "1"]), ("Pop (1)", ["1", "2"])], {"1": "a.mp3", "2": "b.mp3"}
        for _ in range(3):
            got = (listorder.read(lib, there, rel_of, {}) if lib else {}).get("Pop") or {}
            self.assertFalse(got.get("moved"))
            out, delete = ledger.plan(lib, there, [("Pop", ["2", "1"])])
            self.assertEqual((dict(out), delete), (dict(there), []))

    def test_the_x_hides_it_and_nothing_follows(self):
        self.settle([("Pop", [1]), ("Pop (1)", [1])])
        self.assertFalse(listcopies.press(self.d, "stick", "hide"))
        self.assertIsNone(listcopies.view(self.d, "stick"))
        self.settle([("Pop", [1]), ("Pop (1)", [1])])
        self.assertIsNone(listcopies.view(self.d, "stick"))
        self.assertEqual(listcopies.asked(self.d, "stick"), {"drop": [], "back": {}})

    def test_undo_before_the_run_just_takes_it_back(self):
        self.settle([("Pop", [1]), ("Pop (1)", [1])])
        self.assertTrue(listcopies.press(self.d, "stick", "remove"))
        self.assertEqual(listcopies.view(self.d, "stick"), {"doing": 1})
        self.assertFalse(listcopies.press(self.d, "stick", "undo"))
        self.assertEqual(listcopies.asked(self.d, "stick"), {"drop": [], "back": {}})

    def test_undo_while_the_run_goes_on_brings_it_back_with_the_next(self):
        self.settle([("Pop", [1]), ("Pop (1)", [1])])
        listcopies.press(self.d, "stick", "remove")
        did = listcopies.asked(self.d, "stick")
        listcopies.press(self.d, "stick", "undo")
        self.settle([("Pop", [1])], {"Pop (1)": ["/a"]}, did)
        self.assertEqual(listcopies.asked(self.d, "stick"), {"drop": [], "back": {"Pop (1)": ["/a"]}})

    def test_one_that_could_not_go_is_not_said_to_be_going_for_ever(self):
        self.settle([("Pop", [1]), ("Pop (1)", [1])])
        listcopies.press(self.d, "stick", "remove")
        self.settle([("Pop", [1]), ("Pop (1)", [1, 2])], {}, listcopies.asked(self.d, "stick"))
        self.assertIsNone(listcopies.view(self.d, "stick"))


@unittest.skipUnless(hand.analyser(), "needs the analyser's Python (pyrekordbox)")
class OnTheUsb(hand.RekordboxUsbHand):
    """The newer library is a real one in a temp folder; the older one's lists are given as rekordbox_pdb reads them."""
    def setUp(self):
        super().setUp()
        self.write(ALL)
        self.stick = usbcopy.ident(place.folder(self.usb))

    def second(self, *files):
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (99, 'JL (1)', 0, 0, :t)", t=self.top())
        for f in files:
            self.add("JL (1)", f)

    def test_the_copy_stays_until_remove_and_undo_brings_it_back(self):
        self.second(D, A, B)
        self.write(ALL)
        self.assertEqual(self.members("JL (1)"), [D, A, B])
        self.assertEqual(listcopies.view(self.dir, self.stick), {"names": ["JL"], "copies": 1})
        self.assertTrue(listcopies.press(self.dir, self.stick, "remove"))
        songs = self.members("JL")
        self.write(ALL)
        self.assertNotIn("JL (1)", self.titles())
        self.assertEqual(self.members("JL"), songs)
        self.assertEqual(listcopies.view(self.dir, self.stick), {"undo": 1, "names": ["JL"]})
        self.assertEqual(self.write(ALL), "")
        self.assertTrue(listcopies.press(self.dir, self.stick, "undo"))
        self.write(ALL)
        self.assertEqual(self.members("JL (1)"), [D, A, B])
        self.assertIsNone(listcopies.view(self.dir, self.stick))
        self.assertEqual(self.write(ALL), "")

    def test_a_song_put_in_the_copy_after_the_press_keeps_it(self):
        self.second(A, B, D)
        self.write(ALL)
        listcopies.press(self.dir, self.stick, "remove")
        self.add("JL (1)", C)
        self.write(ALL)
        self.assertEqual(self.members("JL (1)"), [A, B, D, C])

    def older(self, change):
        """His change in the older library alone: `change` gets its lists (names -> songs), as both had them."""
        both = {n: self.members(n) for n in self.titles()}
        web = place.web(self.usb)
        rows = lambda: [(n, [self.rb.device(r, web) for r in rs]) for n, rs in both.items()]
        created = self.sql("SELECT createdDate FROM property")[0][0] or ""
        ledger.keep(self.dir, f"pdb@{self.stick}@{created}", {"lists": [[n, ps] for n, ps in rows()]})
        change(both)
        with open(os.path.join(os.path.dirname(self.db), "export.pdb"), "wb") as f:
            f.write(b"older")
        import rekordbox_pdb
        p = mock.patch.object(rekordbox_pdb, "lists", lambda data, folder: rows())
        p.start()
        self.addCleanup(p.stop)

    def test_a_new_order_in_the_older_library_alone_reaches_the_newer_one(self):
        self.older(lambda x: x.update(JL=[D, B, A]))
        self.write(ALL)
        self.assertEqual(self.members("JL"), [D, B, A])

    def test_songs_in_and_out_there_do_too(self):
        self.older(lambda x: x.update(JL=[A, C, D]))
        self.write(ALL)
        self.assertEqual(self.members("JL"), [A, C, D])

    def test_a_list_new_or_deleted_there_does_too(self):
        def change(x):
            x.pop("Techno")
            x["Warm up"] = [C, A]
        self.older(change)
        self.write(ALL)
        self.assertNotIn("Techno", self.titles())
        self.assertEqual(self.members("Warm up"), [C, A])

    def test_a_list_he_changed_in_the_newer_one_is_not_deleted_from_there(self):
        self.older(lambda x: x.pop("JL"))
        self.drop("JL", A)
        self.write(ALL)
        self.assertEqual(self.members("JL"), [B, D])

    def test_older_accepts_the_change_it_took_over(self):
        self.older(lambda x: x.update(JL=[D, B, A]))
        job = {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [hand.song(r, self.g[r]) for r in ALL], "lists": [["JL", [A, B, D]]]}
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            self.rb.one(job, is_open=lambda: False)
        self.assertEqual(dict(job["older_lists"])["JL"], [self.rb.device(r, place.web(self.usb)) for r in (D, B, A)])


for name in [n for n in dir(hand.RekordboxUsbHand) if n.startswith("test_")]:  # (run in test_handmade already)
    setattr(OnTheUsb, name, None)


class Page(unittest.TestCase):
    def test_nothing_is_removed_while_rekordbox_is_open(self):
        import app
        with mock.patch.object(app, "usb_plugged", lambda: "/nowhere"), mock.patch.object(app, "rb_running", lambda: True), \
             mock.patch.object(listcopies, "press") as press, mock.patch.object(app, "dj_run") as run:
            self.assertIn("Close rekordbox", app.list_copies_post({"do": "remove"}))
        press.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
