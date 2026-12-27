#!/usr/bin/env python3
"""Your own playlists (my-playlists.json) and the phone's, kept the same through your account (cloud/src/mylists.js):
changed on the phone with this Mac off, taken in here on the next round (cloud.py), and what changed here goes up.

How two sides' changes come together is in cloud/src/listops.js (the phone's side, and the words). This side compares
three: what is here, what the account has, and what both had last time (cloud-lists.json):
  - a song either took out is out, one either put in is in; the order, the name and "On my USB" are from whichever
    changed them, the account's (the phone's) when both did;
  - a playlist deleted on one side goes on the other only when it hasn't changed there since; else it stays, on both;
  - with no last time to go by (a new Mac, another account) nothing is deleted: both sides' playlists and songs stay.
A Smartlist goes up to be seen, filled here; the phone only turns "On my USB". Another Mac's Smartlists stay its own.

At home (the page served by this Mac) the phone's changes are made here directly: apply(), as listops.js does.
Standard library only.
"""
import contextlib
import hashlib
import json
import os
import re
import threading
import time

import myplaylists
from myplaylists import bare, find, key, nfc, unique

BASE = "cloud-lists.json"  # {"who": the account, "v": its version, "lists": [as it had them]}
MADE = "phone-changes.json"  # {a phone: [the last changes made here from it, by id]}, the one heard from last at the end
MADE_KEPT, PHONES = 400, 10  # (a phone sends its oldest 200 and nothing newer until they are answered: cloud/src/mylists.js)
PUT_MAX = 400_000  # characters of playlists in one request (the cloud's free plan has little time for each)
_one = threading.Lock()


# ---- as the account and the phone write them ---------------------------------------------------------------------

def _wire(item):
    """One item here -> the account's: a path, or a song still on its way (its link without what opens a private one,
    which stays on this Mac: found again by _keys and _known)."""
    if item.get("rel"):
        return nfc(item["rel"])
    out = {k: nfc(bare(item[k]) if k in ("link", "url") else item[k]) for k in ("link", "url", "artist", "title") if item.get(k)}
    if isinstance(item.get("secs"), (int, float)) and item["secs"] > 0:
        out["secs"] = item["secs"]
    return out


def _item(w):
    """One of the account's items -> as it is kept here."""
    if isinstance(w, str):
        return {"rel": nfc(w)}
    if w.get("rel"):
        return {"rel": nfc(w["rel"])}
    return {k: w[k] for k in ("link", "url", "artist", "title", "secs") if w.get(k)}


def wkey(w):
    return w if isinstance(w, str) else w.get("rel") or w.get("link") or w.get("url") or ""


def _is(w, k):
    return wkey(w) == k or not isinstance(w, str) and w.get("was") == k


def wire(p, smart=None):
    """A playlist here as the account has it. smart: {id: [rels]}, what each Smartlist picks now."""
    out = {"id": p["id"], "name": p["name"], "usb": p.get("usb") is not False,
           "t": float(p.get("t") or p.get("made") or 0),
           "items": [nfc(r) for r in (smart or {}).get(p["id"]) or []] if p.get("rules") else [_wire(i) for i in p["items"]]}
    if p.get("rules"):
        out["smart"] = True
    return out


def _same(a, b):
    return (a["name"], bool(a["usb"]), bool(a.get("smart"))) == (b["name"], bool(b["usb"]), bool(b.get("smart"))) and \
        list(map(wkey, a["items"])) == list(map(wkey, b["items"]))


# ---- both sides' changes together --------------------------------------------------------------------------------

def _pick(base, here, there):
    return here if there == base else there


def _after(main, other):
    """`main`'s order with what only `other` has put in after what it comes after there (first, when after nothing)."""
    out, have, last = list(main), set(main), None
    for x in other:
        if x not in have:
            out.insert(out.index(last) + 1 if last is not None else 0, x)
            have.add(x)
        last = x
    return out


def _order(base, here, there):
    """What is left of two orders of one list: a song or playlist missing on either side since `base` is out."""
    b, h, t = set(base), set(here), set(there)
    keep = lambda x: (x in h and x in t) or x not in b
    both = b & h & t
    moved = lambda l: [x for x in l if x in both] != [x for x in base if x in both]
    here, there = [x for x in here if keep(x)], [x for x in there if keep(x)]
    return _after(here, there) if moved(here) and not moved(there) else _after(there, here)


def _merge_list(p, b, c, now_key):
    """The account's `c` into the playlist `p` here (changed in place). b: as both had it last, None when unknown."""
    smart = bool(p.get("rules"))
    mine, theirs, was = wire(p), c, p["items"]
    base = b or {**theirs, "items": [], "name": None, "usb": None}
    if not b:  # (never both before: the later name)
        base["name" if mine["t"] > theirs["t"] else "_"] = theirs["name"]
    usb = _pick(base["usb"], mine["usb"], theirs["usb"])
    if usb:
        p.pop("usb", None)
    else:
        p["usb"] = False
    if smart:
        return
    p["name"] = _pick(base["name"], mine["name"], theirs["name"])
    at = {key(i): i for i in p["items"]}
    new = {}
    for w in theirs["items"]:
        new.setdefault(now_key(wkey(w), at), w)
    keys = _order([now_key(wkey(w), at) for w in base["items"]], list(at), list(new))
    p["items"] = [at[k] if k in at else _item(new[k]) if wkey(new[k]) == k else {"rel": k} for k in keys][:myplaylists.MAX_SONGS]
    myplaylists.taken(p, was)
    if not _same({**mine, "usb": True}, {**wire(p), "usb": True}):
        p["t"] = max(mine["t"], theirs["t"])


def merge(v, base, cloud, gone, now_key):
    """The account's playlists into the record `v` here (changed in place): the ids deleted there that go here too
    (myplaylists.delete takes them out, with the Smartlists' rules)."""
    B, C = {p["id"]: p for p in base or []}, {p["id"]: p for p in cloud}
    drop, was = [], [p["id"] for p in v["lists"]]
    for p in v["lists"]:
        i = p["id"]
        if i in C:
            _merge_list(p, B.get(i), C[i], now_key)
        elif i in gone and i in B and _unchanged(p, B[i], now_key):
            drop.append(i)
    here = {p["id"]: p for p in v["lists"]}
    for c in cloud:
        i, b = c["id"], B.get(c["id"])
        if i in here or c.get("smart") or b and _same(b, c) or len(here) >= myplaylists.MAX_LISTS:
            continue  # (here already, another Mac's Smartlist, or deleted here and not changed there: it goes up)
        here[i] = {"id": i, "name": c["name"], "items": [_item(w) for w in c["items"]][:myplaylists.MAX_SONGS],
                   "made": int(c.get("t") or time.time()), "t": c.get("t") or time.time(), **({} if c["usb"] else {"usb": False})}
    ids = _order([p["id"] for p in base or [] if p["id"] in here], [i for i in was if i in here],
                 [p["id"] for p in cloud if p["id"] in here] + [i for i in was if i not in C])
    v["lists"] = [here[i] for i in ids] + [p for i, p in here.items() if i not in set(ids)]
    # a name both sides gave: the newer one gets the (2), as in the cloud (one that had it last time is the oldest)
    had = lambda p: (B.get(p["id"]) or {}).get("name") == p["name"]
    for p in sorted(v["lists"], key=lambda p: (not had(p), float(p.get("made") or 0)), reverse=True):
        name = unique(v, p["name"], skip=p["id"])
        if name != p["name"] and not p.get("rules"):
            p["name"] = name
    return drop


def _unchanged(p, b, now_key):
    at, mine = {key(i): i for i in p["items"]}, wire(p)
    return bool(p.get("rules")) or (mine["name"], mine["usb"], list(at)) == (
        b["name"], bool(b["usb"]), [now_key(wkey(w), at) for w in b["items"]])


def _keys(v, moves, rels):
    """What a song the account knows by an older path or by its link is known by here now."""
    links = {}
    for p in v["lists"]:
        for i in p["items"]:
            for k in ("link", "url"):
                if i.get(k) and i.get("rel"):
                    links.setdefault(i[k], nfc(i["rel"]))
                if i.get(k) and nfc(bare(i[k])) != key(i):
                    links.setdefault(nfc(bare(i[k])), nfc(key(i)))

    def now_key(k, at):
        if k in at:
            return k
        k = links.get(k, k)
        for _ in range(20):
            if k in at or k in rels or k not in moves:
                break
            k = moves[k]
        return k
    return now_key


# ---- one round with the account ----------------------------------------------------------------------------------

def _base(d):
    try:
        with open(os.path.join(d, BASE), encoding="utf-8") as f:
            b = json.load(f)
        return b if isinstance(b, dict) and isinstance(b.get("lists"), list) and isinstance(b.get("v"), int) else {}
    except (OSError, ValueError):
        return {}


def _write(d, name, v):
    tmp = os.path.join(d, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, name))


def _save_base(d, who, v, lists):
    _write(d, BASE, {"who": who, "v": v, "lists": lists})


def _smart(d, songs, v, last):
    """{id: [rels]} of the Smartlists, as they fill now; one that can't be worked out keeps what the account has."""
    if not any(p.get("rules") for p in v["lists"]):
        return {}
    seen = {p["id"]: p for p in myplaylists.view(d, songs() if songs else None)}
    out = {}
    for p in v["lists"]:
        if p.get("rules"):
            got = seen.get(p["id"]) or {}
            if not songs or got.get("error"):
                out[p["id"]] = next((c["items"] for c in last if c["id"] == p["id"]), [])
            else:
                out[p["id"]] = [i["rel"] for i in got.get("items") or []]
    return out


def _named(put, last, now_key, at):
    """A song's older path or link goes up beside its new one (was), so a change the phone still holds for it by the
    old name finds it."""
    old = {}
    for w in last["items"]:
        k = now_key(wkey(w), at)
        if k != wkey(w):
            old[k] = wkey(w)
        elif not isinstance(w, str) and w.get("was"):
            old[k] = w["was"]
    return {**put, "items": [{"rel": w, "was": old[w]} if isinstance(w, str) and w in old else w for w in put["items"]]}


def run(d, src, state, call, songs=None, log=lambda m: None):
    """One round. state: the account's {"v", "who"} (GET /api/mac/state's "mine"); call(method, path, body): the
    cloud's answer, or an error with .status; songs(): the library (dj.library). True when the playlists here
    changed. Nothing is asked when nothing moved on either side."""
    with _one:
        who, cur, changed = state["who"], int(state.get("v") or 0), False
        for _ in range(4):
            v = myplaylists.load(d)
            if v.get("damaged"):  # (never taken as no playlists: they'd all be deleted from the account)
                return changed
            b = _base(d)
            known = b.get("who") == who and b["v"] <= cur and os.path.exists(os.path.join(d, myplaylists.FILE))
            if not known and not v["lists"] and cur == 0:
                return changed
            if known and b["v"] == cur:
                got = {"v": cur, "lists": b["lists"], "gone": {}}
            else:
                got = call("GET", "/api/mac/mylists")
                if got.get("who") != who:
                    return changed
            last, base = got["lists"], b["lists"] if known else None
            import dj
            try:
                moves = dj.moves(d, src)
            except Exception:
                moves = {}
            rels = {nfc(s["rel"]) for s in songs()} if songs and moves else set()
            now_key = _keys(v, moves, rels)
            drop = []
            if got["v"] != (b["v"] if known else None):
                with myplaylists._edit(d, mine=False) as v:
                    if v.get("damaged"):
                        return changed
                    now_key, before = _keys(v, moves, rels), json.dumps(v, sort_keys=True)
                    drop = merge(v, base, last, got.get("gone") or {}, now_key)
                    changed = changed or json.dumps(v, sort_keys=True) != before
                for i in drop:
                    try:
                        myplaylists.delete(d, i, songs() if songs else None, untangle=True)
                        changed = True
                    except myplaylists.InUse as e:  # (a Smartlist here goes by it: it stays, and goes back up)
                        log(f"cloud: a playlist deleted on the phone stays: {e}")
                v = myplaylists.load(d)
            smart = _smart(d, songs, v, last)
            mine = [wire(p, smart) for p in v["lists"]]
            there, ours = {p["id"]: p for p in last}, {p["id"] for p in mine} | {p["id"] for p in base or []}
            # (one that isn't here and never was is not noted, so never deleted by this Mac: another Mac's Smartlist)
            noted = [p for p in last if p["id"] in ours]
            if not known or got["v"] != b["v"]:
                _save_base(d, who, got["v"], noted)
            cur, put = got["v"], []
            for p, rec in zip(mine, v["lists"]):
                c = there.get(p["id"])
                if c and _same(p, c):
                    p["t"] = c["t"]
                    p["items"] = c["items"]
                    continue
                if c:
                    at = {key(i): i for i in rec["items"]}
                    p = _named(p, c, now_key, at)
                put.append(p)
            ids = [p["id"] for p in mine]
            gone = [p["id"] for p in noted if p["id"] not in set(ids)]
            # (a new one goes to the top in the cloud, the last sent uppermost: the order is sent only when that isn't it)
            new = [i for i in ids if i not in there]
            order = ids if new + [p["id"] for p in noted if p["id"] in set(ids)] != ids else None
            if not put and not gone and not order:
                return changed
            try:
                cur = _send(call, cur, put[::-1], gone, order)
            except Exception as e:
                if getattr(e, "status", None) != 409:
                    raise
                cur = max(cur + 1, 1)  # (somebody changed them meanwhile: read again and put together again)
                continue
            by = {p["id"]: p for p in put}
            _save_base(d, who, cur, [by.get(p["id"], p) for p in mine])
            return changed
        log("CLOUD PROBLEM: your playlists kept changing on the phone; they go up on the next round")
        return changed


def _send(call, v, put, gone, order):
    """The playlists that changed, a few at a time: the account's version after."""
    parts, size = [[]], 0
    for p in put:
        n = len(json.dumps(p))
        if parts[-1] and size + n > PUT_MAX:
            parts.append([])
            size = 0
        parts[-1].append(p)
        size += n
    for n, part in enumerate(parts):
        body = {"v": v, "put": part, "gone": gone if n == 0 else []}
        if order and n == len(parts) - 1:
            body["order"] = order
        v = call("POST", "/api/mac/mylists", body)["v"]
    return v


# ---- the phone's page at home ------------------------------------------------------------------------------------

_made = {}  # {folder: what MADE has}


def _made_here(d):
    if d not in _made:
        try:
            with open(os.path.join(d, MADE), encoding="utf-8") as f:
                got = json.load(f)
        except (OSError, ValueError):
            got = {}
        _made[d] = {k: [i for i in ids if isinstance(i, str)] for k, ids in got.items() if isinstance(ids, list)} \
            if isinstance(got, dict) else {}
    return _made[d]


def _load(d):
    """The playlists, never none for a file that can't be read: the phone would take that as all of them deleted."""
    v = myplaylists.load(d)
    if v.get("damaged"):
        raise myplaylists.Damaged(myplaylists.damaged(v))
    return v


def look(d, songs=None):
    """The playlists as the cloud answers the phone (GET /m/api/lists): {v, who, lists}, and here at home the folders
    they are in too. Damaged when they can't be read."""
    v = _load(d)
    fill = _smart(d, songs, v, [])
    lists = [wire(p, fill) for p in v["lists"]]
    folders = [{**f, "lists": [p["id"] for p in v["lists"] if p.get("folder") == f["id"]]}
               for f in v.get("folders", [])]
    said = [lists, folders] if folders else lists
    return {"v": hashlib.sha1(json.dumps(said, sort_keys=True).encode()).hexdigest()[:12], "who": "", "lists": lists,
            "folders": folders}


def apply(d, ops, songs=None, phone=""):
    """The changes of a phone (its own id), made in order (listops.js, listOp): ([ids done], [{id, no, name}], something
    changed). Damaged or Refused (`changed`: were any made before it) when the playlists can't be read or saved: the
    phone keeps its changes and sends them again, and those made already count once."""
    done, no, changed, made = [], [], False, _made_here(d)
    seen, mine = {i for ids in made.values() for i in ids}, made.pop(phone, [])
    made[phone], n = mine, len(mine)
    try:
        for op in ops:
            id = str(op.get("id") or "")
            if id not in seen:
                try:
                    got = _apply(d, op, songs)
                except myplaylists.InUse as e:
                    got = {"no": "used", "name": str(e)}
                except (TypeError, ValueError, AttributeError):  # (not a change at all: said, and never in the way of the rest)
                    got = {"no": "bad"}
                seen.add(id)
                mine.append(id)
                changed = changed or bool(got.get("ok"))
                if got.get("no"):
                    no.append({"id": id, "no": got["no"], "name": got.get("name") or ""})
            done.append(id)
    except (myplaylists.Damaged, OSError) as e:
        e.changed = changed
        raise
    finally:
        new = len(mine) > n
        del mine[:-MADE_KEPT]
        for old in list(made)[:-PHONES]:
            del made[old]
        if new:
            with contextlib.suppress(OSError):  # (remembered till The Crate is closed)
                _write(d, MADE, made)
    return done, no, changed


def _apply(d, op, songs):
    kind, id, now = op.get("op"), str(op.get("list") or ""), time.time()
    t = min(float(op["t"]), now) if isinstance(op.get("t"), (int, float)) and op["t"] > 0 else now
    keys = [nfc(k) for k in op.get("keys") or [] if isinstance(k, str)]
    if kind == "delete":
        p = find(_load(d), id)
        if not p:
            return {}
        if p.get("rules"):
            return {"no": "smart", "name": p["name"]}
        if t < float(p.get("t") or 0):
            return {"no": "edited", "name": p["name"]}
        myplaylists.delete(d, id, songs() if songs else None, untangle=True)
        return {"ok": True}
    with myplaylists._edit(d, mine=False) as v:
        p = find(v, id)
        if kind == "create":
            if p or not re.fullmatch(r"[0-9a-f]{6,20}", id):
                return {}
            if len(v["lists"]) >= myplaylists.MAX_LISTS:
                return {"no": "full"}
            p = {"id": id, "name": unique(v, op.get("name")), "items": [], "made": int(now), "t": t}
            if op.get("usb") is False:
                p["usb"] = False
            _add(p, op.get("items"))
            p["items"] = p["items"][:myplaylists.MAX_SONGS]
            v["lists"].insert(0, p)
            return {"ok": True}
        if not p:
            return {"no": "gone"}
        if kind == "usb":
            p.pop("usb", None)
            if not op.get("on"):
                p["usb"] = False
            return {"ok": True}
        if p.get("rules"):
            return {"no": "smart", "name": p["name"]}
        if kind == "rename":
            if not myplaylists.clean_name(op.get("name")):
                return {"no": "name", "name": p["name"]}
            p["name"] = unique(v, op["name"], skip=id)
            p.pop("auto", None)
        elif kind == "add":
            was = list(p["items"])
            _add(p, op.get("items"))
            if len(p["items"]) > myplaylists.MAX_SONGS:
                p["items"] = was
                return {"no": "full", "name": p["name"]}
        elif kind == "remove":
            was = p["items"]
            p["items"] = [i for i in was if not _known(i) & set(keys)]
            myplaylists.taken(p, was)
        elif kind == "move":
            it = next((i for i in p["items"] if keys and keys[0] in _known(i)), None)
            if it is None:
                return {}
            p["items"].remove(it)
            after = nfc(op.get("after"))
            n = next((n for n, i in enumerate(p["items"]) if after in _known(i)), None) if after else -1
            at = op.get("at") if isinstance(op.get("at"), int) else 0
            p["items"].insert(max(0, min(at, len(p["items"]))) if n is None else n + 1, it)
        else:
            return {"no": "bad"}
        p["t"] = max(float(p.get("t") or 0), t)
        return {"ok": True}


def _known(i):
    return {nfc(u) for k in ("rel", "link", "url") if i.get(k) for u in {i[k], i[k] if k == "rel" else bare(i[k])}}


def _add(p, items):
    have = set().union(*map(_known, p["items"])) if p["items"] else set()
    for w in items if isinstance(items, list) else []:
        i = _item(w) if isinstance(w, (str, dict)) and wkey(w) else {}
        if key(i) and not _known(i) & have:
            p["items"].append(i)
            have |= _known(i)
