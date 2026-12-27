"""Songs you put into a synced SoundCloud playlist yourself (playlist-extras.json: {playlist: [rel, ...]}).

A synced playlist holds what SoundCloud lists. A song that isn't on SoundCloud (bought, got elsewhere) can be added to
it in The Crate: it stays at the end of that playlist on every run and every deck (dj.playlists), whatever the listing
says. When SoundCloud lists it too, SoundCloud's place wins (never twice). A file that moves takes its places along
(dj.follow), a merged duplicate hands them to the copy that stays (twins.carry), and one that is gone is skipped but
kept here, so it is back in its playlist when the file is.

A playlist is kept by what doesn't change when SoundCloud's title does: "import:<scimport's id>", or
"list:<SoundCloud's id>:<its last name>" for one in the main listing. A plain name is read too (a listing without ids);
it gets its id at the next run or change. Everything outside this file goes by the name the decks show.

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
    """{playlist, as kept: [rel, ...]}. Damaged when the file is there but won't read (never taken as none)."""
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


class _Now:
    """The synced playlists as they are now, to go from how one is kept to its name and back."""

    def __init__(self, d, rows=None, came=None):
        import dj
        self.ids, self.titles, self.imports = {}, set(), {}
        for r in dj.listing(d) if rows is None else rows:
            if r.get("playlist"):
                self.titles.add(r["playlist"])
                if r.get("playlist_id"):  # (one id can have two names: a person's likes and their tracks)
                    self.ids.setdefault(r["playlist_id"], []).append(r["playlist"])
        for name, l in (dj.came_lists(d) if came is None else came).items():
            if l.get("from") == "soundcloud" and l.get("id"):
                self.imports[l["id"]] = name

    def name(self, key):
        """The name the decks show it by ("" when that playlist is gone)."""
        if key.startswith("import:"):
            n = self.imports.get(key[7:], "")
            return "" if n in self.titles else n
        if not key.startswith("list:"):
            return key
        _, id, n = key.split(":", 2)
        names = self.ids.get(id)
        if names:
            return n if n in names or len(set(names)) > 1 else names[0]
        # (not in this listing, which may be cut short: its last name, unless that is another playlist's now)
        return "" if n in self.imports.values() or any(n in x for x in self.ids.values()) else n

    def key(self, name):
        """How the playlist of this name is kept (the name itself while it has no id)."""
        for id, names in self.ids.items():
            if name in names:
                return f"list:{id}:{name}"
        # (an import by its name only when the main listing was read: it may hold one of the same name)
        return next((f"import:{id}" for id, n in self.imports.items() if n == name and self.titles and n not in self.titles), name)

    def kept(self, key):
        """A key as it is kept now: a plain name with its id, an id with its newest name."""
        name = "" if key.startswith("import:") else self.name(key)
        new = self.key(name) if name else key
        return new if not key.startswith("list:") or new.startswith(key[:key.index(":", 5) + 1]) else key

    def settle(self, v):
        for k in list(v):
            new = self.kept(k)
            if new != k:
                v[new] = list(dict.fromkeys((v.get(new) or []) + v.pop(k)))


def refresh(d, songs):
    """dj's run, once the playlists brought in are matched: every playlist kept by its id and newest name, and each
    song's `extra` as it is now."""
    if os.path.exists(os.path.join(d, FILE)):
        now = _Now(d)
        with _edit(d) as v:
            now.settle(v)
        at = places(d, now)
        for s in songs:
            s["extra"] = at.get(nfc(s["rel"])) or {}


def add(d, name, rels):
    """Songs onto the end of a synced playlist, each once: how many went in."""
    now = _Now(d)
    with _edit(d) as v:
        now.settle(v)
        have = v.setdefault(now.key(name), [])
        new = [r for r in dict.fromkeys(map(nfc, rels)) if r and r not in have][:max(0, MAX_SONGS - len(have))]
        have += new
        return len(new)


def remove(d, name, rels):
    """Songs you added, out again: how many came out."""
    out, now, gone = set(map(nfc, rels)), _Now(d), set()
    with _edit(d) as v:
        now.settle(v)
        for k, l in v.items():
            if now.name(k) == name:
                gone |= out & set(l)
                v[k] = [r for r in l if r not in out]
    return len(gone)


def places(d, now=None, rows=None, came=None):
    """{rel (NFC): {playlist name: its place among the songs added there}}, for dj.library. A file that can't be read
    gives none (the pages and the decks' run say so: problem)."""
    out, n = {}, 0
    try:
        v = load(d)
        now = now or (_Now(d, rows, came) if v else None)
        for key, rels in v.items():
            name = now.name(key)
            for r in rels if name else ():
                out.setdefault(r, {}).setdefault(name, n)
                n += 1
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
    """twins.merge: the places of the copy that goes, to the one that stays. Returns what Undo needs: [[key, index,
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
    keep, gone, now = nfc(keep), nfc(gone), _Now(d)
    with _edit(d) as v:
        now.settle(v)
        for n, at, how in took:
            l = v.setdefault(now.kept(n), [])
            if gone in l:
                continue
            if how == "in" and keep in l:
                l[l.index(keep)] = gone
            elif how == "out":
                l.insert(min(int(at), len(l)), gone)
