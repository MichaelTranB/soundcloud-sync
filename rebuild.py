#!/usr/bin/env python3
"""Rebuild this USB: for a stick that keeps getting damaged songs (selfcheck.wear), the first remedy. Only ever on
his press of the one confirm button on the page, never by itself.

  check   Everything on it is made safe first, and nothing is erased:
          - a fresh backup of its deck data (backup.run), which must check out (its "ok");
          - every file on it is held on this Mac (HOLD/<its backups' name>/files) and its sha256 read back: a song
            this Mac's music folder has byte for byte as a clone of that file (APFS: no room taken, and a later change
            to the Mac's file doesn't touch it), anything else copied from the USB: songs not from the library,
            rekordbox's PIONEER, Engine Library, _Serato_ and anything else of his, its empty folders too. Only
            macOS's own indexes and its "._" sidecars are left out.
          Anything that can't be made safe (a file that can't be read, no room on this Mac, a DJ app open, a format
          that isn't exFAT or FAT32) is refused, saying exactly what, and nothing is changed. Else the page shows the
          one confirm button, naming the USB and its songs, and the disk it is (macOS's ids for it) is kept.
  go      Only from that confirm (the state "ready", or "starting" as the page leaves it, for that very disk), one
          at a time (.rebuild.lock), with the USB copy and the deck runs held off (.rebuilding, .backup.lock,
          .dj.lock): the check again, every file read afresh; the disk's ids read again right before the erase;
          only a removable drive (macOS: not Internal, and Removable or Ejectable) is erased, in the format it had
          (exFAT or FAT32) under its own volume name, so every deck knows it again; the disk that comes back (found
          by its device, not its name: macOS may mount it as "NAME 1") must be the same one, empty, with a new volume
          id: that proof is written to HOLD/going.json before anything goes back. Every file put back from what's
          held, each written through (F_FULLFSYNC) and its sha256 read back; then usb.sh, the plug-in copy and full
          check. A file that won't go back is said, and what's held is kept so nothing is lost.
          Cut short once the erase was due (a crash, the USB pulled, the Mac off, an erase macOS refused):
          HOLD/going.json says so, and nothing else writes to that USB meanwhile (usb_ask.ready, usb.sh). The next
          check or go never makes the plan again; it judges the stick afresh (resume): with the erase proven, the
          confirm puts everything back onto that same disk; with no proof, a stick just as it was made safe was never
          erased (going.json is cleared and he is told so), an empty one gets everything back only when its own ids
          (DiskUUID or USB serial) say it is that very disk, and one changed since gets a fresh backup and is never
          overwritten: only what it lacks goes back, and only once it was erased.
  A disk is the same only by an id both sides have (one only one side has never matches, and one neither has proves
  nothing): its DiskUUID, USB serial or volume id. A stick with none of them is never written by a resume on its own.
  What a check held for a rebuild he never confirmed goes to the Trash once stale (tidy: a week, or checked clean).
  The state for the page: rebuild.json {"stage", "usb", "songs", "why", "disk", "resume", "missing"}.

  rebuild.py check DIR USB SRC
  rebuild.py go DIR USB SRC

Standard library only."""
import contextlib, fcntl, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time, unicodedata, uuid
from xml.parsers.expat import ExpatError  # (a cut-off list from the disk tool: plistlib's own error for it)

import backup, decklock, macroom, selfcheck, usb_ask, usb_tidy, usbsafe

STATE = "rebuild.json"
MARK = ".rebuilding"
LOCK = ".rebuild.lock"
HOLD = usb_ask.REBUILD_HOLD  # (usb_ask.rebuilding reads it too)
GOING = usb_ask.REBUILD_GOING
DISKUTIL = "/usr/sbin/diskutil"
IOREG = "/usr/sbin/ioreg"  # (only read: the USB serial number)
TRASH = os.path.expanduser("~/.Trash")
HOLD_DAYS = 7
INDEXES = (".spotlight-v100", ".fseventsd", ".temporaryitems", ".documentrevisions-v100")  # macOS's own, made again
FORMATS = {"exfat": "ExFAT", "msdos": "MS-DOS FAT32"}
MOUNT_WAIT = 120
COPY_WAIT = 60
STALE = 120
DISK = ("DiskUUID", "Serial", "TotalSize", "MediaName")  # the disk itself: the same after an erase and a plug-in
VOLUME = DISK + ("DeviceIdentifier", "VolumeUUID")  # and the volume on it as it is plugged in now: new after an erase
OWN = ("DiskUUID", "Serial")  # the disk's own ids, kept through an erase (an MBR stick has no DiskUUID, and not every
STRONG = OWN + ("VolumeUUID",)  # stick says its serial); with the volume's: what can tell one stick from its twin
SYSTEM = (".trashes",)  # (with usb_ask.SYSTEM: a drive's own, not his)
CUT = "It was cut short. Everything on it is kept on this Mac: press Rebuild this USB again to put it all back."
PART = ".crate-part-"  # (a scratch file of the restore's own, made new beside the file it becomes)
BROKEN = ("its rebuild record on this Mac can't be read, so nothing is erased, planned or put back by itself: "
          "everything it had is kept on this Mac (in usb-rebuild)")


def RUN(cmd, **kw):
    """subprocess.run for the disk tool. A test that left out its stand-in is stopped here, before anything runs."""
    if "unittest" in sys.modules:
        raise RuntimeError("never run for real under a test: put a stand-in in rebuild.RUN")
    return subprocess.run(cmd, **kw)


class Refused(Exception):
    pass


def serial(whole):
    """The USB serial number of the stick that whole disk (disk9) is on, from the I/O registry (only read), or None:
    not every stick has one, and a disk image has none. Only the nearest USB device above it counts, never a hub's."""
    if not whole:
        return None
    try:
        r = RUN([IOREG, "-r", "-c", "IOUSBHostDevice", "-l", "-a"], capture_output=True, timeout=60)
        devs = plistlib.loads(r.stdout) if not r.returncode and r.stdout else []
    except (OSError, ValueError, ExpatError, subprocess.SubprocessError):
        return None

    def find(node, got):
        if not isinstance(node, dict):
            return None
        if "idVendor" in node or "USB Serial Number" in node:  # (a USB device: its own serial, or none)
            got = str(node.get("USB Serial Number") or node.get("kUSBSerialNumberString") or "").strip() or None
        if node.get("BSD Name") == whole:
            return got or ""
        for c in node.get("IORegistryEntryChildren") or ():
            hit = find(c, got)
            if hit is not None:
                return hit
        return None
    for d in devs if isinstance(devs, list) else ():
        hit = find(d, None)
        if hit is not None:
            return hit or None
    return None


def say(dir, **state):
    tmp = os.path.join(dir, STATE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(state | {"at": int(time.time())}, f)
    os.replace(tmp, os.path.join(dir, STATE))


def _state(dir):
    try:
        with open(os.path.join(dir, STATE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def alive(dir):
    """A rebuild (go) running now: its pid in .rebuilding."""
    try:
        with open(os.path.join(dir, MARK)) as f:
            os.kill(int(f.read().strip()), 0)
        return True
    except (OSError, ValueError):
        return False


def state(dir):
    """rebuild.json as the page reads it: a rebuild that stopped mid-way with nothing running says so."""
    st = _state(dir)
    if st.get("stage") in ("erasing", "restoring") and not alive(dir):
        return st | {"stage": "failed", "why": CUT}
    if st.get("stage") == "starting" and not alive(dir) and time.time() - (st.get("at") or 0) > STALE:
        return st | {"stage": "refused", "why": "it didn't start"}
    if st.get("stage") == "ready" and not st.get("token"):  # (readied before the update that gave each check its
        # token: its confirm can't go, so its Try again makes a new check, a cut-short rebuild's way back included)
        return st | {"stage": "refused", "why": "it was checked before The Crate was updated, so check it again"}
    if st.get("stage") == "securing" and not busy(dir):  # (its check or rebuild stopped before it was all safe)
        return st | {"stage": "refused", "why": "it stopped before everything on it was safe: nothing on it was changed"}
    return st


def busy(dir):
    """A check or rebuild holds .rebuild.lock now (alone)."""
    try:
        with open(os.path.join(dir, LOCK), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def every(top, skip=(), dirs=None):
    """Every file under top: {rel: (size, mtime_ns)}; skip: top-level names left out (any case); dirs: a list the
    folders under it are added to (empty ones too)."""
    out = {}
    for root, ds, names in os.walk(top, onerror=lambda e: (_ for _ in ()).throw(e)):
        if root == top:
            ds[:] = [d for d in ds if d.lower() not in skip]
        elif dirs is not None:
            dirs.append(os.path.relpath(root, top).replace(os.sep, "/"))
        for f in names:
            p = os.path.join(root, f)
            if root == top and f.lower() in skip or f.startswith("._") and usbsafe.junk(p):  # (macOS's sidecars)
                continue
            st = os.lstat(p)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            out[os.path.relpath(p, top).replace(os.sep, "/")] = (st.st_size, st.st_mtime_ns)
    return out


def info(usb):
    """The disk tool's word on the volume: its format (a personality), volume name, device, and the ids it is known
    by (VOLUME)."""
    try:  # (the disk tool hung, couldn't start, or said something that isn't its list: a plain refusal, never a crash)
        r = RUN([DISKUTIL, "info", "-plist", usb], capture_output=True, timeout=60)
        if r.returncode:
            raise Refused("macOS couldn't say how it is formatted")
        d = plistlib.loads(r.stdout)
        if not isinstance(d, dict):
            raise ValueError("not a dict")
    except subprocess.TimeoutExpired:
        raise Refused("macOS took too long to say what this USB is (unplug it and plug it in again)") from None
    except (OSError, ValueError, ExpatError, subprocess.SubprocessError):
        raise Refused("macOS couldn't say how it is formatted") from None
    kind = FORMATS.get((d.get("FilesystemType") or "").lower())
    if kind == "MS-DOS FAT32" and "32" not in (d.get("FilesystemName") or "FAT32"):
        kind = None
    if not kind:
        raise Refused(f"it is formatted {d.get('FilesystemName') or 'in a way'} The Crate doesn't rebuild "
                      "(only exFAT and FAT32)")
    dev = d.get("DeviceIdentifier") or ""
    ids = {k: d.get(k) for k in VOLUME if k != "Serial"} | {
        "Serial": serial(d.get("ParentWholeDisk") or re.sub(r"s\d+$", "", dev))}
    # (its media removable or ejectable, said of it outright: "RemovableMediaOrExternalDevice" is true of a fixed
    # external drive too, so it is never enough alone)
    removable = any(d.get(k) is True for k in ("Removable", "RemovableMedia", "Ejectable"))
    return {"format": kind, "volume": d.get("VolumeName") or os.path.basename(os.path.normpath(usb)),
            "device": d.get("DeviceIdentifier"), "disk": ids, "mount": d.get("MountPoint") or "",
            "external": d.get("Internal") is False and removable}


def same(a, b, keys, strong=STRONG):
    """The same disk by these ids: each the same on both (one only one side has never is), and at least one of
    `strong` there and the same on both (ids missing on both prove nothing). A disk macOS gives no size or device for
    is never the same."""
    a, b = a or {}, b or {}
    return bool(a.get("TotalSize") and a.get("DeviceIdentifier")) and all(a.get(k) == b.get(k) for k in keys) \
        and any(a.get(k) and a.get(k) == b.get(k) for k in strong)


def held_at(dir, plan):
    return os.path.join(dir, HOLD, plan["held"])


def _write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(p + ".tmp", p)


def going(dir):
    """The plan of a rebuild cut short once its erase was due (HOLD/going.json), or None; with "erased": the proof
    the erase went through (written once the stick came back empty with a new volume id), "after": its ids then, and
    "mounts": the names it came back mounted under ("NAME 1").
    One that is there but can't be read raises Refused (BROKEN): nothing is planned or erased again over it."""
    try:
        with open(os.path.join(dir, HOLD, GOING)) as f:
            g = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise Refused(BROKEN)
    try:
        with open(os.path.join(dir, HOLD, backup.safe(g["held"]), "plan.json")) as f:
            plan = json.load(f)
        return plan | {"erased": g.get("erased") is True, "after": g.get("disk") or {}, "was": str(g.get("was") or ""),
                       "mounts": [m for m in g.get("mounts") or () if isinstance(m, str)]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(BROKEN)


def trash(p):
    """p moved to the Trash (never deleted: it can still be taken back from there). Where it went, or None."""
    if not os.path.isdir(p):
        return None
    os.makedirs(TRASH, exist_ok=True)
    base = to = os.path.join(TRASH, f"The Crate USB hold {os.path.basename(p)} {time.strftime('%Y-%m-%d %H.%M.%S')}")
    n = 1
    while os.path.lexists(to):
        n += 1
        to = f"{base} {n}"
    shutil.move(p, to)
    return to


def let_go(dir, plan):
    """The rebuild is over without what's held being needed: going.json cleared, what's held to the Trash."""
    with contextlib.suppress(OSError):
        os.remove(os.path.join(dir, HOLD, GOING))
    with contextlib.suppress(OSError):
        trash(held_at(dir, plan))


def tidy(dir, now=None):
    """What a check held on this Mac for a rebuild he never confirmed goes to the Trash once it is clearly stale: a
    week old, or that USB was plugged in and its full check (health.json: every file read afresh off the stick) found
    it gig ready since. So what a finished rebuild put back stays held until then. Never while a check or rebuild
    runs, never what a rebuild cut short holds (going.json). Returns where they went."""
    now = now or time.time()
    top = os.path.join(dir, HOLD)
    if not os.path.isdir(top):
        return []
    with alone(dir) as got:
        if not got or alive(dir):
            return []
        cut = None
        if os.path.exists(os.path.join(top, GOING)):
            try:
                with open(os.path.join(top, GOING)) as f:
                    cut = backup.safe(json.load(f)["held"])
            except (OSError, ValueError, KeyError, TypeError):
                return []  # (can't tell which it holds: all of it stays)
        try:  # (the last full check's word on the USB it checked: gig ready, with its name and that stick's id)
            with open(os.path.join(dir, "health.json")) as f:
                h = json.load(f)
            g = h.get("gig") or {}
            ready = g.get("usb") if h.get("usb") and g.get("ready") is True else None
            checked = float(h.get("at") or 0) if (h.get("full") or {}).get(ready) == h.get("at") else 0  # (a full one)
            uid = h.get("uid") if isinstance(h.get("uid"), str) else ""
        except (OSError, ValueError, TypeError, AttributeError):
            checked, ready, uid = 0, None, ""
        out = []
        for name in sorted(os.listdir(top)):
            p = os.path.join(top, name)
            if name == cut or not os.path.isdir(p):
                continue
            plan = os.path.join(p, "plan.json")
            made = os.path.getmtime(plan if os.path.exists(plan) else p)
            names, its = {name}, None
            with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):
                with open(plan) as f:
                    pl = json.load(f)
                names |= {pl.get("shown"), pl.get("volume")}
                its = pl.get("id")
            # (a name is never proof: another stick of that name checked gig ready lets nothing of this one's go;
            # only that very stick, by its id, or the week)
            if now - made > HOLD_DAYS * 86400 or ready and ready in names and checked > made and its and uid == its:
                with contextlib.suppress(OSError):
                    out.append(trash(p))
        return out


def now_on(usb, plan):
    """What is on the stick now against what was made safe: "same" (every file as it was, byte for byte: it was
    never erased), "empty" (nothing of his on it), or "changed". Raises OSError when it can't be read."""
    here = every(usb, INDEXES)
    skip = SYSTEM + usb_ask.SYSTEM
    if not any(r.split("/")[0].lower() not in skip for r in here):
        return "empty"
    files = plan["files"]
    if set(here) != set(files) or any(here[r][0] != files[r][0] for r in here):
        return "changed"
    return "same" if all(sha(os.path.join(usb, r)) == files[r][2] for r in sorted(here)) else "changed"


def clone(a, b):
    """b becomes an APFS clone of a (cp -c: no room taken, and a later change to a leaves it be). False when this
    Mac's disk can't clone it."""
    os.makedirs(os.path.dirname(b), exist_ok=True)
    tmp = b + ".crate-part"
    with contextlib.suppress(OSError):
        os.remove(tmp)
    try:
        r = subprocess.run(["/bin/cp", "-c", a, tmp], capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        return False
    os.replace(tmp, b)
    return True


def secure(dir, usb, src):
    """The check (see the top), every file read afresh. Returns the plan: {"usb", "shown", "held", "volume",
    "format", "device", "disk", "key", "songs", "files": {rel: [size, mtime_ns, sha, mac path or ""]}, "dirs"}
    (held: the name its backups and what's held are kept under; volume: its own name, the one it is erased under).
    Raises Refused saying what couldn't be made safe."""
    shown = os.path.basename(os.path.normpath(usb))
    if not os.path.isdir(usb):
        raise Refused(f'"{shown}" isn\'t plugged in')
    open_ = sorted(usb_tidy.decks_open())
    if open_:
        raise Refused(f"{' and '.join(open_)} is open: close it first")
    disk = info(usb)
    if not disk["external"]:
        raise Refused("macOS doesn't say it is a removable drive (only a USB stick is rebuilt)")
    fail = []
    note = backup.run(dir, usb, src, fail=fail)
    if fail:
        raise Refused(f"its deck data couldn't be backed up ({fail[0]})")
    if note is not None and not note.get("ok"):
        raise Refused(f"the backup of its deck data didn't check out ({note.get('why') or 'damaged'})")
    dirs = []
    try:
        here = every(usb, INDEXES, dirs)
    except OSError as e:
        raise Refused(f"a folder on it can't be read ({e.filename or e})")
    if note is None and any(r.lower().startswith(tuple(p + "/" for _, p in backup.LIBS)) for r in here):
        raise Refused("its deck data couldn't be backed up")
    one = {}  # (two names the USB tells apart that this Mac's disk doesn't: held, one would overwrite the other)
    for rel in sorted(here):
        k = unicodedata.normalize("NFD", rel).casefold()
        if k in one:
            raise Refused(f'"{one[k]}" and "{rel}" on it would be one file on this Mac: rename one of them first')
        one[k] = rel
    held = backup.safe(backup.named(dir, usb))
    hold = os.path.join(dir, HOLD, held, "files")
    by_size = {}
    for rel, (size, _) in every(src).items() if os.path.isdir(src) else ():
        by_size.setdefault(size, []).append(os.path.join(src, rel))
    known, plan = {}, {}

    def mac_sha(p):
        if p not in known:
            try:
                known[p] = sha(p)
            except OSError:
                known[p] = ""
        return known[p]

    def whole(to, size, digest):
        try:
            return os.path.isfile(to) and os.path.getsize(to) == size and sha(to) == digest
        except OSError:
            return False
    for rel, (size, mtime) in sorted(here.items()):
        try:
            digest = sha(os.path.join(usb, rel))
        except OSError as e:
            raise Refused(f"{rel} on it can't be read ({e.strerror or e})")
        plan[rel] = [size, mtime, digest, next((p for p in by_size.get(size, []) if mac_sha(p) == digest), "")]
    keep = []
    for rel, (size, _, digest, mac) in plan.items():
        to = os.path.join(hold, rel)
        if whole(to, size, digest) or mac and clone(mac, to) and whole(to, size, digest):
            continue
        keep.append(rel)  # (only the USB has it, or this Mac's disk can't clone: copied from the USB)
    need = sum(plan[rel][0] for rel in keep)
    free = macroom.free(dir, need)  # (all of it still has to fit in what is free now: only the margin is macOS's word)
    if need and free - need < backup.RESERVE // 10:
        gb = (need + backup.RESERVE // 10 - free) / 1e9
        raise Refused(f"this Mac needs {gb:.1f} GB more free room to keep the {len(keep)} files only the USB has")
    for rel in keep:
        a, to = os.path.join(usb, rel), os.path.join(hold, rel)
        try:
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(a, to)
            if sha(to) != plan[rel][2]:
                raise Refused(f"{rel} didn't copy to this Mac whole")
        except OSError as e:
            if macroom.full(e):
                with contextlib.suppress(OSError):
                    os.remove(to)  # (half a file on a full disk only takes more room)
            raise Refused(f"{rel} couldn't be copied to this Mac ({e.strerror or e})")
    songs = sum(1 for r in plan if r.lower().endswith(usb_tidy.AUDIO))
    import usbroles
    # (id: the stick by its volume id, so only its own full check lets what's held go: tidy; mark: The Crate's id on
    # it, so a rebuild cut short still guards it after a rename in Finder: usb_ask.rebuilding)
    out = {"usb": usb, "shown": shown, "held": held, "key": selfcheck.key(dir, usb), "songs": songs, "files": plan,
           "dirs": dirs, "id": usbroles.info(usb)["id"], "mark": usb_ask.mark(usb)} | disk
    _write(os.path.join(dir, HOLD, held, "plan.json"), out)
    return out


@contextlib.contextmanager
def alone(dir):
    """True while this is the only check or rebuild running (.rebuild.lock, never waited on); else False."""
    with open(os.path.join(dir, LOCK), "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def resume(dir, usb, cut, src=None):
    """What his confirm may do after a rebuild was cut short, judged afresh from the stick (found by the device the
    plan names when it isn't mounted under its name). Returns (mode, d or why, where it is mounted):
    "all": every file goes back (it is empty, and the erase is proven on that very disk, or its own ids, DiskUUID or
    USB serial, say so); "missing": only the files it lacks, nothing on it overwritten (erased, that very disk, and
    something is on it: half put back, or put on it since); "kept": it was never erased (just as it was made
    safe, or changed since under the same volume id): nothing goes back and going.json is cleared; "refused".
    A stick changed since gets a fresh backup of its deck data first (src: the check's music folder)."""
    plug = (f'the rebuild of "{cut["shown"]}" was cut short and everything on it is kept on this Mac: plug that USB '
            "in to put it all back")
    at, d = usb, None
    with contextlib.suppress(Refused):
        if os.path.isdir(usb):
            d = info(usb)
        else:
            for dev in dict.fromkeys(x for x in (cut["after"].get("DeviceIdentifier"), cut.get("device")) if x):
                d = info(dev)
                at = d["mount"]
                if at and os.path.isdir(at):
                    break
                d = None
    if not d:
        return "refused", plug, usb
    if cut["erased"] and not (same(d["disk"], cut["after"], DISK + ("VolumeUUID",), STRONG)
                              or same(d["disk"], cut["after"], DISK, OWN)):
        return "refused", plug, at
    try:
        now = now_on(at, cut)
    except OSError as e:
        return "refused", f"it can't be read ({e.strerror or e}): everything it had is kept on this Mac", at
    if cut["erased"]:  # (that very disk: empty, all goes back; else what is on it now, restored or newer, stays)
        return ("all" if now == "empty" else "missing"), d, at
    never = "the rebuild stopped before the erase, so nothing on it was erased or changed"
    if now == "same":
        return "kept", never, at
    if now == "changed":
        if src is not None:
            fail = []
            note = backup.run(dir, at, src, fail=fail)
            if fail or note is not None and not note.get("ok"):
                return "refused", ("its deck data changed since and couldn't be backed up afresh "
                                   f"({(fail or [note.get('why') or 'damaged'])[0]}): everything it had is kept on "
                                   "this Mac"), at
        if same(d["disk"], cut["disk"], DISK + ("VolumeUUID",), ("VolumeUUID",)):
            return "kept", (f"{never} by the rebuild: what changed on it since stays as it is, and its deck data "
                            "was backed up afresh"), at
    if not same(d["disk"], cut["disk"], DISK, OWN):
        return "refused", (f'the rebuild of "{cut["shown"]}" was cut short and everything on it is kept on this Mac, '
                           "but nothing proves this USB is that very one (macOS gives it no id of its own), so nothing "
                           "is put on it by itself: plug in the USB that was being rebuilt, or use a new USB"), at
    return ("all" if now == "empty" else "missing"), d, at


def check(dir, usb, src):
    """Makes it all safe and readies the confirm button; nothing on the USB is changed. After a rebuild cut short,
    readies the confirm that only puts everything back (resume), onto that same disk."""
    shown = os.path.basename(os.path.normpath(usb))
    with alone(dir) as got:
        if not got:
            return None
        try:
            cut = going(dir)
        except Refused as e:
            say(dir, stage="refused", usb=shown, why=str(e))
            return None
        if cut:
            mode, d, _ = resume(dir, usb, cut, src)
            if mode == "kept":
                let_go(dir, cut)
            if mode in ("kept", "refused"):
                say(dir, stage="refused", usb=shown, why=d)
                return None
            say(dir, stage="ready", usb=shown, songs=cut["songs"], files=len(cut["files"]), disk=d["disk"], resume=True,
                missing=mode == "missing", token=uuid.uuid4().hex)
            return cut
        say(dir, stage="securing", usb=shown)
        try:
            plan = secure(dir, usb, src)
        except Refused as e:
            say(dir, stage="refused", usb=shown, why=str(e))
            return None
        # (token: this very plan's own; the confirm button carries it, so a press on a button shown for another
        # check, even of a same-named stick with as many songs, never starts this one: go())
        say(dir, stage="ready", usb=shown, songs=plan["songs"], files=len(plan["files"]), disk=plan["disk"],
            token=uuid.uuid4().hex)
        return plan


def erase(plan):
    """Erased in the format and under the volume name it had. Returns the disk tool's word on what came back once it
    is mounted again (found by its device: its "mount" may be "NAME 1"), and only once that is the same disk (its own
    ids, or with none the same device in this very run), empty, under a new volume id: the proof it was erased.
    Raises OSError otherwise; and before it, when the device id isn't that very disk and volume any more (the
    stick swapped while its files were looked over: macOS may give the id to another disk)."""
    try:
        now = info(plan["device"])
    except Refused as e:
        raise OSError(f"it couldn't be read again before the erase ({e}): nothing on it was erased")
    if not same(now["disk"], plan["disk"], VOLUME):
        raise OSError("another disk is plugged in now: check it again first")
    r = RUN([DISKUTIL, "eraseVolume", plan["format"], plan["volume"], plan["device"]], capture_output=True, timeout=900)
    if r.returncode:
        raise OSError(f"macOS couldn't erase it ({(r.stderr or b'').decode(errors='replace').strip()[-200:]})")
    for _ in range(MOUNT_WAIT):
        try:
            back = info(plan["device"])
        except Refused:
            back = None
        if back and back["mount"] and os.path.isdir(back["mount"]) and os.access(back["mount"], os.W_OK):
            break
        RUN([DISKUTIL, "mount", plan["device"]], capture_output=True, timeout=60)
        time.sleep(1)
    else:
        raise OSError("it didn't come back after the erase")
    strong = OWN if any(plan["disk"].get(k) for k in OWN) else ("DeviceIdentifier",)
    if not same(back["disk"], plan["disk"], DISK + ("DeviceIdentifier",), strong):
        raise OSError(f'another disk came up as "{plan["shown"]}" after the erase: nothing was put on it')
    vol = back["disk"].get("VolumeUUID")
    try:
        empty = now_on(back["mount"], plan) == "empty"
    except OSError:
        empty = False
    if not empty or vol and vol == plan["disk"].get("VolumeUUID"):
        raise OSError("macOS said it erased it, but it isn't empty under a new volume id: nothing was put on it")
    return back


def changed(usb, plan):
    """Why the erase can't go now that it was made safe: a file on it added, gone or changed (by its size or time)
    while it was being made safe, a folder added, or a DJ app opened meanwhile. None when nothing did."""
    open_ = sorted(usb_tidy.decks_open())
    if open_:
        return f"{' and '.join(open_)} is open: close it first"
    dirs = []
    try:
        here = every(usb, INDEXES, dirs)
    except OSError as e:
        return f"a folder on it can't be read ({e.filename or e})"
    files = plan["files"]
    if set(here) != set(files) or any(list(here[r]) != files[r][:2] for r in here) or \
            set(dirs) != set(plan.get("dirs") or ()):
        return "something on it changed while it was being made safe: nothing was erased: check it again"
    return None


def stopped(dir, plan, shown, why):
    """The erase didn't go through, or what came back isn't proven erased: nothing is put back. A stick just as it
    was made safe was never erased: going.json is cleared and he is told so. Else what's held stays for the confirm
    (check judges the stick afresh: resume)."""
    try:
        if os.path.isdir(plan["usb"]) and now_on(plan["usb"], plan) == "same":
            let_go(dir, plan)
            say(dir, stage="refused", usb=shown, why=f"{why}: nothing on it was erased or changed")
            return False, False
    except OSError:
        pass
    say(dir, stage="failed", usb=shown, why=f"{why}. {CUT}")
    return False, False


def put_back(dir, plan, missing=False, expect=None):
    """Every file back on the USB from what's held, each written to a scratch file of its own made new beside it
    (.crate-part-…: never a file of his), written through, its sha256 read back, then renamed into place; its folders
    too. Only onto the USB it started on: what is mounted there is first proven that very disk and volume (expect: the
    ids erase() or resume() proved it by), then a mark of this restore's own is put on it and the disk is asked again;
    that mark and its device are looked at before each file; once either is gone (unplugged, another disk in its
    place) nothing more is written and the rest is returned as not gone back (kept on this Mac).
    missing: only the files it lacks (nothing on it is overwritten). Returns those that wouldn't go: files, and
    folders ("name/") that couldn't be made again."""
    hold, usb = os.path.join(held_at(dir, plan), "files"), plan["usb"]
    every_one = sorted(plan["files"]) + [rel + "/" for rel in plan.get("dirs") or ()]
    mark = os.path.join(usb, f".crate-rebuild-{os.getpid()}-{time.time_ns()}")

    def proven():  # (anything that keeps the disk from being proven: not proven, so nothing goes on it)
        try:
            return bool(expect) and same(info(usb)["disk"], expect, VOLUME)
        except (Refused, OSError, ValueError, ExpatError, subprocess.SubprocessError):
            return False
    if not proven():  # (another disk mounted in its place since it was proven: nothing goes on it, not even the mark)
        return every_one
    try:
        with open(mark, "x"):
            pass
        dev = os.stat(usb).st_dev
    except OSError:
        return every_one

    def there():
        try:
            return os.stat(usb).st_dev == dev and os.path.isfile(mark)
        except OSError:
            return False
    if not proven() or not there():  # (and the mark is on that very disk: asked again once it is there)
        with contextlib.suppress(OSError):
            os.remove(mark)
        return every_one

    bad = []
    try:
        for rel in plan.get("dirs") or ():  # (an empty folder has no file after it to say it didn't go back)
            try:
                if not there():
                    raise OSError
                os.makedirs(os.path.join(usb, rel), exist_ok=True)
            except OSError:
                bad.append(rel + "/")
        for rel, (size, mtime, digest, _) in sorted(plan["files"].items()):
            a, b = os.path.join(hold, rel), os.path.join(usb, rel)
            if not there():
                bad.append(rel)
                continue
            if missing and os.path.lexists(b):
                continue
            for _ in range(2):
                part = None
                try:
                    os.makedirs(os.path.dirname(b), exist_ok=True)
                    fd, part = tempfile.mkstemp(prefix=PART, dir=os.path.dirname(b))
                    os.close(fd)
                    shutil.copyfile(a, part)
                    usb_tidy.sync(part)
                    os.utime(part, ns=(mtime, mtime))
                    if sha(part) == digest and there():
                        os.replace(part, b)
                        part = None
                        break
                except OSError:
                    pass
                finally:
                    if part:
                        with contextlib.suppress(OSError):
                            os.remove(part)
            else:
                bad.append(rel)
    finally:
        with contextlib.suppress(OSError):
            os.remove(mark)
    return bad


def copying(dir, wait=COPY_WAIT):
    """True while the plug-in copy (usb.sh: its pid in .usb-copy) still runs after waiting up to `wait` s."""
    end = time.time() + wait
    while True:
        try:
            with open(os.path.join(dir, ".usb-copy")) as f:
                os.kill(int(f.read().split()[0]), 0)
        except (OSError, ValueError, IndexError):
            return False
        if time.time() >= end:
            return True
        time.sleep(1)


def go(dir, usb, src, sh=None, token=""):
    """His confirm: the check again, the erase, everything back, then the plug-in copy and check (usb.sh). One at a
    time: a second press while one runs does nothing. True when everything is back. token: the one the confirm
    button was shown with (check()): only that very plan goes."""
    shown = os.path.basename(os.path.normpath(usb))
    with alone(dir) as got:
        if not got:
            return False
        st = _state(dir)
        if st.get("stage") not in ("ready", "starting") or st.get("usb") != shown or not token or \
                st.get("token") != token:
            if st.get("stage") not in ("checking", "done", "securing", "erasing", "restoring"):  # (a press after it is
                say(dir, stage="refused", usb=shown, why="check it again first: it isn't the USB that was made safe")
            return False  # done keeps its "checking")
        with open(os.path.join(dir, MARK), "w") as f:
            f.write(str(os.getpid()))
        try:
            ok, after = _go(dir, usb, src, shown, st)
        finally:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(dir, MARK))
    if after:
        (sh or (lambda d: start_usb_sh(d, after if isinstance(after, str) else "-")))(dir)
    return ok


def _go(dir, usb, src, shown, st):
    """go() under its lock: (everything back, start usb.sh)."""
    def refused(why):
        say(dir, stage="refused", usb=shown, why=why)
        return False, False
    try:
        cut = going(dir)
    except Refused as e:
        return refused(str(e))
    if bool(cut) != bool(st.get("resume")):  # (a put-back confirm never erases; an erase confirm never puts back)
        return refused("check it again first: it isn't the rebuild that was made ready")
    with contextlib.ExitStack() as hold:
        try:
            hold.enter_context(decklock.held(os.path.join(dir, ".backup.lock"), exclusive=True, what="Rebuilding a USB",
                                             by="a USB backup was still going"))
            hold.enter_context(decklock.held(os.path.join(dir, ".dj.lock"), exclusive=True, what="Rebuilding a USB"))
        except decklock.Busy as e:
            return refused(e.why)
        if copying(dir):
            return refused("a copy to the USB is still going: try again once it's done")
        open_ = sorted(usb_tidy.decks_open())
        if open_:
            return refused(f"{' and '.join(open_)} is open: close it first")
        missing = False
        if cut:  # (judged afresh: what check saw may be out of date)
            mode, d, at = resume(dir, usb, cut)
            if mode == "kept":
                let_go(dir, cut)
            if mode in ("kept", "refused"):
                return refused(d)
            if not same(d["disk"], st.get("disk"), DISK + ("VolumeUUID",)) or (mode == "missing") != bool(
                    st.get("missing")):
                return refused("check it again first: it isn't the disk that was made safe")
            plan, missing = cut | {"usb": at}, mode == "missing"
            if at:  # (that very disk, proven, erased or not on record: the role its old id had goes to its new one)
                import usbroles
                usbroles.rekey(dir, cut.get("was"), at)
        else:
            try:
                if not os.path.isdir(usb):
                    raise Refused(f'"{shown}" isn\'t plugged in')
                now = info(usb)
            except Refused as e:
                return refused(str(e))
            if not same(now["disk"], st.get("disk"), VOLUME):
                return refused("check it again first: it isn't the disk that was made safe")
            if not usb_ask.ready(dir, usb):
                return refused("The Crate isn't allowed to change this USB")
            say(dir, stage="securing", usb=shown)
            try:
                plan = secure(dir, usb, src)
            except Refused as e:
                return refused(str(e))
            # (from here a cut short is judged by resume: nothing goes back without proof of the erase)
            import usbroles  # (the erase gives it a new volume id: it stays your main USB, even after a cut short)
            was = usbroles.info(usb)["id"]
            _write(os.path.join(dir, HOLD, GOING), {"held": plan["held"], "erased": False, "was": was})
            try:
                last = info(usb)  # (the last word before the erase: still that very disk, and a removable one)
            except Refused as e:
                last = {"disk": {}, "why": str(e)}
            # (and the very disk he confirmed: the check's, as the plan read it and as it is now)
            that = same(last["disk"], plan["disk"], VOLUME) and same(plan["disk"], st.get("disk"), VOLUME)
            why = last.get("why") or ("another disk is plugged in now: check it again first" if not that else
                                      "macOS doesn't say it is a removable drive (only a USB stick is rebuilt)"
                                      if not last.get("external") else changed(usb, plan))
            if why:
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(dir, HOLD, GOING))
                return refused(why)
            say(dir, stage="erasing", usb=shown, songs=plan["songs"])
            try:
                back = erase(plan)
            except OSError as e:
                return stopped(dir, plan, shown, str(e))
            _write(os.path.join(dir, HOLD, GOING), {"held": plan["held"], "erased": True, "disk": back["disk"],
                                                    "mounts": [os.path.basename(os.path.normpath(back["mount"]))],
                                                    "was": was})
            plan = plan | {"usb": back["mount"]}
            usbroles.rekey(dir, was, plan["usb"])
        say(dir, stage="restoring", usb=shown, songs=plan["songs"])
        proof = d["disk"] if cut else back["disk"]  # (the disk put_back proved before each write)
        bad = put_back(dir, plan, missing, proof)
    usb = plan["usb"]
    # (the plug-in copy and check that follow are for that very stick alone, as your press: its id as put_back proved
    # it, so they go on even when its Syncs when plugged in is off, and never on another stick under its name)
    import usbroles
    ran = (proof or {}).get("VolumeUUID") or (proof or {}).get("DiskUUID") or ""
    with contextlib.suppress(OSError, TypeError, ValueError):
        ran = ran or usbroles.which(dir, usb)[0]
    ran = ran or "-"
    stamp = selfcheck.mount_id(usb) or str(int(time.time()))
    with open(os.path.join(dir, selfcheck.PLUG), "w") as f:
        f.write(stamp)
    selfcheck.rebuilt(dir, plan.get("key") or plan["held"], stamp)
    if bad:
        say(dir, stage="failed", usb=shown, songs=plan["songs"],
            why=f"{len(bad)} files wouldn't go back on it ({', '.join(bad[:3])}{'…' if len(bad) > 3 else ''}): "
                "they are kept on this Mac: press Rebuild this USB to put them back again.")
        return False, ran
    # (every file back, each read back: what's held stays on this Mac until that USB's full check, read afresh off
    # the stick, finds it gig ready, or a week (tidy): a read straight after a write may be the Mac's memory of it.
    # Its id is the one the erase gave it, as put_back proved it (never read again off the path: another stick
    # swapped in under its name since would be given its held copies): only that very stick's check counts)
    with contextlib.suppress(OSError, ValueError, TypeError):
        p = os.path.join(held_at(dir, plan), "plan.json")
        with open(p) as f:
            kept = json.load(f)
        _write(p, kept | {"id": (proof or {}).get("VolumeUUID") or (proof or {}).get("DiskUUID") or ""})
    with contextlib.suppress(OSError):
        os.remove(os.path.join(dir, HOLD, GOING))
    now = os.path.basename(os.path.normpath(usb))
    if now != shown:  # (macOS named it anew: another drive has its name, so the check would read that one)
        say(dir, stage="done", usb=shown, songs=plan["songs"],
            why=f'Everything is back on "{now}" (macOS named it so: another drive is called "{shown}"). Eject that '
                f'one, then plug this USB out and in again to check it.')
        return True, False
    say(dir, stage="checking", usb=shown, songs=plan["songs"])
    return True, ran


def start_usb_sh(dir, uid="-"):
    """The plug-in copy and check after a rebuild, as your press for the stick with id UID alone (CRATE_PRESS)."""
    import usbroles
    subprocess.Popen([os.path.join(dir, "usb.sh")], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=dict(os.environ, **{usbroles.PRESS: uid or "-"}))


if __name__ == "__main__":
    what, d, u, s = sys.argv[1:5]
    if what == "check":
        check(d, u, s.rstrip("/"))
    elif what == "go":
        go(d, u, s.rstrip("/"), token=(sys.argv[5:6] or [""])[0])
