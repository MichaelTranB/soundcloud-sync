"""When a deck last changed each song's cues on a USB's Engine library (the Prime 4's), for cues.py's newest-edit-wins.

Engine stamps a track (Track.lastEditTime) on any change to it, The Crate's own too: a grid, a tag, the cues it puts
there. Each track keeps the time from the run that first saw its cues as they are now (engine-seen.json in The Crate's
folder, per Engine library), so The Crate's own write to a song never makes a deck's older edit of its cues newer than
yours (You Got Me, Dec 21: a deck's edit of the 20th came in over the Mac's of the 21st once a grid write stamped the
track). dj.py notes it before anything in a run writes Engine; cues.py reads it with the cues. Standard library only."""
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
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    old, new = data.get(lib) if isinstance(data.get(lib), dict) else {}, {}
    for tid, edited, qc, lp in rows:
        try:  # (the hot cues as they are, however the deck packed them)
            body = zlib.decompress(qc[4:]) if qc else b""
        except (zlib.error, TypeError):
            body = bytes(qc or b"")
        fp = hashlib.sha1(body + b"|" + bytes(lp or b"")).hexdigest()[:16]
        was = old.get(str(tid))
        new[str(tid)] = was if isinstance(was, list) and len(was) == 2 and was[0] == fp else [fp, float(edited or 0)]
    if new != old:
        data[lib] = new
        try:
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError:  # (not noted this run: the next one notes it)
            pass
    return {int(k): v[1] for k, v in new.items()}
