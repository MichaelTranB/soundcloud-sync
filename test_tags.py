#!/usr/bin/env python3
"""Your own tags (tags.py) and Smartlists (myplaylists.py): the store, a file that won't read, the filter's
OR-within-a-group / AND-across-groups, the page's calls, the rules, and the pages that show them."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import myplaylists as mp  # noqa: E402
import tags  # noqa: E402

NODE = shutil.which("node")
TRASH = os.path.expanduser("~/.Trash")


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="crate-tags-")

    def tearDown(self):
        shutil.move(self.d, os.path.join(TRASH, os.path.basename(self.d)))

    def tag(self, group, name):
        tid, err = tags.tag_add(self.d, group, name)
        self.assertIsNone(err)
        return tid


class Store(Temp):
    def test_starts_with_mood_set_and_venue(self):
        v = tags.view(self.d)
        self.assertEqual([g["name"] for g in v["groups"]], ["Mood", "Set", "Venue"])
        self.assertEqual(v["songs"], {})
        self.assertEqual(v["problem"], "")
        self.assertFalse(os.path.exists(os.path.join(self.d, tags.FILE)))  # (nothing written till a change)

    def test_groups_and_tags_made_renamed_deleted(self):
        g, err = tags.group_add(self.d, "  Crowd   size ")
        self.assertIsNone(err)
        self.assertEqual(tags.group_add(self.d, "crowd SIZE"), (None, "You already have a group called crowd SIZE."))
        self.assertEqual(tags.group_add(self.d, " "), (None, "Type a name for the group."))
        big = self.tag(g, "Big")
        self.assertEqual(tags.tag_add(self.d, g, "big"), (big, None))  # (the same name: that tag)
        small = self.tag(g, "Small")
        self.assertEqual(tags.tag_rename(self.d, small, "Big"), "Crowd size already has a tag called Big.")
        self.assertIsNone(tags.tag_rename(self.d, small, "Tiny"))
        self.assertIsNone(tags.group_rename(self.d, g, "Crowd"))
        self.assertEqual(tags.group_rename(self.d, g, "mood"), "You already have a group called mood.")
        v = tags.view(self.d)
        self.assertEqual([(x["name"], [t["name"] for t in x["tags"]]) for x in v["groups"]][-1], ("Crowd", ["Big", "Tiny"]))
        self.assertEqual(tags.put(self.d, ["k1", "k2"], add=[big, small]), (2, None))
        self.assertEqual(tags.tag_delete(self.d, small), 2)
        self.assertEqual(tags.view(self.d)["songs"], {"k1": [big], "k2": [big]})
        self.assertIsNone(tags.tag_delete(self.d, small))
        self.assertEqual(tags.group_delete(self.d, g), 2)
        self.assertEqual(tags.view(self.d)["songs"], {})  # (a song with no tags left is gone from the file)
        self.assertIsNone(tags.group_delete(self.d, g))

    def test_put_on_and_off_many_songs(self):
        dark, deep = self.tag("mood", "Dark"), self.tag("mood", "Deep")
        self.assertEqual(tags.put(self.d, ["a", "b", "a"], add=[dark]), (2, None))
        self.assertEqual(tags.put(self.d, ["a", "b"], add=[dark]), (0, None))  # (already on: nothing changed)
        self.assertEqual(tags.put(self.d, ["b"], add=[deep], remove=[dark]), (1, None))
        self.assertEqual(tags.view(self.d)["songs"], {"a": [dark], "b": [deep]})
        self.assertEqual(tags.put(self.d, ["a"], add=["gone"]), (None, "That tag is gone."))
        self.assertEqual([t["n"] for t in tags.view(self.d)["groups"][0]["tags"]], [1, 1])

    def test_a_put_that_cant_be_done_for_one_song_changes_none(self):
        many = [self.tag("set", f"T{i}") for i in range(tags.MAX_ON_SONG)]
        self.assertEqual(tags.put(self.d, ["file:s1"], add=many), (1, None))
        x = self.tag("venue", "X")
        before = tags.load(self.d)["songs"]
        self.assertEqual(tags.put(self.d, ["file:s0", "file:s1"], add=[x]),
                         (None, f"Up to {tags.MAX_ON_SONG} tags on a song. Nothing was changed."))
        self.assertEqual(tags.load(self.d)["songs"], before)  # (s0 was checked fine, and still isn't tagged)
        self.assertNotIn("file:s0", before)

    def test_half_a_character_pair_is_cleaned_and_a_failed_save_leaves_nothing(self):
        tid = self.tag("mood", "Dark\ud83d ")
        self.assertEqual(tags.tag_of(tags.load(self.d), tid)["name"], "Dark")
        g, err = tags.group_add(self.d, "\udc00Crowd")
        self.assertEqual(tags.load(self.d)["groups"][-1]["name"], "Crowd")
        with mock.patch.object(tags.os, "fsync", side_effect=OSError(28, "No space left on device")):
            got = tags.do(self.d, {"op": "tag", "group": "mood", "name": "Deep"}, set())
        self.assertEqual(got, (None, "Your tags couldn't be saved, so nothing was changed. Try again."))
        self.assertFalse(os.path.exists(os.path.join(self.d, tags.FILE + ".tmp")))
        self.assertEqual([t["name"] for t in tags.load(self.d)["groups"][0]["tags"]], ["Dark"])
        # (your playlists the same way)
        self.assertEqual(mp.clean_name("Warm\udc00 up"), "Warm up")
        with mock.patch.object(mp.os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.assertRaises(mp.Refused, mp.create, self.d, "Warm up", [])
        self.assertFalse(os.path.exists(os.path.join(self.d, mp.FILE + ".tmp")))
        self.assertEqual(mp.load(self.d)["lists"], [])

    def test_the_file_is_written_whole(self):
        tid = self.tag("set", "Peak")
        tags.put(self.d, ["https://soundcloud.com/a/b"], add=[tid])
        with open(os.path.join(self.d, tags.FILE), encoding="utf-8") as f:
            v = json.load(f)
        self.assertEqual(v["songs"], {"https://soundcloud.com/a/b": [tid]})
        self.assertFalse(os.path.exists(os.path.join(self.d, tags.FILE + ".tmp")))

    def test_a_tag_follows_its_song_to_a_new_key(self):
        tid = self.tag("mood", "Dark")
        other = self.tag("set", "Peak")
        tags.put(self.d, ["file:Old"], add=[tid])
        tags.put(self.d, ["file:New"], add=[other])
        tags.follow(self.d, {"file:Old": "file:New"})
        self.assertEqual(tags.view(self.d)["songs"], {"file:New": [other, tid]})

    def test_filter_or_in_a_group_and_across_groups(self):
        dark, deep, peak = self.tag("mood", "Dark"), self.tag("mood", "Deep"), self.tag("set", "Peak")
        v = tags.load(self.d)
        self.assertTrue(tags.matches(v, [], []))  # (nothing picked: every song)
        self.assertTrue(tags.matches(v, [deep], [dark, deep]))
        self.assertFalse(tags.matches(v, [deep], [dark, deep, peak]))
        self.assertTrue(tags.matches(v, [deep, peak], [dark, deep, peak]))
        self.assertFalse(tags.matches(v, [], [dark]))
        self.assertEqual(tags.names(v, [deep, peak, "gone"]), ["Mood: Deep", "Set: Peak"])


class Damaged(Temp):
    def bad(self):
        with open(os.path.join(self.d, tags.FILE), "wb") as f:
            f.write(b'{"groups": [ broken')

    def test_kept_and_every_change_refused(self):
        self.bad()
        v = tags.view(self.d)
        self.assertIn("Your tags file can't be read, so nothing was changed. A copy was kept as tags.json.damaged-", v["problem"])
        copies = [n for n in os.listdir(self.d) if n.startswith(tags.FILE + ".damaged-")]
        self.assertEqual(len(copies), 1)
        with open(os.path.join(self.d, copies[0]), "rb") as f:
            self.assertEqual(f.read(), b'{"groups": [ broken')
        with self.assertRaises(tags.Damaged):
            tags.group_add(self.d, "Crowd")
        with self.assertRaises(tags.Damaged):
            tags.put(self.d, ["a"], add=["x"])
        got, err = tags.do(self.d, {"op": "group", "name": "Crowd"}, set())
        self.assertIsNone(got)
        self.assertIn("can't be read", err)
        tags.follow(self.d, {"a": "b"})  # (quietly: the page says so)
        with open(os.path.join(self.d, tags.FILE), "rb") as f:
            self.assertEqual(f.read(), b'{"groups": [ broken')  # (never written over)

    def test_start_fresh_keeps_the_copy(self):
        self.bad()
        tags.view(self.d)
        self.assertEqual(tags.do(self.d, {"op": "fresh"}, set()), ({"say": "Started your tags fresh."}, None))
        self.assertEqual(tags.view(self.d)["problem"], "")
        self.assertEqual(len([n for n in os.listdir(self.d) if n.startswith(tags.FILE + ".damaged-")]), 1)
        self.assertEqual(tags.group_add(self.d, "Crowd")[1], None)
        self.assertIsNone(tags.fresh(self.d))  # (nothing wrong: nothing done)
        self.assertEqual(len(tags.view(self.d)["groups"]), 4)


class Do(Temp):
    def test_each_call(self):
        here = {"k1", "k2"}
        got, err = tags.do(self.d, {"op": "group", "name": "Crowd"}, here)
        self.assertEqual(got["say"], "Made Crowd.")
        g = got["made"]
        got, err = tags.do(self.d, {"op": "tag", "group": g, "name": "Big", "keys": ["k1", "gone"]}, here)
        self.assertEqual(got["say"], "Made Big. On 1 song.")
        big = got["made"]
        self.assertEqual(tags.do(self.d, {"op": "put", "keys": ["k1", "k2"], "add": [big]}, here)[0],
                         {"n": 1, "say": "Added Big to 2 songs."})
        self.assertEqual(tags.do(self.d, {"op": "put", "keys": ["k2"], "remove": [big]}, here)[0]["say"], "Took Big off 1 song.")
        self.assertEqual(tags.do(self.d, {"op": "put", "keys": ["nope"], "add": [big]}, here), (None, "Those songs aren't on your Mac any more."))
        self.assertEqual(tags.do(self.d, {"op": "put", "add": [big]}, here), (None, "Pick songs first."))
        self.assertEqual(tags.do(self.d, {"op": "count", "id": big}, here)[0], {"n": 1})
        self.assertEqual(tags.do(self.d, {"op": "count", "group": g}, here)[0], {"n": 1})
        self.assertEqual(tags.do(self.d, {"op": "tag-rename", "id": big, "name": "Huge"}, here)[0]["say"], "Renamed to Huge.")
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": big}, here)[0]["say"], "Deleted. 1 song lost it.")
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": big}, here), (None, "That tag is gone."))
        self.assertEqual(tags.do(self.d, {"op": "group-rename", "id": g, "name": "Room"}, here)[0]["say"], "Renamed to Room.")
        self.assertEqual(tags.do(self.d, {"op": "group-delete", "id": g}, here)[0]["say"], "Deleted.")
        self.assertEqual(tags.do(self.d, {"op": "what"}, here), (None, "bad request"))


class Endpoints(Temp):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        self.changed = []
        self.lib = [{"rel": "a.mp3", "key": "https://sc/a", "genres": ["House"], "bpm": 124, "musical_key": "Am", "mtime": time.time()},
                    {"rel": "b.mp3", "key": "file:b", "genres": ["Techno"], "bpm": 132, "musical_key": "8A", "mtime": time.time() - 90 * 86400}]
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.d),
                  mock.patch.object(app.dj, "library", lambda d, o: self.lib),
                  mock.patch.object(app, "dj_change", lambda *a: self.changed.append(a))):
            p.start()
            self.addCleanup(p.stop)

    def test_the_pages_tick_by_file_and_tags_go_by_key(self):
        dark = self.tag("mood", "Dark")
        got, err = self.app.tags_do({"op": "put", "files": ["a.mp3", "b.mp3", "gone.mp3"], "add": [dark]})
        self.assertIsNone(err)
        self.assertEqual(got["say"], "Added Dark to 2 songs.")
        self.assertEqual(got["tags"]["songs"], {"https://sc/a": [dark], "file:b": [dark]})
        got, err = self.app.tags_do({"op": "tag", "group": "set", "name": "Peak", "files": ["b.mp3"]})
        self.assertEqual(got["tags"]["songs"]["file:b"], [dark, got["made"]])
        self.assertEqual(self.changed, [])  # (no Smartlist goes by tags: nothing for the decks)
        self.assertEqual(self.app.tags_do([1]), (None, "bad request"))

    def test_a_tag_change_goes_to_the_decks_when_a_smartlist_uses_tags(self):
        dark = self.tag("mood", "Dark")
        got, err = self.app.my_lists_do({"op": "smart", "name": "Dark ones", "rules": {"rules": [{"f": "tag", "is": [dark]}]}})
        self.assertIsNone(err)
        self.changed.clear()
        self.app.tags_do({"op": "put", "files": ["a.mp3"], "add": [dark]})
        self.assertEqual(self.changed, [("list", 15)])
        self.assertEqual(self.app.my_lists_view()[0]["items"], [{"key": "a.mp3", "rel": "a.mp3"}])

    def test_the_library_is_read_again_only_when_it_changed(self):
        calls = []
        lib = lambda d, o: calls.append(1) or self.lib
        music = tempfile.mkdtemp(prefix="crate-music-")
        with mock.patch.object(self.app.dj, "library", lib), mock.patch.object(self.app, "OUT", music):
            got, err = self.app.my_lists_do({"op": "smart", "name": "House", "rules": {"rules": [{"f": "genre", "is": ["House"]}]}})
            self.assertIsNone(err)
            n = len(calls)
            self.assertEqual(n, 1)
            for _ in range(5):  # (the page's poll and each keystroke of the rules)
                self.assertEqual(self.app.my_lists_view()[0]["N"], 1)
                self.assertEqual(self.app.my_lists_do({"op": "preview", "rules": {"rules": [{"f": "genre", "is": ["House"]}]}})[0], {"n": 1})
            dark = self.tag("mood", "Dark")
            self.assertIsNone(self.app.tags_do({"op": "put", "files": ["a.mp3"], "add": [dark]})[1])
            self.assertEqual(len(calls), n)  # (your tags and playlists aren't what it reads)
            for name in (".smart-edits.lock", ".usb-copied.lock", "dj.log", "phone-seen.json", ".x.tmp"):
                with open(os.path.join(self.d, name), "a") as f:  # (locks, logs and notes the app writes all the time)
                    f.write("x")
                self.app.my_lists_view()
            self.assertEqual(len(calls), n)
            with open(os.path.join(self.d, "safety-ok.tsv"), "w") as f:
                f.write("a.mp3\n")
            self.app.my_lists_view()
            self.assertEqual(len(calls), n + 1)
            self.app._kept_lib["at"] -= 61
            self.app.my_lists_view()
            self.assertEqual(len(calls), n + 2)  # (and never more than a minute old)
            os.mkdir(os.path.join(music, "New folder"))
            self.app.my_lists_view()
            self.assertEqual(len(calls), n + 3)

    def test_a_song_just_added_is_read_before_it_is_refused(self):
        dark = self.tag("mood", "Dark")
        self.app.library_kept()
        self.lib = self.lib + [{"rel": "new.mp3", "key": "file:new", "genres": [], "bpm": 0, "musical_key": "", "mtime": time.time()}]
        got, err = self.app.tags_do({"op": "put", "files": ["new.mp3"], "add": [dark]})
        self.assertIsNone(err)
        self.assertEqual(got["tags"]["songs"], {"file:new": [dark]})
        got, err = self.app.tags_do({"op": "put", "keys": ["file:new", "file:gone"], "add": [dark]})
        self.assertIsNone(err)  # (one read again; a song that isn't anywhere is left out as before)

    def test_what_the_cache_watches_is_what_the_library_reads(self):
        code = """
import os, sys, tempfile
sys.path.insert(0, %r)
os.environ["VOLUMES"] = tempfile.mkdtemp(prefix="crate-vol-")
import dj
d, src = tempfile.mkdtemp(prefix="crate-lib-"), tempfile.mkdtemp(prefix="crate-src-")
os.makedirs(os.path.join(src, "House"))
open(os.path.join(src, "House", "a - b.mp3"), "wb").write(b"\\0" * 100)
seen = set()
def hook(ev, args):
    if ev == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.fsdecode(args[0])
        if p.startswith(d + os.sep):
            seen.add(os.path.relpath(p, d))
sys.addaudithook(hook)
for _ in range(4):  # (each file it reads, made empty, may lead it to read another)
    before = set(seen)
    dj.library(d, src)
    for p in list(seen):
        if not os.path.exists(os.path.join(d, p)):
            os.makedirs(os.path.dirname(os.path.join(d, p)), exist_ok=True)
            open(os.path.join(d, p), "w").close()
    if seen == before:
        break
print(sorted(seen))
""" % HERE
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        read = eval(r.stdout.strip().splitlines()[-1])
        self.assertGreater(len(read), 5)
        self.assertEqual(sorted(x for x in read if not x.endswith(".lock")), sorted(set(self.app.LIBRARY_READS) & set(read)))
        self.assertEqual(set(read) - set(self.app.LIBRARY_READS), {x for x in read if x.endswith(".lock")})

    def test_a_save_that_fails_says_so_plainly(self):
        with mock.patch.object(mp.os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.app.my_lists_do({"op": "create", "name": "Warm up", "keys": []}),
                             (None, "Your playlists couldn't be saved, so nothing was changed. Try again."))

    def test_the_phone_gets_tag_ids_and_their_names_once(self):
        dark = self.tag("mood", "Dark")
        tags.put(self.d, ["https://sc/a"], add=[dark])
        lib = [dict(s, title="", artist="", playlist="", lists=[]) for s in self.lib]
        with mock.patch.object(self.app.dj, "library", lambda *a: lib), \
                mock.patch.object(self.app.smartedit, "view", lambda *a: {"songs": {}}), \
                mock.patch.object(self.app.phone, "reviewed", lambda *a: {}), mock.patch.object(self.app, "sound_v", lambda s: ""):
            rows = self.app.phone_songs()["songs"]
        self.assertEqual([(r.get("ti"), "tg" in r) for r in rows], [([dark], False), (None, False)])
        self.assertIn('names = tags.name_map(tags.load(DIR))', read("app.py"))  # (the Mac's own /api/dj/playlists)
        self.assertEqual(tags.name_map(tags.load(self.d)), {dark: "Mood: Dark"})

    def test_smartlists_through_the_playlists_call(self):
        got, err = self.app.my_lists_do({"op": "smart", "name": "", "rules": {"rules": [{"f": "genre", "is": ["house"]}]}})
        self.assertIsNone(err)
        sid = got["made"]
        self.assertEqual(got["name"], "New smartlist")
        p = got["lists"][0]
        self.assertTrue(p["smart"])
        self.assertEqual((p["N"], p["items"]), (1, [{"key": "a.mp3", "rel": "a.mp3"}]))
        for op in ("add", "remove", "move"):
            self.assertEqual(self.app.my_lists_do({"op": op, "id": sid, "keys": ["b.mp3"]}), (None, "A smartlist fills itself from its rules."))
        self.assertEqual(self.app.my_lists_do({"op": "preview", "rules": {"match": "any", "rules": [
            {"f": "genre", "is": ["House"]}, {"f": "bpm", "min": 130, "max": 135}]}})[0], {"n": 2})
        self.assertEqual(self.app.my_lists_do({"op": "preview", "rules": {"rules": []}}), (None, "Add a rule first."))
        got, err = self.app.my_lists_do({"op": "rules", "id": sid, "rules": {"rules": [{"f": "key", "is": ["8A"]}]}})
        self.assertIsNone(err)
        self.assertEqual([i["rel"] for i in got["lists"][0]["items"]], ["a.mp3", "b.mp3"])  # (Am is 8A; newest first)
        self.assertEqual(self.app.my_lists_do({"op": "rename", "id": sid, "name": "Eights"})[0]["name"], "Eights")
        # the decks: in My playlists, by name, with the songs its rules pick
        with mock.patch.object(self.app.dj, "playlists", lambda *a, **k: [("House", [{"rel": "a.mp3"}])]):
            out = self.app.deck_lists()
        self.assertEqual(out[0], {"name": "House", "files": ["a.mp3"]})  # (the decks' own, as they were)
        self.assertEqual([(l["name"], l["files"]) for l in out if l.get("mine")], [("My playlists / Eights", ["a.mp3", "b.mp3"])])
        self.assertEqual(self.app.my_lists_do({"op": "rules", "id": "nope", "rules": {"rules": [{"f": "key", "is": ["8A"]}]}}),
                         (None, "That smartlist is gone."))
        self.assertEqual(self.app.my_lists_do({"op": "delete", "id": sid})[0]["lists"], [])


class Rules(Temp):
    def songs(self):
        now = time.time()
        return [
            {"rel": "new.mp3", "key": "k-new", "genres": ["House"], "bpm": 124.0, "musical_key": "Am", "mtime": now - 86400, "lists": ["Friday"]},
            {"rel": "old.mp3", "key": "k-old", "genres": ["Tech House", "House"], "bpm": 128.04, "musical_key": "10A", "mtime": now - 400 * 86400, "playlist": "Liked"},
            {"rel": "dnb.mp3", "key": "k-dnb", "genres": ["Drum & Bass"], "bpm": 174.0, "musical_key": "Fm", "mtime": now - 10 * 86400},
        ]

    def rels(self, rules):
        clean, err = mp.clean_rules(rules)
        self.assertIsNone(err, rules)
        return mp.smart_rels(clean, mp._smart_ctx(self.d, mp.load(self.d), self.songs()))

    def test_checked_as_sent(self):
        bad = [({}, "Add a rule first."), ({"rules": [{"f": "rating"}]}, "That rule isn't one The Crate knows."),
               ({"rules": [{"f": "bpm"}]}, "Type a BPM range."), ({"rules": [{"f": "added", "days": 0}]}, "Type how many days."),
               ({"rules": [{"f": "genre", "is": [" "]}]}, "Pick a genre."), ({"rules": [{"f": "key", "is": ["H#"]}]}, "Pick a key."),
               ({"rules": [{"f": "list", "is": ["x:nope"]}]}, "Pick a playlist."),
               ({"rules": [{"f": "genre", "is": ["A"]}] * 21}, "Up to 20 rules.")]
        for raw, why in bad:
            self.assertEqual(mp.clean_rules(raw), (None, why), raw)
        got, _ = mp.clean_rules({"match": "any", "rules": [{"f": "bpm", "min": "130", "max": 120}, {"f": "key", "is": ["am", "Am", "8a"], "not": 1}]})
        self.assertEqual(got, {"match": "any", "rules": [{"f": "bpm", "min": 120.0, "max": 130.0}, {"f": "key", "is": ["8A"], "not": True}]})

    def test_each_kind_of_rule(self):
        self.assertEqual(self.rels({"rules": [{"f": "genre", "is": ["house"]}]}), ["new.mp3", "old.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "genre", "is": ["House"], "not": True}]}), ["dnb.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "bpm", "min": 120, "max": 128}]}), ["new.mp3", "old.mp3"])  # (128.04 rounds in)
        self.assertEqual(self.rels({"rules": [{"f": "bpm", "min": 170}]}), ["dnb.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "key", "is": ["8A", "Fm"]}]}), ["new.mp3", "dnb.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "added", "days": 30}]}), ["new.mp3", "dnb.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "added", "days": 30, "not": True}]}), ["old.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "list", "is": ["p:Friday", "p:Liked"]}]}), ["new.mp3", "old.mp3"])
        mine, _ = mp.create(self.d, "Warm up", ["dnb.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "list", "is": ["m:" + mine["id"]]}]}), ["dnb.mp3"])
        self.assertEqual(self.rels({"match": "all", "rules": [{"f": "genre", "is": ["House"]}, {"f": "added", "days": 30}]}), ["new.mp3"])
        self.assertEqual(self.rels({"match": "any", "rules": [{"f": "genre", "is": ["Drum & Bass"]}, {"f": "key", "is": ["10A"]}]}), ["dnb.mp3", "old.mp3"])

    def test_tag_rules_or_in_a_group_and_across(self):
        dark, deep, peak = self.tag("mood", "Dark"), self.tag("mood", "Deep"), self.tag("set", "Peak")
        tags.put(self.d, ["k-new"], add=[dark, peak])
        tags.put(self.d, ["k-old"], add=[deep])
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [dark, deep]}]}), ["new.mp3", "old.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [dark, deep, peak]}]}), ["new.mp3"])
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [dark], "not": True}]}), ["dnb.mp3", "old.mp3"])
        tags.tag_delete(self.d, deep)
        tags.tag_delete(self.d, peak)
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [deep]}]}), [])  # (a deleted tag picks nothing,
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [deep], "not": True}]}), [])  # its "is not" too)
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [deep, peak, dark]}]}), [])  # (one gone: none, never more)
        self.assertEqual(self.rels({"rules": [{"f": "tag", "is": [dark]}]}), ["new.mp3"])
        self.assertEqual(mp.smart_create(self.d, "x", {"rules": [{"f": "tag", "is": ["t"]}]}), (None, "That tag is gone."))
        self.assertEqual(mp.smart_create(self.d, "x", {"rules": [{"f": "tag", "is": ["t", dark]}]}), (None, "That tag is gone."))
        self.assertEqual(mp.smart_create(self.d, "x", {"rules": [{"f": "tag", "is": [dark, "ffffffffff"]}]}),
                         (None, "That tag is gone."))  # (every unknown one refused, never quietly dropped)
        p, err = mp.smart_create(self.d, "x", {"rules": [{"f": "tag", "is": [dark]}]})
        self.assertEqual(p["rules"]["rules"][0]["is"], [dark])
        self.assertEqual(mp.smart_set(self.d, p["id"], {"rules": [{"f": "tag", "is": [deep]}]}), "That tag is gone.")
        self.assertEqual(mp.preview(self.d, {"rules": [{"f": "tag", "is": [deep], "not": True}]}, self.songs()), (None, "That tag is gone."))
        self.assertTrue(mp.uses_tags(self.d))

    def test_any_way_a_key_is_written(self):
        for k, want in [("Am", "8A"), ("am", "8A"), ("AM", "8A"), ("A Minor", "8A"), ("a minor", "8A"), ("Amin", "8A"),
                        ("8a", "8A"), ("08A", "8A"), ("8A", "8A"), ("1m", "8A"), ("1d", "8B"), ("8m", "3A"), ("8d", "3B"),
                        ("12m", "7A"), ("6m", "1A"), ("C", "8B"), ("c major", "8B"), ("Bb major", "6B"), ("Ebmaj", "5B"),
                        ("bbm", "3A"), ("G#m", "1A"), ("Db minor", "12A"), ("F♯m", "11A"), ("H", ""), ("Am7", ""), ("13A", ""), ("", "")]:
            self.assertEqual(mp.wheel(k), want, k)
        self.assertEqual(mp.clean_rules({"rules": [{"f": "key", "is": ["a minor", "1m", "AM"]}]})[0]["rules"][0]["is"], ["8A"])

    def test_bpm_counts_half_and_double_time(self):
        now = time.time()
        songs = [{"rel": f"{b}.mp3", "key": f"k{b}", "bpm": b, "mtime": now - b} for b in (70, 140, 280, 100, 68)]
        ctx = mp._smart_ctx(self.d, mp.load(self.d), songs)
        pick = lambda r: sorted(mp.smart_rels(mp.clean_rules({"rules": [r]})[0], ctx), key=lambda x: int(x[:-4]))
        self.assertEqual(pick({"f": "bpm", "min": 138, "max": 142}), ["70.mp3", "140.mp3", "280.mp3"])
        self.assertEqual(pick({"f": "bpm", "min": 138}), ["140.mp3", "280.mp3"])
        self.assertEqual(pick({"f": "bpm", "min": 136, "max": 138}), ["68.mp3"])  # (68 is 136 doubled)  # (an open end: as read)

    def test_a_smartlist_is_never_a_list_you_add_to(self):
        p, err = mp.smart_create(self.d, "Fresh", {"rules": [{"f": "added", "days": 30}]})
        self.assertIsNone(err)
        self.assertIsNone(mp.add(self.d, p["id"], ["old.mp3"]))
        self.assertIsNone(mp.remove(self.d, p["id"], ["new.mp3"]))
        self.assertIsNone(mp.move(self.d, p["id"], ["new.mp3"]))
        self.assertTrue(mp.is_smart(self.d, p["id"]))
        self.assertEqual(mp.deck(self.d, self.songs()), [(p["id"], "Fresh", ["new.mp3", "dnb.mp3"])])
        self.assertEqual(mp.deck(self.d), [])  # (no library given: left out, never written empty)
        v = mp.view(self.d, self.songs())[0]
        self.assertEqual((v["smart"], v["N"], v["rules"]["rules"][0]["days"]), (True, 2, 30))

    def test_the_decks_are_given_the_library(self):
        dj = read("dj.py")
        self.assertIn("myplaylists.deck(dir, songs)", dj)
        self.assertNotIn("/api/dj/rebuild", read("tags.js") + read("smartlists.js"))


class DeletedTags(Temp):
    """A tag a Smartlist goes by never goes from under it: "is not Dark" never becomes every song (the review's
    repro), and a Smartlist never grows from a few songs to the whole library."""
    def songs(self):
        return [{"rel": f"s{i}.mp3", "key": f"file:s{i}", "genres": ["House"], "bpm": 124, "musical_key": "Am",
                 "mtime": time.time() - i, "playlist": "", "lists": []} for i in range(5)]

    def deck(self):
        return {name: rels for _, name, rels in mp.deck(self.d, self.songs())}

    def test_not_dark_never_becomes_every_song(self):
        dark, deep = self.tag("mood", "Dark"), self.tag("mood", "Deep")
        tags.put(self.d, ["file:s0"], add=[dark])
        p, err = mp.smart_create(self.d, "Not dark", {"rules": [{"f": "tag", "is": [dark], "not": True}]})
        self.assertIsNone(err)
        before = self.deck()["Not dark"]
        self.assertEqual(before, ["s1.mp3", "s2.mp3", "s3.mp3", "s4.mp3"])
        # the delete is refused, naming the Smartlist; nothing changed
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": dark}, set()),
                         (None, "Not dark goes by Dark. Change its rules first."))
        self.assertEqual(tags.do(self.d, {"op": "group-delete", "id": "mood"}, set()),
                         (None, "Not dark goes by tags in Mood. Change its rules first."))
        mp.smart_create(self.d, "Dark too", {"rules": [{"f": "tag", "is": [dark]}]})
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": dark}, set()),
                         (None, "Dark too and 1 other smartlist go by Dark. Change their rules first."))
        self.assertEqual(tags.load(self.d)["songs"], {"file:s0": [dark]})
        self.assertEqual(self.deck()["Not dark"], before)
        # a tag it names beside another of the same group can go: what it picks is the same, and the rule tidied
        self.assertIsNone(mp.smart_set(self.d, p["id"], {"rules": [{"f": "tag", "is": [dark, deep], "not": True}]}))
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": deep}, set())[0]["say"], "Deleted.")
        self.assertEqual(mp.find(mp.load(self.d), p["id"])["rules"]["rules"][0]["is"], [dark])
        self.assertEqual(self.deck()["Not dark"], before)

    def test_tags_started_fresh_or_edited_by_hand_pick_nothing(self):
        dark = self.tag("mood", "Dark")
        tags.put(self.d, ["file:s0"], add=[dark])
        p, _ = mp.smart_create(self.d, "Not dark", {"rules": [{"f": "tag", "is": [dark], "not": True}]})
        mp.smart_create(self.d, "Fresh", {"rules": [{"f": "added", "days": 30}]})
        before = self.deck()
        self.assertEqual(len(before["Not dark"]), 4)
        with open(os.path.join(self.d, tags.FILE), "w") as f:  # (a damaged file, then Start fresh)
            f.write("{")
        self.assertEqual(tags.do(self.d, {"op": "fresh"}, set())[0]["say"], "Started your tags fresh.")
        got = self.deck()
        self.assertEqual(got["Not dark"], before["Not dark"])  # (what the decks had: never all 5, never none)
        self.assertEqual(len(got["Fresh"]), 5)  # (a Smartlist with no tag rule is as it was)
        v = {x["name"]: x for x in mp.view(self.d, self.songs())}
        self.assertEqual((v["Not dark"]["N"], v["Not dark"]["state"], v["Not dark"]["error"]),
                         (0, "error", "A tag in its rules is gone. Edit its rules."))
        self.assertEqual((v["Fresh"]["state"], v["Fresh"]["error"]), ("", ""))
        self.assertEqual(mp.find(mp.load(self.d), p["id"])["rules"]["rules"][0]["is"], [dark])  # (your rules, kept)


class NeverGrows(Temp):
    """Every rule that names something (a tag, one of your playlists, a playlist songs came from, a genre) and every
    way that thing can go: the Smartlist keeps its songs, picks none (with the error chip), or the change is refused.
    It never picks more songs than it did ("Playlist is not Warmup" with no Warmup would be the whole library)."""
    came = "SC Set"

    def songs(self):
        return [{"rel": f"s{i}.mp3", "key": f"file:s{i}", "genres": ["House"] if i < 2 else ["Techno"], "bpm": 124,
                 "musical_key": "Am", "mtime": time.time() - i, "playlist": self.came if i < 2 else "",
                 "lists": ["Friday"] if i == 2 else []} for i in range(6)]

    def deck(self):
        return {name: rels for _, name, rels in mp.deck(self.d, self.songs())}

    def view(self):
        return {x["name"]: x for x in mp.view(self.d, self.songs())}

    def never_more(self, before):
        after = self.deck()
        for name, rels in before.items():
            self.assertLessEqual(set(after.get(name, [])), set(rels), name)
        return after

    def smart(self, name, *rules):
        p, err = mp.smart_create(self.d, name, {"rules": list(rules)})
        self.assertIsNone(err, rules)
        return p

    def test_not_warmup_with_warmup_deleted(self):  # (the review's repro)
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3", "s1.mp3"])
        self.smart("Not warmup", {"f": "list", "is": ["m:" + w["id"]], "not": True})
        before = self.deck()
        self.assertEqual(before["Not warmup"], ["s2.mp3", "s3.mp3", "s4.mp3", "s5.mp3"])
        with self.assertRaises(mp.Refused) as e:
            mp.delete(self.d, w["id"])
        self.assertEqual(str(e.exception), "Not warmup goes by Warmup. Change its rules first.")
        self.smart("Warmup only", {"f": "list", "is": ["m:" + w["id"]]})
        with self.assertRaises(mp.Refused) as e:
            mp.delete(self.d, w["id"])
        self.assertEqual(str(e.exception), "Warmup only and 1 other smartlist go by Warmup. Change their rules first.")
        self.assertIsNotNone(mp.find(mp.load(self.d), w["id"]))
        self.never_more(before)
        with mp._edit(self.d) as v:  # (taken out by hand: the decks keep what they had, the page says why)
            v["lists"] = [p for p in v["lists"] if p["id"] != w["id"]]
        self.assertEqual(self.never_more(before)["Not warmup"], before["Not warmup"])
        got = self.view()["Not warmup"]
        self.assertEqual((got["N"], got["state"], got["error"]), (0, "error", "A playlist in its rules is gone. Edit its rules."))

    def test_the_phone_and_the_cloud_are_refused_the_same(self):
        import app
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3"])
        self.smart("Not warmup", {"f": "list", "is": ["m:" + w["id"]], "not": True})
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "dj_change", lambda *a: None):
            self.assertEqual(app.my_lists_do({"op": "delete", "id": w["id"]}),
                             (None, "Not warmup goes by Warmup. Change its rules first."))
            self.assertEqual(app.my_lists_do({"op": "smart", "name": "x", "rules": {"rules": [{"f": "list", "is": ["m:ffffff"]}]}}),
                             (None, "That playlist is gone."))
        self.assertIsNotNone(mp.find(mp.load(self.d), w["id"]))

    def test_one_of_several_playlists_goes(self):
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3"])
        c, _ = mp.create(self.d, "Closing", ["s1.mp3"])
        e, _ = mp.create(self.d, "Empty", [])
        a = self.smart("Either", {"f": "list", "is": ["m:" + w["id"], "m:" + c["id"]]})
        self.smart("Neither", {"f": "list", "is": ["m:" + e["id"], "m:" + c["id"]], "not": True})
        before = self.deck()
        self.assertTrue(mp.delete(self.d, w["id"]))  # ("is": the other one still says what it picks)
        self.assertEqual(mp.find(mp.load(self.d), a["id"])["rules"]["rules"][0]["is"], ["m:" + c["id"]])
        self.assertTrue(mp.delete(self.d, e["id"]))  # ("is not" an empty one: the same songs)
        after = self.never_more(before)
        self.assertEqual((after["Either"], after["Neither"]), (["s1.mp3"], before["Neither"]))
        self.smart("Not these", {"f": "list", "is": ["m:" + c["id"], "p:Friday"], "not": True})
        with self.assertRaises(mp.Refused):  # ("is not" one with songs: those songs would join it)
            mp.delete(self.d, c["id"])
        self.never_more(before)

    def test_a_playlist_whose_other_one_is_gone_cant_be_deleted(self):  # (the third review's repro)
        gym, _ = mp.create(self.d, "Gym", ["s0.mp3", "s3.mp3"])
        self.smart("Gym mix", {"f": "list", "is": ["m:" + gym["id"], "p:Gone list"]})
        ng = self.smart("Not gym", {"f": "list", "is": ["m:" + gym["id"], "p:Gone list"], "not": True})
        before = self.deck()
        self.assertEqual(before["Gym mix"], ["s0.mp3", "s3.mp3"])
        self.assertNotIn("Not gym", before)  # (broken since it was made: never given to the decks, never all songs)
        for songs in (self.songs(), None):  # (the library not given: a playlist songs came from counts as gone)
            with self.assertRaises(mp.Refused) as e:
                mp.delete(self.d, gym["id"], songs)
            self.assertEqual(str(e.exception), "Not gym and 1 other smartlist go by Gym. Change their rules first.")
        self.assertIsNotNone(mp.find(mp.load(self.d), gym["id"]))
        self.assertEqual(self.deck(), before)
        self.assertEqual(self.view()["Gym mix"]["state"], "")
        self.came = "Gone list"  # (a playlist songs came from: the rule still names something here)
        mp.delete(self.d, ng["id"])
        self.assertTrue(mp.delete(self.d, gym["id"], self.songs()))
        self.assertEqual(self.deck()["Gym mix"], ["s0.mp3", "s1.mp3"])

    def test_a_broken_smartlist_keeps_what_the_decks_had(self):  # (the third review: never none, never every song)
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3", "s1.mp3"])
        on = self.smart("Warmup only", {"f": "list", "is": ["m:" + w["id"]]})
        off = self.smart("Not warmup", {"f": "list", "is": ["m:" + w["id"]], "not": True})
        note = os.path.join(self.d, mp.ON_DECKS)
        mp.deck(self.d, self.songs(), remember=False)  # (the page's look notes nothing)
        self.assertFalse(os.path.exists(note))
        before = self.deck()
        self.assertEqual((before["Warmup only"], len(before["Not warmup"])), (["s0.mp3", "s1.mp3"], 4))
        with mp._edit(self.d) as v:  # (Warmup taken out by hand: both broken)
            v["lists"] = [p for p in v["lists"] if p["id"] != w["id"]]
        for _ in range(2):
            self.assertEqual(self.deck(), {n: r for n, r in before.items() if n != "Warmup"})
        v = self.view()  # (the page still shows the error chip and its fix)
        self.assertEqual([(v[n]["N"], v[n]["state"], v[n]["error"]) for n in ("Warmup only", "Not warmup")],
                         [(0, "error", mp.LIST_GONE)] * 2)
        left = [s for s in self.songs() if s["rel"] != "s1.mp3"]  # (a song gone from the library goes from it too)
        self.assertEqual({n: r for _, n, r in mp.deck(self.d, left)}["Warmup only"], ["s0.mp3"])
        with open(note, "w") as f:  # (what the decks had can't be read: the decks' run stops, as for a damaged file)
            f.write("{")
        with self.assertRaises(mp.Damaged) as e:
            self.deck()
        self.assertIn("left as they are", str(e.exception))
        self.assertEqual(mp.deck(self.d, self.songs(), remember=False), [])  # (the page's look: never them)
        self.assertEqual(self.view()["Warmup only"]["state"], "error")
        for p in (on, off):  # (fixed: their rules again, and noted)
            self.assertIsNone(mp.smart_set(self.d, p["id"], {"rules": [{"f": "added", "days": 30}]}))
        with mock.patch.object(mp.os, "replace", side_effect=OSError("full")):  # (the note can't be saved: stops)
            with self.assertRaises(mp.Refused):
                self.deck()
        self.assertEqual([x for x in os.listdir(self.d) if x.endswith(".tmp")], [])
        got = self.deck()
        with open(note) as f:
            self.assertEqual(json.load(f), {on["id"]: got["Warmup only"], off["id"]: got["Not warmup"]})
        self.assertIn("smartlists-on-decks.json\n", read(".gitignore"))

    def test_a_short_read_never_cuts_what_the_decks_had(self):  # (the fourth review's probe: [a, b] -> [a] -> [])
        import ledger
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3", "s1.mp3"])
        on = self.smart("Warmup only", {"f": "list", "is": ["m:" + w["id"]]})
        self.assertEqual(self.deck()["Warmup only"], ["s0.mp3", "s1.mp3"])
        with mp._edit(self.d) as v:  # (Warmup taken out by hand: broken)
            v["lists"] = [p for p in v["lists"] if p["id"] != w["id"]]

        def noted():
            with open(os.path.join(self.d, mp.ON_DECKS)) as f:
                return json.load(f)[on["id"]]
        short = [s for s in self.songs() if s["rel"] != "s1.mp3"]
        self.assertEqual({n: r for _, n, r in mp.deck(self.d, short)}["Warmup only"], ["s0.mp3"])
        self.assertEqual(noted(), ["s0.mp3", "s1.mp3"])  # (one short reading of the library never cuts it for good)
        none = [s for s in self.songs() if s["rel"] not in ("s0.mp3", "s1.mp3")]
        got = [x for x in mp.deck(self.d, none) if x[1] == "Warmup only"]
        self.assertEqual(got, [(ledger.KEEP + on["id"], "Warmup only", [])])  # (never written empty)
        rec = {"ids": {on["id"]: "Warmup only"}}
        self.assertEqual(ledger.mine(rec, [("Warmup only", ["k0", "k1"])], got), ([("Warmup only", ["k0", "k1"])], [], []))
        self.assertEqual(noted(), ["s0.mp3", "s1.mp3"])
        self.assertEqual(self.deck()["Warmup only"], ["s0.mp3", "s1.mp3"])  # (all back: all of it again)

    def test_the_phone_gets_one_button_that_does_the_fix(self):  # (the third review)
        import app
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3"])
        c, _ = mp.create(self.d, "Closing", ["s1.mp3"])
        nt = self.smart("Not these", {"f": "list", "is": ["m:" + w["id"], "m:" + c["id"]], "not": True})
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "dj_change", lambda *a: None), \
                mock.patch.object(app, "library_kept", self.songs):
            self.assertEqual(app.my_lists_do({"op": "delete", "id": w["id"]}),
                             ({"fix": "Take it out of Not these's rules and delete"},
                              "Not these goes by Warmup. Change its rules first."))
            self.assertIsNotNone(mp.find(mp.load(self.d), w["id"]))  # (the refusal changes nothing)
            got, err = app.my_lists_do({"op": "delete", "id": w["id"], "untangle": True})  # (the button)
            self.assertIsNone(err)
            v = mp.load(self.d)
            self.assertIsNone(mp.find(v, w["id"]))
            self.assertEqual(mp.find(v, nt["id"])["rules"]["rules"][0]["is"], ["m:" + c["id"]])  # (it loses that one)
            self.smart("Closing only", {"f": "list", "is": ["m:" + c["id"]]})
            for untangle in (False, True):  # (it would leave a rule with nothing: refused, no button)
                self.assertEqual(app.my_lists_do({"op": "delete", "id": c["id"], "untangle": untangle}),
                                 (None, "Closing only and 1 other smartlist go by Closing. Change their rules first."))
            self.assertIsNotNone(mp.find(mp.load(self.d), c["id"]))
        self.assertEqual(read("app.py").count('self.send(400, {**(got or {}), "error": err}) if err else'), 2)
        ph = read("m.html")
        part = ph[ph.index("// My playlists"):]
        self.assertIn('class="go" data-fix="${esc(p.id)}">${esc(fix.label)}</button>', part)  # (red, one button)
        self.assertIn("if (e.status && e.data && e.data.fix) { fix = {id, why: e.message, label: e.data.fix};", part)
        self.assertIn("if (b.dataset.fix) { b.disabled = true; return del(b.dataset.fix, true); }", part)
        self.assertIn("untangle ? {op: 'delete', id, untangle} : {op: 'delete', id}", part)
        self.assertIn("button.go { background: var(--hot);", ph)

    def test_playlists_that_cant_be_read_refuse_a_delete(self):  # (never let through unchecked)
        dark = self.tag("mood", "Dark")
        self.smart("Not dark", {"f": "tag", "is": [dark], "not": True})
        with open(os.path.join(self.d, mp.FILE), "w") as f:
            f.write("{")
        for op in ({"op": "tag-delete", "id": dark}, {"op": "group-delete", "id": "mood"}):
            self.assertEqual(tags.do(self.d, op, set()), (None, "Can't check your Smartlists right now. Try again."))
        self.assertEqual(tags.tag_of(tags.load(self.d), dark)["name"], "Dark")
        self.assertEqual(mp.goes_by_genre(self.d, ["House"]), mp.CANT_CHECK)  # (a genre taken off or merged)
        self.assertEqual(mp.goes_by_genre(self.d, []), mp.CANT_CHECK)  # (renamed: its new name goes into their rules)
        with mock.patch.object(mp, "_edit", side_effect=mp.Refused("busy")):  # (can't be held still: the same)
            self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": dark}, set())[1], mp.CANT_CHECK)
        self.assertEqual(tags.tag_of(tags.load(self.d), dark)["name"], "Dark")

    def test_a_playlist_that_isnt_one_is_never_saved_into_rules(self):
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3"])
        f = self.smart("Fresh", {"f": "added", "days": 30})
        for bad, why in ((["m:ffffffffff"], "That playlist is gone."), (["m:" + f["id"]], "A smartlist can't go by a smartlist.")):
            rules = {"rules": [{"f": "list", "is": bad, "not": True}]}
            self.assertEqual(mp.smart_create(self.d, "x", rules), (None, why))
            self.assertEqual(mp.smart_set(self.d, f["id"], rules), why)
            self.assertEqual(mp.preview(self.d, rules, self.songs()), (None, why))
        self.assertEqual(mp.smart_set(self.d, f["id"], {"rules": [{"f": "list", "is": ["m:" + w["id"]]}]}), None)
        self.assertEqual(self.deck()["Fresh"], ["s0.mp3"])
        with mp._edit(self.d) as v:  # (Warmup made a Smartlist by hand: no longer a playlist it can go by)
            mp.find(v, w["id"])["rules"] = {"match": "all", "rules": [{"f": "added", "days": 1}]}
        self.assertEqual(self.deck()["Fresh"], ["s0.mp3"])  # (what the decks had)
        self.assertEqual(self.view()["Fresh"]["error"], mp.LIST_GONE)

    def test_a_playlist_songs_came_from_taken_off_or_renamed(self):
        self.smart("Not SC", {"f": "list", "is": ["p:SC Set"], "not": True})
        self.smart("SC", {"f": "list", "is": ["p:SC Set"]})
        self.smart("SC or Friday", {"f": "list", "is": ["p:SC Set", "p:Friday"]})
        self.smart("Neither", {"f": "list", "is": ["p:SC Set", "p:Friday"], "not": True})
        before = self.deck()
        self.assertEqual(before["Not SC"], ["s2.mp3", "s3.mp3", "s4.mp3", "s5.mp3"])
        for now in ("", "SC Set (2)"):  # (a re-import took it off; SoundCloud renamed it)
            self.came = now
            after = self.never_more(before)
            self.assertEqual((after["Not SC"], after["SC"], after["Neither"]),
                             (before["Not SC"], before["SC"], before["Neither"]))  # (what the decks had)
            self.assertEqual(after["SC or Friday"], ["s2.mp3"])
            self.assertEqual(self.view()["Not SC"]["error"], mp.LIST_GONE)

    def test_a_renamed_playlist_picks_the_same(self):
        w, _ = mp.create(self.d, "Warmup", ["s0.mp3"])
        self.smart("Not warmup", {"f": "list", "is": ["m:" + w["id"]], "not": True})
        before = self.deck()
        self.assertEqual(mp.rename(self.d, w["id"], "Warm up"), "Warm up")
        self.assertEqual(self.deck()["Not warmup"], before["Not warmup"])
        self.assertEqual(self.view()["Not warmup"]["state"], "")

    def test_tags_any_way_they_go(self):
        dark, deep, peak = self.tag("mood", "Dark"), self.tag("mood", "Deep"), self.tag("set", "Peak")
        tags.put(self.d, ["file:s0"], add=[dark])
        tags.put(self.d, ["file:s1"], add=[deep])
        self.smart("Not dark or deep", {"f": "tag", "is": [dark, deep], "not": True})
        self.smart("Dark and peak", {"f": "tag", "is": [dark]}, {"f": "tag", "is": [peak]})
        before = self.deck()
        # a tag beside another of its group, on a song: "is not" would gain that song, so refused
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": deep}, set()),
                         (None, "Not dark or deep goes by Deep. Change its rules first."))
        self.assertEqual(tags.do(self.d, {"op": "tag-delete", "id": peak}, set()),
                         (None, "Dark and peak goes by Peak. Change its rules first."))
        self.assertEqual(tags.do(self.d, {"op": "group-delete", "id": "set"}, set()),
                         (None, "Dark and peak goes by tags in Set. Change its rules first."))
        self.never_more(before)
        with open(os.path.join(self.d, tags.FILE)) as f:
            raw = json.load(f)
        for how in ("a tag taken out by hand", "a song's tags not a list", "the file gone", "the file damaged"):
            v = json.loads(json.dumps(raw))
            if how == "a tag taken out by hand":
                for g in v["groups"]:
                    g["tags"] = [t for t in g["tags"] if t["id"] != deep]
            elif how == "a song's tags not a list":
                v["songs"]["file:s0"] = dark
            path = os.path.join(self.d, tags.FILE)
            if how == "the file gone":
                shutil.move(path, os.path.join(TRASH, os.path.basename(self.d) + "-tags.json"))
            else:
                with open(path, "w") as f:
                    f.write("{" if how == "the file damaged" else json.dumps(v))
            after = self.never_more(before)
            self.assertEqual(after["Not dark or deep"], before["Not dark or deep"], how)  # (what the decks had)
            self.assertEqual(self.view()["Not dark or deep"]["state"], "error", how)
            with open(path, "w") as f:
                json.dump(raw, f)
        self.assertEqual(self.deck(), before)

    def test_a_damaged_song_entry_is_damage_not_dropped(self):
        dark = self.tag("mood", "Dark")
        with open(os.path.join(self.d, tags.FILE)) as f:
            v = json.load(f)
        v["songs"] = {"file:s0": [dark], "file:s1": "Dark"}
        with open(os.path.join(self.d, tags.FILE), "w") as f:
            json.dump(v, f)
        self.assertTrue(tags.load(self.d)["damaged"])
        self.assertTrue(tags.view(self.d)["problem"])
        self.assertEqual(tags.do(self.d, {"op": "put", "keys": ["file:s2"], "add": [dark]}, {"file:s2"})[0], None)

    def test_a_genre_rename_that_cant_be_saved_changes_nothing(self):  # (the fourth review)
        import app, genres, layout
        self.smart("Not house", {"f": "genre", "is": ["House"], "not": True})
        layout.save(self.d, other=["House"])  # (not EDM)
        before, edm, g0 = self.deck(), layout.load(self.d)["other"], genres.load(self.d)
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "dj_change", lambda *a: None):
            with mock.patch.object(mp, "_save", side_effect=mp.Refused("Your playlists couldn't be saved, so nothing "
                                                                        "was changed. Try again.")):
                self.assertEqual(app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"}),
                                 "Your playlists couldn't be saved, so nothing was changed. Try again.")
            self.assertEqual(genres.load(self.d), g0)
            with mock.patch.object(genres, "save", side_effect=OSError("full")):  # (the genres can't be: rules back)
                with self.assertRaises(OSError):
                    app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"})
            self.assertEqual(genres.load(self.d), g0)
        self.assertEqual(mp.load(self.d)["lists"][0]["rules"]["rules"][0]["is"], ["House"])
        self.assertEqual(layout.load(self.d)["other"], edm)
        self.assertEqual(self.deck(), before)  # ("is not House" never picks every song)

    def test_genres_renamed_merged_or_taken_off(self):
        import app, genres
        self.smart("Not house", {"f": "genre", "is": ["House"], "not": True})
        before = self.deck()
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "dj_change", lambda *a: None):
            self.assertEqual(app.dj_post("/api/dj/list", {"remove": "House"}),
                             "Not house goes by House. Change its rules first.")
            self.assertEqual(app.dj_post("/api/dj/list", {"rename": "House", "to": "Techno"}),
                             "Not house goes by House. Change its rules first.")  # (a merge)
            self.assertIn("House", genres.load(self.d)["list"])
            self.smart("Techno", {"f": "genre", "is": ["techno"]})
            self.assertEqual(app.dj_post("/api/dj/list", {"rename": "Trance", "to": "Techno"}),
                             "Techno goes by Techno. Change its rules first.")  # (merged into: it would gain songs)
            mp.delete(self.d, mp.load(self.d)["lists"][0]["id"])
            self.assertIsNone(app.dj_post("/api/dj/list", {"rename": "House", "to": "Deep House"}))
        self.assertEqual([p["rules"]["rules"][0]["is"] for p in mp.load(self.d)["lists"]], [["Deep House"]])
        self.assertIn("Deep House", genres.load(self.d)["list"])
        songs = [dict(s, genres=["Deep House" if g == "House" else g for g in s["genres"]]) for s in self.songs()]
        self.assertEqual({n: r for _, n, r in mp.deck(self.d, songs)}, before)


def run(code):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1200:]
    return json.loads(r.stdout.strip().splitlines()[-1])


STUB = """
const window = globalThis; const sent = []; const fired = [];
const node = () => ({ append() {}, appendChild() {}, setAttribute() {}, replaceChildren() {}, classList: { add() {} }, style: {}, dataset: {} });
globalThis.document = { createElement: () => node(), head: node(), activeElement: null };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.dispatchEvent = e => fired.push(e.type); globalThis.CustomEvent = function (type, o) { this.type = type; this.detail = o && o.detail; };
globalThis.requestAnimationFrame = () => {};
"""


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    def test_tags_filter_menu_and_ticked_songs(self):
        got = run(STUB + """
const V = { groups: [{ id: 'mood', name: 'Mood', tags: [{ id: 'd', name: 'Dark' }, { id: 'p', name: 'Deep' }] },
                     { id: 'set', name: 'Set', tags: [{ id: 'k', name: 'Peak' }] }, { id: 'venue', name: 'Venue', tags: [] }],
            songs: { A: ['d', 'k'], B: ['p'] }, problem: '' };
globalThis.fetch = async (url, o) => { sent.push([url, JSON.parse(o.body)]); return { ok: true, json: async () => ({ say: 'Added Dark to 2 songs.', tags: V }) }; };
%s
crateTags.set(V);
crateTags.hook({ songs: () => [{ file: 'a.mp3', key: 'A' }, { file: 'b.mp3', key: 'B' }] });
const A = { key: 'A' }, B = { key: 'B' }, C = { key: 'C' };
const all = [crateTags.match(A), crateTags.match(C)];
(async () => {
  const one = await crateTags.pick(['a.mp3']);
  const said = []; const both = await crateTags.pick(['a.mp3', 'b.mp3'], t => said.push(t));
  await both[1].run();
  console.log(JSON.stringify([all, crateTags.menu(['a.mp3']).label, one.map(x => x === '-' ? '-' : x.note ? 'note:' + x.note : x.label),
    both.map(x => x === '-' ? '-' : x.note ? 'note:' + x.note : x.label), sent, fired, crateTags.names(A)]));
})();
""" % read("tags.js"))
        self.assertEqual(got[0], [True, True])  # (nothing picked: every song)
        self.assertEqual(got[1], "Tags ▸")
        self.assertEqual(got[2], ["note:Mood", "✓ Dark", "Deep", "note:Set", "✓ Peak", "-", "New tag…"])
        self.assertEqual(got[3], ["note:Mood", "Dark", "Deep", "note:Set", "Peak", "-", "New tag…"])  # (✓ only where all have it)
        self.assertEqual(got[4], [["/api/tags", {"op": "put", "files": ["a.mp3", "b.mp3"], "add": ["d"]}]])
        self.assertEqual(got[5], ["cratetags"])
        self.assertEqual(got[6], [["Mood", "Dark"], ["Set", "Peak"]])

    def test_a_song_key_in_another_unicode_form_finds_its_tags(self):
        got = run(STUB + """
const V = { groups: [{ id: 'mood', name: 'Mood', tags: [{ id: 'd', name: 'Dark' }] }], songs: { 'file:Beyonc\\u00e9': ['d'] }, problem: '' };
%s
crateTags.set(V);
crateTags.hook({ songs: () => [{ file: 'Beyonce\\u0301.mp3', key: 'file:Beyonce\\u0301' }] });
(async () => {
  const p = await crateTags.pick(['Beyonce\\u0301.mp3']);
  console.log(JSON.stringify([crateTags.names({ key: 'file:Beyonce\\u0301' }), p.map(x => x === '-' ? '-' : x.note || x.label)]));
})();
""" % read("tags.js"))
        self.assertEqual(got[0], [["Mood", "Dark"]])
        self.assertIn("✓ Dark", got[1])

    def test_the_filter_is_or_in_a_group_and_across_groups(self):
        got = run(STUB + """
const V = { groups: [{ id: 'mood', name: 'Mood', tags: [{ id: 'd', name: 'Dark' }, { id: 'p', name: 'Deep' }] },
                     { id: 'set', name: 'Set', tags: [{ id: 'k', name: 'Peak' }] }], songs: { A: ['d', 'k'], B: ['p'], C: ['k'] } };
let on = '["d","p"]';
globalThis.localStorage = { getItem: () => on, setItem(k, v) { on = v; } };
%s
crateTags.set(V);
const m = () => ['A', 'B', 'C'].filter(k => crateTags.match({ key: k }));
const one = m();
console.log(JSON.stringify([one, crateTags.picked]));
""" % read("tags.js"))
        self.assertEqual(got[0], ["A", "B"])
        self.assertEqual(sorted(got[1]), ["d", "p"])

    def test_the_smartlist_line_in_a_few_words(self):
        got = run(STUB + """
%s
const ctx = { songs: () => [{ genres: ['House'], lists: ['Friday'] }] };
console.log(JSON.stringify([crateSmart.sum({ match: 'all', rules: [{ f: 'genre', is: ['House'], not: false }, { f: 'bpm', min: 120, max: 128 }] }, ctx),
  crateSmart.sum({ match: 'any', rules: [{ f: 'added', days: 30 }, { f: 'list', is: ['p:Friday'], not: true }, { f: 'bpm', min: 170, max: null }] }, ctx)]));
""" % read("smartlists.js"))
        self.assertEqual(got[0], "Genre is House · BPM 120 to 128")
        self.assertEqual(got[1], "Added in the last 30 days · or Playlist is not Friday · or BPM 170 and up")

    def test_a_refusal_naming_a_smartlist_has_an_edit_rules_button(self):
        page = read("dj.html")
        fn = page[page.index("function smartFix(e) {"):page.index("if (window.crateSmart) $('smartNew')")]
        got = run(STUB + """
window.myLists = { now: [{ id: 'a', name: 'Dark', smart: true }, { id: 'b', name: 'Dark too', smart: true }, { id: 'c', name: 'Warmup' }] };
window.crateSmart = {}; const opened = []; function mineSmart(p) { opened.push(p.id); }
%s
const e1 = smartFix(new Error('Dark too and 1 other smartlist go by Dark. Change their rules first.'));
const e2 = smartFix(new Error('Dark goes by Peak. Change its rules first.'));
const e3 = smartFix(new Error('Warmup goes by Peak. Change its rules first.')), e4 = smartFix(new Error('That tag is gone.'));
e1.fix.run(); e2.fix.run();
globalThis.fetch = async () => ({ ok: false, json: async () => ({ error: 'Dark goes by Peak. Change its rules first.' }) });
%s
crateTags.hook({ songs: () => [], fix: smartFix });
crateTags.change({ op: 'tag-delete', id: 'p' }).catch(e => {
  console.log(JSON.stringify([e1.fix.label, !!e3.fix, !!e4.fix, opened, e.message, e.fix && e.fix.label]));
});
""" % (fn, read("tags.js")))
        self.assertEqual(got, ["Edit rules", False, False, ["b", "a"], "Dark goes by Peak. Change its rules first.", "Edit rules"])

    def test_add_to_playlist_never_offers_a_smartlist(self):
        got = run("""
const window = globalThis; globalThis.dispatchEvent = () => {}; globalThis.CustomEvent = function () {};
const lists = [{ id: 'p1', name: 'Warm up', n: 3 }, { id: 's1', name: 'Fresh', n: 9, smart: true }];
globalThis.fetch = async () => ({ ok: true, json: async () => ({ lists }) });
%s
myLists.pick(['a.mp3']).then(sub => console.log(JSON.stringify(sub.map(x => x === '-' ? '-' : x && x.label))));
""" % read("mylists.js"))
        self.assertEqual(got, ["Warm up", "-", "New playlist…"])


class Wiring(unittest.TestCase):
    def test_the_library_manager(self):
        page = read("dj.html")
        for s in ('<script src="/tags.js"></script>', '<script src="/smartlists.js"></script>', 'id="tagBar"',
                  'id="bulkTags"', 'id="smartNew">New smartlist</button>', 'id="smartEd"'):
            self.assertIn(s, page)
        self.assertLess(page.index('/mylists.js'), page.index('/tags.js'))
        deck = page[page.index("const deckItems = song =>"):].split("\n")[0]
        self.assertIn("tagItem(song)", deck)
        menu = page[page.index("function menu(song)"):page.index("function row(song)")]
        self.assertIn("tagItem(song),", menu)
        self.assertIn("crateTags.chips(song)", page[page.index("function row(song)"):page.index("function row(song)") + 900])
        self.assertIn("tg.match(s)", page)  # (the bar filters the list)
        self.assertIn("crateTags.pick(on.filter", page)  # (the ticked songs, all at once)
        mine = page[page.index("function mineDraw(all)"):page.index("function mineDragging(")]
        self.assertIn("!p.smart && el('button', { className: 'x'", mine)  # (no × in a Smartlist)
        self.assertIn("if (!p.smart) { sl.draggable = true;", mine)
        self.assertIn("'Edit rules'", mine)
        # the chip that says a Smartlist is broken, and a refusal naming one, each have the one button that fixes it
        self.assertIn("p.smart && p.state === 'error' && window.crateSmart && el('button', { className: 'mlFix', textContent: 'Edit rules', onclick: () => mineSmart(p) })", mine)
        self.assertIn("e => { throw smartFix(e); }", mine)  # (Delete playlist)
        self.assertIn("crateTags.hook({ songs: () => (S && S.songs) || [], fix: smartFix });", page)  # (tag and group delete)
        self.assertIn("toast(why, true, (stHeld(e) || smartFix(e) || {}).fix)", page)  # (a genre taken off or merged; Set it up)
        menu = read("songmenu.js")
        self.assertIn("e.fix && mk('button', { type: 'button', className: 'fix', textContent: e.fix.label", menu)
        css = page[page.index(".mineList .mlFix {"):].split("\n")[0] + page[page.index(".toast button.tFix"):].split("\n")[0] + \
            menu[menu.index(".songmenu button.fix"):].split("\n")[0]
        for c in ("green", "orange", "--ok", "--warn", "#3d6b3a"):
            self.assertNotIn(c, css)  # (the error's own colour only)
        self.assertIn("var(--bad", css)
        for name in ("/tags.js", "/smartlists.js"):
            self.assertIn('"%s"' % name, read("app.py"))

    def test_the_cue_editor_and_the_phone(self):
        cue, phone = read("cueplaylist.js"), read("m.html")
        self.assertIn("window.crateTags.menu([s.file], say)", cue)
        self.assertIn("const these = adding ? all.filter(p => !p.smart) : all;", phone)  # (never Add to a Smartlist)
        self.assertIn("p.smart ? '' : `<button type=\"button\" class=\"x\" data-out", phone)
        self.assertIn("if (f.startsWith('tg:'))", phone)
        self.assertIn("${tagChips(s)}", phone)
        self.assertIn("tagNames = d.tags && typeof d.tags === 'object' ? d.tags : {};", phone)  # (names once, by id)
        self.assertIn("const tagsOf = s => s.tg || (s.ti || []).map(i => tagNames[i]).filter(Boolean);", phone)

    def test_compact_with_no_explainers(self):
        js = read("tags.js") + read("smartlists.js")
        for word in ("orange", "<p>", "help"):
            self.assertNotIn(word, js.lower())
        page = read("dj.html")
        part = page[page.index('<b>Tags</b>'):page.index('<b>My playlists</b>')]
        self.assertNotIn("<p", part)  # (the bar itself: no paragraph above it)


if __name__ == "__main__":
    unittest.main()
