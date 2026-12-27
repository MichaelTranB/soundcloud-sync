#!/usr/bin/env python3
"""Every song on the USB in the Cue Editor, also the ones The Crate never downloaded (put there by rekordbox's
export, Engine DJ, Serato, or by hand), with its hot cues, memory cues, loops and beat grid read from, and saved to,
every DJ library on the stick that has the song, and rekordbox on this Mac when it has the same file.

  index   every song file on the USB (outside The Crate's own folder: those are the page's songs already), with what
          each library on the stick says of it (title, artist, tempo, length) and whether rekordbox on the Mac has it
  song    one song's cues and grid as each place holds them; the newest place wins and a place that differs is named
  save    one song's edit (only what changed: a pad set, moved or emptied, the grid) into every place, each library
          backed up first; a place that can't be written now (rekordbox open, Engine DJ or Serato open, a song Engine
          DJ hasn't analysed) keeps the edit in usb-edits.json for flush
  flush   the edits kept, into the places that can take them now (app.py: when an app closes, else every 2 min)

Each reads a JSON job on stdin ({"usb", "dir", "backups", "key", ...}) and prints its answer as JSON on the last line.
A song here is keyed by its place on the USB ("Contents/Artist/Album/x.mp3"): the page sends "usb:" + that key.
The song file is never moved, renamed or deleted; only Serato's cue and grid tags inside it change, in their spare
room (the file's size kept), written on a copy beside it and swapped in whole, its time moved on so backups see it.
A kept edit is per stick (usbcopy.ident) and per file size; it never writes over a cue or grid set on a deck after
the page read the song (loaded) or after the Save (saved); a place that fails is tried 5 times, each logged. rekordbox's export.pdb keeps no cues (the decks read them from the analysis files), so
it isn't touched. Runs in the analyser's Python (pyrekordbox, mutagen)."""
import fcntl, json, os, shutil, sqlite3, struct, subprocess, sys, time, unicodedata, zlib

import cues, place

AUDIO = {".mp3", ".m4a", ".aac", ".mp4", ".flac", ".wav", ".aif", ".aiff", ".alac", ".ogg"}
SKIP = {"pioneer", "engine library", "_serato_", ".trashes", ".spotlight-v100", ".fseventsd", ".temporaryitems",
        "system volume information", "$recycle.bin", "lost.dir", "found.000"}  # (libraries and the drive's own)
EDITS = "usb-edits.json"
CACHE = "usb-songs.json"
CLOCKS = "usb-clock.json"
FRESH = 300  # seconds the index is kept while no library on the stick changed
PLACES = ("usbanlz", "usbdb", "mac", "engine", "serato")  # (ties: the first wins)
WORDS = {"usbanlz": "rekordbox's analysis files on the USB", "usbdb": "rekordbox's library on the USB", "mac": "rekordbox on this Mac",
         "engine": "Engine DJ", "serato": "Serato"}
APPS = {"rekordbox": ("rekordbox",), "engine": ("Engine DJ",), "serato": ("Serato DJ Pro", "Serato DJ Lite")}


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def key_ok(usb, key):
    """The song's file for a key, only a real audio file on this USB outside its libraries, The Crate's own folder
    and hidden files (as walk() lists them, checked again where a link leads); else None."""
    key = nfc(str(key or "")).strip("/")
    parts = key.split("/")
    if not key or "\x00" in key or os.path.isabs(key) or ".." in parts or any(p.startswith(".") for p in parts):
        return None
    if parts[0].lower() in SKIP or os.path.splitext(key)[1].lower() not in AUDIO:
        return None
    path = os.path.join(usb, key)
    real, root = os.path.realpath(path), os.path.realpath(usb)
    if not real.startswith(root.rstrip("/") + "/") or not os.path.isfile(real):
        return None
    rel = os.path.relpath(real, root).split(os.sep)
    if rel[0].lower() in SKIP or any(p.startswith(".") for p in rel) \
            or os.path.splitext(real)[1].lower() not in AUDIO:
        return None
    crate = os.path.realpath(place.folder(usb)).rstrip("/")
    if real == crate or real.startswith(crate + "/"):
        return None
    return path


def anlz_at(usb, anlz):
    """The song's analysis file (.DAT) as the USB's rekordbox library names it, only inside the USB's PIONEER
    folder; "" for anything else."""
    if not anlz or not anlz.startswith("/") or "\x00" in anlz or not anlz.upper().endswith(".DAT"):
        return ""
    real, top = os.path.realpath(usb + anlz), os.path.realpath(os.path.join(usb, "PIONEER")).rstrip("/")
    return usb + anlz if real.startswith(top + "/") and real.upper().endswith(".DAT") else ""


def ident(usb):
    """This stick, as the records that are kept per stick know it (usbcopy.ident: its note in The Crate's folder,
    not its name, so another stick with the same name is another stick)."""
    import usbcopy
    return usbcopy.ident(place.folder(usb))


def qkey(usb, key):
    return ident(usb) + "\n" + key


def running(app):
    return any(subprocess.run(["/usr/bin/pgrep", "-x", n], capture_output=True).returncode == 0 for n in APPS[app])


def jload(path, empty=None):
    try:
        with open(path) as f:
            v = json.load(f)
        return v if isinstance(v, type(empty if empty is not None else {})) else (empty if empty is not None else {})
    except (OSError, ValueError):
        return empty if empty is not None else {}


def jsave(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def stick(usb):
    return os.path.basename(os.path.normpath(usb))


# ---- the index ---------------------------------------------------------------------------------------------------

def walk(usb):
    """{key: size} for every song file on the USB outside its libraries and The Crate's own folder."""
    crate = os.path.realpath(place.folder(usb))
    out = {}
    for root, dirs, files in os.walk(usb):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (root == usb and d.lower() in SKIP)
                         and os.path.realpath(os.path.join(root, d)) != crate)
        for f in files:
            if f.startswith(".") or os.path.splitext(f)[1].lower() not in AUDIO:
                continue
            p = os.path.join(root, f)
            try:
                out[nfc(os.path.relpath(p, usb).replace(os.sep, "/"))] = os.path.getsize(p)
            except OSError:
                pass
    return out


def rb_rows(usb):
    """{key: row} from the USB's rekordbox library (exportLibrary.db); {} without one."""
    db = cues.usb_db(usb)
    if not os.path.isfile(db):
        return {}
    import rekordbox_usb
    from sqlalchemy import text
    lib = rekordbox_usb.opened(db)
    try:
        rows = lib.session.execute(text(
            "SELECT c.content_id, c.path, c.title, a.name, c.bpmx100, c.length, c.analysisDataFilePath, c.fileSize "
            "FROM content c LEFT JOIN artist a ON a.artist_id = c.artist_id_artist")).fetchall()
    finally:
        lib.close()
    return {nfc(p).lstrip("/"): {"id": i, "title": t, "artist": a, "bpm": (b or 0) / 100, "secs": n,
                                 "anlz": z or "", "size": s} for i, p, t, a, b, n, z, s in rows if p}


def engine_rows(usb):
    """{key: row} from Engine DJ's library on the USB; {} without one (or another version of it)."""
    db = cues.engine_db(usb)
    if not os.path.isfile(db):
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    try:
        info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
        if not info or info[0] != 3:
            return {}
        out = {}
        for i, p, t, a, b, n in con.execute("SELECT id, path, title, artist, bpmAnalyzed, length FROM Track"):
            k = os.path.normpath(os.path.join("Engine Library", p or "")).replace(os.sep, "/")
            if p and not k.startswith("../"):
                out[nfc(k)] = {"id": i, "title": t, "artist": a, "bpm": b or 0, "secs": n}
        return out
    finally:
        con.close()


def serato_keys(usb):
    """The songs Serato's crates on the USB list (their paths there are from the drive's top)."""
    import serato
    sub, out = os.path.join(usb, "_Serato_", "Subcrates"), set()
    try:
        names = os.listdir(sub)
    except OSError:
        return out
    for n in names:
        if n.endswith(".crate") and not n.startswith("."):
            try:
                with open(os.path.join(sub, n), "rb") as f:
                    out |= {nfc(t).lstrip("/") for t in serato.tracks(f.read())}
            except (OSError, ValueError, struct.error):
                pass
    return out


def mac_files(mac_db=None):
    """{(file name, size): FolderPath} for rekordbox on this Mac; {} when there is none."""
    try:
        db = cues.mac_open(mac_db)
    except Exception:
        return {}
    from sqlalchemy import text
    try:
        rows = db.session.execute(text("SELECT FileNameL, FileSize, FolderPath FROM djmdContent "
                                       "WHERE rb_local_deleted = 0")).fetchall()
    finally:
        db.close()
    return {(nfc(n), s): p for n, s, p in rows if n and s}


def stamps(usb):
    """When each library on the stick last changed (the index is made again when one did)."""
    out = {}
    for p in (cues.usb_db(usb), cues.engine_db(usb), os.path.join(usb, "_Serato_", "Subcrates"), usb):
        try:
            out[p] = os.path.getmtime(p)
        except OSError:
            out[p] = 0
    return out


def index(job):
    usb, dir = job["usb"], job["dir"]
    cache = os.path.join(dir, CACHE)
    old = jload(cache)
    now = {k: v for k, v in stamps(usb).items()}
    if not job.get("fresh") and old.get("usb") == usb and old.get("stamps") == {k: v for k, v in now.items()} \
            and time.time() - old.get("at", 0) < FRESH:
        return old
    files = walk(usb)
    problems = []
    try:
        rb = rb_rows(usb)
    except Exception as e:
        rb = {}
        problems.append(f"the USB's rekordbox library couldn't be read: {e}")
    try:
        en = engine_rows(usb)
    except sqlite3.Error as e:
        en = {}
        problems.append(f"Engine DJ's library on the USB couldn't be read: {e}")
    se = serato_keys(usb)
    mac = mac_files(job.get("master"))
    songs = []
    for key, size in sorted(files.items()):
        r, e = rb.get(key) or {}, en.get(key) or {}
        name = os.path.basename(key)
        title = r.get("title") or e.get("title") or os.path.splitext(name)[0]
        libs = [n for n, h in (("rekordbox", r), ("engine", e), ("serato", key in se)) if h]
        songs.append({"f": "usb:" + key, "title": title, "artist": r.get("artist") or e.get("artist") or "",
                      "file": name, "bpm": round(r.get("bpm") or e.get("bpm") or 0, 2),
                      "secs": r.get("secs") or e.get("secs") or 0, "libs": libs, "mac": (nfc(name), size) in mac})
    out = {"usb": usb, "at": time.time(), "stamps": now, "songs": songs, "problems": problems}
    jsave(cache, out)
    return out


# ---- one song, as each place holds it ----------------------------------------------------------------------------

def clock(dir, usb, key, path, ext):
    """Seconds Engine DJ's clock runs behind rekordbox's for an MP3 (mp3clock.py, against rekordbox's own waveform
    of it on the USB); None when it couldn't be timed exactly (its cues then stay off Engine DJ). Kept per file."""
    import mp3clock
    data = jload(os.path.join(dir, CLOCKS))
    st = os.stat(path)
    k = qkey(usb, key)
    h = data.get(k)
    if h and h.get("size") == st.st_size and h.get("mtime") == st.st_mtime and (h.get("ext") == ext or not ext):
        return h.get("off")
    if not ext or not os.path.isfile(ext):
        return None
    try:
        head = mp3clock.header(path)
        d, res, r = mp3clock.measure(path, ext, head)
        off = d / head["rate"] if abs(res) <= mp3clock.TOL and r >= mp3clock.MIN_R else None
    except Exception:
        off = None
    data[k] = {"size": st.st_size, "mtime": st.st_mtime, "ext": ext, "off": off}
    jsave(os.path.join(dir, CLOCKS), data)
    return off


def timed(job):
    """True when this song's clock (clock()) is kept already for the file as it is."""
    key = nfc(str(job.get("key") or "")).strip("/")
    h = jload(os.path.join(job["dir"], CLOCKS)).get(qkey(job["usb"], key))
    try:
        st = os.stat(os.path.join(job["usb"], key))
    except OSError:
        return True
    return bool(h) and h.get("size") == st.st_size and h.get("mtime") == st.st_mtime


class Song:
    """One USB song: what every place holds ({place: {"cues", "grid": (bpm, ms) or None, "time", ...}}), all on
    rekordbox's clock."""

    def __init__(self, job):
        import beats
        self.job, self.usb, self.dir = job, job["usb"], job["dir"]
        self.key = nfc(str(job.get("key") or "")).strip("/")
        self.path = key_ok(self.usb, self.key)
        if not self.path:
            raise LookupError("That song isn't on the USB any more.")
        # (as it was always read here, 0 behind a big cover: nothing notes which of these files already have a pad or
        # a grid set by it, so it never changes: cues.held_elsewhere's rule for a song it can't tell about)
        self.lead = beats.lead(self.path, far=False)
        self.places, self.notes, self.lib, self.mac = {}, [], None, None
        cues.CLOCK.pop(self.key, None)
        self.read_rekordbox()
        self.read_mac()
        self.read_engine()
        self.read_serato()

    # rekordbox on the USB: its cue table and the song's analysis files
    def read_rekordbox(self):
        from sqlalchemy import text
        db = cues.usb_db(self.usb)
        if not os.path.isfile(db):
            return
        import rekordbox_usb
        try:
            self.lib = rekordbox_usb.opened(db)
            q = lambda sql, **p: self.lib.session.execute(text(sql), p).fetchall()
            row = [r for r in q("SELECT content_id, path, analysisDataFilePath FROM content WHERE fileName = :n",
                                n=os.path.basename(self.key)) if nfc(r[1]).lstrip("/") == self.key]
        except Exception as e:
            self.notes.append(f"The USB's rekordbox library couldn't be read ({e}).")
            return
        if not row:
            return
        cid, _, anlz = row[0]
        h = {"id": cid, "anlz": anlz or "", "cues": {}, "rows": {}}
        for cue_id, kind, index, comment, inu, outu in q(
                "SELECT cue_id, kind, colorTableIndex, cueComment, inUsec, outUsec FROM cue WHERE content_id = :c "
                "ORDER BY cue_id", c=cid):
            if inu is None:
                continue
            k, v = cues.rb_cue(kind, round(inu / 1000), round(outu / 1000) if outu and outu > 0 else None,
                               comment, None, index)
            if k:
                h["cues"][k], h["rows"][k] = cues.project("usbdb", k, v, ""), cue_id
        dat = anlz_at(self.usb, anlz)
        a = cues.anlz_read(self.usb, {self.key: {"anlz": anlz}}).get(self.key) if dat else None
        grid, when = None, 0.0
        if dat and os.path.isfile(dat):
            import gridedit
            with open(dat, "rb") as f:
                grid = gridedit.pqtz_of(f.read())
            when = os.path.getmtime(dat)
        h.update(grid=grid, time=(a or {}).get("time", when), dat=dat)
        self.places["usbdb"] = h
        if a:
            self.places["usbanlz"] = {"files": a["files"], "cues": a["cues"], "grid": grid, "time": a["time"],
                                      "dat": dat}

    # rekordbox on this Mac, when it has the same file (its name and size)
    def read_mac(self):
        from sqlalchemy import text
        try:
            db = cues.mac_open(self.job.get("master"))
        except Exception:
            return
        size = os.path.getsize(self.path)
        try:
            rows = db.session.execute(text("SELECT FolderPath FROM djmdContent WHERE FileNameL = :n AND FileSize = :s "
                                           "AND rb_local_deleted = 0"), {"n": os.path.basename(self.key), "s": size}
                                      ).fetchall()
            folder = rows[0][0] if len(rows) == 1 else None  # (none, or two copies there: which is meant isn't sure)
            h = folder and cues.mac_read(db, os.path.dirname(folder), [os.path.basename(folder)]
                                         ).get(os.path.basename(folder))
        except Exception as e:
            self.notes.append(f"rekordbox's library on this Mac couldn't be read ({e}).")
            h = None
        if not h:
            db.close()
            return
        self.mac = db
        dat = cues.analyses(type("M", (), {"file": cues.mac_file(db, self.job.get("master")),
                                           "have": {"x": h}})).get("x", "")
        grid, when = None, max(h["times"].values() or [0])
        if dat and os.path.isfile(dat):
            import gridedit
            with open(dat, "rb") as f:
                grid = gridedit.pqtz_of(f.read())
            when = max(when, os.path.getmtime(dat))
        self.places["mac"] = dict(h, grid=grid, time=when, dat=dat, file=cues.mac_file(db, self.job.get("master")))

    # Engine DJ on the USB
    def read_engine(self):
        import engine, gridedit
        db = cues.engine_db(self.usb)
        if not os.path.isfile(db):
            return
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
        try:
            info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
            if not info or info[0] != 3:
                return
            want = nfc("../" + self.key)
            row = [r for r in con.execute(
                "SELECT t.id, t.path, t.isAnalyzed, t.lastEditTime, p.trackData, p.quickCues, p.loops, p.beatData "
                "FROM Track t LEFT JOIN PerformanceData p ON p.trackId = t.id WHERE t.filename = ?",
                (os.path.basename(self.key),)) if nfc(r[1]) == want]
        except sqlite3.Error as e:
            self.notes.append(f"Engine DJ's library on the USB couldn't be read ({e}).")
            return
        finally:
            con.close()
        if not row:
            return
        tid, _, done, edited, td, qc, lp, beat = row[0]
        rate = struct.unpack(">d", cues.unz(td)[:8])[0] if done and td else 0
        if not rate:
            self.places["engine"] = {"id": tid, "rate": 0, "waiting": True, "cues": {}, "grid": None, "time": 0}
            return
        if os.path.splitext(self.key)[1].lower() in cues.NOT_ENGINE:
            ext = (self.places.get("usbanlz") or {}).get("dat", "")
            off = clock(self.dir, self.usb, self.key, self.path, ext[:-3] + "EXT" if ext else "")
            if off is None:
                self.places["engine"] = {"id": tid, "rate": rate, "apart": True, "cues": {}, "grid": None,
                                         "time": 0}
                self.notes.append("Its cues stay off Engine DJ: its start there couldn't be timed exactly against "
                                  "rekordbox's.")
                return
            cues.CLOCK[self.key] = off
        off = cues.CLOCK.get(self.key, 0.0)
        got = engine.beat_read(beat) if beat else None
        goff = gridedit.engine_off(self.key, self.lead, cues.CLOCK)
        grid = gridedit.norm(round(got[0], 2), (got[1] + goff) * 1000) if got else None
        samples = struct.unpack(">dd", zlib.decompress(beat[4:])[:16])[1] if beat else 0
        self.places["engine"] = {"id": tid, "rate": rate, "qc": qc, "lp": lp, "off": off, "beat": bool(beat),
                                 "samples": samples, "cues": cues.engine_cues(qc, lp, rate, self.key), "grid": grid,
                                 "time": float(edited or 0)}

    # Serato: its tags in the song file (only once Serato has read the song)
    def read_serato(self):
        import serato
        try:
            if not serato.tagged(self.path):
                return
            have, g = serato.cues(self.path) or {}, serato.grid(self.path)
        except Exception as e:
            self.notes.append(f"Serato's tag in the file couldn't be read ({e}).")
            return
        off = self.serato_off()
        out = {}
        for pad, v in have.items():
            if 0 <= pad < 8:
                k = f"hot:{cues.LETTERS[pad]}"
                out[k] = cues.project("serato", k, dict(v, ms=int(round(v["ms"] + off * 1000))), self.key)
        import gridedit
        grid = gridedit.norm(round(g[0], 2), (g[1] + off) * 1000) if g else None
        self.places["serato"] = {"cues": out, "grid": grid, "time": os.path.getmtime(self.path)}

    def serato_off(self):
        import beats
        return self.lead - beats.ENGINE_MP3 if self.lead else 0.0

    def close(self):
        for db in (self.lib, self.mac):
            try:
                db and db.close()
            except Exception:
                pass

    # ---- what the page shows
    def truth(self):
        """(the place whose cues count, its cues, the place whose grid counts, the grid, places that differ)."""
        have = {p: h for p, h in self.places.items() if not h.get("waiting") and not h.get("apart")}
        order = lambda p: (-(have[p].get("time") or 0), PLACES.index(p))
        withcues = sorted((p for p in have if have[p]["cues"]), key=order)
        src = withcues[0] if withcues else (sorted(have, key=order) or [None])[0]
        truth = dict(have[src]["cues"]) if src else {}
        grids = sorted((p for p in have if have[p].get("grid")), key=order)
        gsrc = grids[0] if grids else None
        grid = have[gsrc]["grid"] if gsrc else None
        differ = [p for p, h in have.items()
                  if not self.agrees(p, truth) or (grid and h.get("grid") and not gridsame(grid, h["grid"]))]
        return src, truth, gsrc, grid, differ

    def agrees(self, p, cs):
        """True when the place holds these cues ({key: cue} on rekordbox's clock), as far as it can hold them."""
        want = {k: v for k, v in ((k, cues.project(p if p != "serato" else "usbdb", k, v, self.key))
                                  for k, v in cs.items()) if v}
        if p == "serato":
            want = {k: v for k, v in want.items() if k.startswith("hot:")}
        if p == "engine":
            want = {k: v for k, v in want.items() if k.startswith("hot:") or "end" in v}
        return close({k: same(v) for k, v in want.items()},
                     {k: same(v) for k, v in self.places[p]["cues"].items() if v})


def same(v):
    """A cue as two places can both hold it, to compare: its time, end and name (colours differ by palette)."""
    return (v["ms"], v.get("end"), (v.get("name") or "").strip())


def close(a, b):
    """The same cues, each within 2 ms (each place rounds its own way)."""
    ka = sorted(a.items(), key=lambda kv: (kv[0][:4], kv[1][0]))
    kb = sorted(b.items(), key=lambda kv: (kv[0][:4], kv[1][0]))
    if len(ka) != len(kb):
        return False
    for (k1, v1), (k2, v2) in zip(ka, kb):
        if k1[:4] != k2[:4] or (k1.startswith("hot:") and k1 != k2) or abs(v1[0] - v2[0]) > 2:
            return False
        if (v1[1] is None) != (v2[1] is None) or (v1[1] is not None and abs(v1[1] - v2[1]) > 2):
            return False
        if v1[2] and v2[2] and v1[2] != v2[2]:
            return False
    return True


def gridsame(a, b):
    """Two grids that put the beats in the same place (within 0.01 BPM and 2 ms of a beat)."""
    if abs(a[0] - b[0]) > 0.01:
        return False
    P = 60000.0 / a[0]
    d = (a[1] - b[1]) % P
    return min(d, P - d) <= 2


def song(job):
    s = Song(job)
    try:
        src, truth, gsrc, grid, differ = s.truth()
        q = load_edits(job["dir"]).get(qkey(s.usb, s.key))
        if q:  # (your edit not yet in every place: shown as you left it)
            truth = q["want"] if q.get("want") is not None else truth
            grid = q.get("grid") or grid
        notes = list(s.notes)
        if q and q.get("tries"):
            notes.append("Your last change couldn't be written into " + " and ".join(
                WORDS.get(p, p) for p in sorted(q["tries"])) + " yet; it is tried again (dj.log says why).")
        if (s.places.get("engine") or {}).get("waiting"):
            notes.append("Engine DJ hasn't analysed this song yet: its cues go there once it has (load it on a deck "
                         "or in Engine DJ once).")
        if differ:
            names = list(dict.fromkeys(WORDS[p] for p in differ))
            notes.append(("These cues differ in " + (", ".join(names[:-1]) + " and " if len(names) > 1 else "")
                          + names[-1] + "; showing the newest" + (" (" + WORDS[src] + ")" if src else "")
                          + ". Save puts them in all of them."))
        return {"key": s.key, "cues": truth, "grid": list(grid) if grid else None, "lead": s.lead,
                "from": src, "gridFrom": gsrc, "places": sorted(s.places), "differ": differ, "notes": notes,
                "waiting": bool(q), "rekordboxOpen": running("rekordbox")}
    finally:
        s.close()


# ---- saving ------------------------------------------------------------------------------------------------------

def load_edits(dir):
    return jload(os.path.join(dir, EDITS))


def diff(base, want):
    """{key: cue or None}: what the edit changed (a pad set, moved or emptied; a memory cue or loop added or taken
    off). Pads you left alone are not touched in any place."""
    out = {k: v for k, v in want.items() if cues.clean(v) != cues.clean(base.get(k))}
    out.update({k: None for k in base if k not in want})
    return out


def placed(h, writes, place_, key):
    """The edit as one place takes it: keys matched to its own (a memory cue within 2 ms is the same one), cues it
    can't hold left out."""
    out = {}
    for k, v in writes.items():
        mine = k
        if k.startswith("mem:"):
            ms = int(k[4:])
            near = [m for m in h["cues"] if m.startswith("mem:") and abs(int(m[4:]) - ms) <= 2]
            mine = near[0] if near else k
        if v is None:
            if mine in h["cues"]:
                out[mine] = None
            continue
        pv = cues.project(place_ if place_ != "serato" else "usbdb", k, v, key)
        if pv is None or (place_ == "serato" and not k.startswith("hot:")):
            continue
        if mine != k:  # (moved: the old one off, the new one on)
            out[mine] = None
        out[k] = pv
    return out


def gate(s):
    """{place: why it waits} for the places that can't be written now."""
    out = {}
    rb_open = running("rekordbox")
    for p in ("usbanlz", "usbdb", "mac"):
        if p in s.places and rb_open:
            out[p] = "rekordbox is open"
    e = s.places.get("engine")
    if e and not e.get("apart"):
        if e.get("waiting"):
            out["engine"] = "Engine DJ hasn't analysed it yet"
        elif running("engine"):
            out["engine"] = "Engine DJ is open"
    if "serato" in s.places and running("serato"):
        out["serato"] = "Serato is open"
    return out


def write_rekordbox_usb(s, writes, grid, backups):
    """The USB's rekordbox library and the song's analysis files, together; all put back if any part fails."""
    import gridedit, rekordbox_usb
    from sqlalchemy import text
    h, a = s.places["usbdb"], s.places.get("usbanlz")
    dat = h.get("dat") or ""
    files = [f for f in (gridedit._parts(dat) if dat else []) if os.path.isfile(f)]
    was = {}
    for f in files:
        with open(f, "rb") as fh:
            was[f] = fh.read()
    if files:
        cues.anlz_backup(s.usb, files, backups, "edit")
    db = cues.usb_db(s.usb)
    saved = rekordbox_usb.backup(db, backups, stick(s.usb))
    try:
        both = set(writes) <= {"usbdb", "usbanlz"} and bool(writes)
        mine = placed(h, writes["usbdb"] if both else writes, "usbdb", s.key)
        if mine:
            cues.usbdb_write(s.lib, {s.key: h}, {s.key: mine})
        theirs = placed(a, writes["usbanlz"] if both else writes, "usbanlz", s.key) if a else {}
        if a and (theirs or grid):
            whole = dict(a["cues"])
            for k, v in theirs.items():
                if v is None:
                    whole.pop(k, None)
                else:
                    whole[k] = v
            if theirs:
                for f in a["files"]:
                    if f not in was:
                        with open(f, "rb") as fh:
                            was[f] = fh.read()
                    new = cues.anlz_apply(was[f], whole, f.endswith(".EXT"), cues.dat_alone(a["files"]))
                    if new != was[f]:
                        with open(f + ".crate-tmp", "wb") as fh:
                            fh.write(new)
                        os.replace(f + ".crate-tmp", f)
            if grid:
                e = {"bpm": grid[0], "ms": grid[1]}
                gridedit.regrid_files(dat, gridedit.rb_grid(e, {"lead": s.lead}, gridedit._secs(dat)))
                with open(dat, "rb") as fh:
                    got = gridedit.pqtz_of(fh.read())
                if not got or not gridsame(got, (grid[0], grid[1])):
                    raise RuntimeError("the beat grid didn't read back the same from the analysis file")
        if grid:
            s.lib.session.execute(text("UPDATE content SET bpmx100 = :b WHERE content_id = :i"),
                                  {"b": int(round(grid[0] * 100)), "i": h["id"]})
        s.lib.session.commit()
        s.lib.session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        if s.lib.session.execute(text("PRAGMA integrity_check")).scalar() != "ok":
            raise RuntimeError("the USB's rekordbox library didn't pass its check after the change")
    except Exception:
        try:
            s.lib.session.rollback()
        finally:
            s.lib.close()
            s.lib = None
        for f, data in was.items():
            with open(f, "wb") as fh:
                fh.write(data)
        rekordbox_usb.restore(saved, db)  # (last: a missing copy stops it without undoing the rest)
        raise
    finally:
        for f in files:
            try:
                os.remove(os.path.join(os.path.dirname(f), "._" + os.path.basename(f)))
            except OSError:
                pass


def write_mac(s, writes, grid, backups):
    """rekordbox on this Mac (the same file there): its cue rows, its tempo and analysis file's grid."""
    import gridedit, rekordbox
    from sqlalchemy import text
    h, db = s.places["mac"], s.mac
    run = lambda sql, **p: db.session.execute(text(sql), p)
    run("PRAGMA wal_checkpoint(TRUNCATE)")
    rekordbox.backup(h["file"], backups)
    files = gridedit._parts(h["dat"]) if grid and h.get("dat") else []
    if files:
        cues.anlz_backup(os.path.dirname(files[0]), files, backups, "edit-mac")
    was = {}
    for f in files:
        with open(f, "rb") as fh:
            was[f] = fh.read()
    try:  # (the analysis file first, then the library: a problem in either puts both back)
        if files:
            gridedit.regrid_files(h["dat"], gridedit.rb_grid({"bpm": grid[0], "ms": grid[1]}, {"lead": s.lead},
                                                             gridedit._secs(h["dat"])))
        mine = placed(h, writes, "mac", s.key)
        if mine:
            cues.mac_write(db, {s.key: h}, {s.key: mine})
        if grid:
            usn = (run("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'").scalar() or 0) + 1
            now = cues.stamp()
            run("UPDATE djmdContent SET BPM = :b, updated_at = :t, rb_local_usn = :u WHERE ID = :i",
                b=int(round(grid[0] * 100)), t=now, u=usn, i=h["id"])
            run("UPDATE agentRegistry SET int_1 = :u, updated_at = :t WHERE registry_id = 'localUpdateCount'",
                u=usn, t=now)
        db.session.commit()
    except Exception:
        try:
            db.session.rollback()
        finally:
            for f, data in was.items():
                with open(f, "wb") as fh:
                    fh.write(data)
        raise


def write_engine(s, writes, grid, backups):
    """Engine DJ on the USB: the song's quickCues and loops, and its beatData; all in one change, checked after."""
    import engine, gridedit
    import engineseen
    h = s.places["engine"]
    db = cues.engine_db(s.usb)
    saved = engine.backup(db, backups, stick(s.usb))
    engineseen.note(s.dir, s.usb)  # (the deck's own edits, up to now: this write is The Crate's, ours() below)
    con = sqlite3.connect(db, timeout=20, isolation_level=None)
    full = []
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute("SELECT quickCues, loops, beatData FROM PerformanceData WHERE trackId = ?",
                              (h["id"],)).fetchone()
            if not row or (row[0], row[1]) != (h["qc"], h["lp"]):  # (changed since it was read: read again next)
                raise RuntimeError("Engine DJ's library changed while saving; try again")
            mine = placed(h, writes, "engine", s.key)
            if mine:
                qc, lp, full = cues.engine_apply(h["qc"], h["lp"], h["rate"], mine, h["off"])
                if (qc, lp) != (h["qc"], h["lp"]):
                    con.execute("UPDATE PerformanceData SET quickCues = ?, loops = ? WHERE trackId = ?",
                                (qc, lp, h["id"]))
            if grid and h.get("beat") and h.get("samples"):
                off = gridedit.engine_off(s.key, s.lead, cues.CLOCK)
                g = {"bpm": grid[0], "first": grid[1] / 1000.0 - off - gridedit.LATE, "bar": 0, "lead": 0.0,
                     "secs": h["samples"] / h["rate"]}
                blob = engine.pack(engine.beat_blob(g, h["rate"], h["samples"])[0])
                got = engine.beat_read(blob)
                if not got or not gridsame(gridedit.norm(round(got[0], 2), (got[1] + off) * 1000), tuple(grid)):
                    raise RuntimeError("the beat grid didn't read back the same for Engine DJ")
                con.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = ?", (blob, h["id"]))
                con.execute("UPDATE Track SET bpm = ?, bpmAnalyzed = ? WHERE id = ?",
                            (int(round(grid[0])), float(grid[0]), h["id"]))
        except Exception:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        engine.restore(saved, db)
        raise RuntimeError("Engine DJ's library didn't pass its check after the change; put back as it was")
    engineseen.ours(s.dir, s.usb, [h["id"]])  # (The Crate's own: never a deck's edit)
    try:
        os.remove(os.path.join(os.path.dirname(db), "._m.db"))
    except OSError:
        pass
    return full


def write_serato(s, writes, grid, backups):
    """Serato's cue and grid tags in the song file, in the tag's spare room only (the file's size kept); the file
    is copied to the backups first."""
    import serato, seratoswap
    off = s.serato_off()
    mine = placed(s.places["serato"], writes, "serato", s.key)
    pads = {cues.LETTERS.index(k[4:]): (None if v is None else {"ms": max(0, int(round(v["ms"] - off * 1000))),
                                                               "name": v.get("name") or "",
                                                               "color": v.get("color") or "#cc0000"})
            for k, v in mine.items() if k.startswith("hot:")}
    if not pads and not grid:
        return
    out = os.path.join(backups, f"serato-file-{stick(s.usb)}-{time.strftime('%Y%m%d-%H%M%S')}")
    n = 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(backups, f"serato-file-{stick(s.usb)}-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
    os.makedirs(out)
    shutil.copy2(s.path, os.path.join(out, os.path.basename(s.path)))
    mine_b = sorted(f for f in os.listdir(backups) if f.startswith(f"serato-file-{stick(s.usb)}-"))
    for old in mine_b[:-20]:
        shutil.rmtree(os.path.join(backups, old), ignore_errors=True)
    def change(tmp):
        if pads:
            serato.add_cues(tmp, pads, same_size=True, replace=True)
        if grid:
            serato.set_grid(tmp, grid[0], grid[1] / 1000.0 - off, same_size=True)
    seratoswap.write(s.path, change)  # (a copy swapped in whole: its size kept, its time moved on)


WRITERS = (("usbdb", write_rekordbox_usb), ("mac", write_mac), ("engine", write_engine), ("serato", write_serato))


def full(h, want):
    """{key: cue or None}: what makes a place that held other cues hold exactly these (a memory cue within 2 ms
    of one kept is the same one)."""
    out = dict(want)
    mems = [int(k[4:]) for k in want if k.startswith("mem:")]
    for k in h["cues"]:
        if k in want or (k.startswith("mem:") and any(abs(int(k[4:]) - m) <= 2 for m in mems)):
            continue
        out[k] = None
    return out


def holds(s, p, k, v):
    """True when the place holds cue v (None: nothing) at key k, as far as it can hold it (a memory cue within 2 ms
    is the same one; a cue it can't keep at all counts as held)."""
    have = s.places[p]["cues"]
    if k.startswith("mem:"):
        ms = int(k[4:])
        near = [m for m in have if m.startswith("mem:") and have[m] and abs(int(m[4:]) - ms) <= 2]
        at = near[0] if near else None
    else:
        at = k if have.get(k) else None
    if v is None:
        return at is None
    one = {k: v}
    want = {x: y for x, y in ((x, cues.project(p if p != "serato" else "usbdb", x, y, s.key)) for x, y in one.items())
            if y}
    if p == "serato":
        want = {x: y for x, y in want.items() if x.startswith("hot:")}
    if p == "engine":
        want = {x: y for x, y in want.items() if x.startswith("hot:") or "end" in y}
    if not want:
        return True
    return at is not None and close({x: same(y) for x, y in want.items()}, {at: same(have[at])})


_libs = {}  # {rekordbox's library: when it had changed as this run first looked, before anything this run writes}


def lib_time(file):
    """When rekordbox's library on this Mac last changed, its -wal too (as this run found it)."""
    if file and file not in _libs:
        _libs[file] = max([os.path.getmtime(f) for f in (file, file + "-wal") if os.path.isfile(f)] or [0])
    return _libs.get(file, 0)


def edit_for(s, p, base, want, loaded, saved):
    """{key: cue or None}: what one place takes. Unchanged since the page read it (its time not after loaded): it is
    made to hold what you saved, so every library agrees. Changed after that but before your Save: only what you
    changed. Changed after your Save (an edit kept while an app was open, then a cue set on a deck): only what you
    changed where it still holds what you started from; its own newer edits stay."""
    t = s.places[p].get("time") or 0
    if p == "mac" and saved is not None and lib_time(s.places[p].get("file")) > saved:
        # a cue taken out there leaves no time on the song, only on the library: missing now and rekordbox saved since
        # your Save, so it may be one you took out after it. It stays out; the rest of what you changed goes in
        return {k: v for k, v in (diff(base, want) if t > (loaded or 0) or s.agrees(p, base) else
                                  full(s.places[p], want)).items()
                if (holds(s, p, k, base.get(k)) if t > saved or base.get(k) else True)}
    if t <= (loaded or 0):
        return diff(base, want) if s.agrees(p, base) else full(s.places[p], want)
    if saved is None or t <= saved:
        return diff(base, want)
    return {k: v for k, v in diff(base, want).items() if holds(s, p, k, base.get(k))}


def grid_for(s, p, grid, gbase, saved):
    """The grid one place takes: none when it was set there after your Save (its own newer grid stays)."""
    if not grid or saved is None:
        return grid
    h = s.places[p]
    if (h.get("time") or 0) <= saved:
        return grid
    g = h.get("grid")
    same_ = (g is None and gbase is None) or (g is not None and gbase is not None and gridsame(g, gbase))
    return grid if same_ else None


def apply(job, base, want, grid, only=None, loaded=0, saved=None, gbase=None, seen=None):
    """Writes one song's edit into each place that can take it now ({place: "ok" | why it waits | the problem}).
    loaded: when the page read the song; saved: when you saved it (a kept edit, at flush); see edit_for. seen gets
    the grid the page showed (kept with an edit that waits)."""
    import usb_ask, usbroles
    if not usbroles.guard(job["dir"], job["usb"], "The Cue Editor", role="main"):  # (by its id: never a stick
        return {"*": "plug in your main USB"}  # that only has its name)
    if not usb_ask.ready(job["dir"], job["usb"]):
        return {"*": "say Go ahead for this USB first"}
    if os.path.splitext(str(job.get("key") or ""))[1].lower() in cues.NOT_ENGINE and not timed(job):
        Song(job).close()  # (an MP3's clock against Engine DJ's is timed here, before the lock: it takes a while)
    lock = open(os.path.join(job["dir"], ".dj.lock"), "a")
    try:  # (a deck run holds it for its whole run: the edit then waits for the next minute, not the page)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy = None
    except OSError:
        busy = "The Crate is writing the decks' libraries"
    try:
        s = Song(job)
        out = {}
        try:
            if seen is not None:
                seen["grid"] = s.truth()[3]
            later = gate(s)
            for p, fn in WRITERS:
                if p not in s.places or (only is not None and p not in only):
                    continue
                if p == "engine" and s.places[p].get("apart"):
                    continue
                if busy or p in later or (p == "usbdb" and "usbanlz" in later):
                    out[p] = busy or later.get(p) or later["usbanlz"]
                    continue
                if want is None:
                    writes = {}
                elif p == "usbdb" and "usbanlz" in s.places:  # (one library, two records: each its own way)
                    writes = {q: edit_for(s, q, base, want, loaded, saved) for q in ("usbdb", "usbanlz")}
                else:
                    writes = edit_for(s, p, base, want, loaded, saved)
                g = grid_for(s, p, grid, gbase, saved)
                if not g and not any(writes.values() if p == "usbdb" and "usbanlz" in s.places else [writes]):
                    out[p] = "ok"
                    continue
                try:
                    got = fn(s, writes, g, job["backups"])
                    out[p] = "ok" + (" (" + ", ".join(got) + " had no free place)" if got else "")
                except Exception as e:
                    out[p] = f"problem: {e}"
        finally:
            s.close()
    finally:
        lock.close()
    return out


TRIES = 5  # (a place whose write keeps failing: tried at this many flushes, then the edit is given up, logged)


def keep(dir, usb, key, base, want, grid, places, loaded=0, gbase=None, tries=None):
    """The edit kept for the places that wait (places empty: nothing waits any more). A later edit to the same song
    keeps the first one's base (what those places still hold) and takes the newer cues and grid."""
    path = os.path.join(dir, EDITS)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_edits(dir)
        k = qkey(usb, key)
        e = data.get(k)
        if places:
            e = e or {"base": base, "want": None, "grid": None, "places": [], "loaded": loaded, "gbase": gbase}
            if want is not None:
                if e.get("want") is None:
                    e["base"], e["loaded"] = base, loaded
                e["want"] = want
            if grid and not e.get("grid"):
                e["gbase"] = gbase
            e["grid"] = grid or e.get("grid")
            e["places"] = sorted(set(e["places"]) | set(places))
            e["tries"] = dict(e.get("tries") or {}, **(tries or {}))
            e.update(at=time.time(), saved=time.time(), stick=ident(usb), key=key,
                     size=os.path.getsize(os.path.join(usb, key)))
            data[k] = e
        else:
            data.pop(k, None)
        jsave(path, data)
    count(dir)


def count(dir):
    import waiting
    data = load_edits(dir)
    n = sum(1 for e in data.values() if set(e.get("places") or []) & {"usbdb", "usbanlz", "mac"})
    waiting.put(dir, "usb-edits", n)


def settled(res):
    return [p for p, r in res.items() if r.startswith("ok")]


def save(job):
    """One song's edit from the Cue Editor: {"base", "want"} ({key: cue} as the page loaded them and as you left
    them) and/or "grid" [bpm, ms on rekordbox's clock]; "loaded": when the page read the song."""
    base = {k: cues.clean(v) for k, v in (job.get("base") or {}).items() if cues.clean(v)}
    want = {k: cues.clean(v) for k, v in job["want"].items() if cues.clean(v)} if "want" in job else None
    grid = job.get("grid")
    if grid is not None:
        grid = [round(float(grid[0]), 2), round(float(grid[1]), 2)]
        if not 20 <= grid[0] <= 400 or not -1000 <= grid[1] < 36000000:
            return {"ok": False, "error": "That beat grid is out of range."}
    if (want is None or want == base) and not grid:
        return {"ok": True, "places": {}}
    key = nfc(str(job.get("key") or "")).strip("/")
    loaded = float(job.get("loaded") or 0)
    old = load_edits(job["dir"]).get(qkey(job["usb"], key)) or {}
    seen = {}
    res = apply(job, base, want, grid, loaded=loaded, saved=time.time(), seen=seen)
    if "*" in res:
        return {"ok": False, "error": res["*"][:1].upper() + res["*"][1:] + "."}
    if old:  # (a kept edit: places that still wait hold its base, not what the page showed)
        done = set(settled(res))
        rest = sorted(p for p in (old.get("places") or []) if p not in done)
        keep(job["dir"], job["usb"], key, None, None, None, [])
        if rest:
            keep(job["dir"], job["usb"], key, old.get("base") or {}, old.get("want"), old.get("grid"), rest,
                 old.get("loaded") or 0, old.get("gbase"), old.get("tries"))
    wait = [p for p, r in res.items() if not r.startswith("ok") and not r.startswith("problem")]
    if wait:
        keep(job["dir"], job["usb"], key, base, want, grid, wait, loaded, seen.get("grid"))
    problems = {p: r for p, r in res.items() if r.startswith("problem")}
    return {"ok": not problems, "places": res,
            "error": "; ".join(f"{WORDS[p]}: {r[9:]}" for p, r in problems.items())}


def settle(dir, k, at, e, left, tries):
    """After a flush: the edit kept only for the places that still wait (or failed, until TRIES). An edit kept
    meanwhile (a newer change from the page) stays as it is: it goes to every place at the next flush."""
    path = os.path.join(dir, EDITS)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_edits(dir)
        if k in data and data[k].get("at") != at:
            return
        if left:
            data[k] = dict(e, places=sorted(left), tries=tries, at=time.time())
        else:
            data.pop(k, None)
        jsave(path, data)


def flush(job):
    """The edits kept, into the places that can take them now; what still waits stays. A place whose write fails
    keeps the edit for the next flush, TRIES times; every failure is in the answer's "problems" (app.py logs it)."""
    data = load_edits(job["dir"])
    me = ident(job["usb"])
    out, problems = {}, {}
    for k, e in list(data.items()):
        key = e.get("key")
        if e.get("stick") != me or not key:
            continue  # (another stick's edit, even one with this stick's name: kept for it)
        path = key_ok(job["usb"], key)
        if not path:
            continue  # (not on this stick now: kept, it may come back)
        if e.get("size") and os.path.getsize(path) != e["size"]:
            settle(job["dir"], k, e.get("at"), e, [], {})
            problems[key] = {"*": "the song's file changed on the USB since you saved; that edit was let go"}
            continue
        places = set(e.get("places") or [])
        if "usbanlz" in places:
            places.add("usbdb")
        only = None if "all" in places else places
        try:
            res = apply(dict(job, key=key), e.get("base") or {}, e.get("want"), e.get("grid"), only=only,
                        loaded=e.get("loaded") or 0, saved=e.get("saved") or e.get("at") or 0, gbase=e.get("gbase"))
        except LookupError:
            continue
        if "*" in res:
            break
        tries = dict(e.get("tries") or {})
        left, bad = [], {}
        for p, r in res.items():
            if only is not None and p not in only:
                continue
            if r.startswith("problem"):
                tries[p] = tries.get(p, 0) + 1
                bad[p] = r[9:] + ("" if tries[p] < TRIES else f" (tried {TRIES} times; that edit was let go)")
                if tries[p] < TRIES:
                    left.append(p)
            elif not r.startswith("ok"):
                left.append(p)
        settle(job["dir"], k, e.get("at"), e, left, {p: n for p, n in tries.items() if p in left})
        out[key] = res
        if bad:
            problems[key] = bad
    count(job["dir"])
    return {"done": out, "problems": problems}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    job = json.loads(sys.stdin.read() or "{}")
    try:
        res = {"index": index, "song": song, "save": save, "flush": flush}[cmd](job)
    except LookupError as e:
        res = {"ok": False, "error": str(e)}
    print(json.dumps(res, ensure_ascii=False))
