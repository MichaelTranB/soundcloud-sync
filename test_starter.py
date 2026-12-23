"""Starter mode (starter.py, app.py starter_*): a new install's three questions and its one Set it up.

Temp folders only: a temp home, a temp app folder, VOLUMES for the USBs and CRATE_APPS for the Applications folders.
The safety check, the USB's role and the sync itself are stood in for; nothing reaches a real library or USB.

    python3 -m unittest test_starter
"""
import json, os, shutil, subprocess, tempfile, threading, time, unittest
from unittest import mock

import app, dj, starter

SONG = b"\0" * (600 * 1024)  # (bigger than starter.MIN: a song, not a sample)


def put(path, data=SONG):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class Detect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)

    def found(self, apps):
        with mock.patch.dict(os.environ, {"CRATE_APPS": apps, "HOME": self.home}):
            return starter.found()

    def test_the_apps_folders_are_read(self):
        os.makedirs(os.path.join(self.tmp, "Apps", "rekordbox 7", "rekordbox 7.app"))
        os.makedirs(os.path.join(self.tmp, "Apps", "Traktor Pro 4.app"))
        self.assertEqual(self.found(os.path.join(self.tmp, "Apps")), ["rekordbox", "traktor"])

    def test_a_library_in_the_home_folder_counts(self):
        os.makedirs(os.path.join(self.home, "Music", "_Serato_"))
        self.assertEqual(self.found(""), ["serato"])

    def test_a_test_that_names_no_apps_never_reads_this_macs(self):
        with mock.patch.dict(os.environ, {"HOME": self.home}):
            os.environ.pop("CRATE_APPS", None)
            self.assertEqual(starter.found(), [])


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir, self.home = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "home")
        self.out = os.path.join(self.home, "Music", "SoundCloud Sync")
        self.vols = os.path.join(self.tmp, "Volumes")
        self.apps = os.path.join(self.tmp, "Apps")
        for d in (self.dir, os.path.join(self.home, "Music"), os.path.join(self.vols, "DJUSB"), self.apps):
            os.makedirs(d)
        os.makedirs(os.path.join(self.apps, "Engine DJ.app"))
        self.music = os.path.join(self.home, "Music", "Mine")
        put(os.path.join(self.music, "Artist - One.mp3"))
        put(os.path.join(self.music, "Deep", "Artist - Two.flac"))
        put(os.path.join(self.music, "jingle.mp3"), b"\0" * 1024)  # (too small for a song)
        put(os.path.join(self.music, "Samples", "kick.wav"))  # (an app's own sounds)
        self.safety, self.roles, self.started = [], [], []
        run, popen = subprocess.run, subprocess.Popen

        def fake_run(args, *a, **k):  # the safety check stood in for; /bin/cp's clone stays real
            if any(str(x).endswith("safety.py") for x in args):
                self.safety.append(list(args))
                return subprocess.CompletedProcess(args, 0)
            return run(args, *a, **k)

        def fake_popen(args, *a, **k):  # usb.sh never starts
            if any(str(x).endswith("usb.sh") for x in args):
                self.started.append(list(args))
                return mock.Mock()
            return popen(args, *a, **k)
        for p in (mock.patch.dict(os.environ, {"HOME": self.home, "VOLUMES": self.vols, "CRATE_APPS": self.apps}),
                  mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.out),
                  mock.patch.object(app, "volumes", lambda: sorted(os.listdir(self.vols))),
                  mock.patch.object(app, "usb_roles", lambda fresh=False: {}),
                  mock.patch.object(app, "keep_now", lambda *a, **k: ""),
                  mock.patch.object(app, "_starter", {"t": None}),
                  mock.patch.object(app.usbroles, "set_role", lambda d, at, role: self.roles.append((at, role))),
                  mock.patch.object(app.usbroles, "no_main", lambda d: self.roles.append(("", "none"))),
                  mock.patch.object(app.subprocess, "run", fake_run),
                  mock.patch.object(app.subprocess, "Popen", fake_popen)):
            p.start()
            self.addCleanup(p.stop)

    def rec(self):
        return starter.load(self.dir) or {}

    def go(self, **kw):
        body = {"app": "rekordbox", "usb": "DJUSB", "music": self.music, **kw}
        code, reply = app.starter_post({"go": body})
        if code == 200:
            app._starter["t"].join(10)
        return code, reply

    def wait(self, stage):
        end = time.time() + 10
        while self.rec().get("stage") != stage and time.time() < end:
            time.sleep(.02)
        self.assertEqual(self.rec().get("stage"), stage)

    def test_a_new_install_is_asked_with_each_answer_picked(self):
        v = app.starter_view()
        self.assertEqual((v["stage"], v["app"], v["usbs"], v["usb"]), ("ask", "engine", ["DJUSB"], ""))
        self.assertEqual([a["id"] for a in v["apps"] if a["found"]], ["engine"])
        self.assertEqual((v["music"], v["musicName"]), (os.path.join(self.home, "Music"), "~/Music"))
        self.assertTrue(starter.on(self.rec()))

    def test_an_install_that_already_works_never_sees_it(self):
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("OLDUSB\n")
        self.assertEqual(app.starter_view()["stage"], "off")
        os.remove(os.path.join(self.dir, "usb.txt"))
        self.assertEqual(app.starter_view()["stage"], "off")  # (decided once)
        self.assertFalse(starter.on(self.rec()))

    def test_a_main_app_picked_in_options_counts_as_set_up(self):
        dj.set_options(self.dir, {"mainApp": "serato"})
        self.assertEqual(app.starter_view()["stage"], "off")

    def test_set_it_up_copies_the_songs_in_and_waits_for_the_sheet(self):
        put(os.path.join(self.out, "ARTIST - one.mp3"))  # (already in: never twice)
        put(os.path.join(self.music, "Thrown.mp3"))
        with open(os.path.join(self.dir, "usb-thrown.tsv"), "w") as f:
            f.write(f"{os.path.join(self.out, 'Thrown.mp3')}\t{len(SONG)}\n")
        app.starter_view()
        code, reply = self.go()
        self.assertEqual((code, reply["stage"]), (200, "copying"))
        rec = self.rec()
        self.assertEqual(rec["stage"], "check")
        self.assertEqual({k: rec["n"][k] for k in ("copied", "had", "thrown", "full", "failed")},
                         {"copied": 1, "had": 1, "thrown": 1, "full": 0, "failed": 0})
        self.assertEqual(sorted(os.listdir(self.out)), ["ARTIST - one.mp3", "Artist - Two.flac"])
        self.assertEqual(rec["made"]["copied"], ["Artist - Two.flac"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "Deep", "Artist - Two.flac")))  # (a copy)
        self.assertEqual(dj._saved(self.dir).get("mainApp"), "rekordbox")
        self.assertEqual(app.read("usb.txt"), "DJUSB")
        self.assertEqual(self.roles, [(os.path.join(self.vols, "DJUSB"), "main")])
        self.assertEqual(self.started, [])  # (the USB's copy waits for the sync)
        self.assertEqual(len(self.safety), 1)
        self.assertEqual(self.safety[0][-3:], ["check", self.dir, self.out])
        self.assertFalse(os.path.exists(os.path.join(self.dir, starter.PROGRESS)))

    def test_a_main_app_you_picked_is_never_changed(self):
        starter.save(self.dir, {"stage": "ask", "more": False})
        dj.set_options(self.dir, {"mainApp": "serato"})
        self.assertEqual(self.go()[0], 200)
        self.assertEqual(dj._saved(self.dir).get("mainApp"), "serato")
        self.assertNotIn("appSet", self.rec()["made"])

    def test_later_leaves_the_usb_alone(self):
        app.starter_view()
        self.assertEqual(self.go(usb="", app="traktor")[0], 200)
        self.assertEqual((app.read("usb.txt"), self.roles), ("", []))
        self.assertNotIn("mainApp", dj._saved(self.dir))  # (Traktor isn't a Main app choice: only noted)
        self.assertEqual(self.rec()["app"], "traktor")

    def test_go_refuses_what_it_cant_do(self):
        app.starter_view()
        os.makedirs(os.path.join(self.home, "Empty"))
        put(os.path.join(self.vols, "DJUSB", "Music", "On USB.mp3"))
        for kw, said in (({"app": "winamp"}, "Pick your DJ app"), ({"usb": "GONE"}, "isn't plugged in"),
                         ({"music": os.path.join(self.home, "Nope")}, "isn't there"),
                         ({"music": os.path.join(self.home, "Empty")}, "No songs"),
                         ({"music": os.path.join(self.vols, "DJUSB", "Music")}, "isn't on that USB")):
            code, reply = app.starter_post({"go": {"app": "rekordbox", "usb": "DJUSB", "music": self.music, **kw}})
            self.assertEqual(code, 400, kw)
            self.assertIn(said, reply["error"])
        self.assertEqual(self.rec()["stage"], "ask")
        self.assertFalse(os.path.exists(self.out))

    def test_the_sheets_go_sends_it_then_it_is_done(self):
        app.starter_view()
        self.go()
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            self.assertIsNone(app.safe_answer({"go": True}))
        rec = self.rec()
        self.assertEqual(rec["stage"], "sending")
        self.assertEqual(app.starter_view()["stage"], "sending")  # (it has only just started)
        starter.update(self.dir, sentAt=time.time() - 20)
        with mock.patch.object(app, "starter_busy", lambda: True):
            self.assertEqual(app.starter_view()["stage"], "sending")  # (still writing)
        starter.update(self.dir, sentAt=time.time() - 20)
        row = {"id": "20261222-101010", "at": time.time() - 18}
        with mock.patch.object(app, "starter_busy", lambda: False), \
                mock.patch.object(app.safesync, "history", lambda d: [row]):
            v = app.starter_view()
        self.assertEqual((v["stage"], v["undo"]), ("done", True))
        self.assertEqual(self.rec()["made"]["sync"], row["id"])

    def test_a_sync_go_outside_set_it_up_leaves_it_alone(self):
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            app.safe_answer({"go": True})
        self.assertIsNone(starter.load(self.dir))

    def test_undo_takes_it_all_back(self):
        app.starter_view()
        self.go()
        starter.update(self.dir, stage="done")
        code, reply = app.starter_post({"undo": True})
        self.assertEqual(code, 200)
        self.wait("ask")
        self.assertEqual(os.listdir(self.out), [])
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, ".Trash"))), ["Artist - One.mp3", "Artist - Two.flac"])
        self.assertNotIn("mainApp", dj._saved(self.dir))
        self.assertEqual(app.read("usb.txt"), "")
        self.assertEqual(self.roles[-1], ("", "none"))
        self.assertTrue(os.path.exists(os.path.join(self.music, "Artist - One.mp3")))  # (your folder as it was)
        self.assertIsNone(self.rec().get("made"))
        self.assertTrue(app.starter_view()["undone"])  # (its done line)
        self.go()
        self.assertFalse(app.starter_view()["undone"])

    def test_undo_keeps_what_you_changed_since(self):
        app.starter_view()
        self.go()
        starter.update(self.dir, stage="done")
        dj.set_options(self.dir, {"mainApp": "engine"})
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("OTHER\n")
        app.starter_post({"undo": True})
        self.wait("ask")
        self.assertEqual((dj._saved(self.dir).get("mainApp"), app.read("usb.txt")), ("engine", "OTHER"))

    def test_undo_takes_the_sync_back_first_and_only_the_newest(self):
        app.starter_view()
        self.go()
        starter.note(self.dir, sync="20261222-101010")
        starter.update(self.dir, stage="done")
        rows = [{"id": "20261222-101010", "at": 1}, {"id": "20261222-111111", "at": 2}]
        undone = []
        with mock.patch.object(app.safesync, "history", lambda d: rows), \
                mock.patch.object(app, "safe_undo", lambda b: undone.append(b["id"])), \
                mock.patch.object(app, "_safe", {"plan": None, "undo": None}):
            code, reply = app.starter_post({"undo": True})
            self.assertEqual(code, 400)
            self.assertIn("Newer syncs", reply["error"])
            self.assertFalse(app.starter_view()["undo"])
            rows.pop()
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            self.wait("ask")
        self.assertEqual(undone, ["20261222-101010"])

    def test_close_and_more(self):
        app.starter_view()
        self.assertTrue(app.starter_post({"more": True})[1]["more"])
        self.assertFalse(starter.on(self.rec()))
        starter.update(self.dir, more=False)
        self.assertEqual(app.starter_post({"close": True})[1]["stage"], "off")  # (not now: every option shows)
        self.assertTrue(self.rec()["more"])
        starter.update(self.dir, stage="done", more=False)
        v = app.starter_post({"close": True})[1]
        self.assertEqual((v["stage"], v["hide"]), ("done", True))  # (the card goes, the extras stay behind More)
        self.assertTrue(starter.on(self.rec()))
        starter.update(self.dir, stage="sending")
        self.assertEqual(app.starter_post({"close": True})[0], 400)

    def test_the_keep_open_line_says_songs_are_coming_in(self):
        hold = threading.Event()
        app._starter["t"] = threading.Thread(target=hold.wait, daemon=True)
        app._starter["t"].start()
        self.addCleanup(hold.set)
        starter.tell(self.dir, 5, 20)
        self.assertEqual(app.keep_work()[1][0], "Bringing in your songs · 5 of 20")
        starter.update(self.dir, step="safe")
        self.assertEqual(app.keep_work()[1][0], "Checking your songs")

    def test_a_copy_that_died_asks_again(self):
        app.starter_view()
        starter.update(self.dir, stage="copying")
        v = app.starter_view()
        self.assertEqual(v["stage"], "ask")
        self.assertIn("Set it up again", v["error"])


if __name__ == "__main__":
    unittest.main()
