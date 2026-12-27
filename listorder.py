"""One order for each of The Crate's playlists, in every library: put a list's songs in another order in rekordbox on
the Mac, on the USB (rekordbox, Serato) or in Engine DJ / on a deck, and every other library gets that same order.
Changed in two places since the last run: the newest change wins. No song goes in or out for it: a song only another
library has stays there, after the others. A list nobody reordered keeps following The Crate's own order.

dj.py reads each library's lists before anything is written (orders_there() in rekordbox.py, rekordbox_usb.py,
engine.py and serato.py), agree() says which order holds, and each writer puts its lists in it (ledger.arrange)."""
import json
import os
import tempfile
import time

from ledger import copy_of, moved

FILE = "dj-list-order.json"  # {"lists": {name: {"order": [rels], "t": when, "by": where}}, "seen": {library: when it
# was last read with no new order of his}, "first": {library: {name: [its new order, when]}}}


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    return {k: got[k] if isinstance(got.get(k), dict) else {} for k in ("lists", "seen", "first")}


def save(d, data):
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".list-order-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, FILE))


def read(rec, current, rel_of, when):
    """One library's lists: {name: {"order": [rels], "moved": bool, "his": bool, "t": when}}, only the lists The Crate
    made. rec: its record (ledger.py); current: [(name, [keys])]; rel_of: {key: rel}; when: {name: time} (or 0).
    rekordbox's own second copy of one ("Pop (1)") gives the order only when the list itself stands as The Crate left
    it and the copy was put in a new one: not the order that list had before (an old copy), nor one seen before."""
    out = {}
    for name, keys in current:
        e = (rec.get("lists") or {}).get(name)
        if e is None or name not in rec.get("made", []):
            continue
        keys, last = [str(k) for k in keys], [str(k) for k in e.get("last") or []]
        out[name] = {"order": list(dict.fromkeys(rel_of[k] for k in keys if k in rel_of)),
                     "moved": bool(last) and moved(keys, last), "his": bool(e.get("his")), "t": when.get(name) or 0}
    for name, keys in current:
        base = copy_of(name)
        if base not in out or name in rec.get("made", []) or out[base]["moved"]:
            continue
        e, keys = rec["lists"][base], [str(k) for k in keys]
        seen = (e.get("copies") or {}).get(name)
        olds = [seen] if seen else [e.get("last") or [], e.get("was") or []]
        if any(olds) and all(moved(keys, o) for o in olds if o):
            out[base].update(order=list(dict.fromkeys(rel_of[k] for k in keys if k in rel_of)), moved=True,
                             t=when.get(name) or 0)
    return out


def fits(ks, order):
    at = {k: i for i, k in enumerate(order)}
    ps = [at[k] for k in ks if k in at]
    return ps == sorted(ps)


def join(order, ks):
    """The songs of ks the order lacks: each after the one it follows there, or, where ks stands in another order,
    at the end."""
    order, have = list(order), set(order)
    if not fits(ks, order):
        return order + [k for k in ks if k not in have]
    prev = None
    for k in ks:
        if k not in have:
            order.insert(order.index(prev) + 1 if prev is not None else 0, k)
            have.add(k)
        prev = k
    return order


def agree(d, libs, wanted, now=None):
    """({list: the order that holds, [rels]}, [what was taken over: (list, library)]). libs: {library: read()}, the
    Mac's first; wanted: [(name, [rels])], what The Crate would put in each. A list nobody reordered isn't in it."""
    now = time.time() if now is None else now
    data, took = load(d), []
    before = json.dumps(data, sort_keys=True)
    for place, lists in libs.items():
        first, seen = data["first"].setdefault(place, {}), data["seen"].get(place, 0)
        for name, i in lists.items():
            if not i["moved"]:
                first.pop(name, None)
            elif name in first and first[name][0] == i["order"]:  # (seen before, not in step yet: that same change)
                i["t"] = first[name][1]
            else:  # (a list's time no later than the last look says nothing about this change: it's new now)
                i["t"] = min(i["t"], now) if i["t"] > seen else now
                first[name] = [i["order"], i["t"]]
        if not first:
            data["seen"][place] = now
    want = dict(wanted)
    for name in dict.fromkeys(n for lists in libs.values() for n in lists):
        there = {p: lists[name] for p, lists in libs.items() if name in lists}
        was = data["lists"].get(name)
        picks = [(i["t"], p) for p, i in there.items() if i["moved"] and i["t"] >= (was or {}).get("t", 0)]
        if not picks and was is None:  # (reordered before The Crate kept one order: ledger.py's mark)
            picks = [(min(i["t"], now), p) for p, i in there.items() if i["his"]]
        if picks:
            t, by = max(picks, key=lambda x: x[0])
            order = there[by]["order"]
            if was is None or not (fits(order, was["order"]) and set(order) <= set(was["order"])):
                took.append((name, by))
            was = {"order": join(order, (was or {}).get("order", [])), "t": t, "by": by}
        if was is None:
            continue
        order = was["order"]
        for ks in [i["order"] for i in there.values()]:
            order = join(order, ks)
        have = set(order)
        data["lists"][name] = {**was, "order": order + [k for k in want.get(name, []) if k not in have]}
    if json.dumps(data, sort_keys=True) != before:
        save(d, data)
    return {n: e["order"] for n, e in data["lists"].items()}, took
