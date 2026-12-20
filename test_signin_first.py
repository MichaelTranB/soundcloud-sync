"""The sign-in screen first (signin_first.py): a Mac with no account opens on it; a connected Mac, or one that chose
Use offline for now (for 7 days), never sees it. And Sign in your phone (cloud.phone_code): the Mac's code for its
phone, only a real code passed on."""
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

    def test_sign_in_opens_the_page_with_the_code_and_waits(self):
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
            self.assertEqual(asked, [("/join/ask", "alex@example.com", False)])
            keep.assert_called_once()
            got = sf.state(self.dir)
            self.assertEqual((got["gate"], got["step"], got["code"]), (True, "waiting", "BCDF-GHJK"))
            sf.later(self.dir)  # (Use offline for now while waiting: the app opens)
            self.assertFalse(sf.state(self.dir)["gate"])

    def test_sign_in_needs_an_email_and_says_when_the_cloud_is_away(self):
        with mock.patch.object(cloud, "token", return_value=""):
            self.assertEqual(sf.start(self.dir, "nope", lambda u: None), "Type your email address.")
            with mock.patch.object(cloud, "find", return_value="https://crate.test"), \
                    mock.patch.object(cloud, "connect_start", side_effect=cloud.CloudError(0, "x")):
                self.assertIn("can't reach", sf.start(self.dir, "a@b.co", lambda u: None))
                self.assertIn("can't reach", sf.state(self.dir)["error"])

    def test_the_wait_renews_the_code_and_ends_connected(self):
        sf._change(self.dir, email="a@b.co", asked=time.time(), renewed=0)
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
        for words in ("Sign in", "Waiting for Michael to let you in", "Use offline for now", "Open sign-in page"):
            self.assertIn(words, page)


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
