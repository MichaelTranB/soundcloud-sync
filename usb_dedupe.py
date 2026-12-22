"""The same recording twice on a USB (two files byte for byte the same, as a rekordbox export can leave: "1405 -
Song.mp3" and "1665 - Song.mp3"): one file stays, every deck library on the USB points at it, the other goes to the
USB's Trash. Any USB, any user: only what is on the stick is read.

  which    the copy with the cues stays (his cues always win), else the one in more playlists, else the one a
           library lists, else the shorter path. Two copies with different cues: nothing is touched, it is listed;
  follows  rekordbox's newer library (exportLibrary.db), the older one (export.pdb), Engine DJ (m.db) and Serato
           (its crates and database V2): every playlist place, tag, play and history the other copy had passes to
           the one that stays (never twice in one list), then its row goes. Each library is copied aside first;
           anything that doesn't read back right puts every one back and both files stay;
  when     only while rekordbox and Engine DJ are closed (health.py's may(): the same rule as layout.arrange's held
           list), under the decks' lock.

Run from health.py (section 5) in the analyser's Python."""
import json, os, shutil, sqlite3, struct, subprocess, time, unicodedata

import decklock
import rekordbox_pdb as pdb

SAVED = "usb-dedupe-saved"


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def open_now():
    """Why no library may be written now ("" when it may)."""
    import rekordbox_usb
    if rekordbox_usb.running():
        return "rekordbox is open"
    if subprocess.run(["pgrep", "-x", "Engine DJ"], capture_output=True).returncode == 0:
        return "Engine DJ is open"
    return ""


def files(usb):
    return (os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db"),
            os.path.join(usb, "PIONEER", "rekordbox", "export.pdb"),
            os.path.join(usb, "Engine Library", "Database2", "m.db"), os.path.join(usb, "_Serato_"))


def anlz_cues(usb, anlz):
    import cues
    out = set()
    for part in ("DAT", "EXT"):
        try:
            with open(usb + anlz[:-3] + part, "rb") as f:
                got = cues.anlz_cues(f.read())
        except (OSError, ValueError, struct.error, IndexError, KeyError):
            continue
        out |= {(k, repr(v)) for k, v in got.items()} if isinstance(got, dict) else {(k, "") for k in got}
    return out


def choose(info):
    """The copy that stays, or None when it isn't sure (two copies with different cues)."""
    cued = [p for p, i in info.items() if i["cues"]]
    if len({frozenset(info[p]["cues"]) for p in cued}) > 1:
        return None
    return sorted(info, key=lambda p: (p not in cued, -info[p]["lists"], not info[p]["row"], len(p), p))[0]


# ---- rekordbox's newer library ----

def rb_read(run):
    rows = {nfc(p): (c, a or "") for c, p, a in run("SELECT content_id, path, analysisDataFilePath FROM content") if p}
    lists = {}
    for c, n in run("SELECT content_id, count(*) FROM playlist_content GROUP BY content_id"):
        lists[c] = n
    cue = {}
    for r in run("SELECT * FROM cue"):
        r = dict(r._mapping)
        cue.setdefault(r.get("content_id"), set()).add(("cue", repr(sorted((k, v) for k, v in r.items() if k not in (
            "cue_id", "content_id", "created_at", "updated_at", "rb_local_usn", "usn")))))
    return rows, lists, cue


def rb_merge(run, k, e):
    """Row e's places pass to row k, then row e goes (as rekordbox_usb.one does for The Crate's own twins)."""
    hit = {r[0] for r in run("SELECT playlist_id FROM playlist_content WHERE content_id = :e", e=e)}
    run("UPDATE playlist_content SET content_id = :k WHERE content_id = :e AND playlist_id NOT IN "
        "(SELECT playlist_id FROM playlist_content WHERE content_id = :k)", k=k, e=e)
    run("UPDATE myTag_content SET content_id = :k WHERE content_id = :e AND myTag_id NOT IN "
        "(SELECT myTag_id FROM myTag_content WHERE content_id = :k)", k=k, e=e)
    run("UPDATE OR IGNORE history_content SET content_id = :k WHERE content_id = :e", k=k, e=e)
    for col in ("rating", "color_id"):
        run(f"UPDATE content SET {col} = (SELECT {col} FROM content WHERE content_id = :e) WHERE content_id = :k "
            f"AND coalesce({col}, 0) = 0", k=k, e=e)
    for table in ("playlist_content", "myTag_content", "history_content", "cue", "djay_content", "content"):
        try:
            run(f"DELETE FROM {table} WHERE content_id = :e", e=e)
        except Exception:
            if table in ("playlist_content", "cue", "content"):
                raise
    run("DELETE FROM recommendedLike WHERE content_id_1 = :e OR content_id_2 = :e", e=e)
    for pid in hit:  # (the places close up: 1, 2, 3 ...)
        ids = [r[0] for r in run("SELECT content_id FROM playlist_content WHERE playlist_id = :p ORDER BY sequenceNo",
                                 p=pid)]
        for j, c in enumerate(ids, 1):
            run("UPDATE playlist_content SET sequenceNo = :s WHERE playlist_id = :p AND content_id = :c", s=j, p=pid,
                c=c)


# ---- rekordbox's older library ----

def pdb_merge(data, moves):
    """export.pdb's bytes with each extra track's list places given to the one that stays, then its row off.
    moves: {extra track id: keeper track id}."""
    p = pdb.Pdb(data)
    for pl, rows in pdb.entries(p).items():
        rows = sorted(rows)
        n, kept = 0, set()
        for pos, t, pg, i, at in rows:
            to = moves.get(t, t)
            if to in kept:
                p.drop(pg, i)  # (the copy that stays is in this list already)
                continue
            kept.add(to)
            n += 1
            if (n, to) != (pos, t):
                p.rewrite(pg, i, at, struct.pack("<3I", n, to, pl))
    for pg, i, _, t, _ in list(pdb.tracks(p)):
        if t in moves:
            p.drop(pg, i)
    return p.done()


def pdb_lists(data):
    p = pdb.Pdb(data)
    return {t: path for _, _, _, t, path in pdb.tracks(p)}, \
        {pl: [t for _, t, _, _, _ in sorted(rows)] for pl, rows in pdb.entries(p).items()}


def pdb_check(old, new, moves):
    """Every other track as it was; each list the same songs, the extras' places with their keepers, once."""
    (t0, l0), (t1, l1) = pdb_lists(old), pdb_lists(new)
    if t1 != {t: p for t, p in t0.items() if t not in moves}:
        raise pdb.Bad("export.pdb's tracks didn't read back as expected")
    want = {}
    for pl, ts in l0.items():
        seen = []
        for t in ts:
            t = moves.get(t, t)
            t in seen or seen.append(t)
        want[pl] = seen
    if {pl: ts for pl, ts in l1.items() if ts} != {pl: ts for pl, ts in want.items() if ts}:
        raise pdb.Bad("export.pdb's lists didn't read back as expected")


# ---- Engine DJ ----

def engine_merge(con, k, e):
    con.execute("UPDATE PlaylistEntity SET trackId = ? WHERE trackId = ? AND listId NOT IN "
                "(SELECT listId FROM PlaylistEntity WHERE trackId = ?)", (k, e, k))
    con.execute("DELETE FROM PlaylistEntity WHERE trackId = ?", (e,))  # (its trigger closes the list's chain)
    try:  # (the same bytes: Engine's cues and grid on the copy that goes pass over when the other has none)
        con.execute("UPDATE PerformanceData SET trackId = ? WHERE trackId = ? AND NOT EXISTS "
                    "(SELECT 1 FROM PerformanceData WHERE trackId = ?)", (k, e, k))
    except sqlite3.Error:
        pass
    for table in ("PreparelistEntity", "PerformanceData"):
        try:
            con.execute(f"DELETE FROM {table} WHERE trackId = ?", (e,))
        except sqlite3.Error:
            pass
    con.execute("DELETE FROM Track WHERE id = ?", (e,))


def engine_lists(con):
    out = {}
    for lid, tid in con.execute("SELECT listId, trackId FROM PlaylistEntity ORDER BY listId, id"):
        out.setdefault(lid, set()).add(tid)
    return out


# ---- Serato ----

def serato_merge(data, moves, where):
    """A crate or database V2 with each extra's path made its keeper's (once per file). where: "ptrk" or "pfil"."""
    import serato
    paths = {nfc(v.decode("utf-16-be", "replace")) for name, body in serato.fields(data) if name == "otrk"
             for kk, v in serato.fields(body) if kk == where}
    out, changed = b"", False
    for name, body in serato.fields(data):
        if name == "otrk":
            got = [nfc(v.decode("utf-16-be", "replace")) for kk, v in serato.fields(body) if kk == where]
            if got and got[0] in moves:
                changed = True
                if moves[got[0]] in paths:
                    continue  # (the copy that stays is listed already)
                paths.add(moves[got[0]])
                body = b"".join(serato.field(kk, serato.text(moves[got[0]]) if kk == where else v)
                                for kk, v in serato.fields(body))
        out += serato.field(name, body)
    return out, changed


def merge(dir, usb, groups):
    """groups: [[file, file, ...]] (absolute paths, each group the same bytes). Returns {"done": [(extra, keeper)],
    "unsure": [(file, why)], "why": ""}: why says why nothing was written at all."""
    import rekordbox_usb as rbu
    import engine as eng
    lib, pdbf, mdb, ser = files(usb)
    out = {"done": [], "unsure": [], "why": ""}
    try:  # (re-entrant: under health.py's own hold of it this never waits on itself; decklock.py)
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True,
                                what="Making a song twice on the USB one")
    except decklock.Busy as e:
        out["why"] = e.why
        return out
    saved, put = os.path.join(dir, SAVED), []
    try:
        out["why"] = open_now()
        if out["why"]:
            return out
        from sqlalchemy import text
        db = rbu.opened(lib) if os.path.isfile(lib) else None
        run = (lambda sql, **kw: db.session.execute(text(sql), kw)) if db else None
        try:
            rows, lists, cue = rb_read(lambda s: run(s).fetchall()) if db else ({}, {}, {})
            p_ids = {}
            if os.path.isfile(pdbf):
                with open(pdbf, "rb") as f:
                    old_pdb = f.read()
                p_ids = {nfc(path): t for t, path in pdb_lists(old_pdb)[0].items()}
            con = sqlite3.connect(mdb, isolation_level=None) if os.path.isfile(mdb) else None
            e_ids = {nfc(p): i for i, p in con.execute("SELECT id, path FROM Track")} if con else {}
            plan = []
            for g in groups:
                dev = {p: nfc(p[len(usb):]) for p in g}
                info = {}
                for p, d in dev.items():
                    c, a = rows.get(d, (None, ""))
                    info[p] = {"row": c is not None, "lists": lists.get(c, 0),
                               "cues": cue.get(c, set()) | (anlz_cues(usb, a) if a else set())}
                keep = choose(info)
                if keep is None:
                    out["unsure"] += [(p, "the copies hold different cues") for p in g]
                    continue
                for p in g:
                    if p == keep:
                        continue
                    d, k = dev[p], dev[keep]
                    missing = [n for n, ids, key in (("rekordbox", rows, d), ("export.pdb", p_ids, d),
                                                     ("Engine DJ", e_ids, ".." + d)) if key in ids and
                               (k if n != "Engine DJ" else ".." + k) not in ids]
                    if missing:
                        out["unsure"].append((p, f"{' and '.join(missing)} list{'s' if len(missing) == 1 else ''} "
                                                 f"only this copy"))
                        continue
                    plan.append((p, keep))
            if not plan:
                return out
            # everything copied aside first
            name = os.path.basename(usb)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            os.makedirs(saved, exist_ok=True)
            keep_lib = rbu.backup(lib, saved, name) if db else None
            keep_pdb = os.path.join(saved, f"export-{name}-{stamp}.pdb") if p_ids else None
            keep_pdb and shutil.copy2(pdbf, keep_pdb)
            if con:  # (Engine's own journal folded in first, so the one file copied aside is all of it)
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            keep_m = eng.backup(mdb, saved, name) if con else None
            crates = [os.path.join(r, f) for r, _, fs in os.walk(ser) for f in fs
                      if f.endswith(".crate") or f == "database V2"] if os.path.isdir(ser) else []
            keep_ser = os.path.join(saved, f"serato-{name}-{stamp}")
            for c in crates:
                to = os.path.join(keep_ser, os.path.relpath(c, ser))
                os.makedirs(os.path.dirname(to), exist_ok=True)
                shutil.copy2(c, to)
            try:
                if db:
                    for p, keep in plan:
                        e, k = rows.get(nfc(p[len(usb):]), (None, ""))[0], rows.get(nfc(keep[len(usb):]), (None,))[0]
                        if e is not None:
                            rb_merge(run, k, e)
                    db.session.commit()
                if p_ids:
                    moves = {p_ids[nfc(p[len(usb):])]: p_ids[nfc(k[len(usb):])] for p, k in plan
                             if nfc(p[len(usb):]) in p_ids}
                    if moves:
                        new = pdb_merge(old_pdb, moves)
                        pdb_check(old_pdb, new, moves)
                        with open(pdbf + ".crate-tmp", "wb") as f:
                            f.write(new)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(pdbf + ".crate-tmp", pdbf)
                if con:
                    con.execute("BEGIN IMMEDIATE")
                    for p, keep in plan:
                        e, k = e_ids.get(".." + nfc(p[len(usb):])), e_ids.get(".." + nfc(keep[len(usb):]))
                        if e is not None:
                            engine_merge(con, k, e)
                    con.execute("COMMIT")
                    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise sqlite3.DatabaseError("Engine DJ's library didn't pass its check")
                moves = {nfc(p[len(usb):]).lstrip("/"): nfc(k[len(usb):]).lstrip("/") for p, k in plan}
                for c in crates:
                    with open(c, "rb") as f:
                        data = f.read()
                    new, changed = serato_merge(data, moves, "pfil" if c.endswith("database V2") else "ptrk")
                    if changed:
                        with open(c + ".crate-tmp", "wb") as f:
                            f.write(new)
                        os.replace(c + ".crate-tmp", c)
                if db:  # (reads back: no row left for an extra copy)
                    left = {nfc(p) for (p,) in run("SELECT path FROM content").fetchall()}
                    if left & {nfc(p[len(usb):]) for p, _ in plan}:
                        raise RuntimeError("rekordbox's library still lists a copy that goes")
            except BaseException:
                if db:
                    db.session.rollback()
                    db.close()
                    db.engine.dispose()
                    db = None
                    rbu.restore(keep_lib, lib)
                if keep_pdb:
                    shutil.copy2(keep_pdb, pdbf)
                if con:
                    con.close()
                    con = None
                    eng.restore(keep_m, mdb)  # (the sqlite way: a -wal beside it is never deleted or read over)
                for c in crates:
                    shutil.copy2(os.path.join(keep_ser, os.path.relpath(c, ser)), c)
                raise
            import usb_tidy
            for p, keep in plan:  # only now: the libraries point at the copy that stays
                to = usb_tidy.trash(os.path.join(usb, "PIONEER"), p)
                (out["done"] if to else out["unsure"]).append((p, keep) if to else (p, "couldn't be moved"))
            return out
        finally:
            if db:
                db.close()
                db.engine.dispose()
            if con:
                con.close()
    finally:
        decklock.release(lock)
