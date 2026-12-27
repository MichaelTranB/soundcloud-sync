"""Checks for the SoundCloud sign-in status on the main page (app.py): what each log says, which answer is newest,
the check the page asks for (also during a sync), the signed-in profile found by itself, and one status for the
banner and the sign-in chip.

    python3 -m unittest test_signin

Temp folders only. yt-dlp never runs (ask_soundcloud is a stand-in), no browser's cookies are read, no sync starts."""
import os, shutil, tempfile, time, unittest
from unittest import mock

import app

# What yt-dlp prints, as the sync (last-run.log) and the page's check (ask_soundcloud, -v) see it.
SIGNED_IN = ("Extracting cookies from chrome\nExtracted 595 cookies from chrome\n"
             "[soundcloud] Verifying login token...\n[soundcloud:set] Extracting URL: https://soundcloud.com/a/sets/b\n")
RAN_OUT = ("Extracting cookies from chrome\nExtracted 588 cookies from chrome\n[soundcloud] Verifying login token...\n"
           "WARNING: [soundcloud] Provided authorization token is invalid. Continuing as guest\n")
NO_SIGNIN = ("Extracting cookies from chrome\nExtracted 595 cookies from chrome\n"
             "[soundcloud:set] Extracting URL: https://soundcloud.com/a/sets/b\n[download] Downloading item 2 of 40\n")
NO_BROWSER = "[soundcloud:set] Extracting URL: https://soundcloud.com/a/sets/b\n[download] Downloading item 1 of 40\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.write("playlist.txt", "https://soundcloud.com/a/sets/b")
        self.write("browser.txt", "chrome")
        self.started = []
        self.phase = ""
        for p in (mock.patch.object(app, "DIR", self.dir),
                  mock.patch.object(app, "LOGIN_FILE", os.path.join(self.dir, ".signin-check.json")),
                  mock.patch.dict(app._login, {"at": 0.0, "started": 0.0, "for_ask": False, "state": "",
                                               "profile": "", "busy": False, "soon": 0.0, "asked": 0.0,
                                               "again": False, "resynced": 0.0}),
                  mock.patch.object(app, "sign_in_status", lambda b: "ok"),
                  mock.patch.object(app, "sync_phase", lambda: self.phase),
                  mock.patch.object(app, "sync_running", lambda: bool(self.phase)),
                  mock.patch.object(app.subprocess, "Popen", lambda cmd, **k: self.started.append(cmd))):
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, text, at=None):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        if at is not None:
            os.utime(path, (at, at))

    def synced(self, log, read_at, still=None):
        """A sync that read the sign-in at read_at (sync.sh empties signin.log then) and wrote its log until still."""
        self.write("signin.log", "", read_at)
        self.write("last-run.log", log, still or read_at)


class WhatTheLogSays(Base):
    def test_each_case(self):
        self.assertEqual(app.login_seen(SIGNED_IN), "ok")
        self.assertEqual(app.login_seen(RAN_OUT), "invalid")
        self.assertEqual(app.login_seen(NO_SIGNIN), "none")
        self.assertEqual(app.login_seen(NO_BROWSER), "")

    def test_banner_and_chip_from_the_log(self):
        for log, status, banner in ((SIGNED_IN, "ok", ""), (RAN_OUT, "invalid", "SoundCloud sign-in ran out in Chrome"),
                                    (NO_SIGNIN, "none", "Not signed in to SoundCloud in Chrome"), (NO_BROWSER, "", "")):
            self.synced(log, time.time() - 60)
            self.assertEqual(app.sc_status(), status, log)
            self.assertTrue(app.problem().startswith(banner) and bool(app.problem()) == bool(banner), log)

    def test_not_needed_for_spotify(self):
        self.write("playlist.txt", "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")
        self.synced(NO_SIGNIN, time.time() - 60)
        self.assertEqual(app.sc_status(), "")
        self.assertEqual(app.problem(), "")


class Newest(Base):
    def test_check_after_the_sync_read_the_signin_wins_while_its_log_keeps_growing(self):
        # The case of Dec 15: the sync read Chrome at 18:33 (no sign-in yet), he signed in, the page's check at
        # 18:35 saw it, and the sync's log kept growing till 18:40. The check wins: the banner goes.
        now = time.time()
        self.synced(NO_SIGNIN, now - 420, still=now)
        app._login.update(at=now - 300, state="ok")
        self.assertEqual(app.login_state(), "ok")
        self.assertEqual(app.sc_status(), "ok")
        self.assertEqual(app.problem(), "")

    def test_a_sync_that_read_the_signin_after_the_check_wins(self):
        now = time.time()
        app._login.update(at=now - 600, state="ok")
        self.synced(RAN_OUT, now - 60)
        self.assertEqual(app.sc_status(), "invalid")

    def test_without_signin_log_the_sync_log_counts(self):
        now = time.time()
        self.write("last-run.log", NO_SIGNIN, now - 60)
        app._login.update(at=now - 120, state="ok")
        self.assertEqual(app.sc_status(), "none")
        app._login.update(at=now - 10)
        self.assertEqual(app.sc_status(), "ok")


class Checking(Base):
    def setUp(self):
        super().setUp()
        self.checks = []
        self.answer = None  # None: the check is still running; else what it finds, and it ends as the real one does
        def check(b):
            self.checks.append(b)
            if self.answer is not None:
                self.finish(self.answer)
        p = mock.patch.object(app, "sign_in_check", check)
        p.start()
        self.addCleanup(p.stop)

    def finish(self, state):
        app._login.update(state=state, at=time.time(), busy=False)

    def test_sign_in_pressed_during_a_sync_checks_at_once_and_says_checking(self):
        self.phase = "soundcloud"
        self.synced(NO_SIGNIN, time.time() - 30)
        app._login.update(at=time.time() - 25, state="none")
        app.watch_login(None)
        self.assertEqual(self.checks, [], "no check of its own while the sync asks SoundCloud")
        app.ask_signin()
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])
        self.assertEqual(app.sc_status(), "checking")
        self.assertEqual(app.problem(), "Checking your SoundCloud sign-in…")

    def test_checking_ends_with_the_answer(self):
        self.synced(NO_SIGNIN, time.time() - 30)
        app.ask_signin()
        time.sleep(0.05)
        self.assertEqual(app.sc_status(), "checking")
        self.finish("ok")
        self.assertEqual(app.sc_status(), "ok")
        self.assertEqual(app.problem(), "")
        app._login.update(state="none", at=time.time())  # a later check says the sign-in is gone
        self.assertEqual(app.sc_status(), "none")
        self.assertTrue(app.problem().startswith("Not signed in to SoundCloud in Chrome"))

    def test_a_background_check_never_hides_not_signed_in(self):
        self.synced(NO_SIGNIN, time.time() - 600)
        app._login.update(at=time.time() - 121, state="none")
        app.watch_login(None)
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])
        self.assertTrue(app._login["busy"])
        self.assertEqual(app.sc_status(), "none")
        self.assertTrue(app.problem().startswith("Not signed in to SoundCloud in Chrome"))

    def test_a_check_from_before_he_came_back_does_not_end_checking(self):
        # Sign in pressed: a check starts at once, before he has signed in. He signs in and comes back (focus) while
        # it runs; its "none" must not end Checking, and a new check follows at once.
        self.synced(NO_SIGNIN, time.time() - 600)
        app.ask_signin()
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])
        app._login["started"] -= 20  # it has been running a while
        app.ask_signin()  # back in front
        self.assertEqual(self.checks, ["chrome"], "one check at a time")
        self.finish("none")
        self.assertEqual(app.sc_status(), "checking")
        self.answer = "ok"
        app.watch_login(None)  # the page's next poll
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome", "chrome"])
        self.assertEqual(app.sc_status(), "ok")

    def test_coming_back_often_asks_at_most_every_ten_seconds(self):
        self.synced(NO_SIGNIN, time.time() - 600)
        self.answer = "none"
        for _ in range(5):
            app.ask_signin()
            time.sleep(0.02)
        self.assertEqual(self.checks, ["chrome"])
        app._login.update(started=time.time() - 11, at=time.time() - 11)
        app.ask_signin()
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome", "chrome"])

    def test_two_threads_start_one_check(self):
        import threading
        self.synced(NO_SIGNIN, time.time() - 600)
        app._login["asked"] = time.time()
        go = threading.Barrier(8)
        def poll():
            go.wait()
            app.watch_login(None)
        threads = [threading.Thread(target=poll) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])

    def test_a_check_that_never_starts_stops_saying_checking(self):
        self.synced(NO_SIGNIN, time.time() - 600)
        app._login.update(asked=time.time() - 121)
        self.assertEqual(app.sc_status(), "none")

    def test_page_asks_rest_ten_seconds_during_a_sync(self):
        self.phase = "soundcloud"
        self.synced(NO_SIGNIN, time.time() - 30)
        app._login.update(started=time.time() - 5, at=time.time() - 3, state="none")
        app.ask_signin()
        self.assertEqual(self.checks, [])
        self.assertEqual(app.sc_status(), "checking")
        app._login.update(started=time.time() - 12, at=time.time() - 11)
        app.watch_login(None)
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])

    def test_closely_for_five_minutes_outside_a_sync(self):
        self.synced(NO_SIGNIN, time.time() - 600)
        app._login.update(at=time.time() - 16, state="none", soon=time.time() + 200)
        app.watch_login(None)
        time.sleep(0.05)
        self.assertEqual(self.checks, ["chrome"])

    def test_no_check_once_signed_in(self):
        self.synced(SIGNED_IN, time.time() - 600)
        app.ask_signin()
        self.assertEqual(self.checks, [])
        self.assertEqual(app.sc_status(), "ok")


class FindsTheProfile(Base):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.dir, "Chrome")
        for d in ("Default", "Profile 1", "Profile 2", "System Profile"):
            os.makedirs(os.path.join(self.root, d))
            open(os.path.join(self.root, d, "Cookies"), "w").close()
        with open(os.path.join(self.root, "Local State"), "w") as f:
            f.write('{"profile": {"info_cache": {"Default": {"name": "Person 1"}, "Profile 1": {"name": "Work"},'
                    ' "Profile 2": {"name": "Michael"}}}}')
        self.asked = []
        p = mock.patch.dict(app.COOKIE_DIRS, {"chrome": self.root})
        p.start()
        self.addCleanup(p.stop)
        self.write(".playlist", "123 https://soundcloud.com/a/track")

    def answer(self, signed):
        def ask(arg, url, extra=()):
            self.asked.append(arg)
            folder = os.path.join(self.root, arg.partition(":")[2] or "Default")
            return ("ok" if os.path.basename(folder) == signed else "none"), folder
        return mock.patch.object(app, "ask_soundcloud", ask)

    def test_signed_in_on_another_profile_is_found_and_kept(self):
        self.write("profile.txt", "chrome:Default")
        with self.answer("Profile 2"):
            app.sign_in_check("chrome")
        self.assertEqual(self.asked, ["chrome:Default", "chrome:Profile 1", "chrome:Profile 2"])
        self.assertEqual(app.read("profile.txt"), "chrome:Profile 2")
        self.assertEqual((app._login["state"], app._login["profile"]), ("ok", "Michael"))
        self.assertEqual(app.cookie_arg("chrome"), "chrome:Profile 2")

    def test_signed_in_nowhere_stays_not_signed_in(self):
        with self.answer(""):
            app.sign_in_check("chrome")
        self.assertEqual(app._login["state"], "none")
        self.assertFalse(app._login["busy"])
        self.assertEqual(app.read("profile.txt"), "")


class SyncAgain(Base):
    def test_signed_in_after_a_sync_without_it_syncs_once_more_when_it_ends(self):
        self.phase = "soundcloud"
        self.synced(NO_SIGNIN, time.time() - 120)
        with mock.patch.object(app, "ask_soundcloud", lambda a, u, e=(): ("ok", "")):
            self.write(".playlist", "123 https://soundcloud.com/a/track")
            app.sign_in_check("chrome")
        self.assertTrue(app._login["again"])
        app.resync()
        self.assertEqual(self.started, [], "not while the sync runs")
        self.phase = ""
        app.resync()
        app.resync()
        self.assertEqual(self.started, [app.low([os.path.join(self.dir, "sync.sh")])])

    def test_a_sync_that_logs_invalid_again_does_not_start_another(self):
        # A signed-in sync can still log "authorization token is invalid" (a 403 on its retry pass): one resync, not
        # one after another.
        with mock.patch.object(app, "ask_soundcloud", lambda a, u, e=(): ("ok", "")):
            self.write(".playlist", "123 https://soundcloud.com/a/track")
            self.synced(NO_SIGNIN, time.time() - 120)
            app.sign_in_check("chrome")
            app.resync()
            self.synced(RAN_OUT, time.time() - 60)
            app._login["at"] = 0.0
            app.sign_in_check("chrome")
            app.resync()
        self.assertEqual(len(self.started), 1)

    def test_not_for_a_spotify_playlist(self):
        app._login["again"] = True
        self.synced(NO_SIGNIN, time.time() - 120)
        app.resync("spotify")
        self.assertEqual(self.started, [])

    def test_not_when_the_newest_sync_had_the_signin(self):
        app._login["again"] = True
        self.synced(SIGNED_IN, time.time() - 5)
        app.resync()
        self.assertEqual(self.started, [])

    def test_not_after_a_signed_in_sync(self):
        self.synced(SIGNED_IN, time.time() - 120)
        with mock.patch.object(app, "ask_soundcloud", lambda a, u, e=(): ("ok", "")):
            self.write(".playlist", "123 https://soundcloud.com/a/track")
            app.sign_in_check("chrome")
        self.assertFalse(app._login["again"])


if __name__ == "__main__":
    unittest.main()
