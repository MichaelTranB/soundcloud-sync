#!/usr/bin/env python3
"""Fix on my USB: the songs that are broken on a USB, found here and put right by one press.

  look    every song in the USB's rekordbox library, one plain reason each: a file of its analysis gone, cut or not
          fitting the song (.DAT its beat grid and overview, .EXT its detail waveform, .2EX the three-band one), a cue
          list of an impossible length, or the song file itself gone, empty or cut short. Only what changed since the
          last look is read, and never a whole song: cheap while rekordbox is open;
  fix     only the broken part is made again, the rest stays byte for byte. Cues and beat grid come from the USB's own
          newest whole file (the .EXT, the USB's library, this very file's last backup), never from an older copy on
          the Mac unless that one is proven to be the same grid. Waveforms: the three-band one is worked out from the
          .EXT beside it, any other is drawn from the song's own sound. rekordbox is never asked to analyse a song
          again: that would replace the grid. A broken song file is copied again from the Mac to the same path, so it
          stays in every playlist. Backed up, written beside its place, swapped in, read back;
  undo    the last fix taken back, each file only while it is still the one that was put there.

Only on a USB The Crate may write (usbroles), never while a DJ app is open: a press waits for that, for the USB and
for room (QUEUE), and tick() does it as soon as it can.

usb-broken.json: {"sticks": {id: {"name", "at", "songs": {path on the USB: {"title", "artist", "rel", "why", "kind",
"cant"}}, "undo": {"folder", "n"}, "room"}}}; usb-fix-queue.json: {id: "all" | [paths]}.
In the analyser's Python:  usbfix.py look|fix|undo DIR SRC USB   (the paths, or the undo folder, as JSON on stdin;
"fix" prints {"done", "of"} lines on the way and what came of it last)"""
import glob, hashlib, json, os, shutil, struct, subprocess, sys, tempfile, threading, time, unicodedata

FILE, QUEUE, SEEN = "usb-broken.json", "usb-fix-queue.json", "usb-broken-seen.json"
PARTS = ("DAT", "EXT", "2EX")
SETTLED = 60  # seconds: a file written this recently may be half of what is being written there
EVERY = 600  # seconds between two looks at a stick
APART = 3  # seconds a waveform may be longer or shorter than its song
COLS = 30  # columns (150 a second) two waveforms of one song may differ
NEAR = 20  # ms: a cue this close to a beat is on it
SPARE = 16 << 20  # bytes left free on the USB
KINDS = {"wave": "a broken waveform", "cues": "a damaged cue list", "grid": "a damaged beat grid"}
NEEDS = {"DAT": (b"PQTZ", b"PWAV"), "EXT": (b"PWV3",), "2EX": (b"PWV7", b"PWV6")}
CUES = (b"PCOB", b"PCO2", b"PCPT", b"PCP2")


class Stop(Exception):
    """The run can't go on now: "open", "usb", "full-usb", "full-mac" or "busy". What is left stays asked for."""


def nfc(s):
    return unicodedata.normalize("NFC", s)


def read(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def write(dir, name, data):
    fd, tmp = tempfile.mkstemp(dir=dir, prefix="." + name)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(dir, name))


# ---- what is broken ----

def facts(data, part):
    """What is wrong with an analysis file's bytes: {"bad": "" | "cues" (only its cue lists) | "broken" | "blank",
    "n": how many columns its detail waveform has}."""
    import cues
    try:
        ps, body, over = cues.parts(data), {}, 0
        for name, i, end in ps:
            if name == b"":
                return {"bad": "broken", "n": 0}
            if name in CUES:
                over += struct.unpack(">I", data[i + 8:i + 12])[0] - (end - i)
                continue
            head = struct.unpack(">I", data[i + 4:i + 8])[0]
            if name in (b"PQTZ", b"PWAV", b"PWV2", b"PWV3", b"PWV4", b"PWV5", b"PWV6", b"PWV7"):
                one, n = struct.unpack(">II", data[i + 12:i + 20])
                if name in (b"PWAV", b"PWV2"):
                    one, n = 1, one
                elif name == b"PQTZ":
                    one, n = 8, struct.unpack(">I", data[i + 20:i + 24])[0]
                if one * n != end - i - head:
                    return {"bad": "broken", "n": 0}
                body.setdefault(name, n)
        if any(n not in body for n in NEEDS[part]) or body.get(b"PQTZ") == 0:  # (a beat grid with no beats is none)
            return {"bad": "broken", "n": 0}
        n = body.get(b"PWV7", body.get(b"PWV3", 0))
        if abs(body.get(b"PWV5", n) - n) > COLS:
            return {"bad": "broken", "n": n}
        more = struct.unpack(">I", data[8:12])[0] - len(data)
        if more > 0 and more != over:  # (it says it was longer, and no cue list says so too: it lost its end)
            return {"bad": "broken", "n": n}
        if cues.anlz_blank(data, part) and not (more > 0 or over):
            return {"bad": "blank", "n": n}
        return {"bad": "" if cues.anlz_ok(data) else "cues", "n": n}
    except (ValueError, struct.error, IndexError, KeyError):
        return {"bad": "broken", "n": 0}


def stat(p):
    try:
        st = os.stat(p)
        return st.st_size, st.st_mtime_ns
    except FileNotFoundError:
        return None


class Seen:
    """What was found in each file, kept while its size and time stay the same."""

    def __init__(self, had=None):
        self.had, self.now = had or {}, {}

    def get(self, p, what, work):
        st, k = stat(p), what + ":" + p
        if st is None:
            return None
        old = self.had.get(k)
        got = old[2] if old and old[:2] == list(st) else work(p)
        self.now[k] = [st[0], st[1], got]
        return got


def looked(p):
    with open(p, "rb") as f:
        return facts(f.read(), p[-3:].upper())


def seconds(p):
    """A song's length from its header, 0 when it says none."""
    try:
        import mutagen
        return float(mutagen.File(p).info.length)
    except Exception:
        return 0


def empty(p, whole=False):
    """Nothing at a file's start (whole: nor anywhere in it)."""
    with open(p, "rb") as f:
        return not any(any(b) for b in (iter(lambda: f.read(1 << 20), b"") if whole else [f.read(64)]))


def sounds(p, at):
    """Is there sound in the file at `at` seconds? True too when that can't be told (no ffmpeg)."""
    import aiff
    ff = aiff.ffmpeg()
    if not ff:
        return True
    try:
        r = subprocess.run([ff, "-v", "error", "-ss", str(max(0, at)), "-i", p, "-t", "2", "-vn", "-ac", "1", "-ar", "8000",
                            "-f", "s16le", "-"], capture_output=True, timeout=60)
        return len(r.stdout) > 1600
    except (OSError, subprocess.SubprocessError):
        return True


def library(usb):
    """The USB's rekordbox library, read from a copy on the Mac: ({path: row}, {song id: its cues}). The stick's own
    is never opened, so rekordbox may have it open."""
    import cues, rekordbox_usb, usbsongs
    from sqlalchemy import text
    db = cues.usb_db(usb)
    if not os.path.isfile(db):
        return {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        to = cues.usb_db(tmp)
        os.makedirs(os.path.dirname(to))
        for x in ("", "-wal"):
            if os.path.isfile(db + x):
                shutil.copyfile(db + x, to + x)
        rows, set_ = usbsongs.rb_rows(tmp), {}
        lib = rekordbox_usb.opened(to)
        try:
            for i, kind, color, said, a, z in lib.session.execute(text(
                    "SELECT content_id, kind, colorTableIndex, cueComment, inUsec, outUsec FROM cue")).fetchall():
                key, c = cues.rb_cue(kind, round((a or 0) / 1000), round(z / 1000) if z and z > 0 else None, said, None,
                                     color)
                if key and c:
                    set_.setdefault(i, {})[key] = c
        except Exception:  # (a library with no such table: its songs' own files say their cues)
            pass
        finally:
            lib.close()
    top, real = os.path.realpath(usb), {}
    return {k: {**r, "anlz": r["anlz"] if usbsongs.anlz_at(usb, r["anlz"]) else ""} for k, r in rows.items()
            if inside(usb, top, k, real)}, set_


def inside(usb, top, key, real):
    """Is a library's song path a song file on this USB: no way out of it (.., a link). real: folders looked up."""
    import usb_tidy
    p, at = os.path.join(usb, key), os.path.dirname(key)
    if key.startswith("/") or "\0" in key or ".." in key.split("/") or not key.lower().endswith(usb_tidy.AUDIO):
        return False
    if at not in real:
        real[at] = os.path.realpath(os.path.join(usb, at))
    return (real[at] + "/").startswith(top + "/") and not os.path.islink(p)


def left_out(dir, usb):
    """The songs whose place on the USB is empty on purpose, or being swapped now."""
    import place, usbcopy
    dest = place.folder(usb, dir)
    e = usbcopy.entry(usbcopy.load(dir), dest)
    top = os.path.relpath(dest, usb)
    return {nfc(os.path.normpath(os.path.join(top, at))) for k in ("trashed", "swap") for at in e.get(k) or {}}


def wrong(usb, key, row, seen, away=(), copies={}):
    """What is broken of one song: {"why", "kind", "parts": {part: "missing" | facts' "bad" | "misfit"}}, None when
    nothing is (or it was never analysed: rekordbox does that)."""
    import usbsongs
    song = os.path.join(usb, key)
    parts, n, st = {}, {}, stat(song)
    file = ""
    if st is None:
        file = "" if os.path.normpath(key) in away else "missing"
        if not file:
            return None
    elif not st[0] or seen.get(song, "empty", empty):
        file = "empty"
    dat = usbsongs.anlz_at(usb, row["anlz"])
    if dat and any(stat(dat[:-3] + p) for p in PARTS) or dat and st:
        for p in PARTS:
            got = seen.get(dat[:-3] + p, "anlz", looked)
            if got is None:
                parts[p] = "missing"
            else:
                n[p] = got["n"]
                if got["bad"]:
                    parts[p] = got["bad"]
        if n.get("EXT") and n.get("2EX") and "2EX" not in parts and abs(n["EXT"] - n["2EX"]) > COLS:
            parts["2EX"] = "misfit"
    wave, secs = n.get("EXT", 0) / 150, row.get("secs") or 0
    if not file and row.get("size") and st[0] < row["size"] and (secs or wave) > 10 and \
            st[0] != (copies.get(key) or {}).get("size"):  # (as big as the copy The Crate put there: another file of it)
        until = min([x for x in (secs, wave) if x]) - 3
        if not seen.get(song, f"end{round(until)}", lambda p: sounds(p, until)):
            file = "cut short"
    if not file and wave and secs and abs(wave - secs) > APART and "EXT" not in parts:
        real = seen.get(song, "secs", seconds)
        if real and abs(wave - real) > APART:  # (the library's own length may be the wrong one)
            parts["EXT"] = parts["2EX"] = "misfit"
    if not file and not parts:
        return None
    if file:
        why, kind = "The song file is " + file, "file"
    elif parts.get("DAT") not in (None, "cues"):
        why, kind = "Its beat grid is " + ("missing" if parts["DAT"] == "missing" else "damaged"), "grid"
    elif "cues" in (parts.get("DAT"), parts.get("EXT")):
        why, kind = "Its cue list is damaged", "cues"
    elif "misfit" in parts.values():
        why, kind = "Its waveform doesn't fit the song", "wave"
    else:
        why, kind = "Part of its waveform is " + ("missing" if "missing" in parts.values() else "damaged"), "wave"
    return {"why": why, "kind": kind, "parts": parts, "file": file}


def find(dir, usb, had=None, was=None):
    """Every song broken on the USB: ({path: {"title", "artist", "rel", "why", "kind"}}, what was seen). was: the last
    look's songs, kept for one whose files are being written right now."""
    import place
    rows, _ = library(usb)
    seen, away, out = Seen(had), left_out(dir, usb), {}
    top = nfc(os.path.relpath(place.folder(usb, dir), usb)) + "/"
    copies = copied(dir, usb)
    for key, row in rows.items():
        w = wrong(usb, key, row, seen, away, copies)
        if not w:
            continue
        base = usb + row["anlz"][:-3]
        fresh = [stat(p) for p in [base + p for p in PARTS] + [os.path.dirname(base), os.path.join(usb, key)]]
        if any(s and time.time() - s[1] / 1e9 < SETTLED for s in fresh):
            if was and key in was:
                out[key] = was[key]
            continue
        out[key] = {"title": row["title"] or os.path.splitext(os.path.basename(key))[0], "artist": row["artist"] or "",
                    "rel": copies.get(key, {}).get("rel") or (key[len(top):] if key.startswith(top) else ""), "why": w["why"],
                    "kind": w["kind"], "anlz": row["anlz"]}
        if was and was.get(key, {}).get("cant") and was[key].get("why") == w["why"]:
            out[key]["cant"] = was[key]["cant"]
    import cues
    if rows and not os.path.isfile(cues.usb_db(usb)):
        raise OSError("the USB was unplugged")  # (every file on it looked gone)
    return out, seen.now


def copied(dir, usb):
    """{path on the USB: The Crate's record of the copy it put there}."""
    import place, usbcopy
    dest = place.folder(usb, dir)
    top = os.path.relpath(dest, usb)
    return {nfc(os.path.normpath(os.path.join(top, at))): e
            for at, e in (usbcopy.entry(usbcopy.load(dir), dest).get("files") or {}).items()}


# ---- putting one right ----

def split(data):
    """{part's name: its bytes} of what reads in an analysis file, cue lists aside."""
    import cues
    try:
        return {name: data[i:end] for name, i, end in cues.parts(data) if name and name not in CUES} if data else {}
    except (ValueError, struct.error, IndexError):
        return {}


def body(tag):
    return tag[struct.unpack(">I", tag[4:8])[0]:] if tag else b""


def fits(tag):
    """Does a part hold as much as its own header says?"""
    try:
        one, n = struct.unpack(">II", tag[12:20])
        if tag[:4] in (b"PWAV", b"PWV2"):
            one, n = 1, one
        elif tag[:4] == b"PQTZ":
            one, n = 8, struct.unpack(">I", tag[20:24])[0]
        return one * n == len(body(tag)) and n > 0
    except (struct.error, TypeError):
        return False


def beats_of(tag):
    b = body(tag)
    return [struct.unpack(">HHI", b[k:k + 8]) for k in range(0, len(b) // 8 * 8, 8)]


def second_grid(ext):
    """The beat grid as the .EXT keeps it for itself (rekordbox's PQT2: its first and last beat and how many there
    are): (first, last, count), None when it has none."""
    t = split(ext).get(b"PQT2") or b""
    if len(t) < 56:
        return None
    a, z, n = struct.unpack(">HHI", t[24:32]), struct.unpack(">HHI", t[32:40]), struct.unpack(">I", t[40:44])[0]
    return (a, z, n) if a[1] and z[1] and n > 1 else None


def grid_from(two):
    """The whole beat grid from second_grid(), when one tempo runs through the song: its PQTZ part, else None."""
    if not two:
        return None
    a, z, n = two
    step = (z[2] - a[2]) / (n - 1)
    if a[1] != z[1] or abs(step - 6e6 / a[1]) > .05:
        return None
    return b"PQTZ" + struct.pack(">IIIII", 24, 24 + 8 * n, 0, 0x00080000, n) + b"".join(
        struct.pack(">HHI", (a[0] - 1 + k) % 4 + 1, a[1], round(a[2] + k * step)) for k in range(n))


def same_grid(tag, two):
    b = beats_of(tag)
    return bool(b and two) and all(x[0] == y[0] and x[1] == y[1] and abs(x[2] - y[2]) <= 8
                                   for x, y in ((b[0], two[0]), (b[-1], two[1])))


def grid_fits(tag, row, set_, proof=False):
    """Can this be the song's grid on the USB: its tempo as the USB's library has it, and the song's cues on its
    beats. proof: only when the cues show it, the first beat of the bar too (a grid from the Mac may be an older one)."""
    b = beats_of(tag)
    if not b or row.get("bpm") and min(abs(x[1] / 100 - row["bpm"]) for x in (b[0], b[-1])) > .021:
        return False
    import bisect
    at, on, ones = [x[2] for x in b], 0, 0
    times = [c["ms"] for c in set_.values()]
    for ms in times:
        k = bisect.bisect_left(at, ms)
        j = min((j for j in (k - 1, k) if 0 <= j < len(at)), key=lambda j: abs(at[j] - ms))
        if abs(at[j] - ms) <= NEAR:
            on += 1
            ones += b[j][0] == 1
    if proof:
        return len(times) > 1 and on >= .75 * len(times) and ones * 2 >= on
    return len(times) < 2 or on * 2 >= len(times)


class Run:
    """One press on one USB: what its songs' repairs share."""

    def __init__(self, dir, src, usb):
        import place, usbsongs
        self.dir, self.src, self.usb = dir, src, usb
        self.dest, self.id = place.folder(usb, dir), usbsongs.ident(usb)
        self.rows, self.cues = library(usb)
        self.copies, self.away = copied(dir, usb), left_out(dir, usb)
        self.undo, self.folder, self._mac, self._made = {"files": [], "songs": []}, "", None, None

    def ready(self):
        """Raises Stop when nothing may be written now."""
        import usb_tidy, usbsongs
        if usb_tidy.decks_open():
            raise Stop("open")
        if not os.path.isdir(self.usb) or usbsongs.ident(self.usb) != self.id:
            raise Stop("usb")

    def backup(self):
        """This run's backup folder, made at its first write."""
        if not self.folder:
            import cues
            backups = os.path.join(self.dir, "dj-backups")
            os.makedirs(backups, exist_ok=True)
            self.folder = cues.anlz_backup(self.usb, [], backups, "fix")
            os.makedirs(self.folder)
            with open(os.path.join(self.folder, ".from"), "w") as f:
                json.dump({"base": os.path.abspath(self.usb)}, f)

    def room(self, on_usb, on_mac):
        import macroom
        if shutil.disk_usage(self.usb).free < on_usb + SPARE:
            raise Stop("full-usb")
        if macroom.free(self.dir, on_mac) < on_mac + macroom.LEAST:
            raise Stop("full-mac")

    def mac(self):
        """{name: [(song on this Mac, its analysis)]} in rekordbox here."""
        if self._mac is None:
            self._mac = {}
            try:
                import cues
                from sqlalchemy import text
                db = cues.mac_open(None)
                try:
                    share = os.path.join(os.path.dirname(cues.mac_file(db, None)), "share")
                    for p, a in db.session.execute(text("SELECT FolderPath, AnalysisDataPath FROM djmdContent WHERE "
                                                        "rb_local_deleted = 0")).fetchall():
                        if p:
                            self._mac.setdefault(nfc(os.path.basename(p)).casefold(), []).append(
                                (p, share + a if a else ""))
                finally:
                    db.close()
            except Exception:  # (no rekordbox on this Mac)
                pass
        return self._mac

    def others(self, key, row):
        """Other analyses of this very song: this USB file's own backups, newest first [("usb", dat path)], then
        rekordbox's on this Mac of the same file and The Crate's own ("mac")."""
        import dj_analyze
        song = os.path.join(self.usb, key)
        label = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in os.path.basename(self.usb))
        olds = glob.glob(os.path.join(glob.escape(os.path.join(self.dir, "dj-backups")), f"*-anlz-{label}-*"))
        out = [("usb", o + row["anlz"]) for o in sorted(olds, key=lambda o: o[-15:], reverse=True)
               if any(os.path.isfile(o + row["anlz"][:-3] + p) for p in PARTS)]
        st = stat(song)
        for p, a in self.mac().get(nfc(os.path.basename(key)).casefold(), []):
            if a and st and (stat(p) or (0,))[0] == st[0]:
                out.append(("mac", a))
        rel = self.copies.get(key, {}).get("rel")
        if rel:
            if self._made is None:
                self._made = read(self.dir, "dj-analysis.json")
            a = (self._made.get(rel) or {}).get("grid_id")
            if a:
                out.append(("mac", os.path.join(self.dir, dj_analyze.GRIDS, a, "ANLZ0000.DAT")))
        return out


def load_part(p, key):
    """An analysis file's bytes when it is whole and of the song at key, else b""."""
    try:
        with open(p, "rb") as f:
            data = f.read()
    except OSError:
        return b""
    return data if facts(data, p[-3:].upper())["bad"] in ("", "cues") else b""


def names_song(data, key):
    t = split(data).get(b"PPTH") or b""
    return nfc(t[16:].decode("utf-16-be", "ignore").rstrip("\0")).lstrip("/") == key


def cues_of(run, key, row, dat, ext, bad, olds):
    """The song's cues as the USB has them now. A whole .EXT's lists count exactly, as everywhere (cues.anlz_merged),
    else a whole .DAT's for what it can hold (memory cues, hot cues A to C, no names). What neither says for sure is
    every cue any of the .DAT, the .EXT and the USB's library (this file's last backup when that has none) still says,
    so a damaged list loses none; where they differ, what two of them agree on."""
    import cues
    hurt = ("cues", "missing", "broken")
    if bad.get("DAT") not in hurt and bad.get("EXT") not in hurt:
        return cues.anlz_merged({"x.DAT": dat, "x.EXT": ext})

    def said(d):
        try:
            return cues.anlz_cues(d) if d else {}
        except (ValueError, struct.error, IndexError):
            return {}
    lib = dict(run.cues.get(row["id"]) or {})
    for p in olds if not lib else ():
        old = load_part(p[:-3] + "EXT", key)
        if old:
            lib = said(old)
            break
    a, b = said(dat), said(ext)
    order = (b, a, lib) if bad.get("EXT") not in ("missing", "broken", "cues") else (a, b, lib)

    def near(x, y):
        return abs(x["ms"] - y["ms"]) <= 2
    out, mem = {}, []
    for c in [c for got in order for k, c in got.items() if not k.startswith("hot:")]:
        twin = next((i for i, x in enumerate(mem) if near(x, c)), None)
        if twin is None:
            mem.append(c)
        elif not mem[twin].get("name") and not mem[twin].get("color"):  # (the .DAT holds no names: another's)
            mem[twin] = {**c, "ms": mem[twin]["ms"]}
    for k in {k for got in order for k in got if k.startswith("hot:")}:
        has = [got[k] for got in order if k in got]
        same = next(([x] + [y for y in has if y is not x and near(x, y)] for x in has
                     if any(y is not x and near(x, y) for y in has)), has[:1])
        out[k] = {**next((x for x in same if x.get("name") or x.get("color")), same[0]), "ms": same[0]["ms"]}
    out.update({f"mem:{c['ms']}": c for c in mem})
    kinds = set()
    if bad.get("EXT") not in hurt:
        b = cues.anlz_cues(ext, kinds)  # (exactly these: one deleted there isn't brought back)
        return {**{k: c for k, c in out.items() if kind_of(k) not in kinds}, **b}
    if bad.get("DAT") not in hurt:
        a, more = cues.anlz_cues(dat, kinds), {}
        for k, y in a.items():  # (where they are: the .DAT's word; their names and colors: whoever has them)
            twin = next((c for got in (b, lib) for x, c in got.items() if (c.get("name") or c.get("color")) and
                         (x == k if k[:4] == "hot:" else kind_of(x) == "mem" and near(c, y))), {})
            more[k] = {**y, **{f: twin[f] for f in ("name", "color") if twin.get(f)}}
        return {**{k: c for k, c in out.items() if kind_of(k) not in kinds or k[:4] == "hot:" and k not in FIRST}, **more}
    return out


FIRST = ("hot:A", "hot:B", "hot:C")  # (the hot cues a .DAT holds)


def kind_of(key):
    return "hot" if key.startswith("hot:") else "mem"


def grid_of(run, row, dat, ext, set_, others):
    """The song's beat grid part (PQTZ), "" when no copy of it is sure to be the USB's own."""
    import rekordbox_usb
    own = split(dat).get(b"PQTZ")
    if own and fits(own):
        return own
    noted = rekordbox_usb.marks({"dir": run.dir})
    two = second_grid(ext)
    made = grid_from(two)
    if made and not grid_fits(made, row, set_):
        two = made = None  # (the grid was changed since: the .EXT keeps the older one)
    for who, p in others:
        try:
            with open(p, "rb") as f:
                d = f.read()
        except OSError:
            continue
        g = split(d).get(b"PQTZ")
        if not g or not fits(g) or facts(d, "DAT")["bad"] == "broken":
            continue
        if same_grid(g, two) and grid_fits(g, row, set_):
            return g
        # (never one from before the grid was last changed there: The Crate noted the one it wrote then)
        if not two and rekordbox_usb.grid_noted(run.usb, row["anlz"], d, noted) is not False and \
                grid_fits(g, row, set_, proof=who == "mac"):
            return g
    return made or b""


def like(a, b):
    import numpy as np
    n = min(len(a), len(b))
    if n < 2 or not a[:n].std() or not b[:n].std():
        return 0.0
    return float(np.corrcoef(a[:n], b[:n])[0, 1])


def bands_from(p, ext):
    """rekordbox's own three-band waveform (.2EX) of another analysis of this song, moved to start and end where this
    .EXT's waveform does; b"" when the two don't draw the same song."""
    import anlz, numpy as np
    d, e = load_part(p[:-3] + "2EX", ""), load_part(p[:-3] + "EXT", "")
    t = split(d)
    if not e or b"PWV7" not in t or not any(body(t[b"PWV7"])) or len(body(t.get(b"PWV6"))) != 3600:
        return b""
    a = np.frombuffer(anlz.body(e, b"PWV3"), np.uint8) & 31
    b = np.frombuffer(anlz.body(ext, b"PWV3"), np.uint8) & 31
    w = np.frombuffer(body(t[b"PWV7"]), np.uint8).reshape(-1, 3)
    if len(a) != len(w) or abs(len(a) - len(b)) > 12 or len(b) < 100:
        return b""
    m = min(len(a), len(b)) - 20
    k = max(range(-4, 5), key=lambda k: like(a[10 + k:m + k], b[10:m]))
    a, w = (np.concatenate([np.zeros((max(0, -k),) + x.shape[1:], np.uint8), x[max(0, k):]]) for x in (a, w))
    if like(a[:m], b[:m]) < .85:
        return b""
    w = np.concatenate([w, np.zeros((len(b), 3), np.uint8)])[:len(b)]
    head = struct.pack(">III", 3, len(b), 0x00960000)
    t[b"PWV7"] = anlz.section(b"PWV7", head, w.tobytes())
    return anlz.whole([t[n] for n in (b"PPTH", b"PWV7", b"PWV6", b"PWVC", b"PVDI") if n in t])


def remade(run, key, row, w):
    """({part: its new bytes}, "") for the broken parts of a song's analysis, or ({}, why it can't be)."""
    import anlz, cues, numpy as np, rekordbox_usb
    base, path, bad = run.usb + row["anlz"][:-3], "/" + key, w["parts"]
    have = {}
    for p in PARTS:
        try:
            with open(base + p, "rb") as f:
                have[p] = f.read()
        except FileNotFoundError:
            have[p] = b""
    others = [(who, p) for who, p in run.others(key, row)
              if who == "mac" or any(names_song(load_part(p[:-3] + x, key), key) for x in ("DAT", "EXT"))]
    olds = [p for who, p in others if who == "usb"]
    dat, ext, out = have["DAT"], have["EXT"], {}
    set_ = cues_of(run, key, row, dat, ext, bad, olds)
    song, drawn = os.path.join(run.usb, key), {}

    def draw(grid):  # (the song's own sound: its waveforms; the grid it is given is only for the parts beside them)
        if not drawn:
            import beats, mutagen
            try:
                rate = mutagen.File(song).info.sample_rate
            except Exception:
                rate = 0
            g, W = beats.analyse(song, rate)
            drawn["secs"] = g["secs"]
            drawn["DAT"], drawn["EXT"] = anlz.files(g, W, path, song)
        return drawn

    def waves(names, part, check):  # (one set from one analysis of the same file, else drawn)
        for who, p in others:
            d = load_part(p[:-3] + part, key)
            t = split(d)
            if d and all(n in t and fits(t[n]) for n in names) and not cues.anlz_blank(d, part) and check(p):
                return {n: t[n] for n in names}
        t = split(draw(None)[part])
        return {n: t[n] for n in names}

    def long_enough(p):
        n = facts(load_part(p[:-3] + "EXT", key), "EXT")["n"]
        real = seconds(song) or row.get("secs") or 0
        return n and (not real or abs(n / 150 - real) <= APART)
    grid = grid_of(run, row, dat, ext, set_, others)
    if not grid:
        return {}, "There's no copy of its beat grid. Analyze it in rekordbox."
    try:
        misfit = bad.get("EXT") == "misfit"
        if misfit and abs(draw(None)["secs"] - facts(ext, "EXT")["n"] / 150) <= APART:
            return {}, ""  # (it does fit: the song's header says the wrong length)
        if bad.get("DAT") == "cues":
            out["DAT"] = cues.anlz_apply(dat, set_, False)
        elif "DAT" in bad or misfit:
            t = split(dat)
            flat = ("DAT" in bad and bad["DAT"] == "blank") or misfit
            if flat or not all(n in t and fits(t[n]) for n in (b"PWAV", b"PWV2")):
                t.update(waves((b"PWAV", b"PWV2"), "DAT", long_enough))
            if len(t.get(b"PVBR") or b"") != 1620:
                t[b"PVBR"] = next((x for x in (split(load_part(p, key)).get(b"PVBR") for _, p in others)
                                   if x and len(x) == 1620), None) or split(draw(None)["DAT"])[b"PVBR"]
            t[b"PQTZ"], t[b"PPTH"] = grid, anlz.ppth(path)
            out["DAT"] = cues.anlz_apply(anlz.whole([t[n] for n in (b"PPTH", b"PVBR", b"PQTZ", b"PWAV", b"PWV2")]),
                                         set_, False)
        if bad.get("EXT") == "cues":
            out["EXT"] = cues.anlz_apply(ext, set_, True)
        elif "EXT" in bad:
            t = {n: x for n, x in split(ext).items() if n not in (b"PWV3", b"PWV5", b"PWV4", b"PPTH")}
            t.update(waves((b"PWV3", b"PWV5", b"PWV4"), "EXT", long_enough))
            for _, p in others:  # (what goes by the beats, from an analysis with this very grid alone)
                d = split(load_part(p[:-3] + "EXT", key)) if split(load_part(p, key)).get(b"PQTZ") == grid else {}
                for n in (b"PQT2", b"PSSI"):
                    if n in d:
                        t.setdefault(n, d[n])
            first, two = [anlz.ppth(path), t.pop(b"PWV3")], [t.pop(b"PQT2")] if b"PQT2" in t else []
            e = anlz.whole(first + anlz.cues() + two + [t.pop(b"PWV5"), t.pop(b"PWV4")] + list(t.values()))
            out["EXT"] = cues.anlz_apply(e, set_, True)
        for p, now in (("DAT", dat), ("EXT", ext)):  # (a damaged list: its neighbour says the same cues again too)
            if "cues" in bad.values() and p not in bad:
                d = cues.anlz_apply(now, set_, p == "EXT")
                if cues.anlz_cues(d) != cues.anlz_cues(now):
                    out[p] = d
        if "2EX" in bad:
            e = out.get("EXT", ext)
            new = b""
            for _, p in others:
                new = new or bands_from(p, e)
            out["2EX"] = rekordbox_usb.repath(new, path) if new else anlz.bands(e, path)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {}, "Its sound can't be read, so its waveform can't be drawn."
    for p, d in out.items():
        if facts(d, p)["bad"]:
            return {}, "It couldn't be made whole."
    # nothing the USB had may be lost: every cue, and the grid where it could be read
    if set(cues.anlz_merged({"x." + p: out.get(p) or have[p] for p in ("DAT", "EXT")})) != set(
            k for k, v in set_.items() if cues.anlz_fits(v)) or split(out.get("DAT") or dat).get(b"PQTZ") != grid:
        return {}, "Its cues couldn't be kept, so it was left as it is."
    return out, ""


def put(run, key, row, new):
    """The new parts of a song's analysis in their places: backed up, whole beside them first, read back."""
    import cues
    base = run.usb + row["anlz"][:-3]
    olds = [base + p for p in new if os.path.isfile(base + p)]
    before = {base + p: stat(base + p) for p in new}
    size = sum(map(len, new.values()))
    run.room(size, size)
    run.backup()
    for p in olds:
        to = os.path.join(run.folder, os.path.relpath(p, run.usb))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copy2(p, to)
        if stat(to)[0] != stat(p)[0]:
            raise OSError("the backup isn't whole")
    os.makedirs(os.path.dirname(base), exist_ok=True)
    done = []
    try:
        for p, d in new.items():
            written(base + p + ".crate-tmp", d)
        run.ready()
        for p, d in new.items():
            f = base + p
            if stat(f) != before[f]:
                raise OSError("it was changed meanwhile")
            note = {"key": key, "at": os.path.relpath(f, run.usb), "was": f in olds, "sha": hashlib.sha256(d).hexdigest()}
            run.undo["files"].append(note)
            noted(run)
            done.append(f)
            os.replace(f + ".crate-tmp", f)
            twin = os.path.join(os.path.dirname(f), "._" + os.path.basename(f))
            if os.path.exists(twin):
                os.remove(twin)
        for p, d in new.items():
            with open(base + p, "rb") as f:
                if f.read() != d:
                    raise OSError("it didn't read back the same")
    except BaseException:
        for f in done:  # (all of a song's parts, or none)
            try:
                old = os.path.join(run.folder, os.path.relpath(f, run.usb))
                if f in olds:
                    with open(old, "rb") as g:
                        written(f + ".crate-tmp", g.read())
                    os.replace(f + ".crate-tmp", f)
                elif os.path.exists(f):
                    os.remove(f)
                run.undo["files"] = [n for n in run.undo["files"] if n["at"] != os.path.relpath(f, run.usb)]
            except OSError:
                pass  # (unplugged: its undo note stays)
        raise
    finally:
        for p in new:
            try:
                os.remove(base + p + ".crate-tmp")
            except OSError:
                pass


def written(p, data):
    import usb_tidy
    with open(p, "wb") as f:
        f.write(data)
    usb_tidy.sync(p)


def noted(run):
    with open(os.path.join(run.folder, "undo.json.tmp"), "w") as f:
        json.dump({"usb": run.id, **run.undo}, f)
    os.replace(os.path.join(run.folder, "undo.json.tmp"), os.path.join(run.folder, "undo.json"))


def mac_song(run, key, row):
    """(the Mac's good copy of a song, its place in the music folder or "", its size and time), or why there is none."""
    import usb_tidy, usbcopy
    ext, secs, rel = os.path.splitext(key)[1].lower(), row.get("secs") or 0, run.copies.get(key, {}).get("rel")

    def good(p):
        long = seconds(p)
        return os.path.splitext(p)[1].lower() == ext and long and (not secs or abs(long - secs) <= 2) and not empty(p) \
            and sounds(p, long - 3) and usb_tidy.sound(run.dir, p)
    ok, unsafe = usb_tidy.approvals(run.dir, run.src), (None, "The copy on your Mac hasn't passed the safety check yet.")
    if rel:
        p = os.path.join(run.src, rel)
        if os.path.isfile(p) and rel not in ok:
            return unsafe
        return ((p, rel, ok[rel]), "") if rel in ok and good(p) else (None, NONE)
    # no record of what it was copied from: only the very file rekordbox put there (its name, size and length), and
    # only when every such file here is the same one
    there = [(p, (st[0], st[1] // 10 ** 9)) for p in sorted({p for p, _ in run.mac().get(
        nfc(os.path.basename(key)).casefold(), [])}) for st in [stat(p)] if st and secs and st[0] == row.get("size") and good(p)]
    if not there or len(there) > 1 and len({usbcopy.sha(p) or p for p, _ in there}) > 1:
        return None, NONE
    p, sig = there[0]
    if p.startswith(run.src + "/"):
        return ((p, "", sig), "") if ok.get(os.path.relpath(p, run.src)) == sig else unsafe
    return ((p, "", sig), "") if safe(p) else unsafe


NONE = "There's no good copy of it on your Mac."


def safe(p):
    """Does a song outside the music folder pass the safety check (safety.py)? Looked at only, never moved."""
    import safety
    if safety.why_not(p):
        return False
    found = safety.virus_scan([p])
    return found is not None and p not in found


def put_song(run, key, row):
    """The song file from the Mac again, at the same path. "" when done, else why not."""
    import usb_tidy, usbcopy
    got, why = mac_song(run, key, row)
    if not got:
        return why
    src, rel, sig = got
    p, st = os.path.join(run.usb, key), None
    run.room(os.path.getsize(src) * 2, 0)
    run.backup()
    d, top = (run.dir, run.dest) if rel else (None, run.dest)
    st = stat(p)
    if st:
        try:
            kept = usb_tidy.put_in(top, src, p, d, rel or None, safe=sig)
        except usb_tidy.Kept:
            if not empty(p, whole=True):
                return "It holds Serato cues that can't be moved to a new copy."
            kept = usb_tidy.put_in(top, src, p, d, rel or None, keep=False, safe=sig)  # (nothing in it to lose)
        except usb_tidy.Open:
            raise Stop("open")
        except usb_tidy.Unchecked:
            return "The copy on your Mac hasn't passed the safety check yet."
    else:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp, kept = os.path.join(os.path.dirname(p), usb_tidy.HALF + os.path.basename(p)), ""
        try:
            mac = usbcopy.signed(src)
            shutil.copy2(src, tmp)
            usb_tidy.sync(tmp)
            if not mac or tuple(mac["mac"]) != tuple(sig) or usbcopy.sha(tmp) != usbcopy.sha(src):
                raise OSError("the copy written to the USB isn't the Mac's file")
            run.ready()
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        if rel:
            usbcopy.put(run.dir, run.dest, p, rel, sig=mac)
    run.undo["songs"].append({"key": key, "at": key, "kept": os.path.relpath(kept, run.usb) if kept else "", "sha": usbcopy.sha(p),
                              "rel": rel})
    noted(run)
    return ""


def told(run, key, row, had):
    """The Crate's note of what it copied to the USB (rekordbox_usb.copies) goes along with the repair, so it isn't
    taken for a change made in rekordbox there and a beat grid fixed on the Mac later still follows."""
    import rekordbox_usb
    job, dat = {"dir": run.dir}, run.usb + row["anlz"]
    made, seen = rekordbox_usb.copies(job)
    was = [dict(made), dict(seen)]
    if dat not in made:
        return
    with open(dat, "rb") as f:
        grid = split(f.read()).get(b"PQTZ")
    macs = [a for _, a in run.mac().get(nfc(os.path.basename(key)).casefold(), []) if a]
    if made[dat] == had or any(split(load_part(a, key)).get(b"PQTZ") == grid for a in macs):
        now = rekordbox_usb.print_files(dat)
        run.undo.setdefault("notes", {})[row["anlz"]] = [made[dat], now]
        noted(run)
        made[dat] = now
        rekordbox_usb.keep_copies(job, made, seen, was)


def mend(run, key):
    """One song put right. "" when it is (or nothing was wrong), else one plain sentence why not."""
    import rekordbox_usb
    row = run.rows.get(key)
    if not row:
        return ""
    run.ready()
    w = wrong(run.usb, key, row, Seen(), run.away, run.copies)
    if not w:
        return ""
    if w["file"]:
        why = put_song(run, key, row)
        if why:
            return why
        w = wrong(run.usb, key, row, Seen(), run.away, run.copies)
        if not w:
            return ""
        if w["file"]:
            return "The copy on your Mac is broken too."
    new, why = remade(run, key, row, w)
    if new:
        had = rekordbox_usb.print_files(run.usb + row["anlz"])
        put(run, key, row, new)
        told(run, key, row, had)
        after = wrong(run.usb, key, row, Seen(), run.away, run.copies)
        if after:
            why = "It couldn't be made whole."
    return why


def allowed(dir, usb):
    import usb_ask, usbroles
    return usbroles.guard(dir, usb, "Fix on my USB") and usbroles.may_sync(dir, usb) and usb_ask.ready(dir, usb)


def fix(dir, src, usb, keys, step=lambda i, n: None, id=""):
    """The songs at keys (or "all" that are broken) put right: {"fixed": [...], "failed": {path: why}, "stop": "" or
    Stop's, "undo": the backup folder}. id: the USB it was asked for (another one in its place now is left alone)."""
    import decklock, macroom
    out = {"fixed": [], "failed": {}, "stop": "", "undo": ""}
    if not allowed(dir, usb):
        return dict(out, stop="no")
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0, what="")
    except decklock.Busy:
        return dict(out, stop="busy")
    run = None
    try:
        run = Run(dir, src, usb)
        if not is_it(dir, usb, id):
            raise Stop("usb")
        run.ready()
        if keys == "all":
            keys = find(dir, usb, read(dir, SEEN).get(run.id))[0]
        keys = list(keys)
        for i, key in enumerate(keys):
            step(i, len(keys))
            try:
                why = mend(run, key)
            except OSError as e:
                run.ready()  # (unplugged, or an app opened: Stop)
                if macroom.full(e):
                    raise Stop("full-usb" if shutil.disk_usage(usb).free < SPARE else "full-mac")
                print(f"usbfix: {type(e).__name__}: {e}"[:300], file=sys.stderr)
                why = "The USB couldn't be written."
            if why:
                out["failed"][key] = why
            else:
                out["fixed"].append(key)
        step(len(keys), len(keys))
    except Stop as e:
        out["stop"] = str(e)
    except OSError as e:
        out["stop"] = "usb" if not os.path.isdir(usb) else "failed"
        print(f"usbfix: {type(e).__name__}: {e}"[:300], file=sys.stderr)
    finally:
        decklock.release(lock)
    if run and (run.undo["files"] or run.undo["songs"]):
        out["undo"] = os.path.basename(run.folder)
    return out


def is_it(dir, usb, id):
    import usbroles
    return not id or usbroles.which(dir, usb)[0] == id


def undo(dir, usb, folders, id=""):
    """The last fix taken back (folders: its backup folder, or each of them when it was done in parts): {"n": songs put
    back, "left": how many were changed since, "stop"}. Cut short (an app opened, the USB pulled), it goes on where it
    was: undo.json says what is back already."""
    import decklock, rekordbox_usb, usb_tidy, usbsongs
    if not allowed(dir, usb):
        return {"n": 0, "left": 0, "stop": "no"}
    tops = [os.path.join(dir, "dj-backups", os.path.basename(f)) for f in ([folders] if isinstance(folders, str) else folders)]
    notes, ident = [(t, read(t, "undo.json")) for t in reversed(tops)], usbsongs.ident(usb)
    if not is_it(dir, usb, id) or any(n.get("usb") != ident for _, n in notes):
        return {"n": 0, "left": 0, "stop": "usb"}
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0, what="")
    except decklock.Busy:
        return {"n": 0, "left": 0, "stop": "busy"}
    all, stop = [(t, n, e) for t, n in notes for e in n["files"] + n["songs"]], ""

    def ready():
        if usb_tidy.decks_open():
            raise Stop("open")
        if not os.path.isdir(usb) or usbsongs.ident(usb) != ident:
            raise Stop("usb")

    def mark(top, note, e, how):
        e["back"] = how
        write(top, "undo.json", note)
    try:
        for top, note, e in all:
            if e.get("back") in ("done", "left"):
                continue
            ready()
            p, song = os.path.join(usb, e["at"]), "kept" in e
            old = (os.path.join(usb, e["kept"]) if e["kept"] else "") if song else os.path.join(top, e["at"]) if e["was"] else ""
            now, was = sha(p), sha(old) if old else ""
            if e.get("back") == "going" and (now == e.get("old") if old else not now):
                mark(top, note, e, "done")  # (put back just before it was cut short)
                continue
            if now != e["sha"] or old and not was:
                mark(top, note, e, "left")
                continue
            e["old"] = was
            mark(top, note, e, "going")
            if old and not song:
                with open(old, "rb") as f:
                    written(p + ".crate-tmp", f.read())
            ready()
            if old:
                os.replace(old if song else p + ".crate-tmp", p)
            else:
                os.remove(p)
            mark(top, note, e, "done")
        job = {"dir": dir}
        made, seen = rekordbox_usb.copies(job)
        was = [dict(made), dict(seen)]
        for a, (old, new) in [x for _, n in notes for x in (n.get("notes") or {}).items()]:  # (told(): as it was too)
            if made.get(usb + a) == new:
                made[usb + a] = old
        rekordbox_usb.keep_copies(job, made, seen, was)
    except Stop as e:
        stop = str(e)
    except OSError as e:  # (a read or write that failed: nothing is taken for changed since)
        stop = "failed"
        try:
            ready()
        except Stop as s:
            stop = str(s)
        except OSError:
            stop = "usb"
        print(f"usbfix: undo: {type(e).__name__}: {e}"[:300], file=sys.stderr)
    finally:
        for e in [e for _, n in notes for e in n["files"]]:
            try:
                os.remove(os.path.join(usb, e["at"]) + ".crate-tmp")
            except OSError:
                pass
        decklock.release(lock)
    by = {}
    for _, _, e in all:
        by.setdefault(e["key"], set()).add(e.get("back"))
    return {"n": sum(b == {"done"} for b in by.values()), "left": sum("left" in b for b in by.values()), "stop": stop}


def sha(p):
    """A file's sha256, "" when it isn't there; raises OSError when it can't be read."""
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
    except FileNotFoundError:
        return ""
    return h.hexdigest()


# ---- the app's side: what is known, what was asked for, and doing it when it can be ----

_lock, _files, _job = threading.Lock(), threading.Lock(), {}


def stick(dir, id):
    return (read(dir, FILE).get("sticks") or {}).get(id) or {}


def keep(dir, id, **what):
    """Something more known of a USB (None: forgotten)."""
    all = read(dir, FILE)
    s = all.setdefault("sticks", {}).setdefault(id, {})
    s.update(what)
    for k in [k for k, v in s.items() if v is None]:
        del s[k]
    write(dir, FILE, all)


def ask(dir, id, songs):
    """What was asked for on a USB: "all", [paths], or None when it is done."""
    q = read(dir, QUEUE)
    q[id] = songs
    write(dir, QUEUE, {k: v for k, v in q.items() if v})


def press(dir, body, plugged=()):
    """A press on either page: {"do": "fix" (with "song": that one), "again" (what was asked for last, once more), "stop"
    (no longer asked for), "undo", "hide" (the alert) or "seen" (what came of it), "usb": id}. "" or why not. plugged: the
    ids of your USBs that are in (the health check may have found songs on one before the watch did)."""
    do, id, song = body.get("do"), body.get("usb"), body.get("song")
    with _files:
        s = stick(dir, id) if isinstance(id, str) else {}
        new = do == "fix" and song is None and id in plugged
        if do not in ("fix", "again", "stop", "undo", "hide", "seen") or not (s or new) or \
                song is not None and song not in s.get("songs", {}):
            return "That isn't there any more."
        if do == "hide":
            keep(dir, id, hid=sorted(s.get("songs") or {}))
        elif do == "seen":
            keep(dir, id, ended=None)
        elif do == "stop":
            ask(dir, id, None)
            keep(dir, id, back=None, room=None, part=None)
        elif do == "undo":
            if not s.get("undo"):
                return "There is nothing to undo."
            keep(dir, id, back=True)
        else:
            had, songs = read(dir, QUEUE).get(id), s.get("songs") or {}
            if do == "again":
                want = had or (s.get("ended") or {}).get("asked") or "all"
            else:
                want = "all" if song is None or had == "all" else sorted({*(had or []), song})
            ask(dir, id, want)
            for k in songs if want == "all" else want:
                songs.get(k, {}).pop("cant", None)
            keep(dir, id, songs=songs, room=None, ended=None, **({"hid": None} if want == "all" else {}),
                 **({} if had else {"part": None}))  # (part: this very request, begun and cut short)
    return ""


def count(n):
    return f"{n:,} song" + ("" if n == 1 else "s")


def says(s, usb):
    """One USB's alert (usb: what it is called there): {"text", "spin", "keep" (The Crate has to stay open), "do":
    [what the button says, its press], "x": the press of the X}, None when there is nothing to say."""
    job, wait, ended = s["job"], s["wait"], s["ended"]
    todo = [x for x in s["songs"] if not x.get("cant")]
    asked = sum(x["asked"] for x in s["songs"])
    asked = count(asked) if asked else "the broken songs"  # (asked for from the health check: not listed yet)
    if job:
        if job["undo"]:
            return {"text": "Undoing the last fix on " + usb, "spin": True, "keep": True}
        return {"text": f"Fixing {min(job['done'] + 1, job['of'])} of {count(job['of'])} on {usb}" if job["of"] > 1 else
                f"Fixing {count(job['of']) if job['of'] else asked} on {usb}", "spin": True, "keep": True}
    if s["room"]:
        where = usb[0].upper() + usb[1:] if s["room"] == "full-usb" else "Your Mac's disk"
        return {"text": f"{where} is full: make room to fix {asked}", "do": ["Try again", "again"], "x": "stop"}
    if wait:
        what = "undo the last fix" if s["back"] else "fix " + asked
        what += "" if wait == "usb" else " on " + usb  # (Plug in your USB to fix 1 song: named once)
        if wait in ("busy", "soon"):
            return {"text": "About to " + what, "spin": True, "keep": True, "do": ["Cancel", "stop"]}
        return {"text": (f"Plug in {usb}" if wait == "usb" else f"Close {wait}") + " to " + what, "keep": True,
                "do": ["Cancel", "stop"]}
    if todo and s["plugged"] and not s["hid"]:
        kinds, one = {x["kind"] for x in todo}, len(todo) == 1
        kind = kinds.pop() if len(kinds) == 1 else ""
        return {"text": f"{count(len(todo))} on {usb} " + ("can't play" if kind == "file" else
                                                         ("has " if one else "have ") + KINDS[kind] if kind else "need a fix"),
                "do": ["Fix it" if one else "Fix them", "fix"], "x": "hide"}
    if ended and "back" in ended:
        left = f", {ended['left']:,} had changed since" if ended["left"] else ""
        return {"text": f"Fix undone on {count(ended['back'])}{left}", "x": "seen"}
    if ended:
        cant = f"{count(ended['failed'])} on {usb} couldn't be fixed"
        return {"text": (f"{count(ended['n'])} fixed on {usb}" + (f", {ended['failed']:,} couldn't be" if ended["failed"] else ""))
                if ended["n"] else cant if ended["failed"] else f"{usb[0].upper() + usb[1:]} couldn't be written",
                "x": "seen", "do": ["Undo", "undo"] if s["undo"] else ["Try again", "again"],
                "left": [[x["title"], x["cant"]] for x in s["songs"] if x.get("cant")]}
    return None


def song_says(x, s):
    """The line of one broken song: {"text", "spin", "do": ["Fix on my USB", "fix"]}."""
    go = ["Fix on my USB", "fix"]
    if x["asked"] and s["job"]:
        return {"text": "Fixing on your USB", "spin": True}
    if x["asked"] and s["room"]:
        return {"text": "Your USB is full" if s["room"] == "full-usb" else "Your Mac's disk is full", "do": go}
    if x["asked"]:
        w = s["wait"]
        return {"text": "Plug in your USB to fix it" if w == "usb" else "About to fix it" if w in ("busy", "soon", "") else
                f"Close {w} to fix it", "spin": w in ("busy", "soon", "")}
    return {"text": x.get("cant") or x["why"], "do": go}


def state(dir, plugged, apps, busy):
    """What the pages show: [{"id", "name", "songs": [{"key", "rel", "title", "artist", "why", "kind", "cant",
    "asked", "say": song_says}], "say": says, "fixed": [rel of each song the last run fixed], ...}] for each USB with
    something to say."""
    q, out = read(dir, QUEUE), []  # (apps, busy: asked only when something waits)
    for id, s in (read(dir, FILE).get("sticks") or {}).items():
        asked, songs, job = q.get(id), s.get("songs") or {}, _job if _job.get("id") == id else None
        ended = s.get("ended")
        if ended and time.time() - ended["at"] > 3600:
            ended = None
        if not songs and not job and not ended and not asked and not s.get("back"):
            continue
        wait = ""
        if (asked or s.get("back")) and not job:
            open_ = apps() if id in plugged else []
            wait = "usb" if id not in plugged else open_[0] if open_ else "busy" if busy() else "soon"
        out.append({"id": id, "name": s.get("name", ""), "plugged": id in plugged, "wait": wait, "job": job and dict(job),
                    "room": s.get("room", "") if asked else "", "ended": ended, "hid": set(songs) <= set(s.get("hid") or ()),
                    "undo": bool(s.get("undo")) and bool(ended), "asked": bool(asked), "back": bool(s.get("back")),
                    "fixed": [v["rel"] for k, v in (s.get("was") or {}).items() if k in (ended or {}).get("keys", ())],
                    "songs": [{"key": k, "asked": asked == "all" or k in (asked or ()), **v} for k, v in songs.items()]})
    for s in out:
        s["say"] = says(s, "your USB" if len(out) == 1 else s["name"] or "your USB")
        for x in s["songs"]:
            x["say"] = song_says(x, s)
    return out


def ran(py, dir, src, usb, cmd, job, log, step=None, id=""):
    """The script's last word, {} when it broke."""
    with tempfile.TemporaryFile("w+") as f:
        json.dump(job, f)
        f.seek(0)
        p = subprocess.Popen([py, os.path.abspath(__file__), cmd, dir, src, usb], stdin=f, stdout=subprocess.PIPE,
                             stderr=log, text=True, start_new_session=True, env={**os.environ, "CRATE_PRESS": id})
        last = {}
        for line in p.stdout:
            try:
                last = json.loads(line)
            except ValueError:
                continue
            if step and "of" in last:
                step(last)
        p.wait()
    return last if p.returncode == 0 and "of" not in last else {}


def tick(dir, src, py, sticks, apps, busy, log, closed=False):
    """Every half minute, and right after a press: what was asked for is done on each USB plugged in ({id: path}) as
    soon as no DJ app is open (apps()) and nothing else writes (busy()); else it is looked over again when that is due."""
    if not _lock.acquire(blocking=False):
        return
    try:
        for id, usb in sticks.items():
            s, asked = stick(dir, id), read(dir, QUEUE).get(id)
            if s.get("room") and not roomy(dir, usb, s["room"]):
                asked = None
            if (asked or s.get("back")) and not apps() and not busy():
                back = bool(s.get("back"))
                _job.update(id=id, done=0, of=0, undo=back)
                if asked == "all" and not back:  # (as they are now: the health check may know of more than the list)
                    look(dir, src, py, id, usb, log)
                    s = stick(dir, id)
                keys = list(s.get("songs") or {}) if asked == "all" else asked  # (all that are listed: mend looks at each)
                got = ran(py, dir, src, usb, "undo" if back else "fix", s.get("undo") if back else keys, log,
                          lambda g: _job.update(done=g["done"], of=g["of"]), id)
                with _files:
                    settle(dir, id, asked, got, back)
                look(dir, src, py, id, usb, log)
                _job.clear()
            elif not busy() and (closed or time.time() - s.get("at", 0) > EVERY):
                look(dir, src, py, id, usb, log)
    finally:
        _job.clear()
        _lock.release()


def roomy(dir, usb, which):
    import macroom
    if which == "full-usb":
        return shutil.disk_usage(usb).free > 2 * SPARE
    return macroom.free(dir, SPARE) > macroom.LEAST + SPARE


def settle(dir, id, asked, got, back):
    """What came of a run: the songs done are gone from the list, the ones that can't be say why, the rest stay
    asked for when the run had to stop."""
    s, stop = stick(dir, id), got.get("stop", "failed")
    if back:
        if stop in ("open", "busy", "usb"):
            return  # (it goes on where it stopped)
        if stop:
            keep(dir, id, back=None, ended={"at": time.time(), "n": 0, "failed": 0, "keys": []})  # (its Undo stays)
        else:
            keep(dir, id, back=None, undo=None, was=None, songs={**(s.get("was") or {}), **(s.get("songs") or {})},
                 ended={"at": time.time(), "back": got.get("n", 0), "left": got.get("left", 0)})
        return
    songs, failed, fixed = s.get("songs") or {}, got.get("failed") or {}, got.get("fixed") or []
    was = {k: songs.pop(k) for k in fixed if k in songs}  # (Undo lists them again)
    for k, why in failed.items():
        songs.setdefault(k, {"title": os.path.basename(k), "artist": "", "rel": "", "why": "", "kind": "wave"})["cant"] = why
    wait = stop in ("open", "usb", "busy", "full-usb", "full-mac")
    now = read(dir, QUEUE).get(id)
    left = now if now != asked else None  # (more was asked for meanwhile)
    if wait:
        left = "all" if now == "all" else [k for k in now or [] if k not in fixed and k not in failed]
    ask(dir, id, left)
    if stop and not wait:
        for k in songs if asked == "all" else asked or []:
            if k in songs:
                songs[k].setdefault("cant", "This USB isn't one The Crate may write to." if stop == "no" else
                                    "The USB couldn't be written.")
    part = s.get("part") or {}  # (what it did before it was cut short: one request, one result, one Undo)
    keys = [*part.get("keys", ()), *fixed]
    bad = sorted({*part.get("failed", ()), *failed} - set(keys))
    asked = part.get("asked") or asked
    folders = (part and s.get("undo") or []) + ([got["undo"]] if got.get("undo") else [])
    ended = {"at": time.time(), "n": len(keys), "failed": len(bad), "keys": keys, "asked": asked}
    keep(dir, id, songs=songs, room=stop if stop.startswith("full") else None,
         **({"ended": ended} if keys or bad or stop and not wait else {}),
         part={"keys": keys, "failed": bad, "asked": asked} if wait else None,
         undo=folders or None, was={**(part and s.get("was") or {}), **was} if folders else None)


def look(dir, src, py, id, usb, log):
    got = ran(py, dir, src, usb, "look", stick(dir, id).get("songs"), log, id=id)
    with _files:
        if "songs" in got:
            keep(dir, id, name=os.path.basename(usb), at=time.time(), songs=got["songs"])
        elif os.path.isdir(usb):
            keep(dir, id, at=time.time())


def main():
    cmd, dir, src, usb = sys.argv[1:5]
    job, press = json.loads(sys.stdin.read() or "null"), os.environ.get("CRATE_PRESS", "")
    if cmd == "look" and not is_it(dir, usb, press):
        got = {}  # (another USB is in its place now)
    elif cmd == "look":
        import usbsongs
        os.nice(15)
        id = usbsongs.ident(usb)
        seen = read(dir, SEEN)
        songs, now = find(dir, usb, seen.get(id), job or {})
        if now != seen.get(id):
            seen[id] = now
            write(dir, SEEN, seen)
        got = {"songs": songs}
    elif cmd == "fix":
        got = fix(dir, src, usb, job, lambda i, n: print(json.dumps({"done": i, "of": n}), flush=True), press)
    else:
        got = undo(dir, usb, job, press)
    print(json.dumps(got, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
