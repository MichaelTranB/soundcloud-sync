"""Serato's crates on a FAT stick whose clock reads an hour off (serato.shifted, serato.joined): the _Serato_
folder's birth time names its record, and a FAT stick keeps local time with no zone, so after a daylight-saving or
time zone change the Mac reads it an hour off. The same folder is the same record: before (Dec 22), each name ran in
turn and took the other's writes for his edits, and the crates drifted from every other deck library (the Lexar's
"9 newly broken" playlists). Temp folders only.

    python3 -m unittest test_serato_clock"""
import os, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ledger, serato  # noqa: E402
import test_handmade  # noqa: E402

REAL = serato.library


def clock(hours):
    """The Mac reading the _Serato_ folder's birth time `hours` off."""
    def library(usb, old=False):
        stick, _, born = REAL(usb, old).rpartition("@")
        return f"{stick}@{float(born) + hours * 3600!r}" if born != "new" else f"{stick}@{born}"
    return mock.patch.object(serato, "library", library)


class Clock(test_handmade.SeratoHand):
    def records(self):
        return [k for k in ledger.load(self.dir) if k.startswith("serato@")]

    def test_an_hour_off_is_the_same_record(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3", "b.mp3"])
        self.g["b.mp3"] = "Techno"  # (b leaves House, d comes in)
        with clock(1):
            self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.listed("House"), ["a.mp3", "d.mp3"])  # (b went: The Crate's own, not his)
        self.assertEqual(len(self.records()), 1)
        self.g["b.mp3"] = "House"
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])  # (the clock back again)
        self.assertEqual(self.listed("House"), ["a.mp3", "b.mp3", "d.mp3"])
        self.assertEqual(self.listed("Techno"), ["c.mp3"])
        self.assertEqual(len(self.records()), 1)
        with clock(-5.5):  # (another time zone, a half hour one)
            self.assertEqual(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]), "")
        self.assertEqual(len(self.records()), 1)

    def test_two_records_that_drifted_are_made_one(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.g["b.mp3"] = "Techno"
        with clock(1), mock.patch.object(serato, "shifted", lambda d, key: []):  # (as before: a second record)
            self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.listed("House"), ["a.mp3", "b.mp3", "d.mp3"])  # (the drift: b kept as his)
        self.assertEqual(len(self.records()), 2)
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.listed("House"), ["a.mp3", "d.mp3"])
        self.assertEqual(self.listed("Techno"), ["b.mp3", "c.mp3"])
        self.assertEqual(len(self.records()), 1)

    def test_his_own_edits_stay_when_records_join(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.set("JL", ["a.mp3", "c.mp3"])  # he took b out of JL and put c in, in Serato
        with clock(1), mock.patch.object(serato, "shifted", lambda d, key: []):
            self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.assertEqual(self.listed("JL"), ["a.mp3", "c.mp3"])

    def test_a_folder_made_again_is_a_new_record(self):
        self.assertEqual(serato.shifted(self.dir, "serato@id:x@1000.0"), [])
        ledger.keep(self.dir, "serato@id:x@4600.0", {"n": 1})  # (an hour off: the same folder)
        ledger.keep(self.dir, "serato@id:x@1001.0", {"n": 2})  # (a second off: a folder made again)
        ledger.keep(self.dir, "serato@id:x@901000.0", {"n": 3})  # (days later)
        ledger.keep(self.dir, "serato@id:y@4600.0", {"n": 4})  # (another stick)
        self.assertEqual(serato.shifted(self.dir, "serato@id:x@1000.0"), ["serato@id:x@4600.0"])


if __name__ == "__main__":
    unittest.main()
