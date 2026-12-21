"""Each song's own cover on an Engine DJ deck (engine.py): the picture in the song's tags (as rekordbox shows it), as
Engine 4.5 and later keep it: an AlbumArt row per picture (its 20-byte SHA-1, no picture in the row) and the picture
in Engine Library/Artwork/<base64url of it>.jpg. Rows The Crate wrote before with no cover are put right. Temp
folders only; never a real USB.

    python3 -m unittest test_engine_art"""
import base64, hashlib, os, struct, sys, unittest, zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import covers, engine, test_handmade  # noqa: E402

HAVE_SIPS = os.path.exists("/usr/bin/sips")


def png(r, g, b, n=8):
    """A small one-colour PNG."""
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + bytes([r, g, b]) * n for _ in range(n))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def tagged(pic, n):
    """An MP3's bytes with an ID3v2.3 tag carrying pic as its front cover (none for pic=None)."""
    audio = b"\xff\xfb" + bytes([n]) * (1000 * n)
    if pic is None:
        return audio
    body = b"\0image/png\0\x03\0" + pic
    frame = b"APIC" + struct.pack(">I", len(body)) + b"\0\0" + body
    size = len(frame)
    safe = bytes([(size >> 21) & 127, (size >> 14) & 127, (size >> 7) & 127, size & 127])
    return b"ID3\x03\0\0" + safe + frame + audio


@unittest.skipUnless(HAVE_SIPS, "needs macOS's sips")
class EngineCovers(test_handmade.EngineHand):
    def setUp(self):
        super().setUp()
        self.red, self.blue = png(255, 0, 0), png(0, 0, 255)
        self.pics = {"a.mp3": self.red, "b.mp3": self.blue, "c.mp3": None, "d.mp3": self.red}
        for n, (r, pic) in enumerate(self.pics.items(), 1):
            self.tag(r, pic, n)

    for name in [n for n in dir(test_handmade.EngineHand) if n.startswith("test_")]:
        locals()[name] = None  # (only this file's tests here; EngineHand's run in test_handmade)

    def tag(self, rel, pic, n):
        for base in (self.src, self.crate):
            p = os.path.join(base, rel)
            with open(p, "wb") as f:
                f.write(tagged(pic, n))
            os.utime(p, (1_700_000_000 + n, 1_700_000_000 + n))
        self.pics[rel] = pic

    def art(self, name):
        """(the AlbumArt row's id, hash, picture) a track points at."""
        return self.q("SELECT a.id, a.hash, a.albumArt FROM Track t JOIN AlbumArt a ON a.id = t.albumArtId "
                      "WHERE t.filename=?", name)[0]

    def file_of(self, h):
        return os.path.join(self.usb, "Engine Library", "Artwork",
                            base64.urlsafe_b64encode(h).rstrip(b"=").decode() + ".jpg")

    def check(self, rels):
        for r in rels:
            i, h, blob = self.art(r)
            if self.pics[r] is None:
                self.assertEqual(i, 1, r)  # no cover
                self.assertIsNone(h)
                continue
            self.assertEqual(h, hashlib.sha1(self.pics[r]).digest(), r)  # 20 bytes, as the deck writes them
            self.assertIsInstance(h, bytes)
            self.assertIsNone(blob)
            with open(self.file_of(h), "rb") as f:
                self.assertEqual(f.read(3), b"\xff\xd8\xff", r)  # a JPEG in Engine Library/Artwork

    def test_each_song_gets_its_own_cover(self):
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.check(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertNotEqual(self.art("a.mp3")[0], self.art("b.mp3")[0])
        self.assertEqual(self.art("a.mp3")[0], self.art("d.mp3")[0])  # the same picture: one row
        self.assertEqual(self.q("SELECT count(*) FROM AlbumArt")[0][0], 3)  # "no cover", red, blue
        self.assertEqual(self.q("SELECT count(*) FROM PRAGMA_foreign_key_check")[0][0], 0)

    def test_rows_written_before_without_a_cover_are_put_right(self):
        with mock.patch.object(engine, "cover", lambda *a: (None, None)):  # as The Crate wrote them until now
            self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual({self.art(r)[0] for r in self.pics}, {1})  # every song on the one "no cover" row
        ids = {r: self.tid(r) for r in self.pics}
        self.assertTrue(self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"]))  # the next sync with the USB in
        self.check(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual({r: self.tid(r) for r in self.pics}, ids)  # the same rows, cues and all

    def test_a_cover_the_deck_already_has_is_used(self):
        h = hashlib.sha1(self.red).digest()
        self.his("INSERT INTO AlbumArt (id, hash, albumArt) VALUES (1, NULL, NULL)")
        deck = self.q("SELECT max(id) FROM AlbumArt")[0][0] + 1
        self.his("INSERT INTO AlbumArt (id, hash, albumArt) VALUES (?, ?, NULL)", deck, h)
        self.write(["a.mp3", "b.mp3"])
        self.assertEqual(self.art("a.mp3")[0], deck)
        self.check(["a.mp3", "b.mp3"])

    def test_a_changed_or_removed_cover_follows_and_a_quiet_run_reads_nothing(self):
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        with mock.patch.object(covers, "picture", side_effect=AssertionError("read again")):
            self.assertFalse(self.write(["a.mp3", "b.mp3", "c.mp3"]))  # nothing changed: no tags read, no change
        self.tag("a.mp3", self.blue, 11)   # a new cover
        self.tag("b.mp3", None, 12)        # its cover taken out of the tags
        self.tag("c.mp3", self.red, 13)    # a cover added
        self.write(["a.mp3", "b.mp3", "c.mp3"])
        self.check(["a.mp3", "b.mp3", "c.mp3"])

    def test_a_cover_whose_file_is_gone_is_put_back(self):
        self.write(["a.mp3"])
        h = self.art("a.mp3")[1]
        os.rename(self.file_of(h), os.path.join(self.tmp, "gone.jpg"))
        self.write(["a.mp3"])
        self.assertTrue(os.path.isfile(self.file_of(h)))

    def test_an_unreadable_picture_is_no_cover(self):
        self.tag("a.mp3", b"\x89PNG not really", 1)
        self.write(["a.mp3"])
        self.assertEqual(self.art("a.mp3")[0], 1)
        self.assertFalse(os.path.isdir(os.path.join(self.usb, "Engine Library", "Artwork"))
                         and os.listdir(os.path.join(self.usb, "Engine Library", "Artwork")))


if __name__ == "__main__":
    unittest.main()
