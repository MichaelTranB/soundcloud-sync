"""My playlists (myplaylists.py): the store, a playlist made from a link (its order, the songs on the way joining
at their place), the decks' "My playlists" folder (ledger.mine, Engine, Serato: The Crate's own playlists untouched)
and the page's endpoints and menus. Temp folders only.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_myplaylists"""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import engine, ledger, myplaylists as mp  # noqa: E402
import test_handmade as th  # noqa: E402

NODE = shutil.which("node")
TRASH = os.path.expanduser("~/.Trash")


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="crate-mine-")
        self.src = os.path.join(self.d, "music")
        os.makedirs(self.src)

    def tearDown(self):
        shutil.move(self.d, os.path.join(TRASH, os.path.basename(self.d)))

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

    def test_a_broken_file_reads_as_none(self):
        with open(os.path.join(self.d, mp.FILE), "w") as f:
            f.write("{not json")
        self.assertEqual(mp.view(self.d), [])
        p, err = mp.create(self.d, "Fresh")
        self.assertIsNone(err)
        self.assertEqual([x["name"] for x in mp.view(self.d)], ["Fresh"])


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
    """ledger.mine: the decks' copy of your playlists follows the page; a list there The Crate never made stays."""
    def test_made_renamed_and_deleted(self):
        rec = {}
        final, gone, ren = ledger.mine(rec, [], [("p1", "Warm up", [1, 2])])
        self.assertEqual((final, gone, ren), ([("Warm up", ["1", "2"])], [], []))
        final, gone, ren = ledger.mine(rec, [("Warm up", ["1", "2"]), ("His", ["3"])], [("p1", "Opening", [2])])
        self.assertEqual(ren, [("Warm up", "Opening")])
        self.assertEqual(final, [("Opening", ["2"]), ("His", ["3"])])
        final, gone, ren = ledger.mine(rec, final, [])
        self.assertEqual((final, gone), ([("His", ["3"])], ["Opening"]))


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


@unittest.skipUnless(th.analyser(), "needs the analyser's Python (pyrekordbox)")
class RekordboxUsbMine(th.Base):
    """The USB's own rekordbox library: your playlists in "My playlists", The Crate's folder as it was."""
    sql, top = th.RekordboxUsbHand.sql, th.RekordboxUsbHand.top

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

    def test_the_decks_playlist_list_names_yours_apart(self):
        mp.create(self.d, "House", ["a.mp3"])
        with mock.patch.object(self.app.dj, "playlists", lambda *a, **k: [("House", [{"rel": "b.mp3"}])]):
            out = self.app.deck_lists()
        self.assertEqual(out[0], {"name": "House", "files": ["b.mp3"]})  # (The Crate's own, as it was)
        mine = [l for l in out if l.get("mine")]
        self.assertEqual([(l["name"], l["label"], l["files"]) for l in mine], [("My playlists / House", "House", ["a.mp3"])])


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
