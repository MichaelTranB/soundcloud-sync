"""After an update, the next page open says "The Crate updated", once per version, with a "What's new" list when the
update brought new features. Standard library only.

whatsnew.json (in git) holds the release notes, one plain line per user-visible change, keyed by the day it shipped:
    {"2026-12-19": ["Redo auto cues ...", "..."], ...}
whatsnew-seen.json (the app's own folder, not in git) is what this install has seen: the version the notice was last
shown for and every line shown by then. A line is new when it isn't in that list, so the notice lists exactly what
came in between the old version and this one, whichever way it updated (the git copy, the Mac app) and however many
updates were missed. A fresh install records everything as seen and says nothing.
"""
import datetime, json, os, tempfile, threading

_lock = threading.RLock()  # the server answers each request on its own thread: one read-modify-write at a time
NOTES = "whatsnew.json"
SEEN = "whatsnew-seen.json"
MOST = 10  # lines listed at most (the newest)


def notes(code_dir):
    """Every line in whatsnew.json, newest day first. Raises ValueError on a file that doesn't parse (the test)."""
    with open(os.path.join(code_dir, NOTES), encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("whatsnew.json: a {day: [lines]} object")
    out = []
    for day in sorted(data, reverse=True):
        datetime.date.fromisoformat(day)  # (ValueError when it isn't YYYY-MM-DD)
        lines = data[day]
        if not isinstance(lines, list) or not lines or not all(isinstance(t, str) and t.strip() for t in lines):
            raise ValueError(f"whatsnew.json: {day} needs a list of lines")
        out += [t.strip() for t in lines]
    return out


def _lines(code_dir):
    try:
        return notes(code_dir)
    except (OSError, ValueError):  # a broken file never breaks the page: the notice shows without a list
        return []


def _load(d):
    try:
        with open(os.path.join(d, SEEN)) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and isinstance(data.get("seen"), list):
            return data
    except (OSError, ValueError):
        pass
    return None


def _save(d, data):
    fd, tmp = tempfile.mkstemp(dir=d, prefix=SEEN + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, os.path.join(d, SEEN))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _same(a, b):
    """The same version: a git copy's short commit id grows a letter as the history grows (git picks the length),
    which is no update."""
    return bool(a) and bool(b) and (a.startswith(b) or b.startswith(a))


def state(d, code_dir, version):
    """{"updated": bool, "version": str, "notes": [new lines]}: what the page's notice shows. d is the app's data
    folder, code_dir where whatsnew.json is (the same folder for a git copy)."""
    with _lock:
        if not version:  # (no version to go by: never a notice)
            return {"updated": False, "version": version, "notes": []}
        lines, data = _lines(code_dir), _load(d)
        if data is None:
            # A copy that updated itself before this notice existed (update.sh leaves .app-updated) hears about
            # everything in the file once; a fresh install has seen it all.
            if os.path.exists(os.path.join(d, ".app-updated")):
                data = {"version": "", "seen": []}
            else:
                data = {"version": version, "seen": lines}
            try:
                _save(d, data)
            except OSError:  # a read-only folder: still answer
                pass
        if _same(data["version"], version):
            return {"updated": False, "version": version, "notes": []}
        seen = set(data["seen"])
        return {"updated": True, "version": version, "notes": [t for t in lines if t not in seen][:MOST]}


def mark(d, code_dir, version):
    """The notice for this version was seen (closed, opened, or on screen a few seconds): never again for it. A page
    left open from an older version can't mark a newer one. False when there was nothing to mark."""
    with _lock:
        data = _load(d)
        if not version or data is None or _same(data["version"], version):
            return False
        _save(d, {"version": version, "seen": sorted(set(data["seen"]) | set(_lines(code_dir)))})
        return True
