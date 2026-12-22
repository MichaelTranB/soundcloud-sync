"""Eject all USBs (ejectall.py): every USB stick or removable drive plugged in is ejected, never the Mac's own disk,
a disk image or a network volume; never while The Crate is copying or writing one; never from under rekordbox. All
in temp folders (VOLUMES, CRATE_UUIDS): the disk tool, lsof, pgrep and osascript are stand-ins (ejectall._run), so
no real disk is ever asked or ejected."""
import fcntl, io, json, os, subprocess, sys, threading, time, unittest
from unittest import mock

import decklock
import ejectall
from test_autodecks import Folders

STICK = {"Internal": False, "BusProtocol": "USB", "Ejectable": True, "Removable": True}


class Fake:
    """The commands ejectall runs, answered from a pretend Mac: which volumes are what (info), who has files open
    on each (open), whether rekordbox runs and whether it quits when asked."""

    def __init__(self, test):
        self.t, self.info, self.open, self.ejected, self.calls = test, {}, {}, [], []
        self.rb, self.rb_quits, self.refuse, self.quit_says = False, True, set(), (0, b"")
        self.tm, self.apfs = {}, {"Containers": []}  # (Time Machine's backup disks: none)

    @staticmethod
    def answer(d):  # (None: the command fails; "timeout": it never answers, _run's 127)
        return (1, b"") if d is None else (127, b"") if d == "timeout" else (0, ejectall.plistlib.dumps(d))

    def __call__(self, cmd, timeout=60, err=False):
        self.calls.append(cmd)
        if cmd[0] == ejectall.TOOL and cmd[1] == "info":
            d = self.info.get(cmd[-1] if cmd[-1] == "/" else os.path.basename(cmd[-1]))  # ("/": the startup disk)
            return (0, ejectall.plistlib.dumps(d)) if d is not None else (1, b"")
        if cmd[0] == ejectall.TOOL and cmd[1:] == ["apfs", "list", "-plist"]:
            return self.answer(self.apfs)
        if cmd == ["/usr/bin/tmutil", "destinationinfo", "-X"]:  # (a backup drive asleep, one out of reach)
            return self.answer(self.tm)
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
            return self.quit_says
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
        self.stick("Music", "A", DeviceIdentifier="disk4s2", ParentWholeDisk="disk4")
        self.stick("Photos", "B", DeviceIdentifier="disk4s3", ParentWholeDisk="disk4")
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

    def test_safe_to_unplug_only_once_its_whole_drive_is_gone(self):
        """One eject can unmount one volume and fail on the other, still in use: neither is safe to unplug."""
        for code in (1, 0):  # (the disk tool says it failed, or that it went though its drive's other half stayed)
            with self.subTest(code=code):
                for name in os.listdir(self.vol):
                    self.unplug(name)
                self.fake.ejected = []
                self.stick("Music", "A", DeviceIdentifier="disk4s2", ParentWholeDisk="disk4")
                self.stick("Photos", "B", DeviceIdentifier="disk4s3", ParentWholeDisk="disk4")
                self.fake.open["Photos"] = [("4242", "Engine DJ")]
                real = self.fake.__call__

                def half(cmd, timeout=60, err=False):
                    if cmd[:2] == [ejectall.TOOL, "eject"] and os.path.basename(cmd[-1]) == "Music":
                        self.unplug("Music")
                        return code, b""
                    return real(cmd, timeout, err)
                with mock.patch.object(ejectall, "_run", half):
                    s = self.run_it()
                rows = {r["name"]: (r["state"], r["said"]) for r in s["sticks"]}
                self.assertEqual(rows["Music"], ("busy", '"Music" isn\'t safe to unplug yet: "Photos" on the same '
                                                 "drive is in use by Engine DJ. Close it and try again."))
                self.assertEqual(rows["Photos"][0], "busy")
                self.assertTrue(s["again"])
        self.fake.open["Photos"] = []
        s = self.run_it()  # (Try again: Music is long gone, Photos goes now)
        self.assertEqual([(r["name"], r["state"]) for r in s["sticks"]], [("Photos", "ejected")])
        self.assertFalse(s["again"])

    def test_one_that_went_first_is_safe_once_the_rest_of_its_drive_goes_after_it(self):
        self.stick("Music", "A", DeviceIdentifier="disk4s2", ParentWholeDisk="disk4")
        self.stick("Photos", "B", DeviceIdentifier="disk4s3", ParentWholeDisk="disk4")
        real, seen = self.fake.__call__, []

        def half(cmd, timeout=60, err=False):
            if cmd[:2] == [ejectall.TOOL, "eject"] and os.path.basename(cmd[-1]) == "Music":
                self.unplug("Music")  # (it went, its drive's other half stayed)
                return 0, b""
            if cmd[:2] == [ejectall.TOOL, "eject"]:
                seen.append(next(r["state"] for r in ejectall.load(self.dir)["sticks"] if r["name"] == "Music"))
            return real(cmd, timeout, err)
        with mock.patch.object(ejectall, "_run", half):
            s = self.run_it()
        self.assertEqual(seen, ["busy"])  # (never "safe to unplug" while Photos was still in)
        self.assertEqual([r["said"] for r in s["sticks"]],
                         ['"Music" ejected: safe to unplug', '"Photos" ejected: safe to unplug'])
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
        for pid in (999999, os.getpid()):  # (its pid gone, or used again by another app after a restart)
            ejectall._save(self.dir, {"pid": pid, "phase": "ejecting", "at": time.time(), "sticks": []})
            st = ejectall.status(self.dir)
            self.assertEqual(st["phase"], "done")
            self.assertTrue(st["again"])
            self.assertFalse(ejectall.running(self.dir))
            self.assertFalse(ejectall.ejecting(self.dir))

    def test_one_left_going_for_longer_than_it_ever_waits_is_done(self):
        fd = ejectall._lock(self.dir)  # (its lock still held: say by a process that took its fd over)
        self.addCleanup(os.close, fd)
        s = {"pid": os.getpid(), "phase": "ejecting", "at": time.time(), "sticks": [{"name": "Lexar", "state": "waiting"}]}
        ejectall._save(self.dir, s)
        self.assertTrue(ejectall.running(self.dir))
        self.assertTrue(ejectall.ejecting(self.dir, "Lexar"))
        s["at"] -= ejectall.QUIT_WAIT + ejectall.LONGEST + decklock.WAIT + ejectall.MARGIN + 5
        ejectall._save(self.dir, s)
        self.assertFalse(ejectall.running(self.dir))
        self.assertFalse(ejectall.ejecting(self.dir, "Lexar"))
        self.assertIsNone(ejectall.status(self.dir))  # (stopped long ago: nothing on the page)

    def test_never_a_time_machine_backup_disk(self):
        self.stick("Lexar", "A", DeviceIdentifier="disk4s1")
        self.stick("Drive", "B", BusProtocol="Thunderbolt", Removable=False, DeviceIdentifier="disk5s1")  # (any other)
        self.stick("Backup", "C", DeviceIdentifier="disk6s1")  # (its APFS role is Backup)
        self.stick("Named", "D", DeviceIdentifier="disk7s1")  # (Time Machine's settings name it)
        old = self.stick("Old", "E", DeviceIdentifier="disk8s2")  # (an older Mac's backups, before APFS)
        os.makedirs(os.path.join(old, "Backups.backupdb"))
        self.fake.apfs = {"Containers": [{"Volumes": [{"DeviceIdentifier": "disk4s1", "Roles": []},
                                                      {"DeviceIdentifier": "disk5s1", "Roles": ["Data"]},
                                                      {"DeviceIdentifier": "disk6s1", "Roles": ["Backup"]}]}]}
        self.fake.tm = {"Destinations": [{"MountPoint": os.path.join(self.vol, "Named")}]}
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Drive", "Lexar"])
        self.run_it()
        self.assertEqual(sorted(self.fake.ejected), ["Drive", "Lexar"])

    def test_time_machine_read_with_no_backup_disk_is_no_failure(self):  # (tmutil's real answer then: <dict/>)
        self.stick("Lexar", "A", FilesystemType="apfs")
        self.assertFalse(ejectall.time_machine()["failed"])
        self.assertEqual(ejectall.look(), ([("Lexar", os.path.join(self.vol, "Lexar"))], []))

    def unreadable(self):
        """A split SSD whose backup half Time Machine can't be asked about (disk4: "Music" exFAT beside "TM Backup",
        APFS), an older Mac OS Extended stick, and Lexar, exFAT on a drive of its own."""
        self.split()
        self.stick("Old Mac", "D", DeviceIdentifier="disk8s2", ParentWholeDisk="disk8", FilesystemType="hfs")
        self.fake.info["Lexar"]["FilesystemType"] = "exfat"

    def test_time_machine_unreadable_keeps_every_mac_volume_and_its_drive(self):
        for apfs in (None, "timeout", "not a list"):  # (the APFS list fails, never answers, or says nothing)
            with self.subTest(apfs=apfs):
                self.setUp_again()
                self.unreadable()
                self.fake.apfs = apfs
                self.assertTrue(ejectall.time_machine()["failed"])
                found, kept = ejectall.look()
                self.assertEqual([n for n, _ in found], ["Lexar"])
                self.assertEqual([n for n, _ in kept], ["Music", "Old Mac", "TM Backup"])  # (Music: the same drive)
                self.assertFalse(ejectall.removable(os.path.join(self.vol, "Music")))
        for tm in (None, "timeout"):  # (tmutil fails or never answers: the APFS list still finds the Backup role)
            with self.subTest(tm=tm):
                self.setUp_again()
                self.unreadable()
                self.fake.tm = tm
                self.assertTrue(ejectall.time_machine()["failed"])
                found, kept = ejectall.look()
                self.assertEqual(([n for n, _ in found], [n for n, _ in kept]), (["Lexar"], ["Old Mac"]))

    def setUp_again(self):
        self.fake.info.clear()
        self.fake.tm, self.fake.apfs = {}, {"Containers": []}
        for name in os.listdir(self.vol):
            self.unplug(name)

    def test_time_machine_unreadable_says_so_and_offers_try_again(self):
        self.unreadable()
        self.fake.tm = "timeout"
        s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Lexar"])
        rows = {r["name"]: (r["state"], r["said"]) for r in s["sticks"]}
        self.assertEqual(rows["Old Mac"],
                         ("left", 'Couldn\'t check for your Time Machine disk, so "Old Mac" stayed plugged in'))
        self.assertEqual(rows["Lexar"], ("ejected", '"Lexar" ejected: safe to unplug'))
        self.assertTrue(s["again"])
        self.assertIn('USB "Old Mac": not ejected, couldn\'t check for your Time Machine disk', self.usblog())
        self.assertFalse(ejectall.pending(self.dir, "Old Mac"))  # (never on its way out: copies to it carry on)
        self.fake.tm = {}  # (Try again, once Time Machine answers)
        s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Lexar", "Old Mac"])
        self.assertFalse(s["again"])

    def test_only_kept_ones_plugged_in_finishes_at_once(self):
        self.stick("Old Mac", "D", FilesystemType="hfs")
        self.fake.apfs = None
        t = time.time()
        with mock.patch.object(ejectall, "SETTLE", 5):
            s = self.run_it()
        self.assertLess(time.time() - t, 2)  # (nothing to eject: no waiting for anything)
        self.assertEqual(([r["state"] for r in s["sticks"]], s["said"], s["again"]), (["left"], "", True))
        self.assertEqual(self.fake.ejected, [])

    def split(self, mounted=True):
        """A split SSD, disk4: "Music" (exFAT, disk4s2) and a Time Machine backup (APFS, its container disk5 on
        disk4s3). Plus Lexar, a stick of its own."""
        self.stick("Music", "A", DeviceIdentifier="disk4s2", ParentWholeDisk="disk4", FilesystemType="exfat")
        if mounted:
            self.stick("TM Backup", "B", DeviceIdentifier="disk5s1", ParentWholeDisk="disk5",
                       APFSContainerReference="disk5", APFSPhysicalStores=[{"APFSPhysicalStore": "disk4s3"}])
        self.stick("Lexar", "C", DeviceIdentifier="disk6s1", ParentWholeDisk="disk6")
        self.fake.apfs = {"Containers": [
            {"ContainerReference": "disk5", "DesignatedPhysicalStore": "disk4s3",
             "PhysicalStores": [{"DeviceIdentifier": "disk4s3"}],
             "Volumes": [{"DeviceIdentifier": "disk5s1", "Roles": ["Backup"]}]},
            {"ContainerReference": "disk7", "PhysicalStores": [{"DeviceIdentifier": "disk6s2"}],
             "Volumes": [{"DeviceIdentifier": "disk7s1", "Roles": ["Data"]}]}]}

    def test_never_a_volume_on_a_backup_disks_drive(self):  # (an eject takes the whole drive, backup and all)
        self.split()
        self.assertEqual(ejectall.drives_of(self.fake.info["TM Backup"]), {"disk4", "disk5"})
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Lexar"])
        self.run_it()
        self.assertEqual(self.fake.ejected, ["Lexar"])

    def test_nor_when_the_backup_half_isnt_mounted(self):  # (Time Machine mounts it only while it backs up)
        self.split(mounted=False)
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Lexar"])

    def test_nor_beside_a_backup_tmutil_names_or_an_older_macs(self):
        self.stick("Music", "A", DeviceIdentifier="disk4s2", ParentWholeDisk="disk4")
        self.stick("Named", "B", DeviceIdentifier="disk4s3", ParentWholeDisk="disk4", FilesystemType="hfs")
        self.stick("Mixes", "C", DeviceIdentifier="disk8s2", ParentWholeDisk="disk8")
        old = self.stick("Old", "D", DeviceIdentifier="disk8s3", ParentWholeDisk="disk8")
        os.makedirs(os.path.join(old, "Backups.backupdb"))
        self.stick("Lexar", "E", DeviceIdentifier="disk6s1", ParentWholeDisk="disk6")
        self.fake.tm = {"Destinations": [{"MountPoint": os.path.join(self.vol, "Named")}]}  # (not APFS: no roles)
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Lexar"])

    def test_nor_beside_an_external_startup_disk(self):  # (the Mac started from an external SSD)
        self.fake.info["/"] = {"Internal": False, "MountPoint": "/", "DeviceIdentifier": "disk9s1s1",
                               "ParentWholeDisk": "disk9", "APFSPhysicalStores": [{"APFSPhysicalStore": "disk8s2"}]}
        self.stick("Spare", "A", DeviceIdentifier="disk8s3", ParentWholeDisk="disk8")
        self.stick("Lexar", "B", DeviceIdentifier="disk6s1", ParentWholeDisk="disk6")
        self.assertEqual([n for n, _ in ejectall.sticks()], ["Lexar"])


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
        with open(os.path.join(self.dir, ".backup-songs-Lexar"), "w") as f:  # (a backup's songs going up, between
            f.write(me + "\t/Volumes/Lexar")  # turns: it can wait a day like this, and stops for an eject instead)
        self.assertEqual(ejectall.busy(self.dir), "")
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

    def test_a_last_copy_left_with_no_copy_running_stops_counting(self):  # (never hours of waiting for nothing)
        again = os.path.join(self.dir, ".usb-again")
        with mock.patch.object(ejectall, "AGAIN_WAIT", 0.2):
            open(again, "w").close()
            self.assertEqual(ejectall.busy(self.dir), "the copy")  # (app.usb_follow starts it in a moment)
            time.sleep(0.3)
            self.assertEqual(ejectall.busy(self.dir), "")
            os.utime(again)  # (a new one: counts again)
            self.assertEqual(ejectall.busy(self.dir), "the copy")

    def test_waits_for_the_decks_update(self):
        self.stick("Lexar", "A")
        f = open(os.path.join(self.dir, ".dj.lock"), "a")
        fcntl.flock(f, fcntl.LOCK_EX)
        threading.Timer(0.4, lambda: (fcntl.flock(f, fcntl.LOCK_UN), f.close())).start()
        t = time.time()
        self.run_it()
        self.assertGreaterEqual(time.time() - t, 0.4)
        self.assertEqual(self.fake.ejected, ["Lexar"])

    def saves(self):
        said, real = [], ejectall._save

        def note(dir, s):
            said.append((s.get("phase"), s.get("said"), list(self.fake.ejected)))
            real(dir, s)
        p = mock.patch.object(ejectall, "_save", note)
        p.start()
        self.addCleanup(p.stop)
        return said

    def copy_starts(self, ends=0.5):
        """A copy starts now (this very process stands in for usb.sh) and ends ENDS seconds later."""
        mark = os.path.join(self.dir, ".usb-copy")
        with open(mark, "w") as f:
            f.write(f"{os.getpid()} copying 20 \n")
        t = threading.Timer(ends, lambda: os.replace(mark, mark + ".over"))
        t.start()
        self.addCleanup(t.cancel)

    def ejects_seen(self, after_eject=None):
        """_run as the Fake, noting at each eject whether a copy was going; AFTER_EJECT(name) runs after one."""
        seen = []

        def run(cmd, timeout=60):
            eject = cmd[:2] == [ejectall.TOOL, "eject"]
            if eject:
                seen.append((os.path.basename(cmd[-1]), ejectall._alive(ejectall._first(
                    os.path.join(self.dir, ".usb-copy")) or "x")))
            got = self.fake(cmd, timeout)
            if eject and after_eject:
                after_eject(os.path.basename(cmd[-1]))
            return got
        p = mock.patch.object(ejectall, "_run", run)
        p.start()
        self.addCleanup(p.stop)
        return seen

    def test_a_copy_that_starts_while_it_waits_for_the_decks_lock_goes_first(self):
        self.stick("Lexar", "A")
        said, seen, real, began = self.saves(), self.ejects_seen(), decklock.acquire, []

        def acquire(*a, **k):  # (that wait can be minutes long: a copy started meanwhile)
            got = real(*a, **k)
            if not began:
                began.append(self.copy_starts())
            return got
        with mock.patch.object(decklock, "acquire", acquire):
            self.run_it()
        self.assertEqual(seen, [("Lexar", False)])  # (ejected once the copy was done, never during it)
        marked = said.index(("ejecting", "", []))
        self.assertIn(("waiting", "Ejecting once the copy is done", []), said[marked:])

    def test_a_copy_that_starts_between_two_sticks_goes_first(self):
        self.stick("Alpha", "A")
        self.stick("Beta", "B")
        said = self.saves()
        seen = self.ejects_seen(lambda name: name == "Alpha" and self.copy_starts())  # (Beta's copy began as Alpha went)
        s = self.run_it()
        self.assertEqual(seen, [("Alpha", False), ("Beta", False)])
        self.assertIn(("waiting", "Ejecting once the copy is done", ["Alpha"]), said)
        self.assertEqual([r["state"] for r in s["sticks"]], ["ejected", "ejected"])

    def test_a_decks_update_on_its_way_counts(self):
        due = os.path.join(self.dir, ejectall.DUE)
        with open(due, "w") as f:
            f.write(f"{os.getpid()}\n")  # (the app, while an edit's quiet minute runs: app.dj_run)
        self.assertEqual(ejectall.busy(self.dir), "the decks' update")
        old = time.time() - 2 * 3600
        os.utime(due, (old, old))  # (left by an app that stopped long ago: its pid may be another app's now)
        self.assertEqual(ejectall.busy(self.dir), "")
        with open(due, "w") as f:
            f.write("999999\n")  # (that run has ended)
        self.assertEqual(ejectall.busy(self.dir), "")

    def test_settle_waits_its_whole_quiet_time(self):  # (the press started a decks' update: app.py)
        self.stick("Lexar", "A")
        t = time.time()
        with mock.patch.object(ejectall, "SETTLE", 0.5):
            self.assertEqual(ejectall.run(self.dir, settle=True), 0)
        self.assertGreaterEqual(time.time() - t, 0.5)
        self.assertEqual(self.fake.ejected, ["Lexar"])


class OneAtATime(Base):
    """Two presses, two tabs or a page restart: one run. start() hands its lock to the run (subprocess.Popen is a
    stand-in here that holds that lock the way the run would)."""

    def setUp(self):
        super().setUp()
        self.runs, self.held, real = [], [], subprocess.Popen

        def popen(cmd, **kw):
            if "pass_fds" not in kw:  # (anything but start()'s run: as ever)
                return real(cmd, **kw)
            self.runs.append((cmd, kw, ejectall.load(self.dir)))
            self.held.append(os.dup(kw["pass_fds"][0]))  # (the run's copy of the very lock start() took)
            return mock.Mock(pid=4321)
        p = mock.patch.object(ejectall.subprocess, "Popen", popen)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.run_ends)

    def run_ends(self):
        while self.held:
            os.close(self.held.pop())

    def test_start_hands_its_lock_to_the_run_and_a_second_press_starts_none(self):
        a = self.stick("Lexar", "A")
        self.assertEqual(ejectall.start(self.dir, [("Lexar", a)], settle=True), 4321)
        cmd, kw, before = self.runs[0]
        fd = kw["pass_fds"][0]
        self.assertEqual(cmd, [sys.executable, os.path.abspath(ejectall.__file__), "run", self.dir, "--lock", str(fd),
                               "--settle"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual((before["phase"], [r["name"] for r in before["sticks"]]), ("waiting", ["Lexar"]))  # (first)
        self.assertTrue(ejectall.running(self.dir))
        self.assertEqual(ejectall.status(self.dir)["phase"], "waiting")
        self.assertIsNone(ejectall.start(self.dir, [("Lexar", a)], quit_rb=True))
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(ejectall.run(self.dir), 1)  # (nor one started by hand)
        self.assertIn("Eject all USBs: already going", self.usblog())
        self.assertEqual(self.fake.ejected, [])
        self.run_ends()  # (the run is over: its lock went with it)
        self.assertFalse(ejectall.running(self.dir))
        self.assertEqual(ejectall.start(self.dir, [("Lexar", a)], quit_rb=True), 4321)
        self.assertIn("--quit-rekordbox", self.runs[1][0])
        self.assertNotIn("--settle", self.runs[1][0])

    def test_the_run_carries_the_lock_it_was_handed_and_lets_go_at_the_end(self):
        self.stick("Lexar", "A")
        fd = ejectall._lock(self.dir)
        self.assertEqual(ejectall.run(self.dir, fd=fd), 0)
        self.assertEqual(self.fake.ejected, ["Lexar"])
        self.assertFalse(ejectall._taken(os.path.join(self.dir, ejectall.LOCK)))

    @unittest.skipUnless(sys.platform == "darwin", "macOS: a look at a flock that never takes it")
    def test_looking_at_a_lock_never_takes_it(self):  # (usb_mp3.py and the USB check try their lock once)
        p = os.path.join(self.dir, ".usb-mp3.lock")
        took = mock.patch.object(ejectall.fcntl, "flock", side_effect=AssertionError("took the lock to look"))
        with open(p, "w") as f:
            with took:
                self.assertFalse(ejectall._taken(p))
            for how in (fcntl.LOCK_EX, fcntl.LOCK_SH):
                fcntl.flock(f, how | fcntl.LOCK_NB)
                with took:
                    self.assertTrue(ejectall._taken(p))
                fcntl.flock(f, fcntl.LOCK_UN)

    def test_ejecting_names_the_usbs_on_their_way_out(self):
        fd = ejectall._lock(self.dir)
        self.addCleanup(os.close, fd)
        s = {"pid": os.getpid(), "phase": "waiting", "at": time.time(),
             "sticks": [{"name": "Lexar", "state": "waiting"}, {"name": "Spare", "state": "ejected"}]}
        ejectall._save(self.dir, s)
        self.assertFalse(ejectall.ejecting(self.dir, "Lexar"))  # (still waiting: it waits for a copy that starts)
        ejectall._save(self.dir, {**s, "phase": "ejecting"})
        self.assertTrue(ejectall.ejecting(self.dir))
        self.assertTrue(ejectall.ejecting(self.dir, "Lexar"))
        self.assertFalse(ejectall.ejecting(self.dir, "Spare"))  # (gone already)
        self.assertFalse(ejectall.ejecting(self.dir, "Other"))  # (plugged in since: not one of its own)

        def cli(*a):  # (usb.sh asks this way: it only reads the state)
            return subprocess.run([sys.executable, ejectall.__file__, "ejecting", self.dir, *a],
                                  capture_output=True, timeout=30).returncode
        self.assertEqual((cli("Lexar"), cli("Other"), cli()), (0, 2, 0))  # (2: no. Anything else: it couldn't say)
        ejectall._save(self.dir, {**s, "phase": "done"})
        self.assertEqual((cli("Lexar"), cli()), (2, 2))


class Pending(Base):
    def test_on_its_way_waiting_included_until_done_or_stopped(self):  # (long work stops at its next turn for it)
        fd = ejectall._lock(self.dir)
        try:
            s = {"pid": os.getpid(), "phase": "waiting", "at": time.time(),
                 "sticks": [{"name": "Lexar", "state": "waiting"}, {"name": "Spare", "state": "ejected"}]}
            for phase in ("waiting", "quitting", "ejecting"):
                ejectall._save(self.dir, {**s, "phase": phase})
                self.assertTrue(ejectall.pending(self.dir, "Lexar"))
                self.assertTrue(ejectall.pending(self.dir))
                self.assertFalse(ejectall.pending(self.dir, "Spare"))  # (gone already)
                self.assertFalse(ejectall.pending(self.dir, "Other"))  # (plugged in since: not one of its own)
            ejectall._save(self.dir, {**s, "phase": "done"})
            self.assertFalse(ejectall.pending(self.dir, "Lexar"))
            ejectall._save(self.dir, s)
        finally:
            os.close(fd)
        self.assertFalse(ejectall.pending(self.dir, "Lexar"))  # (its run stopped: nothing waits on it for good)


class Press(Base):
    """The page's button: app.py's /api/eject-all."""

    def setUp(self):
        super().setUp()
        import app
        self.app, self.a, self.started, self.on = app, self.stick("Lexar", "A"), [], False

        def start(dir, found, quit_rb=False, settle=False, kept=()):
            time.sleep(0.3)  # (slow, so two presses overlap)
            self.started.append({"found": found, "quit_rb": quit_rb, "settle": settle, "kept": kept})
            self.on = True
            return 4321
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "state", lambda: {}),
                  mock.patch.object(ejectall, "start", start),
                  mock.patch.object(ejectall, "running", lambda dir: self.on),
                  mock.patch.object(app, "dj_run"), mock.patch.dict(app._dj, {"timer": None})):
            p.start()
            self.addCleanup(p.stop)

    def post(self, body=None):
        raw = json.dumps(body or {}).encode()
        h = self.app.Handler.__new__(self.app.Handler)
        h.path = "/api/eject-all"
        h.headers = {"Host": f"localhost:{self.app.PORT}", "Origin": f"http://localhost:{self.app.PORT}",
                     "Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        got = {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_POST()
        return got

    def test_two_presses_at_once_start_one(self):
        got = []
        two = [threading.Thread(target=lambda: got.append(self.post())) for _ in range(2)]
        for t in two:
            t.start()
        for t in two:
            t.join(10)
        self.assertEqual([g["code"] for g in got], [200, 200])
        self.assertEqual(len(self.started), 1)

    def test_one_going_already_says_so(self):  # (start() found .eject-all.lock taken: another tab's, say)
        with mock.patch.object(ejectall, "start", lambda *a, **k: None):
            got = self.post()
        self.assertEqual((got["code"], got["reply"]), (409, {"error": "Eject all USBs is already going."}))

    def test_a_decks_update_on_its_way_goes_now_and_the_eject_after(self):
        self.app._dj["timer"] = mock.Mock()  # (an edit's quiet minute is running)
        self.assertEqual(self.post()["code"], 200)
        self.app.dj_run.assert_called_once_with(0)
        self.assertTrue(self.started[0]["settle"])

    def test_nothing_on_its_way(self):
        self.assertEqual(self.post()["code"], 200)
        self.app.dj_run.assert_not_called()
        self.assertEqual(self.started, [{"found": [("Lexar", self.a)], "quit_rb": False, "settle": False,
                                         "kept": []}])

    def test_one_kept_plugged_in_is_still_shown(self):  # (Time Machine couldn't be checked: its row says so)
        self.fake.info["Lexar"]["FilesystemType"] = "hfs"
        self.fake.tm = None
        self.assertEqual(self.post()["code"], 200)
        self.assertEqual(self.started[0]["kept"], [("Lexar", self.a)])
        self.unplug("Lexar")
        self.on = False
        self.assertEqual(self.post(), {"code": 400, "reply": {"error": "No USB plugged in."}})


class DecksDue(Folders):
    """app.dj_run marks a decks' update on its way (.decks-due) from the edit until its run ends."""

    def test_marked_from_the_quiet_minute_to_the_runs_end(self):
        import app
        ended, runs = threading.Event(), []

        def popen(cmd, **kw):
            runs.append(cmd)
            return mock.Mock(pid=424242, wait=lambda: ended.wait(10))
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.subprocess, "Popen", popen),
                  mock.patch.dict(app._dj, {"timer": None, "press": False})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(ended.set)
        due = os.path.join(self.dir, ejectall.DUE)

        def soon(test):
            for _ in range(300):
                if test():
                    return True
                time.sleep(0.01)
            return False
        app.dj_run(60)  # (an edit: its quiet minute)
        self.addCleanup(lambda: app._dj["timer"] and app._dj["timer"].cancel())
        self.assertEqual(ejectall._first(due), str(os.getpid()))
        self.assertEqual(ejectall.busy(self.dir), "the decks' update")
        app.dj_run(0)  # (Eject all USBs pressed: it goes now)
        self.assertTrue(soon(lambda: ejectall._first(due) == "424242"))
        self.assertEqual(len(runs), 1)
        ended.set()
        self.assertTrue(soon(lambda: not os.path.exists(due)))
        with open(due, "w") as f:
            f.write("555\n")  # (a newer run's: an older one ending never clears it)
        app.decks_due(None, 424242)
        self.assertEqual(ejectall._first(due), "555")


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

    def test_only_rekordbox_itself_never_its_helpers(self):
        self.assertTrue(ejectall.rb_app("rekordbox"))
        for other in ("rekordboxAgent", "rekordbox Helper", "rekordbox2"):
            self.assertFalse(ejectall.rb_app(other), other)
        self.fake.open["Lexar"] = [("778", "rekordboxAgent")]
        self.assertEqual(ejectall.rb_holds(ejectall.sticks()), [])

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
        self.assertFalse(s["again"])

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
        self.assertTrue(s["again"])  # (a stick still in after a quit: Try again)
        self.assertIn("rekordbox didn't quit", self.usblog())

    def test_not_allowed_to_quit_rekordbox_says_so_at_once(self):  # (the Mac's Automation setting said no: -1743)
        self.fake.rb_quits = False
        self.fake.quit_says = (1, b"0:44: execution error: Not authorized to send Apple events to rekordbox. (-1743)\n")
        t = time.time()
        with mock.patch.object(ejectall, "QUIT_WAIT", 30):
            s = self.run_it(quit_rb=True)
        self.assertLess(time.time() - t, 10)  # (no waiting for a quit that was never sent)
        self.assertEqual(s["said"], "The Crate isn't allowed to quit rekordbox. Quit it, then press Try again.")
        self.assertEqual(self.fake.ejected, ["Spare"])
        self.assertEqual(next(r["state"] for r in s["sticks"] if r["name"] == "Lexar"), "left")
        self.assertTrue(s["again"])
        self.assertIn("isn't allowed to quit rekordbox", self.usblog())
        quit = [c for c in self.fake.calls if c[0] == "/usr/bin/osascript"]
        self.assertEqual(len(quit), 1)

    def test_one_rekordbox_took_while_it_waited_offers_try_again(self):  # (closed at the press: never asked)
        self.fake.rb, self.fake.open["Lexar"] = False, []
        mark = os.path.join(self.dir, ".usb-copy")
        with open(mark, "w") as f:  # (a copy running: the eject waits for it)
            f.write(f"{os.getpid()} copying 20 \n")

        def opens():  # (meanwhile he opens rekordbox and it loads the stick, then the copy ends)
            self.fake.rb, self.fake.open["Lexar"] = True, [("777", "rekordbox")]
            os.replace(mark, mark + ".over")
        later = threading.Timer(0.3, opens)
        later.start()
        self.addCleanup(later.cancel)
        s = self.run_it()
        self.assertEqual(self.fake.ejected, ["Spare"])
        row = next(r for r in s["sticks"] if r["name"] == "Lexar")
        self.assertEqual((row["state"], row["said"]), ("left", '"Lexar" left plugged in: rekordbox is using it'))
        self.assertTrue(s["again"])  # (Try again: it asks to quit rekordbox then)

    def test_a_quit_that_times_out_is_still_waited_for(self):  # (osascript itself gave up: rekordbox may still go)
        self.fake.quit_says = (127, b"")
        s = self.run_it(quit_rb=True)
        self.assertEqual(sorted(self.fake.ejected), ["Lexar", "Spare"])
        self.assertEqual((s["said"], s["again"]), ("", False))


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

    def test_brand_colours_and_one_try_again(self):  # (no green or amber; Try again can't be pressed twice)
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "index.html")) as f:
            page = f.read()
        css = [line for line in page.splitlines() if ".ejlist" in line]
        self.assertTrue(css)
        self.assertFalse([line for line in css if "--ok" in line or "--warn" in line])
        self.assertIn("busyBtn(ev.currentTarget, true, 'Try again'); ejectAll();", page)

    def test_keep_open_line(self):
        import app
        wait = {"phase": "waiting", "said": "Ejecting once the copy is done"}
        self.assertEqual(app.keep_open("", None, {}, False, (), wait), "Waiting to eject your USBs" + app.KEEP)
        self.assertEqual(app.keep_open("", None, {}, False, (), {"phase": "ejecting"}), "Ejecting your USBs" + app.KEEP)
        self.assertEqual(app.keep_open("", {"done": 5, "total": 20}, {}, False, (), wait),
                         "Copying songs to your USB · 5 of 20, then ejecting your USBs" + app.KEEP)
        self.assertEqual(app.keep_open("", None, {}, False, (), {"phase": "done"}), "")
        # a job writing to the USB (keep_work) comes first too: Eject all USBs waits for it
        self.assertEqual(app.keep_open("", None, {}, False, (), wait, usb="Backing up your USB · 3 of 40"),
                         "Backing up your USB · 3 of 40, then ejecting your USBs" + app.KEEP)
        self.assertEqual(app.keep_open("", None, {}, False, (), wait, work=["Making AIFFs"]), "Waiting to eject your USBs" + app.KEEP)

    def test_keep_now_carries_the_eject(self):  # (the page's line and the menu-bar Quit's both see Eject all USBs)
        import app
        app._kept.update(was="", at=0.0)
        with mock.patch.object(app, "keep_work", return_value=("", [])), \
                mock.patch.object(app, "usb_copy", return_value=None), mock.patch.object(app.scimport, "status", return_value=[]), \
                mock.patch.object(app.ejectall, "status", return_value={"phase": "ejecting"}):
            self.assertEqual(app.keep_now(""), "Ejecting your USBs" + app.KEEP)
            self.assertEqual(app.keep_now("", None, [], {"phase": "waiting"}), "Waiting to eject your USBs" + app.KEEP)
        app._kept.update(was="", at=0.0)


if __name__ == "__main__":
    unittest.main()
