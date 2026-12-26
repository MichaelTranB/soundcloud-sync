"""The USB checks itself on every plug-in (usb.sh runs health.py after the copy) and puts right what it can prove:
a USB song that doesn't play through is swapped for the Mac's copy only when they are the same recording (the same
length within 50 ms, every audio frame the same up to the damage, at least 10 s of them), and damage is only damage
when a second read straight from the drive fails too. A stick that keeps getting damaged songs is offered Rebuild
this USB (never by itself): everything made safe on this Mac first, erased by diskutil in its own format and name,
everything put back byte for byte. Real small MP3s made by ffmpeg in a temp folder; diskutil is a stand-in here, never
run; nothing under /Volumes.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_selfcheck"""
import json, os, plistlib, re, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import selfcheck, usb_tidy, usbcopy  # noqa: E402

FFMPEG = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
                                         if os.path.exists(p)), None)
T0 = 1_700_000_000
MONTH = 30 * 86400


def make(path, freq=440, secs=15):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={secs}",
                    "-c:a", "libmp3lame", "-b:a", "128k", path], check=True)
    return path


def damage(path, at):
    """3000 bytes zeroed at this share of the file: ffmpeg's "Header missing" from there."""
    with open(path, "r+b") as f:
        f.seek(int(os.path.getsize(path) * at))
        f.write(b"\0" * 3000)
    return path


def read(p):
    with open(p, "rb") as f:
        return f.read()


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class SameRecording(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="crate-selfcheck-")
        self.mac = make(os.path.join(self.tmp, "mac", "a.mp3"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def usb(self, at=None, **kw):
        p = os.path.join(self.tmp, "usb", "a.mp3")
        if kw:
            make(p, **kw)
        else:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            shutil.copyfile(self.mac, p)
        return damage(p, at) if at else p

    def secs(self, p, more=0.0):  # (the length as macOS reads it: the Mac copy's, the same for both unless told)
        tb, fr = selfcheck.frames(self.mac, FFMPEG)
        mac = sum(d for _, d, _ in fr) * tb
        return lambda q: mac if q == self.mac else mac + more

    def test_damage_after_10_s_of_the_same_frames_is_the_same_recording(self):
        p = self.usb(at=12 / 15)
        self.assertTrue(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p)))
        self.assertGreaterEqual(selfcheck.matched(selfcheck.frames(p, FFMPEG), selfcheck.frames(self.mac, FFMPEG)), 10)

    def test_damage_before_10_s_is_not_proof(self):
        p = self.usb(at=5 / 15)
        self.assertFalse(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p)))

    def test_another_recording_is_not(self):
        p = self.usb(at=12 / 15, freq=660)
        self.assertFalse(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p)))

    def test_a_length_more_than_50_ms_off_is_not(self):
        p = self.usb(at=12 / 15, secs=15.3)
        self.assertFalse(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p, 0.3)))

    def test_frames_that_part_before_the_damage_are_not_proof(self):
        p = self.usb(at=12 / 15)
        with mock.patch.object(selfcheck, "stops_at", lambda q, tool=None: 14.5):  # (another edit with the same intro)
            self.assertFalse(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p)))
        with mock.patch.object(selfcheck, "stops_at", lambda q, tool=None: None):
            self.assertFalse(selfcheck.same_recording(p, self.mac, FFMPEG, self.secs(p)))

    def test_where_it_stops_in_a_few_words(self):
        p = self.usb(at=12 / 15)
        at = selfcheck.stops_at(p, FFMPEG)
        self.assertTrue(10 <= at <= 12.5, at)
        self.assertEqual(selfcheck.clock(at), "0:" + f"{int(at):02d}")


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class CheckRepairs(unittest.TestCase):
    """health.run end to end, with real files: the Frostbite case is put right by itself; what isn't proven isn't."""

    def setUp(self):
        try:
            import health
        except ImportError as e:
            self.skipTest(f"health.py needs the analyser's Python ({e})")
        self.health = health
        self.tmp = tempfile.mkdtemp(prefix="crate-selfcheck-")
        self.dir, self.src = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "music")
        self.usb = os.path.join(self.tmp, "LEXAR")
        self.crate = os.path.join(self.usb, "SoundCloud Sync")
        for p in (self.dir, self.src, self.crate):
            os.makedirs(p)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("LEXAR")
        with open(os.path.join(self.dir, selfcheck.PLUG), "w") as f:
            f.write("1")
        self.mac = make(os.path.join(self.src, "Frostbite.mp3"))
        os.utime(self.mac, (T0 + MONTH, T0 + MONTH))
        for x in (mock.patch.object(usb_tidy, "decks_open", lambda: set()),
                  mock.patch.object(usb_tidy, "sound", lambda d, mine: True),
                  mock.patch("usb_ask.ready", lambda d, u: True),
                  mock.patch.object(usb_tidy, "checked", lambda d, src: [  # (the safety check passed the Mac's songs)
                      os.path.relpath(os.path.join(r, f), src) for r, _, fs in os.walk(src) for f in fs]),
                  mock.patch.object(usb_tidy, "approvals", lambda d, src: {  # (each as it sits now)
                      r: usbcopy.stat(os.path.join(src, r)) for r in usb_tidy.checked(d, src)}),
                  mock.patch.object(health, "MASTER", os.path.join(self.tmp, "no-master.db")),
                  mock.patch.object(health, "soundcloud_again", lambda d, link, into: "")):
            x.start()
            self.addCleanup(x.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def on_usb(self, at, **kw):
        p = os.path.join(self.crate, "Frostbite.mp3")
        make(p, **kw) if kw else shutil.copyfile(self.mac, p)
        damage(p, at)
        os.utime(p, (T0, T0))
        return p

    def go(self):
        return self.health.run(self.dir, self.src, self.tmp, rb_open=False, workers=2,
                               master_db=os.path.join(self.tmp, "no-master.db"))

    def test_frostbite_is_swapped_with_no_question(self):
        p = self.on_usb(12 / 15)
        out = self.go()
        self.assertEqual(read(p), read(self.mac))  # (no record, no hash kept: the frames are the proof)
        self.assertEqual(out["counts"]["fixed"], 1, json.dumps(out["items"]))
        self.assertEqual([r["name"] for r in out["fixedSongs"]], ["Frostbite"])
        self.assertEqual(out["damaged"], [])
        self.assertNotIn("prompt", out)  # (a quiet repair: no prompt)
        bin_ = usb_tidy.bins(self.crate)[0]
        self.assertEqual(os.listdir(bin_), ["Frostbite.mp3"])  # (the old copy in the USB's Trash, never deleted)
        self.assertEqual([f for f in os.listdir(self.crate) if f.startswith(".crate-")], [])

    def test_damage_too_early_to_prove_is_one_prompt_with_its_song(self):
        p = self.on_usb(5 / 15)
        old = read(p)
        out = self.go()
        self.assertEqual(read(p), old)
        self.assertEqual(len(out["damaged"]), 1)
        row = out["damaged"][0]
        self.assertEqual(row["name"], "Frostbite")
        self.assertRegex(row["what"], r"^stops playing at 0:0\d$")
        self.assertEqual(row["act"], "mac")  # (its Fix: the Mac's copy, on his press)
        self.assertEqual(out["prompt"], {"n": 1, "rebuild": False, "worn": False})
        self.assertNotIn("prompt", self.go())  # (never a second prompt on the same plug-in)

    def test_a_copy_kept_for_its_serato_cues_is_not_reported_repaired(self):
        p = self.on_usb(12 / 15)
        old = read(p)
        with mock.patch.object(self.health, "fix_copy", lambda *a, **kw: self.health.KEPT):
            out = self.go()
        self.assertEqual(read(p), old)
        self.assertEqual((out["counts"]["fixed"], out["fixedSongs"]), (0, []))
        self.assertEqual([i["act"] for i in out["items"] if i["where"] == p], ["mac"], json.dumps(out["items"]))

    def test_his_song_outside_the_crates_folder_waits_for_his_press(self):
        p = os.path.join(self.usb, "Free", "Frostbite.mp3")
        os.makedirs(os.path.dirname(p))
        shutil.copyfile(self.mac, p)
        damage(p, 12 / 15)
        os.utime(p, (T0, T0))
        old = read(p)
        out = self.go()
        self.assertEqual(read(p), old)  # (proven the same recording, but his: never swapped by itself)
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertEqual([i["act"] for i in out["items"] if i["where"] == p], ["mac"], json.dumps(out["items"]))

    def test_a_damaged_song_waiting_on_rekordbox_has_its_button(self):
        self.on_usb(12 / 15)
        out = self.health.run(self.dir, self.src, self.tmp, rb_open=True, workers=2,
                              master_db=os.path.join(self.tmp, "no-master.db"))
        item = [i for i in out["items"] if i["where"].endswith("Frostbite.mp3")][0]
        self.assertEqual(item["act"], "quit")  # (close rekordbox: then it goes in by itself)
        self.assertEqual([r.get("act") for r in out["damaged"]], ["quit"])  # (the song's own row: the same button)

    def test_serato_cues_changed_on_both_copies_keep_the_damaged_one(self):
        from mutagen.id3 import GEOB, ID3

        def cues(p, data):
            t = ID3(p) if open(p, "rb").read(3) == b"ID3" else ID3()
            t.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Markers2", data=data))
            t.save(p)
        cues(self.mac, b"\x01\x01MAC CUES")  # (set in Serato on the Mac)
        os.utime(self.mac, (T0 + MONTH, T0 + MONTH))
        p = os.path.join(self.crate, "Frostbite.mp3")
        shutil.copyfile(self.mac, p)
        cues(p, b"\x01\x01DECK CUES")  # (set on a deck: no record says which side changed them)
        damage(p, 12 / 15)
        os.utime(p, (T0, T0))
        old = read(p)
        out = self.go()
        self.assertEqual(read(p), old)  # (never swapped by itself: his deck cues stay)
        self.assertEqual((out["counts"]["fixed"], out["fixedSongs"]), (0, []))
        self.assertEqual([i["act"] for i in out["items"] if i["where"] == p], ["mac"], json.dumps(out["items"]))
        self.assertIn(b"MAC CUES", read(self.mac))
        self.assertEqual([f for f in os.listdir(self.crate) if f.startswith(".crate-")], [])

    def test_another_recording_is_never_swapped(self):
        p = self.on_usb(12 / 15, freq=660)
        old = read(p)
        self.go()
        self.assertEqual(read(p), old)

    def test_a_second_clean_read_is_not_damage(self):
        p = self.on_usb(12 / 15)
        shutil.copyfile(self.mac, p)
        real, said = self.health.decode, []

        def once_bad(path, tool=None):  # (the first read fails, as a USB that hiccupped; the second is clean)
            said.append(path)
            return "[mp3float] Header missing" if path == p and said.count(p) == 1 else real(path, tool)
        with mock.patch.object(self.health, "decode", once_bad):
            out = self.go()
        self.assertEqual(said.count(p), 1)  # (the second play is of the very bytes read off the drive)
        self.assertEqual(len([q for q in said if os.path.basename(q).startswith("crate-confirm-")]), 1)
        self.assertEqual(out["damaged"], [])
        self.assertEqual(out["counts"]["fixed"], 0)

    def test_a_read_error_on_the_second_read_is_not_damage_and_not_gig_ready(self):
        p = self.on_usb(12 / 15)
        real = open

        def failing(path, *a, **kw):
            if path == p and kw.get("buffering") == 0:
                raise OSError(5, "Input/output error")
            return real(path, *a, **kw)
        with mock.patch.object(self.health, "open", failing, create=True):
            self.assertIsNone(self.health.confirm(p, FFMPEG, self.usb))
        old = read(p)
        with mock.patch.object(self.health, "confirm", lambda path, tool, top: None):
            out = self.go()
        self.assertEqual(read(p), old)
        self.assertEqual((out["damaged"], out["counts"]["fixed"]), ([], 0))
        row = [i for i in out["items"] if i["where"] == p]
        self.assertEqual([(i["act"], i["fix"]) for i in row], [("again", "yours")], json.dumps(out["items"]))
        self.assertIn(self.health.UNSURE, row[0]["what"])
        self.assertFalse(out["gig"]["ready"])

    def test_the_plug_in_check_says_when_another_held_it(self):
        with open(os.path.join(self.dir, ".health.lock"), "a") as lock:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
            r = subprocess.run([sys.executable, os.path.join(HERE, "health.py"), self.dir, self.src, "--wait", "0.2"],
                               capture_output=True, env=os.environ | {"VOLUMES": self.tmp}, timeout=120)
        self.assertEqual(r.returncode, 75, r.stderr)

    def test_a_volume_going_away_or_a_kind_it_cant_play_is_not_damage(self):
        p = self.on_usb(12 / 15)
        self.assertIsNone(self.health.confirm(p, FFMPEG, os.path.join(self.tmp, "GONE")))
        with mock.patch.object(self.health, "decode", lambda path, tool=None: "Could not find codec parameters"):
            self.assertIsNone(self.health.confirm(p, FFMPEG, self.usb))
        self.assertTrue(self.health.confirm(p, FFMPEG, self.usb))  # (real damage: fails twice)


class Wear(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="crate-wear-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.n = 0

    def plug(self):
        self.n += 1
        with open(os.path.join(self.dir, selfcheck.PLUG), "w") as f:
            f.write(str(self.n))

    def test_more_than_3_new_at_once_is_failing(self):
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a", "b", "c"}), "")
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "M", {"a", "b", "c", "d"}), "failing")

    def test_the_failing_warning_stands_while_its_damage_does(self):
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a", "b", "c", "d"}), "failing")
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a", "b", "c", "d"}), "failing")  # (the page read again)
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a", "b", "c", "d"}), "failing")  # (plugged in again)

    def test_new_damage_on_two_plug_ins_is_failing(self):
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a"}, {"a"}), "")
        self.assertEqual(selfcheck.wear(self.dir, "L", set()), "")  # (the same plug-in again)
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", set()), "")
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"b"}), "failing")

    def test_the_same_damage_seen_again_is_not_new(self):
        self.plug()
        selfcheck.wear(self.dir, "L", {"a"})
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a"}), "")

    def test_old_damage_drops_out_of_the_window(self):
        self.plug()
        selfcheck.wear(self.dir, "L", {"a"}, {"a"}, now=T0)
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"b"}, now=T0 + selfcheck.WINDOW + 1), "")

    def test_damage_soon_after_a_rebuild_is_worn_out(self):
        self.plug()
        selfcheck.wear(self.dir, "L", {"a", "b", "c", "d"})
        self.plug()
        selfcheck.rebuilt(self.dir, "L", str(self.n))
        self.assertEqual(selfcheck.wear(self.dir, "L", set()), "")
        for _ in range(selfcheck.AFTER - 1):
            self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"e"}), "worn")

    def test_the_damage_it_had_before_a_rebuild_is_not_new(self):
        self.plug()
        selfcheck.wear(self.dir, "L", {"a"})
        self.plug()
        selfcheck.rebuilt(self.dir, "L", str(self.n))
        self.plug()
        self.assertEqual(selfcheck.wear(self.dir, "L", {"a"}), "")  # (put back byte for byte: still the old damage)

    def test_kept_by_the_sticks_own_id(self):
        import backup, usb_ask
        with mock.patch.object(usb_ask, "mark", lambda u: "abc"):
            self.assertEqual(selfcheck.key(self.dir, "/x/LEXAR"), "id:abc")
        with mock.patch.object(usb_ask, "mark", lambda u: ""), mock.patch.object(backup, "named", lambda d, u: "LEXAR"):
            self.assertEqual(selfcheck.key(self.dir, "/x/LEXAR"), "LEXAR")

    def test_a_plug_in_is_this_mount_of_it(self):
        vol = os.path.join(self.dir, "vols")
        usb = os.path.join(vol, "LEXAR")
        os.makedirs(usb)
        self.assertTrue(selfcheck.plug(self.dir, usb))
        self.assertFalse(selfcheck.plug(self.dir, usb))  # (another run on the same mount)
        first = selfcheck.plugged(self.dir)
        os.rename(usb, os.path.join(vol, "was"))  # (plugged out, and in again: macOS makes its folder anew)
        os.makedirs(usb)
        self.assertTrue(selfcheck.plug(self.dir, usb))
        self.assertNotEqual(selfcheck.plugged(self.dir), first)
        self.assertEqual(selfcheck.mount_id(os.path.join(vol, "GONE")), "")

    def test_one_prompt_per_plug_in(self):
        self.plug()
        self.assertTrue(selfcheck.prompt_once(self.dir, "L"))
        self.assertFalse(selfcheck.prompt_once(self.dir, "L"))
        self.plug()
        self.assertTrue(selfcheck.prompt_once(self.dir, "L"))


class Rebuild(unittest.TestCase):
    """Rebuild this USB with diskutil as a stand-in: what it would be asked, and an erase that empties the temp USB."""

    def setUp(self):
        import backup, rebuild
        self.backup, self.rebuild = backup, rebuild
        self.tmp = tempfile.mkdtemp(prefix="crate-rebuild-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir, self.src = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "music")
        self.usb = os.path.join(self.tmp, "LEXAR")
        os.makedirs(self.dir)
        on = {"SoundCloud Sync/Frostbite.mp3": b"\xff\xfbFROST" * 400, "SoundCloud Sync/Only here.mp3": b"\xff\xfbMINE" * 300,
              "Free/Not from the library.mp3": b"\xff\xfbFREE" * 200,
              "PIONEER/rekordbox/export.pdb": b"PDB" * 500, "PIONEER/USBANLZ/P016/0001/ANLZ0000.DAT": b"PMAI cues grid",
              "PIONEER/rekordbox/exportExt.pdb": b"EXT" * 9,
              "Engine Library/Database2/m.db": b"SQLite format 3\0 cues playlists history",
              "_Serato_/database V2": b"vrsn serato crates", "_Serato_/Subcrates/Gig.crate": b"crate",
              "_Serato_/History/Sessions/1.session": b"history", ".crate-id": b"usb-id-123"}
        self.files = on
        for rel, data in on.items():
            p = os.path.join(self.usb, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
            os.utime(p, (T0, T0))
        os.makedirs(os.path.join(self.usb, ".Spotlight-V100"))
        open(os.path.join(self.usb, ".Spotlight-V100", "store.db"), "wb").close()
        os.makedirs(self.src)
        with open(os.path.join(self.src, "Frostbite.mp3"), "wb") as f:
            f.write(on["SoundCloud Sync/Frostbite.mp3"])
        self.calls, self.fs, self.backups = [], "exfat", 0
        self.backed = [{"ok": True, "id": "x"}]
        # (the ids macOS knows the stick by; an erase gives the volume a new VolumeUUID, the disk keeps its own)
        self.disk = {"DiskUUID": "D-1", "TotalSize": 64_000_000_000, "MediaName": "Lexar USB Flash Drive",
                     "DeviceIdentifier": "disk9s1", "VolumeUUID": "V-1", "ParentWholeDisk": "disk9",
                     "Internal": False, "Removable": True, "Ejectable": True, "MountPoint": self.usb}
        self.after_erase = {"VolumeUUID": "V-2"}
        self.serial, self.erase_fails, self.remount = None, None, None  # (the stick's USB serial; an erase macOS
        self.trash = os.path.join(self.tmp, "Trash")  # refuses: its error; mounted again under another name)
        self.real_run = rebuild.RUN
        for x in (mock.patch.object(rebuild, "RUN", self.diskutil), mock.patch.object(rebuild, "TRASH", self.trash),
                  mock.patch.object(usb_tidy, "decks_open", lambda: set()),
                  mock.patch("usb_ask.ready", lambda d, u: True),
                  mock.patch.object(backup, "run", self.backup_run)):
            x.start()
            self.addCleanup(x.stop)

    def backup_run(self, dir, usb, src, keep=None, fail=None):
        self.backups += 1
        note = self.backed[0]
        if note is None and fail is not None:
            fail.append("the Mac's disk is full")
        return note

    def diskutil(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] == getattr(self.rebuild, "IOREG", None):  # (the I/O registry, only read: the stick's serial)
            tree = [{"idVendor": 5, "IORegistryEntryChildren": [{"BSD Name": "disk9"}]}
                    | ({"USB Serial Number": self.serial} if self.serial else {})]
            return subprocess.CompletedProcess(cmd, 0, plistlib.dumps(tree), b"")
        assert cmd[0] == self.rebuild.DISKUTIL and not cmd[-1].startswith("/Volumes"), cmd
        if cmd[1] == "eraseVolume" and self.erase_fails:  # (macOS refuses: nothing erased)
            return subprocess.CompletedProcess(cmd, 1, b"", self.erase_fails)
        if cmd[1] == "info":
            return subprocess.CompletedProcess(cmd, 0, plistlib.dumps(
                {"FilesystemType": self.fs, "FilesystemName": "ExFAT" if self.fs == "exfat" else "MS-DOS (FAT32)",
                 "VolumeName": "LEXAR"} | self.disk), b"")
        if cmd[1] == "eraseVolume":  # (the stand-in erase: the temp USB emptied)
            for n in os.listdir(self.usb):
                p = os.path.join(self.usb, n)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            self.disk |= self.after_erase
            if self.remount:
                os.rename(self.usb, self.remount)
                self.disk["MountPoint"] = self.remount
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    def erases(self):
        return [c for c in self.calls if c[1] == "eraseVolume"]

    def go(self, **kw):
        """His confirm, pressed on the button the last check readied (its token)."""
        return self.rebuild.go(self.dir, self.usb, self.src, token=self.rebuild._state(self.dir).get("token") or "", **kw)

    def going(self):
        return os.path.exists(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING))

    def everything(self):
        out = {}
        for root, dirs, names in os.walk(self.usb):
            for n in names:
                p = os.path.join(root, n)
                out[os.path.relpath(p, self.usb)] = (read(p), os.stat(p).st_mtime_ns)
        out.pop(".Spotlight-V100/store.db", None)
        return out

    def test_the_confirm_goes_only_with_the_plan_it_was_shown_for(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        first = self.rebuild._state(self.dir)["token"]
        self.rebuild.check(self.dir, self.usb, self.src)  # (another check since: a new plan, a new token)
        self.assertNotEqual(self.rebuild._state(self.dir)["token"], first)
        for token in (first, ""):
            self.assertFalse(self.rebuild.go(self.dir, self.usb, self.src, sh=lambda d: self.fail("started"), token=token))
            self.assertEqual(self.erases(), [])
            self.rebuild.check(self.dir, self.usb, self.src)
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(len(self.erases()), 1)

    def test_the_round_trip_puts_every_byte_back(self):
        before = self.everything()
        plan = self.rebuild.check(self.dir, self.usb, self.src)
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "ready")
        self.assertEqual((plan["songs"], self.rebuild.state(self.dir)["songs"]), (3, 3))
        self.assertEqual([c[1] for c in self.calls if c[0] == self.rebuild.DISKUTIL][-1], "info")  # (the check erases nothing)
        self.assertEqual(self.everything(), before)
        started = []
        self.assertTrue(self.go(sh=started.append))
        self.assertIn([self.rebuild.DISKUTIL, "eraseVolume", "ExFAT", "LEXAR", "disk9s1"], self.calls)
        self.assertEqual(self.everything(), before)  # (songs, rekordbox, Engine, Serato, history: byte for byte)
        self.assertEqual(started, [self.dir])  # (then the plug-in copy and the full check)
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "checking")
        self.assertFalse(os.path.exists(os.path.join(self.dir, self.rebuild.MARK)))
        self.assertFalse(self.going())  # (all back: let go, though what's held stays until its full check)

    def test_fat32_stays_fat32(self):
        self.fs = "msdos"
        self.rebuild.check(self.dir, self.usb, self.src)
        self.go(sh=lambda d: None)
        self.assertIn([self.rebuild.DISKUTIL, "eraseVolume", "MS-DOS FAT32", "LEXAR", "disk9s1"], self.calls)

    def test_songs_only_the_usb_has_are_on_this_mac_before_the_erase(self):
        plan = self.rebuild.secure(self.dir, self.usb, self.src)
        self.assertEqual(plan["files"]["SoundCloud Sync/Frostbite.mp3"][3], os.path.join(self.src, "Frostbite.mp3"))
        held = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR", "files")
        for rel in ("SoundCloud Sync/Only here.mp3", "Free/Not from the library.mp3", "_Serato_/database V2"):
            self.assertEqual(read(os.path.join(held, rel)), self.files[rel])
        self.assertNotIn(".Spotlight-V100/store.db", plan["files"])

    def refused(self, why):
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "refused")
        self.assertIn(why, st["why"])
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertFalse([c for c in self.calls if c[1] == "eraseVolume"])

    def test_refused_when_the_backup_fails(self):
        self.backed[0] = None
        self.refused("couldn't be backed up (the Mac's disk is full)")

    def test_refused_when_the_backup_doesnt_check_out(self):
        self.backed[0] = {"ok": False, "why": "rekordbox's export.pdb didn't read back"}
        self.refused("didn't check out (rekordbox's export.pdb didn't read back)")

    def test_refused_when_a_file_cant_be_read(self):
        real = self.rebuild.sha

        def sha(p):
            if p.endswith("Only here.mp3") and p.startswith(self.usb):
                raise OSError(5, "Input/output error")
            return real(p)
        with mock.patch.object(self.rebuild, "sha", sha):
            self.refused("SoundCloud Sync/Only here.mp3 on it can't be read (Input/output error)")

    def test_refused_with_no_room_on_this_mac(self):
        with mock.patch.object(self.rebuild.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(1, 1, 10)):
            self.refused("GB more free room")

    def test_refused_when_this_mac_fills_up_part_way(self):
        real = shutil.copy2

        def copy2(a, b, **kw):  # (as a full disk leaves it: the start of the file, then the error)
            if not b.endswith("Only here.mp3"):
                return real(a, b, **kw)
            with open(b, "wb") as f:
                f.write(b"\xff\xfb")
            raise OSError(28, "No space left on device", b)
        with mock.patch.object(self.rebuild.shutil, "copy2", copy2), \
                mock.patch.object(self.rebuild.macroom, "free", lambda p, need=0: 50 << 30):
            self.refused("SoundCloud Sync/Only here.mp3 couldn't be copied to this Mac (No space left on device)")
        held = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR", "files")
        self.assertFalse(os.path.exists(os.path.join(held, "SoundCloud Sync", "Only here.mp3")))

    def test_the_room_macos_gives_back_counts(self):
        gb = 1 << 30
        with mock.patch.object(self.rebuild.shutil, "disk_usage",
                               lambda p: shutil._ntuple_diskusage(460 * gb, 458 * gb, int(1.8 * gb))), \
                mock.patch.dict(self.rebuild.macroom._SAID, clear=True), \
                mock.patch.object(self.rebuild.macroom, "asked", lambda p: 5 * gb):
            self.assertTrue(self.rebuild.secure(self.dir, self.usb, self.src)["files"])

    def test_refused_for_another_format(self):
        self.fs = "apfs"
        self.refused("only exFAT and FAT32")

    def test_refused_while_a_dj_app_is_open(self):
        with mock.patch.object(usb_tidy, "decks_open", lambda: {"rekordbox"}):
            self.refused("rekordbox is open")

    def test_a_file_that_wont_go_back_stays_on_this_mac(self):
        real = self.rebuild.sha

        def sha(p):
            if os.path.basename(p).startswith(self.rebuild.PART) and read(p) == \
                    self.files["Free/Not from the library.mp3"] and self.rebuild.state(self.dir).get("stage") == "restoring":
                return "0" * 64
            return real(p)
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        with mock.patch.object(self.rebuild, "sha", sha):
            self.assertFalse(self.go(sh=lambda d: None))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "failed")
        self.assertIn("Free/Not from the library.mp3", st["why"])
        self.assertIn("press Rebuild this USB", st["why"])  # (the words match the failed state's buttons)
        self.assertEqual(read(os.path.join(self.dir, self.rebuild.HOLD, "LEXAR", "files", "Free",
                                           "Not from the library.mp3")), self.files["Free/Not from the library.mp3"])
        # its retry only puts back what's held, onto that disk: no new plan, no second erase
        self.assertTrue(self.going())
        backups = self.backups
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.rebuild.state(self.dir)["resume"])
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual((self.backups, len(self.erases())), (backups, 1))
        self.assertEqual(self.everything(), before)
        self.assertFalse(self.going())

    def test_a_cut_off_answer_from_the_disk_tool_is_a_plain_refusal(self):
        cut = plistlib.dumps({"VolumeName": "LEXAR"} | self.disk)[:-40]

        def bad(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 0, cut, b"")
        with mock.patch.object(self.rebuild, "RUN", bad):
            with self.assertRaises(self.rebuild.Refused):
                self.rebuild.info(self.usb)
            self.assertIsNone(self.rebuild.serial("disk9"))
        import usbroles
        with mock.patch.object(usbroles.subprocess, "run", bad), mock.patch.object(usbroles, "size", lambda p: 0):
            self.assertEqual(usbroles.info("/Volumes/crate-test-none")["id"], "")  # (asked of the disk tool: none, no crash)

    def test_a_confirm_readied_before_tokens_offers_a_new_check(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        st = self.rebuild._state(self.dir)
        self.rebuild.say(self.dir, **{k: v for k, v in st.items() if k not in ("at", "token")})  # (the old version's)
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "refused")  # (its Try again: a new check)
        self.assertIn("check it again", self.rebuild.state(self.dir)["why"])
        self.rebuild.check(self.dir, self.usb, self.src)
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "ready")
        self.assertTrue(self.go(sh=lambda d: None))

    def test_cut_short_mid_restore_never_plans_again_and_puts_it_all_back(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.put_back

        def crash(*a):  # (the Mac goes off half way through putting it back)
            raise KeyboardInterrupt
        with mock.patch.object(self.rebuild, "put_back", crash), self.assertRaises(KeyboardInterrupt):
            self.go(sh=lambda d: None)
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "failed")
        self.assertIn("press Rebuild this USB again", st["why"])
        plan = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR", "plan.json")
        kept = read(plan)
        with open(os.path.join(self.usb, "new since.mp3"), "wb") as f:  # (the erased USB: anything on it now
            f.write(b"x")  # is not what was made safe)
        backups = self.backups
        # another USB plugged in instead: refused, and what's held stays
        self.disk = self.disk | {"DiskUUID": "D-OTHER"}
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertIn("plug that USB in", self.rebuild.state(self.dir)["why"])
        self.disk["DiskUUID"] = "D-1"
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertEqual((read(plan), self.backups), (kept, backups))  # (never planned again)
        with mock.patch.object(self.rebuild, "put_back", real):
            self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(len(self.erases()), 1)
        got = self.everything()
        got.pop("new since.mp3")
        self.assertEqual(got, before)

    def test_main_stays_main_through_an_erase_cut_short(self):
        import usbroles
        env = mock.patch.dict(os.environ, {"CRATE_UUIDS": json.dumps({os.path.realpath(self.usb): "V-1"})})
        env.start()
        self.addCleanup(env.stop)
        usbroles.set_role(self.dir, self.usb, "main")
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.erase

        def erase(plan):  # (a new volume id, and the Mac goes off before the roles hear of it)
            back = real(plan)
            os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.usb): "V-2"})
            return back
        with mock.patch.object(self.rebuild, "erase", erase), \
                mock.patch.object(usbroles, "rekey", mock.Mock(side_effect=KeyboardInterrupt)), \
                self.assertRaises(KeyboardInterrupt):
            self.go(sh=lambda d: None)
        self.assertEqual(self.rebuild.going(self.dir)["was"], "V-1")
        self.assertEqual(usbroles.which(self.dir, self.usb)[1], "")  # (not known by its new id yet)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(usbroles.which(self.dir, self.usb), ("V-2", "main"))

    def test_main_stays_main_through_an_erase_the_record_never_heard_of(self):
        import usbroles
        env = mock.patch.dict(os.environ, {"CRATE_UUIDS": json.dumps({os.path.realpath(self.usb): "V-1"})})
        env.start()
        self.addCleanup(env.stop)
        usbroles.set_role(self.dir, self.usb, "main")
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.erase

        def erase(plan):  # (erased under a new volume id; the Mac goes off before the record says so)
            real(plan)
            os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.usb): "V-2"})
            raise KeyboardInterrupt
        with mock.patch.object(self.rebuild, "erase", erase), self.assertRaises(KeyboardInterrupt):
            self.go(sh=lambda d: None)
        self.assertFalse(self.rebuild.going(self.dir)["erased"])
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(usbroles.which(self.dir, self.usb), ("V-2", "main"))

    def test_a_second_press_never_runs_two(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        with self.rebuild.alone(self.dir) as got:  # (the first press, still going)
            self.assertTrue(got)
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
            self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertFalse(self.erases())

    def test_erased_under_its_own_name_when_its_backups_go_by_another(self):
        with mock.patch.object(self.backup, "named", lambda d, u: "LEXAR 2"):
            self.rebuild.check(self.dir, self.usb, self.src)
            self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(self.erases(), [[self.rebuild.DISKUTIL, "eraseVolume", "ExFAT", "LEXAR", "disk9s1"]])

    def test_another_device_before_the_erase_is_refused(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.disk["DeviceIdentifier"] = "disk7s1"  # (plugged out and in: another device now)
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertIn("isn't the disk that was made safe", self.rebuild.state(self.dir)["why"])
        self.disk["DeviceIdentifier"] = "disk9s1"
        real = self.rebuild.secure

        def swapped(*a):  # (swapped while its files were read, right before the erase)
            plan = real(*a)
            self.disk["DeviceIdentifier"] = "disk7s1"
            return plan
        self.rebuild.check(self.dir, self.usb, self.src)
        with mock.patch.object(self.rebuild, "secure", swapped):
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertFalse(self.erases())
        self.assertFalse(self.going())

    def test_another_disk_after_the_erase_gets_nothing(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.after_erase = {"VolumeUUID": "V-2", "DiskUUID": "D-OTHER"}
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "failed")
        self.assertIn("another disk came up", st["why"])
        self.assertEqual(os.listdir(self.usb), [])
        self.assertTrue(self.going())

    def test_his_dot_underscore_files_and_empty_folders_are_kept(self):
        for rel, data in (("Free/._Mine.mp3", b"\xff\xfbMINE too"), ("._apple", b"\x00\x05\x16\x07" + b"\0" * 80)):
            with open(os.path.join(self.usb, rel), "wb") as f:
                f.write(data)
        os.makedirs(os.path.join(self.usb, "Sets", "Empty"))
        self.rebuild.check(self.dir, self.usb, self.src)
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(read(os.path.join(self.usb, "Free", "._Mine.mp3")), b"\xff\xfbMINE too")
        self.assertTrue(os.path.isdir(os.path.join(self.usb, "Sets", "Empty")))
        self.assertFalse(os.path.exists(os.path.join(self.usb, "._apple")))  # (macOS's own sidecar: left out)

    def test_a_mac_file_changed_mid_rebuild_never_reaches_the_usb(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.erase

        def erase(plan):
            with open(os.path.join(self.src, "Frostbite.mp3"), "wb") as f:  # (re-tagged on the Mac meanwhile)
                f.write(b"\xff\xfbNEW TAGS" * 400)
            return real(plan)
        with mock.patch.object(self.rebuild, "erase", erase):
            self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(read(os.path.join(self.usb, "SoundCloud Sync", "Frostbite.mp3")),
                         self.files["SoundCloud Sync/Frostbite.mp3"])

    def test_every_file_is_read_afresh_on_the_confirm(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        p = os.path.join(self.usb, "Free", "Not from the library.mp3")
        new = b"\xff\xfbEDIT" * 200  # (the same size and time: only its bytes tell)
        with open(p, "wb") as f:
            f.write(new)
        os.utime(p, (T0, T0))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(read(p), new)

    def crash_in(self, name, after=False):
        """go, with the Mac going off at that step (after it ran, with after)."""
        real = getattr(self.rebuild, name)

        def crash(*a):
            if after:
                real(*a)
            raise KeyboardInterrupt
        with mock.patch.object(self.rebuild, name, crash), self.assertRaises(KeyboardInterrupt):
            self.go(sh=lambda d: self.fail("started"))

    def test_an_erase_macos_refused_puts_nothing_back_and_says_nothing_was_erased(self):
        import usb_ask
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.erase_fails = b"Unmount of disk9s1 failed"
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "refused")
        self.assertIn("Unmount of disk9s1 failed", st["why"])
        self.assertIn("nothing on it was erased or changed", st["why"])
        self.assertEqual(self.everything(), before)
        self.assertFalse(self.going())
        self.assertFalse(usb_ask.rebuilding(self.dir, self.usb))  # (copies to it may go on)
        self.assertFalse(os.path.exists(os.path.join(self.dir, self.rebuild.HOLD, "LEXAR")))
        self.assertEqual(len(os.listdir(self.trash)), 1)  # (what was held: in the Trash, never deleted)

    def test_cut_short_before_the_erase_never_copies_old_files_over_new(self):
        import usb_ask
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("erase")  # (between going.json and the erase)
        self.assertTrue(self.going())
        self.assertTrue(usb_ask.rebuilding(self.dir, self.usb))  # (nothing else writes to it meanwhile)
        pdb = os.path.join(self.usb, "PIONEER", "rekordbox", "export.pdb")
        with open(pdb, "wb") as f:  # (a gig since: the decks saved to it)
            f.write(b"NEWER" * 600)
        backups = self.backups
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "refused")
        self.assertIn("nothing on it was erased", st["why"])
        self.assertEqual(self.backups, backups + 1)  # (what changed: backed up afresh)
        self.assertFalse(self.going())
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(read(pdb), b"NEWER" * 600)
        self.assertFalse(self.erases())

    def test_cut_short_before_the_erase_with_nothing_changed_lets_go(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("erase")
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertIn("nothing on it was erased", self.rebuild.state(self.dir)["why"])
        self.assertFalse(self.going())
        self.assertEqual(self.everything(), before)
        self.assertEqual(len(os.listdir(self.trash)), 1)

    def test_ids_missing_on_both_never_make_it_the_same_disk(self):
        same, DISK = self.rebuild.same, self.rebuild.DISK
        a = {"TotalSize": 1, "MediaName": "Lexar", "DeviceIdentifier": "disk9s1"}
        self.assertFalse(same(a, dict(a), DISK))
        self.assertFalse(same(a | {"Serial": "S-1"}, a, DISK))  # (only one side has it)
        self.assertTrue(same(a | {"Serial": "S-1"}, a | {"Serial": "S-1"}, DISK))
        self.assertFalse(same(a | {"Serial": "S-1"}, a | {"Serial": "S-2"}, DISK))

    def test_a_twin_stick_is_never_written_by_a_resume(self):
        del self.disk["DiskUUID"]  # (an MBR stick: no DiskUUID, and this one says no USB serial)
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("put_back")  # (erased, proven, then the Mac went off)
        mine = self.disk
        self.disk = mine | {"VolumeUUID": "V-TWIN"}  # (another stick of the same make and size)
        with open(os.path.join(self.usb, "twin.mp3"), "wb") as f:
            f.write(b"twin")
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertIn("plug that USB in", self.rebuild.state(self.dir)["why"])
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(os.listdir(self.usb), ["twin.mp3"])
        os.remove(os.path.join(self.usb, "twin.mp3"))
        self.disk = mine  # (the very one: the volume id its erase gave it)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(self.everything(), before)

    def test_an_empty_stick_with_no_proof_of_its_erase_needs_its_own_id(self):
        del self.disk["DiskUUID"]
        self.serial = "SER-1"
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("erase", after=True)  # (erased, then the Mac went off before its proof was written)
        with open(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING)) as f:
            self.assertFalse(json.load(f).get("erased"))
        self.serial = "SER-2"  # (another stick like it)
        self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertIn("nothing proves this USB is that very one", self.rebuild.state(self.dir)["why"])
        self.assertEqual(self.everything(), {})
        self.serial = "SER-1"
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(self.everything(), before)

    def test_only_a_removable_drive_is_ever_erased(self):
        self.disk |= {"Internal": True}
        self.refused("removable drive")
        self.disk |= {"Internal": False}
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.secure

        def inside(*a):  # (what macOS says right before the erase)
            plan = real(*a)
            self.disk |= {"Removable": False, "Ejectable": False}
            return plan
        with mock.patch.object(self.rebuild, "secure", inside):
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertIn("removable drive", self.rebuild.state(self.dir)["why"])
        self.assertFalse(self.erases())
        self.assertFalse(self.going())

    def test_a_remount_under_another_name_is_found_by_its_device(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.remount = self.usb + " 1"
        with mock.patch.object(self.rebuild, "MOUNT_WAIT", 3), mock.patch.object(self.rebuild.time, "sleep", id):
            self.assertTrue(self.go(sh=lambda d: None))
        self.usb = self.remount
        self.assertEqual(self.everything(), before)

    def test_a_second_press_after_it_is_done_keeps_its_status(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "checking")
        self.assertEqual(len(self.erases()), 1)

    def test_the_device_id_moved_to_another_disk_is_never_erased(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.changed

        def replugged(*a):  # (unplugged while its files were looked over: disk9s1 is another disk now)
            got = real(*a)
            self.disk = self.disk | {"DiskUUID": "D-OTHER", "VolumeUUID": "V-OTHER"}
            return got
        with mock.patch.object(self.rebuild, "changed", replugged):
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(self.erases(), [])
        self.assertIn("another disk", self.rebuild.state(self.dir)["why"])
        self.assertFalse(self.going())
        self.assertEqual(self.everything(), before)

    def test_a_put_back_confirm_never_erases(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("put_back")  # (erased, then the Mac went off)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.rebuild.state(self.dir)["resume"])  # (the page offers only Put everything back)
        os.remove(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING))  # (its record gone meanwhile)
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertIn("check it again first", self.rebuild.state(self.dir)["why"])
        self.assertEqual(len(self.erases()), 1)  # (never a second erase he didn't confirm)

    def test_an_erase_confirm_never_puts_an_old_hold_back(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.assertFalse(self.rebuild.state(self.dir).get("resume"))
        self.rebuild._write(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING),
                            {"held": "LEXAR", "erased": True})  # (a record turning up after his confirm was offered)
        before = self.everything()
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertIn("check it again first", self.rebuild.state(self.dir)["why"])
        self.assertEqual((self.erases(), self.everything()), ([], before))

    def test_two_names_that_are_one_file_on_this_mac_are_never_erased(self):
        real = self.rebuild.every

        def every(top, *a, **kw):  # (exFAT tells "Frostbite.mp3" and "FROSTBITE.mp3" apart; this Mac doesn't)
            out = real(top, *a, **kw)
            if top == self.usb:
                out["SoundCloud Sync/FROSTBITE.mp3"] = out["SoundCloud Sync/Frostbite.mp3"]
            return out
        with mock.patch.object(self.rebuild, "every", every):
            self.assertFalse(self.rebuild.check(self.dir, self.usb, self.src))
            self.assertIn("would be one file on this Mac", self.rebuild.state(self.dir)["why"])
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(self.erases(), [])

    def test_another_disk_in_its_place_mid_restore_gets_nothing(self):
        import glob
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        real, swapped = self.rebuild.sha, []

        def sha(p):  # (the stick pulled after the first file, another disk mounted at its place)
            if os.path.basename(p).startswith(self.rebuild.PART) and not swapped:
                swapped.append(p)
                for m in glob.glob(os.path.join(self.usb, ".crate-rebuild-*")):
                    os.remove(m)
            return real(p)
        with mock.patch.object(self.rebuild, "sha", sha):
            self.assertFalse(self.go(sh=lambda d: None))
        self.assertTrue(swapped)
        self.assertEqual(self.everything(), {})  # (not one file written onto what's there now)
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "failed")
        self.assertTrue(self.going())  # (what's held stays, for a put-back onto that very stick)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(self.everything(), before)

    def test_a_restore_never_touches_a_file_of_his_named_like_its_scratch(self):
        hold = os.path.join(self.dir, self.rebuild.HOLD, "X", "files")
        os.makedirs(hold)
        for n in ("a.mp3", "b.mp3"):
            with open(os.path.join(hold, n), "wb") as f:
                f.write(b"HELD " + n.encode())
        files = {n: (9, T0 * 10**9, self.rebuild.sha(os.path.join(hold, n)), None) for n in ("a.mp3", "b.mp3")}
        plan = {"held": "X", "usb": self.usb, "files": files, "dirs": []}
        mine = {"a.mp3": b"his newer a", "a.mp3.crate-part": b"his", "b.mp3.crate-part": b"his too"}
        for n, data in mine.items():
            with open(os.path.join(self.usb, n), "wb") as f:
                f.write(data)
        that = self.rebuild.info(self.usb)["disk"]
        self.assertEqual(self.rebuild.put_back(self.dir, plan, missing=True, expect=that), [])
        for n, data in mine.items():  # (only what it lacked went back: his files, whatever their names, as they were)
            self.assertEqual(read(os.path.join(self.usb, n)), data)
        self.assertEqual(read(os.path.join(self.usb, "b.mp3")), b"HELD b.mp3")
        os.remove(os.path.join(self.usb, "b.mp3"))
        self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), [])
        self.assertEqual(read(os.path.join(self.usb, "b.mp3.crate-part")), b"his too")
        self.assertEqual(read(os.path.join(self.usb, "a.mp3")), b"HELD a.mp3")
        self.assertEqual([n for n in os.listdir(self.usb) if n.startswith((".crate-rebuild-", ".crate-part"))], [])  # (no scratch file or mark of its own left behind)

    def held_plan(self):
        hold = os.path.join(self.dir, self.rebuild.HOLD, "X", "files")
        os.makedirs(hold)
        with open(os.path.join(hold, "a.mp3"), "wb") as f:
            f.write(b"HELD a")
        files = {"a.mp3": (6, T0 * 10**9, self.rebuild.sha(os.path.join(hold, "a.mp3")), None)}
        return {"held": "X", "usb": self.usb, "files": files, "dirs": ["Empty"]}

    def test_a_restore_puts_nothing_on_another_disk_mounted_in_its_place(self):
        plan, that = self.held_plan(), dict(self.rebuild.info(self.usb)["disk"])
        before = set(os.listdir(self.usb))
        self.disk |= {"DiskUUID": "D-OTHER", "VolumeUUID": "V-OTHER"}  # (another stick at that very path now)
        self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), ["a.mp3", "Empty/"])
        self.assertEqual(set(os.listdir(self.usb)), before)  # (not even its mark)
        self.assertEqual(self.rebuild.put_back(self.dir, plan), ["a.mp3", "Empty/"])  # (nothing proven: nothing)
        self.disk |= {"DiskUUID": that["DiskUUID"], "VolumeUUID": that["VolumeUUID"]}
        self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), [])
        self.assertTrue(os.path.isdir(os.path.join(self.usb, "Empty")))

    def test_a_disk_tool_that_hangs_or_says_nonsense_stops_a_restore_plainly(self):
        plan, that = self.held_plan(), dict(self.rebuild.info(self.usb)["disk"])
        before = set(os.listdir(self.usb))
        real = self.diskutil

        def hangs(cmd, **kw):
            if cmd[0] == self.rebuild.DISKUTIL and cmd[1] == "info":
                raise subprocess.TimeoutExpired(cmd, 60)
            return real(cmd, **kw)

        def nonsense(cmd, **kw):
            if cmd[0] == self.rebuild.DISKUTIL and cmd[1] == "info":
                return subprocess.CompletedProcess(cmd, 0, b"not a plist", b"")
            return real(cmd, **kw)
        for bad, said in ((hangs, "took too long"), (nonsense, "couldn't say how it is formatted")):
            with mock.patch.object(self.rebuild, "RUN", bad):
                with self.assertRaises(self.rebuild.Refused) as e:
                    self.rebuild.info(self.usb)
                self.assertIn(said, str(e.exception))
                self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), ["a.mp3", "Empty/"])
            self.assertEqual(set(os.listdir(self.usb)), before)  # (nothing went on it, not even its mark)
        self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), [])  # (once macOS answers: put back)

    def test_a_folder_that_wont_go_back_is_said(self):
        plan, that = self.held_plan(), self.rebuild.info(self.usb)["disk"]
        with open(os.path.join(self.usb, "Empty"), "wb") as f:  # (a file of his where the folder goes)
            f.write(b"his")
        self.assertEqual(self.rebuild.put_back(self.dir, plan, expect=that), ["Empty/"])
        self.assertEqual(read(os.path.join(self.usb, "Empty")), b"his")

    def test_what_a_rebuild_put_back_stays_held_until_a_full_check(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.assertTrue(self.go(sh=lambda d: None))
        held = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR")
        self.assertTrue(os.path.isfile(os.path.join(held, "plan.json")))  # (the only copy till the stick is read)
        # (the id put_back proved, never the path read again: a stick swapped in under its name since isn't it)
        self.assertEqual(json.load(open(os.path.join(held, "plan.json")))["id"], "V-2")
        self.assertFalse(self.going())
        import time
        now = time.time() + 60
        with open(os.path.join(self.dir, "health.json"), "w") as f:  # (a quick check: what it read may be cached)
            json.dump({"at": int(now), "usb": "LEXAR", "gig": {"usb": "LEXAR", "ready": True}, "full": {}}, f)
        self.assertEqual(self.rebuild.tidy(self.dir, now + 60), [])
        import usbroles
        for uid in ("", "path:/another/LEXAR", usbroles.info(self.usb)["id"]):  # (another stick of that name
            # checked gig ready, the one at its path now included: never proof)
            with open(os.path.join(self.dir, "health.json"), "w") as f:
                json.dump({"at": int(now), "usb": "LEXAR", "gig": {"usb": "LEXAR", "ready": True},
                           "full": {"LEXAR": int(now)}, "uid": uid}, f)
            self.assertEqual(self.rebuild.tidy(self.dir, now + 60), [])
        with open(os.path.join(self.dir, "health.json"), "w") as f:  # (its full check, every file read afresh)
            json.dump({"at": int(now), "usb": "LEXAR", "gig": {"usb": "LEXAR", "ready": True},
                       "full": {"LEXAR": int(now)}, "uid": "V-2"}, f)  # (the erased stick's own volume id)
        self.assertEqual(len(self.rebuild.tidy(self.dir, now + 60)), 1)
        self.assertFalse(os.path.exists(held))

    def test_a_remount_under_another_name_is_never_checked_by_its_old_one(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.remount = self.usb + " 1"  # (another drive is called LEXAR now: usb.sh would check that one)
        with mock.patch.object(self.rebuild, "MOUNT_WAIT", 3), mock.patch.object(self.rebuild.time, "sleep", id):
            self.assertTrue(self.go(sh=lambda d: self.fail("started")))
        st = self.rebuild.state(self.dir)
        self.assertEqual(st["stage"], "done")
        self.assertIn('"LEXAR 1"', st["why"])
        self.assertIn("plug this USB out and in again", st["why"])
        self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertEqual(self.rebuild.state(self.dir)["stage"], "done")  # (a second press keeps it)
        self.usb = self.remount
        self.assertEqual(self.everything(), before)

    def test_a_check_that_stopped_while_making_it_safe_can_be_tried_again(self):
        self.rebuild.say(self.dir, stage="securing", usb="LEXAR")
        with self.rebuild.alone(self.dir) as got:  # (still running: as it is)
            self.assertTrue(got)
            self.assertEqual(self.rebuild.state(self.dir)["stage"], "securing")
        st = self.rebuild.state(self.dir)  # (its process gone: never stuck at "making it safe")
        self.assertEqual(st["stage"], "refused")
        self.assertIn("nothing on it was changed", st["why"])
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))


    def test_what_a_check_held_goes_to_the_trash_once_stale(self):
        import time
        self.rebuild.check(self.dir, self.usb, self.src)
        held, now = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR"), time.time()
        health = os.path.join(self.dir, "health.json")
        self.assertEqual(self.rebuild.tidy(self.dir, now + 86400), [])
        for h in ({"usb": "LEXAR", "gig": {"usb": "LEXAR", "ready": False},  # (plugged in and checked since, not clean)
                   "items": [{"part": "Songs on the USB", "what": "damaged"}]},
                  {"usb": "", "gig": None, "items": []},  # (a check of this Mac alone)
                  {"usb": "OTHER", "gig": {"usb": "OTHER", "ready": True}, "items": []}):  # (another stick)
            with open(health, "w") as f:
                json.dump({"at": now + 60, "full": {"LEXAR": now + 60}} | h, f)
            self.assertEqual(self.rebuild.tidy(self.dir, now + 120), [])
            self.assertTrue(os.path.isdir(held))
        import usbroles
        with open(health, "w") as f:  # (that USB's full check found it gig ready: that very stick, by its id)
            json.dump({"at": now + 60, "usb": "LEXAR", "gig": {"usb": "LEXAR", "ready": True}, "items": [],
                       "full": {"LEXAR": now + 60}, "uid": usbroles.info(self.usb)["id"]}, f)
        got = self.rebuild.tidy(self.dir, now + 120)
        self.assertEqual(len(got), 1)
        self.assertTrue(os.path.isfile(os.path.join(got[0], "plan.json")))  # (in the Trash, never deleted)
        self.assertFalse(os.path.exists(held))
        os.remove(health)
        self.rebuild.check(self.dir, self.usb, self.src)
        self.rebuild._write(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING), {"held": "LEXAR"})
        self.assertEqual(self.rebuild.tidy(self.dir, now + 8 * 86400), [])  # (a rebuild cut short: kept)
        os.remove(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING))
        self.assertEqual(len(self.rebuild.tidy(self.dir, now + 8 * 86400)), 1)  # (a week old)
        self.assertFalse(os.path.exists(held))

    def test_a_stick_swapped_while_it_was_made_safe_is_never_erased(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        real = self.rebuild.secure

        def swapped(*a):  # (another stick he once allowed, under the same name, in before its files were read)
            self.disk = self.disk | {"DiskUUID": "D-OTHER", "VolumeUUID": "V-OTHER"}
            return real(*a)
        with mock.patch.object(self.rebuild, "secure", swapped):
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
        self.assertIn("another disk", self.rebuild.state(self.dir)["why"])
        self.assertFalse(self.erases())
        self.assertFalse(self.going())

    def test_a_fixed_external_drive_is_never_erased(self):
        self.disk |= {"Removable": False, "Ejectable": False, "RemovableMediaOrExternalDevice": True}
        self.refused("removable drive")

    def test_anything_changed_while_it_was_made_safe_stops_the_erase(self):
        added = os.path.join(self.usb, "Free", "Added in Finder.mp3")
        opened, real = set(), self.rebuild.secure

        def file_added(*a):  # (a song dropped on it in Finder while its files were read)
            plan = real(*a)
            with open(added, "wb") as f:
                f.write(b"\xff\xfbNEW")
            return plan

        def app_opened(*a):  # (rekordbox opened meanwhile)
            plan = real(*a)
            opened.add("rekordbox")
            return plan
        for meanwhile, why in ((file_added, "changed while it was being made safe"), (app_opened, "rekordbox is open")):
            self.rebuild.check(self.dir, self.usb, self.src)
            with mock.patch.object(self.rebuild, "secure", meanwhile), \
                    mock.patch.object(usb_tidy, "decks_open", lambda: set(opened)):
                self.assertFalse(self.go(sh=lambda d: self.fail("started")))
            self.assertIn(why, self.rebuild.state(self.dir)["why"])
            self.assertFalse(self.erases())
            self.assertFalse(self.going())
            if os.path.exists(added):
                os.remove(added)

    def test_an_unreadable_rebuild_record_never_plans_again(self):
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("put_back")  # (erased, then cut short)
        plan = os.path.join(self.dir, self.rebuild.HOLD, "LEXAR", "plan.json")
        kept, backups = read(plan), self.backups
        for record in ("{", json.dumps({"held": "NOT THERE", "erased": True})):  # (going.json, then its plan)
            with open(os.path.join(self.dir, self.rebuild.HOLD, self.rebuild.GOING), "w") as f:
                f.write(record)
            self.assertIsNone(self.rebuild.check(self.dir, self.usb, self.src))
            st = self.rebuild.state(self.dir)
            self.assertEqual(st["stage"], "refused")
            self.assertIn("can't be read", st["why"])
            self.assertEqual((read(plan), self.backups), (kept, backups))  # (never planned again over it)
            self.assertFalse(self.go(sh=lambda d: self.fail("started")))
            self.assertEqual(len(self.erases()), 1)

    def test_a_resume_after_its_erase_never_overwrites_what_changed_since(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("put_back", after=True)  # (all back, then cut short before it let go)
        pdb = os.path.join(self.usb, "PIONEER", "rekordbox", "export.pdb")
        with open(pdb, "wb") as f:  # (a gig since: the decks saved to it)
            f.write(b"NEWER" * 600)
        os.remove(os.path.join(self.usb, "Free", "Not from the library.mp3"))
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.rebuild.state(self.dir)["missing"])
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(read(pdb), b"NEWER" * 600)
        got = self.everything()
        got.pop("PIONEER/rekordbox/export.pdb"), before.pop("PIONEER/rekordbox/export.pdb")
        self.assertEqual(got, before)
        self.assertEqual(len(self.erases()), 1)
        self.assertFalse(self.going())

    def test_a_restore_cut_mid_file_never_leaves_half_a_file(self):
        before = self.everything()
        self.rebuild.check(self.dir, self.usb, self.src)
        self.crash_in("erase", after=True)  # (erased, its proof never written)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        real = shutil.copyfile
        rel = "Free/Not from the library.mp3"

        def cut(a, b, *k, **kw):  # (the USB pulled half way through that one)
            if a.endswith(rel):
                with open(b, "wb") as f:
                    f.write(self.files[rel][:100])
                raise KeyboardInterrupt
            return real(a, b, *k, **kw)
        with mock.patch.object(self.rebuild.shutil, "copyfile", cut), self.assertRaises(KeyboardInterrupt):
            self.go(sh=lambda d: None)
        self.assertTrue(self.rebuild.check(self.dir, self.usb, self.src))
        self.assertTrue(self.go(sh=lambda d: None))
        self.assertEqual(self.everything(), before)  # (that file whole, and no half copy left beside it)

    def test_a_remount_cut_short_still_holds_off_copies(self):
        import usb_ask
        self.rebuild.check(self.dir, self.usb, self.src)
        self.remount = self.usb + " 1"
        with mock.patch.object(self.rebuild, "MOUNT_WAIT", 3), mock.patch.object(self.rebuild.time, "sleep", id):
            self.crash_in("put_back")
        self.assertTrue(usb_ask.rebuilding(self.dir, self.remount))
        self.assertTrue(usb_ask.rebuilding(self.dir, self.usb + " 2"))
        self.assertFalse(usb_ask.rebuilding(self.dir, os.path.join(self.tmp, "OTHER")))

    def test_the_disk_tool_is_never_run_for_real_under_a_test(self):
        with self.assertRaises(RuntimeError):
            self.real_run([self.rebuild.DISKUTIL, "list"])

    def test_never_by_itself(self):
        for f in ("usb.sh", "health.py", "dj.py", "selfcheck.py", "backup.py"):
            with open(os.path.join(HERE, f), encoding="utf-8") as fh:
                code = fh.read()
            self.assertNotIn('/rebuild.py"', code, f)  # (named in comments only: never started from here)
            self.assertNotIn("import rebuild", code, f)
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as fh:
            app = fh.read()
        self.assertEqual(app.count('"rebuild.py"'), 1)  # (only rebuild_start, from the page's buttons)
        self.assertIn('and (where or i.get("act") not in ("rebuild", "newusb"))', app)  # (never in Put it right all)


class CutShortHoldsOff(unittest.TestCase):
    """While a rebuild of a USB is cut short (its going.json), no copy or deck run writes to it."""

    def test_a_stick_renamed_since_is_still_held_off_by_its_own_id(self):
        import place, rebuild, usb_ask
        tmp = tempfile.mkdtemp(prefix="crate-going-")
        self.addCleanup(shutil.rmtree, tmp, True)
        dir, renamed, other = os.path.join(tmp, "app"), os.path.join(tmp, "GIG STICK"), os.path.join(tmp, "OTHER")
        for d in (dir, renamed, other):
            os.makedirs(d)
        rebuild._write(os.path.join(dir, rebuild.HOLD, "LEXAR", "plan.json"),
                       {"shown": "LEXAR", "volume": "LEXAR", "files": {}, "mark": "crate-id-1"})
        rebuild._write(os.path.join(dir, rebuild.HOLD, rebuild.GOING), {"held": "LEXAR", "erased": True})
        for at, i in ((renamed, "crate-id-1"), (other, "crate-id-2")):  # (its .thecrate put back, then renamed)
            os.makedirs(place.folder(at))
            place.noted(place.folder(at), i, [])
        self.assertTrue(usb_ask.rebuilding(dir, renamed))
        self.assertFalse(usb_ask.ready(dir, renamed))
        self.assertFalse(usb_ask.rebuilding(dir, other))  # (another stick, its own id: goes on)

    def test_nothing_writes_to_a_usb_whose_rebuild_was_cut_short(self):
        import rebuild, usb_ask
        tmp = tempfile.mkdtemp(prefix="crate-going-")
        self.addCleanup(shutil.rmtree, tmp, True)
        dir, usb, new = os.path.join(tmp, "app"), os.path.join(tmp, "LEXAR"), os.path.join(tmp, "NEW USB")
        for d in (dir, usb, new):
            os.makedirs(d)
        rebuild._write(os.path.join(dir, rebuild.HOLD, "LEXAR", "plan.json"),
                       {"shown": "LEXAR", "volume": "LEXAR", "files": {}})
        rebuild._write(os.path.join(dir, rebuild.HOLD, rebuild.GOING), {"held": "LEXAR", "erased": False})
        self.assertTrue(usb_ask.rebuilding(dir, usb))
        self.assertFalse(usb_ask.ready(dir, usb))  # (dj.py's deck runs and usb.sh's copy ask this)
        self.assertFalse(usb_ask.rebuilding(dir, new))  # (a new USB under another name goes on)
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable  # (usb.sh's plain one)
        ask = [py, os.path.join(HERE, "usb_ask.py"), "free", dir]
        self.assertEqual(subprocess.run(ask + [usb], capture_output=True).returncode, 4)
        self.assertEqual(subprocess.run(ask + [new], capture_output=True).returncode, 0)
        with open(os.path.join(dir, rebuild.HOLD, rebuild.GOING), "w") as f:
            f.write("{")  # (unreadable: every USB waits)
        self.assertTrue(usb_ask.rebuilding(dir, new))
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            sh = f.read()
        at = sh.index('if ! python3 "$DIR/usb_ask.py" free')
        self.assertLess(at, sh.index('backup.py" run'))
        self.assertLess(at, sh.index("rsync"))


class PageSide(unittest.TestCase):
    def setUp(self):
        import app
        self.app = app
        self.tmp = tempfile.mkdtemp(prefix="crate-page-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir, self.vol = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "vols")
        os.makedirs(os.path.join(self.vol, "LEXAR"))
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("LEXAR\n")
        self.started = []
        for x in (mock.patch.object(app, "DIR", self.dir), mock.patch.dict(os.environ, {"VOLUMES": self.vol}),
                  mock.patch.object(app.subprocess, "Popen", lambda cmd, **kw: self.started.append(cmd)),
                  mock.patch.object(app, "usb_copy", lambda: None), mock.patch.object(app, "dj_run", self.started.append)):
            x.start()
            self.addCleanup(x.stop)

    def health(self, at):
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"at": at}, f)

    def test_the_weekly_check_while_it_stays_plugged_in(self):
        self.health(T0)
        self.assertTrue(self.app.usb_weekly(T0 + self.app.WEEK + 1))
        self.assertEqual(self.started, [self.app.low([os.path.join(self.dir, "usb.sh")])])
        self.assertFalse(self.app.usb_weekly(T0 + self.app.WEEK + 60))  # (at most once a day)
        self.health(T0 + self.app.WEEK)
        self.assertFalse(self.app.usb_weekly(T0 + self.app.WEEK + 2 * 86400))

    def test_the_plug_in_mark_goes_with_the_usb(self):
        with open(os.path.join(self.dir, selfcheck.PLUG), "w") as f:
            f.write("1")
        os.rename(os.path.join(self.vol, "LEXAR"), os.path.join(self.vol, "OUT"))
        self.assertFalse(self.app.usb_weekly())
        self.assertFalse(os.path.exists(os.path.join(self.dir, selfcheck.PLUG)))

    def test_sync_and_fix_runs_the_plug_in_run(self):
        self.app.sync_fix_usb()
        self.assertEqual(self.started, [self.app.low([os.path.join(self.dir, "usb.sh")])])

    def test_the_erase_only_on_the_confirm_for_that_very_usb(self):
        import rebuild
        self.assertIsNone(self.app.rebuild_start())
        self.assertEqual(self.started[-1][2:4], ["check", self.dir])
        rebuild.say(self.dir, stage="ready", usb="LEXAR", songs=12, token="t-1")
        self.assertIn("Check the USB again", self.app.rebuild_start(True, "OTHER", 12, "t-1", "erase"))
        self.assertIn("Check the USB again", self.app.rebuild_start(True, "LEXAR", 11, "t-1", "erase"))
        # (a button shown for another check, of a same-named stick with as many songs: its token isn't this plan's)
        self.assertIn("Check the USB again", self.app.rebuild_start(True, "LEXAR", 12, "t-0", "erase"))
        self.assertIn("Check the USB again", self.app.rebuild_start(True, "LEXAR", 12))
        self.assertIn("Check the USB again", self.app.rebuild_start(True, "LEXAR", 12, "t-1", "resume"))  # (not that)
        self.assertEqual(self.started[-1][2], "check")
        self.assertIsNone(self.app.rebuild_start(True, "LEXAR", 12, "t-1", "erase"))
        self.assertEqual(self.started[-1][2], "go")
        self.assertEqual(self.started[-1][-1], "t-1")  # (rebuild.go checks it again under its lock)
        n = len(self.started)
        self.assertEqual(rebuild.state(self.dir)["stage"], "starting")  # (the ready state used up before the start)
        self.assertIsNone(self.app.rebuild_start(True, "LEXAR", 12, "t-1", "erase"))  # (a double press)
        self.assertIsNone(self.app.rebuild_start())
        self.assertEqual(len(self.started), n)

    def test_no_rebuild_while_a_copy_to_the_usb_runs(self):
        import rebuild
        rebuild.say(self.dir, stage="ready", usb="LEXAR", songs=12, token="t-1")
        with mock.patch.object(self.app, "usb_copy", lambda: {"pid": 1}):
            self.assertIn("A copy to the USB is still going", self.app.rebuild_start(True, "LEXAR", 12, "t-1", "erase"))
            self.assertIn("A copy to the USB is still going", self.app.rebuild_start())
        self.assertEqual(self.started, [])

    def items(self, *acts):
        where = os.path.join(self.vol, "LEXAR")
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"at": T0, "items": [{"part": "usb", "what": "x", "where": where, "fix": "fixable", "act": a}
                                           for a in acts]}, f)
        return where

    def test_its_rebuild_button_starts_only_the_check(self):
        where = self.items("rebuild")
        self.assertIsNone(self.app.health_fix({"where": where}))
        self.assertEqual([c[2:3] for c in self.started], [["check"]])  # (no deck run beside it)
        with open(os.path.join(self.dir, "health.json")) as f:
            i = json.load(f)["items"][0]
        self.assertEqual((i["act"], "own" in i), ("wait", False))
        self.assertIn("nothing on it is changed yet", i["do"])

    def test_its_new_usb_button_is_the_pages_own(self):
        where = self.items("newusb")
        self.assertIn("press New USB", self.app.health_fix({"where": where}))
        self.assertEqual(self.started, [])
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            self.assertIn("i.act === 'newusb' ? newUsb()", f.read())

    def test_rebuild_and_new_usb_are_never_in_the_bulk_buttons(self):
        import health
        self.items("rebuild")
        self.assertIsNone(self.app.health_plain())  # (only its own button: not the banner's Put it right)
        self.items("rebuild", "get")
        self.assertNotIn("more", self.app.health_plain()["say"])  # (the one it can put right, nothing more)
        where = os.path.join(self.vol, "LEXAR")
        g = health.gig([{"part": "USB", "what": "x", "where": where, "fix": "yours", "act": "newusb"}], where, "LEXAR")
        self.assertEqual((g["ready"], g["fix"]), (False, 0))
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            self.assertIn("G.ready || G.fix === 0 ? ''", f.read())  # (the gig card offers no Put it right then)

    def test_the_weekly_check_counts_from_this_usbs_own_full_check(self):
        with open(os.path.join(self.dir, "health.json"), "w") as f:  # (a quick check just now; LEXAR's full one long ago)
            json.dump({"at": T0 + self.app.WEEK, "full": {"LEXAR": T0, "OTHER": T0 + self.app.WEEK}}, f)
        self.assertTrue(self.app.usb_weekly(T0 + self.app.WEEK + 1))
        self.assertEqual(self.started, [self.app.low([os.path.join(self.dir, "usb.sh")])])

    def test_each_rebuild_alert_has_one_button(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        cut = page[page.index("if (H && H.cut && !live) {"):page.index("} else if (live) {")]
        failed = re.search(r"R\.stage === 'failed' \? \[(.*)\]\n", page).group(1)
        for alert in (cut, failed):
            self.assertEqual(alert.count("btn("), 1, alert)
            self.assertIn("btn('Rebuild this USB', rebuild)", alert)
        import rebuild
        self.assertNotIn("new USB", rebuild.CUT)  # (its words name only the button it has)

    def test_use_a_new_usb_never_puts_the_backup_back_on_the_worn_one(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        new = re.search(r"const newUsb = \(\) => \{(.*?)\};", page).group(1)
        self.assertIn("fixFrom = S.usb", new)  # (the worn-out stick noted)
        self.assertIn("fixBak = (S.backup && S.backup.mine) || S.usb", new)  # (and its backup, by backup.named's name)
        self.assertIn("good.find(g => g.name === (fixBak || fixFrom))", page)  # (that backup picked, even renamed)
        self.assertNotIn("good.find(g => g.name === fixFrom)", page)
        self.assertIn("$('moreUsb').open = true", new)  # (where another USB is chosen: open)
        form = page[page.index("if (!fixUsb) bk.append"):page.index("Put back the backup from")]
        self.assertIn("fixFrom && (fixFrom === S.usb || !S.usbIn)", form)  # (no Put it back until another is chosen)
        self.assertIn("Plug in the new USB and choose it", form)
        self.assertIn("R.stage === 'done' ? [el('span', { textContent: R.why })]", page)  # (rebuild.py's "done")

    def test_a_cut_short_rebuild_keeps_its_way_back_on_show(self):
        import rebuild
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"at": T0}, f)
        self.enterContext(mock.patch.object(self.app, "rb_running", lambda: False))
        self.assertFalse(self.app.health_state()["cut"])
        rebuild._write(os.path.join(self.dir, rebuild.HOLD, rebuild.GOING), {"held": "LEXAR"})
        self.assertTrue(self.app.health_state()["cut"])
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("&& (H.cut || Date.now() / 1000 - (R.at || 0) < 86400)", page)  # (however old)
        self.assertIn("if (H && H.cut && !live) {", page)  # (its state gone: still a way back)
        # the prompt is drawn again when its USB or its songs change, not only their number
        self.assertIn("H && H.usb, ((H && H.damaged) || []).map(d => [d.where, d.act, d.name])", page)

    def test_what_a_rebuild_holds_is_never_put_in_git(self):
        with open(os.path.join(HERE, ".gitignore"), encoding="utf-8") as f:
            ignored = f.read().split("\n")
        for name in ("usb-rebuild/", "rebuild.json", ".rebuilding", ".rebuild.lock", "usb-wear.json", ".usb-in"):
            self.assertIn(name, ignored)

    def test_the_page_knows_a_copy_is_going(self):
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count('"usbCopy": usb_copy()') + src.count('"usbCopy": copy'), 2)  # (both states the page reads)
        self.assertIn("copy = usb_copy()", src)


class PlugIn(unittest.TestCase):
    """usb.sh, read as text (never run here): the full check after the copy, once; a plug-in is counted."""

    def setUp(self):
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_the_check_runs_after_the_copy_and_the_decks(self):
        self.assertIn('CRATE_NO_HEALTH=1', self.sh)
        self.assertLess(self.sh.index('"$DIR/dj.py"'), self.sh.index('"$DIR/health.py"'))
        self.assertIn('--wait "$HW"', self.sh)

    def test_a_plug_in_is_counted_and_a_rebuild_is_left_alone(self):
        self.assertIn('.usb-in', self.sh)
        self.assertIn('"$DIR/selfcheck.py" plug "$DIR" "$DEST"', self.sh)  # (this mount of it, not a date)
        self.assertIn('.rebuilding', self.sh)
        self.assertLess(self.sh.index('.rebuilding'), self.sh.index('rsync'))
        # looked at again once the copy has its mark: a rebuild that started in between goes first
        mark = self.sh.index('echo "$$ checking 0${KEEP:+ keep $NAME}" >"$STATE"')
        self.assertLess(mark, self.sh.index('.rebuilding', mark), self.sh.index('rsync'))

    def test_no_eject_while_another_check_holds_it(self):
        self.assertIn('if [ "$HC" = 75 ]; then', self.sh)
        at = self.sh.index('if [ "$HC" = 75 ]; then')
        self.assertIn("HELD=1", self.sh[at:at + 200])

    def test_the_tour_and_faq_say_it(self):
        with open(os.path.join(HERE, "tour.js"), encoding="utf-8") as f:
            self.assertIn("Your USB updates by itself a minute after each change.", f.read())
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn('>Send to decks</button><span class="deckChip" id="decksSay" role="status" hidden></span>', page)
        self.assertIn("'USB synced and checked: '", page)
        self.assertNotIn("Update decks now", page)
        # the words match the buttons: a cut-short rebuild offers putting it all back; only Rebuild this USB erases
        self.assertIn("R.stage === 'failed' ? [el('span', { textContent: R.why }), btn('Rebuild this USB', rebuild)", page)
        self.assertIn("btn('Put everything back on '", page)
        self.assertNotIn("It never erases or formats anything,", page)
        self.assertIn("only Rebuild this USB does, after its own confirm", page)
        # one button per prompt, and each damaged song's own button is the Health card's (H.labels)
        self.assertIn("P.worn ? btn('Use a new USB', newUsb) : P.rebuild ? btn('Rebuild this USB', rebuild) : btn(", page)
        self.assertNotIn("textContent: 'Fix',", page)
        self.assertIn("songList(dmg, H.labels)", page)
        # Send to decks' result only for this USB's own check, once the copy is done
        self.assertIn("H.usb === (S.usb || '').trim()", page)


if __name__ == "__main__":
    unittest.main()
