"""The sound in a song file, apart from its tags: two files with the same prints() hold the very same recording,
sample for sample, whatever their titles, covers, comments and dates say (a downloader writes the time it ran into a
comment, so two downloads of one song differ by a few bytes and nothing you can hear).

  mp3        everything between the tags in front (ID3v2) and behind (ID3v1, APE, Lyrics3)
  m4a, mp4   the sound itself (mdat) and the tables that time it; never the titles
  flac       the stream's own description and its frames
  wav, aiff  the format and the samples

What can't be read that way counts whole, tags and all, so it is only ever the same as an exact copy. Read only."""
import hashlib, os, re, struct

HEAD = 1 << 26  # (the largest table of an m4a read at once)
SMALL = 1024  # (less sound than this isn't a song: the whole file counts)
GAPS = re.compile(rb"iTunSMPB.{0,64}?((?: ?[0-9A-F]{8}){3} ?[0-9A-F]{16})", re.S)  # (where the sound starts and ends)


def _at(f, at, n):
    f.seek(at)
    return f.read(n)


def _gaps(tags):
    m = GAPS.search(tags.replace(b"\0", b""))  # (as UTF-16 it has a zero between each letter)
    return m.group(1).strip() if m else b""


def _mp3(f, size):
    a, z, tags = 0, size, b""
    while True:
        h = _at(f, a, 10)
        if h[:3] != b"ID3" or len(h) < 10 or max(h[6:10]) > 127:
            break
        n = (h[6] << 21 | h[7] << 14 | h[8] << 7 | h[9]) + (20 if h[5] & 0x10 else 10)
        tags += _at(f, a, min(n, HEAD))
        a += n
    while z - a > 160:
        if _at(f, z - 128, 3) == b"TAG":
            z -= 128
            if z - a > 227 and _at(f, z - 227, 4) == b"TAG+":
                z -= 227
            continue
        t, to = _at(f, z - 32, 32), z
        if t[:8] == b"APETAGEX":
            n, flags = struct.unpack("<I", t[12:16])[0], struct.unpack("<I", t[20:24])[0]
            to = z - n - (32 if flags >> 31 else 0)
        elif t[-9:] == b"LYRICS200" and t[-15:-9].isdigit():
            to = z - int(t[-15:-9]) - 15
        if not a <= to < z:  # (no such tag, or its size is broken: what is there counts as sound)
            break
        z = to
    s = _at(f, a, 2)
    if len(s) < 2 or s[0] != 0xFF or s[1] & 0xE0 != 0xE0:
        return None
    return [(a, z)], _gaps(tags)


def _flac(f, size):
    if _at(f, 0, 4) != b"fLaC":
        return None
    at, info = 4, None
    while True:
        h = _at(f, at, 4)
        if len(h) < 4:
            return None
        n = int.from_bytes(h[1:], "big")
        if h[0] & 0x7F == 0:
            info = (at + 4, at + 4 + n)
        at += 4 + n
        if h[0] & 0x80:
            break
    return ([info, (at, size)], b"") if info else None


def _chunks(f, size, big):
    """A wav's or an aiff's parts: {name: (from, to)}; None when one doesn't fit the file."""
    out, at = {}, 12
    while at + 8 <= size:
        h = _at(f, at, 8)
        n = struct.unpack(">I" if big else "<I", h[4:])[0]
        if at + 8 + n > size:
            return None
        out.setdefault(h[:4], (at + 8, at + 8 + n))
        at += 8 + n + (n & 1)
    return out


def _wav(f, size):
    h = _at(f, 0, 12)
    got = _chunks(f, size, False) if h[:4] == b"RIFF" and h[8:] == b"WAVE" else None
    return ([got[b"fmt "], got[b"data"]], b"") if got and b"fmt " in got and b"data" in got else None


def _aiff(f, size):
    h = _at(f, 0, 12)
    got = _chunks(f, size, True) if h[:4] == b"FORM" and h[8:] in (b"AIFF", b"AIFC") else None
    return ([got[b"COMM"], got[b"SSND"]], h[8:]) if got and b"COMM" in got and b"SSND" in got else None


def _atoms(read, a, z):
    """[(name, its body's start, its end)] of an m4a's boxes from a to z."""
    out = []
    while a + 8 <= z:
        h = read(a, 16)
        n, name, b = struct.unpack(">I", h[:4])[0], h[4:8], a + 8
        if n == 1:
            n, b = struct.unpack(">Q", h[8:16])[0], a + 16
        elif n == 0:
            n = z - a
        if n < b - a or a + n > z:
            raise ValueError("a box that doesn't fit")
        out.append((name, b, a + n))
        a += n
    return out


TABLES = (b"elst", b"stsd", b"stts", b"ctts", b"stsc", b"stsz", b"stz2", b"sgpd", b"sbgp")
INTO = (b"trak", b"mdia", b"minf", b"stbl", b"edts")


def _m4a(f, size):
    top = _atoms(lambda a, n: _at(f, a, n), 0, size)
    names = [n for n, _, _ in top]
    if b"moof" in names or names.count(b"moov") != 1 or b"mdat" not in names:
        return None
    sound = [(a, z) for n, a, z in top if n == b"mdat"]
    a, z = next((a, z) for n, a, z in top if n == b"moov")
    if z - a > HEAD:
        return None
    moov, key = _at(f, a, z - a), []

    def place(o):  # (where in the sound a piece starts, however long the titles before it are)
        into = 0
        for a, z in sound:
            if a <= o < z:
                return into + o - a
            into += z - a
        raise ValueError("a piece outside the sound")

    def walk(a, z):
        for name, b, e in _atoms(lambda at, n: moov[at:at + n], a, z):
            d = moov[b:e]
            if name in INTO:
                key.append(name)
                walk(b, e)
            elif name in (b"mvhd", b"mdhd"):  # (its dates are left out: only how fast it runs and how long)
                key.append(name + (d[20:32] if d[0] else d[12:20]))
            elif name == b"tkhd":
                key.append(name + d[1:4])
            elif name == b"hdlr":
                key.append(name + d[8:12])
            elif name in TABLES:
                key.append(name + d)
            elif name in (b"stco", b"co64"):
                n, w = struct.unpack(">I", d[4:8])[0], 4 if name == b"stco" else 8
                at = struct.unpack(f">{n}{'I' if w == 4 else 'Q'}", d[8:8 + n * w])
                key.append(b"at" + b"".join(struct.pack(">Q", place(o)) for o in at))
    walk(0, len(moov))
    return sound, b"|".join(key) + _gaps(moov)


READ = {".mp3": _mp3, ".flac": _flac, ".wav": _wav, ".aif": _aiff, ".aiff": _aiff, ".m4a": _m4a, ".mp4": _m4a}


def parts(f, path):
    """(where the sound is in this open file [(from, to)], what else tells two sounds apart)."""
    size = os.fstat(f.fileno()).st_size
    try:
        got = READ[os.path.splitext(path)[1].lower()](f, size)
    except (KeyError, ValueError, IndexError, struct.error):
        got = None
    if got and sum(z - a for a, z in got[0]) >= SMALL and all(0 <= a <= z <= size for a, z in got[0]):
        return got
    return [(0, size)], b"whole"


def like(path):
    """What two files must share to be worth reading right through: how much sound there is, and a few bytes from
    the middle of it (songs of one length are common; this reads a few KB of each)."""
    with open(path, "rb") as f:
        where, key = parts(f, path)
        a, z = max(where, key=lambda p: p[1] - p[0])
        mid = _at(f, (a + z) // 2, min(4096, z - (a + z) // 2))
    n = sum(z - a for a, z in where)
    return f"{n}:{hashlib.sha256(mid + key).hexdigest()[:16]}" if n else ""


def prints(path):
    """[the sound's fingerprint, the whole file's], in one read."""
    with open(path, "rb") as f:
        where, key = parts(f, path)
        whole, sound, at = hashlib.sha256(), hashlib.sha256(key), 0
        f.seek(0)
        for b in iter(lambda: f.read(1 << 20), b""):
            whole.update(b)
            for a, z in where:
                a, z = max(a, at), min(z, at + len(b))
                if a < z:
                    sound.update(b if z - a == len(b) else b[a - at:z - at])
            at += len(b)
    return [sound.hexdigest(), whole.hexdigest()]
