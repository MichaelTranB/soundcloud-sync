"""When a deck last changed each song's cues on a USB's Engine library (the Prime 4's), for cues.py's newest-edit-wins.

Engine stamps a track (Track.lastEditTime) on any change to it, The Crate's own too: a grid, a tag, the cues it puts
there. Each track keeps the time from the run that first saw its cues as they are now (engine-seen.json in The Crate's
folder, per Engine library), so The Crate's own write to a song never makes a deck's older edit of its cues newer than
yours (You Got Me, Dec 21: a deck's edit of the 20th came in over the Mac's of the 21st once a grid write stamped the
track). dj.py notes it before anything in a run writes Engine; cues.py reads it with the cues. Each write of The
Crate's own to a track's cues or rows (cues.py's, usbsongs.py's, engine.write, merge_copies and unmerge) is noted
just before it and noted as its own just after (ours()): the track keeps the time from before it, never one The
Crate's write stamps or keeps. Standard library only."""
import hashlib, json, os, sqlite3, zlib


def db(usb):
    return os.path.join(usb, "Engine Library", "Database2", "m.db")


def note(dir, usb):
    """{Engine track id: when its cues last changed (seconds)}, noted for next time; {} without an Engine library."""
    if not dir or not usb or not os.path.isfile(db(usb)):
        return {}
    con = sqlite3.connect(f"file:{db(usb)}?mode=ro", uri=True, timeout=20)
    try:
        try:  # (the library's own id: a stick made again is a new library, its tracks new ids)
            lib = str((con.execute("SELECT uuid FROM Information").fetchone() or [""])[0] or "")
        except sqlite3.Error:
            lib = ""
        rows = con.execute("SELECT t.id, t.lastEditTime, p.quickCues, p.loops FROM Track t "
                           "LEFT JOIN PerformanceData p ON p.trackId = t.id").fetchall()
    finally:
        con.close()
    path = os.path.join(dir, "engine-seen.json")
    data = _load(path)
    old, new = data.get(lib) if isinstance(data.get(lib), dict) else {}, {}
    for tid, edited, qc, lp in rows:
        fp, was = _fp(qc, lp), old.get(str(tid))
        new[str(tid)] = was if _kept(was) and was[0] == fp else [fp, float(edited or 0)]
    if new != old:
        data[lib] = new
        _save(path, data)
    return {int(k): v[1] for k, v in new.items()}


def times(dir, lib):
    """{Engine track id: the time noted for its cues} in this library (its uuid), as note() last kept it."""
    data = _load(os.path.join(dir, "engine-seen.json")) if dir else {}
    got = data.get(str(lib or "")) if isinstance(data.get(str(lib or "")), dict) else {}
    return {int(k): float(v[1]) for k, v in got.items() if _kept(v)}


def ours(dir, usb, tids, fresh=(), at=None):
    """Just after The Crate's own write to these tracks (note() just before it, so what is noted is the deck's own):
    each one's cues as they are now are noted as seen, with the time noted for it before the write (tids: [Engine
    track id], or {id: the id whose time it takes}, a row put back under a new id), else 0 for a row the write made
    (fresh: never edited on a deck), else its own lastEditTime as Engine kept it. at: {id: time} kept for a row
    whose own was noted before its row went (unmerge: the time merge_copies kept with it). The next note() never
    takes The Crate's write for a deck's edit, whatever time it stamped."""
    fresh = {int(t) for t in fresh or ()}
    at = {int(t): float(v) for t, v in (at or {}).items() if isinstance(v, (int, float))}
    tids = {int(t): int((tids.get(t) if isinstance(tids, dict) else None) or t) for t in tids or ()}
    if not tids or not dir or not usb or not os.path.isfile(db(usb)):
        return
    try:
        con = sqlite3.connect(f"file:{db(usb)}?mode=ro", uri=True, timeout=20)
        try:
            try:
                lib = str((con.execute("SELECT uuid FROM Information").fetchone() or [""])[0] or "")
            except sqlite3.Error:
                lib = ""
            ids = sorted(set(tids) | set(tids.values()))
            rows = con.execute(f"SELECT t.id, t.lastEditTime, p.quickCues, p.loops FROM Track t LEFT JOIN "
                               f"PerformanceData p ON p.trackId = t.id WHERE t.id IN ({', '.join('?' * len(ids))})",
                               ids).fetchall()
        finally:
            con.close()
    except sqlite3.Error:  # (not noted: as before, the next note() goes by Engine's own stamp)
        return
    path = os.path.join(dir, "engine-seen.json")
    data = _load(path)
    old = data.get(lib) if isinstance(data.get(lib), dict) else {}
    had = {tid: edited for tid, edited, _, _ in rows}
    for tid, edited, qc, lp in rows:
        if tid not in tids:
            continue
        was = old.get(str(tids[tid])) if _kept(old.get(str(tids[tid]))) else old.get(str(tid))
        old[str(tid)] = [_fp(qc, lp), at[tid] if tid in at else was[1] if _kept(was) else 0.0 if tid in fresh else
                         float(had.get(tids[tid], edited) or 0)]
    data[lib] = old
    _save(path, data)


def _fp(qc, lp):
    try:  # (the hot cues as they are, however the deck packed them)
        body = zlib.decompress(qc[4:]) if qc else b""
    except (zlib.error, TypeError):
        body = bytes(qc or b"")
    return hashlib.sha1(body + b"|" + bytes(lp or b"")).hexdigest()[:16]


def _kept(was):
    return isinstance(was, list) and len(was) == 2 and isinstance(was[1], (int, float))


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _save(path, data):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:  # (not noted this run: the next one notes it)
        pass
