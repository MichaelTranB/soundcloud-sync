"""Eject all USBs (the Mac page's button): every USB stick or removable drive plugged in now is ejected, one by one,
the way usb.sh ejects (writes flushed first, then the disk tool's plain eject, never a forced one). Never the Mac's
own disk, a disk image or a network volume: only a volume the disk tool says is external and ejectable.

Never mid-sync: while The Crate is copying to a USB, writing its decks' libraries, checking, backing up or rebuilding
one (busy()), the eject waits, and only goes once all of it has been quiet for a while (SETTLE: a sync's last copy and
the libraries' update after rekordbox quits start up to a minute later). It runs on its own (`ejectall.py run DIR`),
so a page restart never stops it halfway; .eject-all.json says how it's going (status(): the page's ejectAll).

Not a Time Machine backup disk either (its APFS Backup role, or a backup disk tmutil names), nor any volume on the
same physical drive as one or as the startup disk (an eject takes the whole drive): those are left alone. When Time
Machine can't be checked (tmutil or the APFS list fails or times out: a backup drive asleep), no APFS or Mac OS
Extended volume is ejected, nor any on its drive: its row says so, with Try again. A stick is safe to unplug only once
every volume on its drive is gone.

rekordbox: a stick it has files open on (lsof) is never ejected from under it. The page asks first; "Quit and eject"
quits rekordbox the way its own Quit does (it saves), never a forced kill, then waits until it has gone and let go of
the stick. If it doesn't quit (asking to save), sticks it holds stay plugged in and the page says which.
Nothing here writes to a USB or to a decks' library: it only ejects. Each eject is a line in usb.log.

One at a time: .eject-all.lock is held for the whole run (start() takes it, the run carries it), so two presses, two
tabs or a page restart never start a second one. Once it is ejecting (phase "ejecting" in .eject-all.json, written
before it looks at what's busy), usb.sh and backup.py look (ejecting()) after marking their own work, and leave that
USB alone; it looks again before each stick, and goes back to waiting when anything started meanwhile. Long work
that comes back to a USB in turns (a backup's songs going up, its MP3s) stops at its next turn once an eject is on
its way (pending()) and carries on at the next plug-in."""
import fcntl
import json
import os
import plistlib
import re
import struct
import subprocess
import sys
import time
from xml.parsers.expat import ExpatError

import decklock
import usbroles

STATE = ".eject-all.json"
LOCK = ".eject-all.lock"
DUE = ".decks-due"  # (app.dj_run: a decks' update is on its way after an edit's quiet minute, or just started: its pid)
TOOL = "/usr/sbin/diskutil"
LSOF = "/usr/sbin/lsof"
RB = "rekordbox"
RB_ID = "com.pioneerdj.rekordboxdj"
SETTLE = float(os.environ.get("CRATE_EJECT_SETTLE") or 75)  # seconds of quiet after work was seen, before ejecting
STEP = float(os.environ.get("CRATE_EJECT_STEP") or 5)  # seconds between looks while waiting
QUIT_WAIT = 120  # seconds rekordbox gets to quit and let go of the sticks
LONGEST = 6 * 3600  # waiting longer than this for The Crate's own work: given up, nothing ejected
SHOW = 600  # seconds the page shows how it went
MARGIN = 3600  # (on top of every wait it has: a run older than that, not done, has stopped. _stale)
AGAIN_WAIT = 300  # seconds the sync's last copy (.usb-again) counts as going with no copy running

PIDS = {".running": "the sync", ".usb-copy": "the copy", ".rebuilding": "the rebuild"}
LOCKS = {".dj.lock": "the decks' update", ".health.lock": "the USB check", ".usb-mp3.lock": "the MP3 copy",
         ".backup.lock": "the backup"}


def _run(cmd, timeout=60, err=False):
    """(exit code, output) of a command; 127 when it couldn't run. The one door to the disk tool, lsof, pgrep and
    osascript (tests replace it). err: its error output too (osascript says why it couldn't)."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout + (r.stderr if err else b"")
    except (OSError, subprocess.TimeoutExpired):
        return 127, b""


def _plist(path):
    """The disk tool's info for the volume at PATH, or None (a network share, or gone)."""
    code, out = _run([TOOL, "info", "-plist", path], 20)
    try:
        return plistlib.loads(out) if code == 0 and out else None
    except (ValueError, ExpatError):
        return None


def _answer(code, out):
    """The plist a command printed, or None when it couldn't say (it failed, timed out, or printed no plist)."""
    try:
        d = plistlib.loads(out) if code == 0 and out else None
    except (ValueError, ExpatError):
        return None
    return d if isinstance(d, dict) else None


def _whole(dev):
    """The whole disk a disk or volume is on ("disk4s2" -> "disk4"), else ""."""
    m = re.match(r"disk\d+", dev if isinstance(dev, str) else "")
    return m.group(0) if m else ""


def drives_of(d, apfs=None):
    """The physical drives (whole disks such as "disk4") the volume with the disk tool's info D lives on: for an APFS
    volume, its container's physical stores (APFS: {container: drives}, time_machine()), else the disk it is a part
    of. Ejecting any volume takes its whole drive with it, every other volume on it too."""
    apfs = apfs or {}
    got = {_whole(x.get("APFSPhysicalStore")) for x in d.get("APFSPhysicalStores") or [] if isinstance(x, dict)}
    for k in ("ParentWholeDisk", "DeviceIdentifier", "APFSContainerReference"):
        w = _whole(d.get(k))
        if w:
            got |= apfs.get(w) or {w}
    return got - {""}


def mac_fs(d):
    """A volume that could be a Time Machine backup disk: APFS or Mac OS Extended, or one the disk tool doesn't name."""
    fs = str(d.get("FilesystemType") or "").lower()
    return not fs or fs.startswith(("apfs", "hfs")) or bool(d.get("APFSContainerReference") or d.get("APFSPhysicalStores"))


def time_machine(vols=()):
    """What must never be ejected, Time Machine's above all: {"mounts": its backup disks' mount points (tmutil, real
    paths), "devs": every APFS volume whose role is Backup (the disk tool's APFS list, mounted or not), "apfs":
    {APFS container: the physical drives it is on}, "drives": the physical drives a backup disk or the startup disk
    is on, "info": the disk tool's info for each of VOLS ([(name, path)]: what's plugged in), asked once,
    "failed": tmutil or the APFS list couldn't say (a backup drive asleep, a network one out of reach), "unsure":
    then the drives of every APFS or Mac OS Extended volume plugged in, any of which could be the backup disk}."""
    t = _answer(*_run(["/usr/bin/tmutil", "destinationinfo", "-X"], 20))
    a = _answer(*_run([TOOL, "apfs", "list", "-plist"], 30))
    failed = (t is None or not isinstance(t.get("Destinations", []), list)
              or a is None or not isinstance(a.get("Containers"), list))
    t, a = t or {}, a or {}
    mounts = {os.path.realpath(x["MountPoint"]) for x in t.get("Destinations") or []
              if isinstance(x, dict) and isinstance(x.get("MountPoint"), str)}
    apfs, devs, drives = {}, set(), set()
    for c in a.get("Containers") if isinstance(a.get("Containers"), list) else []:
        if not isinstance(c, dict):
            continue
        on = {_whole(x.get("DeviceIdentifier")) for x in c.get("PhysicalStores") or [] if isinstance(x, dict)}
        on = (on | {_whole(c.get("DesignatedPhysicalStore"))}) - {""}
        if _whole(c.get("ContainerReference")) and on:
            apfs[_whole(c.get("ContainerReference"))] = on
        for v in c.get("Volumes") or []:
            if isinstance(v, dict) and "Backup" in (v.get("Roles") or []):
                devs.add(v.get("DeviceIdentifier"))
                drives |= on  # (a Backup volume, even one not mounted: its whole drive stays)
    tm = {"mounts": mounts, "devs": devs - {None}, "apfs": apfs, "drives": drives, "info": {}, "failed": failed,
          "unsure": set()}
    root = _plist("/")
    if root:  # (the startup disk, an external one too: nothing on its drive is ejected)
        drives |= drives_of(root, apfs)
    for _, p in vols:
        i = tm["info"][p] = _plist(p)
        if i and (i.get("MountPoint") == "/" or backup_disk(p, i, tm)):
            drives |= drives_of(i, apfs)
        if i and failed and mac_fs(i):  # (couldn't check: it, and every volume on its drive, stays plugged in)
            tm["unsure"] |= drives_of(i, apfs)
    return tm


def backup_disk(path, d, tm=None):
    """A Time Machine backup disk: its APFS role is Backup, tmutil names it, or it holds an older Mac's backups."""
    tm = tm or {}
    return (d.get("DeviceIdentifier") in tm.get("devs", ()) or os.path.realpath(path) in tm.get("mounts", ())
            or os.path.isdir(os.path.join(path, "Backups.backupdb")))


def _kind(path, tm):
    """"stick": a USB stick or removable drive to eject. "unsure": one, but Time Machine couldn't be checked and it
    could be its backup disk or share its drive (it stays plugged in). "": anything else."""
    info = tm.get("info") or {}
    d = info[path] if path in info else _plist(path)
    if not d or d.get("Internal") or d.get("BusProtocol") == "Disk Image" or d.get("MountPoint") == "/":
        return ""
    if backup_disk(path, d, tm) or drives_of(d, tm.get("apfs")) & tm.get("drives", set()):
        return ""
    if not (d.get("Ejectable") or d.get("Removable") or d.get("RemovableMedia")
            or d.get("RemovableMediaOrExternalDevice") or d.get("BusProtocol") == "USB"):
        return ""
    if tm.get("failed") and (mac_fs(d) or drives_of(d, tm.get("apfs")) & tm.get("unsure", set())):
        return "unsure"
    return "stick"


def removable(path, tm=None):
    """A USB stick or removable drive: external, ejectable, and not a disk image, the Mac's own disk or a Time Machine
    backup disk (TM: time_machine(); none given: asked here). Nor any volume on the same physical drive as one of
    those: an eject takes the whole drive (a split SSD's "Music" never goes while its other half is a Time Machine
    backup). When Time Machine couldn't be checked, no APFS or Mac OS Extended volume, nor any on its drive."""
    if tm is None:  # (with everything plugged in beside it: one of them could be on its drive)
        vols = usbroles.plugged()
        tm = time_machine(vols + [(os.path.basename(path), path)] * (path not in {p for _, p in vols}))
    return _kind(path, tm) == "stick"


def _look(vol=None):
    """(sticks to eject, sticks kept because Time Machine couldn't be checked, {path: the other volumes plugged in on
    its physical drive}), each [(name, path)] in the order they're plugged in."""
    vols = usbroles.plugged(vol)
    tm = time_machine(vols)
    found, kept, near = [], [], {}
    drv = {p: drives_of(tm["info"][p], tm["apfs"]) if tm["info"].get(p) else set() for _, p in vols}
    for n, p in vols:
        k = _kind(p, tm)
        (found if k == "stick" else kept if k == "unsure" else []).append((n, p))
        near[p] = [(n2, p2) for n2, p2 in vols if p2 != p and drv[p] & drv[p2]]
    return found, kept, near


def look(vol=None):
    """([(name, path)] of every USB stick or removable drive plugged in now, [(name, path)] of those kept plugged in
    because Time Machine couldn't be checked)."""
    return _look(vol)[:2]


def sticks(vol=None):
    """[(name, path)] of every USB stick or removable drive plugged in now (to eject)."""
    return _look(vol)[0]


def holders(path):
    """[(pid, app)] with files open on the volume at PATH (lsof on its mount point: the whole volume), not this one."""
    code, out = _run([LSOF, "-w", "+c", "0", "-Fpc", "--", path], 30)
    got, pid = [], None
    for line in out.decode("utf-8", "replace").splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c") and pid and pid != str(os.getpid()):
            if (pid, line[1:]) not in got:
                got.append((pid, line[1:]))
    return got


def rb_app(name):
    """rekordbox itself (lsof's command name), never a helper of its own such as rekordboxAgent."""
    return name == RB


def rb_open():
    return _run(["/usr/bin/pgrep", "-x", RB], 10)[0] == 0


def rb_holds(found):
    """The names of the sticks in FOUND ([(name, path)]) rekordbox has files open on."""
    return [n for n, p in found if any(rb_app(a) for _, a in holders(p))]


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def _first(path):
    try:
        with open(path) as f:
            return (f.read().split() or [""])[0]
    except OSError:
        return ""


def _taken(path):
    """Someone holds the lock file at PATH (shared or exclusive). A missing file is no one's. Only looked at, never
    taken, even for a moment: a run that tries its lock once (usb_mp3.py, the USB check) never finds it held by
    this look and gives up for nothing. (macOS: F_GETLK sees every flock, this process's own too.)"""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        if sys.platform == "darwin":
            try:
                got = fcntl.fcntl(fd, fcntl.F_GETLK, struct.pack("qqihh", 0, 0, 0, fcntl.F_WRLCK, 0))
                return struct.unpack("qqihh", got)[3] != fcntl.F_UNLCK
            except OSError:
                pass
        try:  # (elsewhere flock and F_GETLK don't see each other: a try at it, let go at once)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except OSError:
            return True
    finally:
        os.close(fd)


def _due(dir):
    """A decks' update is on its way (an edit's quiet minute is running, app.dj_run) or has just started."""
    p = os.path.join(dir, DUE)
    try:
        if time.time() - os.path.getmtime(p) > 3600:  # (left by an app that stopped, its pid used again since)
            return False
    except OSError:
        return False
    return _alive(_first(p) or "x")


_lone = {}  # (each .usb-again, by its time: when busy() first saw it with no copy running)


def busy(dir, skip=()):
    """What The Crate is doing to a USB right now ("the copy", "the sync"...), else "". Ejecting waits for it.
    skip: lock files this run holds itself."""
    for name, what in PIDS.items():
        if _alive(_first(os.path.join(dir, name)) or "x"):
            return what
    try:  # (the sync's last copy, about to go on: app.usb_follow starts it within a minute. One still here
        made = os.stat(os.path.join(dir, ".usb-again")).st_mtime_ns  # minutes after no copy runs is stale)
    except OSError:
        made = None
    if made is not None and time.time() - _lone.setdefault((dir, made), time.time()) < AGAIN_WAIT:
        return "the copy"
    if _due(dir):
        return "the decks' update"
    for name, what in LOCKS.items():  # (a backup's songs going up hold .backup.lock only while they move: between
        if name not in skip and _taken(os.path.join(dir, name)):  # turns they wait unheld, and stop for an eject)
            return what
    return ""


def _save(dir, s):
    p = os.path.join(dir, STATE)
    with open(p + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(p + ".tmp", p)


def load(dir):
    try:
        with open(os.path.join(dir, STATE)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _stale(dir, s):
    """A run that isn't done has stopped: nothing holds .eject-all.lock (the Mac restarted, it crashed; a pid used
    again since never counts), or it began longer ago than every wait it has put together."""
    longest = QUIT_WAIT + LONGEST + decklock.WAIT + MARGIN
    return not _taken(os.path.join(dir, LOCK)) or time.time() - float(s.get("at") or 0) > longest


def status(dir):
    """For the page: {"phase": "waiting"|"quitting"|"ejecting"|"done", "said", "sticks": [{"name", "state", "said"}],
    "again"} while it runs and for a few minutes after; else None. A run that stopped without finishing is done."""
    s = load(dir)
    if not s:
        return None
    if s.get("phase") != "done" and _stale(dir, s):  # (stopped halfway: the Mac restarted)
        s = {**s, "phase": "done", "said": "Eject all USBs stopped before it finished. Try again.", "again": True}
    if s["phase"] == "done" and time.time() - float(s.get("at") or 0) > SHOW:
        return None
    return {k: s.get(k) for k in ("phase", "said", "sticks", "again")}


def running(dir):
    s = load(dir)
    return bool(s) and s.get("phase") != "done" and not _stale(dir, s)


def _going(dir, phases, name):
    s = load(dir)
    if s.get("phase") not in phases or _stale(dir, s):
        return False
    return name is None or any(r.get("name") == name and r.get("state") in ("waiting", "ejecting")
                               for r in s.get("sticks") or [])


def ejecting(dir, name=None):
    """Eject all USBs is ejecting now (NAME: that USB is one it is ejecting, by its name): nothing new starts on it.
    usb.sh and backup.py ask after marking their own work, the way the eject marks itself before it looks (busy())."""
    return _going(dir, ("ejecting",), name)


def pending(dir, name=None):
    """Eject all USBs is on its way for that USB (NAME), waiting included: long work that comes back to it in turns
    (a backup's songs going up, the USB's MP3s) stops at its next turn and carries on at the next plug-in, so the
    eject never waits hours for it. A run that stopped (_stale) is no one's."""
    return _going(dir, ("waiting", "quitting", "ejecting"), name)


def _lock(dir):
    """.eject-all.lock taken (an open file, kept): None when another run has it."""
    fd = os.open(os.path.join(dir, LOCK), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        return None


UNSURE = 'Couldn\'t check for your Time Machine disk, so "{}" stayed plugged in'


def _rows(found, kept=()):
    """The page's row for each stick: FOUND on its way out, KEPT plugged in (Time Machine couldn't be checked)."""
    return ([{"name": n, "state": "waiting", "said": f'Ejecting "{n}"…'} for n, _ in found]
            + [{"name": n, "state": "left", "said": UNSURE.format(n)} for n, _ in kept])


def start(dir, found, quit_rb=False, settle=False, kept=()):
    """Starts the eject on its own (survives a page restart) for the sticks FOUND now; the page sees it at once.
    settle: work was just started (the decks' update after an edit), so it waits its full quiet time. KEPT: sticks
    that stay plugged in because Time Machine couldn't be checked (look()). None when one is going already (two
    presses at once start one)."""
    fd = _lock(dir)
    if fd is None:
        return None
    try:  # (the state first: the run takes it from there, and nothing here writes it after the run began)
        _save(dir, {"pid": None, "phase": "waiting", "said": "", "at": time.time(), "sticks": _rows(found, kept)})
        with open(os.path.join(dir, "usb.log"), "a") as err:  # (anything it couldn't say itself lands in usb.log)
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run", dir, "--lock", str(fd)]
                                 + (["--quit-rekordbox"] if quit_rb else []) + (["--settle"] if settle else []),
                                 pass_fds=(fd,), start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=err)
        return p.pid
    finally:
        os.close(fd)  # (the run holds the very same lock from here on: it ends with it)


def _log(dir, text):
    with open(os.path.join(dir, "usb.log"), "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M')}  {text}\n")


def _apps(hold):
    names = []
    for _, a in hold:
        a = "rekordbox" if rb_app(a) else a
        if a not in names:
            names.append(a)
    return " and ".join(names[:2]) + (" and others" if len(names) > 2 else "")


NOT_ALLOWED = "The Crate isn't allowed to quit rekordbox. Quit it, then press Try again."


def _quit_rekordbox(dir, s, found):
    """rekordbox's own Quit (it saves first), then waiting until it has gone and let go of every stick. "" when it
    quit, else what to say: it didn't (it may be asking to save), or the Mac doesn't let The Crate ask it to (System
    Settings > Privacy & Security > Automation: error -1743, no waiting for it then). It is never forced."""
    s.update(phase="quitting", said="Quitting rekordbox…")
    _save(dir, s)
    code, out = _run(["/usr/bin/osascript", "-e", f'tell application id "{RB_ID}" to quit'], 30, err=True)
    why = out.decode("utf-8", "replace").lower()
    if code not in (0, 127) and ("-1743" in why or "not allowed" in why or "not authorized" in why):
        _log(dir, "Eject all USBs: The Crate isn't allowed to quit rekordbox, so the USBs it uses stay plugged in")
        return NOT_ALLOWED
    until = time.time() + QUIT_WAIT  # (any other answer, timed out too: it may still be quitting)
    while time.time() < until:
        if not rb_open() and not rb_holds(found):
            _log(dir, "Eject all USBs: rekordbox quit")
            return ""
        time.sleep(STEP)
    _log(dir, "Eject all USBs: rekordbox didn't quit, so the USBs it uses stay plugged in")
    return "rekordbox didn't quit. It may be asking you to save."


def _wait(dir, s, seen, until):
    """Until The Crate's own work on USBs has been quiet for SETTLE seconds (a moment when nothing was seen at all).
    False when it is still busy at UNTIL."""
    quiet = None
    while True:
        what = busy(dir)
        now = time.time()
        if what:
            seen, quiet = True, None
            s.update(phase="waiting", said=f"Ejecting once {what} is done")
            _save(dir, s)
            if now > until:
                return False
        else:
            quiet = quiet or now
            if now - quiet >= (SETTLE if seen else min(STEP, SETTLE)):
                return True
        time.sleep(STEP)


MINE = (".dj.lock",)  # (held by the run itself while it ejects: never counted as busy)


def _gone(row, near):
    """ROW's volume is off the Mac: safe to unplug only once every other volume on its physical drive (NEAR) is gone
    too (one eject can unmount one and fail on the other, still in use), else the plain reason and Try again."""
    name = row["name"]
    still = [(n, p) for n, p in near if os.path.isdir(p)]
    if not still:
        row.update(state="ejected", said=f'"{name}" ejected: safe to unplug')
        return
    n, p = still[0]
    who = _apps(holders(p))
    row.update(state="busy", said=f'"{name}" isn\'t safe to unplug yet: "{n}" on the same drive is '
               + (f"in use by {who}. Close it and try again." if who else "still plugged in. Try again."))


def _eject(dir, s, row, path, left_by_rb, near=()):
    """One stick: left alone when rekordbox uses it, else writes flushed and the disk tool's plain eject. NEAR: the
    other volumes on its physical drive (_look())."""
    name = row["name"]
    if not os.path.isdir(path):  # (went with another volume on the same drive, or pulled out just now)
        _gone(row, near)
        _save(dir, s)
        return
    hold = holders(path)
    if name in left_by_rb or any(rb_app(a) for _, a in hold):
        row.update(state="left", said=f'"{name}" left plugged in: rekordbox is using it')
        _log(dir, f'USB "{name}": not ejected, rekordbox is using it')
        _save(dir, s)
        return
    row.update(state="ejecting")
    _save(dir, s)
    try:  # (asked before it goes: a USB you keep up to date says so in usb.log, as usb.sh does)
        kept = usbroles.which(dir, path)[1] == "keep"
    except (OSError, ValueError):
        kept = False
    os.sync()  # (every write still on its way reaches the stick first)
    code, _ = _run([TOOL, "eject", path], 120)
    if code == 0:
        _gone(row, near)
        _log(dir, f'USB "{name}" (kept up to date): ejected' if kept else f'ejected "{name}"')
    else:
        hold = holders(path)
        who = _apps(hold)
        row.update(state="busy", said=f'"{name}" is in use by {who}. Close it and try again.' if who
                   else f'"{name}" couldn\'t be ejected. Try again.')
        _log(dir, f'USB "{name}": not ejected, ' + (f"{who} is using it" if who else "the Mac said it's busy"))
    _save(dir, s)


def _left(rows):
    """The sticks it never got to (it gave up waiting) say so."""
    for r, _ in rows or []:
        if r["state"] == "waiting":
            r.update(state="busy", said=f'"{r["name"]}" wasn\'t ejected')


def _unsure(dir, kept):
    for n, _ in kept:
        _log(dir, f'USB "{n}": not ejected, couldn\'t check for your Time Machine disk')


def _all(dir, quit_rb, settle):
    s = load(dir)
    found, kept, near = _look()
    if s.get("phase") != "waiting" or s.get("pid"):  # (not the state start() just wrote: run on its own)
        s["sticks"] = _rows(found, kept)
    s.update(pid=os.getpid(), phase="waiting", said="", at=time.time(), again=False)
    _save(dir, s)
    if not found:  # (nothing to eject: none plugged in, or each one stays plugged in and its row says why)
        _unsure(dir, kept)
        s.update(phase="done", sticks=_rows([], kept), said="" if kept else "No USB plugged in.", again=bool(kept),
                 at=time.time())
        _save(dir, s)
        return 0
    left_by_rb, seen, said = set(), settle, ""
    if quit_rb and rb_open():
        held = rb_holds(found)
        said = _quit_rekordbox(dir, s, found)
        if said:  # (it didn't quit, or isn't allowed to be asked: the sticks it uses stay, and Try again)
            left_by_rb = set(held)
        seen = True  # (the decks' libraries catch up once rekordbox has gone: app.rekordbox_closes)
    until, rows, code = time.time() + LONGEST, None, 0
    while True:  # (back to waiting whenever something started on a USB while it was about to eject)
        if not _wait(dir, s, seen, until):
            some = rows and any(r["state"] != "waiting" and r["name"] not in {n for n, _ in kept} for r, _ in rows)
            _left(rows)
            s.update(phase="done", again=True, said="Still busy with your USBs after hours, so "
                     + ("the rest weren't ejected." if some else "nothing was ejected."))
            code = 1
            break
        try:  # (no new deck run starts on a stick while it's ejected: they wait for this, decklock.py)
            left = until - time.time()
            lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, wait=max(1.0, min(decklock.WAIT, left)),
                                    what="" if left > decklock.WAIT else "Eject all USBs")  # (said once: the last try)
        except decklock.Busy:
            if time.time() < until:
                seen = True
                continue
            _left(rows)
            s.update(phase="done", said="The decks' update is still going. Try again in a minute.", again=True)
            code = 1
            break
        what = ""
        try:
            if rows is None:  # (as they are now: one pulled out while it waited is left out)
                found, kept, near = _look()
                rows = list(zip(_rows(found, kept), [p for _, p in found + kept]))
                s["sticks"] = [r for r, _ in rows]
                _unsure(dir, kept)
            s.update(phase="ejecting", said=said)
            _save(dir, s)  # (marked first, then looked: work that starts from here on sees it and leaves the USB alone)
            for row, path in rows:
                if row["state"] != "waiting":
                    continue
                what = busy(dir, MINE)  # (again before each one: a copy or backup that started meanwhile goes first)
                if what:
                    break
                _eject(dir, s, row, path, left_by_rb, near.get(path, ()))
            if what:
                s.update(phase="waiting", said=f"Ejecting once {what} is done")
                _save(dir, s)
        finally:
            decklock.release(lock)
        if not what:
            for row, path in rows:  # (one that went before the rest of its drive: safe once the rest went after it)
                if row["state"] == "busy" and not os.path.isdir(path):
                    _gone(row, near.get(path, ()))
            # (any stick still in has Try again, one rekordbox took while it waited too: Try again asks it to quit)
            again = any(r["state"] in ("busy", "left") for r, _ in rows) or bool(kept)
            s.update(phase="done", said=said or ("" if rows else "No USB plugged in."), again=again)
            break
        seen = True
    s["at"] = time.time()
    _save(dir, s)
    return code


def run(dir, quit_rb=False, settle=False, fd=None):
    """The eject itself (`ejectall.py run DIR`), holding .eject-all.lock throughout: FD, the one start() took, or its
    own. Returns 1 when another run has it (nothing is changed)."""
    if fd is None:
        fd = _lock(dir)
        if fd is None:
            _log(dir, "Eject all USBs: already going")
            return 1
    try:
        return _all(dir, quit_rb, settle)
    finally:
        os.close(fd)


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "run":
        fd = int(a[a.index("--lock") + 1]) if "--lock" in a else None
        sys.exit(run(a[1], "--quit-rekordbox" in a, "--settle" in a, fd))
    if len(a) in (2, 3) and a[0] == "ejecting":  # (usb.sh: 0 when that USB is being ejected, 2 when not; anything
        sys.exit(0 if ejecting(a[1], a[2] if len(a) == 3 else None) else 2)  # else, it couldn't say: usb.sh waits)
    sys.exit("usage: ejectall.py run DIR [--quit-rekordbox] [--settle] [--lock FD] | ejecting DIR [NAME]")
