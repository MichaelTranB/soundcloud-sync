"""Checks for turning a USB's own lossless songs into MP3s (usb_mp3.py). Run with the private Python, with ffmpeg
and lame installed:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usb_mp3

Made-up songs on a temp folder stand in for the USB, and another for iCloud Drive: nothing of yours is touched."""
import errno, json, os, subprocess, tempfile, unittest
from unittest import mock

CLOUD = os.environ.get("CRATE_ICLOUD") or tempfile.mkdtemp()  # one stand-in iCloud for every test file
os.environ["CRATE_ICLOUD"] = CLOUD

import backup, mp3, usb_mp3 as um  # noqa: E402
backup.CLOUD = CLOUD

FF = mp3.tool("ffmpeg")


def song(path, rate=44100, codec="flac"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=f=220:d=5:r={rate},volume='0.2+0.6*sin(t)':eval=frame", "-ac", "2", "-c:a", codec, path],
                   check=True)


@unittest.skipUnless(FF and mp3.tool("lame"), "needs ffmpeg and lame")
class UsbMp3(unittest.TestCase):
    def setUp(self):
        self.dir, self.usb = tempfile.mkdtemp(), tempfile.mkdtemp()
        song(self.usb + "/Contents/A/one.flac")
        song(self.usb + "/Contents/B/two.wav", rate=96000, codec="pcm_s24le")
        song(self.usb + "/Contents/B/three.flac")
        open(self.usb + "/Contents/B/three.mp3", "wb").close()  # an MP3 by that name is there already
        song(self.usb + "/PIONEER/rec.flac")  # the decks' own folders are never walked
        song(self.usb + "/SoundCloud Sync/mine.flac")  # The Crate's own folder: mp3.py looks after it
        song(self.usb + "/Contents/.hidden.flac")
        self.ours = mock.patch.object(um, "ours", lambda usb, dir: {um.nfc(os.path.realpath(usb + "/SoundCloud Sync"))})
        self.ours.start()
        import rekordbox_usb  # (rekordbox open on this Mac must not change what the tests see)
        self.rb = mock.patch.object(rekordbox_usb, "running", lambda: False)
        self.rb.start()

    def tearDown(self):
        self.rb.stop()
        self.ours.stop()

    def test_waiting(self):
        self.assertEqual(um.waiting(self.dir, self.usb),
                         ["/Contents/A/one.flac", "/Contents/B/three.flac", "/Contents/B/two.wav"])

    def test_off_leaves_the_usb(self):
        with mock.patch.object(backup, "cloud", return_value=CLOUD):
            self.assertEqual(um.run(self.dir, self.usb), 0)
        self.assertFalse(os.path.exists(self.usb + "/Contents/A/one.mp3"))

    def test_names(self):
        self.assertEqual(um.target("/Contents/A/one.flac"), "/Contents/A/one.mp3")
        self.assertEqual(um.hidden("/Contents/A/one.flac"), "/Contents/A/.one.crate-usbmp3.mp3")

    def test_make_and_keep(self):
        rel, err, _ = um.make(self.usb, "/Contents/B/two.wav")
        self.assertIsNone(err)
        self.assertEqual(um.rate_of(self.usb + um.hidden(rel)), 48000)  # 96k comes down to a rate an MP3 holds
        to, sha = um.keep(self.dir, self.usb, rel)
        self.assertTrue(to.startswith(CLOUD) and to.endswith("/Contents/B/two.wav"))
        self.assertEqual(sha, um.sha(self.usb + rel))
        self.assertEqual(um.keep(self.dir, self.usb, rel)[0], to)  # kept once, even when asked twice

    def test_swap_without_libraries(self):
        rel = "/Contents/A/one.flac"
        um.make(self.usb, rel)
        songs = {rel: {"mp3": um.target(rel), "rate": 44100}}
        um.swap(self.dir, self.usb, songs)
        self.assertTrue(os.path.isfile(self.usb + "/Contents/A/one.mp3"))
        self.assertTrue(os.path.isfile(self.usb + rel))  # the original stays until iCloud has it
        self.assertFalse(os.path.exists(self.usb + um.hidden(rel)))

    def test_swap_failure_puts_back(self):
        rel = "/Contents/A/one.flac"
        um.make(self.usb, rel)
        with mock.patch.object(um, "check", side_effect=RuntimeError("no")):
            with self.assertRaises(RuntimeError):
                um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100}})
        self.assertFalse(os.path.exists(self.usb + "/Contents/A/one.mp3"))
        self.assertTrue(os.path.isfile(self.usb + rel))

    def test_give_back_only_once_uploaded(self):
        rel = "/Contents/A/one.flac"
        um.make(self.usb, rel)
        to, sha = um.keep(self.dir, self.usb, rel)
        um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100}})
        rec = um.load(self.dir)
        rec["pending"][um.key(self.usb, rel)] = {"kept": to, "sha": sha, "mp3": um.target(rel),
                                                 "size": os.path.getsize(self.usb + rel)}
        with mock.patch.object(backup, "look", return_value={to: "u"}):  # still uploading
            self.assertEqual(um.give_back(self.dir, self.usb, rec), 0)
        self.assertTrue(os.path.isfile(self.usb + rel))
        with mock.patch.object(backup, "look", return_value={to: "e"}):  # up, and its room here given back
            self.assertEqual(um.give_back(self.dir, self.usb, rec), 1)
        self.assertFalse(os.path.exists(self.usb + rel))
        self.assertTrue(os.path.isfile(self.usb + "/Contents/A/one.mp3"))
        with open(os.path.join(self.dir, um.REC)) as f:
            self.assertEqual(json.load(f)["pending"], {})

    def test_give_back_leaves_a_changed_original(self):
        rel = "/Contents/A/one.flac"
        um.make(self.usb, rel)
        to, sha = um.keep(self.dir, self.usb, rel)
        um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100}})
        rec = um.load(self.dir)
        rec["pending"][um.key(self.usb, rel)] = {"kept": to, "sha": sha, "mp3": um.target(rel), "size": 1}
        with mock.patch.object(backup, "look", return_value={to: "c"}):
            self.assertEqual(um.give_back(self.dir, self.usb, rec), 0)
        self.assertTrue(os.path.isfile(self.usb + rel))
        self.assertIn(um.key(self.usb, rel), rec["skip"])

    def test_give_back_leaves_a_same_size_edit(self):
        rel = "/Contents/A/one.flac"
        um.make(self.usb, rel)
        to, sha = um.keep(self.dir, self.usb, rel)
        um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100}})
        rec = um.load(self.dir)
        rec["pending"][um.key(self.usb, rel)] = {"kept": to, "sha": "0" * 64, "mp3": um.target(rel),
                                                  "size": os.path.getsize(self.usb + rel)}
        with mock.patch.object(backup, "look", return_value={to: "c"}):
            self.assertEqual(um.give_back(self.dir, self.usb, rec), 0)
        self.assertTrue(os.path.isfile(self.usb + rel))

    def test_twin_is_used_not_made_again(self):
        rel = "/Contents/A/one.flac"
        self.assertFalse(um.twin(self.usb, "/Contents/B/three.flac"))  # an empty MP3 by that name is no twin
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=880:d=5:r=44100", "-ac", "2", "-c:a", "libmp3lame",
                        "-b:a", "320k", self.usb + um.target(rel)], check=True)
        self.assertFalse(um.twin(self.usb, rel))  # as long and 320, but another song: no twin
        subprocess.run([FF, "-v", "error", "-y", "-i", self.usb + rel, "-c:a", "libmp3lame", "-b:a", "320k",
                        self.usb + um.target(rel)], check=True)
        self.assertTrue(um.twin(self.usb, rel))
        before = os.path.getmtime(self.usb + um.target(rel))
        um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100, "twin": True}})
        self.assertEqual(os.path.getmtime(self.usb + um.target(rel)), before)  # left as it was: one copy
        with mock.patch.object(um, "check", side_effect=RuntimeError("no")):
            with self.assertRaises(RuntimeError):
                um.swap(self.dir, self.usb, {rel: {"mp3": um.target(rel), "rate": 44100, "twin": True}})
        self.assertTrue(os.path.isfile(self.usb + um.target(rel)))  # a twin is never taken away on a put-back

    def eject_on_its_way(self):  # (Eject all USBs pressed for this USB: its run holds its lock, still waiting)
        import ejectall, time
        fd = ejectall._lock(self.dir)
        self.addCleanup(os.close, fd)
        ejectall._save(self.dir, {"pid": os.getpid(), "phase": "waiting", "at": time.time(),
                                  "sticks": [{"name": os.path.basename(self.usb), "state": "waiting", "said": ""}]})

    def logged(self):
        with open(os.path.join(self.dir, "dj.log")) as f:
            return f.read()

    def test_an_eject_on_its_way_leaves_the_usb(self):  # (asked once the lock is had: nothing on the USB touched)
        left = self.usb + um.hidden("/Contents/A/one.flac")
        open(left, "wb").close()  # (a run cut short left this: a run that starts takes it away)
        self.eject_on_its_way()
        with mock.patch.object(backup, "cloud", return_value=CLOUD), \
                mock.patch.object(um, "give_back", side_effect=AssertionError("touched the USB")):
            self.assertEqual(um.run(self.dir, self.usb), 0)
        self.assertTrue(os.path.exists(left))
        self.assertIn("USB MP3: not started on", self.logged())
        self.assertNotIn("USB MP3 PROBLEM", self.logged())

    def test_stops_between_batches_for_an_eject(self):  # (it holds its lock for hours otherwise: the eject waits)
        real = um.swap

        def swap(dir, usb, songs):  # (Eject all USBs is pressed while the first batch is made)
            real(dir, usb, songs)
            self.eject_on_its_way()
        with mock.patch.multiple(um, BATCH=1, same=lambda d, u: True, stop_why=lambda d, u, n: "", swap=swap,
                                 give_back=lambda d, u, r: 0), \
                mock.patch.multiple(backup, cloud=mock.Mock(return_value=CLOUD), quota=mock.Mock(return_value=None)), \
                mock.patch.object(um.mp3, "load", return_value={"on": True, "to": "mp3"}), \
                mock.patch.object(um.macroom, "free", return_value=50 << 30):  # (however full this Mac is)
            self.assertEqual(um.run(self.dir, self.usb), 0)
        self.assertTrue(os.path.isfile(self.usb + "/Contents/A/one.mp3"))  # (the batch it was on finished)
        self.assertFalse(os.path.exists(self.usb + "/Contents/B/two.mp3"))  # (the next batch never began)
        self.assertFalse(os.path.exists(self.usb + um.hidden("/Contents/B/two.wav")))
        self.assertIn("USB MP3: stopped after 1 for Eject all USBs. 2 left; it carries on next time.", self.logged())
        self.assertNotIn("USB MP3 PROBLEM", self.logged())

    def test_a_mac_that_fills_up_part_way_stops_cleanly(self):
        os.remove(self.usb + "/Contents/B/three.mp3")  # (all three are to be made, in one batch)
        real, asked = um.keep, []

        def keep(dir, usb, rel):  # (room for the first original, none for the next)
            asked.append(rel)
            if len(asked) > 1:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(dir, usb, rel)
        with mock.patch.multiple(um, BATCH=3, same=lambda d, u: True, stop_why=lambda d, u, n: "", keep=keep,
                                 give_back=lambda d, u, r: 0), \
                mock.patch.object(um.os.path, "ismount", return_value=True), \
                mock.patch.multiple(backup, cloud=mock.Mock(return_value=CLOUD), quota=mock.Mock(return_value=None)), \
                mock.patch.object(um.mp3, "load", return_value={"on": True, "to": "mp3"}), \
                mock.patch.object(um.macroom, "free", return_value=50 << 30):
            um.run(self.dir, self.usb)
        self.assertEqual(len(asked), 2)  # (the next song isn't tried on a full disk)
        self.assertTrue(os.path.isfile(self.usb + "/Contents/A/one.mp3"))  # (its original is kept: swapped)
        for rel in ("/Contents/B/two.wav", "/Contents/B/three.flac"):  # (as they were, no half MP3 beside them)
            self.assertTrue(os.path.isfile(self.usb + rel))
            self.assertFalse(os.path.exists(self.usb + um.hidden(rel)))
        self.assertIn(um.NO_ROOM, self.logged())
        self.assertNotIn("couldn't keep the original", self.logged())
        self.assertEqual(len(um.waiting(self.dir, self.usb, um.load(self.dir))), 2)  # (not marked as ones that can't be)

    def test_its_wait_for_room_stops_for_an_eject(self):
        self.eject_on_its_way()
        with mock.patch.object(um.macroom, "free", return_value=0), \
                mock.patch.object(um, "give_back", side_effect=AssertionError("waited on")):
            self.assertFalse(um.room(self.dir, self.usb, 1, um.load(self.dir)))

    def test_no_icloud_changes_nothing(self):
        with mock.patch.object(backup, "cloud", return_value=""):
            self.assertEqual(um.run(self.dir, self.usb), 1)
        self.assertFalse(os.path.exists(self.usb + "/Contents/A/one.mp3"))
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertIn("USB MP3 PROBLEM", f.read())


if __name__ == "__main__":
    unittest.main()
