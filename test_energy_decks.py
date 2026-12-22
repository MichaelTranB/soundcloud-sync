"""Energy ratings on the decks (energy.py): "Energy N" goes in a song's Comment, as Lexicon writes it, only where the
Comment is empty or still exactly what The Crate wrote there last. A comment you typed is never written over, an
"Energy N" you typed becomes your rating, and nothing is written while rekordbox is open.
Temp folders only (test_handmade's scratch libraries), never a real library or USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_energy_decks"""
import json, os, sqlite3, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import energy, engine, test_handmade  # noqa: E402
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


def rated_by_job(d, levels):
    """The Crate's own ratings as its job keeps them (energy.run: the note, with the ratings each song had before)."""
    note = energy.load(d)
    for rel, n in levels.items():
        energy._keep(note, rel, {"e": n})
    energy._write(d, energy.NOTE, note)


def broken(sql, how):
    """Engine DJ's library, with one statement failing (a USB pulled or full mid-write): how(con, sql) instead."""
    from unittest import mock
    real = sqlite3.connect

    class Con:
        def __init__(self, con):
            self.con = con

        def execute(self, q, *a):
            return how(self.con, q) if q == sql else self.con.execute(q, *a)

        def __getattr__(self, n):
            return getattr(self.con, n)
    return mock.patch.object(engine.sqlite3, "connect", lambda *a, **k: Con(real(*a, **k)))


def lose_marks(d):
    """Its note of what it wrote lost (a new Mac, a damaged file): moved out beside the scratch app folder."""
    p = os.path.join(d, energy.WROTE)
    if os.path.exists(p):
        os.replace(p, os.path.join(os.path.dirname(d), "lost-" + energy.WROTE))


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

    def test_nothing_written_while_engine_dj_is_open(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        before = energy._read(self.dir, energy.WROTE)
        import usbsongs
        with mock.patch.object(usbsongs, "running", lambda app: app == "engine"):
            said = self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertIn("left alone", said)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (untouched, nor marked)
        self.assertEqual(energy._read(self.dir, energy.WROTE), before)
        self.run_with(["a.mp3"], {"a.mp3": 8})  # (it closes: caught up)
        self.assertEqual(self.comment("a.mp3"), "Energy 8")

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

    def test_marks_lost_its_own_comment_is_left_alone_never_yours(self):
        rated_by_job(self.dir, {"a.mp3": 6, "b.mp3": 5})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 5})
        lose_marks(self.dir)
        rated_by_job(self.dir, {"a.mp3": 8, "b.mp3": 5})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 5})
        self.assertEqual(energy.picks(self.dir), {})  # (not frozen as yours)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (its or yours: can't tell, so left alone)
        with open(os.path.join(self.dir, energy.WROTE), "w") as f:
            f.write("{damaged")
        rated_by_job(self.dir, {"a.mp3": 9, "b.mp3": 5})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 9, "b.mp3": 5})
        self.assertEqual(energy.picks(self.dir), {})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 6", "Energy 5"))
        self.assertEqual(energy.old(self.dir), 1)  # (the page: "1 song has an energy in your decks The Crate didn't write")
        self.assertEqual(energy.use_old(self.dir, energy.listed(self.dir), every=True), 1)  # Use The Crate's for all
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 9, "b.mp3": 5})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 9", "Energy 5"))
        self.assertEqual(energy.old(self.dir), 0)
        rated_by_job(self.dir, {"a.mp3": 9, "b.mp3": 7})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 9, "b.mp3": 7})
        self.assertEqual(self.comment("b.mp3"), "Energy 5")  # (it held the rating then: still can't tell, so asked)
        self.assertEqual(energy.listed(self.dir), [["b.mp3", "Energy 5"]])

    def test_marks_lost_a_row_holding_its_rating_now_is_asked_about_once_it_differs(self):
        rated_by_job(self.dir, {"a.mp3": 6})
        self.run_with(["a.mp3"], {"a.mp3": 6})
        lose_marks(self.dir)
        self.run_with(["a.mp3"], {"a.mp3": 6})  # (holds exactly its rating now: left as it is, never taken as its own)
        self.assertEqual((energy._read(self.dir, energy.WROTE), energy.old(self.dir)), ({}, 0))
        rated_by_job(self.dir, {"a.mp3": 8})
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertEqual((energy.picks(self.dir), energy.listed(self.dir)), ({}, [["a.mp3", "Energy 6"]]))
        self.assertEqual(energy.use_old(self.dir, [["a.mp3", "Energy 6"]]), 1)  # Use The Crate's
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "Energy 8")
        rated_by_job(self.dir, {"a.mp3": 9})
        self.run_with(["a.mp3"], {"a.mp3": 9})
        self.assertEqual((self.comment("a.mp3"), energy.old(self.dir)), ("Energy 9", 0))  # (its own again: follows)

    def test_an_energy_typed_before_install_that_matches_its_rating_is_never_written_over(self):
        self.typed_before_install({"a.mp3": "Energy 6"})
        rated_by_job(self.dir, {"a.mp3": 6})
        self.run_with(["a.mp3"], {"a.mp3": 6})  # (the same as its rating: nothing to do, nothing taken)
        self.assertEqual((energy._read(self.dir, energy.WROTE), energy.old(self.dir)), ({}, 0))
        rated_by_job(self.dir, {"a.mp3": 7})  # (re-rated: the file replaced, or a new measure)
        for _ in range(2):
            self.run_with(["a.mp3"], {"a.mp3": 7})
            self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (his: never written over unasked)
        self.assertEqual(energy.asked(self.dir), {"n": 1, "rows": [["a.mp3", "Energy 6", 7, 6]], "gave": 0})
        self.assertEqual(energy.picks(self.dir), {})

    def test_a_new_install_never_takes_an_old_energy_as_his(self):  # (no mark, no rating before: an old install's?)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 6})
        self.his("UPDATE Track SET comment='NA - Energy 9' WHERE filename='b.mp3'")
        lose_marks(self.dir)
        rated_by_job(self.dir, {"a.mp3": 8, "b.mp3": 8})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 8})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 6", "NA - Energy 9"))  # (left)
        self.assertEqual(energy.picks(self.dir), {"b.mp3": 9})  # (his own words: his; the bare one: never)
        self.assertEqual(energy.old(self.dir), 1)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (never written over by a run on its own)
        self.assertEqual(energy.use_old(self.dir, energy.listed(self.dir), every=True), 1)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 8})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 8", "NA - Energy 9"))

    def typed_before_install(self, typed):
        """Energy N he typed in the deck before The Crate was installed: no mark, nothing of its own to tell it by."""
        self.run_with(list(typed), {r: 0 for r in typed})  # (the rows, not rated yet: nothing written)
        for r, c in typed.items():
            self.his("UPDATE Track SET comment=? WHERE filename=?", c, r)
        self.assertFalse(energy._read(self.dir, energy.WROTE))

    def test_a_new_install_asks_about_an_energy_typed_before_it_keep_mine(self):
        self.typed_before_install({"a.mp3": "Energy 8"})
        rated_by_job(self.dir, {"a.mp3": 6})
        for _ in range(3):  # (never written over, nor taken as his, by a run on its own)
            self.run_with(["a.mp3"], {"a.mp3": 6})
            self.assertEqual((self.comment("a.mp3"), energy.picks(self.dir)), ("Energy 8", {}))
        self.assertEqual(energy.asked(self.dir), {"n": 1, "rows": [["a.mp3", "Energy 8", 6, 8]], "gave": 0})
        self.assertEqual(energy.keep_old(self.dir, [["a.mp3", "Energy 7"]]), 0)  # (not what the page showed)
        self.assertEqual(energy.keep_old(self.dir, [["a.mp3", "Energy 8"]]), 1)  # Keep mine
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 8})  # (his rating now, as one he typed)
        for _ in range(2):
            self.run_with(["a.mp3"], {"a.mp3": 8}, **{"a.mp3": {"energy_yours": True}})
            self.assertEqual(self.comment("a.mp3"), "Energy 8")
            self.assertEqual(energy.asked(self.dir)["n"], 0)  # (never asked about again)
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 8})

    def test_a_new_install_use_the_crates_then_undo_puts_his_back(self):
        self.typed_before_install({"a.mp3": "Energy 8"})
        rated_by_job(self.dir, {"a.mp3": 6})
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(energy.use_old(self.dir, [["a.mp3", "Energy 8"]]), 1)  # Use The Crate's
        self.assertEqual(energy.asked(self.dir), {"n": 0, "rows": [], "gave": 1})
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertEqual(energy.undo_old(self.dir), 1)  # Undo
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 8")  # (his, put back)
        self.assertEqual(energy.marks(self.dir, next(iter(energy._read(self.dir, energy.WROTE)))),
                         {"a.mp3": {"Energy 6"}})  # (never marked as The Crate's own)
        self.assertEqual((energy.picks(self.dir), energy.asked(self.dir)),
                         ({}, {"n": 1, "rows": [["a.mp3", "Energy 8", 6, 8]], "gave": 0}))  # (asked again, as before)
        rated_by_job(self.dir, {"a.mp3": 7})
        self.run_with(["a.mp3"], {"a.mp3": 7})
        self.assertEqual(self.comment("a.mp3"), "Energy 8")  # (never followed by its next rating)
        self.assertEqual(energy.asked(self.dir)["rows"], [["a.mp3", "Energy 8", 7, 8]])
        self.assertEqual(energy.keep_old(self.dir, [["a.mp3", "Energy 8"]]), 1)  # Keep mine after all
        self.run_with(["a.mp3"], {"a.mp3": 7})
        self.assertEqual((self.comment("a.mp3"), energy.picks(self.dir)), ("Energy 8", {"a.mp3": 8}))
        self.assertEqual(energy._olds(self.dir), {"stuck": {}, "fix": {}, "gave": {}, "back": {}, "was": {}})

    def test_use_the_crates_for_all_only_as_the_page_showed_it(self):  # (its confirm named those very songs)
        self.typed_before_install({"a.mp3": "Energy 8", "b.mp3": "Energy 9"})
        rated_by_job(self.dir, {"a.mp3": 6, "b.mp3": 5})
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 5})
        before = energy._read(self.dir, energy.OLD)
        self.assertEqual(energy.use_old(self.dir, [["a.mp3", "Energy 8"]], every=True), 0)  # (not the whole list)
        self.assertEqual(energy.use_old(self.dir, [["a.mp3", "Energy 8"], ["b.mp3", "Energy 7"]], every=True), 0)
        self.assertEqual(energy._read(self.dir, energy.OLD), before)  # (nothing done)
        self.assertEqual(energy.use_old(self.dir, energy.listed(self.dir), every=True), 2)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 5})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 6", "Energy 5"))
        self.assertEqual(energy.undo_old(self.dir), 2)  # (one Undo: every one it replaced)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 5})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 8", "Energy 9"))
        self.assertEqual(energy.asked(self.dir)["n"], 2)

    def test_a_write_that_fails_leaves_no_mark_of_its_own(self):  # (else the empty row reads as one he cleared)
        from unittest import mock

        def fail(con, q):
            raise sqlite3.OperationalError("disk I/O error")

        def bad(con, q):
            return type("Row", (), {"fetchone": lambda self: ("damaged",)})()
        for sql, how in (("COMMIT", fail), ("PRAGMA integrity_check", bad)):
            with self.subTest(sql):
                self.run_with(["a.mp3"], {"a.mp3": 0})  # (a row of its own, its comment empty: not rated yet)
                with broken(sql, how), mock.patch.object(energy, "pending", wraps=energy.pending) as p, \
                        self.assertRaises(Exception):
                    self.run_with(["a.mp3"], {"a.mp3": 6})
                p.assert_called_once()
                self.assertEqual(self.comment("a.mp3") or "", "")
                self.assertFalse([k for k in energy._read(self.dir, energy.WROTE) if k.startswith(energy.PENDING)])
                self.run_with(["a.mp3"], {"a.mp3": 6})
                self.assertEqual(self.comment("a.mp3"), "Energy 6")
                self.his("UPDATE Track SET comment='' WHERE filename='a.mp3'")  # (cleared for the next one)
                energy._write(self.dir, energy.WROTE, {})

    def test_a_rating_of_its_own_on_a_usb_is_never_taken_as_his(self):  # (a cloned stick shares the library:
        rated_by_job(self.dir, {"a.mp3": 7})                                # its "Energy 7" may be the other's)
        self.run_with(["a.mp3"], {"a.mp3": 7})
        rated_by_job(self.dir, {"a.mp3": 6})  # (re-rated: a better copy)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (he never typed: it follows)
        self.his("UPDATE Track SET comment='Energy 7' WHERE filename='a.mp3'")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")  # (left alone)
        self.assertEqual((energy.picks(self.dir), energy.old(self.dir)), ({}, 1))  # (not his; on the page)
        self.assertEqual(energy.use_old(self.dir, energy.listed(self.dir), every=True), 1)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.his("UPDATE Track SET comment='Energy 9' WHERE filename='a.mp3'")  # (never one of its own: his)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual((energy.picks(self.dir), energy.old(self.dir)), ({"a.mp3": 9}, 0))

    def test_marks_lost_his_own_words_still_count_as_his(self):
        rated_by_job(self.dir, {"a.mp3": 6, "b.mp3": 6, "c.mp3": 6})
        self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 6, "b.mp3": 6, "c.mp3": 6})
        self.his("UPDATE Track SET comment='NA - Energy 7' WHERE filename='a.mp3'")
        self.his("UPDATE Track SET comment='\U0001f525 closer' WHERE filename='b.mp3'")
        self.his("UPDATE Track SET comment='Energy 9' WHERE filename='c.mp3'")
        lose_marks(self.dir)
        rated_by_job(self.dir, {"a.mp3": 4, "b.mp3": 4, "c.mp3": 4})
        self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 4, "b.mp3": 4, "c.mp3": 4})
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 7})  # (his words around one: his)
        self.assertEqual(energy.listed(self.dir), [["c.mp3", "Energy 9"]])  # (a bare one: asked, never taken)
        self.assertEqual([self.comment(r) for r in ("a.mp3", "b.mp3", "c.mp3")],
                         ["NA - Energy 7", "\U0001f525 closer", "Energy 9"])

    def test_a_run_stopped_after_its_commit_still_knows_its_own(self):
        from unittest import mock
        self.run_with(["a.mp3"], {"a.mp3": 6})
        with mock.patch.object(energy, "mark"):  # (the deck holds "Energy 8"; its mark never kept)
            self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(self.comment("a.mp3"), "Energy 8")
        self.run_with(["a.mp3"], {"a.mp3": 9})
        self.assertEqual(energy.picks(self.dir), {})
        self.assertEqual(self.comment("a.mp3"), "Energy 9")
        self.assertFalse([k for k in energy._read(self.dir, energy.WROTE) if k.startswith(energy.PENDING)])

    def test_what_a_stopped_run_left_is_still_its_own_after_the_next_runs(self):
        from unittest import mock
        self.run_with(["a.mp3"], {"a.mp3": 6})
        with mock.patch.object(energy, "mark"):  # (the deck holds "Energy 8"; its mark never kept)
            self.run_with(["a.mp3"], {"a.mp3": 8})
        self.run_with(["a.mp3"], {"a.mp3": 8})  # (nothing to write: still pending)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 5})  # (another song written: a's kept beside it)
        self.assertEqual(energy._read(self.dir, energy.WROTE)[next(k for k in energy._read(self.dir, energy.WROTE))],
                         {"a.mp3": "Energy 8", "b.mp3": "Energy 5"})  # (settled, folded in)
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 9, "b.mp3": 5})
        self.assertEqual(energy.picks(self.dir), {})
        self.assertEqual(self.comment("a.mp3"), "Energy 9")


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

    def test_a_new_name_for_the_stick_keeps_its_marks(self):
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 6, "b.mp3": 5})
        (was,) = energy._read(self.dir, energy.WROTE)
        self.assertTrue(was.startswith("rbusb@born:"), was)
        with open(os.path.join(self.crate, ".thecrate"), "w") as f:  # (The Crate's note in its folder: id:)
            f.write("stick-1\n")
        self.sql("UPDATE content SET djComment = '' WHERE fileName = 'b.mp3'")  # he cleared it
        self.run_with(["a.mp3", "b.mp3"], {"a.mp3": 8, "b.mp3": 7})
        self.assertEqual(energy.picks(self.dir), {})
        self.assertEqual((self.comment("a.mp3"), self.comment("b.mp3")), ("Energy 8", ""))  # (cleared stays clear)
        (now,) = energy._read(self.dir, energy.WROTE)
        self.assertTrue(now.startswith("rbusb@id:stick-1@"), now)

    def test_another_librarys_marks_leave_the_row_alone(self):  # (the stick's library made anew: another createdDate)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        wrote = energy._read(self.dir, energy.WROTE)
        energy._write(self.dir, energy.WROTE, {"rbusb@elsewhere@2020-01-01": next(iter(wrote.values()))})
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(energy.picks(self.dir), {})  # (never taken as yours)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (its own or yours: can't tell, so left alone)
        self.assertEqual(energy.use_old(self.dir, energy.listed(self.dir), every=True), 1)  # Use The Crate's for all
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual((self.comment("a.mp3"), energy.old(self.dir)), ("Energy 8", 0))

    def test_a_write_that_fails_leaves_no_mark_of_its_own(self):  # (else the empty row reads as one he cleared)
        from unittest import mock
        self.run_with(["a.mp3"], {"a.mp3": 0})  # (a row of its own, its comment empty: not rated yet)
        real = self.rb.opened

        def opened(f):
            lib = real(f)

            def pulled():
                raise OSError("the USB was pulled")
            lib.session.commit = pulled
            return lib
        with mock.patch.object(self.rb, "opened", opened), \
                mock.patch.object(energy, "pending", wraps=energy.pending) as p, self.assertRaises(Exception):
            self.run_with(["a.mp3"], {"a.mp3": 6})
        p.assert_called_once()
        self.assertFalse([k for k in energy._read(self.dir, energy.WROTE) if k.startswith(energy.PENDING)])
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")

    def test_nothing_written_while_rekordbox_is_open(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        said = self.run_with(["a.mp3"], {"a.mp3": 9}, is_open=True)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertIn("rekordbox", said.lower())
        self.run_with(["a.mp3"], {"a.mp3": 9})  # (closed again: it catches up)
        self.assertEqual(self.comment("a.mp3"), "Energy 9")


@unittest.skipUnless(RB, "needs the analyser's Python (pyrekordbox)")
class MacEnergy(test_handmade.RekordboxMacHand):
    def run_with(self, rels, levels, running=lambda: 0, comments=None):
        lists = [["All songs", rels]]
        songs = rated([dict(song(r, self.g[r]), **({"comment": comments[r]} if comments and r in comments else {}))
                       for r in rels], levels)
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "songs": songs, "lists": lists}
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

    def test_marks_lost_its_own_comment_is_left_alone_never_yours(self):
        rated_by_job(self.dir, {"a.mp3": 6})
        self.run_with(["a.mp3"], {"a.mp3": 6})
        lose_marks(self.dir)
        rated_by_job(self.dir, {"a.mp3": 8})
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual(energy.picks(self.dir), {})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")

    def test_his_energy_typed_back_over_a_new_rating_is_his(self):  # (it once rated the song 7 itself)
        rated_by_job(self.dir, {"a.mp3": 7})
        self.run_with(["a.mp3"], {"a.mp3": 7})
        rated_by_job(self.dir, {"a.mp3": 6})  # (re-rated: an AIFF, a better copy)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")  # (he never typed: it follows)
        self.set("a.mp3", "Energy 7")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 7})

    def test_his_energy_where_another_library_still_holds_it_is_his(self):  # (the Engine USB not plugged in)
        rated_by_job(self.dir, {"a.mp3": 6})
        energy.mark(self.dir, "engine@stick", {"a.mp3": "Energy 7"})
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.set("a.mp3", "Energy 7")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 7")
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 7})

    def test_his_words_emoji_and_cleared_stay_his(self):
        rated_by_job(self.dir, {"a.mp3": 6, "b.mp3": 6, "c.mp3": 6})
        self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 6, "b.mp3": 6, "c.mp3": 6})
        self.set("a.mp3", "NA - Energy 7")
        self.set("b.mp3", "\U0001f525\U0001f525")
        self.set("c.mp3", "")
        rated_by_job(self.dir, {"a.mp3": 8, "b.mp3": 8, "c.mp3": 8})
        self.run_with(["a.mp3", "b.mp3", "c.mp3"], {"a.mp3": 8, "b.mp3": 8, "c.mp3": 8})
        self.assertEqual([self.comment(r) for r in ("a.mp3", "b.mp3", "c.mp3")],
                         ["NA - Energy 7", "\U0001f525\U0001f525", ""])
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 7})

    def test_a_song_comment_he_cleared_stays_clear(self):  # (as on Engine DJ and a USB: the song's own is the song's)
        self.run_with(["a.mp3"], {"a.mp3": 6}, comments={"a.mp3": "from the file"})
        self.set("a.mp3", "")
        self.run_with(["a.mp3"], {"a.mp3": 6}, comments={"a.mp3": "from the file"})
        self.assertEqual(self.comment("a.mp3"), "")
        self.assertFalse(any(self.wrote().values()))  # (never one of its own there)

    def test_a_write_that_fails_leaves_no_mark_of_its_own(self):  # (else the empty row reads as one he cleared)
        from unittest import mock
        self.run_with(["a.mp3"], {"a.mp3": 0})  # (a row of its own, its comment empty: not rated yet)
        with mock.patch.object(self.db, "commit", side_effect=OSError("disk full")), \
                mock.patch.object(energy, "pending", wraps=energy.pending) as p, self.assertRaises(OSError):
            self.run_with(["a.mp3"], {"a.mp3": 6})
        p.assert_called_once()
        self.db.session.expire_all()
        self.assertEqual(self.comment("a.mp3") or "", "")
        self.assertFalse([k for k in self.wrote() if k.startswith(energy.PENDING)])
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(self.comment("a.mp3"), "Energy 6")

    def test_a_write_that_fails_after_its_commit_still_knows_its_own(self):  # (pyrekordbox: then its playlist file)
        from unittest import mock
        self.run_with(["a.mp3"], {"a.mp3": 0})
        real = self.db.commit

        def late():
            real()
            raise OSError("the playlist file couldn't be written")
        with mock.patch.object(self.db, "commit", side_effect=late), self.assertRaises(OSError):
            self.run_with(["a.mp3"], {"a.mp3": 6})
        self.db.session.expire_all()
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertEqual([v for k, v in self.wrote().items() if k.startswith(energy.PENDING)], [{"a.mp3": "Energy 6"}])
        self.run_with(["a.mp3"], {"a.mp3": 8})
        self.assertEqual((self.comment("a.mp3"), energy.picks(self.dir)), ("Energy 8", {}))

    def test_back_to_the_crates_rating_sticks_over_one_typed_in_rekordbox(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.set("a.mp3", "Energy 9")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(energy.picks(self.dir), {"a.mp3": 9})  # (his)
        energy.pick(self.dir, "a.mp3", 0)  # "The Crate's rating" on the page
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual(energy.picks(self.dir), {})  # (sticks: never taken from that comment again)
        self.assertEqual((self.comment("a.mp3"), energy.old(self.dir)), ("Energy 9", 1))  # (his comment: on the page)
        self.assertEqual(energy.use_old(self.dir, [["a.mp3", "Energy 9"]]), 1)  # Use The Crate's
        self.run_with(["a.mp3"], {"a.mp3": 6}, running=lambda: 1)
        self.assertEqual(self.comment("a.mp3"), "Energy 9")  # (nothing written while rekordbox is open)
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual((self.comment("a.mp3"), energy.picks(self.dir), energy.old(self.dir)), ("Energy 6", {}, 0))
        self.assertEqual(energy.undo_old(self.dir), 1)  # Undo
        self.run_with(["a.mp3"], {"a.mp3": 6}, running=lambda: 1)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.run_with(["a.mp3"], {"a.mp3": 6})
        self.assertEqual((self.comment("a.mp3"), energy.picks(self.dir), energy.old(self.dir)), ("Energy 9", {}, 1))
        self.assertNotIn("Energy 9", json.dumps(self.wrote()))  # (his, put back: never marked as The Crate's)

    def test_nothing_written_while_rekordbox_is_open(self):
        self.run_with(["a.mp3"], {"a.mp3": 6})
        before = self.wrote()
        said = self.run_with(["a.mp3"], {"a.mp3": 9}, running=lambda: 1)
        self.assertEqual(self.comment("a.mp3"), "Energy 6")
        self.assertEqual(self.wrote(), before)  # (the note of what was written changes only after a real write)
        self.assertIn("rekordbox is open", said)


if __name__ == "__main__":
    unittest.main()
