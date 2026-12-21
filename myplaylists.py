#!/usr/bin/env python3
"""The playlists you make in The Crate ("My playlists", my-playlists.json): made, renamed, deleted and put in order
on the page or the phone, songs added, taken out and moved. Each can start from a SoundCloud, Spotify or Apple Music
playlist link: its songs already here go in, in the playlist's order; the rest go the usual way (the list to get:
Soulseek, a free download, the shop links) and join it, at their place, when they land.

The decks get them in a folder of their own, "My playlists" (ledger.mine): never mixed with The Crate's own
playlists. A name you typed is never lost: one already taken gets " (2)".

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
MAX_SONGS = 5000
NAME_MAX = 80
MINE_PREFIX = "My playlists / "  # (how the decks' playlist list names one of yours: never the same as one of The Crate's)
_mine = threading.Lock()


def nfc(s):
    return unicodedata.normalize("NFC", str(s or ""))


def clean_name(name):
    """The name as typed: control characters and runs of spaces out, cut to NAME_MAX."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", nfc(name))).strip()[:NAME_MAX]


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
    v.pop("damaged", None)
    return v


def damaged(v):
    return (f"Your playlists file can't be read, so nothing was changed. A copy was kept as {v['damaged']}."
            if v.get("damaged") else "")


def problem(d):
    """What the pages say when the playlists file can't be read ("" when it reads)."""
    return damaged(load(d))


def _save(d, v):
    tmp = os.path.join(d, FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False, indent=0)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(d, FILE))


@contextlib.contextmanager
def _edit(d):
    """One change at a time (the page, the phone, an import and the decks' run): yields the record, saved after."""
    os.makedirs(d, exist_ok=True)
    with _mine, open(os.path.join(d, LOCK), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        if v.get("damaged"):  # (never written over: the copy kept of it, and the change refused)
            raise Damaged(damaged(v))
        before = json.dumps(v, sort_keys=True)
        yield v
        if json.dumps(v, sort_keys=True) != before:
            _save(d, v)


def key(item):
    """What one item is known by: its song, else the link it is on the way from."""
    return item.get("rel") or item.get("link") or item.get("url") or ""


def unique(v, name, skip=None):
    """`name`, or `name (2)`, `name (3)`... when another playlist has it (case and accents aside)."""
    base = clean_name(name) or "New playlist"
    taken = {nfc(p["name"]).casefold() for p in v["lists"] if p["id"] != skip}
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


def delete(d, id):
    """The playlist goes (its songs stay on the Mac and the USB); a SoundCloud link it came from stops being read."""
    with _edit(d) as v:
        p = find(v, id)
        if not p:
            return False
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
        if not p:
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
        if not p:
            return None
        n = len(p["items"])
        p["items"] = [i for i in p["items"] if key(i) not in keys]
        return n - len(p["items"])


def move(d, id, keys):
    """A playlist's songs in this order (any left out keep their order, after)."""
    keys = [nfc(k) for k in keys]
    with _edit(d) as v:
        p = find(v, id)
        if not p:
            return None
        at = {key(i): i for i in p["items"]}
        first = [at[k] for k in dict.fromkeys(keys) if k in at]
        p["items"] = first + [i for i in p["items"] if i not in first]
        return True


def deck(d):
    """For the decks: [(id, name, [rels])] in your order, the songs here only, each once."""
    v = load(d)
    if v.get("damaged"):  # (never taken as no playlists: that would empty every deck's folder of them)
        raise Damaged(damaged(v))
    return [(p["id"], p["name"], list(dict.fromkeys(i["rel"] for i in p["items"] if i.get("rel"))))
            for p in v["lists"]]


def coming(d):
    """The links on the way (not here yet), for the Mac page's count."""
    return {key(i) for p in load(d)["lists"] for i in p["items"] if not i.get("rel")}


def view(d):
    """The playlists for the Mac page and the phone: [{id, name, n (here), N (in it), coming, state, error, from,
    items: [{key, rel} or {key, artist, title} on the way]}]."""
    out = []
    for p in load(d)["lists"]:
        items = [{"key": key(i), "rel": i["rel"]} if i.get("rel") else
                 {"key": key(i), "artist": i.get("artist", ""), "title": i.get("title", "")} for i in p["items"]]
        f = p.get("from") or {}
        n = sum(1 for i in items if i.get("rel"))
        out.append({"id": p["id"], "name": p["name"], "n": n, "N": len(items), "coming": len(items) - n,
                    "state": f.get("state", ""), "error": f.get("error", ""), "from": f.get("service", ""),
                    "url": f.get("url", ""), "items": items})
    return out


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
    by_url = {s["url"]: s["rel"] for s in songs or [] if s.get("url")}
    changed = 0
    with _edit(d) as v:
        for p in v["lists"]:
            f = p.get("from") or {}
            sc = imports.get(f.get("sc") or "")
            if sc is not None:
                _title(v, p, sc.get("title"))
                have = {i.get("url") for i in p["items"] if i.get("url")}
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
            out = []
            for i in p["items"]:  # (two items that turned out to be one song: once)
                if i.get("rel") and i["rel"] in seen:
                    changed += 1
                    continue
                seen.add(i.get("rel"))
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
