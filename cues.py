"""Keeps cue points in step across the places a Crate song lives: Engine DJ on the USB (the Prime 4), rekordbox on
this Mac, and the USB's own rekordbox library (its cue table and its analysis files, where club and friends' CDJs
save the cues you set on them). Hot cues A-H, memory cues and saved loops.

How it decides, per song and per cue slot (hot cue A..H, or a memory cue/loop at a given time):
  - what each place held after the last run is kept in DIR/cues-state.json; a place that now holds something else
    was edited there;
  - one edit: it wins. Edits in several places: the newest wins (the places' own edit times where they keep them);
  - a cue missing in a place is never taken as "deleted": it is simply sent there. Nothing is ever deleted;
  - every value that gets replaced is kept in DIR/cues-history.json, and undo() puts the last run's back.
What can't be carried is listed in plain words: memory cues (not loops) have no place in Engine; Engine has 8 loops;
MP3 and M4A cues are kept between rekordbox and the USB only, never sent to or from Engine, because Engine and
rekordbox start MP3/AAC time at different points (an offset of 0-52 ms that depends on the file's encoder, with no
published rule); beat grids you set go across in gridedit.py.

Only Crate songs (in The Crate's own folder on the USB, place.py, matched by their place inside it) are read or touched;
every other row and file stays exactly as it is. A place that isn't there (no USB, no Engine library, no rekordbox)
is skipped and catches up next run. rekordbox's files (the Mac's library and the USB's) are written only while
rekordbox is closed; while it is open they are read, and written next run. Before each write the file is copied to
dj-backups/ (the last 20 kept). Engine cues are written only to songs the deck has analysed (it needs the song's
sample rate and would redo cues on an unanalysed song); the rest wait for the Prime 4.

Runs on the private Python (pyrekordbox, for rekordbox's locked libraries). From dj.py: a JSON job on stdin
({"dir", "src", "usb", "rels"?, "undo"?}), one line out."""
import bisect, calendar, json, os, re, shutil, sqlite3, struct, sys, time, unicodedata, uuid, zlib

import engineseen, layout, otherdj, place, yourwork

LETTERS = "ABCDEFGH"
NOT_ENGINE = (".mp3", ".m4a", ".mp4", ".aac")  # their time starts differently in Engine and rekordbox
# Each such song's start, measured (mp3clock.py): {rel: seconds to add to Engine's time for rekordbox's}. A song in
# here is kept in step with Engine on that exact clock; the rest of NOT_ENGINE stays apart (WHY says why, by name).
CLOCK, WHY = {}, {}
STARTS = {}  # {rel: seconds}: the start of each MP3 whose big cover hid it (starts())
KIND = {0: 1, 1: 2, 2: 3, 3: 5, 4: 6, 5: 7, 6: 8, 7: 9}  # rekordbox's Kind for hot cue A..H (4 is an active loop)
SLOT = {k: i for i, k in KIND.items()}
# Engine's own pad colours when none was picked (slots 1-2 as seen on a Prime 4, the rest libdjinterop's standard).
ENGINE_DEFAULT = ["#ff2a3e", "#07c5ff", "#b855bf", "#ba2a41", "#86c64b", "#20c67c", "#00a8b1", "#158ee2"]
# The Prime 4's own colours: a deck that saves a stick's cues again (as it does for every song once it has read the
# USB's rekordbox library: Michael's Lexar, Dec 20) gives each cue the nearest of its own colours, and a pad with no
# colour its own colour for that pad (DECK_DEFAULT). Read back, they are the colour they stand for (DECK), or none: a
# deck's save is never a colour you picked (Bones' plain 1.1 cue came back yellow, its Outro's purple another purple).
DECK_DEFAULT = ["#f4d338", "#ef8130", "#aa55c4", "#ce3239", "#86c64b", "#20c670", "#00a8a9", "#1571e2"]
DECK = {"#ea4b4b": "#e62828", "#cab923": "#c3af04", "#c45fff": "#b432ff", "#08e1ff": "#00e0ff", "#2dff15": "#28e214",
        "#3ae428": "#28e214", "#ff3b92": "#ff127b", "#e47b3c": "#e0641b", "#ff7524": "#e0641b"}
SAME_MS = 6  # (a library's own rounding of a cue it saved again; no move by hand is that small)
DECK_START = 2292  # (samples: how far a Prime 4 was seen to move an MP3's cues it saved again; LAME's start is 2,257)
ON_BEAT = 8  # (ms: a cue this near a beat of its song's grid is on it, by any library's rounding)
TAKEN = set()  # (songs whose cues stay where a deck has them now, this run: near() hides no move (resaved()))
# rekordbox's hot cue colours by code (Deep Symmetry / beat-link), and the 16 its colour menu offers.
HOT = {1: "305aff", 2: "5073ff", 3: "508cff", 4: "50a0ff", 5: "50b4ff", 6: "50b0f2", 7: "50aee8", 8: "45acdb",
       9: "00e0ff", 10: "19daf0", 11: "32d2e6", 12: "21b4b9", 13: "20aaa0", 14: "1fa392", 15: "19a08c", 16: "14a584",
       17: "14aa7d", 18: "10b176", 19: "30d26e", 20: "37de5a", 21: "3ceb50", 22: "28e214", 23: "7dc13d",
       24: "8cc832", 25: "9bd723", 26: "a5e116", 27: "a5dc0a", 28: "aad208", 29: "b4c805", 30: "b4be04",
       31: "bab404", 32: "c3af04", 33: "e1aa00", 34: "ffa000", 35: "ff9600", 36: "ff8c00", 37: "ff7500",
       38: "e0641b", 39: "e0461e", 40: "e0301e", 41: "e02823", 42: "e62828", 43: "ff376f", 44: "ff2d6f",
       45: "ff127b", 46: "f51e8c", 47: "eb2da0", 48: "e637b4", 49: "de44cf", 50: "de448d", 51: "e630b4",
       52: "e619dc", 53: "e600ff", 54: "dc00ff", 55: "cc00ff", 56: "b432ff", 57: "b93cff", 58: "c542ff",
       59: "aa5aff", 60: "aa72ff", 61: "8272ff", 62: "6473ff"}
HOT = {k: "#" + v for k, v in HOT.items()}
MENU = (49, 56, 60, 62, 1, 5, 9, 14, 18, 22, 26, 30, 32, 38, 42, 45)
# Memory cue colours: rekordbox's Color 0-7 (the analysis files' color_id 1-8).
MEMORY = ["#ffafaf", "#ff0000", "#ffc800", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#800080"]
PLACES = {"mac": "rekordbox", "engine": "the Prime 4", "usbdb": "the USB", "usbanlz": "the USB",
          "traktor": "Traktor", "vdj": "VirtualDJ"}
RANK = {"usbdb": 0, "mac": 1, "engine": 2, "usbanlz": 3, "traktor": 4, "vdj": 5}  # who wins a tie in time (a deck's
#                                                                                  edit is the latest)
OTHER = otherdj.KINDS  # Traktor and VirtualDJ on this Mac (otherdj.py): their cues come in only through the Guard


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


MAX_MS = 0xFFFFFFFE  # (the latest time a USB analysis file holds: 0xFFFFFFFF there means "no loop end")


def letter(key):
    return LETTERS.index(key[4:]) if key.startswith("hot:") else -1


def clean(v):
    """A cue in its one shared form: {"ms", "end"?, "name"?, "color"?} with empty parts left out."""
    if not v:
        return None
    out = {"ms": int(v["ms"])}
    if v.get("end") is not None and int(v["end"]) > out["ms"]:
        out["end"] = int(v["end"])
    if v.get("name"):
        out["name"] = str(v["name"])
    if v.get("color"):
        out["color"] = str(v["color"]).lower()
    return out


def rgb(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def nearest(color, choices):
    """The choice (a {key: "#rrggbb"}) closest to a colour."""
    r, g, b = rgb(color)
    return min(choices, key=lambda k: sum((x - y) ** 2 for x, y in zip((r, g, b), rgb(choices[k]))))


def code(v):
    """rekordbox's colour code for a hot cue's colour (None for none)."""
    return nearest(v["color"], {k: HOT[k] for k in MENU}) if v.get("color") else None


def undeck(key, color):
    """The colour a cue's colour stands for, once what a deck gives by itself is read back: the pad's own (key), as no
    colour (None); its own form of one of rekordbox's (DECK), as that one; any other as it is."""
    if not color or key.startswith("hot:") and color in (ENGINE_DEFAULT[letter(key)], DECK_DEFAULT[letter(key)]):
        return None
    return DECK.get(color, color)


def when(ms):
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


# ---- what each place can hold --------------------------------------------------------------------------------

def apart(rel):
    """A song whose cues Engine doesn't share: an MP3/M4A whose start couldn't be measured exactly."""
    return os.path.splitext(rel)[1].lower() in NOT_ENGINE and rel not in CLOCK


def first(rel):
    """The earliest time Engine can hold on this song, in rekordbox's ms (its time 0)."""
    return int(round(CLOCK.get(rel, 0) * 1000))


def project(place, key, v, rel):
    """The cue as this place would hold it, or None when it can't hold it at all."""
    v = clean(v)
    if v is None:
        return None
    hot = key.startswith("hot:")
    if place != "engine" and (v["ms"] < 0 or v["ms"] > MAX_MS):  # (Dec 20: before the song's start, or past what
        return None  # a USB file can hold: never written, so one bad cue can't stop a whole library's write)
    if place == "traktor":  # (Traktor's collection keeps no cue colour; hot cues, memory cues and loops all)
        v.pop("color", None)
        if v.get("name") == otherdj.TRAKTOR_NO_NAME:  # (Traktor's word for no name: written, it reads back as
            v.pop("name")  # none, and that would be taken for your name taken off)
        return v
    if place == "vdj":  # (VirtualDJ's hot cues, with name and colour; a hot loop goes as its start)
        if not hot:
            return None
        v.pop("end", None)
        if otherdj.VDJ_DEFAULT_NAME.fullmatch(v.get("name") or ""):  # ("Cue 3", "Hot Cue": VirtualDJ's own name
            v.pop("name", None)  # for a pad, read back as none, so never written as yours: as Engine's "Cue 1")
        return v
    if place == "engine":
        if apart(rel):
            return None
        if v["ms"] < first(rel):  # (before Engine's time 0, on an MP3: a hot cue goes to the nearest it has)
            if not hot:
                return None
            v["ms"] = first(rel)
        if hot:
            v.pop("end", None)
            if v.get("name") == f"Cue {letter(key) + 1}":
                v.pop("name")
            if v.get("color"):
                v = clean({**v, "color": undeck(key, v["color"])})
        elif "end" not in v:
            return None
        return v
    if v.get("color"):
        if hot and place != "usbanlz":  # the analysis files keep the exact colour beside the code
            v["color"] = HOT[nearest(v["color"], {k: HOT[k] for k in MENU})]
        elif not hot and place in ("mac", "usbanlz"):
            v["color"] = MEMORY[nearest(v["color"], dict(enumerate(MEMORY)))]
        elif not hot:
            v.pop("color")
    return v


def near(place, rel, a, b):
    """True when two times (ms) of one cue are the same spot as this place keeps it: within its rounding, or on
    Engine, for an MP3 whose start The Crate measured (CLOCK), later by just that start, as a deck puts the cues it
    saves again from the USB's rekordbox library (it never shifts them for Engine's own start: Bones, Dec 21)."""
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= SAME_MS or (place == "engine" and rel in CLOCK and rel not in TAKEN
                                     and abs(a - b - first(rel)) <= SAME_MS)


def same(place, key, rel, v, ref):
    """True when a place's cue v is ref as that place saved it again (its rounding, its colours, a deck's shift:
    near()), not an edit: the same name, spot and end, and a colour of the same code (a hot cue's rekordbox code, a
    memory cue's of its 8). Such a cue never comes in as yours; the shared cues are put back over it."""
    if not v or not ref:
        return not v and not ref
    if (v.get("name") or "") != (ref.get("name") or "") or not near(place, rel, v["ms"], ref["ms"]) \
            or not near(place, rel, v.get("end"), ref.get("end")):
        return False
    a, b = v.get("color"), ref.get("color")
    if not a or not b:
        return not a and not b
    if key.startswith("hot:"):
        return code(v) == code(ref)
    return nearest(a, dict(enumerate(MEMORY))) == nearest(b, dict(enumerate(MEMORY)))


def why_not(place, key, v, rel):
    """Plain words for a cue a place can't hold."""
    if place in OTHER:
        return ""  # (VirtualDJ's memory cues: The Crate keeps its hot cues only, quietly)
    if place == "engine" and apart(rel):
        return ""  # said once per song, not per cue
    if place == "engine" and "end" in v:
        return f"{rel}: the loop at {when(v['ms'])} starts before the Prime 4's start of this file, so it isn't sent there"
    return f"{rel}: the memory cue at {when(v['ms'])} has no place on the Prime 4 (Engine keeps hot cues and loops)"


# ---- Engine (the Prime 4's library on the USB) -----------------------------------------------------------------

def unz(blob):
    return zlib.decompress(blob[4:])


def z(data):
    return struct.pack(">I", len(data)) + zlib.compress(data)


def quick_parse(blob):
    """Engine's hot cues blob: [[label, samples, argb bytes], ...] and the main-cue bytes after them."""
    d = unz(blob)
    n, i, out = struct.unpack(">q", d[:8])[0], 8, []
    for _ in range(n):
        size = d[i]
        label = d[i + 1:i + 1 + size].decode("utf-8", "replace")
        i += 1 + size
        out.append([label, struct.unpack(">d", d[i:i + 8])[0], d[i + 8:i + 12]])
        i += 12
    return out, d[i:]


def quick_build(cues, tail):
    d = struct.pack(">q", len(cues))
    for label, pos, color in cues:
        b = label.encode()
        d += bytes([len(b)]) + b + struct.pack(">d", pos) + color
    return z(d + tail)


EMPTY_TAIL = struct.pack(">dBd", -1.0, 0, -1.0)


def loops_parse(blob):
    """Engine's loops blob (not compressed, little-endian): [[label, start, end, start set, end set, argb], ...]."""
    n, i, out = struct.unpack("<q", blob[:8])[0], 8, []
    for _ in range(n):
        size = blob[i]
        label = blob[i + 1:i + 1 + size].decode("utf-8", "replace")
        i += 1 + size
        s, e = struct.unpack("<dd", blob[i:i + 16])
        out.append([label, s, e, blob[i + 16], blob[i + 17], blob[i + 18:i + 22]])
        i += 22
    return out


def loops_build(loops):
    d = struct.pack("<q", len(loops))
    for label, s, e, ss, es, color in loops:
        b = label.encode()
        d += bytes([len(b)]) + b + struct.pack("<ddBB", s, e, ss, es) + color
    return d


def resaved(dir, places, tracks, grids=None, starts=None):
    """A Prime 4 can save all of an MP3's hot cues again when you set one there, each moved by the MP3's start
    (first(): 47 or 51 ms), earlier or later: never your edits. The ones The Crate knows go back to where they were,
    and a new one of yours moves with them when that puts it on a beat and where it is now is on none (FEEL U LUV ME,
    Dec 25: his five new cues and The Crate's three all 47 ms early). What the deck holds is kept in the place's raw,
    for merge() to write it right there. It is such a save when at least two went by the same (that start, or the
    deck's own figure for it: DECK_START) and none is still in place: any other is one you moved in between, and stays
    where the deck has it, or goes on its beat as a new one does. One still in place: you moved them, all stay as they
    are there (TAKEN); but one at the song's start says nothing, Engine can't hold it earlier. A single one that went
    by the song's start is the deck's too. Where the save puts them on a beat from none, they're right there, so they
    stay. tracks: cues-state.json's songs; starts: its "starts", each song's start as that place was last kept with:
    one measured anew since moves every cue as much, and is no save of the deck's; grids: (tests)."""
    TAKEN.clear()
    for p in places:
        if p.kind != "engine":
            continue
        p.raw = {}
        for rel, h in p.have.items():
            lead, base = first(rel), (tracks.get(rel) or {}).get(p.name) or {}
            own = round(DECK_START * 1000 / h["rate"]) if rel in CLOCK and h.get("rate") else 0
            leads, grid = [n for n in (lead, own) if n > 2 * SAME_MS], (dir if grids is None else None, grids)
            if not leads or not base:
                continue
            was = ((starts or {}).get(p.name) or {}).get(rel)
            if was is not None and abs(was - lead) > SAME_MS:
                continue
            now = {k: v for k, v in h["cues"].items() if k.startswith("hot:")}
            moved = {k: v["ms"] - base[k]["ms"] for k, v in now.items() if base.get(k)}
            if all(abs(d) <= SAME_MS for d in moved.values()):
                continue
            by, like, can = 0, set(), set(moved)  # (the save's move, the cues that made it, those it can move)
            for d in sorted(set(moved.values())):
                free = {k for k in moved if d > 0 or base[k]["ms"] > lead + SAME_MS}
                if any(abs(abs(d) - n) <= (SAME_MS if len(free) == 1 else 2) for n in leads):
                    went = {k for k in free if d <= moved[k] and (  # (all of it, or as far as the song's start)
                        moved[k] <= d + 1 or d < 0 and abs(now[k]["ms"] - lead) <= 1)}
                    if len(went) > len(like):
                        by, like, can = d, went, free
            one = len(like) == 1
            if not like or any(abs(moved[k]) <= (SAME_MS if one else 1) for k in can) \
                    or one and (lead not in leads or abs(abs(by) - lead) > SAME_MS):
                if len(can) > 1:
                    TAKEN.add(rel)
                continue
            by = by if not one else lead if by > 0 else -lead
            far = {k: base[k] for k in like if base[k]["ms"] >= lead + abs(by) - SAME_MS}  # (not by the song's start)
            lands = bool(far) and len(off_beat(rel, far, -by, *grid)) == len(far)  # (all on a beat now, none before)
            if lands and one:
                continue
            back = {k for k, d in moved.items() if (abs(d) <= SAME_MS if k not in can else
                                                    not lands and (k in like or abs(d - by) <= SAME_MS))}
            if not one and back != set(moved):
                TAKEN.add(rel)
            fixed = {k: dict(now[k], ms=base[k]["ms"]) for k in back}
            fresh = {k: v for k, v in now.items() if k not in back and v["ms"] - by >= lead - SAME_MS}
            for k in off_beat(rel, fresh, by, *grid) if fresh else ():
                fixed[k] = dict(now[k], ms=max(lead, now[k]["ms"] - by))
            p.raw[rel] = {k: now[k] for k in fixed}
            h["cues"] = {**h["cues"], **fixed}


def off_beat(rel, now, by, dir=None, grids=None):
    """The pads of these new cues that sit on a beat of the song's grid once moved back by BY ms and on none as they
    are: each judged alone, never by the song's other cues. Without a grid it can't tell: none."""
    far = from_beat(rel, dir, grids)
    return [k for k, v in now.items() if far(v["ms"] - by) <= abs(by) / 4 < far(v["ms"])] if far else []


def from_beat(rel, dir=None, grids=None):
    """What tells how far (ms) a time is from the nearest beat of a song's grid, the one its libraries get; None for a
    song without one."""
    import beats, smartedit
    try:
        g = (smartedit.grids(dir, own=True) if grids is None else grids)[rel]["grid"]
        at = [t * 1000 for t, _ in beats.times(g)]
    except Exception:
        return None
    return lambda ms: min((abs(t - ms) for t in at[max(0, bisect.bisect(at, ms) - 1):bisect.bisect(at, ms) + 1]),
                          default=MAX_MS)


def eng_ms(x, rate, off=0.0):
    """Engine's position (samples) as ms on rekordbox's clock (off: mp3clock's shift for an MP3, else 0); never before
    the song's start (a cue the deck snapped to a beat a hair before it, "KAI WACHI - Summer Love"'s first: 0)."""
    return max(0, int(round((x / rate + off) * 1000)))


def eng_pos(ms, rate, off=0.0):
    """ms on rekordbox's clock as Engine's position (samples); never before its time 0."""
    return max(0.0, (ms / 1000 - off) * rate)


def engine_cues(qc, lp, rate, rel=""):
    """One Engine track's cues in the shared form (on rekordbox's clock: an MP3 in CLOCK is shifted)."""
    out, off = {}, CLOCK.get(rel, 0.0)
    if qc:
        for i, (label, pos, color) in enumerate(quick_parse(qc)[0][:8]):
            if pos == -1.0 and color == bytes(4):
                continue
            c = "#" + color[1:].hex() if color[0] else None
            out[f"hot:{LETTERS[i]}"] = clean({"ms": eng_ms(pos, rate, off), "name": label, "color": c})
            out[f"hot:{LETTERS[i]}"] = project("engine", f"hot:{LETTERS[i]}", out[f"hot:{LETTERS[i]}"], rel)
    if lp:
        for label, s, e, ss, es, color in loops_parse(lp):
            if not (ss and es) or e <= s:
                continue
            ms = eng_ms(s, rate, off)
            c = "#" + color[1:].hex() if color[0] else None
            out[f"mem:{ms}"] = clean({"ms": ms, "end": eng_ms(e, rate, off), "name": label, "color": c})
    return out


def engine_spot(pos, ms, rate, off=0.0):
    """Where ms goes on Engine: the position already there (None for none) when it reads as that very ms (a name put
    on a cue never moves it, not by a sample), else its own."""
    new = eng_pos(ms, rate, off)
    return pos if pos is not None and eng_ms(max(0.0, pos), rate, off) == eng_ms(new, rate, off) else new


def engine_color(key, had, color, default=bytes(4)):
    """A cue's colour as Engine's bytes: those already there when they read as that colour, else its own (default:
    for none)."""
    seen = lambda c: (project("engine", key, {"ms": 0, "end": 1, "color": c}, "") or {}).get("color")  # noqa: E731
    if seen("#" + had[1:].hex() if had[0] else None) == seen(color):
        return had
    return b"\xff" + bytes(rgb(color)) if color else default


def engine_apply(qc, lp, rate, want, off=0.0):
    """The blobs with the given cues ({key: cue}) put in; the rest byte for byte as it was, a cue's own spot and
    colour too where they don't change. Also the keys that had no free place (Engine has 8 loops). off: the song's
    shift (CLOCK)."""
    cues, tail = quick_parse(qc) if qc else ([["", -1.0, bytes(4)] for _ in range(8)], EMPTY_TAIL)
    loops = loops_parse(lp) if lp else [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(8)]
    full = []
    for key, v in sorted(want.items()):
        if v is None:  # taken off: the pad or loop is empty again
            if key.startswith("hot:"):
                cues[letter(key)] = ["", -1.0, bytes(4)]
            else:  # (two loops that start together: only the one engine_cues shows, the last whole one, comes off;
                ms = int(key[4:])  # the other was never part of the change, Codex)
                same = [j for j, l in enumerate(loops) if l[3] and l[4] and eng_ms(l[1], rate, off) == ms]
                for j in [j for j in same if loops[j][2] > loops[j][1]][-1:]:
                    loops[j] = ["", -1.0, -1.0, 0, 0, bytes(4)]
            continue
        if key.startswith("hot:"):
            i = letter(key)
            _, pos, had = cues[i]
            own = b"\xff" + bytes(rgb(v.get("color") or ENGINE_DEFAULT[i]))
            free = pos == -1.0 and had == bytes(4)
            cues[i] = [v.get("name") or f"Cue {i + 1}", engine_spot(None if free else pos, v["ms"], rate, off),
                       own if free else engine_color(key, had, v.get("color"), own)]
            continue
        # (two loops that start together: the one engine_cues shows, the last whole one, is the one changed)
        same = [j for j, l in enumerate(loops) if l[3] and l[4] and eng_ms(l[1], rate, off) == v["ms"]]
        at = [j for j in same if loops[j][2] > loops[j][1]][-1:] or same[:1] or \
            [j for j, l in enumerate(loops) if not (l[3] and l[4])]
        if not at:
            full.append(key)
            continue
        _, start, end, on, on_end, had = loops[at[0]]
        if not (on and on_end):  # (a free one: nothing of it to keep)
            start, end, had = None, None, bytes(4)
        loops[at[0]] = [v.get("name") or "", engine_spot(start, v["ms"], rate, off),
                        engine_spot(end, v["end"], rate, off), 1, 1, engine_color(key, had, v.get("color"))]
    new_qc = quick_build(cues, tail) if any(k.startswith("hot:") for k in want) else qc
    new_lp = loops_build(loops) if any(k.startswith("mem:") for k in want) else lp
    return new_qc, new_lp, full


def engine_db(usb):
    return os.path.join(usb, "Engine Library", "Database2", "m.db")


def engine_read(usb, rels, mp3=None, seen=None):
    """{rel: {"id", "rate", "cues", "time"}} for the Crate songs Engine knows; "waiting" ones aren't analysed yet.
    mp3: a {} that gets the MP3/M4A songs whose start isn't measured the same way (kept apart: their cues are never
    synced with rekordbox's). A measured one (CLOCK) is in the first, its cues on rekordbox's clock. seen: when each
    track's cues last changed (engineseen.note), for its "time"."""
    con = sqlite3.connect(f"file:{engine_db(usb)}?mode=ro", uri=True, timeout=20)
    try:
        info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
        if not info or info[0] != 3:
            raise RuntimeError(f"Engine library version {info[0] if info else '?'}; this knows version 3")
        music = place.web(usb)
        at = layout.places(place.folder(usb), rels)  # the folder each song sits in on this USB
        want = {nfc(f"../{music}/{at[r]}"): r for r in rels}
        out, waiting = {}, []
        for tid, path, done, edited, td, qc, lp in con.execute(
                "SELECT t.id, t.path, t.isAnalyzed, t.lastEditTime, p.trackData, p.quickCues, p.loops FROM Track t "
                "LEFT JOIN PerformanceData p ON p.trackId = t.id WHERE substr(t.path, 1, ?) = ?", (len(music) + 4, f"../{music}/")):
            rel = want.get(nfc(path))
            alone = rel is not None and apart(rel)
            if rel is None or (alone and mp3 is None):
                continue
            rate = struct.unpack(">d", unz(td)[:8])[0] if done and td else 0
            if not rate:
                if not alone:
                    waiting.append(rel)
                continue
            edited = (seen or {}).get(tid, edited)  # (when its cues changed: engineseen.note)
            (mp3 if alone else out)[rel] = {"id": tid, "rate": rate, "qc": qc, "lp": lp, "time": float(edited or 0),
                                         "off": 0.0 if alone else CLOCK.get(rel, 0.0),
                                         "cues": engine_cues(qc, lp, rate, "" if alone else rel)}
        return out, waiting
    finally:
        con.close()


def engine_write(usb, have, writes, backups):
    """Puts the cues in ({rel: {key: cue}}); returns the keys that had no free place, as (rel, key), and (rel, None)
    for a song whose cues changed on the library since they were read (a deck's save meanwhile): it is left as it is
    now, never written over, and read again next run."""
    import engine
    db = engine_db(usb)
    saved = engine.backup(db, backups, os.path.basename(usb.rstrip("/")))
    con = sqlite3.connect(db, timeout=20, isolation_level=None)
    full = []
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        try:
            for rel, want in writes.items():
                h = have[rel]
                now = con.execute("SELECT quickCues, loops FROM PerformanceData WHERE trackId=?", (h["id"],)).fetchone()
                if not now or (now[0], now[1]) != (h["qc"], h["lp"]):  # (as usbsongs.write_engine: never over newer)
                    full.append((rel, None))
                    continue
                qc, lp, no_room = engine_apply(h["qc"], h["lp"], h["rate"], want, h.get("off", 0.0))
                full += [(rel, k) for k in no_room]
                if (qc, lp) != (h["qc"], h["lp"]):
                    con.execute("UPDATE PerformanceData SET quickCues=?, loops=? WHERE trackId=?", (qc, lp, h["id"]))
        except Exception:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        engine.restore(saved, db)
        raise RuntimeError("the Engine library didn't pass its check after the change; put back as it was")
    try:  # macOS leaves a "._m.db" note beside a file it wrote on a USB
        os.remove(os.path.join(os.path.dirname(db), "._m.db"))
    except OSError:
        pass
    return full


# ---- rekordbox on this Mac ---------------------------------------------------------------------------------------

def stamp(t=None):
    t = time.time() if t is None else t
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d} +00:00"


def seconds(s):
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")))
    except (ValueError, TypeError):
        return 0.0


def rb_cue(kind, ms, out, comment, color, index):
    """A rekordbox cue row in the shared form: (key, cue), key None for a kind this doesn't know."""
    if kind in SLOT:
        key, c = f"hot:{LETTERS[SLOT[kind]]}", HOT.get(index) if index else None
    elif kind in (0, 4):
        key, c = f"mem:{ms}", MEMORY[color] if color is not None and 0 <= color < 8 else None
    else:
        return None, None
    return key, clean({"ms": ms, "end": out if out and out > 0 else None, "name": comment, "color": c})


RB_COLS = {"mac": {"ms": ("InMsec", "InFrame"), "end": ("OutMsec", "OutFrame"), "color": ("Color", "ColorTableIndex")},
           "usbdb": {"ms": ("inUsec", "in150FramePerSec"), "end": ("outUsec", "out150FramePerSec"),
                     "color": ("colorTableIndex",)}}


def rb_change(place, key, row, v, cols):
    """The columns to write (of cols) to make a cue's row v: its spot, end and colour only where they change. A name
    put on a cue leaves them as rekordbox keeps them, finer than ms and with more colours than its menu's. row: (kind,
    ms, end, comment, colour, code) as it is."""
    was = rb_cue(*row)[1] if row else None
    if not was:
        return cols
    was, v = project(place, key, was, "") or {}, project(place, key, v, "") or {}
    kept = [c for part, names in RB_COLS[place].items() if was.get(part) == v.get(part) for c in names]
    return {c: x for c, x in cols.items() if c not in kept}


def mac_open(mac_db):
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox import MasterDatabase
    mac_db = mac_db or os.environ.get("REKORDBOX_DB")
    return MasterDatabase(path=mac_db) if mac_db else MasterDatabase()


def no_rekordbox(e):
    """Is this mac_open()'s "there is no rekordbox on this Mac" (not a library that can't be read)?"""
    return isinstance(e, (FileNotFoundError, ImportError)) or "not found" in str(e).lower()


def mac_file(db, mac_db):
    return mac_db or str(db.engine.url.database)


def mac_read(db, src, rels):
    """{rel: {"id", "uuid", "cues", "rows", "times"}} for the Crate songs rekordbox on this Mac knows."""
    from sqlalchemy import text
    q = lambda sql, **p: db.session.execute(text(sql), p).fetchall()
    want = {nfc(os.path.join(src, r)): r for r in rels}
    out = {}
    for cid, folder, cuuid, anlz, changed, made in q(
            "SELECT ID, FolderPath, UUID, AnalysisDataPath, updated_at, created_at FROM djmdContent WHERE "
            "FolderPath LIKE :p AND rb_local_deleted = 0", p=nfc(src).rstrip("/") + "/%"):
        rel = want.get(nfc(folder))
        if rel is not None:
            out[rel] = {"id": cid, "uuid": cuuid, "cues": {}, "rows": {}, "times": {}, "anlz": anlz or "",
                        "changed": seconds(changed), "created": seconds(made)}
    by_id = {v["id"]: v for v in out.values()}
    for row in q("SELECT ID, ContentID, Kind, InMsec, OutMsec, Comment, Color, ColorTableIndex, updated_at "
                 "FROM djmdCue WHERE rb_local_deleted = 0 ORDER BY updated_at"):
        t = by_id.get(row[1])
        if t is None:
            continue
        key, v = rb_cue(row[2], row[3], row[4], row[5], row[6], row[7])
        if key:  # (two rows on one pad: the newer counts)
            t["cues"][key], t["rows"][key], t["times"][key] = v, row[0], seconds(row[8])
    return out


JSON_ORDER = ("ID", "ContentID", "ContentUUID", "InMsec", "InFrame", "InMpegFrame", "InMpegAbs", "OutMsec",
              "OutFrame", "OutMpegFrame", "OutMpegAbs", "Kind", "Color", "ColorTableIndex", "ActiveLoop", "Comment",
              "BeatLoopSize", "CueMicrosec", "InPointSeekInfo", "OutPointSeekInfo", "UUID", "created_at", "updated_at")
OPTIONAL = {"ColorTableIndex", "ActiveLoop", "Comment", "BeatLoopSize", "CueMicrosec", "InPointSeekInfo",
            "OutPointSeekInfo"}


def iso(s):
    """'2026-11-15 01:32:55.739 +00:00' as rekordbox writes it inside its JSON: '2026-11-15T01:32:55.739+00:00'."""
    return str(s).replace(" +", "+").replace(" ", "T", 1)


def cue_list(rows):
    """contentCue's copy of a song's cues (rekordbox's own JSON list) from its djmdCue rows (dicts, by created_at,
    ID): (the JSON, how many)."""
    items = []
    for r in rows:
        d = {}
        for k in JSON_ORDER:
            if k in OPTIONAL and r.get(k) is None:
                continue
            d[k] = iso(r[k]) if k in ("created_at", "updated_at") and r.get(k) is not None else r.get(k)
        items.append(d)
    return json.dumps(items, ensure_ascii=False, separators=(",", ":")), len(items)


def mac_write(db, have, writes):
    """Puts the cues in ({rel: {key: cue}}): djmdCue rows, their copy in contentCue, the song's cue counter."""
    from sqlalchemy import text
    run = lambda sql, **p: db.session.execute(text(sql), p)
    db.session.flush()  # (the change counter as pyrekordbox last left it: its numbers and these never the same)
    usn = run("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'").scalar() or 0
    used = {r[0] for r in run("SELECT ID FROM djmdCue")}
    now = stamp()

    def next_usn():
        nonlocal usn
        usn += 1
        return usn
    for rel, want in writes.items():
        h = have[rel]
        for key, v in want.items():
            if v is None:  # taken off (a smart cue you took off on the page)
                if key in h["rows"]:
                    run("DELETE FROM djmdCue WHERE ID = :id", id=h["rows"].pop(key))
                continue
            ms, end = v["ms"], v.get("end")
            hot = key.startswith("hot:")
            cols = {"InMsec": ms, "InFrame": ms * 150 // 1000, "OutMsec": end if end else -1,
                    "OutFrame": end * 150 // 1000 if end else 0, "Comment": v.get("name"),
                    "Color": -1 if hot or not v.get("color") else MEMORY.index(v["color"]),
                    "ColorTableIndex": code(v) if hot else None,
                    "updated_at": now, "rb_local_usn": next_usn()}
            if key in h["rows"]:
                row = run("SELECT Kind, InMsec, OutMsec, Comment, Color, ColorTableIndex FROM djmdCue WHERE ID = :id",
                          id=h["rows"][key]).first()
                cols = rb_change("mac", key, row, v, cols)
                run("UPDATE djmdCue SET " + ", ".join(f"{c} = :{c}" for c in cols) + " WHERE ID = :id",
                    id=h["rows"][key], **cols)
                continue
            new = str(int.from_bytes(os.urandom(4), "big") or 1)
            while new in used:
                new = str(int.from_bytes(os.urandom(4), "big") or 1)
            used.add(new)
            cols.update({"ID": new, "ContentID": h["id"], "InMpegFrame": 0, "InMpegAbs": 0, "OutMpegFrame": 0,
                         "OutMpegAbs": 0, "Kind": KIND[letter(key)] if hot else 0, "ContentUUID": h["uuid"],
                         "UUID": str(uuid.uuid4()), "rb_data_status": 0, "rb_local_data_status": 0,
                         "rb_local_deleted": 0, "rb_local_synced": 0, "created_at": now})
            run(f"INSERT INTO djmdCue ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", **cols)
            h["rows"][key] = new
        # contentCue: rekordbox's own copy of the song's cues as one JSON list
        js, count = cue_list(run("SELECT * FROM djmdCue WHERE ContentID = :c AND rb_local_deleted = 0 ORDER BY "
                                 "created_at, ID", c=h["id"]).mappings().all())
        if run("SELECT 1 FROM contentCue WHERE ContentID = :c", c=h["id"]).scalar():
            run("UPDATE contentCue SET Cues = :j, rb_cue_count = :n, rb_local_usn = :u, updated_at = :t "
                "WHERE ContentID = :c", j=js, n=count, u=next_usn(), t=now, c=h["id"])
        else:
            run("INSERT INTO contentCue (ID, ContentID, Cues, rb_cue_count, UUID, rb_data_status, "
                "rb_local_data_status, rb_local_deleted, rb_local_synced, rb_local_usn, created_at, updated_at) "
                "VALUES (:i, :c, :j, :n, :uu, 0, 0, 0, 0, :u, :t, :t)",
                i=h["uuid"], c=h["id"], j=js, n=count, uu=str(uuid.uuid4()), u=next_usn(), t=now)
        run("UPDATE djmdContent SET CueUpdated = CAST(COALESCE(CAST(CueUpdated AS INTEGER), 0) + 1 AS TEXT), "
            "rb_local_usn = :u, updated_at = :t WHERE ID = :c", u=next_usn(), t=now, c=h["id"])
    run("UPDATE agentRegistry SET int_1 = :u, updated_at = :t WHERE registry_id = 'localUpdateCount'", u=usn, t=now)
    for o in list(db.session.identity_map.values()):  # (pyrekordbox's copy of the counter read afresh: its commit
        if type(o).__name__ == "AgentRegistry":        # numbers its own changes after these)
            db.session.expire(o)


# ---- the USB's rekordbox library: its cue table ------------------------------------------------------------------

def usb_db(usb):
    return os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")


def usbdb_read(lib, rels, at=None, music=place.NAME):
    """{rel: {"id", "anlz", "cues", "rows"}} for the Crate songs in the USB's library."""
    from sqlalchemy import text
    q = lambda sql, **p: lib.session.execute(text(sql), p).fetchall()
    want = {"/" + music + "/" + nfc((at or {}).get(r) or r).replace(os.sep, "/"): r for r in rels}
    out = {}
    for cid, path, anlz in q("SELECT content_id, path, analysisDataFilePath FROM content WHERE substr(path, 1, :n) = :p",
                             n=len(music) + 2, p="/" + music + "/"):
        rel = want.get(nfc(path))
        if rel is not None:
            out[rel] = {"id": cid, "anlz": anlz or "", "cues": {}, "rows": {}, "times": {}}
    by_id = {v["id"]: v for v in out.values()}
    for cue_id, cid, kind, index, comment, inu, outu in q(
            "SELECT cue_id, content_id, kind, colorTableIndex, cueComment, inUsec, outUsec FROM cue ORDER BY cue_id"):
        t = by_id.get(cid)
        if t is None or inu is None:
            continue
        ms, end = round(inu / 1000), round(outu / 1000) if outu and outu > 0 else None
        key, v = rb_cue(kind, ms, end, comment, None, index)
        if key:
            t["cues"][key], t["rows"][key] = project("usbdb", key, v, ""), cue_id
    return out


def usbdb_write(lib, have, writes):
    from sqlalchemy import text
    run = lambda sql, **p: lib.session.execute(text(sql), p)
    for rel, want in writes.items():
        h = have[rel]
        for key, v in want.items():
            if v is None:
                if key in h["rows"]:
                    run("DELETE FROM cue WHERE cue_id = :i", i=h["rows"].pop(key))
                continue
            hot, end = key.startswith("hot:"), v.get("end")
            cols = {"kind": KIND[letter(key)] if hot else 0, "colorTableIndex": code(v) if hot else None,
                    "cueComment": v.get("name"), "inUsec": v["ms"] * 1000, "outUsec": end * 1000 if end else -1,
                    "in150FramePerSec": v["ms"] * 150 // 1000, "out150FramePerSec": end * 150 // 1000 if end else None}
            if key in h["rows"]:
                row = run("SELECT kind, inUsec, outUsec, cueComment, colorTableIndex FROM cue WHERE cue_id = :i",
                          i=h["rows"][key]).first()
                if row and row[1] is not None:
                    ms, out = round(row[1] / 1000), round(row[2] / 1000) if row[2] and row[2] > 0 else None
                    cols = rb_change("usbdb", key, (row[0], ms, out, row[3], None, row[4]), v, cols)
                run("UPDATE cue SET " + ", ".join(f"{c} = :{c}" for c in cols) + " WHERE cue_id = :i",
                    i=h["rows"][key], **cols)
            else:
                cols["content_id"] = h["id"]
                names = ", ".join(cols)
                h["rows"][key] = run(f"INSERT INTO cue ({names}) VALUES ({', '.join(':' + c for c in cols)})",
                                     **cols).lastrowid
        run("UPDATE content SET cueUpdateCount = COALESCE(cueUpdateCount, 0) + 1 WHERE content_id = :c", c=h["id"])


# ---- the USB's analysis files (what CDJs read, and where they save cues set on them) ---------------------------

def tags(data):
    """The analysis file's parts: [(name, start, size)]."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    i, out = struct.unpack(">I", data[4:8])[0], []
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        out.append((data[i:i + 4], i, size))
        i += size
    return out


def walk(data, i, four):
    """Where a cue list that starts at i truly ends: past every cue entry that follows its header, whatever its
    count and size say (rekordbox 7.3 leaves one past the list's end; a size that runs on would swallow the part
    after it)."""
    j = i + struct.unpack(">I", data[i + 4:i + 8])[0]
    while j + 12 <= len(data) and data[j:j + 4] == four:
        step = struct.unpack(">I", data[j + 8:j + 12])[0]
        if step < 12 or j + step > len(data):
            break
        j += step
    return j


def parts(data):
    """The analysis file's parts as they truly lie: [(name, start, end)]. A cue list ends past its last cue entry
    (walk); a stray cue entry is its own part; what can't be read as a part is one b"" part to the file's end."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    i, out = struct.unpack(">I", data[4:8])[0], []
    while i + 12 <= len(data):
        name, size = data[i:i + 4], struct.unpack(">I", data[i + 8:i + 12])[0]
        if name in (b"PCOB", b"PCO2"):
            end = walk(data, i, b"PCPT" if name == b"PCOB" else b"PCP2")
        elif size < 12 or i + size > len(data):
            break
        else:
            end = i + size
        out.append((name, i, end))
        i = end
    if i < len(data):
        out.append((b"", i, len(data)))
    return out


def cue_entry(e):
    """One PCPT or PCP2 entry as (key, cue), or None for a kind of cue we don't carry."""
    if e[:4] == b"PCPT":
        hot, kind, ms, loop = struct.unpack(">I", e[12:16])[0], e[28], *struct.unpack(">II", e[32:40])
        key = f"hot:{LETTERS[hot - 1]}" if 1 <= hot <= 8 else f"mem:{ms}" if hot == 0 else None
        return (key, clean({"ms": ms, "end": loop if kind == 2 and loop != 0xFFFFFFFF else None})) if key else None
    hot, kind = struct.unpack(">I", e[12:16])[0], e[16]
    ms, loop = struct.unpack(">II", e[20:28])
    n = struct.unpack(">I", e[40:44])[0]
    name_ = e[44:44 + n].decode("utf-16-be", "replace").rstrip("\0")
    code, r, g, b = e[44 + n:48 + n] if len(e) >= 48 + n else (0, 0, 0, 0)
    if 1 <= hot <= 8:
        key, c = f"hot:{LETTERS[hot - 1]}", f"#{r:02x}{g:02x}{b:02x}" if code else None
    elif hot == 0:
        key, c = f"mem:{ms}", MEMORY[e[28] - 1] if 1 <= e[28] <= 8 else None
    else:
        return None
    return key, clean({"ms": ms, "end": loop if kind == 2 and loop != 0xFFFFFFFF else None, "name": name_, "color": c})


def anlz_cues(data, kinds=None):
    """The cues in one analysis file (DAT or EXT), in the shared form. The newer PCO2 list wins over PCOB: once a whole
    one holds hot cues, a hot cue only in the PCOB list is a leftover (rekordbox 7 can rewrite the one and leave the
    other), which no deck or rekordbox shows. Every cue entry counts, a stray one past its list's end too (rekordbox
    7.3's broken files: the count still has it). kinds: a set given here gets the kinds of list the file has ("hot",
    "mem")."""
    old, new, listed, whole = {}, {}, set(), False
    for name, i, end in parts(data):
        if name in (b"PCOB", b"PCO2"):
            if kinds is not None and i + 16 <= len(data):  # (a list cut off inside its header holds no cue)
                kinds.add("hot" if struct.unpack(">I", data[i + 12:i + 16])[0] else "mem")
            j, four = i + struct.unpack(">I", data[i + 4:i + 8])[0], b"PCPT" if name == b"PCOB" else b"PCP2"
            entries = []
            while j < end:
                step = struct.unpack(">I", data[j + 8:j + 12])[0]
                entries.append(data[j:j + step])
                j += step
            if name == b"PCO2" and entries and struct.unpack(">I", data[i + 12:i + 16])[0]:  # (1: hot cues)
                size = struct.unpack(">I", data[i + 8:i + 12])[0]
                whole = i + size == end and struct.unpack(">H", data[i + 16:i + 18])[0] == anlz_entries(data, i, size, four)
        elif name in (b"PCPT", b"PCP2"):
            entries, four = [data[i:end]], name
        else:
            continue
        for e in entries:
            if len(e) < (40 if four == b"PCPT" else 44):
                continue
            got = cue_entry(e)
            if got:
                (old if four == b"PCPT" else new)[got[0]] = got[1]
                (listed.add if name == b"PCOB" else listed.discard)(got[0])
    if whole:
        old = {k: v for k, v in old.items() if k not in listed or not k.startswith("hot:")}
    old.update(new)
    return old


def dat_alone(files):
    """Is the song's .DAT without an .EXT beside it (files: its analysis files' paths): anlz_apply's alone."""
    return not any(f.upper().endswith(".EXT") for f in files)


def anlz_cut(data):
    """Has the .EXT analysis file lost its end (a copy or write cut off): shorter than its header says, and ending
    in a part it can't read, or with no cue lists or nothing after them (rekordbox ends a whole .EXT with its
    colour waveforms)? Its cue lists may then end early, so its cues are only some of the song's: they add to the .DAT's
    (anlz_merged). A whole file whose header alone is wrong isn't: its cues count exactly (though, short as its header
    says, it isn't mended either: anlz_short)."""
    try:
        if data[:4] != b"PMAI":
            return True
        if struct.unpack(">I", data[8:12])[0] <= len(data):
            return False
        names = [name for name, i, end in parts(data)]
    except (struct.error, IndexError, ValueError):
        return True
    cue = (b"PCOB", b"PCO2", b"PCPT", b"PCP2")
    last = max([k for k, n in enumerate(names) if n in cue], default=None)
    return last is None or names[-1] == b"" or all(n in cue for n in names[last:])


def anlz_short(data):
    """Is the analysis file shorter than its header says: it may have lost its end (a copy or write cut off), and a
    file cut where a part ends looks whole, so what it lost can't be told. It is never written from (anlz_mend,
    anlz_read): rekordbox on this Mac gives the song whole files again, the USB's cues kept (rekordbox_usb.from_mac).
    rekordbox's own files never are (a broken one of 7.3 says less than it holds, anlz_ok)."""
    return len(data) < 12 or struct.unpack(">I", data[8:12])[0] > len(data)


def anlz_merged(files):
    """One song's cues from its analysis files ({path: bytes}): the .EXT's, exactly, for each kind of list it has
    (a cue it no longer holds stays gone); the .DAT's only for a kind of list the .EXT lacks. A cut-off .EXT
    (anlz_cut) only adds its cues to the .DAT's: its lists may end early, so a cue it lacks isn't gone."""
    out, ext = {}, {}
    for f in sorted(files, key=lambda f: f.upper().endswith(".EXT")):
        kinds = set()
        got = anlz_cues(files[f], kinds)
        if f.upper().endswith(".EXT") and not anlz_cut(files[f]):
            out = {k: v for k, v in out.items() if ("hot" if k.startswith("hot:") else "mem") not in kinds}
        out.update(got)
    return out


def anlz_rest(data):
    """Every part of the file but its cues, byte for byte (and its header but the file's length): what a mend must
    keep exactly."""
    head = struct.unpack(">I", data[4:8])[0]
    return [data[:8] + data[12:head]] + [data[i:end] for name, i, end in parts(data)
                                         if name not in (b"PCOB", b"PCO2", b"PCPT", b"PCP2")]


def uncued(data):
    """The analysis file without its cue lists, for pyrekordbox's reader (its grid, waveform, phrases): that reader
    stops on the short cue entries rekordbox 7 itself writes (a hot cue with no name or colour), so a file
    rekordbox reads well would look broken to it."""
    head = struct.unpack(">I", data[4:8])[0]
    out = data[:head] + b"".join(data[i:end] for name, i, end in parts(data)
                                 if name not in (b"PCOB", b"PCO2", b"PCPT", b"PCP2"))
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def compact(kind, v):
    """A cue rekordbox 7 writes in its short form: a hot cue with no name and no colour (every other cue, and every
    memory cue, has the long form). Dec 22: The Crate wrote every cue its own way and rekordbox showed songs with
    memory cues with no waveform preview, no grid and no cues; this is rekordbox's own layout, checked byte for byte
    against files rekordbox 7 wrote."""
    return bool(kind) and not v.get("name") and not v.get("color")


def pcob(kind, cues):
    """One PCOB part (kind 1 hot cues, 0 memory) holding the given [(key, cue)] in order, as rekordbox 7 writes it:
    hot cues stand alone (no links), memory cues are linked in time order and the list's last index follows its
    count; status 0 (1 for a short-form hot cue)."""
    body = b""
    for n, (key, v) in enumerate(cues):
        hot = letter(key) + 1 if kind else 0
        loop, short = v.get("end"), compact(kind, v)
        first = 0xFFFF if kind or n == 0 else n - 1
        last = 0xFFFF if kind or n == len(cues) - 1 else n + 1
        end = loop if loop else 0 if short else 0xFFFFFFFF
        body += b"PCPT" + struct.pack(">IIIIIHHBBHII", 28, 56, hot, 1 if short else 0, 0 if short else 0x10000, first,
                                      last, 2 if loop else 1, 0, 1000, v["ms"], end) + bytes(16)
    tail = len(cues) - 1 if not kind and cues else 0xFFFFFFFF
    return b"PCOB" + struct.pack(">IIIHHI", 24, 24 + len(body), kind, 0, len(cues), tail) + body


def pco2(kind, cues):
    """One PCO2 part (the newer list, with names and colours), as rekordbox 7 writes it: a short 44-byte entry for a
    hot cue with no name or colour, else the long one (88 bytes plus the name) with the colour first in its tail."""
    body = b""
    for key, v in cues:
        hot = letter(key) + 1 if kind else 0
        loop = v.get("end")
        if compact(kind, v):
            e = struct.pack(">IBBBBII", hot, 2 if loop else 1, 0, 3, 0xE8, v["ms"], loop if loop else 0)
            e += b"\x00\x03" + bytes(6) + struct.pack(">HHI", 0, 0, 0)
        else:
            name = (v["name"].encode("utf-16-be") + b"\0\0") if v.get("name") else b""
            if kind and v.get("color"):
                color = bytes([nearest(v["color"], HOT), *rgb(v["color"])]) + bytes(40)
            else:
                color = bytes(44)
            cid = MEMORY.index(v["color"]) + 1 if not kind and v.get("color") in MEMORY else 0
            e = struct.pack(">IBBBBIIBB", hot, 2 if loop else 1, 0, 3, 0xE8, v["ms"], loop if loop else 0xFFFFFFFF,
                            cid, 1) + bytes(6) + struct.pack(">HHI", 0, 0, len(name)) + name + color
        body += b"PCP2" + struct.pack(">II", 16, 12 + len(e)) + e
    return b"PCO2" + struct.pack(">IIIHH", 20, 20 + len(body), kind, len(cues), 0) + body


def anlz_fits(v):
    """A cue an analysis file can hold: its time (and a loop's end) from 0 to MAX_MS (Dec 20: one before the song's
    start stopped every USB cue write with "'I' format requires 0 <= number <= 4294967295")."""
    try:
        return 0 <= int(v["ms"]) <= MAX_MS and (v.get("end") is None or 0 <= int(v["end"]) <= MAX_MS)
    except (KeyError, TypeError, ValueError):
        return False


def anlz_apply(data, cues, ext, alone=False):
    """The analysis file with its cue lists made from cues ({key: cue}); every other part byte for byte as it was.
    The lists go where rekordbox 7 keeps them (hot list before memory list, each where the file's first list of that
    part was): the .DAT holds hot cues A to C and every memory cue; the .EXT holds hot cues D to H in its old list,
    every hot cue and every memory cue in its new one, and an empty old memory list. Lists the file lacks are added
    at its end; a cue left outside any list (anlz_ok) is dropped. alone: a .DAT with no .EXT beside it keeps every
    hot cue in its hot list (D to H would have no other place: lost)."""
    cues = {k: v for k, v in cues.items() if v and anlz_fits(v)}  # (a time it can't hold is left out, never packed)
    hot = sorted((k, v) for k, v in cues.items() if k.startswith("hot:"))
    mem = sorted(((k, v) for k, v in cues.items() if not k.startswith("hot:")), key=lambda kv: kv[1]["ms"])
    if ext:
        made = {b"PCOB": pcob(1, [kv for kv in hot if letter(kv[0]) >= 3]) + pcob(0, []),
                b"PCO2": pco2(1, hot) + pco2(0, mem)}
    else:
        made = {b"PCOB": pcob(1, [kv for kv in hot if alone or letter(kv[0]) < 3]) + pcob(0, mem)}
    out, last = b"", 0
    for name, i, end in parts(data):
        if name in (b"PCOB", b"PCO2", b"PCPT", b"PCP2"):
            out += data[last:i] + made.pop(name, b"")
            last = end
    out += data[last:] + b"".join(made.values())
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def anlz_entries(data, i, size, four):
    """How many cues fill one cue list exactly (from its header to its end), None when they don't."""
    j, end, n = i + struct.unpack(">I", data[i + 4:i + 8])[0], i + size, 0
    while j < end:
        step = struct.unpack(">I", data[j + 8:j + 12])[0] if j + 12 <= end else 0
        if data[j:j + 4] != four or step < 12 or j + step > end:
            return None
        j, n = j + step, n + 1
    return n


def anlz_ok(data):
    """Is the analysis file whole: its length as its header says, each part starting where the one before ends, each
    cue list's count the cues in it, and no cue outside a list. rekordbox 7.3 leaves a .DAT file broken like that
    when a cue is deleted on a song on the USB (a hot cue left after its list, the counts and length not updated),
    and then shows that song with no waveform and no cues. Memory cues laid out the old way (anlz_old) aren't whole
    either: rekordbox 7 shows that song so too."""
    try:
        return _anlz_ok(data)
    except (struct.error, IndexError):  # (a part cut off at the file's end)
        return False


def anlz_whole(data):
    """anlz_ok, but a file whose memory cues are only laid out the old way (anlz_old) counts as whole: its cues are
    all there to read, in their lists."""
    try:
        return _anlz_ok(data, old=True)
    except (struct.error, IndexError):
        return False


def anlz_old(data):
    """Does the file hold memory cues laid out as The Crate wrote them before 2026-12-22: a memory list (PCOB kind 0)
    with cues and no last index (0xffffffff). rekordbox 7 never writes one so (it gives the list's count less one)
    and shows that song with no waveform and no cues; anlz_apply lays them out as rekordbox does."""
    for name, i, size in tags(data):
        if name == b"PCOB" and data[i + 12:i + 16] == bytes(4) and struct.unpack(">H", data[i + 18:i + 20])[0] \
                and data[i + 20:i + 24] == b"\xff\xff\xff\xff":
            return True
    return False


def _anlz_ok(data, old=False):
    if data[:4] != b"PMAI" or len(data) < 12 or struct.unpack(">I", data[8:12])[0] != len(data):
        return False
    end = struct.unpack(">I", data[4:8])[0]
    if not 12 <= end < len(data):
        return False
    for name, i, size in tags(data):
        if i != end or name in (b"PCPT", b"PCP2"):
            return False
        if name in (b"PCOB", b"PCO2"):
            count = struct.unpack(">H", data[i + 18:i + 20] if name == b"PCOB" else data[i + 16:i + 18])[0]
            if anlz_entries(data, i, size, b"PCPT" if name == b"PCOB" else b"PCP2") != count:
                return False
        end = i + size
    return end == len(data) and (old or not anlz_old(data))


def anlz_blank(data, part):
    """Does a whole analysis file lack what the decks draw: the .DAT with no beat grid or a flat overview, the .EXT
    with a flat detail waveform, the .2EX with no 3-band one (rekordbox then shows the song with no waveform)."""
    try:
        have = {name: (i, size) for name, i, size in tags(data)}
        if part == "DAT" and b"PQTZ" not in have:
            return True
        name = {"DAT": b"PWAV", "EXT": b"PWV3", "2EX": b"PWV7"}[part]
        if name not in have:
            return True
        i, size = have[name]
        body = data[i + struct.unpack(">I", data[i + 4:i + 8])[0]:i + size]
        return not any(body) if part == "2EX" else not any(b & 31 for b in body)  # (the low 5 bits: its height)
    except (ValueError, struct.error, KeyError):
        return True


AGED = 600  # (seconds: a broken file older than this wasn't rekordbox's own write of the last minutes)


def anlz_lacking(usb, firsts, whole=None, settled=0, later=None):
    """{first file: {parts}} for each song whose analysis on the USB lacks a part: a .DAT, .EXT or .2EX that isn't
    there, isn't whole (anlz_ok) or is blank (anlz_blank). Only songs with a first file are looked at; whole: as
    anlz_broken (the .2EX remembered there too); settled: as anlz_broken."""
    out, whole = {}, {} if whole is None else whole
    now = time.time()
    for a in firsts:
        if settled and any(now - mtime(usb + a[:-3] + p) < settled for p in ("DAT", "EXT", "2EX")):
            if later is not None:
                later.append(a)
            continue
        want = set()
        for p in ("DAT", "EXT", "2EX"):
            f = usb + a[:-3] + p
            try:
                st = os.stat(f)
                if whole.get(f) == [st.st_size, st.st_mtime_ns]:
                    continue
                with open(f, "rb") as fh:
                    d = fh.read()
            except FileNotFoundError:
                want.add(p)
                continue
            except OSError:  # (can't be read now: next run)
                continue
            if anlz_ok(d) and not anlz_blank(d, p):
                whole[f] = [st.st_size, st.st_mtime_ns]
            else:
                want.add(p)
        if want:
            out[a] = want
    return out


def mtime(f):
    try:
        return os.stat(f).st_mtime
    except OSError:
        return 0


def anlz_broken(usb, firsts, whole=None, settled=0, later=None):
    """{first file: {file: bytes}} for each song whose DAT or EXT on the USB isn't whole (anlz_ok). whole: {file:
    [size, mtime]} of files found whole before, skipped while unchanged and kept up to date here. settled: a song
    with a file changed fewer seconds ago than this is left for later (still being written), and added to later."""
    bad, whole = {}, {} if whole is None else whole
    now = time.time()
    for a in firsts:
        if settled and any(now - fresh < settled for fresh in (mtime(usb + a[:-3] + p) for p in ("DAT", "EXT"))):
            if later is not None:
                later.append(a)
            continue
        files, ok = {}, True
        for p in ("DAT", "EXT"):
            f = usb + a[:-3] + p
            try:
                st = os.stat(f)
                if whole.get(f) == [st.st_size, st.st_mtime_ns]:
                    continue
                with open(f, "rb") as fh:
                    files[f] = fh.read()
            except OSError:  # (a file that can't be read now: left as it is, read again next run)
                continue
            if anlz_ok(files[f]):
                if not anlz_blank(files[f], p):  # (a blank one is read again: anlz_lacking looks at it)
                    whole[f] = [st.st_size, st.st_mtime_ns]
            else:
                whole.pop(f, None)
                ok = False
        if not ok:
            for p in ("DAT", "EXT"):  # (both read: the cues come from either)
                f = usb + a[:-3] + p
                try:
                    if f not in files and os.path.isfile(f):
                        with open(f, "rb") as fh:
                            files[f] = fh.read()
                except OSError:
                    files = None
                    break
            if files:
                bad[a] = files
    return bad


def anlz_mend(usb, firsts, backups, whole=None, settled=0, later=None, aged=None):
    """Each song's analysis files on the USB (firsts: their first file, as the library names it) that aren't whole
    (anlz_ok) made whole again: the cue lists made afresh from the cues the files hold (the .EXT's win, as in
    anlz_read), every other part kept byte for byte. The files it writes are copied to
    dj-backups/mend-anlz-<USB>-<time>/ first (a run that writes nothing copies nothing); each file written beside its
    place, then put in place. whole: as anlz_broken. Returns (songs mended, [files that couldn't be]). aged: a set
    given gets each mended song whose file was broken for over AGED seconds (not one rekordbox has just written: it
    may have shown it broken, waiting.swapped). A song with a file shorter than its header says
    (anlz_short) or a cut-off .EXT (anlz_cut) isn't mended: its files are said as not mended, for from_mac."""
    bad = anlz_broken(usb, firsts, whole, settled, later)
    n, failed, todo = 0, [], {}
    for a, files in bad.items():
        cut = sorted(f for f, d in files.items() if anlz_short(d) or f.upper().endswith(".EXT") and anlz_cut(d))
        if cut:  # (what it may have lost past the cut can't be made again here: left for rekordbox on this Mac)
            failed += cut
            continue
        try:
            have = anlz_merged(files)
        except Exception:
            failed += [f for f, d in files.items() if not anlz_ok(d)]
            continue
        alone, made, lost = dat_alone(files), {}, []
        for f, d in files.items():
            if anlz_ok(d):
                continue
            try:
                new = anlz_apply(d, have, f.upper().endswith(".EXT"), alone)
            except Exception:
                new = b""
            try:  # (whole, and every part but the cues exactly as it was: a waveform is never lost)
                same = anlz_ok(new) and anlz_rest(new) == anlz_rest(d)
            except Exception:
                same = False
            if same:
                made[f] = new
            else:
                lost.append(f)
        try:  # (every cue the song holds still there once written: a song with one file it can't mend keeps both)
            kept = not lost and anlz_merged({**files, **made}) == have
        except Exception:
            kept = False
        if not kept:
            failed += lost or sorted(made)
            continue
        todo[a] = files, made
    if not todo:  # (nothing to write: no backup, so one it can't mend never pushes the real ones out of the last 20)
        return 0, failed
    try:
        anlz_backup(usb, [f for files, made in todo.values() for f in made], backups, "mend")
    except OSError:  # (no room for the copy: nothing is written without one)
        return 0, sorted(failed + [f for files, made in todo.values() for f in made])
    for a, (files, made) in todo.items():
        try:  # changed since it was read (a cue set in rekordbox just now): theirs stays, read again next run
            for f in made:
                with open(f, "rb") as fh:
                    if fh.read() != files[f]:
                        raise OSError
        except OSError:
            if later is not None:
                later.append(a)
            continue
        done = True
        for f in sorted(made, key=lambda f: not f.upper().endswith(".EXT")):  # (the .EXT first: it holds them all)
            new, was = made[f], mtime(f)
            try:
                with open(f + ".crate-tmp", "wb") as fh:
                    fh.write(new)
                os.replace(f + ".crate-tmp", f)
                if aged is not None and time.time() - was > AGED:
                    aged.add(a)
            except OSError:  # (the USB full or read-only: this file stays as it was, said as not mended)
                try:
                    os.remove(f + ".crate-tmp")
                except OSError:
                    pass
                failed.append(f)
                done = False
                continue
            try:
                os.remove(os.path.join(os.path.dirname(f), "._" + os.path.basename(f)))
            except OSError:
                pass
            if whole is not None and not anlz_blank(new, f[-3:]):  # (a blank one: anlz_lacking looks at it again)
                st = os.stat(f)
                whole[f] = [st.st_size, st.st_mtime_ns]
        n += done
    return n, failed


def anlz_read(usb, have, failed=None):
    """{rel: {"files", "cues", "time"}} from each Crate song's analysis files on the USB. failed: a set that gets the
    songs whose files are there but can't be read (not the same as no cues in them)."""
    failed = set() if failed is None else failed
    out = {}
    for rel, h in have.items():
        dat = usb + h["anlz"] if h["anlz"] else ""
        files = [p for p in (dat, dat[:-3] + "EXT") if dat and os.path.isfile(p)]
        if not files:
            continue
        try:  # the EXT file's lists, with names and colours, win over the DAT file's (anlz_merged)
            data, was = {}, yourwork.stamp(*files)
            for p in files:
                with open(p, "rb") as f:
                    data[p] = f.read()
            if any(anlz_short(d) for d in data.values()):  # (never written: its whole files come from the Mac)
                failed.add(rel)
                continue
            cues = anlz_merged(data)
        except (OSError, ValueError, struct.error, IndexError):  # (cut off or unreadable: left for the mend)
            failed.add(rel)
            continue
        out[rel] = {"files": files, "time": max(os.path.getmtime(p) for p in files), "stamp": was,
                    "cues": {k: project("usbanlz", k, v, rel) for k, v in cues.items()}}
    return out


def anlz_backup(usb, files, backups, kind="cues"):
    """The analysis files about to change, copied to dj-backups/<kind>-anlz-<USB>-<time>/ (the last 20 kept)."""
    label = kind + "-anlz-" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in os.path.basename(usb))
    out = os.path.join(backups, f"{label}-{time.strftime('%Y%m%d-%H%M%S')}")
    n = 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(backups, f"{label}-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
    for p in files:
        to = os.path.join(out, os.path.relpath(p, usb))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copy2(p, to)
    if os.path.isdir(out) and kind != "mend":  # (where they're from: Sync history's Undo puts each back there, safesync; Put them back keeps its own)
        with open(os.path.join(out, ".from"), "w") as f:
            json.dump({"base": os.path.abspath(usb)}, f)
    mine = sorted(f for f in os.listdir(backups) if f.startswith(label + "-"))
    for old in mine[:-20]:
        shutil.rmtree(os.path.join(backups, old), ignore_errors=True)
    return out


def anlz_write(usb, have, full, backups):
    """Writes each song's whole cue set ({rel: {key: cue}}) into its analysis files."""
    files = [p for rel in full for p in have[rel]["files"]]
    anlz_backup(usb, files, backups)
    for rel, cues in full.items():
        for p in have[rel]["files"]:
            with open(p, "rb") as f:
                data = f.read()
            new = anlz_apply(data, cues, p.endswith(".EXT"), dat_alone(have[rel]["files"]))
            if new != data:
                tmp = p + ".crate-tmp"
                with open(tmp, "wb") as f:
                    f.write(new)
                os.replace(tmp, p)
            try:
                os.remove(os.path.join(os.path.dirname(p), "._" + os.path.basename(p)))
            except OSError:
                pass


# ---- smart cues (smartcues.py): Intro, Build-up, Drop, Breakdown, Outro in the hot cue slots still empty ---------

SMART_PLACES = ("mac", "usbdb", "usbanlz")  # rekordbox's: they also take the points with no free pad, as memory cues


IMPORTANCE = ("1.1 Bars", "Drop 1", "Build-up 1", "Drop 2", "Build-up 2", "Outro", "Breakdown", "Hit")  # (his order)


def importance(p):
    """Where a smart point comes when free pads are short (IMPORTANCE; a first one counts with or without its number, as
    "Drop" for "Drop 1" or "Breakdown 1" for "Breakdown"; any "... Hit" is Hit; the rest after, in time order)."""
    label = " ".join(str(p.get("label") or "").split())
    if label.endswith("Hit"):
        return len(IMPORTANCE) + 1  # (a Drop hit: only on a pad nothing else wants)
    one = {"Start": "1.1 Bars", **{x[:-2]: x for x in IMPORTANCE if x.endswith(" 1")}}
    label = label[:-2] if label.endswith(" 1") and label[:-2] not in one else label
    label = one.get(label, label)
    return IMPORTANCE.index(label) if label in IMPORTANCE else len(IMPORTANCE)


def smart_fill(points, have, to_ms, bar_ms, memory, put=None, named=lambda p: p.get("name") or p["label"],
               colored=None):
    """The smart points a place (or every place, as one) can take: ({key: cue} to add, how many found no free pad).
    have: the cues it holds, as [(key, cue)]. A point within a bar of a hot cue already there is left out (that part
    has its cue); the others go to the empty pads in time order, or, when some pads already hold cues, in order of
    importance (IMPORTANCE). With no pad left: a memory cue where memory is
    True and no cue is within a bar (never a Drop Hit's), else nothing. Nothing that's there is moved, renamed or replaced. put: gets the
    ids of the points that went in. named: a point's cue name (smartedit.shown)."""
    import smartcues
    taken = {k for k, _ in have}
    hot = [v["ms"] for k, v in have if k.startswith("hot:")]
    if any(p.get("pad") for p in points):  # (the drop layout: each on its own pad or not at all)
        go = [p for p in points if p.get("pad") and "hot:" + p["pad"] not in taken
              and all(abs(to_ms(p["s"]) - h) >= bar_ms for h in hot)]
        if put is not None:
            put.extend(p["id"] for p in go if "id" in p)
        return {"hot:" + p["pad"]: {"ms": to_ms(p["s"]), "name": named(p), "color": colored(p) if colored else
                                    smartcues.COLORS.get(p["label"].split(" ")[0], "#28e214")} for p in go}, \
            len(points) - len(go)
    every = [v["ms"] for _, v in have]
    free = [f"hot:{x}" for x in LETTERS if f"hot:{x}" not in taken]
    add, left = {}, 0
    ranked = len(free) < len(LETTERS)  # (some pads hold cues: the free ones go to the parts that matter most)
    if ranked:
        points = sorted(points, key=lambda p: (importance(p), p["s"]))
    ids = []
    for p in points:
        ms = to_ms(p["s"])
        if ms < 0 or any(abs(ms - h) < bar_ms for h in hot):
            continue
        cue = {"ms": ms, "name": named(p),
               "color": colored(p) if colored else smartcues.COLORS.get(p["label"].split(" ")[0], "#28e214")}
        if free:
            add[free.pop(0)] = cue
            hot.append(ms)
            every.append(ms)
        else:
            left += 1
            if not (memory and f"mem:{ms}" not in taken and not any(abs(ms - h) < bar_ms for h in every)) \
                    or str(p.get("label") or "").endswith("Hit"):  # (a Drop Hit goes only on a free pad, never a
                continue  # memory cue: none left, it's left out)
            add[f"mem:{ms}"] = cue
            every.append(ms)
        ids.append(p.get("id"))
    if ranked:  # (the chosen ones still sit on the pads in time order)
        got = list(zip(add.items(), ids))
        hot = sorted((g for g in got if g[0][0].startswith("hot:")), key=lambda g: g[0][1]["ms"])
        keys = iter(k for (k, _), _ in got if k.startswith("hot:"))
        got = [((next(keys), c), i) for (_, c), i in hot] + [g for g in got if not g[0][0].startswith("hot:")]
        add, ids = {k: c for (k, c), _ in got}, [i for _, i in got]
    if put is not None:
        put.extend(i for i in ids if i is not None)
    return add, left


def starts(dir, seen=[None]):
    """STARTS as The Crate's own analysis has it (dj_analyze.mark), read again when that changed. Serato, Traktor and
    VirtualDJ go by it from the first run on: whatever start is noted for the song's smart cues, and before its grid
    is settled (lead_of), a cue there stays on the same sound."""
    at, now = os.path.join(dir or "", "dj-analysis.json"), None
    try:
        st = os.stat(at) if dir else None
        now = st and (at, st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    if now is None or now != seen[0]:
        got = load(at, {}) if now else {}
        far = {rel: c.get("far") for rel, c in (got.items() if isinstance(got, dict) else ()) if isinstance(c, dict)}
        STARTS.clear()
        STARTS.update({n: s for rel, s in far.items() if isinstance(s, (int, float)) and s for n in (rel, nfc(rel))})
        seen[0] = now
    return STARTS


def ahead(rel, lead):
    """Seconds Serato (and Engine, as long as its start isn't measured) starts an MP3 before rekordbox: where ffmpeg
    does, 10 ms later (the old guess); rekordbox later by the encoder's lead (beats.py)."""
    import beats
    return lead - beats.ENGINE_MP3 if lead and os.path.splitext(rel)[1].lower() in NOT_ENGINE else 0.0


def smart_clock(place, rel, lead):
    """Seconds on rekordbox's clock to this place's milliseconds. An Engine MP3 whose start is measured (CLOCK) is
    read on rekordbox's clock already (never before Engine's time 0); else Engine and Serato start it earlier
    (ahead). lead: its start as noted; Serato's is the one found behind a big cover, where there is one (STARTS)."""
    if place == "engine" and rel in CLOCK:
        lo = first(rel)
        return lambda s: max(int(round(s * 1000)), lo)
    shift = ahead(rel, STARTS.get(rel, lead) if place == "serato" else lead) if place in ("engine", "serato") else 0.0
    return lambda s: int(round((s - shift) * 1000))


def smart_back(place, rel, lead):
    """This place's milliseconds to seconds on rekordbox's clock (smart_clock the other way)."""
    if place == "engine" and rel in CLOCK:
        return lambda ms: ms / 1000
    shift = ahead(rel, STARTS.get(rel, lead) if place == "serato" else lead) if place in ("engine", "serato") else 0.0
    return lambda ms: ms / 1000 + shift


def smart_ours(song, place, rel, cues, named=None, resave=True):
    """Which of a place's cues ({key: cue}) are The Crate's smart cues, still with the name and time it gave them
    (or that you gave them on the page): {key: point id, or None for one you took off}. A cue you renamed or moved on
    a deck is yours. (The USB's DAT files keep no names: a nameless cue there goes by its time alone, unless named,
    the same pads in a library that keeps names, shows a cue of yours on that pad: then it's yours.) resave: False
    leaves out a cue known only at a deck's re-saved time (smart_marks)."""
    import smartedit
    marks = smart_marks(song, place, rel, resave)
    clock = smart_clock(place, rel, song.get("lead", 0))
    yours = [(clock(ms / 1000), name) for ms, name in (song.get("labeled") or {}).get(rel) or ()]  # (yours: it only named them)
    out = {}
    for key, v in cues.items():
        if not v or not marks or v.get("end") is not None:  # (The Crate puts no loops: a loop on its cue is yours)
            continue
        bare = place == "usbanlz" and not v.get("name")
        twin = smart_twin(named, key, v) if bare and named else None
        if any(abs(v["ms"] - ms) <= SAME_MS and (bare or v.get("name") == name) for ms, name in yours):
            continue
        for ms, name, pid in marks:  # (a point before one taken off: they can't both be at one time)
            if abs(v["ms"] - ms) <= smartedit.NEAR_MS and (v.get("name") in name or (bare and (
                    not named or (twin is not None and (twin.get("name") or "") in name)))):
                out[key] = pid
                break
    return out


def smart_known(rel, song, twins, place, cues, named=None, lead=None):
    """smart_ours of the song and of its twins (smart_copies). lead: the song's in place of its record's."""
    lead = song.get("lead", 0) if lead is None else lead
    ours = smart_ours(song, place, rel, cues, named)
    for tw in twins:  # (a cue shared from it is on this file's clock: an .flac starts at 0, its .mp3 a bit later)
        for one in [tw] + ([{**tw, "lead": lead}] if tw.get("lead", 0) != lead else []):
            ours = {**smart_ours(one, place, rel, cues, named), **ours}
    return ours


def smart_crates(rel, song, twins, place, cues, state=None, named=None, lead=None):
    """The keys of a place's cues ({key: cue}) that are The Crate's, for the vote on bar 1 and Learn: its smart cues of
    the song and of its twins (smart_known), and the ones it knows only by their note (nameless_kept: state), which
    every place has once they're shared."""
    back = smart_back(place, rel, song.get("lead", 0) if lead is None else lead)
    return set(smart_known(rel, song, twins, place, cues, named, lead)) | nameless_kept(
        state or {}, rel, {k: dict(v, ms=back(v["ms"]) * 1000) for k, v in cues.items() if v})


def smart_old(rel, song, twins, places, bases, lead):
    """The Crate's cues still on Engine's old guessed clock (smart_marks) are where they start from (bases), as
    smart_edit has the song's own: merge() would share one at that time as your move, and nothing knows it there."""
    for p in places:
        if p.kind == "engine" and rel in CLOCK and p.cues(rel):
            known = [smart_known(rel, song, twins, kind, p.cues(rel), lead=lead) for kind in ("engine", "mac")]
            bases.setdefault(p.name, {}).update({k: p.cues(rel)[k] for k in known[0] if k not in known[1]})


def smart_marks(song, place, rel, resave=True):
    """Where (ms on that place's clock) and under which names The Crate put the song's smart cues: [(ms, names,
    point id, or None for one taken off)]. resave: also where a deck puts them when it saves the song's cues again,
    later by its MP3's start (resave_ms): only to know them as The Crate's, never a time to move one back to."""
    import smartedit
    mine = smartedit.placed(song)
    pts = [p for p in smartedit.ids(song) if p["id"] in mine]
    if not pts and not song.get("gone"):
        return []
    tos = [smart_clock(place, rel, song.get("lead", 0))]
    if place == "engine" and rel in CLOCK:  # (put there on the old guessed clock, before its start was measured)
        old = ahead(rel, song.get("lead", 0))
        tos.append(lambda s: int(round((s + CLOCK[rel] - old) * 1000)))
    if resave and rel in CLOCK:  # (and where a deck puts them when it saves the song's cues again: later by its start)
        tos.append(lambda s: resave_ms(rel, s))
    looks = [song.get("look")] + list(song.get("looks") or []) + [None]  # (names it gave under your earlier phrase names)
    marks = [(to(p["s"]), set().union(*(smartedit.forms(song, p["s"], smartedit.name(p, lk)) for lk in looks)), p["id"])
             for to in tos for p in pts]
    marks += [(to(w[0]), smartedit.forms(song, w[0], w[1]), p["id"]) for to in tos for p in pts for w in p.get("was") or []]
    marks += [(to(w[0]), smartedit.forms(song, w[0], w[1]), None) for to in tos for w in song.get("gone") or []]
    return marks


def resave_ms(rel, s):
    """Where a deck that saves the song's cues again puts a cue The Crate put at s seconds: later by the MP3's start
    (CLOCK), in ms on rekordbox's clock."""
    return int(round((s + CLOCK[rel]) * 1000))


def smart_names(song):
    """Every name The Crate gave the song's smart cues (under any of your phrase names, before a move, taken off)."""
    import smartedit
    mine = smartedit.placed(song)
    looks = [song.get("look")] + list(song.get("looks") or []) + [None]
    pts = [p for p in smartedit.ids(song) if p["id"] in mine]
    return set().union(*(smartedit.forms(song, p["s"], smartedit.name(p, lk)) for p in pts for lk in looks),
                       *(smartedit.forms(song, w[0], w[1]) for p in pts for w in p.get("was") or []),
                       *(smartedit.forms(song, w[0], w[1]) for w in song.get("gone") or []))


def smart_twin(named, key, v):
    """The cue on the same pad in a library that keeps names (a memory cue: the one at its time), or None: a nameless
    USB cue with none there is one you set on the deck, even on The Crate's time (a cue quantised onto it)."""
    import smartedit
    if key in named:
        return named[key]
    if key.startswith("mem:"):
        return next((c for k, c in named.items() if c and k.startswith("mem:") and
                     abs(c["ms"] - v["ms"]) <= smartedit.NEAR_MS), None)
    return None


def smart_named(rel, places, truth):
    """The song's cues in a library that keeps names, for the USB's nameless ones (smart_ours): the shared cues, else
    the USB's own rekordbox library; None when there is neither (they then go by time alone)."""
    return truth or next((q.cues(rel) for q in places if q.kind == "usbdb" and q.cues(rel)), None)


def smart_want(song, p, place, key, rel, lead):
    """The cue a smart point makes on this place (key: the pad it's on)."""
    import smartedit
    cue = {"ms": smart_clock(place, rel, lead)(p["s"]), "name": smartedit.shown(song, p),
           "color": smartedit.color(p, song.get("look"))}
    return cue if place == "serato" else project(place, key, cue, "")


def smart_fix(song, place, rel, cues, named=None):
    """What a place must get so The Crate's smart cues on it are as on the page: {key: cue, or None to take off}."""
    import smartedit
    pts = {p["id"]: p for p in smartedit.ids(song)}
    out, ours = {}, smart_ours(song, place, rel, cues, named)
    held = set(ours) - set(smart_ours(song, place, rel, cues, named, resave=False)) if rel in CLOCK else set()
    for key, pid in ours.items():
        v, p = cues[key], pts.get(pid)
        if p is None:
            out[key] = None
            continue
        want = smart_want(song, p, place, key, rel, song.get("lead", 0))
        if want is not None and key in held and abs(v["ms"] - resave_ms(rel, p["s"])) <= smartedit.NEAR_MS:
            want = dict(want, ms=v["ms"])  # (a deck's re-save of it, later by the MP3's start: The Crate's still,
            #                                 its time as the deck left it; only Put them back moves it, ticked)
        if smart_recolored(song, p, place, key, rel, v, want):
            want = dict(want, color=v["color"])  # a colour The Crate never gave it: yours, for this song; it stays
        if want is None or (want["ms"] == v["ms"] and want.get("name") == v.get("name")
                            and (not v.get("color") or not want.get("color") or code(v) == code(want))):
            continue
        if key.startswith("mem:"):  # a memory cue is known by its time: moved, it's another one
            out[key] = None
            key = f"mem:{want['ms']}"
            if cues.get(key) and key not in ours:  # one of yours is there already: it stays
                continue
        out[key] = want
    return out


def smart_recolored(song, p, place, key, rel, v, want=None):
    """True when the cue v (on pad key) of The Crate's point p has a colour The Crate never gave it, under any look it
    named parts by, as this place keeps colours (a memory cue: its own palette): you coloured it."""
    import smartedit
    want = want if want is not None else smart_want(song, p, place, key, rel, song.get("lead", 0))
    v = dict(v, color=undeck(key, v.get("color")))  # (a deck's own colours say nothing of yours)
    if want is None or not v.get("color") or not want.get("color") or code(v) == code(want):
        return False

    def gave(lk, label):
        raw = dict(want, color=smartedit.color(dict(p, label=label), lk))
        c = raw if place == "serato" else project(place, key, raw, "")
        return {code(raw)} | ({code(c)} if c else set())  # (the shared cues keep a memory cue's colour as given)
    return code(v) not in set().union(*(gave(lk, label) for lk in [song.get("look")] + list(song.get("looks") or []) + [None]
                                        for label in smartedit.labels(song, p)))  # (and a part's it marked before)


def smart_edit(rel, song, places, truth, bases, writes, keep, held):
    """Your edits on the page (renamed, moved, taken off) reach every place that has the song. keep: the shared
    cues (truth) change, and merge() takes the change everywhere; a cue taken off is taken off each place here
    (merge never takes one off). Places that can't be written now (rekordbox open): held, for next run. Returns the
    times (ms) of its cues whose colour you took off on a deck, for tint() to leave."""
    if not song.get("points") and not song.get("gone"):
        return []
    import cuemend, smartedit
    pts, bared = {q["id"]: q for q in smartedit.ids(song)}, []
    was = dict(truth)  # (the pads' names before this run takes any off: a USB's nameless cue goes by them)
    if keep:
        for p in places:  # (placed before cues were kept in step: the shared cues get them first)
            have = p.cues(rel) if p.kind in ("mac", "usbdb") else None
            for key in smart_ours(song, p.kind, rel, have or {}):
                if key not in truth:
                    truth[key] = clean(have[key])
        for key, v in smart_fix(song, "mac", rel, truth).items():
            if v is None:
                truth.pop(key, None)
            else:
                truth[key] = clean(v)
    for p in places:
        apart = p.kind == "engine" and rel in getattr(p, "mp3", {})
        cues = p.mp3[rel]["cues"] if apart else p.cues(rel)
        if cues is None:
            continue
        named = ({**was, **truth} or next((q.cues(rel) for q in places if q.kind == "usbdb" and q.cues(rel)), None)
                 if p.kind == "usbanlz" else None)  # (its pads with their names: a nameless cue of yours stays)
        out = smart_fix(song, p.kind, rel, cues, named)
        if out and not p.writable:  # (kept in step: merge() holds the change too, but the page's edit waits here)
            held.add(rel)
            continue
        if keep and not apart:
            were = smart_ours(song, p.kind, rel, {k: v for k, v in (bases.get(p.name) or {}).items() if v}, named)
            for key, pid in smart_ours(song, p.kind, rel, cues, named).items():  # merge() mustn't take the old one
                if were.get(key, pid) != pid:  # (another of its cues on the pad since the last run: you swapped
                    continue  # them there, and merge() takes that everywhere)
                v, base = cues[key], bases.setdefault(p.name, {})  # for your edit
                last = base.get(key)  # (None: a stick not seen before, which can't tell an edit from an old copy)
                had = (last or {}).get("color")
                off = bool(undeck(key, had)) and not v.get("color")

                def mine(c):
                    return smart_recolored(song, pts[pid], p.kind, key, rel, {**v, "color": c})
                saved = undeck(key, v.get("color")) == undeck(key, had) or (  # (a deck's own save of it: the stick's
                    p.kind == "usbdb" and v.get("color") in cuemend._forms(key, {"color": had}))  # by its code too)
                yours = last is not None and pid in pts and not saved and (  # (the part's own colour is your pick
                    off or mine(v.get("color")) or mine(had) or  # where it had one of yours, or you had it off)
                    not had and not (truth.get(key) or {}).get("color"))
                base[key] = clean({**v, "color": had}) if yours else v  # (but a colour you gave it there, or took
                if yours and off:  # off, since the last run is your edit: merge() takes that, and that alone)
                    bared.append((truth.get(key) or v)["ms"])  # (tint() goes by the shared cues' time)
            out = {k: v for k, v in out.items() if v is None}
        if out:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(out)
    return bared


def part_color(v, song, look=None, looks=(), tpl=None):
    """The colour of the part a cue is named after (smartedit.part_color), its bar in the song's own style or the one
    picked now (tpl); None for a name that is no part's."""
    import smartedit
    return next((c for t in dict.fromkeys((song.get("barfmt"), tpl))
                 if (c := smartedit.part_color(v.get("name") or "", look, looks, t))), None)


def tint_free(rel, song, truth, asked=False):
    """The cues a sync may give their part's colour (tint): The Crate's own still as it put them, and all of them in
    a song you just asked to redo. Yours otherwise only on your click, never by a sync (None: any)."""
    return None if asked else {k for k, pid in smart_ours(song, "mac", rel, truth).items() if pid is not None}


def tint(rel, song, truth, before, state, look=None, looks=(), tpl=None, only=None):
    """Gives each hot cue named after a part (smartedit.part_color: The Crate's names, your "1.1Bars") the part's
    colour in the shared cues (merge() takes it everywhere), where it has none or only what a deck gave it (undeck):
    a colour you picked stays, and so does every cue's place, name and pad. before: the shared cues before this run's
    own steps; only: the cues it may touch (tint_free). Kept in state["tint"] {rel: {"gave": [ms], "leave": [ms]}}: a
    colour you take off again stays off ("gave"), and so does one an Undo took off ("leave", undo_run). Returns the
    cues coloured, {key: [ms, colour]}."""
    import smartedit
    note, out = (state.get("tint") or {}).get(rel) or {}, {}

    def noted(what, ms):
        return any(abs(ms - m) <= smartedit.NEAR_MS for m in note.get(what) or ())
    for key, v in truth.items():
        want = part_color(v, song, look, looks, tpl) if v and letter(key) >= 0 and (only is None or key in only) else None
        if not want:
            continue
        was = before.get(key) or {}
        was = was if was.get("ms") == v["ms"] else v  # (smart_fix may have
        # given The Crate's own its colour already: the same step, for Undo)
        if was.get("color") and code(was) == code({"color": want}) or undeck(key, was.get("color")) not in (None, want) or \
                v.get("color") not in (was.get("color"), want):
            continue
        if noted("leave", v["ms"]) or not was.get("color") and noted("gave", v["ms"]):
            truth[key] = clean({**v, "color": was.get("color")})
            continue
        truth[key] = clean({**v, "color": want})
        out[key] = [v["ms"], want]
    tinted_note(state, rel, "gave", [ms for ms, _ in out.values()])
    return out


def but_tint(dir):
    """as_left(v, want, rel, key): whether a cue is still as Put them back left it, a part's colour The Crate gave it
    since (tint) aside: no change of yours, so its Undo takes it along."""
    import bartag, smartcues, smartedit
    state, look, tpl = load(os.path.join(dir, "cues-state.json"), {}), smartcues.load(dir).get("look"), bartag.chosen(dir)
    tracks, notes = state.get("tracks") or {}, state.get("tint") or {}

    def as_left(v, want, rel, key):
        if v == want or not v or not want or {**v, "color": None} != {**want, "color": None}:
            return v == want
        now = ((tracks.get(rel) or {}).get("truth") or {}).get(key) or {}
        return any(abs(now.get("ms", -9999) - m) <= smartedit.NEAR_MS for m in (notes.get(rel) or {}).get("gave") or ()) \
            and part_color(now, {}, look, (), tpl) == now.get("color")
    return as_left


def tinted_note(state, rel, what, at):
    """Notes the cues at these times (ms) in the song's colours: given ("gave") or left as they are ("leave")."""
    if at:
        note = state.setdefault("tint", {}).setdefault(rel, {})
        note[what] = sorted({*(note.get(what) or []), *at})


YOURS = None  # what you changed in the libraries since the last run (yourwork.find): set for each sync run
TWINS = {}  # {rel: [the smart cue records of its twins]}: set for each sync run (smart_twins), read by smart_own


def smart_twins(songs):
    """Each song's twins: the other files of it in the library, the same name in another format or folder (an .flac
    and the .mp3 made of it), with The Crate's own smart cue records: {rel: [records]}."""
    by = {}
    for r, s in songs.items():
        if isinstance(s, dict) and s.get("points"):
            by.setdefault(os.path.splitext(os.path.basename(r))[0].lower(), []).append(r)
    return {r: [songs[o] for o in rs if o != r] for rs in by.values() if len(rs) > 1 for r in rs}


def smart_copies(songs):
    """rel -> the smart cue records of the song's other files (the same name in another format or folder), whether the
    song has any worked out itself or not (smart_twins: only between songs that have)."""
    def stem(rel):
        return os.path.splitext(os.path.basename(rel))[0].lower()
    by = {}
    for r, s in songs.items():
        if isinstance(s, dict) and (s.get("points") or s.get("gone")):
            by.setdefault(stem(r), []).append(r)
    return lambda rel: [songs[r] for r in by.get(stem(rel), ()) if r != rel]


class Peek:
    """One place's cues of one song, for smart_vote: a copy, so working on it changes nothing in the run."""
    def __init__(self, p, rel):
        self.name, self.kind, self.writable, self.rel, self.p = p.name, p.kind, p.writable, rel, p
        self.have = json.loads(json.dumps(p.cues(rel)))
        self.skip, self.wait = {rel: set(getattr(p, "skip", {}).get(rel, ()))}, {}
        mp3 = getattr(p, "mp3", {})
        self.mp3 = {rel: mp3[rel]} if rel in mp3 else {}

    def cues(self, rel):
        return self.have if rel == self.rel else None

    def time(self, rel, key):
        return self.p.time(rel, key)


def smart_vote(dir, rel, song, places, state, pads, more=(), usb="", twins=(), lead=None):
    """Your own cues in a song kept in step, for bar 1 (smartcues.same_one): seconds on rekordbox's clock, as this
    run will leave them. A cue you moved in one app since the last run counts where it is now, not where the shared
    cues, or the apps it hasn't reached yet, still have it (smart_own counts every place: right for what's in the
    way of a smart cue, but there an old spot would vote against the new one). sync()'s own steps, in its order, on
    copies: Traktor's and VirtualDJ's, Serato's (more, usb: serato_reader's), your edit on the page (pads), then
    merge(). Nothing is taken in or asked here. lead: the song's, as just heard (song: its record from before)."""
    global GUARD
    import copy
    lead = lead_of(dir, rel, {rel: song}) if lead is None else lead
    t = json.loads(json.dumps((state.get("tracks") or {}).get(rel) or {}))
    truth, was = t.get("truth") or {}, {k: v for k, v in (t.get("truth") or {}).items() if v}
    there = [Peek(p, rel) for p in places]
    bases = {p.name: dict(t.get(p.name) or {}) for p in there}
    asks, quiet = GUARD, copy.copy(GUARD)
    if quiet is not None:  # (its answers, without its list of what waits)
        quiet.found, quiet.held = [], set()
    GUARD = quiet
    try:
        if rel not in pads:
            other_take(rel, truth, there, bases, state)
            here, serato = serato_name(usb) if usb else "", dict(more).get("serato")
            if here and serato is not None and not FOLLOW:
                have = {LETTERS.index(k[4:]): v for k, v in serato.items()}
                ours = smart_known(rel, song, twins, "serato", serato, lead=lead)
                first = rel not in ((state.get("seratoAt") or {}).get(here) or {})
                if first:
                    t[here], mine = serato_first(state, here, rel, have, ours, truth, lead)
                else:
                    mine = serato_new(state, here, rel, have, ours)
                if mine:
                    serato_take(rel, t, truth, there, bases, (here, mine, first), lead)
        for p in there:  # (an MP3 first kept in step with Engine, as in sync())
            if p.kind == "engine" and rel in CLOCK and p.name not in t:
                bases[p.name].update({k: v for k, v in (p.cues(rel) or {}).items() if k in truth})
        if rel in pads:
            pad_apply(rel, pads[rel], there, truth, bases, {}, [], set(), t)
        crates = {k for k in smart_nameless(rel, song, there, was, twins) if not truth.get(k)}  # (as in sync())
        smart_old(rel, song, twins, there, bases, lead)
        merge(rel, there, truth, bases, [])
    finally:
        GUARD = asks
    apart = []  # (Engine's own copy of an MP3 it doesn't share: less the pads that only show where a cue was)
    for p in there:
        if p.kind == "engine" and rel in p.mp3:
            back = smart_back("engine", rel, lead)
            apart.append(("engine", {k: v for k, v in (p.mp3[rel]["cues"] or {}).items() if v and not (
                was.get(k) and truth.get(k) != was[k] and abs(back(v["ms"]) * 1000 - was[k]["ms"]) <= SAME_MS)}))
    return smart_own(rel, song, [], {k: v for k, v in truth.items() if k not in crates}, apart, twins=twins, lead=lead,
                     state=state)


def smart_nameless(rel, song, places, truth, twins=()):
    """The pads only the USB's analysis files have, with a smart cue of The Crate's (or of a twin's): they keep no
    names, so once merge() has taken one into the shared cues it no longer shows whose it is (smart_ours)."""
    named, out = smart_named(rel, places, truth), set()
    for p in places:
        if p.kind == "usbanlz":
            for one in [song, *twins]:
                out |= set(smart_ours(one, p.kind, rel, p.cues(rel) or {}, named))
    return {k for k in out if not truth.get(k) and not any((p.cues(rel) or {}).get(k) for p in places
                                                           if p.kind != "usbanlz")}


def nameless_kept(state, rel, truth):
    """The pads whose shared cue is one of The Crate's that came in with no name (nameless_note), still as it came: a
    name, another time or a loop since makes it yours."""
    kept = (state.get("nameless") or {}).get(rel) or {}
    return {k for k, ms in kept.items() if (v := (truth or {}).get(k)) and not v.get("name")
            and v.get("end") is None and abs(v["ms"] - ms) <= SAME_MS}


def nameless_note(state, rel, truth, bare=(), back=None):
    """Keeps in the state which of a song's shared cues are The Crate's from the USB's analysis files (bare:
    smart_nameless, from just before merge() took them in): afterwards nothing else tells them from yours. back:
    the ones a run dropped (its "nameless" in cues-history.json), for each whose cue an Undo has put back."""
    kept = (state.get("nameless") or {}).get(rel) or {}
    now = {k: back[k] for k in nameless_kept({"nameless": {rel: back}}, rel, truth)}
    now.update({k: kept[k] for k in nameless_kept(state, rel, truth)})
    now.update({k: truth[k]["ms"] for k in bare if truth.get(k) and not truth[k].get("name")})
    if now:
        state.setdefault("nameless", {})[rel] = now
    elif kept:
        state["nameless"].pop(rel)


def read_before(state):
    """seen(place, song): whether an earlier run read that song's cues there, from the state as that run left it: what
    has no name there now is new, or was seen without one. False for a place never read, a song only in the library
    since, and an MP3 kept apart on Engine till now (its start wasn't known): their cues without a name can be old."""
    places = {n for t in state["tracks"].values() for n in t if n != "truth"} | set(state.get("read") or ())
    met = set(state["met"]) if "met" in state else None  # (None: a state from before this was kept)
    apart = {n: set(rels) for n, rels in (state.get("apart") or {}).items()}

    def seen(p, rel):
        if p.name not in places or met is not None and rel not in met:
            return False
        if p.kind != "engine":
            return True
        if p.name in apart:
            return rel not in apart[p.name]
        return p.name in (state["tracks"].get(rel) or {}) or not rel.lower().endswith(NOT_ENGINE)
    return seen


def read_now(state, places, rels, full):
    """Keeps in the state what read_before() and resaved() need next time: the songs this run had (full: all there
    are), the ones Engine holds apart, and each MP3's start as its place's cues were kept with."""
    state["met"] = sorted(set(rels) if full else set(rels) | set(state.get("met") or state["tracks"]))
    for p in places:
        if p.kind != "engine":
            continue
        apart = set(getattr(p, "mp3", None) or {}) | set((state.get("apart") or {}).get(p.name) or ())
        state.setdefault("apart", {})[p.name] = sorted(  # (till Engine has read it; a song that's gone: dropped)
            rel for rel in apart if (rel not in rels and not full) or (rel in rels and p.cues(rel) is None))
        starts = state.setdefault("starts", {}).setdefault(p.name, {})
        for rel in rels:
            kept = (state["tracks"].get(rel) or {}).get(p.name)
            if kept and p.cues(rel) is None:  # (not read there this time: its cues are kept as they were, so is this)
                continue
            if kept and (first(rel) or rel.lower().endswith(NOT_ENGINE)):
                starts[rel] = first(rel)
            elif p.cues(rel) is not None or full and rel not in state["tracks"]:
                starts.pop(rel, None)


def name_cues(namer, rel, records, places, truth, before, state, known, writes, bases, hist, n, held, skip, wait=False,
              look=None):
    """Gives a song's new cues without a name their names (cuename.py), right after merge() worked out what each place
    gets (writes, its history from n on): the name goes along with the cue, or alone where the cue is already, and
    with it the part's colour where the cue has none of yours (tint; look: your phrase names and colours). Undo
    takes only the name off (an added cue stays, as ever), or puts the one it had back. A cue two apps changed that
    waits for your Go gets none: it would go over both edits. Returns the cues named, {pad: ms}, and which of them had
    a name of The Crate's before, {pad: its "gave" entry}. records: the song's smart cue record and its copies'; known:
    the places read on an earlier run, as read_before() tells them (known(place, song)); wait: only note which are new,
    named on a later run."""
    import cuename
    notes = state.setdefault("labels", {})
    note = notes.get(rel) or {}

    def bare_at(key, ms, deck):
        return any(known(p, rel) and (p.kind == "engine" or not deck) and (v := (p.cues(rel) or {}).get(key))
                   and not v.get("name") and near(p.kind, rel, v["ms"], ms) for p in places)
    cuename.settle(note, truth, before, bare_at)
    gave = dict(note["gave"])
    asked = {k for r, k in (GUARD.held if GUARD is not None else ()) if r == rel}
    got = {} if wait else namer.song(rel, truth, note, skip, asked)
    for key, name in got.items():
        was, truth[key] = truth[key], clean({**truth[key], "name": name})
        part = part_color(truth[key], {}, look, (), namer.tpl)
        if part and was.get("color") != part and undeck(key, was.get("color")) in (None, part):
            truth[key]["color"] = part
            tinted_note(state, rel, "gave", [was["ms"]])
        for p in places:
            have = p.cues(rel)
            want = None if have is None else project(p.kind, key, truth[key], rel)
            if want is None or key in getattr(p, "skip", {}).get(rel, ()):
                continue
            v = have.get(key)
            row = next((h for h in hist[n:] if (h["rel"], h["key"], h["place"]) == (rel, key, p.name)
                        and not h.get("lost")), None)
            if v == want:  # (named so there already: nothing to write)
                if row:
                    hist.remove(row)
                    writes[p.name].pop(key, None)
                bases[p.name][key] = v
            elif not p.writable:  # (rekordbox is open: its side gets the name next run)
                held.add((rel, key))
                if v is not None:
                    bases[p.name][key] = v
            else:
                writes.setdefault(p.name, {})[key] = want
                if row:
                    row["old"], row["new"] = row["new"] if row["old"] is None else row["old"], want
                else:
                    hist.append({"rel": rel, "key": key, "place": p.name, "new": want,
                                 "old": v if v is not None else project(p.kind, key, was, rel)})
    note = {k: v for k, v in note.items() if v}
    if note:
        notes[rel] = note
    else:
        notes.pop(rel, None)
    mine = [list(g) for _, g in sorted((note.get("gave") or {}).items())]
    for one in records:  # (so they are never taken for The Crate's own cues: smart_ours)
        had = {r: g for r, g in (one.get("labeled") or {}).items() if r != rel}
        had.update({rel: mine} if mine else {})
        one.pop("labeled", None)
        if had:
            one["labeled"] = had
    return {k: truth[k]["ms"] for k in got}, {k: gave[k] for k in got if k in gave}


def smart_own(rel, song, places, truth, more=(), names=False, twins=None, lead=None, state=None):
    """Your own cues in the song: seconds on rekordbox's clock, from every library (The Crate's smart ones left
    out, a twin's too: TWINS, the cues The Crate put for the same song in another format, "Excision & Wooli - Name
    Drop.flac"'s on the USB's .mp3 of it, are no cues of yours on the .mp3: Michael, Dec 20, its auto cues stayed
    the old ones). more: (place kind, {key: cue}) from elsewhere (Serato's tags). names: [(seconds, name, colour)]
    instead. twins: these records in place of TWINS'. lead: the song's in place of its record's. state: the nameless
    ones it notes are left out too (smart_crates)."""
    lead, out = song.get("lead", 0) if lead is None else lead, []
    twins = TWINS.get(rel) or () if twins is None else twins
    every = [("mac", truth)] + [(p.kind, p.mp3[rel]["cues"] if p.kind == "engine" and rel in getattr(p, "mp3", {})
                                 else p.cues(rel)) for p in places] + list(more)
    named = smart_named(rel, places, truth)
    for kind, cues in every:
        if not cues:
            continue
        ours = smart_crates(rel, song, twins, kind, cues, state, named if kind == "usbanlz" else None, lead)
        back = smart_back(kind, rel, lead)
        out += [(back(v["ms"]), v.get("name") or "", v.get("color")) if names else back(v["ms"])
                for k, v in cues.items() if v and k not in ours]
    return out


def smart_lock(rel, song, places, truth, more=()):
    """The ids of The Crate's points (the ones it put) that a library shows you changed: moved, renamed, recoloured
    or taken off. Each is yours everywhere from then on (smartcues.rerun keeps it as it is). A library that holds a
    cue with a name The Crate gave (or one of them still) got them: there, every one not as The Crate put
    it is yours, so moving them all (a bar on, on the deck or in rekordbox), or dragging one and taking the rest off,
    makes the song all yours. A library with none of them, by name at any time or at their times under another name
    (the USB's nameless DAT cues: on their pads), never got them (a cue of yours there on bar 1 is no change to The
    Crate's); one not taken off anywhere but gone from them all is yours too. Not yours: one a library can't hold
    (a memory cue in Engine or Serato: hot cues only there), nor The Crate's start cue where the library has your
    "1.1Bars" on the first downbeat ("1.1 Bars", rekordbox's own: kept in step, it took the pad), as it wasn't
    changed, only never kept."""
    import smartedit
    mine = smartedit.placed(song)
    pts = {p["id"]: p for p in smartedit.ids(song)}
    named = smart_named(rel, places, truth)
    every = [("truth", "mac", truth)] + [(p.name, p.kind, p.mp3[rel]["cues"] if p.kind == "engine" and
                                          rel in getattr(p, "mp3", {}) else p.cues(rel)) for p in places] + [
        (None, kind, cues) for kind, cues in more]
    if not truth and all(cues is None for _, _, cues in every[1:]):
        return None  # (the song is on no library here: nothing to tell, its redo waits for one that has it)
    put = set(song.get("done") or [])  # (the libraries The Crate put them on)
    found = [(name, kind, cues, smart_ours(song, kind, rel, cues, named if kind == "usbanlz" else None))
             for name, kind, cues in every if cues or (cues is not None and name in put)]
    pads = {k for *_, ours in found for k, pid in ours.items() if pid is not None and not k.startswith("mem:")}
    keys = {}  # (the pads each point is on where it is seen: a memory cue isn't looked for where none can go)
    for *_, ours in found:
        for k, pid in ours.items():
            keys.setdefault(pid, set()).add(k)
    lead, first = song.get("lead", 0), smartedit.down(song)

    def holds(kind, pid):
        ks = keys.get(pid)
        if not ks or pid not in pts:
            return True
        if kind == "serato":
            return any(k.startswith("hot:") for k in ks)
        return kind != "engine" or any(smart_want(song, pts[pid], kind, k, rel, lead) is not None for k in ks)

    def start(kind, cues, pid):  # (your start cue on The Crate's, on the first downbeat: it was never changed; a
        # cue of yours there is smartedit.none_own's, by where it sits; The Crate's renamed is a change of yours)
        p = pts.get(pid)
        tol = smartedit.start_tol(song.get("bar"))
        if p is None or p["label"] not in ("Intro", "Start") or abs(p["s"] - first) > tol:
            return False
        at = smart_clock(kind, rel, lead)(p["s"])
        return any(v and re.search(r"1\.1\s*bars?\b", (v.get("name") or "").lower()) and
                   abs(v["ms"] - at) <= tol * 1000 for v in cues.values())
    given = smart_names(song)
    seen, lock = set(), set()
    for name, kind, cues, ours in found:
        got = {pid for pid in ours.values() if pid is not None}
        at = [ms for ms, _, pid in smart_marks(song, kind, rel) if pid is not None]
        if not got and name not in put and not any(v and (v.get("name") in given or any(abs(v["ms"] - ms) <= smartedit.NEAR_MS for ms in at)
                                      if v.get("name") else kind == "usbanlz" and k in pads) for k, v in cues.items()):
            continue  # (none of the song's smart cues here, by name or at their times: it never got them)
        got |= {pid for pid in mine - got if start(kind, cues, pid)}
        seen |= got
        lock |= {pid for pid in mine - got if holds(kind, pid)}
        lock |= {pid for k, pid in ours.items() if pid in mine and pid in pts and
                 not (name != "truth" and truth.get(k) and cues[k].get("color") ==
                      (project(kind, k, truth[k], rel) or {}).get("color")) and  # (the shared cue's own, in this
                 smart_recolored(song, pts[pid], kind, k, rel, cues[k])}  # library's form: that one tells)
    return lock | (mine - seen)


def smart_seen(rel, song, places, truth):
    """The song's cues for the page's waveform, smart ones left out: [[seconds, name, colour]]."""
    import smartedit
    lead, got = song.get("lead", 0), []
    for kind, cues in [("mac", truth)] + [(p.kind, p.cues(rel)) for p in places]:
        if not cues:
            continue
        ours, back = smart_ours(song, kind, rel, cues), smart_back(kind, rel, lead)
        got += [[round(back(v["ms"]), 3), v.get("name") or "", v.get("color") or ""]
                for k, v in cues.items() if v and k not in ours]
    out = []
    for c in sorted(got):
        if out and c[0] - out[-1][0] <= smartedit.SAME_S:
            out[-1][1], out[-1][2] = out[-1][1] or c[1], out[-1][2] or c[2]
            continue
        out.append(c)
    return out


def smart_find(dir, src, rels, places, budget, data=None, before=None, ahead=None, own=None):
    """Each song's parts (smart-cues.json), with rekordbox's own phrases where it analysed the song."""
    import smartcues
    mac = next((p for p in places if p.kind == "mac"), None)
    pssi = {rel: (dat[:-4] + ".EXT", dat) for rel, dat in analyses(mac).items()}
    return smartcues.find(dir, src, rels, pssi, budget, data, before, ahead, own)


def analyses(mac):
    """{rel: rekordbox's .DAT analysis file on this Mac} for the songs rekordbox on this Mac has analysed."""
    out = {}
    if mac is None:
        return out
    share = os.environ.get("REKORDBOX_SHARE") or os.path.join(os.path.dirname(mac.file), "share")
    if not os.path.isdir(share):
        share = os.path.expanduser("~/Library/Pioneer/rekordbox/share")
    for rel, h in mac.have.items():
        if h.get("anlz"):
            out[rel] = share + h["anlz"] if h["anlz"].startswith("/") else os.path.join(share, h["anlz"])
    return out


def clock(dir, src, rels, mac, problems, budget=120.0):
    """Fills CLOCK and WHY: each MP3's exact start in Engine against rekordbox (mp3clock.py), measured once per
    file against rekordbox's own waveform of it on this Mac; a song not measured yet (over budget) is in neither."""
    CLOCK.clear()
    WHY.clear()
    songs = [r for r in rels if os.path.splitext(r)[1].lower() in NOT_ENGINE]
    if not songs or not dir:
        return
    dat = analyses(mac)
    try:
        import mp3clock
        got, why = mp3clock.clocks(dir, src, {r: dat[r][:-4] + ".EXT" if r in dat else "" for r in songs}, budget)
    except Exception as e:
        problems.append(f"MP3 start times couldn't be measured: {e}")
        return
    CLOCK.update(got)
    WHY.update(why)


def smart_place(rel, song, places, truth, writes, marks, keep, more=lambda: ()):
    """Puts one song's smart points where they can go. keep (cues kept in step): into the shared cues (truth), from
    where every place gets them, as one, judged against every place's cues; and to Engine's MP3s, which are kept
    apart, on Engine's clock. Not kept in step: each place on its own. Each place gets them once per song (a cue you
    take out isn't put back). Only a song with no cues of yours anywhere (one where it starts counts as none; more():
    Serato's, read only when needed), unless you asked for it (then only its empty pads, as always). marks gets
    (rel, place name, cues placed, points without a pad)."""
    import smartedit
    done = set(song.get("done") or [])
    pts, bar = smartedit.ids(song), int(song.get("bar", 0) * 1000)
    named = lambda p: smartedit.shown(song, p)  # noqa: E731
    colored = lambda p: smartedit.color(p, song.get("look"))  # noqa: E731
    if not pts or not bar:
        return
    there = [p for p in places if p.cues(rel) is not None]
    apart = [p for p in places if p.kind == "engine" and rel in getattr(p, "mp3", {}) and p.name not in done]
    if keep:
        todo = ("truth" not in done and there) or apart
    else:
        todo = [p for p in places if p.writable and p.name not in done and
                (p.cues(rel) is not None or rel in getattr(p, "mp3", {}))]
    if not todo:
        return
    if not song.get("asked") and not smartedit.none_own(smart_own(rel, song, places, truth, more()), pts, song.get("down"), song.get("bar")):
        song["own"] = True  # yours are there: smart cues stay out of it
        return
    song.pop("own", None)
    if not (song.get("placed") or song.get("put") or song.get("done")) and \
            int(song.get("v") or 0) >= smartedit.VERSION:  # (first put in: worked out by this version, with the
        song.setdefault("re", smartedit.VERSION)  # settings learnt, so no redo of it is due; older points, left over
        # when the time ran out, are redone once they're in)
    if keep:
        if "truth" not in done and there:
            have = list(truth.items()) + [kv for p in there for kv in p.cues(rel).items()]
            put = []
            add, left = smart_fill(pts, have, smart_clock("mac", rel, 0), bar, True, put, named, colored)
            truth.update({k: clean(v) for k, v in add.items()})
            song["put"] = sorted(smartedit.placed(song) | set(put))  # (in the shared cues now: The Crate's)
            marks.append((rel, "truth", len(add), left, put))
        for p in apart:
            put = []
            add, left = smart_fill(pts, list(p.mp3[rel]["cues"].items()),
                                   smart_clock("engine", rel, song.get("lead", 0)), bar, False, put, named, colored)
            if add:
                writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
            marks.append((rel, p.name, len(add), left, put))
        return
    for p in todo:
        h = p.cues(rel) if p.cues(rel) is not None else p.mp3[rel]["cues"]
        put = []
        add, left = smart_fill(pts, list(h.items()), smart_clock(p.kind, rel, song.get("lead", 0)), bar,
                               p.kind in SMART_PLACES, put, named, colored)
        add = {k: project(p.kind, k, v, "") for k, v in add.items()}
        put = [i for i, v in zip(put, add.values()) if v]  # (put and add are in the same order)
        add = {k: v for k, v in add.items() if v}
        if add:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
        marks.append((rel, p.name, len(add), left, put))


def smart_refill(rel, song, places, truth, writes, marks, keep, more=lambda: (), sure=False):
    """After a redo (smartcues.rerun): the song's new points ("fill", parts it hadn't had) go in the empty pads of
    each place that has its smart cues already, once ("filled"), as smart_place does for a new song: never on a pad
    or within a bar of a cue there, and only in a song with no cues of yours anywhere (or one you asked for). Each
    place is judged by what it holds after this run's moves (its own cues The Crate put go by the shared ones).
    True when it put any on a pad: then its pads go in song order (smart_reorder), as after the redo itself (Ultraviolet,
    Dec 21: its new Intro went on the one free pad, H, after the drops). sure: the song was judged yours-free already
    (cuemend.py, on its cues as they are put back: the libraries still hold a deck's re-save of them till then)."""
    import smartedit
    fill = set(song.get("fill") or [])
    pts = [p for p in smartedit.ids(song) if p["id"] in fill]
    bar = int(float(song.get("bar") or 0) * 1000)
    if not pts or not bar:
        return False
    done, filled = set(song.get("done") or []), set(song.get("filled") or [])
    if not ({p.name for p in places} | ({"truth"} if keep else set())) & (done - filled):
        return False  # (every place here has had them: nothing to look at, Serato's tags included)
    every = smartedit.ids(song)
    if not song.get("asked") and not sure and not smartedit.none_own(smart_own(rel, song, places, truth, more()), every,
                                                                      song.get("down"), song.get("bar")):
        song.pop("fill")  # (yours are there: the new ones stay off, as for a new song)
        return False
    named = lambda p: smartedit.shown(song, p)  # noqa: E731
    colored = lambda p: smartedit.color(p, song.get("look"))  # noqa: E731

    def after(p, cues):  # (what a place holds once this run's writes are in)
        out = {**cues, **((writes.get(p.name) or {}).get(rel) or {})}
        return [(k, v) for k, v in out.items() if v]
    hot = lambda add: any(k.startswith("hot:") for k in add)  # noqa: E731
    padded = False
    if keep:
        there = [p for p in places if p.cues(rel) is not None]
        if "truth" in done and "truth" not in filled and there:
            names = smart_named(rel, places, truth)
            have = list(truth.items()) + [(k, v) for p in there for k, v in p.cues(rel).items()
                                          if v and k not in smart_ours(song, p.kind, rel, p.cues(rel),
                                                                       names if p.kind == "usbanlz" else None)]
            put = []
            add, left = smart_fill(pts, have, smart_clock("mac", rel, 0), bar, True, put, named, colored)
            truth.update({k: clean(v) for k, v in add.items()})
            padded |= hot(add)
            song["put"] = sorted(smartedit.placed(song) | set(put))  # (in the shared cues now: The Crate's)
            marks.append((rel, "truth", len(add), left, put))
        for p in places:
            if p.kind == "engine" and rel in getattr(p, "mp3", {}) and p.name in done and p.name not in filled:
                put = []
                add, left = smart_fill(pts, after(p, p.mp3[rel]["cues"]), smart_clock("engine", rel, song.get("lead", 0)),
                                       bar, False, put, named, colored)
                if add:
                    writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
                padded |= hot(add)
                marks.append((rel, p.name, len(add), left, put))
        return padded
    for p in places:
        h = p.cues(rel) if p.cues(rel) is not None else (getattr(p, "mp3", {}).get(rel) or {}).get("cues")
        if h is None or not p.writable or p.name not in done or p.name in filled:
            continue
        put = []
        add, left = smart_fill(pts, after(p, h), smart_clock(p.kind, rel, song.get("lead", 0)), bar,
                               p.kind in SMART_PLACES, put, named, colored)
        add = {k: project(p.kind, k, v, "") for k, v in add.items()}
        put = [i for i, v in zip(put, add.values()) if v]
        add = {k: v for k, v in add.items() if v}
        if add:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
        padded |= hot(add)
        marks.append((rel, p.name, len(add), left, put))
    return padded


def smart_put(song):
    """The song as smart_ours() reads it after a redo: with the points this run's refill put on a place's free pads,
    noted as put once the run is done (smart_mark)."""
    import smartedit
    return {**song, "put": sorted(smartedit.placed(song) | set(song.get("fill") or []))}


def smart_order(song, kind, rel, cues, named=None, lift=False):
    """After a redo: The Crate's own hot cues in the song, as it put them (not yours: smartedit.his()), back in song
    order over the pads they hold, so A to H read as the song plays (FIXION's "6 Foot 7 Foot", Dec 19: its new
    Build-up 1 had gone on H, after Drop 1 on B). Your own cues, and The Crate's you changed, keep their pads. lift:
    The Crate's memory cues, put there when no pad was free, go up to the pads now free (the most important first, as
    smart_fill() chose them; never within a bar of a hot cue), each memory cue taken off (Let It Rock, Dec 17: a redo
    took Build-ups off B and H, and its Drop 3 and Outro stayed memory cues). cues: {key: cue}. Returns {key: cue}
    for the pads that change, None for a memory cue taken off."""
    import smartedit
    if smartedit.laid(song):  # (each on the pad the layout gives it)
        return {}
    pts = {p["id"]: p for p in smartedit.ids(song)}
    mine = {k: pid for k, pid in smart_ours(smart_put(song), kind, rel, cues, named).items()
            if cues.get(k) and pid in pts and not smartedit.his(song, pts[pid])}
    ours = [k for k in mine if k.startswith("hot:")]
    up, bar = {}, int(float(song.get("bar") or 0) * 1000)
    if lift and bar:
        free = [f"hot:{x}" for x in LETTERS if not cues.get(f"hot:{x}")]
        hot = [v["ms"] for k, v in cues.items() if k.startswith("hot:") and v]
        for k in sorted((k for k in mine if k.startswith("mem:")), key=lambda k: (importance(pts[mine[k]]),
                                                                                  cues[k]["ms"])):
            ms, p = cues[k]["ms"], pts[mine[k]]
            if free and not any(abs(ms - h) < bar for h in hot):
                up[free.pop(0)], up[k] = {"ms": ms, "name": smartedit.shown(song, p),
                                          "color": smartedit.color(p, song.get("look"))}, None
                hot.append(ms)
    now = {**cues, **up}
    keys = sorted(ours + [k for k, v in up.items() if v], key=letter)
    got = dict(zip(keys, sorted((now[k] for k in keys), key=lambda v: v["ms"])))
    return {**{k: None for k, v in up.items() if v is None}, **{k: v for k, v in got.items() if cues.get(k) != v}}


def smart_reorder(rel, song, places, truth, writes, keep):
    """smart_order() for a song this run takes a redo (or a refill) to the decks: the shared cues (keep), from where
    merge() takes them everywhere, and Engine's MP3s kept apart; not kept in step, each place it can write now on its
    own (the USB's nameless pads go by its library's names). A memory cue of The Crate's gone up to a pad is taken off
    each place here (merge never takes one off), only when every place with the song can be written now."""
    def after(p, cues):  # (what a place holds once this run's writes are in)
        out = {**cues, **((writes.get(p.name) or {}).get(rel) or {})}
        return {k: v for k, v in out.items() if v}
    apart = lambda p: p.kind == "engine" and rel in getattr(p, "mp3", {})  # noqa: E731
    if keep:
        before = dict(truth)
        got = smart_order(song, "mac", rel, truth, lift=all(p.writable for p in places if p.cues(rel) is not None))
        for k, v in got.items():
            if v is None:
                truth.pop(k, None)
            else:
                truth[k] = clean(v)
        gone = set(smart_ours(smart_put(song), "mac", rel, {k: before[k] for k, v in got.items() if v is None}).values())
        names = smart_named(rel, places, before) if gone else None
        for p in places if gone else ():
            if not apart(p) and p.cues(rel) is not None:
                for k, pid in smart_ours(smart_put(song), p.kind, rel, after(p, p.cues(rel)),
                                         names if p.kind == "usbanlz" else None).items():
                    if k.startswith("mem:") and pid in gone:
                        writes.setdefault(p.name, {}).setdefault(rel, {})[k] = None
    views = {}
    for p in places:
        if keep and not apart(p):
            continue
        cues = p.mp3[rel]["cues"] if apart(p) else p.cues(rel)
        if cues is not None and p.writable:
            views[p.name] = (p, after(p, cues))
    named = next((v for p, v in views.values() if p.kind == "usbdb" and v), None)
    for p, view in views.values():
        got = smart_order(song, p.kind, rel, view, named if p.kind == "usbanlz" else None, lift=True)
        if got:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(got)


def smart_serato(dir, src, usb, rels, data, marks, problems, mine=lambda rel, more: [], want=None, refill=True,
                 seen=None, failed=None, order=()):
    """Serato keeps cues in the song file itself: on a USB Serato has used (its _Serato_/database V2), the USB's copy
    of each song gets the smart points in its empty Serato pads, only in its tag's spare room, written on a copy
    swapped in (seratoswap.py): the file keeps its size (usb_tidy.py never takes it for an older copy) and its time
    moves on, so the backups see it. The Mac's file isn't touched. Each
    USB is noted on its own ("serato@<USB>"), so a cue you take out in Serato isn't put back. Only a song with none
    of your own cues (mine(rel, Serato's): the rest, in seconds), unless you asked; your edits on the page reach the
    copies that have them. want: the songs that get smart cues (all with points when None). refill False (smart
    cues off): a redo's new points ("fill") don't go in. seen ({rel: []}): what changed in those songs' pads, for
    Undo ({"rel", "key", "place", "old", "new"}). failed (a set): gets the songs whose write failed (tried again
    next run). order: the songs this run takes a redo to (smart_order: The Crate's pads in song order)."""
    if not usb or not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        return
    import layout, place, serato, seratoswap, smartedit
    starts(dir)
    name = serato_name(usb)
    folder = place.folder(usb, dir)
    there = layout.places(folder, rels)
    for rel in rels:
        song = data["songs"].get(rel) or {}
        done = name in (song.get("done") or [])
        edit = done and (song.get("rev", 0) != (song.get("srev") or {}).get(name, 0) or  # (or a redo's new points
                         bool(refill and song.get("fill") and name not in (song.get("filled") or [])))  # still to go in)
        if not edit and (done or not song.get("points") or not song.get("bar") or
                         (want is not None and rel not in want)):
            continue
        copy = os.path.join(folder, there.get(rel, rel))
        try:
            if not os.path.isfile(copy):  # not on this USB yet: next time
                continue
            have = serato.cues(copy)
            if have is None:  # a kind of file Serato's cues can't be put in
                continue
            pads = {f"hot:{LETTERS[i]}": v for i, v in have.items() if i < 8}
            if edit:
                fix = {LETTERS.index(k[4:]): v for k, v in smart_fix(song, "serato", rel, pads).items()}
                put, add, left = [], {}, 0
                fill = set(song.get("fill") or []) if refill and name not in (song.get("filled") or []) else set()
                if fill and (song.get("asked") or smartedit.none_own(mine(rel, [("serato", pads)]), song["points"],
                                                                     song.get("down"), song.get("bar"))):  # (a redo's new points)
                    now = {**pads, **{f"hot:{LETTERS[i]}": v for i, v in fix.items()}}
                    add, left = smart_fill([p for p in smartedit.ids(song) if p["id"] in fill],
                                           [(k, v) for k, v in now.items() if v],
                                           smart_clock("serato", rel, song.get("lead", 0)), int(song["bar"] * 1000),
                                           False, put, lambda p: smartedit.shown(song, p),
                                           lambda p: smartedit.color(p, song.get("look")))
                    fix.update({LETTERS.index(k[4:]): v for k, v in add.items()})
                if rel in order:
                    now = {**pads, **{f"hot:{LETTERS[i]}": v for i, v in fix.items()}}
                    fix.update({LETTERS.index(k[4:]): v for k, v in
                                smart_order(song, "serato", rel, {k: v for k, v in now.items() if v}).items()})
                try:
                    if fix:
                        if not DRY:
                            seratoswap.write(copy, lambda f: serato.add_cues(f, fix, same_size=True, replace=True),
                                             dir, folder)
                            serato_seen(seen, rel, name, have, copy)
                        WROTE.update((rel, f"hot:{LETTERS[i]}") for i in fix)
                    song.setdefault("srev", {})[name] = song.get("rev", 0)
                    if fill:
                        marks.append((rel, name, len(add), left, put))
                except serato.NoRoom:
                    problems.append(f"Serato's cues on {rel} couldn't be changed: no room in its tag")
                continue
            if not song.get("asked") and not smartedit.none_own(mine(rel, [("serato", pads)]), song["points"],
                                                                       song.get("down"), song.get("bar")):
                song["own"] = True
                continue
            put = []
            add, left = smart_fill(smartedit.ids(song), list(pads.items()),
                                   smart_clock("serato", rel, song.get("lead", 0)), int(song["bar"] * 1000), False, put,
                                   lambda p: smartedit.shown(song, p), lambda p: smartedit.color(p, song.get("look")))
            if add:
                try:
                    if not DRY:
                        seratoswap.write(copy, lambda f: serato.add_cues(
                            f, {LETTERS.index(k[4:]): v for k, v in add.items()}, same_size=True), dir, folder)
                        serato_seen(seen, rel, name, have, copy)
                    WROTE.update((rel, k) for k in add)
                except serato.NoRoom:
                    add, left, put = {}, len(song["points"]), []
            marks.append((rel, name, len(add), left, put))
        except Exception as e:
            problems.append(f"Serato's cues couldn't be put in {rel}: {e}"[:300])
            if failed is not None:
                failed.add(rel)


def serato_seen(seen, rel, name, before, copy):
    """smart_serato: one song's pads as they were (before) and as its copy holds them now, each change kept in
    seen[rel] (a song asked for) for Undo."""
    if seen is None or rel not in seen:
        return
    import serato
    after = serato.cues(copy) or {}
    seen[rel] += [{"rel": rel, "key": f"hot:{LETTERS[i]}", "place": name, "old": before.get(i), "new": after.get(i)}
                  for i in sorted(set(before) | set(after)) if i < 8 and before.get(i) != after.get(i)]


def serato_undo(dir, usb, changes, left, back=None):
    """Undo in Serato's tags on this USB (changes in places "serato@..."): each pad back as it was where it is
    still as that run left it (one changed in Serato since stays); a change for another USB, or one that can't be
    written now, goes to left. back: gets the pads put back, {rel: {str(pad): cue or None}}. Returns how many."""
    if not changes:
        return 0
    import layout, place, serato, seratoswap
    name = serato_name(usb) if usb and os.path.isfile(os.path.join(usb, "_Serato_", "database V2")) else None
    folder = place.folder(usb, dir) if name else ""
    by = {}
    for c in changes:
        (by.setdefault(c["rel"], []) if c["place"] == name else left).append(c)
    there = layout.places(folder, sorted(by)) if by else {}
    n = 0
    for rel, cs in by.items():
        copy = os.path.join(folder, there.get(rel, rel))
        try:
            have = serato.cues(copy) if os.path.isfile(copy) else None
            if have is None:
                left += cs
                continue
            fix = {i: c["old"] for c in cs for i in [LETTERS.index(c["key"][4:])] if have.get(i) == c["new"]}
            if fix:
                seratoswap.write(copy, lambda f: serato.add_cues(f, fix, same_size=True, replace=True), dir, folder)
                n += len(fix)
                if back is not None:
                    back[rel] = {str(i): v for i, v in fix.items()}
        except Exception:
            left += cs
    return n


def smart_mark(data, marks, done_places, places=(), writes=None):
    """Notes which places got each song's smart points (a place that could be written and had nothing to write for
    the song counts too), and the songs where some found no free pad."""
    import smartedit
    idle = {p.name for p in places if p.writable}
    for rel, name, n, left, *put in marks:
        if name not in done_places and not (name in idle and rel not in (writes or {}).get(name, {})):
            continue
        song = data["songs"].get(rel)
        if song is None:
            continue
        if song.get("fill"):  # (a redo's new points: this place has had them)
            song["filled"] = sorted(set(song.get("filled") or []) | {name})
        if not song.get("done") and "deck_at" not in song:  # (first on a deck now: not used yet for a day,
            song["deck_at"] = int(time.time())  # smartedit.unused)
        song["put"] = sorted(smartedit.placed(song) | set(put[0] if put else []))
        song["done"] = sorted(set(song.get("done") or []) | {name})
        song["placed"] = song.get("placed", 0) + n
        if left:
            song["noroom"] = True


def smart_held(data, places, writes, done, marks, rels, want=None, edits=()):
    """The songs whose smart cues wait for rekordbox on this Mac (it was open, or hasn't the song yet), or whose
    edits on the page do: dj.py runs again without the USB for them, until a run gets them in. want: the songs that
    get smart cues (all with points when None)."""
    mac = [p for p in places if p.kind == "mac"]
    songs = data["songs"]
    waiting = {r for r in (rels if want is None else want) if (songs.get(r) or {}).get("points")
               and not (songs.get(r) or {}).get("own")
               and not {"mac", "truth"} & set((songs.get(r) or {}).get("done") or [])} | set(edits)
    if not mac:  # rekordbox isn't here or couldn't be read: its songs wait (dj.py only tries again once its library is)
        data["held"] = sorted((set(data.get("held") or []) | waiting) & set(rels))
        return
    if not mac[0].writable or (writes.get(mac[0].name) and mac[0].name not in done):
        waiting |= set(data.get("held") or []) | {m[0] for m in marks if m[2]}
    data["held"] = sorted(waiting & set(rels))


# ---- the Cue Editor tab's edits (cueedit.py) ----------------------------------------------------------------------

def lost_merged(hist, truth_of):
    """An edit that lost to a newer one: what it lost to is the cue every place got once merged (the library's own form
    of it can lack parts: Engine's hot cues have no loop end), so Undo finds it in every place."""
    for h in hist:
        if h.get("lost"):
            h["new"] = truth_of(h["rel"]).get(h["key"], h["new"])


def pad_apply(rel, edit, places, truth, bases, writes, hist, held, t, gone=None, late=()):
    """Your edit of a song's pads on the page goes into the shared cues (truth), from where merge() takes it
    everywhere; a slot a library changed after you made the edit keeps that library's (the newest wins). A cue you
    took out is taken out of each place here (merge never takes one out). t: this song's state in cues-state.json.
    Returns True once the edit has reached every place (else it stays for the next run: a cue taken out that a
    place not here now, or not writable now, still holds). gone: {key: (when, place)}, cues you took out in a library
    since its last run (yourwork.py): one taken out after your edit of the slot stays out. late: the pads you
    set here before you changed the song in rekordbox (yourwork.older): as they are there, yours kept for Undo."""
    import cueedit
    there = [p for p in places if p.cues(rel) is not None]
    whole = True
    for key, want in sorted(cueedit.changed(edit).items()):
        now = truth.get(key)
        if key in late:
            hist.append({"rel": rel, "key": key, "place": "page", "old": want, "new": now, "lost": True})
            continue
        # (a kept stick's run only follows (FOLLOW): its libraries are never where a newer edit comes from, as in
        # merge(), so your edit is never set aside for one of its cues and then dropped as done)
        later = [p for p in there if p.cues(rel).get(key) is not None
                 and p.cues(rel).get(key) != bases.setdefault(p.name, {}).get(key)
                 and not (FOLLOW and p.kind != "mac")
                 and p.cues(rel).get(key) != (project(p.kind, key, now, rel) if now else None)
                 and not same(p.kind, key, rel, p.cues(rel).get(key), bases[p.name].get(key))
                 and not same(p.kind, key, rel, p.cues(rel).get(key), project(p.kind, key, now, rel) if now else None)
                 and p.time(rel, key) > (edit.get("times") or {}).get(key, edit.get("t", 0))]
        took = ((gone or {}).get(key) or (0,))[0]
        if took > max([(edit.get("times") or {}).get(key, edit.get("t", 0))] + [p.time(rel, key) for p in later]):
            hist.append({"rel": rel, "key": key, "place": "page", "old": want, "new": None, "lost": True})
            continue  # (taken out in a library since: out it stays, yourwork.take)
        if later:  # the newer one stays; yours is kept in this run's history, so Undo puts it back (never dropped):
            # a cue you took out too (old None: Undo takes the newer one out). The slot is settled: pad_take lets it
            # go from the edit even while the rest of it waits, so a later run never puts yours over the newer one
            kept = max(later, key=lambda p: (p.time(rel, key), RANK.get(p.kind, 0))).cues(rel).get(key)
            hist.append({"rel": rel, "key": key, "place": "page", "old": want, "new": kept, "lost": True})
            continue
        if want is None:
            truth.pop(key, None)
        else:
            truth[key] = want
        for p in there:
            v = p.cues(rel).get(key)
            if v is None:
                continue
            bases[p.name][key] = v  # (merge mustn't take what's there for an edit of the place's)
            if want is not None:
                continue
            if p.writable:
                writes.setdefault(p.name, {}).setdefault(rel, {})[key] = None
                hist.append({"rel": rel, "key": key, "place": p.name, "old": v, "new": None})
            else:
                held.add((rel, key))
                whole = False
        if want is not None and any(not p.writable and p.cues(rel).get(key) != project(p.kind, key, want, rel)
                                    for p in there):
            whole = False  # a place that can't be written now (rekordbox open) gets it next run: the edit stays
        if want is None and any(key in (t.get(name) or {}) for name in t
                                if name not in ("truth", "alone") and not name.startswith("serato@")
                                and name not in OTHER and name not in {p.name for p in there}):
            whole = False  # a place that isn't here now (the USB out) still has it
    return whole


def pad_alone(rel, edit, places, writes, t=None):
    """Cues not kept in step (the option is off): your edit goes to each place that has the song, as it is there,
    once (edit["got"]: the places that have it already). t: the song's state, whose places (a USB out now) it waits
    for. Returns (True when every place has it now, the places here that could take all of it)."""
    import cueedit
    got, ok = set(edit.get("got") or []), set()
    for p in places:
        have = p.cues(rel)
        if have is None or p.name in got:
            continue
        whole = True
        for key, want in cueedit.changed(edit).items():
            v = project(p.kind, key, want, rel) if want else None
            if v == have.get(key) or (v is None and want is not None):
                continue
            if not p.writable:
                whole = False
                continue
            writes.setdefault(p.name, {}).setdefault(rel, {})[key] = v
        if whole:
            ok.add(p.name)
    away = {n for n in t or {} if n not in ("truth", "alone") and not n.startswith("serato@")
            and n not in got and n not in ok}
    return bool(got | ok) and not away and all(p.name in got | ok for p in places if p.cues(rel) is not None), ok


def alone_seen(state, rels, places, writes, done):
    """Cues not kept in step: each song's cues as rekordbox has them (this Mac's library, else the USB's), once this
    run's writes are in, kept as "alone" in its state for the Cue Editor to show. Returns True when any changed."""
    order = {"mac": 0, "usbdb": 1, "usbanlz": 2}
    changed = False
    for rel in rels:
        for p in sorted((p for p in places if p.kind in order), key=lambda p: order[p.kind]):
            have = p.cues(rel)
            if have is None:
                continue
            cur = dict(have)
            if p.name in done:
                cur.update((writes.get(p.name) or {}).get(rel) or {})
            cur = {k: v for k, v in cur.items() if v and (k.startswith("hot:") or k.startswith("mem:"))}
            t = state["tracks"].setdefault(rel, {"truth": {}})
            if t.get("alone") != cur:
                t["alone"], changed = cur, True
            break
    return changed


SENDING = "cues-sending.json"  # (what a run is putting in the libraries, till cues-state.json says it: sending_note)


def sending(dir):
    """What sending_note() has kept: nothing when it can't be read as that (a damaged file)."""
    note = load(os.path.join(dir, SENDING), {})
    try:
        if all(vs and isinstance(vs, list) and all(v is None or isinstance(v["ms"], (int, float)) for v in vs)
               for songs in note.values() for keys in songs.values() for vs in keys.values()):
            return note
    except (AttributeError, KeyError, TypeError):
        pass
    return {}


def sending_note(dir, writes, here="", rels=(), pads=None, yours=None):
    """Notes what this run is about to put in each library, {place: {rel: {key: [cue or None]}}}, before the first is
    written: a run stopped before cues-state.json is saved (quit, a crash) leaves cues there the state knows nothing
    of, and they're no change of yours (smart_touched). What an earlier stopped run left stays in it. An MP3's cues
    in Engine are noted by its own clock (its start may be measured anew). here: a USB's "serato@<USB>", the songs
    (rels, and each one written) whose pads may move there too (smart_swapped), with what they get where it's known
    (pads: {rel: {key: cue}}, serato_left). yours: {rel: {key}}, cues this run took from an app (_set_now): never
    noted, so the next run still sees your change. Returns what was noted before."""
    note, was = sending(dir), sending(dir)
    for name, songs in [*writes.items(), *([(here, pads)] if here and pads else [])]:
        for rel, keys in songs.items():
            at, late = note.setdefault(name, {}).setdefault(rel, {}), -first(rel) if name.startswith("engine@") else 0
            for k in keys.keys() - (yours or {}).get(rel, set()):
                v = _later(keys[k], late)
                at[k] = [o for o in at.get(k, ()) if o != v] + [v]
    for rel in {*rels, *(r for songs in writes.values() for r in songs)} if here else ():
        note.setdefault(here, {}).setdefault(rel, {})
    if note:
        save(os.path.join(dir, SENDING), note)
    return was


def sending_done(dir, places, rels, writes, done, here="", failed=(), was=None):
    """cues-state.json is saved: what sending_note() kept of these songs is let go, but for a library not here, or
    one (or a song's Serato tag: failed) that couldn't be written or read. was: what it had before an Undo, which
    looks for no change of yours, so what a stopped run left before it stays noted for the next run."""
    path = os.path.join(dir, SENDING)
    if DRY or not os.path.exists(path):
        return
    note, kept, was = sending(dir), {here: set(failed)} if here else {}, was or {}
    kept.update({p.name: set(p.failed) for p in places if p.name in done or p.name not in writes})
    for name in kept.keys() & note.keys():
        old = {r: v for r, v in (was.get(name) or {}).items() if r in rels and r not in kept[name]}
        note[name] = {**{r: v for r, v in note[name].items() if r not in rels or r in kept[name]}, **old}
    note = {name: songs for name, songs in note.items() if songs}
    if note:
        save(path, note)
    else:
        os.remove(path)


def _later(v, ms):
    """A cue that many ms later."""
    return {**v, "ms": v["ms"] + ms, **({"end": v["end"] + ms} if v.get("end") else {})} if v and ms else v


def _hold(state, name, rel, cues=None):
    """Notes what a library (or a USB's Serato) holds of a song now ("held"), where that isn't what cues-state.json
    has from the last run in step. cues None: it is that again."""
    at = state.setdefault("held", {}).setdefault(name, {})
    at.pop(rel, None)
    cues = None if cues is None else {k: v for k, v in cues.items() if v}
    if cues is not None and cues != {k: v for k, v in smart_base(state, rel, name).items() if v}:
        at[rel] = cues


def held_note(state, rels, places, songs, writes, done, had=None):
    """After a run, for each song with The Crate's cues on a deck, what each library holds of it now, where the state
    doesn't say so (_hold: cues not kept in step, a library that couldn't be written; an Engine MP3's cues by the
    start in "starts"), and its row there ("rows", a song back in one has another: smart_touched): a new one only
    once its cues are in there again. had (an Undo, {place: {rel: cues}}): what the state said each held before it,
    which stands but for its own writes: it looks for no change of yours, so the next run must see one."""
    import smartcues
    for rel in rels:
        mine = smartcues.cued(songs.get(rel) or {})
        for p in places:
            cues, row = p.cues(rel), row_of(p, rel, places)
            if cues is None:
                if mine and rel not in p.failed:
                    state.setdefault("rows", {}).setdefault(rel, {})[p.name] = row
                continue
            if not mine:
                _hold(state, p.name, rel)
                continue
            if p.kind == "engine" and rel in CLOCK:
                state.setdefault("starts", {}).setdefault(p.name, {}).setdefault(rel, first(rel))
            late = -started(state, p, rel)
            put = (writes.get(p.name) or {}).get(rel) or {} if p.name in done else {}
            was = ((state.get("rows") or {}).get(rel) or {}).get(p.name)
            now, put = ({k: _later(v, late) for k, v in cs.items()} for cs in (cues, put))
            _hold(state, p.name, rel, {**(((had or {}).get(p.name) or {}).get(rel) or now), **put})
            base = {k for k, v in smart_base(state, rel, p.name).items() if v}
            filled = {k for k, v in {**now, **put}.items() if v}
            sent = {k for k, v in (((state.get("tracks") or {}).get(rel) or {}).get(p.name) or {}).items() if v}
            if not base or base & filled if not sent or was is None else \
                    row == was or sent <= filled or sent & {k for k, v in put.items() if v}:  # (still without what
                # was in step there: the next run must know it's another row, not cues you took out, yourwork.find)
                state.setdefault("rows", {}).setdefault(rel, {})[p.name] = row


def row_of(p, rel, places):
    """The number of a song's row in a library: 0 when it isn't there, "" where rows have none."""
    there = next((q for q in places if q.name == p.name.replace("usbanlz@", "usbdb@")), p)  # (the USB's analysis
    # files have the rows of its database)
    if not (p.have.get(rel) or (getattr(p, "mp3", None) or {}).get(rel)):
        return 0
    return (there.have.get(rel) or (getattr(there, "mp3", None) or {}).get(rel) or {}).get("id", "")


def started(state, p, rel):
    """How much later (ms) an MP3's cues are in Engine than the state has them, its start measured anew since: that
    moves every one of them, and none was changed."""
    if p.kind != "engine" or rel not in CLOCK:
        return 0
    return first(rel) - ((state.get("starts") or {}).get(p.name) or {}).get(rel, first(rel))


def pad_take(dir, taken, writes, done, failed=(), tried=None, hist=()):
    """The page's edits that reached every place are let go (one whose write didn't go through stays, and so does
    one Serato's copy couldn't take: failed). tried: every edit this run worked on ({rel: its "t"}). hist: this
    run's history, saved: a slot of an edit that lost to a newer deck cue (kept there for Undo) is let go from an
    edit that stays for its other slots. Returns them (a dry run: none)."""
    if DRY:
        return 0
    import cueedit
    failed = set(failed) | {rel for name, w in writes.items() if name not in done for rel in w}
    lost = {}
    for h in hist:
        if h.get("lost") and h["rel"] in (tried or {}):
            lost.setdefault(h["rel"], set()).add(h["key"])
    return cueedit.take(dir, {r: t for r, t in taken.items() if r not in failed}, tried,
                        {r: (tried[r], keys) for r, keys in lost.items()})


def lead_of(dir, rel, songs, memo={}):
    """How much later rekordbox starts an MP3/M4A than ffmpeg (beats.py): the start found behind a big cover (starts),
    else the smart cues' note, else the grid's."""
    if starts(dir).get(rel):
        return STARTS[rel]
    lead = (songs.get(rel) or {}).get("lead")
    if lead is None:
        if dir not in memo:
            memo.clear()
            memo[dir] = load(os.path.join(dir, "dj-tempo.json"), {})
        lead = ((memo[dir].get(rel) or {}).get("grid") or {}).get("lead") or 0
    return lead


def smart_pending(rel, song, truth):
    """The shared cues of a song still to be worked out again (smartedit.upgrade, or given up on: "old") that are
    The Crate's smart cues as it put them before the downbeat fix: {key: cue}. They stay where they are, but a deck
    plugged in since gets none of them (merge, pad_serato): the song's new cues follow once it's worked out."""
    import smartedit
    if not (smartedit.due(song) or song.get("old")):
        return {}
    return {k: truth[k] for k in smart_ours(song, "mac", rel, truth) if truth.get(k)}


def serato_form(dir, rel, truth, songs):
    """A song's shared hot cues ({key: cue}) as Serato's pads get them: by its clock, no loop's end."""
    to = smart_clock("serato", rel, lead_of(dir, rel, songs))
    cues = {k: clean(truth.get(k)) for k in (f"hot:{x}" for x in LETTERS)}
    return {k: {f: to(c["ms"] / 1000) if f == "ms" else v for f, v in c.items() if f != "end"}
            for k, c in cues.items() if c}


def serato_left(state, sent, here, rel, have):
    """The pads ({pad: cue}) of a USB's copy as a run that was stopped put them there (sent: sending), noted as given:
    not yours, so the shared cues go over them."""
    put = (sent.get(here) or {}).get(rel) or {}
    left = {i: v for i, v in have.items() if i < 8 and v and any(
        o and not serato_moved(v, o) for o in put.get(f"hot:{LETTERS[i]}", ()))}
    if left:
        state["tracks"].setdefault(rel, {"truth": {}}).setdefault(here, {}).update({str(i): v for i, v in left.items()})
    return left


def pad_serato(dir, usb, rels, tracks, truth_of, force, songs, problems, failed=None, later=None, hold=None,
               over=None, wait=None, noted=lambda name, rel: None):
    """Serato keeps cues in the song file itself: on a USB Serato has used, the USB's copy of each song gets your hot
    cues A-H, only in its tag's spare room, swapped in whole (its size kept, its time moved on: seratoswap.py).
    A pad set in Serato itself is left as it is, unless it's a smart cue of The Crate's or you set that pad in the
    Cue Editor (force: {rel: {key}}), or a newer edit in another app won over it (over: {rel: {key}}, serato_take);
    wait: {rel: {key}}, a pad of yours waiting for your Go, left as it is. What each copy holds is kept as
    "serato@<USB>" in the song's state (what The Crate wrote there, or last read there: a pad left as you set it
    keeps what was read, so serato_in still sees your edit), so a copy is read only when there's something new for
    it. Returns the number of copies changed. failed: gets the
    songs whose copy couldn't be changed (their Cue Editor edit stays, to be tried again). later: {"serato@<USB>":
    {rel: [keys]}}, the pads you set while a USB Serato has used was out; they go to its copies when it's back.
    hold: {rel: {key: cue}} (smart_pending): old smart cues not to be put on a copy that hasn't got them.
    noted(name, rel): told of each copy whose record is new."""
    failed = set() if failed is None else failed
    hold, over, wait = hold or {}, over or {}, wait or {}
    starts(dir)
    here = (serato_name(usb)
            if usb and os.path.isfile(os.path.join(usb, "_Serato_", "database V2")) else None)
    extra = {}
    if later is not None:
        known = set(later) | {k for t in tracks.values() for k in t if k.startswith("serato@")}
        for gone in known - {here}:
            for rel, keys in force.items():
                if keys:
                    w = later.setdefault(gone, {})
                    w[rel] = sorted(set(w.get(rel, ())) | set(keys))
        extra = later.pop(here, {}) if here else {}
        if extra:
            force = {r: set(force.get(r, ())) | set(extra.get(r, ())) for r in set(force) | set(extra)}
            rels = list(dict.fromkeys(list(rels) + list(extra)))
    if not here:
        return 0
    import layout, place, serato, seratoswap
    name = here
    folder = place.folder(usb, dir)
    there, twins_of = None, smart_copies(songs)
    n = 0
    for rel in rels:
        truth = truth_of(rel)
        t = tracks.get(rel)
        if t is None or (not truth and not t.get(name) and not force.get(rel)):  # (your last cue deleted: still)
            continue
        base = t.get(name)
        keep = {f"hot:{x}" for i, x in enumerate(LETTERS) if not (base or {}).get(str(i))
                and (hold.get(rel) or {}).get(f"hot:{x}") == truth.get(f"hot:{x}") is not None
                and f"hot:{x}" not in force.get(rel, ())}  # (a copy never given it gets none; one given it follows)
        want = {str(LETTERS.index(k[4:])): c for k, c in serato_form(dir, rel, truth, songs).items() if k not in keep}
        if base == want and not force.get(rel) and not over.get(rel):
            continue
        if there is None:
            there = layout.places(folder, rels)
        copy = os.path.join(folder, there.get(rel, rel))
        try:
            if not os.path.isfile(copy):
                continue
            have = serato.cues(copy)
            if have is None:  # a kind of file Serato's cues can't be put in
                t[name] = want
                noted(name, rel)
                continue
            pads = {f"hot:{LETTERS[i]}": v for i, v in have.items() if i < 8}
            song = songs.get(rel) or {}
            ours = set(smart_ours(song, "serato", rel, pads)) if song else set()
            theirs = smart_known(rel, song, twins_of(rel), "serato", pads, lead=lead_of(dir, rel, songs))
            fix, now = {}, dict(base or {})
            for i in range(8):
                key, cur, new = f"hot:{LETTERS[i]}", have.get(i), want.get(str(i))
                last = (base or {}).get(str(i))
                same = cur == new or (cur and new and abs(cur["ms"] - new["ms"]) <= 1
                                      and cur.get("name", "") == new.get("name", "")
                                      and cur.get("color") == new.get("color"))
                if same:
                    _pad(now, i, cur)
                    continue
                if key in keep or key in wait.get(rel, ()):
                    continue
                if (cur is None or cur == last or key in ours or key in force.get(rel, ()) or key in over.get(rel, ())
                        or new and key in theirs  # (another format's: only the shared cue goes over it)
                        or (base is not None and cur and last and abs(cur["ms"] - last["ms"]) <= 1
                            and cur.get("name", "") == last.get("name", ""))):
                    fix[i] = new
            if fix:
                try:
                    if not DRY:
                        seratoswap.write(copy, lambda f: serato.add_cues(f, fix, same_size=True, replace=True),
                                         dir, folder)
                    WROTE.update((rel, f"hot:{LETTERS[i]}") for i in fix)
                    n += 1
                except serato.NoRoom:
                    problems.append(f"Serato's cues on {rel} couldn't be changed: no room in its tag")
                    failed.add(rel)
                    continue
                for i, v in fix.items():  # (what the copy holds now: never what it was only meant to get, Codex)
                    _pad(now, i, v)
            t[name] = now
            noted(name, rel)
        except Exception as e:
            problems.append(f"Serato's cues couldn't be put in {rel}: {e}"[:300])
            failed.add(rel)
    back = {r: k for r, k in extra.items() if r in failed}
    if back:
        later[here] = back
    return n


def _pad(pads, i, v):
    """One pad of a copy's record ({str(pad): cue}): set, or gone when empty."""
    if v:
        pads[str(i)] = v
    else:
        pads.pop(str(i), None)


def serato_in(dir, usb, rels, state, songs, problems, budget=60.0, failed=None):
    """Hot cues you set in Serato itself, on a USB Serato has used: {rel: (its "serato@<USB>", {pad: cue as Serato
    holds it}, first, its file's time)} for the pads that changed since they were last read there or given (a copy
    is read only when its file changed since it was last read; the rest of a big USB is read on the next runs).
    A copy read for the first time (first: a new song there, or every one once after this update) only notes what
    Serato holds as its starting point: a pad there that differs from the shared cue is yours to review
    (serato_take), never taken in silently. serato_take puts the rest in the shared cues, so they reach rekordbox,
    Engine DJ and the USB's rekordbox like an edit made there; sync() notes a copy as read once none waits. The songs
    a stopped run gave pads come first; failed (a set) gets the ones that couldn't be read (sending_done)."""
    here = serato_name(usb) if usb and os.path.isfile(os.path.join(usb, "_Serato_", "database V2")) else None
    if not here or FOLLOW:  # (a USB you keep up to date only follows: never taken for an edit)
        return {}
    import layout, place, serato
    starts(dir)
    folder = place.folder(usb, dir)
    state.pop("seratoRead", None)  # (the old marks: each copy is read once more, for its starting point)
    read = state.setdefault("seratoAt", {}).setdefault(here, {})
    there, out, start, twins_of = layout.places(folder, rels), {}, time.time(), smart_copies(songs)
    sent = sending(dir)
    left_in = sent.get(here) or {}
    for rel in sorted(rels, key=lambda r: r not in left_in):
        copy = os.path.join(folder, there.get(rel, rel))
        try:
            at = os.stat(copy).st_mtime_ns
        except OSError:
            continue
        if read.get(rel) == at:
            continue
        if time.time() - start > budget:
            break
        try:
            have = serato.cues(copy)
        except Exception as e:
            problems.append(f"Serato's cues on {rel} couldn't be read: {e}"[:300])
            if failed is not None:
                failed.add(rel)
            continue
        if have is None:  # (a kind of file Serato's cues can't be put in)
            read[rel] = at
            continue
        song = songs.get(rel) or {}
        pads = {f"hot:{LETTERS[i]}": v for i, v in have.items() if i < 8}
        ours = smart_known(rel, song, twins_of(rel), "serato", pads, lead=lead_of(dir, rel, songs))
        first, left = rel not in read, serato_left(state, sent, here, rel, have)
        if first:  # (its starting point: the pads that hold the shared cue; the rest are Serato's own till you say)
            t = state["tracks"].setdefault(rel, {"truth": {}})
            t[here], mine = serato_first(state, here, rel, have, ours, t.get("truth") or {}, lead_of(dir, rel, songs))
            t[here].update({str(i): v for i, v in left.items()})
            mine = {i: v for i, v in mine.items() if i not in left}
        else:
            mine, last = serato_new(state, here, rel, have, ours), (state["tracks"].get(rel) or {}).get(here) or {}
            own, given = smart_ours(song, "serato", rel, pads), [v for v in last.values() if v]
            for i in [i for i in last if f"hot:{LETTERS[int(i)]}" in ours and f"hot:{LETTERS[int(i)]}" not in own
                      and all(serato_moved(have[int(i)], v) for v in given)]:
                last.pop(i)  # (a twin's cue the copy was never given, on any pad: no longer noted as given, so
                # pad_serato puts the shared cue there again; its own, or one given, on another pad is your order)
        if mine:
            out[rel] = (here, mine, first, at)
        else:
            read[rel] = at
    for rel in [r for r in read if r not in set(rels)]:  # (a song gone from the USB: no longer noted)
        read.pop(rel)
    return out


def serato_first(state, here, rel, have, ours, truth, lead):
    """The pads ({pad: cue}) of a copy read for the first time: (the ones that hold the shared cue, its starting
    point: {"pad": cue}, the ones that are Serato's own). Not The Crate's (ours: their keys), nor ones an Undo left."""
    to, base = smart_clock("serato", rel, lead), {}
    kept = ((state.get("seratoKept") or {}).get(here) or {}).get(rel) or {}
    for i, v in have.items():
        now = clean(truth.get(f"hot:{LETTERS[i]}")) if i < 8 and v else None
        if now and not now.get("end") and not serato_moved(v, dict(now, ms=to(now["ms"] / 1000))):
            base[str(i)] = v
    return base, {i: v for i, v in have.items() if i < 8 and v and f"hot:{LETTERS[i]}" not in ours
                  and str(i) not in base and (str(i) not in kept or serato_moved(v, kept[str(i)]))}


def serato_new(state, here, rel, have, ours):
    """The pads ({pad: cue}) of a copy read before (here: its "serato@<USB>") that you set or changed in Serato since:
    not The Crate's (ours: their keys), nor ones an Undo left there."""
    last = ((state["tracks"].get(rel) or {}).get(here)) or {}
    kept = ((state.get("seratoKept") or {}).get(here) or {}).get(rel) or {}
    return {i: v for i, v in have.items() if i < 8 and v and f"hot:{LETTERS[i]}" not in ours
            and serato_moved(v, last.get(str(i)))
            and (str(i) in last or str(i) not in kept or serato_moved(v, kept[str(i)]))}


def serato_moved(cur, last):
    """A pad set or moved or renamed in Serato since it was given (a colour alone: Serato's own palette, not an edit)."""
    return last is None or abs(cur["ms"] - last["ms"]) > 1 or cur.get("name", "") != last.get("name", "")


def serato_take(rel, t, truth, places, bases, got, lead):
    """A song's Serato pads you changed (serato_in) into its shared cues, through Guard like any other app's edit:
    a pad whose shared cue no other app changed since (and that isn't a loop) comes in. One changed in another app
    as well: that app's cue replaces yours in Serato only on your Go (over), else both stay as they are and it waits
    (wait). A copy read for the first time: a pad that differs from the shared cue comes in only on your Go, even
    with "Don't ask again" (it was never seen to change). Returns (how many came in, over, wait)."""
    import safesync
    name, mine, first = got[0], got[1], (got[2] if len(got) > 2 else False)
    g = GUARD if GUARD is not None else safesync.Guard(ask=False)  # (no Guard: as merge(), all but a first read go)
    back, to, n, over, wait = smart_back("serato", rel, lead), smart_clock("serato", rel, lead), 0, set(), set()
    last = t.get(name) or {}
    for i, cur in sorted(mine.items()):
        key = f"hot:{LETTERS[i]}"
        now = clean(truth.get(key))
        if now and now.get("end"):
            continue
        given = dict(now, ms=to(now["ms"] / 1000)) if now else None
        if first:
            src = next((p.name for p in places if (p.cues(rel) or {}).get(key) is not None),
                       places[0].name if places else "mac")
            if not g.check(rel, key, (name, cur), [(src, now)], must=True):
                wait.add(key)
                continue
        else:
            others = [p for p in places if p.cues(rel) is not None
                      and (p.cues(rel) or {}).get(key) != bases.get(p.name, {}).get(key)]
            if others or (given is not None and (str(i) not in last or serato_moved(given, last[str(i)]))):
                # (changed in another app as well, or since this copy got it: that one replaces yours on your Go)
                win = (others[-1].name, others[-1].cues(rel).get(key)) if others else (
                    next((p.name for p in places if (p.cues(rel) or {}).get(key) is not None), "mac"), now)
                ok = g.check(rel, key, win, [(name, cur)], by=[(name, cur), (name + ":given", last.get(str(i)))])
                (over if ok else wait).add(key)
                continue
        truth[key] = clean({"ms": int(round(back(cur["ms"]) * 1000)), "name": cur.get("name"),
                            "color": cur.get("color")})
        t.setdefault(name, {})[str(i)] = cur
        n += 1
    return n, over, wait


def other_take(rel, truth, places, bases, state):
    """Traktor's and VirtualDJ's cues of a song read for the first time (state "otherRead": none yet for that app):
    a cue that isn't the shared cue as that app keeps it comes in only on your Go (Guard, must: never seen to change,
    as serato_take's first read), so the first run after the feature is added imports nothing. One held is neither
    taken in nor written over (the place's skip) and waits; one that is the same is that app's starting point.
    Later runs: merge() reads its edits as any app's. A memory cue a hair off the shared one (the app's rounding) is
    known as it first. Returns {place name: how many came in}."""
    import safesync
    g = GUARD if GUARD is not None else safesync.Guard(ask=False)
    seen, n = state.get("otherRead") or {}, {}
    for p in places:
        if p.kind not in OTHER or p.cues(rel) is None:
            continue
        cues = p.cues(rel)
        for k in [k for k in cues if k.startswith("mem:") and k not in truth]:
            tk = next((t for t in truth if t.startswith("mem:") and t not in cues and
                       abs(int(t[4:]) - int(k[4:])) <= SAME_MS), None)
            if tk:
                cues[tk] = cues.pop(k)
        if rel in seen.get(p.name, {}):
            continue
        skip = p.skip.setdefault(rel, set())
        for key, v in sorted(cues.items()):
            if key in skip:
                continue
            src = next((q for q in places if q.kind not in OTHER and (q.cues(rel) or {}).get(key) is not None), None)
            ref = truth.get(key) or (src.cues(rel)[key] if src else None)  # (the shared cue: before it has one
            # of its own, the one the other apps hold, so the question asked is the same each run)
            want = project(p.kind, key, ref, rel) if ref else None
            bases.setdefault(p.name, {})[key] = v
            if v == want or same(p.kind, key, rel, v, want):
                continue
            if g.check(rel, key, (p.name, v), [(src.name if src else "mac", clean(ref))], must=True):
                kept = want or {}
                truth[key] = clean({**{f: x for f, x in (truth.get(key) or {}).items() if f not in kept}, **v})
                n[p.name] = n.get(p.name, 0) + 1
            else:
                skip.add(key)
                p.wait.setdefault(rel, set()).add(key)
    return n


# ---- the state, the history, and the one-line summary ------------------------------------------------------------

def load(path, empty):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def save(path, data):
    if DRY:
        KEPT[os.path.basename(path)] = data  # (dry(): what a real run would have saved)
        return
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


def running():
    from pyrekordbox.masterdb.database import get_rekordbox_pid
    return bool(get_rekordbox_pid())


def crate(src):
    """Every song in the Crate's folder, by its place inside it."""
    out = []
    for d, _, files in os.walk(src):
        out += [os.path.relpath(os.path.join(d, f), src) for f in files if not f.startswith(".")]
    return sorted(nfc(r) for r in out)


class Place:
    """One library: what it holds now, and how to write to it. failed: the songs whose cues there can't be read."""
    def __init__(self, name, kind, have, writable, why="", failed=()):
        self.name, self.kind, self.have, self.writable, self.why, self.failed = name, kind, have, writable, why, failed

    def cues(self, rel):
        return self.have[rel]["cues"] if rel in self.have else None

    def time(self, rel, key):
        h = self.have[rel]
        return h.get("times", {}).get(key) or h.get("time") or 0.0


def gather(src, usb, rels, mac_db, is_open, problems, dir=None, budget=120.0, unread=None):
    """Reads every place that's there; returns ([Place], closers, songs waiting for the Prime 4). dir: where each
    MP3's measured start is kept (CLOCK); without it every MP3 stays apart from Engine. budget: seconds for timing
    MP3s not timed yet (Undo: none, only what's kept). unread: a set that gets "mac" when rekordbox's library on
    this Mac is there but can't be read (not the same as no rekordbox: the cue redo waits), "usb" when the USB's
    Engine or rekordbox library is there but can't be read (the redo waits for it too), "other" for Traktor's or
    VirtualDJ's."""
    places, closers, waiting = [], [], []
    shut = not (yourwork.hold() or is_open())
    label = LABEL or os.path.basename((usb or "").rstrip("/"))
    try:
        db = mac_open(mac_db)
        closers.append(db.close)
        file = mac_file(db, mac_db)
        was = yourwork.stamp(file), time.time(), yourwork.changed_at(file)  # (before it's read: apply)
        places.append(Place("mac", "mac", mac_read(db, src, rels), shut))
        p = places[-1]
        (p.stamp, p.at, p.touched), p.db, p.file, p.count = was, db, file, yourwork.counter(db)
    except Exception as e:  # no rekordbox on this Mac, or a library this can't read
        if not no_rekordbox(e):
            problems.append(f"rekordbox on this Mac couldn't be read: {e} (the cue redo waits until it can "
                            "be, and so do new auto cues)")
            unread.add("mac") if unread is not None else None
    starts(dir)
    CLOCK.clear()
    WHY.clear()
    TAKEN.clear()
    if usb and os.path.isdir(usb):
        if os.path.isfile(engine_db(usb)):
            clock(dir, src, rels, next((p for p in places if p.kind == "mac"), None), problems, budget)
            try:
                mp3 = {}
                have, waiting = engine_read(usb, rels, mp3, engineseen.note(dir, usb))
                places.append(Place("engine@" + label, "engine", have, True))
                places[-1].mp3, places[-1].dir = mp3, dir  # (dir: its writes noted as The Crate's, engineseen.ours)
            except Exception as e:
                problems.append(f"Engine on the USB couldn't be read: {e}")
                unread.add("usb") if unread is not None else None  # (the cue redo waits for it too)
        if os.path.isfile(usb_db(usb)):
            try:
                import rekordbox_usb
                lib = rekordbox_usb.opened(usb_db(usb))
                closers.append(lib.close)
                was = yourwork.stamp(usb_db(usb)), time.time(), yourwork.changed_at(usb_db(usb))
                have = usbdb_read(lib, rels, layout.places(place.folder(usb), rels), place.web(usb))
                places.append(p := Place("usbdb@" + label, "usbdb", have, shut))
                p.lib, p.file, (p.stamp, p.at, p.touched) = lib, usb_db(usb), was
                bad = set()
                places.append(f := Place("usbanlz@" + label, "usbanlz", anlz_read(usb, have, bad), shut, failed=bad))
                f.at = p.at
                for rel, h in have.items():  # (a stick's cues have no time of their own: its files', else its own)
                    h["time"] = (f.have.get(rel) or {}).get("time") or p.touched
            except Exception as e:
                problems.append(f"the USB's rekordbox library couldn't be read: {e}")
                unread.add("usb") if unread is not None else None
    places += other_places(src, rels, dir, problems, unread)
    return places, closers, waiting


def other_places(src, rels, dir, problems, unread=None):
    """Traktor's and VirtualDJ's libraries on this Mac, read (OTHERS: the apps kept in step this run). unread: gets
    "other" when one is there but can't be read."""
    places, notes = [], None
    for kind in OTHERS if dir and not FOLLOW else ():  # Traktor, VirtualDJ (dj.cue_job: installed, switched on)
        try:
            lib = otherdj.library(kind)
            if not lib:
                continue
            if notes is None:  # (each MP3's lead as the smart cues note it, as Serato's cues are read)
                try:
                    import smartedit
                    notes = smartedit.load(dir).get("songs") or {}
                except Exception:
                    notes = {}
            lead = lambda r, notes=notes: lead_of(dir, r, notes)  # noqa: E731
            have = otherdj.read_cues(kind, lib, src, rels if rels is not None else [], lead)
            p = Place(kind, kind, have, not otherdj.running(kind))
            p.lib, p.lead, p.wait = lib, lead, {}  # (wait: its cues held for your Go this run)
            p.skip = {rel: set(h["reserved"]) for rel, h in have.items() if h.get("reserved")}  # (its own on a pad)
            places.append(p)
        except Exception as e:
            problems.append(f"{PLACES[kind]} couldn't be read: {e}"[:300])
            unread.add("other") if unread is not None else None
    return places


# A USB you keep up to date as well as your main one only follows (dj.cues: follow): what is on it is never taken
# for an edit, so an older stick can't bring an old cue back. Its own bases are kept under its id (LABEL), apart
# from any other stick with its name.
FOLLOW, LABEL = False, ""
GUARD = None  # (safesync.Guard: a cue of yours that a newer edit in another app would replace waits for your Go)
DRY = False  # a dry run (preview, safesync's "What will change"): the same run, every write left out
KEPT = {}  # {file name: what a dry run would have saved}
WROTE = set()  # {(rel, key)}: the cues this run changed in some place (or, dry, would change)
OTHERS = []  # the apps beside rekordbox to keep in step this run (dj.cue_job "other": Traktor, VirtualDJ)


def lost_edit(kind, key, v, ref, new, rel):
    """True when a place's edit (v, changed from ref) doesn't survive in the merged cue new."""
    want, ref = project(kind, key, new, rel) or {}, ref or {}
    for f in set(v) | set(ref):
        a, b = v.get(f), want.get(f)
        if v.get(f) == ref.get(f) or a == b:
            continue
        if not (f in ("ms", "end") and isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 2):
            return True
    return False


FAILS = ("couldn't take the cues", "couldn't be read", "couldn't be put in",  # (a write that didn't happen)
         "couldn't be changed")  # (Serato's tag with no room left: the edit stays, so the decks aren't up to date)


def serato_name(usb):
    """What a USB's Serato copies are noted under in the songs' state: a USB you keep up to date by its id (LABEL),
    never Main's mark under the same name, so neither one's cues are taken for given to the other."""
    return "serato@" + (LABEL or os.path.basename((usb or "").rstrip("/")))


REDO_WAIT = 30 * 86400  # (how long a redo waits for a USB whose Serato tags it couldn't be written to)


def serato_known(dir):
    """The USBs still known (usb-roles.json: Main and the ones kept or met): (their ids, their "serato@..." names by
    id, tag or name), or None when it can't tell (no record, or one that can't be read): then a redo waits on."""
    import usbroles
    rec = usbroles.load(dir)
    if rec.get("bad") or not rec["sticks"]:
        return None
    return set(rec["sticks"]), {"serato@" + str(n) for k, s in rec["sticks"].items() if isinstance(s, dict)
                                for n in (k, s.get("tag"), s.get("name")) if n}


def serato_still(known, name, uid):
    """A USB a redo waits on, noted as NAME (and its id when it was read): still known by its id, or by its name
    (one listed under another name than its folder's is the same stick: never taken for forgotten, reviewer)."""
    return known is None or (uid in known[0] if uid else False) or name in known[1]


def stick_id(usb):
    try:
        import usbroles
        return usbroles.info(usb, os.path.dirname(usb.rstrip("/")))["id"] or ""
    except Exception:
        return ""


def held_elsewhere(dir, rels, src=None, volumes=None, lost=None):
    """The songs of rels whose start isn't to be measured anew (dj_analyze.settled), because another app's cues or grid
    went by the start they have. By app, never pad by pad (nothing notes who set a pad): every song where The Crate
    has ever worked with Serato (serato_used); a song Traktor or VirtualDJ has, by the notes or in its library now, as
    it is or under a name it had before (dj.moves: its cue notes don't follow a rename); a song whose grid came from
    Engine DJ, or is kept there as you set it, with no measured start there. Where the notes of cues are lost, a song
    with a cue in any library that's there (cued), which is put in lost too (a set): the next run has notes again, and
    they won't say what the lost ones did, so dj_analyze keeps that hold with the song. When it can't tell (a note or
    a library can't be read), all of them; it is asked again on the next run."""
    try:
        return _held_elsewhere(dir, rels, src, volumes, set() if lost is None else lost)
    except Exception as e:
        print(f"no start measured anew: {e!r}"[:300], file=sys.stderr)
        return set(rels)


SERATO_NOTES = ("cues-state.json", "smart-cues.json", "cues-history.json", "grid-edits.json", "grid-carry.json")


def serato_used(dir, volumes=None):
    """Has The Crate ever worked with Serato here: a USB of Serato's is plugged in, Serato is your main app, or a note
    of cues or grids names one of its USBs (one that's out keeps its cues)?"""
    import dj, usbroles
    if dj._saved(dir).get("mainApp") == "serato" or any(os.path.isfile(os.path.join(usb, "_Serato_", "database V2"))
                                                        for _, usb in usbroles.plugged(volumes)):
        return True
    for name in SERATO_NOTES:
        try:
            with open(os.path.join(dir, name), errors="replace") as f:
                if '"serato@' in f.read():
                    return True
        except FileNotFoundError:
            pass
    return False


def cued(src, rels, volumes=None):
    """The songs of rels with a cue in rekordbox on this Mac, or in Engine DJ's or rekordbox's library on a USB that's
    plugged in: read as they are now, nothing written or noted. Raises when one of them can't be read."""
    import usbroles
    out, some = set(), lambda have: {r for r, h in have.items() if h["cues"]}
    try:
        db = mac_open(None)
    except Exception as e:
        if not no_rekordbox(e):
            raise
    else:
        try:
            out |= some(mac_read(db, src, rels))
        finally:
            db.close()
    for _, usb in usbroles.plugged(volumes):
        if os.path.isfile(engine_db(usb)):
            alone = {}
            out |= some(engine_read(usb, rels, alone)[0]) | some(alone)
        if os.path.isfile(usb_db(usb)):
            import rekordbox_usb
            lib, bad = rekordbox_usb.opened(usb_db(usb)), set()
            try:
                have = usbdb_read(lib, rels, layout.places(place.folder(usb), rels), place.web(usb))
            finally:
                lib.close()
            out |= some(have) | some(anlz_read(usb, have, bad)) | bad  # (bad: its files can't be read)
    return out


def _held_elsewhere(dir, rels, src, volumes, lost):
    import dj, gridedit, mp3clock, safesync
    state, asks = None, {}
    try:
        with open(os.path.join(dir, "cues-state.json")) as f:
            state = json.load(f)
    except (FileNotFoundError, ValueError):  # (half-written is as good as gone; one that can't be opened now isn't)
        pass
    for q in safesync.held(dir):  # {app: the songs whose cues there wait for your Go}
        for s in [q["win"], *q["lose"]]:
            asks.setdefault(s.get("app"), set()).add(nfc(q["rel"]))
    part = lambda d, k: d.get(k) if isinstance(d, dict) and isinstance(d.get(k), dict) else {}  # noqa: E731
    tracks, seen = part(state, "tracks"), part(state, "otherRead")
    serato, missing = "Serato" in asks or serato_used(dir, volumes), bool(src) and not tracks
    if serato and not missing:
        return set(rels)
    edits, carried, clocks = gridedit.load(dir), gridedit._read(dir, gridedit.CARRY), mp3clock.load(dir)
    was = {}
    for old, new in dj.moves(dir, src).items():
        was.setdefault(new, []).append(old)

    def names_of(rel):
        names = [nfc(rel)]
        for name in names:  # (it grows: each name it had, and the ones before)
            names += [n for n in was.get(name, ()) if n not in names]
        return names

    def held(rel):
        names = names_of(rel)
        if any(n in asks.get(a, ()) for n in names for a in ("Traktor", "VirtualDJ")) or any(
                k in part(tracks, n) for n in names for k in OTHER) or any(n in (seen[p] or ()) for n in names for p in seen):
            return True
        clock = part(clocks, rel) or part(clocks, nfc(rel))
        return ("off" not in clock or bool(clock.get("why"))) and any(
            '"engine@' in json.dumps([e.get("by"), e.get("from"), e.get("keep")])
            for n in [rel, *names] for e in (part(edits, n), part(carried, n)))
    out = {r for r in rels if held(r)}
    left = {r: names_of(r) for r in rels if missing or r not in out} if src else {}
    if left:  # (the notes don't hold these: the libraries themselves are asked, before a start is changed for good)
        every = sorted({n for names in left.values() for n in names})
        which = lambda found: {r for r, names in left.items() if found & set(names)}  # noqa: E731
        if missing:  # (first: another app's library that can't be read below takes none of these away)
            lost |= which(cued(src, every, volumes))
            out |= lost
        for kind in OTHERS or otherdj.active(dir):
            have = otherdj.read_cues(kind, otherdj.library(kind), src, every, lambda r: 0.0)
            there = which({r for r, h in have.items() if h["cues"] or h["reserved"]})
            lost |= there if missing else set()
            out |= there
    return set(rels) if serato else out


def undoable(hist):
    """What Undo takes back from this run: all of it, but from a USB you keep up to date's run only the Mac's part
    (its own places are under its id, never what Undo with Main in reads; Main's cue put back reaches it after). An
    edit of yours that lost to a newer one stays in any run: it is kept nowhere else, so Undo can still put it back."""
    return [h for h in hist if h["place"] == "mac" or h.get("lost")] if FOLLOW else hist


def merge(rel, places, truth, bases, hist, held=None, hold=None):
    """One song: works out the newest value of every cue slot and what each place must get. Returns
    ({place name: {key: cue}} to write, {place name: number of slots it brought in}). hold ({key: cue},
    smart_pending): old smart cues of a song still to be worked out again; a place without them gets none (one
    that has them still follows a change to them)."""
    hold = hold or {}
    writes, brought = {}, {}
    there = [p for p in places if p.cues(rel) is not None]
    keys = set(truth) | {k for p in there for k in p.cues(rel)}
    for key in sorted(keys):
        now = truth.get(key)
        edits = []
        for p in there:
            if key in getattr(p, "skip", {}).get(rel, ()):  # (a pad Traktor or VirtualDJ holds its own on, or a
                continue  # cue of its waiting for your Go: neither taken in nor written over)
            v, base = p.cues(rel).get(key), bases.setdefault(p.name, {}).get(key)
            should = project(p.kind, key, now, rel) if now else None
            if v is not None and v != base and v != should and not (FOLLOW and p.kind != "mac") \
                    and not same(p.kind, key, rel, v, base) and not same(p.kind, key, rel, v, should):
                edits.append((p.time(rel, key), RANK[p.kind], p, v, base if base is not None else should))
        if edits:
            new = dict(now or max(edits, key=lambda e: e[:2])[3])  # (no shared cue on the pad, as after an Undo
            # put a replaced one back: the edited cue is taken whole, not only what changed from its base, Codex)
            for _, _, p, v, ref in sorted(edits, key=lambda e: e[:2]):  # oldest first, so the newest has the last say
                ref = ref or {}
                if ref and not near(p.kind, rel, v["ms"], ref["ms"]):  # moved: a cue set again there, taken whole
                    kept = project(p.kind, key, ref, rel) or {}  # (never one place's time with another's name: You
                    new = {**{f: x for f, x in new.items() if f not in kept}, **v}  # Got Me's F, Dec 21; what the
                    continue  # place can't hold, as Engine a loop's end, stays)
                for f in set(v) | set(ref):
                    if f in ("ms", "end") and near(p.kind, rel, v.get(f), ref.get(f)):
                        continue  # (a time only as this place keeps it: the shared one stays)
                    if v.get(f) != ref.get(f):
                        new[f] = v.get(f)
            new = clean(new)
            if GUARD is not None and len(edits) > 1 and new != now:  # (two apps changed it: an edit of yours
                win = sorted(edits, key=lambda e: e[:2])[-1]  # would be replaced, so it waits for your Go)
                lost = [(e[2].name, e[3]) for e in edits if e is not win and lost_edit(e[2].kind, key, e[3], e[4],
                                                                                        new, rel)]
                if lost and not GUARD.check(rel, key, (win[2].name, win[3]), lost):
                    continue
            if new != now:
                truth[key] = now = new
                winner = sorted(edits, key=lambda e: e[:2])[-1][2]
                brought[winner.name] = brought.get(winner.name, 0) + 1
        for p in there:
            want = project(p.kind, key, now, rel) if now else None
            v = p.cues(rel).get(key)
            raw = (getattr(p, "raw", None) or {}).get(rel, {}).get(key)  # (moved by the deck's save: resaved())
            if want is None or (v is None and now is not None and hold.get(key) == now) \
                    or key in getattr(p, "skip", {}).get(rel, ()):
                continue
            if (v != want or raw is not None and raw != want) and p.writable:
                writes.setdefault(p.name, {})[key] = want
                hist.append({"rel": rel, "key": key, "place": p.name, "old": raw or v, "new": want})
            elif v != want and held is not None:  # rekordbox is open: its side gets this one next run
                held.add((rel, key))
                if v is not None:
                    bases[p.name][key] = v
            elif v is not None:
                bases[p.name][key] = v
    return writes, brought


def drift(rel, places, truth, writes=None, done=None, skip=()):
    """After a run, each place that was there should hold the shared cues (as it can hold them): returns
    [(place name, key, what it holds, what it should)] for any that don't. writes/done: this run's writes and the
    places they went through to (counted as held now); skip: keys not expected anywhere yet (held, smart ones)."""
    out = []
    for p in places:
        have = p.cues(rel)
        if have is None or not p.writable:
            continue
        have = {**have, **((writes or {}).get(p.name, {}).get(rel, {}) if done is None or p.name in done else {})}
        mine = getattr(p, "skip", {}).get(rel, ())
        for key, v in sorted(truth.items()):
            want = project(p.kind, key, v, rel) if v else None
            if want is not None and key not in skip and key not in mine and clean(have.get(key)) != clean(want):
                out.append((p.name, key, have.get(key), want))
    return out


def engine_running():
    """Engine DJ open on this Mac (it holds the USB's Engine library open: never written under it)."""
    import usbsongs
    return usbsongs.running("engine")


def apply(places, usb, writes, backups, problems, is_open, deck_open=None):
    """Writes each place's changes ({place name: {rel: {key: cue}}}); returns the names whose write went through.
    deck_open: Engine DJ open now (engine_running), asked again just before Engine's own write."""
    done = set()
    for p in places:
        w = writes.get(p.name)
        if not w:
            continue
        if p.kind in OTHER and otherdj.running(p.kind):  # (opened since the start: its library waits, said)
            problems.append(f"{PLACES[p.kind]} couldn't take the cues: {PLACES[p.kind]} is open on this Mac "
                            "(they go next run)")
            continue
        if p.kind not in ("engine",) + OTHER and (yourwork.hold() or is_open()):  # rekordbox opened since the start:
            continue  # its files wait
        if getattr(p, "stamp", None) is not None and yourwork.stamp(p.file) != p.stamp:  # (what you did since would go)
            problems.append(f"{PLACES[p.kind]} changed while this ran: read again next run")
            continue
        for rel in [r for r in w if p.kind == "usbanlz" and p.have[r].get("stamp") is not None
                    and yourwork.stamp(*p.have[r]["files"]) != p.have[r]["stamp"]]:
            w.pop(rel)
            problems.append(f"{rel}: its cues on the USB changed while this ran: read again next run")
        if p.kind == "engine" and (deck_open or engine_running)():  # (opened since the start: the same, said)
            problems.append(f"{PLACES[p.kind]} couldn't take the cues: Engine DJ is open on this Mac (they go next run)")
            continue
        if DRY:
            done.add(p.name)
            WROTE.update((rel, k) for rel, ks in w.items() for k in ks)
            continue
        try:
            if p.kind == "engine":
                both = {**p.have, **getattr(p, "mp3", {})}
                engineseen.note(getattr(p, "dir", None), usb)  # (the deck's own, up to now: then The Crate's write)
                for rel, key in engine_write(usb, both, w, backups):
                    if key is None:  # (changed on Engine's library since it was read: nothing of this run's there)
                        w.pop(rel, None)
                        problems.append(f"{rel}: its cues changed on the USB's Engine library while saving; "
                                        "read again next run")
                        continue
                    w[rel].pop(key, None)
                    problems.append(f"{rel}: no free loop on the Prime 4 for the loop at {when(int(key[4:]))}")
                engineseen.ours(getattr(p, "dir", None), usb, [both[r]["id"] for r in w if (both.get(r) or {}).get("id")])
                # (The Crate's own: never read back as a deck's edit, whatever time Engine stamps it with)
            elif p.kind == "mac":
                import rekordbox
                p.db.session.execute(__import__("sqlalchemy").text("PRAGMA wal_checkpoint(TRUNCATE)"))
                rekordbox.backup(p.file, backups)
                try:
                    mac_write(p.db, p.have, w)
                    p.db.session.commit()
                except Exception:
                    p.db.session.rollback()
                    raise
            elif p.kind == "usbdb":
                import rekordbox_usb
                from sqlalchemy import text
                saved = rekordbox_usb.backup(usb_db(usb), backups, os.path.basename(usb.rstrip("/")))
                try:
                    usbdb_write(p.lib, p.have, w)
                    p.lib.session.commit()
                    p.lib.session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                    if p.lib.session.execute(text("PRAGMA integrity_check")).scalar() != "ok":
                        raise RuntimeError("the USB's library didn't pass its check after the change")
                except Exception:
                    p.lib.session.rollback()
                    p.lib.close()
                    rekordbox_usb.restore(saved, usb_db(usb))
                    raise
            elif p.kind == "usbanlz":
                full = {rel: {k: v for k, v in {**p.have[rel]["cues"], **w[rel]}.items() if v is not None} for rel in w}
                anlz_write(usb, p.have, full, backups)
            elif p.kind in OTHER:  # (backed up, written whole and atomically: otherdj.write_cues)
                for rel in otherdj.write_cues(p.kind, p.lib, w, backups, p.lead, p.have):
                    w.pop(rel, None)
                    problems.append(f"{rel}: its cues changed in {PLACES[p.kind]} while saving; read again next run")
            done.add(p.name)
            WROTE.update((rel, k) for rel, ks in w.items() for k in ks)
        except Exception as e:  # that place keeps what it had and is tried again next run
            problems.append(f"{PLACES[p.kind]} couldn't take the cues: {e}"[:300])
    return done


def smart_base(state, rel, name):
    """What a library (or a USB's Serato) held of a song after the last run: "held" (_hold), else what it was last
    kept in step with, else (this Mac, never in step) rekordbox's as alone_seen() has them."""
    held = (((state or {}).get("held") or {}).get(name) or {}).get(rel)
    t = ((state or {}).get("tracks") or {}).get(rel) or {}
    return held if held is not None else t.get(name) or (t.get("alone") if name == "mac" else None) or {}


def smart_wiped(rels, places, state):
    """The libraries (names) that lost most songs' cues at once since the last run: a stick wiped or set up again, a
    library started over. A cue missing there says nothing of what you did."""
    out = set()
    for p in places:
        had = [r for r in rels if smart_base(state, r, p.name) and p.cues(r) is not None]
        if len([r for r in had if not any(p.cues(r).values())]) > max(4, len(had) / 2):
            out.add(p.name)
    return out


def smart_touched(rel, song, places, state, twins, wiped=(), sending=None):
    """True when you changed one of The Crate's own cues in a library since the last run, in any way: moved it,
    renamed it, took its colour or its name off, put it on another pad, took it out. Read against what that library
    held after that run (smart_base), as merge() reads an edit, so it needs no guess from the cue itself (smart_lock's:
    a cue with no colour, or on another pad, still looks like The Crate's). A cue of yours changed is not this. Nor is
    what a stopped run put there (sending: sending_note), an MP3's start measured anew (started), or a song back in
    a library, all its cues gone (row_of)."""
    state, sending = state or {}, sending or {}
    t, rows = (state.get("tracks") or {}).get(rel) or {}, (state.get("rows") or {}).get(rel)
    shared = t.get("truth") or {}
    if rows is None and t.get("mac") and t.get("alone") and t["alone"] != t["mac"] and any(
            p.kind == "mac" and t["alone"] == {k: v for k, v in (p.cues(rel) or {}).items() if v} for p in places):
        return False  # (an older version's state, cues not kept in step any more: what the others held isn't noted)
    for p in places:
        put, cues, late = (sending.get(p.name) or {}).get(rel) or {}, p.cues(rel), started(state, p, rel)
        if p.kind == "engine":  # (noted by Engine's own clock)
            put = {k: [_later(v, first(rel)) for v in vs] for k, vs in put.items()}
        base = {k: v for k, v in smart_base(state, rel, p.name).items() if v}
        was = {k: _later(v, late) for k, v in base.items()}
        if p.kind == "engine" and rel in CLOCK and was and cues and all(cues.get(k) and abs(
                cues[k]["ms"] - max(v["ms"] - first(rel), first(rel))) <= SAME_MS for k, v in was.items()):
            was = {k: dict(v, ms=cues[k]["ms"]) for k, v in was.items()}  # (a deck saved them all again, earlier:
            # resaved() has them back only when kept in step)
        if cues is None or (FOLLOW and p.kind != "mac") or (not put and all(cues.get(k) == v for k, v in was.items())):
            continue
        named = smart_named(rel, places, shared) if p.kind == "usbanlz" else None
        known = {k for cs in (base, was if late else {}, {k: v[-1] for k, v in put.items() if v[-1]}) if cs
                 for k in smart_known(rel, song, twins, p.kind, cs, named)} - set(getattr(p, "skip", {}).get(rel, ()))
        gone = False
        for k in known:
            v, ok = cues.get(k), [was.get(k), *put.get(k, ())]
            if v is None:
                gone = gone or (None not in ok and p.name not in wiped)
                continue
            if shared.get(k) and rel not in ((state.get("held") or {}).get(p.name) or {}):  # (held: just what it had)
                ok.append(project(p.kind, k, shared[k], rel))
            if v not in ok and not any(same(p.kind, k, rel, v, o) for o in ok):
                return True
        if gone and (any(cues.get(k) for k in known) or not rows or
                     rows.get(p.name) in (None, row_of(p, rel, places))):
            return True
    return False


def smart_swapped(rel, song, state, twins, more, sending, lead):
    """True when you put one of The Crate's own cues on another pad in Serato: a pad that holds the one given to
    another. It still looks like The Crate's, so serato_new() says nothing of it. more: serato_reader; the song's file
    is opened for it, so only when it's to be redone. After a stopped run (sending) its pads may be The Crate's own
    move: they're noted as they are."""
    import smartedit
    name = getattr(more, "name", "")
    stopped = rel in (sending.get(name) or {})
    if not name or FOLLOW or not (stopped or smartedit.due(song) or song.get("again") is True):
        return False
    have = {k: v for _, cues in more(rel) for k, v in cues.items() if v}
    last = {f"hot:{LETTERS[int(i)]}": v for i, v in smart_base(state, rel, name).items() if v}
    kept = ((state.get("seratoKept") or {}).get(name) or {}).get(rel) or {}
    known = smart_known(rel, song, twins, "serato", have, lead=lead)
    swapped = not stopped and any(
        serato_moved(have[k], last.get(k)) and serato_moved(have[k], kept.get(str(LETTERS.index(k[4:]))))
        and any(not serato_moved(have[k], v) for v in last.values()) for k in known)
    if have and (stopped or swapped):  # (seen once: Add auto cues makes the song The Crate's again)
        _hold(state, name, rel, {str(LETTERS.index(k[4:])): v for k, v in have.items()})
    return swapped


def smart_yours(dir, data, rels, places, state, copies, more=None):
    """Notes on each song with auto cues that you changed one of them ("touched": smart_touched, or on the Cue Editor,
    an edit still on its way): from then on no Redo auto cues takes the song (smartedit.redo_ok), the change long
    since the same everywhere too. more: Serato's cues (smart_swapped). Returns True when any was new."""
    import cueedit, smartcues
    state, sent = {} if state is None else state, sending(dir)
    edits, wiped, new = {r: e for r, e in cueedit.pending(dir).items() if isinstance(e, dict)}, None, False
    for rel in rels:
        song = data["songs"].get(rel) or {}
        if song.get("touched") or not song.get("points") or not smartcues.cued(song):
            continue
        base, keys = {k: v for k, v in ((edits.get(rel) or {}).get("base") or {}).items() if v}, set()
        if rel in edits:
            keys = set(cueedit.changed(edits[rel])) & set(smart_known(rel, song, copies(rel), "mac", base))
        if not keys:
            wiped = smart_wiped(rels, places, state) if wiped is None else wiped
        if keys or smart_touched(rel, song, places, state, copies(rel), wiped, sent) or \
                smart_swapped(rel, song, state, copies(rel), more, sent, lead_of(dir, rel, data["songs"])):
            song["touched"], new = 1, True
    return new


def smart_start(dir, src, rels, places, smart, budget, bars=True, look=None, more=lambda rel: [],
                truth=lambda rel: {}, usb=False, unread=(), vote=None, blind=lambda rel: False, state=None, claim=()):
    """The smart cues data, with your edits from the page in, and the songs that get smart cues by your choice
    (smart: True for every song, else one of smartedit.MODES) worked out. bars: "Show the bar" in their names.
    more: Serato's cues in the USB's copy of a song (serato_reader). truth: the shared cues (kept in step).
    unread: "mac" (rekordbox's library on this Mac) and "usb" (the USB's Engine or rekordbox library), the ones there
    that couldn't be read (the redo waits, as with it open; new songs wait for "mac": its phrases aren't known).
    vote(rel, song, twins, lead): your cues for bar 1 (smart_vote), with cues kept in step; else every place's count
    (state: smart_crates). blind(rel): True when cues of yours in the song may be somewhere that can't be read just
    now. A kept stick's run (FOLLOW) never does the redo: your main USB's cues can't be seen in it, so the move waits
    for it, as with the USB away."""
    import bartag, smartcues, smartedit
    how = "all" if smart is True else smartedit.mode(smart) if smart else "off"
    data = smartcues.load(dir)
    TWINS.clear()
    TWINS.update(smart_twins(data.get("songs") or {}))  # (smart_own: a twin's cues The Crate put are none of yours)
    if not data.get("settled"):  # (once: the points an earlier redo kept as yours that were The Crate's own moves)
        smartedit.settle(data, load(os.path.join(dir, "cues-history.json"), []))
    if DRY:  # (a dry run: the page's edits read, left waiting for the real run)
        smartedit.apply(data, smartedit.pending(dir))
    else:
        smartedit.take(dir, data, lambda d: smartcues.save(dir, d))
    if data.get("bars", False) != bool(bars):  # "Show the bar" switched: The Crate's smart cues are renamed everywhere
        data["bars"] = bool(bars)
        for song in data["songs"].values():
            if isinstance(song, dict):
                song["rev"] = song.get("rev", 0) + 1  # (Serato's copies on the USB are looked at again)
    look = smartedit.look(look) or {}
    if data.get("look", {}) != look:  # a phrase renamed or recoloured (Customize): the same, for every song
        # every earlier look is kept (each different one once): a library away for a while still knows its cues by
        # the names and colours they got then (they are a few words each)
        had = [lk for lk in (data.get("looks") or []) + [data.get("look", {})] if lk and lk != look]
        data["looks"] = [lk for i, lk in enumerate(had) if lk not in had[:i]]
        data["look"] = look
        for song in data["songs"].values():
            if isinstance(song, dict):
                song["rev"] = song.get("rev", 0) + 1
    barfmt = bartag.chosen(dir)

    def stamp(data):  # each song carries the options (its name and colour are worked out from them)
        for song in data["songs"].values():
            if isinstance(song, dict):
                song["bars"] = data.get("bars", False)
                song["look"], song["looks"] = data.get("look", {}), data.get("looks") or []
                if "barfmt" not in song:  # the bar's style it was first cued with stays: a new pick in Options is for
                    # songs cued from then on (one cued before the pick existed, or already on a deck without a style
                    # of its own: "(17.1)", as it was named)
                    song["barfmt"] = barfmt if data.get("barfmts") and not smartcues.cued(song) else bartag.DEFAULT
        data["barfmts"] = 1
        return data
    stamp(data)
    if "since" not in data:  # a new install: every song it brings is new; one that had smart cues: from now on
        data["since"] = time.time() if data["songs"] else 0
        smartcues.save(dir, data)
    want = [r for r in rels if smartedit.wanted(data, r, how, os.path.join(src, r))]
    wanted = set(want)
    up = [r for r in rels if smartedit.due(data["songs"].get(r) or {})]
    if unread or any(p.kind == "mac" and not p.writable for p in places):  # (worked out again once VERSION was raised: only
        # with rekordbox on this Mac closed, so every library takes the move in this run; none here: no wait)
        up = [r for r in up if smartedit.upgrade(data["songs"].get(r) or {})]
        want = [r for r in want if not smartedit.redo_due(data["songs"].get(r) or {})]
        wanted = set(want)
    if FOLLOW or not (usb or any(p.kind not in ("mac",) + OTHER for p in places)):  # (the USB away: the move waits for it, as cues of yours only
        # there can't be seen, and a USB's nameless cue is known by its time alone)
        up = []
        want = [r for r in want if not smartedit.due(data["songs"].get(r) or {})]
        wanted = set(want)
    # (songs cued before smartedit.FIX, whatever the choice now: the cues The Crate put go onto bar 1's downbeats)
    fix = [r for r in up if r not in wanted]
    own, held = {}, {}  # (yours, read just before a song's cues move: only the songs this run gets to; and the ids
    # of The Crate's points a deck shows you changed, which stay as they are)

    def ahead(rel, song):
        own[rel] = smart_own(rel, song, places, truth(rel), more(rel))
        lock = smart_lock(rel, song, places, truth(rel), more(rel))
        if lock is None:  # (on no library here: smartcues.find tries it on a later run)
            own.pop(rel, None)
            return None
        held[rel] = set(lock)
        return held[rel], smart_own(rel, song, places, truth(rel), more(rel), names=True)  # (and yours, by name:
        # smartcues.rerun puts none of The Crate's of the same part near one)
    copies = smart_copies(data["songs"])
    if smart_yours(dir, data, rels, places, state, copies, more) and not DRY:  # (before any song's cues move)
        smartcues.save(dir, data)
    for r in claim:
        data.setdefault("yours", {}).setdefault(r, time.time())
    global YOURS  # (a song you changed in a library since the last run is yours, whole: none of the steps below)
    YOURS = me = yourwork.find(dir, state or {}, places, rels, data, lambda r: (
        ((state or {}).get("tracks") or {}).get(r) or {}).get("truth"), sending(dir), copies)
    if (me.new or me.dropped or claim) and not DRY:
        smartcues.save(dir, data)
    want, fix = [r for r in want if r not in me.his], [r for r in fix if r not in me.his]
    wanted = set(want)

    def votes(rel, song, lead=None):  # (your cues, for bar 1)
        got = vote(rel, song, copies(rel), lead) if vote is not None else \
            smart_own(rel, song, places, truth(rel), more(rel), twins=copies(rel), lead=lead, state=state)
        if blind(rel):  # (not all of them: not known, so the song waits, smartcues.Once)
            raise OSError("not every library with your cues can be read just now")
        return got
    if want or fix:
        data = stamp(smart_find(dir, src, want + fix, places, budget, data,  # (a song worked out just now too)
                                before=lambda d: smart_clear(d, own, held), ahead=ahead,  # (one save with the move)
                                own=votes))
    if (usb or any(p.kind not in ("mac",) + OTHER for p in places)) and not FOLLOW and not unread:  # (every library
        # read: a song with auto cues that none of them has now isn't offered a redo till one does, smartedit.untouched)
        for rel, song in ((r, data["songs"].get(r) or {}) for r in rels if not blind(r)):
            if smartcues.cued(song) and not truth(rel) and \
                    all(rel not in getattr(p, "mp3", {}) and p.cues(rel) is None for p in places) and not more(rel):
                song["away"] = 1
            else:
                song.pop("away", None)
    if "mac" in unread:  # (worked out by ear at best: once on a deck bar 1 stays, so none goes on one till
        for song in (data["songs"].get(r) or {} for r in want):  # smartcues.find() has rekordbox's phrases again)
            if song.get("points") and not smartcues.cued(song):
                song["stale"] = True
        smartcues.save(dir, data)
    grid = smartcues.grids(dir)  # (a song not cued yet whose grid moved, not worked out again this run: it waits, so
    # points from the old grid, or from before the downbeat fix, never go in)
    wanted -= {r for r in want if smartedit.waiting(data["songs"].get(r) or {}, grid.get(r), os.path.join(src, r))
               or smartedit.due(data["songs"].get(r) or {}) or (data["songs"].get(r) or {}).get("old")}  # (a move not done this run: no deck gets the old ones)
    return data, wanted


def smart_clear(data, own, held=None):
    """After the one-time move onto the downbeats (smartedit.upgrade): a smart cue The Crate moved to within a bar of
    a cue of yours comes off instead, as a new one would never be put there (smart_fill). Only where it was is taken
    off (gone), never where it would have gone: a deck's file with no names (the USB's) knows a cue by its time
    alone, and yours is there. own: {rel: your cues' seconds, from before the move}; held: {rel: ids of points a deck
    shows you changed (smart_lock)}, never taken off, as a redo leaves them. True when something changed."""
    import smartedit
    changed = False
    for rel, mine in own.items():
        song = data["songs"].get(rel) or {}
        if not mine or smartedit.due(song) or not song.get("moved"):  # (not moved just now)
            continue
        bar = float(song.get("bar") or 0) or 2.0
        mine_too = (held or {}).get(rel) or set()
        drop = [p for p in song.get("points") or [] if p.get("was") and not p.get("you")  # (yours stay as they are)
                and p.get("id") not in mine_too
                and any(abs(p["s"] - t) < bar for t in mine)
                and all(abs(w[0] - p["s"]) > 0.0005 for w in p["was"])]  # (moved just now: only renamed stays)
        if not drop:
            continue
        song["gone"] = song.get("gone", []) + [list(w) for p in drop for w in p["was"]]
        song["points"] = [p for p in song["points"] if p not in drop]
        if "put" in song:  # (what The Crate put: not these any more)
            song["put"] = sorted(set(song["put"]) - {p["id"] for p in drop})
            if not song["put"] and song.get("placed"):  # (none of them on a deck any more)
                song["placed"] = 0
        song.pop("pst", None)  # (not what working it out gives any more: a Replace works it out afresh)
        song["rev"] = song.get("rev", 0) + 1  # (Serato's copies on the USB are looked at again)
        changed = True
    return changed


def smart_both(data, rel, song, places, truth):
    """A song that got smart cues and has cues of yours too (asked once, on the page)."""
    import smartedit
    if not song.get("points") or song.get("kept") or song.get("asked") or data.get("bothAsked"):
        return False
    cues = [("mac", truth)] + [(p.kind, p.cues(rel)) for p in places]
    if not any(c and smart_ours(song, k, rel, c) for k, c in cues):
        return False
    return not smartedit.none_own(smart_own(rel, song, places, truth), song["points"], song.get("down"),
                                 song.get("bar"))


def serato_reader(dir, usb, rels):
    """Serato's cues in the USB's copy of a song, read only when asked: rel -> [("serato", {key: cue})]. .failed: the
    songs whose file is there but couldn't be read the last time (not the same as one with none). .name: its
    "serato@<USB>"."""
    if not usb or not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        def none(rel):
            return []
        none.failed, none.name = set(), ""
        return none
    import layout, place, serato
    starts(dir)
    folder = place.folder(usb, dir)
    there = layout.places(folder, rels)

    def read(rel):
        path = os.path.join(folder, there.get(rel, rel))
        try:
            os.stat(path)  # (a song not on the USB has none there)
            have = serato.cues(path)
        except FileNotFoundError:
            return []
        except Exception:
            read.failed.add(rel)
            return []
        read.failed.discard(rel)
        return [("serato", {f"hot:{LETTERS[i]}": v for i, v in (have or {}).items() if i < 8})]
    read.failed, read.name = set(), serato_name(usb)
    return read


def sync(dir, src, usb, mac_db=None, rels=None, is_open=running, backups=None, smart=False, keep=True, budget=240.0,
         bars=True, look=None, mend=None, names=False, claim=()):
    """Brings cue points in step across Engine on the USB, rekordbox on this Mac and the USB's rekordbox library.
    names: new hot cues without a name get one (cuename.py); "all": the ones that never had one too.
    smart: smart cues go in the empty pads of the songs your choice names (True: every song; else "off", "new" or
    "all", smartedit.py), and your edits of them on the page reach every place; keep False: only those, nothing
    else is synced. Returns {"line": one short line ("" when nothing moved), "in": {place: n}, "out": {place: n},
    "unmapped": [plain words], "waiting": n songs not analysed on the Prime 4 yet, "problems": [...],
    "smart": (songs with smart cues, songs where some had no free pad)}. mend: cuemend.py's {"run", "fix": {rel:
    {key: cue or None}}, "fill": {rel: [ids]}, "order": [rel]}: those cues put back first, then synced as any edit
    (kept in step only), one run in the history whose Undo takes all of it back, the songs' smart cue notes too; "given":
    the songs whose fix is every hot cue they're to have, so none in a library wins over it. claim: songs known to
    be yours, whole (droplayout.py)."""
    import bartag, cueedit, smartcues, smartedit
    src = nfc(src).rstrip("/")
    refill = smart is True or bool(smart) and smartedit.mode(smart) != "off"  # (smart cues off: a redo's new parts
    # don't go in; the cues The Crate put still move)
    usb = (usb or "").rstrip("/")
    backups = backups or os.path.join(dir, "dj-backups")
    full = rels is None
    rels = [nfc(r) for r in (crate(src) if full else rels)]
    state = load(os.path.join(dir, "cues-state.json"), {"tracks": {}})
    problems = []
    unread = set()
    WROTE.clear()
    places, closers, waiting = gather(src, usb, rels, mac_db, is_open, problems, dir=dir, unread=unread,
                                      **({"budget": 0} if DRY else {}))  # (a dry run times no MP3)
    if keep:
        resaved(dir, places, state["tracks"], starts=state.get("starts"))
    if FOLLOW or not (bool(usb) and os.path.isdir(usb) or any(p.kind not in ("mac",) + OTHER for p in places)):
        refill = False  # (the USB away: a worked-out part waits for it, as cues of yours only there can't be seen;
        # the same wait as smart_start's)
    try:
        writes, brought, hist, unmapped, saved_bases, memory, held = {}, {}, [], [], {}, [], set()
        old_truth, marks, edits, holds = {}, [], set(), {}
        known = {n for t in state["tracks"].values() for n in t if n != "truth"} | set(state.get("read") or ())
        seen_there = read_before(state)
        labels, renamed, tinted, namer = {}, {}, {}, None
        tpl = bartag.chosen(dir)
        if names and keep and not (FOLLOW or mend):
            import cuename
            namer = cuename.Namer(dir, src, rels, look, bars, every=names == "all", dry=DRY)
        pads, taken, force = cueedit.pending(dir), {}, {}  # the Cue Editor tab's edits
        serato_of = serato_reader(dir, usb, rels)
        data, want = smart_start(dir, src, rels, places, smart, budget, bars, look, serato_of,
                                 lambda r: (state["tracks"].get(r) or {}).get("truth") or {} if keep else {},
                                 bool(usb) and os.path.isdir(usb), unread & {"mac", "usb"},  # (a Serato-only
                                 # USB is in too)
                                 (lambda rel, song, twins, lead=None: smart_vote(
                                     dir, rel, song, places, state, pads, serato_of(rel), usb, twins, lead))
                                 if keep else None, lambda rel: bool(unread) or rel in serato_of.failed or any(
                                     rel in p.failed for p in places), state, claim)
        songs = data["songs"]
        twins_of, me = smart_copies(songs), YOURS
        for r, new in ((mend or {}).get("songs") or {}).items():  # (the drop layout's auto cues, droplayout.lay: the
            if keep and r in rels and r not in pads and r not in me.his:  # song's record with them, in the same save)
                songs[r] = new
            else:  # (yours since)
                mend["fix"].pop(r, None)
        mine = set(songs) if full else set(rels)  # (a run on some songs leaves the others' redo marks as they are)
        redone = {r: songs[r].pop("redid") for r in list(songs)
                  if r in mine and isinstance(songs[r], dict) and "redid" in songs[r]}
        redkeys = {r: set(songs[r].pop("redkeys", None) or ()) for r in redone}  # (the redo's own keys, from a run
        # that couldn't write every place: they're still the redo's where they go now, for Undo)
        redtruth = {r: songs[r].pop("redtruth") for r in redone if isinstance(songs[r].get("redtruth"), dict)}
        redhist = {r: [h for h in songs[r].pop("redhist", None) or () if isinstance(h, dict)] for r in redone}
        rednames = {r: songs[r].pop("rednames", None) or {} for r in redone}  # (nameless_note's, dropped by then)
        names = {}
        mend = mend or {}
        mfix = {r: f for r, f in (mend.get("fix") or {}).items() if keep and r in rels and r not in pads}
        mnames = next((h["nameless"] for h in reversed(load(os.path.join(dir, "cues-history.json"), []) if mfix else [])
                       if h.get("time") == mend.get("run") and h.get("nameless")), {})
        mwas = {r: json.loads(json.dumps(songs[r])) for r in mfix if isinstance(songs.get(r), dict)}
        for r, fill in (mend.get("fill") or {}).items():  # (its waiting parts in empty pads: smart_refill)
            if r in mfix and r in mwas and fill:
                songs[r]["fill"] = list(fill)
                songs[r].pop("filled", None)
        morder = {r for r in set(mend.get("order") or ()) | set(mend.get("fill") or {}) if r in mfix}
        mpre, mwant, mput, mcues = {}, {}, {}, {}  # (Put them back: each song's cues before it, what each of its own
        # steps set (the shared cue per key, what it wrote per place and key), and the ones it changed: its Undo's)
        redserato = {r: set(songs[r].pop("redserato", None) or ()) for r in redone}  # (USBs whose Serato tags the
        # redo couldn't be written to yet: it waits for each, even through runs without it, Codex; since when: no
        # longer than REDO_WAIT, nor for a USB forgotten in Options)
        redsince = {r: songs[r].pop("redsince", None) for r in redone}
        redsticks = {r: dict(songs[r].pop("redsticks", None) or {}) for r in redone}  # ({name: the stick's id})
        late = {r: dict(s["redlate"]) for r, s in songs.items() if isinstance(s, dict)  # (a redo that stopped
                and isinstance(s.get("redlate"), dict)}  # waiting: a USB's late write still goes in its history)
        latewas = {r: songs[r].get("latewas") for r in late if isinstance(songs[r].get("latewas"), dict)}
        latehist = {r: [h for h in songs[r].get("latehist") or () if isinstance(h, dict)] for r in late}
        # (with the song before the redo and what the redo changed: Undo of that late write takes all of it back,
        # the Mac's too, so the stick and the Mac stay in step)
        # (and, from such a run, the shared cues before the redo and what it changed in the places it did write: the
        # run that finishes it is the one Undo takes back, so it puts back all of the redo)
        for r in list(songs):  # (a song not redone now carries none of it)
            if r in mine and isinstance(songs[r], dict) and r not in redone:
                songs[r].pop("redtruth", None), songs[r].pop("redhist", None), songs[r].pop("redserato", None)
                songs[r].pop("redsince", None), songs[r].pop("redsticks", None), songs[r].pop("rednames", None)
        redids, pre = {}, {}
        seen, both = {}, []
        if not keep:  # cues not kept in step: smart cues only, each place on its own
            reached = {}
            for rel in rels:
                song = songs.get(rel) or {}
                his = rel in me.his
                if not his or song.get("hand"):
                    smart_edit(rel, song, places, {}, {}, writes, False, edits)
                refilled = refill and song.get("fill") and rel not in pads and not his \
                    and smart_refill(rel, song, places, {}, writes, marks, False, lambda: serato_of(rel))
                if rel in pads:
                    whole, reached[rel] = pad_alone(rel, pads[rel], places, writes, state["tracks"].get(rel))
                    if whole:
                        taken[rel] = pads[rel].get("t")
                    force[rel] = set(cueedit.changed(pads[rel]))
                if rel in want and rel not in pads:  # (a song you're cueing in the Cue Editor is yours)
                    smart_place(rel, song, places, {}, writes, marks, False, lambda: serato_of(rel))
                if (rel in redone or refilled) and rel not in pads:
                    smart_reorder(rel, song, places, {}, writes, False)
                seen[rel] = smart_seen(rel, song, places, {})
                if smart_both(data, rel, song, places, {}):
                    both.append(rel)
            for rel in redone:  # (a redo here too moves and takes off cues in each place: kept for Undo, but for
                for p in places:  # the pads you set in the Cue Editor)
                    have = p.cues(rel)
                    if have is None:
                        have = (getattr(p, "mp3", {}).get(rel) or {}).get("cues")
                    for k, v in (writes.get(p.name, {}).get(rel) or {}).items():
                        if have is not None and k not in force.get(rel, ()) and have.get(k) != v:
                            hist.append({"rel": rel, "key": k, "place": p.name, "old": have.get(k), "new": v,
                                         "redo": True})
            here = serato_name(usb)
            yourwork.refuse(me, places, writes, force, (), problems)
            sent = sending_note(dir, writes, here, [*redone, *late])
            done = apply(places, usb, writes, backups, problems, is_open)
            sall, sfailed = {r: [] for r in [*rels, *redone, *late]}, set()
            smart_serato(dir, src, usb, rels, data, marks, problems,
                         lambda rel, more: smart_own(rel, songs.get(rel) or {}, places, {}, more), want - me.his, refill, sall,
                         sfailed, set(redone) - set(pads))  # (Cue Editor pads: yours, as on the decks)
            sseen = {r: sall[r] for r in list(redone) + [r for r in late if here in late[r]]}  # (a redo's
            # changes in Serato's tags too, for Undo, Codex; and a late one, made after the redo stopped waiting)
            done |= {m[1] for m in marks if m[1].startswith("serato@")}
            sfail = set()
            pad_serato(dir, usb, list(force), {r: {} for r in force},
                       lambda rel: {k: v for k, v in pads[rel]["cues"].items() if v}, force, songs, problems, sfail)
            if pads:
                pad_take(dir, taken, writes, done, sfail, {r: pads[r].get("t") for r in force})
                if not DRY:
                    cueedit.got(dir, {rel: (pads[rel].get("t"), {n for n in ok if n in done or rel not in (writes.get(n) or {})})
                                      for rel, ok in reached.items() if rel not in taken})
            smart_mark(data, marks, done, places, writes)
            smart_held(data, places, writes, done, marks, rels, want, smart_undone(edits, writes, done))
            alone_seen(state, rels, places, writes, done)  # what the Cue Editor shows while cues aren't in step
            held_note(state, rels, places, songs, writes, done)
            if not DRY:
                yourwork.note(dir, me, state, places, done)
            for r in (r for r, keys in (sent.get(here) or {}).items() if keys and r in rels):  # (pads a stopped run
                for _, have in serato_of(r):  # in step gave: known as that when cues are kept in step again)
                    serato_left(state, sent, here, r, {LETTERS.index(k[4:]): v for k, v in have.items()})
            for r, hs in sall.items():
                if hs:
                    _hold(state, here, r, {**smart_base(state, r, here), **{
                        str(LETTERS.index(h["key"][4:])): h["new"] for h in hs}})
            save(os.path.join(dir, "cues-state.json"), state)
            sending_done(dir, places, rels, writes, done, here, sfailed | sfail | serato_of.failed)
            hist = [h for h in hist if h["place"] in done and h["key"] in writes[h["place"]].get(h["rel"], {})]
            hist += [dict(h, redo=True) for r in rels if r in sseen for h in sseen[r]
                     if h["key"] not in force.get(r, ())]
            wrote = {r: latewas[r] for r in late if r in latewas and r not in redone and
                     sseen.get(r)}  # (a late write to Serato's tags this run: Undo takes the redo back with it)
            still, known, sid = set(), serato_known(dir), None
            owed = lambda song, n: (song.get("srev") or {}).get(n, 0) != song.get("rev", 0)  # noqa: E731
            for rel, ns in late.items():  # (written now, or forgotten: no longer noted)
                ns = {n: u for n, u in ns.items() if owed(songs[rel], n) and serato_still(known, n, u)}
                if ns:
                    songs[rel]["redlate"] = ns
                else:
                    songs[rel].pop("redlate", None), songs[rel].pop("latewas", None), songs[rel].pop("latehist", None)
            for rel, was in redone.items():  # (a place not written yet, or held as it can't be written now, Serato's
                # tags too: the redo stays marked till it is)
                song = songs[rel]
                since = redsince.get(rel) if isinstance(redsince.get(rel), (int, float)) else time.time()
                ids = redsticks.get(rel, {})
                if rel in sfailed:  # (the stick's id read once a run: it asks the disk)
                    sid = stick_id(usb) if sid is None else sid
                    ids[here] = sid
                owe = {n for n in redserato.get(rel, ()) if owed(song, n) and serato_still(known, n, ids.get(n))} \
                    if time.time() - since < REDO_WAIT else set()
                owe |= {here} if rel in sfailed else set()
                gone = {n: ids.get(n, "") for n in redserato.get(rel, ()) if n not in owe and owed(song, n)
                        and serato_still(known, n, ids.get(n))}  # (the wait over: what goes there later is noted)
                if gone:
                    song["redlate"] = {**(song.get("redlate") or {}), **gone}
                    song["latewas"], song["latehist"] = was, redhist.get(rel, []) + [
                        h for h in undoable(hist) if h["rel"] == rel]
                if rel in edits or owe or \
                        any(rel in (writes.get(p.name) or {}) and p.name not in done for p in places):
                    songs[rel]["redid"], songs[rel]["redhist"] = was, redhist.get(rel, []) + [
                        h for h in undoable(hist) if h["rel"] == rel]  # (a kept stick's own: never Main's Undo, Codex)
                    still.add(rel)
                    if owe:
                        songs[rel]["redserato"], songs[rel]["redsince"] = sorted(owe), since
                        songs[rel]["redsticks"] = {n: ids[n] for n in owe if ids.get(n)}
            smart_end(dir, data, seen, both)
            fresh = undoable(hist)
            hist = undoable(hist + [h for hs in redhist.values() for h in hs] +
                            [h for r in wrote for h in latehist.get(r, ())])
            if fresh or set(redone) - still:  # (Undo of the redo: each place as it was; no shared cues while they
                # aren't in step. A run that changed nothing, a redo still waiting, adds none: the last one stands)
                runs = load(os.path.join(dir, "cues-history.json"), [])
                runs.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "usb": os.path.basename(usb),
                             "changes": hist, "truth": {}, "alone": True,
                             **({"redone": {**wrote, **redone}} if redone or wrote else {})})
                save(os.path.join(dir, "cues-history.json"), runs[-50:])
            n = len({m[0] for m in marks if m[2] and m[1] in done})
            return {"line": ", ".join(([f"smart cues on {n} song{'s' * (n != 1)}"] if n else []) + problems[:1]),
                    "in": {}, "out": {}, "unmapped": [], "waiting": len(waiting), "held": 0, "problems": problems,
                    "smart": smartcues.counts(data)}
        sunread = set()
        sin = serato_in(dir, usb, rels, state, songs, problems, failed=sunread)  # (cues set in Serato: to every app)
        s_over, s_wait, yours, sent = {}, {}, {}, sending(dir)
        for rel in rels:
            t = state["tracks"].setdefault(rel, {"truth": {}})
            truth = t["truth"]
            song = songs.get(rel) or {}
            yours[rel] = _set_now(rel, places, state, truth, sent) | {
                f"hot:{LETTERS[i]}" for i in (sin[rel][1] if rel in sin else ())}
            marks0 = {k: state["nameless"][rel][k] for k in nameless_kept(state, rel, truth)}
            if rel in mfix:  # (cuemend: the cues as they were before a deck import changed them; to every place below)
                mpre[rel] = json.loads(json.dumps(truth))
                mine = _edited(rel, places, t, truth, sin.get(rel)) if (mend.get("mix") or {}).get(rel) else ()
                for k in set(mend["mix"][rel]) & mine if mine else ():  # (a mixed cue you changed since: yours, as it
                    mfix[rel].pop(k, None)  # is, goes to every app as any edit of yours does)
                for k, v in mfix[rel].items():
                    if v is None:
                        truth.pop(k, None)
                    else:
                        truth[k] = clean(v)
                mwant[rel], mput[rel] = {}, {}
                _mend_took((mpre[rel], {}), truth, {}, rel, mwant[rel], mput[rel])
            before = json.loads(json.dumps(truth))
            bare = smart_nameless(rel, song, places, before, twins_of(rel))  # (before this run's own steps fill truth:
            # what they put on other pads says nothing about whose a nameless cue is)
            bases = {p.name: dict(t.get(p.name, {})) for p in places}
            if rel in mfix and rel in (mend.get("given") or ()):  # (every hot cue it's to have was given, from what the
                for p in places:  # libraries hold now: so none of theirs is an edit that could win over it)
                    if p.cues(rel) is not None:
                        bases[p.name] = {**{k: v for k, v in bases[p.name].items() if not k.startswith("hot:")},
                                         **{k: v for k, v in p.cues(rel).items() if v and k.startswith("hot:")}}
            if rel not in pads:  # (Traktor's, VirtualDJ's cues read for the first time: each on your Go)
                for name, got in other_take(rel, truth, places, bases, state).items():
                    brought[name] = brought.get(name, 0) + got
            if rel in sin and not sin[rel][2] and smartcues.cued(song):
                ours = smart_known(rel, song, twins_of(rel), "mac", before)
                if any(f"hot:{LETTERS[int(i)]}" in ours for i in sin[rel][1]):
                    song["touched"] = 1  # (one of The Crate's cues, changed in Serato: smart_yours)
            if rel in sin and rel not in pads:
                got, s_over[rel], s_wait[rel] = serato_take(rel, t, truth, places, bases, sin[rel],
                                                            lead_of(dir, rel, songs))
                if got:
                    brought[sin[rel][0]] = brought.get(sin[rel][0], 0) + got
                if not s_wait[rel]:  # (read: a pad of yours still waiting is read again next run)
                    state.setdefault("seratoAt", {}).setdefault(sin[rel][0], {})[rel] = sin[rel][3]
            for p in places:  # (an MP3 first kept in step with Engine: rekordbox's cue wins a slot both have, the
                if p.kind == "engine" and rel in CLOCK and p.name not in t:  # old one kept for Undo; one only on
                    bases[p.name].update({k: v for k, v in (p.cues(rel) or {}).items() if k in truth})  # Engine comes in)
            his = rel in me.his and (rel not in mfix or rel in me.new) or rel in mfix and bool(mend.get("drops"))
            late = yourwork.older(me, rel, pads[rel]) if rel in pads else set()
            page = set(cueedit.changed(pads[rel])) - late if rel in pads else ()
            yourwork.take(me, rel, places, truth, bases, writes, hist, held, state, song, twins_of(rel),
                          {**{k: (pads[rel].get("times") or {}).get(k, pads[rel].get("t", 0)) for k in page},
                           **{k: float("inf") for k in mfix.get(rel) or ()}},
                          {f"hot:{LETTERS[int(i)]}" for i in (sin[rel][1] if rel in sin else ())}, late)
            sure = rel in mfix and not _set_since(rel, places, bases, truth)  # (a cue set after its plan: his,
            snap = _mend_snap(truth, writes, rel) if rel in mfix else None  # so its own fill looks again)
            if not his or song.get("hand"):  # (hand: your own edit of one of The Crate's cues on the page)
                tinted_note(state, rel, "leave", smart_edit(rel, song, places, truth, bases, writes, True, edits))
                if his and rel not in edits and all(p.writable for p in places):
                    song.pop("hand")
            refilled = refill and song.get("fill") and rel not in pads and not his \
                and smart_refill(rel, song, places, truth, writes, marks, True, lambda: serato_of(rel), sure)
            if rel in want and rel not in pads:
                smart_place(rel, song, places, truth, writes, marks, True, lambda: serato_of(rel))
            if (rel in redone or refilled or rel in morder) and rel not in pads and not his:  # (the redo's pads, a refill's, in order:
                smart_reorder(rel, song, places, truth, writes, True)  # yours keep theirs)
            if rel not in pads and rel not in mfix and not FOLLOW and not his:  # (a part's cue in the part's colour, never a
                got = tint(rel, song, truth, before, state, data.get("look"), data.get("looks"), tpl,  # deck's)
                           tint_free(rel, song, truth, rel in redone))
                if got:
                    tinted[rel] = got
            if snap:  # (what The Crate's own steps did to it after the fix, as its smart cues, its waiting parts in
                # empty pads, its own cues back in order: its own too, for Undo; not merge()'s, below: a place's)
                _mend_took(snap, truth, writes, rel, mwant[rel], mput[rel])
            redid = {k for k in set(before) | set(truth) if before.get(k) != truth.get(k)} | redkeys.get(rel, set()) \
                if rel in redone else set()
            n0 = len(hist)
            if rel in pads:
                if pad_apply(rel, pads[rel], places, truth, bases, writes, hist, held, t, me.gone.get(rel), late):
                    taken[rel] = pads[rel].get("t")
                force[rel] = set(cueedit.changed(pads[rel])) - late
            holds[rel] = {} if his else {k: v for k, v in smart_pending(rel, song, truth).items()
                                         if k not in force.get(rel, ())}
            n = len(hist)
            bare = {k for k in bare if not truth.get(k)}  # (a pad filled since isn't the analysis files' cue)
            smart_old(rel, song, twins_of(rel), places, bases, lead_of(dir, rel, songs))
            w, b = merge(rel, places, truth, bases, hist, held, holds[rel])
            nameless_note(state, rel, truth, bare, mnames.get(rel) if rel in mfix else None)
            now = (state.get("nameless") or {}).get(rel) or {}
            gone = {**{k: ms for k, ms in marks0.items() if now.get(k) != ms}, **rednames.get(rel, {})}
            if gone:  # (for Undo: they come back with their cues)
                names[rel] = gone
            redid -= force.get(rel, set())  # (the redo's own changes, for Undo: not a pad you set in the Cue Editor)
            redids[rel] = redid | (set(mwant.get(rel) or ()) if mend.get("auto") else set())
            for h in hist[n:]:
                if h["key"] in redid:
                    h["redo"] = True
            for p in places:  # (and the cues it took off, which merge() leaves out)
                for k, v in (writes.get(p.name, {}).get(rel) or {}).items():
                    if v is None and k in redid and (p.cues(rel) or {}).get(k) is not None:
                        hist.append({"rel": rel, "key": k, "place": p.name, "old": p.cues(rel)[k], "new": None,
                                     "redo": True})
            if rel in redone:  # (Undo of a redo: as before it, but for the pads you set in the Cue Editor this run,
                # which it leaves, in the shared cues and in every place; any other Undo puts back what was)
                keep_pads = force.get(rel, set())
                if keep_pads:
                    hist[n0:] = [h for h in hist[n0:] if h.get("lost") or h["key"] not in keep_pads]
                pre[rel] = redtruth.get(rel, mpre[rel] if rel in mpre and mend.get("auto") else before)
                old_truth[rel] = {k: v for k, v in {**pre[rel], **{k: truth.get(k) for k in keep_pads}}.items()
                                  if v is not None}
            elif truth != before:  # (a cue added to an empty slot stays there too: Undo leaves it on the decks, so the
                # shared cues keep it, Codex; not one that replaced another deck's cue there, which Undo puts back)
                kinds = {p.name: p.kind for p in places}  # (the same cue only put in that library's own form: added)
                swapped = {h["key"] for h in hist[n0:] if h["rel"] == rel and h["old"] is not None
                           and project(kinds.get(h["place"]), h["key"], h["old"], rel) != h["new"]}
                old_truth[rel] = {**before, **{k: v for k, v in truth.items()
                                               if before.get(k) is None and v is not None and k not in swapped}}
            if namer and not his:
                given, was = name_cues(namer, rel, [s for s in [songs.get(rel), *twins_of(rel)] if s], places, truth, before, state, seen_there, w, bases, hist, n,
                                  held, {*holds[rel], *nameless_kept(state, rel, truth)}, rel in redone,
                                  data.get("look"))
                if given:
                    labels[rel] = given
                    renamed.update({rel: was} if was else {})
                    old_truth.setdefault(rel, before)  # (Undo: the cue as it was, without its name)
            for name, n in b.items():
                brought[name] = brought.get(name, 0) + n
            for name, keys in w.items():
                writes.setdefault(name, {}).setdefault(rel, {}).update(keys)
            if rel in mfix:  # (cuemend: exactly the cues it changed, each as before and after it, the rows marked
                # "mend": its Undo takes back those alone, where still as it left them; a cue set anywhere this run
                # (a deck's move merged in) is no part of it. A cue it takes off comes off each place too, which
                # merge() leaves; a cue it put in an empty pad comes off again)
                mine = {k: [mpre[rel].get(k), v] for k, v in mwant[rel].items()
                        if truth.get(k) == v and mpre[rel].get(k) != v}
                put = dict(mput[rel])
                for p in places:
                    have = p.cues(rel)
                    if have is None or not p.writable:
                        continue
                    now = writes.get(p.name, {}).get(rel) or {}
                    off = [k for k, (_, a) in mine.items() if a is None] + \
                          [k for (name, k), v in put.items() if name == p.name and v is None and now.get(k) is None]
                    for k in sorted(set(off)):
                        put[(p.name, k)] = None
                        if have.get(k) is not None and not any(h["rel"] == rel and h["key"] == k and h["place"] == p.name
                                                               for h in hist[n0:]):
                            writes.setdefault(p.name, {}).setdefault(rel, {})[k] = None
                            hist.append({"rel": rel, "key": k, "place": p.name, "old": have[k], "new": None})
                no = object()
                for h in hist[n0:]:
                    if h["rel"] == rel and not h.get("lost") and (h["key"] in mine
                                                                  or put.get((h["place"], h["key"]), no) == h["new"]):
                        h["redo"] = h["mend"] = True
                mput[rel] = put
                if mine:
                    mcues[rel] = mine
                old_truth[rel] = {k: v for k, v in {**truth, **{k: b for k, (b, _) in mine.items()}}.items()
                                  if v is not None}
            for p in places:  # (Engine's cues kept apart, which merge() never sees: for Undo too)
                if p.cues(rel) is None and rel in getattr(p, "mp3", {}):
                    had = p.mp3[rel].get("cues") or {}
                    hist += [{"rel": rel, "key": k, "place": p.name, "old": had.get(k), "new": v,
                              **({"redo": True} if rel in redone else {}),
                              **({"redo": True, "mend": True} if (p.name, k) in mput.get(rel, {}) else {})}
                             for k, v in (writes.get(p.name, {}).get(rel) or {}).items() if had.get(k) != v]
            saved_bases[rel] = bases
            seen[rel] = smart_seen(rel, song, places, truth)
            if smart_both(data, rel, song, places, truth):
                both.append(rel)
            for p in places:
                if p.cues(rel) is None:
                    continue
                for key, v in truth.items():
                    if project(p.kind, key, v, rel) is None and why_not(p.kind, key, v, rel):
                        memory.append(why_not(p.kind, key, v, rel))
        memory = list(dict.fromkeys(memory))
        if len(memory) > 3:  # one line, not one per cue (rekordbox sets memory cues by itself on many songs)
            memory = [f"{len(memory)} memory cues stay on rekordbox's side: the Prime 4 keeps hot cues and loops"]
        unmapped += memory
        on = {r for p in places if p.kind == "engine" for r in getattr(p, "mp3", {})}  # (kept apart from Engine)
        apart_named = sorted(r for r in on if r in WHY and (state["tracks"].get(r) or {}).get("truth"))
        for r in apart_named[:5]:
            unmapped.append(f"{os.path.splitext(os.path.basename(r))[0]}: its cues stay off Engine DJ ({WHY[r]})")
        if len(apart_named) > 5:
            unmapped.append(f"and {len(apart_named) - 5} more songs whose cues stay off Engine DJ")
        later = [r for r in on if r not in WHY and (state["tracks"].get(r) or {}).get("truth")]
        if later:
            unmapped.append(f"{len(later)} MP3 song{'s' * (len(later) != 1)}: still timing where Engine DJ starts "
                            "them; their cues reach it on a later run")
        here, due = serato_name(usb), {}
        for rel in rels if usb and os.path.isfile(os.path.join(usb, "_Serato_", "database V2")) else ():
            t = state["tracks"].get(rel) or {}
            form = serato_form(dir, rel, t.get("truth") or {}, songs)
            if form != {f"hot:{LETTERS[int(i)]}": v for i, v in (t.get(here) or {}).items() if v}:
                due[rel] = form  # (pad_serato's)
        yourwork.refuse(me, places, writes, force, mfix, problems)
        sending_note(dir, writes, here, [*redone, *late], due, yours)
        done = apply(places, usb, writes, backups, problems, is_open)
        smart_serato(dir, src, usb, rels, data, marks, problems,
                     lambda rel, more: smart_own(rel, songs.get(rel) or {}, places,
                                                 state["tracks"].get(rel, {}).get("truth", {}), more), want - me.his, refill,
                     order=set(redone) - set(pads))
        done |= {m[1] for m in marks if m[1].startswith("serato@")}
        if not DRY:  # (Traktor's, VirtualDJ's cues of a song read: their edits come in as any app's from now on;
            # one held for your Go keeps the song unread, so it's asked again)
            for p in places:
                if p.kind in OTHER:
                    marked = state.setdefault("otherRead", {}).setdefault(p.name, {})
                    for rel in rels:
                        if rel in p.have and rel not in pads and not p.wait.get(rel) and \
                                not any(h[0] == rel for h in (GUARD.held if GUARD is not None else ())):
                            marked[rel] = 1
        try:  # every place here now holds the same cues: any that doesn't is said (and put right next run)
            waits = {}
            for h in held:
                if isinstance(h, tuple):
                    waits.setdefault(h[0], set()).add(h[1])
            for h in (GUARD.held if GUARD is not None else ()):  # (cues of yours waiting for your Go)
                waits.setdefault(h[0], set()).add(h[1])
            off = {rel: drift(rel, [p for p in places if p.name in done or p.name not in writes],
                              state["tracks"].get(rel, {}).get("truth") or {}, writes, done,
                              waits.get(rel, set()) | set(holds.get(rel) or {}))
                   for rel in rels if rel not in me.unsure}
            off = {rel: d for rel, d in off.items() if d}
            if off:
                problems.append(f"cues differ between places on {len(off)} song{'s' * (len(off) != 1)}: "
                                "put right on the next run")
                if not DRY:
                    _drift_log(dir, off)
        except Exception as e:  # (the check never stops a run)
            problems.append(f"the cue check couldn't run ({e!r})")
        sfail = set()
        pad_serato(dir, usb, rels, state["tracks"], lambda rel: state["tracks"].get(rel, {}).get("truth") or {},
                   force, songs, problems, sfail, state.setdefault("seratoLater", {}), holds, s_over, s_wait,
                   lambda name, rel: _hold(state, name, rel))
        if not state["seratoLater"]:
            state.pop("seratoLater")
        smart_mark(data, marks, done | {"truth"}, places, writes)
        smart_held(data, places, writes, done, marks, rels, want, smart_undone(edits, writes, done))
        for rel, was in redone.items():  # (a place not written yet, rekordbox opened meanwhile: the redo stays
            # marked till it is, so what goes there later is the redo's too)
            if any(rel in (writes.get(p.name) or {}) and p.name not in done for p in places) or \
                    any(isinstance(h, tuple) and h[0] == rel for h in held):
                songs[rel]["redid"], songs[rel]["redkeys"] = was, sorted(redids.get(rel, ()))
                songs[rel]["redtruth"] = pre.get(rel, redtruth.get(rel, {}))
                if names.get(rel):
                    songs[rel]["rednames"] = names[rel]
                songs[rel]["redhist"] = redhist.get(rel, []) + [  # (a kept stick's own: never Main's Undo, Codex)
                    h for h in undoable(hist) if h["rel"] == rel and h.get("redo") and not h.get("lost") and h["place"] in done
                    and h["key"] in (writes.get(h["place"]) or {}).get(rel, {})]
        smart_end(dir, data, seen, both)
        mnotes = {r: _mend_notes(was, songs.get(r)) for r, was in mwas.items()}  # (its Undo: these parts alone)
        mnotes = {r: d for r, d in mnotes.items() if d}
        # what each place holds now becomes its starting point for next time
        for rel in rels:
            t = state["tracks"][rel]
            for p in places:
                if p.cues(rel) is None:
                    continue
                base = saved_bases[rel][p.name]
                if p.name in done:
                    for k, v in writes.get(p.name, {}).get(rel, {}).items():
                        if v is None:
                            base.pop(k, None)
                        else:
                            base[k] = v
                if base:
                    t[p.name] = base
                else:
                    t.pop(p.name, None)
            if not t["truth"] and len(t) == 1:
                state["tracks"].pop(rel)
        lost_merged(hist, lambda rel: (state["tracks"].get(rel) or {}).get("truth") or {})
        hist = [h for h in hist if h.get("lost") or h["place"] in done and h["key"] in writes[h["place"]].get(h["rel"], {})]
        sent = {}
        for h in hist:
            if not h.get("lost"):
                sent[h["place"]] = sent.get(h["place"], 0) + 1
        hist = undoable(hist + [h for r, hs in redhist.items() for h in hs])  # (a redo finished in this run: what
        # the earlier runs of it did too, so its Undo takes back all of it)
        if hist or old_truth or redone or mfix:
            runs = load(os.path.join(dir, "cues-history.json"), [])
            runs.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "usb": os.path.basename(usb), "changes": hist,
                         "truth": old_truth, **({"redone": redone} if redone else {}),
                         **({"labels": labels} if labels else {}), **({"renamed": renamed} if renamed else {}),
                         **({"nameless": names} if names else {}), **({"tinted": tinted} if tinted else {}),
                         **({"mend": {"run": mend.get("run"), "cues": mcues, "notes": mnotes,
                                      **({"drops": True} if mend.get("drops") else {})}}
                            if mfix and not mend.get("auto") else {})})
            save(os.path.join(dir, "cues-history.json"), runs[-50:])
        if namer:  # (a library with no cues yet is known from now on too: the next ones there are new)
            state["read"] = sorted(known | {p.name for p in places})
        read_now(state, places, rels, full)
        held_note(state, rels, places, songs, writes, done)
        if not DRY:
            yourwork.note(dir, me, state, places, done)
        save(os.path.join(dir, "cues-state.json"), state)
        sending_done(dir, places, rels, writes, done, here, sfail | sunread)
        if pads:
            KEPT.update({"taken": set(taken)} if DRY else {})
            pad_take(dir, taken, writes, done, sfail, {r: pads[r].get("t") for r in force}, hist)
        for rel, why, last in namer.failed if namer else ():
            print(f"cue names: {rel}: {why}", file=sys.stderr)
            if last:
                unmapped.append(f"{os.path.splitext(os.path.basename(rel))[0]}: its new cues have no names (its sound "
                                "couldn't be read)")
        unmapped = list(dict.fromkeys(unmapped))
        noted = ""
        if not DRY and not FOLLOW:
            try:
                import cuecheck
                bad, noted = cuecheck.run(dir, state, data, tpl, set(rels) - set(pads) - set(mfix) - me.his)
                problems += [bad] if bad else []
            except Exception as e:  # (the check never stops a run)
                problems.append(f"the cue check couldn't run ({e!r})")
        if not DRY:
            with open(os.path.join(dir, "cues-unmapped.txt"), "w") as f:  # for the page: what couldn't be carried
                f.write("".join(u + "\n" for u in unmapped))
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = len({m[0] for m in marks if m[2] and m[1] in done | {"truth"}})
    said = line(brought, sent, len(waiting), problems, len(held))
    if n:
        said = ", ".join([f"smart cues on {n} song{'s' * (n != 1)}"] + ([said] if said else []))
    if namer and namer.count:
        said = ", ".join([f"{namer.count} cue{'s' * (namer.count != 1)} named"] + ([said] if said else []))
    return {"line": said, "in": brought, "out": sent, "unmapped": unmapped, "waiting": len(waiting),
            "held": len(held), "heldSongs": len({h[0] if isinstance(h, tuple) else h for h in held}),
            "problems": problems, "smart": smartcues.counts(data), "note": noted, "yours": yourwork.said(me)}


def _drift_log(dir, off):
    if not dir:
        return
    with open(os.path.join(dir, "cues-drift.log"), "a") as f:
        for rel, d in off.items():
            for name, key, have, want in d:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {rel} {key} {name}: {have!r} not {want!r}\n")


def smart_undone(edits, writes, done):
    """The songs whose edits still wait: a place that couldn't be written (held), or whose write didn't go through."""
    return set(edits) | {rel for name, w in writes.items() if name not in done for rel in w}


def _set_since(rel, places, bases, truth):
    """A cue set in a library since its last run: Put them back's plan judged the song before it, so its fill is no
    longer sure."""
    return any(_changed(p, rel, bases.get(p.name) or {}, truth) for p in places)


def _changed(p, rel, base, truth):
    """The cues set in a place since its last run (base: what it left there), as merge reads an edit: neither that nor
    the shared cue."""
    out = set()
    for key, v in (p.cues(rel) or {}).items():
        should = project(p.kind, key, truth[key], rel) if truth.get(key) else None
        if v is not None and v != base.get(key) and v != should and not same(p.kind, key, rel, v, base.get(key)) \
                and not same(p.kind, key, rel, v, should):
            out.add(key)
    return out


def _edited(rel, places, t, truth, sin):
    """The song's cues you set or took off in any app since its last run, that no run has seen yet (t: what each place
    had then; sin: serato_in's pads of it): Put them back leaves a mixed cue of these alone."""
    out = {f"hot:{LETTERS[i]}" for i in sin[1]} if sin and not sin[2] else set()
    for p in places:
        had, has = t.get(p.name), p.cues(rel)
        if had is None and p.kind == "engine" and rel in CLOCK:  # (an MP3 first kept in step: as it is there)
            continue
        out |= _changed(p, rel, had or {}, truth)
        if has is not None:
            out |= {k for k, v in (had or {}).items() if v and truth.get(k) and not has.get(k)}
    return out


def _set_now(rel, places, state, truth, sent):
    """The song's cues you set in a library since its last run, read as smart_touched() does: against what it held then,
    and neither what a stopped run put there (sent: sending) nor an MP3's start measured anew (started)."""
    out = set()
    for p in places:
        base = {k: _later(v, started(state, p, rel)) for k, v in smart_base(state, rel, p.name).items() if v}
        put = (sent.get(p.name) or {}).get(rel) or {}
        if base and not (FOLLOW and p.kind != "mac"):
            late = first(rel) if p.kind == "engine" else 0  # (noted by Engine's own clock)
            out |= {k for k in _changed(p, rel, base, truth) if not any(
                o and same(p.kind, k, rel, p.cues(rel)[k], _later(o, late)) for o in put.get(k, ()))}
    return out


def _mend_snap(truth, writes, rel):
    """Before a step of Put them back's own (cuemend.py): the shared cues and what each place gets."""
    return json.loads(json.dumps(truth)), {name: dict(w.get(rel) or {}) for name, w in writes.items()}


def _mend_took(snap, truth, writes, rel, want, put):
    """What that step changed, into want ({key: the shared cue it set, None: took off}) and put ({(place, key): what
    it wrote there})."""
    t0, w0 = snap
    for k in set(t0) | set(truth):
        if t0.get(k) != truth.get(k):
            want[k] = json.loads(json.dumps(truth.get(k)))
    for name, w in writes.items():
        for k, v in (w.get(rel) or {}).items():
            if k not in w0.get(name, {}) or w0[name][k] != v:
                put[(name, k)] = v


def _mend_notes(was, now):
    """The parts of a song's smart cue notes Put them back changed: {part: {"was"?, "now"?}} (left out: it had none)."""
    now = now if isinstance(now, dict) else {}
    no = object()
    return {f: {**({"was": was[f]} if f in was else {}), **({"now": json.loads(json.dumps(now[f]))} if f in now else {})}
            for f in sorted(set(was) | set(now)) if was.get(f, no) != now.get(f, no)}


def smart_end(dir, data, seen, both):
    """Saves the smart cues data; the songs' own cues for the page (cues-seen.json); the songs that got smart cues
    and have yours too (asked once on the page)."""
    import smartcues
    if not data.get("bothAsked"):
        data["both"] = sorted(both)
    smartcues.save(dir, data)
    if seen:
        old = load(os.path.join(dir, "cues-seen.json"), {})
        old.update(seen)
        save(os.path.join(dir, "cues-seen.json"), {k: v for k, v in old.items() if v})


def line(brought, sent, waiting, problems, held=0):
    """'12 cues brought in from the Prime 4, 3 sent to rekordbox' ("" when nothing moved)."""
    def by(counts):
        out = {}
        for name, n in counts.items():  # the USB's cue table and its analysis files are one place to you
            label = PLACES.get(name.split("@")[0], "Serato")
            out[label] = max(out.get(label, 0), n) if label == "the USB" else out.get(label, 0) + n
        return out
    parts = [f"{n} cue{'s' * (n != 1)} brought in from {k}" for k, n in by(brought).items() if n]
    parts += [f"{n} sent to {k}" for k, n in by(sent).items() if n]
    if waiting and parts:
        parts.append(f"{waiting} waiting for the Prime 4 to analyse them")
    if held and parts:
        parts.append(f"{held} waiting until rekordbox is closed")
    return ", ".join(parts + problems[:1])


def apart_form(dir, rel, key, v, songs):
    """A cue on rekordbox's clock as Engine holds it on an MP3 kept apart: on Engine's own clock, the way The Crate
    puts cues there (smart_clock), in Engine's form; None when Engine can't hold it."""
    v = clean(v)
    if v is None:
        return None
    # (the very lead The Crate placed it by, smart_place: the smart cues' note, never the grid's, or Undo misses it)
    to = smart_clock("engine", rel, (songs.get(rel) or {}).get("lead", 0))
    ms = to(v["ms"] / 1000)
    if ms < 0:  # (before Engine's start: The Crate never puts one there (smart_fill), and project() would make it 0,
        return None  # where it could pass for a cue of yours at 0 of that name and colour)
    v = dict(v, ms=ms, **({"end": to(v["end"] / 1000)} if "end" in v else {}))
    return project("engine", key, v, "")


def undo(dir, src, usb, mac_db=None, is_open=running, backups=None, only=None, since=None, at=None):
    """Puts back what the last run replaced, in each place (where nothing newer was set there since). Cues that
    were only added stay, but for a song that run worked out again (a redo, "redone"): the cues the redo added come
    off and the ones it took off come back (not a pad you set in the Cue Editor), and once every place is put back
    the song is as before the redo and not redone again for this VERSION (yours now). only: Undo of Redo auto cues,
    these songs alone, every run since that redid them taken back as one (chain(): each pad as before the first,
    wherever it still holds a cue any of them wrote; the rest of those runs stays, each undone once nothing of it is
    left); since: only runs from then on (the Redo's time: an older redo of the same song, a new VERSION's or an
    earlier Redo's, is not this one's to undo); at: that run (its time) instead of the last, as the page's Undo of
    Put them back (cuemend.py) after runs since. Returns one line."""
    path = os.path.join(dir, "cues-history.json")
    runs = load(path, [])
    if only is None:
        last = next((r for r in reversed(runs) if not r.get("undone")
                     and (at is None or r.get("time") == at and r.get("mend"))), None)  # (another run that second: not it)
        if not last:
            return "nothing to undo"
        out, ok = undo_run(dir, src, usb, last, mac_db, is_open, backups)
        if ok:
            last["undone"] = time.strftime("%Y-%m-%d %H:%M:%S")
            first = ((last.get("mend") or {}).get("was") or {}).get("first") or ()  # (its first half went back with it)
            i = next(i for i, r in enumerate(runs) if r is last)
            for r in runs[max(0, i - len(first)):i]:
                if r.get("time") in first and not r.get("mend"):
                    r.setdefault("undone", last["undone"])
            save(path, runs)
            if at is not None and last.get("mend") and not last["mend"].get("drops"):  # (the page's alert says it: what went back, what stays)
                import cuemend
                cuemend.note(dir, undone={"at": at, "line": out[:1].upper() + out[1:]})
        return out
    # (Dec 20: every run since the Redo that redid these songs, as one: each pad goes back to what it was before the
    # first of them wherever it still holds a value any of them wrote. Was: each song from its newest run alone, so a
    # pad a later run wrote again, or a run that couldn't write every place, kept the redo's cue and hid the older
    # runs: thousands of his cues stayed replaced, and Undo again said "nothing was replaced")
    mine = [r for r in runs if not r.get("undone") and run_since(r, since)]
    part = chain(mine, set(only))
    if not part["changes"] and not part["redone"]:
        return "nothing to undo"
    out, ok = undo_run(dir, src, usb, part, mac_db, is_open, backups)
    if ok:  # (these songs are out of those runs; what's left of each can still be undone on its own)
        gone = set(part["redone"]) | {c["rel"] for c in part["changes"]}
        for run in mine:
            run["changes"] = [c for c in run["changes"] if c["rel"] not in gone]
            run["truth"] = {r: t for r, t in (run.get("truth") or {}).items() if r not in gone}
            run["redone"] = {r: w for r, w in (run.get("redone") or {}).items() if r not in gone}
            if run.get("nameless"):
                run["nameless"] = {r: k for r, k in run["nameless"].items() if r not in gone}
            if not run["changes"] and not run["truth"] and not run["redone"]:
                run["undone"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save(path, runs)
    return out


def chain(runs, songs, every=False):
    """The redo of these songs in these runs (oldest first) as one run for undo_run: per place and pad, the value
    before the first ("old"), every value any of them wrote ("news": the place goes back wherever it still holds one),
    and each song's shared cues and smart cues from before the first ("truth", "redone"). A run's change counts when
    that run redid the song, or the change is marked as a redo's (every: any change of these songs, as
    tools/restore_cues.py may); a lost edit stays as it was."""
    out, seen = {"changes": [], "truth": {}, "redone": {}, "chain": True}, {}
    for run in runs:
        redid = songs & set(run.get("redone") or {})
        if run.get("alone") and (redid or any(c.get("rel") in songs for c in run.get("changes") or [])):
            out["alone"] = True
        took = set(redid) | {c["rel"] for c in run.get("changes") or [] if c.get("rel") in songs and
                             (every or c["rel"] in redid or c.get("redo"))}
        for rel in sorted(redid):
            out["redone"].setdefault(rel, run["redone"][rel])
        for rel in sorted(took):  # (the shared cues from before the first run that changed the song, the same run
            # its pads go back to: a later redo's copy held the earlier runs' values, so the next sync put them back)
            if rel in (run.get("truth") or {}):
                out["truth"].setdefault(rel, run["truth"][rel])
            for k, ms in ((run.get("nameless") or {}).get(rel) or {}).items():
                out.setdefault("nameless", {}).setdefault(rel, {}).setdefault(k, ms)
        for c in run.get("changes") or []:
            if c.get("rel") not in songs or not (every or c["rel"] in redid or c.get("redo")):
                continue
            if c.get("lost"):
                out["changes"].append(c)
                continue
            k = (c["rel"], c["place"], c["key"])
            if k not in seen:
                seen[k] = dict(c, news=[c["new"]])
                out["changes"].append(seen[k])
            else:
                seen[k]["news"].append(c["new"])
                seen[k]["new"] = c["new"]
                seen[k]["redo"] = bool(seen[k].get("redo") or c.get("redo"))
    return out


def chain_stay(last, places):
    """The pads a chain's Undo (chain()) leaves as they are in every library: one a library holds a cue on that no run
    wrote there and that isn't the one from before (yours, set since: never written over, nor the other libraries
    put out of step with it), or one a library no run wrote holds another cue on than the one that would go back (it
    was out of step before the runs: going back would only bring an older cue back over the one every deck holds)."""
    def holds(p, rel):
        have = p.cues(rel)
        if have is None:  # (Engine's cues kept apart)
            have = (getattr(p, "mp3", {}).get(rel) or {}).get("cues")
        return have
    core = lambda v: None if not v else (int(v["ms"]), v.get("name") or "")  # noqa: E731 (colours differ by library)
    rec, stay = {}, set()
    for c in last["changes"]:
        if not c["place"].startswith("serato@") and not c.get("lost"):
            rec.setdefault((c["rel"], c["key"]), {})[c["place"]] = c
    for (rel, key), by in rec.items():
        ref = by[sorted(by, key=lambda n: (not n.startswith("mac"), n.startswith("engine"), n))[0]]["old"]
        for p in places:
            want = project(p.kind, key, ref, rel) if ref else None
            c = by.get(p.name)
            if c is not None:
                have = holds(p, rel)
                if have is not None and have.get(key) != c["old"] and have.get(key) not in c.get("news", [c["new"]]):
                    stay.add((rel, key))
                if core(c["old"]) != core(want) and not (ref and want is None):  # (the libraries didn't hold the same cue
                    stay.add((rel, key))  # before: one's "before" was an older run's, and would only go back to that)
                continue
            have = p.cues(rel)
            if have is not None and want is not None and core(have.get(key)) != core(want):
                stay.add((rel, key))
    return stay


def chain_truth(state, last, writes, done, apart=()):
    """The shared cues of a chain's songs (chain()) after its Undo: each pad put back in a library takes its value
    from before the redo (the run's "truth", else the Mac's old one, else any place's); every other pad stays."""
    olds = {}
    for c in last["changes"]:
        if not c["place"].startswith("serato@") and not c.get("lost"):
            k = (c["rel"], c["key"])
            if k not in olds or c["place"] == "mac":
                olds[k] = c["old"]
    for name in done:
        for rel, keys in writes[name].items():
            if (name, rel) in apart:
                continue
            truth = state["tracks"].setdefault(rel, {"truth": {}}).setdefault("truth", {})
            snap = (last.get("truth") or {}).get(rel)
            for key in keys:
                v = snap.get(key) if isinstance(snap, dict) else olds.get((rel, key))
                if v is None:
                    truth.pop(key, None)
                else:
                    truth[key] = v


def run_since(run, since):
    """A cues-history.json run written at or after since (seconds; None: any)."""
    if since is None:
        return True
    try:
        return time.mktime(time.strptime(run.get("time") or "", "%Y-%m-%d %H:%M:%S")) >= int(since)
    except (ValueError, OverflowError, TypeError):
        return False


def mend_notes_back(dir, mend, kept):
    """An Undo of asked-for changes: the parts of the songs' smart cue notes they changed, where still as they left them
    (a redo, a rename or a mark since stays: its song goes to kept)."""
    if not mend.get("notes"):
        return
    import smartedit
    data, no = smartedit.load(dir), object()
    for rel, parts in mend["notes"].items():
        song = data["songs"].get(rel)
        if not isinstance(song, dict):
            kept.add(rel)
            continue
        for f, d in parts.items():
            if song.get(f, no) != d.get("now", no):
                kept |= {rel} if song.get(f, no) != d.get("was", no) else set()
            elif "was" in d:
                song[f] = d["was"]
            else:
                song.pop(f, None)
    save(os.path.join(dir, "smart-cues.json"), data)


def put_back_line(n, left, kept):
    """What an Undo says: how many cues went back (None: said already), how many wait, and the songs where something was
    set since."""
    out = "" if n is None else f"{n} cue{'s' * (n != 1)} put back as they were"
    if left:
        out += f"; {left} wait until their library can be written (rekordbox closed, the USB in)"
    if kept:
        names = [os.path.splitext(os.path.basename(r))[0] for r in sorted(kept)]
        out += "; what you set since stays on " + (names[0] if len(names) == 1 else
                                                    f"{len(names)} songs ({', '.join(names[:3])}{', …' if len(names) > 3 else ''})")
    return out


def undo_run(dir, src, usb, last, mac_db=None, is_open=running, backups=None):
    """undo() of one run (last: its record in cues-history.json). Returns (one line, True once all of it went back:
    every place written)."""
    ok = False
    src, usb = nfc(src).rstrip("/"), (usb or "").rstrip("/")
    backups = backups or os.path.join(dir, "dj-backups")
    mend = last.get("mend") if isinstance(last.get("mend"), dict) else None  # (Put them back's: its own cues alone;
    redone = {} if mend is not None else last.get("redone") or {}  # a redo that ended that run is no part of it)
    if mend is not None and mend.get("was"):  # (Fill in from my drops: each library as it was before)
        import droplayout
        return droplayout.put_back(sys.modules[__name__], dir, src, usb, last, mac_db, is_open, backups)
    kept = set()  # (its songs where something was set since: as they are, named in the line)
    rels = sorted({c["rel"] for c in last["changes"]} | set(last.get("truth", {})) | set(redone))
    problems = []
    places, closers, _ = gather(src, usb, rels, mac_db, is_open, problems, dir=dir, budget=0)
    try:
        writes, left = {}, []
        lost = {}  # an edit that lost to a newer one in a library: Undo puts it in wherever the newer one still is
        known = []  # (the smart cues' notes, read once: each MP3's lead, for Engine's cues kept apart)
        for c in last["changes"]:
            if mend is not None:  # (an edit that lost that run is no part of Put them back)
                break
            if c.get("lost") and c["new"] is not None:  # (old None: a cue you took out, the newer one comes out)
                lost[(c["rel"], c["key"])] = c["old"]
                for p in places:
                    if p.kind == "engine" and p.cues(c["rel"]) is None and c["rel"] in getattr(p, "mp3", {}):
                        if not known:  # (Engine's cues kept apart, on its own clock: there too)
                            import smartedit
                            known.append(smartedit.load(dir)["songs"])
                        new, old = (apart_form(dir, c["rel"], c["key"], c[k], known[0]) for k in ("new", "old"))
                        # (a memory cue there is known by its time on Engine's clock, the way smart_fill put it)
                        key = f"mem:{new['ms']}" if c["key"].startswith("mem:") and new is not None else c["key"]
                        have = p.mp3[c["rel"]].get("cues") or {}
                        # (a loop is found there by its start: Undo of one that moved would put it on another)
                        if new is not None and have.get(key) == new and (old is not None or c["old"] is None) and \
                                (old is None or not key.startswith("mem:") or old["ms"] == new["ms"]):
                            # (yours before Engine's start: it can't hold it, so the newer one stays there)
                            if p.writable:
                                writes.setdefault(p.name, {}).setdefault(c["rel"], {})[key] = old
                            else:
                                left.append(c)
                        continue
                    if p.cues(c["rel"]) is None or project(p.kind, c["key"], c["new"], c["rel"]) is None:
                        continue
                    if p.cues(c["rel"]).get(c["key"]) == project(p.kind, c["key"], c["new"], c["rel"]):
                        if p.writable:
                            writes.setdefault(p.name, {}).setdefault(c["rel"], {})[c["key"]] = \
                                project(p.kind, c["key"], c["old"], c["rel"])
                        else:
                            left.append(c)
                continue
        stay = chain_stay(last, places) if last.get("chain") else set()
        as_left = but_tint(dir) if mend is not None else None
        for c in last["changes"]:
            if c["place"].startswith("serato@"):  # (Serato's tags in the USB's song files: below)
                continue
            p = next((p for p in places if p.name == c["place"]), None)
            if mend is not None and not c.get("mend"):  # (a cue set anywhere that run, a deck's move: as it is)
                continue
            if (c["old"] is None and not c.get("redo")) or c.get("lost") or (c["rel"], c["key"]) in lost:  # (added: stays, but for the redo's own; a lost edit's own Undo wins)
                continue
            if (c["rel"], c["key"]) in stay:
                continue
            have = None if p is None else p.cues(c["rel"])
            if have is None and p is not None:  # (Engine's cues kept apart)
                have = (getattr(p, "mp3", {}).get(c["rel"]) or {}).get("cues")
            if p is None or not p.writable or have is None:
                left.append(c)
                continue
            if (have.get(c["key"]) == c["new"] or have.get(c["key"]) in c.get("news", ()) or
                    as_left and as_left(have.get(c["key"]), c["new"], c["rel"], c["key"])) and \
                    have.get(c["key"]) != c["old"] and (c["old"] is not None or c["new"] is not None):
                writes.setdefault(p.name, {}).setdefault(c["rel"], {})[c["key"]] = c["old"]
            elif mend is not None and have.get(c["key"]) != c["old"]:  # (changed there since: yours, it stays)
                kept.add(c["rel"])
        here, pads = serato_name(usb), {}
        noted = sending_note(dir, writes, here, {c["rel"] for c in last["changes"] if c["place"] == here})
        done = apply(places, usb, writes, backups, problems, is_open)
        tags = serato_undo(dir, usb, [c for c in last["changes"] if c["place"].startswith("serato@") and
                                      not (c["old"] is None and not c.get("redo")) and not c.get("lost") and
                                      (mend is None or c.get("mend"))], left, pads)
        state = load(os.path.join(dir, "cues-state.json"), {"tracks": {}})
        had = {p.name: {rel: dict(smart_base(state, rel, p.name)) for rel in rels} for p in places}
        for rel, back in pads.items():
            _hold(state, here, rel, {**smart_base(state, rel, here), **back})
        added = {(c["rel"], c["key"]) for c in last["changes"] if c.get("redo") and c["old"] is None}
        apart = {(p.name, r) for p in places if p.kind == "engine" for r in getattr(p, "mp3", {}) if p.cues(r) is None}
        if last.get("chain"):  # (only the pads put back: one he set since keeps his shared cue, or the next run
            # would put the old one over it)
            chain_truth(state, last, writes, done, apart)
        for rel, truth in ({} if last.get("chain") else last.get("truth", {})).items():
            t = state["tracks"].setdefault(rel, {})
            if mend is not None:  # (Undo of Put them back: each shared cue it changed, where still as it left it)
                truth = dict(t.get("truth") or {})
                for k, (b, a) in ((mend.get("cues") or {}).get(rel) or {}).items():
                    if not as_left(truth.get(k), a, rel, k):
                        kept |= {rel} if truth.get(k) != b else set()
                    elif b is None:
                        truth.pop(k, None)
                    else:
                        truth[k] = b
            for key in set(t.get("truth") or {}) - set(truth):  # (a pad's shared cue gone again: what Serato's
                # copy was given there, only added to an empty pad, is Serato's own now, never taken off, Codex;
                # but for a redo's new pad: it comes off, so its starting point stays for the next run, Codex)
                if key.startswith("hot:") and key[4:] in LETTERS and (rel, key) not in added:
                    for name in [n for n in t if n.startswith("serato@") and isinstance(t[n], dict)]:
                        pad = str(LETTERS.index(key[4:]))
                        gave = t[name].pop(pad, None)
                        if gave:  # (and it's The Crate's, never taken for one set in Serato: serato_in)
                            state.setdefault("seratoKept", {}).setdefault(name, {}).setdefault(rel, {})[pad] = gave
            t["truth"] = truth
        for (rel, key), v in lost.items():
            truth = state["tracks"].setdefault(rel, {"truth": {}}).setdefault("truth", {})
            if v is None:
                truth.pop(key, None)
            else:
                truth[key] = v
        for name in done:
            for rel, keys in writes[name].items():
                if (name, rel) not in apart:  # (no starting point kept for cues kept apart)
                    state["tracks"].setdefault(rel, {"truth": {}}).setdefault(name, {}).update(keys)
        if last.get("alone"):  # (cues not kept in step: what the Cue Editor shows is put back too, Codex)
            alone_seen(state, rels, places, writes, done)
        renamed = {} if mend is not None else last.get("renamed") or {}
        if mend is None:  # (names cuename.py gave that run: taken off now, they stay off; one it only renumbered has
            # its earlier name again, still The Crate's)
            for rel, keys in (last.get("labels") or {}).items():
                note, was = state.setdefault("labels", {}).setdefault(rel, {}), renamed.get(rel) or {}
                note["leave"] = sorted({*(note.get("leave") or []), *(ms for k, ms in keys.items() if k not in was)})
                note["gave"] = {**{k: g for k, g in (note.get("gave") or {}).items() if k not in keys}, **was}
        for rel, at in ({} if mend is not None else last.get("tinted") or {}).items():  # (colours taken off: they stay off)
            tinted_note(state, rel, "leave", [ms for ms, _ in at.values()])
        for rel in rels:  # (and which of the cues back are The Crate's)
            nameless_note(state, rel, (state["tracks"].get(rel) or {}).get("truth"),
                          back=(last.get("nameless") or {}).get(rel))
        import smartcues
        held_note(state, rels, places, smartcues.load(dir)["songs"], writes, done, had)
        save(os.path.join(dir, "cues-state.json"), state)
        sending_done(dir, places, rels, writes, done, here, was=noted)
        if not left and len(done) == len(writes):
            if redone:  # (the songs as they were before the redo, which isn't done again, nor offered till something
                # newer is learnt, smartedit.older: yours now)
                import cuelearn, smartedit
                data, learnt = smartedit.load(dir), cuelearn.tags(dir, redone)
                for rel, was in redone.items():  # (changed by you since: still so)
                    yours = {"touched": 1} if (data["songs"].get(rel) or {}).get("touched") else {}
                    data["songs"][rel] = {**was, **yours, "re": smartedit.VERSION, "rst": learnt[rel]}
                save(os.path.join(dir, "smart-cues.json"), data)
            if mend is not None:
                mend_notes_back(dir, mend, kept)
            ok = True
        if renamed:  # (and never taken for one of The Crate's own cues: smart_ours)
            import smartedit
            data = smartedit.load(dir)
            copies = smart_copies(data["songs"])
            for rel, was in renamed.items():
                for one in [s for s in [data["songs"].get(rel), *copies(rel)] if isinstance(s, dict)]:
                    mine = one.setdefault("labeled", {}).setdefault(rel, [])
                    mine += [g for g in was.values() if g not in mine]
            save(os.path.join(dir, "smart-cues.json"), data)
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = sum(len(k) for name in done for k in writes[name].values()) + tags
    out = put_back_line(n, 0, ()) if n or left else "nothing was replaced (new cues stay)"
    if last.get("chain") and n:  # (where: each library's own count)
        by = {}
        for p in places:
            if p.name in done:
                by[PLACES.get(p.kind, p.kind)] = by.get(PLACES.get(p.kind, p.kind), 0) + \
                    sum(len(k) for k in writes[p.name].values())
        out += " (" + ", ".join(f"{k} {v}" for k, v in by.items() if v) + ")"
    return ", ".join([out + put_back_line(None, len(left), kept)] + problems[:1]), ok


def chosen(job):
    """A job's choices (dj.cue_job), the same for a sync and its dry run: neither can go without one."""
    return {"rels": job.get("rels"), "smart": job.get("smart") or False, "keep": job.get("keep", True),
            "bars": job.get("bars", True), "look": job.get("look"), "names": job.get("names") or False}


def dry(dir, src, usb, rels, mac_db=None, is_open=lambda: False, keep=True, bars=True, look=None, claim=()):
    """The shared cues ("state"), the smart cues data ("data") and the songs it can't tell of ("unsure") as a sync of
    these songs would leave them now, without The Crate's own new cues; nothing is written (droplayout.plan)."""
    import smartedit
    was = dict(KEPT)
    KEPT.clear()
    try:
        found = preview(dir, src, usb, rels, mac_db, is_open, keep=keep, bars=bars, look=look, claim=claim)["yours"]
        return {"state": KEPT.get("cues-state.json") or load(os.path.join(dir, "cues-state.json"), {}),
                "data": KEPT.get("smart-cues.json") or smartedit.load(dir), "unsure": set(YOURS.unsure), "yours": found,
                "taken": KEPT.get("taken") or set()}  # (the Cue Editor's edits it would put everywhere)
    finally:
        KEPT.clear()
        KEPT.update(was)


def preview(dir, src, usb, rels=None, mac_db=None, is_open=running, smart=False, keep=True, bars=True, look=None,
            names=False, claim=()):
    """What a sync would do to the cues now (safesync's "What will change"): the same run as sync() with the same
    choices, dry (DRY: every write left out, so nothing is written, taken or let go; no MP3 timed, no song worked
    out or listened to for a name), so the sheet and the sync can't differ. {"cues": cues to change, "songs": on how
    many songs, "yours": [cues of yours a newer edit would replace, or that only Serato has]}."""
    import mp3clock, safesync, seratoswap, smartcues
    global GUARD, DRY
    was = GUARD, smartcues.save, mp3clock.save, seratoswap.write
    GUARD, DRY = safesync.Guard(plan=True), True
    mp3clock.save = lambda *a, **k: None  # (and, for safety, anything that still would write)
    smartcues.save = lambda dir, data, *a, **k: KEPT.__setitem__("smart-cues.json", data)
    seratoswap.write = lambda *a, **k: None
    try:
        sync(dir, src, usb, mac_db, rels, is_open, smart=smart, keep=keep, budget=0, bars=bars, look=look, names=names,
             claim=claim)
        return {"cues": len(WROTE), "songs": len({r for r, _ in WROTE}), "yours": GUARD.found}
    finally:
        GUARD, smartcues.save, mp3clock.save, seratoswap.write = was
        DRY = False


if __name__ == "__main__":
    job = json.load(sys.stdin)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import usbroles  # cues go only on your main USB or one you keep up to date (by its id, never its name)
    if job.get("usb") and not usbroles.guard(job["dir"], job["usb"], "The cues"):
        job["usb"] = ""
        print("PROBLEM: the USB isn't the one this run started on any more, so its cues were left alone")
    FOLLOW, LABEL = bool(job.get("follow")), str(job.get("label") or "")  # (undo reads under the same label)
    OTHERS[:] = [k for k in job.get("other") or () if k in OTHER]  # (Traktor, VirtualDJ: installed, switched on)
    import safesync
    if job.get("preview"):  # (the run sync() would make, with the same choices: dry)
        json.dump(preview(job["dir"], job["src"], job.get("usb") or "", **chosen(job)), sys.stdout)
        sys.exit(0)
    if not job.get("undo") and not job.get("mend") and not FOLLOW:  # (a cue of yours a newer edit would replace:
        # it waits for your Go; Put them back writes only what its confirm showed)
        GUARD = safesync.guard(job["dir"], ask=job.get("ask", True))
    if job.get("drops"):  # (Fill in from my drops: droplayout.py; "plan" writes nothing)
        import cues as lib, droplayout  # (lib: this file as the module droplayout imports)
        lib.FOLLOW, lib.LABEL, lib.OTHERS[:], d = FOLLOW, LABEL, OTHERS, job["drops"]
        ask = dict(keep=job.get("keep", True), bars=job.get("bars", True), look=job.get("look"),
                   skip=d.get("skip") or (), guard=GUARD, only=d.get("only") or (), outro=d.get("outro") or (),
                   since=d.get("since") or 0, more=d.get("more") or (), up=d.get("up") or ())
        if d.get("do") == "readback":
            got, said, ok = droplayout.readback(job["dir"], job["src"], job.get("usb") or "", d["rels"], ask["since"], ask["more"]), "", True
        elif d.get("do") == "plan":
            got, said, ok = droplayout.plan(job["dir"], job["src"], job.get("usb") or "", d["rels"], **ask), "", True
        else:
            said, ok, got = droplayout.run(job["dir"], job["src"], job.get("usb") or "", d["rels"], **ask)
            safesync.held_put(job["dir"], LABEL or os.path.basename(job.get("usb") or "") or "mac", GUARD)
        json.dump({"line": said, "ok": ok, "songs": got}, sys.stdout, ensure_ascii=False)
    elif job.get("mend"):  # (the page's Put them back: cuemend.py)
        import cuemend
        said, ok = cuemend.mend(job["dir"], job["src"], job.get("usb") or "", smart=job.get("smart") or False,
                                keep=job.get("keep", True), bars=job.get("bars", True), look=job.get("look"),
                                sync=sync, h=job.get("h"), skip=job.get("skip") or (),
                                take=job.get("take") or ())  # (sync: this run's own, its USB's label is set here)
        print(said if ok else "PROBLEM: " + said)
    elif job.get("undo"):
        print(undo(job["dir"], job["src"], job.get("usb") or "", only=job.get("only"), since=job.get("since"),
                   at=job.get("at")))
    else:
        got = sync(job["dir"], job["src"], job.get("usb") or "", **chosen(job))
        if GUARD is not None:  # (for the page's chip: the cues of yours waiting on this USB, or on this Mac)
            safesync.held_put(job["dir"], LABEL or os.path.basename(job.get("usb") or "") or "mac", GUARD)
        if job.get("usb"):  # (songs whose cues wait for rekordbox to close: waiting.py)
            import waiting
            waiting.put(job["dir"], "cues", got.get("heldSongs", 0))
        for p in got.get("problems") or []:  # (a library that couldn't take them: dj.py says CUES PROBLEM)
            if any(w in p for w in FAILS):
                print("PROBLEM: " + p.replace("\n", " ")[:300])
        if got.get("note"):  # (for the log alone: cuecheck.py)
            print("NOTE: " + got["note"])
        if got.get("yours"):  # (what you changed yourself and was kept: yourwork.said)
            print("YOURS: " + got["yours"])
        if got["line"]:
            print(got["line"])
        import cues as lib, droplayout  # (the drop layout, for the songs sure of their drops: a run of its own)
        lib.FOLLOW, lib.LABEL, lib.OTHERS[:] = FOLLOW, LABEL, OTHERS
        said = job.get("smart") and droplayout.lay(job["dir"], job["src"], job.get("usb") or "", **{
            k: v for k, v in chosen(job).items() if k in ("rels", "keep", "bars", "look")}, kept=job.get("kept") or ())
        if said:
            print(said)
        for u in got["unmapped"][:20]:
            print(u, file=sys.stderr)
