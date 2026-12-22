"""Duplicates: the same song twice, as one list (the Library Manager's Duplicates pill).

  which    on the Mac: the pairs twins.py asks about (the same song by its names and tags, lengths within
           twins.NEAR seconds: a radio edit and an extended mix are never one), and two files the fingerprint
           (recognise.py: one recording) says are one at the same length under other names. Sure pairs twins.py
           makes one by itself at each run. On the USB: the copies health.py found byte for byte the same ("Songs
           twice on the USB"), made one there by health.py itself while rekordbox and Engine DJ are closed.
  keep     the better file (lossless, then bitrate: twins.grade), never one that doesn't play through over one that
           does (twins.by_play).
  merge    your cues on the copy that goes move onto the one that stays, lined up with its sound (swap.measure; a
           pad of yours keeps its letter, else the first free one, else it becomes a memory cue: never lost), your
           own beat grid with them, your tags and My Playlists places (twins.carry), its rekordbox playlist places
           (rekordbox.py's hand-over); then it goes to the Trash (twins.merge), never deleted. Undo (twins.undo)
           brings it back with all of it.
  safe     what "Merge all safe ones" does: the copy that stays has no cues of yours (one where the song starts
           counts as none: smartedit.none_own) and nothing would need your eye (another version's name, seconds
           apart, the artist's own upload, a bank list, a tempo that changes, the fingerprint alone).

Run from app.py: groups() for /api/dj, merge()/merge_all() for /api/dj/dupes."""
import json
import os

import twins

SAME_MS = 150  # a cue this close to one already there is the same cue (smartedit.SAME_S)
FP = "same sound under other names"
VARY = "its beat grid in rekordbox changes tempo, which can't move to the other copy"
SAFE = ("the one that would go has cues you set", twins.GRID)  # (a question only because something of yours is on it)
CHIP = {"the one that would go has cues you set": "Your cues move over", twins.GRID: "Your grid moves over",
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


def grid_of(d, keep, gone, f=None):
    """The beat grid of yours on the copy that goes ([bpm, ms] on rekordbox's clock), VARY when it can't move, None
    when it has none of its own: one set here (grid-edits.json), or one in rekordbox that is neither the other
    copy's nor what rekordbox would draw by itself (twins.apart)."""
    import gridedit
    e = gridedit.load(d).get(gone)
    if isinstance(e, dict) and e.get("bpm"):
        return [float(e["bpm"]), float(e["ms"])]
    f = f or twins.facts(d)
    row = dict(f["songs"].get(gone) or {})
    row.pop("bank", None)
    if twins.apart(row, f["songs"].get(keep), twins.fresh(d, gone)) != twins.GRID:
        return None
    return VARY if row.get("grid") == "vary" else [float(x) for x in row["grid"]]


def _lists(d):
    """{rel: how many of your playlists hold it} (Smartlists fill themselves: not counted)."""
    import myplaylists
    out = {}
    for p in myplaylists.load(d).get("lists") or []:
        if p.get("rules"):
            continue
        for r in {i.get("rel") for i in p.get("items") or [] if i.get("rel")}:
            out[r] = out.get(r, 0) + 1
    return out


def _fingerprint(d, songs, taken, no):
    """[(keep, gone)]: two files one recording by the fingerprint, at the same length, not paired already."""
    seen = _jload(d, "recognised.json", {})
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
        group.sort(key=lambda s: (twins.grade(s), -(s.get("mtime") or 0)), reverse=True)
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if {a["rel"], b["rel"]} & taken or twins.pair_of(a["rel"], b["rel"]) in no:
                    continue
                if not a.get("length") or not b.get("length") or abs(a["length"] - b["length"]) > twins.NEAR:
                    continue  # (another edit of one recording: never one)
                if twins._kind(a) != twins._kind(b) or twins._versions(a) != twins._versions(b):
                    continue
                out.append((a, b))
                taken |= {a["rel"], b["rel"]}
    return out


def groups(d, src, songs, sm=None, usb_items=()):
    """The list: [{"id", "where": "mac", "keep", "gone", "why", "chip", "safe", "can", "copies": [{rel, title,
    artist, kind, kbps, length, cues, yours, lists, tags}]}] then [{"id", "where": "usb", "what", "fix", "do",
    "chip"}] for the USB's own. sm: smartedit.view(); usb_items: the health check's items."""
    import tags
    by = {s["rel"]: s for s in songs}
    rec = twins.load(d)
    no = [twins.pair_of(*p) for p in rec["no"] if len(p) == 2]
    pairs = [(by[q["a"]], by[q["b"]], q["why"]) for q in rec["ask"] if q["a"] in by and q["b"] in by]
    taken = {r for k, g, _ in pairs for r in (k["rel"], g["rel"])}
    pairs += [(k, g, FP) for k, g in _fingerprint(d, songs, taken, no)]
    if not pairs and not usb_items:
        return []
    tracks = _jload(d, "cues-state.json", {}).get("tracks") or {}
    lists, tv, f = _lists(d), tags.load(d).get("songs") or {}, twins.facts(d)
    smart = (sm or {}).get("songs") or {}
    out = []
    for k, g, asked in pairs:
        grid = grid_of(d, k["rel"], g["rel"], f) if asked in SAFE or asked == twins.BANK else None
        why = VARY if grid == VARY else asked
        copies = []
        for s in (k, g):
            v = view_of(d, s["rel"], tracks)
            copies.append({"rel": s["rel"], "title": s.get("title") or "", "artist": s.get("artist") or "",
                           "kind": os.path.splitext(s["rel"])[1][1:].upper(), "kbps": s.get("bitrate") or 0,
                           "length": round(float(s.get("length") or 0), 1), "cues": len(own(v)),
                           "yours": yours(v, smart.get(s["rel"])), "lists": lists.get(s["rel"], 0),
                           "tags": len(tv.get(tags.nfc(s.get("key") or "")) or [])})
        safe = why in SAFE and not copies[0]["yours"] and not (grid and k["rel"] in _grid_edits(d))
        out.append({"id": twins.pair_of(k["rel"], g["rel"]), "where": "mac", "keep": k["rel"], "gone": g["rel"],
                    "why": why, "asked": asked, "chip": CHIP.get(why) or ("Lengths differ" if "seconds apart" in why else "Check"),
                    "safe": bool(safe), "can": why != VARY, "copies": copies})
    for i in usb_items:
        if i.get("part") != "Songs twice on the USB" or i.get("fix") == "fixed":
            continue
        out.append({"id": i.get("where") or "", "where": "usb", "what": i.get("what") or "", "do": i.get("do") or "",
                    "fix": i.get("fix") or "", "chip": "Made one next run" if i.get("fix") == "fixable" else "Yours"})
    return out


def _grid_edits(d):
    import gridedit
    return {r for r, e in gridedit.load(d).items() if isinstance(e, dict) and e.get("bpm")}


def layout(kv, gv, shift):
    """The kept copy's cues with yours from the other copy in, moved by shift ms: ({key: cue}, how many went in).
    One of yours already there (within SAME_MS) stays as it is; an auto cue there makes way for yours; your pad
    keeps its letter, else takes the first free one (an auto cue on it moves on, else gives way), else it becomes a
    memory cue where it was."""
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
        if any(x in mine for x in near):
            continue  # (yours already, on this copy)
        for x in near:
            new.pop(x)
        n += 1
        if not hot:
            new[f"mem:{v['ms']}"] = v
            continue
        pads = [key] + [f"hot:{c}" for c in cues.LETTERS if f"hot:{c}" != key]
        free = next((p for p in pads if p not in new), None)
        if key not in mine and key in new:  # an auto cue on your letter: it moves to a free pad, else gives way
            auto = new.pop(key)
            spare = next((p for p in pads[1:] if p not in new), None)
            if spare:
                new[spare] = auto
            free = key
        if free:
            new[free] = v
        else:
            new[f"mem:{v['ms']}"] = {k: x for k, x in v.items() if k != "end"}
        mine.add(free or f"mem:{v['ms']}")
    return new, n


def plan(d, src, keep, gone, measure=None):
    """What Merge does to the kept copy, worked out before anything is touched: {"cues": (new, base) or None,
    "grid": [bpm, ms] or None, "n": cues moved}; a string when it can't be done without losing something."""
    import swap
    kp, gp = os.path.join(src, keep["rel"]), os.path.join(src, gone["rel"])
    kv, gv = view_of(d, keep["rel"]), view_of(d, gone["rel"])
    grid = grid_of(d, keep["rel"], gone["rel"])
    if grid == VARY:
        return "Its beat grid in rekordbox changes tempo, so it can't move to the other copy. Both stay."
    if keep["rel"] in _grid_edits(d):
        grid = None  # (the grid you set on the copy that stays is the one kept)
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
        e = gridedit.put(d, keep_rel, p["grid"][0], p["grid"][1], was=p.get("was"), why="merged from another copy")
        done["grid"] = [e["bpm"], e["ms"]]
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
            gridedit.reset(d, rel)


def merge(d, src, songs, keep_rel, gone_rel, say=print, measure=None):
    """One pair made one: "" when done, else why not (nothing touched)."""
    by = {s["rel"]: s for s in songs}
    keep, gone = by.get(keep_rel), by.get(gone_rel)
    if not keep or not gone:
        return "That song isn't in your library any more."
    rec, two = twins.load(d), {keep_rel, gone_rel}
    no = [twins.pair_of(*p) for p in rec["no"] if len(p) == 2]
    if not any({q["a"], q["b"]} == two for q in rec["ask"]) and \
            not any({k["rel"], g["rel"]} == two for k, g in _fingerprint(d, songs, set(), no)):
        return "Those two aren't listed as the same song any more."
    keep, gone, why = twins.by_play(d, src, keep, gone, "x")
    if not why:
        return "Neither copy plays through, so both stay."
    p = plan(d, src, keep, gone, measure)
    if isinstance(p, str):
        return p
    if not twins.merge(d, src, keep, gone, say, yes=True):
        return "The other copy couldn't go to the Trash. Both stay."
    done = put(d, keep["rel"], p)
    if done:
        rec = twins.load(d)
        m = next((m for m in reversed(rec["merged"]) if m["gone"] == gone["rel"]), None)
        if m is not None:
            m["dupes"] = done
            twins.save(d, rec)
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


def merge_all(d, src, songs, pairs, sm=None, say=print, measure=None):
    """The pairs the confirm listed ([[keep, gone]]) that are still safe ones, each made one. (merged, skipped:
    [(name, why)])."""
    now = {(g["keep"], g["gone"]): g for g in groups(d, src, songs, sm) if g["where"] == "mac"}
    n, left = 0, []
    for k, g in pairs:
        got = now.get((k, g))
        if not got or not got["safe"]:
            left.append((os.path.basename(g), "it isn't a safe one any more"))
            continue
        said = merge(d, src, songs, k, g, say, measure)
        if said:
            left.append((os.path.basename(g), said))
        else:
            n += 1
    return n, left
