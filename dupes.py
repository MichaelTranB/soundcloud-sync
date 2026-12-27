"""Duplicates: the same song twice, as one list (the Library Manager's Duplicates pill).

  which    on the Mac: the pairs twins.py asks about (the same song by its names and tags, lengths within
           twins.NEAR seconds: a radio edit and an extended mix are never one), and two files the fingerprint
           (recognise.py: one recording) says are one at the same length under other names. Sure pairs twins.py
           makes one by itself at each run. On the USB: the songs there twice are one row of their own (usb_twins.py,
           added by app.py), made one only by its Merge; the ones that stay his ("Songs twice on the USB") are listed.
  keep     the better file (lossless, then bitrate: twins.grade; on a tie the one with your cues), never one that
           doesn't play through over one that does (twins.by_play). Worked out once, here (groups): what the page
           showed ("seen") is what Merge does, or it does nothing and the page looks again.
  merge    your cues on the copy that goes move onto the one that stays, lined up with its sound (swap.measure; a
           pad of yours keeps its letter, else the first free one, else it becomes a memory cue: never lost), your
           own beat grid with them when the copy that stays has none of its own (else his pick), your tags and My
           Playlists places (twins.carry), its rekordbox playlist places (rekordbox.py's hand-over); then it goes to
           the Trash (twins.merge), never deleted. Undo (twins.undo) brings it back with all of it (its cues and
           grid: restore; its rekordbox row's places, rating, analysis: rekordbox.py's tombs). Once the Trash was
           emptied it can't: nothing comes off the copy that stays (twins.EMPTIED). With rekordbox or Engine DJ open
           a merge or Undo waits (wait).
  engine   on the USB, Engine DJ's own copy of a song (one it read in from a rekordbox export, under its Contents
           folder, with no grid or cue of its own) beside The Crate's copy of it: Engine DJ lists it twice
           (engine.copies_of). Merge folds Engine DJ's copy into The Crate's (engine.merge_copies: its playlist
           places, prepare spots and rating move over; its file stays on the USB, out of Engine's library), the
           library backed up first. Never by itself, never while Engine DJ is open (it waits), Undo puts that one
           back (engine.unmerge). Safe by the same rules: no cues of yours on The Crate's copy, not a Spotify song.
  safe     what "Merge all safe ones" does: the copy that stays has no cues of yours (one where the song starts
           counts as none: smartedit.none_own) and nothing would need your eye (another version's name, seconds
           apart, the artist's own upload, a bank list, a beat grid of yours, the fingerprint alone, a copy got for
           a Spotify song: Spotify marks a clean cut only by its explicit flag, so its names can't say it's the
           same cut: spotify()).

Run from app.py: groups() for /api/dj, merge()/merge_all() for /api/dj/dupes."""
import hashlib
import json
import os
import threading
import time

import twins

SAME_MS = 150  # a cue this close to one already there is the same cue (smartedit.SAME_S)
FP = "same sound under other names"
VARY = "its beat grid in rekordbox changes tempo, which can't move to the other copy"
SAFE = ("the one that would go has cues you set",)  # (a question only because cues of yours are on it; a grid never)
NONE = "neither copy plays through"
CHANGED = "This pair changed since you looked. Look again."
WAIT = "dupes-waiting.json"  # [{"keep", "gone", "grid", "seen" or "undo", "for", "at", "engine"}]: for when the decks close
ENGINE = "dupes-engine.json"  # Engine DJ's copies: {"no": [its copy's file, kept apart], "merged": {its copy's file:
#                               {"undo": engine.MERGED's id, "keep": The Crate's file, "lib": the song, "label", "at"}}}
TWICE = "Engine DJ lists it twice"
_wlock = threading.Lock()
CHIP = {"the one that would go has cues you set": "Your cues move over", twins.GRID: "Your grid moves over",
        NONE: "Neither plays",
        twins.BANK: "In a cue bank list", "the one that would go is the artist's own upload": "Artist's upload",
        "the names say different versions": "Names differ",
        "one file's name says another version than the song in it": "Name differs",
        "the copy with your cues doesn't play through": "Doesn't play", FP: "Same sound", VARY: "Grid changes tempo"}


def _jload(d, name, default):
    try:
        with open(os.path.join(d, name)) as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def own(view):
    """The cues of yours in a song's cues ({key: cue}): every one but The Crate's smart ones (twins.SMART's names)."""
    return {k: v for k, v in (view or {}).items() if isinstance(v, dict) and not twins.SMART.match(str(v.get("name") or ""))}


def yours(view, song=None):
    """The song has cues of yours: one where it starts (bar 1.1) counts as none (smartedit.none_own)."""
    import smartedit
    at = [v["ms"] / 1000.0 for v in own(view).values()]
    if not at:
        return False
    song = song if isinstance(song, dict) else {}
    if not song.get("points"):
        return True
    return not smartedit.none_own(at, song["points"], song.get("down"), song.get("bar"))


def view_of(d, rel, tracks=None):
    """A song's cues as every library has them now, your waiting edit in (swap.cues_of, from one read of the file)."""
    import cueedit
    if tracks is None:
        tracks = _jload(d, "cues-state.json", {}).get("tracks") or {}
    t = tracks.get(rel) or {}
    return cueedit.view(d, rel, t.get("truth") or t.get("alone") or {})


def grid_of(d, keep, gone, f=None, edits=None, counts=None):
    """The beat grid of yours on the copy that goes ([bpm, ms] on rekordbox's clock), VARY when it can't move, None
    when it has none of its own: one set here (grid-edits.json), or one in rekordbox that is neither the other
    copy's nor what rekordbox would draw by itself (twins.apart). (The other copy's own: grid_of(d, gone, keep).)
    f, edits, counts: twins.facts, gridedit.load and dj-analysis.json, read once for many."""
    import gridedit
    e = (gridedit.load(d) if edits is None else edits).get(gone)
    if isinstance(e, dict) and e.get("bpm"):
        return [float(e["bpm"]), float(e["ms"])]
    f = f or twins.facts(d)
    row = dict(f["songs"].get(gone) or {})
    row.pop("bank", None)
    if not row.get("grid"):
        return None
    if twins.apart(row, f["songs"].get(keep), twins.fresh(d, gone, counts)) != twins.GRID:
        return None
    return VARY if row.get("grid") == "vary" else [float(x) for x in row["grid"]]


def _lists(d):
    """{rel: how many of your playlists hold it} (Smartlists fill themselves: not counted)."""
    import extras
    import myplaylists
    out = {r: len(names) for r, names in extras.places(d).items()}  # (and the synced ones you put it in)
    for p in myplaylists.load(d).get("lists") or []:
        if p.get("rules"):
            continue
        for r in {i.get("rel") for i in p.get("items") or [] if i.get("rel")}:
            out[r] = out.get(r, 0) + 1
    return out


_heard, _hlock = {}, threading.Lock()  # {(path, size, mtime_ns, inode): health.plays}: played once while unchanged


def plays(d, wait=True):
    """health.plays for twins.by_play, remembered while a file is unchanged (one that can't be told too). wait=False
    (the page): only what is known, the health check's good result or one played here; the rest is None (kept as it
    is) until Merge plays it."""
    import health
    cache = None

    def one(path):
        nonlocal cache
        try:
            st = os.stat(path)
        except OSError:
            return None
        k = (path, st.st_size, st.st_mtime_ns, st.st_ino)
        with _hlock:
            if k in _heard:
                return _heard[k]
        if not wait:
            if cache is None:
                cache = _jload(d, "health-cache.json", {})
            e = cache.get(path) if isinstance(cache.get(path), dict) else {}
            return True if health.same(e.get("k"), list(k[1:])) and e.get("play") == "" else None
        r = health.plays(d, path)
        with _hlock:
            _heard[k] = r
        return r
    return one


def _fingerprint(d, songs, taken, no):
    """[(keep, gone)]: two files one recording by the fingerprint, at the same length, not paired already (on a
    tie, the copy with your cues stays). Another version or cut by its names (a clean one) is never one."""
    seen, mine = _jload(d, "recognised.json", {}), twins.cued(d)
    by = {}
    for s in songs:
        r = seen.get(s["rel"])
        if s.get("friend") or not s.get("size") or not isinstance(r, dict) or not r.get("id"):
            continue
        if r.get("size") not in (None, s["size"]):  # (a file changed since it was heard: its fingerprint is old)
            continue
        by.setdefault(r["id"], []).append(s)
    out = []
    for group in by.values():
        group = [s for s in group if s["rel"] not in taken]
        group.sort(key=lambda s: (twins.grade(s), s["rel"] in mine, -(s.get("mtime") or 0)), reverse=True)
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if {a["rel"], b["rel"]} & taken or twins.pair_of(a["rel"], b["rel"]) in no:
                    continue
                if not a.get("length") or not b.get("length") or abs(a["length"] - b["length"]) > twins.NEAR:
                    continue  # (another edit of one recording: never one)
                if twins._kind(a) != twins._kind(b) or twins._versions(a) != twins._versions(b) or \
                        twins.clean(a) != twins.clean(b):
                    continue
                out.append((a, b))
                taken |= {a["rel"], b["rel"]}
    return out


def spotify(s, fetched):
    """A copy got for a Spotify song (a Liked Song, or by its link: review.sources): Spotify tells a clean cut from
    the explicit one only by a flag that isn't kept, so such a pair is never a safe one (always his click)."""
    link = str((fetched.get(s["rel"]) or ("",))[0])
    return "liked" in s or "spotify.com/" in link or link.startswith("spotify:")


def groups(d, src, songs, sm=None, usb_items=(), wait=False, only=None, engine=None):
    """The list: [{"id", "where": "mac", "keep", "gone", "why", "chip", "safe", "can", "grid", "waits", "seen",
    "copies": [{rel, title, artist, kind, kbps, length, cues, yours, lists, tags}]}] then [{"id", "where": "usb",
    "what", "fix", "do", "chip"}] for the USB's own. keep and gone are settled here, once (merge() does what this
    says or nothing). grid: "moves" (yours, onto a copy with none of its own), "two" (each has its own: the kept
    one's stays unless he picks), or "". seen: what the page was shown. sm: smartedit.view(); usb_items: the health
    check's items; wait: play files the health check hasn't (Merge), else only what is known; only: that pair's
    group alone (a set of its two rels). engine: (the USB, engine.copies_of() on it): Engine DJ's copies, as
    [{"id", "where": "engine", "keep": The Crate's file, "gone": Engine DJ's, "deck", "crate": their rows, "lib": the
    song, ...as the Mac's}] between the two (_engine)."""
    import tags
    by = {s["rel"]: s for s in songs}
    rec = twins.load(d)
    no = [twins.pair_of(*p) for p in rec["no"] if len(p) == 2]
    pairs = [(by[q["a"]], by[q["b"]], q["why"]) for q in rec["ask"] if q["a"] in by and q["b"] in by]
    taken = {r for k, g, _ in pairs for r in (k["rel"], g["rel"])}
    pairs += [(k, g, FP) for k, g in _fingerprint(d, songs, taken, no)]
    if not pairs and not usb_items and not (engine and engine[1]):
        return []
    tracks = _jload(d, "cues-state.json", {}).get("tracks") or {}
    import gridedit
    lists, tv, f = _lists(d), tags.load(d).get("songs") or {}, twins.facts(d)
    smart, heard, mine = (sm or {}).get("songs") or {}, plays(d, wait), twins.cued(d)
    edits, counts = gridedit.load(d), _jload(d, "dj-analysis.json", {})
    held = {tuple(twins.pair_of(w["keep"], w["gone"])): w for w in waiting(d) if not w.get("undo") and not w.get("engine")}
    import review
    fetched = review.sources(d, src)
    out = []
    for k, g, asked in pairs:
        if only and {k["rel"], g["rel"]} != set(only):
            continue
        k, g, played = twins.by_play(d, src, k, g, asked, mine, heard)
        gg, kg = grid_of(d, k["rel"], g["rel"], f, edits, counts), grid_of(d, g["rel"], k["rel"], f, edits, counts)
        two = isinstance(gg, list) and isinstance(kg, list) and not twins.near(gg, kg)
        grid = "" if not isinstance(gg, list) or (kg and not two) else "two" if two else "moves"
        why = NONE if not played else VARY if gg == VARY else played
        copies, views = [], []
        for s in (k, g):
            v = view_of(d, s["rel"], tracks)
            views.append(sorted((x, c.get("ms"), c.get("name") or "", c.get("end")) for x, c in own(v).items()))
            copies.append(_copy(s, v, smart, lists, tv))
        w = held.get(tuple(twins.pair_of(k["rel"], g["rel"])))
        seen = hashlib.sha1(json.dumps([k["rel"], g["rel"], why, grid, gg, kg, views,
                                        [[c[x] for x in ("rel", "cues", "lists", "tags")] for c in copies]],
                                       default=str).encode()).hexdigest()[:12]
        chip = ("Waits for " + w.get("for", "rekordbox") + " to close") if w else "Two beat grids" if two and \
            why != VARY else CHIP.get(why) or ("Lengths differ" if "seconds apart" in why else "Check")
        safe = why in SAFE and gg is None and not w and not copies[0]["yours"] and not spotify(k, fetched) and \
            not spotify(g, fetched)
        out.append({"id": twins.pair_of(k["rel"], g["rel"]), "where": "mac", "keep": k["rel"], "gone": g["rel"],
                    "why": why, "asked": asked, "chip": chip, "safe": bool(safe), "can": why not in (VARY, NONE),
                    "grid": grid, "waits": bool(w), "seen": seen, "copies": copies})
    folded, back = set(), thrown(d)
    if engine and engine[1] and not only:
        rows = _engine(d, engine[0], engine[1], by, tracks, lists, tv, smart, fetched, back)
        out += rows
        folded = {tags.nfc(os.path.join(engine[0], g["gone"])) for g in rows}
    for i in usb_items:
        if i.get("part") != "Songs twice on the USB" or i.get("fix") == "fixed" or i.get("act") == "twins" or \
                tags.nfc(i.get("where") or "") in folded or \
                tags.nfc(os.path.basename(i.get("where") or "")) in back:  # (the same two, listed once: as Engine DJ's)
            continue
        out.append({"id": i.get("where") or "", "where": "usb", "what": i.get("what") or "", "do": i.get("do") or "",
                    "fix": i.get("fix") or "", "chip": "Yours"})
    return out


def thrown(d):
    """The file names of songs thrown back as wrong and asked for again (dj.coming): kept on the USB on purpose,
    waiting for their new copy, so never listed here, nor merged away."""
    import dj, tags
    try:
        return {tags.nfc(os.path.basename(p)) for p in dj.coming(d)}
    except Exception:  # (unread: none left out, as before)
        return set()


def _copy(s, v, smart, lists, tv):
    """One copy as the list shows it (s: the song, v: its cues)."""
    import tags
    return {"rel": s["rel"], "title": s.get("title") or "", "artist": s.get("artist") or "",
            "kind": os.path.splitext(s["rel"])[1][1:].upper(), "kbps": s.get("bitrate") or 0,
            "length": round(float(s.get("length") or 0), 1), "cues": len(own(v)),
            "yours": yours(v, smart.get(s["rel"])), "lists": lists.get(s["rel"], 0),
            "tags": len(tv.get(tags.nfc(s.get("key") or "")) or [])}


def _eload(d):
    v = _jload(d, ENGINE, {})
    return {"no": [str(x) for x in v.get("no") or [] if x],
            "merged": {str(k): m for k, m in (v.get("merged") or {}).items() if isinstance(m, dict) and m.get("undo")}}


def _esave(d, v):
    p = os.path.join(d, ENGINE)
    with open(p + ".tmp", "w") as f:
        json.dump(v, f, indent=1, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def lib_of(d, usb, crate_file, by):
    """The library song The Crate's file on this USB is the copy of (its record: usbcopy.py; else the same name),
    or None."""
    import engine, tags, usbcopy
    f = tags.nfc(crate_file)
    for top in engine.inside_of(usb):
        if f.startswith(top[3:]):
            inside = f[len(top) - 3:]
            rel = ((usbcopy.entry(usbcopy.load(d), os.path.join(usb, top[3:-1])).get("files") or {})
                   .get(inside) or {}).get("rel")
            return by.get(rel) or by.get(inside) or next((s for r, s in by.items() if tags.nfc(r) == inside), None)
    return None


def _engine(d, usb, found, by, tracks, lists, tv, smart, fetched, back=frozenset()):
    """Engine DJ's copies as the list's rows (groups()). Only where The Crate's copy is a song of the library: one
    thrown back and waiting for its new copy (back: thrown()), or taken off the Mac, is never listed."""
    import tags
    rec, held = _eload(d), {w["gone"]: w for w in waiting(d) if w.get("engine") and not w.get("undo")}
    no, out = {tags.nfc(x) for x in rec["no"]}, []
    for c in found:
        if tags.nfc(c["deck_file"]) in no or {tags.nfc(os.path.basename(c[x])) for x in ("crate_file", "deck_file")} & back:
            continue
        s = lib_of(d, usb, c["crate_file"], by)
        if s is None:
            continue
        v = view_of(d, s["rel"], tracks)
        k = dict(_copy(s, v, smart, lists, tv), rel=c["crate_file"], lib=s["rel"])
        g = {"rel": c["deck_file"], "title": c["title"], "artist": c["artist"], "usb": True,
             "kind": os.path.splitext(c["deck_file"])[1][1:].upper(), "kbps": 0, "length": 0, "cues": 0,
             "yours": False, "lists": len(c["lists"]), "tags": 0}
        w, there = held.get(c["deck_file"]), c.get("cues") or {}
        if any(q.get("ms", -1) < 0 for q in own(there).values()) or yours(there, smart.get(s["rel"])):
            # (cues set in Engine DJ on The Crate's row are yours too; one whose spot can't be told, as well)
            k["yours"] = True
        seen = hashlib.sha1(json.dumps([c["deck_file"], c["crate_file"], c["deck"], c["crate"], c["lists"],
                                        sorted((x, q.get("ms")) for x, q in own(v).items()),
                                        sorted((x, q.get("ms"), q.get("name")) for x, q in there.items()),
                                        [k[x] for x in ("lib", "cues", "lists", "tags")]],
                                       default=str).encode()).hexdigest()[:12]
        out.append({"id": "engine:" + c["deck_file"], "where": "engine", "keep": c["crate_file"],
                    "gone": c["deck_file"], "deck": c["deck"], "crate": c["crate"], "lib": k["lib"], "why": TWICE,
                    "asked": "", "chip": "Waits for Engine DJ to close" if w else "Twice in Engine DJ",
                    "safe": not w and not k["yours"] and not spotify(s, fetched),
                    "can": True, "grid": "", "waits": bool(w), "seen": seen, "copies": [k, g]})
    return out


def engine_apart(d, gone):
    """× (Keep both) on Engine DJ's copy: never listed again."""
    v = _eload(d)
    if gone not in v["no"]:
        v["no"].append(gone)
        _esave(d, v)


def engine_unapart(d, gone):
    v = _eload(d)
    if gone not in v["no"]:
        return "Those two aren't kept apart."
    v["no"] = [x for x in v["no"] if x != gone]
    _esave(d, v)
    return ""


def engine_done(d, rows, undo, label):
    """Merged (rows: their groups() rows): each one's Undo kept (engine.unmerge with only=)."""
    v = _eload(d)
    for g in rows:
        v["merged"][g["gone"]] = {"undo": undo, "keep": g["keep"], "lib": g.get("lib") or "", "label": label,
                                  "at": int(time.time())}
    v["merged"] = dict(sorted(v["merged"].items(), key=lambda kv: kv[1].get("at", 0))[-200:])
    _esave(d, v)


def engine_undone(d, gone):
    v = _eload(d)
    if v["merged"].pop(gone, None) is not None:
        _esave(d, v)


def engine_merge(d, src, songs, usb, rows, sm=None, safe_only=False):
    """Engine DJ's copies made one as the page showed them (rows: [[keep, gone, seen]]), all in one go, the library
    backed up first (engine.merge_copies): (merged, [(name, why)]). safe_only: Merge all safe ones."""
    import engine
    now = {g["gone"]: g for g in groups(d, src, songs, sm, engine=(usb, engine.copies_of(usb)))
           if g["where"] == "engine"}
    want, left = [], []
    for k, o, *seen in rows:
        g, name = now.get(o), os.path.basename(str(o))
        if not g or g["keep"] != k:
            left.append((name, "Engine DJ doesn't list it twice any more"))
        elif (seen and seen[0] and seen[0] != g["seen"]) or (safe_only and not g["safe"]):
            left.append((name, "it isn't a safe one any more" if safe_only and not g["safe"] else CHANGED))
        else:
            want.append(g)
    if not want:
        return 0, left
    got = engine.merge_copies(usb, os.path.join(d, "dj-backups"), [(g["deck"], g["crate"]) for g in want])
    done = {(int(a), int(b)) for a, b in got["merged"]}
    ok = [g for g in want if (g["deck"], g["crate"]) in done]
    left += [(os.path.basename(g["gone"]), got["why"] or CHANGED) for g in want if g not in ok]
    if ok:
        engine_done(d, ok, got["undo"], os.path.basename(usb.rstrip("/")))
    return len(ok), left


def engine_unmerge(d, usb, gone):
    """Undo of one of Engine DJ's copies made one: it's back in Engine's library as it was (engine.unmerge, that one
    alone). "" once back, else why."""
    import engine
    m = _eload(d)["merged"].get(gone)
    if not m:
        return "That copy wasn't merged."
    got = engine.unmerge(usb, os.path.join(d, "dj-backups"), m["undo"], only=gone)
    if got["why"]:
        return got["why"][0].upper() + got["why"][1:] + "."
    if not got["back"]:
        return "Nothing to put back: Engine DJ lists it again, or its file left the USB."
    engine_undone(d, gone)
    return ""


def engine_merged(d, kept=None):
    """{Engine DJ's copy's file: its merge} for the ones whose Undo is still kept (kept: engine.MERGED's ids)."""
    m = _eload(d)["merged"]
    return {k: x for k, x in m.items() if kept is None or x["undo"] in kept}


def _grid_edits(d):
    import gridedit
    return {r for r, e in gridedit.load(d).items() if isinstance(e, dict) and e.get("bpm")}


def _same(a, b):
    """Two cues one: the same name (any case) and the same loop length (none, or within SAME_MS)."""
    la = a["end"] - a["ms"] if a.get("end") is not None else None
    lb = b["end"] - b["ms"] if b.get("end") is not None else None
    return str(a.get("name") or "").strip().lower() == str(b.get("name") or "").strip().lower() and \
        (la is None) == (lb is None) and (la is None or abs(la - lb) <= SAME_MS)


def _mem(new, v):
    """A memory cue's key for v, never one already there: moved on by a ms (its loop with it) until free."""
    while f"mem:{v['ms']}" in new:
        v = dict(v, ms=v["ms"] + 1, **({"end": v["end"] + 1} if v.get("end") is not None else {}))
    return f"mem:{v['ms']}", v


def layout(kv, gv, shift):
    """The kept copy's cues with yours from the other copy in, moved by shift ms: ({key: cue}, how many went in).
    One of yours already there (within SAME_MS, the same name and loop) stays as it is, the other kept beside it;
    an auto cue there makes way for yours; your pad keeps its letter, else takes the first free one (an auto cue on
    it moves on, else gives way), else it becomes a memory cue where it was, its loop kept. A memory cue never
    takes another's place."""
    import cues
    new = {k: cues.clean(v) for k, v in kv.items() if isinstance(v, dict)}
    mine, n = set(own(kv)), 0

    def moved(v):
        out = dict(cues.clean(v), ms=max(0, int(round(v["ms"] + shift))))
        if "end" in out:
            out["end"] = max(out["ms"] + 1, int(round(v["end"] + shift)))
        return out
    for key, v in sorted(own(gv).items(), key=lambda kv_: kv_[1]["ms"]):
        v, hot = moved(v), key.startswith("hot:")
        near = [x for x, c in new.items() if abs(c["ms"] - v["ms"]) <= SAME_MS and x.startswith("hot:") == hot]
        if any(x in mine and _same(new[x], v) for x in near):
            continue  # (yours already, on this copy)
        for x in near:
            if x not in mine:
                new.pop(x)
        n += 1
        if not hot:
            at, v = _mem(new, v)
            new[at] = v
            mine.add(at)
            continue
        pads = [key] + [f"hot:{c}" for c in cues.LETTERS if f"hot:{c}" != key]
        free = next((p for p in pads if p not in new), None)
        if key not in mine and key in new:  # an auto cue on your letter: it moves to a free pad, else gives way
            auto = new.pop(key)
            spare = next((p for p in pads[1:] if p not in new), None)
            if spare:
                new[spare] = auto
            free = key
        if not free:
            free, v = _mem(new, v)
        new[free] = v
        mine.add(free)
    return new, n


def plan(d, src, keep, gone, measure=None, grid_ok=False):
    """What Merge does to the kept copy, worked out before anything is touched: {"cues": (new, base) or None,
    "grid": [bpm, ms] or None, "n": cues moved}; a string when it can't be done without losing something. Your grid
    goes over only onto a copy with no grid of its own, or on your pick (grid_ok): one there is never written over
    unasked."""
    import swap
    kp, gp = os.path.join(src, keep["rel"]), os.path.join(src, gone["rel"])
    kv, gv = view_of(d, keep["rel"]), view_of(d, gone["rel"])
    grid, kg = grid_of(d, keep["rel"], gone["rel"]), grid_of(d, gone["rel"], keep["rel"])
    if grid == VARY:
        return "Its beat grid in rekordbox changes tempo, so it can't move to the other copy. Both stay."
    if kg is not None and not (grid_ok and isinstance(kg, list)):
        grid = None  # (the grid of its own on the copy that stays is the one kept)
    if not own(gv) and not grid:
        return {"cues": None, "grid": None, "n": 0}
    s = (measure or swap.measure)(gp, kp)
    if s is None:
        return "The two copies' sound couldn't be lined up, so your cues would land in the wrong places. Both stay."
    shift = round((s + swap.clock(d, keep["rel"], kp) - swap.clock(d, gone["rel"], gp)) * 1000.0, 1)
    new, n = layout(kv, gv, shift)
    out = {"cues": (new, kv) if n else None, "grid": None, "n": n}
    if grid:
        g = [grid[0], grid[1] + shift]
        k = swap.grid_of(d, keep["rel"])
        if not (k and twins.near(g, k[:2])):
            out["grid"] = g
            out["was"] = list(k[:2]) if k else None
    return out


def put(d, keep_rel, p):
    """plan()'s cues and grid onto the kept copy; what unput() needs."""
    import cueedit
    import gridedit
    done = {}
    if p.get("cues"):
        new, base = p["cues"]
        cueedit.queue(d, keep_rel, base, new)
        done["cues"] = {"was": {k: base.get(k) for k in set(base) | set(new) if base.get(k) != new.get(k)},
                        "now": {k: new.get(k) for k in set(base) | set(new) if base.get(k) != new.get(k)}}
    if p.get("grid"):
        had = gridedit.load(d).get(keep_rel)
        e = gridedit.put(d, keep_rel, p["grid"][0], p["grid"][1], was=p.get("was"), why="merged from another copy")
        done["grid"] = [e["bpm"], e["ms"]]
        done["grid_was"] = [had["bpm"], had["ms"]] if isinstance(had, dict) and had.get("bpm") else None
    return done


def unput(d, m):
    """put() undone on the kept copy (Undo): each cue Merge changed goes back unless you changed it since; the grid
    goes back to the one it had while it's still the one Merge put."""
    import cues
    import cueedit
    import gridedit
    x, rel = m.get("dupes") or {}, m["keep"]
    c = x.get("cues") or {}
    if c:
        now = view_of(d, rel)
        want = dict(now)
        for k, put_ in (c.get("now") or {}).items():
            if cues.clean(now.get(k)) != cues.clean(put_):
                continue  # (changed since: yours now)
            if c["was"].get(k):
                want[k] = c["was"][k]
            else:
                want.pop(k, None)
        if want != now:
            cueedit.queue(d, rel, now, want)
    g = x.get("grid")
    if g:
        e = gridedit.load(d).get(rel)
        if isinstance(e, dict) and abs(e.get("bpm", 0) - g[0]) < 0.0001 and abs(e.get("ms", 0) - g[1]) < 0.01:
            if x.get("grid_was"):  # (the grid you had set on it before, as it was)
                gridedit.put(d, rel, x["grid_was"][0], x["grid_was"][1], why="back after Undo")
            else:
                gridedit.reset(d, rel)


def restore(d, m):
    """The copy back from the Trash gets its cues and the grid of yours it had back as they were before the merge
    (its row in rekordbox went with them; a grid rekordbox drew by itself comes back with that row, never as yours)."""
    import cueedit
    import gridedit
    x, rel = (m.get("dupes") or {}).get("was") or {}, m["gone"]
    c = {k: v for k, v in (x.get("cues") or {}).items() if isinstance(v, dict)}
    if c:
        cueedit.queue(d, rel, {k: None for k in c}, c)
    g = x.get("grid")
    if isinstance(g, list) and len(g) >= 2 and not isinstance(gridedit.load(d).get(rel), dict):
        gridedit.put(d, rel, g[0], g[1], why="back after Undo")


def find(d, src, songs, a, b):
    """The pair's group as groups() lists it now, its files played if need be (None: not listed)."""
    return next((g for g in groups(d, src, songs, wait=True, only={a, b}) if g["where"] == "mac"), None)


def merge(d, src, songs, keep_rel, gone_rel, say=print, measure=None, grid=False, seen=None):
    """One pair made one, exactly as groups() lists it (keep_rel stays; seen: what the page showed, else nothing is
    done and the page looks again): "" when done, else why not (nothing touched). grid: his pick of the other
    copy's grid over the kept one's own."""
    import cues
    by = {s["rel"]: s for s in songs}
    keep, gone = by.get(keep_rel), by.get(gone_rel)
    if not keep or not gone:
        return "That song isn't in your library any more."
    g = find(d, src, songs, keep_rel, gone_rel)
    if g is None:
        return "Those two aren't listed as the same song any more."
    if g["keep"] != keep_rel or (seen is not None and seen != g["seen"]):
        return CHANGED
    if g["why"] == NONE:
        return "Neither copy plays through, so both stay."
    p = plan(d, src, keep, gone, measure, grid_ok=bool(grid) and g["grid"] == "two")
    if isinstance(p, str):
        return p
    import gridedit
    # (its grid is kept for Undo only when it's yours in rekordbox: one rekordbox drew by itself comes back with its
    # row, so it stays rekordbox's and never counts as one you set; one set here never left grid-edits.json)
    mine = grid_of(d, keep_rel, gone_rel)
    was = {"cues": {k: cues.clean(v) for k, v in view_of(d, gone_rel).items() if isinstance(v, dict)},
           "grid": mine if isinstance(mine, list) and not isinstance(gridedit.load(d).get(gone_rel), dict) else None}
    import extras
    if extras.problem(d):  # (its places in the synced playlists couldn't be handed on)
        return extras.problem(d)
    if not twins.merge(d, src, keep, gone, say, yes=True):
        return "The other copy couldn't go to the Trash. Both stay."
    done = dict(put(d, keep["rel"], p), was=was)
    rec = twins.load(d)
    m = next((m for m in reversed(rec["merged"]) if m["gone"] == gone["rel"]), None)
    if m is not None:
        m["dupes"] = done
        twins.save(d, rec)
    unwait(d, keep_rel, gone_rel)
    return ""


def apart(d, keep, gone):
    """× (Keep both): the pair is never listed or made one again."""
    twins.answer(d, keep, gone, False)


def unapart(d, keep, gone, asked=""):
    """Keep both undone: the pair is listed again, its question as it was (asked: groups()' "asked"); a pair the
    fingerprint found finds itself again."""
    rec, p = twins.load(d), twins.pair_of(keep, gone)
    if p not in [twins.pair_of(*x) for x in rec["no"] if len(x) == 2]:
        return "Those two aren't kept apart."
    rec["no"] = [x for x in rec["no"] if len(x) != 2 or twins.pair_of(*x) != p]
    if asked and asked != FP and not any(twins.pair_of(q["a"], q["b"]) == p for q in rec["ask"]):
        rec["ask"].append({"a": keep, "b": gone, "why": str(asked)[:200]})
    twins.save(d, rec)
    return ""


def merge_all(d, src, songs, pairs, sm=None, say=print, measure=None, step=None):
    """The pairs the confirm listed ([[keep, gone, seen]]) that are still safe ones, each made one. (merged,
    skipped: [(name, why)]). step(done, of): after each."""
    now = {(g["keep"], g["gone"]): g for g in groups(d, src, songs, sm, wait=True) if g["where"] == "mac"}
    n, left = 0, []
    for i, (k, g, *seen) in enumerate(pairs):
        got = now.get((k, g))
        if not got or not got["safe"]:
            left.append((os.path.basename(g), "it isn't a safe one any more"))
        else:
            said = merge(d, src, songs, k, g, say, measure, seen=(seen or [None])[0])
            if said:
                left.append((os.path.basename(g), said))
            else:
                n += 1
        if step:
            step(i + 1, len(pairs))
    return n, left


def waiting(d):
    """The merges asked for while rekordbox or Engine DJ was open, done when both are closed (flush)."""
    with _wlock:
        v = _jload(d, WAIT, [])
    return [w for w in v if isinstance(w, dict) and w.get("keep") and w.get("gone")]


def _wsave(d, rows):
    p = os.path.join(d, WAIT)
    with open(p + ".tmp", "w") as f:
        json.dump(rows, f, indent=1)
    os.replace(p + ".tmp", p)


def wait(d, keep, gone, app="rekordbox", grid=False, seen=None, undo=False, engine=None):
    """Merge (or undo: its Undo) asked for with a deck open: nothing moves to or from the Trash and no cue or grid
    changes until it closes. engine: Engine DJ's copy's ({"deck", "crate", "lib"}), kept and gone their files."""
    with _wlock:
        rows = [w for w in _jload(d, WAIT, []) if isinstance(w, dict)
                and twins.pair_of(w.get("keep", ""), w.get("gone", "")) != twins.pair_of(keep, gone)]
        row = {"keep": keep, "gone": gone, "undo": True} if undo else {"keep": keep, "gone": gone, "grid": bool(grid),
                                                                         "seen": seen}
        if engine:
            row["engine"] = dict(engine)
        _wsave(d, rows + [dict(row, **{"for": app, "at": int(time.time())})])


def unwait(d, keep, gone):
    """A waiting merge let go (its ×): nothing was done."""
    with _wlock:
        rows = _jload(d, WAIT, [])
        left = [w for w in rows if isinstance(w, dict)
                and twins.pair_of(w.get("keep", ""), w.get("gone", "")) != twins.pair_of(keep, gone)]
        if len(left) != len(rows):
            _wsave(d, left)


def flush(d, src, songs, say=print, measure=None, open_now=None, engine_do=None):
    """The waiting merges and Undos, done now that the decks are closed: each as it was shown, else let go (listed
    again). open_now(): the deck open now ("" for none), asked before each: one opening stops it there, the rest
    still waiting. engine_do(w): one of Engine DJ's copies (its "" when done, else why; None: it waits on, as
    without engine_do). (done, [(name, why)])."""
    n, left = 0, []
    for w in waiting(d):
        app = open_now() if open_now else ""
        if app:
            say(f"same song twice: {app} opened, so the merges and Undos left wait for it to close")
            break
        if w.get("engine"):  # (Engine DJ's copy: merged or put back as one)
            said = engine_do(w) if engine_do else None
            if said is None:
                continue
        elif w.get("undo"):
            said = twins.undo(d, src, w["gone"])
        else:
            said = merge(d, src, songs, w["keep"], w["gone"], say, measure, grid=w.get("grid"), seen=w.get("seen"))
        unwait(d, w["keep"], w["gone"])
        if said:
            left.append((os.path.basename(w["gone"]), said))
            say(f"same song twice: {w['gone']} wasn't {'brought back' if w.get('undo') else 'merged'} after the "
                f"decks closed ({said})")
        else:
            n += 1
    return n, left
