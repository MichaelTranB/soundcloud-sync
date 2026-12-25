"""The health check: is anything on the Mac or the USB broken? Every song is played through from start to end
(ffmpeg, to nowhere), every rekordbox analysis file (.DAT, .EXT, .2EX) on the USB and on this Mac is read the way
rekordbox reads it, every deck library passes its own check (rekordbox's exportLibrary.db and export.pdb, Engine
DJ's databases, Serato's crates, rekordbox's master.db on this Mac), every row in them points to a file that is
there, and no song sits on the USB twice. What The Crate can put right it does, backed up or to the Trash first,
never while rekordbox is open (analysis files aside: those it mends as the every-minute mend does) and only on a
USB you said Go ahead to: an analysis file rekordbox left broken, any song's on the USB and on this Mac while
rekordbox is closed (cues.anlz_mend: cues kept, every other part byte for byte), a song copy that no longer plays
when the other side's copy does (a copy The Crate made: same name and time; on the USB, also an older copy of
ours left behind when the Mac's was swapped for a good one: the USB's own file is played through, never the Mac's), a second copy of one of its own songs
no deck lists (none while a deck library can't be read). The rest is listed on the page (health.json); a step for
you only where nothing else can do it.

Run by dj.py after each run (detached, one at a time: .health.lock), in the analyser's Python. The deck runs'
lock is held only for each write, and whether rekordbox is open is asked again before each. A good result is kept
per file by size, time and inode (health-cache.json; a USB file is played again after 30 days), so a run only
reads what changed; a failure is always looked at again.

    python3 health.py <app folder> <music folder> [--read-only]"""
import contextlib, fcntl, json, os, re, shutil, sqlite3, struct, subprocess, sys, tempfile, threading, time, unicodedata
from concurrent.futures import ThreadPoolExecutor

import decklock, selfcheck, usbcopy  # (decklock: the deck runs' lock, re-entrant and never waited on forever;
# usbcopy: which files on a USB The Crate put there itself; anything else is his and stays)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
AUDIO = (".mp3", ".flac", ".aif", ".aiff", ".wav", ".m4a", ".mp4", ".aac", ".alac", ".ogg")
ANLZ = (".DAT", ".EXT", ".2EX")
NOISE = ("id3", "bom", "tag", "png", "mjpeg", "jpeg", "webp", "exif", "picture", "cover", "estimating duration")
TRAILERS = (b"APETAGEX", b"LYRICS200", b"LYRICSEND")  # (tags some MP3s carry after the sound; ID3v1 is "TAG" at -128)
SKIP = (".Trashes", ".Spotlight-V100", ".fseventsd", ".TemporaryItems", "Thrown back by The Crate")
MASTER = os.environ.get("REKORDBOX_DB") or os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")
WHERE = {}
RECHECK = 30 * 86400
SETTLED = 3600  # (seconds: a file on the USB no library names yet may be one rekordbox or The Crate is writing)
FOLDER = "The Crate"  # (the playlist folder The Crate keeps in every deck library)
LIST = 200  # (problems kept in health.json; the page shows the first few)
# Every problem has one button that puts it right (app.health_fix): its words here. "wait" is a fix already under
# way (nothing to press), "" a note only (nothing The Crate may do: his own files or a library outside its folder).
ACTS = {"run": "Put it right", "quit": "Quit rekordbox to put it right", "goahead": "Go ahead for this USB",
        "clear": "Take them out of rekordbox", "rbopen": "Open rekordbox",
        "get": "Get a good copy", "swap": "Use the new copy", "bad": "Get a new copy",
        "mac": "Put the Mac's good copy there", "repair": "Put back the last good backup", "again": "Check again",
        "rbrestore": "Open rekordbox to restore its library", "shop": "Find it to buy",
        "rebuild": "Rebuild this USB", "newusb": "Use a new USB", "twins": "Merge them"}
STANDALONE = ("rebuild", "newusb", "twins")  # (acts only ever by their own button, never in Put it right all)
# ("shop": no copy that plays anywhere and nowhere known to get one: the song's search on Bandcamp, lossless.)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def ffmpeg():
    import aiff
    return aiff.ffmpeg()


def decode(path, tool=None):
    """"" when the song plays from start to end, else why not (ffmpeg's first complaint). Complaints about tags and
    cover pictures aren't the sound, so they don't count."""
    tool = tool or ffmpeg()
    if not tool:
        try:
            r = subprocess.run(["afinfo", path], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "took over 2 minutes to open"
        return "" if r.returncode == 0 and "estimated duration" in r.stdout else "macOS can't open it"
    try:
        r = subprocess.run([tool, "-nostdin", "-hide_banner", "-v", "error", "-i", path, "-map", "0:a:0", "-f", "null",
                            "-"], capture_output=True, text=True, errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return "took over 15 minutes to play through"
    said = [l.strip() for l in r.stderr.splitlines() if l.strip() and not any(w in l.lower() for w in NOISE)]
    if r.returncode != 0:
        return (said[-1] if said else "ffmpeg couldn't read it")[:200]
    if said and trailer(path) and clean_until_end(tool, path):
        return ""  # (ffmpeg read the tag after the sound as sound: the song itself plays through whole)
    return said[0][:200] if said else ""


def trailer(path):
    """An MP3 that ends in a tag (APE, Lyrics3, ID3v1) rather than sound."""
    if not path.lower().endswith(".mp3"):
        return False
    try:
        with open(path, "rb") as f:
            f.seek(-min(os.path.getsize(path), 8192), 2)
            end = f.read()
    except OSError:
        return False
    return end[-128:-125] == b"TAG" or any(t in end for t in TRAILERS)


def clean_until_end(tool, path, last=3):
    """Every complaint is in the song's last seconds: decoded again up to `last` s before its end, it's clean."""
    try:
        r = subprocess.run([tool.replace("ffmpeg", "ffprobe"), "-v", "error", "-show_entries", "format=duration",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=120)
        length = float(r.stdout.strip())
        r = subprocess.run([tool, "-nostdin", "-hide_banner", "-v", "error", "-i", path, "-map", "0:a:0", "-t",
                            f"{max(length - last, 0):.3f}", "-f", "null", "-"], capture_output=True, text=True,
                           errors="replace", timeout=900)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return length > last * 2 and r.returncode == 0 and not [
        l for l in r.stderr.splitlines() if l.strip() and not any(w in l.lower() for w in NOISE)]


def plays(dir, path):
    """True when the song plays through, False when it doesn't, None when that can't be told (gone, too slow, no
    way to play it). The health check's good result is believed while the file is unchanged; anything else is
    played again here (never written to its record: only the health check writes that)."""
    try:
        st = os.stat(path)
        with open(os.path.join(dir, "health-cache.json")) as f:
            e = json.load(f).get(path) or {}
        if same(e.get("k"), [st.st_size, st.st_mtime_ns, st.st_ino]) and e.get("play") == "":
            return True
    except (OSError, ValueError, AttributeError):
        pass
    if not os.path.isfile(path):
        return None
    why = decode(path)
    return None if slow(why) else not why


class Cache:
    """{path: {"k": [size, mtime_ns, inode], "t": when, what: result}}: a good result stands while the file's size,
    time and inode do (a USB file is played through again after RECHECK: flash goes bad without its time changing).
    Only a good result is kept (and only a good one is believed: an older check kept its failures): a file that
    failed is looked at again next run (the USB pulled mid-check, a slow
    moment), and one that changed or went while it was read counts as not looked at. fresh: a folder (the USBs') whose
    files are all read afresh this run, whatever is kept (the full USB check: flash goes bad under the same size,
    time and inode); what it finds is still kept for the runs after."""

    def __init__(self, dir, fresh=None):
        self.path = os.path.join(dir, "health-cache.json")
        self.fresh = fresh.rstrip("/") + "/" if fresh else None
        try:
            with open(self.path) as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            self.d = {}
        self.n, self.lock, self.missed = 0, threading.Lock(), set()

    def get(self, path, what, work, keep=lambda got: got == ""):
        got = self._get(path, what, work, keep)
        if got is None:  # (not looked at: a check that missed a file of the USB isn't a whole one: missed_in)
            with self.lock:
                self.missed.add(path)
        return got

    def missed_in(self, top):
        """Any file under this folder this run couldn't read (gone, changed or unreadable while it was read)."""
        top = top.rstrip("/") + "/"
        with self.lock:
            return any(p.startswith(top) for p in self.missed)

    def _get(self, path, what, work, keep):
        try:
            st = os.stat(path)
        except OSError:
            return None
        k, now = [st.st_size, st.st_mtime_ns, st.st_ino], int(time.time())
        with self.lock:
            e = self.d.get(path)
            if e and same(e.get("k"), k) and what in e and not (self.fresh and path.startswith(self.fresh)) and keep(e[what]) and not (path.startswith("/Volumes/") and
                                                               now - e.setdefault("t", now) > RECHECK):
                return e[what]
        try:
            got = work(path)  # (outside the lock: songs are played through side by side)
            st = os.stat(path)
        except Exception:  # (unreadable now or gone: not looked at, looked at again next run)
            return None
        if [st.st_size, st.st_mtime_ns, st.st_ino] != k:
            return None
        if not keep(got):
            with self.lock:  # (what a run before kept is no longer believed: read again next run)
                e = self.d.get(path)
                if e:
                    e.pop(what, None)
            return got
        with self.lock:
            e = self.d.get(path)
            if not e or not same(e.get("k"), k):
                e = self.d[path] = {"k": k, "t": now}
            e["t"] = now  # (read just now)
            e[what] = got
            self.n += 1
            if self.n % 50 == 0:
                self._save()
        return got

    def save(self):
        with self.lock:
            self._save()

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.d, f)
        os.replace(tmp, self.path)

    def drop(self, path):
        with self.lock:
            self.d.pop(path, None)

    def prune(self, src, usb):
        """Files gone from the Mac, or from the USB while it's plugged in, are forgotten."""
        with self.lock:
            for p in [p for p in self.d if (p.startswith(src + "/") or usb and p.startswith(usb + "/"))
                      and not os.path.exists(p)]:
                del self.d[p]


def same(was, k):
    return bool(was) and was[:2] == k[:2] and (len(was) == 2 or was[2] == k[2])  # (older entries: no inode)


def files(root, ends, skip=(), missed=None):
    """The files under root with these endings. A folder that couldn't be listed (unreadable, damaged) goes into
    missed: a check that couldn't see what's in it isn't a whole one (Cache.missed_in). root itself not there is
    nothing missed (a stick with no rekordbox library)."""
    out, ends = [], tuple(e.lower() for e in ends)

    def stuck(e):
        if missed is not None and not (e.filename == root and isinstance(e, FileNotFoundError)):
            missed.add(os.path.join(str(e.filename or root), ""))
    for d, dirs, names in os.walk(root, onerror=stuck):
        dirs[:] = [x for x in dirs if x not in SKIP and not x.startswith(".") and os.path.join(d, x) not in skip]
        out += [os.path.join(d, n) for n in names if n.lower().endswith(ends) and not n.startswith("._")]
    return sorted(out)


def anlz_check(path):
    """"" when rekordbox can read the analysis file (its own layout, and pyrekordbox parses every part but its cue
    lists, which cues.anlz_ok checks: pyrekordbox stops on short cue entries rekordbox 7 itself writes), else why
    not."""
    import cues
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return f"couldn't be read ({e.strerror})"
    if not cues.anlz_ok(data):
        try:
            if cues.anlz_old(data):
                return "memory cues laid out the old way (rekordbox shows no waveform or cues)"
        except (struct.error, IndexError, ValueError):  # (not an analysis file at all: said broken, as before)
            pass
        return "broken inside (a part outside its place, or cut off)"
    try:
        from pyrekordbox.anlz import AnlzFile
        AnlzFile.parse(cues.uncued(data))
    except ImportError:
        pass
    except Exception as e:
        if not path.endswith(".2EX"):  # (pyrekordbox doesn't know every part of the newest .2EX: the layout is checked)
            return f"rekordbox's reader stops on it ({type(e).__name__})"
    return ""


def sqlite_check(path):
    """SQLite's own integrity check, on a copy with its journal (the library itself is never opened to write)."""
    tmp = tempfile.mkdtemp()
    try:
        for x in ("", "-wal"):
            if os.path.isfile(path + x):
                shutil.copy2(path + x, os.path.join(tmp, "x.db" + x))
        c = sqlite3.connect(os.path.join(tmp, "x.db"))
        try:
            got = [r[0] for r in c.execute("PRAGMA integrity_check")]
        finally:
            c.close()
        return "" if got == ["ok"] else "; ".join(got)[:200]
    except (OSError, sqlite3.Error) as e:
        return str(e)[:200]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def engine_rows(path, usb):
    tmp = tempfile.mkdtemp()
    try:
        for x in ("", "-wal"):
            if os.path.isfile(path + x):
                shutil.copy2(path + x, os.path.join(tmp, "m.db" + x))
        c = sqlite3.connect(os.path.join(tmp, "m.db"))
        try:
            base = os.path.join(usb, "Engine Library")  # (a song streamed on the deck sits on the deck: left out)
            got = [os.path.normpath(os.path.join(base, nfc(p).replace("\\", "/"))) for (p,) in
                   c.execute("SELECT path FROM Track") if p]
            return [p for p in got if p.startswith(usb + "/")]
        finally:
            c.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def onelibrary(path, usb):
    """rekordbox's newer USB library: (problem, [(song file, analysis file)]), read from a copy."""
    import rekordbox_usb
    from sqlalchemy import text
    tmp = tempfile.mkdtemp()
    try:
        for x in ("", "-wal", "-shm"):
            if os.path.isfile(path + x):
                shutil.copy2(path + x, os.path.join(tmp, "x.db" + x))
        lib = rekordbox_usb.opened(os.path.join(tmp, "x.db"))
        try:
            run = lambda sql: lib.session.execute(text(sql)).fetchall()
            got = [r[0] for r in run("PRAGMA integrity_check")]
            rows = [(usb + nfc(p), usb + nfc(a) if a else "") for p, a in
                    run("SELECT path, analysisDataFilePath FROM content") if p]
        finally:
            lib.close()
        return ("" if got == ["ok"] else "; ".join(map(str, got))[:200]), rows
    except Exception as e:
        return f"couldn't be opened ({type(e).__name__}: {e})"[:200], []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pdb(path, usb):
    import rekordbox_pdb
    try:
        with open(path, "rb") as f:
            p = rekordbox_pdb.Pdb(f.read())
        out = []
        for t in rekordbox_pdb.tracks(p):  # (string 14 of a track row: its analysis file)
            a = nfc(rekordbox_pdb.read(p.d, t[2] + p.u16(t[2] + 0x5E + 28))[0])
            t[4] and out.append((usb + t[4], usb + a if a.startswith("/") else ""))
        return "", out
    except Exception as e:
        return f"couldn't be read ({type(e).__name__}: {e})"[:200], []


def crate_lists(usb):
    """How many songs each of The Crate's playlists holds in every deck library on the USB, read from copies:
    {library: {list name: songs}}. A library without The Crate's folder, or that can't be read, is left out (its own
    check says so)."""
    import rekordbox_pdb, serato
    out, rb = {}, os.path.join(usb, "PIONEER", "rekordbox")
    tmp = tempfile.mkdtemp()
    try:
        try:
            import rekordbox_usb
            from sqlalchemy import text
            for x in ("", "-wal", "-shm"):
                if os.path.isfile(os.path.join(rb, "exportLibrary.db" + x)):
                    shutil.copy2(os.path.join(rb, "exportLibrary.db" + x), os.path.join(tmp, "x.db" + x))
            if os.path.isfile(os.path.join(tmp, "x.db")):
                lib = rekordbox_usb.opened(os.path.join(tmp, "x.db"))
                try:
                    run = lambda sql, **kw: lib.session.execute(text(sql), kw).fetchall()
                    got = {}
                    for (top,) in run("SELECT playlist_id FROM playlist WHERE name = :n AND "
                                      "coalesce(playlist_id_parent, 0) = 0", n=FOLDER):
                        for name, n in run("SELECT p.name, count(c.content_id) FROM playlist p LEFT JOIN "
                                           "playlist_content c ON c.playlist_id = p.playlist_id WHERE "
                                           "p.playlist_id_parent = :t GROUP BY p.playlist_id", t=top):
                            got[nfc(name)] = n
                    if got:
                        out["rekordbox"] = got
                finally:
                    lib.close()
        except Exception:
            pass
        try:
            with open(os.path.join(rb, "export.pdb"), "rb") as f:
                got = rekordbox_pdb.lists(f.read(), FOLDER)
            if got:
                out["rekordbox for older decks"] = {nfc(n): len(ks) for n, ks in got}
        except Exception:
            pass
        m = os.path.join(usb, "Engine Library", "Database2", "m.db")
        try:
            for x in ("", "-wal"):
                if os.path.isfile(m + x):
                    shutil.copy2(m + x, os.path.join(tmp, "m.db" + x))
            if os.path.isfile(os.path.join(tmp, "m.db")):
                c = sqlite3.connect(os.path.join(tmp, "m.db"))
                try:
                    got = {nfc(t): n for t, n in c.execute(
                        "SELECT p.title, count(e.id) FROM Playlist p LEFT JOIN PlaylistEntity e ON e.listId = p.id "
                        "WHERE p.parentListId IN (SELECT id FROM Playlist WHERE title = ? AND parentListId = 0) "
                        "GROUP BY p.id", (FOLDER,))}
                finally:
                    c.close()
                if got:
                    out["Engine DJ"] = got
        except (OSError, sqlite3.Error):
            pass
        sub = os.path.join(usb, "_Serato_", "Subcrates")
        try:
            got = {}
            for f in os.listdir(sub):
                if f.startswith(FOLDER + "%%") and f.endswith(".crate"):
                    with open(os.path.join(sub, f), "rb") as h:
                        got[nfc(f[len(FOLDER) + 2:-6])] = len(serato.tracks(h.read()))
            if got:
                out["Serato"] = got
        except OSError:
            pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def serato_only_left(usb, found, name, left):
    """Is Serato's crate of this list off from the other libraries only by lines to songs that aren't there which
    the deck run leaves (`left`, full paths)? Then the run can't make the counts meet: those lines are his."""
    import serato
    try:
        with open(os.path.join(usb, "_Serato_", "Subcrates", f"{FOLDER}%%{serato.safe(name)}.crate"), "rb") as f:
            lines = serato.tracks(f.read())
    except OSError:
        return False
    stale = sum(nfc(os.path.join(usb, t.lstrip("/"))) in left for t in lines)
    others = {got.get(name) for lib, got in found.items() if lib != "Serato"}
    return bool(stale) and len(others) == 1 and None not in others and len(lines) - stale == others.pop()


def list_check(found):
    """What doesn't agree among The Crate's lists on the USB: [(what, list name)]. A second copy rekordbox made of a
    list ("Pop (1)", made while it had the USB open: ledger.copy_of) is one; so is a list whose song count isn't the
    same in every library (Serato's crate names can't hold some signs: serato.safe)."""
    import ledger, serato
    out = []
    rb = found.get("rekordbox", {})
    for name in sorted(rb):
        base = ledger.copy_of(name)
        if base and base in rb:
            out.append((f"a second copy of \u201c{base}\u201d rekordbox made while it had the USB open", name))
    names = sorted({n for got in found.values() for n in got if not (ledger.copy_of(n) and ledger.copy_of(n) in got)})
    for name in names:
        have = {lib: got.get(serato.safe(name) if lib == "Serato" else name) for lib, got in found.items()}
        if len({n for n in have.values()}) > 1:
            say = ", ".join(f"{'none' if n is None else n} in {lib}" for lib, n in have.items())
            out.append((f"not the same in every deck library ({say})", name))
    return out


def serato_file(path, usb):
    import serato
    try:
        with open(path, "rb") as f:
            data = f.read()
        at = 0
        while at + 8 <= len(data):
            at += 8 + struct.unpack(">I", data[at + 4:at + 8])[0]
        if at != len(data):
            return "cut off part way", []
        paths = [v.decode("utf-16-be", "replace") for name, body in serato.fields(data) if name == "otrk"
                 for k, v in serato.fields(body) if k in ("ptrk", "pfil")]
        return "", [os.path.join(usb, nfc(p).lstrip("/")) for p in paths]
    except Exception as e:
        return f"couldn't be read ({type(e).__name__})", []


def master(path=MASTER):
    """rekordbox's library on this Mac: (problem, [(song file, analysis file)]). Opened to read only."""
    if not os.path.isfile(path):
        return "", []
    try:
        import logging
        logging.disable(logging.WARNING)
        from pyrekordbox import MasterDatabase
        from sqlalchemy import text
        db = MasterDatabase(path=path)
        try:
            got = [r[0] for r in db.session.execute(text("PRAGMA quick_check")).fetchall()]
            share = os.path.join(os.path.dirname(path), "share")
            rows = [(nfc(c.FolderPath), share + nfc(c.AnalysisDataPath) if c.AnalysisDataPath else "")
                    for c in db.get_content().all() if (c.FolderPath or "").startswith("/")]  # (not streamed ones)
        finally:
            db.close()
        return ("" if got == ["ok"] else "; ".join(map(str, got))[:200]), rows
    except Exception as e:
        return f"couldn't be opened ({type(e).__name__}: {e})"[:200], []


def other_row(path, listed):
    """The same song as another kind of file that the library also lists (a WAV that became an AIFF)."""
    base = os.path.splitext(path)[0]
    return next((base + e for e in (".aiff", ".aif", ".flac", ".mp3", ".wav", ".m4a")
                 if base + e != path and base + e in listed and os.path.exists(base + e)), "")


def checkable(path):
    """A file on this Mac or a drive plugged in now: a row for a drive not plugged in can't be looked at."""
    if not path.startswith("/Volumes/"):
        return True
    return os.path.isdir("/".join(path.split("/")[:3]))


class Report:
    def __init__(self):
        self.parts, self.items, self.counts = {}, [], {"checked": 0, "broken": 0, "fixed": 0, "fixable": 0}

    def tick(self, part, n=1):
        self.parts.setdefault(part, [0, 0])[0] += n
        self.counts["checked"] += n

    def bad(self, part, what, where, fix="yours", do="", act=None):
        """fix: "fixed" (put right now), "fixable" (The Crate puts it right once it may write) or "yours".
        act: its button (ACTS); a fixable one without is settled at the end by what holds the write back."""
        self.parts.setdefault(part, [0, 0])[1] += 1
        self.counts["broken"] += 1
        if fix in ("fixed", "fixable"):
            self.counts[fix] += 1
        self.items.append({"part": part, "what": what, "where": where, "fix": fix, "do": do}
                          | ({"act": act} if act is not None else {}))


def free(exclusive=False):
    return contextlib.nullcontext(True)


def run(dir, src, volumes="/Volumes", read_only=False, master_db=None, rb_open=None, hold=free,
        workers=max(2, (os.cpu_count() or 4) // 2), full=False):
    """hold: what each write step holds while it writes (once(): the deck runs' lock, shared), never the long
    reads; it yields False when the step is left out (another run held the library too long). Whether rekordbox
    is open is asked again before each write step (a run can take an hour)."""
    import cues, place, usb_ask, usb_tidy
    rep, cache, tool = Report(), Cache(dir, volumes if full else None), ffmpeg()  # (full: every USB file read afresh)
    WHERE.clear()
    import usbroles  # (your main USB, by its id: a different stick with its name is never checked or fixed)
    usb_name = usbroles.main_name(dir, volumes)
    usb = os.path.join(volumes, usb_name) if usb_name and os.path.isdir(os.path.join(volumes, usb_name)) else ""
    usb = usb if usb and usbroles.guard(dir, usb, "The USB check", volumes, role="main") else ""
    usb = usb if usb and usbroles.may_sync(dir, usb, volumes) else ""  # (Auto sync off: only your press checks it)
    uid = usbroles.which(dir, usb, volumes)[0] if usb else ""
    is_open = (lambda: rb_open) if rb_open is not None else cues.running

    def gone():  # (asked again before each fix, after the long reads: still that very stick, still your main one)
        return bool(usb) and not (usbroles.which(dir, usb, volumes)[0] == uid
                                  and usbroles.allowed(dir, usb, volumes, "main"))

    def why():
        return "you asked for a look only" if read_only else "rekordbox is open" if is_open() else \
            "the USB isn't the one this check read any more" if gone() else \
            "the USB is waiting for your Go ahead" if usb and not usb_ask.ready(dir, usb) else ""

    def may():  # songs and second copies: only with rekordbox closed and the USB allowed
        return not why()

    def may_anlz():  # analysis files: also while rekordbox is open (files settled a minute), as the minute mend does
        return not read_only and (not usb or not gone() and usb_ask.ready(dir, usb))
    crate = place.folder(usb, dir) if usb else ""
    backups = os.path.join(dir, "dj-backups")
    cache.prune(src, usb)

    # 1. every song plays from start to end: the Mac's music folder and every song on the USB
    mac_songs = files(src, AUDIO)
    usb_songs = files(usb, AUDIO, skip={os.path.join(crate, "All songs")}, missed=cache.missed) if usb else []
    played, names, looked = {}, {}, set()
    damaged, mended = set(), set()  # (USB songs that don't play while the Mac's copy does: selfcheck.wear)
    for p in mac_songs:
        names[layout_cf(os.path.basename(p))] = names.get(layout_cf(os.path.basename(p)), 0) + 1
    heard = {}  # (each file's size and time as it was before it was played through: one replaced since isn't it)

    def play(p):
        heard[p] = usbcopy.stat(p)
        return cache.get(p, "play", lambda q: decode(q, tool))
    with ThreadPoolExecutor(workers) as pool:
        for p, why_not in zip(mac_songs + usb_songs, pool.map(play, mac_songs + usb_songs)):
            if why_not is None:
                continue
            played[p] = why_not
    cache.save()
    for p in usb_songs:  # (a real decode failure only: confirmed by a second read straight from the drive)
        if played.get(p) and not slow(played[p]):
            again = confirm(p, tool, usb)
            if again == "":
                played[p] = ""
                log(dir, f"{rel(p, usb)} on the USB played through on a second read: not damaged")
            else:  # (None: it couldn't be read a second time; not damage, and not played through either)
                played[p] = UNSURE if again is None else again
    safe_ = None

    def cleared(f):  # (a Mac file goes on the USB only once it passed the safety check: safety-ok.tsv, as usb.sh;
        # only as the very file it passed, its size and time as noted then, and as the very file played through here.
        # Returns those (size, time), which the swap checks again as it copies (put_in(safe=)), else None)
        nonlocal safe_
        if safe_ is None:
            safe_ = usb_tidy.approvals(dir, src)  # (read once a run, only when a USB copy may be swapped)
        sig = safe_.get(os.path.relpath(f, src))
        return sig if sig and tuple(heard.get(f) or ()) == sig and usbcopy.stat(f) == sig else None
    for p in mac_songs + usb_songs:
        if p not in played:
            continue
        part = "Songs on the USB" if usb and p.startswith(usb + "/") else "Songs on this Mac"
        rep.tick(part)
        if not played[p]:
            continue
        if slow(played[p]) or played[p] == UNSURE:  # (it ran out of time, or couldn't be read again: not damaged,
            # nothing replaced, and not gig ready either; played through again next run)
            rep.bad(part, f"couldn't be played through this time ({played[p]})", p, "yours",
                    "Nothing is changed: it is played through again on the next run.", "again")
            continue
        other = twin(p, src, crate, names)
        good = other and played.get(other) == "" and os.path.isfile(other)
        ours = p.startswith(src + "/") or (crate and p.startswith(crate + "/"))
        # (a USB copy is swapped only when it is the very file The Crate put there: one he copied or replaced by hand
        # in Finder is his: usbcopy.py)
        ours = ours and not (crate and p.startswith(crate + "/") and not usbcopy.mine(dir, crate, p))
        good = good and not (usb and p.startswith(usb + "/") and other.startswith(src + "/") and not cleared(other))
        if good and ours:
            asked = p in agreed(dir)  # (his press: Serato's cues and grid that can't go along don't keep it)
            with hold() as ok:
                done = ok and may() and fix_copy(dir, p, other, src, crate, keep=not asked,
                                                 safe=(cleared(other) or ()) if other.startswith(src + "/") else None)
            if usb and p.startswith(usb + "/") and other.startswith(src + "/"):
                damaged.add(p)
                if done is True:
                    mended.add(p)
            if done == KEPT:
                rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy plays, but Serato's cues and grid in "
                              "this one were changed on both, or couldn't be carried over", p, "yours",
                        "The Mac's copy goes in its place without them; this one goes to the USB's Trash.", "mac")
                rep.items[-1]["good"] = other
            elif done == BUSY:
                rep.bad(part, f"doesn't play through ({played[p]}); the good copy goes in its place by itself once "
                              f"{' and '.join(sorted(usb_tidy.decks_open())) or 'the DJ app'} is closed", p, "fixable", act="wait")
            elif done:
                rep.bad(part, f"didn't play through ({played[p]}): the good copy from the "
                              f"{'Mac' if other.startswith(src) else 'USB'} put in its place", p, "fixed")
                cache.drop(p)
                if asked:
                    agree(dir, p, False)
            else:
                rep.bad(part, f"doesn't play through ({played[p]}); the {'Mac' if other.startswith(src) else 'USB'}'s"
                              f" copy is good, so The Crate puts it in its place", p, "fixable")
                rep.items[-1]["good"] = other
        elif ours and (p.startswith(src + "/") or played.get(os.path.join(src, os.path.basename(p)))):
            # no good copy here: one is got (Soulseek, the song's own length from SoundCloud or Spotify) and swapped
            # in on the Mac, then the USB, his cues and grid kept (dj.better, swap.py). By itself only for a copy
            # The Crate fetched (fetched()); his own (bought, placed by hand, edited) waits for his "Get a good copy"
            mac = p if p.startswith(src + "/") else os.path.join(src, os.path.basename(p))
            asked = wanted(dir, src, mac)
            mine = fetched(dir, mac)
            if (asked or mine) and not read_only and mac not in looked and os.path.isfile(mac) and not coming(dir, src, mac):
                looked.add(mac)  # a good copy here, or SoundCloud's again: swapped in on the next run, no Soulseek
                good, came = good_copy(dir, src, mac, played, lambda m: log(dir, m))
                with hold() as ok:
                    if ok and good and take_good(dir, src, mac, good):
                        log(dir, f"a good copy of {os.path.basename(mac)} was found ({came}): it goes in on the "
                                 "next run, cues and grid kept")
                        asked = True
            if coming(dir, src, mac):
                rep.bad(part, f"doesn't play through ({played[p]}); a good copy was found and goes in on the next run, "
                              "cues and grid kept", p, "fixable", act="wait")
                continue
            if not asked and not read_only and mine:
                asked = want_good(dir, src, mac)
            rel_mac = os.path.relpath(mac, src)
            if asked or (mine and read_only and length(dir, mac)):  # (look only: asked for on the next full run)
                rep.bad(part, f"doesn't play through ({played[p]}); The Crate is getting a good copy (Soulseek, the "
                              "song's own length, never a lower quality) and swaps it in, cues and grid kept", p, "fixable",
                        act="wait")
            elif not mine and length(dir, mac):
                rep.bad(part, f"doesn't play through ({played[p]})", p, "ask",
                        "Get a good copy? The Crate looks for one the same length and quality and swaps it in, your "
                        "cues and grid kept; this file stays until then.", "get")
                rep.items[-1]["file"] = rel_mac
            else:
                rep.bad(part, f"doesn't play through ({played[p]}); The Crate doesn't know this song's real length, "
                              "so it won't guess a copy", p, "yours",
                        *(("Get a new copy: this file goes to the Trash and Soulseek looks for another.", "bad") if mine
                          else ("No copy that plays and no known place to get one: find it to buy in lossless. The "
                                "Crate never throws out a file of yours.", "shop")))
                rep.items[-1]["file"] = rel_mac
                rep.items[-1]["name"] = os.path.splitext(os.path.basename(mac))[0]
        else:
            mac = p if p.startswith(src + "/") else os.path.join(src, os.path.basename(p))
            here = os.path.isfile(mac) and mac != p
            # (the Mac's file only stands in for his USB copy when it is surely the same song: the only one of that
            # name on the Mac and the same length within 2 s; a file that only shares a name is never put in)
            same = here and played.get(mac) == "" and names.get(layout_cf(os.path.basename(p))) == 1 and \
                alike(p, mac, unread=True)
            sure = same and alike(p, mac)  # (else the USB copy is too broken to read its length: he is asked plainly)
            # The same recording, proven frame by frame (selfcheck.same_recording: the same length within 50 ms, the
            # very same audio up to its first damaged frame, 10 s of it at least): the Mac's goes in with no question
            proof = bool(usb and p.startswith(usb + "/") and here and played.get(mac) == "" and
                         selfcheck.same_recording(p, mac, tool, secs))
            same, sure = same or proof, sure or proof
            if usb and p.startswith(usb + "/") and here and played.get(mac) == "":
                damaged.add(p)
            home = crate if crate and p.startswith(crate + "/") else usb
            # The Crate's own copy, or one with no record whose bytes are a file The Crate swapped out on the Mac
            # (usb_tidy.proven: left behind when the Mac's was swapped for a good one): swapped by itself, while no DJ
            # app is open. Any other copy with no record is his: his press swaps it
            # (the same recording proven frame by frame swaps by itself only inside The Crate's folder: a song
            # outside it is his, and waits for his press like any other)
            ours = bool(crate and p.startswith(crate + "/")) and (proof or sure and (
                usbcopy.mine(dir, crate, p) or usb_tidy.proven(dir, crate, p, os.path.relpath(mac, src))))
            asked = p in agreed(dir)
            # (only a Mac file that passed the safety check (safety-ok.tsv, as usb.sh) ever goes on the USB)
            safe = same and cleared(mac)
            done, busy = False, []
            if safe and (asked or ours):  # his press said yes, or a copy of ours (never under an open DJ app: put_in)
                with hold() as ok:  # (a copy of ours: Serato's cues and grid that can't go along keep it, and ask)
                    done = ok and may() and fix_copy(dir, p, mac, src, home, keep=not asked,
                                                     safe=cleared(mac) or ())  # (replaced since: never copied)
                if done == BUSY:
                    busy = sorted(usb_tidy.decks_open()) or ["the DJ app"]
            if done == KEPT:
                rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy plays, but Serato's cues and grid in "
                              "this one were changed on both, or couldn't be carried over", p, "yours",
                        "The Mac's copy goes in its place without them; this one goes to the USB's Trash.", "mac")
                rep.items[-1]["good"] = mac
            elif busy:  # swapped by itself (or as he said) once no DJ app has it open
                rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy plays and goes in its place by "
                              f"itself once {' and '.join(busy)} is closed", p, "fixable", act="wait")
            elif same and not safe:
                rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy plays and goes in its place once it "
                              "has passed the safety check", p, "fixable", act="wait")
            elif same and (asked or ours):
                if done:
                    mended.add(p)
                    rep.bad(part, f"didn't play through ({played[p]}): the Mac's good copy put in its place", p, "fixed")
                    cache.drop(p)
                    agree(dir, p, False)
                else:
                    rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy goes in its place", p, "fixable")
            elif same:  # his own USB copy, the Mac's plays: his press swaps it in
                rep.bad(part, f"doesn't play through ({played[p]}); the Mac's copy plays", p, "yours" if sure else "ask",
                        "The Mac's copy goes in its place; this one goes to the USB's Trash." if sure else
                        "This copy is too broken to tell its length; the Mac has a song of the same name that plays. "
                        "Put it in? This one goes to the USB's Trash, so it can be taken back.", "mac")
                rep.items[-1]["good"] = mac
            elif here and wanted(dir, src, mac):
                rep.bad(part, f"doesn't play through ({played[p]}); The Crate is getting a good copy for the Mac, "
                              "then this one can be swapped", p, "fixable", act="wait")
            elif here and played.get(mac) and not slow(played[mac]) and fetched(dir, mac):
                # (the Mac's copy was played this run and doesn't play either; a copy The Crate fetched: it knows
                # where to look again)
                rep.bad(part, f"doesn't play through ({played[p]}), nor does the Mac's copy", p, "yours",
                        "Get a new copy: the Mac's goes to the Trash, Soulseek looks for another, then it comes here.",
                        "bad")
                rep.items[-1]["file"] = os.path.relpath(mac, src)
            else:
                rep.bad(part, f"doesn't play through ({played[p]})", p, "yours",
                        "No copy that plays and no known place to get one: find it to buy in lossless. The Crate never "
                        "throws out a file of yours.", "shop")
                rep.items[-1]["name"] = os.path.splitext(os.path.basename(p))[0]

    # a good or better copy that came in but couldn't be lined up surely with a song that has cues or a grid
    # (swap.py): it waits for his "Use it anyway", asked here once
    import swap
    for was, a in sorted(swap.asks(dir).items()):
        if not a.get("ok") and os.path.isfile(os.path.join(src, was)) and os.path.isfile(os.path.join(src, a["new"])):
            cues = int(a.get("cues") or 0)
            rep.bad("Songs on this Mac", f"a new copy ({os.path.basename(a['new'])}) is here, but its sound couldn't be lined up "
                             "surely with this one", os.path.join(src, was), "ask",
                    "Use it anyway? " + (f"Your {cues} cue{'s' if cues != 1 else ''} and grid" if cues else
                                         "Its grid") + " stay at the same times, so check them once; until then "
                    "this file stays.", "swap")
            rep.items[-1]["swap"] = was

    # 2. every rekordbox analysis file reads: on the USB, and rekordbox's own on this Mac
    share = os.path.join(os.path.dirname(master_db or MASTER), "share", "PIONEER", "USBANLZ")
    anlz = [p for p in (files(os.path.join(usb, "PIONEER", "USBANLZ"), ANLZ, missed=cache.missed) if usb else []) +
            (files(share, ANLZ) if os.path.isdir(share) else [])
            if os.path.basename(p).upper().startswith("ANLZ")]  # (not USBMNG.DAT: rekordbox's own list of the USB)
    broken_anlz = {}
    for p in anlz:
        why_not = cache.get(p, "anlz2", anlz_check)  # (anlz2: memory cues laid out the old way are looked at again)
        if why_not is None:
            continue
        rep.tick("Analysis files")
        if why_not:
            broken_anlz[p] = why_not
    cache.save()

    # 3. every deck library passes its check, and 4. every row points to a file that's there
    pointed = set()  # (every file a deck library on the USB lists: a second copy of one of these stays)
    libs, rows_of, blind, serato_ours, serato_his = [], {}, False, set(), set()  # (blind: a library on the USB couldn't be read: no second copy is moved)
    if usb:
        lib = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
        if os.path.isfile(lib):
            bad, rows = onelibrary(lib, usb)
            libs.append(("rekordbox on the USB (newest decks)", lib, bad))
            rows_of["rekordbox on the USB"] = rows
        for name in ("export.pdb", "exportExt.pdb"):
            f = os.path.join(usb, "PIONEER", "rekordbox", name)
            if os.path.isfile(f):
                if name == "export.pdb":
                    bad, rows = pdb(f, usb)
                    rows_of["rekordbox on the USB (older decks)"] = rows
                else:
                    import backup
                    bad = "" if backup.pdb_ok(f) else "not whole pages"
                libs.append(("rekordbox on the USB (older decks)", f, bad))
        eng = os.path.join(usb, "Engine Library", "Database2")
        for f in files(eng, (".db",), missed=cache.missed) if os.path.isdir(eng) else []:
            libs.append(("Engine DJ on the USB", f, sqlite_check(f)))
            if os.path.basename(f) == "m.db":
                try:
                    rows_of["Engine DJ on the USB"] = [(r, "") for r in engine_rows(f, usb)]
                except (OSError, sqlite3.Error):
                    blind = True
        ser = os.path.join(usb, "_Serato_")
        for f in [os.path.join(ser, "database V2")] + files(os.path.join(ser, "Subcrates"), (".crate",), missed=cache.missed):
            if os.path.isfile(f):
                bad, rows = serato_file(f, usb)
                libs.append(("Serato on the USB", f, bad))
                b = os.path.basename(f)
                if b == FOLDER + ".crate" or (b.startswith(FOLDER + "%%") and b.endswith(".crate")):
                    serato_ours.update(nfc(r) for r in rows)  # (the crates the deck run's Serato step writes)
                else:  # (Serato's own list, or a crate of his: never written by it, whatever The Crate's say)
                    serato_his.update(nfc(r) for r in rows)
                rows_of.setdefault("Serato on the USB", []).extend((r, "") for r in rows)
    bad, rows = master(master_db or MASTER)
    if rows or bad:
        libs.append(("rekordbox on this Mac", master_db or MASTER, bad))
        rows_of["rekordbox on this Mac"] = rows
    for name, f, bad in libs:
        rep.tick("Deck libraries")
        blind = blind or bool(bad and usb and f.startswith(usb + "/"))
        if bad:
            on_usb = bool(usb and f.startswith(usb + "/"))
            rep.bad("Deck libraries", f"{name}: fails its check ({bad})", f, "yours",
                    "The last good backup of the USB's libraries goes back on it; what is there now is backed up "
                    "first." if on_usb else "rekordbox opens: choose File, Library, Restore library there.",
                    "repair" if on_usb else "rbrestore")
    try:  # rekordbox's rows on this Mac whose song is nowhere (rekordbox.py): his one Clear on the page
        with open(os.path.join(dir, "rekordbox-dead.json")) as f:
            gone_for_good = {nfc(r["path"]) for r in json.load(f) if isinstance(r, dict) and r.get("path")}
    except (OSError, ValueError, TypeError):
        gone_for_good = set()
    try:  # an old row kept beside its song (rekordbox.py: something of his a join would lose)
        with open(os.path.join(dir, "rekordbox-facts.json")) as f:
            both = {nfc(p): why for p, why in (json.load(f).get("apart") or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        both = {}
    try:  # a song he threw back that is to get again: its row waits for it (rekordbox.py)
        import dj
        again = {nfc(p) for p in dj.coming(dir)}
    except Exception:
        again = set()
    ours = nfc(os.path.join(src, ""))

    serato_memo = {}  # (the library, read once for every line)

    def serato_settles(f):  # (would the deck run's Serato step settle this line? serato.settles)
        try:
            import serato
            return serato.settles(usb, dir, src, f, serato_memo)
        except Exception:
            return False
    mine_row = lambda f: bool(crate and nfc(f).startswith(nfc(os.path.join(crate, ""))))
    serato_left = set()  # (Serato lines to a song that isn't there which the deck run leaves: his to settle)
    for name, rows in rows_of.items():
        seen, listed = set(), {s for s, _ in rows}
        for song, a in rows:
            for f, kind in ((song, "song"), (a, "analysis")):
                if not f or f in seen or not checkable(f):
                    continue
                seen.add(f)
                rep.tick("Library rows")
                if usb and f.startswith(usb + "/"):
                    pointed.add(nfc(f).casefold())
                if not os.path.exists(f) and kind == "song" and name == "rekordbox on this Mac" and f in gone_for_good:
                    rep.bad("Library rows", f"{name} lists a song you threw back or deleted", f, "yours",
                            "Its row leaves rekordbox on this Mac (backed up first); the song stays gone.", "clear")
                elif not os.path.exists(f) and kind == "song" and name == "rekordbox on this Mac" and nfc(f) in again:
                    rep.bad("Library rows", f"{name} keeps the row of a song you threw back and asked for again",
                            f, "yours", "Its cues, playlists and plays go to the new copy once it comes in.", "wait")
                elif not os.path.exists(f) and kind == "song" and name == "rekordbox on this Mac" and nfc(f) in both:
                    rep.bad("Library rows", f"{name} keeps an old row beside its song: {both[nfc(f)]}", f, "yours",
                            "rekordbox opens: put what you want of it on the song's row, then remove the old row "
                            "(File, Display All Missing Files).", "rbopen")
                elif not os.path.exists(f) and kind == "song" and name == "rekordbox on this Mac" and \
                        f.startswith(ours):
                    rep.bad("Library rows", f"{name} lists the song where it was before it moved or became another "
                                            f"kind of file", f, "fixable")
                elif not os.path.exists(f) and kind == "song" and name == "Serato on the USB" and mine_row(f) and \
                        (nfc(f) in serato_his or nfc(f) not in serato_ours or not serato_settles(f)):
                    # (a line the deck run's Serato step leaves: in a crate of his or Serato's own list, which it
                    # never writes, or one no proof ties to one song. The Crate's own crates count it as left only
                    # when its line there stays too: serato_only_left)
                    if nfc(f) not in serato_ours or not serato_settles(f):
                        serato_left.add(nfc(f))
                    rep.bad("Library rows", f"{name} lists a song that isn't there", f, "yours",
                            "Which song it was isn't known for sure, so The Crate leaves it: in Serato, find the "
                            "file again or remove the line." if nfc(f) not in serato_his else
                            "A line in a crate of yours (or Serato's own list), which The Crate doesn't write: in "
                            "Serato, find the file again or remove the line.", "")
                elif not os.path.exists(f) and kind == "song" and other_row(f, listed):
                    mac_rb = name == "rekordbox on this Mac"
                    rep.bad("Library rows", f"{name} still lists the song as it was before it became "
                                            f"{os.path.splitext(other_row(f, listed))[1][1:].upper()}: the new file has "
                                            f"its own row", f, "fixable" if mac_rb or mine_row(f) else "yours",
                            "Its cues, playlists and plays join the new file's row, then the old row goes." if mac_rb
                            else "" if mine_row(f) else
                            "A row of yours outside The Crate's folder: The Crate leaves it as it is.",
                            None if mac_rb or mine_row(f) else "")
                elif not os.path.exists(f):
                    what = f"{name} lists a{'n analysis file' if kind == 'analysis' else ' song'} that isn't there"
                    if mine_row(f):  # (The Crate's own row: its next deck run takes it out, as for a song that left)
                        rep.bad("Library rows", what, f, "fixable")
                    elif kind == "song" and name == "rekordbox on this Mac":
                        # (a row of his outside the music folder: The Crate never takes it out; rekordbox's own
                        # missing-files list finds the song again or removes the row)
                        rep.bad("Library rows", what, f, "yours",
                                "A row of yours outside The Crate's folder: rekordbox opens; choose File, Display All "
                                "Missing Files there to find the song or remove the row.", "rbopen")
                    else:
                        rep.bad("Library rows", what, f, "yours",
                                "The deck analyses the song again when it loads it." if kind == "analysis" else
                                "A row of yours outside The Crate's folder: The Crate leaves it as it is.", "")

    # an analysis file on the USB no rekordbox library there names (a song's second set rekordbox left behind, as
    # ANLZ0001.DAT beside the ANLZ0000.DAT its row names) is no song's: it goes to the USB's Trash, once settled and
    # only while rekordbox is closed (it may be writing one whose row isn't in yet), never while a library is unread
    named = {nfc(a[:-4]).casefold() for n, rows in rows_of.items() if n.startswith("rekordbox on the USB")
             for _, a in rows if a}
    if named and usb:  # (nor one an Undo of songs made one still needs: usb_dedupe.py)
        import usb_dedupe
        named |= usb_dedupe.analysis_kept(dir, usb, clear=not read_only)
    usb_libs = [f for _, f, _ in libs if usb and f.startswith(usb + "/PIONEER/")]
    if named and usb_libs and not any(bad for _, f, bad in libs if f in usb_libs):
        for p in [p for p in anlz if p.startswith(usb + "/") and nfc(p[:-4]).casefold() not in named]:
            try:
                settled = time.time() - os.path.getmtime(p) > SETTLED
            except OSError:
                continue
            broken_anlz.pop(p, None)  # (not a song's analysis: never counted as one broken)
            rep.tick("Stray analysis files")
            with hold() as ok:
                to = ok and settled and may() and usb_tidy.trash(os.path.join(usb, "PIONEER"), p)
            if to:
                cache.drop(p)
                rep.bad("Stray analysis files", "no song on the USB uses it: moved to the USB's Trash", p, "fixed")
            else:
                rep.bad("Stray analysis files", "no song on the USB uses it", p, "fixable")

    # analysis files rekordbox left broken are mended, on the USB (any song's, as rekordbox_usb.mend does) and on
    # this Mac (only while rekordbox is closed): only the cue lists made afresh from the cues the files hold, every
    # other part byte for byte, backed up first; a file it can't mend so is left as it was and said
    if broken_anlz:
        base = {}  # file: (the folder its library paths start from, the song's first analysis file)
        for p in broken_anlz:
            if p[-4:].upper() == ".2EX":
                continue
            root = usb if usb and p.startswith(usb + "/") else os.path.dirname(os.path.dirname(share))
            base[p] = (root, p[len(root):-3] + "DAT")
        failed = set()
        for root in sorted({r for r, _ in base.values()}):
            mac = root != usb
            if not may_anlz() or mac and is_open():
                continue
            with hold() as ok:
                if not ok or mac and is_open():
                    continue
                n, bad = cues.anlz_mend(root, sorted({a for r, a in base.values() if r == root}), backups,
                                        settled=60 if is_open() else 0)
            failed |= set(bad)
        for p, why_not in broken_anlz.items():
            if p in base and p not in failed and anlz_check(p) == "":
                rep.bad("Analysis files", f"was {why_not}: mended, cues kept", p, "fixed")
                cache.drop(p)
            elif p in base and p not in failed:
                rep.bad("Analysis files", why_not, p, "fixable",
                        "Mended once rekordbox is closed." if p.startswith(share) else "")
            elif p[-4:].upper() == ".2EX":
                rep.bad("Analysis files", why_not, p, "yours",
                        "Only the 3-band waveform: the decks show the song's other waveforms, cues and grid as before.",
                        "")
            elif usb and p.startswith(usb + "/"):
                rep.bad("Analysis files", why_not, p, "fixable",
                        "The Crate's next deck run copies this song's analysis from rekordbox on this Mac, cues kept.")
            else:
                rep.bad("Analysis files", why_not, p, "yours",
                        "Can't be mended in place: rekordbox analyses the song again when it loads it.", "")

    # 5. no song twice on the USB: the same sound, whatever the tags around it say (samesound.py). Copies of his own
    # (outside The Crate's folder, as a rekordbox export leaves them) become one: every deck library points at the
    # copy with his cues and playlists, the other goes to the USB's Trash (usb_dedupe.py), only while rekordbox and
    # Engine DJ are closed and every library on the USB reads; two copies with different cues are listed, never touched
    merged, unsure = {}, {}
    if usb:
        import samesound
        here, by, sounds, whole = [p for p in usb_songs if os.path.isfile(p)], {}, {}, {}
        with ThreadPoolExecutor(workers) as pool:  # (read right through only when another has as much sound)
            for p, k in zip(here, pool.map(lambda p: cache.get(p, "soundlen", samesound.like, bool), here)):
                if k:
                    by.setdefault(k, []).append(p)
            near = [p for g in by.values() if len(g) > 1 for p in g]
            for p, got in zip(near, pool.map(lambda p: cache.get(p, "sound", samesound.prints, bool), near)):
                if got:
                    sounds.setdefault(got[0], []).append(p)
                    whole[p] = got[1]
        cache.save()
        inside = lambda p: bool(crate) and p.startswith(crate + "/")
        on_deck = lambda p: nfc(p).casefold() in pointed
        sets = sorted(sorted(g) for g in sounds.values() if len(g) > 1)
        own = lambda g: [p for p in g if not inside(p) and p not in merged]
        his = [g for g in map(own, sets) if len(g) > 1 and any(map(on_deck, g))]  # (a deck's song: not a folder he keeps)
        if his and not blind and may():
            import usb_dedupe
            with hold(exclusive=True) as ok:  # (it writes the deck libraries: no backup reads them meanwhile)
                try:
                    got = usb_dedupe.merge(dir, usb, his) if ok and may() else {"done": [], "unsure": []}
                except Exception as e:  # (every library was put back as it was: both copies stay, said below)
                    log(dir, f"the same song twice on the USB couldn't be made one ({type(e).__name__}: {e}); "
                             "every library was put back as it was")
                    got = {"done": [], "unsure": []}
            merged = {p: k for p, k in got["done"]}
            unsure = {p: why_ for p, why_ in got["unsure"]}
        for g in sets:
            for p in g:
                if p in merged:
                    rep.tick("Songs twice on the USB")
                    rep.bad("Songs twice on the USB", f"the same song as {rel(merged[p], usb)}: your playlists and "
                                                      f"cues are on that copy now, this one went to the USB's Trash",
                            p, "fixed")
            his_, same, said_ = own(g), {}, set()
            his_ = his_ if len(his_) > 1 and any(map(on_deck, his_)) else []
            for p in g:
                if p not in merged and os.path.isfile(p):
                    same.setdefault(whole[p], []).append(p)
            for twins_ in ([his_] if his_ else []) + [t for t in same.values() if len(t) > 1]:
                keep = sorted(twins_, key=lambda p: (not on_deck(p), not inside(p), p))[0]
                for p in twins_:
                    if p == keep or p in said_ or inside(keep) and on_deck(p) and not inside(p):
                        continue  # (his own older copy of one of The Crate's songs: usb_twins.py, below)
                    said_.add(p)
                    rep.tick("Songs twice on the USB")
                    spare = inside(p) and not on_deck(p) and not blind \
                        and usbcopy.mine(dir, crate, p)  # (a second copy he made by hand stays: usbcopy.py)
                    if spare:
                        with hold() as ok:
                            to = ok and may() and usb_tidy.trash(crate, p, dir)
                        if to:
                            rep.bad("Songs twice on the USB", f"the same song as {rel(keep, usb)}: moved to the USB's"
                                                              f" Trash", p, "fixed")
                            continue
                    his_too = twins_ is his_
                    rep.bad("Songs twice on the USB", f"the same song as {rel(keep, usb)}", p,
                            "fixable" if spare or his_too and not unsure.get(p) else "yours",
                            "" if spare else
                            f"Left as it is: {unsure[p]}. Keep the copy you want in rekordbox and delete the other "
                            f"there." if unsure.get(p) else
                            "Made one once rekordbox and Engine DJ are closed: your playlists and cues stay on the copy "
                            "that keeps them." if his_too else
                            "Both are yours (listed by a deck library, outside The Crate's folder or "
                            "copied there by you): The Crate never takes one off by itself.",
                            None if spare or his_too and not unsure.get(p) else "")

        # The Crate's songs he also has as an older copy of his own, under other tags or another bitrate: found here, made
        # one only by his press (usb_twins.py). One item for them all; what he put back with Undo isn't brought up again
        if crate and pointed and not blind and not read_only:
            import usb_twins
            try:
                got = usb_twins.find(dir, usb, crate, [p for p in here if os.path.isfile(p)], on_deck, sets, tool, gone,
                                     min(workers, 4), lambda p: cache.get(p, "tags", usb_twins.named, any))
                cache.save()
                new = {p["extra"] for p in got.get("pairs") or []} - {*(got.get("kept") or []), *(got.get("no") or [])}
            except Exception as e:  # (the rest of the check goes on; the log says why)
                log(dir, f"HEALTH PROBLEM: looking for older copies of The Crate's songs stopped ({type(e).__name__}: {e})")
                new = ()
            if new:
                rep.tick("Songs twice on the USB", len(new))
                rep.bad("Songs twice on the USB", f"{len(new):,} of The Crate's songs {'is' if len(new) == 1 else 'are'} "
                                                  f"also there as an older copy", usb, "yours", "", "twins")

    # 6. The Crate's playlists hold the same songs in every deck library on the USB, and no second copy of one that
    # rekordbox made is left ("Pop (1)"): the next deck run writes them again and merges that copy (ledger.py)
    if usb and not blind:
        found = crate_lists(usb)
        for what, name in list_check(found):
            rep.tick("Playlists")
            if serato_left and what.startswith("not the same in every deck library") and \
                    serato_only_left(usb, found, name, serato_left):
                # (the deck run writes every list again, but leaves Serato's line to a song that isn't there: it
                # can't promise the counts meet; the line is his, as Library rows says)
                rep.bad("Playlists", what, os.path.join(usb, FOLDER, name), "yours",
                        "Serato's crate also lists a song that isn't there, which The Crate leaves (see Library "
                        "rows): in Serato, find the file again or remove the line.", "")
                continue
            rep.bad("Playlists", what, os.path.join(usb, FOLDER, name), "fixable",
                    "The Crate's next deck run takes it off, any song of yours in it moved into the list it copies."
                    if what.startswith("a second copy") else "The Crate's next deck run writes it again in every "
                                                             "library.")
    # 7. a USB that keeps getting damaged songs: rebuilt (rebuild.py), and one that still does after that is worn out
    worn, fixed, broken = "", [], []
    if usb and damaged:  # (each damaged song by name, what's wrong in a few words, and its one button)
        last = {i["where"]: i for i in rep.items}
        for p in sorted(damaged):
            i = last.get(p) or {}
            row = {"name": selfcheck.song_name(p), "where": p}
            if p in mended:
                fixed.append(row | {"what": "fixed: the Mac's copy put in"})
                continue
            at = selfcheck.stops_at(p, tool) if tool else None
            row["what"] = f"stops playing at {selfcheck.clock(at)}" if at else "doesn't play through"
            row["of"] = i  # (its button once the buttons are settled, below)
            broken.append(row)
    if usb and not read_only:
        try:
            worn = selfcheck.wear(dir, selfcheck.key(dir, usb), {rel(p, usb) for p in damaged},
                                  {rel(p, usb) for p in mended})
        except (OSError, ValueError) as e:
            worn = ""
            log(dir, f"HEALTH PROBLEM: the USB's wear count couldn't be kept ({e})")
        if worn:
            rep.tick("USB")
            said_worn, act = (selfcheck.WORN, "newusb") if worn == selfcheck.WORN_OUT else (selfcheck.FAILING, "rebuild")
            rep.bad("USB", said_worn, usb, "yours", "", act)
    if fixed:
        log(dir, f"health check: fixed {len(fixed)} damaged {'song' if len(fixed) == 1 else 'songs'} on the USB by "
                 f"itself: {', '.join(r['name'] for r in fixed)}")
    cache.save()
    said = why()
    for i in rep.items:  # what a fix only waits on gets the button that lets it happen
        if i["fix"] == "fixable" and "act" not in i:
            i["act"] = "run" if not said or read_only else "quit" if said == "rekordbox is open" else "goahead"
    for row in broken:  # (each damaged song's own button: the very one its item on the card has)
        i = row.pop("of")
        if i.get("act") and i["act"] != "wait" and i.get("fix") != "fixed":
            row["act"] = i["act"]
    left = sorted((i for i in rep.items if i["fix"] != "fixed"), key=lambda i: i["fix"] != "ask")  # (his taps first:
                                                                                                  # never past the cap)
    if said == "rekordbox is open" and rep.counts["fixed"]:
        said = "rekordbox is open, so only analysis files were put right"
    try:  # (what a past run already logged and is still broken: on the card, not in the banner again)
        with open(os.path.join(dir, "health.json")) as f:
            before = json.load(f)
        known = {tuple(k) for k in before.get("said") or []}
        fulls = before.get("full") if isinstance(before.get("full"), dict) else {}
        by_id = before.get("fullById") if isinstance(before.get("fullById"), dict) else {}
    except (OSError, ValueError, TypeError, AttributeError):
        known, fulls, by_id = set(), {}, {}
    stamp = int(time.time())
    # (a whole check: every file of the USB read, and still that very stick, plugged in, at the end. One pulled out
    # mid-check, or swapped, is neither gig ready nor fully checked: its files that went were never looked at)
    whole = bool(usb) and not cache.missed_in(usb) and os.path.isdir(usb) and not gone()
    if usb and full and not read_only and whole:  # (each USB's last full check, read afresh: app.usb_weekly's week
        fulls = fulls | {usb_name: stamp}  # counts from it, and rebuild.tidy lets what a rebuild held go only after one)
        by_id = by_id | ({uid: stamp} if uid else {})  # (by the stick's id: another with its name never counts for it)
    press = [i for i in left if i.get("act") and i["act"] != "wait"]  # (a note, or a fix under way, isn't a problem)
    now = {(i["part"], i["where"]) for i in press}
    new = [i for i in press if (i["part"], i["where"]) not in known]
    out = {"at": stamp, "usb": usb_name if usb else "", "readOnly": said, "counts": rep.counts,
           "parts": rep.parts, "items": left[:LIST] + [i for i in rep.items if i["fix"] == "fixed"][:LIST],
           "left": len(left), "more": max(0, len(left) - LIST), "acts": acts(press),
           "said": sorted(map(list, known & now if read_only else now)), "gig": gig(rep.items, usb, usb_name, whole),
           "songs": rep.parts.get("Songs on the USB", [0, 0])[0], "fixedSongs": fixed, "damaged": broken,
           "full": fulls, "fullById": by_id, "uid": uid if whole else ""}  # (uid: that very stick, by its id: rebuild.tidy)
    # One prompt per plug-in at most, and only for what it couldn't put right by itself: the damaged songs left, or
    # a USB that keeps getting them (Rebuild this USB), or one worn out after a rebuild (Use a new USB)
    if usb and not read_only and (broken or worn):
        try:
            if selfcheck.prompt_once(dir, selfcheck.key(dir, usb)):
                out["prompt"] = {"n": len(broken), "rebuild": worn == "failing", "worn": worn == "worn"}
        except (OSError, ValueError):
            pass
    write(os.path.join(dir, "health.json"), out)
    # loud only for what broke since the last check (what was listed before stays on the card, not in the banner)
    read_only or log(dir, f"HEALTH PROBLEM: {len(new)} newly broken, {len(press)} to put right" if new else
                     f"health check: {rep.counts['checked']} checked, " +
                     (f"{rep.counts['fixed']} put right, " if rep.counts["fixed"] else "") +
                     (f"{len(press)} to put right" if press else "all whole"))
    return out


def gig(items, usb, name, whole=True):
    """Gig ready: the USB alone, as the decks will read it (the Mac doesn't count). Every song on it plays through,
    has a readable waveform and grid, every deck library reads and each of its rows points at a song that's there,
    every playlist is the same in every library, and nothing is on it twice (an older copy of his own beside one of
    The Crate's is his to merge or keep: "twins" doesn't count). None without a USB. whole: every file
    of it was read this run (not when one couldn't be: it was pulled out mid-check, say), else never gig ready."""
    if not usb:
        return None
    on = [i for i in items if i["fix"] != "fixed" and i.get("act") != "twins"
          and (i["where"] == usb or i["where"].startswith(usb + "/"))]
    fixed = sum(1 for i in items if i["fix"] == "fixed" and i["where"].startswith(usb + "/"))
    n = len(on)
    # (what Put it right can do: never Rebuild this USB or Use a new USB, each only ever by its own button)
    fix = sum(1 for i in on if i.get("act") not in (None, "", "wait", "goahead") + STANDALONE)
    if not whole:
        return {"usb": name, "ready": False, "left": n, "fixed": fixed, "fix": fix, "whole": False,
                "say": f"{name} isn't gig ready yet: not every file on it could be read (was it unplugged?). Plug it "
                       f"in again to check it"}
    return {"usb": name, "ready": not n, "left": n, "fixed": fixed, "fix": fix,
            "say": f"{name} is gig ready: every song plays, has its waveform and is in the right playlists in every "
                   f"deck library" if not n else
                   f"{name} isn't gig ready yet: {n:,} {'thing' if n == 1 else 'things'} to put right"}


def settled(dir, act):
    """The one item with this button was put right by it: off the card and the banner at once, not only after the
    next check."""
    try:
        with open(os.path.join(dir, "health.json")) as f:
            h = json.load(f)
        items = [i for i in h["items"] if i.get("act") != act or i.get("fix") == "fixed"]
        n = len(h["items"]) - len(items)
        if not n:
            return
        h.update(items=items, left=max(0, h["left"] - n), acts={a: k for a, k in h["acts"].items() if a != act})
        write(os.path.join(dir, "health.json"), h)
    except (OSError, ValueError, KeyError, TypeError):  # (no check yet, or an older one's: the next writes it anew)
        pass


def agreed(dir):
    """The USB copies of his he said may be replaced by the Mac's good copy (the Health card's button):
    health-yes.json, kept until it is done."""
    try:
        with open(os.path.join(dir, "health-yes.json")) as f:
            got = json.load(f)
        return set(got) if isinstance(got, list) else set()
    except (OSError, ValueError):
        return set()


def agree(dir, path, yes=True):
    now = agreed(dir)
    now = now | {path} if yes else now - {path}
    write(os.path.join(dir, "health-yes.json"), sorted(now))


def acts(items):
    """What the banner says and its one button does: {act: how many} of the problems a press puts right."""
    out = {}
    for i in items:
        out[i["act"]] = out.get(i["act"], 0) + 1
    return out


def layout_cf(name):
    import layout
    return layout.cf(name)


def twin(p, src, crate, names):
    """The same song's other copy: the USB's for a Mac file, the Mac's for one in The Crate's folder on the USB (it
    may sit in a genre folder there: the Mac's is by name). Only a song straight in the music folder and the only one
    of its name (layout.plain), and only a copy The Crate made of it: the copy keeps the file's time (rsync -a), so
    the two times agree within FAT's 2 s. Anything else is no twin: never the wrong song put in its place."""
    if not crate:
        return ""
    if p.startswith(src + "/"):
        if os.path.dirname(p) != src or names.get(layout_cf(os.path.basename(p))) != 1:
            return ""
        import layout
        if crate not in WHERE:
            WHERE[crate] = layout.where(crate)
        at = WHERE[crate].get(layout_cf(os.path.basename(p))) or []
        other = os.path.join(crate, *at[0]) if len(at) == 1 else ""
    elif p.startswith(crate + "/"):
        other = os.path.join(src, os.path.basename(p))
        if names.get(layout_cf(os.path.basename(p))) != 1:
            return ""
    else:
        return ""
    try:
        return other if other and abs(os.path.getmtime(other) - os.path.getmtime(p)) <= 2 else ""
    except OSError:
        return ""


def secs(path):
    """The song's length in seconds as macOS reads it (afinfo), None when it can't."""
    try:
        r = subprocess.run(["afinfo", path], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"estimated duration: ([0-9.]+) sec", r.stdout)
    return float(m.group(1)) if m else None


def alike(a, b, unread=False):
    """Two files of the same length within 2 s (both read; with unread, also when only the first can't be read)."""
    x, y = secs(a), secs(b)
    if x is None and y is not None and unread:
        return True
    return x is not None and y is not None and abs(x - y) <= 2


KEPT = "kept"  # fix_copy: not swapped, Serato's cues and grid in the USB's copy couldn't go along (his press next)
BUSY = "busy"  # fix_copy: not swapped, a DJ app is open (usb_tidy.put_in asks right before it writes)


def fix_copy(dir, bad, good, src, crate, keep=True, safe=None):
    """The good copy in place of the one that doesn't play, never leaving nothing. On the USB: usb_tidy.put_in (written
    beside it and checked, the old copy kept in the USB's Trash, then renamed over it; Serato's cues and grid carried,
    and with keep, KEPT is returned when they can't be, nothing changed; BUSY while a DJ app is open). On the Mac: a copy coming into the music
    folder passes the safety check first, the bad one's bytes are noted as The Crate's (usbcopy.retire: so the USB's
    copy of it follows), then it goes to the Trash and the good one takes its place. safe: the Mac file's size and time
    as the safety check passed it and this run played it through: a USB swap copies it only while it still has them."""
    import aiff, safety, usb_tidy
    usb = bool(crate and bad.startswith(crate + "/"))
    if usb:
        try:
            usb_tidy.put_in(crate, good, bad, dir, os.path.relpath(good, src) if good.startswith(src + "/") else None,
                            keep=keep, safe=safe)
        except usb_tidy.Kept:
            log(dir, f"{os.path.basename(bad)} on the USB doesn't play through; Serato's cues and grid in it couldn't be "
                     "carried over, so it is left as it is until you say (Health check)")
            return KEPT
        except usb_tidy.Open:
            return BUSY
        except OSError:
            return False
        if not good.startswith(src + "/"):
            usbcopy.put(dir, crate, bad, os.path.basename(good))  # (the new copy is The Crate's own, as the old one was)
        return True
    tmp = os.path.join(os.path.dirname(bad), ".crate-tmp-" + os.path.basename(bad))
    try:
        shutil.copy2(good, tmp)
        if bad.startswith(src + "/") and safety.vet(dir, tmp):  # (blocked: in Quarantine, the bad one stays)
            return False
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    if bad.startswith(src + "/"):
        usbcopy.retire(dir, bad, os.path.relpath(bad, src))
    to = aiff.trash(dir, bad, "didn't play through")
    if not to:
        os.remove(tmp)
        return False
    os.replace(tmp, bad)
    return True


GOOD = "good-copies.json"  # {Mac song: when SoundCloud was last asked for it again}: once a week at most
AGAIN = 7 * 86400
VERSION_WORDS = {"remix", "mix", "edit", "original", "extended", "radio", "feat", "ft", "prod", "vip", "the", "and",
                 "a", "of", "x", "vs", "with", "official", "audio", "version"}


def words(name):
    """The words of a song's name, letters and digits, lower case (accents kept as their letters)."""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return [w for w in re.split(r"[^a-z0-9]+", name) if w]


def named_alike(song, other):
    """The other file's name holds the song's artist (a word of it) and every word of its title, its version words
    aside: a cheap first look before the sound is compared. "John Summit - LIGHTS GO OUT (DENNETT REMIX)" and a
    rekordbox export's "73 - John Summit - LIGHTS GO OUT - Dennett .mp3" are alike; another song is not."""
    artist, _, title = song.partition(" - ")
    want = [w for w in words(title or artist) if w not in VERSION_WORDS]
    has = set(words(os.path.splitext(os.path.basename(other))[0]))
    return bool(want) and all(w in has for w in want) and (not title or any(w in has for w in words(artist)))


def soundcloud_again(dir, link, into):
    """The song's original fetched from SoundCloud once more, as the sync does (yt-dlp, his browser's sign-in): a
    download that broke on the way comes whole the second time. The new file's path, or ""."""
    if "soundcloud.com/" not in link:
        return ""
    tool = next((p for p in (shutil.which("yt-dlp"), os.path.expanduser("~/.local/bin/yt-dlp"), "/opt/homebrew/bin/yt-dlp",
                             "/usr/local/bin/yt-dlp") if p and os.access(p, os.X_OK)), "")
    if not tool:
        return ""
    auth = []
    browser = (read(dir, "browser.txt") if os.path.exists(os.path.join(dir, "browser.txt")) else "chrome").strip()
    if browser and browser != "none":
        saved, _, folder = read(dir, "profile.txt").strip().partition(":")
        auth = ["--cookies-from-browser", f"{browser}:{folder}" if folder and saved == browser else browser]
    os.makedirs(into, exist_ok=True)
    try:
        r = subprocess.run([tool, *auth, "-f", "download", "--no-playlist", "--no-overwrites", "--embed-metadata",
                            "-o", os.path.join(into, "%(id)s.%(ext)s"), "--print", "after_move:filepath", link],
                           capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    got = [l.strip() for l in r.stdout.splitlines() if l.strip()]
    return got[-1] if got and os.path.isfile(got[-1]) else ""


def good_copy(dir, src, mac, played, say=lambda m: None):
    """A copy that plays through of this Mac song that doesn't, found without Soulseek: the copy the twins check
    put in the Trash for it (twins.py), the same recording elsewhere on this Mac or the USB (the name alike, the
    same length within a second, and the sound lined up: swap.offset), or the song's original fetched from
    SoundCloud again. Never a lower quality (a lossy copy up to a tenth below the damaged file's bit rate is fine:
    swap.worse). Returns (path, where it came from) or ("", "")."""
    import swap, twins
    rel = os.path.relpath(mac, src)
    want = length(dir, mac) or secs(mac) or 0
    name = source(dir, mac)[1] or os.path.splitext(os.path.basename(mac))[0]

    def fits(p, sound=False):
        if not os.path.isfile(p) or os.path.realpath(p) == os.path.realpath(mac):
            return False
        ok = played.get(p) == "" or (played.get(p) is None and plays(dir, p))
        n = secs(p)
        if not ok or not n or not want or abs(n - want) > 1 or swap.worse(p, mac, damaged=True):
            return False
        if sound:
            at = swap.offset(mac, p, drift=swap.DRIFT)
            return at is not None and abs(at) < 1
        return True

    for m in reversed(twins.load(dir)["merged"]):  # (the twins check judged it the same song already)
        if m.get("keep") == rel and m.get("trash") and fits(m["trash"]):
            return m["trash"], "the copy put in the Trash as a second copy of it"
    for p in sorted(played):
        if played[p] == "" and named_alike(name, p) and fits(p, sound=True):
            return p, "the same recording " + ("on the USB" if p.startswith("/Volumes/") else "on this Mac")
    link = source(dir, mac)[0]
    tried = read_json(os.path.join(dir, GOOD))
    if link and time.time() - (tried.get(rel) or 0) > AGAIN:
        tried[rel] = int(time.time())
        write(os.path.join(dir, GOOD), tried)
        got = soundcloud_again(dir, link, os.path.join(dir, ".good-copies"))
        if got and fits(got):
            return got, "SoundCloud, fetched again"
        if got:
            say(f"the copy of {name} fetched again from SoundCloud doesn't play through either")
            import soulseek
            soulseek.trash(dir, got, "fetched again, doesn't play through")
    return "", ""


def take_good(dir, src, mac, good):
    """The good copy found (good_copy()) put in the music folder beside the damaged one, and handed to the swap that
    a good copy from Soulseek takes (dj.better: the damaged file to the Trash on the Mac and the USB, his cues and
    grid carried over, swap.py). True when it is in."""
    import friend, safety, soulseek, swap
    stem, ext = os.path.splitext(os.path.basename(mac))
    to, n = os.path.join(os.path.dirname(mac), f"{stem} (good copy){ext}"), 2
    while os.path.exists(to):
        to, n = os.path.join(os.path.dirname(mac), f"{stem} (good copy {n}){ext}"), n + 1
    tmp = os.path.join(os.path.dirname(mac), ".crate-tmp-" + os.path.basename(to))
    try:
        shutil.copy2(good, tmp)
        if safety.vet(dir, tmp):  # (blocked: in Quarantine, the damaged one stays)
            return False
        os.replace(tmp, to)
        if os.path.realpath(good).startswith(os.path.realpath(os.path.join(dir, ".good-copies")) + "/"):
            import soulseek
            soulseek.trash(dir, good, "fetched again, now in the music folder")
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        return False
    r = os.path.relpath(mac, src)
    link = "better:" + r
    with soulseek.locked(dir):
        soulseek.save_got(dir, [g for g in soulseek.load_got(dir) if g[0] != link] +
                          [[link, os.path.splitext(os.path.basename(to))[0], to]])
        rows = friend.wanted(dir)
        if not any(w[6] == r for w in rows):
            name = source(dir, mac)[1] or stem
            rows.append([name, link, swap.DAMAGED, round(length(dir, mac) or secs(to) or 0), "", "", r, ""])
            friend.save_wanted(dir, rows)
    return True


def read_json(path):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def coming(dir, src, mac):
    """A good copy of this damaged song is in and waits for the next run's swap (take_good)."""
    import soulseek
    link = "better:" + os.path.relpath(mac, src)
    return any(g[0] == link and os.path.isfile(g[2]) for g in soulseek.load_got(dir))


def wanted(dir, src, mac):
    """A good copy of this Mac song is being looked for (better.tsv)."""
    import friend
    r = os.path.relpath(mac, src)
    return any(w[6] == r for w in friend.wanted(dir))


UNSURE = "it couldn't be read from the USB a second time"  # (confirm() couldn't tell: not damage)
SLOW = "took over"  # decode()'s words when it ran out of time: that is not damage


UNSUPPORTED = ("could not find codec", "not supported", "unsupported", "no such file", "operation not permitted",
               "resource busy", "permission denied", "no decoder")  # (not damage: a kind it can't play, or the
                                                                    # volume going away)


def confirm(p, tool, top):
    """A USB song that didn't play through is damaged only when it fails again: read back whole from the drive itself
    (F_NOCACHE: not the Mac's memory of it) into a file of its own on this Mac, and that very read played through. ""
    when it is clean; None when it can't be told (the USB going away or busy, a read error, a kind ffmpeg doesn't
    play): no damage, and not played through either; else why not."""
    if not os.path.isdir(top) or not os.path.isfile(p):
        return None
    fd, tmp = tempfile.mkstemp(prefix="crate-confirm-", suffix=os.path.splitext(p)[1])
    try:
        try:
            with os.fdopen(fd, "wb") as out, open(p, "rb", buffering=0) as f:
                with contextlib.suppress(OSError, ValueError):
                    fcntl.fcntl(f.fileno(), getattr(fcntl, "F_NOCACHE", 48), 1)
                for b in iter(lambda: f.read(1 << 20), b""):
                    out.write(b)
        except OSError:
            return None  # (unplugged, ejecting or a read error: not proof of damage)
        if not os.path.isdir(top):
            return None
        why = decode(tmp, tool)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    if why and any(w in why.lower() for w in UNSUPPORTED):
        return None
    return why.replace(tmp, p) if why else why


def slow(why):
    return bool(why) and why.startswith(SLOW)


FETCHED = "fetched.tsv"  # the name (no extension, lower case) of every file The Crate fetched itself: the sync's
# originals (sync.sh) and free downloads it fetched (freedl.py main; never the Downloads pickup: a purchase is his)


def fetched(dir, mac):
    """The Crate itself fetched this file (its Soulseek copies, the sync's originals, its own free downloads): one
    that doesn't play through is replaced without asking. Anything else (bought, placed by hand, edited) is his."""
    import soulseek
    if any(os.path.realpath(g[2]) == os.path.realpath(mac) for g in soulseek.load_got(dir)):
        return True
    stem = os.path.splitext(os.path.basename(mac))[0].lower()
    return stem in {l.strip() for l in read(dir, FETCHED).splitlines()}


def source(dir, mac):
    """(link, name) of the playlist track this file is, by The Crate's records: ("", "") when none says."""
    import soulseek
    for g in soulseek.load_got(dir) + soulseek.rows_of(dir, "free.tsv", 3) + soulseek.rows_of(dir, "library.tsv", 3):
        if len(g) >= 3 and os.path.realpath(g[2]) == os.path.realpath(mac):
            return g[0], g[1]
    import dj  # (the artist's own file: by its exact "uploader - title" name, as the sync names it)
    stem = dj.flat(os.path.splitext(os.path.basename(mac))[0])
    for r in dj.listing(dir):
        if stem and dj.flat(r.get("uploader", "") + " - " + r.get("title", "")) == stem:
            return r.get("url", ""), r.get("uploader", "") + " - " + r.get("title", "")
    return "", ""


def length(dir, mac):
    """The song's real length from its source (SoundCloud's playlist, Spotify's row): never the damaged file's own,
    which can be cut short. 0 when no source says."""
    import soulseek
    link, _ = source(dir, mac)
    try:
        return float(soulseek.lengths(dir).get(link) or 0) if link else 0
    except (TypeError, ValueError):
        return 0


def want_good(dir, src, mac):
    """A Mac song that doesn't play through, with no good copy here: Soulseek is asked for one (better.tsv, as the
    page's "Find a better copy"), by its track's name and its source's length (never the file's own: a damaged file
    can be cut short). The damaged file stays to play until the good one is in. True when it is asked for; False
    when no source says how long the song is."""
    import friend, soulseek, swap
    if not os.path.isfile(mac):
        return False
    r = os.path.relpath(mac, src)
    secs = length(dir, mac)
    with soulseek.locked(dir):
        rows = friend.wanted(dir)
        if any(w[6] == r for w in rows):
            return True
        if not secs:
            return False
        name = source(dir, mac)[1] or os.path.splitext(os.path.basename(mac))[0]
        rows.append([name, "better:" + r, swap.DAMAGED, round(secs), "", "", r, ""])
        friend.save_wanted(dir, rows)
    return True


def rel(p, usb):
    return os.path.relpath(p, usb)


def read(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            return f.read()
    except OSError:
        return ""


def write(path, data):
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".tmp", path)


def log(dir, text):
    with open(os.path.join(dir, "dj.log"), "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")


def once(dir, src, read_only=False, wait=0, volumes=None, full=False):
    """One check at a time: a run asked for while one is going is left (the next run looks again), or with wait
    (seconds: usb.sh's plug-in check) waits for it that long at most, then runs. full: usb.sh's full check (run())."""
    volumes = volumes or os.environ.get("VOLUMES") or "/Volumes"
    until = time.time() + wait
    with open(os.path.join(dir, ".health.lock"), "a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= until:
                    return None
                time.sleep(min(5, max(0.1, until - time.time())))
        if read_only:
            return run(dir, src, volumes, read_only=True, full=full)
        busy = []
        return run(dir, src, volumes, hold=lambda exclusive=False: held(dir, exclusive, busy), full=full)


@contextlib.contextmanager
def held(dir, exclusive=False, busy=None):
    """The deck runs' lock, shared, for one write step (exclusive for one that writes the deck libraries itself):
    never while a deck run writes the libraries, and a deck run waits only for that one step, never for the whole
    check. Yields False when it stayed taken for the whole wait (decklock.WAIT): that step is left out, said once
    in dj.log, and every later step of this check is left out at once (busy), so a long deck run never makes it
    wait again and again. Re-entrant (decklock.py): a step inside a step never waits on itself."""
    if busy:
        yield False
        return
    with decklock.step(os.path.join(dir, ".dj.lock"), exclusive, what="The health check's fixes") as ok:
        if not ok and busy is not None:
            busy.append(True)
        yield ok

if __name__ == "__main__":
    wait = float(sys.argv[sys.argv.index("--wait") + 1]) if "--wait" in sys.argv[:-1] else 0
    got = once(sys.argv[1], sys.argv[2].rstrip("/"), "--read-only" in sys.argv, wait, full="--full" in sys.argv)
    print(json.dumps(got and {"counts": got["counts"], "parts": got["parts"], "readOnly": got["readOnly"]}))
    if got is None and wait:
        sys.exit(75)  # (another check held it past the whole wait: usb.sh doesn't eject under it)
