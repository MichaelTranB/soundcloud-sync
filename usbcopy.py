#!/usr/bin/env python3
"""Which files on each USB The Crate put there itself (usb-copied.json), so a change he made by hand there in Finder
is never undone: a song he deleted is not copied back, a file he moved or renamed is not moved back, and a file of
his own is never swapped or taken off.

usb-copied.json: {the stick (stick()): {"files": {place in The Crate's folder: {"rel": the song in the music folder, "size",
"mtime", "mac": [size, time] of the Mac's file it was copied from}}, "trashed": {place: when The Crate took it off}, "off": {rel: when he took it off by hand}}}

A file counts as The Crate's own only while it is at the place on record with the same size and time (rsync -a and
a move keep the time). A file never on record counts as The Crate's only when it sits where The Crate copies a song
(seed()) and has the very size and time of the Mac's file, or when its bytes are a file The Crate itself swapped out
on the Mac (retire(), crate-retired.tsv: the sha256 of each song file it swapped for a good or a better copy, taken
just before it went to the Trash). Anything else is his.

    usbcopy.py keep DIR SRC CRATE <list    # usb.sh: the "./rel" lines still to copy, without the songs he took off
    usbcopy.py note DIR SRC CRATE <copied  # usb.sh: after the copy, the files it just put there

Every change is read, made and written under LOCK (held()): usb.sh (keep, note) and dj.py (usb_tidy, layout,
follow) write it, and one must never put back an older copy over the other's.

Standard library only."""
import contextlib
import fcntl
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unicodedata

FILE = "usb-copied.json"
LOCK = ".usb-copied.lock"
RETIRED = "crate-retired.tsv"  # sha256, size, the song (its place in the music folder), day: retire()
HALF = ".crate-"  # a swap's new copy, written beside the song on the USB before it is renamed over it (usb_tidy)
SLACK = 2  # seconds: FAT32 keeps a file's time to 2 s


def nfc(s):
    return unicodedata.normalize("NFC", s)


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_held = threading.local()


@contextlib.contextmanager
def held(d):
    """The record's lock, for one read-change-write (taken again inside it, by the same thread, it is a no-op)."""
    k = os.path.realpath(d)
    got = getattr(_held, "dirs", None)
    if got is None:
        got = _held.dirs = {}
    if got.get(k):
        got[k] += 1
        try:
            yield
        finally:
            got[k] -= 1
        return
    with open(os.path.join(d, LOCK), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        got[k] = 1
        try:
            yield
        finally:
            got[k] = 0
            fcntl.flock(f, fcntl.LOCK_UN)


def save(d, data):
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".usb-copied-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, FILE))


def root(dest):
    p = os.path.abspath(dest)
    while not os.path.ismount(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    return p


def label(dest):
    """The USB's name (the drive The Crate's folder is on)."""
    return os.path.basename(root(dest)) or os.path.abspath(dest)


def volume(dest):
    """The drive by its name and size: two sticks called "NO NAME" of another size are told apart (one of the same
    size, or the same stick formatted again, by what is on it: keep())."""
    try:
        s = os.statvfs(root(dest))
        return f"{label(dest)}:{s.f_blocks * s.f_frsize}"
    except OSError:
        return label(dest)


def mark(dest):
    """The id in The Crate's note in its folder (.thecrate, place.py / usb_ask.py): that very stick, "" without."""
    try:
        with open(os.path.join(dest, ".thecrate")) as f:
            return next((x.strip()[:64] for x in f if x.strip() and not x.startswith("was: ")), "")
    except (OSError, ValueError):
        return ""


def ident(dest):
    """This stick, by what a rename in Finder leaves as it is: the id in The Crate's note in its folder (mark()),
    else when that folder was made (born()), else (a drive that keeps no such time) its name and size."""
    m = mark(dest)
    if m:
        return "id:" + m
    b = born(dest)
    return f"born:{b!r}" if b is not None else volume(dest)


def key(data, dest):
    """Which record is this stick's: by ident(); (the one it has now, the one it moves to)."""
    want, b = ident(dest), born(dest)
    # (kept by when its folder was made before it had a note; by its name and size, or its name, before that)
    for k in (want, f"born:{b!r}" if b is not None else "", volume(dest), label(dest)):
        if k and k in data and (k == want or not k.startswith("id:")):
            return k, want
    return want, want


def entry(data, dest):
    """This stick's record, read only ({} when there is none, or it is another stick's: stale())."""
    s = data.get(key(data, dest)[0]) or {}
    return {} if s and stale(s, dest) else s


def stick(data, dest):
    k, want = key(data, dest)
    if k != want and k in data:
        data[want] = data.pop(k)
    s = data.setdefault(want, {})
    for k in ("files", "trashed", "off"):
        s.setdefault(k, {})
    fresh(s, dest)
    return s


def inside(dest, p):
    rel = os.path.relpath(os.path.normpath(p), os.path.normpath(dest))
    return "" if rel == "." or rel.startswith("..") or os.path.isabs(rel) else nfc(rel)


def stat(p):
    try:
        st = os.stat(p)
        return st.st_size, int(st.st_mtime)
    except OSError:
        return -1, 0


def matches(e, p):
    size, mtime = stat(p)
    return size >= 0 and size == e.get("size") and abs(mtime - int(e.get("mtime") or 0)) <= SLACK


def mine(d, dest, p, data=None):
    """Is the file at p (inside dest) the very file The Crate put there?"""
    if not d:
        return True  # (no record asked for: a caller of old, a test)
    data = load(d) if data is None else data
    e = entry(data, dest).get("files", {}).get(inside(dest, p))
    return bool(e) and matches(e, p)


def known(d, dest, p, data=None):
    """Is there any record of The Crate's own at the place p? (A file it never put there is his.)"""
    if not d:
        return True
    data = load(d) if data is None else data
    return inside(dest, p) in entry(data, dest).get("files", {})


def put(d, dest, p, rel, data=None, mac=None, sig=None):
    """p (inside dest) is The Crate's copy of the song rel, as it is now. mac: the Mac's file it was copied from, so
    a later swap of that file on the Mac (a good copy for a damaged one, a better copy) is known (usb_tidy.older).
    sig: instead of mac, what the Mac's file was when the copy was made ({"mac": [size, time], "mf": its Serato
    frames}: a swap put right after an unplug, swapping()), so a Mac file changed again since is still seen as newer.
    Serato's frames in both copies are noted too, as a whole ("uf", "mf") and each by its name ("ufs", "mfs"), so a
    later swap knows which side changed each one."""
    if not d:
        return
    if data is None:
        with held(d):
            data = load(d)
            if put(d, dest, p, rel, data, mac, sig):
                save(d, data)
        return
    s = stick(data, dest)
    size, mtime = stat(p)
    if size < 0:
        return False
    at = inside(dest, p)
    s["files"][at] = {"rel": nfc(rel), "size": size, "mtime": mtime}
    if sig and sig.get("mac"):
        s["files"][at]["mac"] = list(sig["mac"])
        if sig.get("mf") is not None:
            s["files"][at]["mf"] = sig["mf"]
        if sig.get("mfs") is not None:
            s["files"][at]["mfs"] = dict(sig["mfs"])
    elif mac and stat(mac)[0] >= 0:
        s["files"][at]["mac"] = list(stat(mac))
        f = serato_sum(mac)
        if f is not None:
            s["files"][at]["mf"] = f
        f = serato_sums(mac)
        if f is not None:
            s["files"][at]["mfs"] = f
    u = serato_sum(p) if "mf" in s["files"][at] else None
    if u is not None:
        s["files"][at]["uf"] = u
    u = serato_sums(p) if "mfs" in s["files"][at] else None
    if u is not None:
        s["files"][at]["ufs"] = u
    s["trashed"].pop(at, None)
    s.get("for", {}).pop(at, None)
    s["off"].pop(nfc(rel), None)
    (s.get("swap") or {}).pop(at, None)
    return True


def _id3_chunk(f, big, n):
    """Where the ID3 tag in a WAV's or AIFF's "id3 " chunk starts (its chunks walked from the 12-byte header, as
    usb_tidy._serato and mutagen do); None: it has no such chunk."""
    import struct
    at = 12
    while at + 8 <= n:
        f.seek(at)
        c = f.read(8)
        if len(c) < 8:
            break
        size = struct.unpack(">I" if big else "<I", c[4:])[0]
        if c[:4].lower() == b"id3 ":
            return at + 8
        at += 8 + size + (size & 1)
    return None


def frames(p):
    """The Serato frames (GEOB "Serato ...") in an MP3's ID3 tag, or the ID3 chunk of a WAV or AIFF (where Serato
    keeps them in those: serato._id3), as their bytes, sorted; None when it can't tell (not one of those with an
    ID3v2.3/2.4 tag, or unreadable). An MP3 with no tag at all (its sound straight from the start), or a WAV or AIFF
    with no ID3 chunk, has none: []."""
    import struct
    try:
        with open(p, "rb") as f:
            head, lead = f.read(12), False
            if head[:4] in (b"RIFF", b"FORM") and head[8:12] in (b"WAVE", b"AIFF", b"AIFC"):
                at = _id3_chunk(f, head[:4] == b"FORM", os.fstat(f.fileno()).st_size)
                if at is None:
                    return []  # (no ID3 chunk: no Serato frames)
                f.seek(at)
                head = f.read(10)
            else:
                head = head[:10]
                if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
                    return []  # (an MPEG frame first: no ID3v2 tag, no Serato frames)
                f.seek(10)
                lead = True
            if len(head) < 10 or head[:3] != b"ID3" or head[3] not in (3, 4):
                return None
            z = head[6:10]
            tag = f.read((z[0] << 21) | (z[1] << 14) | (z[2] << 7) | z[3])
            if lead:  # (an ID3 tag at the file's start: what comes after it)
                f.seek(10 if head[5] & 0x10 else 0, 1)
                if f.read(4) == b"fLaC":
                    return None  # (a FLAC behind an ID3 tag: Serato keeps its cues in the FLAC's own comments,
                    # which these frames don't hold, so it can't be told)
    except OSError:
        return None
    v4, at, out = head[3] == 4, 0, []
    try:
        if head[5] & 0x40:  # (an extended header first)
            n = struct.unpack(">I", tag[:4])[0]
            at = ((n >> 24 & 127) << 21 | (n >> 16 & 127) << 14 | (n >> 8 & 127) << 7 | n & 127) if v4 else n + 4
        while at + 10 <= len(tag) and tag[at:at + 1] != b"\x00":
            n = struct.unpack(">I", tag[at + 4:at + 8])[0]
            if v4:
                n = (n >> 24 & 127) << 21 | (n >> 16 & 127) << 14 | (n >> 8 & 127) << 7 | n & 127
            body = tag[at + 10:at + 10 + n]
            if tag[at:at + 4] == b"GEOB" and any(w in body[:400] for w in SERATO_WORDS):
                out.append(body)
            at += 10 + n
    except struct.error:
        return None
    return sorted(out)


SERATO_WORDS = tuple("Serato".encode(e) for e in ("latin-1", "utf-16-le", "utf-16-be"))  # (a frame's description:
# ID3 keeps it in Latin-1, UTF-8 or UTF-16 either way round)


def _text(body, enc, at):
    """One encoded, ended string in an ID3 frame's body from at: (its bytes, where the next starts)."""
    if enc in (1, 2):  # (UTF-16: ended by two zero bytes on a character's boundary)
        i = at
        while True:
            j = body.index(b"\x00\x00", i)
            if (j - at) % 2 == 0:
                return body[at:j], j + 2
            i = j + 1
    j = body.index(b"\x00", at)
    return body[at:j], j + 1


def desc(body):
    """A GEOB frame's description ("Serato Markers2"), or None when its body can't be read."""
    try:
        enc = body[0]
        at = body.index(b"\x00", 1) + 1  # (its MIME type, always Latin-1)
        _, at = _text(body, enc, at)  # (its file name)
        d, _ = _text(body, enc, at)
        return d.decode({0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}[enc])
    except (IndexError, ValueError, KeyError, UnicodeDecodeError):
        return None


def geob_data(body):
    """A GEOB frame's own bytes, after its MIME type, file name and description (a tag saved again may write those
    in another text encoding); None when its body can't be read."""
    try:
        enc = body[0]
        at = body.index(b"\x00", 1) + 1
        _, at = _text(body, enc, at)
        _, at = _text(body, enc, at)
        return body[at:]
    except (IndexError, ValueError, KeyError):
        return None


def serato_frames(p):
    """Serato's frames in p's tag, each by its own name: {"Serato Markers2": its bytes, ...}; None when it can't tell.
    Each frame is told apart, so a swap takes each from the side that changed it (usb_tidy.carry)."""
    f = frames(p)
    if f is None:
        return None
    out = {}
    for body in f:
        k = desc(body)
        if k is None:
            return None
        out.setdefault(k, body)
    return out


def serato_sums(p):
    """A short sum of each of Serato's frames in p's tag, by its name ({} for none; None when it can't tell)."""
    f = serato_frames(p)
    return None if f is None else {k: hashlib.sha256(v).hexdigest()[:16] for k, v in f.items()}


def serato_sum(p):
    """A short sum of the Serato frames in p's tag ("" for none; None when it can't tell): which side changed them."""
    f = frames(p)
    return None if f is None else hashlib.sha256(b"".join(len(x).to_bytes(4, "big") + x for x in f)).hexdigest()[:16]


def signed(src):
    """What the Mac's file src is now, as a copy record keeps it (put(sig=)): {"mac": [size, time], "mf": its Serato
    frames' sum, "mfs": each one's}; None when it can't be read."""
    n = stat(src) if src else (-1, 0)
    if n[0] < 0:
        return None
    e = {"mac": list(n)}
    f = serato_sum(src)
    if f is not None:
        e["mf"] = f
    f = serato_sums(src)
    if f is not None:
        e["mfs"] = f
    return e


def swapping(d, dest, p, digest, src=None, rel=None, sig=None):
    """A swap's new copy, whole and checked, is about to be renamed over the file at p: its sha256 noted first, with
    what the Mac's file (src) was then and the song it is (rel), so a rename cut half way (on FAT and exFAT the old
    name goes before the new one comes) is put right as that copy, from that Mac file (mend(), pending()). sig: what
    the Mac's file was when the copy was made from it (signed()), instead of reading src again."""
    if not d or not digest:
        return
    e = {"sha": digest}
    e.update(sig or signed(src) or {})
    if rel:
        e["rel"] = nfc(rel)
    with held(d):
        data = load(d)
        stick(data, dest).setdefault("swap", {})[inside(dest, p)] = e
        save(d, data)


def mend(d, src, dest, half, data=None):
    """A swap's new copy (HALF + the song's name) whose song is gone from beside it: the rename over it was cut half
    way (an unplug on FAT or exFAT, where the old name is taken away before the new one is made). When its bytes
    are the copy the swap checked (swapping()) or the Mac's own file, it is renamed into the song's place and noted
    as The Crate's; else it is left as it is (never deleted: it may be all that is left of the song). True: put back.
    data: the record, already held and loaded by the caller (it saves it)."""
    folder, name = os.path.split(half)
    p = os.path.join(folder, name[len(HALF):])
    if not d or not name.startswith(HALF) or len(name) == len(HALF) or os.path.lexists(p) or not os.path.isfile(half):
        return False
    with held(d):
        own = data is None
        data = load(d) if own else data
        s = stick(data, dest)
        at = inside(dest, p)
        j = (s.get("swap") or {}).get(at)
        j = {"sha": j} if isinstance(j, str) else (j or {})  # (a note from before it kept more than the sha256)
        rel = j.get("rel") or (s["files"].get(at) or {}).get("rel") or nfc(name[len(HALF):])
        mac = os.path.join(src, rel) if src else ""
        h = sha(half)
        noted = bool(h) and h == j.get("sha")
        if not h or not (noted or mac and stat(mac)[0] == stat(half)[0] and sha(mac) == h):
            return False
        try:
            os.rename(half, p)
        except OSError:
            return False
        if noted and j.get("mac"):  # (the copy is of the Mac's file as it was then: a newer one since still follows)
            put(d, dest, p, rel, data, sig=j)
        else:
            put(d, dest, p, rel, data, mac=mac if mac and os.path.isfile(mac) else None)
        if own:
            save(d, data)
    return True


def unswap(d, dest, p):
    """A swap stopped before its rename (swapping() noted it): its note goes, the file at p as it was."""
    if not d:
        return
    with held(d):
        data = load(d)
        if (stick(data, dest).get("swap") or {}).pop(inside(dest, p), None) is not None:
            save(d, data)


def pending(d, src, dest, data=None):
    """Every swap whose rename was cut half way, wherever on the USB it was (a layout folder, a copy with no record
    of its own): put back from the swap notes (mend()), before anything decides what is missing. A swap cut after
    its rename but before its record (put()): the file at p is the noted copy, so it is recorded as that copy, made
    from the Mac's file as it was then (never left as an old record a newer Mac file wouldn't follow). Returns how
    many."""
    if not d:
        return 0
    n = 0
    with held(d):
        own = data is None
        data = load(d) if own else data
        swaps = stick(data, dest).get("swap") or {}
        for at in list(swaps):
            p = os.path.join(dest, at)
            half = os.path.join(os.path.dirname(p), HALF + os.path.basename(p))
            if not os.path.lexists(p):
                if os.path.isfile(half) and mend(d, src, dest, half, data):
                    n += 1
                continue
            j = swaps[at]
            j = {"sha": j} if isinstance(j, str) else (j or {})
            if os.path.lexists(half):
                continue  # (a swap may be under way: its rename not made yet)
            h = sha(p) if j.get("sha") else ""
            if j.get("sha") and not h:
                continue  # (can't be read now, an unplug: the note stays, looked at again next run)
            if j.get("sha") and h == j["sha"]:
                s = stick(data, dest)
                rel = j.get("rel") or (s["files"].get(at) or {}).get("rel") or nfc(os.path.basename(p))
                if j.get("mac"):
                    put(d, dest, p, rel, data, sig=j)
                else:
                    put(d, dest, p, rel, data, mac=os.path.join(src, rel) if src else None)
                n += 1
            else:
                swaps.pop(at, None)  # (stopped before its rename: the old song still there)
                n += 1
        if own and n:
            save(d, data)
    return n


def moved(d, dest, a, b, rel=None):
    """The Crate moved its file from a to b (both inside dest)."""
    if not d:
        return
    with held(d):
        data = load(d)
        s = stick(data, dest)
        e = s["files"].pop(inside(dest, a), None)
        back = s["trashed"].pop(inside(dest, b), None)  # a song lives there again: no deck row there may go now
        s.get("for", {}).pop(inside(dest, b), None)
        if e is None:
            if back is not None:
                save(d, data)
            return
        if rel:
            e["rel"] = nfc(rel)
        size, mtime = stat(b)
        e.update(size=size, mtime=mtime) if size >= 0 else None
        s["files"][inside(dest, b)] = e
        save(d, data)


def sha(p):
    """The file's sha256 ("" when it can't be read)."""
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
    except OSError:
        return ""
    return h.hexdigest()


def retire(d, path, rel):
    """The Mac's song file at path (rel in the music folder) is about to be swapped out for another copy (a good copy
    for one that doesn't play through, a better copy): its bytes noted, so the USB's copy of it, with no record of
    its own (copied before the record was kept, or moved since), is known as The Crate's and follows (retired()).
    Never stops the swap: a note that can't be written (a full Mac, a locked file) is said on stderr, False."""
    if not d:
        return False
    try:
        n, h = stat(path)[0], sha(path)
        if n < 0 or not h:
            return False
        with held(d):
            with open(os.path.join(d, RETIRED), "a") as f:
                f.write(f"{h}\t{n}\t{nfc(rel)}\t{time.strftime('%Y-%m-%d')}\n")
        return True
    except (OSError, ValueError) as e:
        print(f"{time.strftime('%F %R')}  USB: {os.path.basename(path)}'s swap couldn't be noted ({e!r}); its old "
              "copy on a USB stays as it is", file=sys.stderr)
        return False


def named(rel):
    """How a song's file is told apart by its place: each folder and the file name, NFC, any case."""
    return tuple(x.casefold() for x in nfc(rel).replace("\\", "/").split("/") if x not in ("", "."))


def same_song(a, b):
    """Two places (named(), each from the music folder itself: soulseek.py's folder is it) that are one song: the very
    same, every folder too. A shorter place is never the tail of a longer one ("Intro.mp3" is not "Sets/B/Intro.mp3"),
    nor are folders that differ one song by its file name alone."""
    return len(a) > 0 and a == b


def retired(d, p, names, sums=None):
    """Are the file's bytes one The Crate swapped out on the Mac (retire()) for a song of one of these places (named():
    the song it would be replaced with, and the places it had before a move)? A match against another song's old
    bytes (another file of the same name in another folder included) is no proof. Only a file of a size on that list
    is read. sums: retired_sums(d), read once by a caller that asks for many files."""
    sums = retired_sums(d) if sums is None else sums
    n = stat(p)[0]
    if n not in sums:
        return False
    whose = sums[n].get(sha(p))
    return bool(whose) and any(same_song(w, named(x)) for w in whose for x in names)


def retired_sums(d):
    """{size: {sha256: {named(song's place)}}} from crate-retired.tsv."""
    out = {}
    try:
        with open(os.path.join(d, RETIRED), errors="replace") as f:
            for line in f:
                h, n, rel, *_ = line.rstrip("\n").split("\t") + ["", ""]
                if len(h) == 64 and n.isdigit() and rel:
                    out.setdefault(int(n), {}).setdefault(h, set()).add(named(rel))
    except (OSError, TypeError):
        pass
    return out


def trashed(d, dest, p, rel=None):
    """The Crate took the file at p off the USB (to its Trash): a deck's row for it may go. rel: the song it was a
    spare copy of, which stays (usb_tidy: the same song twice, or as another kind of file): its rows go to that."""
    if not d:
        return
    with held(d):
        data = load(d)
        s = stick(data, dest)
        at = inside(dest, p)
        s["files"].pop(at, None)
        s["trashed"][at] = int(time.time())
        if rel:
            s.setdefault("for", {})[at] = nfc(rel)
        else:
            s.get("for", {}).pop(at, None)
        save(d, data)


def back(d, dest, p):
    """The file at p is in its place again (an Undo): no longer one The Crate took off."""
    if not d:
        return
    with held(d):
        data, at = load(d), inside(dest, p)
        if at not in entry(data, dest).get("trashed", {}):
            return
        s = stick(data, dest)
        s["trashed"].pop(at)
        s.get("for", {}).pop(at, None)
        save(d, data)


def taken(d, dest):
    """The places (inside dest) of the files The Crate itself took off the USB."""
    return entry(load(d), dest).get("trashed", {}) if d else {}


def took(d, dest, at):
    """Did The Crate itself take the file at this place (inside dest) off the USB?"""
    return nfc(at) in taken(d, dest)


def took_for(d, dest, at):
    """The song a file The Crate took off was a spare copy of (trashed(rel)), or ""."""
    return (entry(load(d), dest).get("for") or {}).get(nfc(at), "") if d and at else ""


def seed(d, dest, src, places):
    """Files on record from before this record was kept: a file at the place The Crate put a song ({rel: place
    inside dest}) with the Mac file's very size and time is The Crate's copy. Anything else stays his."""
    if not d:
        return 0
    with held(d):
        return _seed(d, dest, src, places)


def _seed(d, dest, src, places):
    data = load(d)
    s = stick(data, dest)
    n = 0
    for rel, at in places.items():
        at = nfc(at)
        if at in s["files"]:
            continue
        p = os.path.join(dest, at)
        size, mtime = stat(p)
        msize, mmtime = stat(os.path.join(src, rel))
        if size >= 0 and size == msize and abs(mtime - mmtime) <= SLACK:
            s["files"][at] = {"rel": nfc(rel), "size": size, "mtime": mtime, "mac": [msize, mmtime]}
            n += 1
    if n:
        save(d, data)
    return n


def where(d, dest, rel):
    """Where The Crate's copy of rel sits on this USB by the record, when it is still there as put: else ""."""
    s = entry(load(d), dest) if d else {}
    for at, e in s.get("files", {}).items():
        if e.get("rel") == nfc(rel) and matches(e, os.path.join(dest, at)):
            return at
    return ""


AUDIO = (".mp3", ".flac", ".wav", ".aif", ".aiff", ".m4a", ".aac", ".ogg", ".opus", ".alac")


def files(dest):
    """Every song file in The Crate's folder on the USB: {place: size} (not the "All songs" copies)."""
    out = {}
    for root, dirs, fs in os.walk(dest):
        dirs[:] = [x for x in dirs if not x.startswith(".") and not (root == dest and x == "All songs")]
        for f in fs:
            if not f.startswith(".") and f.lower().endswith(AUDIO):
                p = os.path.join(root, f)
                out[inside(dest, p)] = stat(p)[0]
    return out


def find(found, size, name, taken=()):
    """A deck's row whose file is gone: the one file in The Crate's folder (files()) with its very size that no
    other row holds, the one of the same name first. "" when there is none, or more than one (then nothing moves)."""
    cands = [at for at, n in found.items() if n == size and size and size > 0 and at not in taken]
    named = [at for at in cands if os.path.basename(at).casefold() == nfc(name).casefold()]
    return named[0] if len(named) == 1 else cands[0] if len(cands) == 1 else ""


def keep(d, src, dest, rels):
    """usb.sh: of the songs not on the USB (by name), the ones to copy. A song The Crate copied here before and
    whose file is gone was taken off by hand (or moved or renamed: then its record follows the file, found by its
    size and time); it is not copied back. Returns (to copy, taken off by hand just now, followed)."""
    follow(d, src)
    with held(d):
        return _keep(d, src, dest, rels)


def _keep(d, src, dest, rels):
    data = load(d)
    pending(d, src, dest, data)  # (a swap's rename cut half way, anywhere on the USB: put back before what's missing)
    s = stick(data, dest)
    by_rel = {}
    for at, e in s["files"].items():
        by_rel.setdefault(e.get("rel"), []).append(at)
    loose = None
    out, off, followed = [], [], 0
    for rel in rels:
        r = nfc(rel)
        if r in s["off"]:
            continue
        ats = by_rel.get(r, [])
        if not ats:
            out.append(rel)
            continue
        for a in ats:  # (a swap's rename cut half way: its checked new copy put back in the song's place first)
            q = os.path.join(dest, a)
            if not os.path.lexists(q):
                mend(d, src, dest, os.path.join(os.path.dirname(q), HALF + os.path.basename(q)), data)
        if any(matches(s["files"][a], os.path.join(dest, a)) for a in ats):
            continue  # still there (in a folder where() doesn't look)
        if loose is None:  # every file in The Crate's folder that is not on record: where a moved one could be
            recorded = set(s["files"])
            loose = {}
            for root, dirs, files in os.walk(dest):
                dirs[:] = [x for x in dirs if not x.startswith(".") and not (root == dest and x == "All songs")]
                for f in files:
                    if f.startswith("."):
                        continue
                    p = os.path.join(root, f)
                    at = inside(dest, p)
                    if at not in recorded:
                        loose.setdefault(stat(p), []).append(at)
        e = s["files"][ats[0]]
        found = loose.get((e["size"], int(e["mtime"])), []) or \
            [a for k, v in loose.items() if k[0] == e["size"] and abs(k[1] - int(e["mtime"])) <= SLACK for a in v]
        if len(found) == 1:  # moved or renamed by hand: the record follows it, and The Crate never moves it back
            for a in ats:
                s["files"].pop(a, None)
            e["his"] = True
            s["files"][found[0]] = e
            loose = {k: [a for a in v if a != found[0]] for k, v in loose.items()}
            followed += 1
            continue
        for a in ats:
            s["files"].pop(a, None)
        s["off"][r] = int(time.time())
        off.append(rel)
    save(d, data)
    return out, off, followed


def born(dest):
    """When The Crate's folder on the stick was made: a stick of the same name, or this one formatted again, has
    another (its folder is made anew)."""
    try:
        return os.stat(dest).st_birthtime or None  # (0: a drive that keeps no such time)
    except (OSError, AttributeError):
        return None


def stale(s, dest):
    """Is this record another stick's under this one's name and size (or this stick's before it was formatted
    again)? Told by when The Crate's folder was made (born()); a record from before that was kept, by not one of
    its files being on the stick. With The Crate's note in the folder it is that very stick: the record stands."""
    if not (s.get("files") or s.get("off") or s.get("trashed")) or mark(dest):
        return False
    was, b = s.get("born"), born(dest)
    if was is not None:
        return b is not None and was != b
    return bool(s.get("files")) and not present(dest, s["files"])


def fresh(s, dest):
    """A stale() record is let go, so the new stick gets every song and nothing on it counts as "taken off by
    hand"; the record then carries when this stick's folder was made."""
    if stale(s, dest):
        s["files"], s["trashed"], s["off"] = {}, {}, {}
        s.pop("for", None)
    b = born(dest)
    if b is not None and (s["files"] or s["off"] or s["trashed"] or os.path.isdir(dest)):
        s["born"] = b


def present(dest, files):
    """Is any file on record still on the stick, where it was put or anywhere in The Crate's folder?"""
    if any(matches(e, os.path.join(dest, at)) for at, e in files.items()):
        return True
    sizes = {}
    for root_, dirs, fs in os.walk(dest):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in fs:
            if not f.startswith("."):
                sizes.setdefault(stat(os.path.join(root_, f)), True)
    return any((e.get("size"), int(e.get("mtime") or 0) + dt) in sizes
               for e in files.values() for dt in range(-SLACK, SLACK + 1))


def moves(d, src):
    """Songs whose file moved on the Mac, oldest first: [(was, is)], both inside the music folder. From the notes
    dj.py keeps (dj-moved.tsv: a move in Finder or by the page; dj-converted.tsv: FLAC to AIFF and back;
    soulseek-moved.tsv: Soulseek's old folder flattened)."""
    out = []
    for name in ("soulseek-moved.tsv", "dj-moved.tsv", "dj-converted.tsv"):
        try:
            with open(os.path.join(d, name)) as f:
                rows = f.read().splitlines()
        except OSError:
            continue
        for line in rows:
            a, b = (line.split("\t") + [""])[:2]
            if not a or not b:
                continue
            a, b = (os.path.relpath(x, src) if os.path.isabs(x) else x for x in (a, b))
            if not a.startswith("..") and not b.startswith(".."):
                out.append((nfc(a), nfc(b)))
    return out


def follow(d, src):
    """A song that moved on the Mac is the same song on every stick: what The Crate copied of it, and that he took
    it off one by hand, go with it (else a song he deleted from a USB would come back under its new name, and a
    copy he renamed there would be copied a second time). Only where the old file is gone from the Mac."""
    if not d:
        return 0
    with held(d):
        return _follow(d, src)


def _follow(d, src):
    data, n = load(d), 0
    for a, b in moves(d, src):
        if os.path.lexists(os.path.join(src, a)) or not os.path.lexists(os.path.join(src, b)):
            continue
        for s in data.values():
            if not isinstance(s, dict):
                continue
            off = s.get("off", {})
            if a in off:
                off.setdefault(b, off.pop(a))
                n += 1
            for e in s.get("files", {}).values():
                if e.get("rel") == a:
                    e["rel"] = b
                    n += 1
    if n:
        save(d, data)
    return n


def note(d, src, dest, rels):
    """usb.sh: the files rsync just copied (rels as they sit in the music folder and here). The Mac's file is noted
    as the one copied only while it still is (rsync -a gives the copy its size and time; FAT keeps times to 2
    seconds): one changed during the batch is noted without it, so its newer file still follows. Where the times
    differ inside those 2 seconds (FAT's rounding, or a rewrite at the same size a second after the copy), the bytes
    are compared: only the very file copied is noted. One whose bytes differ (or couldn't be compared) is noted as
    made from an earlier Mac file than this one, so the next tidy compares them again and swaps it when they differ.
    A USB file replaced while this looked (in Finder, say) is not noted at all: it is never taken for The Crate's."""
    import filecmp
    sigs = {}
    # (every USB file as first looked at, all before any bytes are compared: one replaced while an earlier one is
    # read is then seen as replaced. Checked again under the lock)
    seen = {rel: which_file(os.path.join(dest, rel)) for rel in rels}
    for rel in rels:  # (read before the record's lock is taken: comparing bytes can take a while)
        p, mac = os.path.join(dest, rel), os.path.join(src, rel)
        (a, at), sig = stat(p), signed(mac)
        if not sig or a < 0 or a != sig["mac"][0] or abs(at - sig["mac"][1]) > SLACK:
            continue
        if at != sig["mac"][1]:
            try:
                same = filecmp.cmp(p, mac, shallow=False)
            except OSError:
                same = None
            if not same or list(stat(mac)) != sig["mac"]:
                # (not the Mac's file as it is now, or not known to be: a copy of an earlier one, the copy's own size
                # and time. usb_tidy.older then reads both again and swaps it if they differ)
                sigs[rel] = {"mac": [a, at]}
                continue
        sigs[rel] = sig  # (the Mac's file as it was when it was found to be the very file copied)
    with held(d):
        data = load(d)
        for rel in rels:
            p = os.path.join(dest, rel)
            if seen[rel] is None or which_file(p) != seen[rel]:
                continue  # (gone or replaced since it was looked at: not The Crate's copy to note)
            put(d, dest, p, rel, data, sig=sigs.get(rel))
        save(d, data)


def which_file(p):
    """Which file is at p: its size, time to the nanosecond and file number (None: nothing readable there)."""
    try:
        st = os.stat(p)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev


def lines(f):
    for l in f:
        l = l.rstrip("\n")
        if l.startswith("./"):
            l = l[2:]
        if l:
            yield l


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "keep":
        d, src, dest = sys.argv[2:5]
        out, off, followed = keep(d, src, dest, list(lines(sys.stdin)))
        sys.stdout.writelines(f"./{r}\n" for r in out)
        if off or followed:
            with open(os.path.join(d, "usb.log"), "a") as f:
                if off:
                    f.write(f"{time.strftime('%F %R')}  USB \"{label(dest)}\": {len(off)} song"
                            f"{'' if len(off) == 1 else 's'} you took off it by hand stay"
                            f"{'s' if len(off) == 1 else ''} off (copy one back in Finder to have it again): "
                            + ", ".join(os.path.basename(r) for r in off[:5]) + ("..." if len(off) > 5 else "") + "\n")
                if followed:
                    f.write(f"{time.strftime('%F %R')}  USB \"{label(dest)}\": {followed} song"
                            f"{'' if followed == 1 else 's'} you moved or renamed on it left where you put "
                            f"{'it' if followed == 1 else 'them'}\n")
    elif len(sys.argv) == 5 and sys.argv[1] == "note":
        d, src, dest = sys.argv[2:5]
        note(d, src, dest, [r for r in lines(sys.stdin) if not r.endswith("/")])
    else:
        sys.exit(__doc__)
