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
Never touches the music files, and never takes a track out, with two exceptions: a row in The Crate's own folder
whose file The Crate itself took off the USB (a song you threw back; usbcopy.py), which a deck would only show as
missing; and a deck's own row for its copy of one of The Crate's songs that holds nothing of its own (copies()),
whose playlist places pass to The Crate's row, so the song shows once, with its grid and cues. A file you moved or renamed there is found by its size (and name) and its row follows it, cues and all;
one that can't be found keeps its row, with a PROBLEM line in the log. Before any change
the library file is copied to the Mac (dj-backups/, the last 20 kept). Works only on the library version it knows
(3.x); anything else is left alone with a line in the log. Standard library only."""
import base64, hashlib, json, math, os, shutil, sqlite3, struct, subprocess, tempfile, time, unicodedata, zlib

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
    shutil.copy2(db, out)
    mine = sorted(f for f in os.listdir(folder) if f.startswith(label + "-m-") and f.endswith(".db"))
    for old in mine[:-20]:
        os.remove(os.path.join(folder, old))
    return out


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
    Engine's clock): two markers, 4 beats before the first and the first past the end, beat 0 on a downbeat."""
    ticks = beats.times(g, "engine")
    P = 60 / g["bpm"] * rate
    if ticks:
        t0, n0 = ticks[0][0] * rate, ticks[0][1] - 1  # the first beat on or after the start, and its place in a bar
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
    """A row with nothing of its own: no beat grid, no hot cue, no loop (a blob that can't be read counts as some)."""
    if beat:
        return False
    try:
        import cues
        return not cues.engine_cues(qc, lp, 44100.0)
    except Exception:
        return False


def copies(con, crate, inside):
    """A deck's own rows for its copy of one of The Crate's songs: {its row: The Crate's row}. Engine DJ reads a
    rekordbox export in (its own copies under /Contents), and The Crate later fetches the same song for its folder: the
    deck lists it twice, its playlists on the copy with no grid or cues (Dec 22: "CyberStep" twice on a USB). Only a
    row outside The Crate's folders (inside: their "../Folder/" starts), not analysed, with no grid, cue or loop, that
    is the same song for sure as exactly one of The Crate's rows (twins.py's rule: the same title and version, an
    artist shared, lengths within a second). crate: The Crate's rows' ids."""
    import twins
    song = lambda p, t, a, n: {"rel": os.path.basename(p or ""), "title": t or "", "artist": a or "", "length": n}
    ours = {}
    for i, p, t, a, n in con.execute(f"SELECT id, path, title, artist, length FROM Track WHERE id IN "
                                     f"({','.join('?' * len(crate))})", tuple(crate)) if crate else ():
        s = song(p, t, a, n)
        if twins._base(s):
            ours.setdefault(twins._base(s), []).append((i, s))
    out = {}
    for i, p, t, a, n, done, beat, qc, lp in con.execute(
            "SELECT t.id, t.path, t.title, t.artist, t.length, t.isAnalyzed, p.beatData, p.quickCues, p.loops "
            "FROM Track t LEFT JOIN PerformanceData p ON p.trackId = t.id WHERE coalesce(t.streamingSource, '') = ''"):
        if i in crate or not p or nfc(p).startswith(inside) or done:
            continue
        s = song(p, t, a, n)
        same = [k for k, o in ours.get(twins._base(s), ()) if twins._same(s, o) == "sure"]
        if len(same) == 1 and bare(qc, lp, beat):
            out[i] = same[0]
    return out


def lists_in(con, top, uuid, wanted, lib, fresh, hold, forget, now, swap=None, plan=None):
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
        (final, delete), renames = ledger.plan(lib, current, wanted, fresh, hold, forget, swap), []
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


def write(usb, songs, lists, backups, mine=()):
    """Brings the USB's Engine library in step. Returns a short line for the log, or "" when nothing changed or
    the USB has no Engine library (a deck makes one the first time the USB is plugged into it). While Engine DJ is
    open on this Mac nothing is written (as rekordbox's: the app's next run when it closes, app.rekordbox_closes)."""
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
        looked, wrote = energy.Look(app, key, usb=True), {}  # (energy.py: "Energy N"; an Engine DJ library is a USB's)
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
                        and not (c not in ("genre", "bpm", "bpmAnalyzed") and r[c] in (None, ""))  # (a tempo
                        # The Crate isn't sure of any more is taken back: the deck finds its own on load)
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
            added += 1
            ready += analyse(cur.lastrowid, s, True)
        # A row in The Crate's own folder whose file The Crate itself took off the USB (a song you threw back) goes
        # too, the same as in the USB's rekordbox library: a deck would only show it as a missing file. A file that
        # left some other way (moved, renamed or deleted by hand) is looked for by its size and name and its row
        # follows it; one not found keeps its row and its playlists (said once in the log). Only rows of that
        # folder, never a song of your own or a friend's, and only while the folder and some of its songs are seen.
        gone, followed, missing, swap = 0, 0, [], {}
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
                    if k and k != tid:  # one of the same song twice: its places pass to the copy that stays (same
                        con.execute("UPDATE PlaylistEntity SET trackId=? WHERE trackId=? AND databaseUuid=? AND "  # spot)
                                    "listId NOT IN (SELECT listId FROM PlaylistEntity WHERE trackId=? AND "
                                    "databaseUuid=?)", (k, tid, uuid, k, uuid))
                        con.execute("UPDATE Track SET rating=(SELECT rating FROM Track WHERE id=?) WHERE id=? AND "
                                    "coalesce(rating, 0)=0", (tid, k))
                        swap[tid] = k
                    con.execute("DELETE FROM PlaylistEntity WHERE trackId=? AND databaseUuid=?", (tid, uuid))
                    con.execute("DELETE FROM Track WHERE id=?", (tid,))  # (its cues and grid go with it: the schema's rule)
                    del have[p]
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
                hold.add(tid)
                missing.append(at)
        # A deck's own copy of one of these songs with nothing of its own (copies()): its playlist places pass to
        # The Crate's row (never twice in one list), then its row goes; its file stays on the USB, untouched
        folded = copies(con, set(ids.values()), tuple(nfc(f"../{m}/") for m in [music] + place.others(usb))) \
            if on_usb else {}
        pre = con.execute("SELECT 1 FROM sqlite_master WHERE name='PreparelistEntity'").fetchone()
        for tid, k in folded.items():
            con.execute("UPDATE PlaylistEntity SET trackId=? WHERE trackId=? AND databaseUuid=? AND listId NOT IN "
                        "(SELECT listId FROM PlaylistEntity WHERE trackId=? AND databaseUuid=?)", (k, tid, uuid, k, uuid))
            con.execute("DELETE FROM PlaylistEntity WHERE trackId=? AND databaseUuid=?", (tid, uuid))
            if pre:
                con.execute("UPDATE PreparelistEntity SET trackId=? WHERE trackId=?", (k, tid))
            con.execute("UPDATE Track SET rating=(SELECT rating FROM Track WHERE id=?) WHERE id=? AND "
                        "coalesce(rating, 0)=0", (tid, k))
            con.execute("DELETE FROM Track WHERE id=?", (tid,))
            swap[tid] = k
            forget.add(tid)
        have = {p: v for p, v in have.items() if v[0] not in folded}
        new_missing = sorted(set(missing) - set(lib.get("missing", [])))
        lib["missing"] = sorted(missing)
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
        lists_now = lists_in(con, top, uuid, wanted, lib, fresh, hold, forget, now, swap) if top else 0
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
        pend = energy.pending(app, key, wrote)  # (just before: a run stopped after the commit still knows them as its own)
        try:
            con.execute("COMMIT")
        except Exception:
            energy.unpend(app, key, wrote, pend)  # (not written: taken back)
            raise
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            con.close()
            shutil.copy2(saved, db)
            energy.unpend(app, key, wrote, pend)  # (put back as it was: none of them is there)
            raise RuntimeError("the library didn't pass its check after the change; put back as it was")
        ledger.keep(app, key, lib)  # what The Crate put where, once it is in the library (never before)
        energy.mark(app, key, wrote)
        try:  # macOS leaves a "._m.db" note beside a file it wrote on a USB; the deck has no use for it
            os.remove(os.path.join(os.path.dirname(db), "._m.db"))
        except OSError:
            pass
        total = len(ids)
        return (f"{total} tracks in the library ({added} new, {ready} analysed by The Crate, {by_deck} by the deck), "
                f"{lists_now} playlists in \"{FOLDER}\"" + (f"; {gone} taken out (no longer on the USB)" if gone else "")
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
