"""Update decks by itself (autodecks.py) and your main USB and the others (usbroles.py): a burst of changes is one
run a minute later; without your main USB they wait for its next plug-in; rekordbox open finishes later; a failure
is one line with Try again; a USB is known by the stick itself, so a different one with your main one's name, or any
USB you haven't chosen, is never written by any writer. All in temp folders (VOLUMES, CRATE_UUIDS), never /Volumes."""
import json, os, re, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

import autodecks, backup, engine, serato, usb_tidy, usbroles, rekordbox_usb
import test_backup

HERE = os.path.dirname(os.path.abspath(__file__))


class Folders(unittest.TestCase):
    """An app folder and a volumes folder; sticks are folders in it, each with the id CRATE_UUIDS gives it."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.dir, self.vol = os.path.join(self.t.name, "app"), os.path.join(self.t.name, "Volumes")
        os.makedirs(self.dir)
        os.makedirs(self.vol)
        self.ids = {}
        self.env = mock.patch.dict(os.environ, {"VOLUMES": self.vol, "CRATE_UUIDS": "{}"})
        self.env.start()
        os.environ.pop("CRATE_USB", None)
        os.environ.pop("CRATE_USB_KEEP", None)

    def tearDown(self):
        self.env.stop()
        self.t.cleanup()

    def plug(self, name, uid):
        p = os.path.join(self.vol, name)
        os.makedirs(p, exist_ok=True)
        self.ids[os.path.realpath(p)] = uid
        os.environ["CRATE_UUIDS"] = json.dumps(self.ids)
        return p

    def unplug(self, name):
        p = os.path.join(self.vol, name)
        self.ids.pop(os.path.realpath(p), None)
        os.environ["CRATE_UUIDS"] = json.dumps(self.ids)
        os.rename(p, p + ".gone")
        os.rename(p + ".gone", os.path.join(self.t.name, name + "-" + str(time.time())))

    def choose(self, name):
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write(name + "\n")

    def log(self):
        try:
            with open(os.path.join(self.dir, "dj.log")) as f:
                return f.read()
        except OSError:
            return ""


class Debounce(Folders):
    def test_a_burst_of_changes_is_one_run_a_minute_after_the_last(self):
        import app
        started = []
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "_dj", {"timer": None}), \
                mock.patch.object(app.subprocess, "Popen", lambda *a, **k: started.append(a)):
            app.dj_change("cue")
            first = app._dj["timer"]
            app.dj_change("grid")
            app.dj_change("genre", 15)
            last = app._dj["timer"]
            self.assertTrue(first.finished.is_set())  # (the earlier wait was called off)
            self.assertFalse(last.finished.is_set())
            self.assertEqual(last.interval, autodecks.QUIET)
            last.cancel()
        self.assertEqual(started, [])
        rec = autodecks.load(self.dir)
        self.assertEqual(rec["n"], 3)
        self.assertEqual(rec["kinds"], {"cue": 1, "grid": 1, "genre": 1})

    def test_due_only_after_a_quiet_minute(self):
        autodecks.mark(self.dir, "cue", now=1000)
        self.assertFalse(autodecks.due(self.dir, now=1030))
        self.assertTrue(autodecks.due(self.dir, now=1061))

    def test_every_change_the_decks_carry_is_noted(self):
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        for kind in ("cue", "grid", "smart", "genre", "playlist"):
            self.assertIn(f'dj_change("{kind}"', src, kind)


class Pending(Folders):
    def test_waits_for_your_main_usb_then_goes_on_at_plug_in(self):
        autodecks.mark(self.dir, "cue")
        autodecks.mark(self.dir, "genre")
        g = autodecks.gen(self.dir)
        autodecks.result(self.dir, g, ok=False)  # (Main's run without Main: the Mac's apps only)
        autodecks.finish(self.dir, 0, "", rb_open=False)
        self.assertEqual(autodecks.load(self.dir)["n"], 2)
        self.assertEqual(autodecks.status(self.dir, False, "Lexar")["say"],
                         "2 changes wait for Lexar")
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True)  # the run at the next plug-in
        self.assertEqual(autodecks.load(self.dir)["n"], 0)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["say"], "Up to date")

    def test_a_change_made_during_a_run_waits_for_the_next(self):
        for _ in range(2):
            autodecks.mark(self.dir, "cue")
        g = autodecks.gen(self.dir)  # the run starts
        autodecks.mark(self.dir, "cue")  # one made while it runs
        autodecks.result(self.dir, g, ok=True)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)

    def test_two_runs_never_take_the_same_changes_off_twice(self):
        for _ in range(2):
            autodecks.mark(self.dir, "cue")
        g1 = autodecks.gen(self.dir)  # one run starts
        g2 = autodecks.gen(self.dir)  # and another (usb.sh's) before it ends
        autodecks.mark(self.dir, "cue")  # a change made meanwhile
        autodecks.result(self.dir, g1, ok=True)
        autodecks.result(self.dir, g2, ok=True)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)

    def test_an_old_record_keeps_its_waiting_changes(self):
        with open(os.path.join(self.dir, autodecks.FILE), "w") as f:
            json.dump({"n": 3, "last": 1}, f)
        g = autodecks.gen(self.dir)
        autodecks.mark(self.dir, "cue")
        self.assertEqual(autodecks.load(self.dir)["n"], 4)
        autodecks.result(self.dir, g, ok=True)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)

    def test_only_dj_py_says_main_took_them(self):
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            self.assertNotIn('autodecks.py" done', f.read())
        with open(os.path.join(HERE, "dj.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("autodecks.result(dir, gen, ok=ready,", src)
        self.assertIn("ready = ready and not keep and not held and usbroles.allowed(dir, stick, volumes, \"main\")", src)
        self.assertLess(src.index("if stick and not usb_ask.ready(dir, stick):"), src.index("ready = bool(stick)"))
        autodecks.mark(self.dir, "cue")
        autodecks.finish(self.dir, 0, "", rb_open=False)  # (a good run that didn't say Main took them)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)
        autodecks.result(self.dir, None, ok=True)  # (a USB you keep up to date never acks Main's)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)

    def test_waiting_changes_run_when_the_crate_starts_with_main_in(self):
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('if autodecks.load(DIR).get("n") and usbroles.main_in(DIR) or autodecks.mac_due(DIR):', src)


class RekordboxOpen(Folders):
    def test_rest_goes_on_and_rekordbox_catches_up_on_close(self):
        autodecks.mark(self.dir, "cue")
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True)
        autodecks.finish(self.dir, 0, "rekordbox: waits until rekordbox is closed", rb_open=True)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["say"],
                         "Up to date")
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["tip"], "rekordbox catches up when you close it")
        autodecks.finish(self.dir, 0, "", rb_open=False)  # (the run when it closes)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["say"], "Up to date")

    def test_the_update_runs_again_when_rekordbox_closes(self):
        import app, inspect
        self.assertIn("dj_run(", inspect.getsource(app.rekordbox_closes))


class Failure(Folders):
    def test_one_line_then_cleared_by_the_next_good_run(self):
        autodecks.mark(self.dir, "cue")
        g = autodecks.gen(self.dir)
        autodecks.result(self.dir, g, ok=True, why=autodecks.problems(
            "2026-12-17 10:00:00  ENGINE PROBLEM: on Lexar: the library is locked\n"))
        st = autodecks.status(self.dir, True, "Lexar")
        self.assertEqual(st["fail"], "Couldn't update your decks: the library is locked.")
        self.assertEqual(autodecks.load(self.dir)["n"], 1)  # (a problem never counts as done)
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["fail"], "")
        self.assertEqual(autodecks.load(self.dir)["n"], 0)

    def test_a_programs_error_never_reaches_the_page(self):
        for line, said in (
                ("REKORDBOX USB PROBLEM on \"A: B\": KeyError: 'rel'", "rekordbox on your USB couldn't be updated."),
                ("REKORDBOX USB PROBLEM on \"Lexar\": KeyError: 'rel' (rekordbox_usb.py:1394)",
                 "rekordbox on your USB couldn't be updated."),
                ("REKORDBOX USB PROBLEM: the minute's check stopped (OSError(5, 'x'))", "rekordbox on your USB couldn't be updated."),
                ("ENGINE PROBLEM on \"Lexar\": 'NoneType' object has no attribute 'get'", "Engine DJ couldn't be updated."),
                ("ENGINE PROBLEM on \"Lexar\": 'rel'", "Engine DJ couldn't be updated."),
                ("SERATO PROBLEM on \"Lexar\": [Errno 28] No space left on device: '/Volumes/x'", "Serato couldn't be updated."),
                ("USB PROBLEM on \"Lexar\": sqlite3.OperationalError: disk I/O error", "Your USB couldn't be updated."),
                ("CUES PROBLEM on \"Lexar\": sqlalchemy.exc.NoResultFound: No row (cues.py:9)", "Your decks didn't get everything."),
                ("GRID PROBLEM on \"Lexar\": ZeroDivisionError: division by zero", "Your decks didn't get everything.")):
            autodecks.result(self.dir, 0, ok=True, why=autodecks.problems("2026-12-26 10:00  " + line))
            self.assertEqual(autodecks.status(self.dir, True, "Lexar")["fail"], said, line)
        # one kept from before this, as it was written then
        autodecks.change(self.dir, lambda rec: autodecks.failed(rec, "main", "KeyError: 'rel'"))
        self.assertEqual(autodecks.status(self.dir, True, "Lexar")["fail"], "Your decks didn't get everything.")

    def test_the_crates_own_sentence_is_said_whole(self):
        """(it stops with RuntimeError: <sentence>: the page says the sentence, to its end)"""
        import dj
        older = ("the older rekordbox library on the USB (export.pdb) has playlist changes made outside The Crate (an "
                 "older rekordbox or a deck); they are kept, so it was left as it was. Export the USB from rekordbox "
                 "once to bring the two libraries together")
        check = "the USB's rekordbox library didn't pass its check after the change, so it was put back as it was"
        for why in (older, check):
            err = 'Traceback:\n  File "%s", line 1824, in older\n    x\nRuntimeError: %s\n' % (os.path.join(HERE, "rekordbox_usb.py"), why)
            r = mock.Mock(returncode=1, stderr=err, stdout="")
            del dj.SAID[:]
            with mock.patch("dj.subprocess.run", return_value=r), mock.patch("dj.PY", sys.executable):
                dj.rekordbox_usb(self.dir, self.dir, [], [], self.vol, "Lexar")
            self.assertTrue(dj.SAID[-1].endswith(why + " (rekordbox_usb.py:1824)"), dj.SAID[-1])
            autodecks.result(self.dir, 0, ok=True, why=autodecks.problems("\n".join(dj.SAID)))
            self.assertEqual(autodecks.status(self.dir, True, "Lexar")["fail"], "Couldn't update your decks: " + why + ".")
        long = dj.stopped(err.replace(check, "x" * 400 + " Export it once"))
        self.assertTrue(long.endswith("x Export it once (rekordbox_usb.py:1824)") and len(long) == 300, long)

    def test_the_log_says_where_a_step_stopped_and_no_folders(self):
        import dj
        here = os.path.join(HERE, "rekordbox_usb.py")
        err = ('Traceback (most recent call last):\n  File "%s", line 1877, in <module>\n    x\n  File "%s", line 1394, in one\n'
               '    y\n  File "/x/lib/python3/site-packages/sqlalchemy/base.py", line 5, in go\n    z\n' % (here, here))
        self.assertEqual(dj.stopped(err + "KeyError: 'rel'\n"), "KeyError: 'rel' (rekordbox_usb.py:1394)")
        said = dj.stopped(err + "FileNotFoundError: [Errno 2] No such file: \"/Users/ann/It's here/a b.mp3\"\n")
        self.assertEqual(said, 'FileNotFoundError: [Errno 2] No such file: "a b.mp3" (rekordbox_usb.py:1394)')
        self.assertTrue(dj.stopped(err + "ValueError: " + "x" * 900).endswith("(rekordbox_usb.py:1394)"))
        self.assertEqual(dj.stopped("the library is locked\n"), "the library is locked")  # (its own words: as they are)
        self.assertEqual(dj.stopped("", "it stopped"), "it stopped")
        r = mock.Mock(returncode=1, stderr=err + "KeyError: 'rel'\n", stdout="")
        with mock.patch("dj.subprocess.run", return_value=r), mock.patch("dj.PY", sys.executable):
            dj.rekordbox_usb(self.dir, self.dir, [], [], self.vol, "Lexar")
        self.assertIn('REKORDBOX USB PROBLEM on "Lexar": KeyError: \'rel\' (rekordbox_usb.py:1394)', dj.read(self.dir, "dj.log"))

    def test_a_grid_problem_is_a_problem(self):
        self.assertEqual(autodecks.problems("x  GRID PROBLEM: on Lexar: the grid couldn't be set"),
                         "the grid couldn't be set")

    def test_a_run_that_stopped_short_is_one_line(self):
        autodecks.finish(self.dir, 1, "", rb_open=False)
        self.assertEqual(autodecks.status(self.dir, True)["fail"],
                         "Couldn't update your decks: the update stopped before it finished.")

    def test_busy_is_not_a_failure(self):
        autodecks.finish(self.dir, 75, "", rb_open=False)
        self.assertEqual(autodecks.status(self.dir, True)["fail"], "")

    def test_the_page_shows_it_with_try_again(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("el('span', { textContent: K.fail }),\n      el('button', { textContent: 'Try again'", page)
        self.assertIn('>Send to decks</button><span class="deckChip" id="decksSay" role="status" hidden></span>', page)
        self.assertNotIn('Update now', page)  # (one name for it everywhere)
        self.assertIn('class="ghost go" id="run"', page)  # (the main page's red, at the header's size)
        self.assertIn('<a class="ghost lib" href="/">&larr; The Crate</a>', page)  # (milk, as Library Manager)
        self.assertNotIn('a.ghost.lib { background: transparent', page)  # (never turned back to a quiet one)
        self.assertIn('<a class="ghost" href="https://acoustid.org/new-application"', page)  # (set-up's link stays quiet)
        self.assertNotIn('id="sDecks"', page)  # (the decks' state has one home, the chip: no second line to disagree)
        self.assertIn(": btn('Fix damaged songs', () => $('run').click())]", page)  # (the alert's button names its fix)


class Roles(Folders):
    def test_migration_your_chosen_usb_becomes_main_by_its_id(self):
        self.choose("Lexar")
        self.assertFalse(usbroles.allowed(self.dir, os.path.join(self.vol, "Lexar")))  # (never by its name alone)
        self.assertEqual(usbroles.main_in(self.dir), "")
        self.assertFalse(os.path.exists(os.path.join(self.dir, usbroles.FILE)))
        p = self.plug("Lexar", "AAAA-1111")
        rec = usbroles.migrate(self.dir)
        self.assertEqual(rec["sticks"]["AAAA-1111"]["role"], "main")
        self.assertTrue(usbroles.allowed(self.dir, p))
        self.assertEqual(usbroles.main_in(self.dir), p)

    def test_two_usbs_with_the_same_name_only_main_is_written(self):
        self.choose("Lexar")
        main = self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        self.unplug("Lexar")
        other = self.plug("Lexar", "BBBB-2222")  # a different stick, the same name
        self.assertFalse(usbroles.allowed(self.dir, other))
        self.assertEqual(usbroles.main_in(self.dir), "")
        self.assertFalse(usbroles.guard(self.dir, other, "The copy"))
        self.assertIn('USB GUARD: The copy left "Lexar" alone', self.log())
        page = usbroles.page(self.dir)
        x = page["new"][0]
        self.assertTrue(x["other"])
        self.assertEqual(usbroles.new_line(x, page["main"]), 'This is a different USB from your main "Lexar".')
        self.assertEqual(main, other)  # (the same path: only the id tells them apart)

    def test_main_plugged_in_under_another_name_is_still_main(self):
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        self.unplug("Lexar")
        self.plug("Lexar", "BBBB-2222")
        p = self.plug("Lexar 1", "AAAA-1111")
        self.assertEqual(usbroles.main_name(self.dir), "Lexar 1")
        with open(os.path.join(self.dir, "usb.txt")) as f:
            self.assertEqual(f.read().strip(), "Lexar 1")
        self.assertTrue(usbroles.allowed(self.dir, p))

    def test_an_unknown_usb_is_never_written(self):
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        p = self.plug("Friend", "CCCC-3333")
        self.assertFalse(usbroles.allowed(self.dir, p))
        r = subprocess.run([sys.executable, os.path.join(HERE, "usbroles.py"), "ok", self.dir, p, "The copy"])
        self.assertEqual(r.returncode, 3)
        x = usbroles.page(self.dir)["new"][0]
        self.assertEqual(usbroles.new_line(x, "Lexar"), 'New USB "Friend" plugged in.')

    def test_keep_up_to_date_and_ignore(self):
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        b = self.plug("Spare", "BBBB-2222")
        c = self.plug("Friend", "CCCC-3333")
        usbroles.set_role(self.dir, b, "keep")
        usbroles.set_role(self.dir, c, "off")
        self.assertTrue(usbroles.allowed(self.dir, b))
        self.assertFalse(usbroles.allowed(self.dir, c))
        self.assertEqual(usbroles.kept(self.dir), [("Spare", b)])
        self.assertEqual(usbroles.page(self.dir)["new"], [])
        self.assertFalse(usbroles.set_by_id(self.dir, "AAAA-1111", None))  # (Main is changed, never just forgotten)
        self.assertTrue(usbroles.set_by_id(self.dir, "CCCC-3333", None))

    def test_use_as_main_leaves_the_old_main_alone(self):
        self.choose("Lexar")
        a = self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        b = self.plug("New", "BBBB-2222")
        usbroles.set_role(self.dir, b, "main")
        self.assertEqual(usbroles.main_name(self.dir), "New")
        self.assertFalse(usbroles.allowed(self.dir, a))

    def test_badges_and_size_when_two_share_a_name(self):
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        b = self.plug("Lexar 1", "BBBB-2222")
        usbroles.set_role(self.dir, b, "keep")
        usbroles.touch(self.dir, os.path.join(self.vol, "Lexar"))
        sizes = {"Lexar": 125e9, "Lexar 1": 62e9}
        with mock.patch.object(usbroles, "size", lambda p: int(sizes.get(os.path.basename(p), 0))):
            got = {x["id"]: x for x in usbroles.page(self.dir)["sticks"]}
        self.assertEqual(got["AAAA-1111"]["label"], "Lexar · 128 GB · Main")
        self.assertEqual(got["BBBB-2222"]["label"], "Lexar · 64 GB · Backup")
        self.assertEqual(got["AAAA-1111"]["seen"], "last used today")

    def test_badge_without_a_clash_is_just_the_role(self):
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        x = usbroles.page(self.dir)["sticks"][0]
        self.assertEqual((x["label"], x["badge"], x["seen"]), ("Lexar · Main", "Main", ""))

    def test_the_page_names_them_with_badges(self):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        for s in ("btn('Use as main'", "btn('Also keep up to date'", "btn('Ignore'", "'Your USBs'", "x.label"):
            self.assertIn(s, page)
        with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
            self.assertIn("s.usbLabel", f.read())


class Writers(Folders):
    """Every writer leaves a USB alone that isn't Main or kept: nothing on it changes."""

    def setUp(self):
        super().setUp()
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        self.friend = self.plug("Lexar 1", "CCCC-3333")
        db = engine.db_path(self.friend)
        os.makedirs(os.path.dirname(db))
        with open(db, "wb") as f:
            f.write(b"x")
        self.before = self.files()

    def files(self):
        out = {}
        for r, _, fs in os.walk(self.friend):
            for n in fs:
                p = os.path.join(r, n)
                with open(p, "rb") as f:
                    out[os.path.relpath(p, self.friend)] = f.read()
        return out

    def tearDown(self):
        self.assertEqual(self.files(), self.before)
        self.assertIn("USB GUARD", self.log())
        super().tearDown()

    def test_engine(self):
        self.assertEqual(engine.write(self.friend, [], {}, os.path.join(self.dir, "dj-backups")), "")

    def test_serato(self):
        self.assertEqual(serato.write(self.friend, [], {}, self.dir), "")

    def test_tidy(self):
        self.assertEqual(usb_tidy.tidy(self.dir, self.dir, self.friend), (0, 0, 0, 0, 0))

    def test_rekordbox_export(self):
        self.assertEqual(rekordbox_usb.write({"usb": self.friend, "dir": self.dir, "src": self.dir, "songs": []}), "")

    def test_the_copy_in_usb_sh(self):
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.assertLess(sh.index('usbroles.py" ok'), sh.index("rsync"))
        usbroles.guard(self.dir, self.friend, "The copy")

    def test_cues(self):
        with open(os.path.join(HERE, "cues.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('not usbroles.guard(job["dir"], job["usb"], "The cues")', src)
        usbroles.guard(self.dir, self.friend, "The cues")

    def test_deck_update(self):
        with open(os.path.join(HERE, "dj.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('if stick and not usbroles.guard(dir, stick, "The deck update", volumes, role="keep" if keep '
                      'else "main"):', src)
        usbroles.guard(self.dir, self.friend, "The deck update")

    def test_cue_editor_and_mend_write_only_main(self):
        import usbedit, usbsongs
        usbroles.set_role(self.dir, self.friend, "keep")  # (kept: still never the Cue Editor's or a mend's)
        self.before = self.files()
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar 1")  # (even under the name usb.txt says)
        self.assertEqual(usbedit.stick(self.dir), os.path.join(self.vol, "Lexar"))  # (Main, by its id)
        self.assertEqual(usbsongs.apply({"dir": self.dir, "usb": self.friend}, {}, {}, None),
                         {"*": "plug in your main USB"})
        with open(os.path.join(HERE, "rekordbox_usb.py"), encoding="utf-8") as f:
            self.assertIn('usbroles.guard(here, job.get("usb") or "", "The analysis mend", role="main")', f.read())


class RestoreGuard(unittest.TestCase):
    setUp, tearDown, put, read = (test_backup.Restore.setUp, test_backup.Restore.tearDown, test_backup.Restore.put,
                                  test_backup.Restore.read)

    def test_a_backup_goes_only_onto_a_usb_you_chose(self):
        backup.save(self.dir, place="mac")
        got = backup.run(self.dir, self.usb, self.src)
        usbroles.set_role(self.dir, self.usb, "main")
        before = sorted(os.listdir(self.new))
        said = backup.restore(self.dir, self.new, self.src, "Lexar", got["id"])
        self.assertIn("isn't your main USB", said)
        self.assertEqual(sorted(os.listdir(self.new)), before)
        usbroles.set_role(self.dir, self.new, "main")  # (the page: a new stick a backup goes onto becomes Main)
        self.assertNotIn("PROBLEM", backup.restore(self.dir, self.new, self.src, "Lexar", got["id"]))

    def test_a_backup_goes_back_only_on_the_stick_you_pressed_it_for(self):
        backup.save(self.dir, place="mac")
        got = backup.run(self.dir, self.usb, self.src)
        ids = {os.path.realpath(self.new): "N-1"}
        with mock.patch.dict(os.environ, {"CRATE_UUIDS": json.dumps(ids)}):
            usbroles.set_role(self.dir, self.new, "main")
            before = sorted(os.listdir(self.new))
            said = backup.restore(self.dir, self.new, self.src, "Lexar", got["id"], "N-0")  # (pressed for another)
            self.assertIn("another USB is plugged in under its name", said)
            real = backup.run

            def swapped(*a, **k):  # (while what's on it now is kept: another stick in under its name)
                out = real(*a, **k)
                os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.new): "N-2"})
                return out
            with mock.patch.object(backup, "run", swapped):
                said = backup.restore(self.dir, self.new, self.src, "Lexar", got["id"], "N-1")
            self.assertIn("another USB is plugged in under its name", said)
        self.assertEqual(sorted(os.listdir(self.new)), before)
        src = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        self.assertIn('uid = usbroles.which(DIR, at)[0]', src)
        self.assertIn('job = ["restore", DIR, at, OUT, r["name"], r["day"], uid]', src)

    def files(self, top):
        return sorted((os.path.relpath(os.path.join(d, f), top), os.path.getsize(os.path.join(d, f)))
                      for d, _, fs in os.walk(top) for f in fs)

    def test_a_stick_swapped_during_the_downloads_or_a_copy_is_left_alone(self):
        backup.save(self.dir, place="mac")
        got = backup.run(self.dir, self.usb, self.src)
        with mock.patch.dict(os.environ, {"CRATE_UUIDS": json.dumps({os.path.realpath(self.new): "N-1"})}):
            usbroles.set_role(self.dir, self.new, "main")
            before = self.files(self.new)

            def swap():  # (another stick in under its name)
                os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.new): "N-2"})
            for name in ("has", "copy"):  # (the backup gathered from the cloud; a file written beside its place)
                real = getattr(backup, name)

                def late(*a, real=real, **k):
                    out = real(*a, **k)
                    swap()
                    return out
                os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.new): "N-1"})
                with mock.patch.object(backup, name, late):
                    said = backup.restore(self.dir, self.new, self.src, "Lexar", got["id"], "N-1")
                self.assertIn("another USB is plugged in under its name", said, name)
                now = self.files(self.new)
                if name == "copy":  # (never removed by its path once the stick isn't the one: it may be the other's)
                    left = [f for f in now if f not in before]
                    self.assertEqual([f[0].endswith(".crate-tmp") for f in left], [True], left)
                    now = [f for f in now if f not in left]
                self.assertEqual(now, before, name)
            os.environ["CRATE_UUIDS"] = json.dumps({os.path.realpath(self.new): "N-1"})
            self.assertNotIn("PROBLEM", backup.restore(self.dir, self.new, self.src, "Lexar", got["id"], "N-1"))
            self.assertNotEqual(self.files(self.new), before)  # (the very stick: put back)


class MainOnly(Folders):
    """Main is known by its id, never by its name: a kept stick plugged in under Main's last name is not Main."""

    def setUp(self):
        super().setUp()
        self.choose("Lexar")
        self.main = self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        self.kept = self.plug("Lexar 1", "BBBB-2222")
        usbroles.set_role(self.dir, self.kept, "keep")

    def swap(self):
        """Main out; the kept stick comes back under Main's name."""
        self.unplug("Lexar")
        self.unplug("Lexar 1")
        return self.plug("Lexar", "BBBB-2222")

    def test_a_stick_named_like_a_mac_volume_is_still_found(self):
        for name, uid in (("Data", "CCCC-3333"), ("Update", "DDDD-4444")):
            p = self.plug(name, uid)
            usbroles.set_role(self.dir, p, "keep")
        self.assertEqual(sorted(v for v, _ in usbroles.kept(self.dir)), ["Data", "Lexar 1", "Update"])

    def test_a_kept_stick_under_mains_name_gets_no_main_run(self):
        p = self.swap()
        self.assertFalse(usbroles.guard(self.dir, p, "The deck update", role="main"))
        self.assertIn("isn't your main USB", self.log())
        self.assertTrue(usbroles.guard(self.dir, p, "The deck update", role="keep"))
        self.assertEqual(usbroles.main_in(self.dir), "")

    def test_the_usb_check_is_mains_alone(self):
        p = self.swap()
        src = open(os.path.join(HERE, "health.py"), encoding="utf-8").read()
        self.assertIn('usbroles.guard(dir, usb, "The USB check", volumes, role="main")', src)
        self.assertFalse(usbroles.guard(self.dir, p, "The USB check", self.vol, role="main"))

    def test_main_is_never_demoted_by_itself(self):
        with self.assertRaises(ValueError):
            usbroles.set_role(self.dir, self.main, "keep")
        self.assertEqual(usbroles.main_in(self.dir), self.main)
        with self.assertRaises(ValueError):  # (the page showed another stick than the one under that name now)
            usbroles.set_role(self.dir, self.main, "main", uid="BBBB-2222")

    def test_a_stick_with_a_role_is_never_made_main_by_its_name(self):
        rec = usbroles.load(self.dir)
        rec["sticks"].pop("AAAA-1111")  # (no Main known)
        usbroles.save(self.dir, rec)
        self.swap()
        usbroles.migrate(self.dir)
        self.assertEqual(usbroles.load(self.dir)["sticks"]["BBBB-2222"]["role"], "keep")

    def test_usb_sh_checks_by_id_before_each_write(self):
        env = dict(os.environ)
        ok = subprocess.run([sys.executable, os.path.join(HERE, "usbroles.py"), "ok", self.dir, self.main, "The copy"],
                            capture_output=True, text=True, env=env)
        self.assertEqual((ok.returncode, ok.stdout.strip()), (0, "AAAA-1111"))
        same = [sys.executable, os.path.join(HERE, "usbroles.py"), "same", self.dir, self.main, "AAAA-1111"]
        self.assertEqual(subprocess.run(same, env=env).returncode, 0)
        self.unplug("Lexar")
        self.plug("Lexar", "CCCC-3333")  # (another stick swapped in under its name meanwhile)
        self.assertEqual(subprocess.run(same, env=dict(os.environ)).returncode, 3)
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.assertLess(sh.index("\nsame\nrm -f"), sh.index("if rsync"))

    def test_one_change_at_a_time_to_the_record(self):
        with usbroles.locked(self.dir):
            with usbroles.locked(self.dir):  # (re-entrant: no deadlock)
                pass
        real = usbroles.info

        def slow(path, vol=None):  # another writer changes a role while touch reads the stick
            got = real(path, vol)
            if path == self.kept:
                t = threading.Thread(target=usbroles.set_by_id, args=(self.dir, "BBBB-2222", "off"))
                t.start()
                t.join(5)
            return got
        with mock.patch.object(usbroles, "info", slow):
            usbroles.touch(self.dir, self.kept)
        self.assertEqual(usbroles.load(self.dir)["sticks"]["BBBB-2222"]["role"], "off")


class AppMainOnly(MainOnly):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        for k, v in (("DIR", self.dir), ("dj_run", lambda wait=0: None)):
            p = mock.patch.object(app, k, v)
            p.start()
            self.addCleanup(p.stop)

    def test_main_stays_main_on_the_page(self):
        said = self.app.usb_role({"id": "AAAA-1111", "role": "keep"})
        self.assertEqual(said, "Choose another USB as your main one first.")
        self.assertEqual(usbroles.load(self.dir)["sticks"]["AAAA-1111"]["role"], "main")

    def test_the_page_and_a_mend_never_take_another_stick_for_main(self):
        self.swap()
        self.assertEqual(self.app.usb_plugged(), "")
        lib = os.path.join(self.vol, "Lexar", "PIONEER", "rekordbox", "exportLibrary.db")
        os.makedirs(os.path.dirname(lib))
        open(lib, "w").close()
        os.utime(lib, (time.time() - 600, time.time() - 600))
        with mock.patch.object(self.app.dj, "PY", sys.executable), \
                mock.patch.object(self.app.usb_ask, "ready", lambda *a: True), \
                mock.patch.object(self.app.subprocess, "run") as run:
            self.app.usb_mend({})
        run.assert_not_called()
        src = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        self.assertIn('"usbPlugged": bool(usb_plugged())', src)
        self.assertIn("at, plugged = main or os.path.join(", src)

    def test_a_backup_never_goes_on_another_stick_under_mains_name(self):
        self.swap()
        said = self.app.dj_post("/api/dj/backup", {"restore": {"name": "Lexar", "day": "x"}})
        self.assertIn("different USB from your main", said)
        self.assertEqual(usbroles.load(self.dir)["sticks"]["BBBB-2222"]["role"], "keep")


class SameStickThroughout(MainOnly):
    """Every check in a run is for the stick it started on, by its id and its role (usbroles.pin): one swapped in
    under the same name meanwhile, or a kept one under Main's name, gets nothing of Main's."""

    def cli(self, *a):
        return subprocess.run([sys.executable, os.path.join(HERE, "usbroles.py"), *a], capture_output=True, text=True,
                              env=dict(os.environ))

    def test_usb_sh_asks_for_the_role_it_copies_as(self):
        p = self.swap()  # (the kept stick under Main's name: a Main copy refused, a kept one fine)
        self.assertNotEqual(self.cli("ok", self.dir, p, "The copy", "main").returncode, 0)
        self.assertEqual(self.cli("ok", self.dir, p, "The copy", "keep").stdout.strip(), "BBBB-2222")
        self.assertEqual(self.cli("same", self.dir, p, "BBBB-2222", "keep").returncode, 0)
        self.assertNotEqual(self.cli("same", self.dir, p, "BBBB-2222", "main").returncode, 0)
        sh = open(os.path.join(HERE, "usb.sh"), encoding="utf-8").read()
        self.assertIn('ok "$DIR" "$DEST" "The copy" "$ROLE"', sh)
        self.assertIn('export CRATE_USB_ID="$USBID" CRATE_USB_ROLE="$ROLE"', sh)
        self.assertLess(sh.index("unset CRATE_USB_ID CRATE_USB_ROLE"), sh.index('ok "$DIR" "$DEST"'))

    def test_a_pinned_run_never_writes_on_another_stick(self):
        with usbroles.pin("AAAA-1111", "main"):
            self.assertTrue(usbroles.allowed(self.dir, self.main))
            self.assertFalse(usbroles.allowed(self.dir, self.kept))  # (kept, but not the one this run is for)
            p = self.swap()
            self.assertFalse(usbroles.allowed(self.dir, p))
        self.assertNotIn(usbroles.PIN, os.environ)
        self.assertTrue(usbroles.allowed(self.dir, p, role="keep"))

    def test_mains_name_never_makes_another_stick_main(self):
        import usb_ask
        rec = usbroles.load(self.dir)
        rec["sticks"].pop("AAAA-1111")
        usbroles.save(self.dir, rec)
        usb_ask.save(self.dir, {"note-main": {"yes": True, "name": "Lexar", "kinds": usb_ask.KINDS}})
        self.unplug("Lexar")
        self.plug("Lexar", "DDDD-4444")  # (a stranger under its name; the one you allowed left its note)
        usbroles.migrate(self.dir)
        self.assertNotIn("DDDD-4444", usbroles.load(self.dir)["sticks"])

    def test_an_unreadable_record_never_starts_over(self):
        with open(os.path.join(self.dir, usbroles.FILE), "w") as f:
            f.write("{half")
        self.unplug("Lexar")
        self.plug("Lexar", "DDDD-4444")
        rec = usbroles.migrate(self.dir)
        self.assertTrue(rec.get("bad"))
        self.assertFalse(usbroles.allowed(self.dir, os.path.join(self.vol, "Lexar")))
        with open(os.path.join(self.dir, usbroles.FILE)) as f:
            self.assertEqual(f.read(), "{half")  # (left as it was for a look, never replaced)

    def test_undo_for_cues_is_mains_alone(self):
        import dj
        self.swap()
        got = []
        with mock.patch.object(dj, "cues", lambda dir, src, stick, usb, **k: got.append(stick)), \
                mock.patch.object(dj.usb_ask, "ready", lambda *a: True):
            dj.cues_back(self.dir, self.dir, self.vol)
        self.assertEqual(got, [""])

    def test_mp3_copies_never_take_originals_off_another_stick(self):
        import usb_mp3
        kept = os.path.join(self.dir, "kept-a.flac")
        open(kept, "w").close()

        def songs(at):  # (an original and its MP3 on the stick at AT, and the run's record of it)
            for p, b in ((os.path.join(at, "a.flac"), b"lossless"), (os.path.join(at, "a.mp3"), b"mp3")):
                with open(p, "wb") as f:
                    f.write(b)
            song = os.path.join(at, "a.flac")
            return {"pending": {"Lexar:/a.flac": {"kept": kept, "sha": usb_mp3.sha(song), "mp3": "/a.mp3",
                                                  "size": os.path.getsize(song)}}, "skip": {}, "done": 1}
        with mock.patch.object(usb_mp3.backup, "look", lambda *a, **k: {kept: "c"}), \
                mock.patch.object(usb_mp3, "save", lambda *a: None), usbroles.pin("AAAA-1111", "main"):
            self.assertEqual(usb_mp3.give_back(self.dir, self.main, songs(self.main)), 1)  # (the very stick)
            self.unplug("Lexar")  # (Main out while the run waited; another stick in under its name)
            other = self.plug("Lexar", "DDDD-4444")
            self.assertEqual(usb_mp3.give_back(self.dir, other, songs(other)), 0)
            self.assertTrue(os.path.isfile(os.path.join(other, "a.flac")))
            self.assertEqual(usb_mp3.stop_why(self.dir, other, 0), "another USB is plugged in under its name now")
            self.assertEqual(usb_mp3.go(self.dir, other), 1)
        self.assertIn("isn't the main USB this run started on", self.log())

    def test_beat_grids_check_the_stick_again(self):
        import gridedit
        p = self.swap()
        gridedit.put(self.dir, "a.wav", 128, 40)
        places = []
        with mock.patch.object(gridedit, "mac_place", lambda *a: (None, None)), \
                mock.patch.object(gridedit, "usb_place", lambda *a: places.append("usb")), \
                mock.patch.object(gridedit, "engine_place", lambda *a: places.append("engine")), \
                mock.patch.object(gridedit, "serato_place", lambda *a: places.append("serato")):
            said = gridedit.run({"dir": self.dir, "src": self.dir, "usb": p, "is_open": lambda: False,
                                 "songs": [{"rel": "a.wav"}]})
        self.assertEqual(places, [])
        self.assertTrue(any(l.startswith("PROBLEM") and "left alone" in l for l in said))

    def test_a_repair_after_the_long_reads_checks_the_stick_again(self):
        import health
        src = open(os.path.join(HERE, "health.py"), encoding="utf-8").read()
        self.assertIn('"the USB isn\'t the one this check read any more" if gone()', src)
        self.assertIn("not gone() and usb_ask.ready(dir, usb)", src)

    def test_a_kept_sticks_cue_state_is_under_its_id(self):
        import dj
        jobs = []

        def run(cmd, input=None, **k):
            jobs.append(json.loads(input))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
            dj.cues(self.dir, self.dir, self.kept, "Lexar 1", rels=[], follow=True)
            self.unplug("Lexar 1")
            again = self.plug("Lexar 2", "BBBB-2222")  # (the same stick under another mount name)
            dj.cues(self.dir, self.dir, again, "Lexar 2", rels=[], follow=True)
        self.assertEqual([j["label"] for j in jobs], ["BBBB-2222", "BBBB-2222"])

    def test_mains_cue_state_stays_under_its_name_when_it_comes_back_as_lexar_1(self):
        import dj
        jobs = []

        def run(cmd, input=None, **k):
            jobs.append(json.loads(input))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
            dj.cues(self.dir, self.dir, self.main, "Lexar", rels=[])
            self.unplug("Lexar")
            self.unplug("Lexar 1")
            self.plug("Lexar", "BBBB-2222")  # (the kept stick took Main's name; Main is "Lexar 1" now)
            again = self.plug("Lexar 1", "AAAA-1111")
            self.assertEqual(usbroles.main_name(self.dir), "Lexar 1")
            dj.cues(self.dir, self.dir, again, "Lexar 1", rels=[])
            dj.cues(self.dir, self.dir, again, "Lexar 1", undo=True)
        self.assertEqual([j.get("label") for j in jobs], ["Lexar", "Lexar", "Lexar"])
        self.assertFalse(any(j.get("follow") for j in jobs))
        src = open(os.path.join(HERE, "cues.py"), encoding="utf-8").read()  # (undo reads under that label too)
        self.assertLess(src.index('FOLLOW, LABEL = bool(job.get("follow"))'), src.index('if job.get("undo"):\n        print(undo('))

    def test_mains_first_tag_is_the_name_its_cue_history_is_under(self):
        self.unplug("Lexar")
        self.unplug("Lexar 1")
        self.plug("Lexar", "BBBB-2222")
        again = self.plug("Lexar 1", "AAAA-1111")
        self.assertEqual(usbroles.main_name(self.dir), "Lexar 1")  # (usb.txt follows: "Lexar 1" now)
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"a.mp3": {"truth": {}, "usbdb@Lexar": {"hot1": 1.0}, "mac": {}}}}, f)
        rec = usbroles.load(self.dir)
        rec["sticks"]["AAAA-1111"].pop("tag", None)  # (a record from before tags: its first run is now)
        usbroles.save(self.dir, rec)
        self.assertEqual(usbroles.tag(self.dir, "AAAA-1111"), "Lexar")
        self.assertEqual(usbroles.first_tag(self.dir, ["Mix 2"]), "Mix 2")  # (no history: the name as it is)

    def test_grid_and_genre_baselines_follow_main_under_a_new_mount_name(self):
        import dj, gridedit
        self.unplug("Lexar")
        again = self.plug("Lexar 1", "AAAA-1111")  # Main, mounted under another name today
        tag = usbroles.tag(self.dir, "AAAA-1111")
        self.assertEqual(dj.label(self.dir, again), tag)
        self.assertEqual(dj.label(self.dir, again, follow=True), "AAAA-1111")
        self.assertEqual(gridedit.label({"label": tag}, again), tag)
        self.assertEqual(gridedit.label({}, again), "Lexar 1")  # (none given: the mount name, as before)
        out = mock.Mock(returncode=0, stdout=json.dumps({"a.mp3": "House"}))
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", lambda *a, **k: out), \
                mock.patch("engine.genres_there", lambda stick, songs: {"a.mp3": "House"}):
            got = dj.seen(self.dir, self.dir, [{"rel": "a.mp3"}], again)
        self.assertEqual(sorted(got), ["engine@" + tag, "rekordbox", "rekordbox-usb@" + tag])
        jobs = []
        with mock.patch.object(dj, "PY", sys.executable), \
                mock.patch.object(dj.subprocess, "run", lambda a, input, **k: jobs.append(json.loads(input)) or out):
            open(os.path.join(self.dir, "grid-edits.json"), "w").close()
            dj.grids(self.dir, self.dir, [], again, "Lexar 1")
        self.assertEqual(jobs[0]["label"], tag)
        src = open(os.path.join(HERE, "dj.py"), encoding="utf-8").read()
        body = src[src.index("    there = seen(dir, src, songs, stick) if not keep else {}"):
                   src.index("    place(dir, songs + kept, stick, usb, file=True)")]
        self.assertIn("    if gone():", body)  # (after the long reads, before anything on it is filed)

    def test_mains_baselines_from_before_its_tag_move_to_it_once(self):
        import dj
        grids = {"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10], "engine@DJ": [128, 11],
                                                         "mac": [128, 10]}}}
        written = {"rekordbox": {"a.mp3": "House"}, "rekordbox-usb@DJ": {"a.mp3": "Techno"}}
        for name, data in (("grid-edits.json", grids), ("dj-written.json", written)):
            with open(os.path.join(self.dir, name), "w") as f:
                json.dump(data, f)
        self.unplug("Lexar")  # Main ("Lexar" its tag) renamed DJ before this update: its baselines under "DJ"
        dj_stick = self.plug("DJ", "AAAA-1111")
        self.assertEqual(dj.label(self.dir, dj_stick), "Lexar")
        got = json.load(open(os.path.join(self.dir, "grid-edits.json")))["a.mp3"]["done"]
        self.assertEqual(got, {"usb@Lexar": [128, 10], "engine@Lexar": [128, 11], "mac": [128, 10]})
        got = json.load(open(os.path.join(self.dir, "dj-written.json")))
        self.assertEqual(got, {"rekordbox": {"a.mp3": "House"}, "rekordbox-usb@Lexar": {"a.mp3": "Techno"}})
        with open(os.path.join(self.dir, "dj-written.json"), "w") as f:  # (once: never again after)
            json.dump(written, f)
        dj.label(self.dir, dj_stick)
        self.assertEqual(json.load(open(os.path.join(self.dir, "dj-written.json"))), written)

    def test_a_main_whose_tag_is_its_name_keeps_its_baselines_as_they_are(self):
        import dj  # (his "Lexar": usb@Lexar, engine@Lexar, rekordbox-usb@Lexar stay just so)
        grids = {"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@Lexar": [128, 10], "engine@Lexar": [128, 11]}}}
        written = {"rekordbox-usb@Lexar": {"a.mp3": "Techno"}, "engine@Lexar": {"a.mp3": "Techno"}}
        for name, data in (("grid-edits.json", grids), ("dj-written.json", written)):
            with open(os.path.join(self.dir, name), "w") as f:
                json.dump(data, f)
        before = [open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")]
        self.assertEqual(dj.label(self.dir, self.main), "Lexar")
        self.assertEqual([open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")],
                         before)

    def test_a_second_stick_of_mains_name_made_main_never_takes_its_baselines(self):
        import dj  # (his "Lexar" kept; another "Lexar" made Main: tagged "Lexar#<id>", it starts with none)
        dj.label(self.dir, self.main)  # (the first Lexar's tag, "Lexar", kept for good)
        grids = {"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@Lexar": [128, 10], "engine@Lexar": [128, 11]}}}
        written = {"rekordbox-usb@Lexar": {"a.mp3": "Techno"}, "engine@Lexar": {"a.mp3": "Techno"}}
        for name, data in (("grid-edits.json", grids), ("dj-written.json", written)):
            with open(os.path.join(self.dir, name), "w") as f:
                json.dump(data, f)
        before = [open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")]
        old = usbroles.main_id(usbroles.load(self.dir))
        self.unplug("Lexar")
        new = self.plug("Lexar", "CCCC-3333")
        rec = usbroles.load(self.dir)
        rec["sticks"][old]["role"] = "keep"
        rec["sticks"][usbroles.info(new, os.path.dirname(new))["id"]] = {"name": "Lexar", "role": "main"}
        usbroles.save(self.dir, rec)
        got = dj.label(self.dir, new)
        self.assertNotEqual(got, "Lexar")
        self.assertTrue(got.startswith("Lexar#"))
        self.assertEqual([open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")],
                         before)  # (the first Lexar's baselines stay its own)

    def test_a_new_main_under_the_old_ones_name_gets_its_own_tag(self):
        rec = usbroles.load(self.dir)
        old = usbroles.main_id(rec)
        rec["sticks"][old].pop("tag", None)  # (a record from before tags)
        usbroles.save(self.dir, rec)
        with open(os.path.join(self.dir, "cues-state.json"), "w") as f:
            json.dump({"tracks": {"a.mp3": {"truth": {}, "usbdb@Lexar": {"hot1": 1.0}, "mac": {}}}}, f)
        self.unplug("Lexar")  # the old Main out; a new stick called the same chosen as Main
        new = self.plug("Lexar", "CCCC-3333")
        usbroles.set_role(self.dir, new, "main", self.vol)
        self.assertEqual(usbroles.tag(self.dir, old), "Lexar")  # (the old one keeps its cue history's name)
        self.assertEqual(usbroles.tag(self.dir, "CCCC-3333"), "Lexar#CCCC-333")
        usbroles.set_by_id(self.dir, old, "main")  # chosen back in Options while it's out
        usbroles.set_by_id(self.dir, "CCCC-3333", "main")
        self.assertEqual((usbroles.tag(self.dir, old), usbroles.tag(self.dir, "CCCC-3333")), ("Lexar", "Lexar#CCCC-333"))
        rec = usbroles.load(self.dir)  # an offline promotion: a stick known only by name, never Main before
        rec["sticks"]["DDDD-4444"] = {"name": "Lexar", "role": "off"}
        usbroles.save(self.dir, rec)
        usbroles.set_by_id(self.dir, "DDDD-4444", "main")
        self.assertEqual(usbroles.tag(self.dir, "DDDD-4444"), "Lexar#DDDD-444")

    def baselines(self, grids, written):
        for name, data in (("grid-edits.json", grids), ("dj-written.json", written)):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(data if isinstance(data, str) else json.dumps(data))
        return [open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")]

    def files(self):
        return [open(os.path.join(self.dir, n), "rb").read() for n in ("grid-edits.json", "dj-written.json")]

    def test_another_sticks_baselines_under_its_last_mount_name_stay_its_own(self):
        import dj  # (his "Lexar", tagged Lexar, last mounted as DJ before tags: its baselines still under "DJ")
        rec = usbroles.load(self.dir)
        lexar = rec["sticks"]["AAAA-1111"]
        lexar.update({"tag": "Lexar", "name": "DJ", "role": "keep"})
        lexar.pop("rebased", None)
        rec["sticks"]["CCCC-3333"] = {"name": "DJ", "role": "main", "tag": "Backup"}  # (another made Main as "DJ")
        usbroles.save(self.dir, rec)
        before = self.baselines({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10],
                                                                          "engine@DJ": [128, 11]}}},
                                {"rekordbox-usb@DJ": {"a.mp3": "Techno"}})
        for order in (("CCCC-3333", "AAAA-1111"), ("AAAA-1111", "CCCC-3333")):  # (whichever runs first)
            rec = usbroles.load(self.dir)
            for uid in order:
                rec["sticks"][uid].pop("rebased", None)
            usbroles.save(self.dir, rec)
            for uid in order + order:
                dj.rebase(self.dir, uid, "DJ", {"CCCC-3333": "Backup", "AAAA-1111": "Lexar"}[uid])
                self.assertEqual(self.files(), before, order)  # (never moved to "Backup": they may be the Lexar's)
            rec = usbroles.load(self.dir)  # (both still unsure whose "DJ" is: each keeps it reserved)
            self.assertFalse(any(rec["sticks"][u].get("rebased") for u in order), order)

    def test_a_name_no_other_stick_holds_still_moves_to_the_tag(self):
        import dj  # (his "Lexar" last mounted as DJ; Backup's own last name was "Spare": "DJ" is the Lexar's alone)
        rec = usbroles.load(self.dir)
        lexar = rec["sticks"]["AAAA-1111"]
        lexar.update({"tag": "Lexar", "name": "DJ", "role": "keep"})
        lexar.pop("rebased", None)
        rec["sticks"]["CCCC-3333"] = {"name": "Spare", "role": "main", "tag": "Backup"}
        usbroles.save(self.dir, rec)
        self.baselines({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10], "engine@DJ": [128, 11]}}},
                       {"rekordbox-usb@DJ": {"a.mp3": "Techno"}})
        dj.rebase(self.dir, "AAAA-1111", "DJ", "Lexar")
        got = json.load(open(os.path.join(self.dir, "grid-edits.json")))["a.mp3"]["done"]
        self.assertEqual(got, {"usb@Lexar": [128, 10], "engine@Lexar": [128, 11]})
        self.assertEqual(json.load(open(os.path.join(self.dir, "dj-written.json"))),
                         {"rekordbox-usb@Lexar": {"a.mp3": "Techno"}})
        self.assertTrue(usbroles.load(self.dir)["sticks"]["AAAA-1111"].get("rebased"))

    def test_a_baseline_file_that_cant_be_read_is_moved_on_a_later_run(self):
        import dj  # (Main "Lexar" renamed DJ before tags: a first run that can't read a file doesn't settle it)
        grids = {"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10]}}}
        written = {"rekordbox-usb@DJ": {"a.mp3": "Techno"}}
        self.unplug("Lexar")
        dj_stick = self.plug("DJ", "AAAA-1111")
        for bad in ("grids", "written"):
            rec = usbroles.load(self.dir)
            rec["sticks"]["AAAA-1111"].pop("rebased", None)
            usbroles.save(self.dir, rec)
            self.baselines("{half a file" if bad == "grids" else grids, "{half a file" if bad == "written" else written)
            self.assertEqual(dj.label(self.dir, dj_stick), "Lexar")
            self.assertFalse(usbroles.load(self.dir)["sticks"]["AAAA-1111"].get("rebased"), bad)
            self.baselines(grids, written)  # (read fine next time)
            dj.label(self.dir, dj_stick)
            self.assertEqual(json.load(open(os.path.join(self.dir, "grid-edits.json")))["a.mp3"]["done"],
                             {"usb@Lexar": [128, 10]}, bad)
            self.assertEqual(json.load(open(os.path.join(self.dir, "dj-written.json"))),
                             {"rekordbox-usb@Lexar": {"a.mp3": "Techno"}}, bad)
            self.assertTrue(usbroles.load(self.dir)["sticks"]["AAAA-1111"].get("rebased"), bad)

    def test_a_run_whose_baselines_couldnt_move_goes_by_the_name_they_are_under(self):
        import dj, engine, gridedit  # (Main "Lexar" renamed DJ before tags: grids and genres stay found this run)
        grids = {"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10]}}}
        written = {"engine@DJ": {"a.mp3": "Techno"}}
        self.unplug("Lexar")
        dj_stick = self.plug("DJ", "AAAA-1111")
        real_replace = os.replace

        def written_fails(a, b):
            if b.endswith("dj-written.json"):
                raise OSError("disk full")
            return real_replace(a, b)
        for bad in ("grids unreadable", "written unreadable", "grids not saved", "written not saved"):
            rec = usbroles.load(self.dir)
            rec["sticks"]["AAAA-1111"].pop("rebased", None)
            usbroles.save(self.dir, rec)
            before = self.baselines("{half a file" if bad == "grids unreadable" else grids,
                                    "{half a file" if bad == "written unreadable" else written)
            jobs = []
            run = lambda cmd, input=None, **k: jobs.append(json.loads(input)) or subprocess.CompletedProcess(cmd, 0, "", "")
            with mock.patch.object(gridedit, "save", side_effect=OSError("disk full")) if bad == "grids not saved" \
                    else mock.patch.object(os, "replace", written_fails) if bad == "written not saved" \
                    else mock.patch.object(dj, "WRITTEN", "dj-written.json"):
                with mock.patch.object(engine, "genres_there", lambda stick, songs: {"a.mp3": "Deep"}), \
                        mock.patch.object(dj, "PY", os.path.join(self.dir, "no-python")):
                    there = dj.seen(self.dir, self.dir, [], dj_stick)
                with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
                    dj.grids(self.dir, self.dir, [], dj_stick, "DJ")
                    dj.cues(self.dir, self.dir, dj_stick, "DJ", rels=[])
                self.assertEqual([b if b.startswith(b"{half") else json.loads(b) for b in self.files()],
                                 [b if b.startswith(b"{half") else json.loads(b) for b in before], bad)  # (none half moved)
            self.assertEqual(list(there), ["engine@DJ"], bad)  # (compared with what it showed last: an edit is seen)
            self.assertEqual([j.get("label") for j in jobs], [None if bad == "grids unreadable" else "DJ", "Lexar"],
                             bad)  # (grids by their old name, or not on the USB this run when unknown; cues by
            self.assertFalse(usbroles.load(self.dir)["sticks"]["AAAA-1111"].get("rebased"), bad)  # the tag as ever)
        self.baselines(grids, written)  # (read and saved fine next time: under the tag from then on)
        self.assertEqual(dj.label(self.dir, dj_stick, base="genres"), {"rekordbox-usb": "Lexar", "engine": "Lexar"})
        self.assertEqual(json.load(open(os.path.join(self.dir, "dj-written.json"))), {"engine@Lexar": {"a.mp3": "Techno"}})

    def unmoved_dj(self, grids, written):
        rec = usbroles.load(self.dir)  # (Main "Lexar" renamed DJ, its baselines not moved to its tag yet)
        rec["sticks"]["AAAA-1111"].pop("rebased", None)
        usbroles.save(self.dir, rec)
        if os.path.isdir(os.path.join(self.vol, "Lexar")):
            self.unplug("Lexar")
        stick = os.path.join(self.vol, "DJ") if os.path.isdir(os.path.join(self.vol, "DJ")) else self.plug("DJ", "AAAA-1111")
        self.baselines(grids, written)
        return stick

    def grid_job(self, stick):
        import dj
        jobs = []
        run = lambda cmd, input=None, **k: jobs.append(json.loads(input)) or subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
            dj.grids(self.dir, self.dir, [], stick, "DJ")
        return jobs[0]

    def test_grids_under_two_names_wait_while_they_cant_move(self):
        import dj, gridedit  # (one song's grid baseline under the tag, another's under the old name)
        stick = self.unmoved_dj({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@Lexar": [128, 10]}},
                                 "b.mp3": {"bpm": 126, "ms": 12, "done": {"usb@DJ": [126, 12]}}}, "{half a file")
        job = self.grid_job(stick)
        self.assertEqual((job["usb"], job.get("label")), ("", None))  # (never one name for both: b's would be missed)
        self.assertIn("GRID PROBLEM", self.log())
        # (genres split the same way: each library by its own)
        stick = self.unmoved_dj({}, {"engine@Lexar": {"a.mp3": "Techno"}, "rekordbox-usb@DJ": {"a.mp3": "House"}})
        with mock.patch.object(gridedit, "_lock", side_effect=OSError("read-only")):
            self.assertEqual(sorted(self.genre_keys(stick)), ["engine@Lexar", "rekordbox-usb@DJ"])

    def test_only_a_whole_name_counts_as_the_tag(self):
        import gridedit  # (a stick once named "Other@Lexar" is not this Lexar)
        stick = self.unmoved_dj({}, {"engine@Other@Lexar": {"a.mp3": "House"}, "engine@DJ": {"a.mp3": "Techno"}})
        with mock.patch.object(gridedit, "_lock", side_effect=OSError("read-only")):
            self.assertEqual(sorted(self.genre_keys(stick)), ["engine@DJ", "rekordbox-usb@Lexar"])

    def genre_keys(self, stick):
        import dj, engine
        with mock.patch.object(engine, "genres_there", lambda s, songs: {"a.mp3": "Deep"}), \
                mock.patch.object(dj, "PY", sys.executable), mock.patch.object(
                    dj.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"a.mp3": "Deep"}', "")):
            return [k for k in dj.seen(self.dir, self.dir, [], stick) if "@" in k]

    def test_a_stick_swapped_while_genres_are_read_gives_none_of_its_genres(self):
        import dj, engine  # (Main pulled and another stick put in at the same place during the Mac's long read)
        def mac_read(cmd, **k):
            if cmd[1].endswith("rekordbox.py"):
                self.unplug("Lexar")
                self.plug("Lexar", "EEEE-5555")
            return subprocess.CompletedProcess(cmd, 0, '{"a.mp3": "Deep"}', "")
        with mock.patch.object(engine, "genres_there", lambda s, songs: {"a.mp3": "Deep"}), \
                mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", mac_read):
            there = dj.seen(self.dir, self.dir, [], self.main)
        self.assertEqual(list(there), ["rekordbox"])  # (never the other stick's under Main's name)

    def grid_label(self, stick):
        import dj
        jobs = []
        run = lambda cmd, input=None, **k: jobs.append(json.loads(input)) or subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
            dj.grids(self.dir, self.dir, [], stick, "DJ")
        return jobs[0]["label"]

    def test_grids_already_under_the_tag_are_found_while_the_genres_cant_be_read(self):
        stick = self.unmoved_dj({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@Lexar": [128, 10]}}}, "{half a file")
        self.assertEqual(self.grid_label(stick), "Lexar")  # (its grid baseline is there: never taken for none)
        stick = self.unmoved_dj({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10]}}}, "{half a file")
        self.assertEqual(self.grid_label(stick), "DJ")

    def test_one_snapshot_keeps_both_usb_libraries_under_one_name(self):
        import dj, engine  # (a move that fails, then works a moment later, never splits one reading in two)
        names = iter([{"rekordbox-usb": "DJ", "engine": "DJ"}, {"rekordbox-usb": "Lexar", "engine": "Lexar"}])
        out = lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, json.dumps({"a.mp3": "Deep"}), "")
        with mock.patch.object(dj, "label", lambda *a, **k: next(names)), \
                mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", out), \
                mock.patch.object(engine, "genres_there", lambda stick, songs: {"a.mp3": "Deep"}):
            there = dj.seen(self.dir, self.dir, [], self.main)
        self.assertEqual(sorted(there), ["engine@DJ", "rekordbox", "rekordbox-usb@DJ"])

    def test_a_grid_lock_that_cant_be_taken_leaves_the_move_for_later(self):
        import dj, gridedit
        stick = self.unmoved_dj({"a.mp3": {"bpm": 128, "ms": 10, "done": {"usb@DJ": [128, 10]}}},
                                {"engine@DJ": {"a.mp3": "Techno"}})
        with mock.patch.object(gridedit, "_lock", side_effect=OSError("read-only")):
            self.assertEqual(dj.label(self.dir, stick), "Lexar")  # (cues go on by the tag)
            job = self.grid_job(stick)  # (the USB's grids wait: their writer needs that lock to note what it wrote)
        self.assertEqual((job["usb"], job.get("label")), ("", None))
        self.assertIn("GRID PROBLEM", self.log())
        self.assertFalse(usbroles.load(self.dir)["sticks"]["AAAA-1111"].get("rebased"))
        self.assertIn("usb@DJ", json.load(open(os.path.join(self.dir, "grid-edits.json")))["a.mp3"]["done"])

    def test_a_library_that_couldnt_take_the_cues_is_a_problem(self):
        import dj
        out = "PROBLEM: the USB's rekordbox couldn't take the cues: locked\ncues: 3 set\n"
        with mock.patch.object(dj, "PY", sys.executable), \
                mock.patch.object(dj.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")):
            dj.cues(self.dir, self.dir, self.main, "Lexar", rels=[])
        self.assertIn("CUES PROBLEM", self.log())
        self.assertEqual(autodecks.problems(self.log()), "the USB's rekordbox couldn't take the cues: locked")
        import cues
        self.assertTrue(any(w in "Engine on the USB couldn't take the cues: x" for w in cues.FAILS))
        src = open(os.path.join(HERE, "cues.py"), encoding="utf-8").read()
        full = re.findall(r'problems\.append\(f"(Serato\'s cues on \{rel\} couldn\'t be changed: no room in its tag)"\)', src)
        self.assertEqual(len(full), 2)  # (both Serato writers: a tag with no room is a write that didn't happen)
        self.assertTrue(all(any(w in line for w in cues.FAILS) for line in full))

    def test_a_kept_run_never_touches_mains_waiting_counts(self):
        import waiting
        waiting.begin(self.dir, "Lexar")
        waiting.put(self.dir, "cues", 4)
        with mock.patch.dict(os.environ, {"CRATE_USB_ROLE": "keep"}):
            waiting.put(self.dir, "cues", 0)
        self.assertEqual(waiting.load(self.dir)["parts"]["cues"], 4)

    def test_mains_changes_wait_when_it_was_swapped_mid_run(self):
        import dj
        autodecks.mark(self.dir)
        pins = []

        def convert(*a, **k):  # (the songs take a while: Main out, the kept one in under its name)
            pins.append(os.environ.get(usbroles.PIN))
            self.swap()
        quiet = dict(follow=None, better=None, analyse=None, grids=None, settle=None, grid_check=None, smart_due=False,
                     cues=None, rekordbox=False, playlists=[], rekordbox_usb=None, library=[])
        sticks = []  # (the USB each step after the swap was handed: none, so nothing is filed or read on it)
        with mock.patch.multiple(dj, convert=convert, **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()},
                                 place=lambda dir, songs, stick, *a, **k: sticks.append(stick),
                                 seen=lambda dir, src, songs, stick: sticks.append(stick) or {}), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: True), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch("engine.write", lambda *a: ""), mock.patch("serato.write", lambda *a: ""):
            dj.once(self.dir, self.dir, self.vol, usb="Lexar", keep=False)
        self.assertEqual(pins, ["AAAA-1111"])
        self.assertEqual(set(sticks), {""})
        self.assertNotIn(usbroles.PIN, os.environ)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)  # (still waiting for Main)
        self.assertFalse(autodecks.mac_due(self.dir))  # (the Mac's own libraries had them)


class HealthOnce(Folders):
    def setUp(self):
        super().setUp()
        self.choose("Lexar")
        self.plug("Lexar", "AAAA-1111")
        usbroles.migrate(self.dir)
        usbroles.set_role(self.dir, self.plug("Lexar 1", "BBBB-2222"), "keep")

    def test_only_mains_run_starts_the_health_check(self):
        import dj
        started = []
        quiet = dict(follow=None, better=None, analyse=None, convert=None, fetched_names=None, place=None, grids=None,
                     settle=None, grid_check=None,
                     smart_due=False, cues=None, rekordbox=False, playlists=[], rekordbox_usb=None, library=[],
                     seen={})
        with mock.patch.multiple(dj, **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()}), \
                mock.patch.object(dj, "__file__", os.path.join(self.dir, "dj.py")), \
                mock.patch.object(dj, "PY", sys.executable), \
                mock.patch.object(dj.subprocess, "Popen", lambda cmd, **k: started.append(os.path.basename(cmd[1]))), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: True), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch("engine.write", lambda *a: ""), mock.patch("serato.write", lambda *a: ""), \
                mock.patch.dict(os.environ, {"CRATE_NO_HEALTH": ""}):
            dj.once(self.dir, self.dir, self.vol, usb="Lexar 1", keep=True)
            self.assertNotIn("health.py", started)
            dj.once(self.dir, self.dir, self.vol, usb="Lexar", keep=False)
        self.assertEqual(started.count("health.py"), 1)


class EnginePress(HealthOnce):
    """Your press for a USB whose Syncs when plugged in is off, while Engine DJ is open on this Mac: its Engine
    library is left alone, so the press is kept (autodecks.hold) and Main's changes wait, until a run writes it:
    the first one once Engine DJ is closed. Never a run of its own over and over."""

    def once(self, usb, keep, engine_open, press=None):
        import dj
        wrote = []
        quiet = dict(follow=None, better=None, analyse=None, convert=None, fetched_names=None, place=None, grids=None,
                     settle=None, grid_check=None, smart_due=False, cues=None, rekordbox=False, playlists=[],
                     rekordbox_usb=None, library=[], seen={})
        env = {"CRATE_NO_HEALTH": "1", usbroles.PRESS: press} if press else {"CRATE_NO_HEALTH": "1"}
        with mock.patch.multiple(dj, **{k: (lambda *a, v=v, **k: v) for k, v in quiet.items()}), \
                mock.patch.multiple(dj.usb_ask, ready=lambda *a: True), \
                mock.patch.multiple(dj.fold, move=lambda *a: ""), \
                mock.patch.multiple(dj.usb_tidy, tidy=lambda *a: (), say=lambda *a: ""), \
                mock.patch.multiple(dj.friend, prune=lambda *a: None), \
                mock.patch.multiple(dj.removed, follow=lambda *a: None, off_usb=lambda *a: set(), kept=lambda *a: []), \
                mock.patch.multiple(dj.recognise, key=lambda *a: ""), \
                mock.patch("usbsongs.running", lambda app: engine_open), \
                mock.patch("engine.write", lambda usb, *a: wrote.append(os.path.basename(usb)) or
                           (engine.OPEN if engine_open else "")), \
                mock.patch("serato.write", lambda *a: ""), mock.patch.dict(os.environ, env):
            if not press:
                os.environ.pop(usbroles.PRESS, None)  # (a run no one pressed)
            dj.once(self.dir, self.dir, self.vol, usb=usb, keep=keep)
        return wrote

    def test_mains_press_waits_for_engine_dj_to_close_then_goes_once(self):
        usbroles.set_auto(self.dir, "AAAA-1111", False)
        autodecks.mark(self.dir)
        self.assertEqual(self.once("Lexar", False, engine_open=True, press="1"), ["Lexar"])  # (Send to decks)
        self.assertIn("AAAA-1111", autodecks.held(self.dir))
        self.assertEqual(autodecks.load(self.dir)["n"], 1)  # (not sent: Engine's library on it wasn't written)
        st = autodecks.status(self.dir, True, "Lexar", auto=False)
        self.assertEqual(st["say"], "1 change waits for Engine DJ to close")
        self.assertEqual(self.once("Lexar", False, engine_open=True), [])  # (an edit's run meanwhile: left alone)
        self.assertIn("AAAA-1111", autodecks.held(self.dir))
        self.assertEqual(self.once("Lexar", False, engine_open=False), ["Lexar"])  # (Engine DJ closed: your press)
        self.assertEqual(autodecks.held(self.dir), {})
        self.assertEqual(autodecks.load(self.dir)["n"], 0)
        self.assertEqual(autodecks.status(self.dir, True, "Lexar", auto=False)["say"], "Up to date")
        autodecks.mark(self.dir)
        self.assertEqual(self.once("Lexar", False, engine_open=False), [])  # (spent: never a run of its own again)
        self.assertEqual(autodecks.load(self.dir)["n"], 1)

    def test_a_kept_usbs_press_waits_for_engine_dj_to_close(self):
        usbroles.set_auto(self.dir, "BBBB-2222", False)
        self.assertEqual(self.once("Lexar 1", True, engine_open=True, press="BBBB-2222"), ["Lexar 1"])
        self.assertEqual(set(autodecks.held(self.dir)), {"BBBB-2222"})
        self.assertEqual(self.once("Lexar 1", True, engine_open=True), [])
        self.assertEqual(self.once("Lexar 1", True, engine_open=False), ["Lexar 1"])
        self.assertEqual(autodecks.held(self.dir), {})
        self.assertEqual(self.once("Lexar 1", True, engine_open=False), [])

    def test_a_usb_that_syncs_by_itself_is_never_held(self):
        autodecks.mark(self.dir)
        self.assertEqual(self.once("Lexar", False, engine_open=True, press="1"), ["Lexar"])
        self.assertEqual(autodecks.held(self.dir), {})  # (the run when Engine DJ closes writes it anyway)
        self.assertEqual(autodecks.load(self.dir)["n"], 0)  # (as before: Main's changes went)

    def test_the_app_runs_once_at_start_while_a_press_waits_and_engine_dj_is_closed(self):
        import app
        autodecks.hold(self.dir, "AAAA-1111")
        runs, apps = [], iter([set()])

        class Stop(Exception):
            pass

        def now():
            try:
                return next(apps)
            except StopIteration:
                raise Stop
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "apps_open", lambda: set()), \
                mock.patch.object(app.usbedit, "flush", lambda *a: None), \
                mock.patch.object(app, "dj_run", lambda w=0, press=False: runs.append(press)), \
                mock.patch.object(app.time, "sleep", lambda s: now()):
            with self.assertRaises(Stop):
                app.rekordbox_closes()
        self.assertEqual(runs, [False])  # (one run: dj.py writes the held USB as your press)
        autodecks.hold(self.dir, "AAAA-1111", on=False)
        runs.clear()
        apps = iter([])
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "apps_open", lambda: set()), \
                mock.patch.object(app.usbedit, "flush", lambda *a: None), \
                mock.patch.object(app, "dj_run", lambda w=0, press=False: runs.append(press)), \
                mock.patch.object(app.time, "sleep", lambda s: now()):
            with self.assertRaises(Stop):
                app.rekordbox_closes()
        self.assertEqual(runs, [])  # (nothing held: no run)

    test_only_mains_run_starts_the_health_check = None


class SentPin(HealthOnce):
    def test_the_stick_usb_sh_started_on_is_the_one_written(self):
        import dj
        got = []
        other = self.plug("Spare", "CCCC-3333")
        usbroles.set_role(self.dir, other, "keep")
        self.unplug("Lexar 1")
        self.unplug("Spare")
        self.plug("Lexar 1", "CCCC-3333")  # (another kept stick, now under the name usb.sh started on)
        with mock.patch.object(dj, "_once", lambda *a: got.append((a[5], os.environ.get(usbroles.PIN)))), \
                mock.patch.dict(os.environ, {usbroles.PIN: "BBBB-2222", usbroles.PIN_ROLE: "keep"}):
            dj.once(self.dir, self.dir, self.vol, usb="Lexar 1", keep=True)
        self.assertEqual(got, [("", "BBBB-2222")])
        self.assertIn("changed since this run started", self.log())

    test_only_mains_run_starts_the_health_check = None


class EachTargetsFailure(Folders):
    def keep(self, *ids, role="keep"):
        rec = usbroles.load(self.dir)
        for i in ids:
            rec["sticks"].setdefault(i, {"name": "Lexar 1"})["role"] = role
        usbroles.save(self.dir, rec)

    def test_a_failure_is_cleared_by_its_own_targets_good_run(self):
        self.keep("BBBB-2222")
        autodecks.mark(self.dir)
        autodecks.result(self.dir, None, ok=False, why="locked", who="BBBB-2222")  # (a kept stick, Main away)
        self.assertIn("locked", autodecks.status(self.dir, False)["fail"])
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True)  # (Main's good run: not the kept one's)
        self.assertIn("locked", autodecks.status(self.dir, True)["fail"])
        autodecks.result(self.dir, None, ok=False, who="BBBB-2222")  # (the kept stick again: it went)
        self.assertEqual(autodecks.status(self.dir, True)["fail"], "")
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True, why="full")  # (Main's own)
        autodecks.result(self.dir, None, ok=False, who="BBBB-2222")
        self.assertIn("full", autodecks.status(self.dir, True)["fail"])

    def test_a_kept_sticks_failure_goes_once_it_isnt_kept_any_more(self):
        self.keep("BBBB-2222")
        autodecks.result(self.dir, None, ok=False, why="locked", who="BBBB-2222")
        self.assertIn("locked", autodecks.status(self.dir, True)["fail"])
        for role in ("off", "main"):  # switched off, or made Main: its own good run never comes
            self.keep("BBBB-2222", role=role)
            self.assertEqual(autodecks.status(self.dir, True)["fail"], "")
        rec = usbroles.load(self.dir)
        del rec["sticks"]["BBBB-2222"]  # forgotten
        usbroles.save(self.dir, rec)
        self.assertEqual(autodecks.status(self.dir, True)["fail"], "")
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True, why="full")  # (Main's own stays)
        self.assertIn("full", autodecks.status(self.dir, True)["fail"])
        with open(os.path.join(self.dir, usbroles.FILE), "w") as f:
            f.write("{not json")  # (the roles can't be read: nothing hidden)
        autodecks.result(self.dir, None, ok=False, why="locked again", who="BBBB-2222")
        self.assertIn("locked again", autodecks.status(self.dir, True)["fail"])

    def test_songs_not_on_main_yet_wait_for_it_even_with_no_edit(self):
        self.assertEqual(autodecks.status(self.dir, False, "Lexar", new_songs=True)["say"],
                         "New songs wait for Lexar")
        self.assertEqual(autodecks.status(self.dir, False, "Lexar", new_songs=3)["say"],
                         "3 new songs wait for Lexar")
        self.assertEqual(autodecks.status(self.dir, False, "Lexar", new_songs=1)["say"], "1 new song waits for Lexar")
        self.assertEqual(autodecks.status(self.dir, False, "", new_songs=2)["say"], "2 new songs wait for your USB")
        autodecks.mark(self.dir)
        self.assertEqual(autodecks.status(self.dir, False, "Lexar", new_songs=True)["say"],
                         "1 change and new songs wait for Lexar")
        self.assertEqual(autodecks.status(self.dir, False, "Lexar")["say"], "1 change waits for Lexar")
        src = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        self.assertIn('new_songs=bool(usb) and newer("safety-ok.tsv", ".usb-done")', src)

    def test_a_file_that_couldnt_be_moved_on_the_usb_is_a_failure(self):
        line = 'USB "Lexar": 1 song moved or renamed to match the Mac; PROBLEM: 2 files couldn\'t be moved (is the USB locked or full?)'
        self.assertEqual(autodecks.problems(line), "2 files couldn't be moved (is the USB locked or full?)")
        self.assertEqual(autodecks.problems('USB "Lexar": PROBLEM: no room for the "All songs" copies (9 MB more needed)'),
                         'no room for the "All songs" copies (9 MB more needed)')
        self.assertEqual(autodecks.problems('USB "Lexar": 3 songs moved or renamed to match the Mac'), "")
        autodecks.mark(self.dir)
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=True, why=autodecks.problems(line))
        self.assertEqual(autodecks.load(self.dir)["n"], 1)  # (not acked)


class MacOnStart(Folders):
    def test_the_macs_own_update_resumes_after_a_restart(self):
        autodecks.mark(self.dir)
        self.assertTrue(autodecks.mac_due(self.dir))  # (the page restarted in the minute before its run)
        autodecks.result(self.dir, None, ok=False)  # (a kept stick's run: not the Mac's)
        self.assertTrue(autodecks.mac_due(self.dir))
        autodecks.result(self.dir, autodecks.gen(self.dir), ok=False)  # (Main away: the Mac's libraries had it)
        self.assertTrue(autodecks.load(self.dir)["n"])
        self.assertFalse(autodecks.mac_due(self.dir))
        src = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
        self.assertIn("usbroles.main_in(DIR) or autodecks.mac_due(DIR):", src)


class AskEachStick(AppMainOnly):
    def test_choosing_a_role_is_not_the_go_ahead(self):
        import usb_ask
        with open(os.path.join(self.kept, "theirs.mp3"), "wb") as f:
            f.write(b"x")
        with mock.patch.object(self.app.subprocess, "Popen"):
            self.assertIsNone(self.app.usb_role({"id": "BBBB-2222", "role": "keep"}))
        self.assertEqual(usb_ask.state(self.dir, self.kept), "ask")
        with mock.patch.object(self.app, "OUT", self.dir):
            asking = self.app.usb_asking()
        self.assertEqual((asking["id"], asking["state"]), ("BBBB-2222", "ask"))
        with mock.patch.object(self.app.subprocess, "Popen"):
            self.assertIsNone(self.app.usb_answer(True, "BBBB-2222"))
        self.assertEqual(usb_ask.state(self.dir, self.kept), "ok")
        self.assertEqual(self.app.usb_answer(True, "EEEE-5555"), "That drive isn't plugged in.")
        page = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        self.assertIn("post('/api/dj/usb-ok', { yes, id: u && u.id })", page)

    def test_a_stick_never_asked_comes_before_one_paused(self):
        import usb_ask
        for p in (self.main, self.kept):
            with open(os.path.join(p, "theirs.mp3"), "wb") as f:
                f.write(b"x")
        usb_ask.answer(self.dir, self.main, False)  # (Main: Not now)
        self.assertEqual(self.app.asked()[:1] + self.app.asked()[2:], ("BBBB-2222", "ask"))
        usb_ask.answer(self.dir, self.kept, False)
        self.assertEqual(self.app.asked()[0], "AAAA-1111")  # (both paused: Main's)

    def test_a_kept_sticks_copy_never_stands_for_mains(self):
        with open(os.path.join(self.dir, ".usb-copy"), "w") as f:
            f.write(f"{os.getpid()} copying 3 keep Lexar 1\n")
        got = self.app.usb_copy()  # (still a copy running: Send to decks and a rebuild wait for it)
        self.assertEqual((got["total"], got["usb"], got["kept"]), (3, "Lexar 1", True))
        with open(os.path.join(self.dir, ".usb-copy"), "w") as f:
            f.write(f"{os.getpid()} copying 3")
        self.assertNotIn("kept", self.app.usb_copy())
        self.assertEqual(self.app.usb_copy()["total"], 3)
        self.assertIn("cp.usb) || s.usb", open(os.path.join(HERE, "index.html"), encoding="utf-8").read())
        sh = open(os.path.join(HERE, "usb.sh"), encoding="utf-8").read()
        self.assertIn('[ -z "$KEEP" ] && touch "$DIR/.usb-done"', sh)
        self.assertIn('[ -z "$KEEP" ] && rm -f "$DIR/.usb-mid"', sh)
        self.assertIn('echo "$$ copying $NEW${KEEP:+ keep $NAME}"', sh)
        kept = re.search(r'USB \\"\$NAME\\" \(kept up to date\): \$NEW new copied.*', sh).group(0)
        line = time.strftime("%Y-%m-%d %H:%M") + "  " + kept.replace('\\"$NAME\\"', '"Lexar 1"').split(" >>")[0] \
            .replace("$NEW", "2").replace("$TOTAL", "9").rstrip('"')
        failed = time.strftime("%Y-%m-%d %H:%M") + '  COPY FAILED to "Lexar": the USB is full.'
        self.assertFalse(self.app.usb_result([failed, line])["ok"])  # (Main's failure stays shown)
        self.assertIn('&& same && "$PY" "$DIR/usb_mp3.py" start', sh)
        self.assertIn('same\n  python3 "$DIR/usbsafe.py" clean', sh)

    def test_a_kept_sticks_eject_never_says_main_is_safe_to_unplug(self):
        now = time.strftime("%Y-%m-%d %H:%M")
        main = now + '  copied to "Lexar" (0 new, 9 on it)'
        sh = open(os.path.join(HERE, "usb.sh"), encoding="utf-8").read()
        self.assertIn('echo "USB \\"$NAME\\" (kept up to date): ejected" || echo "ejected \\"$NAME\\""', sh)
        kept = now + '  USB "Lexar 1" (kept up to date): ejected'
        self.assertNotIn("Ejected", self.app.usb_result([main, now + '  USB "Lexar 1" (kept up to date): 2 new copied, 9 on it',
                                                         kept])["text"])
        self.assertNotIn("Ejected", self.app.usb_result([main, now + '  ejected "Lexar 1"'])["text"])  # (another's)
        self.assertIn("Ejected: safe to unplug.", self.app.usb_result([main, kept, now + '  ejected "Lexar"'])["text"])

    def test_each_kept_run_never_reads_the_lists_pipe(self):
        sh = open(os.path.join(HERE, "usb.sh"), encoding="utf-8").read()
        loop = sh[sh.index('usbroles.py" kept "$DIR"'):sh.index("done", sh.index('usbroles.py" kept "$DIR"'))]
        self.assertIn('CRATE_USB_KEEP=1 /bin/zsh "$0" </dev/null', loop)

    def test_a_retry_is_the_whole_run_so_a_kept_stick_waiting_gets_its_turn(self):
        sh = open(os.path.join(HERE, "usb.sh"), encoding="utf-8").read()
        at = sh.index('>"$DIR/.usb-retry"')
        start = sh[sh.rindex("OTHER=", 0, at):at]
        self.assertIn('[ "$OTHER" != "$PPID" ]', start)  # (Main's retry, still running this kept stick: its own)
        cmd = re.search(r"python3 -c '([^']*)'", start).group(1)
        seen = os.path.join(self.dir, "env.txt")
        script = os.path.join(self.dir, "fake.sh")
        with open(script, "w") as f:
            f.write(f'#!/bin/zsh\nenv > "{seen}"\n')
        os.chmod(script, 0o755)
        env = dict(os.environ, CRATE_USB="Lexar 1", CRATE_USB_KEEP="1", CRATE_USB_MAIN="1", CRATE_USB_ID="B",
                   CRATE_USB_ROLE="keep")
        subprocess.run([sys.executable, "-c", cmd, "0", script], env=env, capture_output=True, check=True)
        for _ in range(100):
            if os.path.exists(seen) and "PATH=" in open(seen).read():
                break
            time.sleep(0.05)
        got = open(seen).read()
        for k in ("CRATE_USB=", "CRATE_USB_KEEP=", "CRATE_USB_MAIN=", "CRATE_USB_ID=", "CRATE_USB_ROLE="):
            self.assertNotIn("\n" + k, "\n" + got)

    def test_a_rebuild_cut_short_after_its_erase_can_be_pressed_again(self):
        import rebuild
        self.unplug("Lexar")
        back = self.plug("Lexar 1 1", "NEW-ID")  # (erased: a new id the roles don't know, under another name)
        with mock.patch.object(rebuild, "going", lambda d: {"shown": "Lexar", "mounts": ["Lexar 1 1"]}):
            self.assertEqual(self.app.usb_plugged(), "")
            self.assertEqual(self.app.rebuild_cut(), back)
        with mock.patch.object(rebuild, "going", lambda d: None):
            self.assertEqual(self.app.rebuild_cut(), "")


class EveryPass(Folders):
    def test_a_run_asked_for_meanwhile_goes_to_main_and_every_kept_stick(self):
        import dj
        calls = []

        def once(dir, src, volumes, usb=None, keep=None):
            calls.append((usb, keep))
            pins.append(os.environ.get(dj.usbroles.PIN))
            if len(calls) == 1:  # (the page asks for a run while usb.sh's one for a kept stick goes)
                open(os.path.join(dir, ".dj-again"), "w").close()
        pins = []
        with mock.patch.dict(os.environ, {"CRATE_USB": "Lexar 1", "CRATE_USB_KEEP": "1",
                                          dj.usbroles.PIN: "KEPT-ID", dj.usbroles.PIN_ROLE: "keep"}), \
                mock.patch.object(dj, "once", once), \
                mock.patch.object(dj.usbroles, "main_name", lambda *a: "Lexar"), \
                mock.patch.object(dj.usbroles, "kept", lambda *a: [("Lexar 1", "/x")]), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None):
            dj.run(self.dir, self.dir, self.vol)
        self.assertEqual(calls, [(None, None), ("Lexar", False), ("Lexar 1", True)])
        self.assertEqual(pins, ["KEPT-ID", None, None])  # (the pass for all: never under the first stick's pin)

    def test_the_pass_for_all_reaches_main_after_a_kept_sticks_run(self):
        import dj
        main, kept = os.path.join(self.vol, "Lexar"), os.path.join(self.vol, "Lexar 1")
        for d in (main, kept):
            os.makedirs(d, exist_ok=True)
        ids = {main: "MAIN-ID", kept: "KEPT-ID"}
        went = []
        with mock.patch.dict(os.environ, {dj.usbroles.PIN: "KEPT-ID", dj.usbroles.PIN_ROLE: "keep"}), \
                mock.patch.object(dj.usbroles, "which", lambda d, p, v=None: (ids.get(p, ""), "")), \
                mock.patch.object(dj, "_once", lambda d, s, v, usb, keep, stick: went.append((usb, stick))):
            with dj.usbroles.pin("", ""):
                dj.once(self.dir, self.dir, self.vol, usb="Lexar", keep=False)
            dj.once(self.dir, self.dir, self.vol, usb="Lexar", keep=False)  # (as before the fix: still pinned)
        self.assertEqual(went, [("Lexar", main), ("Lexar", "")])  # (Main reached; under the old pin, left alone)


    def test_a_kept_sticks_run_never_counts_tempos_of_its_own(self):
        import dj
        songs = [{"rel": "a.mp3", "bpm": 0, "own_grid": None}]
        with mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run") as run:
            dj.settle(self.dir, self.dir, songs, os.path.join(self.vol, "Lexar 1"), follow=True)
        run.assert_not_called()
        self.assertIn("bpm_from", songs[0])


class FollowCues(unittest.TestCase):
    """A kept stick's cue run (cues.py follow) keeps its own marks under its id, and leaves Undo to Main's."""

    def test_its_serato_copies_are_noted_under_its_id(self):
        import cues
        with mock.patch.object(cues, "LABEL", "Lexar#abcd1234"):
            self.assertEqual(cues.serato_name("/Volumes/Lexar"), "serato@Lexar#abcd1234")
        self.assertEqual(cues.serato_name("/Volumes/Lexar/"), "serato@Lexar")
        src = open(os.path.join(HERE, "cues.py"), encoding="utf-8").read()
        self.assertIn("    name = serato_name(usb)\n", src)
        self.assertIn("    here = (serato_name(usb)\n", src)

    def test_a_kept_sticks_newer_cue_never_sets_your_edit_aside(self):
        import cues
        rel, key = "a.mp3", "hot0"
        mine, its = {"ms": 1000, "name": "Mine"}, {"ms": 9000, "name": "Stick"}
        edit = {"t": 10.0, "base": {}, "cues": {key: mine}}

        def places():
            mac = cues.Place("mac", "mac", {rel: {"cues": {}, "time": 1.0, "times": {}}}, True)
            usb = cues.Place("usbdb@Lexar 1", "usbdb", {rel: {"cues": {key: cues.project("usbdb", key, its, rel)},
                                                               "time": 1.0, "times": {key: 50.0}}}, True)
            return [mac, usb]
        for follow, kept in ((True, True), (False, False)):
            truth = {}
            with mock.patch.object(cues, "FOLLOW", follow):
                cues.pad_apply(rel, edit, places(), truth, {}, {}, [], set(), {})
            self.assertEqual(key in truth, kept, follow)
        # (a kept stick's run: your edit goes in, as merge() never takes the stick's; Main's run: the newer one wins)

    def test_undo_takes_back_only_the_macs_part_of_its_run(self):
        import cues
        hist = [{"place": "mac", "rel": "a", "key": "k"}, {"place": "usbdb@Lexar#abcd1234", "rel": "a", "key": "k"}]
        with mock.patch.object(cues, "FOLLOW", True):
            self.assertEqual(cues.undoable(hist), hist[:1])
        self.assertEqual(cues.undoable(hist), hist)
        # (every run written to cues-history.json, the redo's own too, records only what undoable() keeps: each
        # "changes": hist is just after a hist = undoable(...), with no other hist = between them)
        import re
        src = open(os.path.join(HERE, "cues.py"), encoding="utf-8").read()
        runs = [m.start() for m in re.finditer(r'"changes": hist\b', src)]
        self.assertEqual(len(runs), 2)
        for at in runs:
            last = list(re.finditer(r"\n\s*hist = ", src[:at]))[-1]
            self.assertTrue(src[last.end():].startswith("undoable(hist"), src[last.start():at][:120])


if __name__ == "__main__":
    unittest.main()
