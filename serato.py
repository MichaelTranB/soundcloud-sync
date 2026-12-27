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
database on the drive, is left alone. A crate he made inside "The Crate", a song he put in or took out of one of
The Crate's crates, and a crate of The Crate's he deleted all stay as he left them (ledger.py); a crate is written
only when its songs change, and then only its track lines, so the columns and the sorting set in Serato stay. The songs stay in their one folder on the USB
("SoundCloud Sync", or where place.py says); nothing is copied or moved. Standard library only.

  write(usb, songs, lists, app)  usb: where the USB is mounted; songs and lists as dj.py makes them; app: The Crate's folder

Serato keeps a song's cues in the song file, in its "Serato Markers2" tag (an ID3 GEOB frame in an MP3, AIFF or
WAV): "\x01\x01", then base64 (a line break every 72 letters, no "=" at the end, zeros to 470 bytes at least) of
"\x01\x01" and entries (a name, a zero, its length in 4 bytes big end first, its data) ending in a zero. A hot cue
is a "CUE" entry: 0, its pad (0-7), its time in ms (4 bytes), 0, its colour (RGB), 0 0, its name, 0. Every other
entry stays as it is. (Same source; also github.com/Holzhaus/serato-tags.) Needs mutagen (cues.py's Python).

  cues(path)                  {pad: {"ms", "name", "color"}}, or None for a file Serato's cues can't go in
  add_cues(path, {pad: cue})  puts them in, beside the ones there
  carry(old, new)             everything of Serato's in one copy's tag into another copy of the song (usb_tidy.swap)

    python3 serato.py carry OLD NEW"""
import base64, hashlib, json, os, re, struct, sys, unicodedata

import place

FOLDER = "The Crate"
HEAD = "1.0/Serato ScratchLive Crate"
COLUMNS = ("song", "artist", "bpm", "key", "album", "length", "comment")
KINDS = (".mp3", ".m4a", ".mp4", ".flac", ".wav", ".aif", ".aiff", ".ogg", ".alac")  # what Serato plays

text = lambda s: s.encode("utf-16-be")
field = lambda name, data: struct.pack(">4sI", name.encode(), len(data)) + data


def _folded(*a, **k):
    """Sync history notes a merge's or a forget's own (safesync.folded): the sync's Undo leaves it as it is."""
    try:
        import safesync
    except ImportError:
        return
    safesync.folded(*a, **k)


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


def library(usb, old=False):
    """Which Serato library this is, for its record (ledger.py): this stick's (usbcopy.ident(): its name changed in
    Finder, it is the same stick), and this _Serato_ folder's (made again by Serato, or the stick formatted, it is a
    new library: The Crate's folder of crates is made afresh). `old`: the name it had before (by the stick's name
    and size), read once and moved over."""
    import usbcopy
    try:
        born = repr(os.stat(os.path.join(usb, "_Serato_")).st_birthtime)
    except (OSError, AttributeError):
        born = "new"
    at = place.folder(usb)
    return f"serato@{usbcopy.volume(at) if old else usbcopy.ident(at)}@{born}"


SHIFT = 26 * 3600  # (the farthest two clocks are apart: UTC-12 to UTC+14)


def _off(a, b):
    """How far one birth time is from another, in whole milliseconds (None: either isn't one)."""
    try:
        return round((float(a) - float(b)) * 1000)
    except ValueError:
        return None


def shifted(d, key):
    """This library's record kept under another name that is only a clock shift of this one: the same stick, its
    _Serato_ folder's birth time off by whole quarter hours, at most a day apart. A FAT stick keeps local time with
    no time zone, so the Mac reads the folder's birth time an hour off after a daylight-saving or time zone change
    (or another disk driver): the same folder, which a stick formatted or Serato made again never is but by a
    1-in-900 chance (Dec 22: the Lexar's crates under two names, each run undoing the other's). The stick by The
    Crate's note on it ("id:"), or by when The Crate's folder was made ("born:"), read off by the very same shift;
    one known only by its name and size is never joined (another stick like it could be)."""
    import ledger
    stick, _, born = key.rpartition("@")
    kind, _, made = stick.partition("@")[2].partition(":")
    if kind not in ("id", "born") or _off(born, 0) is None:
        return []
    out = []
    for k in ledger.load(d):
        a, _, b = k.rpartition("@")
        gap = _off(b, born)
        if k == key or gap is None or not 0 < abs(gap) <= SHIFT * 1000 or gap % 900_000:
            continue
        if a == stick if kind == "id" else (a.partition("@")[2].partition(":")[0] == "born"
                                             and _off(a.partition("@")[2].partition(":")[2], made) == gap):
            out.append(k)
    return sorted(out)


def joined(lib, others):
    """One record from this library's records under clock-shifted names (shifted()). Each ran in turn and took
    what the other wrote for his edits: a song either of them put in a crate is The Crate's; a song he took out,
    or an order of his, only if every record that knows the crate saw it; the place a song was written at, the
    songs seen and the crates made, from all of them."""
    import copy
    lib = copy.deepcopy(lib)
    for o in others:
        o = o if isinstance(o, dict) else {}
        if not lib:
            lib = copy.deepcopy(o)
            continue
        lists = lib.setdefault("lists", {})
        for n, e in o.get("lists", {}).items():
            if n not in lists:
                lists[n] = copy.deepcopy(e)
                continue
            m = lists[n]
            m["ours"] = sorted(set(m.get("ours", [])) | set(e.get("ours", [])))
            m["dropped"] = sorted(set(m.get("dropped", [])) & set(e.get("dropped", [])))
            m.setdefault("alt", []).append(list(e.get("last") or []))
            if not e.get("his"):
                m.pop("his", None)
        lib["made"] = sorted(set(lib.get("made", [])) | set(o.get("made", [])))
        if "seen" in lib or "seen" in o:
            lib["seen"] = sorted(set(lib.get("seen", [])) | set(o.get("seen", [])))
        lib["paths"] = {**o.get("paths", {}), **lib.get("paths", {})}
        for k in ("order", "mine"):
            if k not in lib and k in o:
                lib[k] = copy.deepcopy(o[k])
    return lib


def record(d, usb):
    """This library's record: (the name it is kept under from now on, the name it was found under, the record,
    the other names of it that join it and go)."""
    import ledger
    name = library(usb)
    was = ledger.find(d, name, library(usb, old=True))
    also = [k for k in shifted(d, name) if k != was]
    lib = joined(ledger.one(d, was), [ledger.one(d, k) for k in also]) if also else ledger.one(d, was)
    return name, was, lib, also

# ---- a crate line whose file The Crate renamed on the USB (in a layout folder) ----------------------------------

_BY = re.compile(r"\s*(?:&|,|;|\s(?:x|feat\.?|ft\.?|featuring|with)\s)\s*", re.I)
_fold = lambda s: " ".join(unicodedata.normalize("NFC", str(s or "")).casefold().split())


def _artists(s):
    """The people a name credits, in any order: "A & B" and "B, A" are the same two."""
    return frozenset(a for a in (_fold(x) for x in _BY.split(str(s or ""))) if a)


def names_of(app, rels=(), songs=()):
    """{song: {"pairs": {(artists, title)}, "now": {title}}}: the artists and title each source states together (its
    file name "Artist - Title", its tags: The Crate's analysis, or the song's own; a title tag that reads "Artist -
    Title" counts as both); "now": the title its file name and tags give today. Titles and artists are never taken
    from two different sources: a file named "B - Home" tagged "A", "Home (Extended Mix)" is neither A's "Home" nor
    B's "Home (Extended Mix)". Nor from the names it went by (names.json): those keep artists and titles apart, so
    which went together isn't known. "loose": the same with a song's own details as the library had them when it
    left the Mac (removed.json): those may be filled in from its file name, so they only ever make a match unsure."""
    def read(name):
        try:
            with open(os.path.join(app, name)) as f:
                got = json.load(f)
            return got if isinstance(got, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}
    cache = read("dj-analysis.json") if app else {}
    out = {}
    for r, s in [(r, {}) for r in rels] + [(s["rel"], s) for s in songs]:
        a = cache.get(r) if isinstance(cache.get(r), dict) else {}
        got = out.setdefault(r, {"pairs": set(), "now": set(), "loose": {"pairs": set(), "now": set()}})
        x, sep, t = os.path.splitext(os.path.basename(r))[0].partition(" - ")
        own = _fold(t if sep else x)
        for g in (got, got["loose"]):
            g["now"].add(own)
            if sep and _artists(x) and own:
                g["pairs"].add((_artists(x), own))
        for x, t, gs in ((a.get("artist"), a.get("title"), (got, got["loose"])),
                         (s.get("artist"), s.get("title"), (got["loose"],))):
            if not t:
                continue
            # (a title tag that is the file's own title, dashes and all, is that title; else "Artist - Title")
            y, sep, t2 = str(t).partition(" - ")
            sep = sep and _fold(t) != own
            t = _fold(t2 if sep else t)
            for g in gs:
                g["now"].add(t)
                for who in (_artists(y) if sep else None, _artists(x)):
                    if who and t:
                        g["pairs"].add((who, t))
    return out


def renamed(here, places, moves, follow, names):
    """The one song a crate line whose file is gone now is under another name in the very same folder on the USB,
    or "": by The Crate's own record of the rename (moves: {old: new}, dj.moves; follow(old): the song the record
    leads to, or ""), its old file name in that folder, for a song straight in the music folder renamed to another
    there; else by the same kind of file there whose file name and tags give the line's title (mix and all), with one
    source (names_of) naming the line's artists with it ("Dr. Fresch & Capochino - Frostbite.mp3" is "Dr. Fresch - Frostbite.mp3" whose artists are
    "Dr. Fresch, Capochino"). `here`: the line's place inside The Crate's folder on the USB; places: {song: its place
    there}; names(): names_of() for those songs. Two songs that fit, or none: "" (never a guess)."""
    n = lambda s: unicodedata.normalize("NFC", s or "").replace(os.sep, "/")
    here = n(here)
    folder, base = os.path.dirname(here), os.path.basename(here).casefold()
    near = {r: n(p) for r, p in places.items() if os.path.dirname(n(p)).casefold() == folder.casefold()}
    # (only a song straight in the music folder is filed by its name, and only in The Crate's own layout folders:
    # the one folder, EDM, Other, No genre yet and a genre in one; a copy he moved into a folder of his own isn't)
    import layout
    parts = [p for p in folder.split("/") if p]
    if not near or len(parts) > 2 or parts and layout.cf(parts[0]) not in layout.tops():
        return ""
    # (a record of a song straight in the music folder on the Mac renamed to another one straight there: only such
    # songs are filed in a layout folder by their name, layout.plain; one in a folder of its own sits at its own
    # place, which follow(here) finds. So "Album/01 Intro.mp3" renamed is never the line of another "01 Intro.mp3"
    # filed here, and "01 Intro.mp3" renamed "Album B/Outro.mp3" never settles "Album B/01 Intro.mp3")
    # (a record that leads elsewhere, or anywhere unsure, is evidence too: then the line stays, whatever names say)
    if here.casefold() in {n(a).casefold() for a in moves}:  # (a USB's names, as the lookups here, by case alone too)
        return ""
    recs = [a for a in moves if "/" not in n(a) and n(a).casefold() == base]
    if recs:
        hit = {follow(a) for a in recs}
        k = hit.pop() if len(hit) == 1 else ""
        return k if k in near and "/" not in n(k) else ""
    stem, ext = os.path.splitext(os.path.basename(here))
    who, sep, title = stem.partition(" - ")
    who, title = _artists(who), _fold(title)
    if not sep or not who or not title:
        return ""
    # (its file name's own title and its tags' too, mix and all: "Frostbite (Extended Mix)" tagged "Frostbite" is
    # another cut; and one source that names those artists with that title)
    named = lambda p: _fold((lambda t: t[2] if t[1] else t[0])(os.path.splitext(os.path.basename(p))[0].partition(" - ")))
    known = names()
    # (a song's saved details, as the library had them when it left the Mac, never make a match alone: one that
    # names another title, "Home (Extended Mix)", rules it out)
    fits = lambda k: bool(k) and k["now"] == {title} and k["loose"]["now"] == {title} and (who, title) in k["pairs"]
    could = lambda k: bool(k) and title in k["loose"]["now"] and (who, title) in k["loose"]["pairs"]
    hit = [r for r, p in near.items() if os.path.splitext(p)[1].lower() == ext.lower() and named(p) == title
           and could(known.get(r))]
    return hit[0] if len(hit) == 1 and fits(known.get(hit[0])) else ""


GONE = "gone:"  # a crate line whose file The Crate took off the USB: it goes


def settles(usb, app, src, f, memo=None):
    """Would write() settle a crate line to f, a file gone from The Crate's folder on this USB (point it at its song,
    or let it go)? By write()'s own proofs, read only (a song: its file in the music folder src): the place The
    Crate wrote that song at before, its records of every step from that place, a spare copy it took off for a song
    that stays, a file it took off with no song of that name left on the USB, a song renamed in that very folder
    (renamed(), with every song of the library at its place on the USB and its tags, as write() sees them). memo: a
    {} kept across calls (health.py: the library read once). health.py: any other line is his."""
    import dj, ledger, usbcopy
    if not app:
        return False
    crate = place.folder(usb)
    here = unicodedata.normalize("NFC", os.path.relpath(f, crate))
    if here.startswith(".."):
        return False
    song = lambda r: bool(r) and not r.startswith("path:") and os.path.isfile(os.path.join(src, r))
    line = unicodedata.normalize("NFC", os.path.relpath(f, usb)).replace(os.sep, "/")
    led = os.path.join(app, "")
    memo = {} if memo is None else memo
    if "lib" not in memo:  # (read once for every line)
        memo["lib"] = record(led, usb)[2]
    lib = memo["lib"]
    paths = lib.get("paths", {}) if isinstance(lib, dict) else {}
    full = dj.moves(app, src)

    def deck():  # (the deck's songs where they sit on the USB, read once)
        if "at" not in memo:
            memo["at"], memo["kept"] = deck_at(app, src, crate)
        return memo["at"]

    def on_usb(r):  # (write()'s own "there": a kind of file Serato plays, a song of the deck, its file at its place
        # on the USB; any other the writer leaves the line waiting for, so it isn't settled)
        at = deck()
        r = {unicodedata.normalize("NFC", k): k for k in at}.get(unicodedata.normalize("NFC", r or ""))
        return bool(r) and r.lower().endswith(KINDS) and os.path.isfile(os.path.join(crate, at[r]))

    def follow(r, moved=False):  # the song r is, or "" (moved: only by a record of a step from r, never a name alone)
        r, hops = unicodedata.normalize("NFC", r or ""), 0
        while r and (not song(r) or (moved and not hops)) and r in full and hops < 20:
            r, hops = full[r], hops + 1
        return r if song(r) and (hops > 0 or not moved) else ""
    # (in write()'s own order; a song found whose file isn't on the USB yet: its line waits as it is, not settled)
    for p in (paths.get(line), paths.get("/" + line)):
        if follow(p):
            return on_usb(follow(p))
    if usbcopy.took(app, crate, here):
        import twins
        keep = twins.stay(twins.handed(app), here)
        if song(keep):
            return on_usb(keep)
        keep = follow(usbcopy.took_for(app, crate, here))
        if keep:
            return on_usb(keep)
        name = os.path.basename(here).lower()
        for at, _, files in os.walk(crate):  # (a song of that name on the USB: the line stays, his)
            if any(n.lower() == name for n in files):
                return False
        return True
    keep = follow(here, moved=True)
    if not keep:  # (renamed in its folder on the USB: write()'s own renamed(), the deck's songs where they sit)
        deck()
        nf = {unicodedata.normalize("NFC", r): r for r in memo["at"]}

        def to(r):  # (write()'s own follow: along the records to a song of the deck, its file on the Mac or not)
            r, hops = unicodedata.normalize("NFC", r or ""), 0
            while r and (r not in nf or not hops) and r in full and hops < 20:
                r, hops = full[r], hops + 1
            return nf[r] if r in nf and hops else ""

        def names():
            if "names" not in memo:
                memo["names"] = deck_names(app, memo["at"], memo["kept"])
            return memo["names"]
        if here in {unicodedata.normalize("NFC", p) for p in memo["at"].values()}:
            return False  # (write() keeps a line at a song's own place as that song's: it waits for its file)
        keep = to(here) or renamed(here, memo["at"], full, to, names)
        return bool(keep) and keep.lower().endswith(KINDS) and os.path.isfile(os.path.join(crate, memo["at"][keep]))
    return on_usb(keep)


def deck_at(app, src, crate):
    """({song: its place on this USB}, [songs kept on the USB only]): the songs a deck run hands write(), where they
    sit, read only (Health), as dj._once picks and dj.place places them: the library (dj.tracks), but for the ones
    kept off the USB (Remove from USB), with the ones removed from the Mac only whose file is on it; each at its
    layout place, else where The Crate's record found its copy."""
    import dj, layout, removed, usbcopy
    nfc = lambda r: unicodedata.normalize("NFC", r)
    rels = dj.tracks(app, src)
    have = {nfc(r) for r in rels}
    kept = [s for s in removed.kept(app) if nfc(s["rel"]) not in have]
    off = removed.off_usb(app)
    rels = [r for r in rels if nfc(r) not in off]  # (kept off the USB: never looked for)
    # (the copy the deck run picks, The Crate's own over one he put in another folder: layout.arrange)
    at = layout.places(crate, rels + [s["rel"] for s in kept], d=app)
    at = {r: at.get(r, r) for r in rels + [s["rel"] for s in kept]}
    by = None
    for r, p in at.items():
        if not os.path.isfile(os.path.join(crate, p)):
            if by is None:  # (The Crate's record of its copies, read once: usbcopy.where for each song)
                by = {}
                for q, e in usbcopy.entry(usbcopy.load(app), crate).get("files", {}).items():
                    if isinstance(e, dict) and e.get("rel"):
                        by.setdefault(e["rel"], []).append((q, e))
            at[r] = next((q for q, e in by.get(nfc(r), []) if usbcopy.matches(e, os.path.join(crate, q))), "") or p
    kept = [s for s in kept if os.path.isfile(os.path.join(crate, at[s["rel"]]))]
    keep = set(rels) | {s["rel"] for s in kept}  # (made once: a song at a time it would be quadratic, Codex)
    return {r: p for r, p in at.items() if r in keep}, kept


def deck_names(app, at, kept):
    """names_of() for write()'s songs, the same in write() and settles(): a song by its file name and its tags in
    The Crate's analysis, one kept on the USB only by the details the library had when it left."""
    mine = {s["rel"] for s in kept}
    return names_of(app, rels=[r for r in at if r not in mine], songs=kept)


def seal(folder, files):
    """What The Crate last wrote in its own crates for your playlists: {file: [the tracks it listed]}. The tracks
    only, never the file's bytes or times: Serato re-saves a crate for its columns and sorting, and a FAT32 stick's
    times move with the time zone, and neither makes a crate any less The Crate's."""
    out = {}
    for f in files:
        try:
            with open(os.path.join(folder, f), "rb") as fh:
                out[f] = tracks(fh.read())
        except OSError:
            continue
    return out


def sealed(folder, rec, tops, made):
    """Whether the crate named in `rec` as The Crate's own for your playlists is still the one it wrote. A crate is
    only a name: one you made after deleting ours, with the same name, must never be taken for ours. Ours while any
    crate in it that The Crate wrote is still there and holds at least half the tracks it last wrote there (one is
    enough: a song you add or take out in Serato leaves it ours); else it is yours, left as it is. (One we last wrote
    empty: ours while it is still empty.) A folder with none of ours left in it is never kept on record (write()), so
    an empty seal is never trusted. True when there is nothing to check (no crate of ours on record, or none of that
    name here now). A record from before the seal was kept is taken as ours once, and sealed then. "seal" (true)
    when a crate of it matched what The Crate wrote: only then is the folder proven ours."""
    f = rec.get("folder") or {}
    if f.get("id") is None or f["id"] not in tops or "seal" not in f:
        return True
    now = seal(folder, [n for n in f["seal"] if n in made])
    for n, was in f["seal"].items():
        if not isinstance(was, list):  # (sealed by an earlier test build: taken once, sealed again)
            return True
        if n not in now:
            continue
        was, has = set(was), set(now[n])
        if (not has) if not was else 2 * len(was & has) >= len(was):
            return "seal"  # (matched by what it wrote: write() may tidy that folder away once it is empty)
    return False


def own_again(app, was, lib, current, want, then):
    """The Crate's own songs a record lost while their line waited for its file (before a waiting line stayed its
    song's: the crate then read as changed by you for good, new songs at its end): its own again. Each only where the
    records kept with every sync (safesync.begin) show it The Crate's own there, then its line waiting, and there
    ever since with no song of the crate moved. Anything else may be an edit of yours and stays as it is.
    `then`(line, that record): the song it is now, by its place or one The Crate took its file off."""
    import glob, ledger, safesync
    want, states = {f: set(rs) for f, rs in want}, []
    for f, keys in current:
        e = lib.get("lists", {}).get(f) or {}
        lost = set(keys) & want.get(f, set()) - set(e.get("ours", []))
        if not e or e.get("his") or not lost:
            continue
        states = states or [lib] + [ledger.one(d, was) for d in sorted(
            glob.glob(os.path.join(glob.escape(safesync._root(app)), "[0-9]*", "crate")), reverse=True)]
        own, waited, has = set(), set(), set(keys)
        for rec in states:  # (the newest first)
            v = rec.get("lists", {}).get(f) or {}
            last = [then(k, rec) for k in v.get("last", [])]
            held = set(last)
            lost &= held
            has -= set(e.get("ours", [])) - held  # (put in again by The Crate since: where it was before is no edit)
            both = held & has  # (worked out once: a crate can hold thousands)
            if not lost or v.get("his") or [k for k in last if k in both] != [k for k in keys if k in both]:
                break
            ours = {then(k, rec) for k in v.get("ours", [])}
            own |= lost & ours & waited
            lost -= ours
            waited = {s for s, k in zip(last, v["last"]) if s in lost and k.startswith("path:")}
        if own:
            song, e["ours"] = {k: then(k, lib) for k in e["last"]}, sorted(own.union(e.get("ours", [])))
            e["last"] = [song[k] if song[k] in own else k for k in e["last"]]


def orders_there(usb, songs, lists, app):
    """The order of each of The Crate's crates on this USB now (listorder.read), read only. None without Serato."""
    import listorder
    folder = os.path.join(usb, "_Serato_", "Subcrates")
    if not os.path.isdir(folder):
        return None
    music, nf = place.web(usb), lambda p: unicodedata.normalize("NFC", p)
    _, _, lib, _ = record(os.path.join(app, ""), usb)
    rel_of = dict(lib.get("paths", {}))  # (where it wrote each song before, then where each sits now)
    rel_of.update({music + "/" + nf(s.get("at") or s["rel"]).replace(os.sep, "/"): s["rel"] for s in songs})
    current, when = [], {}
    for name in lists:
        f = f"{FOLDER}%%{safe(name)}.crate"
        try:
            with open(os.path.join(folder, f), "rb") as fh:
                keys = [rel_of.get(nf(p)) or "path:" + nf(p) for p in tracks(fh.read())]
            when[f] = os.path.getmtime(os.path.join(folder, f))
        except OSError:
            continue
        current.append((f, keys))
    got = listorder.read(lib, current, {k: k for _, ks in current for k in ks if not k.startswith("path:")}, when)
    return {n: got[f] for n in lists for f in [f"{FOLDER}%%{safe(n)}.crate"] if f in got}


def write(usb, songs, lists, app=None, src=None, mine=(), order=None):
    """Returns what it did, or "" when the crates were already in step. `app`: The Crate's own folder, where it keeps
    what it put in each crate (ledger.py), so a crate he made, a song he added to or took out of one of The Crate's
    crates, and a crate of The Crate's he deleted all stay as he left them. `mine`: your own playlists
    (myplaylists.deck: [(id, name, [rels])]), as crates in their own "My playlists" crate (ledger.mine).
    `order`: {list: [rels]}, the order he gave a list in any library (listorder.py)."""
    import usbroles  # only your main USB or one you keep up to date (by its id, never its name)
    if not usbroles.guard(app or os.path.dirname(os.path.abspath(__file__)), usb, "Serato"):
        return ""
    music = place.web(usb)  # The Crate's folder on this USB (place.py)
    path = lambda rel: music + "/" + unicodedata.normalize("NFC", rel).replace(os.sep, "/")
    at = {s["rel"]: s.get("at") or s["rel"] for s in songs}  # the folder each sits in on this USB (layout.py)
    there = {s["rel"] for s in songs if s["rel"].lower().endswith(KINDS)
             and os.path.isfile(os.path.join(place.folder(usb), at[s["rel"]]))}
    folder = os.path.join(usb, "_Serato_", "Subcrates")
    want = [(FOLDER + ".crate", [s["rel"] for s in songs])] if there else []
    for name, items in lists if there else []:
        want.append((f"{FOLDER}%%{safe(name)}.crate", [s["rel"] if isinstance(s, dict) else s for s in items]))
    # a crate's songs by the song (rel), so a song moved between folders on the USB stays the same song;
    # a path no song of the library sits at is kept as it is
    # A line at a place The Crate itself moved the song from (a layout switch, a move on the Mac followed here, a
    # FLAC made an AIFF, a name made USB-safe) is that song still, by proof only: the places it wrote before (the
    # ledger's "paths"), its own records of every step from that very place (dj.py), a spare copy it took off for
    # a song that stays (usbcopy.took_for). Never by a file name alone: two songs may share one ("01 Intro.mp3").
    import ledger
    serato_dir = os.path.join(usb, "_Serato_")
    led = os.path.join(app or serato_dir, "")
    name, was, lib, also = record(led, usb) if app else (library(usb), library(usb), {}, [])
    rel_of = {path(at[r]): r for r in at}
    went = []

    nf = {unicodedata.normalize("NFC", r): r for r in at}  # (a song's name however its file spells it)
    known = []
    names = lambda: known[0] if known else known.append(deck_names(app, at, [s for s in songs if s.get("kept")])) \
        or known[0]

    def follow(r, moved=False):  # the song a place is, along The Crate's records of what it moved or renamed
        if not went:             # (dj.py), or ""; moved: only by a record of a step from r (a name alone: "")
            import dj
            went.append(dj.moves(app, src) if app else {})
        r, hops = unicodedata.normalize("NFC", r or ""), 0
        while r and (r not in nf or (moved and not hops)) and r in went[0] and hops < 20:
            r, hops = went[0][r], hops + 1
        return nf[r] if r in nf and (hops or not moved) else ""
    # (a place it wrote a song at before: that song, or where the records say it went since)
    wrote_at = {p: follow(r) for p, r in lib.get("paths", {}).items() if follow(r)}
    by_name = {}
    for r in at:
        by_name.setdefault(os.path.basename(at[r]).lower(), []).append(r)
    roots = tuple(unicodedata.normalize("NFC", w).strip("/") + "/" for w in [music] + place.others(usb))
    import twins, usbcopy
    stays = []
    handed = lambda: stays[0] if stays else stays.append(twins.handed(app)) or stays[0]

    swaps = {}  # (a line of The Crate's whose song it proved is another one now: the record follows it, ledger.plan)
    wrote_for = lib.get("paths", {})
    waits = {}  # {a line's place: its song, whose file isn't on the USB yet}

    def key(p):
        k = place_key(p)
        p = unicodedata.normalize("NFC", p)
        old, now = wrote_for.get(p), waits.get(p, k)
        if old and now not in (GONE, old) and not now.startswith("path:") and old not in at:
            swaps[old] = now
        return k

    def wait(p, k):  # (the line stays exactly as it is until its song's file is there)
        waits[p] = k
        return "path:" + p

    sat_at = {}  # {an older record: {a song: the places it wrote it at}}, worked out once: thousands of songs each
    off_rec = []  # (this USB's record of what The Crate put on and took off it, read once: nothing here changes it)

    def off_usb():
        if not off_rec:
            off_rec.append(usbcopy.entry(usbcopy.load(app), place.folder(usb)) if app else {})
        return off_rec[0]

    def then(k, rec):  # the song a line on an older record is now, or the line as it is (own_again()): by a place
        if k in at:
            return k
        if id(rec) not in sat_at:
            sat_at[id(rec)] = {}
            for p, r in rec.get("paths", {}).items():
                sat_at[id(rec)].setdefault(r, []).append(p)
        for p in [k[5:]] if k.startswith("path:") else sat_at[id(rec)].get(k, []):
            if p in rel_of:  # its song is at again, or one The Crate itself took the file off
                return rel_of[p]
            if p.lstrip("/").startswith(roots[0]) and \
                    usbcopy.nfc(p.lstrip("/")[len(roots[0]):]) in off_usb().get("trashed", {}):
                s = place_key(p, past=True)
                if waits.get(p, s) in at:
                    return waits.get(p, s)
        return k

    def place_key(p, past=False):  # (past: a line on an older record, no merge of this sync's)
        p = unicodedata.normalize("NFC", p)
        if p in rel_of:
            return rel_of[p]
        if os.path.exists(os.path.join(usb, p.lstrip("/"))):
            return "path:" + p  # (a file of his, or one no song of the library is)
        if p in wrote_at:  # (its song not on the USB now: the line waits as it is, never at a file not there)
            return wrote_at[p] if wrote_at[p] in there else wait(p, wrote_at[p])
        if not p.lstrip("/").startswith(roots):  # (a line to a file outside The Crate's folder is his, gone or not)
            return "path:" + p
        here = p.lstrip("/")[len(roots[0]):] if p.lstrip("/").startswith(roots[0]) else ""
        if here and usbcopy.nfc(here) in off_usb().get("trashed", {}):  # The Crate itself took this file off the
            keep = twins.stay(handed(), here)  # USB (a song you threw back), as Engine DJ and rekordbox do: one of
            if keep in at:  # the same song twice passes its places to the copy that stays (a line waits for it
                if keep in there and not past:  # while it isn't on the USB yet);
                    _folded("serato", usb, gone=p, live=path(at[keep]))
                return keep if keep in there else wait(p, keep)
            keep = follow((off_usb().get("for") or {}).get(usbcopy.nfc(here), ""))  # a spare copy taken off for a
            if keep:  # song that stays (tidy: the same song twice, or as another kind of file) is that song;
                if keep in there and keep in at and not past:
                    _folded("serato", usb, gone=p, live=path(at[keep]))
                return keep if keep in there else wait(p, keep)
            if any(r in there for r in by_name.get(p.rsplit("/", 1)[-1].lower(), [])):
                return "path:" + p  # (a song of that name is on the USB, unproven: his line stays as it is)
            return GONE  # any other goes
        # A file The Crate moved, renamed or made another kind of file (dj.py's records, from this very place): the
        # song where it is now, its line not twice. Any other stays as it is (Health shows it as his to settle).
        k = follow(here, moved=True) or renamed(here, at, went[0], lambda a: follow(a, moved=True), names)
        return k if k in there else wait(p, k) if k else "path:" + p
    held = {}  # {(crate, song): the place its waiting line there has}
    out_path = lambda f, k: held.get((f, k)) or (k[5:] if k.startswith("path:") else path(at[k]))
    try:
        made = sorted(os.listdir(folder))
    except OSError:
        made = []
    crates = [f for f in made if f.endswith(".crate") and (f == FOLDER + ".crate" or f.startswith(FOLDER + "%%"))]
    # your own playlists' crate: only the one The Crate made (one of yours called "My playlists" is never touched)
    # (None: your playlists couldn't be read this time, so their crate is left exactly as it is)
    rec = lib.setdefault("mine", {}) if mine or ("mine" in lib and mine is not None) else {}
    mine = mine or ()
    tops = {f[:-6].split("%%")[0] for f in made if f.endswith(".crate")}
    proven = sealed(folder, rec, tops, made)
    if not proven:  # (a crate of yours with our old name: yours, and ours is made beside it)
        rec.pop("folder", None)
        rec["ids"] = {}
    proven = proven == "seal"  # (taken on trust, an older record's folder is never deleted: it may be yours)
    own_top, own_name = ledger.mine_folder(rec, {t: t for t in tops})
    own_name = own_top or own_name
    own_files = [f for f in made if f.endswith(".crate") and own_top and f.startswith(own_top + "%%")]
    raw, current, own_now, off = {}, [], [], set()
    for f in crates + own_files:
        try:
            with open(os.path.join(folder, f), "rb") as fh:
                raw[f] = fh.read()
        except OSError:
            continue
        keys, listed = [], [(unicodedata.normalize("NFC", p), key(p)) for p in tracks(raw[f])]
        has = {k for _, k in listed}
        for p, k in listed:  # (a song twice in one crate after a move: once)
            if k == GONE:
                off.add(f)
                continue
            if p in waits and waits[p] not in has and f not in own_files:
                k = waits[p]  # (a line that waits is its song's all the while, so the crate is still as The Crate
                has.add(k)    # wrote it when the file is back; not in "My playlists", which follows the page)
                held[f, k] = p
            if k.startswith("path:") or k not in keys:
                keys.append(k)
        (own_now if f in own_files else current).append((f, keys))
    seen = set(lib.get("seen", [])) if "seen" in lib else {k for _, ks in current for k in ks}
    seen |= {swaps[k] for k in seen if k in swaps}  # (a song renamed: the same song, not new here)
    # (what each crate is to hold: the songs on the USB, and one that waits where it is; one he took out while it
    # waited stays out, but where The Crate took a line out this run, whose song isn't known, that's no edit of his)
    known_in = {f: set(ks) for f, ks in current}
    for f, e in lib.get("lists", {}).items():
        known_in.setdefault(f, set()).update(swaps.get(k, k) for k in e.get("dropped", []) + (
            [] if f in off else e.get("ours", [])))
    want = [(f, [r for r in rs if r in there or r in at and r in known_in.get(f, ())]) for f, rs in want]
    fresh = {r for _, rs in want for r in rs if r not in seen}  # a song no crate of The Crate's had: new here
    hold = {r for r in at if r not in there}  # its file isn't on the USB now: its line stays where it is
    for f, keys in current:  # (records joined: the last lines written are the ones the crate holds now)
        e = lib.get("lists", {}).get(f)
        if e and "alt" in e:
            if [str(k) for k in keys] in e["alt"] and [str(k) for k in keys] != e.get("last"):
                e["last"] = [str(k) for k in keys]
    for e in lib.get("lists", {}).values():
        e.pop("alt", None)
    own_again(app, was, lib, current, want, then)
    lists_now, delete = ledger.plan(lib, current, want, fresh, hold, swap=swaps, orders={
        f"{FOLDER}%%{safe(n)}.crate": rels for n, rels in (order or {}).items()})
    lib["seen"] = sorted(seen | {r for _, rs in want for r in rs})
    wrote = gone = 0
    for f in delete:  # a crate The Crate made that has nothing left in it, nothing of his
        os.remove(os.path.join(folder, f))
        gone += 1

    def put(f, keys):
        paths = [out_path(f, k) for k in keys]
        if f in raw and tracks(raw[f]) == paths:
            return 0
        os.makedirs(folder, exist_ok=True)
        if f in raw:  # his columns and sorting stay: only the track lines change
            body = b"".join(field(n, v) for n, v in fields(raw[f]) if n != "otrk")
            data = body + b"".join(field("otrk", field("ptrk", text(p))) for p in paths)
        else:
            data = crate(paths)
        file = os.path.join(folder, f)
        with open(file + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(file + ".tmp", file)
        return 1
    for f, keys in lists_now:
        wrote += put(f, keys)
    # your own playlists: crates inside "My playlists", the same as in The Crate (renamed, deleted, in order)
    own, taken = [], set()
    for i, n, rels in mine:  # (two names one crate file would hold, "A/B" and "A:B": the second is "A-B (2)")
        f, k = safe(n), 2
        while f.casefold() in taken:
            f, k = f"{safe(n)} ({k})", k + 1
        taken.add(f.casefold())
        own.append((i, f"{own_name}%%{f}.crate", [r for r in rels if r in there]))
    own_final = []
    if ledger.makes(own) and own_top is None:
        ledger.mine_made(rec, own_name, own_name)
        proven = True
    if own or own_now:
        own_final, own_gone, renames = ledger.mine(rec, own_now, own, hold,
                                                   alt=lambda f, k: f"{f[:-len('.crate')]} ({k}).crate")
        for old, new in renames:
            if not os.path.exists(os.path.join(folder, new)):
                os.replace(os.path.join(folder, old), os.path.join(folder, new))
                raw[new] = raw.pop(old)
                wrote += 1
        for f in own_gone:
            os.remove(os.path.join(folder, f))
            gone += 1
        for f, keys in own_final:
            wrote += put(f, keys)
        if ledger.makes(own) and own_name + ".crate" not in made:  # (the crate they sit in)
            wrote += put(own_name + ".crate", [])
    if (rec.get("folder") or {}).get("id") == own_name:  # (what only The Crate wrote: see sealed())
        rec["folder"]["seal"] = seal(folder, sorted(set((rec.get("ids") or {}).values())))  # (only what it wrote)
        if not rec["folder"]["seal"]:  # none of your playlists left in it: it goes, and is made afresh when needed
            try:
                left = [n for n in os.listdir(folder) if n.startswith(own_name + "%%")]
                with open(os.path.join(folder, own_name + ".crate"), "rb") as fh:
                    empty = not tracks(fh.read())
            except OSError:
                left, empty = [], False
            if proven and empty and not left:  # (only while nothing is in it: a crate you put in it keeps it, yours)
                os.remove(os.path.join(folder, own_name + ".crate"))
                gone += 1
            rec.pop("folder", None)
            rec["ids"] = {}
    if app:
        # (a place written before whose song the records still find, its line maybe waiting for it: kept)
        lib["paths"] = {**{p: r for p, r in lib.get("paths", {}).items() if r in at or p in wrote_at},
                        **{path(at[r]): r for f, rs in lists_now + own_final for r in rs
                           if not r.startswith("path:") and r in at and (f, r) not in held}}
        if library(usb) != name:  # (the library was made just now: its record goes under its own name)
            name = library(usb)
        ledger.keep(led, name, lib, was, also)
    if not wrote and not gone:
        return ""
    n = len([f for f, _ in lists_now if f != FOLDER + ".crate"])
    s = lambda n: "" if n == 1 else "s"
    return f'{len(there)} track{s(len(there))} in {n} crate{s(n)} in "{FOLDER}"' if lists_now \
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


GRID = "Serato BeatGrid"


def grid(path):
    """The song's Serato beat grid: (tempo, a downbeat's time in seconds on Serato's clock); None for none, a file it
    can't be in, or one whose tempo changes along the song (more than one marker)."""
    tags = _id3(path)
    frames = [f for f in tags.getall("GEOB") if f.desc == GRID] if tags is not None else []
    d = frames[0].data if frames else b""
    try:
        if d[:2] != b"\x01\x00" or struct.unpack(">I", d[2:6])[0] != 1:
            return None
        pos, bpm = struct.unpack(">ff", d[6:14])
        return (float(bpm), float(pos)) if bpm > 0 else None
    except struct.error:
        return None


def set_grid(path, bpm, pos, same_size=False):
    """Puts one steady beat grid in the song's tag (Serato's layout: one end marker, a downbeat and the tempo); the
    rest of the tag as it was. same_size as for add_cues (NoRoom, nothing written)."""
    from mutagen.id3 import GEOB
    tags = _id3(path)
    if tags is None:
        raise ValueError("Serato keeps no beat grid in this kind of file")
    if same_size and getattr(tags, "crate_new", False):
        raise NoRoom(path)
    tags.delall("GEOB:" + GRID)
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=GRID,
                  data=b"\x01\x00" + struct.pack(">Iff", 1, pos, bpm) + b"\x00"))
    def room(info):
        if info.padding < 0:
            raise NoRoom(path)
        return info.padding
    tags.save(path, v2_version=3 if getattr(tags, "version", (2, 4, 0))[1] == 3 else 4,
              **({"padding": room} if same_size else {}))


def tagged(path):
    """True when the file's tag already holds something of Serato's (Serato has read the song)."""
    try:
        tags = _id3(path)
    except Exception:
        return False
    return tags is not None and not getattr(tags, "crate_new", False) and any(
        f.desc.startswith("Serato") for f in tags.getall("GEOB"))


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
        if v is None or pad in used or not 0 <= pad < 8 or not 0 <= int(v["ms"]) <= 0xFFFFFFFF:  # (a time before
            continue  # the song's start can't be packed: left out, never the whole file's write, Dec 20)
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


def carry(old, new, only=None):
    """What Serato keeps in the old copy's tag (cues, loops, grid, overview: its GEOB frames) put in the new copy's
    in their place, the rest of the new one's tag as it is: a copy swapped in for an older one on the USB keeps what
    was set in Serato. only: the names of the frames to carry ("Serato Markers2", ...); the new copy's other Serato
    frames stay as they are (usb_tidy.carry picks each frame's side). None: every one of the old copy's, and the new
    one's own Serato frames taken out. Returns how many were carried (0: none to carry)."""
    a = _id3(old)
    b = _id3(new) if a is not None else None
    if a is None or b is None:
        raise ValueError("Serato keeps nothing in this kind of file")
    frames = [f for f in a.getall("GEOB") if f.desc.startswith("Serato") and (only is None or f.desc in only)]
    if not frames:
        return 0
    for f in b.getall("GEOB"):
        if f.desc.startswith("Serato") and (only is None or f.desc in only):
            b.delall("GEOB:" + f.desc)
    for f in frames:
        b.add(f)
    b.save(new, v2_version=3 if getattr(b, "version", (2, 4, 0))[1] == 3 else 4)
    return len(frames)


if __name__ == "__main__" and sys.argv[1:2] == ["carry"] and len(sys.argv) >= 4:
    carry(sys.argv[2], sys.argv[3], set(sys.argv[4:]) if len(sys.argv) > 4 else None)  # (the frames' names after them)
