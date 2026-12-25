#!/usr/bin/env python3
"""Lossless songs already on a USB (outside The Crate's own folder, such as a rekordbox export in /Contents) become
320 MP3s in place, with their playlists, cues and analysis kept, and each original kept safe in iCloud Drive.

  how      the same MP3 as mp3.py (LAME 320, held to the original's length and loudness); written beside the
           original under a hidden name first;
  kept     each original is copied to iCloud Drive (The Crate's "Lossless originals" folder, under "USB <name>",
           in the same folders as on the USB) and checked byte for byte. Only once macOS says iCloud has it does
           the original leave the USB: never before;
  follows  the USB's rekordbox library (exportLibrary.db and export.pdb), its analysis files (moved to the folder a
           CDJ-3000 looks in for the new name) and Engine DJ's library point at the MP3. Each step is written with
           copies of all three set aside first: anything that doesn't read back right puts all three back and the
           original stays as it was;
  twins    an original with the same song beside it as a real 320 MP3 (as long, to the second) isn't made again:
           the libraries point at that MP3, and the original is kept in iCloud like the rest;
  when     in small batches, while no deck library is open (rekordbox, Engine DJ) and the USB stays in. A run that
           stops (the USB came out, this Mac ran short of room while iCloud uploads, Eject all USBs is on its way)
           carries on at the next one.

  usb_mp3.py start DIR USB    in the background (usb.sh, after each copy, when "Keep MP3 copies" is on)
  usb_mp3.py run DIR USB      here
  usb_mp3.py list DIR USB     what is waiting"""
import fcntl, hashlib, json, os, shutil, sqlite3, struct, subprocess, sys, time, unicodedata
from concurrent.futures import ThreadPoolExecutor

import aiff, backup, decklock, engine, macroom, mp3, place
import rekordbox_pdb as pdb

REC, PROGRESS, LOCK, TMP, SAVED = "usb-mp3.json", ".usb-mp3-progress", ".usb-mp3.lock", ".usb-mp3-tmp", "usb-mp3-saved"
HIDDEN = ".crate-usbmp3"  # the MP3 is written as ".<name>.crate-usbmp3.mp3" until the libraries point at it
SKIP = ("pioneer", "engine library", "_serato_", "pioneer rec", ".trashes", ".spotlight-v100", ".fseventsd",
        "system volume information", "$recycle.bin")
BATCH, WORKERS = 12, 4
MAC_ROOM = 3 << 30  # room this Mac keeps free (originals wait here until iCloud has them)
USB_ROOM = 512 << 20
WAIT = 6 * 3600  # longest a run waits for iCloud to upload before it stops (the next run carries on)
KIND_MP3 = 1  # rekordbox's file kind for an MP3 (both libraries)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def log(dir, text):
    with open(os.path.join(dir, "dj.log"), "a") as f:
        f.write(time.strftime("%F %R") + "  " + text + "\n")


def load(dir):
    try:
        with open(os.path.join(dir, REC)) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    return {"skip": rec.get("skip") or {}, "pending": rec.get("pending") or {}, "done": int(rec.get("done") or 0)}


def save(dir, rec):
    with open(os.path.join(dir, REC + ".tmp"), "w") as f:
        json.dump(rec, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(os.path.join(dir, REC + ".tmp"), os.path.join(dir, REC))


def key(usb, rel):
    return os.path.basename(usb) + ":" + nfc(rel)


def ours(usb, dir):
    """The Crate's own folders on this USB (mp3.py looks after the songs in them)."""
    out = set()
    for f in (lambda: [place.web(usb, dir)], lambda: place.others(usb, dir)):
        try:
            out |= {nfc(os.path.realpath(os.path.join(usb, p))) for p in f() if p}
        except Exception:
            pass
    return out


def waiting(dir, usb, rec=None):
    """The lossless songs on the USB still to do: ["/Contents/…/song.flac", …] (paths as the libraries write them)."""
    rec = rec or load(dir)
    mine, out = ours(usb, dir), []
    for root, dirs, files in os.walk(usb):
        here = nfc(os.path.realpath(root))
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not d.endswith(".app")
                         and not (root == usb and d.lower() in SKIP)
                         and nfc(os.path.realpath(os.path.join(root, d))) not in mine)
        if here in mine:
            continue
        for f in sorted(files):
            if f.startswith(".") or not f.lower().endswith(mp3.KINDS):
                continue
            rel = "/" + os.path.relpath(os.path.join(root, f), usb)
            if key(usb, rel) in rec["skip"] or key(usb, rel) in rec["pending"]:
                continue
            out.append(rel)
    return out


def target(rel):
    return os.path.splitext(rel)[0] + ".mp3"


def hidden(rel):
    d, f = os.path.split(rel)
    return os.path.join(d, "." + os.path.splitext(f)[0] + HIDDEN + ".mp3")


def rate_of(path):
    from mutagen.mp3 import MP3
    return int(MP3(path).info.sample_rate)


def twin(usb, rel):
    """True when the MP3 already beside this original is the same song as a real 320: as long, and as loud over
    time, as mp3.py checks its own copies. The libraries then point at that MP3 and the original goes to iCloud like
    the rest: one copy on the USB."""
    import mp3
    try:
        return mp3.full(usb + target(rel)) and mp3.same(usb + rel, usb + target(rel))
    except Exception:
        return False


def make(usb, rel):
    """One song's MP3 under its hidden name. (rel, None) when made, else (rel, why, for good?)."""
    out = usb + hidden(rel)
    try:
        if os.path.exists(out):
            os.remove(out)
        mp3.convert(usb + rel, out)
        return rel, None, False
    except aiff.Problem as e:
        return rel, str(e), e.lasting
    except Exception as e:  # the USB came out, or a file this can't read: tried again next time
        return rel, f"{type(e).__name__}: {e}", False


# ---- the original, kept

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def keep(dir, usb, rel):
    """The original copied to iCloud Drive and checked. (where it is, its fingerprint)."""
    to = os.path.join(mp3.home(dir), "USB " + os.path.basename(usb), rel.lstrip("/"))
    if os.path.lexists(to):
        if os.path.getsize(to) == os.path.getsize(usb + rel) and not os.stat(to).st_flags & backup.DATALESS \
                and sha(to) == sha(usb + rel):
            return to, sha(to)
        stem, ext = os.path.splitext(to)
        to = f"{stem} ({time.strftime('%Y-%m-%d %H%M%S')}){ext}"
    tmp = os.path.join(dir, TMP, "copy" + os.path.splitext(rel)[1])
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    h = hashlib.sha256()
    try:
        with open(usb + rel, "rb") as a, open(tmp, "wb") as b:
            while chunk := a.read(1 << 22):
                h.update(chunk)
                b.write(chunk)
            b.flush()
            os.fsync(b.fileno())
        if sha(tmp) != h.hexdigest():
            raise OSError("the copy for iCloud didn't match the original")
        st = os.stat(usb + rel)
        os.utime(tmp, (st.st_atime, st.st_mtime))
        backup.into(tmp, to)
    except OSError:
        if os.path.exists(tmp):  # (half a song on a full disk only takes more room)
            os.remove(tmp)
        raise
    return to, h.hexdigest()


def same(dir, usb):
    """Still the very stick this run started on (usb.sh's pin: CRATE_USB_ID), still your main one, by its id: never
    another stick plugged in under its name while this run waited (usbroles.py)."""
    import usbroles
    return usbroles.allowed(dir, usb, role="main")


def give_back(dir, usb, rec):
    """Originals iCloud now has leave the USB (and their room on this Mac is given back). How many did."""
    mine = {k: v for k, v in rec["pending"].items() if k.split(":", 1)[0] == os.path.basename(usb)}
    if not mine or not same(dir, usb):
        return 0
    got = backup.look(dir, [v["kept"] for v in mine.values() if os.path.lexists(v["kept"])], free=True)
    n = 0
    for k, v in mine.items():
        if got.get(v["kept"]) not in ("c", "e"):
            continue
        if not same(dir, usb):  # (iCloud's look can take long)
            break
        p = usb + k.split(":", 1)[1]
        if os.path.isfile(p):
            if os.path.getsize(p) != v["size"] or not os.path.isfile(usb + v["mp3"]) or sha(p) != v["sha"]:
                rec["skip"][k] = "changed on the USB since its copy was kept: left as it is"
                rec["pending"].pop(k)
                continue
            os.remove(p)
        rec["pending"].pop(k)
        n += 1
    save(dir, rec)
    return n


# ---- the libraries

def rb_files(usb):
    return os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db"), os.path.join(usb, "PIONEER", "rekordbox", "export.pdb")


def put_text(p, at, word, s):
    """One of a track row's strings, written over in place (the new one is never longer)."""
    o = at + p.u16(at + 0x5E + 2 * word)
    _, n = pdb.read(p.d, o)
    b = pdb.text(s)
    if len(b) > n:
        raise pdb.Bad("a new name doesn't fit where the old one was")
    p.d[o:o + n] = b + bytes(n - len(b))


def pdb_swap(data, moves):
    """export.pdb's bytes with each moved track's row pointing at its MP3. moves: {old path: info}."""
    p = pdb.Pdb(data)
    done = set()
    for pg, i, at, _, path in list(pdb.tracks(p)):
        m = moves.get(path)
        if not m:
            continue
        put_text(p, at, 20, m["path"])
        put_text(p, at, 19, os.path.basename(m["path"]))
        if m.get("anlz_new"):
            put_text(p, at, 14, m["anlz_new"])
        struct.pack_into("<I", p.d, at + 0x08, m["rate"])
        struct.pack_into("<I", p.d, at + 0x10, m["size"])
        struct.pack_into("<I", p.d, at + 0x30, 320)
        struct.pack_into("<H", p.d, at + 0x52, 16)
        struct.pack_into("<H", p.d, at + 0x5A, KIND_MP3)
        p.mark(pg, i)
        done.add(path)
    return p.done(), done


def pdb_check(old, new, moves):
    """Every track still there, the moved ones at their MP3, the rest as they were; nothing outside track rows."""
    a, b = pdb.Pdb(old), pdb.Pdb(new)
    was = {i: path for _, _, _, i, path in pdb.tracks(a)}
    now = {i: path for _, _, _, i, path in pdb.tracks(b)}
    want = {k: moves[p]["path"] if p in moves else p for k, p in was.items()}
    if now != want:
        raise pdb.Bad("export.pdb didn't read back as expected")
    rows = {(pg, i) for pg, i, _ in b.rows(pdb.TRACKS)}
    for pg in range(1, a.pages):
        lo, hi = pg * pdb.PAGE, (pg + 1) * pdb.PAGE
        if old[lo:hi] != new[lo:hi] and not any(r[0] == pg for r in rows):
            raise pdb.Bad(f"page {pg} of export.pdb changed")


def shut(db):
    """rekordbox's library closed for good (its file may be put back underneath it next)."""
    db.close()
    db.engine.dispose()


def anlz_move(usb, old, newpath, made, marks=None, copied=None):
    """A track's analysis copied to where a CDJ-3000 looks for its new name, told its new place. The new address.
    marks, copied: The Crate's notes of what it wrote there (rekordbox_usb), which go along."""
    import rekordbox_usb as rbu
    to, files = rbu.resited(usb, old, newpath)
    made += files
    if not to:
        raise OSError("its analysis couldn't be copied")
    if marks is not None:
        rbu.resited_marks(usb, old, to, marks, copied if copied is not None else {})
    rbu.readdress(usb, to, newpath, marks)
    return to


def swap(dir, usb, songs):
    """The batch's MP3s take their originals' places in the files and all three libraries, under the decks' lock.
    songs: {rel: info}. Raises (with everything put back) when anything doesn't read back right."""
    import rekordbox_usb as rbu
    from sqlalchemy import text
    lib, pdbf = rb_files(usb)
    m_db = engine.db_path(usb)
    saved = os.path.join(dir, SAVED)
    name = os.path.basename(usb)
    # (the deck runs' lock: re-entrant and never waited on forever, decklock.py; Busy before anything is changed)
    lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, what="Making the USB's songs MP3s")
    put, made, old_anlz = [], [], []
    keep_lib = keep_pdb = keep_m = None
    job = {"dir": dir}
    mk, (cp, seen) = rbu.marks(job), rbu.copies(job)  # (The Crate's notes of what it wrote there go along)
    mk0, cp0 = set(mk), json.loads(json.dumps([cp, seen]))
    try:
        if rbu.running():
            raise RuntimeError("rekordbox is open")
        if os.path.isfile(lib):
            keep_lib = rbu.backup(lib, saved, name)
        if os.path.isfile(pdbf):
            os.makedirs(saved, exist_ok=True)
            keep_pdb = os.path.join(saved, f"export-{name}-{time.strftime('%Y%m%d-%H%M%S')}.pdb")
            shutil.copy2(pdbf, keep_pdb)
        if os.path.isfile(m_db):
            keep_m = engine.backup(m_db, saved, name)
        try:
            for rel, s in songs.items():
                if not s.get("twin"):  # (a twin's MP3 is already in its place, and stays if anything goes back)
                    os.replace(usb + hidden(rel), usb + s["mp3"])
                    put.append(rel)
                s["size"] = os.path.getsize(usb + s["mp3"])
            rb = {}  # rekordbox's rows by path: [(content id, its analysis)]
            old_pdb = None
            if keep_pdb:
                with open(pdbf, "rb") as f:
                    old_pdb = f.read()
                p = pdb.Pdb(old_pdb)
                for _, _, at, _, path in pdb.tracks(p):
                    rb.setdefault(path, [None, pdb.read(p.d, at + p.u16(at + 0x5E + 28))[0]])
            db = rbu.opened(lib) if keep_lib else None
            try:
                if db:
                    for cid, path, a in db.session.execute(text("SELECT content_id, path, analysisDataFilePath FROM content")):
                        rb[nfc(path)] = [cid, a or (rb.get(nfc(path)) or [0, ""])[1]]
                moves = {}
                for rel, s in songs.items():
                    if nfc(rel) not in rb:
                        continue
                    cid, anlz = rb[nfc(rel)]
                    new_anlz = ""
                    if anlz and anlz.startswith("/PIONEER/USBANLZ/") and os.path.isfile(usb + anlz):
                        new_anlz = anlz_move(usb, anlz, nfc(s["mp3"]), made, mk, cp)
                        old_anlz.append(anlz)
                    moves[nfc(rel)] = {"path": nfc(s["mp3"]), "rate": s["rate"], "size": s["size"], "anlz_new": new_anlz}
                    if db and cid is not None:
                        db.session.execute(text(
                            "UPDATE content SET path = :p, fileName = :f, fileType = :t, fileSize = :n, bitrate = 320, "
                            "bitDepth = 16, samplingRate = :r, analysisDataFilePath = :a WHERE content_id = :i"),
                            dict(p=nfc(s["mp3"]), f=nfc(os.path.basename(s["mp3"])), t=KIND_MP3, n=s["size"],
                                 r=s["rate"], a=new_anlz or anlz, i=cid))
                if db:
                    db.session.commit()
            finally:
                if db:
                    shut(db)
            if keep_pdb:
                new, _ = pdb_swap(old_pdb, moves)
                pdb_check(old_pdb, new, moves)
                tmp = pdbf + ".crate-tmp"
                with open(tmp, "wb") as f:
                    f.write(new)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, pdbf)
            if keep_m:
                con = sqlite3.connect(m_db, isolation_level=None)
                try:
                    con.execute("BEGIN IMMEDIATE")
                    ids = {nfc(p): i for i, p in con.execute("SELECT id, path FROM Track")}
                    for rel, s in songs.items():
                        if nfc(".." + rel) in ids:
                            con.execute("UPDATE Track SET path=?, filename=?, fileType='mp3', fileBytes=?, bitrate=320 "
                                        "WHERE id=?", (nfc(".." + s["mp3"]), nfc(os.path.basename(s["mp3"])), s["size"],
                                                       ids[nfc(".." + rel)]))
                    con.execute("COMMIT")
                finally:
                    con.close()
            check(usb, songs)
        except BaseException:
            if keep_lib:
                rbu.restore(keep_lib, lib)
            if keep_pdb:
                shutil.copy2(keep_pdb, pdbf)
            if keep_m:
                engine.restore(keep_m, m_db)
            for rel in put:
                if os.path.isfile(usb + songs[rel]["mp3"]) and os.path.isfile(usb + rel):
                    os.remove(usb + songs[rel]["mp3"])
            for f in made:
                if os.path.isfile(f):
                    os.remove(f)
            raise
        rbu.keep_marks(job, mk, mk0)
        rbu.keep_copies(job, cp, seen, cp0)
        for a in old_anlz:  # the old analysis, now that nothing points at it
            for part in rbu.PARTS:
                if os.path.isfile(usb + a[:-3] + part):
                    os.remove(usb + a[:-3] + part)
    finally:
        decklock.release(lock)


def check(usb, songs):
    """Every library reads back with the MP3s where the originals were."""
    import rekordbox_usb as rbu
    from sqlalchemy import text
    lib, pdbf = rb_files(usb)
    new = {nfc(s["mp3"]) for s in songs.values()}
    old = {nfc(r) for r in songs}
    if os.path.isfile(lib):
        db = rbu.opened(lib)
        try:
            paths = {nfc(r[0]) for r in db.session.execute(text("SELECT path FROM content")).fetchall()}
            anlz = db.session.execute(text("SELECT path, analysisDataFilePath FROM content")).fetchall()
        finally:
            shut(db)
        if paths & old:
            raise pdb.Bad("rekordbox's library still names an original")
        for p, a in anlz:
            if nfc(p) in new and a and not os.path.isfile(usb + a):
                raise pdb.Bad("an analysis file isn't where the library says")
    if os.path.isfile(pdbf):
        with open(pdbf, "rb") as f:
            paths = {p for *_, p in pdb.tracks(pdb.Pdb(f.read()))}
        if paths & old:
            raise pdb.Bad("export.pdb still names an original")
    m_db = engine.db_path(usb)
    if os.path.isfile(m_db):
        con = sqlite3.connect(f"file:{m_db}?mode=ro", uri=True)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise pdb.Bad("Engine DJ's library didn't read back cleanly")
            paths = {nfc(r[0]) for r in con.execute("SELECT path FROM Track")}
        finally:
            con.close()
        if paths & {".." + p for p in old}:
            raise pdb.Bad("Engine DJ's library still names an original")
    for s in songs.values():
        if not os.path.isfile(usb + s["mp3"]):
            raise pdb.Bad("an MP3 isn't on the USB")


def engine_analysed(usb):
    """Engine DJ paths whose deck analysis counts samples (a song that changes rate can't keep it)."""
    m_db = engine.db_path(usb)
    if not os.path.isfile(m_db):
        return set()
    con = sqlite3.connect(f"file:{m_db}?mode=ro", uri=True)
    try:
        return {nfc(r[0])[2:] for r in con.execute("SELECT path FROM Track WHERE isAnalyzed = 1")}
    finally:
        con.close()


# ---- a run

def note(dir, done, total):
    with open(os.path.join(dir, PROGRESS + ".tmp"), "w") as f:
        f.write(f"{done}\t{total}\t{os.getpid()}")
    os.replace(os.path.join(dir, PROGRESS + ".tmp"), os.path.join(dir, PROGRESS))


def stop_why(dir, usb, need):
    import rekordbox_usb as rbu
    if not same(dir, usb):
        return "another USB is plugged in under its name now"
    if not os.path.ismount(usb):
        return "the USB came out"
    if rbu.running():
        return "rekordbox is open"
    if subprocess.run(["pgrep", "-x", "Engine DJ"], capture_output=True).returncode == 0:
        return "Engine DJ is open"
    if shutil.disk_usage(usb).free < USB_ROOM:
        return "the USB is full"
    return ""


EJECT = "Eject all USBs is ejecting it"
NO_ROOM = "this Mac is out of room while iCloud uploads"


def eject_due(dir, usb):
    """Eject all USBs is on its way for this USB, still waiting included (ejectall.pending): a run stops between
    batches (it holds .usb-mp3.lock for hours otherwise, and the eject would wait it out) and carries on next time."""
    import ejectall
    return ejectall.pending(dir, os.path.basename(os.path.normpath(usb)))


def room(dir, usb, need, rec):
    """Waits (giving back what iCloud has) until this Mac has room for the next batch's originals. False: gave up,
    or an eject is on its way. (What macOS gives back when asked counts: it is asked again before every batch.)"""
    end = time.time() + WAIT
    while macroom.free(dir, need) < MAC_ROOM + need:
        if eject_due(dir, usb):
            return False
        give_back(dir, usb, rec)
        if macroom.free(dir, need) >= MAC_ROOM + need:
            break
        if time.time() > end or not os.path.ismount(usb):
            return False
        time.sleep(60)
    return True


def run(dir, usb):
    with open(os.path.join(dir, LOCK), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0  # one run at a time
        if eject_due(dir, usb):  # (asked once the lock is had, the eject marks itself first: nothing on the USB is touched)
            log(dir, f"USB MP3: not started on {os.path.basename(usb)}: {EJECT}. It carries on next time.")
            return 0
        return go(dir, usb)


def go(dir, usb):
    if not same(dir, usb):
        log(dir, f"USB MP3 PROBLEM: {os.path.basename(usb)} isn't the main USB this run started on. Nothing changed.")
        return 1
    if not backup.cloud():
        log(dir, "USB MP3 PROBLEM: iCloud Drive isn't on, so the originals have nowhere safe to go. Nothing changed.")
        return 1
    rec = load(dir)
    for k in [k for k, v in rec["skip"].items() if v == "an MP3 by that name is already there" and k.split(":", 1)[0] == os.path.basename(usb)]:
        rec["skip"].pop(k)  # (from before twins were looked at: each is looked at once more)
    give_back(dir, usb, rec)
    for root, _, files in os.walk(usb):  # a hidden MP3 left by a run that was cut short
        for f in files:
            if f.endswith(HIDDEN + ".mp3") and f.startswith("."):
                os.remove(os.path.join(root, f))
    rec_mp3 = mp3.load(dir)
    if not rec_mp3["on"] or rec_mp3["to"] != "mp3":  # only while lossless songs become MP3s (what's already made
        return 0  # still gets its room back); with M4A picked, the Mac's M4As reach the USB in the usual copy
    todo = waiting(dir, usb, rec)
    room_up = backup.quota()
    if todo and room_up is not None and room_up < sum(os.path.getsize(usb + r) for r in todo) + (5 << 30):
        log(dir, f"USB MP3 PROBLEM: iCloud hasn't room for the {len(todo)} originals on {os.path.basename(usb)}. Nothing changed.")
        return 1
    analysed = engine_analysed(usb)
    total, made, why = len(todo), 0, ""
    note(dir, 0, total)
    taken = set()  # each MP3 name once (song.flac and song.wav side by side: the first only; a USB ignores case)
    with ThreadPoolExecutor(WORKERS) as pool:  # (the work is in ffmpeg and lame)
        for at in range(0, total, BATCH):
            batch, twins = [], []
            for rel in todo[at:at + BATCH]:
                name = nfc(target(rel)).casefold()
                if nfc(rel) in analysed:  # Engine DJ counts its cues in samples, and starts an MP3 a little later
                    rec["skip"][key(usb, rel)] = "Engine DJ has its cues: left lossless"
                elif name not in taken and os.path.exists(usb + target(rel)) and twin(usb, rel):
                    twins.append(rel)  # the same song is already there as an MP3: no second copy
                    taken.add(name)
                elif os.path.exists(usb + target(rel)) or name in taken:
                    rec["skip"][key(usb, rel)] = "a different MP3 by that name is already there: left lossless"
                else:
                    batch.append(rel)
                    taken.add(name)
            need = sum(os.path.getsize(usb + r) for r in batch + twins if os.path.isfile(usb + r))  # (each is kept on this Mac on its way to iCloud)
            why = EJECT if eject_due(dir, usb) else stop_why(dir, usb, need)  # (between batches: an eject goes first)
            if why:
                break
            if not room(dir, usb, need, rec):
                why = EJECT if eject_due(dir, usb) else NO_ROOM
                break
            songs = {rel: {"mp3": target(rel), "rate": rate_of(usb + target(rel)), "twin": True} for rel in twins}
            for rel, err, for_good in pool.map(make, [usb] * len(batch), batch):
                if err:
                    if for_good:
                        rec["skip"][key(usb, rel)] = err
                    log(dir, f"USB MP3 PROBLEM: {os.path.basename(rel)}: {err}")
                    continue
                r = rate_of(usb + hidden(rel))
                songs[rel] = {"mp3": target(rel), "rate": r}
            kept, short = {}, None
            for rel in list(songs):
                try:
                    if short:
                        raise short
                    kept[rel] = keep(dir, usb, rel)
                except OSError as e:
                    if os.path.exists(usb + hidden(rel)):
                        os.remove(usb + hidden(rel))
                    songs.pop(rel)
                    if macroom.full(e):  # (this Mac's disk filled up: what is kept is swapped below, the rest next time)
                        short = e
                        continue
                    log(dir, f"USB MP3 PROBLEM: {os.path.basename(rel)}: couldn't keep the original ({e})")
            if songs and not same(dir, usb):  # (making them took long: nothing is swapped on another stick)
                why = "another USB is plugged in under its name now"
                break
            if songs:
                try:
                    swap(dir, usb, songs)
                except Exception as e:
                    for rel in songs:
                        if os.path.exists(usb + hidden(rel)):
                            os.remove(usb + hidden(rel))
                    why = f"the libraries couldn't be written ({e}); all put back as they were"
                    break
                for rel, s in songs.items():
                    rec["pending"][key(usb, rel)] = {"kept": kept[rel][0], "sha": kept[rel][1], "mp3": s["mp3"],
                                                     "size": os.path.getsize(usb + rel)}
                made += len(songs)
                rec["done"] += len(songs)
            save(dir, rec)
            give_back(dir, usb, rec)
            note(dir, min(at + BATCH, total), total)
            if short:
                why = NO_ROOM
                break
    left = len(waiting(dir, usb, load(dir))) if os.path.ismount(usb) else total - made
    if os.path.exists(os.path.join(dir, PROGRESS)):
        os.remove(os.path.join(dir, PROGRESS))
    if why == EJECT:  # (not a problem: the eject was asked for)
        log(dir, f"USB MP3: stopped after {made} for Eject all USBs. {left} left; it carries on next time.")
        return 0
    if why:
        log(dir, f"USB MP3 PROBLEM: stopped after {made}: {why}. {left} left; it carries on next time.")
        return 1
    if made or total:
        log(dir, f"USB MP3: {made} songs on {os.path.basename(usb)} are 320 MP3s now; originals kept in iCloud Drive."
                 + (f" {left} left." if left else ""))
    return 0


def start(dir, usb):
    with open(os.path.join(dir, "usb-mp3.err"), "a") as err:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "run", dir, usb], cwd=os.path.dirname(os.path.abspath(__file__)),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)


if __name__ == "__main__":
    cmd, dir, usb = sys.argv[1], os.path.abspath(sys.argv[2]), sys.argv[3].rstrip("/")
    if cmd == "start":
        start(dir, usb)
    elif cmd == "run":
        sys.exit(run(dir, usb))
    elif cmd == "list":
        for rel in waiting(dir, usb):
            print(rel)
