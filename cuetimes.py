"""When each of your own cues was set, as far as The Crate can tell, so the newest edit wins when a cue you set on a
deck and one you set here want the same pad (streamcues.py). DIR/cue-times.json:

  songs  {song: {pad: [from, to, ms, loose, name, colour]}}: your last change of that pad was made between those two
         times (the same when it's known to the second), and put it at ms (None: you took the cue off)
  run    the newest cue run read so far; since: every change from then on is in here

Saved in the Cue Editor or on the phone: known exactly, as it's saved (cueedit.queue calls note()). Set in rekordbox
or on a deck: known from the first run that carried it (cues-history.json, read before it's gone: it keeps the last
50 runs), so it was made at that run at the latest; when only rekordbox on this Mac already had it, after your change
of that pad before it. Nothing else says how early it was made: a stick away for weeks brings its cues late. A song
only one library has leaves no trace there: nothing is claimed about it."""
import json
import os
import time

import oneflight

FILE = "cue-times.json"
NEAR = 5  # ms: the same cue
LOOSE = 60  # ... when its time is only known on another app's clock (an MP3 starts up to this much later there)


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(dir, data):
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(dir, FILE))


def note(dir, rel, cues, t=None):
    """Your edit of these pads ({pad: cue or None}), made at t (else now). Never in the way of the save itself."""
    if not cues:
        return
    now = time.time()
    t = min(float(t), now) if t else now
    try:
        with oneflight.edits(dir):
            data = load(dir)
            mine = data.setdefault("songs", {}).setdefault(rel, {})
            for k, c in cues.items():
                mine[k] = [t, t, c["ms"] if c else None, False, *_look(c)]
            _save(dir, data)
    except (OSError, TypeError, KeyError, ValueError):
        pass  # (that cue's time isn't known then: a deck's cue on its pad is asked about)


def follow(dir, pairs):
    """A song whose file got another name: its times go along ([(new, old)], as cueedit.follow)."""
    try:
        with oneflight.edits(dir):
            data = load(dir)
            songs = data.get("songs") or {}
            changed = False
            for new, old in pairs:  # (one at a time: the first one for a name wins)
                if old in songs and new not in songs:
                    songs[new] = songs.pop(old)
                    changed = True
            if changed:
                _save(dir, data)
    except OSError:
        pass


def _when(run):
    try:
        return time.mktime(time.strptime(run.get("time") or "", "%Y-%m-%d %H:%M:%S"))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0.0


def _look(c):
    return [(c or {}).get("name") or "", (c or {}).get("color") or ""]


def _state(dir):
    try:
        with open(os.path.join(dir, "cues-state.json")) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _places(state, rel):
    """The libraries that have the song, as the last run left them."""
    t = (state.get("tracks") or {}).get(rel) or {}
    return {k for k, v in t.items() if isinstance(v, dict) and k not in ("truth", "alone")}


def looks(dir, rel):
    """fn(pad, cue, name, colour): the cue still has that name and colour, or the ones The Crate gave it since (a name
    by its part, cuename.py; the part's colour, cues.tint). Anything else is taken as your own change."""
    state = _state(dir)
    note = lambda what: ((state.get(what) or {}).get(rel) or {}).get("gave") or {}
    names, tints = note("labels"), note("tint")

    def same(k, cue, name, color):
        import bartag, cues, smartedit
        now, col = _look(cue)
        if now != (name or ""):
            at, gave = names.get(k) or (None, None)
            if name or gave != now or abs(at - cue["ms"]) > NEAR:
                return False
        code = lambda c: cues.code({"color": cues.undeck(k, c)})
        if code(col) == code(color):
            return True
        if code(color) or not any(abs(ms - cue["ms"]) <= NEAR for ms in tints):
            return False
        got = smartedit.load(dir)
        return cues.part_color(cue, got["songs"].get(rel) or {}, got.get("look"), (), bartag.chosen(dir)) == col
    return same


def _fits(rec, ms, loose=False):
    return rec[2] is not None and abs(rec[2] - ms) <= (LOOSE if loose or rec[3] else NEAR)


_read = {}  # {dir: the history's (mtime, size) as last taken in}


def catch_up(dir):
    """Takes in the cue runs since the last time (streamcues' background look, while your decks have streamed songs)."""
    import cueedit
    path = os.path.join(dir, "cues-history.json")
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        if _read.get(dir) == key and os.path.exists(os.path.join(dir, FILE)):
            return
        with open(path) as f:
            runs = json.load(f)
    except FileNotFoundError:
        key, runs = None, []
    except (OSError, ValueError):
        return  # (being written: the next look)
    # (a "deck" one is streamcues' own note of a cue that lost, not a run)
    runs = [r for r in runs if isinstance(r, dict) and _when(r) and not r.get("deck")]
    with oneflight.edits(dir):
        data = load(dir)
        songs, last = data.setdefault("songs", {}), float(data.get("run") or 0)
        if not last or (runs and all(_when(r) > last for r in runs)):  # (the first time, or runs went by unread)
            data["since"] = _when(runs[0]) if runs else float(data.get("since") or time.time())
        waits, state = cueedit.pending(dir), _state(dir)
        for run in runs:
            t = _when(run)
            if t <= last:
                continue
            pads = {}
            for c in run.get("changes") or []:
                if isinstance(c, dict) and c.get("rel") and c.get("key") and c.get("place"):
                    pads.setdefault((c["rel"], c["key"]), []).append(c)
            for (rel, k), rows in pads.items():
                own = [c for c in rows if c["place"].partition("@")[0] in ("mac", "page", "usbdb", "usbanlz")]
                c = (own or rows)[0]
                old, new = c.get("old"), c.get("new")
                if not isinstance(new, dict) or "ms" not in new:
                    continue  # (taken off: whose doing isn't known)
                rec = songs.get(rel, {}).get(k)
                if rec and _fits(rec, new["ms"], not own):
                    continue  # (the edit it's carrying, known already)
                if not rec and isinstance(old, dict) and abs(old.get("ms", -1e9) - new["ms"]) <= NEAR:
                    continue  # (a name or a colour: the cue is older)
                if rec and (rec[0] >= t or k in cueedit.changed(waits.get(rel) or {})):
                    continue  # (your edit since that run, or one no run has taken yet: that's the last change)
                # (every other library was given it, so it was made in rekordbox on this Mac, which had your change
                # before; else a deck may have had it since long before that one)
                here = rec and _places(state, rel) - {c["place"] for c in rows} - {"page"} == {"mac"}
                songs.setdefault(rel, {})[k] = [rec[1] if here else 0.0, t, new["ms"], not own, *_look(new)]
            data["run"] = t
        if not data.get("run"):
            data["run"] = float(data["since"])
        _save(dir, data)
    _read[dir] = key


def when(dir, rel):
    """fn(pad, cue): (from, to), the times your last change of that pad was made between, for the cue it has now."""
    data = load(dir)
    mine = (data.get("songs") or {}).get(rel) or {}
    many, same = len(_places(_state(dir), rel)) > 1, looks(dir, rel)

    def at(k, cue):
        rec = mine.get(k)
        if rec and _fits(rec, cue["ms"]):  # (named or coloured in an app since: no run says when)
            return rec[0], rec[1] if len(rec) < 6 or same(k, cue, *rec[4:6]) else time.time()
        if rec or not many or not data.get("since"):
            return 0.0, time.time()
        return 0.0, float(data["since"])
    return at


def off(dir, rel):
    """fn(pad, ms): when you took the cue off that pad yourself (a loop: the one at ms), 0.0 when you didn't."""
    mine = (load(dir).get("songs") or {}).get(rel) or {}
    gone = {k: r[0] for k, r in mine.items() if r[2] is None and r[0] == r[1]}

    def at(k, ms):
        if not k.startswith("mem:"):
            return gone.get(k, 0.0)
        return max([t for g, t in gone.items() if g.startswith("mem:") and abs(int(g[4:]) - ms) <= NEAR], default=0.0)
    return at
