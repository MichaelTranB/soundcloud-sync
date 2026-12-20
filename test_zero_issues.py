"""Zero issues by itself: what The Crate can settle on its own is settled by the deck update (names, details, a
better copy, a genre from the artist's other songs), and a to-do chip on the Library page lists only what needs
you. Scratch folders only; no catalogue is asked (the network parts are stood in for)."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import app, details, dj, genres, mp3, naming

FF = mp3.tool("ffmpeg")


def song(rel, artist="", title="", g=(), frm="", **k):
    return {"rel": rel, "artist": artist, "title": title, "genres": list(g), "from": frm, **k}


class Names(unittest.TestCase):
    def test_a_title_in_another_script_is_its_own_song(self):
        """flat() keeps only a-z and 0-9: a Japanese or Chinese title was read as no title at all, so every such
        song looked like the wrong file."""
        self.assertTrue(naming.related("一輪の花", "一輪の花 (Remix)"))
        self.assertTrue(naming.related("童話", "童話"))
        self.assertFalse(naming.related("童話", "大展鴻圖"))
        self.assertTrue(naming.related("Nevada", "Nevada (feat. Cozi Zuehlsdorff)"))

    def test_auto_checks_only_the_names_that_look_off_and_only_when_switched_on(self):
        with tempfile.TemporaryDirectory() as d:
            songs = {"a.mp3": song("a.mp3"), "b.mp3": song("b.mp3"), "c.mp3": song("c.mp3")}
            kinds = {"a.mp3": {"kind": "fix"}, "b.mp3": {"kind": "ask"}, "c.mp3": None}
            fixed = []
            with mock.patch.object(naming, "_songs", lambda d_, s: songs), \
                    mock.patch.object(naming, "got", lambda d_, s: set()), \
                    mock.patch.object(naming, "look", lambda s, g=False, rec=None: kinds[s["rel"]]), \
                    mock.patch.object(naming, "fix", lambda d_, s, rels: fixed.extend(rels) or {"fixed": 1, "ask": 0}):
                details.save(d, {"auto": False, "seen": []})
                self.assertIsNone(naming.auto(d, "/nowhere"))
                details.save(d, {"auto": True, "seen": []})
                naming.auto(d, "/nowhere")
            self.assertEqual(fixed, ["a.mp3"])  # (one waiting for your pick isn't asked about again)

    def test_a_name_fix_you_undid_is_never_made_again_by_itself(self):
        with tempfile.TemporaryDirectory() as d:
            songs = {"a.mp3": song("a.mp3"), "b.mp3": song("b.mp3")}
            fixed = []
            with open(os.path.join(d, naming.FILE), "w") as f:
                json.dump({"fixed": {}, "was": {"a.mp3": {"title": ["x"], "artist": []}}, "ask": {}, "fine": {}}, f)
            with mock.patch.object(naming, "_songs", lambda d_, s: songs), \
                    mock.patch.object(naming, "got", lambda d_, s: set()), \
                    mock.patch.object(naming, "look", lambda s, g=False, rec=None: {"kind": "fix"}), \
                    mock.patch.object(naming, "fix", lambda d_, s, rels: fixed.extend(rels) or {"fixed": 1, "ask": 0}):
                details.save(d, {"auto": True, "seen": []})
                naming.auto(d, "/nowhere")
            self.assertEqual(fixed, ["b.mp3"])

    def test_the_name_check_never_starts_a_second_deck_update_from_inside_one(self):
        """naming.py auto runs inside dj.run (which holds the deck lock): a copy to the decks from there would wait
        on that lock, or with the USB in write it while the deck update is writing it."""
        with open(naming.__file__, encoding="utf-8") as f:
            src = f.read()
        branch = src[src.index('a[0] == "auto"'):src.index('a[0] == "one"')]
        self.assertNotIn("decks(", branch)

    def test_the_deck_update_runs_the_name_check(self):
        with tempfile.TemporaryDirectory() as d:
            ran = []
            run = lambda cmd, **k: ran.append(os.path.basename(cmd[1])) or subprocess.CompletedProcess(cmd, 0, "", "")
            with mock.patch.object(dj.subprocess, "run", run), mock.patch.object(dj.os.path, "exists", lambda p: True):
                dj.convert(d, "/nowhere")
            self.assertIn("naming.py", ran)
            self.assertLess(ran.index("details.py"), ran.index("naming.py"))
            self.assertLess(ran.index("naming.py"), ran.index("credit.py"))


@unittest.skipUnless(FF, "needs ffmpeg")
class Details(unittest.TestCase):
    def setUp(self):
        self.d, self.src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.addCleanup(shutil.rmtree, self.src, True)
        for p in (mock.patch.object(details, "_safe", lambda d, s: None),
                  mock.patch.object(details, "_image", lambda url: None)):  # (never the network)
            p.start()
            self.addCleanup(p.stop)

    def put(self, rel, secs=3):
        path = os.path.join(self.src, rel)
        subprocess.run([FF, "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=mono", "-t", str(secs),
                        "-c:a", "libmp3lame", "-b:a", "128k", path], check=True)
        return path

    def ask(self, rel, *cands):
        p = os.path.join(self.src, rel)
        st = os.stat(p)
        asks = details._load(self.d, details.ASK, {})
        asks[rel] = {"missing": details.missing(p), "candidates": list(cands), "at": int(time.time()),
                     "size": st.st_size, "mtime": int(st.st_mtime)}
        details._save(self.d, details.ASK, asks)

    def test_a_candidate_that_passed_every_check_is_written_by_itself(self):
        path = self.put("COSTA - Dimension.mp3")
        self.ask("COSTA - Dimension.mp3", {"title": "Dimension", "artist": "COSTA", "album": "Dimension",
                                           "year": "2025", "length": 3.0, "source": "Apple Music", "genre": "",
                                           "checks": "pass", "compilation": False})
        self.assertEqual(details.adopt(self.d, self.src), 1)
        self.assertEqual(details.missing(path), ["cover", "genre"])
        self.assertEqual(details._load(self.d, details.ASK, {})["COSTA - Dimension.mp3"]["missing"], ["cover", "genre"])

    def test_the_songs_own_soundcloud_page_counts_a_near_length_but_not_another_one(self):
        wants = [("COSTA", "The Sweet Escape (COSTA REMIX)")]
        own = {"title": "The Sweet Escape (COSTA REMIX)", "artist": "COSTA", "length": 185.9, "source": "SoundCloud",
               "checks": "unsure"}
        self.assertTrue(details.trusted(own, wants, 192.0))
        self.assertFalse(details.trusted({**own, "length": 3267.5}, wants, 34.0))  # (a preview of a whole mix)
        self.assertFalse(details.trusted({**own, "source": "MusicBrainz"}, wants, 192.0))

    def test_two_trusted_candidates_that_are_other_songs_write_nothing(self):
        self.put("A - B.mp3")
        a = {"title": "B", "artist": "A", "year": "2020", "length": 3.0, "source": "Apple Music", "checks": "pass"}
        self.ask("A - B.mp3", a, {**a, "title": "B (Other Song)", "artist": "Z", "source": "MusicBrainz"})
        with mock.patch.object(details, "_by_name", lambda p, m: {}):
            self.assertEqual(details.adopt(self.d, self.src), 0)

    def test_an_empty_title_and_artist_come_from_the_file_name(self):
        path = self.put("Know Good - Hold On.mp3")
        self.ask("Know Good - Hold On.mp3")
        details.adopt(self.d, self.src)
        self.assertNotIn("title", details.missing(path))
        self.assertNotIn("artist", details.missing(path))
        log = details._load(self.d, details.LOG, [])
        self.assertEqual({(e["field"], e["new"], e["source"]) for e in log},
                         {("title", "Hold On", "the file name"), ("artist", "Know Good", "the file name")})

    def test_nothing_is_written_while_a_lookup_is_at_it(self):
        path = self.put("Know Good - Hold On.mp3")
        self.ask("Know Good - Hold On.mp3")
        import fcntl
        with open(os.path.join(self.d, ".details.lock"), "w") as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            self.assertEqual(details.adopt(self.d, self.src), 0)
        self.assertIn("title", details.missing(path))
        self.assertEqual(details.adopt(self.d, self.src), 1)

    def test_a_file_name_that_is_a_track_number_or_disagrees_names_no_one(self):
        self.put("01 - Intro.mp3")
        self.assertEqual(details._by_name(os.path.join(self.src, "01 - Intro.mp3"), ["artist", "title"]), {})
        p = self.put("Song - Someone Remix.mp3")
        details._write(p, {"title": "Song - Someone Remix"})
        self.assertEqual(details._by_name(p, ["artist"]), {})  # (its title says the name holds no artist)
        p = self.put("Know Good - Hold On.mp3")
        details._write(p, {"title": "Hold On"})
        self.assertEqual(details._by_name(p, ["artist"]), {"artist": ("Know Good", "the file name")})

    def test_details_you_undid_are_never_written_again_by_themselves(self):
        path = self.put("Know Good - Hold On.mp3")
        self.ask("Know Good - Hold On.mp3")
        asks = details._load(self.d, details.ASK, {})
        asks["Know Good - Hold On.mp3"]["undone"] = True
        details._save(self.d, details.ASK, asks)
        self.assertEqual(details.adopt(self.d, self.src), 0)
        self.assertIn("title", details.missing(path))
        rels = ["Know Good - Hold On.mp3"]
        details.save(self.d, {"auto": True, "seen": [os.path.splitext(r)[0] for r in rels]})
        got = []
        with mock.patch.object(details, "have", lambda d: set(rels)), \
                mock.patch.object(details, "fill", lambda d, s, r: got.extend(r) or {"filled": 0}):
            details.auto(self.d, self.src, rels)
        self.assertEqual(got, [])

    def test_a_compilations_year_and_cover_are_not_the_songs(self):
        self.put("COSTA - Dimension.mp3")
        self.ask("COSTA - Dimension.mp3", {"title": "Dimension", "artist": "COSTA", "album": "Best of 2025",
                                           "year": "2025", "length": 3.0, "source": "Apple Music", "genre": "",
                                           "cover": "http://x/c.jpg", "checks": "pass", "compilation": True})
        fetched = []
        with mock.patch.object(details, "_image", lambda url: fetched.append(url)):
            details.adopt(self.d, self.src)
        self.assertIn("year", details.missing(os.path.join(self.src, "COSTA - Dimension.mp3")))
        self.assertEqual(fetched, [])

    def test_a_song_looked_up_lately_does_not_hold_up_the_rest(self):
        for i in range(30):
            self.put(f"Old - Song {i}.mp3", 1)
        rels = sorted(os.listdir(self.src))
        for r in rels[:25]:
            self.ask(r)  # (nothing found, just now)
        details.save(self.d, {"auto": True, "seen": [os.path.splitext(r)[0] for r in rels]})
        got = []
        with mock.patch.object(details, "adopt", lambda d, s: 0), \
                mock.patch.object(details, "fill", lambda d, s, r: got.extend(r) or {"filled": 0}):
            details.auto(self.d, self.src, rels)
        self.assertEqual(got, rels[25:])

    def test_auto_looks_up_older_songs_too_a_few_at_a_time(self):
        for i in range(30):
            self.put(f"Old - Song {i}.mp3", 1)
        rels = sorted(os.listdir(self.src))
        details.save(self.d, {"auto": True, "seen": [os.path.splitext(r)[0] for r in rels]})
        got = []
        with mock.patch.object(details, "fill", lambda d, s, r: got.extend(r) or {"filled": 0}):
            details.auto(self.d, self.src, rels)
        self.assertEqual(len(got), details.OLD_MAX)


class Genre(unittest.TestCase):
    def test_a_song_no_label_places_takes_its_makers_genre_when_they_agree(self):
        songs = [song("1", "COSTA", "One", ["Dubstep"], "SoundCloud"), song("2", "COSTA", "Two", ["Dubstep"], "the file"),
                 song("3", "X", "Three (COSTA RMX)", ["Dubstep"], "SoundCloud"),
                 song("4", "COSTA", "Dimension"), song("5", "Y", "Selena (COSTA Remix)"),
                 song("6", "Nobody", "Alone"),
                 song("7", "Mixed", "a", ["House"], "SoundCloud"), song("8", "Mixed", "b", ["Trap"], "SoundCloud"),
                 song("9", "Mixed", "c")]
        self.assertEqual(genres.by_artist(songs), {"4": "Dubstep", "5": "Dubstep"})

    def test_a_guess_never_counts_as_a_vote(self):
        songs = [song("1", "A", "x", ["Trap"], genres.ARTIST), song("2", "A", "y", ["Trap"], genres.ARTIST), song("3", "A", "z")]
        self.assertEqual(genres.by_artist(songs), {})


class Chips(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(app, "DIR", self.d)
        p.start()
        self.addCleanup(p.stop)

    def test_to_convert_follows_lossless_songs_become(self):
        rec = {"auto": True, "skip": {}}
        with open(os.path.join(self.d, mp3.REC), "w") as f:
            json.dump({"on": True, "to": "mp3", "skip": {"b.flac": "another file by that name is already an MP3"}}, f)
        turn = app.to_convert(rec)
        self.assertTrue(turn("a.flac") and turn("a.wav"))
        self.assertFalse(turn("b.flac") or turn("a.mp3"))
        with open(os.path.join(self.d, mp3.REC), "w") as f:
            json.dump({"on": False}, f)
        self.assertTrue(app.to_convert(rec)("a.flac"))
        self.assertFalse(app.to_convert(rec)("a.wav"))  # (AIFF: only FLACs are turned)
        self.assertFalse(app.to_convert({"auto": False, "skip": {}})("a.flac"))  # left as they are

    def test_the_page_counts_only_what_needs_you(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8") as f:
            page = f.read()
        todo = page[page.index("const TODO = "):page.index("let saidAt")]
        self.assertIn("s.low && !s.better", todo)
        self.assertIn("!!s.convert", todo)
        self.assertIn("includes('cover') && !s.none", todo)
        self.assertIn("f === 'title' || f === 'artist'", todo)
        self.assertNotIn("'FLAC'", todo)


class Better(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.asked = []
        lib = [song("low.mp3", "COSTA", "Too Close", key="file:low.mp3", length=180),
               song("ok.mp3", "A", "B", key="file:ok.mp3", length=180),
               song("stop.mp3", "C", "D", key="file:stop.mp3", length=180),
               song("fine.mp3", "E", "F", key="file:fine.mp3", length=180)]
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "soulseek_ready", lambda: True),
                  mock.patch.dict(app.EDITION, {"downloads": True}), mock.patch.object(dj, "library", lambda d, s: lib),
                  mock.patch.object(app, "low_song", lambda s: s["rel"] != "fine.mp3"),
                  mock.patch("okmark.rels", lambda d: {"ok.mp3"}),
                  mock.patch.object(app, "search_again", lambda new=True: self.asked.append(1)),
                  mock.patch.dict(app._better, {"at": 0.0})):
            p.start()
            self.addCleanup(p.stop)
        with open(os.path.join(self.d, app.BETTER_OFF), "w") as f:
            f.write("stop.mp3\n")

    def test_a_song_below_gig_quality_gets_a_better_copy_looked_for_by_itself(self):
        self.assertEqual(app.better_all(now=10_000), 1)
        rows = app.friend.wanted(self.d)
        self.assertEqual([(r[1], r[6]) for r in rows], [("better:low.mp3", "low.mp3")])
        self.assertEqual(self.asked, [1])
        self.assertEqual(app.better_all(now=10_000 + app.BETTER_EVERY + 1), 0)  # (already looked for: once)
        self.assertEqual(len(app.friend.wanted(self.d)), 1)

    def test_at_most_every_ten_minutes(self):
        app.better_all(now=10_000)
        with mock.patch.object(dj, "library", lambda d, s: self.fail("looked again too soon")):
            self.assertEqual(app.better_all(now=10_000 + 60), 0)


if __name__ == "__main__":
    unittest.main()
