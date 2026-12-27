"""Names for the hot cues you set on a deck without one (Michael, Dec 24: "Engine OS just sets queue 1, 2, 3 ... when
I plug them in, the crate can read it, and then ideally put the bar numbers ... and try to add the names"). A deck
saves a cue as "Cue 1", which is no name. Here each gets the part of the song it marks and the bar it is on, as
rekordbox and the rest of The Crate count bars: "Build-up 1 (37.1)", the song's first downbeat "1.1 Bars".

Only the name is ever given: never a cue's time or colour, never a cue you named, a loop or a memory cue. A name you
take off again (Undo, the Cue Editor, rekordbox) stays off. cues.py's sync() calls this for each song and writes the
names everywhere the cue is; what was given is kept in cues-state.json's "labels":
{song: {"gave": {pad: [ms, name]}, "todo": [ms, ...], "leave": [ms, ...], "tries": n}}. Settings: "cueNames" (on by
default), "cueNamesAll" (the cues that had no name before this feature too)."""
import os, time

import numpy as np

import bartag, beats, cuelearn, cues, smartcues, smartedit

TRIES = 3  # runs on a song whose sound can't be read, before its cues stay as they are
RISE = 0.6  # dB: how much louder (or how much more bass) the bars after a build-up are


def counter(grid, lead=0.0):
    """where(s) -> (bar, beat) at s, seconds on rekordbox's clock. Bar 1 is the song's first downbeat, as rekordbox,
    smartedit.bar and the decks (engine.beat_blob) count; a song starting partway through a bar has a bar 0."""
    g = {"bar": 0, "lead": lead, **grid}
    g["secs"] = 8 * 60 / g["bpm"]
    first, k = beats.times(g)[0]
    low = -((1 - k) % 4)  # (the song's first beat, counted from the first downbeat)

    def where(s):
        n = max(low, round((s - first) * g["bpm"] / 60) + low)
        return n // 4 + 1, n % 4 + 1
    return where


def part_of(name, color=None):
    """The one part a cue you named marks, "Start", or None (a name that says none, or more than one)."""
    got = cuelearn.kinds(name, cuelearn.code(color))  # (the colour as rekordbox's code: a red "20.1" is a Drop)
    one = next(iter(got)) if len(got) == 1 else None
    return one if one == "Start" or one in cuelearn.PARTS else None


def turns(F, cuts, yours, st):
    """Where the music changes within the stretches longer than 16 bars, in 8-bar steps from your cue (yours: their
    bars): a long stretch is more than one part, and the one your cue starts is told from what follows it."""
    D, out = np.maximum(F[:, :3], F[:, :3].max(0) - 40), []
    for a, b in zip(cuts, cuts[1:] + [len(F)]):
        if b - a > 16:
            for t in range(a + 8 if a in yours else a + 8 + (b - a) % 8, b - 3, 8):
                d = np.abs(np.median(D[t:t + 4], 0) - np.median(D[t - 4:t], 0))
                if max(d[1] / st["bass"], d[0] / st["loud"], d[2] / st["high"]) >= 1:
                    out.append(t)
    return out


def rising(F, cuts, labs, sure=()):
    """The labels, with a "Drop" that goes up again within 8 bars called the build-up it is: the next one is louder,
    or has more bass. sure: the bars you named yourself, never changed."""
    labs, level = list(labs), lambda c: np.median(F[c:c + 8, :2], axis=0)
    for i, (c, d) in enumerate(zip(cuts, cuts[1:])):
        if labs[i] == labs[i + 1] == "Drop" and c not in sure and 4 <= d - c <= 9 and max(level(d) - level(c)) >= RISE:
            labs[i] = "Build-up"
    return labs


def names(got, cues, grid, lead=0.0, step=None, look=None, tpl=None):
    """{pad: its name} for the open cues. got: smartcues.analyse()'s; cues: {pad: (seconds on rekordbox's clock, name,
    colour, True when open for a name)}; grid: the song's (dj-tempo.json); step, look: the parts' settings and names
    (smartcues.learnt, smartedit); tpl: how a bar number is written (bartag), None for none."""
    F, at = got["F"], got["at"]
    where = counter(grid, lead)
    on = {k: where(c[0]) for k, c in cues.items()}
    part = {k: None if c[3] else part_of(c[1], c[2]) for k, c in cues.items()}
    order = sorted(cues, key=lambda k: cues[k][0])
    # "1.1 Bars" is the first downbeat, or in a song starting partway through a bar the cue you put before it
    first = [k for k in order if on[k] == (1, 1)] or [k for k in order if on[k][0] < 1]
    start = first[0] if first and cues[first[0]][3] and "Start" not in part.values() else None
    bar = {k: min(max(round(cuelearn.barno(c[0], at)) - 1, 0), len(F) - 1) for k, c in cues.items()}
    sure = {bar[k]: p for k, p in part.items() if p in cuelearn.PARTS}
    cuts = sorted({0, *bar.values()})
    cuts = sorted({*cuts, *turns(F, cuts, set(bar.values()), {**smartcues.STEP, **(step or {})})})
    labs, cuts = smartcues.label(F, cuts, [sure.get(c) for c in cuts], {**(step or {}), "intro": "first"})
    said = dict(zip(cuts, rising(F, cuts, labs, sure)))
    pts = {k: {"s": cues[k][0], "label": "Start" if k == start else said[bar[k]] if cues[k][3] else part[k] or "Other"}
           for k in order}
    smartcues.renumber(list(pts.values()), number=True)  # ("Drop 1", as you type them yourself)
    out = {}
    for k in order:
        if cues[k][3]:
            nm = smartedit.name(pts[k], look)
            out[k] = nm if k == start or not tpl else bartag.tag(nm, "%d.%d" % max(on[k], (1, 1)), tpl)
    return out


def at_spot(marks, ms):
    return any(abs(m - ms) <= smartedit.NEAR_MS for m in marks or ())


def open_to(v):
    """A hot cue with no name. (A loop is a tool, not a part of the song: never named.)"""
    return bool(v) and not v.get("name") and "end" not in v


def settle(note, truth, before, held):
    """Brings a song's note up to date with its cues (truth) before any are named: which are new without a name
    ("todo"), and which had their name taken off and so stay without ("leave"). before: the cues as the last run left
    them; held(pad, ms, deck): a library read before now holds that cue without a name (deck: Engine's). A cue set
    again on the deck where it was has lost its name there: it gets one. Ones that were there without a name before
    this feature stay as they are, unless you ask for those too. A cue you renamed or moved is yours from then on."""
    todo, leave = [], []
    for k, v in truth.items():
        if not k.startswith("hot:") or not open_to(v):
            continue
        ms, b = v["ms"], before.get(k)
        was = b and abs(b["ms"] - ms) <= smartedit.NEAR_MS
        if at_spot(note.get("leave"), ms) or (was and b.get("name") and not held(k, ms, True)):
            leave.append(ms)
        elif at_spot(note.get("todo"), ms) or (not (was and not b.get("name")) and held(k, ms, False)):
            todo.append(ms)
    gave = {k: [ms, nm] for k, (ms, nm) in (note.get("gave") or {}).items()
            if (v := truth.get(k)) and v.get("name") == nm and abs(v["ms"] - ms) <= smartedit.NEAR_MS}
    if set(todo) - set(note.get("todo") or []):
        note.pop("tries", None)
    note.update(todo=sorted(todo), leave=sorted(leave), gave=gave)


class Namer:
    """Names one run's cues. every: the ones that had no name before this feature too. secs: how long the run may
    listen to songs; what is left waits for the next run. dry: only which get one (cues.preview), no song listened
    to: "Drop" stands for each name."""
    def __init__(self, dir, src, rels, look=None, bars=True, every=False, secs=90.0, dry=False):
        self.dir, self.src, self.rels, self.look, self.every, self.secs = dir, src, rels, look, every, secs
        self.dry = dry
        self.tpl = bartag.chosen(dir) if bars else None
        self.until = self.grids = self.pssi = self.runs = None
        self.count, self.failed = 0, []

    def named(self, rel):
        """{pad: [ms, ...]}: where a cue of the song had a name in an earlier run (cues-history.json)."""
        if self.runs is None:
            self.runs = {}
            for run in cues.load(os.path.join(self.dir, "cues-history.json"), []):
                for h in run.get("changes") or ():
                    for v in (h.get("old"), h.get("new")):
                        if v and v.get("name") and h["key"].startswith("hot:"):
                            self.runs.setdefault(h["rel"], {}).setdefault(h["key"], []).append(v["ms"])
        return self.runs.get(rel) or {}

    def song(self, rel, truth, note, skip=(), asked=(), his=False):
        """{pad: name} to give in this song (skip: pads to leave as they are; asked: ones waiting for your Go, which
        keep the name they have and count as it; his: a song you changed yourself, yourwork.py: only a cue without a
        name gets one, a name that is there is never numbered anew)."""
        new = [k for k, v in truth.items() if k.startswith("hot:") and open_to(v) and k not in skip and k not in asked
               and (self.every or at_spot(note.get("todo"), v["ms"])) and not at_spot(note.get("leave"), v["ms"])]
        path = os.path.join(self.src, rel)
        if not new or note.get("tries", 0) >= TRIES or not os.path.isfile(path):
            return {}
        if self.grids is None:
            self.grids = smartedit.grids(self.dir, own=True)
        grid = smartedit.on(self.grids.get(rel), path).get("grid")
        if not grid:  # (its grid isn't settled yet: a later run)
            return {}
        if self.dry:
            return dict.fromkeys(new, "Drop")
        if self.until is None:
            self.until, self.pssi = time.time() + self.secs, cuelearn.pssi_of(self.src, self.rels)
        elif time.time() > self.until:
            return {}
        gave = note.get("gave") or {}
        cues = {k: (v["ms"] / 1000, v.get("name"), v.get("color"), k not in asked and (k in new or k in gave and not his))
                for k, v in truth.items() if v and k.startswith("hot:") and "end" not in v and k not in skip}
        try:
            heard = smartcues.analyse(path, self.pssi.get(rel), grid, **smartedit.start(self.grids.get(rel), path))
            got = names(heard, cues, grid, grid.get("lead") or 0.0,
                        smartcues.learnt(self.dir, rel), self.look, self.tpl)
        except Exception as e:  # (its sound can't be read: tried again on the next runs, then said)
            note["tries"] = note.get("tries", 0) + 1
            self.failed.append((rel, str(e)[:120], note["tries"] >= TRIES))
            return {}
        got = {k: nm for k, nm in got.items() if nm and nm != truth[k].get("name")}
        self.count += len(set(got) & set(new))
        note["gave"] = {**gave, **{k: [truth[k]["ms"], nm] for k, nm in got.items()}}
        note["todo"] = [m for m in note.get("todo") or [] if not at_spot([truth[k]["ms"] for k in got], m)]
        return got
