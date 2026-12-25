"""Checks for the other way a missed track is searched on Soulseek (soulseek.also, prepare, record):

    python3 -m unittest test_also

Temp folders stand in; the file check (soulseek.judge) and the tag reader (soulseek.inside) are replaced, so no
sound is decoded, nothing of yours is read or written and the real Trash is never touched."""
import csv, os, re, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

import searchname, soulseek

LINK = "https://soundcloud.com/levity/toxic"


# Real titles from the to-get list and Liked Songs, and the ways each is also searched, best first
TABLE = [
    (("COSTA", "You Got Me (Feat. Fortune Favor)"), [("COSTA, Fortune Favor", "You Got Me"), ("COSTA", "You Got Me")]),
    (("COSTA", "COSTA - You Got Me (feat. Fortune Favor)"),
     [("COSTA, Fortune Favor", "You Got Me"), ("COSTA", "You Got Me")]),
    (("COSTA", "You Got Me ft. Fortune Favor"), [("COSTA, Fortune Favor", "You Got Me"), ("COSTA", "You Got Me")]),
    (("Britney Spears", "Toxic (Levity Pre-release Remix)"), [("Levity", "Toxic")]),
    (("Wiz Khalifa x Juicy J", "Erryday (TAPE P FLIP)"),
     [("TAPE P", "Erryday"), ("Wiz Khalifa", "Erryday (TAPE P FLIP)")]),
    (("BONES", "HDMI (Smoked Out By SativaMane)"), [("SativaMane", "HDMI")]),
    (("Of The Tree’s", "Codeine Dreaming x Spanish Moss overeazy flip"),
     [("overeazy", "Codeine Dreaming x Spanish Moss"), ("Of The Tree's", "Codeine Dreaming x Spanish Moss overeazy flip")]),
    (("HerShe", "SWANGIN' (JADŪ282)"), [("HerShe", "SWANGIN'")]),
    (("Wiz Khalifa", "So High Feat. Ghost Loft (SPOONE x PAPAJAY Flip)"),
     [("SPOONE", "So High"), ("Wiz Khalifa, Ghost Loft", "So High (SPOONE x PAPAJAY Flip)"),
      ("Wiz Khalifa", "So High (SPOONE x PAPAJAY Flip)")]),
    (("Flume", "Say It ft. Tove Lo (RAVENSCOON FLIP)"),
     [("RAVENSCOON", "Say It"), ("Flume, Tove Lo", "Say It (RAVENSCOON FLIP)"), ("Flume", "Say It (RAVENSCOON FLIP)")]),
    (("Flight Facilities", "Crave You (Adventure Club Remix) [DENNETT Edit]"), [("DENNETT", "Crave You")]),
    (("ABBA", "Gimmie x3 (Jkyl & Hyde Redo)"), [("Jkyl & Hyde", "Gimmie x3")]),
    (("Knock2", "Rock Ur World (DENNETT Re - Colour)[Remix]"), [("DENNETT", "Rock Ur World")]),
    (("DENNETT", "BBL Drizzy (DENNETT RE-COLOUR) [Remix]"), [("DENNETT", "BBL Drizzy")]),
    (("PUGZ", "mamacita (GRiZ Unreleased ID)"), [("PUGZ", "mamacita")]),  # GRiZ played it; the song is PUGZ's
    (("GRiZ & Big Gigantic", "Infinite x The Little Things (JVNGLE JIM MASHVP)"),
     [("JVNGLE JIM", "Infinite x The Little Things"), ("GRiZ", "Infinite x The Little Things (JVNGLE JIM MASHVP)")]),
    (("Owl City", "Fireflies (BassWar & CaoX x Averro Hardstyle Bootleg)"), [("BassWar & CaoX", "Fireflies")]),
    (("2 Chainz", "Birthday Song - BIG FLORIDA REMIX (FESTIVAL WEAPON)"),
     [("BIG FLORIDA", "Birthday Song"), ("2 Chainz", "Birthday Song - BIG FLORIDA REMIX")]),
    (("xylo", "Yeah! (full remix) hairitage edit"), [("hairitage", "Yeah!")]),
    (("LIU KANG, NJOY", "World Ender"), [("LIU KANG", "World Ender")]),
    (("Destinys Child, Beyoncé", "Jumpin Jumpin (LYNY Remix)"),
     [("LYNY", "Jumpin Jumpin"), ("Destinys Child", "Jumpin Jumpin (LYNY Remix)")]),
    (("Kill The Noise", "KILLTHENOISE AND HAIRITAGE RUNNING_AWAY"),
     [("Kill The Noise", "KILLTHENOISE AND HAIRITAGE RUNNING AWAY")]),
    (("✦ Somebody ✦", "Song [FREE DL] (prod. by Other)"), [("Somebody", "Song")]),
    (("Hostage Situation", "Rodgy Dodgy"), []),
    (("Eurythmics", "Sweet Dreams (Are Made of This)"), []),
]


class Also(unittest.TestCase):
    def test_every_naming_case(self):
        for (artist, title), want in TABLE:
            self.assertEqual(soulseek.also(artist, title), want, title)

    def test_a_version_is_never_searched_as_the_original_alone(self):
        # dropping "(X Flip)" while keeping the original artist would find the original song: only the maker's
        # name stands with the bare title, and record() then needs that maker named on the file
        for (artist, title), _ in TABLE:
            who = soulseek.maker(title)[0]
            for a, t in soulseek.also(artist, title):
                if who and t == soulseek.maker(title)[1]:
                    self.assertTrue(soulseek.words(who) & soulseek.words(a), (title, a, t))


class Searched(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.music = os.path.join(self.d, "music")
        self.bin = os.path.join(self.d, "bin")
        os.makedirs(self.music)
        os.makedirs(self.bin)
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"Levity - Britney Spears - Toxic (Levity Remix)\t{LINK}\t\t204\n"
                    "Someone - Plain Song\thttps://soundcloud.com/someone/plain\t\t200\n")
        moved = lambda d, p, word="thrown back": shutil.move(p, os.path.join(self.bin, os.path.basename(p)))
        self.patches = [mock.patch.object(soulseek, "trash", side_effect=moved),
                        mock.patch.object(soulseek, "check_all"), mock.patch.object(soulseek, "strays"),
                        mock.patch.object(soulseek, "suspects", return_value={})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.d)

    def searched(self):
        with open(os.path.join(self.d, "soulseek.csv"), newline="") as f:
            return [(r["Artist"], r["Title"]) for r in csv.DictReader(f)]

    def test_a_new_track_is_searched_its_own_way_only(self):
        soulseek.prepare(self.d, self.music)
        self.assertEqual(self.searched(), [("Britney Spears", "Toxic (Levity Remix)"), ("Someone", "Plain Song")])

    def missed(self, link, q, n, at=None):
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{link}\t{q}\t{n}\t{int(at or time.time())}\n")

    def test_a_missed_track_is_searched_the_other_way_at_once_then_waits(self):
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)  # missed a minute ago: waiting its days
        soulseek.prepare(self.d, self.music)
        self.assertEqual(self.searched()[:2], [("Britney Spears", "Toxic (Levity Remix)"), ("Levity", "Toxic")])
        soulseek.prepare(self.d, self.music)  # the MP3 pass of the same sync searches it that way too
        self.assertIn(("Levity", "Toxic"), self.searched())
        self.missed(LINK, q, 8, time.time() + 1)  # both passes missed it (missed()): back to waiting its days
        soulseek.prepare(self.d, self.music)
        self.assertNotIn(("Levity", "Toxic"), self.searched())
        self.assertNotIn(("Britney Spears", "Toxic (Levity Remix)"), self.searched())

    def ended(self, *names, said="No search results"):
        """The pass going now has finished these searches."""
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.writelines(f"[001] SongJob: failed [{said}]: {n}\n" for n in names)

    def said(self, *names, over=False):
        """sockseek came to these searches (over: soulseek.sh's line after the turn too)."""
        with open(os.path.join(self.d, "soulseek-pass.log"), "a") as f:
            f.writelines(f"[001] SongJob: searching: {n}\n" for n in names)
            f.write((soulseek.TURN_OVER + "\n") if over else "")

    def turn(self, n):
        count = soulseek.turn(self.d, self.music, n)
        with open(os.path.join(self.d, soulseek.TURN), newline="") as f:
            rows = [(r["Artist"], r["Title"]) for r in csv.DictReader(f)]
        self.assertEqual(count, len(rows))
        with open(os.path.join(self.d, soulseek.STARTED), "a", newline="") as f:  # (as soulseek.sh does before it searches)
            csv.writer(f).writerows(rows)
        return rows

    def others(self):
        """Every other way tried, one turn after another, as soulseek.sh goes on until none is left."""
        out = []
        while rows := self.turn(2):
            out += rows
        return out

    def test_other_spellings_wait_for_the_second_turn_and_only_for_songs_still_missing(self):
        """Every spelling at once fetched one song four times and brought three wrong ones (Dec 24)."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.assertEqual(self.turn(1), [("Britney Spears", "Toxic (Levity Remix)"), ("Someone", "Plain Song")])
        self.ended(q, "Someone - Plain Song")
        second = self.others()
        self.assertEqual(self.turn(3), [])
        self.assertIn(("Levity", "Toxic"), second)
        self.assertEqual(sorted(self.turn(1) + second), sorted(self.searched()))
        p = os.path.join(self.music, "Toxic.flac")
        with open(p, "wb") as f:
            f.write(b"x")
        soulseek.save_got(self.d, [[LINK, "Levity - Britney Spears - Toxic (Levity Remix)", p]])
        open(os.path.join(self.d, soulseek.STARTED), "w").close()
        self.assertEqual(self.turn(2), [])  # got in the first turn: never searched again under another spelling

    def test_other_spellings_go_one_at_a_time_until_one_brings_the_song(self):
        """All of them went out in the second turn, so the rest were still fetched after the first had the song."""
        name = "Flume - Say It ft. Tove Lo (RAVENSCOON FLIP)"
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"{name}\t{LINK}\t\t204\n")
        self.missed(LINK, name, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        own = self.turn(1)
        ways = [w for w in self.searched() if w not in own]
        self.assertGreater(len(ways), 2)
        self.ended(*(soulseek.query(*w) for w in own))
        self.assertEqual(self.turn(2), ways[:1])
        self.assertEqual(self.turn(2), ways[1:2])  # (whatever became of the first: never the same way twice in a pass)
        soulseek.save_got(self.d, [[LINK, name, os.path.join(self.d, "to-buy.tsv")]])
        self.assertEqual(self.turn(2), [])

    def test_a_long_list_finishes_some_songs_before_it_starts_the_rest(self):
        """Every song's first other way came before any song's second: the time was up with no song done, each sync."""
        rows, names = [], ["Tove Lo", "Dua Lipa", "Kesha", "Rihanna"]
        for i, who in enumerate(names):
            link, name = f"https://soundcloud.com/a/{i}", f"Flume - Say It ft. {who} (RAVENSCOON FLIP)"
            rows.append(f"{name}\t{link}\t\t204\n")
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.writelines(rows)
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH)
            f.writelines(f"{r.split(chr(9))[1]}\t{r.split(chr(9))[0]}\t7\t{int(time.time() - 60)}\n" for r in rows)
        soulseek.prepare(self.d, self.music)
        self.ended(*(soulseek.query(*w) for w in self.turn(1)))
        whose = {(a, t): (link, own) for link, a, t, own in (
            line.rstrip("\n").split("\t") for line in open(os.path.join(self.d, soulseek.SEARCHED)))}
        ways = [link for link, own in whose.values() if own == "0"]
        with mock.patch.object(soulseek, "BATCH", 2):
            rounds = []
            while took := self.turn(2):
                rounds.append([whose[w][0][-1] for w in took])
        self.assertTrue(all(len(r) <= 2 for r in rounds), rounds)
        self.assertEqual(sum(map(len, rounds)), len(ways))  # (every way still comes)
        flat = "".join(sum(rounds, []))
        self.assertLess(flat.rindex("0"), flat.index("3"))  # the first song is done with before the last begins

    def test_a_song_that_waits_never_holds_back_one_with_the_same_printed_name(self):
        name = "Foo - Bar - Song"
        rows = [("https://soundcloud.com/a/one", name, "Foo", "Bar - Song", 200),
                ("https://soundcloud.com/a/two", name, "Foo - Bar", "Song", 200)]
        self.missed(rows[0][0], name, 7, time.time() - 60)
        with mock.patch.object(soulseek, "to_get", return_value=rows), mock.patch.object(soulseek, "also", return_value=[]):
            soulseek.prepare(self.d, self.music)
        self.assertEqual(self.searched(), [("Foo - Bar", "Song")])

    def by_name(self, **missed):
        """Two songs, each with the other's name as its only other way; missed: one=, two= seconds ago."""
        one, two = "https://soundcloud.com/a/one", "https://soundcloud.com/a/two"
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH)
            for link, q in ((one, "Ada - Tune"), (two, "Tune - Ada")):
                f.write(f"{link}\t{q}\t7\t{int(time.time() - missed[link[-3:]])}\n")
        rows = [(one, "Ada - Tune", "Ada", "Tune", 200), (two, "Tune - Ada", "Tune", "Ada", 200)]
        with mock.patch.object(soulseek, "to_get", return_value=rows), \
                mock.patch.object(soulseek, "also", side_effect=lambda artist, title: [(title, artist)]):
            soulseek.prepare(self.d, self.music)
        return [(r[0][-3:], soulseek.query(*r[1:3])) for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)]

    def test_a_song_left_out_never_takes_a_way_from_another(self):
        """Every song's own name was kept for it, one that isn't searched this time too: nobody searched it then."""
        old, both = 90 * 86400, [("one", "Ada - Tune"), ("one", "Tune - Ada")]
        two = "https://soundcloud.com/a/two"
        with self.subTest("not asked for"), mock.patch.object(searchname, "only", return_value={two[:-3] + "one"}):
            self.assertEqual(self.by_name(one=old, two=old), both)
        with self.subTest("its files thrown back"), \
                mock.patch.object(soulseek, "strikes", return_value={two: (9, time.time(), "", "")}):
            self.assertEqual(self.by_name(one=old, two=old), both)
        with open(os.path.join(self.d, soulseek.ALSO), "w") as f:  # (nothing new to try for it)
            f.write(f"{two}\tAda\tTune\t1000\n")
        with self.subTest("missed a minute ago"):
            self.assertEqual(self.by_name(one=old, two=60), both)
        with self.subTest("searched too"):  # its own name is its own
            self.assertEqual(self.by_name(one=old, two=old), [("one", "Ada - Tune"), ("two", "Tune - Ada")])

    def test_two_waiting_songs_with_each_others_name_are_searched_once_each(self):
        self.assertEqual(self.by_name(one=60, two=60), [("one", "Ada - Tune"), ("one", "Tune - Ada")])
        self.assertEqual(self.by_name(one=-1, two=60), [("two", "Tune - Ada"), ("two", "Ada - Tune")])
        self.assertEqual(self.by_name(one=-1, two=-1), [])
        self.by_name(one=-1, two=90 * 86400)  # one's way is the other's own name this time: still a way it had
        self.assertEqual(self.by_name(one=-1, two=-1), [])

    def test_an_old_file_under_a_spelling_never_searched_is_not_taken(self):
        """One left by an earlier run was taken in as the next pass began, and the song was never looked for there."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.turn(1)
        self.index((os.path.join(self.music, "Levity - Toxic.flac"), "Levity", "Toxic"), searched=False)
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=("", "Levity", "Toxic")):
            soulseek.prepare(self.d, self.music)  # the MP3 pass
            self.assertNotIn(LINK, {g[0] for g in soulseek.load_got(self.d)})
            self.assertIn(("Britney Spears", "Toxic (Levity Remix)"), self.searched())
            self.assertEqual(soulseek.started(self.d), set())  # (nothing of this pass is searched yet)
            self.turn(1)
            self.ended(q, "Someone - Plain Song")
            self.assertIn(("Levity", "Toxic"), self.others())
            self.said("Levity - Toxic")
            soulseek.prepare(self.d, self.music)  # now it was searched: a file its own turn never took in still counts
        self.assertIn(LINK, {g[0] for g in soulseek.load_got(self.d)})

    def test_two_searches_that_print_the_same_name_are_one(self):
        """sockseek's log says only "Foo - Bar - Song": one that finished counted for a song never searched."""
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write("Foo - Bar - Song\thttps://soundcloud.com/a/one\t\t200\nFoo - Bar - Song\thttps://soundcloud.com/a/two\t\t200\n")
        pairs = {"https://soundcloud.com/a/one": ("Foo", "Bar - Song"), "https://soundcloud.com/a/two": ("Foo - Bar", "Song")}
        rows = [(link, "Foo - Bar - Song", *pairs[link], 200) for link in pairs]
        with mock.patch.object(soulseek, "to_get", return_value=rows):
            soulseek.prepare(self.d, self.music)
        names = [soulseek.query(*w) for w in self.searched()]
        self.assertEqual(len(names), len({n.lower() for n in names}))

    def test_a_pass_stopped_before_its_second_turn_is_no_miss(self):
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 1, 1000)
        soulseek.prepare(self.d, self.music)
        self.ended(q)
        ways = [soulseek.query(*w) for w in self.others()]
        def log(*names):
            for name in ("soulseek-run.log", "soulseek-pass.log"):
                with open(os.path.join(self.d, name), "w") as f:
                    f.writelines(f"[001] SongJob: failed [No search results]: {n}\n" for n in names)
            soulseek.missed(self.d, self.music, "soulseek-pass.log")
            return soulseek.load_missed(self.d)[LINK]
        self.assertEqual(log(q)[1:], (1, 1000))  # only its own spelling was reached: as it was, searched next sync
        self.assertEqual(log(q, *ways)[1], 2)
        # one the time ran out on never finished: it says nothing, so the wait it had stays
        self.missed(LINK, q, 5, 1000)
        for name in ("soulseek-run.log", "soulseek-pass.log"):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(f"[001] SongJob: failed [Cancelled]: {q}\n")
        soulseek.missed(self.d, self.music, "soulseek-pass.log")
        self.assertEqual(soulseek.load_missed(self.d)[LINK][1:], (5, 1000))

    def test_a_song_there_whose_other_ways_had_no_turn_is_searched_them_next(self):
        """The time was up after its own search ("All downloads failed"): its miss was forgotten, so its other
        spellings were never searched again."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, 1000)
        soulseek.prepare(self.d, self.music)
        self.assertIn(("Levity", "Toxic"), self.searched())
        self.ended(q, said="All downloads failed")
        shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
        soulseek.missed(self.d, self.music, "soulseek-pass.log")
        self.assertLess(soulseek.next_look(soulseek.load_missed(self.d)[LINK]), time.time())  # (no wait)
        self.assertNotIn("looks again on", soulseek.progress(self.d, False)[LINK][1])
        soulseek.prepare(self.d, self.music)
        self.assertIn(("Levity", "Toxic"), self.searched())
        # every way tried, and still only there: no miss left, its own name every sync
        ways = [soulseek.query(*w) for w in self.others()]
        self.ended(q, *ways, said="All downloads failed")
        shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
        soulseek.missed(self.d, self.music, "soulseek-pass.log")
        self.assertNotIn(LINK, soulseek.load_missed(self.d))

    def test_each_pass_is_read_with_its_own_searches(self):
        """Two songs whose names print the same: the first got its file in the lossless pass, so the MP3 pass
        searched the second under that name, and the first pass's result was put down to it."""
        one, two = "https://soundcloud.com/x/one", "https://soundcloud.com/x/two"
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"Foo - Bar - Song\t{two}\t\t200\n")
        with open(os.path.join(self.d, "soulseek-lossless.tsv"), "w") as f:
            f.write(f"{one}\tFoo\tBar - Song\t1\n")
        with open(os.path.join(self.d, soulseek.SEARCHED), "w") as f:
            f.write(f"{two}\tFoo\tBar - Song\t1\n")
        first = "[001] SongJob: failed [No search results]: Foo - Bar - Song\n"
        for name, text in (("soulseek-lossless.log", first), ("soulseek-pass.log", first), ("soulseek-run.log", first * 2)):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(text)
        self.assertEqual(set(soulseek.outcomes(self.d, "soulseek-lossless.log")), {one})
        self.assertEqual(set(soulseek.outcomes(self.d, "soulseek-pass.log")), {two})
        soulseek.missed(self.d, self.music, "soulseek-lossless.log", "soulseek-pass.log")
        self.assertNotIn(two, soulseek.load_missed(self.d))  # (only one of the two passes searched it)

    def test_what_a_stopped_run_had_reached_still_counts_after_its_log_is_cleared(self):
        """The Mac went off right after a song came in: the next Search now clears the log before it is read."""
        with open(os.path.join(self.d, soulseek.SEARCHED), "w") as f:
            f.write("https://soundcloud.com/someone/plain\tSomeone\tPlain Song\t1\n")
        with open(os.path.join(self.d, soulseek.STARTED), "w") as f:
            f.write("Someone,Plain Song\n")
        line = "[001] SongJob: succeeded: Someone - Plain Song\n"
        with open(os.path.join(self.d, soulseek.BEFORE), "w") as f:
            f.write(line)
        open(os.path.join(self.d, "soulseek-pass.log"), "w").close()
        self.assertEqual(soulseek.reached(self.d), {("Someone", "Plain Song")})
        with open(os.path.join(self.d, soulseek.TURN), "w") as f:
            f.write("Artist,Title\nSomeone,Plain Song\n")
        self.assertEqual(soulseek.reached(self.d, True), set())  # (a turn's own lines only)
        soulseek.prepare(self.d, self.music)
        self.assertFalse(os.path.exists(os.path.join(self.d, soulseek.BEFORE)))  # (read once, never the next run's)

    def test_a_search_whose_name_begins_anothers_never_takes_its_result(self):
        self.assertEqual(soulseek.which({"A - Song": 1, "A - Song: Remix": 2}, "A - Song: Remix"), "A - Song: Remix")
        self.assertEqual(soulseek.which({"A - Song": 1, "A - Song: Remix": 2}, "A - Song: Remix: joe\\x.mp3"),
                         "A - Song: Remix")
        self.assertEqual(soulseek.which({"A - Song: Remix": 2, "A - Song": 1}, "A - Song: joe\\x.mp3"), "A - Song")
        self.assertIsNone(soulseek.which({"A - Song": 1}, "A - Songs"))

    def test_a_song_with_a_second_turn_to_come_still_shows_as_waiting(self):
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.ended(q)
        ways = [soulseek.query(*w) for w in self.others()]
        def shown(*names):
            with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
                f.writelines(f"[001] SongJob: failed [No search results]: {n}\n" for n in names)
            return soulseek.progress(self.d, True)[LINK][0]
        going = os.path.join(self.d, searchname.PASS)
        open(going, "w").close()
        self.assertEqual(shown(q), "queued")
        self.assertEqual(shown(q, *ways), "missing")
        os.remove(going)  # the passes are over, the sync goes on to the cues and the USB: nothing is searched any more
        self.assertEqual(shown(q), "missing")
        open(going, "w").close()
        # its first file was thrown back, and its other spellings are still to come: waiting, not missing
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.write(f"[001] SongJob: succeeded: {q}\n")
        self.assertEqual(soulseek.progress(self.d, True)[LINK][0], "queued")

    def test_a_search_its_turn_ran_out_on_shows_as_waiting(self):
        """It read "Downloading" (or "Not found") while the other songs' turn went on, though its own was still to come."""
        q, other = "Britney Spears - Toxic (Levity Remix)", "Someone - Plain Song"
        soulseek.prepare(self.d, self.music)
        open(os.path.join(self.d, searchname.PASS), "w").close()
        def shown(*lines):
            with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
                f.writelines(line + "\n" for line in lines)
            return soulseek.progress(self.d, True)[LINK][0]
        going, cut = f"[1] SongJob: downloading: {q}: joe\\x.mp3", f"[1] SongJob: failed [Cancelled]: {q}"
        self.assertEqual(shown(going), "downloading")
        for lines in ((going,), (going, cut), (f"[1] SongJob: searching: {q}",)):
            self.assertEqual(shown(*lines, soulseek.TURN_OVER, f"[1] SongJob: searching: {other}"), "queued")
        self.assertEqual(shown(going, soulseek.TURN_OVER, going), "downloading")  # its last turn has come
        os.remove(os.path.join(self.d, searchname.PASS))  # cut off by the last turn: this sync searches no more
        self.assertEqual(shown(going, soulseek.TURN_OVER), "missing")
        open(os.path.join(self.d, searchname.PASS), "w").close()
        self.assertEqual(shown(f"[1] SongJob: failed [No search results]: {q}", soulseek.TURN_OVER), "missing")

    def test_only_songs_whose_own_search_finished_go_on_to_other_spellings(self):
        """One whose own name was never searched got a looser file under another spelling, and was then done with."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        ways = [w for w in self.searched() if w not in self.turn(1)]
        self.assertTrue(ways)
        own, other = ("Britney Spears", "Toxic (Levity Remix)"), ("Someone", "Plain Song")
        for said, want in (("", []), (f"[1] SongJob: searching: {q}\n", []),
                           (f"[1] SongJob: failed [Cancelled]: {q}\n", []),
                           (f"[1] SongJob: failed [No search results]: {q}\n", ways[:1])):
            with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
                f.write(said)
            self.assertEqual((said, self.turn(2)), (said, want))
            # the ones it never came to the end of are searched under their own name with the time that is left
            self.assertEqual((said, self.turn(3)), (said, [other] if want else [own, other]))

    def test_a_turn_only_takes_in_what_it_searched(self):
        """A file an earlier run left under another spelling was taken for the song before that spelling's turn."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.index((os.path.join(self.music, "Levity - Toxic.flac"), "Levity", "Toxic"), searched=False)
        self.ended(q)
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=("", "Levity", "Toxic")):
            self.turn(1)
            soulseek.record(self.d, self.music, True)
            self.assertNotIn(LINK, {g[0] for g in soulseek.load_got(self.d)})
            while ("Levity", "Toxic") not in self.turn(2):
                pass
            self.said("Someone - Else", over=True)
            soulseek.record(self.d, self.music, True)  # (the time was up before sockseek came to it)
            self.assertNotIn(LINK, {g[0] for g in soulseek.load_got(self.d)})
            self.said("Levity - Toxic", over=True)
            self.said("Someone - Else", over=True)
            soulseek.record(self.d, self.music, True)  # (searched in an earlier turn, not in this one)
            self.assertNotIn(LINK, {g[0] for g in soulseek.load_got(self.d)})
            self.said("Levity - Toxic", over=True)
            soulseek.record(self.d, self.music, True)
        self.assertIn(LINK, {g[0] for g in soulseek.load_got(self.d)})

    def test_a_search_cancelled_before_it_began_is_no_search(self):
        """The time was up before sockseek came to it: its "Cancelled" line alone let an older file under that spelling
        be taken for the song."""
        q = "Britney Spears - Toxic (Levity Remix)"
        self.missed(LINK, q, 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.index((os.path.join(self.music, "Levity - Toxic.flac"), "Levity", "Toxic"), searched=False)
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=("", "Levity", "Toxic")):
            self.turn(1)
            self.ended(q)
            while ("Levity", "Toxic") not in self.turn(2):
                pass
            self.ended("Levity - Toxic", said="Cancelled")
            soulseek.record(self.d, self.music, True)
            self.assertNotIn(LINK, {g[0] for g in soulseek.load_got(self.d)})
            self.said("Levity - Toxic")  # (one that did begin counts, cancelled later or not)
            with open(os.path.join(self.d, "soulseek-pass.log"), "a") as f:
                f.write("[001] SongJob: failed [Cancelled]: Levity - Toxic\n")
            soulseek.record(self.d, self.music, True)
        self.assertIn(LINK, {g[0] for g in soulseek.load_got(self.d)})

    def test_songs_searched_every_way_go_after_the_ones_the_time_was_up_for(self):
        """The first few on the list, there but never downloaded, used up every sync's time and the rest never had a turn."""
        songs = [("https://soundcloud.com/x/%d" % i, "Artist %d" % i, "Song %d" % i) for i in range(4)]
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.writelines(f"{a} - {t}\t{link}\t\t204\n" for link, a, t in songs)
        def sync(tried):
            soulseek.prepare(self.d, self.music)
            order = [a for a, _ in self.searched()]
            self.ended(*(f"{a} - {t}" for _, a, t in songs if a in tried), said="All downloads failed")
            shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
            soulseek.missed(self.d, self.music, "soulseek-pass.log")
            return order
        self.assertEqual(sync(["Artist 0", "Artist 1"]), ["Artist 0", "Artist 1", "Artist 2", "Artist 3"])
        self.assertEqual(sync(["Artist 2"]), ["Artist 2", "Artist 3", "Artist 0", "Artist 1"])
        self.assertEqual(sync([])[0], "Artist 3")

    def test_a_song_searched_every_way_only_goes_after_its_own_kind(self):
        """The playlist's songs already searched went behind every Liked Song still to try: those only have the time
        left over, and the better copies come after them."""
        import json, liked
        spotify = "https://open.spotify.com/track/"
        with open(os.path.join(self.d, liked.FILE), "w") as f:
            json.dump({"ids": ["p0", "l0", "l1"]}, f)  # (p0 is on the playlist too: it keeps its place there)
        with open(os.path.join(self.d, ".spotify-cache.json"), "w") as f:
            json.dump({i: {"artist": i, "title": "Song", "secs": 200} for i in ("p0", "l0", "l1")}, f)
        with open(os.path.join(self.d, soulseek.BETTER), "w") as f:
            f.writelines(f"{b} - Song\tbetter:{b}\t\t200\t{b}\tSong\n" for b in ("b0", "b1"))
        def sync(*tried):
            with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:  # (written anew each sync, sync.sh)
                f.writelines(f"{p} - Song\t{spotify}{p}\t\t200\t{p}\tSong\n" for p in ("p0", "p1"))
            with mock.patch.object(liked, "read_all"), mock.patch.object(liked, "free_gb", return_value=500):
                liked.add(self.d, self.music, say=lambda m: None)
            soulseek.prepare(self.d, self.music)
            order = [a for a, _ in self.searched()]
            self.ended(*(f"{a} - Song" for a in tried), said="All downloads failed")
            shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
            soulseek.missed(self.d, self.music, "soulseek-pass.log")
            return order
        self.assertEqual(sync("p0", "l0", "b0"), ["p0", "p1", "l0", "l1", "b0", "b1"])
        self.assertEqual(sync(), ["p1", "p0", "l1", "l0", "b1", "b0"])

    def a_big_list(self, n):
        """n songs, all missed before. Returns their links."""
        links = [f"https://soundcloud.com/x/{i}" for i in range(n)]
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.writelines(f"Artist {i} - Song\t{link}\t\t204\n" for i, link in enumerate(links))
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH)
            f.writelines(f"{link}\tArtist {i} - Song\t7\t1000\n" for i, link in enumerate(links))
        return links

    def cost(self, work, *args):
        """The processor time it takes, whatever else the Mac is doing."""
        at = time.process_time()
        work(*args)
        return time.process_time() - at

    def test_each_spelling_is_looked_up_not_the_whole_list_gone_through(self):
        """Every spelling made a new set of all the names before it: a list ten times as long took a hundred times."""
        took = []
        ways = lambda artist, title: [(artist, f"{title} {w}") for w in range(6)]
        for n in (300, 3000):
            self.a_big_list(n)
            with mock.patch.object(soulseek, "also", side_effect=ways):
                took.append(self.cost(soulseek.prepare, self.d, self.music))
            self.assertEqual(len(self.searched()), 7 * n)
        self.assertLess(took[1], 30 * took[0])

    def test_a_song_done_with_is_taken_off_alone(self):
        """What was kept of every other song's ways was gone through for each song done with."""
        took = []
        for n in (300, 12000):
            links = self.a_big_list(n)
            with open(os.path.join(self.d, soulseek.PARTWAY), "w") as f:
                f.writelines(f"{link}\t{kind}\tway\t0\n" for link in links for kind in ("lossless", "mp3"))
            self.ended()
            shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
            with mock.patch.object(soulseek, "resting", return_value=True):
                took.append(self.cost(soulseek.missed, self.d, self.music, "soulseek-pass.log"))
            self.assertEqual(soulseek.partway(self.d), {})
        self.assertLess(took[1], 130 * took[0])

    def long_list(self, *names):
        """Songs that each have several other ways, none of them another's too, all missed before. Returns their links."""
        songs = {f"https://soundcloud.com/a/{i}": f"Flume - {title} ft. {who} (RAVENSCOON FLIP)"
                 for i, (who, title) in enumerate(zip(names, ("Say It", "Never Be Like You", "Holdin On")))}
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.writelines(f"{name}\t{link}\t\t204\n" for link, name in songs.items())
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH)
            f.writelines(f"{link}\t{name}\t7\t1000\n" for link, name in songs.items())
        return list(songs)

    def a_sync(self, rounds, said="No search results"):
        """One pass with time for this many rounds of other ways. Returns [(link, way)] it searched them in."""
        soulseek.prepare(self.d, self.music)
        whose = {(r[1], r[2]): r[0] for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)}
        names = [soulseek.query(*w) for w in self.turn(1)]
        self.ended(*names, said=said)
        took = []
        for _ in range(rounds):
            took += self.turn(2)
        self.ended(*names, *(soulseek.query(*w) for w in took), said=said)
        shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
        soulseek.missed(self.d, self.music, "soulseek-pass.log")
        return [(whose[w], w) for w in took]

    def test_a_sync_goes_on_where_the_time_was_up_for_the_last_one(self):
        """With time for two rounds a sync, the first songs were searched the same two ways each time, never their
        last ones, and the songs after them never had a turn."""
        links = self.long_list("Tove Lo", "Dua Lipa", "Kesha")
        soulseek.prepare(self.d, self.music)
        ways = [(r[0], (r[1], r[2])) for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4) if r[3] == "0"]
        self.assertGreater(len([w for w in ways if w[0] == links[0]]), 2)
        took, syncs = [], 0
        with mock.patch.object(soulseek, "BATCH", 1):
            while len(took) < len(ways) and syncs < len(ways):
                took += self.a_sync(2)
                syncs += 1
        self.assertEqual(sorted(took), sorted(ways))  # each way once, none twice
        self.assertEqual(set(soulseek.load_missed(self.d)), set(links))
        self.assertTrue(all(n == 8 for _, n, _ in soulseek.load_missed(self.d).values()))  # (searched every way: missed)
        self.assertEqual(soulseek.partway(self.d), {})  # done with: the next time, every way again

    def test_a_song_found_in_an_earlier_part_is_no_miss(self):
        """Somebody had it under a way the last sync searched: nothing under the rest doesn't make it "not there"."""
        self.long_list("Tove Lo")
        self.assertEqual(len(self.a_sync(1, said="All downloads failed")), 1)
        self.assertTrue(self.a_sync(20))
        self.assertNotIn("https://soundcloud.com/a/0", soulseek.load_missed(self.d))
        self.assertIn("https://soundcloud.com/a/0", soulseek.gone_through(self.d))

    def test_a_song_there_only_in_lossless_is_a_miss_once_only_mp3s_are_looked_for(self):
        """A Best sync stopped after somebody had it in lossless, then Fast was chosen: a whole MP3 search that found
        nothing still read as there."""
        link, = self.long_list("Tove Lo")
        with open(os.path.join(self.d, soulseek.PARTWAY), "w") as f:
            f.write(f"{link}\tlossless\tRAVENSCOON - Say It\t1\n")
        self.assertTrue(self.a_sync(20))
        self.assertEqual(soulseek.load_missed(self.d)[link][1], 8)
        self.assertNotIn(link, soulseek.gone_through(self.d))

    def a_best_sync(self, comes=()):
        """Both passes to their end, nothing there; these links get their file under their own name in the first one.
        Returns the other ways each pass searched."""
        took, run = [], ""
        for kind in ("lossless", "mp3"):
            with open(os.path.join(self.d, searchname.PASS), "w") as f:
                f.write(kind + "\n")
            soulseek.prepare(self.d, self.music)
            own = [soulseek.query(*w) for w in self.turn(1)]
            if kind == "lossless":
                soulseek.save_got(self.d, [[link, "x", os.path.join(self.d, "to-buy.tsv")] for link in comes])
            self.ended(*own)
            took.append(self.others())
            self.ended(*own, *(soulseek.query(*w) for w in took[-1]))
            with open(os.path.join(self.d, "soulseek-pass.log")) as f:
                run += f.read()
            with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
                f.write(run)
            if kind == "lossless":
                shutil.copy(os.path.join(self.d, "soulseek-run.log"), os.path.join(self.d, "soulseek-lossless.log"))
                shutil.copy(os.path.join(self.d, soulseek.SEARCHED), os.path.join(self.d, "soulseek-lossless.tsv"))
        soulseek.missed(self.d, self.music, "soulseek-lossless.log", "soulseek-pass.log")
        return took

    def test_a_way_two_songs_share_is_searched_in_both_passes_before_a_miss(self):
        """The title alone was the first song's in the lossless pass, and left out once that song had its file; the
        second had it in the MP3 pass only, and was counted as missed."""
        one, two = "https://soundcloud.com/a/one", "https://soundcloud.com/a/two"
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"Ada - Some Tune\t{one}\t\t200\nBea - Some Tune\t{two}\t\t200\n")
        with open(os.path.join(self.d, soulseek.NAMES), "w") as f:
            f.write(f"{one}\tAda\tSome Tune\t1\n{two}\tBea\tSome Tune\t1\n")
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{one}\tAda - Some Tune\t1\t1000\n{two}\tBea - Some Tune\t1\t1000\n")
        shared = ("", "Some Tune")
        lossless, mp3 = self.a_best_sync(comes=[one])
        self.assertNotIn(shared, lossless)
        self.assertIn(shared, mp3)
        self.assertEqual(soulseek.load_missed(self.d)[two][1:], (1, 1000))  # (as it was: due again next sync)
        self.assertEqual(self.a_best_sync(), [[shared], []])  # only what is left of it
        self.assertEqual(soulseek.load_missed(self.d)[two][1], 2)

    def crashed(self, shared, bea="No search results"):
        """A lossless pass that crashed once its first song's title alone brought `shared`, run again with that title
        the second song's and stopped before it came to it; then a whole MP3 pass. Returns the two links."""
        one, two = "https://soundcloud.com/a/one", "https://soundcloud.com/a/two"
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"Ada - Some Tune\t{one}\t\t200\nBea - Some Tune\t{two}\t\t200\n")
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{two}\tBea - Some Tune\t1\t1000\n")
        seconds = f"{two}\tBea\tSome Tune\t1\n{two}\t\tSome Tune\t0\n"
        ended = lambda **by: "".join(f"[001] SongJob: failed [{said}]: {name}\n" for name, said in (
            ("Ada - Some Tune", by.get("ada")), ("Bea - Some Tune", by.get("bea")), ("Some Tune", by.get("title"))) if said)
        said = lambda mine, text: "".join(f"(searched) {line}\n" for line in mine.splitlines()) + text
        none = "No search results"
        lossless = said(f"{one}\tAda\tSome Tune\t1\n{one}\t\tSome Tune\t0\n{two}\tBea\tSome Tune\t1\n",
                        ended(ada=none, bea=bea, title=shared) + "Out of memory.\n") + said(seconds, ended(bea=none))
        mp3 = said(seconds, ended(bea=none, title=none))
        for name, text in (("soulseek-lossless.tsv", seconds), (soulseek.SEARCHED, seconds), ("soulseek-pass.log", mp3),
                           ("soulseek-lossless.log", lossless), ("soulseek-run.log", lossless)):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(text)
        self.lossless_only = soulseek.progress(self.d, False)  # (the page, before the MP3 pass is over)
        with open(os.path.join(self.d, "soulseek-run.log"), "a") as f:
            f.write(mp3)
        soulseek.missed(self.d, self.music, "soulseek-lossless.log", "soulseek-pass.log")
        return one, two

    def test_a_pass_run_again_after_a_crash_is_read_by_what_each_try_searched(self):
        """The first try's results were read with the second's list: a name another song had by then counted as
        searched for it."""
        for shared in ("No search results", "All downloads failed"):
            with self.subTest(shared):
                one, two = self.crashed(shared)
                self.assertEqual(soulseek.load_missed(self.d)[two][1:], (1, 1000))  # (as it was: not searched whole)
                self.assertNotIn(one, soulseek.load_missed(self.d))  # (the second try never looked for it)
                self.assertEqual(soulseek.gone_through(self.d), {})
                self.assertNotIn((two, "lossless"), {k for k, ways in soulseek.partway(self.d).items() if ways})
        self.assertIn("looks again", self.lossless_only[two][1])  # (nothing for its own name)
        self.assertNotIn("looks again", self.lossless_only[one][1])
        self.assertTrue(self.lossless_only[one][1])  # (it was there: only its downloads failed)

    def test_a_song_there_before_the_crash_is_no_miss(self):
        _, two = self.crashed("No search results", bea="All downloads failed")
        self.assertNotEqual(soulseek.load_missed(self.d).get(two, ("", 0))[1], 2)

    def test_the_misses_are_never_counted_without_a_pass_to_go_by(self):
        """With no log named, "every pass searched it" was true of none: one search passed for all of them."""
        self.crashed("No search results")
        with open(os.path.join(self.d, "soulseek-missed.tsv")) as f:
            before = f.read()
        r = subprocess.run([sys.executable, soulseek.__file__, "missed", self.d, self.music], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missed  DIR SLSK LOG", r.stderr)
        with open(os.path.join(self.d, "soulseek-missed.tsv")) as f:
            self.assertEqual(f.read(), before)

    def test_time_is_kept_only_for_ways_still_to_try(self):
        """Ones an earlier sync had searched still cut the first turn short, with nothing for the second to do."""
        link, = self.long_list("Tove Lo")
        soulseek.prepare(self.d, self.music)
        ways = [soulseek.query(r[1], r[2]) for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4) if r[3] == "0"]
        def said():
            r = subprocess.run([sys.executable, soulseek.__file__, "ways", self.d, self.music], capture_output=True, text=True)
            return int(r.stdout)
        self.assertEqual((soulseek.ways_left(self.d), said()), (len(ways), len(ways)))
        with open(os.path.join(self.d, soulseek.PARTWAY), "w") as f:
            f.writelines(f"{link}\tmp3\t{way}\t0\n" for way in ways)
        self.assertEqual((soulseek.ways_left(self.d), said()), (0, 0))
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("lossless\n")
        self.assertEqual(soulseek.ways_left(self.d), len(ways))  # (searched for an MP3 only)
        soulseek.save_got(self.d, [[link, "x", os.path.join(self.d, "to-buy.tsv")]])
        self.assertEqual(soulseek.ways_left(self.d), 0)

    def test_a_search_not_done_yet_never_says_the_song_isnt_there(self):
        q = "Britney Spears - Toxic (Levity Remix)"
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write(f"[001] SongJob: failed [No search results]: {q}\n")
        self.missed(LINK, q, 0)  # its own name was searched, its other ways are still to come (missed())
        self.assertEqual(soulseek.progress(self.d, False)[LINK], ("missing", ""))
        self.missed(LINK, q, 1)
        self.assertIn("Not on Soulseek", soulseek.progress(self.d, False)[LINK][1])

    def test_a_way_searched_again_counts_by_what_it_brings_now(self):
        """Somebody had it under one way once: that one searched again by name and empty, the song still never counted
        as missed; and only the way that was there is noted as there, not each one searched with it."""
        link, = self.long_list("Tove Lo")
        self.assertEqual(len(self.a_sync(1, said="All downloads failed")), 1)
        import searchname
        with mock.patch.object(searchname, "only", return_value={link}):
            self.assertGreater(len(self.a_sync(20)), 1)  # ("Search now": every way again, none there)
        self.assertEqual(soulseek.load_missed(self.d)[link][1], 1)
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{link}\tFlume - Say It ft. Tove Lo (RAVENSCOON FLIP)\t7\t1000\n")
        soulseek.prepare(self.d, self.music)
        own = soulseek.query(*self.turn(1)[0])
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.write(f"[001] SongJob: failed [All downloads failed]: {own}\n")
        way = soulseek.query(*self.turn(2)[0])
        with open(os.path.join(self.d, "soulseek-pass.log"), "a") as f:
            f.write(f"[002] SongJob: failed [No search results]: {way}\n")
        shutil.copy(os.path.join(self.d, "soulseek-pass.log"), os.path.join(self.d, "soulseek-run.log"))
        soulseek.missed(self.d, self.music, "soulseek-pass.log")
        self.assertEqual(soulseek.partway(self.d)[link, "mp3"], {way: False})

    def test_a_name_given_between_the_passes_is_no_miss_yet(self):
        """The lossless pass searched the old name, the MP3 one the new: the new was counted as missed, never having
        been searched in lossless."""
        for name, title in (("soulseek-lossless.tsv", "Old"), (soulseek.SEARCHED, "New")):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(f"{LINK}\tLevity\t{title}\t1\n")
        first, second = (f"[001] SongJob: failed [No search results]: Levity - {t}\n" for t in ("Old", "New"))
        def after(first, second):
            for name, text in (("soulseek-lossless.log", first), ("soulseek-pass.log", second),
                               ("soulseek-run.log", first + second)):
                with open(os.path.join(self.d, name), "w") as f:
                    f.write(text)
            soulseek.missed(self.d, self.music, "soulseek-lossless.log", "soulseek-pass.log")
            return soulseek.load_missed(self.d).get(LINK)
        self.assertIsNone(after(first, second))
        shutil.copy(os.path.join(self.d, soulseek.SEARCHED), os.path.join(self.d, "soulseek-lossless.tsv"))
        self.assertEqual(after(second, second)[:2], ("Levity - New", 1))

    def test_a_first_search_by_name_the_time_was_up_for_goes_on_next_sync(self):
        """Its own name and one spelling were searched, the rest not: with no miss kept, the next sync searched its
        own name alone and counted it as not there."""
        import searchname
        link, = self.long_list("Tove Lo")
        os.remove(os.path.join(self.d, "soulseek-missed.tsv"))
        with mock.patch.object(searchname, "only", return_value={link}), \
                mock.patch.object(soulseek, "load_names", return_value={link: ("Flume", "Say It")}):
            took = [w for _, w in self.a_sync(1)]
            rest = [w for w in self.searched()[1:] if w not in took]
        self.assertEqual(len(took), 1)
        self.assertTrue(rest)
        entry = soulseek.load_missed(self.d)[link]
        self.assertEqual(entry[1], 0)
        self.assertLess(soulseek.next_look(entry), time.time())  # (no wait, and not counted as missed)
        with mock.patch.object(soulseek, "load_names", return_value={link: ("Flume", "Say It")}):
            self.assertEqual([w for _, w in self.a_sync(20)], rest)
        self.assertEqual(soulseek.load_missed(self.d)[link][1], 1)

    def test_no_other_way_is_queued_once_the_last_turn_has_begun(self):
        """Its own search only finished in the last turn: the page went on saying its other ways were still to come."""
        link, other = self.long_list("Tove Lo", "Dua Lipa")
        soulseek.prepare(self.d, self.music)
        import searchname
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("mp3\n")
        names = {whose: soulseek.query(a, t) for whose, a, t, own in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)
                 if own == "1"}
        state = lambda: soulseek.progress(self.d, True)[link][0]
        self.turn(1)
        self.said(names[other], over=True)
        while self.turn(2):
            pass
        self.assertEqual(state(), "queued")
        self.assertIn(names[link], [soulseek.query(*w) for w in self.turn(3)])
        self.assertEqual(state(), "queued")
        with open(os.path.join(self.d, "soulseek-pass.log"), "a") as f:
            f.write(f"[009] SongJob: failed [No search results]: {names[link]}\n")
        self.assertEqual(state(), "missing")
        soulseek.prepare(self.d, self.music)  # (the next pass begins with every way to come again)
        self.assertFalse(os.path.exists(os.path.join(self.d, soulseek.TURN_NO)))

    def test_each_pass_keeps_its_own_part_and_search_now_leaves_nothing_out(self):
        self.long_list("Tove Lo")
        took = [w for _, w in self.a_sync(1)]
        soulseek.prepare(self.d, self.music)
        self.ended(*(soulseek.query(*w) for w in self.turn(1)))
        import searchname
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("lossless\n")
        self.assertEqual(self.turn(2), took)  # (searched for an MP3 only)
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("mp3\n")
        open(os.path.join(self.d, soulseek.STARTED), "w").close()
        self.assertNotIn(took[0], self.others())
        open(os.path.join(self.d, soulseek.STARTED), "w").close()
        with mock.patch.object(searchname, "only", return_value={"https://soundcloud.com/a/0"}):
            self.assertIn(took[0], self.others())

    def test_a_song_that_only_brings_wrong_files_stops_at_its_last_one(self):
        """The third wrong file rests a song 30 days, but the pass went on, and a fourth started the count again."""
        link, other = self.long_list("Tove Lo", "Dua Lipa")
        soulseek.prepare(self.d, self.music)
        self.ended(*(soulseek.query(*w) for w in self.turn(1)))
        whose = {(r[1], r[2]): r[0] for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)}
        with open(os.path.join(self.d, soulseek.WRONG), "w") as f:
            f.writelines(f"{link}\t{int(time.time())}\t{n}\tpeer\ta.flac\tcheck\tinside it is another song\n"
                         for n in range(soulseek.STRIKES))
        self.assertEqual({whose[w] for w in self.others()}, {other})
        import searchname
        open(os.path.join(self.d, soulseek.STARTED), "w").close()
        with mock.patch.object(searchname, "only", return_value={link, other}):  # (asked for by name: still every way)
            self.assertEqual({whose[w] for w in self.others()}, {link, other})

    def test_a_few_songs_go_on_at_a_time_as_many_as_the_search_limit_fits(self):
        """Two rounds fit what soulseek.sh may search between two waits, at up to five searches a way."""
        with open(os.path.join(os.path.dirname(os.path.abspath(soulseek.__file__)), "soulseek.sh")) as f:
            most = int(re.search(r"--searches-per-time (\d+)", f.read()).group(1))
        self.assertLessEqual(2 * 5 * soulseek.BATCH, most)

    def test_the_peer_goes_to_the_search_this_run_made(self):
        """Two searches print the same: the one the run made, never the one it left out."""
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write("Foo - Bar - Song\thttps://soundcloud.com/a/1\t\t204\nx - y\thttps://soundcloud.com/a/2\t\t204\n")
        with open(os.path.join(self.d, soulseek.SEARCHED), "w") as f:
            f.write("https://soundcloud.com/a/1\tFoo\tBar - Song\t1\n")
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write("SongJob: succeeded: Foo - Bar - Song: peer1\\Music\\a.flac\n")
        with mock.patch.object(soulseek, "asked", return_value=[("https://soundcloud.com/a/2", "Foo - Bar", "Song")]):
            self.assertEqual([k for k in soulseek.sources(self.d)], [("foo", "bar - song")])

    def test_who_sent_a_file_is_known_after_a_run_that_stopped_early(self):
        """Its last pass is only in BEFORE by then: a wrong file was thrown back with nobody's name, and that person
        was asked for it again."""
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write("Foo - Song\thttps://soundcloud.com/a/1\t\t204\n")
        with open(os.path.join(self.d, soulseek.BEFORE), "w") as f:
            f.write("SongJob: succeeded: Foo - Song: peer1\\Music\\a.flac\n")
        self.assertEqual(soulseek.sources(self.d), {("foo", "song"): ("peer1", "Music\\a.flac")})
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:  # (a later run's word goes before it)
            f.write("SongJob: succeeded: Foo - Song: peer2\\b.flac\n")
        self.assertEqual(soulseek.sources(self.d), {("foo", "song"): ("peer2", "b.flac")})

    def test_a_pass_counts_songs_not_the_ways_they_were_searched(self):
        """One song searched three ways and got read "got 1 of 4"."""
        self.missed(LINK, "Britney Spears - Toxic (Levity Remix)", 7, time.time() - 60)
        soulseek.prepare(self.d, self.music)
        self.assertGreater(len(self.searched()), 2)
        self.assertEqual(soulseek.tally(self.d, self.music), (0, 2))
        soulseek.save_got(self.d, [[LINK, "Levity - Britney Spears - Toxic (Levity Remix)", "x.flac"]])
        self.assertEqual(soulseek.tally(self.d, self.music), (1, 2))

    def index(self, *rows, searched=True):
        if searched:
            with open(os.path.join(self.d, soulseek.STARTED), "a", newline="") as f:
                csv.writer(f).writerows([artist, title] for _, artist, title in rows)
            self.said(*(soulseek.query(artist, title) for _, artist, title in rows))
        with open(os.path.join(self.music, ".index.sldl"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["filepath", "artist", "title", "state"])
            for path, artist, title in rows:
                with open(path, "wb") as g:
                    g.write(b"x" * 100)
                w.writerow([path, artist, title, "1"])
        if searched:
            with open(os.path.join(self.d, soulseek.ALSO), "w") as f:
                f.write(f"{LINK}\tLevity\tToxic\n")

    def got(self):
        return [g[2] for g in soulseek.load_got(self.d)]

    def test_found_the_other_way_with_the_maker_named_is_kept(self):
        p = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((p, "Levity", "Toxic"))
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=(204.0, "Britney Spears", "Toxic (Levity Remix)")):
            soulseek.record(self.d, self.music)
        self.assertEqual(self.got(), [p])
        self.assertNotIn(LINK, open(os.path.join(self.d, "to-buy.tsv")).read())

    def test_found_the_other_way_without_the_maker_is_thrown_back(self):
        # the original song, the same length: it never stands for the remix
        p = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((p, "Levity", "Toxic"))
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=(204.0, "Britney Spears", "Toxic")):
            soulseek.record(self.d, self.music)
        self.assertEqual(self.got(), [])
        self.assertFalse(os.path.exists(p))
        self.assertIn("Levity isn't named on it", open(os.path.join(self.d, soulseek.WRONG)).read())

    def test_a_wrong_file_thrown_back_also_brings_the_other_ways(self):
        with open(os.path.join(self.d, soulseek.WRONG), "w") as f:
            f.write(f"{LINK}\tx.flac\t1\tsomeone\tx.flac\tcheck\twrong length\t{int(time.time())}\n")
        with mock.patch.object(soulseek, "strikes", return_value={LINK: [time.time()]}), \
                mock.patch.object(soulseek, "resting", return_value=False):
            soulseek.prepare(self.d, self.music)
        self.assertIn(("Levity", "Toxic"), self.searched())

    def test_a_file_another_track_holds_is_never_this_ones(self):
        # "Levity - Toxic" is also some other to-get track's own search: its kept file is never trashed or judged
        # as this track's second copy
        p = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((p, "Levity", "Toxic"))
        with open(os.path.join(self.d, "soulseek.tsv"), "a") as f:
            f.write(f"https://soundcloud.com/levity/toxic-vip\tLevity - Toxic\t{p}\n")
        with mock.patch.object(soulseek, "judge", return_value="wrong length"), \
                mock.patch.object(soulseek, "inside", return_value=(100.0, "Levity", "Toxic")):
            soulseek.record(self.d, self.music)
        self.assertTrue(os.path.exists(p))
        self.assertEqual(self.got(), [p])

    def test_found_both_ways_keeps_one(self):
        own = os.path.join(self.music, "Britney Spears - Toxic (Levity Remix).flac")
        alt = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((own, "Britney Spears", "Toxic (Levity Remix)"), (alt, "Levity", "Toxic"))
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=(204.0, "Britney Spears", "Toxic (Levity Remix)")):
            soulseek.record(self.d, self.music)
        self.assertEqual(self.got(), [own])
        self.assertFalse(os.path.exists(alt))
        self.assertTrue(os.path.exists(os.path.join(self.bin, "Levity - Toxic.flac")))

    def test_a_folder_named_after_the_maker_says_nothing(self):
        # Soulseek finds every searched word anywhere in the path: "Levity\\Britney Spears - Toxic.flac" is the
        # original song in someone's Levity folder
        p = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((p, "Levity", "Toxic"))
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write("SongJob: succeeded: Levity - Toxic: peer1\\Music\\Levity\\Britney Spears - Toxic.flac\n")
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=(204.0, "Britney Spears", "Toxic")):
            soulseek.record(self.d, self.music)
        self.assertEqual(self.got(), [])
        self.assertIn("peer1", open(os.path.join(self.d, soulseek.WRONG)).read())

    def test_each_file_is_judged_by_the_search_that_found_it(self):
        # the own search's peer file says "(Levity Remix)"; the other way's file must name Levity by itself
        own = os.path.join(self.music, "Britney Spears - Toxic (Levity Remix).flac")
        alt = os.path.join(self.music, "Levity - Toxic.flac")
        self.index((own, "Britney Spears", "Toxic (Levity Remix)"), (alt, "Levity", "Toxic"))
        os.remove(own)  # the own search's file is gone; only the other way's is left to judge
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write("SongJob: succeeded: Levity - Toxic: peer2\\Britney Spears - Toxic.flac\n"
                    "SongJob: succeeded: Britney Spears - Toxic (Levity Remix): peer1\\Toxic (Levity Remix).flac\n")
        with mock.patch.object(soulseek, "judge", return_value=""), \
                mock.patch.object(soulseek, "inside", return_value=(204.0, "Britney Spears", "Toxic")):
            soulseek.record(self.d, self.music)
        self.assertEqual(self.got(), [])
        wrong = open(os.path.join(self.d, soulseek.WRONG)).read()
        self.assertIn("peer2", wrong)
        self.assertNotIn("peer1", wrong)


if __name__ == "__main__":
    unittest.main()
