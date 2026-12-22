"""A song's artist and title never take turns between two ways round (naming.wrong_way: the one rule naming.recheck
and review.py's playlist name both ask). Dec 22: "Kanye West, TY Dolla $ign · Everybody" and "Everybody · Kanye
West..." swapped every minute. Run with the private Python (it has mutagen):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_name_flip

Made-up WAVs in temp folders: nothing of yours is read or written."""
import json, os, shutil, tempfile, unittest, wave

import naming, review

try:
    import mutagen  # noqa: F401
except ImportError:
    mutagen = None

LINK = "https://soundcloud.com/griz/weekend-mac-miller-griz-flip-10"
REL = "Weekend - Mac Miller (GRiZ flip).wav"
RIGHT = ("Mac Miller", "Weekend (GRiZ Flip)")  # what the file says, and what he wants (Dec 20)
BACKWARDS = ("Weekend", "Mac Miller (GRiZ flip)")  # SoundCloud's "Weekend - Mac Miller (GRiZ flip)" by GRiZ, split


def wav(path, tags):
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(b"\0" * 44100 * 4)
    naming._set(path, {"artist": tags[0], "title": tags[1]})


@unittest.skipUnless(mutagen, "needs mutagen: run with the private Python")
class NoFlip(unittest.TestCase):
    def setUp(self):
        self.d, self.src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.addCleanup(shutil.rmtree, self.src, True)
        self.path = os.path.join(self.src, REL)
        wav(self.path, RIGHT)
        self.put("safety-ok.tsv", f"{REL}\n")
        self.put("free.tsv", f"{LINK}\tGRiZ - Weekend - Mac Miller (GRiZ flip)\t{self.path}\n")
        self.put(".listing", json.dumps({"webpage_url": LINK, "uploader": "GRiZ",
                                         "title": "Weekend - Mac Miller (GRiZ flip)"}) + "\n")

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def tags(self):
        now = naming._tags(naming.details._open(self.path))[1]
        return now.get("artist"), now.get("title")

    def sync(self):
        """What each deck run does: naming.auto's recheck first, then review.auto (dj.convert, dj.fetched_names)."""
        return naming.recheck(self.d, self.src), review.auto(self.d, self.src)

    def test_the_file_right_way_round_is_never_swapped(self):
        self.assertEqual(review.truth(self.d)[LINK], BACKWARDS)  # (the playlist's split, as SoundCloud writes it)
        for _ in range(3):
            self.assertEqual(self.sync(), (0, 0))
            self.assertEqual(self.tags(), RIGHT)
        self.assertEqual(review.lists(self.d, self.src)["tidy"], [])  # and it isn't offered on Names to tidy

    def test_a_swap_written_before_goes_back_once_and_stays(self):
        song = {"rel": REL, "artist": RIGHT[0], "title": RIGHT[1]}
        naming.apply(self.d, self.src, song, dict(zip(("artist", "title"), BACKWARDS)), " (the playlist's name)")
        self.assertEqual(self.tags(), BACKWARDS)  # (as review.auto wrote it before the fix)
        self.assertEqual(self.sync(), (1, 0))
        self.assertEqual(self.tags(), RIGHT)
        for _ in range(3):
            self.assertEqual(self.sync(), (0, 0))
            self.assertEqual(self.tags(), RIGHT)

    def test_a_name_you_picked_stays(self):
        song = {"rel": REL, "artist": RIGHT[0], "title": RIGHT[1]}
        naming.apply(self.d, self.src, song, dict(zip(("artist", "title"), BACKWARDS)), " (your pick)", yours=True)
        for _ in range(2):
            self.assertEqual(naming.recheck(self.d, self.src), 0)
            self.assertEqual(self.tags(), BACKWARDS)

    def fixed(self):
        with naming.locked(self.d):
            return naming.load(self.d)["fixed"].get(REL) or {}

    def test_a_tidy_of_every_song_isnt_yours(self):
        naming._set(self.path, {"artist": "GRiZ", "title": "Weekend - Mac Miller (GRiZ flip)"})  # (on Names to tidy)
        self.assertEqual(review.tidy(self.d, self.src), 1)  # (Tidy for every song)
        self.assertNotIn("yours", self.fixed())

    def test_tidy_on_that_one_song_is_yours_and_no_job_writes_over_it(self):
        naming._set(self.path, {"artist": "GRiZ", "title": "Weekend - Mac Miller (GRiZ flip)"})
        self.assertEqual(review.tidy(self.d, self.src, [REL]), 1)
        self.assertTrue(self.fixed().get("yours"))
        was = self.tags()
        song = {"rel": REL, "artist": was[0], "title": was[1]}  # (a job of The Crate's tries to write it since)
        self.assertFalse(naming.apply(self.d, self.src, song, dict(zip(("artist", "title"), RIGHT)), " (fixed)"))
        self.assertEqual(self.tags(), was)
        self.assertTrue(self.fixed().get("yours"))

    def test_a_name_you_picked_isnt_tidied_back_by_the_next_sync(self):
        # Dec 22 review: he picks "Mac Miller & GRiZ · Weekend"; the next sync's review.auto wrote the playlist's
        # backwards name over it and left it not his. A name he picked is never written over by anything automatic.
        song = {"rel": REL, "artist": RIGHT[0], "title": RIGHT[1]}
        mine = ("Mac Miller & GRiZ", "Weekend")
        self.assertTrue(naming.apply(self.d, self.src, song, dict(zip(("artist", "title"), mine)), " (your pick)",
                                     yours=True))
        for _ in range(2):
            self.assertEqual(self.sync(), (0, 0))
            self.assertEqual(self.tags(), mine)
            self.assertTrue(self.fixed().get("yours"))
        self.assertEqual(review.lists(self.d, self.src)["tidy"], [])  # (not offered on Names to tidy either)
        self.assertEqual(review.tidy(self.d, self.src), 0)  # (nor taken by a Tidy of every song)
        self.assertEqual(self.tags(), mine)

    def test_the_rule_on_the_four_songs(self):
        for old, new in ((RIGHT, BACKWARDS),
                         (("Kanye West, TY Dolla $ign", "Everybody (Zach Knows Edit)"),
                          ("Everybody", "Kanye West, TY Dolla $ign (Zach Knows Edit)")),
                         (("Waka Flocka Flame", "No Hands (Steller Remix)"),
                          ("No Hands", "Waka Flocka Flame (Steller Remix)")),
                         (("Kid Cudi, Skepta, Pop Smoke", "Show Out (GRiZ flip)"),
                          ("Show Out", "Kid Cudi, Skepta, Pop Smoke (GRiZ flip)"))):
            way = lambda n: {"artist": n[0], "title": n[1]}
            self.assertTrue(naming.wrong_way(way(old), way(new)), old)
        # a file tagged the wrong way with no version on either side still takes the playlist's name
        self.assertFalse(naming.wrong_way({"artist": "Slow Down", "title": "Selena Gomez"},
                                          {"artist": "Selena Gomez", "title": "Slow Down (COSTA FLIP)"}))
        # its sound says the playlist's way is right: that wins
        self.assertFalse(naming.wrong_way({"artist": RIGHT[0], "title": RIGHT[1]},
                                          {"artist": BACKWARDS[0], "title": BACKWARDS[1]}, [BACKWARDS]))


if __name__ == "__main__":
    unittest.main()
