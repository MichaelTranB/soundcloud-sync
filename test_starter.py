"""Starter mode (starter.py, app.py starter_*): a new install's three questions and its one Set it up.

Temp folders only: a temp home, a temp app folder, VOLUMES for the USBs and CRATE_APPS for the Applications folders.
The safety check, the USB's role and the sync itself are stood in for; nothing reaches a real library or USB.

    python3 -m unittest test_starter
"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

import app, dj, starter
from test_autodecks import Folders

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
        self.safety, self.roles, self.started, self.open, self.left = [], [], [], [], []
        run, popen = subprocess.run, subprocess.Popen

        def fake_run(args, *a, **k):  # the safety check stood in for; /bin/cp's clone stays real
            if any(str(x).endswith("safety.py") for x in args):
                self.safety.append(list(args))
                return subprocess.CompletedProcess(args, 0)
            return run(args, *a, **k)

        def fake_popen(args, *a, **k):  # usb.sh never starts, nor the DJ tools' setup (a big download)
            if any(str(x).endswith("usb.sh") for x in args):
                self.started.append(list(args))
                return mock.Mock()
            if any("dj-setup" in str(x) for x in args):
                self.fail("the DJ tools' setup started")
            return popen(args, *a, **k)
        for p in (mock.patch.dict(os.environ, {"HOME": self.home, "VOLUMES": self.vols, "CRATE_APPS": self.apps}),
                  mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.out),
                  mock.patch.object(app, "volumes", lambda: sorted(os.listdir(self.vols))),
                  mock.patch.object(app, "usb_roles", lambda fresh=False: {}),
                  mock.patch.object(app, "keep_now", lambda *a, **k: ""),
                  mock.patch.object(app, "_starter", {"t": None, "lock": threading.RLock()}),
                  mock.patch.object(app, "_tools", {"t": None, "sent": 0.0}),
                  mock.patch.object(app, "apps_open", lambda: set(self.open)),  # (never this Mac's own apps)
                  mock.patch.object(app, "apps_left", lambda: set(self.left)),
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
        app.starter_view()
        put(os.path.join(self.out, "ARTIST - one.mp3"))  # (already in: never twice)
        put(os.path.join(self.music, "Thrown.mp3"))
        with open(os.path.join(self.dir, "usb-thrown.tsv"), "w") as f:
            f.write(f"{os.path.join(self.out, 'Thrown.mp3')}\t{len(SONG)}\n")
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
        row = {"id": "20261222-101010", "at": time.time()}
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
        rows = [{"id": "20261222-101010", "at": time.time()}, {"id": "20261222-111111", "at": time.time() + 1}]
        undone = []

        def undo(body):  # (Sync history's Undo: that row undone)
            undone.append(body["id"])
            rows[0]["undone"] = True
        with mock.patch.object(app.safesync, "history", lambda d: rows), \
                mock.patch.object(app, "safe_undo", undo), \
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
        starter.update(self.dir, stage="check", more=False)  # (its songs wait for your answer: Keep the songs or Undo)
        self.assertEqual(app.starter_post({"close": True}), (409, {"error": "Keep the songs or Undo", "starter": "check"}))
        self.assertEqual(app.starter_post({"more": True})[0], 409)  # (More asks the same first: never lifted by itself)
        self.assertFalse(self.rec()["more"])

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
        self.assertEqual((v["stage"], v["error"]), ("ask", "Setting up stopped partway"))

    def test_done_needs_its_sync_in_sync_history(self):
        app.starter_view()
        self.go()
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            app.safe_answer({"go": True})
        starter.update(self.dir, sentAt=time.time() - 20)
        rows = []
        with mock.patch.object(app, "starter_busy", lambda: False), \
                mock.patch.object(app.safesync, "history", lambda d: rows):
            self.open[:], self.left[:] = ["rekordbox", "Serato DJ Pro"], ["rekordbox"]
            v = app.starter_view()
            self.assertEqual((v["stage"], v["wait"]), ("sending", ["rekordbox"]))  # (left alone: it was open)
            self.open[:] = []
            v = app.starter_view()  # (closed, and no sync wrote anything: back to its step)
            self.assertEqual((v["stage"], v["error"]), ("check", "Your decks didn't get the songs"))
            rows.append({"id": "20261222-090000", "at": float(self.rec()["startAt"]) - 60})  # (one before it: not it)
            starter.update(self.dir, stage="sending", sentAt=time.time() - 20)
            self.assertEqual(app.starter_view()["stage"], "check")
            starter.update(self.dir, stage="sending", sentAt=time.time() - 20)
            rows.append({"id": "20261222-101010", "at": time.time()})
            v = app.starter_view()
        self.assertEqual((v["stage"], v["undo"], v.get("wait")), ("done", True, None))
        self.assertEqual(self.rec()["made"]["sync"], "20261222-101010")

    def test_undo_never_takes_songs_a_newer_sync_sent(self):
        app.starter_view()
        self.go()
        starter.note(self.dir, sync="20261222-101010")
        starter.update(self.dir, stage="done")
        rows = [{"id": "20261222-101010", "at": time.time()}]
        undone = []

        def undo(body):  # (Sync history's Undo, while a sync of something else runs meanwhile)
            undone.append(body["id"])
            rows[0]["undone"] = True
            rows.append({"id": "20261222-111111", "at": time.time() + 1})
        with mock.patch.object(app.safesync, "history", lambda d: rows), mock.patch.object(app, "safe_undo", undo), \
                mock.patch.object(app, "_safe", {"plan": None, "undo": None}):
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            self.wait("done")
        self.assertIn("Newer syncs", self.rec()["error"])
        self.assertEqual(sorted(os.listdir(self.out)), ["Artist - One.mp3", "Artist - Two.flac"])  # (kept)
        self.assertEqual(dj._saved(self.dir).get("mainApp"), "rekordbox")

    def test_two_set_it_ups_at_once_start_one(self):
        app.starter_view()
        real = starter.has_songs
        hold = threading.Event()
        self.addCleanup(hold.set)
        both = threading.Barrier(2)

        def has_songs(folder, music):  # (both get past the quick checks before either claims it)
            if folder == self.music:
                both.wait(5)
            return real(folder, music)
        got = {}

        def tab(name, app_id, usb):
            got[name] = app.starter_post({"go": {"app": app_id, "usb": usb, "music": self.music}})
        bring = starter.bring
        with mock.patch.object(app.starter, "has_songs", has_songs), \
                mock.patch.object(app.starter, "bring", lambda *a, **k: (hold.wait(10), bring(*a, **k))[1]):
            ts = [threading.Thread(target=tab, args=("a", "rekordbox", "DJUSB")),
                  threading.Thread(target=tab, args=("b", "serato", ""))]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
            codes = sorted(c for c, _ in got.values())
            self.assertEqual(codes, [200, 409])
            won = "a" if got["a"][0] == 200 else "b"
            lost = got["b" if won == "a" else "a"][1]
            self.assertEqual((lost["error"], lost["stage"]), ("Already setting up", "copying"))
            hold.set()
            app._starter["t"].join(10)
        made = self.rec()["made"]
        self.assertEqual(made["app"], "rekordbox" if won == "a" else "serato")
        self.assertIsNone(made["appWas"])  # (the Main app before it: none, never the other tab's pick)
        self.assertEqual(made["usbWas"], "")
        self.assertFalse([f for f in os.listdir(self.out) if f.endswith(".part")])
        self.assertEqual(self.rec()["stage"], "check")
        code, reply = app.starter_post({"go": {"app": "engine", "usb": "", "music": self.music}})
        self.assertEqual(code, 409)  # (and once it's past asking: not again)

    def test_a_second_go_after_one_stopped_keeps_what_the_first_did(self):
        app.starter_view()
        put(os.path.join(self.out, "Artist - One.mp3"))
        dj.set_options(self.dir, {"mainApp": "rekordbox"})
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("DJUSB\n")
        t0 = time.time() - 600
        starter.update(self.dir, stage="ask", startAt=t0, made={
            "app": "rekordbox", "appWas": None, "appSet": True, "usb": "DJUSB", "usbWas": "", "usbSet": True,
            "copied": ["Artist - One.mp3"]})
        self.assertEqual(self.go()[0], 200)
        rec = self.rec()
        self.assertEqual(sorted(rec["made"]["copied"]), ["Artist - One.mp3", "Artist - Two.flac"])
        self.assertEqual({k: rec["made"].get(k) for k in ("appSet", "appWas", "usbSet", "usbWas")},
                         {"appSet": True, "appWas": None, "usbSet": True, "usbWas": ""})
        self.assertEqual((rec["startAt"], rec["n"]["copied"], rec["n"]["had"]), (t0, 2, 0))
        starter.update(self.dir, stage="done")
        app.starter_post({"undo": True})
        self.wait("ask")
        self.assertEqual(os.listdir(self.out), [])  # (both attempts' songs: Undo's)
        self.assertEqual((dj._saved(self.dir).get("mainApp"), app.read("usb.txt")), (None, ""))

    def test_an_old_install_with_only_songs_never_sees_it(self):
        put(os.path.join(self.out, "Old - Song.mp3"))
        self.assertEqual(app.starter_view()["stage"], "off")

    def test_go_on_the_sheet_waits_while_songs_come_in(self):
        starter.save(self.dir, {"stage": "copying", "more": False})
        with mock.patch.object(app, "sync_fix_usb", lambda: self.fail("synced")):
            self.assertIn("still coming in", app.safe_answer({"go": True}))

    # ---- a hold always ends: each held stage shows the button that ends it, after a restart too (no thread) ----
    def held_at(self, stage, **kw):
        """Set it up part way through with one song copied in, as the app finds it after a restart."""
        put(os.path.join(self.out, "Artist - One.mp3"))
        made = {"app": "rekordbox", "appWas": None, "usb": "", "usbWas": "", "copied": ["Artist - One.mp3"],
                **kw.pop("made", {})}
        starter.save(self.dir, {"stage": stage, "more": False, "startAt": time.time() - 600, "made": made, **kw})
        app._starter["t"] = None  # (the app started again: the thread that did it is gone)

    def runs(self, press=""):
        """Whether a deck run goes now (dj.py run, for real, with its passes stood in for)."""
        ran = []
        with mock.patch.object(dj, "once", lambda *a, **k: ran.append(1)), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None), mock.patch.object(dj, "rb_open", lambda: False), \
                mock.patch.object(dj.safesync, "begin", lambda *a, **k: None), \
                mock.patch.dict(os.environ, {dj.usbroles.PRESS: press} if press else {}):
            dj.run(self.dir, self.out, self.vols)
        return bool(ran)

    def test_a_restart_while_songs_come_in_asks_try_again(self):
        self.held_at("copying")
        v = app.starter_view()
        self.assertEqual((v["stage"], v["held"], v["error"]), ("ask", "sheet", "Setting up stopped partway"))
        self.assertEqual(self.rec()["made"]["copied"], ["Artist - One.mp3"])  # (still Undo's)
        self.assertFalse(self.runs() or self.runs("1"))  # (every sync waits, your press too)
        self.assertEqual(app.safe_answer({"go": True}), "Finish Set it up first")
        self.assertEqual(self.go()[0], 200)  # (Try again)
        self.assertEqual(self.rec()["stage"], "check")

    def test_the_app_starting_mid_copy_asks_before_any_page_opens(self):
        self.held_at("copying")
        app.starter_restarted()
        self.assertEqual((self.rec()["stage"], self.rec()["error"], starter.held(self.dir)),
                         ("ask", "Setting up stopped partway", "sheet"))
        os.remove(os.path.join(self.dir, starter.FILE))
        app.starter_restarted()
        self.assertIsNone(starter.load(self.dir))

    def test_a_restart_mid_undo_shows_finish_undo(self):
        self.held_at("undoing", made={"sync": "20261222-101010"})
        rows = [{"id": "20261222-101010", "at": time.time() - 300}]
        undone = []

        def undo(body):
            undone.append(body["id"])
            rows[0]["undone"] = True
        with mock.patch.object(app.safesync, "history", lambda d: rows), mock.patch.object(app, "safe_undo", undo), \
                mock.patch.object(app, "_safe", {"plan": None, "undo": None}):
            v = app.starter_view()
            self.assertEqual((v["stage"], v["held"], v.get("stuck"), v["error"]), ("undoing", "busy", True, "Undo stopped partway"))
            self.assertEqual(app.starter_post({"close": True}), (400, {"error": "Press Finish undo"}))
            self.assertEqual(app.safe_answer({"go": True}), "Press Finish undo")
            self.assertFalse(self.runs("1"))
            self.assertEqual(app.starter_post({"undo": True})[0], 200)  # (Finish undo)
            self.wait("ask")
        self.assertEqual(undone, ["20261222-101010"])
        self.assertEqual(os.listdir(self.out), [])
        self.assertEqual(starter.held(self.dir), "")
        self.assertTrue(self.runs())

    def test_finish_undo_goes_on_from_where_it_got_to(self):
        """Each step can run twice: the sync already undone, one song already in the Trash, the app put back."""
        self.held_at("undoing", made={"sync": "20261222-101010", "appSet": True, "usbSet": True, "usb": "DJUSB",
                                      "copied": ["Artist - One.mp3", "Artist - Two.flac"]})
        rows = [{"id": "20261222-101010", "at": time.time() - 300, "undone": True}]
        with open(os.path.join(self.dir, dj.OPTS), "w") as f:  # (what Set it up picked, still as it left them)
            json.dump({"mainApp": "rekordbox"}, f)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("DJUSB\n")
        with mock.patch.object(app.safesync, "history", lambda d: rows), \
                mock.patch.object(app, "safe_undo", lambda body: self.fail("undone twice")):
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            self.wait("ask")
        self.assertEqual(os.listdir(os.path.join(self.home, ".Trash")), ["Artist - One.mp3"])
        self.assertEqual((dj._saved(self.dir).get("mainApp"), app.read("usb.txt"), self.roles), (None, "", [("", "none")]))
        self.assertEqual(app.starter_post({"undo": True}), (400, {"error": "Nothing to undo"}))

    def test_an_undo_that_fails_stays_on_finish_undo(self):
        self.held_at("check")
        with mock.patch.object(app.starter, "take_back", mock.Mock(side_effect=OSError("disk"))):
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            app._starter["t"].join(10)
        v = app.starter_view()
        self.assertEqual((v["stage"], v.get("stuck"), v["error"]), ("undoing", True, "Undo stopped partway"))
        self.assertEqual(app.starter_post({"undo": True})[0], 200)
        self.wait("ask")

    def test_a_restart_mid_send_goes_back_to_send_to_decks(self):
        self.held_at("sending", sentAt=time.time() - 60)
        with mock.patch.object(app, "starter_busy", lambda: False):
            v = app.starter_view()
        self.assertEqual((v["stage"], v["held"], v["error"]), ("check", "sheet", "Your decks didn't get the songs"))

    def test_nothing_to_send_still_ends(self):
        """USB Later and no library yet: the run goes all the way round, Sync history gets no row, and it is done."""
        self.held_at("sending", sentAt=time.time() - 20)
        self.assertTrue(self.runs("1"))
        with mock.patch.object(app, "starter_busy", lambda: False):
            v = app.starter_view()
        self.assertEqual((v["stage"], v["held"], v["error"]), ("done", "", ""))
        self.held_at("sending", sentAt=time.time() + 5)  # (a run from before Go: not it)
        with mock.patch.object(app, "starter_busy", lambda: False):
            self.assertEqual(app.starter_view()["stage"], "sending")

    def test_keep_the_songs_ends_it_and_syncs_go_again(self):
        for stage in ("check", "ask"):
            self.held_at(stage)
            self.assertFalse(self.runs("1"))
            code, v = app.starter_post({"keep": True})
            self.assertEqual((code, v["stage"], v["hide"], v["held"], v["undo"]), (200, "done", True, "", False))
            self.assertTrue(self.runs())  # (they go to your decks with the next sync)
            self.assertEqual(os.listdir(self.out), ["Artist - One.mp3"])
        self.held_at("check")
        self.assertTrue(app.starter_post({"keep": True, "more": True})[1]["more"])  # (More's Keep the songs)
        self.held_at("copying")
        app._starter["t"] = threading.Thread(target=threading.Event().wait, args=(5,), daemon=True)
        app._starter["t"].start()
        self.assertEqual(app.starter_post({"keep": True}), (400, {"error": "Wait for it to finish"}))
        starter.save(self.dir, {"stage": "done", "more": False})
        self.assertEqual(app.starter_post({"keep": True}), (400, {"error": "Nothing to keep"}))

    def test_mores_undo_takes_it_back_and_shows_every_option(self):
        self.held_at("check")
        code, v = app.starter_post({"undo": True, "more": True})
        self.assertEqual((code, v["more"]), (200, True))
        self.wait("ask")
        self.assertEqual(os.listdir(self.out), [])

    def post(self, path, body):  # (a page's press, as the app takes it)
        raw = json.dumps(body).encode()
        h = app.Handler.__new__(app.Handler)
        h.path = path
        h.headers = {"Host": f"localhost:{app.PORT}", "Origin": f"http://localhost:{app.PORT}", "Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        got = {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_POST()
        return got

    def test_presses_that_write_wait_and_say_where(self):
        self.held_at("check")
        no = {"error": "Finish Set it up first", "starter": "check"}
        for path in set(app.STARTER_HOLDS) - {"/api/usb/ok"}:  # (the USB's OK: just below, by its answer)
            self.assertEqual(app.starter_holds(path, {}), no, path)
        for path in ("/api/usb/ok", "/api/dj/usb-ok"):
            self.assertEqual(app.starter_holds(path, {"yes": True}), no)
            self.assertIsNone(app.starter_holds(path, {"yes": False}))  # (Not now: nothing written)
        self.assertIsNone(app.starter_holds("/api/dj/sync-answer", {"go": True}))  # (only Go passes)
        self.assertIsNone(app.starter_holds("/api/starter", {"keep": True}))
        self.assertEqual(self.post("/api/copy", {}), {"code": 409, "reply": no})  # (Copy Now)
        self.assertEqual(self.post("/api/dj/put", {}), {"code": 409, "reply": no})  # (Put back)
        self.assertEqual(self.started, [])  # (usb.sh never started)
        self.held_at("ask")
        self.assertEqual(self.post("/api/dj/sync-answer", {"go": True})["reply"],
                         {"error": "Finish Set it up first", "starter": "ask"})
        for stage in ("sending", "done"):
            starter.update(self.dir, stage=stage)
            self.assertIsNone(app.starter_holds("/api/copy", {}), stage)

    def test_an_install_without_it_is_never_held(self):
        """Every install from before Starter mode: no starter.json, and none is made."""
        self.assertIsNone(starter.load(self.dir))
        for path in (*app.STARTER_HOLDS, "/api/usb/ok", "/api/dj/sync-answer", "/api/dj/learn", "/m/api/sync",
                     "/api/dj/options"):
            self.assertIsNone(app.starter_holds(path, {"yes": True, "go": True}))
        self.assertEqual((starter.held(self.dir), starter.waits(self.dir), starter.waits(self.dir, "1"), app.starter_go_no()),
                         ("", "", "", ""))
        self.assertTrue(self.runs() and self.runs("1"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, starter.FILE)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, starter.RAN)))

    # ---- a send that didn't go through (starter.ran said why): the plain problem, its one button, the hold kept ----
    def view(self, **kw):
        with mock.patch.object(app, "starter_busy", lambda: False), \
                mock.patch.object(app, "usb_asking", lambda: kw.get("asking")):
            return app.starter_view()

    def test_a_send_that_failed_says_why_and_tries_again(self):
        self.held_at("sending", sentAt=time.time() - 20)
        starter.ran(self.dir, time.time() - 10, "Engine DJ couldn't be updated")
        v = self.view()
        self.assertEqual((v["stage"], v["held"], v["error"], v.get("fix")),
                         ("check", "sheet", "Engine DJ couldn't be updated", None))
        self.assertFalse(self.runs() or self.runs("1"))  # (the hold stays)
        self.assertEqual(self.post("/api/dj/put", {})["code"], 409)
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            self.assertIsNone(app.safe_answer({"go": True}))  # (Try again: Go on What will change)
        self.assertEqual((self.rec()["stage"], self.rec()["error"]), ("sending", ""))
        self.assertEqual(self.view()["stage"], "sending")  # (no run since: still on its way)
        starter.update(self.dir, sentAt=time.time() - 20)
        self.assertTrue(self.runs("1"))  # (and this time it went)
        v = self.view()
        self.assertEqual((v["stage"], v["held"], v["error"]), ("done", "", ""))

    def test_a_usb_that_waits_for_its_ok_asks_on_the_line(self):
        self.held_at("sending", sentAt=time.time() - 20, made={"usb": "DJUSB"})
        starter.ran(self.dir, time.time() - 10, "Your USB needs your OK", fix="ok")
        asking = {"state": "ask", "id": "AAAA-1111", "name": "DJUSB"}
        v = self.view(asking=asking)
        self.assertEqual((v["stage"], v["held"], v["error"], v["fix"], v["okId"], v["okLabel"]),
                         ("check", "sheet", "Your USB needs your OK", "ok", "AAAA-1111", "Go ahead"))
        asking["state"] = "no"
        self.assertEqual(self.view(asking=asking)["okLabel"], "Allow")  # (Not now was said before)
        asking["state"] = "ok"
        v = self.view(asking=asking)
        self.assertEqual((v["error"], v.get("fix")), ("Your USB wasn't updated", None))  # (Try again)
        v = self.view()
        self.assertEqual((v["error"], v.get("fix")), ("Plug your USB back in", None))
        self.assertEqual(self.post("/api/dj/put", {})["code"], 409)
        stick, said = os.path.join(self.vols, "DJUSB"), []
        with mock.patch.object(app, "asked", lambda: ("AAAA-1111", stick, "ask")), \
                mock.patch.object(app.usb_ask, "state", lambda d, at: "ask"), \
                mock.patch.object(app.usb_ask, "answer", lambda d, at, yes: said.append((at, yes))), \
                mock.patch.object(app.usbroles, "which", lambda *a, **k: ("AAAA-1111", None)), \
                mock.patch.object(app, "state", lambda: {}):
            self.assertEqual(self.post("/api/usb/ok", {"yes": True})["code"], 200)  # (Go ahead on the line)
        self.assertEqual((said, len(self.started)), ([(stick, True)], 1))
        self.assertEqual((self.rec()["stage"], self.rec()["error"], self.rec()["fix"]), ("sending", "", ""))
        starter.update(self.dir, sentAt=time.time() - 20)
        self.assertTrue(self.runs("1"))
        self.assertEqual(self.view()["stage"], "done")

    def test_its_usb_waiting_for_its_ok_asks_with_no_run_to_say_so(self):
        self.held_at("sending", sentAt=time.time() - 20, made={"usb": "DJUSB"})  # (no deck run came round)
        v = self.view(asking={"state": "ask", "id": "AAAA-1111", "name": "DJUSB"})
        self.assertEqual((v["stage"], v["error"], v["fix"], v["okId"], v["okLabel"]),
                         ("check", "Your USB needs your OK", "ok", "AAAA-1111", "Go ahead"))
        with mock.patch.object(app, "usb_asking", lambda: {"state": "ask", "id": "AAAA-1111", "name": "DJUSB"}):
            self.assertIsNone(app.starter_holds("/api/usb/ok", {"yes": True, "id": "AAAA-1111"}))
            self.assertIsNone(app.starter_holds("/api/dj/usb-ok", {"yes": True}))
            self.assertIsNotNone(app.starter_holds("/api/usb/ok", {"yes": True, "id": "BBBB-2222"}))  # (not its USB)
        self.held_at("sending", sentAt=time.time() - 20, made={"usb": "DJUSB"})
        v = self.view(asking={"state": "ask", "id": "BBBB-2222", "name": "OTHER"})  # (another USB's question)
        self.assertEqual((v["stage"], v["error"], v.get("fix")), ("check", "Your decks didn't get the songs", None))

    def two_sticks(self):
        """Set it up's own USB (DJUSB, Main, AAAA-1111) and one you keep up to date (SPARE, BBBB-2222), each with
        things on it; its send at check, waiting for Main's OK. Returns each answer given, by stick."""
        main, spare = os.path.join(self.vols, "DJUSB"), os.path.join(self.vols, "SPARE")
        os.makedirs(spare)
        self.ids, self.ask_of, self.main_out, said = {main: "AAAA-1111", spare: "BBBB-2222"}, {main: "ask", spare: "ask"}, False, []
        for p in (mock.patch.object(app.usbroles, "main_in", lambda d, vol=None: "" if self.main_out else main),
                  mock.patch.object(app.usbroles, "which", lambda d, at, vol=None: (self.ids.get(at, ""), None)),
                  mock.patch.object(app.usbroles, "kept", lambda d, vol=None: [("SPARE", spare)]),
                  mock.patch.object(app.usb_ask, "state", lambda d, at: self.ask_of[at]),
                  mock.patch.object(app.usb_ask, "what", lambda d, o, at: {"name": os.path.basename(at), "state": "ask"}),
                  mock.patch.object(app.usb_ask, "answer", lambda d, at, yes: said.append((os.path.basename(at), yes))),
                  mock.patch.object(app, "state", lambda: {})):
            p.start()
            self.addCleanup(p.stop)
        self.held_at("check", error="Your USB needs your OK", fix="ok", made={"usb": "DJUSB"})
        return said

    def test_another_usbs_go_ahead_waits_while_its_own_usb_is_asked(self):
        said = self.two_sticks()
        for body in ({"yes": True, "id": "BBBB-2222"}, {"yes": True}):  # (SPARE's card; an older page's, no id)
            self.ask_of[os.path.join(self.vols, "DJUSB")] = "ask" if body.get("id") else "no"  # (no id: SPARE asked)
            for path in ("/api/usb/ok", "/api/dj/usb-ok"):
                got = self.post(path, body)
                self.assertEqual((got["code"], got["reply"].get("starter")), (409, "check"), (path, body))
        self.assertEqual((said, self.started, self.rec()["stage"], self.rec()["fix"]), ([], [], "check", "ok"))
        self.assertIsNone(app.usb_answer(True, "BBBB-2222"))  # (past the hold, as another route might: answered)
        self.assertEqual((said, len(self.started), self.rec()["stage"]), ([("SPARE", True)], 1, "check"))  # (still waits)
        self.ask_of[os.path.join(self.vols, "DJUSB")] = "ask"
        self.assertIsNone(app.starter_holds("/api/dj/usb-ok", {"yes": True, "id": "AAAA-1111"}))  # (its own, either page)
        self.assertEqual(self.post("/api/usb/ok", {"yes": True, "id": "AAAA-1111"})["code"], 200)
        self.assertEqual((said[-1], len(self.started), self.rec()["stage"]), (("DJUSB", True), 2, "sending"))

    def test_its_sheet_never_shows_another_usbs_question(self):
        self.two_sticks()
        v = app.starter_view()
        self.assertEqual((v.get("fix"), v.get("okId"), v.get("okLabel")), ("ok", "AAAA-1111", "Go ahead"))
        self.main_out = True  # (Main pulled out: SPARE's question is the page's now)
        for spare in ("ask", "ok"):  # (waiting for its own OK, or allowed already)
            self.ask_of[os.path.join(self.vols, "SPARE")] = spare
            v = app.starter_view()
            self.assertEqual((v["error"], v.get("fix"), v.get("okId")), ("Plug your USB back in", None, None), spare)
            self.assertIsNotNone(app.starter_holds("/api/usb/ok", {"yes": True}))
        with mock.patch.object(app.usbroles, "load", lambda d: {"sticks": {"AAAA-1111": {"role": "main"}}}), \
                mock.patch.object(app, "usb_asking", lambda: {"state": "ask", "id": "BBBB-2222", "name": "DJUSB"}):
            v = app.starter_view()  # (Main known and out; another stick plugged in under its name)
            self.assertEqual((v["error"], v.get("okId")), ("Plug your USB back in", None))
            self.assertIsNotNone(app.starter_holds("/api/usb/ok", {"yes": True}))
        self.main_out = False
        self.assertEqual(app.starter_view().get("okId"), "AAAA-1111")

    # ---- the DJ tools missing: plain words and the one button that sets them up, then the run they were missing for ----
    def test_missing_dj_tools_say_so_and_set_them_up(self):
        line = "2026-12-22 10:00  REKORDBOX PROBLEM: The Crate's DJ tools aren't on this Mac, so rekordbox wasn't updated"
        self.assertEqual(app.plain(line), {"say": "The DJ tools aren't on this Mac", "go": "decks", "do": "tools",
                                           "label": "Set up the DJ tools"})
        setup = "2026-12-22 10:05  DJ SETUP PROBLEM: the download didn't come through (check the internet)."
        self.assertEqual((app.plain(setup)["say"], app.plain(setup)["label"]), ("The DJ tools didn't set up", "Set up the DJ tools"))
        self.assertEqual(app.dj_problem([setup]), setup)
        self.assertEqual(app.dj_problem([setup, "2026-12-22 10:09  The DJ library's analyser is ready."]), "")
        ran, runs, py = [], [], os.path.join(self.home, "tools", "python3")

        def setup(args, **k):  # (stands in for dj-setup.sh: the tools in place, or not when it failed)
            ran.append(args)
            if len(ran) == 1:
                put(py)
            return mock.Mock(wait=lambda timeout=None: 0)
        with mock.patch.object(app, "dj_state", lambda: {"problem": line}), mock.patch.object(dj, "PY", py), \
                mock.patch.object(app.subprocess, "Popen", setup), mock.patch.object(app, "main_press", lambda: "AAAA-1111"), \
                mock.patch.object(app, "dj_run", lambda w, press=False: runs.append((w, press))):
            self.assertIsNone(app.problem_fix({"line": line}))
            app._tools["t"].join(5)
            self.assertEqual(len(ran), 1)
            self.assertTrue(ran[0][2].startswith('zsh "$1/dj-setup.sh"') and ran[0][-1] == self.dir)  # (never run here)
            self.assertEqual(runs, [(0, "AAAA-1111")])  # (then the decks, for Main)
            os.remove(py)
            self.assertIsNone(app.problem_fix({"line": line}))  # (a setup that ended without them)
            app._tools["t"].join(5)
        self.assertEqual((len(ran), runs), (2, [(0, "AAAA-1111")]))  # (no run: it would say the same again)
        said = app.plain(app.dj_problem(dj.read(self.dir, "dj.log").splitlines()))
        self.assertEqual((said["say"], said["label"]), (app.TOOLS_FAILED, "Set up the DJ tools"))
        self.assertEqual(app.TOOLS_FAILED, app.SAYS["SETUP"][0])

    def test_one_dj_tools_setup_for_two_presses_at_once(self):
        go, ran = threading.Event(), []

        def setup(args, **k):
            ran.append(args)
            return mock.Mock(wait=lambda timeout=None: go.wait(5))
        with mock.patch.object(app.subprocess, "Popen", setup), mock.patch.object(dj, "PY", self.home):
            started, both = [], threading.Barrier(8)

            def press():
                both.wait()
                started.append(app.dj_tools(lambda: None))
            ts = [threading.Thread(target=press) for _ in range(8)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(5)
            go.set()
            app._tools["t"].join(5)
        self.assertEqual((started.count(True), len(ran)), (1, 1))

    def test_a_dj_tools_setup_already_under_way_is_waited_for(self):
        tools, py, after = os.path.join(self.home, "dj"), os.path.join(self.home, "dj", "python3"), []
        os.makedirs(os.path.join(tools, ".setting-up"))  # (a sync's dj-setup.sh has its lock: this one exits at once)
        with mock.patch.dict(os.environ, {"CRATE_DJ_HOME": tools}), mock.patch.object(dj, "PY", py), \
                mock.patch.object(app.subprocess, "Popen", lambda args, **k: mock.Mock(wait=lambda timeout=None: 0)):
            app.dj_tools(lambda: after.append("sent"), lambda: after.append("failed"))
            time.sleep(.3)
            self.assertEqual((app._tools["t"].is_alive(), after), (True, []))  # (still that one's setup)
            put(py)
            os.rmdir(os.path.join(tools, ".setting-up"))
            app._tools["t"].join(5)
        self.assertEqual(after, ["sent"])

    def test_its_try_again_sets_up_the_dj_tools_first(self):
        self.held_at("check", error=app.TOOLS_SAY)
        with mock.patch.object(app, "starter_busy", lambda: False):
            self.assertEqual((app.starter_view()["error"], app.starter_view().get("goLabel")),
                             (app.TOOLS_SAY, "Set up the DJ tools"))  # (its button says the whole fix)
        after, alive = [], mock.Mock(is_alive=lambda: True)
        with mock.patch.object(app, "dj_tools", lambda then, failed=None: after.append((then, failed))), \
                mock.patch.object(app, "sync_fix_usb", lambda: self.fail("sent before the tools")):
            self.assertIsNone(app.safe_answer({"go": True}))
            self.assertEqual((after, self.rec()["stage"]), ([(app.starter_send, app.starter_no_tools)], "sending"))
        with mock.patch.object(app, "_tools", {"t": alive}):
            self.assertTrue(app.starter_busy())  # (so its send waits for them, the line saying so)
            self.assertIn("Setting up the DJ tools", app.keep_work()[1])

    def test_its_send_after_the_dj_tools_is_judged_from_its_start(self):
        self.held_at("check", error=app.TOOLS_SAY, sentAt=time.time() - 300)
        starter.ran(self.dir, time.time() - 250, app.TOOLS_SAY)  # (the first send's run: tools missing)
        py, sent, copying = os.path.join(self.home, "tools", "python3"), [], [""]

        def setup(args, **k):
            put(py)
            return mock.Mock(wait=lambda timeout=None: 0)
        with mock.patch.object(app.subprocess, "Popen", setup), mock.patch.object(dj, "PY", py), \
                mock.patch.object(app, "sync_fix_usb", lambda: sent.append(1)), \
                mock.patch.object(app, "usb_copy", lambda: copying[0]):
            self.assertIsNone(app.safe_answer({"go": True}))
            self.assertIsNone(app.safe_answer({"go": True}))  # (Go again meanwhile: one send, after the tools)
            app._tools["t"].join(5)
            self.assertEqual(sent, [1])
            self.assertGreater(self.rec()["sentAt"], time.time() - 5)  # (from the send's start, not the press)
            starter.update(self.dir, sentAt=time.time() - 180)  # (a long setup, its press long ago)
            v = app.starter_view()  # (polled before usb.sh marks its copy)
            self.assertEqual((v["stage"], v.get("error")), ("sending", ""))
            copying[0] = "1 copy 3"
            self.assertEqual(app.starter_view()["stage"], "sending")  # (the copy shows: it counts from here)
            copying[0] = ""
            self.assertEqual((app.starter_view()["stage"], self.rec()["error"]),
                             ("check", "Your decks didn't get the songs"))  # (over, and no run said how)
            app._tools["sent"] = time.time() - app.STARTER_GRACE - 1
            self.assertFalse(app.starter_busy())  # (a send that never shows stops counting)

    def test_its_dj_tools_that_didnt_set_up_say_so_with_the_button(self):
        self.held_at("check", error=app.TOOLS_SAY)
        with mock.patch.object(app.subprocess, "Popen", lambda args, **k: mock.Mock(wait=lambda timeout=None: 0)), \
                mock.patch.object(dj, "PY", os.path.join(self.home, "none")), \
                mock.patch.object(app, "sync_fix_usb", lambda: self.fail("sent with no tools")):
            self.assertIsNone(app.safe_answer({"go": True}))
            app._tools["t"].join(5)
        v = self.view()
        self.assertEqual((v["stage"], v["error"], v["goLabel"], v["held"]),
                         ("check", app.TOOLS_FAILED, "Set up the DJ tools", "sheet"))
        with mock.patch.object(app, "dj_tools", lambda then, failed=None: True):
            app.safe_answer({"go": True})
        self.assertEqual(self.rec()["stage"], "sending")  # (its button sets them up again)

    def test_a_usb_ok_outside_its_send_still_waits(self):
        self.held_at("check")
        self.assertEqual(self.post("/api/usb/ok", {"yes": True})["code"], 409)
        self.assertEqual(self.started, [])

    def test_a_dj_app_that_was_open_gets_its_songs_once_it_closes(self):
        self.held_at("sending", sentAt=time.time() - 120)
        starter.ran(self.dir, time.time() - 100, apps=["Engine DJ"])
        self.open[:] = ["Engine DJ"]
        v = self.view()
        self.assertEqual((v["stage"], v["wait"], v["held"]), ("sending", ["Engine DJ"], ""))
        self.open[:] = []
        self.assertEqual(self.view()["stage"], "sending")  # (closed: its own run comes)
        starter.update(self.dir, shutAt=time.time() - app.STARTER_GRACE - 1)
        v = self.view()  # (none came)
        self.assertEqual((v["stage"], v["error"], v["held"]), ("check", "Engine DJ didn't get the songs", "sheet"))
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            self.assertIsNone(app.safe_answer({"go": True}))
        starter.update(self.dir, sentAt=time.time() - 120)
        starter.ran(self.dir, time.time() - 100, "Engine DJ couldn't be updated", ["Engine DJ"])  # (open, and a problem)
        self.assertEqual(self.view()["stage"], "sending")
        starter.update(self.dir, shutAt=time.time() - app.STARTER_GRACE - 1)
        self.assertEqual(self.view()["error"], "Engine DJ couldn't be updated")  # (the problem it said, not the app)
        with mock.patch.object(app, "sync_fix_usb", lambda: None):
            app.safe_answer({"go": True})
        starter.update(self.dir, sentAt=time.time() - 20)
        self.assertTrue(self.runs("1"))
        self.assertEqual(self.view()["stage"], "done")

    def test_undo_takes_back_each_try(self):
        """A send that failed and went again made two syncs: Undo takes both back, newest first."""
        self.held_at("done", made={"syncs": ["20261222-101010", "20261222-101500"], "sync": "20261222-101010"})
        rows = [{"id": "20261222-101010", "at": time.time() - 300}, {"id": "20261222-101500", "at": time.time() - 200}]
        undone = []

        def undo(body):
            undone.append(body["id"])
            next(r for r in rows if r["id"] == body["id"])["undone"] = True
        with mock.patch.object(app.safesync, "history", lambda d: rows), mock.patch.object(app, "safe_undo", undo), \
                mock.patch.object(app, "_safe", {"plan": None, "undo": None}):
            self.assertTrue(app.starter_view()["undo"])
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            self.wait("ask")
        self.assertEqual(undone, ["20261222-101500", "20261222-101010"])
        self.assertEqual(os.listdir(self.out), [])

    # ---- Keep and Undo: one of them, never both (under the same lock); the second says what happened ----
    def test_keep_then_undo_and_undo_then_keep(self):
        self.held_at("check")
        self.assertEqual(app.starter_post({"keep": True})[0], 200)
        code, v = app.starter_post({"undo": True})
        self.assertEqual((code, v["error"], v["stage"]), (409, "You kept the songs", "done"))
        self.assertEqual(os.listdir(self.out), ["Artist - One.mp3"])
        self.held_at("check")
        gate = threading.Event()
        take_back = starter.take_back
        with mock.patch.object(app.starter, "take_back", lambda *a, **k: gate.wait(5) and take_back(*a, **k)):
            self.assertEqual(app.starter_post({"undo": True})[0], 200)
            code, v = app.starter_post({"keep": True})
            self.assertEqual((code, v["error"], v["stage"]), (409, "Undo is running", "undoing"))
            gate.set()
            self.wait("ask")
        code, v = app.starter_post({"keep": True})
        self.assertEqual((code, v["error"]), (409, "It's undone already"))
        self.assertEqual(os.listdir(self.out), [])

    def test_keep_and_undo_at_once_one_wins(self):
        """Undo pressed while Keep is part way, before its lock and inside it: one wins, the other gets 409."""
        for at in (1, 2):
            self.held_at("check")
            hold_of, got, calls = starter.hold_of, {}, []

            def look(rec):  # (Keep's looks at the hold: its first, then its own under the lock)
                h = hold_of(rec)
                if threading.current_thread().name == "keeper":
                    calls.append(1)
                    if len(calls) == at:
                        t = threading.Thread(target=lambda: got.update(undo=app.starter_post({"undo": True})))
                        t.start()
                        t.join(.3)
                        got.update(waited=t.is_alive(), t=t)
                return h
            with mock.patch.object(app.starter, "hold_of", look):
                k = threading.Thread(target=lambda: got.update(keep=app.starter_post({"keep": True})), name="keeper")
                k.start()
                k.join(10)
                got["t"].join(10)
            self.assertEqual(sorted((got["keep"][0], got["undo"][0])), [200, 409], at)
            if at == 2:  # (Undo waited for Keep, then was told)
                self.assertTrue(got["waited"])
                self.assertEqual((got["keep"][0], got["undo"][1]["error"]), (200, "You kept the songs"))
                self.assertEqual((self.rec()["stage"], os.listdir(self.out)), ("done", ["Artist - One.mp3"]))
            else:  # (Undo went first: Keep is told, whether its Undo is still running or done)
                self.assertIn(got["keep"][1]["error"], ("Undo is running", "It's undone already"))
                self.wait("ask")
                self.assertEqual(os.listdir(self.out), [])

    # ---- every press that writes the decks or USB, or only waits for the next sync, is held: one check, all routes ----
    def test_every_write_press_waits_and_whats_free_goes(self):
        self.held_at("check")
        mac, phone = {"error": "Finish Set it up first", "starter": "check"}, \
            {"error": "Finish Set it up on your Mac first", "starter": "check"}
        for path in ("/api/dj/usb-role", "/api/dj/redo", "/api/dj/learn", "/api/dj/tempo", "/api/dj/grid-match",
                     "/api/dj/dead-clear", "/api/dj/layout", "/api/dj/onecopy", "/api/dj/place", "/api/dj/put",
                     "/api/dj/a-new-one", "/api/eject-all", "/api/usb", "/api/copy", "/api/tags", "/api/my-playlists"):
            self.assertEqual(self.post(path, {"x": 1}), {"code": 409, "reply": mac}, path)
        self.assertEqual(self.post("/api/dj/options", {"cues": True}), {"code": 409, "reply": mac})
        for path, body in (("/m/api/sync", {"edits": []}), ("/m/api/undo", {}), ("/m/api/swap", {}),
                           ("/m/api/tags", {}), ("/m/api/my-playlists", {}), ("/m/api/safe", {"op": "undo"}),
                           ("/m/api/a-new-one", {})):
            self.assertEqual(self.post(path, body), {"code": 409, "reply": phone}, path)
        for path, body in (("/api/dj/options", {"helper": "claude"}), ("/api/dj/sync-cancel", {}),
                           ("/api/dj/redo-count", {}), ("/api/usb/ok", {"yes": False}), ("/api/dj/usb-ok", {}),
                           ("/m/api/safe", {"op": "cancel"}), ("/m/api/review", {}), ("/api/starter", {}),
                           ("/api/tour", {}), ("/api/whatsnew", {})):
            self.assertIsNone(app.starter_holds(path, body), path)
        self.assertEqual(self.started, [])
        self.held_at("ask")  # (Go waits too, the phone's in its own words)
        self.assertEqual(self.post("/m/api/safe", {"op": "go"}), {"code": 409, "reply": {**phone, "starter": "ask"}})
        self.assertEqual(self.post("/api/dj/sync-answer", {"go": True}), {"code": 409, "reply": {**mac, "starter": "ask"}})
        for stage in ("sending", "done"):
            starter.update(self.dir, stage=stage)
            self.assertIsNone(app.starter_holds("/api/dj/learn", {}), stage)

class Bring(unittest.TestCase):
    """starter.bring on its own: a temp music folder and a temp folder of yours."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.d, self.out, self.src = (os.path.join(self.tmp, x) for x in ("app", "out", "src"))
        os.makedirs(self.d)

    def test_the_same_name_with_another_song_in_it_comes_in_too(self):
        put(os.path.join(self.src, "A", "01 Intro.mp3"))
        put(os.path.join(self.src, "B", "01 Intro.mp3"), b"\1" * len(SONG))
        put(os.path.join(self.src, "C", "01 Intro.mp3"))  # (the same song as A's)
        n = starter.bring(self.d, self.src, self.out)
        self.assertEqual(sorted(os.listdir(self.out)), ["01 Intro (B).mp3", "01 Intro.mp3"])
        self.assertEqual((n["copied"], n["had"]), (2, 1))
        with open(os.path.join(self.out, "01 Intro (B).mp3"), "rb") as f:
            self.assertEqual(f.read(1), b"\1")
        n = starter.bring(self.d, self.src, self.out, kept=["01 Intro.mp3", "01 Intro (B).mp3"])
        self.assertEqual((n["copied"], n["had"], len(os.listdir(self.out))), (3, 0, 2))  # (again: nothing twice)

    def test_a_song_only_in_icloud_stays_there(self):
        put(os.path.join(self.src, "Here.mp3"))
        put(os.path.join(self.src, "Cloud.mp3"))
        real = os.stat
        with mock.patch.object(starter, "cloud", lambda st: st.st_ino == real(os.path.join(self.src, "Cloud.mp3")).st_ino):
            n = starter.bring(self.d, self.src, self.out)
        self.assertEqual((n["copied"], n["cloud"], os.listdir(self.out)), (1, 1, ["Here.mp3"]))
        self.assertEqual(starter.DATALESS, 0x40000000)  # (macOS: SF_DATALESS)

    def test_a_clone_still_leaves_room(self):
        put(os.path.join(self.src, "A.mp3"))
        put(os.path.join(self.src, "B.mp3"))
        run = subprocess.run
        free = [0]
        usage = lambda p, need=0: free[0]
        clones = []

        def cp(args, *a, **k):
            if args[:2] == ["/bin/cp", "-c"]:
                clones.append(args[2])
                if clone_ok[0]:
                    shutil.copyfile(args[2], args[3])
                return subprocess.CompletedProcess(args, 0 if clone_ok[0] else 1)
            return run(args, *a, **k)
        clone_ok = [True]
        with mock.patch.object(starter.macroom, "free", usage), mock.patch.object(starter.subprocess, "run", cp):
            free[0] = starter.friend.SPARE - 1  # (even a clone needs the room left)
            n = starter.bring(self.d, self.src, self.out)
            self.assertEqual((n["copied"], n["full"], clones), (0, 2, []))
            free[0] = starter.friend.SPARE + 1  # (a clone takes none of it)
            n = starter.bring(self.d, self.src, self.out)
            self.assertEqual((n["copied"], n["full"]), (2, 0))
        put(os.path.join(self.src, "C.mp3"))
        clone_ok[0] = False
        with mock.patch.object(starter.macroom, "free", usage), mock.patch.object(starter.subprocess, "run", cp):
            n = starter.bring(self.d, self.src, self.out)  # (no clone here: a copy needs its own size too)
        self.assertEqual((n["full"], sorted(os.listdir(self.out))), (1, ["A.mp3", "B.mp3"]))


class Hold(unittest.TestCase):
    """Every sync waits while Set it up brings its songs in (and takes them back), and the automatic ones (a USB
    plugged in, an app closing, a restart, a song's file changing) until Go on What will change: dj.py run and
    usb.sh, where each of them ends up (rekordbox_closes, get_ready, main's mac_due and follow call dj_run; follow
    and a plug-in start usb.sh, test_usb_autosync)."""

    def setUp(self):
        self.d, self.m, self.v, self.home = (os.path.realpath(tempfile.mkdtemp()) for _ in range(4))
        for p in (self.d, self.m, self.v, self.home):
            self.addCleanup(shutil.rmtree, p, True)
        env = {"HOME": self.home, "VOLUMES": self.v, "REKORDBOX_DB": os.path.join(self.m, "none", "master.db"),
               "REKORDBOX_APP": os.path.join(self.m, "none", "rekordbox.app")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(dj.usbroles.PRESS, None)

    def at(self, stage, **kw):
        starter.save(self.d, {"stage": stage, "more": False, **kw})

    def run_dj(self, press=""):
        ran = []
        with mock.patch.object(dj, "once", lambda *a, **k: ran.append(1)), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None), mock.patch.object(dj, "rb_open", lambda: False), \
                mock.patch.object(dj.safesync, "begin", lambda *a, **k: None), \
                mock.patch.dict(os.environ, {dj.usbroles.PRESS: press} if press else {}):
            dj.run(self.d, self.m, self.v)
        self.assertFalse(os.path.exists(os.path.join(self.d, ".dj-again")))  # (never a loop)
        return bool(ran)

    def test_what_waits_and_when(self):
        made = {"copied": ["A.mp3"]}
        for stage, kw, auto, press in (("copying", {}, False, False), ("undoing", {}, False, False),
                                       ("check", {}, False, False), ("ask", {"made": made}, False, False),
                                       ("ask", {}, True, True), ("sending", {}, True, True), ("done", {}, True, True),
                                       ("off", {}, True, True)):
            self.at(stage, **kw)
            self.assertEqual((self.run_dj(), self.run_dj("1")), (auto, press), (stage, kw))
        self.at("check")
        self.run_dj()
        self.assertIn("sync waits for Set it up: press Go on What will change", dj.read(self.d, "dj.log"))
        os.remove(os.path.join(self.d, starter.FILE))
        self.assertTrue(self.run_dj())  # (no Set it up at all)

    def test_the_apps_own_run_is_held_for_real(self):
        """dj_run (an app closing, a restart, a changed song) as it starts autodecks.py, then dj.py, for real."""
        got = []

        def popen(args, *a, **k):
            got.append((list(args), k.get("env")))
            return mock.Mock(pid=os.getpid(), wait=lambda: 0)
        here = os.path.dirname(os.path.abspath(__file__))
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.m), \
                mock.patch.object(app.subprocess, "Popen", popen), mock.patch.object(app, "_dj", {"timer": None}):
            for press in (False, True):
                app.dj_run(0, press=press)
                end = time.time() + 5
                while len(got) < 1 + press and time.time() < end:
                    time.sleep(.02)
        self.assertEqual(len(got), 2)
        for (args, env), stage in zip(got, ("copying", "check")):  # (a press waits too: only Go sends)
            self.at(stage)
            self.assertEqual(args[:4], app.low([sys.executable]))
            args = args[3:]
            self.assertEqual(args[1:], [os.path.join(self.d, "autodecks.py"), "run", self.d, self.m])
            e = dict(env or os.environ)
            rc = subprocess.run([sys.executable, os.path.join(here, "autodecks.py"), *args[2:]], env=e, timeout=60,
                                stdin=subprocess.DEVNULL, capture_output=True).returncode
            self.assertEqual(rc, 0)
        log = dj.read(self.d, "dj.log")
        self.assertIn("sync waits for Set it up: press Go on What will change", log)
        self.assertIn("sync waits while Set it up brings in your songs", log)
        self.assertFalse(os.path.exists(os.path.join(self.d, dj.safesync.HISTORY)))  # (no sync made)

    def test_each_pass_asks_again(self):
        """A run asked for again meanwhile (.dj-again) goes round once more, but not once Set it up holds the syncs."""
        self.at("sending", sentAt=time.time() - 5)
        ran = []

        def once(*a, **k):  # (the first pass: Set it up went back to its sheet, and another run was asked for)
            ran.append(1)
            if len(ran) == 1:
                self.at("check")
                open(os.path.join(self.d, ".dj-again"), "w").close()
        with mock.patch.object(dj, "once", once), mock.patch.object(dj.waiting, "told", lambda *a, **k: None), \
                mock.patch.object(dj, "rb_open", lambda: False), mock.patch.object(dj.safesync, "begin", lambda *a, **k: None):
            dj.run(self.d, self.m, self.v)
        self.assertEqual(len(ran), 1)
        self.assertFalse(os.path.exists(os.path.join(self.d, ".dj-again")))
        self.assertIn("sync waits for Set it up: press Go on What will change", dj.read(self.d, "dj.log"))
        self.assertEqual(starter.ran_at(self.d), 0.0)  # (it never went all the way round)
        self.at("sending", sentAt=time.time() - 5)
        self.assertTrue(self.run_dj())
        self.assertGreater(starter.ran_at(self.d), time.time() - 5)
        self.at("done")
        self.run_dj()
        self.assertGreater(starter.ran_at(self.d), 0)  # (only while it sends: never written at done)

    def test_follow_ends_in_one_of_them(self):
        os.makedirs(os.path.join(self.v, "DJUSB"))
        with open(os.path.join(self.d, "usb.txt"), "w") as f:
            f.write("DJUSB\n")
        got, runs = [], []
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app.subprocess, "Popen", lambda a, *x, **k: got.append(a)), \
                mock.patch.object(app, "dj_run", lambda *a, **k: runs.append(a)):
            app.follow()
            os.remove(os.path.join(self.d, "usb.txt"))
            app.follow()
        self.assertEqual((got, runs), ([app.low([os.path.join(self.d, "usb.sh")])], [(5,)]))

    def test_its_command_line_says_the_same(self):
        here = os.path.dirname(os.path.abspath(__file__))
        self.at("check")
        cmd = [sys.executable, os.path.join(here, "starter.py"), "held", self.d]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (3, "sync waits for Set it up: press Go on What will change"))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env={**os.environ, dj.usbroles.PRESS: "1"})
        self.assertEqual(r.returncode, 3)  # (your press too)
        self.at("done")
        self.assertEqual(subprocess.run(cmd, capture_output=True, timeout=30).returncode, 0)



class Sent(Folders):
    """Whether Set it up's send went through, from a real deck run (dj.py run and once, every writer stood in for):
    a run that said a problem, skipped the USB or left a DJ app alone is not "sent", and Set it up says why."""
    A = "AAAA-1111-2222"

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.t.name, "home")
        os.makedirs(self.home)
        env = mock.patch.dict(os.environ, {"HOME": self.home, "CRATE_NO_HEALTH": "1",
                                           "REKORDBOX_DB": os.path.join(self.t.name, "none", "master.db"),
                                           "REKORDBOX_APP": os.path.join(self.t.name, "none", "rekordbox.app")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(dj.usbroles.PRESS, None)
        self.choose("DJUSB")
        self.stick = self.plug("DJUSB", self.A)
        dj.usbroles.migrate(self.dir)

    def send(self, engine=lambda *a: "", ready=True, analyse=None, real=()):
        """Set it up's Go, then one real deck run: what starter.ran wrote. real: the writers left as they are."""
        starter.save(self.dir, {"stage": "sending", "more": False, "sentAt": time.time() - 1})
        quiet = dict(follow=None, better=None, convert=None, fetched_names=None, place=None, grids=None,
                     settle=None, grid_check=None, smart_due=False, cues=None, rekordbox=False, playlists=[],
                     rekordbox_usb=None, library=[], seen={})
        quiet = {k: v for k, v in quiet.items() if k not in real}
        with mock.patch.multiple(dj, **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()}), \
                mock.patch.object(dj, "analyse", analyse or (lambda *a, **k: None)), \
                mock.patch.object(dj, "__file__", os.path.join(self.dir, "dj.py")), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: ready), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None), mock.patch.object(dj, "rb_open", lambda: False), \
                mock.patch.object(dj.safesync, "begin", lambda *a, **k: None), \
                mock.patch("engine.write", engine), mock.patch("serato.write", lambda *a: ""):
            dj.run(self.dir, self.dir, self.vol)
        return starter.last_run(self.dir)

    def went(self, got):  # (the latest run went through: starter.ran keeps when each kind last happened)
        return float(got.get("ok") or 0) > float(got.get("bad") or 0)

    def test_a_run_that_went_through_is_sent(self):
        self.assertTrue(self.went(self.send()))

    def test_a_writer_that_failed_is_not(self):
        def fail(*a):
            raise OSError("write failed")
        got = self.send(engine=fail)
        self.assertIn('ENGINE PROBLEM on "DJUSB"', self.log())
        self.assertEqual((got["why"], got["fix"], got["open"]), ("Engine DJ couldn't be updated", "", []))
        self.assertFalse(self.went(got))
        self.assertTrue(self.went(self.send()))  # (Try again, and this time it went)

    def test_a_usb_waiting_for_its_ok_is_not(self):
        got = self.send(ready=False)
        self.assertEqual((got["why"], got["fix"]), ("Your USB needs your OK", "ok"))
        self.assertFalse(self.went(got))

    def test_a_usb_with_things_on_it_stops_its_copy_for_your_ok(self):
        """usb.sh itself (a copy of it here) on Main with someone's song on it stops at its OK check, before it copies
        anything or runs the decks, with no deck run to say so: Set it up's line asks for that OK, and the OK goes
        through the hold. With the USB out since, the line still says what's left."""
        here = os.path.dirname(os.path.abspath(__file__))
        for f in os.listdir(here):
            if f == "usb.sh" or f.endswith(".py") and not f.startswith("test_"):
                shutil.copy(os.path.join(here, f), os.path.join(self.dir, f))
        for f in ("selfcheck.py", "backup.py", "dj.py"):  # (stood in for: each notes it ran)
            with open(os.path.join(self.dir, f), "w") as out:
                out.write(f"open({os.path.join(self.dir, 'ran')!r}, 'a').write({f!r} + '\\n')\n")
        put(os.path.join(self.stick, "Their Song.mp3"))
        starter.save(self.dir, {"stage": "sending", "more": False, "startAt": time.time() - 30,
                                "sentAt": time.time() - 10, "made": {"app": "engine", "usb": "DJUSB", "copied": ["x.mp3"]}})
        starter.ran(self.dir, time.time() - 5)  # (sync.sh's deck run just before it went through)
        env = {k: v for k, v in os.environ.items() if not k.startswith("CRATE_USB") and k != dj.usbroles.PRESS}
        env.update(SRC=os.path.join(self.t.name, "music"), CRATE_PY=sys.executable, CRATE_FINAL="1")
        subprocess.run(["/bin/zsh", os.path.join(self.dir, "usb.sh")], env=env, timeout=60, check=True,
                       stdin=subprocess.DEVNULL, capture_output=True)
        with open(os.path.join(self.dir, "usb.log")) as f:
            self.assertIn('USB "DJUSB" already has things on it: waiting for your OK', f.read())
        with open(os.path.join(self.dir, "ran")) as f:
            self.assertEqual(f.read().split(), ["selfcheck.py", "backup.py"])  # (never the decks' run)
        self.assertEqual(os.listdir(self.stick), ["Their Song.mp3"])  # (nothing on it touched)
        self.assertEqual(starter.last_run(self.dir)["fix"], "ok")
        with mock.patch.multiple(app, DIR=self.dir, OUT=os.path.join(self.t.name, "music"), starter_busy=lambda: False,
                                 apps_open=lambda: set(), apps_left=lambda: set(), volumes=lambda: ["DJUSB"]):
            v = app.starter_view()
            self.assertEqual((v["stage"], v["error"], v["fix"], v["okId"], v["okLabel"]),
                             ("check", "Your USB needs your OK", "ok", self.A, "Go ahead"))
            self.assertIsNone(app.starter_holds("/api/usb/ok", {"yes": True, "id": self.A}))  # (Go ahead goes through)
            self.assertIsNone(app.starter_holds("/api/dj/usb-ok", {"yes": True}))
            self.assertEqual(app.starter_holds("/api/copy", {})["error"], "Finish Set it up first")
            starter.update(self.dir, stage="sending")
            self.unplug("DJUSB")
            v = app.starter_view()
            self.assertEqual((v["stage"], v["error"], v.get("fix")), ("check", "Plug your USB back in", None))

    def test_rekordbox_without_its_tools_is_not(self):
        """rekordbox your main app with the private Python missing (an install cut short): said, never sent."""
        with mock.patch.object(dj, "PY", os.path.join(self.t.name, "no-python")):
            self.assertTrue(self.went(self.send(real=("rekordbox",))))  # (not your main app: nothing to say)
            self.assertIsNone(dj.set_options(self.dir, {"mainApp": "rekordbox"}))
            got = self.send(real=("rekordbox",))
        self.assertIn("REKORDBOX PROBLEM: The Crate's DJ tools aren't on this Mac", self.log())
        self.assertEqual((got["why"], got["fix"]), (app.TOOLS_SAY, ""))  # (its Try again sets them up first)
        self.assertFalse(self.went(got))

    def test_a_usb_pulled_out_is_not(self):
        self.unplug("DJUSB")
        got = self.send()
        self.assertEqual(got["why"], "Plug your USB back in")
        self.assertFalse(self.went(got))
        self.stick = self.plug("DJUSB", self.A)
        got = self.send(analyse=lambda *a, **k: self.unplug("DJUSB"))  # (pulled out mid-run)
        self.assertEqual((got["why"], got["fix"]), ("Plug your USB back in", ""))
        self.assertFalse(self.went(got))

    def test_engine_dj_open_is_not(self):
        import engine
        got = self.send(engine=lambda *a: engine.OPEN)
        self.assertEqual((got["why"], got["open"]), ("", ["Engine DJ"]))
        self.assertTrue(self.went(self.send()))  # (the run once it's closed)

    def test_no_usb_picked_and_nothing_to_send_is_sent(self):
        os.remove(os.path.join(self.dir, "usb.txt"))
        self.unplug("DJUSB")
        self.assertTrue(self.went(self.send()))


class Pages(unittest.TestCase):
    """The buttons that end a hold are on both pages, and the ones that lift it ask first."""

    def test_each_held_stage_has_its_button(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for page in ("index.html", "dj.html"):
            with open(os.path.join(here, page)) as f:
                s = f.read()
            for words in ("'Keep the songs?'", "'Keep the songs'", "other: 'Undo'", "'Finish undo'", "'Try again'",
                          "'rekordbox will close. Unsaved changes in rekordbox may be lost.'", "'Open Set it up'",
                          "held === 'sheet' ? stLeave(true)", "held === 'sheet' ? stLeave(false)"):
                self.assertIn(words, s, (page, words))


if __name__ == "__main__":
    unittest.main()
