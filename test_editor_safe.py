"""The Cue Editor on a busy Mac (Dec 26: a song's cues saved from two places while every answer took 20 seconds, the
next song's deck stayed blank and "Put them back" showed nothing). A song always loads, one slow answer never holds
the others, a refused or lost save sorts itself out, what you did is kept until the app has it, and nothing automatic
changes a song you are at.

    python3 -m unittest test_editor_safe

Temp folders only."""
import io, json, os, shutil, subprocess, tempfile, threading, time, unittest
from unittest import mock

import app, cueedit, cues, oneflight, phone, smartedit

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")


def cue(s, name):
    return {"ms": int(s * 1000), "s": s, "name": name, "code": 1}


def names(pads):
    return [c and c["name"] for c in pads]


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        open(os.path.join(self.tmp, "a.aiff"), "wb").close()
        kept = {"out": None, "dir": None, "of": 0, "press": 0, "at": 0.0, "took": 0.0, "soon": False, "built": 0,
                "busy": False, "err": None}
        for p in (mock.patch.object(app, "DIR", self.tmp), mock.patch.object(app, "OUT", self.tmp),
                  mock.patch.object(app, "dj_run"), mock.patch.object(app, "rb_running", return_value=True),
                  mock.patch.dict(app._dj_kept, kept)):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, method, path, body=None):
        h = app.Handler.__new__(app.Handler)
        h.path, h.command = path, method
        raw = json.dumps(body or {}).encode()
        host = f"localhost:{app.PORT}"
        h.headers = {"Host": host, "Origin": "http://" + host, "Content-Length": str(len(raw))}
        h.rfile, got = io.BytesIO(raw), {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_GET() if method == "GET" else h.do_POST()
        return got["code"], got["reply"]

    def save(self, pads, base=(), v=0, mem=(), **more):
        full = lambda x: list(x) + [None] * (8 - len(x))
        return self.ask("POST", "/api/dj/padcues", {"file": "a.aiff", "base": full(base), "baseMem": [],
                                                    "pads": full(pads), "mem": list(mem), "v": v, **more})

    def now(self):
        return names(app.pad_cues("a.aiff")["pads"])[:4]


class TheSamePadTwice(Server):
    def test_an_old_page_and_another_save_on_the_same_song(self):
        """What happened: the page has the song open, another program saves it, then the page saves on its old copy.
        Never turned away: the pads you changed are yours, the ones you didn't touch take the newer cue."""
        self.assertEqual(self.save([cue(1, "Old A"), cue(2, "Old B")])[0], 200)
        old = [cue(1, "Old A"), cue(2, "Old B")]
        self.assertEqual(self.save([cue(5, "Their A"), cue(2, "Old B"), cue(6, "Their C")], old, v=1)[0], 200)
        code, r = self.save([cue(7, "My A"), cue(2, "Old B"), None, cue(8, "My D")], old, v=1, slim=1, id="x1")
        self.assertEqual(code, 200)
        self.assertEqual(self.now(), ["My A", "Old B", "Their C", "My D"])
        self.assertEqual(names(r["merged"]["pads"])[:4], self.now())  # (the page takes in what it didn't have)

    def test_a_save_sent_again_goes_in_once(self):
        """The answer got lost, the page sends the same save again; meanwhile another screen changed that pad."""
        self.assertEqual(self.save([cue(1, "Mine")], id="one", slim=1)[0], 200)
        self.assertEqual(self.save([cue(2, "Theirs")], [cue(1, "Mine")], v=1, id="two")[0], 200)
        code, r = self.save([cue(1, "Mine")], id="one", slim=1, again=1)
        self.assertEqual((code, r["v"], names(r["merged"]["pads"])[0]), (200, 2, "Theirs"))
        self.assertEqual((self.now()[0], oneflight.version(self.tmp, "cue:a.aiff")), ("Theirs", 2))

    def test_a_save_kept_in_the_browser_gives_way_to_a_change_made_after_it(self):
        made = time.time() - 3000
        self.assertEqual(self.save([cue(2, "Newer A")])[0], 200)
        code, _ = self.save([cue(1, "Kept A"), cue(3, "Kept B")], v=0, id="k", at=made, again=1)
        self.assertEqual((code, self.now()[:2]), (200, ["Newer A", "Kept B"]))
        times = cueedit._read(self.tmp)["a.aiff"]["times"]
        self.assertAlmostEqual(times["hot:B"], made, delta=1)  # (a deck's own change since then still wins)

    def test_a_save_made_just_now_has_no_older_time(self):
        self.assertEqual(self.save([cue(2, "Newer A")])[0], 200)
        self.assertEqual(self.save([cue(1, "Mine")], v=0, id="k", at=time.time() - 5)[0], 200)
        self.assertEqual(self.now()[0], "Mine")

    def test_the_pages_save_never_waits_for_the_whole_page(self):
        with mock.patch.object(app, "dj_state", side_effect=AssertionError("worked out")):
            self.assertEqual(self.save([cue(1, "One")], slim=1, id="q"), (200, {"v": 1}))
            grid = {"file": "a.aiff", "bpm": 128, "t0": 0.05, "b0": 0, "v": 0, "slim": 1}
            code, r = self.ask("POST", "/api/dj/grid", grid)
        self.assertIn(code, (200, 400))  # (no beat grid in an empty file: said, not worked out)


class NewestWins(Server):
    """An edit the page kept while the app was away goes by when it was made, pad by pad: whatever order it comes in,
    and against rekordbox and the decks too, whose changes don't raise the page's version."""
    def two_saves(self, a, b, key):
        n0 = time.time() - 60
        self.assertEqual(self.save(*b, id="j2", at=n0 + 5, slim=1)[0], 200)
        self.assertEqual(self.save(*a, id="j1", at=n0, slim=1, again=1)[0], 200)
        e = cueedit._read(self.tmp)["a.aiff"]
        self.assertIn(key, cueedit.changed(e))  # (what the decks get)
        return e

    def test_two_saves_landing_the_wrong_way_round_both_reach_the_decks(self):
        a, b = cue(1, "My A"), cue(2, "My B")
        e = self.two_saves(([a],), ([a, b], [a]), "hot:A")
        self.assertEqual((self.now()[:2], set(cueedit.changed(e))), (["My A", "My B"], {"hot:A", "hot:B"}))

    def test_the_wrong_way_round_with_the_same_pad_the_later_one_stays(self):
        a, b = cue(1, "First"), cue(2, "Second")
        self.two_saves(([a],), ([b], [a]), "hot:A")
        self.assertEqual(self.now()[0], "Second")

    def test_the_wrong_way_round_keeps_a_memory_cue(self):
        m, n0 = cue(4, "Mem"), time.time() - 60
        body = dict(pads=[cue(2, "My B")], mem=[m], v=0, id="j2", at=n0 + 5, slim=1)
        self.assertEqual(self.save(**body, baseMem=[m])[0], 200)
        self.assertEqual(self.save([], mem=[m], v=0, id="j1", at=n0, slim=1, again=1)[0], 200)
        self.assertIn("mem:4000", cueedit.changed(cueedit._read(self.tmp)["a.aiff"]))

    RB = {"ms": 9000, "name": "RB new", "color": "#28e214"}

    def own_times(self, times):
        """What rekordbox itself says of its cues: {key: (cue, seconds ago)}."""
        got = {k: [v, time.time() - ago] for k, (v, ago) in times.items()}
        p = mock.patch.object(app, "rekordbox_times", lambda rel: got, create=True)
        p.start()
        self.addCleanup(p.stop)

    def rekordbox(self, ago, changes=True, before=None, own=None):
        """Pad A was changed in rekordbox, and a sync took it in, this many seconds ago (own: rekordbox's own time)."""
        self.own_times({"hot:A": (self.RB, own or ago)})
        t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago))
        run = {"time": t, "changes": [{"rel": "a.aiff", "key": "hot:A", "place": "Engine", "old": None, "new": self.RB}]
               if changes else []}
        if before is not None:
            run["truth"] = {"a.aiff": before}
        for name, v in (("state", {"tracks": {"a.aiff": {"truth": {"hot:A": self.RB}, "rekordbox": {"hot:A": self.RB}}}}),
                        ("history", [run])):
            with open(os.path.join(self.tmp, f"cues-{name}.json"), "w") as f:
                json.dump(v, f)

    def decks_get(self, ago):
        """What the next sync puts on pad A, with rekordbox's own copy changed that long ago."""
        class Place:
            kind, name, writable = "mac", "rekordbox", True
            cues = staticmethod(lambda rel: {"hot:A": dict(self.RB)})
            time = staticmethod(lambda rel, key: time.time() - ago)
        truth, e = {"hot:A": dict(self.RB)}, cueedit._read(self.tmp).get("a.aiff")
        if e:
            cues.pad_apply("a.aiff", e, [Place], truth, {"rekordbox": {"hot:A": dict(self.RB)}}, {}, [], set(), {})
        return truth["hot:A"]["name"]

    def kept(self, ago, v=0, pads=None, **more):
        return self.save(pads or [cue(5, "Kept page edit")], [cue(1, "Older")], v=v, id="k", at=time.time() - ago,
                         again=1, slim=1, **more)

    def test_a_day_old_kept_edit_never_beats_a_newer_rekordbox_change(self):
        for older_page in (False, True):
            with self.subTest(older_page=older_page):
                self.rekordbox(3600)
                if older_page:
                    oneflight.bump(self.tmp, "cue:a.aiff")
                code, r = self.kept(86400, v=oneflight.version(self.tmp, "cue:a.aiff") - older_page)
                self.assertEqual((code, self.now()[0], self.decks_get(3600)), (200, "RB new", "RB new"))
                self.assertEqual(names(r["merged"]["pads"])[0], "RB new")  # (the page shows it too)

    def test_a_rekordbox_change_no_other_library_was_there_for_counts_too(self):
        self.rekordbox(3600, changes=False, before={"hot:A": {"ms": 1000, "name": "Older"}})
        self.assertEqual((self.kept(86400)[0], self.now()[0], self.decks_get(3600)), (200, "RB new", "RB new"))

    def test_a_kept_edit_made_after_the_rekordbox_change_wins(self):
        self.rekordbox(3600)
        self.assertEqual((self.kept(600)[0], self.now()[0]), (200, "Kept page edit"))
        self.assertEqual(self.decks_get(3600), "Kept page edit")

    def test_a_late_sync_doesnt_make_a_rekordbox_change_newer_than_your_page_edit(self):
        """Changed in rekordbox 2 h ago, in the page 1 h ago (not sent), synced 10 min ago: the page's is the newest."""
        self.rekordbox(600, own=7200)
        self.assertEqual((self.kept(3600)[0], self.now()[0]), (200, "Kept page edit"))
        self.assertEqual(self.decks_get(7200), "Kept page edit")

    def test_a_change_with_only_its_syncs_time_is_asked(self):
        """From a USB (written into rekordbox too, which dates it by that), or rekordbox can't be read."""
        for name, place, own in (("usb", "mac", {"hot:A": (self.RB, 600)}), ("unread", "Engine", {})):
            with self.subTest(name):
                self.rekordbox(600)
                with open(os.path.join(self.tmp, "cues-history.json")) as f:
                    runs = json.load(f)
                runs[0]["changes"][0]["place"] = place
                with open(os.path.join(self.tmp, "cues-history.json"), "w") as f:
                    json.dump(runs, f)
                self.own_times(own)
                self.assertEqual((self.kept(3600)[0], self.now()[0]), (409, "RB new"))

    def test_each_memory_cue_goes_by_its_own_time(self):
        """Memory cue 1 taken out a day ago, changed in rekordbox 1 h ago; another one added in the page 10 min ago. (A
        page open since before: one time for them all, still taken.)"""
        one, new, now = cue(4, "Mem"), cue(6, "New mem"), time.time()
        rb = {"ms": 4000, "name": "RB mem", "color": "#28e214"}
        for name, ats, want in (("each", {"mem:4000": now - 86400, "mem:6000": now - 600}, {"RB mem", "New mem"}),
                                ("old page", {"mem": now - 600}, {"New mem"})):
            with self.subTest(name):
                self.rekordbox(3600)
                for f, v in (("state", {"tracks": {"a.aiff": {"truth": {"mem:4000": rb}, "rekordbox": {"mem:4000": rb}}}}),
                             ("history", [{"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600)), "changes":
                                           [{"rel": "a.aiff", "key": "mem:4000", "place": "Engine", "new": rb}]}])):
                    with open(os.path.join(self.tmp, f"cues-{f}.json"), "w") as out:
                        json.dump(v, out)
                self.own_times({"mem:4000": (rb, 3600)})
                code, _ = self.save([], mem=[new], baseMem=[one], v=oneflight.version(self.tmp, "cue:a.aiff"), id=name,
                                    at=now - 600, again=1, slim=1, ats=ats)
                got = app.pad_cues("a.aiff")["mem"]
                self.assertEqual((code, {c["name"] for c in got}), (200, want))
                if os.path.exists(os.path.join(self.tmp, "cue-edits.json")):
                    os.replace(os.path.join(self.tmp, "cue-edits.json"), os.path.join(self.tmp, "was.json"))

    def test_a_later_rekordbox_change_to_another_pad_never_holds_yours_back(self):
        """B in the page 1 h ago, C in rekordbox 30 min ago: B goes in, sent before the sync or after it."""
        now, c_ = time.time(), {"ms": 3000, "name": "RB C", "color": "#28e214"}

        class Place:
            kind, name, writable = "mac", "rekordbox", True
            cues = staticmethod(lambda rel: {"hot:C": dict(c_)})
            time = staticmethod(lambda rel, key: now - 1800)
        for first in (True, False):
            with self.subTest(sent="before" if first else "after"):
                self.own_times({"hot:C": (c_, 1800)})
                have = {} if first else {"hot:C": c_}
                for f, v in (("state", {"tracks": {"a.aiff": {"truth": have, "rekordbox": have}}}),
                             ("history", [] if first else [
                                 {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 600)), "changes":
                                  [{"rel": "a.aiff", "key": "hot:C", "place": "Engine", "new": c_}]}])):
                    with open(os.path.join(self.tmp, f"cues-{f}.json"), "w") as out:
                        json.dump(v, out)
                code, _ = self.save([None, cue(2, "My B")], v=oneflight.version(self.tmp, "cue:a.aiff"), id=str(first),
                                    at=now - 3600, again=1, slim=1)
                truth = {"hot:C": dict(c_)}
                cues.pad_apply("a.aiff", cueedit._read(self.tmp)["a.aiff"], [Place], truth,
                               {"rekordbox": dict(have)}, {}, [], set(), {})
                self.assertEqual((code, self.now()[1], truth["hot:B"]["name"], truth["hot:C"]["name"]),
                                 (200, "My B", "My B", "RB C"))
                os.replace(os.path.join(self.tmp, "cue-edits.json"), os.path.join(self.tmp, "was.json"))

    def test_a_phones_older_pad_in_a_newer_edit_keeps_its_own_time(self):
        self.rekordbox(3600)
        now, base = time.time(), {"pads": [cue(1, "Older"), *[None] * 7], "mem": []}
        got = phone.sync(self.tmp, [{"id": "p1", "f": "a.aiff", "t": now - 600, "base": base, "mem": [],
                                     "pads": [cue(5, "Day-old A"), cue(6, "New B"), *[None] * 6],
                                     "ats": {"hot:A": now - 86400, "hot:B": now - 600}}],
                         app.pad_current, app.pad_keyed_rel, when=app.slot_times, at=app.slot_at)
        self.assertEqual((self.now()[:2], [(x["key"], x["mine"]) for x in got["conflicts"]]),
                         (["RB new", "New B"], [("hot:A", False)]))

    def test_the_same_when_it_comes_through_the_cloud(self):
        self.rekordbox(3600)
        now, base = time.time(), {"pads": [cue(1, "Older"), *[None] * 7], "mem": []}
        edit = {"id": "p1", "f": "a.aiff", "t": now - 600, "base": base, "mem": [],
                "pads": [cue(5, "Day-old A"), cue(6, "New B"), *[None] * 6],
                "ats": {"hot:A": now - 86400, "hot:B": now - 600}}
        api = lambda dir, how, path, *a, **k: {"edits": [{**edit, "seq": 1}] if path.endswith("since=0") else [],
                                               "reviews": {}} if "/edits" in path else {}
        with mock.patch.object(app.cloud, "api", api), mock.patch.object(app.cloud, "token", lambda dir: "x"), \
                mock.patch.object(app, "phone_songs", mock.Mock(side_effect=OSError("far enough"))):
            with app.cloud.change(self.tmp) as c:
                c.update(on=True, url="http://127.0.0.1:1")
            app.cloud_once()
        self.assertEqual(self.now()[:2], ["RB new", "New B"])
        self.assertAlmostEqual(cueedit._read(self.tmp)["a.aiff"]["times"]["hot:B"], now - 600, delta=1)

    def test_a_phones_pad_waits_to_be_asked_when_nobody_knows_when_the_macs_changed(self):
        """No time at all, or only when an update saw it (after the phone's): the Mac's stays, the phone's is one tap
        away. Seen before the phone's change: the phone's goes in, as before."""
        base = {"pads": [cue(1, "Older"), *[None] * 7], "mem": []}
        for name, ago, changes, want in (("no time", 3600, False, "ask"), ("seen after", 600, True, "ask"),
                                         ("seen before", 7200, True, "phone")):
            with self.subTest(name):
                self.rekordbox(ago, changes=changes)
                self.own_times({})
                got = phone.sync(self.tmp, [{"id": name, "f": "a.aiff", "t": time.time() - 3000, "base": base, "mem": [],
                                             "pads": [cue(5, "Phone A"), cue(6, "Phone B"), *[None] * 6]}],
                                 app.pad_current, app.pad_keyed_rel, when=app.slot_times, at=app.slot_at)
                one = got["conflicts"][0]
                self.assertEqual((self.now()[:2], len(got["conflicts"]), one["mine"], one.get("ask", False)),
                                 (["RB new" if want == "ask" else "Phone A", "Phone B"], 1, want != "ask", want == "ask"))
                if want == "ask":
                    self.assertEqual(phone.swap(self.tmp, name, "hot:A", app.pad_current), "a.aiff")
                    self.assertEqual(self.now()[:2], ["Phone A", "Phone B"])
                os.replace(os.path.join(self.tmp, "cue-edits.json"), os.path.join(self.tmp, "was.json"))

    def test_changed_nobody_knows_when_is_asked_not_written_over(self):
        self.rekordbox(3600, changes=False)
        self.assertEqual((self.kept(86400)[0], self.now()[0]), (409, "RB new"))

    def test_an_older_pad_inside_a_newer_save_keeps_its_own_time(self):
        self.rekordbox(3600)
        now = time.time()
        code, _ = self.kept(600, pads=[cue(5, "Day-old A"), cue(6, "New B")],
                            ats={"hot:A": now - 86400, "hot:B": now - 600})
        self.assertEqual((code, self.now()[:2], self.decks_get(3600)), (200, ["RB new", "New B"], "RB new"))
        self.assertAlmostEqual(cueedit._read(self.tmp)["a.aiff"]["times"]["hot:B"], now - 600, delta=1)

    def test_the_same_for_an_older_pad_in_a_save_just_made(self):
        self.rekordbox(3600)
        now = time.time()
        code, _ = self.save([cue(5, "Day-old A"), cue(6, "New B")], [cue(1, "Older")], v=0, id="k", at=now, slim=1,
                            ats={"hot:A": now - 86400, "hot:B": now})
        self.assertEqual((code, self.now()[:2]), (200, ["RB new", "New B"]))

    def test_an_older_grid_never_goes_over_a_newer_one(self):
        with open(os.path.join(self.tmp, "grid-edits.json"), "w") as f:
            json.dump({"a.aiff": {"bpm": 128, "ms": 50, "b0": 0, "t": time.time() - 100}}, f)
        grid = {"file": "a.aiff", "bpm": 127, "t0": .05, "b0": 0, "v": 0, "slim": 1, "again": 1}
        self.assertEqual(self.ask("POST", "/api/dj/grid", {**grid, "at": time.time() - 500})[0], 409)
        self.assertNotEqual(self.ask("POST", "/api/dj/grid", {**grid, "at": time.time() - 50})[0], 409)

    def test_pads_moved_along_on_both_screens_never_drop_a_cue(self):
        one, two, three, x = cue(1, "1"), cue(2, "2"), cue(3, "3"), cue(.5, "X")
        self.save([one, two, three])
        self.save([x, one, two, three], [one, two, three], v=1)
        self.assertEqual(self.save([one, three], [one, two, three], v=1, id="p", slim=1)[0], 409)  # (the page asks)
        self.assertEqual(self.now(), ["X", "1", "2", "3"])


class OneAnswer(Server):
    """dj_answer(): however many pages ask, one is worked out at a time, and a slow one never holds the page."""
    def test_many_looks_at_once_work_it_out_once(self):
        ran, go = [], threading.Event()

        def slow():
            ran.append(1)
            go.wait(5)
            return {"n": len(ran)}
        got = []
        with mock.patch.object(app, "dj_state", side_effect=slow):
            ts = [threading.Thread(target=lambda: got.append(app.dj_answer())) for _ in range(8)]
            [t.start() for t in ts]
            time.sleep(.2)
            go.set()
            [t.join(5) for t in ts]
        self.assertEqual((len(ran), got), (1, [{"n": 1}] * 8))

    def test_a_slow_answer_gives_the_kept_one_and_the_next_look_gets_the_new_one(self):
        with mock.patch.object(app, "dj_state", return_value={"n": 1}):
            app.dj_answer()
        go = threading.Event()
        with mock.patch.object(app, "dj_state", side_effect=lambda: (go.wait(5), {"n": 2})[1]), \
                mock.patch.object(app, "DJ_WAIT", .1):
            t0 = time.time()
            self.assertEqual(app.dj_answer(), {"n": 1})
            self.assertLess(time.time() - t0, 1)
            go.set()
            time.sleep(.2)
            self.assertEqual(app.dj_answer(), {"n": 2})

    def test_after_a_press_the_answer_is_worked_out_since(self):
        go = threading.Event()
        with mock.patch.object(app, "dj_state", return_value={"n": 1}):
            app.dj_answer()
        with mock.patch.object(app, "dj_state", side_effect=lambda: (go.wait(5), {"n": 2})[1]), \
                mock.patch.object(app, "DJ_WAIT", .05):
            app.dj_pressed()
            threading.Timer(.3, go.set).start()
            self.assertEqual(app.dj_answer(), {"n": 2})

    def test_an_error_is_passed_on_and_the_next_look_tries_again(self):
        with mock.patch.object(app, "dj_state", side_effect=OSError("busy")):
            self.assertRaises(OSError, app.dj_answer)
        with mock.patch.object(app, "dj_state", return_value={"n": 3}):
            self.assertEqual(app.dj_answer(), {"n": 3})


class OpenSongs(Server):
    def test_loading_and_using_a_song_says_it_is_open(self):
        self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
        self.assertEqual(self.ask("GET", "/api/dj/padcues?f=a.aiff")[0], 200)
        self.assertTrue(cueedit.is_open(self.tmp, "a.aiff"))
        with mock.patch.object(cueedit.time, "time", return_value=time.time() + cueedit.OPEN_SECS + 1):
            self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
            self.assertEqual(self.ask("GET", "/api/dj/open?f=a.aiff&f=gone.aiff")[0], 200)
            self.assertTrue(cueedit.is_open(self.tmp, "a.aiff"))
        self.assertFalse(cueedit.is_open(self.tmp, "gone.aiff"))

    def test_a_note_that_cant_be_read_or_written_holds_nothing_up(self):
        with open(os.path.join(self.tmp, cueedit.OPEN), "w") as f:
            f.write("{half")
        self.assertFalse(cueedit.is_open(self.tmp, "a.aiff"))
        with mock.patch.object(cueedit.os, "replace", side_effect=OSError("full")):
            cueedit.opened(self.tmp, "a.aiff")

    def test_a_redo_left_for_an_open_song_goes_on_later(self):
        with open(os.path.join(self.tmp, os.path.basename(smartedit.FILE)), "w") as f:
            json.dump({"songs": {"a.aiff": {"again": True}}}, f)
        made = []
        with mock.patch.dict(app._dj, {"redo": None, "timer": None}), \
                mock.patch.object(app.threading, "Timer",
                                  side_effect=lambda s, go: made.append((s, go)) or mock.Mock()):
            app.redo_later()
            self.assertEqual(made, [])  # (not open: the run did it)
            cueedit.opened(self.tmp, "a.aiff")
            app.redo_later()
            app.redo_later()
            self.assertEqual(len(made), 1)
            self.assertGreater(made[0][0], cueedit.OPEN_SECS)
            made[0][1]()
            app.dj_run.assert_called_once_with(0)


class LowPriority(unittest.TestCase):
    def test_every_sync_copy_and_decks_update_the_app_starts_is_niced(self):
        import re
        with open(os.path.join(HERE, "app.py"), encoding="utf-8") as f:
            src = f.read()
        jobs = [m for m in re.findall(r"Popen\((.{0,90})", src)
                if re.search(r"(sync|usb|soulseek-now)\.sh\"|autodecks\.py|dj\.py|kind \+", m)]
        self.assertGreater(len(jobs), 10)
        self.assertEqual([j for j in jobs if not j.startswith("low(")], [])
        self.assertEqual(subprocess.run(app.low(["/bin/sh", "-c", "ps -o ni= -p $$"]), capture_output=True,
                                        text=True).stdout.strip(), str(min(20, os.nice(0) + 10)))


# Names a cut-out piece of the page doesn't have are functions that do nothing: only what a test is about is real.
AROUND = r"""
const said = [], calls = [], decks = [], noop = () => {};
const store = {}; const localStorage = new Proxy(store, { get: (o, k) => k === 'getItem' ? x => (x in o ? o[x] : null) :
  k === 'setItem' ? (x, v) => { o[x] = String(v); } : k === 'removeItem' ? x => { delete o[x]; } : o[k] });
const nap = ms => new Promise(go => setTimeout(go, ms));
const answer = (status, j) => ({ ok: status < 400, status, json: async () => j, text: async () => JSON.stringify(j) });
const base = { said, calls, decks, localStorage, console, setTimeout, clearTimeout, setInterval: noop, quant: false,
  isUsb: f => /^usb/.test(f), onMac: f => ({ file: f, title: f }), S: { songs: [] }, FAST: 1,
  say: (D, t, bad) => said.push((bad ? '! ' : '') + t), leave: async () => true,
  document: { dispatchEvent: noop, hidden: false }, CustomEvent: function () {}, addEventListener: noop,
  deckAudio: src => { const a = { src, currentTime: 0, duration: 0, paused: true, close() { a.closed = true; }, setLock: noop };
    base.fetch(src).then(r => { if (r.ok) { a.duration = 200; a.onloadedmetadata && a.onloadedmetadata(); } else a.onerror && a.onerror(); },
      () => a.onerror && a.onerror()); return a; },
  bandWave: w => w, withV: (D, k, f, b) => ({ ...b, v: (D.vs || {})[k + f] || 0 }),
  seen: (D, k, f, v) => { if (v != null) (D.vs = D.vs || {})[k + f] = v; }, tick: () => false };
const page = js => { const env = new Proxy(base, { has: (o, k) => k in o || !(k in globalThis), get: (o, k) => k === Symbol.unscopables ?
  undefined : k in o ? o[k] : noop }); return new Function('env', 'with (env) { ' + js + ' }')(env); };
const pads = (...x) => [...x, ...Array(8 - x.length).fill(null)], c = (s, name) => ({ s, ms: s * 1000, name, code: 1 });
const deck = more => { const D = { n: 0, busy: { hidden: true }, undo: [], naming: -1, notes: [], saving: 0, pads: pads(), mem: [], ...more };
  decks.push(D); return D; };
const n = p => p.map(x => x && x.name).slice(0, 4);
"""


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8") as f:
            js = f.read()
        cut = lambda a, b: js[(i := js.index(a)):js.index(b, i)]
        load = cut("  const rest = ms =>", "  const WHEEL = ")
        edits = cut("  const per = g =>", "  const now =") + cut("  function setGrid(D, g, why)", "  function sendGrid(D)") + \
            cut("  const snapshot = D =>", "  // ---- the waveforms")
        grid = cut("  function gnorm(g)", "  function drawGridRow(D)")
        # (the page's own waits, a hundred times shorter)
        cls.js = (load + edits + "\nreturn { load, refresh, change, undo, save, reload, resend, stale, away, keptEdits, pending, waiting, leave, setGrid };")\
            .replace("setTimeout(go, ", "setTimeout(go, .01 * ").replace("rest(3000)", "rest(300)")
        cls.with_grid = (grid + cls.js).replace("leave, setGrid }", "leave, setGrid, sendGrid }")

    def run_js(self, scenario, js=None):
        code = AROUND + "const P = page(%s); base.drawHead = P.waiting;\n(async () => { %s })().then(() => process.exit(0), e => { console.error(e.stack); " \
            "process.exit(1); });" % (json.dumps(js or self.js), scenario)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        return json.loads(r.stdout)

    def test_each_part_shows_as_it_comes_and_loading_says_so_until_all_are_in(self):
        got = self.run_js("""
let wave; base.fetch = async u => { if (u.startsWith('/wave')) { await new Promise(go => { wave = go; }); return answer(200, { w: 1 }); }
  if (u.startsWith('/play')) return answer(200); return answer(200, { pads: pads(c(1, 'A')), mem: [], v: 4 }); };
const D = deck(), out = {}; const l = P.load(D, { file: 'b.aiff' }); await nap(0); out.start = D.busy.hidden;
await l; out.cues = [n(D.pads)[0], D.ready, D.audio.duration, D.busy.hidden];
wave(); await nap(20); out.end = [!!D.wave, D.busy.hidden]; console.log(JSON.stringify(out));""")
        self.assertEqual(got, {"start": False, "cues": ["A", True, 200, False], "end": [True, True]})

    def test_what_didnt_answer_is_asked_again_until_it_comes(self):
        got = self.run_js("""
const t = {}; base.fetch = async u => { const k = u.split('?')[0]; t[k] = (t[k] || 0) + 1;
  if (t[k] < 3) { if (t[k] === 1) throw new Error('no answer'); return answer(503, {}); }
  return answer(200, k === '/api/dj/padcues' ? { pads: pads(c(1, 'A')), mem: [], v: 1 } : { w: 1 }); };
const D = deck(); await P.load(D, { file: 'b.aiff' }); for (let i = 0; i < 200 && !D.busy.hidden; i++) await nap(10);
console.log(JSON.stringify([n(D.pads)[0], !!D.wave, D.audio.duration, D.busy.hidden, D.cant, said]));""")
        self.assertEqual(got, ["A", True, 200, True, "", []])

    def test_a_song_that_isnt_there_stops_loading_and_says_so(self):
        got = self.run_js("""
base.fetch = async () => answer(404, {}); const D = deck(); await P.load(D, { file: 'b.aiff' }); await nap(30);
console.log(JSON.stringify([D.busy.hidden, said]));""")
        self.assertEqual(got, [True, ["! This song isn't on your Mac any more."]])

    def test_the_song_before_never_lands_on_the_next_one(self):
        got = self.run_js("""
let slow; base.fetch = async u => { if (/padcues.*a\\.aiff/.test(u)) { await new Promise(go => { slow = go; }); return answer(200, { pads: pads(c(1, 'OfA')), mem: [] }); }
  return answer(200, u.startsWith('/api') ? { pads: pads(c(2, 'OfB')), mem: [] } : { w: 1 }); };
const D = deck(); const a = P.load(D, { file: 'a.aiff' }); await nap(5); await P.load(D, { file: 'b.aiff' }); slow(); await a; await nap(5);
console.log(JSON.stringify([D.song.file, n(D.pads)[0]]));""")
        self.assertEqual(got, ["b.aiff", "OfB"])

    # what you did, on an app that loses answers: the server here takes a save's id once, as app.py does
    APP = r"""
const db = { pads: pads(c(1, 'A')), mem: [], v: 1, ids: [] }, posts = []; let mode = [];
base.fetch = async (u, o) => { if (!o || !o.method) return u.startsWith('/api/dj/padcues') ? answer(200, JSON.parse(JSON.stringify(db))) : answer(200, { w: 1 });
  const b = JSON.parse(o.body), m = mode.shift(); posts.push(b.id);
  if (m === 'down') throw new Error('no answer'); if (m === 'no') return answer(400, { error: 'No.' });
  if (!db.ids.includes(b.id)) { db.ids.push(b.id); db.v++; b.pads.forEach((p, i) => { if (JSON.stringify(p) !== JSON.stringify(b.base[i])) db.pads[i] = p; }); }
  if (m === 'lost') throw new Error('no answer');
  return answer(200, { v: db.v, merged: { pads: db.pads, mem: db.mem } }); };
const A = { file: 'a.aiff', title: 'Song A' }, B = { file: 'b.aiff', title: 'Song B' };
const settle = async () => { for (let i = 0; i < 300; i++) { await nap(5); if (!P.pending('a.aiff').length) break; } await nap(20); };
"""

    def test_a_save_whose_answer_got_lost_goes_in_once_and_nothing_is_said(self):
        got = self.run_js(self.APP + """
const D = deck(); await P.load(D, A); mode = ['lost', 'down'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); const kept = P.keptEdits().length; await settle();
console.log(JSON.stringify([kept, new Set(posts).size, posts.length, db.v, n(db.pads), P.keptEdits().length, !!D.stale, said.filter(x => x[0] === '!')]));""")
        self.assertEqual(got, [1, 1, 3, 2, ["A", "Mine", None, None], 0, False, []])

    def test_the_other_places_pads_come_onto_the_page_with_no_message(self):
        got = self.run_js(self.APP + """
const D = deck(); await P.load(D, A); db.pads[0] = c(9, 'Theirs'); db.v++;
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await settle();
console.log(JSON.stringify([n(D.pads), n(db.pads), said.filter(x => x[0] === '!')]));""")
        self.assertEqual(got, [["Theirs", "Mine", None, None]] * 2 + [[]])

    def test_after_a_crash_what_was_kept_goes_in_by_itself(self):
        got = self.run_js(self.APP + """
let D = deck(); await P.load(D, A); mode = Array(99).fill('down');
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(30); const before = n(db.pads);
decks.length = 0; const kept = { ...store }; const Q = page(%s);  // (the page opened again: nothing but what the browser kept)
D = deck(); mode = []; await Q.load(D, B); await nap(60);
console.log(JSON.stringify([before, Object.keys(kept).length, n(db.pads), Q.keptEdits().length]));""" % json.dumps(self.js))
        self.assertEqual(got, [["A", None, None, None], 1, ["A", "Mine", None, None], 0])

    def test_put_them_back_ends_with_the_song_on_the_deck_and_your_cues_on_it(self):
        """A save turned down while the next song is on: one message, and its button brings the song back with yours."""
        got = self.run_js(self.APP + """
let button; base.mk = (t, o, ...k) => ({ t, ...o, k });
base.$ = id => id === 'ceSaid' ? { append: (x, b) => { button = b; } } : null;
const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await P.load(D, B); await settle();
const told = said.filter(x => x[0] === '!'), kept = P.keptEdits().length;
await button.onclick(); await nap(20); await settle(); const at = [D.song.file, n(D.pads), D.ready, D.busy.hidden];
console.log(JSON.stringify([told, kept, at, n(db.pads), said.includes('✓ Your changes are back.'), said[said.length - 1], P.keptEdits().length]));""")
        self.assertEqual(got[0], ["! Your changes to Song A weren't saved."])
        self.assertEqual(got[1:3], [1, ["a.aiff", ["A", "Mine", None, None], True, True]])
        self.assertEqual(got[3], ["A", "Mine", None, None])
        self.assertEqual((got[4], got[5][:7], got[6]), (True, "✓ Saved", 0))

    def test_a_usb_save_turned_down_says_why_and_isnt_sent_over_and_over(self):
        got = self.run_js(self.APP + """
const D = deck(), U = { file: 'usb:1', title: 'Song U' }; await P.load(D, U); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(60); await P.resend(); await P.resend();
console.log(JSON.stringify([said.filter(x => x[0] === '!'), posts.length, P.keptEdits().length]));""")
        self.assertEqual(got, [["! No. Your changes to Song U weren't saved."], 1, 1])

    def test_an_earlier_save_always_goes_in_before_a_later_one(self):
        """Pads A and B set while the app is away, then another song: the moment it's back, A's save goes first."""
        got = self.run_js(self.APP + """
let up = false; const land = [], f0 = base.fetch;
base.fetch = async (u, o) => { if (!o || !o.method) return f0(u, o); const b = JSON.parse(o.body);
  if (!up && b.file === 'a.aiff' && b.pads[1]) up = true; if (!up) throw new Error('no answer');  // (back just then)
  land.push([b.file, n(b.pads)]); return answer(200, { v: (b.v || 0) + 1 }); };
const D = deck(); await P.load(D, A); setTimeout(() => { up = true; }, 400);
P.change(D, () => { D.pads[0] = c(3, 'My A'); }); await nap(2); P.change(D, () => { D.pads[1] = c(2, 'My B'); });
await P.load(D, B); P.change(D, () => { D.pads[2] = c(5, 'On B'); });
for (let i = 0; i < 400 && land.length < 3; i++) { await nap(5); if (i %% 20 === 19) await P.resend(); } await nap(30);
console.log(JSON.stringify([land.filter(x => x[0] === 'a.aiff').map(x => x[1]), land.length, P.keptEdits().length]));""".replace("%%", "%"))
        self.assertEqual(got, [[["My A", None, None, None], ["My A", "My B", None, None]], 3, 0])

    def test_a_save_kept_from_before_goes_in_before_a_new_one(self):
        got = self.run_js(self.APP + """
let D = deck(); await P.load(D, A); mode = Array(99).fill('down');
P.change(D, () => { D.pads[1] = c(2, 'First'); }); await nap(30); const first = P.keptEdits()[0].id;
decks.length = 0; const Q = page(%s); D = deck(); await Q.load(D, A); posts.length = 0; mode = [];
Q.change(D, () => { D.pads[2] = c(3, 'Then'); }); for (let i = 0; i < 300 && Q.keptEdits().length; i++) await nap(5); await nap(20);
console.log(JSON.stringify([posts[0] === first, n(db.pads), Q.keptEdits().length]));""" % json.dumps(self.js))
        self.assertEqual(got, [True, ["A", "First", "Then", None], 0])

    def test_each_pad_says_when_it_was_changed(self):
        got = self.run_js(self.APP + """
const D = deck(), sent = []; await P.load(D, A); const f0 = base.fetch;
base.fetch = async (u, o) => { if (o && o.method) sent.push(JSON.parse(o.body)); return f0(u, o); };
mode = Array(3).fill('down'); P.change(D, () => { D.pads[1] = c(2, 'B'); }); await nap(15);
P.change(D, () => { D.pads[2] = c(3, 'C'); }); await settle(); const b = sent[sent.length - 1];
console.log(JSON.stringify([Object.keys(b.ats).sort(), b.ats['hot:B'] < b.ats['hot:C'], b.ats['hot:C'] === b.at]));""")
        self.assertEqual(got, [["hot:B", "hot:C"], True, True])

    def test_each_memory_cue_says_when_it_was_changed(self):
        got = self.run_js(self.APP + """
const D = deck(), sent = []; db.mem = [c(4, 'One')]; await P.load(D, A); const f0 = base.fetch;
base.fetch = async (u, o) => { if (o && o.method) sent.push(JSON.parse(o.body)); return f0(u, o); };
mode = Array(3).fill('down'); P.change(D, () => { D.mem = []; }); await nap(15);
P.change(D, () => { D.mem = [c(6, 'New')]; }); await settle(); const b = sent[sent.length - 1];
console.log(JSON.stringify([Object.keys(b.ats).sort(), b.ats['mem:4000'] < b.ats['mem:6000'], b.ats['mem:6000'] === b.at]));""")
        self.assertEqual(got, [["mem:4000", "mem:6000"], True, True])

    def test_put_them_back_asks_by_name_what_changed_on_both_sides(self):
        """A and a memory cue changed here and elsewhere, B only here, C only there: only A and that one are asked."""
        for answer, a in (("true", "My A"), ("'other'", "Their A")):
            with self.subTest(answer=answer):
                got = self.run_js(self.APP + self.BUTTONS + """
const asked = []; base.ask = async x => { asked.push(x.title); return %s; }; base.clock = s => '0:0' + s; db.mem = [c(5, 'M')];
const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[0] = c(1, 'My A'); D.pads[1] = c(2, 'My B'); D.mem = [c(5, 'My M')]; }); await nap(30);
db.pads[0] = c(1, 'Their A'); db.pads[2] = c(3, 'Their C'); db.mem = [c(5, 'Their M')];
const f0 = base.fetch; base.fetch = async (u, o) => { if (o && o.method) db.mem = JSON.parse(o.body).mem; return f0(u, o); };
await press('Put them back'); await nap(20); await settle();
console.log(JSON.stringify([asked, n(db.pads), n(D.pads), D.mem.map(x => x.name), P.keptEdits().length]));""" % answer)
                want = [a, "My B", "Their C", None]
                self.assertEqual(got, [["Which pad A and memory cue at 0:05 for Song A?"], want, want,
                                       ["My M" if a == "My A" else "Their M"], 0])

    def test_put_them_back_asks_before_an_older_grid_goes_over_a_newer_one(self):
        for answer, want in (("true", 100), ("'other'", 128), ("false", 128)):
            with self.subTest(answer=answer):
                got = self.run_js(self.BUTTONS + """
const asked = [], sent = []; base.ask = async x => { asked.push(x.title); return %s; };
let grid = { bpm: 120, t0: 0, b0: 1 }, no = true;
base.fetch = async (u, o) => { if (o && o.method) { const b = JSON.parse(o.body); if (no) return answer(500, { error: 'No.' });
    grid = { bpm: b.bpm, t0: b.t0, b0: b.b0 }; return answer(200, { v: 9 }); }
  return answer(200, u.startsWith('/wave') ? { w: 1 } : { pads: pads(c(1, 'A')), mem: [], v: 1, gv: 1, grid: { ...grid } }); };
const D = deck(); await P.load(D, { file: 'a.aiff', title: 'Song A' });
P.setGrid(D, { bpm: 100, t0: 0, b0: 1 }); await P.sendGrid(D); for (let i = 0; i < 400 && !D.gridStale; i++) await nap(5);
grid = { bpm: 128, t0: 0, b0: 1 }; no = false; await press('Put them back'); await nap(20); await P.sendGrid(D); await nap(20);
console.log(JSON.stringify([asked, grid.bpm, D.grid.bpm, P.keptEdits().length]));""" % answer, self.with_grid)
                self.assertEqual(got, [["Which beat grid for Song A?"], want, 100 if answer == "false" else want,
                                       int(answer == "false")])

    def test_a_grid_set_elsewhere_meanwhile_is_never_written_over_by_a_plain_save(self):
        got = self.run_js("""
let grid = { bpm: 120, t0: 0, b0: 1 }, v = 1; base.fetch = async (u, o) => { if (o && o.method) { const b = JSON.parse(o.body);
    if (b.v !== v) return answer(409, { stale: true, v }); v++; grid = { bpm: b.bpm, t0: b.t0, b0: b.b0 }; return answer(200, { v }); }
  return answer(200, u.startsWith('/wave') ? { w: 1 } : { pads: pads(c(1, 'A')), mem: [], v: 1, gv: v, grid: { ...grid } }); };
const D = deck(); await P.load(D, { file: 'a.aiff', title: 'Song A' });
grid = { bpm: 128, t0: 0, b0: 1 }; v++; P.setGrid(D, { bpm: 100, t0: 0, b0: 1 }); await P.sendGrid(D); await nap(20);
console.log(JSON.stringify([grid.bpm, !!D.gridStale]));""", self.with_grid)
        self.assertEqual(got, [128, True])

    def test_a_change_that_gave_way_to_a_later_one_is_one_undo_away(self):
        """The app kept a later change to pad A: said, and yours is the next Undo; on another song by then: when it's back."""
        got = self.run_js(self.APP + """
const f0 = base.fetch; let theirs = true; base.fetch = async (u, o) => { if (theirs && o && o.method) { const b = JSON.parse(o.body);
  db.pads = [c(1, 'Their A'), b.pads[1], ...b.pads.slice(2)]; db.v++; return answer(200, { v: db.v, merged: { pads: db.pads, mem: [] } }); } return f0(u, o); };
const D = deck(); await P.load(D, A); P.change(D, () => { D.pads[0] = c(1, 'My A'); D.pads[1] = c(2, 'My B'); }); await settle();
const here = [n(D.pads), n(D.undo[D.undo.length - 1].pads), said[said.length - 1], P.keptEdits().length];
P.change(D, () => { D.pads[0] = c(1, 'My A2'); }); const l = P.load(D, B); await l; await settle(); const kept = P.keptEdits().map(e => e.kind);
D.undo = []; await P.load(D, A); await nap(20);
console.log(JSON.stringify([here, kept, n(D.pads), n((D.undo[D.undo.length - 1] || { pads: [] }).pads), P.keptEdits().length]));""")
        self.assertEqual(got[0], [["Their A", "My B", None, None], ["My A", "My B", None, None],
                                  "! Pad A changed later somewhere else. ↶ puts yours back.", 0])
        self.assertEqual(got[1:], [["undo"], ["Their A", "My B", None, None], ["My A2", "My B", None, None], 0])

    def test_leaving_a_song_whose_save_was_refused_says_that(self):
        got = self.run_js(self.APP + self.BUTTONS + """
const asked = []; base.ask = async x => { asked.push(x.text); return false; }; const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(30); await P.leave(D); D.stale.no = false; await P.leave(D);
console.log(JSON.stringify(asked));""")
        self.assertEqual(got, ["They weren't saved.", "It changed on another screen."])

    BUTTONS = """
let shown = []; const press = t => shown.find(b => b.textContent === t).onclick();
base.mk = (t, o) => o; base.$ = id => id === 'ceSaid' ? { append: (...x) => { shown = x.filter(b => b.onclick); } } : null;
"""

    # A song with a grid (120 BPM: a beat each half second), and the app as it takes a save: a cue sent without its ms
    # goes on the nearest beat only when the save says Quantize. 'no' / 'old': turned down / made on an older copy.
    BEAT = r"""
const GRID = { bpm: 120, t0: 0, b0: 1 }, move = (x, s) => { const m = { ...x, s }; delete m.ms; return m; }, sent = [];
const put = (x, q) => { if (!x || x.ms != null) return x; const s = q ? Math.round(x.s * 2) / 2 : x.s; return { ...x, s, ms: Math.round(s * 1000) }; };
const f1 = base.fetch; base.fetch = async (u, o) => { if (!o || !o.method) return f1(u, o);
  const b = JSON.parse(o.body), same = (x, y) => JSON.stringify(x) === JSON.stringify(y); sent.push(b.quantize);
  if (mode[0] === 'old') { mode.shift(); return answer(409, { error: 'Changed on another screen.' }); }
  if (mode[0] === 'later') { mode.shift(); return answer(200, { v: ++db.v, merged: JSON.parse(JSON.stringify({ pads: db.pads, mem: db.mem })) }); }
  if (!mode.length) db.mem = b.mem.map(x => put(x, b.quantize));
  return f1(u, { ...o, body: JSON.stringify({ ...b, pads: b.pads.map((x, i) => same(x, b.base[i]) ? x : put(x, b.quantize)) }) }); };
db.grid = GRID; const open = async s => { const D = deck(); await P.load(D, s); return D; };
"""

    def test_a_move_under_half_a_beat_with_quantize_off_comes_back(self):
        """Pad A or a memory cue from 1.0 to 1.2 s, Quantize off when it was moved, whatever the button says since: turned
        down, or another pad changed elsewhere meanwhile: your move is what's there after the button, and in the app."""
        for why, button in (("no", "Put them back"), ("old", "Reload")):
            for later in ("false", "true"):
                with self.subTest(why=why, quantize_after=later):
                    got = self.run_js(self.APP + self.BUTTONS + self.BEAT + """
const asked = []; base.ask = async x => { asked.push(x.title); return true; }; db.mem = [c(1, 'M')];
const D = await open(A); mode = ['%s'];
P.change(D, () => { D.pads[0] = move(D.pads[0], 1.2); D.mem = [move(D.mem[0], 1.2)]; }); await nap(30);
db.pads[1] = c(3, 'Their B'); db.v++; base.quant = %s; await press('%s'); await nap(20); await settle();
console.log(JSON.stringify([asked, db.pads[0].ms, db.mem.map(x => x.ms), D.pads[0].s, D.mem.map(x => x.s), n(db.pads), sent]));"""
                                      % (why, later, button))
                    self.assertEqual(got, [[], 1200, [1200], 1.2, [1.2], ["A", "Their B", None, None], [False, False]])

    def test_a_move_kept_since_before_a_refresh_goes_by_its_own_quantize(self):
        """Turned down, the page opened again (Quantize is on then): the kept save still says it was off."""
        got = self.run_js(self.APP + self.BUTTONS + self.BEAT + """
let D = await open(A); mode = ['no']; P.change(D, () => { D.pads[0] = move(D.pads[0], 1.2); }); await nap(30);
decks.length = 0; base.quant = true; D = await open(A); await P.resend(); await press('Put them back'); await nap(20); await settle();
console.log(JSON.stringify([db.pads[0].ms, D.pads[0].s, sent]));""")
        self.assertEqual(got, [1200, 1.2, [False, False]])

    def test_a_move_with_quantize_on_is_the_cue_on_its_beat(self):
        """The save got in but its answer was no: 1.2 s went on the beat, so what's there is yours and nothing is asked."""
        got = self.run_js(self.APP + self.BUTTONS + self.BEAT + """
const asked = []; base.ask = async x => { asked.push(x.title); return true; }; base.quant = true;
const D = await open(A); mode = ['old']; P.change(D, () => { D.pads[0] = move({ ...D.pads[0], name: 'Mine' }, 1.2); }); await nap(30);
db.pads[0] = c(1, 'Mine'); db.v++; base.quant = false; await press('Reload'); await nap(20); await settle();
console.log(JSON.stringify([asked, db.pads[0].ms, sent.length]));""")
        self.assertEqual(got, [[], 1000, 1])

    def test_a_small_move_that_gave_way_is_one_undo_away_and_undo_keeps_its_place(self):
        """Pad A and a memory cue moved 1.0 to 1.2 s with Quantize off, and the app kept what was there: said, and the
        Undo brings 1.2 s back, also with Quantize on by then. The same when the song was off the deck meanwhile."""
        for away in ("false", "true"):
            with self.subTest(away=away):
                got = self.run_js(self.APP + self.BEAT + """
db.mem = [c(1, 'M')]; const D = await open(A); mode = ['later'];
P.change(D, () => { D.pads[0] = move(D.pads[0], 1.2); D.mem = [move(D.mem[0], 1.2)]; });
if (%s) { await P.load(D, B); await settle(); base.quant = true; D.undo = []; await P.load(D, A); await nap(20); } else await settle();
const after = [D.pads[0].s, D.mem.map(x => x.s)]; base.quant = true; P.undo(D); await settle();
console.log(JSON.stringify([after, said.filter(x => x[0] === '!'), db.pads[0].ms, db.mem.map(x => x.ms), sent]));""" % away)
                self.assertEqual(got, [[1, [1]], ["! Pad A and memory cue at 0:01 changed later somewhere else. "
                                                  "↶ puts yours back."], 1200, [1200], [False, False]])

    def test_edits_waiting_together_go_on_a_beat_only_if_all_were_made_so(self):
        got = self.run_js(self.APP + self.BEAT + """
const D = await open(A); P.change(D, () => { D.pads[1] = c(2, 'B'); }); P.change(D, () => { D.pads[0] = move(D.pads[0], 1.2); });
base.quant = true; P.change(D, () => { D.pads[2] = c(3, 'C'); }); await settle();
console.log(JSON.stringify([db.pads[0].ms, n(db.pads), sent]));""")
        self.assertEqual(got, [1200, ["A", "B", "C", None], [False, False]])

    def test_a_moved_undo_button_never_undoes_the_step_of_a_change_that_gave_way(self):
        """Two saves queued: the first gives way (its Undo step goes on top) while the second's "Moved… Undo" is showing."""
        got = self.run_js(self.APP + self.BEAT + """
const D = await open(A); mode = ['later']; P.change(D, () => { D.pads[0] = move(D.pads[0], 1.2); });
P.change(D, () => { D.pads[1] = c(2, 'B'); }); D.did = { text: '✓ Moved.', rev: D.rev }; const was = D.undo.length; await settle();
console.log(JSON.stringify([D.undo.length - was, D.did.rev === D.rev, n(db.pads)]));""")
        self.assertEqual(got, [1, False, ["A", "B", None, None]])

    def test_put_them_back_never_goes_dead_when_another_song_is_loaded_meanwhile(self):
        got = self.run_js(self.APP + self.BUTTONS + """
base.ask = async () => true; const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(30);
const f0 = base.fetch; let slow = true; base.fetch = async (u, o) => { if (slow && /padcues.*a\\.aiff/.test(u) && !(o && o.method))
  throw new Error('no answer'); return f0(u, o); };
press('Put them back'); await nap(20); await P.load(D, B); slow = false; await nap(80);
const told = said[said.length - 1], on = D.song.file; await press('Put them back'); await nap(20); await settle();
console.log(JSON.stringify([told, on, D.song.file, n(D.pads), n(db.pads), P.keptEdits().length]));""")
        self.assertEqual(got, ["! Your changes to Song A weren't saved.", "b.aiff", "a.aiff",
                               *[["A", "Mine", None, None]] * 2, 0])

    def test_the_x_drops_what_was_turned_down_for_good(self):
        got = self.run_js(self.APP + self.BUTTONS + """
const D = deck(); await P.load(D, A); mode = ['no']; P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await nap(30);
const before = [P.keptEdits().length, n(D.pads)[1]]; press('×'); await nap(30); await P.resend();
console.log(JSON.stringify([before, P.keptEdits().length, !!D.stale, n(D.pads), D.ready, n(db.pads), said[said.length - 1]]));""")
        self.assertEqual(got, [[1, "Mine"], 0, False, ["A", None, None, None], True, ["A", None, None, None], ""])

    def test_a_save_that_always_gets_an_error_ends_with_its_button_not_for_ever(self):
        got = self.run_js(self.APP + self.BUTTONS + """
const f0 = base.fetch; let tries = 0, bad = true; base.fetch = async (u, o) => { if (bad && o && o.method) { tries++; return answer(500, { error: 'x' }); } return f0(u, o); };
const D = deck(); await P.load(D, A); P.change(D, () => { D.pads[1] = c(2, 'Mine'); });
for (let i = 0; i < 400 && !D.stale; i++) await nap(5); const at = tries; for (let i = 0; i < 9; i++) await P.resend();
bad = false; const told = said[said.length - 1]; await press('Put them back'); await nap(20); await settle();
console.log(JSON.stringify([at, tries, told, n(db.pads), P.keptEdits().length]));""")
        self.assertEqual(got, [5, 5, "! Your changes to Song A weren't saved.", ["A", "Mine", None, None], 0])

    def test_pads_moved_along_on_both_screens_ask_which(self):
        for answer, want in (("true", ["1", "3", None, None]), ("'other'", ["X", "1", "2", "3"])):
            with self.subTest(answer=answer):
                got = self.run_js(self.APP + self.BUTTONS + """
const asked = []; base.ask = async x => { asked.push([x.yes, x.other]); return %s; };
db.pads = pads(c(1, '1'), c(2, '2'), c(3, '3')); const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(3, '3'); D.pads[2] = null; }); await nap(30);
db.pads = pads(c(.5, 'X'), c(1, '1'), c(2, '2'), c(3, '3')); await press('Put them back'); await nap(20); await settle();
console.log(JSON.stringify([asked, n(db.pads), n(D.pads), P.keptEdits().length]));""" % answer)
                self.assertEqual(got, [[["Keep mine", "Keep theirs"]], want, want, 0])

    def test_cancel_on_which_pads_keeps_yours_and_its_button(self):
        got = self.run_js(self.APP + self.BUTTONS + """
base.ask = async () => false; db.pads = pads(c(1, '1'), c(2, '2'), c(3, '3')); const D = deck(); await P.load(D, A); mode = ['no'];
P.change(D, () => { D.pads[1] = c(3, '3'); D.pads[2] = null; }); await nap(30);
db.pads = pads(c(.5, 'X'), c(1, '1'), c(2, '2'), c(3, '3')); await press('Put them back'); await nap(30);
console.log(JSON.stringify([n(db.pads), n(D.pads), P.keptEdits().length, shown.map(b => b.textContent)]));""")
        self.assertEqual(got, [["X", "1", "2", "3"], ["1", "3", None, None], 1, ["Put them back", "×"]])

    def test_a_browser_that_keeps_nothing_still_saves(self):
        got = self.run_js(self.APP + """
base.localStorage = new Proxy({}, { get() { throw new Error('blocked'); }, ownKeys() { throw new Error('blocked'); } });
const D = deck(); await P.load(D, A); P.change(D, () => { D.pads[1] = c(2, 'Mine'); }); await settle();
console.log(JSON.stringify(n(db.pads)));""")
        self.assertEqual(got, ["A", "Mine", None, None])

    def test_a_slow_page_answer_never_holds_the_next_song(self):
        """The cause on Dec 26: /api/dj took 22 seconds and was asked for every 4, so its waiting answers and the save's
        held all six of the browser's connections, and the next song's sound, waveform and cues weren't even asked for."""
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("async function load(first) {")
        poll = html[html.rindex("\n\n", 0, i):html.index("\n}\n", i) + 3]
        code = """
const document = { hidden: false }; let saving = 0, raw = '', S = {}; const draw = () => {}, unskel = () => {};
let free = 6; const line = [], began = {}; const next = () => { while (free && line.length) { free--; line.shift()(); } };
globalThis.fetch = u => new Promise(res => { line.push(() => { began[u] = Date.now(); setTimeout(() => { free++; next();
  res({ ok: true, text: async () => '{}' }); }, u === '/api/dj' || u === 'save' ? 660 : 1); }); next(); });  // (22 s, thirty times faster)
%s
const poll = setInterval(load, 120); setTimeout(fetch, 1000, 'save');
setTimeout(() => { clearInterval(poll); const t0 = Date.now(); for (const u of ['/play', '/wave', '/padcues']) fetch(u);
  setTimeout(() => { console.log(JSON.stringify(Object.keys(began).filter(u => /^.(play|wave|pad)/.test(u) && began[u] - t0 < 50))); process.exit(0); }, 60); }, 1290);
""" % poll
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, '["/play","/wave","/padcues"]'), r.stderr[-600:])


@unittest.skipUnless(NODE, "no node")
class PhoneOpens(unittest.TestCase):
    """m.html: a song kept on the phone opens from there when the Mac takes long; what's newer comes onto it after."""
    STUBS = """
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v)), wait0 = setTimeout, nap = ms => new Promise(go => wait0(go, ms));
globalThis.setTimeout = (f, ms, ...a) => wait0(f, ms / 25, ...a);  // (the page's own waits, 25 times as fast)
const kept = {}, said = [], els = {}, get = async (s, k) => clone(kept[k]) || null, savePack = async p => { kept[p.f] = clone(p); };
const put = async (s, v) => { kept[v.f] = clone(v); }, kv = async (k, d) => d, online = () => {}, toast = x => said.push(x);
const $ = id => els[id] = els[id] || {textContent: '', classList: {toggle() {}}, open: false, close() {}};
const document = {body: {classList: {add() {}, remove() {}, contains: () => false}}}, history = {replaceState() {}}, A = {src: '', pause() {}};
const editsFor = async () => [], bandWave = w => w, no = () => {}, notes = no, draw = no, drawPads = no, loopShow = no, gridFlush = no, drawGridRow = no, drawMixes = no;
const soundUp = () => true, undoKey = () => 'u', AUDIO = 'a', aacUrl = f => f, enc = encodeURIComponent, API = '', PACK_WAIT = 1, URL = {createObjectURL: no, revokeObjectURL: no};
const caches = {open: async () => ({match: async () => null})}, cues = name => ({pads: [{ms: 1, name}], mem: []});
let isOn = true, cur = null, view = [{f: 'a', t: 'A'}], url = null, asked = 0, to = -1, idx = -1, acct = 'me', gridT = 0, ms = 0;
const api = async () => { await nap(ms); return {f: 'a', wave: [1], cues: cues('new')}; };
"""

    def opens(self, js):
        html = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()
        def grab(start):
            i = html.index(start)
            return html[i:html.index("\n}\n", i) + 3]
        code = self.STUBS + grab("let opening = 0;") + grab("async function newer(") + grab("async function takePacks(")
        r = subprocess.run([NODE, "-e", code + "(async () => {" + js + "})().catch(e => { console.error(e); process.exit(1); });"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_pad_nobody_can_date_asks_which_with_two_buttons(self):
        html = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()
        i, j = html.index("async function notes("), html.index("let toastTimer = 0;")
        r = subprocess.run([NODE, "-e", """
let ns = [{id: 'p', key: 'hot:A', f: 'a', ask: true, t: 'X'}, {id: 'p', key: 'hot:B', f: 'a', mine: false, t: 'X'}];
const els = {}, $ = k => els[k] = els[k] || {}, esc = x => x, HOME = 'your Mac', USBLINE = '', taken = {}, asked = [];
const kv = async (k, d) => k === 'notices' ? ns : d, put = async (s, v) => { ns = v; }, takePacks = async () => {}, toast = () => {};
const api = async (p, b) => { asked.push([p, b.key]); return {packs: {}}; };
""" + html[i:j] + """
(async () => { await notes(); const shown = els['#notes'].innerHTML.split('</div>').slice(0, 2).map(x => [x.replace(/<button.*/s, '')
  .replace(/<[^>]*>/g, '').trim(), [...x.matchAll(/>([^<>]+)<\\/button>/g)].map(m => m[1])]);
  const tap = d => els['#notes'].onclick({target: {closest: () => ({dataset: d})}}), two = ns;
  await tap({swap: '0'}); const mine = [asked.length, ns.length]; ns = two.length > 1 ? [...two] : [{id: 'p', key: 'hot:A', ask: true, t: 'X'}];
  await tap({x: '0'}); console.log(JSON.stringify([shown, mine, asked])); })();"""], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        self.assertEqual(json.loads(r.stdout), [
            [["Pad A on \u201cX\u201d changed on the Mac too.", ["Keep mine", "Keep theirs"]],
             ["Pad B on \u201cX\u201d changed on the Mac too: kept the Mac's (newer).", ["Swap", "\u2715"]]],
            [1, 1], [["/m/api/swap", "hot:A"]]])

    def test_changes_waiting_together_each_keep_their_own_time(self):
        """Pad A and a memory cue changed at 100, pad B and another memory cue at 200, all still unsent: one entry, four times."""
        html = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()
        i = html.index("function slotTimes(")
        r = subprocess.run([NODE, "-e", html[i:html.index("\n}\n", i) + 3] + """
const c = (s, name) => ({s, name}), base = {pads: [c(1, 'A'), c(2, 'B')], mem: [c(5, 'M'), c(9, 'N')]};
const last = {t: 100, base, pads: [c(3, 'A'), c(2, 'B')], mem: [c(9, 'N')]};
const now = {pads: [c(3, 'A'), c(4, 'B')], mem: [c(9, 'N'), c(12, 'O')]}, one = slotTimes(last, now, 200);
console.log(JSON.stringify([one, slotTimes({t: 200, ats: one, ...now}, {...now, pads: [null, c(4, 'B')]}, 300)]));"""],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        one = {"hot:A": 100, "mem:5000": 100, "hot:B": 200, "mem:12000": 200}
        self.assertEqual(json.loads(r.stdout), [one, {**one, "hot:A": 300}])

    def test_a_kept_song_opens_before_a_slow_mac_answers_and_takes_the_newer_cues_after(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 400; const t = Date.now(); await openSong(0);
    const first = [Date.now() - t < 350, cur.pads[0].name, said[0]]; await nap(500);
    console.log(JSON.stringify([...first, cur.pads[0].name, kept.a.cues.pads[0].name]));""")
        self.assertEqual(got, [True, "old", "Loading\u2026", "new", "new"])

    def test_a_late_answer_never_goes_over_cues_changed_on_the_phone_meanwhile(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 400; await openSong(0);
    kept.a.cues = cues('mine'); cur.pads = cues('mine').pads; await nap(500);
    console.log(JSON.stringify([cur.pads[0].name, kept.a.cues.pads[0].name]));""")
        self.assertEqual(got, ["mine", "mine"])

    def test_a_quick_answer_opens_as_before(self):
        got = self.opens("""kept.a = {f: 'a', wave: [1], cues: cues('old')}; ms = 5; await openSong(0);
    console.log(JSON.stringify([cur.pads[0].name, said]));""")
        self.assertEqual(got, ["new", []])



if __name__ == "__main__":
    unittest.main()
