"""Songs you put into a synced SoundCloud playlist yourself (playlist-extras.json: {playlist name: [rel, ...]}).

A synced playlist holds what SoundCloud lists. A song that isn't on SoundCloud (bought, got elsewhere) can be added to
it in The Crate: it stays at the end of that playlist on every run and every deck (dj.playlists), whatever the listing
says. When SoundCloud lists it too, SoundCloud's place wins (never twice). A file that moves takes its places along
(dj.follow), a merged duplicate hands them to the copy that stays (twins.carry), and one that is gone is skipped but
kept here, so it is back in its playlist when the file is.

Paths are kept in one form (NFC), as myplaylists.py does. A file that won't read is never written over.
"""
import contextlib
import fcntl
import json
import os
import threading

from myplaylists import Damaged, Refused, nfc

FILE = "playlist-extras.json"
LOCK = ".playlist-extras.lock"
MAX_SONGS = 5000
BAD = "The songs you added to synced playlists can't be read, so nothing was changed."
_mine = threading.Lock()


def load(d):
    """{playlist name: [rel, ...]}. Damaged when the file is there but won't read (never taken as none)."""
    try:
        with open(os.path.join(d, FILE), encoding="utf-8") as f:
            v = json.load(f)
        if not isinstance(v, dict) or not all(isinstance(l, list) for l in v.values()):
            raise ValueError("not a record")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Damaged(BAD) from e
    return {n: list(dict.fromkeys(nfc(r) for r in l if isinstance(r, str) and r)) for n, l in v.items()}


def problem(d):
    """What the pages and the log say when the file can't be read ("" when it reads)."""
    try:
        load(d)
    except Damaged as e:
        return str(e)
    return ""


@contextlib.contextmanager
def _edit(d):
    """One change at a time: yields the record, saved after, whole or not at all."""
    os.makedirs(d, exist_ok=True)
    with _mine, open(os.path.join(d, LOCK), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        before = json.dumps(v)
        yield v
        v = {n: l for n, l in v.items() if l}
        if json.dumps(v) == before:
            return
        tmp = os.path.join(d, FILE + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(v, f, ensure_ascii=False, indent=0)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, os.path.join(d, FILE))
        except (OSError, ValueError) as e:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise Refused("Your playlists couldn't be saved, so nothing was changed. Try again.") from e


def add(d, name, rels):
    """Songs onto the end of a synced playlist, each once: how many went in."""
    with _edit(d) as v:
        have = v.setdefault(name, [])
        new = [r for r in dict.fromkeys(map(nfc, rels)) if r and r not in have][:max(0, MAX_SONGS - len(have))]
        have += new
        return len(new)


def remove(d, name, rels):
    """Songs you added, out again: how many came out."""
    out = set(map(nfc, rels))
    with _edit(d) as v:
        was = v.get(name) or []
        v[name] = [r for r in was if r not in out]
        return len(was) - len(v[name])


def places(d):
    """{rel (NFC): {playlist name: its place among the songs added there}}, for dj.library. A file that can't be read
    gives none (the pages and the decks' run say so: problem)."""
    out = {}
    try:
        for name, rels in load(d).items():
            for n, r in enumerate(rels):
                out.setdefault(r, {})[name] = n
    except Damaged:
        pass
    return out


def tail(songs, name, have=()):
    """The songs of `songs` added to `name` by you that aren't in `have` (rels), in the order you added them."""
    return sorted((s for s in songs if name in (s.get("extra") or {}) and s["rel"] not in have), key=lambda s: s["extra"][name])


def follow(d, pairs):
    """Files that moved, were converted or swapped ([(new, old)]): their places go along."""
    if not os.path.exists(os.path.join(d, FILE)):
        return
    to = {}
    for new, old in pairs:
        to.setdefault(nfc(old), nfc(new))
    with contextlib.suppress(Damaged):
        if any(r in to for l in load(d).values() for r in l):  # (only then the lock and a write)
            with _edit(d) as v:
                for n, l in v.items():
                    v[n] = list(dict.fromkeys(to.get(r, r) for r in l))


def carry(d, keep, gone):
    """twins.carry: the places of the copy that goes, to the one that stays. Returns what Undo needs: [[name, index,
    "in" (it took the place) or "out" (the other was there)]]."""
    keep, gone, out = nfc(keep), nfc(gone), []
    if not os.path.exists(os.path.join(d, FILE)):
        return out
    with _edit(d) as v:
        for n, l in v.items():
            if gone in l:
                at = l.index(gone)
                out.append([n, at, "out" if keep in l else "in"])
                v[n] = [r for r in l if r != gone] if keep in l else [keep if r == gone else r for r in l]
    return out


def uncarry(d, keep, gone, took):
    """carry() undone."""
    keep, gone = nfc(keep), nfc(gone)
    with _edit(d) as v:
        for n, at, how in took:
            l = v.setdefault(n, [])
            if gone in l:
                continue
            if how == "in" and keep in l:
                l[l.index(keep)] = gone
            elif how == "out":
                l.insert(min(int(at), len(l)), gone)
