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
START = "1.1 Bars"  # the cue on the song's first downbeat, in rekordbox's colour 22 (#28e214: color()'s own)
HIT = "#ff127b"  # a drop's late hit ("Drop 1 Hit")
COLORS = {"Intro": "#00e0ff", "Build-up": "#c3af04", "Drop": "#e62828", "Breakdown": "#305aff", "Outro": "#b432ff"}


# the colours a phrase can be given (Customize, in Settings): rekordbox's 16 hot cue colours (cueeditor.js MENU)
MENU = ("#de44cf", "#b432ff", "#aa72ff", "#6473ff", "#305aff", "#50b4ff", "#00e0ff", "#1fa392", "#10b176", "#28e214",
        "#a5e116", "#b4be04", "#c3af04", "#e0641b", "#e62828", "#ff127b")


def look(v):
    """Your names and colours for the five phrases (Settings, Customize), as {phrase: {"name", "color"}}: only the
    ones you changed, and only what's valid (a name of up to 24 characters, a colour of MENU); None if v isn't one."""
    if not isinstance(v, dict):
        return None
    out = {}
    for k, x in v.items():
        if k not in COLORS or not isinstance(x, dict):
            return None
        nm, c = " ".join(str(x.get("name") or "").split())[:24], str(x.get("color") or "").lower()
        if c and c not in MENU and c != COLORS[k]:
            return None
        got = {**({"name": nm} if nm and nm != k else {}), **({"color": c} if c and c != COLORS[k] else {})}
        if got:
            out[k] = got
    return out


def color(p, lk=None):
    """The colour a point's cue gets: its phrase's, or the one you gave the phrase."""
    head = p["label"].split(" ")[0]
    if p["label"].endswith(" Hit"):  # (a late drop hit: pink, as you colour yours)
        return ((lk or {}).get("Hit") or {}).get("color") or HIT
    return ((lk or {}).get(head) or {}).get("color") or COLORS.get(head, "#28e214")


def placed(song):
    """The ids of the points The Crate has put on a deck (a song cued before these were noted: all of them)."""
    if "put" in song:
        return set(song["put"])
    return {p["id"] for p in ids(song)} if song.get("done") else set()


def name(p, lk=None):
    """The point's own name: the part it marks (by the name you gave that phrase, lk), or what you renamed it to."""
    if p.get("name"):
        return p["name"]
    if p.get("label") == "Start":  # the song's first downbeat, as you mark it (cuelearn.py learns it)
        return START
    head, _, rest = p["label"].partition(" ")
    nm = ((lk or {}).get(head) or {}).get("name") or head
    return f"{nm} {rest}" if rest else nm


def bar(song, s):
    """Where a time is in the song's bars, as rekordbox counts them ("17.1": bar 17, beat 1), or "" without bars.
    Bar 1 starts at the first downbeat (the same bars snap() puts points on)."""
    pts, size = song.get("points") or [], float(song.get("bar") or 0)
    if not pts or size <= 0:
        return ""
    first = down(song)
    while first - size >= -0.02:  # (as the Cue Editor counts: cueeditor.js firstDown)
        first -= size
    beats = max(int(round((s - first) / size * 4)), 0)
    return f"{beats // 4 + 1}.{beats % 4 + 1}"


def down(song):
    """A downbeat of the song's bars, on rekordbox's clock: the first one where it was worked out ("down"); a song
    worked out before that was noted counts from its earliest point, as its cues were named then."""
    d = song.get("down")
    if isinstance(d, (int, float)):
        return float(d)
    return min(p["s"] for p in song.get("points") or [{"s": 0.0}])


def shown(song, p, bars=None):
    """The name a point's cue gets on the decks: with "Bar number in cue names" on (song["bars"], from the run that put it
    there), the bar it starts on after it ("Drop (17.1)"). One you renamed keeps your name as you wrote it."""
    at = bar(song, p["s"]) if (song.get("bars") if bars is None else bars) and not p.get("name") and p.get("label") != "Start" else ""
    nm = name(p, song.get("look"))
    return f"{nm} ({at})" if at else nm


def forms(song, s, nm):
    """The names a cue The Crate put at s may have on a deck: with and without the bar (the switch may have been
    flipped since)."""
    at = bar(song, s)
    out = {nm}
    if at:
        out.add(nm[:-len(f" ({at})")] if nm.endswith(f" ({at})") else f"{nm} ({at})")
    return out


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
    """A time moved to the nearest downbeat of the song's bars (bar())."""
    pts, bar = song.get("points") or [], float(song.get("bar") or 0)
    if not pts or bar <= 0:
        return round(max(s, 0.0), 3)
    first = down(song)
    while first - bar >= 0:
        first -= bar
    return round(max(first + round((s - first) / bar) * bar, first), 3)


def gone_names(song, p):
    """Every [time, name] a point's cue may have on a deck, worked out while the song still has its points (its bars
    go with them): each name it was given (under your earlier phrase names too), with and without the bar, and where
    it was before a move."""
    looks = [song.get("look")] + list(song.get("looks") or []) + [None]
    seen, out = set(), []
    for s, names in [(p["s"], {shown(song, p)} | {name(p, lk) for lk in looks})] + \
            [(w[0], {w[1]}) for w in p.get("was") or []]:
        for nm in sorted(set().union(*(forms(song, s, n) for n in names))):
            if (s, nm) not in seen:
                seen.add((s, nm))
                out.append([s, nm])
    return out


def _off(song):
    """Every point of the song goes; the cues of them still where they were put are taken off at the next run."""
    gone, mine = song.setdefault("gone", []), placed(song)
    for p in ids(song):
        if p["id"] in mine:  # (a point never put on a deck has no cue to take off: a cue there is yours)
            gone += gone_names(song, p)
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
            was = gone_names(song, p)  # every name and place its cue may have on a deck now (earlier ones in it)
            if kind == "rename":
                new = " ".join(str(op.get("name") or "").split())[:40]
                if not new or new == name(p):
                    continue
                p["name"] = new
                p["was"] = was
                p["you"] = True  # (yours now: a redo never moves or renames it, redo_due())
            elif kind == "move":
                s = snap(song, float(op.get("s") or 0))
                if abs(s - p["s"]) < 0.0005:
                    continue
                p["s"] = s
                p["was"] = was
                p["you"] = True
            else:
                song["gone"] = song.get("gone", []) + gone_names(song, p)
                song["cut"] = song.get("cut", []) + [[p["s"], p["label"]]]  # (you took it off: no redo puts it back)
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
                if not song.get("points") or song.pop("old", None):  # worked out again at the next run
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


def on(e, path=None):
    """smartcues.points()'s grid= when the song has a settled grid (dj-tempo.json's entry, for this very file: same
    size and time, as tempo.grid_said() asks)."""
    if not isinstance(e, dict) or not isinstance(e.get("grid"), dict):
        return {}
    try:
        st = os.stat(path) if path else None
        if st and e.get("size") is not None and e["size"] != st.st_size:
            return {}
        if st and e.get("mtime") is not None and e["mtime"] != int(st.st_mtime):
            return {}
    except OSError:
        return {}
    return {"grid": e["grid"]}


def gridtag(e, path):
    """The settled grid a song's points were worked out on, as text (smartcues.find() works an uncued song out again
    when it changes); "" for none."""
    g = on(e, path).get("grid")
    return json.dumps(g, sort_keys=True) if g else ""


def grids(dir):
    """Each song's settled grid (dj-tempo.json, tempo.py): {rel: its entry} (on() takes the grid out)."""
    try:
        import tempo
        return {k: v for k, v in tempo.load(dir).items() if isinstance(v, dict) and isinstance(v.get("grid"), dict)}
    except Exception:
        return {}


def waiting(song, e, path):
    """Points not on a deck yet that aren't the ones to put there: worked out before the downbeat fix, or on a grid
    settled since (e: its dj-tempo.json entry). They wait till smartcues.find() works them out again."""
    if not song.get("points") or song.get("placed") or song.get("put") or song.get("done"):
        return False
    return int(song.get("v") or 0) < FIX or song.get("gs", "") != gridtag(e, path)


FIX = 3  # smartcues.VERSION that put smart cues on bar 1's downbeats and counted their bar numbers from it


def edited(song):
    """True when one of the song's smart cues was changed on the page (renamed, moved or taken off) or worked out again."""
    return bool(song.get("moved") or song.get("gone")) or any(p.get("name") or p.get("was") for p in song.get("points") or [])


def upgrade(song):
    """A song whose smart cues are on a deck, worked out before FIX: a sync works it out once more (smartcues.find),
    as its cues may sit off the downbeat or be named from the wrong bar ("Drop (17.3)"); only the cues still as The
    Crate put them follow. Not one taken off, nor one whose smart cues were changed on the page."""
    return (bool(song.get("placed") or song.get("put") or song.get("done")) and bool(song.get("points"))
            and not song.get("off") and (song.get("v") or 0) < FIX and not edited(song))


VERSION = 6  # smartcues.VERSION (kept here: dj.py and app.py read it without numpy). Raised: once, every song's
# smart cues still as The Crate put them are worked out again with the settings learnt (redo_due()); yours never move


def his(song, p):
    """True when a smart point The Crate put is yours now, from the data alone: renamed or moved on the page ("you",
    or "name" before "you" was noted), or, from before then, moved with no work-out since (rev past "moved": only a
    remap sets "moved" to "rev"; the page's edits and a name switch count on). Cues renamed or moved on a deck are
    told there (cues.smart_lock)."""
    if p.get("you") or p.get("name"):
        return True
    if "re" in song or not p.get("was"):
        return False
    return not song.get("moved") or int(song.get("rev") or 0) > int(song["moved"])


def redo_due(song):
    """A song whose smart cues The Crate put on a deck, not worked out again since VERSION was raised, with at least
    one still as The Crate put it (his()): the next run with the USB in works it out once more, as upgrade() does,
    and only those follow. Not one taken off, nor one given up on ("old"), nor one still before FIX (upgrade())."""
    if not (bool(song.get("placed") or song.get("put") or song.get("done")) and song.get("points")) or \
            song.get("off") or song.get("old") or int(song.get("re") or 0) >= VERSION or upgrade(song):
        return False
    mine = placed(song)
    return any(p["id"] in mine and not his(song, p) for p in ids(song))


def due(song):
    """Worked out once more at the next run with the USB in: upgrade() or redo_due()."""
    return upgrade(song) or redo_due(song)


def none_own(own, points, first=None):
    """Your own cues (seconds) are none: no cue, or one where the song starts: at or just after its first downbeat
    (first: the song's "down"; else its first part), whatever its name ("1.1 Bars", rekordbox's own start cue)."""
    at = spots(own)
    if not at:
        return True
    if len(at) > 1 or not points:
        return False
    start = first if isinstance(first, (int, float)) else min(p["s"] for p in points)
    return at[0] <= start + START_S
