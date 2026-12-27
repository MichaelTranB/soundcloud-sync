"""Keeps the decks' SoundCloud playlist lists from losing songs they still have (dj.py).

A song is in a SoundCloud playlist list on the decks because its file is paired with a row of the sync's listing
(.listing, dj.pair). If a run ever sees a listing that is missing rows (a sync cut short, a half-written file: on
Dec 15 a playlist went from 222 songs to 140 for one run), the songs whose row is missing would leave the list, and every
deck library would be rewritten without them. Two guards stop that:

- restore(): a song whose file is still in the library, and whose link is still in the playlist (.playlist, the
  sync's own list of the playlist's tracks), keeps the last row it was paired with. So it stays in its playlist,
  with its genre and tags, whatever the listing says this run.
- hold(): any SoundCloud list that would still lose more than a tenth of its songs in one run (songs whose file is
  still here, that are now in no SoundCloud list, and whose link hasn't verifiably left the playlist) keeps its last
  membership instead, with one "LIST PROBLEM" line in dj.log. Songs that really left (file gone, link gone from
  .playlist, taken off the USB) still leave.

What each song was paired with, and the lists it was in, is kept per song in dj-sc-rows.json ({rel: {"row": {...},
"in": [list names]}}, plus ".held": the lists held now), and follows a song's file when it moves (dj.follow).
"""
import json
import os

import extras

FILE = "dj-sc-rows.json"
HELD = ".held"  # (never a song: a song's key is its file's place in the music folder, with an audio extension)
SHRINK = 0.10  # a list losing more than this share of its songs in one run is held
ROW = ("url", "id", "title", "uploader", "genre", "tags", "playlist", "index")


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save(dir, data):
    p = os.path.join(dir, FILE)
    with open(p + ".tmp", "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(p + ".tmp", p)


def links(dir):
    """The playlist's tracks as the sync last listed them (.playlist: "id url" lines): (ids, urls), or None when it
    can't be read or is empty (then no link can be said to have left)."""
    ids, urls = set(), set()
    try:
        with open(os.path.join(dir, ".playlist"), errors="replace") as f:
            for line in f:
                p = line.split()
                if p:
                    ids.add(p[0])
                    urls.update(p[1:2])
    except OSError:
        return None
    return (ids, urls) if ids else None


def listed(row, known):
    """True: the row's track is in the playlist now; False: it surely isn't; None: can't tell (.playlist unread)."""
    if known is None:
        return None
    ids, urls = known
    return str(row.get("id") or "") in ids or row.get("url", "") in urls


def songs(data):
    return {k: v for k, v in data.items() if k != HELD and isinstance(v, dict)}


def restore(dir, rels, pairs, was=None):
    """Rule 1: each of `rels` (files that can be playlist tracks) not paired this run gets back the row it had last
    time, when its link is still in the playlist and no other file has that row now. Changes `pairs` in place;
    returns the files given their last row back."""
    mem = songs(load(dir))
    known = links(dir)
    if not mem or known is None:
        return []
    used = {r.get("url") for r in pairs.values()}
    back = []
    for rel in rels:
        if rel in pairs:
            continue
        m = mem.get(rel) or mem.get((was or {}).get(rel, "")) or {}
        row = m.get("row") if isinstance(m.get("row"), dict) else None
        if not row or not row.get("playlist") or not row.get("url") or row["url"] in used or not listed(row, known):
            continue
        pairs[rel] = {"url": row["url"], "title": row.get("title", ""), "uploader": row.get("uploader", ""),
                      "genre": row.get("genre", ""), "tags": row.get("tags") or [], "playlist": row["playlist"],
                      "index": row.get("index") or 0, "id": str(row.get("id") or "")}
        used.add(row["url"])
        back.append(rel)
    return back


def hold(dir, src, songs_now, lists, pools, soundcloud, rows=(), say=print, save_it=True):
    """Rule 2, then what was written is remembered. `songs_now`: every library song (dj.library); `lists`: the
    Mac's lists [(name, [song])], as dj.playlists makes them; `pools`: other sets of lists to hold the same way,
    each (lists, the songs that set may hold) (the USB's lists, without the songs taken off it); `soundcloud`: the
    name of the list that holds every SoundCloud playlist in one; `rows`: this run's listing (dj.listing). Returns
    (lists, [the other lists]), the held ones keeping their last membership. save_it=False: only looks (a page, a
    one-off write): nothing is remembered and nothing said."""
    data = load(dir)
    mem, was_held = songs(data), data.get(HELD) if isinstance(data.get(HELD), dict) else {}
    known = links(dir)
    by = {s["rel"]: s for s in songs_now}
    back = {s.get("was"): s["rel"] for s in songs_now if s.get("was")}  # (a file that moved: its old place)
    now = lambda rel: rel if rel in by else back.get(rel)
    names = {s["playlist"] for s in songs_now if s.get("playlist")} | {soundcloud}
    last = {}  # list name -> [songs in it last time, by their place now]
    for rel, m in mem.items():
        r = now(rel)
        for n in m.get("in") or []:
            last.setdefault(n, []).append(rel if r is None else r)
    held = {}
    current = dict(lists)
    urls = {s.get("url") for s in songs_now if s.get("playlist")}
    for name, before in last.items():
        if name not in names and name in current:  # a genre list now (no SoundCloud playlist has that name any more)
            continue
        gone = []
        for rel in before:
            s = by.get(rel)
            if s is None or s.get("playlist"):  # file gone, still in, or in another of his playlists (one that is
                # only in by his own hand, extras.py, is lost to SoundCloud's list all the same)
                continue
            row = (mem.get(rel) or mem.get(s.get("was") or "") or {}).get("row") or {}
            if listed(row, known) is False or (row.get("url") and row["url"] in urls):  # it left the playlist, or
                continue  # another file is that track now
            gone.append(rel)
        if before and len(gone) > SHRINK * len(before):
            held[name] = (before, len(gone))
    order = lambda rel: ((mem.get(rel) or {}).get("row") or {}).get("index") or 0

    def keep(ls, pool):
        pool = {s["rel"]: s for s in pool}
        out, seen = [], set()
        for name, items in ls:
            if name in held:
                before = [r for r in held[name][0] if r in pool]
                items = sorted((pool[r] for r in before), key=lambda s: order(s["rel"])) + \
                    [s for s in items if s["rel"] not in set(before)]
            out.append((name, items))
            seen.add(name)
        for name in held:  # a held list that isn't made at all this run (its songs lost their rows)
            items = sorted((pool[r] for r in held[name][0] if r in pool), key=lambda s: order(s["rel"]))
            if name not in seen and items:
                items += extras.tail(pool.values(), name, {s["rel"] for s in items})  # (and those you added to it)
                out.insert(2 if len(out) >= 2 else len(out), (name, items))
        # (the list of all of them has what you added to each, a held one too)
        both = [s for n, _ in out if n in names | set(held) for s in extras.tail(pool.values(), n)]
        return [(n, list({s["rel"]: s for s in items + both}.values()) if n == soundcloud else items) for n, items in out]

    lists = keep(lists, songs_now)
    others = [keep(ls, pool) for ls, pool in pools]
    said = {n: f"{c}/{len(b)}" for n, (b, c) in held.items()}
    if not save_it:
        return lists, others
    for n in sorted(set(said) - set(was_held) | {n for n in said if was_held.get(n) != said[n]}):
        b, c = held[n]
        say(f'LIST PROBLEM: "{n}" would lose {c} of its {len(b)} songs in one run, though their files are still '
            f"here and they are still in the playlist as far as The Crate can tell; kept as it was on every deck "
            f"(the SoundCloud listing looks cut short: the next full sync puts it right)")
    for n in sorted(set(was_held) - set(said)):
        say(f'lists: "{n}" is back in step (no longer held)')
    # What was written, per song: its row (this run's, else the last one while its file is here) and its lists
    by_url = {r["url"]: r for r in rows if r.get("url")}
    sc = {n for n, _ in lists if n in names or n in held}
    inn = {}
    for n, items in lists:
        if n in sc:
            for s in items:
                if s.get("playlist") != n and (n in (s.get("extra") or {}) or (n == soundcloud and not s.get("playlist") and s.get("extra"))) \
                        and not (n in held and s["rel"] in held[n][0]):
                    continue  # (there because you added it, extras.py: SoundCloud's list never loses it)
                inn.setdefault(s["rel"], []).append(n)
    out = {}
    for s in songs_now:
        rel = s["rel"]
        old = mem.get(rel) or mem.get(s.get("was") or "") or {}
        row = old.get("row") if isinstance(old.get("row"), dict) else None
        if s.get("playlist") and s.get("url"):
            if s["url"] in by_url:
                row = {k: by_url[s["url"]].get(k) for k in ROW}
            elif not row or row.get("url") != s["url"]:
                row = {"url": s["url"], "id": "", "title": s.get("title", ""), "uploader": s.get("artist", ""),
                       "genre": s.get("sc_genre", ""), "tags": s.get("sc_tags") or [], "playlist": s["playlist"],
                       "index": s.get("index") or 0}
        if row or inn.get(rel):
            out[rel] = {"row": row, "in": inn.get(rel, [])}
    for rel, m in mem.items():  # a file not in the library this run but still on the Mac: its record waits for it
        if rel not in out and now(rel) is None and os.path.isfile(os.path.join(src, rel)):
            out[rel] = m
    if said:
        out[HELD] = said
    save(dir, out)
    return lists, others

