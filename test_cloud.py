"""The Crate cloud, the Mac's side (cloud.py), against a stand-in cloud: connecting with a code, only changed songs
sent, the phone's edits merged back through phone.sync, songs gone from the Mac taken off, a signed-out Mac said."""
import hashlib, json, os, re, shutil, subprocess, tempfile, threading, time, unittest, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import app, cloud, cuelearn, cueedit, phone
from test_phone import A, B, keyed, pads

NODE = shutil.which("node")


LIMIT = "You've reached this month's limit. The app's administrator is covering your costs for now."


class Fake:
    """Just enough of the cloud's Mac API to see what the Mac sends."""
    def __init__(self):
        self.songs, self.blobs, self.edits, self.reviews = {}, {}, [], {}
        self.calls, self.token, self.approved, self.polls = [], "tok-" + "x" * 40, False, 0
        self.email, self.full, self.big, self.max, self.redirect = "dj@example.test", False, False, 0, False
        self.name = "DJ Sam"
        self.audio, self.resting, self.limited = True, False, False
        self.asks, self.asked, self.given = [], 0, []
        self.lists, self.lists_hash = None, None
        self.on_its_way = b""  # (a blob whose body has this in it: 409, still on its way from an earlier try)
        self.style, self.style_at, self.style_posts, self.pool, self.inbox = None, 0, [], {}, []
        self.agents = []  # (each call's User-Agent)
        self.progress, self.posts, self.break_after = [], 0, None
        self.sent_items = []
        self.other = None  # (another Mac of the account sending: its name, as cloud/src/sender.js)
        self.turn = None  # (the turn as the cloud keeps it: {by, label, until})
        self.sender_bodies, self.mac_lists = [], {}  # (each Mac's own playlists, as library.js putLists)
        self.choice = "old"  # ("Which songs on this phone?": "old" is a cloud that never asks, so all songs)  # (break_after: /api/mac/songs fails after so many)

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
                fake.agents.append(self.headers.get("User-Agent", ""))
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
                    t = {"by": "f" * 16, "label": fake.other} if fake.other else \
                        {"by": fake.turn["by"], "label": fake.turn["label"]} if fake.turn and fake.turn["until"] >= time.time() else None
                    return self.reply(200, {"email": fake.email, **({"name": fake.name} if fake.name is not None else {}), "maxSongs": fake.max, "lists": fake.lists_hash, **({} if fake.choice == "old" else {"choice": fake.choice}),
                                            **({"turn": t} if t else {}),
                                            "audio": fake.audio, "cost": {"usd": 5, "cap": 5, "warn": True, "limited": True,
                                                "asked": bool(fake.asked), "text": LIMIT} if fake.limited else
                                            {"usd": 0.12, "cap": 5, "warn": False, "limited": False},
                                            **({"hold": LIMIT} if fake.limited else {}),
                                            **({"asks": fake.asks} if fake.asks else {}),
                                            "styleAt": fake.style_at,
                                            "bytes": sum(map(len, fake.blobs.values())), "quota": 2e9,
                                            "songs": {f: s["hash"] for f, s in fake.songs.items()},
                                            "blobs": list(fake.blobs)})
                if u.path == "/api/mac/blob":
                    if fake.resting:
                        return self.reply(503, {"error": "The Crate's cloud is resting until January 1."})
                    if fake.limited:
                        return self.reply(429, {"error": LIMIT, "limit": True})
                    if q["kind"][0] != "wave" and not fake.audio:
                        return self.reply(413, {"error": "Songs stay on your own Mac and iCloud."})
                    if fake.on_its_way and fake.on_its_way in raw:
                        return self.reply(409, {"error": "That file is still on its way."})
                    if q["kind"][0] == "aac" and (fake.full or fake.big):
                        return self.reply(413, {"error": "too large" if fake.big else "Your cloud space is full."})
                    fake.blobs[q["sha"][0]] = raw
                    return self.reply(200, {"ok": True})
                if u.path == "/api/mac/sender":
                    b = json.loads(raw)
                    fake.sender_bodies.append(b)
                    if b.get("release"):  # (its turn, and its playlists: the others send theirs again, as sender.js)
                        if fake.turn and fake.turn["by"] == b.get("mac"):
                            fake.turn = None
                        if fake.mac_lists.pop(b.get("mac"), None) is not None:
                            fake.lists_hash = None
                        return self.reply(200, {"ok": True})
                    if fake.other:
                        return self.reply(200, {"ok": False, "by": fake.other})
                    if fake.turn and fake.turn["by"] != b.get("mac") and fake.turn["until"] >= time.time():
                        return self.reply(200, {"ok": False, "by": fake.turn["label"]})
                    fake.turn = {"by": b.get("mac"), "label": b.get("label") or "Mac", "until": time.time() + 1800}
                    return self.reply(200, {"ok": True})
                if u.path == "/api/mac/progress":
                    fake.progress.append(json.loads(raw))
                    return self.reply(200, {"ok": True})
                if u.path == "/api/mac/songs":
                    if fake.break_after is not None and fake.posts >= fake.break_after:
                        return self.reply(500, {"error": "the cloud broke"})
                    fake.posts += 1
                    b = json.loads(raw)
                    for s in b["songs"]:
                        fake.sent_items.append(s)
                        if "aac" not in s:  # (no aac said: the cloud keeps the one it has, as library.js putSongs)
                            s = {**s, "aac": (fake.songs.get(s["f"]) or {}).get("aac")}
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
                if u.path == "/api/mac/lists":
                    if fake.resting:
                        return self.reply(503, {"error": "The Crate's cloud is resting until January 1."})
                    b = json.loads(raw)
                    fake.lists_tags = b.get("tags")
                    if not b.get("mac"):  # (a Mac from before tags: its lists are the lists)
                        fake.mac_lists = {}
                    fake.mac_lists[b.get("mac") or ""] = b["lists"]
                    if len(fake.mac_lists) == 1:
                        fake.lists, fake.lists_hash = b["lists"], b["hash"]
                    else:  # (each Mac's own kept; one both have: the songs of both)
                        names = {}
                        for tag in sorted(fake.mac_lists):
                            for l in fake.mac_lists[tag]:
                                names.setdefault(l["name"], {})
                                names[l["name"]].update(dict.fromkeys(l["files"]))
                        fake.lists = [{"name": n, "files": list(f)} for n, f in names.items()]
                        fake.lists_hash = hashlib.sha256(json.dumps(fake.lists).encode()).hexdigest()
                    return self.reply(200, {"ok": True, "hash": fake.lists_hash})
                if u.path == "/api/mac/ask":
                    fake.asked += 1
                    return self.reply(200, {"ok": True, "sent": fake.asked == 1, "text": "Sent. Michael will get back to you."})
                if u.path == "/api/mac/admin/give":
                    b = json.loads(raw)
                    fake.given.append(b)
                    fake.asks = [a for a in fake.asks if a["id"] != b["id"]]
                    return self.reply(200, {"ok": True, "cap": 10, "asks": fake.asks})
                if u.path == "/api/mac/style" and self.command == "GET":
                    return self.reply(200, {"style": fake.style, "at": fake.style_at})
                if u.path == "/api/mac/style":
                    b = json.loads(raw)
                    fake.style_posts.append(b)
                    kept = b["at"] > fake.style_at
                    if kept:
                        fake.style, fake.style_at = b["style"], b["at"]
                    return self.reply(200, {"ok": True, "kept": kept, "style": fake.style, "at": fake.style_at})
                if u.path == "/api/mac/style/share":
                    b = json.loads(raw)
                    fake.pool[(b["install"], b["genre"])] = b
                    return self.reply(200, {"ok": True})
                if u.path == "/api/mac/style/unshare":
                    b = json.loads(raw)
                    gone = [k for k in fake.pool if k[0] == b["install"]]
                    for k in gone:
                        del fake.pool[k]
                    return self.reply(200, {"ok": True, "removed": len(gone)})
                if u.path == "/api/mac/inbox":
                    return self.reply(200, {"unread": sum(not m["read"] for m in fake.inbox), "messages": fake.inbox})
                if u.path == "/api/mac/inbox/read":
                    b = json.loads(raw)
                    for m in fake.inbox:
                        if b.get("all") or m["id"] == b.get("id"):
                            m["read"] = True
                    return self.reply(200, {"ok": True, "unread": sum(not m["read"] for m in fake.inbox)})
                if u.path.startswith("/api/mac/admin/") and fake.email != "boss@example.test":
                    return self.reply(403, {"error": "Only the administrator can do that."})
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

    def test_names_itself_not_python(self):
        """Cloudflare refuses Python's own User-Agent (error 1010), so every call says it is The Crate."""
        cloud.connect_start(self.dir, self.url)
        self.assertTrue(self.fake.agents)
        self.assertTrue(all(a.startswith("TheCrate-Mac/") for a in self.fake.agents), self.fake.agents)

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

    def test_the_decks_playlists_go_up_only_when_they_changed(self):
        self.connect()
        decks = [{"name": "All songs", "files": ["song.aiff", "two.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        self.assertEqual(self.fake.lists, decks)
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 1)
        decks = [{"name": "All songs", "files": ["two.aiff"]}]
        run()
        self.assertEqual(self.fake.lists, decks)

    def test_the_playlists_go_before_the_first_songs_once_a_run(self):
        """The phone asks "Which songs?" once the first songs are up: all the playlists are there to pick from."""
        self.connect()
        self.fake.choice = None
        decks = [{"name": "House", "files": ["song.aiff"]}, {"name": "Techno", "files": ["two.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        sent = lambda: [c[1] for c in self.fake.calls if c[1] in ("/api/mac/lists", "/api/mac/songs")]
        run()
        self.assertEqual(sent(), ["/api/mac/lists", "/api/mac/songs"])
        self.assertEqual(self.fake.lists, decks)
        # (before the choice the Mac counts no songs, so the phone never goes by the count alone: test_phone_fill.py)
        self.assertEqual({(p["n"], p["N"]) for p in self.fake.progress}, {(0, 0)})
        decks = decks[:1]
        run()  # (no song to send: still sent)
        self.assertEqual(sent(), ["/api/mac/lists", "/api/mac/songs", "/api/mac/lists"])
        self.assertEqual(self.fake.lists, decks)

    def test_playlists_the_cloud_refuses_never_hold_up_the_songs(self):
        self.connect()
        api, tried = cloud.api, []

        def refuses(dir, method, path, *a, **k):
            if path == "/api/mac/lists":
                tried.append(len(self.fake.songs))
                raise cloud.CloudError("bad request", 400)
            return api(dir, method, path, *a, **k)
        with mock.patch.object(cloud, "api", refuses):
            cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: [{"name": "House", "files": ["song.aiff"]}])
        self.assertEqual(tried, [0, 2])  # (before the songs, and again after them)
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})

    def test_tag_names_go_once_with_the_playlists_so_a_rename_rewrites_no_song(self):
        """A song row carries only its tags' ids (ti); their names go with the playlists: a renamed tag is one write,
        not every song it is on (the cloud's daily writes)."""
        import tags
        self.connect()
        decks = [{"name": "All songs", "files": ["song.aiff", "two.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        plain = self.fake.lists_hash
        self.assertIsNone(self.fake.lists_tags)  # (no tags: sent as before, the same hash)
        self.assertEqual(plain, cloud._sha(json.dumps(decks, sort_keys=True).encode()))
        dark, _ = tags.tag_add(self.dir, "mood", "Dark")
        rows = len(self.fake.sent_items)
        run()
        self.assertEqual(self.fake.lists_tags, {dark: "Mood: Dark"})
        self.assertIsNone(tags.tag_rename(self.dir, dark, "Darker"))
        run()
        self.assertEqual(self.fake.lists_tags, {dark: "Mood: Darker"})
        self.assertEqual(len(self.fake.sent_items), rows)  # (no song went up again for it)
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 3)

    def test_a_mac_waiting_for_another_macs_turn_still_sends_its_playlists(self):
        # (each Mac's own are kept apart in the cloud: the phone has this one's at once, not once that Mac is done)
        self.connect()
        self.fake.other = "Studio iMac"
        decks = [{"name": "All songs", "files": ["song.aiff", "two.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        self.assertEqual(self.fake.lists, decks)
        self.assertFalse(self.fake.songs)  # (its songs still wait for that Mac)
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 1)  # (unchanged: no write a run)
        self.fake.limited = True  # (the account held: nothing sent, as when it's this Mac's turn)
        decks = [{"name": "All songs", "files": ["two.aiff"]}]
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 1)

    def test_the_playlists_go_again_once_a_week_unchanged_so_the_cloud_knows_this_mac_is_still_there(self):
        self.connect()
        decks = [{"name": "All songs", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 1)
        with cloud.change(self.dir) as c:
            c["lists_at"] = time.time() - cloud.LISTS_EVERY - 60
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 2)
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 2)
        cloud.disconnect(self.dir)
        self.assertNotIn("lists_at", cloud.load(self.dir))

    def test_a_mac_that_left_takes_its_playlists_and_this_one_sends_its_own_again(self):
        self.connect()
        gone = "b" * 16
        self.fake.mac_lists[gone] = [{"name": "Old Mac", "files": ["old.aiff"]}]
        decks = [{"name": "All songs", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        self.assertIn("Old Mac", [l["name"] for l in self.fake.lists])
        cloud.api(self.dir, "POST", "/api/mac/sender", {"release": True, "mac": gone})  # (that Mac's Disconnect)
        run()
        self.assertEqual(sum(1 for c in self.fake.calls if c[1] == "/api/mac/lists"), 2)
        self.assertEqual(self.fake.lists, decks)
        cloud.disconnect(self.dir)  # (this one's own go the same way)
        self.assertIn({"release": True, "mac": cloud._mac_tag(self.dir)}, self.fake.sender_bodies)
        self.assertFalse(self.fake.mac_lists)

    def test_each_batch_goes_up_as_soon_as_it_is_ready_and_a_stop_part_way_keeps_it(self):
        """A first run of a whole library takes hours: the phone gets the first songs within minutes, not at the end."""
        for f in ("three.aiff", "four.aiff"):
            self.mac[f] = {}
            with open(os.path.join(self.dir, f), "wb") as fh:
                fh.write(b"audio" + f.encode())
        self.connect()
        read, seen = [], []
        extra = self.extra
        def spy(rel):
            read.append((rel, self.fake.posts))  # (how many batches were up when this song was read)
            return extra(rel)
        self.fake.break_after = 2  # (the third batch fails: the run stops there)
        with mock.patch.object(cloud, "BATCH", 1):
            cloud.run(self.dir, self.listing, self.current, keyed, spy)
        self.assertEqual([n for _, n in read], [0, 1, 2])  # (each song read only once the one before it was up)
        self.assertEqual(len(self.fake.songs), 2)
        self.assertEqual(cloud.status(self.dir)["songs"], 2)  # (what went up before the stop is kept)
        self.assertIn("broke", cloud.status(self.dir)["error"])
        self.assertEqual(self.fake.progress[-1], {"n": 2, "N": 4, "sending": False})  # (stopped: never left "sending")
        up = set(self.fake.songs)
        self.fake.break_after = None
        calls = len(self.fake.calls)
        self.run_once()
        self.assertEqual(set(self.fake.songs), set(self.mac))
        sent = [s["f"] for s in self.fake.songs.values()]
        self.assertEqual(sum(1 for c in self.fake.calls[calls:] if c == ("POST", "/api/mac/songs")), 1)  # (only the rest)
        self.assertTrue(up < set(sent))

    def test_the_synced_playlist_goes_first_then_the_decks_lists_then_the_rest(self):
        rows = [{"f": f, "pl": pl} for f, pl in
                [("a", ""), ("b", ""), ("c", "JL"), ("d", ""), ("e", "JL"), ("f", ""), ("g", "")]]
        decks = [{"name": "All songs", "files": list("abcdefg")}, {"name": "Newest", "files": ["f", "b"]},
                 {"name": "JL", "files": ["e", "c"]}, {"name": "Dubstep", "files": ["g", "b"]}]
        self.assertEqual([r["f"] for r in cloud.order(rows, decks)], list("ecfbgad"))
        self.assertEqual([r["f"] for r in cloud.order(rows)], list("ceabdfg"))  # (no decks: JL first all the same)
        self.assertEqual(cloud.order([], decks), [])

    def test_the_run_goes_up_in_that_order(self):
        self.connect()
        self.mac["three.aiff"] = {}
        with open(os.path.join(self.dir, "three.aiff"), "wb") as fh:
            fh.write(b"audio3")
        def listing():
            got = self.listing()
            for r in got["songs"]:
                r["pl"] = "JL" if r["f"] == "three.aiff" else ""
            return got
        decks = [{"name": "Newest", "files": ["two.aiff"]}]
        with mock.patch.object(cloud, "BATCH", 1):
            cloud.run(self.dir, listing, self.current, keyed, self.extra, lambda: decks)
        self.assertEqual(list(self.fake.songs), ["three.aiff", "two.aiff", "song.aiff"])

    def test_how_far_the_mac_is_goes_to_the_app_and_the_cloud(self):
        self.connect()
        with mock.patch.object(cloud, "BATCH", 1):
            self.run_once()
        # (sending told once, then at most once a minute: a batch a few seconds later isn't told)
        self.assertEqual(self.fake.progress, [{"n": 0, "N": 2, "sending": True}, {"n": 2, "N": 2, "sending": False}])
        p = cloud.status(self.dir)["progress"]
        self.assertEqual((p["n"], p["N"], p["sending"]), (2, 2, False))
        self.run_once()  # (nothing new: nothing written, nothing told, and never "sending" with nothing to send)
        self.assertEqual(len(self.fake.progress), 2)
        self.assertEqual(cloud.status(self.dir)["progress"]["at"], p["at"])

    def test_a_long_send_is_told_about_once_a_minute(self):
        self.connect()
        now = [1000.0]
        with mock.patch.object(cloud, "BATCH", 1), mock.patch.object(cloud.time, "time", lambda: now[0]):
            extra = self.extra
            def later(rel):
                now[0] += 61  # (each song a minute on)
                return extra(rel)
            cloud.run(self.dir, self.listing, self.current, keyed, later)
        # (the first batch goes up right after "sending" was told: held back; the next, a minute on, told)
        self.assertEqual(self.fake.progress, [{"n": 0, "N": 2, "sending": True}, {"n": 2, "N": 2, "sending": True},
                                              {"n": 2, "N": 2, "sending": False}])

    def test_how_far_counts_only_songs_that_can_go(self):
        self.fake.max = 1  # (the account holds one song: the other waits for room, not counted)
        self.connect()
        self.run_once()
        self.assertEqual(self.fake.progress[-1], {"n": 1, "N": 1, "sending": False})

    def test_an_invite_link_pasted_whole_connects_to_its_site(self):
        cloud.connect_start(self.dir, self.url + "/join?c=" + "x" * 32)
        self.fake.approved = True
        self.assertTrue(cloud.connect_wait(self.dir, every=0))
        self.assertEqual(cloud.load(self.dir)["url"], self.url)

    def test_a_connected_macs_token_never_goes_to_a_new_address(self):
        self.connect()
        other = Fake()
        other.token = "tok-" + "y" * 40
        srv = ThreadingHTTPServer(("127.0.0.1", 0), other.handler())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        there = f"http://127.0.0.1:{srv.server_port}"
        cloud.connect_start(self.dir, there + "/join?c=" + "x" * 32)
        self.run_once()  # (a run while the new code waits: still the old address, with its own token)
        self.assertEqual(other.calls, [("POST", "/auth/device")])
        self.assertEqual(cloud.load(self.dir)["url"], self.url)
        other.approved = True
        self.assertTrue(cloud.connect_wait(self.dir, every=0))
        self.assertEqual((cloud.load(self.dir)["url"], cloud.token(self.dir)), (there, other.token))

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

    def test_options_says_whose_account_and_forgets_it_on_leave(self):
        self.connect()
        self.run_once()
        self.assertEqual(cloud.status(self.dir)["name"], "DJ Sam")
        self.fake.name = "x" * 90  # (the cloud caps it at 40; a longer one is never kept whole)
        self.run_once()
        self.assertEqual(cloud.status(self.dir)["name"], "x" * 40)
        self.fake.name = None  # (an older cloud, with no name field: still connected and sending, the name just empty)
        self.run_once()
        s = cloud.status(self.dir)
        self.assertEqual((s["name"], s["error"], s["email"]), ("", "", "dj@example.test"))
        self.assertTrue(s["connected"] and s["on"])
        cloud.disconnect(self.dir)
        self.assertEqual(cloud.status(self.dir)["name"], "")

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

    def test_the_macs_grid_time_goes_up_and_the_clouds_verdict_comes_back(self):
        self.connect()
        g, gt = {"bpm": 124.0, "t0": 0.1, "b0": 1}, time.time() - 30
        base = self.extra
        self.extra = lambda rel: {**base(rel), "grid": g, "gridT": gt} if rel == "song.aiff" else base(rel)
        self.run_once()
        self.assertEqual(self.fake.songs["song.aiff"]["times"]["grid"], gt)  # (when it was set here, not when sent)
        self.assertNotIn("grid", self.fake.songs["two.aiff"]["times"])
        got = []

        class Grid:  # (phone.sync's grid: what it was handed)
            def now(self, rel): return g, gt
            def put(self, rel, mine, why, t=0.0): got.append(("put", mine))
            def lost(self, rel, mine): got.append(("lost", mine))
            def clear(self, rel): got.append(("clear", None))
        mine = {"bpm": 124.0, "t0": 0.25, "b0": 1}
        self.fake.edits = [{"seq": 8, "id": "g1", "f": "song.aiff", "source": "phone", "t": time.time() + 60,
                            "base": {"pads": pads(), "mem": []}, "pads": pads(), "mem": [], "grid": mine,
                            "gbase": {"bpm": 120.0, "t0": 0, "b0": 1}, "gwon": False}]
        cloud.run(self.dir, self.listing, self.current, keyed, self.extra, grid=Grid())
        self.assertEqual(got, [("lost", mine)])  # (newer by its own clock, but the cloud kept the Mac's: so does the Mac)
        got.clear()  # (an Undo there back to no grid comes with the grid it undid, and clears that one)
        self.fake.edits = [{"seq": 9, "id": "u1", "f": "song.aiff", "source": "undo", "t": time.time() + 60, "gclear": True,
                            "gwas": g, "base": {"pads": pads(), "mem": []}, "pads": pads(), "mem": []}]
        cloud.run(self.dir, self.listing, self.current, keyed, self.extra, grid=Grid())
        self.assertEqual(got, [("clear", None)])
        now, seq = time.time(), 9  # (the cloud had no grid, and this Mac's was set 30 s ago: the newest of the two)
        for ago, said, want in ((600, {"gwas": None}, "lost"), (5, {"gwas": None}, "put"), (600, {}, "put")):
            with self.subTest(ago=ago, **said):  # ({}: an older cloud that didn't say: its word, as before)
                got.clear()
                seq += 1
                self.fake.edits = [{"seq": seq, "id": f"n{seq}", "f": "song.aiff", "source": "phone", "t": now - ago,
                                    "base": {"pads": pads(), "mem": []}, "pads": pads(), "mem": [], "grid": mine,
                                    "gbase": None, "gwon": True, **said}]
                cloud.run(self.dir, self.listing, self.current, keyed, self.extra, grid=Grid())
                self.assertEqual(got, [(want, mine)])

    def test_cues_that_cant_be_read_are_never_sent_as_no_cues(self):
        self.connect()
        self.run_once()
        was = self.fake.songs["song.aiff"]["cues"]
        self.assertTrue(was)
        unread = lambda rel: None if rel == "song.aiff" else self.current(rel)
        cloud.run(self.dir, self.listing, unread, keyed, self.extra)
        self.assertEqual(self.fake.songs["song.aiff"]["cues"], was)
        self.mac["song.aiff"] = {}  # (all of them deleted: that does go up)
        self.run_once()
        self.assertFalse(any(self.fake.songs["song.aiff"]["cues"].values()))

    def test_each_pads_own_time_comes_along_and_one_nobody_can_date_keeps_the_macs_and_is_logged(self):
        self.connect()
        self.run_once()
        now, C = time.time(), {**B, "ms": 3000}
        self.mac["song.aiff"] = {"hot:A": B}
        for id, when, ats, want in (("e1", (now - 3600, True), {"hot:A": now - 86400, "hot:C": now}, B),
                                    ("e2", (now - 3600, True), {"hot:A": now - 60, "hot:C": now}, C),
                                    ("e3", (0, False), {"hot:A": now, "hot:C": now}, B)):
            with self.subTest(id):
                if os.path.exists(os.path.join(self.dir, "cue-edits.json")):
                    os.replace(os.path.join(self.dir, "cue-edits.json"), os.path.join(self.dir, "was.json"))
                self.fake.edits = [{"seq": 7 + int(id[1]), "id": id, "f": "song.aiff", "source": "phone", "t": now, "ats": ats,
                                    "base": {"pads": pads(A=A), "mem": []}, "pads": pads(A=C, C=A), "mem": []}]
                cloud.run(self.dir, self.listing, self.current, keyed, self.extra, when=lambda rel, cues: lambda k: when,
                          at=lambda ats, k, rel: ats.get(k))
                got = self.current("song.aiff")
                self.assertEqual((got["hot:A"]["ms"], got["hot:C"]["ms"]), (want["ms"], A["ms"]))
        with open(os.path.join(self.dir, "cloud.log"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("no telling which came first"), 1)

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

    def test_a_list_empty_or_mostly_gone_takes_nothing_out_of_the_cloud(self):
        # (the music drive unmounted, a library half read: the phones would let their offline copies go)
        self.connect()
        self.run_once()
        both = {"song.aiff", "two.aiff"}
        for held in (False, True):
            self.fake.limited = held
            keep, self.mac = self.mac, {}
            self.run_once()
            self.assertEqual(set(self.fake.songs), both)
            self.assertNotIn(("POST", "/api/mac/remove"), self.fake.calls)
            self.mac = keep
        with open(os.path.join(self.dir, "cloud.log")) as f:
            self.assertIn("2 of the cloud's 2 songs are missing from this Mac's list (0 songs); none taken out", f.read())

    def test_more_than_a_fifth_or_more_than_50_songs_gone_in_one_run_waits(self):
        server = {f"s{i}.mp3": "h" for i in range(400)}
        keep, mine = lambda n: set(list(server)[n:]), set(server)
        self.assertEqual(cloud._gone(self.dir, server, keep(50), mine), list(server)[:50])   # 50 of 400: goes
        self.assertEqual(cloud._gone(self.dir, server, keep(51), mine), [])                  # 51: waits
        ten = dict(list(server.items())[:10])
        self.assertEqual(len(cloud._gone(self.dir, ten, set(list(ten)[2:]), mine)), 2)       # 2 of 10: goes
        self.assertEqual(cloud._gone(self.dir, ten, set(list(ten)[3:]), mine), [])           # 3 of 10 (over a fifth): waits
        self.assertEqual(cloud._gone(self.dir, ten, set(), mine), [])                        # an empty list: never
        self.assertEqual(cloud._gone(self.dir, {"a": "h"}, set(), mine), [])
        self.assertEqual(cloud._gone(self.dir, {"a": "h", "b": "h"}, {"a"}, {"a", "b"}), ["b"])     # (a small library still tidies)
        self.assertEqual(cloud._gone(self.dir, {"a": "h", "b": "h"}, {"a"}, {"a"}), [])  # (b: another Mac's, never this one's to take out)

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

    def test_another_mac_sending_keeps_this_one_to_the_phone_edits_and_says_which(self):
        # (one account on two Macs: only one sends, so two libraries never take out each other's songs)
        self.connect()
        self.fake.other = "Studio iMac"
        before = len(self.fake.calls)
        self.run_once()
        sent = [p for m, p in self.fake.calls[before:] if m == "POST"]
        self.assertNotIn("/api/mac/sender", sent)  # (seen in the state: nothing asked, nothing written)
        self.assertFalse({"/api/mac/songs", "/api/mac/blob", "/api/mac/remove", "/api/mac/lists", "/api/mac/gc"} & set(sent))
        self.assertIn(("GET", "/api/mac/edits"), [c[:2] for c in self.fake.calls[before:]])
        self.assertEqual(cloud.status(self.dir)["sender"], "Studio iMac")
        self.assertFalse(self.fake.songs)
        st = {**cloud.status(self.dir), "on": True, "progress": {"n": 0, "N": 2}}
        self.assertTrue(app.cloud_awake({**st, "sender": ""}, True))
        self.assertFalse(app.cloud_awake(st, True))  # (the other Mac stays awake for them, not this one)
        self.fake.other = None  # (that Mac quiet past its turn, or it left: this one sends)
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.assertEqual(cloud.status(self.dir)["sender"], "")
        cloud.disconnect(self.dir)
        self.assertLess(self.fake.calls.index(("POST", "/api/mac/sender")), self.fake.calls.index(("POST", "/api/mac/signout")))

    def test_a_long_send_renews_its_turn_and_stops_once_another_mac_has_it(self):
        self.connect()
        with mock.patch.object(cloud, "BATCH", 1), mock.patch.object(cloud, "TURN_EVERY", -1), \
                mock.patch.object(cloud, "sender", side_effect=["", "", "Studio iMac"]) as turn:
            self.run_once()
        self.assertEqual(turn.call_count, 3)  # (taken before the first song, renewed before batch 1, lost before batch 2)
        self.assertEqual(len(self.fake.songs), 1)  # (the first batch up; the next one left to that Mac)
        self.assertEqual(cloud.status(self.dir)["sender"], "Studio iMac")

    def test_two_macs_on_one_account_taking_turns_never_take_out_each_others_songs_cues_edits_or_playlists(self):
        """Mac A asleep past its turn, Mac B sends: B's library is not A's, so A's songs (their cues, grid, the phone's
        offline copies) and playlists stay; each Mac takes out only songs it sent itself and has since deleted."""
        b_dir, b_mac = tempfile.mkdtemp(), {f"b{i}.aiff": {"hot:A": B} for i in range(1, 10)}
        for f in b_mac:  # (9 songs: A's 2 are under a fifth of the cloud, so only whose song it is keeps them)
            with open(os.path.join(b_dir, f), "wb") as fh:
                fh.write(b"audio " + f.encode())
        a_lists = lambda: [{"name": "All songs", "files": sorted(self.mac)}, {"name": "Techno", "files": ["song.aiff"]}]
        b_lists = lambda: [{"name": "All songs", "files": sorted(b_mac)}, {"name": "House", "files": ["b1.aiff"]}]
        b_view = lambda rel: cueedit.view(b_dir, rel, b_mac[rel]) if rel in b_mac else None
        b_listing = lambda: {"songs": [{**self.listing()["songs"][0], "f": f, "t": f} for f in b_mac], "liked": "Liked"}
        b_extra = lambda rel: {**self.extra(rel), "path": os.path.join(b_dir, rel)}

        def run(mac):
            with mock.patch.object(cloud, "_label", lambda: "Mac " + mac):
                if mac == "A":
                    return cloud.run(self.dir, self.listing, self.current, keyed, self.extra, a_lists)
                return cloud.run(b_dir, b_listing, b_view, keyed, b_extra, b_lists)

        def asleep():  # (the sending Mac quiet past its 30 minutes)
            self.fake.turn["until"] = 0

        self.connect()
        cloud.connect_start(b_dir, self.url)
        self.assertTrue(cloud.connect_wait(b_dir, every=0))
        self.assertNotEqual(cloud._mac_tag(self.dir), cloud._mac_tag(b_dir))
        run("A")
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        a_cues = self.fake.songs["song.aiff"]["cues"]
        calls = len(self.fake.calls)
        run("B")  # (A's turn: B only takes the phone's edits, and asks nothing)
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.assertNotIn(("POST", "/api/mac/sender"), self.fake.calls[calls:])
        self.assertEqual(cloud.status(b_dir)["sender"], "Mac A")
        asleep()
        self.fake.edits = [{"seq": 7, "id": "e1", "f": "song.aiff", "t": time.time(),  # (a phone edit to A's song)
                            "base": {"pads": pads(A=A), "mem": []}, "pads": pads(A=A, B=B), "mem": []}]
        self.fake.reviews = {"song.aiff": time.time()}
        run("B")
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"} | set(b_mac))  # (none of A's taken out)
        self.assertNotIn(("POST", "/api/mac/remove"), self.fake.calls)
        self.assertEqual(self.fake.songs["song.aiff"]["cues"], a_cues)
        self.assertEqual(self.fake.turn["label"], "Mac B")
        shown = lambda: {l["name"]: sorted(l["files"]) for l in self.fake.lists}
        self.assertEqual(shown(), {"All songs": sorted(b_mac) + ["song.aiff", "two.aiff"], "Techno": ["song.aiff"],
                                   "House": ["b1.aiff"]})  # (each Mac's own lists, both kept)
        calls = len(self.fake.calls)
        run("B")  # (nothing new to send: the turn is not taken again, nothing written)
        self.assertFalse([c for c in self.fake.calls[calls:] if c[0] in ("POST", "PUT") and c[1] != "/api/mac/progress"])
        run("A")  # (B's turn: A takes the phone's edit to its own song, sends nothing)
        self.assertIn("hot:B", cueedit.changed(cueedit.pending(self.dir)["song.aiff"]))
        self.assertEqual(cloud.status(self.dir)["sender"], "Mac B")
        asleep()
        del self.mac["two.aiff"]  # (A deletes one of its own songs)
        run("A")
        self.assertEqual(set(self.fake.songs), {"song.aiff"} | set(b_mac))  # (only A's own deleted song goes)
        self.assertEqual(shown(), {"All songs": sorted(b_mac) + ["song.aiff"], "Techno": ["song.aiff"], "House": ["b1.aiff"]})
        asleep()
        run("B")
        self.assertEqual(set(self.fake.songs), {"song.aiff"} | set(b_mac))
        self.assertNotIn("two.aiff", cloud.load(b_dir).get("sent") or {})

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
        # (marked too big in its details, so the phone doesn't wait for its sound; how far counts it, the same)
        self.assertEqual({f: s["meta"].get("big") for f, s in self.fake.songs.items()}, {"song.aiff": 1, "two.aiff": 1})
        self.assertEqual(self.fake.progress[-1], {"n": 2, "N": 2, "sending": False})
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

    def test_before_the_phone_chooses_only_details_go_then_only_the_chosen_songs_sound(self):
        self.connect()
        self.fake.choice = None
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        made = []
        with mock.patch.object(phone, "aac", lambda p: made.append(os.path.basename(p)) or self.fake_aac(p)):
            run()
            self.assertEqual(made, [])
            self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
            self.assertTrue(all(s["wave"] and not s["aac"] for s in self.fake.songs.values()))
            self.fake.choice = {"lists": ["JL"]}
            run()
            self.assertEqual(made, ["two.aiff"])
            self.assertTrue(self.fake.songs["two.aiff"]["aac"])
            self.assertFalse(self.fake.songs["song.aiff"]["aac"])
            self.fake.choice = {"all": True}
            run()
            self.assertEqual(sorted(made), ["song.aiff", "two.aiff"])
            self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))

    def test_a_soundcloud_playlist_not_on_the_decks_can_be_chosen(self):
        rows = [{"f": f} for f in ("a.aiff", "b.aiff", "c.aiff")]
        decks, came = [{"name": "JL", "files": ["a.aiff"]}], lambda: [
            {"name": "HJ", "items": ["b.aiff", {"t": "On its way", "a": "", "url": "u"}]}, {"name": "JL", "items": ["c.aiff"]}]
        def want(names, st={"imports": True}):
            return cloud._audible({"choice": {"lists": names}}, rows, cloud._all_lists(self.dir, st, decks, came), {})[2][:2]
        self.assertEqual(want(["HJ"]), ({"b.aiff"}, True))
        self.assertEqual(want(["JL"]), ({"a.aiff", "c.aiff"}, True))  # (two of one name: the songs of both)
        self.assertEqual(want(["HJ", "Gone"]), ({"b.aiff"}, False))
        self.assertEqual(want(["HJ"], {}), (set(), False))  # (a cloud from before them)
        self.assertIsNone(cloud._all_lists(self.dir, {"imports": True}, None, came))

        def broken():
            raise OSError("no")
        self.assertIsNone(cloud._all_lists(self.dir, {"imports": True}, decks, broken))  # (what's up keeps its sound)

    def test_a_song_up_keeps_its_sound_when_the_mac_cant_be_sure(self):
        self.connect()
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()  # (an older cloud: all songs up)
        for i, choice in enumerate([None, {"lists": ["Gone"]}]):  # (no choice yet; a chosen playlist renamed)
            self.fake.choice = choice
            p = os.path.join(self.dir, "two.aiff")
            with open(p, "wb") as f:
                f.write(b"a changed file %d" % i)
            os.utime(p, (time.time() + 5 + i, time.time() + 5 + i))
            run()
            self.assertTrue(self.fake.songs["two.aiff"]["aac"], choice)
            self.assertTrue(self.fake.songs["song.aiff"]["aac"], choice)
        log = open(os.path.join(self.dir, "cloud.log")).read()
        self.assertEqual(log.count("CLOUD PROBLEM"), 1, log)  # (said once, for the missing playlist only)
        run()
        self.assertEqual(open(os.path.join(self.dir, "cloud.log")).read().count("CLOUD PROBLEM"), 1)

    def test_a_fresh_mac_before_a_choice_keeps_the_clouds_sound(self):
        self.connect()
        self.run_once()  # (all up)
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))
        cloud.save(self.dir, {**cloud.load(self.dir), "media": {}, "sent": {}})  # (connected again, or a new Mac)
        self.fake.choice, self.fake.sent_items = None, []
        self.run_once()
        self.assertTrue(self.fake.sent_items)
        self.assertTrue(all("aac" not in x for x in self.fake.sent_items), self.fake.sent_items)
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))

    def test_an_unsure_run_never_blocks_a_later_choice_and_unread_playlists_say_so(self):
        self.connect()
        self.fake.choice = {"all": True}
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        def lists():
            if decks is None:
                raise OSError("unreadable")
            return decks
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lists)
        run()
        self.fake.choice = {"lists": ["JL"]}
        saved = decks
        decks = None  # (the playlists can't be read: nothing leaves, and it says why)
        run()
        self.assertTrue(self.fake.songs["song.aiff"]["aac"])
        log = open(os.path.join(self.dir, "cloud.log")).read()
        self.assertIn("the playlists could not be read", log)
        self.assertNotIn("missing here", log)
        self.assertEqual(cloud.load(self.dir).get("choice_was"), {"all": True})  # (the unsure run kept nothing)
        decks = saved
        with mock.patch.object(cloud, "GONE_MAX", 0):  # (read again: the new choice goes, never "too many at once")
            run()
        self.assertFalse(self.fake.songs["song.aiff"]["aac"])

    def test_how_far_counts_a_song_once_its_sound_is_up(self):
        # (details sent before the phone's choice, sound still waiting on this Mac: not counted, so the phone isn't told
        # all is up while its songs can't play; one too big for the cloud counts, it never goes)
        self.connect()
        sent = {"a": "h", "b": "h", "c": "h"}
        cloud.progress(self.dir, sent, ["a", "b", "c", "d"], True, {"a": {"aac": "x"}, "b": {}, "c": {"big": "s"}})
        self.assertEqual(self.fake.progress[-1], {"n": 2, "N": 4, "sending": True})

    def test_a_held_mac_counts_only_the_chosen_songs(self):
        self.connect()
        self.fake.choice = {"lists": ["JL"]}
        decks = [{"name": "JL", "files": ["two.aiff"]}]
        cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        self.fake.limited = True  # (held: the month at its limit)
        self.fake.progress = []
        cloud.save(self.dir, {**cloud.load(self.dir), "progress": {}})
        cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        self.assertEqual(self.fake.progress[-1]["N"], 1)

    def test_how_far_counts_only_the_chosen_songs(self):
        self.connect()
        self.fake.choice = {"lists": ["JL"]}
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        self.assertEqual(self.fake.progress[-1], {"n": 1, "N": 1, "sending": False})

    def test_a_playlist_no_longer_chosen_takes_its_sound_out_of_the_cloud_only(self):
        self.connect()
        self.fake.choice = {"all": True}
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))
        self.fake.choice = {"lists": ["JL"]}
        run()
        self.assertFalse(self.fake.songs["song.aiff"]["aac"])  # (its details stay; the Mac's file is untouched)
        self.assertTrue(self.fake.songs["song.aiff"]["wave"])
        self.assertTrue(self.fake.songs["two.aiff"]["aac"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "song.aiff")))
        self.assertNotIn("aac", cloud.load(self.dir)["media"]["song.aiff"])

    def test_a_chosen_playlist_not_found_or_too_many_at_once_takes_no_sound_out(self):
        self.connect()
        self.fake.choice = {"all": True}
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        run = lambda: cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lambda: decks)
        run()
        self.fake.choice = {"lists": ["JL", "Gone"]}  # (a playlist the Mac can't find: nothing leaves)
        run()
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))
        self.fake.choice = {"lists": ["JL"]}
        decks = [{"name": "JL", "files": ["two.aiff"]}]
        with mock.patch.object(cloud, "GONE_MAX", 0):  # (the same choice, but a list half read: held)
            cloud.save(self.dir, {**cloud.load(self.dir), "choice_was": {"lists": ["JL"]}})
            run()
        self.assertTrue(self.fake.songs["song.aiff"]["aac"])
        self.assertIn("too many at once", open(os.path.join(self.dir, "cloud.log")).read())
        decks = [{"name": "JL", "files": ["two.aiff"]}, {"name": "House", "files": ["song.aiff"]}]
        self.fake.choice = {"lists": ["House"]}  # (a new choice the phone made: it goes)
        with mock.patch.object(cloud, "GONE_MAX", 0):
            run()
        self.assertFalse(self.fake.songs["two.aiff"]["aac"])
        self.assertTrue(self.fake.songs["song.aiff"]["aac"])

    def test_songs_off_sends_no_sound_or_cover_and_never_retries(self):
        self.connect()
        self.fake.audio = False
        made = []
        with mock.patch.object(phone, "aac", lambda p: made.append(p) or self.fake_aac(p)):
            self.run_once()
            calls = len(self.fake.calls)
            self.run_once()
        self.assertEqual(made, [])
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.assertTrue(all(s["wave"] and not s["aac"] and not s["cover"] for s in self.fake.songs.values()))
        self.assertFalse([c for c in self.fake.calls[calls:] if c == ("POST", "/api/mac/songs")])  # (all sent)
        st = cloud.status(self.dir)
        self.assertEqual(st["error"], "")
        self.assertIn("Songs stay on your own Mac and iCloud", st["note"])

    def test_a_resting_cloud_still_takes_the_details_and_says_so(self):
        self.connect()
        self.fake.resting = True
        changed = cloud.run(self.dir, self.listing, self.current, keyed, self.extra, lists=lambda: [{"name": "A", "files": []}])
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})  # (the details went up)
        self.assertEqual([c for c in self.fake.calls if c[1] == "/api/mac/blob"], [("PUT", "/api/mac/blob")])  # (one refused: no more tried)
        self.assertNotIn(("POST", "/api/mac/gc"), self.fake.calls)  # (nor the playlists or tidying: each would be refused too)
        self.assertIsNone(self.fake.lists)
        self.assertIn("resting until January 1", cloud.status(self.dir)["error"])
        self.fake.resting = False
        self.run_once()
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))
        self.assertEqual(cloud.status(self.dir)["error"], "")

    def test_songs_off_a_waveform_refused_for_now_goes_up_once_the_cloud_opens(self):
        self.connect()
        self.fake.audio, self.fake.resting = False, True
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.assertTrue(all(not s["wave"] for s in self.fake.songs.values()))
        self.fake.resting = False
        self.run_once()
        self.assertTrue(all(s["wave"] and not s["aac"] for s in self.fake.songs.values()))
        calls = len(self.fake.calls)
        self.run_once()  # (sent: not again)
        self.assertNotIn(("PUT", "/api/mac/blob"), self.fake.calls[calls:])

    def test_an_account_at_its_limit_says_so_and_sends_nothing_until_it_is_raised(self):
        self.connect()
        self.fake.limited = True
        for _ in range(3):  # (each 10-minute check: no uploads, no details; only the state read and the free tidying)
            cloud.run(self.dir, self.listing, self.current, keyed, self.extra)
        self.assertEqual({c for c in self.fake.calls if c[1].startswith("/api/mac/")}
                         - {("GET", "/api/mac/state"), ("GET", "/api/mac/edits"), ("POST", "/api/mac/gc"), ("POST", "/api/mac/progress"),
                            ("GET", "/api/mac/sc")}, set())  # (the phone's SoundCloud asks: still read, they cost no
        # space; whose turn it is: in the state, so a held Mac takes none)
        st = cloud.status(self.dir)
        self.assertEqual(st["error"], LIMIT)
        self.assertEqual(self.fake.songs, {})
        self.assertTrue(st["cost"]["limited"])
        self.assertNotIn("mailto", st["cost"])
        # Ask for more, from this Mac: kept in the cloud, the button says Sent
        self.assertEqual(cloud.ask(self.dir), "Sent. Michael will get back to you.")
        self.assertTrue(cloud.status(self.dir)["cost"]["asked"])
        self.assertEqual(self.fake.asked, 1)
        self.fake.limited = False  # (Give $5 more, or ./deploy.sh extend)
        self.run_once()
        self.assertEqual(cloud.status(self.dir)["error"], "")
        self.assertEqual(cloud.status(self.dir)["cost"], {"usd": 0.12, "cap": 5, "warn": False, "limited": False})
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))

    def test_held_a_song_gone_from_this_mac_still_goes_from_the_cloud_so_it_can_open_again(self):
        self.connect()
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.fake.limited = True
        del self.mac["two.aiff"]
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff"})  # (removing frees room: never refused, never counted)
        self.assertIn(("POST", "/api/mac/gc"), self.fake.calls)
        self.assertNotIn("two.aiff", cloud.load(self.dir).get("sent") or {})
        self.assertEqual(cloud.status(self.dir)["error"], LIMIT)

    def test_the_cloud_is_tidied_only_after_a_run_that_freed_a_file_or_once_a_day(self):
        """Each tidy reads every song and file of the account (Dec 21: one every 10 minutes spent D1's day of reads)."""
        self.connect()
        tidied = lambda: self.fake.calls[calls:].count(("POST", "/api/mac/gc"))
        calls = len(self.fake.calls)
        self.run_once()
        self.assertEqual(tidied(), 1)  # (the first run: none yet today)
        for change in (lambda: None, lambda: self.mac.__setitem__("song.aiff", {"hot:A": A, "hot:B": B})):
            change()  # (nothing, then only a cue: no file the cloud holds goes unused)
            calls = len(self.fake.calls)
            self.run_once()
            self.assertEqual(tidied(), 0)
        p = os.path.join(self.dir, "two.aiff")
        with open(p, "wb") as f:
            f.write(b"a new take of the song")
        os.utime(p, (time.time() + 5, time.time() + 5))
        calls = len(self.fake.calls)
        self.run_once()
        self.assertEqual(tidied(), 1)  # (its old sound, waveform and cover: unused now)
        del self.mac["two.aiff"]
        calls = len(self.fake.calls)
        self.run_once()
        self.assertEqual(tidied(), 1)  # (a song gone: its files)
        calls = len(self.fake.calls)
        self.run_once()
        self.assertEqual(tidied(), 0)
        with cloud.change(self.dir) as c:
            c["gc_at"] -= cloud.GC_EVERY
        self.run_once()
        self.assertEqual(tidied(), 1)  # (a day on: once anyway)

    def test_a_full_cloud_sends_a_waiting_song_only_once_then_one_a_run_to_see_if_theres_room(self):
        self.connect()
        self.fake.full = True
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})
        self.assertTrue(all(not s["aac"] for s in self.fake.songs.values()))
        calls = len(self.fake.calls)
        for _ in range(3):
            self.run_once()
        later = self.fake.calls[calls:]
        self.assertEqual(later.count(("POST", "/api/mac/songs")), 3)  # (one a run, not both)
        # (each waiting song's sound tried in turn: still no room; two.aiff's cover too, which waited with it)
        self.assertEqual(later.count(("PUT", "/api/mac/blob")), 4)
        self.fake.full = False
        self.run_once()
        self.run_once()
        self.assertTrue(all(s["aac"] for s in self.fake.songs.values()))
        calls = len(self.fake.calls)
        self.run_once()
        self.assertNotIn(("POST", "/api/mac/songs"), self.fake.calls[calls:])  # (all up: nothing sent again)

    def test_the_waiting_song_tried_goes_round_so_a_smaller_one_later_gets_its_go(self):
        self.connect()
        self.fake.full = True
        self.run_once()
        tried = []
        real = cloud._upload

        def spy(dir, have, data, kind):
            if kind == "aac":
                tried.append(data)
            return real(dir, have, data, kind)
        with mock.patch.object(cloud, "_upload", spy):
            for _ in range(4):
                self.run_once()
        self.assertEqual(tried, [b"aac of audiosong.aiff", b"aac of audiotwo.aiff"] * 2)  # (each in turn, one a run)

    def test_a_file_still_on_its_way_holds_up_only_its_own_song(self):
        self.connect()
        self.fake.on_its_way = b"audiosong.aiff"
        self.run_once()
        st = cloud.status(self.dir)
        self.assertEqual(st["error"], "")
        self.assertEqual(set(self.fake.songs), {"two.aiff"})  # (the other song still went up)
        self.assertIn(("POST", "/api/mac/gc"), self.fake.calls)  # (and the run went on to the end)
        self.fake.on_its_way = b""
        self.run_once()
        self.assertEqual(set(self.fake.songs), {"song.aiff", "two.aiff"})  # (tried again the next run)
        self.assertTrue(self.fake.songs["song.aiff"]["aac"])

    def test_the_administrators_mac_is_told_once_of_each_request_and_gives_from_here(self):
        self.connect()
        jo = {"id": "a" * 32, "day": "2026-12-17", "who": 'Jo "DJ"',
              "line": 'Jo "DJ" asked for more · $4.90 of $5 · 31.2 GB · 1,240 songs · limit reached'}
        self.fake.asks = [jo]
        with mock.patch.object(cloud.subprocess, "run") as run:
            self.run_once()
            self.run_once()  # (the next 10-minute check: not again)
            self.assertEqual(run.call_count, 1)
            script = run.call_args[0][0]
            self.assertEqual(script[:2], ["osascript", "-e"])
            self.assertEqual(script[2], 'display notification "Jo \\"DJ\\" asked for more · $4.90 of $5 · 31.2 GB · '
                                        '1,240 songs · limit reached" with title "The Crate"')
            self.fake.asks = [jo, {**jo, "id": "b" * 32, "who": "Sam", "line": "Sam asked for more · $4 of $5 · 1.0 GB · 1 song"}]
            self.run_once()
            self.assertEqual(run.call_count, 2)
        self.assertEqual(len(cloud.status(self.dir)["asks"]), 2)
        self.assertEqual(cloud.give(self.dir, "a" * 32), 10)
        self.assertEqual(self.fake.given, [{"id": "a" * 32, "usd": 5, "ask": True}])  # (only while that request is open)
        self.assertEqual([a["id"] for a in cloud.status(self.dir)["asks"]], ["b" * 32])

    # ---- the bell, the cue style kept with the account, and the opt-in shared records ----------------------------
    def learnt(self, step=None, style=None, songs=("song.aiff", "two.aiff"), at=None):
        data = cuelearn.load(self.dir)  # (as cuelearn.learn writes it)
        data.pop("style_from", None)
        data.update({"step": step or {"gap": 8}, "style": style or {"bars": True, "start": False},
                     "style_at": at or int(time.time()),
                     "last": {"songs": len(songs), "from": list(songs), "line": "Learnt", "at": 1}})
        cuelearn.save(self.dir, data)

    def test_the_bell_counts_the_unread_and_opening_one_reads_it(self):
        self.connect()
        self.fake.inbox = [{"id": 2, "at": 1, "kind": "warn", "text": "You've used 80% of this month.", "read": False},
                           {"id": 1, "at": 1, "kind": "give", "text": "Michael gave you $5 more.", "read": False}]
        self.assertEqual(cloud.inbox(self.dir)["unread"], 2)
        self.assertEqual(cloud.status(self.dir)["unread"], 2)
        cloud.read(self.dir, 2)
        self.assertEqual(cloud.status(self.dir)["unread"], 1)
        cloud.read(self.dir)
        self.assertEqual(cloud.status(self.dir)["unread"], 0)
        with self.assertRaises(cloud.CloudError) as e:  # (the panel: the cloud says who may)
            cloud.admin_users(self.dir)
        self.assertEqual(e.exception.status, 403)

    def test_the_pages_cloud_calls_are_only_the_listed_ones(self):
        with mock.patch.object(app, "DIR", self.dir):
            self.assertEqual(app.cloud_call({"call": "api", "path": "/api/mac/remove"})[0], 400)
            self.assertEqual(app.cloud_call(["inbox"])[0], 400)
            self.assertEqual(app.cloud_call({"call": "inbox"})[0], 401)  # (not connected)
            self.connect()
            self.fake.inbox = [{"id": 1, "at": 1, "kind": "give", "text": "Michael gave you $5 more.", "read": False}]
            self.assertEqual(app.cloud_call({"call": "inbox"}), (200, {"unread": 1, "messages": self.fake.inbox}))
            code, got = app.cloud_call({"call": "users"})
            self.assertEqual((code, got["error"]), (403, "Only the administrator can do that."))
        self.assertEqual(set(app.CLOUD_CALLS), {"inbox", "read", "users", "user", "act", "styles", "joins", "join", "phone", "password", "reset"})

    def test_the_admin_panel_answers_friends_asking_to_join(self):
        self.connect()
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(cloud, "api", return_value={"ok": True}) as api:
            self.assertEqual(app.cloud_call({"call": "joins"}), (200, {"ok": True}))
            app.cloud_call({"call": "join", "id": "ab12", "op": "approve"})
            app.cloud_call({"call": "join", "op": "decline"})
        self.assertEqual([c.args[1:] for c in api.call_args_list], [
            ("GET", "/api/mac/admin/requests"), ("POST", "/api/mac/admin/request", {"id": "ab12", "op": "approve"}),
            ("POST", "/api/mac/admin/request", {"id": "", "op": "decline"})])

    @unittest.skipUnless(NODE, "needs node")
    def test_invite_a_friend_and_asking_to_join_on_the_macs_page(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('id="adminInvite" type="button">Invite a friend</button>', html)
        i = html.index("function drawJoins(")
        fn = html[i:html.index("$('adminInvite').onclick", i)]
        js = r"""
const el = (tag, props = {}, ...kids) => Object.assign({tag, kids: [], append(...k) { this.kids.push(...k); }, replaceChildren(...k) { this.kids = k; },
  remove() { this.gone = true; }, querySelectorAll() { return this.kids.filter(k => k.tag === 'button'); }}, props, {kids});
const box = el('div'), $ = () => box, calls = [], said = [], S = {cloud: {url: 'https://crate.test/'}}, toast = m => said.push(m);
let fail = false, copied = null, asked = null, clip = true, tables = 0;
const drawAdmin = () => { tables++; };
const cloudCall = async b => { if (fail) throw Object.assign(new Error('Try again.'), {status: fail}); calls.push(b); return {name: 'Sam', mailed: false}; };
const navigator = {clipboard: {writeText: async t => { if (!clip) throw new Error('no'); copied = t; }}}, prompt = (m, l) => { asked = l; };
const setTimeout = () => 0, clearTimeout = () => {};
""" + fn + r"""
(async () => {
  const out = {}, text = r => r.kids.map(k => k.textContent);
  drawJoins([{id: 'a', name: 'Sam', email: 'sam@example.com'}, {id: 'b', name: 'Kim', email: 'kim@example.com', existing: true}]);
  const [sam, kim] = box.kids; out.rows = [text(sam), text(kim)];
  fail = 503; await sam.kids[1].onclick(); out.failed = [[...said], sam.kids[1].disabled, !!sam.gone]; fail = false;
  await sam.kids[1].onclick(); out.yes = text(sam);
  await kim.kids[2].onclick(); out.no = !!kim.gone; out.calls = calls; out.tables = tables;
  drawJoins([{id: 'c', name: 'Lee', email: 'lee@example.com'}]); const [lee] = box.kids;
  fail = 404; await lee.kids[1].onclick(); out.answered = [!!lee.gone, said.length]; fail = false;   // (answered on the phone: said, and the row goes)
  drawJoins(undefined); out.none = box.kids.length;
  const b = {textContent: 'Invite a friend'}; await invite(b); out.invite = [b.textContent, copied];
  clip = false; await invite({}); out.asked = asked;
  console.log(JSON.stringify(out));
})();"""
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        out = json.loads(r.stdout or "null")
        self.assertIsNotNone(out, r.stderr)
        self.assertEqual(out["rows"], [["Sam asked to join · sam@example.com", "Approve", "Decline"],
                                       ["Kim asked to join · kim@example.com · existing account", "Approve", "Decline"]])
        self.assertEqual(out["failed"], [["Try again."], False, False])
        self.assertEqual(out["answered"], [True, 2])
        self.assertEqual((out["yes"], out["no"], out["none"]), (["Sam · let in"], True, 0))
        self.assertEqual(out["calls"], [{"call": "join", "op": "approve", "id": "a"}, {"call": "users"},  # (the people table, read again)
                                        {"call": "join", "op": "decline", "id": "b"}])
        self.assertEqual(out["tables"], 1)
        self.assertEqual((out["invite"], out["asked"]), (["Copied", "https://crate.test/"], "https://crate.test/"))

    def test_the_learnt_style_goes_with_the_account_and_a_fresh_install_takes_it(self):
        self.connect()
        self.run_once()
        self.assertEqual(self.fake.style_posts, [])  # (nothing learnt: nothing sent)
        self.learnt()
        self.run_once()
        self.assertEqual(self.fake.style, {"step": {"gap": 8}, "style": {"bars": True, "start": False}})
        self.assertNotIn("from", json.dumps(self.fake.style_posts))  # (never the songs it learnt from)
        self.assertNotIn("song.aiff", json.dumps(self.fake.style_posts))
        self.run_once()
        self.assertEqual(len(self.fake.style_posts), 1)  # (unchanged: not sent again)
        # a reinstall (or another Mac): nothing learnt here, so the account's comes down
        other = tempfile.mkdtemp()
        cfg = cloud.load(self.dir)
        cfg.pop("style_sent")
        with open(os.path.join(other, cloud.CONF), "w") as g:
            json.dump(cfg, g)
        with open(os.path.join(self.dir, cloud.TOKEN)) as f, open(os.path.join(other, cloud.TOKEN), "w") as g:
            g.write(f.read())
        self.assertTrue(cloud.sync_style(other))
        self.assertEqual(cuelearn.step(other), {"gap": 8})
        self.assertEqual(cuelearn.load(other)["style"], {"bars": True, "start": False})
        self.assertNotIn("last", cuelearn.load(other))
        self.assertEqual(len(self.fake.style_posts), 1)

    def test_the_newest_style_wins(self):
        self.connect()
        self.learnt(step={"gap": 8})
        self.run_once()
        self.fake.style, self.fake.style_at = {"step": {"gap": 4, "made_up": 1}, "style": {"bars": False}}, self.fake.style_at + 50
        self.assertTrue(cloud.sync_style(self.dir))  # (another Mac learnt later: it comes here)
        self.assertEqual(cuelearn.step(self.dir), {"gap": 4})
        self.assertEqual(cuelearn.load(self.dir)["last"]["songs"], 2)  # (the rest of smart-learn.json stays)
        self.learnt(step={"gap": 8}, style={"bars": True}, at=self.fake.style_at + 100)  # (learnt again here, later still)
        self.assertFalse(cloud.sync_style(self.dir))
        self.assertEqual(self.fake.style, {"step": {"gap": 8}, "style": {"bars": True}})

    def test_newest_goes_by_when_the_style_changed_not_when_the_file_was_written(self):
        self.connect()
        self.learnt(step={"gap": 8}, at=100)
        self.fake.style, self.fake.style_at = {"step": {"gap": 4}, "style": {"bars": False}}, 5000
        data = cuelearn.load(self.dir)  # (a song marked for Learn: the file written, the style not changed)
        data["marked"] = ["two.aiff"]
        cuelearn.save(self.dir, data)
        self.assertTrue(cloud.sync_style(self.dir))
        self.assertEqual(self.fake.style, {"step": {"gap": 4}, "style": {"bars": False}})  # (the newer one kept)
        self.assertEqual(cuelearn.step(self.dir), {"gap": 4})
        self.assertEqual(cuelearn.load(self.dir)["marked"], ["two.aiff"])
        cuelearn.reset(self.dir)  # (a reset is a change too: it goes up)
        cloud.sync_style(self.dir)
        self.assertEqual(self.fake.style, {"step": {}, "style": {}})

    def test_a_learn_while_the_style_is_on_its_way_is_sent_next_time(self):
        self.connect()
        self.learnt(step={"gap": 8})
        real = cloud.api

        def learn_meanwhile(dir, m, path, *a, **k):
            r = real(dir, m, path, *a, **k)
            if path == "/api/mac/style":
                self.learnt(step={"gap": 4}, at=int(time.time()) + 5)
            return r
        with mock.patch.object(cloud, "api", learn_meanwhile):
            cloud.sync_style(self.dir)
        self.assertEqual(self.fake.style["step"], {"gap": 8})
        self.assertEqual(cuelearn.step(self.dir), {"gap": 4})  # (never overwritten)
        cloud.sync_style(self.dir)
        self.assertEqual(self.fake.style["step"], {"gap": 4})  # (never skipped)

    def test_sharing_is_off_until_switched_on_and_off_takes_it_out(self):
        self.connect()
        self.learnt()
        self.assertFalse(cloud.status(self.dir)["share"])
        self.run_once()
        self.assertEqual(self.fake.pool, {})
        self.assertNotIn(("POST", "/api/mac/style/share"), self.fake.calls)
        with mock.patch.object(cloud, "VERSION", "9.9"):
            self.assertTrue(cloud.share(self.dir, True, ["Dubstep", "Riddim", "House"]))
        self.assertTrue(cloud.status(self.dir)["share"])
        (key, rec), = self.fake.pool.items()
        self.assertEqual(key[1], "dubstep")
        self.assertRegex(key[0], r"^[0-9a-f]{32}$")
        self.assertEqual({k: rec[k] for k in ("genre", "songs", "version")}, {"genre": "dubstep", "songs": 2, "version": "9.9"})
        self.assertEqual(set(rec), {"install", "genre", "songs", "version", "style"})  # (no account, no songs)
        self.assertNotIn("song.aiff", json.dumps(rec))
        self.assertNotIn(self.fake.email, json.dumps(rec))
        self.assertFalse(cloud.sync_shared(self.dir, ["Dubstep"]))  # (unchanged: not again)
        self.assertTrue(cloud.sync_shared(self.dir, ["House"]))  # (another genre group: its own record)
        self.assertEqual(len(self.fake.pool), 2)
        cloud.share(self.dir, False)
        self.assertEqual(self.fake.pool, {})
        self.assertFalse(cloud.status(self.dir)["share"])
        self.assertFalse(cloud.sync_shared(self.dir, ["House"]))

    def test_switched_off_offline_the_shared_style_goes_on_the_next_run(self):
        self.connect()
        self.learnt()
        cloud.share(self.dir, True, ["Techno"])
        real = cloud.api

        def offline(dir, m, path, *a, **k):
            if path == "/api/mac/style/unshare":
                raise cloud.CloudError(None, "offline")
            return real(dir, m, path, *a, **k)
        with mock.patch.object(cloud, "api", offline), self.assertRaises(cloud.CloudError):
            cloud.share(self.dir, False)
        self.assertFalse(cloud.status(self.dir)["share"])
        self.assertFalse(cloud.sync_shared(self.dir, ["Techno"]))  # (off at once: nothing shared again)
        self.assertEqual(len(self.fake.pool), 1)
        self.run_once()
        self.assertEqual(self.fake.pool, {})
        self.assertNotIn("unshare_due", cloud.load(self.dir))

    def test_a_style_taken_from_the_account_is_never_shared_from_here(self):
        self.connect()
        self.fake.style, self.fake.style_at = {"step": {"gap": 4}, "style": {"bars": False}}, 5000
        cloud.share(self.dir, True, ["House"])
        self.run_once()
        self.assertEqual(cuelearn.step(self.dir), {"gap": 4})
        self.assertEqual(self.fake.pool, {})  # (learnt on another Mac: no songs here say what it is)
        self.learnt(step={"gap": 8}, at=9000)  # (learnt here: shared)
        self.assertTrue(cloud.sync_shared(self.dir, ["House"]))
        self.assertEqual(len(self.fake.pool), 1)

    def test_leaving_the_cloud_takes_the_shared_style_out_first(self):
        self.connect()
        self.learnt()
        cloud.share(self.dir, True, ["Techno"])
        self.assertEqual(len(self.fake.pool), 1)
        cloud.disconnect(self.dir)
        self.assertEqual(self.fake.pool, {})

    def test_genre_groups(self):
        g = cloud.genre_group
        self.assertEqual(g([]), "other")
        self.assertEqual(g(["Drum & Bass"]), "dnb")
        self.assertEqual(g(["Riddim", "Dubstep", "House"]), "dubstep")
        self.assertEqual(g(["Bass House", "UK Garage"]), "house")
        self.assertEqual(g(["Midtempo", "Future Bass"]), "bass")
        self.assertEqual(g(["Hip Hop", "R&B"]), "hiphop")
        self.assertEqual(g(["Trap"]), "trap")
        self.assertEqual(g(["Ambient"]), "other")
        with open(os.path.join(os.path.dirname(__file__), "cloud", "src", "style.js")) as f:
            groups = re.search(r"GENRES = \[(.*?)\]", f.read()).group(1)
        self.assertEqual({x for x, _ in cloud.GROUPS} | {"other"}, set(re.findall(r"'(\w+)'", groups)))

    def test_nothing_reads_the_shared_styles_into_the_cue_setter(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in ("cuelearn.py", "smartcues.py", "app.py", "phone.py"):
            with open(os.path.join(here, name)) as f:
                src = f.read()
            for word in ("style_pool", "admin/styles", "admin_styles(", "/style/share"):
                if name == "app.py" and word == "admin_styles(":
                    continue  # (the administrator's Export button only)
                self.assertNotIn(word, src, name)
        with open(os.path.join(here, "cloud.py")) as f:
            src = f.read()
        self.assertEqual(src.count("/api/mac/admin/styles"), 1)
        self.assertIn('return api(dir, "GET", "/api/mac/admin/styles")', src)  # (handed back as it came, never kept)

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

    def test_the_token_never_follows_a_redirect(self):
        self.connect()
        self.fake.redirect = True
        self.assertFalse(self.run_once())
        self.assertNotIn(("GET", "/leak"), self.fake.calls)
        self.assertTrue(cloud.status(self.dir)["error"])


if __name__ == "__main__":
    unittest.main()


class Automatic(unittest.TestCase):
    """Nothing for a friend to set up beyond signing in: the address ships with the app, and the library goes up soon
    after The Crate opens (not 10 minutes later)."""
    def test_the_address_is_never_in_git(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, ".gitignore")) as f:
            self.assertIn("cloud-url.txt", [ln.strip() for ln in f])  # (public repo: the address would be public)
        with open(os.path.join(here, "mac", "build-app.sh")) as f:
            self.assertIn('cp -p cloud-url.txt "$C/Resources/crate/cloud-url.txt"', f.read())  # in the app instead

    def test_the_address_beside_the_app_comes_first(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "cloud-url.txt"), "w") as f:
            f.write("https://crate.example.workers.dev\n")
        env = {k: v for k, v in os.environ.items() if k != "CRATE_CLOUD"}
        with mock.patch.object(cloud, "__file__", os.path.join(d, "cloud.py")), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(cloud._default_url(), "https://crate.example.workers.dev")

    def answer(self, text, calls):
        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def read(self, n):
                return text.encode()[:n]

        def urlopen(url, timeout=None):
            calls.append(url)
            if text is None:
                raise OSError("no connection")
            return R()
        return mock.patch.object(cloud.urllib.request, "urlopen", urlopen)

    def test_a_git_install_looks_the_address_up_once_and_keeps_it(self):
        d, calls = tempfile.mkdtemp(), []
        with mock.patch.object(cloud, "URL", "http://localhost:8787"), self.answer("https://crate.example.workers.dev/\n", calls):
            self.assertEqual(cloud.find(d), "https://crate.example.workers.dev")
            self.assertEqual(cloud.find(d), "https://crate.example.workers.dev")
            self.assertEqual(cloud.status(d)["url"], "https://crate.example.workers.dev")  # (the page asks for none)
        self.assertEqual(calls, [cloud.RELEASE])

    def test_an_odd_or_missing_answer_is_never_kept(self):
        for text in (None, "<html>Not Found</html>", "http://crate.example.test", "https://x.example/../evil"):
            d, calls = tempfile.mkdtemp(), []
            with mock.patch.object(cloud, "URL", "http://localhost:8787"), self.answer(text, calls):
                self.assertIsNone(cloud.find(d), text)
            self.assertFalse(os.path.exists(os.path.join(d, cloud.KEPT)), text)

    def test_a_mac_connected_before_its_address_was_kept_stays_on_that_address(self):
        d = tempfile.mkdtemp()
        cloud._keep_token(d, "tok-" + "x" * 40)  # (connected to the app's own address; cloud.json kept no url then)
        with open(os.path.join(d, cloud.KEPT), "w") as f:
            f.write("https://other.example.workers.dev\n")
        with mock.patch.object(cloud, "URL", "https://crate.example.workers.dev"):
            self.assertEqual(cloud.status(d)["url"], "https://crate.example.workers.dev")
            self.assertEqual(cloud._base(d), "https://crate.example.workers.dev")
        self.assertEqual(cloud.load(d)["url"], "https://crate.example.workers.dev")  # (pinned: the token's address)
        with mock.patch.object(cloud, "URL", "http://localhost:8787"):
            self.assertEqual(cloud.find(d), "https://crate.example.workers.dev")

    def test_a_token_stays_on_the_apps_own_address_with_a_port_or_slash(self):
        for given, pinned in (("https://original.example:8443", "https://original.example:8443"),
                              ("https://Original.example/", "https://original.example")):
            d = tempfile.mkdtemp()
            cloud._keep_token(d, "tok-" + "x" * 40)  # (connected before cloud.json kept the address)
            with open(os.path.join(d, cloud.KEPT), "w") as f:
                f.write("https://kept.example\n")
            with mock.patch.object(cloud, "URL", given):
                self.assertEqual(cloud.status(d)["url"], pinned)
                self.assertEqual(cloud._base(d), pinned)
            self.assertEqual(cloud.load(d)["url"], pinned)
            with mock.patch.object(cloud, "URL", "https://kept.example"):
                self.assertEqual(cloud._base(d), pinned)  # (a later address never gets this token)

    def test_a_git_installs_local_address_is_never_pinned_to_a_token(self):
        d = tempfile.mkdtemp()
        cloud._keep_token(d, "tok-" + "x" * 40)  # (a token, no address kept with it, none kept from the release)
        with mock.patch.object(cloud, "URL", "http://localhost:8787"):
            self.assertEqual(cloud._base(d), "http://localhost:8787")
            self.assertNotIn("url", cloud.load(d))  # (not pinned to localhost)
            with open(os.path.join(d, cloud.KEPT), "w") as f:
                f.write("https://crate.example.workers.dev\n")
            self.assertEqual(cloud._base(d), "https://crate.example.workers.dev")  # (the published one, once kept)
            self.assertEqual(cloud.status(d)["url"], "https://crate.example.workers.dev")

    def test_the_cloud_address_release_never_becomes_the_latest(self):
        with open(cloud.__file__) as f:
            line = next(ln for ln in f if "gh release create cloud" in ln)
        self.assertIn("--latest=false", line)  # (the app's updates and installer come from releases/latest)

    def test_an_address_that_came_with_the_app_is_never_looked_up(self):
        calls = []
        with mock.patch.object(cloud, "URL", "https://crate.example.workers.dev"), self.answer("https://other.example", calls):
            self.assertEqual(cloud.find(tempfile.mkdtemp()), "https://crate.example.workers.dev")
        self.assertEqual(calls, [])

    def test_the_main_page_says_keep_your_mac_on_only_while_work_needs_it(self):
        """One line up top (index.html keepOpen): a USB copy first, then songs going to the phone (exactly while the
        Mac is kept awake for them), then a sync; "" once nothing runs."""
        import app
        go = {"on": True, "progress": {"n": 12, "N": 1080, "sending": True}}
        copy = {"stage": "copying", "done": 5, "total": 20}
        self.assertEqual(app.keep_open("", None, go, True), "Sending songs to your phone · 12 of 1,080 · keep your Mac on, lid open")
        self.assertEqual(app.keep_open("soulseek", copy, go, True), "Copying songs to your USB · 5 of 20 · keep your Mac on, lid open")
        self.assertEqual(app.keep_open("soundcloud", None, {}, False), "Getting new songs · keep your Mac on, lid open")
        self.assertEqual(app.keep_open("soundcloud", None, go, True), "Sending songs to your phone · 12 of 1,080 · keep your Mac on, lid open")
        for c, connected in [({**go, "progress": {"n": 1080, "N": 1080}}, True), (go, False), ({**go, "error": "x"}, True),
                             ({**go, "full": True}, True), ({}, False)]:
            self.assertEqual(app.keep_open("", None, c, connected), "", c)
        self.assertIn("Getting new songs", app.keep_open("soundcloud", None, {**go, "on": False}, True))
        # a SoundCloud playlist being brought in, at a sync: read first, then its songs got; nothing once done or idle
        reading = {"state": "reading", "title": "", "n": 0, "N": 0, "coming": 0}
        work = {"state": "working", "title": "Bass Night", "n": 30, "N": 1200, "coming": 4}
        self.assertEqual(app.keep_open("soundcloud", None, {}, False, [work, reading]),
                         "Reading your SoundCloud playlist · keep your Mac on, lid open")
        self.assertEqual(app.keep_open("soulseek", None, {}, False, [work]),
                         "Getting songs for Bass Night · 30 of 1,200 · keep your Mac on, lid open")
        done = [{**work, "state": "done"}, {**work, "coming": 0}, {**work, "state": "error"}]
        self.assertEqual(app.keep_open("soundcloud", None, {}, False, done), "Getting new songs · keep your Mac on, lid open")
        self.assertEqual(app.keep_open("", None, {}, False, [work, reading]), "")
        self.assertIn("Sending songs to your phone", app.keep_open("soundcloud", None, go, True, [work]))

    def test_every_long_job_shows_in_the_one_line_then_a_minute_of_done(self):
        """keep_work: what writes to the USB or the decks first, then the other long jobs, each with how far it got;
        keep_now: the line while any runs, then its done line for a minute, then nothing."""
        import app
        idle = {"busy": False}
        with mock.patch.object(app, "rebuilding", return_value=False), mock.patch.object(app.dj, "busy", return_value=False), \
                mock.patch.object(app.autodecks, "load", return_value={}), mock.patch.object(app.backup, "progress", return_value=None), \
                mock.patch.object(app, "learn_state", return_value=idle), mock.patch.object(app, "progress", return_value=None):
            self.assertEqual(app.keep_work(), ("", []))
            with mock.patch.object(app.backup, "progress", return_value={"done": 3, "of": 40, "what": "restore"}):
                self.assertEqual(app.keep_work()[0], "Putting your backup back · 3 of 40")
            with mock.patch.object(app.dj, "busy", return_value=True):
                self.assertEqual(app.keep_work()[0], "Sending to your decks")
            with mock.patch.object(app, "progress", side_effect=lambda n: [7, 90] if n == ".aiff-progress" else None), \
                    mock.patch.object(app, "learn_state", return_value={"busy": True, "progress": {"done": 2, "total": 9}}):
                self.assertEqual(app.keep_work()[1], ["Learning your cues · 2 of 9", "Making AIFFs · 7 of 90"])
            with app.working("convert"):
                self.assertEqual(app.keep_work()[1], ["Converting your files"])
            self.assertEqual(app.keep_work(), ("", []))
            with mock.patch.object(app, "keep_work", return_value=("", ["Making AIFFs · 7 of 90"])), \
                    mock.patch.object(app.cloud, "load", return_value={}), mock.patch.object(app.cloud, "token", return_value=""), \
                    mock.patch.object(app, "_kept", {"was": "", "at": 0.0}), mock.patch.object(app.time, "time", return_value=1000.0):
                self.assertEqual(app.keep_now("", None, []), "Making AIFFs · 7 of 90 · keep your Mac on, lid open")
                with mock.patch.object(app, "keep_work", return_value=("", [])):
                    self.assertEqual(app.keep_now("", None, []), app.KEEP_DONE)
                    with mock.patch.object(app.time, "time", return_value=1061.0):
                        self.assertEqual(app.keep_now("", None, []), "")

    def test_the_mac_stays_awake_only_while_sound_is_still_to_send(self):
        import app
        go = {"on": True, "progress": {"n": 10, "N": 224}}
        self.assertTrue(app.cloud_awake(go, True))
        for c, connected in [({**go, "progress": {"n": 224, "N": 224}}, True), ({**go, "on": False}, True), (go, False),
                             ({**go, "error": cloud.SIGNED_OUT}, True), ({**go, "error": "read-only"}, True),
                             ({**go, "full": True}, True), ({"on": True}, True)]:
            self.assertFalse(app.cloud_awake(c, connected), c)
        # one caffeinate, started once and stopped once it's all up
        started, waited = [], []

        class P:
            def __init__(self, args, **kw):
                self.args, self.done = args, None
                started.append(self)

            def poll(self):
                return self.done

            def terminate(self):
                self.done = 0

            def wait(self, t=None):
                waited.append(t)
                return self.done

        state = {"c": go}
        with mock.patch.object(app.subprocess, "Popen", P), mock.patch.object(app, "_awake", None), \
                mock.patch.object(cloud, "load", lambda d: state["c"]), mock.patch.object(cloud, "token", lambda d: "t"), \
                mock.patch.object(app.os.path, "exists", lambda p: True):
            app.cloud_keep_awake()
            app.cloud_keep_awake()
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0].args, ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
            state["c"] = {**go, "progress": {"n": 224, "N": 224}}
            app.cloud_keep_awake()
            self.assertEqual(started[0].done, 0)
            self.assertEqual(len(waited), 1)  # (reaped)
            self.assertIsNone(app._awake)
            # a run about to begin (it can last hours): awake whenever the cloud is on and connected, even with all up
            app.cloud_keep_awake(starting=True)
            self.assertEqual(len(started), 2)
            state["c"] = {**go, "on": False}
            app.cloud_keep_awake()
            app.cloud_keep_awake(starting=True)
            self.assertEqual(len(started), 2)
        # the loop starts it before each run and decides after it
        calls = []

        class Stop(Exception):
            pass

        class Ev:
            n = 0

            def wait(self, t):
                Ev.n += 1
                if Ev.n > 1:
                    raise Stop

            def clear(self):
                pass

        with mock.patch.object(app, "_cloud_now", Ev()), mock.patch.object(app, "cloud_once", lambda: calls.append("run")), \
                mock.patch.object(app, "cloud_keep_awake", lambda starting=False: calls.append(starting)), \
                mock.patch.object(cloud, "find", lambda d: None):
            with self.assertRaises(Stop):
                app.cloud_loop()
        self.assertEqual(calls, [True, "run", False])

    def test_the_first_send_comes_half_a_minute_after_start(self):
        import app
        waits, runs = [], []

        class Stop(Exception):
            pass

        class Ev:
            def wait(self, t):
                waits.append(t)
                if len(waits) > 2:
                    raise Stop

            def clear(self):
                pass

        with mock.patch.object(app, "_cloud_now", Ev()), mock.patch.object(app, "cloud_once", lambda: runs.append(1)), \
                mock.patch.object(app, "DIR", tempfile.mkdtemp()), mock.patch.object(cloud, "find", lambda d: None):
            with self.assertRaises(Stop):
                app.cloud_loop()
        self.assertEqual(waits, [app.CLOUD_FIRST, 600, 600])
        self.assertLessEqual(app.CLOUD_FIRST, 60)
        self.assertEqual(len(runs), 2)
