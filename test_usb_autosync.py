"""Auto sync (usbroles.py): per USB, by its id, whether it syncs when plugged in. Main and kept USBs do unless you
switched it off; any other USB never does. Two USBs with the same name are never mixed up: plugging in the one that's
off writes nothing, each has its own row, and Use as main on one changes only that one. All in temp folders
(VOLUMES, CRATE_UUIDS), never /Volumes."""
import contextlib, json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

import usbroles
from test_autodecks import Folders

HERE = os.path.dirname(os.path.abspath(__file__))
A, B = "AAAA-1111-2222", "BBBB-3333-4444"


class Twins(Folders):
    """Stick A (Main, syncs when plugged in) and stick B, the same name and size, kept up to date but switched off."""

    def setUp(self):
        super().setUp()
        os.environ.pop(usbroles.PRESS, None)
        self.choose("Lexar")
        self.a = self.plug("Lexar", A)
        usbroles.migrate(self.dir)
        self.b = self.plug("Lexar 1", B)  # (both in at once: the Mac names the second one "Lexar 1")
        usbroles.set_role(self.dir, self.b, "keep")
        self.assertTrue(usbroles.set_auto(self.dir, B, False))

    def swap_in_b(self):
        """A out, B in under the very same name."""
        self.unplug("Lexar")
        self.unplug("Lexar 1")
        self.b = self.plug("Lexar", B)

    def rec(self, uid):
        return usbroles.load(self.dir)["sticks"][uid]


class Settings(Twins):
    def test_defaults_main_on_kept_on_any_other_off(self):
        self.assertTrue(usbroles.may_sync(self.dir, self.a))
        self.plug("Spare", "CCCC-5555")
        usbroles.set_role(self.dir, os.path.join(self.vol, "Spare"), "keep")
        self.assertTrue(usbroles.may_sync(self.dir, os.path.join(self.vol, "Spare")))
        other = self.plug("Other", "DDDD-6666")  # (never given a role)
        self.assertFalse(usbroles.may_sync(self.dir, other))
        self.assertFalse(usbroles.set_auto(self.dir, "DDDD-6666", True))  # (only Main and kept ones have it)
        with mock.patch.dict(os.environ, {usbroles.PRESS: "1"}):
            self.assertFalse(usbroles.allowed(self.dir, other))  # (a press never writes a USB with no role either)

    def test_each_stick_by_its_own_id(self):
        self.assertTrue(usbroles.may_sync(self.dir, self.a))
        self.assertFalse(usbroles.may_sync(self.dir, self.b))
        self.assertIs(self.rec(A).get("auto"), None)  # (A's record untouched by B's pick)
        self.assertIs(self.rec(B)["auto"], False)
        with mock.patch.dict(os.environ, {usbroles.PRESS: "1"}):  # Send to decks
            self.assertTrue(usbroles.may_sync(self.dir, self.b))
        self.assertTrue(usbroles.allowed(self.dir, self.b))  # (a press still may: only the plug-in run waits)

    def test_the_page_shows_two_rows_told_apart(self):
        page = usbroles.page(self.dir)
        got = {x["id"]: x for x in page["sticks"]}
        self.assertEqual(set(got), {A, B})
        self.assertEqual((got[A]["auto"], got[B]["auto"]), (True, False))
        self.assertNotEqual(got[A]["label"], got[B]["label"])
        self.assertTrue(got[A]["twin"])  # (the same size: the label carries a few letters of its id)
        self.assertIn("ID " + got[A]["short"], got[A]["label"])
        self.assertIn("ID " + got[B]["short"], got[B]["label"])
        self.assertNotEqual(got[A]["short"], got[B]["short"])

    def test_short_ids_grow_until_they_differ(self):
        self.unplug("Lexar 1")
        self.plug("Lexar 1", "AAAA-9999")  # (starts like A's)
        got = {x["id"]: x["short"] for x in usbroles.page(self.dir)["sticks"] if x["in"]}
        self.assertNotEqual(got[A], got["AAAA-9999"])

    def test_use_as_main_on_b_changes_only_b(self):
        a_before = dict(self.rec(A))
        usbroles.set_role(self.dir, self.b, "main", uid=B)
        a, b = self.rec(A), self.rec(B)
        self.assertEqual(b["role"], "main")
        self.assertIs(b["auto"], False)  # (your pick for B stays B's)
        self.assertEqual(a["role"], "off")  # (the old Main is left alone from now on, as before: its own tag kept)
        mine = ("name", "size", "seen", "auto")
        self.assertEqual({k: a.get(k) for k in mine}, {k: a_before.get(k) for k in mine})
        self.assertFalse(usbroles.may_sync(self.dir, self.a))  # (off now: never by itself)
        self.assertTrue(usbroles.set_auto(self.dir, B, True))
        self.assertEqual(self.rec(A), dict(a))


class PlugIn(Twins):
    """The plug-in run itself (usb.sh), from a copy of it in the temp app folder, up to its first step after the
    Auto sync check (usb_ask.py free, a stand-in here that notes the stick it got and stops the run)."""

    def setUp(self):
        super().setUp()
        for f in ("usb.sh", "usbroles.py"):
            shutil.copy(os.path.join(HERE, f), os.path.join(self.dir, f))
        with open(os.path.join(self.dir, "usb_ask.py"), "w") as f:
            f.write("import sys\nopen(sys.argv[2] + '/reached', 'a').write(sys.argv[3] + '\\n')\nsys.exit(1)\n")
        with open(os.path.join(self.dir, "dj.py"), "w") as f:  # (the decks' run: notes it ran, and how)
            f.write("import os, sys\nopen(sys.argv[1] + '/dj-ran', 'a').write(os.environ.get('CRATE_NO_HEALTH', '') + "
                    "' ' + ' '.join(sys.argv[3:]) + '\\n')\n")

    def run_sh(self, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith("CRATE_USB") and k != usbroles.PRESS}
        e.update(VOLUMES=self.vol, SRC=os.path.join(self.t.name, "music"), CRATE_PY=sys.executable, **env)
        subprocess.run(["/bin/zsh", os.path.join(self.dir, "usb.sh")], env=e, timeout=60, check=True,
                       stdin=subprocess.DEVNULL, capture_output=True)

    def reached(self):
        try:
            with open(os.path.join(self.dir, "reached")) as f:
                return f.read().split()
        except OSError:
            return []

    def usb_log(self):
        with open(os.path.join(self.dir, "usb.log")) as f:
            return f.read()

    def test_plugging_in_a_goes_on_by_itself(self):
        self.unplug("Lexar 1")
        self.run_sh()
        self.assertEqual(self.reached(), [self.a])

    def ejecting_now(self, phase="ejecting"):
        """Eject all USBs going (its lock held here, as its run holds it), A one of the USBs it is ejecting."""
        import ejectall
        for f in ("ejectall.py", "decklock.py"):
            shutil.copy(os.path.join(HERE, f), os.path.join(self.dir, f))
        fd = ejectall._lock(self.dir)
        self.addCleanup(os.close, fd)
        ejectall._save(self.dir, {"pid": os.getpid(), "phase": phase, "at": time.time(),
                                  "sticks": [{"name": "Lexar", "state": "waiting", "said": ""}]})

    def test_a_usb_being_ejected_is_left_alone(self):
        self.unplug("Lexar 1")
        self.ejecting_now()
        self.run_sh()
        self.assertEqual(self.reached(), [])
        self.assertIn('USB "Lexar": not copied, Eject all USBs is ejecting it', self.usb_log())

    def test_one_still_waiting_to_eject_is_copied_to_first(self):  # (the eject waits for that copy)
        self.unplug("Lexar 1")
        self.ejecting_now("waiting")
        self.run_sh()
        self.assertEqual(self.reached(), [self.a])

    def test_it_looks_for_an_eject_again_once_its_copy_is_marked(self):  # (one side always sees the other)
        with open(os.path.join(HERE, "usb.sh")) as f:
            sh = f.read()
        mark = sh.index('echo "$$ checking 0')
        self.assertLess(sh.index("ejecting && exit 0", mark), sh.index('MID=""', mark))  # (before any copying)

    def broken_eject(self, how="raise SystemExit(1)\n"):  # (it can't answer: an update halfway, a Python error)
        if how is None:
            os.rename(os.path.join(self.dir, "ejectall.py"), os.path.join(self.t.name, "ejectall.py.gone"))
            return
        with open(os.path.join(self.dir, "ejectall.py"), "w") as f:
            f.write(how)

    def test_set_it_up_holds_the_plug_in_until_go(self):  # (starter.held: its songs aren't checked yet)
        self.unplug("Lexar 1")
        for f in ("starter.py", "friend.py", "otherdj.py", "place.py", "macroom.py"):
            shutil.copy(os.path.join(HERE, f), os.path.join(self.dir, f))
        at = lambda stage: open(os.path.join(self.dir, "starter.json"), "w").write(json.dumps({"stage": stage}))
        for stage, said in (("copying", "sync waits while Set it up brings in your songs"),
                            ("check", "sync waits for Set it up: press Go on What will change")):
            at(stage)
            self.run_sh()
            self.assertEqual(self.reached(), [])
            self.assertFalse(os.path.exists(os.path.join(self.dir, "dj-ran")))
            self.assertIn(f'USB "Lexar": {said}', self.usb_log())
        self.run_sh(**{usbroles.PRESS: "1"})  # (a press waits too: Copy Now, Put back)
        self.assertEqual(self.reached(), [])
        at("sending")  # (Go on What will change: its run)
        self.run_sh(**{usbroles.PRESS: "1"})
        self.assertEqual(self.reached(), [self.a])
        at("done")
        self.run_sh()
        self.assertEqual(self.reached(), [self.a, self.a])

    def test_an_eject_that_cant_answer_still_stops_the_copy(self):
        self.unplug("Lexar 1")
        self.ejecting_now()
        for how in ("raise SystemExit(1)\n", "def (:\n", "import os; os.kill(os.getpid(), 9)\n", None):
            with self.subTest(how=how):
                self.broken_eject(how)
                self.run_sh()
                self.assertEqual(self.reached(), [])
                self.assertIn('USB "Lexar": not copied, Eject all USBs is ejecting it', self.usb_log())

    def test_a_broken_eject_with_no_eject_going_lets_the_copy_go(self):
        self.unplug("Lexar 1")
        self.ejecting_now()
        self.broken_eject()
        os.rename(os.path.join(self.dir, ".eject-all.json"), os.path.join(self.t.name, "eject-all.gone"))
        self.run_sh()
        self.assertEqual(self.reached(), [self.a])

    def test_a_broken_eject_thats_done_lets_the_copy_go(self):
        self.unplug("Lexar 1")
        self.ejecting_now("done")
        self.broken_eject()
        self.run_sh()
        self.assertEqual(self.reached(), [self.a])

    def test_a_broken_eject_stops_copies_no_longer_than_a_run_ever_takes(self):  # (never for good)
        import ejectall
        self.unplug("Lexar 1")
        self.ejecting_now()
        self.broken_eject()
        old = time.time() - 8 * 3600
        os.utime(os.path.join(self.dir, ".eject-all.json"), (old, old))
        self.run_sh()
        self.assertEqual(self.reached(), [self.a])
        with open(os.path.join(HERE, "usb.sh")) as f:
            sh = f.read()
        self.assertIn(f"-lt {ejectall.QUIT_WAIT + ejectall.LONGEST + 300 + ejectall.MARGIN} ]", sh)  # (_stale's)

    def test_plugging_in_b_under_as_name_writes_nothing(self):
        self.swap_in_b()
        before = sorted(os.listdir(self.b))
        self.run_sh()
        self.assertEqual(self.reached(), [])
        self.assertEqual(sorted(os.listdir(self.b)), before)
        log = self.usb_log()
        self.assertIn("isn't your main USB: left alone", log)  # (Main's run: B isn't A, whatever its name)
        self.assertIn('USB "Lexar": Syncs when plugged in is off', log)  # (its own kept run: off)
        self.run_sh()
        self.assertEqual(self.usb_log().count("Syncs when plugged in is off"), 1)  # (said once, not every mount)

    def dj_ran(self):
        try:
            with open(os.path.join(self.dir, "dj-ran")) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_an_off_main_still_brings_the_macs_libraries_in_step(self):
        self.unplug("Lexar 1")
        self.assertTrue(usbroles.set_auto(self.dir, A, False))
        self.run_sh()
        self.assertEqual(self.reached(), [])  # (nothing copied to it)
        self.assertEqual(self.dj_ran(), ["1 --wait"])  # (dj.py leaves the USB alone itself: may_sync)
        self.unplug("Lexar")  # (B in under A's name, an off kept USB: its own run has nothing for the Mac to do)
        self.b = self.plug("Lexar", B)
        open(os.path.join(self.dir, "dj-ran"), "w").close()
        self.run_sh()
        self.assertEqual(self.dj_ran(), [])

    def test_send_to_decks_writes_b(self):
        self.swap_in_b()
        self.run_sh(CRATE_PRESS="1")
        self.assertEqual(self.reached(), [self.b])

    def test_b_as_main_still_off_until_pressed(self):
        self.swap_in_b()
        usbroles.set_role(self.dir, self.b, "main", uid=B)
        self.run_sh()
        self.assertEqual(self.reached(), [])
        self.assertTrue(usbroles.set_auto(self.dir, B, True))
        self.run_sh()
        self.assertEqual(self.reached(), [self.b])


class DeckRun(Twins):
    """dj.py's own run (an edit's, a minute later): an off USB gets no Engine DJ, grids or cover write either."""

    def run_once(self, usb, keep):
        import dj
        wrote = []
        quiet = dict(follow=None, better=None, analyse=None, convert=None, fetched_names=None, place=None, grids=None,
                     settle=None, grid_check=None, smart_due=False, cues=None, rekordbox=False, playlists=[],
                     rekordbox_usb=None, library=[], seen={})
        with mock.patch.multiple(dj, **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()}), \
                mock.patch.object(dj, "__file__", os.path.join(self.dir, "dj.py")), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: True), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch("engine.write", lambda stick, *a: wrote.append(stick) or ""), \
                mock.patch("serato.write", lambda *a: ""), mock.patch.dict(os.environ, {"CRATE_NO_HEALTH": "1"}):
            dj.once(self.dir, self.dir, self.vol, usb=usb, keep=keep)
        return wrote

    def test_an_edits_run_skips_the_off_one(self):
        self.assertEqual(self.run_once("Lexar", False), [self.a])
        self.assertEqual(self.run_once("Lexar 1", True), [])
        with mock.patch.dict(os.environ, {usbroles.PRESS: "1"}):
            self.assertEqual(self.run_once("Lexar 1", True), [self.b])


class WeeklyById(Twins):
    def test_as_full_check_never_counts_for_b(self):
        import app
        self.swap_in_b()
        usbroles.set_role(self.dir, self.b, "main", uid=B)
        started = []
        now = time.time()
        with open(os.path.join(self.dir, "health.json"), "w") as f:  # (A's full check just now, under the same name)
            json.dump({"at": now, "full": {"Lexar": now}, "fullById": {A: now}}, f)
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", lambda: None), \
                mock.patch.object(app.subprocess, "Popen", lambda cmd, **k: started.append(cmd)):
            self.assertTrue(app.usb_weekly(now + 60))
        self.assertEqual(started, [app.low([os.path.join(self.dir, "usb.sh")])])


class Wiring(unittest.TestCase):
    def test_send_to_decks_and_copy_now_are_presses(self):
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        fix = src[src.index("def sync_fix_usb():"):src.index("def rebuild_cut():")]
        self.assertIn("env=pressed()", fix)
        self.assertIn("dj_run(0, press=True)", fix)
        copy = src[src.index('elif self.path == "/api/copy":'):]
        self.assertIn("env=pressed()", copy[:copy.index("for _ in range(10)")])
        for auto in ("def usb_weekly(", "def usb_follow(", "def usb_renamed(", "def picked_up("):
            body = re.split(r"\n(?=\S)", src[src.index(auto):], maxsplit=1)[0]
            self.assertNotIn("pressed()", body, auto)  # (a run nobody pressed for: an off USB waits)

    def test_the_page_has_the_section(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn('id="autoSync"', page)
        self.assertIn("'/api/dj/usb-auto'", page)

    def test_the_endpoint_sets_only_that_stick(self):
        import app
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, usbroles.FILE), "w") as f:
                json.dump({"sticks": {A: {"name": "Lexar", "role": "main"}, B: {"name": "Lexar", "role": "off"}}}, f)
            with mock.patch.object(app, "DIR", d), mock.patch.object(app, "usb_roles", lambda fresh=False: {}):
                self.assertIsNone(app.usb_auto({"id": A, "on": False}))
                self.assertTrue(app.usb_auto({"id": B, "on": True}))  # (an off USB: an error line, nothing set)
            got = usbroles.load(d)["sticks"]
        self.assertEqual(got[A], {"name": "Lexar", "role": "main", "auto": False})
        self.assertEqual(got[B], {"name": "Lexar", "role": "off"})


class ReviewFixes(Twins):
    """Main itself switched off is left alone by every run nobody pressed; a press for one USB reaches it alone."""

    def main_off(self):
        self.unplug("Lexar 1")
        self.assertTrue(usbroles.set_auto(self.dir, A, False))

    def test_the_check_leaves_an_off_main_alone(self):
        import health
        self.main_off()
        run = lambda: health.run(self.dir, os.path.join(self.t.name, "music"), self.vol, rb_open=False, workers=2,
                                 master_db=os.path.join(self.t.name, "no-master.db"))["usb"]
        os.makedirs(os.path.join(self.t.name, "music"), exist_ok=True)
        self.assertEqual(run(), "")  # (no double trashed, no song replaced, no analysis file mended)
        with mock.patch.dict(os.environ, {usbroles.PRESS: A}):
            self.assertEqual(run(), "Lexar")

    def test_the_mend_leaves_an_off_main_alone(self):
        import app
        self.main_off()
        lib = os.path.join(self.a, "PIONEER", "rekordbox", "exportLibrary.db")
        os.makedirs(os.path.dirname(lib))
        open(lib, "w").close()
        os.utime(lib, (time.time() - 120,) * 2)
        ran = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.os.path, "exists", lambda p: True), \
                mock.patch.object(app.usb_ask, "ready", lambda *a: True), \
                mock.patch.object(app.subprocess, "run",
                                  lambda *a, **k: ran.append(a) or subprocess.CompletedProcess(a, 0, "{}", "")):
            app.usb_mend({})
            self.assertEqual(ran, [])
            usbroles.set_auto(self.dir, A, True)
            with mock.patch.object(app.decklock, "acquire", lambda *a, **k: None), \
                    mock.patch.object(app.decklock, "release", lambda *a: None):
                app.usb_mend({})
            self.assertEqual(len(ran), 1)

    def started(self, fn, *a):
        import app
        got = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", lambda: None), \
                mock.patch.object(app, "rebuilding", lambda: False), \
                mock.patch.object(app, "dj_run", lambda *a, **k: got.append(("dj", k.get("press")))), \
                mock.patch.object(app.subprocess, "Popen",
                                  lambda cmd, **k: got.append((os.path.basename(cmd[-1]), (k.get("env") or {}).get(usbroles.PRESS)))):
            out = getattr(app, fn)(*a)
        return got, out

    def test_send_to_decks_with_only_an_off_kept_usb_in(self):
        self.unplug("Lexar")
        got, _ = self.started("sync_fix_usb")
        self.assertIn(("usb.sh", "1"), got)  # (its copy and decks: your press reaches every USB of yours)
        self.assertIn(("dj", True), got)  # (and the Mac's own libraries, Main being out)

    def test_send_to_decks_during_a_sync_brings_the_decks_too(self):
        # (usb.sh only copies while songs are still coming in: the cues waiting would stay behind with a "sent")
        import app
        with mock.patch.object(app, "usb_plugged", lambda: self.a):
            with mock.patch.object(app, "sync_running", lambda: True):
                got, _ = self.started("sync_fix_usb")
            self.assertEqual(got, [("usb.sh", "1"), ("dj", True)])
            with mock.patch.object(app, "sync_running", lambda: False):
                got, _ = self.started("sync_fix_usb")
            self.assertEqual(got, [("usb.sh", "1")])  # (no sync: usb.sh runs the decks itself, once)

    def test_a_yes_reaches_that_usb_alone(self):
        with mock.patch("usb_ask.answer", lambda *a: None):
            got, out = self.started("usb_answer", True, B)
        self.assertIsNone(out)
        self.assertEqual(got, [("usb.sh", B)])
        with mock.patch.dict(os.environ, {usbroles.PRESS: B}):
            self.assertTrue(usbroles.may_sync(self.dir, self.b))
            self.assertTrue(usbroles.may_sync(self.dir, self.a))  # (A: on by itself)
            usbroles.set_auto(self.dir, A, False)
            self.assertFalse(usbroles.may_sync(self.dir, self.a))  # (B's press never reaches A)
        with mock.patch.dict(os.environ, {usbroles.PRESS: "-"}):  # (an id that couldn't be read: none)
            self.assertFalse(usbroles.may_sync(self.dir, self.b))

    def test_fix_and_put_back_reach_main_alone(self):
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count("env=pressed(main_press())"), 3)  # (a problem's fix, Put back, Undo)
        self.assertEqual(src.count("dj_run(0, press=main_press())"), 2)  # (a health fix, a problem's Try again)
        self.assertEqual(len(re.findall(r"env=pressed\(\)[,)]", src)), 3)  # (Send to decks, now or after a copy, and Copy Now: every USB of yours)
        import app
        with mock.patch.object(app, "DIR", self.dir):
            self.assertEqual(app.main_press(), A)

    def test_the_chip_and_the_follow_when_main_is_off(self):
        import app, autodecks
        autodecks.mark(self.dir)
        autodecks.mark(self.dir)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["say"], "Sending in a moment")
        self.assertEqual(autodecks.status(self.dir, True, "Lexar", auto=False)["say"], "2 changes wait for Send to decks")
        self.main_off()
        ran = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", lambda: None), \
                mock.patch.object(app, "sync_running", lambda: True), mock.patch.object(app, "newer", lambda *a: True), \
                mock.patch.object(app, "read", lambda n: "Lexar" if n == "usb.txt" else ""), \
                mock.patch.object(app.subprocess, "Popen", lambda *a, **k: ran.append(a)):
            app.usb_follow()
        self.assertEqual(ran, [])  # (never started again every 30 s)

    def test_the_last_copy_that_waited_is_dropped_when_main_is_off(self):  # (else Eject all waits hours for it)
        import app, ejectall
        self.main_off()
        again = os.path.join(self.dir, ".usb-again")
        with open(again, "w") as f:  # (usb.sh: the sync's last copy, asked while another copy ran)
            f.write(f"{A}\t{self.a}\n")
        ran = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", lambda: None), \
                mock.patch.object(app, "sync_running", lambda: False), \
                mock.patch.object(app.subprocess, "Popen", lambda *a, **k: ran.append(a)):
            app.usb_follow()
        self.assertFalse(os.path.exists(again))
        self.assertEqual(ran, [])  # (Auto sync off: no copy either)
        self.assertEqual(ejectall.busy(self.dir), "")  # (the eject goes at once)

    def test_the_weekly_check_after_the_upgrade(self):
        import app
        self.unplug("Lexar 1")
        now = time.time()
        with open(os.path.join(self.dir, "health.json"), "w") as f:  # (the first check after the update: by name only)
            json.dump({"at": now, "full": {"Lexar": now}, "fullById": {}}, f)
        started = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", lambda: None), \
                mock.patch.object(app.subprocess, "Popen", lambda cmd, **k: started.append(cmd)):
            self.assertFalse(app.usb_weekly(now + 60))
        self.assertEqual(started, [])


class RoundThree(Twins):
    """Every press for an off Main reaches it; nothing says plugging it in sends what waits."""

    def setUp(self):
        super().setUp()
        self.unplug("Lexar 1")
        self.assertTrue(usbroles.set_auto(self.dir, A, False))

    def test_a_rebuild_presses_for_that_stick(self):
        import rebuild
        got = []
        with mock.patch.object(rebuild.subprocess, "Popen", lambda cmd, **k: got.append(k["env"].get(usbroles.PRESS))):
            rebuild.start_usb_sh(self.dir, A)
            rebuild.start_usb_sh(self.dir, "")
        self.assertEqual(got, [A, "-"])
        started = []

        @contextlib.contextmanager
        def alone(d):
            yield True
        with mock.patch.object(rebuild, "alone", alone), \
                mock.patch.object(rebuild, "_state", lambda d: {"stage": "ready", "usb": "Lexar", "token": "t"}), \
                mock.patch.object(rebuild, "_go", lambda *a: (True, A)), \
                mock.patch.object(rebuild, "start_usb_sh", lambda d, uid="-": started.append(uid)):
            self.assertTrue(rebuild.go(self.dir, self.a, self.dir, token="t"))
        self.assertEqual(started, [A])
        with open(os.path.join(HERE, "rebuild.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("return True, True", src)  # (_go hands back the stick's id, never a bare yes)
        self.assertNotIn("return False, True", src)

    def test_put_it_back_presses_for_that_stick(self):
        import backup
        got = []
        with mock.patch.object(backup.subprocess, "call", lambda cmd, **k: got.append(k["env"].get(usbroles.PRESS))):
            backup.after_restore(self.dir, A)
            backup.after_restore(self.dir, "")
        self.assertEqual(got, [A, "-"])
        with open(os.path.join(HERE, "backup.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("after_restore(a[1], (a[6:7] or [\"\"])[0])", src)

    def started(self, fn, *a, copy=lambda: None):
        import app
        got = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "usb_copy", copy), \
                mock.patch.object(app, "rebuilding", lambda: False), \
                mock.patch.object(app, "dj_run", lambda *a, **k: got.append(("dj", k.get("press")))), \
                mock.patch.object(app.subprocess, "Popen",
                                  lambda cmd, **k: got.append((os.path.basename(cmd[-1]), (k.get("env") or {}).get(usbroles.PRESS)))):
            out = getattr(app, fn)(*a)
        return got, out

    def test_undo_of_a_usb_song_presses_for_main(self):
        import app
        with mock.patch.object(app.removed, "take", lambda *a: [{"where": "usb", "rel": "x.mp3"}]), \
                mock.patch.object(app, "read", lambda n: "Lexar" if n == "usb.txt" else ""), \
                mock.patch.dict(os.environ, {"VOLUMES": self.vol}):
            got, out = self.started("unremove", "1")
        self.assertIsNone(out)
        self.assertEqual(got, [("usb.sh", A)])

    def test_try_again_presses_for_main(self):
        import app
        line = "2026-12-21 10:00  PROBLEM decks"
        with mock.patch.object(app, "dj_state", lambda: {}), mock.patch.object(app, "plains", lambda st: [line]), \
                mock.patch.object(app, "plain", lambda l: {"do": "again", "label": "Try again"}):
            got, _ = self.started("problem_fix", {"line": line})
        self.assertIn(("dj", A), got)

    def test_a_deck_run_for_one_usb(self):
        import app
        envs = []

        class Now:
            def __init__(self, wait, fn):
                self.fn = fn

            def start(self):
                self.fn()

            def cancel(self):
                pass
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.threading, "Timer", Now), \
                mock.patch.object(app.subprocess, "Popen", lambda cmd, **k: envs.append((k.get("env") or {}).get(
                    usbroles.PRESS)) or mock.Mock(pid=999999, wait=lambda: 0)):
            app._dj["timer"] = None
            app.dj_run(0, press=A)
            app.dj_run(0, press=True)
            app.dj_run(0)
        self.assertEqual(envs, [A, "1", None])
        app._dj["timer"], app._dj["press"] = mock.Mock(), A  # (one waiting for A, then Send to decks: every USB)
        with mock.patch.object(app.threading, "Timer", lambda w, fn: mock.Mock()):
            app.dj_run(0, press="-")
            self.assertEqual(app._dj["press"], A)  # (an id that couldn't be read never replaces one that could)
            app.dj_run(0, press=True)
            self.assertIs(app._dj["press"], True)
            app.dj_run(0)
            self.assertIs(app._dj["press"], True)  # (never lost to a later edit)
        app._dj["timer"], app._dj["press"] = None, False

    def test_a_fix_that_waits_for_rekordbox_to_quit_still_presses_for_main(self):
        import app
        runs, posts = [], []
        app._dj["after_quit"] = False
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "rb_running", lambda: True), \
                mock.patch.object(app, "dj_post", lambda p, b: posts.append(p)), \
                mock.patch.object(app, "dj_state", lambda: {}), mock.patch.object(app, "plains", lambda st: ["PROBLEM x"]), \
                mock.patch.object(app, "plain", lambda l: {"do": "again", "label": "Quit rekordbox"}):
            self.assertIsNone(app.problem_fix({"line": "PROBLEM x"}))
        self.assertEqual(posts, ["/api/dj/rekordbox-quit"])
        self.assertEqual(app._dj["after_quit"], A)
        app.quit_then("-")  # (another, its stick unread: A stays; Send to decks meanwhile: every USB)
        self.assertEqual(app._dj["after_quit"], A)
        self.assertIs(app.together(A, True), True)
        apps = iter([{"rekordbox"}, set()])

        class Stop(Exception):
            pass

        def gone():
            try:
                return next(apps)
            except StopIteration:
                raise Stop
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "apps_open", gone), \
                mock.patch.object(app.usbedit, "flush", lambda *a: None), \
                mock.patch.object(app, "dj_run", lambda w=0, press=False: runs.append(press)), \
                mock.patch.object(app.waiting, "still", lambda d: None), mock.patch.object(app, "usb_mend", lambda s: None), \
                mock.patch.object(app.time, "sleep", lambda s: None):
            with self.assertRaises(Stop):
                app.rekordbox_closes()
        self.assertEqual(runs, [A])  # (once it closed: the fix's press, then cleared)
        self.assertIs(app._dj["after_quit"], False)

    def test_the_chip_when_main_is_out_and_off(self):
        import autodecks
        autodecks.mark(self.dir)
        st = autodecks.status(self.dir, False, "Lexar", auto=False)
        self.assertEqual(st["say"], "1 change waits for Send to decks")
        self.assertNotIn("plug it in", st["tip"])
        self.assertEqual(autodecks.status(self.dir, False, "Lexar")["say"], "1 change waits for Lexar")

    def test_send_to_decks_during_a_copy_runs_after_it(self):
        import app
        busy = iter([{"stage": "copying"}] * 3)
        app._after["t"] = None

        class Now:
            def __init__(self, target, daemon):
                self.target = target

            def start(self):
                self.target()

            def is_alive(self):
                return False
        with mock.patch.object(app.threading, "Thread", Now), mock.patch.object(app.time, "sleep", lambda s: None), \
                mock.patch.object(app, "usb_plugged", lambda: self.a):
            got, out = self.started("sync_fix_usb", copy=lambda: next(busy, None))
        self.assertIsNone(out)
        self.assertEqual(got, [("usb.sh", "1")])  # (once the copy ended: your press, never dropped)
        app._after["t"] = None


class OwnSection(unittest.TestCase):
    def test_the_on_pill_is_red_like_the_other_pressed_toggles(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        rule = next(l for l in page.splitlines() if '.club .auto .st[aria-pressed="true"] {' in l)
        self.assertIn("var(--hot)", rule)
        self.assertNotIn("var(--ok)", rule)


    def test_auto_sync_is_its_own_section_with_its_state_in_words(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        at, fold = page.index('<section class="club" id="autoSync"'), page.index('<details class="fold" id="moreUsb">')
        self.assertLess(at, fold)  # (never inside the folded part)
        js = page[page.index("const au = $('autoSync')"):page.index("// the health check (health.py)")]
        for say in ("'Syncs when plugged in'", "'Only with Send to decks'", "aria-pressed"):
            self.assertIn(say, js)
        self.assertNotIn("\u27f3", js)
        self.assertNotIn("⟳", js)


if __name__ == "__main__":
    unittest.main()
