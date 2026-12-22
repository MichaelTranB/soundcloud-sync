#!/usr/bin/env python3
"""Serato keeps its cues and grid in the song file itself. A change to a USB copy is made on a copy beside it
(".crate-edit-<name>", on the same drive) and swapped in whole, so the song is never half-written. The file keeps
its size, and its time moves on (to now, or 2 s past the old time: FAT keeps a file's time to 2 s), so the backups,
the health check and Serato itself see it changed. A copy The Crate put there (usbcopy.py) stays its own on record:
the record takes the new time, so it is still swapped, filed or taken off as before.

Standard library only (cues.py runs on the Mac's own Python; usbsongs.py in the analyser's)."""
import os
import shutil
import time

PREFIX = ".crate-edit-"
STEP = 2 * 10 ** 9  # ns


def later(old_ns, now_ns=None):
    """The new time: now, unless that isn't at least 2 s past the old one (a clock behind, or a write within 2 s)."""
    now_ns = time.time_ns() if now_ns is None else now_ns
    return now_ns if now_ns >= old_ns + STEP else old_ns + STEP


def write(path, change, dir=None, crate=None):
    """change(copy) edits a copy of path; anything it raises leaves the song as it was (and is raised again).
    dir, crate: The Crate's folder and the stick's (place.folder) for the copy record. Returns change's answer."""
    st = os.stat(path)
    ours = False
    if dir and crate:
        import usbcopy
        ours = usbcopy.mine(dir, crate, path)
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, PREFIX + name)
    was = seen(path) if os.environ.get(LOG) else None
    try:
        shutil.copy2(path, tmp)
        out = change(tmp)
        if os.path.getsize(tmp) != st.st_size:
            raise RuntimeError("Serato's tag would have changed the file's size; nothing written")
        os.utime(tmp, ns=(st.st_atime_ns, later(st.st_mtime_ns)))
        os.replace(tmp, path)
        note(path, was)
    finally:
        for f in (tmp, os.path.join(folder, "._" + PREFIX + name), os.path.join(folder, "._" + name)):
            try:
                os.remove(f)  # (only the copy made here, and macOS's own AppleDouble leftovers)
            except OSError:
                pass
    if ours:
        keep(dir, crate, path)
    return out


LOG = "CRATE_SYNC_LOG"  # (set while a sync runs: its restore point's note of each tag it changed, safesync)


def seen(path):
    """What Serato keeps of the song's cues and grid now, as the restore point notes it: {"cues": {"<pad>": cue},
    "grid": [tempo, downbeat] or None}; None for a file that can't be read."""
    try:
        import json
        import serato
        cues = serato.cues(path)
        if cues is None:
            return None
        return json.loads(json.dumps({"cues": {str(p): c for p, c in cues.items()}, "grid": serato.grid(path)}))
    except Exception:
        return None


def note(path, was):
    """One tag change while a sync runs (was: seen() just before), for that sync's Undo."""
    log = os.environ.get(LOG)
    if not log or was is None:
        return
    now = seen(path)
    if now is not None and now != was and os.path.isdir(os.path.dirname(log)):
        import json
        with open(log, "a") as f:
            f.write(json.dumps({"path": os.path.abspath(path), "b": was, "a": now}) + "\n")


def keep(dir, crate, path):
    """The copy record of The Crate's file at path takes its size and time as they are now."""
    import usbcopy
    with usbcopy.held(dir):
        data = usbcopy.load(dir)
        e = usbcopy.entry(data, crate).get("files", {}).get(usbcopy.inside(crate, path))
        size, mtime = usbcopy.stat(path)
        if e is not None and size >= 0:
            e.update(size=size, mtime=mtime)
            usbcopy.save(dir, data)
