#!/usr/bin/env python3
"""Your own tags on songs (tags.json): tag groups (Mood, Set, Venue, or your own) with tags in them, put on one song
or many at once, renamed, deleted, and used to filter the song list and to make Smartlists (myplaylists.py).

A song is known by its key (the same as its genre pick: genres.py), so a tag follows the song through a better copy
or a new file name (follow()). Picking tags to filter: tags in one group combine with OR, groups with AND (Lexicon's
way): Mood Dark + Mood Deep + Set Peak is (Dark or Deep) and Peak.

A file that won't read is never taken as no tags: a copy is kept beside it and every change is refused until it is
put right (as myplaylists.py).

Standard library only.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import threading
import unicodedata

FILE = "tags.json"
LOCK = ".tags.lock"
NAME_MAX = 40
MAX_GROUPS = 30
MAX_TAGS = 200       # in one group
MAX_ON_SONG = 60     # on one song
MAX_KEYS = 20000     # songs in one change
# (a first look: three groups to start from, saved once you change anything; rename or delete them as you like)
DEFAULT = [{"id": "mood", "name": "Mood", "tags": []}, {"id": "set", "name": "Set", "tags": []},
           {"id": "venue", "name": "Venue", "tags": []}]
_lock = threading.Lock()


def nfc(s):
    return unicodedata.normalize("NFC", str(s or ""))


def clean_name(name):
    """The name as typed: control characters, half a character pair (a broken emoji: it can't be saved) and runs of
    spaces out, cut to NAME_MAX."""
    name = re.sub(r"[\ud800-\udfff]", "", nfc(name))
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", name)).strip()[:NAME_MAX]


class Damaged(Exception):
    """The tags file can't be read: nothing is changed (a copy of it was kept) until it is put right."""


class Refused(Exception):
    """A change that wasn't made, saying why in plain words (a smartlist goes by that tag; the file couldn't be
    saved). Nothing was changed."""


def _bad(d, raw):
    name = f"{FILE}.damaged-{hashlib.sha1(raw).hexdigest()[:8]}"
    out = os.path.join(d, name)
    if not os.path.exists(out):
        with open(out + ".tmp", "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(out + ".tmp", out)
    return name


def _fresh():
    return {"groups": [dict(g, tags=[]) for g in DEFAULT], "songs": {}}


def load(d):
    """{"groups": [{id, name, tags: [{id, name}]}], "songs": {song key: [tag id]}}. A file that won't read:
    "damaged" names the copy kept of it, and _edit refuses every change."""
    try:
        with open(os.path.join(d, FILE), "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return _fresh()
    except OSError:
        return {"groups": [], "songs": {}, "damaged": FILE}
    try:
        v = json.loads(raw.decode("utf-8"))
        if not isinstance(v, dict) or not isinstance(v.get("groups", []), list) or not isinstance(v.get("songs", {}), dict) \
                or not all(isinstance(x, list) for x in (v.get("songs") or {}).values()):  # (a song's tags not a list)
            raise ValueError("not a record")
    except ValueError:
        try:
            return {"groups": [], "songs": {}, "damaged": _bad(d, raw)}
        except OSError:
            return {"groups": [], "songs": {}, "damaged": FILE}
    groups = []
    for g in v.get("groups") or []:
        if isinstance(g, dict) and isinstance(g.get("id"), str) and isinstance(g.get("name"), str):
            g["tags"] = [t for t in g.get("tags") or [] if isinstance(t, dict) and isinstance(t.get("id"), str)
                         and isinstance(t.get("name"), str)]
            groups.append(g)
    known = {t["id"] for g in groups for t in g["tags"]}
    songs = {}
    for k, ids in (v.get("songs") or {}).items():
        if isinstance(ids, list):
            ids = [i for i in dict.fromkeys(ids) if isinstance(i, str) and i in known]
            if ids:
                songs[nfc(k)] = ids
    v["groups"], v["songs"] = groups, songs
    v.pop("damaged", None)
    return v


def damaged(v):
    return (f"Your tags file can't be read, so nothing was changed. A copy was kept as {v['damaged']}."
            if v.get("damaged") else "")


def problem(d):
    return damaged(load(d))


def _save(d, v):
    """Written whole or not at all: a record that can't be written (a broken character) or a disk that refuses
    leaves the file as it was and no temp file behind."""
    tmp = os.path.join(d, FILE + ".tmp")
    try:
        raw = json.dumps(v, ensure_ascii=False, indent=0).encode("utf-8")
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(d, FILE))
    except (OSError, ValueError) as e:  # (UnicodeEncodeError is a ValueError)
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise Refused("Your tags couldn't be saved, so nothing was changed. Try again.") from e


@contextlib.contextmanager
def _edit(d):
    """One change at a time (the page, the phone, the decks' run): yields the record, saved after if it changed."""
    os.makedirs(d, exist_ok=True)
    with _lock, open(os.path.join(d, LOCK), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        if v.get("damaged"):
            raise Damaged(damaged(v))
        before = json.dumps(v, sort_keys=True)
        yield v
        if json.dumps(v, sort_keys=True) != before:
            _save(d, v)


def fresh(d):
    """After a file that won't read: start again with no tags (the copy kept of it stays beside it). None when done
    (or nothing was wrong), else why not."""
    os.makedirs(d, exist_ok=True)
    with _lock, open(os.path.join(d, LOCK), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        if not v.get("damaged"):
            return None
        if v["damaged"] == FILE or not os.path.exists(os.path.join(d, v["damaged"])):  # (no copy could be kept)
            return "Your tags file can't be opened. Check the disk, then try again."
        _save(d, _fresh())
    return None


def group_of(v, tag_id):
    return next((g for g in v["groups"] for t in g["tags"] if t["id"] == tag_id), None)


def tag_of(v, tag_id):
    return next((t for g in v["groups"] for t in g["tags"] if t["id"] == tag_id), None)


def count(v, tag_id):
    """How many songs have this tag."""
    return sum(1 for ids in v["songs"].values() if tag_id in ids)


def _taken(names, name, skip=None):
    return any(nfc(n).casefold() == name.casefold() for i, n in names if i != skip)


# ---- groups and tags --------------------------------------------------------------------------------------------

def group_add(d, name):
    """A new group, last: (its id, None) or (None, why not)."""
    name = clean_name(name)
    if not name:
        return None, "Type a name for the group."
    with _edit(d) as v:
        if len(v["groups"]) >= MAX_GROUPS:
            return None, f"Up to {MAX_GROUPS} groups."
        if _taken([(g["id"], g["name"]) for g in v["groups"]], name):
            return None, f"You already have a group called {name}."
        g = {"id": secrets.token_hex(4), "name": name, "tags": []}
        v["groups"].append(g)
        return g["id"], None


def group_rename(d, gid, name):
    name = clean_name(name)
    if not name:
        return "Type a name for the group."
    with _edit(d) as v:
        g = next((x for x in v["groups"] if x["id"] == gid), None)
        if not g:
            return "That group is gone."
        if _taken([(x["id"], x["name"]) for x in v["groups"]], name, skip=gid):
            return f"You already have a group called {name}."
        g["name"] = name
    return None


def _in_use(v, lists, ids, what):
    """A smartlist whose rules would pick more without these tags (a rule left with none of its tags in a group:
    "is not Dark" would pick every song; or an "is not" rule and songs with one of them) stops the delete, named.
    Refused, or None."""
    hit = []
    for p in lists:
        for r in (p.get("rules") or {}).get("rules") or []:
            if r.get("f") != "tag":
                continue
            by = {}
            for i in r.get("is") or []:
                g = group_of(v, i)
                if g:
                    by.setdefault(g["id"], set()).add(i)
            gone = ids & set(r.get("is") or [])
            if any(want and not want - ids for want in by.values()) or \
                    (r.get("not") and gone and any(gone & set(x) for x in v["songs"].values())):
                hit.append(p["name"])
                break
    if not hit:
        return None
    more = len(hit) - 1
    return Refused(f"{hit[0]}{f' and {more} other smartlist' + 's' * (more != 1) if more else ''} "
                   f"{'go' if more else 'goes'} by {what}. Change {'their' if more else 'its'} rules first.")


def _deleting(d, change):
    """A tag delete, done while the Smartlists are held still (myplaylists.drop_tags): `change(v, lists)` checks them
    (_in_use) and makes it, giving (its answer, the tag ids gone); the tags saved, those ids come out of their rules.
    Playlists that can't be read refuse it, never let through unchecked."""
    import myplaylists
    done = []

    def first(lists):
        with _edit(d) as v:
            done.append(change(v, lists))
        return done[0][1]
    try:
        myplaylists.drop_tags(d, first)
    except myplaylists.Damaged:
        raise Refused(myplaylists.CANT_CHECK) from None
    except myplaylists.Refused:  # (the rules couldn't be saved after the tags were: a Smartlist shows the tag gone)
        if not done:
            raise Refused(myplaylists.CANT_CHECK) from None
    return done[0][0]


def group_delete(d, gid):
    """The group and its tags go (off every song): how many songs lost a tag, or None if there is no such group.
    Refused when a smartlist goes by its tags."""
    def change(v, lists):
        g = next((x for x in v["groups"] if x["id"] == gid), None)
        if not g:
            return None, set()
        ids = {t["id"] for t in g["tags"]}
        stop = _in_use(v, lists, ids, "tags in " + g["name"])
        if stop:
            raise stop
        n = 0
        for k in list(v["songs"]):
            left = [i for i in v["songs"][k] if i not in ids]
            if len(left) != len(v["songs"][k]):
                n += 1
                if left:
                    v["songs"][k] = left
                else:
                    del v["songs"][k]
        v["groups"].remove(g)
        return n, ids
    return _deleting(d, change)


def tag_add(d, gid, name):
    """A new tag in a group: (its id, None) or (None, why not). A name the group already has gives that tag."""
    name = clean_name(name)
    if not name:
        return None, "Type a name for the tag."
    with _edit(d) as v:
        g = next((x for x in v["groups"] if x["id"] == gid), None)
        if not g:
            return None, "That group is gone."
        same = next((t for t in g["tags"] if nfc(t["name"]).casefold() == name.casefold()), None)
        if same:
            return same["id"], None
        if len(g["tags"]) >= MAX_TAGS:
            return None, f"Up to {MAX_TAGS} tags in a group."
        t = {"id": secrets.token_hex(5), "name": name}
        g["tags"].append(t)
        return t["id"], None


def tag_rename(d, tid, name):
    name = clean_name(name)
    if not name:
        return "Type a name for the tag."
    with _edit(d) as v:
        g = group_of(v, tid)
        if not g:
            return "That tag is gone."
        if _taken([(t["id"], t["name"]) for t in g["tags"]], name, skip=tid):
            return f"{g['name']} already has a tag called {name}."
        tag_of(v, tid)["name"] = name
    return None


def tag_delete(d, tid):
    """The tag goes, off every song: how many songs lost it, or None if there is no such tag. Refused when a
    smartlist goes by it alone."""
    def change(v, lists):
        g = group_of(v, tid)
        if not g:
            return None, set()
        stop = _in_use(v, lists, {tid}, tag_of(v, tid)["name"])
        if stop:
            raise stop
        n = 0
        for k in list(v["songs"]):
            if tid in v["songs"][k]:
                n += 1
                v["songs"][k] = [i for i in v["songs"][k] if i != tid]
                if not v["songs"][k]:
                    del v["songs"][k]
        g["tags"] = [t for t in g["tags"] if t["id"] != tid]
        return n, {tid}
    return _deleting(d, change)


# ---- tags on songs ----------------------------------------------------------------------------------------------

def put(d, keys, add=(), remove=()):
    """These tags onto (add) and off (remove) every song in keys: (how many songs changed, None) or (None, why).
    All or nothing: every song is checked before any is changed."""
    keys = list(dict.fromkeys(nfc(k) for k in keys if k))[:MAX_KEYS]
    with _edit(d) as v:
        known = {t["id"] for g in v["groups"] for t in g["tags"]}
        add = [i for i in dict.fromkeys(add) if i in known]
        remove = {i for i in remove if i in known}
        if not add and not remove:
            return None, "That tag is gone."
        new = {}
        for k in keys:
            was = v["songs"].get(k, [])
            now = [i for i in was if i not in remove] + [i for i in add if i not in was and i not in remove]
            if len(now) > MAX_ON_SONG:
                return None, f"Up to {MAX_ON_SONG} tags on a song. Nothing was changed."
            if now != was:
                new[k] = now
        for k, now in new.items():
            if now:
                v["songs"][k] = now
            else:
                v["songs"].pop(k, None)
        return len(new), None


def follow(d, pairs):
    """Songs known by a new key now ({old key: new key}: a better copy, a new file name): their tags go with them."""
    pairs = {nfc(a): nfc(b) for a, b in pairs.items() if a and b and a != b}
    if not pairs:
        return
    try:
        with _edit(d) as v:
            for a, b in pairs.items():
                if a in v["songs"]:
                    ids = v["songs"].pop(a)
                    v["songs"][b] = list(dict.fromkeys(v["songs"].get(b, []) + ids))
    except (Damaged, Refused):
        pass  # (the file is kept as it is: the page says so)


# ---- reading ----------------------------------------------------------------------------------------------------

def matches(v, ids, picked):
    """A song's tag ids against the tags picked: OR within a group, AND across groups ([] picked: every song)."""
    by = {}
    for p in picked:
        g = group_of(v, p)
        if g:
            by.setdefault(g["id"], set()).add(p)
    have = set(ids or ())
    return all(have & want for want in by.values())


def names(v, ids):
    """["Mood: Dark", ...] for a song's tag ids (the phone and the decks' comment show these)."""
    out = []
    for i in ids or ():
        g = group_of(v, i)
        if g:
            out.append(f"{g['name']}: {tag_of(v, i)['name']}")
    return out


def name_map(v):
    """{tag id: "Mood: Dark"}: sent once with the playlists, so the phone's songs carry only their tags' ids and a
    renamed tag changes one file in the cloud, not every song it is on."""
    return {t["id"]: f"{g['name']}: {t['name']}" for g in v["groups"] for t in g["tags"]}


def view(d):
    """For the pages: {groups: [{id, name, tags: [{id, name, n}]}], songs: {key: [ids]}, problem}."""
    v = load(d)
    n = {}
    for ids in v["songs"].values():
        for i in ids:
            n[i] = n.get(i, 0) + 1
    return {"groups": [{"id": g["id"], "name": g["name"],
                        "tags": [{"id": t["id"], "name": t["name"], "n": n.get(t["id"], 0)} for t in g["tags"]]}
                       for g in v["groups"]],
            "songs": v["songs"], "problem": damaged(v)}


def do(d, body, keys_here):
    """One change from the Mac page or the phone ({op, ...}): (what to say, None) or (None, why not).
    keys_here: the song keys in the library (a song not here any more is never tagged)."""
    op = str(body.get("op", ""))
    try:
        if op == "fresh":  # (the one button beside "can't be read")
            err = fresh(d)
            return (None, err) if err else ({"say": "Started your tags fresh."}, None)
        if op == "group":
            gid, err = group_add(d, body.get("name"))
            return (None, err) if err else ({"made": gid, "say": f"Made {clean_name(body.get('name'))}."}, None)
        if op == "group-rename":
            err = group_rename(d, str(body.get("id", "")), body.get("name"))
            return (None, err) if err else ({"say": f"Renamed to {clean_name(body.get('name'))}."}, None)
        if op == "group-delete":
            n = group_delete(d, str(body.get("id", "")))
            return (None, "That group is gone.") if n is None else ({"say": "Deleted." + (f" {n} song{'s' * (n != 1)} lost a tag." if n else "")}, None)
        if op == "tag":
            tid, err = tag_add(d, str(body.get("group", "")), body.get("name"))
            if err:
                return None, err
            keys = [k for k in map(nfc, body.get("keys") or []) if k in keys_here] if isinstance(body.get("keys"), list) else []
            if keys:
                n, err = put(d, keys, add=[tid])
                if err:
                    return None, err
            return {"made": tid, "say": f"Made {clean_name(body.get('name'))}." + (f" On {len(keys)} song{'s' * (len(keys) != 1)}." if keys else "")}, None
        if op == "tag-rename":
            err = tag_rename(d, str(body.get("id", "")), body.get("name"))
            return (None, err) if err else ({"say": f"Renamed to {clean_name(body.get('name'))}."}, None)
        if op == "tag-delete":
            n = tag_delete(d, str(body.get("id", "")))
            return (None, "That tag is gone.") if n is None else ({"say": "Deleted." + (f" {n} song{'s' * (n != 1)} lost it." if n else "")}, None)
        if op == "count":  # (the delete's confirm: how many songs lose it)
            v = load(d)
            gid = str(body.get("group", ""))
            if gid:
                g = next((x for x in v["groups"] if x["id"] == gid), None)
                ids = {t["id"] for t in g["tags"]} if g else set()
                return {"n": sum(1 for x in v["songs"].values() if ids & set(x))}, None
            return {"n": count(v, str(body.get("id", "")))}, None
        if op == "put":
            if not isinstance(body.get("keys"), list):
                return None, "Pick songs first."
            keys = [k for k in map(nfc, body["keys"]) if k in keys_here]
            if not keys:
                return None, "Those songs aren't on your Mac any more."
            add = [str(i) for i in body.get("add") or []] if isinstance(body.get("add", []), list) else []
            rem = [str(i) for i in body.get("remove") or []] if isinstance(body.get("remove", []), list) else []
            n, err = put(d, keys, add=add, remove=rem)
            if err:
                return None, err
            v, songs = load(d), f"{len(keys)} song{'s' * (len(keys) != 1)}"
            what = ", ".join(tag_of(v, i)["name"] for i in add + rem if tag_of(v, i))
            say = (f"Added {what} to {songs}." if add and not rem else f"Took {what} off {songs}." if rem and not add
                   else f"Changed tags on {songs}.")
            return {"n": n, "say": say}, None
    except (Damaged, Refused) as e:  # (said plainly: nothing was changed)
        return None, str(e)
    return None, "bad request"
