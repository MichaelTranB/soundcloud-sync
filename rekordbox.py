"""Puts The Crate's tracks into the rekordbox library on this Mac (Pioneer DDJ controllers play from it; rekordbox's
own "export to USB" makes CDJ sticks from it), so they are there by artist, tempo, key and genre, with The Crate's
playlists, without dragging anything in.

Run by dj.py with the private Python (it has pyrekordbox, which knows rekordbox 6 and 7's library file):

    rekordbox.py            reads {"src": music folder, "backups": folder, "songs": [...], "lists": [[name, [rel]]]}
                            on stdin, prints one line for the log (nothing when there was nothing to do)
    rekordbox.py --genres   reads {"src": music folder, "rels": [...]} on stdin, prints the genre rekordbox shows for
                            each of those tracks now as JSON ({rel: genre}; null when there's no rekordbox here).
                            Reads only, so it's fine while rekordbox is open

What it does to the library:
  - adds every Crate track rekordbox doesn't know yet, by its place in the music folder, marked "not analysed", so
    rekordbox draws its own beat grid and waveform the first time the track is loaded;
  - keeps the genre of Crate tracks in step with the page (a genre you change in rekordbox comes back to the page
    as your pick: dj.py, with --genres here);
  - gives Crate tracks their cover, when the file carries one, where rekordbox keeps covers (share/PIONEER/Artwork,
    three sizes, as it makes them itself);
  - keeps one playlist folder, "The Crate", in step. Nothing outside that folder is read or changed: your own
    playlists, smart lists, cues and My Tags stay exactly as they are.
  - an old row left behind when a song moved, was renamed or became another kind of file (a WAV made MP3) is
    re-pointed to its file, or, when that file has its own row, folded into it (its playlist places, My Tags, cues on
    empty pads, rating) and then taken out; rows whose file is nowhere are listed for the page's Clear.
Deletes a track only then, or when you threw the song out on the page. Only when rekordbox is closed (it would write over the change otherwise); when it's open the
change waits for the next run. Before any change the library file is copied to dj-backups/ (the last 20 kept)."""
import copy, json, os, re, shutil, subprocess, sys, time, unicodedata

import energy, gridedit, ledger, naming, tempo, twins

FOLDER = "The Crate"
KINDS = (".mp3", ".m4a", ".mp4", ".flac", ".wav", ".aiff")  # what rekordbox plays and pyrekordbox can add
TYPES = {".mp3": 1, ".mp4": 3, ".m4a": 4, ".flac": 5, ".wav": 11, ".aiff": 12}  # rekordbox's own codes


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def sha(file):
    import hashlib
    h = hashlib.sha256()
    with open(file, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def backup(db_file, folder):
    os.makedirs(folder, exist_ok=True)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    out = os.path.join(folder, f"rekordbox-master-{stamp}.db")
    while os.path.exists(out):
        n += 1
        out = os.path.join(folder, f"rekordbox-master-{stamp}-{n}.db")
    shutil.copy2(db_file, out)
    if os.path.isfile(db_file + "-wal") and os.path.getsize(db_file + "-wal"):  # (changes not yet folded into the
        shutil.copy2(db_file + "-wal", out + "-wal")                                # file: part of the library too)
    if sha(out) != sha(db_file) or (os.path.isfile(out + "-wal") and sha(out + "-wal") != sha(db_file + "-wal")):
        raise RuntimeError("the copy of rekordbox's library made before a change didn't come out whole, "
                           "so nothing was changed")
    xml = os.path.join(os.path.dirname(db_file), "masterPlaylists6.xml")
    if os.path.exists(xml):
        shutil.copy2(xml, out[:-3] + ".playlists.xml")
    mine = sorted(f for f in os.listdir(folder) if f.startswith("rekordbox-master-") and f.endswith(".db"))
    for old in mine[:-20]:
        for f in (old, old + "-wal", old[:-3] + ".playlists.xml"):
            try:
                os.remove(os.path.join(folder, f))
            except OSError:
                pass
    return out


def keep_json(file, data):
    """Writes a small list beside the app, whole or not at all (only when it changed)."""
    try:
        with open(file) as f:
            if json.load(f) == data:
                return
    except (OSError, ValueError):
        pass
    with open(file + ".tmp", "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    os.replace(file + ".tmp", file)


def opened(db_file):
    """rekordbox's library, or None when there's no rekordbox on this Mac."""
    try:
        from pyrekordbox import MasterDatabase
    except ImportError:
        return None
    import logging
    logging.disable(logging.WARNING)
    try:
        db = MasterDatabase(path=db_file) if db_file else MasterDatabase()
    except FileNotFoundError:
        return None
    # rekordbox's own IDs are text; pyrekordbox hands new artists, genres, albums and songs number IDs, and a save
    # holding both kinds stops ("Could not sort objects by primary key"). New IDs go in as text, like rekordbox's.
    unused = db.generate_unused_id
    db.generate_unused_id = lambda *a, **k: str(unused(*a, **k))
    return db


def write(job, db_file=None):
    db = opened(db_file)
    if db is None:
        return ""
    from pyrekordbox.masterdb import models
    from pyrekordbox.masterdb.database import get_rekordbox_pid
    try:
        return sync(db, job, models, get_rekordbox_pid, db_file)
    finally:
        db.close()


def genres_there(job, db_file=None):
    """The genre rekordbox shows for each Crate track now: {rel: genre}. None without rekordbox."""
    db = opened(db_file)
    if db is None:
        return None
    try:
        have = {nfc(c.FolderPath): c for c in db.get_content().all() if c.FolderPath}
        out = {}
        for rel in job["rels"]:
            c = have.get(nfc(os.path.join(job["src"], rel)))
            if c is not None:
                out[rel] = c.Genre.Name if c.Genre is not None else ""
        return out
    finally:
        db.close()


def orders_there(job, db_file=None):
    """The order of each playlist of The Crate's folder now (listorder.read), read only. None without rekordbox."""
    import datetime
    import ledger
    import listorder
    from sqlalchemy import text
    db = opened(db_file)
    if db is None:
        return None
    try:
        run = lambda sql, **p: db.session.execute(text(sql), p).fetchall()
        live = "(rb_local_deleted = 0 OR rb_local_deleted IS NULL)"
        rel_of, path = {}, {nfc(os.path.join(job["src"], r)): r for r in job["rels"]}
        for i, p in run(f"SELECT ID, FolderPath FROM djmdContent WHERE {live}"):
            if p and nfc(p) in path:
                rel_of[str(i)] = path[nfc(p)]
        prop = run("SELECT DBID FROM djmdProperty")
        rec = ledger.one(job["dir"], "rekordbox@" + str(prop[0][0]) if prop and prop[0][0] else "rekordbox")
        top = run(f"SELECT ID FROM djmdPlaylist WHERE Name = :n AND ParentID = 'root' AND Attribute = 1 AND {live}",
                  n=FOLDER)
        current, when = [], {}

        def at(s):
            try:
                t = datetime.datetime.fromisoformat(str(s).replace(" +", "+"))
                return (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)).timestamp()
            except ValueError:
                return 0
        for i, n, t in run(f"SELECT ID, Name, updated_at FROM djmdPlaylist WHERE ParentID = :t AND {live} ORDER BY Seq",
                           t=top[0][0]) if top else ():
            rows = run(f"SELECT ContentID, updated_at FROM djmdSongPlaylist WHERE PlaylistID = :p AND {live} "
                       "ORDER BY TrackNo", p=i)
            current.append((nfc(n), [str(k) for k, _ in rows]))
            when[nfc(n)] = max([at(t)] + [at(u) for _, u in rows])
        return listorder.read(rec, current, rel_of, when)
    finally:
        db.close()


def art(path):
    """The cover picture a music file carries (its bytes), or None."""
    try:
        import mutagen
        f = mutagen.File(path)
        pics = getattr(f, "pictures", None)  # FLAC
        if pics:
            return bytes(pics[0].data)
        tags = f.tags if f is not None else None
        if tags is None:
            return None
        for k in tags.keys():
            if k.startswith("APIC"):  # MP3, WAV and AIFF
                return bytes(tags[k].data)
            if k == "covr" and tags[k]:  # M4A
                return bytes(tags[k][0])
    except Exception:  # a file mutagen can't read simply has no cover here
        return None
    return None


def cover(share, uuid, data):
    """Puts a track's cover where rekordbox keeps them, in the three sizes it makes itself: the picture as it is
    (800 at most), 240 x 240 and 80 x 80. The ImagePath for the track's row, or "" when the picture can't be read."""
    rel = f"/PIONEER/Artwork/{uuid[:3]}/{uuid[3:]}/artwork.jpg"
    folder = os.path.dirname(share + rel)
    os.makedirs(folder, exist_ok=True)
    raw = os.path.join(folder, "cover-in" + (".png" if data[:4] == b"\x89PNG" else ".jpg"))
    with open(raw, "wb") as f:
        f.write(data)
    made = []
    try:
        r = subprocess.run(["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", raw], capture_output=True, text=True)
        size = [int(l.split(":")[1]) for l in r.stdout.splitlines() if "pixel" in l and l.split(":")[1].strip().isdigit()]
        if r.returncode or len(size) != 2 or min(size) < 1:
            return ""
        for name, fit in (("artwork.jpg", ["-Z", "800"] if max(size) > 800 else []),
                          ("artwork_m.jpg", ["-z", "240", "240"]), ("artwork_s.jpg", ["-z", "80", "80"])):
            out = os.path.join(folder, name)
            r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", *fit, raw, "--out", out], capture_output=True)
            made.append(out)
            if r.returncode or not os.path.isfile(out) or not os.path.getsize(out):
                for f in made:  # nothing half-made is left behind
                    if os.path.isfile(f):
                        os.remove(f)
                return ""
    finally:
        os.remove(raw)
    return rel


def sync(db, job, models, running, db_file):
    src = job["src"]
    songs = [s for s in job["songs"] if s["rel"].lower().endswith(KINDS)]
    skipped = len(job["songs"]) - len(songs)
    path = {s["rel"]: os.path.join(src, s["rel"]) for s in songs}
    songs = [s for s in songs if os.path.isfile(path[s["rel"]])]
    have = {nfc(c.FolderPath): c for c in db.get_content().all() if c.FolderPath}
    # A song he threw out on the page ("Delete", "Don't get this song": dj.py's forget list) leaves rekordbox too, its
    # cues and playlist places with it: only a row in the music folder, on the list, whose file is gone from the Mac.
    root = nfc(os.path.join(src, ""))
    gone = [have.pop(p) for p in sorted({nfc(f) for f in job.get("forget") or []})
            if p in have and p.startswith(root) and not os.path.exists(p)]
    # one of the same song twice (twins.py): its row hands everything you gave it to the copy that stays, first
    to = {nfc(g): nfc(k) for g, k in (job.get("handover") or {}).items()}
    twinned = {nfc(p) for p in job.get("twins") or []}  # (not a leftover row of a file that became another)
    # A leftover of a file that became another (shown.left: on the hand-over list, not a twin) is joined like any old
    # row (merges below: its grid kept, or the row left beside the song when joining would lose something of his).
    lefts = [c for c in gone if nfc(c.FolderPath) in to and nfc(c.FolderPath) not in twinned
             and have.get(to[nfc(c.FolderPath)]) is not None]  # (its song's row there before this run: shown.left)
    gone = [c for c in gone if c not in lefts]
    late = [c for c in gone if nfc(c.FolderPath) in to]
    kept, passed = [], {}  # (a copy whose kept copy has no row here; {its row: the row that took its places})
    tombs, revive = {}, {nfc(p) for p in job.get("revive") or []}  # (a merged-away copy's row: TOMBS)
    # ...unless its row holds something of yours a merge would lose (twins.apart): a beat grid of its own, a place in
    # a hot cue bank list. Then both rows stay and twins.py brings its file back as a question; after his Yes
    # (job["sure"]) it goes, its bank-list places moved to the copy that stays.
    sure, held, stays = {nfc(p) for p in job.get("sure") or []}, {}, []
    # A file that moved inside the music folder (dj.py's "was") is the same track at a new place: its row follows,
    # cues and all, instead of a second row being added beside one whose file is gone.
    moved = []
    for s in songs:
        old, now = nfc(os.path.join(src, s["was"])) if s.get("was") else "", nfc(path[s["rel"]])
        if old in have and now not in have:
            have[now] = have.pop(old)
            moved.append((now, have[now], s))
    # An older row whose file is gone (the song moved, was renamed or became another kind of file, and its row was
    # left behind) is the same song: re-pointed to its file when that has no row, else folded into the live row,
    # his lists, cues and rating kept (merge()). One with no file anywhere is listed for the page's Clear
    # (job["dead"]), which queues it on the forget list above.
    renamed = {nfc(a): nfc(b) for a, b in (job.get("renamed") or {}).items()}
    steps = {nfc(a): b for a, b in (job.get("steps") or {}).items()}
    by_song = {nfc(path[s["rel"]]): s for s in songs}
    found, lost = left_behind({p: c for p, c in have.items() if p.startswith(root) and not os.path.exists(p)},
                        renamed, songs, path) if os.path.isdir(src) else ([], [])
    merges = []
    for old, c, now in found:  # (not `to`: that is the twins' hand-over map above)
        if now not in have:
            have[now] = have.pop(old)
            moved.append((now, c, by_song[now]))
        elif have[now] is not c:
            merges.append((have.pop(old), have[now]))
    for c in lefts:
        k = have.get(to[nfc(c.FolderPath)])
        if k is not None and k is not c and all(d is not c for d, _ in merges):
            merges.append((c, k))
        else:
            have[nfc(c.FolderPath)] = c  # (no row of the song's to join: it stays as it is)
    def listed(rows):
        return [{"path": c.FolderPath, "title": c.Title or "", "artist": c.Artist.Name if c.Artist is not None else ""}
                for c in rows]
    try:  # (cleared on the page and still waiting for rekordbox to close: listed until they've gone, for Undo)
        with open(job["dead"]) as f:
            was = {nfc(r["path"]) for r in json.load(f)}
    except (KeyError, OSError, ValueError, TypeError):
        was = set()
    if job.get("dead"):
        coming = {nfc(p) for p in job.get("coming") or []}  # (thrown back and to get again: its row waits for it)
        keep_json(job["dead"], listed([c for c in lost if nfc(c.FolderPath) not in coming]
                                      + [c for c in gone if nfc(c.FolderPath) in was]))

    def genre_of(c):
        return c.Genre.Name if c.Genre is not None else ""
    # What needs doing, worked out before anything is touched.
    new = [s for s in songs if nfc(path[s["rel"]]) not in have]
    regenre = [s for s in songs if nfc(path[s["rel"]]) in have and s.get("genres")
               and genre_of(have[nfc(path[s["rel"]])]) != s["genres"][0]]
    # a name fixed on the page (naming.py): the row follows only where it still shows the old one
    rename = [(s, f) for s in songs for c in [have.get(nfc(path[s["rel"]]))] if c is not None
              for f in [naming.follows(s, c.Title, c.Artist.Name if c.Artist is not None else "")] if f]
    # The tempo in rekordbox's list is the one in its own beat grid (what plays when the song is loaded). A song
    # The Crate added showed The Crate's count there, and kept showing it after rekordbox analysed the song and
    # found another: such a row is put right. A song rekordbox hasn't analysed shows the tempo settled for it
    # (tempo.py), or none. A grid whose tempo changes along the song is rekordbox's to sum up: left alone.
    file = db_file or str(db.engine.url.database)
    grids, retempo = os.environ.get("REKORDBOX_SHARE") or os.path.join(os.path.dirname(file), "share"), []
    m = getattr(models, "DjmdSongHotCueBanklist", None)
    banked = {str(r.ContentID) for r in db.query(m).all()} if m is not None else set()

    def rel_of(c):
        return nfc(c.FolderPath)[len(root):]

    def fact(c):
        """What a row holds that's his (twins.facts): a place in a hot cue bank list, its beat grid."""
        out = {"bank": 1} if str(c.ID) in banked else {}
        dat = grids + c.AnalysisDataPath if c.AnalysisDataPath else ""
        try:
            with open(dat, "rb") as f:
                g = gridedit.pqtz_of(f.read())
            out["grid"] = list(g) if g else ("vary" if tempo.grid(dat) else None)
        except (OSError, ValueError):
            pass
        return {k: v for k, v in out.items() if v}

    # An old row is folded into the song's row with all that's his (merge()). Its beat grid, where it isn't the
    # song's (twins.near, on the new file's clock: lag()), is never thrown away: its analysis files are kept as they
    # are and the grid goes to grid-history.json ("older": the song's ⋯ menu, Use it, puts it on the song as if set
    # on the page; Undo there brings the song's own back). The song keeps its own grid. An old row stays as it is,
    # beside the song's row (never folded in nor listed for Clear: rekordbox-facts.json "apart", shown by health.py
    # as his to settle), where folding it would lose something of his: a place in a hot cue bank list (its entries
    # hold that file's own cue points), censor spots on both rows, or a grid with nowhere to keep it.
    censor = getattr(models, "DjmdActiveCensor", None)

    def censored(c):  # (his censor spots: the live row's own would be kept and the old row's lost)
        return censor is not None and db.query(censor).filter_by(ContentID=c.ID).first() is not None
    at_now = {str(c.ID): c.FolderPath for c in db.get_content().all()} if job.get("dir") else {}
    rows = set(at_now)
    if job.get("dir"):  # (a join cut short after its grids were written down: kept where its row went, else let go)
        gridedit.settle_older(job["dir"], lambda e: e.get("row") not in rows)
    apart, older, shifts = {}, {}, {}
    final = {id(have[p]): p for p in by_song if p in have}  # (an old row moved to its song this run: the song's path)
    import mp3clock
    clock = {nfc(k): v for k, v in (mp3clock.load(job["dir"]) if job.get("dir") else {}).items()}  # (kept under
    # the file's own spelling, which macOS may give decomposed: lag() looks songs up in NFC)
    far = behind_cover(job.get("dir"))
    # A row moved onto a file that starts at another time keeps its cues and grid where they were (on the old file's
    # clock). That stays true after this run, when its place is the song's: written down (clock-off.json, by row) so
    # no old row is ever joined into it on the new file's clock, this run or any later one.
    offs = os.path.join(job["dir"], CLOCK_OFF) if job.get("dir") else ""
    try:
        with open(offs) as f:
            off = {k: v for k, v in json.load(f).items() if k in rows}
    except (OSError, ValueError, AttributeError):
        off = {}
    pend, blind = None, False
    if offs and os.path.exists(offs + PENDING):  # (a run whose move was in but whose clock-off.json couldn't be
        try:  # written: its rows' clocks, kept beside it before the commit, stand where the row is at that place now)
            with open(offs + PENDING) as f:
                pend = json.load(f)
        except OSError:  # (can't be read now: kept as it is, and no row is joined nor moved on a clock it may hold,
            blind = True  # till a run reads it, Codex)
        except ValueError:
            pend = {}
        if isinstance(pend, dict):
            off.update({k: v[0] for k, v in pend.items() if k in rows and k not in off and isinstance(v, list)
                        and len(v) == 2 and nfc(at_now.get(k) or "") == nfc(v[1] or "")})
        try:  # (written down for good now; if it can't be, it stays pending and this run still keeps them apart)
            if blind:
                raise OSError("the pending note couldn't be read")
            with open(offs + ".tmp", "w") as f:
                json.dump(off, f, indent=1, sort_keys=True)
            os.replace(offs + ".tmp", offs)
            os.remove(offs + PENDING)
            pend = None
        except OSError:
            pass
    was_off, staged = dict(off), {}
    for c in [have[p] for p in by_song if p in have]:
        p = final.get(id(c))
        if str(c.ID) in off or not p or nfc(p) == nfc(c.FolderPath or ""):
            continue
        o = lag(c, c, renamed, steps, p, clock, src, far)
        if o != 0 and (fact(c).get("grid") or timed(db, models, c)):
            off[str(c.ID)] = o
            staged[str(c.ID)] = (o, p)  # (written down only once the row's move is in the library: keep_offs)

    def keep_offs(at=None):  # (at: {row: its place now}, after a failure that may follow a commit; None: committed)
        now = {**was_off, **{k: o for k, (o, p) in staged.items() if at is None or nfc(at.get(k) or "") == nfc(p)}}
        if offs and (now != was_off or pend is not None):
            with open(offs + ".tmp", "w") as f:
                json.dump(now, f, indent=1, sort_keys=True)
            os.replace(offs + ".tmp", offs)
        if offs and at is None and (staged or pend is not None):  # (in for good: the note kept for a failure goes)
            try:
                os.remove(offs + PENDING)
            except FileNotFoundError:
                pass

    def stage_offs():  # (before the commit: if clock-off.json can't be written after it, the next run still knows)
        if offs and blind and (staged or any(nfc(n) != nfc(at_now.get(str(c.ID)) or "") for n, c, _ in moved)):
            # (any row moved, one with no new clock too: the note's place for it would no longer match, Codex)
            raise OSError(f"{CLOCK_OFF}{PENDING} couldn't be read, so no row was moved; the next sync tries again")
        if offs and staged:
            carry = pend if isinstance(pend, dict) else {}  # (an earlier move's, not settled yet: kept with these, Codex)
            with open(offs + PENDING + ".tmp", "w") as f:
                json.dump({**carry, **{k: [o, p] for k, (o, p) in staged.items()}}, f, indent=1, sort_keys=True)
            os.replace(offs + PENDING + ".tmp", offs + PENDING)
    for d, l in merges:
        g, k = fact(d).get("grid"), fact(l).get("grid")
        shifts[d] = shift = lag(d, l, renamed, steps, final.get(id(l)), clock, src, far)
        mine = lambda c: 0 if str(c.ID) not in off else (off[str(c.ID)] if off[str(c.ID)] is not None else 1)
        own = mine(l) or mine(d) or blind  # (either row's cues on another file's clock than its own: lag() can't see
        # it; or the pending note of where they are couldn't be read)
        if fact(d).get("bank"):
            apart[d] = "a place in a hot cue bank list, which holds that file's own cue points"
        elif censored(d) and censored(l):
            apart[d] = "censor spots of yours on both rows"
        elif own != 0 and (g or timed(db, models, d)):
            # (the row it would join, or the old row itself, came from another kind of file, its own cues and grid
            # still on that file's clock: the two can't be lined up surely, so neither is changed)
            apart[d] = "cues or a beat grid, and the song's row came from a file that starts at another time"
        elif shift is None and (g or timed(db, models, d)):
            apart[d] = "cues or a beat grid on an MP3 whose start can't be known now (its file is gone)"
        elif not g:
            continue
        else:
            g = g if g == "vary" else [g[0], g[1] + shift]
            if g != "vary" and isinstance(k, list) and gridedit.same(tuple(g), tuple(k)):
                continue  # (the song's own grid: tempo to 0.01, downbeat within 2 ms)
            if not job.get("dir"):
                apart[d] = "a beat grid that isn't the song's"
            else:
                older[d] = g
    spots = set()  # (live rows that will hold censor spots: their own, or an old row's joined before)
    for d, l in merges:
        if d in apart:
            continue
        if censored(d) and (censored(l) or l.ID in spots):
            apart[d] = "censor spots of yours on both rows"
            older.pop(d, None)
        elif censored(d):
            spots.add(l.ID)
    merges = [(d, l) for d, l in merges if d not in apart]

    def note():  # for twins.py's next look (written whole, then swapped in); read only, so also while rekordbox is open
        if not job.get("facts"):
            return
        rows = {rel_of(c): fact(c) for c in list(have.values()) + stays if nfc(c.FolderPath or "").startswith(root)}
        with open(job["facts"] + ".tmp", "w") as f:
            json.dump({"songs": {r: v for r, v in rows.items() if v}, "held": held,
                       "apart": {nfc(d.FolderPath): why for d, why in apart.items()}}, f, indent=1, sort_keys=True)
        os.replace(job["facts"] + ".tmp", job["facts"])
    for s in songs:
        c = have.get(nfc(path[s["rel"]]))
        if c is None:
            continue
        dat = grids + c.AnalysisDataPath if c.AnalysisDataPath else ""
        if dat and os.path.isfile(dat):
            b = tempo.grid(dat, steady=True)
            if not b:
                continue
        elif not c.Analysed:
            b = int(round(float(s.get("bpm") or 0) * 100))
        else:
            continue
        if b != (c.BPM or 0):
            retempo.append((c, b))
    wanted = [(nfc(n), [r for r in rels if r in path and os.path.isfile(path[r])]) for n, rels in job["lists"]]
    wanted = [(n, r) for n, r in wanted if r]
    top = db.get_playlist(Name=FOLDER, ParentID="root", Attribute=1).first()
    kids = sorted(db.get_playlist(ParentID=top.ID).all(), key=lambda p: p.Seq) if top else []

    def songs_of(p):  # (read afresh: a playlist's Songs list isn't brought up to date within a change)
        m = models.DjmdSongPlaylist
        return sorted(db.query(m).filter(m.PlaylistID == p.ID).all(), key=lambda x: x.TrackNo or 0)

    def members(p):
        return [str(sp.ContentID) for sp in songs_of(p)]

    def ids(w):
        return [(n, [str(have[nfc(path[r])].ID) for r in rels if nfc(path[r]) in have]) for n, rels in w]
    # The lists in The Crate's folder follow what you did there (ledger.py): a song you put in or took out, your
    # order, a list you deleted or made stay as you left them. (job["backups"] sits in the app's folder)
    app = os.path.dirname(os.path.abspath(job["backups"]))
    prop = db.query(models.DjmdProperty).first()  # (this very library: one made anew, reset or on a new Mac, has
    key = "rekordbox@" + str(prop.DBID) if prop is not None and prop.DBID else "rekordbox"  # another, and starts fresh)
    rec = ledger.one(app, key)
    look = copy.deepcopy(rec)

    def orders():  # (the order he gave a list in any library: listorder.py)
        return dict(ids([(nfc(n), [r for r in rels if r in path]) for n, rels in (job.get("order") or {}).items()]))
    # energy (energy.py): "Energy N" in a row's Comment, as Lexicon writes it, only where the Comment is empty or still
    # holds exactly what The Crate wrote there last, and the song's own file has no comment (one you cleared in
    # rekordbox stays clear); one you typed (an "Energy N" of yours becomes your rating) stays
    looked, recomment = energy.Look(app, key), []
    for s in songs:
        c = have.get(nfc(path[s["rel"]]))
        if c is None:
            continue
        cur = c.Commnt or ""
        want = looked.row(s, cur)
        if want is not None:
            recomment.append((s["rel"], cur, want))
    looked.keep()
    current = [(nfc(p.Name), members(p)) for p in kids]
    plan = ledger.plan(look, current, ids(wanted), (), (), {str(c.ID) for c in gone} | {str(d.ID) for d, _ in merges},
                       {str(d.ID): str(l.ID) for d, l in merges}, orders()) if top else ([], [])
    # your own playlists (myplaylists.py): their own folder, "My playlists", the same as in The Crate
    # (None: your playlists couldn't be read this time, so their folder is left exactly as it is)
    skip_mine = job.get("mine") is None
    mine = [(i, nfc(n), [r for r in rels if r in path and os.path.isfile(path[r])]) for i, n, rels in job.get("mine") or []]

    def own_ids():
        return [(i, n, [str(have[nfc(path[r])].ID) for r in rels if nfc(path[r]) in have]) for i, n, rels in mine]

    def own_folder(r):  # (only the folder The Crate made: one of yours called "My playlists" is never touched)
        tops = {str(p.ID): p for p in db.get_playlist(ParentID="root").all()}
        i, name = ledger.mine_folder(r, {i: p.Name for i, p in tops.items()})
        return (tops[i] if i is not None else None), name
    own, _ = own_folder(look.setdefault("mine", {}) if not skip_mine else {})
    own_kids = sorted(db.get_playlist(ParentID=own.ID).all(), key=lambda p: p.Seq) if own else []
    own_current = [(nfc(p.Name), members(p)) for p in own_kids]
    own_plan = ledger.mine(look.get("mine", {}), own_current, own_ids()) if own or mine else ([], [], [])
    lists_due = bool(new) or (top is None and "lists" not in rec and bool(wanted)) or (
        top is not None and (bool(plan[1]) or plan[0] != current)) or (own is None and ledger.makes(mine)) or (
        own is not None and (bool(own_plan[1]) or bool(own_plan[2]) or own_plan[0] != own_current))
    same_lists, stale = not lists_due, []
    # covers: tracks whose file carries one and whose row has none yet
    arts = {s["rel"]: a for s in songs if not getattr(have.get(nfc(path[s["rel"]])), "ImagePath", "")
            for a in [art(path[s["rel"]])] if a}
    if not new and not regenre and same_lists and not stale and not arts and not moved and not rename and not retempo \
            and not gone and not merges and not recomment:
        if top is not None or own is not None:
            ledger.keep(app, key, look)  # (the first look's record)
        note()
        return ""
    if running():
        note()
        return "rekordbox is open, so its library was left alone; it catches up when you close it"
    # Covers for tracks already in the library are made first: a picture that can't be read drops out here, so it
    # never counts as something to do (no backup and no write, run after run, for nothing).
    share, covers = os.path.join(os.path.dirname(file), "share"), {}
    for rel in [r for r in arts if nfc(path[r]) in have]:
        c = have[nfc(path[rel])]
        where = cover(share, str(c.UUID), arts.pop(rel)) if c.UUID else ""
        if where:
            covers[rel] = where
    if not new and not regenre and same_lists and not stale and not covers and not moved and not rename and not retempo \
            and not gone and not merges and not recomment:
        if top is not None or own is not None:
            ledger.keep(app, key, look)
        note()
        return ""
    saved = backup(file, job["backups"])

    def named(get, add, name):
        if not name:
            return None
        got = get(Name=name).first()
        return (got or add(name)).ID
    keys = {k.ScaleName: k.ID for k in db.get_key().all()}

    def key_id(name):
        if not name:
            return None
        if name not in keys:
            seq = max([k.Seq or 0 for k in db.get_key().all()] or [0]) + 1
            k = models.DjmdKey.create(ID=str(db.generate_unused_id(models.DjmdKey)), ScaleName=name, Seq=seq,
                                      UUID=str(__import__("uuid").uuid4()))
            db.add(k)
            db.flush()
            keys[name] = k.ID
        return keys[name]
    keeps = []  # (what an old row held that the song's row has its own of: grid-history.json, written before the
    # commit (pending) so a row is never gone without them; a write that fails stops the join; settled once it's in)
    token = f"{os.getpid()}-{time.time():.6f}"
    wrote, mine_pend = {}, None  # (energy: the comments written, kept once the library holds them; mine_pend:
    # energy.unpend. Not "pend": that is the clock note's, above)
    settled = []  # (merged-away copies whose rows got back what their tombs held: revived)
    try:
        if gone:
            for c in gone:
                if c not in late:  # (only taken out, no merge: an Undo puts it back while its file is there)
                    forget(db, models, c, drop=c.FolderPath)
            db.flush()
            db.session.expire_all()  # playlists re-read without the rows just taken out
        if merges:
            import cues
            recue = []
            dest = {id(have[p]): s["rel"] for p, s in by_song.items() if p in have}  # (its row may move there later)
            for dead, live in merges:
                e = keep_older(db, models, grids, job.get("dir"), dead, live, older.get(dead), shifts[dead])
                if e:
                    e["rel"], e["pending"] = dest.get(id(live)) or rel_of(live), token
                    keeps.append(e)
                if merge(db, models, dead, live, grids, shifts[dead], fact(dead).get("grid")):
                    recue.append(live)
            db.flush()
            if recue:  # (rekordbox's own copy of each song's cue list, made afresh from its cue rows)
                cues.mac_write(db, {str(c.ID): {"id": c.ID, "uuid": c.UUID, "rows": {}} for c in recue},
                               {str(c.ID): {} for c in recue})
            db.session.expire_all()
        for now, c, s in moved:
            c.FolderPath = now
            if os.path.splitext(now)[1].lower() != os.path.splitext(c.FileNameL or now)[1].lower():
                # another kind of file with the same sound (a FLAC that is now an AIFF, aiff.py)
                c.FileType = TYPES.get(os.path.splitext(now)[1].lower(), c.FileType)
                c.FileSize, c.BitRate = os.path.getsize(now), int(s.get("bitrate") or 0) or c.BitRate
            c.FileNameL = os.path.basename(now)
        for s in new:
            year = str(s.get("year") or "")
            c = db.add_content(
                path[s["rel"]], Title=s.get("title") or "",
                ArtistID=named(db.get_artist, db.add_artist, s.get("artist")),
                AlbumID=named(db.get_album, db.add_album, s.get("album")),
                GenreID=named(db.get_genre, db.add_genre, (s.get("genres") or [""])[0]),
                KeyID=key_id(s.get("musical_key")), BPM=int(round(float(s.get("bpm") or 0) * 100)),
                Length=int(round(s.get("length") or 0)), BitRate=int(s.get("bitrate") or 0),
                SampleRate=int(s.get("rate") or 0), ReleaseYear=int(year) if year.isdigit() else 0,
                Commnt=s.get("comment") or s.get("energy_tag") or "", Analysed=0, Rating=0, ColorID="0", DJPlayCount=0, FileNameS="",
                ModifiedByRBM="", DeliveryControl="on", TrackNo=0, DiscNo=0, OrgFolderPath="", ImagePath="",
                ServiceID=0, VideoAssociate="0", LyricStatus=0)
            have[nfc(path[s["rel"]])] = c
            if not s.get("comment") and s.get("energy_tag"):
                wrote[s["rel"]] = s["energy_tag"]
        for s in regenre:
            have[nfc(path[s["rel"]])].GenreID = named(db.get_genre, db.add_genre, s["genres"][0])
        for c, b in retempo:
            c.BPM = b
        for s, f in rename:
            c = have[nfc(path[s["rel"]])]
            if "title" in f:
                c.Title = f["title"]
            if "artist" in f:
                c.ArtistID = named(db.get_artist, db.add_artist, f["artist"])
        db.flush()
        for c in late:  # (after the new rows: the copy that stays may have come in this very run)
            k = have.get(to[nfc(c.FolderPath)])
            if k is None:  # no row to take what you gave it (say a kind of file rekordbox doesn't play): it stays
                kept.append(c)
                continue
            if k is not c and nfc(c.FolderPath) in twinned and nfc(c.FolderPath) not in sure:
                why = twins.apart(fact(c), fact(k), twins.fresh(job.get("dir") or "", rel_of(c)))
                if why:
                    held[rel_of(c)] = why
                    stays.append(c)
                    continue
            if k is not c:
                t = tomb_of(db, models, c, k) if nfc(c.FolderPath) in twinned else None
                bank = getattr(models, "DjmdSongHotCueBanklist", None)
                for b in db.query(bank).filter_by(ContentID=c.ID).all() if bank is not None else []:
                    b.ContentID = k.ID  # (his Yes: the place in the bank list goes with the song)
                hand_over(db, models, c, k)
                if t is not None:  # (what his Undo puts back on the copy when its file comes back: twins.back)
                    tombs[nfc(c.FolderPath)] = sealed(db, models, t, k)
                passed[str(c.ID)] = str(k.ID)
            forget(db, models, c)
        gone = [c for c in gone if c not in kept and c not in stays]
        if late:
            db.flush()
            db.session.expire_all()
        for rel, data in arts.items():  # the tracks just added
            c = have[nfc(path[rel])]
            where = cover(share, str(c.UUID), data) if c.UUID else ""
            if where:
                covers[rel] = where
        for rel, where in covers.items():
            have[nfc(path[rel])].ImagePath = where
        from sqlalchemy import inspect as _state
        for rel, seen, want in recomment:  # (after the joins: a row that took an old row's comment, or went, is left)
            c = have.get(nfc(path[rel]))
            if c is None or _state(c).deleted or _state(c).detached or (c.Commnt or "") != seen:
                continue
            c.Commnt = want
            wrote[rel] = want
        def lay(parent, final, kid):  # each list in its place, only the differences written
            for i, (n, keys) in enumerate(final, 1):
                p = kid.get(n)
                if p is None:
                    p = kid[n] = db.create_playlist(n, parent=parent, seq=i)
                elif p.Seq != i:
                    db.move_playlist(p, seq=i)
                db.flush()
                if members(p) == keys:
                    continue
                out = [sp for sp in songs_of(p) if str(sp.ContentID) not in keys]
                for sp in out:
                    drop_song(db, models, sp)
                db.flush()
                there = set(members(p))
                for k in keys:
                    if k not in there:
                        db.add_to_playlist(p, k)
                db.flush()
                for j, k in enumerate(keys, 1):
                    sp = next(x for x in songs_of(p) if str(x.ContentID) == k)
                    if sp.TrackNo != j:
                        db.move_song_in_playlist(p, sp, j)
                db.flush()
        # The Crate's folder is made once (not again if you deleted it); in it, only the differences are written: a
        # song in or out, the order. Never a list laid out again, never one of yours touched.
        if top is None and wanted and "lists" not in rec:
            top = db.create_playlist_folder(FOLDER)
        lists_now = 0
        if top is not None:
            db.flush()
            kids = sorted(db.get_playlist(ParentID=top.ID).all(), key=lambda p: p.Seq)
            current = [(nfc(p.Name), members(p)) for p in kids]
            final, delete = ledger.plan(rec, current, ids(wanted), {str(have[nfc(path[s["rel"]])].ID) for s in new},
                                        (), {str(c.ID) for c in gone} | {str(d.ID) for d, _ in merges},
                                        {**passed, **{str(d.ID): str(l.ID) for d, l in merges}}, orders())
            kid = {nfc(p.Name): p for p in kids}
            for n in delete:  # a list The Crate made that holds nothing of yours any more
                db.delete_playlist(kid.pop(n))
                db.flush()
            lay(top, final, kid)
            lists_now = len(final)
        own_rec = rec.setdefault("mine", {}) if not skip_mine else {}
        own, own_name = own_folder(own_rec)
        if ledger.makes(mine) and own is None:
            own = db.create_playlist_folder(own_name)
            db.flush()
            ledger.mine_made(own_rec, own.ID, own_name)
        if own is not None:  # your own playlists: renamed, deleted, in order, as in The Crate
            kids = sorted(db.get_playlist(ParentID=own.ID).all(), key=lambda p: p.Seq)
            final, delete, renames = ledger.mine(own_rec, [(nfc(p.Name), members(p)) for p in kids], own_ids())
            kid = {nfc(p.Name): p for p in kids}
            for old, n in renames:
                db.rename_playlist(kid[old], n)
                kid[n] = kid.pop(old)
                db.flush()
            for n in delete:
                db.delete_playlist(kid.pop(n))
                db.flush()
            lay(own, final, kid)
        settled = revived(db, models, have, revive, tomb_file(job), grids, {top, own}) if revive else []
        if running():  # (opened since the look above: it would write over all of this)
            db.rollback()
            note()
            return "rekordbox is open, so its library was left alone; it catches up when you close it"
        if keeps:
            gridedit.keep_older(job["dir"], keeps)  # (raises when it can't be written: nothing is joined)
        stage_offs()  # (raises when it can't be written: nothing is moved)
        bury(job, tombs)  # (before the commit: a row that went always has its tomb; one that didn't is let go later)
        mine_pend = energy.pending(app, key, wrote)  # (just before: a run stopped after the commit still knows them as its own)
        db.commit()
    except Exception:
        db.rollback()
        if mine_pend is not None:  # (pyrekordbox commits, then writes its playlist file: a row may hold its comment all the same)
            try:
                said_now = {nfc(c.FolderPath): c.Commnt or "" for c in db.get_content().all() if c.FolderPath}
                holds = {r for r, t in wrote.items() if r in path and said_now.get(nfc(path[r])) == t}
            except Exception:
                holds = set(wrote)  # (can't tell: all left pending, as The Crate's)
            energy.unpend(app, key, wrote, mine_pend, holds)
        if staged:  # (pyrekordbox commits, then writes its playlist file: a row moved all the same keeps its clock)
            try:
                keep_offs({str(c.ID): c.FolderPath for c in db.get_content().all()})
            except Exception:
                pass
        if keeps:  # (pyrekordbox commits, then writes its playlist file: a failure there may follow a commit)
            try:
                rows = {str(c.ID) for c in db.get_content().all()}
                gridedit.settle_older(job["dir"], lambda e: e.get("row") not in rows, token)
            except Exception:
                pass  # (left pending: the next sync settles it by whether its row is still there)
        raise
    keep_offs()
    if settled:
        bury(job, {}, settled)
    unsettled = ""
    if keeps:
        try:
            gridedit.settle_older(job["dir"], lambda e: True, token)
        except OSError as e:  # (written, only not marked settled: the next sync settles it)
            unsettled = f"; PROBLEM: the older beat grids kept couldn't be marked settled ({e}); the next sync does it"
    ok = db.session.execute(__import__("sqlalchemy").text("PRAGMA integrity_check")).scalar()
    if ok != "ok":
        raise RuntimeError(f"the library didn't pass its check after the change; the copy from before is {saved}")
    ledger.keep(app, key, rec)  # what The Crate put where, once it is in the library (never before)
    energy.mark(app, key, wrote)
    if job.get("dead") and gone:
        keep_json(job["dead"], listed(lost))
    note()
    said = f"{len(have_crate(have, path))} tracks in the library ({len(new)} new), {lists_now} playlists in \"{FOLDER}\""
    if moved:
        said += f"; {len(moved)} followed to where their file{'s are' if len(moved) != 1 else ' is'} now"
    if covers:
        said += f"; {len(covers)} cover{'s' if len(covers) != 1 else ''} added"
    if rename:
        said += f"; {len(rename)} name{'s' if len(rename) != 1 else ''} put right"
    if retempo:
        said += f"; {len(retempo)} tempo{'s' if len(retempo) != 1 else ''} put right"
    if older:
        said += f"; {len(older)} older beat grid{'s' if len(older) != 1 else ''} kept (the song's ⋯ menu: Use it)"
    if merges:
        said += f"; {len(merges)} old row{'s' if len(merges) != 1 else ''} joined to {'their songs' if len(merges) != 1 else 'its song'}"
    if wrote:
        said += f"; {len(wrote)} energy rating{'s' if len(wrote) != 1 else ''} written"
    said += unsettled
    if apart:
        said += (f"; {len(apart)} old row{'s' if len(apart) != 1 else ''} left beside {'their songs' if len(apart) != 1 else 'its song'}"
                 " (something of yours a join would lose: Health shows them)")
    if gone:
        said += f"; {len(gone)} thrown-out song{'s' if len(gone) != 1 else ''} taken out"
    if skipped:
        said += f"; {skipped} left out (a file type rekordbox doesn't play)"
    if held:
        said += f"; {len(held)} copy of a song twice kept for now (yours in it: a beat grid or a bank list): asked on the page"
    if kept:
        said += (f"; PROBLEM: {len(kept)} copy of a song twice kept (the copy that stays has no row here to take "
                 f"its playlists): {', '.join(os.path.basename(c.FolderPath or '') for c in kept[:3])}")
    return said


# Every table that points at a track: its rows go with it. Those with a place in a list (TrackNo) close the gap
# after, as rekordbox's own "remove from playlist" does, without a commit part-way.
PARENT = {"DjmdSongPlaylist": "PlaylistID", "DjmdSongHistory": "HistoryID", "DjmdSongHotCueBanklist": "HotCueBanklistID",
          "DjmdSongMyTag": "MyTagID", "DjmdSongRelatedTracks": "RelatedTracksID", "DjmdSongSampler": "SamplerID"}
POINTS = ["ContentActiveCensor", "ContentCue", "ContentFile", "DjmdActiveCensor", "DjmdCue", "DjmdMixerParam",
          "DjmdSongTagList"] + list(PARENT)


LINKS = {"DjmdSongPlaylist": "PlaylistID", "DjmdSongMyTag": "MyTagID", "DjmdSongHistory": "HistoryID"}


def _folded(*a, **k):
    """Sync history notes a merge's or a forget's own (safesync.folded): the sync's Undo leaves it as it is."""
    try:
        import safesync
    except ImportError:
        return
    safesync.folded(*a, **k)


def hand_over(db, models, c, k):
    """The copy that stays (k) takes what you gave the one that goes (c): its place in every playlist, yours and
    The Crate's, at the same position (the very row, re-pointed), its My Tags and history, and its rating, colour,
    comment and play count where k has none. A list or tag that already holds k keeps k's own place."""
    _folded("mac", gone=c.ID, live=k.ID)
    for name, col in LINKS.items():
        m = getattr(models, name, None)
        if m is None:
            continue
        there = {getattr(r, col) for r in db.query(m).filter_by(ContentID=k.ID).all()}
        for r in db.query(m).filter_by(ContentID=c.ID).all():
            if getattr(r, col) not in there:
                r.ContentID = k.ID
                there.add(getattr(r, col))
    if not k.Rating and c.Rating:
        k.Rating = c.Rating
    if str(k.ColorID or "0") == "0" and str(c.ColorID or "0") != "0":
        k.ColorID = c.ColorID
    if not (k.Commnt or "").strip() and (c.Commnt or "").strip():
        k.Commnt = c.Commnt
    if int(c.DJPlayCount or 0) > int(k.DJPlayCount or 0):
        k.DJPlayCount = c.DJPlayCount
    db.flush()


TOMBS = "rekordbox-tombs.json"  # {path: what the row of a merged-away copy held}: its Undo brings it back
KEEPS = ("Rating", "ColorID", "Commnt", "DJPlayCount")  # (what hand_over gives the copy that stays)


def tomb_file(job):
    return os.path.join(job["dir"], TOMBS) if job.get("dir") else ""


def tomb_of(db, models, c, k):
    """What the row of a copy about to go (c) holds that rekordbox alone keeps, taken before hand_over: its rating,
    colour, comment and play count, its analysis, and its place in every playlist, My Tag, history and hot cue bank
    list (its cues come back through The Crate's own: dupes.unput)."""
    plain = lambda v: v if isinstance(v, (int, float, str)) or v is None else str(v)
    t = {"row": str(c.ID), "keep": str(k.ID), "was": {f: plain(getattr(c, f, None)) for f in KEEPS},
         "kept": {f: plain(getattr(k, f, None)) for f in KEEPS}, "links": [], "bank": [],
         "analysis": {f: plain(getattr(c, f, None)) for f in ("Analysed", "AnalysisDataPath", "BPM", "KeyID")}}
    for name, col in list(LINKS.items()) + [("DjmdSongHotCueBanklist", "HotCueBanklistID")]:
        m = getattr(models, name, None)
        for r in db.query(m).filter_by(ContentID=c.ID).all() if m is not None else []:
            t["bank" if name == "DjmdSongHotCueBanklist" else "links"].append(
                [name, str(r.ID), str(getattr(r, col)), int(r.TrackNo or 0)])
    return t


def sealed(db, models, t, k):
    """tomb_of()'s record once hand_over ran: which places moved to k (the very row) and which go with the row,
    and what k took ("set")."""
    for x in t["links"] + t["bank"]:
        r = db.query(getattr(models, x[0])).filter_by(ID=x[1]).first()
        x.append(bool(r is not None and str(r.ContentID) == str(k.ID)))
    t["set"] = {f: getattr(k, f, None) for f in KEEPS if getattr(k, f, None) != t["kept"][f]}
    t["set"] = {f: v if isinstance(v, (int, float, str)) or v is None else str(v) for f, v in t["set"].items()}
    t["at"] = int(time.time())
    return t


def bury(job, tombs, done=()):
    """The tombs file: tombs added, those revived (done) taken off. Written whole, then swapped in."""
    p = tomb_file(job)
    if not p or not (tombs or done):
        return
    try:
        with open(p) as f:
            have = json.load(f)
        have = have if isinstance(have, dict) else {}
    except (OSError, ValueError):
        have = {}
    have = {k: v for k, v in {**have, **tombs}.items() if k not in set(done)}
    with open(p + ".tmp", "w") as f:
        json.dump(have, f, indent=1, sort_keys=True)
    os.replace(p + ".tmp", p)


def revived(db, models, have, revive, file, share, crate):
    """A merged-away copy whose file came back (twins.back, its Undo) and has a new row now: the row gets back what
    its tomb holds. Its rating, colour, comment and play count (the copy that stays gives back what it took, while
    it still has it); its analysis, while its files are there and its new row wasn't analysed again; its places in your playlists, My Tags and bank lists
    (a place that moved to the copy that stays moves back; one that went with the row is put back where it was).
    The Crate's own lists follow the library by themselves (crate: their folders). Returns the paths done."""
    import uuid
    try:
        with open(file) as f:
            tombs = json.load(f)
    except (OSError, ValueError):
        return []
    folders = {str(p.ID) for p in crate if p is not None}
    done = []
    for p in sorted(revive):
        t, n = tombs.get(p) if isinstance(tombs, dict) else None, have.get(p)
        if not isinstance(t, dict):
            continue
        if db.get_content(ID=t["row"]) is not None:  # (its row never went: nothing to bring back)
            done.append(p)
            continue
        if n is None:
            continue  # (its file isn't in this run yet: next time)
        k = db.get_content(ID=t["keep"])
        for f, v in (t.get("was") or {}).items():
            if v not in (None, "", 0, "0"):
                setattr(n, f, v)
        for f, v in (t.get("set") or {}).items():
            if k is not None and getattr(k, f, None) == v:
                setattr(k, f, (t.get("kept") or {}).get(f))
        a = t.get("analysis") or {}
        again = getattr(n, "AnalysisDataPath", None) not in (None, "", a.get("AnalysisDataPath"))
        if not again and a.get("AnalysisDataPath") and os.path.isfile(share + a["AnalysisDataPath"]):
            # (one rekordbox analysed again since it came back keeps that newer analysis: only the rest comes back)
            for f, v in a.items():
                if v not in (None, ""):
                    setattr(n, f, v)
        for name, rid, parent, no, moved in t.get("links", []) + t.get("bank", []):
            m = getattr(models, name, None)
            if m is None:
                continue
            if moved:
                r = db.query(m).filter_by(ID=rid).first()
                if r is not None and str(r.ContentID) == t["keep"]:
                    if name == "DjmdSongPlaylist" and str(getattr(db.get_playlist(ID=parent), "ParentID", "")) in folders:
                        continue  # (The Crate's own list: laid out above)
                    r.ContentID = n.ID
                continue
            if name == "DjmdSongPlaylist":
                pl = db.get_playlist(ID=parent)
                if pl is None or pl.Attribute != 0 or str(pl.ParentID) in folders or \
                        db.query(m).filter_by(PlaylistID=pl.ID, ContentID=n.ID).first() is not None:
                    continue
                count = db.query(m).filter_by(PlaylistID=pl.ID).count()
                db.add_to_playlist(pl, n, track_no=max(1, min(int(no or 1), count + 1)))
            elif name == "DjmdSongMyTag":
                if db.query(m).filter_by(MyTagID=parent, ContentID=n.ID).first() is None:
                    db.add(m.create(ID=str(uuid.uuid4()), MyTagID=parent, ContentID=n.ID, TrackNo=int(no or 0),
                                    UUID=str(uuid.uuid4())))
            db.flush()
        db.flush()
        done.append(p)
    return done


def forget(db, models, c, drop=None):
    import datetime
    _folded("mac", gone=c.ID, drop=drop)
    now, moved = datetime.datetime.now(), []
    for name in POINTS:
        m = getattr(models, name, None)
        if m is None:
            continue
        for row in db.query(m).filter_by(ContentID=c.ID).all():
            parent, no = (getattr(row, PARENT[name]), row.TrackNo) if name in PARENT else (None, None)
            db.delete(row)
            if parent is None or no is None:
                continue
            db.flush()
            col = getattr(m, PARENT[name])
            with db.registry.disabled():
                for other in db.query(m).filter(col == parent, m.TrackNo > no).order_by(m.TrackNo):
                    other.TrackNo -= 1
                    other.updated_at = now
                    moved.append(other)
    if moved:
        db.registry.on_move(moved)
    db.delete(c)


def chase(renamed, p):
    """Where a file that moved, was renamed or converted (dj.py's records, {was: is}) is now: followed along every
    step to the last name that is there."""
    seen, at = {p}, p
    while at in renamed and renamed[at] not in seen:
        at = renamed[at]
        seen.add(at)
    return at if at != p and os.path.isfile(at) else ""


def left_behind(rows, renamed, songs, path):
    """Rows in the music folder whose file is gone ({path: row}), each with the library song it is now: by the
    records of moves, renames and conversions; else the one song file of that very name and size elsewhere in the
    music folder (moved in Finder); else the one of that name as another kind of file in the same folder whose length
    is within 2 s (a FLAC that became an MP3: converted where it was; a move as well is on the records). Returns ([(old path, row, new path)], [rows with no file anywhere])."""
    at = {nfc(path[s["rel"]]): s for s in songs}
    by_name, by_stem = {}, {}
    for p in at:
        n = os.path.basename(p).casefold()
        by_name.setdefault(n, []).append(p)
        by_stem.setdefault(os.path.splitext(n)[0], []).append(p)
    found, lost = [], []
    for old, c in sorted(rows.items()):
        n = os.path.basename(old).casefold()
        to = chase(renamed, old)
        if not to:
            same = [p for p in by_name.get(n, []) if c.FileSize and os.path.getsize(p) == c.FileSize]
            to = same[0] if len(same) == 1 else ""
        if not to:
            kin = [p for p in by_stem.get(os.path.splitext(n)[0], []) if os.path.splitext(p)[1].lower() !=
                   os.path.splitext(old)[1].lower() and os.path.dirname(p) == os.path.dirname(old) and c.Length and at[p].get("length")
                   and abs(float(at[p]["length"]) - c.Length) <= 2]
            to = kin[0] if len(kin) == 1 else ""
        if to and to in at:
            found.append((old, c, to))
        elif not to:
            lost.append(c)  # (a file that is there but isn't a library song: left as it is)
    return found, lost


def timed(db, models, c):
    """Does the row hold anything at a time in its file (cues, censor spots)?"""
    for t in ("DjmdCue", "DjmdActiveCensor"):
        m = getattr(models, t, None)
        if m is not None and db.query(m).filter_by(ContentID=c.ID).first() is not None:
            return True
    return False


def behind_cover(dir):
    """The songs whose start was found behind a big cover, now or as the MP3 they were (dj_analyze.mark), by name."""
    try:
        with open(os.path.join(dir or "", "dj-analysis.json")) as f:
            got = json.load(f)
        return {nfc(r) for r, c in got.items() if isinstance(c, dict) and (c.get("far") or c.get("left"))}
    except (OSError, ValueError, AttributeError):
        return set()


def lag(dead, live, renamed=None, steps=None, at=None, clock=None, src="", far=()):
    """ms to add to a time on the old row to land on the same sound in the song's file, or None when it can't be
    known. Followed along The Crate's records (dj.py renamed: {was: is}; steps: {was: [how, shift, where it went]})
    from the old file to the song's: a move or rename is the same file (nothing); a copy swapped in for it (swap.py,
    dj-replaced.tsv) by the shift swap.py measured (ms on rekordbox's clock; none written: his "Use it anyway", his
    cues kept their times); a file made another kind of file (dj-converted.tsv) by the two files' own leads
    (rekordbox's clock runs later than the sound by an MP3's encoder lead: beats.lead), each read from the file where
    it is, or where the records say it went (the Trash, iCloud). Off the records: the same name is the same file, else
    another kind of file. An MP3 with no file to read its lead from: None (its cues can't be placed surely). at: where
    the live row's song is (an old row moved there this run still shows its old place). clock: mp3-clock.json
    (mp3clock.py), whose measured start for an MP3 in src (rekordbox sometimes trims the encoder's delay itself)
    stands over the one its tag suggests, while it is still that file (its size and time). far: behind_cover(); any
    other song keeps the start it had behind a big cover, none (cues.held_elsewhere)."""
    import beats
    a, b = nfc(dead.FolderPath or ""), nfc(at or live.FolderPath or "")
    renamed, steps = renamed or {}, steps or {}
    ext = lambda p: os.path.splitext(p)[1].lower()
    hops, at, seen = [], a, {a}
    while at != b and at in renamed and renamed[at] not in seen:
        how, shift, went = (list(steps.get(at) or []) + ["", None, ""])[:3]
        hops.append((at, renamed[at], how, shift, went))
        at = renamed[at]
        seen.add(at)
    if at != b:
        hops.append((at, b, "moved" if os.path.basename(at).casefold() == os.path.basename(b).casefold() else "", None,
                     ""))
    groups, edges, went = [[a]], [], {}  # (the same file under each of its names; what came between two files)
    for x, y, how, shift, w in hops:
        if w:
            went[x] = nfc(w)
        if how == "replaced":
            edges.append(shift)
            groups.append([y])
        elif how in ("moved", "") and ext(x) == ext(y):
            groups[-1].append(y)
        else:
            edges.append("leads")
            groups.append([y])

    def measured(p, st):
        r = os.path.relpath(p, src) if src and p.startswith(src.rstrip(os.sep) + os.sep) else None
        m = (clock or {}).get(nfc(r)) if r else None
        if not isinstance(m, dict):
            m = (clock or {}).get(r) if r else None
        if isinstance(m, dict) and "off" in m and not m.get("why") and m.get("size") == st.st_size \
                and m.get("mtime") == int(st.st_mtime):
            return float(m["off"])
        return None

    def lead(names):
        if not any(ext(p) == ".mp3" for p in names):
            return 0.0
        for p in names + [went[p] for p in names if p in went]:
            try:
                if ext(p) == ".mp3" and os.path.isfile(p) and not os.stat(p).st_flags & DATALESS:
                    st = os.stat(p)  # (measured under any of its names in src, while it is still that file)
                    m = next((v for q in [p] + names for v in [measured(q, st)] if v is not None), None)
                    if m is not None:
                        return m
                    with open(p, "rb") as f:  # (beats.lead calls a file it can't read one with no lead: never here)
                        f.read(1)
                    return beats.lead(p, far=whole)
            except (OSError, AttributeError, TypeError, ValueError):
                continue
        return None
    base = nfc(os.path.join(src or "", ""))
    whole = bool(base) and any(nfc(p).startswith(base) and nfc(p)[len(base):] in far for g in groups for p in g)
    total = 0.0
    for i, e in enumerate(edges):
        if e != "leads":
            try:
                total += float(e or 0.0)
            except (TypeError, ValueError):
                return None
            continue
        x, y = lead(groups[i]), lead(groups[i + 1])
        if x is None or y is None:
            return None
        total += 1000.0 * (y - x)
    return int(round(total))


PENDING = ".pending"  # (clock-off.json.pending: a run's rows and places, written before its commit)
CLOCK_OFF = "clock-off.json"  # (rows whose cues and grid are on another file's clock than their own: sync)
DATALESS = 0x40000000  # (stat.SF_DATALESS: a file whose content is in iCloud only; never read here, it would download)


def keep_older(db, models, share, dir, dead, live, grid, shift=0):
    """What an old row about to be folded in holds that the song's row has its own of, kept for grid-history.json
    ("older": gridedit.keep_older): its beat grid (grid: [bpm, ms] on the song's clock, or "vary"), its analysis
    files copied as they are into dir/grid-kept/<row>/<their hash>/ (each one's sha256; never written over), and its gain where the song's row has
    its own. None when there is nothing to keep."""
    import hashlib, time
    if not dir:
        return None
    e = {"why": "older", "t": time.time(), "from": nfc(dead.FolderPath or ""), "row": str(dead.ID)}
    if grid and dead.AnalysisDataPath:
        src, want = share + dead.AnalysisDataPath, {}
        for ext in (".DAT", ".EXT", ".2EX"):
            f = os.path.splitext(src)[0] + ext
            if os.path.isfile(f):
                with open(f, "rb") as fh:
                    want[os.path.basename(f)] = hashlib.sha256(fh.read()).hexdigest()
        # (each set of files in a folder of its own, named by what's in it: a later join of the same row, or a row
        # of the same number in a rebuilt library, never writes over files an earlier history entry points to)
        sub = os.path.join("grid-kept", str(dead.ID),
                           hashlib.sha256(json.dumps(want, sort_keys=True).encode()).hexdigest()[:16])
        to, files = os.path.join(dir, sub), {}
        os.makedirs(to, exist_ok=True)
        for name, h in want.items():
            there = os.path.join(to, name)
            if os.path.isfile(there):
                with open(there, "rb") as fh:
                    if hashlib.sha256(fh.read()).hexdigest() == h:
                        files[name] = h
                        continue
                raise RuntimeError(f"a kept analysis file of {e['from']} isn't what it was; nothing was changed")
            tmp = there + ".tmp"
            shutil.copy2(os.path.join(os.path.dirname(src), name), tmp)
            with open(tmp, "rb") as fh:
                files[name] = hashlib.sha256(fh.read()).hexdigest()
            os.replace(tmp, there)
        if not want.get(os.path.basename(src)) or files != want:
            raise RuntimeError(f"the old analysis of {e['from']} didn't copy whole; nothing was changed")
        e.update(kept=sub, anlz=dead.AnalysisDataPath, files=files, lag=shift)
        if grid == "vary":
            e["vary"] = True
        else:
            e["bpm"], e["ms"] = round(float(grid[0]), 2), round(float(grid[1]), 2)
        try:  # (the song's own steady grid as it is now: Use it's Undo and Reset bring it back, gridedit.use_older)
            mine = getattr(live, "AnalysisDataPath", None)
            with open(share + mine, "rb") as fh:
                g = gridedit.pqtz_of(fh.read())
            if g:
                e["live"] = [round(float(g[0]), 2), round(float(g[1]), 2)]
        except (OSError, TypeError, ValueError):
            pass
    m = getattr(models, "DjmdMixerParam", None)
    if m is not None and db.query(m).filter_by(ContentID=live.ID).first():
        cols = ("GainHigh", "GainLow", "PeakHigh", "PeakLow")
        mine = db.query(m).filter_by(ContentID=dead.ID).first()
        if mine is not None:
            e["gain"] = {c: getattr(mine, c, None) for c in cols}
    return e if "kept" in e or "gain" in e else None


def merge(db, models, dead, live, share, shift=0, grid=None):
    """An old row whose song has a live row of its own is folded into it: hand_over() moves its places in lists, My
    Tags and history (not where the live row already is) and its rating, colour and comment where the live row has
    none; here its hot cue banks, related tracks, sampler slots and the rest of its history come too, its plays are
    added (both were plays of this song), its censor spots, gain and tag list where the live row has none, and every
    cue it holds that the live row has none at (moved by the two files' leads, lag(); a hot cue whose pad is taken goes to a
    free pad, else becomes a memory cue). Then the old row goes (forget()). Returns whether a cue moved (the live
    row's cue list is then written afresh: cues.mac_write)."""
    import cues, smartedit
    plays = [str(x.DJPlayCount or "0") for x in (live, dead)]
    hand_over(db, models, dead, live)
    for name, parent in PARENT.items():
        m = getattr(models, name, None)
        if m is None or (name in LINKS and name != "DjmdSongHistory"):
            continue
        there = {getattr(r, parent) for r in db.query(m).filter_by(ContentID=live.ID).all()}
        for r in db.query(m).filter_by(ContentID=dead.ID).all():
            if name == "DjmdSongHistory" or getattr(r, parent) not in there:  # (each history row is a play of its own)
                r.ContentID = live.ID
                there.add(getattr(r, parent))
    for name in ("DjmdActiveCensor", "DjmdMixerParam", "DjmdSongTagList"):  # (his censor spots, gain, tag list:
        m = getattr(models, name, None)                                    # where the live row has none)
        if m is not None and not db.query(m).filter_by(ContentID=live.ID).first():
            for r in db.query(m).filter_by(ContentID=dead.ID).all():
                r.ContentID = live.ID
                if name == "DjmdActiveCensor":
                    r.InMsec, r.OutMsec = max(0, (r.InMsec or 0) + shift), max(0, (r.OutMsec or 0) + shift)
    # Every cue of the old row comes along unless the live row already has one at that very time (the same cue, or
    # The Crate's smart cue made again there). A hot cue whose pad is taken goes to a free pad, else (or when the
    # live row has a cue of that name somewhere else) it comes as a memory cue at its time: none is lost. A 1.1 Bars
    # hot cue (not a loop) on the pad where the live row has its own, sitting on the first downbeat of the old row's own grid (grid: its
    # [bpm, downbeat ms], on its own clock), is that start cue made on the old file's grid (the grid itself is kept in
    # grid-history.json): not carried, nor is a plain 1.1 Bars whose very name the song has a cue of already (it would
    # come as a second start, a memory cue of the same name). One anywhere else is proof of nothing: it comes like any
    # other. A hot cue at the time of a memory cue only (no hot cue there) comes to a free pad; none free, it's that.
    pads, times, names, moved, start, mems = set(), [], set(), False, set(), set()
    bare = smartedit.START.replace(" ", "").lower()
    is_start = lambda r: (r.Comment or "").replace(" ", "").lower() == bare and not (r.OutMsec or 0) > 0
    for r in db.query(models.DjmdCue).filter_by(ContentID=live.ID).all():
        if getattr(r, "rb_local_deleted", 0):  # (a cue he deleted is no cue there: cues.mac_read)
            continue
        k, v = cues.rb_cue(r.Kind, r.InMsec, r.OutMsec, r.Comment, r.Color, r.ColorTableIndex)
        if k and k.startswith("hot:"):
            pads.add(k)
            if (r.Comment or "").replace(" ", "").lower() == bare:
                start.add(k)
        elif k:
            mems.add(r.InMsec or 0)
        times.append((r.InMsec or 0, r.OutMsec if (r.OutMsec or 0) > 0 else None, bool(k and k.startswith("hot:"))))
        names.add((r.Comment or "").strip())
    for r in db.query(models.DjmdCue).filter_by(ContentID=dead.ID).all():
        k, v = cues.rb_cue(r.Kind, r.InMsec, r.OutMsec, r.Comment, r.Color, r.ColorTableIndex)
        if not k or getattr(r, "rb_local_deleted", 0):
            continue
        ms = max(0, (r.InMsec or 0) + shift)
        end = r.OutMsec + shift if (r.OutMsec or 0) > 0 else None  # (a saved loop: the same only with the same end)
        name = (r.Comment or "").strip()
        if is_start(r) and (name in names or (k in start and downbeat(grid, r.InMsec or 0))):
            continue  # (a 1.1 Bars of that very name there already: the same start again, never a second one)
        same = [h for t, e, h in times
                if abs(ms - t) <= 50 and (e is None) == (end is None) and (end is None or abs(end - e) <= 50)]
        free = [i for i, letter in enumerate(cues.LETTERS) if f"hot:{letter}" not in pads]
        if same:  # (a cue there already: the same one, unless it's a hot cue where only a memory cue is: a free pad)
            if not k.startswith("hot:") or any(same) or not free:
                continue
            if k in pads:
                r.Kind, k = cues.KIND[free[0]], f"hot:{cues.LETTERS[free[0]]}"
        elif k.startswith("hot:") and (k in pads or (name and name in names)):
            if free and not (name and name in names):
                r.Kind, k = cues.KIND[free[0]], f"hot:{cues.LETTERS[free[0]]}"
            else:
                r.Kind, r.Color = 0, -1  # (a memory cue: rekordbox's own colour for one)
        if r.Kind in (0, 4):  # (two memory cues at one time are one in the shared cues, mem:<ms>, and one would be
            while ms in mems:  # lost from the Cue Editor and the decks: a loop with another end comes a ms later)
                ms += 1
            mems.add(ms)
        elif k.startswith("hot:"):
            pads.add(k)
        times.append((ms, end, k.startswith("hot:")))
        names.add(name)
        r.ContentID, r.ContentUUID, r.InMsec, r.InFrame = live.ID, live.UUID, ms, ms * 150 // 1000
        if r.OutMsec and r.OutMsec > 0:
            r.OutMsec = max(ms + 1, r.OutMsec + shift)
            r.OutFrame = r.OutMsec * 150 // 1000
        moved = True
    if all(x.isdigit() for x in plays) and int(plays[1]):
        live.DJPlayCount = str(int(plays[0]) + int(plays[1]))
    db.flush()
    forget(db, models, dead)
    return moved


def downbeat(grid, ms):
    """Whether ms is (within 5 ms) on the song's first downbeat in a steady grid ([bpm, the first downbeat at or
    after the file's start, ms: gridedit.pqtz_of]), or the one before it (just before the start: rekordbox puts its
    1.1 Bars there at 0). Any later bar is where he put it: never taken for the generated start cue."""
    if not isinstance(grid, (list, tuple)) or not grid[0]:
        return False
    d = ms - grid[1]
    return abs(d) <= 5 or abs(d + 240000.0 / grid[0]) <= 5


def drop_song(db, models, sp):
    """One song out of one list, the later ones moved up (as rekordbox does; pyrekordbox's own way commits halfway)."""
    import datetime
    now, parent, no, moved = datetime.datetime.now(), sp.PlaylistID, sp.TrackNo, []
    db.delete(sp)
    db.flush()
    m = models.DjmdSongPlaylist
    with db.registry.disabled():
        for other in db.query(m).filter(m.PlaylistID == parent, m.TrackNo > no).order_by(m.TrackNo):
            other.TrackNo -= 1
            other.updated_at = now
            moved.append(other)
    if moved:
        db.registry.on_move(moved)


def have_crate(have, path):
    return [p for p in path.values() if nfc(p) in have]


if __name__ == "__main__":
    job = json.load(sys.stdin)
    if "--orders" in sys.argv:
        print(json.dumps(orders_there(job, os.environ.get("REKORDBOX_DB") or None)))
    elif "--genres" in sys.argv:
        print(json.dumps(genres_there(job, os.environ.get("REKORDBOX_DB") or None)))
    else:
        print(write(job, os.environ.get("REKORDBOX_DB") or None))
