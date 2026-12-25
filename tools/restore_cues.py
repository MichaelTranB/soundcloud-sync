"""One-off (Dec 20): puts back the hot and memory cues the Redo auto cues of Dec 20 00:49 (and the runs after it)
wrote over, where the Undo then left them replaced.

For each song, library and pad any run since --since changed, it takes the value from before the FIRST of those runs
(his) and writes it back only where the library still holds a value one of those runs wrote: a cue set since in
any library stays. The shared cues (cues-state.json) and the song's auto cues (smart-cues.json) go back with them,
so the next run keeps them. It reads cues-history.json and the copies kept in dj-backups (the Undo at 02:40 took
songs out of the history it couldn't put back), each run by its time.

    ~/.local/share/crate-dj/python/bin/python3 tools/restore_cues.py --dry-run     # counts, songs; writes nothing
    ~/.local/share/crate-dj/python/bin/python3 tools/restore_cues.py               # rekordbox closed, the USB in

The real run backs up cues-history.json, cues-state.json and smart-cues.json to dj-backups first (each library is
backed up by cues.apply, as on every run), waits for any run in flight (.dj.lock) and never runs while rekordbox
is open."""
import argparse, glob, json, os, shutil, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import cues  # noqa: E402

SINCE = "2026-12-20 00:49:49"


def load(path):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def merged(paths, since):
    """Every run since then in these histories, one per time (oldest first): its changes (one per song, library and
    pad), shared cues and songs redone as the fullest copy kept them."""
    by = {}
    for path in paths:
        for run in load(path):
            if not isinstance(run, dict) or (run.get("time") or "") < since:
                continue
            m = by.setdefault(run["time"], {"time": run["time"], "changes": [], "truth": {}, "redone": {}, "seen": set()})
            for c in run.get("changes") or []:
                k = (c["rel"], c["place"], c["key"])
                if k not in m["seen"]:
                    m["seen"].add(k)
                    m["changes"].append(c)
            for r, t in (run.get("truth") or {}).items():
                m["truth"].setdefault(r, t)
            for r, w in (run.get("redone") or {}).items():
                m["redone"].setdefault(r, w)
            for r, k in (run.get("nameless") or {}).items():
                m.setdefault("nameless", {}).setdefault(r, k)
            m["alone"] = m.get("alone") or bool(run.get("alone"))
    for m in by.values():
        m.pop("seen")
    return [by[t] for t in sorted(by)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", default=os.path.expanduser("~/soundcloud-sync"))
    ap.add_argument("--src", default=os.path.expanduser("~/Music/SoundCloud Sync"))
    ap.add_argument("--usb", default="/Volumes/Lexar")
    ap.add_argument("--since", default=SINCE)
    ap.add_argument("--history", nargs="*", help="older copies of cues-history.json (default: dj-backups' "
                                                 "before-undo-* and after-undo-* of that day)")
    ap.add_argument("--redo-only", action="store_true", help="only changes a redo made (not the 00:50 recolour)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    day = a.since[:10].replace("-", "")
    extra = a.history if a.history is not None else sorted(
        glob.glob(os.path.join(a.dir, "dj-backups", f"before-undo-{day}-cues-history.json")) +
        glob.glob(os.path.join(a.dir, "dj-backups", "after-undo-*-cues-history.json")))
    live = os.path.join(a.dir, "cues-history.json")
    runs = merged(extra + [live], a.since)
    songs = {c["rel"] for r in runs for c in r["changes"]} | {s for r in runs for s in r["redone"]}
    gone = {r for r in songs if not os.path.exists(os.path.join(a.src, r))}  # (no longer in the library: no deck
    songs -= gone  # holds it, so it could never go back and the run would never finish, the smart cues left redone)
    if gone:
        print(f"left out, no longer in your library: {len(gone)} song{'s' * (len(gone) != 1)}")
    part = cues.chain(runs, songs, every=not a.redo_only)
    redo = {(c["rel"], c["place"], c["key"]) for c in cues.chain(runs, songs)["changes"]}
    print(f"runs since {a.since}: {len(runs)} ({', '.join(r['time'][11:] for r in runs)}); songs: {len(songs)}; "
          f"pads changed: {len(part['changes'])}")
    cues.LABEL = os.path.basename(a.usb.rstrip("/"))
    usb = a.usb if os.path.isdir(a.usb) else ""
    if not usb:
        print(f"{a.usb} isn't in: its libraries are left out")

    got = {}
    real_apply = cues.apply

    def apply(places, usb_, writes, backups, problems, is_open):
        got.update({n: {r: dict(k) for r, k in w.items()} for n, w in writes.items()})
        return set(writes) if a.dry_run else real_apply(places, usb_, writes, backups, problems, is_open)

    cues.apply = apply
    if a.dry_run:  # (the very decisions of the real run, nothing written)
        cues.save = lambda path, data: None
        cues.serato_undo = lambda *x, **k: 0
        out, ok = cues.undo_run(a.dir, a.src, usb, part, None, cues.running)
    else:
        if cues.running():
            sys.exit("rekordbox is open: close it, then run this again")
        import decklock
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for name in ("cues-history.json", "cues-state.json", "smart-cues.json"):
            shutil.copy2(os.path.join(a.dir, name), os.path.join(a.dir, "dj-backups", f"before-restore-{stamp}-{name}"))
        with decklock.held(os.path.join(a.dir, ".dj.lock"), exclusive=True, what="Putting the cues back"):
            out, ok = cues.undo_run(a.dir, a.src, usb, part, None, cues.running)
            if ok:  # (these songs are out of the runs since: the page's Undo won't take them again)
                hist = load(live)
                for run in hist:
                    if (run.get("time") or "") >= a.since and not run.get("undone"):
                        run["changes"] = [c for c in run.get("changes") or [] if c["rel"] not in songs]
                        run["truth"] = {r: t for r, t in (run.get("truth") or {}).items() if r not in songs}
                        run["redone"] = {r: w for r, w in (run.get("redone") or {}).items() if r not in songs}
                        if not run["changes"] and not run["truth"] and not run["redone"]:
                            run["undone"] = time.strftime("%Y-%m-%d %H:%M:%S")
                cues.save(live, hist)
    print(("would put back: " if a.dry_run else "") + out + ("" if ok else " (not all of it: run it again)"))
    total = set()
    for name in sorted(got):
        n = sum(len(k) for k in got[name].values())
        other = sum(1 for r, k in got[name].items() for key in k if (r, name, key) not in redo)
        total |= set(got[name])
        print(f"  {name}: {n} cues on {len(got[name])} songs" + (f" ({other} of them the recolour, no redo)" if other else ""))
    print(f"songs: {len(total)}")
    for rel in sorted(total):
        print("  " + rel + "  [" + ", ".join(f"{n} {sum(1 for _ in got[n].get(rel, {}))}" for n in sorted(got)
                                            if rel in got[n]) + "]")


if __name__ == "__main__":
    main()
