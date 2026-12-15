"""The Crate cloud, the Mac's side (cloud.py), against a stand-in cloud: connecting with a code, only changed songs
sent, the phone's edits merged back through phone.sync, songs gone from the Mac taken off, a signed-out Mac said."""
import json, os, tempfile, threading, time, unittest, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import cloud, cueedit, phone
from test_phone import A, B, keyed, pads


class Fake:
    """Just enough of the cloud's Mac API to see what the Mac sends."""
    def __init__(self):
        self.songs, self.blobs, self.edits, self.reviews = {}, {}, [], {}
        self.calls, self.token, self.approved, self.polls = [], "tok-" + "x" * 40, False, 0
        self.email, self.full, self.big, self.max, self.redirect = "dj@example.test", False, False, 0, False
        self.features = None

    def handler(fake):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def go(self):
                u = urllib.parse.urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                fake.calls.append((self.command, u.path))
                if u.path == "/auth/device":
                    return self.reply(200, {"device_code": "d" * 43, "user_code": "ABCD-EFGH"})
                if u.path == "/auth/device/token":
                    fake.polls += 1
                    return self.reply(200, {"token": fake.token}) if fake.approved else self.reply(400, {"error": "pending"})
                if self.headers.get("Authorization") != "Bearer " + fake.token:
                    return self.reply(401, {"error": "signed out"})
                q = urllib.parse.parse_qs(u.query)
                if fake.redirect and u.path == "/api/mac/edits":
                    self.send_response(302)
                    self.send_header("Location", "/leak")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if u.path == "/api/mac/state":
                    return self.reply(200, {"email": fake.email, "plan": "free", "planName": "Free", "maxSongs": fake.max,
                                            "bytes": sum(map(len, fake.blobs.values())), "quota": 2e9,
                                            "songs": {f: s["hash"] for f, s in fake.songs.items()},
                                            "blobs": list(fake.blobs), "fixes": 2,
                                            **({} if fake.features is None else {"features": fake.features})})
                if u.path == "/api/mac/blob":
                    if q["kind"][0] == "aac" and (fake.full or fake.big):
                        return self.reply(413, {"error": "too large" if fake.big else "Your cloud space is full."})
                    fake.blobs[q["sha"][0]] = raw
                    return self.reply(200, {"ok": True})
                if u.path == "/api/mac/songs":
                    b = json.loads(raw)
                    for s in b["songs"]:
                        fake.songs[s["f"]] = s
                    fake.ack = b["ack"]
                    return self.reply(200, {"ok": True, "bad": []})
                if u.path == "/api/mac/edits":
                    since = int(q["since"][0])
                    return self.reply(200, {"edits": [e for e in fake.edits if e["seq"] > since], "reviews": fake.reviews})
                if u.path == "/api/mac/remove":
                    for f in json.loads(raw)["files"]:
                        fake.songs.pop(f, None)
                    return self.reply(200, {"ok": True})
                if u.path in ("/api/mac/gc", "/api/mac/signout"):
                    return self.reply(200, {"ok": True})
                return self.reply(404, {"error": "not found"})
            do_GET = do_POST = do_PUT = go
        return H


class Cloud(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.fake = Fake()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.fake.handler())
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        self.mac = {"song.aiff": {"hot:A": A}, "two.aiff": {}}
        for f in self.mac:
            with open(os.path.join(self.dir, f), "wb") as fh:
                fh.write(b"audio" + f.encode())
        self.waves = 0
        self.aac = mock.patch.object(phone, "aac", self.fake_aac)
        self.aac.start()
        self.cover = mock.patch.object(cloud, "_cover", lambda p: b"jpeg" + p.encode())
        self.cover.start()

    def tearDown(self):
        self.aac.stop()
        self.cover.stop()
        self.srv.shutdown()
        self.srv.server_close()

    def fake_aac(self, path):
        tmp = tempfile.mkdtemp()
        out = os.path.join(tmp, "a.m4a")
        with open(path, "rb") as src, open(out, "wb") as f:
            f.write(b"aac of " + src.read())
        return tmp, out

    def current(self, rel):
        return cueedit.view(self.dir, rel, self.mac[rel]) if rel in self.mac else None

    def listing(self):
        return {"songs": [{"f": f, "t": f, "a": "X", "bpm": 124, "k": "8A", "g": [], "pl": True, "lists": [],
                           "liked": False, "smart": False, "ok": 0} for f in self.mac], "liked": "Liked"}

    def extra(self, rel):
        def wave():
            self.waves += 1
            return {"peaks": [1, 2, 3]}
        return {"path": os.path.join(self.dir, rel), "shift": 0, "grid": None, "smart": [], "wave": wave}

    def run_once(self):
        return cloud.run(self.dir, self.listing, self.current, keyed, self.extra)

    def connect(self):
        got = cloud.connect_start(self.dir, self.url)
        self.assertEqual(got["code"], "ABCD-EFGH")
        self.fake.approved = True
        self.assertTrue(cloud.connect_wait(self.dir, every=0))
        self.assertEqual(oct(os.stat(os.path.join(self.dir, cloud.TOKEN)).st_mode & 0o777), "0o600")

    def test_off_until_connected(self):
        self.assertFalse(self.run_once())
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(cloud.status(self.dir)["connected"])

    def test_only_a_web_address_of_ours(self):
        for bad in ("http://example.com", "file:///etc", "ftp://x"):
            with self.assertRaises(cloud.CloudError):
                cloud.connect_start(self.dir, bad)

    def test_waits_for_the_code_then_connects(self):
        cloud.connect_start(self.dir, self.url)
        t = threading.Thread(target=cloud.connect_wait, args=(self.dir, 0.05))
        t.start()
        time.sleep(0.2)  # (still pending: it asks again rather than giving up)
        self.assertTrue(cloud.status(self.dir)["code"])
        self.fake.approved = True
        t.join(5)
        s = cloud.status(self.dir)
        self.assertTrue(s["connected"] and s["on"])
        self.assertGreater(self.fake.polls, 1)

    def test_sends_only_what_changed(self):
        self.connect()
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        s = self.fake.songs["song.aiff"]
        self.assertEqual(s["cues"], {"hot:A": A})
        self.assertIn(s["aac"], self.fake.blobs)
        self.assertIn(s["cover"], self.fake.blobs)
        self.assertEqual(self.waves, 2)
        posts = lambda: sum(1 for c in self.fake.calls if c == ("POST", "/api/mac/songs"))
        puts = lambda: sum(1 for c in self.fake.calls if c[0] == "PUT")
        before, uploads = posts(), puts()
        self.run_once()
        self.assertEqual((posts(), puts(), self.waves), (before, uploads, 2))  # nothing changed: nothing sent
        self.mac["song.aiff"] = {"hot:A": A, "hot:B": B}  # a cue set on the Mac: the song goes, its sound doesn't
        self.run_once()
        self.assertEqual((posts(), puts(), self.waves), (before + 1, uploads, 2))
        self.assertEqual(self.fake.songs["song.aiff"]["cues"]["hot:B"], B)

    def test_a_new_file_sends_its_sound_again(self):
        self.connect()
        self.run_once()
        old = self.fake.songs["two.aiff"]["aac"]
        p = os.path.join(self.dir, "two.aiff")
        with open(p, "wb") as f:
            f.write(b"a longer different file")
        os.utime(p, (time.time() + 5, time.time() + 5))
        self.run_once()
        self.assertNotEqual(self.fake.songs["two.aiff"]["aac"], old)

    def test_the_phones_edits_come_back_through_phone_sync(self):
        self.connect()
        self.run_once()
        self.fake.edits = [{"seq": 7, "id": "e1", "f": "song.aiff", "source": "phone", "t": time.time(),
                            "base": {"pads": pads(A=A), "mem": []}, "pads": pads(A=A, B=B), "mem": []}]
        self.fake.reviews = {"two.aiff": 1700000000}
        self.assertTrue(self.run_once())
        self.assertEqual(sorted(cueedit.changed(cueedit.pending(self.dir)["song.aiff"])), ["hot:B"])
        self.assertEqual(cloud.load(self.dir)["seq"], 7)
        self.assertEqual(self.fake.ack, 7)
        self.assertTrue(phone.reviewed(self.dir).get("two.aiff"))
        self.assertFalse(self.run_once())  # taken once: never merged twice

    def test_an_odd_edit_never_holds_up_the_rest(self):
        self.connect()
        self.run_once()
        t = time.time()
        self.fake.edits = [{"seq": 1, "id": "odd", "f": "song.aiff", "t": t, "base": {"pads": pads(), "mem": []},
                            "pads": pads(A={"name": "no time"}), "mem": []},
                           {"seq": 2, "id": "e2", "f": "song.aiff", "t": t, "base": {"pads": pads(A=A), "mem": []},
                            "pads": pads(A=A, B=B), "mem": []}]
        self.assertTrue(self.run_once())
        self.assertEqual(cloud.load(self.dir)["seq"], 2)
        self.assertIn("hot:B", cueedit.changed(cueedit.pending(self.dir)["song.aiff"]))
        with open(os.path.join(self.dir, "cloud.log")) as f:
            self.assertIn("CLOUD PROBLEM", f.read())

    def test_a_song_gone_from_the_mac_leaves_the_cloud(self):
        self.connect()
        self.run_once()
        del self.mac["two.aiff"]
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff"})

    def test_signed_out_is_said(self):
        self.connect()
        self.fake.token = "another"
        self.assertFalse(self.run_once())
        self.assertIn("Connect it again", cloud.status(self.dir)["error"])

    def test_leave_forgets_the_token(self):
        self.connect()
        cloud.disconnect(self.dir)
        self.assertFalse(os.path.exists(os.path.join(self.dir, cloud.TOKEN)))
        self.assertFalse(cloud.status(self.dir)["connected"])
        self.assertIn(("POST", "/api/mac/signout"), self.fake.calls)

    def test_the_same_account_again_takes_no_edit_twice(self):
        self.connect()
        self.fake.edits = [{"seq": 7, "id": "e1", "f": "song.aiff", "t": time.time(),
                            "base": {"pads": pads(A=A), "mem": []}, "pads": pads(A=A, B=B), "mem": []}]
        self.run_once()
        cloud.disconnect(self.dir)
        self.connect()
        self.assertEqual(cloud.load(self.dir)["seq"], 7)
        cloud.disconnect(self.dir)
        self.fake.email = "someone-else@example.test"
        self.connect()
        self.assertEqual(cloud.load(self.dir)["seq"], 0)

    def test_too_large_is_not_tried_again_and_full_keeps_the_sound_already_up(self):
        self.connect()
        self.fake.big = True
        self.run_once()
        aac_puts = lambda: sum(1 for c in self.fake.calls if c[0] == "PUT") - len(self.fake.blobs)
        tries = aac_puts()
        self.run_once()
        self.assertEqual(aac_puts(), tries)
        self.assertEqual(cloud.status(self.dir)["error"], "")
        # a full cloud: a changed file keeps the sound already up
        self.fake.big = False
        p = os.path.join(self.dir, "two.aiff")
        os.utime(p, (time.time() + 5, time.time() + 5))
        self.run_once()
        old = self.fake.songs["two.aiff"]["aac"]
        self.assertTrue(old)
        with open(p, "wb") as f:
            f.write(b"another file")
        os.utime(p, (time.time() + 9, time.time() + 9))
        self.fake.full = True
        self.run_once()
        self.assertEqual(self.fake.songs["two.aiff"]["aac"], old)
        self.assertIn("full", cloud.status(self.dir)["error"])

    def test_over_the_plans_songs_nothing_is_encoded(self):
        self.connect()
        self.fake.max = 1
        made = []
        with mock.patch.object(phone, "aac", lambda p: made.append(p) or self.fake_aac(p)):
            self.run_once()
        self.assertEqual(len(self.fake.songs), 1)
        self.assertEqual(len(made), 1)

    def test_reviews_follow_the_newer_side_and_times_go_up(self):
        self.connect()
        phone.review(self.dir, "two.aiff", True, time.time() - 60)
        self.fake.reviews = {"two.aiff": -time.time()}
        self.run_once()
        self.assertFalse(phone.reviewed(self.dir).get("two.aiff"))
        self.assertIn("times", self.fake.songs["song.aiff"])

    def test_a_plan_without_the_cloud_sends_nothing_up(self):
        self.connect()
        self.fake.features = ["smartcues"]
        self.run_once()
        self.assertEqual(self.fake.songs, {})
        self.assertEqual(self.fake.blobs, {})
        st = cloud.status(self.dir)
        self.assertIn("none on this plan", st["error"])
        self.assertEqual((st["features"], st["fixes"]), (["smartcues"], 2))

    def test_the_token_never_follows_a_redirect(self):
        self.connect()
        self.fake.redirect = True
        self.assertFalse(self.run_once())
        self.assertNotIn(("GET", "/leak"), self.fake.calls)
        self.assertTrue(cloud.status(self.dir)["error"])


if __name__ == "__main__":
    unittest.main()
