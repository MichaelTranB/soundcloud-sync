"""The Crate on the iPhone (phone.py): who may open it, and the phone's cue edits merged back in."""
import json, os, tempfile, time, unittest, unittest.mock

import cueedit, gridedit, phone

A, B, C = {"ms": 1000, "name": "Intro", "color": "#28e214"}, {"ms": 2000}, {"ms": 3000, "name": "Drop"}


def keyed(rel, pads, mem):
    """As app.pad_keyed: the phone's 8 pads (and memory cues) as {key: cue}."""
    if not isinstance(pads, list) or len(pads) != 8:
        return None
    return cueedit.keys_of([dict(p) if p else None for p in pads], [dict(m) for m in mem or []])


def pads(**slots):
    return [slots.get(k) for k in "ABCDEFGH"]


class Merge(unittest.TestCase):
    never = staticmethod(lambda k: 0)

    def test_only_the_phone_changed(self):
        want, conf = phone.merge({"hot:A": A}, {"hot:A": B}, {"hot:A": A}, 10, self.never)
        self.assertEqual(want["hot:A"], B)
        self.assertEqual(conf, [])

    def test_only_the_mac_changed(self):
        want, conf = phone.merge({"hot:A": A}, {"hot:A": A}, {"hot:A": C}, 10, self.never)
        self.assertEqual(want["hot:A"], C)
        self.assertEqual(conf, [])

    def test_both_made_the_same_change(self):
        want, conf = phone.merge({"hot:A": A}, {"hot:A": B}, {"hot:A": B}, 10, self.never)
        self.assertEqual((want["hot:A"], conf), (B, []))

    def test_both_changed_newest_wins_and_the_other_is_kept(self):
        want, conf = phone.merge({"hot:A": A}, {"hot:A": B}, {"hot:A": C}, 10, lambda k: 5)
        self.assertEqual(want["hot:A"], B)
        self.assertEqual(conf, [{"key": "hot:A", "kept": B, "lost": C, "mine": True}])
        want, conf = phone.merge({"hot:A": A}, {"hot:A": B}, {"hot:A": C}, 10, lambda k: 20)
        self.assertEqual(want["hot:A"], C)
        self.assertEqual(conf[0]["lost"], B)

    def test_phone_deleted_mac_moved(self):
        want, conf = phone.merge({"hot:A": A}, {"hot:A": None}, {"hot:A": C}, 10, lambda k: 20)
        self.assertEqual(want["hot:A"], C)
        self.assertIsNone(conf[0]["lost"])

    def test_new_slots_on_both_sides(self):
        want, conf = phone.merge({}, {"hot:B": B}, {"hot:C": C}, 10, self.never)
        self.assertEqual((want["hot:B"], want["hot:C"], conf), (B, C, []))


class Sync(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.mac = {"song.aiff": {"hot:A": A}}

    def current(self, rel):
        if rel not in self.mac:
            return None
        return {k: v for k, v in cueedit.view(self.dir, rel, self.mac[rel]).items()}

    def edit(self, id, base, mine, t=None, f="song.aiff"):
        return {"id": id, "f": f, "t": t or time.time(), "base": {"pads": base, "mem": []}, "pads": mine, "mem": []}

    def test_an_edit_waits_for_the_next_run(self):
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=A, B=B))], self.current, keyed)
        self.assertEqual((got["done"], got["files"], got["conflicts"]), (["e1"], ["song.aiff"], []))
        e = cueedit.pending(self.dir)["song.aiff"]
        self.assertEqual(sorted(cueedit.changed(e)), ["hot:B"])
        self.assertEqual(cueedit.view(self.dir, "song.aiff", self.mac["song.aiff"])["hot:B"], B)

    def test_a_resend_is_never_merged_twice(self):
        e = self.edit("e1", pads(A=A), pads(A=None))
        phone.sync(self.dir, [e], self.current, keyed)
        self.mac["song.aiff"] = {"hot:A": C}  # the Mac sets A again since
        cueedit.take(self.dir, {"song.aiff": cueedit.pending(self.dir)["song.aiff"]["t"]})  # a run carried it
        got = phone.sync(self.dir, [e], self.current, keyed)
        self.assertEqual((got["done"], got["files"]), (["e1"], []))

    def test_a_song_not_there_comes_back_as_bad(self):
        got = phone.sync(self.dir, [self.edit("e1", pads(), pads(A=A), f="gone.aiff")], self.current, keyed)
        self.assertEqual((got["done"], got["bad"]), ([], ["e1"]))
        got = phone.sync(self.dir, [{"id": "e2", "f": "song.aiff", "pads": [1]}], self.current, keyed)
        self.assertEqual(got["bad"], ["e2"])

    def test_bad_ids_are_skipped(self):
        got = phone.sync(self.dir, [{"id": ""}, {"id": "x" * 65}, "junk", {"id": 3}], self.current, keyed)
        self.assertEqual(got, {"done": [], "bad": [], "conflicts": [], "files": [], "undo": [], "songs": []})
        self.assertEqual(phone.sync(self.dir, "junk", self.current, keyed)["done"], [])

    def test_conflict_both_ways_then_swap(self):
        with open(os.path.join(self.dir, "cues-history.json"), "w") as f:  # the Mac moved A an hour ago
            json.dump([{"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600)),
                        "changes": [{"rel": "song.aiff", "key": "hot:A", "new": C, "old": A}]}], f)
        self.mac["song.aiff"] = {"hot:A": C}
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=B))], self.current, keyed)
        self.assertEqual(got["conflicts"][0]["kept"], B)  # the phone's edit is newer
        self.assertEqual(self.current("song.aiff")["hot:A"], B)
        self.assertEqual(phone.swap(self.dir, "e1", "hot:A", self.current), "song.aiff")
        self.assertEqual(self.current("song.aiff")["hot:A"], C)  # the Mac's back, nothing lost

    def test_older_phone_edit_loses_but_is_kept(self):
        self.mac["song.aiff"] = {"hot:A": C}
        cueedit.queue(self.dir, "song.aiff", {"hot:A": C}, {"hot:A": {"ms": 4000}})  # a Mac edit just now
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=B), t=time.time() - 600)], self.current, keyed)
        self.assertEqual(got["conflicts"][0]["lost"], B)
        self.assertEqual(self.current("song.aiff")["hot:A"], {"ms": 4000})
        log = phone._load(self.dir, phone.SYNCS, [])
        self.assertEqual(log[-1]["conflicts"][0]["lost"], B)

    def test_a_mac_edit_keeps_its_own_time_when_the_phone_queues_first(self):
        D, now = {"ms": 7000}, time.time()
        cueedit.queue(self.dir, "song.aiff", {"hot:A": A}, {"hot:A": A, "hot:B": C})  # the Mac sets B, 3 hours ago
        data = cueedit._read(self.dir)
        data["song.aiff"]["t"] = now - 3 * 3600
        cueedit._write(self.dir, data)
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A, B=C), pads(A=B, B=C), t=now - 2 * 3600),
                                    self.edit("e2", pads(A=B, B=C), pads(A=B, B=D), t=now - 2 * 3600 + 300)],
                         self.current, keyed)
        self.assertEqual(self.current("song.aiff")["hot:B"], D)  # the phone's B (10:05) is newer than the Mac's (9:00)
        self.assertEqual([(c["key"], c["mine"]) for c in got["conflicts"]], [("hot:B", True)])

    def test_a_song_renamed_on_the_mac_meanwhile_is_followed(self):
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("old.flac\tmid.flac\n")
        with open(os.path.join(self.dir, "dj-converted.tsv"), "w") as f:
            f.write("mid.flac\tsong.aiff\t/trash/x.flac\t2026-12-01\n")
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=A, B=B), f="old.flac")], self.current, keyed)
        self.assertEqual((got["done"], got["bad"], got["files"]), (["e1"], [], ["song.aiff"]))
        self.assertEqual(self.current("song.aiff")["hot:B"], B)

    def test_a_phone_clock_ahead_counts_as_now(self):
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=B), t=time.time() + 10 ** 6)], self.current, keyed)
        self.assertLessEqual(phone._load(self.dir, phone.SYNCS, [])[-1]["edit_t"], time.time())
        self.assertEqual(got["files"], ["song.aiff"])

    def test_undo_takes_the_whole_sync_back(self):
        phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=None, B=B, C=C))], self.current, keyed)
        self.assertEqual(phone.undo(self.dir, "e1", self.current), "song.aiff")
        now = self.current("song.aiff")
        self.assertEqual((now.get("hot:A"), now.get("hot:B"), now.get("hot:C")), (A, None, None))
        self.assertIsNone(phone.undo(self.dir, "nope", self.current))

    def test_a_loop_and_a_colour_set_on_the_phone_reach_the_mac(self):
        # what the phone's saved loop and Colour send: an end in rekordbox ms, and the menu's code (app.pad_keyed)
        import app
        loop = {"s": 33, "ms": 33025, "end": 35025, "name": "", "code": None}
        blue = dict(A, code=1, color="#305aff")
        bad = {"s": 50, "ms": 50025, "end": 40000, "name": "", "code": None}  # (an end before its start: a plain cue)
        with unittest.mock.patch.object(app, "pad_shift", lambda rel: 0.025):
            got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=blue, B=loop, C=bad))], self.current, app.pad_keyed)
        self.assertEqual(got["done"], ["e1"])
        now = cueedit.view(self.dir, "song.aiff", self.mac["song.aiff"])
        self.assertEqual((now["hot:B"]["ms"], now["hot:B"]["end"]), (33025, 35025))
        self.assertEqual(now["hot:A"]["color"], "#305aff")
        self.assertNotIn("end", now["hot:C"])

    def test_no_change_queues_nothing(self):
        got = phone.sync(self.dir, [self.edit("e1", pads(A=A), pads(A=A))], self.current, keyed)
        self.assertEqual((got["done"], got["files"]), (["e1"], []))
        self.assertEqual(cueedit.pending(self.dir), {})

    def test_review_marks(self):
        phone.review(self.dir, "song.aiff", True, 5)
        self.assertEqual(phone.reviewed(self.dir), {"song.aiff": 5})
        phone.review(self.dir, "song.aiff", False)
        self.assertEqual(phone.reviewed(self.dir), {})


class FakeGrid:
    """app.PhoneGrid on a dict: the Mac's grid per song and when it was set."""
    def __init__(self, g=None, t=0.0):
        self.g, self.t, self.puts, self.lost_ = g, t, [], []

    def now(self, rel):
        return self.g, self.t

    def put(self, rel, g, why, t=None):
        self.g, self.t = g, t or time.time()
        self.puts.append((rel, g, why))

    def lost(self, rel, g):
        self.lost_.append((rel, g))

    def clear(self, rel):
        self.g, self.t = None, 0.0
        self.puts.append((rel, None, "clear"))


G1, G2, G3 = {"bpm": 124.0, "t0": 0.1, "b0": 1}, {"bpm": 124.0, "t0": 0.25, "b0": 1}, {"bpm": 126.0, "t0": 0.3, "b0": 2}


class GridSync(unittest.TestCase):
    """The beat grid set on the phone (m.html's Grid row), merged as one slot beside the cues."""
    setUp, current, edit = Sync.setUp, Sync.current, Sync.edit

    def gedit(self, id, grid, gbase, t=None, mine=None):
        e = self.edit(id, pads(A=A), mine or pads(A=A), t)
        return {**e, "grid": grid, "gbase": gbase}

    def test_the_phones_grid_goes_in_when_the_mac_kept_its_own(self):
        g = FakeGrid(G1)
        got = phone.sync(self.dir, [self.gedit("e1", G2, G1)], self.current, keyed, grid=g)
        self.assertEqual((got["done"], got["conflicts"], got["undo"]), (["e1"], [], ["e1"]))
        self.assertEqual(g.puts, [("song.aiff", G2, "phone")])
        self.assertEqual(phone.undo(self.dir, "e1", self.current, g), "song.aiff")  # Undo puts the Mac's back
        self.assertEqual(g.g, G1)

    def test_a_grid_decided_in_the_cloud_takes_the_same_winner_here(self):
        g = FakeGrid(G3, time.time())  # (the Mac's newer by its own clock: the cloud's word still goes, as the phone was told)
        got = phone.sync(self.dir, [{**self.gedit("e1", G2, G1, time.time() - 60), "gwon": True}], self.current, keyed, grid=g)
        self.assertEqual((got["conflicts"], g.g, g.puts), ([], G2, [("song.aiff", G2, "phone")]))
        g = FakeGrid(G3, 1.0)  # (older here: lost all the same, kept in grid history)
        got = phone.sync(self.dir, [{**self.gedit("e2", G2, G1), "gwon": False}], self.current, keyed, grid=g)
        self.assertEqual((got["conflicts"], g.g, g.lost_), ([], G3, [("song.aiff", G2)]))

    def test_a_grid_set_in_rekordbox_nobody_can_date_waits_to_be_asked(self):
        for name, more in (("at home", {}), ("cloud", {"gwon": True, "gwas": G3})):
            with self.subTest(name):
                g = FakeGrid(G3)
                got = phone.sync(self.dir, [{**self.gedit(name, G2, G1), **more}], self.current, keyed, grid=g)
                self.assertEqual(got["conflicts"], [{"key": "grid", "kept": G3, "lost": G2, "mine": False, "ask": True,
                                                     "f": "song.aiff", "id": name}])
                self.assertEqual((g.g, g.puts, g.lost_), (G3, [], [("song.aiff", G2)]))  # (the Mac's stays, his in history)
                self.assertEqual(phone.swap(self.dir, name, "grid", self.current, g), "song.aiff")
                self.assertEqual(g.g, G2)

    def test_a_grid_the_cloud_had_not_seen_goes_by_time_not_by_its_word(self):
        for ago, want in ((60, G3), (7200, G2)):  # (fixed on the Mac after the phone's edit, or before it)
            with self.subTest(ago):
                g = FakeGrid(G3, time.time() - ago)
                phone.sync(self.dir, [{**self.gedit(f"e{ago}", G2, G1, time.time() - 3600), "gwon": True, "gwas": G1}],
                           self.current, keyed, grid=g)
                self.assertEqual(g.g, want)
        g = FakeGrid(G3)  # (a Swap or Undo in the cloud was made looking at this very grid: it goes in)
        phone.sync(self.dir, [{**self.gedit("s1", G2, G3), "gwon": True, "gwas": G3}], self.current, keyed, grid=g)
        self.assertEqual(g.g, G2)

    def test_a_grid_from_a_cloud_that_had_none_goes_by_time_too(self):
        now = time.time()
        for name, ago, said, want in (("set on the Mac since", 300, {"gwas": None}, G3),
                                      ("older", 7200, {"gwas": None}, G2),
                                      ("an older cloud that didn't say", 300, {}, G2)):
            with self.subTest(name):
                g = FakeGrid(G3, now - ago)
                got = phone.sync(self.dir, [{**self.gedit(name, G2, None, now - 600), "gwon": True, **said}],
                                 self.current, keyed, grid=g)
                self.assertEqual(g.g, want)
                self.assertEqual(g.lost_, [("song.aiff", G2)] if want == G3 else [])
                self.assertEqual([(c["key"], c["mine"]) for c in got["conflicts"]],
                                 [("grid", want == G2)] if said else [])
        for was, want in ((G2, None), (None, G2)):  # (Undo back to no grid: only of the grid it undid)
            g = FakeGrid(G2, now - 300)
            phone.sync(self.dir, [{**self.edit(f"u{want}", pads(A=A), pads(A=A)), "gclear": True, "gwas": was}],
                       self.current, keyed, grid=g)
            self.assertEqual(g.g, want)

    def test_undo_where_the_song_had_no_grid_leaves_none(self):
        g = FakeGrid(None)
        phone.sync(self.dir, [self.gedit("e1", G2, None)], self.current, keyed, grid=g)
        self.assertEqual(g.g, G2)
        self.assertEqual(phone.undo(self.dir, "e1", self.current, g), "song.aiff")
        self.assertEqual((g.g, g.puts[-1]), (None, ("song.aiff", None, "clear")))
        g = FakeGrid(G2)  # (a cloud Undo back to none comes as gclear, with the grid it undid)
        phone.sync(self.dir, [{**self.edit("e2", pads(A=A), pads(A=A)), "gclear": True, "gwas": G2}], self.current, keyed, grid=g)
        self.assertIsNone(g.g)

    def test_undo_to_no_grid_never_drops_a_grid_fixed_on_the_mac_since(self):
        g = FakeGrid(None)  # (the phone sets a grid on a song that had none, he fixes it on the Mac, the phone Undoes)
        phone.sync(self.dir, [self.gedit("e1", G2, None)], self.current, keyed, grid=g)
        g.g = G3
        kept = []
        self.assertEqual(phone.undo(self.dir, "e1", self.current, g, kept), "song.aiff")
        self.assertEqual((g.g, kept), (G3, ["grid"]))
        self.assertNotIn("clear", [p[2] for p in g.puts])
        got = phone.sync(self.dir, [{**self.edit("e2", pads(A=A), pads(A=A)), "gclear": True, "gwas": G2}],
                         self.current, keyed, grid=g)  # (the same by way of the cloud)
        self.assertEqual((g.g, [(c["key"], c["mine"]) for c in got["conflicts"]]), (G3, [("grid", False)]))

    def test_letting_a_grid_go_keeps_it_in_the_history(self):
        gridedit.put(self.dir, "song.aiff", 124.0, 100.0, None, "phone")
        self.assertEqual(gridedit.reset(self.dir, "song.aiff"), {})
        self.assertNotIn("song.aiff", gridedit.load(self.dir))
        self.assertEqual([(r["bpm"], r["ms"]) for r in gridedit.history(self.dir) if r["rel"] == "song.aiff"][-1:], [(124.0, 100.0)])

    def test_the_same_grid_a_bar_on_is_no_change(self):
        g = FakeGrid(G1)
        later = {"bpm": 124.0, "t0": round(0.1 + 60 / 124 * 4, 4), "b0": 1}
        got = phone.sync(self.dir, [self.gedit("e1", later, G1)], self.current, keyed, grid=g)
        self.assertEqual((got["conflicts"], got["undo"], g.puts), ([], [], []))

    def test_both_changed_the_newer_wins_and_swap_gives_the_other(self):
        g = FakeGrid(G3, time.time() - 3600)  # the Mac set its own an hour ago
        got = phone.sync(self.dir, [self.gedit("e1", G2, G1)], self.current, keyed, grid=g)
        self.assertEqual(got["conflicts"], [{"key": "grid", "kept": G2, "lost": G3, "mine": True,
                                             "f": "song.aiff", "id": "e1"}])
        self.assertEqual(g.g, G2)
        self.assertEqual(phone.swap(self.dir, "e1", "grid", self.current, g), "song.aiff")
        self.assertEqual(g.g, G3)  # the Mac's back, nothing lost

    def test_an_older_phone_grid_loses_and_is_kept_in_history(self):
        g = FakeGrid(G3, time.time())
        got = phone.sync(self.dir, [self.gedit("e1", G2, G1, t=time.time() - 600)], self.current, keyed, grid=g)
        self.assertEqual((got["conflicts"][0]["mine"], g.puts, g.lost_), (False, [], [("song.aiff", G2)]))
        self.assertEqual(phone.swap(self.dir, "e1", "grid", self.current, g), "song.aiff")
        self.assertEqual(g.g, G2)  # Swap: the phone's after all

    def test_a_bad_grid_is_left_out_and_cues_still_go_in(self):
        g = FakeGrid(G1)
        for bad in ({"bpm": 900, "t0": 0, "b0": 1}, {"bpm": 120, "t0": -1, "b0": 1}, {"bpm": 120, "t0": 0, "b0": 5},
                    {"bpm": "x"}, "junk", {"bpm": 120, "t0": 0, "b0": 1.5}):
            self.assertIsNone(phone.page_grid(bad), bad)
        got = phone.sync(self.dir, [self.gedit("e1", {"bpm": 900, "t0": 0, "b0": 1}, G1, mine=pads(A=A, B=B))],
                         self.current, keyed, grid=g)
        self.assertEqual((got["files"], g.puts), (["song.aiff"], []))


class Hosts(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_not_set_up_lets_no_one_in(self):
        self.assertFalse(phone.allowed(self.dir, {"Host": "x.ts.net", "Tailscale-User-Login": "me@github"}))
        self.assertFalse(phone.origin_ok(self.dir, "https://x.ts.net"))
        with open(os.path.join(self.dir, phone.CONF), "w") as f:  # a name but no owner: still no one
            json.dump({"host": "x.ts.net"}, f)
        self.assertFalse(phone.allowed(self.dir, {"Host": "x.ts.net", "Tailscale-User-Login": "me@github"}))

    def test_only_its_own_name_and_owner(self):
        with open(os.path.join(self.dir, phone.CONF), "w") as f:
            json.dump({"host": "mac.tail1.ts.net", "login": "Me@github"}, f)
        ok = {"Host": "mac.tail1.ts.net", "Tailscale-User-Login": "me@github"}
        self.assertTrue(phone.allowed(self.dir, ok))
        self.assertFalse(phone.allowed(self.dir, {**ok, "Tailscale-User-Login": ""}))  # not through Tailscale's proxy
        self.assertFalse(phone.allowed(self.dir, {**ok, "Tailscale-User-Login": "friend@github"}))
        self.assertFalse(phone.allowed(self.dir, {**ok, "Host": "other.tail1.ts.net"}))
        self.assertFalse(phone.allowed(self.dir, {**ok, "Host": "mac.tail1.ts.net.evil.com"}))
        self.assertTrue(phone.origin_ok(self.dir, "https://mac.tail1.ts.net"))
        self.assertFalse(phone.origin_ok(self.dir, "http://mac.tail1.ts.net"))
        self.assertFalse(phone.origin_ok(self.dir, "https://evil.com"))


class Aac(unittest.TestCase):
    def test_a_copy_is_made_and_nothing_kept(self):
        if not phone.ffmpeg():
            self.skipTest("no ffmpeg")
        import subprocess, wave
        d = tempfile.mkdtemp()
        src = os.path.join(d, "s.wav")
        with wave.open(src, "wb") as w:
            w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
            w.writeframes(bytes(44100 * 4 * 3))
        tmp, out = phone.aac(src)
        try:
            with open(out, "rb") as f:
                self.assertEqual(f.read(12)[4:8], b"ftyp")
            info = subprocess.run(["/usr/bin/afinfo", out], capture_output=True, text=True).stdout
            secs = float(next(l for l in info.splitlines() if "estimated duration" in l).split()[2])
            self.assertAlmostEqual(secs, 3.0, delta=0.03)  # the encoder's delay is taken off (no drift in cue times)
        finally:
            import shutil
            shutil.rmtree(tmp)
        self.assertFalse(os.path.exists(tmp))
        self.assertIsNone(phone.aac(os.path.join(d, "missing.wav")))

    def test_a_tag_change_makes_the_very_same_copy(self):
        """The cloud names a song's sound by the copy's bytes: a title, genre, cover or cue saved in the file's tags must
        make the same ones, or every phone would fetch the song again."""
        exe = phone.ffmpeg()
        if not exe:
            self.skipTest("no ffmpeg")
        import shutil, subprocess
        got = []
        with tempfile.TemporaryDirectory() as d:
            one, two, other = (os.path.join(d, n) for n in ("one.aiff", "two.aiff", "other.aiff"))
            for args in (["-f", "lavfi", "-i", "sine=frequency=330:duration=3", one],
                         ["-i", one, "-c", "copy", "-write_id3v2", "1", "-metadata", "title=Another", "-metadata", "genre=House", two],
                         ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", other]):
                subprocess.run([exe, "-nostdin", "-v", "error", "-y", *args], check=True, timeout=60)
            for path in (one, two, other):
                tmp, out = phone.aac(path)
                with open(out, "rb") as f:
                    got.append((f.read(), phone.sound_id(path)))
                shutil.rmtree(tmp)
            with open(one, "rb") as f, open(two, "rb") as g:
                self.assertNotEqual(f.read(), g.read())
        self.assertEqual(got[0], got[1])
        self.assertTrue(got[0][0] != got[2][0] and got[0][1] != got[2][1])  # another recording: another copy


if __name__ == "__main__":
    unittest.main()


class Lite(unittest.TestCase):
    """The phone's waveform: half the detail of the Mac's, so every song's cues fit on the phone."""

    def wave(self, n, rate=150):
        import base64
        raw = bytes((i * 7 + j) % 256 for i in range(n) for j in range(4))
        return {"rate": rate, "n": n, "bands": base64.b64encode(raw).decode(), "x": 1}, raw

    def test_halves_and_keeps_the_peaks(self):
        import base64
        w, raw = self.wave(5)
        got = phone.lite(w)
        out = base64.b64decode(got["bands"])
        self.assertEqual((got["rate"], got["n"], got["x"]), (75, 3, 1))
        for i in range(3):  # each slice the loudest of the two it stands for, band by band
            for j in range(4):
                self.assertEqual(out[i * 4 + j], max(raw[k * 4 + j] for k in range(i * 2, min(5, i * 2 + 2))))

    def test_already_small_or_odd_comes_back_as_is(self):
        w, _ = self.wave(4, rate=75)
        self.assertIs(phone.lite(w), w)
        self.assertIsNone(phone.lite(None))
        self.assertEqual(phone.lite({"rate": 150}), {"rate": 150})


class PackRoute(unittest.TestCase):
    def setUp(self):
        import shutil
        import app
        self.app = app
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.out = os.path.join(self.tmp, "music")
        os.makedirs(self.out)
        with open(os.path.join(self.out, "a.mp3"), "wb") as f:
            f.write(b"x")
        from unittest import mock
        for p in (mock.patch.object(app, "DIR", self.tmp), mock.patch.object(app, "OUT", self.out),
                  mock.patch.object(app, "pad_cues", return_value={"pads": [None] * 8, "mem": []})):
            p.start()
            self.addCleanup(p.stop)

    def get(self, path):
        import io
        app = self.app
        h = app.Handler.__new__(app.Handler)
        h.path, h.headers, got = path, {"Host": f"localhost:{app.PORT}"}, {}
        h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
        h.send_response = lambda code: got.update(code=code)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        h.wfile = io.BytesIO()
        h.do_GET()
        return got

    def test_wave_comes_lite_and_cues_only_skips_it(self):
        import base64
        from unittest import mock
        full = {"rate": 150, "n": 4, "bands": base64.b64encode(bytes(range(16))).decode()}
        with mock.patch.object(self.app.waveform, "get", return_value=full) as made:
            got = self.get("/m/api/pack?f=a.mp3")
            self.assertEqual((got["code"], got["reply"]["wave"]["rate"], got["reply"]["wave"]["n"]), (200, 75, 2))
            got = self.get("/m/api/pack?f=a.mp3&wave=0")
            self.assertEqual((got["code"], got["reply"]["wave"], made.call_count), (200, None, 1))
            self.assertEqual(got["reply"]["cues"]["pads"], [None] * 8)
        self.assertEqual(self.get("/m/api/pack?f=gone.mp3")["code"], 404)


NODE_SW = r"""
const assert = require('assert'), fs = require('fs');
const on = {}, kept = {}, KEPT = {kept: true};
let answer = null;  // null: the Mac never answers
globalThis.self = {addEventListener: (k, f) => { on[k] = f; }};
globalThis.location = {origin: 'http://100.1.2.3:4780'};
globalThis.caches = {match: async k => kept[k] || (k === '/m/' ? KEPT : undefined), open: async () => ({put: async (k, r) => { kept[k] = r; }})};
globalThis.fetch = () => answer ? answer() : new Promise(() => {});
eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8').replace('WAIT = 4000', 'WAIT = 30'));
const open = () => new Promise(ok => on.fetch({request: {method: 'GET', url: 'http://100.1.2.3:4780/m/'}, respondWith: ok}));
(async () => {
  assert.strictEqual(await (await open()), KEPT);            // the Mac away: the page kept on the phone, soon
  let late; answer = () => new Promise(ok => { late = ok; });
  const got = await open();                                   // the Mac slow: the kept page now...
  assert.strictEqual(got, KEPT);
  const NEW = {ok: true, clone: () => NEW};
  late(NEW); await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(kept['/m/'], NEW);                       // ...and its late answer kept for next time
  answer = async () => ({ok: true, fresh: true, clone() { return this; }});
  assert.ok((await open()).fresh);                            // the Mac there: the newest page
  for (const status of [500, 503, 429]) { answer = async () => ({ok: false, status}); assert.ok((await open()).fresh); }  // no page in it: the one kept
  answer = async () => ({ok: false, status: 404}); assert.strictEqual((await open()).status, 404);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


class Worker(unittest.TestCase):
    def test_the_page_opens_when_the_mac_never_answers(self):
        import shutil, subprocess
        if not shutil.which("node"):
            self.skipTest("node not on this Mac")
        r = subprocess.run(["node", "-e", NODE_SW, "--", os.path.join(os.path.dirname(os.path.abspath(__file__)), "sw.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)


class SoundVersion(unittest.TestCase):
    """The phone's saved sound is kept through a tag edit and let go once the sound itself changes (phone.sound_id)."""

    def ids(self, make):
        d = tempfile.mkdtemp()
        out = []
        for tags, sound in ((b"T" * 100, b"a" * 70000), (b"T" * 900, b"a" * 70000), (b"T" * 100, b"b" * 70000)):
            p = os.path.join(d, "s")
            with open(p, "wb") as f:
                f.write(make(tags, sound))
            out.append(phone.sound_id(p))
        return out

    def check(self, make):
        same, tagged, other = self.ids(make)
        self.assertTrue(same)
        self.assertEqual(same, tagged)  # (a tag edit: the same version)
        self.assertNotEqual(same, other)  # (another sound: a new one)

    def test_mp3(self):
        def make(tags, sound):
            n = len(tags)
            size = bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])
            return b"ID3\x04\x00\x00" + size + tags + sound
        self.check(make)

    def test_flac(self):
        self.check(lambda tags, sound: b"fLaC" + b"\x00" + (34).to_bytes(3, "big") + b"S" * 34 +
                   b"\x84" + len(tags).to_bytes(3, "big") + tags + sound)

    def test_wav_and_aiff(self):
        self.check(lambda tags, sound: b"RIFF\x00\x00\x00\x00WAVE" + b"LIST" + len(tags).to_bytes(4, "little") + tags +
                   b"data" + len(sound).to_bytes(4, "little") + sound)
        self.check(lambda tags, sound: b"FORM\x00\x00\x00\x00AIFF" + b"NAME" + len(tags).to_bytes(4, "big") + tags +
                   b"SSND" + (len(sound) + 8).to_bytes(4, "big") + b"\x00" * 8 + sound)

    def test_m4a(self):
        atom = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body
        self.check(lambda tags, sound: atom(b"ftyp", b"M4A ") + atom(b"moov", tags) + atom(b"mdat", sound))

    def test_read_once_a_file_change(self):
        import app
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "x.mp3"), "wb") as f:
            f.write(b"a" * 1000)
        calls = []
        real = phone.sound_id
        with unittest.mock.patch.object(app, "OUT", d), unittest.mock.patch.dict(app._sound_ids, clear=True), \
                unittest.mock.patch.object(phone, "sound_id", lambda p: calls.append(p) or real(p)):
            s = {"rel": "x.mp3", "size": 1000, "mtime": 5}
            v = app.sound_v(s)
            self.assertEqual((app.sound_v(s), len(calls)), (v, 1))
            app.sound_v({**s, "mtime": 6})
            self.assertEqual(len(calls), 2)
            self.assertEqual(app.sound_v({"rel": "y.mp3", "size": 0, "mtime": 0}), "")

    def test_the_list_sends_v_in_the_form_every_page_reads(self):
        # (a page kept from before v2 compares v whole: v stays the first 16, the whole goes only in v2)
        import app
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "x.mp3"), "wb") as f:
            f.write(b"a" * 100000)
        song = {"rel": "x.mp3", "title": "", "artist": "", "bpm": 0, "musical_key": "", "genres": [], "playlist": "",
                "lists": [], "size": 100000, "mtime": 5}
        with unittest.mock.patch.object(app, "OUT", d), unittest.mock.patch.dict(app._sound_ids, clear=True), \
                unittest.mock.patch.object(app.dj, "library", lambda *a: [song]), \
                unittest.mock.patch.object(app.smartedit, "view", lambda *a: {"songs": {}}), \
                unittest.mock.patch.object(app.phone, "reviewed", lambda *a: {}):
            s = app.phone_songs()["songs"][0]
        whole = phone.sound_id(os.path.join(d, "x.mp3"))
        self.assertEqual((s["v"], s["v2"]), (whole[:16], whole))
        self.assertRegex(s["v"], r"^[0-9a-f]{16}$")

    def test_a_file_not_read_is_read_again(self):
        import app
        d = tempfile.mkdtemp()
        s = {"rel": "x.mp3", "size": 1000, "mtime": 5}
        with unittest.mock.patch.object(app, "OUT", d), unittest.mock.patch.dict(app._sound_ids, clear=True):
            self.assertEqual(app.sound_v(s), "")  # (not there for now: no version)
            with open(os.path.join(d, "x.mp3"), "wb") as f:
                f.write(b"a" * 1000)
            self.assertTrue(app.sound_v(s))  # (the same size and time, now read)

    def test_a_song_with_the_same_intro_is_another_sound(self):
        # (two WAVs opening on the same half second of silence, then other sounds of other lengths)
        d = tempfile.mkdtemp()
        out = []
        for rest in (b"\x01" * 300000, b"\x02" * 500000, b"\x01" * 300000 + b"\x00" * 2 + b"\x01" * 99998):
            sound = b"\x00" * 88200 + rest
            p = os.path.join(d, "s.wav")
            with open(p, "wb") as f:
                f.write(b"RIFF\x00\x00\x00\x00WAVE" + b"data" + len(sound).to_bytes(4, "little") + sound)
            out.append(phone.sound_id(p))
        self.assertEqual(len(set(out)), 3)
        self.assertEqual(len({v[:16] for v in out}), 1)  # (the form the phone kept before: the same first part)

    def test_a_damaged_file_has_no_version_for_now(self):
        # (an AIFF sound chunk shorter than its own header, an MP4 mdat smaller than its header: no version, never an
        # error that stops the whole list)
        atom = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body
        d = tempfile.mkdtemp()
        for i, body in enumerate((b"FORM\x00\x00\x00\x00AIFF" + b"SSND" + (4).to_bytes(4, "big") + b"\x00" * 100,
                                  atom(b"ftyp", b"M4A ") + (4).to_bytes(4, "big") + b"mdat" + b"x" * 100,
                                  atom(b"ftyp", b"M4A ") + (1).to_bytes(4, "big") + b"mdat" + (9).to_bytes(8, "big") +
                                  b"x" * 100)):
            p = os.path.join(d, f"bad{i}")
            with open(p, "wb") as f:
                f.write(body)
            self.assertEqual(phone.sound_id(p), "", i)

    def test_a_short_recording_keeps_the_version_the_phone_has(self):
        # (before the sound's end was known, its first 64 KB read on past it, into what's kept after it: a sound shorter
        # than that keeps that first part, or every page would let its saved sound go)
        import hashlib
        atom = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body
        sound = bytes(range(256)) * 117  # (under 64 KB)
        d = tempfile.mkdtemp()
        for i, (start, body) in enumerate((
                (20, b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"T" * 10 + sound + b"TAG" + b"x" * 125),
                (20, b"RIFF\x00\x00\x00\x00WAVE" + b"data" + len(sound).to_bytes(4, "little") + sound +
                 b"LIST" + (8).to_bytes(4, "little") + b"y" * 8),
                (20, atom(b"ftyp", b"M4A ") + atom(b"mdat", sound) + atom(b"moov", b"z" * 50)))):
            p = os.path.join(d, f"short{i}")
            with open(p, "wb") as f:
                f.write(body)
            with open(p, "rb") as f:  # (sound_id before the end was known, frozen here)
                f.seek(start)
                was = hashlib.sha256(f.read(phone.SOUND_READ)).hexdigest()[:16]
            self.assertEqual(phone.sound_id(p).split(".")[0], was, i)

    def test_tags_after_the_sound_are_not_the_sound(self):
        d = tempfile.mkdtemp()
        sound = bytes(range(256)) * 1000
        out = []
        for tail in (b"", b"TAG" + b"x" * 125, b"TAG" + b"y" * 125):
            p = os.path.join(d, "s.mp3")
            with open(p, "wb") as f:
                f.write(b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"T" * 10 + sound + tail)
            out.append(phone.sound_id(p))
        self.assertEqual(len(set(out)), 1)
