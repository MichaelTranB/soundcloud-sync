#!/usr/bin/env python3
"""The playlists you make in The Crate ("My playlists", my-playlists.json): made, renamed, deleted and put in order
on the page or the phone, songs added, taken out and moved. Each can start from a SoundCloud, Spotify or Apple Music
playlist link: its songs already here go in, in the playlist's order; the rest go the usual way (the list to get:
Soulseek, a free download, the shop links) and join it, at their place, when they land.

The decks get them in a folder of their own, "My playlists" (ledger.mine): never mixed with The Crate's own
playlists. A song you take out of one there stays out there (ledger.put_mine). A name you typed is never lost: one
already taken gets " (2)". A playlist can go in a folder of yours ("folders", a playlist's "folder"): each deck then
has that folder beside "My playlists", with its playlists in it (ledger.put_mine).

An item is {"rel"} (a song here), or a song still on the way: {"link", "artist", "title", "secs"} (Spotify, Apple
Music) or {"url"} (a SoundCloud track); "rel" is filled in once it is here (fill()).

Standard library only: sync.sh runs `myplaylists.py tobuy DIR` on the Mac's own Python.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import unicodedata

FILE = "my-playlists.json"
LOCK = ".my-playlists.lock"
MAX_LISTS = 500
MAX_FOLDERS = 100
MAX_SONGS = 5000
NAME_MAX = 80
API_TRACK = re.compile(r"^https://api[a-z0-9-]*\.soundcloud\.com/tracks/(\d+)", re.I)  # a track by its id (scimport.BARE)
MINE_PREFIX = "My playlists / "  # (how the decks' playlist list names one of yours: never the same as one of The Crate's)
_mine = threading.Lock()


def nfc(s):
    return unicodedata.normalize("NFC", str(s or ""))


def gkey(s):
    """A genre as a Smartlist's rule matches it on a song (_rule_ok): genres.norm, the rule your genre list itself
    goes by ("house" is House, "Future-Bass" is Future Bass, "Straße" is not "STRASSE"), so a rule picks the songs of
    the one genre it names, never of two your list keeps apart. Every check of a rule's genres goes by it, so what
    one lets through is what the rule picks. (Dec 22: casefold here made Straße and STRASSE, two genres on the list,
    one to a rule.)"""
    import genres
    return genres.norm(s)


def unbroken(s):
    """Half a character pair out (a broken emoji: it can't be saved)."""
    return re.sub(r"[\ud800-\udfff]", "", s)


def clean_name(name):
    """The name as typed: control characters, half a character pair and runs of spaces out, cut to NAME_MAX."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", unbroken(nfc(name)))).strip()[:NAME_MAX]


class Refused(OSError):
    """The file couldn't be saved, in plain words: nothing was changed. (An OSError, as the disk's own error was, so
    every caller that already stops on one still does.) `fix`: the one button that does the whole fix, when there
    is one."""
    fix = ""


class InUse(Refused):
    """A playlist a Smartlist goes by isn't deleted (delete): `fix` as above."""


class Damaged(Exception):
    """The playlists file can't be read: nothing is changed (a copy of it was kept) until it is put right."""


def _bad(d, raw):
    """A copy of a playlists file that won't read, beside it (once per content): its name."""
    name = f"{FILE}.damaged-{hashlib.sha1(raw).hexdigest()[:8]}"
    out = os.path.join(d, name)
    if not os.path.exists(out):
        with open(out + ".tmp", "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(out + ".tmp", out)
    return name


def load(d):
    """The playlists. A file that won't read is never taken as none: "damaged" names the copy kept of it, and every
    change is refused (_edit) so the next one can't write over it."""
    try:
        with open(os.path.join(d, FILE), "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        raw = None
    except OSError:
        return {"lists": [], "damaged": FILE}
    v = {}
    if raw is not None:
        try:
            v = json.loads(raw.decode("utf-8"))
            if not isinstance(v, dict):
                raise ValueError("not a record")
        except ValueError:
            try:
                return {"lists": [], "damaged": _bad(d, raw)}
            except OSError:
                return {"lists": [], "damaged": FILE}
    lists = []
    for p in v.get("lists") or []:
        if isinstance(p, dict) and p.get("id") and isinstance(p.get("name"), str):
            p["items"] = [i for i in p.get("items") or [] if isinstance(i, dict) and key(i)]
            lists.append(p)
    v["lists"] = lists
    if "folders" in v:
        v["folders"] = [{"id": f["id"], "name": f["name"]} for f in v["folders"] or [] if isinstance(f, dict)
                        and isinstance(f.get("id"), str) and f["id"] and isinstance(f.get("name"), str)] \
            if isinstance(v["folders"], list) else []
    known = {f["id"] for f in v.get("folders") or []}
    for p in lists:
        if "folder" in p and p["folder"] not in known:  # (its folder is gone: with the ones in none)
            del p["folder"]
    v.pop("damaged", None)
    return v


def damaged(v):
    return (f"Your playlists file can't be read, so nothing was changed. A copy was kept as {v['damaged']}."
            if v.get("damaged") else "")


def problem(d):
    """What the pages say when the playlists file can't be read ("" when it reads)."""
    return damaged(load(d))


def _save(d, v):
    """Written whole or not at all: a record that can't be written or a disk that refuses leaves the file as it was
    and no temp file behind."""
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
        raise Refused("Your playlists couldn't be saved, so nothing was changed. Try again.") from e


@contextlib.contextmanager
def _edit(d, mine=True):
    """One change at a time (the page, the phone, an import and the decks' run): yields the record, saved after.
    `mine`: a change of yours, so a playlist it changed has the time of it ("t": listsync.py goes by it). A song that
    only landed or moved isn't one."""
    os.makedirs(d, exist_ok=True)
    with _mine, open(os.path.join(d, LOCK), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        if v.get("damaged"):  # (never written over: the copy kept of it, and the change refused)
            raise Damaged(damaged(v))
        before, was = json.dumps(v, sort_keys=True), {p["id"]: (_look(p), p.get("t")) for p in v["lists"]} if mine else {}
        yield v
        for p in v["lists"] if mine else ():
            look, t = was.get(p["id"], ("", None))
            if p.get("t") == t and _look(p) != look:
                p["t"] = round(time.time(), 3)
        if json.dumps(v, sort_keys=True) != before:
            _save(d, v)


def _look(p):
    return json.dumps([p["name"], p.get("usb"), [key(i) for i in p["items"]]])


def key(item):
    """What one item is known by: its song, else the link it is on the way from."""
    return item.get("rel") or item.get("link") or item.get("url") or ""


def bare(url):
    """A link without what opens a private playlist or track, as the account and the phone have it (scimport.SECRET)."""
    import scimport
    return scimport.SECRET.sub(r"\1", url)


def unique(v, name, skip=None):
    """`name`, or `name (2)`, `name (3)`... when another playlist has it (case and accents aside)."""
    return _free(clean_name(name) or "New playlist", {p["name"] for p in v["lists"] if p["id"] != skip})


def _free(base, names):
    taken = {nfc(n).casefold() for n in names}
    out, n = base, 2
    while out.casefold() in taken:
        tail = f" ({n})"
        out, n = base[:NAME_MAX - len(tail)] + tail, n + 1
    return out


def find(v, id):
    return next((p for p in v["lists"] if p["id"] == id), None)


def create(d, name="", rels=(), source=None):
    """A new playlist at the top of the list: (it, None) or (None, why not)."""
    with _edit(d) as v:
        if len(v["lists"]) >= MAX_LISTS:
            return None, f"You have {MAX_LISTS} playlists. Delete one first."
        p = {"id": secrets.token_hex(5), "name": unique(v, name), "items": [], "made": int(time.time())}
        if source:
            p["from"] = source
        for r in dict.fromkeys(nfc(r) for r in rels if r):
            p["items"].append({"rel": r})
        v["lists"].insert(0, p)
        return dict(p), None


def rename(d, id, name):
    """The name as typed (" (2)" when another playlist has it); None when there is no such playlist."""
    if not clean_name(name):
        return None
    with _edit(d) as v:
        p = find(v, id)
        if not p:
            return None
        p["name"] = unique(v, name, skip=id)
        p.pop("auto", None)  # (yours now: an import's title never comes over it)
        return p["name"]


def refusal(hit, what):
    """The words when a Smartlist goes by what is being deleted (tags.py says the same)."""
    more = len(hit) - 1
    return (f"{hit[0]}{f' and {more} other smartlist' + 's' * (more != 1) if more else ''} "
            f"{'go' if more else 'goes'} by {what}. Change {'their' if more else 'its'} rules first.")


def delete(d, id, songs=None, untangle=False):
    """The playlist goes (its songs stay on the Mac and the USB); a SoundCloud link it came from stops being read.
    A Smartlist that goes by it loses it from its rules, unless that could make it pick more songs or break it: the
    rule would name nothing still here (yours, or a playlist songs came from: `songs`, the library; without it none
    counts), or an "is not" rule and songs in it. Then the delete is refused, the Smartlist named, and
    `refused.fix` is the one button that takes it out of those rules anyway (`untangle`: the songs it held join an
    "is not" one), when each rule still names something here after; never a rule left with nothing in it."""
    came = _came(songs)
    with _edit(d) as v:
        p = find(v, id)
        if not p:
            return False
        hit, trim, full, fixable = [], [], any(i.get("rel") for i in p["items"]), True
        mine = {q["id"] for q in v["lists"] if not q.get("rules") and q["id"] != id}
        for q in (v["lists"] if not p.get("rules") else ()):  # (no rule goes by a Smartlist: _live)
            for r in (q.get("rules") or {}).get("rules") or []:
                if r.get("f") != "list" or "m:" + id not in (r.get("is") or []):
                    continue
                left = [x for x in r["is"] if x != "m:" + id]
                here = [x for x in left if (x[2:] in mine if x.startswith("m:") else
                                            x.startswith("p:") and x[2:] in came)]
                sound = bool(here) and (not r.get("not") or len(here) == len(left))  # (as why() asks of it after)
                if sound and not (r.get("not") and full):
                    trim.append((r, left))
                    continue
                hit += [q["name"]] if q["name"] not in hit else []
                fixable = fixable and sound
                if sound and untangle:
                    trim.append((r, left))
        if hit and not (untangle and fixable):
            no = InUse(refusal(hit, p["name"]))
            no.fix = (f"Take it out of {hit[0]}'s rules and delete" if len(hit) == 1 else
                      "Take it out of their rules and delete") if fixable else ""
            raise no
        for r, left in trim:
            r["is"] = left
        v["lists"].remove(p)
    sc = (p.get("from") or {}).get("sc")
    if sc and not any((q.get("from") or {}).get("sc") == sc for q in load(d)["lists"]):
        try:  # (only the reading made for it: a SoundCloud playlist you also bring in as its own stays)
            import scimport
            if any(i["id"] == sc and i.get("mine") for i in scimport.load(d)["imports"]):
                scimport.remove(d, sc)
        except Exception:
            pass
    return True


def order(d, ids):
    """The playlists in this order (any left out keep theirs, after)."""
    with _edit(d) as v:
        at = {p["id"]: p for p in v["lists"]}
        first = [at[i] for i in dict.fromkeys(ids) if i in at]
        v["lists"] = first + [p for p in v["lists"] if p not in first]
        return [p["id"] for p in v["lists"]]


def add(d, id, rels):
    """Songs onto the end of a playlist, each once: how many went in (None: no such playlist)."""
    with _edit(d) as v:
        p = find(v, id)
        if not p or p.get("rules"):  # (a Smartlist fills itself from its rules)
            return None
        have = {key(i) for i in p["items"]}
        n = 0
        for r in dict.fromkeys(nfc(r) for r in rels if r):
            if r not in have and len(p["items"]) < MAX_SONGS:
                p["items"].append({"rel": r})
                have.add(r)
                n += 1
        return n


def remove(d, id, keys):
    """Songs (or songs on the way) out of a playlist: how many came out."""
    keys = {nfc(k) for k in keys}
    with _edit(d) as v:
        p = find(v, id)
        if not p or p.get("rules"):
            return None
        was = p["items"]
        p["items"] = [i for i in was if key(i) not in keys]
        taken(p, was)
        return len(was) - len(p["items"])


def taken(p, was):
    """The songs taken out of a playlist made from a link (it had `was`) are noted, so the next reading of the link
    doesn't bring them back (fill)."""
    if p.get("from"):
        have = {i.get("url") for i in p["items"]}
        out = [i["url"] for i in was if i.get("url") and i["url"] not in have]
        if out:
            p["out"] = list(dict.fromkeys([*(p.get("out") or []), *out]))


def move(d, id, keys):
    """A playlist's songs in this order (any left out keep their order, after)."""
    keys = [nfc(k) for k in keys]
    with _edit(d) as v:
        p = find(v, id)
        if not p or p.get("rules"):
            return None
        at = {key(i): i for i in p["items"]}
        first = [at[k] for k in dict.fromkeys(keys) if k in at]
        p["items"] = first + [i for i in p["items"] if i not in first]
        return True


def usb(d, id, on):
    """On the USB and the decks, or in The Crate only: off, each deck's copy of it goes at the next sync as a deleted
    playlist's does (ledger.mine: the songs stay). None when there is no such playlist."""
    with _edit(d) as v:
        p = find(v, id)
        if not p:
            return None
        if on:
            p.pop("usb", None)
        else:
            p["usb"] = False
        return True


def on_usb(d):
    """What the decks have of your playlists, to tell whether a change is one for them."""
    v = load(d)
    at = {f["id"]: [f["id"], f["name"]] for f in v.get("folders") or []}
    return [[p["id"], p["name"], [i.get("rel") for i in p["items"] if i.get("rel")], p.get("rules"),
             at.get(p.get("folder"))] for p in v["lists"] if p.get("usb") is not False]


# ---- Folders of yours: each one a folder of its own at the top of every deck ------------------------------------

def folders(d):
    """Your folders for the decks: [(id, name, [the ids of the playlists in it])] in your order (dj.py gives them
    to every library with deck()). A file that won't read raises, as deck() does."""
    v = load(d)
    if v.get("damaged"):
        raise Damaged(damaged(v))
    return [(f["id"], f["name"], [p["id"] for p in v["lists"] if p.get("folder") == f["id"]])
            for f in v.get("folders") or []]


def folder_name(v, name, skip=None):
    """`name`, or `name (2)`... when another folder has it, or it is one of The Crate's own on the decks."""
    import ledger
    return _free(clean_name(name) or "New folder",
                 {f["name"] for f in v.get("folders") or [] if f["id"] != skip} | set(ledger.OURS))


def folder_create(d, name="", ids=()):
    """A new folder, after the others, with these playlists in it: (it, None) or (None, why not)."""
    with _edit(d) as v:
        if len(v.get("folders") or []) >= MAX_FOLDERS:
            return None, f"You have {MAX_FOLDERS} folders. Remove one first."
        f = {"id": secrets.token_hex(5), "name": folder_name(v, name)}
        v.setdefault("folders", []).append(f)
        for p in v["lists"]:
            if p["id"] in ids:
                p["folder"] = f["id"]
        return dict(f), None


def folder_rename(d, id, name):
    """The name as typed (" (2)" when another folder has it); None when there is no such folder."""
    if not clean_name(name):
        return None
    with _edit(d) as v:
        f = next((f for f in v.get("folders") or [] if f["id"] == id), None)
        if not f:
            return None
        f["name"] = folder_name(v, name, skip=id)
        return f["name"]


def folder_remove(d, id):
    """The folder goes; its playlists stay, in no folder. False when there is no such folder."""
    with _edit(d) as v:
        left = [f for f in v.get("folders") or [] if f["id"] != id]
        if len(left) == len(v.get("folders") or []):
            return False
        v["folders"] = left
        for p in v["lists"]:
            if p.get("folder") == id:
                del p["folder"]
        return True


def put_in(d, id, folder=""):
    """A playlist into a folder of yours, or out of its folder (""): None when there is no such playlist or folder."""
    with _edit(d) as v:
        p = find(v, id)
        if not p or folder and not any(f["id"] == folder for f in v.get("folders") or []):
            return None
        p.pop("folder", None)
        if folder:
            p["folder"] = folder
        return True


def deck(d, songs=None, remember=True, all=False):
    """For the decks: [(id, name, [rels])] in your order, the songs here only, each once; not one that is off the USB
    (usb(); `all`: that one too, for the pages' and the phone's playlists). A Smartlist is filled
    from its rules over `songs` (the library: dj.library) and left out when no songs are given. One that is broken
    (why(): its page shows the error chip and its fix) keeps the songs the decks were last given for it
    (ON_DECKS, noted each time unless `remember` is off: the pages' look), never none, never every song: the note
    keeps all of them (a song missing from one reading of the library is not dropped for good), the decks get
    those here. Where none of them is here, or the note has none for one a deck holds (the note lost), its id is
    marked ledger.KEEP: each deck's copy of it stays exactly as it is. When the note can't be read, the decks'
    run stops here so each deck's folder of them is left as it is, as for a playlists file that won't read."""
    v = load(d)
    if v.get("damaged"):  # (never taken as no playlists: that would empty every deck's folder of them)
        raise Damaged(damaged(v))
    ctx = _smart_ctx(d, v, songs) if songs is not None and any(p.get("rules") for p in v["lists"]) else None
    was, now, out, held = _on_decks(d) if ctx is not None else None, {}, [], None
    for p in v["lists"]:
        if p.get("usb") is False and not all:
            continue
        if p.get("rules"):
            if ctx is None:
                continue
            if not broken(p["rules"], ctx):
                rels = now[p["id"]] = smart_rels(p["rules"], ctx)
            elif was is None and remember:
                raise Damaged(f"What your decks have of {p['name']} can't be read, so your playlists on them were "
                              "left as they are.")
            elif p["id"] not in (was or {}):  # (broken since it was made, or its note lost)
                if remember:
                    held = _on_a_deck(d) if held is None else held
                    if p["id"] in held:  # (a deck has it: its copy stays as it is, never deleted)
                        out.append((_keep(p["id"]), p["name"], []))
                continue  # (never given to the decks: it stays off them)
            else:  # (of them, the songs still here)
                here = {nfc(s.get("rel")) for s in songs}
                now[p["id"]] = was[p["id"]]
                rels = [r for r in was[p["id"]] if nfc(r) in here]
                if not rels and was[p["id"]] and remember:  # (none here this run: each deck's copy as it is)
                    out.append((_keep(p["id"]), p["name"], []))
                    continue
            out.append((p["id"], p["name"], rels))
        else:
            out.append((p["id"], p["name"], list(dict.fromkeys(i["rel"] for i in p["items"] if i.get("rel")))))
    if remember and ctx is not None and now != was:
        _note_on_decks(d, now)
    return out


ON_DECKS = "smartlists-on-decks.json"  # {Smartlist id: [rel]}: what the decks were last given of each


def _keep(id):
    import ledger
    return ledger.KEEP + id


def _on_a_deck(d):
    """The ids of your playlists some deck holds a copy of (each deck's record, ledger.py)."""
    import ledger
    out = set()
    for lib in ledger.load(d).values():
        mine = lib.get("mine") if isinstance(lib, dict) and isinstance(lib.get("mine"), dict) else {}
        more = mine.get("folders") if isinstance(mine.get("folders"), dict) else {}  # (each folder of yours)
        for rec in [mine, *more.values()]:
            ids = rec.get("ids") if isinstance(rec, dict) else None
            out |= set(ids) if isinstance(ids, dict) else set()
    return out


def _on_decks(d):
    """ON_DECKS as written ({} before the decks were first given a Smartlist), or None when it won't read."""
    try:
        with open(os.path.join(d, ON_DECKS), "rb") as f:
            v = json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if not isinstance(v, dict) or not all(isinstance(r, list) and all(isinstance(x, str) for x in r)
                                          for r in v.values()):
        return None
    return v


def _note_on_decks(d, now):
    """ON_DECKS written whole or not at all. One that can't be written stops the decks' run (Refused): a Smartlist
    that broke later would otherwise not know what its decks hold."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=d, prefix=ON_DECKS + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(now, ensure_ascii=False).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(d, ON_DECKS))
    except (OSError, ValueError) as e:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise Refused("What your decks have of your smartlists couldn't be saved, so your playlists on them were "
                      "left as they are.") from e


def coming(d):
    """The links on the way (not here yet), for the Mac page's count."""
    return {key(i) for p in load(d)["lists"] for i in p["items"] if not i.get("rel")}


def view(d, songs=None):
    """The playlists for the Mac page and the phone: [{id, name, n (here), N (in it), coming, state, error, from, usb,
    folder ("" in none), items: [{key, rel} or {key, artist, title} on the way]}]. A Smartlist has smart: true and its
    rules, its songs worked out from `songs` (the library) when given."""
    out = []
    v = load(d)
    ctx = _smart_ctx(d, v, songs) if songs is not None and any(p.get("rules") for p in v["lists"]) else None
    for p in v["lists"]:
        if p.get("rules"):
            bad = why(p["rules"], ctx) if ctx is not None else ""
            rels = smart_rels(p["rules"], ctx) if ctx is not None and not bad else []
            out.append({"id": p["id"], "name": p["name"], "n": len(rels), "N": len(rels), "coming": 0,
                        "state": "error" if bad else "", "error": bad, "from": "", "url": "",
                        "usb": p.get("usb") is not False, "folder": p.get("folder", ""), "smart": True,
                        "rules": p["rules"], "items": [{"key": r, "rel": r} for r in rels]})
            continue
        items = [{"key": key(i), "rel": i["rel"]} if i.get("rel") else
                 {"key": key(i), "artist": i.get("artist", ""), "title": i.get("title", "")} for i in p["items"]]
        f = p.get("from") or {}
        n = sum(1 for i in items if i.get("rel"))
        out.append({"id": p["id"], "name": p["name"], "n": n, "N": len(items), "coming": len(items) - n,
                    "state": f.get("state", ""), "error": f.get("error", ""), "from": f.get("service", ""),
                    "url": f.get("url", ""), "usb": p.get("usb") is not False, "folder": p.get("folder", ""),
                    "items": items})
    return out


# ---- Smartlists: playlists that fill themselves from rules ------------------------------------------------------
# {"match": "all" | "any", "rules": [rule]}, a rule one of:
#   {"f": "genre", "is": [genre names], "not": bool}    the song has one of these genres (or none of them)
#   {"f": "tag", "is": [tag ids], "not": bool}           its tags (tags.py): OR within a group, AND across groups
#   {"f": "bpm", "min": n, "max": n}                     its BPM in the range (either end may be left open)
#   {"f": "key", "is": ["8A", ...], "not": bool}         its key on the mixing wheel (Camelot)
#   {"f": "added", "days": n, "not": bool}               came in the last n days (or longer ago)
#   {"f": "list", "is": ["m:<id>" | "p:<name>"], "not": bool}  on one of your playlists, or a playlist it came from
# Songs newest first. Rating and energy aren't read from any file yet, so there is no rule for them.

FIELDS = ("genre", "tag", "bpm", "key", "added", "list")
MAX_RULES = 20
MAX_VALUES = 200
WHEEL = {"C": "8B", "G": "9B", "D": "10B", "A": "11B", "E": "12B", "B": "1B", "F#": "2B", "C#": "3B", "Ab": "4B",
         "Eb": "5B", "Bb": "6B", "F": "7B", "Am": "8A", "Em": "9A", "Bm": "10A", "F#m": "11A", "C#m": "12A",
         "Abm": "1A", "Ebm": "2A", "Bbm": "3A", "Fm": "4A", "Cm": "5A", "Gm": "6A", "Dm": "7A"}
_SAME = {"Db": "C#", "Gb": "F#", "G#": "Ab", "D#": "Eb", "A#": "Bb", "Cb": "B", "E#": "F", "Fb": "E", "B#": "C"}


def wheel(k):
    """A key as the mixing wheel's number ("8A"), from Camelot ("8A", "08a"), Open Key ("1m" is Am, "1d" is C) or
    its name in any case ("Am", "AM", "A minor", "a Minor", "G#m", "Bb major", "Ebmaj"); "" when unknown."""
    k = str(k or "").strip()
    m = re.fullmatch(r"0?(\d{1,2})\s*([ABabMmDd])", k)
    if m and 1 <= int(m.group(1)) <= 12:
        n, x = int(m.group(1)), m.group(2)
        if x in "ABab":
            return f"{n}{x.upper()}"
        return f"{(n + 6) % 12 + 1}{'A' if x in 'Mm' else 'B'}"  # (Open Key 1 is Camelot 8)
    m = re.fullmatch(r"([A-Ga-g])\s*([#♯b♭]?)\s*([A-Za-z]*)\.?", k)
    if not m:
        return ""
    how = m.group(3)
    if how.lower() in ("", "maj", "major", "ma"):
        minor = False
    elif how.lower() in ("m", "min", "minor", "mi"):
        minor = True
    else:
        return ""
    root = m.group(1).upper() + {"♯": "#", "♭": "b"}.get(m.group(2), m.group(2))
    root = _SAME.get(root, root)
    return WHEEL.get(root + ("m" if minor else ""), "")


def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if 0 < x < 1000 else None


def clean_rules(raw):
    """The rules as the page sent them, checked: (rules, None) or (None, why not)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        return None, "Add a rule first."
    out = []
    for r in raw["rules"][:MAX_RULES + 1]:
        if not isinstance(r, dict) or r.get("f") not in FIELDS:
            return None, "That rule isn't one The Crate knows."
        f, neg = r["f"], bool(r.get("not"))
        if f == "bpm":
            lo, hi = _num(r.get("min")), _num(r.get("max"))
            if lo is None and hi is None:
                return None, "Type a BPM range."
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
            out.append({"f": f, "min": lo, "max": hi})
            continue
        if f == "added":
            try:
                days = int(r.get("days"))
            except (TypeError, ValueError):
                days = 0
            if not 1 <= days <= 3650:
                return None, "Type how many days."
            out.append({"f": f, "days": days, "not": neg})
            continue
        vals = r.get("is") if isinstance(r.get("is"), list) else []
        vals = list(dict.fromkeys(unbroken(nfc(x)).strip() for x in vals if isinstance(x, str)))
        vals = [x for x in vals if x][:MAX_VALUES]
        if f == "key":
            vals = list(dict.fromkeys(w for w in map(wheel, vals) if w))
        if f == "list":
            vals = [x for x in vals if re.fullmatch(r"(m:[0-9a-f]{6,20}|p:.{1,200})", x)]
        if not vals:
            return None, {"genre": "Pick a genre.", "tag": "Pick a tag.", "key": "Pick a key.",
                          "list": "Pick a playlist."}[f]
        out.append({"f": f, "is": vals, "not": neg})
    if not out:
        return None, "Add a rule first."
    if len(out) > MAX_RULES:
        return None, f"Up to {MAX_RULES} rules."
    return {"match": "any" if raw.get("match") == "any" else "all", "rules": out}, None


def _smart_ctx(d, v, songs):
    """What the rules are checked against: the songs, their tags, your playlists' songs."""
    import tags as tagstore
    try:
        tv = tagstore.load(d)
    except Exception:
        tv = {"groups": [], "songs": {}}
    mine = {p["id"]: {nfc(i["rel"]) for i in p["items"] if i.get("rel")} for p in v["lists"] if not p.get("rules")}
    group = {t["id"]: g["id"] for g in tv.get("groups") or [] for t in g["tags"]}
    return {"songs": songs, "tags": tv, "mine": mine, "now": time.time(), "group": group, "came": _came(songs),
            "gone": tagstore.damaged(tv) or GONE}


def _came(songs):
    """Every playlist a song here came from (the sync's, another USB's, a SoundCloud one brought in)."""
    return {nfc(x) for s in songs or () for x in [*(s.get("lists") or []), s.get("playlist") or ""] if x}


GONE = "A tag in its rules is gone. Edit its rules."
CANT_CHECK = "Can't check your Smartlists right now. Try again."  # (a tag, playlist or genre delete)
LIST_GONE = "A playlist in its rules is gone. Edit its rules."


def _wanted(r, ctx):
    """A tag rule's tags still here, by group ([] when every one is gone)."""
    group = ctx.get("group")
    if group is None:  # (a context made by hand)
        group = ctx["group"] = {t["id"]: g["id"] for g in ctx["tags"].get("groups") or [] for t in g["tags"]}
    by = {}
    for i in r["is"]:
        if i in group:
            by.setdefault(group[i], set()).add(i)
    return list(by.values())


def _lists_here(r, ctx):
    """A playlist rule's playlists still here: yours (not a Smartlist) and the ones songs came from."""
    if ctx.get("came") is None:  # (a context made by hand)
        ctx["came"] = _came(ctx.get("songs"))
    return [x for x in r.get("is") or [] if (x[2:] in ctx["mine"] if x.startswith("m:") else
                                             x.startswith("p:") and x[2:] in ctx["came"])]


def why(rules, ctx):
    """Why a Smartlist is never run ("" when it can be): a tag or playlist its rules go by is gone (deleted, a file
    started fresh or edited by hand, a playlist brought in taken off). Run without it, it could pick more songs than
    it did, even every song ("is not Warmup" with no Warmup), so it picks none and the page says why."""
    for r in rules.get("rules") or []:
        if r.get("f") == "tag":  # (every one of its tags: one gone could be all of a group, and pick more)
            if not _wanted(r, ctx) or any(i not in ctx["group"] for i in r["is"]):
                return ctx.get("gone") or GONE
        elif r.get("f") == "list":
            here = _lists_here(r, ctx)
            if not here or (r.get("not") and len(here) < len(r["is"])):  # ("is": one of them is still something)
                return LIST_GONE
    return ""


def broken(rules, ctx):
    return bool(why(rules, ctx))


def _rule_ok(r, s, ctx):
    f = r["f"]
    if f == "bpm":  # (a range with both ends counts a song read at half or double time: 70 is 140)
        b, lo, hi = _num(s.get("bpm")), r["min"], r["max"]
        if b is None:
            return False
        ins = lambda x: (lo is None or x >= lo - 0.05) and (hi is None or x <= hi + 0.05)
        return ins(b) or (lo is not None and hi is not None and (ins(b * 2) or ins(b / 2)))
    if f == "added":
        hit = (ctx["now"] - float(s.get("mtime") or 0)) <= r["days"] * 86400
    elif f == "genre":
        want = {gkey(x) for x in r["is"]}
        hit = any(gkey(g) in want for g in s.get("genres") or [])
    elif f == "tag":  # (OR within a group, AND across groups: tags.matches)
        want = _wanted(r, ctx)
        if not want:
            return False  # (every one of its tags is gone: it picks nothing, "is not" too, never the whole library)
        have = set(ctx["tags"]["songs"].get(nfc(s.get("key")), ()))
        hit = all(have & w for w in want)
    elif f == "key":
        hit = wheel(s.get("musical_key")) in r["is"]
    else:  # list
        here = _lists_here(r, ctx)
        if not here:
            return False  # (every one of its playlists is gone: it picks nothing, "is not" too)
        rel = nfc(s.get("rel"))
        came = {nfc(x) for x in s.get("lists") or []} | ({nfc(s["playlist"])} if s.get("playlist") else set())
        hit = any(rel in ctx["mine"].get(x[2:], ()) if x.startswith("m:") else x[2:] in came for x in here)
    return hit != r.get("not", False)


def smart_rels(rules, ctx):
    """A Smartlist's songs: [rel], newest first, at most MAX_SONGS. None when something its rules go by is gone."""
    rs, any_ = rules.get("rules") or [], rules.get("match") == "any"
    if not rs or ctx is None or why(rules, ctx):
        return []
    hits = [s for s in ctx["songs"] if s.get("rel") and
            (any if any_ else all)(_rule_ok(r, s, ctx) for r in rs)]
    hits.sort(key=lambda s: (-float(s.get("mtime") or 0), str(s.get("rel"))))
    return list(dict.fromkeys(s["rel"] for s in hits))[:MAX_SONGS]


def _live(d, rules, v=None, me=None):
    """None when every tag, playlist and genre the rules name is here, else why not ("That tag is gone."). One of
    your playlists only: a Smartlist never goes by a Smartlist (or by itself). v: your playlists as they are now. A
    genre is on your list, or in the rules Smartlist `me` has now: an editor opened before House was renamed or
    taken off never saves "is not House" (every song)."""
    for r in rules["rules"]:
        if r["f"] != "list":
            continue
        v = v or load(d)
        for x in r["is"]:
            q = find(v, x[2:]) if x.startswith("m:") else {}
            if q is None:
                return "That playlist is gone."
            if q and (q.get("rules") or q["id"] == me):
                return "A smartlist can't go by a smartlist."
    named = [x for r in rules["rules"] if r["f"] == "genre" for x in r["is"]]
    if named:
        import genres
        v = v or load(d)
        g = genres.load(d)  # (your list, and the songs' own picks: the genres songs can have)
        had = (((find(v, me) if me else None) or {}).get("rules") or {}).get("rules") or []
        here = {gkey(x) for x in [*g["list"], *(x for picks in g["songs"].values() for x in picks)]} | \
               {gkey(x) for r in had if r.get("f") == "genre" for x in r.get("is") or []}
        if any(gkey(x) not in here for x in named):  # (as the rule matches: Trance renamed Psytrance is gone)
            return "That genre is gone."
    tag_rules = [r for r in rules["rules"] if r["f"] == "tag"]
    if not tag_rules:
        return None
    import tags as tagstore
    tv = tagstore.load(d)
    if tv.get("damaged"):
        return tagstore.damaged(tv)
    known = {t["id"] for g in tv["groups"] for t in g["tags"]}
    if any(i not in known for r in tag_rules for i in r["is"]):  # (every one: a tag left out could pick more)
        return "That tag is gone."
    return None


def drop_tags(d, first):
    """Tags deleted (tags.py): out of every Smartlist's rules. `first(lists)` is the delete, made while the
    Smartlists are held still, giving the tag ids gone: it refuses one that would leave a rule without a tag of a
    group it named, so what each Smartlist picks stays the same (and a refusal changes nothing here)."""
    with _edit(d) as v:
        ids = set(first(v["lists"]))
        for p in v["lists"]:
            for r in (p.get("rules") or {}).get("rules") or []:
                if r.get("f") == "tag" and ids & set(r.get("is") or []):
                    left = [i for i in r["is"] if i not in ids]
                    if left:  # (never a rule with none: that is tags.py's refusal, and it stays as it was)
                        r["is"] = left


def smart_create(d, name, rules):
    """A new Smartlist at the top of the list: (it, None) or (None, why not)."""
    rules, err = clean_rules(rules)
    if err:
        return None, err
    with _edit(d) as v:  # (checked inside: a playlist or tag deleted meanwhile is never saved into its rules)
        err = _live(d, rules, v)
        if err:
            return None, err
        if len(v["lists"]) >= MAX_LISTS:
            return None, f"You have {MAX_LISTS} playlists. Delete one first."
        p = {"id": secrets.token_hex(5), "name": unique(v, name or "New smartlist"), "items": [], "rules": rules,
             "made": int(time.time())}
        v["lists"].insert(0, p)
        return dict(p), None


def smart_set(d, id, rules):
    """A Smartlist's new rules: None when done, else why not."""
    rules, err = clean_rules(rules)
    if err:
        return err
    with _edit(d) as v:
        p = find(v, id)
        if not p or not p.get("rules"):
            return "That smartlist is gone."
        err = _live(d, rules, v, me=id)
        if err:
            return err
        p["rules"] = rules
    return None


def is_smart(d, id):
    p = find(load(d), id)
    return bool(p and p.get("rules"))


def preview(d, rules, songs, me=None):
    """How many songs these rules pick, before they are saved: (n, None) or (None, why not). me: the Smartlist
    being edited (its own genres count, as when it is saved)."""
    rules, err = clean_rules(rules)
    if not err:
        v = load(d)
        err = _live(d, rules, v, me=me)
    if err:
        return None, err
    ctx = _smart_ctx(d, v, songs)
    bad = why(rules, ctx)
    return (None, bad) if bad else (len(smart_rels(rules, ctx)), None)


def goes_by_genre(d, names):
    """The refusal when a Smartlist goes by one of these genres ("" when none does): taking a genre off your list or
    merging it into another would change what that Smartlist picks ("is not House" with no House: every song).
    Playlists that can't be read refuse it (no names: a rename, whose new name goes into their rules)."""
    v = load(d)
    if v.get("damaged"):
        return CANT_CHECK
    names = [x for x in names if x]  # (as a rule matches it, which is as your list goes by it)
    by_key = {gkey(x): x for x in names}
    hit = [(p["name"], by_key[gkey(x)]) for p in v["lists"]
           for r in (p.get("rules") or {}).get("rules") or [] if r.get("f") == "genre" for x in r.get("is") or []
           if gkey(x) in by_key]
    return refusal(list(dict.fromkeys(n for n, _ in hit)), hit[0][1]) if hit else ""


def genre_renamed(d, old, new):
    """A genre renamed (not merged): its new name in every Smartlist's rules, so each picks the songs it did. Saved
    before the genres are; returns what puts those rules back (each one not changed since), for a genres save that
    then fails: a rule never names a genre your songs don't have."""
    was, then = {}, {}
    with _edit(d) as v:
        for p in v["lists"]:
            for r in (p.get("rules") or {}).get("rules") or []:
                if r.get("f") == "genre" and any(gkey(x) == gkey(old) for x in r.get("is") or []):  # (as it matches)
                    was.setdefault(p["id"], json.loads(json.dumps(p["rules"])))
                    r["is"] = list(dict.fromkeys(new if gkey(x) == gkey(old) else x for x in r["is"]))
        then = {i: json.loads(json.dumps(find(v, i)["rules"])) for i in was}

    def undo():
        with _edit(d) as v:
            for p in v["lists"]:
                if p["id"] in was and p.get("rules") == then[p["id"]]:
                    p["rules"] = was[p["id"]]
    return undo


def uses_tags(d):
    """Does a Smartlist go by tags (then a tag change goes to the decks too)?"""
    return any(r.get("f") == "tag" for p in load(d)["lists"] for r in (p.get("rules") or {}).get("rules", []))


# ---- making one from a playlist link ----------------------------------------------------------------------------

def _songs_by_name(songs):
    """flat("artist - title") -> [rel]: from the song's own details and from its file's name."""
    import dj
    out = {}
    for s in songs:
        for k in {dj.flat(f"{s.get('artist', '')} - {s.get('title', '')}") if s.get("artist") else "",
                  dj.flat(os.path.splitext(os.path.basename(s["rel"]))[0])}:
            if len(k) >= 6:
                out.setdefault(k, set()).add(s["rel"])
    return out


def _by_link(d, src):
    """link -> rel for the songs got for a link (dj.got_rows)."""
    import dj
    base, out = os.path.realpath(src), {}
    for p in dj.got_rows(d, src):
        if len(p) >= 3 and p[2]:
            out.setdefault(p[0], os.path.relpath(os.path.realpath(p[2]), base))
    return out


def match(d, src, songs, tracks):
    """Each track of a Spotify or Apple Music playlist: its song here, or None. By the link it was got for, else by
    "artist - title" when exactly one song has it (never a guess by part of a name)."""
    import dj
    rels = {s["rel"] for s in songs}
    link, named = _by_link(d, src), _songs_by_name(songs)
    out = []
    for t in tracks:
        r = link.get(t.get("link") or "")
        if r not in rels:
            artists = [a.strip() for a in re.split(r",|&| x | feat\.? | ft\.? ", t.get("artist") or "") if a.strip()]
            hits = set()
            for a in [t.get("artist") or ""] + artists[:1]:
                hits |= named.get(dj.flat(f"{a} - {t.get('title') or ''}"), set())
            r = next(iter(hits)) if len(hits) == 1 else None
        out.append(r)
    return out


def from_link(url):
    """Which service a link is ("soundcloud", "spotify", "apple"), or None."""
    import playlists
    svc = playlists.service(url)
    if svc:
        return svc
    import scimport
    return "soundcloud" if scimport.clean_url(url) else None


def start(d, url):
    """A playlist to be made from a link, made now (its songs come in through bring()): (it, None) or (None, why)."""
    url = str(url or "").strip()
    svc = from_link(url)
    if not svc:
        return None, "Paste a SoundCloud, Spotify or Apple Music playlist link."
    if svc == "soundcloud":
        import scimport
        clean = scimport.clean_url(url)
        path = clean.split("soundcloud.com", 1)[-1].strip("/").split("/")
        if not clean.lower().startswith("https://on.") and not (len(path) >= 3 and path[1] in ("sets", "albums")
                                                                or len(path) == 2 and path[1] == "likes"):
            return None, "That link is one song, not a playlist."
        url = clean
    for p in load(d)["lists"]:
        if (p.get("from") or {}).get("url") == url and (p["from"].get("state") != "error"):
            return dict(p), None
    word = {"soundcloud": "SoundCloud", "spotify": "Spotify", "apple": "Apple Music"}[svc]
    p, err = create(d, f"{word} playlist", source={"url": url, "service": svc, "state": "reading", "error": ""})
    if p:
        with _edit(d) as v:
            q = find(v, p["id"])
            if q:
                q["auto"] = True  # (its title comes from the link, unless you rename it meanwhile)
    return p, err


def _set(d, id, **f):
    with _edit(d) as v:
        p = find(v, id)
        if p:
            p.setdefault("from", {}).update(f)
        return p


def _title(v, p, title):
    if p.get("auto") and clean_name(title):
        p["name"] = unique(v, title, skip=p["id"])
        p.pop("auto", None)


def bring(d, src, id, songs, read=None):
    """Reads the playlist link of playlist `id` and puts its songs in, in its order: those here as songs, the rest
    as songs on the way (onto the list to get). SoundCloud's are read by the sync (scimport.py), which fills them
    in here (fill()). Returns view()'s line for it."""
    p = next((x for x in load(d)["lists"] if x["id"] == id), None)
    f = (p or {}).get("from") or {}
    if not p or not f.get("url"):
        return None
    try:
        if f.get("service") == "soundcloud":
            import scimport
            synced = scimport.clean_url(scimport._read(d, "playlist.txt").strip()) or ""
            if synced.lower() == f["url"].lower():  # the playlist you sync: its songs as the sync last read it
                import dj
                rows = sorted(dj.listing(d), key=lambda r: int(r.get("index") or 0))
                with _edit(d) as v:
                    q = find(v, id)
                    if not q:
                        return None
                    _title(v, q, next((r["playlist"] for r in rows if r.get("playlist")), ""))
                    have = {key(i) for i in q["items"]}
                    for r in rows:
                        if r.get("url") and r["url"] not in have and len(q["items"]) < MAX_SONGS:
                            q["items"].append({"url": r["url"]})
                            have.add(r["url"])
                    q["from"].update(state="done", error="")
                fill(d, src, songs)
            else:
                item, err = scimport.add(d, f["url"], mine=True)
                if err:
                    raise ValueError(err)
                _set(d, id, sc=item["id"], state="reading")
                fill(d, src, songs)
        else:
            import playlists
            got = (read or playlists.read)(f["url"], d)
            tracks = got.get("tracks") or []
            if not tracks:
                raise ValueError("No songs on that playlist page. Is it public?")
            rels = match(d, src, songs, tracks)
            with _edit(d) as v:
                q = find(v, id)
                if not q:
                    return None
                _title(v, q, got.get("title"))
                have = {key(i) for i in q["items"]}
                for t, r in zip(tracks, rels):
                    item = {"rel": r} if r else {"link": t.get("link") or "", "artist": t.get("artist") or "",
                                                 "title": t.get("title") or "", "secs": t.get("secs") or 0}
                    if r:
                        item["link"] = t.get("link") or ""
                    if key(item) and key(item) not in have and len(q["items"]) < MAX_SONGS:
                        q["items"].append(item)
                        have.add(key(item))
                q["from"].update(state="done", error="", capped=bool(got.get("capped")))
            tobuy(d)
            fill(d, src, songs)
    except Exception as e:
        msg = str(e) if isinstance(e, ValueError) else "Couldn't read that playlist. Is it public?"
        _set(d, id, state="error", error=msg[:200])
    return next((x for x in view(d) if x["id"] == id), None)


def fill(d, src, songs=None):
    """Songs that were on the way and are here now go in at their place; a song whose file moved or was renamed
    (an AIFF made of it, a move on the Mac) follows. SoundCloud playlists take their tracks, in order, from the
    sync's reading of them (scimport.py). Returns how many items changed."""
    import dj
    rels = set(dj.tracks(d, src)) if songs is None else {s["rel"] for s in songs}
    rels = {nfc(r) for r in rels}
    try:
        moves = dj.moves(d, src)
    except Exception:
        moves = {}
    link = None
    try:
        import scimport
        imports = {i["id"]: i for i in scimport.load(d)["imports"]}
    except Exception:
        imports = {}
    by_url = {t["url"]: t["rel"] for i in imports.values() for t in i.get("tracks") or [] if t.get("url") and t.get("rel")}
    by_url.update({s["url"]: s["rel"] for s in songs or [] if s.get("url")})  # (a copy of one brought in: its songs' places)
    for u, r in list(by_url.items()):
        by_url.setdefault(bare(u), r)  # (a copy made on the phone knows a private track by this)
    changed = 0
    with _edit(d, mine=False) as v:
        for p in v["lists"]:
            f = p.get("from") or {}
            sc = imports.get(f.get("sc") or "")
            if sc is not None:
                _title(v, p, sc.get("title"))
                page = {t["id"]: t["url"] for t in sc.get("tracks") or [] if t.get("id") and t.get("url")}
                for i in p["items"]:  # (one listed by its id alone before, whose page link is known now: that song)
                    n = API_TRACK.match(i.get("url") or "")
                    if n and page.get(n[1], i["url"]) != i["url"]:
                        i["url"] = page[n[1]]
                        changed += 1
                have = {i.get("url") for i in p["items"] if i.get("url")}
                for u in p.get("out") or []:  # (taken out by hand: they stay out)
                    n = API_TRACK.match(u)
                    have.add(page.get(n[1], u) if n else u)
                for t in sc.get("tracks") or []:
                    if t.get("url") and t["url"] not in have and len(p["items"]) < MAX_SONGS:
                        p["items"].append({"url": t["url"]})
                        have.add(t["url"])
                        changed += 1
                if sc.get("tracks") and f.get("state") != "done":
                    f["state"] = "done"
                    changed += 1
                if sc.get("error") and not sc.get("tracks"):
                    f.update(state="error", error=str(sc["error"])[:200])
                at = {t["url"]: t.get("rel") for t in sc.get("tracks") or [] if t.get("url")}
            else:
                at = {}
            seen = set()
            for i in p["items"]:
                r = i.get("rel")
                if r and nfc(r) not in rels:  # (moved or renamed since: along The Crate's records)
                    hops, r = 0, nfc(r)
                    while r not in rels and r in moves and hops < 20:
                        r, hops = nfc(moves[r]), hops + 1
                    if r in rels and r != i["rel"]:
                        i["rel"] = r
                        changed += 1
                if not i.get("rel"):
                    if link is None:
                        link = _by_link(d, src)
                    got = link.get(i.get("link") or i.get("url") or "") or at.get(i.get("url") or "") \
                        or by_url.get(i.get("url") or "")
                    if got and nfc(got) in rels:
                        i["rel"] = nfc(got)
                        changed += 1
            out, urls = [], set()
            for i in p["items"]:  # (two items that turned out to be one song: once, here or still on the way)
                if i["rel"] in seen if i.get("rel") else i.get("url") in urls:
                    changed += 1
                    continue
                seen.add(i.get("rel"))
                if i.get("url") and (not i.get("rel") or nfc(i["rel"]) in rels):  # (not one whose file is gone)
                    urls.add(i["url"])
                out.append(i)
            p["items"] = out
    return changed


def tobuy(d):
    """Songs on the way from a Spotify or Apple Music link onto the list to get (to-buy.tsv), each once: the
    sync's own reading of your synced playlist writes that list anew, so they are added again after it. Songs you
    never want (ignore.py) are left off. How many were added."""
    import ignore
    import playlists
    clean = lambda s: re.sub(r"[\t\n]+", " ", str(s or "")).strip()
    name = lambda i: clean(f"{i.get('artist', '')} - " + re.sub(r"^(.+?)\s+-\s+(.+)$", r"\1 (\2)", i.get("title") or ""))
    try:
        have = playlists.got(d)
    except Exception:
        have = set()
    skip = ignore.Ignored(d)
    rows = []
    for p in load(d)["lists"]:
        for i in p["items"]:
            if not i.get("rel") and i.get("link") and i.get("title") and i["link"] not in have \
                    and not skip.has(i["link"], name(i)):
                rows.append("\t".join([name(i), i["link"], "", str(i.get("secs") or ""), clean(i.get("artist")),
                                       clean(i.get("title"))]))
    if not rows:
        return 0
    path = os.path.join(d, "to-buy.tsv")
    with open(os.path.join(d, ".to-buy.lock"), "a") as lk:  # (the lock tobuy.py and the Downloads pickup take)
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                now = f.read()
        except OSError:
            now = ""
        there = {l.split("\t")[1] for l in now.splitlines() if l.count("\t") >= 1}
        names = {l.split("\t")[0].lower() for l in now.splitlines() if l.strip()}
        new = [r for r in rows if r.split("\t")[1] not in there and r.split("\t")[0].lower() not in names]
        new = list({r.split("\t")[1]: r for r in new}.values())
        if new:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(now + ("" if not now or now.endswith("\n") else "\n") + "".join(r + "\n" for r in new))
            os.replace(path + ".tmp", path)
    return len(new)


if __name__ == "__main__":
    if sys.argv[1:2] == ["tobuy"] and len(sys.argv) == 3:
        print(f"my playlists: {tobuy(sys.argv[2])} songs on the way added to the list to get")
    else:
        sys.exit("usage: myplaylists.py tobuy DIR")
