"""Checks for mp3tools.py (the MP3 switch's ffmpeg and LAME, brought by The Crate). Nothing is downloaded: stand-ins
play the downloads, the signature check and the Mac, and everything lands in temp folders.

    python3 -m unittest test_mp3tools"""
import hashlib, io, os, shutil, struct, tarfile, tempfile, unittest, zipfile
from unittest import mock

import mp3tools

RELINK = mp3tools.relink


def relink(p):
    """(The stand-in lame is a script; the stand-in libraries are real headers.)"""
    with open(p, "rb") as f:
        return None if f.read(2) == b"#!" else RELINK(p)


def script(says):
    return f"#!/bin/sh\necho '{says} 9.1 (stand-in)'\n".encode()


def zipped(name, body):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, body)
    return b.getvalue()


def tarred(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for name, body in files.items():
            i = tarfile.TarInfo(name)
            i.size = len(body)
            t.addfile(i, io.BytesIO(body))
    return b.getvalue()


def macho(paths, id=None):
    """A tiny 64-bit Mac library header: an LC_ID_DYLIB (id) and one LC_LOAD_DYLIB per path, 80 bytes each."""
    cmds = b""
    for cmd, p in ([(0xD, id)] if id else []) + [(0xC, p) for p in paths]:
        cmds += struct.pack("<2I4I", cmd, 80, 24, 2, 0, 0) + p.encode().ljust(56, b"\0")
    n = len(cmds) // 80
    return struct.pack("<7I", 0xFEEDFACF, 0x0100000C, 0, 6, n, len(cmds), 0) + b"\0" * 4 + cmds + b"\0" * 64


class Tools(unittest.TestCase):
    def setUp(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        self.dir, self.links = os.path.join(t, "crate"), os.path.join(t, "links")
        os.makedirs(self.dir)
        self.chip, self.os, self.signs, self.lame_runs, self.got = "arm64", 15, True, True, []
        lame = script("LAME 64bits version 4.1")
        lib = macho(["@@HOMEBREW_PREFIX@@/opt/mpg123/lib/libmpg123.0.dylib"], "@@HOMEBREW_PREFIX@@/opt/lame/lib/libmp3lame.0.dylib")
        mpg = macho([], "@@HOMEBREW_PREFIX@@/opt/mpg123/lib/libmpg123.0.dylib")
        self.files = {"ffmpeg.zip": zipped("ffmpeg", script("ffmpeg version")),
                      "ffprobe.zip": zipped("ffprobe", script("ffprobe version")),
                      "lame": tarred({"lame/4.1/bin/lame": lame, "lame/4.1/lib/libmp3lame.0.dylib": lib}),
                      "mpg123": tarred({"mpg123/1.34.1/lib/libmpg123.0.dylib": mpg})}
        sha = {k: hashlib.sha256(v).hexdigest() for k, v in self.files.items()}
        ff = {"ffmpeg": sha["ffmpeg.zip"], "ffprobe": sha["ffprobe.zip"]}
        patches = [
            mock.patch.object(mp3tools, "HOME", os.path.join(t, "home")),
            mock.patch.object(mp3tools, "LINKS", self.links),
            mock.patch.object(mp3tools, "BREW", ()),  # (never this Mac's own Homebrew)
            mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),
            mock.patch.object(mp3tools, "FF", {"arm64": ("arm64/x", ff), "x86_64": ("amd64/x", ff)}),
            mock.patch.object(mp3tools, "LAME", {"arm64": (15, [
                ("lame", sha["lame"], {"lame/4.1/bin/lame": "lame",
                                       "lame/4.1/lib/libmp3lame.0.dylib": "libmp3lame.0.dylib"}),
                ("mpg123", sha["mpg123"], {"mpg123/1.34.1/lib/libmpg123.0.dylib": "libmpg123.0.dylib"})])}),
            mock.patch.object(mp3tools, "arch", lambda: self.chip),
            mock.patch.object(mp3tools, "macos", lambda: self.os),
            mock.patch.object(mp3tools, "fetch", self.fetch),
            mock.patch.object(mp3tools, "signed", lambda p: self.signs),
            mock.patch.object(mp3tools, "sign", lambda p: None),
            mock.patch.object(mp3tools, "starts", self.starts),
            mock.patch.object(mp3tools, "relink", relink),
            mock.patch("builtins.print")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fetch(self, url, to, headers=()):
        self.assertTrue(mp3tools.busy())  # the page says it's fetching
        self.got.append(url)
        name = url.rsplit("/", 1)[-1]
        if name.startswith("sha256:"):
            name = url.split("/")[-3]
            self.assertIn("Authorization: Bearer QQ==", headers)
        with open(to, "wb") as f:
            f.write(self.files[name])

    def starts(self, path, name):
        with open(path, "rb") as f:
            body = f.read()
        return (name != "lame" or self.lame_runs) and mp3tools.SAYS[name] in body

    def log(self):
        try:
            with open(os.path.join(self.dir, "dj.log")) as f:
                return f.read()
        except OSError:
            return ""

    def test_fetches_once_then_nothing_to_do(self):
        self.assertFalse(mp3tools.ready())
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), 4)
        for n in ("ffmpeg", "ffprobe", "lame"):
            self.assertEqual(mp3tools.find(n), os.path.join(mp3tools.HOME, "bin", n))
        for n in ("libmp3lame.0.dylib", "libmpg123.0.dylib"):
            with open(os.path.join(mp3tools.HOME, "bin", n), "rb") as f:
                body = f.read()
            self.assertNotIn(b"@@HOMEBREW", body)
            self.assertIn(b"@loader_path/" + n.encode(), body)
        self.assertEqual(os.readlink(os.path.join(self.links, "ffmpeg")), os.path.join(mp3tools.HOME, "bin", "ffmpeg"))
        self.assertFalse(os.path.lexists(os.path.join(self.links, "lame")))  # (only where others look for ffmpeg)
        self.assertIn("MP3: getting the tools that make MP3s", self.log())
        self.assertIn("MP3: the tools that make MP3s are ready.", self.log())
        self.assertFalse(mp3tools.busy())
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), 4)  # a no-op once they're here
        self.assertEqual([n for n in os.listdir(mp3tools.HOME) if n.startswith("tmp")], [])

    def test_wrong_download_installs_nothing(self):
        self.files["ffmpeg.zip"] = zipped("ffmpeg", script("ffmpeg version") + b"# changed\n")
        self.assertFalse(mp3tools.setup(self.dir))
        self.assertFalse(os.path.exists(os.path.join(mp3tools.HOME, "bin", "ffmpeg")))
        self.assertIn("MP3 PROBLEM: couldn't get ffmpeg: the ffmpeg download is not the one expected", self.log())
        self.assertNotIn("are ready", self.log())

    def test_unsigned_ffmpeg_installs_nothing(self):
        self.signs = False
        self.assertFalse(mp3tools.setup(self.dir))
        self.assertEqual(mp3tools.find("ffmpeg"), "")
        self.assertIn("doesn't carry its maker's signature", self.log())

    def test_wrong_lame_download_installs_nothing(self):
        self.files["mpg123"] = tarred({"mpg123/1.34.1/lib/libmpg123.0.dylib": b"x"})
        self.assertFalse(mp3tools.setup(self.dir))
        self.assertEqual(mp3tools.find("lame"), "")
        self.assertFalse(os.path.exists(os.path.join(mp3tools.HOME, "bin", "libmp3lame.0.dylib")))
        self.assertIn("MP3 PROBLEM: couldn't get LAME", self.log())
        self.assertFalse(os.path.exists(os.path.join(mp3tools.HOME, ".no-lame")))  # tried again next time

    def test_no_download_is_said(self):
        def down(url, to, headers=()):
            raise OSError("the download didn't come through (offline)")
        with mock.patch.object(mp3tools, "fetch", down):
            self.assertFalse(mp3tools.setup(self.dir))
        self.assertIn("MP3 PROBLEM: couldn't get ffmpeg: the download didn't come through (offline)", self.log())
        self.assertFalse(mp3tools.busy())

    def test_intel_mac_uses_ffmpegs_own_lame(self):
        self.chip = "x86_64"
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), 2)
        self.assertTrue(all("amd64" in u for u in self.got))
        self.assertFalse(mp3tools.lame_here())
        self.assertTrue(mp3tools.ready())

    def test_older_macos_uses_ffmpegs_own_lame(self):
        self.os = 14
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), 2)
        self.os = 11
        shutil.rmtree(mp3tools.HOME)
        self.assertFalse(mp3tools.setup(self.dir))
        self.assertIn("MP3 PROBLEM: this Mac is older than macOS 12", self.log())

    def test_lame_that_wont_start_hands_over_to_ffmpeg(self):
        self.lame_runs = False
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertTrue(os.path.exists(os.path.join(mp3tools.HOME, ".no-lame")))
        self.assertEqual(mp3tools.find("lame"), "")
        self.assertIn("MP3 PROBLEM: LAME was fetched but won't start on this Mac", self.log())
        n = len(self.got)
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), n)  # not fetched again and again

    def test_never_replaces_someone_elses_ffmpeg(self):
        os.makedirs(self.links)
        with open(os.path.join(self.links, "ffmpeg"), "w") as f:
            f.write("mine")
        self.assertTrue(mp3tools.setup(self.dir))
        with open(os.path.join(self.links, "ffmpeg")) as f:
            self.assertEqual(f.read(), "mine")

    def test_homebrews_own_are_used(self):
        brew = os.path.join(self.dir, "brew")
        os.makedirs(brew)
        for n in ("ffmpeg", "ffprobe", "lame"):
            with open(os.path.join(brew, n), "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(os.path.join(brew, n), 0o755)
        with mock.patch.object(mp3tools, "BREW", (brew,)):
            self.assertTrue(mp3tools.setup(self.dir))
            self.assertEqual(mp3tools.find("lame"), os.path.join(brew, "lame"))
        self.assertEqual(self.got, [])

    def test_only_lame_missing(self):
        brew = os.path.join(self.dir, "brew")
        os.makedirs(brew)
        for n in ("ffmpeg", "ffprobe"):
            with open(os.path.join(brew, n), "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(os.path.join(brew, n), 0o755)
        with mock.patch.object(mp3tools, "BREW", (brew,)):
            self.assertTrue(mp3tools.setup(self.dir))
            self.assertEqual(mp3tools.find("lame"), os.path.join(mp3tools.HOME, "bin", "lame"))
        self.assertEqual(len(self.got), 2)
        self.assertNotIn("PROBLEM", self.log())

    def test_a_new_pin_fetches_again(self):
        self.assertTrue(mp3tools.setup(self.dir))
        with open(os.path.join(mp3tools.HOME, "bin", ".ffmpeg"), "w") as f:
            f.write("ffmpeg an-older-one\n")
        self.assertFalse(mp3tools.ready())
        self.assertTrue(mp3tools.setup(self.dir))
        self.assertEqual(len(self.got), 5)

    def test_relink_only_homebrews_paths(self):
        p = os.path.join(self.dir, "lib.dylib")
        body = macho(["@@HOMEBREW_CELLAR@@/lame/4.1/lib/libmp3lame.0.dylib", "/usr/lib/libSystem.B.dylib"],
                     "@@HOMEBREW_PREFIX@@/opt/mpg123/lib/libmpg123.0.dylib")
        with open(p, "wb") as f:
            f.write(body)
        self.assertEqual(RELINK(p), 2)
        with open(p, "rb") as f:
            new = f.read()
        self.assertEqual(len(new), len(body))
        self.assertIn(b"@loader_path/libmp3lame.0.dylib\0", new)
        self.assertIn(b"@loader_path/libmpg123.0.dylib\0", new)
        self.assertIn(b"/usr/lib/libSystem.B.dylib\0", new)
        self.assertNotIn(b"HOMEBREW", new)
        with open(p, "wb") as f:
            f.write(b"#!/bin/sh\n")
        with self.assertRaises(OSError):
            RELINK(p)


if __name__ == "__main__":
    unittest.main()
