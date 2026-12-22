"""One Crate at a time (mac/TheCrate.swift): with two copies of The Crate.app on a Mac, or the app opened twice, the
newer version wins, then the one in Applications, and a tie stays with the copy already in use (the one the jobs run
from, or the one holding the menu bar). The launcher is compiled once into fake copies in a temp folder and asked
`The Crate which` (it only reads): nothing here registers a job or touches the real app.

    python3 -m unittest test_onecrate"""
import fcntl, os, plistlib, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("swiftc"), "no Swift compiler on this Mac")
class OneCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp(prefix="onecrate-"))
        cls.bin = os.path.join(cls.tmp, "The Crate")
        r = subprocess.run(["swiftc", "-o", cls.bin, os.path.join(HERE, "mac", "TheCrate.swift")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        cls.support = os.path.join(cls.tmp, "support")
        cls.agents = os.path.join(cls.tmp, "agents")
        os.makedirs(cls.agents)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def copy(self, where, build):
        app = os.path.join(self.tmp, where, "The Crate.app")
        os.makedirs(os.path.join(app, "Contents", "MacOS"), exist_ok=True)
        with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "com.thecrate.TheCrate", "CFBundleExecutable": "The Crate",
                           "CFBundleVersion": str(build), "CFBundleShortVersionString": f"1.{build}"}, f)
        exe = os.path.join(app, "Contents", "MacOS", "The Crate")
        if not os.path.exists(exe):
            shutil.copy2(self.bin, exe)
        return app

    def jobs_from(self, app, ours=True):
        path = os.path.join(self.agents, "com.thecrate.app.plist")
        if app is None:
            return os.path.exists(path) and os.remove(path)
        with open(path, "wb") as f:
            plistlib.dump({"Label": "com.thecrate.app", "ProgramArguments": [
                os.path.join(app, "Contents", "MacOS", "The Crate"), "app", self.support + "/" if ours else "/elsewhere/"]}, f)

    def which(self, app):
        r = subprocess.run([os.path.join(app, "Contents", "MacOS", "The Crate"), "which"], capture_output=True, text=True,
                           env={**os.environ, "CRATE_HOME": self.support, "CRATE_AGENTS": self.agents,
                                "CRATE_APPS": os.path.join(self.tmp, "Applications")}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.rstrip("\n")

    def setUp(self):
        self.jobs_from(None)
        self.apps = self.copy("Applications", 100)

    def test_an_older_or_same_copy_gives_way_to_the_one_the_jobs_run_from(self):
        self.jobs_from(self.apps)
        self.assertEqual(self.which(self.copy("Downloads", 90)), "yield\t" + self.apps)
        self.assertEqual(self.which(self.copy("Downloads-same", 100)), "yield\t" + self.apps)  # (a tie: the one in use)
        self.assertEqual(self.which(self.apps), "go")  # (the jobs' own copy)

    def test_a_newer_copy_or_the_one_in_applications_wins(self):
        self.jobs_from(self.copy("Downloads", 100))
        self.assertEqual(self.which(self.apps), "go")  # (the same version, in Applications)
        self.jobs_from(self.apps)
        self.assertEqual(self.which(self.copy("Downloads-new", 110)), "go")

    def test_jobs_from_a_copy_thats_gone_or_binned_or_a_git_install_never_hold_it_back(self):
        old = self.copy("Downloads", 90)
        self.jobs_from(os.path.join(self.tmp, "Gone", "The Crate.app"))
        self.assertEqual(self.which(old), "go")
        self.jobs_from(self.copy(".Trash", 200))
        self.assertEqual(self.which(old), "go")
        self.jobs_from(self.apps, ours=False)  # (install.sh's jobs: registerJobs says so itself)
        self.assertEqual(self.which(old), "go")

    def test_the_copy_holding_the_menu_bar_wins_unless_this_one_is_newer(self):
        os.makedirs(self.support, exist_ok=True)
        with open(os.path.join(self.support, ".menu.lock"), "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0), f.truncate(), f.write(f"{os.getpid()}\n{self.apps}\n"), f.flush()
            self.assertEqual(self.which(self.copy("Downloads", 90)), "yield\t" + self.apps)
            self.assertEqual(self.which(self.copy("Downloads-new", 110)), "go")
            f.seek(0), f.truncate(), f.write(f"{os.getpid()}\n"), f.flush()  # (one it can't tell: it stays)
            self.assertEqual(self.which(self.copy("Downloads-new", 110)), "yield\t")
        self.assertEqual(self.which(self.copy("Downloads", 90)), "go")  # (closed: the lock is free)

    def test_the_menu_bar_held_by_a_copy_whose_app_is_gone_or_binned_goes_to_this_one(self):
        # (it can't be opened again: this copy closes it, takes the menu bar, and the jobs are written for this one)
        os.makedirs(self.support, exist_ok=True)
        with open(os.path.join(self.support, ".menu.lock"), "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0), f.truncate(), f.write(f"{os.getpid()}\n{os.path.join(self.tmp, 'Deleted', 'The Crate.app')}\n"), f.flush()
            self.assertEqual(self.which(self.copy("Downloads", 90)), "go")
        with open(os.path.join(HERE, "mac", "TheCrate.swift")) as f:
            src = f.read()
        self.assertIn("guard beats(h.path) == true else { return .some(h.copy) }", src)
        start = src[src.index("func applicationDidFinishLaunching"):]
        self.assertLess(start.index("giveWayTo(take: true"), start.index("registerJobs(restartPage:"))

    @unittest.skipUnless(shutil.which("cc"), "no C compiler on this Mac")
    def test_a_reinstall_over_the_running_copy_takes_over(self):
        # What the app writes: its pid and the place it was opened from. A reinstall then puts the running copy in the
        # Trash and the new one where it was, so that place now holds the new copy: the running one is still the one
        # in the Trash (it can't be opened again), and the new copy takes over instead of closing.
        os.makedirs(self.support, exist_ok=True)
        at = os.path.join(self.tmp, "Applications", "Re", "The Crate.app")
        exe = os.path.join(at, "Contents", "MacOS", "The Crate")
        os.makedirs(os.path.dirname(exe))
        src = os.path.join(self.tmp, "wait.c")
        with open(src, "w") as f:
            f.write("#include <unistd.h>\nint main(void) { for (;;) pause(); }\n")
        subprocess.run(["cc", "-o", exe, src], check=True)
        self.copy(os.path.join("Applications", "Re"), 100)
        running = subprocess.Popen([exe])
        self.addCleanup(lambda: (running.kill(), running.wait()))
        with open(os.path.join(self.support, ".menu.lock"), "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0), f.truncate(), f.write(f"{running.pid}\n{at}\n"), f.flush()
            self.assertEqual(self.which(self.copy("Downloads", 100)), "yield\t" + at)  # (still there: it stays)
            binned = os.path.join(self.tmp, ".Trash", "Re", "The Crate.app")
            os.makedirs(os.path.dirname(binned))
            os.rename(at, binned)
            self.copy(os.path.join("Applications", "Re"), 100)  # (the new copy, the same version, where it was)
            self.assertEqual(self.which(at), "go")
            # moved somewhere else instead: it's that copy, so an older one opened where it was still gives way
            moved = os.path.join(self.tmp, "Moved", "The Crate.app")
            os.makedirs(os.path.dirname(moved))
            os.rename(binned, moved)
            self.assertEqual(self.which(at), "go")  # (the same version, and this one is in Applications)
            self.copy(os.path.join("Applications", "Re"), 90)
            self.assertEqual(self.which(at), "yield\t" + moved)

    def test_a_copy_that_has_to_be_moved_first_never_closes_the_one_in_use(self):
        # (opened from the disk image or the download: it says to move it, and the copy in use keeps running)
        os.makedirs(self.support, exist_ok=True)
        with open(os.path.join(self.support, ".menu.lock"), "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0), f.truncate(), f.write(f"{os.getpid()}\n{self.apps}\n"), f.flush()
            self.assertEqual(self.which(self.copy(os.path.join("AppTranslocation", "X1"), 200)), "move")
        with open(os.path.join(HERE, "mac", "TheCrate.swift")) as f:
            start = f.read()
        start = start[start.index("func applicationDidFinishLaunching"):]
        self.assertLess(start.index("if mustMove(Bundle.main.bundlePath) { stop("), start.index("giveWayTo(take: true"))

    def test_the_menu_bar_quit_and_the_page_agree_on_what_keeps_going(self):
        with open(os.path.join(HERE, "mac", "TheCrate.swift")) as f:
            src = f.read()
        self.assertIn('/api/busy")', src)
        self.assertIn("keeps going after you quit.", src)
        self.assertIn("action: #selector(quit)", src)


if __name__ == "__main__":
    unittest.main()
