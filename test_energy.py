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
        self.assertEqual(energy.row(s, "Energy 9", lost, ours), (None, 9))  # never its own: his
        self.assertEqual(energy.row(s, "NA - Energy 7", lost, ours), (None, 7))
        self.assertEqual(energy.row(s, "\U0001f525\U0001f525", lost, ours), (None, 0))
        self.assertEqual(energy.row(s, "", lost, ours), ("Energy 8", 0))
        self.assertEqual(energy.row(dict(s, comment="from the file"), "", lost, ours), (None, 0))
        self.assertEqual(energy.row({"rel": "z.mp3"}, "Energy 6", lost, ours), (None, 0))  # not rated yet: waits
        self.assertEqual(energy.row({"rel": "new.mp3"}, "Energy 6", lost, ours), (None, 6))  # rated (couldn't be)
        mine = dict(s, energy_tag="Energy 9", energy_yours=True)
        self.assertEqual(energy.row(mine, "Energy 6", said, ours), ("Energy 9", 0))  # your pick follows over its own
        self.assertEqual(energy.row(mine, "Energy 6", lost, ours), (None, 0))  # (can't tell: left)
        self.assertEqual(energy.row(mine, "Energy 7", said, ours), (None, 0))  # (yours: left, your pick stays)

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
            self.assertEqual(app.keep_open("", None, {}, False), "Rating your songs' energy · 40 of 1,179 · keep your Mac on")
        with mock.patch.object(energy, "status", lambda d: [40, 1179, "rekordbox"]):
            self.assertEqual(app.keep_open("", None, {}, False),
                             "Energy: paused while rekordbox is open · 40 of 1,179 · keep your Mac on")

    def test_the_page_says_keep_your_mac_on_and_paused(self):  # (one term, as keep_open says it: the job runs on its own)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8") as f:
            line = next(x for x in f if "if (f.energy) d.append" in x)
        self.assertIn("Keep your Mac on", line)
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

    def test_its_notes_never_go_in_git(self):  # (the app folder is the git checkout: an update must not trip on them)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".gitignore"), encoding="utf-8") as f:
            ignored = f.read().split("\n")
        for name in (energy.NOTE, energy.MINE, energy.WROTE, energy.PROGRESS, energy.LOCK):
            self.assertIn(name, ignored)
            self.assertIn(name + (".tmp" if name != energy.LOCK else ""), ignored)
        for name in (energy.MINE, energy.WROTE):  # (pick() and mark() lock them while they write)
            self.assertIn(name + ".lock", ignored)


if __name__ == "__main__":
    unittest.main()
