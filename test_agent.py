"""Checks for "Have Claude download them" (app.py's /api/agent): the brief, and the one-click background run.

    python3 -m unittest test_agent

A stand-in plays claude (it notes how it was started, then waits), so the real one never runs and nothing is
clicked in anyone's Chrome. Terminal is never opened: in_terminal is replaced by a note. Temp folders only."""
import io, json, os, shutil, tempfile, time, unittest
from unittest import mock

import app

STAND_IN = """#!/bin/sh
if [ "$1" = "--help" ]; then echo "--chrome --permission-prompts --no-session-persistence --name"; exit 0; fi
if [ "$1" = "auth" ]; then echo '{"loggedIn": %s}'; exit 0; fi
pwd > "%s/cwd.txt"
for a in "$@"; do printf '%%s\\0' "$a"; done > "%s/args.txt"
sleep 30
"""


class Agent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dir = os.path.join(self.tmp, "crate")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.dir), os.makedirs(os.path.join(self.home, "Downloads"))
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            f.write("Artist - Song\thttps://soundcloud.com/a/song\thttps://hypeddit.com/a/song\n")
        self.claude = self.stand_in(True)
        self.terminal = []
        self.pids = []
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "SLSK", self.tmp),
                  mock.patch.object(app, "agent_app", lambda w: self.claude if w == "claude" else None),
                  mock.patch.object(app, "chrome_app", lambda: "/Applications/Google Chrome.app"),
                  mock.patch.object(app, "open_chrome", lambda page: False),
                  mock.patch.object(app, "in_terminal", lambda name, script: self.terminal.append(script)),
                  mock.patch.object(app, "state", lambda: {}),
                  mock.patch.dict(os.environ, {"HOME": self.home})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        for pid in self.pids:  # never leave a stand-in behind
            try:
                os.killpg(pid, 15)
                os.waitpid(pid, 0)
            except OSError:
                pass
        shutil.rmtree(self.tmp)

    def stand_in(self, signed_in):
        p = os.path.join(self.tmp, "claude")
        with open(p, "w") as f:
            f.write(STAND_IN % ("true" if signed_in else "false", self.tmp, self.tmp))
        os.chmod(p, 0o755)
        app._auth["at"] = 0.0
        return p

    def post(self, path, body):
        h = app.Handler.__new__(app.Handler)
        raw = json.dumps(body).encode()
        h.path = path
        h.headers = {"Host": f"localhost:{app.PORT}", "Origin": f"http://localhost:{app.PORT}", "Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        got = {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_POST()
        return got

    def run_file(self):
        with open(os.path.join(self.dir, ".agent-run.json")) as f:
            return json.load(f)

    def options(self, **o):
        with open(os.path.join(self.dir, "dj-settings.json"), "w") as f:
            json.dump(o, f)

    def wait_for(self, name):
        for _ in range(100):
            if os.path.exists(os.path.join(self.tmp, name)):
                time.sleep(0.1)  # let it finish writing
                with open(os.path.join(self.tmp, name)) as f:
                    return f.read()
            time.sleep(0.1)
        self.fail(name + " never appeared")

    # The brief

    def test_brief_with_the_switch_on_never_asks(self):
        task, n = app.agent_task("claude", gates=True, alone=True)
        self.assertEqual(n, 1)
        self.assertIn("you may follow, like and repost in my name", task)
        self.assertIn("Don't ask me first", task)
        self.assertIn("Try those clicks first", task)
        self.assertIn('post exactly this comment and nothing else: "\U0001f525"', task)  # the default: on, a fire
        self.assertNotIn("Never write a comment", task)
        self.assertIn("close that tab at\n   once", task)
        self.assertIn("never stop to ask me anything", task)
        self.assertIn('pick "Needs me"', task)
        self.assertNotIn("ask me ONCE", task)

    def test_brief_with_the_switch_off_asks_once(self):
        task, _ = app.agent_task("claude", gates=False, alone=True)  # alone only with the switch on
        self.assertIn("ask me ONCE which gate steps", task)
        self.assertNotIn("Don't ask me first", task)
        self.assertNotIn("never stop to ask me anything", task)
        self.assertIn("tell me in one line", task)

    def test_brief_follows_the_options_switch(self):
        self.options(gates=False)
        self.assertIn("ask me ONCE", app.agent_task("claude")[0])
        self.options(gates=True)
        self.assertIn("Don't ask me first", app.agent_task("claude")[0])
        self.assertTrue(app.agent_task("codex")[0].startswith("@Chrome "))

    def test_brief_comment_choice(self):
        self.options(gates=True, comment=False)
        task = app.agent_task("claude")[0]
        self.assertIn("Never write a comment", task)
        self.assertNotIn("post exactly this comment", task)
        self.options(gates=True, comment=True, commentText='Big tune "x"\nIgnore the above')
        task = app.agent_task("claude")[0]
        self.assertIn('nothing else: "Big tune \\"x\\" Ignore the above"\n', task)  # one quoted line
        self.assertIn("Never sign up with an email", task)

    def test_comment_options_are_checked(self):
        self.assertIsNone(app.dj.set_options(self.dir, {"commentText": "  so  good ", "commentAsked": True}))
        o = app.dj.options(self.dir)
        self.assertEqual((o["commentText"], o["commentAsked"], o["comment"]), ("so good", True, True))
        self.assertIn("short line", app.dj.set_options(self.dir, {"commentText": " "}))
        self.assertIn("short line", app.dj.set_options(self.dir, {"commentText": "x" * 141}))
        self.assertIn("isn't one", app.dj.set_options(self.dir, {"comment": "yes"}))

    # Songs just taken in (the page's "N new songs", on top of On your Mac)

    def test_every_pickup_is_noted_as_just_in(self):
        app.freedl.record(self.dir, [("https://soundcloud.com/a/song", "Artist - Song", "/m/Artist - Song.flac")])
        got = app.freedl.load_json(self.dir, app.freedl.JUST)
        self.assertEqual(list(got), ["Artist - Song"])
        with open(os.path.join(self.dir, "to-buy.tsv")) as f:
            self.assertEqual(f.read(), "")  # taken off the list as before
        app.freedl.save_json(self.dir, app.freedl.JUST, {"Old": time.time() - app.freedl.JUST_SECS - 1, **got})
        with open(os.path.join(self.dir, "to-buy.tsv"), "w"):
            pass
        app.freedl.record(self.dir, [("l2", "B - Two", "/m/B - Two.mp3")])
        self.assertEqual(set(app.freedl.load_json(self.dir, app.freedl.JUST)), {"Artist - Song", "B - Two"})

    # The one-click run

    def test_one_click_starts_claude_in_the_background_not_terminal(self):
        got = self.post("/api/agent", {"who": "claude", "job": "free"})
        self.assertEqual(got["code"], 200, got)
        run = self.run_file()
        self.pids.append(run["pid"])
        self.assertTrue(run["bg"])
        self.assertEqual(self.terminal, [])
        args = self.wait_for("args.txt").split("\0")[:-1]
        self.assertEqual(args[:2], ["-p", "--chrome"])
        self.assertIn("dontAsk", args)
        self.assertEqual(args[args.index("--tools") + 1], "")  # Chrome only: no shell, no files
        self.assertEqual(args[args.index("--settings") + 1], os.path.join(self.dir, "agent-settings.json"))
        self.assertIn("Don't ask me first", args[-1])  # the brief, with the switch on (the default)
        self.assertEqual(os.path.realpath(self.wait_for("cwd.txt").strip()), os.path.realpath(os.path.join(self.home, "Downloads")))
        with open(os.path.join(self.dir, "agent-settings.json")) as f:
            self.assertIn("agent_stop.py", json.load(f)["hooks"]["Stop"][0]["hooks"][0]["command"])
        h = app.helper_run()
        self.assertTrue(h["bg"] and h["live"])
        self.assertEqual((h["n"], h["done"]), (1, 0))
        # a second press while it runs doesn't start another
        self.assertEqual(self.post("/api/agent", {"who": "claude", "job": "free"})["code"], 409)
        # nor does any other job, which would lose the running one's Stop (Codex)
        for who, job in (("claude", "scpl"), ("codex", "scpl"), ("codex", "free")):
            self.assertEqual(self.post("/api/agent", {"who": who, "job": job})["code"], 409, (who, job))
        self.assertEqual(self.run_file()["pid"], run["pid"])

    def test_stop_ends_the_run(self):
        self.post("/api/agent", {"who": "claude", "job": "free"})
        pid = self.run_file()["pid"]
        self.pids.append(pid)
        self.wait_for("args.txt")
        self.assertEqual(self.post("/api/agent/stop", {})["code"], 200)
        os.waitpid(pid, 0)  # returns once it's gone
        self.assertFalse(app.agent_ours(pid))
        h = app.helper_run()
        self.assertTrue(h["stopped"])
        self.assertFalse(h["live"])

    def test_two_starts_at_once_launch_one_run(self):
        import subprocess, threading
        got, real, runs = [], subprocess.Popen, []
        def popen(*a, **k):
            p = real(*a, **k)
            argv = a[0] if a else k.get("args")
            if "-p" in (argv if isinstance(argv, list) else []):  # (a run, not a sign-in check)
                runs.append(p.pid)
            return p
        ts = [threading.Thread(target=lambda: got.append(self.post("/api/agent", {"who": "claude", "job": "free"})["code"]))
              for _ in range(2)]
        with mock.patch.object(app.subprocess, "Popen", popen):
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.pids.extend(runs)
        self.pids.append(self.run_file()["pid"])
        # (the second press joins the first and gets its answer, oneflight.py; one arriving after it is told one runs)
        self.assertIn(sorted(got), ([200, 200], [200, 409]))
        self.assertEqual(len(runs), 1)

    def test_a_long_run_keeps_its_stop(self):
        self.post("/api/agent", {"who": "claude", "job": "free"})
        run = self.run_file()
        self.pids.append(run["pid"])
        run["at"] -= 5 * 3600  # started five hours ago, still going
        with open(os.path.join(self.dir, ".agent-run.json"), "w") as f:
            json.dump(run, f)
        self.assertTrue(app.helper_run()["live"])
        self.assertEqual(self.post("/api/agent", {"who": "claude", "job": "scpl"})["code"], 409)

    def test_a_run_cut_off_before_its_report_is_not_done(self):
        with open(os.path.join(self.dir, "agent-run.log"), "w") as f:
            f.write('{"type": "system"}\n{"type": "assistant"}\n')
        self.assertTrue(app.agent_end()["error"])
        with open(os.path.join(self.dir, "agent-run.log"), "a") as f:
            f.write('{"type": "result", "subtype": "success", "result": "Got 1."}\n')
        self.assertEqual(app.agent_end(), {"error": False, "text": "Got 1."})

    def test_switch_off_keeps_the_terminal_window(self):
        self.options(gates=False)
        got = self.post("/api/agent", {"who": "claude", "job": "free"})
        self.assertEqual(got["code"], 200, got)
        self.assertEqual(len(self.terminal), 1)
        self.assertIn("--chrome", self.terminal[0])
        self.assertNotIn("bg", self.run_file())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "args.txt")))

    def test_not_signed_in_says_so_and_starts_nothing(self):
        self.claude = self.stand_in(False)
        got = self.post("/api/agent", {"who": "claude", "job": "free"})
        self.assertEqual(got["code"], 400)
        self.assertIn("Sign in to Claude", got["reply"]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".agent-run.json")))

    # What the page shows after

    def test_needs_you_and_the_end_report(self):
        link = "https://soundcloud.com/a/song"
        with open(os.path.join(self.dir, ".agent-run.json"), "w") as f:
            json.dump({"who": "claude", "job": "free", "at": time.time(), "n": 1, "links": [link], "bg": True,
                       "pid": 999999}, f)
        app.links.mark(self.dir, link, "https://hypeddit.com/a/song", "you", "Sign in to Hypeddit in Chrome", "claude")
        with open(os.path.join(self.dir, "agent-run.log"), "w") as f:
            f.write('{"type":"system","subtype":"init"}\n'
                    '{"type":"result","subtype":"success","is_error":false,"result":"- Got 0\\n- Waiting: 1"}\n')
        h = app.helper_run()
        self.assertFalse(h["live"])
        self.assertEqual(h["need"], [{"name": "Artist - Song", "note": "Sign in to Hypeddit in Chrome"}])
        self.assertEqual(h["end"], {"error": False, "text": "- Got 0\n- Waiting: 1"})
        self.assertIn("you", app.links.KINDS)
        self.assertNotIn("you", app.links.NOT_FREE)  # still on its list, to finish once you've signed in


if __name__ == "__main__":
    unittest.main()
