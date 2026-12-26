"""Safe sync (safesync.py): Update DJ apps & USB' "What will change" sheet and every sync's restore point.
  1. a cue two apps changed, where the newer edit would replace yours, waits for your Go (in every place), and
     asks again on every run until you say Go (never a loop that writes it); "Don't ask again for cues": it goes
  2. the playlists a sync would change are counted from the ones it last sent; the sheet's counts are the real
     sync run dry (the same code), for every song bound for any deck, Serato and smart cues too
  3. every sync is a row of Sync history; its Undo puts back only what still holds what that sync wrote, in
     rekordbox, the USB's libraries, Engine DJ, the ANLZ files, Serato's tags and The Crate's crates; whatever you
     changed since stays as you have it and is counted; Redo takes the Undo back; never with a DJ app open; a
     file a record-level Undo can't cover is never swapped back once it changed; Put them back's own repair is
     never part of it; at most 10 restore points within a size cap, each with its size
  4. after an Undo the automatic syncs wait for your press (a day at most), so it isn't redone behind your back
  5. the sheet's asks are options that never start a sync
  6. Serato hot cues you set or moved in Serato come into the shared cues (so every other app gets them), through
     Guard like any other app's; the first read after an upgrade brings nothing in, it asks"""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest import mock

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)
import cues, dj, engine, engineseen, rekordbox, rekordbox_usb, safesync, serato, seratoswap, smartcues
import place as songplace
from test_cue_redo import BAR, DOWN, OLD
from test_otherdj import LEAD, big, measure
from test_smartcues import Fake, fake_apply

REL = "song.aiff"
A = {"ms": 4000, "name": "Deck"}
MP3 = b"\xff\xfb\x90\x00" + b"\x00" * 4000
HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
PDB_WRITE = safesync._pdb_write  # (the real one: History stands in its own)


def place(name, kind, have, t=1.0):
    return cues.Place(name, kind, {REL: {"cues": {k: cues.project(kind, k, v, REL) for k, v in have.items()},
                                         "time": t, "times": {}}}, True)


def put(f, text):
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w") as out:
        out.write(text)


def text(f):
    with open(f) as got:
        return got.read()


def sql(db, query, args=()):
    os.makedirs(os.path.dirname(db), exist_ok=True)
    con = sqlite3.connect(db)
    try:
        if args or not query.count(";") > 1:
            rows = con.execute(query, args).fetchall()
        else:
            con.executescript(query)
            rows = []
        con.commit()
        return rows
    finally:
        con.close()


def song(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(MP3)
    serato.add_cues(path, {})


class Guarded(unittest.TestCase):
    """1: the cue of yours a newer edit would replace."""

    def setUp(self):
        self.was = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", self.was)

    def both_changed(self):
        mac, eng = place("mac", "mac", {"hot:A": A}), place("engine@LEXAR", "engine", {"hot:A": A})
        truth = {"hot:A": dict(A)}
        bases = {p.name: {"hot:A": cues.project(p.kind, "hot:A", A, REL)} for p in (mac, eng)}
        mac.have[REL]["cues"]["hot:A"] = cues.project("mac", "hot:A", {"ms": 8000, "name": "Mine"}, REL)
        mac.have[REL]["times"]["hot:A"] = 10.0
        eng.have[REL]["cues"]["hot:A"] = cues.project("engine", "hot:A", {"ms": 12000, "name": "Deck"}, REL)
        eng.have[REL]["times"]["hot:A"] = 20.0
        return [mac, eng], truth, bases

    def test_a_cue_of_yours_waits_and_is_asked_again_until_go(self):
        for run in range(3):  # (every run: still held, nothing written, no loop)
            cues.GUARD = safesync.Guard()
            places, truth, bases = self.both_changed()
            w, _ = cues.merge(REL, places, truth, bases, [], set(), {})
            self.assertEqual(w, {}, run)
            self.assertEqual(truth["hot:A"], A)
            self.assertEqual(cues.GUARD.held, {(REL, "hot:A")})
            f = cues.GUARD.found[0]
            self.assertEqual((f["win"]["app"], [x["app"] for x in f["lose"]]), ("Engine DJ", ["rekordbox"]))
        cues.GUARD = safesync.Guard(ok={f["sig"]})  # Go: the newer edit wins, as without asking
        places, truth, bases = self.both_changed()
        w, _ = cues.merge(REL, places, truth, bases, [], set(), {})
        self.assertEqual(truth["hot:A"]["ms"], 12000)
        self.assertIn("hot:A", w["mac"])
        self.assertFalse(cues.GUARD.held)

    def test_dont_ask_again_for_cues_and_counting_never_hold(self):
        for g in (safesync.Guard(ask=False), safesync.Guard(plan=True)):
            cues.GUARD = g
            places, truth, bases = self.both_changed()
            cues.merge(REL, places, truth, bases, [], set(), {})
            self.assertEqual(truth["hot:A"]["ms"], 12000)
            self.assertFalse(g.held)
            self.assertEqual(len(g.found), 1)  # (still listed on the sheet)

    def test_one_app_changing_a_cue_never_asks(self):
        cues.GUARD = safesync.Guard()
        places, truth, bases = self.both_changed()
        places[0].have[REL]["cues"]["hot:A"] = bases["mac"]["hot:A"]  # (only Engine changed it)
        cues.merge(REL, places, truth, bases, [], set(), {})
        self.assertEqual(truth["hot:A"]["ms"], 12000)
        self.assertEqual(cues.GUARD.found, [])

    def test_a_new_edit_is_a_new_question(self):
        s1 = safesync.sig(REL, "hot:A", [("mac", {"ms": 8000})])
        self.assertEqual(s1, safesync.sig(REL, "hot:A", [("mac", {"ms": 8000})]))
        self.assertNotEqual(s1, safesync.sig(REL, "hot:A", [("mac", {"ms": 9000})]))


class Records(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_held_then_go_holds_a_day(self):
        g = safesync.Guard()
        g.check(REL, "hot:A", ("engine@LEXAR", {"ms": 1}), [("mac", {"ms": 2})])
        safesync.held_put(self.d, "LEXAR", g)
        got = safesync.held(self.d)
        self.assertEqual([(x["rel"], x["usb"]) for x in got], [(REL, "LEXAR")])
        safesync.approve(self.d, [got[0]["sig"]])
        self.assertIn(got[0]["sig"], safesync.guard(self.d).ok)
        safesync.held_put(self.d, "LEXAR", safesync.Guard())  # (a run with nothing held clears the chip)
        self.assertEqual(safesync.held(self.d), [])
        t0 = time.time()
        with mock.patch.object(safesync.time, "time", lambda: t0 + safesync.OK_FOR + 5):
            self.assertNotIn(got[0]["sig"], safesync.guard(self.d).ok)  # (then a sync asks again)

    def test_playlists_changed_count_from_what_was_sent(self):
        lists = [("House", [{"rel": "a.aiff"}, {"rel": "b.aiff"}]), ("Techno", [{"rel": "c.aiff"}])]
        mine = [(1, "Gig", ["a.aiff"])]
        self.assertEqual(safesync.lists_changed(self.d, lists, mine, known=["House"]), 1)  # (no record yet)
        safesync.lists_sent(self.d, lists, mine)
        self.assertEqual(safesync.lists_changed(self.d, lists, mine), 0)
        lists[1][1].append({"rel": "d.aiff"})
        self.assertEqual(safesync.lists_changed(self.d, lists, [(1, "Gig", ["a.aiff", "b.aiff"])]), 2)
        safesync.lists_sent(self.d, lists, None)  # (a run that couldn't read your playlists keeps their record)
        self.assertEqual(safesync.lists_changed(self.d, lists, mine), 0)

    def test_status_asks_default_on(self):
        st = safesync.status(self.d, {"askCues": False})
        self.assertEqual(st["ask"], {"adds": True, "cues": False, "lists": True})
        self.assertEqual((st["rows"], st["held"], st["paused"]), ([], [], False))


class History(unittest.TestCase):
    """3 and 4, on a test USB (VOLUMES) and a test rekordbox library (REKORDBOX_DB): real (plain) databases, each
    writer's own backup, Serato tags written the way seratoswap writes them."""

    def setUp(self):
        self.d, self.v, self.m = (os.path.realpath(tempfile.mkdtemp()) for _ in range(3))
        for p in (self.d, self.v, self.m):
            self.addCleanup(shutil.rmtree, p, True)
        self.stick = os.path.join(self.v, "LEXAR")
        self.b = os.path.join(self.d, "dj-backups")
        os.makedirs(self.b)
        self.mac = os.path.join(self.m, "master.db")
        env = {"REKORDBOX_DB": self.mac, "CRATE_UUIDS": json.dumps({os.path.realpath(self.stick): "AAAA-1111"}),
               "CRATE_SAFESYNC_IN": "1"}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(safesync, "apps_open", lambda: []),
                  mock.patch("usbsongs.running", lambda *a, **k: False),
                  mock.patch("usbroles.guard", lambda *a, **k: True)):
            p.start()
            self.addCleanup(p.stop)
        self.xml = os.path.join(self.m, "masterPlaylists6.xml")
        self.usb = os.path.join(self.stick, "PIONEER/rekordbox/exportLibrary.db")
        self.pdb = os.path.join(self.stick, "PIONEER/rekordbox/export.pdb")
        self.eng = os.path.join(self.stick, "Engine Library/Database2/m.db")
        sub = os.path.join(self.stick, "_Serato_/Subcrates")
        self.crate, self.yours = os.path.join(sub, "The Crate%%House.crate"), os.path.join(sub, "My own.crate")
        self.song = os.path.join(self.stick, "Music/a.mp3")
        self.rec = os.path.join(self.d, "dj-written.json")
        self.dat = os.path.join(self.stick, "PIONEER/USBANLZ/P001/0001/ANLZ0000.DAT")
        self.mend = os.path.join(self.stick, "PIONEER/USBANLZ/P002/0002/ANLZ0000.DAT")
        self.ext = os.path.join(self.m, "share/PIONEER/USBANLZ/x/y/ANLZ0000.EXT")
        self.mended = [os.path.join(self.d, f) for f in ("cue-mend.json", "cues-history.json")]
        sql(self.mac, "CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, Title TEXT, Rating INTEGER, rb_local_usn INTEGER);"
                      "CREATE TABLE djmdPlaylist (ID TEXT PRIMARY KEY, Name TEXT);"
                      "INSERT INTO djmdContent VALUES ('1', 'One', 0, 1), ('2', 'Two', 0, 1);"
                      "INSERT INTO djmdPlaylist VALUES ('10', 'House');")
        self.xml0 = '<PLAYLISTS>\n<NODE Id="10" Name="House"/>\n</PLAYLISTS>\n'
        put(self.xml, self.xml0)
        sql(self.usb, "CREATE TABLE content (content_id INTEGER PRIMARY KEY, title TEXT);"
                      "INSERT INTO content VALUES (1, 'One');")
        put(self.pdb, "pdb 1")
        sql(self.eng, "CREATE TABLE Information (id INTEGER PRIMARY KEY, uuid TEXT, schemaVersionMajor INTEGER);"
                      "INSERT INTO Information VALUES (1, 'e-uuid', 3);"
                      "CREATE TABLE Track (id INTEGER PRIMARY KEY, title TEXT, rating INTEGER, lastEditTime INTEGER);"
                      "INSERT INTO Track VALUES (1, 'One', 0, 1);"
                      "CREATE TABLE PerformanceData (trackId INTEGER PRIMARY KEY REFERENCES Track(id), quickCues BLOB,"
                      " loops BLOB);"
                      "INSERT INTO PerformanceData VALUES (1, X'7131', X'');"
                      "CREATE TABLE Playlist (id INTEGER PRIMARY KEY, title TEXT, nextListId INTEGER REFERENCES"
                      " Playlist(id));"
                      "INSERT INTO Playlist VALUES (1, 'House', NULL);"
                      "CREATE TABLE PlaylistEntity (id INTEGER PRIMARY KEY, listId INTEGER REFERENCES Playlist(id),"
                      " trackId INTEGER REFERENCES Track(id));")
        put(self.crate, "crate 1")
        put(self.yours, "yours 1")
        song(self.song)
        put(self.rec, json.dumps({"rekordbox": ["a.mp3"]}))
        put(self.dat, "anlz 1")
        put(self.mend, "mend 1")
        put(self.ext, "grid 1")
        for f in self.mended:
            put(f, json.dumps({"mend": [{"at": "20261222-090000"}]}))
        self.pdbw = []  # (the older library written again from the newer one, as rekordbox_usb.older writes it)

        def pdbw(dir, path, before):
            self.pdbw.append(path)
            put(self.pdb, "pdb again")
            return True
        p = mock.patch.object(safesync, "_pdb_write", pdbw)
        p.start()
        self.addCleanup(p.stop)

    def sync(self, n, extra=None):
        """One sync as dj.py makes it: each writer backs its library up first, its own way, then writes it."""
        mark = safesync.begin(self.d, self.v)
        rekordbox.backup(self.mac, self.b)
        sql(self.mac, "UPDATE djmdContent SET Title = ?, Rating = ?, rb_local_usn = rb_local_usn + 1 WHERE ID = '1'",
            (f"One {n}", n))
        sql(self.mac, "INSERT INTO djmdContent VALUES (?, ?, 0, 1)", (f"s{n}", f"New {n}"))
        x = re.sub(r'<NODE Id="10"[^>]*/>', f'<NODE Id="10" Name="House" Timestamp="{n}"/>', text(self.xml))
        put(self.xml, x.replace("</PLAYLISTS>", f'<NODE Id="s{n}" Name="List {n}"/>\n</PLAYLISTS>'))
        rekordbox_usb.backup(self.usb, self.b, "LEXAR")
        sql(self.usb, "UPDATE content SET title = ? WHERE content_id = 1", (f"One {n}",))
        rekordbox_usb.keep(self.pdb, self.b, "LEXAR")
        put(self.pdb, f"pdb {n}")
        engine.backup(self.eng, self.b, "LEXAR")
        con = sqlite3.connect(self.eng)
        con.execute("UPDATE Track SET title = ?, lastEditTime = ? WHERE id = 1", (f"One {n}", n))
        con.execute("UPDATE PerformanceData SET quickCues = ? WHERE trackId = 1", (f"q{n}".encode(),))
        con.execute("INSERT INTO Track VALUES (?, ?, 0, ?)", (100 + n, f"New {n}", n))
        con.execute("INSERT INTO PerformanceData VALUES (?, ?, ?)", (100 + n, f"q{n}".encode(), b""))
        if extra:
            extra(con)
        con.commit()
        con.close()
        cues.anlz_backup(self.stick, [self.dat], self.b)
        put(self.dat, f"anlz {n}")
        cues.anlz_backup(os.path.dirname(self.ext), [self.ext], self.b, "grid-mac")
        put(self.ext, f"grid {n}")
        cues.anlz_backup(self.stick, [self.mend], self.b, "mend")  # (Put them back's repair in the same run)
        put(self.mend, f"mend {n}")
        put(self.crate, f"crate {n}")
        rec = json.loads(text(self.rec))
        put(self.rec, json.dumps({"rekordbox": rec["rekordbox"] + [f"s{n}.mp3"]}))
        seratoswap.write(self.song, lambda tmp: serato.add_cues(
            tmp, {0: {"ms": 1000 * n, "name": "S", "color": "#cc0000"}}, same_size=True, replace=True))
        return safesync.end(self.d, mark, self.v)

    def macs(self):
        return sql(self.mac, "SELECT ID, Title, Rating, rb_local_usn FROM djmdContent ORDER BY ID")

    def kept_dirs(self):
        return sorted(f for f in os.listdir(safesync._root(self.d)) if not f.startswith("."))

    def test_undo_puts_back_only_what_the_sync_wrote_and_redo_takes_it_back(self):
        sid = self.sync(2)
        row = safesync.history(self.d)[0]
        self.assertEqual(row["id"], sid)
        self.assertEqual(sorted(row["libs"]), ["Engine DJ", "Serato", "USB", "rekordbox"])
        self.assertEqual(row["sticks"], ["LEXAR"])
        self.assertGreater(safesync.status(self.d)["rows"][0]["size"], 0)  # (shown in Sync history)
        self.assertNotIn("P002", json.dumps(row))  # (Put them back's repair: its own Undo, never this one)
        mended = [text(f) for f in self.mended]
        # his own edits after the sync, in every app
        sql(self.mac, "UPDATE djmdContent SET Rating = 5 WHERE ID = '1'")
        put(self.xml, re.sub(r'<NODE Id="10"[^>]*/>', '<NODE Id="10" Name="My House"/>', text(self.xml)))
        serato.add_cues(self.song, {0: {"ms": 7777, "name": "Mine", "color": "#cc0000"}}, same_size=True,
                        replace=True)
        put(self.dat, "his anlz")
        sql(self.eng, "UPDATE Track SET title = 'His' WHERE id = 1")
        saved = len([f for f in os.listdir(self.b) if f.startswith("LEXAR-m-")])
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("", 5))
        self.assertEqual(self.macs(), [("1", "One", 5, 1), ("2", "Two", 0, 1)])
        x = text(self.xml)
        self.assertIn('<NODE Id="10" Name="My House"/>', x)
        self.assertNotIn('Id="s2"', x)
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One",)])
        self.assertEqual(text(self.pdb), "pdb 1")
        self.assertEqual(sql(self.eng, "SELECT id, title, lastEditTime FROM Track ORDER BY id"), [(1, "His", 2)])
        self.assertEqual(sql(self.eng, "SELECT trackId, quickCues FROM PerformanceData"), [(1, b"q1")])
        self.assertEqual(serato.cues(self.song)[0]["ms"], 7777)
        self.assertEqual(text(self.dat), "his anlz")
        self.assertEqual(text(self.ext), "grid 1")
        self.assertEqual(text(self.crate), "crate 1")
        self.assertEqual(text(self.yours), "yours 1")  # (your own crate: never touched)
        self.assertEqual(json.loads(text(self.rec)), {"rekordbox": ["a.mp3"]})
        self.assertEqual(text(self.mend), "mend 2")
        self.assertEqual([text(f) for f in self.mended], mended)
        # the Engine write went the one way: backed up first, and noted as The Crate's own, never a deck's edit
        self.assertGreater(len([f for f in os.listdir(self.b) if f.startswith("LEXAR-m-")]), saved)
        seen = json.loads(text(os.path.join(self.d, "engine-seen.json")))["e-uuid"]
        self.assertEqual(seen["1"], [engineseen._fp(b"q1", b""), 2.0])
        self.assertTrue(safesync.paused(self.d))
        st = safesync.status(self.d)
        self.assertEqual((st["rows"][0]["undone"] is not None, bool(st["rows"][0]["redo"])), (True, True))
        self.assertEqual(safesync.redo(self.d, sid, self.v)[0], "")
        self.assertEqual(self.macs(), [("1", "One 2", 5, 2), ("2", "Two", 0, 1), ("s2", "New 2", 0, 1)])
        self.assertIn('Id="s2"', text(self.xml))
        self.assertIn('<NODE Id="10" Name="My House"/>', text(self.xml))
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One 2",)])
        self.assertEqual(text(self.pdb), "pdb 2")
        self.assertEqual(sql(self.eng, "SELECT id, title FROM Track ORDER BY id"), [(1, "His"), (102, "New 2")])
        self.assertEqual(sql(self.eng, "SELECT trackId, quickCues FROM PerformanceData ORDER BY trackId"),
                         [(1, b"q2"), (102, b"q2")])
        self.assertEqual(serato.cues(self.song)[0]["ms"], 7777)
        self.assertEqual((text(self.dat), text(self.ext), text(self.crate)), ("his anlz", "grid 2", "crate 2"))
        self.assertEqual(json.loads(text(self.rec)), {"rekordbox": ["a.mp3", "s2.mp3"]})
        self.assertFalse(safesync.paused(self.d))
        self.assertFalse(safesync.history(self.d)[0].get("undone"))

    def test_undo_takes_the_syncs_since_with_it(self):
        first = self.sync(2)
        with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
            self.sync(3)
        self.assertEqual(len(safesync.history(self.d)), 2)
        self.assertEqual(safesync.undo(self.d, first, self.v), ("", 0))
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])
        self.assertEqual(safesync._nodes(self.xml), {"10": '<NODE Id="10" Name="House"/>'})
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One",)])
        self.assertEqual(sql(self.eng, "SELECT id, title, lastEditTime FROM Track"), [(1, "One", 1)])
        self.assertEqual(sql(self.eng, "SELECT trackId, quickCues FROM PerformanceData"), [(1, b"q1")])
        self.assertEqual((text(self.pdb), text(self.dat), text(self.ext), text(self.crate)),
                         ("pdb 1", "anlz 1", "grid 1", "crate 1"))
        self.assertEqual(serato.cues(self.song), {})
        self.assertEqual(json.loads(text(self.rec)), {"rekordbox": ["a.mp3"]})
        self.assertTrue(all(r.get("undone") for r in safesync.history(self.d)))
        self.assertEqual(safesync.undo(self.d, first, self.v), ("That sync can't be undone any more", 0))

    def flaky(self, kind=None):
        """_revert, failing once: at this kind of part (None: the first), a USB pulled out or a disk full."""
        real, calls = safesync._revert, []

        def go(dir, at, x, *a):
            if not calls and (kind is None or x["kind"] == kind):
                calls.append(1)
                raise OSError("No such file or directory")
            return real(dir, at, x, *a)
        return mock.patch.object(safesync, "_revert", go)

    def test_an_undo_that_stops_partway_finishes_with_undo_the_rest(self):
        sid = self.sync(2)
        with self.flaky("crates"):  # (after the libraries, the analysis files and the tags: they go first)
            said, kept = safesync.undo(self.d, sid, self.v)
        self.assertEqual(said, "Undo stopped partway, at Serato on LEXAR")
        st = safesync.status(self.d)
        self.assertEqual((st["rest"], st["rows"][0]["rest"], st["rows"][0]["undone"]), (sid, True, None))
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])  # (the parts it reached are back)
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One",)])
        self.assertEqual(text(self.crate), "crate 2")  # (the rest isn't, yet)
        self.assertEqual(json.loads(text(self.rec)), {"rekordbox": ["a.mp3", "s2.mp3"]})
        self.assertTrue(safesync.paused(self.d))
        self.assertEqual(safesync.redo(self.d, sid, self.v), (safesync.REST, 0))
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("", 0))  # Undo the rest: on from where it stopped
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])
        self.assertEqual(safesync._nodes(self.xml), {"10": '<NODE Id="10" Name="House"/>'})
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One",)])
        self.assertEqual(sql(self.eng, "SELECT id, title, lastEditTime FROM Track"), [(1, "One", 1)])
        self.assertEqual((text(self.pdb), text(self.dat), text(self.ext), text(self.crate)),
                         ("pdb 1", "anlz 1", "grid 1", "crate 1"))
        self.assertEqual(serato.cues(self.song), {})
        self.assertEqual(json.loads(text(self.rec)), {"rekordbox": ["a.mp3"]})
        st = safesync.status(self.d)
        self.assertEqual((st["rest"], st["rows"][0]["rest"], bool(st["rows"][0]["undone"]), bool(st["rows"][0]["redo"])),
                         (None, False, True, True))
        self.assertEqual(safesync.redo(self.d, sid, self.v)[0], "")  # (Redo takes both runs back)
        self.assertEqual(self.macs(), [("1", "One 2", 2, 2), ("2", "Two", 0, 1), ("s2", "New 2", 0, 1)])
        self.assertEqual((text(self.pdb), text(self.crate)), ("pdb 2", "crate 2"))
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One 2",)])

    def test_a_sync_between_takes_the_rest_with_it_and_no_redo(self):
        sid = self.sync(2)
        with self.flaky("crates"):
            safesync.undo(self.d, sid, self.v)
        later = self.sync(3)  # (Sync now, pressed before Undo the rest)
        self.assertEqual(safesync.status(self.d)["rest"], sid)
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("", 0))  # the rest, and the sync since
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])
        self.assertEqual((text(self.pdb), text(self.crate)), ("pdb 1", "crate 1"))
        rows = {r["id"]: r for r in safesync.status(self.d)["rows"]}
        self.assertEqual((bool(rows[sid]["undone"]), rows[sid]["redo"], bool(rows[later]["undone"])), (True, None, True))

    def test_undo_the_rest_names_the_syncs_since_first(self):
        sid = self.sync(2)
        with self.flaky("crates"):
            safesync.undo(self.d, sid, self.v)
        self.assertEqual(safesync.status(self.d)["later"], [])
        with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
            later = self.sync(3)
        got = safesync.status(self.d)["later"]  # (the page's confirm lists them: when, how many changes)
        self.assertEqual([(x["id"], x["at"] > 0, x["n"] > 0) for x in got], [(later, True, True)])

    def test_a_part_written_whose_redo_cant_be_kept_is_never_written_twice(self):
        sid = self.sync(2)
        real, failed = safesync._wlog, []

        def wlog(path, items):  # (the disk full just then: rekordbox's library is written, its Redo isn't kept)
            if path.endswith("-mac.json.gz") and not failed:
                failed.append(path)
                raise OSError("No space left on device")
            return real(path, items)
        with self.flaky("crates"), mock.patch.object(safesync, "_wlog", wlog):
            self.assertEqual(safesync.undo(self.d, sid, self.v), ("Undo stopped partway, at Serato on LEXAR", 0))
        self.assertTrue(failed)
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])
        with mock.patch.object(safesync, "_revert", wraps=safesync._revert) as rev:
            self.assertEqual(safesync.undo(self.d, sid, self.v), ("", 0))  # (Undo the rest: no "Kept" of its own)
        self.assertNotIn("mac", [c.args[2]["kind"] for c in rev.call_args_list])
        self.assertEqual(self.macs(), [("1", "One", 0, 1), ("2", "Two", 0, 1)])
        self.assertEqual(text(self.crate), "crate 1")
        row = safesync.status(self.d)["rows"][0]
        self.assertEqual((bool(row["undone"]), row["redo"]), (True, None))  # (no Redo: one part of it wasn't kept)
        self.assertEqual(safesync.redo(self.d, sid, self.v), ("That Undo can't be taken back any more", 0))
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("That sync can't be undone any more", 0))
        self.assertFalse(os.path.exists(os.path.join(safesync._root(self.d), sid, safesync._load(
            os.path.join(self.d, safesync.HISTORY), [])[0].get("undone") or "x")))

    def test_an_undo_that_stops_before_any_write_changes_nothing(self):
        sid = self.sync(2)
        with self.flaky():
            said, _ = safesync.undo(self.d, sid, self.v)
        self.assertRegex(said, r"^Undo couldn't change .+, so nothing changed: try again$")
        st = safesync.status(self.d)
        self.assertEqual((st["rest"], st["rows"][0]["undone"], st["paused"]), (None, None, False))
        self.assertEqual(self.macs()[0], ("1", "One 2", 2, 2))
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("", 0))
        self.assertEqual(self.macs()[0], ("1", "One", 0, 1))

    def test_a_sync_after_an_undo_keeps_that_undo(self):
        sid = self.sync(2)
        safesync.undo(self.d, sid, self.v)
        with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
            self.sync(3)
        rows = safesync.history(self.d)
        self.assertEqual(len(rows), 1)  # (the undone one is gone, and its Redo with it)
        self.assertFalse(safesync.paused(self.d))
        self.assertEqual(self.kept_dirs(), [rows[0]["id"]])

    def test_never_with_a_dj_app_open_or_the_usb_away(self):
        sid = self.sync(2)
        with mock.patch.object(safesync, "apps_open", lambda: ["rekordbox"]):
            self.assertEqual(safesync.undo(self.d, sid, self.v), ("Close rekordbox first", 0))
        os.rename(self.stick, self.stick + "-away")
        self.assertEqual(safesync.undo(self.d, sid, self.v), ("Plug in LEXAR first", 0))
        os.rename(self.stick + "-away", self.stick)
        with mock.patch("usbsongs.running", lambda *a, **k: True):
            self.assertEqual(safesync.undo(self.d, sid, self.v),
                             ("The Engine DJ library on LEXAR can't be changed now: Engine DJ is open on this Mac", 0))
        self.assertEqual(self.macs()[0], ("1", "One 2", 2, 2))  # (nothing was put back)
        self.assertEqual(sql(self.usb, "SELECT title FROM content"), [("One 2",)])
        self.assertEqual(text(self.crate), "crate 2")
        self.assertFalse(safesync.paused(self.d))

    def test_a_whole_file_changed_since_is_never_swapped_back(self):
        sid = self.sync(2)
        put(self.pdb, "pdb his")
        self.assertEqual(safesync.undo(self.d, sid, self.v),
                         ("The library for older decks on LEXAR changed after this sync, so it can't be undone", 0))
        self.assertEqual((text(self.pdb), self.macs()[0][1]), ("pdb his", "One 2"))

    def test_a_song_your_own_playlist_holds_stays(self):
        def extra(con):
            con.execute("INSERT INTO Playlist VALUES (2, 'Crate', NULL)")
            con.execute("UPDATE Playlist SET nextListId = 2 WHERE id = 1")
            con.execute("INSERT INTO PlaylistEntity VALUES (60, 2, 102)")
        sid = self.sync(2, extra)
        sql(self.eng, "INSERT INTO PlaylistEntity VALUES (50, 1, 102)")  # (your own playlist, after the sync)
        said, kept = safesync.undo(self.d, sid, self.v)
        self.assertEqual(said, "")
        self.assertGreaterEqual(kept, 1)
        self.assertEqual(sql(self.eng, "SELECT id FROM Track ORDER BY id"), [(1,), (102,)])
        self.assertEqual(sql(self.eng, "SELECT id, nextListId FROM Playlist"), [(1, None)])
        self.assertEqual(sql(self.eng, "SELECT id, listId, trackId FROM PlaylistEntity"), [(50, 1, 102)])
        self.assertEqual(sql(self.eng, "PRAGMA foreign_key_check"), [])

    def lib_sync(self, mac=None, usb=None, eng=None, pdb=None):
        """One sync that writes only what it's handed: (mac, usb, eng, pdb) each a function of that library's path."""
        mark = safesync.begin(self.d, self.v)
        for f, path, keep in ((mac, self.mac, lambda: rekordbox.backup(self.mac, self.b)),
                              (usb, self.usb, lambda: rekordbox_usb.backup(self.usb, self.b, "LEXAR")),
                              (pdb, self.pdb, lambda: rekordbox_usb.keep(self.pdb, self.b, "LEXAR")),
                              (eng, self.eng, lambda: engine.backup(self.eng, self.b, "LEXAR"))):
            if f:
                keep()
                f(path)
        return safesync.end(self.d, mark, self.v)

    def cue_tables(self):
        sql(self.mac, "CREATE TABLE djmdCue (ID TEXT PRIMARY KEY, ContentID TEXT, Kind INTEGER, InMsec INTEGER,"
                      " rb_local_usn INTEGER);"
                      "CREATE TABLE djmdSongPlaylist (ID TEXT PRIMARY KEY, PlaylistID TEXT, ContentID TEXT);"
                      "INSERT INTO djmdCue VALUES ('c1', '1', 3, 1000, 1), ('m1', '1', 0, 8000, 1),"
                      " ('c2', '2', 1, 2000, 1);"
                      "INSERT INTO djmdSongPlaylist VALUES ('e1', '10', '1'), ('e2', '10', '2');")
        sql(self.usb, "CREATE TABLE cue (cue_id INTEGER PRIMARY KEY, content_id INTEGER, kind INTEGER, inUsec INTEGER);"
                      "INSERT INTO cue VALUES (1, 1, 3, 1000000);")

    def test_a_merge_on_the_usb_and_in_engine_stays_after_undo(self):
        sql(self.usb, "INSERT INTO content VALUES (2, 'One (2)'), (3, 'Three');"
                      "CREATE TABLE playlist_content (playlist_id INTEGER, content_id INTEGER, sequenceNo INTEGER);"
                      "INSERT INTO playlist_content VALUES (5, 2, 1), (5, 3, 2);")
        sql(self.eng, "INSERT INTO Track VALUES (2, 'One (2)', 3, 1); INSERT INTO PlaylistEntity VALUES (60, 1, 2);")

        def usb(db):  # (rekordbox_usb's gone loop: the copy that went hands its places to the one that stays)
            safesync.folded("usb", self.stick, gone=2, live=1)
            sql(db, "DELETE FROM playlist_content WHERE content_id = 2; INSERT INTO playlist_content VALUES (5, 1, 1);"
                    "DELETE FROM content WHERE content_id = 2; UPDATE content SET title = 'Uno' WHERE content_id = 1;")

        def eng(db):  # (engine's: its places and its rating to the one that stays, then its row out)
            safesync.folded("engine", self.stick, gone=2, live=1)
            sql(db, "UPDATE PlaylistEntity SET trackId = 1 WHERE trackId = 2; UPDATE Track SET rating = 3 WHERE id = 1;"
                    "DELETE FROM Track WHERE id = 2; UPDATE Track SET title = 'Uno' WHERE id = 1;")
        sid = self.lib_sync(usb=usb, eng=eng, pdb=lambda f: put(f, "pdb 2"))
        self.assertEqual(self.undo(sid), "Undone, except: 1 song merged on LEXAR stays merged.")
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "One"), (3, "Three")])
        self.assertEqual(sorted(sql(self.usb, "SELECT * FROM playlist_content")), [(5, 1, 1), (5, 3, 2)])
        self.assertEqual(sql(self.eng, "SELECT id, title, rating FROM Track ORDER BY id"), [(1, "One", 3)])
        self.assertEqual(sql(self.eng, "SELECT id, listId, trackId FROM PlaylistEntity"), [(60, 1, 1)])
        # (the older library is written again from the newer one as the Undo left it: the two list the same songs)
        self.assertEqual((self.pdbw, text(self.pdb)), ([self.stick], "pdb again"))
        self.assertEqual(safesync.left(self.d, sid), ["1 song merged on LEXAR stays merged"])
        self.assertIn("sync undone, except: 1 song merged on LEXAR stays merged", dj.read(self.d, "dj.log"))

    def undo(self, sid):
        """Sync history's Undo as the app runs it (dj.py --undo-sync). Returns the done line the page then shows
        (its record, in dj.html's words: test Page has the page's own code saying them)."""
        dj.undo_sync(self.d, {"id": sid}, self.v)
        said = safesync.status(self.d)["undo"]
        left = "; ".join(said.get("left") or ())
        return said.get("said") or ("Undone, except: " + left + "." if left else "Sync undone.")

    def drop_sync(self, back=False, cover=False):
        """A sync that takes one song off the USB (no merge: its file goes, as rekordbox_usb's gone loop takes it),
        then, with back, its file put on the USB again before the Undo. cover: the song had a cover only it used
        (its image row and jpgs go with it, as the gone loop notes them: test CoverNote)."""
        two = os.path.join(self.stick, "Music/two.mp3")
        dat2 = os.path.join(self.stick, "PIONEER/USBANLZ/P003/0003/ANLZ0000.DAT")
        pics = [os.path.join(self.stick, "PIONEER/Artwork/00001", f) for f in ("b7.jpg", "b7_m.jpg")] if cover else []
        song(two)
        put(dat2, "anlz two")
        for f in pics:
            put(f, "cover two")
        sql(self.usb, "INSERT INTO content VALUES (2, 'Two');"
                      "CREATE TABLE playlist_content (playlist_id INTEGER, content_id INTEGER, sequenceNo INTEGER);"
                      "INSERT INTO playlist_content VALUES (5, 1, 1), (5, 2, 2);"
                      "CREATE TABLE image (image_id INTEGER PRIMARY KEY, path TEXT);"
                      "INSERT INTO image VALUES (6, '/PIONEER/Artwork/00001/b6.jpg')" +
                      (", (7, '/PIONEER/Artwork/00001/b7.jpg')" if cover else ""))
        away = [(f, os.path.join(self.d, os.path.basename(f) + ".away")) for f in [two, dat2] + pics]

        def usb(db):
            safesync.folded("usb", self.stick, gone=2, drop=two, files=[dat2] + pics, rows=[("image", 7)] if cover else ())
            sql(db, "DELETE FROM playlist_content WHERE content_id = 2; DELETE FROM content WHERE content_id = 2;"
                    "DELETE FROM image WHERE image_id = 7; UPDATE content SET title = 'Uno' WHERE content_id = 1;")
            cues.anlz_backup(self.stick, [dat2] + pics, self.b, "gone")
            for f, to in away:  # (to the Trash, as the gone loop puts them)
                os.rename(f, to)
        sid = self.lib_sync(usb=usb, pdb=lambda f: put(f, "pdb 2"))
        if back:
            for f, to in away[:1]:  # (its song file: the Undo puts back what went with it)
                os.rename(to, f)
        return sid, dat2

    def test_a_song_taken_off_the_usb_comes_back_with_its_file(self):
        sid, dat2 = self.drop_sync(back=True)
        self.assertEqual(self.undo(sid), "Sync undone.")
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "One"), (2, "Two")])
        self.assertEqual(sorted(sql(self.usb, "SELECT * FROM playlist_content")), [(5, 1, 1), (5, 2, 2)])
        self.assertEqual((text(dat2), text(self.pdb), self.pdbw), ("anlz two", "pdb 1", []))  # (both libraries list it)
        self.assertEqual(safesync.left(self.d, sid), [])

    def test_a_song_whose_file_is_gone_stays_off_and_both_usb_libraries_agree(self):
        sid, dat2 = self.drop_sync()
        self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone).")
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "One")])
        self.assertEqual(sql(self.usb, "SELECT * FROM playlist_content"), [(5, 1, 1)])
        self.assertFalse(os.path.exists(dat2))
        self.assertEqual((self.pdbw, text(self.pdb)), ([self.stick], "pdb again"))  # (from the newer one, as it's left)
        self.assertEqual(safesync.left(self.d, sid), ["1 song stays off LEXAR (its file is gone)"])
        self.assertEqual(safesync.redo(self.d, sid, self.v)[0], "")  # (Redo: as the sync left it, both libraries)
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "Uno")])
        self.assertEqual(text(self.pdb), "pdb 2")

    def test_when_the_older_library_cant_be_written_the_done_line_says_so(self):
        sid, _ = self.drop_sync()
        with mock.patch.object(safesync, "_pdb_write", lambda *a: False):
            self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone); "
                                             "The library for older decks on LEXAR stays as it is.")
        self.assertEqual(text(self.pdb), "pdb 2")

    def whole(self):
        """The USB's newer library read only as a whole file (one this Python can't read row by row)."""
        real = safesync._db_diff

        def diff(before, after, kind, *a, **k):
            if kind == "usb":
                raise ValueError("can't read it")
            return real(before, after, kind, *a, **k)
        return mock.patch.object(safesync, "_db_diff", diff)

    def test_a_library_kept_whole_stays_as_it_is_when_a_dropped_songs_file_is_gone(self):
        with self.whole():
            sid, dat2 = self.drop_sync()
        self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone); "
                                         "The rekordbox library on LEXAR stays as it is.")
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "Uno")])
        self.assertFalse(os.path.exists(dat2))
        self.assertEqual((self.pdbw, text(self.pdb)), ([self.stick], "pdb again"))  # (the two list the same)

    def test_a_library_kept_whole_comes_back_whole_when_the_dropped_songs_file_is_back(self):
        with self.whole():
            sid, dat2 = self.drop_sync(back=True)
        self.assertEqual(self.undo(sid), "Sync undone.")
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "One"), (2, "Two")])
        self.assertEqual((text(dat2), text(self.pdb), self.pdbw), ("anlz two", "pdb 1", []))

    def test_an_older_library_that_cant_be_read_is_not_taken_for_written_again(self):
        sid, _ = self.drop_sync()
        with mock.patch.object(safesync, "_pdb_write", PDB_WRITE), \
                mock.patch.object(rekordbox_usb, "crate_lists", lambda job: None), \
                mock.patch.object(rekordbox_usb, "older", lambda *a, **k: self.fail("written with nothing read")):
            self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone); "
                                             "The library for older decks on LEXAR stays as it is.")
        self.assertEqual(text(self.pdb), "pdb 2")

    def test_a_full_disk_leaves_the_older_library_as_it_is_and_the_undo_goes_on(self):
        sid, _ = self.drop_sync()
        real = shutil.copy2

        def copy(src, dst, *a, **k):  # (the older library's copy for Redo: no room for it)
            if os.path.basename(dst) == "export.pdb" and os.path.realpath(src) == os.path.realpath(self.pdb):
                raise OSError(28, "No space left on device")
            return real(src, dst, *a, **k)
        with mock.patch.object(safesync.shutil, "copy2", copy):
            self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone); "
                                             "The library for older decks on LEXAR stays as it is.")
        self.assertEqual(self.pdbw, [])  # (never written over without its copy for Redo)
        self.assertEqual(sql(self.usb, "SELECT content_id, title FROM content ORDER BY 1"), [(1, "One")])

    def test_a_dropped_songs_cover_stays_off_while_its_file_is_gone(self):
        sid, _ = self.drop_sync(cover=True)
        pic = os.path.join(self.stick, "PIONEER/Artwork/00001/b7.jpg")
        self.assertEqual(self.undo(sid), "Undone, except: 1 song stays off LEXAR (its file is gone).")
        self.assertEqual((os.path.exists(pic), os.path.exists(pic[:-4] + "_m.jpg")), (False, False))
        self.assertEqual(sql(self.usb, "SELECT image_id FROM image"), [(6,)])

    def test_a_dropped_songs_cover_comes_back_with_its_file(self):
        sid, _ = self.drop_sync(back=True, cover=True)
        pic = os.path.join(self.stick, "PIONEER/Artwork/00001/b7.jpg")
        self.assertEqual(self.undo(sid), "Sync undone.")
        self.assertEqual((text(pic), text(pic[:-4] + "_m.jpg")), ("cover two", "cover two"))
        self.assertEqual(sql(self.usb, "SELECT image_id FROM image ORDER BY 1"), [(6,), (7,)])

    def test_a_merges_own_cue_copy_is_written_the_way_rekordbox_sees_a_change(self):
        self.cue_tables()
        sql(self.mac, "ALTER TABLE djmdCue ADD COLUMN created_at TEXT;"
                      "ALTER TABLE djmdContent ADD COLUMN CueUpdated TEXT;"
                      "ALTER TABLE djmdContent ADD COLUMN updated_at TEXT;"
                      "UPDATE djmdContent SET CueUpdated = '4';"
                      "CREATE TABLE contentCue (ID TEXT PRIMARY KEY, ContentID TEXT, Cues TEXT, rb_cue_count INTEGER,"
                      " rb_local_usn INTEGER, updated_at TEXT);"
                      "INSERT INTO contentCue VALUES ('k1', '1', '[old]', 2, 3, 'then');"
                      "CREATE TABLE agentRegistry (registry_id TEXT PRIMARY KEY, int_1 INTEGER, updated_at TEXT);"
                      "INSERT INTO agentRegistry VALUES ('localUpdateCount', 40, 'then');")

        def mac(db):
            safesync.folded("mac", gone="2", live="1")
            sql(db, "UPDATE djmdCue SET ContentID = '1' WHERE ID = 'c2'; UPDATE djmdCue SET InMsec = 1500 WHERE ID = 'c1';"
                    "DELETE FROM djmdContent WHERE ID = '2';"
                    "UPDATE contentCue SET Cues = '[merged]', rb_cue_count = 2 WHERE ID = 'k1';")
        sid = self.lib_sync(mac=mac)
        self.assertEqual(self.undo(sid), "Undone, except: 1 song merged in rekordbox stays merged.")
        usn, at = sql(self.mac, "SELECT rb_local_usn, updated_at FROM contentCue WHERE ID = 'k1'")[0]
        song, song_at = sql(self.mac, "SELECT CueUpdated, updated_at FROM djmdContent WHERE ID = '1'")[0]
        count = sql(self.mac, "SELECT int_1 FROM agentRegistry")[0][0]
        self.assertGreater(usn, 40)
        self.assertEqual(count, max(usn, sql(self.mac, "SELECT rb_local_usn FROM djmdContent WHERE ID = '1'")[0][0]))
        self.assertEqual(song, "5")  # (one more than it had)
        self.assertRegex(at, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
        self.assertEqual(at, song_at)

    def test_a_song_taken_out_of_rekordbox_whose_file_is_gone_stays_out(self):
        gone = os.path.join(self.m, "two.mp3")  # (never there: out of the library, its file gone)

        def mac(db):
            safesync.folded("mac", gone="2", drop=gone)
            sql(db, "DELETE FROM djmdContent WHERE ID = '2'; UPDATE djmdContent SET Title = 'Uno' WHERE ID = '1';")
        sid = self.lib_sync(mac=mac)
        self.assertEqual(self.undo(sid), "Undone, except: 1 song stays out of rekordbox (its file is gone).")
        self.assertEqual(sql(self.mac, "SELECT ID, Title FROM djmdContent ORDER BY 1"), [("1", "One")])
        self.assertEqual(self.pdbw, [])
        song(gone)  # (its file there: the Undo of such a sync puts it back)
        sql(self.mac, "INSERT INTO djmdContent VALUES ('2', 'Two', 0, 1)")
        sid = self.lib_sync(mac=mac)
        self.assertEqual(self.undo(sid), "Sync undone.")
        self.assertIn(("2", "Two"), sql(self.mac, "SELECT ID, Title FROM djmdContent"))

    def test_a_merge_keeps_the_cues_it_moved_and_the_syncs_own_cue_changes_go_back(self):
        self.cue_tables()
        sql(self.mac, "ALTER TABLE djmdCue ADD COLUMN created_at TEXT;"
                      "CREATE TABLE contentCue (ID TEXT PRIMARY KEY, ContentID TEXT, Cues TEXT, rb_cue_count INTEGER);"
                      "INSERT INTO contentCue VALUES ('k1', '1', '[old]', 2);")

        def mac(db):  # (rekordbox.merge: 2's cue moves to 1; the same sync also moved and took off cues of 1)
            safesync.folded("mac", gone="2", live="1")
            sql(db, "UPDATE djmdCue SET ContentID = '1' WHERE ID = 'c2'; UPDATE djmdCue SET InMsec = 1500 WHERE ID = 'c1';"
                    "DELETE FROM djmdCue WHERE ID = 'm1'; DELETE FROM djmdContent WHERE ID = '2';"
                    "UPDATE contentCue SET Cues = '[merged]', rb_cue_count = 2 WHERE ID = 'k1';")
        sid = self.lib_sync(mac=mac)
        self.assertEqual(self.undo(sid), "Undone, except: 1 song merged in rekordbox stays merged.")
        self.assertEqual(sql(self.mac, "SELECT ID, ContentID, InMsec FROM djmdCue ORDER BY ID"),
                         [("c1", "1", 1000), ("c2", "1", 2000), ("m1", "1", 8000)])  # (the moved cue stays; 1's own back)
        js, n = sql(self.mac, "SELECT Cues, rb_cue_count FROM contentCue WHERE ID = 'k1'")[0]
        self.assertEqual((sorted(c["ID"] for c in json.loads(js)), n), (["c1", "c2", "m1"], 3))
        self.assertEqual(safesync.left(self.d, sid), ["1 song merged in rekordbox stays merged"])

    def list_merge(self, e3):
        """A merge in rekordbox (2 into 1, both in list 10): 2's place goes and the places after it close up; the
        same sync also swaps two places in list 11, and does e3 (its own change to the place after 2's)."""
        sql(self.mac, "INSERT INTO djmdContent VALUES ('3', 'Three', 0, 1), ('4', 'Four', 0, 1);"
                      "CREATE TABLE djmdSongPlaylist (ID TEXT PRIMARY KEY, PlaylistID TEXT, ContentID TEXT,"
                      " TrackNo INTEGER);"
                      "INSERT INTO djmdSongPlaylist VALUES ('e1', '10', '1', 1), ('e2', '10', '2', 2),"
                      " ('e3', '10', '3', 3), ('e4', '10', '4', 4), ('f1', '11', '3', 1), ('f2', '11', '4', 2);")

        def mac(db):
            safesync.folded("mac", gone="2", live="1")
            sql(db, "DELETE FROM djmdSongPlaylist WHERE ID = 'e2'; DELETE FROM djmdContent WHERE ID = '2';"
                    f"UPDATE djmdSongPlaylist SET {e3} WHERE ID = 'e3';"
                    "UPDATE djmdSongPlaylist SET TrackNo = 3 WHERE ID = 'e4';"
                    "UPDATE djmdSongPlaylist SET TrackNo = 3 - TrackNo WHERE PlaylistID = '11';")
        sid = self.lib_sync(mac=mac)
        self.assertEqual(self.undo(sid), "Undone, except: 1 song merged in rekordbox stays merged.")
        return sql(self.mac, "SELECT ID, ContentID, TrackNo FROM djmdSongPlaylist ORDER BY ID")

    def test_a_merges_list_closing_up_stays_and_the_syncs_own_renumbering_goes_back(self):
        self.assertEqual(self.list_merge("TrackNo = 2"),
                         [("e1", "1", 1), ("e3", "3", 2), ("e4", "4", 3), ("f1", "3", 1), ("f2", "4", 2)])

    def test_a_closed_up_place_a_row_going_back_takes_again_means_none_stay(self):
        self.assertEqual(self.list_merge("ContentID = '5'"),  # (e3 goes back to place 3: so does e4, to 4)
                         [("e1", "1", 1), ("e3", "3", 3), ("e4", "4", 4), ("f1", "3", 1), ("f2", "4", 2)])

    def test_a_serato_crate_keeps_the_copy_that_stays_after_undo(self):
        import serato
        for r in ("Music/a (2).mp3", "Music/b.mp3"):
            song(os.path.join(self.stick, r))
        before = serato.crate(["/Music/a (2).mp3", "/Music/b.mp3", "/Music/gone.mp3"])
        with open(self.crate, "wb") as f:
            f.write(before)
        os.rename(os.path.join(self.stick, "Music/a (2).mp3"), os.path.join(self.d, "a2"))  # (to the Trash)
        mark = safesync.begin(self.d, self.v)
        safesync.folded("serato", self.stick, gone="/Music/a (2).mp3", live="/Music/a.mp3")
        with open(self.crate, "wb") as f:
            f.write(serato.crate(["/Music/a.mp3", "/Music/b.mp3"]))
        sid = safesync.end(self.d, mark, self.v)
        self.assertEqual(safesync.undo(self.d, sid, self.v)[0], "")
        with open(self.crate, "rb") as f:
            self.assertEqual(serato.tracks(f.read()), ["/Music/a.mp3", "/Music/b.mp3"])  # (its place; none in the Trash)

    def test_a_pad_you_set_since_keeps_your_cue(self):
        self.cue_tables()
        sid = self.lib_sync(mac=lambda db: sql(db, "DELETE FROM djmdCue WHERE ID IN ('c1', 'm1')"),
                            usb=lambda db: sql(db, "DELETE FROM cue WHERE cue_id = 1"))
        sql(self.mac, "INSERT INTO djmdCue VALUES ('c9', '1', 3, 5000, 2)")  # (you set pad C again, after the sync)
        sql(self.usb, "INSERT INTO cue VALUES (9, 1, 3, 5000000)")
        said, kept = safesync.undo(self.d, sid, self.v)
        self.assertEqual(said, "")
        self.assertGreaterEqual(kept, 2)  # (counted in "set since")
        self.assertEqual(sql(self.mac, "SELECT ID, Kind, InMsec FROM djmdCue WHERE ContentID = '1' ORDER BY ID"),
                         [("c9", 3, 5000), ("m1", 0, 8000)])  # (your pad C only; the memory cue elsewhere is back)
        self.assertEqual(sql(self.usb, "SELECT cue_id, kind, inUsec FROM cue"), [(9, 3, 5000000)])

    def test_a_cue_or_list_entry_of_a_song_deleted_since_stays_out(self):
        self.cue_tables()
        sql(self.eng, "INSERT INTO PlaylistEntity VALUES (70, 1, 1)")
        sid = self.lib_sync(mac=lambda db: sql(db, "DELETE FROM djmdCue WHERE ID = 'c2';"
                                                   "DELETE FROM djmdSongPlaylist WHERE ID = 'e2';"),
                            eng=lambda db: sql(db, "DELETE FROM PlaylistEntity WHERE id = 70"))
        sql(self.mac, "DELETE FROM djmdContent WHERE ID = '2'")  # (you deleted the song since)
        sql(self.eng, "DELETE FROM PerformanceData WHERE trackId = 1; DELETE FROM Track WHERE id = 1;")
        said, kept = safesync.undo(self.d, sid, self.v)
        self.assertEqual(said, "")
        self.assertGreaterEqual(kept, 3)
        self.assertEqual(sql(self.mac, "SELECT ID FROM djmdCue WHERE ContentID = '2'"), [])
        self.assertEqual(sql(self.mac, "SELECT ID FROM djmdSongPlaylist ORDER BY ID"), [("e1",)])
        self.assertEqual(sql(self.eng, "SELECT id FROM PlaylistEntity"), [])
        self.assertEqual(sql(self.eng, "PRAGMA foreign_key_check"), [])

    def test_the_links_are_checked_after_the_write(self):
        sql(self.eng, "INSERT INTO PlaylistEntity VALUES (70, 1, 1)")
        sid = self.lib_sync(eng=lambda db: sql(db, "DELETE FROM PlaylistEntity WHERE id = 70"))
        sql(self.eng, "DELETE FROM PerformanceData WHERE trackId = 1; DELETE FROM Track WHERE id = 1;")
        with mock.patch.object(safesync, "_lacks", lambda *a: []):  # (the check before the write missed it)
            said, kept = safesync.undo(self.d, sid, self.v)
        self.assertEqual((said, kept), ("", 1))
        self.assertEqual(sql(self.eng, "SELECT id FROM PlaylistEntity"), [])
        self.assertEqual(sql(self.eng, "PRAGMA foreign_key_check"), [])

    def test_a_sync_that_wrote_nothing_adds_no_row(self):
        mark = safesync.begin(self.d, self.v)
        self.assertIsNone(safesync.end(self.d, mark, self.v))
        self.assertEqual(safesync.history(self.d), [])

    def test_ten_syncs_are_kept(self):
        for n in range(safesync.KEEP + 2):
            with mock.patch.object(safesync.time, "time", lambda n=n: 1.8e9 + n):
                self.sync(n + 2)
        rows = safesync.history(self.d)
        self.assertEqual(len(rows), safesync.KEEP)
        self.assertEqual(self.kept_dirs(), sorted(r["id"] for r in rows))

    def test_restore_points_stay_within_the_size_cap(self):
        self.assertLessEqual(safesync.cap(self.d), safesync.CAP)
        with mock.patch.object(safesync, "cap", lambda d: 1):
            self.sync(2)
            with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 5):
                last = self.sync(3)
        self.assertEqual([r["id"] for r in safesync.history(self.d)], [last])  # (the newest always stays)
        self.assertEqual(self.kept_dirs(), [last])

    def test_a_hard_link_is_counted_once(self):
        p = os.path.join(self.d, "x")
        put(os.path.join(p, "a"), "x" * 1000)
        os.link(os.path.join(p, "a"), os.path.join(p, "b"))
        self.assertEqual(safesync._size(p), 1000)

    def test_put_them_back_keeps_its_own_records(self):
        for f in ("cue-mend.json", "cues-history.json"):
            self.assertNotIn(f, safesync.RECORDS)

    def test_after_an_undo_the_automatic_syncs_wait_for_your_press(self):
        safesync.undo_said(self.d, "")
        with safesync._lock(self.d):
            st = safesync.load(self.d)
            st["paused"] = time.time()
            safesync.save(self.d, st)
        ran = []
        with mock.patch.object(dj, "once", lambda *a, **k: ran.append(1)), \
                mock.patch.object(dj.waiting, "told", lambda *a, **k: None), mock.patch.object(dj, "rb_open", lambda: False), \
                mock.patch.dict(os.environ, {"VOLUMES": self.v}):
            os.environ.pop(dj.usbroles.PRESS, None)
            dj.run(self.d, self.m, self.v)
            self.assertEqual(ran, [])
            self.assertIn("sync waits after your Undo", dj.read(self.d, "dj.log"))
            self.assertFalse(os.path.exists(os.path.join(self.d, ".dj-again")))  # (never a loop)
            with mock.patch.dict(os.environ, {dj.usbroles.PRESS: "1"}):
                dj.run(self.d, self.m, self.v)
            self.assertTrue(ran)
            self.assertFalse(safesync.paused(self.d))
        t0 = time.time()
        with mock.patch.object(safesync.time, "time", lambda: t0 + safesync.PAUSE + 5):
            self.assertFalse(safesync.paused(self.d))  # (a day at most)


class CoverNote(unittest.TestCase):
    """rekordbox_usb's own gone loop (a song thrown back, its cover only it used): the note Sync history keeps of it
    has the cover's row and jpgs, so its Undo puts them back only with the song (History has the Undo)."""
    import test_hand_edits as _he
    setUp, sql, run_once = _he.Usb.setUp, _he.Usb.sql, _he.Usb.run_once

    def test_a_thrown_back_songs_cover_is_noted_with_it(self):
        import usb_tidy
        art = os.path.join(self.usb, "PIONEER/Artwork/00001")
        for f in ("b1.jpg", "b1_m.jpg"):
            put(os.path.join(art, f), "cover")
        self.sql("INSERT INTO image (image_id, path) VALUES (1, '/PIONEER/Artwork/00001/b1.jpg')")
        self.sql("UPDATE content SET image_id = 1")
        folder = songplace.folder(self.usb)
        usb_tidy.trash(folder, os.path.join(folder, self.rel), self.d)
        log = os.path.join(self.d, "sync", "log.jsonl")
        os.makedirs(os.path.dirname(log))
        self.song = dict(self.song, rel="other.mp3")  # (a's no longer one of the USB's songs)
        with mock.patch.dict(os.environ, {safesync.LOG: log}):
            self.assertIn("1 taken out", self.run_once(lists=[]))
        with open(os.path.join(self.d, "sync", safesync.FOLDS)) as f:
            e = json.loads(f.read().splitlines()[-1])
        self.assertEqual((e["gone"], e["rows"]), ("1", [["image", "1"]]))
        self.assertEqual([os.path.basename(p) for p in e["files"] if "/Artwork/" in p], ["b1.jpg", "b1_m.jpg"])
        self.assertFalse(os.path.exists(os.path.join(art, "b1.jpg")))  # (off the USB: the Undo has it)


class AppsOpen(unittest.TestCase):
    def test_only_the_dj_apps_themselves(self):
        for ps, want in (("/Applications/rekordbox 7/rekordbox.app/Contents/MacOS/rekordboxAgent\n", []),
                         ("/Applications/rekordbox 7/rekordbox.app/Contents/MacOS/rekordbox\n", ["rekordbox"]),
                         ("/Applications/Serato DJ Pro.app/Contents/MacOS/Serato DJ Pro\n", ["Serato DJ"]),
                         ("/Applications/Engine DJ.app/Contents/MacOS/Engine DJ\n", ["Engine DJ"])):
            with mock.patch.object(safesync.subprocess, "run", lambda *a, ps=ps, **k: mock.Mock(stdout=ps)):
                self.assertEqual(safesync.apps_open(), want, ps)


class Options(unittest.TestCase):
    """5: the sheet's asks are options that never start a sync; Go runs one as your press."""

    def test_asks_never_start_a_sync(self):
        import app
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        runs, fixes = [], []
        with mock.patch.object(app, "DIR", d), mock.patch.object(app, "dj_run", lambda w=0, press=False: runs.append(press)), \
                mock.patch.object(app, "sync_fix_usb", lambda: fixes.append(1)):
            self.assertIsNone(app.dj_post("/api/dj/options", {"askAdds": False}))
            self.assertFalse(dj.options(d)["askAdds"])
            self.assertEqual(runs, [])
            self.assertIsNone(app.dj_post("/api/dj/sync-answer", {"never": ["lists", "bogus"], "sigs": ["x1"], "go": True}))
            self.assertFalse(dj.options(d)["askLists"])
            self.assertTrue(dj.options(d)["askCues"])
            self.assertIn("x1", safesync.guard(d).ok)
            self.assertEqual((runs, fixes), ([], [1]))
            self.assertEqual(app.dj_post("/api/dj/sync-undo", {"id": "nope"}), "That sync can't be undone any more")
            st = app.safe_state(dj.options(d))
            self.assertEqual(st["ask"], {"adds": False, "cues": True, "lists": False})
            # a Redo left running by an app that quit says Redo, not Undo
            safesync.undo_said(d, "", running=True, redo=True)
            with mock.patch.object(safesync.time, "time", lambda t0=time.time(): t0 + 1000):
                self.assertEqual(app.safe_state(dj.options(d))["undo"]["said"], "Redo stopped: try again")


class SeratoCues(unittest.TestCase):
    """6: a hot cue set or moved in Serato comes into the shared cues; one changed in another app as well stands."""

    def setUp(self):
        self.was = cues.GUARD
        self.addCleanup(setattr, cues, "GUARD", self.was)
        cues.GUARD = None

    def test_moved_or_renamed_is_an_edit_a_colour_alone_is_not(self):
        self.assertTrue(cues.serato_moved({"ms": 5000}, None))
        self.assertTrue(cues.serato_moved({"ms": 5000}, {"ms": 4000}))
        self.assertTrue(cues.serato_moved({"ms": 4000, "name": "Drop"}, {"ms": 4000}))
        self.assertFalse(cues.serato_moved({"ms": 4001, "color": "#ff0000"}, {"ms": 4000}))

    def test_a_serato_pad_comes_in(self):
        mac = place("mac", "mac", {"hot:A": A})
        bases = {"mac": {"hot:A": cues.project("mac", "hot:A", A, REL)}}
        truth = {"hot:A": dict(A)}
        t = {"serato@LEXAR": {"0": {"ms": 4000, "name": "Deck"}}}
        got = ("serato@LEXAR", {0: {"ms": 9000, "name": "Drop"}, 1: {"ms": 20000, "name": "Out"}})
        self.assertEqual(cues.serato_take(REL, t, truth, [mac], bases, got, 0), (2, set(), set()))
        self.assertEqual((truth["hot:A"]["ms"], truth["hot:A"]["name"]), (9000, "Drop"))
        self.assertEqual(truth["hot:B"]["ms"], 20000)
        w, _ = cues.merge(REL, [mac], truth, bases, [], set(), {})  # (then rekordbox gets it, like any edit)
        self.assertEqual(w["mac"]["hot:A"]["ms"], 9000)

    def test_one_changed_in_another_app_as_well_stands(self):
        mac = place("mac", "mac", {"hot:A": A})
        bases = {"mac": {"hot:A": cues.project("mac", "hot:A", A, REL)}}
        mac.have[REL]["cues"]["hot:A"] = cues.project("mac", "hot:A", {"ms": 7000}, REL)
        truth = {"hot:A": dict(A)}
        t = {"serato@LEXAR": {"0": {"ms": 4000, "name": "Deck"}}}
        got = ("serato@LEXAR", {0: {"ms": 9000}})
        self.assertEqual(cues.serato_take(REL, t, truth, [mac], bases, got, 0), (0, {"hot:A"}, set()))
        self.assertEqual(truth["hot:A"], A)
        cues.GUARD = safesync.Guard()  # (through Guard, as every app's: it waits for your Go)
        self.assertEqual(cues.serato_take(REL, t, truth, [mac], bases, got, 0), (0, set(), {"hot:A"}))
        self.assertEqual(truth["hot:A"], A)
        self.assertEqual(cues.GUARD.held, {(REL, "hot:A")})

    def test_the_first_read_brings_nothing_in_it_asks(self):
        g = cues.GUARD = safesync.Guard(ask=False)
        truth, got = {}, ("serato@LEXAR", {0: {"ms": 9000}}, True)
        self.assertEqual(cues.serato_take(REL, {}, truth, [], {}, got, 0), (0, set(), {"hot:A"}))
        self.assertEqual(truth, {})
        cues.GUARD = safesync.Guard(ok={g.found[0]["sig"]})  # (your Go on the sheet)
        self.assertEqual(cues.serato_take(REL, {}, truth, [], {}, got, 0), (1, set(), set()))
        self.assertEqual(truth["hot:A"]["ms"], 9000)


class SeratoRoundTrip(unittest.TestCase):
    """6, through a whole cues.sync with a Serato USB: Serato's own pads go through Guard, the base is what
    Serato's file holds (a re-read is never a new edit), and the first read after an upgrade asks."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.src = os.path.join(self.d, "lib")
        os.makedirs(self.src)
        open(os.path.join(self.src, "a.mp3"), "wb").close()
        self.usb = os.path.join(self.d, "LEXAR")
        put(os.path.join(self.usb, "_Serato_", "database V2"), "")
        self.p = os.path.join(songplace.folder(self.usb, self.d), "a.mp3")
        song(self.p)
        self.mac = Fake("mac", "mac", {"a.mp3": {"hot:A": {"ms": 4000, "name": "Deck", "color": "#CC0000"}}})
        self.mac.file = os.path.join(self.d, "master.db")
        self.mac.have["a.mp3"]["time"] = 1.0
        for p in (mock.patch.object(cues, "apply", fake_apply), mock.patch.object(cues, "GUARD", None),
                  mock.patch.object(cues, "gather", lambda *a, **k: ([self.mac], [], []))):
            p.start()
            self.addCleanup(p.stop)

    def run_(self, g=None):
        cues.GUARD = g
        return cues.sync(self.d, self.src, self.usb, rels=["a.mp3"], smart=False, keep=True, is_open=lambda: False)

    def pad(self):
        return serato.cues(self.p).get(0, {}).get("ms")

    def edit(self, ms, name):
        time.sleep(0.01)
        serato.add_cues(self.p, {0: {"ms": ms, "name": name, "color": "#CC0000"}}, same_size=True, replace=True)

    def test_serato_in_and_out(self):
        self.run_(safesync.Guard())
        self.assertEqual(self.pad(), 4000)  # (rekordbox's cue goes to Serato)
        self.assertEqual(self.run_(safesync.Guard()).get("line"), "")  # (a re-read is never a new edit)
        self.edit(9000, "Drop")
        self.assertIn("brought in from Serato", self.run_(safesync.Guard()).get("line"))
        self.assertEqual(self.mac.cues("a.mp3")["hot:A"]["ms"], 9000)
        self.assertEqual(self.run_(safesync.Guard()).get("line"), "")

    def test_both_changed_waits_then_go(self):
        self.run_()
        self.edit(16000, "Ser")
        self.mac.have["a.mp3"]["cues"]["hot:A"] = {"ms": 12000, "name": "Mine", "color": "#CC0000"}
        self.mac.have["a.mp3"]["time"] = 2.0
        sigs = set()
        for _ in range(2):
            g = safesync.Guard()
            self.run_(g)
            self.assertEqual(g.held, {("a.mp3", "hot:A")})
            self.assertEqual((self.pad(), self.mac.cues("a.mp3")["hot:A"]["ms"]), (16000, 12000))
            sigs |= {f["sig"] for f in g.found}
        self.assertEqual(len(sigs), 1)  # (the same question each time, never a loop)
        self.run_(safesync.Guard(ok=sigs))
        self.assertEqual((self.pad(), self.mac.cues("a.mp3")["hot:A"]["ms"]), (12000, 12000))
        g = safesync.Guard()
        self.run_(g)
        self.assertEqual((g.held, g.found), (set(), []))

    def test_the_first_run_after_an_upgrade_asks(self):
        self.run_()
        state = os.path.join(self.d, "cues-state.json")
        st = json.loads(text(state))
        st.pop("seratoAt", None)
        put(state, json.dumps(st))
        self.edit(30000, "Old")
        for _ in range(2):
            g = safesync.Guard(ask=False)
            self.run_(g)
            self.assertEqual(g.held, {("a.mp3", "hot:A")})
            self.assertEqual((self.pad(), self.mac.cues("a.mp3")["hot:A"]["ms"]), (30000, 4000))


class SeratoHeldStart(SeratoRoundTrip):
    """An MP3 whose start was read as 0 behind its big cover: where The Crate has ever worked with Serato it keeps that
    start, so not one pad moves and an edit comes in as made; where it hasn't it gets its right start, and Serato's
    pads go by that from the first run it's used (cues.held_elsewhere, cues.starts)."""
    test_serato_in_and_out = test_both_changed_waits_then_go = test_the_first_run_after_an_upgrade_asks = None

    def setUp(self):
        super().setUp()
        big(os.path.join(self.src, "a.mp3"))

    def measured(self):
        return measure(self.d, self.src, ["a.mp3"], self.d)

    def kept(self):
        self.assertEqual(self.measured(), ({"a.mp3": 0.0}, []))

    def go(self, **k):
        g = safesync.Guard(**k)
        line = self.run_(g).get("line")
        self.sigs = {f["sig"] for f in g.found}
        return line, sorted(g.held)

    def rekordbox(self):
        return {k: v["ms"] for k, v in self.mac.cues("a.mp3").items()}

    def pads(self):
        return {i: v["ms"] for i, v in serato.cues(self.p).items()}

    def still(self, pads, rekordbox):
        for _ in range(3):
            self.kept()
            self.assertEqual(self.go(), ("", []))
            self.assertEqual((self.pads(), self.rekordbox()), (pads, rekordbox))

    def mine(self):
        """rekordbox's cue given to Serato, a pad set by hand there and taken in, all on the start it had."""
        self.measured_before()
        self.go()
        self.edit(9000, "Mine")
        self.go()
        self.assertEqual((self.pads(), self.rekordbox()), ({0: 9000}, {"hot:A": 9000}))

    def measured_before(self):
        put(os.path.join(self.d, "dj-tempo.json"), json.dumps({"a.mp3": {"grid": {"lead": 0.0}}}))
        cues.lead_of.__defaults__[0].clear()

    def test_a_pad_set_there_keeps_its_place(self):
        self.mine()
        self.still({0: 9000}, {"hot:A": 9000})

    def test_an_edit_not_read_yet_comes_in_as_made(self):
        for ask in (True, False):
            self.setUp()
            self.mine()
            self.edit(9500, "Mine")
            self.kept()
            self.assertEqual(self.go(ask=ask)[1], [])
            self.still({0: 9500}, {"hot:A": 9500})

    def test_one_of_two_pads_edited(self):
        self.mine()
        for ms in (12000, 12500):
            time.sleep(0.01)
            serato.add_cues(self.p, {1: {"ms": ms, "name": "B", "color": "#CC0000"}}, same_size=True, replace=True)
            self.kept(), self.go()
        self.still({0: 9000, 1: 12500}, {"hot:A": 9000, "hot:B": 12500})

    def test_rekordboxs_cue_on_a_pad_holds_it_too(self):
        """(Nothing tells it from a pad set there and taken in: it stays as it is.)"""
        self.measured_before()
        self.go()
        self.still({0: 4000}, {"hot:A": 4000})

    def held(self):
        return cues.held_elsewhere(self.d, ["a.mp3", "new.mp3"], self.src, self.d)

    def away(self, back=False):
        """Serato's folder off the USB, or back on it: as if it was never used there."""
        there, gone = os.path.join(self.usb, "_Serato_"), self.usb + " out"
        os.rename(*((gone, there) if back else (there, gone)))

    def test_where_serato_is_used_nothing_is_measured_anew(self):
        every = {"a.mp3", "new.mp3"}
        self.assertEqual(self.held(), every)  # (its USB is in)
        self.kept()
        self.away()
        self.assertEqual(self.held(), set())
        for name, note in (("cues-state.json", {"tracks": {"other.mp3": {"truth": {}, "serato@X": {}}}}),
                           ("cues-state.json", {"seratoAt": {"serato@X": {}}}),
                           ("smart-cues.json", {"songs": {"other.mp3": {"done": ["serato@X"]}}}),
                           ("cues-history.json", [{"changes": [{"rel": "other.mp3", "place": "serato@X"}]}]),
                           ("grid-edits.json", {"other.mp3": {"bpm": 120, "ms": 310, "by": "serato@X"}}),
                           ("grid-carry.json", {"other.mp3": {"from": "serato@X"}}), (dj.OPTS, {"mainApp": "serato"})):
            at = os.path.join(self.d, name)
            put(at, json.dumps(note))
            self.assertEqual(self.held(), every, (name, note))  # (that USB is out: what it holds can't be seen)
            os.remove(at)
        ask = {"rel": "other.mp3", "win": {"app": "rekordbox"}, "lose": [{"app": "Serato"}]}
        with mock.patch.object(safesync, "held", lambda d: [ask]):
            self.assertEqual(self.held(), every)
        for name in cues.SERATO_NOTES:  # (a note that can't be read: it can't tell)
            at = os.path.join(self.d, name)
            os.makedirs(at)
            with mock.patch("builtins.print"):
                self.assertEqual(self.held(), every, name)
            os.rmdir(at)
        put(os.path.join(self.d, "dj-lists-written.json"), json.dumps({"serato@X": ["A list"]}))  # (lists, no cue or grid)
        self.assertEqual(self.held(), set())
        self.assertEqual(self.measured(), ({"a.mp3": LEAD}, ["a.mp3"]))

    def test_its_notes_lost_with_the_usb_out_its_pads_stay(self):
        """The runs before the USB is back find it by rekordbox's cues, and keep that with the song."""
        for p in (mock.patch.object(cues, "mac_open", lambda db: mock.Mock()),
                  mock.patch.object(cues, "mac_read", lambda db, src, rels: {r: h for r, h in self.mac.have.items() if r in rels})):
            p.start()
            self.addCleanup(p.stop)
        for lost in (("cues-state.json",), (*cues.SERATO_NOTES, "dj-analysis.json", "dj-tempo.json")):
            self.setUp()
            self.mine()
            time.sleep(0.01)
            serato.add_cues(self.p, {1: {"ms": 12500, "name": "B", "color": "#CC0000"}}, same_size=True, replace=True)
            self.kept(), self.go()
            for name in lost:
                if os.path.exists(os.path.join(self.d, name)):
                    os.remove(os.path.join(self.d, name))
            self.away()
            for _ in range(2):
                self.kept()
                self.assertEqual(self.go()[1], [])
            self.away(back=True)
            self.kept()
            self.assertEqual(self.go()[1], [])
            self.still({0: 9000, 1: 12500}, {"hot:A": 9000, "hot:B": 12500})

    def test_a_new_song_there_is_read_as_before(self):
        self.kept()
        big(os.path.join(self.src, "new.mp3"))
        self.assertEqual(measure(self.d, self.src, ["a.mp3", "new.mp3"], self.d), ({"a.mp3": 0.0, "new.mp3": 0.0}, ["new.mp3"]))
        self.assertEqual(cues.starts(self.d), {})

    def test_it_keeps_its_start_under_a_new_name(self):
        for out in (True, False):  # (the USB out or in meanwhile)
            self.setUp()
            self.mine()
            self.kept()
            os.rename(os.path.join(self.src, "a.mp3"), os.path.join(self.src, "b.mp3"))
            put(os.path.join(self.d, "dj-moved.tsv"), "a.mp3\tb.mp3\n")
            dj.follow(self.d, self.src)
            if out:
                os.rename(self.usb, self.usb + " out")
            for _ in range(2):
                self.assertEqual(measure(self.d, self.src, ["b.mp3"], self.d), ({"b.mp3": 0.0}, []))
            if out:
                os.rename(self.usb + " out", self.usb)
            os.rename(self.p, os.path.join(os.path.dirname(self.p), "b.mp3"))
            self.mac.have["b.mp3"] = self.mac.have.pop("a.mp3")
            for _ in range(3):
                g = cues.GUARD = safesync.Guard()
                cues.sync(self.d, self.src, self.usb, rels=["b.mp3"], smart=False, keep=True, is_open=lambda: False)
                self.assertEqual(measure(self.d, self.src, ["b.mp3"], self.d), ({"b.mp3": 0.0}, []))
            self.assertEqual((g.held, self.mac.cues("b.mp3")["hot:A"]["ms"]), (set(), 9000))

    def test_serato_first_used_after_it_was_measured(self):
        """A pad set there is the same sound in rekordbox from the first run on: with The Crate's own grid alone, and
        when smart cues or rekordbox's grid come later (never written over, never asked)."""
        self.away()
        self.mac.have["a.mp3"]["cues"] = {}
        self.assertEqual(self.measured(), ({"a.mp3": LEAD}, ["a.mp3"]))

        def note(name, d):
            put(os.path.join(self.d, name), json.dumps(d))
            cues.lead_of.__defaults__[0].clear()
        note("dj-tempo.json", {"a.mp3": {"own": {"lead": LEAD}}})
        self.away(back=True)
        self.go()
        self.edit(9000, "Mine")
        self.go()
        smart = lambda **k: {"songs": {"a.mp3": {"v": smartcues.VERSION, "points": [{"id": 1, "s": 30.0, "label": "Drop"}], **k}}}  # noqa: E731
        for ms, notes in ((9000, []), (9000, [("smart-cues.json", smart(lead=LEAD))]), (9000, [("smart-cues.json", smart(lead=0.0, put=[1]))]),
                          (9000, [("dj-tempo.json", {"a.mp3": {"grid": {"lead": LEAD}}})]), (9500, [])):
            for n in notes:
                note(*n)
            if self.pads() != {0: ms}:
                self.edit(ms, "Mine")
                self.go()
            for _ in range(2):
                self.assertEqual((self.go(), self.pads(), self.rekordbox()), (("", []), {0: ms}, {"hot:A": ms + 38}), notes)
        self.mac.have["a.mp3"]["cues"]["hot:B"] = {"ms": 5000, "name": "B", "color": "#CC0000"}
        self.mac.have["a.mp3"]["time"] = time.time() + 60
        self.go()
        self.assertEqual(self.pads(), {0: 9500, 1: 4962})
        note("dj-tempo.json", {})
        self.assertEqual(self.measured(), ({"a.mp3": LEAD}, []))  # (its start stays the one it was measured at)
        self.assertEqual(self.go(), ("", []))


class FullSyncHeld(unittest.TestCase):
    """1, through a whole cues.sync and the record the chip reads (held_put), then Go."""

    def test_held_until_go(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "lib")
        os.makedirs(src)
        rels = ["a.mp3", "b.mp3"]
        for r in rels:
            open(os.path.join(src, r), "wb").close()
        a = {"ms": 4000, "name": "Deck", "color": "#CC0000"}
        mac = Fake("mac", "mac", {r: {"hot:A": dict(a)} for r in rels})
        mac.file = os.path.join(d, "master.db")
        usb = Fake("usbdb@LEXAR", "usbdb", {r: {"hot:A": dict(a)} for r in rels})
        run = lambda: cues.sync(d, src, "", rels=rels, smart=False, keep=True, is_open=lambda: False)  # noqa: E731
        with mock.patch.object(cues, "apply", fake_apply), mock.patch.object(cues, "GUARD", None), \
                mock.patch.object(cues, "gather", lambda *a, **k: ([mac, usb], [], [])):
            run()
            mac.have["a.mp3"]["cues"]["hot:A"] = {"ms": 8000, "name": "Mine", "color": "#CC0000"}
            mac.have["a.mp3"]["times"] = {"hot:A": 10.0}
            usb.have["a.mp3"]["cues"]["hot:A"] = {"ms": 12000, "name": "Deck", "color": "#CC0000"}
            usb.have["a.mp3"]["times"] = {"hot:A": 20.0}
            mac.have["b.mp3"]["cues"]["hot:A"] = {"ms": 6000, "name": "Deck", "color": "#CC0000"}
            mac.have["b.mp3"]["times"] = {"hot:A": 10.0}
            sigs = set()
            for _ in range(2):
                cues.GUARD = safesync.guard(d)
                run()
                safesync.held_put(d, "LEXAR", cues.GUARD)
                self.assertEqual((mac.cues("a.mp3")["hot:A"]["ms"], usb.cues("a.mp3")["hot:A"]["ms"]), (8000, 12000))
                self.assertEqual(usb.cues("b.mp3")["hot:A"]["ms"], 6000)  # (one app's edit goes, as ever)
                self.assertEqual([(x["rel"], x["key"], x["usb"]) for x in safesync.held(d)], [("a.mp3", "hot:A", "LEXAR")])
                sigs |= {x["sig"] for x in safesync.held(d)}
            self.assertEqual(len(sigs), 1)
            safesync.approve(d, list(sigs))
            cues.GUARD = safesync.guard(d)
            run()
            safesync.held_put(d, "LEXAR", cues.GUARD)
            self.assertEqual((mac.cues("a.mp3")["hot:A"]["ms"], usb.cues("a.mp3")["hot:A"]["ms"]), (12000, 12000))
            self.assertEqual(safesync.held(d), [])


class PreviewEqualsReal(unittest.TestCase):
    """2: the sheet's counts are the sync run dry: the same cues the real sync then writes, Serato's pads and smart
    cues included, and the dry run changes nothing."""

    def test_the_counts_are_what_the_sync_then_writes(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "lib")
        os.makedirs(src)
        rels = ["mix.mp3", "his.mp3", "pure.mp3"]
        for r in rels + ["new.mp3"]:
            open(os.path.join(src, r), "wb").close()

        def counting(places, usb, writes, backups, problems, is_open):
            by = {p.name: p for p in places}
            done = ({n for n, w in writes.items() if w and by[n].writable} if cues.DRY
                    else fake_apply(places, usb, writes, backups, problems, is_open))
            cues.WROTE.update((rel, k) for n in done for rel, ks in writes[n].items() for k in ks)
            return done
        usb = os.path.join(d, "LEXAR")
        put(os.path.join(usb, "_Serato_", "database V2"), "")
        folder = songplace.folder(usb, d)
        for r in rels + ["new.mp3"]:
            song(os.path.join(folder, r))
        made = lambda: {"points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0, "down": DOWN,  # noqa: E731
                        "v": smartcues.VERSION, "size": 0, "rb": False}
        smartcues.save(d, {"songs": {r: made() for r in rels}, "since": 0})
        mac = Fake("mac", "mac", {r: {} for r in rels + ["new.mp3"]})
        mac.file = os.path.join(d, "master.db")
        points = lambda path, pssi=None, step=None, **k: {  # noqa: E731
            "points": [dict(p) for p in OLD], "bar": round(BAR, 4), "lead": 0, "from": "sound", "down": DOWN}
        with mock.patch.object(cues, "apply", counting), mock.patch.object(cues, "GUARD", None), \
                mock.patch.object(smartcues, "points", points), \
                mock.patch.object(cues, "gather", lambda *a, **k: ([mac], [], [])):
            cues.sync(d, src, usb, rels=rels, smart="all", keep=True, is_open=lambda: False, bars=True)
            # then: your own cue in rekordbox, your own pad in Serato, a new song for smart cues
            mac.have["his.mp3"]["cues"]["hot:H"] = {"ms": 90000, "name": "Mine", "color": "#CC0000"}
            mac.have["his.mp3"]["time"] = time.time()
            serato.add_cues(os.path.join(folder, "pure.mp3"), {7: {"ms": 120000, "name": "SerMine", "color": "#CC0000"}},
                            same_size=True, replace=True)
            data = smartcues.load(d)
            data["songs"]["new.mp3"] = made()
            smartcues.save(d, data)

            def snap():
                files = {}
                for base in (folder, d):
                    for f in os.listdir(base):
                        if os.path.isfile(os.path.join(base, f)):
                            with open(os.path.join(base, f), "rb") as got:
                                files[os.path.join(base, f)] = got.read()
                return json.dumps(mac.have, sort_keys=True), files
            before = snap()
            p = cues.preview(d, src, usb, rels=rels + ["new.mp3"], smart="all", keep=True, is_open=lambda: False)
            dry = set(cues.WROTE)
            self.assertEqual(snap(), before)  # (the dry run wrote nothing anywhere)
            cues.GUARD = safesync.Guard(ask=False)
            cues.sync(d, src, usb, rels=rels + ["new.mp3"], smart="all", keep=True, is_open=lambda: False, bars=True)
        self.assertEqual(dry, set(cues.WROTE))
        self.assertEqual((p["cues"], p["songs"]), (len(dry), len({r for r, _ in dry})))
        self.assertIn(("pure.mp3", "hot:H"), dry)  # (Serato's pad)
        self.assertIn(("new.mp3", "hot:A"), dry)  # (smart cues)
        self.assertIn(("his.mp3", "hot:H"), dry)


class Plan(unittest.TestCase):
    """2: the sheet's plan runs that dry sync for every song bound for any deck, as the real run would."""

    def test_the_plan_runs_the_sync_dry_for_every_song(self):
        d, v = (os.path.realpath(tempfile.mkdtemp()) for _ in range(2))
        for p in (d, v):
            self.addCleanup(shutil.rmtree, p, True)
        stick, src = os.path.join(v, "LEXAR"), os.path.join(d, "lib")
        os.makedirs(stick)
        o = {**dj.options(d), "cues": True, "smartCues": "all", "smartBars": True, "smartLook": {}, "askCues": True}
        ran = []

        def run(cmd, input=None, **k):
            ran.append((cmd, json.loads(input)))
            return mock.Mock(returncode=0, stdout='{"cues": 3, "songs": 2, "yours": [{"rel": "x/a.mp3", "key": "hot:A", '
                                                  '"sig": "s"}]}\n')
        with mock.patch.object(dj.usbroles, "main_name", lambda *a, **k: "LEXAR"), \
                mock.patch.object(dj.usbroles, "info", lambda *a, **k: {"id": "AAAA"}), \
                mock.patch.object(dj.usbroles, "tag", lambda *a, **k: "LEXAR"), \
                mock.patch.object(dj.usbroles, "kept", lambda *a, **k: []), \
                mock.patch.object(dj, "library", lambda *a, **k: [{"rel": "a.mp3"}, {"rel": "off.mp3"}]), \
                mock.patch.object(dj.removed, "off_usb", lambda *a, **k: {"off.mp3"}), \
                mock.patch.object(dj, "options", lambda *a, **k: o), \
                mock.patch.object(dj, "playlists", lambda *a, **k: []), \
                mock.patch.object(dj, "PY", sys.executable), mock.patch.object(dj.subprocess, "run", run):
            got = dj.plan(d, src, v)
            want = {**dj.cue_job(d, src, stick, ["a.mp3", "off.mp3"], smart="all", keep=True, bars=True, look={},
                                 follow=False), "preview": True}
        self.assertEqual(len(ran), 1)
        self.assertTrue(ran[0][0][1].endswith("cues.py"))
        self.assertEqual(ran[0][1], want)  # (every song: the one kept off the USB still goes to rekordbox)
        self.assertEqual((got["cues"], got["cueSongs"], got["yours"][0]["song"], got["usb"]), (3, 2, "a", "LEXAR"))


DOM = r"""
class E {
  constructor(tag) { this.tag = tag; this.kids = []; this.dataset = {}; this.hidden = false; this.className = ''; this.own = ''; this.open = false; }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; this.own = ''; }
  get textContent() { return this.own + this.kids.map(k => typeof k === 'string' ? k : k.textContent).join(''); }
  set textContent(v) { this.own = String(v); this.kids = []; }
  get children() { return this.kids.filter(k => typeof k !== 'string'); }
  all(tag) { const out = []; for (const k of this.children) { if (k.tag === tag) out.push(k); out.push(...k.all(tag)); } return out; }
  showModal() { this.open = true; } close() { this.open = false; } focus() {} click() { clicked.push(this.tag); }
}
const ids = {}, clicked = [], posts = [], toasts = [];
const document = { createElement: t => new E(t), getElementById: id => ids[id] || (ids[id] = new E(id)) };
let S = {}, pressed = null, ranAt = 0;
const post = async (u, b) => { posts.push([u, b]); return true; };
const say = () => {}, toast = t => toasts.push(t), load = () => {}, asName = s => s.title;
let askFirst = async () => true;
"""

SCRIPT = r"""
const now = Date.now() / 1000, out = {}, sheet = $('safeSheet'), chip = $('safeChip');
sheet.open = true; safe.at = now; safe.force = true;
S.safe = { plan: { at: now, adds: 2, cues: 1, lists: 0, yours: [] }, ask: { adds: true, cues: true, lists: true }, held: [], rows: [] };
drawSafe();
const rows = $('safeRows').children;
out.rows = rows.map(li => [li.children[0].textContent, li.className, li.all('label').map(l => l.textContent)]);
out.mine = [$('safeMine').textContent, $('safeMine').className];
const box = rows[0].all('input')[0]; box.checked = true; box.onchange();
safeGo();
out.go = posts.pop(); out.closed = !sheet.open;
S.safe.held = [{ sig: 's1', rel: 'x/a.mp3', key: 'hot:A', song: 'a', win: { app: 'Engine DJ' }, lose: [{ app: 'rekordbox' }] },
               { sig: 's2', rel: 'x/b.mp3', key: 'hot:B', song: 'b', win: { app: 'Serato' }, lose: [{ app: 'rekordbox' }] }];
sheet.open = true;
drawSafe();
out.chip = [chip.hidden, chip.textContent, chip.all('button').map(b => b.textContent)];
out.mine2 = [$('safeMine').all('b')[0].textContent, $('safeMine').all('li').map(li => li.textContent)];
safeGo(); out.go2 = posts.pop();
S.safe.held = []; S.safe.paused = true; drawSafe();
out.paused = [chip.hidden, chip.textContent, chip.all('button').map(b => b.textContent)];
chip.all('button')[0].onclick(); out.clicked = clicked;
S.safe.paused = false; drawSafe(); out.gone = chip.hidden;
S.safe.rows = [{ id: 'a', at: now, libs: ['rekordbox', 'USB'], sticks: ['LEXAR'], size: 3000 },
               { id: 'b', at: now - 60, libs: ['Engine DJ'], sticks: ['LEXAR'], size: 2e6, undone: 'redo-x', redo: 'redo-x' }];
drawHist(S.safe);
out.hist = $('syncRows').children.map(li => [li.all('small')[0].textContent, li.all('button').map(b => b.textContent)]);
S.safe.rows[0].rest = true; S.safe.rest = 'a'; S.safe.paused = true; S.safe.undo = { said: 'Undo stopped partway, at Serato on LEXAR', at: now };
drawHist(S.safe); drawSafe();
out.rest = [$('syncRows').children.map(li => [li.all('small')[0].textContent, li.all('button').map(b => b.textContent)]),
            $('syncHistSay').hidden, chip.textContent];
chip.all('button')[0].onclick(); out.restGo = posts.pop();
S.safe = { plan: { at: now, adds: 3, cues: 0, lists: 0, yours: [] }, ask: { adds: false, cues: true, lists: true }, held: [], rows: [] };
safe.force = false; sheet.open = true; drawSafe();
out.quiet = [!sheet.open, posts.pop()];
// an Undo pressed on the phone away from home, waiting in the cloud for this Mac: said, with Cancel; Sync history off
S.safe = { held: [], rows: [{ id: 'a', at: now, libs: ['rekordbox'], sticks: [], size: 3000 }], wait: { n: 5, op: 'undo', id: 'a', redo: false } };
sheet.open = false; drawSafe(); drawHist(S.safe);
out.wait = [chip.hidden, chip.textContent, $('syncRows').children.map(li => li.all('button').map(b => !!b.disabled))];
chip.all('button')[0].onclick(); out.cancel = posts.pop();
S.safe.wait = { n: 6, op: 'rest', id: 'a' }; drawSafe(); out.waitRest = chip.textContent;
S.safe.wait = null; drawSafe(); drawHist(S.safe);
out.waitGone = [chip.hidden, $('syncRows').children.map(li => li.all('button').map(b => !!b.disabled))];
(async () => {  // Undo the rest with syncs made since: named first, with Cancel
  S.safe = { rows: [], later: [{ id: 'b', at: now - 60, n: 4 }, { id: 'c', at: now, n: 1 }] };
  let ask = null, n = posts.length;
  askFirst = async a => { ask = a; return false; };
  await syncRest('a');
  out.ask = [ask.title, ask.yes, ask.list.all('li').map(li => li.textContent.slice(li.textContent.indexOf(' · '))),
             posts.length - n];
  askFirst = async () => true;
  await syncRest('a');
  out.askGo = posts.pop();
  toasts.length = 0;  // an Undo's end: what it left as the sync made it, never "Sync undone." then
  safe.undoWas = 1; drawSafeChip({ undo: { at: now, said: '', left: ['1 song stays off LEXAR (its file is gone)'] } });
  safe.undoWas = 1; drawSafeChip({ undo: { at: now, said: '', left: [], kept: 2 } });
  out.toasts = toasts.slice();
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    """The sheet, the chip and Sync history as the Mac page draws them: dj.html's own code on a stand-in page."""

    def test_the_sheet_the_chip_and_sync_history(self):
        page = text(os.path.join(HERE, "dj.html"))
        helpers = [ln for ln in page.splitlines() if ln.startswith(("const $ = ", "const num = ", "const size = ",
                                                                    "const many = "))]
        el = page[page.index("function el(tag"):]
        el = el[:el.index("\n}\n") + 3]
        code = DOM + "\n".join(helpers) + "\n" + el + page[page.index("const SAFE_SAY"):
                                                           page.index("// Your USBs (usbroles.py)")] + SCRIPT
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(out["rows"], [["2 songs added", "", ["Don't ask again"]], ["1 cue changed", "", ["Don't ask again"]],
                                       ["0 playlists changed", "zero", []]])
        self.assertEqual(out["mine"], ["✓ Nothing of yours changes.", "safeMine ok"])
        self.assertEqual(out["go"], ["/api/dj/sync-answer", {"go": True, "never": ["adds"], "sigs": []}])
        self.assertTrue(out["closed"])
        self.assertEqual(out["chip"], [False, "Cues differ on 2 songsReview", ["Review"]])
        self.assertEqual(out["mine2"][0], "Your cues on 2 songs: the newer edit wins")
        self.assertEqual(out["mine2"][1][0], "aHot cue A · Engine DJ's replaces rekordbox's")
        self.assertEqual(out["go2"], ["/api/dj/sync-answer", {"go": True, "never": [], "sigs": ["s1", "s2"]}])
        self.assertEqual(out["paused"], [False, "Auto sync paused after your UndoSync now", ["Sync now"]])
        self.assertEqual(out["clicked"], ["run"])  # (Sync now is Update DJ apps & USB, your press)
        self.assertTrue(out["gone"])
        self.assertEqual(out["hist"], [["rekordbox, USB · LEXAR · 3 KB", ["Undo"]],
                                       ["Undone · Engine DJ · LEXAR · 2 MB", ["Redo"]]])
        self.assertEqual(out["rest"], [[["Stopped partway · rekordbox, USB · LEXAR · 3 KB", ["Undo the rest"]],
                                        ["Undone · Engine DJ · LEXAR · 2 MB", []]], True, "Undo stopped partwayUndo the rest"])
        self.assertEqual(out["restGo"], ["/api/dj/sync-undo", {"id": "a", "redo": False}])  # (no ask: on from where it stopped)
        self.assertEqual(out["quiet"], [True, ["/api/dj/sync-answer", {"go": True, "never": [], "sigs": []}]])
        self.assertEqual(out["wait"], [False, "Undo from your phone: waitingCancel", [[True]]])
        self.assertEqual(out["cancel"], ["/api/dj/sync-cancel", {"n": 5}])
        self.assertEqual(out["waitRest"], "Undo the rest from your phone: waitingCancel")
        self.assertEqual(out["waitGone"], [True, [[False]]])
        self.assertEqual(out["ask"], ["Also undo 2 later syncs?", "Undo the rest", [" · 4 changes", " · 1 change"], 0])
        self.assertEqual(out["askGo"], ["/api/dj/sync-undo", {"id": "a", "redo": False}])
        self.assertEqual(out["toasts"], [
            "Undone, except: 1 song stays off LEXAR (its file is gone). Auto sync waits until you press "
            "Update DJ apps & USB.",
            "Sync undone. Auto sync waits until you press Update DJ apps & USB. Kept 2 changes you made "
            "after this sync."])


class Phone(unittest.TestCase):
    """The phone has the same sheet and chip, through the app's own route."""

    def test_the_phone_has_the_sheet_and_the_chip(self):
        m = text(os.path.join(HERE, "m.html"))
        for s in ('<dialog id="safeM"', "/m/api/safe", "Cues differ on", "Auto sync paused after your Undo",
                  'data-safe="review"', 'data-safe="go"', 'data-safe="rest"', "Undo the rest", "Also undo ",
                  "safeAt.later", "Undone, except: "):
            self.assertIn(s, m)
        self.assertIn('"/m/api/safe"', text(os.path.join(HERE, "app.py")))

    def test_undo_the_rest_from_the_phone(self):
        import app
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        said = []
        with mock.patch.object(app, "DIR", d), mock.patch.object(app, "safe_undo", lambda b: said.append(b)):
            self.assertEqual(app.safe_op({"op": "rest"}), "Nothing left to undo")
            safesync._save(os.path.join(d, safesync.HISTORY), [{"id": "s1", "at": 1, "parts": [], "rest": "redo-1"}])
            for b in ({"op": "rest"}, {"op": "rest", "id": "s0"}):  # (pressed on another sync's: not this one)
                self.assertEqual(app.safe_op(b), "Nothing left to undo")
            self.assertIsNone(app.safe_op({"op": "rest", "id": "s1"}))
            self.assertEqual(app.safe_op({"op": "bogus"}), "bad request")
        self.assertEqual(said, [{"id": "s1"}])

    def test_undo_and_redo_a_sync_from_the_phone(self):
        import app
        said = []
        with mock.patch.object(app, "safe_undo", lambda b: said.append(b)):
            self.assertIsNone(app.safe_op({"op": "undo", "id": "s2"}))
            self.assertIsNone(app.safe_op({"op": "undo", "id": "s1", "redo": 1}))
        self.assertEqual(said, [{"id": "s2", "redo": False}, {"id": "s1", "redo": True}])

    @unittest.skipUnless(NODE, "needs node")
    def test_sync_history_on_the_phone(self):
        """m.html's own list and buttons: each sync with its Undo, Redo on the one just undone, Undo the rest
        alone while an Undo stopped partway, all off while one runs or waits for the Mac; Undo asks first, Redo
        doesn't; a button is off from its tap till the reply, so a double tap sends one."""
        m = text(os.path.join(HERE, "m.html"))
        part = lambda a, b: m[m.index(a):m.index(b, m.index(a))]
        code = (m[m.index("const esc = "):m.index("\n", m.index("const esc = "))] + "\n"
                + m[m.index("const safeWhen = "):m.index("\n", m.index("const safeWhen = "))] + "\n"
                + m[m.index("const safeBusy = "):m.index("\n", m.index("const safeBusy = "))] + "\n"
                + part("const safeMb = ", "$('#histList').onclick") + r"""
const $ = () => ({}), toast = t => toasts.push(t), toasts = [], posts = [], asked = [], offs = [], ends = [];
let safeAt = {}, yes = false, rested = [], safeAsk = null, reply = {}, cur = null;
const api = async (u, b) => { posts.push([u, b]); offs.push(cur.disabled); await new Promise(r => setTimeout(r, 5));
  if (reply instanceof Error) throw reply; return reply; };
const safeNote = async () => {}, safeRest = b => { rested.push(!!b); };
const confirm = t => { asked.push(t.split('\n')[0]); return yes; };
const btn = (h, id) => ({ dataset: id ? { h, id } : { h } });
const tap = async (h, id) => { await histGo(cur = btn(h, id)); ends.push(!!cur.disabled); };
const now = Date.now() / 1000, out = {};
const F = { rows: [{ id: 'a', at: now, libs: ['rekordbox', 'USB'], sticks: ['LEXAR'], size: 3000 },
                   { id: 'b', at: now - 60, libs: ['Engine DJ'], sticks: [], size: 2e6, undone: 'redo-x', redo: 'redo-x' },
                   { id: 'c', at: now - 120, libs: ['Serato'], sticks: [], size: 1.25e9, undone: 'x' }] };
const rows = h => h.split('<div>').slice(1).map(d => [d.replace(/<small[^]*/, '').replace(/<[^>]+>/g, '').trim() ? 1 : 0,
  (d.match(/<small[^>]*>([^<]*)/) || [])[1], (d.match(/<button[^>]*>[^<]*/g) || []).map(b => b.replace(/^<button/, ''))]);
out.list = rows(histRows(F));
out.running = rows(histRows({ ...F, undo: { running: true } })).map(r => r[2]);
out.waiting = rows(histRows({ ...F, wait: { n: 1, op: 'undo', id: 'a' } })).map(r => r[2]);
out.rest = rows(histRows({ ...F, rows: [{ ...F.rows[0], rest: true }, F.rows[1]], rest: 'a' })).map(r => r[1] + '|' + r[2]);
out.none = histRows({ rows: [] });
(async () => {
  await tap('undo', 'a'); out.no = [asked.slice(), posts.length];
  yes = true; await tap('undo', 'a'); await tap('redo', 'b'); await tap('rest');
  cur = btn('undo', 'a'); await Promise.all([histGo(cur), histGo(cur)]);  // (a double tap)
  reply = { relay: true, wait: { n: 9, op: 'redo', id: 'b' } }; await tap('redo', 'b');  // (away: kept for the Mac)
  reply = Object.assign(new Error('That needs your Mac: open The Crate on it.'), { status: 409 }); await tap('redo', 'b');
  out.go = [asked.length, posts, rested, toasts, offs, ends, safeAsk];
  console.log(JSON.stringify(out));
})();
""")
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(out["list"], [[1, "rekordbox, USB · LEXAR · 3 KB", [' data-h="undo" data-id="a">Undo']],
                                       [1, "Undone · Engine DJ · 2 MB", [' data-h="redo" data-id="b">Redo']],
                                       [1, "Undone · Serato · 1.3 GB", []]])
        off = [[' data-h="undo" data-id="a" disabled>Undo'], [' data-h="redo" data-id="b" disabled>Redo'], []]
        self.assertEqual(out["running"], off)
        self.assertEqual(out["waiting"], off)  # (an Undo pressed away from home, till the Mac takes it)
        self.assertEqual(out["rest"], ["Stopped partway · rekordbox, USB · LEXAR · 3 KB| data-h=\"rest\">Undo the rest",
                                       "Undone · Engine DJ · 2 MB|"])
        self.assertIn("No syncs yet.", out["none"])
        self.assertEqual(out["no"], [["Undo this sync?"], 0])  # (asked first; no, nothing sent)
        n, posts, rested, toasts, offs, ends, ask = out["go"]
        self.assertEqual(n, 3)  # (the double tap asked once)
        undo = ["/m/api/safe", {"op": "undo", "id": "a", "redo": False}]
        redo = ["/m/api/safe", {"op": "undo", "id": "b", "redo": True}]
        self.assertEqual(posts, [undo, redo, undo, redo, redo])  # (the double tap sent one)
        self.assertEqual(rested, [True])  # (Undo the rest gets its button, to hold it off the same way)
        self.assertEqual(toasts, ["Putting your libraries back.", "Taking the Undo back.", "Putting your libraries back.",
                                  "Sent to your Mac.", "That needs your Mac: open The Crate on it."])
        self.assertEqual(offs, [True] * 5)  # (off while each was on its way)
        self.assertEqual(ends, [False] * 6)  # (and on again once the reply came, an error too)
        self.assertEqual(ask, 9)  # (its answer, from the Mac, is this phone's to show)
        for s in ('<dialog id="histM"', 'id="histOpen"', "$('#histOpen').hidden = !(F.rows || []).length",
                  "$('#histList').innerHTML = histRows(F)"):
            self.assertIn(s, m)

    @unittest.skipUnless(NODE, "needs node")
    def test_sync_history_away_from_home(self):
        """Away from home the cloud's copy (cloud/src/safe.js): shown while the cloud has it (none from a cloud from
        before it), asked at most every 5 minutes unless its sheet is open or an Undo waits or runs; an Undo
        waiting for the Mac says so; the Mac's reason it couldn't, once, to the phone that pressed it; the end
        toasted once even when it was never seen running."""
        m = text(os.path.join(HERE, "m.html"))
        code = m[m.index("const esc = "):m.index("\n", m.index("const esc = "))] + "\n" \
            + m[m.index("let safeAt = null"):m.index("// Sync history (the Mac's)")] + r"""
const el = {}, $ = s => el[s] || (el[s] = {}), toasts = [], gets = [], toast = t => toasts.push(t);
const histRows = F => (F.rows || []).length + (safeBusy(F) ? ' off' : ' on');
let HOME = 'the cloud', isOn = true, reply;
const api = async u => { gets.push(u); if (reply instanceof Error) throw reply; return reply; };
const look = () => [el['#histOpen'].hidden, el['#safe'].innerHTML.replace(/<[^>]+>/g, ''), el['#histSay'] && (el['#histSay'].innerHTML || '').replace(/<[^>]+>/g, ''), el['#histList'] && el['#histList'].innerHTML];
const out = {}, H = { rows: [{ id: 'a', at: 1 }], rest: null, later: [], relay: true, ago: 60, wait: null };
(async () => {
  reply = Object.assign(new Error('not found'), { status: 404 });
  await safeNote(); await safeNote(); out.old = [el['#histOpen'].hidden, gets.length];
  safeNote.at = 0; reply = H; await safeNote(); out.up = look();
  await safeNote(); out.quiet = gets.length; $('#histM').open = true; await safeNote(); out.open = gets.length; $('#histM').open = false;
  safeAsk = 7; reply = { ...H, wait: { n: 7, op: 'undo', id: 'a', at: 100 } }; await safeNote(reply); out.wait = look();
  reply = { ...H, took: { n: 7, error: 'Close rekordbox first' }, undo: { at: 50, said: '' } };
  await safeNote(); await safeNote(reply); out.took = [toasts.slice(), gets.length];
  safeAsk = 8; await safeNote({ ...H, wait: { n: 8, op: 'undo', id: 'a', at: 200 } });
  reply = { ...H, took: { n: 8 }, undo: { at: 260, running: false, said: '' } }; await safeNote(); out.done = toasts.slice();
  HOME = 'the Mac'; reply = { ...H, relay: undefined }; const g = gets.length; await safeNote(); await safeNote(); out.home = gets.length - g;
  isOn = false; await safeNote(); out.off = el['#histOpen'].hidden;
  console.log(JSON.stringify(out));
})();
"""
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(out["old"], [True, 1])  # (a cloud from before it: no icon, and not asked again at once)
        self.assertEqual(out["up"], [False, "", "", "1 on"])
        self.assertEqual(out["quiet"], 2)  # (not asked again within 5 minutes)
        self.assertEqual(out["open"], 3)  # (its sheet open: asked)
        self.assertEqual(out["wait"], [False, "Waiting for your Mac…Cancel", "Waiting for your Mac… Cancel", "1 off"])
        self.assertEqual(out["took"], [["Close rekordbox first"], 4])  # (once; asked while one waited)
        self.assertEqual(out["done"], ["Close rekordbox first", "Sync undone."])  # (its end, though never seen running)
        self.assertEqual(out["home"], 2)  # (at home: the Mac's own, every time)
        self.assertTrue(out["off"])

    @unittest.skipUnless(NODE, "needs node")
    def test_waiting_with_cancel_and_a_lost_reply(self):
        """Away from home, the Undo waiting for the Mac: Cancel on the phone (on its line and in the sheet) till the
        Mac takes it ("Your Mac is on it"); a reply lost on the way is read again, and an ask the cloud kept is shown
        as kept ("Sent to your Mac"), never "needs your Mac"; Undo the rest names the sync it was pressed on."""
        m = text(os.path.join(HERE, "m.html"))
        cut = lambda a, b: m[m.index(a):m.index(b, m.index(a))]
        code = m[m.index("const esc = "):m.index("\n", m.index("const esc = "))] + "\n" \
            + cut("let safeAt = null", "// Sync history (the Mac's)") + cut("async function safePost(", "async function histGo(") \
            + cut("async function safeRest(", "$('#safeGo')") + r"""
const el = {}, $ = s => el[s] || (el[s] = {}), toasts = [], posts = [], toast = t => toasts.push(t);
const histRows = F => safeBusy(F) ? 'off' : 'on', many = n => String(n), confirm = () => true;
let HOME = 'the cloud', isOn = true, got, sent;
const api = async (u, b) => { if (b) { posts.push(b); if (sent instanceof Error) throw sent; return sent; }
  if (got instanceof Error) throw got; return got; };
const lost = new Error('Failed to fetch'), H = { rows: [{ id: 'a', at: 1 }], rest: null, later: [], relay: true, ago: 60, wait: null };
const W = { n: 9, op: 'undo', id: 'a', redo: false, at: 100, taken: false }, btn = () => ({ dataset: {} });
const look = () => [el['#safe'].innerHTML.replace(/<[^>]+>/g, ''), (el['#safe'].innerHTML.match(/data-safe="\w+"/g) || []).join(),
  (el['#histSay'].innerHTML || '').replace(/<[^>]+>/g, '')];
const out = {};
(async () => {
  sent = lost; got = { ...H, wait: W };  // the reply lost, the ask kept
  out.kept = [!!await safePost(btn(), { op: 'undo', id: 'a', redo: false }), safeAsk, toasts.splice(0), look()];
  got = { ...H, wait: { ...W, taken: true } }; safeNote.at = 0; await safeNote(); out.taken = look();
  safeAsk = null; got = H; out.none = [!!await safePost(btn(), { op: 'undo', id: 'b', redo: false }), toasts.splice(0)];
  got = lost; out.down = [!!await safePost(btn(), { op: 'undo', id: 'b', redo: false }), toasts.splice(0)];
  sent = { ...H, wait: W }; await safePost(btn(), { op: 'undo', id: 'a', redo: false });  // (the reply came)
  sent = { ...H, wait: null }; await safeCancel(btn()); out.cancel = [posts.pop(), safeAsk, toasts.splice(0), look()];
  await safeNote({ ...H, wait: W }); safeAsk = 9;
  sent = lost; got = { ...H, wait: null }; await safeCancel(btn()); out.cancelLost = [safeAsk, toasts.splice(0)];
  await safeNote({ ...H, wait: W });
  got = { ...H, wait: W }; await safeCancel(btn()); out.cancelNot = [toasts.splice(0), look()[1]];
  sent = { ...H, rest: 'a' }; safeAt = { ...H, rest: 'a' }; await safeRest(btn()); out.rest = posts.pop();
  console.log(JSON.stringify(out));
})();
"""
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(out["kept"], [True, 9, [], ["Waiting for your Mac…Cancel", 'data-safe="cancel"', "Waiting for your Mac… Cancel"]])
        self.assertEqual(out["taken"], ["Your Mac is on it…", "", "Your Mac is on it…"])  # (too late for Cancel)
        self.assertEqual(out["none"], [False, ["That needs your Mac: try again at home."]])  # (not kept: said)
        self.assertEqual(out["down"], [False, ["That needs your Mac: try again at home."]])
        self.assertEqual(out["cancel"], [{"op": "cancel", "n": 9}, None, ["Cancelled."], ["", "", ""]])
        self.assertEqual(out["cancelLost"], [None, ["Cancelled."]])  # (the reply lost, the ask gone: it was)
        self.assertEqual(out["cancelNot"], [["That didn't go through: try again."], 'data-safe="cancel"'])
        self.assertEqual(out["rest"], {"op": "rest", "id": "a"})

    def test_sync_history_sizes_in_rem(self):
        """The phone's Sync history scales with the text size, as the rest of the page does."""
        css = [l for l in text(os.path.join(HERE, "m.html")).splitlines() if re.search(r"#hist(List|Say|Open)\b[^{]*\{", l)]
        self.assertTrue(css)
        for l in css:
            self.assertNotRegex(re.sub(r"1px solid", "", l), r"\d+px", l)


class OneAtATime(unittest.TestCase):
    """A double tap, or the Mac page, the phone and the cloud pressing at once: one Undo starts; the other is
    told one is already running and never rewrites the running one's line."""

    def setUp(self):
        import app
        self.app = app
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        safesync._save(os.path.join(self.d, safesync.HISTORY), [{"id": "s1", "at": 1, "parts": []},
                                                                 {"id": "s2", "at": 2, "parts": []}])
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.dict(app._safe, {"undo": None}),
                  mock.patch.object(app, "_cloud_now", __import__("threading").Event())):
            p.start()
            self.addCleanup(p.stop)

    def test_two_presses_at_once_start_one(self):
        import threading
        app, said, gone, started = self.app, [], threading.Event(), threading.Event()

        def slow():  # (the check takes a moment: the second press lands inside it)
            time.sleep(0.2)
            return []

        def run(*a, **kw):
            started.set()
            gone.wait(10)
            return mock.Mock(returncode=0, stderr="")
        got, go = [], threading.Barrier(2)

        def press(sid):
            go.wait()
            got.append(app.safe_undo({"id": sid}))
        with mock.patch.object(safesync, "apps_open", slow), mock.patch.object(app.subprocess, "run", run), \
                mock.patch.object(safesync, "undo_said", lambda *a, **kw: said.append(kw.get("running"))):
            ts = [threading.Thread(target=press, args=(s,)) for s in ("s1", "s2")]
            for t in ts:
                t.start()
            for t in ts:
                t.join(5)
            self.assertTrue(started.wait(5))
            self.assertCountEqual(got, [None, app.SAFE_BUSY])
            self.assertEqual(app.safe_op({"op": "undo", "id": "s2"}), app.SAFE_BUSY)  # (the phone, while it runs)
            self.assertEqual(app.safe_op({"op": "undo", "id": "s1", "redo": True}), app.SAFE_BUSY)
            self.assertEqual(said, [True])  # (the running line written once: never by the second)
            gone.set()
            app._safe["undo"].join(5)
            self.assertTrue(app._cloud_now.is_set())  # (its end to the cloud now, for the phone away from home)
            self.assertIsNone(app.safe_undo({"id": "s2"}))  # (done: the next one starts)
            app._safe["undo"].join(5)

    def test_anything_else_meanwhile_waits_its_turn(self):
        import threading
        app, held, free = self.app, threading.Event(), threading.Event()

        def hold():
            with app._safe_lock:
                held.set()
                free.wait(10)
        t = threading.Thread(target=hold)
        t.start()
        self.assertTrue(held.wait(5))
        try:
            with mock.patch.object(safesync, "undo_said") as said:
                self.assertEqual(app.safe_undo({"id": "s1"}), app.SAFE_BUSY)
                self.assertEqual(app.safe_op({"op": "rest"}), app.SAFE_BUSY)
                self.assertEqual(app.safe_op({"op": "go"}), "Already on it")
            said.assert_not_called()
        finally:
            free.set()
            t.join(5)


class MacPageWait(unittest.TestCase):
    """app.py: the Undo from the phone waiting in the cloud, on the Mac page (safe_state peek) with Cancel: looked
    up in the background at most every SAFE_PEEK_EVERY, gone once taken here or cancelled."""

    def setUp(self):
        import app
        self.app = app
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for p in (mock.patch.object(app, "DIR", self.d),
                  mock.patch.dict(app._safe_peek, {"at": 0.0, "wait": None, "t": None, "gen": 0})):
            p.start()
            self.addCleanup(p.stop)
        self.w = {"n": 4, "op": "undo", "id": "s1", "redo": False}

    def look(self):
        w = self.app.safe_wait()
        t = self.app._safe_peek["t"]
        if t:
            t.join(5)
        return w

    def test_shown_once_seen_and_hidden_once_taken(self):
        app, peeks = self.app, []
        with mock.patch.object(app.cloud, "safe_peek", lambda d: peeks.append(d) or self.w):
            self.assertIsNone(self.look())  # (the cloud off: never asked)
            self.assertEqual(peeks, [])
            with app.cloud.change(self.d) as c:
                c["on"] = True
            with mock.patch.object(app.cloud, "token", lambda d: "t"):
                self.look()  # (asked in the background: shown once back)
                self.assertEqual(self.look(), self.w)
                self.assertEqual(len(peeks), 1)  # (not again within the minute)
                self.assertIn("wait", app.safe_state(dj.options(self.d), True))
                self.assertNotIn("wait", app.safe_state(dj.options(self.d)))  # (the cloud's own report: never)
                with app.cloud.change(self.d) as c:
                    c["safeTook"] = {"n": 4}
                self.assertIsNone(self.look())  # (taken here: gone at once)

    def test_cancel_from_the_mac_page(self):
        app, said = self.app, []
        with mock.patch.object(app.cloud, "safe_cancel", lambda d, n: said.append(n) or self.err):
            for bad in ({}, {"n": "4"}, {"n": True}, {"n": 4.5}):
                self.assertEqual(app.safe_cancel(bad), "bad request")
            self.err = "Your Mac has started it already."
            app._safe_peek["wait"] = self.w
            self.assertEqual(app.safe_op({"op": "cancel", "n": 4}), self.err)  # (the phone at home, the same)
            self.assertEqual(app._safe_peek["wait"], self.w)
            self.err = None
            with mock.patch.object(app, "_safe_lock", mock.Mock(acquire=lambda **k: False)):  # (an Undo running: no wait)
                self.assertIsNone(app.safe_op({"op": "cancel", "n": 4}))
            self.assertEqual((app._safe_peek["wait"], app._safe_peek["gen"], said), (None, 1, [4, 4]))

    def test_a_look_begun_before_a_cancel_never_shows_it_again(self):
        app, go = self.app, __import__("threading").Event()

        def slow(d):
            go.wait(5)
            return self.w
        with app.cloud.change(self.d) as c:
            c["on"] = True
        with mock.patch.object(app.cloud, "safe_peek", slow), mock.patch.object(app.cloud, "token", lambda d: "t"), \
                mock.patch.object(app.cloud, "safe_cancel", lambda d, n: None):
            app.safe_wait()
            self.assertIsNone(app.safe_cancel({"n": 4}))
            go.set()
            app._safe_peek["t"].join(5)
            self.assertIsNone(app.safe_wait())


class CloudRelay(unittest.TestCase):
    """cloud.py's _safe: an Undo pressed on the phone away from home, kept in the cloud, done here once (never
    twice, even when the report after it was lost), never one meant for another Mac; this Mac's Sync history
    told, only the phone's part of it, only when it changed (or every SAFE_EVERY)."""

    def setUp(self):
        import cloud
        self.cloud = cloud
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.ops, self.sent, self.fail = [], [], None
        self.err, self.claims, self.claim = None, [], {"ok": True}
        self.st = {"rows": [{"id": "s1", "at": 1.5, "libs": ["rekordbox"], "sticks": [], "size": 10, "undone": False,
                             "redo": False, "rest": False, "parts": ["x"]}], "rest": None, "later": [],
                   "undo": {"at": 1, "running": False, "said": "", "redo": False, "kept": 0, "left": []},
                   "held": [{"rel": "a.aiff"}], "plan": {"n": 1}, "paused": False}

    def op(self, b):
        self.ops.append(b)
        return self.err

    def api(self, dir, method, path, body=None, **kw):
        if path == "/api/mac/safe/claim":
            self.claims.append(body)
            if isinstance(self.claim, Exception):
                raise self.claim
            return self.claim
        if self.fail:
            raise self.fail
        self.sent.append((method, path, body))
        return {"ok": True}

    def run_(self, got):
        with mock.patch.object(self.cloud, "api", self.api):
            self.cloud._safe(self.d, got, (self.op, lambda: self.st))

    def test_an_ask_is_done_once_and_answered(self):
        me = self.cloud._mac_tag(self.d)
        self.run_({"n": 5, "op": "undo", "id": "s1", "redo": True, "mac": me, "age": 30})
        self.assertEqual(self.ops, [{"op": "undo", "id": "s1", "redo": True}])
        self.assertEqual(self.claims, [{"n": 5, "mac": me}])  # (taken first: a Cancel from now on is refused)
        (method, path, body), = self.sent
        self.assertEqual((method, path, body["mac"], body["took"]), ("POST", "/api/mac/safe", me, {"n": 5}))
        self.assertEqual(set(body["state"]), {"rows", "rest", "later", "undo"})  # (only what the phone shows)
        self.assertNotIn("parts", body["state"]["rows"][0])
        self.run_({"n": 5, "op": "undo", "id": "s1", "redo": True, "mac": me, "age": 40})  # (the same ask again: not twice)
        self.assertEqual(len(self.ops), 1)
        self.assertEqual(len(self.claims), 1)
        self.assertEqual(len(self.sent), 1)  # (and nothing changed: nothing told)
        self.err = "Close rekordbox first"
        self.run_({"n": 6, "op": "rest", "id": "s1", "at": time.time() - 5})  # (a cloud's ask without its age: from when)
        self.assertEqual(self.ops[-1], {"op": "rest", "id": "s1", "redo": False})
        self.assertEqual(self.sent[-1][2]["took"], {"n": 6, "error": "Close rekordbox first"})

    def test_a_lost_report_never_runs_it_twice(self):
        self.fail = self.cloud.CloudError(500, "down")
        with self.assertRaises(self.cloud.CloudError):
            self.run_({"n": 9, "op": "undo", "id": "s1", "age": 1})
        self.fail = None
        self.run_({"n": 9, "op": "undo", "id": "s1", "age": 70})  # (the cloud still has it: told again, never done again)
        self.assertEqual(len(self.ops), 1)
        self.assertEqual(self.sent[-1][2]["took"], {"n": 9})

    def test_another_macs_or_a_bad_ask_is_left(self):
        for got in ({"n": 1, "op": "undo", "id": "s1", "mac": "another-mac"}, {"n": 2, "op": "go"},
                    {"n": "3", "op": "undo", "id": "s1"}, "x", None):
            self.run_(got)
        self.assertEqual(self.ops, [])
        self.assertNotIn("took", self.sent[0][2])

    def test_too_late_is_turned_down_never_run(self):
        """An Undo pressed away from home, before the Mac slept, never runs days later: older than SAFE_LATE (the
        cloud's own count, else from when it was pressed), the phone is told Too late, and it isn't taken."""
        for n, got in ((1, {"age": self.cloud.SAFE_LATE + 1}), (2, {"at": time.time() - self.cloud.SAFE_LATE - 5}), (3, {})):
            self.run_({"n": n, "op": "undo", "id": "s1", **got})
            self.assertEqual(self.sent[-1][2]["took"], {"n": n, "error": "Too late: press it again"})
        self.assertEqual((self.ops, self.claims), ([], []))
        self.run_({"n": 3, "op": "undo", "id": "s1"})  # (said once)
        self.assertEqual(len(self.sent), 3)

    def test_cancelled_meanwhile_is_never_run(self):
        """Cancel on the phone or the Mac page between the cloud's answer and the run: the claim is refused, it isn't
        run, and nothing is said for it (the cloud dropped it)."""
        self.claim = {"ok": False}
        self.run_({"n": 4, "op": "undo", "id": "s1", "age": 3})
        self.assertEqual((self.ops, len(self.claims)), ([], 1))
        self.assertNotIn("took", self.sent[-1][2])
        self.claim = self.cloud.CloudError(500, "down")
        with self.assertRaises(self.cloud.CloudError):  # (not reached: not run, tried on the next run)
            self.run_({"n": 4, "op": "undo", "id": "s1", "age": 3})
        self.assertEqual(self.ops, [])
        self.claim = self.cloud.CloudError(404, "not found")  # (a cloud from before claim: no Cancel there; run as before)
        self.run_({"n": 4, "op": "undo", "id": "s1", "age": 3})
        self.assertEqual(len(self.ops), 1)
        self.assertEqual(self.sent[-1][2]["took"], {"n": 4})

    def test_one_that_breaks_or_dies_says_so(self):
        """op raising, or the app dying while it runs: the phone is told it stopped (noted before it runs), never a
        silent clear; the error kept in the log here; never run again."""
        def boom(b):
            self.ops.append(b)
            raise RuntimeError("disk full")
        with mock.patch.object(self, "op", boom):
            self.run_({"n": 7, "op": "undo", "id": "s1", "age": 3})
        self.assertEqual(self.sent[-1][2]["took"], {"n": 7, "error": "That stopped: press it again"})
        with open(os.path.join(self.d, "cloud.log")) as f:
            self.assertIn("Undo from the phone: RuntimeError: disk full", f.read())
        seen = []

        def dies(b):  # (the app quits mid-run: what was noted before it ran)
            seen.append(self.cloud.load(self.d).get("safeTook"))
            raise KeyboardInterrupt
        with mock.patch.object(self, "op", dies), self.assertRaises(KeyboardInterrupt):
            self.run_({"n": 8, "op": "undo", "id": "s1", "age": 3})
        self.assertEqual(seen, [{"n": 8, "error": "That stopped: press it again"}])
        self.run_({"n": 8, "op": "undo", "id": "s1", "age": 90})  # (the next start: told, never run again)
        self.assertEqual(self.sent[-1][2]["took"], {"n": 8, "error": "That stopped: press it again"})
        self.assertEqual(len(self.ops), 1)

    def test_no_file_paths_reach_the_cloud(self):
        """An Undo's words (dj.py's last error line) never carry where files are on this Mac."""
        np = self.cloud._no_paths
        self.assertEqual(np("Couldn't write '/Users/me/Music/My Song.mp3': locked"), "Couldn't write 'My Song.mp3': locked")
        self.assertEqual(np("/Volumes/LEXAR/PIONEER/rekordbox/exportLibrary.db: locked"), "exportLibrary.db: locked")
        self.assertEqual(np('open "~/Music/a b.aiff" failed'), 'open "a b.aiff" failed')
        self.assertEqual(np("see ~/Music/x/a.aiff now"), "see a.aiff now")
        for keep in ("https://thecrate.app/a/b", "1/2 done", "Undo stopped partway, at Serato on LEXAR", "", "and/or"):
            self.assertEqual(np(keep), keep)
        self.st["undo"] = {**self.st["undo"], "said": "Undo stopped: /Users/me/Music/rb/master.db: locked",
                           "left": ["1 song stays off LEXAR (/Users/me/Music/gone.mp3)"]}
        self.run_(None)
        u = self.sent[-1][2]["state"]["undo"]
        self.assertEqual((u["said"], u["left"]), ("Undo stopped: master.db: locked", ["1 song stays off LEXAR (gone.mp3)"]))
        self.assertNotIn("/Users", json.dumps(self.sent))

    def test_the_mac_page_sees_the_one_waiting_and_cancels_it(self):
        """safe_peek: the ask waiting for this Mac, for the Mac page with Cancel: never another Mac's, one taken
        already, one too late, or one done here; safe_cancel: None, or why not."""
        me, w = self.cloud._mac_tag(self.d), {"n": 3, "op": "undo", "id": "s1", "redo": True, "at": 1, "taken": False, "age": 20}
        got = []

        def api(dir, method, path, body=None, **kw):
            got.append((method, path, body))
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply
        with mock.patch.object(self.cloud, "api", api):
            for wait, want in ((w, {"n": 3, "op": "undo", "id": "s1", "redo": True}), ({**w, "mac": me}, "same"),
                               ({**w, "mac": "another-mac"}, None), ({**w, "taken": True}, None),
                               ({**w, "age": self.cloud.SAFE_LATE + 1}, None), (None, None), ("x", None)):
                self.reply = {"wait": wait}
                self.assertEqual(self.cloud.safe_peek(self.d), {"n": 3, "op": "undo", "id": "s1", "redo": True}
                                 if want == "same" else want, wait)
            self.reply = {"wait": w}
            with self.cloud.change(self.d) as c:
                c["safeTook"] = {"n": 3}
            self.assertIsNone(self.cloud.safe_peek(self.d))  # (done here already)
            self.reply = {"ok": True}
            self.assertIsNone(self.cloud.safe_cancel(self.d, 3))
            self.assertEqual(got[-1], ("POST", "/api/mac/safe/cancel", {"n": 3}))
            self.reply = self.cloud.CloudError(409, "Your Mac has started it already.")
            self.assertEqual(self.cloud.safe_cancel(self.d, 3), "Your Mac has started it already.")
            self.reply = self.cloud.CloudError(500, "down")
            with self.assertRaises(self.cloud.CloudError):
                self.cloud.safe_peek(self.d)

    def test_told_only_when_changed_or_now_and_then(self):
        self.run_(None)
        self.run_(None)
        self.assertEqual(len(self.sent), 1)
        self.st["undo"] = {**self.st["undo"], "running": True}
        self.run_(None)
        self.assertEqual(len(self.sent), 2)
        with mock.patch.object(self.cloud.time, "time", return_value=time.time() + self.cloud.SAFE_EVERY + 1):
            self.run_(None)
        self.assertEqual(len(self.sent), 3)  # (unchanged, but the cloud hears from this Mac: never "needs your Mac")

    def test_an_old_cloud_is_fine_and_signed_out_is_said(self):
        self.fail = self.cloud.CloudError(404, "not found")
        self.run_(None)  # (a cloud from before this: quiet)
        self.fail = self.cloud.CloudError(401, "signed out")
        with self.assertRaises(self.cloud.CloudError):
            self.run_(None)
        with mock.patch.object(self.cloud, "api", self.api):
            self.cloud._safe(self.d, {"n": 1, "op": "rest"}, None)  # (no safe given: nothing at all)
        self.assertEqual(self.ops, [])


if __name__ == "__main__":
    unittest.main()
