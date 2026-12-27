"""Writes The Crate's tracks into the Engine DJ library on a USB (Denon Prime 4 and the other Engine OS decks), so
they show up there by artist, tempo, key and genre, with The Crate's playlists, without opening Engine DJ.

The library is the SQLite file <USB>/Engine Library/Database2/m.db that the deck itself made. What this does to it:
  - adds a row for every Crate track on the USB that the library doesn't know yet, already analysed: The Crate's
    beat grid (rekordbox's, where rekordbox on this Mac has analysed the song), key and overview waveform are put in
    as the deck keeps its own, so the deck loads it ready to play. A song The Crate couldn't analyse goes in marked
    "not analysed", and the deck draws its own the first time it's loaded;
  - on rows the deck has not analysed itself, keeps title, artist, tempo, key, genre and that analysis up to date
    (tempo.py says which tempo); on rows the deck analysed, or where you changed the grid on a deck, only the genre
    (the deck's own tempo, key, grid, cues and loops are never touched). Which analyses are The Crate's is kept on
    the Mac (dj-engine-grids.json: a fingerprint of each grid it wrote);
  - gives each track its own cover, the picture in the song's tags (the one rekordbox shows), as Engine 4.5 and later
    keep covers: one AlbumArt row per picture (its SHA-1) and the picture in Engine Library/Artwork; a row whose
    cover is missing or wrong is put right, a song without one points at the "no cover" row;
  - keeps one playlist folder, "The Crate", in step. Nothing outside that folder is read or changed. What The Crate
    put in each list is kept on the Mac (ledger.py), so a song you added to or took out of a list, a list you
    reordered or deleted, stays as you left it: The Crate only adds its new songs and takes out only its own.
Never touches the music files, and never takes a track out, with one exception: a row in The Crate's own folder whose
file The Crate itself took off the USB (a song you threw back; usbcopy.py), which a deck would only show as missing.
A file you moved or renamed there is found by its size (and name) and its row follows it, cues and all; one that
can't be found keeps its row, with a PROBLEM line in the log. A row that was the deck's own first (below) goes back to
the deck's file in both cases, while that is on the USB.
The same song listed twice (Dec 22: Engine DJ read a rekordbox export in, its own copies under /Contents, then The
Crate brought the same songs for its folder): a song new to the library whose copy the deck already has, with no
grid, cue or loop of its own, gets no second row: the deck's row becomes The Crate's (Dec 25: pointed at The Crate's
file, the same row in every list that holds it), so it gets its grid, waveform and cues as any row of The Crate's; the
deck's own file stays where it is, and is noted (dj-lists-written.json, "deck_was"): when The Crate's file goes, the
row points at it again and leaves only The Crate's lists. One used before that the deck has since analysed, played or
been given a cue on is used as it is, nothing in it changed. One listed twice already is never made one on a sync:
copies_of() lists them (a dry run), merge_copies() makes the ones you pick one (backed up first) and unmerge() puts one
back. Before any change the library file is copied to the Mac (dj-backups/, the last 20 kept). Works only on the
library version it knows (3.x); anything else is left alone with a line in the log. Standard library only."""
import base64, hashlib, json, math, os, shutil, sqlite3, struct, subprocess, tempfile, time, unicodedata, zlib
import urllib.parse

import beats, energy, layout, ledger, naming, place, usbcopy

FOLDER = "The Crate"
# Engine's numbers for the 24 keys.
KEYS = {k: i for i, k in enumerate(["C", "Am", "G", "Em", "D", "Bm", "A", "F#m", "E", "C#m", "B", "Abm", "F#", "Ebm",
                                    "C#", "Bbm", "Ab", "Fm", "Eb", "Cm", "Bb", "Gm", "F", "Dm"])}
KINDS = {".aif": "aiff", ".aiff": "aiff"}  # the rest are their own extension


def nfc(s):
    return unicodedata.normalize("NFC", s)


def db_path(usb):
    return os.path.join(usb, "Engine Library", "Database2", "m.db")


def backup(db, folder, label):
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"{label}-m-{time.strftime('%Y%m%d-%H%M%S')}.db")
    n = 1
    while os.path.exists(out):  # two runs in one second: never write over an earlier copy
        n += 1
        out = os.path.join(folder, f"{label}-m-{time.strftime('%Y%m%d-%H%M%S')}-{n}.db")
    # sqlite's own copy, never the file alone: a change the deck kept that still sits in m.db-wal is in it too
    src = _whole(db, ro=True)
    try:
        dst = _whole(out)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # (one file, whatever the library's own mode)
        finally:
            dst.close()
    except BaseException:
        if os.path.exists(out):
            os.remove(out)
        raise
    finally:
        src.close()
    mine = sorted(f for f in os.listdir(folder) if f.startswith(label + "-m-") and f.endswith(".db"))
    for old in mine[:-20]:
        os.remove(os.path.join(folder, old))
    return out


def _whole(path, ro=False):
    """A plain sqlite connection, for backup() and restore(): sqlite's copy takes its own kind at both ends."""
    if ro:
        return sqlite3.Connection(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=20)
    return sqlite3.Connection(path, timeout=20)


def restore(saved, db):
    """The library put back from the copy backup() made, the sqlite way: never a bare file copy, which a -wal still
    beside it would be read over. A library too broken for that has its -wal and -shm moved aside (beside the copy)
    first, then the copy put in its place; its -wal is copied there before anything (sqlite drops one it can't use).
    Without the copy nothing is touched."""
    if not saved or not os.path.isfile(saved):
        raise RuntimeError(f"the copy of the USB's Engine library ({saved or 'none'}) is missing, so the library on "
                           "the USB was left as it is")
    keep = f"{saved}.was-wal"
    if os.path.isfile(db + "-wal"):
        shutil.copy2(db + "-wal", keep)
    src = _whole(saved, ro=True)
    try:
        try:
            dst = _whole(db)
            try:
                src.backup(dst)
            finally:
                dst.close()
            if os.path.isfile(keep):
                os.remove(keep)  # (put back the sqlite way: the -wal's own copy isn't needed)
            return
        except sqlite3.DatabaseError:
            pass
    finally:
        src.close()
    for x in ("-wal", "-shm"):
        if os.path.isfile(db + x):
            shutil.move(db + x, f"{saved}.was{x}")
    shutil.copy2(saved, db)


def row(song, usb_file, music):
    """A track's columns as Engine keeps them."""
    name = os.path.basename(song["rel"])
    ext = os.path.splitext(name)[1].lower()
    bpm = float(song.get("bpm") or 0)
    year = str(song.get("year") or "")
    return {
        "length": int(round(song.get("length") or 0)) or None,
        "bpm": int(round(bpm)) or None, "bpmAnalyzed": bpm or None,
        "year": int(year) if year.isdigit() else None,
        "path": nfc(f"../{music}/{song.get('at') or song['rel']}"), "filename": nfc(name),
        "bitrate": int(song.get("bitrate") or 0) or None,
        "fileBytes": os.path.getsize(usb_file),
        "title": song.get("title") or "", "artist": song.get("artist") or "", "album": song.get("album") or "",
        "genre": (song.get("genres") or [""])[0], "comment": song.get("comment") or "",
        "label": song.get("label") or "", "remixer": song.get("remixer") or "",
        "key": KEYS.get(song.get("musical_key") or ""),
        "fileType": KINDS.get(ext, ext[1:]),
    }


ART = "dj-engine-art.json"  # each USB song's cover, as last read: {path on the USB: [size, mtime_ns, hash hex]}
ART_PX = 500  # the cover's size in Engine Library/Artwork (px across at most)


def art_file(usb, h):
    """Where Engine (4.5 and later) keeps the cover of an AlbumArt row: Engine Library/Artwork/<its hash, base64url
    without padding>.jpg. The row itself holds only the hash: 20 bytes, the SHA-1 of the picture in the song's tags
    (what the deck writes for a song it adds itself), and no picture."""
    return os.path.join(usb, "Engine Library", "Artwork", base64.urlsafe_b64encode(h).rstrip(b"=").decode() + ".jpg")


def jpeg(pic):
    """The picture as a plain JPEG at most ART_PX across (macOS's sips), or None when it can't be made."""
    if not pic.startswith((b"\xff\xd8\xff", b"\x89PNG")):  # (only JPEG and PNG go on: the file may be anyone's)
        return None
    tmp = tempfile.mkdtemp(prefix="crate-engine-art-")
    src, out = os.path.join(tmp, "in"), os.path.join(tmp, "out.jpg")
    try:
        with open(src, "wb") as f:
            f.write(pic)
        r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", "-Z", str(ART_PX),
                            src, "--out", out], capture_output=True, timeout=60)
        if r.returncode or not os.path.isfile(out):
            return None
        with open(out, "rb") as f:
            return f.read() or None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        for p in (src, out):
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass


def covers_of(backups):
    try:
        with open(os.path.join(os.path.dirname(backups), ART)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def keep_covers(backups, seen):
    p = os.path.join(os.path.dirname(backups), ART)
    with open(p + ".tmp", "w") as f:
        json.dump(seen, f, sort_keys=True)
    os.replace(p + ".tmp", p)


def cover(usb, usb_file, at, was, seen):
    """(the SHA-1 of the cover in a song's tags, the SHA-1 it had last time) for the song's file on the USB, with its
    picture in Engine Library/Artwork; (None, ...) for a song without one, or one whose picture can't be put there.
    The tags are read again only when the file changed (seen/was: covers_of)."""
    try:
        st = os.stat(usb_file)
    except OSError:
        return None, None
    old = was.get(at) if isinstance(was.get(at), list) and len(was[at]) == 3 else None
    before = bytes.fromhex(old[2]) if old and old[2] else None
    if old and old[:2] == [st.st_size, st.st_mtime_ns] and (not before or os.path.isfile(art_file(usb, before))):
        seen[at] = old
        return before, before
    import covers
    pic = covers.picture(usb_file)
    h = hashlib.sha1(pic).digest() if pic else None
    if h and not os.path.isfile(art_file(usb, h)):
        made = jpeg(pic)
        if not made:
            h = None
        else:
            dest = art_file(usb, h)
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest + ".tmp", "wb") as f:
                    f.write(made)
                os.replace(dest + ".tmp", dest)
            except OSError:  # (a full USB: no cover this time, tried again next run)
                return None, before
    seen[at] = [st.st_size, st.st_mtime_ns, h.hex() if h else ""]
    return h, before


MARK = "dj-engine-grids.json"  # fingerprints of the analyses The Crate wrote (beside dj-backups/)
LOUD = (0.84, 0.57, 0.46)  # three loudness figures Engine keeps; typical of its own (the decks don't show them)


def pack(raw):
    """A blob as Engine keeps most of them: its length, then the bytes zipped."""
    return struct.pack(">I", len(raw)) + zlib.compress(raw)


def analysed(g, key, overview):
    """The deck's analysis columns (PerformanceData) for The Crate's beat grid of a song: its length and key, beat
    grid, overview waveform, and empty cue and loop slots, as Engine 3/4 lay them out. g: the grid (beats.py), on
    Engine's clock; overview: anlz.engine_overview's bytes ("" for none)."""
    rate, samples = float(g["rate"]), int(g["samples"])
    track = struct.pack(">dqi6d", rate, samples, KEYS.get(key or "", 0), *LOUD, 0, 0, 0)
    beat, cue = beat_blob(g, rate, samples)
    cues = struct.pack(">q", 8) + (b"\0" + struct.pack(">d", -1) + bytes(4)) * 8 + struct.pack(">dBd", cue, 0, cue)
    loops = struct.pack("<q", 8) + (b"\0" + struct.pack("<dd", -1, -1) + bytes(6)) * 8
    return {"trackData": pack(track), "beatData": pack(beat), "overviewWaveFormData": pack(overview) if overview else None,
            "quickCues": pack(cues), "loops": loops}


def beat_blob(g, rate, samples):
    """(Engine's beat grid of a song, unzipped, and the time of its first beat in samples) for a grid (beats.py, on
    Engine's clock): two markers, 4 beats before the first bar and the first past the end. Beat 0 is the downbeat
    rekordbox counts as 1.1 (beats.one), so a bar number reads the same on both, also where the song starts partway
    through a bar (that short bar comes before bar 1) or its first beat falls a hair before 0 on Engine's clock."""
    ticks, one = beats.times(g, "engine"), beats.one(g, "engine")
    P = 60 / g["bpm"] * rate
    if ticks:
        t0 = ticks[0][0] * rate  # (the first beat on or after the start: -3 to 1 on that count)
        n0 = -((1 - ticks[0][1]) % 4) if one is None else round((ticks[0][0] - one) * rate / P)
        last = n0 + max(1, math.ceil((samples - t0) / P))  # the first beat past the end
        marks = [(t0 + (-4 - n0) * P, -4, last + 4, 0), (t0 + (last - n0) * P, last, 0, 0)]
        grid = struct.pack(">q", 2) + b"".join(struct.pack("<dqii", *m) for m in marks)
        cue = t0
    else:
        grid, cue = struct.pack(">q", 0), 0.0
    return struct.pack(">ddB", rate, float(samples), 1) + grid + grid + bytes(9), cue


def beat_read(blob, analysed=False):
    """(tempo, the time of a downbeat in seconds on Engine's clock) from a beatData blob; None when there's no grid,
    or one whose tempo changes along the song (more than two markers). analysed: the first grid, the deck's own
    analysis, kept as it was when the grid is moved on a deck (moved())."""
    try:
        raw = zlib.decompress(blob[4:])
        rate = struct.unpack(">d", raw[:8])[0]
        o = 17 if analysed else 25 + 24 * struct.unpack(">q", raw[17:25])[0]  # (the second: the one the deck plays)
        n = struct.unpack(">q", raw[o:o + 8])[0]
        if n != 2 or not rate:
            return None
        (p1, i1, _, _), (p2, i2, _, _) = (struct.unpack("<dqii", raw[o + 8 + 24 * k:o + 32 + 24 * k]) for k in range(2))
        if i2 <= i1 or p2 <= p1:
            return None
        spb = (p2 - p1) / (i2 - i1)
        return 60 * rate / spb, (p1 - i1 * spb) / rate  # (beat 0 is a downbeat: beat_blob)
    except (TypeError, ValueError, struct.error, zlib.error):
        return None


def moved(blob):
    """True when a grid was moved on a deck: the grid it plays isn't the one it analysed (beat_blob writes both the
    same, and so does the deck's own analysis)."""
    try:
        raw = zlib.decompress(blob[4:])
        n = struct.unpack(">q", raw[17:25])[0]
        o = 25 + 24 * n
        m = struct.unpack(">q", raw[o:o + 8])[0]
        return raw[17:o] != raw[o:o + 8 + 24 * m]
    except (TypeError, ValueError, struct.error, zlib.error):
        return False


def grid_as_analysed(blob):
    """True when a grid can be read and is still the one the deck analysed (moved()'s other side; False for one that
    can't be read, where moved() can't say it was moved either)."""
    try:
        raw = zlib.decompress(blob[4:])
        n = struct.unpack(">q", raw[17:25])[0]
        o = 25 + 24 * n
        m = struct.unpack(">q", raw[o:o + 8])[0]
        return n > 0 and len(raw) >= o + 8 + 24 * m and raw[17:o] == raw[o:o + 8 + 24 * m]
    except (TypeError, ValueError, struct.error, zlib.error):
        return False


def print_of(blob):
    return hashlib.sha1(blob or b"").hexdigest()[:20]


def marks(backups):
    try:
        with open(os.path.join(os.path.dirname(backups), MARK)) as f:
            got = json.load(f)
        return set(got) if isinstance(got, list) else set()
    except (OSError, ValueError):
        return set()


def remember(backups, kept):
    p = os.path.join(os.path.dirname(backups), MARK)
    with open(p + ".tmp", "w") as f:
        json.dump(sorted(kept), f)
    os.replace(p + ".tmp", p)


def theirs(usb, backups):
    """The rows a deck analysed itself (or whose grid you changed on a deck): {path: tempo}, read only. A row The
    Crate analysed isn't one."""
    db = db_path(usb)
    if not os.path.isfile(db):
        return {}
    mine = marks(backups)
    con = sqlite3.connect(db, timeout=20)
    try:
        return {nfc(p): b for p, b, d in con.execute(
            "SELECT t.path, t.bpmAnalyzed, p.beatData FROM Track t LEFT JOIN PerformanceData p ON p.trackId = t.id "
            "WHERE t.isAnalyzed = 1") if p and print_of(d) not in mine}
    finally:
        con.close()


def grid_of(song):
    """The Crate's analysis of a song, when it has one: (its grid, its overview waveform's bytes)."""
    g = song.get("grid")
    if not isinstance(g, dict) or not g.get("bpm") or not g.get("rate") or not g.get("samples"):
        return None, b""
    try:
        with open(os.path.join(song.get("grid_dir") or "", "engine.bin"), "rb") as f:
            return g, f.read()
    except OSError:
        return g, b""


def genres_there(usb, songs):
    """The genre the USB's Engine library shows for each Crate track now: {rel: genre}. None when the USB has no
    Engine library. Reads only."""
    db = db_path(usb)
    if not os.path.isfile(db):
        return None
    con = sqlite3.connect(db, timeout=20)
    try:
        have = {nfc(p): g or "" for p, g in con.execute("SELECT path, genre FROM Track") if p}
    finally:
        con.close()
    out, roots = {}, [place.web(usb)] + place.others(usb)
    for s in songs:
        n = s.get("at") or s["rel"]  # ("at": the folder it sits in on this USB, layout.py)
        # (a row still at a place The Crate's folder had before counts: the write that follows moves it over)
        p = next((p for p in (nfc(f"../{m}/{n}") for m in roots) if p in have), "")
        if p:
            out[s["rel"]] = have[p]
    return out


def orders_there(usb, songs, app):
    """The order of each playlist of The Crate's folder in the USB's Engine library now (listorder.read), read only.
    None when the USB has no Engine library."""
    import listorder
    db = db_path(usb)
    if not os.path.isfile(db):
        return None
    con = sqlite3.connect(db, timeout=20)
    try:
        uuid = (con.execute("SELECT uuid FROM Information").fetchone() or [""])[0]
        have = {nfc(p): i for i, p in con.execute("SELECT id, path FROM Track") if p}
        rel_of, roots = {}, [place.web(usb)] + place.others(usb)
        for s in songs:
            n = s.get("at") or s["rel"]
            p = next((p for p in (nfc(f"../{m}/{n}") for m in roots) if p in have), "")
            if p:
                rel_of[str(have[p])] = s["rel"]
        top = con.execute("SELECT id FROM Playlist WHERE title=? AND parentListId=0", (FOLDER,)).fetchone()
        rows = con.execute("SELECT id, nextListId, title, lastEditTime FROM Playlist WHERE parentListId=?",
                           top).fetchall() if top else []
        current, when = [], {}
        for lid, _, title, t in rows:
            ents = con.execute("SELECT id, nextEntityId, trackId FROM PlaylistEntity WHERE listId=?", (lid,)).fetchall()
            tid = {e: k for e, _, k in ents}
            current.append((nfc(title), [str(tid[e]) for e in chain([(e, n) for e, n, _ in ents])]))
            when[nfc(title)] = t if isinstance(t, (int, float)) else 0
        return listorder.read(ledger.one(app, f"engine@{uuid}"), current, rel_of, when)
    finally:
        con.close()


def names_there(usb, songs):
    """The artist and title the USB's Engine library shows for each Crate track now: {rel: [artist, title]}. None
    when the USB has no Engine library. Reads only (rownames.py)."""
    db = db_path(usb)
    if not os.path.isfile(db):
        return None
    con = sqlite3.connect(db, timeout=20)
    try:
        have = {nfc(p): [a or "", t or ""] for p, a, t in con.execute("SELECT path, artist, title FROM Track") if p}
    finally:
        con.close()
    out, roots = {}, [place.web(usb)] + place.others(usb)
    for s in songs:
        n = s.get("at") or s["rel"]
        p = next((p for p in (nfc(f"../{m}/{n}") for m in roots) if p in have), "")
        if p:
            out[s["rel"]] = have[p]
    return out


FILL = ("length", "bpm", "bpmAnalyzed", "year", "bitrate", "title", "artist", "album", "comment", "label", "remixer",
        "key")  # kept up to date only until the deck has analysed the track
EMPTY = ("title", "artist", "album", "year")  # after that, only where the library holds nothing


def said(missing):
    """The rows kept although their file is gone from the USB: said once, when it is first seen."""
    if not missing:
        return ""
    n = len(missing)
    return (f"; PROBLEM: {n} song{'' if n == 1 else 's'} in The Crate's folder on the USB {'is' if n == 1 else 'are'} "
            f"gone and couldn't be found by size (moved off the USB or deleted by hand?): "
            f"{'its row stays' if n == 1 else 'their rows stay'} in the library and playlists: "
            + ", ".join(os.path.basename(m) for m in missing[:5]) + ("..." if n > 5 else ""))


def chain(rows):
    """A linked list ([(id, next id)]) in its order."""
    nxt = dict(rows)
    start = set(nxt) - set(nxt.values())
    out, at = [], next(iter(start), 0) if len(start) == 1 else (min(nxt) if nxt else 0)
    while at in nxt and at not in out:
        out.append(at)
        at = nxt[at]
    return out + sorted(set(nxt) - set(out))  # (a broken chain: the rest after, never lost)



def bare(qc, lp, beat):
    """A row with nothing of its own: no beat grid, no hot cue, no main cue he set, no loop (a blob that can't be read
    counts as some)."""
    if beat:
        return False
    try:
        import cues
        if qc and any(cues.quick_parse(qc)[1][8:9]):  # (Engine's mark on a main cue set by hand)
            return False
        return not cues.engine_cues(qc, lp, 44100.0)
    except Exception:
        return False


def _song(p, t, a, n):
    """A Track row as twins.py reads a song."""
    return {"rel": os.path.basename(p or ""), "title": t or "", "artist": a or "", "length": n}


def file_there(usb, p):
    """A row's file is on this USB (a row's path starts at its "Engine Library": "../" this USB, "../../" off it)."""
    return bool(p) and p.startswith("../") and not p.startswith("../../") and os.path.isfile(os.path.join(usb, p[3:]))


PLAYED = ("isPlayed", "timeLastPlayed", "playedIndicator")  # a row's play history, as Engine keeps it


def played_onto(mine, theirs):
    """The play history of The Crate's row (mine) with a deck copy's (theirs) made one: played when either was, the
    newer last play kept, with its played mark."""
    def when(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return v or ""
    out = dict(mine)
    if theirs.get("isPlayed") and not mine.get("isPlayed"):
        out["isPlayed"] = theirs["isPlayed"]
    a, b = mine.get("timeLastPlayed"), theirs.get("timeLastPlayed")
    later = bool(b) and (not a or (type(when(a)) is type(when(b)) and when(b) > when(a)))
    if later:
        out["timeLastPlayed"] = b
    if theirs.get("playedIndicator") and (later or not mine.get("playedIndicator")):
        out["playedIndicator"] = theirs["playedIndicator"]
    return out


def deck_rows(con, inside, skip=(), given=()):
    """The deck's own rows (outside The Crate's folders, inside: their "../Folder/" starts; none streamed), by their
    base title: {base: [(id, song, bare, path)]}; bare: not analysed, never played, and no grid, cue or loop of its
    own. One The Crate had before (given: their ids) may be analysed and played too, but never hold only a cue of
    yours: a row not analysed gets The Crate's cues with its grid, over yours. The song has its file's size too
    ("size")."""
    import twins
    out = {}
    for i, p, t, a, n, done, beat, qc, lp, size, *played in con.execute(
            "SELECT t.id, t.path, t.title, t.artist, t.length, t.isAnalyzed, p.beatData, p.quickCues, p.loops, "
            f"t.fileBytes, {', '.join('t.' + c for c in PLAYED)} FROM Track t "
            "LEFT JOIN PerformanceData p ON p.trackId = t.id WHERE coalesce(t.streamingSource, '') = ''"):
        if i in skip or not p or nfc(p).startswith(inside):
            continue
        s = {**_song(p, t, a, n), "size": size}
        if twins._base(s):
            free = (done or bare(qc, lp, beat)) if i in given else \
                (not done and not any(played) and bare(qc, lp, beat))
            out.setdefault(twins._base(s), []).append((i, s, free, p))
    return out


# What tells of a row's file: kept of a deck's own row made The Crate's, for when The Crate's file goes again. When the
# row was added too, which nothing here changes: on a copied USB (the same library id) the row may be another song's.
DECK_FILE = ("path", "filename", "fileType", "fileBytes", "bitrate", "dateCreated", "isMetadataImported",
             "pdbImportKey", "dateAdded")


def deck_copy(deck, r, usb, was=None, taken=(), known=None):
    """The deck's own row for its copy of a song The Crate is about to add (r: its row's columns), or None: the one
    used for it before (was: by its name, or the name it had; the deck may have analysed it since, and he set cues on
    it: write() makes it The Crate's only while it has nothing of its own, _free()), else one that is the same song for
    sure (twins.py's rule: the same title and version, an artist shared, lengths within a second) and bare. Never one
    taken by another song, or whose file isn't on the USB (usb). The one used before only while it is still the file it
    was first used for (known: [its path, size, length] then; its tags may change with a rename): a row the deck has
    since pointed at another file, or one whose file changed size and length, is not."""
    import twins
    if was is not None and was not in taken and _used(deck, was, usb, known):
        return was
    s = _song(r["path"], r["title"], r["artist"], r["length"])
    got = [i for i, o, free, p in deck.get(twins._base(s), ()) if free and i not in taken
           and twins._same(s, o) == "sure" and file_there(usb, p)]
    return min(got) if got else None


def _free(deck, tid, r):
    """The path of a deck row that may become The Crate's (r: its row's columns): still bare, and as long as The
    Crate's file (the one used before is taken by its file, whatever it is called), or None."""
    import twins
    for rows in deck.values():
        for i, o, free, p in rows:
            if i == tid and free and o["length"] and r["length"] and \
                    abs(float(o["length"]) - float(r["length"])) <= twins.SURE:
                return p
    return None


def _used(deck, was, usb, known):
    """The deck's row was (the one used before) is still the one: its file on the USB, and still the file it was
    first used for (_still)."""
    return any(i == was and file_there(usb, p) and _still(o, p, known) for rows in deck.values() for i, o, _, p in rows)


def _still(o, p, known):
    """The deck's row (o, its path p, from deck_rows) is still the file The Crate first used it for (known: [its path,
    size, length] then), whatever its tags are now: the same path, and the same size or length (a tag written into the
    file changes its size only). One with no file kept is not (every row used has its file kept with it)."""
    import twins
    if not known:
        return False
    path, size, length = (list(known) + [None, None, None])[:3]
    if nfc(p or "") != nfc(path or ""):
        return False
    if size and o.get("size") and size != o["size"] and length and o.get("length"):
        return abs(float(length) - float(o["length"])) <= twins.SURE
    return True


def copies(con, crate, inside, usb):
    """A deck's own rows for its copy of one of The Crate's songs: {its row: The Crate's row}. Engine DJ reads a
    rekordbox export in (its own copies under /Contents), and The Crate later fetches the same song for its folder: the
    deck lists it twice, its playlists on the copy with no grid or cues (Dec 22: "CyberStep" twice on a USB). Only a
    row outside The Crate's folders (inside: their "../Folder/" starts), not analysed, with no grid, cue or loop, that
    is the same song for sure as exactly one of The Crate's rows (twins.py's rule: the same title and version, an
    artist shared, lengths within a second), its file on the USB (usb). crate: The Crate's rows' ids."""
    import twins
    ours = {}
    for i, p, t, a, n in con.execute(f"SELECT id, path, title, artist, length FROM Track WHERE id IN "
                                     f"({','.join('?' * len(crate))})", tuple(crate)) if crate else ():
        s = _song(p, t, a, n)
        if twins._base(s):
            ours.setdefault(twins._base(s), []).append((i, s))
    out = {}
    for base, rows in deck_rows(con, inside, skip=set(crate)).items():
        for i, s, free, p in rows:
            same = [k for k, o in ours.get(base, ()) if twins._same(s, o) == "sure"]
            if free and len(same) == 1 and file_there(usb, p):
                out[i] = same[0]
    return out


def inside_of(usb):
    """The starts of the paths of The Crate's folders on this USB (its folder, and the ones it had before)."""
    return tuple(nfc(f"../{m}/") for m in [place.web(usb)] + place.others(usb))


def crate_rows(con, inside):
    return {i for i, p in con.execute("SELECT id, path FROM Track") if p and nfc(p).startswith(inside)}


def lists_of(con, tid):
    """The titles of the playlists a row is in."""
    return [t for (t,) in con.execute("SELECT p.title FROM PlaylistEntity e JOIN Playlist p ON p.id = e.listId "
                                      "WHERE e.trackId=? ORDER BY p.title", (tid,))]


def copies_of(usb):
    """The dry run: the songs this USB's Engine library lists twice, a deck's own copy with nothing of its own beside
    The Crate's (copies()), nothing changed. [{"deck": its row, "crate": The Crate's row, "title", "artist",
    "deck_file", "crate_file" (paths on the USB), "lists": the deck copy's playlists, "cues": the cues on The Crate's
    row in Engine DJ (cues_on())}]; [] without a library."""
    db = db_path(usb)
    if not os.path.isfile(db):
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    try:
        info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
        if not info or info[0] != 3:
            return []
        inside = inside_of(usb)
        out = []
        for d, c in sorted(copies(con, crate_rows(con, inside), inside, usb).items()):
            (t, a, dp), (cp,) = (con.execute("SELECT title, artist, path FROM Track WHERE id=?", (d,)).fetchone(),
                                 con.execute("SELECT path FROM Track WHERE id=?", (c,)).fetchone())
            out.append({"deck": d, "crate": c, "title": t or "", "artist": a or "", "deck_file": dp[3:],
                        "crate_file": cp[3:], "lists": lists_of(con, d), "cues": cues_on(con, c, cp[3:])})
        return out
    finally:
        con.close()


def cues_on(con, tid, rel):
    """A row's own hot cues and loops as Engine DJ has them, every one (none left out the way a sync would): {key:
    {"ms" (on rekordbox's clock), "name"}}. One with no tempo to place it by (not analysed), or that can't be read,
    is at -1 ms: there, but where can't be told."""
    import cues
    got = con.execute("SELECT t.isAnalyzed, p.trackData, p.quickCues, p.loops FROM Track t LEFT JOIN PerformanceData p "
                      "ON p.trackId = t.id WHERE t.id=?", (tid,)).fetchone()
    if not got or not (got[2] or got[3]):
        return {}
    done, td, qc, lp = got
    try:
        rate = struct.unpack(">d", cues.unz(td)[:8])[0] if done and td else 0
        off = cues.CLOCK.get(rel, 0.0)
        out = {}
        for i, (label, pos, color) in enumerate(cues.quick_parse(qc)[0][:8] if qc else ()):
            if not (pos == -1.0 and color == bytes(4)):
                out[f"hot:{i}"] = {"ms": cues.eng_ms(pos, rate, off) if rate > 0 else -1, "name": label}
        for label, a, b, sa, sb, _ in cues.loops_parse(lp) if lp else ():
            if sa and sb and b > a:
                ms = cues.eng_ms(a, rate, off) if rate > 0 else -1
                out[f"mem:{ms}:{len(out)}"] = {"ms": ms, "name": label}
        return out
    except (struct.error, zlib.error, ValueError, IndexError, ZeroDivisionError):
        return {"hot:?": {"ms": -1, "name": ""}}  # (unreadable: counted as yours, never folded in with the safe ones)


MERGED = "dj-engine-merged.json"  # each merge's Undo: {its id: {"uuid", "label", "when", "backup", "rows": [...]}}


def _cell(v):
    return {"b64": base64.b64encode(v).decode()} if isinstance(v, bytes) else v


def _uncell(v):
    return base64.b64decode(v["b64"]) if isinstance(v, dict) and "b64" in v else v


def _merged(app):
    try:
        with open(os.path.join(app, MERGED)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep_merged(app, data):
    data = dict(sorted(data.items(), key=lambda kv: kv[1].get("when", 0))[-50:])  # (the last 50 kept)
    fd, tmp = tempfile.mkstemp(dir=app, prefix=".merged-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=0, sort_keys=True, ensure_ascii=False)
    os.replace(tmp, os.path.join(app, MERGED))


def _fold(con, uuid, tid, k):
    """One deck copy made one with The Crate's row: its playlist places pass to it (in the same spot; never twice in
    one list), its prepared spots too, its rating where The Crate's has none, its play history (played_onto), then
    its row goes (its file stays on the USB). Returns what Undo needs to put it back."""
    cols = [c for (_, c, *_) in con.execute("PRAGMA table_info(Track)")]
    track = dict(zip(cols, con.execute("SELECT * FROM Track WHERE id=?", (tid,)).fetchone()))
    pcols = [c for (_, c, *_) in con.execute("PRAGMA table_info(PerformanceData)")]
    perf = con.execute("SELECT * FROM PerformanceData WHERE trackId=?", (tid,)).fetchone()
    places = []
    for e, lid, ref, nxt in con.execute("SELECT id, listId, membershipReference, nextEntityId FROM PlaylistEntity "
                                        "WHERE trackId=? AND databaseUuid=?", (tid, uuid)).fetchall():
        prev = con.execute("SELECT id FROM PlaylistEntity WHERE nextEntityId=? AND listId=?", (e, lid)).fetchone()
        twice = con.execute("SELECT 1 FROM PlaylistEntity WHERE listId=? AND trackId=? AND databaseUuid=?",
                            (lid, k, uuid)).fetchone()
        places.append({"id": e, "list": lid, "ref": ref, "next": nxt, "prev": prev[0] if prev else None,
                       "moved": not twice})
        if twice:
            con.execute("DELETE FROM PlaylistEntity WHERE id=?", (e,))  # (the list's chain closes up: the schema's rule)
        else:
            con.execute("UPDATE PlaylistEntity SET trackId=? WHERE id=?", (k, e))
    prep = []
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='PreparelistEntity'").fetchone():
        there = con.execute("SELECT 1 FROM PreparelistEntity WHERE trackId=?", (k,)).fetchone()
        for i, n in con.execute("SELECT id, trackNumber FROM PreparelistEntity WHERE trackId=?", (tid,)).fetchall():
            prep.append({"id": i, "n": n, "moved": not there})
            con.execute("UPDATE PreparelistEntity SET trackId=? WHERE id=?", (k, i)) if not there else \
                con.execute("DELETE FROM PreparelistEntity WHERE id=?", (i,))
    rating = con.execute("SELECT rating FROM Track WHERE id=?", (k,)).fetchone()[0]
    con.execute("UPDATE Track SET rating=? WHERE id=? AND coalesce(rating, 0)=0", (track.get("rating"), k))
    have = [c for c in PLAYED if c in cols]  # its play history passes on too (the newer last play kept)
    played = dict(zip(have, con.execute(f"SELECT {', '.join(have)} FROM Track WHERE id=?", (k,)).fetchone())) \
        if have else {}
    now = played_onto(played, {c: track.get(c) for c in have})
    if now != played:
        con.execute(f"UPDATE Track SET {', '.join(c + '=?' for c in have)} WHERE id=?", (*[now[c] for c in have], k))
    con.execute("DELETE FROM Track WHERE id=?", (tid,))  # (its PerformanceData goes with it: the schema's rule)
    return {"crate": k, "track": {c: _cell(v) for c, v in track.items()},
            "perf": {c: _cell(v) for c, v in zip(pcols, perf)} if perf else None, "places": places, "prep": prep,
            "rating": rating, "rated": con.execute("SELECT rating FROM Track WHERE id=?", (k,)).fetchone()[0],
            "played": played, "played_now": now}


def _checked(con, db, saved, kept=None, undone=None):
    """The change kept, once it adds up: else taken back (or the library put back from its copy) with the reason.
    kept: saves its Undo, before the change is kept (never a change kept without its Undo: one that can't be saved
    leaves the change to be taken back); undone: drops that Undo again when the change isn't kept after all."""
    bad = con.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        con.execute("ROLLBACK")
        raise RuntimeError(f"the change didn't add up ({len(bad)} loose links); the library was left as it was")
    if kept:
        kept()
    try:
        con.execute("COMMIT")
    except Exception:
        if undone:
            undone()
        raise
    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        con.close()
        restore(saved, db)
        if undone:
            undone()
        raise RuntimeError("the library didn't pass its check after the change; put back as it was")


def _may(usb, backups):
    """Why this USB's Engine library may not be changed now ("" when it may)."""
    if not os.path.isfile(db_path(usb)):
        return "this USB has no Engine library"
    import usbroles, usbsongs
    if not usbroles.guard(os.path.dirname(os.path.abspath(backups)), usb, "Engine DJ"):
        return "it isn't your main USB or one you keep up to date"
    if usbsongs.running("engine"):
        return "Engine DJ is open on this Mac"
    return ""


def _edit(usb, backups, what, out, change):
    """One change of merge_copies() or unmerge() to this USB's Engine library, made the one way: only when it may be
    (_may), the decks' lock held (never while a USB sync writes the library), a version 3 library only, copied to the
    Mac first (dj-backups/), written in one go and kept only once it adds up (_checked). change(con, uuid, db, saved,
    app) makes it inside that write: None once it is kept (it calls _checked), else why nothing changed (taken back,
    its copy dropped). out: the answer; its "why" says where it stopped."""
    out["why"] = _may(usb, backups)
    if out["why"]:
        return out
    import decklock
    app = os.path.dirname(os.path.abspath(backups))
    try:  # (the deck runs' lock: never while a USB sync writes this library)
        lock = decklock.acquire(os.path.join(app, ".dj.lock"), exclusive=True, what=what)
    except decklock.Busy as e:
        out["why"] = e.why
        return out
    db, con = db_path(usb), None
    try:
        con = sqlite3.connect(db, timeout=20, isolation_level=None)
        con.execute("PRAGMA foreign_keys=ON")
        info = con.execute("SELECT uuid, schemaVersionMajor FROM Information").fetchone()
        if not info or info[1] != 3:  # (nothing written in a library The Crate doesn't know)
            out["why"] = f"this Engine library is version {info[1] if info else '?'}; The Crate knows version 3"
            return out
        import engineseen
        engineseen.note(app, usb)  # (the deck's own edits, up to now: what change() makes is The Crate's, its ours())
        con.execute("BEGIN IMMEDIATE")  # (first: nothing written between the copy and the change)
        saved = backup(db, backups, os.path.basename(usb.rstrip("/")))
        why = change(con, info[0], db, saved, app)
        if why is not None:
            con.execute("ROLLBACK")
            os.remove(saved)
            out["why"] = why
        return out
    except Exception as e:
        try:
            if con is not None and con.in_transaction:
                con.execute("ROLLBACK")
        except sqlite3.ProgrammingError:
            pass
        out["why"] = str(e) or type(e).__name__
        return out
    finally:
        if con is not None:
            con.close()
        decklock.release(lock)


def merge_copies(usb, backups, pairs=None):
    """Makes the songs listed twice one (copies_of()): the ones in pairs ([(deck row, The Crate's row)]), or all of
    them (None). Each pair is looked at again first and left alone unless it is still one copies() finds. The library
    is copied to the Mac first (dj-backups/), and what each one was is kept (dj-engine-merged.json) for unmerge().
    Returns {"merged": [(deck, crate)], "undo": its Undo's id ("" when nothing changed), "backup", "why"}."""
    out = {"merged": [], "undo": "", "backup": "", "why": ""}

    def change(con, uuid, db, saved, app):
        inside = inside_of(usb)
        now = copies(con, crate_rows(con, inside), inside, usb)
        want = now if pairs is None else {int(d): int(c) for d, c in pairs if now.get(int(d)) == int(c)}
        import engineseen
        seen = engineseen.times(app, uuid)  # (when the deck last changed each copy's cues: its Undo's row keeps it)
        rows = [dict(_fold(con, uuid, d, c), seen=seen.get(d)) for d, c in sorted(want.items())]
        if not rows:
            return "nothing to make one: each was changed since"
        undo, taken, n = f"{uuid}-{time.strftime('%Y%m%d-%H%M%S')}-{len(rows)}", _merged(app), 1
        while undo in taken:  # (two merges in one second each keep their own Undo)
            undo, n = f"{uuid}-{time.strftime('%Y%m%d-%H%M%S')}-{len(rows)}-{n}", n + 1
        rec = {"uuid": uuid, "label": os.path.basename(usb.rstrip("/")), "when": time.time(), "backup": saved,
               "rows": rows}

        def kept():
            data = _merged(app)
            data[undo] = rec
            _keep_merged(app, data)

        def undone():
            data = _merged(app)
            if data.pop(undo, None) is not None:
                _keep_merged(app, data)
        _checked(con, db, saved, kept, undone)
        engineseen.ours(app, usb, [r["crate"] for r in rows])  # (The Crate's own: never a deck's edit)
        out.update(merged=sorted(want.items()), undo=undo, backup=saved)
    return _edit(usb, backups, "Making Engine DJ's copies one", out, change)


def _put_place(con, uuid, tid, k, p):
    """A playlist place back on the deck copy's row: the same entry where it moved, else (one not moved, or whose
    entry left the list since, with The Crate's row) back in its old spot (at the end of the list when that spot
    changed since). Never twice in one list, nor in a list deleted since."""
    if con.execute("SELECT 1 FROM PlaylistEntity WHERE listId=? AND trackId=? AND databaseUuid=?",
                   (p["list"], tid, uuid)).fetchone():
        return 0
    if p["moved"] and con.execute("UPDATE PlaylistEntity SET trackId=? WHERE id=? AND trackId=? AND databaseUuid=?",
                                  (tid, p["id"], k, uuid)).rowcount:
        return 1
    if not con.execute("SELECT 1 FROM Playlist WHERE id=?", (p["list"],)).fetchone():
        return 0
    e = p["id"] if not con.execute("SELECT 1 FROM PlaylistEntity WHERE id=?", (p["id"],)).fetchone() else None
    spot = p["prev"] is not None and con.execute("SELECT 1 FROM PlaylistEntity WHERE id=? AND listId=? AND "
                                                 "nextEntityId=?", (p["prev"], p["list"], p["next"])).fetchone()
    first = p["prev"] is None and (not p["next"] or con.execute(
        "SELECT 1 FROM PlaylistEntity WHERE id=? AND listId=? AND id NOT IN (SELECT nextEntityId FROM PlaylistEntity "
        "WHERE listId=?)", (p["next"], p["list"], p["list"])).fetchone())
    if spot or first:
        nxt = p["next"]
    else:  # at the end
        nxt, last = 0, con.execute("SELECT id FROM PlaylistEntity WHERE listId=? AND nextEntityId=0",
                                   (p["list"],)).fetchone()
    cur = con.execute("INSERT INTO PlaylistEntity (id, listId, trackId, databaseUuid, nextEntityId, "
                      "membershipReference) VALUES (?, ?, ?, ?, ?, ?)", (e, p["list"], tid, uuid, nxt, p["ref"]))
    before = p["prev"] if spot else (None if first else (last[0] if last else None))
    if before is not None:
        con.execute("UPDATE PlaylistEntity SET nextEntityId=? WHERE id=?", (cur.lastrowid, before))
    return 1


def _put_prep(con, tid, k, p):
    """A prepared spot back on the deck copy's row: the same one where it moved, else a new one. Never twice: a row
    prepared already (the deck read its file in again, and it was prepared since) keeps its own, and the spot that
    moved leaves The Crate's row (it was the deck copy's)."""
    if con.execute("SELECT 1 FROM PreparelistEntity WHERE trackId=?", (tid,)).fetchone():
        if p["moved"]:
            con.execute("DELETE FROM PreparelistEntity WHERE id=? AND trackId=?", (p["id"], k))
        return
    if p["moved"] and con.execute("UPDATE PreparelistEntity SET trackId=? WHERE id=? AND trackId=?",
                                  (tid, p["id"], k)).rowcount:
        return
    free = not con.execute("SELECT 1 FROM PreparelistEntity WHERE id=?", (p["id"],)).fetchone()
    con.execute("INSERT INTO PreparelistEntity (id, trackId, trackNumber) VALUES (?, ?, ?)",
                (p["id"] if free else None, tid, p["n"]))


def _folded(*a, **k):
    """Sync history notes a merge's or a forget's own (safesync.folded): the sync's Undo leaves it as it is."""
    try:
        import safesync
    except ImportError:
        return
    safesync.folded(*a, **k)


def _put_back(con, uuid, r, onto=None):
    """One deck copy's row back from what merge_copies() kept of it (r): its row (a new id: Engine never gives one out
    twice) with its analysis, then its playlist places and prepared spots, and The Crate's row's rating and play
    history as they were. onto: a row of the deck copy's file there already (the deck read it in again), which gets
    its places only.
    Returns its row."""
    k, tid = r["crate"], onto
    if tid is None:
        t = {c: _uncell(v) for c, v in r["track"].items()}
        was = t.pop("id")
        if t.get("originDatabaseUuid") == uuid and t.get("originTrackId") == was:
            t["originDatabaseUuid"], t["originTrackId"] = None, None  # (its own: the schema's rule gives the new id)
        cols = [c for (_, c, *_) in con.execute("PRAGMA table_info(Track)") if c in t]
        tid = con.execute(f"INSERT INTO Track ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [t[c] for c in cols]).lastrowid
        if r["perf"]:
            pc = {c: _uncell(v) for c, v in r["perf"].items() if c != "trackId"}  # (the deck's own schema adds its row)
            con.execute(f"INSERT INTO PerformanceData (trackId, {', '.join(pc)}) VALUES (?{', ?' * len(pc)}) "
                        f"ON CONFLICT(trackId) DO UPDATE SET {', '.join(c + '=excluded.' + c for c in pc)}",
                        (tid, *pc.values()))
        con.execute("UPDATE Track SET lastEditTime=? WHERE id=?", (t.get("lastEditTime"), tid))  # (as it was)
    for p in r["places"]:
        _put_place(con, uuid, tid, k, p)
    for p in r["prep"]:
        _put_prep(con, tid, k, p)
    con.execute("UPDATE Track SET rating=? WHERE id=? AND rating IS ?", (r["rating"], k, r["rated"]))
    was, now = r.get("played") or {}, r.get("played_now") or {}
    if was != now and set(was) == set(now):  # (its play history as it was, unless the row was played since)
        cs = sorted(was)
        con.execute(f"UPDATE Track SET {', '.join(c + '=?' for c in cs)} WHERE id=? AND "
                    f"{' AND '.join(c + ' IS ?' for c in cs)}", (*[was[c] for c in cs], k, *[now[c] for c in cs]))
    return tid


def _crate_lists(con, lib):
    """The ids of The Crate's own playlists and folders on a deck (its folder, and the "My playlists" it made), all
    the way down: a song thrown back leaves those."""
    tops = dict(con.execute("SELECT id, title FROM Playlist WHERE parentListId=0"))
    roots = [i for i, n in tops.items() if n == FOLDER]
    own = ledger.mine_folder(lib.get("mine") or {}, tops)[0]
    if own is not None:
        roots.append(own)
    if not roots:
        return ()
    return tuple(i for (i,) in con.execute(
        f"WITH RECURSIVE sub(id) AS (SELECT id FROM Playlist WHERE id IN ({', '.join('?' * len(roots))}) UNION "
        f"SELECT p.id FROM Playlist p JOIN sub ON p.parentListId = sub.id) SELECT id FROM sub", roots))


def _hand_over(con, uuid, tid, to, rating, rated=None, skip=()):
    """When The Crate's row (tid) goes (a song thrown back) after a deck copy was made one with it: what it holds now
    passes to that copy's row put back (to), so nothing he did since the merge is lost. Its places in his own lists
    (skip: The Crate's own, which the song leaves), in the same spot, never twice in one list; its prepared spot,
    never twice; its rating (as it was before the put back) where he changed it since the merge (rated: what it was
    then) or the copy has none; its cues, loops and grid where the copy has none of its own."""
    theirs = f" AND listId NOT IN ({', '.join('?' * len(skip))})" if skip else ""
    con.execute("UPDATE PlaylistEntity SET trackId=? WHERE trackId=? AND databaseUuid=? AND listId NOT IN (SELECT "
                "listId FROM PlaylistEntity WHERE trackId=? AND databaseUuid=?)" + theirs, (to, tid, uuid, to, uuid, *skip))
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='PreparelistEntity'").fetchone() and \
            not con.execute("SELECT 1 FROM PreparelistEntity WHERE trackId=?", (to,)).fetchone():
        con.execute("UPDATE PreparelistEntity SET trackId=? WHERE id=(SELECT id FROM PreparelistEntity WHERE trackId=? "
                    "ORDER BY trackNumber, id LIMIT 1)", (to, tid))
    had = con.execute("SELECT rating FROM Track WHERE id=?", (to,)).fetchone()[0]
    if rating and rating != had and ((rated is not None and rating != rated) or not had):
        con.execute("UPDATE Track SET rating=? WHERE id=?", (rating, to))
    mine = con.execute("SELECT p.quickCues, p.loops FROM PerformanceData p WHERE trackId=?", (tid,)).fetchone()
    there = con.execute("SELECT t.isAnalyzed, p.beatData, p.quickCues, p.loops FROM Track t LEFT JOIN PerformanceData "
                        "p ON p.trackId = t.id WHERE t.id=?", (to,)).fetchone()
    if not mine or bare(mine[0], mine[1], None) or there[0] or not bare(there[2], there[3], there[1]):
        return  # (no cue of his on The Crate's row, or the copy has its own: the copy's stay)
    pc = [c for (_, c, *_) in con.execute("PRAGMA table_info(PerformanceData)") if c != "trackId"]
    got = dict(zip(pc, con.execute(f"SELECT {', '.join(pc)} FROM PerformanceData WHERE trackId=?", (tid,)).fetchone()))
    con.execute(f"INSERT INTO PerformanceData (trackId, {', '.join(pc)}) VALUES (?{', ?' * len(pc)}) "
                f"ON CONFLICT(trackId) DO UPDATE SET {', '.join(c + '=excluded.' + c for c in pc)}", (to, *got.values()))
    tc = [c for (_, c, *_) in con.execute("PRAGMA table_info(Track)") if c in ("isAnalyzed", "bpm", "bpmAnalyzed", "key")]
    con.execute(f"UPDATE Track SET {', '.join(c + '=(SELECT ' + c + ' FROM Track WHERE id=?)' for c in tc)} WHERE id=?",
                (*[tid] * len(tc), to))


def unmerge(usb, backups, undo, only=None):
    """Puts back what merge_copies() made one (undo: its id): each deck copy's row (a new id: Engine never gives one
    out twice) with its playlist places and prepared spots, and The Crate's row's rating as it was. One whose file
    left the USB, or that is back already, is left out, and keeps its Undo (the merge's Undo goes only once every
    part of it is back). `only`: the one deck copy's file (copies_of()'s deck_file) to put back, the rest left as
    they are. Returns {"back": how many, "why"}."""
    out = {"back": 0, "why": ""}
    app = os.path.dirname(os.path.abspath(backups))
    data = _merged(app)
    rec = data.get(undo)
    if not rec:
        out["why"] = "that merge's Undo is no longer kept"
        return out

    def change(con, uuid, db, saved, app):
        if uuid != rec["uuid"]:
            return "that merge was on another USB's library"
        left, back, at = [], {}, {}  # (each one not put back keeps its Undo: a throw-back of The Crate's row still
        # hands it its lists; back: each row put back, by the id it was; at: the time noted for that one's cues)
        for r in rec["rows"]:
            path = _uncell(r["track"].get("path")) or ""
            if (only is not None and nfc(path[3:]) != nfc(only)) or \
                    con.execute("SELECT 1 FROM Track WHERE path=?", (path,)).fetchone() or \
                    not os.path.isfile(os.path.join(usb, path[3:])):
                left.append(r)
                continue
            t = _put_back(con, uuid, r)
            back[t] = int(_uncell(r["track"].get("id")) or 0)
            if isinstance(r.get("seen"), (int, float)):
                at[t] = r["seen"]
            out["back"] += 1
        if not out["back"]:
            return ""
        _checked(con, db, saved)
        import engineseen
        engineseen.ours(app, usb, {t: w or t for t, w in back.items()}, at=at)  # (each row back: its old row's
        # time, as noted before the merge; never the time the put back stamps)
        if left:  # (dropped only once the put back is kept: one stopped before leaves the Undo as it was)
            data[undo] = {**rec, "rows": left}
        else:
            data.pop(undo)
        _keep_merged(app, data)
    return _edit(usb, backups, "Putting Engine DJ's copies back", out, change)


def lists_in(con, top, uuid, wanted, lib, fresh, hold, forget, now, swap=None, plan=None, orders=None):
    """The lists inside The Crate's folder, in step with what he did there (ledger.plan). Only the differences are
    written: a song in or out, the order of the songs or the lists. Returns how many lists the folder holds.
    `plan`: another planner, current -> (final, delete, renames): your own playlists' folder (ledger.mine)."""
    rows = con.execute("SELECT id, nextListId, title FROM Playlist WHERE parentListId=?", (top,)).fetchall()
    title = {i: nfc(t) for i, _, t in rows}
    order = chain([(i, n) for i, n, _ in rows])
    by_name = {title[i]: i for i in order}
    members = {}
    for lid in order:
        ents = con.execute("SELECT id, nextEntityId, trackId FROM PlaylistEntity WHERE listId=?", (lid,)).fetchall()
        tid = {e: t for e, _, t in ents}
        members[lid] = [(e, tid[e]) for e in chain([(e, n) for e, n, _ in ents])]
    current = [(title[i], [t for _, t in members[i]]) for i in order]
    if plan:
        final, delete, renames = plan(current)
    else:
        (final, delete), renames = ledger.plan(lib, current, wanted, fresh, hold, forget, swap, orders), []
    for old, name in renames:  # (a playlist of yours renamed in The Crate: the same list, its new name)
        con.execute("UPDATE Playlist SET title=?, lastEditTime=? WHERE id=?", (name, now, by_name[old]))
        by_name[name] = by_name.pop(old)
    for name in delete:  # a list The Crate made that holds nothing of his any more
        con.execute("DELETE FROM Playlist WHERE id=?", (by_name.pop(name),))  # (its rows go with it: the schema's rule)
    for name, keys in final:
        keys = [int(k) for k in keys]
        if name not in by_name:
            by_name[name] = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, "
                                        "lastEditTime, isExplicitlyExported) VALUES (?, ?, 1, 0, ?, 1)",
                                        (name, top, now)).lastrowid
            members[by_name[name]] = []
        lid = by_name[name]
        was = members[lid]
        if [t for _, t in was] == keys:
            continue
        ent = {t: e for e, t in was}
        for e, t in was:
            if t not in keys:
                con.execute("DELETE FROM PlaylistEntity WHERE id=?", (e,))
        for t in keys:
            if t not in ent:
                ent[t] = con.execute("INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId, "
                                     "membershipReference) VALUES (?, ?, ?, 0, 0)", (lid, t, uuid)).lastrowid
        chain_ = [ent[t] for t in keys]
        for e, n in zip(chain_, chain_[1:] + [0]):
            con.execute("UPDATE PlaylistEntity SET nextEntityId=? WHERE id=? AND nextEntityId IS NOT ?", (n, e, n))
        con.execute("UPDATE Playlist SET lastEditTime=? WHERE id=?", (now, lid))
    want_order = [by_name[n] for n, _ in final]
    rows = con.execute("SELECT id, nextListId FROM Playlist WHERE parentListId=?", (top,)).fetchall()
    if chain(rows) != want_order and set(want_order) == {i for i, _ in rows}:
        # (each list's next one, unique per folder: first moved out of the way, then set)
        con.executemany("UPDATE Playlist SET nextListId=? WHERE id=?", [(-i, i) for i in want_order])
        con.executemany("UPDATE Playlist SET nextListId=? WHERE id=?", zip(want_order[1:] + [0], want_order))
    return len(final)


OPEN = "open on this Mac, so this USB's library was left alone; it catches up when you close it"


def write(usb, songs, lists, backups, mine=(), order=None):
    """Brings the USB's Engine library in step. Returns a short line for the log, or "" when nothing changed or
    the USB has no Engine library (a deck makes one the first time the USB is plugged into it). While Engine DJ is
    open on this Mac nothing is written (as rekordbox's: the app's next run when it closes, app.rekordbox_closes).
    `order`: {list: [rels]}, the order he gave a list in any library (listorder.py)."""
    db = db_path(usb)
    if not os.path.isfile(db):
        return ""
    import usbroles  # only your main USB or one you keep up to date (by its id, never its name)
    if not usbroles.guard(os.path.dirname(os.path.abspath(backups)), usb, "Engine DJ"):
        return ""
    import usbsongs  # (the same check as a song's own edits: the Mac app may hold this library open and write it)
    if usbsongs.running("engine"):
        return OPEN
    music = place.web(usb)  # The Crate's folder on this USB (place.py: yours to pick)
    on_usb = [(s, os.path.join(place.folder(usb), s.get("at") or s["rel"])) for s in songs]
    on_usb = [(s, p) for s, p in on_usb if os.path.isfile(p)]
    coming = {s["rel"] for s in songs}  # library songs, on the USB or still to come
    label = os.path.basename(usb.rstrip("/"))
    saved = backup(db, backups, label)
    con = sqlite3.connect(db, timeout=20, isolation_level=None)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        info = con.execute("SELECT uuid, schemaVersionMajor, schemaVersionMinor FROM Information").fetchone()
        if not info or info[1] != 3:
            raise RuntimeError(f"this Engine library is version {info[1] if info else '?'}; The Crate knows version 3 "
                               "and left it alone")
        uuid = info[0]
        app = os.path.dirname(os.path.abspath(backups))  # the app's folder (the lists' and the USB's records)
        key = f"engine@{uuid}"
        lib = ledger.one(app, key)
        import engineseen
        engineseen.note(app, usb)  # (the deck's own edits, up to now: the cues this write puts in are The Crate's)
        con.execute("BEGIN IMMEDIATE")
        before = con.total_changes
        now = int(time.time())
        kept = marks(backups)
        was_kept = set(kept)
        have, ours = {}, set()  # (ours: the rows whose analysis is The Crate's, not a deck's)
        sizes = dict(con.execute("SELECT id, fileBytes FROM Track"))
        for i, p, a, d in con.execute("SELECT t.id, t.path, t.isAnalyzed, p.beatData FROM Track t "
                                      "LEFT JOIN PerformanceData p ON p.trackId = t.id"):
            if p:
                by_us = bool(a) and print_of(d) in kept
                have[nfc(p)] = (i, bool(a) and not by_us)
                if by_us:
                    ours.add(i)
        ids, added, by_deck, ready = {}, 0, 0, 0
        fresh, forget, hold = set(), set(), set()
        cued, made = set(), set()  # (the rows whose cues this write puts in, and the rows it makes: engineseen.ours)
        adopted, returned = set(), 0  # (the deck's own bare rows made The Crate's, and how many went back to its file)
        deck_was = {i: d for i, d in (lib.get("deck_was") or {}).items() if int(i) in sizes}  # ({row: DECK_FILE's, as
        # they were on the deck's own row}: each one made The Crate's, now or before)
        given = {int(i) for i, d in deck_was.items() if d.get("back") or int(i) in ours}  # (back at the deck's file
        # since: give_back(); an Undo takes that note back, but The Crate's own grid is still on the row)
        looked, wrote = energy.Look(app, key, usb=True), {}  # (energy.py: "Energy N"; an Engine DJ library is a USB's)
        deck, reused, reused_was = None, {}, lib.get("deck_rows") or {}  # (the deck's own copies used as they are, from
        # before a bare one became The Crate's: deck_copy())
        files_was, files = lib.get("deck_files") or {}, {}  # (each one's file when first used: [path, size, length])
        claimed = {k: v for k, v in reused_was.items() if k in coming}  # (each kept for its song: never another's)
        was_covers, seen_covers, art_ids = covers_of(backups), {}, {}

        def art_id(h):
            """The AlbumArt row of a cover (by its hash, as the deck keeps it: one row for each picture)."""
            if h not in art_ids:
                no_cover()  # (first: in a new library the first picture would take id 1, the "no cover" row's)
                got = con.execute("SELECT id FROM AlbumArt WHERE hash=? ORDER BY id LIMIT 1", (h,)).fetchone()
                art_ids[h] = got[0] if got else con.execute(
                    "INSERT INTO AlbumArt (hash, albumArt) VALUES (?, NULL)", (h,)).lastrowid
            return art_ids[h]

        def no_cover():
            """The "no cover" row (id 1, empty), which a library the deck has only just made doesn't have yet (the
            deck adds it with its first track); every track without a cover points at it."""
            if not con.execute("SELECT 1 FROM AlbumArt WHERE id=1").fetchone():
                con.execute("INSERT INTO AlbumArt (id, hash, albumArt) VALUES (1, NULL, NULL)")
            return 1

        def analyse(tid, s, fresh):
            """The Crate's analysis into the row: all of it on a row no deck has analysed, only the grid, length and
            waveform on one it analysed before (cue points set since stay)."""
            g, wave = grid_of(s)
            if not g:
                return False
            cols = analysed(g, s.get("musical_key"), wave)
            kept.add(print_of(cols["beatData"]))
            if not fresh:
                cols = {c: v for c, v in cols.items() if c in ("trackData", "beatData", "overviewWaveFormData")}
                now = con.execute(f"SELECT {', '.join(cols)} FROM PerformanceData WHERE trackId=?", (tid,)).fetchone()
                cols = {c: v for (c, v), o in zip(cols.items(), now or [None] * len(cols)) if v is not None and v != o}
            if cols:
                con.execute(f"INSERT INTO PerformanceData (trackId, {', '.join(cols)}) VALUES (?{', ?' * len(cols)}) "
                            f"ON CONFLICT(trackId) DO UPDATE SET {', '.join(c + '=excluded.' + c for c in cols)}",
                            (tid, *cols.values()))
            if fresh:
                con.execute("UPDATE Track SET isAnalyzed=1 WHERE id=?", (tid,))
                ours.add(tid)
                cued.add(tid)
            return True
        # (a row left at a place the folder had before follows its file, the same way)
        by = layout.rows(have, tuple(f"../{m}/" for m in [music] + place.others(usb)))
        there = lambda p: os.path.isfile(os.path.join(usb, p[3:]))
        # (the same place under the old folder first; a match by file name alone is for a move inside the folder)
        same = layout.same(by, have, [s for s, _ in on_usb], lambda s: [
            nfc(f"../{m}/{n}") for n in (s.get("at") or s["rel"], s.get("was")) if n for m in place.others(usb)], there)
        for s, usb_file in on_usb:
            r = row(s, usb_file, music)
            g = grid_of(s)[0]
            if g:  # the row shows the tempo of the grid it plays with
                r["bpm"], r["bpmAnalyzed"] = int(round(g["bpm"])), float(g["bpm"])
            old = nfc(f"../{music}/{s['was']}") if s.get("was") else ""
            if r["path"] not in have and old not in have:  # filed into another folder on the USB (layout.py)
                old = same.get(s["rel"]) or layout.old(by, s, r["path"], there)
            if r["path"] not in have and old not in have:  # moved or renamed by hand: the one lost row of its size
                live, inside = set(ids.values()), nfc(f"../{music}/")
                lost = [p for p, (tid, _) in have.items() if p.startswith(inside) and tid not in live
                        and sizes.get(tid) == r["fileBytes"] and not there(p)]
                old = lost[0] if len(lost) == 1 else old
            if old in have and r["path"] not in have:  # the file moved: the same track, cues and all, at its new place
                # (or became another kind of file with the same sound: a FLAC that is now an AIFF, aiff.py)
                con.execute("UPDATE Track SET path=?, filename=?, fileType=?, fileBytes=?, bitrate=COALESCE(?, bitrate) "
                            "WHERE id=?", (r["path"], r["filename"], r["fileType"], r["fileBytes"], r["bitrate"], have[old][0]))
                have[r["path"]] = have.pop(old)
            pic, pic_was = cover(usb, usb_file, s.get("at") or s["rel"], was_covers, seen_covers)
            if r["path"] not in have:
                # the deck's own copy of this song, with nothing of its own (Engine DJ read a rekordbox export in): no
                # second row (the deck would list it twice); that row becomes The Crate's, at its file, then goes on
                # as one of its rows below. One used before that has something of its own now is used as it is
                if deck is None:
                    deck = deck_rows(con, inside_of(usb), given=given)
                names = (s["rel"], s.get("was"))  # (the one used before follows the song through a rename)
                keyed = reused_was.get(s["rel"]) or (reused_was.get(s["was"]) if s.get("was") else None)
                twin = deck_copy(deck, r, usb, keyed, set(ids.values()) | {v for k, v in claimed.items() if k not in names},
                                 files_was.get(str(keyed)))
                free = _free(deck, twin, r) if twin else None
                if free:  # (what tells of the file, as on a new row; its rating, and its place in your lists, stay)
                    deck_was[str(twin)] = dict(zip(DECK_FILE, con.execute(
                        f"SELECT {', '.join(DECK_FILE)} FROM Track WHERE id=?", (twin,)).fetchone()))
                    con.execute("UPDATE Track SET path=?, filename=?, fileType=?, fileBytes=?, bitrate=COALESCE(?, bitrate), "
                                "dateCreated=?, isMetadataImported=1, pdbImportKey=0 WHERE id=?",
                                (r["path"], r["filename"], r["fileType"], r["fileBytes"], r["bitrate"],
                                 s.get("mtime") or now, twin))
                    have[r["path"]] = have.pop(nfc(free), (twin, False))
                    sizes[twin] = r["fileBytes"]
                    adopted.add(twin)
                    if keyed != twin:
                        fresh.add(twin)  # (new to The Crate's lists)
                elif twin:  # (only ever the one used before)
                    ids[s["rel"]] = reused[s["rel"]] = twin
                    files[str(twin)] = files_was.get(str(twin))
                    continue
            if r["path"] in have:
                tid, done = have[r["path"]]
                ids[s["rel"]] = tid
                # its cover, the one in the song's tags (as rekordbox shows it): a row pointing at another picture,
                # or at none, is put right; one whose cover left the song's tags goes back to "no cover"
                art = con.execute("SELECT t.albumArtId, a.hash FROM Track t LEFT JOIN AlbumArt a ON a.id = t.albumArtId "
                                  "WHERE t.id=?", (tid,)).fetchone()
                want = art_id(pic) if pic else (no_cover() if pic_was and art[1] == pic_was else art[0])
                if want != art[0]:
                    con.execute("UPDATE Track SET albumArtId=? WHERE id=?", (want, tid))
                by_deck += 1 if done else 0
                if not done:
                    ready += analyse(tid, s, tid not in ours)
                # a song the deck has analysed keeps what the deck holds: only its genre follows, and a name, artist,
                # album or year the library had none of (filled in since: details.py), and a name fixed on the page
                # (naming.py) where the deck still shows the old one
                cols = ["genre", *EMPTY] if done else ["genre", *FILL]
                old = con.execute(f"SELECT {', '.join(cols)} FROM Track WHERE id=?", (tid,)).fetchone()
                fixed = naming.follows(s, old[cols.index("title")], old[cols.index("artist")])
                diff = {c: r[c] for c, o in zip(cols, old) if r[c] != o and not (r[c] in (None, "") and o in (None, ""))
                        and not (r[c] in (None, "") and (c not in ("genre", "bpm", "bpmAnalyzed") or str(tid) in
                                                         deck_was))  # (a tempo The Crate isn't sure of any more is
                        # taken back: the deck finds its own on load; never the deck's, on a row that was its own)
                        and not (done and c in EMPTY and o not in (None, "", 0) and c not in fixed)
                        and c not in (s.get("hand") or ())}  # a name you typed in Engine DJ stays (rownames.py)
                if diff:
                    con.execute(f"UPDATE Track SET {', '.join(c + '=?' for c in diff)} WHERE id=?", (*diff.values(), tid))
                # energy, as Lexicon writes it: only where the Comment is empty or still exactly what The Crate wrote
                # there last, and the song's own file has no comment (that one is the song's); yours stays
                if not s.get("comment"):
                    now_said = con.execute("SELECT comment FROM Track WHERE id=?", (tid,)).fetchone()[0] or ""
                    to = looked.row(s, now_said)  # (an "Energy N" you typed in Engine DJ: your rating, at looked.keep())
                    if to is not None:
                        con.execute("UPDATE Track SET comment=? WHERE id=?", (to, tid))
                        wrote[s["rel"]] = to
                continue
            if not r["comment"] and s.get("energy_tag"):
                r["comment"] = wrote[s["rel"]] = s["energy_tag"]
            r.update({"albumArtId": art_id(pic) if pic else no_cover(), "rating": 0, "isPlayed": 0, "isAnalyzed": 0, "isAvailable": 1,
                      "dateCreated": s.get("mtime") or now, "dateAdded": now, "isMetadataOfPackedTrackChanged": 0,
                      "isPerfomanceDataOfPackedTrackChanged": 0, "isMetadataImported": 1, "pdbImportKey": 0,
                      "isBeatGridLocked": 0, "streamingFlags": 0, "explicitLyrics": 0, "lastEditTime": now,
                      "composer": "", "albumArt": ""})
            cur = con.execute(f"INSERT INTO Track ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))
            ids[s["rel"]] = cur.lastrowid
            fresh.add(cur.lastrowid)
            made.add(cur.lastrowid)
            added += 1
            ready += analyse(cur.lastrowid, s, True)
        # (one not on the USB this run, still in the library: kept for when its file is back, its lists as they are)
        seen = {n for s, _ in on_usb for n in (s["rel"], s.get("was")) if n}
        for k, v in claimed.items():
            if k not in seen and k not in reused and v not in reused.values() and \
                    con.execute("SELECT 1 FROM Track WHERE id=?", (v,)).fetchone():
                reused[k] = v
                hold.add(v)
                if files_was.get(str(v)):
                    files[str(v)] = files_was[str(v)]
        if reused:
            lib["deck_rows"] = reused
        else:
            lib.pop("deck_rows", None)
        files = {k: v for k, v in files.items() if v}
        if files:
            lib["deck_files"] = files
        else:
            lib.pop("deck_files", None)
        # A row in The Crate's own folder whose file The Crate itself took off the USB (a song you threw back) goes
        # too, the same as in the USB's rekordbox library: a deck would only show it as a missing file. A file that
        # left some other way (moved, renamed or deleted by hand) is looked for by its size and name and its row
        # follows it; one not found keeps its row and its playlists (said once in the log). Only rows of that
        # folder, never a song of your own or a friend's, and only while the folder and some of its songs are seen.
        # A row that was the deck's own first never goes with The Crate's file: it goes back to the deck's (deck_has).
        gone, followed, missing, swap = 0, 0, [], {}
        merged, put_back, crate_lists = None, [], None  # (deck copies made one with a row of The Crate's: merge_copies())

        def deck_has(tid):
            """The deck's own file (its path) of a row made The Crate's, while that is on the USB; else "" (also when
            the note is another row's: a copied USB)."""
            was = deck_was.get(str(tid)) or {}
            mine = was.get("dateAdded") == con.execute("SELECT dateAdded FROM Track WHERE id=?", (tid,)).fetchone()[0]
            return nfc(was["path"]) if was and mine and file_there(usb, was["path"]) else ""

        def give_back(tid, p, at):
            """The Crate's file of a row that was the deck's own is gone (p, at in its folder): the row is at the deck's
            file again, its places in your lists, rating and cues as they are; it leaves only The Crate's lists. False
            when that file is gone too, or the deck has it in another row by now."""
            q = deck_has(tid)
            if not q or q in have:
                return False
            con.execute(f"UPDATE Track SET {', '.join(c + '=?' for c in DECK_FILE)} WHERE id=?",
                        (*[deck_was[str(tid)][c] for c in DECK_FILE], tid))
            deck_was[str(tid)]["back"] = 1  # (it may be The Crate's again, whatever is on it by then: given)
            have[q] = have.pop(p)
            _folded("engine", usb, gone=tid, drop=os.path.join(place.folder(usb), at))  # (as a song only taken out)
            return True

        if on_usb and os.path.isdir(place.folder(usb)):
            live, inside, found, stays = set(ids.values()), nfc(f"../{music}/"), None, None
            for p, (tid, _) in list(have.items()):
                if tid in live or not p.startswith(inside) or there(p):
                    continue
                at = p[len(inside):]
                if usbcopy.took(app, place.folder(usb), at):
                    if stays is None:
                        import twins
                        stays = twins.handed(app)
                    keep = twins.stay(stays, at, sizes.get(tid))
                    if keep in coming and keep not in ids:  # one of the same song twice whose kept copy isn't on
                        hold.add(tid)  # the USB yet: its row waits for it, so nothing you gave it is lost
                        continue
                    k = ids.get(keep)
                    if not (k and k != tid) and give_back(tid, p, at):
                        returned += 1
                        continue
                    if merged is None:
                        merged = {}
                        for u, rec in _merged(app).items():
                            for x in rec.get("rows") or () if rec.get("uuid") == uuid else ():
                                merged.setdefault(x.get("crate"), []).append((u, x))
                    rating, back = con.execute("SELECT rating FROM Track WHERE id=?", (tid,)).fetchone()[0], []
                    for u, x in merged.get(tid, ()):  # a deck copy made one with it: the deck's row back first, with
                        path = _uncell(x["track"].get("path"))  # your playlists' places on it (its file is the deck's)
                        onto = con.execute("SELECT id FROM Track WHERE path=?", (path,)).fetchone()
                        back.append((_put_back(con, uuid, x, onto[0] if onto else None), x))
                        _folded("engine", usb, live=back[-1][0], new=True)  # (all of it: the merge's own undone)
                        put_back.append((u, _uncell(x["track"].get("id")), tid))
                    again = have.get(deck_has(tid))
                    if again and not back:  # (the deck read its own file in again since: that row takes over)
                        back.append((again[0], {}))
                    if back and not (k and k != tid):  # (and what you gave it since: your lists, cues, rating)
                        if crate_lists is None:
                            crate_lists = _crate_lists(con, lib)
                        _hand_over(con, uuid, tid, back[0][0], rating, back[0][1].get("rated"), crate_lists)
                    if k and k != tid:  # one of the same song twice: its places pass to the copy that stays (same
                        con.execute("UPDATE PlaylistEntity SET trackId=? WHERE trackId=? AND databaseUuid=? AND "  # spot)
                                    "listId NOT IN (SELECT listId FROM PlaylistEntity WHERE trackId=? AND "
                                    "databaseUuid=?)", (k, tid, uuid, k, uuid))
                        con.execute("UPDATE Track SET rating=(SELECT rating FROM Track WHERE id=?) WHERE id=? AND "
                                    "coalesce(rating, 0)=0", (tid, k))
                        swap[tid] = k
                    if (k and k != tid) or back:  # (a merge: it stays merged after an Undo)
                        _folded("engine", usb, gone=tid, live=k if k and k != tid else None)
                    else:  # (only taken out: an Undo puts it back while its file is there)
                        _folded("engine", usb, gone=tid, drop=os.path.join(place.folder(usb), at))
                    con.execute("DELETE FROM PlaylistEntity WHERE trackId=? AND databaseUuid=?", (tid, uuid))
                    con.execute("DELETE FROM Track WHERE id=?", (tid,))  # (its cues and grid go with it: the schema's rule)
                    del have[p]
                    deck_was.pop(str(tid), None)
                    forget.add(tid)
                    gone += 1
                    continue
                if found is None:
                    found = usbcopy.files(place.folder(usb))
                    taken = {q[len(inside):] for q in have if q.startswith(inside)}
                to = usbcopy.find(found, sizes.get(tid), os.path.basename(at), taken)
                if to:
                    q = nfc(f"../{music}/{to}")
                    con.execute("UPDATE Track SET path=?, filename=? WHERE id=?", (q, os.path.basename(to), tid))
                    have[q] = have.pop(p)
                    taken.add(to)
                    hold.add(tid)  # (its lists stay as they are until the song is seen there again)
                    followed += 1
                    continue
                if give_back(tid, p, at):
                    returned += 1
                    continue
                hold.add(tid)
                missing.append(at)
        new_missing = sorted(set(missing) - set(lib.get("missing", [])))
        lib["missing"] = sorted(missing)
        if deck_was:
            lib["deck_was"] = deck_was
        else:
            lib.pop("deck_was", None)
        # The Crate's folder of playlists: made once (not again if you deleted it), then each list inside it kept in
        # step with what you did there (ledger.py): your additions, removals, order and deleted lists stay.
        wanted = [(nfc(n), [ids[s["rel"]] for s in items if s["rel"] in ids]) for n, items in lists]
        wanted = [(n, t) for n, t in wanted if t]
        top = con.execute("SELECT id FROM Playlist WHERE title=? AND parentListId=0", (FOLDER,)).fetchone()
        if top:
            top = top[0]
        elif "lists" not in lib:
            top = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                              "isExplicitlyExported) VALUES (?, 0, 1, 0, ?, 1)", (FOLDER, now)).lastrowid
        lists_now = lists_in(con, top, uuid, wanted, lib, fresh, hold, forget, now, swap,
                             orders={nfc(n): [ids[r] for r in rels if r in ids] for n, rels in (order or {}).items()}) if top else 0
        # your own playlists (myplaylists.py): their own folder, "My playlists", the same as in The Crate
        # (None: your playlists couldn't be read this time, so their folder is left exactly as it is)
        rec = lib.setdefault("mine", {}) if mine is not None else {}
        mine = [(i, nfc(n), [ids[r] for r in rels if r in ids]) for i, n, rels in mine or ()]
        # (only the folder The Crate made: one of yours called "My playlists" is never touched)
        own, own_name = ledger.mine_folder(rec, dict(con.execute("SELECT id, title FROM Playlist WHERE parentListId=0")))
        if own is None and ledger.makes(mine):
            own = con.execute("INSERT INTO Playlist (title, parentListId, isPersisted, nextListId, lastEditTime, "
                              "isExplicitlyExported) VALUES (?, 0, 1, 0, ?, 1)", (own_name, now)).lastrowid
            ledger.mine_made(rec, own, own_name)
        if own is not None:
            lists_in(con, own, uuid, (), lib, fresh, hold, forget, now,
                     plan=lambda current: ledger.mine(rec, current, mine, hold))
        changed = con.total_changes - before
        looked.keep()
        if seen_covers != was_covers:
            keep_covers(backups, seen_covers)
        if kept != was_kept:
            remember(backups, kept)  # (before the change is kept: a fingerprint too many does no harm, one missing would)
        if not changed:
            con.execute("ROLLBACK")
            os.remove(saved)  # nothing changed: no need for the copy (The Crate's own backup, made just above)
            ledger.keep(app, key, lib)  # (what is missing, and the first look's record)
            return said(new_missing).lstrip("; ")
        bad = con.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            con.execute("ROLLBACK")
            raise RuntimeError(f"the change didn't add up ({len(bad)} loose links); the library was left as it was")
        noted = ledger.one(app, key)
        if adopted:  # (just before: a run stopped after the commit still knows the deck's files)
            ledger.keep(app, key, {**noted, "deck_was": deck_was})
        pend = energy.pending(app, key, wrote)  # (just before: a run stopped after the commit still knows them as its own)
        try:
            con.execute("COMMIT")
        except Exception:
            energy.unpend(app, key, wrote, pend)  # (not written: taken back)
            if adopted:
                ledger.keep(app, key, noted)
            raise
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            con.close()
            restore(saved, db)
            energy.unpend(app, key, wrote, pend)  # (put back as it was: none of them is there)
            if adopted:
                ledger.keep(app, key, noted)
            raise RuntimeError("the library didn't pass its check after the change; put back as it was")
        ledger.keep(app, key, lib)  # what The Crate put where, once it is in the library (never before)
        energy.mark(app, key, wrote)
        # (The Crate's own cues: never a deck's edit; a row made The Crate's had none, whenever Engine DJ read it in;
        # one it had before keeps the time noted for its cues)
        engineseen.ours(app, usb, cued | adopted, fresh=made & cued, at=dict.fromkeys(adopted - given, 0.0))
        if put_back:  # (each one put back: no longer for Undo; one left over is harmless, Undo skips a row that's back)
            data = _merged(app)
            for u, i, k in put_back:
                if u in data:
                    data[u]["rows"] = [x for x in data[u]["rows"] if (_uncell(x["track"].get("id")), x["crate"]) != (i, k)]
            _keep_merged(app, {u: rec for u, rec in data.items() if rec.get("rows")})
        try:  # macOS leaves a "._m.db" note beside a file it wrote on a USB; the deck has no use for it
            os.remove(os.path.join(os.path.dirname(db), "._m.db"))
        except OSError:
            pass
        total = len(ids)
        return (f"{total} tracks in the library ({added} new, {ready} analysed by The Crate, {by_deck} by the deck), "
                f"{lists_now} playlists in \"{FOLDER}\"" + (f"; {gone} taken out (no longer on the USB)" if gone else "")
                + (f"; {len(adopted)} of the deck's own rows now The Crate's" if adopted else "")
                + (f"; {returned} back to the deck's own file (The Crate's is gone)" if returned else "")
                + (f"; {followed} followed to where you moved or renamed them" if followed else "")
                + (f"; {len(wrote)} energy rating{'s' if len(wrote) != 1 else ''} written" if wrote else "") + said(new_missing))
    except Exception:
        try:  # (a library that failed its check was closed and put back above: nothing is left to roll back, and
            if con.in_transaction:  # asking a closed one would hide the real reason behind "closed database")
                con.execute("ROLLBACK")
        except sqlite3.ProgrammingError:
            pass
        raise
    finally:
        con.close()


if __name__ == "__main__":
    import sys, dj, genres, keeplists
    d, src, usb = sys.argv[1:4]
    songs = dj.library(d, src)
    lists = keeplists.hold(d, src, songs, dj.playlists(songs, genres.load(d)), [], dj.SOUNDCLOUD, rows=dj.listing(d),
                           save_it=False)[0]  # (a list cut short keeps its last songs here too: keeplists.py)
    print(write(usb, songs, lists, os.path.join(d, "dj-backups")) or "nothing to change")
