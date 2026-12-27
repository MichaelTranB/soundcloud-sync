"""The Cue Editor tab: hot cues A-H you set, move, rename, colour, insert and take out by hand, kept until the next
cues.py run takes them to every library (rekordbox on this Mac, the USB's library and analysis files, Engine on the
USB, Serato's tags on the USB's copy). Standard library only (app.py and cues.py use it).

Pads are a list of 8 (A-H), each a cue {"ms", "name"?, "color"?} on rekordbox's clock, or None. Inserting puts the
new cue on a pad and moves the cues from there down one letter, as far as the first empty pad, each keeping its exact
time, name and colour; with all 8 full there is nowhere to go, so nothing is added (Michael, Dec 14: delete or move
one first). Taking one out closes the gap: the cues after it move up a letter, as far as the next empty pad. A cue can
also move to another letter, the ones between moving over one (Michael, Dec 14: "move it to A, and then everything
else gets bumped ... If I delete one, everything gets auto ... set to the correct letter").

The edits wait in DIR/cue-edits.json, one per song: {rel: {"base": what the page started from, "cues": what you
want, "t": when}}. A newer edit of the same song keeps the first base, so cues.py sees every slot you changed, and
goes onto the waiting one: only the slots it changes are its own, the rest keep what the waiting edit does to them."""
import fcntl, json, os, threading, time

import cues
import oneflight

LETTERS = cues.LETTERS
EDITS = "cue-edits.json"
KEEP_DAYS = 30  # an edit still waiting for a library (a cue taken out, the USB not in) is let go after this


# ---- colours -----------------------------------------------------------------------------------------------------

def menu():
    """rekordbox's 16 hot cue colours, in its menu's order: [{"code", "color"}]."""
    return [{"code": c, "color": cues.HOT[c]} for c in cues.MENU]


def color(code):
    """The colour of a rekordbox colour code, or None when it isn't one of the menu's."""
    try:
        code = int(code)
    except (TypeError, ValueError):
        return None
    return cues.HOT[code] if code in cues.MENU else None


def code(hex_color):
    """rekordbox's menu code closest to a colour (None for none)."""
    return cues.code({"color": hex_color}) if hex_color else None


# ---- pads --------------------------------------------------------------------------------------------------------

def pads_of(truth):
    """A song's shared cues ({key: cue}) as its 8 pads."""
    return [cues.clean(truth.get(f"hot:{x}")) for x in LETTERS]


def keys_of(pads, extra=None):
    """8 pads (and any memory cues) as {key: cue}, every pad's key there (None: empty)."""
    out = {f"hot:{x}": cues.clean(c) for x, c in zip(LETTERS, pads)}
    for c in extra or []:
        out[f"mem:{int(c['ms'])}"] = cues.clean(c)
    return out


class Full(ValueError):
    """All 8 pads are full: delete or move one first."""


def insert(pads, i, cue, before=True):
    """The new cue on pad i (before) or the pad after it (after); the cues from there move down one letter, as far
    as the first empty pad. Raises Full when no empty pad is left from there on (nothing is ever pushed off H)."""
    pads = list(pads) + [None] * (8 - len(pads))
    at = i if before else i + 1
    gap = next((j for j in range(at, 8) if pads[j] is None), None) if 0 <= at < 8 else None
    if gap is None:
        raise Full("All 8 pads are full: delete or move one first.")
    for j in range(gap, at, -1):
        pads[j] = pads[j - 1]
    pads[at] = cue
    return pads


def delete(pads, i, close=True):
    """Pad i emptied, and the cues after it move up one letter, as far as the next empty pad (close=False: left
    empty)."""
    pads = list(pads)
    pads[i] = None
    if close:
        for j in range(i, 7):
            if pads[j + 1] is None:
                break
            pads[j], pads[j + 1] = pads[j + 1], None
    return pads


def move(pads, i, j):
    """The cue on pad i goes to pad j; the cues between move over one letter toward i, each keeping its time, name
    and colour."""
    pads = list(pads) + [None] * (8 - len(pads))
    if i == j or not (0 <= i < 8 and 0 <= j < 8) or pads[i] is None:
        return pads
    cue = pads.pop(i)
    pads.insert(j, cue)
    return pads


# ---- the beat grid -----------------------------------------------------------------------------------------------

def grid(g, shift=0.0):
    """A song's grid (dj-tempo.json's "grid") on the player's clock (rekordbox's, less shift):
    {"bpm", "t0": the first beat at or after 0, "b0": its beat in the bar (1-4)}, or None."""
    import beats
    if not g or not g.get("bpm"):
        return None
    g = {"bar": 0, "lead": 0, **g, "secs": 60 * 4 / g["bpm"] + 1}
    got = beats.times(g, "rekordbox")
    if not got:
        return None
    t, b = got[0]
    t -= shift
    while t < 0:
        t, b = t + 60 / g["bpm"], b % 4 + 1
    return {"bpm": g["bpm"], "t0": round(t, 4), "b0": b}


def snap(s, gr):
    """A time (seconds) moved to the nearest beat of the grid; as it was when there's no grid."""
    if not gr:
        return round(max(s, 0.0), 3)
    p = 60 / gr["bpm"]
    k = max(round((s - gr["t0"]) / p), 0)  # (t0 is the first beat at or after 0)
    return round(gr["t0"] + k * p, 4)


def bar(n, gr):
    """Where bar n's first beat (n.1) is, counting the first downbeat as bar 1; None without a grid."""
    if not gr or n < 1:
        return None
    p = 60 / gr["bpm"]
    first = gr["t0"] + ((1 - gr["b0"]) % 4) * p
    return round(first + (int(n) - 1) * 4 * p, 4)


def quantize(base, want, gr, shift=0.0, kept=()):
    """Every cue you set or moved (its time not what it was in base) on the nearest beat. Times are rekordbox's
    milliseconds; gr is on the player's clock (rekordbox's less shift). kept: the times the page sent as they were
    (a cue loaded, renamed or brought back by Undo): never moved, so an undone delete comes back exactly."""
    out = {}
    was = {c["ms"] for c in base.values() if c} | set(kept)
    for k, c in want.items():
        if c and c["ms"] not in was:
            c = {**c, "ms": int(round((snap(c["ms"] / 1000 - shift, gr) + shift) * 1000))}
        out[k] = c
    return out


# ---- the waiting edits -------------------------------------------------------------------------------------------

def _lock(dir):
    f = open(os.path.join(dir, ".cue-edits.lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _read(dir):
    try:
        with open(os.path.join(dir, EDITS)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(dir, data):
    tmp = os.path.join(dir, EDITS + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(dir, EDITS))


def queue(dir, rel, base, want, when=None):
    """Your edit of one song's pads ({key: cue or None}, rekordbox's clock), kept until a cues.py run takes it.
    when: when the edit was really made (a phone's, made offline a while ago; or a function, slot by slot): the slots
    it changes keep that time, so a deck's change made after it still wins (else now)."""
    with oneflight.edits(dir), _lock(dir):  # (its version goes up with it: an older tab's save is turned away)
        data = _read(dir)
        old = data.get(rel) or {}
        first = dict(old.get("base") or {})
        # a memory cue the waiting edit itself added: its base stays None, never the edit's own cue, or the cue
        # would look unchanged and be lost (one added in a library since keeps the base it has now)
        added = set(old.get("cues") or {}) - set(first) if isinstance(old.get("base"), dict) else set()
        held = set(changed(old)) if old else set()
        for k, v in base.items():
            first.setdefault(k, None if k in added and k.startswith("mem:") else v)
        # the slots this save leaves as it found them keep what the waiting edit already does to them: a screen that
        # saved on a copy without another screen's cue (a merged save, the phone) never takes it out by not having it
        mine = {k for k in set(want) | set(base) if cues.clean(want.get(k)) != cues.clean(base.get(k))}
        # a slot only this save changes starts from what this save found there, not from the waiting edit's copy of it:
        # that one may have been made after this one, with this very cue already on it, and landed first (it would
        # look unchanged, and be lost)
        for k in mine - held if old else ():
            first[k] = base.get(k)
        if old:
            was, want = old.get("cues") or {}, dict(want)
            for k in held - mine:
                if k in was or not k.startswith("mem:"):
                    want[k] = was.get(k)
                else:
                    want.pop(k, None)
        # a waiting edit a run already carried part of the way: its slots go again even when you put them back
        # (Undo), so a library that took it gets yours back
        touch = set(old.get("touch") or []) | (set(changed(old)) if old.get("tried") else set())
        now, times = time.time(), dict(old.get("times") or {})
        # each slot keeps the time of its own last edit: changing one pad never makes an older edit of another look
        # newer than a cue changed on a deck in between (cues.pad_apply goes by it)
        for k in held - mine if old.get("t") else ():
            times.setdefault(k, old["t"])
        for k in mine:
            if t := when(k) if callable(when) else when:
                times[k] = min(float(t), now)
            else:
                times.pop(k, None)
        data[rel] = {"base": first, "cues": want, "t": now, **({"touch": sorted(touch)} if touch else {}),
                     **({"times": times} if times else {})}
        _write(dir, data)
        oneflight.bump(dir, "cue:" + rel)


def follow(dir, pairs):
    """A song whose file moved, was converted or swapped for another copy: its waiting edit goes along
    ([(new, old)], the first one for a name wins)."""
    with _lock(dir):
        data = _read(dir)
        changed = False
        for new, old in pairs:
            if old in data and new not in data:
                data[new] = data.pop(old)
                changed = True
        if changed:
            _write(dir, data)


def pending(dir):
    return _read(dir)


def waiting(dir):
    """The songs with an edit of yours still on its way to a deck: yours, whatever cues the decks have now."""
    return {r for r, e in _read(dir).items() if isinstance(e, dict) and changed(e)}


OPEN = "open-songs.json"  # {song: {"t": when the Cue Editor last used it, "ids": its last saves that landed}}
OPEN_SECS = 10 * 60
_open_lock = threading.Lock()


def _open(dir):
    try:
        with open(os.path.join(dir, OPEN)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def opened(dir, rel, id=""):
    """The Cue Editor loaded, saved or is being used on this song. id: a save that just landed, so a page that never
    got its answer can tell (landed()). Never raises: a note that can't be written only means nothing waits."""
    try:
        with _open_lock:
            now = time.time()
            data = {r: e for r, e in _open(dir).items()
                    if isinstance(e, dict) and now - e.get("t", 0) < KEEP_DAYS * 86400}
            ids = (data.get(rel) or {}).get("ids") or []
            data[rel] = {"t": now, **({"ids": k} if (k := (ids + [id] if id else ids)[-20:]) else {})}
            with open(os.path.join(dir, OPEN + ".tmp"), "w") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(os.path.join(dir, OPEN + ".tmp"), os.path.join(dir, OPEN))
    except (OSError, TypeError):
        pass


def is_open(dir, rel):
    """Whether a song was used in the Cue Editor in the last minutes. Anything that writes cues or a beat grid by itself
    (a redo, a repair, a deck import) asks here first, and leaves an open song for its next run."""
    e = _open(dir).get(rel)
    return isinstance(e, dict) and 0 <= time.time() - e.get("t", 0) < OPEN_SECS


def landed(dir, rel):
    """The ids of the song's last saves that went in."""
    e = _open(dir).get(rel)
    return list(e.get("ids") or []) if isinstance(e, dict) else []


def take(dir, done, tried=None, settled=None):
    """cues.py: the edits it carried everywhere ({rel: the "t" it read}) let go; a newer one of the song stays.
    So do edits older than KEEP_DAYS, whatever is left of them. tried ({rel: "t"}): the ones it worked on and
    keeps, marked so a newer edit of the song (Undo) still reaches what this one reached. settled ({rel: ("t",
    {key})}): slots of an edit that stays that are done with all the same (lost to a newer deck cue, kept in the
    run's history for Undo): they leave it, so a later run never puts them over the newer cue. Returns the carried
    ones."""
    with _lock(dir):
        data = _read(dir)
        now, marked = time.time(), False
        for r, (t, keys) in (settled or {}).items():
            e = data.get(r)
            if not e or e.get("t") != t or (r in done and done[r] == t):
                continue
            base, want = dict(e.get("base") or {}), dict(e.get("cues") or {})
            for k in keys:  # (out of both: a later edit of the slot is measured from what the page shows then, the
                base.pop(k, None)  # newer deck cue, never this edit's stale start, Codex)
                want.pop(k, None)
            e["base"], e["cues"] = base, want
            if e.get("touch"):
                e["touch"] = [k for k in e["touch"] if k not in keys]
                if not e["touch"]:
                    e.pop("touch")
            if e.get("times"):
                e["times"] = {k: v for k, v in e["times"].items() if k not in keys}
                if not e["times"]:
                    e.pop("times")
            marked = True
        for r, t in (tried or {}).items():
            e = data.get(r)
            if e and e.get("t") == t and not (r in done and done[r] == t) and not e.get("tried"):
                e["tried"] = marked = True
        left = {r: e for r, e in data.items()
                if not (r in done and e.get("t") == done[r]) and now - e.get("t", now) < KEEP_DAYS * 86400}
        if left != data or marked:
            _write(dir, left)
        return {r: e for r, e in data.items() if r in done and e.get("t") == done[r]}


def got(dir, reached):
    """Cues not kept in step: the places each waiting edit reached this run ({rel: (its "t", {place})}), so it goes to
    the others (a USB plugged in later) and not twice to these."""
    if not any(names for _, names in reached.values()):
        return
    with _lock(dir):
        data = _read(dir)
        hit = False
        for rel, (t, names) in reached.items():
            e = data.get(rel)
            if e and e.get("t") == t and names - set(e.get("got") or []):
                e["got"] = sorted(set(e.get("got") or []) | names)
                hit = True
        if hit:
            _write(dir, data)


def view(dir, rel, truth):
    """One song's cues as the page shows them: the shared ones with your waiting edit in."""
    e = _read(dir).get(rel)
    out = {k: v for k, v in (truth or {}).items() if v}
    if e:
        for k, v in changed(e).items():  # (an undo of an edit some places already have: touch, still to go)
            if v:
                out[k] = v
            else:
                out.pop(k, None)
    return out


def changed(edit):
    """The slots an edit changes: {key: cue, or None to take it out}."""
    base, want, touch = edit.get("base") or {}, edit.get("cues") or {}, set(edit.get("touch") or [])
    return {k: cues.clean(want.get(k)) for k in set(base) | set(want) | touch
            if k in touch or cues.clean(want.get(k)) != cues.clean(base.get(k))}
