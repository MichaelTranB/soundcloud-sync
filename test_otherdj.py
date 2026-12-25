"""Traktor and VirtualDJ on this Mac (otherdj.py): their libraries read and written in temporary homes only.

Every test runs on fake collection.nml / database.xml files under a temporary home (otherdj._home), apps found in
a temporary Applications folder (CRATE_APPS), USBs under a temporary VOLUMES, and the running programs faked
(otherdj._ps): the Mac's own Traktor and VirtualDJ are never looked at.
"""
import contextlib, io, json, os, shutil, sqlite3, sys, tempfile, time, unittest
import xml.etree.ElementTree as ET
from unittest import mock

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)

import beats, cues, dj, dj_analyze, otherdj, safesync, smartcues, smartedit
from test_smartcues import Fake, fake_apply

LEAD = 0.048  # an MP3's encoder lead (LAME): rekordbox starts it 48 ms later than ffmpeg
SH = LEAD - otherdj.ENGINE_MP3  # Traktor and VirtualDJ start it where Serato and Engine DJ do: 38 ms before rekordbox


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        f.write(text)


def raw(path):
    with open(path, "rb") as f:
        return f.read()


def big(path):
    """An MP3 whose start was read as 0 before: a cover over 1 MB hid its encoder's tag (beats.lead)."""
    n = 1 << 20
    with open(path, "wb") as f:
        f.write(b"ID3\x04\0\0" + bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127]) + bytes(n)
                + b"\xff\xfb\x90\x64" + bytes(32) + b"Xing" + bytes(116) + b"LAME3.100" + bytes(400))


def measure(dir, src, rels, vols):
    """The first part of a run: dj_analyze.py goes over the songs (the first time each has its grid, drawn with a
    start of 0; the drawing itself is stood in for), and the grids are settled on. ({song: its start}, those drawn)."""
    note, drawn = os.path.join(dir, "dj-analysis.json"), []
    if not os.path.exists(note):
        now = {r: os.stat(os.path.join(src, r)) for r in rels}
        put(note, json.dumps({r: {"size": st.st_size, "mtime": int(st.st_mtime), "v": dj_analyze.VERSION, "bpm": 100, "bpm2": 100,
                                  "rate": 44100, "grid_id": f"{i:016x}", "grid": {"bpm": 100, "lead": 0.0, "v": dj_analyze.GRID_VERSION}}
                              for i, (r, st) in enumerate(now.items())}))

    def draw(path, rate, home, gid, near=False):
        drawn.append(os.path.basename(path))
        return {"grid": {"bpm": 100, "lead": beats.lead(path, far=False) if near else beats.lead(path), "v": dj_analyze.GRID_VERSION},
                "grid_id": gid}

    class Here:
        def __init__(self, n): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        imap_unordered = staticmethod(map)
    with mock.patch.object(dj_analyze, "draw", draw), mock.patch.object(dj_analyze, "Pool", Here), \
            mock.patch.object(dj_analyze, "listen", lambda p: {"bpm": 100, "bpm2": 100}), \
            mock.patch.object(sys, "argv", ["dj_analyze.py", src, note, vols]), \
            mock.patch.object(sys, "stdin", io.StringIO("\n".join(rels) + "\n")), mock.patch("builtins.print"):
        dj_analyze.main()
    with open(note) as f:
        grids = {r: c["grid"] for r, c in json.load(f).items()}
    put(os.path.join(dir, "dj-tempo.json"), json.dumps({r: {"grid": g} for r, g in grids.items()}))
    cues.lead_of.__defaults__[0].clear()
    return {r: g["lead"] for r, g in grids.items()}, drawn


class Base(unittest.TestCase):
    def setUp(self):
        self.t = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home, self.dir, self.src, self.vols, self.apps = (
            os.path.join(self.t, n) for n in ("home", "data", "lib", "vols", "Apps"))
        for d in (self.home, self.dir, self.src, self.vols, self.apps):
            os.makedirs(d)
        for n in ("a.mp3", "b.aiff", "c.mp3", "d.mp3"):
            with open(os.path.join(self.src, n), "wb") as f:
                f.write(b"x" * 4096)
        self.backups = os.path.join(self.dir, "dj-backups")
        self.ps = []
        for p in (mock.patch.dict(os.environ, {"VOLUMES": self.vols, "CRATE_APPS": self.apps}),
                  mock.patch.object(otherdj, "_home", lambda: self.home),
                  mock.patch.object(otherdj, "_ps", lambda: self.ps)):
            p.start()
            self.addCleanup(p.stop)
        self.nml = os.path.join(self.home, "Documents", "Native Instruments", "Traktor 3.5.0", "collection.nml")
        self.vdj = os.path.join(self.home, "Library", "Application Support", "VirtualDJ", "database.xml")
        self.lead = lambda rel: LEAD

    def path(self, rel):
        return os.path.join(self.src, rel)

    def entry(self, rel, inner="", lock=False, date="2026/12/1"):
        vol, d, f = otherdj._tloc(self.path(rel), self.vols, "Macintosh HD")
        return (f'<ENTRY MODIFIED_DATE="{date}" MODIFIED_TIME="3600" TITLE="{rel}" ARTIST="X"'
                f'{" LOCK=" + chr(34) + "1" + chr(34) if lock else ""}>'
                f'<LOCATION DIR="{d}" FILE="{f}" VOLUME="{vol}" VOLUMEID="vid1"></LOCATION>{inner}</ENTRY>')

    def key(self, rel):
        vol, d, f = otherdj._tloc(self.path(rel), self.vols, "Macintosh HD")
        return vol + d + f

    def write_nml(self, entries, lists=""):
        put(self.nml, '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n<NML VERSION="19">'
                      '<HEAD COMPANY="www.native-instruments.com" PROGRAM="Traktor"></HEAD>'
                      f'<COLLECTION ENTRIES="{len(entries)}">{"".join(entries)}</COLLECTION>'
                      '<PLAYLISTS><NODE TYPE="FOLDER" NAME="$ROOT"><SUBNODES COUNT="1">'
                      f'{lists}</SUBNODES></NODE></PLAYLISTS></NML>\n')

    def write_vdj(self, songs):
        put(self.vdj, '<?xml version="1.0" encoding="UTF-8"?>\r\n<VirtualDJ_Database Version="8.5">\r\n'
                      + "".join(songs) + '</VirtualDJ_Database>\r\n')

    def vsong(self, rel, inner=""):
        return f'<Song FilePath="{self.path(rel)}" FileSize="4096"><Tags Author="X" Title="{rel}" />{inner}</Song>\r\n'

    def tentry_of(self, rel, lib=None):
        root = ET.parse(lib or self.nml).getroot()
        for e in root.find("COLLECTION").findall("ENTRY"):
            if e.find("LOCATION").get("FILE") == rel:
                return e
        return None

    def vsong_of(self, rel):
        for s in ET.parse(self.vdj).getroot().findall("Song"):
            if s.get("FilePath") == self.path(rel):
                return s
        return None

    def app(self, *names):
        for n in names:
            os.makedirs(os.path.join(self.apps, n))


class TraktorCues(Base):
    """Traktor's CUE_V2: START in ms from the file's start, read onto rekordbox's clock and back, exactly."""

    def setUp(self):
        super().setUp()
        self.write_nml([
            self.entry("a.mp3", '<CUE_V2 NAME="AutoGrid" DISPL_ORDER="0" TYPE="4" START="50.000000" LEN="0.000000" '
                                'REPEATS="-1" HOTCUE="0"><GRID BPM="128.000000"></GRID></CUE_V2>'
                                '<CUE_V2 NAME="n.n." DISPL_ORDER="0" TYPE="3" START="700.000000" LEN="0.000000" '
                                'REPEATS="-1" HOTCUE="2"></CUE_V2>'),
            self.entry("b.aiff")])

    def test_round_trip_with_the_mp3_lead(self):
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3", "b.aiff"], self.lead)
        self.assertEqual(have["a.mp3"]["cues"], {})  # (Traktor's AutoGrid on pad 1 is no cue of yours)
        self.assertEqual(have["a.mp3"]["reserved"], ["hot:C"])  # (a Load marker: Traktor's own, never written over)
        w = {"a.mp3": {"hot:A": {"ms": 12000, "name": "Drop"}, "hot:B": {"ms": 20000, "end": 24000},
                       "mem:30000": {"ms": 30000}, "hot:C": {"ms": 5000}},
             "b.aiff": {"hot:A": {"ms": 12000}}}
        self.assertEqual(otherdj.write_cues("traktor", self.nml, w, self.backups, self.lead, have), [])
        e = self.tentry_of("a.mp3")
        by = {(c.get("HOTCUE"), c.get("TYPE")): c for c in e.findall("CUE_V2")}
        self.assertEqual(by[("0", "0")].get("START"), "11962.000000")  # 12000 ms in rekordbox, 38 ms earlier here
        self.assertEqual(by[("0", "0")].get("NAME"), "Drop")
        self.assertEqual((by[("1", "5")].get("START"), by[("1", "5")].get("LEN")), ("19962.000000", "4000.000000"))
        self.assertEqual(by[("-1", "0")].get("START"), "29962.000000")
        self.assertEqual(by[("-1", "0")].get("NAME"), "n.n.")
        grid = by[("-1", "4")]  # (the AutoGrid: kept, moved off the pad, its GRID inside)
        self.assertEqual((grid.get("START"), grid.find("GRID").get("BPM")), ("50.000000", "128.000000"))
        self.assertEqual(by[("2", "3")].get("START"), "700.000000")  # (the Load marker on pad 3: untouched)
        self.assertNotIn(("2", "0"), by)
        b = self.tentry_of("b.aiff").find("CUE_V2")
        self.assertEqual(b.get("START"), "12000.000000")  # (an AIFF starts the same in every app)
        again = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3", "b.aiff"], self.lead)
        self.assertEqual(again["a.mp3"]["cues"], {"hot:A": {"ms": 12000, "name": "Drop"},
                                                  "hot:B": {"ms": 20000, "end": 24000}, "mem:30000": {"ms": 30000}})
        self.assertEqual(again["b.aiff"]["cues"], {"hot:A": {"ms": 12000}})
        self.assertFalse(os.path.exists(self.nml + ".crate-tmp"))
        self.assertTrue(raw(self.nml).startswith(b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n<NML'))
        self.assertTrue(raw(self.nml).endswith(b"</NML>\n"))
        copies = os.listdir(self.backups)
        self.assertEqual(len(copies), 1)
        self.assertTrue(copies[0].startswith("traktor-"))
        with open(os.path.join(self.backups, copies[0], ".from")) as f:
            self.assertEqual(json.load(f)["path"], self.nml)

    def test_what_traktor_keeps_on_a_cue_stays(self):
        self.write_nml([self.entry("b.aiff", '<CUE_V2 NAME="Drop" DISPL_ORDER="0" TYPE="0" START="1000.000000" '
                                             'LEN="0.000000" REPEATS="-1" HOTCUE="1" COLOR="#FF0000" FUTURE="7">'
                                             '</CUE_V2>')])
        have = otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)
        otherdj.write_cues("traktor", self.nml, {"b.aiff": {"hot:B": {"ms": 2000, "name": "Drop"}}}, self.backups,
                           self.lead, have)
        c = self.tentry_of("b.aiff").find("CUE_V2")  # (moved; what The Crate doesn't know on it, kept)
        self.assertEqual((c.get("START"), c.get("COLOR"), c.get("FUTURE")), ("2000.000000", "#FF0000", "7"))

    def test_a_name_leaves_the_spot_to_the_last_digit(self):
        self.write_nml([self.entry("b.aiff", '<CUE_V2 NAME="n.n." DISPL_ORDER="0" TYPE="0" START="1000.412300" '
                                             'LEN="0.000000" REPEATS="-1" HOTCUE="1"></CUE_V2>'
                                             '<CUE_V2 NAME="n.n." DISPL_ORDER="0" TYPE="5" START="2000.412300" '
                                             'LEN="1000.300000" REPEATS="-1" HOTCUE="2"></CUE_V2>')])
        spots = lambda: [(c.get("NAME"), c.get("START"), c.get("LEN"))  # noqa: E731
                         for c in self.tentry_of("b.aiff").findall("CUE_V2")]
        for w, want in (({"hot:B": {"ms": 1000, "name": "In"}, "hot:C": {"ms": 2000, "end": 3001, "name": "Loop"}},
                         [("In", "1000.412300", "0.000000"), ("Loop", "2000.412300", "1000.300000")]),
                        ({"hot:B": {"ms": 1001, "name": "In"}, "hot:C": {"ms": 2000, "end": 4000, "name": "Loop"}},
                         [("In", "1001.000000", "0.000000"), ("Loop", "2000.412300", "1999.587700")])):
            have = otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)
            otherdj.write_cues("traktor", self.nml, {"b.aiff": w}, self.backups, self.lead, have)
            self.assertEqual(spots(), want)

    def test_the_files_own_start_and_end_are_kept_exactly(self):
        head = '\ufeff<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n<!-- Traktor -->\n<?x y?>\n'
        put(self.nml, head + f'<NML VERSION="19"><COLLECTION ENTRIES="1">{self.entry("b.aiff")}</COLLECTION>'
                             '</NML>\n<!-- end -->\n')
        have = otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)
        otherdj.write_cues("traktor", self.nml, {"b.aiff": {"hot:A": {"ms": 2000}}}, self.backups, self.lead, have)
        self.assertTrue(raw(self.nml).startswith(head.encode("utf-8") + b"<NML"))
        self.assertTrue(raw(self.nml).endswith(b"</NML>\n<!-- end -->\n"))
        self.assertEqual(otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)["b.aiff"]["cues"],
                         {"hot:A": {"ms": 2000}})

    def test_a_long_run_before_and_after_the_root_is_read_at_once(self):
        head = '<?xml version="1.0" encoding="UTF-8"?>\n' + " " * 200000 + "<!-- p -->" * 50000 + "\n"
        body = " " * 200000 + "<!-- b -->" * 50000  # (in the library itself: each was a fresh try at the end)
        for odd in ("", "\r\n<?x a><?b?>\n"):  # (a PI that holds "<?": the parser finds the root's end)
            with self.subTest(odd=odd):
                tail = "\n" + " " * 200000 + "<!-- c -->" * 50000 + odd
                put(self.nml, head + f'<NML VERSION="19"><COLLECTION ENTRIES="1">{body}{self.entry("b.aiff")}'
                                     f'</COLLECTION>{body}</NML>' + tail)
                t = time.monotonic()
                self.assertEqual(otherdj._parse(self.nml)[1], (head, tail))
                self.assertLess(time.monotonic() - t, 1)  # (the search from the front took minutes on this)
                have = otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)
                otherdj.write_cues("traktor", self.nml, {"b.aiff": {"hot:A": {"ms": 2000}}}, self.backups, self.lead,
                                   have)
                self.assertTrue(raw(self.nml).startswith((head + "<NML").encode()))
                self.assertTrue(raw(self.nml).endswith(("</NML>" + tail).encode()))

    def test_a_file_that_declares_entities_is_never_read(self):
        bomb = ('<?xml version="1.0"?>\n<!DOCTYPE NML [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>\n'
                f'<NML VERSION="19"><COLLECTION ENTRIES="1">{self.entry("b.aiff")}</COLLECTION></NML>\n')
        put(self.nml, bomb.replace('TITLE="b.aiff"', 'TITLE="&b;"'))
        before = raw(self.nml)
        with self.assertRaisesRegex(ValueError, "DOCTYPE"):
            otherdj.read_cues("traktor", self.nml, self.src, ["b.aiff"], self.lead)
        with self.assertRaisesRegex(ValueError, "DOCTYPE"):
            otherdj.write_cues("traktor", self.nml, {"b.aiff": {"hot:A": {"ms": 2000}}}, self.backups, self.lead, {})
        problems = []
        with mock.patch.object(cues, "OTHERS", ["traktor"]):
            self.app("Traktor Pro 3.app")
            self.assertEqual(cues.other_places(self.src, ["b.aiff"], self.dir, problems), [])
        self.assertTrue(problems and problems[0].startswith("Traktor couldn't be read"), problems)
        self.assertEqual(raw(self.nml), before)
        put(os.path.join(self.t, "x.vdjfolder"), '<?xml version="1.0"?><!DOCTYPE v [<!ENTITY a "a">]>'
                                                 '<VirtualFolder><song path="&a;" /></VirtualFolder>')
        self.assertIsNone(otherdj._vread_list(os.path.join(self.t, "x.vdjfolder")))

    def test_a_cue_taken_off(self):
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
        otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:B": {"ms": 9000}}}, self.backups, self.lead, have)
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
        otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:B": None}}, self.backups, self.lead, have)
        self.assertEqual(otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)["a.mp3"]["cues"], {})

    def test_changed_there_since_it_was_read_waits(self):
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
        time.sleep(0.01)
        text = open(self.nml).read().replace(
            '</ENTRY>', '<CUE_V2 NAME="Mine" DISPL_ORDER="0" TYPE="0" START="1000.000000" LEN="0.000000" '
                        'REPEATS="-1" HOTCUE="4"></CUE_V2></ENTRY>', 1)
        put(self.nml, text)
        before = raw(self.nml)
        got = otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:A": {"ms": 1}}}, self.backups, self.lead, have)
        self.assertEqual(got, ["a.mp3"])
        self.assertEqual(raw(self.nml), before)

    def test_never_while_traktor_is_open(self):
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
        before = raw(self.nml)
        self.ps = ["Finder", "Traktor Pro 3"]
        with self.assertRaises(RuntimeError):
            otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:A": {"ms": 1}}}, self.backups, self.lead, have)
        self.assertIn("is open", otherdj.write_library("traktor", self.nml, self.dir, self.src,
                                                       [{"rel": "c.mp3"}], [], None, self.backups))
        with self.assertRaises(RuntimeError):
            otherdj.revert("nml", self.nml, [], self.backups)
        self.ps = None  # (the running programs can't be read: taken as open)
        self.assertTrue(otherdj.running("traktor"))
        with self.assertRaises(RuntimeError):
            otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:A": {"ms": 1}}}, self.backups, self.lead, have)
        self.assertEqual(raw(self.nml), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_backups_keep_the_last_twenty(self):
        for _ in range(otherdj.KEEP + 3):
            otherdj.backup("traktor", self.nml, self.backups)
        got = otherdj._copies(self.backups, "traktor")
        self.assertEqual(len(got), otherdj.KEEP)
        self.assertTrue(all(raw(os.path.join(self.backups, f, "collection.nml")) == raw(self.nml) for f in got))
        self.assertEqual(otherdj._latest(self.backups, "traktor"), os.path.join(self.backups, got[-1]))


class VirtualDJCues(Base):
    """VirtualDJ's Poi: Pos in seconds, Num 1-8 its hot cues, colour as ARGB; its loops and actions left alone."""

    def setUp(self):
        super().setUp()
        self.write_vdj([self.vsong("a.mp3", '<Poi Name="Hot Cue 1" Pos="1.000000" Num="1" Type="cue" />'
                                            '<Poi Pos="30.000000" Num="3" Type="loop" Size="4" />'),
                        self.vsong("b.aiff")])

    def test_round_trip(self):
        have = otherdj.read_cues("vdj", self.vdj, self.src, ["a.mp3", "b.aiff"], self.lead)
        self.assertEqual(have["a.mp3"]["cues"], {"hot:A": {"ms": 1038}})  # ("Hot Cue 1": no name of yours)
        self.assertEqual(have["a.mp3"]["reserved"], ["hot:C"])
        w = {"a.mp3": {"hot:A": {"ms": 12000, "name": "Drop", "color": "#ff0000"}, "hot:C": {"ms": 5000},
                       "mem:30000": {"ms": 30000}},
             "b.aiff": {"hot:B": {"ms": 12000, "color": "#00ff00"}}}
        self.assertEqual(otherdj.write_cues("vdj", self.vdj, w, self.backups, self.lead, have), [])
        pois = {p.get("Num"): p for p in self.vsong_of("a.mp3").findall("Poi")}
        self.assertEqual(sorted(pois), ["1", "3"])  # (no memory cue: VirtualDJ keeps hot cues only)
        self.assertEqual((pois["1"].get("Pos"), pois["1"].get("Name"), pois["1"].get("Color"), pois["1"].get("Type")),
                         ("11.962000", "Drop", str(0xFFFF0000), "cue"))
        self.assertEqual((pois["3"].get("Type"), pois["3"].get("Pos"), pois["3"].get("Size")), ("loop", "30.000000", "4"))
        b = self.vsong_of("b.aiff").find("Poi")
        self.assertEqual((b.get("Pos"), b.get("Num")), ("12.000000", "2"))
        again = otherdj.read_cues("vdj", self.vdj, self.src, ["a.mp3", "b.aiff"], self.lead)
        self.assertEqual(again["a.mp3"]["cues"], {"hot:A": {"ms": 12000, "name": "Drop", "color": "#ff0000"}})
        self.assertEqual(again["b.aiff"]["cues"], {"hot:B": {"ms": 12000, "color": "#00ff00"}})
        self.assertIn(b"\r\n", raw(self.vdj))  # (its own line ends kept)
        self.assertEqual(len(otherdj._copies(self.backups, "vdj")), 1)

    def test_a_name_leaves_the_spot_to_the_last_digit(self):
        self.write_vdj([self.vsong("b.aiff", '<Poi Pos="1.000412" Num="1" Type="cue" />')])
        for ms, want in ((1000, "1.000412"), (1001, "1.001000")):
            have = otherdj.read_cues("vdj", self.vdj, self.src, ["b.aiff"], self.lead)
            otherdj.write_cues("vdj", self.vdj, {"b.aiff": {"hot:A": {"ms": ms, "name": "In"}}}, self.backups,
                               self.lead, have)
            p = self.vsong_of("b.aiff").find("Poi")
            self.assertEqual((p.get("Name"), p.get("Pos")), ("In", want))

    def test_never_while_virtualdj_is_open(self):
        have = otherdj.read_cues("vdj", self.vdj, self.src, ["a.mp3"], self.lead)
        self.ps = ["VirtualDJ"]
        with self.assertRaises(RuntimeError):
            otherdj.write_cues("vdj", self.vdj, {"a.mp3": {"hot:A": {"ms": 1}}}, self.backups, self.lead, have)
        self.assertEqual(otherdj.open_in(["Traktor Pro 3", "VirtualDJ", "rekordbox"]), ["Traktor", "VirtualDJ"])


class TraktorLibrary(Base):
    """The Crate's songs, playlists, grid, BPM and key into Traktor: only where it has none, never his own."""

    def setUp(self):
        super().setUp()
        self.write_nml([self.entry("a.mp3"), self.entry("d.mp3", lock=True)],
                       '<NODE TYPE="PLAYLIST" NAME="Mine"><PLAYLIST ENTRIES="1" TYPE="LIST" UUID="u1"><ENTRY>'
                       f'<PRIMARYKEY TYPE="TRACK" KEY="{self.key("d.mp3")}"></PRIMARYKEY></ENTRY></PLAYLIST></NODE>')
        self.grid = {"bpm": 128.0, "secs": 200.0, "first": 0.5, "bar": 0, "lead": LEAD}
        self.songs = [{"rel": "a.mp3", "title": "A", "artist": "X", "grid": self.grid, "musical_key": "8A"},
                      {"rel": "c.mp3", "title": "C", "artist": "Y", "size": 4096, "length": 180.4, "bitrate": 320},
                      {"rel": "d.mp3", "title": "D", "grid": self.grid, "musical_key": "8A"}]
        self.lists = [("House", ["a.mp3", "c.mp3"])]

    def run_(self, **k):
        return otherdj.write_library("traktor", self.nml, self.dir, self.src, self.songs, self.lists, None,
                                     self.backups, **k)

    def test_songs_lists_grid_key(self):
        before = raw(self.nml)
        dry = self.run_(dry=True)
        self.assertEqual((dry["adds"], dry["lists"]), ({"c.mp3"}, 1))
        self.assertEqual(raw(self.nml), before)  # (dry: nothing written, nothing backed up)
        self.assertFalse(os.path.exists(self.backups))
        said = self.run_()
        self.assertEqual(said, "1 song added, beat grid, BPM or key on 1 song, 1 playlist changed")
        a = self.tentry_of("a.mp3")
        self.assertEqual(a.find("TEMPO").get("BPM"), "128.000000")
        self.assertEqual(a.find("MUSICAL_KEY").get("VALUE"), "21")  # (8A is A minor: Traktor's 21)
        marker = a.find("CUE_V2")
        self.assertEqual((marker.get("TYPE"), marker.get("HOTCUE")), ("4", "-1"))
        down = next(t for t, k in beats.times(self.grid, "rekordbox") if k == 1)
        self.assertEqual(otherdj.to_rb(float(marker.get("START")), SH), int(round(down * 1000)))  # (bar 1's beat)
        c = self.tentry_of("c.mp3")
        self.assertEqual((c.get("TITLE"), c.get("ARTIST")), ("C", "Y"))
        self.assertEqual(c.find("INFO").get("BITRATE"), "320000")
        self.assertIsNone(c.find("TEMPO"))
        d = self.tentry_of("d.mp3")  # (locked in Traktor: untouched)
        self.assertEqual((d.find("TEMPO"), d.find("MUSICAL_KEY"), d.find("CUE_V2")), (None, None, None))
        top, tl, _ = otherdj._tlists(ET.parse(self.nml).getroot())
        self.assertEqual(otherdj._tlist_keys(tl["/The Crate/House"]), [self.key("a.mp3"), self.key("c.mp3")])
        self.assertEqual(otherdj._tlist_keys(tl["/Mine"]), [self.key("d.mp3")])  # (his own list: as it was)
        self.assertEqual(self.run_(), "")  # (in step: nothing written again)
        self.assertEqual(len(otherdj._copies(self.backups, "traktor")), 1)

    def test_a_song_he_took_out_stays_out(self):
        self.run_()
        tree, decl, crlf = otherdj._parse(self.nml)
        e = tree.getroot()
        coll = e.find("COLLECTION")
        coll.remove(next(x for x in coll.findall("ENTRY") if x.find("LOCATION").get("FILE") == "c.mp3"))
        for pl in e.iter("PLAYLIST"):
            for x in list(pl):
                if x.find("PRIMARYKEY").get("KEY") == self.key("c.mp3"):
                    pl.remove(x)
        with open(self.nml, "wb") as f:
            f.write(otherdj._bytes("traktor", tree, decl, crlf))
        self.run_()
        self.assertIsNone(self.tentry_of("c.mp3"))

    def test_his_tempo_stays(self):
        self.write_nml([self.entry("a.mp3", '<TEMPO BPM="127.000000" BPM_QUALITY="100.000000"></TEMPO>')])
        self.run_()
        a = self.tentry_of("a.mp3")
        self.assertEqual(a.find("TEMPO").get("BPM"), "127.000000")
        self.assertIsNone(a.find("CUE_V2"))  # (a grid on another tempo than his: none put)


class VirtualDJLibrary(Base):
    def setUp(self):
        super().setUp()
        self.write_vdj([self.vsong("a.mp3")])
        self.grid = {"bpm": 128.0, "secs": 200.0, "first": 0.5, "bar": 0, "lead": LEAD}
        self.songs = [{"rel": "a.mp3", "grid": self.grid, "musical_key": "8A"},
                      {"rel": "c.mp3", "title": "C", "artist": "Y", "size": 4096}]

    def test_songs_lists_grid_key(self):
        said = otherdj.write_library("vdj", self.vdj, self.dir, self.src, self.songs, [("House", ["a.mp3", "c.mp3"])],
                                     None, self.backups)
        self.assertEqual(said, "1 song added, beat grid, BPM or key on 1 song, 1 playlist changed")
        a = self.vsong_of("a.mp3")
        self.assertEqual((a.find("Scan").get("Bpm"), a.find("Scan").get("Key")), ("%.6f" % (60 / 128), "Am"))
        self.assertEqual(a.find("Poi").get("Type"), "beatgrid")
        self.assertIsNotNone(self.vsong_of("c.mp3"))
        f = os.path.join(otherdj.mylists(self.vdj), "The Crate", "House.vdjfolder")
        self.assertEqual(otherdj._vread_list(f), [self.path("a.mp3"), self.path("c.mp3")])
        self.assertIn(b"\r\n", raw(f))
        self.assertEqual(otherdj.write_library("vdj", self.vdj, self.dir, self.src, self.songs,
                                               [("House", ["a.mp3", "c.mp3"])], None, self.backups), "")


class SyncHistory(Base):
    """Record-level Undo and Redo of a run's changes, through safesync's restore points."""

    def setUp(self):
        super().setUp()
        self.write_nml([self.entry("a.mp3", '<CUE_V2 NAME="AutoGrid" DISPL_ORDER="0" TYPE="4" START="50.000000" '
                                            'LEN="0.000000" REPEATS="-1" HOTCUE="0"><GRID BPM="128.000000"></GRID>'
                                            '</CUE_V2>')])
        self.orig = otherdj._tsnap(self.tentry_of("a.mp3"))

    def write(self):
        have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
        otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:A": {"ms": 12000}}}, self.backups, self.lead, have)
        b = otherdj._copies(self.backups, "traktor")[0]
        return otherdj.diff("nml", os.path.join(self.backups, b, "collection.nml"), self.nml)

    def test_undo_and_redo(self):
        items = self.write()
        self.assertEqual([i["id"] for i in items], ["entry:" + self.key("a.mp3")])
        after = otherdj._tsnap(self.tentry_of("a.mp3"))
        done, kept = otherdj.revert("nml", self.nml, items, self.backups)
        self.assertEqual(kept, 0)
        self.assertEqual(otherdj._tsnap(self.tentry_of("a.mp3")), self.orig)  # (the AutoGrid back on pad 1, GRID too)
        self.assertEqual(self.tentry_of("a.mp3").find("CUE_V2").find("GRID").get("BPM"), "128.000000")
        otherdj.revert("nml", self.nml, done, self.backups)  # Redo
        self.assertEqual(otherdj._tsnap(self.tentry_of("a.mp3")), after)

    def test_his_edit_since_stays(self):
        items = self.write()
        text = open(self.nml).read().replace('START="11962.000000"', 'START="15000.000000"')
        put(self.nml, text)
        done, kept = otherdj.revert("nml", self.nml, items, self.backups)
        self.assertEqual(kept, 1)
        cs = {(c.get("TYPE"), c.get("HOTCUE")): c.get("START") for c in self.tentry_of("a.mp3").findall("CUE_V2")}
        self.assertEqual(cs, {("0", "0"): "15000.000000", ("4", "-1"): "50.000000"})  # (his, and the grid kept off it)

    def test_library_undo_takes_out_what_it_added(self):
        otherdj.write_library("traktor", self.nml, self.dir, self.src, [{"rel": "a.mp3"}, {"rel": "c.mp3"}],
                              [("House", ["c.mp3"])], None, self.backups)
        b = otherdj._copies(self.backups, "traktor")[0]
        items = otherdj.diff("nml", os.path.join(self.backups, b, "collection.nml"), self.nml)
        self.assertEqual(sorted(i["id"].split(":")[0] for i in items), ["dir", "entry", "node"])
        done, kept = otherdj.revert("nml", self.nml, items, self.backups)
        self.assertEqual(kept, 0)
        self.assertIsNone(self.tentry_of("c.mp3"))
        _, tl, tf = otherdj._tlists(ET.parse(self.nml).getroot())
        self.assertEqual((tl, tf), ({}, {}))
        otherdj.revert("nml", self.nml, done, self.backups)  # Redo
        self.assertIsNotNone(self.tentry_of("c.mp3"))
        self.assertIn("/The Crate/House", otherdj._tlists(ET.parse(self.nml).getroot())[1])

    def test_vdj_lists_undo(self):
        self.write_vdj([self.vsong("a.mp3")])
        otherdj.write_library("vdj", self.vdj, self.dir, self.src, [{"rel": "a.mp3"}], [("House", ["a.mp3"])], None,
                              self.backups)
        b = os.path.join(self.backups, otherdj._copies(self.backups, "vdj")[0])
        items = otherdj.diff("vdjlists", os.path.join(b, "lists"), otherdj.mylists(self.vdj))
        self.assertEqual(sorted(i["id"] for i in items), ["dir:The Crate", "list:The Crate/House.vdjfolder"])
        done, kept = otherdj.revert("vdjlists", otherdj.mylists(self.vdj), items, self.backups)
        self.assertEqual(kept, 0)
        self.assertFalse(os.path.exists(os.path.join(otherdj.mylists(self.vdj), "The Crate")))

    def test_restore_point_and_undo(self):
        env = {"REKORDBOX_DB": os.path.join(self.t, "master.db"), "CRATE_SAFESYNC_IN": "1", "CRATE_UUIDS": "{}"}
        with mock.patch.dict(os.environ, env), mock.patch.object(safesync, "apps_open", lambda: []):
            os.makedirs(self.backups, exist_ok=True)
            mark = safesync.begin(self.dir, self.vols)
            have = otherdj.read_cues("traktor", self.nml, self.src, ["a.mp3"], self.lead)
            otherdj.write_cues("traktor", self.nml, {"a.mp3": {"hot:A": {"ms": 12000}}}, self.backups, self.lead, have)
            sid = safesync.end(self.dir, mark, self.vols)
            self.assertTrue(sid)
            row = next(r for r in safesync.history(self.dir) if r["id"] == sid)
            self.assertIn("nml", [p["kind"] for p in row["parts"]])
            self.assertEqual(safesync.undo(self.dir, sid, self.vols), ("", 0))
            self.assertEqual(otherdj._tsnap(self.tentry_of("a.mp3")), self.orig)
            self.assertEqual(safesync.redo(self.dir, sid, self.vols)[0], "")
            self.assertEqual([c.get("START") for c in self.tentry_of("a.mp3").findall("CUE_V2")
                              if c.get("HOTCUE") == "0"], ["11962.000000"])
        ps = mock.Mock(stdout="/Applications/Traktor Pro 3.app/Contents/MacOS/Traktor Pro 3\n/usr/sbin/cfprefsd\n")
        with mock.patch.object(safesync.subprocess, "run", lambda *a, **k: ps):
            self.assertEqual(safesync.apps_open(), ["Traktor"])  # (open: Undo waits until it closes)


class Synced(Base):
    """A whole cues.sync with rekordbox (in memory) and the real Traktor read and write."""

    def setUp(self):
        super().setUp()
        put(os.path.join(self.dir, "dj-tempo.json"),
            json.dumps({"a.mp3": {"grid": {"lead": LEAD}}, "c.mp3": {"grid": {"lead": LEAD}}}))
        cues.lead_of.__defaults__[0].clear()
        self.write_nml([self.entry("a.mp3", '<CUE_V2 NAME="Old" DISPL_ORDER="0" TYPE="0" START="9000.000000" '
                                            'LEN="0.000000" REPEATS="-1" HOTCUE="0"></CUE_V2>'),
                        self.entry("b.aiff"), self.entry("c.mp3")])
        self.mac = Fake("mac", "mac", {"a.mp3": {"hot:A": {"ms": 4000}}, "b.aiff": {"hot:A": {"ms": 8000}},
                                       "c.mp3": {"hot:A": {"ms": 4000}}})
        self.mac.file = os.path.join(self.dir, "master.db")
        for r in self.mac.have:
            self.mac.have[r]["time"] = 1.0
        real = cues.apply

        def apply(places, usb, writes, backups, problems, is_open, deck_open=None):
            mine = {p.name for p in places if p.kind in cues.OTHER}
            done = real([p for p in places if p.name in mine], usb, {n: w for n, w in writes.items() if n in mine},
                        backups, problems, is_open)
            return done | fake_apply([p for p in places if p.name not in mine], usb,
                                     {n: w for n, w in writes.items() if n not in mine}, backups, problems, is_open)
        gather = lambda src, usb, rels, mac_db, is_open, problems, dir=None, **k: (  # noqa: E731
            [self.mac] + cues.other_places(src, rels, dir, problems), [], [])
        for p in (mock.patch.object(cues, "apply", apply), mock.patch.object(cues, "GUARD", None),
                  mock.patch.object(cues, "gather", gather), mock.patch.object(cues, "OTHERS", ["traktor"])):
            p.start()
            self.addCleanup(p.stop)

    def run_(self, g):
        cues.GUARD = g
        return cues.sync(self.dir, self.src, None, rels=["a.mp3", "b.aiff", "c.mp3"], smart=False, keep=True,
                         is_open=lambda: False)

    def starts(self, rel):
        return [c.get("START") for c in self.tentry_of(rel).findall("CUE_V2") if c.get("HOTCUE") == "0"]


class FullSync(Synced):
    """The first read takes nothing in, a cue that differs waits for your Go, the same question each run; rekordbox's
    cues reach Traktor."""

    def test_first_read_waits_for_your_go(self):
        sigs = set()
        for _ in range(2):
            g = safesync.Guard()
            self.run_(g)
            self.assertEqual(g.held, {("a.mp3", "hot:A")})
            sigs |= {f["sig"] for f in g.found}
            self.assertEqual(self.mac.cues("a.mp3")["hot:A"]["ms"], 4000)  # (nothing taken in)
            self.assertEqual(self.starts("a.mp3"), ["9000.000000"])  # (nor written over)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(self.starts("b.aiff"), ["8000.000000"])  # (rekordbox's cues reach Traktor)
        self.assertEqual(self.starts("c.mp3"), ["3962.000000"])  # (the MP3 on Serato's and Engine's clock)
        self.run_(safesync.Guard(ok=sigs))
        self.assertEqual(self.mac.cues("a.mp3")["hot:A"]["ms"], 9038)  # (your Go: Traktor's cue comes in)
        g = safesync.Guard()
        self.assertEqual(self.run_(g).get("line"), "")
        self.assertEqual((g.held, g.found), (set(), []))

    def test_an_edit_in_traktor_later_comes_in(self):
        self.run_(safesync.Guard(ask=False))
        self.assertEqual(self.starts("b.aiff"), ["8000.000000"])
        time.sleep(0.01)
        put(self.nml, open(self.nml).read().replace('START="8000.000000"', 'START="16000.000000"').replace(
            'MODIFIED_DATE="2026/12/1"', 'MODIFIED_DATE="2026/12/20"'))
        self.run_(safesync.Guard())
        self.assertEqual(self.mac.cues("b.aiff")["hot:A"]["ms"], 16000)

    def test_a_name_the_app_reads_as_none_stays_yours(self):
        # ("Cue 1" or "Hot Cue" in VirtualDJ and "n.n." in Traktor are the app's own word for no name: written as
        # a name, it reads back as none, and that must never be taken for your name taken off)
        self.write_vdj([self.vsong("b.aiff"), self.vsong("c.mp3")])
        names = {"a.mp3": {"hot:A": {"ms": 4000}},
                 "b.aiff": {"hot:A": {"ms": 8000, "name": "Cue 1"}, "hot:B": {"ms": 9000, "name": "Hot Cue"}},
                 "c.mp3": {"hot:A": {"ms": 4000, "name": "n.n."}}}
        self.mac = Fake("mac", "mac", json.loads(json.dumps(names)))
        self.mac.file = os.path.join(self.dir, "master.db")
        for r in self.mac.have:
            self.mac.have[r]["time"] = 1.0
        for kinds in (["vdj"], ["traktor"], ["vdj", "traktor"]):
            with mock.patch.object(cues, "OTHERS", kinds):
                for _ in range(3):
                    self.run_(safesync.Guard())
                    self.assertEqual({r: self.mac.cues(r) for r in names}, names, kinds)
        self.assertEqual([p.get("Pos") for p in self.vsong_of("b.aiff").findall("Poi")], ["8.000000", "9.000000"])
        self.assertEqual([p.get("Name") for p in self.vsong_of("c.mp3").findall("Poi")], ["n.n."])
        self.assertEqual(self.starts("b.aiff"), ["8000.000000"])
        self.assertEqual(self.starts("c.mp3"), ["3962.000000"])

    def test_open_traktor_waits(self):
        before = raw(self.nml)
        self.ps = ["Traktor"]
        self.run_(safesync.Guard(ask=False))
        self.assertEqual(raw(self.nml), before)  # (open: read, never written)
        self.ps = []
        self.run_(safesync.Guard(ask=False))
        self.assertEqual(self.starts("b.aiff"), ["8000.000000"])  # (closed: the next run brings it up to date)


class HeldStart(Synced):
    """An MP3 whose start was read as 0 behind its big cover keeps it while Traktor or VirtualDJ has cues for it: not
    one cue moves in any app, and an edit made there comes in as it was made (cues.held_elsewhere)."""
    MINE = {"hot:A": {"ms": 4000}, "hot:B": {"ms": 6000}, "hot:C": {"ms": 7000, "end": 9000}, "mem:20000": {"ms": 20000}}

    def setUp(self):
        super().setUp()
        big(self.path("c.mp3"))
        for p in (mock.patch.object(cues, "mac_open", lambda db: mock.Mock()),  # (rekordbox, asked when no note tells)
                  mock.patch.object(cues, "mac_read", lambda db, src, rels: {r: h for r, h in self.mac.have.items() if r in rels})):
            p.start()
            self.addCleanup(p.stop)

    def fresh(self, mine=None, inner=""):
        """The song with your cues in rekordbox, given to Traktor on the start it had."""
        self.write_nml([self.entry("b.aiff"), self.entry("c.mp3", inner)])
        self.mac.have["c.mp3"]["cues"] = json.loads(json.dumps(mine or self.MINE))
        put(os.path.join(self.dir, "dj-tempo.json"), json.dumps({"c.mp3": {"grid": {"lead": 0.0}}}))
        cues.lead_of.__defaults__[0].clear()
        self.go()

    def go(self, ok=None):
        g = safesync.Guard(ok=ok or set())
        line = self.run_(g).get("line")
        safesync.held_put(self.dir, "mac", g)
        self.sigs = {f["sig"] for f in g.found}
        return line, sorted(g.held)

    def measured(self):
        return measure(self.dir, self.src, ["b.aiff", "c.mp3"], self.vols)

    def kept(self):
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": 0.0}, []))

    def traktor(self):
        return sorted((c.get("HOTCUE"), float(c.get("START")), float(c.get("LEN"))) for c in self.tentry_of("c.mp3").findall("CUE_V2"))

    def rekordbox(self, c=None):
        if c is not None:
            self.mac.have["c.mp3"].update(cues=json.loads(json.dumps(c)), time=time.time() + 60)
        return self.mac.cues("c.mp3")

    def edit(self, hot, **new):
        time.sleep(0.01)
        tree = ET.parse(self.nml)
        for e in tree.getroot().find("COLLECTION").findall("ENTRY"):
            if e.find("LOCATION").get("FILE") == "c.mp3":
                e.set("MODIFIED_DATE", "2026/12/20")
                next(c for c in e.findall("CUE_V2") if c.get("HOTCUE") == hot).attrib.update(new)
        put(self.nml, ET.tostring(tree.getroot(), encoding="unicode"))

    ALL = [("-1", 20000.0, 0.0), ("0", 4000.0, 0.0), ("1", 6000.0, 0.0), ("2", 7000.0, 2000.0)]

    def still(self, traktor, rekordbox):
        """Runs from here on: the start stays, and nothing moves or is asked."""
        for _ in range(3):
            self.kept()
            self.assertEqual(self.go(), ("", []))
            self.assertEqual((self.traktor(), {k: (v["ms"], v.get("end")) for k, v in self.rekordbox().items()}), (traktor, rekordbox))

    RB = {"hot:A": (4000, None), "hot:B": (6000, None), "hot:C": (7000, 9000), "mem:20000": (20000, None)}

    def test_a_song_traktor_has_keeps_its_start_and_its_cues(self):
        self.fresh()
        self.still(self.ALL, self.RB)

    def test_a_loop_made_longer_there_comes_in_as_made(self):
        for before in (True, False):  # (made before the first run that would measure, or after it)
            self.fresh({"hot:B": {"ms": 5000, "end": 7000}})
            if not before:
                self.kept(), self.go()
            self.edit("1", LEN="2500.000000")
            self.kept(), self.go()
            self.still([("1", 5000.0, 2500.0)], {"hot:B": (5000, 7500)})

    def test_a_cue_made_a_loop_or_moved_as_far_as_the_start_comes_in(self):
        for new, there, here in (({"LEN": "2000.000000", "TYPE": "5"}, (4000.0, 2000.0), (4000, 6000)),
                                 ({"START": "3962.000000"}, (3962.0, 0.0), (3962, None)),
                                 ({"START": "4038.000000"}, (4038.0, 0.0), (4038, None))):
            self.fresh({"hot:A": {"ms": 4000}})
            self.edit("0", **new)
            self.kept(), self.go()
            self.still([("0", *there)], {"hot:A": here})

    def test_memory_cues_as_far_apart_as_the_start_stay_two(self):
        two = {"mem:8000": {"ms": 8000}, "mem:8038": {"ms": 8038}}
        for given in (two, {"mem:8000": {"ms": 8000}}):
            self.fresh(given)
            self.kept(), self.go()
            self.rekordbox(two)
            self.go()
            self.still([("-1", 8000.0, 0.0), ("-1", 8038.0, 0.0)], {"mem:8000": (8000, None), "mem:8038": (8038, None)})

    def test_a_question_that_waits_stays_the_one_it_was(self):
        self.fresh({"hot:A": {"ms": 4000}, "hot:B": {"ms": 6000}}, '<CUE_V2 NAME="Old" DISPL_ORDER="0" TYPE="0" '
                   'START="9000.000000" LEN="0.000000" REPEATS="-1" HOTCUE="0"></CUE_V2>')
        asked = self.sigs
        for _ in range(2):
            self.kept()
            self.assertEqual(self.go()[1], [("c.mp3", "hot:A")])
            self.assertEqual(self.sigs, asked)
        self.go(ok=asked)  # (your Go: Traktor's comes in, where it was)
        self.still([("0", 9000.0, 0.0), ("1", 6000.0, 0.0)], {"hot:A": (9000, None), "hot:B": (6000, None)})

    def test_undo_a_failed_write_and_traktor_open(self):
        self.fresh()
        moved = {**self.MINE, "hot:A": {"ms": 5000}}
        self.rekordbox(moved)
        self.go()
        self.kept(), self.go()
        with open(os.path.join(self.dir, "cues-history.json")) as f:
            last = json.load(f)[-1]
        cues.undo_run(self.dir, self.src, None, last, is_open=lambda: False)
        self.kept(), self.go()  # (rekordbox's own cue back too: the one stood in for here is no file Undo writes)
        self.still(self.ALL, self.RB)
        self.rekordbox(moved)
        with mock.patch.object(otherdj, "_put", side_effect=OSError("No space left on device")):
            self.kept(), self.go()
        self.ps = ["Traktor"]
        self.kept(), self.go()
        self.assertEqual(self.traktor(), self.ALL)  # (open: read, never written)
        self.ps = []
        self.kept(), self.go()
        self.still([self.ALL[0], ("0", 5000.0, 0.0)] + self.ALL[2:], {**self.RB, "hot:A": (5000, None)})

    def test_a_run_cut_short_before_it_noted_what_it_wrote(self):
        self.fresh()
        self.kept()
        self.rekordbox({**self.MINE, "hot:A": {"ms": 5000}})
        real = cues.save

        class Cut(BaseException):
            pass

        def save(path, data):
            if path.endswith("cues-state.json"):
                raise Cut()
            return real(path, data)
        with mock.patch.object(cues, "save", save), self.assertRaises(Cut):
            self.go()
        self.kept(), self.go()
        self.still([self.ALL[0], ("0", 5000.0, 0.0)] + self.ALL[2:], {**self.RB, "hot:A": (5000, None)})

    def test_virtualdj_holds_it_too(self):
        with mock.patch.object(cues, "OTHERS", ["vdj"]):
            self.write_vdj([self.vsong("b.aiff"), self.vsong("c.mp3")])
            self.fresh({"hot:A": {"ms": 4000}})
            for _ in range(3):
                self.kept()
                self.assertEqual(self.go(), ("", []))
                self.assertEqual([p.get("Pos") for p in self.vsong_of("c.mp3").findall("Poi")], ["4.000000"])
                self.assertEqual(self.rekordbox()["hot:A"]["ms"], 4000)

    def test_let_go_it_is_measured_once_and_right_everywhere(self):
        self.fresh()
        self.kept()
        note = os.path.join(self.dir, "cues-state.json")
        with open(note) as f:
            state = json.load(f)
        state["tracks"]["c.mp3"].pop("traktor")
        state["otherRead"]["traktor"].pop("c.mp3")
        put(note, json.dumps(state))
        self.write_nml([self.entry("b.aiff"), self.entry("c.mp3")])
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, ["c.mp3"]))
        for _ in range(3):
            self.go()
            self.assertEqual(self.traktor(), [(h, at - 38, n) for h, at, n in self.ALL])  # (given anew, on the right start)
            self.assertEqual({k: (v["ms"], v.get("end")) for k, v in self.rekordbox().items()}, self.RB)
            self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, []))  # (and not a second time)

    def test_a_song_no_app_has_is_measured(self):
        self.write_nml([self.entry("b.aiff")])  # (Traktor is there, without this song)
        self.go()
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, ["c.mp3"]))
        self.assertEqual(self.measured()[1], [])

    def test_its_tags_written_anew_it_still_keeps_its_start(self):
        """(A changed file is listened to anew, as ever: its start is read as it was before.)"""
        self.fresh()
        self.kept()
        with open(self.path("c.mp3"), "ab") as f:
            f.write(bytes(100))
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": 0.0}, ["c.mp3"]))
        self.still(self.ALL, self.RB)

    def test_it_keeps_its_start_under_a_new_name(self):
        """(Its cue notes don't follow a rename: they're found under the names it had, one before the other.)"""
        self.fresh()
        self.kept()
        moved = ""
        for was, now in (("c.mp3", "e.mp3"), ("e.mp3", "f.mp3"), ("f.mp3", "c.mp3")):  # (and back again)
            os.rename(self.path(was), self.path(now))
            moved += f"{was}\t{now}\n"
            put(os.path.join(self.dir, "dj-moved.tsv"), moved)
            dj.follow(self.dir, self.src)
            self.assertEqual(measure(self.dir, self.src, ["b.aiff", now], self.vols), ({"b.aiff": 0.0, now: 0.0}, []))

    def test_traktor_first_used_after_it_was_measured(self):
        """Its cues are the same sound in rekordbox from the first run on: with The Crate's own grid alone, and when
        smart cues or rekordbox's grid come later."""
        self.write_nml([self.entry("b.aiff")])
        self.mac.have["c.mp3"]["cues"] = {"hot:A": {"ms": 4000}}
        self.go()
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, ["c.mp3"]))

        def note(name, d):
            put(os.path.join(self.dir, name), json.dumps(d))
            cues.lead_of.__defaults__[0].clear()
        note("dj-tempo.json", {"c.mp3": {"own": {"lead": LEAD}}})
        self.write_nml([self.entry("b.aiff"), self.entry("c.mp3")])
        self.go()
        self.assertEqual(self.traktor(), [("0", 3962.0, 0.0)])
        self.edit("0", START="5000.000000")
        self.go()
        smart = lambda **k: {"songs": {"c.mp3": {"v": smartcues.VERSION, "points": [{"id": 1, "s": 30.0, "label": "Drop"}], **k}}}  # noqa: E731
        for n in (None, ("smart-cues.json", smart(lead=LEAD)), ("smart-cues.json", smart(lead=0.0, put=[1])),
                  ("dj-tempo.json", {"c.mp3": {"grid": {"lead": LEAD}}})):
            if n:
                note(*n)
            for _ in range(2):
                self.assertEqual((self.go(), self.traktor(), self.rekordbox()["hot:A"]["ms"]), (("", []), [("0", 5000.0, 0.0)], 5038), n)
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, []))  # (its start stays)

    NOTES = ("cues-state.json", "dj-analysis.json", "dj-tempo.json")

    def lose(self, *names):
        """These notes gone (a disk that filled up, a folder put back from a copy without them)."""
        for name in names:
            put(os.path.join(self.dir, name), "{}")  # (measure() makes a missing dj-analysis.json itself)
            if name != "dj-analysis.json":
                os.remove(os.path.join(self.dir, name))
        cues.lead_of.__defaults__[0].clear()

    def test_its_notes_lost_it_still_keeps_its_start(self):
        """Traktor has its cues: no question comes of it and nothing is added there, whichever notes are gone."""
        for lost in (self.NOTES[:1], self.NOTES[:2], self.NOTES[1:2], self.NOTES[1:], self.NOTES):
            for before in (True, False):  # (before the first run that would measure, or after it)
                with self.subTest(lost=lost, before=before):
                    self.lose(*self.NOTES)
                    os.remove(os.path.join(self.dir, "dj-analysis.json"))
                    self.fresh()
                    if not before:
                        self.kept(), self.go()
                    self.lose(*lost)
                    self.assertEqual(self.measured()[0], {"b.aiff": 0.0, "c.mp3": 0.0})
                    self.assertEqual((self.go()[1], self.traktor()), ([], self.ALL))
                    self.still(self.ALL, self.RB)

    def test_its_note_lost_and_traktor_cant_be_read(self):
        self.fresh()
        self.lose(*self.NOTES)
        with open(self.nml) as f:
            whole = f.read()
        put(self.nml, whole[:len(whole) // 2])
        with mock.patch("builtins.print"):
            self.assertEqual(self.measured()[0]["c.mp3"], 0.0)
        put(self.nml, whole)
        self.kept(), self.go()
        self.still(self.ALL, self.RB)

    def test_no_note_of_it_and_a_cue_in_rekordbox(self):
        """It can't tell what else its cues went to: it keeps its start. One with no cue anywhere is new: measured."""
        self.write_nml([self.entry("b.aiff")])
        self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": 0.0}, []))
        self.lose(*self.NOTES)
        os.remove(os.path.join(self.dir, "dj-analysis.json"))
        for n in (RuntimeError("the library can't be read"), sqlite3.DatabaseError("file is not a database")):
            self.mac.have["c.mp3"]["cues"] = {}
            with mock.patch.object(cues, "mac_open", side_effect=n), mock.patch("builtins.print"):
                self.assertEqual(self.measured()[0]["c.mp3"], 0.0, n)
        self.assertEqual(self.saved(), set())  # (held for now only: it couldn't tell)
        with mock.patch.object(cues, "mac_open", side_effect=FileNotFoundError("no rekordbox here")):
            self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, ["c.mp3"]))
        self.lose(*self.NOTES)  # (and as a song that has just come)
        self.assertEqual(self.measured()[0]["c.mp3"], LEAD)

    def saved(self):
        with open(os.path.join(self.dir, "dj-analysis.json")) as f:
            return {r for r, c in json.load(f).items() if "held" in c}

    @contextlib.contextmanager
    def without(self):
        """Traktor's library out of reach."""
        with mock.patch.object(cues, "OTHERS", []), mock.patch.object(otherdj, "active", lambda d: []):
            yield

    def held_on(self, text=None):
        """The song in Traktor, and the notes of its cues lost (or left as text) while Traktor can't be reached."""
        self.lose(*self.NOTES)
        os.remove(os.path.join(self.dir, "dj-analysis.json"))
        self.fresh()
        self.kept()
        self.assertEqual(self.saved(), set())  # (its notes tell: nothing is kept with it)
        self.lose("cues-state.json") if text is None else put(os.path.join(self.dir, "cues-state.json"), text)
        with self.without():
            self.kept()
            self.assertEqual(self.go()[1], [])

    def test_its_notes_lost_it_keeps_its_start_on_every_later_run(self):
        """The first run after that writes new notes, which don't say Traktor has it: the hold is kept with the song."""
        for text in (None, '{"tracks": {"c.mp3"', '{"tracks": {}}'):
            for broken in (False, True):  # (Traktor out of reach, or its library can't be read)
                with self.subTest(text=text, broken=broken):
                    self.held_on(text)
                    with open(self.nml) as f:
                        whole = f.read()
                    if broken:
                        put(self.nml, whole[:len(whole) // 2])
                    with self.without() if not broken else mock.patch("builtins.print"):
                        for _ in range(2):
                            self.kept()
                            self.assertEqual(self.go()[1], [])
                    put(self.nml, whole)
                    self.still(self.ALL, self.RB)
                    self.assertEqual(self.saved(), {"c.mp3"})

    def test_a_run_cut_short_keeps_the_hold(self):
        self.fresh()
        self.kept()
        self.lose("cues-state.json")
        with self.without(), mock.patch.object(dj_analyze, "one", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            measure(self.dir, self.src, ["b.aiff", "c.mp3", "d.mp3"], self.vols)
        with self.without():
            self.go()  # (the cues have notes again, and none says Traktor has it)
            self.kept()

    def test_the_hold_follows_the_song(self):
        """Its tags written anew, a rename, made lossless and an MP3 again, and a new copy that stands for it."""
        self.held_on()
        rels = lambda now: ["b.aiff", now]  # noqa: E731
        with self.without():
            with open(self.path("c.mp3"), "ab") as f:
                f.write(bytes(100))
            self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": 0.0}, ["c.mp3"]))
            for was, now, note in (("c.mp3", "e.mp3", "dj-moved.tsv"), ("e.mp3", "e.aiff", "dj-converted.tsv"),
                                   ("e.aiff", "f.mp3", "dj-replaced.tsv")):
                os.remove(self.path(was))
                big(self.path(now)) if now.endswith("mp3") else put(self.path(now), "x" * 4096)
                put(os.path.join(self.dir, note), f"{was}\t{now}\n")
                dj.follow(self.dir, self.src)
                for _ in range(2):
                    self.assertEqual(measure(self.dir, self.src, rels(now), self.vols)[0], {"b.aiff": 0.0, now: 0.0})
                    self.assertEqual(self.saved(), {now})
            for was, now, note in (("f.mp3", "g.mp3", ("dj-replaced.tsv", "f.mp3\tg.mp3\n")),  # (its file new in this run)
                                   ("g.mp3", "h.mp3", ("twins.json", json.dumps({"merged": [{"gone": "g.mp3", "keep": "h.mp3"}]})))):
                os.remove(self.path(was))
                big(self.path(now))
                put(os.path.join(self.dir, note[0]), note[1])
                for _ in range(2):
                    self.assertEqual(measure(self.dir, self.src, rels(now), self.vols)[0], {"b.aiff": 0.0, now: 0.0})
                    self.assertEqual(self.saved(), {now})
            big(self.path("new.mp3"))  # (another song isn't held for it)
            self.assertEqual(measure(self.dir, self.src, rels("new.mp3") + ["h.mp3"], self.vols)[0],
                             {"b.aiff": 0.0, "h.mp3": 0.0, "new.mp3": LEAD})

    def test_only_redo_auto_cues_lets_it_go(self):
        put(os.path.join(self.dir, "smart-cues.json"), json.dumps({"songs": {"c.mp3": {
            "v": smartcues.VERSION, "points": [{"id": 1, "s": 30.0, "label": "Drop"}]}}}))
        redo = lambda op="redo": smartedit.queue(self.dir, {"op": op, "files": ["c.mp3"]})  # noqa: E731
        redo()  # (asked for before the notes were lost: the hold is newer)
        self.held_on()
        with self.without():
            self.kept()
            redo(), redo("unredo")
            self.kept()
            redo()
        self.kept()  # (Traktor is there, and has it: that holds it still)
        with self.without():
            self.assertEqual(self.measured(), ({"b.aiff": 0.0, "c.mp3": LEAD}, ["c.mp3"]))
            self.assertEqual((self.saved(), self.measured()), (set(), ({"b.aiff": 0.0, "c.mp3": LEAD}, [])))

    def test_a_redo_lets_it_go_after_it_was_taken_too(self):
        """(A start that couldn't be measured in the run of the redo is measured in a later one.)"""
        self.held_on()
        for since, want in ((1.0, 0.0), ("x", 0.0), (None, 0.0), (time.time() + 60, LEAD)):
            put(os.path.join(self.dir, "smart-cues.json"), json.dumps({"songs": {"c.mp3": {"anew": since}, "b.aiff": None}}))
            with self.without():
                self.assertEqual(self.measured()[0]["c.mp3"], want, since)
        self.assertIn("anew", smartcues.KEEP)

    def test_a_hold_that_isnt_for_lost_notes_is_never_kept(self):
        """Its notes there, or Traktor's library can't be read: a new song is measured once it can."""
        self.fresh()
        big(self.path("d.mp3"))
        rels = ["b.aiff", "c.mp3", "d.mp3"]
        with open(self.nml) as f:
            whole = f.read()
        put(self.nml, whole[:len(whole) // 2])
        with mock.patch("builtins.print"):
            for _ in range(2):
                self.assertEqual(measure(self.dir, self.src, rels, self.vols)[0], {r: 0.0 for r in rels})
                self.assertEqual(self.saved(), set())
        put(self.nml, whole)
        for drawn in (["d.mp3"], []):
            self.assertEqual(measure(self.dir, self.src, rels, self.vols), ({"b.aiff": 0.0, "c.mp3": 0.0, "d.mp3": LEAD}, drawn))
            self.assertEqual(self.saved(), set())

    def test_an_odd_note_never_stops_a_run(self):
        self.fresh()
        self.write_nml([self.entry("b.aiff")])  # (the notes alone tell, or rekordbox when there are none)
        note = os.path.join(self.dir, "cues-state.json")
        for text, held in (("null", True), ("[]", True), ('{"tracks": ', True), ("{}", True), ('{"tracks": null, "otherRead": null}', True),
                           ('{"tracks": {"c.mp3": null}}', False), ('{"tracks": {"c.mp3": {"traktor": null}}}', True),
                           ('{"tracks": {"c.mp3": {"traktor": {}}}}', True), ('{"tracks": {"c.mp3": {"serato@X": null}}}', True),
                           ('{"tracks": {"c.mp3": {"mac": {"hot:A": {"ms": 4000}}, "truth": null}}}', False),
                           ('{"otherRead": {"traktor": {"c.mp3": 1}}}', True), ('{"tracks": {}, "otherRead": {"traktor": null}}', True),
                           ('{"otherRead": {"traktor": null}}', True), ('{"otherRead": {"traktor": 5}}', True)):
            put(note, text)
            with mock.patch("builtins.print"):
                self.assertEqual(cues.held_elsewhere(self.dir, ["c.mp3"], self.src, self.vols), {"c.mp3"} if held else set(), text)
        os.remove(note)
        self.assertEqual(cues.held_elsewhere(self.dir, ["c.mp3"], self.src, self.vols), {"c.mp3"})
        self.mac.have["c.mp3"]["cues"] = {}  # (no cue anywhere: a song like a new one)
        for text in ("{}", '{"tracks": null}', '{"tracks": []}', None):
            self.lose("cues-state.json") if text is None else put(note, text)
            self.assertEqual(cues.held_elsewhere(self.dir, ["c.mp3"], self.src, self.vols), set(), text)
        put(note, '{"tracks": {"other.mp3": {"truth": {}}}}')
        for win, lose, held in (("Traktor", "rekordbox", {"c.mp3"}), ("rekordbox", "VirtualDJ", {"c.mp3"}),
                                ("rekordbox", "Serato", {"b.aiff", "c.mp3"}),  # (Serato is used: every song)
                                ("rekordbox", "Engine DJ", set())):  # (a question that waits, nothing noted yet)
            ask = {"rel": "c.mp3", "win": {"app": win}, "lose": [{"app": lose}]}
            with mock.patch.object(safesync, "held", lambda d, ask=ask: [ask]):
                self.assertEqual(cues.held_elsewhere(self.dir, ["b.aiff", "c.mp3"], self.src, self.vols), held, (win, lose))
        with mock.patch.object(safesync, "held", lambda d: [None]), mock.patch("builtins.print"):
            self.assertEqual(cues.held_elsewhere(self.dir, ["c.mp3"], self.src, self.vols), {"c.mp3"})  # (it can't tell)


class Detection(Base):
    def test_only_what_is_installed(self):
        put(self.nml, "<NML></NML>")
        self.assertEqual((otherdj.installed("traktor"), otherdj.status(self.dir), otherdj.active(self.dir)),
                         (False, [], []))
        self.app("Native Instruments/Traktor Pro 3/Traktor Pro 3.app")
        self.assertTrue(otherdj.installed("traktor"))
        self.assertEqual(otherdj.status(self.dir), [{"kind": "traktor", "name": "Traktor", "on": True, "found": True,
                                                     "open": False}])
        self.assertEqual(otherdj.active(self.dir), ["traktor"])
        put(os.path.join(self.dir, otherdj.OPTS), json.dumps({"traktor": False}))
        self.assertEqual(otherdj.active(self.dir), [])
        self.assertFalse(otherdj.status(self.dir)[0]["on"])
        self.app("VirtualDJ.app")
        self.assertEqual([s["kind"] for s in otherdj.status(self.dir)], ["traktor", "vdj"])
        self.assertFalse(otherdj.status(self.dir)[1]["found"])  # (no database yet: open it once)
        self.ps = ["VirtualDJ"]
        self.assertTrue(otherdj.status(self.dir)[1]["open"])

    def test_a_test_never_sees_the_macs_own_apps(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("CRATE_APPS")
            self.assertEqual(otherdj._apps(), [])


if __name__ == "__main__":
    unittest.main()
