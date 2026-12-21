"""What The Crate itself put in each playlist of its folder ("The Crate"), per deck library, so a change he made by
hand there is told apart from The Crate's own and is never undone (dj-lists-written.json).

On each run the writer reads what the library holds now and hands it here with what The Crate would like:
- a song The Crate put in a list and he took out stays out (`dropped`), even when it still fits that list;
- a song he put in a list stays, even in a list The Crate made;
- a list he deleted is not made again; a list of his own (one The Crate never made) is never touched;
- a list he reordered keeps his order; songs The Crate adds go at the end;
- The Crate takes out only songs it put in itself, and deletes only a list it made that has nothing left of his.
Where it can't tell whether a change was his (the first run with this record), it keeps the change.

Standard library only: engine.py and serato.py run on the Mac's own Python, the others in the analyser's.
"""
import contextlib
import fcntl
import json
import os
import re
import tempfile

FILE = "dj-lists-written.json"  # its own file, written only under LOCK: dj.py rewrites dj-written.json (the genres
# each library showed) from page requests too, which must never put an older copy of the lists back
LOCK = ".lists.lock"
OLD, PART = "dj-written.json", "lists"  # (where the lists sat for a while: read once, the first time)


@contextlib.contextmanager
def held(d):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, LOCK), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def read(d, name):
    try:
        with open(os.path.join(d, name)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return None


def load(d):
    got = read(d, FILE)
    if got is None:
        got = (read(d, OLD) or {}).get(PART)
    return got if isinstance(got, dict) else {}


def save(d, data):
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".lists-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=0, sort_keys=True, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, FILE))


def one(d, key):
    """This library's record ({} the first time)."""
    return load(d).get(key) or {}


def find(d, key, *old):
    """The name this library's record is under: `key`, else the first of `old` that has one (the name it was kept
    under before: keep(..., was=) moves it over, once), else `key`."""
    data = load(d)
    return next((k for k in (key,) + old if k and k in data), key)


def keep(d, key, lib, was=None):
    """This library's record from now on; read again and written under the lock, so another library's record
    written meanwhile stays. `was`: the old name it was found under (find()), which then goes."""
    with held(d):
        data = load(d)
        if data.get(key) != lib or (was and was != key and was in data):
            data[key] = lib
            if was and was != key:
                data.pop(was, None)
            save(d, data)


def merge(entry, now, want, fresh=(), hold=()):
    """One list: (its songs from now on, in order, and its new record). `now`: what the list holds now; `want`:
    what The Crate would put in it; `fresh`: songs new to the library this run (surely not taken out by him);
    `hold`: songs to leave in although not wanted (a row kept while its file is missing)."""
    now, want = [str(k) for k in now], [str(k) for k in want]
    fresh, hold = {str(k) for k in fresh}, {str(k) for k in hold}
    have, wanted = set(now), set(want)
    if entry is None:  # first time: what is there stays; only songs new to the library go in
        ours = have & wanted
        dropped = wanted - have - fresh
        add = [k for k in want if k not in have and k in fresh]
        out = now + add
        return out, {"ours": sorted(ours | set(add)), "dropped": sorted(dropped), "last": out}
    ours = set(entry.get("ours", []))
    dropped = (set(entry.get("dropped", [])) | (ours - have)) - have  # he took it out (or put it back)
    ours &= have
    gone = {k for k in ours if k not in wanted and k not in hold}  # The Crate's own song, no longer for this list
    add = [k for k in want if k not in have and k not in dropped]
    last = entry.get("last") or []
    was = set(last)  # he put songs in another order there: his order from now on, not for one run only
    his = bool(entry.get("his")) or [k for k in now if k in was] != [k for k in last if k in have]
    if not his and now == last and all(k in ours for k in now):  # untouched by him since: The Crate's order
        out = [k for k in want if k not in dropped] + [k for k in now if k not in wanted and k not in gone]
    else:  # his order: The Crate's new songs at the end
        out = [k for k in now if k not in gone] + add
    ours = (ours - gone) | set(add)
    rec = {"ours": sorted(ours), "dropped": sorted(dropped & wanted), "last": out}
    if his:
        rec["his"] = True
    return out, rec


COPY = re.compile(r"^(.+) \((\d+)\)$")


def copy_of(name):
    """The list a deck's second copy is of: rekordbox, opened with the USB in, names a second list of the same
    name "Pop (1)". "" for any other name."""
    m = COPY.match(name or "")
    return m.group(1) if m else ""


def plan(lib, current, wanted, fresh=(), hold=(), forget=(), swap=None):
    """The whole folder: (the lists it should hold, in order: [(name, [keys])], the names to delete). `lib` is this
    library's record (updated in place); `current` the lists in The Crate's folder now [(name, [keys])], in their
    order; `wanted` what The Crate would make [(name, [keys])]. `forget`: songs whose rows left the library.
    `swap`: {row that left: row that took its places} (the same song twice, twins.py): the record and the lists
    read it as the same song, at the same spot, so the handover is neither his edit nor taken back."""
    forget = {str(k) for k in forget}
    first = "lists" not in lib
    swap = {str(a): str(b) for a, b in (swap or {}).items()}
    if swap:
        def sub(ks):
            out, there = [], {str(k) for k in ks}
            for k in (str(k) for k in ks):
                if k in swap and swap[k] in there:  # both copies were in this list: the kept one keeps its own spot
                    continue
                k = swap.get(k, k)
                if k not in out:
                    out.append(k)
            return out
        current = [(n, sub(ks)) for n, ks in current]
        for e in lib.get("lists", {}).values():
            for f in ("ours", "dropped", "last"):
                if f in e:
                    e[f] = sub(e[f]) if f == "last" else sorted(set(sub(e[f])))
    if forget:
        for e in lib.get("lists", {}).values():
            for f in ("ours", "dropped", "last"):
                e[f] = [k for k in e.get(f, []) if k not in forget]
    now = {n: [str(k) for k in ks if str(k) not in forget] for n, ks in current}
    made, rec = set(lib.get("made", [])), lib.setdefault("lists", {})
    out, delete = {}, []
    was = {n: set(e.get("dropped", [])) | set(e.get("ours", [])) for n, e in rec.items()}  # (before this run's)
    for name, want in wanted:
        if name in now:
            if first or name in made:
                out[name], rec[name] = merge(rec.get(name) if not first else None, now[name], want, fresh, hold)
                made.add(name)
            else:  # a list of his own with this name: his
                out[name] = now[name]
        elif first or name not in made:  # new: The Crate makes it
            out[name], rec[name] = merge({"ours": [], "dropped": [], "last": []}, [], want, fresh, hold)
            made.add(name)
        # else: The Crate made it and he deleted it: not made again
    strays = {} if first else {n: base for n, base in ((n, copy_of(n)) for n, _ in current)
                               if base and n not in made and n not in out and base in made and base in out}
    for name, base in strays.items():  # a deck's own second copy of a list of The Crate's ("Pop (1)")
        theirs = set().union(*(set(e.get("ours", [])) | was.get(n, set()) for n, e in rec.items() if n != base))
        skip = set(out[base]) | set((rec.get(base) or {}).get("dropped", [])) | was.get(base, set()) | theirs
        out[base] = out[base] + [k for k in now[name] if k not in skip and not skip.add(k)]  # (his songs join it)
        if base in rec:
            rec[base]["last"] = out[base]
        delete.append(name)
    for name, ks in current:
        if name in out or name in strays:
            continue
        if not first and name in made:  # The Crate's list, nothing wanted in it any more
            keys, rec[name] = merge(rec.get(name), now[name], [], fresh, hold)
            if keys:
                out[name] = keys
            else:
                delete.append(name)
                made.discard(name)
                rec.pop(name, None)
        else:
            out[name] = now[name]  # his
    for name in list(rec):
        if name not in out and name not in made:
            rec.pop(name)
    order = [n for n, _ in current if n in out]
    names = [n for n, _ in wanted if n in out]
    if not first and order == [n for n in lib.get("order", []) if n in out]:  # his order untouched: The Crate's
        order = names + [n for n in order if n not in names]
    else:
        order += [n for n in names if n not in order]
    lib["order"], lib["made"] = order, sorted(made)
    return [(n, out[n]) for n in order], delete


MINE = "My playlists"  # the folder of the playlists you make in The Crate (myplaylists.py), beside "The Crate"


def mine(rec, current, wanted, hold=()):
    """Your own playlists' folder ("My playlists"): The Crate's page is where you change them, so each deck's copy
    follows it exactly. `rec` is this library's record of them ({"ids": {playlist id: name written}}, updated in
    place); `current` the lists in that folder now [(name, [keys])]; `wanted` [(id, name, [keys])] in your order.
    Returns (the lists it should hold, in order: [(name, [keys])], the names to delete, the lists renamed:
    [(old name, new name)]). A list renamed is renamed there (never deleted and made again); a list you deleted
    goes from there; a list in that folder The Crate never made is never touched (one with the same name as one of
    yours becomes yours, its songs kept after yours). `hold`: songs to leave in a list although not wanted (a row kept while
    its file is missing)."""
    ids = rec.setdefault("ids", {})
    was = set(ids.values())
    now = {n: [str(k) for k in ks] for n, ks in current}
    hold = {str(k) for k in hold}
    keep = {i for i, _, _ in wanted}
    delete, renames = [], []
    for i, n in list(ids.items()):
        if i not in keep:
            if n in now and n not in {w for _, w, _ in wanted}:
                delete.append(n)
                now.pop(n)
            ids.pop(i)
    ours = set()
    for i, name, _ in wanted:
        old = ids.get(i)
        if old and old != name and old in now and name not in now:
            renames.append((old, name))
            now[name] = now.pop(old)
        ids[i] = name
        ours.add(name)
    final = []
    for i, name, keys in wanted:
        keys = list(dict.fromkeys(str(k) for k in keys))
        theirs = name not in was and name not in {n for _, n in renames}
        keys += [k for k in now.get(name, []) if (theirs or k in hold) and k not in keys]
        final.append((name, keys))
    gone = {o for o, _ in renames}
    final += [(n, ks) for n, ks in ((n, now[n]) for n, _ in current if n in now and n not in gone)
              if n not in ours]
    return final, delete, renames
