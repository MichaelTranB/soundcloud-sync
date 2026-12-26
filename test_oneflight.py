"""Checks for one Crate at a time on one Mac (oneflight.py): a press made twice (two tabs, a double click) runs once
and both get its answer; presses of one kind take turns; an edit made on an older copy (another tab, the phone) is
turned away, never written over the newer one; usb.sh's copy lock.

    python3 -m unittest test_oneflight

Temp folders only."""
import io, json, os, shutil, subprocess, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))

import app, cueedit, gridedit, oneflight, tags


class Versions(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def test_bump_fresh_stale(self):
        self.assertEqual(oneflight.version(self.dir, "lists"), 0)
        self.assertTrue(oneflight.fresh(self.dir, "lists", None))  # (an old page that sends none: as before)
        self.assertTrue(oneflight.fresh(self.dir, "lists", 0))
        self.assertEqual(oneflight.bump(self.dir, "lists"), 1)
        self.assertEqual(oneflight.bump(self.dir, "lists"), 2)
        self.assertFalse(oneflight.fresh(self.dir, "lists", 1))
        self.assertFalse(oneflight.fresh(self.dir, "lists", "x"))
        self.assertTrue(oneflight.fresh(self.dir, "lists", 2))
        self.assertEqual(oneflight.stale(self.dir, "lists"), {"error": "Changed on another screen.", "stale": True, "v": 2})
        self.assertEqual(oneflight.version(self.dir, "cue:a.mp3"), 0)

    def test_edits_is_reentrant(self):
        with oneflight.edits(self.dir):
            with oneflight.edits(self.dir):
                oneflight.bump(self.dir, "k")
        self.assertEqual(oneflight.version(self.dir, "k"), 1)

    def test_cue_and_grid_edits_bump_their_song(self):
        cueedit.queue(self.dir, "a.mp3", {"A": None}, {"A": {"ms": 1000}})
        self.assertEqual(oneflight.version(self.dir, "cue:a.mp3"), 1)
        gridedit.put(self.dir, "a.mp3", 128, 50.0)
        self.assertEqual(oneflight.version(self.dir, "grid:a.mp3"), 1)
        gridedit.put(self.dir, "a.mp3", 130, 50.0)
        gridedit.undo(self.dir, "a.mp3")
        self.assertEqual(oneflight.version(self.dir, "grid:a.mp3"), 3)
        self.assertEqual(oneflight.version(self.dir, "grid:b.mp3"), 0)


class Presses(unittest.TestCase):
    def press(self, path, body, out, run, origin="http://localhost:4780"):
        raw = json.dumps(body).encode()
        h = mock.Mock(spec=["path", "headers", "rfile", "send"])
        h.path, h.headers, h.rfile = path, {"Content-Length": str(len(raw)), "Origin": origin, "Host": "localhost:4780"}, io.BytesIO(raw)
        h.send = lambda code, reply, *more: out.append((code, reply))
        oneflight.post(h, lambda: run(h))

    def test_the_same_press_twice_runs_once(self):
        ran, out, go = [], [], threading.Event()

        def run(h):
            ran.append(json.loads(h.rfile.read()))
            go.wait(5)
            return h.send(200, {"copying": True})
        a = threading.Thread(target=self.press, args=("/api/copy", {"usb": "X"}, out, run))
        a.start()
        time.sleep(0.2)
        b = threading.Thread(target=self.press, args=("/api/copy", {"usb": "X"}, out, run))
        b.start()
        time.sleep(0.2)
        go.set()
        a.join(5), b.join(5)
        self.assertEqual(ran, [{"usb": "X"}])
        self.assertEqual(out, [(200, {"copying": True})] * 2)

    def test_another_site_never_joins(self):
        ran, out, go = [], [], threading.Event()

        def run(h):
            ran.append(1)
            go.wait(5)
            return h.send(200, {})
        a = threading.Thread(target=self.press, args=("/api/copy", {}, out, run))
        a.start()
        time.sleep(0.2)
        b = threading.Thread(target=self.press, args=("/api/copy", {}, out, run, "https://evil.example"))
        b.start()
        time.sleep(0.2)
        go.set()
        a.join(5), b.join(5)
        self.assertEqual(len(ran), 2)

    def test_copy_now_and_send_to_decks_take_turns(self):
        inside, most, out = [0], [0], []

        def run(h):
            inside[0] += 1
            most[0] = max(most[0], inside[0])
            time.sleep(0.15)
            inside[0] -= 1
            return h.send(200, {})
        ts = [threading.Thread(target=self.press, args=(p, {"n": i}, out, run))
              for i, p in enumerate(("/api/copy", "/api/dj/run", "/api/copy"))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(5)
        self.assertEqual((most[0], len(out)), (1, 3))

    def test_not_presses_go_straight_through(self):
        for p in ("/api/alive", "/api/file-convert", "/api/cloud/call", "/m/api/sync"):
            self.assertFalse(oneflight.pressed(p), p)
        for p in ("/api/copy", "/api/eject", "/api/dj/padcues", "/api/dj/redo", "/api/my-playlists", "/m/api/my-playlists"):
            self.assertTrue(oneflight.pressed(p), p)


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for p in (mock.patch.object(app, "DIR", self.tmp), mock.patch.object(app, "OUT", self.tmp),
                  mock.patch.object(app.dj, "library", return_value=[]), mock.patch.object(app, "dj_change")):
            p.start()
            self.addCleanup(p.stop)

    def post(self, path, body):
        raw = json.dumps(body).encode()
        h = app.Handler.__new__(app.Handler)
        h.path = path
        h.headers = {"Host": f"localhost:{app.PORT}", "Origin": f"http://localhost:{app.PORT}", "Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        got = {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_POST()
        return got

    def test_a_rename_made_on_older_lists_is_turned_away(self):
        made = self.post("/api/my-playlists", {"op": "create", "name": "Warm up"})
        self.assertEqual(made["code"], 200)
        v, id = made["reply"]["v"], made["reply"]["made"]
        self.assertEqual(self.post("/api/my-playlists", {"op": "rename", "id": id, "name": "Peak", "v": v})["code"], 200)
        old = self.post("/api/my-playlists", {"op": "rename", "id": id, "name": "Old tab", "v": v})
        self.assertEqual((old["code"], old["reply"]["error"], old["reply"]["stale"]), (409, "Changed on another screen.", True))
        self.assertEqual([p["name"] for p in app.myplaylists.view(self.tmp)], ["Peak"])
        # an old page that sends no version: as before
        self.assertEqual(self.post("/api/my-playlists", {"op": "rename", "id": id, "name": "Any"})["code"], 200)

    def rules(self, id):
        return app.myplaylists.find(app.myplaylists.load(self.tmp), id)["rules"]["rules"]

    def test_rules_saved_on_older_lists_are_turned_away(self):
        # two tabs with one Smartlist's editor open: the older one's Save never wipes the newer one's BPM rule
        not_house = {"rules": [{"f": "genre", "is": ["House"], "not": True}]}
        made = self.post("/api/my-playlists", {"op": "smart", "name": "Not house", "rules": not_house})
        self.assertEqual(made["code"], 200)
        v, id = made["reply"]["v"], made["reply"]["made"]
        bpm = {"rules": not_house["rules"] + [{"f": "bpm", "min": 120, "max": 128}]}
        self.assertEqual(self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": bpm, "v": v})["code"], 200)
        old = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": not_house, "v": v})
        self.assertEqual((old["code"], old["reply"]["stale"]), (409, True))
        self.assertEqual([r["f"] for r in self.rules(id)], ["genre", "bpm"])

    def test_rules_from_before_a_genre_rename_or_a_tag_delete_are_turned_away(self):
        # "is not House" open while House became Deep House: its Save would pick every song (and a tag deleted
        # from the rules, put back)
        not_house = {"rules": [{"f": "genre", "is": ["House"], "not": True}]}
        made = self.post("/api/my-playlists", {"op": "smart", "name": "Not house", "rules": not_house})
        v, id = made["reply"]["v"], made["reply"]["made"]
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"}))
        old = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": not_house, "v": v})
        self.assertEqual((old["code"], old["reply"]["stale"]), (409, True))
        self.assertEqual(self.rules(id)[0]["is"], ["Deep House"])
        dark, _ = tags.tag_add(self.tmp, "mood", "Dark")
        deep, _ = tags.tag_add(self.tmp, "mood", "Deep")
        both = {"rules": [{"f": "tag", "is": [dark, deep], "not": True}]}
        v = oneflight.version(self.tmp, "lists")
        saved = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": both, "v": v})
        self.assertEqual(saved["code"], 200)
        v = saved["reply"]["v"]
        got, err = app.tags_do({"op": "tag-delete", "id": deep})
        self.assertIsNone(err)
        self.assertEqual(self.rules(id)[0]["is"], [dark])
        old = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": both, "v": v})
        self.assertEqual((old["code"], old["reply"]["stale"]), (409, True))
        self.assertEqual(self.rules(id)[0]["is"], [dark])
        # a delete that was refused (the Smartlist goes by it) changes nothing, version included
        v = oneflight.version(self.tmp, "lists")
        self.assertIsNotNone(app.tags_do({"op": "tag-delete", "id": dark})[1])
        self.assertEqual(oneflight.version(self.tmp, "lists"), v)

    def test_a_genre_gone_since_the_editor_opened_is_never_saved(self):
        # an editor opened on a BPM-only Smartlist before House became Deep House (or Techno was merged, or Trance
        # taken off): its retried Save of "is not House" would pick every song, "is House" none
        bpm = [{"f": "bpm", "min": 120, "max": 128}]
        id = self.post("/api/my-playlists", {"op": "smart", "name": "Warm", "rules": {"rules": bpm}})["reply"]["made"]
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"}))
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "Techno", "to": "Deep House"}))  # (merged)
        self.assertIsNone(app.dj_post("/api/dj/list", {"remove": "Trance"}))
        for gone in ("House", "house", "Techno", "Trance"):
            for neg in (True, False):
                rules = {"rules": bpm + [{"f": "genre", "is": ["Deep House", gone], "not": neg}]}
                v = oneflight.version(self.tmp, "lists")  # (as the retry after a 409 sends it)
                old = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": rules, "v": v})
                self.assertEqual((old["code"], old["reply"]["error"]), (400, "That genre is gone."), gone)
                self.assertEqual(app.my_lists_do({"op": "preview", "rules": rules, "id": id}), (None, "That genre is gone."))
                self.assertEqual(app.my_lists_do({"op": "smart", "name": "New", "rules": rules}), (None, "That genre is gone."))
        self.assertEqual([r["f"] for r in self.rules(id)], ["bpm"])
        self.assertEqual([p["name"] for p in app.myplaylists.view(self.tmp)], ["Warm"])
        # on your list, or a song's own pick: saved
        g = app.genres.load(self.tmp)
        g["songs"]["a.mp3"] = ["Jersey Club"]
        app.genres.save(self.tmp, g)
        for name in ("Deep House", "deep house", "Jersey Club"):
            rules = {"rules": bpm + [{"f": "genre", "is": [name], "not": True}]}
            self.assertEqual(app.my_lists_do({"op": "preview", "rules": rules, "id": id}), ({"n": 0}, None))
            saved = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": rules, "v": oneflight.version(self.tmp, "lists")})
            self.assertEqual(saved["code"], 200, name)
        # one the Smartlist goes by already (a genres file edited by hand): its other rules can still be changed
        g["songs"] = {}
        app.genres.save(self.tmp, g)
        more = {"rules": [{"f": "bpm", "min": 100, "max": 140}, {"f": "genre", "is": ["Jersey Club"], "not": True}]}
        self.assertEqual(app.my_lists_do({"op": "preview", "rules": more, "id": id}), ({"n": 0}, None))
        self.assertEqual(app.my_lists_do({"op": "preview", "rules": more}), (None, "That genre is gone."))
        saved = self.post("/api/my-playlists", {"op": "rules", "id": id, "rules": more, "v": oneflight.version(self.tmp, "lists")})
        self.assertEqual(saved["code"], 200)
        self.assertEqual(self.rules(id)[0]["min"], 100)

    def test_a_genre_renamed_in_its_spelling_alone_is_the_same_genre(self):
        # Future Bass renamed Future-Bass: one genre to your list (genres.norm), so one to a rule too: the retried
        # Save of a stale "is not Future Bass" is kept and still leaves out every Future-Bass song
        bpm = [{"f": "bpm", "min": 120, "max": 128}]
        y = self.post("/api/my-playlists", {"op": "smart", "name": "Y", "rules": {"rules": bpm}})["reply"]["made"]
        x = self.post("/api/my-playlists", {"op": "smart", "name": "X", "rules": {"rules": bpm + [
            {"f": "genre", "is": ["future bass"], "not": False}]}})["reply"]["made"]
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "Future Bass", "to": "Future-Bass"}))
        stale = {"rules": bpm + [{"f": "genre", "is": ["Future Bass"], "not": True}]}
        got = self.post("/api/my-playlists", {"op": "rules", "id": y, "rules": stale, "v": oneflight.version(self.tmp, "lists")})
        self.assertEqual(got["code"], 200)
        song = {"key": "k", "rel": "a.mp3", "genres": ["Future-Bass"], "bpm": 124}
        ctx = app.myplaylists._smart_ctx(self.tmp, app.myplaylists.load(self.tmp), [song])
        self.assertFalse(app.myplaylists._rule_ok(self.rules(y)[1], song, ctx))  # ("is not": not this song)
        # a saved one goes by the new name, and still picks its songs
        self.assertEqual(self.rules(x)[1]["is"], ["Future-Bass"])
        self.assertTrue(app.myplaylists._rule_ok(self.rules(x)[1], song, ctx))
        self.assertIn("X", app.dj_post("/api/dj/list", {"remove": "future bass"}))  # (X goes by it)
        # the case alone: the same
        self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "Future-Bass", "to": "future-bass"}))
        self.assertEqual(self.rules(x)[1]["is"], ["future-bass"])
        song["genres"] = ["future-bass"]
        self.assertTrue(app.myplaylists._rule_ok(self.rules(x)[1], song, ctx))

    def test_two_genres_your_list_keeps_apart_are_two_to_a_rule(self):
        # Straße and STRASSE are two genres on your list (it goes by lower case, not casefold): a rule naming one
        # picks only its songs, and taking the other off is not refused for it (Dec 22: casefold made them one)
        g = app.genres.load(self.tmp)
        g["list"] = [*g["list"], "Straße", "STRASSE", "ΚΟΣΜΟΣ", "κοσμοσ"]
        app.genres.save(self.tmp, g)
        self.assertEqual(len({app.genres.norm(x) for x in ("Straße", "STRASSE")}), 2)
        rule = {"f": "genre", "is": ["Straße"], "not": False}
        made = self.post("/api/my-playlists", {"op": "smart", "name": "S", "rules": {"rules": [rule]}})
        self.assertEqual(made["code"], 200)
        songs = [{"key": k, "rel": f"{k}.mp3", "genres": [k]} for k in ("Straße", "STRASSE", "straße")]
        ctx = app.myplaylists._smart_ctx(self.tmp, app.myplaylists.load(self.tmp), songs)
        self.assertEqual([s["key"] for s in songs if app.myplaylists._rule_ok(rule, s, ctx)], ["Straße", "straße"])
        self.assertEqual(app.myplaylists.goes_by_genre(self.tmp, ["STRASSE"]), "")
        self.assertIn("S", app.myplaylists.goes_by_genre(self.tmp, ["STRASSE", "straße"]))
        # Greek: the final sigma is the same letter to lower case (ΚΟΣΜΟΣ is κοσμος), a misspelt σ at the end is not
        greek = {"f": "genre", "is": ["ΚΟΣΜΟΣ"], "not": False}
        songs = [{"key": k, "rel": f"{k}.mp3", "genres": [k]} for k in ("Κοσμος", "κοσμοσ")]
        self.assertEqual([s["key"] for s in songs if app.myplaylists._rule_ok(greek, s, ctx)], ["Κοσμος"])

    def test_a_rules_save_and_a_genre_list_change_go_one_at_a_time(self):
        # (between a genre change's check that no Smartlist goes by it and its save, no Smartlist is saved going by it)
        id = app.my_lists_do({"op": "smart", "name": "Warm", "rules": {"rules": [{"f": "bpm", "min": 120, "max": 128}]}})[0]["made"]
        held, save, smart_set = [], app.genres.save, app.myplaylists.smart_set
        with mock.patch.object(app.genres, "save", side_effect=lambda *a: (held.append(oneflight._depth[0]), save(*a))[1]), \
                mock.patch.object(app.myplaylists, "smart_set", side_effect=lambda *a: (held.append(oneflight._depth[0]), smart_set(*a))[1]):
            self.assertIsNone(app.dj_post("/api/dj/list", {"remove": "Trance"}))
            self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"}))
            self.assertIsNone(app.my_lists_do({"op": "rules", "id": id, "rules": {"rules": [{"f": "bpm", "min": 100, "max": 128}]}})[1])
        self.assertEqual(len(held), 3)
        self.assertTrue(all(held), held)

    def get(self, path):
        h = app.Handler.__new__(app.Handler)
        h.path = path
        h.headers = {"Host": f"localhost:{app.PORT}"}
        got = {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.do_GET()
        return got

    def test_the_version_is_read_before_the_lists(self):
        # a genre rename's new rules and its new version landing while the lists are read: the page gets the version
        # from before them (at worst a needless 409 and its retry), never the old rules with the new version
        view = app.my_lists_view

        def read_then_renamed():
            out = view()
            oneflight.bump(self.tmp, "lists")
            return out
        v = oneflight.version(self.tmp, "lists")
        with mock.patch.object(app, "my_lists_view", side_effect=read_then_renamed):
            got = self.get("/api/my-playlists")
            self.assertEqual((got["code"], got["reply"]["v"]), (200, v))
            made = self.post("/api/my-playlists", {"op": "create", "name": "Warm up"})
            self.assertEqual((made["code"], made["reply"]["v"]), (200, v + 2))  # (its own new version, not the next)
        self.assertEqual(oneflight.version(self.tmp, "lists"), v + 3)

    def test_a_cue_save_made_on_an_older_copy_is_turned_away(self):
        oneflight.bump(self.tmp, "cue:a.mp3")
        with mock.patch.object(app, "dj_post", return_value=None) as saved, mock.patch.object(app, "dj_state", return_value={}):
            old = self.post("/api/dj/padcues", {"file": "a.mp3", "pads": [], "v": 0})
            self.assertEqual((old["code"], old["reply"]["v"]), (409, 1))
            self.assertFalse(saved.called)
            ok = self.post("/api/dj/padcues", {"file": "a.mp3", "pads": [], "v": 1})
            self.assertEqual((ok["code"], ok["reply"]["v"]), (200, 1))
            self.assertTrue(saved.called)
            self.assertEqual(self.post("/api/dj/grid", {"file": "a.mp3", "bpm": 128, "t0": 0, "b0": 0, "v": 3})["code"], 409)

    def test_two_screens_changing_different_cues_both_keep_theirs(self):
        # Both screens loaded the song at version 0. One sets pad A; the other, still on version 0, sets pad B and a
        # memory cue: both are kept. Then that one changes pad A too, which the first changed: what it did just now
        # wins, and the pads it never touched stay (never turned away, nothing to put back by hand).
        open(os.path.join(self.tmp, "a.aiff"), "wb").close()
        cue = lambda ms, name: {"ms": ms, "s": ms / 1000, "name": name, "code": 1}
        save = lambda pads, mem=(): self.post("/api/dj/padcues", {"file": "a.aiff", "base": [None] * 8, "baseMem": [],
                                                                  "pads": pads + [None] * (8 - len(pads)), "mem": list(mem), "v": 0})
        with mock.patch.object(app, "rb_running", return_value=False), mock.patch.object(app, "dj_state", return_value={}):
            self.assertEqual(save([cue(1000, "One")])["code"], 200)
            two = save([None, cue(2000, "Two")], [cue(5000, "Mem")])
            self.assertEqual((two["code"], two["reply"]["v"]), (200, 2))
            got = app.pad_cues("a.aiff")
            self.assertEqual([c and c["name"] for c in got["pads"]][:3], ["One", "Two", None])
            self.assertEqual([c["name"] for c in got["mem"]], ["Mem"])
            clash = save([cue(3000, "Mine")])
            self.assertEqual((clash["code"], clash["reply"]["v"]), (200, 3))
            self.assertEqual([c and c["name"] for c in app.pad_cues("a.aiff")["pads"]][:3], ["Mine", "Two", None])
            self.assertEqual([c["name"] for c in clash["reply"]["merged"]["mem"]], ["Mem"])

    def test_a_loop_on_a_smart_cue_is_not_marked_the_crates(self):
        cue = {"ms": 10000, "name": "Drop 1", "color": "#e62828"}
        for name, got in (("cues-state.json", {"tracks": {"a.aiff": {"truth": {"hot:A": cue, "hot:B": {**cue, "end": 14000}}}}}),
                          ("smart-cues.json", {"songs": {"a.aiff": {"points": [{"id": "0", "s": 10.0, "label": "Drop 1"}],
                                                                    "put": ["0"], "bar": 2.0}}})):
            with open(os.path.join(self.tmp, name), "w") as f:
                json.dump(got, f)
        with mock.patch.object(app, "rb_running", return_value=False), \
                mock.patch.object(app.dj, "options", return_value={"cues": True}):
            self.assertEqual([bool(c and c.get("smart")) for c in app.pad_cues("a.aiff")["pads"]][:3], [True, False, False])

    def test_a_save_after_a_merged_one_keeps_the_other_screens_cue(self):
        # Tab 2 sets pad A. Tab 1, still on the old version, sets pad B: merged. Tab 1 then sets pad C on the version
        # the merge answered. Its cue edit still waits (rekordbox open), so its save must not take tab 2's A out:
        # neither from a page that kept its own copy (no A) nor from one that took the merged copy in.
        open(os.path.join(self.tmp, "a.aiff"), "wb").close()
        cue = lambda ms, name: {"ms": ms, "s": ms / 1000, "name": name, "code": 1}
        E = [None] * 8
        save = lambda base, pads, v, mem=(), base_mem=(): self.post("/api/dj/padcues", {
            "file": "a.aiff", "base": base, "baseMem": list(base_mem), "pads": pads, "mem": list(mem), "v": v})
        names = lambda: [c and c["name"] for c in app.pad_cues("a.aiff")["pads"]][:3]
        with mock.patch.object(app, "rb_running", return_value=True), mock.patch.object(app, "dj_state", return_value={}):
            a, m = cue(1000, "TabTwoA"), cue(9000, "TabTwoMem")
            first = save(E, [a] + [None] * 7, 0, [m])
            self.assertEqual(first["code"], 200)
            self.assertNotIn("merged", first["reply"])  # (a save on the newest copy: nothing to take in)
            mine = [None, cue(2000, "TabOneB")] + [None] * 6
            r = save(E, mine, 0)
            self.assertEqual((r["code"], r["reply"]["v"]), (200, 2))
            merged = r["reply"]["merged"]  # (the page takes the other screen's slots in from this)
            self.assertEqual([c and c["name"] for c in merged["pads"]][:3], ["TabTwoA", "TabOneB", None])
            self.assertEqual([c["name"] for c in merged["mem"]], ["TabTwoMem"])
            # a page still on its own copy: base without A or the memory cue
            nxt = [None, cue(2000, "TabOneB"), cue(3000, "TabOneC")] + [None] * 5
            self.assertEqual(save(mine, nxt, 2)["code"], 200)
            self.assertEqual(names(), ["TabTwoA", "TabOneB", "TabOneC"])
            self.assertEqual([c["name"] for c in app.pad_cues("a.aiff")["mem"]], ["TabTwoMem"])
            # the page on the merged copy: its next change is built on it, and taking A out by hand still works
            v = oneflight.version(self.tmp, "cue:a.aiff")
            got = app.pad_cues("a.aiff")
            out = [None] + got["pads"][1:]
            self.assertEqual(save(got["pads"], out, v, got["mem"], got["mem"])["code"], 200)
            self.assertEqual(names(), [None, "TabOneB", "TabOneC"])
            self.assertEqual([c["name"] for c in app.pad_cues("a.aiff")["mem"]], ["TabTwoMem"])


@unittest.skipUnless(shutil.which("node"), "needs node")
class MergedSavePage(unittest.TestCase):
    """cueeditor.js: a save the app merged brings the other screen's slots onto the page, its Undo steps and a save
    of the song still waiting, wherever you haven't changed them since; the next save is built on the merged copy."""
    def run_js(self, scenario):
        with open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8") as f:
            js = f.read()
        i = js.index("  const cueKey = c =>")
        key = js[i:js.index("\n", i)]
        i = js.index("  function takeMerged(D, s, sent, m) {")
        part = js[i:js.index("  // ---- the waveforms", i)]
        code = """
const decks = []; let quant = false, S; const isUsb = () => false, tick = () => false, say = () => {}, stale = () => {},
  away = () => {}, drawPads = () => {}, drawTools = () => {};
function seen(D, kind, file, v) { D.v = v; } function withV(D, kind, file, body) { return { ...body, v: D.v }; }
const snapshot = D => ({ pads: D.pads.map(x => x && { ...x }), mem: D.mem.map(x => ({ ...x })), sel: D.sel });
let answer, sentBody; globalThis.fetch = async (u, o) => { sentBody = JSON.parse(o.body); return answer(); };
%s
%s
(async () => { %s })().catch(e => { console.error(e.stack); process.exit(1); });
""" % (key, part, scenario)
        r = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout)

    def test_the_other_screens_slots_come_in_and_the_next_save_keeps_them(self):
        got = self.run_js("""
const c = (ms, name) => ({ ms, s: ms / 1000, name, code: 1 }), E = Array(8).fill(null), s = { file: 'a.aiff' };
const A = c(1000, 'TabTwoA'), B = c(2000, 'TabOneB'), C = c(3000, 'TabOneC'), M = c(9000, 'TabTwoMem'), X = c(4000, 'Mine');
const sent = { pads: [null, B, ...E.slice(2)], mem: [] };
const D = { song: s, sel: -1, saving: 0, v: 1, pads: [null, B, C, X, ...E.slice(4)], mem: [], saved: E, savedMem: [],
  undo: [{ pads: E, mem: [], sel: -1 }, { pads: sent.pads, mem: [], sel: -1 }],
  q: [{ s, sent: { pads: [null, B, C, ...E.slice(3)], mem: [] }, base: E, baseMem: [] }] };
const merged = { pads: [A, B, ...E.slice(2)], mem: [M] };
answer = () => ({ status: 200, ok: true, json: async () => ({ v: 2, merged }) });
await send(D, { s, sent, base: E, baseMem: [], loaded: 0 });
const n = p => p.map(x => x && x.name), out = { page: n(D.pads), mem: D.mem.map(x => x.name), saved: n(D.saved),
  undo: D.undo.map(u => n(u.pads)), undoMem: D.undo.map(u => u.mem.map(x => x.name)), queued: n(D.q[0].sent.pads),
  queuedMem: D.q[0].sent.mem.map(x => x.name) };
answer = () => ({ status: 200, ok: true, json: async () => ({ v: 3 }) });
await send(D, D.q.shift());
out.nextBase = n(sentBody.base); out.nextPads = n(sentBody.pads); out.nextBaseMem = sentBody.baseMem.map(x => x.name);
out.nextMem = sentBody.mem.map(x => x.name);
console.log(JSON.stringify(out));
""")
        self.assertEqual(got["page"][:4], ["TabTwoA", "TabOneB", "TabOneC", "Mine"])
        self.assertEqual(got["mem"], ["TabTwoMem"])
        self.assertEqual(got["saved"][:3], ["TabTwoA", "TabOneB", None])
        self.assertEqual([u[:2] for u in got["undo"]], [["TabTwoA", None], ["TabTwoA", "TabOneB"]])  # (Undo never takes A out)
        self.assertEqual(got["undoMem"], [["TabTwoMem"], ["TabTwoMem"]])
        self.assertEqual(got["queued"][:3], ["TabTwoA", "TabOneB", "TabOneC"])
        self.assertEqual(got["queuedMem"], ["TabTwoMem"])
        # the next save: on the merged copy, A and the memory cue left as they are (only C is this page's change)
        self.assertEqual((got["nextBase"][:3], got["nextPads"][:3]), (["TabTwoA", "TabOneB", None], ["TabTwoA", "TabOneB", "TabOneC"]))
        self.assertEqual((got["nextBaseMem"], got["nextMem"]), (["TabTwoMem"], ["TabTwoMem"]))

    def test_a_slot_you_changed_here_since_stays_yours(self):
        got = self.run_js("""
const c = (ms, name) => ({ ms, s: ms / 1000, name, code: 1 }), E = Array(8).fill(null), s = { file: 'a.aiff' };
const A = c(1000, 'TabTwoA'), B = c(2000, 'TabOneB'), Y = c(1500, 'MineA');
const sent = { pads: [null, B, ...E.slice(2)], mem: [] };
const D = { song: s, sel: -1, saving: 0, v: 1, pads: [Y, B, ...E.slice(2)], mem: [], saved: E, savedMem: [], undo: [], q: [] };
answer = () => ({ status: 200, ok: true, json: async () => ({ v: 2, merged: { pads: [A, B, ...E.slice(2)], mem: [] } }) });
await send(D, { s, sent, base: E, baseMem: [], loaded: 0 });
console.log(JSON.stringify(D.pads.map(x => x && x.name).slice(0, 2)));
""")
        self.assertEqual(got, ["MineA", "TabOneB"])


class CopyLock(unittest.TestCase):
    def test_a_second_copy_started_meanwhile_stops(self):
        with open(os.path.join(HERE, "usb.sh"), encoding="utf-8") as f:
            sh = f.read().splitlines()
        at = next(i for i, l in enumerate(sh) if "COPYLOCK" in l)
        snip = "\n".join(sh[at - 1:at + 1]) + '\necho "busy=$BUSY"\n'
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        env = {**os.environ, "DIR": d}
        run = lambda: subprocess.run(["/bin/zsh", "-c", f'DIR="$DIR"\n{snip}'], env=env, capture_output=True, text=True, timeout=10).stdout
        self.assertEqual(run().strip(), "busy=")
        hold = subprocess.Popen(["/bin/zsh", "-c", 'zmodload zsh/system; : >>"$DIR/.usb-copy.lock"; '
                                 'zsystem flock -f L "$DIR/.usb-copy.lock"; echo held; read x'],
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.assertEqual(hold.stdout.readline().strip(), "held")
        self.assertEqual(run().strip(), "busy=1")
        hold.communicate("\n", timeout=10)
        self.assertEqual(run().strip(), "busy=")  # (gone with the run that held it)


if __name__ == "__main__":
    unittest.main()
