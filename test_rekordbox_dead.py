"""rekordbox on the Mac: rows left behind when a song moved, was renamed or became another kind of file are joined to
the song (rekordbox.py left_behind/merge), and rows whose file is nowhere are listed for the page's Clear (dj.py
dead/clear_dead). A scratch master.db in a temp folder only, never the real one."""
import json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dj  # noqa: E402
import test_handmade as hand  # noqa: E402
song = hand.song


class DeadRows(hand.RekordboxMacHand):  # (its scratch library; only the tests below run here: load_tests)

    def write(self, rels, renamed=None, forget=(), running=lambda: 0, **more):
        lists = [["All songs", rels]]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [song(r, self.g.get(r, "House")) | {"length": 100} for r in rels], "lists": lists,
               "renamed": renamed or {}, "dead": os.path.join(self.dir, dj.DEAD), "forget": list(forget)} | more
        said = self.rb.sync(self.db, job, self.models, running, self.file)
        self.db.session.expire_all()
        return said

    def old_row(self, rel, at=None, **kw):
        """A row as rekordbox keeps one for a file that isn't there any more (made while it was, then moved aside
        into the temp folder: pyrekordbox adds only a file that is there)."""
        p = os.path.join(at or self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"\xff\xfb\x00" * 10)
        c = self.db.add_content(p, Title=os.path.splitext(os.path.basename(rel))[0], **kw)
        self.db.commit()
        os.makedirs(os.path.join(self.tmp, "aside"), exist_ok=True)
        os.replace(p, os.path.join(self.tmp, "aside", str(c.ID)))
        return c

    def grid(self, c, first, changed=1, bpm=120.0):
        """A beat grid for the row (its ANLZ file in a scratch share folder), and rekordbox's count of changes to it."""
        import numpy as np, anlz
        from unittest import mock
        share = os.path.join(self.tmp, "share")
        if os.environ.get("REKORDBOX_SHARE") != share:
            env = mock.patch.dict(os.environ, {"REKORDBOX_SHARE": share})
            env.start()
            self.addCleanup(env.stop)
        G = {"bpm": bpm, "first": first, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}
        dat, _ = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/" + str(c.ID))
        os.makedirs(os.path.join(share, str(c.ID)), exist_ok=True)
        with open(os.path.join(share, str(c.ID), "ANLZ0000.DAT"), "wb") as f:
            f.write(dat)
        c.AnalysisDataPath, c.AnalysisUpdated = f"/{c.ID}/ANLZ0000.DAT", changed
        self.db.commit()

    def facts(self):
        with open(os.path.join(self.dir, self.rb.twins.FACTS)) as f:
            return json.load(f)

    def cue(self, c, kind, ms, comment=""):
        self.db.session.add(self.models.DjmdCue(
            ID=str(self.db.generate_unused_id(self.models.DjmdCue)), ContentID=c.ID, ContentUUID=c.UUID, InMsec=ms,
            InFrame=ms * 150 // 1000, OutMsec=-1, OutFrame=0, Kind=kind, Comment=comment, Color=-1,
            ColorTableIndex=0, rb_local_deleted=0))
        self.db.commit()

    def cues_of(self, cid):
        return sorted((r.Kind, r.InMsec, r.Comment) for r in self.db.query(self.models.DjmdCue).filter_by(ContentID=cid))

    def mine(self, *ids):
        p = self.db.get_playlist(Name="Mine", ParentID="root").first() or self.db.create_playlist("Mine")
        for i in ids:
            self.db.add_to_playlist(p, i)
        self.db.commit()
        return p

    def test_a_row_left_behind_by_a_conversion_joins_the_songs_own_row(self):
        self.write(["a.mp3", "b.mp3"])
        live = self.cid("a.mp3")
        dead = self.old_row("a.wav", Rating=3, DJPlayCount="2")
        self.cue(dead, 2, 30000, "Vocal")       # hot cue B: the live row's pad is empty
        self.cue(dead, 1, 1000, "1.1 Bars")     # The Crate's own smart cue: made again, never carried
        self.cue(dead, 0, 45000, "")            # a memory cue
        self.cue(self.db.get_content(ID=live), 1, 1000, "1.1 Bars")
        self.mine(self.cid("b.mp3"), dead.ID)   # his own list: the old row second
        dead_id = dead.ID
        said = self.write(["a.mp3", "b.mp3"], {os.path.join(self.src, "a.wav"): os.path.join(self.src, "a.mp3")})
        self.assertIn("1 old row joined to its song", said)
        self.assertIsNone(self.db.get_content(ID=dead_id))
        self.assertEqual(self.members("Mine", "root"), ["b.mp3", "a.mp3"])  # its place in his list kept
        self.assertEqual(self.cues_of(live), [(0, 45000, ""), (1, 1000, "1.1 Bars"), (2, 30000, "Vocal")])
        c = self.db.get_content(ID=live)
        self.assertEqual((c.Rating, str(c.DJPlayCount)), (3, "2"))
        self.assertEqual(dj.dead_rows(self.dir), [])
        self.assertTrue(os.listdir(os.path.join(self.dir, "dj-backups")))  # backed up first
        self.assertEqual(self.write(["a.mp3", "b.mp3"]), "")  # done: nothing left to do

    def order(self, *rels):
        """You drag the songs of the list into this order in rekordbox."""
        p = self.db.get_playlist(Name="All songs").first()
        for j, r in enumerate(rels, 1):
            sp = next(x for x in p.Songs if os.path.basename(x.Content.FolderPath) == r)
            self.db.move_song_in_playlist(p, sp, j)
        self.db.commit()

    def test_an_order_you_make_in_rekordbox_stays_with_new_songs_at_the_end(self):
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.order("c.mp3", "a.mp3", "d.mp3", "b.mp3")
        self.write(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
        self.assertEqual(self.members("All songs"), ["c.mp3", "a.mp3", "d.mp3", "b.mp3"])
        self.order("d.mp3", "c.mp3", "b.mp3", "a.mp3")  # (again, and two new songs come in with the same run)
        self.put("x.mp3", 12, where=self.src)
        self.put("y.mp3", 13, where=self.src)
        for _ in range(2):
            self.write(["x.mp3", "a.mp3", "b.mp3", "y.mp3", "c.mp3", "d.mp3"])
            self.assertEqual(self.members("All songs"), ["d.mp3", "c.mp3", "b.mp3", "a.mp3", "x.mp3", "y.mp3"])

    def test_a_list_both_rows_are_in_keeps_the_song_once(self):
        self.write(["a.mp3"])
        dead = self.old_row("a.flac")
        self.mine(self.cid("a.mp3"), dead.ID)
        self.write(["a.mp3"], {os.path.join(self.src, "a.flac"): os.path.join(self.src, "a.mp3")})
        p = self.db.get_playlist(Name="Mine", ParentID="root").first()
        self.assertEqual([(sp.TrackNo, os.path.basename(sp.Content.FolderPath)) for sp in p.Songs], [(1, "a.mp3")])

    def test_a_row_whose_file_has_no_row_is_pointed_at_it(self):
        dead = self.old_row("From Soulseek/c.flac", Rating=5)
        self.cue(dead, 3, 2000, "Drop")
        self.mine(dead.ID)
        was = dead.ID
        renamed = {os.path.join(self.src, "From Soulseek/c.flac"): os.path.join(self.src, "c.flac"),
                   os.path.join(self.src, "c.flac"): os.path.join(self.src, "c.mp3")}  # (followed step by step)
        self.write(["c.mp3"], renamed)
        c = self.db.get_content(ID=was)
        self.assertEqual((c.FolderPath, c.Rating, c.FileType), (os.path.join(self.src, "c.mp3"), 5, 1))
        self.assertEqual(self.cues_of(was), [(3, 2000, "Drop")])
        self.assertEqual(self.members("Mine", "root"), ["c.mp3"])
        self.assertEqual(len(self.db.get_content().all()), 1)  # no second row added

    def test_moved_in_finder_found_by_name_and_size(self):
        dead = self.old_row("Old folder/d.mp3")
        dead.FileSize = os.path.getsize(os.path.join(self.src, "d.mp3"))
        self.db.commit()
        self.write(["d.mp3"])
        self.assertEqual(self.db.get_content(ID=dead.ID).FolderPath, os.path.join(self.src, "d.mp3"))

    def test_another_kind_of_file_found_by_its_length(self):
        far = self.old_row("b.wav", Length=300)         # another song of that name: too long
        near = self.old_row("c.wav", Length=101)
        self.write(["b.mp3", "c.mp3"])
        self.assertEqual(self.db.get_content(ID=near.ID).FolderPath, os.path.join(self.src, "c.mp3"))
        self.assertEqual(self.db.get_content(ID=far.ID).FolderPath, os.path.join(self.src, "b.wav"))
        listed = [r["title"] for r in dj.dead_rows(self.dir)]
        self.assertEqual(listed, ["b"])

    def test_another_kind_of_file_in_another_folder_is_not_taken_for_it(self):
        self.put("e.mp3", 11, where=self.src)
        other = self.old_row("Other folder/e.wav", Length=100)  # a song of that name elsewhere, not on any record
        self.cue(other, 1, 5000, "His")
        self.write(["e.mp3"])
        self.assertEqual(self.db.get_content(ID=other.ID).FolderPath, os.path.join(self.src, "Other folder/e.wav"))
        self.assertEqual(self.cues_of(self.cid("e.mp3")), [])
        self.assertEqual([r["title"] for r in dj.dead_rows(self.dir)], ["e"])

    def test_a_twin_and_a_row_left_behind_in_one_run(self):
        self.put("a (2).mp3", 11, where=self.src)
        self.put("f.mp3", 12, where=self.src)
        self.write(["a.mp3", "a (2).mp3", "f.mp3"])
        twin, live = self.cid("a (2).mp3"), self.cid("a.mp3")
        os.replace(os.path.join(self.src, "a (2).mp3"), os.path.join(self.tmp, "a2"))
        dead = self.old_row("f.wav")
        self.cue(dead, 1, 3000, "Mine")
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [song(r, "House") | {"length": 100} for r in ("a.mp3", "f.mp3")],
               "lists": [["All songs", ["a.mp3", "f.mp3"]]], "dead": os.path.join(self.dir, dj.DEAD),
               "renamed": {os.path.join(self.src, "f.wav"): os.path.join(self.src, "f.mp3")},
               "forget": [os.path.join(self.src, "a (2).mp3")],
               "handover": {os.path.join(self.src, "a (2).mp3"): os.path.join(self.src, "a.mp3")},
               "twins": [os.path.join(self.src, "a (2).mp3")]}  # (as dj.py sends it: a twin, not a leftover)
        said = self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIn("1 old row joined to its song", said)
        self.assertIsNone(self.db.get_content(ID=twin))
        self.assertIsNotNone(self.db.get_content(ID=live))
        self.assertEqual(self.cues_of(self.cid("f.mp3")), [(1, 3000, "Mine")])

    def test_undo_of_a_merge_gives_the_copys_new_row_back_what_its_old_row_held(self):
        self.put("a (2).mp3", 11, where=self.src)
        self.write(["a.mp3", "a (2).mp3"])
        twin, live = self.cid("a (2).mp3"), self.cid("a.mp3")
        self.db.get_content(ID=twin).Rating = 4
        self.db.commit()
        both, solo = self.mine(live, twin), self.db.create_playlist("Solo")
        self.db.add_to_playlist(solo, twin)
        self.db.commit()
        path, aside = os.path.join(self.src, "a (2).mp3"), os.path.join(self.tmp, "a2")
        os.replace(path, aside)
        job = {"dir": self.dir, "forget": [path], "handover": {path: os.path.join(self.src, "a.mp3")}, "twins": [path]}
        self.write(["a.mp3"], **job)
        self.assertIsNone(self.db.get_content(ID=twin))
        self.assertEqual(self.db.get_content(ID=live).Rating, 4)  # (it took the rating while the copy is away)
        os.replace(aside, path)  # (his Undo: the file back from the Trash, twins.back)
        dj.revive(self.dir, path)
        self.write(["a.mp3", "a (2).mp3"], dir=self.dir, revive=dj.reviving(self.dir))
        new = self.db.get_content(FolderPath=path).one()
        self.assertEqual(new.Rating, 4)
        self.assertIn(self.db.get_content(ID=live).Rating, (None, 0))  # (given back)
        in_list = lambda pl: sorted(str(sp.ContentID) for sp in self.db.get_playlist(ID=pl).Songs)
        self.assertEqual(in_list(solo.ID), [str(new.ID)])  # (the place that moved over, moved back)
        self.assertEqual(in_list(both.ID), sorted([str(live), str(new.ID)]))  # (the one dropped, put back)
        self.assertEqual(dj.reviving(self.dir), [])  # (done once)

    def merged_then_sync_undo(self, **more):
        """A twin merged in a sync (its file in the Trash), then that sync's Undo (Sync history): the merge stays."""
        import safesync, sqlite3, tempfile
        from unittest import mock
        self.put("a (2).mp3", 11, where=self.src)
        self.write(["a.mp3", "a (2).mp3"])
        twin, live = self.cid("a (2).mp3"), self.cid("a.mp3")
        self.db.get_content(ID=twin).Rating = 4
        self.db.commit()
        both, solo = self.mine(live, twin), self.db.create_playlist("Solo")
        self.db.add_to_playlist(solo, twin)
        self.db.commit()
        both, solo = str(both.ID), str(solo.ID)
        path, trash = os.path.join(self.src, "a (2).mp3"), os.path.join(self.tmp, ".Trash", "a (2).mp3")
        os.makedirs(os.path.dirname(trash))
        os.replace(path, trash)
        vols = tempfile.mkdtemp(dir=self.tmp)
        for p in (mock.patch.dict(os.environ, {"REKORDBOX_DB": self.file, "CRATE_SAFESYNC_IN": "1"}),
                  mock.patch.object(safesync, "apps_open", lambda: [])):
            p.start()
            self.addCleanup(p.stop)
        mark = safesync.begin(self.dir, vols)
        self.write(["a.mp3"], dir=self.dir, forget=[path], handover={path: os.path.join(self.src, "a.mp3")},
                   twins=[path], **more)
        sid = safesync.end(self.dir, mark, vols)
        self.assertIsNone(self.db.get_content(ID=twin))
        self.db.session.close()
        self.assertEqual(safesync.undo(self.dir, sid, vols)[0], "")
        self.db.session.expire_all()
        con = sqlite3.connect(self.file)
        try:
            rows = con.execute("SELECT ID, FolderPath FROM djmdContent").fetchall()
            places = con.execute("SELECT PlaylistID, ContentID FROM djmdSongPlaylist").fetchall()
            lost = con.execute("SELECT count(*) FROM djmdSongPlaylist WHERE ContentID NOT IN "
                               "(SELECT ID FROM djmdContent)").fetchone()[0]
        finally:
            con.close()
        self.assertEqual([i for i, fp in rows if fp == path], [])  # (no row at the file in the Trash)
        self.assertEqual([i for i, fp in rows if os.path.basename(fp or "").startswith("a")], [str(live)])  # once
        self.assertEqual(sorted(c for pl, c in places if pl == solo), [str(live)])  # (the place it took)
        self.assertEqual(sorted(c for pl, c in places if pl == both), [str(live)])  # (listed once)
        self.assertEqual(lost, 0)
        self.assertEqual(self.db.get_content(ID=live).Rating, 4)  # (what it took from the copy that went)
        return safesync.history(self.dir)

    def test_a_merge_in_the_duplicates_list_stays_after_sync_undo(self):
        path = os.path.join(self.src, "a (2).mp3")
        rows = self.merged_then_sync_undo(sure=[path])  # (his Yes in Duplicates: twins.sure)
        self.assertTrue(rows[0].get("undone"))

    def test_an_automatic_twin_merge_stays_after_sync_undo(self):
        rows = self.merged_then_sync_undo()
        self.assertTrue(rows[0].get("undone"))

    def test_undo_of_a_merge_keeps_an_analysis_rekordbox_made_of_the_copys_new_row_since(self):
        self.put("a (2).mp3", 11, where=self.src)
        self.write(["a.mp3", "a (2).mp3"])
        twin = self.cid("a (2).mp3")
        self.grid(self.db.get_content(ID=twin), 0.1, changed=0)  # (its old analysis, rekordbox's own)
        self.db.get_content(ID=twin).Rating = 4
        self.db.commit()
        path, aside = os.path.join(self.src, "a (2).mp3"), os.path.join(self.tmp, "a2")
        os.replace(path, aside)
        job = {"dir": self.dir, "forget": [path], "handover": {path: os.path.join(self.src, "a.mp3")}, "twins": [path], "sure": [path]}
        self.write(["a.mp3"], **job)
        os.replace(aside, path)  # (his Undo)
        dj.revive(self.dir, path)
        self.write(["a.mp3", "a (2).mp3"], dir=self.dir)  # (its new row, before its tomb is read)
        new = self.db.get_content(FolderPath=path).one()
        self.grid(new, 0.3, bpm=126.0)  # (rekordbox analysed it again meanwhile)
        mine = new.AnalysisDataPath
        self.write(["a.mp3", "a (2).mp3"], dir=self.dir, revive=dj.reviving(self.dir))
        new = self.db.get_content(FolderPath=path).one()
        self.assertEqual(new.AnalysisDataPath, mine)  # (the newer analysis stays)
        self.assertEqual(new.Rating, 4)  # (the rest comes back)
        self.assertEqual(dj.reviving(self.dir), [])

    def test_his_cues_named_like_smart_cues_come_along(self):
        self.put("g.mp3", 11, where=self.src)
        self.write(["g.mp3"])
        live = self.cid("g.mp3")
        dead = self.old_row("g.flac")
        self.cue(dead, 1, 2000, "Drop")         # his own, on a part name The Crate also uses
        self.cue(dead, 0, 9000, "Intro")
        self.write(["g.mp3"], {os.path.join(self.src, "g.flac"): os.path.join(self.src, "g.mp3")})
        self.assertEqual(self.cues_of(live), [(0, 9000, "Intro"), (1, 2000, "Drop")])

    def test_a_hot_cue_whose_pad_is_taken_goes_to_a_free_pad_or_memory(self):
        self.put("h.mp3", 11, where=self.src)
        self.write(["h.mp3"])
        live = self.db.get_content(ID=self.cid("h.mp3"))
        for kind, ms in ((1, 1000), (2, 2000)):
            self.cue(live, kind, ms, "1.1 Bars" if kind == 1 else "Drop 1")  # smart cues on pads A and B
        dead = self.old_row("h.flac")
        self.cue(dead, 1, 1000, "1.1 Bars")     # the same cue at the same time: not twice
        self.cue(dead, 2, 40000, "Vocal")       # his, on pad B: goes to the next free pad (C)
        self.cue(dead, 3, 50000, "Drop 1")      # a name the song's row has elsewhere: a memory cue at its time
        self.write(["h.mp3"], {os.path.join(self.src, "h.flac"): os.path.join(self.src, "h.mp3")})
        self.assertEqual(self.cues_of(live.ID), [(0, 50000, "Drop 1"), (1, 1000, "1.1 Bars"), (2, 2000, "Drop 1"),
                                                 (3, 40000, "Vocal")])

    def _old_and_new(self, name, **more):
        """k.flac (gone, its row left) and k.mp3 (the song's row), each with its own grid 200 ms apart, a cue of his
        on the old row; a.mp3 and b.mp3 analysed too."""
        self.put(name + ".mp3", 11, where=self.src)
        self.write(["a.mp3", "b.mp3", name + ".mp3"])
        for r in ("a.mp3", "b.mp3"):
            self.grid(self.db.get_content(ID=self.cid(r)), 0.5)
        live = self.db.get_content(ID=self.cid(name + ".mp3"))
        self.grid(live, 0.3)
        dead = self.old_row(name + ".flac")
        self.grid(dead, 0.1)
        self.cue(dead, 1, 2000, "Mine")
        said = self.write(["a.mp3", "b.mp3", name + ".mp3"], {os.path.join(self.src, name + ".flac"):
                                                              os.path.join(self.src, name + ".mp3")},
                          **({"dir": self.dir, "facts": os.path.join(self.dir, self.rb.twins.FACTS)} | more))
        return dead, live, said

    def test_an_old_rows_other_grid_is_kept_whole_and_the_song_keeps_its_own(self):
        import gridedit, hashlib
        share = os.path.join(self.tmp, "share")
        dead, live, said = self._old_and_new("k")
        dat = self.bytes(share, str(dead.ID), "ANLZ0000.DAT")  # (what the old row had)
        self.assertIsNone(self.db.get_content(ID=dead.ID))
        self.assertEqual(self.cues_of(live.ID), [(1, 2000, "Mine")])  # (the same sound: both files lead alike)
        self.assertFalse(os.path.exists(os.path.join(self.dir, gridedit.EDITS)))  # the song's own grid plays
        self.assertIn("1 old row joined", said)
        self.assertIn("1 older beat grid kept", said)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual((e["rel"], e["from"], e["bpm"], round(e["ms"])), ("k.mp3", os.path.join(self.src, "k.flac"),
                                                                           120.0, 131))
        self.assertEqual(self.bytes(self.dir, e["kept"], "ANLZ0000.DAT"), dat)  # byte for byte
        self.assertEqual(e["files"]["ANLZ0000.DAT"], hashlib.sha256(dat).hexdigest())
        # its ⋯ menu: Use it puts it on the song (as if set on the page); Undo and Reset bring the song's own back
        self.assertTrue(gridedit.older(self.dir, "k.mp3"))
        gridedit.use_older(self.dir, "k.mp3", was=(120.0, 331.0))
        self.assertEqual(round(gridedit.load(self.dir)["k.mp3"]["ms"]), 131)
        self.assertIsNone(gridedit.older(self.dir, "k.mp3"))  # (on it now: no line)
        gridedit.undo(self.dir, "k.mp3")
        self.assertEqual(round(gridedit.load(self.dir)["k.mp3"]["ms"]), 331)
        gridedit.use_older(self.dir, "k.mp3", was=(120.0, 331.0))
        gridedit.reset(self.dir, "k.mp3")
        self.assertEqual(round(gridedit.load(self.dir)["k.mp3"]["ms"]), 331)
        gridedit._keep(self.dir, gridedit.history(self.dir) + [{"rel": "x", "why": "you"}] * (gridedit.KEEP + 5))
        self.assertTrue(gridedit.older(self.dir, "k.mp3"))  # never trimmed

    def test_use_it_and_reset_on_a_song_that_had_no_grid(self):
        import gridedit
        gridedit.keep_older(self.dir, [{"rel": "n.mp3", "why": "older", "bpm": 124.0, "ms": 90.0, "from": "x"}])
        gridedit.use_older(self.dir, "n.mp3", was=None)
        self.assertEqual(gridedit.load(self.dir)["n.mp3"]["bpm"], 124.0)
        self.assertEqual(gridedit.reset(self.dir, "n.mp3"), {})
        self.assertNotIn("n.mp3", gridedit.load(self.dir))

    def test_every_old_grid_dropped_is_kept_byte_for_byte(self):
        import gridedit, hashlib
        for i in range(3):
            self.put(f"s{i}.mp3", 11, where=self.src)
        self.write([f"s{i}.mp3" for i in range(3)])
        before, pairs = {}, {}
        share = os.path.join(self.tmp, "share")
        for i in range(3):
            self.grid(self.db.get_content(ID=self.cid(f"s{i}.mp3")), 0.3)
            d = self.old_row(f"s{i}.wav")
            self.grid(d, 0.1 + i / 10, bpm=120.0 + i)
            before[str(d.ID)] = self.bytes(share, str(d.ID), "ANLZ0000.DAT")
            pairs[os.path.join(self.src, f"s{i}.wav")] = os.path.join(self.src, f"s{i}.mp3")
        self.write([f"s{i}.mp3" for i in range(3)], pairs, dir=self.dir)
        kept = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual(len(kept), 3)
        for r in kept:
            got = self.bytes(self.dir, r["kept"], "ANLZ0000.DAT")
            self.assertEqual(got, before.pop(r["row"]))
            self.assertEqual(r["files"]["ANLZ0000.DAT"], hashlib.sha256(got).hexdigest())

    def test_with_nowhere_to_keep_its_grid_an_old_row_stays_beside_the_song(self):
        dead, live, said = self._old_and_new("q", dir=None, facts=os.path.join(self.dir, self.rb.twins.FACTS))
        self.assertEqual(self.db.get_content(ID=dead.ID).FolderPath, os.path.join(self.src, "q.flac"))
        self.assertEqual(self.cues_of(dead.ID), [(1, 2000, "Mine")])
        self.assertEqual(dj.dead_rows(self.dir), [])  # not listed for Clear either
        self.assertIn(os.path.join(self.src, "q.flac"), self.facts()["apart"])  # health.py: his to settle
        self.assertIn("1 old row left beside", said)

    def test_an_old_row_in_a_hot_cue_bank_list_stays_beside_the_song(self):
        self.put("u.mp3", 11, where=self.src)
        self.write(["u.mp3"])
        dead = self.old_row("u.flac")
        self.bank(dead)
        said = self.write(["u.mp3"], {os.path.join(self.src, "u.flac"): os.path.join(self.src, "u.mp3")},
                          dir=self.dir, facts=os.path.join(self.dir, self.rb.twins.FACTS))
        self.assertIsNotNone(self.db.get_content(ID=dead.ID))
        self.assertIn("bank list", self.facts()["apart"][os.path.join(self.src, "u.flac")])
        self.assertEqual(dj.dead_rows(self.dir), [])

    @staticmethod
    def bytes(*p):
        with open(os.path.join(*p), "rb") as f:
            return f.read()

    def bank(self, c):
        m = self.models
        b = m.DjmdHotCueBanklist(ID=str(self.db.generate_unused_id(m.DjmdHotCueBanklist)), Name="Bank", Seq=1,
                                 ParentID="root", Attribute=0, rb_local_deleted=0)
        self.db.session.add(b)
        self.db.session.add(m.DjmdSongHotCueBanklist(
            ID=str(self.db.generate_unused_id(m.DjmdSongHotCueBanklist)), HotCueBanklistID=b.ID, ContentID=c.ID,
            TrackNo=1, InMsec=1000, OutMsec=-1, rb_local_deleted=0))
        self.db.commit()

    def lame(self, rel):
        """An MP3 as LAME makes one (its tag in the Info header): rekordbox plays it 48 ms late (beats.lead)."""
        p = os.path.join(self.src, rel)
        with open(p, "wb") as f:
            f.write(b"\xff\xfb\x90\x00" + b"\x00" * 32 + b"Info" + b"\x00" * 116 + b"LAME3.100" + b"\x00" * 9000)
        return p

    def test_a_cue_of_his_lands_on_the_same_sound_in_the_new_file(self):
        import beats
        self.put("w.mp3", 11, where=self.src)
        p = self.lame("w.mp3")
        self.write(["w.mp3"])
        live = self.cid("w.mp3")
        dead = self.old_row("w.aiff")  # (no lead of its own)
        self.cue(dead, 2, 30000, "Vocal")
        self.write(["w.mp3"], {os.path.join(self.src, "w.aiff"): p})
        [(kind, ms, name)] = self.cues_of(live)
        self.assertLessEqual(abs((ms - 1000 * beats.lead(p)) - 30000), 5)  # the same spot in the sound
        self.assertEqual(ms, 30048)

    def test_two_old_rows_of_a_song_with_no_row_time_the_join_on_the_songs_own_file(self):
        """v.flac and v.wav both became v.aiff (the same clock), which has no row: one old row moves onto it, the
        other joins it, timed and its grid kept under the song's own file."""
        import gridedit
        rows = [self.old_row("v.flac"), self.old_row("v.wav")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        self.put("v.aiff", 11, where=self.src)
        p = os.path.join(self.src, "v.aiff")
        self.write(["v.aiff"], {os.path.join(self.src, "v.flac"): p, os.path.join(self.src, "v.wav"): p},
                   dir=self.dir)
        [c] = [c for c in rows if self.db.get_content(ID=c.ID) is not None]
        self.assertEqual(c.FolderPath, p)
        self.assertEqual(sorted(r[1] for r in self.cues_of(c.ID)), [10000, 30000])
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual(e["rel"], "v.aiff")

    def test_an_old_row_never_joins_one_that_came_from_a_file_on_another_clock(self):
        """v.wav and v.aiff both became v.mp3 (LAME, 48 ms lead), which has no row: the row moved onto it still
        has its cues on the WAV's clock, so the other old row can't be lined up with it surely: both stay."""
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        self.write(["v.mp3"], {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p},
                   dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])
        # (the next run finds the moved row at the song's place, its cues still on the WAV's clock: still apart)
        self.write(["v.mp3"], {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p},
                   dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])

    def test_a_row_left_alone_because_rekordbox_is_open_never_keeps_a_clock(self):
        """rekordbox open: the row never moves, so nothing is written down about its clock (clock-off.json), and a
        later run works it out afresh (Codex). Once the move is in, it is kept."""
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        moved = {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p}
        offs = os.path.join(self.dir, self.rb.CLOCK_OFF)
        self.assertIn("rekordbox is open", self.write(["v.mp3"], moved, dir=self.dir, running=lambda: 1))
        self.assertFalse(os.path.exists(offs))
        self.write(["v.mp3"], moved, dir=self.dir)
        with open(offs) as f:
            self.assertEqual(len(json.load(f)), 1)

    def test_a_clock_kept_after_the_move_is_in_survives_a_failed_write(self):
        """The move is in rekordbox's library but clock-off.json can't be written after it (the app folder full):
        the row's clock, noted before the commit, still keeps the other old row from joining it on the next run
        (Codex)."""
        from unittest import mock
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        moved = {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p}
        offs = os.path.join(self.dir, self.rb.CLOCK_OFF)
        real = os.replace

        def full(a, b):
            if b == offs:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(self.rb.os, "replace", full):
            with self.assertRaises(OSError):
                self.write(["v.mp3"], moved, dir=self.dir)
        self.assertTrue(any(self.db.get_content(ID=c.ID).FolderPath == p for c in rows))  # (the move is in)
        self.assertFalse(os.path.exists(offs))
        self.write(["v.mp3"], moved, dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])
        with open(offs) as f:
            self.assertEqual(len(json.load(f)), 1)
        self.assertFalse(os.path.exists(offs + self.rb.PENDING))

    def test_a_clock_still_pending_survives_another_move_and_a_failed_write(self):
        """clock-off.json can't be written two runs running, the second staging another song's move: the first
        move's clock, still only in the pending note, is carried with it, so the old row never joins on the new
        file's clock (Codex)."""
        from unittest import mock
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        moved = {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p}
        offs = os.path.join(self.dir, self.rb.CLOCK_OFF)
        real = os.replace

        def full(a, b):
            if b == offs:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(self.rb.os, "replace", full):
            with self.assertRaises(OSError):
                self.write(["v.mp3"], moved, dir=self.dir)
        w = self.old_row("w.wav")
        self.cue(w, 0, 20000, "Mine w")
        self.grid(w, 0.2)
        q = self.lame("w.mp3")
        more = {**moved, os.path.join(self.src, "w.wav"): q}
        with mock.patch.object(self.rb.os, "replace", full):
            with self.assertRaises(OSError):
                self.write(["v.mp3", "w.mp3"], more, dir=self.dir)
        self.assertEqual(self.db.get_content(ID=w.ID).FolderPath, q)  # (that move is in too)
        self.write(["v.mp3", "w.mp3"], more, dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])
        with open(offs) as f:
            self.assertEqual(len(json.load(f)), 2)
        self.assertFalse(os.path.exists(offs + self.rb.PENDING))

    def test_a_pending_clock_that_cant_be_read_is_kept_and_nothing_joins(self):
        """The pending note of a move whose clock-off.json couldn't be written can't be read on the next run: it
        stays as it is, and no old row joins on a clock that may be another file's; once it reads, it is settled
        (Codex)."""
        from unittest import mock
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        moved = {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p}
        offs = os.path.join(self.dir, self.rb.CLOCK_OFF)
        real = os.replace

        def full(a, b):
            if b == offs:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(self.rb.os, "replace", full):
            with self.assertRaises(OSError):
                self.write(["v.mp3"], moved, dir=self.dir)
        with open(offs + self.rb.PENDING) as f:
            note = f.read()
        real_open = open

        def busy(f, *a, **k):
            if f == offs + self.rb.PENDING and not (a and "w" in a[0]):
                raise OSError(5, "Input/output error")
            return real_open(f, *a, **k)
        with mock.patch.object(self.rb, "open", busy, create=True):
            self.write(["v.mp3"], moved, dir=self.dir)
        with open(offs + self.rb.PENDING) as f:
            self.assertEqual(f.read(), note)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])
        self.write(["v.mp3"], moved, dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        with open(offs) as f:
            self.assertEqual(len(json.load(f)), 1)
        self.assertFalse(os.path.exists(offs + self.rb.PENDING))

    def test_no_row_is_renamed_while_a_pending_clock_cant_be_read(self):
        """A row whose clock is only in a pending note that can't be read now isn't renamed (same kind of file, no
        new clock): moved, the note's place for it would no longer match and its clock would be lost (Codex)."""
        from unittest import mock
        rows = [self.old_row("v.wav"), self.old_row("v.aiff")]
        for c, at in zip(rows, (10000, 30000)):
            self.cue(c, 0, at, f"Mine {at}")
        self.grid(rows[0], 0.1)
        self.grid(rows[1], 0.3)
        p = self.lame("v.mp3")
        moved = {os.path.join(self.src, "v.wav"): p, os.path.join(self.src, "v.aiff"): p}
        offs = os.path.join(self.dir, self.rb.CLOCK_OFF)
        real = os.replace

        def full(a, b):
            if b == offs:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(self.rb.os, "replace", full):
            with self.assertRaises(OSError):
                self.write(["v.mp3"], moved, dir=self.dir)
        live = next(c.ID for c in rows if self.db.get_content(ID=c.ID).FolderPath == p)
        q = os.path.join(self.src, "v2.mp3")
        os.replace(p, q)  # (renamed in Finder)
        more = {**{k: q for k in moved}, p: q}
        real_open = open

        def busy(f, *a, **k):
            if f == offs + self.rb.PENDING and not (a and "w" in a[0]):
                raise OSError(5, "Input/output error")
            return real_open(f, *a, **k)
        with mock.patch.object(self.rb, "open", busy, create=True):
            try:
                self.write(["v2.mp3"], more, dir=self.dir)
            except OSError:
                pass
        self.assertEqual(self.db.get_content(ID=live).FolderPath, p)  # (not moved while the note can't be read)
        self.write(["v2.mp3"], more, dir=self.dir)
        self.assertEqual(self.db.get_content(ID=live).FolderPath, q)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is not None for c in rows))
        self.assertEqual(sorted(r[1] for c in rows for r in self.cues_of(c.ID)), [10000, 30000])
        with open(offs) as f:
            self.assertEqual(list(json.load(f)), [str(live)])
        self.assertFalse(os.path.exists(offs + self.rb.PENDING))

    def test_a_measured_start_kept_under_a_decomposed_name_still_counts(self):
        """mp3-clock.json keeps "Café.mp3" as macOS spells it (decomposed): the song's measured start (0 ms) still
        stands over its tag's 48 ms."""
        import mp3clock, unicodedata
        self.put("Café.mp3", 11, where=self.src)
        p = self.lame("Café.mp3")
        st = os.stat(p)
        with open(os.path.join(self.dir, mp3clock.FILE), "w") as fh:
            json.dump({unicodedata.normalize("NFD", "Café.mp3"): {"size": st.st_size, "mtime": int(st.st_mtime),
                                                                  "off": 0.0, "d": 0, "rate": 44100}}, fh)
        self.write(["Café.mp3"])
        live = self.cid("Café.mp3")
        dead = self.old_row("Café.aiff")
        self.cue(dead, 2, 30000, "Vocal")
        self.write(["Café.mp3"], {os.path.join(self.src, "Café.aiff"): p}, dir=self.dir)
        self.assertEqual([c[1] for c in self.cues_of(live)], [30000])

    def test_a_measured_mp3_start_stands_over_its_tag(self):
        """rekordbox cut this LAME MP3's delay itself (mp3-clock.json measured 0 ms): a cue from the AIFF lands
        with no shift, not the tag's 48 ms."""
        import json, mp3clock
        self.put("w.mp3", 11, where=self.src)
        p = self.lame("w.mp3")
        st = os.stat(p)
        with open(os.path.join(self.dir, mp3clock.FILE), "w") as fh:
            json.dump({"w.mp3": {"size": st.st_size, "mtime": int(st.st_mtime), "off": 0.0, "d": 0, "rate": 44100}},
                      fh)
        self.write(["w.mp3"])
        live = self.cid("w.mp3")
        dead = self.old_row("w.aiff")
        self.cue(dead, 2, 30000, "Vocal")
        self.write(["w.mp3"], {os.path.join(self.src, "w.aiff"): p}, dir=self.dir)
        self.assertEqual([c[1] for c in self.cues_of(live)], [30000])

    def test_an_mp3_it_cant_read_is_no_known_start(self):
        """beats.lead() calls a file it can't open one with no lead: here that is an unknown start, the row apart."""
        self.put("u.mp3", 11, where=self.src)
        p = self.lame("u.mp3")
        self.write(["u.mp3"])
        live = self.cid("u.mp3")
        dead = self.old_row("u.aiff")
        self.cue(dead, 2, 30000, "Vocal")
        os.chmod(p, 0)
        try:
            self.write(["u.mp3"], {os.path.join(self.src, "u.aiff"): p}, dir=self.dir)
        finally:
            os.chmod(p, 0o644)
        self.assertIsNotNone(self.db.get_content(ID=dead.ID))
        self.assertEqual(self.cues_of(live), [])

    def test_a_saved_loop_on_the_start_pad_is_never_left_behind(self):
        """A 1.1 Bars he made a loop of is his, on the old grid's downbeat or not: it comes along."""
        self.put("lp.mp3", 11, where=self.src)
        self.write(["lp.mp3"])
        live = self.db.get_content(ID=self.cid("lp.mp3"))
        self.cue(live, 1, 300, "1.1 Bars")
        dead = self.old_row("lp.flac")
        self.grid(dead, 0.8)  # (its first downbeat: 831 ms)
        self.cue(dead, 1, 831, "1.1Bars")
        r = self.db.query(self.models.DjmdCue).filter_by(ContentID=dead.ID).one()
        r.OutMsec, r.OutFrame = 2831, 2831 * 150 // 1000
        self.db.commit()
        self.write(["lp.mp3"], {os.path.join(self.src, "lp.flac"): os.path.join(self.src, "lp.mp3")}, dir=self.dir)
        self.assertEqual(self.cues_of(live.ID), [(1, 300, "1.1 Bars"), (2, 831, "1.1Bars")])

    def test_a_kept_analysis_is_never_written_over_by_a_later_join(self):
        """The same row joined again (a backup put back, a rebuilt library reusing its number) with other analysis
        files: the first history entry's files stay exactly as they were."""
        import types, rekordbox
        share = os.path.join(self.dir, "share")
        a = "/PIONEER/USBANLZ/ab/cd/ANLZ0000.DAT"
        os.makedirs(os.path.dirname(share + a))
        dead = types.SimpleNamespace(ID=7, FolderPath="/m/a.flac", AnalysisDataPath=a)
        got = []
        for body in (b"one", b"two", b"one"):
            with open(share + a, "wb") as fh:
                fh.write(body)
            got.append(rekordbox.keep_older(None, types.SimpleNamespace(), share, self.dir, dead, None, [120.0, 10.0]))
        read = lambda e: open(os.path.join(self.dir, e["kept"], "ANLZ0000.DAT"), "rb").read()
        self.assertEqual([read(e) for e in got], [b"one", b"two", b"one"])
        self.assertNotEqual(got[0]["kept"], got[1]["kept"])
        self.assertEqual(got[0]["kept"], got[2]["kept"])  # (the same files: the same folder, reused)

    def test_a_saved_loop_is_kept_beside_a_cue_at_the_same_start(self):
        """His loop 831-2831 ms on the old row, a plain hot cue at 831 ms on the song's: two things, both kept."""
        self.put("lq.mp3", 11, where=self.src)
        self.write(["lq.mp3"])
        live = self.db.get_content(ID=self.cid("lq.mp3"))
        self.cue(live, 1, 831, "Drop")
        dead = self.old_row("lq.flac")
        self.cue(dead, 2, 831, "Loop")
        r = self.db.query(self.models.DjmdCue).filter_by(ContentID=dead.ID).one()
        r.OutMsec, r.OutFrame = 2831, 2831 * 150 // 1000
        self.db.commit()
        self.write(["lq.mp3"], {os.path.join(self.src, "lq.flac"): os.path.join(self.src, "lq.mp3")}, dir=self.dir)
        got = self.db.query(self.models.DjmdCue).filter_by(ContentID=live.ID).all()
        self.assertEqual(sorted((c.InMsec, c.OutMsec if (c.OutMsec or 0) > 0 else -1) for c in got),
                         [(831, -1), (831, 2831)])

    def test_two_memory_loops_at_one_start_both_stay_apart(self):
        """A memory loop 831-2831 ms on the song's row and another, 831-4831 ms, on the old row: the second comes a
        ms later, so the shared cues (mem:<ms>) keep both, never one over the other (Codex)."""
        self.put("lm.mp3", 11, where=self.src)
        self.write(["lm.mp3"])
        live = self.db.get_content(ID=self.cid("lm.mp3"))
        dead = self.old_row("lm.flac")
        for row, out in ((live, 2831), (dead, 4831)):
            self.cue(row, 0, 831, "Loop")
            r = self.db.query(self.models.DjmdCue).filter_by(ContentID=row.ID).one()
            r.OutMsec, r.OutFrame = out, out * 150 // 1000
        self.db.commit()
        self.write(["lm.mp3"], {os.path.join(self.src, "lm.flac"): os.path.join(self.src, "lm.mp3")}, dir=self.dir)
        got = self.db.query(self.models.DjmdCue).filter_by(ContentID=live.ID).all()
        self.assertEqual(sorted((c.InMsec, c.OutMsec) for c in got), [(831, 2831), (832, 4831)])

    def test_a_renamed_mp3s_cue_stays_where_it_was(self):
        self.put("v2.mp3", 11, where=self.src)
        p = self.lame("v2.mp3")
        self.write(["v2.mp3"])
        live = self.cid("v2.mp3")
        dead = self.old_row("v1.mp3")  # (gone: the same file under its new name)
        self.cue(dead, 2, 30000, "Vocal")
        self.write(["v2.mp3"], {os.path.join(self.src, "v1.mp3"): p})
        self.assertEqual(self.cues_of(live), [(2, 30000, "Vocal")])

    def gain(self, c, high):
        m = self.models.DjmdMixerParam
        self.db.session.add(m(ID=str(self.db.generate_unused_id(m)), ContentID=c.ID, GainHigh=high, GainLow=0,
                              PeakHigh=1, PeakLow=2, rb_local_deleted=0))
        self.db.commit()

    def test_an_old_rows_gain_is_kept_when_the_song_has_its_own(self):
        import gridedit
        self.put("g.mp3", 11, where=self.src)
        self.write(["g.mp3"])
        live = self.db.get_content(ID=self.cid("g.mp3"))
        self.gain(live, 7)
        dead = self.old_row("g.flac")
        self.gain(dead, 9)
        self.write(["g.mp3"], {os.path.join(self.src, "g.flac"): os.path.join(self.src, "g.mp3")}, dir=self.dir)
        self.assertIsNone(self.db.get_content(ID=dead.ID))
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual((e["rel"], e["gain"]["GainHigh"]), ("g.mp3", 9))
        self.assertEqual([r.GainHigh for r in self.db.query(self.models.DjmdMixerParam).filter_by(ContentID=live.ID)],
                         [7])

    def test_rekordbox_opened_meanwhile_leaves_the_library_as_it_was(self):
        import gridedit
        dead, live, said = None, None, None
        self.put("o.mp3", 11, where=self.src)
        self.write(["o.mp3"])
        live = self.db.get_content(ID=self.cid("o.mp3"))
        self.grid(live, 0.3)
        dead = self.old_row("o.flac")
        self.grid(dead, 0.1)
        self.cue(dead, 1, 2000, "Mine")
        seen = iter([0, 0])  # (closed when it was read, open by the write)
        said = self.write(["o.mp3"], {os.path.join(self.src, "o.flac"): os.path.join(self.src, "o.mp3")},
                          running=lambda: next(seen, 1234), dir=self.dir)
        self.assertIn("rekordbox is open", said)
        self.assertEqual(self.cues_of(dead.ID), [(1, 2000, "Mine")])
        self.assertEqual(self.cues_of(live.ID), [])
        self.assertFalse([r for r in gridedit.history(self.dir) if r.get("why") == "older"])

    def test_a_backup_that_doesnt_copy_whole_stops_the_change(self):
        from unittest import mock
        real = self.rb.shutil.copy2
        bad = lambda a, b, **k: (real(a, b), open(b, "ab").write(b"x"))
        with mock.patch.object(self.rb.shutil, "copy2", bad), self.assertRaises(RuntimeError):
            self.rb.backup(self.file, os.path.join(self.tmp, "bk"))

    def test_the_change_numbers_never_collide(self):
        """cues.mac_write's change numbers and those pyrekordbox gives its own changes at commit are never the same."""
        import cues
        from sqlalchemy import text
        self.put("z.mp3", 11, where=self.src)
        self.write(["z.mp3"])
        c = self.db.get_content(ID=self.cid("z.mp3"))
        held = self.db.get_agent_registry(registry_id="localUpdateCount")  # (pyrekordbox's copy, read before)
        self.assertTrue(held.int_1)
        cues.mac_write(self.db, {"z": {"id": c.ID, "uuid": c.UUID, "rows": {}}},
                       {"z": {"hot:A": {"ms": 1000, "name": "Mine"}}})
        theirs = int(self.db.session.execute(text("SELECT rb_local_usn FROM djmdContent WHERE ID = :i"),
                                             {"i": c.ID}).scalar())
        c.Rating = 4  # (a change of pyrekordbox's own, numbered at commit)
        self.db.commit()
        self.db.session.expire_all()
        self.assertGreater(int(self.db.get_content(ID=c.ID).rb_local_usn), theirs)

    def test_an_old_row_with_censor_spots_stays_when_the_song_has_its_own(self):
        self.put("m.mp3", 11, where=self.src)
        self.write(["m.mp3"])
        live = self.db.get_content(ID=self.cid("m.mp3"))
        dead = self.old_row("m.flac")
        for c in (live, dead):
            self.db.session.add(self.models.DjmdActiveCensor(
                ID=str(self.db.generate_unused_id(self.models.DjmdActiveCensor)), ContentID=c.ID, InMsec=1000,
                OutMsec=2000, Info=0, rb_local_deleted=0))
        self.db.commit()
        self.write(["m.mp3"], {os.path.join(self.src, "m.flac"): os.path.join(self.src, "m.mp3")})
        self.assertIsNotNone(self.db.get_content(ID=dead.ID))
        self.assertEqual(dj.dead_rows(self.dir), [])

    def test_two_old_rows_with_censor_spots_never_lose_the_second_set(self):
        """The song's row has none: the first old row's spots join it; the second's would be lost, so it stays."""
        self.put("m.mp3", 11, where=self.src)
        self.write(["m.mp3"])
        live = self.db.get_content(ID=self.cid("m.mp3"))
        one, two = self.old_row("m.flac"), self.old_row("m.wav")
        for c in (one, two):
            self.db.session.add(self.models.DjmdActiveCensor(
                ID=str(self.db.generate_unused_id(self.models.DjmdActiveCensor)), ContentID=c.ID, InMsec=1000,
                OutMsec=2000, Info=0, rb_local_deleted=0))
        self.db.commit()
        self.write(["m.mp3"], {os.path.join(self.src, "m.flac"): os.path.join(self.src, "m.mp3"),
                               os.path.join(self.src, "m.wav"): os.path.join(self.src, "m.mp3")})
        left = [c for c in (one, two) if self.db.get_content(ID=c.ID) is not None]
        self.assertEqual(len(left), 1)
        spots = self.db.query(self.models.DjmdActiveCensor)
        self.assertEqual(sorted(str(r.ContentID) for r in spots), sorted([str(live.ID), str(left[0].ID)]))

    def test_a_leftover_row_with_a_grid_of_its_own_keeps_it(self):
        """shown.left (no cues, or all on the song's row): joined like any old row, its grid kept for Use it."""
        import gridedit
        self.put("q.mp3", 11, where=self.src)
        self.write(["q.mp3"])
        live = self.db.get_content(ID=self.cid("q.mp3"))
        self.grid(live, 0.3)
        dead = self.old_row("q.flac")
        self.grid(dead, 0.1)
        gone, keep = os.path.join(self.src, "q.flac"), os.path.join(self.src, "q.mp3")
        said = self.write(["q.mp3"], forget=[gone], handover={gone: keep}, twins=[], dir=self.dir)
        self.assertIsNone(self.db.get_content(ID=dead.ID))
        self.assertIn("1 older beat grid kept", said)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual(e["rel"], "q.mp3")

    def test_a_grid_kept_for_a_song_whose_row_moves_this_run_goes_under_its_new_name(self):
        import gridedit
        self.put("r.mp3", 11, where=self.src)
        self.write(["r.mp3"])
        moving = self.db.get_content(ID=self.cid("r.mp3"))
        self.grid(moving, 0.3)
        dead = self.old_row("r.flac")
        self.grid(dead, 0.1)
        os.makedirs(os.path.join(self.src, "Set"), exist_ok=True)
        os.replace(os.path.join(self.src, "r.mp3"), os.path.join(self.src, "Set", "r.mp3"))
        job = {"songs": [song("Set/r.mp3", "House") | {"length": 100, "was": "r.mp3"}]}
        renamed = {os.path.join(self.src, "r.flac"): os.path.join(self.src, "Set", "r.mp3")}
        lists = [["All songs", ["Set/r.mp3"]]]
        said = self.rb.sync(self.db, {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"), "lists": lists,
                                      "renamed": renamed, "dead": os.path.join(self.dir, dj.DEAD), "forget": [],
                                      "dir": self.dir} | job, self.models, lambda: 0, self.file)
        self.db.session.expire_all()
        self.assertIn("1 older beat grid kept", said)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual(e["rel"], "Set/r.mp3")

    def test_a_join_whose_commit_may_have_gone_in_keeps_its_grid_history(self):
        """pyrekordbox commits, then writes its playlist file: a failure there comes after the rows are gone."""
        import gridedit
        from unittest import mock
        real = self.db.commit
        def late():
            real()
            raise OSError("masterPlaylists6.xml couldn't be written")
        self.put("k.mp3", 11, where=self.src)
        self.write(["k.mp3"])
        self.grid(self.db.get_content(ID=self.cid("k.mp3")), 0.3)
        dead = self.old_row("k.flac")
        self.grid(dead, 0.1)
        self.cue(dead, 1, 2000, "Mine")
        with mock.patch.object(self.db, "commit", side_effect=late), self.assertRaises(OSError):
            self.write(["k.mp3"], {os.path.join(self.src, "k.flac"): os.path.join(self.src, "k.mp3")}, dir=self.dir)
        self.db.session.expire_all()
        self.assertIsNone(self.db.query(self.models.DjmdContent).filter(
            self.models.DjmdContent.FolderPath == os.path.join(self.src, "k.flac")).first())  # (joined)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]  # (kept, not let go)
        self.assertEqual(e["rel"], "k.mp3")

    def test_a_song_thrown_back_and_to_get_again_is_not_listed_for_clear(self):
        self.write(["a.mp3"])
        gone = self.old_row("n.mp3")
        p = os.path.join(self.src, "n.mp3")
        for name, line in (("usb-thrown.tsv", f"{p}\t1234\n"),
                           ("soulseek-wrong.tsv", "https://sc/n\t1\t1234\tpeer\tf\tyou\tbad\n"),
                           ("to-buy.tsv", "N\thttps://sc/n\t\t100\n")):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(line)
        self.assertEqual(dj.coming(self.dir), [p])
        job_coming = dj.coming(self.dir)
        lists = [["All songs", ["a.mp3"]]]
        job = {"src": self.src, "backups": os.path.join(self.dir, "dj-backups"),
               "songs": [song("a.mp3", "House") | {"length": 100}], "lists": lists, "renamed": {},
               "dead": os.path.join(self.dir, dj.DEAD), "forget": [], "coming": job_coming}
        self.rb.sync(self.db, job, self.models, lambda: 0, self.file)
        self.assertEqual(dj.dead_rows(self.dir), [])
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            f.write("")  # got again: the old row has no song now, and is listed
        self.assertEqual(dj.coming(self.dir), [])
        self.write(["a.mp3"])
        self.assertEqual([r["title"] for r in dj.dead_rows(self.dir)], ["n"])
        self.assertIsNotNone(self.db.get_content(ID=gone.ID))

    def test_a_row_with_no_file_anywhere_is_listed_and_cleared_on_the_page(self):
        self.write(["a.mp3"])
        gone = self.old_row("Lost Lands set.mp3")
        self.write(["a.mp3"])
        self.assertEqual([r["title"] for r in dj.dead(self.dir)], ["Lost Lands set"])
        self.assertEqual(self.db.get_content(ID=gone.ID).FolderPath, os.path.join(self.src, "Lost Lands set.mp3"))
        self.assertEqual(dj.clear_dead(self.dir), 1)
        self.assertEqual((dj.dead(self.dir), dj.cleared(self.dir)), ([], 1))
        # rekordbox open: nothing written, still listed as cleared (Undo works until it's gone)
        said = self.write(["a.mp3"], forget=dj.forgotten(self.dir), running=lambda: 1234)
        self.assertIn("rekordbox is open", said)
        self.assertEqual(dj.cleared(self.dir), 1)
        self.assertEqual(dj.clear_dead(self.dir, undo=True), 1)
        self.assertEqual(([r["title"] for r in dj.dead(self.dir)], dj.cleared(self.dir)), (["Lost Lands set"], 0))
        dj.clear_dead(self.dir)
        said = self.write(["a.mp3"], forget=dj.forgotten(self.dir))
        self.assertIn("1 thrown-out song taken out", said)
        self.assertIsNone(self.db.get_content(ID=gone.ID))
        self.assertEqual((dj.dead(self.dir), dj.cleared(self.dir)), ([], 0))

    def test_rows_outside_the_music_folder_are_never_touched(self):
        other = self.old_row("his own.mp3", at=os.path.join(self.tmp, "elsewhere"))
        self.write(["a.mp3"])
        self.assertEqual(self.db.get_content(ID=other.ID).FolderPath, os.path.join(self.tmp, "elsewhere", "his own.mp3"))
        self.assertEqual(dj.dead_rows(self.dir), [])

    def test_an_old_grid_a_hair_off_the_songs_is_kept_not_dropped(self):
        """Within twins.near (0.05 BPM) but not the same grid (gridedit.same: 0.005 BPM, 2 ms): kept for Use it."""
        import gridedit
        self.put("h.mp3", 11, where=self.src)
        self.write(["h.mp3"])
        live = self.db.get_content(ID=self.cid("h.mp3"))
        self.grid(live, 0.3, bpm=120.0)
        dead = self.old_row("h.flac")
        self.grid(dead, 0.3, bpm=120.04)
        said = self.write(["h.mp3"], {os.path.join(self.src, "h.flac"): os.path.join(self.src, "h.mp3")},
                          dir=self.dir)
        self.assertIsNone(self.db.get_content(ID=dead.ID))
        self.assertIn("1 older beat grid kept", said)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual((e["rel"], round(e["bpm"], 2)), ("h.mp3", 120.04))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, e["kept"], "ANLZ0000.DAT")))

    def test_an_old_start_cue_is_left_only_when_it_sits_on_the_old_grids_downbeat(self):
        """A 1.1 Bars on pad A where the song's row has its own: left behind only when it is that start cue made on
        the old row's own grid (on its first downbeat; the grid is kept for Use it). Anywhere else nothing proves
        what it was, so it comes along like any other cue (pad A taken: the next free pad)."""
        for name in ("on", "off", "later"):
            self.put(name + ".mp3", 11, where=self.src)
        self.write(["on.mp3", "off.mp3", "later.mp3"])
        moves = {}
        # (the old grid: 120 BPM, its first downbeat at 831 ms, beats 500 ms; "later": moved by him to bar 3)
        for name, at in (("on", 831), ("off", 1331), ("later", 4831)):
            live = self.db.get_content(ID=self.cid(name + ".mp3"))
            self.grid(live, 0.3, bpm=120.0)
            self.cue(live, 1, 300, "1.1 Bars")
            dead = self.old_row(name + ".flac")
            self.grid(dead, 0.8, bpm=120.0)
            self.cue(dead, 1, at, "1.1Bars")
            moves[os.path.join(self.src, name + ".flac")] = os.path.join(self.src, name + ".mp3")
        self.write(["on.mp3", "off.mp3", "later.mp3"], moves, dir=self.dir)
        self.assertEqual(self.cues_of(self.cid("on.mp3")), [(1, 300, "1.1 Bars")])
        self.assertEqual(self.cues_of(self.cid("off.mp3")), [(1, 300, "1.1 Bars"), (2, 1331, "1.1Bars")])
        self.assertEqual(self.cues_of(self.cid("later.mp3")), [(1, 300, "1.1 Bars"), (2, 4831, "1.1Bars")])

    def test_a_start_cue_of_a_name_the_song_has_never_comes_twice(self):
        """Two old rows of one song each hold the same 1.1Bars: the first comes along, the second (it would be a
        memory cue of that very name, wherever it sits) is the same start again: not carried."""
        self.put("tw.aiff", 11, where=self.src)
        self.write(["tw.aiff"])
        rows = [self.old_row("tw.flac"), self.old_row("tw.wav")]
        for c, at in zip(rows, (4831, 6831)):  # (each on its own file's first downbeat, two bars apart)
            self.cue(c, 1, at, "1.1Bars")
        p = os.path.join(self.src, "tw.aiff")
        self.write(["tw.aiff"], {os.path.join(self.src, "tw.flac"): p, os.path.join(self.src, "tw.wav"): p},
                   dir=self.dir)
        self.assertTrue(all(self.db.get_content(ID=c.ID) is None for c in rows))
        self.assertEqual([c[1:] for c in self.cues_of(self.cid("tw.aiff"))], [(4831, "1.1Bars")])

    def test_a_hot_cue_where_the_song_has_only_a_memory_cue_comes_to_a_free_pad(self):
        """The song's row has a memory cue at 5.000 s; the old row a hot cue (pad B) 20 ms on: not the same cue
        (a pad he plays), so it comes to its pad. With every pad taken, it is that memory cue: not carried."""
        import cues
        for name in ("free", "full"):
            self.put(name + ".mp3", 11, where=self.src)
        self.write(["free.mp3", "full.mp3"])
        moves = {}
        for name in ("free", "full"):
            live = self.db.get_content(ID=self.cid(name + ".mp3"))
            self.cue(live, 0, 5000, "Drop")
            if name == "full":
                for i in range(8):
                    self.cue(live, cues.KIND[i], 60000 + 1000 * i, f"Pad {i}")
            dead = self.old_row(name + ".flac")
            self.cue(dead, 2, 5020, "Drop")
            moves[os.path.join(self.src, name + ".flac")] = os.path.join(self.src, name + ".mp3")
        self.write(["free.mp3", "full.mp3"], moves, dir=self.dir)
        self.assertEqual(self.cues_of(self.cid("free.mp3")), [(0, 5000, "Drop"), (2, 5020, "Drop")])
        self.assertNotIn(5020, [c[1] for c in self.cues_of(self.cid("full.mp3"))])

    def test_a_grid_history_that_cant_be_written_stops_the_join(self):
        import gridedit
        from unittest import mock
        with mock.patch.object(gridedit, "keep_older", side_effect=OSError(28, "No space left on device")), \
                self.assertRaises(OSError):
            self._old_and_new("k")
        self.db.session.expire_all()
        dead = self.db.query(self.models.DjmdContent).filter(
            self.models.DjmdContent.FolderPath == os.path.join(self.src, "k.flac")).one()  # still there, whole
        self.assertEqual(self.cues_of(dead.ID), [(1, 2000, "Mine")])
        self.assertEqual(self.cues_of(self.cid("k.mp3")), [])
        self.assertFalse([r for r in gridedit.history(self.dir) if r.get("why") == "older"])

    def test_a_join_whose_grid_history_isnt_settled_is_settled_next_time(self):
        import gridedit
        from unittest import mock
        real = gridedit.settle_older
        def flaky(dir, keep, token=None):
            if token is not None:
                raise OSError(28, "No space left on device")
            return real(dir, keep, token)
        with mock.patch.object(gridedit, "settle_older", side_effect=flaky):
            dead, live, said = self._old_and_new("k")
        self.assertIsNone(self.db.get_content(ID=dead.ID))  # joined
        self.assertIn("PROBLEM", said)
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertTrue(e.get("pending"))  # written before the join went in, not settled yet
        self.assertIsNone(gridedit.older(self.dir, "k.mp3"))
        # a pending one whose row is still there (its join never went in) goes
        gridedit.keep_older(self.dir, [{"rel": "a.mp3", "why": "older", "bpm": 120.0, "ms": 1.0, "from": "x",
                                        "row": str(self.cid("a.mp3")), "pending": "gone"}])
        self.write(["a.mp3", "b.mp3", "k.mp3"], dir=self.dir)
        rows = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual([(r["rel"], r.get("pending")) for r in rows], [("k.mp3", None)])
        self.assertTrue(gridedit.older(self.dir, "k.mp3"))

    def _mp3_back_to_lossless(self, steps):
        """x.mp3 (LAME, 48 ms lead) made lossless again (mp3.py: its MP3 to the Trash): its row joins x.aiff's."""
        self.put("x.aiff", 11, where=self.src)
        self.write(["x.aiff"])
        live = self.db.get_content(ID=self.cid("x.aiff"))
        self.grid(live, 0.5)
        dead = self.old_row("x.mp3")
        self.grid(dead, 0.3)
        self.cue(dead, 2, 30048, "Vocal")  # (the sound at 30.000 s, on an MP3 rekordbox plays 48 ms late)
        old = os.path.join(self.src, "x.mp3")
        said = self.write(["x.aiff"], {old: os.path.join(self.src, "x.aiff")}, dir=self.dir, steps=steps)
        return dead, live, said

    def test_an_mp3_row_joined_to_its_lossless_song_lands_on_the_same_sound(self):
        import gridedit
        trash = os.path.join(self.tmp, "Trash")
        os.makedirs(trash)
        os.replace(self.lame("x-was.mp3"), os.path.join(trash, "x.mp3"))
        dead, live, said = self._mp3_back_to_lossless(
            {os.path.join(self.src, "x.mp3"): ["converted", None, os.path.join(trash, "x.mp3")]})
        self.assertIsNone(self.db.get_content(ID=dead.ID))
        self.assertEqual(self.cues_of(live.ID), [(2, 30000, "Vocal")])
        [e] = [r for r in gridedit.history(self.dir) if r.get("why") == "older"]
        self.assertEqual(round(e["ms"]), 331 - 48)  # its grid on the AIFF's clock too
        self.assertEqual(e["lag"], -48)

    def test_a_big_cover_mp3_row_goes_by_the_start_its_song_had(self):
        """The same MP3 behind a cover over 1 MB, whose start was read as none: a cue on its old row went by that, and
        lands where it was. Only a song measured anew (dj_analyze.mark, before or after it was made lossless) goes by
        the start it was measured at."""
        import json
        from test_otherdj import big
        trash, note = os.path.join(self.tmp, "Trash"), os.path.join(self.dir, "dj-analysis.json")
        os.makedirs(trash)
        for text, songs in ((json.dumps({"m1.aiff": {"left": 0.048}, "m2.mp3": {"far": 0.048}, "k1.aiff": {"grid": {"lead": 0.0}},
                                         "k2.aiff": None}), {"m1": 30000, "m2": 30000, "k1": 30048, "k2": 30048, "k3": 30048}),
                            ("[]", {"n1": 30048}), ("{", {"n2": 30048}), (None, {"n3": 30048})):
            os.remove(note) if text is None else None
            if text is not None:
                with open(note, "w") as f:
                    f.write(text)
            at = lambda n, ext: os.path.join(self.src, n + ext)  # noqa: E731
            for n in songs:
                self.put(n + ".aiff", 11, where=self.src)
            rels = [n + ".aiff" for n in songs]
            self.write(rels)
            for n in songs:
                big(os.path.join(trash, n + ".mp3"))
                self.grid(self.db.get_content(ID=self.cid(n + ".aiff")), 0.5)
                self.cue(self.old_row(n + ".mp3"), 2, 30048, "Vocal")
            self.write(rels, {at(n, ".mp3"): at(n, ".aiff") for n in songs}, dir=self.dir,
                       steps={at(n, ".mp3"): ["converted", None, os.path.join(trash, n + ".mp3")] for n in songs})
            for n, ms in songs.items():
                self.assertEqual(self.cues_of(self.cid(n + ".aiff")), [(2, ms, "Vocal")], (n, text))

    def test_a_measured_start_counts_for_an_mp3_now_in_the_trash(self):
        """x.mp3 measured at 0 ms (mp3-clock.json, under its name in the music folder), made lossless again and
        sent to the Trash: its cue lands with no shift, not the tag's -48 ms."""
        import json, mp3clock
        p = self.lame("x.mp3")
        st = os.stat(p)
        with open(os.path.join(self.dir, mp3clock.FILE), "w") as fh:
            json.dump({"x.mp3": {"size": st.st_size, "mtime": int(st.st_mtime), "off": 0.0, "d": 0, "rate": 44100}},
                      fh)
        trash = os.path.join(self.tmp, "Trash")
        os.makedirs(trash)
        os.replace(p, os.path.join(trash, "x.mp3"))
        dead, live, said = self._mp3_back_to_lossless(
            {os.path.join(self.src, "x.mp3"): ["converted", None, os.path.join(trash, "x.mp3")]})
        self.assertEqual(self.cues_of(live.ID), [(2, 30048, "Vocal")])

    def test_a_start_cue_he_deleted_never_stands_for_one_he_has(self):
        """The song's row has a 1.1 Bars on pad A he deleted: the old row's own 1.1 Bars comes along, so the song
        still has a start cue."""
        self.put("dl.mp3", 11, where=self.src)
        self.write(["dl.mp3"])
        live = self.db.get_content(ID=self.cid("dl.mp3"))
        self.cue(live, 1, 300, "1.1 Bars")
        r = self.db.query(self.models.DjmdCue).filter_by(ContentID=live.ID).one()
        r.rb_local_deleted = 1
        self.db.commit()
        dead = self.old_row("dl.flac")
        self.grid(dead, 0.8)  # (its first downbeat: 831 ms)
        self.cue(dead, 1, 831, "1.1Bars")
        self.write(["dl.mp3"], {os.path.join(self.src, "dl.flac"): os.path.join(self.src, "dl.mp3")}, dir=self.dir)
        alive = sorted((c.Kind, c.InMsec, c.Comment) for c in self.db.query(self.models.DjmdCue)
                       .filter_by(ContentID=live.ID) if not c.rb_local_deleted)
        self.assertEqual(alive, [(1, 831, "1.1Bars")])

    def test_use_it_can_always_be_undone_to_the_songs_own_grid(self):
        """No settled grid known for the song (dj-tempo.json): Use it still keeps the song's own grid, as it was at
        the join, for Undo."""
        import gridedit
        trash = os.path.join(self.tmp, "Trash")
        os.makedirs(trash)
        os.replace(self.lame("x-was.mp3"), os.path.join(trash, "x.mp3"))
        dead, live, said = self._mp3_back_to_lossless(
            {os.path.join(self.src, "x.mp3"): ["converted", None, os.path.join(trash, "x.mp3")]})
        self.assertIsNotNone(gridedit.use_older(self.dir, "x.aiff"))
        self.assertTrue(gridedit.can_undo(self.dir, "x.aiff"))
        e = gridedit.undo(self.dir, "x.aiff")
        self.assertEqual(round(e["ms"]), 531)  # (the song's own: its first downbeat at 0.5 s + 31 ms)

    def test_an_mp3_row_whose_lead_cant_be_known_stays_beside_its_song(self):
        dead, live, said = self._mp3_back_to_lossless({})  # (its MP3 nowhere to read)
        self.assertIn("1 old row left beside its song", said)
        self.assertEqual(self.cues_of(dead.ID), [(2, 30048, "Vocal")])
        self.assertEqual(self.cues_of(live.ID), [])

    def test_a_row_joined_through_a_swap_moves_by_the_shift_measured(self):
        """dj-replaced.tsv: a damaged file swapped for a good copy whose sound starts 1.5 s later (swap.py)."""
        self.put("y good.wav", 11, where=self.src)
        self.write(["y good.wav"])
        live = self.cid("y good.wav")
        dead = self.old_row("y.wav")
        self.cue(dead, 2, 30000, "Vocal")
        old, new = os.path.join(self.src, "y.wav"), os.path.join(self.src, "y good.wav")
        with open(os.path.join(self.dir, "dj-replaced.tsv"), "w") as f:
            f.write("y.wav\ty good.wav\t1500.0\t2026-12-17\n")
        self.assertEqual(dj.steps(self.dir, self.src)[old], ["replaced", 1500.0, ""])
        self.write(["y good.wav"], dj.renamed(self.dir, self.src), steps=dj.steps(self.dir, self.src))
        self.assertEqual(self.cues_of(live), [(2, 31500, "Vocal")])

    def test_the_records_are_read_as_full_paths(self):
        for name, line in (("dj-moved.tsv", "a.flac\tb/a.flac\n"), ("dj-converted.tsv", "b/a.flac\tb/a.mp3\t/T\t2026\n"),
                           ("soulseek-moved.tsv", f"{self.src}/From Soulseek/z.flac\t{self.src}/z.flac\n")):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(line)
        got = dj.renamed(self.dir, self.src)
        self.assertEqual(self.rb.chase({k: v for k, v in got.items()}, os.path.join(self.src, "a.flac")), "")
        self.put("b/a.mp3", 9, where=self.src)
        self.assertEqual(self.rb.chase(got, os.path.join(self.src, "a.flac")), os.path.join(self.src, "b/a.mp3"))
        self.assertEqual(got[f"{self.src}/From Soulseek/z.flac"], f"{self.src}/z.flac")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(DeadRows(n) for n in sorted(vars(DeadRows)) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
