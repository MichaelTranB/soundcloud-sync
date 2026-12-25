"""Soulseek sharing while The Crate is open, and how Soulseek treats the account (slskshare.py, soulseek.sh).

Without slskd or a Soulseek account: a stand-in slskd (a shell script) and a stand-in of its web API. With
CRATE_SLSKD=<path to slskd> the real slskd is also run against a pretend Soulseek server on this Mac (no account,
no password, nothing sent to Soulseek)."""
import hashlib, io, json, os, re, shutil, socket, struct, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

import dj, slskshare

HERE = os.path.dirname(os.path.abspath(__file__))
open_ = open

# What sockseek writes when people turn a download away (names made up).
RUN_LOG = r"""[soulseek] Logging in as someone..
[info] [jobs] [1] SongJob: searching: Artist - Song
[warn] [jobs] [1] SongJob: download attempt failed: Artist - Song: peerA\..\Music\Artist - Song.mp3
    TransferRejectedException: Transfer rejected: File not shared.
 ---> Soulseek.TransferRejectedException: Transfer rejected: File not shared.
[warn] [jobs] [1] SongJob: download attempt failed: Artist - Song: peerB\..\Music\Artist - Song.flac
    TransferRejectedException: Transfer rejected: Banned (share something first)
[warn] [jobs] [1] SongJob: download attempt failed: Artist - Song: peerC\..\Music\Artist - Song.mp3
    TransferRejectedException: Transfer rejected: File not shared.
[warn] [jobs] [1] SongJob: download attempt failed: Artist - Song: peerD\..\Music\Artist - Song.mp3
    TransferRejectedException: File read error.
[info] [jobs] [1] SongJob: succeeded: Artist - Song
"""
# slskd 0.26.2 with no internet (what it says, word for word, when the server's name can't be looked up).
NO_INTERNET = ("[01:06:23 ERR] Failed to reconnect: Failed to resolve address 'vps.slsknet.org': nodename nor "
               "servname provided, or not known\n[01:06:23 INF] Waiting about a second before attempting to reconnect\n")
TIMED_OUT = ("[error] [soulseek] Initial Soulseek login failed. Reconnection will be attempted automatically in the "
             "background: Soulseek.ConnectionException: Soulseek login failed: The wait timed out after 5000 "
             "milliseconds\n")


class Account(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def test_people_who_turned_you_away_are_counted_once_each(self):
        run = slskshare.read_run(RUN_LOG)
        self.assertEqual(run["turnedAway"], 3)  # peerA, peerB, peerC; a file read error isn't about sharing
        self.assertEqual(run["refused"], {"File not shared.": 2, "Banned (share something first)": 1,
                                          "File read error.": 1})
        self.assertEqual(run["login"], "ok")

    def test_a_song_or_file_named_like_a_refusal_is_not_one(self):
        log = RUN_LOG + "\nSongJob: succeeded: Artist - Wrong Password.mp3\nUpload of Kicked from server.flac\n"
        self.assertEqual(slskshare.read_run(log)["login"], "ok")
        self.assertEqual(slskshare.auth_text("Searching: Wrong Password\nThe server rejected login attempt: "
                                             "INVALIDPASS"), "The server rejected login attempt: INVALIDPASS")

    def test_sign_in_answers(self):
        self.assertEqual(slskshare.read_run("Logging in as x..\nThe server rejected login attempt: INVALIDPASS")
                         ["login"], "refused")
        self.assertEqual(slskshare.read_run("Logging in as x..\n" + TIMED_OUT)["login"], "noanswer")
        self.assertEqual(slskshare.read_run("Logging in as x..\nFailed to connect to 1.2.3.4:2271: Connection "
                                            "refused")["login"], "offline")
        self.assertEqual(slskshare.read_run(NO_INTERNET)["login"], "offline")
        self.assertEqual(slskshare.read_run(NO_INTERNET + TIMED_OUT)["login"], "offline")
        self.assertEqual(slskshare.read_run("Kicked from server.")["login"], "kicked")
        # A first sign-in that timed out, then got in on sockseek's own retry, is fine.
        self.assertEqual(slskshare.read_run(TIMED_OUT + RUN_LOG)["login"], "ok")

    def test_a_server_turning_everyone_away_is_not_a_wrong_password(self):
        for why in ("SVRFULL", "SVRPRIVATE", "INVALIDVERSION"):
            log = f"Logging in as x..\nThe server rejected login attempt: {why}"
            self.assertEqual(slskshare.read_run(log)["login"], "offline", why)
            self.assertFalse(slskshare.refused(log), why)
        self.assertTrue(slskshare.refused("The server rejected login attempt: SVRFULL\n"
                                          "The server rejected login attempt: INVALIDPASS"))

    def test_the_page_says_blocked_only_after_two_unanswered_sign_ins(self):
        slskshare.note(self.dir, {"login": "noanswer"})
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        slskshare.note(self.dir, {"login": "noanswer"}, "share")
        self.assertEqual(slskshare.account(self.dir)["signin"], "blocked")
        slskshare.note(self.dir, {"login": "ok"}, "signin")
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        slskshare.note(self.dir, {"login": "refused"}, "share")
        self.assertEqual(slskshare.account(self.dir)["signin"], "refused")

    def test_no_internet_is_never_blocked(self):
        for _ in range(3):
            slskshare.note(self.dir, {"login": "offline"}, "share")
            slskshare.note(self.dir, {"login": slskshare.read_run(NO_INTERNET)["login"]})
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        # A sign-in that timed out is "no answer" only while Soulseek's server can be reached.
        with open(os.path.join(self.dir, "run.log"), "w") as f:
            f.write("Logging in as x..\n" + TIMED_OUT)
        with mock.patch.object(slskshare, "reachable", lambda *a, **k: False):
            for _ in range(2):
                slskshare.record(self.dir, ["run.log"])
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        with mock.patch.object(slskshare, "reachable", lambda *a, **k: True):
            for _ in range(2):
                slskshare.record(self.dir, ["run.log"])
        self.assertEqual(slskshare.account(self.dir)["signin"], "blocked")

    def test_reachable_is_the_server_taking_a_connection(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        self.assertTrue(slskshare.reachable(("127.0.0.1", port), timeout=2))
        srv.close()
        self.assertFalse(slskshare.reachable(("127.0.0.1", port), timeout=2))
        def no_dns(*a, **k):
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        with mock.patch.object(slskshare.socket, "create_connection", no_dns):  # no internet: the name won't look up
            self.assertFalse(slskshare.reachable())

    def test_turned_away_shows_from_three_people_in_the_last_search(self):
        slskshare.note(self.dir, {"turnedAway": 2, "login": "ok"})
        self.assertEqual(slskshare.account(self.dir)["turnedAway"], 0)
        slskshare.note(self.dir, {"turnedAway": 14, "login": "ok"})
        slskshare.note(self.dir, {"login": "ok"}, "share")  # sharing's own notes don't hide it
        self.assertEqual(slskshare.account(self.dir)["turnedAway"], 14)

    def test_only_the_last_runs_are_kept(self):
        for i in range(slskshare.RUNS + 5):
            slskshare.note(self.dir, {"login": "ok", "n": i})
        with open(os.path.join(self.dir, slskshare.ACCOUNT)) as f:
            runs = json.load(f)["runs"]
        self.assertEqual(len(runs), slskshare.RUNS)
        self.assertEqual(runs[-1]["n"], slskshare.RUNS + 4)

    def test_record_after_a_run(self):
        with open(os.path.join(self.dir, "soulseek-run.log"), "w") as f:
            f.write(RUN_LOG)
        r = subprocess.run([sys.executable, os.path.join(HERE, "slskshare.py"), "record", self.dir,
                            "soulseek-run.log", "not-there.log"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3 people turned your downloads away", r.stdout)
        self.assertNotIn("PROBLEM", r.stdout)
        self.assertEqual(slskshare.account(self.dir)["turnedAway"], 3)


class Settings(unittest.TestCase):
    def test_only_the_music_folder_and_only_songs(self):
        m = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, m)
        for d in ("Mr.Oizo", "Sub/Deeper", "Flat (Beat) [x]", ".sockseek-staging"):
            os.makedirs(os.path.join(m, d))
        c = slskshare.config(m, "/Users/x/crate/.slskd")
        self.assertEqual(c["shares"]["directories"], [m])
        self.assertEqual(c["transfers"]["upload"]["slots"], 2)
        # slskd's own daily limit (its MiB, per person in 0.26.2) as a second stop: never more than the day's cap
        mb = c["transfers"]["upload"]["limits"]["daily"]["megabytes"]
        self.assertTrue(0 < mb * 2**20 <= slskshare.limit(slskshare.DAILY))
        # Every number whole: slskd ends at once on "4593.0" (Dec 24: sharing had never started).
        def numbers(x):
            for v in x.values() if isinstance(x, dict) else x if isinstance(x, list) else ():
                yield from numbers(v)
            if isinstance(x, (int, float)):
                yield x
        for n in numbers(json.loads(json.dumps(c))):
            self.assertIsInstance(n, int)
        self.assertTrue(c["transfers"]["upload"]["speed_limit"] > 0)
        self.assertFalse(c["remote_configuration"])
        self.assertFalse(c["remote_file_management"])
        # slskd tries each filter on every folder's and every file's whole path, ignoring case.
        left_out = lambda p: any(re.search(f, p, re.I) for f in c["shares"]["filters"])
        for p in ("", "/Mr.Oizo", "/Sub", "/Sub/Deeper", "/Flat (Beat) [x]",  # folders, a dot in the name or not
                  "/a.mp3", "/Sub/b.FLAC", "/c.wav", "/d.aiff", "/e.m4a", "/Sub/Deeper/f.aif", "/Mr.Oizo/g.mp3",
                  "/Flat (Beat) [x]/h.flac"):
            self.assertFalse(left_out(m + p), p)
        for p in ("/.sockseek-staging", "/.sockseek-staging/x.mp3", "/.index.sldl", "/To Buy.txt", "/cover.jpg",
                  "/d.mp3.incomplete", "/Icon\r", "/Sub/.hidden", "/README", "/Mr.Oizo/notes",  # no extension
                  "/New.Folder"):  # (a folder made after slskd started: shared from its next start)
            self.assertTrue(left_out(m + p), p)

    def test_sharing_is_on_unless_turned_off(self):
        self.assertIs(dj.DEFAULTS["share"], True)
        self.assertIs(dj.DEFAULTS["shareSeen"], False)

    def test_soulseek_sh_stays_under_the_search_limit_and_pauses_sharing(self):
        with open(os.path.join(HERE, "soulseek.sh")) as f:
            sh = f.read()
        self.assertIn("--searches-per-time 34", sh)
        self.assertIn('--searches-renew-time "$WINDOW"', sh)
        self.assertIn("WINDOW=${SLSK_WINDOW:-220}", sh)
        self.assertIn("--concurrent-searches 2", sh)
        self.assertIn('slskshare.py" claim "$DIR" $$', sh)
        self.assertIn('slskshare.py" unclaim "$DIR" $$', sh)
        self.assertNotIn('"$DIR/.soulseek-busy"', sh)  # (taken and removed only through claim and unclaim)
        self.assertIn('slskshare.py" pause "$DIR" $$', sh)
        self.assertIn("slskshare.py\" record", sh)

    def test_soulseek_login_sh_pauses_sharing_and_keeps_the_password_off_the_command_line(self):
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            sh = f.read()
        self.assertNotIn("--pass", sh)
        self.assertNotIn("--user", sh)
        self.assertIn('--config "$CONF"', sh)
        self.assertIn('slskshare.py" claim "$DIR" $$', sh)
        self.assertIn('slskshare.py" unclaim "$DIR" $$', sh)
        self.assertNotIn('"$DIR/.soulseek-busy"', sh)  # (taken and removed only through claim and unclaim)
        self.assertIn('slskshare.py" pause "$DIR" $$', sh)
        self.assertLess(sh.index("slskshare.py\" pause"), sh.index('OUT="$("$SOCKSEEK"'))


def holder(test, name="soulseek.sh"):
    """A live process that ps shows as `name` (one that may hold BUSY), ended after the test."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", name])
    test.addCleanup(p.wait)
    test.addCleanup(p.kill)
    return p


KEYCHAIN = slskshare.keychain  # (the real one: Sharing's setUp puts a stand-in in its place)


class Sharing(unittest.TestCase):
    """The Sharer with a stand-in slskd (a script that says a line and waits) and a stand-in web API."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.music = os.path.join(self.dir, "Music")
        os.makedirs(self.music)
        self.bin = os.path.join(self.dir, "bin", "slskd")
        self.stub()
        self.creds = ("someone", "pw-for-test")
        self.reach = True  # Soulseek's server can be reached (never asked for real here)
        self.home = os.path.join(self.dir, "home")  # (its Trash: never the real one)
        os.makedirs(self.home)
        for p in (mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(self.home, ".Trash")),
                  mock.patch.object(slskshare, "keychain", lambda: self.creds),
                  mock.patch.object(slskshare, "reachable", lambda *a, **k: self.reach),
                  mock.patch.object(slskshare.Sharer, "api", lambda s, path: self.answer(path))):
            p.start()
            self.addCleanup(p.stop)
        self.logged_in, self.want, self.uploads = False, True, []
        self.sh = self.sharer()

    def sharer(self, **kw):
        sh = slskshare.Sharer(self.dir, self.music, lambda: self.want, binary=self.bin, tick=0.1, **kw)
        self.addCleanup(sh.stop)
        return sh

    def stub(self, say="", exits=False):
        os.makedirs(os.path.dirname(self.bin), exist_ok=True)
        with open(self.bin, "w") as f:
            f.write("#!/bin/sh\n" + (f"echo '{say}'\n" if say else "") + ("exit 1\n" if exits else "exec sleep 300\n"))
        os.chmod(self.bin, 0o755)

    def answer(self, path):
        if path == "server":
            return {"isLoggedIn": self.logged_in}
        if path == "shares":
            return {"local": [{"id": "x", "directories": 4, "files": 120}]}
        if path == "transfers/uploads":  # (slskd's shape: by person, then folder)
            return [{"username": "peer", "directories": [{"directory": "Music", "fileCount": len(self.uploads),
                     "files": [{"id": i, "bytesTransferred": n, "size": 10**9, "state": "InProgress"}
                               for i, n in self.uploads]}]}]
        return None

    def settle(self):
        time.sleep(0.3)  # the stand-in says its line
        self.sh.step()

    def go(self):
        """Lets the next start happen now (the wait between starts is the backoff, tested on its own)."""
        self.sh.not_before = 0

    def test_starts_shares_and_stops(self):
        on = [True]
        self.sh = self.sharer(on=lambda: on[0])  # (sharing on; want() says whether it shares right now)
        self.song("a.mp3")
        self.approve("a.mp3")
        self.sh.step()
        self.assertTrue(self.sh.running())
        pid = self.sh.proc.pid
        with open(os.path.join(self.dir, slskshare.PIDF)) as f:
            self.assertEqual(int(f.read()), pid)
        with open(os.path.join(self.dir, slskshare.HOME, "slskd.yml")) as f:
            conf = json.load(f)
        self.assertEqual(conf["shares"]["directories"], [self.sh.share])  # (the safety-checked songs: links())
        self.assertNotIn("pw-for-test", json.dumps(conf))  # the password goes in slskd's environment only
        self.assertEqual(os.stat(os.path.join(self.dir, slskshare.HOME)).st_mode & 0o777, 0o700)
        self.logged_in = True
        self.sh.step()
        self.assertEqual(self.sh.state["state"], "sharing")
        self.assertEqual(self.sh.state["files"], 120)
        self.assertEqual(slskshare.counts(self.dir), "120 4")
        self.want = False
        self.sh.step()
        self.assertFalse(slskshare._alive(pid))
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.PIDF)))
        self.assertEqual(slskshare.status(self.dir, False)["state"], "off")
        self.assertEqual(slskshare.counts(self.dir), "120 4")  # still told to the server while paused
        on[0] = False  # sharing turned off: the share folder emptied, and nothing told to the server any more
        self.sh.step()
        self.assertEqual(slskshare.counts(self.dir), "")
        self.assertNotIn("shared", slskshare._load(os.path.join(self.dir, slskshare.STATE), {}))

    def test_pauses_while_soulseek_searches_then_carries_on(self):
        self.sh.step()
        self.assertTrue(self.sh.running())
        with open(os.path.join(self.dir, slskshare.BUSY), "w") as f:
            f.write(str(os.getpid()))
        self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertEqual(self.sh.state["state"], "paused")
        self.go()
        self.sh.step()
        self.assertFalse(self.sh.running())  # not while it searches
        os.remove(os.path.join(self.dir, slskshare.BUSY))
        self.go()
        self.sh.step()
        self.assertTrue(self.sh.running())

    def test_a_note_left_by_a_search_that_died_is_cleared(self):
        p = subprocess.Popen(["true"])
        p.wait()
        with open(os.path.join(self.dir, slskshare.BUSY), "w") as f:
            f.write(str(p.pid))
        self.assertEqual(slskshare.busy(self.dir), 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.BUSY)))

    def test_app_sign_in_check_holds_sharing(self):
        self.sh.step()
        self.sh.hold()
        self.assertFalse(self.sh.running())
        self.go()
        self.sh.step()
        self.assertFalse(self.sh.running())
        self.sh.release(changed=True)
        self.sh.not_before = 0
        self.sh.step()
        self.assertTrue(self.sh.running())

    def test_one_that_keeps_ending_is_said_as_a_problem(self):
        """Dec 24: it ended at every start for days, and the page said "trying again soon"."""
        self.stub(exits=True)
        said = []
        for _ in range(slskshare.KEEPS_FAILING):
            self.go()
            self.sh.step()
            for _ in range(100):
                if not self.sh.running():
                    break
                time.sleep(0.02)
            self.sh.step()
            said.append(self.sh.state["state"])
        self.assertEqual(said, ["waiting"] * (slskshare.KEEPS_FAILING - 1) + ["error"])
        self.assertGreater(self.sh.not_before, time.time() + slskshare.GAP - 5)  # (and still tried again later)

    def test_other_failures_are_not_counted_as_it_ending(self):
        """Two tries with no internet, then one end of its own: a wait, not a problem yet."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.sh._failed()
        self.go()
        self.sh.step()
        for _ in range(100):
            if not self.sh.running():
                break
            time.sleep(0.02)
        self.sh.step()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("waiting", 1))

    def ends_once(self):
        """It starts, and ends by itself."""
        self.go()
        self.sh.step()
        for _ in range(100):
            if not self.sh.running():
                break
            time.sleep(0.02)
        self.sh.step()

    def test_the_problem_is_said_again_after_a_search(self):
        """A search while it waited to try again left "a search is going" on the page, up to an hour after it ended."""
        self.stub(exits=True)
        for n, state in ((1, "waiting"), (slskshare.KEEPS_FAILING - 1, "error")):
            for _ in range(n):
                self.ends_once()
            again = self.sh.not_before
            with mock.patch.object(slskshare, "busy", return_value=1):
                self.sh.step()
                self.assertEqual(self.sh.state["state"], "paused")
            self.sh.step()
            self.assertEqual((self.sh.state["state"], self.sh.state["until"]), (state, int(again)))
            self.assertEqual(self.sh.not_before, again)  # (and it is tried again no sooner, and no later)
            self.assertFalse(self.sh.running())

    def test_a_start_that_never_ran_it_is_not_said_as_it_ending(self):
        """No sign-in saved any more, after it ended again and again: that is what the page says, turn after turn."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING):
            self.ends_once()
        self.assertEqual(self.sh.state["state"], "error")
        self.creds = ("", "")
        self.go()
        self.sh.step()
        said = self.sh.state["state"]
        self.assertNotIn(said, ("error", "waiting"))
        for _ in range(2):
            self.sh.step()
            self.assertEqual((self.sh.state["state"], self.sh.ends), (said, 0))

    def test_a_kick_between_two_ends_starts_the_count_again(self):
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.ends_once()
        self.stub("Disconnected from the Soulseek server: Kicked from server.")
        self.go()
        self.sh.step()
        self.settle()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("kicked", 0))
        self.assertGreaterEqual(self.sh.not_before - time.time(), slskshare.KICKED - 5)
        self.stub(exits=True)
        self.ends_once()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("waiting", 1))

    def test_one_that_signed_in_starts_the_count_again_whatever_stopped_it(self):
        """The day's limit reached as it signed in: it ran, so the endings before it aren't in a row with the next."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.ends_once()
        self.stub()
        self.logged_in = True
        self.go()
        self.sh.step()
        with mock.patch.object(self.sh, "count_uploads", return_value=slskshare.limit(self.sh.daily)):
            self.settle()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("capped", 0))
        self.stub(exits=True)
        with mock.patch.object(slskshare, "_tomorrow", return_value=0):
            self.ends_once()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("waiting", 1))

    def test_a_try_stopped_for_a_search_starts_the_count_again(self):
        """A search came while it was still signing in: it was stopped on purpose, so the endings before it aren't in a
        row with the next. One that came between two tries (nothing running) leaves the count as it was."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.ends_once()
        with mock.patch.object(slskshare, "busy", return_value=True):
            self.sh.step()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("paused", slskshare.KEEPS_FAILING - 1))
        self.stub()
        self.go()
        self.sh.step()
        self.assertTrue(self.sh.running())
        with mock.patch.object(slskshare, "busy", return_value=True):
            self.sh.step()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("paused", 0))
        self.stub(exits=True)
        self.ends_once()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("waiting", 1))

    def test_one_a_search_ended_itself_starts_the_count_again(self):
        """The loop hadn't stopped it within the search's wait, so pause() ended it: seen as ending by itself once the
        search was over, a third in a row, and the page said there was a problem."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.ends_once()
        for during in (True, False):  # (the loop answers again while the search goes on, or only once it is over)
            self.sh.ends = slskshare.KEEPS_FAILING - 1
            self.stub()
            self.go()
            self.sh.step()
            self.assertTrue(self.sh.running())
            threading.Thread(target=self.sh.proc.wait, daemon=True).start()  # (reaped as it ends, so it is seen gone)
            with mock.patch.object(slskshare, "_is_slskd", return_value=True):  # (the stand-in is a sleep by now)
                slskshare.pause(self.dir, os.getpid(), wait=0)
            self.assertFalse(self.sh.running())
            fails = self.sh.fails
            if during:
                self.sh.step()
                self.assertEqual(self.sh.state["state"], "paused")
            slskshare.unclaim(self.dir, os.getpid())
            self.sh.step()
            self.assertEqual((self.sh.state["state"], self.sh.ends, self.sh.fails), ("paused", 0, fails))
            self.assertLess(self.sh.not_before - time.time(), slskshare.GAP + 1)  # (tried again soon)
        self.stub(exits=True)
        self.ends_once()
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("waiting", 1))

    def test_one_a_search_ends_while_its_uploads_are_counted_starts_the_count_again(self):
        """The loop was already stopping it for the search, waiting to hear its last uploads, when pause() ended it."""
        self.stub()
        self.go()
        self.sh.step()
        self.assertTrue(self.sh.running())
        self.sh.ends = slskshare.KEEPS_FAILING - 1

        def ended():
            self.sh.proc.kill()
            self.sh.proc.wait(5)
        with mock.patch.object(self.sh, "count_uploads", side_effect=ended):
            self.sh.stop("paused")
        self.assertEqual((self.sh.state["state"], self.sh.ends), ("paused", 0))

    def test_one_an_earlier_run_left_and_this_one_ends_starts_the_count_again(self):
        """The Crate started again while slskd was still signing in, after others that ended by themselves: ending
        that one is on purpose, so the next to end by itself is the first in a row. The wait it had stays. One that
        was gone already leaves the count as it was."""
        self.stub(exits=True)
        for _ in range(slskshare.KEEPS_FAILING - 1):
            self.ends_once()
        with open(os.path.join(self.dir, slskshare.PIDF), "w") as f:
            f.write("999999")
        sh = self.sharer()
        sh.clear_stale()
        self.assertEqual(sh.ends, slskshare.KEEPS_FAILING - 1)
        left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", "slskd"])  # (as ps shows it)
        threading.Thread(target=left.wait, daemon=True).start()  # (reaped as it ends, so it is seen gone)
        self.addCleanup(lambda: left.poll() is None and left.kill())
        with open(os.path.join(self.dir, slskshare.PIDF), "w") as f:
            f.write(str(left.pid))
        time.sleep(0.2)  # (the stand-in is running as slskd)
        sh = self.sharer()
        waits = sh.not_before
        sh.clear_stale()
        self.assertEqual((sh.ends, sh.not_before), (0, waits))
        self.assertEqual(self.sharer().ends, 0)  # (kept, whatever ends The Crate next)

    def test_never_a_tight_loop(self):
        self.stub(exits=True)  # a slskd that ends at once, every time
        starts = []
        real = self.sh.start
        with mock.patch.object(self.sh, "start", lambda: starts.append(1) or real()):
            for _ in range(50):
                self.sh.step()
                time.sleep(0.01)
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.sh.state["state"], "waiting")
        self.assertGreaterEqual(self.sh.not_before - time.time(), slskshare.GAP - 5)
        waits = []
        for _ in range(4):  # each failure waits longer, never past an hour
            self.go()
            self.sh.step()
            time.sleep(0.2)
            self.sh.step()
            waits.append(self.sh.not_before - time.time())
        self.assertEqual(waits, sorted(waits))
        self.assertLessEqual(max(waits), 3600)

    def test_a_turned_down_sign_in_is_not_tried_again_until_it_changes(self):
        self.stub("Failed to reconnect: The server rejected login attempt: INVALIDPASS")
        self.sh.step()
        self.settle()
        self.assertEqual(self.sh.state["state"], "refused")
        self.assertEqual(slskshare.account(self.dir)["signin"], "refused")
        self.stub()
        for _ in range(3):
            self.go()
            self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertEqual(self.sh.state["state"], "refused")
        self.creds = ("someone", "a-new-one")
        self.go()
        self.sh.step()
        self.assertTrue(self.sh.running())

    def test_another_program_signing_in_waits_half_an_hour(self):
        self.stub("Disconnected from the Soulseek server: Kicked from server.")
        self.sh.step()
        self.settle()
        self.assertEqual(self.sh.state["state"], "kicked")
        self.assertGreaterEqual(self.sh.not_before - time.time(), slskshare.KICKED - 5)
        self.sh.step()
        self.assertFalse(self.sh.running())

    def test_no_internet_backs_off_and_never_says_blocked(self):
        self.stub(NO_INTERNET.splitlines()[0])  # slskd's own words with no internet
        with mock.patch.object(slskshare, "NO_ANSWER", 0):
            for _ in range(3):
                self.go()
                self.sh.step()
                self.settle()
                time.sleep(0.05)
                self.sh.step()
                self.assertEqual(self.sh.state["state"], "offline")
                self.assertGreater(self.sh.not_before - time.time(), 60)
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        self.stub()
        self.reach = False  # no word from slskd, and the server can't be reached: offline too
        with mock.patch.object(slskshare, "NO_ANSWER", 0):
            for _ in range(2):
                self.go()
                self.sh.step()
                time.sleep(0.05)
                self.sh.step()
                time.sleep(0.05)
                self.sh.step()
                self.assertEqual(self.sh.state["state"], "offline")
        self.assertEqual(slskshare.account(self.dir)["signin"], "")

    def test_no_answer_to_the_sign_in_backs_off_and_twice_says_blocked(self):
        with mock.patch.object(slskshare, "NO_ANSWER", 0):
            for _ in range(2):
                self.go()
                self.sh.step()
                self.assertTrue(self.sh.running())
                time.sleep(0.05)
                self.sh.step()  # signed out: noted
                time.sleep(0.05)
                self.sh.step()  # still signed out past NO_ANSWER: stopped
                self.assertEqual(self.sh.state["state"], "waiting")
                self.assertGreater(self.sh.not_before - time.time(), 60)
        self.assertEqual(slskshare.account(self.dir)["signin"], "blocked")

    def test_never_a_usb_or_without_a_sign_in(self):
        with mock.patch.object(os.path, "realpath", lambda p: "/Volumes/USB/Music" if p == self.music else p):
            self.sh.step()
        self.assertFalse(self.sh.running())
        self.creds = ("", "")
        self.go()
        self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertEqual(self.sh.state["state"], "off")

    def test_missing_slskd_is_installed_once_an_hour_and_never_under_the_lock(self):
        os.remove(self.bin)
        calls, free = [], []
        def install():  # the page's sign-in check (hold()) must not wait minutes for a download
            t = threading.Thread(target=lambda: free.append(self.sh.lock.acquire(timeout=1) and
                                                            (self.sh.lock.release() or True)))
            t.start()
            t.join()
            calls.append(1)
        self.sh.install = install
        self.sh.tick = 0.02
        t = threading.Thread(target=self.sh.run)
        t.start()
        time.sleep(0.5)  # many turns of the loop
        self.sh.done.set()
        t.join(5)
        self.assertEqual(calls, [1])
        self.assertEqual(free, [True])

    def test_a_slskd_left_by_an_earlier_run_stops_even_with_the_crate_closed(self):
        """The Crate restarted (launchd) while a slskd it left still runs, and sharing isn't wanted now: it ends at
        once, not at the next start."""
        left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", "slskd"])  # (as ps shows it)
        threading.Thread(target=left.wait, daemon=True).start()  # (reaped as it ends, so it is seen gone)
        self.addCleanup(lambda: left.poll() is None and left.kill())
        with open(os.path.join(self.dir, slskshare.PIDF), "w") as f:
            f.write(str(left.pid))
        time.sleep(0.2)  # (the stand-in is running as slskd)
        self.want = False
        sh = self.sharer()  # (only made, as importing app.py does: a test or a second copy never ends it)
        time.sleep(0.2)
        self.assertIsNone(left.poll())
        sh.clear_stale()  # (app.py's main(), once the port is its own)
        left.wait(5)
        self.assertIsNotNone(left.poll())
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.PIDF)))
        import app, inspect
        src = inspect.getsource(app.main)
        self.assertLess(src.index("ThreadingHTTPServer("), src.index("SHARE.clear_stale()"))
        self.assertLess(src.index("SHARE.clear_stale()"), src.index("CRATE_NO_TOOLS"))  # (whatever the edition)

    def test_sharing_pauses_when_its_uploads_cant_be_counted(self):
        """Never past the daily cap unseen: a minute with no count from slskd, and sharing pauses."""
        sh = self.sh = self.sharer(daily=1000)
        self.logged_in = True
        sh.step()
        self.assertTrue(sh.running())
        answer = self.answer
        self.answer = lambda path: (_ for _ in ()).throw(OSError("no answer")) if path == "transfers/uploads" \
            else answer(path)
        with mock.patch.object(slskshare, "_now", lambda: time.time()):
            sh.counted = 0
            sh.step()
            self.assertTrue(sh.running())  # (one miss: still sharing)
        later = time.monotonic() + 61
        with mock.patch.object(slskshare, "_now", lambda: time.time() + 61), \
                mock.patch.object(slskshare, "_mono", lambda: later):
            sh.counted = 0
            sh.step()
        self.assertFalse(sh.running())
        self.assertEqual(sh.state["state"], "waiting")
        self.assertIsNone(sh.count_uploads())
        self.answer = answer
        # what could have gone out unseen is charged to today: the minute without a count, and the stop
        self.assertGreaterEqual(sh.count_uploads(), slskshare.SPEED * 1024 * (61 + slskshare.STOP_WAIT))

    def test_only_the_pinned_slskd_is_ever_started(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        real = os.path.join(home, "crate-slskd", "slskd")
        os.makedirs(os.path.dirname(real))
        with open(real, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(real, 0o755)
        with mock.patch.object(slskshare, "SLSKD", real):
            self.assertFalse(slskshare.managed(real, self.dir))  # no fingerprint from the installer: never
            with open(os.path.join(self.dir, slskshare.DIGEST), "w") as f:
                f.write(hashlib.sha256(b"#!/bin/sh\n").hexdigest() + "\n")
            self.assertTrue(slskshare.managed(real, self.dir))  # what soulseek-share.sh installed
            with open(real, "a") as f:
                f.write("echo changed\n")
            self.assertFalse(slskshare.managed(real, self.dir))  # changed since: not ours any more
            os.remove(real)
            other = os.path.join(home, "other")
            with open(other, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(other, 0o755)
            os.symlink(other, real)
            self.assertFalse(slskshare.managed(real, self.dir))  # a link, even to the same bytes: never
            self.sh.binary = real
            self.sh.step()
            self.assertFalse(self.sh.running())
            self.assertEqual(self.sh.state["state"], "missing")

    def test_another_slskd_on_this_mac_is_never_touched(self):
        with open(os.path.join(HERE, "soulseek-share.sh")) as f:
            src = f.read()
        self.assertNotIn(".local/bin/slskd", src)
        self.assertNotIn("ln -s", src)
        self.assertIn('V="$HOME/.local/share/crate-slskd-$SLSKD_VER"', src)
        self.assertEqual(slskshare.SLSKD, os.path.expanduser(f"~/.local/share/crate-slskd-{slskshare._pinned()}/slskd"))
        self.assertIn('rm -rf "$V"', src)  # (only its own folder)

    def approve(self, *rels, scanned=True):
        """Rows in safety-ok.tsv for these files as they are now (what safety.check writes)."""
        with open(os.path.join(self.dir, "safety-ok.tsv"), "a") as f:
            for rel in rels:
                st = os.stat(os.path.join(self.music, rel))
                f.write(f"{rel}\t{st.st_size}\t{int(st.st_mtime)}" + ("\t1" if scanned else "") + "\n")

    def song(self, rel, data=b"ID3 a song"):
        p = os.path.join(self.music, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def shared(self):
        out = set()
        for r, _, files in os.walk(self.sh.share):
            out |= {os.path.relpath(os.path.join(r, f), self.sh.share) for f in files}
        return out

    def test_only_songs_the_safety_check_passed_are_shared(self):
        for rel in ("ok.mp3", "Sub/ok.flac", "changed.mp3", "unchecked.mp3", "notes.txt"):
            self.song(rel)
        os.symlink(os.path.join(self.music, "ok.mp3"), os.path.join(self.music, "link.mp3"))
        self.approve("ok.mp3", "Sub/ok.flac", "changed.mp3", "notes.txt")
        with open(os.path.join(self.dir, "safety-ok.tsv"), "a") as f:  # a link with the song's own size and time
            st = os.stat(os.path.join(self.music, "ok.mp3"))
            f.write(f"link.mp3\t{st.st_size}\t{int(st.st_mtime)}\t1\n../outside.mp3\t1\t1\t1\n")
        self.song("changed.mp3", b"ID3 something else now")  # changed after its check
        with mock.patch("safety.CLAM", ["clamscan"]):
            self.sh.step()
        self.assertTrue(self.sh.running())
        self.assertEqual(self.shared(), {"ok.mp3", "Sub/ok.flac"})
        same = lambda rel: os.stat(os.path.join(self.sh.share, rel)).st_ino == os.stat(os.path.join(self.music, rel)).st_ino
        self.assertTrue(same("ok.mp3") and same("Sub/ok.flac"))  # the same file: no room taken, never a copy
        with open(os.path.join(self.dir, ".slskd", "slskd.yml")) as f:
            self.assertEqual(json.load(f)["shares"]["directories"], [self.sh.share])  # never the music folder itself
        # Thrown back to Quarantine: the safety check rewrites its list, and the share follows at once.
        os.rename(os.path.join(self.music, "Sub/ok.flac"), os.path.join(self.dir, "quarantined.flac"))
        with open(os.path.join(self.dir, "safety-ok.tsv")) as f:
            rows = [r for r in f if not r.startswith("Sub/")]
        with open(os.path.join(self.dir, "safety-ok.tsv"), "w") as f:
            f.writelines(rows)
        self.logged_in = True
        with mock.patch("safety.CLAM", ["clamscan"]):
            self.sh.step()
        self.assertEqual(self.shared(), {"ok.mp3"})
        self.assertTrue(os.path.exists(os.path.join(self.dir, "quarantined.flac")))  # (only the link went)

    def test_an_approval_from_before_the_virus_scanner_counts_only_without_one(self):
        self.song("old.mp3")
        self.approve("old.mp3", scanned=False)
        with mock.patch("safety.CLAM", ["clamscan"]):
            self.assertEqual(slskshare.approved(self.dir, self.music), [])
        with mock.patch("safety.CLAM", []):
            self.assertEqual([r for r, _ in slskshare.approved(self.dir, self.music)], ["old.mp3"])

    def test_the_share_folder_is_never_the_music_folder(self):
        with self.assertRaises(ValueError):
            slskshare.links(self.dir, self.music, os.path.join(self.music, "Soulseek share"))
        with self.assertRaises(ValueError):
            slskshare.links(self.dir, self.music, self.music)

    def test_slskd_is_ended_when_it_cant_be_watched(self):
        real, made = subprocess.Popen, []
        def popen(args, **kw):
            if args[0] == "/bin/sh":  # the watcher: no process left to start one (or the disk full for its id)
                raise OSError("Resource temporarily unavailable")
            p = real(args, **kw)
            made.append(p)
            return p
        with mock.patch.object(slskshare.subprocess, "Popen", popen):
            with self.assertRaises(OSError):
                self.sh.step()
        self.assertEqual(len(made), 1)
        made[0].wait(5)
        self.assertIsNotNone(made[0].poll())  # ended, never left running unwatched
        self.assertFalse(self.sh.running())
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.PIDF)))
        self.go()
        with mock.patch("builtins.open", side_effect=lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
                        if str(a[0]).endswith(slskshare.PIDF) else open_(*a, **k)):
            with self.assertRaises(OSError):
                self.sh.step()
        self.assertFalse(self.sh.running())

    def test_the_daily_cap_leaves_room_for_the_last_look(self):
        """What goes out between two counts and the stop never takes it past 5 GB."""
        # a count under the cap, 30 s to the next, slskd's API hanging until NO_ANSWER gives up (each question 5 s),
        # and 10 s (+5 s after a kill) to stop: all of it at SPEED fits in MARGIN
        self.assertGreaterEqual(slskshare.MARGIN, slskshare.SPEED * 1024 * (30 + slskshare.NO_ANSWER + 5 + 10 + 5))
        self.assertGreaterEqual(slskshare.WORST, slskshare.COUNT_EVERY + slskshare.NO_ANSWER + slskshare.API_WAIT
                                + slskshare.STOP_WAIT)
        self.assertEqual(slskshare.limit(slskshare.DAILY), slskshare.DAILY - slskshare.MARGIN)
        self.logged_in = True
        self.sh.step()
        self.uploads = [("a", slskshare.DAILY - slskshare.MARGIN)]
        self.sh.counted = 0
        self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertEqual(self.sh.state["state"], "capped")

    def test_a_song_thrown_away_frees_its_room_even_with_slskd_stopped(self):
        """A link is a song's second name: while it is there, throwing the song away frees nothing. The share
        folder is tidied whether slskd runs or not: the link, now the song's last copy, goes to the Trash (never
        removed), so it never counts as free room."""
        on = [True]
        sh = self.sharer(on=lambda: on[0])
        self.song("gone.mp3", b"x" * 10000)
        self.song("kept.mp3")
        self.approve("gone.mp3", "kept.mp3")
        sh.step()
        self.assertTrue(sh.running())
        self.assertEqual(sh._link(os.path.realpath(self.music)), 2)
        self.want = False  # slskd stopped (The Crate's page closed, offline, paused, capped), sharing still on
        sh.step()
        self.assertFalse(sh.running())
        os.remove(os.path.join(self.music, "gone.mp3"))
        self.assertEqual(slskshare.held(self.dir), 0)
        import liked
        with mock.patch.object(liked.shutil, "disk_usage", lambda p: mock.Mock(free=10**9)):
            self.assertEqual(liked.free_gb(self.dir, self.dir), 1.0)
            self.assertEqual(liked.free_gb(self.dir), 1.0)
        sh.pruned = 0  # (PRUNE_EVERY later)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            sh.step()
        self.assertEqual(list(self.trash().values()), [b"x" * 10000])
        self.assertEqual({os.path.relpath(os.path.join(r, f), sh.share) for r, _, fs in os.walk(sh.share)
                          for f in fs}, {"kept.mp3"})
        self.assertEqual(slskshare.held(self.dir), 0)
        self.song("new.mp3")
        self.approve("new.mp3")
        sh.step()  # (the list changed: looked at at once, but no link made while slskd is stopped)
        self.assertFalse(os.path.exists(os.path.join(sh.share, "new.mp3")))

    def lines(self, log, name):
        return [l for l in log.getvalue().splitlines() if name in l]

    def test_a_name_removed_while_the_share_is_looked_at_never_makes_the_other_ours(self):
        """No record, and a song with its only two names in the share loses one while the share is being looked
        at: the one left is looked at again before it is taken, so it is never taken for a link (to the Trash)."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        for d in ("A", "B"):
            os.makedirs(os.path.join(parent, "Music", d))
        one, two = os.path.join(parent, "Music", "A", "x.mp3"), os.path.join(parent, "Music", "B", "y.mp3")
        with open(one, "wb") as f:
            f.write(b"only copy")
        os.link(one, two)
        real, done = os.lstat, []

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if os.fspath(p) in (one, two) and not done:
                done.append(p)
                os.remove(two if os.fspath(p) == one else one)  # (the other name gone before the look gets there)
            return st
        with mock.patch.object(slskshare.os, "lstat", lstat), mock.patch.object(sys, "stderr", io.StringIO()):
            made = slskshare._made(parent)
        self.assertTrue(done)
        self.assertEqual(made.entries, {})
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertEqual(list(self.trash().values()), [b"only copy"])

    def test_a_share_folder_that_cant_be_looked_at_is_said_once_and_once_when_it_can(self):
        """No record, and the share folder can't be looked at whole for a while: tried again every look, said
        once (not every 30 s), and once more when it can be looked at again."""
        slskshare._UNSEEN.clear()
        self.song("a.mp3")
        self.approve("a.mp3")
        log = io.StringIO()
        with mock.patch.object(slskshare, "_inventory", lambda base: None), mock.patch.object(sys, "stderr", log):
            for _ in range(5):
                slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(len([l for l in log.getvalue().splitlines() if "looked at whole" in l]), 1, log.getvalue())
        log = io.StringIO()
        with mock.patch.object(sys, "stderr", log):
            for _ in range(2):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(len([l for l in log.getvalue().splitlines() if "looked at" in l]), 1, log.getvalue())

    def test_a_folder_that_came_in_where_the_look_saw_a_file_is_never_taken(self):
        """No record, and a file named like a folder moved aside is swapped for such a folder (holding someone's
        only copy) while the share is looked at: the look never went in it, so it is never taken, never tidied."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        os.makedirs(os.path.join(parent, "Music"))
        box = os.path.join(parent, "Not shared 0123abcd")
        real = os.walk

        def walk(top, *a, **k):
            for r, dirs, fs in real(top, *a, **k):
                if os.path.normpath(r) == os.path.normpath(parent) and not os.path.lexists(box):
                    os.makedirs(box)
                    with open(os.path.join(box, "mine.mp3"), "wb") as f:
                        f.write(b"only copy")
                    fs = fs + ["Not shared 0123abcd"]  # (listed as the file it was)
                yield r, dirs, fs
        with mock.patch.object(slskshare.os, "walk", walk), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertTrue(os.path.exists(os.path.join(box, "mine.mp3")))
        self.assertEqual(self.trash(), {})

    def test_a_folder_moved_aside_in_a_look_that_couldnt_see_everything_is_still_tidied(self):
        """No record, a look that can't see everything, and the Trash out of reach: someone's song put in the
        share goes into a new folder moved aside. That folder is still known as The Crate's at the next look, so
        once the Trash is back the song goes there and the folder goes, never left behind for good."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        with open(os.path.join(self.sh.share, "mine.mp3"), "wb") as f:
            f.write(b"mine")
        os.remove(slskshare._made_path(os.path.dirname(self.sh.share)))
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        with mock.patch.object(slskshare, "_inventory", lambda base: None), \
                mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(self.shared(), {"a.mp3"})
        with mock.patch.object(sys, "stderr", io.StringIO()):
            for _ in range(2):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(list(self.trash().values()), [b"mine"])
        parent = os.path.dirname(self.sh.share)
        self.assertEqual([n for n in os.listdir(parent) if slskshare.RETIRED_NAME.fullmatch(n)], [])

    def test_a_folder_moved_aside_that_couldnt_be_looked_at_again_is_tried_again(self):
        """No record, and a file in a folder moved aside can't be looked at again just before it is taken: it
        isn't taken then, and the record isn't kept as if it had been seen, so the next look tidies it."""
        self.song("a.mp3")
        self.approve("a.mp3")
        parent = os.path.join(self.dir, slskshare.LINKS)
        box = os.path.join(parent, "Not shared 0123abcd")
        os.makedirs(box)
        os.link(os.path.join(self.music, "a.mp3"), os.path.join(box, "a.mp3"))
        real, n = os.lstat, []

        def lstat(p, *a, **k):
            if os.fspath(p) == os.path.join(box, "a.mp3"):
                n.append(p)
                if len(n) > 1:
                    raise PermissionError(1, "busy", p)
            return real(p, *a, **k)
        with mock.patch.object(slskshare.os, "lstat", lstat), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertGreater(len(n), 1)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertFalse(os.path.lexists(box))
        self.assertEqual(self.trash(), {})
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_a_last_copy_moved_aside_is_said_to_be_one_when_it_goes(self):
        """A last copy moved aside while the Trash is out of reach is still known as The Crate's: when it goes
        to the Trash, it is said once to be the song's last copy, never someone else's song."""
        slskshare._STUCK.clear()
        self.song("gone.mp3", b"the last copy")
        self.song("kept.mp3")
        self.approve("gone.mp3", "kept.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.music, "gone.mp3"))
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            slskshare.links(self.dir, self.music, self.sh.share, make=False)
        log = io.StringIO()
        with mock.patch.object(sys, "stderr", log):
            for _ in range(2):
                slskshare.links(self.dir, self.music, self.sh.share)
        said = [l for l in log.getvalue().splitlines() if "gone.mp3" in l]
        self.assertEqual(len(said), 1, log.getvalue())
        self.assertIn("last copy", said[0])
        self.assertEqual(list(self.trash().values()), [b"the last copy"])

    def test_a_look_that_couldnt_see_everything_is_tried_again(self):
        """No record, and one entry can't be looked at for a moment: nothing is taken then, and the record isn't
        kept as if the share folder had been seen whole, so the next look finds the folder moved aside and tidies
        it."""
        self.song("a.mp3")
        self.approve("a.mp3")
        parent = os.path.join(self.dir, slskshare.LINKS)
        box = os.path.join(parent, "Not shared 0123abcd")
        os.makedirs(box)
        os.link(os.path.join(self.music, "a.mp3"), os.path.join(box, "a.mp3"))
        real, failed = os.lstat, []

        def lstat(p, *a, **k):
            if os.fspath(p) == os.path.join(box, "a.mp3") and not failed:
                failed.append(p)
                raise PermissionError(1, "busy", p)
            return real(p, *a, **k)
        with mock.patch.object(slskshare.os, "lstat", lstat), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertTrue(failed)
        self.assertTrue(os.path.exists(os.path.join(box, "a.mp3")))
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertFalse(os.path.lexists(box))
        self.assertEqual(self.trash(), {})
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_a_folder_moved_aside_that_came_in_after_the_look_is_never_taken(self):
        """No record, and a folder named like one moved aside (holding someone's only copy) comes in after the
        share folder was looked at: what wasn't seen is never taken, so it is left whole, never tidied."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        os.makedirs(os.path.join(parent, "Music"))
        box = os.path.join(parent, "Not shared 0123abcd")
        real = slskshare._inventory

        def inventory(base):
            got = real(base)
            os.makedirs(box)
            with open(os.path.join(box, "mine.mp3"), "wb") as f:
                f.write(b"only copy")
            return got
        with mock.patch.object(slskshare, "_inventory", inventory), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertTrue(os.path.exists(os.path.join(box, "mine.mp3")))
        self.assertEqual(self.trash(), {})

    def test_a_last_copy_the_trash_cant_take_never_stops_sharing_the_rest_while_paused(self):
        """slskd paused (no links made) and the Trash out of reach: a link that is now a song's last copy is
        moved alone into a folder never shared, so the other songs' links stay in the share."""
        self.song("gone.mp3", b"the last copy")
        self.song("kept.mp3")
        self.approve("gone.mp3", "kept.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.music, "gone.mp3"))
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            slskshare.links(self.dir, self.music, self.sh.share, make=False)
        self.assertEqual(self.shared(), {"kept.mp3"})
        parent = os.path.dirname(self.sh.share)
        left = [os.path.join(r, f) for r, _, fs in os.walk(parent) for f in fs if f == "gone.mp3"]
        self.assertEqual([open(p, "rb").read() for p in left], [b"the last copy"])
        self.assertTrue(all(slskshare.RETIRED_NAME.fullmatch(os.path.relpath(p, parent).split(os.sep)[0])
                            for p in left))

    def test_a_song_left_in_a_folder_moved_aside_is_logged_once_and_once_when_it_goes(self):
        """Someone's song put in the share by hand while the Trash is out of reach: moved aside (said once),
        tried again every look but said once more only, then said once when it goes to the Trash."""
        slskshare._STUCK.clear()
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        with open(os.path.join(self.dir, "mine.mp3"), "wb") as f:
            f.write(b"mine")
        os.link(os.path.join(self.dir, "mine.mp3"), os.path.join(self.sh.share, "mine.mp3"))  # (another name too)
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        log = io.StringIO()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", log):
            for _ in range(5):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(len(self.lines(log, "mine.mp3")), 1, log.getvalue())
        log = io.StringIO()
        with mock.patch.object(sys, "stderr", log):
            for _ in range(2):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(len(self.lines(log, "mine.mp3")), 1, log.getvalue())
        self.assertEqual(list(self.trash().values()), [b"mine"])

    def test_a_stuck_file_removed_by_hand_is_logged_again_if_it_sticks_again(self):
        """A stuck link someone removes by hand is forgotten: the same song stuck again later is said again."""
        slskshare._STUCK.clear()
        self.song("a.mp3")
        self.song("b.mp3")

        def stuck_once():
            open(os.path.join(self.dir, "safety-ok.tsv"), "w").close()
            self.approve("a.mp3", "b.mp3")
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
            open(os.path.join(self.dir, "safety-ok.tsv"), "w").close()
            self.approve("b.mp3")  # a thrown back, and its link can't be removed
            log = io.StringIO()
            with self.stuck("a.mp3"), mock.patch.object(sys, "stderr", log):
                for _ in range(2):
                    slskshare.links(self.dir, self.music, self.sh.share)
            return log
        self.assertEqual(len(self.lines(stuck_once(), "couldn't remove a.mp3")), 1)
        parent = os.path.dirname(self.sh.share)
        for r, _, fs in os.walk(parent):
            for f in fs:
                if f == "a.mp3":
                    os.remove(os.path.join(r, f))  # (removed by hand)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(len(self.lines(stuck_once(), "couldn't remove a.mp3")), 1)

    def test_a_stuck_song_with_another_name_is_said_once_when_it_goes(self):
        """Someone's song (with a name outside too) that couldn't be moved for a while: when it goes, one line
        says where, never a second."""
        slskshare._STUCK.clear()
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        with open(os.path.join(self.dir, "mine.mp3"), "wb") as f:
            f.write(b"mine")
        os.link(os.path.join(self.dir, "mine.mp3"), os.path.join(self.sh.share, "mine.mp3"))
        real = os.rename

        def rename(a, b, *x, **k):
            if os.path.basename(a) == "mine.mp3":
                raise PermissionError(1, "locked", a)
            return real(a, b, *x, **k)
        with mock.patch.object(slskshare.os, "rename", rename), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        log = io.StringIO()
        with mock.patch.object(sys, "stderr", log):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(len(self.lines(log, "mine.mp3")), 1, log.getvalue())
        self.assertEqual(list(self.trash().values()), [b"mine"])

    def test_a_song_stuck_in_the_share_folder_is_logged_once_and_once_when_it_goes(self):
        """The Trash out of reach for a while: the last copy that can't go there is tried again every look, but
        logged once (not every 30 s), and once more when it finally goes."""
        slskshare._STUCK.clear()
        self.song("gone.mp3", b"the last copy")
        self.approve("gone.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        os.remove(os.path.join(self.music, "gone.mp3"))
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        log = io.StringIO()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", log):
            for _ in range(5):
                slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(len([l for l in log.getvalue().splitlines() if "gone.mp3" in l]), 1, log.getvalue())
        log = io.StringIO()
        with mock.patch.object(sys, "stderr", log):
            for _ in range(3):
                slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(len([l for l in log.getvalue().splitlines() if "gone.mp3" in l]), 1, log.getvalue())
        self.assertEqual(list(self.trash().values()), [b"the last copy"])

    def test_a_link_that_is_a_songs_last_copy_goes_to_the_trash_never_removed(self):
        """The library's copy removed for good while its link is still shared: the link is now the song's last
        copy, so it goes to the Trash whole, never removed, and is never counted as free room (the Trash still
        holds it). When the Trash can't be reached it is left (not shared), never removed."""
        self.song("gone.mp3", b"the last copy")
        self.song("kept.mp3")
        self.approve("gone.mp3", "kept.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.music, "gone.mp3"))
        self.assertEqual(slskshare.held(self.dir), 0)
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(self.shared(), {"kept.mp3"})
        left = [os.path.join(r, f) for r, _, fs in os.walk(os.path.dirname(self.sh.share)) for f in fs
                if f == "gone.mp3"]
        self.assertEqual([open(p, "rb").read() for p in left], [b"the last copy"])
        self.assertEqual(slskshare.held(self.dir), 0)
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(list(self.trash().values()), [b"the last copy"])
        self.assertEqual(self.shared(), {"kept.mp3"})
        self.assertEqual([f for _, _, fs in os.walk(os.path.dirname(self.sh.share)) for f in fs
                          if f == "gone.mp3"], [])
        self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(list(self.trash().values()), [b"the last copy"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "kept.mp3")))

    def test_turning_sharing_off_empties_the_share_folder(self):
        on = [True]
        sh = self.sharer(on=lambda: on[0])
        self.song("a.mp3")
        self.approve("a.mp3")
        sh.step()
        self.assertTrue(os.path.exists(os.path.join(sh.share, "a.mp3")))
        on[0] = self.want = False
        sh.step()
        self.assertFalse(sh.running())
        self.assertEqual([f for _, _, fs in os.walk(sh.share) for f in fs], [])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))  # (the song itself stays)
        import app, inspect
        self.assertIn("on=share_on", inspect.getsource(app))

    def library(self):
        """A music library elsewhere on this Mac (in the test's folder): what a link in the share folder could point at."""
        lib = os.path.join(self.dir, "Library")
        os.makedirs(os.path.join(lib, "Sub"))
        for rel in ("a.mp3", "Sub/b.flac", "notes.txt"):
            with open(os.path.join(lib, rel), "wb") as f:
                f.write(b"ID3 only copy")
        return lib, lambda: sorted(os.path.relpath(os.path.join(r, f), lib) for r, _, fs in os.walk(lib) for f in fs)

    def test_a_share_folder_that_is_a_link_is_never_emptied(self):
        """Turning sharing off empties the share folder: never through a link to a library (os.walk follows a
        link given as its top), and links() never works in one."""
        lib, files = self.library()
        before = files()
        os.symlink(lib, os.path.join(self.dir, slskshare.LINKS))  # the whole share folder a link
        self.assertFalse(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share, make=False), 0)
        with self.assertRaises(ValueError):
            slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(slskshare.held(self.dir), 0)
        sh = self.sharer(on=lambda: False)
        self.want = False
        sh.step()
        self.assertEqual(files(), before)
        os.remove(os.path.join(self.dir, slskshare.LINKS))
        os.makedirs(os.path.join(self.dir, slskshare.LINKS))
        os.symlink(lib, self.sh.share)  # the share's own folder a link
        with self.assertRaises(ValueError):
            slskshare.links(self.dir, self.music, self.sh.share, make=False)
        self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))  # (only the link itself goes)
        self.assertFalse(os.path.lexists(self.sh.share))
        self.assertEqual(files(), before)

    def test_only_what_links_made_leaves_the_share_folder(self):
        """A file The Crate never makes there (not a song, hidden, someone else's) is never removed."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.sh.step()
        self.assertTrue(self.sh.running())
        for rel in ("notes.txt", ".hidden.mp3", ".DS_Store"):
            with open(os.path.join(self.sh.share, rel), "w") as f:
                f.write("x")
        self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(sorted(os.listdir(self.sh.share)), [".DS_Store", ".hidden.mp3", "notes.txt"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_a_failed_turn_stops_slskd_at_once(self):
        """A turn that fails (a link that should go and can't be removed) never leaves slskd sharing: it is stopped
        before the wait, and not started again during it."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.logged_in = True
        self.sh.step()
        self.assertTrue(self.sh.running())
        pid, seen = self.sh.proc.pid, {}
        def once(t):
            seen.update(running=self.sh.running(), state=dict(self.sh.state), alive=slskshare._alive(pid))
            self.sh.done.set()
        self.sh.done.wait = once
        self.sh.pruned = 0
        with mock.patch.object(slskshare, "links", side_effect=PermissionError("can't remove a.mp3")):
            self.sh.run()
        self.assertFalse(seen["running"])
        self.assertFalse(seen["alive"])
        self.assertEqual(seen["state"]["state"], "error")
        self.assertIn("can't remove", seen["state"]["problem"])
        self.assertGreater(self.sh.not_before, time.time() + 200)
        self.sh.done.clear()
        self.sh.step()  # (during the wait: never started again)
        self.assertFalse(self.sh.running())

    def test_outages_one_after_another_never_pass_the_daily_cap(self):
        """slskd's uploads can't be counted for a minute: it stops, and the most that could have gone out unseen is
        charged to today. Outage after outage, sharing stops for the day before the cap."""
        sh = self.sh
        self.logged_in = True
        answer = self.answer
        self.answer = lambda path: (_ for _ in ()).throw(OSError("no answer")) if path == "transfers/uploads" \
            else answer(path)
        t = time.localtime()
        clock = [time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 9, 0, 0, 0, 0, -1))]  # (all in one day)
        unseen = 0.0
        with mock.patch.object(slskshare, "_now", lambda: clock[0]), \
                mock.patch.object(slskshare, "_mono", lambda: clock[0]):
            for _ in range(200):
                sh.not_before = 0
                sh.step()
                if sh.state["state"] == "capped":
                    break
                self.assertTrue(sh.running())
                start = clock[0]
                for _ in range(10):  # a count every 30 s, none answered
                    clock[0] += 31
                    sh.counted = 0
                    sh.step()
                    if not sh.running():
                        break
                self.assertFalse(sh.running())
                self.assertLessEqual(clock[0] - start, 2 * 60)  # (stopped after a minute or so)
                unseen += clock[0] - start  # (all of it uploading at full speed, at worst)
                clock[0] += 15 * 60
            self.assertEqual(sh.state["state"], "capped")
            self.assertGreaterEqual(slskshare.sent_today(self.dir), slskshare.SPEED * 1024 * unseen)
        self.assertLessEqual(slskshare.SPEED * 1024 * unseen, slskshare.DAILY)  # (the most that really went out)

    def test_a_mac_that_slept_is_never_charged_for_its_sleep(self):
        """The Mac sleeps 8 hours with slskd running, and on waking its uploads can't be counted: what is charged is
        awake time only, and never more than WORST (slskd is always stopped within it), so sharing isn't capped
        for the rest of the day."""
        self.logged_in = True
        awake = [1000.0]
        with mock.patch.object(slskshare, "_mono", lambda: awake[0]):
            self.sh.step()
            self.assertTrue(self.sh.running())
            awake[0] += 8 * 3600  # (as if the clock had run on through the sleep)
            self.answer = lambda path: (_ for _ in ()).throw(OSError("no answer"))
            self.want = False
            self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertLessEqual(slskshare.sent_today(self.dir), slskshare.SPEED * 1024 * slskshare.WORST)
        self.assertGreater(slskshare.sent_today(self.dir), 0)
        self.assertLess(slskshare.sent_today(self.dir), slskshare.limit(slskshare.DAILY))

    def test_one_link_that_cant_be_removed_never_stops_sharing(self):
        """A song thrown back whose link can't be removed (a locked file): that one is skipped and logged, the
        others are still pruned, and sharing goes on (never an error every turn)."""
        for rel in ("a.mp3", "b.mp3", "c.mp3"):
            self.song(rel)
        self.approve("a.mp3", "b.mp3", "c.mp3")
        self.logged_in = True
        self.sh.step()
        self.assertEqual(self.shared(), {"a.mp3", "b.mp3", "c.mp3"})
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))
        self.approve("c.mp3")  # a and b thrown back
        real = os.unlink
        def unlink(p, *a, **k):
            if os.path.basename(p) == "a.mp3":
                raise PermissionError(1, "Operation not permitted")
            return real(p, *a, **k)
        err = io.StringIO()
        with mock.patch.object(slskshare.os, "unlink", unlink), mock.patch.object(sys, "stderr", err):
            made = slskshare._made(os.path.dirname(self.sh.share))
            self.assertEqual(slskshare._clear(self.sh.share, made, lambda rel, st: rel == "c.mp3"), ["a.mp3"])
            self.sh.pruned = 0
            self.sh.step()
        # b pruned; a stuck, so the share folder was moved aside whole: a is never shared, c still is
        self.assertEqual(self.shared(), {"c.mp3"})
        aside = [n for n in os.listdir(os.path.dirname(self.sh.share)) if n.startswith(slskshare.RETIRED)]
        self.assertEqual(len(aside), 1)
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(self.sh.share), aside[0], "a.mp3")))
        self.assertIn("a.mp3", err.getvalue())
        self.assertTrue(self.sh.running())
        self.assertNotEqual(self.sh.state.get("state"), "error")
        self.assertTrue(all(os.path.exists(os.path.join(self.music, r)) for r in ("a.mp3", "b.mp3", "c.mp3")))
        self.sh.pruned = 0
        self.sh.step()  # unlocked: it goes on the next look, and the folder moved aside with it
        self.assertEqual(self.shared(), {"c.mp3"})
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.sh.share))
                          if n.startswith(slskshare.RETIRED)], [])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_a_share_folder_that_cant_be_moved_aside_stops_sharing(self):
        """A stuck link that isn't an approved song's and a share folder that can't be moved aside: links() fails
        (run() then stops slskd), never shares it."""
        self.song("a.mp3")
        self.approve("a.mp3")
        slskshare.links(self.dir, self.music, self.sh.share)
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))  # a thrown back
        real = os.unlink
        def unlink(p, *a, **k):
            if os.path.basename(p) == "a.mp3":
                raise PermissionError(1, "Operation not permitted")
            return real(p, *a, **k)
        with mock.patch.object(slskshare.os, "unlink", unlink), mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch.object(slskshare.os, "rename", side_effect=PermissionError(1, "Operation not permitted")):
            with self.assertRaises(OSError):
                slskshare.links(self.dir, self.music, self.sh.share)

    def test_never_a_link_made_through_a_link_left_in_the_share_folder(self):
        """A folder link in the share folder that can't be removed: an approved song under its name is never
        linked through it (that would put a link outside the share folder, in a library)."""
        lib, files = self.library()
        before = files()
        self.song("Sub/new.mp3")
        self.approve("Sub/new.mp3")
        os.makedirs(self.sh.share)
        os.symlink(os.path.join(lib, "Sub"), os.path.join(self.sh.share, "Sub"))
        real = os.unlink
        def unlink(p, *a, **k):
            if os.path.basename(p) == "Sub":
                raise PermissionError(1, "Operation not permitted")
            return real(p, *a, **k)
        with mock.patch.object(slskshare.os, "unlink", unlink), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(files(), before)  # (nothing made in the library)
        self.assertFalse(os.path.islink(os.path.join(self.sh.share, "Sub")))
        self.assertEqual(self.shared(), {os.path.join("Sub", "new.mp3")})
        # and links() never makes one through a link it finds as it goes
        os.symlink(os.path.join(lib, "Sub"), os.path.join(self.dir, "elsewhere"))
        self.assertFalse(slskshare._parent(self.dir, os.path.join("elsewhere", "x.mp3")))
        self.assertEqual(files(), before)

    def test_free_room_counts_only_what_the_next_look_removes(self):
        """A file left in the share folder that is never removed (hidden, not a song) is never counted as free."""
        os.makedirs(self.sh.share)
        for rel in (".big", "notes.txt", ".hidden.mp3"):
            with open(os.path.join(self.sh.share, rel), "wb") as f:
                f.write(b"x" * 100000)
        self.assertEqual(slskshare.held(self.dir), 0)
        with open(os.path.join(self.sh.share, "mine.mp3"), "wb") as f:  # (put there by hand: goes to the Trash)
            f.write(b"x" * 100000)
        self.assertEqual(slskshare.held(self.dir), 0)
        self.song("gone.mp3", b"x" * 100000)
        self.approve("gone.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertTrue(os.path.exists(os.path.join(self.home, ".Trash")))  # (mine.mp3 went there)
        os.remove(os.path.join(self.music, "gone.mp3"))  # (its link is now the song's last: to the Trash next look)
        self.assertEqual(slskshare.held(self.dir), 0)

    def trash(self):
        t = os.path.join(self.home, ".Trash")
        return {n: open(os.path.join(t, n), "rb").read() for n in os.listdir(t)} if os.path.isdir(t) else {}

    def test_a_song_put_in_the_share_folder_by_hand_goes_to_the_trash_never_removed(self):
        """Someone's own song dragged into the share folder (maybe their only copy) stops being shared, but goes
        to the Trash whole, never removed: when links() tidies the share, at unshare(), and in a folder moved
        aside. Only the links The Crate made are removed."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        os.makedirs(os.path.join(self.sh.share, "Sub"))
        for rel, data in (("mine.mp3", b"only copy 1"), (os.path.join("Sub", "mine.flac"), b"only copy 2")):
            with open(os.path.join(self.sh.share, rel), "wb") as f:
                f.write(data)
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(self.shared(), {"a.mp3"})
        self.assertEqual(sorted(self.trash().values()), [b"only copy 1", b"only copy 2"])
        with open(os.path.join(self.sh.share, "again.mp3"), "wb") as f:
            f.write(b"only copy 3")
        self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(self.shared(), set())
        self.assertEqual(sorted(self.trash().values()), [b"only copy 1", b"only copy 2", b"only copy 3"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))  # (the link removed, the song stays)
        parent = os.path.dirname(self.sh.share)
        aside = os.path.join(parent, slskshare.RETIRED + "0123abcd")
        os.makedirs(aside)
        made = slskshare._made(parent)
        made.retired.add(os.path.basename(aside))  # (one The Crate moved aside)
        slskshare._made_save(parent, made)
        with open(os.path.join(aside, "left.mp3"), "wb") as f:
            f.write(b"only copy 4")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertFalse(os.path.exists(aside))
        self.assertIn(b"only copy 4", self.trash().values())
        self.assertEqual(len(self.trash()), 4)

    def test_a_removed_link_leaves_the_record(self):
        """A link removed is dropped from the record at once: its inode, used again by a file put there later, is
        never taken for one of The Crate's."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        made = slskshare._made(os.path.dirname(self.sh.share))
        p = os.path.join(self.sh.share, "a.mp3")
        st = os.lstat(p)
        self.assertTrue(made.has(p, st))
        self.assertEqual(slskshare._clear(self.sh.share, made), [])
        self.assertFalse(made.has(p, st))
        self.assertEqual(made.entries, {})

    def test_a_damaged_or_moved_record_never_sends_links_to_the_trash(self):
        """A record that can't be read, is damaged, or names another disk is made again from the folder (links
        are a song's second name): unshare() removes the links, and nothing goes to the Trash."""
        links = os.path.join(self.dir, slskshare.LINKS)
        record = os.path.join(self.dir, slskshare.MADE)
        self.song("a.mp3")
        self.song("b.mp3")
        self.approve("a.mp3", "b.mp3")
        disk = os.stat(self.music).st_dev
        for bad in ("{not json", "[[1, 2], \"x\"]", json.dumps([[disk + 1, 5]]), json.dumps({"a": 1})):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
            with open(record, "w") as f:
                f.write(bad)
            self.assertTrue(slskshare.unshare(links))
            self.assertEqual(self.shared(), set(), bad)
            self.assertEqual(self.trash(), {}, bad)
            self.assertTrue(all(os.path.exists(os.path.join(self.music, r)) for r in ("a.mp3", "b.mp3")))

    def test_a_record_kept_by_the_version_before_is_still_read(self):
        """The record as the version before kept it (each link's [disk, inode] only): its links are still The
        Crate's, removed when sharing is turned off, never sent to the Trash. One whose song has no name left
        outside the share (only [disk, inode] says it's ours: maybe the song itself moved in) goes to the Trash
        whole, never removed."""
        self.song("a.mp3")
        self.song("b.mp3", b"the last one")
        self.approve("a.mp3", "b.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.music, "b.mp3"))  # (its link now the song's last name)
        with open(os.path.join(self.dir, slskshare.MADE), "w") as f:
            json.dump([[st.st_dev, st.st_ino] for st in (os.lstat(os.path.join(self.sh.share, n))
                                                          for n in ("a.mp3", "b.mp3"))], f)
        self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(self.shared(), set())
        self.assertEqual(list(self.trash().values()), [b"the last one"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_a_song_goes_into_a_folder_never_shared_when_the_trash_cant_be_reached(self):
        """The Trash out of reach (macOS privacy, say): a song put in the share folder by hand is moved into a
        folder beside the share that is never shared, never removed, and sharing goes on. It stays there."""
        blocked = os.path.join(self.dir, "blocked")
        with open(blocked, "w") as f:
            f.write("a file: no Trash can be made under it")
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        with open(os.path.join(self.sh.share, "mine.mp3"), "wb") as f:
            f.write(b"only copy")
        parent = os.path.dirname(self.sh.share)

        def kept():
            return {n: open(os.path.join(parent, n, f), "rb").read() for n in os.listdir(parent)
                    if n.startswith(slskshare.RETIRED) for f in os.listdir(os.path.join(parent, n))}
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
            self.assertEqual(self.shared(), {"a.mp3"})
            self.assertEqual(list(kept().values()), [b"only copy"])
            (box,) = kept()
            self.assertTrue(slskshare.RETIRED_NAME.fullmatch(box))
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)  # (next look: it stays)
            self.assertEqual(kept(), {box: b"only copy"})
            os.remove(os.path.join(self.dir, "safety-ok.tsv"))
            self.approve()
            with open(os.path.join(self.sh.share, "two.mp3"), "wb") as f:
                f.write(b"only copy 2")
            self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
        self.assertFalse(slskshare._sharing_any(os.path.join(self.dir, slskshare.LINKS)))
        self.assertEqual(sorted(kept().values()), [b"only copy", b"only copy 2"])
        self.assertTrue(os.path.exists(os.path.join(self.music, "a.mp3")))

    def test_only_a_folder_named_as_retire_names_it_is_swept(self):
        """A folder beside the share whose name only starts like a folder moved aside ("Not shared " + anything
        but 8 hex characters) is never swept, and a share whose own name starts so is still the share."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        os.makedirs(parent)
        for n in ("stuff", "0123abcz", "0123abcd9", "ABCDEF12"):
            os.makedirs(os.path.join(parent, slskshare.RETIRED + n))
            with open(os.path.join(parent, slskshare.RETIRED + n, "song.mp3"), "wb") as f:
                f.write(b"keep")
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        for n in ("stuff", "0123abcz", "0123abcd9", "ABCDEF12"):
            self.assertTrue(os.path.exists(os.path.join(parent, slskshare.RETIRED + n, "song.mp3")), n)
        self.assertEqual(self.trash(), {})
        own = os.path.join(self.dir, "own")
        os.makedirs(os.path.join(own, slskshare.LINKS, slskshare.RETIRED + "mix"))
        with open(os.path.join(own, slskshare.LINKS, slskshare.RETIRED + "mix", "a.mp3"), "wb") as f:
            f.write(b"x")
        self.assertTrue(slskshare._sharing_any(os.path.join(own, slskshare.LINKS)))

    def test_the_last_counts_stay_when_slskd_doesnt_say_them(self):
        """slskd not answering its share counts is not a share of none: the last counts stay for soulseek.sh."""
        self.song("a.mp3")
        self.approve("a.mp3")
        self.logged_in = True
        self.sh.step()
        self.sh.step()
        self.assertEqual(self.sh.state["state"], "sharing")
        self.assertEqual(slskshare.counts(self.dir), "120 4")
        answer = self.answer
        for bad in (OSError("timed out"), None, {"local": "?"}):
            def ans(path, bad=bad):
                if path != "shares":
                    return answer(path)
                if isinstance(bad, Exception):
                    raise bad
                return bad
            self.answer = ans
            self.sh.state["at"] = 0  # (a minute on: counted again)
            self.sh.step()
            self.assertEqual(self.sh.state["state"], "sharing")
            self.assertEqual(self.sh.shared, [120, 4], bad)
            self.assertEqual(slskshare.counts(self.dir), "120 4", bad)
        self.answer = lambda path: {"local": []} if path == "shares" else answer(path)
        self.sh.state["at"] = 0
        self.sh.step()  # (slskd saying none: none)
        self.assertIsNone(self.sh.shared)

    def test_uploads_never_go_uncounted_past_worst_however_the_outages_come(self):
        """slskd's API answering now and then (every 114 s) and its uploads never counted: slskd is still stopped
        within WORST of the last count, so what charge() adds is never less than what could have gone out."""
        self.logged_in = True
        answer = self.answer
        t = time.localtime()
        clock = [time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 9, 0, 0, 0, 0, -1))]
        with mock.patch.object(slskshare, "_now", lambda: clock[0]), \
                mock.patch.object(slskshare, "_mono", lambda: clock[0]):
            self.sh.step()
            self.sh.step()
            self.assertTrue(self.sh.running())
            good = self.sh.good
            start = clock[0]
            def ans(path):
                if path == "transfers/uploads" or (path == "server" and int(clock[0] - start) % 114):
                    raise OSError("no answer")
                return answer(path)
            self.answer = ans
            while self.sh.running() and clock[0] - start < 600:
                clock[0] += 1
                self.sh.step()
            stopped = clock[0]
        self.assertFalse(self.sh.running())
        self.assertLessEqual(stopped - good + slskshare.STOP_WAIT, slskshare.WORST)
        self.assertGreaterEqual(slskshare.sent_today(self.dir),
                                slskshare.SPEED * 1024 * (stopped - good + slskshare.STOP_WAIT) - 1)
        self.assertGreater(slskshare.UNCOUNTED, slskshare.NO_ANSWER)

    def test_a_stop_with_its_uploads_counted_charges_nothing_more(self):
        self.logged_in = True
        self.sh.step()
        self.uploads = [("a", 1000)]
        self.want = False
        self.sh.step()
        self.assertEqual(slskshare.sent_today(self.dir), 1000)

    def test_a_server_turning_sign_ins_away_is_tried_again(self):
        """"rejected login attempt: SVRFULL" is the server, not the password: never kept as refused."""
        self.stub(say="The server rejected login attempt: SVRFULL")
        self.sh.step()
        self.settle()
        self.assertIsNone(self.sh.refused)
        self.assertNotEqual(self.sh.state["state"], "refused")

    def test_nothing_is_scanned_before_sharing_has_started_once(self):
        """With sharing on but never started (its notice unseen, no sign-in), there is no share folder: the turn's
        tidy never reads the whole library for it."""
        sh = self.sharer(on=lambda: True)
        self.want = False
        with mock.patch.object(slskshare, "approved", side_effect=AssertionError("scanned")):
            for _ in range(3):
                sh.pruned = 0
                sh.step()
        self.assertFalse(os.path.lexists(sh.share))

    def test_a_stale_note_is_never_cleared_once_another_took_it(self):
        """Two find the same stale BUSY: the second to clear it must not remove the claim the first made meanwhile."""
        path = os.path.join(self.dir, slskshare.BUSY)
        with open(path, "w") as f:
            f.write("999999")
        other, real = holder(self), slskshare._alive
        time.sleep(0.2)
        def alive(pid):
            if pid == 999999:  # (meanwhile, another caller cleared the stale note and took BUSY)
                os.remove(path)
                self.assertTrue(slskshare.claim(self.dir, other.pid))
                return False
            return real(pid)
        with mock.patch.object(slskshare, "_alive", alive):
            self.assertEqual(slskshare.busy(self.dir), 0)  # (what it read was stale)
        self.assertEqual(slskshare.busy(self.dir), other.pid)  # the new claim stays
        slskshare.unclaim(self.dir, other.pid)

    def test_a_note_left_under_a_number_now_another_programs_is_cleared(self):
        """After a restart, BUSY's number can belong to any program: sharing would stay paused for ever."""
        other = holder(self, "something-else")
        with open(os.path.join(self.dir, slskshare.BUSY), "w") as f:
            f.write(str(other.pid))
        time.sleep(0.2)
        self.assertEqual(slskshare.busy(self.dir), 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.BUSY)))
        for name in ("/Users/x/crate/soulseek.sh", "soulseek-login.sh", "/Users/x/crate/app.py"):
            search = holder(self, name)
            time.sleep(0.2)
            self.assertTrue(slskshare.claim(self.dir, search.pid))
            self.assertEqual(slskshare.busy(self.dir), search.pid, name)
            slskshare.unclaim(self.dir, search.pid)

    def test_every_share_state_has_words_on_the_page(self):
        with open(os.path.join(HERE, "index.html")) as f:
            page = f.read()
        row = page[page.index("$('slskShareState').textContent = !sh.on"):]
        row = row[:row.index("[sh.state]")]
        for state in ("sharing", "paused", "starting", "waiting", "offline", "capped", "kicked", "missing", "error",
                      "refused", "off"):
            self.assertIn(state + ":", row)
        self.assertIn(">Turn on sharing</button>", page)

    def test_slskd_not_answering_itself_never_counts_against_the_account(self):
        answer = self.answer
        self.answer = lambda path: (_ for _ in ()).throw(OSError("timed out")) if path == "server" else answer(path)
        with mock.patch.object(slskshare, "NO_ANSWER", 0):
            for _ in range(3):
                self.go()
                self.sh.step()
                self.assertTrue(self.sh.running())
                time.sleep(0.05)
                self.sh.step()
                time.sleep(0.05)
                self.sh.step()
                self.assertFalse(self.sh.running())  # stopped, and tried again later
                self.assertEqual(self.sh.state["state"], "waiting")
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        self.assertNotIn("noanswer", json.dumps(slskshare._load(os.path.join(self.dir, slskshare.ACCOUNT), {})))

    def test_a_sign_in_from_the_terminal_clears_an_earlier_refusal(self):
        slskshare.note(self.dir, {"login": "refused"}, "signin")
        self.assertEqual(slskshare.account(self.dir)["signin"], "refused")
        subprocess.run([sys.executable, os.path.join(HERE, "slskshare.py"), "signedin", self.dir], check=True)
        self.assertEqual(slskshare.account(self.dir)["signin"], "")
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            src = f.read()
        self.assertLess(src.index('slskshare.py" signedin'), src.index('echo "Signed in.'))
        self.assertLess(src.index('slskshare.py" claim'), src.index('slskshare.py" signedin'))  # (still its turn)

    def test_a_sync_takes_its_turn_before_reading_the_sign_in(self):
        with open(os.path.join(HERE, "soulseek.sh")) as f:
            src = f.read()
        self.assertLess(src.index('slskshare.py" claim'), src.index("find-generic-password"))
        self.assertLess(src.index("unclaim"), src.index("find-generic-password"))  # (and gives it back on any exit)

    def test_its_state_file_is_written_whole_and_private(self):
        self.sh.step()
        path = os.path.join(self.dir, slskshare.STATE)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(slskshare.STATE + ".")], [])  # no leftovers

    def test_uploads_are_capped_at_1_mb_a_second(self):
        self.assertEqual(slskshare.SPEED, 976)  # KiB/s: 976 * 1024 bytes is 1 MB (10**6) a second, not 1 MiB
        self.assertLessEqual(slskshare.SPEED * 1024, 10**6)

    def test_only_one_signed_in_at_a_time_and_each_clears_only_its_own_note(self):
        other = holder(self)
        time.sleep(0.2)
        self.assertTrue(slskshare.claim(self.dir, other.pid))
        self.assertFalse(slskshare.claim(self.dir, os.getpid()))  # a search holds it: no sign-in check now
        slskshare.unclaim(self.dir, os.getpid())  # (not this one's: left alone)
        self.assertEqual(slskshare.busy(self.dir), other.pid)
        slskshare.pause(self.dir, os.getpid(), wait=0)  # (nor taken over by a pause)
        self.assertEqual(slskshare.busy(self.dir), other.pid)
        cli = lambda *a: subprocess.run([sys.executable, os.path.join(HERE, "slskshare.py"), *a, self.dir,
                                         str(os.getpid())], capture_output=True, text=True, timeout=10)
        self.assertEqual(cli("claim").returncode, 1)
        slskshare.unclaim(self.dir, other.pid)
        self.assertEqual(slskshare.busy(self.dir), 0)
        self.assertEqual(cli("claim").returncode, 0)
        self.assertEqual(slskshare.busy(self.dir), os.getpid())
        self.assertTrue(slskshare.claim(self.dir, os.getpid()))  # (already its own)
        self.assertEqual(cli("unclaim").returncode, 0)
        self.assertEqual(slskshare.busy(self.dir), 0)
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(slskshare.BUSY)
                          and n != slskshare.BUSY + ".lock"], [])  # (the lock alone stays: never a stale note)

    def test_a_sign_in_with_a_quote_or_line_break_is_never_used(self):
        for user, pw in (("someone", 'a"b'), ("some\none", "pw"), ("someone", "pw\nextra = 1"), ("someone", "a\\b"),
                         ("", "pw"), ("someone", "")):
            self.assertFalse(slskshare.usable(user, pw), (user, pw))
        self.assertTrue(slskshare.usable("some one", "p@ss w0rd!"))
        for keyed in ('a"b', "pw\nx"):
            with mock.patch.object(slskshare.subprocess, "run", side_effect=[
                    subprocess.CompletedProcess([], 0, '    "acct"<blob>="someone"\n', ""),
                    subprocess.CompletedProcess([], 0, keyed + "\n", "")]):
                self.assertEqual(KEYCHAIN(), ("", ""))

    def test_a_search_starting_as_slskd_starts_stops_it(self):
        """soulseek.sh writes its note (BUSY) and then looks for slskd (PIDF); a start writes PIDF and then looks
        at BUSY. A search that began between the turn's first look and PIDF is still seen."""
        looks = iter([0, os.getpid()])  # the turn's look: nobody; the look after PIDF: soulseek.sh
        with mock.patch.object(slskshare, "busy", lambda d: next(looks, os.getpid())):
            self.sh.step()
        self.assertFalse(self.sh.running())
        self.assertEqual(self.sh.state["state"], "paused")
        self.assertFalse(os.path.exists(os.path.join(self.dir, slskshare.PIDF)))

    def test_pause_waits_until_slskd_has_ended(self):
        self.sh.tick = 0.05
        t = threading.Thread(target=self.sh.run)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.sh.done.set)
        for _ in range(100):
            if self.sh.running():
                break
            time.sleep(0.02)
        pid = self.sh.proc.pid
        started = time.time()
        slskshare.pause(self.dir, os.getpid(), wait=10)
        self.assertFalse(slskshare._alive(pid))
        self.assertLess(time.time() - started, 5)
        self.assertEqual(slskshare.busy(self.dir), os.getpid())
        # From soulseek.sh (no slskd running): it writes its note and returns at once.
        self.sh.done.set()
        t.join(5)
        os.remove(os.path.join(self.dir, slskshare.BUSY))
        r = subprocess.run([sys.executable, os.path.join(HERE, "slskshare.py"), "pause", self.dir, str(os.getpid())],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(slskshare.busy(self.dir), os.getpid())

    def test_waits_and_a_turned_down_sign_in_are_kept_across_restarts(self):
        """launchd starts The Crate again at once when it ends: no new sign-in before the wait is up."""
        self.stub("Failed to reconnect: The server rejected login attempt: INVALIDPASS")
        self.sh.step()
        self.settle()
        self.assertEqual(self.sh.state["state"], "refused")
        again = self.sharer()
        self.stub()
        again.not_before = 0
        again.step()
        self.assertFalse(again.running())  # the same sign-in isn't tried again
        with open(os.path.join(self.dir, slskshare.STATE)) as f:
            kept = f.read()
        self.assertNotIn("pw-for-test", kept)
        self.assertNotIn(hashlib.sha256(b"someone\0pw-for-test").hexdigest(), kept)  # (salted, slow)
        self.creds = ("someone", "a-new-one")
        again.not_before = 0
        again.step()
        self.assertTrue(again.running())
        # A start just now: the next run waits out GAP from it.
        third = self.sharer()
        self.assertGreaterEqual(third.not_before, again.started + slskshare.GAP)
        third.step()
        self.assertIsNone(third.proc)
        again.stop("waiting")
        # A long backoff is kept as it was.
        again.not_before, again.fails = time.time() + 1800, 4
        again._save()
        fourth = self.sharer()
        self.assertGreater(fourth.not_before - time.time(), 1700)
        self.assertEqual(fourth.fails, 4)

    def test_stops_for_the_day_after_the_daily_cap(self):
        sh = self.sh = self.sharer(daily=1100)  # (stops at 990: limit())
        self.logged_in = True
        sh.step()
        self.assertTrue(sh.running())
        for ups in ([("a", 600)], [("a", 900)], [("a", 900)], [("a", 900), ("b", 50)]):  # listed again: once
            self.uploads = ups
            sh.counted = 0
            sh.step()
            self.assertTrue(sh.running())
        self.assertEqual(slskshare.sent_today(self.dir), 950)
        self.uploads = [("a", 900), ("b", 200)]
        sh.counted = 0
        sh.step()
        self.assertFalse(sh.running())
        self.assertEqual(sh.state["state"], "capped")
        tomorrow = time.localtime(time.time() + 86400)
        self.assertEqual(time.localtime(sh.state["until"])[:3], tomorrow[:3])
        # The Crate started again: still done for today.
        again = self.sharer(daily=1100)
        again.not_before = 0
        again.step()
        self.assertFalse(again.running())
        self.assertEqual(again.state["state"], "capped")
        self.assertEqual(slskshare.status(self.dir, True)["state"], "capped")
        # The next day it shares again, and the same uploads listed again count nothing.
        later = time.time() + 86400
        with mock.patch.object(slskshare, "_now", lambda: later):
            again.step()
            self.assertTrue(again.running())
            again.counted = 0
            again.step()
            self.assertEqual(slskshare.sent_today(self.dir), 0)

    def test_slskd_ends_when_the_crate_is_killed(self):
        code = (f"import sys, os; sys.path.insert(0, {HERE!r}); import slskshare\n"
                f"slskshare.keychain = lambda: ('someone', 'pw')\n"
                f"s = slskshare.Sharer({self.dir!r}, {self.music!r}, lambda: True, binary={self.bin!r})\n"
                f"s.step(); print(s.proc.pid, s.watcher.pid, flush=True); os._exit(0)\n")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        pid, watcher = map(int, out.stdout.split())
        for _ in range(50):  # the watcher looks every 2 seconds
            if not slskshare._alive(pid):
                break
            time.sleep(0.2)
        alive = slskshare._alive(pid)
        for p in (pid, watcher):
            try:
                os.kill(p, 9)
            except OSError:
                pass
        self.assertFalse(alive)

    def unlock(self):
        """Every folder under the test's own made this user's again (a test locks some), so it can be cleaned up."""
        for r, dirs, _ in os.walk(self.dir):
            for d in dirs:
                if not os.path.islink(os.path.join(r, d)):
                    os.chmod(os.path.join(r, d), 0o700)

    def stuck(self, name):
        """os.unlink failing for files of this name, as a locked file's does."""
        real = os.unlink
        def unlink(p, *a, **k):
            if os.path.basename(p) == name:
                raise PermissionError(1, "Operation not permitted")
            return real(p, *a, **k)
        return mock.patch.object(slskshare.os, "unlink", unlink)

    def test_the_upload_deadline_is_looked_at_every_signed_in_turn(self):
        """slskd's API back after an outage, signed in, and a count that fails just before the deadline: slskd is
        stopped once UNCOUNTED has passed, never only at the next scheduled count (30 s on)."""
        self.logged_in = True
        answer = self.answer
        t = time.localtime()
        clock = [time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 9, 0, 0, 0, 0, -1))]
        with mock.patch.object(slskshare, "_now", lambda: clock[0]), \
                mock.patch.object(slskshare, "_mono", lambda: clock[0]):
            self.sh.step()
            self.sh.step()
            self.assertTrue(self.sh.running())
            good = self.sh.good
            def ans(path):
                if path == "transfers/uploads" or (path == "server" and 18 <= clock[0] - good < 138):
                    raise OSError("no answer")
                return answer(path)
            self.answer = ans
            while self.sh.running() and clock[0] - good < 600:
                clock[0] += 1
                self.sh.step()
            stopped = clock[0]
        self.assertFalse(self.sh.running())
        self.assertLessEqual(stopped - good, slskshare.UNCOUNTED + slskshare.TICK)

    def test_the_upload_deadline_signed_out_is_never_an_unanswered_sign_in(self):
        """Signed out just as the uploads' deadline comes: slskd stops, but no sign-in is noted as unanswered (the
        server had no time to answer: NO_ANSWER hadn't passed)."""
        self.logged_in = True
        awake = [10000.0]
        with mock.patch.object(slskshare, "_mono", lambda: awake[0]):
            self.sh.step()
            self.sh.step()
            self.assertTrue(self.sh.running())
            self.logged_in = False
            self.sh.out_since = 0.0  # (as after slskd's API didn't answer for a while)
            awake[0] = self.sh.good + slskshare.UNCOUNTED
            self.sh.step()
        self.assertFalse(self.sh.running())
        runs = slskshare._load(os.path.join(self.dir, slskshare.ACCOUNT), {}).get("runs", [])
        self.assertNotIn("noanswer", [r.get("login") for r in runs])
        self.assertNotIn("offline", [r.get("login") for r in runs])

    def test_a_folder_the_scan_cant_read_moves_the_share_aside(self):
        """A folder in the share that can't be listed (or whose entries can't be looked at) may still hold a song
        slskd knows the path of: the share is moved aside whole, never left as it is."""
        self.addCleanup(self.unlock)
        self.song("a.mp3")
        self.song("Sub/b.mp3")
        self.approve("a.mp3", "Sub/b.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))
        self.approve("a.mp3")  # b thrown back
        os.chmod(os.path.join(self.sh.share, "Sub"), 0o100)  # (it can be gone through, not listed)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            slskshare.links(self.dir, self.music, self.sh.share)
        self.assertFalse(os.path.exists(os.path.join(self.sh.share, "Sub", "b.mp3")))
        self.assertTrue(os.path.exists(os.path.join(self.sh.share, "a.mp3")))
        self.assertTrue(os.path.exists(os.path.join(self.music, "Sub", "b.mp3")))

    def test_a_folder_named_like_one_moved_aside_is_never_swept_unless_the_crate_moved_it(self):
        """Only the folders The Crate itself moved aside are tidied: one made by hand under the same kind of name
        is never touched, its songs never removed nor moved."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        mine = os.path.join(parent, slskshare.RETIRED + "0123abcd")
        os.makedirs(mine)
        self.song("a.mp3")
        os.link(os.path.join(self.music, "a.mp3"), os.path.join(mine, "a.mp3"))  # (a second name of a song)
        with open(os.path.join(mine, "only.mp3"), "wb") as f:
            f.write(b"only copy")
        self.approve("a.mp3")
        for _ in range(2):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
            self.assertEqual(sorted(os.listdir(mine)), ["a.mp3", "only.mp3"])
        self.assertTrue(slskshare.unshare(parent))
        self.assertEqual(sorted(os.listdir(mine)), ["a.mp3", "only.mp3"])
        self.assertEqual(self.trash(), {})

    def test_a_stuck_link_in_a_folder_moved_aside_is_never_counted_as_free(self):
        """A link that couldn't be removed (the reason its folder was moved aside), its song since thrown away:
        that room can't be freed by the next look, so it is never counted as free."""
        self.song("gone.mp3", b"x" * 100000)
        self.approve("gone.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))
        self.approve()
        with self.stuck("gone.mp3"), mock.patch.object(sys, "stderr", io.StringIO()):
            slskshare.links(self.dir, self.music, self.sh.share)
        parent = os.path.dirname(self.sh.share)
        self.assertEqual(len([n for n in os.listdir(parent) if slskshare.RETIRED_NAME.fullmatch(n)]), 1)
        os.remove(os.path.join(self.music, "gone.mp3"))
        self.assertEqual(slskshare.held(self.dir), 0)

    def test_a_song_that_cant_be_moved_is_never_copied_to_the_trash_again_and_again(self):
        """A song put in the share by hand, in a folder that won't let it be moved: never a copy in the Trash (a
        move that can't remove the original), look after look; the song stays, never shared."""
        self.addCleanup(self.unlock)
        self.song("a.mp3")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        sub = os.path.join(self.sh.share, "Sub")
        os.makedirs(sub)
        with open(os.path.join(sub, "mine.mp3"), "wb") as f:
            f.write(b"only copy")
        os.chmod(sub, 0o500)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            for _ in range(3):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(self.trash(), {})
        self.assertEqual(self.shared(), {"a.mp3"})
        kept = [os.path.join(r, f) for r, _, fs in os.walk(os.path.dirname(self.sh.share)) for f in fs
                if f == "mine.mp3"]
        self.assertEqual([open(p, "rb").read() for p in kept], [b"only copy"])

    def test_a_song_moved_into_the_share_under_another_name_is_never_removed(self):
        """A link The Crate made removed by hand, and the song itself moved into the share under another name: the
        same file, but not the entry The Crate made, so it goes to the Trash, never removed."""
        self.song("a.mp3", b"the song")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        os.remove(os.path.join(self.sh.share, "a.mp3"))
        os.rename(os.path.join(self.music, "a.mp3"), os.path.join(self.sh.share, "mine.mp3"))  # (its only copy)
        slskshare.links(self.dir, self.music, self.sh.share)
        self.assertEqual(self.shared(), set())
        self.assertEqual(list(self.trash().values()), [b"the song"])

    def test_links_moved_aside_and_made_again_are_both_removed_never_trashed(self):
        """The share moved aside and its links made again in a new one: the same song has a link in each. Turning
        sharing off before the next look removes both (each The Crate's), and nothing goes to the Trash."""
        self.song("a.mp3")
        self.song("b.mp3")
        self.approve("a.mp3", "b.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 2)
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))
        self.approve("a.mp3")  # b thrown back, and its link stuck: the share moved aside, a linked again
        with self.stuck("b.mp3"), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        parent = os.path.dirname(self.sh.share)
        (aside,) = [n for n in os.listdir(parent) if slskshare.RETIRED_NAME.fullmatch(n)]
        self.assertTrue(os.path.exists(os.path.join(parent, aside, "a.mp3")))
        self.assertTrue(slskshare.unshare(parent))
        self.assertEqual(self.trash(), {})
        self.assertEqual([f for _, _, fs in os.walk(parent) for f in fs], [])
        self.assertTrue(all(os.path.exists(os.path.join(self.music, r)) for r in ("a.mp3", "b.mp3")))


    def test_a_folder_renamed_only_in_case_never_sends_its_songs_to_the_trash(self):
        """An artist's folder renamed only in case in the library, while a hidden file (.DS_Store) keeps the share's
        folder under its old case: the disk takes both names as one, so its song stays shared, never sent to the
        Trash or into a folder beside the share look after look."""
        self.song("dj/Track.mp3", b"the song")
        self.approve("dj/Track.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        if not os.path.exists(os.path.join(self.music, "DJ", "Track.mp3")):
            self.skipTest("this disk tells names apart by case")
        os.rename(os.path.join(self.music, "dj"), os.path.join(self.music, "DJ"))
        os.remove(os.path.join(self.dir, "safety-ok.tsv"))
        self.approve("DJ/Track.mp3")
        open(os.path.join(self.sh.share, "dj", ".DS_Store"), "w").close()
        parent = os.path.dirname(self.sh.share)
        for _ in range(3):
            self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        blocked = os.path.join(self.dir, "blocked")
        open(blocked, "w").close()
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(blocked, ".Trash")):
            for _ in range(2):
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        self.assertEqual(self.trash(), {})
        self.assertEqual([n for n in os.listdir(parent) if n.startswith(slskshare.RETIRED)], [])
        self.assertEqual({r.lower() for r in self.shared() if not os.path.basename(r).startswith(".")}, {"dj/track.mp3"})
        with open(os.path.join(self.music, "DJ", "Track.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"the song")
        self.assertEqual(slskshare._fold("Cafe\u0301 X"), slskshare._fold("CAF\u00c9 x"))

    def test_a_record_that_cant_be_read_is_made_again_never_stops_sharing(self):
        """A damaged record (a path with a NUL in it, or nesting too deep to read) is taken as none: sharing goes
        on, never stopped for good by an error."""
        self.song("a.mp3")
        self.approve("a.mp3")
        made = os.path.join(self.dir, slskshare.MADE)
        disk = os.stat(os.path.join(self.dir, slskshare.LINKS) if os.path.isdir(
            os.path.join(self.dir, slskshare.LINKS)) else self.dir).st_dev
        for bad in (json.dumps({"links": [["Music/a\u0000.mp3", disk, 1]], "retired": []}), "[" * 100000):
            with self.subTest(bad=bad[:20]), mock.patch.object(sys, "stderr", io.StringIO()):
                os.makedirs(os.path.join(self.dir, slskshare.LINKS), exist_ok=True)
                with open(made, "w") as f:
                    f.write(bad)
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
                self.assertEqual(self.shared(), {"a.mp3"})
                with open(made, "w") as f:
                    f.write(bad)
                self.assertTrue(slskshare.unshare(os.path.join(self.dir, slskshare.LINKS)))
                self.assertEqual(self.shared(), set())
                self.assertEqual(self.trash(), {})

    def test_folders_moved_aside_before_a_record_was_kept_are_tidied_when_only_links(self):
        """A record made again (none, or the version before's) knows no folder moved aside: one of that exact name
        holding only links (a song's second name, a symbolic link) is The Crate's and tidied; one holding anything
        else (someone's only copy) is left whole."""
        self.song("a.mp3", b"the song")
        self.approve("a.mp3")
        parent = os.path.join(self.dir, slskshare.LINKS)
        os.makedirs(os.path.join(parent, "Not shared 0123abcd", "Sub"))
        os.link(os.path.join(self.music, "a.mp3"), os.path.join(parent, "Not shared 0123abcd", "Sub", "a.mp3"))
        os.symlink(os.path.join(self.music, "a.mp3"), os.path.join(parent, "Not shared 0123abcd", "b.mp3"))
        os.makedirs(os.path.join(parent, "Not shared 89abcdef"))
        os.link(os.path.join(self.music, "a.mp3"), os.path.join(parent, "Not shared 89abcdef", "a.mp3"))
        with open(os.path.join(parent, "Not shared 89abcdef", "mine.mp3"), "wb") as f:
            f.write(b"only copy")
        for old in (None, "[]"):
            with self.subTest(old=old):
                if old is not None:
                    os.makedirs(os.path.join(parent, "Not shared 0123abcd"))
                    os.symlink(os.path.join(self.music, "a.mp3"), os.path.join(parent, "Not shared 0123abcd", "c.mp3"))
                    with open(os.path.join(self.dir, slskshare.MADE), "w") as f:
                        f.write(old)
                self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
                self.assertFalse(os.path.lexists(os.path.join(parent, "Not shared 0123abcd")))
                self.assertEqual(sorted(os.listdir(os.path.join(parent, "Not shared 89abcdef"))), ["a.mp3", "mine.mp3"])
                self.assertEqual(self.trash(), {})
                with open(os.path.join(self.music, "a.mp3"), "rb") as f:
                    self.assertEqual(f.read(), b"the song")


    def test_a_song_with_every_name_in_a_folder_moved_aside_is_never_removed(self):
        """A folder of that exact name whose song has two names, both in it (no copy anywhere else): neither is
        a link to anything outside, so the folder is never taken as The Crate's and the song stays whole. Nor is
        such a song in the share itself ever taken for one of its links."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        box = os.path.join(parent, "Not shared 0123abcd")
        os.makedirs(box)
        with open(os.path.join(box, "a.mp3"), "wb") as f:
            f.write(b"only copy")
        os.link(os.path.join(box, "a.mp3"), os.path.join(box, "b.mp3"))
        os.makedirs(os.path.join(parent, "Music"))
        with open(os.path.join(parent, "Music", "c.mp3"), "wb") as f:
            f.write(b"only copy too")
        os.link(os.path.join(parent, "Music", "c.mp3"), os.path.join(parent, "Music", "d.mp3"))
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertEqual(sorted(os.listdir(box)), ["a.mp3", "b.mp3"])
        with open(os.path.join(box, "a.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"only copy")
        self.assertEqual(sorted(self.trash().values()), [b"only copy too", b"only copy too"])

    def test_a_song_whose_only_names_are_in_two_folders_moved_aside_is_never_removed(self):
        """No record, and a song's only two names each in a different folder moved aside: each folder alone looks
        like it holds a link to something outside, but no name is left outside them all, so neither is taken."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        one, two = (os.path.join(parent, "Not shared " + n) for n in ("0123abcd", "89abcdef"))
        os.makedirs(one)
        os.makedirs(two)
        with open(os.path.join(one, "a.mp3"), "wb") as f:
            f.write(b"only copy")
        os.link(os.path.join(one, "a.mp3"), os.path.join(two, "a.mp3"))
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        kept = [os.path.join(d, "a.mp3") for d in (one, two) if os.path.exists(os.path.join(d, "a.mp3"))]
        self.assertTrue(kept or self.trash())
        for p in kept:
            with open(p, "rb") as f:
                self.assertEqual(f.read(), b"only copy")
        self.assertEqual(len(kept) + len(self.trash()), 2)

    def test_a_song_the_first_look_missed_is_never_taken_for_a_link(self):
        """No record, and the look that counts each song's names there can't see one (it came in meanwhile, or
        couldn't be looked at for a moment): it is never taken for The Crate's, so it goes to the Trash whole."""
        parent = os.path.join(self.dir, slskshare.LINKS)
        os.makedirs(os.path.join(parent, "Music"))
        mine = os.path.join(parent, "Music", "mine.mp3")
        with open(mine, "wb") as f:
            f.write(b"only copy")
        real, failed = os.lstat, []

        def lstat(p, *a, **k):
            if os.fspath(p) == mine and not failed:
                failed.append(p)
                raise PermissionError(1, "busy", p)
            return real(p, *a, **k)
        with mock.patch.object(slskshare.os, "lstat", lstat), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertTrue(failed)
        self.assertEqual(list(self.trash().values()) or [open(mine, "rb").read()], [b"only copy"])

    def test_the_version_befores_record_never_takes_a_song_moved_in_beside_its_link(self):
        """The record the version before kept ([disk, inode] only) and the song itself moved from the library into
        the share under another name beside its link: no name of it is left outside, so neither is taken for
        The Crate's link and the song is never removed (to the Trash whole)."""
        self.song("a.mp3", b"the song")
        self.approve("a.mp3")
        self.assertEqual(slskshare.links(self.dir, self.music, self.sh.share), 1)
        parent = os.path.join(self.dir, slskshare.LINKS)
        st = os.stat(os.path.join(self.sh.share, "a.mp3"))
        with open(os.path.join(self.dir, slskshare.MADE), "w") as f:
            json.dump([[st.st_dev, st.st_ino]], f)
        os.rename(os.path.join(self.music, "a.mp3"), os.path.join(self.sh.share, "b.mp3"))
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertTrue(slskshare.unshare(parent))
        self.assertIn(b"the song", self.trash().values())

    def test_a_name_changed_only_in_case_on_a_disk_that_tells_case_apart(self):
        """On a case-sensitive disk, a song renamed only in case (a.mp3 to A.mp3) is shared once, under its new
        name: the old link goes, and turning sharing off sends nothing to the Trash."""
        if sys.platform != "darwin" or not shutil.which("hdiutil"):
            self.skipTest("needs macOS's hdiutil for a case-sensitive disk")
        img, mnt = os.path.join(self.dir, "cs.dmg"), os.path.join(self.dir, "cs")
        made = subprocess.run(["hdiutil", "create", "-size", "8m", "-fs", "Case-sensitive APFS", "-volname", "cstest",
                               "-quiet", img], capture_output=True)
        if made.returncode or subprocess.run(["hdiutil", "attach", "-nobrowse", "-mountpoint", mnt, "-quiet", img],
                                             capture_output=True).returncode:
            self.skipTest("couldn't make a case-sensitive disk")
        self.addCleanup(subprocess.run, ["hdiutil", "detach", "-force", "-quiet", mnt], capture_output=True)
        app, music = os.path.join(mnt, "app"), os.path.join(mnt, "app", "Music")
        os.makedirs(music)
        share = os.path.join(app, slskshare.LINKS, "Music")
        with open(os.path.join(music, "a.mp3"), "wb") as f:
            f.write(b"the song")

        def approve(rel):
            st = os.stat(os.path.join(music, rel))
            with open(os.path.join(app, "safety-ok.tsv"), "w") as f:
                f.write(f"{rel}\t{st.st_size}\t{int(st.st_mtime)}\t1\n")
        approve("a.mp3")
        with mock.patch.object(slskshare, "_trash_dir", lambda: os.path.join(mnt, ".Trash")):
            self.assertEqual(slskshare.links(app, music, share), 1)
            os.rename(os.path.join(music, "a.mp3"), os.path.join(music, "A.mp3"))
            approve("A.mp3")
            self.assertEqual(slskshare.links(app, music, share), 1)
            self.assertEqual(os.listdir(share), ["A.mp3"])
            self.assertTrue(slskshare.unshare(os.path.join(app, slskshare.LINKS)))
            self.assertEqual(os.listdir(share) if os.path.isdir(share) else [], [])
            self.assertFalse(os.path.isdir(os.path.join(mnt, ".Trash")) and os.listdir(os.path.join(mnt, ".Trash")))
        with open(os.path.join(music, "A.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"the song")


class Open(unittest.TestCase):
    """The Crate is open: its menu-bar app runs, or one of its pages said so lately (alive.js)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.app = os.path.join(self.dir, "The Crate.app")
        os.makedirs(os.path.join(self.app, "Contents", "MacOS"))
        import plistlib
        with open(os.path.join(self.app, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleExecutable": "TheCrate"}, f)
        self.exe = os.path.join(self.app, "Contents", "MacOS", "TheCrate")
        self.ps, self.now = [], 1000.0
        for p in (mock.patch.object(slskshare, "_ps", lambda: self.ps),
                  mock.patch.object(slskshare, "_now", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)

    def later(self, s):
        self.now += s

    def test_the_server_alone_is_not_open(self):
        o = slskshare.Open(self.app)
        self.ps = [f"{self.exe} job {self.dir}/", "/usr/bin/python3 app.py"]  # app.py, run by launchd all the time
        self.assertFalse(o())
        self.assertFalse(slskshare.Open(None)())

    def test_the_menu_bar_app_running_is_open_and_quitting_it_closes(self):
        o = slskshare.Open(self.app)
        o.beat("page1")
        self.later(10)
        self.ps = [self.exe]
        self.assertTrue(o())
        self.later(60)
        o.beat("page1")  # a page left open
        self.ps = []  # Quit
        self.later(6)
        self.assertFalse(o())  # pages opened before Quit don't keep it open
        self.later(1)
        o.beat("page1")
        self.assertFalse(o())
        self.later(1)
        o.beat("page2")  # opened (or reloaded) after
        self.assertTrue(o())
        self.ps = [self.exe + " -NSDocumentRevisionsDebugMode YES"]  # (opened with options)
        self.later(6)
        self.assertTrue(o())

    def test_a_page_is_open_until_it_closes_or_goes_quiet(self):
        o = slskshare.Open(None)  # (a copy installed without the app: the pages alone)
        self.assertFalse(o())
        o.beat("p")
        self.assertTrue(o())
        o.beat("p", gone=True)  # the tab closed
        self.assertFalse(o())
        o.beat("q")
        self.later(9 * 60)
        self.assertTrue(o())
        self.later(2 * 60)  # no word for over 10 minutes (the Mac asleep, the browser killed)
        self.assertFalse(o())
        o.beat("")  # (nonsense ignored)
        self.assertFalse(o())


class AppSide(unittest.TestCase):
    """app.py's side: when to share, and the page's sign-in check."""

    def setUp(self):
        import app
        self.app = app

    def test_shares_only_when_on_seen_and_open(self):
        app = self.app
        opts = {"share": True, "shareSeen": False}
        is_open = [True]
        with mock.patch.object(app, "share_on", lambda: opts["share"]), \
                mock.patch.object(app.dj, "options", lambda d: opts), \
                mock.patch.object(app, "OPEN", lambda: is_open[0]):
            self.assertFalse(app.share_now())  # an update brought sharing: nothing until its notice is seen
            opts["shareSeen"] = True
            self.assertTrue(app.share_now())
            is_open[0] = False
            self.assertFalse(app.share_now())
            is_open[0], opts["share"] = True, False
            self.assertFalse(app.share_now())
        self.assertIs(app.SHARE.want, app.share_now)

    def check(self, out, timeout=False, busy=None, searched=None, during=None):
        """soulseek_login with a stand-in sockseek and Keychain; what sockseek was given, and what came back.
        busy: the process id of a search already signed in (its note, BUSY)."""
        app, seen, real = self.app, {}, subprocess.run
        def run(args, **kw):
            if args[0] == "ps":  # (slskshare.busy() asking what holds BUSY)
                return real(args, **kw)
            if args[0] == app.SOCKSEEK:
                seen["args"] = list(args)
                conf = args[args.index("--config") + 1]
                seen["mode"] = os.stat(conf).st_mode & 0o777
                with open(conf) as f:
                    seen["conf"] = f.read()
                seen["conf_path"] = conf
                seen["held"] = app.SHARE.held
                seen["busy"] = app.slskshare.busy(app.DIR)
                if seen.get("during"):
                    seen["during"]()
                if timeout:
                    raise subprocess.TimeoutExpired(args, 90)
                return subprocess.CompletedProcess(args, 0, out, "")
            if args[0] == "security":
                return subprocess.CompletedProcess(args, 1 if "delete" in args[1] else 0, "", "")
            raise AssertionError(args)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        if busy:
            self.assertTrue(app.slskshare.claim(d, busy))
        if searched is not None:
            with open(os.path.join(d, slskshare.SEARCHED), "w") as f:
                f.write(f"{int(searched)}\n")
        if during:
            seen["during"] = during
        with mock.patch.object(app.subprocess, "run", run), mock.patch.object(app, "DIR", d), \
                mock.patch.object(app.os, "access", lambda p, m: True), \
                mock.patch.object(app.slskshare, "reachable", lambda *a, **k: True), \
                mock.patch.object(app.slskshare, "note", lambda *a, **k: None), \
                mock.patch.dict(app._slsk_try, at=0.0), mock.patch.object(app.SHARE, "held", 0), \
                mock.patch.object(app.SHARE, "_save", lambda: None):
            said = app.soulseek_login("crate-test", "pw-for-test")
            seen["after"] = app.SHARE.held
            seen["busy_after"] = app.slskshare.busy(d)
            seen["searched"] = app.slskshare.search_wait(d)
        return said, seen

    def test_sign_in_check_keeps_the_password_off_the_command_line(self):
        sc = dict(self.app._login)
        said, seen = self.check("Results: 3\n")
        self.assertEqual(said, "")
        self.assertNotIn("pw-for-test", " ".join(seen["args"]))
        self.assertNotIn("--pass", seen["args"])
        self.assertEqual(seen["mode"], 0o600)
        self.assertIn("password = pw-for-test", seen["conf"])
        self.assertFalse(os.path.exists(seen["conf_path"]))  # removed after
        self.assertEqual((seen["held"], seen["after"]), (1, 0))  # sharing paused for it, then free again
        self.assertEqual((seen["busy"], seen["busy_after"]), (os.getpid(), 0))  # signed in as its own BUSY, then off
        self.assertEqual(self.app._login, sc)  # SoundCloud's sign-in record untouched (its own `_login`)

    def test_sign_in_check_always_lets_sharing_go_on(self):
        for out, timeout in (("", True), ("Login failed: INVALIDPASS", False), ("Exception: boom", False)):
            said, seen = self.check(out, timeout)
            self.assertTrue(said)
            self.assertEqual(seen["after"], 0, out)
        app = self.app
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with mock.patch.object(app, "_slsk_check", side_effect=RuntimeError("boom")), mock.patch.object(app, "DIR", d), \
                mock.patch.object(app.SHARE, "held", 0), mock.patch.dict(app._slsk_try, at=0.0), \
                mock.patch.object(app.SHARE, "_save", lambda: None), \
                mock.patch.object(app.os, "access", lambda p, m: True):
            with self.assertRaises(RuntimeError):
                app.soulseek_login("crate-test", "pw-for-test")
            self.assertEqual(app.SHARE.held, 0)
            self.assertEqual(app.slskshare.busy(d), 0)

    def test_no_sign_in_check_while_a_search_is_signed_in(self):
        """soulseek.sh (or soulseek-login.sh) holds BUSY: a second sign-in as the same name would end its session."""
        search = holder(self)
        time.sleep(0.2)
        said, seen = self.check("Results: 3\n", busy=search.pid)
        self.assertEqual(said, "Soulseek is searching right now. Try again once it's done.")
        self.assertNotIn("args", seen)  # sockseek never ran
        self.assertEqual(seen["busy_after"], search.pid)  # its note left alone
        self.assertEqual(seen["after"], 0)
        self.assertEqual(self.app._slsk_try["at"], 0.0)  # (and no 20-second wait for the next try)

    def test_one_sign_in_check_at_a_time_from_any_tab(self):
        app = self.app
        self.assertTrue(app._slsk_one.acquire(blocking=False))  # (another tab's check, running)
        try:
            said, seen = self.check("Results: 3\n")
        finally:
            app._slsk_one.release()
        self.assertEqual(said, "Soulseek is already checking a sign-in. Try again once it's done.")
        self.assertNotIn("args", seen)
        self.assertEqual(self.check("Results: 3\n")[0], "")  # (once it's done)

    def test_the_test_search_keeps_the_searches_apart(self):
        said, seen = self.check("Results: 3\n", searched=time.time() - 10)  # a sync searched just now
        self.assertTrue(said.startswith("Soulseek needs a short break between searches"), said)
        self.assertNotIn("args", seen)
        self.assertEqual(seen["busy_after"], 0)  # (its note given back)
        said, seen = self.check("Results: 3\n", searched=time.time() - 300)
        self.assertEqual(said, "")
        self.assertGreater(seen["searched"], 200)  # the next sync's search waits for it

    def test_the_searches_wait_counts_from_the_end_of_the_test_search(self):
        """Signing in can take a minute: the next sync's searches wait WINDOW after the test search, not after it
        began. A sign-in that failed made no search: the wait stays as it was."""
        clock = [time.time()]
        def slow():
            clock[0] += 60
        with mock.patch.object(slskshare, "_now", lambda: clock[0]):
            said, seen = self.check("Results: 3\n", during=slow)
            self.assertEqual(said, "")
            self.assertEqual(seen["searched"], slskshare.WINDOW)  # (the clock is the one after the search)
            for out in ("The server rejected login attempt: INVALIDPASS",
                        "The server rejected login attempt: SVRFULL", TIMED_OUT):
                said, seen = self.check(out, searched=clock[0] - 300)
                self.assertNotEqual(said, "", out)
                self.assertEqual(seen["searched"], 0, out)  # (the earlier search, 300 s ago: no wait)
                said, seen = self.check(out)
                self.assertEqual(seen["searched"], 0, out)
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            sh = f.read()
        out_at = sh.index('OUT="$("$SOCKSEEK"')
        self.assertIn('date +%s >"$SEARCHED"', sh[out_at:])  # noted again once the search ended
        self.assertIn('printf \'%s\\n\' "$WAS" >"$SEARCHED"', sh[out_at:])  # put back when it never searched

    def test_a_search_made_keeps_its_spacing_whatever_the_sign_in_lines_say(self):
        """sockseek searched, then logged a lost sign-in: the search still counts, so the spacing is never put back."""
        clock = [time.time()]
        with mock.patch.object(slskshare, "_now", lambda: clock[0]):
            for out in (TIMED_OUT + "Results: 3\n", "Searching: Daft Punk\n" + TIMED_OUT):
                _, seen = self.check(out, searched=clock[0] - 300)
                self.assertEqual(seen["searched"], slskshare.WINDOW, out)
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            sh = f.read()
        self.assertIn("RAN=\"$(echo \"$OUT\" | grep -i -E 'SongJob|search|result')\"", sh)
        self.assertLess(sh.index("RAN="), sh.index('OUT="$(echo "$OUT" | grep -v'))  # (before the search lines go)
        self.assertIn('if [ -z "$RAN" ] && {', sh)

    def test_a_full_server_is_not_a_wrong_password_at_the_sign_in_check(self):
        said, _ = self.check("The server rejected login attempt: SVRFULL")
        self.assertNotIn("different password", said)
        self.assertIn("server", said)
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            sh = f.read()
        self.assertIn("SERVERSIDE='SVRFULL|SVRPRIVATE|INVALIDVERSION'", sh)
        self.assertLess(sh.index('grep -v -i -E "$SERVERSIDE"'), sh.index("Soulseek said no"))

    def test_a_result_named_like_a_refusal_is_not_one(self):
        said, _ = self.check("Results: 1\nArtist - Unauthorized (Wrong Password Remix).mp3\n")
        self.assertEqual(said, "")

    def test_the_sign_in_script_takes_its_turn_before_changing_the_keychain(self):
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            text = f.read()
        self.assertLess(text.index('slskshare.py" claim'), text.index("delete-generic"))
        self.assertIn(".soulseek-searched", text)

    def test_the_sharing_switch_stays_with_a_sign_in_problem(self):
        with open(os.path.join(HERE, "index.html")) as f:
            page = f.read()
        self.assertIn("$('slskShareBox').hidden = !s.soulseekReady && !sh.on;", page)

    def test_a_quote_or_line_break_in_the_sign_in_is_refused(self):
        app = self.app
        with mock.patch.dict(app._slsk_try, at=0.0):
            for user, pw in (("crate-test", 'p"w'), ("crate\ntest", "pw"), ("crate-test", "pw\nx")):
                self.assertIn("without quotes", app.soulseek_login(user, pw))

    def test_no_internet_at_the_sign_in_check_says_so(self):
        said, _ = self.check(NO_INTERNET.splitlines()[0])
        self.assertIn("Check the internet", said)
        self.assertNotIn("another name", said)

    def test_no_internet_at_the_sign_in_check_keeps_the_searches_spacing(self):
        """No internet: never signed in, so no search made, and the next sync's search never waits for it."""
        clock = [time.time()]
        with mock.patch.object(slskshare, "_now", lambda: clock[0]):
            for line in NO_INTERNET.splitlines()[:1] + ["Connection refused"]:
                said, seen = self.check(line, searched=clock[0] - 300)
                self.assertIn("Check the internet", said)
                self.assertEqual(seen["searched"], 0, line)
        with open(os.path.join(HERE, "soulseek-login.sh")) as f:
            sh = f.read()
        offline = re.search(r"^OFFLINE='([^']*)'", sh, re.M).group(1)
        self.assertIn('login failed|$SERVERSIDE|$OFFLINE"; }; then', sh)
        for line in NO_INTERNET.splitlines()[:1] + ["Connection refused"]:
            self.assertEqual(subprocess.run(["grep", "-q", "-i", "-E", offline], input=line, text=True).returncode,
                             0, line)


# ---------------------------------------------------------------------------------------------------------------
# The real slskd, against a pretend Soulseek server on this Mac (CRATE_SLSKD=<path>).

def _s(b):
    b = b.encode() if isinstance(b, str) else b
    return struct.pack("<I", len(b)) + b


class FakeServer:
    """Answers the sign-in as told: ok | INVALIDPASS | kick (ok, then "another client signed in")."""

    def __init__(self, mode):
        self.mode, self.logins, self.shared = mode, 0, None
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(c)
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _send(self, c, code, body=b""):
        try:
            c.sendall(struct.pack("<II", 4 + len(body), code) + body)
        except OSError:
            pass

    def _serve(self, c):
        buf = b""
        while True:
            try:
                d = c.recv(65536)
            except OSError:
                return
            if not d:
                return
            buf += d
            while len(buf) >= 8:
                n = struct.unpack("<I", buf[:4])[0]
                if len(buf) < 4 + n:
                    break
                code, body, buf = struct.unpack("<I", buf[4:8])[0], buf[8:4 + n], buf[4 + n:]
                if code == 35:  # SharedFoldersFiles
                    self.shared = struct.unpack("<II", body[:8])
                if code == 1:
                    self.logins += 1
                    if self.mode == "INVALIDPASS":
                        self._send(c, 1, b"\x00" + _s("INVALIDPASS"))
                    else:
                        self._send(c, 1, b"\x01" + _s("Welcome") + struct.pack("<I", 0x7f000001) +
                                   _s(hashlib.md5(b"x").hexdigest()) + b"\x00")
                        if self.mode == "kick":
                            threading.Timer(3, lambda: self._send(c, 41)).start()

    def close(self):
        self.sock.close()
        for c in self.conns:
            try:
                c.close()
            except OSError:
                pass


def real():
    """(slskd, its checksum) to run against FakeServer on this Mac, never Soulseek's own: the one CRATE_SLSKD names, or
    The Crate's, only while it is still the copy soulseek-share.sh checked and noted (managed())."""
    if os.environ.get("CRATE_SLSKD"):
        with open(os.environ["CRATE_SLSKD"], "rb") as f:
            return os.environ["CRATE_SLSKD"], hashlib.sha256(f.read()).hexdigest()
    for app in (HERE, os.path.expanduser("~/soundcloud-sync")):
        if slskshare.managed(slskshare.SLSKD, app):
            with open(os.path.join(app, slskshare.DIGEST)) as f:
                return slskshare.SLSKD, f.read().split()[0]
    return None, None


class RealSlskd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary, cls.sum = real()
        if not cls.binary:
            raise unittest.SkipTest("slskd isn't on this computer (soulseek-share.sh gets it)")

    def run_mode(self, mode, until):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        music = os.path.join(d, "Music")
        os.makedirs(os.path.join(music, "Sub"))
        os.makedirs(os.path.join(music, ".sockseek-staging"))
        for f in ("a.mp3", "b.flac", "To Buy.txt", ".index.sldl", "Sub/c.wav", ".sockseek-staging/x.mp3", "new.mp3"):
            with open(os.path.join(music, f), "w") as fh:
                fh.write("x")
        with open(os.path.join(d, "safety-ok.tsv"), "w") as fh:  # (new.mp3: not checked yet, so not shared)
            for f in ("a.mp3", "b.flac", "Sub/c.wav"):
                st = os.stat(os.path.join(music, f))
                fh.write(f"{f}\t{st.st_size}\t{int(st.st_mtime)}\t1\n")
        with open(os.path.join(d, slskshare.DIGEST), "w") as fh:
            fh.write(self.sum)
        srv = FakeServer(mode)
        self.addCleanup(srv.close)
        sh = slskshare.Sharer(d, music, lambda: True, binary=self.binary,
                              server=("127.0.0.1", srv.port))
        self.addCleanup(sh.stop)
        with mock.patch.object(slskshare, "keychain", lambda: ("crate-test", "not-a-password")):
            for _ in range(60):
                sh.step()
                if sh.state.get("state") in until:
                    break
                time.sleep(1)
        return sh, srv, d

    def test_shares_the_songs_only(self):
        sh, srv, d = self.run_mode("ok", ("sharing",))
        self.assertEqual(sh.state["state"], "sharing")
        self.assertEqual(sh.state["files"], 3)
        self.assertEqual(srv.shared[1], 3)  # what the server was told
        share = sh.api("shares")["local"][0]["id"]
        names = sorted(f["filename"].replace("\\", "/").split("/")[-1]
                       for x in sh.api(f"shares/{share}/contents") for f in x.get("files", []))
        self.assertEqual(names, ["a.mp3", "b.flac", "c.wav"])
        pid = sh.proc.pid
        sh.stop()
        self.assertFalse(slskshare._alive(pid))

    def test_turned_down(self):
        sh, srv, d = self.run_mode("INVALIDPASS", ("refused",))
        self.assertEqual(sh.state["state"], "refused")
        self.assertEqual(slskshare.account(d)["signin"], "refused")

    def test_kicked(self):
        sh, srv, d = self.run_mode("kick", ("kicked",))
        self.assertEqual(sh.state["state"], "kicked")


if __name__ == "__main__":
    unittest.main()
