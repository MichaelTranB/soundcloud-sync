"""Two files with the same sound under different tags (samesound.py): small made-up files, no player needed.

    python3 -m unittest test_samesound"""
import os, random, signal, struct, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import samesound  # noqa: E402

SOUND = b"\xff\xfb\x90\x00" + random.Random(1).randbytes(6000)
OTHER = SOUND[:3000] + b"\x01\x02\x03" + SOUND[3003:]  # (as long, not the same)


def id3(body, foot=False):
    n = len(body)
    return b"ID3\x04\x00" + bytes([0x10 if foot else 0, n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127]) + body + \
        (b"3DI" + bytes(7) if foot else b"")


def ape(body):
    end = lambda flags: b"APETAGEX" + struct.pack("<4I", 2000, len(body) + 32, 1, flags) + bytes(8)
    return end(0xA0000000) + body + end(0x80000000)


def box(name, *body):
    b = b"".join(body)
    return struct.pack(">I", 8 + len(b)) + name + b


def m4a(sound, title, front=True, date=1, rate=44100):
    """An m4a with its titles (moov) in front of the sound or behind it."""
    def moov(at):
        table = box(b"stbl", box(b"stsd", b"mp4a"), box(b"stsz", struct.pack(">3I", 0, 0, 1)),
                    box(b"stco", struct.pack(">4I", 0, 2, at, at + 100)))
        return box(b"moov", box(b"mvhd", struct.pack(">5I", 0, date, date, 1000, 5000)),
                   box(b"trak", box(b"mdia", box(b"mdhd", struct.pack(">5I", 0, date, date, rate, 5000)),
                                    box(b"minf", table))),
                   box(b"udta", box(b"meta", title)))
    top = box(b"ftyp", b"M4A ")
    if front:
        return top + moov(len(top) + len(moov(0)) + 8) + box(b"mdat", sound)
    return top + box(b"mdat", sound) + moov(len(top) + 8)


def flac(sound, tag):
    part = lambda kind, body: bytes([kind]) + len(body).to_bytes(3, "big") + body
    return b"fLaC" + part(0, b"i" * 34) + part(0x84, tag) + sound


def wav(sound, tag, rate=44100):
    part = lambda n, b: n + struct.pack("<I", len(b)) + b + bytes(len(b) & 1)
    body = b"WAVE" + part(b"fmt ", struct.pack("<2H2I2H", 1, 2, rate, rate * 4, 4, 16)) + part(b"LIST", tag) + \
        part(b"data", sound)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def aiff(sound, tag):
    part = lambda n, b: n + struct.pack(">I", len(b)) + b + bytes(len(b) & 1)
    body = b"AIFF" + part(b"NAME", tag) + part(b"COMM", b"c" * 18) + part(b"SSND", sound)
    return b"FORM" + struct.pack(">I", len(body)) + body


class Same(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t, self.n = t.name, 0

    def file(self, data, ext):
        self.n += 1
        p = os.path.join(self.t, f"{self.n}{ext}")
        with open(p, "wb") as f:
            f.write(data)
        return p

    def one(self, a, b, ext):
        a, b = self.file(a, ext), self.file(b, ext)
        (sa, wa), (sb, wb) = samesound.prints(a), samesound.prints(b)
        self.assertNotEqual(wa, wb)
        same = sa == sb
        if same:  # (what's looked at first never keeps two of the same apart)
            self.assertEqual(samesound.like(a), samesound.like(b))
        return same

    def test_two_downloads_that_differ_only_in_a_comments_time(self):
        tag = lambda ms: id3(b"COMM\0\0\0\x20\0\0\0engdownloaded " + ms)
        self.assertTrue(self.one(tag(b"1718000000123") + SOUND, tag(b"1718000999456") + SOUND, ".mp3"))
        self.assertFalse(self.one(tag(b"1718000000123") + SOUND, tag(b"1718000000123") + OTHER, ".mp3"))

    def test_mp3_tags_of_every_kind_in_front_and_behind(self):
        for name, a in (("none", SOUND), ("a longer one", id3(b"x" * 900) + SOUND), ("two", id3(b"a") + id3(b"b") + SOUND),
                        ("with a foot", id3(b"abc", foot=True) + SOUND), ("old", SOUND + b"TAG" + bytes(125)),
                        ("ape", SOUND + ape(b"cover" * 50)), ("both", SOUND + ape(b"x") + b"TAG" + b"y" * 125),
                        ("lyrics", SOUND + b"LYRICSBEGIN" + b"la" * 20 + b"000051LYRICS200" + b"TAG" + bytes(125))):
            with self.subTest(name):
                self.assertTrue(self.one(a, id3(b"TIT2 other") + SOUND, ".mp3"))

    def test_a_tag_behind_with_a_broken_size_never_hangs(self):
        end = lambda size: b"APETAGEX" + struct.pack("<4I", 2000, size, 1, 0) + bytes(8)
        for name, tail in (("ape, no size", end(0)), ("ape, too big", end(1 << 31)), ("lyrics, below nothing", b"-00015LYRICS200")):
            with self.subTest(name):
                def late(*_):
                    raise AssertionError("still reading")
                old = signal.signal(signal.SIGALRM, late)
                signal.alarm(5)
                try:
                    self.assertTrue(self.one(SOUND + tail, id3(b"TIT2 other") + SOUND + tail, ".mp3"))
                    self.assertFalse(self.one(SOUND + tail, OTHER + tail + b"TAG" + bytes(125), ".mp3"))
                finally:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, old)

    def test_mp3_sound_that_starts_elsewhere_is_not_the_same(self):  # (what iTunes keeps about the gap in front)
        gap = lambda n: id3(b"COMM\0engiTunSMPB\0 00000000 00000%s 00000588 0000000000A1B2C3" % n)
        self.assertFalse(self.one(gap(b"210") + SOUND, gap(b"840") + SOUND, ".mp3"))
        self.assertTrue(self.one(gap(b"210") + SOUND, gap(b"210") + SOUND + b"TAG" + bytes(125), ".mp3"))

    def test_m4a_flac_wav_aiff(self):
        self.assertTrue(self.one(m4a(SOUND, b"One"), m4a(SOUND, b"One, a longer title", date=9), ".m4a"))
        self.assertTrue(self.one(m4a(SOUND, b"One"), m4a(SOUND, b"One", front=False), ".m4a"))
        self.assertFalse(self.one(m4a(SOUND, b"One"), m4a(OTHER, b"One"), ".m4a"))
        self.assertFalse(self.one(m4a(SOUND, b"One"), m4a(SOUND, b"One", rate=48000), ".m4a"))
        for make, ext in ((flac, ".flac"), (wav, ".wav"), (aiff, ".aiff")):
            with self.subTest(ext):
                self.assertTrue(self.one(make(SOUND, b"One"), make(SOUND, b"Another title"), ext))
                self.assertFalse(self.one(make(SOUND, b"One"), make(OTHER, b"One"), ext))
        self.assertFalse(self.one(wav(SOUND, b"One"), wav(SOUND, b"One", rate=48000), ".wav"))

    def test_what_cant_be_read_counts_whole(self):
        for name, ext, a, b in (("not a song's start", ".mp3", b"junk" + SOUND, id3(b"x") + b"junk" + SOUND),
                                ("nearly no sound", ".mp3", id3(b"a") + SOUND[:200], id3(b"b") + SOUND[:200]),
                                ("cut short", ".m4a", m4a(SOUND, b"One")[:-50], m4a(SOUND, b"Two")[:-50]),
                                ("cut short", ".wav", wav(SOUND, b"One")[:-50], wav(SOUND, b"Two")[:-50]),
                                ("a kind not known", ".ogg", b"OggS1" + SOUND, b"OggS2" + SOUND)):
            with self.subTest(name + ext):
                self.assertFalse(self.one(a, b, ext))
                self.assertEqual(samesound.prints(self.file(a, ext)), samesound.prints(self.file(a, ext)))

    def test_an_empty_file_is_like_nothing(self):
        self.assertEqual(samesound.like(self.file(b"", ".mp3")), "")


if __name__ == "__main__":
    unittest.main()
