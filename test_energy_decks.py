"""Energy ratings on the decks (energy.py): "Energy N" goes in a song's Comment, as Lexicon writes it, only where the
Comment is empty or still exactly what The Crate wrote there last. A comment you typed is never written over, an
"Energy N" you typed becomes your rating, and nothing is written while rekordbox is open.
Temp folders only (test_handmade's scratch libraries), never a real library or USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_energy_decks"""
import json, os, sqlite3, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import energy, test_handmade  # noqa: E402
from test_handmade import EngineHand, song  # noqa: E402

try:
    import pyrekordbox  # noqa: F401
    import sqlalchemy  # noqa: F401
    RB = True
except ImportError:
    RB = False


def load_tests(loader, tests, pattern):  # (only this file's own tests, not the harness classes it borrows)
    suite = unittest.TestSuite()
    for c in (EngineEnergy, UsbEnergy, MacEnergy):
        suite.addTests(c(n) for n in loader.getTestCaseNames(c) if n in vars(c))
    return suite


def rated(songs, levels):
    for s in songs:
        n = levels.get(s["rel"], 0)
        s["energy"], s["energy_tag"] = n, energy.tag(n)
    return songs


class EngineEnergy(EngineHand):
    def run_with(self, rels, levels, **extra):
        for r in rels:
            self.s[r].update(extra.get(r, {}))
        rated([self.s[r] for r in rels], levels)
        return self.write(rels)

    def comment(self, name):
        return self.q("SELECT comment FROM Track WHERE filename=?", name)[0][0]

    def test_new_rows_get_the_rating_and_yours_stays(self):
        said = self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 7, "b.mp3": 4})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")
        self.assertIn("2 energy ratings written", said)
        self.his("UPDATE Track SET comment='warm-up only' WHERE filename='a.mp3'")  # his own words
        self.his("UPDATE Track SET comment='' WHERE filename='b.mp3'")  # he cleared it
        said = self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 9, "b.mp3": 5})
        self.assertEqual(self.comment("a.mp3"), "warm-up only")
        self.assertEqual(self.comment("b.mp3"), "")
        self.assertNotIn("energy", said)

    def test_ours_follows_a_new_rating(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        said = self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "Energy 8")
        self.assertIn("1 energy rating written", said)

    def test_his_typed_energy_becomes_his_rating(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.his("UPDATE Track SET comment='Energy 3' WHERE filename='a.mp3'")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 3")
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 3})

    def test_a_song_with_its_own_comment_keeps_it(self):
        self.run_with(["a.mp3"], {"a.mp3": 6}, **{"a.mp3": {"comment": "from the file"}})
        self.assertEqual(self.comment("a.mp3"), "from the file")


@unittest.skipUnless(RB, "needs the analyser's Python (pyrekordbox)")
class UsbEnergy(test_handmade.RekordboxUsbHand):
    def run_with(self, rels, levels, is_open=False, comments=None):
        from unittest import mock
        songs = rated([dict(song(r, self.g[r]), **({"comment": comments[r]} if comments and r in comments else {}))
                       for r in rels], levels)
        lists = [["All songs", rels]]
        job = {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": songs, "lists": lists}
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            return self.rb.one(job, is_open=lambda: is_open)

    def comment(self, name):
        return self.sql("SELECT djComment FROM content WHERE fileName = :n", n=name)[0][0]

    def test_empty_gets_it_his_stays_ours_follows(self):
        said = self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 7, "b.mp3": 4, "c.mp3": 5})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")
        self.assertIn("3 energy ratings written", said)
        self.sql("UPDATE content SET djComment = 'his words' WHERE fileName = 'a.mp3'")
        self.sql("UPDATE content SET djComment = '' WHERE fileName = 'b.mp3'")
        said = self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 9, "b.mp3": 6, "c.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "his words")
        self.assertEqual(self.comment("b.mp3"), "")
        self.assertEqual(self.comment("c.mp3"), "Energy 8")
        self.assertIn("1 energy rating written", said)

    def test_his_typed_energy_becomes_his_rating(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.sql("UPDATE content SET djComment = 'energy 2' WHERE fileName = 'a.mp3'")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "energy 2")
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 2})

    def test_nothing_written_while_rekordbox_is_open(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        said = self.run_with(["a.mp3"], {"a.mp3": 9}, is_open=True)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertIn("rekordbox", said.lower())
        self.run_with(["a.mp3"], {"a.mp3": 9})  # (closed again: it catches up)
        self.assertEqual(self.comment("a.mp3"), "Energy 9")


@unittest.skipUnless(RB, "needs the analyser's Python (pyrekordbox)")
class MacEnergy(test_handmade.RekordboxMacHand):
    def run_with(self, rels, levels, running=lambda: 0):
        lists = [["All songs", rels]]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": rated([song(r, self.g[r]) for r in rels], levels), "lists": lists}
        said = self.rb.sync(self.db, job, self.models, running, self.file)
        self.db.session.expire_all()
        return said

    def comment(self, name):
        return self.db.get_content(FolderPath=os.path.join(self.src, name)).one().Commnt

    def set(self, name, text):
        self.db.get_content(FolderPath=os.path.join(self.src, name)).one().Commnt = text
        self.db.commit()
        self.db.session.expire_all()

    def wrote(self):
        try:
            with open(os.path.join(self.dir, energy.WROTE)) as f:
                return json.load(f)
        except OSError:
            return {}

    def test_empty_gets_it_his_stays_ours_follows(self):
        said = self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 7, "b.mp3": 4, "c.mp3": 5})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")
        self.assertIn("3 energy ratings written", said)
        self.set("a.mp3", "his words")
        self.set("b.mp3", "")
        said = self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 9, "b.mp3": 6, "c.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "his words")
        self.assertEqual(self.comment("b.mp3"), "")
        self.assertEqual(self.comment("c.mp3"), "Energy 8")
        self.assertIn("1 energy rating written", said)

    def test_his_typed_energy_becomes_his_rating(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.set("a.mp3", "Energy 10")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 10")
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 10})

    def test_nothing_written_while_rekordbox_is_open(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        before = self.wrote()
        said = self.run_with(["a.mp3"], {"a.mp3": 9}, running=lambda: 1)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertEqual(self.wrote(), before)  # (the note of what was written changes only after a real write)
        self.assertIn("rekordbox is open", said)


if __name__ == "__main__":
    unittest.main()
