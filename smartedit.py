"""Smart cues you aim and edit (cues.py places them): which songs get them, your edits from the page waiting for the
next cues.py run, and how a cue The Crate placed is told from one of yours. Standard library only (dj.py and app.py
use it too).

Which songs: "off", "new" (songs that came after the choice was made; on a new install, every song) or "all" (every
song). Either way only a song with no cues of your own, in any library: one cue where the song starts (a deck's or
rekordbox's auto cue) counts as none. "Add smart cues" on a song puts them in its empty pads all the same.

A smart cue is The Crate's while its name and time are what it put there (or what you set here): one you rename or
move on a deck is yours from then on, and nothing here touches it again."""
import fcntl, json, os, re, time
import bartag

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


def part_color(nm, lk=None, looks=(), tpl=None):
    """The colour of the part a cue is named after, whatever pad it is on: exactly a name The Crate gives ("Drop 2",
    "Drop 1 Hit", "Build-up (17.1)", the start cue "1.1 Bars", also written "1.1Bars"), under your phrase names (lk
    now, looks earlier ones) or its own; None for any other name (a "Vocal drop" is yours). tpl: the bar's style."""
    nm = " ".join(bartag.strip(nm, tpl).split())
    if re.fullmatch(r"1\.1 ?Bars", nm):
        return color({"label": "Start"}, lk)
    for one in [lk] + list(looks or ()) + [None]:
        for head in COLORS:
            said = ((one or {}).get(head) or {}).get("name") or head
            m = re.fullmatch(re.escape(said) + r"((?: \d+)?(?: Hit)?)", nm)
            if m:
                return color({"label": head + m.group(1)}, lk)
    return None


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
    return bartag.tag(nm, at, song.get("barfmt")) if at else nm


def forms(song, s, nm):
    """The names a cue The Crate put at s may have on a deck: with and without the bar (the switch may have been
    flipped since)."""
    return bartag.forms(nm, bar(song, s), song.get("barfmt"))  # (its own style, kept from its first run, and (17.1))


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
                p.pop("crate", None)
            elif kind == "move":
                s = snap(song, float(op.get("s") or 0))
                if abs(s - p["s"]) < 0.0005:
                    continue
                p["s"] = s
                p["was"] = was
                p["you"] = True
                p.pop("crate", None)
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
        elif kind == "grid":  # a beat grid you set (the Cue Editor, the phone): the bars its names count follow it
            song = songs.get(op.get("f"))
            try:
                size, d = 240.0 / float(op["bpm"]), float(op["ms"]) / 1000.0
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            if not song or not song.get("points") or not 20 <= float(op["bpm"]) <= 400:
                continue
            d %= size  # (bar() counts back to the first downbeat itself)
            if abs(d - float(song.get("down") or -1)) < 0.0005 and abs(size - float(song.get("bar") or 0)) < 0.00001:
                continue
            song["down"], song["bar"] = round(d, 4), round(size, 6)
            n += 1
        elif kind == "since":  # "New songs only" picked: songs from now on
            data["since"] = op.get("t", time.time())
            n += 1
        elif kind == "redo":  # Redo auto cues: worked out again at the next run with the USB in, as after a new
            # VERSION (redo_due), only songs whose cues are all still The Crate's (redo_ok)
            # (Dec 20: a song on a deck only when the confirm's "Yours" was ticked, op "yours"; "sure" is that yes)
            yours = [r for r in op.get("yours") or [] if isinstance(r, str)]
            for rel in list(files) + yours:
                song = songs.get(rel)
                if song and redo_ok(song, rel in yours) and song.get("again") is not True:
                    song["again"] = True
                    if on_deck(song):
                        song["sure"] = True
                    else:
                        song.pop("sure", None)
                    n += 1
        elif kind == "unredo":  # its Undo, for the songs not redone yet (not offered again till something newer is
            # learnt, as cues.undo leaves the ones that were: "re" and "rst", the style learnt then)
            for rel in files:
                if (songs.get(rel) or {}).get("again") is True:
                    songs[rel].pop("again")
                    songs[rel].pop("sure", None)
                    songs[rel].update(re=VERSION, rst=(op.get("rst") or {}).get(rel, ""))
                    n += 1
        elif kind == "add":
            for rel in files:
                song = songs.setdefault(rel, {})
                song.update(asked=True, done=[])
                song.pop("off", None)
                song.pop("own", None)
                song.pop("touched", None)  # (asked for this song: auto cues again)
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
    if not data.get("settled"):  # (as the next run will have it: settle())
        try:
            with open(os.path.join(dir, "cues-history.json")) as f:
                settle(data, json.load(f))
        except (OSError, ValueError):
            pass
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
    size and time, as tempo.grid_said() asks), with mine= where you set it yourself."""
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
    return {"grid": e["grid"], **({"mine": True} if e.get("from") == "you" else {})}


def kept(e, path):
    """The grid a song's libraries have (tempo.plays()), for this very file: its settled one, else The Crate's own.
    None for a song with neither."""
    return on({**e, "grid": e.get("grid") or e.get("own")}, path).get("grid") if isinstance(e, dict) else None


def start(e, path):
    """smartcues.points()'s lead= for a song whose grid keeps the start it had (another app holds cues for it,
    cues.held_elsewhere): its smart cues are worked out on that one too. {} for any other."""
    import beats
    g = kept(e, path)
    was = beats.lead(path, far=False) if g and not g.get("lead") else None
    return {} if was is None or was == beats.lead(path) else {"lead": was}


def gridtag(e, path):
    """The grid a song's points were worked out on, as text (smartcues.find() works an uncued song out again when it
    changes, ongrid()): its settled one, else where The Crate's own has its beats; "" for none."""
    g = on(e, path).get("grid")
    if g:
        return json.dumps(g, sort_keys=True)
    g = kept(e, path)
    return json.dumps({"own": [g.get(k) for k in ("bpm", "first", "bar", "lead")]}) if g else ""


OWN = '{"own"'  # (how gridtag() starts for The Crate's own)


def ongrid(song, e, path, key="gs"):
    """Are a song's points the ones for the grid it has now (gridtag(); key: "gs", or "pgs" for the one they were
    worked out on)? The Crate's own wasn't noted before Dec 27 (""): then by where they are, its bar and bar 1. And a
    song without a grid just now (its file's tags edited, say) keeps the ones worked out on The Crate's own."""
    was, now = song.get(key, ""), gridtag(e, path)
    if was == now:
        return True
    if not now:
        return was.startswith(OWN)
    if was or not now.startswith(OWN):
        return False
    import beats
    try:
        g = kept(e, path)
        bar = 240 / float(g["bpm"])
        off = (float(song["down"]) - beats.one({"bar": 0, "lead": 0.0, "secs": 60.0, **g}) + bar / 2) % bar - bar / 2
        return abs(float(song["bar"]) - bar) < 0.0001 and abs(off) < 0.005
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return False


def grids(dir, own=False):
    """Each song's settled grid (dj-tempo.json, tempo.py): {rel: its entry} (on() takes the grid out; one with only
    The Crate's own has none there, relead()). own: The Crate's own as the grid of a song with no other, as its
    libraries get it (dj.py)."""
    try:
        import tempo
        got = {k: v for k, v in tempo.load(dir).items() if isinstance(v, dict)}
        if own:
            got = {k: {**v, "grid": v.get("grid") or v.get("own")} for k, v in got.items()}
        return {k: v for k, v in got.items() if isinstance(v.get("grid") or v.get("own"), dict)}
    except Exception:
        return {}


def early(song, e, path):
    """Were a song's points worked out before The Crate knew its MP3's start (beats.lead), and its own beat grid drawn
    again with it since (e: its dj-tempo.json entry)? They'd sit that much before the beat on every deck. (A grid from
    elsewhere has its start in its gridtag().)"""
    if not song.get("points") or song.get("lead") or not isinstance(e, dict) or e.get("grid"):
        return False
    return bool((on({**e, "grid": e.get("own")}, path).get("grid") or {}).get("lead"))


def relead(song, e, path):
    """The ones to work out again for it (early()): never a song's whose cues are on a deck, those stay."""
    return not on_deck(song) and early(song, e, path)


def waiting(song, e, path):
    """Points not on a deck yet that aren't the ones to put there: worked out by an older version (once on a deck they
    stay, on_deck(), so the ones to go on are the newest's), or on a grid settled since (e: its dj-tempo.json entry)
    or drawn again (relead()), or from another bar 1 than your cues say now ("stale"). They wait till
    smartcues.find() works them out again."""
    if not song.get("points") or song.get("placed") or song.get("put") or song.get("done"):
        return False
    return bool(song.get("stale")) or int(song.get("v") or 0) < VERSION or offgrid(song, e, path)


def offgrid(song, e, path):
    """Points for another grid than the song has now (ongrid(), relead()). Not for The Crate's own drawn again under a
    song with a smart cue you changed: that one stays."""
    if relead(song, e, path):
        return True
    yours = edited(song) or song.get("cut") or any(p.get("you") for p in song.get("points") or [])
    if yours and not on(e, path) and song.get("gs", "")[:6] in ("", OWN):
        return False
    return not ongrid(song, e, path)


FIX = 3  # smartcues.VERSION that put smart cues on bar 1's downbeats and counted their bar numbers from it


def edited(song):
    """True when one of the song's smart cues was changed on the page (renamed, moved or taken off) or worked out again."""
    return bool(song.get("moved") or song.get("gone")) or any(p.get("name") or p.get("was") for p in song.get("points") or [])


REDO_ON_DECK = False  # (never in the app: only the tests turn it on, to build the redo state Undo puts back and
# to keep the old once-per-VERSION redo under test; on_deck)


def on_deck(song):
    """True once a song's smart cues have reached a deck (rekordbox, the USB, the Prime 4: "placed", "put", "done").
    From then on they are his (Dec 20, after a Redo auto cues for all songs moved and took off the cues of 585 songs
    he plays): no automatic step and no Redo of more than one song moves, renames, recolours or takes one off: not a
    new VERSION or FIX (redo_due, upgrade), not Learn, not ruled()/remap, not a sync. Only his own edits (the Cue
    Editor, rekordbox, the USB, the Prime 4), one song's redo he confirms (smartcues.redo) and Undo change them.
    (A colour a deck gave by itself, its pad's own or none, is no colour of his: cues.tint gives the part's back.)
    (REDO_ON_DECK lifts it for the tests only.)"""
    return bool(song.get("placed") or song.get("put") or song.get("done"))


def upgrade(song):
    """Never, now (on_deck, Dec 20): this was a song whose smart cues are on a deck, worked out before FIX, worked
    out once more by a sync (smartcues.find), its cues still as The Crate put them following. A song on a deck is
    his, so its cues stay where they are; one not on a deck has none to fix."""
    if on_deck(song) and not REDO_ON_DECK:
        return False
    return (bool(song.get("placed") or song.get("put") or song.get("done")) and bool(song.get("points"))
            and not song.get("off") and (song.get("v") or 0) < FIX and not edited(song))


VERSION = 8  # smartcues.VERSION (kept here: dj.py and app.py read it without numpy). Raised: a song on no deck is worked
# out again; one on a deck stays as it is (on_deck) till you redo it. A song's "re" below it (or none) says its cues
# were worked out before; "v" doesn't (a sync brings that one up to date on every song)


def his(song, p):
    """True when a smart point The Crate put is yours now, from the data alone: renamed on the page ("name"), or
    moved there ("you", with where it was before the move in "was"), or, from before "you" was noted, moved with no
    work-out since (rev past "moved": only a remap sets "moved" to "rev"; the page's edits and a name switch count
    on). A point never moved from where The Crate had it is not yours by the data: the page can't move a cue onto
    its own place, and a rename sets "name". A deck's word is "deck" (smartcues.rerun, from cues.smart_lock): yours.
    "you" alone on a point never moved is from a redo before that (Dec 17), when a deck's word took The Crate's own
    changes for yours (its start cue under your "1.1Bars", a memory cue Engine can't hold, a colour from a part it
    marked before): the decks tell it again at the redo (cues.smart_lock), and one you changed there leaves the
    song as it is ("again": "mine"). So does one moved, where the song before that redo proves the move The
    Crate's ("crate", settle()), and, from before "you", the one count past "moved" that is The Crate's (cleared())."""
    if p.get("name") or p.get("deck"):
        return True
    if not moved(p):
        return False
    if p.get("you"):
        return not crate(p)
    if "re" in song:
        return False
    return not song.get("moved") or (int(song.get("rev") or 0) > int(song["moved"]) and not cleared(song))


def cleared(song):
    """The one count past "moved" is The Crate's own (cues.smart_clear, right after the move onto the downbeats: a
    smart cue it moved next to one of yours came off, "gone", and its settings with it, "pst"), not an edit of
    yours: one of those counts on too and leaves "pst" (a take-off on the page leaves "cut")."""
    return (song.get("moved") and int(song.get("rev") or 0) == int(song["moved"]) + 1 and "pst" not in song
            and bool(song.get("gone")) and not song.get("cut"))


def crate(p):
    """A point noted "you" by a redo before Dec 19 (a deck's word then, often The Crate's own change), proved
    The Crate's by how the song was before that redo (settle()): where it still is ("crate": its time then)."""
    return isinstance(p.get("crate"), (int, float)) and abs(p["crate"] - p["s"]) < 0.0005


def settle(data, runs):
    """Once (data["settled"]): the points a redo before Dec 19 kept as yours ("you") only for a deck's word, where
    the song as it was before that redo (cues-history.json "redone", runs: oldest first) shows the move was The
    Crate's: moved by the one-time move onto the downbeats with no edit of yours since (rev at "moved", or one past
    it from cues.smart_clear, cleared()), the point there and then with no "you" or name of yours, and the same
    now. Those are noted "crate" (crate()): a redo works them out again, the decks telling again any you changed
    there (cues.smart_lock). Returns how many were noted."""
    if data.get("settled") or not isinstance(runs, list) or not runs:
        return 0
    before = {}
    for run in runs:
        for rel, was in ((run.get("redone") or {}) if isinstance(run, dict) else {}).items():
            if isinstance(was, dict):
                before.setdefault(rel, was)  # (the oldest: as it was before its first redo)
    n = 0
    for rel, song in (data.get("songs") or {}).items():
        b = before.get(rel)
        if not isinstance(song, dict) or "re" not in song or not isinstance(b, dict) or "re" in b or \
                not b.get("moved") or not (int(b.get("rev") or 0) == int(b["moved"]) or cleared(b)):
            continue
        then = {q.get("id"): q for q in b.get("points") or [] if isinstance(q, dict)}
        for p in ids(song):
            q = then.get(p["id"])
            if p.get("you") and not p.get("name") and not p.get("deck") and moved(p) and q and \
                    not q.get("you") and not q.get("name") and isinstance(q.get("s"), (int, float)) and \
                    abs(q["s"] - p["s"]) < 0.0005 and q.get("was") == p.get("was"):
                p["crate"] = p["s"]
                n += 1
    data["settled"] = 1
    return n


def labels(song, p):
    """Every part a point has marked (its "label" now, and the ones its earlier names in "was" say, under any of
    your phrase names, the bar left off): a work-out may have made a Drop Hit a Build-up, its cue keeping the colour
    The Crate gave it then."""
    looks = [song.get("look")] + list(song.get("looks") or []) + [None]
    out = {p["label"]}
    for w in p.get("was") or []:
        nm = bartag.unbar(str(w[1]) if isinstance(w, (list, tuple)) and len(w) > 1 else "", song.get("barfmt"))
        if nm == START:
            out.add("Start")
            continue
        for lk in looks:
            for head in COLORS:
                shown = ((lk or {}).get(head) or {}).get("name") or head
                if nm == shown or nm.startswith(shown + " "):
                    out.add(head + nm[len(shown):])
    return out


def moved(p):
    """The point was somewhere else before (its "was"): moved by a work-out or on the page."""
    return any(isinstance(w, (list, tuple)) and w and isinstance(w[0], (int, float)) and abs(w[0] - p["s"]) > 0.0005
               for w in p.get("was") or [])


def backfill(song):
    """Once per song (Dec 20, "wf"): the points worked out for a song already on a deck that never went on one (a
    work-out that found more parts than its first: they waited for a Fill on the page, or a redo from before a lone
    1.1 cue stopped counting as yours) go in its empty pads at the next run ("fill": cues.smart_refill, only in a song
    with no cues of yours, never on a pad or within a bar of a cue there). Michael, Dec 20, "Ain't No Rest for the
    Wicked": "only 4 cues ... Why are not all 8 filled up?", its Breakdown, Build-up 2 and Drop 2 worked out, never
    put. True when the song changed."""
    if song.get("wf") or not isinstance(song.get("points"), list) or not song.get("done"):
        return False
    if song.get("fill") or song.get("off") or song.get("old") or song.get("cut") or song.get("again") == "mine" or \
            any(his(song, p) for p in song["points"] if "id" in p):  # (one of its cues changed by you: its record
        # as it is, not even a note; "gone" is no sign of you, an earlier work-out's cues it moved are there too)
        return False
    if "put" not in song:  # (cued before "put" was noted: all of them went on its deck)
        return False
    mine = set(song["put"])
    wait = sorted(p["id"] for p in song["points"] if "id" in p and p["id"] not in mine)
    if not wait:  # (nothing waiting: its record as it is)
        return False
    song["wf"] = 1
    song["fill"] = wait
    song.pop("filled", None)
    return True


def redo_due(song):
    """A song on a deck (on_deck, Dec 20): only a Redo auto cues he said yes to for it ("again" with "sure": the
    confirm's Not used yet, or Yours ticked) works its cues out again; never a raised VERSION. (Was: every song whose
    smart cues The Crate put on a deck, not worked out again since VERSION was raised, with at least one still as The
    Crate put it, his(): the next run with the USB in worked it out once more.)"""
    if on_deck(song) and not REDO_ON_DECK and not (song.get("again") is True and song.get("sure")):
        return False
    if not (bool(song.get("placed") or song.get("put") or song.get("done")) and song.get("points")) or \
            song.get("off") or song.get("old") or upgrade(song) or \
            (int(song.get("re") or 0) >= VERSION and song.get("again") is not True):  # (again: Redo auto cues)
        return False
    mine = placed(song)
    return any(p["id"] in mine and not his(song, p) for p in ids(song))


FRESH = 24 * 3600  # (auto cues put on a deck this long ago or less, none changed: not used yet, unused)


def unused(song, now=None):
    """Auto cues not used yet (Dec 20): on no deck, or put on one under FRESH ago ("deck_at", cues.smart_mark), and
    none changed on the page (edited) or on a deck (his). A Redo of many songs takes these unless he unticks them;
    every other song with auto cues is his (Yours: only when he ticks it)."""
    if not song.get("points") or song.get("off") or song.get("old") or song.get("own") or song.get("cut") or \
            song.get("again") == "mine" or song.get("touched") or edited(song) or any(his(song, p) for p in ids(song)):
        return False
    if not on_deck(song):
        return True
    at = song.get("deck_at")
    return isinstance(at, (int, float)) and (time.time() if now is None else now) - at < FRESH


def redo_ok(song, yours=False):
    """A song Redo auto cues may work out again: every smart cue still as The Crate put it (none renamed, moved or
    taken off on the page, his()), nor seen with cues of yours on a deck ("again": "mine", smartcues.find), not one
    taken off ("off") nor given up on ("old"). One on a deck (on_deck, Dec 20) only when its cues aren't used yet
    (unused) or he ticked Yours for it (yours)."""
    if not song.get("points") or song.get("off") or song.get("old") or song.get("own") or song.get("cut") or \
            song.get("again") == "mine" or song.get("touched") or any(his(song, p) for p in ids(song)):
        return False
    return not on_deck(song) or yours or REDO_ON_DECK or unused(song)


def redo_groups(data, rels, seen=None, now=None, waiting=()):
    """Redo auto cues' confirm (Dec 20), its songs in three: (not used yet: worked out again unless he unticks them;
    yours: auto cues on a deck, only when he ticks Yours; kept: cues of his, never in a Redo of many songs). seen:
    cues-seen.json, {rel: [[seconds, name, colour]]}, your own cues on the decks at the last run (one where the song
    starts counts as none, none_own). waiting: the songs with an edit of yours not on a deck yet (cueedit.waiting).
    Songs with no smart cues, or with them off, are in none."""
    todo, yours, kept = [], [], []
    for rel in rels:
        song = (data.get("songs") or {}).get(rel)
        if not isinstance(song, dict) or not song.get("points") or song.get("off") or song.get("old"):
            continue
        if not on_deck(song) and (song.get("own") or not song.get("v")):  # (cues of his own, or not worked out yet)
            continue
        his_own = (seen or {}).get(rel)
        own = [c[0] for c in (his_own if isinstance(his_own, list) else ())
               if isinstance(c, list) and c and isinstance(c[0], (int, float))]
        if rel in waiting or not none_own(own, song["points"], song.get("down"), song.get("bar")) or \
                not redo_ok(song, True):
            kept.append(rel)
        elif redo_ok(song) and (REDO_ON_DECK or unused(song, now)):
            todo.append(rel)
        else:
            yours.append(rel)
    return todo, yours, kept


def older(song, tag=None):
    """The song's auto cues come from before what The Crate knows now: worked out before VERSION was last raised ("re";
    "v" and "st" move on by themselves for a song on a deck, its cues as they were, smartcues.find), or with another
    style than the one learnt since (tag: cuelearn.tags; "rst", its last redo's, else "pst"; neither, a song redone
    before they were kept: with none learnt)."""
    if not song.get("points"):
        return False
    was = song.get("rst", song.get("pst"))
    return int(song.get("re") or 0) < VERSION or isinstance(tag, str) and (was if isinstance(was, str) else "") != tag


def untouched(data, rels, seen=None, tags=None, waiting=()):
    """The songs "Redo untouched songs" takes (Dec 25): auto cues from before what The Crate knows now (older) and none
    of yours on them, on a deck or not (redo_groups' first two groups), in the order of rels. One whose decks no longer
    have it ("away", cues.smart_start) is left out: no redo can reach its cues, so it would be offered for good."""
    songs, tags = data.get("songs") or {}, tags or {}
    todo, yours, _ = redo_groups(data, [r for r in rels if isinstance(songs.get(r), dict)
                                        and not songs[r].get("away") and older(songs[r], tags.get(r))], seen,
                                 waiting=waiting)
    pick = set(todo + yours)
    return [r for r in rels if r in pick]


def redo_pick(data, rels, seen=None):
    """Redo auto cues on these songs: (the ones it works out again, the ones left as they are as they are yours:
    redo_groups' yours and kept)."""
    todo, yours, kept = redo_groups(data, rels, seen)
    return todo, yours + kept


def due(song):
    """Worked out once more at the next run with the USB in: upgrade() or redo_due()."""
    return upgrade(song) or redo_due(song)


def start_tol(bar=None):
    """How far after the first downbeat a cue of yours still sits on bar 1.1 (seconds): half a beat (an eighth of a
    bar), START_S at least."""
    try:
        b = float(bar or 0)
    except (TypeError, ValueError):
        b = 0.0
    return max(START_S, b / 8) if b > 0 else START_S


def none_own(own, points, first=None, bar=None):
    """Your own cues (seconds) are none: no cue, or one where the song starts: at or just after its first downbeat
    (first: the song's "down"; else its first part), within half a beat (bar: the song's, start_tol()), whatever its
    name ("1.1 Bars", rekordbox's own start cue, any other: Michael, Dec 20, it's judged by where it sits). A song
    whose only own cue is on 1.1 counts as untouched: its auto cues are worked out and fixed as any other's (that
    cue itself is never moved or renamed); any other own cue keeps the song yours."""
    at = spots(own)
    if not at:
        return True
    if len(at) > 1 or not points:
        return False
    start = first if isinstance(first, (int, float)) else min(p["s"] for p in points)
    return at[0] <= start + start_tol(bar)
