"""Beat grids you set in the Cue Editor (GRID), written exactly into every DJ library The Crate keeps, so rekordbox,
Engine DJ and Serato play the song on the same beat.

A grid is kept as (tempo, a downbeat's time in ms on rekordbox's clock): grid-edits.json, one per song you set,
{rel: {"bpm", "ms", "t": when, "base": the grid it had before your first change (Reset), "done": {place: the grid
that place was last seen holding, as written or read}}}. Every grid replaced (yours, or a library's) goes to
grid-history.json; Undo puts your last one back.

Each run (dj.py, before the tempo is settled, so tempo.py, Engine DJ's own rows and the smart cues follow):
  - a place already on your grid: nothing;
  - a place that changed its grid since The Crate last saw it, later than your edit (a grid moved in rekordbox or
    on a deck): its grid becomes yours (newest edit wins), and goes everywhere else;
  - else your grid is written there, what it held goes to the history.
Places: rekordbox on this Mac (the analysis file's PQTZ, master.db's BPM; never while rekordbox is open, backed up
first), the USB's rekordbox library (the same in USBANLZ and exportLibrary.db), Engine DJ on the USB (beatData, only
rows the deck analysed itself: The Crate's own rows follow the settled grid in engine.py) and Serato (the "Serato
BeatGrid" tag in each Serato USB's copy, in the tag's spare room, its size and time kept; a copy Serato hasn't
tagged yet waits). rekordbox's second grid (PQT2, in the .EXT file) is taken out where the grid is written, so the
PQTZ is the one grid there.

Standard library only at import (app.py uses put/undo/reset/page); run() uses the analyser's Python."""
import fcntl, functools, json, os, sys, time

import oneflight, yourwork

EDITS = "grid-edits.json"
HISTORY = "grid-history.json"
KEEP = 500  # history rows kept
FIT = 25  # ms: a cue this close to a beat sits on it
NEAR = 2.0  # ms: two grids whose downbeats are this close (and tempo the same to 0.01) are the same grid
LATE = 0.031  # beats.LATE (kept here so app.py needn't import numpy's module)
ENGINE_MP3 = 0.010  # beats.ENGINE_MP3


# ---- the edits (standard library) --------------------------------------------------------------------------------

def _lock(dir):
    """Held around every read-change-write of the edits and their history (the page's saves, a run's end)."""
    f = open(os.path.join(dir, ".grid-edits.lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def load(dir):
    try:
        with open(os.path.join(dir, EDITS)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save(dir, edits):
    tmp = os.path.join(dir, EDITS + ".tmp")
    with open(tmp, "w") as f:
        json.dump(edits, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(dir, EDITS))


def history(dir):
    try:
        with open(os.path.join(dir, HISTORY)) as f:
            got = json.load(f)
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def _keep(dir, rows):
    """The history written whole; the last KEEP rows, and every older grid (keep_older) however old."""
    late = {id(r) for r in rows[-KEEP:]}
    tmp = os.path.join(dir, HISTORY + ".tmp")
    with open(tmp, "w") as f:
        json.dump([r for r in rows if id(r) in late or r.get("why") == "older"], f, ensure_ascii=False, indent=0)
    os.replace(tmp, os.path.join(dir, HISTORY))


def keep_older(dir, rows):
    """Old rekordbox rows' grids, folded into their song's row (rekordbox.keep_older: why "older", rel, from, bpm and
    ms on the song's clock or vary, the analysis files kept as they were in dir/<kept>, gain): never trimmed."""
    with _lock(dir):
        _keep(dir, history(dir) + list(rows))


def settle_older(dir, keep, token=None):
    """Older grids written before their join was in (rekordbox.py: "pending"), the join's token's or all: keep(row)
    True, they stand (no longer pending); False, they go (the join didn't happen)."""
    with _lock(dir):
        rows, out, changed = history(dir), [], False
        for r in rows:
            if r.get("pending") and (token is None or r["pending"] == token):
                changed = True
                if not keep(r):
                    continue
                r = {k: v for k, v in r.items() if k != "pending"}
            out.append(r)
        if changed:
            _keep(dir, out)


LOSSLESS = (".wav", ".aiff", ".aif", ".flac")  # (no encoder lead: rekordbox's clock is the sound's)


def follow_older(dir, went, swapped=()):
    """A song that moved, was renamed or became another kind of file (dj.follow: {old rel: new rel}): its older
    grids go with it, so Use it stays on the song and never passes to another file that comes to the old name. Its
    times are on the old file's clock: kept usable where the new file's clock is the same (the same kind of file, or
    lossless to lossless); else (an MP3's lead came or went, or a copy swapped in: swapped, its new rels) the grid is
    still kept, its files too, but not offered (off_clock)."""
    if not went:
        return
    kind = lambda r: os.path.splitext(r)[1].lower()
    with _lock(dir):
        rows, changed = history(dir), False
        for r in rows:
            seen = set()
            while r.get("why") == "older" and r.get("rel") in went and r["rel"] not in seen:
                seen.add(r["rel"])
                old, new = r["rel"], went[r["rel"]]
                r["rel"], changed = new, True
                if new in swapped or not (kind(old) == kind(new) or (kind(old) in LOSSLESS and kind(new) in LOSSLESS)):
                    r["off_clock"] = old
        if changed:
            _keep(dir, rows)


def older(dir, rel, rows=None):
    """The song's last older grid (keep_older) not the one it plays now, or None (one whose join isn't in yet, or
    whose song is now another kind of file on another clock: none)."""
    now = load(dir).get(rel)
    for r in reversed(history(dir) if rows is None else rows):
        if r.get("rel") == rel and r.get("why") == "older" and not r.get("pending") and not r.get("off_clock") and \
                (r.get("bpm") or r.get("vary")):
            if isinstance(now, dict) and r.get("bpm") and same((now["bpm"], now["ms"]), (r["bpm"], r["ms"])):
                return None
            return r
    return None


def use_older(dir, rel, was=None):
    """The song's older grid onto it, as if set on the page (Undo brings back the one it had, Reset its own);
    was: the grid it plays now (bpm, ms); none known, the song's own grid as it was at the join (rekordbox.keep_older:
    "live"), so Undo and Reset always have it. None when there is none to use."""
    r = older(dir, rel)
    if not r or not r.get("bpm"):
        return None
    if not was and isinstance(r.get("live"), list) and len(r["live"]) == 2:
        was = tuple(r["live"])
    return put(dir, rel, r["bpm"], r["ms"], was=was)


def norm(bpm, ms):
    """The same grid with its downbeat the first one at or after 0."""
    bar = 240000.0 / bpm
    return round(float(bpm), 2), round(ms % bar, 2)


def same(a, b):
    """Two grids ((bpm, ms)) the same: tempo to 0.01, downbeats within NEAR ms (a bar apart counts as the same)."""
    if not a or not b or abs(a[0] - b[0]) > 0.005:
        return False
    bar = 240000.0 / a[0]
    d = (a[1] - b[1]) % bar
    return min(d, bar - d) <= NEAR


def _yours(f):
    """A change you made to a song's grid (here, the phone, a Reset): its version moves on (oneflight.py), so a tab
    still showing the grid from before can't save over it."""
    @functools.wraps(f)
    def change(dir, rel, *a, **k):
        with oneflight.edits(dir):  # (taken before the grid lock, every time)
            done = f(dir, rel, *a, **k)
            if done is not None and done is not False:
                oneflight.bump(dir, "grid:" + rel)
            return done
    return change


@_yours
def put(dir, rel, bpm, ms, was=None, why="you", t=None):
    """Your grid for a song (tempo, a downbeat in ms on rekordbox's clock); was: the grid it had (bpm, ms) before
    your first change, for Reset. The grid it replaces goes to the history. t: when it was made (a phone's edit, made
    offline: its own time, so the newest edit still wins); else now. Returns the song's entry."""
    bpm = float(bpm)
    if not 20 <= bpm <= 400 or ms != ms:
        raise ValueError("a tempo between 20 and 400")
    with _lock(dir):
        return _put(dir, rel, bpm, ms, was, why, t)


def lost(dir, rel, bpm, ms, why="phone-lost"):
    """A grid that lost to a newer one (a phone's, made while the Mac's changed too): kept in the history, never an
    Undo step (the phone's Swap puts it in)."""
    with _lock(dir):
        _keep(dir, history(dir) + [{"rel": rel, "bpm": round(float(bpm), 2), "ms": round(float(ms), 2),
                                    "t": time.time(), "why": why}])


UNDO = ("you", "adopted", "phone")  # (the history rows Undo goes back to: a change made here, a deck's, a phone's)


def _put(dir, rel, bpm, ms, was, why, t=None):
    edits = load(dir)
    e = edits.get(rel) if isinstance(edits.get(rel), dict) else None
    new = norm(bpm, float(ms))
    old = (e["bpm"], e["ms"]) if e else tuple(was) if was else None
    if e and same(old, new) and abs(old[0] - new[0]) < 0.0001 and abs(old[1] - new[1]) < 0.01:
        return e
    if old:
        _keep(dir, history(dir) + [{"rel": rel, "bpm": old[0], "ms": old[1], "t": time.time(), "why": why}])
    e = dict(e or {}, bpm=new[0], ms=new[1], t=float(t) if t else time.time())
    e.pop("keep", None)  # (a new grid: every app plays it)
    if "base" not in e:
        e["base"] = list(norm(*was)) if was else None
    edits[rel] = e
    save(dir, edits)
    return e


def replaced(r):
    """A history row of the grid an app held before The Crate put the main app's there (why: "mac",
    "serato@Lexar", ...; "main": carry()): Undo puts it back in that app, after your own changes."""
    w = r.get("why")
    return bool(r.get("main")) and isinstance(w, str) and (w == "mac" or "@" in w)


def _last(rows, rel, kind):
    for i in range(len(rows) - 1, -1, -1):
        if rows[i].get("rel") == rel and kind(rows[i]):
            return i
    return None


def _backs(rows, rel, c):
    """{place: [the history rows of grids The Crate replaced there]} for a song you set no grid for (c: its CARRY
    note): never the app its grid comes from, nor a place already given its own back."""
    if not isinstance(c, dict):
        return {}
    src, keep, out = app_of(str(c.get("from") or "")), c.get("keep") or {}, {}
    for i, r in enumerate(rows):
        if r.get("rel") == rel and replaced(r) and app_of(r["why"]) != src and r["why"] not in keep:
            out.setdefault(r["why"], []).append(i)
    return out


@_yours
def undo(dir, rel):
    """Your last grid for the song back (the one the last change replaced). A song you set no grid for: each app
    The Crate put the main app's grid in gets its own back, and keeps it (CARRY "keep"); the main app's stays as it
    is. None when there's nothing to undo."""
    with _lock(dir):
        rows, edits = history(dir), load(dir)
        e = edits.get(rel) if isinstance(edits.get(rel), dict) else None
        if e:
            i = _last(rows, rel, lambda r: r.get("why") in UNDO)
            if i is None:
                return None
            r = rows[i]
            e.update(bpm=r["bpm"], ms=r["ms"], t=time.time())
            save(dir, edits)
            _keep(dir, rows[:i] + rows[i + 1:])
            return e
        held = _read(dir, CARRY)
        c = held.get(rel)
        back = _backs(rows, rel, c)
        if not back:
            return None
        keep = c.setdefault("keep", {})
        c["kept_at"] = list(c.get("grid") or [])  # (the main app's grid then: moved since, every app follows it)
        for place, ix in back.items():
            r = rows[ix[-1]]  # (the grid it held just before The Crate's last write there)
            keep[place] = list(norm(r["bpm"], r["ms"]))
        _save(dir, CARRY, held)
        gone = {i for ix in back.values() for i in ix}
        _keep(dir, [r for i, r in enumerate(rows) if i not in gone])
        return {"keep": dict(keep)}


def can_undo(dir, rel):
    rows, e = history(dir), load(dir).get(rel)
    if isinstance(e, dict):
        return _last(rows, rel, lambda r: r.get("why") in UNDO) is not None
    return bool(_backs(rows, rel, _read(dir, CARRY).get(rel)))


@_yours
def keep_lost(dir, rel, lost):
    """The songs moved by hand in two apps (CHECK "both"): each app whose grid lost gets its own back, and keeps
    it ("keep": on the song's grid-edits.json entry, else its CARRY note). Returns whether it was taken."""
    lost = {p: list(norm(*g)) for p, g in (lost or {}).items() if isinstance(g, (list, tuple)) and len(g) == 2}
    if not lost:
        return False
    with _lock(dir):
        edits = load(dir)
        if isinstance(edits.get(rel), dict):
            edits[rel].setdefault("keep", {}).update(lost)
            save(dir, edits)
            return True
        held = _read(dir, CARRY)
        if not isinstance(held.get(rel), dict):
            return False
        held[rel].setdefault("keep", {}).update(lost)
        held[rel]["kept_at"] = list(held[rel].get("grid") or [])
        _save(dir, CARRY, held)
        return True


@_yours
def reset(dir, rel):
    """The grid the song had before you changed it, as a new change (Undo takes it back). A song that had no grid
    (one you tapped in): yours is let go, so each library's own grid counts again (tempo.py)."""
    with _lock(dir):
        edits = load(dir)
        e = edits.get(rel)
        if not isinstance(e, dict):
            return None
        if not e.get("base"):
            if e.get("bpm"):  # (what it held goes to the history first, as every change: Undo can still bring it back)
                _keep(dir, history(dir) + [{"rel": rel, "bpm": e["bpm"], "ms": e["ms"], "t": time.time(), "why": "you"}])
            del edits[rel]
            save(dir, edits)
            return {}
        return _put(dir, rel, e["base"][0], e["base"][1], None, "you")  # (now: a Reset is a new edit)


def page(e, shift=0.0):
    """A song's grid on the player's clock (rekordbox's, less shift), as cueedit.grid gives it:
    {"bpm", "t0": the first beat at or after 0, "b0": its beat in the bar}."""
    P = 60.0 / e["bpm"]
    t = e["ms"] / 1000.0 - shift
    k = 0
    while t - P >= 0:
        t, k = t - P, k - 1
    while t < 0:
        t, k = t + P, k + 1
    return {"bpm": e["bpm"], "t0": round(t, 4), "b0": k % 4 + 1}


def from_page(bpm, t0, b0, shift=0.0):
    """(bpm, a downbeat in ms on rekordbox's clock) from a grid on the player's clock."""
    return float(bpm), (float(t0) + shift - (int(b0) - 1) * 60.0 / float(bpm)) * 1000.0


def crate(e, own=None, eng=None):
    """Your grid as The Crate keeps a grid (beats.py), for tempo.py: own, The Crate's analysis of the song (its
    lead, length, rate); eng: an MP3's measured start in Engine (mp3clock.py)."""
    own = dict(own or {})
    lead = float(own.get("lead") or 0)
    g = {**own, "bpm": e["bpm"], "first": round(e["ms"] / 1000.0 - LATE - lead, 6), "bar": 0, "lead": lead,
         "from": "you"}
    g.setdefault("secs", 60 * 4 / e["bpm"] + 1)
    if eng is not None:
        g["eng"] = eng
    else:
        g.pop("eng", None)
    return g


# ---- each library (the analyser's Python) ------------------------------------------------------------------------

def pqtz_of(data):
    """(bpm, a downbeat's ms) from an analysis file's PQTZ; None for none or a tempo that changes along the song.
    (The part is found by rekordbox_usb.part, the one walker over an analysis file's parts.)"""
    import struct, rekordbox_usb
    if data[:4] != b"PMAI":
        return None
    q = rekordbox_usb.part(data, b"PQTZ")
    if len(q) < 24:
        return None
    head = struct.unpack(">I", q[4:8])[0]
    if head < 24:
        return None
    n = min(struct.unpack(">I", q[20:24])[0], max(0, (len(q) - head) // 8))
    q = [struct.unpack(">HHI", q[head + 8 * i:head + 8 * i + 8]) for i in range(n)]
    if len(q) < 2 or len({b for _, b, _ in q}) != 1 or not q[0][1]:
        return None
    bpm = q[0][1] / 100
    P = 60000.0 / bpm
    t0 = sum(ms - i * P for i, (_, _, ms) in enumerate(q)) / len(q)  # (each beat is kept to the ms)
    return norm(bpm, t0 - (q[0][0] - 1) * P)


def reads(dat, g):
    """Is g the grid in this analysis file?"""
    try:
        with open(dat, "rb") as f:
            q = pqtz_of(f.read())
        return bool(q) and same(q, g)
    except OSError:
        return False


def analysed(dat):
    """Is a song's grid the one rekordbox's own analysis made? It keeps that one in the .EXT too (PQT2: its first and
    last beat), and takes it out, or leaves it empty, when you move the grid; The Crate takes it out as well."""
    import struct, rekordbox_usb
    try:
        with open(dat, "rb") as f:
            q = rekordbox_usb.part(f.read(), b"PQTZ")
        with open(dat[:-3] + "EXT", "rb") as f:
            x = f.read()
        x = rekordbox_usb.part(x, b"PQT2") if x[:4] == b"PMAI" else b""
        if len(q) < 40 or len(x) < 40:
            return False
        n = min(struct.unpack(">I", q[20:24])[0], (len(q) - 24) // 8)
        ends = [struct.unpack(">HHI", q[24 + 8 * i:32 + 8 * i]) for i in (0, n - 1)]
        return n > 1 and all(a[:2] == b[:2] and abs(a[2] - b[2]) <= 2 for a, b in
                             zip(ends, (struct.unpack(">HHI", x[24:32]), struct.unpack(">HHI", x[32:40]))))
    except (OSError, ValueError, struct.error):
        return False


def regrid_files(dat, g):
    """The song's analysis files with your grid as their PQTZ, rekordbox's second grid (PQT2) taken out; written
    beside and swapped in once all are made."""
    import rekordbox_usb, anlz
    new = []
    for p in ("DAT", "EXT", "2EX"):
        f = dat[:-3] + p
        if not os.path.isfile(f):
            continue
        with open(f, "rb") as fh:
            data = fh.read()
        out = data
        if rekordbox_usb.part(out, b"PQTZ"):
            out = rekordbox_usb.swap(out, b"PQTZ", anlz.pqtz(g))
        if rekordbox_usb.part(out, b"PQT2"):
            out = rekordbox_usb.swap(out, b"PQT2")
        if out != data:
            new.append((f + ".grid", f, out))
    try:
        for tmp, _, out in new:
            with open(tmp, "wb") as fh:
                fh.write(out)
        for tmp, f, _ in new:
            os.replace(tmp, f)
    finally:
        for tmp, _, _ in new:
            if os.path.exists(tmp):
                os.remove(tmp)
    try:  # macOS leaves a "._" note beside a file it wrote on a USB
        for _, f, _ in new:
            os.remove(os.path.join(os.path.dirname(f), "._" + os.path.basename(f)))
    except OSError:
        pass
    return [f for _, f, _ in new]


def rb_grid(e, own, secs):
    """Your grid as beats.times wants it on rekordbox's clock, its beats to the song's end."""
    g = crate(e, own)
    g["secs"] = max(float(g.get("secs") or 0), secs)
    return g


class Place:
    """One library: {rel: (bpm, ms on rekordbox's clock, when it last changed)} and how to put a grid in.
    off: {rel: ms} its own clock is behind rekordbox's (an MP3 in Engine DJ, Serato), so what it holds is compared
    with what The Crate last saw there (done) on its own clock: a clock measured anew isn't a deck's edit."""
    def __init__(self, name, have, write, open_=True, off=None):
        self.name, self.have, self.write, self.open, self.off = name, have, write, open_, off or {}
        self.cues = lambda rel: []  # (a song's cues there, in ms on rekordbox's clock)
        self.auto = lambda rel: False  # (its grid there is the app's own analysis as it made it, not one moved by hand)

    def own(self, rel, g):
        """A grid (bpm, ms on rekordbox's clock) on this place's own clock."""
        return [g[0], round(g[1] - self.off.get(rel, 0.0), 2)]


def lead_of(song):
    own = song.get("own_grid") if isinstance(song.get("own_grid"), dict) else {}
    return float(own.get("lead") or 0), own


def newer(grids, held, dats):
    """Leaves out the songs whose analysis file was changed since it was read (your grid or cue there is newer)."""
    for rel in list(grids):
        try:
            if rel in held and os.path.getmtime(dats[rel]) != held[rel][2]:
                grids.pop(rel)
        except OSError:
            grids.pop(rel)


def mac_place(job, songs, problems, is_open):
    """rekordbox on this Mac: its analysis file's grid, and master.db's BPM."""
    import cues
    try:
        db = cues.mac_open(job.get("master"))
    except Exception as e:
        if not isinstance(e, (FileNotFoundError, ImportError)) and "not found" not in str(e).lower():
            problems.append(f"rekordbox on this Mac couldn't be read: {e}")
        return None, None
    file = cues.mac_file(db, job.get("master"))
    is_open = yourwork.Since(is_open, file)
    have = cues.mac_read(db, job["src"], list(songs))
    mac = type("M", (), {"file": file, "have": have})
    dats = cues.analyses(mac)
    held = {}
    for rel, dat in dats.items():
        try:
            with open(dat, "rb") as f:
                g = pqtz_of(f.read())
            if g:
                held[rel] = (*g, os.path.getmtime(dat))
        except OSError:
            pass

    def write(grids, backups):
        import rekordbox
        from sqlalchemy import text
        if is_open():  # (rekordbox open since the run began, or its library changed since it was read: next run)
            grids.clear()
            return
        newer(grids, held, dats)
        if not grids:
            return
        run = lambda sql, **p: db.session.execute(text(sql), p)
        run("PRAGMA wal_checkpoint(TRUNCATE)")
        rekordbox.backup(file, backups)
        files = [f for rel in grids for f in _parts(dats[rel])]
        if files:  # (copied under their place below the folder they share, never outside the backup)
            cues.anlz_backup(os.path.commonpath([os.path.dirname(f) for f in files]), files, backups, "grid-mac")
        try:
            usn = run("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'").scalar() or 0
            now = cues.stamp()
            for rel, e in grids.items():
                usn += 1
                run("UPDATE djmdContent SET BPM = :b, updated_at = :t, rb_local_usn = :u WHERE ID = :i",
                    b=int(round(e["bpm"] * 100)), t=now, u=usn, i=have[rel]["id"])
            run("UPDATE agentRegistry SET int_1 = :u, updated_at = :t WHERE registry_id = 'localUpdateCount'",
                u=usn, t=now)
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        # the analysis files after the database took the tempo; any one that fails: all put back as they were
        was = {}
        try:
            for f in files:
                with open(f, "rb") as h:
                    was[f] = h.read()
            for rel, e in grids.items():
                regrid_files(dats[rel], rb_grid(e, lead_of(songs[rel])[1], _secs(dats[rel])))
        except Exception:
            for f, data in was.items():
                with open(f, "wb") as h:
                    h.write(data)
            raise
    p = Place("mac", held, write, not is_open())
    p.auto = lambda rel: analysed(dats[rel])
    p.cues = lambda rel: [v["ms"] for v in have[rel]["cues"].values()] if rel in have else []
    return p, (db, dats)


def _parts(dat):
    return [dat[:-3] + p for p in ("DAT", "EXT", "2EX") if os.path.isfile(dat[:-3] + p)]


def _secs(dat):
    """The song's length as far as its beat grid goes (the last beat's time plus one), else 0."""
    import struct
    try:
        with open(dat, "rb") as f:
            data = f.read()
        import rekordbox_usb
        q = rekordbox_usb.part(data, b"PQTZ")
        if len(q) >= 32:
            return struct.unpack(">I", q[-4:])[0] / 1000.0 + 1
    except (OSError, ValueError, struct.error):
        pass
    return 0.0


def label(job, usb):
    """What this USB's grid baselines are kept under (dj.label): its lasting tag, so Main mounted as "Lexar 1" one
    day still finds its own; the mount name when none is given."""
    return str(job.get("label") or "") or os.path.basename(usb.rstrip("/"))


def usb_place(job, songs, problems, is_open):
    """The USB's rekordbox library: each song's analysis files in USBANLZ, and exportLibrary.db's BPM."""
    import cues, layout, place, rekordbox_usb
    usb = job["usb"]
    db_file = cues.usb_db(usb)
    if not os.path.isfile(db_file):
        return None
    try:
        lib = rekordbox_usb.opened(db_file)
        is_open = yourwork.Since(is_open, db_file)
        have = cues.usbdb_read(lib, list(songs), layout.places(place.folder(usb), list(songs)), place.web(usb))
    except Exception as e:
        problems.append(f"the USB's rekordbox library couldn't be read: {e}")
        return None
    held = {}
    for rel, h in have.items():
        dat = usb + h["anlz"] if h.get("anlz") else ""
        try:
            with open(dat, "rb") as f:
                g = pqtz_of(f.read())
            if g:
                held[rel] = (*g, os.path.getmtime(dat))
        except OSError:
            pass

    def write(grids, backups):
        from sqlalchemy import text
        named = os.path.basename(usb.rstrip("/"))  # (its backup file, by the name it has now)
        if is_open():  # (as rekordbox on this Mac: mac_place)
            grids.clear()
            return
        dats = {rel: usb + have[rel]["anlz"] for rel in grids}
        newer(grids, held, dats)
        if not grids:
            return
        cues.anlz_backup(usb, [f for d in dats.values() for f in _parts(d)], backups, "grid")
        saved = rekordbox_usb.backup(db_file, backups, named)
        made, seen = rekordbox_usb.copies(job)
        was_c = [dict(made), dict(seen)]
        mk = rekordbox_usb.marks(job)
        was_m = set(mk)
        try:
            for rel, e in grids.items():
                regrid_files(dats[rel], rb_grid(e, lead_of(songs[rel])[1], _secs(dats[rel])))
                with open(dats[rel], "rb") as f:
                    data = f.read()
                rekordbox_usb.keep_grid(mk, rekordbox_usb.grid_mark(usb, have[rel]["anlz"], data))
                made[dats[rel]] = rekordbox_usb.print_files(dats[rel], seen)  # (The Crate's, not a deck's edit)
                lib.session.execute(text("UPDATE content SET bpmx100 = :b WHERE content_id = :i"),
                                    {"b": int(round(e["bpm"] * 100)), "i": have[rel]["id"]})
            lib.session.commit()
            lib.session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            if lib.session.execute(text("PRAGMA integrity_check")).scalar() != "ok":
                raise RuntimeError("the USB's library didn't pass its check after the change")
        except Exception:
            lib.session.rollback()
            lib.close()
            rekordbox_usb.restore(saved, db_file)
            raise
        finally:
            rekordbox_usb.keep_marks(job, mk, was_m)
            rekordbox_usb.keep_copies(job, made, seen, was_c)
    p = Place("usb@" + label(job, usb), held, write, not is_open())
    p.auto = lambda rel: analysed(usb + have[rel]["anlz"])
    p.file = lambda rel: have[rel]["anlz"]

    def at(rel):  # (its analysis files have the cues the decks play)
        got = cues.anlz_read(usb, {rel: have[rel]}).get(rel) if rel in have else None
        return [v["ms"] for v in (got or have.get(rel) or {"cues": {}})["cues"].values()]
    p.cues = at
    return p, lib


def engine_off(rel, lead, clock):
    """Seconds Engine DJ's clock runs behind rekordbox's for this song (cues.CLOCK, else as engine.py places it)."""
    if rel in clock:
        return clock[rel]
    return lead - ENGINE_MP3 if lead else 0.0


def engine_place(job, songs, problems, clock, apart=()):
    """Engine DJ on the USB: each song's beatData. Only rows the deck analysed itself are written: The Crate's own
    follow the settled grid (engine.py), as every run."""
    import sqlite3, struct, zlib, engine, cues, layout, place
    usb = job["usb"]
    db = cues.engine_db(usb)
    if not os.path.isfile(db):
        return None
    music = place.web(usb)
    at = layout.places(place.folder(usb), list(songs))
    want = {cues.nfc(f"../{music}/{at[r]}"): r for r in songs}
    mine = engine.marks(job["backups"])
    held, rows, ours, offs, deck_moved = {}, {}, set(), {}, set()
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    try:
        for tid, path, edited, beat in con.execute(
                "SELECT t.id, t.path, t.lastEditTime, p.beatData FROM Track t LEFT JOIN PerformanceData p "
                "ON p.trackId = t.id WHERE substr(t.path, 1, ?) = ?", (len(music) + 4, f"../{music}/")):
            rel = want.get(cues.nfc(path))
            if rel is None or not beat or rel in apart:  # (apart: an MP3 nothing can time, on Engine's own analysis)
                continue
            got = engine.beat_read(beat)
            if not got:
                continue
            off = engine_off(rel, lead_of(songs[rel])[0], clock)
            offs[rel] = off * 1000
            held[rel] = (*norm(round(got[0], 2), (got[1] + off) * 1000), float(edited or 0))
            raw = zlib.decompress(beat[4:])
            rows[rel] = (tid, *struct.unpack(">dd", raw[:16]))
            if engine.print_of(beat) in mine:
                ours.add(rel)
            elif engine.moved(beat):
                deck_moved.add(rel)
    except sqlite3.Error as e:
        problems.append(f"Engine on the USB couldn't be read: {e}")
        return None
    finally:
        con.close()

    def write(grids, backups):
        deck = {rel: e for rel, e in grids.items() if rel not in ours}
        if not deck:
            return
        saved = engine.backup(db, backups, os.path.basename(usb.rstrip("/")))
        c = sqlite3.connect(db, timeout=20, isolation_level=None)
        try:
            c.execute("BEGIN IMMEDIATE")
            try:
                for rel, e in deck.items():
                    tid, rate, samples = rows[rel]
                    off = engine_off(rel, lead_of(songs[rel])[0], clock)
                    g = {"bpm": e["bpm"], "first": e["ms"] / 1000.0 - LATE, "bar": 0, "lead": 0.0, "eng": off,
                         "secs": samples / rate}
                    blob = engine.pack(engine.beat_blob(g, rate, samples)[0])
                    c.execute("UPDATE PerformanceData SET beatData = ? WHERE trackId = ?", (blob, tid))
                    c.execute("UPDATE Track SET bpm = ?, bpmAnalyzed = ? WHERE id = ?",
                              (int(round(e["bpm"])), float(e["bpm"]), tid))
            except Exception:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")
            ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            c.close()
        if ok != "ok":
            engine.restore(saved, db)
            raise RuntimeError("the Engine library didn't pass its check after the change; put back as it was")
        try:
            os.remove(os.path.join(os.path.dirname(db), "._m.db"))
        except OSError:
            pass
    p = Place("engine@" + label(job, usb), held, write, off=offs)
    p.ours, p.moved = ours, deck_moved
    p.auto = lambda rel: rel not in deck_moved
    return p


def serato_place(job, songs, problems):
    """Serato: the "Serato BeatGrid" tag in the USB's copy of each song (MP3, AIFF, WAV), on a USB Serato has used,
    in the tag's spare room only (the file's size kept, and its time, so it isn't copied or swapped again)."""
    import serato, seratoswap, layout, place
    usb = job["usb"]
    if not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        return None
    at = layout.places(place.folder(usb), list(songs))
    files = {rel: os.path.join(place.folder(usb), at[rel]) for rel in songs}
    files = {rel: f for rel, f in files.items() if os.path.isfile(f) and serato._id3(f) is not None}
    off = {rel: (lambda lead: lead - ENGINE_MP3 if lead else 0.0)(lead_of(songs[rel])[0]) for rel in files}
    held = {}
    for rel, f in files.items():
        try:
            g = serato.grid(f)
        except Exception:
            g = None
        if g:
            held[rel] = (*norm(round(g[0], 2), (g[1] + off[rel]) * 1000), os.path.getmtime(f))
        else:
            held[rel] = None

    def write(grids, backups):
        full, later = [], []
        for rel, e in grids.items():
            f = files[rel]
            st = os.stat(f)
            was = seratoswap.seen(f) if os.environ.get(seratoswap.LOG) else None
            try:
                serato.set_grid(f, e["bpm"], e["ms"] / 1000.0 - off[rel], same_size=True)
                seratoswap.note(f, was)
            except serato.NoRoom:
                # a copy Serato hasn't read yet has no tag to put it in (it would grow): it waits, quietly
                (later if not serato.tagged(f) else full).append(rel)
                continue
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
        if full:
            problems.append(f"Serato: no spare room in the tag for the beat grid of {', '.join(sorted(full)[:5])}")
        for rel in full + later:
            grids.pop(rel, None)
    return Place("serato@" + label(job, usb), held, write, off={r: o * 1000 for r, o in off.items()})


# ---- one grid on every app: the main app's (Options: Main app) -------------------------------------------------

MAIN_APPS = ("rekordbox", "engine", "serato")
CARRY = "grid-carry.json"  # {rel: {"from": the place its grid came from, "grid": [bpm, ms], "seen": {place: the grid
#                           last seen or written there, on its own clock}, "was": {place: the grid it held before The
#                           Crate first wrote one there}, "back": {place: the main app's grid that stayed out there
#                           (back()), "deck": the USB's grid The Crate's own
#                           Engine DJ row gets then (deck())}}}: songs you set no grid for
CHECK = "grid-check.json"  # {"at", "usb", "differ": [rel], "both": [{"rel", "places", "kept", "t"}], "match": the
#                           next run puts the main app's grid over every other app's, asked or not (Match them)}


def main_of(job):
    m = str(job.get("main") or "")
    return m if m in MAIN_APPS else ""


def app_of(name):
    """The app a place is: "mac" and "usb@X" are rekordbox, "engine@X" Engine DJ, "serato@X" Serato."""
    n = name.split("@")[0]
    return "rekordbox" if n in ("mac", "usb") else n


def _read(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(dir, name, data):
    tmp = os.path.join(dir, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(dir, name))


def target(rel, song, places, main):
    """The grid every app should play for a song you set none for: (bpm, ms on rekordbox's clock, where from). The
    main app's own analysis (a deck's own row in Engine DJ, never one The Crate wrote); where it has none,
    rekordbox's (this Mac's, else the USB's own export), else The Crate's (beats.py), which are what The Crate's own
    Engine DJ rows play (tempo.settle). None for none at all."""
    for app in dict.fromkeys((main, "rekordbox")):
        for p in places:  # (rekordbox on this Mac before the USB's copy of its library)
            if app_of(p.name) == app and p.have.get(rel) and rel not in (getattr(p, "ours", None) or ()):
                g = p.have[rel]
                return g[0], g[1], p.name
    lead, own = lead_of(song)
    if own.get("bpm") and isinstance(own.get("first"), (int, float)):
        return (*norm(float(own["bpm"]), (own["first"] + LATE + lead) * 1000), "crate")
    return None


def carried(dir):
    """{rel: (bpm, ms on rekordbox's clock)} of the songs whose grid came from a main app that isn't rekordbox
    (CARRY), for tempo.settle: The Crate's own Engine DJ rows play it too."""
    out = {}
    for rel, h in _read(dir, CARRY).items():
        g = h.get("grid") if isinstance(h, dict) else None
        if isinstance(g, list) and len(g) == 2 and app_of(str(h.get("from") or "")) in ("engine", "serato") and \
                not h.get("back"):
            out[rel] = (float(g[0]), float(g[1]))
    return out


def check_put(dir, **kv):
    """Changes CHECK under the lock (a run's end, the page's buttons): None removes a key."""
    with _lock(dir):
        c = _read(dir, CHECK)
        for k, v in kv.items():
            if v is None:
                c.pop(k, None)
            else:
                c[k] = v
        _save(dir, CHECK, c)
        return c


def known(p, rel, g, b, h, cdj, song):
    """Whether the grid an app holds may be replaced by the main app's unasked: a deck's own analysis in Engine DJ
    (not moved by hand: engine.moved), the USB's copy of this Mac's rekordbox not moved on a CDJ, what The Crate saw
    or put there last (unmoved since), or The Crate's own grid (beats.py, what serato.py writes). Anything else may
    be a grid moved by hand before The Crate kept track: it stays until you press Match them (check lists it)."""
    if app_of(p.name) == "engine":
        return rel not in (getattr(p, "moved", None) or ())
    if b:
        return same(p.own(rel, g), b)
    if p.name.startswith("usb@") and cdj is not None:
        return rel not in cdj
    if isinstance(h.get("grid"), list) and same(g[:2], h["grid"]):
        return True
    own = target(rel, song, [], "")
    return bool(own) and same(g[:2], own[:2])


def usb_moved(job, places, dats):
    """{rel} whose grid was moved in rekordbox on the USB itself, or on a CDJ (rekordbox_usb.edited); None when
    rekordbox isn't on this Mac (the USB's library is then rekordbox's own, the one to follow)."""
    if not any(p.name == "mac" for p in places) or not any(p.name.startswith("usb@") for p in places):
        return None
    try:
        import rekordbox_usb
        return set(rekordbox_usb.edited(job, {rel: {"anlz": d} for rel, d in dats.items()}))
    except Exception:
        return set()


def may_write(p, rel, main, places):
    """Whether the main app's grid goes into this place: never rekordbox on this Mac while it's the main app (it's
    the source), nor the USB's rekordbox library then when this Mac has no rekordbox (it's the source then); never a
    row The Crate wrote in Engine DJ (engine.py writes those from the settled grid, tempo.py); never while open."""
    if not p.open or rel in (getattr(p, "ours", None) or ()):
        return False
    if app_of(p.name) == "rekordbox" and main == "rekordbox":
        return p.name.startswith("usb@") and any(q.name == "mac" for q in places)
    return True


def yours(dir, rel, moved):
    """A grid you moved in rekordbox (this Mac's or the USB's; the newest last): the whole song is yours (yourwork.py),
    its cues stay exactly where you put them."""
    for when, p in sorted(moved, key=lambda m: m[0]):
        if p.name == "mac" or p.name.startswith("usb@"):
            yourwork.grid_moved(dir, [rel], "mac" if p.name == "mac" else "usb", when)


def off(ms, g, beats=1):
    """How far (ms) the furthest of these cues is from grid g's nearest beat (beats 4: nearest downbeat)."""
    step = beats * 60000.0 / g[0]
    return max(abs((m - g[1] + step / 2) % step - step / 2) for m in ms)


def fits(ms, a, b):
    """These cues sit on grid a's beats (or downbeats) and not on grid b's."""
    return bool(ms) and any(off(ms, a, n) <= FIT and off(ms, b, n) > off(ms, a, n) + FIT for n in (4, 1))


def worse(ms, was, new):
    """Do these cues sit worse on grid new than on grid was: fewer of them on a beat, or as many but fewer on a bar?"""
    for n in (1, 4):
        a, b = (sum(off([m], g, n) <= FIT for m in ms) for g in (was, new))
        if a != b:
            return a > b
    return False


def back(dir):
    """{rel: {place: the main app's grid}}: the songs whose grid there stayed, as their cues sit worse on the main
    app's new analysis (carry): no other step puts that analysis in either (tempo.settle, rekordbox_usb.write)."""
    return {rel: h["back"] for rel, h in _read(dir, CARRY).items() if isinstance(h, dict) and h.get("back")}


def deck(dir, usb):
    """({rel: the USB's analysis file}, {rel}): the songs whose Engine DJ row The Crate wrote plays the grid their cues
    sit on, the USB's (carry), for tempo.settle; and those you took that back on (Undo: it plays the main app's)."""
    out, undone = {}, set()
    for rel, h in _read(dir, CARRY).items():
        d = h.get("deck") if isinstance(h, dict) else None
        if not isinstance(d, dict):
            continue
        if d.get("place") in (h.get("keep") or {}):
            undone.add(rel)
        elif usb and h.get("back") and reads(usb + d["file"], d["grid"]):
            out[rel] = usb + d["file"]
    return out, undone


def hands(dir, job, every, places, main, problems):
    """{rel: (when, place, [ms])}: where in rekordbox (this Mac's or the USB's) you set, moved or took out a cue last,
    when a song's grids differ between the apps (yourwork.hands): the grid there is the one you placed it on."""
    if "cues" not in job or job.get("follow") or not main or not any(p.name == "mac" for p in places) or \
            not any(p.name.startswith("usb@") for p in places):
        return {}
    try:
        if not any(len({norm(*p.have[rel][:2]) for p in places if p.have.get(rel)}) > 1 for rel in every) and \
                not any(p.name.startswith("usb@") and "main" in r and r.get("why") == p.name
                        for r in history(dir) for p in places):
            return {}
        import cues
        got = yourwork.hands(dir, job["src"], job["usb"], job["cues"], sorted(every),
                             job.get("is_open") or cues.running, job.get("master"))
    except Exception as e:  # (the cue run says what's wrong with a library itself)
        problems.append(f"where you set cues last couldn't be read, so no grid was taken from there: {e}"[:300])
        return {}
    at = {"mac" if p.name == "mac" else "usb": p for p in places if p.name == "mac" or p.name.startswith("usb@")}
    return {rel: (h[0], at[h[1]], h[2]) for rel, h in got.items() if at[h[1]].have.get(rel)}


def hand(rel, hands, moved, now, rows=()):
    """The grid your cues were set on, when it's the song's: (when, place, grid), else None. moved: the grids you moved
    yourself ([(when, place)]), now: the song's grid and since when. A grid you moved stays, unless you set a cue
    later on another one that it doesn't fit. rows: the grid history (one The Crate replaced there, before it knew
    this, comes back when your cues sit on it)."""
    if rel not in hands:
        return None
    when, p, ms = hands[rel]
    g, last = p.have[rel][:2], max(moved, key=lambda m: m[0]) if moved else None
    if last:
        now = (*last[1].have[rel][:2], last[0])
    if not same(g, now[:2]):
        if not now[2] or when > now[2] and fits(ms, g, now):
            return when, p, g
    elif not now[2] and p.name != "mac":
        r = next((r for r in reversed(rows) if r.get("rel") == rel and r.get("why") == p.name and r.get("main")), None)
        if r and not same((r["bpm"], r["ms"]), g) and fits(ms, (r["bpm"], r["ms"]), g):
            return when, p, (r["bpm"], r["ms"])
    return None


def carry(dir, job, every, edits, songs, places, main, dats, lines, writes, was, hand_of=None):
    """Every song you set no grid for: the main app's grid into the other apps (writes, {place: {rel: grid}}).
    hand_of: where you set each song's cues last (hands): that library's grid is the song's.
    A grid moved by hand in another app since (on a deck, a CDJ, in Serato or rekordbox) is the newest edit: it
    becomes the song's grid as if set in the Cue Editor (adopted, Undo brings the main app's back) and goes
    everywhere; moved in two apps, the newest wins and the song goes on the check list (CHECK "both"). Returns the
    carry notes (CARRY), saved once the writes are done. What a place held before The Crate first wrote there is
    kept ("was"), never thrown away. An analysis the main app made itself never goes over a grid the song's cues sit
    better on (worse): both stay, the song goes on the check list, and Match them gives every app the better one."""
    held = _read(dir, CARRY)
    follow = bool(job.get("follow"))
    cdj = usb_moved(job, places, dats) if not follow else None
    match = bool(job.get("match") or _read(dir, CHECK).get("match"))
    both, kept, stay, fixed, hand_of = [], {}, set(), set(), hand_of or {}
    rows = history(dir) if hand_of else ()
    for rel in sorted(every):
        if rel in edits:
            continue
        t = target(rel, every[rel], places, main)
        if not t:
            continue
        mine = t[:2]
        h = held.setdefault(rel, {})
        seen = h.setdefault("seen", {})
        moved = []
        for p in places:
            g = p.have.get(rel)
            if not g or (follow and p.name != "mac"):
                continue
            b = seen.get(p.name)
            if app_of(p.name) == "engine":  # (unmoved since The Crate put a grid there: not a new move)
                hit = rel in (getattr(p, "moved", None) or ()) and not same(g[:2], mine) and not (
                    b and same(p.own(rel, g), b))
            elif p.name.startswith("usb@") and cdj is not None:
                hit = rel in cdj and not same(g[:2], mine) and not (b and same(p.own(rel, g), b))
            else:
                hit = bool(b) and not same(p.own(rel, g), b) and (p.name == t[2] or not same(g[:2], mine))
            if hit:
                moved.append((g[2], p))
        yours(dir, rel, moved)
        own = hand(rel, hand_of, moved, (*mine, 0), rows) if not h.get("keep") else None
        set_on = rel in hand_of and same(hand_of[rel][1].have[rel][:2], mine)  # (your cues' grid: goes everywhere)
        if own and own[1].name != t[2]:
            when, p, g = own
            if moved:  # (a grid you moved lost to it: on the check list)
                both.append({"rel": rel, "places": sorted({p.name, *[m[1].name for m in moved]}), "kept": p.name,
                             "t": time.time(), "lost": {m[1].name: list(norm(*m[1].have[rel][:2])) for m in moved
                                                        if m[1] is not p}})
            e = dict(put(dir, rel, g[0], g[1], was=mine, why="adopted"), by=p.name)
            e["done"] = dict(seen, **({p.name: p.own(rel, g)} if same(g, p.have[rel][:2]) else {}))
            edits[rel], songs[rel] = e, every[rel]
            held.pop(rel, None)
            lines.append(f"grid: {rel} keeps the grid you set its cues on, in {p.name}")
            continue
        if [m for m in moved if m[1].name != t[2]] and not own:
            when, p = max(moved, key=lambda m: m[0])
            if len({norm(*m[1].have[rel][:2]) for m in moved}) > 1 and len(moved) > 1:
                both.append({"rel": rel, "places": sorted(m[1].name for m in moved), "kept": p.name, "t": time.time(),
                             "lost": {m[1].name: list(norm(*m[1].have[rel][:2])) for m in moved if m[1] is not p}})
            if p.name != t[2]:
                g = p.have[rel]
                e = dict(put(dir, rel, g[0], g[1], was=mine, why="adopted"), by=p.name)
                e["done"] = dict(seen, **{p.name: p.own(rel, g)})
                edits[rel], songs[rel] = e, every[rel]
                held.pop(rel, None)
                lines.append(f"grid: {rel} follows the grid moved in {p.name}")
                continue
        src = next((p for p in places if p.name == t[2]), None)
        better = []
        if src and not set_on and any(p is not src and p.have.get(rel) and not same(p.have[rel][:2], mine)
                                      for p in places) and src.auto(rel):
            ms = next((m for p in sorted(places, key=lambda p: (not p.name.startswith("usb@"), p.name != "mac"))
                       for m in [p.cues(rel)] if m), [])
            better = [p for p in places if p is not src and p.have.get(rel) and p.name not in (h.get("keep") or {})
                      and rel not in (getattr(p, "ours", None) or ()) and worse(ms, p.have[rel][:2], mine)]
        if better and match and not follow:
            p = better[0]
            g = p.have[rel]
            e = dict(put(dir, rel, g[0], g[1], was=mine, why="adopted"), by=p.name)
            e["done"] = dict(seen, **{p.name: p.own(rel, g)})
            edits[rel], songs[rel] = e, every[rel]
            held.pop(rel, None)
            lines.append(f"grid: {rel} gets the grid its cues sit on, in {p.name}")
            continue
        better = {p.name for p in better} if not match else set()
        h["back"] = {**{n: g for n, g in (h.get("back") or {}).items() if n not in {p.name for p in places}},
                     **{n: list(mine) for n in sorted(better)}}
        if not h["back"]:
            h.pop("back")
        home = next((p for p in places if p.name in better and p.name.startswith("usb@")), None)  # (its cues' grid)
        if not home and any(p.name.startswith("usb@") for p in places):
            h.pop("deck", None)
        at = h.get("kept_at")
        if h.get("keep") and not (at and len(at) == 2 and same(mine, at)):  # (the main app's grid moved since Undo)
            h.pop("keep", None), h.pop("kept_at", None)
            lines.append(f"grid: {rel} follows the grid moved in {t[2]}")
        h.update({"from": t[2], "grid": list(mine)})
        keep = h.get("keep") or {}
        for p in places:
            if rel not in p.have:
                continue
            g = p.have[rel]
            kg = keep.get(p.name)
            if kg and p.name != t[2]:  # (Undo gave this app its own grid back: it keeps it)
                if g and same(g[:2], kg):
                    seen[p.name] = p.own(rel, g[:2])
                elif may_write(p, rel, main, places):
                    writes.setdefault(p.name, {})[rel] = {"bpm": kg[0], "ms": kg[1]}
                continue
            give = home.have[rel][:2] if home and app_of(p.name) != "rekordbox" and p.name not in better else mine
            if p.name == t[2] or (g and same(g[:2], give)):
                if not (follow and p.name != "mac"):
                    seen[p.name] = p.own(rel, g[:2] if p.name == t[2] else give)
                continue
            if p.name in better:
                stay.add(rel)
                continue
            if give is not mine and g and rel in (getattr(p, "ours", None) or ()) and p.open:
                fixed.add(rel)  # (The Crate's own row: engine.py writes the settled grid, tempo.settle)
                if not h.get("deck"):
                    was[(p.name, rel)] = {"rel": rel, "bpm": g[0], "ms": g[1], "t": time.time(), "why": p.name,
                                          "main": True, "settled": True}
                h["deck"] = {"file": home.file(rel), "grid": list(give), "place": p.name}
                continue
            if not may_write(p, rel, main, places):
                continue
            if g and not match and not set_on and not known(p, rel, g, seen.get(p.name), h, cdj, every[rel]):
                kept[p.name] = kept.get(p.name, 0) + 1  # (maybe moved by hand: never replaced unasked)
                continue
            writes.setdefault(p.name, {})[rel] = {"bpm": give[0], "ms": give[1]}
            if give is not mine:
                fixed.add(rel)
            if g:
                h.setdefault("was", {}).setdefault(p.name, list(g[:2]))
                was[(p.name, rel)] = {"rel": rel, "bpm": g[0], "ms": g[1], "t": time.time(), "why": p.name,
                                      "main": True}
    for name, n in sorted(kept.items()):
        lines.append(f"grid: {n} song{'s' if n != 1 else ''} in {name} kept as {'they are' if n != 1 else 'it is'} "
                     "until you press Match them")
    if stay:
        lines.append(f"grid: {len(stay)} song{'s' if len(stay) != 1 else ''} kept the grid {'their' if len(stay) != 1 else 'its'} "
                     f"cues sit on: the new analysis in {main} doesn't fit them: " + "; ".join(sorted(stay)))
    if fixed:
        lines.append(f"grid: {len(fixed)} song{'s' if len(fixed) != 1 else ''} on the decks {'get' if len(fixed) != 1 else 'gets'} "
                     "the USB's grid, which the cues sit on")
    if both:
        with _lock(dir):
            c = _read(dir, CHECK)
            c["both"] = [b for b in c.get("both") or [] if b.get("rel") not in {x["rel"] for x in both}] + both
            _save(dir, CHECK, c)
    return held


def check(job):
    """The self-check after a run wrote the USB: the songs whose grid isn't the same in every app there (and
    rekordbox on this Mac), compared exactly, each on its own clock. Kept in CHECK for the page's one-line chip,
    whose button runs the sync that matches them. Reads only. Returns a line for the log ("" when all match)."""
    import cues
    dir, src = job["dir"], job["src"]
    job.setdefault("backups", os.path.join(dir, "dj-backups"))
    usb = (job.get("usb") or "").rstrip("/")
    job["usb"] = usb
    main = main_of(job) or "rekordbox"
    every = {s["rel"]: s for s in job.get("songs") or [] if s.get("rel")}
    if not usb or not os.path.isdir(usb) or not every:
        return ""
    edits, problems, closers, places = load(dir), [], [], []
    is_open = job.get("is_open") or cues.running
    mp, extra = mac_place(job, every, problems, is_open)
    dats = {}
    if mp:
        places.append(mp)
        closers.append(extra[0].close)
        dats = extra[1]
    whys = {}
    clock = clocks(dir, src, every, dats, whys=whys)
    try:
        up = usb_place(job, every, problems, is_open)
        if up:
            places.append(up[0])
            closers.append(up[1].close)
        apart = untimeable(whys)
        for make in (lambda: engine_place(job, every, problems, clock, apart), lambda: serato_place(job, every, problems)):
            try:
                p = make()
            except Exception:
                p = None
            if p:
                places.append(p)
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass
    differ, untimed, analyse, held = [], [], [], _read(dir, CARRY)
    for rel in sorted(every):
        e = edits.get(rel)
        t = (e["bpm"], e["ms"], "") if isinstance(e, dict) and e.get("bpm") else target(rel, every[rel], places, main)
        if not t:
            continue
        c = e if isinstance(e, dict) else held.get(rel) if isinstance(held.get(rel), dict) else {}
        keep = c.get("keep") or {}
        if keep and c is not e and not same(t[:2], c.get("kept_at") or (0, 0)):
            keep = {}  # (the main app's grid moved since Undo: every app should follow it)
        on = [p for p in places if p.have.get(rel) and not (rel in apart and app_of(p.name) == "engine")]
        if rel.lower().endswith(".mp3") and rel not in clock and any(app_of(p.name) == "engine" for p in on) and \
                any(app_of(p.name) == "rekordbox" for p in on):
            if mp3clock_in_rekordbox(whys.get(rel)):  # (rekordbox's analysis missing, or of another copy)
                analyse.append(rel)
            else:  # (not measured yet: the next sync, Match them, measures it)
                untimed.append(rel)
                differ.append(rel)
            continue
        for p in on:
            g = p.have[rel]
            if p.name == t[2] or not p.open:  # (a copy Serato hasn't tagged yet: it waits; rekordbox open)
                continue
            if not same(g[:2], tuple(keep[p.name]) if p.name in keep else t[:2]):  # (kept: its own, by Undo)
                differ.append(rel)
                break
    check_put(dir, at=time.time(), usb=usb, differ=differ, untimed=untimed, analyse=analyse)
    said = [f"{len(differ)} song{'s' if len(differ) != 1 else ''} not on the same beat in every app"
            + (f" ({len(untimed)} not timed for Engine DJ yet)" if untimed else "")] if differ else []
    if analyse:
        said.append(f"{len(analyse)} song{'s' if len(analyse) != 1 else ''} to analyse in rekordbox for Engine DJ")
    return "grid check: " + "; ".join(said) if said else ""


def untimeable(whys):
    """MP3s with no header nothing can time (no MP3 sound, unreadable): Engine DJ keeps its own analysis of them.
    Any MP3 with a header gets a start (mp3clock: measured, else the header's) and stays synced and checked."""
    import mp3clock
    return {r for r, w in whys.items() if r.lower().endswith(".mp3") and not mp3clock_in_rekordbox(w)
            and w != mp3clock.DISPUTED}  # (disputed: under Match them, which measures more of it)


def mp3clock_in_rekordbox(why):
    """A song only analysing it in rekordbox can time (mp3clock.in_rekordbox)."""
    try:
        import mp3clock
        return mp3clock.in_rekordbox(why)
    except ImportError:
        return False


def clocks(dir, src, songs, dats, budget=0.0, whys=None, more=False):
    """{rel: an MP3's measured start in Engine} as cues.py keeps them (mp3-clock.json): one not measured yet is
    measured now, within budget seconds, against rekordbox's analysis of it on this Mac, else the USB's own export."""
    try:
        import mp3clock
        ext = {}
        for r, s in songs.items():
            a = dats.get(r) or (s.get("anlz") if isinstance(s, dict) else "") or ""
            ext[r] = a[:-3] + "EXT" if a.endswith(".DAT") and os.path.isfile(a[:-3] + "EXT") else ""
        got, why = mp3clock.clocks(dir, src, ext, budget=budget, more=more) if more else \
            mp3clock.clocks(dir, src, ext, budget=budget)
        if whys is not None:
            whys.update(why)  # (why each that can't be measured can't: rekordbox's analysis missing or of another copy)
        return got
    except Exception:
        return {}


def run(job):
    """Puts every grid you set into every library there; returns lines for the log (PROBLEM for a failure)."""
    import cues
    dir, src = job["dir"], job["src"]
    job.setdefault("backups", os.path.join(dir, "dj-backups"))
    usb = (job.get("usb") or "").rstrip("/")
    job["usb"] = usb
    follow = bool(job.get("follow"))
    edits = load(dir)
    main = main_of(job)
    every = {s["rel"]: s for s in job.get("songs") or [] if s.get("rel")}
    songs = {rel: s for rel, s in every.items() if rel in edits}
    if not songs and not (main and every):
        return []
    lib = every if main else songs  # (with a main app, every song's grid is matched to it: carry())
    problems, lines, closers = [], [], []
    if usb and os.path.isdir(usb):  # (checked again here, just before its libraries open: the stick the run started
        import usbroles  # on, by its id; the songs' analysis before this can take a long while)
        if not usbroles.guard(dir, usb, "The beat grids", role="keep" if follow else "main"):
            problems.append("the USB isn't the one this run started on any more, so its grids were left alone")
            usb = job["usb"] = ""
    is_open = job.get("is_open") or cues.running
    places, dats = [], {}
    mp, extra = mac_place(job, lib, problems, is_open)
    if mp:
        places.append(mp)
        closers.append(extra[0].close)
        dats = extra[1]
    whys, match = {}, bool(job.get("match") or _read(dir, CHECK).get("match"))
    clock = clocks(dir, src, lib, dats, float(job.get("budget", 600.0 if match else 60.0)), whys, match)  # (measured now)
    apart = untimeable(whys)
    if usb and os.path.isdir(usb):
        up = usb_place(job, lib, problems, is_open)
        if up:
            places.append(up[0])
            closers.append(up[1].close)
        for make in (lambda: engine_place(job, lib, problems, clock, apart), lambda: serato_place(job, lib, problems)):
            try:
                p = make()
            except Exception as e:
                problems.append(f"a library on the USB couldn't be read for beat grids: {e}"[:300])
                p = None
            if p:
                places.append(p)
    try:
        rows, writes, was, seen, dropped = [], {}, {}, {}, set()
        hand_of = hands(dir, job, every, places, main, problems)
        held = carry(dir, job, every, edits, songs, places, main, dats, lines, writes, was, hand_of) if main else None
        for rel, e in sorted(edits.items()):
            if rel not in songs or not isinstance(e, dict):
                continue
            seen[rel] = e.get("t")
            done = e.setdefault("done", {})
            mine = (e["bpm"], e["ms"])
            # a place whose grid moved since The Crate last put one there (each compared on its own clock): an edit
            # there. Yours already there: it's the newer one. You changed it too since: the later of the two wins.
            moved = []
            for p in places:
                g = p.have.get(rel)
                if follow and p.name != "mac":
                    continue  # (a USB you keep up to date only follows: a grid there is never taken as an edit)
                if not g or not done.get(p.name) or same(p.own(rel, g), done[p.name]) or same(g[:2], mine):
                    continue
                if same(done[p.name], p.own(rel, mine)) or g[2] > e.get("t", 0):
                    moved.append((g[2], p))
            yours(dir, rel, moved)
            own = hand(rel, hand_of, moved, (*mine, e.get("t") or 0)) if not e.get("keep") else None
            if own:
                moved = [own[:2]]
            if moved:
                when, p = max(moved, key=lambda m: m[0])
                rows.append({"rel": rel, "bpm": e["bpm"], "ms": e["ms"], "t": time.time(), "why": "adopted"})
                e.update(bpm=p.have[rel][0], ms=p.have[rel][1], t=time.time(), by=p.name)
                mine = (e["bpm"], e["ms"])
                lines.append(f"grid: {rel} " + (f"keeps the grid you set its cues on, in {p.name}" if own else
                                                f"follows the grid moved in {p.name}"))
            if moved and e.pop("keep", None) is not None:  # (a grid moved by hand since: every app plays it)
                dropped.add(rel)
            keep = e.get("keep") or {}
            for p in places:
                if rel not in p.have:
                    continue
                g = p.have[rel]
                kg = keep.get(p.name)
                want = (kg[0], kg[1]) if kg else mine  # (the grid it moved to itself: Undo on the both alert)
                if g and same(g[:2], want):
                    if not (follow and p.name != "mac"):  # (its mark is Main's, under the same name)
                        done[p.name] = p.own(rel, want)
                    continue
                if not p.open:
                    continue  # (rekordbox is open: next run)
                if getattr(p, "ours", None) is not None and rel in p.ours:
                    continue  # (The Crate's own Engine row: engine.py writes the settled grid; seen next run)
                writes.setdefault(p.name, {})[rel] = {"bpm": want[0], "ms": want[1]} if kg else e
                if g and not kg:
                    was[(p.name, rel)] = {"rel": rel, "bpm": g[0], "ms": g[1], "t": time.time(), "why": p.name}
        for p in places:
            w = writes.get(p.name)
            if not w:
                continue
            try:
                p.write(w, job["backups"])
                if not w:
                    continue
                for rel in w:  # (only what it took: the grid it held goes to the history)
                    if rel not in edits:  # (matched to the main app: carry())
                        if not (follow and p.name != "mac"):
                            held[rel].setdefault("seen", {})[p.name] = p.own(rel, (w[rel]["bpm"], w[rel]["ms"]))
                        if (p.name, rel) in was:
                            rows.append(was[(p.name, rel)])
                        continue
                    if not (follow and p.name != "mac"):
                        edits[rel].setdefault("done", {})[p.name] = p.own(rel, (w[rel]["bpm"], w[rel]["ms"]))
                    if (p.name, rel) in was:
                        rows.append(was[(p.name, rel)])
                lines.append(f"grid: {len(w)} song{'s' if len(w) != 1 else ''} set in {p.name}")
            except Exception as ex:
                problems.append(f"{p.name} couldn't take the beat grid: {ex}"[:300])
        rows += [r for r in was.values() if r.pop("settled", None)]
        if held is not None:
            with _lock(dir):  # (an Undo saved meanwhile: its "keep" stays)
                for rel, c in _read(dir, CARRY).items():  # (only a keep made against the main app's grid now)
                    h = held.get(rel)
                    if isinstance(c, dict) and c.get("keep") and isinstance(h, dict) and \
                            len(c.get("kept_at") or []) == 2 and len(h.get("grid") or []) == 2 and \
                            same(c["kept_at"], h["grid"]):
                        h["keep"], h["kept_at"] = dict(h.get("keep") or {}, **c["keep"]), c["kept_at"]
                _save(dir, CARRY, held)
            if any("@" in p.name for p in places) and _read(dir, CHECK).get("match"):  # (asked once: done, on a USB)
                check_put(dir, match=None)
        with _lock(dir):  # (the page may have saved meanwhile: its newer grid stays, and goes out next run)
            now = load(dir)
            for rel, e in edits.items():
                n = now.get(rel)
                if not isinstance(e, dict) or not isinstance(n, dict):
                    continue
                if rel in seen and n.get("t") == seen[rel]:
                    for k in ("bpm", "ms", "t", "by"):
                        if k in e:
                            n[k] = e[k]
                    if rel in dropped:
                        n.pop("keep", None)
                if rel in seen:
                    n["done"] = e.get("done", {})
                if rel in clock:  # an MP3's measured start: Engine DJ's own rows go by it (tempo.py, engine.py)
                    n["eng"] = clock[rel]
                else:
                    n.pop("eng", None)
            save(dir, now)
            if rows:
                _keep(dir, history(dir) + rows)
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass
    return lines + [f"PROBLEM: {p}" for p in problems]


if __name__ == "__main__":
    j = json.load(sys.stdin)
    print(check(j) if j.get("check") else "\n".join(run(j)))
