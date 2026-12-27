"""Checks for the Cue Editor's playlist box: covers.py (a song's own cover, small), app.py's /art and
/api/dj/playlists, and cueplaylist.js's sort.

    python3 -m unittest test_cue_playlist

Temp folders only; the music folder, rekordbox and the decks' libraries are never read."""
import io, json, os, re, shutil, struct, subprocess, tempfile, unittest, zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))

import app, covers


def text(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()

NODE = shutil.which("node")


def png(w=4, h=4):
    """A small real PNG (sips can read it)."""
    raw = b"".join(b"\0" + bytes([200, 16, 46]) * w for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def syncsafe(n):
    return bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])


def id3(pic, version=3, kind=3):
    body = b"\0" + b"image/png\0" + bytes([kind]) + b"cover\0" + pic
    size = syncsafe(len(body)) if version == 4 else struct.pack(">I", len(body))
    frame = b"APIC" + size + b"\0\0" + body
    other = b"TIT2" + (syncsafe(6) if version == 4 else struct.pack(">I", 6)) + b"\0\0" + b"\0Title"
    tag = other + frame
    return b"ID3" + bytes([version, 0, 0]) + syncsafe(len(tag)) + tag


def flac(pic):
    mime = b"image/png"
    block = struct.pack(">I", 3) + struct.pack(">I", len(mime)) + mime + struct.pack(">I", 0) + \
        struct.pack(">IIIII", 4, 4, 24, 0, len(pic)) + pic
    info = b"\0" * 34
    return b"fLaC" + bytes([0]) + len(info).to_bytes(3, "big") + info + bytes([0x80 | 6]) + \
        len(block).to_bytes(3, "big") + block


def box(kind, body):
    return struct.pack(">I", 8 + len(body)) + kind + body


def m4a(pic):
    covr = box(b"covr", box(b"data", struct.pack(">II", 14, 0) + pic))
    meta = box(b"meta", b"\0\0\0\0" + box(b"hdlr", b"\0" * 25) + box(b"ilst", covr))
    return box(b"ftyp", b"M4A \0\0\0\0") + box(b"moov", box(b"mvhd", b"\0" * 100) + box(b"udta", meta))


def aiff(pic):
    tag = id3(pic)
    comm = b"COMM" + struct.pack(">I", 18) + b"\0" * 18
    chunk = b"ID3 " + struct.pack(">I", len(tag)) + tag + (b"\0" if len(tag) % 2 else b"")
    body = b"AIFF" + comm + chunk
    return b"FORM" + struct.pack(">I", len(body)) + body


class Picture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pic = png()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def file(self, name, data):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_each_kind_of_file(self):
        for name, data in (("a.mp3", id3(self.pic) + b"\xff\xfb" + b"\0" * 400),
                           ("b.mp3", id3(self.pic, version=4) + b"\xff\xfb" + b"\0" * 400),
                           ("c.flac", flac(self.pic)), ("d.m4a", m4a(self.pic)), ("e.aiff", aiff(self.pic))):
            with self.subTest(name):
                self.assertEqual(covers.picture(self.file(name, data)), self.pic)

    def test_front_cover_first(self):
        back = id3(b"\x89PNGback", kind=4)
        self.assertEqual(covers.picture(self.file("a.mp3", back)), b"\x89PNGback")  # (the only one: taken)

    def test_v24_frame_with_its_length_first(self):
        body = b"\0" + b"image/png\0" + bytes([3]) + b"\0" + self.pic
        data = syncsafe(len(body)) + body
        tag = b"APIC" + syncsafe(len(data)) + b"\0\x01" + data
        song = b"ID3\x04\0\0" + syncsafe(len(tag)) + tag
        self.assertEqual(covers.picture(self.file("a.mp3", song)), self.pic)

    def test_a_tag_too_small_reads_no_further(self):
        song = self.file("a.mp3", b"ID3\x03\0\0\0\0\0\0" + b"\0" * 5000)
        with mock.patch.object(covers, "id3", side_effect=lambda b: len(b)):
            self.assertEqual(covers.picture(song), 12)

    def test_a_short_frame_does_not_hide_a_later_cover(self):
        pic = b"PIC" + (4).to_bytes(3, "big") + b"\0JPG"  # (2.2: too short to hold one)
        good = b"PIC" + (6 + len(self.pic)).to_bytes(3, "big") + b"\0PNG" + bytes([3]) + b"\0" + self.pic
        tag = pic + good
        song = b"ID3\x02\0\0" + syncsafe(len(tag)) + tag
        self.assertEqual(covers.picture(self.file("a.mp3", song)), self.pic)

    def test_only_jpeg_and_png_reach_sips(self):
        song = self.file("a.mp3", id3(b"GIF89a" + b"\0" * 64) + b"\0" * 100)
        with mock.patch.object(covers.subprocess, "run", side_effect=AssertionError("sips ran")):
            self.assertFalse(covers.thumb(self.tmp, song))

    def test_no_picture(self):
        self.assertIsNone(covers.picture(self.file("a.mp3", b"\xff\xfb" + b"\0" * 400)))
        self.assertIsNone(covers.picture(self.file("b.flac", b"fLaC" + bytes([0x80]) + (34).to_bytes(3, "big") + b"\0" * 34)))
        self.assertIsNone(covers.picture(self.file("c.mp3", b"")))

    @unittest.skipUnless(os.path.exists("/usr/bin/sips"), "needs macOS sips")
    def test_thumb_made_once_and_none_remembered(self):
        song = self.file("a.mp3", id3(self.pic) + b"\0" * 100)
        got = covers.thumb(self.tmp, song)
        self.assertTrue(got and got.endswith(".jpg"))
        with open(got, "rb") as f:
            self.assertEqual(f.read(3), b"\xff\xd8\xff")
        with mock.patch.object(covers.subprocess, "run", side_effect=AssertionError("made again")):
            self.assertEqual(covers.thumb(self.tmp, song), got)
        bare = self.file("b.mp3", b"\xff\xfb" + b"\0" * 100)
        self.assertFalse(covers.thumb(self.tmp, bare))
        with mock.patch.object(covers, "picture", side_effect=AssertionError("read again")):
            self.assertFalse(covers.thumb(self.tmp, bare))


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "music")
        os.makedirs(self.out)
        with open(os.path.join(self.out, "a.mp3"), "wb") as f:
            f.write(b"x")
        for p in (mock.patch.object(app, "DIR", self.tmp), mock.patch.object(app, "OUT", self.out)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def get(self, path, **headers):
        h = app.Handler.__new__(app.Handler)
        h.path = path
        h.headers = {"Host": f"localhost:{app.PORT}", **headers}
        got = {"head": {}}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.send_response = lambda code: got.update(code=code)
        h.send_header = lambda k, v: got["head"].update({k: v})
        h.end_headers = lambda: None
        h.wfile = io.BytesIO()
        h.do_GET()
        got["body"] = h.wfile.getvalue()
        return got

    def test_art(self):
        thumb = os.path.join(self.tmp, "t.jpg")
        with open(thumb, "wb") as f:
            f.write(b"\xff\xd8\xffjpeg")
        with mock.patch.object(covers, "thumb", return_value=thumb) as made:
            got = self.get("/art?f=a.mp3")
            self.assertEqual((got["code"], got["head"]["Content-Type"], got["body"]), (200, "image/jpeg", b"\xff\xd8\xffjpeg"))
            self.assertEqual(made.call_args[0], (self.tmp, os.path.join(self.out, "a.mp3")))
            # only the music folder's songs, and only for this page
            for bad in ("/art?f=../x.mp3", "/art?f=b.mp3", "/art?f=", "/art"):
                self.assertEqual(self.get(bad)["code"], 404, bad)
            self.assertEqual(self.get("/art?f=a.mp3", **{"Sec-Fetch-Site": "cross-site"})["code"], 404)
            self.assertEqual(made.call_count, 1)
        with mock.patch.object(covers, "thumb", return_value=""):
            self.assertEqual(self.get("/art?f=a.mp3")["code"], 404)

    def test_playlists(self):
        lib = [{"rel": "a.mp3"}, {"rel": "b.mp3"}]
        with mock.patch.object(app.dj, "library", return_value=lib), \
                mock.patch.object(app.dj, "playlists", return_value=[("All songs", lib), ("Dubstep", lib[1:])]) as pl:
            got = self.get("/api/dj/playlists")
        self.assertEqual(got["code"], 200)
        self.assertEqual(got["reply"], {"lists": [{"name": "All songs", "files": ["a.mp3", "b.mp3"]},
                                                  {"name": "Dubstep", "files": ["b.mp3"]}], "imports": [], "check": []})
        self.assertIs(pl.call_args[0][0], lib)
        with mock.patch.object(app.dj, "library", return_value=lib), mock.patch.object(app.dj, "playlists", return_value=[]):
            self.assertEqual(self.get("/api/dj/playlists", **{"Sec-Fetch-Site": "cross-site"})["code"], 403)

    def test_the_phone_reaches_the_lists_and_covers_only(self):
        with open(os.path.join(self.tmp, app.phone.CONF), "w") as f:
            json.dump({"host": "mac.tail1.ts.net", "login": "me@github"}, f)
        ts = {"Host": "mac.tail1.ts.net", "Tailscale-User-Login": "me@github"}
        lib = [{"rel": "a.mp3"}]
        with mock.patch.object(app.dj, "library", return_value=lib), \
                mock.patch.object(app.dj, "playlists", return_value=[("All songs", lib)]), \
                mock.patch.object(covers, "thumb", return_value=""):
            self.assertEqual(self.get("/api/dj/playlists", **ts)["code"], 200)
            self.assertEqual(self.get("/art?f=a.mp3", **ts)["code"], 404)  # (through: no cover here)
            for other in ("/api/dj", "/api/state", "/api/dj/padcues?f=a.mp3", "/wave?f=a.mp3", "/dj", "/"):
                self.assertEqual(self.get(other, **ts)["reply"], {"error": "wrong host"}, other)
            # someone else on the tailnet, or not through Tailscale's proxy: nothing
            for bad in ({**ts, "Tailscale-User-Login": "friend@github"}, {**ts, "Tailscale-User-Login": ""}):
                self.assertEqual(self.get("/api/dj/playlists", **bad)["reply"], {"error": "wrong host"})


@unittest.skipUnless(NODE, "needs node")
class Sort(unittest.TestCase):
    """cueplaylist.js's order(): run in node on its own (the page's box is not built)."""

    def order(self, songs, by, dir=1):
        js = text("cueplaylist.js")
        wheel = re.search(r"  const WHEEL = [\s\S]*?};\n", js).group(0)
        part = js[js.index("  // ---- what's in the list"):js.index("  // ---- the box")]
        code = "const name = '', CHECK = 'c', guess = new Map();" + wheel + part + "\nconsole.log(JSON.stringify(order(%s, %s, %d).map(v => [v.n, v.s.title])));" % (
            json.dumps(songs), json.dumps(by), dir)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        return json.loads(r.stdout)

    SONGS = [{"title": "b2", "artist": "Zed", "bpm": 140, "tone": "Am", "genres": ["Dubstep"]},
             {"title": "a10", "artist": "", "bpm": 0, "tone": "", "genres": []},
             {"title": "A2", "artist": "alpha", "bpm": 128, "tone": "C", "genres": ["House", "Pop"]},
             {"title": "c", "artist": "Beta", "bpm": 174.5, "tone": "Abm", "genres": ["Drum & Bass"]}]

    def test_playlist_order_both_ways(self):
        self.assertEqual([n for n, t in self.order(self.SONGS, "#")], [0, 1, 2, 3])
        self.assertEqual([n for n, t in self.order(self.SONGS, "#", -1)], [3, 2, 1, 0])

    def test_columns(self):
        self.assertEqual([t for n, t in self.order(self.SONGS, "title")], ["A2", "a10", "b2", "c"])  # case and numbers as people read them
        self.assertEqual([t for n, t in self.order(self.SONGS, "title", -1)], ["c", "b2", "a10", "A2"])
        self.assertEqual([t for n, t in self.order(self.SONGS, "bpm")], ["A2", "b2", "c", "a10"])  # no tempo: last
        self.assertEqual([t for n, t in self.order(self.SONGS, "bpm", -1)], ["c", "b2", "A2", "a10"])  # ...both ways
        self.assertEqual([t for n, t in self.order(self.SONGS, "artist")], ["A2", "c", "b2", "a10"])
        self.assertEqual([t for n, t in self.order(self.SONGS, "genre")], ["c", "b2", "A2", "a10"])
        self.assertEqual([t for n, t in self.order(self.SONGS, "key")], ["c", "b2", "A2", "a10"])  # Camelot 1A, 8A, 8B


class Covers(unittest.TestCase):
    """cueplaylist.js's cover queue (img, done, pumpCovers), run in node with stand-in images: a cover is only
    asked for once its row is on the page, two at a time, and every row on the page ends up with one."""

    def test_every_row_gets_its_cover_two_at_a_time(self):
        js = text("cueplaylist.js")
        part = js[js.index("  function img(file, f)"):js.index("  function mark()")]
        code = """
const covered = new Set(), bare = new Set(); const asked = [], live = [];
function mk(tag, a) { const im = { dataset: {}, isConnected: false, remove() { this.isConnected = false; } };
  Object.defineProperty(im, 'src', { set(v) { this._src = v; asked.push(v); live.push(im); }, get() { return this._src; } });
  return im; }
""" + part + """
const rows = ['a', 'b', 'c', 'd', 'e'].map(f => { const im = img(f, f); im.isConnected = true; return im; });
pumpCovers();
const first = asked.length;
while (live.length) { const im = live.shift(); im.onload(); }
console.log(JSON.stringify({ first, all: rows.every(im => im._src), n: asked.length }));
"""
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        out = json.loads(r.stdout)
        self.assertEqual(out["first"], 2)  # (two at a time)
        self.assertTrue(out["all"])  # (none left without a picture)
        self.assertEqual(out["n"], 5)


class Choose(unittest.TestCase):
    """A click on a row while the deck plays only picks it (rekordbox's browser); a double-click loads it, as on a stopped deck."""

    def test_a_click_never_replaces_a_playing_song(self):
        js = text("cueplaylist.js")
        part = js[js.index("  let soon = 0;"):js.index("  function step(d) {")]
        code = """
const loads = [], went = [], playing = [true, false]; let at = -1, name = '';
const CHECK = 'c', guess = new Map([['b', { say: 'Drop 1 around bar 25?', s: 34.5 }]]);
const C = { active: 0, at: (n, s) => went.push([n, s]), song: () => null, load: (n, s) => loads.push([n, s.file]), playing: n => playing[n] };
const view = [{ s: { file: 'a' } }, { s: { file: 'b' } }], mark = () => {}, into = () => {};
const setTimeout = f => f(), clearTimeout = () => {};
""" + part + """
choose(0, true); const picked = at;
choose(1, true, true);
C.active = 1; choose(0, true);
name = CHECK; choose(1, true); C.song = () => ({ file: 'b' }); choose(1, true); choose(0, true);
console.log(JSON.stringify([loads, picked, went]));
"""
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [
            [[0, "b"], [1, "a"], [1, "b"], [1, "a"]], 0, [[1, 34.5]]])  # (from Drops to check, a song already on: to its guess)


class Page(unittest.TestCase):
    def test_wired_in(self):
        html = text("dj.html")
        self.assertIn('<script src="/cueplaylist.js"></script>', html)
        self.assertLess(html.index("/cueeditor.js"), html.index("/cueplaylist.js"))  # (it uses window.crateCue)
        js = text("cueeditor.js")
        self.assertIn("window.crateCue = {", js)
        self.assertIn("crate:deckload", js)
        box = text("cueplaylist.js")
        self.assertIn("s.only !== 'usb'", box)  # (All songs as on the decks: not the songs kept only on the USB)
        self.assertIn("className: 'q'", box)  # (its "?" help, as every card)
        self.assertIn("pick.value = !lists && failed ? ALL : name", box)  # (a failed load says All songs, as shown)


if __name__ == "__main__":
    unittest.main()
