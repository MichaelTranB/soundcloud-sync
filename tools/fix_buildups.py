"""One-off (Dec 20): every auto Drop on its 8-bar line and every auto Build-up 8 (or 16) bars before it, on the decks too.

Michael: "it makes no sense to do build up 1 3 bars before drop 1". Songs cued before the Dec 17 8-bar rule and the
Dec 19 Build-up rule kept Build-ups 3, 4, 6 or 7 bars before their Drops, and a song on a deck is never worked out
again (smartedit.on_deck). A Drop The Crate put off the 8-bar lines (a fake drop's real hit, "Let's Get It
Started"'s Drop 2 on 39.1) first goes on its line (41.1: the nearer, or the one the waveform's bass steps up on),
where it was kept as its Drop Hit when a pad is free. This moves each such Build-up The Crate put, still exactly as it put it, to 8 bars before
its Drop's line (16 when it sat nearer 16; the line before a Drop hit 1 to 3 bars late), with its bar in the name
("Build-up 1 (17.1)"), in rekordbox, the Prime 4's Engine library and the USB's rekordbox library, the shared cues
and smart-cues.json. Never a song of his: one with a point changed on the page (smartedit.his), on a deck
(cues.smart_lock), or a cue of his own anywhere but on bar 1.1 (smartedit.none_own); nor a cue a library holds
other than as The Crate put it (cues.undo_run writes only where it still is). FORCE: cues he named. A library
not here now (the USB out) takes the move at its next run, as a move on the page (cues.smart_edit: "was").

    ~/.local/share/crate-dj/python/bin/python3 tools/fix_buildups.py --dry-run     # counts, examples; writes nothing
    ~/.local/share/crate-dj/python/bin/python3 tools/fix_buildups.py               # rekordbox closed, the USB in

The real run backs up cues-history.json, cues-state.json and smart-cues.json to dj-backups first (each library is
backed up by cues.apply, as on every run), waits for any run in flight (.dj.lock), never runs while rekordbox is
open, and adds itself to cues-history.json so the page's Undo takes it back."""
import argparse, copy, json, os, shutil, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import cues  # noqa: E402
import smartedit  # noqa: E402

UPS = (8, 16)
LINE = 0.25  # (bars: a cue nearer than this to the new spot takes it, smartcues.LINE)
FORCE = {"Levity - Let's Get It Started (Levity x Crankdat Remix).mp3": {"Build-up 1"}}  # (Michael, Dec 20: pad B
# on 17.1, 8 bars before Drop 1 on 25.1, even when the song counts as his)


def head(label):
    return str(label or "").split(" ")[0]


def touched(song, own=(), lock=()):
    """The song is his: a point changed on the page or a deck, or a cue of his own other than one on bar 1.1."""
    return bool(lock) or any(smartedit.his(song, p) for p in smartedit.ids(song)) or \
        not smartedit.none_own(list(own), song.get("points") or [], song.get("down"), song.get("bar"))


def plan(song, own=(), lock=(), force=(), sound=None, room=0):
    """The moves for one song, in song order: [{"id", "label", "kind": "Drop" | "Build-up" | "Hit", "s" (now; None
    for a new Hit), "to" (seconds), "bars" (a Build-up's gap now, a Drop's bars off its line), "gap" (8 or 16, a
    Build-up's)}]. First each Drop off the 8-bar lines goes on its line (smartcues.drop_line: the nearer, or the one
    the bass steps up on; sound: points()'s {"bass", "bass0"}), and where it was stays as its Drop Hit when that's
    1 to 3 bars from the line and a pad is free (room: the free hot pads; it goes on one at the next sync, a
    refill); then each Build-up goes 8 (or 16) bars before its Drop's line. Only the cues The Crate put
    (smartedit.placed) and still as it put them, in an untouched song (touched()), plus the ones named in force
    (labels). own: his own cues on the decks (seconds); lock: point ids a deck shows he changed (cues.smart_lock)."""
    import smartcues
    size = float(song.get("bar") or 0)
    pts = smartedit.ids(song)
    if size <= 0 or not pts or not smartedit.on_deck(song) or song.get("off") or song.get("old"):
        return []
    his = touched(song, own, lock)
    if his and not force:
        return []
    first = smartedit.down(song)
    while first - size >= -0.02:
        first -= size
    x = lambda s: (s - first) / size  # noqa: E731 (0 = 1.1)
    bass = smartcues.curve(sound or {}, first, size)
    mine = smartedit.placed(song)
    ours = lambda p: p["id"] in mine and not smartedit.his(song, p) and p["id"] not in set(lock) and (  # noqa: E731
        not his or p["label"] in force)
    drops = sorted((p for p in pts if head(p["label"]) == "Drop" and not p["label"].endswith("Hit")), key=lambda p: p["s"])
    res = [round(x(d["s"])) % 8 for d in drops if abs(x(d["s"]) - round(x(d["s"]))) < 0.1]
    off = 4 if res and res.count(4) > res.count(0) and res.count(4) * 2 > len(res) else 0
    at = {p["id"]: x(p["s"]) for p in pts}  # (each point's bar once moved)
    taken = lambda k, but: any(abs(k - v) < LINE for i, v in at.items() if i != but) or \
        any(abs(k - x(float(t))) < LINE for t in own)  # noqa: E731
    hits = {p["label"][:-4] for p in pts if p["label"].endswith(" Hit")}
    out, used = [], {p["id"] for p in pts}
    lines = {}  # (each Drop's line, in bars, for its Build-up)
    for d in drops:
        b = x(d["s"])
        on = smartcues.drop_line(b, off, bass)
        r = (b - off) % 8
        late = b - r if 0.9 < r < 3.1 else b  # (not moved: the line before a late hit, as before)
        if abs(b - on) < 0.05:
            lines[d["id"]] = round(b)
            continue
        if not (ours(d) or d["id"] not in mine and not smartedit.his(song, d) and d["id"] not in set(lock) and not his) \
                or taken(on, d["id"]):  # (one on no deck, "noroom", moves too: only smart-cues.json has it)
            lines[d["id"]] = late
            continue
        at[d["id"]] = on
        lines[d["id"]] = on
        out.append({"id": d["id"], "label": d["label"], "kind": "Drop", "s": d["s"], "to": round(first + on * size, 3),
                    "bars": round(b - on, 2)})
        name = d["label"] if " " in d["label"] else "Drop 1"
        if 0.9 < abs(b - on) < 3.1 and name not in hits and d["label"] not in hits:
            if room > 0:  # (where the bass really hits: a Drop Hit, on a free pad only; none free, only the Drop)
                n = 0
                while str(n) in used:
                    n += 1
                used.add(str(n))
                room -= 1
                at[str(n)] = b
                out.append({"id": str(n), "label": name + " Hit", "kind": "Hit", "s": None, "to": d["s"],
                            "bars": round(b - on, 2)})
            else:
                out[-1]["nohit"] = True
    ends = sorted(lines.values())
    for p in sorted(pts, key=lambda p: p["s"]):
        if head(p["label"]) != "Build-up" or not ours(p):
            continue
        b = at[p["id"]]
        dl = next((y for y in ends if y > b + 0.01), None)
        if dl is None:
            continue
        gap = dl - b
        if any(abs(gap - g) < 0.1 for g in UPS):
            continue
        before = max((y for y in ends if y < dl - 0.01), default=None)
        floor = max(0.5, before + 0.5 if before is not None else 0.5)
        for g in sorted(UPS, key=lambda g: abs(gap - g)):
            k = dl - g
            if k >= floor - 1e-6 and not taken(k, p["id"]):
                at[p["id"]] = k
                out.append({"id": p["id"], "label": p["label"], "kind": "Build-up", "s": p["s"],
                            "to": round(first + k * size, 3), "bars": round(gap, 2), "gap": g})
                break
    return sorted(out, key=lambda m: m["to"])


def moved_song(song, moves):
    """The song with these moves made: each point on its new time, where it was kept in "was" (smart_marks finds
    the old cue by it), and, for a song from before "re", "moved" at its "rev" (a work-out's move, not his). A new
    Drop Hit waits for a free pad at the next sync ("fill", cues.smart_refill)."""
    new = copy.deepcopy(song)
    by = {m["id"]: m for m in moves}
    for p in new.get("points") or []:
        m = by.get(p.get("id"))
        if m is not None:
            p["was"] = list(p.get("was") or []) + [[p["s"], smartedit.shown(song, p)]]
            p["s"] = m["to"]
    add = [m for m in moves if m.get("kind") == "Hit"]
    for m in add:
        new.setdefault("points", []).append({"id": m["id"], "label": m["label"], "s": m["to"]})
    if add:
        new["points"].sort(key=lambda p: p["s"])
        new["fill"] = [m["id"] for m in add]
        new.pop("filled", None)
    if "re" not in new:
        new["moved"] = int(new.get("rev") or 0)
    return new


def fixes(rel, song, new, moves, kind, cues_, named=None):
    """{key: (cue there now, cue it gets)} on one library for these moves (a memory cue moved is another key: the
    old one comes off, None, and the new one goes on unless a cue of his is there)."""
    ids = {m["id"] for m in moves}
    pts = {p["id"]: p for p in smartedit.ids(new)}
    olds = {p["id"]: p for p in smartedit.ids(song)}
    out = {}
    for key, pid in cues.smart_ours(song, kind, rel, cues_, named).items():
        if pid not in ids:
            continue
        v = cues_[key]
        want = cues.smart_want(new, pts[pid], kind, key, rel, new.get("lead", 0))
        if want is None:
            continue
        if cues.smart_recolored(song, olds[pid], kind, key, rel, v):
            want = dict(want, color=v["color"])  # (a colour of his stays)
        if key.startswith("mem:"):
            to = f"mem:{want['ms']}"
            if cues_.get(to):
                continue
            out[key] = (v, None)
            out[to] = (None, want)
        else:
            out[key] = (v, want)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", default=os.path.expanduser("~/soundcloud-sync"))
    ap.add_argument("--src", default=os.path.expanduser("~/Music/SoundCloud Sync"))
    ap.add_argument("--usb", default="/Volumes/Lexar")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--show", type=int, default=5, help="examples to print")
    a = ap.parse_args()
    data = smartedit.load(a.dir)
    songs = data.get("songs") or {}
    seen = cues.load(os.path.join(a.dir, "cues-seen.json"), {})
    own0 = lambda rel: [float(c[0]) for c in seen.get(rel) or [] if isinstance(c, list) and c and  # noqa: E731
                        isinstance(c[0], (int, float))]
    first = {rel: plan(s, own0(rel), (), FORCE.get(rel, set())) for rel, s in songs.items() if isinstance(s, dict)}
    first = {rel: m for rel, m in first.items() if m}
    held = sum(1 for rel, s in songs.items() if isinstance(s, dict) and smartedit.on_deck(s) and
               len(seen.get(rel) or []) == 1 and smartedit.none_own(own0(rel), s.get("points") or [], s.get("down"),
                                                                    s.get("bar")))
    kinds = lambda ms, k: sum(1 for m in ms if m.get("kind") == k)  # noqa: E731
    print(f"songs with an auto Drop off its 8-bar line or Build-up not 8 or 16 bars before its Drop: {len(first)}; "
          f"Drops to move: {sum(kinds(m, 'Drop') for m in first.values())}, Build-ups to move: "
          f"{sum(kinds(m, 'Build-up') for m in first.values())} (from smart-cues.json and the cues last seen, the "
          f"nearer line; {held} songs on a deck whose only cue of yours is on 1.1 count as untouched)")
    cues.LABEL = os.path.basename(a.usb.rstrip("/"))
    usb = a.usb if os.path.isdir(a.usb) else ""
    if not usb:
        print(f"{a.usb} isn't in: the Prime 4's and the USB's libraries are left out")
    if not first:
        return
    if not a.dry_run and cues.running():
        sys.exit("rekordbox is open: close it, then run this again")
    rels = sorted(first)
    import cuelearn, smartcues
    pssi = cuelearn.pssi_of(a.src, [r for r in rels if kinds(first[r], "Drop")])
    grid = smartcues.grids(a.dir)

    def sound(rel):  # (the waveform's bass, for the line each Drop off them belongs on: smartcues.drop_line)
        if not kinds(first[rel], "Drop"):
            return None
        path = os.path.join(a.src, rel)
        try:
            got = smartcues.analyse(path, pssi.get(rel), **smartcues.on(grid.get(rel), path))
        except Exception:
            return None
        if not len(got["F"]) or not len(got["at"]):
            return None
        return {"bass": [float(v) for v in got["F"][:, 1]], "bass0": float(got["at"][0])}
    problems = []
    places, closers, _ = cues.gather(a.src, usb, rels, None, cues.running, problems, dir=a.dir, budget=0)
    state = cues.load(os.path.join(a.dir, "cues-state.json"), {"tracks": {}})
    run = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "usb": cues.LABEL if usb else "", "changes": [], "truth": {},
           "redone": {}, "fix": "buildups"}
    undo = {"changes": [], "truth": {}, "redone": {}}  # (what cues.undo_run writes now: each "old" where "new" is)
    final, by_place = {}, {}
    try:
        for rel in rels:
            song = songs[rel]
            truth = dict((state["tracks"].get(rel) or {}).get("truth") or {})
            own = cues.smart_own(rel, song, places, truth)
            lock = cues.smart_lock(rel, song, places, truth) or set()
            room = sum(1 for k in (f"hot:{c}" for c in cues.LETTERS) if not truth.get(k))
            moves = plan(song, own, lock, FORCE.get(rel, set()), sound(rel), room)
            if not moves:
                continue
            new = moved_song(song, moves)
            final[rel] = (moves, new)
            named = cues.smart_named(rel, places, truth)
            if truth:
                got = fixes(rel, song, new, moves, "mac", truth)
                if got:
                    after = dict(truth)
                    for key, (_, want) in got.items():
                        if want is None:
                            after.pop(key, None)
                        else:
                            after[key] = cues.clean(want)
                    undo["truth"][rel] = after
                    run["truth"][rel] = truth
            for p in places:  # (Serato's tags: its next run takes the move, cues.smart_edit)
                if p.kind == "serato" or p.name.startswith("serato@"):
                    continue
                apart = p.kind == "engine" and rel in getattr(p, "mp3", {})
                have = p.mp3[rel]["cues"] if apart else p.cues(rel)
                if not have:
                    continue
                for key, (now, want) in fixes(rel, song, new, moves, p.kind, have,
                                              named if p.kind == "usbanlz" else None).items():
                    undo["changes"].append({"rel": rel, "place": p.name, "key": key, "old": want, "new": now,
                                            "redo": True})
                    run["changes"].append({"rel": rel, "place": p.name, "key": key, "old": now, "new": want})
                    by_place[p.name] = by_place.get(p.name, 0) + 1
            run["redone"][rel] = song
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = sum(len(m) for m, _ in final.values())
    dn, un, hn = (sum(kinds(m, k) for m, _ in final.values()) for k in ("Drop", "Build-up", "Hit"))
    nh = sum(1 for m, _ in final.values() for x in m if x.get("nohit"))
    print(f"after reading the libraries (and the waveforms): {len(final)} songs, {dn} Drops onto their line, {un} "
          f"Build-ups, {hn} Drop Hits for a free pad at the next sync ({nh} with no free pad: only the Drop); library cues to change: "
          + (", ".join(f"{k} {v}" for k, v in sorted(by_place.items())) or "none") +
          f"; shared cues of {len(undo['truth'])} songs" + (f"; {problems[0]}" if problems else ""))
    for rel in sorted(final)[:a.show]:
        moves, new = final[rel]
        song = songs[rel]
        pts = {p["id"]: p for p in smartedit.ids(new)}
        print("  " + rel)
        for m in moves:
            if m["kind"] == "Hit":
                print(f"    + {smartedit.shown(new, pts[m['id']])}  (where the bass hits, on a free pad)")
                continue
            was = smartedit.shown(song, next(p for p in smartedit.ids(song) if p["id"] == m["id"]))
            why = f"{m['bars']:g} bars off its line" if m["kind"] == "Drop" else \
                f"{m['bars']:g} bars before its Drop -> {m['gap']}"
            print(f"    {was} -> {smartedit.shown(new, pts[m['id']])}  ({why})")
    if a.dry_run:
        return
    import decklock
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for name in ("cues-history.json", "cues-state.json", "smart-cues.json"):
        shutil.copy2(os.path.join(a.dir, name), os.path.join(a.dir, "dj-backups", f"before-buildups-{stamp}-{name}"))
    with decklock.held(os.path.join(a.dir, ".dj.lock"), exclusive=True, what="Moving the Build-ups"):
        if cues.running():
            sys.exit("rekordbox is open: close it, then run this again")
        out, ok = cues.undo_run(a.dir, a.src, usb, undo, None, cues.running)
        print(out + ("" if ok else " (not all of it: run it again with every library there)"))
        if not ok:
            return
        data = smartedit.load(a.dir)
        for rel, (moves, new) in final.items():
            if rel in data["songs"]:
                data["songs"][rel] = new
        cues.save(os.path.join(a.dir, "smart-cues.json"), data)
        path = os.path.join(a.dir, "cues-history.json")
        hist = cues.load(path, [])
        hist.append(run)  # (the page's Undo takes it back: each cue as it was, the song's auto cues too)
        cues.save(path, hist)
    print(f"moved {dn} Drops and {un} Build-ups in {len(final)} songs; {hn} Drop Hits go on at the next sync")


if __name__ == "__main__":
    main()
