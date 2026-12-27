"""The health check (health.py), on scratch folders only: the real music folder, USB, Trash and rekordbox are never
touched. Run in the analyser's Python (it plays songs through with ffmpeg when the Mac has it, else afinfo)."""
import contextlib, json, os, re, shutil, struct, subprocess, sys, tempfile, time, unittest, wave
from unittest import mock

import cues, health, usbcopy


def song(path, secs=1, tone=0):
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", (i * (37 + tone)) % 20000 - 10000) for i in range(8000 * secs)))


def noise(path, secs=10, seed=1):
    """A song whose sound can be lined up (swap.offset): noise, the same for the same seed."""
    import random
    r = random.Random(seed)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(bytes(r.getrandbits(8) for _ in range(2 * 22050 * secs)))


def junk(path):
    with open(path, "wb") as f:
        f.write(b"\xff\xfb" + os.urandom(1500))


class Health(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.dir, self.src, self.vol = (os.path.join(self.t, x) for x in ("app", "music", "Volumes"))
        self.usb = os.path.join(self.vol, "Stick")
        self.crate = os.path.join(self.usb, "SoundCloud Sync")
        for d in (self.dir, self.src, self.crate):
            os.makedirs(d)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Stick")
        self.trashed = []
        p = [mock.patch("usb_ask.ready", lambda d, u: True),
             mock.patch("aiff.trash", self.trash),
             mock.patch.object(health, "MASTER", os.path.join(self.t, "no-master.db")),
             mock.patch.object(health, "soundcloud_again", lambda d, link, into: "")]  # (never the network)
        p.append(mock.patch("soulseek.trash", lambda d, path, word="": self.trash(d, path, word)))  # (nor the Trash)
        p.append(mock.patch("usb_tidy.checked", lambda d, src: [  # (the safety check passed every Mac file here)
            os.path.relpath(os.path.join(r, f), src) for r, _, fs in os.walk(src) for f in fs]))
        p.append(mock.patch("usb_tidy.approvals", lambda d, src: {  # (each as it is now: safety-ok.tsv's size and time)
            os.path.relpath(os.path.join(r, f), src): usbcopy.stat(os.path.join(r, f))
            for r, _, fs in os.walk(src) for f in fs}))
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def trash(self, dir, path, why):
        to = os.path.join(self.t, "Trash", os.path.basename(path))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(path, to)
        self.trashed.append(path)
        return to

    def go(self, **kw):
        kw.setdefault("rb_open", False)
        return health.run(self.dir, self.src, self.vol, master_db=os.path.join(self.t, "no-master.db"), workers=2, **kw)

    def test_a_good_song_plays_and_junk_does_not(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.src, "b.mp3"))
        self.assertEqual(health.decode(os.path.join(self.src, "a.wav")), "")
        self.assertTrue(health.decode(os.path.join(self.src, "b.mp3")))

    def test_everything_whole_is_counted_and_nothing_listed(self):
        song(os.path.join(self.src, "a.wav"))
        shutil.copy2(os.path.join(self.src, "a.wav"), self.crate)
        out = self.go()
        self.assertEqual(out["counts"], {"checked": 2, "broken": 0, "fixed": 0, "fixable": 0})
        self.assertEqual(out["items"], [])
        with open(os.path.join(self.dir, "health.json")) as f:
            self.assertEqual(json.load(f)["counts"]["checked"], 2)

    def test_a_usb_copy_that_wont_play_gets_the_macs_good_copy_and_goes_to_the_usbs_trash(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        usbcopy.put(self.dir, self.crate, os.path.join(self.crate, "a.wav"), "a.wav")  # (The Crate's own copy)
        out = self.go(read_only=True)
        self.assertEqual(out["counts"]["fixable"], 1)
        self.assertEqual(out["counts"]["fixed"], 0)
        with open(os.path.join(self.src, "a.wav"), "rb") as f:
            good = f.read()
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 1)
        with open(os.path.join(self.crate, "a.wav"), "rb") as f:
            self.assertEqual(f.read(), good)
        self.assertEqual(os.listdir(os.path.join(self.usb, ".Trashes", str(os.getuid()))), ["a.wav"])

    def test_a_mac_song_that_wont_play_gets_the_usbs_good_copy_the_bad_one_to_the_trash(self):
        song(os.path.join(self.crate, "a.wav"))
        junk(os.path.join(self.src, "a.wav"))
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 1)
        self.assertEqual(self.trashed, [os.path.join(self.src, "a.wav")])
        self.assertEqual(health.decode(os.path.join(self.src, "a.wav")), "")

    def test_nothing_is_changed_while_rekordbox_is_open(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        out = self.go(rb_open=True)
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertEqual(out["readOnly"], "rekordbox is open")
        self.assertTrue(health.decode(os.path.join(self.crate, "a.wav")))

    def test_a_song_with_no_good_copy_here_gets_one_looked_for(self):
        junk(os.path.join(self.src, "b.mp3"))
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:  # (one The Crate fetched: test_swap has his own)
            f.write(f"https://soundcloud.com/b/b\tb\t{os.path.join(self.src, 'b.mp3')}\n")
        with mock.patch("soulseek.lengths", lambda d: {"https://soundcloud.com/b/b": 200.0}):
            out = self.go()
        self.assertEqual(out["counts"]["broken"], 1)
        self.assertEqual(out["items"][0]["fix"], "fixable")  # (swap.py: Soulseek, the same length; test_swap.py)
        self.assertIn("good copy", out["items"][0]["what"])
        self.assertTrue(os.path.exists(os.path.join(self.src, "b.mp3")))  # kept to play until it's in

    def damaged(self, rel="Artist - Song.wav", seed=1):
        """A song The Crate fetched that doesn't play through (its decode says so), its true length known."""
        mac = os.path.join(self.src, rel)
        noise(mac, seed=seed)
        with open(os.path.join(self.dir, "soulseek.tsv"), "w") as f:
            f.write(f"https://soundcloud.com/a/song\tArtist - Song\t{mac}\n")
        real = health.decode
        p = [mock.patch.object(health, "decode", lambda q, tool=None: "Header missing" if q == mac else real(q, tool)),
             mock.patch("soulseek.lengths", lambda d: {"https://soundcloud.com/a/song": 10.0})]
        for x in p:
            x.start()
            self.addCleanup(x.stop)
        return mac

    def swap_in(self):
        import dj
        with mock.patch.object(dj, "log", lambda d, m: None):
            dj.better(self.dir, self.src)

    def test_a_damaged_song_takes_the_same_recording_found_on_the_usb_and_is_swapped_in(self):
        mac = self.damaged()
        his = os.path.join(self.usb, "Contents", "Artist", "UnknownAlbum", "07 - Artist - Song.wav")
        noise(his)  # (his own rekordbox export of the same recording: read, never moved)
        noise(os.path.join(self.usb, "Contents", "Artist", "UnknownAlbum", "08 - Artist - Song Two.wav"), seed=5)
        out = self.go()
        item = [i for i in out["items"] if i["where"] == mac][0]
        self.assertEqual((item["fix"], item.get("act")), ("fixable", "wait"))
        good = os.path.join(self.src, "Artist - Song (good copy).wav")
        self.assertTrue(os.path.isfile(good))
        self.assertTrue(os.path.isfile(his))
        self.swap_in()
        self.assertEqual(self.trashed, [mac])  # the damaged one to the Trash, the good copy in its place
        self.assertTrue(os.path.isfile(good))
        import friend
        self.assertEqual(friend.wanted(self.dir), [])

    def test_the_copy_the_twins_check_trashed_comes_back_for_a_damaged_song(self):
        import twins
        mac = self.damaged()
        gone = os.path.join(self.t, "Trash", "Artist - Song - Spotify (same song as another file).wav")
        noise(gone)
        rec = twins.load(self.dir)
        rec["merged"].append({"keep": "Artist - Song.wav", "gone": "Spotify Liked Songs/Artist - Song.wav",
                              "link": "", "trash": gone, "size": os.path.getsize(gone), "at": 1})
        twins.save(self.dir, rec)
        self.go()
        good = os.path.join(self.src, "Artist - Song (good copy).wav")
        with open(good, "rb") as f, open(gone, "rb") as g:
            self.assertEqual(f.read(), g.read())

    def test_another_recording_with_the_same_name_is_never_taken(self):
        mac = self.damaged()
        noise(os.path.join(self.usb, "Contents", "Artist", "07 - Artist - Song.wav"), seed=9)  # (another master)
        self.go()
        self.assertFalse(os.path.exists(os.path.join(self.src, "Artist - Song (good copy).wav")))
        import friend
        self.assertEqual([w[6] for w in friend.wanted(self.dir)], ["Artist - Song.wav"])  # looked for elsewhere
        self.assertTrue(os.path.isfile(mac))

    def test_soundclouds_original_is_fetched_again_once_a_week(self):
        self.damaged()
        calls = []

        def again(d, link, into):
            calls.append(link)
            os.makedirs(into, exist_ok=True)
            noise(os.path.join(into, "123.wav"))
            return os.path.join(into, "123.wav")
        with mock.patch.object(health, "soundcloud_again", again):
            self.go()
        self.assertEqual(calls, ["https://soundcloud.com/a/song"])
        self.assertTrue(os.path.isfile(os.path.join(self.src, "Artist - Song (good copy).wav")))
        self.assertEqual(os.listdir(os.path.join(self.dir, ".good-copies")), [])  # (its download: to the Trash)
        with mock.patch.object(health, "soundcloud_again", again):
            self.go()
        self.assertEqual(len(calls), 1)  # (a good copy is coming: not asked again)

    def pressed(self, back=False):
        """The one Merge (or its Undo), confirmed as the page shows it."""
        import usb_twins
        with mock.patch.object(usb_twins, "may", lambda *a: True), mock.patch("usb_dedupe.open_now", lambda: ""):
            return usb_twins.undo(self.dir, self.usb)["n"] if back else \
                usb_twins.merge(self.dir, self.usb, usb_twins.view(self.dir, self.usb))["n"]

    def on_it(self):
        """Every file on the USB, whole."""
        out = {}
        for r, _, fs in os.walk(self.usb):
            for f in fs:
                with open(os.path.join(r, f), "rb") as h:
                    out[os.path.join(r, f)] = h.read()
        return out

    def test_a_second_copy_no_deck_lists_is_only_counted_and_goes_with_his_press(self):
        song(os.path.join(self.src, "a.wav"))
        shutil.copy2(os.path.join(self.src, "a.wav"), self.crate)
        os.makedirs(os.path.join(self.crate, "EDM"))
        shutil.copy2(os.path.join(self.src, "a.wav"), os.path.join(self.crate, "EDM", "a.wav"))
        for at in ("a.wav", "EDM/a.wav"):
            usbcopy.put(self.dir, self.crate, os.path.join(self.crate, at), "a.wav")
        before = self.on_it()
        for kw in ({"read_only": True}, {}, {}):
            out = self.go(**kw)
            self.assertEqual((out["counts"]["fixed"], out["counts"]["fixable"]), (0, 0))
            self.assertEqual(self.on_it(), before)
        self.assertEqual([(i["act"], i["what"]) for i in out["items"]], [("twins", "1 song on it twice")])
        self.assertEqual(self.pressed(), 1)
        self.assertEqual(sum(f.endswith(".wav") for _, _, fs in os.walk(self.crate) for f in fs), 1)
        self.assertEqual(self.pressed(back=True), 1)
        self.assertEqual({p: b for p, b in self.on_it().items() if ".Trashes" not in p}, before)

    def exported_twice(self):
        """A made-up user's rekordbox export: the same song twice in /Contents, each copy in its own playlist."""
        import rekordbox_usb
        from sqlalchemy import text
        os.makedirs(os.path.join(self.usb, "Contents", "X"))
        song(os.path.join(self.usb, "Contents", "X", "1405 - a.wav"))
        shutil.copy2(os.path.join(self.usb, "Contents", "X", "1405 - a.wav"),
                     os.path.join(self.usb, "Contents", "X", "1665 - a.wav"))
        lib = os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db")
        rekordbox_usb.fresh(lib, "Stick", 1)
        db = rekordbox_usb.opened(lib)
        try:
            for c, n in ((1, "1405"), (2, "1665")):
                db.session.execute(text("INSERT INTO content (content_id, title, path) VALUES (:c, 'a', :p)"),
                                   {"c": c, "p": f"/Contents/X/{n} - a.wav"})
                db.session.execute(text("INSERT INTO playlist_content VALUES (:c, :c, 1)"), {"c": c})
            db.session.commit()
        finally:
            db.close()
        p = mock.patch("usb_dedupe.open_now", lambda: "")  # (this Mac's own rekordbox never counts in a test)
        p.start()
        self.addCleanup(p.stop)
        return lib

    def twice(self, **kw):
        return [i for i in self.go(**kw)["items"] if i["part"] == "Songs twice on the USB"]

    def test_his_exported_song_twice_waits_for_his_press_whatever_runs(self):
        lib = self.exported_twice()
        x, before = os.path.join(self.usb, "Contents", "X"), self.on_it()
        for kw in ({"rb_open": True}, {}, {}):  # (rekordbox open, then closed, then the next run)
            twice = self.twice(**kw)
            self.assertEqual([(i["fix"], i["act"], i["what"]) for i in twice], [("yours", "twins", "1 song on it twice")])
            self.assertEqual(self.on_it(), before)
        self.assertEqual(self.pressed(), 1)
        self.assertEqual(os.listdir(x), ["1405 - a.wav"])
        self.assertEqual(health.onelibrary(lib, self.usb)[1], [(os.path.join(x, "1405 - a.wav"), "")])
        self.assertEqual(self.twice(), [])
        self.assertEqual(self.pressed(back=True), 1)
        self.assertEqual(sorted(os.listdir(x)), ["1405 - a.wav", "1665 - a.wav"])
        self.assertEqual(sorted(health.onelibrary(lib, self.usb)[1]),
                         [(os.path.join(x, f"{n} - a.wav"), "") for n in ("1405", "1665")])
        self.assertEqual(self.twice(), [])  # (put back with Undo: offered still, never brought up again)

    def test_a_merge_cut_short_is_no_item_and_every_check_keeps_its_undo(self):
        import usb_twins
        self.exported_twice()
        self.twice()
        before = self.on_it()
        shown = usb_twins.view(self.dir, self.usb)
        with mock.patch.object(usb_twins, "may", lambda *a: True), \
                mock.patch("usb_tidy.trash", side_effect=OSError(5, "Input/output error")):
            self.assertIn("stopped partway", usb_twins.merge(self.dir, self.usb, shown)["why"])
        with open(os.path.join(self.dir, "health.json")) as f:
            self.assertEqual([i for i in json.load(f)["items"] if i.get("act") == "twins"], [])
        x = os.path.join(self.usb, "Contents", "X")
        usb_twins.change(self.dir, self.usb, lambda rec: rec.update(kept=[]))
        for moved in (False, True):
            if moved:
                os.rename(os.path.join(x, "1665 - a.wav"), os.path.join(self.dir, "aside.wav"))
            self.assertEqual([i for i in self.twice() if i["act"] == "twins"], [])
            self.assertEqual(len(usb_twins.record(self.dir, self.usb)["undos"]), 1)
        os.rename(os.path.join(self.dir, "aside.wav"), os.path.join(x, "1665 - a.wav"))
        self.assertEqual(self.pressed(back=True), 1)
        self.assertEqual({p: b for p, b in self.on_it().items() if p.endswith(".wav")},
                         {p: b for p, b in before.items() if p.endswith(".wav")})
        self.assertEqual(usb_twins.view(self.dir, self.usb)["n"], 1)

    def tagged(self, path, comment):
        """A comment put into a wav's own tags: the sound stays as it is."""
        with open(path, "rb") as f:
            d = f.read()
        c = comment.encode() + b" " * (len(comment) % 2)
        d = d[:12] + b"LIST" + len(c).to_bytes(4, "little") + c + d[12:]
        with open(path, "wb") as f:
            f.write(d[:4] + (len(d) - 8).to_bytes(4, "little") + d[8:])

    def test_the_same_sound_under_another_comment_is_the_same_song(self):
        lib = self.exported_twice()
        x = os.path.join(self.usb, "Contents", "X")
        self.tagged(os.path.join(x, "1405 - a.wav"), "saved at 1718000000123.")
        self.tagged(os.path.join(x, "1665 - a.wav"), "saved at 1718000999456.")
        self.assertEqual([i["act"] for i in self.twice()], ["twins"])
        self.assertEqual(self.pressed(), 1)
        self.assertEqual(os.listdir(x), ["1405 - a.wav"])
        self.assertEqual(health.onelibrary(lib, self.usb)[1], [(os.path.join(x, "1405 - a.wav"), "")])

    def test_his_doubles_are_offered_even_when_the_crate_has_the_song_too(self):
        self.exported_twice()
        x = os.path.join(self.usb, "Contents", "X")
        shutil.copy2(os.path.join(x, "1405 - a.wav"), os.path.join(self.crate, "a.wav"))
        self.tagged(os.path.join(self.crate, "a.wav"), "another comment.")
        self.assertEqual([i["what"] for i in self.twice() if i["act"] == "twins"], ["1 song on it twice"])
        self.assertEqual(self.pressed(), 1)  # (the one left of his stays beside The Crate's: his say)
        self.assertEqual(os.listdir(x), ["1405 - a.wav"])
        self.assertTrue(os.path.isfile(os.path.join(self.crate, "a.wav")))

    def test_his_older_copy_of_a_crate_song_is_one_item_with_its_own_button_and_never_merged_here(self):
        import rekordbox_usb, usb_twins
        from sqlalchemy import text
        lib = self.exported_twice()
        x = os.path.join(self.usb, "Contents", "X")
        shutil.copy2(os.path.join(x, "1405 - a.wav"), os.path.join(self.crate, "a.wav"))
        self.tagged(os.path.join(self.crate, "a.wav"), "another comment.")
        with contextlib.closing(rekordbox_usb.opened(lib)) as db:
            db.session.execute(text("INSERT INTO content (content_id, title, path) VALUES (3, 'a', :p)"),
                               {"p": self.crate[len(self.usb):] + "/a.wav"})
            db.session.commit()
        before = self.on_it()
        for _ in range(2):  # (the next check never makes it one by itself either)
            h = self.go()
            twins = [i for i in h["items"] if i.get("act") == "twins"]
            self.assertEqual([(i["fix"], i["where"], i["what"]) for i in twins],
                             [("yours", self.usb, "2 songs on it twice")])
            self.assertEqual(h["acts"].get("twins"), 1)
            self.assertEqual(self.on_it(), before)
        self.assertEqual(usb_twins.view(self.dir, self.usb)["n"], 2)
        self.assertNotIn(self.usb, [i["where"] for i in h["items"] if i.get("act") != "twins"])
        self.assertEqual(health.gig(twins, self.usb, "Stick")["ready"], True)  # (his to keep: the songs play)
        usb_twins.keep_both(self.dir, self.usb)
        self.assertNotIn("twins", self.go()["acts"])

    def test_a_usb_with_everything_whole_is_gig_ready_a_broken_song_on_it_is_not(self):
        song(os.path.join(self.crate, "a.wav"))
        junk(os.path.join(self.src, "b.mp3"))  # (the Mac doesn't count)
        g = self.go()["gig"]
        self.assertEqual((g["ready"], g["left"], g["usb"]), (True, 0, "Stick"))
        self.assertTrue(g["say"].startswith("Stick is gig ready"))
        junk(os.path.join(self.crate, "c.mp3"))
        g = self.go()["gig"]
        self.assertEqual((g["ready"], g["left"]), (False, 1))
        self.assertEqual(g["say"], "Stick isn't gig ready yet: 1 thing to put right")
        os.remove(os.path.join(self.dir, "usb.txt"))
        self.assertIsNone(self.go()["gig"])

    def test_a_playlist_not_the_same_in_every_library_or_a_copy_rekordbox_made_is_listed(self):
        found = {"rekordbox": {"Pop": 6, "Pop (1)": 6, "JL \U0001f409": 222, "Rock": 2},
                 "Engine DJ": {"Pop": 6, "JL \U0001f409": 222, "Rock": 1}, "Serato": {"Pop": 6, "JL \U0001f409": 222}}
        self.assertEqual(health.list_check(found), [
            ("a second copy of \u201cPop\u201d rekordbox made while it had the USB open", "Pop (1)"),
            ("not the same in every deck library (2 in rekordbox, 1 in Engine DJ, none in Serato)", "Rock")])
        song(os.path.join(self.crate, "a.wav"))
        with mock.patch.object(health, "crate_lists", lambda usb: found):
            out = self.go()
        lists = [i for i in out["items"] if i["part"] == "Playlists"]
        self.assertEqual([(os.path.basename(i["where"]), i["fix"], i["act"]) for i in lists],
                         [("Pop (1)", "fixable", "run"), ("Rock", "fixable", "run")])
        self.assertEqual(out["gig"]["left"], 2)

    def test_a_list_he_changed_in_the_older_rekordbox_library_alone_is_no_fault(self):
        import ledger, usbcopy
        old = "rekordbox for older decks"
        found = lambda: {"rekordbox": {"Pop": 6, "Rock": 2, "Funk": 3}, old: {"Pop": 5, "Rock": 1, "Mine now": 4}}
        faults = lambda f: sorted(name for _, name in health.list_check(health.kept_there(self.dir, self.crate, f)))
        self.assertEqual(faults(found()), ["Funk", "Mine now", "Pop", "Rock"])
        ledger.keep(self.dir, f"pdb@{usbcopy.ident(self.crate)}@2026-12-26", {"lists": [], "kept": ["Pop", "Funk"]})
        ledger.keep(self.dir, "pdb@another stick@2026-12-26", {"lists": [], "kept": ["Rock"]})
        self.assertEqual(faults(found()), ["Mine now", "Rock"])  # (only this stick's own notes count)
        self.assertEqual(health.kept_there(self.dir, self.crate, {"rekordbox": {"Pop": 6}}), {"rekordbox": {"Pop": 6}})

    def test_the_crates_lists_are_read_from_each_library_on_a_made_up_usb(self):
        import serato, sqlite3
        from test_handmade import ENGINE
        lib = self.exported_twice()
        import rekordbox_usb
        from sqlalchemy import text
        db = rekordbox_usb.opened(lib)
        try:
            db.session.execute(text("INSERT INTO playlist (playlist_id, sequenceNo, name, attribute, playlist_id_parent)"
                                    " VALUES (10, 1, 'The Crate', 1, 0), (1, 1, 'Pop', 0, 10), (2, 2, 'Pop (1)', 0, 10)"))
            db.session.commit()
        finally:
            db.close()
        m = os.path.join(self.usb, "Engine Library", "Database2", "m.db")
        os.makedirs(os.path.dirname(m))
        c = sqlite3.connect(m)
        c.executescript(ENGINE)
        c.execute("INSERT INTO Playlist (id, title, parentListId, isPersisted, nextListId) VALUES "
                  "(1, 'The Crate', 0, 1, 0)")
        c.execute("INSERT INTO Playlist (id, title, parentListId, isPersisted, nextListId) VALUES (2, 'Pop', 1, 1, 0)")
        c.execute("INSERT INTO Track (id, path) VALUES (1, '../Contents/X/1405 - a.wav')")
        c.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId) VALUES (2, 1, 'u', 0)")
        c.commit()
        c.close()
        os.makedirs(os.path.join(self.usb, "_Serato_", "Subcrates"))
        with open(os.path.join(self.usb, "_Serato_", "Subcrates", "The Crate%%Pop.crate"), "wb") as f:
            f.write(serato.crate(["Contents/X/1405 - a.wav", "Contents/X/1665 - a.wav"]))
        self.assertEqual(health.crate_lists(self.usb), {"rekordbox": {"Pop": 1, "Pop (1)": 1}, "Engine DJ": {"Pop": 1},
                                                        "Serato": {"Pop": 2}})

    def test_a_copy_he_replaced_by_hand_on_the_usb_is_his(self):
        # (#133: a file The Crate didn't put there, or one he changed since, is never swapped or taken off)
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertIn(out["items"][0]["fix"], ("yours", "ask"))  # (his press decides; "ask" when its length can't be read)
        self.assertTrue(health.decode(os.path.join(self.crate, "a.wav")))

    def test_the_macs_copy_is_offered_for_his_usb_copy_only_when_it_is_surely_the_same_song(self):
        # (a file that only shares a name, another length, is never put over his; one too broken to read is asked)
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        for lens, act, fix in (({"crate": 10.0, "src": 200.0}, "shop", "yours"), ({"crate": 200.5, "src": 200.0}, "mac", "yours"),
                               ({"crate": None, "src": 200.0}, "mac", "ask")):
            with mock.patch.object(health, "secs", lambda p: lens["crate" if p.startswith(self.crate) else "src"]):
                i = self.go()["items"][0]
            self.assertEqual((i["act"], i["fix"]), (act, fix), lens)
            self.assertTrue(os.path.exists(os.path.join(self.crate, "a.wav")))  # (only his press swaps it)

    def test_a_second_copy_he_made_by_hand_stays(self):
        song(os.path.join(self.src, "a.wav"))
        shutil.copy2(os.path.join(self.src, "a.wav"), self.crate)
        os.makedirs(os.path.join(self.crate, "EDM"))
        shutil.copy2(os.path.join(self.src, "a.wav"), os.path.join(self.crate, "EDM", "a.wav"))
        usbcopy.put(self.dir, self.crate, os.path.join(self.crate, "EDM", "a.wav"), "a.wav")  # (only this one is ours)
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertEqual(out["items"][0]["fix"], "yours")
        self.assertEqual(sum(f.endswith(".wav") for _, _, fs in os.walk(self.crate) for f in fs), 2)

    def test_a_copy_outside_the_crates_folder_is_never_moved(self):
        song(os.path.join(self.src, "a.wav"))
        shutil.copy2(os.path.join(self.src, "a.wav"), self.crate)
        os.makedirs(os.path.join(self.usb, "Mine"))
        shutil.copy2(os.path.join(self.src, "a.wav"), os.path.join(self.usb, "Mine", "a.wav"))
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertTrue(os.path.exists(os.path.join(self.usb, "Mine", "a.wav")))
        self.assertTrue(os.path.exists(os.path.join(self.crate, "a.wav")))

    def test_a_copy_of_another_time_is_not_taken_as_the_same_song(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        os.utime(os.path.join(self.src, "a.wav"), (1, 1))  # (another song under the same name: The Crate's copy keeps the time)
        out = self.go()
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertIn(out["items"][0]["fix"], ("yours", "ask"))  # (never swapped by itself; his press decides)
        self.assertTrue(os.path.exists(os.path.join(self.crate, "a.wav")))

    def test_a_bad_copy_stays_when_the_good_one_cannot_be_copied(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        with mock.patch("shutil.copy2", side_effect=OSError(28, "No space left")):
            self.assertFalse(health.fix_copy(self.dir, os.path.join(self.crate, "a.wav"), os.path.join(self.src, "a.wav"),
                                             self.src, self.crate))
        self.assertTrue(os.path.exists(os.path.join(self.crate, "a.wav")))
        self.assertFalse(os.path.exists(os.path.join(self.usb, ".Trashes")))

    def test_no_second_copy_moves_while_a_deck_library_cannot_be_read(self):
        song(os.path.join(self.src, "a.wav"))
        shutil.copy2(os.path.join(self.src, "a.wav"), self.crate)
        os.makedirs(os.path.join(self.crate, "EDM"))
        shutil.copy2(os.path.join(self.src, "a.wav"), os.path.join(self.crate, "EDM", "a.wav"))
        os.makedirs(os.path.join(self.usb, "PIONEER", "rekordbox"))
        with open(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"), "wb") as f:
            f.write(b"not a database" * 100)
        out = self.go()
        self.assertEqual(sum(f.endswith(".wav") for _, _, fs in os.walk(self.crate) for f in fs), 2)
        self.assertFalse(any(i["fix"] == "fixed" for i in out["items"]))

    def test_rekordbox_opening_part_way_stops_the_writes(self):
        song(os.path.join(self.src, "a.wav"))
        junk(os.path.join(self.crate, "a.wav"))
        opened, real = [], health.decode
        with mock.patch("cues.running", lambda: bool(opened)), \
                mock.patch.object(health, "decode", lambda p, t=None: opened.append(p) or real(p, t)):
            self.assertFalse(cues.running())  # (closed when the check starts, opened while songs play)
            out = health.run(self.dir, self.src, self.vol, master_db=os.path.join(self.t, "no-master.db"), workers=2)
        self.assertEqual(out["counts"]["fixed"], 0)
        self.assertTrue(health.decode(os.path.join(self.crate, "a.wav")))

    def test_a_song_that_fails_is_looked_at_again_next_time(self):
        junk(os.path.join(self.src, "b.mp3"))
        calls = []
        real = health.decode
        with mock.patch.object(health, "decode", lambda p, t=None: calls.append(p) or real(p, t)):
            self.go(read_only=True)
            self.go(read_only=True)
        self.assertEqual(len(calls), 2)

    def anlz(self, broken=False):
        import test_anlz_mend as t
        dat, ext = t.made()
        a = os.path.join(self.usb, "PIONEER", "USBANLZ", "P000", "00000001")
        os.makedirs(a)
        for n, d in (("ANLZ0000.DAT", t.broken(dat) if broken else dat), ("ANLZ0000.EXT", ext)):
            with open(os.path.join(a, n), "wb") as f:
                f.write(d)

    def test_a_broken_analysis_file_of_any_song_on_the_usb_is_mended(self):
        self.anlz(broken=True)  # (no deck library lists it as The Crate's: mended all the same, nothing for him to do)
        out = self.go(read_only=True)
        self.assertEqual(out["parts"]["Analysis files"], [2, 1])
        self.assertEqual([i["fix"] for i in out["items"]], ["fixable"])
        self.assertNotIn("Analyze", json.dumps(out))
        out = self.go()
        self.assertEqual([i["fix"] for i in out["items"]], ["fixed"])
        import health as h
        self.assertEqual(h.anlz_check(os.path.join(self.usb, "PIONEER", "USBANLZ", "P000", "00000001",
                                                   "ANLZ0000.DAT")), "")

    def test_a_broken_analysis_file_of_the_crates_own_song_is_mended_cues_kept(self):
        self.anlz(broken=True)
        song(os.path.join(self.crate, "a.wav"))
        os.makedirs(os.path.join(self.usb, "PIONEER", "rekordbox"))
        open(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"), "w").close()
        rows = [(os.path.join(self.crate, "a.wav"), self.usb + "/PIONEER/USBANLZ/P000/00000001/ANLZ0000.DAT")]
        dat = os.path.join(self.usb, "PIONEER", "USBANLZ", "P000", "00000001", "ANLZ0000.DAT")
        with mock.patch.object(health, "onelibrary", lambda f, u: ("", rows)):
            out = self.go(read_only=True)
            self.assertEqual([i["fix"] for i in out["items"] if i["part"] == "Analysis files"], ["fixable"])
            with mock.patch("cues.anlz_backup", lambda *a: None):
                out = self.go()
        self.assertEqual([i["fix"] for i in out["items"] if i["part"] == "Analysis files"], ["fixed"])
        with open(dat, "rb") as f:
            data = f.read()
        self.assertTrue(cues.anlz_ok(data))
        self.assertEqual(sorted(cues.anlz_cues(data)), ["hot:A", "hot:B", "hot:C", "mem:500"])

    def stray(self, age=7200):
        """A song's analysis its row names (ANLZ0000) and a broken second set beside it no library names (ANLZ0001)."""
        import test_anlz_mend as t
        self.anlz()
        a = os.path.join(self.usb, "PIONEER", "USBANLZ", "P000", "00000001")
        with open(os.path.join(a, "ANLZ0001.DAT"), "wb") as f:
            f.write(t.broken(t.made()[0]))
        os.utime(os.path.join(a, "ANLZ0001.DAT"), (time.time() - age,) * 2)
        song(os.path.join(self.crate, "a.wav"))
        os.makedirs(os.path.join(self.usb, "PIONEER", "rekordbox"))
        open(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"), "w").close()
        rows = [(os.path.join(self.crate, "a.wav"), a + "/ANLZ0000.DAT")]
        p = mock.patch.object(health, "onelibrary", lambda f, u: ("", rows))
        p.start()
        self.addCleanup(p.stop)
        return os.path.join(a, "ANLZ0001.DAT")

    def test_an_analysis_file_no_library_names_goes_to_the_usbs_trash(self):
        stray = self.stray()
        out = self.go()
        self.assertEqual([(i["part"], i["fix"]) for i in out["items"]], [("Stray analysis files", "fixed")])
        self.assertFalse(os.path.exists(stray))
        self.assertEqual(os.listdir(os.path.join(self.usb, ".Trashes", str(os.getuid()))), ["ANLZ0001.DAT"])
        self.assertTrue(os.path.isfile(stray[:-5] + "0.DAT"))  # (the one its row names stays)
        self.assertEqual(self.go()["items"], [])

    def test_a_new_one_or_one_while_rekordbox_is_open_or_a_library_unread_stays(self):
        for age, kw, bad in ((60, {}, ""), (7200, {"rb_open": True}, ""), (7200, {}, "couldn't be opened")):
            with self.subTest(age=age, kw=kw, bad=bad):
                shutil.rmtree(self.usb, ignore_errors=True)
                os.makedirs(self.crate)
                stray = self.stray(age)
                rows = [(os.path.join(self.crate, "a.wav"), os.path.dirname(stray) + "/ANLZ0000.DAT")]
                with mock.patch.object(health, "onelibrary", lambda f, u: (bad, [] if bad else rows)):
                    out = self.go(**kw)
                self.assertTrue(os.path.isfile(stray))
                self.assertFalse(any(i["fix"] == "fixed" for i in out["items"] if i["part"] == "Stray analysis files"))

    def test_whole_analysis_files_pass(self):
        self.anlz()
        out = self.go()
        self.assertEqual(out["parts"]["Analysis files"], [2, 0])

    def test_a_tag_after_an_mp3_s_sound_is_not_a_broken_song(self):
        import subprocess as sp
        f = os.path.join(self.src, "a.mp3")
        for end, mid, want in ((b"APETAGEX" + b"\0" * 24, False, ""), (b"APETAGEX" + b"\0" * 24, True, "Header missing"),
                               (b"\xff\xfb" * 64, False, "Header missing")):
            with open(f, "wb") as o:
                o.write(b"ID3\3\0\0\0\0\0\0" + b"\xff\xfb\x90\x00" * 2000 + end)

            def run(cmd, **k):
                if "format=duration" in cmd:
                    return sp.CompletedProcess(cmd, 0, "200.0\n", "")
                cut = "-t" in cmd  # (the run that stops 3 s before the end)
                return sp.CompletedProcess(cmd, 0, "", "[mp3float @ 0x1] Header missing\n" if mid or not cut else "")
            with mock.patch.object(health.subprocess, "run", run):
                self.assertEqual(health.decode(f, "/x/ffmpeg"), want and "[mp3float @ 0x1] Header missing")

    def test_rekordbox_s_list_of_the_usb_is_not_an_analysis_file(self):
        self.anlz()
        with open(os.path.join(self.usb, "PIONEER", "USBANLZ", "USBMNG.DAT"), "wb") as f:
            f.write(b"PMNG" + b"\0" * 60)  # (its own kind of file, not PMAI)
        out = self.go()
        self.assertEqual(out["parts"]["Analysis files"], [2, 0])

    def test_the_full_usb_check_reads_every_usb_file_afresh(self):
        on_usb, on_mac = os.path.join(self.crate, "a.mp3"), os.path.join(self.src, "a.mp3")
        for p in (on_usb, on_mac):
            with open(p, "wb") as f:
                f.write(b"x" * 100)
        read = []
        work = lambda p: read.append(p) or ""
        c = health.Cache(self.dir)
        c.get(on_usb, "plays", work), c.get(on_mac, "plays", work)
        c.save()  # (both played through once and kept)
        read.clear()
        for full in (False, True):
            c = health.Cache(self.dir, self.vol if full else None)
            c.get(on_usb, "plays", work), c.get(on_mac, "plays", work)
        self.assertEqual(read, [on_usb])  # (only the full check, and only the USB's file: flash goes bad unseen)
        with mock.patch.object(health, "Cache", wraps=health.Cache) as made:
            self.go(full=True)
        self.assertEqual(made.call_args.args[1:], (self.vol,))
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "usb.sh"), encoding="utf-8") as f:
            self.assertIn('--wait "$HW" --full', f.read())  # (the plug-in check is the full one)

    def test_a_full_check_that_fails_unkeeps_the_good_result(self):
        p = os.path.join(self.crate, "a.mp3")
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        read, got = [], [""]
        work = lambda q: read.append(q) or got[0]
        c = health.Cache(self.dir)
        c.get(p, "plays", work)
        c.d[p]["t"] = 0  # (kept long ago)
        c.save()
        c = health.Cache(self.dir, self.vol)
        c.get(p, "plays", work)
        self.assertGreater(c.d[p]["t"], time.time() - 60)  # (read afresh just now: its time is now)
        got[0] = "Header missing"
        self.assertEqual(c.get(p, "plays", work), "Header missing")  # (the full check: bad now)
        c.save()
        read.clear()
        got[0] = ""
        health.Cache(self.dir).get(p, "plays", work)
        self.assertEqual(read, [p])  # (the next quick check reads it again: never the old good word)

    def test_each_usbs_last_full_check_is_kept(self):
        self.go(full=True)
        with open(os.path.join(self.dir, "health.json")) as f:
            h = json.load(f)
        self.assertEqual(h["full"], {os.path.basename(self.usb): h["at"]})
        self.go()
        self.go(full=True, read_only=True)
        with open(os.path.join(self.dir, "health.json")) as f:
            self.assertEqual(json.load(f)["full"], h["full"])  # (a quick or read-only check doesn't count)

    def test_a_check_that_couldnt_read_a_usb_file_is_neither_full_nor_gig_ready(self):
        on = os.path.join(self.crate, "a.wav")
        song(on)
        real = health.decode
        def cut(p, t=None):  # (the stick pulled out as that song was read)
            if p == on:
                raise OSError("gone")
            return real(p, t)
        with mock.patch.object(health, "decode", cut):
            self.go(full=True)
        with open(os.path.join(self.dir, "health.json")) as f:
            h = json.load(f)
        self.assertEqual(h["full"], {})  # (never counted as its full check: rebuild.tidy, app.usb_weekly)
        self.assertFalse(h["gig"]["ready"])
        self.assertEqual(h["uid"], "")
        self.go(full=True)  # (read whole next time: as before)
        with open(os.path.join(self.dir, "health.json")) as f:
            h = json.load(f)
        self.assertEqual(h["full"], {"Stick": h["at"]})
        self.assertTrue(h["gig"]["ready"])
        self.assertTrue(h["uid"])

    def test_a_usb_folder_that_cant_be_listed_is_neither_full_nor_gig_ready(self):
        hidden = os.path.join(self.crate, "Sets")
        os.makedirs(hidden)
        song(os.path.join(hidden, "a.wav"))
        real = os.scandir

        def scandir(p="."):  # (a damaged folder: it can't be listed)
            if not isinstance(p, int) and os.fspath(p) == hidden:
                raise PermissionError(13, "Permission denied", hidden)
            return real(p)
        with mock.patch("os.scandir", scandir):
            self.go(full=True)
        with open(os.path.join(self.dir, "health.json")) as f:
            h = json.load(f)
        self.assertEqual(h["full"], {})  # (its songs were never looked at: rebuild.tidy keeps what it held)
        self.assertFalse(h["gig"]["ready"])
        self.go(full=True)  # (listed next time: a whole check, as before)
        with open(os.path.join(self.dir, "health.json")) as f:
            h = json.load(f)
        self.assertEqual(h["full"], {"Stick": h["at"]})
        self.assertTrue(h["gig"]["ready"])

    def test_a_usb_with_no_rekordbox_folder_is_still_a_whole_check(self):
        self.assertEqual(health.files(os.path.join(self.usb, "no-such"), (".dat",), missed=set()), [])
        missed = set()
        health.files(os.path.join(self.usb, "no-such"), (".dat",), missed=missed)
        self.assertEqual(missed, set())

    def test_a_failure_an_older_check_kept_is_looked_at_again(self):
        song(os.path.join(self.src, "a.wav"))
        p = os.path.join(self.src, "a.wav")
        st = os.stat(p)
        with open(os.path.join(self.dir, "health-cache.json"), "w") as f:
            json.dump({p: {"k": [st.st_size, st.st_mtime_ns, st.st_ino], "t": 0, "play": "Header missing"}}, f)
        self.assertEqual(self.go()["counts"]["broken"], 0)

    def test_a_song_is_played_through_once_until_it_changes(self):
        song(os.path.join(self.src, "a.wav"))
        calls = []
        real = health.decode
        with mock.patch.object(health, "decode", lambda p, t=None: calls.append(p) or real(p, t)):
            self.go()
            self.go()
            self.assertEqual(len(calls), 1)
            song(os.path.join(self.src, "a.wav"), 2)
            self.go()
            self.assertEqual(len(calls), 2)

    def test_a_serato_crate_cut_off_is_caught(self):
        s = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(s)
        with open(os.path.join(s, "The Crate.crate"), "wb") as f:
            f.write(b"vrsn" + struct.pack(">I", 400) + b"\0" * 10)
        out = self.go()
        self.assertEqual(out["parts"]["Deck libraries"], [1, 1])

    def test_an_engine_library_row_for_a_missing_song_is_listed_one_streamed_on_the_deck_is_not(self):
        import sqlite3
        d = os.path.join(self.usb, "Engine Library", "Database2")
        os.makedirs(d)
        c = sqlite3.connect(os.path.join(d, "m.db"))
        c.execute("CREATE TABLE Track (id INTEGER PRIMARY KEY, path TEXT)")
        c.executemany("INSERT INTO Track (path) VALUES (?)", [("../SoundCloud Sync/gone.mp3",),
                                                              ("../../../data/downloads/x.m4a",)])
        c.commit(), c.close()
        out = self.go()
        rows = [i for i in out["items"] if i["part"] == "Library rows"]
        self.assertEqual([os.path.basename(i["where"]) for i in rows], ["gone.mp3"])

    def test_a_run_already_going_is_left(self):
        import fcntl
        with open(os.path.join(self.dir, ".health.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(health.once(self.dir, self.src, True))

    def test_the_look_only_run_writes_nothing_to_the_log(self):
        junk(os.path.join(self.src, "b.mp3"))
        self.go(read_only=True)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "dj.log")))
        self.go()
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertIn("HEALTH PROBLEM", f.read())
        self.go()  # (still broken: on the card, not said loud again)
        with open(os.path.join(self.dir, "dj.log")) as f:
            self.assertEqual(f.read().count("HEALTH PROBLEM"), 1)



HERE_H = os.path.dirname(os.path.abspath(__file__))


def rd(path):
    with open(path) as f:
        return f.read()


ACTABLE = ["run", "quit", "clear", "get", "swap", "bad", "mac", "repair", "again", "rbrestore", "rbopen"]


class Banner(unittest.TestCase):
    def test_the_health_line_never_hides_a_deck_problem(self):
        import app
        deck = "2026-12-15 10:00 ENGINE PROBLEM: the USB's Engine library is locked"
        hl = "2026-12-15 10:05 HEALTH PROBLEM: 1 newly broken (x: y), see Health check on the page"
        self.assertEqual(app.dj_problem([deck, hl]), deck)
        self.assertEqual(app.dj_problem([hl]), hl)
        self.assertEqual(app.dj_problem([hl, "2026-12-15 11:00 health check: 9 checked, all whole"]), "")

    def setUp(self):
        import app
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "rb_running", lambda: False)):
            p.start()
            self.addCleanup(p.stop)

    def health(self, *items):
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"items": list(items)}, f)

    def test_the_syncs_last_copy_asked_during_the_usb_check_runs_after_it(self):
        import app
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Stick\n")
        started, busy = [], [True]
        real_isdir = os.path.isdir
        with mock.patch.object(app, "usb_copy", lambda: busy[0]), \
                mock.patch.object(app, "usb_plugged", lambda: "/Volumes/Stick"), \
                mock.patch.object(app.usbroles, "migrate", lambda d: {"sticks": {"U-1": {"role": "main"}}}), \
                mock.patch.object(app.usbroles, "may_sync", lambda *a: True), \
                mock.patch.object(app, "sync_running", lambda: False), \
                mock.patch.object(app.os.path, "isdir", lambda p: p == "/Volumes/Stick" or real_isdir(p)), \
                mock.patch.object(app.subprocess, "Popen", lambda a, **k: started.append(k.get("env") or {})):
            with open(os.path.join(self.dir, ".usb-again"), "w") as f:  # (usb.sh: CRATE_FINAL hit its one-at-a-time
                f.write("U-1\t/Volumes/Stick\n")                       # guard, for that very stick and mount)
            app.usb_follow()
            self.assertEqual(started, [])  # (the copy and its check still run: never two at once)
            busy[0] = False
            app.usb_follow()
            self.assertEqual([(e.get("CRATE_FINAL"), e.get("CRATE_AGAIN")) for e in started], [("1", "1")])
            # (it runs now, as the sync's last, and ejects even with nothing new left: usb.sh's AGAIN)
            self.assertFalse(os.path.exists(os.path.join(self.dir, ".usb-again")))
            app.usb_follow()
            self.assertEqual(len(started), 1)  # (once)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "usb.sh"), encoding="utf-8") as f:
            sh = f.read()
        guard = sh[sh.index('STATE="$DIR/.usb-copy"'):]
        self.assertLess(guard.index('>"$DIR/.usb-again"'), guard.index("exit 0"))  # (kept, never lost)
        self.assertIn('[ ! -e "$DIR/.usb-again" ]; }; then', sh)  # (no eject while it waits)

    def test_a_copy_that_waited_ejects_and_one_left_after_main_went_is_cleared(self):
        import app
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Stick\n")
        again = os.path.join(self.dir, ".usb-again")
        started, plugged = [], [False]
        real_isdir = os.path.isdir
        with mock.patch.object(app, "usb_copy", lambda: False), \
                mock.patch.object(app, "usb_plugged", lambda: "/Volumes/Stick" if plugged[0] else ""), \
                mock.patch.object(app.usbroles, "migrate", lambda d: {"sticks": {"U-1": {"role": "main"}}}), \
                mock.patch.object(app.usbroles, "may_sync", lambda *a: True), \
                mock.patch.object(app, "sync_running", lambda: False), \
                mock.patch.object(app.os.path, "isdir", lambda p: p == "/Volumes/Stick" or real_isdir(p)), \
                mock.patch.object(app.subprocess, "Popen", lambda a, **k: started.append(k.get("env") or {})):
            open(again, "w").close()
            app.usb_follow()  # (Main unplugged: the copy that waited for it is moot)
            self.assertFalse(os.path.exists(again))
            self.assertEqual(started, [])
            plugged[0] = True
            with mock.patch.object(app, "usb_copy", lambda: True):
                open(again, "w").close()
                app.usb_follow()  # (another copy runs: it still waits, kept)
                self.assertTrue(os.path.exists(again))
            for left in ("U-2\t/Volumes/Stick\n", "U-1\t/Volumes/Stick 1\n", ""):  # (another stick, Main at
                with open(again, "w") as f:                                      # another mount, an old marker)
                    f.write(left)
                app.usb_follow()
                self.assertFalse(os.path.exists(again))  # (moot: dropped, never this plug-in's eject)
                self.assertNotIn("1", [e.get("CRATE_AGAIN") for e in started])
            started.clear()
        # usb.sh: the run that is the waited-for copy ejects with nothing new; a kept stick's or a mid-sync one never
        with open(os.path.join(HERE_H, "usb.sh"), encoding="utf-8") as f:
            sh = f.read()
        part = sh[sh.index("again_here() {"):sh.index("same() {")] + \
            sh[sh.index('AGAIN=""; again_here && AGAIN=1'):sh.index('[ -n "$KEEP" ] && AGAIN=""') + len('[ -n "$KEEP" ] && AGAIN=""')]
        self.assertIn('|| [ -n "$AGAIN" ]; } && [ -z "$VOLUMES" ]; then', sh)
        zsh = shutil.which("zsh")
        if not zsh:
            self.skipTest("no zsh")
        this = "U-1\t/Volumes/Stick\n"
        for env, left, keep, mid, want in (({"CRATE_AGAIN": "1"}, "", "", "", "1"), ({}, this, "", "", "1"),
                                           ({}, this, "1", "", ""), ({}, this, "", "1", ""), ({}, "", "", "", ""),
                                           ({}, "U-2\t/Volumes/Stick\n", "", "", ""),  # (another stick's: moot)
                                           ({}, "U-1\t/Volumes/Old\n", "", "", ""),  # (another mount's)
                                           ({}, "\n", "", "", ""),  # (an older usb.sh's empty one)
                                           # (a retry after the backup's wait: only for the stick and mount it was
                                           # queued for; an hour on, Main may be another stick)
                                           ({"CRATE_AGAIN": "1", "CRATE_USB_TRY": "1"}, "", "", "", ""),
                                           ({"CRATE_AGAIN": "U-1\t/Volumes/Stick", "CRATE_USB_TRY": "3"}, "", "", "", "1"),
                                           ({"CRATE_AGAIN": "U-2\t/Volumes/Stick", "CRATE_USB_TRY": "1"}, "", "", "", ""),
                                           ({"CRATE_AGAIN": "U-1\t/Volumes/Old", "CRATE_USB_TRY": "1"}, "", "", "", ""),
                                           ({"CRATE_AGAIN": "1"}, "", "1", "", "")):  # (never a kept stick's)
            if left:
                with open(again, "w") as f:
                    f.write(left)
            out = subprocess.run([zsh, "-fc", f'DIR="$1"; KEEP="$2"; MID="$3"; USBID=U-1; DEST=/Volumes/Stick\n'
                                  f'{part}\nprint -r -- "$AGAIN"',
                                  "zsh", self.dir, keep, mid], env={"PATH": "/usr/bin:/bin", **env},
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, want, (env, left, keep, mid))
            self.assertEqual(os.path.exists(again), bool(left) and bool(keep or mid), (env, left, keep, mid))
            with contextlib.suppress(OSError):
                os.remove(again)
        # (the retry after the backup's wait carries the stick and mount the waited-for copy was for, never a bare 1)
        retry = sh[sh.index('OTHER="$(cat "$DIR/.usb-retry"'):sh.index('>"$DIR/.usb-retry"')]
        self.assertIn('CRATE_AGAIN="$(again_here && printf \'%s\\t%s\' "$USBID" "$DEST")" ', retry)
        for env, keep, want in (({"CRATE_AGAIN": "1"}, "", "U-1\t/Volumes/Stick"), ({}, "", ""),
                                ({"CRATE_AGAIN": "1"}, "1", ""),
                                ({"CRATE_AGAIN": "U-2\t/Volumes/Stick", "CRATE_USB_TRY": "2"}, "", "")):
            out = subprocess.run([zsh, "-fc", 'KEEP="$1"; USBID=U-1; DEST=/Volumes/Stick\n' +
                                  sh[sh.index("again_here() {"):sh.index("same() {")] +
                                  '\nprint -r -- "$(again_here && printf \'%s\\t%s\' "$USBID" "$DEST")"', "zsh", keep],
                                 env={"PATH": "/usr/bin:/bin", **env}, capture_output=True, text=True).stdout.rstrip("\n")
            self.assertEqual(out, want, (env, keep))

    HL = ("2026-12-15 17:08:52 HEALTH PROBLEM: 18 newly broken (rekordbox on the USB lists a song that isn't there: "
          "Volumes/Lexar/SoundCloud Sync/No genre yet/Billy Gillies - DNA (Loving You) [feat. Hannah Boleyn] "
          "[Levity Remix].mp3), see Health check on the page")

    def test_the_banner_says_what_is_wrong_plainly_from_the_check_itself(self):
        import app
        # the line that showed "[feat. Hannah Boleyn] [Levity Remix].mp3), see Health check on the page"
        rows = [{"part": "Library rows", "what": "rekordbox on the USB lists a song that isn't there", "fix": "fixable",
                 "act": "run", "where": f"/Volumes/Lexar/SoundCloud Sync/s{n}.mp3"} for n in range(18)]
        self.health(*rows)
        p = app.plain(self.HL)
        self.assertEqual(p["say"], "18 rows in your DJ libraries point to songs that moved or are gone")
        self.assertEqual((p["go"], p["do"], p["label"]), ("health", "fix", "Put it right"))
        self.health({"part": "Songs on this Mac", "what": "doesn't play through ([mp3float @ 0x7811029500] Header "
                     "missing)", "fix": "ask", "act": "get", "file": "Dr. Fresch - Frostbite.mp3",
                     "where": "/Users/michael/Music/SoundCloud Sync/Dr. Fresch - Frostbite.mp3"})
        self.assertEqual(app.plain(self.HL)["say"], "\u201cDr. Fresch - Frostbite\u201d doesn't play through on this Mac")
        self.health(rows[0], {"part": "Songs twice on the USB", "what": "x", "fix": "fixable", "act": "quit",
                              "where": "/Volumes/L/SoundCloud Sync/a (b).mp3"},
                    {"part": "Songs twice on the USB", "what": "x", "fix": "fixable", "act": "quit",
                     "where": "/Volumes/L/SoundCloud Sync/c.mp3"})
        p = app.plain(self.HL)
        self.assertEqual(p["say"], "2 songs are on your USB twice, like \u201ca (b)\u201d, and 1 more thing to put right")
        self.assertEqual(p["label"], "Quit rekordbox and put it right")

    def test_nothing_left_to_press_no_banner(self):
        import app
        self.health({"part": "Library rows", "what": "x", "where": "/a.mp3", "fix": "yours", "act": ""},
                    {"part": "Library rows", "what": "x", "where": "/b.mp3", "fix": "fixable", "act": "wait"},
                    {"part": "Library rows", "what": "x", "where": "/c.mp3", "fix": "fixable", "act": "goahead"},
                    {"part": "Library rows", "what": "x", "where": "/d.mp3", "fix": "fixed", "act": "run"})
        self.assertIsNone(app.plain(self.HL))
        self.assertEqual(app.plains({"problem": self.HL}), {})

    def test_a_song_with_no_good_copy_anywhere_opens_its_search(self):
        import app
        self.health({"part": "Songs on this Mac", "what": "doesn't play through", "fix": "yours", "act": "shop",
                     "name": "A & B - Song", "where": "/m/A & B - Song.mp3"})
        p = app.plain(self.HL)
        self.assertEqual(p["label"], "Find it to buy")
        self.assertEqual(p["shop"], "https://bandcamp.com/search?q=A%20%26%20B%20-%20Song")
        # (the page opens the search itself; the press marks it done, so the banner goes)
        self.assertIsNone(app.health_fix({}))
        self.assertIsNone(app.plain(self.HL))
        self.assertIn("Bandcamp", json.loads(rd(os.path.join(self.dir, "health.json")))["items"][0]["do"])
        self.health({"part": "Songs on this Mac", "what": "doesn't play through", "fix": "yours", "act": "shop",
                     "name": "A & B - Song", "where": "/m/A & B - Song.mp3"})
        with open(os.path.join(self.dir, "dj.log"), "w") as f:
            f.write(self.HL + "\n")
        with mock.patch.object(app, "dj_state", lambda: {"problem": self.HL}):
            self.assertIsNone(app.problem_fix({"line": self.HL}))  # (the banner's button: no error left on the page)

    def test_every_kind_of_problem_line_reads_plainly_and_has_a_button_that_does_it(self):
        import app
        lines = {"ENGINE PROBLEM: the USB's Engine library is locked (database is locked)": ("decks", "again"),
                 "REKORDBOX USB PROBLEM: 2 songs left the USB (/Volumes/X/SoundCloud Sync/a (b).mp3)": ("decks", "again"),
                 "REKORDBOX PROBLEM: OperationalError disk I/O error": ("decks", "again"),
                 "SERATO PROBLEM: PermissionError [Errno 13]": ("decks", "again"),
                 "TRAKTOR PROBLEM: PermissionError [Errno 13]": ("decks", "again"),
                 "VIRTUALDJ PROBLEM: VirtualDJ opened partway": ("decks", "again"),
                 "USB CUES PROBLEM: Song (Mix).mp3: rekordbox on the USB is open": ("decks", "again"),
                 "SMART CUES LEARN PROBLEM: CalledProcessError": ("decks", "again"),
                 'BACKUP PROBLEM: "Lexar" looks damaged (exportLibrary.db)': ("backup", "repair"),
                 "BACKUP PROBLEM: your own cloud needs you to sign in again (token expired)": ("backup", "signin"),
                 "BACKUP PROBLEM: no room on this Mac": ("backup", "backup"),
                 "COPY PROBLEM from Friend: OSError": ("other", "copy"), "USB PROBLEM: copy stopped": ("decks", "usb"),
                 "USB MP3 PROBLEM: a.flac: no room": ("songs", "again"), "MP3 PROBLEM: couldn't get LAME": ("songs", "again"),
                 "NAMES PROBLEM: ValueError": ("songs", "again"), "A PROBLEM nobody named": ("decks", "again"),
                 "REKORDBOX PROBLEM: The Crate's DJ tools aren't on this Mac, so rekordbox wasn't updated": ("decks", "tools"),
                 "DJ SETUP PROBLEM: the download didn't come through (check the internet)": ("decks", "tools")}
        for kind in app.SAYS:  # (every kind the page knows is in the list above)
            self.assertTrue(any(l.startswith(kind + " PROBLEM") or (" " + kind + " PROBLEM") in " " + l for l in lines)
                            or kind in ("HEALTH", "AIFF", "MP3", "DETAILS", "TWINS", "ANALYSER", "TEMPO", "ANALYSIS",
                                        "GRID", "RECOGNISE"), kind)
            if kind != "HEALTH":
                self.assertIn(app.SAYS[kind][2], app.DOES, kind)
        with mock.patch.object(app, "backup_name_now", lambda: "Lexar"):  # (that very stick plugged in)
            for line, (go, do) in lines.items():
                p = app.plain("2026-12-15 10:00 " + line)
                self.assertEqual((p["go"], p["do"]), (go, do), line)
                self.assertEqual(p["label"], app.DOES[do], line)  # (each line's own: inside the loop)
                for raw in ("PROBLEM", "/", "@ 0x", "see Health check", "Errno", "Error"):
                    self.assertNotIn(raw, p["say"], line)
                self.assertNotIn("(", p["say"].replace("(Mix)", "").replace("(b)", ""), line)
        self.assertEqual(app.plain("2026-12-15 10:00 USB CUES PROBLEM: Song (Mix).mp3: x")["say"],
                         "Some cue edits didn't reach your USB: \u201cSong (Mix)\u201d")
        self.assertEqual(app.plain("2026-12-15 10:00 MP3 PROBLEM: x")["say"], "A song didn't become a 320 MP3")
        self.assertEqual(app.plain("2026-12-15 10:00 USB MP3 PROBLEM: x")["say"],
                         "Songs on your USB didn't all become 320 MP3s")
        # rekordbox open: the button says it asks rekordbox to quit first (problem_fix does)
        with mock.patch.object(app, "rb_running", lambda: True):
            self.assertEqual(app.plain("2026-12-15 10:00 REKORDBOX PROBLEM: x")["label"], "Quit rekordbox and try again")
            self.assertEqual(app.plain("2026-12-15 10:00 ENGINE PROBLEM: x")["label"], "Try again")
            self.assertEqual(app.plain("2026-12-15 10:00 REKORDBOX PROBLEM: The Crate's DJ tools aren't on this Mac")["label"],
                             "Set up the DJ tools")  # (no quitting it for that: the tools are what's missing)
            self.assertEqual(app.labels_now({"clear": "a", "get": "b"})["clear"], "Quit rekordbox and take them out")

    def test_the_health_banner_never_shows_log_text_whatever_the_check_found(self):
        import app, health
        parts = ["Songs on this Mac", "Songs on the USB", "Songs twice on the USB", "Library rows", "Analysis files",
                 "Deck libraries", "Something new"]
        for part in parts:
            for act in ACTABLE:
                for n in (1, 3):
                    self.health(*[{"part": part, "what": "x ([mp3float @ 0x1] Header missing): /a/b", "fix": "ask",
                                   "act": act, "where": f"/Volumes/L/SoundCloud Sync/x{k}.mp3"} for k in range(n)])
                    p = app.plain(self.HL)
                    for raw in ("PROBLEM", "/", "@ 0x", "see Health check", "Header", ".mp3"):
                        self.assertNotIn(raw, p["say"], (part, act, n))
                    self.assertTrue(p["label"], (part, act))

    def test_every_health_button_does_its_fix(self):
        import app, health
        # (rebuild and newusb are his own tap on one USB, never in Put it right all: test_selfcheck.Rebuild; nor is twins)
        self.assertEqual(set(ACTABLE) | {"goahead", "shop", "rebuild", "newusb", "twins"}, set(health.ACTS))
        src = rd(health.__file__)  # (every act health.py gives an item is one of ACTS, or a note, or under way)
        calls, at = [], src.find("rep.bad(")
        while at >= 0:  # (each rep.bad(...) call whole, by its brackets)
            depth, k = 0, at + 7
            while True:
                depth += {"(": 1, ")": -1}.get(src[k], 0)
                if depth == 0:
                    break
                k += 1
            calls.append(src[at:k + 1])
            at = src.find("rep.bad(", k)
        self.assertGreater(len(calls), 15)
        seen = set()
        for c in calls:
            for act in re.findall(r'"([a-z]*)"', c):
                if act not in ("fixable", "fixed", "yours", "ask", "song", "analysis") and act not in app.HEALTH_SAYS:
                    seen.add(act)
        self.assertLessEqual(seen, set(health.ACTS) | {"", "wait"})
        self.assertTrue({"get", "shop", "clear", "rbopen", "repair"} <= seen, seen)
        did = []
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar")
        stand = (mock.patch.object(app.dj, "forget", lambda d, w: did.append(("forget", w))),
                 mock.patch.object(health, "want_good", lambda d, o, p: did.append(("get", p)) or True),
                 mock.patch.object(health, "agree", lambda d, w: did.append(("mac", w))),
                 mock.patch.object(app.soulseek, "bad", lambda *a: did.append(("bad", a[2])) or True),
                 mock.patch.object(app, "better_back", lambda f: None),
                 mock.patch.object(app, "song_path", lambda f: "/m/" + f if f else None),
                 mock.patch.object(app, "soulseek_ready", lambda: True),
                 mock.patch.object(app, "search_again", lambda: did.append(("search",))),
                 mock.patch.object(app, "dj_run", lambda w, **k: did.append(("run",))),
                 mock.patch.object(app, "rekordbox_app", lambda: "/stand-in/rekordbox.app"),
                 mock.patch.object(app.subprocess, "Popen", lambda a, **k: did.append(("open", a[-1]))),
                 mock.patch.dict(os.environ, {"VOLUMES": self.dir}),
                 mock.patch.object(app.backup, "status", lambda d, at="": {"mine": "Lexar old", "sticks": [
                     {"name": "Lexar", "snaps": [{"id": "2026-12-12", "ok": True}]},
                     {"name": "Lexar old", "snaps": [{"id": "2026-12-14", "ok": False}, {"id": "2026-12-13", "ok": True}]}]}))
        os.makedirs(os.path.join(self.dir, "Lexar", "PIONEER"))
        real_post = app.dj_post
        posted = lambda path, body: did.append((path, body)) if path in ("/api/dj/backup", "/api/dj/rekordbox-quit") \
            else real_post(path, body)
        import swap
        for p in stand + (mock.patch.object(app, "dj_post", posted),
                          mock.patch.object(swap, "allow", lambda d, f: did.append(("swap", f)) or True)):
            p.start()
            self.addCleanup(p.stop)
        items = [{"part": "Library rows", "what": "x", "fix": "fixable" if a in ("run", "quit") else "ask", "act": a,
                  "where": f"/gone/{a}.mp3" if a != "repair" else os.path.join(self.dir, "Lexar", "PIONEER", "x.db"),
                  "file": f"{a}.mp3", "swap": "new.mp3"} for a in ACTABLE]
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"usb": "Lexar", "items": items}, f)
        self.assertIsNone(app.health_fix({}))
        h = json.loads(rd(os.path.join(self.dir, "health.json")))
        self.assertTrue(all(i["act"] == "wait" and i["do"].startswith("On its way") for i in h["items"]), h["items"])
        self.assertEqual(h["acts"], {})
        self.assertIsNone(app.plain(self.HL))  # (the banner goes at once)
        for want in (("forget", "/gone/clear.mp3"), ("get", "/m/get.mp3"),
                     ("swap", "new.mp3"), ("bad", "bad.mp3"), ("mac", "/gone/mac.mp3"),
                     ("/api/dj/backup", {"restore": {"name": "Lexar old", "day": "2026-12-13"}}),
                     ("open", "/stand-in/rekordbox.app"), ("search",)):
            self.assertIn(want, did)
        self.assertEqual(app.health_fix({}), "Nothing to put right any more.")

    def older(self, **more):
        """A USB in, with older copies of The Crate's songs on it, as the last check left it."""
        import app, usb_twins, usbsongs
        usb = os.path.join(self.dir, "Lexar")
        os.makedirs(os.path.join(usb, "Contents"))
        for n in ("a", "b", "c"):
            with open(os.path.join(usb, "Contents", n + ".mp3"), "w") as f:
                f.write(n)
        two = [{"extra": f"/Contents/{n}.mp3", "keeper": f"/SoundCloud Sync/{n}.mp3", "name": f"A - {n}",
                "of": [9, 1, 1000000, 1]} for n in "ab"]
        with open(os.path.join(self.dir, usb_twins.FILE), "w") as f:
            json.dump({usbsongs.ident(usb): {"pairs": two, "left": [
                {"extra": "/Contents/c.mp3", "name": "A - c", "why": "cues of yours on it"}]} | more}, f)
        for p in (mock.patch.object(app, "usb_plugged", lambda: usb), mock.patch.object(app, "decks_open", lambda *a: ""),
                  mock.patch.dict(app._twins_seen, key=None, got=None), mock.patch.dict(app._dupes_job, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.item = {"part": "Songs twice on the USB", "what": "x", "fix": "yours", "act": "twins", "where": usb}
        return usb

    def test_older_copies_wait_for_their_own_button_after_every_other_problem(self):
        import app
        usb = self.older()
        self.health(self.item)
        p = app.plain(self.HL)
        self.assertEqual((p["label"], p["twins"], p["say"][:2]), ("Merge them", True, "2 "))
        self.assertEqual(app.health_fix({}), "Nothing to put right any more.")  # (never in Put it right all)
        self.assertEqual(app.health_fix({"where": usb}), "Nothing to put right any more.")
        self.health(self.item, {"part": "Library rows", "what": "x", "fix": "fixable", "act": "run", "where": "/x.mp3"})
        p = app.plain(self.HL)
        self.assertNotIn("twins", p)
        self.assertNotEqual(p["label"], "Merge them")
        self.health(self.item)
        with mock.patch.object(app, "usb_plugged", lambda: ""):
            self.assertIsNone(app.plain(self.HL))  # (only while that USB is in)

    def test_older_copies_are_one_row_among_the_duplicates(self):
        import app, dupes, usbsongs
        self.usb = self.older()
        engine_too = [{"deck_file": "Contents/a.mp3"}, {"deck_file": "Contents/z.mp3"}]
        got = []
        with mock.patch.object(app, "engine_copies", lambda: (self.dir, engine_too)), \
                mock.patch.object(dupes, "groups", lambda *a, engine: got.append(engine) or []):
            self.assertEqual(app.dupes_now({}, {}), [{"id": "twins", "where": "twins", "n": 2, "names": ["A - a", "A - b"],
                                                      "extras": ["/Contents/a.mp3", "/Contents/b.mp3"],
                                                      "left": [["A - c", "cues of yours on it"]], "cut": [], "undo": 0,
                                                      "bytes": 2000000, "usb": usbsongs.ident(self.usb), "sure": mock.ANY}])
        self.assertEqual(got, [(self.dir, engine_too[1:])])  # (one that row covers isn't there twice)

    def test_a_merge_cut_short_is_in_that_row_with_only_its_undo_and_no_banner(self):
        import app, dupes, usb_dedupe, usbsongs
        self.usb = self.older()
        os.makedirs(os.path.join(self.dir, usb_dedupe.SAVED), exist_ok=True)
        with open(os.path.join(self.dir, usb_dedupe.SAVED, "undo-1.json"), "w") as f:
            json.dump({"usb": usbsongs.ident(self.usb), "when": 1, "parts": {}, "pairs": [
                {"extra": f"/Contents/{n}.mp3", "keeper": f"/SoundCloud Sync/{n}.mp3", "trash": ""} for n in "ab"]}, f)
        import usb_twins
        usb_twins.change(self.dir, self.usb, lambda rec: rec.update(undos=[{"name": "undo-1.json", "at": 1, "pairs": rec["pairs"]}]))
        engine_too, got = [{"deck_file": "Contents/a.mp3"}, {"deck_file": "Contents/z.mp3"}], []
        with mock.patch.object(app, "engine_copies", lambda: (self.dir, engine_too)), \
                mock.patch.object(dupes, "groups", lambda *a, engine: got.append(engine) or []):
            row = app.dupes_now({}, {})[0]
        self.assertEqual({k: row[k] for k in ("n", "names", "sure", "undo", "cut")}, {
            "n": 0, "names": [], "sure": [], "undo": 2, "cut": [["A - a", "/Contents/a.mp3"], ["A - b", "/Contents/b.mp3"]]})
        self.assertEqual(got, [(self.dir, engine_too[1:])])  # (its Undo comes first there too)
        self.health(self.item)
        self.assertIsNone(app.plain(self.HL))

    def test_merging_older_copies_runs_on_its_own_and_says_how_it_went(self):
        import app, io, usb_twins
        decks_open = app.decks_open
        usb, ran, told = self.older(), [], []
        shown = {k: usb_twins.view(self.dir, usb)[k] for k in ("usb", "sure")}
        ask = {"twins": "merge", "shown": shown}
        lines = [{"done": 1, "of": 2}, {"done": 2, "of": 2}, {"n": 1, "left": [["A - b", "it changed"]], "why": ""}]

        class Proc:
            def __init__(self, cmd, **k):
                ran.append(cmd)
                self.stdin = io.StringIO()
                self.stdin.close = lambda: told.append(json.loads(self.stdin.getvalue()))
                self.stdout = ["not one\n"] + [json.dumps(x) + "\n" for x in lines]

            def wait(self):
                return 0
        with mock.patch.object(app.subprocess, "Popen", Proc), mock.patch.object(app.dj, "busy", lambda d: False), \
                mock.patch.object(app.dj, "PY", sys.executable), \
                mock.patch.object(app.threading, "Thread", lambda target, daemon: mock.Mock(start=target)):
            for blank in ({}, {"shown": None}, {"shown": {"usb": shown["usb"], "sure": []}}, {"shown": {"sure": ["x"]}}):
                self.assertEqual(app.dj_post("/api/dj/dupes", {"twins": "merge"} | blank),
                                 "The list changed. Look at it again.")  # (never without what the confirm showed)
            self.assertIsNone(app.dj_post("/api/dj/dupes", ask))
            self.assertEqual(([c[2:] for c in ran], told), ([["merge", self.dir, usb]], [shown]))
            j = app._dupes_job
            self.assertEqual((j["running"], j["n"], j["done"], j["left"], j["why"]), (False, 1, 2, "A - b (it changed)", ""))
            lines[:] = [{"done": 1, "of": 2}]  # (it died on the way)
            self.assertIsNone(app.dj_post("/api/dj/dupes", {"twins": "undo"}))
            self.assertEqual((j["running"], j["n"], j["back"], j["why"]), (False, 0, True, "it stopped partway"))
            lines[:] = [{"n": 1, "gone": 2, "why": ""}]  # (two of them were no longer in its Trash)
            self.assertIsNone(app.dj_post("/api/dj/dupes", {"twins": "undo"}))
            self.assertEqual((j["n"], j["gone"]), (1, 2))
            ran.clear()
            j["running"] = True
            self.assertEqual(app.dj_post("/api/dj/dupes", ask), app.BUSY)
            j["running"] = False
            for a in ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite"):
                with mock.patch.object(app, "decks_open", decks_open), mock.patch.object(app, "apps_open", lambda: {a}):
                    self.assertIn(f"Quit {a}", app.dj_post("/api/dj/dupes", ask))
            with mock.patch.object(app, "usb_plugged", lambda: ""):
                self.assertIn("Plug in your USB", app.dj_post("/api/dj/dupes", ask))
            self.assertEqual(app.dj_post("/api/dj/dupes", {"twins": "rm"}), "Nothing to do.")
        self.assertEqual(ran, [])

    def test_keeping_both_older_copies_takes_the_row_and_the_item_away(self):
        import app
        usb = self.older()
        with open(os.path.join(self.dir, "health.json"), "w") as f:
            json.dump({"items": [self.item], "left": 1, "acts": {"twins": 1}}, f)
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"twins": "no"}))
        import usb_twins
        self.assertIsNone(usb_twins.view(self.dir, usb))
        h = json.loads(rd(os.path.join(self.dir, "health.json")))
        self.assertEqual((h["items"], h["left"], h["acts"]), ([], 0, {}))
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"twins": "unno"}))
        self.assertEqual(usb_twins.view(self.dir, usb)["n"], 2)

    def test_a_backup_goes_back_only_onto_the_stick_that_was_checked(self):
        import app
        sent = []
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar")
        st = lambda d, at="": {"mine": "Lexar", "sticks": [{"name": "Lexar", "snaps": [{"id": "d1", "ok": True}]}]}
        lib = os.path.join(self.dir, "Lexar", "PIONEER", "rekordbox", "exportLibrary.db")
        with mock.patch.dict(os.environ, {"VOLUMES": self.dir}), mock.patch.object(app.backup, "status", st), \
                mock.patch.object(app, "dj_post", lambda p, b: sent.append(b)):
            self.assertIn("Plug the USB in", app.repair_usb(lib, "Lexar"))  # (not plugged in)
            os.makedirs(os.path.dirname(lib))
            self.assertIn("another USB", app.repair_usb(lib, "Kingston"))  # (the check looked at another stick)
            self.assertIn("another USB", app.repair_usb("/Volumes/Kingston/PIONEER/x.db", "Lexar"))
            self.assertEqual(sent, [])
            self.assertIsNone(app.repair_usb(lib, "Lexar"))
        self.assertEqual(sent, [{"restore": {"name": "Lexar", "day": "d1"}}])

    def test_the_damaged_usb_alert_is_only_for_the_stick_plugged_in_and_puts_back_only_its_backup(self):
        """A "looks damaged" line about another stick (one plugged in earlier, or another USB with the same name,
        whose backups are kept as "Lexar 2") shows no alert, and its button never puts a backup on the healthy
        stick plugged in now."""
        import app
        sent = []
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar")
        os.makedirs(os.path.join(self.dir, "Lexar"))
        st = lambda d, at="": {"mine": "Lexar", "sticks": [{"name": n, "snaps": [{"id": "d1", "ok": True}]}
                                                          for n in ("Lexar", "Lexar 2")]}
        other = '2026-12-15 10:00 BACKUP PROBLEM: "Lexar 2" looks damaged (exportLibrary.db). Its last good backup'
        this = other.replace('"Lexar 2"', '"Lexar"')
        now = {"v": "Lexar"}
        with mock.patch.dict(os.environ, {"VOLUMES": self.dir}), mock.patch.object(app.backup, "status", st), \
                mock.patch.object(app, "backup_name_now", lambda: now["v"]), \
                mock.patch.object(app, "dj_post", lambda p, b: sent.append(b)):
            self.assertIsNone(app.plain(other))  # (not the stick plugged in: no alert)
            self.assertEqual(app.plain(this)["stick"], "Lexar")
            with mock.patch.object(app, "dj_state", lambda: {"problem": other}):
                self.assertIsNotNone(app.problem_fix({"line": other}))  # (its button puts nothing back)
            self.assertIn("another USB", app.repair_usb(name="Lexar 2"))
            self.assertIn("another USB", app.repair_usb(name=""))  # (a line that names no stick)
            now["v"] = ""  # (Main not plugged in, only a stick under its name)
            self.assertIsNone(app.plain(this))
            self.assertIn("another USB", app.repair_usb(name="Lexar"))
            self.assertEqual(sent, [])
            now["v"] = "Lexar"
            with mock.patch.object(app, "dj_state", lambda: {"problem": this}):
                self.assertIsNone(app.problem_fix({"line": this}))
        self.assertEqual(sent, [{"restore": {"name": "Lexar", "day": "d1"}}])

    def test_another_sticks_damage_line_never_hides_an_older_problem(self):
        import app
        deck = "2026-12-15 10:00 ENGINE PROBLEM: the USB's Engine library is locked"
        other = '2026-12-15 10:05 BACKUP PROBLEM: "Lexar 2" looks damaged (exportLibrary.db)'
        this = other.replace('"Lexar 2"', '"Lexar"')
        with mock.patch.object(app, "backup_name_now", lambda: "Lexar"):
            self.assertEqual(app.dj_problem([deck, other]), deck)  # (the deck's problem still shows)
            self.assertEqual(app.dj_problem([other]), "")
            self.assertEqual(app.dj_problem([deck, this]), this)  # (that very stick's: as before)

    def test_a_name_another_sticks_backups_own_is_no_proof_of_the_stick(self):
        import app
        at = os.path.join(self.dir, "Lexar")
        os.makedirs(at)
        names = {"ids": {"id-of-the-old-one": "Lexar"}, "names": {}}
        with mock.patch.object(app, "usb_plugged", lambda: at), mock.patch.object(app.backup, "named", lambda d, u: "Lexar"), \
                mock.patch.object(app.backup, "names", lambda d: names), mock.patch.object(app.usb_ask, "mark", lambda u: ""):
            self.assertEqual(app.backup_name_now(), "")  # (a new stick of that name, not allowed yet: no alert)
            line = '2026-12-15 10:00 BACKUP PROBLEM: "Lexar" looks damaged (exportLibrary.db)'
            self.assertIsNone(app.plain(line))
            with mock.patch.object(app.usb_ask, "mark", lambda u: "id-of-the-old-one"):
                self.assertEqual(app.backup_name_now(), "Lexar")  # (that very stick, by its own id)
            names["ids"] = {}
            self.assertEqual(app.backup_name_now(), "Lexar")  # (no other stick claims the name: as before)

    def test_both_repair_buttons_put_back_the_same_backup(self):
        import app
        sent = []
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar")
        os.makedirs(os.path.join(self.dir, "Lexar"))
        st = lambda d, at="": {"mine": "Lexar", "sticks": [{"name": "Lexar", "repair": {"day": "d1", "why": "x"},
                               "snaps": [{"id": "d2", "ok": True, "libs": ["rekordbox"]},
                                         {"id": "d1", "ok": True, "libs": ["rekordbox"]}]}]}
        with mock.patch.dict(os.environ, {"VOLUMES": self.dir}), mock.patch.object(app.backup, "status", st), \
                mock.patch.object(app, "backup_name_now", lambda: "Lexar"), \
                mock.patch.object(app, "dj_post", lambda p, b: sent.append(b)):
            self.assertIsNone(app.repair_usb(name="Lexar"))
        self.assertEqual(sent, [{"restore": {"name": "Lexar", "day": "d1"}}])  # (the pinned one, as the page's row)
        with open(os.path.join(HERE_H, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("good.find(g => g.mine && g.day === hurt.day) || good.find(g => g.mine)", page)

    def test_a_restore_goes_only_onto_the_stick_the_page_showed(self):
        import app
        usb = os.path.join(self.dir, "Lexar")
        os.makedirs(usb)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("Lexar")
        started = []
        st = lambda d, at="": {"mine": "Lexar", "sticks": [{"name": "Lexar", "snaps": [{"id": "d1", "ok": True}]}]}
        with mock.patch.dict(os.environ, {"VOLUMES": self.dir}), mock.patch.object(app.backup, "status", st), \
                mock.patch.object(app, "usb_plugged", lambda: usb), mock.patch.object(app.backup, "progress", lambda d: None), \
                mock.patch.object(app.usbroles, "which", lambda d, p, v=None: ("id-new-main", "main")), \
                mock.patch.object(app.subprocess, "Popen", lambda a, **k: started.append(a) or mock.Mock()):
            restore = {"restore": {"name": "Lexar", "day": "d1"}}
            self.assertIn("changed", app.dj_post("/api/dj/backup", restore | {"target": "id-old-main"}))
            self.assertIn("changed", app.dj_post("/api/dj/backup", restore | {"target": ""}))
            self.assertEqual(started, [])  # (nothing written on the stick chosen since)
            self.assertIsNone(app.dj_post("/api/dj/backup", restore | {"target": "id-new-main"}))
        self.assertEqual(started[0][-1], "id-new-main")
        with open(os.path.join(HERE_H, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count("post('/api/dj/backup', { restore: {"), 2)
        self.assertEqual(page.count("}, target })"), 2)  # (each restore the page sends names its stick)

    def test_one_problem_on_the_health_card_has_its_own_button(self):
        import app
        self.health({"part": "Library rows", "what": "x", "fix": "fixable", "act": "run", "where": "/a.mp3"},
                    {"part": "Library rows", "what": "x", "fix": "fixable", "act": "run", "where": "/b.mp3"})
        with mock.patch.object(app, "dj_run", lambda w, **k: None):
            self.assertIsNone(app.health_fix({"where": "/a.mp3"}))
        h = json.loads(rd(os.path.join(self.dir, "health.json")))
        self.assertEqual([i["act"] for i in h["items"]], ["wait", "run"])
        self.assertEqual(h["acts"], {"run": 1})

    def test_the_banner_button_does_the_line_it_shows_and_then_says_it_is_under_way(self):
        import app
        line = "2026-12-15 10:00 ENGINE PROBLEM: the USB's Engine library is locked"
        ran = []
        p = mock.patch.object(app, "dj_state", lambda: {"problem": app.dj_problem(rd(
            os.path.join(self.dir, "dj.log")).splitlines()) if os.path.exists(os.path.join(self.dir, "dj.log")) else ""})
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.object(app, "dj_run", lambda w, **k: ran.append(w)):
            self.assertEqual(app.problem_fix({"line": line}), "That problem isn't in the log any more.")
            with open(os.path.join(self.dir, "dj.log"), "w") as f:
                f.write("2026-12-15 09:00 started\n" + line + "\n")
            self.assertIsNone(app.problem_fix({"line": line}))
        self.assertEqual(ran, [0])
        self.assertEqual(rd(os.path.join(self.dir, ".problem-pressed")), line)
        with mock.patch.object(app, "dj_post", lambda p, b: ran.append((p, b))):
            with open(os.path.join(self.dir, "dj.log"), "a") as f:
                f.write("2026-12-15 10:01 BACKUP PROBLEM: no room on this Mac\n")
            self.assertIsNone(app.problem_fix({"line": "2026-12-15 10:01 BACKUP PROBLEM: no room on this Mac"}))
        self.assertEqual(ran[-1], ("/api/dj/backup", {"now": True}))

    def test_every_banner_on_both_pages_has_a_button_and_no_go_and_look(self):
        here = os.path.dirname(os.path.abspath(__file__))
        dj = rd(os.path.join(here, "dj.html"))
        self.assertIn("fixProblem(S.problem)", dj)
        self.assertNotIn("openCard(", dj)
        self.assertNotIn("listed in health.json", dj)
        main = rd(os.path.join(here, "index.html"))
        fn = main[main.index("function problemFix(p) {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertTrue(fn.rstrip().splitlines()[-1].lstrip().startswith("return [el('button'"), fn)  # (any line: a button)
        self.assertIn("p === CHECKING || flash ? [] : problemFix(p)", main)  # (paintSign: all but the sign-in check)
        import app  # (and every line app.problem says is plain: no log text)
        src = rd(app.__file__)
        body = src[src.index("def problem():"):src.index("# path -> (mtime")]
        for said in re.findall(r'return \(?f?"([^"]+)"', body):
            self.assertNotIn("PROBLEM", said)

    def test_a_deck_row_never_shows_the_health_line(self):
        import app
        log = ["2026-12-15 18:40 Serato on \"Lexar\": 12 crates", "2026-12-15 18:42 HEALTH PROBLEM: 2 newly broken (Serato on "
               "the USB lists a song that isn't there: Volumes/Lexar/a.mp3), see Health check on the page"]
        self.assertEqual(app.last_line(log, "Serato on", "SERATO PROBLEM"), log[0])

    def test_the_page_gets_a_plain_line_for_every_problem_it_shows(self):
        import app
        out = {"problem": "t ENGINE PROBLEM: x", "lastEngine": "t ENGINE PROBLEM: x", "lastSerato": "t Serato on X: ok",
               "fix": {"lastAiff": "t AIFF PROBLEM: a.flac"}, "backup": {"last": "t BACKUP PROBLEM: y"}}
        self.assertEqual(set(app.plains(out)), {"t ENGINE PROBLEM: x", "t AIFF PROBLEM: a.flac", "t BACKUP PROBLEM: y"})

if __name__ == "__main__":
    unittest.main()
