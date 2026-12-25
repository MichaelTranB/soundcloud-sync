#!/usr/bin/env python3
"""Keeps the USB's copy of the music folder in step with the Mac's, so it holds each song once and the very file
the decks' libraries were made from (usb.sh itself only ever adds):

  a song you threw back on the page ("Wrong or bad file": usb-thrown.tsv) leaves the USB as well. Its copy there
    (the same place, the same size) goes to the USB's own Trash, never deleted;
  Soulseek files that moved out of their old "From Soulseek" folder (soulseek-moved.tsv) move the same way on the
    USB, so they are not copied onto it a second time;
  a USB that already had songs on it (filled by another Mac's Crate, or half-filled by hand): a file there with a
    song's name but not its size is another download of it, so it is swapped for the library's file (the tempo,
    beat grid and waveform in the decks' libraries were made from that one); and the same song as another kind of
    file (name.mp3 beside name.flac) that isn't in the library is a double, and goes. Both to the USB's Trash.
    Songs on the USB that aren't in this library at all are someone's own, and are left alone;
  a song whose cover or details were filled in on the Mac since it was copied (details-changed.tsv, kept by
    details.py): the USB's copy is the older file, so it is swapped for the library's the same way;
  a song whose file was swapped on the Mac since it was copied (a good copy for one that didn't play through, a
    better copy, the same name kept): the USB's copy is the older file even at the very same size (older()), so it is
    swapped too. Serato's cues and grid in the old copy's tag go into the new one (carry()); every other deck keeps
    them in its own library, by the file's place, which stays. A copy with no record is swapped only when its bytes
    are a file The Crate itself swapped out on the Mac (usbcopy.retired); any other stays his.
  Every swap: never while a DJ app is open (decks_open()), only for a Mac file that plays through (sound()); the new
    copy is written beside the old one and checked (size and sha256) before the old one is kept in the USB's Trash and
    the new one renamed into its place: a crash or an unplug leaves the old song where it was (put_in()).

  usb_tidy.py DIR SRC DEST    DIR: the app folder; SRC: the music folder on the Mac; DEST: its copy on the USB

Only files inside DEST are ever touched; anything else on the USB is left alone. Run by usb.sh before it copies, and
by dj.py before it writes the decks' libraries. Run on its own (usb.sh), it holds the decks' lock (decklock.py), so no
swap is half made by another run while it looks. Standard library only."""
import filecmp, hashlib, os, shutil, struct, subprocess, sys, time, unicodedata

import usbcopy  # which files on the USB The Crate put there itself: only those are ever swapped, moved or taken off

OLD, MOVED, THROWN = "From Soulseek", "soulseek-moved.tsv", "usb-thrown.tsv"  # as soulseek.py names them
FILLED = "details-changed.tsv"  # songs whose tags details.py changed: their copy on the USB is the older file
MOVES = "dj-moved.tsv"  # a song's file that moved inside the music folder (dj.py notes each): where it was, where it is
CHECKED = "safety-ok.tsv"  # the files that passed the safety check (safety.py): the only ones usb.sh copies
AUDIO = (".wav", ".flac", ".aif", ".aiff", ".mp3", ".m4a", ".ogg", ".opus", ".alac", ".aac")
DECK_APPS = ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite")  # (their process names, as app.py's)
HALF = usbcopy.HALF  # a swap's copy being written beside the song (a cut-short one: put back, or cleared after AGE)
AGE = 3600


def rows(d, name):
    try:
        with open(os.path.join(d, name), errors="replace") as f:
            return [p for p in (l.rstrip("\n").split("\t") for l in f) if len(p) == 2 and all(p)]
    except OSError:
        return []


def inside(folder, path):
    """path as it sits inside folder ("" when it isn't in there)."""
    rel = os.path.relpath(os.path.normpath(path), os.path.normpath(folder))
    return "" if rel == "." or rel.startswith("..") or os.path.isabs(rel) else rel


def size(p):
    try:
        return os.path.getsize(p) if os.path.isfile(p) else -1
    except OSError:
        return -1


def rename(a, b):
    """os.rename for a file on the USB. macOS's FAT32 and exFAT driver lists a name with an accent (INÉZ) in its
    decomposed spelling, then can't find it by that spelling when asked to move it: tried again by the composed
    spelling, which it can."""
    try:
        os.rename(a, b)
    except FileNotFoundError:
        c = unicodedata.normalize("NFC", a)
        if c == a or not os.path.lexists(c):
            raise
        os.rename(c, b)


def shadow(p):
    """The "._name" file macOS keeps beside a file on a USB that isn't Mac-formatted: it goes where its file goes."""
    return os.path.join(os.path.dirname(p), "._" + os.path.basename(p))


def bins(dest):
    """The two places trash() puts things: the USB's own Trash, and a folder of its own on the USB."""
    root = os.path.abspath(dest)
    while not os.path.ismount(root) and os.path.dirname(root) != root:
        root = os.path.dirname(root)
    if root == os.path.dirname(root):  # (not on a drive of its own: a test, or a folder picked by hand)
        root = os.path.dirname(os.path.abspath(dest))
    return os.path.join(root, ".Trashes", str(os.getuid())), os.path.join(root, "Thrown back by The Crate")


def trash(dest, p, d=None, rel=None, at=None):
    """Into the USB's own Trash (what Finder shows as the Trash while the USB is in), or a folder of its own on the
    USB when that can't be made. Returns where it went, or "" when it couldn't be moved. d: the app folder, where
    usbcopy.py notes that The Crate took it off (so a deck's row for it may go too); rel: the song it was a spare copy
    of, which stays (a deck's row for it goes to that song); at(where it goes): called just before it moves."""
    name, ext = os.path.splitext(os.path.basename(p))
    for folder in bins(dest):
        try:
            os.makedirs(folder, exist_ok=True)
            to = os.path.join(folder, os.path.basename(p))
            n = 1
            while os.path.exists(to):  # (never over one already there)
                to = os.path.join(folder, f"{name} {time.strftime('%Y-%m-%d %H%M%S')}{f' {n}' if n > 1 else ''}{ext}")
                n += 1
            if at:
                at(to)
            shutil.move(p, to)
        except OSError:
            continue
        try:
            if os.path.isfile(shadow(p)):
                shutil.move(shadow(p), shadow(to))
            usbcopy.trashed(d, dest, p, rel)
        except OSError:  # (never "it couldn't be moved" of a file that is in the Trash: back it goes)
            try:
                rename(to, p)
                if os.path.isfile(shadow(to)):
                    rename(shadow(to), shadow(p))
            except OSError:
                pass
            return "" if os.path.exists(p) else to
        return to
    return ""


def checked(d, src):
    """The songs usb.sh copies: each file in the music folder that passed the safety check, as it sits in there."""
    try:
        with open(os.path.join(d, CHECKED), errors="replace") as f:
            rels = [l.rstrip("\n").split("\t")[0] for l in f]
    except OSError:
        return []
    import swap  # (a copy waiting for his "Use it anyway" stays as it came, off the USB, until his word)
    held = swap.pending(d)
    return [r for r in dict.fromkeys(rels) if r and not os.path.isabs(r) and ".." not in r.split(os.sep)
            and r.lower().endswith(AUDIO) and r not in held and size(os.path.join(src, r)) > 0]


def approvals(d, src):
    """checked(), each only while it is still the very file the safety check passed: {rel: (size, time)}, the size
    and time (to the second) safety.py noted for it. A song replaced at the same place since waits for the next
    safety check. A swap is made only from a file that still has these when it is copied (put_in(safe=))."""
    try:
        with open(os.path.join(d, CHECKED), errors="replace") as f:
            sigs = {c[0]: (c[1], c[2]) for c in (l.rstrip("\n").split("\t") for l in f) if len(c) >= 3}
    except OSError:
        return {}
    out = {}
    for r in checked(d, src):
        try:
            st = os.lstat(os.path.join(src, r))
        except OSError:
            continue
        if sigs.get(r) == (str(st.st_size), str(int(st.st_mtime))):
            out[r] = (st.st_size, int(st.st_mtime))
    return out


def approved(d, src):
    """approvals(), the songs only."""
    return set(approvals(d, src))


SIGNS = {"\\": "＼", ":": "：", "*": "＊", "?": "？", '"': "＂", "<": "＜", ">": "＞", "|": "｜"}
LOOK = str.maketrans(SIGNS)  # a sign a USB can't hold, and the look-alike usbsafe.py gives it: one name


def same(a, b):
    """Two names for one thing, however the drive spells its letters (accents, capitals, ":" or "：")."""
    return unicodedata.normalize("NFC", a).lower().translate(LOOK) == \
        unicodedata.normalize("NFC", b).lower().translate(LOOK)


def older(d, dest, mine, p, changed=False, data=None, sums=None):
    """Is the USB's copy p an older file than the library's (mine), even at the very same size? By the copy record
    (usbcopy.py): the Mac's file changed since this copy was made from it. With no record of that (a copy from
    before it was kept): another size, or the Mac's file is the newer and its bytes differ (a copy whose Serato tag
    The Crate wrote keeps its size and is the newer: seratoswap.py). changed: its tags were filled in on the Mac.
    None: it can't tell now (a file that can't be read): nothing swapped, nothing noted, looked at again next run.
    sums: usbcopy.retired_sums(d), read once by a caller that asks for many files."""
    (a, at), (b, bt) = usbcopy.stat(mine), usbcopy.stat(p)
    if a < 0 or b < 0:
        return False
    e = usbcopy.entry(data if data is not None else usbcopy.load(d), dest).get("files", {}).get(
        usbcopy.inside(dest, p)) if d else None
    was = e.get("mac") if e and usbcopy.matches(e, p) else None
    if was and not changed:
        if a == was[0] and at == int(was[1]):
            # (the Mac's file is the one this was copied from, both times the Mac's to the second; unless this copy's
            # bytes are a file The Crate swapped out for this song on the Mac (usbcopy.retire): a swap at the very
            # same size that kept the old file's time, a copy2 from another stick)
            return bool(d) and usbcopy.retired(d, p, {e["rel"]}, sums) and alike(mine, p) is False
        if a != b:
            return True
        same_bytes = alike(mine, p)
        if same_bytes:  # (only its time moved on: the record catches up, nothing copied)
            caught_up(d, dest, p, e["rel"], mine, data)
            return False
        return None if same_bytes is None else True  # (None: unreadable now, the record as it was, read next run)
    if a != b:
        return True
    if not (changed or at > bt + usbcopy.SLACK):
        # (a record from before "mac" was kept: a swap at the very same size that kept the old file's time is still
        # seen by this copy's bytes being the file The Crate swapped out for this song, as above)
        return bool(d and e and usbcopy.matches(e, p)) and usbcopy.retired(d, p, {e["rel"]}, sums) and \
            alike(mine, p) is False
    same_bytes = alike(mine, p)
    if same_bytes:  # (the same bytes: noted, so it isn't read through again every run)
        if e and usbcopy.matches(e, p):
            caught_up(d, dest, p, e["rel"], mine, data)
        return False
    return None if same_bytes is None else True


def caught_up(d, dest, p, rel, mine, data=None):
    """The record says p was made from the Mac's file as it is now: written to the record as it is on disk (read
    afresh under its lock), and to the caller's copy of it, so the rest of its run sees the same."""
    usbcopy.put(d, dest, p, rel, mac=mine)
    if data is not None:
        usbcopy.put(d, dest, p, rel, data, mac=mine)


_caches = {}


def _cache(d, health):
    """The health check's notes (health-cache.json), read once while the file is as it was."""
    try:
        k = (os.path.realpath(d), os.stat(os.path.join(d, "health-cache.json")).st_mtime_ns)
    except OSError:
        return {}
    if k not in _caches:
        _caches.clear()
        _caches[k] = health.Cache(d).d
    return _caches[k]


def proven(d, dest, p, rel, data=None, sums=None, moves=None):
    """Is the file at p, with no record there, surely The Crate's own older copy of the song rel: its bytes are that
    song's file (by its name now, or one it had before a move, dj-moved.tsv) as The Crate swapped it out on the Mac
    (usbcopy.retired)? A size or a time is no proof, nor another song's old bytes: a file with no record stays his."""
    if not d or usbcopy.known(d, dest, p, data):
        return False
    names, more = {rel}, [rel]
    moves = rows(d, MOVES) if moves is None else moves
    while more:  # (the names it had before each move on the Mac)
        now = more.pop()
        for a, b in moves:
            if usbcopy.named(b) == usbcopy.named(now) and a not in names:
                names.add(a)
                more.append(a)
    return usbcopy.retired(d, p, names, sums)


class Open(OSError):
    """Not swapped: a DJ app is open (it may be reading or writing the file); looked at again once it's closed."""

    def __init__(self, apps):
        super().__init__(f"{' and '.join(sorted(apps))} open")
        self.apps = sorted(apps)


def decks_open():
    """The DJ apps open right now: no song is swapped under one (it may be reading or writing that file)."""
    out = set()
    for a in DECK_APPS:
        try:
            if subprocess.run(["/usr/bin/pgrep", "-x", a], capture_output=True, timeout=10).returncode != 1:
                out.add(a)  # (0: open; only 1 says none is; any other is pgrep failing: can't tell, as if open)
        except (OSError, subprocess.SubprocessError):
            out.add(a)  # (can't tell: as if open)
    return out


def sound(d, mine):
    """Does the Mac's file play through? The health check's own note of it while the file's size, time and inode are
    as they were (health-cache.json), else played through now (health.decode, ffmpeg). Only a file that does is ever
    put on the USB in place of another."""
    import health
    try:
        st = os.stat(mine)
        e = _cache(d, health).get(mine) if d else None
        if e and health.same(e.get("k"), [st.st_size, st.st_mtime_ns, st.st_ino]) and e.get("play") == "":
            return True
        return health.decode(mine) == ""
    except Exception:
        return False


def alike(a, b):
    """Are the two files the same bytes? None: one can't be read now (never taken as the same, nor as different)."""
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return None


SERATO = b"Serato "  # (Serato's own frames in a song's tag: "Serato Markers2", "Serato BeatGrid", ...)
WORDS = tuple("Serato ".encode(e) for e in ("latin-1", "utf-16-le", "utf-16-be"))  # (a frame's description: ID3
# keeps it in Latin-1, UTF-8 or UTF-16, either way round; Mutagen reads every one)


def _hit(b):
    return any(w in b for w in WORDS)


def serato_in(p):
    """Does the file hold anything of Serato's (cues, loops, grid, overview)? Its whole tag is read, wherever the kind
    of file keeps it: the ID3 tag at an MP3's start (its own size says how long), an ID3 chunk anywhere in a WAV or
    AIFF, a FLAC's comments, an M4A's "moov". A file that can't be read: as if it did (nothing is swapped blindly)."""
    try:
        with open(p, "rb") as f:
            return _serato(f, os.fstat(f.fileno()).st_size)
    except (OSError, ValueError, struct.error):  # (a header cut short or out of reach: as if it did)
        return True


frames = usbcopy.frames  # (the Serato frames in an MP3's ID3 tag or a WAV's or AIFF's ID3 chunk, sorted; None: can't tell)


def _serato(f, n):
    head = f.read(12)
    if head[:3] == b"ID3" and len(head) >= 10:
        z = head[6:10]
        size = 10 + ((z[0] << 21) | (z[1] << 14) | (z[2] << 7) | z[3]) + (10 if head[5] & 0x10 else 0)
        f.seek(0)
        if _hit(f.read(size)):
            return True
        f.seek(size)
        if f.read(4) == b"fLaC":  # (a FLAC with an ID3 tag before it: its own blocks read too)
            return _flac(f, n, size + 4)
        return False
    if head[:4] in (b"RIFF", b"FORM") and head[8:12] in (b"WAVE", b"AIFF", b"AIFC"):
        big, at = head[:4] == b"FORM", 12
        while at + 8 <= n:
            f.seek(at)
            c = f.read(8)
            if len(c) < 8:
                break
            size = struct.unpack(">I" if big else "<I", c[4:])[0]
            if c[:4].lower() == b"id3 ":
                return _hit(f.read(size))
            at += 8 + size + (size & 1)
        return False
    if head[:4] == b"fLaC":
        return _flac(f, n, 4)
    if head[4:8] == b"ftyp":
        at = 0
        while at < n:
            f.seek(at)
            b = f.read(8)
            if len(b) < 8:
                return True  # (a box header cut short: it can't be told)
            size = struct.unpack(">I", b[:4])[0]
            if size == 1:
                big = f.read(8)
                if len(big) < 8:
                    return True
                size = struct.unpack(">Q", big)[0]
            elif size == 0:
                size = n - at
            if size < 8 or at + size > n:
                return True  # (a box that can't be: unreadable, as if it held them)
            if b[4:8] == b"moov":
                f.seek(at)
                return b"serato" in f.read(size).lower()
            at += size
        return False
    f.seek(0)  # (another kind: read through, each block with the end of the one before: a word cut between two)
    tail = b""
    for b in iter(lambda: f.read(1 << 20), b""):
        if _hit(tail + b):
            return True
        tail = b[-16:]
    return False


def _flac(f, n, at):
    """A FLAC's metadata blocks from at: is "serato" in its APPLICATION or VORBIS_COMMENT blocks?"""
    out = b""
    while at + 4 <= n:
        f.seek(at)
        b = f.read(4)
        if len(b) < 4:
            break
        size = int.from_bytes(b[1:4], "big")
        if b[0] & 0x7F in (2, 4):  # (APPLICATION, VORBIS_COMMENT: where Serato's go)
            out += f.read(size)
        if b[0] & 0x80:
            break
        at += 4 + size
    return b"serato" in out.lower()


def analyser():
    """The analyser's Python (it has mutagen), or "" when this Mac hasn't it."""
    return next((p for p in map(os.path.expanduser, ("~/.local/share/crate-dj/python/bin/python3",
                                                     "~/.local/share/crate-dj/venv/bin/python")) if os.path.exists(p)), "")


def carry(old, new, rec=None, d=None, rel=None):
    """Serato's cues, loops and grid from the old copy's tag (the USB's) into the new one (the Mac's file), frame by
    frame (Serato keeps each in a frame of its own: "Serato Markers2" the cues and loops, "Serato BeatGrid",
    "Serato Overview", "Serato Autotags", ...). rec: the copy record (usbcopy.put: "ufs", "mfs", each frame's sum in
    the USB's copy and in the Mac's file when the copy was made; "uf", "mf" the whole set's, in a record from before).
    Each frame's side is told by which side changed it since, never by the files' times (a cover or a tag filled in
    on the Mac moves its time on and says nothing of Serato's cues):
      a frame only one side holds: that side's, never dropped (the USB's carried in, the Mac's left in);
      the same on both: nothing to do;
      changed on the Mac only (cues he set in Serato on the Mac): the Mac's;
      changed on the USB (cues set on a deck), or both changed: the USB's (the deck's are the newest), the Mac's one
      kept in the history (d: SERATO_HISTORY), so neither is lost;
      no record of either side's set at all: False, so neither is dropped (the old copy stays, he is asked).
    serato.carry needs mutagen: in the analyser's Python when this one hasn't it. None: nothing to carry; True:
    carried; False: they couldn't be, or neither may be dropped."""
    if not serato_in(old):
        return None
    only = None  # (None: every frame of the old copy's: the new one holds none of Serato's)
    if serato_in(new):  # (the Mac's file has its own set)
        uo, mn = usbcopy.serato_frames(old), usbcopy.serato_frames(new)
        if uo is None or mn is None:
            return False  # (frames that can't be told apart: neither dropped)
        if uo == mn:
            return None
        rec = rec or {}
        ub, mb = rec.get("ufs"), rec.get("mfs")
        if ub is None or mb is None:  # (a record from before each frame was noted: the whole set's sums)
            if rec.get("uf") is None or rec.get("mf") is None:
                return False  # (no record of them: it can't be told)
            whole_u = usbcopy.serato_sum(old) != rec["uf"]
            whole_m = usbcopy.serato_sum(new) != rec["mf"]
        sum_ = lambda b: hashlib.sha256(b).hexdigest()[:16]  # noqa: E731 (as usbcopy.serato_sums)
        only, lost = set(), {}
        for k, u in uo.items():
            m = mn.get(k)
            if m is None:
                only.add(k)  # (only the USB's copy holds it)
                continue
            if m == u:
                continue
            if ub is not None and mb is not None:
                u_moved, m_moved = ub.get(k) != sum_(u), mb.get(k) != sum_(m)
            else:
                u_moved, m_moved = whole_u, whole_m
            if m_moved and not u_moved:
                continue  # (the Mac's is the one changed since: it is the one kept)
            only.add(k)  # (the USB's: changed on a deck, both changed, or the USB's kept at the last swap)
            if m_moved:
                lost[k] = m
        if not only:
            return None
        if lost and d:
            history(d, rel or os.path.basename(old), lost)
    want = usbcopy.serato_frames(old)
    want = None if want is None else {k: v for k, v in want.items() if only is None or k in only}
    if not want:
        return False  # (Serato's data in it that isn't frames that can be carried: never dropped blindly)

    def landed():  # (read back: each frame to carry is in the new copy, its own bytes the old copy's)
        got = usbcopy.serato_frames(new) or {}
        return all(k in got and usbcopy.geob_data(got[k]) == usbcopy.geob_data(v) is not None
                   for k, v in want.items())
    try:
        import serato
        try:
            serato.carry(old, new, only)
            return landed()
        except ImportError:
            pass
    except Exception:
        return False
    py = analyser()
    if not py:
        return False
    import subprocess
    try:
        done = subprocess.run([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "serato.py"), "carry",
                               old, new] + sorted(only or ()), capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return done and landed()


SERATO_HISTORY = "serato-history.json"
HISTORY_KEEP = 300  # (rows kept: the oldest go first)


def history(d, rel, lost):
    """Serato frames of the Mac's file a swap put the USB's over (both sides changed them): kept in the app's folder
    with the song and the time, newest last, so his Mac edit is never lost (put back by hand from here)."""
    import base64, json
    p = os.path.join(d, SERATO_HISTORY)
    try:
        with usbcopy.held(d):
            try:
                with open(p) as f:
                    rows = json.load(f)
                if not isinstance(rows, list):
                    rows = []
            except (OSError, ValueError):
                rows = []
            rows += [{"rel": rel, "frame": k, "data": base64.b64encode(v).decode(), "t": int(time.time())}
                     for k, v in sorted(lost.items())]
            tmp = p + ".tmp"
            with open(tmp, "w") as f:
                json.dump(rows[-HISTORY_KEEP:], f)
            os.replace(tmp, p)
    except OSError:
        pass


class Kept(OSError):
    """Not swapped: Serato's cues and grid in the old copy couldn't go along, so the old copy stays as it is."""


class Unchecked(OSError):
    """Not swapped: the Mac's file isn't the very one the safety check passed (or the health check played through)
    any more: it was replaced since. Looked at again once the safety check has passed the new one."""


def put_in(dest, src_file, p, d=None, rel=None, keep=True, safe=None):
    """src_file in place of the file at p, never leaving p without a song:
      1. copied beside it (HALF), written through to the drive (fsync), its size and sha256 checked against src_file;
      2. Serato's cues and grid in the old copy's tag carried into it (carry()); keep: when they can't, Kept is raised
         and the old copy stays; without keep (his press said go without them), a transfer that failed may have left
         the copy half rewritten, so it is made again from src_file and checked again;
      3. the old copy kept in the USB's Trash (copied there, so it is still in its place);
      4. the new copy renamed over it (one rename: the old song or the new one is there, at any moment);
      5. the record (usbcopy.put, d) says the new copy is The Crate's, made from src_file.
    Never while a DJ app is open (Open is raised, nothing made): asked before the copy and again last thing before
    the rename, so an app opened during a long batch or a long copy stops it.
    safe: the Mac file's size and time as the safety check passed it (approvals()): copied only while it still has
    them, read again around the copy itself (Unchecked is raised, nothing made, when it was replaced since).
    Returns where the old copy is kept. Raises OSError (Kept, Open, Unchecked included) with p as it was; what was
    made is cleared.
    A rename cut half way (FAT and exFAT take the old name away first): the checked new copy is put in p's place
    (usbcopy.mend), or, if that can't be done now (unplugged), left beside it for the next run; never deleted."""
    tmp = os.path.join(os.path.dirname(p), HALF + os.path.basename(p))
    kept = ""
    apps = decks_open()
    if apps:
        raise Open(apps)

    def fresh():  # (returns what the Mac's file was, as copied: the record and the swap's note say that one)
        was = usbcopy.signed(src_file)
        if safe is not None and (not was or tuple(was["mac"]) != tuple(safe)):
            raise Unchecked("the Mac's file isn't the one the safety check passed")
        shutil.copy2(src_file, tmp)
        sync(tmp)
        h = usbcopy.sha(tmp)
        if not was or size(tmp) != size(src_file) or not h or h != usbcopy.sha(src_file) or \
                usbcopy.signed(src_file) != was:
            raise OSError("the copy written to the USB isn't the Mac's file")
        return was
    try:
        sig = fresh()
        rec = usbcopy.entry(usbcopy.load(d), dest).get("files", {}).get(usbcopy.inside(dest, p)) if d else None
        c = carry(p, tmp, rec if rec and usbcopy.matches(rec, p) else None, d, rel)
        if c is False and keep:
            raise Kept("Serato's cues and grid in it couldn't be carried over")
        if c is False:  # (his press: without them; a transfer cut part way may have left the copy half written)
            sig = fresh()
        elif c:
            sync(tmp)
        digest = usbcopy.sha(tmp)
        if not digest:  # (the new copy can't be read back now: never renamed in, nor without its note for mend)
            raise OSError("the new copy on the USB couldn't be read back")
        usbcopy.swapping(d, dest, p, digest, src_file, rel, sig)  # (a rename cut half way is put right: mend)
        kept = keep_old(dest, p)
        if not kept:
            raise OSError("the old copy couldn't be kept in the USB's Trash")
        apps = decks_open()  # (asked last, right before the rename: keeping the old copy can take a while)
        if apps:
            raise Open(apps)
        os.replace(tmp, p)
    except BaseException as e:
        if not os.path.lexists(p):  # (the rename was cut half way: the old name gone, the checked new copy beside it)
            src = src_file[:-len(rel)].rstrip("/") if rel and src_file.endswith("/" + rel) else os.path.dirname(src_file)
            if d and usbcopy.mend(d, src, dest, tmp) and isinstance(e, OSError):
                return kept  # (put right: the new copy in its place, the old one in the USB's Trash)
            raise  # (else nothing is removed: the new copy and the Trash's copy are all that is left of the song)
        usbcopy.unswap(d, dest, p)  # (no rename was made: the swap's note goes)
        for f in (tmp, kept):
            try:
                if f:
                    os.remove(f)  # (only what this made: the half-made copy, and the Trash's copy of a song still here)
            except OSError:
                pass
        raise
    if os.path.isfile(shadow(p)):
        try:
            os.remove(shadow(p))  # (macOS's "._" file of the old copy: the new copy gets its own)
        except OSError:
            pass
    if rel:
        usbcopy.put(d, dest, p, rel, sig=sig)  # (the Mac's file as it was copied, never as it is by now)
    return kept


def sync(p):
    """Written through to the drive: F_FULLFSYNC on a Mac (the drive is told to put it on its flash, not only in its
    cache), else fsync. The size and sha256 read back after it prove the copy the system holds is the Mac's file,
    byte for byte; they can't prove the flash itself kept it (the read may come from the Mac's memory)."""
    with open(p, "rb+") as f:
        try:
            import fcntl
            fcntl.fcntl(f.fileno(), getattr(fcntl, "F_FULLFSYNC", 51))
        except (OSError, ImportError, ValueError):
            os.fsync(f.fileno())


def keep_old(dest, p):
    """A copy of the file at p in the USB's Trash (or the USB's own folder for it), written through to the drive; the
    file itself stays where it is. Returns where, or ""."""
    name, ext = os.path.splitext(os.path.basename(p))
    for folder in bins(dest):
        to = ""
        try:
            os.makedirs(folder, exist_ok=True)
            to = os.path.join(folder, os.path.basename(p))
            n = 1
            while os.path.exists(to):
                to = os.path.join(folder, f"{name} {time.strftime('%Y-%m-%d %H%M%S')}{f' {n}' if n > 1 else ''}{ext}")
                n += 1
            shutil.copy2(p, to)
            sync(to)
            if size(to) != size(p):
                raise OSError("short")
            return to
        except OSError:
            if to and os.path.exists(to):
                try:
                    os.remove(to)
                except OSError:
                    pass
            continue
    return ""


KEPT = "kept"
BUSY = "busy"
WAIT = "wait"


def swap(dest, src_file, p, d=None, rel=None, keep=True, safe=None):
    """The library's file in place of the one at p (put_in(): the old one kept in the USB's Trash, p never without a
    song). True when swapped; KEPT when Serato's cues and grid in it can't go along (it stays as it is); BUSY when a
    DJ app is open; WAIT when the Mac's file was replaced since its safety check (safe); False when it couldn't be
    (tried again next run)."""
    try:
        put_in(dest, src_file, p, d, rel, keep, safe)
        return True
    except Kept:
        return KEPT
    except Open:
        return BUSY
    except Unchecked:
        return WAIT
    except OSError:
        return False


def stale(p):
    """A half-made copy (HALF) no run is writing now: made over an hour ago (its own making time: a copy keeps the
    song's time)."""
    try:
        st = os.stat(p)
        return time.time() - max(getattr(st, "st_birthtime", 0), st.st_ctime) > AGE
    except OSError:
        return False


def doubles(src, dest, rels, changed=(), d=None, left=None):
    """rels: the library's songs (checked()); changed: the ones whose tags changed since they were copied (their
    copy can be the same size and still the older file). Returns (files swapped for the library's own, doubles taken
    off, ones that couldn't be). d: the app folder: then only a file The Crate put there itself (usbcopy.py) is
    swapped or taken off; a file of his own under a song's name, or a song he keeps as another kind of file, stays.
    left: a set, given the songs whose swap waits (a DJ app open, the Mac's file doesn't play or was replaced since
    its safety check, Serato's cues kept, unreadable now, or it failed): their notes (details-changed.tsv) stay for
    the next run. With d, a swap is made only from the very file the safety check passed (approvals()), and only
    over a copy whose record says it is this very song (by its name now, or one it had before a move on the Mac:
    another song's copy renamed to its name on the USB is never taken for it)."""
    import layout  # (it uses this module too)
    swapped = off = stuck = 0
    spots = layout.where(dest)  # where each song sits when the USB is laid out in folders (layout.py)
    names, stems = {layout.cf(os.path.basename(r)) for r in rels}, {}
    for found in spots.values():
        for at, f in found:
            if at:
                stems.setdefault(layout.cf(os.path.splitext(f)[0]), []).append((at, f))
    folders = {}  # each folder on the USB, listed once
    def listed(folder):
        if folder not in folders:
            try:
                found = os.listdir(os.path.join(dest, folder))
            except OSError:
                found = []
            for f in found:
                h = os.path.join(dest, folder, f)
                if not f.startswith(HALF):
                    continue
                if not os.path.lexists(os.path.join(dest, folder, f[len(HALF):])):
                    usbcopy.mend(d, src, dest, h)  # (a rename cut half way: put back; one that can't be, left)
                elif stale(h):  # a swap cut short before its rename left it
                    try:
                        os.remove(h)
                    except OSError:
                        pass
            folders[folder] = [f for f in found if not f.startswith(".")]
        return folders[folder]
    usbcopy.pending(d, src, dest)  # (a swap's rename cut half way, anywhere on the USB: put back first)
    data = usbcopy.load(d) if d else None
    ours = lambda p: usbcopy.mine(d, dest, p, data)
    went = []

    def of(p, rel):  # rel, when the records prove the copy at p was that song's (else None: no name is proof)
        if not d:
            return None
        if not went:
            import dj
            went.append(dj.moves(d, src))
        n = lambda x: unicodedata.normalize("NFC", x or "")
        r, hops = n(((usbcopy.entry(data, dest).get("files") or {}).get(usbcopy.inside(dest, p)) or {}).get("rel")), 0
        while r and r != n(rel) and r in went[0] and hops < 20:
            r, hops = went[0][r], hops + 1
        return rel if r and r == n(rel) else None
    sums = usbcopy.retired_sums(d) if d else {}
    moves = rows(d, MOVES) if d else []
    ok = approvals(d, src) if d else None  # (only a file the safety check passed, as it is now, goes on the USB)
    left = set() if left is None else left
    for rel in rels:
        mine, p = os.path.join(src, rel), os.path.join(dest, layout.spot(spots, rel))
        due = False
        if size(p) >= 0 and size(mine) >= 0:
            if ours(p):
                # (the record must be this song's: a copy of another song renamed to this name stays as it is)
                due = older(d, dest, mine, p, rel in changed, data, sums) if not d or of(p, rel) else False
            elif proven(d, dest, p, rel, data, sums, moves):
                due = alike(mine, p)
                due = None if due is None else not due
        if due is None:
            left.add(rel)  # (unreadable now: looked at again next run)
        elif due:
            if ok is not None and rel not in ok:
                left.add(rel)  # (replaced since its safety check: it waits for the next one)
            elif d and not sound(d, mine):
                left.add(rel)  # (the Mac's file doesn't play through: left as it is, looked at next run)
            else:
                r = swap(dest, mine, p, d, rel, safe=ok.get(rel) if ok is not None else None)
                if r == KEPT:  # (not a problem with the USB: said as it is, looked at again next run)
                    left.add(rel)
                    print(f"{time.strftime('%F %R')}  USB: {os.path.basename(p)} not swapped for the Mac's newer "
                          "copy: Serato's cues and grid were changed on both, or can't go into it, so it stays as it is")
                elif r in (BUSY, WAIT):
                    left.add(rel)  # (a DJ app open: asked at each swap, so one opened during the batch stops the rest;
                    # or the Mac's file was replaced since its safety check: it waits for the next one)
                elif r:
                    swapped += 1
                    data = usbcopy.load(d) if d else None
                else:
                    left.add(rel)
                    stuck += 1
        folder, name = os.path.split(rel)
        stem = os.path.splitext(name)[0]
        for at in dict.fromkeys((folder, OLD)):
            for f in list(listed(at)):
                other, ext = os.path.splitext(f)
                if ext.lower() in AUDIO and same(other, stem) and not same(f, name) and \
                        size(os.path.join(src, at, f)) < 0 and size(os.path.join(dest, at, f)) >= 0 and \
                        ours(os.path.join(dest, at, f)):
                    if trash(dest, os.path.join(dest, at, f), d, of(os.path.join(dest, at, f), rel)):
                        off += 1
                    else:
                        stuck += 1
                    listed(at).remove(f)
        for at, f in list(stems.get(layout.cf(stem), [])):  # the same, in the layout's folders
            if not same(f, name) and layout.cf(f) not in names and size(os.path.join(dest, at, f)) >= 0 and \
                    ours(os.path.join(dest, at, f)):
                if trash(dest, os.path.join(dest, at, f), d, of(os.path.join(dest, at, f), rel)):
                    off += 1
                else:
                    stuck += 1
                stems[layout.cf(stem)].remove((at, f))
    return swapped, off, stuck


def another(src, rel, at, base):
    """Is the USB's place `at` (looked at for the thrown-back song rel) another library song's own copy? A place is
    looked at by the song's file name too (where it was copied flat, or filed into a layout folder), and the same
    song twice (twins.py) leaves a twin of that very name and size elsewhere on the Mac: the twin that stays keeps
    its copy. Only a top-level song is copied flat or filed by its name (layout.spot)."""
    if at == rel:
        return False
    mac = at if os.path.dirname(at) == OLD else base
    return mac != rel and size(os.path.join(src, mac)) >= 0


def tidy(d, src, dest):
    """Returns (thrown-back songs taken off the USB, songs moved in with the rest, ones that couldn't be moved,
    files swapped for the library's own, doubles taken off)."""
    import layout  # (it uses this module too)
    off = moved = stuck = 0
    if not os.path.isdir(dest):
        return 0, 0, 0, 0, 0
    import usbroles  # only your main USB or one you keep up to date (by its id, never its name)
    if not usbroles.guard(d, dest, "Tidying"):
        return 0, 0, 0, 0, 0
    spots = layout.where(dest)
    for was, now in rows(d, MOVED):
        a, b = inside(src, was), inside(src, now)
        if not a or not b or size(os.path.join(dest, a)) < 0:
            continue
        pa, pb = os.path.join(dest, a), os.path.join(dest, b)
        try:
            if not os.path.exists(pb):
                os.makedirs(os.path.dirname(pb), exist_ok=True)
                rename(pa, pb)
                if os.path.isfile(shadow(pa)):
                    rename(shadow(pa), shadow(pb))
                usbcopy.moved(d, dest, pa, pb, b)
                moved += 1
            elif size(pb) == size(pa) and not trash(dest, pa, d, b):  # there twice: one is enough
                stuck += 1
        except OSError:
            stuck += 1
    for a, b in rows(d, MOVES):  # moved inside the music folder on the Mac: the same move here, not a second copy
        if os.path.isabs(a) or os.path.isabs(b) or ".." in (a + os.sep + b).split(os.sep) or \
                os.path.lexists(os.path.join(src, a)):
            continue
        if size(os.path.join(src, b)) < 0:  # converted since (its FLAC an AIFF now): the move goes to that one
            stem = os.path.splitext(b)[0]
            b = next((stem + e for e in AUDIO if size(os.path.join(src, stem + e)) >= 0), "")
            if not b:
                continue
        pa = os.path.join(dest, layout.spot(spots, a))
        if size(pa) < 0:  # converted before it moved (the USB still has its FLAC): the move takes that one
            stem = os.path.splitext(a)[0]
            pa = next((p for p in (os.path.join(dest, layout.spot(spots, stem + e)) for e in AUDIO) if size(p) >= 0), pa)
        pb = os.path.join(dest, os.path.splitext(b)[0] + os.path.splitext(pa)[1])  # (the USB's file keeps its own kind)
        if size(pa) < 0 or os.path.lexists(pb):
            continue
        try:
            os.makedirs(os.path.dirname(pb), exist_ok=True)
            rename(pa, pb)
            if os.path.isfile(shadow(pa)):
                rename(shadow(pa), shadow(pb))
            usbcopy.moved(d, dest, pa, pb, b)
            moved += 1
        except OSError:
            stuck += 1
    for path, n in rows(d, THROWN):
        rel = inside(src, path)
        if not rel or not n.isdigit() or size(path) == int(n):  # (back on the Mac: you brought that file back)
            continue
        base = os.path.basename(rel)
        filed = [os.path.join(f, n) for f, n in spots.get(layout.cf(base), []) if f]  # in one of the layout's folders
        for at in dict.fromkeys((rel, base, os.path.join(OLD, base), *filed)):  # where it was, or where it moved to
            p = os.path.join(dest, at)
            if size(p) == int(n) and not another(src, rel, at, base):
                if trash(dest, p, d):
                    off += 1
                else:
                    stuck += 1
    import removed  # a song you took off the USB on the page (Remove from USB): its copy goes, the Mac keeps it
    for r in removed.load(d):
        if r["where"] != "usb" or not str(r.get("size", "")).isdigit():
            continue
        rel = inside(src, os.path.join(src, r["rel"]))
        if not rel:
            continue
        base = os.path.basename(rel)
        filed = [os.path.join(f, n) for f, n in spots.get(layout.cf(base), []) if f]
        for at in dict.fromkeys((rel, base, *filed)):
            p = os.path.join(dest, at)
            if size(p) == int(r["size"]) and not another(src, rel, at, base):
                if trash(dest, p, d):
                    off += 1
                else:
                    stuck += 1
    changed = {rel for rel, _ in rows(d, FILLED)}
    rels = checked(d, src)
    spots = layout.where(dest)
    usbcopy.seed(d, dest, src, {r: layout.spot(spots, r) for r in rels if r not in changed})  # (copies from before
    # the record was kept: only a file with the Mac file's very size and time, where The Crate put it)
    waits = set()
    swapped, twice, more = doubles(src, dest, rels, changed, d, waits)
    if changed - waits:  # the copies on this USB that are the library's file now: their notes go, the rest stay
        keep = [r for r in rows(d, FILLED) if r[0] not in changed or r[0] in waits]
        try:
            with open(os.path.join(d, FILLED), "w") as f:
                f.writelines("\t".join(r) + "\n" for r in keep)
        except OSError:
            pass
    old = os.path.join(dest, OLD)
    try:  # the old folder goes once nothing of anyone's is left in it
        left = os.listdir(old)
        if all(f in (".DS_Store", "._.DS_Store") for f in left):
            for f in left:
                os.remove(os.path.join(old, f))
            os.rmdir(old)
    except OSError:
        pass
    return off, moved, stuck + more, swapped, twice


def say(off, moved, stuck, swapped=0, twice=0):
    s = lambda n: "" if n == 1 else "s"
    parts = ([f"{off} song{s(off)} you threw back or removed taken off it (in the USB's Trash)"] if off else []) + \
            ([f"{moved} song{s(moved)} moved or renamed to match the Mac"] if moved else []) + \
            ([f"{swapped} song{s(swapped)} swapped for a better copy (your library's; the old one is in the USB's "
              "Trash)"] if swapped else []) + \
            ([f"{twice} double{s(twice)} taken off it (a song that was on it twice; in the USB's Trash)"]
             if twice else []) + \
            ([f"PROBLEM: {stuck} file{s(stuck)} couldn't be moved (is the USB locked or full?)"] if stuck else [])
    return "; ".join(parts)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    import decklock
    try:
        with decklock.held(os.path.join(sys.argv[1], ".dj.lock"), exclusive=True, what="Tidying the USB"):
            said = say(*tidy(*sys.argv[1:4]))
    except decklock.Busy:
        sys.exit(0)  # (said in dj.log; the next run tidies it)
    if said:
        print(f"{time.strftime('%F %R')}  USB: {said}")
