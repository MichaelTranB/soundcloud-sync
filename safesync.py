"""Safe sync: before a sync writes rekordbox, Engine DJ, Serato or a USB, what it will change (songs added, cues
changed, playlists changed) and anything of yours it would change; and every sync's restore point, with its Undo.

What of yours a sync can change is a cue you set in one app that another app's newer edit of the same cue would
replace (cues.merge, by the latest edit). Such a cue waits, in every place, until you say Go (the sheet, or the
chip's Review): Guard. Nothing else of yours is ever written over (your own playlists, names you typed and cues
you set are kept by each library's own rules), so the rest of a sync always goes on.

Records, all in The Crate's folder: sync-safe.json (the last plan, the cues waiting, your yeses for them, the
playlists last sent, an Undo's pause) and sync-history.json (each sync's restore point: dj-backups/syncs/<id>/).
Stdlib only: cues.py runs it under The Crate's private Python, dj.py and app.py under the app's own."""
import base64
import contextlib
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata

STATE = "sync-safe.json"
HISTORY = "sync-history.json"
KINDS = ("adds", "cues", "lists")  # (what the sheet counts; each with its own "Don't ask again")
ASK = {"adds": "askAdds", "cues": "askCues", "lists": "askLists"}  # (their options, dj.py's DEFAULTS)
KEEP = 10  # syncs kept with a restore point
OK_FOR = 86400  # a Go for cues of yours holds this long (then a sync asks again)
PAUSE = 86400  # after an Undo, automatic syncs wait this long for your press (never longer)
APPS = ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite")  # (their process names)
# The Crate's own records of what each library holds: they go back with the libraries, so the next sync sees
# no change of yours in what an Undo put back
RECORDS = ("dj-written.json", "dj-lists-written.json", "cues-state.json", "cues-sending.json", "dj-rekordbox-usb.json",
           "dj-engine-grids.json", "dj-rekordbox-anlz.json", "dj-rekordbox-copied.json", "names-shown.json",
           "grid-carry.json", "grid-edits.json", "smart-cues.json", "dj-engine-art.json", "dj-energy-wrote.json")
STAMP = r"(\d{8}-\d{6})(?:-\d+)?"


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def _load(path, empty):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, type(empty)) else empty
    except (OSError, ValueError):
        return empty


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


@contextlib.contextmanager
def _lock(dir):
    """sync-safe.json is changed by cues.py, dj.py and the page: one at a time."""
    with open(os.path.join(dir, ".sync-safe.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def load(dir):
    d = _load(os.path.join(dir, STATE), {})
    for k in ("ok", "held", "sent"):
        d[k] = d.get(k) if isinstance(d.get(k), dict) else {}
    return d


def save(dir, d):
    _save(os.path.join(dir, STATE), d)


# Cues of yours: a cue two apps changed since the last sync, where the newer edit would replace the other one

def sig(rel, key, lost):
    """One conflict, as it stands: the song, the cue and each place's edit. A new edit makes a new one (asked anew)."""
    each = sorted(json.dumps([p, v], sort_keys=True, default=str) for p, v in lost)
    return hashlib.sha1(json.dumps([nfc(rel), key, each]).encode()).hexdigest()[:20]


class Guard:
    """merge()'s check for a cue of yours about to be replaced. ask False ("Don't ask again for cues"): every one
    goes, as before. ok: the conflicts you said Go to. plan: only counting (nothing waits)."""

    def __init__(self, ok=(), ask=True, plan=False):
        self.ok, self.ask, self.plan = set(ok), ask, plan
        self.found, self.held = [], set()

    def check(self, rel, key, win, lost, must=False, by=None):
        """win: (place, its cue) that wins; lost: [(place, your cue there)] it replaces. True: go ahead. must: it
        waits for your Go even with "Don't ask again" (a cue only Serato has, never seen to change: cues.serato_take).
        by: what the conflict is made of, for its sig (default win and lost; one side's own, when the other's form
        changes from run to run while it waits)."""
        s = sig(rel, key, by if by is not None else [(p, v) for p, v in lost] + [win])
        lose = {}
        for p, v in lost:
            lose.setdefault(app(p), _ms(v))
        self.found.append({"rel": nfc(rel), "key": key, "sig": s, "win": {"app": app(win[0]), "ms": _ms(win[1])},
                           "lose": [{"app": a, "ms": m} for a, m in lose.items()]})
        if self.plan or (not self.ask and not must) or s in self.ok:
            return True
        self.held.add((nfc(rel), key))
        return False


def app(place):
    """A cue place's name (cues.py: "mac", "engine@USB", "usbdb@USB"...) as the page says it."""
    kind = place.split("@")[0]
    return {"mac": "rekordbox", "engine": "Engine DJ", "serato": "Serato", "traktor": "Traktor",
            "vdj": "VirtualDJ"}.get(kind, "USB")


def _ms(v):
    return v.get("ms") if isinstance(v, dict) else None


def guard(dir, ask=True, plan=False):
    d = load(dir)
    now = time.time()
    return Guard({s for s, t in d["ok"].items() if isinstance(t, (int, float)) and t > now}, ask, plan)


def held_put(dir, where, g):
    """After a run: the cues of yours waiting on this USB (where: its name), for the chip. Old yeses go."""
    with _lock(dir):
        d = load(dir)
        d["held"][where] = [f for f in g.found if (f["rel"], f["key"]) in g.held]
        if not d["held"][where]:
            d["held"].pop(where)
        now = time.time()
        d["ok"] = {s: t for s, t in d["ok"].items() if isinstance(t, (int, float)) and t > now}
        save(dir, d)


def held(dir):
    return [dict(f, usb=u) for u, fs in load(dir)["held"].items() if isinstance(fs, list) for f in fs]


def approve(dir, sigs):
    """Go: these conflicts go ahead at the next sync (the newer edit wins, as without asking)."""
    with _lock(dir):
        d = load(dir)
        for s in sigs:
            if isinstance(s, str) and s:
                d["ok"][s] = time.time() + OK_FOR
        save(dir, d)


# The plan: what a sync would change now (dj.py --plan works it out; the page shows it)

def plan_put(dir, plan):
    with _lock(dir):
        d = load(dir)
        d["plan"] = dict(plan, at=time.time())
        save(dir, d)


def _lists_of(lists, mine, folders=()):
    out, at = {}, {i: [n] for _, n, ids in folders or () for i in ids}  # (a playlist of yours by its folder too)
    for name, items in lists or ():
        out["c:" + name] = sorted(nfc(s["rel"] if isinstance(s, dict) else s) for s in items)
    for i, name, rels in mine or ():
        out["m:" + str(i)] = [name] + [nfc(r) for r in rels] + ([at[i]] if i in at else [])
    return {k: hashlib.sha1(json.dumps(v).encode()).hexdigest()[:16] for k, v in out.items()}


def lists_sent(dir, lists, mine, folders=()):
    """After a sync wrote them: the playlists the decks have now, to count what the next one changes."""
    with _lock(dir):
        d = load(dir)
        d["sent"] = _lists_of(lists, mine, folders) if mine is not None else {
            **{k: v for k, v in d["sent"].items() if k.startswith("m:")}, **_lists_of(lists, ())}
        save(dir, d)


def lists_changed(dir, lists, mine, known=(), folders=()):
    """How many playlists a sync would change: new ones and ones whose songs differ. No record yet: the ones no
    library has had (known: the names the decks' libraries have from The Crate, ledger.py's)."""
    sent = load(dir)["sent"]
    now = _lists_of(lists, mine or (), folders)
    if not sent:
        names = {nfc(n) for n in known}
        return sum(1 for name, _ in lists or () if nfc(name) not in names)
    return sum(1 for k, v in now.items() if sent.get(k) != v)


def status(dir, options=None):
    """What the page shows: the plan, the cues of yours waiting, the syncs to undo, an Undo's pause, the asks."""
    d = load(dir)
    o = options or {}
    h = history(dir)
    rows = [dict({k: r.get(k) for k in ("id", "at", "sticks", "libs", "undone", "redo")},
                 size=(r.get("size") or 0) + (r.get("redoSize") or 0), rest=bool(r.get("rest"))) for r in h][::-1]
    p = paused(dir, d)
    n = next((n for n, r in enumerate(h) if r.get("rest")), None)
    later = [{"id": r["id"], "at": r.get("at"), "n": sum(x.get("n") or 0 for x in r.get("parts") or ())}
             for r in h[n + 1:] if not r.get("undone")] if n is not None else []
    return {"plan": d.get("plan"), "held": held(dir), "rows": rows, "paused": p,
            "ask": {k: bool(o.get(ASK[k], True)) for k in KINDS}, "undo": d.get("undoing"),
            "rest": h[n]["id"] if n is not None else None, "later": later}


def undo_said(dir, said, running=False, redo=False, kept=0, left=()):
    """Sync history's Undo or Redo: running, then done ("") or what stopped it, for the page; kept: the changes you
    made after that sync, left as you have them; left: what the Undo left as the sync made it (safesync.left)."""
    with _lock(dir):
        d = load(dir)
        d["undoing"] = {"at": time.time(), "running": running, "said": said or "", "redo": bool(redo),
                        "kept": int(kept or 0), "left": list(left or ())}
        save(dir, d)


# An Undo's pause: the automatic syncs (plug-in, rekordbox or Engine closing) wait for your press, so an Undo
# isn't redone behind your back; a day at most

def paused(dir, d=None):
    d = d or load(dir)
    t = d.get("paused")
    return bool(isinstance(t, (int, float)) and time.time() - t < PAUSE)


def resume(dir):
    with _lock(dir):
        d = load(dir)
        if d.pop("paused", None) is not None:
            save(dir, d)


# Restore points: what each sync changed, item by item (a library's row and field, an analysis file, a pad in
# Serato's tag, a crate, a line of The Crate's records), with what it held before and what the sync wrote. Undo
# puts back only what still holds what the sync wrote: anything you changed since stays as you have it (counted
# for the page: "Kept 3 changes you made after this sync"). A library file that can't be read item by item is put
# back only while it's still just as the sync left it. Nothing is ever swapped in whole over a change of yours.

LOG = "CRATE_SYNC_LOG"  # (while a sync runs: where Serato's tag writes note what they changed, seratoswap.note)
CAP = 2 * 1024 ** 3  # restore points together at most this, or 5% of the free disk if that's less
SHARE = 0.05
BIG = 2048  # (a value longer than this is kept as its hash where only a match is needed)
# a library's own bookkeeping, changed with every write: it goes back with the row, never counted as yours
BOOK = {"usn", "rb_local_usn", "created_at", "updated_at", "rb_data_status", "rb_local_data_status",
        "rb_local_deleted", "rb_local_synced", "rb_insync_hash", "rb_insync_local_usn", "lastEditTime"}
BOOK_TABLES = {"agentRegistry"}
PLAIN = b"SQLite format 3\x00"
WHERE = {"usb": "PIONEER/rekordbox/exportLibrary.db", "pdb": "PIONEER/rekordbox/export.pdb",
         "engine": "Engine Library/Database2/m.db"}
LIBS = {"mac": "rekordbox", "xml": "rekordbox", "usb": "USB", "pdb": "USB", "engine": "Engine DJ",
        "tags": "Serato", "crates": "Serato", "nml": "Traktor", "vdjdb": "VirtualDJ", "vdjlists": "VirtualDJ"}
# The private Python reads rekordbox's locked libraries and Serato's tags; the app's own can't (dj.py runs these)
PY = os.environ.get("CRATE_PY") or next(
    (p for p in map(os.path.expanduser, ("~/.local/share/crate-dj/python/bin/python3",
                                         "~/.local/share/crate-dj/venv/bin/python")) if os.path.exists(p)), "")


def _root(dir):
    return os.path.join(dir, "dj-backups", "syncs")


def history(dir):
    return [r for r in _load(os.path.join(dir, HISTORY), []) if isinstance(r, dict) and r.get("id")]


def _safe(name):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)


def _sticks(volumes):
    """The USBs plugged in: [(name, path, id)] (its name for an id where it has none)."""
    import usbroles
    out = []
    for name, path in usbroles.plugged(volumes):
        try:
            out.append((name, path, usbroles.info(path, volumes)["id"] or name))
        except Exception:
            out.append((name, path, name))
    return out


def _crates(path):
    folder = os.path.join(path, "_Serato_", "Subcrates")
    try:
        return {f for f in os.listdir(folder) if f.startswith("The Crate") and f.endswith(".crate")}
    except OSError:
        return set()


def _here():
    """This Python reads every library (sqlcipher3, mutagen), or it's the private one doing it already (or there's
    no private one: what can't be read here is then put back only whole, while untouched)."""
    if os.environ.get("CRATE_SAFESYNC_IN") or not PY or not os.path.exists(PY):
        return True
    if os.environ.get("CRATE_SAFESYNC_SUB"):  # (the other route, for the tests)
        return False
    try:
        import sqlcipher3  # noqa: F401
        import mutagen  # noqa: F401
        return True
    except ImportError:
        return False


def _via(op, **kw):
    """op run in the private Python: its answer."""
    env = dict(os.environ, CRATE_SAFESYNC_IN="1")
    env.pop("CRATE_SAFESYNC_SUB", None)
    r = subprocess.run([PY, os.path.abspath(__file__), "--op", op], input=json.dumps(kw), capture_output=True,
                       text=True, timeout=1800, env=env, cwd=os.path.dirname(os.path.abspath(__file__)))
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["it stopped"])[-1][:300])
    return json.loads(r.stdout.strip().splitlines()[-1])


def begin(dir, volumes):
    """Before a sync: what's in dj-backups now, and copies of The Crate's records and its Serato crates. Serato's
    tag writes from now on note what they change (LOG)."""
    folder = os.path.join(dir, "dj-backups")
    os.makedirs(_root(dir), exist_ok=True)
    nxt = os.path.join(_root(dir), ".next")
    if os.path.isdir(nxt):
        shutil.rmtree(nxt, ignore_errors=True)  # (The Crate's own copy, from a run that stopped)
    os.makedirs(os.path.join(nxt, "crate"))
    for f in RECORDS:
        try:
            shutil.copy2(os.path.join(dir, f), os.path.join(nxt, "crate", f))
        except OSError:
            pass
    crates = {}
    for name, path, uid in _sticks(volumes):
        have = _crates(path)
        if have:
            to = os.path.join(nxt, "serato", _safe(uid or name))
            os.makedirs(to, exist_ok=True)
            for f in have:
                shutil.copy2(os.path.join(path, "_Serato_", "Subcrates", f), os.path.join(to, f))
            crates[uid or name] = sorted(have)
    os.environ[LOG] = os.path.join(nxt, "tags.jsonl")
    return {"t": time.time(), "had": set(os.listdir(folder)), "crates": crates, "dir": nxt}


FOLDS = "folds.jsonl"


def folded(lib, root="", gone=None, live=None, new=False, files=(), drop=None, rows=()):
    """A merge in this sync: its row went (gone: its id) or handed what it held to the copy that stays (live: that
    copy's id; new: a row put back whole for it, Engine's deck copy). The sync's Undo leaves a merge as it is:
    Duplicates' own Undo is the way back. drop: instead a song the sync only took out (its file off the USB or out
    of the library: the path it had): no merge, so its Undo puts it back while that file is there again, and says
    so where it isn't. lib: mac, usb, engine or serato (by a crate's path); root: the USB ("" for the Mac); files:
    its analysis files that went with it (and its cover's); rows: [(table, key)] of rows only it had that went
    with it (its cover)."""
    log = os.environ.get(LOG)
    if not log:
        return
    e = {"lib": lib, "root": os.path.realpath(root) if root else "", "gone": None if gone is None else str(gone),
         "live": None if live is None else str(live), "new": bool(new),
         "files": [os.path.realpath(f) for f in files], "rows": [[t, str(k)] for t, k in rows]}
    if drop is not None:  # (on a USB: its place on it, so the Undo finds it wherever the USB mounts)
        drop = os.path.realpath(drop)
        e.update(live=None, new=False, drop=os.path.relpath(drop, e["root"]) if e["root"] else drop)
    try:
        with open(os.path.join(os.path.dirname(log), FOLDS), "a") as f:
            f.write(json.dumps(e) + "\n")
    except OSError as x:  # (the sync goes on; its Undo would then take this back too, said here)
        print(f"sync history couldn't note a merge: {x}", file=sys.stderr)


def _folds(nxt, sticks):
    """{(lib, the USB's id or ""): {"gone", "live", "new": {ids}, "files": {paths}, "to": {gone: live}, "drops":
    {id: its file}, "dfiles": {analysis file: id}, "rows": {(table, key): True, or a dropped song's id}}} of this
    sync's merges (Serato's by the crates' paths) and of the songs it only took out (drops: never a merge)."""
    out = {}
    try:
        with open(os.path.join(nxt, FOLDS)) as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    real = {os.path.realpath(p): i for _, p, i in sticks}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        uid = real.get(e.get("root") or "", "") if e.get("root") else ""
        if e.get("root") and not uid:
            continue
        f = out.setdefault((e.get("lib"), uid), {"gone": set(), "live": set(), "new": set(), "files": set(), "to": {},
                                                  "drops": {}, "dfiles": {}, "rows": {}})
        if e.get("drop") is not None:
            if e.get("gone") is not None:
                f["drops"][e["gone"]] = e["drop"]
                f["dfiles"].update({p: e["gone"] for p in e.get("files") or ()})
                f["rows"].update({(t, k): e["gone"] for t, k in e.get("rows") or ()})
            continue
        f["rows"].update({(t, k): True for t, k in e.get("rows") or ()})
        if e.get("gone") is not None:
            f["gone"].add(e["gone"])
        if e.get("live") is not None:
            f["new" if e.get("new") else "live"].add(e["live"])
        if e.get("gone") is not None and e.get("live") is not None:
            f["to"][e["gone"]] = e["live"]
        f["files"].update(e.get("files") or ())
    return out


# Values in the logs: bytes as base64; a long value the sync wrote as its hash (only ever matched)

def _enc(v):
    return {"$b": base64.b64encode(bytes(v)).decode()} if isinstance(v, (bytes, memoryview)) else v


def _dec(v):
    return base64.b64decode(v["$b"]) if isinstance(v, dict) and "$b" in v else v


def _raw(v):
    v = _dec(v)
    return bytes(v) if isinstance(v, (bytes, memoryview)) else v.encode() if isinstance(v, str) else None


def _mark(v):
    b = _raw(v)
    return {"$h": hashlib.sha1(b).hexdigest()} if b is not None and len(b) > BIG else _enc(v)


def _is(cur, want):
    """The value there now still the one in the log."""
    if isinstance(want, dict) and "$h" in want:
        b = _raw(cur)
        return b is not None and hashlib.sha1(b).hexdigest() == want["$h"]
    return _enc(cur) == want


def _wlog(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path + ".tmp", "wt") as f:
        json.dump(items, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def _rlog(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def _sha(path):
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def _link(src, to):
    os.makedirs(os.path.dirname(to), exist_ok=True)
    try:
        os.link(src, to)
    except OSError:
        shutil.copy2(src, to)


def _mac_db():
    return os.environ.get("REKORDBOX_DB") or os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")


def _key(kind):
    """The library's key, as pyrekordbox has it: used here alone, never shown or kept anywhere."""
    from pyrekordbox.utils import deobfuscate
    if kind == "mac":
        from pyrekordbox.masterdb.database import BLOB
    else:
        from pyrekordbox.onelibrary.database import BLOB
    return deobfuscate(BLOB)


def _open(path, kind):
    """A library: (connection, its key or None for a plain one)."""
    with open(path, "rb") as f:
        plain = f.read(16) == PLAIN
    if plain:
        import sqlite3
        return sqlite3.connect(path, isolation_level=None), None
    from sqlcipher3 import dbapi2
    con = dbapi2.connect(path, isolation_level=None)
    key = _key(kind)
    con.execute("PRAGMA key=\"%s\"" % key.replace('"', '""'))
    con.execute("SELECT count(*) FROM sqlite_master").fetchone()
    return con, key


def _q(n):
    return '"' + n.replace('"', '""') + '"'


def _tables(con, schema="main"):
    """{table: (its columns, its key columns)}: virtual tables and their own tables left out."""
    got = con.execute(f"SELECT name, sql FROM {schema}.sqlite_master WHERE type='table'").fetchall()
    virt = [n for n, s in got if (s or "").upper().startswith("CREATE VIRTUAL")]
    out = {}
    for name, sql in got:
        if name.startswith("sqlite_") or name in virt or any(name.startswith(v + "_") for v in virt):
            continue
        info = con.execute(f"PRAGMA {schema}.table_info({_q(name)})").fetchall()
        out[name] = ([r[1] for r in info], [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])])
    return out


def _copy_db(src, to):
    """A library copied to read: a plain one the sqlite way (with what still sits in its -wal, engine.backup's
    way); a locked one as its files (its -shm is only an index of the -wal: sqlite makes its own)."""
    with open(src, "rb") as f:
        plain = f.read(16) == PLAIN
    if plain:
        import engine
        s, d = engine._whole(src, ro=True), engine._whole(to)
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        return
    for e in ("", "-wal"):
        if os.path.isfile(src + e):
            shutil.copy2(src + e, to + e)


# A merge's own changes (_folds): the song rows, the columns that point at a song, what the copy that stays takes
# from the one that goes (rekordbox.hand_over, rekordbox_usb's and engine's own), and the lists closed up behind a
# place that went (its order column, by exactly the places that went before it). A song the sync only took out (a
# drop) is no merge: its rows are marked with its id, and go back with it while its file is there.
SONGS = {"djmdContent": "ID", "content": "content_id", "Track": "id"}
TO_SONGS = ("ContentID", "content_id", "content_id_1", "content_id_2", "trackId")
CARRY = {"djmdContent": ("Rating", "ColorID", "Commnt", "DJPlayCount"), "content": ("rating", "color_id"),
         "Track": ("rating",)}
ORDER = {"djmdSongPlaylist": ("PlaylistID", "TrackNo"), "djmdSongMyTag": ("MyTagID", "TrackNo"),
         "djmdSongHistory": ("HistoryID", "TrackNo"), "djmdSongHotCueBanklist": ("HotCueBanklistID", "TrackNo"),
         "djmdSongRelatedTracks": ("RelatedTracksID", "TrackNo"), "djmdSongSampler": ("SamplerID", "TrackNo"),
         "playlist_content": ("playlist_id", "sequenceNo"), "history_content": ("history_id", "sequenceNo")}
CHAIN = {"PlaylistEntity": ("id", "nextEntityId")}  # (Engine's lists: each place names the next)
CUE_COPY = ("contentCue", "djmdCue", "ContentID")  # (rekordbox's copy of a song's cues as one list: _cue_copies)


def _ids(t, r):
    """The songs a row is of: its own id (a song's row), the songs its columns point at."""
    if not r:
        return set()
    pk = SONGS.get(t)
    return {str(r[c]) for c in TO_SONGS + ((pk,) if pk else ()) if r.get(c) is not None}


def _n(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _is_fold(t, o, n, f):
    """This row's change is a merge's own (f: its ids, _folds): True; a dropped song's (a song the sync only took
    out): that song's id; else None. o, n: the whole row before, after (a song that went, by the row it had; a row
    put back, by the one it has)."""
    if _ids(t, o) & f["gone"] or _ids(t, n) & f["new"]:
        return True
    d = sorted(_ids(t, o) & set(f.get("drops") or ()))
    return d[0] if d else None


def _fold_marks(t, rows, f):
    """rows: [(item, o, n)] of one table (o, n: the whole row before, after). Marks a merge's own (fold) and a
    dropped song's (drop: its id), and splits off what the copy that stays took from the one that went. Returns
    the items."""
    out, went, dropped = [], [], {}
    pk = SONGS.get(t)
    for it, o, n in rows:
        why = _is_fold(t, o, n, f)
        if why is None and it.get("k") and len(it["k"]) == 1:  # (a row only that song had: its cover)
            why = (f.get("rows") or {}).get((t, str(it["k"][0])))
        if why is True:
            out.append((dict(it, fold=True), o, n))
            if n is None:
                went.append(o)
            continue
        if why is not None:
            out.append((dict(it, drop=why), o, n))
            if n is None and t in CHAIN:
                dropped[str(o.get(CHAIN[t][0]))] = why
            continue
        if o and n and pk and str(o.get(pk)) in f["live"] and t in CARRY:
            took = [c for c in CARRY[t] if c in it["a"]]
            if took:
                out.append(({"t": t, "k": it["k"], "b": {c: it["b"][c] for c in took},
                             "a": {c: it["a"][c] for c in took}, "fold": True}, o, n))
                it = dict(it, b={c: v for c, v in it["b"].items() if c not in took},
                          a={c: v for c, v in it["a"].items() if c not in took})
                if not it["a"]:
                    continue
        song = (_ids(t, o) | _ids(t, n)) & f["live"] if t == CUE_COPY[0] else ()
        if song:  # (the kept song's copy of its cues: written again from its cues as the Undo leaves them)
            it = dict(it, cues=min(song))
        out.append((it, o, n))
    only = lambda it, o, n, col: o and n and {c for c in it["a"] if _mine(t, c)} <= {col}
    if t in CHAIN and dropped:  # (the place before a dropped song's names the next one now: it goes with the drop)
        nxt = CHAIN[t][1]
        out = [(dict(it, drop=dropped[str(o.get(nxt))]) if not it.get("fold") and it.get("drop") is None and
                only(it, o, n, nxt) and str(o.get(nxt)) in dropped else it, o, n) for it, o, n in out]
    if not went:
        return [it for it, _, _ in out]
    rest = lambda r, skip: tuple(sorted((c, str(v)) for c, v in r.items() if _mine(t, c) and c not in skip))
    free = lambda it: not it.get("fold") and it.get("drop") is None and id(it) not in marks
    marks = set()
    # (a table without a key: a place the copy that went handed the one that stays, out and in again)
    handed = {rest(o, TO_SONGS) for o in went}
    marks |= {id(it) for it, o, n in out if free(it) and o is None and any(str(n.get(c)) in f["live"] for c in TO_SONGS)
              and rest(n, TO_SONGS) in handed}
    if t in ORDER:  # (the places after one that went moved up by exactly the places gone before them: that stays)
        parent, no = ORDER[t]
        num = lambda r: _n(r.get(no))
        taken = {(str(n.get(parent)), num(n)) for it, o, n in out if id(it) in marks}  # (handed: still there)
        gaps = {}
        for o in went:
            if (str(o.get(parent)), num(o)) not in taken:
                gaps.setdefault(str(o.get(parent)), []).append(num(o))
        fits = lambda o, n: bool(gaps.get(str(o.get(parent)))) and None not in gaps[str(o.get(parent))] and \
            num(o) is not None and str(n.get(parent)) == str(o.get(parent)) and \
            num(n) == num(o) - sum(1 for x in gaps[str(o.get(parent))] if x < num(o))
        cand = {}  # ({list: [(item's id, the place it keeps or None)]})
        for it, o, n in out:
            if free(it) and only(it, o, n, no) and fits(o, n):
                cand.setdefault(str(o.get(parent)), []).append((id(it), num(n)))
        outs = {}  # (without a key: the same place, out and in with another number)
        for it, o, n in out:
            if free(it) and it["k"] is None and n is None and gaps.get(str(o.get(parent))):
                outs.setdefault(rest(o, (no,)), []).append((it, o))
        for it, o, n in out:
            pair = outs.get(rest(n, (no,))) if free(it) and it["k"] is None and o is None else None
            hit = next((x for x in pair or () if fits(x[1], n)), None)
            if hit:
                pair.remove(hit)
                cand.setdefault(str(n.get(parent)), []).extend([(id(it), num(n)), (id(hit[0]), None)])
        for lst, cs in cand.items():  # (a place one of these keeps that a row going back takes again: none stay)
            ids = {i for i, _ in cs}
            back = {num(o) for it, o, n in out if o and str(o.get(parent)) == lst and not it.get("fold")
                    and id(it) not in ids and id(it) not in marks}
            if not {b for _, b in cs if b is not None} & back:
                marks |= ids
    if t in CHAIN:  # (the place before one that went names the next one now)
        key, nxt = CHAIN[t]
        ids = {str(o.get(key)) for o in went}
        marks |= {id(it) for it, o, n in out if free(it) and only(it, o, n, nxt) and str(o.get(nxt)) in ids}
    return [dict(it, fold=True) if id(it) in marks else it for it, _, _ in out]


def _db_diff(before, after, kind, tmp, fold=None):
    """What a sync changed in a library, row by row: [{"t": table, "k": its key (None: a row without one, matched
    whole), "b": the fields before (None: a row the sync added), "a": what the sync wrote (None: a row it took
    out), "fold": True on a merge's or a forget's own (fold: its ids, _folds)}]."""
    os.makedirs(tmp, exist_ok=True)
    a, b = os.path.join(tmp, "after.db"), os.path.join(tmp, "before.db")
    _copy_db(after, a)
    _copy_db(before, b)
    con, key = _open(a, kind)
    try:
        con.execute("ATTACH DATABASE ? AS b" + (" KEY ?" if key is not None else ""),
                    (b, key) if key is not None else (b,))
        ta, tb = _tables(con), _tables(con, "b")
        items = []
        for t, (cols, pk) in ta.items():
            if t not in tb:
                continue
            common = [c for c in cols if c in tb[t][0]]
            sel = ", ".join(map(_q, common))
            new = con.execute(f"SELECT {sel} FROM main.{_q(t)} EXCEPT SELECT {sel} FROM b.{_q(t)}").fetchall()
            old = con.execute(f"SELECT {sel} FROM b.{_q(t)} EXCEPT SELECT {sel} FROM main.{_q(t)}").fetchall()
            ix = [common.index(c) for c in pk] if pk and all(c in common for c in pk) else None
            rows = []  # ([item, its whole row before, after]) of this table
            whole = lambda r: dict(zip(common, r)) if r else None
            if not ix:
                rows += [({"t": t, "k": None, "b": None, "a": {c: _mark(v) for c, v in zip(common, r)}}, None, whole(r))
                         for r in new]
                rows += [({"t": t, "k": None, "b": {c: _enc(v) for c, v in zip(common, r)}, "a": None}, whole(r), None)
                         for r in old]
            nw = {tuple(r[i] for i in ix): r for r in new} if ix else {}
            ol = {tuple(r[i] for i in ix): r for r in old} if ix else {}
            for k in list(nw) + [k for k in ol if k not in nw]:
                n, o = nw.get(k), ol.get(k)
                key_ = [_enc(x) for x in k]
                if n and o:
                    ch = [i for i, c in enumerate(common) if _enc(n[i]) != _enc(o[i])]
                    if ch:
                        rows.append(({"t": t, "k": key_, "b": {common[i]: _enc(o[i]) for i in ch},
                                      "a": {common[i]: _mark(n[i]) for i in ch}}, whole(o), whole(n)))
                elif n:
                    rows.append(({"t": t, "k": key_, "b": None, "a": {c: _mark(v) for c, v in zip(common, n)}}, None,
                                 whole(n)))
                else:
                    rows.append(({"t": t, "k": key_, "b": {c: _enc(v) for c, v in zip(common, o)}, "a": None}, whole(o),
                                 None))
            items += _fold_marks(t, rows, fold) if fold else [it for it, _, _ in rows]
        return items
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _mine(t, c):
    """A field that's yours to count (not the library's bookkeeping)."""
    return t not in BOOK_TABLES and c not in BOOK


def _db_revert(db, kind, items):
    """items taken back where the library still holds what the sync wrote, in one go (its checks and its own
    upkeep held off: the log has their changes too). Returns (the changes made, as a log for Redo; how many
    changes of yours since were left)."""
    con, _ = _open(db, kind)
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("BEGIN IMMEDIATE")
        try:
            got = _db_apply(con, items)
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        return got
    finally:
        con.close()


# A row's own name in its library, beside its id: a row the sync took out comes back only while no row of yours
# holds that name now (pad C of a song: the cue you set there since wins; a song is in a playlist once)
NATURAL = {"djmdCue": ("ContentID", "Kind"), "contentCue": ("ContentID",), "djmdContent": ("FolderPath",),
           "djmdSongPlaylist": ("PlaylistID", "ContentID"), "djmdSongMyTag": ("MyTagID", "ContentID"),
           "djmdPlaylist": ("ParentID", "Name"), "djmdMyTag": ("ParentID", "Name"),
           "cue": ("content_id", "kind"), "content": ("path",), "playlist_content": ("playlist_id", "content_id"),
           "myTag_content": ("myTag_id", "content_id"), "playlist": ("playlist_id_parent", "name"),
           "Track": ("path",), "PlaylistEntity": ("listId", "trackId", "databaseUuid"),
           "Playlist": ("parentListId", "title")}
SPOT = {"djmdCue": "InMsec", "cue": "inUsec"}  # (memory cues, kind 0, are many to a song: each by its place too)
# The links the libraries keep without declaring them: (column, the table it points at, its column there)
_TO_SONG = {"djmd": ("ContentID", "djmdContent", "ID"), "usb": ("content_id", "content", "content_id")}
PARENTS = {**{t: [_TO_SONG["djmd"]] for t in ("djmdCue", "contentCue", "contentFile", "contentActiveCensor",
                                               "djmdActiveCensor", "djmdMixerParam", "djmdSongTagList",
                                               "djmdSongRelatedTracks", "djmdSongSampler")},
           "djmdSongPlaylist": [_TO_SONG["djmd"], ("PlaylistID", "djmdPlaylist", "ID")],
           "djmdSongMyTag": [_TO_SONG["djmd"], ("MyTagID", "djmdMyTag", "ID")],
           "djmdSongHistory": [_TO_SONG["djmd"], ("HistoryID", "djmdHistory", "ID")],
           "djmdSongHotCueBanklist": [_TO_SONG["djmd"], ("HotCueBanklistID", "djmdHotCueBanklist", "ID")],
           "cue": [_TO_SONG["usb"]],
           "playlist_content": [_TO_SONG["usb"], ("playlist_id", "playlist", "playlist_id")],
           "myTag_content": [_TO_SONG["usb"], ("myTag_id", "myTag", "myTag_id")],
           "history_content": [_TO_SONG["usb"], ("history_id", "history", "history_id")],
           "hotCueBankList_cue": [("cue_id", "cue", "cue_id")],
           "PlaylistEntity": [("trackId", "Track", "id"), ("listId", "Playlist", "id")]}


OWNERS = {to for ls in PARENTS.values() for _, to, _ in ls}  # (songs, lists, cues: what can go since a sync)
NONE = (None, "", "0", 0, "root", -1)  # (the libraries' own "no parent", "no colour")


def _dangle(con, t, rid, parent, fkid, fks):
    """(parent table, the values) a row points at through one of its foreign keys."""
    if (t, fkid) not in fks:
        fks[(t, fkid)] = [r[3] for r in sorted((r for r in con.execute(f"PRAGMA foreign_key_list({_q(t)})")
                                                if r[0] == fkid), key=lambda r: r[1])]
    cols = fks[(t, fkid)]
    row = con.execute(f"SELECT {', '.join(map(_q, cols))} FROM {_q(t)} WHERE rowid = ?", (rid,)).fetchone() \
        if rid is not None and cols else None
    return parent, tuple(row or ())


def _fk_check(con, tabs):
    """PRAGMA foreign_key_check, a table at a time: a table whose key its library declared wrong (rekordbox's
    hot cue bank lists) is left out, not the whole check."""
    out = []
    for t in tabs:
        try:
            out += con.execute(f"PRAGMA foreign_key_check({_q(t)})").fetchall()
        except Exception:
            pass
    return out


def _dangling(con, tabs):
    """What rows of the library point at now that isn't there ({(parent table, values)}): the library's own way
    (no row for colour 0), never a sign that a song went since."""
    fks = {}
    return {_dangle(con, t, rid, p, k, fks) for t, rid, p, k in _fk_check(con, tabs)}


def _links(con, tabs):
    """{table: [(the table it points at, its columns, the columns they point at)]}: the library's foreign keys,
    and the links it keeps without declaring them (PARENTS)."""
    out = {}
    for t in tabs:
        fks = {}
        for r in con.execute(f"PRAGMA foreign_key_list({_q(t)})").fetchall():  # (id, seq, table, from, to, ...)
            fks.setdefault(r[0], []).append(r)
        for rs in fks.values():
            rs.sort(key=lambda r: r[1])
            to = rs[0][2]
            pk = (tabs.get(to) or ((), ()))[1]
            out.setdefault(t, []).append((to, [r[3] for r in rs], [r[4] or (pk[i] if i < len(pk) else "rowid")
                                                                   for i, r in enumerate(rs)]))
        for col, to, its in PARENTS.get(t, ()):
            if to in tabs and to != t and col in tabs[t][0] and its in tabs[to][0] and \
                    not any(o == to and cs == [col] for o, cs, _ in out.get(t, ())):
                out.setdefault(t, []).append((to, [col], [its]))
    return out


def _live(cols):
    """A row rekordbox keeps but has marked deleted isn't there."""
    return " AND COALESCE(rb_local_deleted, 0) = 0" if "rb_local_deleted" in cols else ""


def _lacks(con, tabs, t, row, links, dangling=()):
    """The links of this row whose row isn't there now (a cue of a song you deleted since): [its columns]."""
    out = []
    for to, cols, tos in (links or {}).get(t, ()):
        if to == t or to not in tabs or to not in OWNERS or any(c not in row for c in cols):
            continue
        vals = [_dec(row[c]) for c in cols]
        if any(v in NONE for v in vals) or (to, tuple(vals)) in dangling:
            continue
        conds = " AND ".join(f"{_q(c)} IS ?" for c in tos) + _live(tabs[to][0])
        if not con.execute(f"SELECT 1 FROM {_q(to)} WHERE {conds} LIMIT 1", vals).fetchone():
            out += cols
    return out


def _named(con, t, cols, row, skip=(), mine=()):
    """Another row holds this row's own name now (NATURAL): True. skip: this row's own rowid; mine: the rowids
    this Undo put back (two the sync took out that share a name both come back)."""
    nat = list(NATURAL.get(t) or ())
    if not nat or any(c not in cols or c not in row for c in nat):
        return False
    if t in SPOT and SPOT[t] in cols and SPOT[t] in row and _dec(row[nat[-1]]) == 0:
        nat.append(SPOT[t])
    vals = [_dec(row[c]) for c in nat]
    if any(v is None for v in vals):
        return False
    sql = f"FROM {_q(t)} WHERE " + " AND ".join(f"{_q(c)} IS ?" for c in nat) + _live(cols)
    try:
        got = [r[0] for r in con.execute(f"SELECT rowid {sql}", vals).fetchall()]
    except Exception:  # (a table without rowid)
        return bool(con.execute(f"SELECT 1 {sql} LIMIT 1", vals).fetchone())
    return any(r not in skip and r not in mine for r in got)


def _depth(links):
    """{table: how many tables deep others point at it}: rows that point at others go out first, come back last."""
    up = {}
    for t, ls in links.items():
        for to, _, _ in ls:
            if to != t:
                up.setdefault(to, set()).add(t)
    memo = {}

    def d(t, seen=()):
        if t not in memo:
            memo[t] = 0 if t in seen else 1 + max((d(u, seen + (t,)) for u in up.get(t, ())), default=-1)
        return memo[t]
    return d


def _pointed_at(con, t, cur, links):
    """A row something else in the library points at (a deck's playlist holding a song the sync added): it stays."""
    for other, ls in links.items():
        for to, cols, tos in ls:
            if to != t or any(c not in cur for c in tos):
                continue
            conds = " AND ".join(f"{_q(c)} IS ?" for c in cols)
            if con.execute(f"SELECT 1 FROM {_q(other)} WHERE {conds} LIMIT 1", [cur[c] for c in tos]).fetchone():
                return True
    return False


def _db_apply(con, items):
    """_db_revert's work, inside a write already begun: each item back where the library still holds what was
    written. Rows the sync added go out children first, and only while nothing else points at them; rows it took
    out come back parents first. Returns (the changes made, how many of yours were left)."""
    tabs = _tables(con)
    links = _links(con, tabs)
    deep = _depth(links)
    done, kept = [], 0
    ctx = {"tabs": tabs, "put": {}, "dangle": _dangling(con, tabs)}  # (put: {(table, rowid): the change} for each row
    # this Undo put back; dangle: what the library points at that isn't there, before any of it)
    trig = con.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL").fetchall()
    for name, _ in trig:
        con.execute(f"DROP TRIGGER {_q(name)}")
    def out(waits):  # rows the sync added go, children first; one something points at waits for a later pass
        nonlocal kept
        while waits:
            later = []
            for it in waits:
                d, k = _db_one(con, it["t"], tabs[it["t"]], it, links, ctx)
                if d is HELD:
                    later.append(it)
                    continue
                kept += k
                if d:
                    done.append(d)
            if len(later) == len(waits):
                return later
            waits = later
        return []

    def one(it):
        nonlocal kept
        if it["t"] in tabs:
            d, k = _db_one(con, it["t"], tabs[it["t"]], it, links, ctx)
            kept += k
            if d:
                done.append(d)
    copies = {it["cues"] for it in items if it.get("cues") is not None}
    items = [it for it in items if not it.get("fold") and it.get("cues") is None]  # (a merge's own: its Undo is
    # Duplicates'; the kept song's copy of its cues: written again below)
    waits = out(sorted((it for it in items if it["b"] is None and it["t"] in tabs), key=lambda it: deep(it["t"])))
    for it in [it for it in items if it["b"] and it["a"]]:
        one(it)  # (fields back: a row the sync changed to point at one it added (Engine's next playlist) lets go)
    kept += len(out(waits))  # (what still points at these now is yours: they stay)
    for it in sorted((it for it in items if it["a"] is None), key=lambda it: -deep(it["t"])):
        one(it)  # rows the sync took out come back, parents first
    loose = set()  # a row put back that points at one gone since (a cue of a song you deleted): out again
    while ctx["put"]:
        fks = {}
        bad = [(t, rid) for t, rid, p, k in _fk_check(con, {t for t, _ in ctx["put"]})
               if (t, rid) in ctx["put"] and p in OWNERS and (d := _dangle(con, t, rid, p, k, fks)) not in ctx["dangle"]
               and not any(v in NONE for v in d[1])]
        if not bad:
            break
        for t, rid in bad:  # (and again: a row that pointed at one of these is loose now too)
            loose.add(id(ctx["put"].pop((t, rid))))
            con.execute(f"DELETE FROM {_q(t)} WHERE rowid = ?", (rid,))
    if loose:
        done[:] = [d for d in done if id(d) not in loose]
        kept += len(loose)
    done += _cue_copies(con, tabs, copies)
    for _, sql in trig:
        con.execute(sql)
    return done, kept


def _cue_copies(con, tabs, songs):
    """rekordbox's copy of each kept song's cues as one list (contentCue) written again from its cues as this Undo
    leaves them (djmdCue): the cues a merge moved to it stay, the sync's own cue changes on it go. Each one written
    is marked changed the way cues.mac_write marks it (its change number and time, the song's cue counter), so
    rekordbox reads it again. Returns the changes made."""
    t, src, col = CUE_COPY
    if not songs or t not in tabs or src not in tabs or col not in tabs[t][0]:
        return []
    import cues
    have, (cols, pk) = tabs[src][0], tabs[t]
    if not pk or not all(c in cols for c in ("Cues", "rb_cue_count")):
        return []
    live = " AND rb_local_deleted = 0" if "rb_local_deleted" in have else ""
    order = ", ".join(_q(c) for c in ("created_at", "ID") if c in have) or "rowid"
    reg = {"registry_id", "int_1"} <= set(tabs.get("agentRegistry", ((), ()))[0])
    usn = [_n((con.execute("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'").fetchone()
               or [0])[0]) or 0 if reg else 0]
    now, done = cues.stamp(), []

    def write(table, kcols, key, want):  # (want, with the row's own change number and time)
        book = [c for c in ("rb_local_usn", "updated_at") if c in tabs[table][0]]
        if "rb_local_usn" in book:
            usn[0] += 1
        want = dict(want, **{c: usn[0] if c == "rb_local_usn" else now for c in book})
        where = " AND ".join(_q(c) + " IS ?" for c in kcols)
        was = con.execute(f"SELECT {', '.join(map(_q, want))} FROM {_q(table)} WHERE {where}", key).fetchone()
        con.execute(f"UPDATE {_q(table)} SET {', '.join(_q(c) + ' = ?' for c in want)} WHERE {where}",
                    list(want.values()) + key)
        done.append({"t": table, "k": [_enc(v) for v in key], "b": {c: _enc(v) for c, v in zip(want, was)},
                     "a": {c: _mark(v) for c, v in want.items()}})
    counter = {"ID", "CueUpdated"} <= set(tabs.get("djmdContent", ((), ()))[0])
    for song in sorted(songs):
        cur = con.execute(f"SELECT * FROM {_q(src)} WHERE {_q(col)} = ?{live} ORDER BY {order}", (song,))
        names = [d[0] for d in cur.description]
        js, n = cues.cue_list([dict(zip(names, r)) for r in cur.fetchall()])
        row = con.execute(f"SELECT {', '.join(map(_q, pk))}, Cues, rb_cue_count FROM {_q(t)} WHERE {_q(col)} = ?",
                          (song,)).fetchone()
        if row is None or (row[-2] == js and row[-1] == n):
            continue
        write(t, pk, list(row[:len(pk)]), {"Cues": js, "rb_cue_count": n})
        was = con.execute("SELECT CueUpdated FROM djmdContent WHERE ID = ?", (song,)).fetchone() if counter else None
        if was is not None:  # (the song's cue counter: one up, kept as text the way rekordbox keeps it)
            write("djmdContent", ["ID"], [song], {"CueUpdated": str((_n(was[0]) or 0) + 1)})
    if reg and done:
        at = ", updated_at = ?" if "updated_at" in tabs["agentRegistry"][0] else ""
        con.execute(f"UPDATE agentRegistry SET int_1 = ?{at} WHERE registry_id = 'localUpdateCount'",
                    [usn[0]] + ([now] if at else []))
    return done


NOTHING = "nothing to take back"


def _engine_why(dir, usb):
    """Why the Engine DJ library on this USB can't be changed now ("" when it can): engine._edit's own reasons."""
    import engine
    why = engine._may(usb, os.path.join(dir, "dj-backups"))
    if why:
        return why
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{engine.db_path(usb)}?mode=ro", uri=True, timeout=20)
        try:
            info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
        finally:
            con.close()
    except sqlite3.Error as e:
        return str(e)
    return "" if info and info[0] == 3 else f"this Engine library is version {info[0] if info else '?'}; The Crate knows version 3"


def _tids(con, done):
    """The Engine tracks these changes touched (their own rows, or the rows of theirs), as they are now."""
    out = set()
    for d in done:
        row = d.get("a") or d.get("b") or {}
        if d["t"] == "Track" and d.get("k"):
            out.add(d["k"][0])
        elif isinstance(row.get("trackId"), int):
            out.add(row["trackId"])
        elif d["t"] == "PerformanceData" and d.get("k"):
            out.add(d["k"][0])
    return sorted(t for t in out if isinstance(t, int))


def _engine_edit(dir, usb, change):
    """An Undo's (or Redo's) write to the USB's Engine library, made the one way every Engine write of The Crate's
    is (engine._edit: its lock, its checks, its copy first, and engineseen marking the result as The Crate's own,
    never a deck's edit). change(con, db): the work, inside that write; returns the tracks it touched, or None
    for nothing to keep. Raises with engine's reason when it couldn't."""
    import engine, engineseen
    out = {}

    def edit(con, uuid, db, saved, app):
        con.execute("PRAGMA defer_foreign_keys=ON")
        tids = change(con, db)
        if tids is None:
            return NOTHING
        engine._checked(con, db, saved)
        engineseen.ours(app, usb, tids)
    engine._edit(usb, os.path.join(dir, "dj-backups"), "Undoing a sync", out, edit)
    if out.get("why") and out["why"] != NOTHING:
        raise RuntimeError(f"the Engine DJ library: {out['why']}")


def _engine_revert(dir, usb, items):
    got = [[], 0]

    def change(con, db):
        got[:] = _db_apply(con, items)
        return _tids(con, got[0]) if got[0] else None
    _engine_edit(dir, usb, change)
    return got[0], got[1]


def _engine_whole(dir, usb, copy):
    """The whole Engine library back from a copy (only where nothing changed since: its caller checks), the sqlite
    way, inside engine._edit like every other Engine write."""
    import engine

    def change(con, db):
        con.execute("ROLLBACK")
        src = engine._whole(copy, ro=True)
        try:
            src.backup(con)
        finally:
            src.close()
        con.execute("BEGIN IMMEDIATE")
        return [r[0] for r in con.execute("SELECT id FROM Track").fetchall()]
    _engine_edit(dir, usb, change)


def _match(con, t, cols, want, key=None, pk=()):
    """The row now with this key (or, for a row without one, matching want's fields): (rowid, {col: value})."""
    if key is not None:
        conds, args = [f"{_q(c)} IS ?" for c in pk], [_dec(v) for v in key]
    else:
        use = [c for c in want if c in cols and _mine(t, c) and not (isinstance(want[c], dict) and "$h" in want[c])]
        conds, args = [f"{_q(c)} IS ?" for c in use], [_dec(want[c]) for c in use]
    sql = f"SELECT rowid, {', '.join(map(_q, cols))} FROM {_q(t)}" + (" WHERE " + " AND ".join(conds) if conds else "")
    try:
        rows = con.execute(sql, args).fetchall()
    except Exception:  # (a table without rowid)
        sql = sql.replace("rowid, ", "NULL, ", 1)
        rows = con.execute(sql, args).fetchall()
    for r in rows:
        cur = dict(zip(cols, r[1:]))
        if key is not None or all(_is(cur[c], v) for c, v in want.items() if c in cur and _mine(t, c)):
            return r[0], cur
    return None, None


HELD = {"held": True}  # (_db_one: a row the sync added that something still points at)


def _db_one(con, t, tab, it, links=None, ctx=None):
    cols, pk = tab
    ctx = ctx if ctx is not None else {"tabs": {t: tab}, "put": {}}
    ours = ctx.setdefault("by", {}).get(t, set())  # (the rows of this table this Undo put back)
    key = it["k"]
    where = (" AND ".join(f"{_q(c)} IS ?" for c in pk), [_dec(v) for v in key]) if key is not None else None
    if it["b"] is None:  # a row the sync added: out, unless it's changed since
        rid, cur = _match(con, t, cols, it["a"], key, pk)
        if cur is None:
            return None, 0
        if not all(_is(cur[c], v) for c, v in it["a"].items() if c in cur and _mine(t, c)):
            return None, int(t not in BOOK_TABLES)
        if links and _pointed_at(con, t, cur, links):  # (something points at it now: it waits, _db_apply)
            return HELD, 0
        if where:
            con.execute(f"DELETE FROM {_q(t)} WHERE {where[0]}", where[1])
        else:
            con.execute(f"DELETE FROM {_q(t)} WHERE rowid = ?", (rid,))
        return {"t": t, "k": key, "b": {c: _enc(v) for c, v in cur.items()}, "a": None}, 0
    if it["a"] is None:  # a row the sync took out: back, unless one's there in its place
        want = {c: v for c, v in it["b"].items() if c in cols}
        rid, cur = _match(con, t, cols, want, key, pk)
        if cur is not None:
            return None, int(key is not None and t not in BOOK_TABLES)
        if _named(con, t, cols, want, mine=ours) or _lacks(con, ctx["tabs"], t, want, links, ctx.get("dangle", ())):
            return None, int(t not in BOOK_TABLES)  # (yours since holds its place, or its song is gone since)
        try:
            ins = con.execute(f"INSERT INTO {_q(t)} ({', '.join(map(_q, want))}) VALUES ({', '.join('?' * len(want))})",
                              [_dec(v) for v in want.values()])
        except Exception as e:
            if "constraint" not in str(e).lower() and "unique" not in str(e).lower():
                raise
            return None, int(t not in BOOK_TABLES)
        d = {"t": t, "k": key, "b": None, "a": {c: _mark(_dec(v)) for c, v in want.items()}}
        if ins.lastrowid:
            ctx["put"][(t, ins.lastrowid)] = d
            ctx.setdefault("by", {}).setdefault(t, set()).add(ins.lastrowid)
        return d, 0
    rid, cur = _match(con, t, cols, {}, key, pk)  # fields the sync changed: each back where it still holds the write
    if cur is None:
        return None, sum(1 for c in it["a"] if _mine(t, c))
    back = [c for c, v in it["a"].items() if c in cur and _is(cur[c], v)]
    was = dict(cur, **{c: _dec(it["b"][c]) for c in back})
    gone = set(_lacks(con, ctx["tabs"], t, {c: _enc(v) for c, v in was.items()}, links, ctx.get("dangle", ()))) & set(back)
    if set(back) & set(NATURAL.get(t) or ()) and _named(con, t, cols, {c: _enc(v) for c, v in was.items()},
                                                        skip={rid}, mine=ours):
        gone |= set(back) & set(NATURAL[t])  # (its old name is yours now: it keeps the one it has)
    back = [c for c in back if c not in gone]
    mine = [c for c in it["a"] if _mine(t, c)]
    kept = sum(1 for c in mine if c not in back)
    if mine and not any(c in back for c in mine):
        back = []  # (nothing of the sync's left in this row: its bookkeeping stays as it is too)
    if not back:
        return None, kept
    con.execute(f"UPDATE {_q(t)} SET {', '.join(_q(c) + ' = ?' for c in back)} WHERE {where[0]}",
                [_dec(it["b"][c]) for c in back] + where[1])
    return {"t": t, "k": key, "b": {c: _enc(cur[c]) for c in back}, "a": {c: _mark(_dec(it["b"][c])) for c in back}}, kept


# masterPlaylists6.xml (rekordbox's playlist tree beside its library): one playlist a line, by its Id

def _nodes(path):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return None
    out = {}
    for line in lines:
        m = re.search(r'<NODE\b[^>]*\bId="([^"]*)"', line)
        if m:
            out[m.group(1)] = line
    return out


def _xml_diff(before, after):
    b, a = _nodes(before), _nodes(after)
    if b is None or a is None:
        return []
    order = list(b)
    out = []
    for i, k in enumerate(order):
        if a.get(k) != b[k]:
            out.append({"id": k, "b": b[k], "a": a.get(k), "prev": order[i - 1] if i else None})
    out += [{"id": k, "b": None, "a": v, "prev": None} for k, v in a.items() if k not in b]
    return out


def _xml_revert(path, items):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return [], 0
    ids = lambda: {m.group(1): n for n, line in enumerate(lines)
                   for m in [re.search(r'<NODE\b[^>]*\bId="([^"]*)"', line)] if m}
    done, kept = [], 0
    for it in items:
        at = ids()
        n = at.get(it["id"])
        cur = lines[n] if n is not None else None
        if cur != it["a"]:
            kept += 1  # (a playlist you changed since: as you have it)
            continue
        if it["b"] is None:
            lines.pop(n)
        elif n is not None:
            lines[n] = it["b"]
        else:
            p = at.get(it["prev"])
            if p is None:
                p = next((i for i, line in enumerate(lines) if "</PLAYLISTS>" in line), len(lines)) - 1
            lines.insert(p + 1, it["b"])
        done.append({"id": it["id"], "b": cur, "a": it["b"], "prev": it.get("prev")})
    if done:
        with open(path + ".crate-tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        os.replace(path + ".crate-tmp", path)
    return done, kept


# The Crate's records (json): what the sync changed, a few levels in

def _walk(v, path, depth, out):
    if isinstance(v, dict) and depth:
        for k, x in v.items():
            _walk(x, path + [k], depth - 1, out)
    else:
        out[json.dumps(path)] = v


def _json_diff(before, after, depth=4):
    b, a = {}, {}
    _walk(before, [], depth, b)
    _walk(after, [], depth, a)
    return [{"p": json.loads(k), "b": [b[k]] if k in b else [], "a": [a[k]] if k in a else []}
            for k in set(a) | set(b) if (k in a) != (k in b) or a.get(k) != b.get(k)]


def _json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _json_revert(path, items):
    now = _json(path)
    if now is None:
        now = {}
    done = []
    for it in sorted(items, key=lambda it: len(it["p"])):
        p = it["p"]
        if not p:
            if [now] == it["a"]:
                done.append({"p": p, "b": [now], "a": it["b"]})
                now = it["b"][0] if it["b"] else type(now)()
            continue
        box = now
        for k in p[:-1]:
            box = box.get(k) if isinstance(box, dict) else None
        cur = [box[p[-1]]] if isinstance(box, dict) and p[-1] in box else []
        if cur != it["a"]:
            continue
        if it["b"]:
            box = now
            for k in p[:-1]:
                if box.get(k) is None:
                    box[k] = {}
                box = box[k]
                if not isinstance(box, dict):
                    break
            else:
                box[p[-1]] = it["b"][0]
            if not isinstance(box, dict):
                continue
        elif isinstance(box, dict):
            box.pop(p[-1], None)
        done.append({"p": p, "b": cur, "a": it["b"]})
    if done:
        _save(path, now)
    return done, 0


# Serato's tags in the song files (cues and beat grid): each pad, and the grid, by itself

def _tags_revert(base, items, out, done=None):
    """done: filled as each song's tag is written (an Undo that stops partway keeps what it did, for Redo)."""
    import seratoswap
    import serato
    done, kept = (done if done is not None else []), 0
    for it in items:
        path = it["path"] if os.path.isabs(it["path"]) else os.path.join(base, it["path"])
        if not os.path.isfile(path):
            continue
        cur = seratoswap.seen(path)
        if cur is None:
            continue
        b, a = it["b"] or {"cues": {}, "grid": None}, it["a"] or {"cues": {}, "grid": None}
        pads, was = {}, {}
        for pad in sorted(set(b.get("cues") or {}) | set(a.get("cues") or {})):
            bv, av = (b.get("cues") or {}).get(pad), (a.get("cues") or {}).get(pad)
            if bv == av:
                continue
            if (cur.get("cues") or {}).get(pad) == av:
                pads[int(pad)], was[pad] = bv, av
            elif (cur.get("cues") or {}).get(pad) != bv:  # (one already back, an Undo that stopped partway: not yours)
                kept += 1
        grid = None
        if b.get("grid") != a.get("grid") and b.get("grid"):
            if cur.get("grid") == a.get("grid"):
                grid = b["grid"]
            elif cur.get("grid") != b["grid"]:
                kept += 1

        def change(tmp):
            if pads:
                serato.add_cues(tmp, {p: v for p, v in pads.items()}, same_size=True, replace=True)
            if grid:
                serato.set_grid(tmp, grid[0], grid[1], same_size=True)
        if pads or grid:
            seratoswap.write(path, change)
            done.append({"path": it["path"], "b": {"cues": {str(p): (cur.get("cues") or {}).get(str(p)) for p in pads},
                                                   "grid": cur.get("grid") if grid else None},
                         "a": {"cues": {str(p): v for p, v in pads.items()}, "grid": grid}})
    return done, kept


# One sync's restore point

def end(dir, mark, volumes):
    """After a sync: what it changed becomes its restore point, one row of Sync history. A sync that changed
    nothing adds none."""
    os.environ.pop(LOG, None)
    if not mark:
        return None
    if not _here():
        return _via("end", dir=dir, mark=dict(mark, had=sorted(mark["had"])), volumes=volumes)
    return _end(dir, mark, volumes)


def _order(f):
    m = re.search(r"(\d{8}-\d{6})(?:-(\d+))?(?:\.[a-z]+)?$", f)
    return (m.group(1), int(m.group(2) or 1)) if m else ("", 0)


def _stick_of(path, sticks):
    """(the USB's id and name, path inside it), or ("", "", path) on the Mac."""
    for n, p, i in sticks:
        if path == p or path.startswith(p.rstrip("/") + "/"):
            return i, n, os.path.relpath(path, p)
    return "", "", path


def _end(dir, mark, volumes):
    folder = os.path.join(dir, "dj-backups")
    nxt = mark["dir"]
    try:
        new = sorted(set(os.listdir(folder)) - set(mark["had"]), key=_order)
    except OSError:
        new = []
    sticks = _sticks(volumes)
    by_safe = {_safe(n): (n, p, i) for n, p, i in sticks}
    by_name = {n: (n, p, i) for n, p, i in sticks}
    first, anlz = {}, {}
    for f in new:
        p = os.path.join(folder, f)
        m = (re.fullmatch(r"rekordbox-master-" + STAMP + r"\.db", f), re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.db", f),
             re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.pdb", f), re.fullmatch(r"(.+)-m-" + STAMP + r"\.db", f),
             re.fullmatch(r"[a-z]+(?:-[a-z]+)?-anlz-(.+)-" + STAMP, f))
        if os.path.isfile(p) and m[0]:
            first.setdefault(("mac", ""), (p, None))
        elif os.path.isfile(p) and m[1] and by_safe.get(m[1].group(1)):
            first.setdefault(("usb", by_safe[m[1].group(1)][2]), (p, by_safe[m[1].group(1)]))
        elif os.path.isfile(p) and m[2] and by_safe.get(m[2].group(1)):
            first.setdefault(("pdb", by_safe[m[2].group(1)][2]), (p, by_safe[m[2].group(1)]))
        elif os.path.isfile(p) and m[3] and by_name.get(m[3].group(1)):
            first.setdefault(("engine", by_name[m[3].group(1)][2]), (p, by_name[m[3].group(1)]))
        elif os.path.isdir(p) and m[4] and not f.startswith("mend-"):  # (Put them back's copies: its own Undo)
            src = _load(os.path.join(p, ".from"), {}).get("base")
            if src:
                uid, name, base = _stick_of(src, sticks)
            elif by_safe.get(m[4].group(1)):  # (a copy from before .from: the USB's own folder)
                name, _, uid = by_safe[m[4].group(1)]
                base = "."
            else:
                continue
            got = anlz.setdefault((uid, base), {"name": name, "files": {}})
            for b, _, fs in os.walk(p):
                for x in fs:
                    if x != ".from":
                        got["files"].setdefault(os.path.relpath(os.path.join(b, x), p), os.path.join(b, x))
    parts = []

    def put(part, items, log=True):
        if items:
            if log:
                part["log"] = f"{len(parts):02d}-{part['kind']}.json.gz"
                _wlog(os.path.join(nxt, part["log"]), items)
            part["n"] = len(items)
            parts.append(part)

    where = {i: p for _, p, i in sticks}
    folds = _folds(nxt, sticks)
    for (kind, uid), (p, stick) in first.items():
        name = stick[0] if stick else ""
        db = _mac_db() if kind == "mac" else os.path.join(stick[1], WHERE[kind])
        fold = folds.get(("usb" if kind == "pdb" else kind, uid))
        if kind == "pdb" or not os.path.isfile(db):
            whole = kind == "pdb"
        else:
            try:
                items = _db_diff(p, db, kind, os.path.join(nxt, ".tmp"), fold)
                put(dict({"kind": kind, "stick": uid, "name": name}, **_left_by(items, fold)), items)
                whole = False
            except Exception:  # (a library this Python can't read: back only as a whole, while it's untouched)
                whole = True
        if whole and os.path.isfile(db):
            files = []
            for e in ("", "-wal") if kind != "engine" else ("",):  # (Engine's copies are one file: engine.backup)
                b, a = (p + e) if os.path.isfile(p + e) else None, _sha(db + e)
                if (b and _sha(b)) != a:
                    ref = None
                    if b:
                        ref = "files/" + os.path.basename(b)
                        _link(b, os.path.join(nxt, ref))
                    files.append({"target": (WHERE.get(kind, "") if kind != "mac" else db) + e, "b": ref, "a": a})
            put(dict({"kind": "file", "lib": kind, "stick": uid, "name": name, "files": files},
                     **({"fold": True} if _merged(fold) else  # (a merge in it: as it is)
                        {"drops": dict(fold["drops"])} if kind != "pdb" and fold and fold["drops"] else {})),
                files, log=False)  # (a song only taken out: back whole only while its file is there, _revert)
        if kind == "mac":
            xml = os.path.join(os.path.dirname(db), "masterPlaylists6.xml")
            put({"kind": "xml", "stick": "", "name": ""}, _xml_diff(p[:-3] + ".playlists.xml", xml))
    for n, ((uid, base), got) in enumerate(sorted(anlz.items())):
        root = os.path.join(where[uid], base) if uid else base
        items, went = [], set().union(*(f["files"] for (_, i), f in folds.items() if i == uid))
        dfiles = (folds.get(("usb", uid)) or {}).get("dfiles") or {}
        for rel, b in sorted(got["files"].items()):
            real = os.path.realpath(os.path.join(root, rel))
            if real in went:  # (a merge's: the song's own, gone with it)
                continue
            a = _sha(os.path.join(root, rel))
            if _sha(b) != a:
                ref = f"files/anlz-{n}/{rel}"
                _link(b, os.path.join(nxt, ref))
                items.append(dict({"rel": rel, "b": ref, "a": a}, **({"drop": dfiles[real]} if real in dfiles else {})))
        put(dict({"kind": "anlz", "stick": uid, "name": got["name"], "base": base},
                 **_left_by(items, folds.get(("usb", uid)))), items)
    tags = {}
    try:
        with open(os.path.join(nxt, "tags.jsonl")) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                t = tags.setdefault(e["path"], {"b": e["b"]})
                t["a"] = e["a"]
    except OSError:
        pass
    per = {}
    for path, t in tags.items():
        if t["b"] != t["a"]:
            uid, name, rel = _stick_of(path, sticks)
            per.setdefault((uid, name), []).append({"path": rel, "b": t["b"], "a": t["a"]})
    for (uid, name), items in sorted(per.items()):
        put({"kind": "tags", "stick": uid, "name": name}, items)
    for n, path, uid in sticks:  # The Crate's Serato crates
        key = uid or n
        before = set(mark["crates"].get(key, ()))
        items = []
        for f in sorted(before | _crates(path)):
            ref = f"serato/{_safe(key)}/{f}" if f in before else None
            a = _sha(os.path.join(path, "_Serato_", "Subcrates", f))
            if (ref and _sha(os.path.join(nxt, ref))) != a:
                items.append({"f": f, "b": ref, "a": a})
        to = (folds.get(("serato", uid)) or {}).get("to")
        put(dict({"kind": "crates", "stick": uid, "name": n}, **({"to": to} if to else {})), items)
    for kind, pre in (("nml", "traktor-"), ("vdjdb", "virtualdj-")):  # Traktor's, VirtualDJ's library (otherdj.py):
        # its first copy this sync is how it was before, record by record against how it is now
        b = next((os.path.join(folder, f) for f in new if f.startswith(pre) and os.path.isdir(os.path.join(folder, f))),
                 None)
        live = _load(os.path.join(b, ".from"), {}).get("path") if b else None
        if not live or not os.path.isfile(live):
            continue
        try:
            import otherdj
            put({"kind": kind, "stick": "", "name": "", "file": live},
                otherdj.diff(kind, os.path.join(b, os.path.basename(live)), live))
            if kind == "vdjdb":
                lists = otherdj.mylists(live)
                put({"kind": "vdjlists", "stick": "", "name": "", "file": lists},
                    otherdj.diff("vdjlists", os.path.join(b, "lists"), lists))
        except Exception:  # (one this can't read: its copy stays in dj-backups, the rest of the sync still goes back)
            pass
    if not parts:
        shutil.rmtree(nxt, ignore_errors=True)
        return None
    for f in RECORDS:  # (with the libraries: the next sync sees nothing of yours in what an Undo put back)
        b = _json(os.path.join(nxt, "crate", f))
        a = _json(os.path.join(dir, f))
        items = _json_diff(b if b is not None else {}, a if a is not None else {}) if a != b else []
        put({"kind": "records", "file": f, "stick": "", "name": ""}, items)
    rows = [r for r in history(dir) if not r.get("undone")]  # (a sync after an Undo: that Undo stays)
    for r in rows:
        if r.get("rest"):  # (one that stopped partway still finishes; its Redo is gone, as any Undo's)
            r["noRedo"] = True
    sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(mark["t"]))
    while any(r["id"] == sid for r in history(dir)) or os.path.exists(os.path.join(_root(dir), sid)):
        sid += "x"
    at = os.path.join(_root(dir), sid)
    os.replace(nxt, at)
    libs = [LIBS.get(x["kind"]) or ("USB" if x.get("stick") else "rekordbox") for x in parts if x["kind"] != "records"]
    rows.append({"id": sid, "at": mark["t"], "sticks": sorted({x["name"] for x in parts if x.get("name")}),
                 "libs": list(dict.fromkeys(libs)), "parts": parts, "size": _size(at)})
    _prune(dir, rows, history(dir))
    resume(dir)  # (a sync went after an Undo: Redo is gone with it)
    return sid


def _merged(fold):
    """A real merge in this library this sync (not only songs it took out)."""
    return bool(fold and (fold["gone"] or fold["new"] or fold["live"]))


def _left_by(items, fold):
    """What a part's Undo needs to say what it leaves: {"drops": {a song only taken out: its file}, "merged": how
    many songs a merge took}, of the ones in its items."""
    out = {}
    drops = {it["drop"] for it in items if it.get("drop") is not None}
    if drops:
        out["drops"] = {d: fold["drops"][d] for d in sorted(drops) if d in fold["drops"]}
    if any(it.get("fold") for it in items):
        out["merged"] = max(len(fold["gone"]), len(fold["new"]), 1)
    return out


def _size(path):
    seen, total = set(), 0
    for b, _, fs in os.walk(path):
        for f in fs:
            try:
                st = os.lstat(os.path.join(b, f))
            except OSError:
                continue
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


def cap(dir):
    try:
        free = shutil.disk_usage(_root(dir)).free
    except OSError:
        free = CAP
    return min(CAP, int(free * SHARE))


def _prune(dir, rows, was):
    """At most KEEP restore points, together at most cap(): the oldest go first, never the newest (an Undo's
    Redo goes with its sync). Only a restore point that's dropped is ever removed; nothing else in the folder."""
    keep = rows[-KEEP:]
    limit = cap(dir)
    while len(keep) > 1 and sum((r.get("size") or 0) + (r.get("redoSize") or 0) for r in keep) > limit:
        keep = keep[1:]
    _save(os.path.join(dir, HISTORY), keep)
    ids = {r["id"] for r in keep}
    for r in was + rows:
        if r["id"] not in ids and os.path.isdir(os.path.join(_root(dir), r["id"])):
            shutil.rmtree(os.path.join(_root(dir), r["id"]), ignore_errors=True)


# Undo and Redo

def apps_open():
    """The DJ apps running now, by their program's own name (rekordbox's helper, rekordboxAgent, isn't rekordbox)."""
    try:
        ps = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    running = {os.path.basename(line.strip()) for line in ps.splitlines()}
    import otherdj  # (Traktor, VirtualDJ: their libraries are files of their own, never written while they're open)
    return list(dict.fromkeys(["Serato DJ" if a.startswith("Serato") else a for a in APPS if a in running] +
                              otherdj.open_in(running)))


def _base(x, where):
    """Where a part's library is now: the USB's folder ("" on the Mac). KeyError: that USB isn't plugged in."""
    return where[x["stick"]] if x.get("stick") else ""


def _need(dir, rows, where):
    """What stops these parts going back: a USB not plugged in, or a library put back only whole that changed
    since. rows: [(folder its files are in, part)], in the order they go back."""
    for _, x in rows:
        if x.get("stick") and x["stick"] not in where:
            return f"Plug in {x.get('name') or 'that USB'} first"
    for _, x in rows:
        if x["kind"] == "engine" or x.get("lib") == "engine":
            why = _engine_why(dir, where[x["stick"]]) if x.get("stick") else ""
            if why:
                return f"The Engine DJ library on {x.get('name') or 'the USB'} can't be changed now: {why}"
    now = {}
    for at, x in rows:
        if x["kind"] != "file":
            continue
        base = _base(x, where)
        for e in x["files"]:
            target = os.path.join(base, e["target"]) if base else e["target"]
            cur = now[target] if target in now else _sha(target)
            was = _sha(os.path.join(at, e["b"])) if e["b"] else None
            if cur != e["a"] and cur != was:  # (one already back, an Undo that stopped partway, goes on)
                what = {"pdb": f"The library for older decks on {x.get('name') or 'the USB'}",
                        "mac": "rekordbox's library", "usb": f"The rekordbox library on {x.get('name') or 'the USB'}",
                        "engine": f"The Engine DJ library on {x.get('name') or 'the USB'}"}.get(x.get("lib"), "A library")
                return f"{what} changed after this sync, so it can't be undone"
            now[target] = was
    return ""


def _keep_copy(dir, kind, db, name):
    """Before an Undo writes a library: its writer's own backup of it (dj-backups, the last 20 kept)."""
    folder = os.path.join(dir, "dj-backups")
    if kind == "mac":
        import rekordbox
        rekordbox.backup(db, folder)
    elif kind == "usb":
        import rekordbox_usb
        rekordbox_usb.backup(db, folder, name)


class Partway(Exception):
    """A part that stopped after some of its files: part, what it did (for Redo); kept, changes of yours left."""

    def __init__(self, cause, part, kept):
        super().__init__(str(cause))
        self.part, self.kept = part, kept


def _revert(dir, at, x, where, out, seq, note=None):
    """One part back where it still holds what was written. at: the folder its files are in; out: where what's
    there now is kept for Redo (None: not kept). Returns (the part for Redo or None, changes of yours left); a
    library's part for Redo holds its log in "_items", written by the caller once the part is marked done. Raises
    Partway when it stops after some of its files (a library's own part goes in one write, or not at all). note:
    what it leaves as the sync made it, for the done line (_note), and the USBs whose older library is then written
    again from the newer one ("stale")."""
    note = note if note is not None else {}
    place = x.get("name") or ""
    if x.get("fold"):  # (a whole library a merge was in: as it is; Duplicates' own Undo is the way back)
        note.setdefault("whole", {})[x.get("lib") or x["kind"]] = sorted(
            set(note.get("whole", {}).get(x.get("lib") or x["kind"], ())) | {place})
        if x.get("stick") and x.get("lib") in ("usb", "pdb"):
            note.setdefault("stale", set()).add(x["stick"])
        return None, 0
    base = _base(x, where)
    if x["kind"] == "file" and x.get("drops"):  # (a library kept whole with a song the sync only took out: back
        lib = x.get("lib") or "file"            # whole only while each such song's file is there again)
        gone = [d for d, p in x["drops"].items() if not os.path.isfile(os.path.join(base, p) if base else p)]
        if gone:
            _tally(note, "gone", place, len(gone))
            note.setdefault("asis", {})[lib] = sorted(set(note.get("asis", {}).get(lib, ())) | {place})
            if x.get("stick") and lib == "usb":
                note.setdefault("stale", set()).add(x["stick"])
            return None, 0
    redo = {k: v for k, v in x.items() if k not in ("drops", "merged")}
    kind = x["kind"]
    items = _rlog(os.path.join(at, x["log"])) if x.get("log") else None
    if items and x.get("drops") is not None:  # (a song the sync only took out: back while its file is there)
        here = {d for d, p in x["drops"].items() if os.path.isfile(os.path.join(base, p) if base else p)}
        stay = {it["drop"] for it in items if it.get("drop") is not None and it["drop"] not in here}
        items = [it for it in items if it.get("drop") is None or it["drop"] in here]
        if stay:
            _tally(note, "gone", place, len(stay))
            if x.get("stick") and kind in ("usb", "anlz"):
                note.setdefault("stale", set()).add(x["stick"])
    if x.get("merged"):
        _tally(note, "merged", place, x["merged"])
        if x.get("stick") and kind == "usb":
            note.setdefault("stale", set()).add(x["stick"])
    if kind == "crates" and x.get("to"):
        _tally(note, "merged", place, len(x["to"]))

    def part(done):
        if not done or out is None:
            return None
        if kind == "file":
            return dict(redo, files=done)
        if kind in ("mac", "usb", "engine", "xml", "records"):  # (its log: written once it's marked done, undo)
            return dict(redo, log=f"{seq:03d}-{kind}.json.gz", _items=done)
        log = f"{seq:03d}-{kind}.json.gz"
        _wlog(os.path.join(out, log), done)
        return dict(redo, log=log)
    if kind in ("mac", "usb", "engine"):
        db = _mac_db() if kind == "mac" else os.path.join(base, WHERE[kind])
        if not os.path.isfile(db):
            return None, 0
        if kind == "engine":  # (engine._edit: its own copy first, and the result marked as The Crate's own)
            done, kept = _engine_revert(dir, base, items)
        else:
            _keep_copy(dir, kind, db, x.get("name") or "")
            done, kept = _db_revert(db, kind, items)
    elif kind == "xml":
        done, kept = _xml_revert(os.path.join(os.path.dirname(_mac_db()), "masterPlaylists6.xml"), items)
    elif kind == "records":
        done, kept = _json_revert(os.path.join(dir, x["file"]), items)
    elif kind == "tags":
        done = []
        try:
            done, kept = _tags_revert(base, items, out, done)
        except Exception as e:
            raise Partway(e, part(done), 0) from e
    elif kind in ("nml", "vdjdb", "vdjlists"):  # Traktor's, VirtualDJ's (otherdj.py: backed up, never while open)
        import otherdj
        done, kept = otherdj.revert(kind, x["file"], items, os.path.join(dir, "dj-backups"))
    elif kind in ("anlz", "crates", "file"):
        done, kept = [], 0
        root = (os.path.join(base, x["base"]) if base else x["base"]) if kind == "anlz" else \
            os.path.join(base, "_Serato_", "Subcrates") if kind == "crates" else base
        try:
            kept = _files_back(dir, at, x, kind, root, base, items, out, seq, done)
        except Exception as e:
            raise Partway(e, part(done), 0) from e
    else:
        return None, 0
    return part(done), kept


def _files_back(dir, at, x, kind, root, base, items, out, seq, done):
    """_revert's whole files (analysis files, crates, a library kept whole), one by one into done. Returns how many
    changes of yours were left."""
    kept = 0
    for e in (items if kind != "file" else x["files"]):
        name = e.get("rel") or e.get("f") or e.get("target")
        target = os.path.join(root, name) if root else name
        cur = _sha(target)
        if cur != e["a"]:
            was = _sha(os.path.join(at, e["b"])) if e["b"] else None
            kept += int(kind == "anlz" and cur != was)  # (one already back, an Undo that stopped partway: not yours)
            continue
        ref = None
        if out is not None and cur is not None:
            ref = f"files/{seq}/{len(done)}-{os.path.basename(target)}"
            os.makedirs(os.path.dirname(os.path.join(out, ref)), exist_ok=True)
            shutil.copy2(target, os.path.join(out, ref))
        if e["b"] and kind == "file" and x.get("lib") == "engine":  # (the sqlite way, through engine._edit)
            _engine_whole(dir, base, os.path.join(at, e["b"]))
        elif e["b"] and kind == "crates" and base:
            _crate_back(os.path.join(at, e["b"]), target, base, x.get("to") or {})
        elif e["b"]:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(os.path.join(at, e["b"]), target + ".crate-back")
            os.replace(target + ".crate-back", target)
        elif cur is not None:
            os.remove(target)  # (one the sync made: kept for Redo above)
        done.append(dict({k: v for k, v in e.items() if k != "drop"}, b=ref,
                         a=_sha(target if kind == "crates" else os.path.join(at, e["b"])) if e["b"] else None))
    return kept


def _tally(note, what, place, n):
    """note[what][place]: the most songs any one part there leaves (the same song is in several parts)."""
    got = note.setdefault(what, {})
    got[place] = max(got.get(place, 0), int(n or 0))


def _note(note):
    """What an Undo left as the sync made it, in plain words, a phrase each."""
    s = lambda n: "" if n == 1 else "s"
    out = []
    for place, n in sorted((note.get("gone") or {}).items()):
        out.append(f"{n} song{s(n)} {'stays' if n == 1 else 'stay'} "
                   + (f"off {place}" if place else "out of rekordbox") + f" ({'its file is' if n == 1 else 'their files are'} gone)")
    for place, n in sorted((note.get("merged") or {}).items()):
        out.append(f"{n} song{s(n)} merged " + (f"on {place}" if place else "in rekordbox")
                   + f" {'stays' if n == 1 else 'stay'} merged")
    names = {"usb": "The rekordbox library on {}", "pdb": "The library for older decks on {}",
             "engine": "The Engine DJ library on {}", "mac": "rekordbox's library"}
    for lib, places in sorted((note.get("whole") or {}).items()):
        for place in places:
            out.append(names.get(lib, "A library").format(place or "the USB") + " stays as it is because a song was merged")
    for lib, places in sorted((note.get("asis") or {}).items()):
        for place in places:
            out.append(names.get(lib, "A library").format(place or "the USB") + " stays as it is")
    for place in sorted(note.get("older") or ()):
        out.append(f"The library for older decks on {place or 'the USB'} stays as it is")
    return out


def _crate_back(src, target, base, to):
    """A Serato crate as it was before the sync, but a song a merge or a throw back took off stays off: its line
    is the copy that stays (to: {its path: that copy's}, once), or out when its file isn't on the drive any more
    and the crate as synced didn't list it."""
    import serato
    nfc = lambda p: unicodedata.normalize("NFC", p)
    with open(src, "rb") as f:
        data = f.read()
    try:
        whole = bool(data) and b"".join(serato.field(n, b) for n, b in serato.fields(data)) == data
    except Exception:
        whole = False
    if not whole:
        os.makedirs(os.path.dirname(target), exist_ok=True)  # (not a crate as Serato writes one: back as it was)
        with open(target + ".crate-back", "wb") as f:
            f.write(data)
        return os.replace(target + ".crate-back", target)
    try:
        with open(target, "rb") as f:
            now = {nfc(p) for p in serato.tracks(f.read())}
    except OSError:
        now = set()
    listed = {nfc(p) for p in serato.tracks(data)}
    out, seen = b"", set()
    for name, body in serato.fields(data):
        if name == "otrk":
            p = nfc(next((v.decode("utf-16-be", "replace") for k, v in serato.fields(body) if k == "ptrk"), ""))
            if p in to:
                p = to[p]
                if p in listed or p in seen:  # (the copy that stays is in it already)
                    continue
                seen.add(p)
                body = b"".join(serato.field(k, serato.text(p) if k == "ptrk" else v) for k, v in serato.fields(body))
            elif p and p not in now and not os.path.isfile(os.path.join(base, p.lstrip("/"))):
                continue
        out += serato.field(name, body)
    with open(target + ".crate-back", "wb") as f:
        f.write(out)
    os.replace(target + ".crate-back", target)


def _older(x):
    """A USB's older library (export.pdb), kept whole."""
    return x["kind"] == "file" and x.get("lib") == "pdb" and bool(x.get("stick"))


def _pdb_lists(dir, path):
    """The Crate's lists in a USB's newer rekordbox library as its older one takes them (None: not read)."""
    try:
        import rekordbox_usb
        got = rekordbox_usb.crate_lists({"usb": path, "backups": os.path.join(dir, "dj-backups"), "dir": dir})
        return got[0] if got and got[0]["top"] and got[0]["lists"] else None
    except Exception:
        return None


def _pdb_write(dir, path, before):
    """A USB's older library written again from its newer one, as a sync writes it (rekordbox_usb.older, its
    checks and its own backup first). True once the two are in step; False where they can't both be read (older
    then says nothing: it wrote nothing) or rekordbox is open."""
    import rekordbox_usb
    if _pdb_lists(dir, path) is None:
        return False
    return rekordbox_usb.older({"usb": path, "backups": os.path.join(dir, "dj-backups"), "dir": dir},
                               before=before) != rekordbox_usb.OPEN


def _pdb_again(dir, path, before, name, uid, out, seq, note):
    """After an Undo that left part of a USB's newer library as the sync made it (a merge, a song whose file is
    gone): its older library written again from it, so the two list the same. Returns the part for Redo ([] when
    nothing changed); where it can't be, the done line says so."""
    if not path:  # (not plugged in any more)
        note["older"] = sorted(set(note.get("older") or ()) | {name})
        return []
    pdb = os.path.join(path, WHERE["pdb"])
    if not os.path.isfile(pdb):
        return []
    ref = f"files/{seq}/export.pdb"
    was = _sha(pdb)
    try:  # (kept for Redo first: where it can't be, a full disk, it's left as it is and the done line says so)
        os.makedirs(os.path.dirname(os.path.join(out, ref)), exist_ok=True)
        shutil.copy2(pdb, os.path.join(out, ref))
        ok = _pdb_write(dir, path, before)
    except Exception as e:
        print(f"sync undo couldn't write the library for older decks on {name}: {e}", file=sys.stderr)
        ok = False
    if not ok:
        note["older"] = sorted(set(note.get("older") or ()) | {name})
    now = _sha(pdb)
    if now == was:
        try:
            os.remove(os.path.join(out, ref))
        except OSError:  # (never made: the copy for Redo was what failed)
            pass
        return []
    return [{"kind": "file", "lib": "pdb", "stick": uid, "name": name,
             "files": [{"target": WHERE["pdb"], "b": ref, "a": now}]}]


def left(dir, sid):
    """What sync sid's Undo left as the sync made it, a plain phrase each ([]: all of it went back)."""
    r = next((r for r in history(dir) if r["id"] == sid), None)
    return _note(r.get("note") or {}) if r and r.get("undone") else []


PART = {"mac": "rekordbox", "xml": "rekordbox", "usb": "rekordbox", "pdb": "the library for older decks",
        "engine": "Engine DJ", "tags": "Serato", "crates": "Serato", "anlz": "rekordbox's cue files",
        "records": "The Crate", "nml": "Traktor", "vdjdb": "VirtualDJ", "vdjlists": "VirtualDJ"}
REST = "An Undo stopped partway: press Undo the rest first"


def _rest(rows):
    return next((r for r in rows if r.get("rest")), None)


def undo(dir, sid, volumes):
    """Takes back what sync sid changed (and the syncs since: they're undone with it), where it's still as they
    left it. Returns (what stops it in plain words, or "" when done; how many changes of yours since were kept).
    Each part is marked done once it's written: an Undo that stops partway (a write that fails) leaves the rest to
    Undo the rest (this again, for the same sync), which carries on from there."""
    if not _here():
        said, kept = _via("undo", dir=dir, sid=sid, volumes=volumes)
        return said, kept
    import decklock
    open_ = apps_open()
    if open_:
        return f"Close {' and '.join(open_)} first", 0
    rows = history(dir)
    i = next((n for n, r in enumerate(rows) if r["id"] == sid), None)
    if i is None or rows[i].get("undone"):
        return "That sync can't be undone any more", 0
    rest = _rest(rows)
    if rest and rest is not rows[i]:
        return REST, 0
    todo = [r for r in rows[i:] if not r.get("undone")][::-1]  # (the latest first)
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0)
    except decklock.Busy:
        return "A sync is running: try again once it's done", 0
    try:
        sticks = _sticks(volumes)
        where = {i: p for _, p, i in sticks}
        plan = [(os.path.join(_root(dir), r["id"]), x, r, n) for r in todo for n, x in enumerate(r.get("parts") or ())
                if n not in (r.get("partly") or ())]
        plan = [p for p in plan if not _older(p[1])] + [p for p in plan if _older(p[1])]  # (older libraries last)
        stop = _need(dir, [(at, x) for at, x, _, _ in plan], where)
        if stop:
            return stop, 0
        red = rest["rest"] if rest else "redo-" + time.strftime("%Y%m%d-%H%M%S")
        out = os.path.join(_root(dir), sid, red)
        os.makedirs(out, exist_ok=True)
        back = _load(os.path.join(out, "parts.json"), []) if rest else []
        kept, stopped, wrote = 0, None, []
        note = dict(rows[i].get("note") or {}) if rest else {}
        note["stale"] = set(note.get("stale") or ())
        pre = {u: _pdb_lists(dir, where.get(u)) for u in {x["stick"] for _, x, _, _ in plan if _older(x)}}

        def done(r, n=None):  # (written: kept for Redo, and marked, before the next part)
            if not wrote:  # (auto sync waits from the first write on)
                wrote.append(1)
                with _lock(dir):
                    d = load(dir)
                    d["paused"] = time.time()
                    save(dir, d)
            if n is not None:
                r.setdefault("partly", []).append(n)
            if len(r.get("partly") or ()) >= len(r.get("parts") or ()):
                r["undone"] = red
                r.pop("partly", None)
            rows[i]["note"] = dict(note, stale=sorted(note["stale"]))
            _save(os.path.join(out, "parts.json"), back)
            _save(os.path.join(dir, HISTORY), rows)
        for at, x, r, n in plan:
            if _older(x) and (x["stick"] in note["stale"] or x.get("fold")):  # (written again from the newer one)
                note["stale"].add(x["stick"])
                done(r, n)
                continue
            try:
                part, k = _revert(dir, at, x, where, out, len(back), note)
            except Partway as e:
                if e.part:
                    back.append(e.part)
                    done(r)
                stopped = (x, e)
                break
            except Exception as e:
                stopped = (x, e)
                break
            kept += k
            items = part.pop("_items", None) if part else None
            if part:
                back.append(part)
            done(r, n)  # (marked done once it's written: Undo the rest never writes it again)
            if items is not None:
                try:
                    _wlog(os.path.join(out, part["log"]), items)
                except Exception as e:  # (written, but its Redo can't be kept: this Undo has none)
                    print(f"sync undo couldn't keep the Redo of {part['kind']}: {e}", file=sys.stderr)
                    back.remove(part)
                    rows[i]["noRedo"] = True
                    done(r)
        if not stopped:
            names = {u: n for n, _, u in sticks}
            for uid in sorted(note["stale"]):
                back += _pdb_again(dir, where.get(uid), pre.get(uid), names.get(uid) or "", uid, out, len(back), note)
            note["stale"] = set()
            for r in todo:
                done(r)
        if stopped:
            x, e = stopped
            what = PART.get(x.get("lib") or x["kind"], "a library") + (" on " + x["name"] if x.get("name") else "")
            print(f"sync undo stopped at {what}: {e}", file=sys.stderr)
            if not rest and not wrote:  # (nothing written: nothing to finish)
                shutil.rmtree(out, ignore_errors=True)
                return f"Undo couldn't change {what}, so nothing changed: try again", kept
            rows[i]["rest"], rows[i]["why"] = red, str(e)[:300]
            rows[i]["redoSize"] = _size(out)
            _save(os.path.join(dir, HISTORY), rows)
            return f"Undo stopped partway, at {what}", kept
        rows[i].pop("rest", None)
        rows[i].pop("why", None)
        if rows[i].pop("noRedo", None):  # (a sync went in between: no Redo, as after any Undo)
            rows[i].pop("redoSize", None)
            shutil.rmtree(out, ignore_errors=True)
        else:
            rows[i]["redo"] = red
            rows[i]["redoSize"] = _size(out)
        _save(os.path.join(dir, HISTORY), rows)
        return "", kept
    finally:
        decklock.release(lock)


def redo(dir, sid, volumes):
    """Takes an Undo back: what it changed goes as it was just before it, where it's still as the Undo left it."""
    if not _here():
        said, kept = _via("redo", dir=dir, sid=sid, volumes=volumes)
        return said, kept
    import decklock
    open_ = apps_open()
    if open_:
        return f"Close {' and '.join(open_)} first", 0
    rows = history(dir)
    if _rest(rows):
        return REST, 0
    row = next((r for r in rows if r["id"] == sid), None)
    red = row and row.get("redo")
    out = os.path.join(_root(dir), sid, red or "-")
    if not red or not os.path.isdir(out):
        return "That Undo can't be taken back any more", 0
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0)
    except decklock.Busy:
        return "A sync is running: try again once it's done", 0
    try:
        where = {i: p for _, p, i in _sticks(volumes)}
        plan = [(out, x) for x in _load(os.path.join(out, "parts.json"), [])][::-1]
        if any(x.get("log") and not os.path.isfile(os.path.join(out, x["log"])) for _, x in plan):
            return "That Undo can't be taken back any more", 0  # (an Undo stopped before it kept all its Redo)
        stop = _need(dir, plan, where)
        if stop:
            return stop, 0
        kept = 0
        for at, x in plan:
            kept += _revert(dir, at, x, where, None, 0)[1]
        for r in rows:
            if r.get("undone") == red:
                r.pop("undone", None)
            if r.get("redo") == red:
                r.pop("redo", None)
                r.pop("redoSize", None)
                r.pop("note", None)
        _save(os.path.join(dir, HISTORY), rows)
        shutil.rmtree(out, ignore_errors=True)  # (what it held is back in place; the sync's own log stays)
        resume(dir)
        return "", kept
    finally:
        decklock.release(lock)


if __name__ == "__main__" and "--op" in os.sys.argv:
    import sys
    job = json.load(sys.stdin)
    op = sys.argv[sys.argv.index("--op") + 1]
    if op == "end":
        job["mark"]["had"] = set(job["mark"]["had"])
        print(json.dumps(_end(job["dir"], job["mark"], job["volumes"])))
    else:
        print(json.dumps(list((undo if op == "undo" else redo)(job["dir"], job["sid"], job["volumes"]))))
