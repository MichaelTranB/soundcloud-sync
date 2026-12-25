"""The same song twice (twins.py): one file, on both lists; unsure ones asked; the artist's own file never thrown out.

Every test runs on temp folders with HOME pointed at one, so nothing reaches the real Trash, music folder or decks."""
import json, os, shutil, tempfile, unittest, wave
from unittest import mock

import dj, soulseek, twins

SC = "https://soundcloud.com/sodown/gold"
SPOT = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"


def wav(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(b"\0" * 44100 * 4)


def song(rel, artist, title, length, url="", bitrate=0, mtime=0):
    return {"rel": rel, "artist": artist, "title": title, "length": length, "url": url, "bitrate": bitrate,
            "size": 1, "mtime": mtime, "friend": "", "key": url or "file:" + rel}


class Find(unittest.TestCase):
    """Which two files are the same song, and which one stays."""

    def pairs(self, songs, fetched=None):
        return [(k["rel"], g["rel"], why) for k, g, why in twins.find("", "", songs, fetched or {})]

    def test_guests_and_spotify_dash_remix_are_the_same_song(self):
        got = self.pairs([song("John Summit - LIGHTS GO OUT (DENNETT REMIX).mp3", "John Summit", "LIGHTS GO OUT (DENNETT REMIX)", 200.0, bitrate=320, mtime=1),
                          song("Spotify Liked Songs/John Summit - LIGHTS GO OUT - Dennett Remix.mp3", "John Summit, Dennett", "LIGHTS GO OUT - Dennett Remix", 200.4, bitrate=320, mtime=2)],
                         {"John Summit - LIGHTS GO OUT (DENNETT REMIX).mp3": 1, "Spotify Liked Songs/John Summit - LIGHTS GO OUT - Dennett Remix.mp3": 1})
        self.assertEqual(got, [("John Summit - LIGHTS GO OUT (DENNETT REMIX).mp3",
                                "Spotify Liked Songs/John Summit - LIGHTS GO OUT - Dennett Remix.mp3", "sure")])

    def test_a_remix_and_the_original_are_two_songs(self):
        self.assertEqual(self.pairs([song("a/X - Song.mp3", "X", "Song", 200.0), song("b/X - Song (Y Remix).mp3", "X", "Song (Y Remix)", 200.0)]), [])

    def test_the_same_title_rule_as_freedl_have(self):
        """twins reads titles with freedl.title_parts / version_of, the rule that counts a library copy as got."""
        both = lambda a, b: self.pairs([song("a/X - " + a + ".mp3", "X", a, 200.0, bitrate=320, mtime=1),
                                        song("b/X - " + b + ".mp3", "X", b, 200.2, bitrate=320, mtime=2)],
                                       {"a/X - " + a + ".mp3": 1, "b/X - " + b + ".mp3": 1})
        self.assertEqual(both("Run Away", "Run"), [])  # a longer title is another song
        self.assertEqual(both("Song (Official Audio)", "Song (Original Mix)")[0][2], "sure")  # say nothing
        self.assertEqual(both("Song feat. Y", "Song (prod. Z)")[0][2], "sure")  # credits
        self.assertNotIn("sure", [w for _, _, w in both("Song (Levity VIP)", "Song")])  # another version: asked at most
        self.assertNotIn("sure", [w for _, _, w in both("Song (Instrumental)", "Song")])

    def test_lossless_is_kept_over_mp3(self):
        got = self.pairs([song("X - Song.mp3", "X", "Song", 200.0, bitrate=320), song("X - Song.flac", "X", "Song", 200.2)], {"X - Song.mp3": 1, "X - Song.flac": 1})
        self.assertEqual(got[0][:2], ("X - Song.flac", "X - Song.mp3"))

    def test_two_artists_sharing_a_word_are_two_songs(self):
        both = lambda a, b: self.pairs([song(f"a/{a} - Intro.mp3", a, "Intro", 200.0, bitrate=320, mtime=1),
                                        song(f"b/{b} - Intro.mp3", b, "Intro", 200.2, bitrate=320, mtime=2)],
                                       {f"a/{a} - Intro.mp3": 1, f"b/{b} - Intro.mp3": 1})
        self.assertEqual(both("Lil Baby", "Lil Durk"), [])
        self.assertEqual(both("DJ Snake", "DJ Khaled"), [])
        self.assertEqual(both("Lil Baby", "Lil Baby x Lil Durk")[0][2], "sure")  # one whole name shared
        self.assertEqual(both("MK", "MK & Sonny Fodera")[0][2], "sure")

    def test_a_remixer_in_another_script_is_another_version(self):
        rel = lambda t: f"x/X - {t}.mp3"
        got = self.pairs([song(rel("Song (ВИА Remix)"), "X", "Song (ВИА Remix)", 200.0, bitrate=320, mtime=1),
                          song("y/X - Song (Remix).mp3", "X", "Song (Remix)", 200.1, bitrate=320, mtime=2)],
                         {rel("Song (ВИА Remix)"): 1, "y/X - Song (Remix).mp3": 1})
        self.assertNotIn("sure", [w for _, _, w in got])
        self.assertEqual(twins._who("Song (長谷川 Remix)"), {"長谷川"})

    def test_two_seconds_apart_is_a_question(self):
        got = self.pairs([song("a/X - Song.mp3", "X", "Song", 200.0), song("b/X - Song.mp3", "X", "Song", 202.0)], {"a/X - Song.mp3": 1, "b/X - Song.mp3": 1})
        self.assertEqual(got[0][2], "2.0 seconds apart")

    def test_other_artist_same_title_is_another_song(self):
        self.assertEqual(self.pairs([song("a/X - Song.mp3", "X", "Song", 200.0), song("b/Z - Song.mp3", "Z", "Song", 200.0)]), [])

    def test_the_artists_own_lossy_upload_is_asked_before_it_goes(self):
        own = song("X - Song.mp3", "X", "Song", 200.0, url="https://soundcloud.com/x/song", bitrate=320)
        got = self.pairs([own, song("Spotify Liked Songs/X - Song.flac", "X", "Song", 200.1)], {"Spotify Liked Songs/X - Song.flac": 1})
        self.assertEqual(got[0][1], "X - Song.mp3")
        self.assertNotEqual(got[0][2], "sure")

    def test_the_artists_own_upload_stays_over_a_fetched_mp3(self):
        own = song("X - Song.wav", "X", "Song", 200.0, url="https://soundcloud.com/x/song")
        got = self.pairs([song("Spotify Liked Songs/X - Song.wav", "X", "Song", 200.1, mtime=-5), own], {"Spotify Liked Songs/X - Song.wav": 1})
        self.assertEqual(got, [("X - Song.wav", "Spotify Liked Songs/X - Song.wav", "sure")])


    def test_an_instrumental_is_asked_never_merged_unasked(self):
        f = {"a/X - Song.mp3": 1, "b/X - Song (Instrumental).mp3": 1}
        got = self.pairs([song("a/X - Song.mp3", "X", "Song", 200.0), song("b/X - Song (Instrumental).mp3", "X", "Song (Instrumental)", 200.1)], f)
        self.assertTrue(all(why != "sure" for _, _, why in got))
        f = {"a/X - Song (Extended Mix).mp3": 1, "b/X - Song - Club Mix.mp3": 1}
        got = self.pairs([song("a/X - Song (Extended Mix).mp3", "X", "Song (Extended Mix)", 200.0), song("b/X - Song - Club Mix.mp3", "X", "Song - Club Mix", 200.0)], f)
        self.assertTrue(all(why != "sure" for _, _, why in got))

    def test_original_mix_is_the_same_song(self):
        f = {"a/X - Song.mp3": 1, "b/X - Song (Original Mix).flac": 1}
        got = self.pairs([song("a/X - Song.mp3", "X", "Song", 200.0, bitrate=320), song("b/X - Song (Original Mix).flac", "X", "Song (Original Mix)", 200.2)], f)
        self.assertEqual(got, [("b/X - Song (Original Mix).flac", "a/X - Song.mp3", "sure")])

    def test_a_soundcloud_title_with_the_artist_in_front_is_the_same_song(self):
        # Hostage Situation "One Who Lost": SoundCloud's title repeats the artist; Spotify's doesn't
        a = "Hostage Situation - One Who Lost (Ft. Jason Leech).mp3"
        b = "Spotify Liked Songs/Hostage Situation - One Who Lost.mp3"
        f = {a: ("https://soundcloud.com/the-hostage-situation/one-who-lost-ft-jason-leech", "soulseek"),
             b: ("https://open.spotify.com/track/36W8PJVjbfquTFoe9zJDDh", "soulseek")}
        songs = [song(b, "Hostage Situation Jason Leech", "One Who Lost", 224.0, bitrate=320, mtime=1),
                 song(a, "Hostage Situation & Jason Leech", "Hostage Situation - One Who Lost (Ft. Jason Leech)", 224.0, bitrate=320, mtime=2)]
        self.assertEqual(self.pairs(songs, f), [(a, b, "sure")])  # as good: SoundCloud's stays (and names it)
        got = twins.find("", "", songs, f, {b})  # your cues on the Spotify copy: that one stays, nothing lost
        self.assertEqual([(k["rel"], g["rel"], w) for k, g, w in got], [(b, a, "sure")])

    def test_a_song_named_after_its_artist_is_not_cut(self):
        got = self.pairs([song("a/X - Song.mp3", "X", "Y - Song", 200.0), song("b/X - Song.mp3", "X", "Song", 200.0)], {"a/X - Song.mp3": 1, "b/X - Song.mp3": 1})
        self.assertEqual(got, [])  # (another artist's name in front: "Y - Song" stays as it is)

    def test_one_song_got_twice_is_not_a_question_whatever_its_name(self):
        """"Uploader - Artist - Song (X Flip)" twice, the second one "(download)", with the same tags."""
        n, t, who = "HEYZ - Imogen Heap - Hide And Seek", "Hide And Seek (HEYZ Flip)", "Imogen Heap, HEYZ"

        def two(a, b, ta=t, tb=t, aa=who, ab=who, lb=172.1):
            return self.pairs([song(a, aa, ta, 172.1, bitrate=320, mtime=1), song(b, ab, tb, lb, bitrate=320, mtime=2)], {a: 1, b: 1})
        a = n + " (HEYZ Flip).mp3"
        self.assertEqual(two(a, n + " (HEYZ Flip) (download).mp3"), [(a, n + " (HEYZ Flip) (download).mp3", "sure")])
        self.assertEqual(two(a, n + " (HEYZ Flip) (download 2).mp3")[0][2], "sure")
        self.assertEqual(two(a, "b/" + a)[0][2], "sure")
        self.assertNotEqual(two(a, n + " (HEYZ Flip) (download).mp3", lb=174.5)[0][2], "sure")  # 2.4 seconds apart
        for name, got in {
            "another name": two(n + " (Flip).mp3", n + ".mp3", "Hide And Seek", "Hide And Seek"),
            "a VIP": two(n + " (VIP).mp3", n + ".mp3", "Hide And Seek", "Hide And Seek"),
            "another uploader": two(n + " (Flip).mp3", "Nurko - Imogen Heap - Hide And Seek (Flip).mp3", "Hide And Seek (Flip)", "Hide And Seek (Flip)", ab="Imogen Heap, Nurko"),
            "another uploader, one artist": two(n + " (Flip).mp3", "Nurko - Imogen Heap - Hide And Seek (Flip).mp3", "Hide And Seek (Flip)", "Hide And Seek (Flip)", "Imogen Heap", "Imogen Heap"),
            "a clean cut": two(n + " Clean (HEYZ Flip).mp3", a),
            "an instrumental": two(n + " Instrumental (HEYZ Flip).mp3", a),
            "two remixers": two("Justice - Justice - Skrillex Remix (Radio Edit).mp3", "Justice - Justice - Tiesto Remix (Radio Edit).mp3", "Justice", "Justice", "Justice", "Justice"),
            "another artist": two("HEYZ - Drake - Gold (HEYZ Flip).mp3", "HEYZ - Kiiara - Gold (HEYZ Flip).mp3", "Gold (HEYZ Flip)", "Gold (HEYZ Flip)", "Drake, HEYZ", "Kiiara, HEYZ"),
            "one name, other tags": two(a, "b/" + a, tb="Hide And Seek (HEYZ Flip) [VIP]"),
            "one name, another artist": two(a, "b/" + a, ab="HEYZ"),
        }.items():
            with self.subTest(name):
                self.assertNotIn("sure", [w for _, _, w in got])

    def test_a_copy_with_your_cues_is_asked_before_it_goes(self):
        f = {"X - Song.mp3": 1, "X - Song.flac": 1}
        got = twins.find("", "", [song("X - Song.mp3", "X", "Song", 200.0, bitrate=320), song("X - Song.flac", "X", "Song", 200.2)], f, {"X - Song.mp3"})
        self.assertEqual(got[0][2], "the one that would go has cues you set")

    def test_a_file_not_fetched_is_never_merged_away_unasked_even_with_no_link(self):
        # (while a sync runs SoundCloud's listing is empty, so the artist's own upload has no link for a moment)
        got = self.pairs([song("X - Song.mp3", "X", "Song", 200.0, bitrate=320), song("Spotify Liked Songs/X - Song.flac", "X", "Song", 200.1)],
                         {"Spotify Liked Songs/X - Song.flac": 1})
        self.assertNotEqual(got[0][2], "sure")


class Cued(unittest.TestCase):
    def test_smart_cues_dont_count_yours_do(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"a.mp3": {"engine@L": {"hot:A": {"ms": 1, "name": "1.1Bars"}, "hot:B": {"ms": 9, "name": "Drop 1 (9.1)"}}},
                                  "b.mp3": {"rekordbox": {"hot:C": {"ms": 5, "name": ""}}},
                                  "c.mp3": {"rekordbox": {"mem:1": {"ms": 5, "name": "vocal in"}}}}}, f)
        self.assertEqual(twins.cued(d), {"b.mp3", "c.mp3"})
        with open(os.path.join(d, "grid-edits.json"), "w") as f:
            json.dump({"d.mp3": {"bpm": 128.0, "ms": 12}}, f)
        self.assertEqual(twins.cued(d), {"b.mp3", "c.mp3", "d.mp3"})  # (a grid you set counts as yours too)

    def test_the_kept_spotify_copy_is_named_from_soundcloud(self):
        import review
        src = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, src, True)
        sp, sc = os.path.join(src, "Spotify Liked Songs", "X - Song.mp3"), "https://soundcloud.com/x/song"
        got = [["https://open.spotify.com/track/1", "", sp]]
        with mock.patch.object(soulseek, "load_got", return_value=got), mock.patch.object(soulseek, "rows_of", return_value=[]), \
                mock.patch.object(twins, "kept", return_value={"Spotify Liked Songs/X - Song.mp3": [sc]}):
            self.assertEqual(review.sources("", src), {"Spotify Liked Songs/X - Song.mp3": (sc, "soulseek")})


class Merge(unittest.TestCase):
    """A SoundCloud song and a Spotify Liked Song that are the same: one file, on both lists, the other in the Trash."""

    def setUp(self):
        self.home, self.d, self.src = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
        for p in (self.home, self.d, self.src):
            self.addCleanup(shutil.rmtree, p, True)
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.sc, self.sp = "SoDown - Gold.wav", "Spotify Liked Songs/SoDown - Gold.wav"
        for rel in (self.sc, self.sp):
            wav(os.path.join(self.src, rel))
        os.utime(os.path.join(self.src, self.sc), (1, 1))  # (the SoundCloud one came first: likely cued already)
        self.put("safety-ok.tsv", f"{self.sc}\n{self.sp}\n")
        self.put("soulseek.tsv", f"{SC}\tSoDown - Gold\t{os.path.join(self.src, self.sc)}\n"
                                 f"{SPOT}\tSoDown - Gold\t{os.path.join(self.src, self.sp)}\n")
        self.put("liked.json", json.dumps({"ids": [SPOT.rsplit("/", 1)[1]], "at": 0}))
        self.put(".listing", json.dumps({"webpage_url": SC, "uploader": "SoDown", "title": "Gold"}) + "\n")
        self.put(dj.CACHE, json.dumps({r: {"length": 200.0, "title": "Gold", "artist": "SoDown"} for r in (self.sc, self.sp)}))

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def test_one_file_on_both_lists_and_the_other_in_the_trash(self):
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sc)))
        self.assertFalse(os.path.exists(os.path.join(self.src, self.sp)))
        gone = twins.load(self.d)["merged"][0]
        self.assertTrue(gone["trash"].startswith(os.path.join(self.home, ".Trash")))  # Trash, never deleted
        with open(os.path.join(self.d, soulseek.USB_THROWN)) as f:
            self.assertIn(os.path.join(self.src, self.sp), f.read())  # its USB copy goes too
        self.assertIn(os.path.join(self.src, self.sp), dj.forgotten(self.d))  # and its rekordbox row on this Mac
        songs = dj.library(self.d, self.src)
        self.assertEqual([s["rel"] for s in songs], [self.sc])
        one = songs[0]
        self.assertEqual(one["url"], SC)  # the SoundCloud playlist's song
        self.assertIn("liked", one)  # and a Liked Song
        self.assertFalse(one.get("apart"))
        # the Spotify link is still on record: never fetched again
        self.assertIn(SPOT, {g[0] for g in soulseek.load_got(self.d)})

    def test_the_copy_that_doesnt_play_through_never_stays_over_one_that_does(self):
        import health
        bad = os.path.join(self.src, self.sc)
        with mock.patch.object(health, "plays", lambda d, p: p != bad):
            self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sp)))
        self.assertFalse(os.path.exists(bad))
        self.assertEqual(twins.load(self.d)["merged"][0]["keep"], self.sp)

    def test_neither_plays_through_both_stay(self):
        import health
        with mock.patch.object(health, "plays", lambda d, p: False):
            self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)
        self.assertTrue(all(os.path.isfile(os.path.join(self.src, r)) for r in (self.sc, self.sp)))

    def test_plays_is_told_by_playing_it(self):
        import health
        if not health.ffmpeg():
            self.skipTest("no ffmpeg")
        self.assertIs(health.plays(self.d, os.path.join(self.src, self.sc)), True)
        broken = os.path.join(self.src, "broken.mp3")
        with open(broken, "wb") as f:
            f.write(b"\xff\xfb\x90\x00" + os.urandom(20000))
        self.assertIs(health.plays(self.d, broken), False)
        self.assertIsNone(health.plays(self.d, os.path.join(self.src, "gone.mp3")))

    def test_undo_brings_the_copy_back_and_never_asks_again(self):
        twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None)
        self.assertEqual(twins.undo(self.d, self.src, self.sp), "")
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sp)))
        self.assertNotIn(os.path.join(self.src, self.sp), dj.forgotten(self.d))
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)
        self.assertEqual(len(dj.library(self.d, self.src)), 2)

    def test_a_question_waits_for_an_answer(self):
        self.put(dj.CACHE, json.dumps({self.sc: {"length": 200.0, "title": "Gold", "artist": "SoDown"},
                                       self.sp: {"length": 202.0, "title": "Gold", "artist": "SoDown"}}))
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)
        self.assertEqual(set(twins.asks(self.d)), {self.sc, self.sp})
        twins.answer(self.d, self.sc, self.sp, True)  # "Yes, make one"
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertEqual(twins.asks(self.d), {})

    def test_keep_both_is_never_asked_again(self):
        self.put(dj.CACHE, json.dumps({self.sc: {"length": 200.0, "title": "Gold", "artist": "SoDown"},
                                       self.sp: {"length": 202.0, "title": "Gold", "artist": "SoDown"}}))
        twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None)
        twins.answer(self.d, self.sc, self.sp, False)
        twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None)
        self.assertEqual(twins.asks(self.d), {})
        self.assertEqual(len(dj.library(self.d, self.src)), 2)

    def facts(self, songs, held=None):
        self.put(twins.FACTS, json.dumps({"songs": songs, "held": held or {}}))

    def test_a_copy_with_its_own_grid_in_rekordbox_is_asked_and_kept(self):
        self.facts({self.sc: {"grid": [128.0, 40.0]}, self.sp: {"grid": [128.0, 90.0]}})  # 50 ms apart: his
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sp)))
        self.assertEqual(twins.asks(self.d)[self.sp]["why"], twins.GRID)
        self.assertIn("stay until you answer", twins.GRID)
        twins.answer(self.d, self.sc, self.sp, True)  # his Yes: merged, and its row may go (rekordbox.py, job["sure"])
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertEqual(twins.sure(self.d, self.src), [os.path.join(self.src, self.sp)])

    def test_a_grid_the_same_as_the_other_copys_or_a_fresh_count_is_merged(self):
        self.facts({self.sc: {"grid": [128.0, 40.0]}, self.sp: {"grid": [128.02, 40.0 + 1875.0 + 6]}})  # a bar on
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertEqual(twins.sure(self.d, self.src), [])

    def test_a_grid_set_against_a_fresh_count_when_the_other_has_none(self):
        self.put("dj-analysis.json", json.dumps({self.sp: {"grid": str({"bpm": 128.0, "first": 0.2, "lead": 0.0})}}))
        own = (0.2 + 0.031) * 1000
        self.assertEqual(twins.apart({"grid": [128.0, own + 468.75 + 5]}, {}, twins.fresh(self.d, self.sp)), "")  # a beat on
        self.assertEqual(twins.apart({"grid": [128.0, own + 60]}, {}, twins.fresh(self.d, self.sp)), twins.GRID)
        self.assertEqual(twins.apart({"grid": [128.0, own]}, {}, None), twins.GRID)  # nothing to hold it against
        self.assertEqual(twins.apart({"grid": "vary"}, {"grid": [128.0, own]}), twins.GRID)  # a tempo that moves

    def test_a_copy_in_a_hot_cue_bank_list_is_asked(self):
        self.facts({self.sp: {"bank": 1, "grid": [128.0, 40.0]}, self.sc: {"grid": [128.0, 40.0]}})
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)
        self.assertEqual(twins.asks(self.d)[self.sp]["why"], twins.BANK)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sp)))

    def test_a_row_held_by_rekordbox_brings_its_file_back_as_a_question(self):
        # (merged on what was known; rekordbox.py then found his grid on the row, kept it and said so)
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.facts({self.sp: {"grid": [128.0, 90.0]}}, held={self.sp: twins.GRID})
        self.assertEqual(twins.unheld(self.d, self.src, say=lambda m: None), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.sp)))  # back from the Trash
        self.assertNotIn(os.path.join(self.src, self.sp), dj.forgotten(self.d))
        with open(os.path.join(self.d, soulseek.USB_THROWN)) as f:
            self.assertNotIn(os.path.join(self.src, self.sp), f.read())
        self.assertEqual(twins.load(self.d)["merged"], [])
        self.assertEqual(twins.asks(self.d)[self.sp]["why"], twins.GRID)
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 0)  # still asked
        self.assertIn(self.sp, twins.asks(self.d))
        twins.answer(self.d, self.sc, self.sp, True)
        self.assertEqual(twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None), 1)
        self.assertEqual(twins.unheld(self.d, self.src, say=lambda m: None), 0)  # a Yes is never held again

    def test_a_renamed_kept_file_is_followed(self):
        twins.run(self.d, self.src, dj.library(self.d, self.src), say=lambda m: None)
        twins.moved(self.d, {"SoDown - Gold.aiff": self.sc})
        self.assertEqual(twins.kept(self.d), {"SoDown - Gold.aiff": [SPOT]})

    def test_merged_twice_every_link_passes_to_the_file_that_stays(self):
        # SoundCloud's copy merged into the Spotify MP3, then a FLAC came and the MP3 went: both links on the FLAC
        mp3, flac = "Spotify Liked Songs/SoDown - Gold.mp3", "SoDown - Gold.flac"
        twins.save(self.d, {"merged": [{"keep": mp3, "gone": self.sc, "link": SC},
                                       {"keep": flac, "gone": mp3, "link": SPOT}], "ask": [], "no": [], "yes": []})
        self.assertEqual(twins.kept(self.d), {flac: [SC, SPOT]})

    def test_a_deck_row_is_matched_by_name_and_size_to_the_file_that_finally_stays(self):
        mp3, flac = "Spotify Liked Songs/SoDown - Gold.mp3", "SoDown - Gold.flac"
        twins.save(self.d, {"merged": [{"keep": mp3, "gone": "A/Song.mp3", "link": SC, "size": 100},
                                       {"keep": flac, "gone": mp3, "link": SPOT, "size": 200},
                                       {"keep": "x.flac", "gone": "B/Song.mp3", "link": "", "size": 300}],
                            "ask": [], "no": [], "yes": []})
        h = twins.handed(self.d)
        self.assertEqual(twins.stay(h, "Song.mp3", 100), flac)  # merged twice: to the FLAC, not the MP3 in the Trash
        self.assertEqual(twins.stay(h, "Song.mp3", 300), "x.flac")  # same name, told apart by size
        self.assertIsNone(twins.stay(h, "Song.mp3", 999))  # another file of that name: not one of them
        self.assertIsNone(twins.stay(h, "Song.mp3"))  # no size known and two could be meant
        self.assertEqual(twins.stay(h, "SoDown - Gold.mp3", 200), flac)
        self.assertIsNone(twins.stay(h, "Other.mp3", 100))


if __name__ == "__main__":
    unittest.main()
