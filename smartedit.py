"""Smart cues you aim and edit (cues.py places them): which songs get them, your edits from the page waiting for the
next cues.py run, and how a cue The Crate placed is told from one of yours. Standard library only (dj.py and app.py
use it too).

Which songs: "off", "new" (songs that came after the choice was made; on a new install, every song) or "all" (every
song). Either way only a song with no cues of your own, in any library: one cue where the song starts (a deck's or
rekordbox's auto cue) counts as none. "Add smart cues" on a song puts them in its empty pads all the same.

A smart cue is The Crate's while its name and time are what it put there (or what you set here): one you rename or
move on a deck is yours from then on, and nothing here touches it again."""
import fcntl, json, os, time

FILE = "smart-cues.json"
EDITS = "smart-edits.json"
MODES = ("off", "new", "all")
NEAR_MS = 2       # a cue is The Crate's when its name and its time (to this) are what it put there
SAME_S = 0.15     # two cues this close (on different libraries' clocks) are one place in the song
START_S = 0.25    # one cue at most this far after the first downbeat is the song's start cue: it doesn't count


def mode(v):
    """The option's value as one of MODES. The old switch: on is new songs, off none; no value yet: new songs."""
    if v is True:
        return "new"
    if v is False:
        return "off"
    return v if v in MODES else "new"


# each kind of point's colour (smartcues.py, the page): here, so the web app needn't load the analysis (NumPy)
COLORS = {"Intro": "#00e0ff", "Build-up": "#ffa000", "Drop": "#e62828", "Breakdown": "#305aff", "Outro": "#b432ff"}


def placed(song):
    """The ids of the points The Crate has put on a deck (a song cued before these were noted: all of them)."""
    if "put" in song:
        return set(song["put"])
    return {p["id"] for p in ids(song)} if song.get("done") else set()


def name(p):
    return p.get("name") or p["label"]


def ids(song):
    """Each point gets an id that stays when others are taken off (edits name it)."""
    pts = song.get("points") or []
    used = {p["id"] for p in pts if "id" in p}
    n = 0
    for p in pts:
        if "id" not in p:
            while str(n) in used:
                n += 1
            p["id"] = str(n)
            used.add(p["id"])
    return pts


def snap(song, s):
    """A time moved to the nearest downbeat of the song's bars (they start where its first part does)."""
    pts, bar = song.get("points") or [], float(song.get("bar") or 0)
    if not pts or bar <= 0:
        return round(max(s, 0.0), 3)
    first = min(p["s"] for p in pts)
    while first - bar >= 0:
        first -= bar
    return round(max(first + round((s - first) / bar) * bar, first), 3)


def _off(song):
    """Every point of the song goes; the cues of them still where they were put are taken off at the next run."""
    gone, mine = song.setdefault("gone", []), placed(song)
    for p in ids(song):
        if p["id"] in mine:  # (a point never put on a deck has no cue to take off: a cue there is yours)
            gone += [[p["s"], name(p)]] + [list(w) for w in p.get("was") or []]
    song["points"], song["placed"], song["off"], song["put"] = [], 0, True, []
    song["rev"] = song.get("rev", 0) + 1  # (Serato's copies on the USB are looked at again)
    song.pop("asked", None)
    song.pop("noroom", None)


def apply(data, ops):
    """Your edits, in order, on the smart cues data (smart-cues.json). Returns how many did something."""
    songs, n = data.setdefault("songs", {}), 0
    for op in ops:
        kind, files = op.get("op"), op.get("files") or ([op["f"]] if op.get("f") else [])
        if kind in ("rename", "move", "delete"):
            song = songs.get(op.get("f"))
            p = next((p for p in ids(song or {}) if p["id"] == op.get("id") and p["id"] in placed(song)), None)
            if p is None:
                continue
            was = [p["s"], name(p)]
            if kind == "rename":
                new = " ".join(str(op.get("name") or "").split())[:40]
                if not new or new == name(p):
                    continue
                p["name"] = new
                p["was"] = (p.get("was") or []) + [was]
            elif kind == "move":
                s = snap(song, float(op.get("s") or 0))
                if abs(s - p["s"]) < 0.0005:
                    continue
                p["s"] = s
                p["was"] = (p.get("was") or []) + [was]
            else:
                song["gone"] = song.get("gone", []) + [was] + [list(w) for w in p.get("was") or []]
                song["points"] = [x for x in song["points"] if x is not p]
            song["rev"] = song.get("rev", 0) + 1
            n += 1
        elif kind in ("remove", "takeoff", "removeall"):
            for rel in (songs if kind == "removeall" else files):
                if songs.get(rel, {}).get("points"):
                    _off(songs[rel])
                    n += 1
            if kind == "takeoff":
                data["bothAsked"], data["both"] = True, []
        elif kind == "keep":
            for rel in files:
                if rel in songs:
                    songs[rel]["kept"] = True
            data["bothAsked"], data["both"] = True, []
            n += 1
        elif kind == "since":  # "New songs only" picked: songs from now on
            data["since"] = op.get("t", time.time())
            n += 1
        elif kind == "add":
            for rel in files:
                song = songs.setdefault(rel, {})
                song.update(asked=True, done=[])
                song.pop("off", None)
                song.pop("own", None)
                if not song.get("points"):  # worked out again at the next run
                    song.pop("v", None)
                n += 1
    return n


def _lock(dir):
    f = open(os.path.join(dir, ".smart-edits.lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _read(dir):
    try:
        with open(os.path.join(dir, EDITS)) as f:
            got = json.load(f)
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def queue(dir, op):
    """An edit from the page, kept until the next cues.py run takes it."""
    with _lock(dir):
        ops = _read(dir) + [{**op, "t": time.time()}]
        tmp = os.path.join(dir, EDITS + ".tmp")
        with open(tmp, "w") as f:
            json.dump(ops, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(dir, EDITS))


def pending(dir):
    return _read(dir)


def take(dir, data, save):
    """cues.py: the waiting edits go into data, which is saved (save(data)) before they're let go."""
    with _lock(dir):
        ops = _read(dir)
        if not ops:
            return 0
        n = apply(data, ops)
        save(data)
        os.replace(os.path.join(dir, EDITS), os.path.join(dir, EDITS + ".done"))
        return n


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) and isinstance(got.get("songs"), dict) else {"songs": {}}
    except (OSError, ValueError):
        return {"songs": {}}


def view(dir):
    """smart-cues.json with the edits still waiting already in: what the page shows."""
    data = load(dir)
    apply(data, pending(dir))
    return data


def is_new(path, since):
    """A song that came after the choice was made: the file was made then or later."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return getattr(st, "st_birthtime", st.st_mtime) >= since


def wanted(data, rel, how, path):
    """Does this song get smart cues by the choice (how: one of MODES)? Asked for ones always; ones taken off not."""
    song = data["songs"].get(rel) or {}
    if song.get("asked"):
        return True
    if song.get("off") or how == "off":
        return False
    return how == "all" or is_new(path, data.get("since", 0))


def spots(cues):
    """Places in the song (seconds) that have a cue, the same place on different clocks counted once."""
    out = []
    for s in sorted(cues):
        if not out or s - out[-1] > SAME_S:
            out.append(s)
    return out


def none_own(own, points):
    """Your own cues (seconds) are none: no cue, or one where the song starts (at or just after its first part)."""
    at = spots(own)
    if not at:
        return True
    if len(at) > 1 or not points:
        return False
    return at[0] <= min(p["s"] for p in points) + START_S
