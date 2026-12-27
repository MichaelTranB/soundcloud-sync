"""Auto cues that don't sit on the bar they're named for, put right: "Drop 1 (17.1)" on bar 17 of the grid the Cue
Editor shows. Only when it's run by hand, never by itself, with the private Python, in The Crate's folder:

    cd ~/soundcloud-sync
    P=~/.local/share/crate-dj/python/bin/python3
    $P cuebars.py plan --set-list --frozen <copy>     # what it would do; writes nothing
    $P cuebars.py go --set-list --frozen <copy>       # rekordbox and Engine DJ closed, the USB in
    $P cuebars.py go --rest --frozen <copy>           # every other song, a run of its own
    $P cuebars.py undo --run "<the time go printed>"

--set-list: the newest SoundCloud import. --frozen: a copy of rekordbox's library (master.db, share, grid-edits.json)
from before you started working in it. go keeps a copy of The Crate's own three files first (each library is backed up
as on every sync) and is one run: undo takes all of it back, each cue only where it's still as go left it, and after a
run that was cut short too. A song with anything of yours is left whole (KEPT): a cue or grid you set, an edit on its
way, any cue or beat grid in rekordbox that isn't as in the frozen copy, a beat grid on the USB that isn't the one
shown. All of that is read again just before the write (Fit). Cues only go to another beat where the music agrees
(way, NUDGE)."""
import argparse
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time

import cueedit
import gridedit
import smartedit

ON = 0.15  # (of a beat: a cue this near its line is on it; the ones on their bars are within 0.03 of it)
NUDGE = 0.25  # (of a beat: cues all off by the same bit go onto their lines up to here; further off, the grid may be
#               what's wrong)
BASS = 4.0  # (dB: the bass comes in where it gets this much louder)
HEARD = {}  # ({a song's file and its Drops: what bass() heard}: a run asks more than once)
LEAD = (".mp3", ".m4a")  # (the page's player starts these later than rekordbox does: app.pad_shift)


def zero(rel, song, tempo):
    """Where the page's player starts the song, in seconds on rekordbox's clock (app.pad_shift)."""
    if os.path.splitext(rel)[1].lower() not in LEAD:
        return 0.0
    lead = song.get("lead")
    if lead is None:
        lead = ((tempo.get(rel) or {}).get("grid") or {}).get("lead")
    return float(lead or 0)


def shown(rel, song, tempo, grids):
    """The grid the Cue Editor shows (app.song_grid), on rekordbox's clock: {"bar": a bar in seconds, "down": its
    first downbeat, bar 1 (as the decks and smartedit.first count), "edge": True where the page counts one bar less,
    as its player starts an MP3 a moment later than that downbeat (cueeditor.js firstDown), "set": True for one you
    set}, or None without one."""
    z, e = zero(rel, song, tempo), grids.get(rel)
    yours = isinstance(e, dict) and bool(e.get("bpm"))
    if yours:
        g = gridedit.page(e, z)
    else:
        g = (tempo.get(rel) or {}).get("grid")
        g = cueedit.grid(g, z) if g else None
    if not g or not 20 <= float(g["bpm"]) <= 400:
        return None
    beat = 60.0 / g["bpm"]
    down = g["t0"] + (1 - g["b0"]) % 4 * beat + z
    while down - 4 * beat >= -0.02:
        down -= 4 * beat
    return {"bar": round(4 * beat, 6), "down": round(down, 4), "edge": down < z - 0.02, "set": yours}


def number(song, p):
    """The beat a point's name says it's on, counted from 0 (17.1: 64). The start's is bar 1."""
    if p.get("label") == "Start":
        return 0
    bar, beat = smartedit.bar(song, p["s"]).split(".")
    return (int(bar) - 1) * 4 + int(beat) - 1


def phrases(dat):
    """When each of rekordbox's phrases starts, in seconds on its clock (dat: the song's .DAT file; [] without any)."""
    import smartcues
    try:
        return [t for t, _ in smartcues.pssi_parts(os.path.splitext(dat)[0] + ".EXT", smartcues.rb_grid(dat))[0]]
    except Exception:  # (not analysed, or not readable now: which way isn't known then)
        return []


def bass(path, song, beat):
    """How much louder the bass gets (dB, two beats against the two before) at each Drop of a song and 2 and 4 beats
    around it: {the point's place in the list: {-4: .., -2: .., 0: .., 2: .., 4: ..}}. {} when it can't be heard."""
    drops = {i: p["s"] for i, p in enumerate(song["points"]) if str(p.get("label") or "").startswith("Drop")}
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = path, st.st_size, st.st_mtime, beat, tuple(drops.items())
    if drops and key not in HEARD:
        HEARD[key] = _bass(path, song, beat, drops)
    return HEARD.get(key) or {}


def _bass(path, song, beat, drops):
    try:
        import numpy as np
        import beats
        lead = beats.lead(path) if song.get("lead") is None else float(song["lead"])
        low = beats.slices(beats.decode(path))[:, 2]
    except Exception:  # (not there, or not readable now)
        return {}
    at = lambda t: min(len(low), max(0, round((t - lead - beats.LATE) * beats.PER)))  # noqa: E731

    def level(a, b):
        got = low[at(a):at(b)]
        return 20 * float(np.log10((np.sqrt(np.mean(got ** 2)) if len(got) else 0) + 1e-5))

    return {i: {d: round(level(s + d * beat, s + (d + 2) * beat) - level(s + (d - 2) * beat, s + d * beat), 1)
                for d in (-4, -2, 0, 2, 4)} for i, s in drops.items()}


def way(song, grid, starts, heard=lambda: {}):
    """Which way cues half a bar off their lines go, in beats: 2 or -2, or 0 where it isn't sure. Two things have a
    say: where rekordbox's phrases start (starts), and where the bass comes in at the Drops (heard(): bass()). At
    least two cues have to say the same way, the bass at one of them or more, and not one cue another way or that
    it's right where it is. The song's start says nothing: it is where the count began."""
    beat, says = grid["bar"] / 4, {}
    for i, p in enumerate(song["points"]):
        at = [d for d in (-2, 0, 2) if any(abs(p["s"] + d * beat - t) < 0.3 * beat for t in starts)]
        if p.get("label") != "Start" and len(at) == 1:
            says[i] = at[0]
    if len(set(says.values())) != 1 or 0 in says.values():
        return 0.0  # (the sound isn't read for nothing)
    d, sure = next(iter(says.values())), False
    for i, step in heard().items():
        if any(db >= BASS and db > step[d] - 3 for at, db in step.items() if at != d):
            return 0.0  # (it comes in elsewhere too, about as much)
        if step[d] >= BASS:
            says[i], sure = d, True
    return float(d) if sure and len(says) > 1 else 0.0


def fit(song, grid, late=lambda: 0.0, far=False):
    """(What was wrong, the song's record with every auto cue on the bar its name says, or None when nothing is to be
    done, how far it moved in beats). late(): the way "early" cues go (way()). far: "offset" cues go to their lines
    however far off they are (onto()). What was wrong: "" (nothing), "early" (half a bar off the line, counted from
    rekordbox's first phrase: two beats later or earlier, as late() says), "heard" (its bars were heard off the grid:
    the cues stay on the music and get the number the grid has there), "tempo" (the same, the grid has another tempo),
    "offset" (all off by the same bit, NUDGE at most: onto their lines), "number" (on a line, counted from another bar
    1), or why it's left: "mixed", "before" (a part before the grid's bar 1), "start" (its "1.1 Bars" would be on
    another bar), "edge" (shown())."""
    pts, beat = song["points"], grid["bar"] / 4
    if not pts or float(song.get("bar") or 0) <= 0 or song.get("heard") and counted(song, grid):
        return "", None, 0  # ("heard": they stay between its lines)
    at = [(p["s"] - grid["down"]) / beat for p in pts]
    off = [x - number(song, p) for x, p in zip(at, pts)]
    if all(abs(d) <= ON for d in off):
        return "", None, 0
    if grid.get("edge"):
        return "edge", None, 0
    line = [(d + 2) % 4 - 2 for d in off]  # (from the nearest beat that is its beat in the bar)
    early = all(abs(abs(e) - 2) <= ON or song.get("gridoff") and abs(abs(e) - 2) < 0.5 for e in line)
    spread, move, onto = max(off) - min(off), 0.0, False
    if spread > ON:
        drift = abs(grid["bar"] / float(song["bar"]) - 1) * (max(at) - min(at))
        if drift < spread / 2:
            return "mixed", None, 0
        why = "tempo"
    elif early and song.get("early") in (None, "music"):
        why, move, onto = "early", late(), not song.get("gridoff")
        if not move:
            return "mixed", None, 0  # (the music doesn't say which way)
    elif song.get("gridoff"):
        why = "heard"
    elif all(abs(e) <= ON for e in line):
        why = "number"
    elif early:
        return "mixed", None, 0
    else:
        why, move, onto = "offset", -sum(line) / len(line), True
        if abs(move) > NUDGE and not far:
            return "mixed", None, 0  # (as likely the grid that's off as the cues)
    to = [x + move for x in at]
    if why == "early":  # (the song's start goes onto bar 1, whichever way that is)
        to = [x - 2 * move if p["label"] == "Start" and abs(x - 2 * move) < 0.5 else x for x, p in zip(to, pts)]
    if onto:
        to = [round(x) for x in to]
    parts = [(x, p["label"] == "Start") for x, p in zip(to, pts)]
    if any(x < -0.5 for x, start in parts if not start):
        return "before", None, 0
    if (onto or why == "number") and any(abs(x) > ON for x, start in parts if start):  # ("1.1 Bars" on another bar)
        return "start", None, 0
    new = named(song, grid, move, not onto and why != "number")
    if why == "early":
        new["early"] = "yours"  # (on the grid's bars now: smartcues.same_one)
    for p, x in zip(new["points"], to):
        if onto or why == "early" and p["label"] == "Start":
            p["s"] = round(grid["down"] + x * beat, 3)
    return why, new, round(move, 2)


def counted(song, grid):
    """Are a song's names counted from this grid already?"""
    return abs(smartedit.first(song) - grid["down"]) < 0.002 and abs(float(song["bar"]) - grid["bar"]) < 0.00001


def named(song, grid, move=0.0, heard=True):
    """The song's record with its cues named after the grid's bars, all of them move beats later. heard: they're on
    bars of their own, off the grid's: those are kept for the rule on 8 bars (smartcues.ruled)."""
    new, by = json.loads(json.dumps(song)), move * grid["bar"] / 4
    for p, was in zip(new["points"], song["points"]):
        if smartedit.on_deck(song):  # (every name it may have there by the old count)
            p["was"] = smartedit.gone_names(song, was)
        if by:
            p["s"] = round(p["s"] + by, 3)
    if heard:
        at, size = song.get("heard") or (smartedit.first(song), song["bar"])
        new["heard"] = [round(at + by, 4), size]
    else:
        new.pop("heard", None)
    new.update(down=grid["down"], bar=grid["bar"])
    if smartedit.on_deck(song):
        new["rev"] = new["moved"] = int(song.get("rev") or 0) + 1  # (The Crate's move, not one of yours: smartedit.his)
    return new


def onto(rel, song, tempo, grids, starts=None, path=""):
    """A song just worked out (smartcues.find), or not on a deck yet when its grid moved (cues.smart_start): on the
    bars of the grid shown and named after them. Bars heard in the sound (gridoff) stay where they were heard, and so
    does what fit() leaves: those get the names alone. Onto a grid you set they go however far off they are (NUDGE).
    starts(): when rekordbox's phrases start, path: the song's file, for its bass (way()); without them cues half a
    bar off stay too (your own cues in the song are there: smartcues.by_yours)."""
    grid = shown(rel, song, tempo, grids) if song.get("points") else None
    late = lambda: way(song, grid, starts() if starts else (), lambda: bass(path, song, grid["bar"] / 4))  # noqa: E731
    why, new, _ = fit(song, grid, late, far=grid["set"]) if grid else ("", None, 0)
    if why and (new is None or song.get("gridoff")):
        new = None if counted(song, grid) else named(song, grid)
    return new or song


def off(song, grid):
    """How many of a song's auto cues have a name that isn't the bar they're on."""
    beat = grid["bar"] / 4
    return sum(abs((p["s"] - grid["down"]) / beat - number(song, p)) > ON for p in song["points"])


def why_grid(why, song, grid):
    """For a song whose cues stay on the music, what is odd about the grid shown ("" for the others)."""
    if why == "tempo":
        has, was = 240 / grid["bar"], 240 / float(song["bar"])
        what = next((w for k, w in ((0.5, "half the speed"), (2, "twice the speed"), (1, "a slow drift"))
                     if abs(has / was / k - 1) < 0.005), "another tempo")
        return f"{what}: the grid says {has:.2f} BPM, the music was heard at {was:.2f}"
    if why != "heard":
        return ""
    beat = grid["bar"] / 4
    x = ((song.get("heard") or [smartedit.first(song)])[0] - grid["down"]) / beat
    ms, bars = round((x - round(x)) * beat * 1000), round(x) % 4
    said = []
    if abs(ms) > ON * beat * 1000:
        said.append(f"the beat was heard {abs(ms)} ms {'after' if ms > 0 else 'before'} the grid's")
    if bars:
        said.append(f"bars were heard starting {bars} beat{'s' * (bars != 1)} later" if bars < 3 else
                    "bars were heard starting 1 beat earlier")
    return ", ".join(said) or "bars were heard off the grid"


def _load(path, empty):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, type(empty)) else empty
    except (OSError, ValueError):
        return empty


def set_list(dir):
    """The newest SoundCloud import's songs, in its order."""
    import cues
    got = _load(os.path.join(dir, "sc-imports.json"), {}).get("imports") or [{}]
    return [cues.nfc(t.get("rel") or "") for t in max(got, key=lambda i: i.get("added") or 0).get("tracks") or []]


def beats_of(path):
    """rekordbox's own beat grid in an analysis file, as its bytes (b"" without one, None when it can't be read)."""
    import rekordbox_usb
    try:
        with open(path, "rb") as f:
            return rekordbox_usb.part(f.read(), b"PQTZ")
    except FileNotFoundError:
        return b""
    except Exception:
        return None


def on_usb(places, dir, usb, rels, tempo):
    """{song: the beat grids your USB has for it itself, (bpm, ms) each, None for one whose tempo changes or that can't
    be read}: rekordbox's there, and Engine DJ's where you moved it on a deck. None when Engine's can't be read."""
    import cues
    out, bad = {}, []
    have = next((p.have for p in places if p.kind == "usbanlz"), {})
    for rel in rels:
        for dat in ((have.get(rel) or {}).get("files") or [])[:1]:
            try:
                with open(dat, "rb") as f:
                    out[rel] = [gridedit.pqtz_of(f.read())]
            except Exception:
                out[rel] = [None]
    if usb and any(p.kind == "engine" for p in places):
        eng = gridedit.engine_place({"usb": usb, "backups": os.path.join(dir, "dj-backups"), "label": cues.LABEL},
                                    {r: {"rel": r, "own_grid": (tempo.get(r) or {}).get("grid")} for r in rels}, bad,
                                    cues.CLOCK)
        for rel in eng.moved if eng else ():
            out.setdefault(rel, []).append(eng.have[rel][:2])
    return None if bad else out


def differs(there, now):
    """How a beat grid on the USB isn't the one shown, in a few words ("" when it is)."""
    if gridedit.same(there, now):
        return ""
    if not there:
        return "its tempo changes along the song on the USB"
    if abs(there[0] - now[0]) > 0.005:
        return f"{there[0]:.2f} BPM on the USB, {now[0]:.2f} here"
    bar = 240000.0 / now[0]
    ms = (there[1] - now[1] + bar / 2) % bar - bar / 2
    return f"{abs(ms):.0f} ms {'later' if ms > 0 else 'earlier'} on the USB"


class Frozen:
    """rekordbox's cues and beat grids as in a copy kept earlier. The copy itself is never opened as a database: that
    is done on another copy of it."""

    def __init__(self, at, src, rels):
        import cues
        self.at = at
        for f in ("master.db", "share", "grid-edits.json"):
            if not os.path.exists(os.path.join(at, f)):
                raise ValueError(f"The frozen copy has no {f}.")
        self.edits = _load(os.path.join(at, "grid-edits.json"), {})
        with tempfile.TemporaryDirectory() as tmp:
            for f in ("master.db", "master.db-wal", "master.db-shm"):
                if os.path.exists(os.path.join(at, f)):
                    shutil.copy2(os.path.join(at, f), tmp)
            db = cues.mac_open(os.path.join(tmp, "master.db"))
            try:
                self.songs = cues.mac_read(db, src, rels)
            finally:
                db.close()

    def same(self, rel, now, dat, edit):
        """True when the song's cues and beat grid are just as then. now: its row in rekordbox (cues.mac_read), dat:
        its analysis file, edit: your grid of it in The Crate."""
        was = self.songs.get(rel)
        if edit != self.edits.get(rel) or (was is None) != (now is None):
            return False
        if was is None:
            return True
        old = beats_of(os.path.join(self.at, "share", was["anlz"].lstrip("/"))) if was["anlz"] else b""
        new = beats_of(dat) if dat else b""
        return was["cues"] == now["cues"] and old is not None and old == new


KEPT = {"yours": "you changed its cues", "own": "it has a cue you set", "waiting": "an edit or a redo is on its way",
        "rekordbox": "its cues or grid changed since the frozen copy", "apart": "a library has its cues another way",
        "away": "a library with it can't be read or written now", "asks": "a cue of yours is waiting for your Go",
        "mixed": "its cues are off by different amounts, or the music doesn't say which way they go",
        "grids": "the USB has another beat grid for it than the Cue Editor shows",
        "before": "a cue sits before the first full bar", "start": "its 1.1 Bars would be on another bar",
        "edge": "the Cue Editor counts its first bar another way"}


class Fit:
    """The songs to put right, worked out inside a sync on what every library holds that minute (cues.sync: mend's
    "fit"). fits: {rel: what was wrong}, moved: {rel: how far its cues go, in beats}, kept: {rel: why it's left (KEPT)},
    odd: {rel: what's odd about its grid}, before and after: {rel: how many of its cues have a name that isn't their
    bar}, fine: songs right already, grids: {rel: how its beat grid on the USB isn't the one shown} (right
    ones too: none of them is touched). usb: where your main USB is ("" when it isn't in)."""

    def __init__(self, dir, src, frozen, skip=(), usb=""):
        self.dir, self.src, self.frozen, self.skip, self.usb = dir, src, frozen, set(skip), usb
        self.fits, self.kept, self.odd, self.before, self.after, self.fine = {}, {}, {}, {}, {}, 0
        self.moved, self.grids = {}, {}

    def __call__(self, songs, places, state, busy, more, blind, rels):
        import cues
        tempo, grids = _load(os.path.join(self.dir, "dj-tempo.json"), {}), gridedit.load(self.dir)
        mac, twins, out = next((p for p in places if p.kind == "mac"), None), cues.smart_copies(songs), {}
        his = {*_load(os.path.join(self.dir, "smart-cues.json"), {}).get("yours", ()),
               *getattr(getattr(cues, "YOURS", None), "his", ())}  # (songs you changed in rekordbox: yours, whole)
        dats, stuck = cues.analyses(mac), mac is None or not cues.DRY and any(not p.writable for p in places)
        there = on_usb(places, self.dir, self.usb, rels, tempo)
        for rel in rels:
            song, truth = songs.get(rel), (state["tracks"].get(rel) or {}).get("truth") or {}
            if not isinstance(song, dict) or not song.get("points") or not truth or not smartedit.on_deck(song):
                continue
            grid = shown(rel, song, tempo, grids)
            late = lambda: way(song, grid, phrases(dats.get(rel) or ""),  # noqa: B023,E731 (asked at once)
                               lambda: bass(os.path.join(self.src, rel), song, grid["bar"] / 4))  # noqa: B023
            now = grid and (240 / grid["bar"], grid["down"] * 1000)
            other = next(filter(None, (differs(g, now) for g in (there or {}).get(rel) or ())), "") if grid else ""
            if other:
                self.grids[rel] = other
            why, new, move = fit(song, grid, late) if grid else ("", None, 0)
            if not why:
                self.fine += bool(grid)
                continue
            odd = why_grid(fit(song, {**grid, "edge": False})[0], song, grid)
            if odd:
                self.odd[rel] = odd
            self.before[rel] = off(song, grid)
            left = "grids" if other else why if new is None else "yours" if rel in his else \
                "away" if stuck or there is None or blind(rel) else \
                mine(rel, song, places, state, truth, busy, more(rel), twins(rel)) or \
                (None if self.frozen.same(rel, mac.have.get(rel), dats.get(rel), grids.get(rel)) else "rekordbox") or \
                ("asks" if rel in self.skip else None)
            if left:
                self.kept[rel] = left
            else:
                self.fits[rel], self.moved[rel], self.after[rel], out[rel] = why, move, off(new, grid), new
        return out


def mine(rel, song, places, state, truth, busy, more, twins):
    """Why a song is left as it is (KEPT): anything of yours in it, anywhere. None: nothing."""
    import cues
    if rel in busy or smartedit.due(song) or any(song.get(k) for k in ("again", "off", "old", "fill")):
        return "waiting"
    if song.get("touched") or any(smartedit.his(song, p) for p in smartedit.ids(song)):
        return "yours"
    if cues.smart_own(rel, song, places, truth, more, twins=twins, state=state):
        return "own"
    if cues.smart_lock(rel, song, places, truth, more) != set():
        return "yours"
    named = cues.smart_named(rel, places, truth)
    for kind, have in [("mac", truth)] + [(p.kind, p.cues(rel)) for p in places]:
        if have and cues.smart_fix(song, kind, rel, have, named if kind == "usbanlz" else None):
            return "apart"  # (not as its record says already: what else would move isn't known)
    return None


@contextlib.contextmanager
def _stick(dir, volumes):
    """Your main USB, held by its id, as in every run that writes on it (dj.cues_back). "" without it."""
    import usb_ask
    import usbroles
    name = usbroles.main_name(dir, volumes)
    at = os.path.join(volumes, name) if name and os.path.isdir(os.path.join(volumes, name)) else ""
    uid = usbroles.which(dir, at, volumes)[0] if at else ""
    with usbroles.pin(uid, "main" if uid else ""):
        yield at if at and usbroles.guard(dir, at, "Cues on their bars", volumes, role="main") and \
            usb_ask.ready(dir, at) else ""


def _tell(got, listed):
    """What a run did or would do, in a few lines."""
    num = {rel: i for i, rel in reversed(list(enumerate(listed, 1)))}
    said = lambda rels: " ".join(str(n) for n in sorted(num[r] for r in rels if r in num))  # noqa: E731
    if not got.usb:
        print("Your main USB isn't in or isn't ready: only this Mac was looked at, so the numbers can change with it.")
    print(f"Right already: {got.fine}. To put right: {len(got.fits)}. Left as they are: {len(got.kept)}.")
    print(f"Cues whose name isn't their bar, on the songs to put right: {sum(got.before[r] for r in got.fits)} now, "
          f"{sum(got.after.values())} after (those sit between two beats of the grid).")
    way_of = lambda r: got.fits[r] + (f", 2 beats {'later' if got.moved[r] > 0 else 'earlier'}"  # noqa: E731
                                      if got.fits[r] == "early" else "")
    for why in sorted({way_of(r) for r in got.fits}):
        rels = [r for r in got.fits if way_of(r) == why]
        print(f"  {why}: {len(rels)}" + (f" (set list {said(rels)})" if said(rels) else ""))
    for why in sorted(set(got.kept.values())):
        rels = [r for r, w in got.kept.items() if w == why]
        print(f"  left, {KEPT[why]}: {len(rels)}" + (f" (set list {said(rels)})" if said(rels) else ""))
    title = lambda r: (f"{num[r]}. " if r in num else "") + os.path.splitext(os.path.basename(r))[0]  # noqa: E731
    order = lambda rels: sorted(rels, key=lambda r: (num.get(r, len(num) + 1), r))  # noqa: E731
    odd = order(r for r in got.odd if r in num)
    if odd:
        print("Songs whose grid looks wrong (their cues stay on the music):")
    for r in odd:
        print(f"  {title(r)}: {got.odd[r]}")
    if got.grids:
        print("Songs with another beat grid on the USB than here (left alone till the two match):")
    for r in order(got.grids):
        print(f"  {title(r)}: {got.grids[r]}")


def run(dir, src, frozen, listed=None, rest=False, go=False, volumes="/Volumes", mac_db=None, is_open=None,
        deck_open=None):
    """plan and go. listed: the set list; rest: every other song. Returns (Fit, the run's time or None, problems)."""
    import cuemend
    import cues
    import decklock
    import dj
    import otherdj
    import safesync
    import usbroles
    is_open, o, listed = is_open or cues.running, dj.options(dir), list(listed or ())
    shut = lambda: not is_open() and not (deck_open or cuemend.engine_open)()  # noqa: E731
    if not o["cues"]:
        raise ValueError("Cues aren't kept in step in Options.")
    if go and not shut():
        raise ValueError("Close rekordbox and Engine DJ first.")
    rels, asked = cues.crate(cues.nfc(src).rstrip("/")), set(listed)
    rels = [r for r in rels if (r in asked) != rest]
    old, how = Frozen(frozen, src, rels), {"bars": o["smartBars"], "look": o["smartLook"]}
    with _stick(dir, volumes) as usb:
        if go and not usb:
            raise ValueError("Plug in your main USB first.")
        was = cues.LABEL, list(cues.OTHERS), cues.GUARD, cues.FOLLOW
        cues.LABEL = dj.label(dir, usb) if usb else ""
        cues.OTHERS[:], cues.GUARD, cues.FOLLOW = [k for k in otherdj.active(dir) if k in cues.OTHER], None, False
        lock = decklock.held(os.path.join(dir, ".dj.lock"), exclusive=True, what="Cues on their bars") if go else \
            contextlib.nullcontext()
        try:
            with lock:
                fit = Fit(dir, src, old, usb=usb)
                dry = cues.preview(dir, src, usb, rels=rels, mac_db=mac_db, is_open=is_open, smart=False,
                                   mend={"run": "bars", "fit": fit}, **how)
                asks = {f["rel"] for f in dry["yours"]} & set(fit.fits)
                for rel in asks:  # (a song with a cue the sync would ask you about: never decided here)
                    fit.fits.pop(rel), fit.after.pop(rel)
                    fit.kept[rel] = "asks"
                if not go or not fit.fits:
                    return fit, None, []
                if not shut() or not usbroles.allowed(dir, usb, volumes, "main"):
                    raise ValueError("rekordbox, Engine DJ or the USB changed meanwhile. Nothing was changed.")
                stamp = time.strftime("%Y%m%d-%H%M%S")
                at = os.path.join(dir, "dj-backups", "cue-bars-" + stamp)
                os.makedirs(at)
                for f in ("cues-state.json", "smart-cues.json", "cues-history.json"):  # (libraries: sync's own)
                    if os.path.exists(os.path.join(dir, f)):
                        shutil.copy2(os.path.join(dir, f), at)
                real = Fit(dir, src, old, skip=asks, usb=usb)
                cues.GUARD = safesync.Guard()  # (a cue of yours set this very minute waits, as in any sync)
                got = cues.sync(dir, src, usb, mac_db=mac_db, rels=sorted(fit.fits), is_open=is_open, smart=False,
                                mend={"run": "bars " + stamp, "fit": real}, **how)
                cues.GUARD = None
                still = cues.preview(dir, src, usb, rels=sorted(real.fits), mac_db=mac_db, is_open=is_open,
                                     smart=False, **how)["cues"] if real.fits else 0  # (what the next sync would do)
        finally:
            cues.LABEL, cues.OTHERS[:], cues.GUARD, cues.FOLLOW = was
    real.kept, real.fine, real.odd = {**fit.kept, **real.kept}, fit.fine, {**fit.odd, **real.odd}
    real.grids = {**fit.grids, **real.grids}
    mine = next((r for r in reversed(_load(os.path.join(dir, "cues-history.json"), []))
                 if (r.get("mend") or {}).get("run") == "bars " + stamp), None)
    bad = [x for x in got.get("problems") or () if any(w in x for w in cues.FAILS)]
    return real, mine and mine["time"], bad + ([f"the next sync would still change {still} cues"] if still else [])


def undo(dir, src, at=None, volumes="/Volumes", mac_db=None, is_open=None, deck_open=None):
    """Takes back a go (at: its time, default the last not taken back). One line."""
    import cuemend
    import cues
    import decklock
    import dj
    import otherdj
    runs = [r for r in _load(os.path.join(dir, "cues-history.json"), []) if not r.get("undone") and
            str((r.get("mend") or {}).get("run") or "").startswith("bars ") and at in (None, r.get("time"))]
    if not runs:
        return "Nothing to undo."
    is_open = is_open or cues.running
    if is_open() or (deck_open or cuemend.engine_open)():
        raise ValueError("Close rekordbox and Engine DJ first.")
    with _stick(dir, volumes) as usb:
        if not usb:
            raise ValueError("Plug in your main USB first.")
        was = cues.LABEL, list(cues.OTHERS), cues.GUARD, cues.FOLLOW
        cues.LABEL, cues.GUARD, cues.FOLLOW = dj.label(dir, usb), None, False
        cues.OTHERS[:] = [k for k in otherdj.active(dir) if k in cues.OTHER]
        try:
            with decklock.held(os.path.join(dir, ".dj.lock"), exclusive=True, what="Cues on their bars, undo"):
                said = _load(os.path.join(dir, cuemend.FILE), {}).get("undone")
                out = cues.undo(dir, src, usb, mac_db=mac_db, is_open=is_open, at=runs[-1]["time"])
                if _load(os.path.join(dir, cuemend.FILE), {}).get("undone") != said:  # (that line is Put them back's)
                    cuemend.note(dir, undone=said)
                return out
        finally:
            cues.LABEL, cues.OTHERS[:], cues.GUARD, cues.FOLLOW = was


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("do", choices=("plan", "go", "undo"))
    ap.add_argument("--set-list", action="store_true")
    ap.add_argument("--rest", action="store_true")
    ap.add_argument("--frozen", help="a copy of rekordbox's library from before you worked in it")
    ap.add_argument("--run", help="undo: the time go printed (default: the last go)")
    ap.add_argument("--dir", default=os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--src", default=os.path.expanduser("~/Music/SoundCloud Sync"))
    a = ap.parse_args(argv)
    volumes = os.environ.get("VOLUMES") or "/Volumes"
    if a.do != "undo" and (a.set_list == a.rest or not a.frozen):
        ap.error("say --set-list or --rest, and --frozen <copy>")
    import decklock
    try:
        if a.do == "undo":
            print(undo(a.dir, a.src, a.run, volumes))
            return 0
        listed = set_list(a.dir)
        got, at, bad = run(a.dir, a.src, a.frozen, listed, a.rest, a.do == "go", volumes)
    except decklock.Busy as e:
        print(f"Couldn't start: {e.why}")
        return 1
    except ValueError as e:
        print(e)
        return 1
    _tell(got, listed)
    for b in bad:
        print("PROBLEM: " + b[:300])
    if a.do == "go":
        print(f'Done. To take it back: cuebars.py undo --run "{at}"' if at else "Nothing was changed.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
