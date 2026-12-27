"""A playlist of yours in a folder of yours (myplaylists.folders): each folder is a folder of its own at the top of
every deck's library, beside "The Crate" and "My playlists". The same rules on every library (ledger.put_mine): only
what The Crate made is ever changed or taken out, never a folder or list you made there, whatever its name. Temp
folders only; never a real library or USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_playlist_folders"""
import hashlib, json, os, sys, unittest
import xml.etree.ElementTree as ET
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_handmade as th, test_otherdj as to  # noqa: E402  (first: it names a scratch rekordbox library)
import engine, ledger, listsync, myplaylists as mp, otherdj, safesync  # noqa: E402

try:
    import pyrekordbox  # noqa: F401
    HAVE_RB = True
except ImportError:
    HAVE_RB = False

RELS = ["a.mp3", "b.mp3", "c.mp3"]
WARM, PEAK, LOOSE = ("p1", "Openers/Warm", ["c.mp3", "a.mp3"]), ("p2", "Hard", ["b.mp3"]), ("p3", "Later", ["a.mp3"])
SHOW = ("f1", "Friday 1/2", ["p1", "p2"])


class Rules:
    """The rules, run on each library below. `run_`(mine, folders) is a whole writer run; `look`() all that is there,
    {top folder: {list: [songs]}}; `hand`(folder, list, songs) a list made there by hand, with its folder if new;
    `leave`(folder, list, songs) the songs of a list there, changed by hand."""
    name = staticmethod(lambda n: n)  # (a name as this library keeps it)

    def named(self, *lists):
        return {self.name(n): songs for _, n, songs in lists}

    def test_a_folder_at_the_top_with_its_playlists_in_it(self):
        self.run_([], [])
        was = self.look()
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        now = self.look()
        self.assertEqual(now, {**was, ledger.MINE: self.named(LOOSE), self.name(SHOW[1]): self.named(WARM, PEAK)})
        self.assertEqual(list(now[self.name(SHOW[1])]), [self.name(n) for _, n, _ in (WARM, PEAK)])  # (in your order)
        same = self.state()
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        self.assertEqual(self.state(), same)  # (in step: the second run writes nothing)

    def test_a_folder_of_yours_with_that_name_is_never_touched(self):
        self.run_([], [])
        his = self.name(SHOW[1])
        self.hand(his, self.name(WARM[1]), ["b.mp3"])
        for _ in range(2):
            self.run_([WARM, PEAK], [SHOW])
            now = self.look()
            self.assertEqual(now[his], {self.name(WARM[1]): ["b.mp3"]})
            self.assertEqual(now[his + " (The Crate)"], self.named(WARM, PEAK))
        self.run_([], [])
        self.assertEqual(self.look()[his], {self.name(WARM[1]): ["b.mp3"]})
        self.assertNotIn(his + " (The Crate)", self.look())

    def test_removed_only_what_the_crate_made_goes(self):
        self.run_([LOOSE], [])
        was = self.look()
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        self.run_([LOOSE], [])
        self.assertEqual(self.look(), was)  # (the folder and its lists: gone, all else as it was)
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        self.hand(self.name(SHOW[1]), "By hand", ["c.mp3"])
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        self.assertEqual(self.look()[self.name(SHOW[1])]["By hand"], ["c.mp3"])
        self.run_([LOOSE], [])
        self.assertEqual(self.look(), {**was, self.name(SHOW[1]): {"By hand": ["c.mp3"]}})  # (yours in it: it stays)

    def test_renamed_and_moved_between_folders(self):
        self.run_([WARM, PEAK], [SHOW])
        self.run_([WARM, PEAK], [("f1", "Main room", ["p1", "p2"])])
        now = self.look()
        self.assertEqual(now["Main room"], self.named(WARM, PEAK))
        self.assertNotIn(self.name(SHOW[1]), now)
        self.run_([WARM, PEAK], [("f1", "Main room", ["p1"]), ("f2", "Closing", ["p2"])])
        now = self.look()
        self.assertEqual((now["Main room"], now["Closing"]), (self.named(WARM), self.named(PEAK)))
        self.run_([WARM, PEAK], [("f1", "Main room", []), ("f2", "Closing", ["p2"])])  # (out of its folder)
        now = self.look()
        self.assertNotIn("Main room", now)
        self.assertEqual((now[ledger.MINE], now["Closing"]), (self.named(WARM), self.named(PEAK)))

    def held(self, *lists, folders=(SHOW,)):
        """Two runs with these playlists, the second with nothing to write: what is there then."""
        self.run_([*lists], [*folders])
        was = self.state()
        self.run_([*lists], [*folders])
        self.assertEqual(self.state(), was)
        return self.look()

    def test_a_song_you_take_out_there_stays_out(self):
        show, later = self.name(SHOW[1]), ("p3", "Later", ["a.mp3", "b.mp3"])
        was = self.held(WARM, PEAK, later)
        self.leave(show, self.name(WARM[1]), ["c.mp3"])
        self.leave(ledger.MINE, "Later", ["b.mp3"])
        now = {**was, show: {**was[show], self.name(WARM[1]): ["c.mp3"]}, ledger.MINE: {"Later": ["b.mp3"]}}
        self.assertEqual(self.look(), now)
        self.assertEqual(self.held(WARM, PEAK, later), now)
        warm = (*WARM[:2], ["c.mp3", "a.mp3", "b.mp3"])  # (a song you add in The Crate still comes)
        now[show][self.name(WARM[1])] = ["c.mp3", "b.mp3"]
        self.assertEqual(self.held(warm, PEAK, later), now)
        self.leave(show, self.name(PEAK[1]), [])  # (its only song)
        now[show][self.name(PEAK[1])] = []
        self.assertEqual(self.held(warm, PEAK, later), now)

    def test_a_song_you_took_out_there_comes_back_when_you_put_it_back(self):
        show, name = self.name(SHOW[1]), self.name(WARM[1])
        self.held(WARM)
        self.leave(show, name, ["c.mp3"])
        self.assertEqual(self.held(WARM)[show], {name: ["c.mp3"]})
        self.leave(show, name, ["c.mp3", "a.mp3"])  # (there)
        self.assertEqual(self.held(WARM)[show], {name: ["c.mp3", "a.mp3"]})
        self.leave(show, name, ["c.mp3"])
        self.assertEqual(self.held(WARM)[show], {name: ["c.mp3"]})
        self.held((*WARM[:2], ["c.mp3"]))  # (or in The Crate: out of the playlist, and in again)
        self.assertEqual(self.held(WARM)[show], {name: ["c.mp3", "a.mp3"]})

    def test_a_song_you_took_out_there_stays_out_of_a_playlist_moved_or_renamed(self):
        self.held(WARM, PEAK)
        self.leave(self.name(SHOW[1]), self.name(WARM[1]), ["a.mp3"])
        moved = ("p1", "Doors", WARM[2])  # (all before the next run)
        now = self.held(moved, PEAK, folders=[("f1", SHOW[1], ["p2"]), ("f2", "Closing", ["p1"])])
        self.assertEqual((now["Closing"], now[self.name(SHOW[1])]), ({"Doors": ["a.mp3"]}, self.named(PEAK)))
        self.assertEqual(self.held(moved, folders=[])[ledger.MINE], {"Doors": ["a.mp3"]})

    def test_a_song_you_take_out_after_the_update_stays_out_too(self):
        self.held(WARM)
        file = os.path.join(self.dir, "dj-lists-written.json")
        with open(file) as f:
            data = json.load(f)
        self.assertTrue([r["mine"].pop("songs") for r in data.values() if "mine" in r])
        with open(file, "w") as f:  # (as a version before this one kept it)
            json.dump(data, f)
        self.assertEqual(self.held(WARM)[self.name(SHOW[1])], self.named(WARM))
        self.leave(self.name(SHOW[1]), self.name(WARM[1]), ["a.mp3"])
        self.assertEqual(self.held(WARM)[self.name(SHOW[1])], {self.name(WARM[1]): ["a.mp3"]})

    def test_playlists_that_cant_be_read_leave_the_folders(self):
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        was = self.look()
        self.run_(None, [])
        self.assertEqual(self.look(), was)


def alone(cls):
    """The library's set-up from test_handmade without its own tests (run there)."""
    for n in dir(cls):
        if n.startswith("test_") and n not in cls.__dict__ and not hasattr(Rules, n):
            setattr(cls, n, None)
    return cls


@alone
class InEngine(Rules, th.EngineHand):
    def run_(self, mine, folders):
        songs = [self.s[r] for r in RELS]
        engine.write(self.usb, songs, [("House", [s for s in songs if "House" in s["genres"]])], self.backups,
                     mine=mine, folders=folders)

    def state(self):
        return self.q("SELECT id, title, parentListId, nextListId, lastEditTime FROM Playlist"), \
            self.q("SELECT id, listId, trackId, nextEntityId FROM PlaylistEntity")

    def look(self):
        name, songs = dict(self.q("SELECT id, title FROM Playlist")), dict(self.q("SELECT id, filename FROM Track"))
        kids = lambda p: engine.chain(self.q("SELECT id, nextListId FROM Playlist WHERE parentListId = ?", p))

        def held(p):
            rows = self.q("SELECT id, nextEntityId, trackId FROM PlaylistEntity WHERE listId = ?", p)
            t = {e: songs[x] for e, _, x in rows}
            return [t[e] for e in engine.chain([(e, n) for e, n, _ in rows])]
        return {name[t]: {name[p]: held(p) for p in kids(t)} for t in kids(0)}

    def hand(self, folder, name, songs):
        add = ("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
               "isExplicitlyExported) VALUES (?, ?, 1, 0, 0, 1)")
        at = lambda: self.q("SELECT id FROM Playlist WHERE title = ? AND parentListId = 0", folder)
        if not at():
            self.his(add, folder, 0)
        self.his(add, name, at()[0][0])
        for s in songs:
            self.add(name, s, parent=at()[0][0])

    def leave(self, folder, name, songs):
        at = self.q("SELECT id FROM Playlist WHERE title = ? AND parentListId = 0", folder)[0][0]
        self.his("DELETE FROM PlaylistEntity WHERE listId = (SELECT id FROM Playlist WHERE title = ? AND "
                 "parentListId = ?)", name, at)
        for s in songs:
            self.add(name, s, parent=at)

    def test_a_folder_renamed_in_the_crate_is_the_same_one_there(self):
        self.run_([WARM], [SHOW])
        was = self.q("SELECT id FROM Playlist WHERE title = ?", SHOW[1])
        self.run_([WARM], [("f1", "Main room", ["p1"])])
        self.assertEqual(self.q("SELECT id FROM Playlist WHERE title = 'Main room'"), was)

    def test_a_new_folder_of_yours_with_the_number_of_one_deleted_is_yours(self):
        self.run_([WARM], [SHOW])
        at = self.q("SELECT id FROM Playlist WHERE title = ?", SHOW[1])[0][0]
        self.his("DELETE FROM PlaylistEntity WHERE listId IN (SELECT id FROM Playlist WHERE parentListId = ?)", at)
        self.his("DELETE FROM Playlist WHERE id = ?", at)
        self.his("INSERT INTO Playlist (id, title, parentListId, isPersisted, nextListId, lastEditTime, "
                 "isExplicitlyExported) VALUES (?, 'Untitled', 0, 1, 0, 0, 1)", at)
        self.run_([WARM], [SHOW])
        now = self.look()
        self.assertEqual((now["Untitled"], now[SHOW[1]]), ({}, self.named(WARM)))
        self.run_([], [])
        self.assertIn("Untitled", self.look())

    def test_the_same_with_no_folders_as_before(self):
        self.run_([WARM, LOOSE], [])
        self.assertEqual(self.look()[ledger.MINE], self.named(WARM, LOOSE))
        with open(os.path.join(self.dir, "dj-lists-written.json")) as f:
            self.assertNotIn('"folders"', f.read())


class OnTheUsb:
    """Both of the USB's rekordbox libraries: the newer one (exportLibrary.db) and the older one (export.pdb)."""
    told = True  # (a whole run knows what the newer library had before it; a sync of its parts may not)

    def setUp(self):
        super().setUp()
        import rekordbox_pdb
        import test_usb_dedupe
        self.pdb, self.blank = rekordbox_pdb, test_usb_dedupe.older
        self.run_([], [])
        self.file = os.path.join(os.path.dirname(self.db), "export.pdb")
        with open(self.file, "wb") as f:
            f.write(self.blank({}, {}))

    def job(self, mine, folders):
        return {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.dir, "dj-backups"),
                "songs": [th.song(r, self.g[r]) for r in RELS], "mine": mine, "folders": folders,
                "lists": [["House", [r for r in RELS if self.g[r] == "House"]]]}

    def run_(self, mine, folders):
        job = json.loads(json.dumps(self.job(mine, folders)))
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            got = self.rb.crate_lists(job) if hasattr(self, "file") else None
            self.rb.one(job, is_open=lambda: False)
            return self.rb.older(job, is_open=lambda: False, before=got[0] if got and self.told else None)

    def state(self):
        with open(self.file, "rb") as f:
            return self.sql("SELECT * FROM playlist"), self.sql("SELECT * FROM playlist_content"), \
                hashlib.sha256(f.read()).hexdigest()

    def newer(self):
        name = {r[0]: r[1] for r in self.sql("SELECT playlist_id, name FROM playlist")}
        kids = lambda p: [r[0] for r in self.sql(
            "SELECT playlist_id FROM playlist WHERE playlist_id_parent = :p ORDER BY sequenceNo", p=p)]
        held = lambda p: [r[0] for r in self.sql(
            "SELECT c.fileName FROM playlist_content pc JOIN content c USING (content_id) WHERE playlist_id = :p "
            "ORDER BY pc.sequenceNo", p=p)]
        return {name[t]: {name[p]: held(p) for p in kids(t)} for t in kids(0)}

    def read(self):
        with open(self.file, "rb") as f:
            return self.pdb.Pdb(f.read())

    def older(self):
        p = self.read()
        tree, songs = self.pdb.tree(p), {x[3]: os.path.basename(x[4]) for x in self.pdb.tracks(p)}
        kids = lambda up: sorted((i for i, r in tree.items() if r["parent"] == up), key=lambda i: tree[i]["seq"])
        held = {i: [songs[e[1]] for e in sorted(es)] for i, es in self.pdb.entries(p).items()}
        return {tree[t]["name"]: {tree[i]["name"]: held.get(i, []) for i in kids(t)} for t in kids(0)}

    def edit(self, do):
        """An edit in the older library alone: do(its rows, {name: number} of its playlists, of its songs)."""
        p = self.read()
        do(p, {r["name"]: i for i, r in self.pdb.tree(p).items()},
           {os.path.basename(x[4]): x[3] for x in self.pdb.tracks(p)})
        with open(self.file, "wb") as f:
            f.write(p.done())

    def hold(self, p, id, songs):
        for _, _, pg, i, _ in self.pdb.entries(p).get(id, []):
            p.drop(pg, i)
        for n, t in enumerate(songs, 1):
            p.add(self.pdb.ENTRIES, lambda shift: self.pdb.entry_row({"n": n, "track": t, "list": id}, shift))


@alone
@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class InRekordboxOnTheUsb(Rules, OnTheUsb, th.RekordboxUsbHand):
    hands = ()

    def look(self):
        out, old = self.newer(), self.older()
        for n in self.hands:  # (made by hand in the newer one alone, as a deck does: The Crate never carries it over)
            self.assertNotIn(n, old)
        self.assertEqual(old, {n: x for n, x in out.items() if n not in self.hands and (x or n in old)})
        return out

    def hand(self, folder, name, songs):
        add = ("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
               "VALUES (90, :n, 0, :a, :p)")
        at = lambda: self.sql("SELECT playlist_id FROM playlist WHERE name = :n AND playlist_id_parent = 0", n=folder)
        if not at():
            self.sql(add, n=folder, a=1, p=0)
            self.hands += (folder,)
        self.sql(add, n=name, a=0, p=at()[0][0])
        for s in songs:
            self.sql("INSERT INTO playlist_content SELECT p.playlist_id, c.content_id, 1 FROM playlist p, content c "
                     "WHERE p.name = :n AND p.playlist_id_parent = :p AND c.fileName = :s", n=name, p=at()[0][0], s=s)

    def leave(self, folder, name, songs):  # (in both libraries, as rekordbox does)
        at = self.sql("SELECT p.playlist_id FROM playlist p JOIN playlist t ON t.playlist_id = p.playlist_id_parent "
                      "WHERE p.name = :n AND t.name = :f AND t.playlist_id_parent = 0", n=name, f=folder)[0][0]
        self.sql("DELETE FROM playlist_content WHERE playlist_id = :p", p=at)
        for n, s in enumerate(songs, 1):
            self.sql("INSERT INTO playlist_content (playlist_id, content_id, sequenceNo) SELECT :p, content_id, :n "
                     "FROM content WHERE fileName = :s", p=at, n=n, s=s)
        self.edit(lambda p, lists, ids: self.hold(p, at, [ids[s] for s in songs]))

    def test_a_folder_renamed_in_the_crate_is_the_same_one_there(self):
        self.run_([WARM], [SHOW])
        q = "SELECT playlist_id FROM playlist WHERE name = :n"
        was = self.sql(q, n=SHOW[1])
        self.run_([WARM], [("f1", "Main room", ["p1"])])
        self.assertEqual(self.sql(q, n="Main room"), was)

    def test_the_older_library_catches_up_after_a_run_it_missed(self):
        """rekordbox was opened between the two: the folder is out of the newer library only."""
        self.run_([WARM, LOOSE], [SHOW])
        with mock.patch.object(self.rb, "mac", lambda job, master=None: {}):
            self.rb.one(json.loads(json.dumps(self.job([LOOSE], []))), is_open=lambda: False)
        self.run_([LOOSE], [])
        self.assertNotIn(SHOW[1], self.look())  # (look() holds the two against each other)

    def test_a_song_is_in_both_libraries_lists_or_in_neither(self):
        """rekordbox 7.3 brings the two in step itself, and makes a second list where they differ: the same songs, by
        the same numbers, in the same order, also after songs came into the newer one alone."""
        self.g = {r: g for r, g in self.g.items() if r != "c.mp3"}
        mine = [(WARM[0], WARM[1], ["b.mp3", "gone.mp3", "c.mp3", "a.mp3"])]
        with mock.patch.dict(globals(), RELS=["a.mp3", "b.mp3"]):  # (c is not on the USB yet)
            self.run_(mine, [SHOW])
            self.assertEqual(self.look()[SHOW[1]], {WARM[1]: ["b.mp3", "a.mp3"]})
        self.g["c.mp3"] = "House"
        with mock.patch.object(self.rb, "older", lambda *a, **k: self.rb.OPEN):
            self.run_(mine, [SHOW])
        self.assertEqual(self.newer()[SHOW[1]], {WARM[1]: ["b.mp3", "c.mp3", "a.mp3"]})
        self.run_(mine, [SHOW])
        self.assertEqual(self.look()[SHOW[1]], {WARM[1]: ["b.mp3", "c.mp3", "a.mp3"]})
        p = self.read()
        path = {x[3]: x[4] for x in self.pdb.tracks(p)}
        self.assertEqual(path, dict(self.sql("SELECT content_id, path FROM content")))
        self.assertEqual({i: [(e[0], e[1]) for e in sorted(es)] for i, es in self.pdb.entries(p).items() if es},
                         {i: [tuple(r) for r in self.sql("SELECT sequenceNo, content_id FROM playlist_content WHERE "
                                                         "playlist_id = :p ORDER BY sequenceNo", p=i)]
                          for i, in self.sql("SELECT DISTINCT playlist_id FROM playlist_content")})


@alone
@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class TheOlderLibraryByHand(OnTheUsb, th.RekordboxUsbHand):
    """Playlists changed in the older library (an older rekordbox, a deck): it is built on as it is now. What is yours
    stays, a playlist of The Crate's that you changed there stays as you left it, and all the rest comes in step."""
    HIS = {"Untitled Folder": {"Untitled Playlist": []}, "Mine": {"Warm": ["b.mp3", "a.mp3"]}}
    named = staticmethod(lambda *lists: {n: songs for _, n, songs in lists})

    def list_(self, p, id, name, parent, seq, songs=(), folder=False):
        row = {"parent": parent, "seq": seq, "id": id, "folder": folder, "name": name}
        old = self.pdb.tree(p).get(id)
        if old:
            p.drop(old["page"], old["row"])
        p.add(self.pdb.TREE, lambda shift: self.pdb.tree_row(row, shift))
        if not folder:
            self.hold(p, id, songs)

    def takeout(self, p, id):
        self.hold(p, id, [])
        r = self.pdb.tree(p)[id]
        p.drop(r["page"], r["row"])

    def his(self, at=500):
        """His own folders and lists, made in the older library alone (numbered from `at`)."""
        def do(p, lists, songs):
            for n, (folder, held) in enumerate(self.HIS.items()):
                self.list_(p, at + 10 * n, folder, 0, 40 + n, folder=True)
                for m, (name, rels) in enumerate(held.items(), 1):
                    self.list_(p, at + 10 * n + m, name, at + 10 * n, m, [songs[r] for r in rels])
        self.edit(do)

    def rows(self, names):
        """The very bytes of these lists' rows, with where they are."""
        p = self.read()
        t, e = self.pdb.tree(p), self.pdb.entries(p)
        got = [k for k, r in t.items() if r["name"] in names]
        return {(k, r[2], r[3]): bytes(p.d[r[4]:r[4] + 12]) for k in got for r in e.get(k, [])} | {
            (k, t[k]["page"], t[k]["row"], "row"): bytes(p.d[t[k]["at"]:t[k]["at"] + 24]) for k in got}

    def settled(self, *run):
        """A second run writes nothing."""
        was = self.state()
        self.assertEqual(self.run_(*run), "")
        self.assertEqual(self.state(), was)

    def test_your_own_there_stay_to_the_byte(self):
        self.run_([LOOSE], [])
        self.his()
        names = [n for f, held in self.HIS.items() for n in (f, *held)]
        was = self.rows(names)
        self.assertGreater(len(was), len(names))
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        now = self.older()
        self.assertEqual({n: now[n] for n in self.HIS}, self.HIS)
        self.assertEqual(now[SHOW[1]], self.named(WARM, PEAK))
        self.settled([WARM, PEAK, LOOSE], [SHOW])
        self.run_([LOOSE], [])
        self.assertEqual({n: x for n, x in self.older().items() if n not in self.HIS}, self.newer())
        self.assertEqual(self.rows(names), was)

    def test_a_number_used_there_is_never_used_again(self):
        self.run_([LOOSE], [])
        self.his(at=self.sql("SELECT max(playlist_id) FROM playlist")[0][0] + 1)  # (the very next ones)
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        now = self.older()
        self.assertEqual({n: now[n] for n in self.HIS}, self.HIS)
        self.assertEqual({n: x for n, x in now.items() if n not in self.HIS}, self.newer())

    def test_one_list_changed_there_alone_waits_and_the_rest_goes_on(self):
        self.run_([WARM, PEAK, LOOSE], [SHOW])
        self.edit(lambda p, lists, songs: self.hold(p, lists[WARM[1]], [songs["b.mp3"]]))
        was = self.rows([WARM[1]])
        more = (PEAK[0], PEAK[1], ["b.mp3", "c.mp3"])
        said = self.run_([WARM, more, LOOSE], [SHOW])
        self.assertIn("kept as you changed it there: " + WARM[1], said)
        self.assertEqual(self.older()[SHOW[1]], {WARM[1]: ["b.mp3"], PEAK[1]: more[2]})
        self.assertEqual(self.newer()[SHOW[1]], self.named(WARM, more))
        self.settled([WARM, more, LOOSE], [SHOW])
        again = (WARM[0], WARM[1], ["c.mp3", "a.mp3", "b.mp3"])  # (The Crate changes that one too: yours stays there)
        self.run_([again, more, LOOSE], [SHOW])
        self.assertEqual(self.older()[SHOW[1]][WARM[1]], ["b.mp3"])
        self.assertEqual(self.rows([WARM[1]]), was)
        self.settled([again, more, LOOSE], [SHOW])

    def test_an_order_of_yours_in_both_and_an_empty_list_only_the_newer_one_has(self):
        """The case of Dec 26: he put a list in another order (rekordbox wrote both libraries), then made an empty one
        in The Crate's own folder, which is in the newer library alone until later."""
        self.run_([LOOSE], [])
        house = self.pid("House")
        for n, r in enumerate(("b.mp3", "a.mp3"), 1):
            self.sql("UPDATE playlist_content SET sequenceNo = :n WHERE playlist_id = :p AND content_id = :c", n=n,
                     p=house, c=self.cid(r))
        self.edit(lambda p, lists, songs: self.hold(p, lists["House"], [songs["b.mp3"], songs["a.mp3"]]))
        self.sql("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                 "VALUES (90, 'Untitled Playlist', 0, 0, :t)", t=self.top())
        for _ in range(2):
            self.assertNotIn("kept as", self.run_([WARM, LOOSE], [SHOW]))
            now = self.newer()
            self.assertEqual(now[self.rb.FOLDER], {"House": ["b.mp3", "a.mp3"], "Untitled Playlist": []})
            self.assertEqual(now[SHOW[1]], self.named(WARM))
            self.assertEqual(self.older(), now)
        self.settled([WARM, LOOSE], [SHOW])

    def test_a_folder_and_a_list_of_yours_inside_the_crates_folders_stay(self):
        self.run_([WARM], [SHOW])

        def do(p, lists, songs):
            self.list_(p, 600, "Sub", lists[SHOW[1]], 5, folder=True)
            self.list_(p, 601, "In it", 600, 0, [songs["b.mp3"]])
            self.list_(p, 602, "By hand", lists[self.rb.FOLDER], 7, [songs["c.mp3"]])
        self.edit(do)
        names = ["Sub", "In it", "By hand"]
        was = self.rows(names)
        for run in (([WARM, PEAK], [SHOW]), ([WARM, PEAK], [SHOW]), ([], [])):
            self.run_(*run)
            self.assertEqual({k[0] for k in self.rows(names)}, {600, 601, 602})
            t = self.pdb.tree(self.read())
            self.assertEqual((t[601]["parent"], t[t[600]["parent"]]["name"]), (600, SHOW[1]))
            self.assertEqual(self.older()[self.rb.FOLDER]["By hand"], ["c.mp3"])
        self.assertEqual({k: v for k, v in self.rows(names).items() if k[0] == 601},
                         {k: v for k, v in was.items() if k[0] == 601})
        self.settled([], [])

    def test_a_list_taken_out_or_moved_out_there_stays_so(self):
        self.run_([WARM, PEAK, LOOSE], [SHOW])

        def do(p, lists, songs):
            self.takeout(p, lists[PEAK[1]])
            self.list_(p, lists[WARM[1]], WARM[1], 0, 30, [songs["a.mp3"]])
        self.edit(do)
        more = (LOOSE[0], LOOSE[1], ["a.mp3", "b.mp3"])
        self.run_([WARM, PEAK, more], [SHOW])
        p = self.read()
        t = self.pdb.tree(p)
        self.assertEqual([r["parent"] for r in t.values() if r["name"] == WARM[1]], [0])
        self.assertNotIn(PEAK[1], [r["name"] for r in t.values()])
        self.assertEqual(self.older()[ledger.MINE], self.named(more))
        self.assertEqual(self.newer()[SHOW[1]], self.named(WARM, PEAK))
        self.settled([WARM, PEAK, more], [SHOW])

    def test_the_folders_name_and_the_order_you_gave_them_there_stay(self):
        self.run_([WARM, PEAK], [SHOW])

        def do(p, lists, songs):
            self.list_(p, lists[SHOW[1]], "My night", 0, 20, folder=True)
            for name, seq in ((WARM[1], 1), (PEAK[1], 0)):
                r = self.pdb.tree(p)[lists[name]]
                p.drop(r["page"], r["row"])
                p.add(self.pdb.TREE, lambda shift: self.pdb.tree_row(dict(r, id=lists[name], seq=seq), shift))
        self.edit(do)
        three = ("p4", "Late", ["c.mp3"])
        self.run_([WARM, PEAK, three], [("f1", SHOW[1], ["p1", "p2", "p4"])])
        now = self.older()
        self.assertNotIn(SHOW[1], now)
        self.assertEqual(list(now["My night"].items())[:2], [PEAK[1:], WARM[1:]])
        self.assertEqual(now["My night"], self.named(WARM, PEAK, three))
        self.settled([WARM, PEAK, three], [("f1", SHOW[1], ["p1", "p2", "p4"])])

    def test_a_song_of_yours_in_the_crates_list_stays_in_both(self):
        self.run_([LOOSE], [])
        self.sql("INSERT INTO content (content_id, title, path, fileName) "
                 "VALUES (900, 'His', '/Other/his.mp3', 'his.mp3')")
        self.add("House", "his.mp3")

        def do(p, lists, songs):
            p.add(self.pdb.TRACKS, lambda shift: self.pdb.track_row(
                {"id": 900, "path": "/Other/his.mp3", "title": "His", "fileName": "his.mp3"}, shift))
            self.hold(p, lists["House"], [songs["a.mp3"], songs["b.mp3"], 900])
        self.edit(do)
        self.assertNotIn("kept as", self.run_([WARM, LOOSE], [SHOW]))
        self.assertEqual(self.older(), self.newer())
        self.assertIn("his.mp3", self.older()[self.rb.FOLDER]["House"])
        self.settled([WARM, LOOSE], [SHOW])

    def test_what_was_noted_before_knew_only_names(self):
        """A record of the version before this one: {"lists": [[name, [songs]]]}, for The Crate's folder alone."""
        self.run_([LOOSE], [])
        self.edit(lambda p, lists, songs: self.hold(p, lists["House"], [songs["b.mp3"]]))
        with open(os.path.join(self.dir, "dj-lists-written.json")) as f:
            d = json.load(f)
        for k in d:
            if k.startswith("pdb@"):
                d[k] = {"lists": d[k]["lists"]}
        with open(os.path.join(self.dir, "dj-lists-written.json"), "w") as f:
            json.dump(d, f)
        self.run_([WARM, LOOSE], [SHOW])
        self.assertEqual(self.older(), {**self.newer(), self.rb.FOLDER: {"House": ["b.mp3"]}})
        self.settled([WARM, LOOSE], [SHOW])

    def test_a_stick_renamed_in_finder_keeps_its_record(self):
        self.run_([LOOSE], [])
        notes = lambda: sorted(k for k in ledger.load(self.dir) if k.startswith("pdb@"))
        had, was = notes(), self.usb
        self.usb = os.path.join(self.tmp, "LEXAR 2")
        os.rename(was, self.usb)
        self.db, self.file = (f.replace(was, self.usb, 1) for f in (self.db, self.file))
        self.edit(lambda p, lists, songs: self.hold(p, lists["House"], [songs["b.mp3"]]))
        self.assertIn("kept as you changed it there: House", self.run_([WARM, LOOSE], [SHOW]))
        self.assertEqual(self.older(), {**self.newer(), self.rb.FOLDER: {"House": ["b.mp3"]}})
        self.assertEqual(notes(), had)

    def test_a_file_that_cant_be_read_is_left_and_said(self):
        self.run_([LOOSE], [])
        with open(self.file, "rb") as f:
            whole = f.read()
        for data in (whole[:len(whole) // 2 + 100], whole[:20], b"", b"\xff" * len(whole)):
            with open(self.file, "wb") as f:
                f.write(data)
            with self.assertRaises(RuntimeError) as e:
                self.run_([WARM, LOOSE], [SHOW])
            self.assertIn("was left as it was", str(e.exception))
            with open(self.file, "rb") as f:
                self.assertEqual(f.read(), data)


class TheOlderLibraryByHandAlone(TheOlderLibraryByHand):
    """The same where what the newer library had before is not known."""
    told = False


@alone
@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class ChangedInBoth(OnTheUsb, th.RekordboxUsbHand):
    def test_the_later_edit_is_the_newer_librarys(self):
        self.run_([LOOSE], [])
        self.edit(lambda p, lists, songs: self.hold(p, lists["House"], [songs["b.mp3"]]))
        self.run_([LOOSE], [])
        self.assertEqual(self.older()[self.rb.FOLDER]["House"], ["b.mp3"])
        self.drop("House", "b.mp3")
        self.run_([LOOSE], [])
        self.assertEqual(self.newer()[self.rb.FOLDER]["House"], ["a.mp3"])
        self.assertEqual(self.older(), self.newer())


@alone
@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class InRekordboxOnTheMac(Rules, th.RekordboxMacHand):
    def run_(self, mine, folders):
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [th.song(r, self.g[r]) for r in RELS], "mine": mine, "folders": folders,
               "lists": [["House", [r for r in RELS if self.g[r] == "House"]]]}
        self.rb.sync(self.db, json.loads(json.dumps(job)), self.models, lambda: 0, self.file)
        self.db.session.expire_all()

    def state(self):
        return sorted((p.ID, p.Name, p.Seq, p.ParentID, str(p.updated_at)) for p in self.db.get_playlist()), \
            sorted((s.ID, s.PlaylistID, s.ContentID, s.TrackNo) for s in self.db.get_playlist_songs())

    def look(self):
        kids = lambda p: sorted(self.db.get_playlist(ParentID=p), key=lambda x: x.Seq)
        held = lambda p: [os.path.basename(s.Content.FolderPath) for s in sorted(p.Songs, key=lambda x: x.TrackNo)]
        return {t.Name: {p.Name: held(p) for p in kids(t.ID)} for t in kids("root")}

    def hand(self, folder, name, songs):
        at = lambda: self.db.get_playlist(Name=folder, ParentID="root").first()
        p = self.db.create_playlist(name, parent=at() or self.db.create_playlist_folder(folder))
        for s in songs:
            self.db.add_to_playlist(p, self.db.get_content(FolderPath=os.path.join(self.src, s)).one().ID)
        self.db.session.commit()

    def leave(self, folder, name, songs):
        p = self.db.get_playlist(Name=name, ParentID=self.db.get_playlist(Name=folder, ParentID="root").one().ID).one()
        for s in list(p.Songs):
            self.db.remove_from_playlist(p, s)
        for s in songs:
            self.db.add_to_playlist(p, self.db.get_content(FolderPath=os.path.join(self.src, s)).one().ID)
        self.db.session.commit()
        self.db.session.expire_all()


@alone
class InSerato(Rules, th.SeratoHand):
    name = staticmethod(lambda n: n.replace("/", "-"))

    def run_(self, mine, folders):
        lists = [["House", [r for r in RELS if self.g[r] == "House"]]]
        self.se.write(self.usb, [th.song(r, self.g[r]) for r in RELS], lists, self.dir, mine=mine, folders=folders)

    def files(self):
        out = {}
        for f in os.listdir(self.sub):
            with open(os.path.join(self.sub, f), "rb") as fh:
                out[f] = fh.read()
        return out

    def state(self):
        return self.files()

    def look(self):
        out, first = {}, self.name("Friday 1/2%%Openers/Warm.crate")
        for f, data in sorted(self.files().items(), key=lambda x: x[0] != first):
            top, _, name = f[:-6].partition("%%")
            got = out.setdefault(top, {})
            if name:
                got[name] = [os.path.basename(p) for p in self.se.tracks(data)]
        return out

    def hand(self, folder, name, songs):
        for f, rels in ((folder, ()), (folder + "%%" + name, songs)):
            if not os.path.exists(os.path.join(self.sub, f + ".crate")):
                with open(os.path.join(self.sub, f + ".crate"), "wb") as fh:
                    fh.write(self.se.crate(["SoundCloud Sync/" + r for r in rels]))

    def leave(self, folder, name, songs):
        with open(os.path.join(self.sub, f"{folder}%%{name}.crate"), "wb") as fh:
            fh.write(self.se.crate(["SoundCloud Sync/" + r for r in songs]))


class Others(Rules, to.Base):
    name = staticmethod(lambda n: n.replace("/", "-"))
    KIND = None

    def setUp(self):
        super().setUp()
        if self.KIND is None:
            self.skipTest("the rules are run on each library below")
        self.write_nml([self.entry(r) for r in RELS])
        self.write_vdj([self.vsong(r) for r in RELS])

    def run_(self, mine, folders):
        at = [self.dir, self.src, [{"rel": r, "title": r} for r in RELS], [("House", ["a.mp3", "b.aiff"])], mine]
        more = lambda dry: otherdj.write_library(self.KIND, self.lib, *at, self.backups, dry=dry, folders=folders)
        was = self.look()
        said = more(True)
        self.assertEqual(self.look(), was)  # (a look ahead writes nothing)
        now = more(False)
        self.assertEqual(bool(said["lists"]), "playlist" in now)  # (and says what the run then does)


class InTraktor(Others):
    KIND = "traktor"
    lib = property(lambda self: self.nml)

    def state(self):
        return to.raw(self.nml)

    def look(self):
        root = ET.parse(self.nml).getroot().find("PLAYLISTS").find("NODE")
        held = lambda n: [k.get("KEY").rsplit(":", 1)[1] for k in n.iter("PRIMARYKEY")]
        return {t.get("NAME"): {n.get("NAME"): held(n) for n in t.find("SUBNODES")}
                for t in root.find("SUBNODES") if t.get("TYPE") == "FOLDER"}

    def hand(self, folder, name, songs):
        tree = ET.parse(self.nml)
        subs = tree.getroot().find("PLAYLISTS").find("NODE").find("SUBNODES")
        t = next((t for t in subs if t.get("NAME") == folder), None)
        if t is None:
            t = ET.SubElement(subs, "NODE", TYPE="FOLDER", NAME=folder)
            ET.SubElement(t, "SUBNODES", COUNT="0")
        n = ET.SubElement(t.find("SUBNODES"), "NODE", TYPE="PLAYLIST", NAME=name)
        p = ET.SubElement(n, "PLAYLIST", ENTRIES=str(len(songs)), TYPE="LIST", UUID="hand")
        for s in songs:
            ET.SubElement(ET.SubElement(p, "ENTRY"), "PRIMARYKEY", TYPE="TRACK", KEY=self.key(s))
        t.find("SUBNODES").set("COUNT", str(len(t.find("SUBNODES"))))
        tree.write(self.nml, encoding="UTF-8", xml_declaration=True)

    def leave(self, folder, name, songs):
        tree = ET.parse(self.nml)
        at = lambda up, n: next(x for x in up.find("SUBNODES") if x.get("NAME") == n)
        p = at(at(tree.getroot().find("PLAYLISTS").find("NODE"), folder), name).find("PLAYLIST")
        for e in p.findall("ENTRY"):
            p.remove(e)
        for s in songs:
            ET.SubElement(ET.SubElement(p, "ENTRY"), "PRIMARYKEY", TYPE="TRACK", KEY=self.key(s))
        p.set("ENTRIES", str(len(songs)))
        tree.write(self.nml, encoding="UTF-8", xml_declaration=True)


class InVirtualDJ(Others):
    KIND = "vdj"
    lib = property(lambda self: self.vdj)

    def state(self):
        top = otherdj.mylists(self.vdj)
        return {os.path.join(d, f): to.raw(os.path.join(d, f)) for d, _, fs in os.walk(top) for f in fs}

    def look(self):
        top, out = otherdj.mylists(self.vdj), {}
        for t in sorted(os.listdir(top)) if os.path.isdir(top) else ():
            if os.path.isdir(os.path.join(top, t)):
                out[t] = {f[:-10]: [os.path.basename(p) for p in otherdj._vread_list(os.path.join(top, t, f))]
                          for f in sorted(os.listdir(os.path.join(top, t)), reverse=True)}
        return out

    def hand(self, folder, name, songs):
        to.put(os.path.join(otherdj.mylists(self.vdj), folder, name + ".vdjfolder"),
               '<?xml version="1.0" encoding="UTF-8"?>\r\n<VirtualFolder noDuplicates="no">\r\n' + "".join(
                   f'  <song path="{self.path(s)}" size="4096" />\r\n' for s in songs) + "</VirtualFolder>\r\n")
    leave = hand


class Store(unittest.TestCase):
    """The folders in The Crate itself (my-playlists.json)."""
    def setUp(self):
        th.Base.setUp(self)
        self.addCleanup(th.Base.tearDown, self)

    def test_make_rename_put_in_and_remove(self):
        a, b = (mp.create(self.dir, n)[0]["id"] for n in ("Warm up", "Peak"))
        f, no = mp.folder_create(self.dir, " Show \n 1 ", [a])
        self.assertIsNone(no)
        self.assertEqual(f["name"], "Show 1")
        self.assertEqual(mp.folder_create(self.dir, "show 1")[0]["name"], "show 1 (2)")
        self.assertEqual(mp.folder_create(self.dir, "The Crate")[0]["name"], "The Crate (2)")  # (The Crate's own)
        self.assertEqual(mp.folders(self.dir)[0], (f["id"], "Show 1", [a]))
        self.assertEqual({p["id"]: p["folder"] for p in mp.view(self.dir)}, {a: f["id"], b: ""})
        self.assertTrue(mp.put_in(self.dir, b, f["id"]))
        self.assertIsNone(mp.put_in(self.dir, b, "nope"))
        self.assertEqual(sorted(mp.folders(self.dir)[0][2]), sorted([a, b]))
        self.assertTrue(mp.put_in(self.dir, b))
        self.assertEqual(mp.folder_rename(self.dir, f["id"], "Main"), "Main")
        self.assertIsNone(mp.folder_rename(self.dir, f["id"], "  "))
        self.assertTrue(mp.folder_remove(self.dir, f["id"]))
        self.assertFalse(mp.folder_remove(self.dir, f["id"]))
        self.assertEqual({p["id"]: p["folder"] for p in mp.view(self.dir)}, {a: "", b: ""})  # (its playlists stay)

    def test_a_folder_alone_counts_as_a_change(self):
        lists, mine = [("House", ["a.mp3"])], [("p1", "Warm up", ["a.mp3"])]
        safesync.lists_sent(self.dir, lists, mine)
        self.assertEqual(safesync.lists_changed(self.dir, lists, mine), 0)
        self.assertEqual(safesync.lists_changed(self.dir, lists, mine, folders=[("f1", "Show", ["p1"])]), 1)
        safesync.lists_sent(self.dir, lists, mine, [("f1", "Show", ["p1"])])
        self.assertEqual(safesync.lists_changed(self.dir, lists, mine, folders=[("f1", "Show", ["p1"])]), 0)


class Pages(unittest.TestCase):
    """The Mac page and the phone: the changes to folders, and what each is told."""
    def setUp(self):
        th.Base.setUp(self)
        self.addCleanup(th.Base.tearDown, self)
        import app
        self.app, self.told = app, []
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app.dj, "library", lambda d, o: []),
                  mock.patch.object(app, "dj_change", lambda *a: self.told.append(a))):
            p.start()
            self.addCleanup(p.stop)

    def do(self, **body):
        return self.app.my_lists_do(body)

    def test_each_change(self):
        a, b = (self.do(op="create", name=n)[0]["made"] for n in ("Warm up", "Peak"))
        self.told.clear()
        got = self.do(op="folder", name="Show", ids=[a])[0]
        f = got["folder"]
        self.assertEqual(got["folders"], [{"id": f, "name": "Show"}])
        self.assertEqual({p["name"]: p["folder"] for p in got["lists"]}, {"Warm up": f, "Peak": ""})
        self.assertEqual({p["folder"] for p in self.do(op="putIn", id=b, folder=f)[0]["lists"]}, {f})
        self.assertEqual(self.do(op="putIn", id=b, folder="")[0]["lists"][0]["folder"], "")
        self.assertEqual(self.do(op="folderName", id=f, name="Main")[0]["folders"], [{"id": f, "name": "Main"}])
        self.assertEqual(len(self.told), 4)  # (each one goes on to the decks)
        self.assertEqual(self.do(op="folderName", id=f, name=" ")[1], "Type a name.")
        self.assertEqual(self.do(op="folderName", id="nope", name="X")[1], "That folder is gone.")
        self.assertEqual(self.do(op="putIn", id="nope", folder=f)[1], "That playlist is gone.")
        gone = self.do(op="folderGone", id=f)[0]
        self.assertEqual((gone["folders"], len(gone["lists"])), ([], 2))  # (its playlists stay)
        self.assertEqual(self.do(op="folderGone", id=f)[1], "That folder is gone.")

    def test_the_phone_is_told_at_home(self):
        a = self.do(op="create", name="Warm up")[0]["made"]
        plain = listsync.look(self.dir)
        self.assertEqual(plain["folders"], [])
        f = self.do(op="folder", name="Show", ids=[a])[0]["folder"]
        got = listsync.look(self.dir)
        self.assertEqual(got["folders"], [{"id": f, "name": "Show", "lists": [a]}])
        self.assertNotEqual(got["v"], plain["v"])  # (else a phone that has the lists would never hear of it)
        self.assertEqual(got["lists"], plain["lists"])  # (what the account is sent stays as it was)

    def test_both_pages_have_each_change(self):
        with open(os.path.join(HERE, "mylists.js")) as a, open(os.path.join(HERE, "dj.html")) as b:
            mac = a.read() + b.read()
        with open(os.path.join(HERE, "m.html")) as c:
            phone = c.read()
        for page in (mac, phone):
            for op in ("folder", "folderName", "folderGone", "putIn"):
                self.assertIn(f"'{op}'", page)


del Others  # (only the two it is for)

if __name__ == "__main__":
    unittest.main()
