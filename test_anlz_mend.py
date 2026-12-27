"""A song's analysis on the USB that rekordbox 7.3 left broken (a hot cue outside its list, the list's count and
the file's length not updated: rekordbox then shows the song with no waveform and no cues) is made whole again by
The Crate (cues.anlz_ok, anlz_mend; rekordbox_usb.mend in every run and every minute while rekordbox is open),
cues kept, backed up first; while rekordbox is open only a file it hasn't touched for a minute. Run with:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_anlz_mend"""
import glob, os, shutil, struct, tempfile, unittest
from unittest import mock

import numpy as np
from pyrekordbox.anlz import AnlzFile

import anlz, cues, place, rekordbox_usb, tempo

os.environ.setdefault("REKORDBOX_DB", "/nonexistent-crate-test/master.db")  # (never this Mac's own library)

G = {"bpm": 120.0, "first": 0.1, "bar": 0, "lead": 0.0, "secs": 20.0, "samples": 20 * 44100, "rate": 44100}
CUES = {"hot:A": {"ms": 1000, "name": "", "color": 0}, "hot:B": {"ms": 2000, "name": "", "color": 0},
        "hot:C": {"ms": 3000, "name": "", "color": 0}, "mem:500": {"ms": 500, "name": "", "color": 0}}


def made(path="/x/a.mp3"):
    dat, ext = anlz.files(G, np.tile(np.linspace(0.1, 1, 3000, dtype=np.float32)[:, None], (1, 5)), path)
    return cues.anlz_apply(dat, CUES, False), cues.anlz_apply(ext, CUES, True)


def broken(dat):
    """dat as rekordbox 7.3 leaves it: the hot cue list's size one cue short (that cue then sits on its own after
    the list), its count one more than it holds, and the file's length in its header not updated."""
    for name, i, size in cues.tags(dat):
        if name == b"PCOB" and struct.unpack(">I", dat[i + 12:i + 16])[0] == 1:  # (1: hot cues)
            count = struct.unpack(">H", dat[i + 18:i + 20])[0]
            dat = dat[:i + 8] + struct.pack(">I", size - 56) + dat[i + 12:i + 18] + struct.pack(">H", count + 1) + \
                dat[i + 20:]
            return dat[:8] + struct.pack(">I", len(dat) - 56) + dat[12:]
    raise AssertionError("no hot cue list")


def cuts(data):
    """Every place a cut could end the file inside its cue lists: every byte of each list's header, each cue
    entry's end, and the middle of each entry."""
    out = set()
    for name, i, end in cues.parts(data):
        if name in (b"PCOB", b"PCO2"):
            j = i + struct.unpack(">I", data[i + 4:i + 8])[0]
            out |= set(range(i, j + 1))
            while j < end:
                step = struct.unpack(">I", data[j + 8:j + 12])[0]
                out |= {j + step // 2, j + step}
                j += step
    return sorted(out)


def parsed(data):
    """The file's parts in order, once pyrekordbox has read every part but its cue lists (it stops on the short cue
    entries rekordbox 7 itself writes; cues.anlz_ok checks those)."""
    AnlzFile.parse(cues.uncued(data))
    return [n.decode() for n, _, _ in cues.parts(data)]


def lists(data):
    """Each cue list in the file: (part, kind 1 hot or 0 memory, its count, the cues it holds by our reader)."""
    out = []
    for name, i, end in cues.parts(data):
        if name in (b"PCOB", b"PCO2"):
            kind = struct.unpack(">I", data[i + 12:i + 16])[0]
            count = struct.unpack(">H", data[i + 18:i + 20] if name == b"PCOB" else data[i + 16:i + 18])[0]
            head = b"PMAI" + struct.pack(">II", 28, 28 + end - i) + bytes(16)
            out.append((name.decode(), kind, count, sorted(cues.anlz_cues(head + data[i:end]))))
    return out


class Leftovers(unittest.TestCase):
    def test_a_hot_cue_only_in_the_old_list_is_not_the_songs(self):
        """rekordbox 7 wrote the new list (D, H) and left older cues in the .EXT's old one: only D and H count."""
        now = {"hot:D": {"ms": 4000}, "hot:H": {"ms": 8000}}
        ext = cues.anlz_apply(made()[1], now, True)
        old = cues.pcob(1, [("hot:A", {"ms": 56}), ("hot:B", {"ms": 1500})])
        i, end = next((i, end) for name, i, end in cues.parts(ext) if name == b"PCOB")
        mixed = ext[:i] + old + ext[end:]
        mixed = mixed[:8] + struct.pack(">I", len(mixed)) + mixed[12:]
        self.assertEqual(sorted(cues.anlz_cues(mixed)), ["hot:D", "hot:H"])
        got = cues.anlz_cues(cues.anlz_apply(mixed, {**now, "hot:C": {"ms": 3000}}, True))
        self.assertEqual({k: v["ms"] for k, v in got.items()}, {"hot:C": 3000, "hot:D": 4000, "hot:H": 8000})

    def test_a_new_list_cut_short_takes_none_away(self):
        ext = cues.anlz_apply(made()[1], {"hot:D": {"ms": 4000}, "hot:H": {"ms": 8000}}, True)
        i, end = next((i, end) for name, i, end in cues.parts(ext) if name == b"PCO2")
        self.assertEqual(sorted(cues.anlz_cues(ext[:end - 20])), ["hot:D", "hot:H"])


class Whole(unittest.TestCase):
    def test_made_files_are_whole_and_read_back_as_rekordbox_does(self):
        dat, ext = made()
        self.assertTrue(cues.anlz_ok(dat) and cues.anlz_ok(ext))
        self.assertEqual(parsed(dat), ["PPTH", "PVBR", "PQTZ", "PWAV", "PWV2", "PCOB", "PCOB"])
        self.assertEqual(cues.anlz_cues(dat), cues.anlz_cues(ext))

    def test_cues_lie_where_rekordbox_7_puts_them(self):
        """Dec 22: rekordbox showed songs with memory cues with no waveform and no cues, on the USB and on the Mac,
        until their files held each cue where rekordbox 7 itself puts it: the .DAT's hot list hot cues A to C, its
        memory list every memory cue (in time order); the .EXT's old hot list hot cues D to H, its old memory list
        empty, its new lists every hot and every memory cue."""
        some = {k: {"ms": 1000 * n + 500, "name": "", "color": 0} for n, k in enumerate(
            ["hot:A", "hot:B", "hot:C", "hot:D", "hot:H", "mem:9000", "mem:700"])}
        some["mem:9000"]["ms"], some["mem:700"]["ms"] = 9000, 700
        dat, ext = (cues.anlz_apply(d, some, e) for d, e in zip(made(), (False, True)))
        hot, mem = ["hot:A", "hot:B", "hot:C", "hot:D", "hot:H"], ["mem:700", "mem:9000"]
        self.assertEqual(lists(dat), [("PCOB", 1, 3, hot[:3]), ("PCOB", 0, 2, mem)])
        self.assertEqual(lists(ext), [("PCOB", 1, 2, hot[3:]), ("PCOB", 0, 0, []), ("PCO2", 1, 5, hot),
                                      ("PCO2", 0, 2, mem)])
        self.assertTrue(cues.anlz_ok(dat) and cues.anlz_ok(ext))
        self.assertEqual(cues.anlz_merged({"a.DAT": dat, "a.EXT": ext}), {k: cues.clean(v) for k, v in some.items()})
        parsed(dat), parsed(ext)

    def test_broken_file_is_seen(self):
        dat, _ = made()
        bad = broken(dat)
        self.assertFalse(cues.anlz_ok(bad))
        self.assertIn(b"PCPT", [n for n, _, _ in cues.tags(bad)])  # (a cue outside its list)
        self.assertFalse(cues.anlz_ok(dat[:-1]))
        self.assertFalse(cues.anlz_ok(b"PMAI" + b"\0" * 20))
        # the cue left past its list is read as the list's (rekordbox's count still has it), and nothing past it
        self.assertEqual(sorted(cues.anlz_cues(bad)), ["hot:A", "hot:B", "hot:C", "mem:500"])

    def test_apply_drops_a_cue_outside_its_list(self):
        dat, _ = made()
        fixed = cues.anlz_apply(broken(dat), CUES, False)
        self.assertTrue(cues.anlz_ok(fixed))
        self.assertEqual(fixed, dat)
        self.assertEqual(parsed(fixed), parsed(dat))


def rb_list(kind, entries):
    """A cue list as rekordbox 7.3 writes it in its own USB exports (the Lexar's 17 files outside The Crate's folder):
    status 0 and no order links (0xFFFF both ways), where The Crate's writer puts 4 and links them."""
    body = b""
    for hot, ms in entries:
        body += b"PCPT" + struct.pack(">IIIIIHHBBHII", 28, 56, hot, 0, 0x10000, 0xFFFF, 0xFFFF, 1, 0, 1000, ms,
                                      0xFFFFFFFF) + bytes(16)
    return b"PCOB" + struct.pack(">IIIHHI", 24, 24 + len(body), kind, 0, len(entries), 0xFFFFFFFF) + body


def rb_rewrite(data, entries):
    """data with its hot cue list rewritten whole, the way rekordbox does a cue edit done right: list, count and
    file length all updated."""
    for name, i, size in cues.tags(data):
        if name == b"PCOB" and struct.unpack(">I", data[i + 12:i + 16])[0] == 1:
            out = data[:i] + rb_list(1, entries) + data[i + size:]
            return out[:8] + struct.pack(">I", len(out)) + out[12:]
    raise AssertionError("no hot cue list")


def lexar_broken(data):
    """The shape the Lexar's broken files have: the count kept (4), the list cut to its first cue, the next cue left on
    its own after the list, the file's length right."""
    for name, i, size in cues.tags(data):
        if name == b"PCOB" and struct.unpack(">I", data[i + 12:i + 16])[0] == 1:
            out = data[:i + 8] + struct.pack(">I", 24 + 56) + data[i + 12:i + 18] + struct.pack(">H", 4) + \
                data[i + 20:i + 24 + 112] + data[i + size:]
            return out[:8] + struct.pack(">I", len(out)) + out[12:]
    raise AssertionError("no hot cue list")


class RekordboxEdits(unittest.TestCase):
    """What rekordbox does to a file The Crate wrote: a cue deleted, added or moved on the USB is written back in
    rekordbox's own form, and the file must still read whole, in our reader and in pyrekordbox's (rekordbox's
    layout). The break itself is rekordbox's: its own exports break the same way (2 of 17 cued files on the Lexar,
    against 5 of the 1,161 The Crate wrote), so it is mended each run, not avoided by a different writer."""
    def check(self, data, want):
        self.assertTrue(cues.anlz_ok(data))
        self.assertEqual(parsed(data)[:5], ["PPTH", "PVBR", "PQTZ", "PWAV", "PWV2"])
        self.assertEqual(sorted(cues.anlz_cues(data)), want)

    def test_deleted_added_moved_on_the_usb_still_reads(self):
        dat, _ = made()
        self.check(rb_rewrite(dat, [(1, 1000), (3, 3000)]), ["hot:A", "hot:C", "mem:500"])  # B deleted
        self.check(rb_rewrite(dat, [(1, 1000), (2, 2000), (3, 3000), (4, 4000)]),
                   ["hot:A", "hot:B", "hot:C", "hot:D", "mem:500"])  # D added
        moved = rb_rewrite(dat, [(1, 1500), (2, 2000), (3, 3000)])
        self.check(moved, ["hot:A", "hot:B", "hot:C", "mem:500"])
        self.assertEqual(cues.anlz_cues(moved)["hot:A"]["ms"], 1500)
        self.check(rb_rewrite(dat, []), ["mem:500"])  # all hot cues deleted

    def test_our_next_write_over_rekordboxs_list_is_whole(self):
        dat, _ = made()
        theirs = rb_rewrite(dat, [(1, 1500), (3, 3000)])
        again = cues.anlz_apply(theirs, cues.anlz_cues(theirs), False)
        self.check(again, ["hot:A", "hot:C", "mem:500"])
        self.assertEqual(cues.anlz_cues(again), cues.anlz_cues(theirs))

    def test_the_lexars_broken_shape_is_seen_and_mended(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        usb, first = os.path.join(d, "LEXAR"), "/PIONEER/USBANLZ/P026/0000E146/ANLZ0000.DAT"
        os.makedirs(os.path.dirname(usb + first))
        dat, ext = made()
        bad = lexar_broken(dat)
        self.assertFalse(cues.anlz_ok(bad))
        for part, data in (("DAT", bad), ("EXT", ext)):
            with open(usb + first[:-3] + part, "wb") as f:
                f.write(data)
        self.assertEqual(cues.anlz_mend(usb, [first], os.path.join(d, "b")), (1, []))
        with open(usb + first, "rb") as f:
            self.check(f.read(), ["hot:A", "hot:B", "hot:C", "mem:500"])


def old_layout(data, ext):
    """data as The Crate wrote it before 2026-12-22 (rekordbox 7 then showed the song with no waveform and no cues):
    every hot cue in the .DAT's hot list too, the memory cues in each file's PCOB memory list, and that list with no
    last index (0xffffffff)."""
    have = cues.anlz_cues(data)
    hot = sorted((k, v) for k, v in have.items() if k.startswith("hot:"))
    mem = sorted(((k, v) for k, v in have.items() if not k.startswith("hot:")), key=lambda kv: kv[1]["ms"])
    made = {(b"PCOB", 1): cues.pcob(1, hot), (b"PCOB", 0): cues.pcob(0, mem)}
    out, last = b"", 0
    for name, i, end in cues.parts(data):
        if name == b"PCOB":
            kind = struct.unpack(">I", data[i + 12:i + 16])[0]
            new = made[(name, kind)]
            if kind == 0:
                new = new[:20] + b"\xff\xff\xff\xff" + new[24:]
            out += data[last:i] + new
            last = end
    out += data[last:]
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


class Mend(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb, self.backups = os.path.join(self.d, "LEXAR"), os.path.join(self.d, "dj-backups")
        self.first = "/PIONEER/USBANLZ/P001/00000001/ANLZ0000.DAT"
        os.makedirs(os.path.dirname(self.usb + self.first))
        self.dat, self.ext = made()
        self.put("DAT", broken(self.dat))
        self.put("EXT", self.ext)

    def put(self, part, data):
        with open(self.usb + self.first[:-3] + part, "wb") as f:
            f.write(data)

    def got(self, part):
        with open(self.usb + self.first[:-3] + part, "rb") as f:
            return f.read()

    def test_memory_cues_laid_out_the_old_way_are_laid_out_as_rekordbox_does(self):
        for part, data, ext in (("DAT", self.dat, False), ("EXT", self.ext, True)):
            self.put(part, old_layout(data, ext))
        for part, ext in (("DAT", False), ("EXT", True)):
            self.assertTrue(cues.anlz_old(self.got(part)))
            self.assertFalse(cues.anlz_ok(self.got(part)))
        was = {p: self.got(p) for p in ("DAT", "EXT")}
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        self.assertEqual(self.got("DAT"), self.dat)  # (rekordbox's layout, every other part byte for byte)
        self.assertEqual(self.got("EXT"), self.ext)
        self.assertEqual(cues.anlz_merged({p: self.got(p) for p in ("DAT", "EXT")}), cues.anlz_merged(was))
        self.assertFalse(cues.anlz_old(self.got("DAT")) or cues.anlz_old(self.got("EXT")))
        self.assertEqual(len(glob.glob(os.path.join(self.backups, "mend-anlz-LEXAR-*", "PIONEER", "USBANLZ", "P001",
                                                    "00000001", "ANLZ0000.EXT"))), 1)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (0, []))

    def test_rekordboxs_own_memory_list_is_never_rewritten(self):
        self.put("DAT", self.dat)  # (the memory list's last index its count less one, as rekordbox 7 writes it)
        self.assertFalse(cues.anlz_old(self.dat) or cues.anlz_old(self.ext))
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (0, []))
        self.assertFalse(os.path.exists(self.backups))

    def test_the_health_check_names_the_old_layout(self):
        import health
        self.put("DAT", old_layout(self.dat, False))
        self.assertIn("old way", health.anlz_check(self.usb + self.first))
        self.assertEqual(health.anlz_check(self.usb + self.first[:-3] + "EXT"), "")

    def eight(self):
        """The song with all eight hot cues and a memory cue, laid out the old way in both files."""
        full = dict(CUES, **{f"hot:{k}": {"ms": 4000 + 500 * i, "name": "", "color": 0} for i, k in enumerate("DEFGH")})
        dat, ext = cues.anlz_apply(self.dat, full, False, True), cues.anlz_apply(self.ext, full, True)
        dat, ext = old_layout(dat, False), old_layout(ext, True)  # (the old writer: every hot cue in both)
        assert set(cues.anlz_cues(dat)) == set(full)
        return full, dat, ext

    def test_a_song_whose_ext_cant_be_mended_keeps_every_hot_cue_in_its_dat(self):
        full, dat, ext = self.eight()
        self.put("DAT", dat)
        self.put("EXT", ext[:len(ext) // 2])  # (cut off: nothing whole to hold hot cues D to H)
        n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
        self.assertEqual(n, 0)
        self.assertIn(self.usb + self.first[:-3] + "EXT", failed)
        self.assertEqual(self.got("DAT"), dat)  # (left as it was: D to H still there)
        self.assertEqual(set(cues.anlz_cues(self.got("DAT"))), set(full))

    def test_an_ext_cut_off_inside_its_cue_lists_is_never_mended_and_loses_no_cue(self):
        full = dict(CUES, **{f"hot:{k}": {"ms": 4000 + 500 * i, "name": "", "color": 0} for i, k in enumerate("DEFGH")})
        dat, ext = cues.anlz_apply(self.dat, full, False), cues.anlz_apply(self.ext, full, True)  # (rekordbox 7's)
        want = {k: c["ms"] for k, c in cues.anlz_merged({".DAT": dat, ".EXT": ext}).items()}
        self.assertEqual(set(want), set(full))
        for at in cuts(ext):
            cut = ext[:at]
            self.assertTrue(cues.anlz_cut(cut))
            self.put("DAT", dat)
            self.put("EXT", cut)
            n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
            self.assertEqual((n, failed), (0, [self.usb + self.first[:-3] + "EXT"]), at)
            self.assertEqual((self.got("DAT"), self.got("EXT")), (dat, cut), at)  # (both left as they were)
            seen = {k: c["ms"] for k, c in {**cues.anlz_cues(dat), **cues.anlz_cues(cut)}.items()}
            got = cues.anlz_merged({".DAT": dat, ".EXT": cut})
            self.assertEqual({k: got[k]["ms"] for k in seen if k in got}, seen, at)  # (every cue either file holds)

    def test_rekordbox_73s_broken_file_is_not_cut_off(self):
        self.assertFalse(cues.anlz_cut(broken(self.dat)))
        self.assertFalse(cues.anlz_cut(self.dat) or cues.anlz_cut(self.ext))
        self.assertTrue(cues.anlz_cut(self.ext[:-1]) and cues.anlz_cut(b"") and cues.anlz_cut(b"PMAI"))
        wrong = self.ext[:8] + struct.pack(">I", len(self.ext) + 56) + self.ext[12:]  # (whole, its header alone wrong)
        self.assertFalse(cues.anlz_cut(wrong))
        self.assertFalse(cues.anlz_short(broken(self.dat)) or cues.anlz_short(self.dat) or cues.anlz_short(self.ext))
        self.assertTrue(cues.anlz_short(wrong) and cues.anlz_short(self.ext[:-1]) and cues.anlz_short(b"PMAI"))

    def test_an_ext_cut_off_inside_a_cue_lists_header_still_reads(self):
        for name, i, end in cues.parts(self.ext):
            if name in (b"PCOB", b"PCO2"):
                for at in range(i, i + struct.unpack(">I", self.ext[i + 4:i + 8])[0] + 1):
                    cut, kinds = self.ext[:at], set()
                    cues.anlz_cues(cut, kinds)
                    got = cues.anlz_merged({".DAT": self.dat, ".EXT": cut})  # (the .DAT's cues, the cut .EXT's added)
                    self.assertEqual({k: c["ms"] for k, c in got.items()},
                                     {k: c["ms"] for k, c in {**cues.anlz_cues(self.dat), **cues.anlz_cues(cut)}.items()})

    def test_a_file_cut_off_where_a_part_ends_is_never_mended(self):
        for part, data in (("DAT", self.dat), ("EXT", self.ext)):  # (it reads as whole but for its length: what came
            for name, at, end in cues.parts(data):                 # after the cut, a waveform, would be lost for good)
                cut = data[:at]
                self.assertTrue(cues.anlz_short(cut))
                self.put("DAT", self.dat)
                self.put("EXT", self.ext)
                self.put(part, cut)
                n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
                self.assertEqual((n, failed), (0, [self.usb + self.first[:-3] + part]), (part, at))
                self.assertEqual(self.got(part), cut, (part, at))
                self.assertEqual(self.got("EXT" if part == "DAT" else "DAT"), self.ext if part == "DAT" else self.dat)
                have = {"x.mp3": {"anlz": self.first}}
                self.assertEqual(cues.anlz_read(self.usb, have), {}, (part, at))  # (no cue written into it either)

    def test_one_it_cannot_mend_never_pushes_out_the_real_backups(self):
        """Only a file about to be written is copied first: a song it can't mend, run after run each minute, makes no
        backup, so the last 20 kept stay the real ones."""
        other = "/PIONEER/USBANLZ/P001/00000002/ANLZ0000.DAT"
        os.makedirs(os.path.dirname(self.usb + other))
        cut = self.dat[:next(i for n, i, e in cues.parts(self.dat) if n == b"PWV2")]
        for part, data in (("DAT", cut), ("EXT", self.ext)):
            with open(self.usb + other[:-3] + part, "wb") as f:
                f.write(data)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first, other], self.backups), (1, [self.usb + other]))
        first = os.listdir(self.backups)
        self.assertEqual(len(first), 1)
        saved = [os.path.relpath(os.path.join(d, f), os.path.join(self.backups, first[0]))
                 for d, _, files in os.walk(os.path.join(self.backups, first[0])) for f in files]
        self.assertEqual(saved, [self.first[1:]])  # (the one file written: not the song it couldn't mend)
        for minute in range(25):
            self.assertEqual(cues.anlz_mend(self.usb, [self.first, other], self.backups), (0, [self.usb + other]))
        self.assertEqual(os.listdir(self.backups), first)
        with open(os.path.join(self.backups, first[0]) + self.first, "rb") as f:
            self.assertEqual(f.read(), broken(self.dat))

    def test_a_dat_with_no_ext_keeps_every_hot_cue(self):
        full, dat, ext = self.eight()
        os.remove(self.usb + self.first[:-3] + "EXT")
        self.put("DAT", dat)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        got = self.got("DAT")
        self.assertTrue(cues.anlz_ok(got))
        self.assertFalse(cues.anlz_old(got))
        self.assertEqual(cues.anlz_cues(got), cues.anlz_cues(dat))
        self.assertEqual(cues.anlz_rest(got), cues.anlz_rest(dat))

    def test_a_cue_write_to_a_dat_with_no_ext_keeps_every_hot_cue(self):
        full, dat, ext = self.eight()
        os.remove(self.usb + self.first[:-3] + "EXT")
        self.put("DAT", self.dat)
        f = self.usb + self.first
        cues.anlz_write(self.usb, {"a": {"files": [f]}}, {"a": full}, self.backups)
        self.assertEqual(set(cues.anlz_cues(self.got("DAT"))), set(full))
        self.assertTrue(cues.anlz_ok(self.got("DAT")))

    def test_both_files_mended_together_counts_the_song_once(self):
        full, dat, ext = self.eight()
        self.put("DAT", dat)
        self.put("EXT", ext)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        self.assertEqual(cues.anlz_merged({p: self.got(p) for p in ("DAT", "EXT")}), cues.anlz_merged(
            {"a.DAT": dat, "a.EXT": ext}))
        self.assertEqual({k for k in cues.anlz_cues(self.got("DAT")) if k.startswith("hot:")},
                         {"hot:A", "hot:B", "hot:C"})  # (rekordbox 7's own layout: D to H in the .EXT)

    def test_a_file_that_isnt_analysis_at_all_is_said_broken(self):
        import health
        for junk in (b"", b"RIFF" + bytes(40)):
            self.put("DAT", junk)
            self.assertIn("broken inside", health.anlz_check(self.usb + self.first))

    def test_mended_with_the_cues_the_ext_holds(self):
        n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
        self.assertEqual((n, failed), (1, []))
        dat = self.got("DAT")
        self.assertTrue(cues.anlz_ok(dat))
        self.assertEqual(dat, self.dat)  # waveform, grid and the other parts byte for byte, all four cues back
        self.assertEqual(cues.anlz_cues(dat), cues.anlz_cues(self.ext))
        self.assertEqual(self.got("EXT"), self.ext)  # (a whole file is never written)
        saved = glob.glob(os.path.join(self.backups, "mend-anlz-LEXAR-*", "PIONEER", "USBANLZ", "P001", "00000001",
                                       "ANLZ0000.DAT"))
        self.assertEqual(len(saved), 1)
        with open(saved[0], "rb") as f:
            self.assertEqual(f.read(), broken(self.dat))
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (0, []))

    def test_remembered_whole_files_are_not_read_again(self):
        whole = {}
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups, whole), (1, []))
        self.assertEqual(sorted(whole), [self.usb + self.first[:-3] + p for p in ("DAT", "EXT")])
        with mock.patch.object(cues, "anlz_ok", side_effect=AssertionError("read again")):
            self.assertEqual(cues.anlz_broken(self.usb, [self.first], whole), {})
        self.put("DAT", broken(self.dat))  # (changed again: its size differs, so it's read)
        self.assertEqual(list(cues.anlz_broken(self.usb, [self.first], whole)), [self.first])

    def test_a_broken_ext_beside_a_whole_dat_keeps_its_own_cues(self):
        named = {"hot:A": {"ms": 1000, "name": "Intro", "color": 0}, "hot:B": {"ms": 2500, "name": "Drop", "color": 0}}
        dat, ext = made()
        dat, ext = cues.anlz_apply(dat, CUES, False), cues.anlz_apply(ext, named, True)  # (the DAT's cues older)
        self.put("DAT", dat)
        self.put("EXT", ext)
        whole = {}
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups, whole), (0, []))
        wrong = ext[:8] + struct.pack(">I", len(ext) + 56) + ext[12:]  # (its length in its header wrong)
        self.put("EXT", wrong)
        ext_file = self.usb + self.first[:-3] + "EXT"
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups, whole), (0, [ext_file]))  # (from_mac)
        self.assertEqual((self.got("DAT"), self.got("EXT")), (dat, wrong))
        got = cues.anlz_merged({".DAT": dat, ".EXT": wrong})  # (its cues count exactly: its newer B wins)
        self.assertEqual({k: got[k]["name"] for k in named}, {"hot:A": "Intro", "hot:B": "Drop"})
        self.assertEqual(got["hot:B"]["ms"], 2500)

    def test_a_dat_on_its_own_keeps_the_cue_left_past_its_list(self):
        os.remove(self.usb + self.first[:-3] + "EXT")  # (the Lexar's broken shape with no .EXT beside it)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        self.assertEqual(sorted(cues.anlz_cues(self.got("DAT"))), sorted(CUES))
        self.assertEqual(self.got("DAT"), self.dat)

    def test_a_broken_ext_keeps_the_name_of_the_cue_left_past_its_list(self):
        named = dict(CUES, **{"hot:C": {"ms": 3000, "name": "Drop", "color": "#ff0000"}})
        ext = cues.anlz_apply(made()[1], named, True)
        i, size = [(i, size) for name, i, size in cues.tags(ext)  # (its hot PCO2 one cue short, as on the Lexar)
                   if name == b"PCO2" and struct.unpack(">I", ext[i + 12:i + 16])[0] == 1][0]
        entries, j = [], i + 20
        while j < i + size:
            n = struct.unpack(">I", ext[j + 8:j + 12])[0]
            entries.append(n)
            j += n
        cut = ext[:i + 8] + struct.pack(">I", size - entries[-1]) + ext[i + 12:]
        cut = cut[:8] + struct.pack(">I", len(cut) - entries[-1]) + cut[12:]
        self.assertFalse(cues.anlz_ok(cut))
        self.put("EXT", cut)
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        got = cues.anlz_cues(self.got("EXT"))
        self.assertEqual((got["hot:C"]["name"], got["hot:C"]["color"]), ("Drop", "#ff0000"))
        self.assertTrue(cues.anlz_ok(self.got("EXT")))

    def test_the_ext_wins_exactly_a_cue_it_no_longer_holds_stays_gone(self):
        moved = {k: v for k, v in CUES.items() if k not in ("mem:500", "hot:B")}
        moved["mem:600"] = {"ms": 600, "name": "", "color": 0}  # (a memory cue moved, a hot cue deleted on the USB)
        self.put("EXT", cues.anlz_apply(self.ext, moved, True))
        self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (1, []))
        self.assertEqual(sorted(cues.anlz_cues(self.got("DAT"))), ["hot:A", "hot:C", "mem:600"])
        have = {"x.mp3": {"anlz": self.first}}
        self.assertEqual(sorted(cues.anlz_read(self.usb, have)["x.mp3"]["cues"]), ["hot:A", "hot:C", "mem:600"])

    def test_a_list_running_over_the_next_part_never_loses_it(self):
        ext, parts = self.ext, cues.tags(self.ext)
        k = [n for n, (name, _, _) in enumerate(parts) if name == b"PCO2"][-1]
        (_, i, size), (after, j, more) = parts[k], parts[k + 1]
        self.assertEqual(after, b"PWV5")
        tail = ext[j:j + more]  # (the last cue list's size runs on over the colour waveform after it)
        ext = ext[:i + 8] + struct.pack(">I", size + more) + ext[i + 12:]
        self.assertFalse(cues.anlz_ok(ext))
        self.put("EXT", ext)
        n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
        got = self.got("EXT")
        self.assertTrue(tail in got)  # the colour waveform is there, byte for byte, mended or not
        if not failed:
            self.assertTrue(cues.anlz_ok(got))
            self.assertEqual(cues.anlz_rest(got), cues.anlz_rest(ext))

    def test_a_write_that_fails_is_said_and_leaves_nothing_behind(self):
        with mock.patch.object(cues.os, "replace", side_effect=OSError("read-only")):
            n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
        self.assertEqual((n, failed), (0, [self.usb + self.first]))
        self.assertEqual(self.got("DAT"), broken(self.dat))
        self.assertEqual(glob.glob(os.path.join(self.usb, "**", "*.crate-tmp"), recursive=True), [])
        with mock.patch.object(cues, "anlz_backup", side_effect=OSError("disk full")):
            self.assertEqual(cues.anlz_mend(self.usb, [self.first], self.backups), (0, [self.usb + self.first]))
        self.assertEqual(self.got("DAT"), broken(self.dat))

    def test_a_cut_off_file_counts_as_broken(self):
        for n in (13, 40, len(self.ext) - 3):
            cut = self.ext[:n]
            self.assertFalse(cues.anlz_ok(cut[:8] + struct.pack(">I", len(cut)) + cut[12:]))

    def test_a_file_it_cannot_mend_is_said_and_left(self):
        self.put("DAT", b"PMAI" + b"\0" * 8)
        n, failed = cues.anlz_mend(self.usb, [self.first], self.backups)
        self.assertEqual((n, failed), (0, [self.usb + self.first]))
        self.assertEqual(self.got("DAT"), b"PMAI" + b"\0" * 8)

    def test_a_copy_from_the_mac_never_carries_the_broken_lists(self):
        moved = rekordbox_usb.regrid(made()[0], tempo.fold(G, 2))
        out = rekordbox_usb.usb_cues(cues.anlz_apply(moved, {}, False), "DAT", self.usb + self.first)
        self.assertTrue(cues.anlz_ok(out))
        self.assertEqual(sorted(cues.anlz_cues(out)), sorted(CUES))  # (the EXT's cues, all four)
        self.assertEqual(rekordbox_usb.bare(out), rekordbox_usb.bare(moved))


class Run(unittest.TestCase):
    """Every run of the USB's rekordbox library mends The Crate's songs, only while rekordbox is closed."""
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
        for part, data in zip(("DAT", "EXT"), made()):
            with open(self.mac[:-3] + part, "wb") as f:
                f.write(data)
        self.job = {"usb": self.usb, "src": self.src, "dir": self.d, "backups": os.path.join(self.d, "dj-backups"),
                    "songs": [{"rel": self.rel, "bpm": 120}], "lists": []}

    def run_once(self, is_open=lambda: False):
        known = {self.rel: dict(rekordbox_usb.BLANK, db=7, id=11, link=1, anlz=self.mac, bpm=tempo.grid(self.mac))}
        with mock.patch.object(rekordbox_usb, "mac", lambda job, master=None: {k: dict(v) for k, v in known.items()}):
            return rekordbox_usb.one(self.job, is_open=is_open)

    def settle(self, dat):
        """As if every analysis file of this song was written two minutes ago."""
        for f in glob.glob(dat[:-3] + "*"):
            old = os.stat(f).st_mtime - 120
            os.utime(f, (old, old))

    def usb_dat(self):
        from sqlalchemy import text
        lib = rekordbox_usb.opened(os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db"))
        try:
            a = lib.session.execute(text("SELECT analysisDataFilePath FROM content")).scalar()
        finally:
            lib.close()
        return self.usb + a

    def test_every_run_mends_and_while_rekordbox_is_open_only_settled_files(self):
        self.run_once()
        dat = self.usb_dat()
        with open(dat, "rb") as f:
            good = f.read()
        self.assertTrue(cues.anlz_ok(good))
        self.assertEqual(self.run_once(), "")  # (nothing to do: nothing said)
        with open(dat, "wb") as f:
            f.write(broken(good))
        self.assertEqual(self.run_once(is_open=lambda: True), "")
        with open(dat, "rb") as f:
            self.assertEqual(f.read(), broken(good))  # rekordbox open and the file just written: it may still be
        self.settle(dat)  # writing it, so it's left for the next run
        said = self.run_once(is_open=lambda: True)  # a minute later, rekordbox still open: mended
        self.assertIn("1 song’s analysis mended", said)
        with open(dat, "rb") as f:
            self.assertEqual(f.read(), good)
        self.assertEqual(self.run_once(), "")
        with open(dat, "wb") as f:
            f.write(broken(good))
        self.assertIn("1 song’s analysis mended", self.run_once())  # rekordbox closed: at once

    def test_the_minute_watch_mends_and_only_reads_the_library(self):
        self.run_once()
        dat, db = self.usb_dat(), os.path.join(self.usb, "PIONEER", "rekordbox", "exportLibrary.db")
        with open(dat, "rb") as f:
            good = f.read()
        with open(dat, "wb") as f:
            f.write(broken(good))
        self.settle(dat)
        before = os.stat(db).st_mtime_ns, os.path.getsize(db)
        self.assertIn("1 song’s analysis mended", rekordbox_usb.mend_now(dict(self.job), is_open=lambda: True))
        with open(dat, "rb") as f:
            self.assertEqual(f.read(), good)
        self.assertEqual((os.stat(db).st_mtime_ns, os.path.getsize(db)), before)
        self.assertEqual(rekordbox_usb.mend_now(dict(self.job), is_open=lambda: True), "")

    def test_a_file_rekordbox_changes_while_it_is_read_is_left_for_next_time(self):
        self.run_once()
        dat = self.usb_dat()
        with open(dat, "rb") as f:
            good = f.read()
        with open(dat, "wb") as f:
            f.write(broken(good))
        self.settle(dat)
        real, theirs = cues.anlz_apply, broken(good) + b"\0"

        def apply(*a, **k):  # (rekordbox writes its own between our read and our write)
            with open(dat, "wb") as f:
                f.write(theirs)
            return real(*a, **k)
        job = dict(self.job)
        with mock.patch.object(cues, "anlz_apply", apply):
            self.assertEqual(rekordbox_usb.mend_now(job, is_open=lambda: True), "")
        with open(dat, "rb") as f:
            self.assertEqual(f.read(), theirs)  # theirs stays
        self.assertEqual(len(job["later"]), 1)

    def test_rekordbox_open_says_how_many_songs_wait(self):
        import waiting
        self.assertEqual(self.run_once(is_open=lambda: True), rekordbox_usb.OPEN)  # (a USB with no library yet)
        self.assertEqual(waiting.load(self.d)["parts"]["usb"], 1)
        self.run_once()
        self.assertEqual(waiting.load(self.d)["parts"]["usb"], 0)
        self.job["songs"].append({"rel": "House/b.mp3", "bpm": 120})
        with open(os.path.join(place.folder(self.usb), "House/b.mp3"), "wb") as f:
            f.write(b"\1" * 1000)
        self.assertTrue(self.run_once(is_open=lambda: True).startswith(rekordbox_usb.OPEN))
        self.assertEqual(waiting.load(self.d)["parts"]["usb"], 1)  # (the new song only; the first is all there)


class Outside(unittest.TestCase):
    """A song outside The Crate's folder (rekordbox's own export) whose analysis rekordbox left broken is mended the
    same way, its cues kept; one that can't be is copied from the same song in rekordbox on this Mac once it's
    closed, the USB's cues put on it. Nothing whole there is ever touched, and nothing tells him to do a step."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb = os.path.join(self.d, "LEXAR")
        self.first = "/PIONEER/USBANLZ/P02C/0002E0E8/ANLZ0000.DAT"
        self.path = "/Contents/UnknownArtist/UnknownAlbum/b.mp3"
        os.makedirs(os.path.dirname(self.usb + self.first))
        os.makedirs(os.path.dirname(self.usb + self.path))
        with open(self.usb + self.path, "wb") as f:
            f.write(b"\0" * 1000)
        self.dat, self.ext = made()
        self.put("DAT", broken(self.dat))
        self.put("EXT", self.ext)
        self.job = {"usb": self.usb, "dir": self.d, "backups": os.path.join(self.d, "dj-backups")}

    def put(self, part, data):
        with open(self.usb + self.first[:-3] + part, "wb") as f:
            f.write(data)

    def got(self, part):
        with open(self.usb + self.first[:-3] + part, "rb") as f:
            return f.read()

    def mend(self, is_open=lambda: False):
        run = lambda sql, **p: [(self.path, self.first)]
        return rekordbox_usb.mend(dict(self.job), run, {}, is_open)

    def test_mended_cues_kept_backed_up(self):
        said = self.mend()
        self.assertIn("1 song’s analysis outside The Crate's folder mended", said)
        self.assertNotIn("again in rekordbox", said)
        self.assertEqual(self.got("DAT"), self.dat)
        self.assertEqual(self.got("EXT"), self.ext)
        self.assertEqual(sorted(cues.anlz_cues(self.got("DAT"))), sorted(cues.anlz_cues(self.dat)))
        self.assertTrue(glob.glob(os.path.join(self.job["backups"], "mend-anlz-*", "PIONEER", "USBANLZ", "*", "*",
                                               "ANLZ0000.DAT")))
        self.assertEqual(self.mend(), "")  # (whole now: nothing more)

    def test_a_whole_song_outside_is_never_touched(self):
        self.put("DAT", self.dat)
        before = os.stat(self.usb + self.first).st_mtime_ns
        self.assertEqual(self.mend(), "")
        self.assertEqual(os.stat(self.usb + self.first).st_mtime_ns, before)
        self.assertFalse(os.path.exists(self.job["backups"]))

    def mac(self):
        """rekordbox on this Mac with the same song (same name and size) and its whole analysis."""
        share = os.path.join(self.d, "rb", "share")
        a = "/PIONEER/USBANLZ/abc/def/ANLZ0000.DAT"
        os.makedirs(os.path.dirname(share + a))
        mac_dat = made("/m/b.mp3")[0]
        for part, data in (("DAT", mac_dat), ("EXT", self.ext)):
            with open(share + a[:-3] + part, "wb") as f:
                f.write(data)
        song = os.path.join(self.d, "music", "b.mp3")
        os.makedirs(os.path.dirname(song))
        with open(song, "wb") as f:
            f.write(b"\0" * 1000)
        db = mock.MagicMock()
        db.session.execute.return_value = [(song, a)]
        db.engine.url.database = os.path.join(self.d, "rb", "master.db")
        return db, mac_dat

    def test_one_that_cannot_be_mended_comes_from_the_mac_once_rekordbox_is_closed(self):
        self.put("DAT", b"PMAI" + b"\0" * 8)
        db, mac_dat = self.mac()
        for part in ("DAT", "EXT"):  # (settled: rekordbox isn't writing it)
            old = os.stat(self.usb + self.first[:-3] + part).st_mtime - 120
            os.utime(self.usb + self.first[:-3] + part, (old, old))
        with mock.patch.object(cues, "mac_open", lambda mac_db: db):
            said = self.mend(is_open=lambda: True)  # (open: the Mac's library waits)
            self.assertIn("put right from rekordbox on this Mac once it's closed", said)
            self.assertEqual(self.got("DAT"), b"PMAI" + b"\0" * 8)
            said = self.mend()
        self.assertIn("1 song’s analysis outside The Crate's folder mended", said)
        got = self.got("DAT")
        self.assertTrue(cues.anlz_ok(got))
        self.assertEqual(sorted(cues.anlz_cues(got)), sorted(cues.anlz_cues(self.ext)))  # (the USB's cues kept)
        self.assertEqual(self.got("EXT"), self.ext)  # (whole: untouched)
        self.assertTrue(glob.glob(os.path.join(self.job["backups"], "mac-anlz-*")))

    def test_not_on_the_mac_is_said_without_a_step_for_him(self):
        self.put("DAT", b"PMAI" + b"\0" * 8)
        db, _ = self.mac()
        db.session.execute.return_value = []
        with mock.patch.object(cues, "mac_open", lambda mac_db: db):
            said = self.mend()
        self.assertIn("the deck analyses that song itself", said)
        self.assertNotIn("again in rekordbox", said)
        self.assertEqual(self.got("DAT"), b"PMAI" + b"\0" * 8)



def flat(path="/x/a.mp3"):
    """Whole analysis files with nothing drawn: rekordbox shows such a song with no waveform."""
    dat, ext = anlz.files(G, np.zeros((3000, 5), np.float32), path)
    return cues.anlz_apply(dat, CUES, False), cues.anlz_apply(ext, CUES, True)


def two_ex(path="/m/b.mp3"):
    return anlz.whole([anlz.ppth(path), anlz.section(b"PWV7", struct.pack(">III", 3, 100, 0), bytes(range(1, 101)) * 3)])


class FromMac(unittest.TestCase):
    """Any song on the USB whose analysis is missing, blank or broken, where rekordbox on this Mac has a good analysis
    of the same file (same name and size), gets the Mac's: .DAT, .EXT and .2EX, its place set to the USB's song, the
    cues set on the USB kept, backed up first; only once rekordbox is closed. A good analysis is never touched."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.usb = os.path.join(self.d, "LEXAR")
        self.first = "/PIONEER/USBANLZ/P031/00023209/ANLZ0000.DAT"
        self.path = "/SoundCloud Sync/EDM/b.mp3"
        os.makedirs(os.path.dirname(self.usb + self.path))
        with open(self.usb + self.path, "wb") as f:
            f.write(b"\0" * 1000)
        self.job = {"usb": self.usb, "dir": self.d, "backups": os.path.join(self.d, "dj-backups")}
        share = os.path.join(self.d, "rb", "share")
        a = "/PIONEER/USBANLZ/761/474ff/ANLZ0000.DAT"
        self.mac_at = share + a
        os.makedirs(os.path.dirname(share + a))
        self.mac_dat, self.mac_ext = anlz.files(G, np.tile(np.linspace(0.1, 1, 3000, dtype=np.float32)[:, None],
                                                           (1, 5)), "/m/b.mp3")  # (the Mac's: no cues)
        self.mac_2ex = two_ex()
        for part, data in (("DAT", self.mac_dat), ("EXT", self.mac_ext), ("2EX", self.mac_2ex)):
            with open(share + a[:-3] + part, "wb") as f:
                f.write(data)
        song = os.path.join(self.d, "music", "b.mp3")
        os.makedirs(os.path.dirname(song))
        with open(song, "wb") as f:
            f.write(b"\0" * 1000)
        self.db = mock.MagicMock()
        self.db.session.execute.return_value = [(song, a)]
        self.db.engine.url.database = os.path.join(self.d, "rb", "master.db")

    def put(self, part, data):
        os.makedirs(os.path.dirname(self.usb + self.first), exist_ok=True)
        with open(self.usb + self.first[:-3] + part, "wb") as f:
            f.write(data)

    def got(self, part):
        with open(self.usb + self.first[:-3] + part, "rb") as f:
            return f.read()

    def mend(self, is_open=lambda: False):
        run = lambda sql, **p: [(self.path, self.first)]
        with mock.patch.object(cues, "mac_open", lambda mac_db: self.db):
            return rekordbox_usb.mend(dict(self.job), run, {}, is_open)

    def test_blank_analysis_gets_the_macs_with_the_usbs_cues(self):
        dat, ext = flat(self.path)
        self.put("DAT", dat)
        self.put("EXT", ext)
        self.assertTrue(cues.anlz_ok(dat) and cues.anlz_blank(dat, "DAT") and cues.anlz_blank(ext, "EXT"))
        said = self.mend()
        self.assertIn("1 song’s missing or blank analysis put in from rekordbox on this Mac", said)
        for part, mine in (("DAT", self.mac_dat), ("EXT", self.mac_ext)):
            got = self.got(part)
            self.assertTrue(cues.anlz_ok(got) and not cues.anlz_blank(got, part))
            self.assertEqual(cues.anlz_rest(got), cues.anlz_rest(rekordbox_usb.repath(mine, self.path)))
            self.assertEqual(sorted(cues.anlz_cues(got)), sorted(cues.anlz_cues(dat)))  # (the USB's cues win)
            self.assertEqual(AnlzFile.parse(cues.uncued(got)).get("path"), self.path)
        self.assertEqual(self.got("2EX"), rekordbox_usb.repath(self.mac_2ex, self.path))  # (was missing)
        self.assertTrue(glob.glob(os.path.join(self.job["backups"], "mac-anlz-*", "PIONEER", "USBANLZ", "*", "*",
                                               "ANLZ0000.DAT")))
        self.assertEqual(self.mend(), "")  # (good now: nothing more)

    def test_missing_analysis_is_put_in(self):
        said = self.mend()
        self.assertIn("1 song’s missing or blank analysis", said)
        self.assertEqual(self.got("DAT"), rekordbox_usb.repath(self.mac_dat, self.path))
        self.assertEqual(self.got("EXT"), rekordbox_usb.repath(self.mac_ext, self.path))

    def test_a_good_analysis_is_never_touched(self):
        dat, ext = made(self.path)
        for part, data in (("DAT", dat), ("EXT", ext), ("2EX", two_ex(self.path))):
            self.put(part, data)
        before = [os.stat(self.usb + self.first[:-3] + p).st_mtime_ns for p in ("DAT", "EXT", "2EX")]
        self.assertEqual(self.mend(), "")
        self.assertEqual([os.stat(self.usb + self.first[:-3] + p).st_mtime_ns for p in ("DAT", "EXT", "2EX")], before)
        self.assertFalse(os.path.exists(self.job["backups"]))

    def test_waits_while_rekordbox_is_open(self):
        dat, ext = flat(self.path)
        self.put("DAT", dat)
        self.put("EXT", ext)
        self.assertEqual(self.mend(is_open=lambda: True), "")
        self.assertEqual(self.got("DAT"), dat)

    def test_a_blank_mac_analysis_is_not_copied(self):
        dat, ext = flat(self.path)
        self.put("DAT", dat)
        self.put("EXT", ext)
        share = os.path.dirname(self.db.engine.url.database) + "/share"
        with open(share + self.db.session.execute.return_value[0][1], "wb") as f:
            f.write(flat("/m/b.mp3")[0])
        self.assertNotIn("put in from rekordbox", self.mend())
        self.assertEqual(self.got("DAT"), dat)

    def test_only_the_ext_taken_leaves_no_second_grid_beside_his_dat(self):
        # (the Mac's .EXT carries rekordbox's second grid, PQT2; the USB's .DAT, maybe with a grid he moved, stays)
        share = os.path.dirname(self.db.engine.url.database) + "/share"
        e = self.mac_ext + b"PQT2" + struct.pack(">II", 56, 56) + b"\0" * 44
        e = e[:8] + struct.pack(">I", len(e)) + e[12:]
        with open(share + self.db.session.execute.return_value[0][1][:-3] + "EXT", "wb") as f:
            f.write(e)
        dat, _ = made(self.path)
        self.put("DAT", dat)
        self.put("2EX", two_ex(self.path))
        self.assertIn("put in from rekordbox", self.mend())
        self.assertEqual(self.got("DAT"), dat)
        self.assertEqual(rekordbox_usb.part(self.got("EXT"), b"PQT2"), b"")
        self.assertTrue(cues.anlz_ok(self.got("EXT")))

    def test_a_write_that_fails_halfway_puts_the_songs_files_back(self):
        dat, ext = flat(self.path)
        self.put("DAT", dat)
        self.put("EXT", ext)
        real, n = os.replace, []
        def replace(a, b):
            n.append(b)
            if len(n) == 2:
                raise OSError("USB full")
            return real(a, b)
        with mock.patch("os.replace", replace):
            self.assertNotIn("put in from rekordbox", self.mend())
        self.assertEqual((self.got("DAT"), self.got("EXT")), (dat, ext))  # (all three or none)
        self.assertFalse(os.path.exists(self.usb + self.first[:-3] + "2EX"))
        self.assertEqual(glob.glob(os.path.dirname(self.usb + self.first) + "/*.crate-tmp"), [])

    def test_another_size_is_not_the_same_song(self):
        with open(self.usb + self.path, "ab") as f:
            f.write(b"x")
        self.assertEqual(self.mend(), "")
        self.assertFalse(os.path.exists(self.usb + self.first))

    def all_eight(self):
        """The USB's song with all eight hot cues and a memory cue, laid out as rekordbox 7 does: hot A to C in the
        .DAT, every hot cue in the .EXT."""
        full = dict(CUES, **{f"hot:{k}": {"ms": 4000 + 500 * i, "name": "", "color": 0} for i, k in enumerate("DEFGH")})
        dat, ext = made(self.path)
        dat, ext = cues.anlz_apply(dat, full, False), cues.anlz_apply(ext, full, True)
        assert set(cues.anlz_merged({".DAT": dat, ".EXT": ext})) == set(full)
        return full, dat, ext

    def test_a_broken_ext_put_right_from_the_mac_keeps_every_hot_cue(self):
        full, dat, ext = self.all_eight()
        cut = ext[:len(ext) - 500]  # (its waveform's end cut off: its cue lists, near its start, still read)
        self.assertFalse(cues.anlz_whole(cut))
        self.assertEqual(set(cues.anlz_cues(cut)), set(full))
        self.put("DAT", dat)
        self.put("EXT", cut)
        self.mend()
        got = {".DAT": self.got("DAT"), ".EXT": self.got("EXT")}
        self.assertTrue(all(cues.anlz_ok(d) for d in got.values()))
        self.assertEqual(cues.anlz_merged(got), cues.anlz_merged({".DAT": dat, ".EXT": ext}))  # (D to H kept)

    def test_an_ext_cut_off_inside_its_cue_lists_put_right_from_the_mac_keeps_every_cue(self):
        full, dat, ext = self.all_eight()
        full = {**full, "mem:500": {"ms": 500}, "mem:6000": {"ms": 6000}}
        dat, ext = cues.anlz_apply(dat, full, False), cues.anlz_apply(ext, full, True)
        want = {k: c["ms"] for k, c in cues.anlz_merged({".DAT": dat, ".EXT": ext}).items()}
        self.assertEqual(set(want), set(full))
        for at in cuts(ext):
            seen = {k: c["ms"] for k, c in {**cues.anlz_cues(dat), **cues.anlz_cues(ext[:at])}.items()}
            self.put("DAT", dat)
            self.put("EXT", ext[:at])
            self.mend()
            got = {".DAT": self.got("DAT"), ".EXT": self.got("EXT")}
            self.assertTrue(all(cues.anlz_ok(d) for d in got.values()), at)
            got = cues.anlz_merged(got)
            self.assertEqual({k: got[k]["ms"] for k in seen if k in got}, seen, at)  # (A to C and memory kept)

    def test_an_ext_cut_off_inside_its_cue_lists_keeps_a_cue_moved_on_the_usb(self):
        full, dat, ext = self.all_eight()
        moved = dict(full, **{k: dict(full[k], ms=full[k]["ms"] + 777) for k in ("hot:B", "hot:E")})
        ext = cues.anlz_apply(ext, moved, True)  # (B and E moved on the USB: its .EXT newer than its .DAT)
        for at in cuts(ext):
            seen = {k: c["ms"] for k, c in {**cues.anlz_cues(dat), **cues.anlz_cues(ext[:at])}.items()}
            self.put("DAT", dat)
            self.put("EXT", ext[:at])
            self.mend()
            got = {".DAT": self.got("DAT"), ".EXT": self.got("EXT")}
            self.assertTrue(all(cues.anlz_ok(d) for d in got.values()), at)
            got = cues.anlz_merged(got)
            self.assertEqual({k: got[k]["ms"] for k in seen if k in got}, seen, at)
            self.assertEqual(set(seen) - set(got), set(), at)

    def test_a_file_cut_off_where_a_part_ends_gets_every_part_from_the_mac_and_keeps_the_usbs_cues(self):
        full, dat, ext = self.all_eight()
        moved = dict(full, **{k: dict(full[k], ms=full[k]["ms"] + 777) for k in ("hot:B", "hot:E")})
        ext = cues.anlz_apply(ext, moved, True)  # (B and E moved on the USB: its .EXT newer than its .DAT)
        want = {k: c["ms"] for k, c in moved.items()}
        last = max(end for name, i, end in cues.parts(ext) if name in (b"PCOB", b"PCO2"))
        mac = {"DAT": self.mac_dat, "EXT": self.mac_ext}
        rest = lambda d: [n for n, i, e in cues.parts(d) if n not in (b"PCOB", b"PCO2", b"PCPT", b"PCP2")]
        at = [("DAT", i) for name, i, end in cues.parts(dat)] + \
             [("EXT", i) for name, i, end in cues.parts(ext) if i >= last]  # (its cue lists whole: past them)
        self.assertEqual(len([x for x in at if x[0] == "EXT"]), 2)
        for part, i in at:
            self.put("DAT", dat)
            self.put("EXT", ext)
            self.put(part, (dat if part == "DAT" else ext)[:i])
            self.mend()
            got = {x: self.got(x) for x in ("DAT", "EXT")}
            self.assertTrue(all(cues.anlz_ok(d) for d in got.values()), (part, i))
            self.assertEqual({x: rest(d) for x, d in got.items()}, {x: rest(d) for x, d in mac.items()}, (part, i))
            got = cues.anlz_merged({"." + x: d for x, d in got.items()})
            self.assertEqual({k: c["ms"] for k, c in got.items()}, want, (part, i))

    def test_a_whole_ext_whose_header_alone_is_wrong_gets_the_macs_with_its_own_newer_cues(self):
        named = {"hot:A": {"ms": 1000, "name": "Intro", "color": 0}, "hot:B": {"ms": 2500, "name": "Drop", "color": 0}}
        dat, ext = made(self.path)
        dat, ext = cues.anlz_apply(dat, CUES, False), cues.anlz_apply(ext, named, True)  # (the DAT's cues older)
        self.put("DAT", dat)
        self.put("EXT", ext[:8] + struct.pack(">I", len(ext) + 56) + ext[12:])
        want = {"hot:A": {"ms": 1000, "name": "Intro"}, "hot:B": {"ms": 2500, "name": "Drop"}}  # (the EXT's, whole)
        self.assertEqual(cues.anlz_merged({".DAT": self.got("DAT"), ".EXT": self.got("EXT")}), want)
        self.mend()
        got = {".DAT": self.got("DAT"), ".EXT": self.got("EXT")}
        self.assertTrue(all(cues.anlz_ok(d) for d in got.values()))
        self.assertEqual(cues.anlz_merged(got), want)

    def test_one_of_the_crates_own_songs_cut_off_is_said_as_it_stands(self):
        """One of The Crate's own songs with a file cut off where a part ends: while rekordbox is open it waits for
        the Mac's (never a PROBLEM, every minute); once it's closed the Mac's is put in, said once; with the song
        not on the Mac, a PROBLEM."""
        full, dat, ext = self.all_eight()
        cut = dat[:next(i for n, i, e in cues.parts(dat) if n == b"PWV2")]
        run = lambda sql, **p: [(self.path, self.first)]
        own = {self.path: {"anlz": self.first}}
        rows = self.db.session.execute.return_value

        def mend(is_open):
            with mock.patch.object(cues, "mac_open", lambda mac_db: self.db):
                return rekordbox_usb.mend(dict(self.job), run, own, is_open)
        wait = "1 analysis file on the USB broken: put right from rekordbox on this Mac once it's closed"
        put = "1 song’s missing or blank analysis put in from rekordbox on this Mac (waveform and cues show)"
        gone = (f"PROBLEM: 1 analysis file on the USB broken and not mended ({self.first[1:]}): the deck analyses "
                f"that song itself")
        for on_mac, is_open, said, then in ((True, True, wait, wait), (True, False, put, ""),
                                            (False, False, gone, gone)):
            self.put("DAT", cut)
            self.put("EXT", ext)
            for part in ("DAT", "EXT"):  # (settled: rekordbox isn't writing it)
                old = os.stat(self.usb + self.first[:-3] + part).st_mtime - 120
                os.utime(self.usb + self.first[:-3] + part, (old, old))
            self.db.session.execute.return_value = rows if on_mac else []
            self.assertEqual(mend(lambda: is_open), said, (on_mac, is_open))
            self.assertEqual(self.got("DAT") == cut, said != put, (on_mac, is_open))
            self.assertEqual(mend(lambda: is_open), then, (on_mac, is_open))  # (the next minute's run)
        self.assertTrue(cues.anlz_ok(self.got("EXT")))

    def test_a_file_cut_off_where_a_part_ends_not_on_the_mac_is_left_as_it_is(self):
        full, dat, ext = self.all_eight()
        last = max(end for name, i, end in cues.parts(ext) if name in (b"PCOB", b"PCO2"))
        self.db.session.execute.return_value = []  # (rekordbox on this Mac doesn't have the song)
        for part, cut in (("DAT", dat[:next(i for n, i, e in cues.parts(dat) if n == b"PWV2")]), ("EXT", ext[:last])):
            self.put("DAT", dat)
            self.put("EXT", ext)
            self.put(part, cut)
            self.mend()
            self.assertEqual(self.got(part), cut, part)
            self.assertEqual(self.got("EXT" if part == "DAT" else "DAT"), ext if part == "DAT" else dat, part)

    def test_hot_cues_past_where_the_usbs_ext_was_cut_off_stay_from_the_mac(self):
        full, dat, ext = self.all_eight()
        for part, data in (("DAT", dat), ("EXT", ext)):  # (rekordbox on this Mac has the song's cues too)
            with open(self.mac_at[:-3] + part, "wb") as f:
                f.write(rekordbox_usb.repath(data, "/m/b.mp3"))
        start = next(i for name, i, end in cues.parts(ext) if name == b"PCOB")
        mine = dict(CUES, **{"hot:C": {"ms": 3300, "name": "", "color": 0}})  # (C moved on the USB: the USB's wins)
        dat = cues.anlz_apply(dat, mine, False)
        self.put("DAT", dat)
        self.put("EXT", ext[:start + 16])  # (cut inside its first cue list: D to H unreadable on the USB)
        self.assertTrue(cues.anlz_cut(self.got("EXT")))
        self.mend()
        got = cues.anlz_merged({".DAT": self.got("DAT"), ".EXT": self.got("EXT")})
        self.assertEqual({k: c["ms"] for k, c in got.items()},
                         {k: c["ms"] for k, c in dict(full, **mine).items()})

    def test_a_song_with_no_ext_copied_from_a_mac_with_none_keeps_every_hot_cue(self):
        full = dict(CUES, **{f"hot:{k}": {"ms": 4000 + 500 * i, "name": "", "color": 0} for i, k in enumerate("DEFGH")})
        dat = old_layout(cues.anlz_apply(made(self.path)[0], full, False, True), False)  # (the old writer's .DAT)
        self.put("DAT", dat)
        mac = rekordbox_usb.repath(self.mac_dat, self.path)
        out = rekordbox_usb.usb_cues(mac, "DAT", self.usb + self.first, True)
        self.assertTrue(cues.anlz_ok(out))
        self.assertEqual(set(cues.anlz_cues(out)), set(full))  # (no .EXT to hold D to H: all stay in the .DAT)


if __name__ == "__main__":
    unittest.main()
