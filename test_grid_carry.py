"""A beat grid fixed in rekordbox on this Mac reaches the USB's copy of the song's analysis (rekordbox_usb.newer,
carry), keeping the cues set on a deck, and never where a deck changed the grid itself. Run with:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_grid_carry"""
import os, shutil, tempfile, unittest
from unittest import mock

import numpy as np

import anlz, beats, cues, dj_analyze, place, rekordbox_usb, tempo

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)

G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}


def cue_lists(data):
    return [p for n, p in rekordbox_usb.parts(data)[1] if n in rekordbox_usb.CUES]


class Parts(unittest.TestCase):
    def test_bare_and_with_cues(self):
        dat, _ = anlz.files(G, np.zeros((3000, 5), np.float32), "/Contents/a.mp3")
        cued = cues.anlz_apply(dat, {"hot:A": {"ms": 1000, "name": "", "color": 0}}, False)
        self.assertNotEqual(cued, dat)
        self.assertEqual(rekordbox_usb.bare(cued), rekordbox_usb.bare(dat))  # cues aside, the same analysis
        moved = rekordbox_usb.regrid(dat, tempo.fold(G, 2))
        both = rekordbox_usb.with_cues(moved, cued)
        self.assertEqual(cue_lists(both), cue_lists(cued))
        self.assertEqual(rekordbox_usb.bare(both), rekordbox_usb.bare(moved))
        self.assertEqual(int.from_bytes(both[8:12], "big"), len(both))


class Carry(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.src = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "music")
        self.mac = os.path.join(self.d, "share", "PIONEER", "USBANLZ", "abc", "def", "ANLZ0000.DAT")
        for p in (self.usb, self.src, os.path.dirname(self.mac)):
            os.makedirs(p)
        self.rel = "House/a.mp3"
        song = os.path.join(place.folder(self.usb), self.rel)
        os.makedirs(os.path.dirname(song))
        with open(song, "wb") as f:
            f.write(b"\0" * 1000)
        self.write_mac(G)
        self.job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
                    "songs": [{"rel": self.rel, "bpm": 120}], "lists": []}

    def write_mac(self, g):
        dat, ext = anlz.files(g, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(self.mac[:-3] + part, "wb") as f:
                f.write(data)

    def run_once(self, is_open=lambda: False):
        known = {self.rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=self.mac, bpm=tempo.grid(self.mac))}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            return rekordbox_usb.one(self.job, is_open=is_open)

    def usb_anlz(self):
        from sqlalchemy import text
        lib = rekordbox_usb.opened(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"))
        try:
            a, b = lib.session.execute(text("SELECT analysisDataFilePath, bpmx100 FROM content")).fetchone()
        finally:
            lib.close()
        return self.usb + a, b

    def deck_cue(self, dat):  # a hot cue set on a deck, in the USB's copy
        for part in ("DAT", "EXT"):
            with open(dat[:-3] + part, "rb") as f:
                data = f.read()
            with open(dat[:-3] + part, "wb") as f:
                f.write(cues.anlz_apply(data, {"hot:A": {"ms": 4321, "name": "", "color": 0}}, part == "EXT"))

    def read(self, p):
        with open(p, "rb") as f:
            return f.read()

    def test_fix_on_the_mac_reaches_the_usb_and_deck_cues_stay(self):
        self.run_once()
        dat, b = self.usb_anlz()
        self.assertEqual(b, 12000)
        self.deck_cue(dat)
        before = {p: cue_lists(self.read(dat[:-3] + p)) for p in ("DAT", "EXT")}
        self.assertEqual(self.run_once(), "")  # nothing to do: a cue set on a deck is not a change to carry
        self.write_mac(tempo.fold(G, 2))  # you fix the grid in rekordbox on this Mac
        said = self.run_once()
        self.assertIn("beat grid updated on 1 song", said)
        self.assertEqual(tempo.grid(dat), 24000)
        self.assertEqual(self.usb_anlz()[1], 24000)
        self.assertEqual({p: cue_lists(self.read(dat[:-3] + p)) for p in ("DAT", "EXT")}, before)
        self.assertEqual(rekordbox_usb.bare(self.read(dat)),
                         rekordbox_usb.bare(rekordbox_usb.repath(self.read(self.mac), rekordbox_usb.device(
                             self.rel, place.web(self.usb)))))
        self.assertTrue(any(f.startswith("grids-anlz-") for f in os.listdir(self.job["backups"])))
        self.assertEqual(self.run_once(), "")  # and once is enough

    def test_grid_moved_on_a_deck_is_left_alone(self):
        self.run_once()
        dat, _ = self.usb_anlz()
        deck = rekordbox_usb.regrid(self.read(dat), tempo.fold(G, 0.5))  # a deck re-gridded it on the USB
        with open(dat, "wb") as f:
            f.write(deck)
        self.write_mac(tempo.fold(G, 2))
        said = self.run_once()
        self.assertNotIn("beat grid updated", said)
        self.assertEqual(self.read(dat), deck)

    def test_copy_from_before_this_is_learned_then_followed(self):
        self.run_once()
        os.remove(os.path.join(self.d, rekordbox_usb.COPIED))  # a USB filled before The Crate kept fingerprints
        self.run_once()  # the USB's copy matches the Mac's: noted as The Crate's
        dat, _ = self.usb_anlz()
        self.write_mac(tempo.fold(G, 2))
        self.assertIn("beat grid updated on 1 song", self.run_once())
        self.assertEqual(tempo.grid(dat), 24000)

    def test_not_while_rekordbox_is_open(self):
        self.run_once()
        dat, _ = self.usb_anlz()
        was = self.read(dat)
        self.write_mac(tempo.fold(G, 2))
        self.assertEqual(self.run_once(is_open=lambda: True), rekordbox_usb.OPEN)
        self.assertEqual(self.read(dat), was)
        self.assertIn("beat grid updated on 1 song", self.run_once())

    def test_deck_putting_back_an_older_copy_is_left_alone(self):  # (only the last copy counts)
        self.run_once()
        dat, _ = self.usb_anlz()
        first = self.read(dat)
        self.write_mac(tempo.fold(G, 2))
        self.assertIn("beat grid updated on 1 song", self.run_once())
        with open(dat, "wb") as f:
            f.write(first)  # the grid moved back on a deck to the one first copied
        self.assertNotIn("beat grid updated", self.run_once())
        self.assertEqual(self.read(dat), first)

    def test_a_failed_change_takes_off_new_files_too(self):
        self.run_once()
        dat, _ = self.usb_anlz()
        os.remove(dat[:-3] + "EXT")  # the USB's copy had no .EXT; the Mac's newer analysis has one
        self.run_once()  # (learned as The Crate's: the Mac has every file the USB has)
        made, seen = rekordbox_usb.copies(self.job)
        made[dat] = rekordbox_usb.print_files(dat)
        rekordbox_usb.keep_copies(self.job, made, seen, None)
        was = self.read(dat)
        self.write_mac(tempo.fold(G, 2))
        carry, grid, after = rekordbox_usb.carry, tempo.grid, []

        def then_fail(*a):  # the library change fails once the files are written
            after.append(1)
            return carry(*a)
        with mock.patch.object(rekordbox_usb, "carry", then_fail), mock.patch.object(
                tempo, "grid", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")) if after else grid(*a, **k)):
            with self.assertRaises(RuntimeError):
                self.run_once()
        self.assertTrue(after)
        self.assertEqual(self.read(dat), was)
        self.assertFalse(os.path.exists(dat[:-3] + "EXT"))

    def test_edited_in_rekordbox_on_the_usb_engine_follows_and_nothing_is_written_over(self):
        self.run_once()
        dat, _ = self.usb_anlz()
        mine = rekordbox_usb.edited(self.job, {self.rel: {"anlz": self.mac}})
        self.assertEqual(mine, {})  # as The Crate copied it
        moved = rekordbox_usb.regrid(self.read(dat), tempo.fold(G, 0.5))  # you move the grid in rekordbox, Devices
        with open(dat, "wb") as f:
            f.write(moved)
        self.assertEqual(rekordbox_usb.edited(self.job, {self.rel: {"anlz": self.mac}}), {self.rel: dat})
        os.utime(self.mac)  # rekordbox on this Mac analysed it again since: that one is newer
        os.utime(dat, (1, 1))
        self.assertEqual(rekordbox_usb.edited(self.job, {self.rel: {"anlz": self.mac}}), {})
        self.write_mac(tempo.fold(G, 2))
        os.utime(dat, (2e9, 2e9))
        self.assertNotIn("beat grid updated", self.run_once())
        self.assertEqual(self.read(dat), moved)
        song = {"rel": self.rel, "size": 1, "mtime": 1, "own_grid": G}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {
                self.rel: dict(rekordbox_usb.BLANK, anlz=self.mac, bpm=tempo.grid(self.mac))}):
            note = tempo.settle(dict(self.job, songs=[song]))[0]
        self.assertAlmostEqual(tempo.grid_said(note, song)["bpm"], 60, 1)  # Engine DJ gets the USB's grid

    def test_a_song_in_a_shared_folder_is_found_too(self):  # (rekordbox_usb.free: ANLZ0001.DAT and on)
        self.run_once()
        dat, _ = self.usb_anlz()
        second = dat[:-8] + "ANLZ0001.DAT"
        with open(second, "wb") as f:
            f.write(rekordbox_usb.regrid(self.read(dat), tempo.fold(G, 0.5)))
        os.rename(dat, dat + ".away")
        self.assertEqual(rekordbox_usb.edited(self.job, {self.rel: {"anlz": self.mac}}), {self.rel: second})


    def test_smart_cues_still_let_rekordboxs_analysis_in_keeping_the_cues(self):  # (cues.py's own writes)
        crate = os.path.join(self.d, "crate", "a.DAT")
        os.makedirs(os.path.dirname(crate))
        dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
        for part, data in (("DAT", dat), ("EXT", ext)):
            with open(crate[:-3] + part, "wb") as f:
                f.write(data)
        self.job["songs"][0]["grid_anlz"] = crate
        known = {self.rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=crate, ours=True, bpm=12000)}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            rekordbox_usb.one(self.job, is_open=lambda: False)
        dat, _ = self.usb_anlz()
        self.assertEqual(rekordbox_usb.bare(self.read(dat)), rekordbox_usb.bare(rekordbox_usb.repath(
            self.read(crate), rekordbox_usb.place_of(dat))))  # The Crate's own analysis is there
        self.deck_cue(dat)  # smart cues (cues.py)
        cued = [cue_lists(self.read(dat[:-3] + p)) for p in ("DAT", "EXT")]
        with open(self.mac[:-3] + "2EX", "wb") as f:  # rekordbox's own, with its 3-band waveform
            f.write(self.read(self.mac[:-3] + "EXT"))
        self.run_once()
        dat, _ = self.usb_anlz()
        self.assertTrue(os.path.isfile(dat[:-3] + "2EX"))
        self.assertEqual([cue_lists(self.read(dat[:-3] + p)) for p in ("DAT", "EXT")], cued)  # the cues stay
        self.assertEqual(rekordbox_usb.bare(self.read(dat)), rekordbox_usb.bare(self.read(self.mac)))

    def test_a_copy_with_cues_is_still_ours_once_its_grid_is_drawn_again(self):
        """An MP3 whose start wasn't known: its grid and waveforms are drawn again, later by its start. The USB's copy
        of the ones before, with cues set on it since, isn't a grid moved in rekordbox: it gets the new one."""
        with tempfile.TemporaryDirectory() as d:
            usb, home, path = os.path.join(d, "LEXAR"), os.path.join(d, "grids"), "/Contents/a.mp3"
            os.makedirs(usb)
            mac = os.path.join(home, "a" * 16, "ANLZ0000.DAT")
            W = np.arange(15000, dtype=np.float32).reshape(3000, 5) % 7 / 7
            new = {**G, "lead": 0.048}

            def drawn(had, g):
                with mock.patch.object(beats, "analyse", lambda p, rate=0: (dict(g), W)), \
                        mock.patch.object(dj_analyze, "third", lambda p: None):
                    return dj_analyze.one((d, "a.mp3", had, home, "a" * 16, bool(had.get("grid")), False))[1]
            had = drawn({"bpm": 120, "bpm2": 120}, {**G, "lead": 0.0})
            made = set()
            a = rekordbox_usb.analysis(usb, mac, path, made=made)
            for part in ("DAT", "EXT"):
                data = self.read(usb + a[:-3] + part)
                with open(usb + a[:-3] + part, "wb") as f:
                    f.write(cues.anlz_apply(data, {"hot:A": {"ms": 1000, "name": "", "color": 0}}, part == "EXT"))
            os.utime(usb + a, (2e9, 2e9))
            job = {"usb": usb, "dir": d, "songs": [{"rel": "a.mp3", "at": "a.mp3", "grid_anlz": mac}]}
            for _ in range(2):  # (and drawn once more: still known by the first)
                had = drawn(had, new)
                self.assertEqual(had["grid"]["lead"], 0.048)
                self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, made=made))
                self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, had["grid"], made))  # (so it's filled)
                with mock.patch.object(rekordbox_usb.place, "web", lambda u: "Contents"):
                    self.assertEqual(rekordbox_usb.edited(job, {}), {})
            with open(usb + a, "r+b") as f:  # (one moved in rekordbox on the USB is his, as before)
                data = rekordbox_usb.swap(f.read(), b"PQTZ", anlz.pqtz({**G, "first": G["first"] + 0.1}))
                f.seek(0), f.truncate(), f.write(data)
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, made=made))

    def test_a_waveform_changed_on_the_usb_still_isnt_ours(self):  # (only cue lists are set aside)
        with tempfile.TemporaryDirectory() as d:
            usb, mac = os.path.join(d, "LEXAR"), os.path.join(d, "ANLZ0000.DAT")
            os.makedirs(usb)
            dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            made, path = set(), "/Contents/a.mp3"
            a = rekordbox_usb.analysis(usb, mac, path, made=made)
            for part in ("DAT", "EXT"):
                with open(usb + a[:-3] + part, "rb") as f:
                    data = f.read()
                with open(usb + a[:-3] + part, "wb") as f:
                    f.write(cues.anlz_apply(data, {"hot:A": {"ms": 1000, "name": "", "color": 0}}, part == "EXT"))
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, made=made))
            self.assertTrue(rekordbox_usb.cues_set(usb, a, mac))
            os.utime(usb + a, (2e9, 2e9))  # (later than anything on the Mac)
            job = {"usb": usb, "dir": d, "songs": [{"rel": "a.mp3", "at": "a.mp3", "grid_anlz": mac}]}
            with mock.patch.object(rekordbox_usb.place, "web", lambda u: "Contents"):
                self.assertEqual(rekordbox_usb.edited(job, {}), {})  # cues alone: no grid moved on the USB
            _, other = anlz.files(G, np.ones((3000, 5), np.float32), "/x/a.mp3")
            with open(usb + a[:-3] + "EXT", "wb") as f:
                f.write(rekordbox_usb.repath(other, path))
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, made=made))


    def test_analysis_from_another_usb_still_chosen_by_its_cues(self):  # (rekordbox_usb.cued, one file)
        friend = os.path.join(self.d, "friend", "ANLZ0000.DAT")
        os.makedirs(os.path.dirname(friend))
        for part in ("DAT", "EXT"):
            with open(friend[:-3] + part, "wb") as f:
                f.write(self.read(self.mac[:-3] + part))
        self.deck_cue(friend)
        known = {self.rel: dict(rekordbox_usb.BLANK, anlz=self.mac)}
        out = rekordbox_usb.carried({"songs": [{"rel": self.rel, "anlz": friend}]}, known)
        self.assertEqual(out[self.rel]["anlz"], friend)  # (the Mac's has no cues; the one that came along has)


    def test_an_ext_file_new_to_the_usb_gets_the_usbs_cues(self):  # (not the Mac's, which would win)
        usb = os.path.join(self.usb, "PIONEER", "USBANLZ", "P001", "00000001", "ANLZ0000.DAT")
        os.makedirs(os.path.dirname(usb))
        with open(usb, "wb") as f:
            f.write(self.read(self.mac))
        with open(usb, "rb") as f:
            data = f.read()
        with open(usb, "wb") as f:
            f.write(cues.anlz_apply(data, {"hot:A": {"ms": 4321, "name": "", "color": 0}}, False))
        for part in ("DAT", "EXT"):  # the Mac's own hot cue A, elsewhere
            with open(self.mac[:-3] + part, "rb") as f:
                data = f.read()
            with open(self.mac[:-3] + part, "wb") as f:
                f.write(cues.anlz_apply(data, {"hot:A": {"ms": 1000, "name": "", "color": 0}}, part == "EXT"))
        added = rekordbox_usb.carry(self.usb, usb[len(self.usb):], self.mac, "/Contents/House/a.mp3")
        self.assertEqual(added, [usb[:-3] + "EXT"])
        got = cues.anlz_read(self.usb, {"a": {"anlz": usb[len(self.usb):]}})["a"]["cues"]
        self.assertEqual(got["hot:A"]["ms"], 4321)


class Own(unittest.TestCase):
    def test_a_grid_moved_on_the_usb_in_the_crates_own_analysis_is_not_ours(self):
        with tempfile.TemporaryDirectory() as d:
            usb, mac = os.path.join(d, "LEXAR"), os.path.join(d, "ANLZ0000.DAT")
            os.makedirs(usb)
            dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            made, path = set(), "/Contents/a.mp3"
            a = rekordbox_usb.analysis(usb, mac, path, G, made=made)
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, made=made))
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, G, made))
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, tempo.fold(G, 2), made))  # The Crate's own: x2
            rekordbox_usb.analysis(usb, mac, path, tempo.fold(G, 2), a, made)
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, tempo.fold(G, 2), made))
            with open(usb + a, "rb") as f:
                moved = rekordbox_usb.regrid(f.read(), G)  # you put it back in rekordbox, on the USB
            with open(usb + a, "wb") as f:
                f.write(moved)
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, made=made))  # left as it is
            self.assertEqual(rekordbox_usb.edited({"usb": usb, "dir": d, "songs": []}, {}), {})

    def test_a_moved_song_stays_ours(self):  # (a layout change, or its MP3 in its place, is no deck edit)
        with tempfile.TemporaryDirectory() as d:
            usb, mac = os.path.join(d, "LEXAR"), os.path.join(d, "ANLZ0000.DAT")
            os.makedirs(usb)
            dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            made, path, x2 = set(), "/Contents/a.mp3", tempo.fold(G, 2)
            a = rekordbox_usb.analysis(usb, mac, path, x2, made=made)
            rekordbox_usb.readdress(usb, a, "/Contents/Dubstep/a.mp3", made)
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, "/Contents/Dubstep/a.mp3", x2, made))
            to, _ = rekordbox_usb.resited(usb, a, "/Contents/Dubstep/a.mp3")
            copied = {usb + a: "fp"}
            rekordbox_usb.resited_marks(usb, a, to, made, copied)
            self.assertNotEqual(to, a)
            self.assertTrue(rekordbox_usb.ours(usb, to, mac, "/Contents/Dubstep/a.mp3", x2, made))
            self.assertEqual(copied[usb + to], "fp")

    def test_a_moved_song_with_a_grid_a_deck_put_back_stays_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            usb, mac = os.path.join(d, "LEXAR"), os.path.join(d, "ANLZ0000.DAT")
            os.makedirs(usb)
            dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            made, path = set(), "/Contents/a.mp3"
            a = rekordbox_usb.analysis(usb, mac, path, tempo.fold(G, 2), made=made)
            with open(usb + a, "rb") as f:
                back = rekordbox_usb.regrid(f.read(), G)  # a deck puts the Mac's grid back
            with open(usb + a, "wb") as f:
                f.write(back)
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, made=made))
            to, _ = rekordbox_usb.resited(usb, a, "/Contents/Dubstep/a.mp3")
            rekordbox_usb.resited_marks(usb, a, to, made, {})
            rekordbox_usb.readdress(usb, to, "/Contents/Dubstep/a.mp3", made)
            self.assertFalse(rekordbox_usb.ours(usb, to, mac, "/Contents/Dubstep/a.mp3", made=made))

    def test_one_written_before_grid_notes_still_counts_as_ours(self):  # (and another song's note changes nothing)
        with tempfile.TemporaryDirectory() as d:
            usb, mac = os.path.join(d, "LEXAR"), os.path.join(d, "ANLZ0000.DAT")
            os.makedirs(usb)
            dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), "/x/a.mp3")
            for part, data in (("DAT", dat), ("EXT", ext)):
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            made, path = set(), "/Contents/a.mp3"
            a = rekordbox_usb.analysis(usb, mac, path, G, made=made)
            old = {m for m in made if not m.startswith(rekordbox_usb.GRID)}  # as an older The Crate kept them
            old.add(rekordbox_usb.GRID + "LEXAR/PIONEER/USBANLZ/P999/00000001/ANLZ0000.DAT|x")
            self.assertTrue(rekordbox_usb.ours(usb, a, mac, path, made=old))
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, tempo.fold(G, 2), old))  # (so x2 is written)
            with open(usb + a, "rb") as f:
                moved = rekordbox_usb.regrid(f.read(), tempo.fold(G, 2))
            with open(usb + a, "wb") as f:
                f.write(moved)
            self.assertFalse(rekordbox_usb.ours(usb, a, mac, path, made=old))  # a grid unlike its own: left alone
            os.utime(usb + a, (2e9, 2e9))
            job = {"usb": usb, "dir": d, "songs": [{"rel": "a.mp3", "at": "a.mp3", "grid_anlz": mac}]}
            rekordbox_usb.keep_marks(job, old, set())
            with mock.patch.object(rekordbox_usb.place, "web", lambda u: "Contents"):
                self.assertEqual(list(rekordbox_usb.edited(job, {})), ["a.mp3"])  # and Engine DJ follows it


class Engine(unittest.TestCase):
    def test_engine_goes_by_the_fixed_grid(self):  # (engine.py rewrites only rows whose grid is The Crate's)
        with tempfile.TemporaryDirectory() as d:
            mac = os.path.join(d, "ANLZ0000.DAT")
            song = {"rel": "a.mp3", "size": 1, "mtime": 1, "own_grid": G}
            job = {"dir": d, "songs": [song]}

            def fix(g):
                with open(mac, "wb") as f:
                    f.write(anlz.files(g, np.zeros((3000, 5), np.float32), "/x/a.mp3")[0])
                with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {
                        "a.mp3": dict(rekordbox_usb.BLANK, anlz=mac, bpm=tempo.grid(mac))}):
                    return tempo.grid_said(tempo.settle(job)[0], song)
            self.assertAlmostEqual(fix(G)["bpm"], 120, 1)
            self.assertAlmostEqual(fix(tempo.fold(G, 2))["bpm"], 240, 1)


class FromPhone(unittest.TestCase):
    """A grid set on the phone (m.html's Grid row, through phone.sync) is kept as gridedit's, on rekordbox's clock:
    the next run carries it to every library as a grid set on the Mac would be."""
    def test_a_phone_grid_reaches_gridedit_with_its_ms(self):
        import app, gridedit
        with tempfile.TemporaryDirectory() as d:
            got = []
            with mock.patch.object(app, "DIR", d), mock.patch.object(app, "pad_shift", lambda r: 0.048), \
                    mock.patch.object(app, "settled_grid", lambda r: (120.0, 100.0)), \
                    mock.patch.object(app, "dj_change", lambda *a: got.append(("dj", a))), \
                    mock.patch.object(gridedit, "put", lambda *a, **k: got.append((a, k)) or {"bpm": a[2], "ms": a[3]}):
                app.PhoneGrid.put("House/a.mp3", {"bpm": 124.0, "t0": 0.5, "b0": 2}, "phone", t=1234.5)
        (a, k), dj = got
        self.assertEqual(a[:3], (d, "House/a.mp3", 124.0))
        self.assertAlmostEqual(a[3], (0.5 + 0.048 - 60 / 124) * 1000, places=6)  # (beat 2 back to its downbeat, shifted)
        self.assertEqual(k, {"was": (120.0, 100.0), "why": "phone", "t": 1234.5})
        self.assertEqual(dj, ("dj", ("grid", 8)))


if __name__ == "__main__":
    unittest.main()
