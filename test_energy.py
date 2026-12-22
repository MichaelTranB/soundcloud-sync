"""Energy (energy.py): each song's 1-to-10 rating, yours always winning, and the decks' "Energy N" comment written only
where nothing of yours is. Run with the private Python (numpy):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_energy

Made-up sounds and notes in temp folders: nothing of yours is read or written."""
import json, os, shutil, tempfile, unittest, wave
from unittest import mock

import energy

try:
    import numpy as np
except ImportError:
    np = None


def wav(path, secs, loud, noise=0.0, rate=22050):
    """A made-up song: a 120 BPM kick (loud: its level) with some hiss (noise) on top."""
    n = int(secs * rate)
    t = np.arange(n) / rate
    beat = (t % 0.5) < 0.08
    y = loud * np.sin(2 * np.pi * 55 * t) * beat + noise * np.random.default_rng(1).standard_normal(n)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())


class Level(unittest.TestCase):
    def test_the_middle_of_a_library_is_six(self):
        self.assertEqual(energy.level(energy.MU), 6)

    def test_always_one_to_ten(self):
        hard = {k: energy.MU[k] + 10 * energy.SD[k] for k in energy.W}
        soft = {k: energy.MU[k] - 10 * energy.SD[k] for k in energy.W}
        self.assertEqual(energy.level(hard), 10)
        self.assertEqual(energy.level(soft), 1)

    def test_louder_and_busier_is_higher(self):
        up = dict(energy.MU, loud=energy.MU["loud"] + energy.SD["loud"], flux=energy.MU["flux"] + energy.SD["flux"])
        self.assertGreater(energy.level(up), energy.level(energy.MU))


class Yours(unittest.TestCase):
    """rating(): your pick, then an "Energy N" already in the song's comment, then The Crate's."""
    note = {"a.mp3": {"e": 5}, "old/b.mp3": {"e": 8}}

    def test_the_crates_own(self):
        self.assertEqual(energy.rating(self.note, {}, "a.mp3"), (5, False))
        self.assertEqual(energy.rating(self.note, {}, "none.mp3"), (0, False))

    def test_your_pick_wins(self):
        self.assertEqual(energy.rating(self.note, {"a.mp3": 9}, "a.mp3", "8A - Energy 3"), (9, True))

    def test_mixed_in_keys_comment_counts_as_yours(self):
        self.assertEqual(energy.rating(self.note, {}, "a.mp3", "8A - Energy 3"), (3, True))
        self.assertEqual(energy.rating(self.note, {}, "a.mp3", "energy:7 big room"), (7, True))
        self.assertEqual(energy.tagged("Energy 10"), 10)
        self.assertEqual(energy.tagged("Synergy 4"), 0)
        self.assertEqual(energy.tagged("energy 11"), 0)

    def test_a_moved_song_keeps_its_rating(self):
        self.assertEqual(energy.rating(self.note, {}, "new/b.mp3", "", "old/b.mp3"), (8, False))
        self.assertEqual(energy.rating(self.note, {"old/b.mp3": 2}, "new/b.mp3", "", "old/b.mp3"), (2, True))

    def test_the_decks_tag(self):
        self.assertEqual(energy.tag(7), "Energy 7")
        self.assertEqual(energy.tag(0), "")


class DeckComment(unittest.TestCase):
    """comment(cur, want, last): the deck row's Comment gets "Energy N" only where nothing of yours is."""

    def test_an_empty_comment_gets_it(self):
        self.assertEqual(energy.comment("", "Energy 6", None), "Energy 6")

    def test_your_own_comment_stays(self):
        self.assertIsNone(energy.comment("warm-up only", "Energy 6", None))
        self.assertIsNone(energy.comment("warm-up only", "Energy 6", "Energy 5"))

    def test_ours_is_brought_up_to_date(self):
        self.assertEqual(energy.comment("Energy 5", "Energy 6", "Energy 5"), "Energy 6")

    def test_one_you_cleared_stays_clear(self):
        self.assertIsNone(energy.comment("", "Energy 6", "Energy 5"))

    def test_already_right_or_nothing_to_say(self):
        self.assertIsNone(energy.comment("Energy 6", "Energy 6", None))
        self.assertIsNone(energy.comment("", "", None))


class Notes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_pick_and_back_to_the_crates(self):
        energy.pick(self.d, "a.mp3", 8)
        self.assertEqual(energy.picks(self.d), {"a.mp3": 8})
        energy.pick(self.d, "a.mp3", 0)
        self.assertEqual(energy.picks(self.d), {})

    def test_a_deck_rating_you_typed_is_kept_unless_you_picked_here(self):
        energy.pick(self.d, "a.mp3", 4)
        self.assertEqual(energy.adopt(self.d, {"a.mp3": 9, "b.mp3": 7, "c.mp3": 12}), 1)
        self.assertEqual(energy.picks(self.d), {"a.mp3": 4, "b.mp3": 7})

    def test_marks_are_kept_per_library(self):
        energy.mark(self.d, "rekordbox@1", {"a.mp3": "Energy 5"})
        energy.mark(self.d, "rekordbox@1", {"b.mp3": "Energy 7"})
        energy.mark(self.d, "engine@x", {"a.mp3": "Energy 6"})
        self.assertEqual(energy.marks(self.d, "rekordbox@1"), {"a.mp3": {"Energy 5"}, "b.mp3": {"Energy 7"}})
        self.assertEqual(energy.marks(self.d, "engine@x"), {"a.mp3": {"Energy 6"}})
        self.assertEqual(energy.marks(self.d, "rbusb@y"), {})

    def test_marks_follow_a_library_kept_under_another_name(self):
        energy.mark(self.d, "rbusb@born:1.5@2026", {"a.mp3": "Energy 5"})
        self.assertEqual(energy.marks(self.d, "rbusb@id:x@2026", "rbusb@born:1.5@2026"), {"a.mp3": {"Energy 5"}})
        energy.pending(self.d, "rbusb@id:x@2026", {"b.mp3": "Energy 7"})
        energy.mark(self.d, "rbusb@id:x@2026", {"b.mp3": "Energy 7"}, "rbusb@born:1.5@2026")
        self.assertEqual(energy._read(self.d, energy.WROTE),
                         {"rbusb@id:x@2026": {"a.mp3": "Energy 5", "b.mp3": "Energy 7"}})  # (moved over, settled)

    def test_own_is_every_rating_it_had_and_everything_it_wrote(self):
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 8, "past": [6]}, "bad.mp3": {"e": 0}})
        energy.mark(self.d, "engine@x", {"a.mp3": "Energy 5", "c.mp3": "Energy 3"})
        energy.pending(self.d, "rekordbox@1", {"c.mp3": "Energy 4"})  # (a run that stopped after its commit)
        self.assertEqual(energy.own(self.d), {"a.mp3": {"Energy 8", "Energy 6", "Energy 5"}, "bad.mp3": set(),
                                              "c.mp3": {"Energy 3", "Energy 4"}})

    def test_what_a_stopped_run_left_pending_is_kept_never_dropped(self):
        energy.mark(self.d, "rekordbox@1", {"a.mp3": "Energy 6"})
        energy.pending(self.d, "rekordbox@1", {"a.mp3": "Energy 8"})  # (it stopped after its commit, or just before)
        self.assertEqual(energy.marks(self.d, "rekordbox@1"), {"a.mp3": {"Energy 6", "Energy 8"}})  # (the row holds either)
        energy.pending(self.d, "rekordbox@1", {"b.mp3": "Energy 5"})  # the next run's, beside it
        self.assertEqual(energy.marks(self.d, "rekordbox@1"), {"a.mp3": {"Energy 6", "Energy 8"}, "b.mp3": {"Energy 5"}})
        energy.mark(self.d, "rekordbox@1", {"b.mp3": "Energy 5"})  # settled: folded in, not dropped
        self.assertEqual(energy._read(self.d, energy.WROTE), {"rekordbox@1": {"a.mp3": "Energy 8", "b.mp3": "Energy 5"}})
        energy.pending(self.d, "rekordbox@1", {"a.mp3": "Energy 9"})
        energy.mark(self.d, "rekordbox@1", {})  # (a run that wrote nothing itself settles it too)
        self.assertEqual(energy._read(self.d, energy.WROTE), {"rekordbox@1": {"a.mp3": "Energy 9", "b.mp3": "Energy 5"}})
        energy.pending(self.d, "rekordbox@1", {"a.mp3": "Energy 4"})
        energy.mark(self.d, "rekordbox@1", {"a.mp3": "Energy 3"})  # (this run's own over what was left)
        self.assertEqual(energy.marks(self.d, "rekordbox@1"), {"a.mp3": {"Energy 3"}, "b.mp3": {"Energy 5"}})

    def test_a_deck_row(self):
        ours = {"a.mp3": {"Energy 6", "Energy 7", "Energy 8"}, "new.mp3": set()}  # (7: rated 7 once, or another
        s = {"rel": "a.mp3", "energy_tag": "Energy 8", "energy_yours": False}  # library still holds its 7)
        said, lost = {"a.mp3": {"Energy 6"}}, {}
        # this library's mark kept: only that mark, or the rating now, is The Crate's there
        self.assertEqual(energy.row(s, "Energy 6", said, ours), ("Energy 8", 0))  # its own: follows
        self.assertEqual(energy.row(s, "Energy 8", said, ours), (None, 0))
        self.assertEqual(energy.row(s, "Energy 7", said, ours), (None, 7))  # typed back: his, though once its own
        self.assertEqual(energy.row(s, "NA - Energy 7", said, ours), (None, 7))  # his own words around it
        self.assertEqual(energy.row(s, "\U0001f525\U0001f525", said, ours), (None, 0))  # his emoji stay
        self.assertEqual(energy.row(s, "", said, ours), (None, 0))  # he cleared it: stays clear
        self.assertEqual(energy.row(s, "Energy 7", {"a.mp3": {"Energy 6", "Energy 7"}}, ours), ("Energy 8", 0))  # (pending)
        self.assertEqual(energy.row(dict(s, rel="b.mp3", was="a.mp3"), "Energy 6", said, ours), ("Energy 8", 0))  # (moved)
        self.assertEqual(energy.row(dict(s, comment="from the file"), "", said, ours), (None, 0))  # (the song's own)
        # its mark lost: one of The Crate's own anywhere may be its or his, so it is left alone and never taken as his
        self.assertEqual(energy.row(s, "Energy 6", lost, ours), (None, 0))
        self.assertEqual(energy.row(s, "Energy 7", lost, ours), (None, 0))
        self.assertEqual(energy.row(s, "Energy 9", lost, ours), (None, 0))  # (bare with no mark: asked, never taken)
        self.assertEqual(energy.row(s, "NA - Energy 7", lost, ours), (None, 7))
        self.assertEqual(energy.row(s, "\U0001f525\U0001f525", lost, ours), (None, 0))
        self.assertEqual(energy.row(s, "", lost, ours), ("Energy 8", 0))
        self.assertEqual(energy.row(dict(s, comment="from the file"), "", lost, ours), (None, 0))
        self.assertEqual(energy.row({"rel": "z.mp3"}, "Energy 6", lost, ours), (None, 0))  # not rated yet: waits
        self.assertEqual(energy.row({"rel": "new.mp3"}, "Energy 6", lost, ours), (None, 0))  # (bare, nothing to tell it by)
        self.assertEqual(energy.row({"rel": "new.mp3"}, "8A - Energy 6", lost, ours), (None, 6))  # (his own words: his)
        mine = dict(s, energy_tag="Energy 9", energy_yours=True)
        self.assertEqual(energy.row(mine, "Energy 6", said, ours), ("Energy 9", 0))  # your pick follows over its own
        self.assertEqual(energy.row(mine, "Energy 6", lost, ours), (None, 0))  # (can't tell: left)
        self.assertEqual(energy.row(mine, "Energy 7", said, ours), (None, 0))  # (yours: left, your pick stays)

    def test_how_a_row_stands(self):  # (judge: "" / heal / stuck / fix / back)
        ours = {"a.mp3": {"Energy 6", "Energy 7", "Energy 8"}}
        s, said, lost = {"rel": "a.mp3", "energy_tag": "Energy 8"}, {"a.mp3": {"Energy 6"}}, {}
        j = energy.judge
        self.assertEqual(j(s, "Energy 8", lost, ours), (None, 0, "heal"))  # its rating now, mark lost: its own again
        self.assertEqual(j(s, "Energy 6", lost, ours), (None, 0, "stuck"))  # its old one or his: left, on the page
        self.assertEqual(j(s, "Energy 6", lost, ours, fix={"a.mp3": "Energy 6"}), ("Energy 8", 0, "fix"))  # Update all
        self.assertEqual(j(s, "Energy 6", lost, ours, fix={"a.mp3": "Energy 7"}), (None, 0, "stuck"))  # (that very one)
        self.assertEqual(j(s, "NA - Energy 6", lost, ours), (None, 6, ""))  # (his words around it: his, never written over)
        self.assertEqual(j(dict(s, comment="from the file"), "Energy 6", lost, ours), (None, 0, ""))
        self.assertEqual(j(dict(s, energy_yours=True), "Energy 8", lost, ours), (None, 0, ""))  # (his pick: not healed)
        self.assertEqual(j({"rel": "a.mp3"}, "Energy 6", lost, ours), (None, 0, ""))  # (not rated yet: waits)
        # a new install: no mark, no rating before; a bare one may be an old install's
        new = {"a.mp3": {"Energy 8"}}
        self.assertEqual(j(s, "Energy 6", lost, new), (None, 0, "stuck"))
        self.assertEqual(j(s, "Energy 6", lost, new, fix={"a.mp3": "Energy 6"}), ("Energy 8", 0, "fix"))
        self.assertEqual(j(s, "8A - Energy 6", lost, new), (None, 6, ""))  # (Mixed In Key's, or his words: his)
        self.assertEqual(j(s, "", lost, new), ("Energy 8", 0, ""))
        # (rated something else before: still can't tell, an old USB's "Energy 6" may be his or its own from before)
        self.assertEqual(j(s, "Energy 6", lost, {"a.mp3": {"Energy 8", "Energy 7"}}), (None, 0, "stuck"))
        # a USB: a cloned stick holds the same library, so one of its own, past or present, is never taken as his
        self.assertEqual(j(s, "Energy 7", said, ours, usb=True), (None, 0, "stuck"))
        self.assertEqual(j(s, "Energy 7", said, ours), (None, 7, ""))  # (on the Mac: his)
        self.assertEqual(j(s, "Energy 9", said, ours, usb=True), (None, 9, ""))  # (never its own: his)
        self.assertEqual(j(s, "Energy 6", said, ours, usb=True), ("Energy 8", 0, ""))  # (its mark: follows)
        # one he went back to The Crate's rating from (pick 0) is never taken as his again
        drop = {"a.mp3": ["Energy 9", "NA - Energy 9"]}
        self.assertEqual(j(s, "Energy 9", said, ours, drop=drop), (None, 0, "stuck"))
        self.assertEqual(j(s, "Energy 9", lost, ours, drop=drop), (None, 0, "stuck"))
        self.assertEqual(j(s, "NA - Energy 9", said, ours, drop=drop), (None, 0, ""))  # (his words: left alone)
        self.assertEqual(j(s, "Energy 5", said, ours, drop=drop), (None, 5, ""))  # (a new one he types: his)
        # Keep mine: his for good, never asked about again
        self.assertEqual(j(s, "Energy 6", lost, ours, kept={"a.mp3": ["Energy 6"]}), (None, 0, ""))
        self.assertEqual(j(s, "Energy 6", lost, new, kept={"a.mp3": ["Energy 5", "Energy 6"]}), (None, 6, ""))
        self.assertEqual(j(s, "Energy 9", said, ours, drop=drop, kept={"a.mp3": ["Energy 9"]}), (None, 0, ""))
        self.assertEqual(j(s, "Energy 6", lost, new, kept={"a.mp3": ["Energy 5"]}), (None, 0, "stuck"))  # (that one)
        # Undo: his goes back where The Crate's own went over it, then is asked about again, never taken as his
        crate, back = {"a.mp3": {"Energy 8"}}, {"a.mp3": "Energy 6"}
        self.assertEqual(j(s, "Energy 8", crate, ours, back=back), ("Energy 6", 0, "back"))
        self.assertEqual(j(s, "Energy 6", crate, ours, back=back), (None, 0, "stuck"))
        self.assertEqual(j(s, "Energy 6", crate, ours, back=back, kept={"a.mp3": ["Energy 6"]}), (None, 6, ""))  # (Keep mine since)
        self.assertEqual(j(s, "warm-up", crate, ours, back=back), (None, 0, ""))  # (changed since: his, left)
        self.assertEqual(j(dict(s, comment="from the file"), "Energy 8", crate, ours, back=back), (None, 0, ""))

    def test_a_write_that_fails_takes_back_only_its_own_pending(self):
        lib = "rekordbox@1"
        self.assertEqual(energy.pending(self.d, lib, {}), {})
        energy.pending(self.d, lib, {"a.mp3": "Energy 8"})  # (a run that stopped: the row may hold it)
        before = energy.pending(self.d, lib, {"a.mp3": "Energy 9", "b.mp3": "Energy 5"})
        self.assertEqual(before, {"a.mp3": "Energy 8"})
        energy.unpend(self.d, lib, {"a.mp3": "Energy 9", "b.mp3": "Energy 5"}, before)  # (its commit failed)
        self.assertEqual(energy.marks(self.d, lib), {"a.mp3": {"Energy 8"}})  # (the stopped run's kept, as it was)
        energy.unpend(self.d, lib, {"a.mp3": "Energy 8"}, None)  # (pending() never ran: nothing)
        self.assertEqual(energy.marks(self.d, lib), {"a.mp3": {"Energy 8"}})
        p = energy.pending(self.d, "engine@x", {"c.mp3": "Energy 3", "d.mp3": "Energy 4"})
        energy.unpend(self.d, "engine@x", {"c.mp3": "Energy 3", "d.mp3": "Energy 4"}, p, held={"d.mp3"})
        self.assertEqual(energy.marks(self.d, "engine@x"), {"d.mp3": {"Energy 4"}})  # (the row holds it all the same)
        energy.unpend(self.d, "engine@x", {"d.mp3": "Energy 4"}, p)
        self.assertNotIn(energy.PENDING + "engine@x", energy._read(self.d, energy.WROTE))
        energy.pending(self.d, lib, {"b.mp3": "Energy 2"})  # (a later run's own: never taken back by an older one)
        energy.unpend(self.d, lib, {"b.mp3": "Energy 5"}, {})
        self.assertEqual(energy.marks(self.d, lib), {"a.mp3": {"Energy 8"}, "b.mp3": {"Energy 2"}})

    def test_heal_keeps_a_row_as_written_where_it_was_kept_under_an_old_name(self):
        energy.mark(self.d, "rbusb@born:1@2026", {"a.mp3": "Energy 5"})
        energy.heal(self.d, "rbusb@id:x@2026", {}, "rbusb@born:1@2026")
        self.assertNotIn("rbusb@id:x@2026", energy._read(self.d, energy.WROTE))
        energy.heal(self.d, "rbusb@id:x@2026", {"b.mp3": "Energy 8"}, "rbusb@born:1@2026")
        self.assertEqual(energy.marks(self.d, "rbusb@id:x@2026", "rbusb@born:1@2026"),
                         {"a.mp3": {"Energy 5"}, "b.mp3": {"Energy 8"}})

    def test_back_to_the_crates_rating_sticks_over_the_deck_comment_it_was_taken_from(self):
        self.assertEqual(energy.adopt(self.d, {"a.mp3": (9, "Energy 9")}), 1)
        self.assertEqual(energy.picks(self.d), {"a.mp3": 9})
        energy.pick(self.d, "a.mp3", 0)  # "The Crate's rating"
        self.assertEqual(energy.adopt(self.d, {"a.mp3": (9, "Energy 9")}), 0)  # (that very comment: never again)
        self.assertEqual(energy.picks(self.d), {})
        self.assertEqual(energy.adopt(self.d, {"a.mp3": (7, "Energy 7")}), 1)  # (a new one he types: his)
        energy.pick(self.d, "a.mp3", 0)
        energy.pick(self.d, "a.mp3", 0)
        energy.pick(self.d, "b.mp3", 0)  # (none taken from the deck: nothing noted)
        self.assertEqual(energy._typed(self.d), {"from": {}, "drop": {"a.mp3": ["Energy 9", "Energy 7"]}})
        energy.pick(self.d, "a.mp3", 4)
        self.assertEqual(energy.adopt(self.d, {"a.mp3": (3, "Energy 3")}), 0)  # (picked here: yours stays)

    def test_old_energies_are_asked_about_and_put_right_only_on_a_button(self):
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 8}, "b.mp3": {"e": 5}, "c.mp3": {"e": 4}})  # (a new install)
        a, b, c = ({"rel": r, "energy_tag": energy.tag(n)} for r, n in (("a.mp3", 8), ("b.mp3", 5), ("c.mp3", 4)))
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(a, "Energy 6"))  # (an old install's or his: can't tell)
        self.assertIsNone(look.row(b, "Energy 5"))  # (its rating now: its own again)
        self.assertIsNone(look.row(c, "NA - Energy 3"))  # (his)
        look.keep()
        self.assertEqual(energy.asked(self.d), {"n": 1, "rows": [["a.mp3", "Energy 6", 8, 6]], "gave": 0})
        self.assertEqual(energy.marks(self.d, "engine@x"), {"b.mp3": {"Energy 5"}})
        self.assertEqual(energy.picks(self.d), {"c.mp3": 3})
        self.assertEqual(energy.use_old(self.d, [["z.mp3", "Energy 6"]]), 0)  # (the list changed since: nothing)
        self.assertEqual(energy.use_old(self.d, [["a.mp3", "Energy 7"]]), 0)
        self.assertEqual(energy.use_old(self.d, []), 0)
        look = energy.Look(self.d, "engine@x", usb=True)  # (a run reading while he presses it)
        self.assertEqual(energy.use_old(self.d, [["a.mp3", "Energy 6"]]), 1)  # Use The Crate's
        self.assertEqual(energy.old(self.d), 0)
        self.assertIsNone(look.row(a, "Energy 6"))
        look.keep()
        self.assertEqual((energy.old(self.d), energy._olds(self.d)["fix"]), (0, {"engine@x": {"a.mp3": "Energy 6"}}))
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertEqual(look.row(a, "Energy 6"), "Energy 8")  # (put right at the next run)
        self.assertIsNone(look.row(dict(a, rel="z.mp3"), "Energy 6"))  # (only the rows it was told)
        look.keep()
        self.assertEqual(energy._olds(self.d)["fix"], {"engine@x": {"a.mp3": "Energy 6"}})  # (until it is written)
        energy.mark(self.d, "engine@x", {"a.mp3": "Energy 8"})
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(a, "Energy 8"))
        look.keep()
        self.assertEqual(energy._olds(self.d), {"stuck": {}, "fix": {}, "gave": {"engine@x": {"a.mp3": "Energy 6"}},
                                                "back": {}, "was": {}})  # (what it replaced: kept for Undo)
        self.assertEqual(energy.undo_old(self.d, [["a.mp3", "Energy 5"]]), 0)  # (not one it replaced)
        self.assertEqual(energy.undo_old(self.d), 1)  # Undo
        self.assertEqual(energy.asked(self.d), {"n": 1, "rows": [["a.mp3", "Energy 6", 8, 6]], "gave": 0})
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertEqual(look.row(a, "Energy 8"), "Energy 6")  # (his goes back)
        look.keep()
        energy.mark(self.d, "engine@x", {"a.mp3": "Energy 6"})
        self.assertEqual(energy.marks(self.d, "engine@x"), {"a.mp3": {"Energy 8"}, "b.mp3": {"Energy 5"}})  # (his)
        self.assertEqual(energy.pending(self.d, "engine@x", {"a.mp3": "Energy 6"}), {})
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(a, "Energy 6"))  # (asked about again, never taken as his unasked)
        look.keep()
        self.assertEqual((energy.picks(self.d), energy.old(self.d)), ({"c.mp3": 3}, 1))
        self.assertEqual(energy.keep_old(self.d, [["a.mp3", "Energy 6"]]), 1)  # Keep mine
        self.assertEqual(energy.picks(self.d), {"a.mp3": 6, "c.mp3": 3})
        self.assertEqual(energy._typed(self.d)["from"], {"a.mp3": ["Energy 6"], "c.mp3": ["NA - Energy 3"]})
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(a, "Energy 6"))
        look.keep()
        self.assertEqual(energy._olds(self.d), {"stuck": {}, "fix": {}, "gave": {}, "back": {}, "was": {}})
        energy.hide_old(self.d)  # (the X: nothing to hide is fine)

    def test_keep_mine_never_overwrites_a_pick_made_here_and_ends_a_drop(self):
        energy._write(self.d, energy.OLD, {"stuck": {"engine@x": {"a.mp3": "Energy 6", "b.mp3": "Energy 9"}}})
        energy.pick(self.d, "a.mp3", 4)
        energy._write(self.d, energy.TYPED, {"from": {}, "drop": {"b.mp3": ["Energy 9", "NA - Energy 9"]}})
        self.assertEqual([r[3] for r in energy.asked(self.d)["rows"]], [4, 9])  # (what Keep mine leaves: the confirm)
        self.assertEqual(energy.keep_old(self.d, [["a.mp3", "Energy 6"]], every=True), 0)  # (not the whole list)
        self.assertEqual(energy.keep_old(self.d, energy.listed(self.d), every=True), 2)  # Keep mine for all
        self.assertEqual(energy.picks(self.d), {"a.mp3": 4, "b.mp3": 9})
        t = energy._typed(self.d)
        self.assertEqual((t["from"], t["drop"]), ({"a.mp3": ["Energy 6"], "b.mp3": ["Energy 9"]},
                                                  {"b.mp3": ["NA - Energy 9"]}))
        self.assertEqual(energy.asked(self.d)["n"], 0)
        # its Undo: only for that very list; puts back what it changed (his pick made here stays)
        self.assertEqual(energy.undo_keep(self.d, [["a.mp3", "Energy 6"]]), 0)
        self.assertEqual(energy.undo_keep(self.d, "junk"), 0)
        energy.pick(self.d, "a.mp3", 5)  # (a pick he makes since: stays)
        self.assertEqual(energy.undo_keep(self.d, [["a.mp3", "Energy 6"], ["b.mp3", "Energy 9"]]), 2)
        self.assertEqual(energy.picks(self.d), {"a.mp3": 5})
        self.assertEqual(energy._typed(self.d), {"from": {}, "drop": {"b.mp3": ["NA - Energy 9", "Energy 9"]}})
        self.assertEqual(energy._olds(self.d)["stuck"], {"engine@x": {"a.mp3": "Energy 6", "b.mp3": "Energy 9"}})
        self.assertEqual(energy.undo_keep(self.d, [["a.mp3", "Energy 6"], ["b.mp3", "Energy 9"]]), 0)  # (once)
        self.assertEqual(energy.keep_old(self.d, [["b.mp3", "Energy 9"]]), 1)  # (one song: its own Undo)
        self.assertEqual(energy.undo_keep(self.d, [["b.mp3", "Energy 9"]]), 1)
        self.assertEqual((energy.picks(self.d), energy.old(self.d)), ({"a.mp3": 5}, 2))

    def test_an_old_usbs_energy_is_asked_about_though_the_crate_rated_the_song_since(self):
        # he typed "Energy 4" on an old USB, "Energy 5" on another; The Crate rated the song 6, then 7 since
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 7, "past": [6]}})
        energy.mark(self.d, "rekordbox@mac", {"a.mp3": "Energy 7"})
        a = {"rel": "a.mp3", "energy_tag": "Energy 7"}
        for _ in range(2):  # (asked again at each run until he answers)
            for usb, his in (("engine@usb1", "Energy 4"), ("engine@usb2", "Energy 5")):
                look = energy.Look(self.d, usb, usb=True)
                self.assertIsNone(look.row(a, his))  # (never taken as his, never written over)
                look.keep()
        self.assertEqual(energy.picks(self.d), {})  # (the song's rating stays The Crate's 7)
        self.assertEqual(energy.asked(self.d)["rows"], [["a.mp3", "Energy 4", 7, 4], ["a.mp3", "Energy 5", 7, 5]])
        look = energy.Look(self.d, "rekordbox@mac")
        self.assertIsNone(look.row(a, "Energy 7"))  # (the Mac keeps The Crate's 7, never rewritten to his 4)
        look.keep()
        self.assertEqual(energy.picks(self.d), {})

    def test_every_energy_he_kept_in_each_library_stays_his(self):
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 8}})
        a = {"rel": "a.mp3", "energy_tag": "Energy 8"}
        for lib, his in (("engine@1", "Energy 4"), ("engine@2", "Energy 5"), ("engine@3", "Energy 6")):
            look = energy.Look(self.d, lib, usb=True)
            self.assertIsNone(look.row(a, his))
            look.keep()
        self.assertEqual(energy.old(self.d), 1)
        self.assertEqual(energy.keep_old(self.d, energy.listed(self.d), every=True), 3)  # Keep mine for all
        self.assertEqual(energy.picks(self.d), {"a.mp3": 4})  # (one song: its first)
        self.assertEqual(energy._typed(self.d)["from"], {"a.mp3": ["Energy 4", "Energy 5", "Energy 6"]})
        mine = dict(a, energy_tag="Energy 4", energy_yours=True)
        for lib, his in (("engine@1", "Energy 4"), ("engine@2", "Energy 5"), ("engine@3", "Energy 6")):
            look = energy.Look(self.d, lib, usb=True)
            self.assertIsNone(look.row(mine, his))  # (each stays his, none asked about again)
            look.keep()
        self.assertEqual(energy.old(self.d), 0)
        energy._write(self.d, energy.TYPED, {"from": {"b.mp3": "Energy 3"}})  # (as an older one kept it)
        self.assertEqual(energy._typed(self.d), {"from": {"b.mp3": ["Energy 3"]}, "drop": {}})
        energy.pick(self.d, "a.mp3", 0)  # (back to The Crate's: from each comment it was taken from)
        self.assertEqual(energy._typed(self.d)["drop"], {})
        energy.adopt(self.d, {"a.mp3": (5, "Energy 5")})
        energy.adopt(self.d, {"c.mp3": (2, "Energy 2")})
        energy.pick(self.d, "c.mp3", 0)
        self.assertEqual(energy._typed(self.d)["drop"], {"c.mp3": ["Energy 2"]})

    def test_a_moved_songs_row_shows_what_the_decks_get(self):
        energy._write(self.d, energy.NOTE, {"old/a.mp3": {"e": 8}})  # (rated before it moved)
        s = {"rel": "new/a.mp3", "was": "old/a.mp3", "energy_tag": "Energy 8"}
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(s, "Energy 6"))
        look.keep()
        self.assertEqual(energy.asked(self.d)["rows"], [["new/a.mp3", "Energy 6", 8, 6]])  # (→ 8: what it writes)
        self.assertEqual(energy._olds(self.d)["was"], {"engine@x": {"new/a.mp3": "old/a.mp3"}})
        self.assertEqual(energy.use_old(self.d, energy.listed(self.d), every=True), 1)
        self.assertEqual(energy._olds(self.d)["was"], {})  # (asked about no more)
        energy.undo_old(self.d)
        look = energy.Look(self.d, "engine@x", usb=True)
        self.assertIsNone(look.row(s, "Energy 6"))
        look.keep()
        self.assertEqual(energy.asked(self.d)["rows"][0][2], 8)

    def test_old_energies_move_over_to_a_librarys_new_name(self):
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 8}})
        energy._write(self.d, energy.OLD, {"stuck": {"rbusb@old@1": {"a.mp3": "Energy 6"}}, "fix": "junk",
                                           "gave": {"rbusb@old@1": {"b.mp3": "Energy 4"}}})
        self.assertEqual(energy.old(self.d), 1)
        look = energy.Look(self.d, "rbusb@new@1", "rbusb@old@1", usb=True)
        look.row({"rel": "a.mp3", "energy_tag": "Energy 8"}, "Energy 6")
        look.keep()
        self.assertEqual(energy._olds(self.d), {"stuck": {"rbusb@new@1": {"a.mp3": "Energy 6"}}, "fix": {},
                                                "gave": {"rbusb@new@1": {"b.mp3": "Energy 4"}}, "back": {}, "was": {}})

    def test_status_while_it_runs_or_waits(self):
        p = os.path.join(self.d, energy.PROGRESS)
        for text, want in ((f"3\t10\t{os.getpid()}", [3, 10, ""]), (f"3\t10\t{os.getpid()}\trekordbox", [3, 10, "rekordbox"]),
                           ("3\t10\t999999999", None), ("junk", None)):
            with open(p, "w") as f:
                f.write(text)
            self.assertEqual(energy.status(self.d), want)

    def test_dj_open(self):
        from types import SimpleNamespace as R
        with mock.patch("subprocess.run", lambda *a, **k: R(returncode=1, stdout="")):
            self.assertEqual(energy.dj_open(), "")
        with mock.patch("subprocess.run", lambda *a, **k: R(returncode=0, stdout="9106 Engine DJ\n")):
            self.assertEqual(energy.dj_open(), "Engine DJ")
        with mock.patch("subprocess.run", side_effect=OSError("no pgrep")):
            self.assertEqual(energy.dj_open(), "a DJ app")  # (can't tell: waits)

    def test_start_waits_for_the_dj_app_and_runs_in_the_background(self):
        src = os.path.join(self.d, "music"); os.mkdir(src)
        with open(os.path.join(src, "a.mp3"), "wb") as f:
            f.write(b"x")
        with mock.patch.object(energy, "dj_open", lambda: "rekordbox"), mock.patch("subprocess.Popen") as pop:
            self.assertFalse(energy.start(self.d, src, ["a.mp3"], "/bin/sh"))
            pop.assert_not_called()
        with mock.patch.object(energy, "dj_open", lambda: ""), mock.patch("subprocess.Popen") as pop:
            self.assertTrue(energy.start(self.d, src, ["a.mp3"], "/bin/sh"))
        lead = [energy.TASKPOLICY, "-b"] if os.path.exists(energy.TASKPOLICY) else []
        self.assertEqual(pop.call_args[0][0], lead + ["/bin/sh", os.path.abspath(energy.__file__)])
        self.assertLessEqual(energy.workers(), 2)

    def test_todo_is_new_changed_or_older_measure(self):
        src = os.path.join(self.d, "music"); os.mkdir(src)
        for n in ("a.mp3", "b.mp3", "c.mp3"):
            with open(os.path.join(src, n), "wb") as f:
                f.write(b"x" * 10)
        st = os.stat(os.path.join(src, "a.mp3"))
        rec = {"size": st.st_size, "mtime": int(st.st_mtime), "v": energy.V, "e": 6}
        energy._write(self.d, energy.NOTE, {"a.mp3": rec, "b.mp3": dict(rec, v=energy.V - 1)})
        self.assertEqual(sorted(energy.todo(self.d, src, ["a.mp3", "b.mp3", "c.mp3", "gone.mp3"])), ["b.mp3", "c.mp3"])

    def test_view_reads_again_when_a_note_changes(self):
        energy._write(self.d, energy.NOTE, {"a.mp3": {"e": 5}, "bad.mp3": {"e": 0}})
        energy._write(self.d, energy.CACHE, {"m.mp3": {"comment": "Energy 9"}, "a.mp3": {"comment": ""}})
        self.assertEqual(energy.view(self.d), {"a.mp3": [5, 0], "m.mp3": [9, 1]})
        os.utime(os.path.join(self.d, energy.NOTE), ns=(1, 1))
        energy.pick(self.d, "a.mp3", 2)
        self.assertEqual(energy.view(self.d)["a.mp3"], [2, 1])

    def test_start_does_nothing_without_songs_to_rate(self):
        self.assertFalse(energy.start(self.d, self.d, [], "/bin/true"))
        self.assertFalse(energy.start(self.d, self.d, ["a.mp3"], "/no/such/python"))


@unittest.skipUnless(np is not None and __import__("beats").ffmpeg(), "needs numpy and ffmpeg")
class Run(unittest.TestCase):
    """The job itself on made-up songs: a hard one rates above a soft one, and the decks are told once."""

    def test_rates_and_tells_the_decks(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "music"); os.mkdir(src)
        wav(os.path.join(src, "hard.wav"), 20, 0.9, 0.3)
        wav(os.path.join(src, "soft.wav"), 20, 0.05, 0.002)
        with open(os.path.join(src, "tiny.wav"), "wb") as f:
            f.write(b"not a sound")
        with mock.patch("autodecks.mark") as told, mock.patch.object(energy, "dj_open", lambda: ""):
            self.assertEqual(energy.run({"dir": d, "src": src, "rels": ["hard.wav", "soft.wav", "tiny.wav"]}), 3)
            told.assert_called_once_with(d, "energy")
        note = energy.load(d)
        self.assertGreater(note["hard.wav"]["e"], note["soft.wav"]["e"])
        self.assertEqual(note["tiny.wav"]["e"], 0)
        self.assertFalse(os.path.exists(os.path.join(d, energy.PROGRESS)))
        with mock.patch("autodecks.mark") as told:  # nothing new: nothing rated, the decks not told again
            self.assertEqual(energy.run({"dir": d, "src": src, "rels": ["hard.wav", "soft.wav", "tiny.wav"]}), 0)
            told.assert_not_called()

    def test_waits_while_a_dj_app_is_open_then_goes_on(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "music"); os.mkdir(src)
        for n in ("a.wav", "b.wav", "c.wav"):
            wav(os.path.join(src, n), 6, 0.5, 0.1)
        looks, seen = [], []

        def dj_open():  # rekordbox open for the first two looks, then closed
            looks.append(1)
            return "rekordbox" if len(looks) <= 2 else ""

        def sleep(_):
            seen.append(energy.status(d))

        with mock.patch("autodecks.mark"), mock.patch.object(energy, "dj_open", dj_open), \
                mock.patch.object(energy.time, "sleep", sleep):
            self.assertEqual(energy.run({"dir": d, "src": src, "rels": ["a.wav", "b.wav", "c.wav"]}), 3)
        self.assertEqual(seen, [[0, 3, "rekordbox"], [0, 3, "rekordbox"]])  # (paused, the page told, nothing rated)
        self.assertEqual(sorted(energy.load(d)), ["a.wav", "b.wav", "c.wav"])  # (then where it left off)
        self.assertIsNone(energy.status(d))

    def test_a_new_rating_keeps_the_ones_before(self):
        note = {}
        energy._keep(note, "a.mp3", {"e": 6})
        energy._keep(note, "a.mp3", {"e": 8})
        energy._keep(note, "a.mp3", {"e": 6})
        self.assertEqual(note["a.mp3"], {"e": 6, "past": [8]})
        energy._keep(note, "a.mp3", {"e": 0})
        self.assertEqual(note["a.mp3"]["past"], [6, 8])


class Page(unittest.TestCase):
    def test_the_keep_open_line_while_rating(self):
        import app
        with mock.patch.object(energy, "status", lambda d: [40, 1179, ""]):
            self.assertEqual(app.keep_open("", None, {}, False), "Rating your songs' energy · 40 of 1,179" + app.KEEP)
        with mock.patch.object(energy, "status", lambda d: [40, 1179, "rekordbox"]):
            self.assertEqual(app.keep_open("", None, {}, False),
                             "Energy: paused while rekordbox is open · 40 of 1,179" + app.KEEP)

    def test_the_page_says_keep_your_mac_on_and_paused(self):  # (one term, as keep_open says it: the job runs on its own)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8") as f:
            page = f.read()
        at = page.index("if (f.energy) d.append")
        line = page[at:page.index(";\n", at)]  # (running and paused)
        self.assertEqual(line.count("Keep your Mac on, lid open. "), 2)  # (running and paused: as app.KEEP)
        self.assertNotIn("Keep your Mac on. ", line)
        self.assertNotIn("Keep The Crate open", line)
        self.assertIn("paused while", line)

    def test_a_problem_starting_it_is_logged_and_the_run_goes_on(self):
        import dj
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.object(energy, "start", side_effect=OSError("no room")), \
                mock.patch.object(dj, "tracks", lambda dir, src: ["a.mp3"]):
            self.assertFalse(dj.rate_energy(d, d))
        with open(os.path.join(d, "dj.log")) as f:
            self.assertIn("ENERGY PROBLEM", f.read())

    def test_a_song_not_rated_yet_sends_the_very_row_it_did_before(self):  # (else every song goes to the cloud again)
        import app
        songs = [{"rel": "x.mp3", "title": "X", "artist": "A", "bpm": 124.0, "musical_key": "8A", "genres": ["House"],
                  "playlist": "P", "lists": ["P"], "size": 0, "mtime": 5},
                 {"rel": "y.mp3", "title": "Y", "artist": "B", "bpm": 122.0, "musical_key": "9A", "genres": [],
                  "playlist": "P", "lists": ["P"], "size": 0, "mtime": 5, "energy": 7, "energy_yours": True}]
        with mock.patch.object(app.dj, "library", lambda *a: songs), \
                mock.patch.object(app.smartedit, "view", lambda *a: {"songs": {}}), \
                mock.patch.object(app.phone, "reviewed", lambda *a: {}):
            x, y = app.phone_songs()["songs"]
        before = {"f": "x.mp3", "t": "X", "a": "A", "bpm": 124.0, "k": "8A", "g": ["House"], "pl": "P", "lists": ["P"],
                  "liked": False, "smart": False, "ok": 0}  # (main's row, key for key and in its order; no file: no v)
        self.assertEqual(json.dumps(x), json.dumps(before))  # (so its cloud hash, json.dumps of it sorted, is too)
        self.assertEqual(json.dumps(x, sort_keys=True), json.dumps(before, sort_keys=True))
        self.assertEqual((y["e"], y["em"]), (7, 1))

    def test_energy_the_crate_didnt_write_on_the_page(self):  # (one line, one button: a list, song by song)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn('<div class="alert hot deck" id="nrgAlert" role="status" hidden></div>', page)
        self.assertIn("nrgAlert(S.energyOld || {});", page)
        at = page.index("function nrgAlert(O)")
        line = page[at:page.index("\nconst ", at)]
        self.assertIn("' an energy in your decks The Crate didn\\'t write'", line)
        self.assertIn("'Keep or replace'", line)
        self.assertIn("$('nrgList').showModal()", line)
        self.assertIn("'The Crate\\'s energy replaces yours on '", line)  # (the done line: Undo and the X)
        self.assertIn("textContent: 'Undo', onclick: () => nrgUndo(true)", line)
        self.assertIn("post('/api/dj/energy-old', { hide: true })", line)
        at = page.index("function nrgList()")
        sheet = page[at:page.index("\n}\n", at)]
        for words in ("'Keep mine'", "'Use The Crate\\'s'", "'Keep mine for all'", "'Use The Crate\\'s for all'",
                      "nrgN(c) + ' → ' + (n || '–')", "yes: 'Replace'", "'Replace your energy on '",
                      "'Undo puts yours back.'"):
            self.assertIn(words, sheet)
        self.assertEqual(sheet.count("nrgUse(all, true)"), 1)  # (for all: only once the confirm says yes)
        self.assertIn(".then(yes => yes && nrgUse(all, true))", sheet)
        for words in ("'Keep your energy on '", "yes: 'Keep mine'", "'Undo puts The Crate\\'s back.'",
                      "(n || '–') + ' → ' + (k || nrgN(c))", "onclick: keepAll"):  # (Keep mine for all: its confirm)
            self.assertIn(words, sheet)
        self.assertEqual(sheet.count("nrgKeep(all, true)"), 1)
        self.assertIn(".then(yes => yes && nrgKeep(all, true))", sheet)
        use = page[page.index("async function nrgUse("):page.index("\n}\n", page.index("async function nrgUse("))]
        self.assertIn("link('Undo', () => nrgUndo(pairs))", use)  # (the ✓ carries Undo for those very ones)
        keep = page[page.index("async function nrgKeep("):page.index("\n}\n", page.index("async function nrgKeep("))]
        self.assertIn("link('Undo', () => post('/api/dj/energy-old', { unkeep: pairs })", keep)
        self.assertIn('<dialog id="nrgList" class="sheet" aria-labelledby="nrgHead">', page)
        self.assertIn('<h2 id="nrgHead">Energy in your decks</h2>', page)
        self.assertIn("$('nrgClose').onclick = () => $('nrgList').close();", page)

    def test_keep_use_and_undo_only_what_the_page_showed(self):
        import app
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        changed = "That list changed: look again."
        with mock.patch.object(app, "DIR", d), mock.patch.object(app, "dj_change") as ch:
            self.assertEqual(app.dj_post("/api/dj/energy-old", {"use": [["a.mp3", "Energy 6"]]}), changed)
            energy._write(d, energy.OLD, {"stuck": {"engine@x": {"a.mp3": "Energy 6"},
                                                    "rekordbox@1": {"a.mp3": "Energy 6", "b.mp3": "Energy 9"}}})
            for body in ({"n": 1}, {"use": True}, {"use": [["a.mp3", 6]]}, {"use": [["a.mp3", "Energy 7"]]},
                         {"use": [["a.mp3", "Energy 6"]], "all": True}, {"keep": []}):  # (for all: the whole list)
                self.assertEqual(app.dj_post("/api/dj/energy-old", body), changed)
            self.assertEqual(app.dj_post("/api/dj/energy-old", {"undo": True}), "Nothing to put back.")
            ch.assert_not_called()
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"use": [["a.mp3", "Energy 6"]]}))  # (two libraries)
            ch.assert_called_once_with("energy", 0)
            self.assertEqual(energy._olds(d)["fix"], {"engine@x": {"a.mp3": "Energy 6"},
                                                      "rekordbox@1": {"a.mp3": "Energy 6"}})
            self.assertEqual(energy.asked(d), {"n": 1, "rows": [["b.mp3", "Energy 9", 0, 9]], "gave": 1})
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"keep": [["b.mp3", "Energy 9"]], "all": True}))
            self.assertEqual((energy.picks(d), energy.asked(d)["n"]), ({"b.mp3": 9}, 0))
            for body in ({"unkeep": True}, {"unkeep": [["a.mp3", "Energy 6"]]}, {"unkeep": [["b.mp3", 9]]}):
                self.assertEqual(app.dj_post("/api/dj/energy-old", body), "Nothing to put back.")
            ch.reset_mock()
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"unkeep": [["b.mp3", "Energy 9"]]}))  # its Undo
            ch.assert_called_once_with("energy", 0)
            self.assertEqual((energy.picks(d), energy.asked(d)["n"]), ({}, 1))
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"keep": [["b.mp3", "Energy 9"]], "all": True}))
            self.assertEqual(app.dj_post("/api/dj/energy-old", {"undo": [["b.mp3", "Energy 9"]]}),
                             "Nothing to put back.")  # (not one it replaced)
            self.assertEqual(app.dj_post("/api/dj/energy-old", {"undo": "yes"}), "Nothing to put back.")
            ch.reset_mock()
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"undo": True}))  # Undo
            ch.assert_called_once_with("energy", 0)
            self.assertEqual(energy.asked(d), {"n": 1, "rows": [["a.mp3", "Energy 6", 0, 6]], "gave": 0})
            self.assertEqual(energy._olds(d)["fix"], {})
            self.assertIsNone(app.dj_post("/api/dj/energy-old", {"hide": True}))

    def test_its_notes_never_go_in_git(self):  # (the app folder is the git checkout: an update must not trip on them)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".gitignore"), encoding="utf-8") as f:
            ignored = f.read().split("\n")
        for name in (energy.NOTE, energy.MINE, energy.TYPED, energy.WROTE, energy.OLD, energy.PROGRESS, energy.LOCK):
            self.assertIn(name, ignored)
            self.assertIn(name + (".tmp" if name != energy.LOCK else ""), ignored)
        for name in (energy.MINE, energy.WROTE, energy.OLD):  # (pick(), mark() and Look.keep() lock them while they write)
            self.assertIn(name + ".lock", ignored)


if __name__ == "__main__":
    unittest.main()
