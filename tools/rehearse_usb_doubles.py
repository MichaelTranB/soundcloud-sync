#!/usr/bin/env python3
"""A rehearsal of making a song that is twice on a USB one, on copies: what would merge, what stays and why, every
playlist before and after, whether anything else in the deck libraries changed, and whether Undo puts it all back.

    ~/.local/share/crate-dj/python/bin/python3 -W ignore tools/rehearse_usb_doubles.py /Volumes/STICK WORK

WORK gets a stand-in stick: a copy of each deck library, and a link for each song (none is copied). macOS itself keeps
this program from writing anywhere under /Volumes (sandbox-exec), and the app's own files are never read or written: WORK
has its own. The numbers are printed, everything else (names, lists, reasons) goes to WORK/rehearsal.json."""
import json, os, shutil, sqlite3, struct, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

SONGS = (".mp3", ".m4a", ".flac", ".wav", ".aif", ".aiff")
JAIL = '(version 1)(allow default)(deny file-write* (subpath "/Volumes"))'


def stand_in(real, work):
    """The stand-in stick, new each time."""
    top = os.path.join(work, "vol")
    for d in (top, os.path.join(work, "app")):
        if os.path.exists(d):
            os.rename(d, f"{d} before {time.strftime('%H%M%S')}")
    usb = os.path.join(top, os.path.basename(real.rstrip("/")))
    for part in ("PIONEER/rekordbox", "Engine Library/Database2", "_Serato_"):
        if os.path.isdir(os.path.join(real, part)):
            shutil.copytree(os.path.join(real, part), os.path.join(usb, part),
                            ignore=shutil.ignore_patterns("._*", "OverviewData"))
    if os.path.isdir(os.path.join(real, "PIONEER", "USBANLZ")):
        os.symlink(os.path.join(real, "PIONEER", "USBANLZ"), os.path.join(usb, "PIONEER", "USBANLZ"))
    for r, ds, fs in os.walk(real):
        ds[:] = [d for d in ds if not d.startswith(".") and d not in ("PIONEER", "Engine Library", "_Serato_")]
        for f in fs:
            if f.lower().endswith(SONGS) and not f.startswith("."):
                to = os.path.join(usb, os.path.relpath(r, real), f)
                os.makedirs(os.path.dirname(to), exist_ok=True)
                os.symlink(os.path.join(r, f), to)
    return os.path.normpath(usb)


def everything(usb):
    """Each library read plainly, by none of the code that merges: {"lists": {library: {list: [song, ...]}},
    "rows": {library: {table: [row, ...]}}}."""
    import engine
    import rekordbox_pdb as pdb
    import rekordbox_usb as rbu
    import serato
    from sqlalchemy import text
    lists, rows, names = {}, {}, {}
    f = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    if os.path.isfile(f):
        db = rbu.opened(f)
        try:
            run = lambda sql: [tuple(r) for r in db.session.execute(text(sql)).fetchall()]
            path = dict(run("SELECT content_id, path FROM content"))
            got = {}
            for i, c in run("SELECT playlist_id, content_id FROM playlist_content ORDER BY playlist_id, sequenceNo"):
                got.setdefault(str(i), []).append(path.get(c, f"#{c}"))
            lists["rekordbox"], names["rekordbox"] = got, {str(i): n for i, n in run("SELECT playlist_id, name FROM playlist")}
            rows["rekordbox"] = {t: [dict(r._mapping) for r in db.session.execute(text(f'SELECT * FROM "{t}"')).fetchall()]
                                 for (t,) in run("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            db.close()
    f = os.path.join(usb, "PIONEER", "rekordbox", "export.pdb")
    if os.path.isfile(f):
        with open(f, "rb") as h:
            p = pdb.Pdb(h.read())
        path = {t: q for _, _, _, t, q in pdb.tracks(p)}
        lists["rekordbox (older)"] = {str(i): [path.get(r[1], f"#{r[1]}") for r in sorted(rs)] for i, rs in pdb.entries(p).items()}
        rows["rekordbox (older)"] = {"songs": [{"id": t, "path": q} for t, q in path.items()], "played": [
            dict(zip(("track", "list", "place"), struct.unpack_from("<3I", p.d, at))) for _, _, at in p.rows(12)]}
    f = os.path.join(usb, "Engine Library", "Database2", "m.db")
    if os.path.isfile(f):
        con = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            path = {r[0]: r[1] for r in con.execute("SELECT id, path FROM Track")}
            ents = {}
            for e, l, t, n in con.execute("SELECT id, listId, trackId, nextEntityId FROM PlaylistEntity"):
                ents.setdefault(l, {})[e] = (n, t)
            up = os.path.join(usb, "Engine Library")
            whole = lambda q: os.path.normpath(os.path.join(up, q))[len(usb):] if q else ""
            lists["Engine DJ"] = {str(l): [whole(path.get(es[e][1])) or f"#{es[e][1]}" for e in engine.chain(
                [(e, n) for e, (n, _) in es.items()])] for l, es in ents.items()}
            names["Engine DJ"] = {str(i): n for i, n in con.execute("SELECT id, title FROM Playlist")}
            rows["Engine DJ"] = {t: [dict(r) for r in con.execute(f'SELECT * FROM "{t}"')] for (t,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        finally:
            con.close()
    lists["Serato"], rows["Serato"] = {}, {"files": []}
    for r, _, fs in os.walk(os.path.join(usb, "_Serato_")):
        for n in fs:
            with open(os.path.join(r, n), "rb") as h:
                d = h.read()
            if n.endswith(".crate"):
                lists["Serato"][os.path.relpath(os.path.join(r, n), usb)] = ["/" + q.lstrip("/") for q in serato_songs(d)]
            else:
                rows["Serato"]["files"].append({"id": os.path.relpath(os.path.join(r, n), usb), "is": hash(d)})
    return {"lists": lists, "rows": rows, "names": names}


def serato_songs(d):
    """The song lines of a .crate file, in order (otrk > ptrk, UTF-16)."""
    out, at = [], 0
    while at + 8 <= len(d):
        tag, n = d[at:at + 4], struct.unpack(">I", d[at + 4:at + 8])[0]
        if tag == b"otrk" and d[at + 8:at + 12] == b"ptrk":
            out.append(d[at + 16:at + 8 + n].decode("utf-16-be"))
        at += 8 + n
    return out


def in_order(was, now, to):
    """now is was with each older copy's place given to the copy that stays; a song that was in the list as both
    copies stands once, in one of its places."""
    at = iter(to.get(s, s) for s in was)
    return all(s in at for s in now)


def plain_rows(all_):
    """Every row, for telling two states apart. Engine DJ numbers a row that comes back anew: its songs by their path,
    without that number and the time of the change (its lists are compared by themselves)."""
    out = {lib: {t: sorted(map(repr, r)) for t, r in ts.items()} for lib, ts in all_["rows"].items()}
    eng = all_["rows"].get("Engine DJ")
    if eng:
        path = {r["id"]: r["path"] for r in eng["Track"]}
        own = lambda r: r["originTrackId"] == r["id"]
        out["Engine DJ"].update(
            Track=sorted(repr({k: own(r) if k == "originTrackId" else v for k, v in r.items()
                               if k not in ("id", "lastEditTime")}) for r in eng["Track"]),
            PerformanceData=sorted(repr(r | {"trackId": path.get(r["trackId"])}) for r in eng["PerformanceData"]))
        for t in ("PlaylistEntity", "sqlite_sequence"):
            out["Engine DJ"].pop(t, None)
    return out


def compared(was, now, moves):
    """What isn't as it should be after these moves ([] when all is), and the playlists that got shorter."""
    import usb_dedupe as ud
    to, wrong, shorter, count = {ud.low(e): ud.low(k) for e, k in moves}, [], [], 0
    while any(k in to for k in to.values()):
        to = {e: to.get(k, k) for e, k in to.items()}
    for lib, ls in was["lists"].items():
        for i, o in ls.items():
            count += 1
            a, b = list(map(ud.low, o)), list(map(ud.low, now["lists"][lib].get(i, [])))
            if not in_order(a, b, to):
                wrong.append(f"{lib}: list {i} isn't in the right order")
            if len(b) != len(a):
                both = sum(1 for s in a if s in to and to[s] in a) + sum(
                    n - 1 for n in Counter(to[s] for s in a if s in to and to[s] not in a).values())
                shorter.append([lib, was["names"].get(lib, {}).get(i, i), len(a), len(b)])
                if len(a) - len(b) != both:
                    wrong.append(f"{lib}: list {i} lost a song")
            if set(to.get(s, s) for s in a) != set(b):
                wrong.append(f"{lib}: list {i} has other songs than before")
        if set(now["lists"][lib]) != set(ls):
            wrong.append(f"{lib}: a list came or went")
    changed = Counter()
    for lib, ts in was["rows"].items():
        songs = ts.get("content") or ts.get("Track") or ts.get("songs") or []
        ids = {}
        for r in songs:
            p = r.get("path") or ""
            ids[r.get("content_id", r.get("id"))] = ud.low(p[2:] if p.startswith("../") else p)
        mine = {i for i, p in ids.items() if p in to or p in set(to.values())}
        for t, a in ts.items():
            b = now["rows"][lib].get(t, [])
            x, y = Counter(map(repr, a)), Counter(map(repr, b))
            for side, rs, other in (("gone or changed", a, y), ("new or changed", b, x)):
                for r in rs:
                    if repr(r) in other:
                        continue
                    changed[f"{lib}: {t}: {side}"] += 1
                    about = next((r[c] for c in ("content_id", "trackId", "track") if c in r),
                                 r.get("id") if t in ("Track", "songs") else None)
                    if t in ("playlist_content", "PlaylistEntity"):
                        continue  # (their order is what was compared above)
                    if about not in mine:
                        wrong.append(f"{lib}: {t}: a row of no merged song is {side}")
    return {"wrong": sorted(set(wrong)), "lists": count, "shorter": shorter, "rows": dict(changed)}


def main(real, work):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, here)
    import place, samesound, swap, usb_dedupe, usb_twins, usbsongs  # noqa: E401
    import rekordbox_usb
    app, usb = os.path.join(work, "app"), stand_in(real, work)
    os.makedirs(app)
    os.environ["VOLUMES"] = os.path.join(work, "vol")
    with open(os.path.join(app, "usb.txt"), "w") as f:
        f.write(os.path.basename(usb) + "\n")
    # (it is a folder, not a stick, and nobody's DJ app has it open)
    usb_twins.may = lambda *a: True
    usb_dedupe.open_now = lambda: ""
    rekordbox_usb.running = lambda: False
    crate, took, say = place.folder(usb, app), {}, {}
    songs = sorted(os.path.join(r, f) for r, _, fs in os.walk(usb) for f in fs if f.lower().endswith(SONGS))
    first = everything(usb)
    on = {usb_dedupe.low(p[3:] if p.startswith("../") else p) for r in (first["rows"].get("rekordbox", {}).get("content"),
          first["rows"].get("rekordbox (older)", {}).get("songs"), first["rows"].get("Engine DJ", {}).get("Track"))
          for p in (x["path"] or "" for x in r or [])} | {usb_dedupe.low(s) for o in first["lists"]["Serato"].values() for s in o}
    listed = lambda p: usb_dedupe.low(p[len(usb):]) in on
    inside = lambda p: p.startswith(crate + "/")

    t = time.time()
    by, sounds = {}, {}
    with ThreadPoolExecutor(4) as pool:
        for p, k in zip(songs, pool.map(samesound.like, songs)):
            if k:
                by.setdefault(k, []).append(p)
        near = [p for g in by.values() if len(g) > 1 for p in g]
        for p, got in zip(near, pool.map(samesound.prints, near)):
            if got:
                sounds.setdefault(got[0], []).append(p)
    sets = sorted(sorted(g) for g in sounds.values() if len(g) > 1)
    took["reading sounds"] = round(time.time() - t)

    # A: the health check's own step, by itself
    his = [g for g in ([p for p in g if not inside(p)] for g in sets) if len(g) > 1 and any(map(listed, g))]
    t = time.time()
    a = usb_dedupe.merge(app, usb, his)
    took["A"] = round(time.time() - t, 1)
    second = everything(usb)
    cut = lambda pairs: [(e[len(usb):], k[len(usb):]) for e, k in pairs]
    say["A"] = {"sets": len(his), "files": sum(map(len, his)), "merged": len(a["done"]), "left": Counter(w for _, w in a["unsure"]),
                "why": a["why"], **compared(first, second, cut(a["done"]))}

    # B: found by the check, made one by the button
    t = time.time()
    while True:
        rec = usb_twins.find(app, usb, crate, [p for p in songs if os.path.isfile(p)], listed, sets, swap.ffmpeg())
        if not rec.get("todo"):
            break
    took["B, listening"] = round(time.time() - t)
    pairs = {p["extra"]: p for p in rec["pairs"]}
    t = time.time()
    b = usb_twins.merge(app, usb)
    took["B, merging"] = round(time.time() - t, 1)
    third = everything(usb)
    went = [(e, p["keeper"]) for e, p in pairs.items() if not os.path.lexists(usb + e)]
    say["B"] = {"offered": len(pairs), "of The Crate's songs": len({p["keeper"] for p in pairs.values()}),
                "how": Counter(p["how"] for p in pairs.values()), "merged": b["n"], "why": b["why"],
                "left when found": Counter(p["why"] for p in rec["left"]), "left when merged": Counter(w for _, w in b["left"]),
                "same name, other sound": sum(1 for got in rec["proofs"].values() if got[1] < usb_twins.SAME),
                **compared(second, third, went)}

    t = time.time()
    u = usb_twins.undo(app, usb)
    took["Undo"] = round(time.time() - t, 1)
    fourth = everything(usb)
    same, back = plain_rows(second), plain_rows(fourth)
    say["Undo"] = {"put back": u["n"], "why": u["why"], "every playlist as before": second["lists"] == fourth["lists"],
                   "tables not as before": [f"{lib}: {t}" for lib in same for t in same[lib] if same[lib][t] != back[lib].get(t)],
                   "songs missing": sum(1 for e in pairs if not os.path.lexists(usb + e))}
    say["seconds"] = took
    with open(os.path.join(work, "rehearsal.json"), "w") as f:
        json.dump(say | {"left": [[p["name"], p["why"]] for p in rec["left"]], "merged B": went, "merged A": cut(a["done"]),
                         "unsure A": [[p[len(usb):], w] for p, w in a["unsure"]], "lists": {
                             lib: [[first["names"].get(lib, {}).get(i, i), len(o), len(second["lists"][lib].get(i, [])),
                                    len(third["lists"][lib].get(i, []))] for i, o in ls.items()]
                             for lib, ls in first["lists"].items()}}, f, ensure_ascii=False, indent=1)
    for part in say.values():
        if isinstance(part, dict) and "shorter" in part:  # (their names are the person's own: in the file only)
            part["shorter"] = Counter(f"{lib}, {was - now} fewer" for lib, _, was, now in part["shorter"])
    print(json.dumps(say, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    if not os.environ.get("REHEARSAL_JAILED"):  # (from here on /Volumes can't be written, by it or what it starts)
        os.environ["REHEARSAL_JAILED"] = "1"
        os.execv("/usr/bin/sandbox-exec", ["sandbox-exec", "-p", JAIL, sys.executable, "-W", "ignore", *sys.argv])
    main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
