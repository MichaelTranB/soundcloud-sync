"""Eject all USBs (the Mac page's button): every USB stick or removable drive plugged in now is ejected, one by one,
the way usb.sh ejects (writes flushed first, then the disk tool's plain eject, never a forced one). Never the Mac's
own disk, a disk image or a network volume: only a volume the disk tool says is external and ejectable.

Never mid-sync: while The Crate is copying to a USB, writing its decks' libraries, checking, backing up or rebuilding
one (busy()), the eject waits, and only goes once all of it has been quiet for a while (SETTLE: a sync's last copy and
the libraries' update after rekordbox quits start up to a minute later). It runs on its own (`ejectall.py run DIR`),
so a page restart never stops it halfway; .eject-all.json says how it's going (status(): the page's ejectAll).

rekordbox: a stick it has files open on (lsof) is never ejected from under it. The page asks first; "Quit and eject"
quits rekordbox the way its own Quit does (it saves), never a forced kill, then waits until it has gone and let go of
the stick. If it doesn't quit (asking to save), sticks it holds stay plugged in and the page says which.
Nothing here writes to a USB or to a decks' library: it only ejects. Each eject is a line in usb.log."""
import fcntl
import json
import os
import plistlib
import subprocess
import sys
import time
from xml.parsers.expat import ExpatError

import decklock
import usbroles

STATE = ".eject-all.json"
TOOL = "/usr/sbin/diskutil"
LSOF = "/usr/sbin/lsof"
RB = "rekordbox"
RB_ID = "com.pioneerdj.rekordboxdj"
SETTLE = float(os.environ.get("CRATE_EJECT_SETTLE") or 75)  # seconds of quiet after work was seen, before ejecting
STEP = float(os.environ.get("CRATE_EJECT_STEP") or 5)  # seconds between looks while waiting
QUIT_WAIT = 120  # seconds rekordbox gets to quit and let go of the sticks
LONGEST = 6 * 3600  # waiting longer than this for The Crate's own work: given up, nothing ejected
SHOW = 600  # seconds the page shows how it went

PIDS = {".running": "the sync", ".usb-copy": "the copy", ".rebuilding": "the rebuild"}
LOCKS = {".dj.lock": "the decks' update", ".health.lock": "the USB check", ".usb-mp3.lock": "the MP3 copy",
         ".backup.lock": "the backup"}


def _run(cmd, timeout=60):
    """(exit code, output) of a command; 127 when it couldn't run. The one door to the disk tool, lsof, pgrep and
    osascript (tests replace it)."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 127, b""


def _plist(path):
    """The disk tool's info for the volume at PATH, or None (a network share, or gone)."""
    code, out = _run([TOOL, "info", "-plist", path], 20)
    try:
        return plistlib.loads(out) if code == 0 and out else None
    except (ValueError, ExpatError):
        return None


def removable(path):
    """A USB stick or removable drive: external, ejectable, and not a disk image or the Mac's own disk."""
    d = _plist(path)
    if not d or d.get("Internal") or d.get("BusProtocol") == "Disk Image" or d.get("MountPoint") == "/":
        return False
    return bool(d.get("Ejectable") or d.get("Removable") or d.get("RemovableMedia")
                or d.get("RemovableMediaOrExternalDevice") or d.get("BusProtocol") == "USB")


def sticks(vol=None):
    """[(name, path)] of every USB stick or removable drive plugged in now."""
    return [(n, p) for n, p in usbroles.plugged(vol) if removable(p)]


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
    return name.lower().startswith(RB)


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
    """Someone holds the lock file at PATH (shared or exclusive). A missing file is no one's."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def busy(dir):
    """What The Crate is doing to a USB right now ("the copy", "the sync"...), else "". Ejecting waits for it."""
    for name, what in PIDS.items():
        if _alive(_first(os.path.join(dir, name)) or "x"):
            return what
    if os.path.exists(os.path.join(dir, ".usb-again")):  # (the sync's last copy, about to go on)
        return "the copy"
    for name, what in LOCKS.items():
        if _taken(os.path.join(dir, name)):
            return what
    try:
        songs = [n for n in os.listdir(dir) if n.startswith(".backup-songs-")]
    except OSError:
        songs = []
    if any(_alive(_first(os.path.join(dir, n)).split("\t")[0] or "x") for n in songs):
        return "the backup"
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


def status(dir):
    """For the page: {"phase": "waiting"|"quitting"|"ejecting"|"done", "said", "sticks": [{"name", "state", "said"}],
    "again"} while it runs and for a few minutes after; else None. A run that stopped without finishing is done."""
    s = load(dir)
    if not s:
        return None
    if s.get("phase") != "done" and not _alive(s.get("pid") or "x"):  # (stopped halfway: the Mac restarted)
        s = {**s, "phase": "done", "said": "Eject all USBs stopped before it finished. Try again.", "again": True}
    if s["phase"] == "done" and time.time() - float(s.get("at") or 0) > SHOW:
        return None
    return {k: s.get(k) for k in ("phase", "said", "sticks", "again")}


def running(dir):
    s = load(dir)
    return bool(s) and s.get("phase") != "done" and _alive(s.get("pid") or "x")


def start(dir, found, quit_rb=False):
    """Starts the eject on its own (survives a page restart) for the sticks FOUND now; the page sees it at once."""
    with open(os.path.join(dir, "usb.log"), "a") as err:  # (anything it couldn't say itself lands in usb.log)
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run", dir] + (["--quit-rekordbox"] if quit_rb else []),
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
    _save(dir, {"pid": p.pid, "phase": "waiting", "said": "", "at": time.time(),
                "sticks": [{"name": n, "state": "waiting", "said": f'Ejecting "{n}"…'} for n, _ in found]})
    return p.pid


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


def _quit_rekordbox(dir, s, found):
    """rekordbox's own Quit (it saves first), then waiting until it has gone and let go of every stick. False when it
    didn't quit (it may be asking to save): it is never forced."""
    s.update(phase="quitting", said="Quitting rekordbox…")
    _save(dir, s)
    _run(["/usr/bin/osascript", "-e", f'tell application id "{RB_ID}" to quit'], 30)
    until = time.time() + QUIT_WAIT
    while time.time() < until:
        if not rb_open() and not rb_holds(found):
            _log(dir, "Eject all USBs: rekordbox quit")
            return True
        time.sleep(STEP)
    _log(dir, "Eject all USBs: rekordbox didn't quit, so the USBs it uses stay plugged in")
    return False


def _wait(dir, s, seen):
    """Until The Crate's own work on USBs has been quiet for SETTLE seconds (a moment when nothing was seen at all).
    False when it waited longer than LONGEST."""
    began, quiet = time.time(), None
    while True:
        what = busy(dir)
        now = time.time()
        if what:
            seen, quiet = True, None
            s.update(phase="waiting", said=f"Ejecting once {what} is done")
            _save(dir, s)
            if now - began > LONGEST:
                return False
        else:
            quiet = quiet or now
            if now - quiet >= (SETTLE if seen else min(STEP, SETTLE)):
                return True
        time.sleep(STEP)


def run(dir, quit_rb=False):
    s = load(dir)
    s.update(pid=os.getpid(), phase="waiting", said="", at=time.time(), again=False)
    found = sticks()
    left_by_rb, seen, said = set(), False, ""
    if quit_rb and rb_open():
        held = rb_holds(found)
        if not _quit_rekordbox(dir, s, found):
            left_by_rb = set(held)
            said = "rekordbox didn't quit. It may be asking you to save."
        seen = True  # (the decks' libraries catch up once rekordbox has gone: app.rekordbox_closes)
    if not _wait(dir, s, seen):
        s.update(phase="done", said="Still busy with your USBs after hours, so nothing was ejected.", at=time.time(),
                 again=True)
        _save(dir, s)
        return 1
    try:  # (no new deck run starts on a stick while it's ejected: they wait for this, decklock.py)
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, what="Eject all USBs")
    except decklock.Busy:
        s.update(phase="done", said="The decks' update is still going. Try again in a minute.", at=time.time(), again=True)
        _save(dir, s)
        return 1
    rows, again = [], False
    try:
        s.update(phase="ejecting", said=said)
        found = sticks()  # (as they are now: one pulled out while it waited is left out)
        for name, path in found:
            rows.append({"name": name, "state": "waiting", "said": f'Ejecting "{name}"…'})
        s["sticks"] = rows
        _save(dir, s)
        for row, (name, path) in zip(rows, found):
            if not os.path.isdir(path):  # (went with another volume on the same drive, or pulled out just now)
                row.update(state="ejected", said=f'"{name}" ejected: safe to unplug')
                _save(dir, s)
                continue
            hold = holders(path)
            if name in left_by_rb or any(rb_app(a) for _, a in hold):
                row.update(state="left", said=f'"{name}" left plugged in: rekordbox is using it')
                _log(dir, f'USB "{name}": not ejected, rekordbox is using it')
                _save(dir, s)
                continue
            row.update(state="ejecting")
            _save(dir, s)
            try:  # (asked before it goes: a USB you keep up to date says so in usb.log, as usb.sh does)
                kept = usbroles.which(dir, path)[1] == "keep"
            except (OSError, ValueError):
                kept = False
            os.sync()  # (every write still on its way reaches the stick first)
            code, _ = _run([TOOL, "eject", path], 120)
            if code == 0:
                row.update(state="ejected", said=f'"{name}" ejected: safe to unplug')
                _log(dir, f'USB "{name}" (kept up to date): ejected' if kept else f'ejected "{name}"')
            else:
                hold = holders(path)
                who = _apps(hold)
                again = True
                row.update(state="busy", said=f'"{name}" is in use by {who}. Close it and try again.' if who
                           else f'"{name}" couldn\'t be ejected. Try again.')
                _log(dir, f'USB "{name}": not ejected, ' + (f"{who} is using it" if who else "the Mac said it's busy"))
            _save(dir, s)
    finally:
        decklock.release(lock)
    if not rows:
        said = said or "No USB plugged in."
    s.update(phase="done", said=said, at=time.time(), again=again)
    _save(dir, s)
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "run":
        sys.exit(run(sys.argv[2], "--quit-rekordbox" in sys.argv[3:]))
    sys.exit("usage: ejectall.py run DIR [--quit-rekordbox]")
