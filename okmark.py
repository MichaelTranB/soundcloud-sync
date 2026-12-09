"""Songs you marked OK on the page ("Mark OK" in a song's ⋯ menu): The Crate's own doubts about them (a fake 320,
maybe the wrong song, a length that's off, below gig quality) are no longer shown, and no later check throws them
back by itself. Kept in marked-ok.json beside the app: {file inside the music folder: {"path": where it is,
"at": when}}. dj.follow() renames an entry when its song moves or becomes an AIFF, and keeps "path" with it.
A song that goes to the Trash (soulseek.trash) loses its mark, so a new file under the same name starts unmarked.
Standard library only."""
import contextlib, fcntl, json, os, tempfile, time

FILE = "marked-ok.json"
LOCK = "marked-ok.lock"


@contextlib.contextmanager
def held(d):
    """One writer at a time (the app's two pages, dj.follow and the Trash): a read, change and save as one step."""
    with open(os.path.join(d, LOCK), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            got = json.load(f)
        return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d, got):
    fd, tmp = tempfile.mkstemp(dir=d, prefix=FILE + ".", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(got, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(d, FILE))


def rels(d):
    """The files (inside the music folder) marked OK."""
    return set(load(d))


def paths(d):
    """Where each song marked OK is, as a real path: what soulseek.py's checks go by."""
    return {os.path.realpath(v["path"]) for v in load(d).values() if isinstance(v.get("path"), str)}


def mark(d, music, rel):
    """Marks one song OK. Returns False when it isn't a song in the music folder."""
    root = os.path.realpath(music)
    p = os.path.realpath(os.path.join(root, rel))
    if not p.startswith(root + os.sep) or not os.path.isfile(p):
        return False
    with held(d):
        got = load(d)
        got[rel] = {"path": p, "at": int(time.time())}
        _save(d, got)
    return True


def unmark(d, rel):
    """Undo: the song is checked and shown as before."""
    with held(d):
        got = load(d)
        if got.pop(rel, None) is not None:
            _save(d, got)


def forget(d, path):
    """The file at path left the music folder (to the Trash): its mark goes with it."""
    p = os.path.realpath(path)
    with held(d):
        got = load(d)
        keep = {k: v for k, v in got.items() if os.path.realpath(str(v.get("path", ""))) != p}
        if keep != got:
            _save(d, keep)
