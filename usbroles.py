"""Which USBs The Crate may write to, known by the stick itself (its volume id), never by its name.

Main: gets everything, by itself (copies, deck updates, Serato, Engine, backups put back). Kept ("Also keep up to
date"): the same, after Main. Any other USB is never written unless you choose it on the page: two sticks both
called "Lexar" are two sticks here, and only the one you picked is touched.

usb-roles.json, in The Crate's folder: {"sticks": {id: {"name", "role": "main"|"keep"|"off", "size", "seen"}}}.
usb.txt still holds the name Main is plugged in under now (much of The Crate reads it); this keeps it in step.

Every writer asks guard(dir, path, what) before it writes to a USB, and refuses one that isn't Main or kept (a
main-only step asks for Main itself: role="main"). A USB whose id can't be read is never written.
CLI: `usbroles.py main DIR` (Main's name now, else usb.txt's), `kept DIR` (kept sticks plugged in, a line each),
`ok DIR PATH [WHAT [ROLE]]` (prints the stick's id and exits 0 when The Crate may write there, else 3), `same DIR PATH
ID` (exit 0 while that very stick is still there and still allowed, else 3), `set DIR PATH ROLE`."""
import contextlib
import fcntl
import hashlib
import json
import os
import plistlib
from xml.parsers.expat import ExpatError  # (a cut-off list from the disk tool)
import subprocess
import sys
import threading
import time

FILE = "usb-roles.json"
ROLES = ("main", "keep", "off")
SKIP = {"Macintosh HD"}  # (the Mac's own disk; anything else internal is told apart by info()["usb"], never by
# its name: a USB stick may well be called "Data" or "Update")


def base(vol=None):
    return vol or os.environ.get("VOLUMES") or "/Volumes"


def root(path, vol=None):
    """The volume a path is on: <Volumes>/<name>, or the path itself when it isn't under the volumes folder."""
    p, b = os.path.abspath(path or ""), os.path.abspath(base(vol))
    if p.startswith(b + os.sep):
        return os.path.join(b, p[len(b) + 1:].split(os.sep)[0])
    if p.startswith("/Volumes/"):
        return os.path.join("/Volumes", p[9:].split("/")[0])
    return p


def info(path, vol=None):
    """{"id", "size", "usb"} for the volume at PATH, asked fresh (never a stale answer). The id is the volume's
    own UUID (diskutil), which a rename never changes. Outside /Volumes (a test folder) it is the folder's path,
    or the id CRATE_UUIDS gives it."""
    p = root(path, vol)
    fake = os.environ.get("CRATE_UUIDS")
    if fake:
        try:
            got = json.loads(fake)
        except ValueError:
            got = {}
        for q in ups(p):  # (a test: the stick's folder, or the one it sits in)
            if got.get(q):
                return {"id": got[q], "size": size(q), "usb": True}
    if not p.startswith("/Volumes/"):
        return {"id": "path:" + os.path.realpath(p), "size": size(p), "usb": True}
    try:
        r = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", p], capture_output=True, timeout=20)
        d = plistlib.loads(r.stdout) if r.returncode == 0 and r.stdout else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, ExpatError):
        d = {}
    uid = d.get("VolumeUUID") or d.get("DiskUUID") or ""
    usb = not d.get("Internal", False) and d.get("BusProtocol") != "Disk Image"
    return {"id": uid, "size": int(d.get("TotalSize") or d.get("VolumeSize") or 0) or size(p), "usb": usb}


def ups(p):
    """The path and each folder it is in, nearest first (real paths)."""
    q, out = os.path.realpath(p), []
    while True:
        out.append(q)
        if os.path.dirname(q) == q:
            return out
        q = os.path.dirname(q)


def size(p):
    try:
        s = os.statvfs(p)
        return s.f_blocks * s.f_frsize
    except OSError:
        return 0


def gb(n):
    """128 GB, the way the box says it."""
    if not n:
        return ""
    g = n / 1e9
    for box in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1000, 2000, 4000):
        if g <= box * 1.02:
            return f"{box // 1000} TB" if box >= 1000 else f"{box} GB"
    return f"{round(g)} GB"


def read(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            return f.read().strip()
    except OSError:
        return ""


def load(dir):
    """The record. One that is there but can't be read is "bad": no stick is allowed by it, and no first-run choice
    by name (migrate) starts over on top of it."""
    try:
        with open(os.path.join(dir, FILE)) as f:
            rec = json.load(f)
        if isinstance(rec, dict) and isinstance(rec.get("sticks"), dict):
            rec.pop("bad", None)
            return rec
    except FileNotFoundError:
        return {"sticks": {}}
    except (OSError, ValueError):
        pass
    return {"sticks": {}, "bad": True}


_held = threading.local()
_mutex = threading.RLock()


@contextlib.contextmanager
def locked(dir):
    """The whole read, change and write of usb-roles.json under one lock (the page, usb.sh and a deck run may all
    change it): a change made meanwhile is never written over. Re-entrant in one thread (migrate inside set_role)."""
    with _mutex:
        depth = getattr(_held, "n", 0)
        if depth:
            _held.n = depth + 1
            try:
                yield
            finally:
                _held.n -= 1
            return
        with open(os.path.join(dir, FILE) + ".lock", "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            _held.n = 1
            try:
                yield
            finally:
                _held.n = 0


def save(dir, rec):
    path, rec = os.path.join(dir, FILE), {k: v for k, v in rec.items() if k != "bad"}
    with locked(dir):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(rec, f, indent=1)
        os.replace(tmp, path)


def plugged(vol=None):
    """The USBs plugged in now: [(name, path)]."""
    try:
        names = sorted(v for v in os.listdir(base(vol)) if not v.startswith(".") and v not in SKIP)
    except OSError:
        return []
    return [(v, os.path.join(base(vol), v)) for v in names if os.path.isdir(os.path.join(base(vol), v))]


def main_id(rec):
    return next((i for i, s in rec["sticks"].items() if s.get("role") == "main"), "")


def migrate(dir, vol=None):
    """First run: the USB chosen by name (usb.txt) becomes Main, by its id, as soon as it's plugged in. Until then
    (or while its id can't be read) nothing is written to any stick. A stick you already gave a role (kept, or left
    alone) is never made Main this way: only your press does that. Returns the record."""
    rec = load(dir)
    if main_id(rec) or rec.get("bad"):
        return rec
    name = read(dir, "usb.txt")
    at = os.path.join(base(vol), name) if name else ""
    if name and os.path.isdir(at) and not other(dir, name, at):
        i = info(at, vol)
        with locked(dir):
            rec = load(dir)
            if i["id"] and not main_id(rec) and not rec.get("bad") and i["id"] not in rec["sticks"]:
                rec["sticks"][i["id"]] = {"name": name, "role": "main", "size": i["size"], "seen": time.time()}
                save(dir, rec)
    return rec


def other(dir, name, at):
    """The stick at AT is not the one you allowed under NAME before (usb-ok.json: the note The Crate left on that
    one, .thecrate): it isn't made Main by its name; the page asks what it is."""
    import usb_ask
    ok = usb_ask.load(dir)
    mine = {i for i, r in ok.items() if isinstance(r, dict) and r.get("yes") and str(r.get("name") or "") == name}
    return bool(mine) and usb_ask.mark(at) not in mine


PIN, PIN_ROLE = "CRATE_USB_ID", "CRATE_USB_ROLE"  # (the stick a run started on, and as what: every check in it)


@contextlib.contextmanager
def pin(uid, role):
    """Every check from here on (in this run and the programs it starts) is for this very stick, by its id: one
    swapped in under its name meanwhile is left alone, however long the run took to get there."""
    old = {k: os.environ.get(k) for k in (PIN, PIN_ROLE)}
    for k, v in ((PIN, uid), (PIN_ROLE, role)):
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def known(dir, path):
    """(id, its record or None) for the USB at PATH."""
    rec, i = migrate(dir), info(path)
    return i["id"], rec["sticks"].get(i["id"]) if i["id"] else None


def on_volumes(path, vol=None):
    r = root(path, vol)
    return r.startswith("/Volumes/") or r.startswith(os.path.abspath(base(vol)) + os.sep)


def record(dir, path, vol=None):
    """(id, its record or None) of the USB at PATH, id "" when it can't be read."""
    rec, i = migrate(dir, vol), info(path, vol)
    s = rec["sticks"].get(i["id"]) if i["id"] else None
    if not s and i["id"].startswith("path:"):  # (off the volumes: a folder inside a known one is that one)
        s = next((rec["sticks"][k] for k in ("path:" + q for q in ups(i["id"][5:])) if k in rec["sticks"]), None)
    return i["id"], s


def which(dir, path, vol=None):
    """(id, role) of the USB at PATH: role "" when it has none, id "" when it can't be read."""
    uid, s = record(dir, path, vol)
    return uid, (s or {}).get("role", "")


PRESS = "CRATE_PRESS"  # (this run is your press: Update DJ apps & USB, Copy Now and the like)


def auto_of(s):
    """Syncs when plugged in, from a USB's record: Main and kept ones unless you switched it off; any other never."""
    return bool(s) and s.get("role") in ("main", "keep") and s.get("auto") is not False


def may_sync(dir, path, vol=None, press=None):
    """Auto sync: True when this run may write the USB at PATH by itself (its Syncs when plugged in is on), or it is
    your press (PRESS: "1" for Update DJ apps & USB and Copy Now, every USB of yours; a stick's id, that one USB alone).
    Only ever narrower than allowed(): a USB that isn't Main or kept is never written either way. Off the volumes
    with no roles yet (a test, a local folder): allowed() alone decides, as before. press: "" asks about its own
    Syncs when plugged in alone (None: this run's press)."""
    press = os.environ.get(PRESS, "") if press is None else press
    if press == "1":
        return True
    if not migrate(dir, vol)["sticks"] and not on_volumes(path, vol):
        return True
    uid, s = record(dir, path, vol)
    return bool(press) and press == uid and bool(s) or auto_of(s)


def set_auto(dir, uid, on):
    """Your pick for one USB, by its id (plugged in or not): Syncs when plugged in on or off. Only Main and kept
    ones have it; nothing else about any USB changes."""
    migrate(dir)
    with locked(dir):
        rec = load(dir)
        s = rec["sticks"].get(uid)
        if not s or s.get("role") not in ("main", "keep"):
            return False
        s["auto"] = bool(on)
        save(dir, rec)
    return True


def allowed(dir, path, vol=None, role=None):
    """True when The Crate may write on the USB at PATH: Main or kept (role: only that one). With no roles yet, a
    stick on the volumes is never allowed (its id unread: never by its name alone); only a folder off them (a test,
    a local folder) is, under usb.txt's name when one is chosen."""
    if not path:
        return False
    role = role or os.environ.get(PIN_ROLE) or None
    want = os.environ.get(PIN, "")
    if want and which(dir, path, vol)[0] != want:  # (pinned: only the stick the run started on)
        return False
    rec = migrate(dir, vol)
    if not rec["sticks"]:
        if on_volumes(path, vol):
            return False
        name = read(dir, "usb.txt")
        return not name or any(os.path.basename(q) == name for q in ups(root(path, vol)))
    uid, has = which(dir, path, vol)
    return bool(uid) and (has == role if role else has in ("main", "keep"))


def guard(dir, path, what, vol=None, role=None):
    """allowed(), and a line in dj.log when it isn't: nothing is written there."""
    if allowed(dir, path, vol, role):
        return True
    why = "it isn't your main USB" if role == "main" else (
        "it isn't a USB you keep up to date" if role == "keep" else "it isn't your main USB or one you keep up to date")
    try:
        with open(os.path.join(dir, "dj.log"), "a") as f:
            f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")}  USB GUARD: {what} left "{os.path.basename(root(path))}" '
                    f"alone: {why}\n")
    except OSError:
        pass
    return False


def touch(dir, path, vol=None):
    """Notes a USB's name and when it was last used (each write run), for the page."""
    i = info(path, vol)
    with locked(dir):
        rec = load(dir)
        s = rec["sticks"].get(i["id"])
        if s:
            s.update(name=os.path.basename(root(path, vol)), seen=time.time(), size=i["size"] or s.get("size", 0))
            save(dir, rec)


def main_name(dir, vol=None):
    """The name Main is plugged in under now (a second stick with its name makes it "Lexar 1"): usb.txt follows
    it. Main not plugged in: usb.txt's name, for the page and the log. No usb.txt: no main USB chosen."""
    rec, name = migrate(dir, vol), read(dir, "usb.txt")
    m = main_id(rec)
    if not m or not name:
        return name
    for v, p in plugged(vol):
        if info(p, vol)["id"] == m:
            if v != name:
                with locked(dir):
                    rec = load(dir)
                    if main_id(rec) == m:
                        with open(os.path.join(dir, "usb.txt"), "w") as f:
                            f.write(v)
                        rec["sticks"][m]["name"] = v
                        save(dir, rec)
            return v
    return rec["sticks"][m].get("name") or name


def main_in(dir, vol=None):
    """Main's path when it's plugged in, else "" (and "" with no usb.txt: no main USB chosen)."""
    m = main_id(migrate(dir, vol))
    if not m or not read(dir, "usb.txt"):  # (no Main known by its id yet: none, never one by its name alone)
        return ""
    return next((p for _, p in plugged(vol) if info(p, vol)["id"] == m), "")


def target(dir, vol=None):
    """The USB this run writes to: CRATE_USB (one usb.sh was started for), else Main's name now."""
    return os.environ.get("CRATE_USB") or main_name(dir, vol)


def kept(dir, vol=None):
    """The kept USBs plugged in now: [(name, path)]."""
    rec = migrate(dir, vol)
    ids = {i for i, s in rec["sticks"].items() if s.get("role") == "keep"}
    if not ids:
        return []
    return [(v, p) for v, p in plugged(vol) if info(p, vol)["id"] in ids]


def tag(dir, uid):
    """What Main's cue state, history and deck baselines are kept under: the name it was chosen by (usb.txt then),
    kept for good, so Main plugged in as "Lexar 1" one day (another stick has its name) still finds its own."""
    with locked(dir):
        rec = load(dir)
        s = rec["sticks"].get(uid)
        if s is None:
            return ""
        if not s.get("tag"):
            s["tag"] = own_tag(rec, uid, first_tag(dir, [n for n in (read(dir, "usb.txt"), s.get("name", "")) if n]))
            save(dir, rec)
        return s["tag"]


def own_tag(rec, uid, name):
    """NAME as this stick's tag, unless another stick's cue state is already kept under it (an old Main of the same
    name): then its own, "<name>#<its id>", so two sticks never share baselines or Undo."""
    taken = {str(t.get("tag")) for k, t in rec["sticks"].items() if k != uid and isinstance(t, dict) and t.get("tag")}
    return name if name not in taken else f"{name}#{uid[:8]}"


def keep_tags(dir, rec):
    """Before another stick becomes Main: the one that was Main keeps the tag its cue state is under, for good (an
    older record has none written yet), so the new one never takes it."""
    for k, t in rec["sticks"].items():
        if t.get("role") == "main" and not t.get("tag"):
            t["tag"] = own_tag(rec, k, first_tag(dir, [n for n in (read(dir, "usb.txt"), t.get("name", "")) if n]))


def first_tag(dir, names):
    """Main's tag the first time: the name its cue state is already kept under (cues-state.json), so plugged in as
    "Lexar 1" on that first run it still takes "Lexar"'s; the name as it is, or without macOS's " 1", when it has
    none yet."""
    bare = [n[:n.rindex(" ")] if " " in n and n.rsplit(" ", 1)[1].isdigit() else n for n in names]
    try:
        with open(os.path.join(dir, "cues-state.json"), encoding="utf-8") as f:
            tracks = (json.load(f) or {}).get("tracks") or {}
        had = {k.split("@", 1)[1] for t in tracks.values() if isinstance(t, dict) for k in t if "@" in k}
    except (OSError, ValueError, AttributeError):
        had = set()
    return next((n for n in names + bare if n in had), (names or [""])[0])


def set_role(dir, path, role, vol=None, uid=None):
    """Your press: Use as main (the old Main is then left alone until you choose it again in Options), Also keep up
    to date, or Ignore. Main itself is changed only by making another USB Main. uid: the stick the page showed (one
    swapped in under its name since is refused)."""
    if role not in ROLES:
        raise ValueError(role)
    migrate(dir, vol)
    i = info(path, vol)
    if not i["id"]:
        raise ValueError("its id can't be read")
    if uid and uid != i["id"]:
        raise ValueError("another USB is plugged in under its name now")
    name = os.path.basename(root(path, vol))
    with locked(dir):
        rec = load(dir)
        if role != "main" and main_id(rec) == i["id"]:
            raise ValueError("choose another USB as your main one first")
        if role == "main":
            keep_tags(dir, rec)
            for s in rec["sticks"].values():
                if s.get("role") == "main":
                    s["role"] = "off"
            with open(os.path.join(dir, "usb.txt"), "w") as f:
                f.write(name)
        s = rec["sticks"].setdefault(i["id"], {})
        s.update(name=name, role=role, size=i["size"] or s.get("size", 0), seen=time.time())
        if role == "main" and not s.get("tag"):
            s["tag"] = own_tag(rec, i["id"], name)
        save(dir, rec)
    return i["id"]


def rekey(dir, old, path, vol=None):
    """The same stick with a new id (erased and rebuilt: a new volume id): its role carries over."""
    i = info(path, vol)
    with locked(dir):
        rec = load(dir)
        if not old or not i["id"] or old == i["id"] or old not in rec["sticks"]:
            return
        rec["sticks"][i["id"]] = dict(rec["sticks"].pop(old), name=os.path.basename(root(path, vol)), size=i["size"])
        save(dir, rec)


def no_main(dir):
    """No USB chosen on the page any more: the one that was Main is left alone from now on."""
    with locked(dir):
        rec = load(dir)
        for s in rec["sticks"].values():
            if s.get("role") == "main":
                s["role"] = "off"
        save(dir, rec)


def set_by_id(dir, uid, role):
    """Options: a USB's role changed (or forgotten: role None) by its id, plugged in or not."""
    migrate(dir)
    with locked(dir):
        return _set_by_id(dir, load(dir), uid, role)


def _set_by_id(dir, rec, uid, role):
    if uid not in rec["sticks"]:
        return False
    if role is None:
        if rec["sticks"][uid].get("role") == "main":
            return False  # (Main is changed by making another USB Main)
        del rec["sticks"][uid]
    elif role == "main":
        keep_tags(dir, rec)
        for s in rec["sticks"].values():
            if s.get("role") == "main":
                s["role"] = "off"
        rec["sticks"][uid]["role"] = "main"
        if not rec["sticks"][uid].get("tag"):  # (chosen while it's out: its own tag all the same)
            rec["sticks"][uid]["tag"] = own_tag(rec, uid, rec["sticks"][uid].get("name") or "")
        with open(os.path.join(dir, "usb.txt"), "w") as f:
            f.write(rec["sticks"][uid].get("name") or "")
    elif role in ROLES:
        if rec["sticks"][uid].get("role") == "main":
            return False
        rec["sticks"][uid]["role"] = role
    else:
        return False
    save(dir, rec)
    return True


def when(t, now=None):
    """last used today / yesterday / on 3 Dec."""
    if not t:
        return ""
    now = now or time.time()
    a, b = time.localtime(t), time.localtime(now)
    days = (time.mktime(b[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(a[:3] + (0, 0, 0, 0, 0, -1))) // 86400
    if days <= 0:
        return "last used today"
    if days == 1:
        return "last used yesterday"
    return "last used " + time.strftime("%-d %b", a)


BADGE = {"main": "Main", "keep": "Backup"}


def short(uid, n=4):
    """A few letters of a USB's id, to tell apart two with the same name and size: "3F2A"."""
    a = "".join(c for c in uid.upper() if c.isalnum()) if not uid.startswith("path:") else ""
    return (a or hashlib.sha1(uid.encode()).hexdigest().upper())[:n]


def label(name, s, clash):
    """How a USB is named on the page: Lexar · Main, Lexar · 128 GB · Main when two share the name, and
    Lexar · 128 GB · ID 3F2A · Main when they share the size too (s["twin"])."""
    bits = [name]
    if clash and s and s.get("size"):
        bits.append(gb(s["size"]))
    if clash and s and s.get("twin") and s.get("short"):
        bits.append("ID " + s["short"])
    if s and BADGE.get(s.get("role")):
        bits.append(BADGE[s["role"]])
    return " · ".join(bits)


def page(dir, vol=None):
    """For the page: {"sticks": [every USB known or plugged in], "new": [the plugged-in ones with no role yet]}.
    Each: id, name, role, badge, label, size, seen ("last used today"), in (plugged in), clash (another one has
    this name), other (a different USB from your main one with its name), auto (Syncs when plugged in), short (a
    few letters of its id) and twin (another with its name has its size too: the label then shows those letters)."""
    rec = migrate(dir, vol)
    out, ids = [], set()
    for v, p in plugged(vol):
        i = info(p, vol)
        if not i["id"] or not i["usb"]:
            continue
        ids.add(i["id"])
        s = rec["sticks"].get(i["id"])
        out.append({"id": i["id"], "name": v, "role": (s or {}).get("role", ""), "size": i["size"],
                    "seenAt": (s or {}).get("seen", 0), "in": True, "auto": auto_of(s)})
    for uid, s in rec["sticks"].items():
        if uid not in ids:
            out.append({"id": uid, "name": s.get("name", ""), "role": s.get("role", ""), "size": s.get("size", 0),
                        "seenAt": s.get("seen", 0), "in": False, "auto": auto_of(s)})
    base_name = lambda n: n[:-2] if len(n) > 2 and n[-2] == " " and n[-1].isdigit() else n  # ("Lexar 1": Lexar)
    main = next((x for x in out if x["role"] == "main"), None)
    for x in out:  # (each its own few letters of its id: as many as tell it from every other USB with its name)
        same = [y for y in out if y is not x and base_name(y["name"]) == base_name(x["name"])]
        n = 4
        while n < 12 and any(short(y["id"], n) == short(x["id"], n) for y in same):
            n += 2
        x["short"] = short(x["id"], n)
        x["twin"] = any(gb(y["size"]) == gb(x["size"]) for y in same)
    for x in out:
        x["clash"] = sum(1 for y in out if base_name(y["name"]) == base_name(x["name"])) > 1
        x["badge"] = BADGE.get(x["role"], "")
        x["label"] = label(base_name(x["name"]) if x["clash"] else x["name"], x, x["clash"])
        x["seen"] = when(x["seenAt"]) if x["clash"] else ""
        x["gb"] = gb(x["size"])
        x["other"] = bool(main and x is not main and not x["role"] and base_name(x["name"]) == base_name(main["name"]))
    new = [x for x in out if x["in"] and not x["role"]]
    return {"sticks": out, "new": new, "main": main["name"] if main else read(dir, "usb.txt")}


def new_line(x, main):
    """The one line for a USB with no role yet."""
    if x.get("other"):
        return f'This is a different USB from your main "{main}".'
    return f'New USB "{x["name"]}" plugged in.'


if __name__ == "__main__":
    cmd, d = sys.argv[1], sys.argv[2]
    if cmd == "main":
        print(main_name(d))
    elif cmd == "kept":
        for v, _ in kept(d):
            print(v)
    elif cmd == "ok":  # (usb.sh: the stick's id, checked again before each change: same)
        role = sys.argv[5] if len(sys.argv) > 5 else None
        if not guard(d, sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "The copy", role=role):
            sys.exit(3)
        print(which(d, sys.argv[3])[0])
    elif cmd == "same":  # (and as what it started: main or keep)
        uid, role = which(d, sys.argv[3])
        want = sys.argv[5] if len(sys.argv) > 5 else ""
        sys.exit(0 if uid and uid == sys.argv[4] and (role == want if want else role in ("main", "keep")) else 3)
    elif cmd == "auto":  # (usb.sh: may this run write it by itself? Auto sync, your pick per USB)
        sys.exit(0 if may_sync(d, sys.argv[3]) else 3)
    elif cmd == "touch":
        touch(d, sys.argv[3])
    elif cmd == "set":
        print(set_role(d, sys.argv[3], sys.argv[4]))
