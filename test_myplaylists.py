"""My playlists (myplaylists.py): the store, a playlist made from a link (its order, the songs on the way joining
at their place), the decks' "My playlists" folder (ledger.mine, Engine, Serato: The Crate's own playlists untouched)
and the page's endpoints and menus. Temp folders only.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_myplaylists"""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import engine, ledger, myplaylists as mp  # noqa: E402
import test_handmade as th  # noqa: E402

NODE = shutil.which("node")


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="crate-mine-")
        self.src = os.path.join(self.d, "music")
        os.makedirs(self.src)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)  # (its own temp folder: nothing is left behind, in the Trash or anywhere)

    def put(self, rel):
        p = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x")
        return rel


class Store(Temp):
    def test_make_rename_delete_and_order(self):
        a, _ = mp.create(self.d, "Warm up", ["a.mp3", "b.mp3", "a.mp3"])
        b, _ = mp.create(self.d, "warm UP")  # (the same name, case aside)
        self.assertEqual(b["name"], "warm UP (2)")
        self.assertEqual([p["name"] for p in mp.view(self.d)], ["warm UP (2)", "Warm up"])  # (a new one on top)
        self.assertEqual(mp.view(self.d)[1]["items"], [{"key": "a.mp3", "rel": "a.mp3"}, {"key": "b.mp3", "rel": "b.mp3"}])
        self.assertEqual(mp.rename(self.d, b["id"], "  Peak \n time "), "Peak time")
        self.assertEqual(mp.rename(self.d, b["id"], "Warm up"), "Warm up (2)")  # (taken: kept as typed, plus (2))
        self.assertIsNone(mp.rename(self.d, b["id"], "   "))  # (no name: nothing changes)
        self.assertIsNone(mp.rename(self.d, "nope", "X"))
        self.assertEqual(mp.order(self.d, [a["id"]]), [a["id"], b["id"]])
        self.assertTrue(mp.delete(self.d, a["id"]))
        self.assertFalse(mp.delete(self.d, a["id"]))
        self.assertEqual([p["name"] for p in mp.view(self.d)], ["Warm up (2)"])

    def test_a_name_too_long_is_cut_not_lost(self):
        p, _ = mp.create(self.d, "x" * 200)
        self.assertEqual(p["name"], "x" * mp.NAME_MAX)
        q, _ = mp.create(self.d, "x" * 200)
        self.assertEqual(len(q["name"]), mp.NAME_MAX)
        self.assertTrue(q["name"].endswith(" (2)"))

    def test_add_remove_and_move_songs(self):
        p, _ = mp.create(self.d, "Set")
        self.assertEqual(mp.add(self.d, p["id"], ["a.mp3", "b.mp3"]), 2)
        self.assertEqual(mp.add(self.d, p["id"], ["b.mp3", "c.mp3"]), 1)  # (each song once)
        self.assertTrue(mp.move(self.d, p["id"], ["c.mp3", "a.mp3"]))
        self.assertEqual(mp.deck(self.d), [(p["id"], "Set", ["c.mp3", "a.mp3", "b.mp3"])])
        self.assertEqual(mp.remove(self.d, p["id"], ["a.mp3"]), 1)
        self.assertEqual(mp.deck(self.d)[0][2], ["c.mp3", "b.mp3"])
        self.assertIsNone(mp.add(self.d, "nope", ["a.mp3"]))

    def test_a_broken_file_is_kept_and_never_written_over(self):
        path = os.path.join(self.d, mp.FILE)
        with open(path, "w") as f:
            f.write("{not json")
        self.assertEqual(mp.view(self.d), [])
        with self.assertRaises(mp.Damaged) as e:
            mp.create(self.d, "Fresh")
        self.assertIn("can't be read", str(e.exception))
        with open(path) as f:
            self.assertEqual(f.read(), "{not json")  # (refused: never written over)
        kept = [f for f in os.listdir(self.d) if f.startswith(mp.FILE + ".damaged-")]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.d, kept[0])) as f:
            self.assertEqual(f.read(), "{not json")
        self.assertIn(kept[0], mp.problem(self.d))
        with self.assertRaises(mp.Damaged):  # (the decks never take it as no playlists)
            mp.deck(self.d)
        os.replace(os.path.join(self.d, kept[0]), os.path.join(self.d, "old.json"))
        with open(path, "w") as f:
            f.write("[]")  # (not a record either)
        with self.assertRaises(mp.Damaged):
            mp.rename(self.d, "x", "y")

    def test_saved_through_a_synced_temp_file(self):
        synced = []
        real = os.fsync
        with mock.patch.object(mp.os, "fsync", lambda fd: (synced.append(fd), real(fd))):
            mp.create(self.d, "Set")
        self.assertTrue(synced)
        self.assertEqual(mp.problem(self.d), "")
        self.assertFalse(os.path.exists(os.path.join(self.d, mp.FILE + ".tmp")))

SPOTIFY = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"


class FromALink(Temp):
    def setUp(self):
        super().setUp()
        self.songs = [{"rel": self.put("Artist One - Song One.mp3"), "artist": "", "title": ""},
                      {"rel": self.put("x/three.aiff"), "artist": "Artist Three", "title": "Song Three"}]
        self.tracks = [{"artist": "Artist Two", "title": "Song Two", "link": "https://open.spotify.com/track/2", "secs": 200},
                       {"artist": "Artist One", "title": "Song One", "link": "https://open.spotify.com/track/1"},
                       {"artist": "Artist Three, Someone", "title": "Song Three", "link": "https://open.spotify.com/track/3"}]

    def bring(self):
        p, err = mp.start(self.d, SPOTIFY)
        self.assertIsNone(err)
        self.assertEqual(p["name"], "Spotify playlist")
        read = lambda url, d: {"title": "Friday", "tracks": self.tracks}
        with mock.patch("playlists.got", lambda d: set()):
            return mp.bring(self.d, self.src, p["id"], self.songs, read=read)

    def test_its_order_with_the_songs_on_the_way_in_place(self):
        got = self.bring()
        self.assertEqual(got["name"], "Friday")  # (the playlist's own title)
        self.assertEqual(got["state"], "done")
        self.assertEqual([i.get("rel") or i["title"] for i in got["items"]],
                         ["Song Two", "Artist One - Song One.mp3", "x/three.aiff"])
        self.assertEqual((got["n"], got["N"], got["coming"]), (2, 3, 1))
        with open(os.path.join(self.d, "to-buy.tsv"), encoding="utf-8") as f:
            self.assertIn("https://open.spotify.com/track/2", f.read())  # (on the list to get, the usual way)

    def test_the_song_on_the_way_joins_at_its_place_when_it_lands(self):
        p = self.bring()
        rel = self.put("From Soulseek/Artist Two - Song Two.aiff")
        with open(os.path.join(self.d, "soulseek.tsv"), "w", encoding="utf-8") as f:
            f.write(f"https://open.spotify.com/track/2\tArtist Two - Song Two\t{os.path.join(self.src, rel)}\n")
        self.assertGreater(mp.fill(self.d, self.src, self.songs + [{"rel": rel}]), 0)
        self.assertEqual(mp.deck(self.d)[0][2], [rel, "Artist One - Song One.mp3", "x/three.aiff"])
        self.assertEqual(mp.fill(self.d, self.src, self.songs + [{"rel": rel}]), 0)  # (once)

    def test_a_renamed_import_keeps_your_name(self):
        p, _ = mp.start(self.d, SPOTIFY)
        mp.rename(self.d, p["id"], "Mine")
        with mock.patch("playlists.got", lambda d: set()):
            got = mp.bring(self.d, self.src, p["id"], self.songs, read=lambda url, d: {"title": "Friday", "tracks": self.tracks})
        self.assertEqual(got["name"], "Mine")

    def test_a_bad_link_or_an_empty_page(self):
        self.assertEqual(mp.start(self.d, "hello")[0], None)
        self.assertIn("one song", mp.start(self.d, "https://soundcloud.com/someone/a-song")[1])
        p, _ = mp.start(self.d, SPOTIFY)
        got = mp.bring(self.d, self.src, p["id"], self.songs, read=lambda url, d: {"tracks": []})
        self.assertEqual(got["state"], "error")
        self.assertTrue(got["error"])
        self.assertEqual(mp.start(self.d, SPOTIFY)[0]["id"] != p["id"], True)  # (a failed one is tried anew)


class Ledger(unittest.TestCase):
    """ledger.mine: the decks' copy of your playlists follows the page; a list there The Crate never made stays.
    ledger.put_mine: and a song you took out of one there stays out."""
    def put(self, rec, deck, yours, **more):
        """A run on `deck` ({list: [keys]}, in one folder): what mine_due() said just before, of a copy."""
        make = lambda name: deck.setdefault("at", name) and 1
        look = dict(tops=lambda: {1: deck["at"]} if "at" in deck else {},
                    lists=lambda i: [(n, ks) for n, ks in deck.items() if n != "at"])

        def fill(i, final, gone, renames):
            for n in [n for n in deck if n != "at"]:
                deck.pop(n)
            deck.update(final)
        due = ledger.mine_due(json.loads(json.dumps(rec)), yours, (), **look, **more)
        ledger.put_mine(rec, yours, (), make=make, rename=None, drop=None, fill=fill, **look, **more)
        json.dumps(rec)  # (it can be kept)
        return due

    def test_a_song_you_took_out_when_its_row_is_another_now(self):
        rec, deck = {}, {}
        self.assertTrue(self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])]))
        self.assertFalse(self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])]))
        deck["Warm up"] = ["1", "3"]
        self.assertFalse(self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])]))
        # the same song twice there: 2 is 7 from now on (still out), 3 is 8 (not a song you took out)
        self.assertTrue(self.put(rec, deck, [("p1", "Warm up", [1, 7, 8])], swap={2: 7, 3: 8}))
        self.assertEqual(deck["Warm up"], ["1", "8"])
        self.assertFalse(self.put(rec, deck, [("p1", "Warm up", [1, 7, 8])]))
        self.assertEqual(deck["Warm up"], ["1", "8"])

    def test_a_song_you_took_out_while_its_file_was_away(self):
        rec, deck = {}, {}
        self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])])
        self.put(rec, deck, [("p1", "Warm up", [1])], hold=[2, 3])  # (their rows wait for their files)
        self.assertEqual(deck["Warm up"], ["1", "2", "3"])
        deck["Warm up"] = ["1", "3"]
        self.put(rec, deck, [("p1", "Warm up", [1])], hold=[2, 3])
        self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])])  # (both files are there again)
        self.assertEqual(deck["Warm up"], ["1", "3"])

    def test_a_song_you_took_out_of_a_list_kept_as_it_is(self):
        rec, deck, kept = {}, {}, [(ledger.KEEP + "p1", "Warm up", [])]
        self.put(rec, deck, [("p1", "Warm up", [1, 2])])
        deck["Warm up"] = ["2"]
        self.assertFalse(self.put(rec, deck, kept))
        self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])])
        self.assertEqual(deck["Warm up"], ["2", "3"])
        self.assertFalse(self.put(rec, deck, kept))
        self.put(rec, deck, [("p1", "Warm up", [1, 2, 3])])
        self.assertEqual(deck["Warm up"], ["2", "3"])

    def test_a_list_you_deleted_there_is_made_again(self):
        rec, deck = {}, {}
        self.put(rec, deck, [("p1", "Warm up", [1, 2]), ("p2", "Later", [1])])
        deck.pop("Later")  # (none of its songs was taken out)
        self.put(rec, deck, [("p1", "Warm up", [1, 2]), ("p2", "Later", [1])])
        self.assertEqual(deck["Later"], ["1"])

    def test_made_renamed_and_deleted(self):
        rec = {}
        final, gone, ren = ledger.mine(rec, [], [("p1", "Warm up", [1, 2])])
        self.assertEqual((final, gone, ren), ([("Warm up", ["1", "2"])], [], []))
        final, gone, ren = ledger.mine(rec, [("Warm up", ["1", "2"]), ("His", ["3"])], [("p1", "Opening", [2])])
        self.assertEqual(ren, [("Warm up", "Opening")])
        self.assertEqual(final, [("Opening", ["2"]), ("His", ["3"])])
        final, gone, ren = ledger.mine(rec, final, [])
        self.assertEqual((final, gone), ([("His", ["3"])], ["Opening"]))

    def test_a_list_you_made_there_is_never_stripped(self):
        rec = {"ids": {"p1": "c1"}}
        cur = [("c1", ["1"]), ("u1", ["2"]), ("u2", ["3", "4"])]
        for _ in range(3):  # (run after run)
            final, gone, ren = ledger.mine(rec, cur, [("p1", "c1", [1])])
            self.assertEqual(final, [("c1", ["1"]), ("u1", ["2"]), ("u2", ["3", "4"])])
            cur = final
        final, gone, ren = ledger.mine(rec, cur, [])  # (you delete yours in The Crate: only it goes)
        self.assertEqual((final, gone), ([("u1", ["2"]), ("u2", ["3", "4"])], ["c1"]))

    def test_a_name_of_yours_there_is_never_taken(self):
        rec = {}
        final, gone, ren = ledger.mine(rec, [("Warm up", ["9"])], [("p1", "warm up", [1])])
        self.assertEqual(final, [("warm up (2)", ["1"]), ("Warm up", ["9"])])
        self.assertEqual(gone, [])
        final, gone, ren = ledger.mine(rec, final, [])
        self.assertEqual((final, gone), ([("Warm up", ["9"])], ["warm up (2)"]))

    def test_a_list_kept_as_it_is(self):  # (the fourth review: a Smartlist that can't be worked out this run)
        rec = {"ids": {"p1": "Warm up", "p2": "Closing"}}
        cur = [("Warm up", ["2", "1"]), ("Closing", ["3"]), ("His", ["9"])]
        wanted = [("p3", "warm up", [4]), (ledger.KEEP + "p1", "Renamed", []), ("p2", "Closing", [3])]
        for _ in range(2):  # (its songs, its name, its place: never deleted, never emptied)
            final, gone, ren = ledger.mine(rec, cur, wanted)
            self.assertEqual((final, gone, ren), ([("warm up (2)", ["4"]), ("Warm up", ["2", "1"]), ("Closing", ["3"]),
                                                  ("His", ["9"])], [], []))
            self.assertEqual(rec["ids"]["p1"], "Warm up")
            cur = final
        final, gone, ren = ledger.mine(rec, cur, [("p1", "Warm up", [1])])  # (worked out again: it follows the page)
        self.assertEqual((final, gone), ([("Warm up", ["1"]), ("His", ["9"])], ["warm up (2)", "Closing"]))
        rec = {}  # (a deck without it: none is made there, and no folder for it)
        self.assertEqual(ledger.mine(rec, [], [(ledger.KEEP + "p1", "Warm up", [])]), ([], [], []))
        self.assertEqual(rec["ids"], {})
        self.assertFalse(ledger.makes([(ledger.KEEP + "p1", "Warm up", [])]))
        self.assertTrue(ledger.makes([(ledger.KEEP + "p1", "Warm up", []), ("p2", "Closing", [])]))

    def test_the_folder_is_only_the_one_the_crate_made(self):
        rec = {}
        self.assertEqual(ledger.mine_folder(rec, {7: "The Crate"}), (None, "My playlists"))
        self.assertEqual(ledger.mine_folder(rec, {5: "my playlists"}), (None, "My playlists (The Crate)"))
        self.assertEqual(ledger.mine_folder(rec, {5: "My playlists", 6: "My playlists (The Crate)"}),
                         (None, "My playlists (The Crate 2)"))
        ledger.mine_made(rec, 9, "My playlists (The Crate)")
        self.assertEqual(ledger.mine_folder(rec, {5: "My playlists", 9: "My playlists (The Crate)"}),
                         (9, "My playlists (The Crate)"))
        self.assertEqual(ledger.mine_folder(rec, {"9": "Renamed"}), ("9", "Renamed"))  # (by its id, not its name)


class EngineMine(th.Base):
    def setUp(self):
        super().setUp()
        self.db = engine.db_path(self.usb)
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        con.executescript(th.ENGINE)
        con.close()
        self.backups = os.path.join(self.dir, "dj-backups")
        self.s = {r: th.song(r, g) for r, g in (("a.mp3", "House"), ("b.mp3", "House"), ("c.mp3", "Techno"))}
        for n, r in enumerate(self.s, 1):
            self.put(r, n)

    q, members, titles = th.EngineHand.q, th.EngineHand.members, th.EngineHand.titles

    def write(self, rels, mine):
        songs = [self.s[r] for r in rels]
        lists = [("All songs", songs), ("House", [s for s in songs if "House" in s["genres"]])]
        return engine.write(self.usb, songs, lists, self.backups, mine=mine)

    def own(self):
        got = self.q("SELECT id FROM Playlist WHERE title=? AND parentListId=0", ledger.MINE)
        return got[0][0] if got else None

    def test_only_the_my_playlists_folder(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        self.assertIsNone(self.own())  # (no playlists of yours: no folder)
        crate = self.titles()
        self.write(rels, [("p1", "Warm up", ["c.mp3", "a.mp3"])])
        self.assertEqual(self.members("Warm up", self.own()), ["c.mp3", "a.mp3"])
        self.assertEqual(self.titles(), crate)
        lid = self.q("SELECT id FROM Playlist WHERE title='Warm up'")[0][0]
        self.write(rels, [("p1", "Opening", ["a.mp3"])])
        self.assertEqual(self.q("SELECT id FROM Playlist WHERE title='Opening'")[0][0], lid)  # (renamed, not remade)
        self.assertEqual(self.members("Opening", self.own()), ["a.mp3"])
        self.write(rels, [])
        self.assertEqual(self.q("SELECT id FROM Playlist WHERE parentListId=?", self.own()), [])
        self.assertEqual(self.titles(), crate)
        self.assertEqual(self.members("House"), ["a.mp3", "b.mp3"])

    his, add, tid = th.EngineHand.his, th.EngineHand.add, th.EngineHand.tid

    def test_a_broken_smartlist_whose_note_is_lost_stays_on_the_deck(self):  # (the fourth review's probe)
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        lib = [dict(self.s[r], key="file:" + r, mtime=time.time(), bpm=124, musical_key="Am", playlist="", lists=[])
               for r in rels]
        w, _ = mp.create(self.dir, "Warmup", ["c.mp3", "a.mp3"])
        on, _ = mp.smart_create(self.dir, "Warmup only", {"rules": [{"f": "list", "is": ["m:" + w["id"]]}]})
        self.write(rels, mp.deck(self.dir, lib))
        had = self.members("Warmup only", self.own())
        self.assertEqual(sorted(had), ["a.mp3", "c.mp3"])
        note = os.path.join(self.dir, mp.ON_DECKS)
        shutil.move(note, os.path.join(self.tmp, "lost.json"))  # (the note lost)
        x, _ = mp.create(self.dir, "Closing", ["b.mp3"])
        never, _ = mp.smart_create(self.dir, "Closing only", {"rules": [{"f": "list", "is": ["m:" + x["id"]]}]})
        with mp._edit(self.dir) as v:  # (both lists taken out by hand: both Smartlists broken)
            v["lists"] = [p for p in v["lists"] if p["id"] not in (w["id"], x["id"])]
        for _ in range(2):
            out = mp.deck(self.dir, lib)
            self.assertNotIn(never["id"], {i[len(ledger.KEEP):] if i.startswith(ledger.KEEP) else i for i, _, _ in out})
            self.write(rels, out)
            self.assertEqual(self.members("Warmup only", self.own()), had)  # (never deleted, exactly as it was)
            self.assertEqual(self.q("SELECT title FROM Playlist WHERE parentListId=?", self.own()), [("Warmup only",)])
        self.assertEqual(mp.deck(self.dir, lib, remember=False), [])  # (the page's look)

    def test_a_folder_of_yours_with_that_name_is_never_touched(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('My playlists', 0, 1, 0, 0, 1)")
        his_top = self.own()
        self.his("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES ('Warm up', ?, 1, 0, 0, 1)", his_top)
        self.add("Warm up", "b.mp3", parent=his_top)
        for _ in range(2):
            self.write(rels, [("p1", "Warm up", ["c.mp3", "a.mp3"])])
            ours = self.q("SELECT id FROM Playlist WHERE title='My playlists (The Crate)' AND parentListId=0")[0][0]
            self.assertEqual(self.members("Warm up", ours), ["c.mp3", "a.mp3"])
            self.assertEqual(self.members("Warm up", his_top), ["b.mp3"])
        self.write(rels, [])
        self.assertEqual(self.q("SELECT title FROM Playlist WHERE parentListId=?", ours), [])
        self.assertEqual(self.q("SELECT title FROM Playlist WHERE parentListId=?", his_top), [("Warm up",)])
        self.assertEqual(self.members("Warm up", his_top), ["b.mp3"])


class SeratoMine(th.Base):
    def setUp(self):
        super().setUp()
        import serato
        self.se = serato
        self.g = {"a.mp3": "House", "b.mp3": "House", "c.mp3": "Techno"}
        for n, r in enumerate(self.g, 1):
            self.put(r, n)
        self.sub = os.path.join(self.usb, "_Serato_", "Subcrates")

    def write(self, rels, mine):
        lists = [["House", [r for r in rels if self.g[r] == "House"]]]
        return self.se.write(self.usb, [th.song(r, self.g[r]) for r in rels], lists, self.dir, mine=mine)

    def crates(self):
        return sorted(os.listdir(self.sub))

    def listed(self, f):
        with open(os.path.join(self.sub, f), "rb") as fh:
            return [os.path.basename(p) for p in self.se.tracks(fh.read())]

    def test_only_the_my_playlists_crates(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        crate = self.crates()
        self.assertFalse([f for f in crate if f.startswith(ledger.MINE)])
        self.write(rels, [("p1", "Warm up", ["c.mp3", "a.mp3"])])
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["c.mp3", "a.mp3"])
        self.write(rels, [("p1", "Opening", ["a.mp3"])])
        self.assertNotIn("My playlists%%Warm up.crate", self.crates())
        self.assertEqual(self.listed("My playlists%%Opening.crate"), ["a.mp3"])
        self.write(rels, [])
        self.assertEqual([f for f in self.crates() if f.startswith(ledger.MINE + "%%")], [])
        self.assertEqual([f for f in self.crates() if not f.startswith(ledger.MINE)], crate)

    def test_names_that_clash_as_files_each_get_a_crate(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "A/B", ["a.mp3"]), ("p2", "A:B", ["b.mp3"]), ("p3", "Techno.", ["c.mp3"]),
                          ("p4", "Techno", ["a.mp3"])])
        mine = [f for f in self.crates() if f.startswith(ledger.MINE + "%%")]
        self.assertEqual(len(mine), 4)
        self.assertEqual(sorted(self.listed(f)[0] for f in mine), ["a.mp3", "a.mp3", "b.mp3", "c.mp3"])
        self.write(rels, [("p1", "A/B", ["a.mp3"]), ("p2", "A:B", ["b.mp3"]), ("p3", "Techno.", ["c.mp3"]),
                          ("p4", "Techno", ["a.mp3"])])
        self.assertEqual([f for f in self.crates() if f.startswith(ledger.MINE + "%%")], mine)  # (the same, run after run)

    def test_crates_of_yours_with_that_name_are_never_touched(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        some = [f for f in self.crates() if "%%" in f][0]
        for f in ("My playlists.crate", "My playlists%%Warm up.crate"):
            shutil.copy(os.path.join(self.sub, some), os.path.join(self.sub, f))
        with open(os.path.join(self.sub, "My playlists%%Warm up.crate"), "rb") as fh:
            his = fh.read()
        self.write(rels, [("p1", "Warm up", ["c.mp3", "a.mp3"])])
        self.assertEqual(self.listed("My playlists (The Crate)%%Warm up.crate"), ["c.mp3", "a.mp3"])
        self.write(rels, [])
        self.assertNotIn("My playlists (The Crate)%%Warm up.crate", self.crates())
        with open(os.path.join(self.sub, "My playlists%%Warm up.crate"), "rb") as fh:
            self.assertEqual(fh.read(), his)
        self.assertIn("My playlists.crate", self.crates())


    def test_a_crate_you_make_with_our_old_name_is_yours(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        ours = [f for f in self.crates() if f.startswith(ledger.MINE)]
        self.assertEqual(ours, ["My playlists%%Warm up.crate", "My playlists.crate"])
        away = tempfile.mkdtemp(prefix="crate-gone-", dir=self.tmp)
        for f in ours:  # you delete our crate in Serato...
            shutil.move(os.path.join(self.sub, f), os.path.join(away, f))
        house = [f for f in self.crates() if f.endswith("%%House.crate")][0]
        shutil.copy(os.path.join(away, "My playlists.crate"), os.path.join(self.sub, "My playlists.crate"))
        shutil.copy(os.path.join(self.sub, house), os.path.join(self.sub, "My playlists%%Warm up.crate"))
        with open(os.path.join(self.sub, "My playlists%%Warm up.crate"), "rb") as fh:  # ...and make your own
            his = fh.read()
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["a.mp3", "b.mp3"])  # (none of ours)
        for _ in range(2):
            self.write(rels, [("p1", "Warm up", ["a.mp3"])])
            self.assertEqual(self.listed("My playlists (The Crate)%%Warm up.crate"), ["a.mp3"])
            with open(os.path.join(self.sub, "My playlists%%Warm up.crate"), "rb") as fh:
                self.assertEqual(fh.read(), his)
        self.write(rels, [])
        self.assertNotIn("My playlists (The Crate)%%Warm up.crate", self.crates())
        self.assertIn("My playlists%%Warm up.crate", self.crates())
        self.assertIn("My playlists.crate", self.crates())

    def ours_after(self, change, one=False):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        first = [("p1", "Warm up", ["c.mp3"])] + ([] if one else [("p2", "Peak", ["b.mp3"])])
        self.write(rels, first)
        change()
        self.write(rels, [("p1", "Warm up", ["a.mp3"])] + first[1:])
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["a.mp3"])
        self.assertFalse([f for f in self.crates() if "(The Crate" in f])

    def test_ours_stays_ours_when_every_time_moves(self):
        def shift():  # (a FAT32 stick in another time zone, or after a clock change: every time an hour off)
            for f in self.crates():
                st = os.stat(os.path.join(self.sub, f))
                os.utime(os.path.join(self.sub, f), (st.st_atime + 3600, st.st_mtime + 3600))
        self.ours_after(shift)

    def test_ours_stays_ours_when_serato_saves_them_again(self):
        def touch():  # (the same bytes written again, as a new file: new times, new inode)
            for f in self.crates():
                p = os.path.join(self.sub, f)
                with open(p, "rb") as fh:
                    raw = fh.read()
                with open(p + ".new", "wb") as fh:
                    fh.write(raw)
                os.replace(p + ".new", p)
                later = time.time() + 120
                os.utime(p, (later, later))
        self.ours_after(touch)

    def test_ours_stays_ours_when_serato_sorts_one_crate(self):
        def sort():  # (its columns and sorting saved anew: other bytes, the same tracks)
            p = os.path.join(self.sub, "My playlists%%Peak.crate")
            with open(p, "rb") as fh:
                raw = fh.read()
            with open(p, "wb") as fh:
                fh.write(self.se.field("osrt", self.se.field("tvcn", self.se.text("song"))) + raw)
        self.ours_after(sort)

    def test_ours_stays_ours_when_you_add_a_song_in_serato(self):
        def add():
            p = os.path.join(self.sub, "My playlists%%Warm up.crate")
            with open(p, "rb") as fh:
                raw = fh.read()
            extra = self.se.tracks(raw)[0].replace("c.mp3", "b.mp3")
            with open(p, "wb") as fh:
                fh.write(raw + self.se.field("otrk", self.se.field("ptrk", self.se.text(extra))))
            self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["c.mp3", "b.mp3"])
        self.ours_after(add, one=True)

    def test_ours_stays_ours_when_you_take_a_song_out_in_serato(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3", "a.mp3"])])
        p = os.path.join(self.sub, "My playlists%%Warm up.crate")
        with open(p, "rb") as fh:
            raw = fh.read()
        with open(p, "wb") as fh:  # (half of what we wrote is still there)
            fh.write(b"".join(self.se.field(n, v) for n, v in self.se.fields(raw)
                              if n != "otrk" or "a.mp3" not in self.se.tracks(self.se.field(n, v))[0]))
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["c.mp3"])
        self.write(rels, [("p1", "Warm up", ["b.mp3"])])
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["b.mp3"])
        self.assertFalse([f for f in self.crates() if "(The Crate" in f])

    def test_a_folder_left_empty_goes_and_is_made_again(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        self.write(rels, [])  # (your only playlist deleted: our folder goes with it)
        self.assertFalse([f for f in self.crates() if f.startswith(ledger.MINE)])
        self.assertEqual(self.seals(), [])
        self.write(rels, [("p2", "Peak", ["b.mp3"])])
        self.assertEqual(self.listed("My playlists%%Peak.crate"), ["b.mp3"])
        self.assertFalse([f for f in self.crates() if "(The Crate" in f])

    def test_your_empty_folder_of_our_old_name_stays_yours(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        self.write(rels, [])
        his = self.se.crate([])
        with open(os.path.join(self.sub, "My playlists.crate"), "wb") as fh:  # (you make your own, empty)
            fh.write(his)
        self.write(rels, [("p2", "Peak", ["b.mp3"])])
        self.assertEqual(self.listed("My playlists (The Crate)%%Peak.crate"), ["b.mp3"])
        self.assertNotIn("My playlists%%Peak.crate", self.crates())
        with open(os.path.join(self.sub, "My playlists.crate"), "rb") as fh:
            self.assertEqual(fh.read(), his)

    def test_a_crate_you_put_in_our_empty_folder_keeps_it(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        house = [f for f in self.crates() if f.endswith("%%House.crate")][0]
        shutil.copy(os.path.join(self.sub, house), os.path.join(self.sub, "My playlists%%Mine.crate"))
        self.write(rels, [])
        self.assertIn("My playlists.crate", self.crates())
        self.assertIn("My playlists%%Mine.crate", self.crates())
        self.assertNotIn("My playlists%%Warm up.crate", self.crates())

    def test_your_empty_folder_stays_when_an_old_record_is_taken_on_trust(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        self.seals(drop=True)  # (a record from before the seal)
        away = tempfile.mkdtemp(prefix="crate-gone-", dir=self.tmp)
        for f in [f for f in self.crates() if f.startswith(ledger.MINE)]:  # you delete ours in Serato...
            shutil.move(os.path.join(self.sub, f), os.path.join(away, f))
        his = self.se.crate([])
        with open(os.path.join(self.sub, "My playlists.crate"), "wb") as fh:  # ...and make your own, empty
            fh.write(his)
        self.write(rels, [])
        with open(os.path.join(self.sub, "My playlists.crate"), "rb") as fh:
            self.assertEqual(fh.read(), his)
        self.assertEqual(self.seals(), [])
        self.write(rels, [("p2", "Peak", ["b.mp3"])])
        self.assertEqual(self.listed("My playlists (The Crate)%%Peak.crate"), ["b.mp3"])
        with open(os.path.join(self.sub, "My playlists.crate"), "rb") as fh:
            self.assertEqual(fh.read(), his)

    def seals(self, drop=False):
        path = os.path.join(self.dir, ledger.FILE)
        with open(path) as f:
            v = json.load(f)
        found = []

        def walk(x):
            if isinstance(x, dict):
                f = (x.get("mine") or {}).get("folder") if isinstance(x.get("mine"), dict) else None
                if f:
                    found.append(f.pop("seal", None) if drop else f.get("seal"))
                for y in x.values():
                    walk(y)
        walk(v)
        if drop:
            with open(path, "w") as f:
                json.dump(v, f)
        return found

    def test_a_record_from_before_the_seal_is_taken_once(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [("p1", "Warm up", ["c.mp3"])])
        self.assertEqual(len(self.seals()), 1)
        self.assertEqual(list(self.seals()[0]), ["My playlists%%Warm up.crate"])
        self.seals(drop=True)  # (written by the first version, before the seal was kept)
        self.write(rels, [("p1", "Warm up", ["a.mp3"])])
        self.assertEqual(self.listed("My playlists%%Warm up.crate"), ["a.mp3"])
        self.assertFalse([f for f in self.crates() if "(The Crate" in f])
        self.assertEqual(list(self.seals()[0]), ["My playlists%%Warm up.crate"])  # (and sealed then)

@unittest.skipUnless(th.analyser(), "needs the analyser's Python (pyrekordbox)")
class RekordboxUsbMine(th.Base):
    """The USB's own rekordbox library: your playlists in "My playlists", The Crate's folder as it was."""
    sql, top, pid, cid = th.RekordboxUsbHand.sql, th.RekordboxUsbHand.top, th.RekordboxUsbHand.pid, th.RekordboxUsbHand.cid

    def setUp(self):
        super().setUp()
        import rekordbox_usb
        self.rb = rekordbox_usb
        self.db = os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db")
        self.g = {"a.mp3": "House", "b.mp3": "House", "c.mp3": "Techno"}
        for n, r in enumerate(self.g, 1):
            self.put(r, n)

    def write(self, rels, mine):
        job = {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [th.song(r, self.g[r]) for r in rels],
               "lists": [["House", [r for r in rels if self.g[r] == "House"]]], "mine": mine}
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            return self.rb.one(job, is_open=lambda: False)

    def kids(self, parent):
        return [r[0] for r in self.sql("SELECT name FROM playlist WHERE playlist_id_parent = :p ORDER BY sequenceNo",
                                       p=parent)]

    def own(self):
        got = self.sql("SELECT playlist_id FROM playlist WHERE name = :n AND playlist_id_parent = 0", n=ledger.MINE)
        return got[0][0] if got else None

    def members(self, name):
        pid = self.sql("SELECT playlist_id FROM playlist WHERE name = :n AND playlist_id_parent = :t", n=name,
                       t=self.own())[0][0]
        return [r[0] for r in self.sql("SELECT c.fileName FROM playlist_content pc JOIN content c ON c.content_id = "
                                       "pc.content_id WHERE pc.playlist_id = :p ORDER BY pc.sequenceNo", p=pid)]

    def test_only_the_my_playlists_folder(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        crate = self.kids(self.top())
        self.write(rels, [["p1", "Warm up", ["c.mp3", "a.mp3"]]])
        self.assertEqual(self.members("Warm up"), ["c.mp3", "a.mp3"])
        self.write(rels, [["p1", "Opening", ["a.mp3"]]])
        self.assertEqual(self.kids(self.own()), ["Opening"])
        self.assertEqual(self.members("Opening"), ["a.mp3"])
        self.write(rels, [])
        self.assertEqual(self.kids(self.own()) if self.own() else [], [])
        self.assertEqual(self.kids(self.top()), crate)

    def test_a_folder_of_yours_with_that_name_is_never_touched(self):
        rels = ["a.mp3", "b.mp3", "c.mp3"]
        self.write(rels, [])
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (98, 'My playlists', 0, 1, 0)")
        his_top = self.own()
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (1, 'Warm up', 0, 0, :t)", t=his_top)
        th.RekordboxUsbHand.add(self, "Warm up", "b.mp3", parent=his_top)
        for _ in range(2):
            self.write(rels, [["p1", "Warm up", ["c.mp3", "a.mp3"]]])
            ours = self.sql("SELECT playlist_id FROM playlist WHERE name = 'My playlists (The Crate)' "
                            "AND playlist_id_parent = 0")[0][0]
            self.assertEqual(self.kids(ours), ["Warm up"])
            self.assertEqual(self.kids(his_top), ["Warm up"])
            self.assertEqual(th.RekordboxUsbHand.members(self, "Warm up", his_top), ["b.mp3"])
            self.assertEqual(th.RekordboxUsbHand.members(self, "Warm up", ours), ["c.mp3", "a.mp3"])
        self.write(rels, [])
        self.assertEqual(self.kids(ours), [])
        self.assertEqual(th.RekordboxUsbHand.members(self, "Warm up", his_top), ["b.mp3"])


class Endpoints(Temp):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        self.changed = []
        lib = [{"rel": "a.mp3"}, {"rel": "b.mp3"}]
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app.dj, "library", lambda d, o: lib),
                  mock.patch.object(app, "dj_change", lambda *a: self.changed.append(a))):
            p.start()
            self.addCleanup(p.stop)

    def do(self, **body):
        return self.app.my_lists_do(body)

    def test_each_change(self):
        got, err = self.do(op="create", name="Set", keys=["a.mp3", "nope.mp3"])
        self.assertIsNone(err)
        id = got["made"]
        self.assertEqual(got["lists"][0]["items"], [{"key": "a.mp3", "rel": "a.mp3"}])  # (library songs only)
        self.assertEqual(self.do(op="add", id=id, keys=["b.mp3", "zzz.mp3"])[0]["n"], 1)
        self.assertEqual(self.do(op="add", id=id, keys=["b.mp3"])[0]["n"], 0)
        self.assertEqual(self.do(op="move", id=id, keys=["b.mp3"])[0]["lists"][0]["items"][0]["rel"], "b.mp3")
        self.assertEqual(self.do(op="remove", id=id, keys=["a.mp3"])[0]["n"], 1)
        self.assertEqual(self.do(op="rename", id=id, name="Peak")[0]["name"], "Peak")
        self.assertEqual(self.do(op="rename", id=id, name=" ")[1], "Type a name.")
        self.assertEqual(self.do(op="delete", id=id)[0]["lists"], [])
        self.assertEqual(self.do(op="delete", id=id)[1], "That playlist is gone.")
        self.assertEqual(self.do(op="nope")[1], "bad request")
        self.assertEqual(self.app.my_lists_do([1]), (None, "bad request"))
        self.assertEqual(len(self.changed), 7)  # (every change waits for the main USB)
        self.assertTrue(all(c[0] == "list" for c in self.changed))

    def test_the_phone_is_told_when_they_cant_be_read_or_saved(self):
        """A 503: the phone keeps its playlists and its changes (cloud/test/phone-lists.test.mjs). A 400 it drops."""
        app, got = self.app, {}

        def ask(path, body=None):
            h = app.Handler.__new__(app.Handler)
            h.path, h.headers = path, {"Host": f"localhost:{app.PORT}"}
            h.send = lambda code, reply, kind="application/json": got.update(code=code, reply=reply)
            h.phone_get() if body is None else h.phone_post(body)
            return got["code"], got["reply"]

        a = mp.create(self.d, "Set", ["a.mp3"])[0]["id"]
        add = {"phone": "p", "ops": [{"id": "o1", "op": "add", "list": a, "items": ["b.mp3"]}]}
        path = os.path.join(self.d, mp.FILE)
        with open(path, encoding="utf-8") as f:
            good = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write("{")
        for body in (None, add, {"phone": "p", "ops": [{"id": "o2", "op": "delete", "list": a}]}):
            code, reply = ask("/m/api/lists", body)
            self.assertEqual((code, sorted(reply)), (503, ["error"]))
            self.assertTrue(reply["error"])
        with open(path, "w", encoding="utf-8") as f:
            f.write(good)
        with mock.patch.object(mp, "_save", side_effect=mp.Refused("Not saved.")):
            self.assertEqual(ask("/m/api/lists", add), (503, {"error": "Not saved."}))
        with mock.patch.object(self.app.listsync, "look", side_effect=PermissionError(13, "/x")):
            code, reply = ask("/m/api/lists")
            self.assertEqual((code, "/x" in reply["error"]), (503, False))
        self.assertEqual(self.changed, [])
        code, reply = ask("/m/api/lists", add)
        self.assertEqual((code, reply["done"], reply["lists"][0]["items"]), (200, ["o1"], ["a.mp3", "b.mp3"]))
        self.assertEqual(len(self.changed), 1)
        self.assertEqual(ask("/m/api/lists", {"ops": []})[0], 400)
        self.assertEqual(ask("/m/api/lists")[0], 200)

    def test_the_decks_playlist_list_names_yours_apart(self):
        mp.create(self.d, "House", ["a.mp3"])
        with mock.patch.object(self.app.dj, "playlists", lambda *a, **k: [("House", [{"rel": "b.mp3"}])]):
            out = self.app.deck_lists()
        self.assertEqual(out[0], {"name": "House", "files": ["b.mp3"]})  # (The Crate's own, as it was)
        mine = [l for l in out if l.get("mine")]
        self.assertEqual([(l["name"], l["label"], l["files"]) for l in mine], [("My playlists / House", "House", ["a.mp3"])])


class Fixes(Temp):
    def test_a_link_asked_for_on_the_usb_too_becomes_a_deck_playlist(self):
        import scimport
        url = "https://soundcloud.com/someone/sets/friday"
        i, _ = scimport.add(self.d, url, mine=True)
        self.assertTrue(i.get("mine"))
        self.assertEqual(scimport.status(self.d), [])
        j, err = scimport.add(self.d, url)  # (later, in "SoundCloud to USB")
        self.assertIsNone(err)
        self.assertNotIn("mine", j)
        self.assertEqual([x["url"] for x in scimport.status(self.d)], [url])
        self.assertEqual(scimport.add(self.d, url, mine=True)[0].get("mine"), None)  # (a deck one stays one)

    def test_a_song_listed_by_its_id_first_is_the_same_song_once_its_page_link_is_known(self):
        """SoundCloud listed it by its id alone; the next reading knows its page link: one item, in its place."""
        import scimport
        url = "https://soundcloud.com/someone/sets/friday"
        i, _ = scimport.add(self.d, url, mine=True)
        api, page, other = ("https://api.soundcloud.com/tracks/5", "https://soundcloud.com/e/fifth-song",
                            "https://soundcloud.com/a/first-song")
        rel = self.put("Artist E - Fifth Song.mp3")
        p, err = mp.start(self.d, url)
        self.assertIsNone(err)
        with mp._edit(self.d) as v:
            next(x for x in v["lists"] if x["id"] == p["id"])["from"]["sc"] = i["id"]

        def reading(link, got):
            with scimport._edit(self.d) as v:
                v["imports"][0]["tracks"] = [{"url": link, "id": "5", "rel": got}, {"url": other, "id": "1", "rel": None}]
            mp.fill(self.d, self.src, [{"rel": rel}])
            return next(x for x in mp.load(self.d)["lists"] if x["id"] == p["id"])["items"]

        self.assertEqual([x.get("url") for x in reading(api, None)], [api, other])
        with mp._edit(self.d) as v:  # (its first item's file is gone: the one on the way is kept)
            x = next(x for x in v["lists"] if x["id"] == p["id"])
            was, x["items"] = x["items"], [{"url": page, "rel": "gone.mp3"}, {"url": page}, {"url": other}]
        self.assertEqual(reading(page, None), [{"url": page, "rel": "gone.mp3"}, {"url": page}, {"url": other}])
        with mp._edit(self.d) as v:
            next(x for x in v["lists"] if x["id"] == p["id"])["items"] = was
        with mp._edit(self.d) as v:  # (an older reading had already added its page link at the end)
            next(x for x in v["lists"] if x["id"] == p["id"])["items"].append({"url": page})
        self.assertEqual(reading(page, None), [{"url": page}, {"url": other}])
        self.assertEqual(reading(page, rel), [{"url": page, "rel": rel}, {"url": other}])
        self.assertEqual(reading(page, rel), [{"url": page, "rel": rel}, {"url": other}])  # (once)

    def test_a_song_taken_out_stays_out_at_the_next_reading(self):
        """Out of a playlist made from a link, on the Mac, on the phone at home or away: the link still has it."""
        import listsync, scimport
        url = "https://soundcloud.com/someone/sets/friday"
        i, _ = scimport.add(self.d, url, mine=True)
        t = lambda n: f"https://soundcloud.com/a/song-{n}"
        rel = self.put("Artist E - Fifth Song.mp3")
        p, _ = mp.start(self.d, url)
        with mp._edit(self.d) as v:
            mp.find(v, p["id"])["from"]["sc"] = i["id"]

        def reading(*urls, first=None):
            with scimport._edit(self.d) as v:
                v["imports"][0]["tracks"] = [{"url": u, "id": str(n), "rel": rel if u == t(1) else None} for n, u in enumerate(urls, 1)]
            mp.fill(self.d, self.src, [{"rel": rel}])
            return [x.get("url") for x in mp.find(mp.load(self.d), p["id"])["items"]]

        api = "https://api.soundcloud.com/tracks/5"
        self.assertEqual(reading(t(1), t(2), t(3), t(4), api), [t(1), t(2), t(3), t(4), api])
        self.assertEqual(mp.remove(self.d, p["id"], [rel, api]), 2)
        listsync.apply(self.d, [{"id": "r1", "op": "remove", "list": p["id"], "keys": [t(2)]}])
        with mp._edit(self.d) as v:  # (away: the account's copy without it)
            q = mp.find(v, p["id"])
            was = listsync.wire(q)
            listsync._merge_list(q, was, {**was, "items": was["items"][1:]}, lambda k, at: k)
        self.assertEqual(reading(t(1), t(2), t(3), t(4), t(5), t(6)), [t(4), t(6)])  # (t(5): known by its page link now)
        self.assertEqual(reading(t(1), t(2), t(3), t(4), t(5), t(6)), [t(4), t(6)])
        self.assertEqual(mp.add(self.d, p["id"], [rel]), 1)  # (put back by hand: there)
        reading(t(1), t(4), t(6))
        self.assertEqual([mp.key(x) for x in mp.find(mp.load(self.d), p["id"])["items"]], [t(4), t(6), rel])

    def test_a_phones_copy_of_a_private_playlist_gets_its_songs(self):
        """The phone knows a private track by its link without its key: it is that song once it lands."""
        import scimport
        i, _ = scimport.add(self.d, "https://soundcloud.com/someone/sets/friday/s-AAA111bbb")
        rel = self.put("Artist E - Fifth Song.mp3")
        with scimport._edit(self.d) as v:
            v["imports"][0].update(title="Friday", tracks=[{"url": "https://soundcloud.com/e/fifth-song/s-CCC222ddd", "id": "5", "rel": None}])
        said = scimport.phone(self.d)[0]["items"][0]
        self.assertEqual(said["url"], "https://soundcloud.com/e/fifth-song")
        with mp._edit(self.d) as v:
            v["lists"].append({"id": "c0c0c0c0", "name": "Copy", "made": 1, "items": [{"url": said["url"], "title": said["t"]}]})
        mp.fill(self.d, self.src, [{"rel": rel}])
        self.assertNotIn("rel", mp.load(self.d)["lists"][0]["items"][0])
        with scimport._edit(self.d) as v:
            v["imports"][0]["tracks"][0]["rel"] = rel
        mp.fill(self.d, self.src, [{"rel": rel}])
        self.assertEqual(mp.load(self.d)["lists"][0]["items"][0]["rel"], rel)

    def test_the_decks_get_the_librarys_own_spelling(self):
        import dj, unicodedata
        nfd = unicodedata.normalize("NFD", "Beyoncé - Halo.mp3")
        mine = [("p1", "Set", [unicodedata.normalize("NFC", nfd), "gone.mp3"])]
        got = dj.spelt_as([{"rel": nfd}, {"rel": "b.mp3"}], mine)
        self.assertEqual(got, [("p1", "Set", [nfd, "gone.mp3"])])
        self.assertEqual(got[0][2][0].encode(), nfd.encode())  # (byte for byte, as the decks look it up)
        self.assertIn("spelt_as(songs + kept, myplaylists.deck(dir, songs))", read("dj.py"))

    def test_the_page_says_so_when_the_file_cant_be_read(self):
        import app
        with open(os.path.join(self.d, mp.FILE), "w") as f:
            f.write("{oops")
        with mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.src), \
                mock.patch.object(app.dj, "library", lambda d, o: []), mock.patch.object(app, "dj_change", lambda *a: None):
            got, err = app.my_lists_do({"op": "create", "name": "Set"})
        self.assertIsNone(got)
        self.assertIn("can't be read", err)
        with open(os.path.join(self.d, mp.FILE)) as f:
            self.assertEqual(f.read(), "{oops")
        self.assertIn('"problem": myplaylists.problem(DIR)', read("app.py"))

    def test_a_liked_song_kept_apart_says_add_to_genre(self):
        page = read("dj.html")
        self.assertIn("song.apart ? 'Add to genre' : 'Edit'", page)
        self.assertIn("until you press Add to genre on one.", page)
        self.assertNotIn("song.apart ? 'Add to playlist'", page)

    def test_the_phones_playlists_need_no_mac(self):
        ph = read("m.html")
        self.assertNotIn("open when your Mac is reachable", ph)
        self.assertNotIn("mlSheet", ph)  # (one Playlists screen, not a second list of yours)
        part = ph[ph.index("window.ownLists = "):]
        self.assertEqual(part.count("'/m/api/my-playlists'"), 2)  # (a link and the folders: at home only)
        self.assertIn("api('/m/api/lists', {who, v:", part)
        for id in ("plAdd", "plEdit", "plMore", "plNew", "plRename", "plUsb", "plKeep", "plCopy", "plDel", "addTo", "acctMl"):
            self.assertIn(f'id="{id}"', ph)
            self.assertIn(f"$('#{id}').onclick", part)
        self.assertIn("if (!sure) { sure = true;", part)  # (Delete asks first)

    def test_the_mac_page_has_the_usb_button(self):
        self.assertIn("op: 'usb'", read("mylists.js") + read("dj.html"))


def run(code):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


@unittest.skipUnless(NODE, "needs node")
class Menus(unittest.TestCase):
    def test_add_to_playlist_lists_them_then_new(self):
        got = run("""
const window = globalThis; const sent = [];
globalThis.dispatchEvent = () => {}; globalThis.CustomEvent = function () {};
const lists = [{ id: 'p1', name: 'Warm up', n: 3 }];
globalThis.fetch = async (url, o) => { if (o) sent.push(JSON.parse(o.body));
  return { ok: true, json: async () => o ? { n: 1, name: 'Fresh', lists } : { lists } }; };
%s
(async () => {
  const it = myLists.menu(['a.mp3']); const said = [];
  const sub = await myLists.pick(['a.mp3'], t => said.push(t));
  await sub[0].run(); await sub[2].run({ name: 'Fresh' });
  console.log(JSON.stringify([it.label, sub.map(x => x === '-' ? '-' : x && x.label), sub[0].hint, sent, said]));
})();
""" % read("mylists.js"))
        self.assertEqual(got[0], "Add to playlist ▸")
        self.assertEqual(got[1], ["Warm up", "-", "New playlist…"])
        self.assertEqual(got[2], "3 songs")
        self.assertEqual(got[3], [{"op": "add", "id": "p1", "keys": ["a.mp3"]},
                                  {"op": "create", "name": "Fresh", "keys": ["a.mp3"]}])
        self.assertEqual(got[4], ["Added to Warm up.", "In Fresh."])

    def test_a_rename_turned_away_is_kept_and_reload_puts_it_on(self):
        # renamed here while another screen renamed it too: kept (held), said with Reload; Reload puts yours on the
        # newer lists, with their version
        got = run("""
const window = globalThis; const sent = []; let v = 1, name = 'Warm up', refuse = true;
globalThis.dispatchEvent = () => {}; globalThis.CustomEvent = function () {};
globalThis.fetch = async (url, o) => {
  if (!o) return { ok: true, status: 200, json: async () => ({ lists: [{ id: 'p1', name }], v }) };
  const b = JSON.parse(o.body); sent.push(b);
  if (refuse) { refuse = false; name = 'Other screen'; v = 2; return { ok: false, status: 409, json: async () => ({ stale: true, v }) }; }
  name = b.name; v = 3; return { ok: true, status: 200, json: async () => ({ lists: [{ id: 'p1', name }], v }) };
};
%s
(async () => {
  await myLists.get(true);
  let said = '';
  try { await myLists.change({ op: 'rename', id: 'p1', name: 'Peak' }); } catch (e) { said = [e.message, e.held]; }
  const held = myLists.held;
  await myLists.reload();
  console.log(JSON.stringify([said, held, sent, myLists.now, myLists.held]));
})();
""" % read("mylists.js"))
        self.assertEqual(got[0], ["Changed on another screen.", True])
        self.assertEqual(got[1], {"op": "rename", "id": "p1", "name": "Peak"})
        self.assertEqual(got[2], [{"op": "rename", "id": "p1", "name": "Peak", "v": 1},
                                  {"op": "rename", "id": "p1", "name": "Peak", "v": 2}])
        self.assertEqual((got[3], got[4]), ([{"id": "p1", "name": "Peak"}], None))
        page = read("dj.html")
        self.assertEqual(page.count(".catch(mineHeld)"), 3)  # (the rename and both drags)
        self.assertIn("link('Reload', () => myLists.reload()", page)

    def test_rules_go_by_the_lists_their_editor_opened_on(self):
        # the editor opened, then House renamed on another screen (the page's poll brings the newer version in):
        # Save is turned away, never held for Reload (that would put "not House" back); a change elsewhere that
        # left these rules as the editor saw them goes on by itself
        got = run("""
const window = globalThis; const sent = []; let v = 1, name = 'Warm up';
let rules = { match: 'all', rules: [{ f: 'genre', is: ['House'], not: true }] };
globalThis.dispatchEvent = () => {}; globalThis.CustomEvent = function () {};
const all = () => [{ id: 's1', name: 'Not house', smart: true, rules }, { id: 'p2', name }];
globalThis.fetch = async (url, o) => {
  if (!o) return { ok: true, status: 200, json: async () => ({ lists: all(), v }) };
  const b = JSON.parse(o.body); sent.push(b);
  if (b.v != null && b.v !== v) return { ok: false, status: 409, json: async () => ({ stale: true, v }) };
  if (b.op === 'rules') rules = b.rules; v++;
  return { ok: true, status: 200, json: async () => ({ lists: all(), v }) };
};
%s
(async () => {
  await myLists.get(true);
  const on = myLists.seen();
  rules = { match: 'all', rules: [{ f: 'genre', is: ['Deep House'], not: true }] }; v++;
  await myLists.get(true);
  let said = '';
  try { await myLists.change({ op: 'rules', id: 's1', rules: { match: 'all', rules: [{ f: 'genre', is: ['House'], not: true }, { f: 'bpm', min: 120, max: 128 }] } }, false, on); }
  catch (e) { said = [e.message, !!e.stale, !!e.held]; }
  const kept = rules, held = myLists.held, on2 = myLists.seen();
  name = 'Peak'; v++;
  await myLists.change({ op: 'rules', id: 's1', rules: { match: 'any', rules: [{ f: 'bpm', min: 120, max: 128 }] } }, false, on2);
  console.log(JSON.stringify([said, kept, held, sent.map(b => b.v), rules]));
})();
""" % read("mylists.js"))
        self.assertEqual(got[0], ["Changed on another screen.", True, False])
        self.assertEqual(got[1], {"match": "all", "rules": [{"f": "genre", "is": ["Deep House"], "not": True}]})
        self.assertIsNone(got[2])
        self.assertEqual(got[3], [1, 2, 3])  # (the editor's version; then, refused, the newer one)
        self.assertEqual(got[4], {"match": "any", "rules": [{"f": "bpm", "min": 120, "max": 128}]})
        sm, page = read("smartlists.js"), read("dj.html")
        self.assertIn("myLists.change({ op: 'rules', id: list.id, rules: out() }, false, on)", sm)
        self.assertIn("{ label: 'Reload', run: () => { close(); now && edit(box, now, ctx); } }", sm)
        self.assertIn("{ op: 'preview', rules: out(), id: self }", sm)  # (its count goes by its own genres, as its Save)
        self.assertIn("toast: (t, bad, fix) => toast(t, bad, fix)", page)
        self.assertNotIn("op: 'rules'", read("m.html"))  # (the phone never saves rules)

    def test_the_menus_carry_it(self):
        sm, page, cue = read("songmenu.js"), read("dj.html"), read("cueplaylist.js")
        self.assertIn("it.sub ? sub(", sm)  # (a line that opens a list of its own, with a ‹ back)
        self.assertIn("window.songMenuOpen", sm)
        self.assertIn('<script src="/mylists.js"></script>', page)
        deck = page[page.index("deckItems = song =>"):][:300]
        self.assertIn("listItem(song)", deck)
        menu = page[page.index("function menu(song)"):page.index("function row(song)")]
        self.assertIn("listItem(song)", menu)
        self.assertIn("myLists.pick", page)  # (the ticked songs, all at once)
        self.assertIn("'My playlists'", cue)  # (the Cue Editor's playlist box lists yours too)
        self.assertIn("myLists.menu([s.file]", cue)
        self.assertIn('id="addTo"', read("m.html"))
        self.assertIn('/mylists.js', read("app.py"))

    def test_no_explainers_and_the_red_accent(self):
        page = read("dj.html")
        part = page[page.index('<b>My playlists</b>'):page.index('id="mineSay"')]
        self.assertNotIn("orange", part.lower())
        self.assertIn("Make playlist", part)
        self.assertIn("New playlist", part)


if __name__ == "__main__":
    unittest.main()
