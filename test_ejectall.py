"""Eject all USBs (ejectall.py): every USB stick or removable drive plugged in is ejected, never the Mac's own disk,
a disk image or a network volume; never while The Crate is copying or writing one; never from under rekordbox. All
in temp folders (VOLUMES, CRATE_UUIDS): the disk tool, lsof, pgrep and osascript are stand-ins (ejectall._run), so
no real disk is ever asked or ejected."""
import fcntl, os, threading, time, unittest
from unittest import mock

import ejectall
from test_autodecks import Folders

STICK = {"Internal": False, "BusProtocol": "USB", "Ejectable": True, "Removable": True}


class Fake:
    """The commands ejectall runs, answered from a pretend Mac: which volumes are what (info), who has files open
    on each (open), whether rekordbox runs and whether it quits when asked."""

    def __init__(self, test):
        self.t, self.info, self.open, self.ejected, self.calls = test, {}, {}, [], []
        self.rb, self.rb_quits, self.refuse = False, True, set()

    def __call__(self, cmd, timeout=60):
        self.calls.append(cmd)
        if cmd[0] == ejectall.TOOL and cmd[1] == "info":
            d = self.info.get(os.path.basename(cmd[-1]))
            return (0, ejectall.plistlib.dumps(d)) if d is not None else (1, b"")
        if cmd[0] == ejectall.TOOL and cmd[1] == "eject":
            path = cmd[-1]
            name = os.path.basename(path)
            if name in self.refuse or self.open.get(name):
                return 1, b""
            self.ejected.append(name)
            self.t.unplug(name)
            return 0, b""
        if cmd[0] == ejectall.LSOF:
            name = os.path.basename(cmd[-1])
            out = "".join(f"p{pid}\nc{app}\n" for pid, app in self.open.get(name, []))
            return 0, out.encode()
        if cmd[0] == "/usr/bin/pgrep":
            return (0 if self.rb else 1), b""
        if cmd[0] == "/usr/bin/osascript":
            if self.rb_quits:
                self.rb = False
                for k in self.open:
                    self.open[k] = [h for h in self.open[k] if not ejectall.rb_app(h[1])]
            return 0, b""
        raise AssertionError(f"ran something it shouldn't: {cmd}")


class Base(Folders):
    def setUp(self):
        super().setUp()
        self.fake = Fake(self)
        for p in (mock.patch.object(ejectall, "_run", self.fake), mock.patch.object(ejectall, "STEP", 0.02),
                  mock.patch.object(ejectall, "SETTLE", 0.1), mock.patch.object(ejectall, "QUIT_WAIT", 1),
                  mock.patch.object(ejectall, "LONGEST", 5),
                  mock.patch.object(ejectall.os, "sync")):
            p.start()
            self.addCleanup(p.stop)

    def stick(self, name, uid, **info):
        p = self.plug(name, uid)
        self.fake.info[name] = {**STICK, **info}
        return p

    def usblog(self):
        try:
            with open(os.path.join(self.dir, "usb.log")) as f:
                return f.read()
        except OSError:
            return ""

    def run_it(self, quit_rb=False):
        self.assertEqual(ejectall.run(self.dir, quit_rb), 0)
        return ejectall.load(self.dir)


class WhichVolumes(Base):
    def test_only_usb_sticks_and_removable_drives(self):
        self.stick("Lexar", "A")
        self.stick("Drive", "B", BusProtocol="Thunderbolt", Ejectable=True, Removable=False)  # (an external drive)
        self.plug("Data", "C")
        self.fake.info["Data"] = {"Internal": True, "BusProtocol": "Apple Fabric"}  # (the Mac's own, any name)
        self.plug("Installer", "D")
        self.fake.info["Installer"] = {"Internal": False, "BusProtocol": "Disk Image", "Ejectable": True}
        self.plug("Share", "E")  # (a network share: the disk tool knows nothing of it)
        self.plug("Root", "F")
        self.fake.info["Root"] = {"Internal": False, "MountPoint": "/", "Ejectable": True}
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Drive", "Lexar"])

    def test_ejects_every_stick_and_logs_each(self):
        self.stick("Lexar", "A")
        self.stick("Spare", "B")
        s = self.run_it()
        self.assertEqual(sorted(self.fake.ejected), ["Lexar", "Spare"])
        self.assertEqual(s["phase"], "done")
        self.assertEqual([r["said"] for r in s["sticks"]],
                         ['"Lexar" ejected: safe to unplug', '"Spare" ejected: safe to unplug'])
        log = self.usblog()
        self.assertRegex(log, r'\d{4}-\d\d-\d\d \d\d:\d\d  ejected "Lexar"\n')
        self.assertIn('ejected "Spare"', log)
        ejectall.os.sync.assert_called()  # (writes flushed before each eject)
        self.assertFalse([c for c in self.fake.calls if c[0] == ejectall.TOOL and c[1] == "eject" and "force" in c])

    def test_two_volumes_on_one_drive(self):
        self.stick("Music", "A")
        self.stick("Photos", "B")
        real = self.fake.__call__

        def both(cmd, timeout=60):  # (ejecting one volume ejects the whole drive: the other goes too)
            got = real(cmd, timeout)
            if cmd[:2] == [ejectall.TOOL, "eject"] and os.path.basename(cmd[-1]) == "Music":
                self.unplug("Photos")
            return got
        with mock.patch.object(ejectall, "_run", both):
            s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Music"])
        self.assertEqual([r["state"] for r in s["sticks"]], ["ejected", "ejected"])
        self.assertFalse(s["again"])

    def test_kept_stick_logs_as_usb_sh_does(self):
        p = self.stick("Spare", "B")
        ejectall.usbroles.set_role(self.dir, p, "keep")
        self.run_it()
        self.assertIn('USB "Spare" (kept up to date): ejected', self.usblog())

    def test_another_app_holding_one_says_which_and_offers_try_again(self):
        self.stick("Lexar", "A")
        self.stick("Spare", "B")
        self.fake.open["Spare"] = [("4242", "Engine DJ")]
        s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Lexar"])
        row = next(r for r in s["sticks"] if r["name"] == "Spare")
        self.assertEqual((row["state"], row["said"]), ("busy", '"Spare" is in use by Engine DJ. Close it and try again.'))
        self.assertTrue(s["again"])
        self.assertIn('USB "Spare": not ejected, Engine DJ is using it', self.usblog())
        self.fake.open["Spare"] = []
        s = self.run_it()  # (Try again)
        self.assertEqual(self.fake.ejected, ["Lexar", "Spare"])
        self.assertFalse(s["again"])

    def test_status_for_the_page_then_gone(self):
        self.assertIsNone(ejectall.status(self.dir))
        self.stick("Lexar", "A")
        self.run_it()
        st = ejectall.status(self.dir)
        self.assertEqual(st["phase"], "done")
        self.assertFalse(ejectall.running(self.dir))
        s = ejectall.load(self.dir)
        s["at"] = time.time() - ejectall.SHOW - 1
        ejectall._save(self.dir, s)
        self.assertIsNone(ejectall.status(self.dir))

    def test_a_run_that_stopped_halfway_is_done(self):
        ejectall._save(self.dir, {"pid": 999999, "phase": "waiting", "at": time.time(), "sticks": []})
        st = ejectall.status(self.dir)
        self.assertEqual(st["phase"], "done")
        self.assertTrue(st["again"])


class NeverMidSync(Base):
    def test_waits_for_a_copy_then_ejects(self):
        self.stick("Lexar", "A")
        mark = os.path.join(self.dir, ".usb-copy")
        with open(mark, "w") as f:  # (a copy running: this very process stands in for usb.sh)
            f.write(f"{os.getpid()} copying 20 \n")
        done = threading.Timer(0.6, lambda: os.replace(mark, mark + ".over"))  # (usb.sh lets go of it at its end)
        done.start()
        self.addCleanup(done.cancel)
        said = []
        real = ejectall._save

        def note(dir, s):
            said.append((s.get("phase"), s.get("said"), list(self.fake.ejected)))
            real(dir, s)
        with mock.patch.object(ejectall, "_save", note):
            self.run_it()
        self.assertIn(("waiting", "Ejecting once the copy is done", []), said)
        self.assertEqual(self.fake.ejected, ["Lexar"])
        self.assertFalse([e for ph, _, e in said if ph == "waiting" and e])  # (none ejected while it waited)

    def test_what_counts_as_busy(self):
        self.assertEqual(ejectall.busy(self.dir), "")
        me = str(os.getpid())
        for name, what in ((".running", "the sync"), (".rebuilding", "the rebuild")):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(me)
            self.assertEqual(ejectall.busy(self.dir), what)
            os.replace(os.path.join(self.dir, name), os.path.join(self.dir, "x" + name))
        with open(os.path.join(self.dir, ".running"), "w") as f:
            f.write("999999")  # (left by a sync that was stopped: not running)
        self.assertEqual(ejectall.busy(self.dir), "")
        with open(os.path.join(self.dir, ".backup-songs-Lexar"), "w") as f:
            f.write(me + "\t/Volumes/Lexar")
        self.assertEqual(ejectall.busy(self.dir), "the backup")
        os.replace(os.path.join(self.dir, ".backup-songs-Lexar"), os.path.join(self.dir, "gone"))
        open(os.path.join(self.dir, ".usb-again"), "w").close()
        self.assertEqual(ejectall.busy(self.dir), "the copy")
        os.replace(os.path.join(self.dir, ".usb-again"), os.path.join(self.dir, "gone2"))
        for name, what in ejectall.LOCKS.items():
            with open(os.path.join(self.dir, name), "a") as f:
                self.assertEqual(ejectall.busy(self.dir), "")
                fcntl.flock(f, fcntl.LOCK_SH)  # (a reader counts too: a backup or a mend holds it shared)
                self.assertEqual(ejectall.busy(self.dir), what)
                fcntl.flock(f, fcntl.LOCK_UN)
        self.assertEqual(ejectall.busy(self.dir), "")

    def test_waits_for_the_decks_update(self):
        self.stick("Lexar", "A")
        f = open(os.path.join(self.dir, ".dj.lock"), "a")
        fcntl.flock(f, fcntl.LOCK_EX)
        threading.Timer(0.4, lambda: (fcntl.flock(f, fcntl.LOCK_UN), f.close())).start()
        t = time.time()
        self.run_it()
        self.assertGreaterEqual(time.time() - t, 0.4)
        self.assertEqual(self.fake.ejected, ["Lexar"])


class Rekordbox(Base):
    def setUp(self):
        super().setUp()
        self.stick("Lexar", "A")
        self.stick("Spare", "B")
        self.fake.rb = True
        self.fake.open["Lexar"] = [("777", "rekordbox")]

    def test_knows_which_it_holds(self):
        self.assertTrue(ejectall.rb_open())
        self.assertEqual(ejectall.rb_holds(ejectall.sticks()), ["Lexar"])

    def test_no_leaves_its_stick_and_says_so(self):
        s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Spare"])
        row = next(r for r in s["sticks"] if r["name"] == "Lexar")
        self.assertEqual((row["state"], row["said"]), ("left", '"Lexar" left plugged in: rekordbox is using it'))
        self.assertFalse([c for c in self.fake.calls if c[0] == "/usr/bin/osascript"])  # (never quit unasked)
        self.assertIn('USB "Lexar": not ejected, rekordbox is using it', self.usblog())

    def test_quit_and_eject(self):
        s = self.run_it(quit_rb=True)
        quit = [c for c in self.fake.calls if c[0] == "/usr/bin/osascript"]
        self.assertEqual(quit, [["/usr/bin/osascript", "-e", f'tell application id "{ejectall.RB_ID}" to quit']])
        self.assertFalse([c for c in self.fake.calls if "kill" in " ".join(c)])  # (its own Quit, never forced)
        self.assertEqual(sorted(self.fake.ejected), ["Lexar", "Spare"])
        self.assertIn("rekordbox quit", self.usblog())
        self.assertEqual(s["said"], "")

    def test_waits_after_rekordbox_quits_for_its_library_update(self):
        t = time.time()
        with mock.patch.object(ejectall, "SETTLE", 0.5):
            self.run_it(quit_rb=True)
        self.assertGreaterEqual(time.time() - t, 0.5)  # (app.rekordbox_closes writes the decks' libraries first)

    def test_rekordbox_wont_quit_ejects_nothing_it_holds(self):
        self.fake.rb_quits = False
        s = self.run_it(quit_rb=True)
        self.assertEqual(self.fake.ejected, ["Spare"])
        self.assertEqual(s["said"], "rekordbox didn't quit. It may be asking you to save.")
        row = next(r for r in s["sticks"] if r["name"] == "Lexar")
        self.assertEqual(row["state"], "left")
        self.assertIn("rekordbox didn't quit", self.usblog())


class Page(unittest.TestCase):
    def test_button_ask_and_faq(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "index.html")) as f:
            page = f.read()
        self.assertIn('id="ejectAll">Eject all USBs</button>', page)
        self.assertIn("rekordbox is open. Quit it and eject?", page)
        self.assertIn('id="ejectQuit">Quit and eject</button>', page)
        self.assertIn("'/api/eject-all'", page)
        self.assertIn("'Try again'", page)
        with open(os.path.join(here, "faq.html")) as f:
            faq = f.read()
        self.assertLess(faq.index("id: 'usb-eject'"), faq.index("id: 'usb-eject-all'"))
        self.assertIn("<b>Eject all USBs</b>", faq)

    def test_keep_open_line(self):
        import app
        wait = {"phase": "waiting", "said": "Ejecting once the copy is done"}
        self.assertEqual(app.keep_open("", None, {}, False, (), wait), "Waiting to eject your USBs · keep your Mac on")
        self.assertEqual(app.keep_open("", None, {}, False, (), {"phase": "ejecting"}), "Ejecting your USBs · keep your Mac on")
        self.assertEqual(app.keep_open("", {"done": 5, "total": 20}, {}, False, (), wait),
                         "Copying songs to your USB · 5 of 20, then ejecting your USBs · keep your Mac on")
        self.assertEqual(app.keep_open("", None, {}, False, (), {"phase": "done"}), "")


if __name__ == "__main__":
    unittest.main()
