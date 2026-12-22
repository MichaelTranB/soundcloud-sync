"""The sign-in screen first (signin_first.py): a Mac with no account opens on it; a connected Mac, or one that chose
Use offline for now (for 7 days), never sees it. Sign in with email and password connects this Mac at once; Create
account waits for Michael's yes and connects by itself; a connected account with no password is asked for one. And
Sign in your phone (cloud.phone_code): the Mac's code for its phone, only a real code passed on."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import cloud
import signin_first as sf

HERE = os.path.dirname(os.path.abspath(__file__))


def text(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class Gate(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CRATE_NO_GATE", None)

    def cloud_json(self, **c):
        with open(os.path.join(self.dir, "cloud.json"), "w") as f:
            json.dump(c, f)

    def test_connected_mac_never_sees_it(self):
        self.cloud_json(url="https://crate.test", token="t" * 40, account={"email": "a@b.co"})
        with mock.patch.object(cloud, "token", return_value="t" * 40):
            self.assertFalse(sf.needed(self.dir))

    def test_an_account_from_before_never_sees_it(self):  # (Leave keeps which account)
        self.cloud_json(url="https://crate.test", account={"email": "a@b.co"})
        with mock.patch.object(cloud, "token", return_value=""):
            self.assertFalse(sf.needed(self.dir))

    def test_no_cloud_json_sees_it(self):
        with mock.patch.object(cloud, "token", return_value=""):
            self.assertTrue(sf.needed(self.dir))
            self.assertEqual(sf.state(self.dir)["step"], "start")

    def test_offline_for_now_lasts_seven_days(self):
        with mock.patch.object(cloud, "token", return_value=""):
            sf.later(self.dir)
            self.assertFalse(sf.needed(self.dir))
            self.assertFalse(sf.needed(self.dir, now=time.time() + 6.9 * 86400))
            self.assertTrue(sf.needed(self.dir, now=time.time() + 7.1 * 86400))

    def test_tests_that_open_the_app_skip_it(self):
        os.environ["CRATE_NO_GATE"] = "1"
        with mock.patch.object(cloud, "token", return_value=""):
            self.assertFalse(sf.needed(self.dir))

    def test_other_ways_opens_the_page_with_the_code_and_waits(self):
        opened, asked = [], []

        def api(dir, method, path, body=None, url=None, auth=True, timeout=None):
            asked.append((path, body["email"], auth))

        with mock.patch.object(cloud, "token", return_value=""), \
                mock.patch.object(cloud, "find", return_value="https://crate.test"), \
                mock.patch.object(cloud, "connect_start", return_value={"code": "BCDF-GHJK", "link": "https://crate.test/link"}), \
                mock.patch.object(cloud, "api", api), \
                mock.patch.object(cloud, "status", return_value={"code": "BCDF-GHJK"}), \
                mock.patch.object(sf, "keep") as keep:
            self.assertIsNone(sf.start(self.dir, " Alex@Example.com ", opened.append))
            self.assertEqual(opened, ["https://crate.test/link?code=BCDF-GHJK#email=alex%40example.com"])
            self.assertEqual(asked, [])  # (never a request to join without a password)
            keep.assert_called_once()
            got = sf.state(self.dir)
            self.assertEqual((got["gate"], got["step"], got["code"]), (True, "start", "BCDF-GHJK"))  # (shown under the button)
            sf.later(self.dir)  # (Use offline for now while waiting: the app opens)
            self.assertFalse(sf.state(self.dir)["gate"])

    def test_sign_in_with_your_browser_needs_no_email(self):  # (the browser that downloaded The Crate is signed in)
        opened = []
        with mock.patch.object(cloud, "token", return_value=""), \
                mock.patch.object(cloud, "find", return_value="https://crate.test"), \
                mock.patch.object(cloud, "connect_start", return_value={"code": "BCDF-GHJK", "link": "https://crate.test/link"}), \
                mock.patch.object(cloud, "status", return_value={}), \
                mock.patch.object(sf, "keep"):
            self.assertIsNone(sf.start(self.dir, "  ", opened.append))
            self.assertIsNone(sf.reopen(self.dir, opened.append))  # (Open sign-in page, nothing typed ever)
            sf._change(self.dir, email="kim@example.com")
            self.assertIsNone(sf.start(self.dir, "", opened.append))  # (one typed before still fills the page's box)
            self.assertEqual(sf.load(self.dir)["email"], "kim@example.com")
        with mock.patch.object(cloud, "status", return_value={"code": "BCDF-GHJK"}), \
                mock.patch.object(cloud, "find", return_value="https://crate.test"):
            sf._change(self.dir, email="")
            self.assertIsNone(sf.reopen(self.dir, opened.append))  # (the same code while it's good)
        self.assertEqual(opened, ["https://crate.test/link?code=BCDF-GHJK"] * 2
                         + ["https://crate.test/link?code=BCDF-GHJK#email=kim%40example.com", "https://crate.test/link?code=BCDF-GHJK"])
        page = text("signin.html")
        self.assertNotIn("<details", page)  # (a visible button, never behind Other ways)
        self.assertIn('<button type="button" class="alt" id="byCode">Sign in with your browser</button>', page)
        self.assertLess(page.index('id="go">Sign in<'), page.index('id="byCode"'))
        self.assertIn("if (e && !$('email').checkValidity())", page)

    def test_sign_in_needs_an_email_and_says_when_the_cloud_is_away(self):
        with mock.patch.object(cloud, "token", return_value=""):
            self.assertEqual(sf.start(self.dir, "nope", lambda u: None), "Type your email address.")
            with mock.patch.object(cloud, "find", return_value="https://crate.test"), \
                    mock.patch.object(cloud, "connect_start", side_effect=cloud.CloudError(0, "x")):
                self.assertIn("can't reach", sf.start(self.dir, "a@b.co", lambda u: None))
                self.assertIn("can't reach", sf.state(self.dir)["error"])

    def test_the_wait_renews_the_code_and_ends_connected(self):
        sf._change(self.dir, email="a@b.co", coded=time.time(), renewed=0)
        done, starts = [], []
        connected = iter([False, True])
        with mock.patch.object(cloud, "token", return_value=""), \
                mock.patch.object(cloud, "find", return_value="https://crate.test"), \
                mock.patch.object(cloud, "waiting", return_value=False), \
                mock.patch.object(cloud, "connect_start", lambda d, u: starts.append(u)), \
                mock.patch.object(cloud, "connect_wait", lambda d: next(connected)), \
                mock.patch.object(sf, "RENEW_GAP", 0), \
                mock.patch.object(sf.threading, "Thread", lambda target, daemon: mock.Mock(start=target)):
            sf.keep(self.dir, lambda: done.append(1), sleep=lambda s: None)
        self.assertEqual((len(starts), done), (2, [1]))
        self.assertFalse(sf._keeping[0])

    def test_app_serves_the_screen_for_the_app_pages(self):
        src = text("app.py")
        self.assertIn('if self.page() in ("/", "/dj") and signin_first.needed(DIR):', src)
        self.assertLess(src.index("if self.starting() is not False:"), src.index("signin_first.needed(DIR)"))
        page = text("signin.html")
        for words in ("Sign in", "Create account", "Waiting for Michael to let you in", "Use offline for now",
                      "Set a password", "Save password", "Not now", "Sign in with your browser", 'type="password"'):
            self.assertIn(words, page)

    def test_the_old_connected_mac_with_no_password_is_asked_once(self):
        self.cloud_json(url="https://crate.test", account="m@b.co", password=False)
        with mock.patch.object(cloud, "token", return_value="t" * 40), \
                mock.patch.object(cloud, "status", return_value={"email": "m@b.co"}):
            self.assertTrue(sf.needed(self.dir))
            self.assertEqual(sf.state(self.dir)["step"], "password")
            sf.password_later(self.dir)  # (Not now: the app opens; Options > Cloud keeps Set a password)
            self.assertFalse(sf.needed(self.dir))
        self.cloud_json(url="https://crate.test", account="m@b.co", password=True)
        with mock.patch.object(cloud, "token", return_value="t" * 40):
            self.assertFalse(sf.needs_password(self.dir))
        self.cloud_json(url="https://crate.test", account="m@b.co")  # (not known yet: a cloud from before, never asked)
        with mock.patch.object(cloud, "token", return_value="t" * 40):
            self.assertFalse(sf.needs_password(self.dir))


class Passwords(unittest.TestCase):
    """Email and password: what the screen sends the cloud, and what the Mac keeps (never the password)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CRATE_NO_GATE", None)
        self.calls, self.answers = [], {}
        self.tok = [""]

        def api(dir, method, path, body=None, raw=None, url=None, auth=True, timeout=60):
            self.calls.append((path, dict(body or {}), auth))
            got = self.answers.get(path)
            if isinstance(got, Exception):
                raise got
            return got(body) if callable(got) else (got or {})

        def keep(dir, t):
            self.tok[0] = t

        for name, f in (("api", api), ("_keep_token", keep), ("token", lambda d: self.tok[0]),
                        ("find", lambda d: "https://crate.test"), ("_drop_token", lambda d: None)):
            m = mock.patch.object(cloud, name, f)
            m.start()
            self.addCleanup(m.stop)

    def kept(self):
        """Everything the Mac wrote to disk."""
        out = ""
        for n in os.listdir(self.dir):
            with open(os.path.join(self.dir, n)) as f:
                out += f.read()
        return out

    def test_sign_in_connects_this_mac_at_once(self):
        self.answers["/auth/password"] = {"token": "T" * 43, "email": "alex@example.com"}
        self.answers["/api/mac/state"] = {"email": "alex@example.com", "password": True}
        done = []
        self.assertIsNone(sf.signin(self.dir, " Alex@Example.com ", "hunter22!", lambda: done.append(1)))
        path, body, auth = self.calls[0]
        self.assertEqual((path, body["email"], body["password"], body["mac"], auth),
                         ("/auth/password", "alex@example.com", "hunter22!", True, False))
        self.assertEqual(self.tok[0], "T" * 43)
        self.assertEqual(done, [1])
        c = cloud.load(self.dir)
        self.assertEqual((c["on"], c["account"], c["password"]), (True, "alex@example.com", True))
        self.assertFalse(sf.needed(self.dir))
        self.assertNotIn("hunter22!", self.kept())

    def test_sign_in_says_what_went_wrong(self):
        self.assertEqual(sf.signin(self.dir, "nope", "x"), "Type your email address.")
        self.assertEqual(sf.signin(self.dir, "a@b.co", ""), "Type your password.")
        self.answers["/auth/password"] = cloud.CloudError(401, "That email and password don't match.")
        self.assertEqual(sf.signin(self.dir, "a@b.co", "wrong one"), "That email and password don't match.")
        self.answers["/auth/password"] = cloud.CloudError(403, "x")
        self.assertEqual(sf.signin(self.dir, "a@b.co", "right one"), "Michael hasn't let you in yet.")
        self.answers["/auth/password"] = cloud.CloudError(0, "x")
        self.assertIn("can't reach", sf.signin(self.dir, "a@b.co", "right one"))
        self.assertTrue(sf.needed(self.dir))
        self.assertNotIn("wrong one", self.kept())

    def test_create_account_waits_for_the_yes_and_connects_by_itself(self):
        self.answers["/auth/password"] = cloud.CloudError(401, "That email and password don't match.")
        self.answers["/join/ask"] = {"ok": True, "ticket": "K" * 43}
        with mock.patch.object(sf, "keep") as keep:
            self.assertEqual(sf.create(self.dir, "Alex", "alex@example.com", "short"), "Use at least 8 characters for the password.")
            self.assertIsNone(sf.create(self.dir, "Alex", "alex@example.com", "a long password"))
            keep.assert_called_once()
        ask = [c for c in self.calls if c[0] == "/join/ask"][0][1]
        self.assertEqual((ask["name"], ask["email"], ask["password"], ask["wait"]), ("Alex", "alex@example.com", "a long password", True))
        st = sf.state(self.dir)
        self.assertEqual((st["gate"], st["step"], st["email"]), (True, "waiting", "alex@example.com"))
        self.assertNotIn("a long password", self.kept())
        # Michael's yes: the next look connects this Mac
        looks = iter([cloud.CloudError(400, "pending"), {"token": "M" * 43, "email": "alex@example.com"}])

        def wait(body):
            got = next(looks)
            if isinstance(got, Exception):
                raise got
            return got
        self.answers["/join/wait"] = wait
        self.answers["/api/mac/state"] = {"email": "alex@example.com", "password": True}
        done = []
        with mock.patch.object(sf.threading, "Thread", lambda target, daemon: mock.Mock(start=target)):
            sf.keep(self.dir, lambda: done.append(1), sleep=lambda s: None)
        self.assertEqual((done, self.tok[0]), ([1], "M" * 43))
        self.assertEqual([c[1]["ticket"] for c in self.calls if c[0] == "/join/wait"], ["K" * 43] * 2)
        self.assertEqual(sf.state(self.dir)["step"], "done")
        self.assertFalse(sf.needed(self.dir))

    def test_create_account_declined_says_so(self):
        sf._change(self.dir, email="a@b.co", ticket="K" * 43, asked=time.time(), url="https://crate.test")
        self.answers["/join/wait"] = cloud.CloudError(403, "no")
        with mock.patch.object(sf.threading, "Thread", lambda target, daemon: mock.Mock(start=target)):
            sf.keep(self.dir, sleep=lambda s: None)
        st = sf.state(self.dir)
        self.assertEqual(st["step"], "start")
        self.assertIn("didn't let", st["error"])

    def test_create_account_with_the_same_password_just_signs_in(self):
        self.answers["/auth/password"] = {"token": "T" * 43, "email": "a@b.co"}
        self.assertIsNone(sf.create(self.dir, "A", "a@b.co", "a long password"))
        self.assertNotIn("/join/ask", [c[0] for c in self.calls])
        self.assertEqual(self.tok[0], "T" * 43)

    def test_set_a_password_from_this_mac(self):
        self.tok[0] = "T" * 43
        cloud.save(self.dir, {"url": "https://crate.test", "account": "m@b.co", "password": False})
        self.assertEqual(sf.set_password(self.dir, "short"), "Use at least 8 characters.")
        self.assertIsNone(sf.set_password(self.dir, "a long password"))
        self.assertEqual(self.calls[-1][:2], ("/api/mac/password", {"password": "a long password"}))
        self.assertTrue(self.calls[-1][2])  # (this Mac's token is the proof)
        self.assertTrue(cloud.load(self.dir)["password"])
        self.assertFalse(sf.needs_password(self.dir))
        self.assertNotIn("a long password", self.kept())

    def test_changing_it_sends_the_current_one(self):
        self.tok[0] = "T" * 43
        cloud.save(self.dir, {"url": "https://crate.test", "account": "m@b.co", "password": True})
        cloud.set_password(self.dir, "a new password", "the old one")
        self.assertEqual(self.calls[-1][:2], ("/api/mac/password", {"password": "a new password", "current": "the old one"}))
        import app
        with mock.patch.object(cloud, "set_password", return_value={"ok": True}) as sp, mock.patch.object(cloud, "token", return_value="T"):
            self.assertEqual(app.cloud_call({"call": "password", "password": "p" * 9, "current": "c" * 9}), (200, {"ok": True}))
        self.assertEqual(sp.call_args[0][1:], ("p" * 9, "c" * 9))
        self.assertNotIn("the old one", self.kept())

    def test_admin_reset_link_is_only_passed_on(self):
        self.answers["/api/mac/admin/reset"] = {"ok": True, "link": "https://crate.test/reset?c=abc"}
        self.assertEqual(cloud.admin_reset(self.dir, "u1"), {"link": "https://crate.test/reset?c=abc", "mailed": False})
        self.assertEqual(self.calls[-1][:2], ("/api/mac/admin/reset", {"id": "u1"}))
        self.answers["/api/mac/admin/reset"] = {"ok": True, "link": "https://crate.test/reset?c=abc", "mailed": True}
        self.assertTrue(cloud.admin_reset(self.dir, "u1")["mailed"])  # (the cloud emailed it: the bell says so)
        self.answers["/api/mac/admin/reset"] = {"ok": True, "link": "https://crate.test/reset?c=abc", "mailed": "yes"}
        self.assertFalse(cloud.admin_reset(self.dir, "u1")["mailed"])

    def test_forgot_password_opens_the_clouds_page(self):
        opened = []
        with mock.patch.object(cloud, "find", return_value="https://crate.test/"):
            self.assertIsNone(sf.forgot(self.dir, opened.append))
        self.assertEqual(opened, ["https://crate.test/forgot"])
        with mock.patch.object(cloud, "find", return_value=""):
            self.assertIn("can't reach", sf.forgot(self.dir, opened.append))
        self.assertEqual(len(opened), 1)
        page = text("signin.html")
        self.assertIn('id="forgot">Forgot password?</button>', page)
        self.assertIn("call({ op: 'forgot' }", page)
        bell = text("dj.html")  # (the administrator's bell: the ask, with its one button)
        self.assertIn("m.kind === 'forgot' && m.from && S.cloud.admin", bell)
        self.assertIn("'Send new sign-in link'", bell)

    def test_the_app_passes_each_op_on(self):
        import app
        with mock.patch.object(sf, "signin", return_value=None) as si, \
                mock.patch.object(sf, "create", return_value=None) as cr, \
                mock.patch.object(sf, "set_password", return_value="x") as sp:
            self.assertIsNone(app.signin_first_post({"op": "signin", "email": "a@b.co", "password": "p" * 9}))
            self.assertIsNone(app.signin_first_post({"op": "create", "name": "A", "email": "a@b.co", "password": "p" * 9}))
            self.assertEqual(app.signin_first_post({"op": "setpw", "password": "p" * 9}), "x")
        with mock.patch.object(sf, "forgot", return_value=None) as fg:
            self.assertIsNone(app.signin_first_post({"op": "forgot"}))
        fg.assert_called_once()
        self.assertEqual(si.call_args[0][1:3], ("a@b.co", "p" * 9))
        self.assertEqual(cr.call_args[0][1:4], ("A", "a@b.co", "p" * 9))
        self.assertEqual(sp.call_args[0][1], "p" * 9)
        self.assertEqual(app.signin_first_post({"op": "nope"}), "bad request")


class PhoneCode(unittest.TestCase):
    def test_passes_on_only_a_real_code(self):
        with mock.patch.object(cloud, "api", return_value={"code": "BCDF-GHJK", "url": "https://crate.test/m/", "minutes": 10}) as api:
            self.assertEqual(cloud.phone_code("/x")["code"], "BCDF-GHJK")
            self.assertEqual(api.call_args[0][1:3], ("POST", "/api/mac/code"))
        with mock.patch.object(cloud, "api", return_value={"code": "<script>"}):
            with self.assertRaises(cloud.CloudError):
                cloud.phone_code("/x")

    def test_the_mac_page_asks_through_the_cloud_call(self):
        import app
        self.assertIn("phone", app.CLOUD_CALLS)
        page = text("dj.html")
        self.assertIn("cloudCall({ call: 'phone' })", page.replace("{call:'phone'}", "{ call: 'phone' }"))


if __name__ == "__main__":
    unittest.main()
