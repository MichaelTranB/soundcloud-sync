#!/usr/bin/env python3
"""A SoundCloud playlist brought onto the USB as a playlist of its own, named as it is on SoundCloud.

Paste a link (or pick one of your own playlists) on the Mac page or the phone. At each sync the playlist's track
list is read, the same way the synced playlist's is, and each track is matched to a song already here:

  1. the link it was got for (soulseek.tsv, free.tsv, library.tsv, a twin): the app's own record of that track;
  2. the song the decks already know as that link (dj.library), when the sync passes its songs in;
  3. its own SoundCloud original: its id in archive.txt and a file named exactly "uploader - title";
  4. another copy already in the music folder, by freedl.have, the strict check the to-get list uses (title words,
     artists, version, length within 3 s). One that is close but not certain is asked ("Same song?") and waits for
     that answer: never merged by a guess, never downloaded meanwhile.

Only the tracks with none of these are got, the usual way (a free download, then Soulseek, with the same quality
rules), so a song already here is never got twice and a song in many playlists stays one file. The playlist reaches
rekordbox, Engine and Serato on the USB with the next export, in SoundCloud's order. Each sync reads it again: a new
song is added, one taken off SoundCloud only leaves the playlist. No file is ever deleted, moved or renamed.

  python3 scimport.py urls DIR       the playlists to read: one "id<TAB>link" per line
  python3 scimport.py read DIR       their track lists (.import-ID.json) in; .import-ask (tracks to ask SoundCloud
                                     about) and .import-listing (yt-dlp's JSON lines, for tobuy.py) out
  python3 scimport.py tobuy DIR      the tracks to get (.import-buy.tsv, from tobuy.py) onto to-buy.tsv

Record in DIR: sc-imports.json. Standard library only.
"""
import contextlib, fcntl, hashlib, json, os, re, sys, threading, time

FILE = "sc-imports.json"
MAX = 50  # playlists kept at once
ASK_MAX = 300  # tracks asked about per sync
ASK_AGAIN = 86400  # a track SoundCloud wouldn't show is asked again after a day
LINK = re.compile(r"^https://(on\.|m\.|www\.)?soundcloud\.com/[^\s]+$", re.I)
SECRET = re.compile(r"(?<!/)(//[^/]+/[^/]+/(?:sets/)?[^/?#]+)/s-[^/?#]+/?|[?&]secret_token=[^&#]*")  # what opens a private one
BARE = re.compile(r"^https://api[a-z0-9-]*\.soundcloud\.com/", re.I)  # a track by its id, not its page link
_mine = threading.Lock()


def _read(d, name):
    try:
        with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def load(d):
    try:
        with open(os.path.join(d, FILE), encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        v = {}
    if not isinstance(v, dict):
        v = {}
    v["imports"] = [i for i in v.get("imports") or [] if isinstance(i, dict) and i.get("id") and i.get("url")]
    v["meta"] = v.get("meta") if isinstance(v.get("meta"), dict) else {}
    v["mine"] = [x for x in v.get("mine") or [] if isinstance(x, str)]
    v["asked"] = v.get("asked") if isinstance(v.get("asked"), dict) else {}
    return v


def _save(d, v):
    tmp = os.path.join(d, FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False, indent=0)
    os.replace(tmp, os.path.join(d, FILE))


@contextlib.contextmanager
def _edit(d):
    """One change at a time (the page, the phone's cloud pickup and the sync): yields the record, saved after."""
    with _mine, open(os.path.join(d, ".sc-imports.lock"), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        v = load(d)
        before = json.dumps(v, sort_keys=True)
        yield v
        if json.dumps(v, sort_keys=True) != before:
            _save(d, v)


def clean_url(url):
    """The link as one form ("https://soundcloud.com/who/sets/name"), or None when it isn't a SoundCloud link."""
    url = str(url or "").strip()
    if not LINK.match(url):
        return None
    url = re.sub(r"[?#].*$", "", url).rstrip("/")
    if re.match(r"^https://on\.", url, re.I):
        return url  # (a short share link: yt-dlp follows it)
    return re.sub(r"^https://(m\.|www\.)?soundcloud\.com", "https://soundcloud.com", url, flags=re.I)


def clean_title(t):
    """SoundCloud's own title, kept as it is (emoji, "/" and all: each deck's export makes its own safe name)."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(t or ""))).strip()[:120]


def _id(url):
    return hashlib.sha1(url.lower().encode()).hexdigest()[:10]


def add(d, url, now=None, mine=False):
    """Keeps a playlist to bring in. Returns (the import, None) or (None, why not). `mine`: read only for a playlist
    of your own made from it (myplaylists.py), never a deck playlist of its own."""
    u = clean_url(url)
    if not u:
        return None, "Paste a SoundCloud playlist link."
    path = u.split("soundcloud.com", 1)[-1].strip("/").split("/")
    if not u.lower().startswith("https://on.") and not (len(path) >= 3 and path[1] in ("sets", "albums")
                                                        or len(path) == 2 and path[1] == "likes"):
        return None, "That link is one song, not a playlist."
    synced = clean_url(_read(d, "playlist.txt").strip())
    if synced and synced.lower() == u.lower():
        return None, "That's the playlist you already sync."
    with _edit(d) as v:
        for i in v["imports"]:
            if i["url"].lower() == u.lower():
                if not mine:  # (one read only for a playlist of yours, now asked for on the USB too: a deck one)
                    i.pop("mine", None)
                return i, None
        if len(v["imports"]) >= MAX:
            return None, f"You have {MAX} playlists added. Remove one first."
        item = {"id": _id(u), "url": u, "title": "", "added": int(now or time.time()), "checked": 0, "error": "",
                "tracks": []}
        if mine:
            item["mine"] = True
        v["imports"].append(item)
        return item, None


def remove(d, id):
    """Stops bringing a playlist in. Its songs stay on the Mac and the USB; only the playlist goes."""
    with _edit(d) as v:
        n = len(v["imports"])
        v["imports"] = [i for i in v["imports"] if i["id"] != id]
        return len(v["imports"]) < n


def urls(d):
    return [(i["id"], i["url"]) for i in load(d)["imports"]]


def _json_lines(text):
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            yield r


def _meta_of(r):
    """What tobuy.py needs of a track (yt-dlp's names), from one of yt-dlp's JSON lines."""
    url = r.get("webpage_url") or r.get("original_url") or ""
    return url, {"id": str(r.get("id") or ""), "webpage_url": url, "title": str(r.get("title") or ""),
                 "uploader": str(r.get("uploader") or ""), "duration": r.get("duration") or 0,
                 "description": str(r.get("description") or "")[:3000]}


def got_links(d):
    """The links and SoundCloud ids got already, as tobuy.py counts them: its original (archive), a free download,
    a library copy whose file is there, a Soulseek copy."""
    have = {l.split()[-1] for l in (_read(d, ".archive-have") or _read(d, "archive.txt")).splitlines() if l.strip()}
    for log in ("free.tsv", "library.tsv", "soulseek.tsv"):
        for l in _read(d, log).splitlines():
            g = l.split("\t")
            if len(g) == 3 and (log != "library.tsv" or os.path.isfile(g[2])):
                have.add(g[0])
    return have


def read(d, now=None):
    """Each playlist's track list in (the JSON yt-dlp dumped for it), and what to ask and to get out."""
    now = int(now or time.time())
    listing = {}
    for r in _json_lines(_read(d, ".listing")):
        url, m = _meta_of(r)
        if url:
            listing[url] = m
    more = {}
    for r in _json_lines(_read(d, ".import-more")):
        url, m = _meta_of(r)
        if url and m["title"]:
            more[url] = m
    have = got_links(d)
    with _edit(d) as v:
        v["meta"].update(more)
        known = {**v["meta"], **listing}
        try:
            import scnames
            named = scnames.load(d)
        except Exception:
            named = {}
        by_id = {str(m["id"]): u for u, m in known.items() if m.get("id")}
        # (SoundCloud lists some tracks by their id alone, without the page link. The page link of one got already is
        # on neither list above, only with the names kept of every track seen: scnames.py. Those are never forgotten,
        # so only for such a track, and only for a song got: an artist's old link is never asked about or got)
        kept = {}
        for u, m in named.items():
            if isinstance(m, dict) and m.get("id") and (u in have or str(m["id"]) in have):
                if u in have or str(m["id"]) not in kept:
                    kept[str(m["id"])] = u
        synced = (clean_url(_read(d, "playlist.txt").strip()) or "").lower()
        gone = set()
        for i in v["imports"]:
            name = os.path.join(d, f".import-{i['id']}.json")
            if not os.path.exists(name):
                continue  # (not read at this sync)
            raw = _read(d, f".import-{i['id']}.json")
            try:
                got = json.loads(raw) if raw.strip() else None  # (empty: yt-dlp couldn't read it at all)
            except ValueError:
                got = None
            if not isinstance(got, dict):
                i["error"] = "SoundCloud didn't show this playlist. It's tried again at the next sync."
                continue  # (its last track list stays: a failed read never empties it)
            if got.get("_type") not in ("playlist", "multi_video") and "entries" not in got:
                i["error"] = "That link is one song, not a playlist."
                continue
            real = clean_url(got.get("webpage_url") or "")
            if real and not real.lower().startswith("https://on.") and real.lower() != i["url"].lower():
                if real.lower() == synced:  # (a short link to the playlist that already syncs)
                    i["error"], i["checked"], i["tracks"] = "That's the playlist you already sync.", 0, []
                    continue
                if any(o["url"].lower() == real.lower() for o in v["imports"] if o is not i):
                    gone.add(i["id"])  # (a short link to a playlist already added: kept once)
                    continue
                i["url"] = real  # (a short share link: kept as the playlist's own link)
            was = {t["url"]: t for t in i.get("tracks") or []}
            tracks, seen = [], set()
            for e in got.get("entries") or []:
                if not isinstance(e, dict):
                    continue
                url = e.get("url") or e.get("webpage_url") or ""
                if not re.match(r"^https://([a-z0-9-]+\.)?soundcloud\.com/\S", url, re.I):
                    continue
                tid = str(e.get("id") or "")
                url = by_id.get(tid) or (kept.get(tid) if BARE.match(url) else "") or url  # (the track's own page link)
                if url in seen:
                    continue
                seen.add(url)
                t = {"url": url, "id": str(e.get("id") or ""), "rel": (was.get(url) or {}).get("rel", "")}
                tracks.append(t)
            i["title"] = clean_title(got.get("title")) or i.get("title") or clean_title(i["url"].rsplit("/", 1)[-1])
            i["tracks"], i["checked"], i["error"] = tracks, now, ""
        v["imports"] = [i for i in v["imports"] if i["id"] not in gone]
        ask, out = [], {}
        for i in v["imports"]:
            for t in i.get("tracks") or []:
                if (t["url"] in have or t["id"] in have) and not BARE.match(t["url"]):
                    continue  # (one still without its page link is asked about even when it's here: no match without)
                m = known.get(t["url"])
                if m and m.get("title"):
                    out.setdefault(t["url"], m)
                elif now - int(v["asked"].get(t["url"], 0)) >= ASK_AGAIN and len(ask) < ASK_MAX:
                    ask.append(t["url"])
        for u in ask:
            v["asked"][u] = now
        live = {t["url"] for i in v["imports"] for t in i.get("tracks") or []}
        v["meta"] = {k: m for k, m in v["meta"].items() if k in live}  # (only what a kept playlist still has)
        v["asked"] = {k: a for k, a in v["asked"].items() if k in live and k not in known}
    _write(d, ".import-ask", "".join(u + "\n" for u in ask))
    _write(d, ".import-listing", "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in out.values()))
    return ask, list(out.values())


def _write(d, name, text):
    tmp = os.path.join(d, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, os.path.join(d, name))


def tobuy(d):
    """The playlists' tracks still to get (tobuy.py's rows, the got ones already left off) onto the to-get list,
    each once: a track the synced playlist already lists there isn't added again. The rows are noted as this
    feature's ("mine"), so an unsure one can wait for its answer (held)."""
    rows = [l for l in _read(d, ".import-buy.tsv").splitlines() if l.count("\t") >= 3]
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
    with _edit(d) as v:
        v["mine"] = sorted({r.split("\t")[1] for r in rows})
    return len(new)


def asking(d):
    """The "Same song?" questions open now (freedl.have's library-ask.json): {link: question}."""
    try:
        with open(os.path.join(d, "library-ask.json"), encoding="utf-8") as f:
            a = json.load(f).get("ask") or {}
        return a if isinstance(a, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def held(d):
    """The tracks of these playlists waiting for "Same song?": not downloaded meanwhile, so a copy already here is
    never got a second time. Answered No, it is got as usual at the next sync."""
    mine = set(load(d)["mine"])
    return {k for k in asking(d) if k in mine} if mine else set()


def settle(d, src, songs=None):
    """Which file each playlist track is, kept on the record: the link it was got for, the song the decks know as
    that link, its own original by its exact name, or the file it was last time while that is still a song. Never
    a guess by part of a name. Returns the record's imports."""
    find = matcher(d, src, songs)
    with _edit(d) as v:
        meta = v["meta"]
        for i in v["imports"]:
            for t in i.get("tracks") or []:
                t["rel"] = find(t["url"], t.get("id") or "", meta.get(t["url"]), t.get("rel") or "")
        return v["imports"]


def matcher(d, src, songs=None):
    """The strict ways a SoundCloud track is known to be one of your songs (settle's, and the deck cues' brought in
    from a streamed song: streamcues.py): find(url, id, meta, kept) gives the song's path in the music folder, or ""
    when it isn't surely one. By the link it was got for, the song the decks know as that link, the file it was last
    time (kept) while that is still a song, or its own original by its exact "uploader - title" name; never a guess
    by part of a name."""
    import dj
    rels = set(dj.tracks(d, src))
    base = os.path.realpath(src)
    by_link = {}
    for p in dj.got_rows(d, src):
        if len(p) >= 3 and p[2]:
            rel = os.path.relpath(os.path.realpath(p[2]), base)
            if rel in rels:
                by_link.setdefault(p[0], rel)
    by_url = {s["url"]: s["rel"] for s in songs or [] if s.get("url") and s.get("rel") in rels}
    archive = {l.split()[-1] for l in (_read(d, ".archive-have") or _read(d, "archive.txt")).splitlines() if l.strip()}
    named = {}
    for rel in rels:
        named.setdefault(dj.flat(os.path.splitext(os.path.basename(rel))[0]), []).append(rel)
    try:
        import scnames
        names = scnames.load(d)
    except Exception:
        names = {}

    def find(url, id="", meta=None, kept=""):
        rel = by_link.get(url) or by_url.get(url)
        if not rel and kept and kept in rels:
            rel = kept
        if not rel and id and str(id) in archive:
            m = meta or names.get(url) or {}
            if m.get("title") and m.get("uploader"):
                hit = named.get(dj.flat(m["uploader"] + " - " + m["title"])) or []
                rel = hit[0] if len(hit) == 1 else ""
        return rel or ""
    return find


def lists(d):
    """The playlists for the decks: {SoundCloud's title: {"rels": [...]}}, in SoundCloud's order, each song once.
    Two playlists with one title get " (2)"."""
    out = {}
    for i in load(d)["imports"]:
        rels = list(dict.fromkeys(t["rel"] for t in i.get("tracks") or [] if t.get("rel")))
        if not i.get("title") or not rels or i.get("mine"):  # (one read for a playlist of yours: that one is its list)
            continue
        name, n = i["title"], 2
        while name.lower() in {k.lower() for k in out}:
            name, n = f"{i['title']} ({n})", n + 1
        out[name] = {"from": "soundcloud", "id": i["id"], "url": i["url"], "rels": rels}
    return out


def _said(url, meta, names):
    """A track not here yet, for the phone: {t, a, url}, by what SoundCloud said of it, else by its page link."""
    m = meta.get(url) or names.get(url) or {}
    t, a = str(m.get("title") or ""), str(m.get("uploader") or "")
    if not t and not BARE.match(url):
        part = url.split("soundcloud.com", 1)[-1].strip("/").split("/")
        if len(part) >= 2:
            t, a = part[1].replace("-", " "), a or part[0].replace("-", " ")
    return {"t": t[:300], "a": a[:200], "url": SECRET.sub(r"\1", url)[:500]}


def phone(d, songs=None):
    """The SoundCloud playlists as they are there, for the phone: [{id, name, url, items}], each under the name the
    decks have it by, its items in SoundCloud's order: a song's path, or {t, a, url} while it's still on its way. One
    you said never to get isn't on it. songs (the library): the playlist you sync too, while songs of it are on their
    way (it has no list of its own but the decks'), with every song the decks have in it (keeplists.restore) even when
    this run's listing is cut short. No link that opens a private playlist or track leaves this Mac: url is ""."""
    import dj, ignore
    v = load(d)
    never = {r.get("key") for r in ignore.load(d) if r.get("key")}
    try:
        import scnames
        names = scnames.load(d)
    except Exception:
        names = {}
    deck = {l["url"]: n for n, l in dj.came_lists(d).items() if l.get("from") == "soundcloud" and l.get("url")}
    out = []

    def one(id, name, tracks):  # (each track once; two that are one file here keep a place each)
        items = [r or _said(u, v["meta"], names) for u, r in dict(tracks).items() if r or ignore.key(u) not in never]
        out.append({"id": id, "name": name[:300], "url": "", "items": items[:5000]})

    if songs:
        here, rows = {s["key"]: s["rel"] for s in songs if s.get("key")}, {}
        listed = dj.listing(d)
        said = {(r["playlist"], r["url"]) for r in listed}
        listed = listed + [{"url": s["key"], "playlist": s["playlist"], "index": s.get("index"), "title": ""} for s in songs
                           if s.get("key") and s.get("playlist") and (s["playlist"], s["key"]) not in said]
        for r in sorted(listed, key=lambda r: int(r.get("index") or 0)):
            if r["url"] and r["playlist"]:
                rows.setdefault(r["playlist"], []).append((r["url"], here.get(r["url"], "")))
                if r["title"]:
                    names.setdefault(r["url"], {"title": r["title"], "uploader": r["uploader"]})
        for name, tracks in rows.items():
            if any(not r and ignore.key(u) not in never for u, r in tracks):
                one("sync-" + _id(name), name, tracks)
    for i in v["imports"]:
        if i.get("title") and i.get("tracks") and not i.get("mine"):  # (one read for a playlist of yours: that one is it)
            one(i["id"], deck.get(i["url"]) or i["title"], [(t["url"], t.get("rel") or "") for t in i["tracks"] if t.get("url")])
    return out


def status(d):
    """How each playlist is coming along, for the Mac page and the phone: [{id, url, title, n (here), N (in it),
    coming (to get), unsure (waiting for "Same song?"), missing (not found yet), state, error}]."""
    v = load(d)
    try:
        with open(os.path.join(d, "to-buy.tsv"), encoding="utf-8") as f:
            buy = {l.split("\t")[1] for l in f if l.count("\t") >= 1}
    except OSError:
        buy = set()
    ask = asking(d)
    out = []
    for i in v["imports"]:
        if i.get("mine"):  # (shown with your own playlist: myplaylists.view)
            continue
        tr = i.get("tracks") or []
        n = sum(1 for t in tr if t.get("rel"))
        unsure = sum(1 for t in tr if not t.get("rel") and t["url"] in ask)
        coming = sum(1 for t in tr if not t.get("rel") and t["url"] not in ask and t["url"] in buy)
        state = ("error" if i.get("error") and not i.get("checked") else "reading" if not i.get("checked")
                 else "done" if n == len(tr) else "working")
        out.append({"id": i["id"], "url": i["url"], "title": i.get("title") or "", "n": n, "N": len(tr),
                    "coming": coming, "unsure": unsure, "missing": len(tr) - n - coming - unsure, "state": state,
                    "error": i.get("error") or ""})
    return out


if __name__ == "__main__":
    cmd, d = (sys.argv[1:3] + ["", ""])[:2]
    if cmd == "urls":
        sys.stdout.write("".join(f"{i}\t{u}\n" for i, u in urls(d)))
    elif cmd == "read":
        a, rows = read(d)
        print(f"SoundCloud playlists to bring in: {len(rows)} track(s) to get, {len(a)} to ask about", file=sys.stderr)
    elif cmd == "tobuy":
        print(f"SoundCloud playlists to bring in: {tobuy(d)} track(s) added to the list to get", file=sys.stderr)
    else:
        sys.exit(__doc__)
