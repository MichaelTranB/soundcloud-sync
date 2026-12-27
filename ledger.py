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


def keep(d, key, lib, was=None, also=()):
    """This library's record from now on; read again and written under the lock, so another library's record
    written meanwhile stays. `was`: the old name it was found under (find()), which then goes; `also`: more old
    names of this same library, joined into it (serato.record), which go too."""
    olds = [k for k in (was, *also) if k and k != key]
    with held(d):
        data = load(d)
        if data.get(key) != lib or any(k in data for k in olds):
            data[key] = lib
            for k in olds:
                data.pop(k, None)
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
OURS = ("The Crate", MINE)  # (names a folder of yours never takes on a deck: The Crate's own are found by them)
KEEP = "keep:"  # a wanted id so marked (myplaylists.deck: a Smartlist that can't be worked out this run): its copy
# on each deck is left exactly as it is, never emptied or deleted


def makes(mine):
    """Whether any of your playlists [(id, name, keys)] is to be written: one only kept as it is (KEEP) never makes
    the folder they go in on a deck that has none."""
    return any(not str(i).startswith(KEEP) for i, _, _ in mine or ())


def groups(rec, mine, folders=()):
    """Your playlists by the top-level folder each goes in on a deck: [(that folder's record, its name, its playlists
    [(id, name, keys)])]. First the ones in no folder: "My playlists", whose record is `rec` itself. Then each folder
    of yours (`folders`, myplaylists.folders: [(id, name, [playlist ids])]), with its own record in rec["folders"],
    and last each one this deck still has that is gone from The Crate."""
    had = rec.get("folders") or {}
    at = {str(i): str(f) for f, _, ids in folders or () for i in ids}
    for f, r in [(None, rec), *had.items()]:  # (one kept as it is stays in the folder its copy is in: KEEP)
        at.update({KEEP + str(i): f for i in r.get("ids") or {}})
    own = lambda f: [m for m in mine or () if at.get(str(m[0])) == f]
    out, names = [(rec, MINE, own(None))], {str(f): n for f, n, _ in folders or ()}
    for f, name in names.items():
        if f in had or makes(own(f)):
            out.append((rec.setdefault("folders", {}).setdefault(f, {}), name, own(f)))
    return out + [(r, "", own(f)) for f, r in had.items() if f not in names]


def _taken_out(rec, yours, tops, lists, hold=(), swap=None):
    """Your own playlists less the songs you took out of them on this deck: those stay out of its copy, whichever
    folder the playlist is in, until you put them back there, or take them out of the playlist in The Crate too (added
    to it again, they come again). `rec["songs"]` is {playlist id: {"last": the songs last put in its copy, "out": the
    ones you took out since}}, brought up to date here; put_mine() then notes the new "last". A copy that is gone (or
    not to be told: KEEP) says nothing about its songs."""
    swap, hold = {str(a): str(b) for a, b in (swap or {}).items()}, {str(k) for k in hold}
    as_now = lambda ks: {swap.get(str(k), str(k)) for k in ks or ()}
    top, now = dict(tops()), {}
    for r in [rec, *(rec.get("folders") or {}).values()]:
        id, _ = mine_folder(r, top, MINE, lists)
        held = dict(lists(id) or []) if id is not None else {}
        now.update({i: as_now(held[n]) for i, n in (r.get("ids") or {}).items() if n in held})
    was, songs, left = rec.pop("songs", None) or {}, {}, []
    for i, name, keys in yours or ():
        at = str(i).removeprefix(KEEP)
        s = {f: as_now(ks) for f, ks in was.get(at, {}).items()}
        if at == str(i):
            here = now.get(at)
            out = s.get("out", set()) | (s.get("last", set()) - here if here is not None else set())
            s["out"] = (out - (here or set())) & ({str(k) for k in keys} | hold)
            keys = [k for k in keys if str(k) not in s["out"]]
        songs[at] = {f: sorted(ks) for f, ks in s.items() if ks}
        left.append((i, name, keys))
    songs = {i: s for i, s in songs.items() if s}
    if songs:
        rec["songs"] = songs
    return left


def put_mine(rec, yours, folders, tops, lists, make, rename, drop, fill, hold=(), alt=None, swap=None):
    """Your own playlists on a deck, each in its folder: "My playlists", or a folder of yours beside it (groups()).
    Every writer goes through here with what it does on its own library: `tops`() {id: name} of all it has at the
    top; `lists`(id) what a folder holds [(name, [keys])] (None: not a folder); `make`(name) and `rename`(id, name)
    a folder, each returning its id; `drop`(id) an empty one (False: something of yours is still in it, so it
    stays); `fill`(id, final, delete, renames) brings it to mine()'s plan. A folder of yours with nothing left in it
    goes; "My playlists" stays, as does anything you made there yourself, and a song you took out of one of them
    there stays out (_taken_out()). `swap`: {row that left: row that took its places}, as in plan()."""
    for r, base, its in groups(rec, _taken_out(rec, yours, tops, lists, hold, swap), folders):
        named, there = r is not rec, dict(tops())
        id, name = mine_folder(r, there, base or MINE, lists)
        if id is None:
            if makes(its):
                id = make(name)
                mine_made(r, id, name, base if named else None)
        else:
            f = r["folder"]
            f["name"] = str(name)
            if named and base and f.get("want") != base:  # (renamed in The Crate since; a name you gave it there
                f["want"], new = base, _free(base, {i: n for i, n in there.items() if i != id})  # stays till then)
                if new != name:
                    id = rename(id, new)
                    f["id"], f["name"] = id if isinstance(id, int) else str(id), new
        final = ()
        if id is not None:
            final, delete, renames = mine(r, lists(id) or [], its, hold, alt)
            fill(id, final, delete, renames)
            done = dict(final)
            for i in [str(i) for i, _, _ in its if not str(i).startswith(KEEP)]:
                rec.setdefault("songs", {}).setdefault(i, {})["last"] = list(done[r["ids"][i]])
        if named and not final and (id is None or drop(id) is not False):
            rec["folders"] = {k: v for k, v in rec["folders"].items() if v is not r}
            if not rec["folders"]:
                rec.pop("folders")


def mine_due(rec, yours, folders, tops, lists, hold=(), swap=None):
    """Whether put_mine() would change anything on this deck (`rec` as it would be then: give it a copy)."""
    todo, new = [], object()  # (new: a folder still to be made)
    there = lambda i: [] if i is new else lists(i)
    note = lambda i, *_: todo.append(i) or i

    def fill(id, final, delete, renames):
        if delete or renames or final != [(n, [str(k) for k in ks]) for n, ks in there(id) or []]:
            note(id)
    put_mine(rec, yours, folders, tops, there, lambda n: note(new), note, note, fill, hold, swap=swap)
    return bool(todo)


def own_tops(rec):
    """The ids of the folders The Crate made on a deck for your playlists: "My playlists" and each of yours."""
    return [r["folder"]["id"] for r in [rec or {}, *((rec or {}).get("folders") or {}).values()]
            if (r.get("folder") or {}).get("id") is not None]


def mine_folder(rec, tops, base=MINE, lists=None):
    """Which top-level folder on a deck holds your own playlists: only ever the one The Crate made itself (its id is
    kept in `rec`), never one of the deck's own, even of the same name. `tops`: {id: name} of every top-level list
    and folder there now. Returns (id, name); id None when it is still to be made, under that name: `base`, or
    "My playlists (The Crate)" beside one of yours of that name. Once made, mine_made() keeps its id. `lists`(id):
    what it holds [(name, keys)], None for a list: a deck gives the number of a folder you deleted to the next one
    made, so one of another name with none of The Crate's lists in it is yours."""
    f = rec.get("folder") or {}
    if f.get("id") is not None:
        for i, n in tops.items():
            if str(i) == str(f["id"]):
                if lists and (lists(i) is None or n != f.get("name", n) and rec.get("ids") and
                              not {x for x, _ in lists(i)} & set(rec["ids"].values())):
                    break
                return i, n
    return None, _free(base, tops)


def _free(base, tops):
    """This name for a folder at the top of a deck, or one beside it where it is taken (or The Crate's own)."""
    names = {str(n).casefold() for n in tops.values()} | ({x.casefold() for x in OURS} if base != MINE else set())
    name, k = base, 1
    while name.casefold() in names:
        name = f"{base} (The Crate)" if k == 1 else f"{base} (The Crate {k})"
        k += 1
    return name


def mine_made(rec, id, name, base=None):
    """The folder The Crate just made for your own playlists (mine_folder()): from now on the only one it touches.
    (A folder made anew holds nothing of The Crate's yet.) `base`: its name in The Crate, for a folder of yours."""
    rec["folder"] = {"id": id if isinstance(id, int) else str(id), "name": name, **({"want": base} if base else {})}
    rec["ids"] = {}


def mine(rec, current, wanted, hold=(), alt=None):
    """Your own playlists, inside The Crate's own folder for them (mine_folder()): The Crate's page is where you
    change them, so each deck's copy follows it exactly (`wanted` comes less what you took out there: put_mine()).
    `rec` is this library's record of them ({"ids": {playlist id: name written}}, updated in place); `current` the
    lists in that folder now [(name, [keys])]; `wanted` [(id, name, [keys])] in your order. Returns (the lists it
    should hold, in order: [(name, [keys])], the names to delete, the lists renamed: [(old name, new name)]). A list
    renamed is renamed there (never deleted and made
    again); a list you deleted goes from there. Only a list The Crate wrote is ever changed or deleted: one put in
    that folder by hand stays exactly as it is, and one of yours with its name is written beside it as "Name (2)"
    (`alt(name, n)`: that name for a deck that needs another shape). `hold`: songs to leave in a list although not
    wanted (a row kept while its file is missing). An id marked KEEP: that list's copy here stays exactly as it is
    (its songs, its name, its place), never deleted; none is made where there is none."""
    alt = alt or (lambda name, n: f"{name} ({n})")
    ids = rec.setdefault("ids", {})
    was = set(ids.values())
    now = {n: [str(k) for k in ks] for n, ks in current}
    hold = {str(k) for k in hold}
    keep = {str(i)[len(KEEP):] for i, _, _ in wanted if str(i).startswith(KEEP)}
    keep = {i: ids[i] for i in keep if ids.get(i) in now}  # {id: its name here}
    wanted_all, wanted = wanted, [w for w in wanted if not str(w[0]).startswith(KEEP)]
    theirs = [n for n, _ in current if n not in was]  # never The Crate's: never touched
    used = {n.casefold() for n in theirs} | {n.casefold() for n in keep.values()}  # (a kept one's name stays its)
    target = {}
    for i, name, _ in wanted:
        t, k = name, 2
        while t.casefold() in used:
            t, k = alt(name, k), k + 1
        target[i] = t
        used.add(t.casefold())
    delete, renames = [], []
    for i, n in list(ids.items()):
        if i not in target and i not in keep:
            ids.pop(i)
    for i, _, _ in wanted:
        old, new = ids.get(i), target[i]
        if old and old != new and old in now and new not in now:
            renames.append((old, new))
            now[new] = now.pop(old)
        ids[i] = new
    final = []
    for i, _, keys in wanted_all:
        if str(i).startswith(KEEP):  # (as it is, at its place)
            if str(i)[len(KEEP):] in keep:
                n = keep[str(i)[len(KEEP):]]
                final.append((n, now[n]))
            continue
        keys = list(dict.fromkeys(str(k) for k in keys))
        keys += [k for k in now.get(target[i], []) if k in hold and k not in keys]
        final.append((target[i], keys))
    ours = set(target.values()) | set(keep.values())
    delete = [n for n, _ in current if n in was and n in now and n not in ours]  # The Crate's, no longer wanted
    final += [(n, now[n]) for n in theirs]
    return final, delete, renames
