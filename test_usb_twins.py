"""Songs twice on the USB (usb_twins.py): which ones are the same recording, which stay, the merge someone asks for and
its Undo. A made-up USB in a temp folder, sound made by ffmpeg; never a real USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usb_twins"""
import os, sqlite3, subprocess, unittest, wave
from unittest import mock

import engine, health, serato, swap, usb_dedupe, usb_twins, usbsongs
import test_usb_dedupe as base

try:
    import numpy as np
except ImportError:
    np = None
OURS, HIS = "/SoundCloud Sync/Artist - Song.mp3", "/Contents/Artist/1405 - Song.mp3"
RUN = subprocess.run


def sound(seed=1, secs=20):
    """Made-up music, the same for the same seed: a bass line, hats and a pad, never the same twice in a song."""
    r = np.random.default_rng(seed)
    t = np.arange(int(secs * 22050)) / 22050
    out = np.zeros(len(t))
    for i in range(int(secs * 4)):
        a, b = int(i * 22050 / 4), int((i + 1) * 22050 / 4)
        out[a:b] += np.sin(2 * np.pi * r.uniform(60, 900) * t[a:b]) + 0.5 * r.normal(size=b - a) * np.exp(-8 * (t[a:b] - t[a]))
    return out / np.abs(out).max() * 0.7


def saved(path, x, rate="192k", **tags):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path + ".wav", "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes((x * 32000).astype("<i2").tobytes())
    RUN([swap.ffmpeg(), "-v", "error", "-nostdin", "-y", "-i", path + ".wav", "-ar", "44100", "-b:a", rate,
         *(y for k, v in tags.items() for y in ("-metadata", f"{k}={v}")), path], check=True, capture_output=True)
    os.remove(path + ".wav")


class Names(unittest.TestCase):
    def one(self, title, artist="Artist"):
        return {"rel": f"{artist} - {title}.mp3", "title": title, "artist": artist}

    def test_the_same_song_in_another_version_is_another_song(self):
        a = self.one("Song")
        self.assertTrue(usb_twins.agree(a, self.one("Song")))
        self.assertTrue(usb_twins.agree(a, self.one("Song [Free Download]")))
        for other in ("Song (VIP)", "Song (Someone Remix)", "Song (Someone Mashup)", "Song (Extended Mix)", "Song 2",
                      "Song (Live)", "Song (Instrumental)"):
            self.assertFalse(usb_twins.agree(a, self.one(other)), other)
        self.assertFalse(usb_twins.agree(self.one("Song (One Remix)"), self.one("Song (Two Remix)")))

    def test_a_tempo_that_differs_says_why(self):
        self.assertEqual(usb_twins.tempos((140, 0), (70, 1)), "")
        self.assertEqual(usb_twins.tempos((140, 0), (140.1, 1)), "")
        self.assertTrue(usb_twins.tempos((140, 0), (128, 0)))
        self.assertTrue(usb_twins.tempos((140, 0), None))
        self.assertTrue(usb_twins.tempos(None, (140, 0)))


@unittest.skipUnless(base.HAVE_RB and np and swap.ffmpeg(), "needs the analyser's Python and ffmpeg")
class Twins(unittest.TestCase):
    rb, made, all_now, older_now = (getattr(base.Dedupe, x) for x in ("rb", "made", "all_now", "older_now"))

    def setUp(self):
        for name, to in (("ONE", OURS), ("TWO", HIS)):
            p = mock.patch.object(base, name, to)
            p.start()
            self.addCleanup(p.stop)
        base.Dedupe.setUp(self)
        p = mock.patch.object(usb_dedupe.subprocess, "run", lambda cmd, *a, **k: mock.Mock(returncode=1)  # (no Engine DJ)
                              if "pgrep" in str(cmd[0]) else RUN(cmd, *a, **k))
        p.start()
        self.addCleanup(p.stop)
        for what in ("usbroles.guard", "usb_ask.ready"):
            p = mock.patch(what, lambda *a, **k: True)
            p.start()
            self.addCleanup(p.stop)
        self.crate = os.path.join(self.usb, "SoundCloud Sync")
        self.x = sound()
        saved(self.usb + OURS, self.x, "320k", title="Song", artist="Artist")
        saved(self.usb + HIS, self.x, "128k", title="Song", artist="Artist", comment="bought there")
        self.made()
        with sqlite3.connect(self.mdb) as con:  # (no cue on either, in any library)
            con.execute("UPDATE PerformanceData SET quickCues = NULL")
        con.close()
        self.rb("INSERT INTO artist (artist_id, name) VALUES (1, 'Artist')")
        self.rb("UPDATE content SET artist_id_artist = 1, length = 20 WHERE content_id IN (1, 2)")

    def find(self, **kw):
        songs = [os.path.join(r, f) for r, _, fs in os.walk(self.usb) for f in fs if f.endswith((".mp3", ".flac"))
                 and ".Trashes" not in r]
        kw.setdefault("same", [])
        kw.setdefault("listed", lambda p: True)
        return usb_twins.find(self.dir, self.usb, self.crate, songs, tool=swap.ffmpeg(), **kw)

    def merge(self, shown=None, **kw):
        """Merge pressed on the row as it is (shown: as it was)."""
        return usb_twins.merge(self.dir, self.usb, shown or usb_twins.view(self.dir, self.usb) or
                               {"usb": usbsongs.ident(self.usb), "sure": []}, **kw)

    def test_another_encode_of_the_same_recording_is_found_and_only_offered(self):
        before = self.all_now()
        rec = self.find()
        self.assertEqual([(p["extra"], p["keeper"], p["how"]) for p in rec["pairs"]], [(HIS, OURS, "sound")])
        self.assertEqual((rec["left"], rec["todo"]), ([], 0))
        self.assertEqual(self.all_now(), before)
        self.assertTrue(os.path.isfile(self.usb + HIS))
        with mock.patch.object(usb_twins, "listen", side_effect=AssertionError("listened to again")):
            self.assertEqual(len(self.find()["pairs"]), 1)

    def test_a_late_start_is_measured_a_longer_song_or_another_mix_of_the_same_length_is_not_the_same(self):
        pcm = lambda x: x[::2] * 1000
        x, n = self.x, len(self.x)
        late = np.concatenate([np.zeros(1102), x])[:n]
        self.assertGreater(usb_twins.proof(pcm(x), pcm(late)), 0.95)
        self.assertEqual(usb_twins.proof(pcm(x), pcm(np.concatenate([x, x[:22050]]))), 0.0)
        mashup = x + 0.6 * sound(2) * (np.arange(n) > n // 2)  # (the same start, then someone else's song over it)
        self.assertLess(usb_twins.proof(pcm(x), pcm(mashup)), usb_twins.SAME)
        vip = x.copy()
        vip[n // 2:n // 2 + 22050] = sound(3)[:22050]  # (one bar changed)
        self.assertLess(usb_twins.proof(pcm(x), pcm(vip)), usb_twins.SAME)

    def test_one_word_muted_is_another_version_however_loud_the_music(self):
        r, pcm, x = 22050, lambda x: x[::2] * 1000, sound(secs=60)
        t = np.arange(len(x)) / r
        voice = np.sin(2 * np.pi * (300 + 40 * np.sin(2 * np.pi * 5 * t)) * t)
        voice *= np.sqrt((x ** 2).mean() / (voice ** 2).mean())
        for db, secs in ((-4, 0.47), (-7, 0.47), (-10, 0.47), (-7, 0.3), (-10, 0.3)):
            full = x + voice * 10 ** (db / 20)
            clean, a = full.copy(), int(18.13 * r)
            clean[a:a + int(secs * r)] = x[a:a + int(secs * r)]
            late = np.concatenate([np.zeros(550), clean])[:len(x)]
            for one, other in ((full, clean), (clean, full), (full, late)):
                with self.subTest(f"{db} dB, {secs} s"):
                    self.assertLess(usb_twins.proof(pcm(one), pcm(other)), usb_twins.SAME)
            self.assertGreater(usb_twins.proof(pcm(full), pcm(np.concatenate([np.zeros(550), full])[:len(x)])), 0.95)

    def test_a_mashup_or_vip_with_the_same_name_and_length_stays(self):
        n = len(self.x)
        for other in (self.x + 0.6 * sound(2) * (np.arange(n) > n // 2), sound(4)):
            saved(self.usb + HIS, other / np.abs(other).max() * 0.7, "128k", title="Song", artist="Artist")
            rec = self.find()
            self.assertEqual((rec["pairs"], rec["left"]), ([], []))

    def test_merged_in_every_library_no_playlist_place_lost_and_undo_puts_it_all_back(self):
        before, bytes_ = self.all_now(), self.read(HIS)
        self.find()
        steps = []
        got = self.merge(step=lambda *a: steps.append(a))
        self.assertEqual((got, steps), ({"n": 1, "left": [], "why": ""}, [(1, 1)]))
        self.assertFalse(os.path.exists(self.usb + HIS))
        now = self.all_now()
        self.assertEqual([(l, c) for l, c, _ in now["lists"]], [(1, 1), (2, 1), (2, 9)])  # (both lists still have it)
        self.assertEqual(now["order"], ["../Contents/Other.mp3", ".." + OURS])  # (both were in it: one stays, in its place)
        self.assertEqual(now["crate"], serato.crate([OURS.lstrip("/"), "Contents/Other.mp3"]))
        self.assertEqual(now["older"][1], {1: [1], 2: [1, 9]})
        self.assertEqual(usb_twins.view(self.dir, self.usb), {"n": 0, "new": 0, "names": [], "extras": [], "left": [],
                                                              "cut": [], "undo": 1, "bytes": 0, "sure": [],
                                                              "usb": usbsongs.ident(self.usb)})
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
        self.assertEqual(self.all_now(), before)
        self.assertEqual(self.read(HIS), bytes_)
        self.assertEqual({k: usb_twins.view(self.dir, self.usb)[k] for k in ("n", "new", "undo")},
                         {"n": 1, "new": 0, "undo": 0})  # (offered still, never brought up again)
        self.assertEqual(self.find()["kept"], [HIS])
        self.assertEqual(self.merge()["n"], 1)

    def read(self, rel):
        with open(self.usb + rel, "rb") as f:
            return f.read()

    def stays(self, why):
        before, rec = self.all_now(), self.find()
        self.assertEqual((rec["pairs"], [(p["extra"], p["why"]) for p in rec["left"]]), ([], [(HIS, why)]))
        self.assertEqual((self.merge()["n"], self.all_now()), (0, before))

    def test_a_copy_with_cues_of_its_own_stays(self):
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (2, 1, 1000)")
        self.stays("it has cues of its own")

    def other_kind(self, ext, *how):
        """His copy as another kind of file, listed so everywhere."""
        now = HIS[:-4] + ext
        RUN([swap.ffmpeg(), "-v", "error", "-nostdin", "-y", "-i", self.usb + HIS, "-map_metadata", "0", *how, self.usb + now],
            check=True, capture_output=True)
        os.remove(self.usb + HIS)
        self.rb("UPDATE content SET path = :p WHERE content_id = 2", p=now)
        with sqlite3.connect(self.mdb) as con:
            con.execute("UPDATE Track SET path = '..' || ? WHERE id = 2", (now,))
        con.close()
        return now

    def test_serato_cues_in_a_kind_the_crate_doesnt_read_keep_the_copy_and_none_at_all_let_it_go(self):
        from mutagen.flac import FLAC
        from mutagen.mp4 import MP4, MP4FreeForm
        for ext, cued, how in ((".flac", False, ()), (".flac", True, ()), (".m4a", False, ("-c:a", "aac", "-b:a", "128k")),
                               (".m4a", True, ("-c:a", "aac", "-b:a", "128k"))):
            with self.subTest(f"{ext} {cued}"):
                self.setUp()
                his = self.other_kind(ext, *how)
                if cued:
                    f = (FLAC if ext == ".flac" else MP4)(self.usb + his)
                    if ext == ".flac":
                        f["SERATO_MARKERS_V2"] = "YXBwbGljYXRpb24="
                    else:
                        f["----:com.serato.dj:markersv2"] = [MP4FreeForm(b"YXBwbGljYXRpb24=")]
                    f.save()
                own = [[self.usb + OURS, self.usb + his]]
                before = self.all_now()
                with mock.patch.object(usb_twins, "listen", lambda *a: [1.0, False]):
                    rec = usb_twins.find(self.dir, self.usb, self.crate, own[0], tool=swap.ffmpeg(), same=[], listed=lambda p: True)
                if cued:
                    self.assertEqual((rec["pairs"], [(p["extra"], p["why"]) for p in rec["left"]]), ([], [(his, usb_dedupe.UNREAD)]))
                    self.assertEqual((self.merge()["n"], self.all_now()), (0, before))
                    self.assertTrue(os.path.isfile(self.usb + his))
                else:
                    self.assertEqual(([p["extra"] for p in rec["pairs"]], rec["left"]), ([his], []))
                    self.assertEqual(self.merge()["n"], 1)

    def test_a_kind_nobody_knows_or_a_flac_named_mp3_counts_as_unread(self):
        from mutagen.flac import FLAC
        flac = self.other_kind(".flac")
        named = self.usb + HIS
        os.rename(self.usb + flac, named)
        f = FLAC(named)
        f["SERATO_MARKERS_V2"] = "YXBwbGljYXRpb24="
        f.save()
        self.assertEqual(usb_dedupe.serato_own(named), (usb_dedupe.UNSURE, True))
        with open(self.usb + "/song.wma", "wb") as f:
            f.write(b"0&\xb2u" + bytes(400))
        self.assertEqual(usb_dedupe.serato_own(self.usb + "/song.wma"), (usb_dedupe.UNSURE, True))

    def test_another_rating_or_colour_than_the_crates_copy_stays_an_empty_one_is_filled(self):
        self.rb("UPDATE content SET rating = 5 WHERE content_id = 1")  # (his has 3)
        self.stays("the copies have different ratings")
        self.rb("UPDATE content SET rating = 0, color_id = 2 WHERE content_id = 1")
        self.rb("UPDATE content SET color_id = 4 WHERE content_id = 2")
        self.stays("the copies have different colours")
        self.rb("UPDATE content SET color_id = 0 WHERE content_id = 1")
        self.assertEqual((len(self.find()["pairs"]), self.merge()["n"]), (1, 1))
        self.assertEqual(self.rb("SELECT rating, color_id FROM content WHERE content_id = 1"), [(3, 4)])

    def test_a_rating_given_after_it_was_found_keeps_it(self):
        self.find()
        self.rb("UPDATE content SET rating = 5 WHERE content_id = 1")
        self.assertEqual(self.merge(), {"n": 0, "left": [["Artist - Song", "the copies have different ratings"]], "why": ""})
        self.assertTrue(os.path.isfile(self.usb + HIS))

    def test_a_song_colour_of_seratos_own_isnt_lost(self):
        from mutagen.id3 import GEOB, ID3
        def colour(rel, rgb):
            tags = ID3(self.usb + rel)
            tags.delall("GEOB:" + serato.MARKERS)
            tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=serato.MARKERS,
                          data=serato._blob([("COLOR", b"\x00" + bytes.fromhex(rgb)), ("BPMLOCK", b"\x00")])))
            tags.save(self.usb + rel)
        colour(HIS, "ffffff")
        self.assertEqual(len(self.find()["pairs"]), 1)
        colour(HIS, "cc0044")
        self.stays("the copies have different colours")
        colour(OURS, "cc0044")
        self.assertEqual(len(self.find()["pairs"]), 1)

    def test_a_copy_with_engine_cues_stays(self):
        with sqlite3.connect(self.mdb) as con:
            con.execute("UPDATE PerformanceData SET quickCues = x'01'")
        con.close()
        self.stays("it has cues of its own")

    def test_cues_made_after_it_was_found_keep_it(self):
        self.find()
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (2, 1, 1000)")
        before = self.all_now()
        self.assertEqual(self.merge(),
                         {"n": 0, "left": [["Artist - Song", "it has cues of its own"]], "why": ""})
        self.assertEqual(self.all_now(), before)
        self.assertTrue(os.path.isfile(self.usb + HIS))
        self.assertEqual(usb_twins.view(self.dir, self.usb)["left"], [["Artist - Song", "it has cues of its own"]])

    def test_a_song_replaced_after_it_was_found_stays(self):
        self.find()
        saved(self.usb + HIS, sound(5), "128k", title="Song", artist="Artist")
        self.assertEqual([w for _, w in self.merge()["left"]], ["it changed since the last check"])

    def test_a_grid_the_crates_copy_lacks_or_with_another_tempo_stays(self):
        grid = lambda bpm: usb_dedupe_grid(bpm)
        real = usb_dedupe.look

        def look(decks, p):
            out = real(decks, p)
            return out | {"grid": grid(150 if p.endswith(HIS) else mine) if p.endswith(HIS) or mine else b""}
        for mine, why in ((0, "only it has a beat grid"), (140, "its beat grid has another tempo")):
            with mock.patch.object(usb_dedupe, "look", look):
                self.stays(why)
        mine = 75
        with mock.patch.object(usb_dedupe, "look", look):
            self.assertEqual(len(self.find()["pairs"]), 1)

    def test_a_grid_changed_in_rekordbox_more_than_his_others_stays(self):
        for i in range(20, 24):
            self.rb("INSERT INTO content (content_id, title, path, analysisDataUpdateCount) VALUES (:i, 'x', :p, 3)",
                    i=i, p=f"/Contents/{i}.mp3")
        self.rb("UPDATE content SET analysisDataUpdateCount = 3")
        self.assertEqual(len(self.find()["pairs"]), 1)
        self.rb("UPDATE content SET analysisDataUpdateCount = 5 WHERE content_id = 2")
        self.stays("its beat grid was changed in rekordbox")

    def test_a_copy_with_better_sound_stays(self):
        saved(self.usb + OURS, self.x, "128k", title="Song", artist="Artist")
        saved(self.usb + HIS, self.x, "320k", title="Song", artist="Artist")
        self.stays("it has better sound")

    def test_a_song_one_library_lists_only_as_the_older_copy_stays(self):
        with sqlite3.connect(self.mdb) as con:
            con.execute("DELETE FROM PlaylistEntity WHERE trackId = 1")
            con.execute("DELETE FROM Track WHERE id = 1")
        con.close()
        self.stays("Engine DJ lists only this copy")

    def test_the_very_same_sound_needs_no_name_and_no_ffmpeg(self):
        self.rb("UPDATE content SET title = 'track 07' WHERE content_id = 2")
        songs = [self.usb + OURS, self.usb + HIS]
        rec = usb_twins.find(self.dir, self.usb, self.crate, songs, lambda p: True, [sorted(songs)], "")
        self.assertEqual([(p["extra"], p["keeper"], p["how"]) for p in rec["pairs"]], [(HIS, OURS, "same")])

    def test_a_copy_no_library_lists_or_one_kept_as_undone_is_never_brought_up(self):
        songs = [self.usb + OURS, self.usb + HIS]
        self.assertEqual(usb_twins.find(self.dir, self.usb, self.crate, songs, lambda p: p.endswith(OURS), [songs],
                                        swap.ffmpeg())["pairs"], [])
        self.assertIsNone(usb_twins.view(self.dir, self.usb))

    def test_nothing_is_written_with_a_deck_app_open_or_on_another_stick(self):
        self.find()
        before = self.all_now()
        with mock.patch("rekordbox_usb.running", lambda: True):
            got = self.merge()
        self.assertTrue(got["why"] and not got["n"])
        with mock.patch("usbroles.guard", lambda *a, **k: False):
            self.assertTrue(self.merge()["why"] and usb_twins.undo(self.dir, self.usb)["why"])
        self.assertEqual(self.merge(usb_twins.view(self.dir, self.usb) | {"usb": "another"})["why"], "this is another USB now")
        self.assertEqual(self.all_now(), before)
        self.assertEqual(usb_twins.view(self.dir, self.usb)["n"], 1)

    # ---- his own songs twice with the very same sound, in the same press ----

    A, B = "/Contents/B/1405 - Mine.mp3", "/Contents/B/1665 - Mine.mp3"

    def his_own(self):
        """Two of his own with the very same sound, only a tag apart: B is in "Peak" and in Engine's list with cues in
        Engine, A has a hot cue in rekordbox and stays."""
        for rel, note in ((self.A, "one"), (self.B, "two")):
            saved(self.usb + rel, sound(7), "192k", title="Mine", artist="B", comment=note)
            os.utime(self.usb + rel, (1.7e9, 1.7e9))
        for i, rel, stars in ((3, self.A, 0), (4, self.B, 5)):
            self.rb("INSERT INTO content (content_id, title, path, rating, length, color_id) VALUES (:i, 'Mine', :p, :r, 20, 0)",
                    i=i, p=rel, r=stars)
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (3, 1, 1000)")
        self.rb("INSERT INTO playlist_content VALUES (2, 4, 3)")
        con = sqlite3.connect(self.mdb)
        con.execute("INSERT INTO Track (id, path, filename) VALUES (4, '..' || ?, 'd'), (5, '..' || ?, 'e')", (self.A, self.B))
        con.execute("INSERT INTO PlaylistEntity (id, listId, trackId, databaseUuid, nextEntityId, membershipReference) "
                    "VALUES (4, 1, 5, 'u-1', 0, 0)")
        con.execute("UPDATE PlaylistEntity SET nextEntityId = 4 WHERE id = 3")
        con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (5, x'05')")
        con.commit()
        con.close()
        return [[self.usb + self.A, self.usb + self.B]]

    def on_it(self):
        return {os.path.join(r, f)[len(self.usb):]: self.read(os.path.join(r, f)[len(self.usb):])
                for r, _, fs in os.walk(self.usb) for f in fs if f.endswith(".mp3") and ".Trashes" not in r}

    def test_one_press_merges_both_kinds_and_one_undo_puts_it_all_back(self):
        own = self.his_own()
        before, files = self.all_now(), self.on_it()
        rec = self.find(same=own, own=own)
        self.assertEqual({(p["extra"], p["keeper"], p["how"]) for p in rec["pairs"]},
                         {(HIS, OURS, "sound"), (self.B, self.A, "copy")})
        self.assertEqual((self.all_now(), self.on_it()), (before, files))  # (found: nothing moved, nothing written)
        view = usb_twins.view(self.dir, self.usb)
        self.assertEqual((view["n"], view["bytes"]), (2, len(files[HIS]) + len(files[self.B])))
        self.assertEqual(self.merge(), {"n": 2, "left": [], "why": ""})
        self.assertEqual(set(self.on_it()), {OURS, self.A})
        now = self.all_now()
        self.assertEqual([(l, c) for l, c, _ in now["lists"]], [(1, 1), (2, 1), (2, 9), (2, 3)])
        self.assertEqual(now["order"], ["../Contents/Other.mp3", ".." + OURS, ".." + self.A])
        self.assertEqual([t[2:4] for t in now["tracks"] if t[0].endswith(self.A)], [(None, b"\x05")])
        self.assertEqual(self.rb("SELECT rating FROM content WHERE content_id = 3"), [(5,)])
        self.assertEqual(usb_twins.view(self.dir, self.usb)["undo"], 2)
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 2, "gone": 0, "why": ""})
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    def test_only_what_the_confirm_showed_is_touched(self):
        self.find()
        shown = usb_twins.view(self.dir, self.usb)
        own = self.his_own()
        self.find(same=own, own=own)  # (a sync ran meanwhile and found one more)
        self.assertEqual(usb_twins.view(self.dir, self.usb)["n"], 2)
        self.assertEqual(self.merge(shown), {"n": 1, "left": [], "why": ""})
        self.assertEqual(set(self.on_it()), {OURS, self.A, self.B})
        before = self.all_now()
        self.assertEqual(self.merge(shown), {"n": 0, "left": [], "why": "the list changed: look at it again"})
        self.assertEqual((usb_twins.view(self.dir, self.usb)["n"], self.all_now()), (1, before))

    def test_a_pair_that_turned_round_or_changed_since_waits_for_the_next_confirm(self):
        own = self.his_own()
        self.find(same=own, own=own)
        shown = usb_twins.view(self.dir, self.usb)
        os.utime(self.usb + self.B, (1.8e9, 1.8e9))
        self.rb("DELETE FROM cue")
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (4, 1, 1000)")
        self.find(same=own, own=own)
        self.assertEqual({p["extra"] for p in usb_twins.record(self.dir, self.usb)["pairs"]}, {HIS, self.A})
        self.assertEqual(self.merge(shown)["n"], 1)
        self.assertTrue({self.A, self.B} <= set(self.on_it()))

    def test_his_own_changed_after_it_was_found_stays_the_rest_goes(self):
        own = self.his_own()
        for how in ("another song", "same size and time", "cues on it"):
            with self.subTest(how):
                self.find(same=own, own=own)
                old = self.read(self.B)
                if how == "another song":
                    saved(self.usb + self.B, sound(8), "192k", title="Mine", artist="B")
                elif how == "same size and time":  # (only its sound tells)
                    with open(self.usb + self.B, "r+b") as f:
                        f.seek(len(old) // 2)
                        f.write(bytes(b ^ 255 for b in old[len(old) // 2:len(old) // 2 + 40]))
                    os.utime(self.usb + self.B, (1.7e9, 1.7e9))
                else:
                    self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (4, 1, 5000)")
                got = self.merge()
                self.assertEqual([w for _, w in got["left"]], ["the copies hold different cues" if how == "cues on it" else
                                                               "it changed since the last check"])
                self.assertEqual(got["n"], 1 if how == "another song" else 0)  # (the other one went the first time)
                self.assertTrue({self.A, self.B} <= set(self.on_it()))
                self.assertEqual(self.rb("SELECT content_id FROM playlist_content WHERE playlist_id = 2 ORDER BY sequenceNo"),
                                 [(1,), (9,), (4,)])
                with open(self.usb + self.B, "wb") as f:
                    f.write(old)
                os.utime(self.usb + self.B, (1.7e9, 1.7e9))

    def test_two_of_his_own_with_different_cues_are_listed_once_and_stay(self):
        own = self.his_own()
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (4, 1, 5000)")
        for _ in range(2):
            rec = self.find(same=own, own=own)
        self.assertEqual([(p["extra"], p["why"]) for p in rec["left"]], [(self.B, "the copies hold different cues")])
        self.assertEqual([p["extra"] for p in rec["pairs"]], [HIS])

    def test_the_crates_own_second_copy_goes_with_the_same_press(self):
        import shutil
        extra = self.usb + "/SoundCloud Sync/EDM/Artist - Song.mp3"
        os.makedirs(os.path.dirname(extra))
        shutil.copy2(self.usb + OURS, extra)
        before, files = self.all_now(), self.on_it()
        rec = self.find(spare=[(extra, self.usb + OURS)], listed=lambda p: p != extra)
        self.assertEqual({p["how"] for p in rec["pairs"]}, {"sound", "spare"})
        self.assertEqual(self.merge()["n"], 2)
        self.assertEqual(set(self.on_it()), {OURS})
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 2)
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    def test_only_the_press_ever_merges_on_a_usb(self):
        import glob
        used = lambda what: {os.path.basename(p) for p in glob.glob(os.path.join(base.HERE, "*.py"))
                             if not os.path.basename(p).startswith("test_") and what in open(p).read()}
        self.assertEqual(used("usb_dedupe.merge(") | used("ud.merge("), {"usb_twins.py"})
        self.assertEqual(used("usb_twins.merge("), set())
        self.assertEqual(used('"usb_twins.py"'), {"app.py"})  # (the button's own process: app.twins_post)

    def test_three_of_the_same_given_different_cues_since_all_stay(self):
        C = "/Contents/B/1777 - Mine.mp3"
        own = self.his_own()
        saved(self.usb + C, sound(7), "192k", title="Mine", artist="B", comment="three")
        os.utime(self.usb + C, (1.7e9, 1.7e9))
        own[0].append(self.usb + C)
        self.rb("DELETE FROM cue")
        self.rb("INSERT INTO content (content_id, title, path, length) VALUES (6, 'Mine', :p, 20)", p=C)
        con = sqlite3.connect(self.mdb)
        con.execute("INSERT INTO Track (id, path, filename) VALUES (6, '..' || ?, 'f')", (C,))
        con.execute("DELETE FROM PerformanceData")
        con.commit()
        rec = self.find(same=own, own=own)
        two = [p["extra"] for p in rec["pairs"] if p["how"] == "copy"]
        self.assertEqual(len(two), 2)
        ids = {self.A: 4, self.B: 5, C: 6}
        for n, e in enumerate(two):  # (each alone could go: the one that stays has no cue)
            con.execute("INSERT INTO PerformanceData (trackId, quickCues) VALUES (?, ?)", (ids[e], bytes([n + 1])))
        con.commit()
        con.close()
        got = self.merge()
        self.assertEqual((got["n"], [w for _, w in got["left"]]), (1, ["the copies hold different cues"] * 2))
        self.assertTrue({self.A, self.B, C} <= set(self.on_it()))

    def killed(self, moved, shown=None):
        """Merge pressed, and The Crate killed (no clean-up runs) just before its first file moved, or just after."""
        import usb_tidy
        real = usb_tidy.trash

        def trash(*a, **k):
            if moved:
                real(*a, **k)
            os._exit(9)
        pid = os.fork()
        if not pid:
            try:
                with mock.patch.object(usb_tidy, "trash", trash):
                    self.merge(shown)
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 9)

    def test_killed_on_the_way_its_undo_is_on_the_page_and_puts_it_all_back(self):
        self.find()
        before, files = self.all_now(), self.on_it()
        for moved in (False, True):
            with self.subTest(moved=moved):
                self.killed(moved)
                self.assertNotEqual(self.all_now(), before)  # (the libraries were written by then)
                self.assertEqual(os.path.isfile(self.usb + HIS), not moved)
                self.assertEqual(usb_twins.view(self.dir, self.usb)["undo"], 1)
                self.assertEqual(len(usb_dedupe.standing(self.dir, self.usb, clear=True)), 1)  # (the next check)
                self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
                self.assertEqual((self.all_now(), self.on_it()), (before, files))
                self.assertEqual(usb_twins.view(self.dir, self.usb)["undo"], 0)

    def test_the_usb_pulled_out_while_its_libraries_are_written_says_so_and_keeps_undo(self):
        self.find()
        before, files = self.all_now(), self.on_it()

        def gone(l):
            os.rename(self.usb, self.usb + ".out")
            raise OSError(6, "Device not configured")
        with mock.patch.object(usb_dedupe.Serato, "keep", gone):
            got = self.merge()
        os.rename(self.usb + ".out", self.usb)
        self.assertEqual(got, {"n": 0, "left": [], "why": "it stopped partway: with the USB in, press Undo"})
        self.assertEqual(usb_twins.view(self.dir, self.usb)["undo"], 1)
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 1)
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    # ---- a merge cut short: put back with Undo, never merged a second time over it ----

    FIRST = "the last merge stopped partway: press Undo first"
    AWAY = "it was moved: put it back, then press Undo"

    def pulled_at(self, lib, do):
        """do() with the USB pulled out while this library is written, then in again."""
        def gone(l):
            os.rename(self.usb, self.usb + ".out")
            raise OSError(6, "Device not configured")
        with mock.patch.object(lib, "keep", gone):
            got = do()
        os.rename(self.usb + ".out", self.usb)
        return got

    def checked(self, **kw):
        """The next USB check: the Undos nobody needs are cleared, and the songs looked for again."""
        usb_dedupe.standing(self.dir, self.usb, clear=True)
        self.find(**kw)

    def v(self, *keys):
        got = usb_twins.view(self.dir, self.usb) or {}
        return [got.get(k) for k in keys]

    def test_a_merge_cut_short_is_only_put_back_never_merged_again_over_its_undo(self):
        def undo_killed():
            self.merge()
            pid = os.fork()
            if not pid:
                try:
                    with mock.patch.object(usb_dedupe, "put_back", lambda *a: os._exit(9)):
                        usb_twins.undo(self.dir, self.usb)
                finally:
                    os._exit(1)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 9)
        cuts = {"killed": lambda: self.killed(False), "its Undo killed": undo_killed} | {
            lib.__name__: lambda lib=lib: self.pulled_at(lib, self.merge)
            for lib in (usb_dedupe.Rekordbox, usb_dedupe.Older, usb_dedupe.EngineDJ, usb_dedupe.Serato)}
        for how, cut in cuts.items():
            with self.subTest(how):
                self.setUp()
                self.find()
                before, files, shown = self.all_now(), self.on_it(), usb_twins.view(self.dir, self.usb)
                cut()
                half = self.all_now()
                for _ in range(2):  # (at once, and after the next check)
                    self.assertEqual(self.v("n", "new", "undo", "cut", "left"), [0, 0, 1, [["Artist - Song", HIS]], []])
                    self.assertEqual(self.merge(shown), {"n": 0, "left": [], "why": self.FIRST})
                    self.assertEqual((self.all_now(), self.on_it()), (half, files))
                    self.checked()
                self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
                self.assertEqual((self.all_now(), self.on_it()), (before, files))
                self.assertEqual(self.v("n", "undo", "cut"), [1, 0, []])
                self.assertEqual(self.merge()["n"], 1)

    def test_an_undo_cut_short_is_kept_when_its_file_was_then_moved(self):
        self.find()
        before, files, aside = self.all_now(), self.on_it(), self.usb + "/Contents/Aside.mp3"
        self.merge()

        def gone(decks, *a):
            os.rename(self.usb, self.usb + ".out")
            os.chmod(os.path.dirname(self.usb), 0o555)  # (nobody can make a folder in /Volumes)
            raise OSError(6, "Device not configured")
        with mock.patch.object(usb_dedupe, "put_back", gone):
            self.assertIn("partway", usb_twins.undo(self.dir, self.usb)["why"])
        os.chmod(os.path.dirname(self.usb), 0o755)
        os.rename(self.usb + ".out", self.usb)
        os.rename(self.usb + HIS, aside)
        self.checked()
        self.assertEqual(len(usb_dedupe.standing(self.dir, self.usb)), 1)
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["why"], self.AWAY)
        os.rename(aside, self.usb + HIS)
        self.assertEqual(self.v("undo", "cut"), [1, [["Artist - Song", HIS]]])
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    def test_an_undo_that_changed_nothing_goes_with_the_trash_like_any_other(self):
        self.find()
        self.merge()
        with mock.patch.object(usb_dedupe, "put_back", side_effect=usb_dedupe.Refused("rekordbox is open")):
            self.assertEqual(usb_twins.undo(self.dir, self.usb)["why"], "rekordbox is open")
        self.assertEqual(self.v("undo", "cut"), [1, []])
        u, = usb_dedupe.standing(self.dir, self.usb)
        os.remove(self.usb + u.d["pairs"][0]["trash"])
        self.checked()
        self.assertEqual((usb_dedupe.standing(self.dir, self.usb), usb_twins.view(self.dir, self.usb)), ([], None))

    def test_a_copy_exported_again_after_the_trash_was_emptied_is_no_merge_cut_short(self):
        self.find()
        with open(self.usb + HIS, "rb") as f:
            again = f.read()
        self.merge()
        u, = usb_dedupe.standing(self.dir, self.usb)
        os.remove(self.usb + u.d["pairs"][0]["trash"])
        with open(self.usb + HIS, "wb") as f:
            f.write(again)
        self.assertEqual(self.v("cut"), [[]])
        self.find()
        self.assertEqual(self.v("n", "cut"), [1, []])
        self.assertEqual(self.merge()["n"], 1)

    def test_one_that_couldnt_be_moved_nor_put_back_is_only_undos_and_then_offered_again(self):
        self.find()
        before = self.all_now()
        with mock.patch("usb_tidy.trash", return_value=None), \
                mock.patch.object(usb_dedupe, "put_back", side_effect=RuntimeError("no")):
            self.assertIn("press Undo", self.merge()["left"][0][1])
        self.assertEqual(self.v("n", "left", "cut"), [0, [], [["Artist - Song", HIS]]])
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 1)
        self.assertEqual((self.all_now(), self.v("n", "left", "cut")), (before, [1, [], []]))

    def test_merging_all_leaves_out_the_one_cut_short_and_does_the_rest(self):
        own = self.his_own()
        self.find(same=own, own=own)
        before, files, shown = self.all_now(), self.on_it(), usb_twins.view(self.dir, self.usb)
        rec = usb_twins.record(self.dir, self.usb)
        self.killed(False, {"usb": shown["usb"], "sure": [usb_twins.sure(p) for p in rec["pairs"] if p["extra"] == HIS]})
        self.assertEqual(self.v("n", "names", "undo", "cut"), [1, ["B - Mine"], 1, [["Artist - Song", HIS]]])
        self.assertEqual(self.merge(shown), {"n": 1, "left": [["Artist - Song", self.FIRST]], "why": ""})
        self.assertEqual(set(self.on_it()), {OURS, HIS, self.A})
        for _ in range(2):
            self.assertEqual(self.v("n", "undo", "cut", "left"), [0, 1, [["Artist - Song", HIS]], []])
            self.checked(same=own, own=own)
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 1)  # (the one cut short first)
        self.assertEqual((set(self.on_it()), self.v("n", "undo", "cut")), ({OURS, HIS, self.A}, [1, 1, []]))
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 1)
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    def test_another_copy_of_a_song_in_a_merge_cut_short_waits_for_its_undo_too(self):
        self.find()
        self.killed(False)
        third = "/Contents/Third.mp3"
        saved(self.usb + third, self.x, "128k", title="Song", artist="Artist")
        pair = {"extra": third, "keeper": OURS, "how": "sound", "name": "Artist - Song", "of": [1, 1, 1, 1]}
        usb_twins.change(self.dir, self.usb, lambda rec: rec["pairs"].append(pair))
        self.assertEqual(self.v("n", "new"), [0, 0])
        self.assertEqual(self.merge({"usb": usbsongs.ident(self.usb), "sure": [usb_twins.sure(pair)]})["why"], self.FIRST)
        usb_twins.undo(self.dir, self.usb)
        self.assertEqual(self.v("n"), [2])

    def test_an_undo_that_alone_knows_a_songs_places_is_kept_when_its_file_was_moved(self):
        own = self.his_own()
        self.find(same=own, own=own)
        before, files, aside = self.all_now(), self.on_it(), self.usb + "/Contents/Aside.mp3"
        self.killed(False)
        half = self.all_now()
        for n, rel in enumerate((HIS, self.B)):  # (one of them, then the last one)
            os.rename(self.usb + rel, aside)
            self.checked(same=own, own=own)
            self.assertEqual(len(usb_dedupe.standing(self.dir, self.usb)), 1)
            self.assertEqual(len(usb_twins.record(self.dir, self.usb)["undos"]), 1)
            if not n:
                self.assertEqual(usb_twins.undo(self.dir, self.usb),
                                 {"n": 1, "gone": 0, "left": [["Artist - Song", self.AWAY]], "why": ""})
                self.assertNotEqual(self.all_now(), half)
                self.checked(same=own, own=own)
                self.assertEqual(self.v("undo", "cut"), [0, []])  # (nothing to put back until its file is there)
                self.assertEqual(usb_twins.undo(self.dir, self.usb)["why"], self.AWAY)
                os.rename(aside, self.usb + rel)
                self.assertEqual(self.v("undo", "cut"), [1, [["Artist - Song", HIS]]])
                self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
                self.assertEqual((self.all_now(), self.on_it()), (before, files))
                self.killed(False)
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["left"], [["B - Mine", self.AWAY]])
        os.rename(aside, self.usb + self.B)
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
        self.assertEqual((self.all_now(), self.on_it()), (before, files))

    def test_undo_of_keep_both_takes_back_only_its_own_press(self):
        self.find()
        usb_twins.keep_both(self.dir, self.usb)
        own = self.his_own()
        self.find(same=own, own=own)
        self.assertEqual(self.v("names"), [["B - Mine"]])
        for _ in range(2):  # (pressed twice in a row is one press)
            usb_twins.keep_both(self.dir, self.usb)
        self.assertIsNone(usb_twins.view(self.dir, self.usb))
        for _ in range(2):
            usb_twins.keep_both(self.dir, self.usb, False)
            self.assertEqual(self.v("names"), [["B - Mine"]])

    def test_keep_both_says_nothing_about_a_song_whose_merge_stopped_partway(self):
        own = self.his_own()
        self.find(same=own, own=own)
        rec = usb_twins.record(self.dir, self.usb)
        self.killed(False, {"usb": usbsongs.ident(self.usb), "sure": [usb_twins.sure(p) for p in rec["pairs"] if p["extra"] == HIS]})
        usb_twins.keep_both(self.dir, self.usb)
        self.assertEqual(self.v("n", "undo", "cut"), [0, 1, [["Artist - Song", HIS]]])
        usb_twins.undo(self.dir, self.usb)
        self.assertEqual(self.v("names"), [["Artist - Song"]])

    def test_a_library_that_cant_be_written_says_all_is_as_it_was_and_leaves_no_undo(self):
        self.find()
        before = self.all_now()
        with mock.patch.object(usb_dedupe.Serato, "keep", side_effect=OSError("read only")):
            self.assertEqual(self.merge()["why"], "every library was put back as it was (OSError)")
        self.assertEqual(self.all_now(), before)
        self.assertEqual({k: usb_twins.view(self.dir, self.usb)[k] for k in ("n", "undo")}, {"n": 1, "undo": 0})
        self.assertEqual(usb_twins.record(self.dir, self.usb)["undos"], [])

    def test_an_analysis_that_cant_be_read_stays(self):
        self.rb("UPDATE content SET analysisDataFilePath = '/PIONEER/USBANLZ/P02/0002/ANLZ0000.DAT' WHERE content_id = 2")
        p = os.path.join(self.usb, "PIONEER", "USBANLZ", "P02", "0002", "ANLZ0000.DAT")
        os.makedirs(os.path.dirname(p))
        open(p, "w").close()
        self.stays("its cues couldn't be read")

    def test_a_grid_changed_in_rekordbox_stays_with_only_the_older_library_too(self):
        os.remove(self.lib)
        real, grids = usb_dedupe.look, {OURS: usb_dedupe_grid(140), HIS: usb_dedupe_grid(140)}
        look = lambda decks, p: real(decks, p) | {"grid": grids[p[len(self.usb):]]}
        more = {i: f"/Contents/{i}.mp3" for i in range(20, 24)}
        for usual, his, why in ((3, 3, ""), (3, 5, "its beat grid was changed in rekordbox"),
                                (3, None, "its beat grid may have been changed in rekordbox"), (None, None, "")):
            with self.subTest(usual=usual, his=his), mock.patch.object(usb_dedupe, "look", look):
                n = {i: {"anlzCount": str(usual or "")} for i in more} | {2: {"anlzCount": str(his or "")}}
                with open(self.pdbf, "wb") as f:
                    f.write(base.older({1: OURS, 2: HIS, 9: "/Contents/Other.mp3"} | more,
                                       {1: ("Warmup", [1, 2]), 2: ("Peak", [2, 9])}, more=n))
                rec = self.find(same=[sorted([self.usb + OURS, self.usb + HIS])])
                self.assertEqual([p["why"] for p in rec["left"]], [why] if why else [])
                self.assertEqual(len(rec["pairs"]), 0 if why else 1)

    def test_the_usb_taken_out_right_after_undo_is_pressed_keeps_it_on_the_page(self):
        before = self.all_now()
        self.find()
        self.merge()
        real = usb_dedupe.Decks.__init__

        def init(s, *a, **k):
            os.rename(self.usb, self.usb + ".out")
            real(s, *a, **k)
        with mock.patch.object(usb_dedupe.Decks, "__init__", init):
            got = usb_twins.undo(self.dir, self.usb)
        self.assertEqual(got, {"n": 0, "gone": 0, "why": "the USB was taken out"})
        os.rename(self.usb + ".out", self.usb)
        self.assertEqual(usb_twins.view(self.dir, self.usb)["undo"], 1)
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
        self.assertEqual(self.all_now(), before)

    def test_the_usb_taken_out_during_a_check_leaves_its_list_and_undo_as_they_were(self):
        own = self.his_own()
        self.find()
        self.merge()
        self.find(same=own, own=own)
        was = usb_twins.record(self.dir, self.usb)
        real = usb_dedupe.Decks.close

        def close(s):
            real(s)
            os.rename(self.usb, self.usb + ".out")
        with mock.patch.object(usb_dedupe.Decks, "close", close):
            self.find(same=own, own=own)
        os.rename(self.usb + ".out", self.usb)
        self.assertEqual(usb_twins.record(self.dir, self.usb), was)
        self.assertEqual((len(was["pairs"]), usb_twins.view(self.dir, self.usb)["undo"]), (1, 1))

    def test_undo_clears_the_note_that_the_crate_took_its_own_copy_off(self):
        import shutil
        import usbcopy
        name = "Artist - Song 2.mp3"
        shutil.copy2(self.usb + OURS, os.path.join(self.crate, name))
        self.find(spare=[(os.path.join(self.crate, name), self.usb + OURS)], listed=lambda p: not p.endswith(name))
        self.assertEqual(self.merge()["n"], 2)
        self.assertTrue(usbcopy.took(self.dir, self.crate, name))

        def no_room(*a):
            raise OSError(28, "No space left on device")
        with mock.patch.object(usbcopy, "save", no_room):
            self.assertEqual(usb_twins.undo(self.dir, self.usb)["why"], usb_dedupe.PARTWAY + " again")
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 2, "gone": 0, "why": ""})
        self.assertFalse(usbcopy.took(self.dir, self.crate, name))

    def test_undo_after_the_usbs_trash_was_emptied_says_so(self):
        self.find()
        self.merge()
        bin_ = usb_twins.record(self.dir, self.usb)["undos"][0]["pairs"][0]["trash"]
        os.remove(self.usb + bin_)
        before = self.all_now()
        self.assertIsNone(usb_twins.view(self.dir, self.usb))
        self.assertEqual(usb_twins.undo(self.dir, self.usb)["n"], 0)
        self.assertEqual(self.all_now(), before)


def usb_dedupe_grid(bpm):
    """A beat grid part (PQTZ) at one tempo."""
    import struct
    beats = b"".join(struct.pack(">HHI", i % 4 + 1, int(bpm * 100), int(i * 60000 / bpm)) for i in range(32))
    body = struct.pack(">III", 0, 0x80000, 32) + beats
    return b"PQTZ" + struct.pack(">II", 24, 12 + len(body)) + body


if __name__ == "__main__":
    unittest.main()
