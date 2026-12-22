"""Safe sync: before a sync writes rekordbox, Engine DJ, Serato or a USB, what it will change (songs added, cues
changed, playlists changed) and anything of yours it would change; and every sync's restore point, with its Undo.

What of yours a sync can change is a cue you set in one app that another app's newer edit of the same cue would
replace (cues.merge, by the latest edit). Such a cue waits, in every place, until you say Go (the sheet, or the
chip's Review): Guard. Nothing else of yours is ever written over (your own playlists, names you typed and cues
you set are kept by each library's own rules), so the rest of a sync always goes on.

Records, all in The Crate's folder: sync-safe.json (the last plan, the cues waiting, your yeses for them, the
playlists last sent, an Undo's pause) and sync-history.json (each sync's restore point: dj-backups/syncs/<id>/).
Stdlib only: cues.py runs it under The Crate's private Python, dj.py and app.py under the app's own."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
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
RECORDS = ("dj-written.json", "dj-lists-written.json", "cues-state.json", "dj-rekordbox-usb.json",
           "dj-engine-grids.json", "dj-rekordbox-anlz.json", "dj-rekordbox-copied.json", "names-shown.json",
           "grid-carry.json", "grid-edits.json", "smart-cues.json", "dj-engine-art.json", "dj-energy-wrote.json")
NAMES = {"mac": "rekordbox", "usb": "USB", "pdb": "USB", "engine": "Engine DJ", "serato": "Serato", "anlz": "USB"}
DBS = ("mac", "usb", "pdb", "engine")  # (a library file put back whole; anlz: analysis files, serato: crates)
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

    def check(self, rel, key, win, lost):
        """win: (place, its cue) that wins; lost: [(place, your cue there)] it replaces. True: go ahead."""
        s = sig(rel, key, [(p, v) for p, v in lost] + [win])
        lose = {}
        for p, v in lost:
            lose.setdefault(app(p), _ms(v))
        self.found.append({"rel": nfc(rel), "key": key, "sig": s, "win": {"app": app(win[0]), "ms": _ms(win[1])},
                           "lose": [{"app": a, "ms": m} for a, m in lose.items()]})
        if self.plan or not self.ask or s in self.ok:
            return True
        self.held.add((nfc(rel), key))
        return False


def app(place):
    """A cue place's name (cues.py: "mac", "engine@USB", "usbdb@USB"...) as the page says it."""
    kind = place.split("@")[0]
    return {"mac": "rekordbox", "engine": "Engine DJ", "serato": "Serato"}.get(kind, "USB")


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


def _lists_of(lists, mine):
    out = {}
    for name, items in lists or ():
        out["c:" + name] = sorted(nfc(s["rel"] if isinstance(s, dict) else s) for s in items)
    for i, name, rels in mine or ():
        out["m:" + str(i)] = [name] + [nfc(r) for r in rels]
    return {k: hashlib.sha1(json.dumps(v).encode()).hexdigest()[:16] for k, v in out.items()}


def lists_sent(dir, lists, mine):
    """After a sync wrote them: the playlists the decks have now, to count what the next one changes."""
    with _lock(dir):
        d = load(dir)
        d["sent"] = _lists_of(lists, mine) if mine is not None else {
            **{k: v for k, v in d["sent"].items() if k.startswith("m:")}, **_lists_of(lists, ())}
        save(dir, d)


def lists_changed(dir, lists, mine, known=()):
    """How many playlists a sync would change: new ones and ones whose songs differ. No record yet: the ones no
    library has had (known: the names the decks' libraries have from The Crate, ledger.py's)."""
    sent = load(dir)["sent"]
    now = _lists_of(lists, mine or ())
    if not sent:
        names = {nfc(n) for n in known}
        return sum(1 for name, _ in lists or () if nfc(name) not in names)
    return sum(1 for k, v in now.items() if sent.get(k) != v)


def status(dir, options=None):
    """What the page shows: the plan, the cues of yours waiting, the syncs to undo, an Undo's pause, the asks."""
    d = load(dir)
    o = options or {}
    rows = [{k: r.get(k) for k in ("id", "at", "sticks", "libs", "undone", "redo")}
            for r in history(dir)][::-1]
    p = paused(dir, d)
    return {"plan": d.get("plan"), "held": held(dir), "rows": rows, "paused": p,
            "ask": {k: bool(o.get(ASK[k], True)) for k in KINDS}, "undo": d.get("undoing")}


def undo_said(dir, said, running=False, redo=False):
    """Sync history's Undo or Redo: running, then done ("") or what stopped it, for the page."""
    with _lock(dir):
        d = load(dir)
        d["undoing"] = {"at": time.time(), "running": running, "said": said or "", "redo": bool(redo)}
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


# Restore points: every library a sync writes is copied first (each writer's own backup in dj-backups); a sync's
# copies are kept together (hard links, so the writers' pruning never loses them), with The Crate's records

def _root(dir):
    return os.path.join(dir, "dj-backups", "syncs")


def history(dir):
    return [r for r in _load(os.path.join(dir, HISTORY), []) if isinstance(r, dict) and r.get("id")]


def _safe(name):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)


def _sticks(volumes):
    """The USBs plugged in: [(name, path, id)]."""
    import usbroles
    out = []
    for name, path in usbroles.plugged(volumes):
        try:
            out.append((name, path, usbroles.info(path, volumes)["id"] or ""))
        except Exception:
            out.append((name, path, ""))
    return out


def _crates(path):
    folder = os.path.join(path, "_Serato_", "Subcrates")
    try:
        return {f for f in os.listdir(folder) if f.startswith("The Crate") and f.endswith(".crate")}
    except OSError:
        return set()


def begin(dir, volumes):
    """Before a sync: what's in dj-backups now, and copies of The Crate's records and its Serato crates."""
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
    return {"t": time.time(), "had": set(os.listdir(folder)), "crates": crates, "dir": nxt}


def _same(a, b):
    try:
        with open(a, "rb") as x, open(b, "rb") as y:
            return x.read() == y.read()
    except OSError:
        return False


def _link(src, to):
    os.makedirs(os.path.dirname(to), exist_ok=True)
    try:
        os.link(src, to)
    except OSError:
        shutil.copy2(src, to)


def _mac_db():
    return os.environ.get("REKORDBOX_DB") or os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")


def end(dir, mark, volumes):
    """After a sync: the copies it made become its restore point, one row of Sync history. A sync that wrote
    nothing adds none."""
    if not mark:
        return None
    folder = os.path.join(dir, "dj-backups")
    nxt = mark["dir"]
    try:
        new = sorted(set(os.listdir(folder)) - mark["had"])
    except OSError:
        new = []
    sticks = _sticks(volumes)
    by_safe = {_safe(n): (n, i) for n, _, i in sticks}
    by_name = {n: (n, i) for n, _, i in sticks}
    parts, libs, names = [], [], set()

    def add(kind, saved, stick, target, extra=()):
        parts.append({"kind": kind, "saved": saved, "stick": stick[1] if stick else "",
                      "name": stick[0] if stick else "", "target": target, "extra": list(extra)})
        libs.append(NAMES[kind])
        if stick:
            names.add(stick[0])

    for f in new:
        p = os.path.join(folder, f)
        if os.path.isfile(p) and re.fullmatch(r"rekordbox-master-" + STAMP + r"\.db", f):
            add("mac", f, None, _mac_db(), [x for x in ("-wal",) if os.path.isfile(p + x)] +
                ([".playlists.xml"] if os.path.isfile(p[:-3] + ".playlists.xml") else []))
        elif os.path.isfile(p) and re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.db", f):
            s = by_safe.get(re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.db", f).group(1))
            if s:
                add("usb", f, s, "PIONEER/rekordbox/exportLibrary.db",
                    [x for x in ("-wal", "-shm") if os.path.isfile(p + x)])
        elif os.path.isfile(p) and re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.pdb", f):  # (the older library)
            s = by_safe.get(re.fullmatch(r"rekordbox-usb-(.+)-" + STAMP + r"\.pdb", f).group(1))
            if s:
                add("pdb", f, s, "PIONEER/rekordbox/export.pdb")
        elif os.path.isfile(p) and re.fullmatch(r"(.+)-m-" + STAMP + r"\.db", f):
            s = by_name.get(re.fullmatch(r"(.+)-m-" + STAMP + r"\.db", f).group(1))
            if s:
                add("engine", f, s, "Engine Library/Database2/m.db")
        elif os.path.isdir(p) and re.fullmatch(r"[a-z]+-anlz-(.+)-" + STAMP, f):
            s = by_safe.get(re.fullmatch(r"[a-z]+-anlz-(.+)-" + STAMP, f).group(1))
            if s and not f.startswith(("grid-mac-", "edit-mac-")):  # (the Mac's own analysis files: not here)
                add("anlz", f, s, "")
    for n, path, uid in sticks:  # Serato's crates The Crate keeps: changed this sync?
        key = uid or n
        before = set(mark["crates"].get(key, ()))
        now = _crates(path)
        saved = os.path.join(nxt, "serato", _safe(key))
        if before != now or any(not _same(os.path.join(saved, f), os.path.join(path, "_Serato_", "Subcrates", f))
                                for f in before & now):
            parts.append({"kind": "serato", "saved": "serato/" + _safe(key), "stick": uid, "name": n,
                          "target": "_Serato_/Subcrates", "extra": sorted(before)})
            libs.append(NAMES["serato"])
            names.add(n)
    if not parts:
        shutil.rmtree(nxt, ignore_errors=True)
        return None
    rows = [r for r in history(dir) if not r.get("undone")]  # (a sync after an Undo: that Undo stays)
    sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(mark["t"]))
    while any(r["id"] == sid for r in rows):
        sid += "x"
    at = os.path.join(_root(dir), sid)
    os.replace(nxt, at)
    for x in parts:
        if x["kind"] in DBS:
            for e in [""] + x["extra"]:
                src = os.path.join(folder, x["saved"][:-3] + e if e == ".playlists.xml" else x["saved"] + e)
                _link(src, os.path.join(at, "files", os.path.basename(src)))
        elif x["kind"] == "anlz":
            for base, _, files in os.walk(os.path.join(folder, x["saved"])):
                for f in files:
                    src = os.path.join(base, f)
                    _link(src, os.path.join(at, "files", os.path.relpath(src, folder)))
    rows.append({"id": sid, "at": mark["t"], "sticks": sorted(names), "libs": list(dict.fromkeys(libs)),
                 "parts": parts})
    keep = rows[-KEEP:]
    _save(os.path.join(dir, HISTORY), keep)
    ids = {r["id"] for r in keep}
    for f in os.listdir(_root(dir)):
        if f not in ids and not f.startswith(".") and os.path.isdir(os.path.join(_root(dir), f)):
            shutil.rmtree(os.path.join(_root(dir), f), ignore_errors=True)  # (a restore point dropped: its copies)
    resume(dir)  # (a sync went after an Undo: Redo is gone with it)
    return sid


# Undo and Redo

def apps_open():
    out = []
    for a in APPS:
        try:
            if subprocess.run(["/usr/bin/pgrep", "-x", a], capture_output=True).returncode == 0:
                out.append("Serato DJ" if a.startswith("Serato") else a)
        except OSError:
            pass
    return list(dict.fromkeys(out))


def _aside(path, to):
    """Moves a file out of the way into the restore point (never deleted)."""
    if os.path.lexists(path):
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(path, to)


def _targets(rows, sticks):
    """Each place to put back, from the earliest of these syncs' copies: [(part, where it is now, row)]. Raises
    ValueError naming a USB that isn't plugged in."""
    out, seen = [], set()
    where = {i: p for _, p, i in sticks if i}
    for r in rows:
        for x in r.get("parts") or ():
            if x["kind"] == "mac":
                base = ""
            else:
                base = where.get(x.get("stick"))
                if not base:
                    raise ValueError(f"Plug in {x.get('name') or 'that USB'} first")
            key = (x["kind"], x.get("stick"), x["target"], x["saved"] if x["kind"] == "anlz" else "")
            if key in seen:
                continue
            seen.add(key)
            out.append((x, base, r))
    return out


def _put(dir, rows, sticks, snap):
    """Puts each place back from rows' copies; what's there now goes to snap first (for Redo)."""
    for x, base, r in _targets(rows, sticks):
        at = os.path.join(_root(dir), r["id"])
        if x["kind"] in DBS:
            db = _mac_db() if x["kind"] == "mac" else os.path.join(base, x["target"])
            parts = [("", x["saved"])] + [(e, x["saved"] + e) for e in x["extra"] if e != ".playlists.xml"]
            back = os.path.join(snap, "files", x["kind"] + "-" + _safe(x.get("stick") or "mac"))
            for e in ("", "-wal", "-shm"):  # (a newer -wal never replayed on an older library)
                if os.path.isfile(db + e):
                    _aside(db + e, os.path.join(back, os.path.basename(db) + e))
            for e, f in parts:
                shutil.copy2(os.path.join(at, "files", f), db + e)
            if ".playlists.xml" in x["extra"]:
                xml = os.path.join(os.path.dirname(db), "masterPlaylists6.xml")
                if os.path.isfile(xml):
                    shutil.copy2(xml, os.path.join(back, "masterPlaylists6.xml"))
                shutil.copy2(os.path.join(at, "files", x["saved"][:-3] + ".playlists.xml"), xml)
            _note(snap, x, base, back)
        elif x["kind"] == "anlz":
            src = os.path.join(at, "files", x["saved"])
            back = os.path.join(snap, "files", "anlz-" + _safe(x.get("stick") or "") + "-" + x["saved"])
            for b, _, fs in os.walk(src):
                for f in fs:
                    rel = os.path.relpath(os.path.join(b, f), src)
                    to = os.path.join(base, rel)
                    if os.path.isfile(to):
                        os.makedirs(os.path.dirname(os.path.join(back, rel)), exist_ok=True)
                        shutil.copy2(to, os.path.join(back, rel))
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                    shutil.copy2(os.path.join(b, f), to)
            _note(snap, x, base, back)
        elif x["kind"] == "serato":
            sub = os.path.join(base, x["target"])
            back = os.path.join(snap, "files", "serato-" + _safe(x.get("stick") or ""))
            os.makedirs(back, exist_ok=True)
            for f in _crates(base):  # (The Crate's crates alone: yours are never touched)
                shutil.move(os.path.join(sub, f), os.path.join(back, f))
            for f in x["extra"]:
                if os.path.isfile(os.path.join(at, x["saved"], f)):
                    os.makedirs(sub, exist_ok=True)
                    shutil.copy2(os.path.join(at, x["saved"], f), os.path.join(sub, f))
            _note(snap, x, base, back)


def _note(snap, x, base, back):
    path = os.path.join(snap, "parts.json")
    got = _load(path, [])
    got.append({**x, "back": os.path.relpath(back, snap)})
    _save(path, got)


def _records(dir, src_dir, snap=None):
    """The Crate's records back from src_dir (what's there now to snap first). Serato's tags in the songs aren't
    put back with the libraries: what each copy was last given stays, so the next sync puts the cues back there."""
    now = _load(os.path.join(dir, "cues-state.json"), {})
    for f in RECORDS:
        p = os.path.join(dir, f)
        if snap and os.path.isfile(p):
            os.makedirs(os.path.join(snap, "crate"), exist_ok=True)
            shutil.copy2(p, os.path.join(snap, "crate", f))
        if os.path.isfile(os.path.join(src_dir, f)):
            shutil.copy2(os.path.join(src_dir, f), p + ".back")
            os.replace(p + ".back", p)
        elif snap and os.path.isfile(p):  # (one the sync made first: away, kept for Redo)
            _aside(p, os.path.join(snap, "made", f))
    st = _load(os.path.join(dir, "cues-state.json"), {})
    if st and now:
        for rel, t in (now.get("tracks") or {}).items():
            gave = {k: v for k, v in t.items() if k.startswith("serato@")}
            if gave and isinstance(st.get("tracks"), dict):
                st["tracks"].setdefault(rel, {"truth": {}}).update(gave)
        for k in ("seratoRead", "seratoKept"):
            if k in now:
                st[k] = now[k]
        _save(os.path.join(dir, "cues-state.json"), st)


def undo(dir, sid, volumes):
    """Puts every library back as it was before sync sid (and the syncs since: they're undone with it). ""
    when done, else what stops it, in plain words."""
    import decklock
    open_ = apps_open()
    if open_:
        return f"Close {' and '.join(open_)} first"
    rows = history(dir)
    i = next((n for n, r in enumerate(rows) if r["id"] == sid), None)
    if i is None or rows[i].get("undone"):
        return "That sync can't be undone any more"
    todo = [r for r in rows[i:] if not r.get("undone")]
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0)
    except decklock.Busy:
        return "A sync is running: try again once it's done"
    try:
        sticks = _sticks(volumes)
        try:
            _targets(todo, sticks)
        except ValueError as e:
            return str(e)
        uid = "undo-" + time.strftime("%Y%m%d-%H%M%S")
        snap = os.path.join(_root(dir), uid)
        os.makedirs(snap, exist_ok=True)
        try:
            _put(dir, todo, sticks, snap)
            _records(dir, os.path.join(_root(dir), sid, "crate"), snap)
        except OSError as e:
            return f"Undo stopped: {e}"
        for r in todo:
            r["undone"] = uid
        rows[i]["redo"] = uid
        _save(os.path.join(dir, HISTORY), rows)
        with _lock(dir):
            d = load(dir)
            d["paused"] = time.time()
            save(dir, d)
        return ""
    finally:
        decklock.release(lock)


def redo(dir, sid, volumes):
    """Takes an Undo back: every library as it was just before that Undo."""
    import decklock
    open_ = apps_open()
    if open_:
        return f"Close {' and '.join(open_)} first"
    rows = history(dir)
    row = next((r for r in rows if r["id"] == sid), None)
    uid = row and row.get("redo")
    snap = os.path.join(_root(dir), uid or "-")
    if not uid or not os.path.isdir(snap):
        return "That Undo can't be taken back any more"
    try:
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=0)
    except decklock.Busy:
        return "A sync is running: try again once it's done"
    try:
        sticks = {i: p for _, p, i in _sticks(volumes) if i}
        parts = _load(os.path.join(snap, "parts.json"), [])
        for x in parts:
            if x["kind"] != "mac" and x.get("stick") not in sticks:
                return f"Plug in {x.get('name') or 'that USB'} first"
        for x in parts:
            back = os.path.join(snap, x["back"])
            base = "" if x["kind"] == "mac" else sticks[x["stick"]]
            if x["kind"] in DBS:
                db = _mac_db() if x["kind"] == "mac" else os.path.join(base, x["target"])
                for e in ("-wal", "-shm"):
                    if os.path.isfile(db + e) and not os.path.isfile(os.path.join(back, os.path.basename(db) + e)):
                        _aside(db + e, os.path.join(snap, "undone", x["kind"], os.path.basename(db) + e))
                for e in ("", "-wal", "-shm"):
                    f = os.path.join(back, os.path.basename(db) + e)
                    if os.path.isfile(f):
                        shutil.copy2(f, db + e)
                if os.path.isfile(os.path.join(back, "masterPlaylists6.xml")):
                    shutil.copy2(os.path.join(back, "masterPlaylists6.xml"),
                                 os.path.join(os.path.dirname(db), "masterPlaylists6.xml"))
            elif x["kind"] == "anlz":
                for b, _, fs in os.walk(back):
                    for f in fs:
                        shutil.copy2(os.path.join(b, f), os.path.join(base, os.path.relpath(os.path.join(b, f), back)))
            elif x["kind"] == "serato":
                sub = os.path.join(base, x["target"])
                for f in _crates(base):
                    _aside(os.path.join(sub, f), os.path.join(snap, "undone", "serato", f))
                for f in os.listdir(back):
                    shutil.copy2(os.path.join(back, f), os.path.join(sub, f))
        _records(dir, os.path.join(snap, "crate"))
        for r in rows:
            if r.get("undone") == uid:
                r.pop("undone", None)
            if r.get("redo") == uid:
                r.pop("redo", None)
        _save(os.path.join(dir, HISTORY), rows)
        shutil.rmtree(snap, ignore_errors=True)  # (The Crate's own copy: what it held is back in place)
        resume(dir)
        return ""
    finally:
        decklock.release(lock)
