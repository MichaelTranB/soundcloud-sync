"""Checks for barear.py, the bars a song's own sound has, and for what smartcues.py does with them. Run with the private
Python (it has numpy):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_barear

test_smartcues.py's made-up song stands in for music (its beats and parts are known), and what Beat This would hear is
made up from them: neither the model nor a song of yours is needed."""
import io, os, tempfile, unittest
from unittest import mock

import numpy as np

import barear, beats, smartcues, smartedit, test_smartcues

BAR, BEAT = test_smartcues.BAR, test_smartcues.BAR / 4
BARS = sum(n for _, n in test_smartcues.PARTS)


def heard(beat=BEAT, secs=BARS * BAR, first=0.0, one=0):
    """What Beat This would say of even beats `beat` apart from `first` on (the kicks: from 0), each bar from beat
    `one`."""
    n = int(secs * barear.HZ)
    b, d = np.full(n, -6.0), np.full(n, -6.0)
    t = np.arange(first, secs - .1, beat) + barear.BIAS
    for i, s in enumerate(t):
        x = s * barear.HZ
        for j in range(max(0, int(x) - 2), min(n, int(x) + 4)):
            v = 4 - 3 * (j - x) ** 2
            b[j] = max(b[j], v)
            if i % 4 == one:
                d[j] = max(d[j], v)
    return barear.found(b, d)


class Song(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.wav = os.path.join(cls.tmp.name, "song.wav")
        test_smartcues.song(cls.wav)
        cls.g, cls.W = beats.analyse(cls.wav)
        cls.true = [t - beats.LATE for t in cls.kicks(1, BARS - 1)]  # (a grid's line is on the kick, on the decks' clock)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def kicks(a=0, b=BARS + 2):
        """Where each bar's first kick is."""
        return [i * BAR for i in range(a, b)]

    def bars(self, starts, says, parts=(), stay=None, at=None):
        with mock.patch.object(barear, "listen", lambda path: says):
            return barear.bars(self.wav, self.W, starts, at or [s + beats.LATE for s in starts], parts, stay)

    def near(self, at, ms=5):
        """Every bar (on the decks' clock) starts on a bar's first kick, one after the other."""
        self.assertGreater(len(at), 60)
        for i, t in enumerate(at):
            self.assertAlmostEqual(t, at[0] + i * BAR, delta=ms / 1000)
        self.assertLess(abs(at[0] - round(at[0] / BAR) * BAR), ms / 1000, at[:3])


class Bars(Song):
    def test_a_right_grid_stays(self):
        self.assertIsNone(self.bars(self.true, heard()))

    def test_without_the_model_nothing_moves(self):
        for says in (None, {"t": np.array([]), "b": np.zeros(9), "d": np.zeros(9)}):
            self.assertIsNone(self.bars([s + BEAT for s in self.true], says))

    def test_a_grid_a_beat_or_two_off_is_put_on_the_ones(self):
        for off, k in ((BEAT, -1), (-BEAT, 1), (2 * BEAT, 2)):
            wrong = [s + off for s in self.true if s + off >= 0]
            got = self.bars(wrong, heard())
            self.assertEqual((got["beats"], got["tempo"]), (k, None))
            self.assertLess(abs(got["ms"]), 12)
            self.near(got["at"])
            np.testing.assert_allclose(np.subtract(got["at"], got["starts"]), beats.LATE, atol=1e-6)

    def test_a_grid_beside_the_kick_is_put_on_it(self):
        for ms in (-60, 60):
            wrong = [s + ms / 1000 for s in self.true if s + ms / 1000 >= 0]
            got = self.bars(wrong, heard())
            self.assertEqual(got["beats"], 0)
            self.assertAlmostEqual(got["ms"], -ms, delta=8)
            self.near(got["at"])

    def test_a_grid_beside_the_kick_and_a_beat_off(self):
        wrong = [s + BEAT + .06 for s in self.true]
        got = self.bars(wrong, heard())
        self.assertEqual(got["beats"], -1)
        self.near(got["at"])

    def test_another_tempo_is_heard(self):
        wrong = [i * BAR * 128 / 119 for i in range(int(BARS * 119 / 128) - 1)]  # (119 BPM)
        got = self.bars(wrong, heard(), parts=[(0.031, "Intro"), (40.0, "Drop")])
        self.assertAlmostEqual(got["tempo"], BAR, delta=.002)
        self.near(got["at"])
        self.assertEqual(got["parts"], [])  # (rekordbox counted its phrases on the wrong tempo)

    def test_half_the_tempo_is_the_same_grid(self):
        self.assertIsNone(self.bars(self.true, heard(beat=2 * BEAT)))

    def test_one_sign_alone_moves_nothing(self):
        """The model hears its ones a beat later, but the song changes and its bass lands on the grid's own."""
        self.assertIsNone(self.bars(self.true, heard(one=1)))

    def test_beats_the_hits_are_not_on_move_nothing(self):
        """The model hears every beat 150 ms late: the kicks say the grid is right."""
        self.assertIsNone(self.bars(self.true, heard(first=.15)))

    def test_your_cues_can_say_the_grid_is_right(self):
        wrong, asked = [s + BEAT for s in self.true], []
        self.assertIsNone(self.bars(wrong, heard(), stay=lambda old, new: asked.append((old[0], new[0])) or True))
        self.assertAlmostEqual(asked[0][0] - asked[0][1], BEAT, delta=.012)

    def test_phrases_go_along(self):
        """rekordbox's phrases, counted on its beats, on the bars heard: the same beats of the song."""
        wrong = [s + BEAT for s in self.true]
        parts = [(wrong[i] + beats.LATE, name) for i, name in ((0, "Intro"), (16, "Build-up"), (24, "Drop"))]
        got = self.bars(wrong, heard(), parts=parts)
        self.assertEqual(got["parts"], [(0.0, "Intro"), (16.0, "Build-up"), (24.0, "Drop")])

    def test_a_first_phrase_half_a_bar_early_already_says_so(self):
        """rekordbox's first phrase starts half a bar before its bar line (smartcues.anchor() counts from there): not
        moved by two beats once more."""
        wrong = [s + 2 * BEAT for s in self.true]
        self.assertIsNone(self.bars(wrong, heard(), parts=[(BAR, "Intro"), (24 * BAR, "Drop")]))

    def test_a_short_song_stays(self):
        self.assertIsNone(self.bars([s + BEAT for s in self.true[:8]], heard()))


class Moved(unittest.TestCase):
    def test_every_way(self):
        """Each bar keeps its own length, forwards and back; a bar before the song starts is left out."""
        s = [0.0, 2.0, 4.0, 7.0, 10.0]
        self.assertEqual(barear.moved(s, 0), s)
        self.assertEqual(barear.moved(s, 1), [.5, 2.5, 4.75, 7.75, 10.75])
        self.assertEqual(barear.moved(s, 2), [1.0, 3.0, 5.5, 8.5, 11.5])
        self.assertEqual(barear.moved(s, -1), [1.5, 3.5, 6.25, 9.25])
        self.assertEqual(barear.moved([1.0, 3.0, 5.0], -1), [.5, 2.5, 4.5])


class Listen(Song):
    def test_heard_once(self):
        """The song is listened to once; its answer is kept beside the model, for this very file."""
        import dj_analyze
        ran = []

        def model(y, rate):
            ran.append(rate)
            return np.full(500, -6.0), np.full(500, -6.0)
        with tempfile.TemporaryDirectory() as d:
            ckpt = os.path.join(d, "small0.ckpt")
            with open(ckpt, "wb"):
                pass
            with mock.patch.object(dj_analyze, "BEAT_THIS", ckpt), mock.patch.object(barear, "_model", [model]):
                self.assertEqual(len(barear.listen(self.wav)["t"]), 0)
                self.assertEqual(len(barear.listen(self.wav)["b"]), 500)
                self.assertEqual(ran, [beats.RATE])
                self.assertEqual(len(os.listdir(os.path.join(d, "heard"))), 1)
                os.utime(self.wav, (1, 1))  # (another file by the same name)
                barear.listen(self.wav)
                self.assertEqual(len(ran), 2)
            with mock.patch.object(dj_analyze, "BEAT_THIS", ckpt), mock.patch.object(barear, "_model", []):
                os.utime(self.wav, (2, 2))
                self.assertIsNone(barear.listen(self.wav))  # (a file that isn't the model)
            with mock.patch.object(dj_analyze, "BEAT_THIS", os.path.join(d, "none")):
                self.assertIsNone(barear.listen(self.wav))


class Cues(Song):
    """smartcues.points() on a grid a beat late: dj-tempo.json's, as a song without rekordbox's has it."""

    def setUp(self):
        self.grid = {"bpm": test_smartcues.BPM, "first": BAR + BEAT - beats.LATE, "lead": self.g["lead"]}
        self.late = BEAT + self.g["lead"]  # (the grid's bar 1, on the decks' clock)

    def points(self, says=heard, **kw):
        with mock.patch.object(barear, "listen", lambda path: says() if says else None):
            return smartcues.points(self.wav, grid=self.grid, **kw)

    def test_a_song_that_cant_be_listened_to_goes_by_its_grid(self):
        def broken():
            raise ValueError("no sound in it")
        with mock.patch("sys.stderr", new=io.StringIO()) as said:
            got = self.points(broken)
        self.assertEqual(got, self.points(None))
        self.assertIn("no sound in it", said.getvalue())

    def on(self, r, at):
        """How many of the cues are on bar lines counted from `at`."""
        d = [(p["s"] - at + BAR / 2) % BAR - BAR / 2 for p in r["points"]]
        return sum(abs(x) < .03 for x in d), len(d)

    def test_the_cues_are_on_the_sound(self):
        r = self.points()
        self.assertEqual(r["gridoff"][0], -1)
        n, all_ = self.on(r, self.late - BEAT)
        self.assertEqual((n, all_ > 5), (all_, True), r["points"])
        drops = [p["s"] - self.g["lead"] for p in r["points"] if p["label"].startswith("Drop")]
        self.assertTrue(any(abs(s - 24 * BAR) < .05 for s in drops), drops)
        self.assertNotIn("rbat", r)

    def test_as_before_without_the_model(self):
        r = self.points(says=None)
        self.assertNotIn("gridoff", r)
        n, all_ = self.on(r, self.late)
        self.assertEqual(n, all_, r["points"])

    def test_a_grid_you_set_is_right(self):
        r = self.points(mine=True)
        self.assertNotIn("gridoff", r)
        n, all_ = self.on(r, self.late)
        self.assertEqual(n, all_, r["points"])

    def test_two_of_your_cues_on_the_grid_keep_it(self):
        mine = [self.late, self.late + 16 * BAR]
        self.assertNotIn("gridoff", self.points(own=lambda lead: mine))
        self.assertIn("gridoff", self.points(own=lambda lead: mine[:1]))  # (one could be anywhere)
        self.assertIn("gridoff", self.points(own=lambda lead: [s - BEAT for s in mine]))
        self.assertNotIn("gridoff", self.points(own=mock.Mock(side_effect=OSError("busy"))))

    def test_only_a_grid_from_you_is_yours(self):
        for who, mine in (("you", True), ("rekordbox", False), ("grid", False)):
            self.assertEqual(smartedit.on({"from": who, "grid": self.grid}, self.wav),
                             {"grid": self.grid, **({"mine": True} if mine else {})})


if __name__ == "__main__":
    unittest.main()
