#!/usr/bin/env python3
"""Serato: The Crate's playlists as crates on the USB itself, so Serato shows them when the USB is plugged in.

Serato keeps the crates for music on a drive on that drive: one small file a crate in _Serato_/Subcrates, named
after the crate ("The Crate.crate"; a crate inside it is "The Crate%%House.crate"). A crate is a list of fields,
each a 4-letter name, its length (4 bytes, big end first) and its content; text is UTF-16, big end first; a
track is its path from the top of the drive, with no slash in front.
(Source: the open-source serato-tools library, github.com/bvandercar-vt/serato-tools. Serato publishes no
specification, and this was not tried in Serato itself: the songs are in a plain folder on the USB either way,
which Serato reads through its Files panel.)

Only The Crate's own crates are written ("The Crate" and the ones inside it); every other crate, and Serato's own
database on the drive, is left alone. A crate that already lists the same songs in the same order is left as it
is, so the columns and the sorting you set in Serato stay. The songs stay in their one folder on the USB
("SoundCloud Sync", or where place.py says); nothing is copied or moved. Standard library only.

  write(usb, songs, lists)    usb: where the USB is mounted; songs and lists as dj.py makes them

Serato keeps a song's cues in the song file, in its "Serato Markers2" tag (an ID3 GEOB frame in an MP3, AIFF or
WAV): "\x01\x01", then base64 (a line break every 72 letters, no "=" at the end, zeros to 470 bytes at least) of
"\x01\x01" and entries (a name, a zero, its length in 4 bytes big end first, its data) ending in a zero. A hot cue
is a "CUE" entry: 0, its pad (0-7), its time in ms (4 bytes), 0, its colour (RGB), 0 0, its name, 0. Every other
entry stays as it is. (Same source; also github.com/Holzhaus/serato-tags.) Needs mutagen (cues.py's Python).

  cues(path)                  {pad: {"ms", "name", "color"}}, or None for a file Serato's cues can't go in
  add_cues(path, {pad: cue})  puts them in, beside the ones there"""
import base64, os, struct, unicodedata

import place

FOLDER = "The Crate"
HEAD = "1.0/Serato ScratchLive Crate"
COLUMNS = ("song", "artist", "bpm", "key", "album", "length", "comment")
KINDS = (".mp3", ".m4a", ".mp4", ".flac", ".wav", ".aif", ".aiff", ".ogg", ".alac")  # what Serato plays

text = lambda s: s.encode("utf-16-be")
field = lambda name, data: struct.pack(">4sI", name.encode(), len(data)) + data


def crate(paths):
    """A crate file listing these tracks (paths from the top of the drive)."""
    out = field("vrsn", text(HEAD)) + field("osrt", field("tvcn", text("key")) + field("brev", b"\x00"))
    for c in COLUMNS:
        out += field("ovct", field("tvcn", text(c)) + field("tvcw", text("0")))
    return out + b"".join(field("otrk", field("ptrk", text(p))) for p in paths)


def fields(data):
    at = 0
    while at + 8 <= len(data):
        name, n = struct.unpack(">4sI", data[at:at + 8])
        yield name.decode("latin-1"), data[at + 8:at + 8 + n]
        at += 8 + n


def tracks(data):
    """The tracks a crate file lists, in its order."""
    return [v.decode("utf-16-be", "replace") for name, body in fields(data) if name == "otrk"
            for k, v in fields(body) if k == "ptrk"]


def safe(name):
    """A playlist's name as a crate's file name (a drive can't hold some signs in a name)."""
    out = "".join("-" if c in '\\/:*?"<>|%' or ord(c) < 32 else c for c in unicodedata.normalize("NFC", name))
    return out.strip(" .") or "Playlist"


def write(usb, songs, lists):
    """Returns what it did, or "" when the crates were already in step."""
    music = place.web(usb)  # The Crate's folder on this USB (place.py)
    path = lambda rel: music + "/" + unicodedata.normalize("NFC", rel).replace(os.sep, "/")
    at = {s["rel"]: s.get("at") or s["rel"] for s in songs}  # the folder each sits in on this USB (layout.py)
    there = {s["rel"] for s in songs if s["rel"].lower().endswith(KINDS)
             and os.path.isfile(os.path.join(place.folder(usb), at[s["rel"]]))}
    folder = os.path.join(usb, "_Serato_", "Subcrates")
    want = {FOLDER + ".crate": [path(at[s["rel"]]) for s in songs if s["rel"] in there]} if there else {}
    for name, items in lists if there else []:
        rels = [s["rel"] if isinstance(s, dict) else s for s in items]
        want[f"{FOLDER}%%{safe(name)}.crate"] = [path(at[r]) for r in rels if r in there]
    try:
        mine = [f for f in os.listdir(folder) if f == FOLDER + ".crate" or f.startswith(FOLDER + "%%")]
    except OSError:
        mine = []
    wrote = gone = 0
    for f in mine:
        if f not in want and f.endswith(".crate"):  # a playlist that is no more
            os.remove(os.path.join(folder, f))
            gone += 1
    for f, paths in want.items():
        file = os.path.join(folder, f)
        try:
            with open(file, "rb") as fh:
                same = tracks(fh.read()) == paths
        except OSError:
            same = False
        if not same:
            os.makedirs(folder, exist_ok=True)
            with open(file + ".tmp", "wb") as fh:
                fh.write(crate(paths))
            os.replace(file + ".tmp", file)
            wrote += 1
    if not wrote and not gone:
        return ""
    s = lambda n: "" if n == 1 else "s"
    return f'{len(there)} track{s(len(there))} in {len(want) - 1} crate{s(len(want) - 1)} in "{FOLDER}"' if want \
        else f'"{FOLDER}" taken out (no songs on the USB)'


# ---- cues in the song file (smart cues, cues.py) -----------------------------------------------------------------

MARKERS = "Serato Markers2"


def _id3(path):
    """The file's ID3 tags (mutagen) for the kinds Serato keeps its cues in an ID3 GEOB frame, else None."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError
        try:
            return ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
            tags.crate_new = True  # (the file had no tag: one written in grows it)
            return tags
    if ext in (".aif", ".aiff", ".wav"):
        from mutagen.aiff import AIFF
        from mutagen.wave import WAVE
        f = (AIFF if ext != ".wav" else WAVE)(path)
        if f.tags is None:
            f.add_tags()
            f.tags.crate_new = True
        return f.tags
    return None


def _entries(blob):
    """The entries of a Markers2 tag: [(name, data)]."""
    if not blob or blob[:2] != b"\x01\x01":
        return []
    text_ = blob[2:].split(b"\x00")[0].replace(b"\n", b"")
    text_ += b"A==" if len(text_) % 4 == 1 else b"=" * (-len(text_) % 4)
    data = base64.b64decode(text_)
    if data[:2] != b"\x01\x01":
        return []
    out, i = [], 2
    while i < len(data):
        j = data.find(b"\x00", i)
        if j <= i:
            break
        name = data[i:j].decode("utf-8", "replace")
        (n,) = struct.unpack(">I", data[j + 1:j + 5])
        out.append((name, data[j + 5:j + 5 + n]))
        i = j + 5 + n
    return out


def _blob(entries):
    data = b"\x01\x01" + b"".join(n.encode() + b"\x00" + struct.pack(">I", len(d)) + d for n, d in entries) + b"\x00"
    enc = base64.b64encode(data).rstrip(b"=")
    blob = b"\x01\x01" + b"\n".join(enc[i:i + 72] for i in range(0, len(enc), 72))
    return blob + b"\x00" * max(0, 470 - len(blob))


def _cue(data):
    pad, ms = data[1], struct.unpack(">I", data[2:6])[0]
    color = "#" + data[7:10].hex()
    name = data[12:].split(b"\x00")[0].decode("utf-8", "replace")
    return pad, {"ms": ms, **({"name": name} if name else {}), "color": color}


def cues(path):
    """The song's Serato hot cues: {pad: {"ms", "name"?, "color"}}; None for a file they can't be put in."""
    tags = _id3(path)
    if tags is None:
        return None
    frames = [f for f in tags.getall("GEOB") if f.desc == MARKERS]
    out = {}
    for name, data in _entries(frames[0].data if frames else b""):
        if name == "CUE" and len(data) >= 13:
            pad, cue = _cue(data)
            out[pad] = cue
    return out


def saved(path):
    """Everything Serato keeps in the song file (cues, loops, grid, overview...), to compare two copies; None for a
    file it can't be in."""
    tags = _id3(path)
    if tags is None:
        return None
    return {f.desc: _entries(f.data) if f.desc == MARKERS else f.data
            for f in tags.getall("GEOB") if f.desc.startswith("Serato")}


class NoRoom(Exception):
    """The tag has no spare room for the cues: the file would grow."""


def add_cues(path, new, same_size=False, replace=False):
    """Puts the hot cues in ({pad: {"ms", "name", "color"}}) on pads that are empty; everything else in the tag,
    and the rest of the file's tags, stay as they are. same_size: only in the tag's spare room, the file's size kept
    (else NoRoom, nothing written). replace: the given pads are set as given instead (None: the pad emptied)."""
    from mutagen.id3 import GEOB
    tags = _id3(path)
    frames = [f for f in tags.getall("GEOB") if f.desc == MARKERS]
    entries = _entries(frames[0].data if frames else b"")
    if not entries:
        entries = [("COLOR", b"\x00\xff\xff\xff"), ("BPMLOCK", b"\x00")]
    if replace:
        entries = [(n, d) for n, d in entries if not (n == "CUE" and len(d) >= 2 and d[1] in new)]
    used = {d[1] for n, d in entries if n == "CUE" and len(d) >= 2}
    for pad, v in sorted(new.items()):
        if v is None or pad in used or not 0 <= pad < 8:
            continue
        rgb = bytes.fromhex(v.get("color", "#cc0000")[1:7])
        entries.append(("CUE", b"\x00" + bytes([pad]) + struct.pack(">I", int(v["ms"])) + b"\x00" + rgb +
                        b"\x00\x00" + (v.get("name") or "").encode("utf-8") + b"\x00"))
    tags.delall("GEOB:" + MARKERS)
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=MARKERS, data=_blob(entries)))
    def room(info):
        if info.padding < 0:
            raise NoRoom(path)
        return info.padding
    if same_size and getattr(tags, "crate_new", False):
        raise NoRoom(path)
    tags.save(path, v2_version=3 if getattr(tags, "version", (2, 4, 0))[1] == 3 else 4,  # its ID3 version kept
              **({"padding": room} if same_size else {}))
