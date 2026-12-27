"""What the health check calls "fixable" ("its next deck run puts it right") is put right by that run: the check
run again after the fix path finds it gone. What the run can't settle by itself is never called fixable: it is
his to decide ("yours", a button that opens the place), or waits on something under way ("wait"). Scratch
libraries in temp folders only (rekordbox's master.db, a Serato USB folder), never the real ones."""
import os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dj  # noqa: E402
import health  # noqa: E402
import serato  # noqa: E402
import test_rekordbox_dead as dead_rows  # noqa: E402


class FixClears(dead_rows.DeadRows):

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write(os.path.basename(self.usb))
        for p in (mock.patch.dict(os.environ, {"VOLUMES": os.path.join(self.tmp, "Volumes")}),  # (never /Volumes)
                  mock.patch("usb_ask.ready", lambda d, u: True),
                  mock.patch.object(health, "soundcloud_again", lambda d, link, into: ""),  # (never the network)
                  mock.patch("soulseek.trash", lambda *a, **k: ""), mock.patch("aiff.trash", lambda *a, **k: "")):
            p.start()
            self.addCleanup(p.stop)

    def library(self, *rels):
        """The songs of the library (safety-ok.tsv: dj.tracks), the ones a deck run hands the Serato step."""
        with open(os.path.join(self.dir, "safety-ok.tsv"), "a") as f:
            f.writelines(f"{r}\n" for r in rels)

    def check(self):
        """The health check's rows of the decks' libraries: {where: (fix, act)} (a look only: it writes nothing)."""
        self.db.session.commit()
        import pyrekordbox
        real = pyrekordbox.MasterDatabase  # (the scratch library is a plain one, not locked as rekordbox's is)
        with mock.patch.object(pyrekordbox, "MasterDatabase", lambda path=None, **k: real(path=path, unlock=False)):
            out = health.run(self.dir, self.src, os.path.dirname(self.usb), read_only=True, master_db=self.file,
                             rb_open=False, workers=2)
        return {i["where"]: (i["fix"], i.get("act")) for i in out["items"] if i["part"] in ("Library rows", "Playlists")}

    def test_a_row_left_where_the_song_was_is_joined_to_it_by_the_run(self):
        self.put("s.mp3", 11, where=self.src)
        self.write(["s.mp3"])
        live = self.db.get_content(ID=self.cid("s.mp3"))
        dead = self.old_row("s.flac")
        self.cue(dead, 0, 9000, "Intro")
        was = os.path.join(self.src, "s.flac")
        self.assertEqual(self.check()[was][0], "fixable")
        self.write(["s.mp3"], {was: os.path.join(self.src, "s.mp3")}, dir=self.dir)  # (the deck run's rekordbox step)
        self.assertNotIn(was, self.check())
        self.assertEqual(self.cues_of(live.ID), [(0, 9000, "Intro")])

    def test_a_row_with_his_on_both_is_his_to_settle_never_fixable(self):
        self.put("t.mp3", 11, where=self.src)
        self.write(["t.mp3"])
        dead = self.old_row("t.flac")
        self.bank(dead)  # (a place in a hot cue bank list: that file's own cues, never joined)
        was = os.path.join(self.src, "t.flac")
        for _ in range(2):  # (run again: still his, still both)
            self.write(["t.mp3"], {was: os.path.join(self.src, "t.mp3")}, dir=self.dir,
                       facts=os.path.join(self.dir, self.rb.twins.FACTS))
            self.assertEqual(self.check()[was], ("yours", "rbopen"))
        self.assertIsNotNone(self.db.get_content(ID=dead.ID))
        self.assertEqual(self.check()[was], ("yours", "rbopen"))

    def test_a_row_of_a_song_to_get_again_waits_for_it(self):
        self.write(["a.mp3"])
        self.old_row("n.mp3")
        p = os.path.join(self.src, "n.mp3")
        for name, line in (("usb-thrown.tsv", f"{p}\t1234\n"),
                           ("soulseek-wrong.tsv", "https://sc/n\t1\t1234\tpeer\tf\tyou\tbad\n"),
                           ("to-buy.tsv", "N\thttps://sc/n\t\t100\n")):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(line)
        self.assertEqual(self.check()[p], ("yours", "wait"))

    def test_a_serato_line_to_a_file_the_crate_renamed_goes_to_the_song(self):
        rel, old = "EDM/Dr. Fresch - Frostbite.mp3", "EDM/Dr. Fresch & Capochino - Frostbite.mp3"
        for where in (self.crate, self.src):
            self.put(rel, 3, where=where)
            self.put("EDM/b.mp3", 4, where=where)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        lines = [f"{web}/{old}", f"{web}/{rel}", f"{web}/EDM/b.mp3"]
        for f in (serato.FOLDER + ".crate", serato.FOLDER + "%%EDM.crate"):
            with open(os.path.join(folder, f), "wb") as fh:
                fh.write(serato.crate(lines))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write(f"{old}\t{rel}\n")  # (its very place: the proof)
        self.library(rel, "EDM/b.mp3")
        gone = os.path.join(self.usb, web, old)
        self.assertEqual(self.check()[gone][0], "fixable")
        songs = [{"rel": rel}, {"rel": "EDM/b.mp3"}]
        serato.write(self.usb, songs, [["EDM", [rel, "EDM/b.mp3"]]], self.dir)  # (the deck run's Serato step)
        self.assertNotIn(gone, self.check())
        for f in (serato.FOLDER + ".crate", serato.FOLDER + "%%EDM.crate"):
            with open(os.path.join(folder, f), "rb") as fh:
                self.assertEqual(serato.tracks(fh.read()), [f"{web}/{rel}", f"{web}/EDM/b.mp3"])

    NEW, OLD = "Dr. Fresch - Frostbite.mp3", "Dr. Fresch & Capochino - Frostbite.mp3"
    TAGS = {"title": "Dr. Fresch & Capochino - Frostbite", "artist": "House Call Records"}  # (the real song's)

    def _renamed(self, moved=True, was=None, also=(), folder="EDM/Electro", first=None, old=None, here=None,
                 tags=None, kept=(), records=(), elsewhere=(), off=()):
        """The real case: the Mac's song is flat (NEW), filed on the USB in EDM/Electro/, and Serato's crates still
        list it under its old name there (OLD, its file gone). moved: The Crate's record of the rename (by the Mac's
        names, never the USB's places); was: names.json's names it went by; also: more songs in that folder. Returns
        (the gone line's full path, the crates' lines after the deck run's Serato step, the check before it).
        here: the gone line's place (EDM/Electro/OLD); tags: dj-analysis.json; kept: songs removed from the Mac only,
        their files on the USB in that folder (removed.json); records: more of The Crate's records of renames (from,
        to); elsewhere: songs of the library in a folder of their own, at their own place on the USB (off: but their
        file isn't on it yet)."""
        import json, removed, usbcopy
        songs, first, old = [], first or self.NEW, old or self.OLD
        here = here or f"EDM/Electro/{old}"
        for n, s in enumerate(kept, 20):
            self.put(f"{folder}/{s['rel']}", n, where=self.crate)
        removed.add(self.dir, [{"rel": s["rel"], "where": "mac", "song": dict(s)} for s in kept])
        if tags:
            with open(os.path.join(self.dir, "dj-analysis.json"), "w") as f:
                json.dump(tags, f)
        for n, r in enumerate((first,) + tuple(also) + tuple(elsewhere), 3):
            at = r if r in elsewhere else f"{folder}/{r}" if folder else r
            self.put(r, n, where=self.src)
            if r in off:
                songs.append({"rel": r, "at": at, "title": "", "artist": ""})
                continue
            self.put(at, n, where=self.crate)
            usbcopy.put(self.dir, self.crate, os.path.join(self.crate, at), r)  # (the USB copy's own record)
            songs.append({"rel": r, "at": at, "title": "", "artist": ""})
        with open(os.path.join(self.dir, "safety-ok.tsv"), "a") as f:  # (the library: dj.tracks)
            f.writelines(f"{s['rel']}\n" for s in songs)
        web = serato.place.web(self.usb)
        songs += [dict(s, at=f"{folder}/{s['rel']}", kept=True) for s in kept]
        lines = [f"{web}/{here}"] + [f"{web}/{s['at']}" for s in songs]
        sub = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(sub)
        for f in (serato.FOLDER + ".crate", serato.FOLDER + "%%Electro.crate"):
            with open(os.path.join(sub, f), "wb") as fh:
                fh.write(serato.crate(lines))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            if moved:
                f.write(f"{moved}\t{first}\n" if isinstance(moved, str) else f"{old}\t{first}\n")
            f.writelines(f"{a}\t{b}\n" for a, b in records)
        if was:
            with open(os.path.join(self.dir, "names.json"), "w") as f:
                json.dump({"was": was}, f)
        gone = os.path.join(self.usb, web, here)
        before = self.check().get(gone)
        serato.write(self.usb, songs, [["Electro", [s["rel"] for s in songs]]], self.dir, self.src)
        after = {}
        for f in (serato.FOLDER + ".crate", serato.FOLDER + "%%Electro.crate"):
            with open(os.path.join(sub, f), "rb") as fh:
                after[f] = [t[len(web) + 1:] for t in serato.tracks(fh.read())]
        return gone, after, before

    def test_a_serato_line_to_a_song_renamed_in_its_usb_folder_goes_by_the_record(self):
        """dj-moved.tsv says OLD became NEW (the Mac's names); on the USB the song sits in EDM/Electro/, so the record
        alone never matched the line's place there and the old line stayed for good. The run now drops it (the
        song's own line stays, once), and Health calls it fixable before and gone after."""
        gone, after, before = self._renamed()
        self.assertEqual(before[0], "fixable")
        for lines in after.values():
            self.assertEqual(lines, [f"EDM/Electro/{self.NEW}"])
        self.assertNotIn(gone, self.check())

    def test_a_serato_line_to_a_song_renamed_in_its_usb_folder_goes_by_title_and_artists(self):
        """No record of the rename: the same folder, the same kind of file, the same title and the same artists
        (its own tags, as the real song's: "Dr. Fresch & Capochino - Frostbite") is that song."""
        gone, after, before = self._renamed(moved=False, tags={self.NEW: self.TAGS})
        self.assertEqual(before[0], "fixable")
        for lines in after.values():
            self.assertEqual(lines, [f"EDM/Electro/{self.NEW}"])
        self.assertNotIn(gone, self.check())

    def test_a_serato_line_two_renamed_songs_fit_stays(self):
        """Two songs in that folder with that title and those artists: which one isn't known, so the line stays
        and Health calls it his."""
        other = "Capochino - Frostbite.mp3"
        gone, after, before = self._renamed(moved=False, also=(other,), was={
            r: {"title": ["Frostbite"], "artist": ["Capochino & Dr. Fresch"]} for r in (self.NEW, other)})
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)
        self.assertEqual(self.check()[gone], ("yours", ""))

    def test_a_serato_line_with_only_one_of_the_artists_stays(self):
        """The file's name alone ("Dr. Fresch") credits one of the two: not the same artists, so the line stays."""
        gone, after, before = self._renamed(moved=False)
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)

    def test_a_serato_line_in_another_folder_than_the_renamed_song_stays(self):
        """The record names OLD, but the song now sits in House/, not where the line was: not proof, it stays."""
        gone, after, before = self._renamed(folder="House")
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)

    def test_a_serato_line_to_the_radio_edit_never_goes_to_the_extended_mix(self):
        """The radio edit's file is gone; the Extended Mix beside it is tagged "Frostbite" by the same artist. Its
        file's own title ("Frostbite (Extended Mix)") isn't the line's, so it's another cut: the row stays, his."""
        ext = "Dr. Fresch - Frostbite (Extended Mix).mp3"
        gone, after, before = self._renamed(moved=False, first=ext, old="Dr. Fresch - Frostbite.mp3",
                                            was={ext: {"title": ["Frostbite"], "artist": ["Dr. Fresch"]}})
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/Dr. Fresch - Frostbite.mp3", lines)
        self.assertEqual(self.check()[gone], ("yours", ""))

    def test_two_01_intros_from_different_folders_never_cross(self):
        """A record that "Album B/01 Intro.mp3" became "Band - Intro.mp3" (filed here, in EDM/Electro/) is about
        another song than the gone "01 Intro.mp3" line in this folder: only a song straight in the music folder is
        filed in a layout folder by its name, so the row stays."""
        new = "Band - Intro.mp3"
        gone, after, before = self._renamed(moved="Album B/01 Intro.mp3", first=new, old="01 Intro.mp3")
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/01 Intro.mp3", lines)
        self.assertEqual(self.check()[gone], ("yours", ""))

    def test_a_record_to_a_song_in_a_folder_of_its_own_never_settles_a_line_there(self):
        """The record says the flat "01 Intro.mp3" became "Album B/Outro.mp3". The gone line "Album B/01 Intro.mp3"
        is another song (a folder of his own, never a layout folder a flat song is filed in): the row stays."""
        gone, after, before = self._renamed(moved="01 Intro.mp3", first="Album B/Outro.mp3", folder="",
                                            old="01 Intro.mp3", here="Album B/01 Intro.mp3")
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("Album B/01 Intro.mp3", lines)

    def test_a_title_and_artists_from_two_different_sources_never_match(self):
        """"B - Home.mp3" tagged artist A, title "Home (Extended Mix)": no one source says it is A's "Home", so the
        gone "A - Home.mp3" line stays."""
        new = "B - Home.mp3"
        gone, after, before = self._renamed(moved=False, first=new, old="A - Home.mp3",
                                            tags={new: {"artist": "A", "title": "Home (Extended Mix)"}})
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/A - Home.mp3", lines)

    def test_health_counts_a_song_kept_on_the_usb_only_as_the_run_does(self):
        """A second song that fits, removed from the Mac but kept on the USB: the run finds two and leaves the line,
        so Health never calls it fixable either."""
        other = {"rel": "Capochino - Frostbite.mp3", "title": "Dr. Fresch & Capochino - Frostbite", "artist": ""}
        gone, after, before = self._renamed(moved=False, kept=(other,), tags={self.NEW: self.TAGS})
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)

    def test_a_record_to_a_song_elsewhere_keeps_the_line_whatever_names_say(self):
        """The Crate's record says the old file became a song in a folder of its own: that is evidence the line is
        another song's, so the song here whose title and artists fit never takes it."""
        away = "House/Frostbite.mp3"
        gone, after, before = self._renamed(moved=False, tags={self.NEW: self.TAGS}, elsewhere=(away,),
                                            records=((self.OLD, away),))
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)

    def test_names_it_went_by_never_pair_an_artist_with_a_title(self):
        """names.json keeps the artists and titles a song went by apart: "A - Away" and "B - Home" before, so "A" with
        "Home" was never its name, and the gone "A - Home.mp3" line stays."""
        new = "B - Home.mp3"
        gone, after, before = self._renamed(moved=False, first=new, old="A - Home.mp3",
                                            was={new: {"title": ["Away", "Home"], "artist": ["A", "B"]}})
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/A - Home.mp3", lines)

    def test_health_follows_a_record_to_a_song_kept_on_the_usb_as_the_run_does(self):
        """A song renamed, then removed from the Mac and kept on the USB: the run follows the record to it and drops
        the old line, so Health calls it fixable too."""
        kept = {"rel": self.NEW, "title": "", "artist": ""}
        gone, after, before = self._renamed(moved=False, first="Somebody - Else.mp3", kept=(kept,),
                                            records=((self.OLD, self.NEW),))
        self.assertEqual(before, ("fixable", "run"))
        for lines in after.values():
            self.assertNotIn(f"EDM/Electro/{self.OLD}", lines)

    def test_a_copy_he_moved_into_a_folder_of_his_own_is_never_a_layout_rename(self):
        """The record says the flat "01 Intro.mp3" became "Outro.mp3", and he moved its USB copy into "Album B/"
        himself: a gone "Album B/01 Intro.mp3" line there is another song (The Crate never filed one there)."""
        gone, after, before = self._renamed(moved="01 Intro.mp3", first="Outro.mp3", folder="Album B",
                                            old="01 Intro.mp3", here="Album B/01 Intro.mp3")
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("Album B/01 Intro.mp3", lines)

    def test_a_song_kept_on_the_usb_by_its_saved_details_alone_never_settles_a_line(self):
        """Removed from the Mac and kept on the USB, "B - Home.mp3" was saved as artist A, title Home (the library
        may fill those from a file name): not proof it was "A - Home.mp3", so that gone line stays."""
        gone, after, before = self._renamed(moved=False, first="Z - Other.mp3", old="A - Home.mp3",
                                            kept=({"rel": "B - Home.mp3", "artist": "A", "title": "Home"},))
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/A - Home.mp3", lines)

    def test_a_song_kept_on_the_usb_whose_saved_title_is_another_mix_never_settles_a_line(self):
        """Kept on the USB only, "B & A - Home.mp3" was saved as "Home (Extended Mix)": its file name alone fits the
        gone "A & B - Home.mp3", but its saved title names another mix, so the line stays (Codex)."""
        gone, after, before = self._renamed(moved=False, first="Z - Other.mp3", old="A & B - Home.mp3",
                                            kept=({"rel": "B & A - Home.mp3", "artist": "B & A",
                                                   "title": "Home (Extended Mix)"},))
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn("EDM/Electro/A & B - Home.mp3", lines)

    def test_a_record_from_the_lines_place_in_another_case_keeps_it(self):
        """The Crate's record says the song at the line's place (spelled "edm/electro/...", the USB doesn't care)
        went elsewhere: the line is that song's, never the one here whose names fit (Codex)."""
        away = "House/Frostbite.mp3"
        gone, after, before = self._renamed(moved=False, tags={self.NEW: self.TAGS}, elsewhere=(away,),
                                            records=((f"edm/electro/{self.OLD}", away),))
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(f"EDM/Electro/{self.OLD}", lines)

    def test_health_sees_the_copy_the_deck_run_picks(self):
        """A song twice on the USB: his own copy in a folder that sorts first, The Crate's in another. The deck run
        uses The Crate's (layout.arrange), and so does Health's picture of it (Codex); the record of its copies is
        read once, not once a song."""
        import layout, usbcopy
        self.put("EDM/House/x.mp3", 5, where=self.crate)
        self.put("Other/x.mp3", 5, where=self.crate)
        usbcopy.put(self.dir, self.crate, os.path.join(self.crate, "Other/x.mp3"), "x.mp3")
        self.assertEqual(layout.places(self.crate, ["x.mp3"]), {"x.mp3": "EDM/House/x.mp3"})
        self.assertEqual(layout.places(self.crate, ["x.mp3"], d=self.dir), {"x.mp3": "Other/x.mp3"})
        for r in ("Album/a.mp3", "Album/b.mp3", "Album/c.mp3", "x.mp3"):
            self.put(r, 6, where=self.src)
        self.library("Album/a.mp3", "Album/b.mp3", "Album/c.mp3", "x.mp3")
        real, n = usbcopy.load, []
        with mock.patch.object(usbcopy, "load", lambda d: n.append(1) or real(d)):
            at, _ = serato.deck_at(self.dir, self.src, self.crate)
        self.assertEqual(at.get("x.mp3"), "Other/x.mp3")
        self.assertLessEqual(len(n), 2)

    def test_health_picks_the_deck_songs_in_one_pass(self):
        """The deck's songs are gathered once, not once a song: Health stays linear on a big USB (Codex)."""
        rels = [f"Album/s{i}.mp3" for i in range(30)]
        for r in rels:
            self.put(r, 6, where=self.src)
        self.library(*rels)
        made = []

        def counted(*a):
            made.append(1)
            return set(*a)
        with mock.patch.object(serato, "set", counted, create=True):
            at, _ = serato.deck_at(self.dir, self.src, self.crate)
        self.assertEqual(sorted(at), sorted(rels))
        self.assertLessEqual(len(made), 2)

    def test_a_renamed_song_still_leaves_its_old_genre_crate(self):
        """old.mp3 became new.mp3 (The Crate's record), then its genre changed: The Crate still owns its line, so it
        leaves the old genre's crate rather than staying there as if he had put it in (Codex)."""
        for where in (self.crate, self.src):
            self.put("old.mp3", 3, where=where)
        sub = os.path.join(self.usb, "_Serato_", "Subcrates")
        web = serato.place.web(self.usb)

        def crate(g):
            try:
                with open(os.path.join(sub, f"{serato.FOLDER}%%{g}.crate"), "rb") as fh:
                    return [t[len(web) + 1:] for t in serato.tracks(fh.read())]
            except OSError:
                return []
        serato.write(self.usb, [{"rel": "old.mp3"}], [["House", ["old.mp3"]]], self.dir, self.src)
        self.assertEqual(crate("House"), ["old.mp3"])
        for where in (self.crate, self.src):
            os.rename(os.path.join(where, "old.mp3"), os.path.join(where, "new.mp3"))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("old.mp3\tnew.mp3\n")
        self.library("new.mp3")
        serato.write(self.usb, [{"rel": "new.mp3"}], [["House", ["new.mp3"]]], self.dir, self.src)
        self.assertEqual(crate("House"), ["new.mp3"])
        serato.write(self.usb, [{"rel": "new.mp3"}], [["Techno", ["new.mp3"]]], self.dir, self.src)
        self.assertEqual(crate("Techno"), ["new.mp3"])
        self.assertEqual(crate("House"), [])

    def test_a_title_tag_with_a_dash_of_its_own_is_the_whole_title(self):
        """Tagged A & B, "Home - Extended Mix", its file "B - Home - Extended Mix.mp3": the gone
        "A & B - Home - Extended Mix.mp3" line beside it is that song."""
        new, old = "B - Home - Extended Mix.mp3", "A & B - Home - Extended Mix.mp3"
        gone, after, before = self._renamed(moved=False, first=new, old=old,
                                            tags={new: {"artist": "A & B", "title": "Home - Extended Mix"}})
        self.assertEqual(before[0], "fixable")
        for lines in after.values():
            self.assertEqual(lines, [f"EDM/Electro/{new}"])

    def test_a_line_at_a_songs_own_place_waits_for_its_file(self):
        """ "EDM/01 Intro.mp3" is a song of the library whose file isn't on the USB yet: the run keeps the line as
        that song's, so a record that a flat "01 Intro.mp3" became "Outro.mp3" (filed in EDM) never settles it."""
        own = "EDM/01 Intro.mp3"
        gone, after, before = self._renamed(moved="01 Intro.mp3", first="Outro.mp3", folder="EDM",
                                            old="01 Intro.mp3", here=own, elsewhere=(own,), off=(own,))
        self.assertEqual(before, ("yours", ""))
        for lines in after.values():
            self.assertIn(own, lines)

    def test_a_rekordbox_copy_of_a_list_is_no_fault_beside_a_serato_line_left(self):
        """rekordbox's "Electro (1)" has its own line on the page (listcopies.py): never a fix the run doesn't do."""
        import shutil
        gone, after, before = self._renamed(moved=False)
        sub = os.path.join(self.usb, "_Serato_", "Subcrates")
        shutil.copy(os.path.join(sub, serato.FOLDER + "%%Electro.crate"), os.path.join(sub, serato.FOLDER + "%%Electro (1).crate"))
        found = {"rekordbox": {"Electro": 1, "Electro (1)": 1}, "Serato": {"Electro": 2, "Electro (1)": 2}}
        with mock.patch.object(health, "crate_lists", lambda usb: found):
            got = self.check()
        where = lambda n: os.path.join(self.usb, health.FOLDER, n)
        self.assertEqual(got[where("Electro")], ("yours", ""))
        self.assertNotIn(where("Electro (1)"), got)

    def test_playlists_promise_only_what_the_run_does(self):
        """A crate off from the other libraries only by a line The Crate leaves: the Playlists row says so and is
        his ("yours"), never "the next deck run writes it again"; a count off for any other reason stays fixable."""
        gone, after, before = self._renamed(moved=False)
        found = {"Engine DJ": {"Electro": 1, "House": 1}, "Serato": {"Electro": 2, "House": 2}}
        with mock.patch.object(health, "crate_lists", lambda usb: found):
            got = self.check()
        where = lambda n: os.path.join(self.usb, health.FOLDER, n)
        self.assertEqual(got[where("Electro")], ("yours", ""))
        self.assertEqual(got[where("House")], ("fixable", "run"))

    def _serato(self, rels, line, moved=""):
        for r in rels:
            self.put(r, 3 + rels.index(r), where=self.crate)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/{line}"] + [f"{web}/{r}" for r in rels]))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write(moved)
        serato.write(self.usb, [{"rel": r} for r in rels], [], self.dir)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            return [t[len(web) + 1:] for t in serato.tracks(fh.read())]

    def test_a_serato_line_whose_name_two_songs_have_stays(self):
        got = self._serato(["EDM/x.mp3", "House/x.mp3"], "Old/x.mp3")
        self.assertIn("Old/x.mp3", got)  # (which of the two it was isn't known: his to settle)

    def test_a_serato_line_follows_the_crates_own_move_by_its_place(self):
        got = self._serato(["EDM/x.mp3", "House/x.mp3"], "Old/x.mp3", "Old/x.mp3\tHouse/x.mp3\n")
        self.assertEqual(got, ["House/x.mp3", "EDM/x.mp3"])

    def test_a_serato_line_no_proof_ties_to_a_song_stays_and_is_his(self):
        """A gone line is re-pointed or let go only with proof (The Crate's own records from that very place, or its
        own taking-off): a name alone is no proof ("01 Intro.mp3" is on many albums), so the line stays as he left
        it, and Health calls it his, never "fixable"."""
        for where in (self.crate, self.src):
            self.put("EDM/01 Intro.mp3", 3, where=where)
            self.put("House/Intro.mp3", 4, where=where)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        lines = [f"{web}/Old Album/01 Intro.mp3", f"{web}/Other/01 Intro.mp3", f"{web}/nobody.mp3",
                 f"{web}/EDM/01 Intro.mp3", f"{web}/House/Intro.mp3"]
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate(lines))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:  # (another album's intro renamed: not this)
            f.write("Some Album/01 Intro.mp3\tHouse/Intro.mp3\n")
        gone = [os.path.join(self.usb, web, r) for r in ("Old Album/01 Intro.mp3", "Other/01 Intro.mp3", "nobody.mp3")]
        for _ in range(2):
            got = self.check()
            self.assertEqual([got[g] for g in gone], [("yours", "")] * 3)
            serato.write(self.usb, [{"rel": "EDM/01 Intro.mp3"}, {"rel": "House/Intro.mp3"}], [], self.dir)
            with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
                self.assertEqual(serato.tracks(fh.read()), lines)  # never re-pointed nor dropped

    def test_a_serato_line_of_a_song_now_another_kind_of_file_needs_proof_too(self):
        """x.flac gone, x.mp3 listed beside it: the same name is no proof the line was that song, so the Serato step
        leaves it, and Health calls it his, never "fixable"."""
        for where in (self.crate, self.src):
            self.put("x.mp3", 3, where=where)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        lines = [f"{web}/x.flac", f"{web}/x.mp3"]
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate(lines))
        self.assertEqual(self.check()[os.path.join(self.usb, web, "x.flac")], ("yours", ""))
        serato.write(self.usb, [{"rel": "x.mp3"}], [], self.dir, self.src)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertEqual(serato.tracks(fh.read()), lines)

    def test_a_serato_line_only_in_a_crate_of_his_is_his(self):
        """The Crate's own record proves where y.mp3 went, but the line is in his own crate, which the Serato step
        never writes: his to settle, never "fixable"."""
        for where in (self.crate, self.src):
            self.put("z.mp3", 3, where=where)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, "Mine.crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/y.mp3"]))
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/z.mp3"]))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("y.mp3\tz.mp3\n")
        self.assertEqual(self.check()[os.path.join(self.usb, web, "y.mp3")], ("yours", ""))

    def test_a_serato_line_at_a_songs_mac_name_with_no_record_stays(self):
        """A gone line at Intro.mp3, a name the Mac's Intro.mp3 has (filed at EDM/ on the USB): no record of a step
        from that place, so it isn't proof of that song; the line stays as he left it, and Health calls it his."""
        for where in (self.crate, self.src):
            self.put("Mix/Intro.mp3", 4, where=where)
        self.put("Intro.mp3", 3, where=self.src)
        self.put("EDM/Intro.mp3", 3, where=self.crate)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        lines = [f"{web}/Intro.mp3", f"{web}/EDM/Intro.mp3", f"{web}/Mix/Intro.mp3"]
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate(lines))
        gone = os.path.join(self.usb, web, "Intro.mp3")
        self.assertEqual(self.check()[gone][0], "yours")
        serato.write(self.usb, [{"rel": "Intro.mp3", "at": "EDM/Intro.mp3"}, {"rel": "Mix/Intro.mp3"}], [], self.dir,
                     self.src)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertIn(f"{web}/Intro.mp3", serato.tracks(fh.read()))

    def test_a_serato_line_of_a_song_off_the_usb_is_not_fixable(self):
        """The record proves where y.mp3 went, but he took that song's copy off the USB: the Serato step holds its
        line (it can't point at a file that isn't there), so Health never calls it fixable."""
        self.put("z.mp3", 3, where=self.src)
        self.library("z.mp3")
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/y.mp3"]))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("y.mp3\tz.mp3\n")
        self.assertEqual(self.check()[os.path.join(self.usb, web, "y.mp3")][0], "yours")
        self.put("z.mp3", 3, where=self.crate)  # (its copy back on the USB: now the step settles it)
        self.assertEqual(self.check()[os.path.join(self.usb, web, "y.mp3")][0], "fixable")

    def test_a_serato_line_of_a_moved_song_off_the_usb_is_never_pointed_at_a_missing_file(self):
        """The record proves y.mp3 became z.mp3, but z.mp3 isn't on the USB: the line waits as it is (never written
        as z.mp3, a file not there), and once z.mp3's copy is there it follows."""
        self.put("z.mp3", 3, where=self.src)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/y.mp3"]))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("y.mp3\tz.mp3\n")
        serato.write(self.usb, [{"rel": "z.mp3"}], [], self.dir, self.src)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertEqual(serato.tracks(fh.read()), [f"{web}/y.mp3"])
        self.put("z.mp3", 3, where=self.crate)
        serato.write(self.usb, [{"rel": "z.mp3"}], [], self.dir, self.src)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertEqual(serato.tracks(fh.read()), [f"{web}/z.mp3"])

    def test_a_serato_line_of_a_spare_whose_song_is_off_the_usb_waits(self):
        """The Crate took Spare/x.mp3 off as a spare of x.mp3, and x.mp3 isn't on the USB either: the step keeps
        the line until x.mp3 is there, so Health never calls it fixable meanwhile."""
        import usbcopy
        self.put("x.mp3", 3, where=self.src)
        self.put("Spare/x.mp3", 2, where=self.crate)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/Spare/x.mp3"]))
        usbcopy.trashed(self.dir, self.crate, os.path.join(self.crate, "Spare/x.mp3"), "x.mp3")
        os.rename(os.path.join(self.crate, "Spare/x.mp3"), os.path.join(self.tmp, "Spare-x.mp3"))
        self.assertEqual(self.check()[os.path.join(self.usb, web, "Spare/x.mp3")][0], "yours")
        serato.write(self.usb, [{"rel": "x.mp3"}], [], self.dir, self.src)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertEqual(serato.tracks(fh.read()), [f"{web}/Spare/x.mp3"])

    def test_a_serato_line_also_in_a_crate_of_his_stays_his(self):
        """y.mp3 is in The Crate's crate and in his own: the step re-points The Crate's, never his, so the line
        stays his to settle."""
        for where in (self.crate, self.src):
            self.put("z.mp3", 3, where=where)
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        for f in (serato.FOLDER + ".crate", "Mine.crate"):
            with open(os.path.join(folder, f), "wb") as fh:
                fh.write(serato.crate([f"{web}/y.mp3", f"{web}/z.mp3"]))
        with open(os.path.join(self.dir, "dj-moved.tsv"), "w") as f:
            f.write("y.mp3\tz.mp3\n")
        self.assertEqual(self.check()[os.path.join(self.usb, web, "y.mp3")][0], "yours")

    def test_a_serato_line_follows_a_song_whose_name_is_spelled_decomposed(self):
        """safety-ok.tsv keeps Café.mp3 as the Mac spells it (decomposed): its line still follows the song's move."""
        import unicodedata
        nfd = unicodedata.normalize("NFD", "Café.mp3")
        got = self._serato([nfd], "Old/Café.mp3", "Old/Café.mp3\t" + nfd + "\n")
        self.assertEqual([unicodedata.normalize("NFC", g) for g in got], ["Café.mp3"])

    def test_a_serato_line_to_a_copy_the_crate_took_off_goes_only_with_proof(self):
        import usbcopy
        for where in (self.crate, self.src):
            self.put("x.mp3", 3, where=where)
        for f in ("Old/x.mp3", "Spare/x.mp3", "gone.mp3"):
            self.put(f, 2, where=self.crate)
        self.library("x.mp3")
        folder = os.path.join(self.usb, "_Serato_", "Subcrates")
        os.makedirs(folder)
        web = serato.place.web(self.usb)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "wb") as fh:
            fh.write(serato.crate([f"{web}/{r}" for r in ("Old/x.mp3", "Spare/x.mp3", "gone.mp3", "x.mp3")]))
        usbcopy.trashed(self.dir, self.crate, os.path.join(self.crate, "Old/x.mp3"))  # (why: not written)
        usbcopy.trashed(self.dir, self.crate, os.path.join(self.crate, "Spare/x.mp3"), "x.mp3")  # a spare of x.mp3
        usbcopy.trashed(self.dir, self.crate, os.path.join(self.crate, "gone.mp3"))  # a song he threw back
        for f in ("Old/x.mp3", "Spare/x.mp3", "gone.mp3"):
            os.rename(os.path.join(self.crate, f), os.path.join(self.tmp, f.replace("/", "-")))
        got = self.check()
        self.assertEqual(got[os.path.join(self.usb, web, "Old/x.mp3")], ("yours", ""))
        self.assertEqual(got[os.path.join(self.usb, web, "Spare/x.mp3")][0], "fixable")
        self.assertEqual(got[os.path.join(self.usb, web, "gone.mp3")][0], "fixable")
        serato.write(self.usb, [{"rel": "x.mp3"}], [], self.dir)
        with open(os.path.join(folder, serato.FOLDER + ".crate"), "rb") as fh:
            self.assertEqual(serato.tracks(fh.read()), [f"{web}/Old/x.mp3", f"{web}/x.mp3"])
        got = self.check()
        self.assertNotIn(os.path.join(self.usb, web, "Spare/x.mp3"), got)
        self.assertNotIn(os.path.join(self.usb, web, "gone.mp3"), got)

    def test_his_edits_from_an_old_row_reach_every_deck_library(self):
        """His cues off an old row reach every USB library; its older beat grid, once he presses Use it, reaches the
        USB's rekordbox (both libraries read the same analysis file), Engine and Serato on the next run, as any grid
        he sets does (gridedit.run)."""
        import cues, gridedit, test_gridedit as ge
        dead, live, said = self._old_and_new("p")
        self.assertIn("1 older beat grid kept", said)
        gridedit.use_older(self.dir, "p.mp3", was=(120.0, 331.0))
        mine = [v for v in cues.mac_read(self.db, self.src, ["p.mp3"])["p.mp3"]["cues"].values()]
        self.assertTrue(any(round(v["ms"]) == 2000 for v in mine), mine)  # (what cues.py puts on every USB library)
        carried = gridedit.load(self.dir)["p.mp3"]
        want = gridedit.norm(carried["bpm"], carried["ms"])
        theirs = dict(ge.G, first=0.3)  # every library on the USB holds the song's own analysis, not his grid
        for kind in (ge.Run, ge.UsbRekordbox):
            t = kind("setUp")
            with mock.patch.object(ge, "G", theirs):
                t.setUp()
            try:
                edits = {t.rel: carried}
                with open(os.path.join(t.d, gridedit.EDITS), "w") as f:
                    import json
                    json.dump(edits, f)
                if kind is ge.Run:
                    t.mac["have"][t.rel] = (120.0, ge.ms_of(theirs), 0)
                    said = t.go()
                    self.assertFalse([l for l in said if "PROBLEM" in l], said)
                    self.assertTrue(gridedit.same(ge.engine_grid(t.db)[0], want))
                    sbpm, spos = serato.grid(t.song)
                    self.assertTrue(gridedit.same(gridedit.norm(sbpm, spos * 1000), want))
                    self.assertEqual(set(gridedit.load(t.d)[t.rel]["done"]), {"mac", "engine@USB", "serato@USB"})
                else:
                    with mock.patch.object(gridedit, "mac_place", lambda *a: (None, None)):
                        said = gridedit.run(dict(t.job))
                    self.assertIn("grid: 1 song set in usb@LEXAR", said)
                    self.assertTrue(gridedit.same(t.usb_grid()[0], want))
            finally:
                t.doCleanups()


def load_tests(loader, tests, pattern):  # (only the tests above: not DeadRows' own again)
    return unittest.TestSuite(FixClears(n) for n in sorted(vars(FixClears)) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
