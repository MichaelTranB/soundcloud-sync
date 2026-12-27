"""Fix on my USB (usbfix.py): each kind of damage is found with one plain reason, only the broken part is made again,
the cues, the grid and the playlists stay, and Undo takes it back. On made-up USB folders. Run with:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_usbfix"""
import fcntl, glob, json, os, shutil, struct, subprocess, tempfile, time, unittest, wave
from unittest import mock

import numpy as np

import anlz, cues, dj_analyze, macroom, place, rekordbox_usb, tempo, usb_ask, usb_tidy, usbcopy, usbfix, usbroles

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)

SECS = 20
G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": float(SECS), "samples": SECS * 44100, "rate": 44100}
# (on the beats as anlz.files writes them, 31 ms after the first beat it is told)
SET = {"hot:A": {"ms": 2131, "name": "Intro", "color": 0}, "hot:B": {"ms": 6131, "name": "", "color": 0},
       "hot:D": {"ms": 10131, "name": "Drop", "color": 0}, "mem:131": {"ms": 131, "name": "", "color": 0}}
SAID = {k: {x: y for x, y in c.items() if y} for k, c in SET.items()}  # (as the files say them)


def sound(p, seed=1):
    x = np.random.default_rng(seed).normal(0, 3000, SECS * 44100) * np.linspace(.1, 1, SECS * 44100)
    with wave.open(p, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(x.astype("<i2").tobytes())


def drawing(cols=SECS * 150, seed=1):
    return np.random.default_rng(seed).uniform(.1, 1, (cols, 5)).astype(np.float32)


def files(path, grid=G, W=None, set_=SET):
    dat, ext = anlz.files(grid, drawing() if W is None else W, path)
    return {"DAT": cues.anlz_apply(dat, set_, False), "EXT": cues.anlz_apply(ext, set_, True), "2EX": anlz.bands(ext, path)}


def pqt2(grid=G):
    """rekordbox's own second copy of the beat grid, as it keeps it in the .EXT."""
    b = usbfix.beats_of(usbfix.split(anlz.files(grid, drawing(), "/a")[0])[b"PQTZ"])
    return b"PQT2" + struct.pack(">IIII", 56, 56, 0, 0x01000002) + bytes(4) + struct.pack(">HHI", *b[0]) + \
        struct.pack(">HHI", *b[-1]) + struct.pack(">I", len(b)) + bytes(12)


def with_part(data, tag):
    out = data + tag
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def read(p):
    with open(p, "rb") as f:
        return f.read()


class Stick(unittest.TestCase):
    RELS = ("House/a.wav", "House/b.wav")

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.dir, self.src, self.usb = (os.path.join(self.d, x) for x in ("app", "music", "vol/LEXAR"))
        for p in (self.dir, self.src, self.usb):
            os.makedirs(p)
        self.open = set()
        for p in (mock.patch.dict(os.environ, {"VOLUMES": os.path.join(self.d, "vol"), "CRATE_UUIDS": json.dumps({self.usb: "S1"}),
                                               "REKORDBOX_DB": "/nonexistent-crate-test/master.db"}),
                  mock.patch.object(usb_tidy, "decks_open", lambda: set(self.open)),
                  mock.patch.object(macroom, "free", lambda p, need=0: 10 ** 12)):
            p.start()
            self.addCleanup(p.stop)
        with open(os.path.join(self.dir, "usb.txt"), "w") as f:
            f.write("LEXAR")
        usbroles.set_role(self.dir, self.usb, "main"), usb_ask.answer(self.dir, self.usb, True)
        known = {}
        for i, rel in enumerate(self.RELS):
            mac = os.path.join(self.d, "share", str(i), "ANLZ0000.DAT")
            for p in (os.path.dirname(mac), os.path.dirname(os.path.join(self.src, rel)),
                      os.path.dirname(os.path.join(place.folder(self.usb), rel))):
                os.makedirs(p, exist_ok=True)
            sound(os.path.join(self.src, rel), i)
            shutil.copy2(os.path.join(self.src, rel), os.path.join(place.folder(self.usb), rel))
            for part, data in files("/x/" + rel).items():
                with open(mac[:-3] + part, "wb") as f:
                    f.write(data)
            known[rel] = dict(rekordbox_usb.BLANK, db=7, id=11 + i, link=1, anlz=mac, bpm=tempo.grid(mac))
        job = {"usb": self.usb, "src": self.src, "dir": self.dir, "backups": os.path.join(self.d, "made"),
               "songs": [{"rel": r, "bpm": 120} for r in self.RELS], "lists": [["Set", list(self.RELS)]]}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            rekordbox_usb.one(job, is_open=lambda: False)
        shutil.rmtree(os.path.join(self.d, "share"))  # (nothing of the Mac's helps unless a test says so)
        rows, _ = usbfix.library(self.usb)
        self.keys = [next(k for k in rows if k.endswith(r)) for r in self.RELS]
        self.key, self.rows = self.keys[0], rows
        self.base = {k: self.usb + rows[k]["anlz"][:-3] for k in self.keys}
        self.fill(rows)
        for k in self.keys:
            for part, data in files("/" + k).items():
                self.write(self.base[k] + part, data)
        self.old()

    def fill(self, rows):
        """The song as the USB's library has it: its length, tempo and cues."""
        from sqlalchemy import text
        lib = rekordbox_usb.opened(cues.usb_db(self.usb))
        try:
            lib.session.execute(text("UPDATE content SET length = :n, bpmx100 = 12000"), {"n": SECS})
            lib.session.commit()
        finally:
            lib.close()
        self.rows = usbfix.library(self.usb)[0]

    def write(self, p, data):
        with open(p, "wb") as f:
            f.write(data)
        self.old()

    def old(self):
        for top, _, names in os.walk(self.usb):
            for p in [top] + [os.path.join(top, n) for n in names]:
                os.utime(p, (time.time() - 500,) * 2)

    def at(self, part, key=None):
        return self.base[key or self.key] + part

    def found(self):
        self.old()
        return usbfix.find(self.dir, self.usb)[0]

    def fix(self, keys=None):
        self.old()
        return usbfix.fix(self.dir, self.src, self.usb, keys or [self.key])

    def whole(self, keep=("DAT", "EXT", "2EX")):
        """The song is right again and says the same cues and grid; the parts named are byte for byte as they were."""
        self.old()
        self.assertEqual(self.found(), {})
        good = files("/" + self.key)
        for part in keep:
            self.assertEqual(read(self.at(part)), good[part], part)
        self.assertEqual(cues.anlz_merged({"x.DAT": read(self.at("DAT")), "x.EXT": read(self.at("EXT"))}), SAID)
        self.assertEqual(usbfix.split(read(self.at("DAT")))[b"PQTZ"], usbfix.split(good["DAT"])[b"PQTZ"])
        self.assertFalse(glob.glob(os.path.join(os.path.dirname(self.at("DAT")), "*tmp*")))

    def one(self, why, kind):
        got = self.found()
        self.assertEqual({k: (v["why"], v["kind"]) for k, v in got.items()}, {self.key: (why, kind)})
        return got[self.key]


class Damage(Stick):
    def test_a_whole_stick_says_nothing(self):
        self.assertEqual(self.found(), {})

    def test_no_three_band_waveform(self):
        os.remove(self.at("2EX"))
        s = self.one("Part of its waveform is missing", "wave")
        self.assertEqual(s["rel"], self.RELS[0])
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole()

    def test_no_detail_waveform_is_drawn_from_the_song(self):
        os.remove(self.at("EXT"))
        self.one("Part of its waveform is missing", "wave")
        got = self.fix()
        self.assertEqual(got["fixed"], [self.key], got)
        self.assertEqual(self.found(), {})
        self.assertEqual(read(self.at("2EX")), files("/" + self.key)["2EX"])
        merged = cues.anlz_merged({"x.DAT": read(self.at("DAT")), "x.EXT": read(self.at("EXT"))})
        self.assertEqual({k: v["ms"] for k, v in merged.items() if k != "hot:D"},
                         {k: v["ms"] for k, v in SET.items() if k != "hot:D"})

    def test_no_grid_file_comes_back_from_the_second_grid(self):
        self.write(self.at("EXT"), with_part(read(self.at("EXT")), pqt2()))
        before = read(self.at("EXT"))
        os.remove(self.at("DAT"))
        self.one("Its beat grid is missing", "grid")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.assertEqual(read(self.at("EXT")), before)
        self.whole(keep=("2EX",))

    def test_no_grid_file_comes_back_from_this_files_own_backup(self):
        good = files("/" + self.key)["DAT"]
        os.makedirs(os.path.join(self.dir, "dj-backups"))
        to = cues.anlz_backup(self.usb, [self.at("DAT")], os.path.join(self.dir, "dj-backups"), "cues")
        self.assertTrue(to)
        self.write(self.at("DAT"), good[:300])
        self.one("Its beat grid is damaged", "grid")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole(keep=("EXT", "2EX"))

    def test_no_copy_of_the_grid_leaves_the_song_and_says_why(self):
        os.remove(self.at("DAT"))
        got = self.fix()
        self.assertEqual(got["failed"], {self.key: "There's no copy of its beat grid. Analyze it in rekordbox."})
        self.assertFalse(os.path.exists(self.at("DAT")))
        self.assertEqual(got["undo"], "")

    def test_an_older_grid_on_the_mac_is_never_taken(self):
        home = os.path.join(self.dir, dj_analyze.GRIDS, "g1")
        os.makedirs(home)
        with open(os.path.join(home, "ANLZ0000.DAT"), "wb") as f:  # (the grid before his: half a beat away)
            f.write(files("/" + self.key, dict(G, first=0.35))["DAT"])
        with open(os.path.join(self.dir, "dj-analysis.json"), "w") as f:
            json.dump({self.RELS[0]: {"grid_id": "g1"}}, f)
        usbcopy.put(self.dir, place.folder(self.usb), os.path.join(self.usb, self.key), self.RELS[0])
        os.remove(self.at("DAT"))
        self.assertIn("no copy of its beat grid", self.fix()["failed"][self.key])
        with open(os.path.join(home, "ANLZ0000.DAT"), "wb") as f:  # (his own: every cue sits on it)
            f.write(files("/" + self.key)["DAT"])
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole(keep=("EXT", "2EX"))

    def test_waveform_of_another_length(self):
        for part, data in files("/" + self.key, W=drawing(1500)).items():
            if part != "DAT":
                self.write(self.at(part), data)
        self.one("Its waveform doesn't fit the song", "wave")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole(keep=())
        self.assertAlmostEqual(usbfix.facts(read(self.at("EXT")), "EXT")["n"], SECS * 150, delta=5)

    def test_three_band_waveform_of_another_length(self):
        self.write(self.at("2EX"), files("/a", W=drawing(1500))["2EX"])
        self.one("Its waveform doesn't fit the song", "wave")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole()

    def test_a_cue_list_of_an_impossible_length(self):
        d = bytearray(read(self.at("DAT")))
        i = d.index(b"PCOB")
        d[i + 8:i + 12] = struct.pack(">I", struct.unpack(">I", d[i + 8:i + 12])[0] - 56)
        self.write(self.at("DAT"), bytes(d))
        self.one("Its cue list is damaged", "cues")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole()

    def test_a_waveform_cut_short_in_the_file(self):
        self.write(self.at("2EX"), read(self.at("2EX"))[:2000])
        self.one("Part of its waveform is damaged", "wave")
        self.assertEqual(self.fix()["fixed"], [self.key])
        self.whole()

    def test_a_file_written_just_now_is_left_till_it_settles(self):
        os.remove(self.at("2EX"))
        self.old(), os.utime(self.at("EXT"))
        self.assertEqual(usbfix.find(self.dir, self.usb)[0], {})

    def test_the_second_look_reads_no_file_again(self):
        _, seen = usbfix.find(self.dir, self.usb)
        with mock.patch.object(usbfix, "looked", side_effect=AssertionError("read again")), \
                mock.patch.object(usbfix, "empty", side_effect=AssertionError("read again")):
            self.assertEqual(usbfix.find(self.dir, self.usb, json.loads(json.dumps(seen)))[0], {})

    def test_a_song_only_rekordbox_can_analyse_is_no_problem(self):
        for part in usbfix.PARTS:
            os.remove(self.at(part))
        from sqlalchemy import text
        lib = rekordbox_usb.opened(cues.usb_db(self.usb))
        lib.session.execute(text("UPDATE content SET analysisDataFilePath = '' WHERE content_id = :i"),
                            {"i": self.rows[self.key]["id"]})
        lib.session.commit(), lib.close()
        self.old()
        self.assertEqual(self.found(), {})


    def test_a_whole_ext_decides_the_cues_when_the_dats_list_is_damaged(self):
        """A cue moved, and one deleted, since the library and the .DAT were written: neither comes back."""
        now = {**{k: v for k, v in SET.items() if k != "hot:B"}, "hot:A": {"ms": 3131, "name": "Intro", "color": 0}}
        self.write(self.at("EXT"), cues.anlz_apply(read(self.at("EXT")), now, True))
        dat = bytearray(read(self.at("DAT")))
        i = dat.index(b"PCOB")
        dat[i + 8:i + 12] = struct.pack(">I", 1 << 20)
        self.write(self.at("DAT"), bytes(dat))
        self.one("Its cue list is damaged", "cues")
        ext = read(self.at("EXT"))
        with mock.patch.object(usbfix.Run, "others", lambda *a: []):
            self.assertEqual(self.fix()["fixed"], [self.key])
        self.assertEqual(read(self.at("EXT")), ext)
        self.assertEqual({k: v["ms"] for k, v in cues.anlz_cues(read(self.at("DAT"))).items() if k in ("hot:A", "hot:B")},
                         {"hot:A": 3131})

    def test_a_whole_dat_decides_what_it_holds_when_the_ext_is_gone(self):
        now = {k: v for k, v in SET.items() if k != "hot:B"}
        dat = cues.anlz_apply(read(self.at("DAT")), now, False)
        run = mock.Mock(cues={1: SET})
        got = usbfix.cues_of(run, self.key, {"id": 1}, dat, b"", {"EXT": "missing"}, [])
        self.assertEqual((sorted(got), got["hot:A"].get("name")), (sorted(now), "Intro"))

    def test_a_cue_moved_in_the_dat_alone_stays_where_it_is(self):
        """Hot cue A at a new place in the whole .DAT; the damaged .EXT and the library still say the old one."""
        now = {**SET, "hot:A": {**SET["hot:A"], "ms": 3131}}
        got = usbfix.cues_of(mock.Mock(cues={1: SET}), self.key, {"id": 1}, cues.anlz_apply(read(self.at("DAT")), now, False),
                             read(self.at("EXT")), {"EXT": "cues"}, [])
        self.assertEqual((sorted(got), got["hot:A"]["ms"], got["hot:A"].get("name")),
                         (sorted(SET), 3131, SET["hot:A"].get("name")))

    def test_a_grid_from_before_it_was_changed_never_comes_back(self):
        import gridedit, rekordbox_usb
        row, d = {"anlz": self.at("DAT")[len(self.usb):], "bpm": 120}, read(self.at("DAT"))
        old = os.path.join(self.d, "old.DAT")
        self.write(old, d)
        run, job = mock.Mock(dir=self.dir, usb=self.usb), {"dir": self.dir}
        self.assertTrue(usbfix.grid_of(run, row, b"", b"", {}, [("usb", old)]))
        mk = set()
        rekordbox_usb.keep_grid(mk, rekordbox_usb.grid_mark(self.usb, row["anlz"], d.replace(
            usbfix.split(d)[b"PQTZ"], usbfix.split(d)[b"PQTZ"][:-1] + b"\x01")))
        rekordbox_usb.keep_marks(job, mk, set())
        self.assertEqual(usbfix.grid_of(run, row, b"", b"", {}, [("usb", old)]), b"")

    def test_a_beat_grid_with_no_beats_is_none(self):
        d = read(self.at("DAT"))
        g = usbfix.split(d)[b"PQTZ"]
        none = g[:8] + struct.pack(">I", 24) + g[12:20] + bytes(4)
        i = d.index(g)
        d = d[:i] + none + d[i + len(g):]
        self.assertEqual(usbfix.facts(d[:8] + struct.pack(">I", len(d)) + d[12:], "DAT")["bad"], "broken")

    def test_a_library_path_out_of_the_usb_is_never_touched(self):
        away = os.path.join(self.d, "vol", "out.wav")
        shutil.copy2(os.path.join(self.src, self.RELS[0]), away)
        os.symlink(self.d, os.path.join(self.usb, "link"))
        top, real = os.path.realpath(self.usb), {}
        for key, ok in ((self.key, True), ("../out.wav", False), ("House/../../out.wav", False), ("link/vol/out.wav", False),
                        ("/etc/x.wav", False), ("House/not-there.wav", True), ("PIONEER/rekordbox/exportLibrary.db", False)):
            self.assertEqual(usbfix.inside(self.usb, top, key, real), ok, key)
        os.remove(os.path.join(self.usb, self.key))
        os.symlink(away, os.path.join(self.usb, self.key))
        self.assertNotIn(self.key, usbfix.library(self.usb)[0])


class Song(Stick):
    def setUp(self):
        super().setUp()
        self.p = os.path.join(self.usb, self.key)
        self.good = read(self.p)

    def passed(self):
        """The copy on the Mac passed the safety check, and The Crate put it on the USB."""
        with open(os.path.join(self.dir, usb_tidy.CHECKED), "w") as f:
            for r in self.RELS:
                st = os.stat(os.path.join(self.src, r))
                f.write(f"{r}\t{st.st_size}\t{int(st.st_mtime)}\n")
        for k, r in zip(self.keys, self.RELS):
            usbcopy.put(self.dir, place.folder(self.usb), os.path.join(self.usb, k), r,
                        mac=os.path.join(self.src, r))

    def test_missing_empty_and_cut_short(self):
        self.passed()
        for why, data in (("missing", None), ("empty", b""), ("empty", bytes(len(self.good))),
                          ("cut short", self.good[:len(self.good) // 2])):
            with self.subTest(why):
                os.remove(self.p) if data is None else self.write(self.p, data)
                self.one("The song file is " + why, "file")
                got = self.fix()
                self.assertEqual(got["fixed"], [self.key], got)
                self.assertEqual(read(self.p), self.good)
                self.whole()

    def test_undo_puts_the_old_song_file_back(self):
        self.passed()
        self.write(self.p, self.good[:9000])
        got = self.fix()
        self.assertEqual(usbfix.undo(self.dir, self.usb, got["undo"]), {"n": 1, "left": 0, "stop": ""})
        self.assertEqual(read(self.p), self.good[:9000])

    def test_no_good_copy_says_so(self):
        self.passed()
        mac = os.path.join(self.src, self.RELS[0])
        os.rename(mac, mac + "x")
        os.remove(self.p)
        self.assertEqual(self.fix()["failed"], {self.key: "There's no good copy of it on your Mac."})
        os.rename(mac + "x", mac)
        os.remove(os.path.join(self.dir, usb_tidy.CHECKED))
        self.assertEqual(self.fix()["failed"], {self.key: "The copy on your Mac hasn't passed the safety check yet."})
        self.assertFalse(os.path.exists(self.p))

    def test_a_song_rekordbox_put_there_needs_the_very_same_file_and_the_safety_check(self):
        import safety
        os.remove(self.p)
        there = [os.path.join(self.d, x, "a.wav") for x in ("one", "two")]
        for i, p in enumerate(there):
            os.makedirs(os.path.dirname(p))
            sound(p, i)  # (the same name, size and length: two different songs)
        got = lambda *ps: mock.patch.object(usbfix.Run, "mac", lambda run: {"a.wav": [(p, "") for p in ps]})
        with got(*there):
            self.assertEqual(self.fix()["failed"], {self.key: usbfix.NONE})
        with got(there[0]), mock.patch.object(safety, "why_not", lambda p: "broken"):
            self.assertIn("safety check", self.fix()["failed"][self.key])
        with got(there[0]), mock.patch.object(safety, "why_not", lambda p: ""), \
                mock.patch.object(safety, "virus_scan", lambda ps: None):
            self.assertIn("safety check", self.fix()["failed"][self.key])
        with got(os.path.join(self.src, self.RELS[0])):  # (in the music folder: its own approval)
            self.assertIn("safety check", self.fix()["failed"][self.key])
        with mock.patch.object(safety, "why_not", lambda p: ""), mock.patch.object(safety, "virus_scan", lambda ps: {}):
            with open(there[1], "ab") as f:
                f.write(b"more")
            with got(there[1]):
                self.assertEqual(self.fix()["failed"], {self.key: usbfix.NONE})
            self.assertFalse(os.path.exists(self.p))
            with got(*there):
                self.assertEqual(self.fix()["fixed"], [self.key])
        self.assertEqual(read(self.p), self.good)

    def test_a_mac_copy_damaged_in_the_middle_is_no_good_copy(self):
        self.passed()
        self.write(self.p, self.good[:len(self.good) // 2])
        with mock.patch.object(usb_tidy, "sound", lambda d, p: False):
            self.assertEqual(self.fix()["failed"], {self.key: usbfix.NONE})

    def test_serato_cues_that_cant_go_along_leave_the_song_as_it_is(self):
        self.passed()
        self.write(self.p, self.good[:len(self.good) // 2])
        with mock.patch.object(usb_tidy, "carry", lambda *a: False):
            self.assertIn("Serato", self.fix()["failed"][self.key])
            self.assertEqual(read(self.p), self.good[:len(self.good) // 2])
            self.write(self.p, bytes(100) + self.good[100:9000])  # (nothing at its start, something further on)
            self.assertIn("Serato", self.fix()["failed"][self.key])
            self.write(self.p, bytes(9000))
            self.assertEqual(self.fix()["fixed"], [self.key])

    def test_a_smaller_file_that_is_the_crates_own_copy_is_whole(self):
        self.write(self.p, self.good[:len(self.good) // 2])
        usbcopy.put(self.dir, place.folder(self.usb), self.p, self.RELS[0])
        self.assertEqual(self.found(), {})

    def test_a_song_taken_off_the_usb_on_purpose_is_no_problem(self):
        os.remove(self.p)
        with mock.patch.object(usbfix, "left_out", lambda d, u: {self.key}):
            self.assertEqual(self.found(), {})


class Careful(Stick):
    def setUp(self):
        super().setUp()
        for k in self.keys:
            os.remove(self.at("2EX", k))
        self.old()

    def test_never_while_a_dj_app_is_open(self):
        self.open = {"rekordbox"}
        got = self.fix("all")
        self.assertEqual((got["stop"], got["fixed"]), ("open", []))
        self.assertFalse(os.path.exists(self.at("2EX")))

    def test_an_app_opened_half_way_stops_it_and_what_is_done_stays_done(self):
        n = []

        def opens(run):
            n.append(1)
            if len(n) > 2:
                raise usbfix.Stop("open")
        with mock.patch.object(usbfix.Run, "ready", opens):
            got = self.fix("all")
        self.assertEqual(got["stop"], "open")
        self.assertFalse(glob.glob(os.path.join(self.usb, "PIONEER", "**", "*.crate-tmp"), recursive=True))

    def test_only_a_usb_the_crate_may_write(self):
        rec = usbroles.load(self.dir)
        rec["sticks"]["S1"]["role"] = "off"
        usbroles.save(self.dir, rec), os.remove(os.path.join(self.dir, "usb.txt"))
        self.assertEqual(self.fix("all")["stop"], "no")
        self.assertFalse(os.path.exists(self.at("2EX")))

    def test_another_job_writing_waits(self):
        with open(os.path.join(self.dir, ".dj.lock"), "a") as f:  # (another process's hold: its own open file)
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.fix("all")["stop"], "busy")

    def test_a_full_usb_or_mac_writes_nothing(self):
        real = shutil.disk_usage
        with mock.patch.object(shutil, "disk_usage", lambda p: real(p)._replace(free=1000)):
            self.assertEqual(self.fix("all")["stop"], "full-usb")
        with mock.patch.object(macroom, "free", lambda p, need=0: 1000):
            self.assertEqual(self.fix("all")["stop"], "full-mac")
        self.assertFalse(os.path.exists(self.at("2EX")))

    def test_a_write_that_fails_leaves_the_song_as_it_was(self):
        self.write(self.at("EXT"), with_part(read(self.at("EXT")), pqt2()))
        os.remove(self.at("DAT"))
        self.old()
        real = os.replace

        def cut(a, b):
            if str(a).endswith("2EX.crate-tmp"):
                raise OSError("no")
            return real(a, b)
        with mock.patch.object(os, "replace", cut):
            got = self.fix()
        self.assertEqual(got["failed"], {self.key: "The USB couldn't be written."})
        self.assertFalse(os.path.exists(self.at("DAT")) or os.path.exists(self.at("2EX")))

    def test_all_then_undo(self):
        got = self.fix("all")
        self.assertEqual((sorted(got["fixed"]), got["stop"]), (sorted(self.keys), ""))
        with open(self.at("2EX", self.keys[1]), "ab") as f:  # (rekordbox wrote it since: his, left)
            f.write(b"x")
        self.assertEqual(usbfix.undo(self.dir, self.usb, got["undo"]), {"n": 1, "left": 1, "stop": ""})
        self.assertFalse(os.path.exists(self.at("2EX")))

    def test_an_undo_cut_short_goes_on_where_it_was(self):
        got = self.fix(self.keys)
        real = os.remove

        def opens(p):
            real(p)
            if p.endswith(".2EX"):
                self.open.add("rekordbox")
        with mock.patch.object(os, "remove", opens):
            self.assertEqual(usbfix.undo(self.dir, self.usb, got["undo"]), {"n": 1, "left": 0, "stop": "open"})
        self.open.clear()

        def fails(p):
            if p.endswith(".2EX"):
                raise OSError(5, "no")
            real(p)
        with mock.patch.object(os, "remove", fails):
            self.assertEqual(usbfix.undo(self.dir, self.usb, got["undo"]), {"n": 1, "left": 0, "stop": "failed"})
        self.assertEqual(usbfix.undo(self.dir, self.usb, got["undo"]), {"n": 2, "left": 0, "stop": ""})
        self.assertFalse([k for k in self.keys if os.path.exists(self.at("2EX", k))])

    def test_the_library_and_its_playlists_are_never_touched(self):
        db = cues.usb_db(self.usb)
        before = read(db)
        self.fix("all")
        self.assertEqual(read(db), before)


class App(Stick):
    """What the pages show and press, and the watch that does it as soon as it can."""
    def setUp(self):
        super().setUp()
        for k in self.keys:
            os.remove(self.at("2EX", k))
        self.old()
        self.id, self.apps, self.is_busy, self.log = "S1", [], False, open(os.devnull, "a")
        self.addCleanup(self.log.close)

        def ran(py, dir, src, usb, cmd, job, log, step=None, id=""):  # (the script, here in the same process)
            if cmd == "look":
                return {"songs": usbfix.find(dir, usb, None, job)[0]}
            if cmd == "undo":
                return usbfix.undo(dir, usb, job, id)
            self.seen = []
            return usbfix.fix(dir, src, usb, job, lambda i, n: (step({"done": i, "of": n}), self.seen.append(
                self.state()["job"])), id)
        p = mock.patch.object(usbfix, "ran", ran)
        p.start()
        self.addCleanup(p.stop)

    def tick(self, plugged=True, closed=False):
        usbfix.tick(self.dir, self.src, "py", {self.id: self.usb} if plugged else {}, lambda: self.apps,
                    lambda: self.is_busy, self.log, closed)

    def state(self, plugged=True):
        got = usbfix.state(self.dir, {self.id} if plugged else set(), lambda: self.apps, lambda: self.is_busy)
        return got[0] if got else None

    def press(self, **body):
        return usbfix.press(self.dir, {"usb": self.id, **body})

    def test_the_watch_finds_them_and_one_press_fixes_one_song(self):
        self.assertIsNone(self.state())
        self.tick()
        s = self.state()
        self.assertEqual((len(s["songs"]), s["name"], s["wait"], s["asked"]), (2, "LEXAR", "", False))
        self.assertEqual(self.press(do="fix", song=self.key), "")
        self.assertEqual(self.state()["wait"], "soon")
        self.assertEqual([x["asked"] for x in self.state()["songs"] if x["key"] == self.key], [True])
        self.tick()
        s = self.state()
        self.assertEqual(([x["key"] for x in s["songs"]], s["ended"]["keys"], s["asked"], s["undo"]),
                         ([self.keys[1]], [self.key], False, True))

    def test_all_waits_for_the_app_and_the_usb_then_does_itself(self):
        self.tick()
        self.apps = ["rekordbox"]
        self.assertEqual(self.press(do="fix"), "")
        self.tick()
        self.assertEqual(self.state()["wait"], "rekordbox")
        self.assertEqual(self.state(plugged=False)["wait"], "usb")
        self.tick(plugged=False)
        self.apps, self.is_busy = [], True
        self.tick()
        self.assertEqual(self.state()["wait"], "busy")
        self.is_busy = False
        self.tick(closed=True)
        self.assertEqual([(j["done"], j["of"]) for j in self.seen], [(0, 2), (1, 2), (2, 2)])
        s = self.state()
        self.assertEqual((s["songs"], s["ended"]["n"], s["wait"]), ([], 2, ""))

    def test_undo_from_the_page(self):
        self.tick(), self.press(do="fix"), self.tick()
        self.assertEqual(self.press(do="undo"), "")
        self.old(), self.tick()
        s = self.state()
        self.assertEqual((len(s["songs"]), s["ended"]["back"], s["undo"]), (2, 2, False))
        self.assertIn("nothing to undo", self.press(do="undo"))

    def test_fix_again_right_after_an_undo(self):
        self.tick(), self.press(do="fix"), self.tick(), self.press(do="undo"), self.tick()  # (all within a minute)
        self.assertEqual(len(self.state()["songs"]), 2)
        self.press(do="fix"), self.tick()
        self.assertEqual((self.state()["songs"], self.state()["ended"]["n"]), ([], 2))

    def test_another_usb_in_its_place_is_left_alone(self):
        self.assertEqual(usbfix.fix(self.dir, self.src, self.usb, "all", id="OTHER")["stop"], "usb")
        self.assertFalse(os.path.exists(self.at("2EX")))
        self.tick(), self.press(do="fix"), self.tick()
        self.assertEqual(usbfix.undo(self.dir, self.usb, usbfix.stick(self.dir, self.id)["undo"], "OTHER")["stop"], "usb")

    def test_a_fix_done_in_parts_has_one_result_and_one_undo(self):
        self.tick(), self.press(do="fix")
        real, n = usbfix.mend, []

        def opens(run, key):
            n.append(key)
            if len(n) == 2:
                raise usbfix.Stop("open")
            return real(run, key)
        with mock.patch.object(usbfix, "mend", opens):
            self.tick()
        self.assertEqual(len(self.state()["songs"]), 1)
        self.tick()
        s = self.state()
        self.assertEqual((s["songs"], s["ended"]["n"], len(s["fixed"])), ([], 2, 2))
        self.press(do="undo"), self.tick()
        self.assertEqual((self.state()["ended"]["back"], len(self.state()["songs"])), (2, 2))
        self.assertFalse([k for k in self.keys if os.path.exists(self.at("2EX", k))])

    def test_the_health_card_follows_a_fix(self):
        import app, health
        item = {"part": "Analysis files", "what": "2 songs to fix", "where": self.usb, "fix": "yours", "act": "usbfix",
                "usb": self.id}
        h = lambda: {"at": 1, "items": [dict(item)], "left": 1, "gig": {"usb": "LEXAR", "ready": False, "left": 1, "say": "no"}}
        self.tick()
        with mock.patch.object(app, "DIR", self.dir):
            a = h()
            app.usb_fixed(a, health)
            self.assertEqual((a["items"][0]["what"], a["gig"]["ready"]), ("2 songs to fix", False))
            self.press(do="fix"), self.tick()
            a = h()
            app.usb_fixed(a, health)
        self.assertEqual((a["items"], a["left"], a["gig"]["ready"]), ([], 0, True))
        self.assertIn("is gig ready", a["gig"]["say"])

    def test_undo_is_only_ever_of_the_run_shown(self):
        self.tick(), self.press(do="fix", song=self.key), self.tick()
        self.assertTrue(self.state()["undo"])
        self.press(do="fix", song=self.keys[1])
        with mock.patch.object(usbfix, "mend", lambda run, key: "No."):
            self.tick()
        self.assertEqual((self.state()["ended"]["failed"], self.state()["undo"], self.state()["fixed"]), (1, False, []))

    def test_an_undo_that_couldnt_be_written_can_be_pressed_again(self):
        self.tick(), self.press(do="fix"), self.tick(), self.press(do="undo")
        with mock.patch.object(usbfix, "undo", lambda *a: {"n": 0, "left": 0, "stop": "failed"}):
            self.tick()
        self.assertEqual(self.state()["say"]["do"], ["Undo", "undo"])
        self.press(do="undo"), self.tick()
        self.assertEqual(self.state()["ended"]["back"], 2)

    def test_try_again_is_for_the_songs_asked_for(self):
        self.tick(), self.press(do="fix", song=self.key)
        real = shutil.disk_usage
        with mock.patch.object(shutil, "disk_usage", lambda p: real(p)._replace(free=1000)):
            self.tick()
            self.assertEqual(self.state()["say"]["do"], ["Try again", "again"])
        self.assertEqual(self.press(do="again"), "")
        with mock.patch.object(usbfix, "fix", lambda *a, **k: {"fixed": [], "failed": {}, "stop": "failed", "undo": ""}):
            self.tick()
        self.press(do="again"), self.tick()
        self.assertEqual([x["key"] for x in self.state()["songs"]], [self.keys[1]])

    def test_asked_for_from_the_health_check_before_the_watch_saw_them(self):
        self.assertIn("isn't there", self.press(do="fix"))
        self.assertEqual(usbfix.press(self.dir, {"usb": self.id, "do": "fix"}, {self.id}), "")
        self.assertEqual(self.state(plugged=False)["say"]["text"], "Plug in your USB to fix the broken songs")
        self.tick()
        self.assertEqual((self.state()["songs"], self.state()["ended"]["n"]), ([], 2))

    def words(self, **kw):
        s = self.state(**kw)
        y = s["say"] or {}
        return y.get("text"), (y.get("do") or [None])[0], y.get("x"), {x["key"]: x["say"]["text"] for x in s["songs"]}

    def test_the_words_all_the_way(self):
        a, b = self.keys
        why = self.found()[a]["why"]
        self.tick()
        self.assertEqual(self.words(), ("2 songs on your USB have a broken waveform", "Fix them", "hide", {a: why, b: why}))
        self.apps = ["rekordbox"]
        self.press(do="fix", song=a)
        self.assertEqual(self.words(), ("Close rekordbox to fix 1 song on your USB", "Cancel", None,
                                        {a: "Close rekordbox to fix it", b: why}))
        self.assertEqual(self.words(plugged=False)[0], "Plug in your USB to fix 1 song")
        self.apps = []
        self.tick(closed=True)
        self.assertEqual(self.seen[0], {**self.seen[0], "done": 0, "of": 1})
        self.assertEqual(self.words(), ("1 song on your USB has a broken waveform", "Fix it", "hide", {b: why}))
        self.press(do="fix"), self.tick()
        self.assertEqual(self.words(), ("1 song fixed on your USB", "Undo", "seen", {}))
        self.press(do="seen")
        self.assertIsNone(self.state())

    def test_the_words_while_it_runs(self):
        s = {"job": {"done": 3, "of": 62, "undo": False}, "wait": "", "ended": None, "songs": [], "room": ""}
        self.assertEqual(usbfix.says(s, "your USB")["text"], "Fixing 4 of 62 songs on your USB")
        s["job"]["of"], s["job"]["done"] = 1, 0
        self.assertEqual(usbfix.says(s, "your USB")["text"], "Fixing 1 song on your USB")

    def test_cancel_before_it_starts(self):
        self.tick()
        self.apps = ["Engine DJ"]
        self.press(do="fix")
        self.assertEqual(self.words()[0], "Close Engine DJ to fix 2 songs on your USB")
        self.press(do="stop")
        self.apps = []
        self.tick(closed=True)
        self.assertEqual((len(self.state()["songs"]), self.state()["asked"]), (2, False))
        self.assertFalse(os.path.exists(self.at("2EX")))

    def test_hidden_until_another_song_breaks(self):
        self.tick()
        self.press(do="hide")
        self.assertTrue(self.state()["hid"])
        os.remove(self.at("EXT"))
        os.remove(self.at("DAT", self.keys[1]))
        self.old(), self.tick(closed=True)
        self.assertTrue(self.state()["hid"])

    def test_a_full_usb_says_so_and_goes_on_by_itself_once_there_is_room(self):
        self.tick(), self.press(do="fix")
        real = shutil.disk_usage
        with mock.patch.object(shutil, "disk_usage", lambda p: real(p)._replace(free=1000)):
            self.tick()
            s = self.state()
            self.assertEqual((s["room"], s["asked"], len(s["songs"])), ("full-usb", True, 2))
            self.tick()
        self.tick()
        self.assertEqual(self.state()["songs"], [])

    def test_one_that_cant_says_why(self):
        os.remove(self.at("DAT"))
        self.old(), self.tick(), self.press(do="fix"), self.tick()
        s = self.state()
        self.assertEqual([(x["key"], x["cant"]) for x in s["songs"]],
                         [(self.key, "There's no copy of its beat grid. Analyze it in rekordbox.")])
        self.assertFalse(s["asked"])

    def test_a_press_for_a_song_that_isnt_there(self):
        self.tick()
        for body in ({"do": "fix", "song": "../x"}, {"do": "erase"}, {"do": "fix", "usb": "S9"}, {"do": "fix", "usb": 3}):
            self.assertIn("isn't there", self.press(**body))


class Never(Stick):
    """It doesn't come back: The Crate's own analysis has the part, the health check counts the songs, one button."""
    def test_a_grid_fixed_on_the_mac_still_follows_after_the_repair(self):
        """rekordbox's own analysis without the part: the repair isn't a change of yours in rekordbox on the USB."""
        mac, job, dat = os.path.join(self.d, "mine", "ANLZ0000.DAT"), {"dir": self.dir, "usb": self.usb}, self.at("DAT")
        os.makedirs(os.path.dirname(mac))
        for part in ("DAT", "EXT"):
            with open(mac[:-3] + part, "wb") as f:
                f.write(files("/Users/x/a.wav")[part])
        os.remove(self.at("2EX"))
        note = rekordbox_usb.print_files(dat)
        rekordbox_usb.keep_copies(job, {dat: note}, {}, None)
        rel = self.RELS[0]
        song, own = {"rel": rel, "at": rel}, {rel: {"anlz": self.rows[self.key]["anlz"]}}

        def follows():
            made, seen = rekordbox_usb.copies(job)
            return rekordbox_usb.newer(self.usb, [song], own, {rel: rel}, {rel: {"anlz": mac}}, made, seen)
        got = self.fix()
        self.assertEqual(follows(), [])  # (the same as the Mac's, the .2EX aside)
        os.utime(mac, (1, 1))
        self.assertEqual(rekordbox_usb.edited({**job, "songs": [song]}, {rel: {"anlz": mac}}), {})
        with open(mac, "wb") as f:
            f.write(files("/Users/x/a.wav", {**G, "first": .2})["DAT"])
        self.assertEqual(follows(), [song])
        rekordbox_usb.carry(self.usb, self.rows[self.key]["anlz"], mac, "/" + self.key)
        self.assertTrue(rekordbox_usb.same_files(dat, mac))
        self.write(dat, files("/" + self.key)["DAT"])
        usbfix.undo(self.dir, self.usb, got["undo"])
        self.assertEqual(rekordbox_usb.copies(job)[0], {dat: note})

    def test_the_crates_own_drawing_has_every_part(self):
        import beats
        p = os.path.join(self.src, self.RELS[0])
        with mock.patch.object(beats, "analyse", lambda p, rate=0: (dict(G), drawing())), \
                mock.patch.object(dj_analyze, "third", lambda p: None):
            dj_analyze.draw(p, 44100, os.path.join(self.d, "home"), "g1")
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "home", "g1"))),
                         sorted(["ANLZ0000.DAT", "ANLZ0000.EXT", "ANLZ0000.2EX", anlz.ENGINE]))

    def health(self):
        import health
        out = health.run(self.dir, self.src, os.path.join(self.d, "vol"), master_db=os.path.join(self.d, "no.db"), rb_open=True)
        return out, [(i["what"], i["fix"], i["where"]) for i in out["items"] if i.get("act") == "usbfix"]

    def test_the_health_check_counts_them_once(self):
        self.assertEqual(self.health()[1], [])
        os.remove(self.at("2EX"))
        self.write(self.at("2EX", self.keys[1]), b"PMAI" + bytes(40))
        out, mine = self.health()
        self.assertEqual(mine, [("2 songs to fix", "yours", self.usb)])
        self.assertEqual([i["usb"] for i in out["items"] if i.get("act") == "usbfix"], ["S1"])  # (its button's own USB)
        self.assertEqual([i for i in out["items"] if i["part"] == "Analysis files" and i.get("act") != "usbfix"], [])

    def test_a_look_only_health_check_writes_nothing(self):
        import health
        os.remove(self.at("2EX"))
        self.old()
        with mock.patch.object(usb_ask, "answer") as said, mock.patch.object(usbfix, "write") as wrote:
            self.assertEqual(list(health.fixable_here(self.dir, self.usb, True)), [self.key])
        said.assert_not_called(), wrote.assert_not_called()

    def test_it_waits_for_every_app_a_repair_stops_for(self):
        import app
        self.open = {"Serato DJ Pro"}
        self.assertEqual(app.fix_apps(), ["Serato DJ Pro"])

    def test_the_apps_own_press_and_banner(self):
        import app
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "fix_usb") as go, \
                mock.patch.object(app, "usb_mine", lambda: [("S1", self.usb)]):
            os.remove(self.at("2EX"))
            self.old()
            usbfix.keep(self.dir, "S1", name="LEXAR", songs=usbfix.find(self.dir, self.usb)[0])
            self.assertEqual(app.dj_post("/api/dj/usb-fix", {"do": "fix", "usb": "S2"}), "That isn't there any more.")
            go.assert_not_called()
            self.assertIsNone(app.dj_post("/api/dj/usb-fix", {"do": "fix", "usb": "S1", "song": self.key}))
            go.assert_called_once_with()
            self.assertEqual([s["asked"] for s in app.usb_fix_state()], [True])
            with open(os.path.join(self.dir, "health.json"), "w") as f:
                json.dump({"items": [{"part": "Analysis files", "what": "2 songs to fix", "where": self.usb,
                                      "fix": "yours", "act": "usbfix"}]}, f)
            self.assertIsNone(app.health_plain())  # (it has its own alert)
            self.assertIn("Nothing", app.health_fix({}))


NODE, HERE = shutil.which("node"), os.path.dirname(os.path.abspath(__file__))
STUB = """
const esc = t => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
const text = e => typeof e === 'string' ? e : (e.textContent || '') + (e.kids || []).map(text).join('');
const flat = e => typeof e === 'string' ? [] : [e, ...(e.kids || []).flatMap(flat)];
const el = (tag, props = {}, ...kids) => ({ tag, ...props, kids, setAttribute() {} });
const at = {}, $ = id => at[id] = at[id] || { dataset: {}, kids: [], textContent: '', replaceChildren(...k) { this.kids = k; } };
"""


@unittest.skipUnless(NODE, "no node")
class Pages(unittest.TestCase):
    """The button and the alert as each page draws them, from what usbfix.py says."""
    SONG = {"key": "a", "rel": "a.wav", "say": {"text": "Its waveform is broken", "do": ["Fix on my USB", "fix"]}}
    ALERT = {"text": "1 song on your USB has a broken waveform", "do": ["Fix it", "fix"], "x": "hide"}

    def node(self, code):
        r = subprocess.run([NODE, "-e", STUB + code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def page(self, name, a, b):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            t = f.read()
        return t[t.index(a):t.index(b, t.index(a))]

    def stick(self, **kw):
        return {"id": "S1", "songs": [self.SONG], "say": self.ALERT, "fixed": [], "undo": False, **kw}

    def mac(self, s, file="a.wav"):
        """[the alert's words and buttons, the row's words and buttons, what each press sends]"""
        return self.node("const S = { usbFix: [%s] }, sent = [], load = () => {}, say = () => {};"
                         "const post = (u, b) => (sent.push(b), Promise.resolve(false));" % json.dumps(s)
                         + self.page("dj.html", "const usbFixPost =", "async function mendAsk(")
                         + """usbFixAlert(S.usbFix); const line = usbFixLine({ file: %s }), a = at.usbFixAlert.kids;
const all = [...a, line].flatMap(flat).filter(e => e.tag === 'button'); all.forEach(b => b.onclick());
console.log(JSON.stringify([a.map(text), text(line), all.map(text), sent]));""" % json.dumps(file))

    def phone(self, s, file="a.wav", home="the Mac"):
        """[the alert, the song's own line], as HTML"""
        return self.node("const HOME = %s, isOn = true, cur = { s: { f: %s } }, api = async () => ({ sticks: [%s] });"
                         % (json.dumps(home), json.dumps(file), json.dumps(s))
                         + self.page("m.html", "let fixAt = [];", "$('#usbfix').onclick")
                         + "fixNote().then(() => { clearTimeout(fixNote.t);"
                           "console.log(JSON.stringify([at['#usbfix'].innerHTML, at['#songFix'].innerHTML])); });")

    def test_the_mac_page(self):
        self.assertEqual(self.mac(self.stick()), [
            [self.ALERT["text"] + "Fix it×"], "Its waveform is brokenFix on my USB", ["Fix it", "×", "Fix on my USB"],
            [{"usb": "S1", "do": "fix"}, {"usb": "S1", "do": "hide"}, {"usb": "S1", "do": "fix", "song": "a"}]])
        self.assertEqual(self.mac(self.stick(), "b.wav")[1], "")  # (only on a song that needs it)
        self.assertEqual(self.mac(self.stick(songs=[], say=None, fixed=["a.wav"], undo=True)),
                         [[], "✓ Fixed on your USBUndo", ["Undo"], [{"usb": "S1", "do": "undo"}]])
        self.assertEqual(self.mac(self.stick(songs=[], say=None, fixed=["a.wav", "b.wav"], undo=True))[2], [])

    def test_the_phone_page(self):
        note, line = self.phone(self.stick())
        self.assertIn('data-fix="fix" data-usb="S1" class="go">Fix it<', note)
        self.assertIn('data-fix="fix" data-usb="S1" data-song="a" class="go">Fix on my USB<', line)
        self.assertEqual(self.phone(self.stick(), "b.wav")[1], "")
        self.assertEqual(self.phone(self.stick(), home="the cloud"), ["", ""])
        self.assertIn("✓ Fixed on your USB", self.phone(self.stick(songs=[], say=None, fixed=["a.wav"], undo=True))[1])


if __name__ == "__main__":
    unittest.main()
