"""An older copy of one of The Crate's songs on the USB (usb_twins.py): which ones are the same recording, which stay,
the merge someone asks for and its Undo. A made-up USB in a temp folder, sound made by ffmpeg; never a real USB.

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
        songs = [os.path.join(r, f) for r, _, fs in os.walk(self.usb) for f in fs if f.endswith((".mp3", ".flac"))]
        kw.setdefault("same", [])
        return usb_twins.find(self.dir, self.usb, self.crate, songs, lambda p: True, tool=swap.ffmpeg(), **kw)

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
        got = usb_twins.merge(self.dir, self.usb, lambda *a: steps.append(a))
        self.assertEqual((got, steps), ({"n": 1, "left": [], "why": ""}, [(1, 1)]))
        self.assertFalse(os.path.exists(self.usb + HIS))
        now = self.all_now()
        self.assertEqual([(l, c) for l, c, _ in now["lists"]], [(1, 1), (2, 1), (2, 9)])  # (both lists still have it)
        self.assertEqual(now["order"], ["../Contents/Other.mp3", ".." + OURS])  # (both were in it: one stays, in its place)
        self.assertEqual(now["crate"], serato.crate([OURS.lstrip("/"), "Contents/Other.mp3"]))
        self.assertEqual(now["older"][1], {1: [1], 2: [1, 9]})
        self.assertEqual(usb_twins.view(self.dir, self.usb), {"n": 0, "new": 0, "names": [], "extras": [], "left": [],
                                                                    "undo": 1})
        self.assertEqual(usb_twins.undo(self.dir, self.usb), {"n": 1, "gone": 0, "why": ""})
        self.assertEqual(self.all_now(), before)
        self.assertEqual(self.read(HIS), bytes_)
        self.assertEqual({k: usb_twins.view(self.dir, self.usb)[k] for k in ("n", "new", "undo")},
                         {"n": 1, "new": 0, "undo": 0})  # (offered still, never brought up again)
        self.assertEqual(self.find()["kept"], [HIS])
        self.assertEqual(usb_twins.merge(self.dir, self.usb)["n"], 1)

    def read(self, rel):
        with open(self.usb + rel, "rb") as f:
            return f.read()

    def stays(self, why):
        before, rec = self.all_now(), self.find()
        self.assertEqual((rec["pairs"], [(p["extra"], p["why"]) for p in rec["left"]]), ([], [(HIS, why)]))
        self.assertEqual((usb_twins.merge(self.dir, self.usb)["n"], self.all_now()), (0, before))

    def test_a_copy_with_cues_of_its_own_stays(self):
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (2, 1, 1000)")
        self.stays("it has cues of its own")

    def test_a_copy_with_engine_cues_stays(self):
        with sqlite3.connect(self.mdb) as con:
            con.execute("UPDATE PerformanceData SET quickCues = x'01'")
        con.close()
        self.stays("it has cues of its own")

    def test_cues_made_after_it_was_found_keep_it(self):
        self.find()
        self.rb("INSERT INTO cue (content_id, kind, inUsec) VALUES (2, 1, 1000)")
        before = self.all_now()
        self.assertEqual(usb_twins.merge(self.dir, self.usb),
                         {"n": 0, "left": [["Artist - Song", "it has cues of its own"]], "why": ""})
        self.assertEqual(self.all_now(), before)
        self.assertTrue(os.path.isfile(self.usb + HIS))
        self.assertEqual(usb_twins.view(self.dir, self.usb)["left"], [["Artist - Song", "it has cues of its own"]])

    def test_a_song_replaced_after_it_was_found_stays(self):
        self.find()
        saved(self.usb + HIS, sound(5), "128k", title="Song", artist="Artist")
        self.assertEqual([w for _, w in usb_twins.merge(self.dir, self.usb)["left"]], ["it changed since the last check"])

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
            got = usb_twins.merge(self.dir, self.usb)
        self.assertTrue(got["why"] and not got["n"])
        with mock.patch("usbroles.guard", lambda *a, **k: False):
            self.assertTrue(usb_twins.merge(self.dir, self.usb)["why"] and usb_twins.undo(self.dir, self.usb)["why"])
        self.assertEqual(self.all_now(), before)
        self.assertEqual(usb_twins.view(self.dir, self.usb)["n"], 1)

    def test_undo_after_the_usbs_trash_was_emptied_says_so(self):
        self.find()
        usb_twins.merge(self.dir, self.usb)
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
