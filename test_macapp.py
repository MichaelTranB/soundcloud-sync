"""Checks for The Crate.app (mac/): the launcher compiles, the build and sign scripts read cleanly, and, with
CRATE_BUILD_TEST=1, a real build for this Mac's chip (it downloads the pinned Python and Sparkle, about 40 MB, into
~/Library/Caches/thecrate-build) whose page starts side by side on port 4794:

    python3 -m unittest test_macapp
    CRATE_BUILD_TEST=1 python3 -m unittest test_macapp

The built app runs from a temp folder (CRATE_HOME) with a temp home: no background jobs are registered, the running
Crate on 4780 is never touched, nothing is signed with a real identity."""
import json, os, platform, plistlib, shutil, signal, subprocess, tempfile, time, unittest, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
MAC = os.path.join(HERE, "mac")
APP = os.path.join(MAC, "build", "The Crate.app")


class Sources(unittest.TestCase):
    @unittest.skipUnless(shutil.which("swiftc"), "no Swift compiler on this Mac")
    def test_the_launcher_compiles(self):
        r = subprocess.run(["swiftc", "-typecheck", os.path.join(MAC, "TheCrate.swift")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_scripts_read_cleanly(self):
        for f in ("build-app.sh", "sign.sh", "release.sh"):
            r = subprocess.run(["/bin/zsh", "-n", os.path.join(MAC, f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (f, r.stderr))
        r = subprocess.run(["plutil", "-lint", os.path.join(MAC, "python.entitlements")], capture_output=True)
        self.assertEqual(r.returncode, 0)

    def test_signing_never_asks_for_a_password(self):
        with open(os.path.join(MAC, "sign.sh")) as f:
            src = f.read()
        self.assertIn("--keychain-profile", src)
        self.assertNotIn("--password", src)
        self.assertNotIn("--apple-id", src)

    def test_the_friends_steps_cite_apple(self):
        with open(os.path.join(MAC, "FRIENDS-INSTALL.md")) as f:
            src = f.read()
        for want in ("Privacy & Security", "Open Anyway", "https://support.apple.com/", "updates itself"):
            self.assertIn(want, src)
        self.assertNotIn("doesn't download", src)  # the friends' app has everything (Michael, Dec 15)

    def test_the_friends_disk_image_is_never_a_paid_build(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        code = os.path.join(tmp, "The Crate.app", "Contents", "Resources", "crate")
        os.makedirs(code)
        for f in ("soulseek.sh", "sockseek.sh", "ytdlp.sh"):
            open(os.path.join(code, f), "w").close()
        with open(os.path.join(code, "edition.json"), "w") as f:
            f.write('{"app": true, "downloads": false}')
        r = subprocess.run(["/bin/zsh", os.path.join(MAC, "sign.sh"), "--friends"], capture_output=True, text=True,
                           env={**os.environ, "CRATE_OUT": tmp})
        self.assertEqual(r.returncode, 1)
        self.assertIn("paid build", r.stderr)

    def test_a_build_takes_only_a_safe_feed_and_a_known_edition(self):
        for env, said in (({"CRATE_FEED_URL": "http://example.com/appcast.xml"}, "must be https://"),
                          ({"CRATE_EDITION": "mine"}, "friends or paid")):
            r = subprocess.run(["/bin/zsh", os.path.join(MAC, "build-app.sh")], capture_output=True, text=True,
                               env={**os.environ, **env, "CRATE_OUT": tempfile.gettempdir() + "/never-built"})
            self.assertEqual(r.returncode, 1, env)
            self.assertIn(said, r.stderr)


class Release(unittest.TestCase):
    """mac/release.sh: nothing leaves this Mac without --publish, and the key never sits in the repo."""

    def setUp(self):
        with open(os.path.join(MAC, "release.sh")) as f:
            self.src = f.read()

    def test_it_publishes_only_when_asked(self):
        stop = self.src.index('[ -n "$PUBLISH" ] || { echo "Not published')
        self.assertEqual(self.src.count("gh release create"), 1)
        self.assertGreater(self.src.index("gh release create"), stop)
        self.assertIn('--publish is only for the GitHub feed', self.src)
        self.assertIn('--publish releases origin/main only', self.src)
        r = subprocess.run(["/bin/zsh", os.path.join(MAC, "release.sh"), "--publsh"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)  # a typo never publishes or builds

    def test_the_feed_is_the_latest_github_release(self):
        self.assertIn("https://github.com/$REPO/releases/latest/download/appcast.xml", self.src)
        self.assertIn("REPO=MichaelTranB/soundcloud-sync", self.src)
        self.assertIn('TheCrate-$VERSION.zip', self.src)  # no spaces: GitHub renames them

    def test_the_key_comes_from_outside(self):
        self.assertIn('--ed-key-file -', self.src)  # a secret is handed over on stdin, never as an argument
        self.assertNotRegex(self.src, r"[A-Za-z0-9+/]{43}=")  # no key written in
        self.assertIn("doesn't match the key inside the app", self.src)  # checked before anything leaves

    def test_github_releases_only_when_started_by_hand(self):
        with open(os.path.join(HERE, ".github", "workflows", "mac-release.yml")) as f:
            wf = f.read()
        on = wf[wf.index("\non:"):wf.index("\npermissions:")]
        self.assertEqual(on.split(), ["on:", "workflow_dispatch:"])
        self.assertIn("CRATE_SPARKLE_KEY: ${{ secrets.SPARKLE_PRIVATE_KEY }}", wf)
        self.assertIn("zsh mac/release.sh --publish", wf)
        with open(os.path.join(HERE, ".gitignore")) as f:
            self.assertIn("mac/release/", f.read().split())


def _openssl():
    """An openssl that does Ed25519 (macOS's own doesn't), or None."""
    for o in ("/opt/homebrew/opt/openssl@3/bin/openssl", "/opt/homebrew/bin/openssl", "/usr/local/opt/openssl@3/bin/openssl"):
        if os.path.exists(o):
            return o
    return None


@unittest.skipUnless(os.environ.get("CRATE_BUILD_TEST") == "1" and _openssl(), "set CRATE_BUILD_TEST=1 (and have OpenSSL 3)")
class ReleaseBuild(unittest.TestCase):
    """mac/release.sh for real, with a throwaway key and a feed on this Mac: a signed appcast, and a refusal when the
    app's key isn't the one that signed it."""

    def setUp(self):
        import base64
        self.tmp = tempfile.mkdtemp()
        ssl = _openssl()
        der = subprocess.run([ssl, "genpkey", "-algorithm", "ed25519", "-outform", "DER"], capture_output=True, check=True).stdout
        pub = subprocess.run([ssl, "pkey", "-inform", "DER", "-pubout", "-outform", "DER"], input=der,
                             capture_output=True, check=True).stdout
        self.private, self.public = base64.b64encode(der[-32:]).decode(), base64.b64encode(pub[-32:]).decode()
        other = subprocess.run([ssl, "genpkey", "-algorithm", "ed25519", "-outform", "DER"], capture_output=True, check=True).stdout
        self.other = base64.b64encode(subprocess.run([ssl, "pkey", "-inform", "DER", "-pubout", "-outform", "DER"],
                                                     input=other, capture_output=True, check=True).stdout[-32:]).decode()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def release(self, build, public):
        env = {**os.environ, "CRATE_BUILD": str(build), "CRATE_PUBLIC_KEY": public, "CRATE_SPARKLE_KEY": self.private,
               "CRATE_FEED_URL": "http://127.0.0.1:8798/appcast.xml", "CRATE_DOWNLOAD_URL": "http://127.0.0.1:8798/",
               "CRATE_RELEASE_DIR": self.tmp, "CRATE_BUNDLE_ID": "local.cratetest.TheCrate",
               "CRATE_ARCHS": platform.machine()}
        return subprocess.run(["/bin/zsh", os.path.join(MAC, "release.sh")], env=env, capture_output=True, text=True,
                              timeout=900)

    def test_a_release_is_signed_and_checked(self):
        r = self.release(901, self.public)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertIn("Not published", r.stdout)
        d = os.path.join(self.tmp, "1.0.901")
        with open(os.path.join(d, "appcast.xml")) as f:
            feed = f.read()
        self.assertIn('url="http://127.0.0.1:8798/TheCrate-1.0.901.zip"', feed)
        self.assertIn("sparkle:edSignature=", feed)
        self.assertTrue(os.path.exists(os.path.join(d, "TheCrate.dmg")))
        r = self.release(902, self.other)  # the app holds a different key than the one signing
        self.assertEqual(r.returncode, 1)
        self.assertIn("doesn't match the key inside the app", r.stderr)


@unittest.skipUnless(os.environ.get("CRATE_BUILD_TEST") == "1", "set CRATE_BUILD_TEST=1 to build the app (downloads)")
class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        arch = "arm64" if platform.machine() == "arm64" else "x86_64"
        r = subprocess.run(["/bin/zsh", os.path.join(MAC, "build-app.sh")], env={**os.environ, "CRATE_ARCHS": arch},
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "crate")
        self.env = {**os.environ, "CRATE_HOME": self.home, "CRATE_PORT": "4794", "HOME": self.tmp, "CRATE_NO_TOOLS": "1", "CRATE_NO_GATE": "1",
                    "REKORDBOX_DB": os.path.join(self.tmp, "none.db"),
                    "REKORDBOX_APP": os.path.join(self.tmp, "none")}

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_signed_and_described(self):
        self.assertEqual(subprocess.run(["codesign", "--verify", "--strict", "--deep", APP]).returncode, 0)
        info = os.path.join(APP, "Contents", "Info.plist")
        self.assertEqual(subprocess.run(["plutil", "-lint", "-s", info]).returncode, 0)
        with open(info) as f:
            plist = f.read()
        for want in ("<string>thecrate</string>", "<key>LSUIElement</key><true/>", "com.thecrate.TheCrate"):
            self.assertIn(want, plist)
        with open(info, "rb") as f:
            info = plistlib.load(f)
        self.assertTrue(info["SUAutomaticallyUpdate"])  # updates install by themselves
        self.assertEqual(info["SUScheduledCheckInterval"], 3600)
        self.assertNotIn("NSAppTransportSecurity", info)  # plain http only in a local test build

    def test_the_code_inside_is_the_friends_app(self):
        code = os.path.join(APP, "Contents", "Resources", "crate")
        names = os.listdir(code)
        with open(os.path.join(code, "edition.json")) as f:
            self.assertEqual(json.load(f), {"app": True, "downloads": True})  # everything shows (Michael, Dec 15)
        for gone in ("install.sh", "uninstall.sh", "get.sh", "crate-helper.c"):  # the app installs itself
            self.assertNotIn(gone, names)
        self.assertFalse([n for n in names if n.startswith("test_")])
        for kept in ("app.py", "sync.sh", "usb.sh", "dj.py", "index.html", "edition.py", ".build-id", "ytdlp.sh",
                     "sockseek.sh", "soulseek.sh", "soulseek-share.sh", "soulseek-now.sh", "soulseek-login.sh", "liked.py",
                     "freedl.py", "slskshare.py", "searchname.py"):
            self.assertIn(kept, names)

    def test_updates_stay_off_without_a_feed(self):
        if os.environ.get("CRATE_FEED_URL"):
            self.skipTest("built with a feed")
        with open(os.path.join(APP, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
        self.assertEqual(info["SUFeedURL"], "")  # the launcher starts Sparkle only with a feed and a key

    def test_the_friends_disk_image(self):
        r = subprocess.run(["/bin/zsh", os.path.join(MAC, "sign.sh"), "--friends"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mnt = os.path.join(self.tmp, "mnt")
        os.makedirs(mnt)
        subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mnt,
                        os.path.join(MAC, "build", "The Crate.dmg")], check=True, capture_output=True)
        try:
            self.assertEqual(sorted(os.listdir(mnt)), ["Applications", "How to open The Crate.md", "The Crate.app"])
            self.assertEqual(os.readlink(os.path.join(mnt, "Applications")), "/Applications")
            app = os.path.join(mnt, "The Crate.app")
            self.assertEqual(subprocess.run(["codesign", "--verify", "--strict", "--deep", app]).returncode, 0)
            code = os.path.join(app, "Contents", "Resources", "crate")
            with open(os.path.join(code, "edition.json")) as f:
                self.assertEqual(json.load(f), {"app": True, "downloads": True})
            for f in ("soulseek.sh", "sockseek.sh", "ytdlp.sh"):
                self.assertTrue(os.path.exists(os.path.join(code, f)), f)
        finally:
            subprocess.run(["hdiutil", "detach", mnt], capture_output=True)

    def start(self):
        p = subprocess.Popen([os.path.join(APP, "Contents", "MacOS", "The Crate"), "app"], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: p.poll() is None and self.end(p))  # never left running after a failed test
        t0 = time.time()
        while time.time() - t0 < 60:
            try:
                with urllib.request.urlopen("http://127.0.0.1:4794/api/state", timeout=10) as r:
                    return p, json.load(r)
            except (urllib.error.URLError, OSError):  # (refused while it starts, or slow on a busy Mac)
                time.sleep(0.2)
        self.fail("the page didn't start")

    def end(self, p):
        """The app and the page it started, stopped."""
        child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        p.kill()
        p.wait(timeout=15)
        for c in child:
            subprocess.run(["kill", c], capture_output=True)

    def stop(self, p):
        child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=15)
        for c in child:  # the page went with it
            self.assertNotEqual(subprocess.run(["kill", "-0", c], capture_output=True).returncode, 0)

    def test_the_page_runs_on_its_own_python(self):
        p, state = self.start()
        try:
            self.assertEqual(state["edition"], {"app": True, "downloads": True})
            with open(os.path.join(self.home, ".build-id")) as f:  # the version, from the app, never git
                self.assertEqual(state["version"], f.read().strip())
            self.assertEqual(state["fdaName"], "The Crate")
            self.assertTrue(state["helper"])  # Full Disk Access goes to this app (the launcher says where it is)
            child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()[0]
            cmd = subprocess.run(["ps", "-o", "command=", "-p", child], capture_output=True, text=True).stdout
            self.assertIn("/Contents/Resources/python-", cmd)
        finally:
            self.stop(p)

    def test_code_changed_in_the_folder_is_put_back_and_stray_code_moved_aside(self):
        p, _ = self.start()
        self.stop(p)
        with open(os.path.join(self.home, "app.py"), "a") as f:  # same version, its code changed there
            f.write("# changed\n")
        with open(os.path.join(self.home, "json.py"), "w") as f:  # a module that would shadow the real one
            f.write("raise SystemExit('ran')\n")
        os.makedirs(os.path.join(self.home, "__pycache__"))
        with open(os.path.join(self.home, "my-notes.txt"), "w") as f:  # not code: stays
            f.write("mine\n")
        p, state = self.start()
        self.stop(p)
        with open(os.path.join(self.home, "app.py")) as f:
            self.assertNotIn("# changed", f.read())
        names = os.listdir(self.home)
        self.assertNotIn("json.py", names)
        self.assertNotIn("__pycache__", names)  # and none written (PYTHONDONTWRITEBYTECODE)
        self.assertIn("my-notes.txt", names)
        old = os.path.join(self.home, "Old code")
        self.assertTrue([d for d in os.listdir(old) if os.path.exists(os.path.join(old, d, "json.py"))])

    def test_a_new_version_replaces_code_never_records(self):
        p, _ = self.start()
        self.stop(p)
        with open(os.path.join(self.home, "playlist.txt"), "w") as f:  # one of the user's own records
            f.write("mine\n")
        with open(os.path.join(self.home, "app.py"), "a") as f:  # an older version's code
            f.write("# old\n")
        with open(os.path.join(self.home, ".build-id"), "w") as f:
            f.write("older")
        p, _ = self.start()
        self.stop(p)
        with open(os.path.join(self.home, "playlist.txt")) as f:
            self.assertEqual(f.read(), "mine\n")
        with open(os.path.join(self.home, "app.py")) as f:
            self.assertNotIn("# old\n", f.read())
        with open(os.path.join(APP, "Contents", "Resources", "crate", ".build-id")) as a, \
                open(os.path.join(self.home, ".build-id")) as b:
            self.assertEqual(a.read(), b.read())


if __name__ == "__main__":
    unittest.main()
