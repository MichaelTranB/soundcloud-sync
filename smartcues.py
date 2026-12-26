"""Smart cues: finds where a song's Intro, Build-up, Drop, Breakdown and Outro start, on its bars, so cues.py can
put them in the hot cue slots that are still empty.

Where rekordbox on this Mac has analysed the song with its phrase analysis, its phrases (the PSSI part of the song's
.EXT analysis file) give the start of each part exactly; rekordbox's "Up" is a Build-up, "Down" a Breakdown,
"Chorus" a Drop. Its other phrase moods (Verse, Bridge...) and every other song are worked out here from the sound:
the song's bars (beats.py's grid), each bar's loudness, bass and highs, and where they change on the 8-bar phrases
EDM is built on. A drop is where the kick and bass come in loud; a build-up rises with the low end out, right before
a drop; a breakdown is low with no kick. Numpy alone, about a second a song.

    smartcues.py FILE        prints the parts it finds

points(path, pssi=None) -> {"points": [{"s": seconds on rekordbox's clock, "label"}], "bar": seconds, "lead": ...}
find(dir, src, rels, pssi) works out the songs not done yet (a few minutes a run at most), kept in smart-cues.json."""
import json, os, sys, time

import numpy as np

import beats

from smartedit import VERSION  # noqa: E402 (smartedit.py: raise it to work the songs not cued yet out again after a
# change here; cued ones once too, only their cues still as The Crate put them: smartedit.redo_due(), rerun())
NAMES = ("Intro", "Build-up", "Drop", "Breakdown", "Outro")
# rekordbox's phrase kinds in its "high" mood (the one it picks for EDM): 1 Intro, 2 Up, 3 Down, 5 Chorus, 6 Outro.
HIGH = {1: "Intro", 2: "Build-up", 3: "Breakdown", 5: "Drop", 6: "Outro"}
# its "mid" and "low" moods: Intro and Outro are sure, the rest (Verse, Bridge, Chorus) is judged by the sound
MIDLOW = {1: "Intro", 10: "Outro"}
# how big a change starts a new part (dB of bass, loudness, highs), and how near the loudest a drop is (dB)
# (tuned on 31 bass songs against rekordbox's phrases, checked on 31 others). names: which of rekordbox's phrase
# names are kept ("all", "ends": Intro and Outro, the rest judged by the sound, as Michael's own cues bear out: it
# calls a pulsing build-up a Chorus; "none"); cuts: where parts may start ("rb": rekordbox's phrases, "both": the
# sound's too); intro "entry": the Intro where the beat comes in after a beatless start; outro: bars before the end of
# the full sound (0: where the last 8 bars fade); snap: bars within which a phrase goes onto the 4-bar grid;
# number: "Drop 1", "Drop 2" (else "Drop", "Drop 2"). grid: "phrase" puts every cue on the 8-bar lines counted
# from the song's real drops (phase(), Dec 19; 1.1's only with no clear drop) (phrased(), as Michael cues: 1.1 Bars,
# Build-up on the line where the build comes in, 8 bars before its Drop when none stands out (build()), a late hit
# kept as "Drop 1 Hit",
# the eight that matter most when there are more), "free" where each part starts (the setter before Dec 15); full:
# dB under the song's full bass an 8-bar block still counts as a drop; nine: an Intro cue on 9.1 when the intro runs on
# past it (Michael, Dec 15: "the intro would start at 9.1, so we can mark it at 9.1"; Learn's style keeps it, never
# turns it off); up: bars from each Drop back to its Build-up where the sound shows no line it starts on (8, or 16 when
# your cues put it there: Learn's style, cuelearn.shape()'s "build_to_drop"). cuelearn.py learns them from songs you
# cued.
STEP = {"bass": 4.0, "loud": 4.0, "high": 4.0, "on8": 0.7, "on4": 1.3, "drop_bass": 3.0, "drop_loud": 2.5,
        "on16": 0.7, "gap": 4, "kick_drop": 99.0, "names": "ends", "cuts": "rb", "intro": "first", "outro": 0,
        "snap": 0.0, "number": False, "grid": "phrase", "full": 3.0, "nine": True, "up": 8}
# which cues get the 8 hot cue pads when a song has more (the rest are left off): Michael's order; a cue with no
# number counts as the first ("Drop" as "Drop 1"). 1.1 Bars is always there (his ask, Dec 14), whatever the Learn
# style "start" says: that style is for the free grid
FIRST = ("Start", "Drop 1", "Build-up 1", "Drop 2", "Build-up 2", "Intro", "Outro", "Breakdown 1", "Drop 3", "Build-up 3",
         "Breakdown 2", "Breakdown 3", "Drop 1 Hit", "Drop 2 Hit", "Drop 3 Hit")  # (a Hit only on a pad left free: lines())
PADS = 8
from smartedit import COLORS, FIX, due, edited, upgrade  # noqa: E402,F401 (each kind's colour; cued before the fix)
from cuelearn import learnt  # noqa: E402 (the settings learnt from your songs, a song's genre group's)
import cueedit  # noqa: E402 (waiting: your edits not on a deck yet)
import smartedit  # noqa: E402 (on_deck, REDO_ON_DECK)


def bars(grid):
    """Each bar's first beat, in seconds on ffmpeg's clock, and the beat length."""
    P = 60 / grid["bpm"]
    late = beats.LATE + grid.get("lead", 0)
    return [t - late for t, k in beats.times(grid) if k == 1], P


def profile(W, starts, secs):
    """[bars, 4]: each bar's loudness, bass, highs (dB) and kick (how hard the bass pulses on the beat)."""
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else min(secs, s + (starts[1] - starts[0] if len(starts) > 1 else 2))
        a, b = int(max(s, 0) * beats.PER), int(max(e, 0) * beats.PER)
        seg = W[a:b] if b > a else W[a:a + 1]
        if not len(seg):
            out.append([-90, -90, -90, 0])
            continue
        rms, bass, high = (float(np.sqrt(np.mean(seg[:, j] ** 2))) for j in (1, 2, 4))
        lo = seg[:, 2]
        kick = float(np.percentile(lo, 90) / (np.percentile(lo, 30) + 1e-6)) if len(lo) > 4 else 1
        out.append([20 * np.log10(rms + 1e-6), 20 * np.log10(bass + 1e-6), 20 * np.log10(high + 1e-6),
                    min(kick, 10.0)])
    return np.array(out, float)


def boundaries(F, step=None):
    """The bars where a new part starts, and the bar the phrases count from: on the 8-bar phrase grid that changes
    most, every step where the bass, the loudness or the highs move a lot (4 bars each side, by their median, so one
    fill bar doesn't count); on a 4-bar step only when the change is big; on the 16-bar grid a little more readily."""
    st = {**STEP, **(step or {})}
    n = len(F)
    if n < 12:
        return [0], 0
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 40)  # silence counts as 40 dB down, no lower
    nov = np.zeros(n)
    for b in range(1, n - 1):
        w = min(4, b, n - b)
        d = np.abs(np.median(D[b:b + w], 0) - np.median(D[b - w:b], 0))
        nov[b] = max(d[1] / st["bass"], d[0] / st["loud"], d[2] / st["high"])
    best = max(range(8), key=lambda o: nov[o::8].mean() if len(nov[o::8]) else 0)
    b16 = max((best, best + 8), key=lambda o: nov[o::16].mean() if len(nov[o::16]) else 0)
    out = [0]
    for b in range(1, n):
        need = (min(st["on16"], st["on8"]) if (b - b16) % 16 == 0 else st["on8"] if (b - best) % 8 == 0
                else st["on4"] if (b - best) % 4 == 0 else 99)
        if nov[b] >= need:
            if b - out[-1] >= st["gap"]:
                out.append(b)
            elif out[-1] and nov[b] > nov[out[-1]]:
                out[-1] = b
    return out, best


def anchor(parts):
    """The bar 1.1 counts from: where rekordbox's first phrase starts when it starts half a bar before the first
    downbeat, else bar 1. Only a song whose own cues of yours sit there still has such a phrase after by_yours()."""
    if parts and -0.7 < parts[0][0] < -0.3:
        return float(parts[0][0])
    return 0.0


def by_yours(song, own):
    """Bar 1 is the grid's first downbeat, also where rekordbox's first phrase starts half a bar before it (anchor()):
    where you have cues of your own in such a song they are on the grid's bars (Dec 24: "Postman", "Ur Alive" and 90
    more), and every auto cue counted from that phrase sat two beats before its bar line (Dec 26: "You Make Me Feel"
    and 100 more). Only where more of your own cues sit half a bar off its bars than on them is the phrase right.
    own(lead): gives your cues' seconds on rekordbox's clock, asked for only then (lead: the song's, as just heard);
    None, or not readable just now: the grid's bars."""
    parts, at = song.get("parts") or [], song["at"]
    if not anchor(parts) or len(at) < 2:
        return song
    try:  # (another grid than rekordbox's own: same_one() has only rekordbox's to go by, so yours aren't asked)
        if own is not None and song.get("rb") is not False and half_off(own(song.get("lead")), song.get("rbat") or at):
            return song
    except Exception:  # (your cues can't be read just now)
        pass
    return carried(dict(song, parts=[(0.0, parts[0][1])] + [q for q in parts[1:] if q[0] > 0]))


def half_off(own, at):
    """True when more of your cues (seconds) are half a bar off these downbeats than on them, each within half a beat
    (as smartedit.start_tol) of the bars around it: a song whose tempo drifts has bars of other lengths later on. One
    cue seen in several libraries (within 60 ms) counts once."""
    import cuelearn
    near, last = [], None
    for ms in sorted(round(float(s) * 1000) for s in own):
        if last is None or ms - last > 60:
            near.append(cuelearn.barno(ms / 1000, at) % 1)
            last = ms
    return sum(0.375 <= x <= 0.625 for x in near) > sum(x <= 0.125 or x >= 0.875 for x in near)


def yours_at(dir, rel):
    """by_yours()'s own: your cues in the song, in seconds, read when they are needed. An error when they can't be read
    just now: that's not known, not none."""
    def read(lead=None):  # (they're kept on rekordbox's clock already)
        import cuelearn
        return [c["ms"] / 1000 for c in cuelearn.yours(dir, rel, strict=True)]
    return read


class Once:
    """by_yours()'s own for one song of a run: each lead's cues are read once, so what is checked (same_one()) and
    what is worked out (points()) go by the same ones. failed: they couldn't be read the last time (by_yours() goes
    on without them: not known, which is not none)."""
    def __init__(self, own):
        self.own, self.kept, self.failed = own, {}, False

    def __call__(self, lead=None):
        if lead not in self.kept:
            try:
                self.kept[lead] = list(self.own(lead))
            except Exception:
                self.failed = True
                raise
        return self.kept[lead]


def one_bar(have):
    """True when your cues can't change where bar 1 is in points worked out before (same_one()): nothing to check."""
    return have.get("early") == "" or have.get("from") != "rekordbox"


def same_one(have, pssi, own):
    """True when points worked out before (a song's saved entry) still count from the bar 1 by_yours() would take now:
    a cue you set, or took off, since can change it. None: it couldn't be told just now (rekordbox's files of the
    song, or your cues, can't be read). have["early"] says which it was: "" (rekordbox's first phrase
    starts on a bar: your cues change nothing), "yours" (on the grid's bars) or "music" (from the phrase, half a bar
    before them); an entry from before it was kept is "music", and gets "" here when that's what it is. pssi:
    rekordbox's two files of the song, or a function that finds them (only asked when they're needed). Reads those two
    small files at most, never the song's sound."""
    if one_bar(have):
        return True
    was = have.get("early")
    try:
        pssi = pssi() if callable(pssi) else pssi
        if not pssi:
            return None
        mine = list(own(have.get("lead")))
        rb = rb_grid(pssi[1])
        at = [t for t, k in rb if k == 1]
        if len(at) <= 8:  # (analyse() goes by another grid then, and bar 1 is always its first downbeat)
            have["early"] = "" if was != "yours" else was
            return was != "yours"
        if was is None:
            t = pssi_parts(pssi[0], rb)[0][0][0]
            if not anchor([(barpos(t, at), None)]):
                have["early"] = ""
                return True
        return (was == "yours") != half_off(mine, at)
    except Exception:  # (not readable just now)
        return None


def barpos(t, at):
    """The bar a phrase starts in, from 0 (a fraction of a bar where the grid moved since)."""
    if len(at) < 2:
        return 0.0
    i = max(0, min(int(np.searchsorted(at, t + 1e-3)) - 1, len(at) - 2))
    return i + (float((t - at[i]) / (at[i + 1] - at[i])) if at[i + 1] > at[i] else 0.0)


def _change(F, x):
    """How much the bass and the loudness change at bar x (4 bars each side, by their median)."""
    n, i = len(F), int(np.ceil(x - 1e-6))
    if i < 2 or i + 2 > n:
        return 0.0
    w = min(4, i, n - i)
    a, b = F[i - w:i], F[i:i + w]
    return abs(float(np.median(b[:, 1]) - np.median(a[:, 1]))) + abs(float(np.median(b[:, 0]) - np.median(a[:, 0])))


def rises(F, full=3.0):
    """The bars where the song's own waveform drops (Michael, Dec 19: "the real drop woudl be likely at the first very
    tall peak"): the first bar whose bass is back within full dB of the song's full level (blocks()'s), after bars
    clearly under it (6 dB, by the median of the 4 before, or 4 dB with the loudness up 2.5 dB too: a drop out of a verse), and that stays there, bass and loudness both (the 8 bars
    from it, by their median: one loud fill bar is no drop, nor a bass line under a quiet intro, as on ALLEYCVT's
    "Take It Off"); one per 8 bars at most, none in the first 2 bars or the last 2."""
    n = len(F)
    if n < 6:
        return []
    bass, loud = F[:, 1], F[:, 0]
    if not np.isfinite(loud.max()) or loud.max() < -60:
        return []
    alive = bass[loud > loud.max() - 30]
    top = float(np.percentile(alive, 85)) if len(alive) else float(bass.max())
    ltop = float(np.percentile(loud[loud > loud.max() - 30], 85))
    out = []
    for i in range(2, n - 2):
        if bass[i] < top - full or bass[i - 1] >= top - full:
            continue
        before, lb = float(np.median(bass[max(0, i - 4):i])), float(np.median(loud[max(0, i - 4):i]))
        if before >= top - 6 and not (np.median(bass[i:i + 8]) - before >= 4 and np.median(loud[i:i + 8]) - lb >= 2.5):
            continue  # (a drop out of a verse that already has some bass: both step up clearly, "Talking Body"'s 37)
        if np.median(bass[i:i + 8]) < top - full or np.median(loud[i:i + 8]) < ltop - max(full, 3.0) or \
                (out and i - out[-1] < 8):
            continue
        out.append(i)
    return out


def _lined(F, i):
    """The bar a drop the waveform hears on bar i (rises()) has its line on: i, or where its sub-bass dips 3 bars
    before it (a fake drop: the line holds and the hit gets its own cue, blocks()); a gap of 1 or 2 quiet bars is only
    the end of the build before the drop (Dec 20: "Champagne Drip - Me and You"'s 33, "Maroon 5 - What Lovers Do"'s
    21)."""
    bass, loud = F[:, 1], F[:, 0]
    alive = bass[loud > loud.max() - 30]
    top = float(np.percentile(alive, 85)) if len(alive) else float(bass.max())
    k = 0
    while k < 3 and i - k - 1 >= 0 and bass[i - k - 1] < top - 12:
        k += 1
    return i - k if k >= 3 and (i - k - 1 < 0 or bass[i - k - 1] >= top - 8) else i  # (out of bass near full: not
    # an intro under it all along, "CHANEL FLIP"'s 19 after 16 bars on -11)


def _half(F, i):
    """Bar i, where the waveform hears a drop (rises()), only half in it: its bass 1.5 dB or more under the 3 bars
    after (the drop starts halfway through it, as on a song whose 1.1 is half a bar before rekordbox's grid, anchor():
    "MIND G4ME - STUPID BOI"'s on 7 + a half, its Drop 1 on 8.5)."""
    bass = F[:, 1]
    return i + 1 < len(F) and float(bass[i]) < float(np.median(bass[i + 1:i + 4])) - 1.5


def _said(F, parts, a0, full=3.0):
    """Where the song's drops are said to hit, for phase() and starts(): (rekordbox's, the waveform's, the bass's full
    level in dB); each drop as (the bar it is on, its line: whole bars from a0)."""
    on, prev = [], None
    bass, loud = F[:, 1], F[:, 0]
    alive = bass[loud > loud.max() - 30] if len(F) and np.isfinite(loud.max()) else bass
    top = float(np.percentile(alive, 85)) if len(alive) else 0.0
    for x, name in parts:
        d = x - a0
        b = int(np.ceil(x - 1e-6))
        if 0 <= b < len(F) and float(np.median(bass[b:b + 4])) < top - 10:  # (rekordbox's Drop over no bass yet:
            prev = name  # no drop, "SLANDER - Getting Late"'s 11)
            continue
        if name in ("Drop", "Chorus") and prev not in ("Drop", "Chorus") and d >= 2:
            if abs(d - round(d)) <= 0.15:
                on.append((x, int(round(d))))
            elif abs(x - round(x)) <= 0.15:  # (on rekordbox's own grid, half a bar after the line a0 starts: the
                b = int(round(x))
                on.append((x, b + (1 if a0 < -0.3 and bass[b - 1] < top - 10 and _half(F, b) else 0)))
                # block that line starts is bar x's, as blocks() counts it, ceil; the next when its bass only comes in
                # halfway through it out of none, as the waveform's vote below: "John Summit - LIGHTS GO OUT (DENNETT
                # REMIX)"'s 29, not "Zeds Dead - Back Bus"'s 15 a bass already in)
        prev = name
    wave = []
    for i in rises(F, max(full, 3.0)):  # (bar i's line: a fake drop's is where its sub-bass dips, _lined(); with a0
        # half a bar early, anchor(), the lines are halfway through rekordbox's bars: a drop heard on bar i starts
        # on the line half a bar before it, or half a bar after when bar i is only half in it, _half())
        j = _lined(F, i)
        wave.append((i, j + (1 if a0 < -0.3 and j == i and _half(F, i) else 0)))
    return on, wave, top


def phase(F, parts, a0=0.0, full=3.0):
    """Bars after 1.1 that the 8-bar lines start at, 0 to 7: counted from where the song's drops really hit, as
    you cue them (Dec 19: "it hsodu lread the wave forms and be abel to actually tell where teh drop is ... the real
    drop woudl be likely at the first very tall peak form. as well as take in the 8 bar froms"; Dec 17: "each queue
    has to be like a factor of 8 apart"). Each drop is a vote for the line it lands on: where rekordbox calls parts
    drops (each one after a part that isn't) and where the waveform's bass jumps to full (rises(); a fake drop, its
    sub-bass holding back 1 to 3 bars, votes for the line where it dips: the line holds and the hit gets its own cue,
    _lined()); the line more than half the votes land on wins; else the most, when the waveform's first drop is on it
    too; on a tie, 1.1's own lines when among the tied, else the first drop's; else 1.1's own (Dec 20: a song the drops don't agree on keeps the
    old spot, rekordbox's count; "Dabin - Worlds Away (Nikademis Remix)"'s on 6, 2, 6, 4 and the waveform's on 1,
    2, 4, 4 stays on 9.1). "Capochino - Tipsy" drops on 19.1 and 43.1 by both: its lines go on 3, 11, 19, 27..., not 1.1's 17 and 41
    (2 bars before the music, as the Dec 17 rule had them). A phrase on rekordbox's own grid half a bar after a0
    votes for the line whose block it starts. rekordbox's other phrases never move the lines: on "23
    (Whethan Remix)" they start on 4, 12, 20 with the drops on 25 and 65 (lines on 1, 9, 17...: Build-up 1 on
    17.1, Dec 15). No drop at all: 1.1's lines, or 4 bars on where the sound changes clearly more there."""
    on, wave, top = _said(F, parts, a0, full)
    on, wave = [(x, k % 8) for x, k in on], [(x, k % 8) for x, k in wave]
    votes = [v for _, v in on + wave]
    if votes:
        most = max(votes.count(r) for r in set(votes))
        tied = [r for r in set(votes) if votes.count(r) == most]
        if len(tied) == 1 and 2 * most > len(votes):
            rbx = [x for x, name in parts if name in ("Drop", "Chorus")]
            heard = [e for e in wave if _lined(F, e[0]) == e[0] and not any(0 < e[0] - x <= 3 for x in rbx)]
            # (not a hit 1 to 3 bars after rekordbox's Drop: a fake drop, its line rekordbox's)
            first = next((e for e in sorted(on + heard) if _step(F, e[0], top, full)), None)
            if first and first[1] != tied[0] and first[0] < min(x for x, v in on + wave if v == tied[0]):
                return first[1]  # (the first drop, the bass stepping up to full there, before any on the most's
                # line: its own line, the song's phrases shifting later, "Subtronics - Cyclops Rocks"'s 25 and 59)
            return tied[0]
        if len(tied) > 1:  # (a tie: 1.1's lines when among them, a fake drop against one on the line, else the
            f = sorted(on + wave)[0]  # (the first drop rekordbox and the waveform both hear on one line, the bass
            if f in on and f in wave and f[1] in tied and _step(F, f[0], top, full):  # stepping to full: its line,
                return f[1]  # "John Summit - LIGHTS GO OUT (DENNETT REMIX)"'s 29, Dec 20)
            if 0 in tied and (on or not wave or sorted(wave)[0][1] not in tied or sorted(wave)[0][1] in (1, 2, 3)):
                return 0  # (only the waveform's drops, tied: its first drop's, half a line off, "ILLENIUM - Worst
                # Day"'s 29; 1 to 3 bars after 1.1's line, a fake-out's hit: the line holds)
            ev = sorted(on + wave)
            return ev[0][1] if ev[0][1] in tied or wave and ev[0] == sorted(wave)[0] else next(v for _, v in ev if v in tied)
            # (else the first drop's line, the waveform's when it hears the first one: "SLANDER - Getting Late"'s 19)
        if tied[0] == (sorted(wave) or sorted(on))[0][1]:  # (the most, the first drop the waveform hears on it too)
            return tied[0]
        f = sorted(on + wave)[0]  # (or the first drop rekordbox and the waveform both hear on one bar, the bass
        if f in on and f in wave and _step(F, f[0], top, full):  # stepping to full there: its line, "Zedd -
            return f[1]  # Beautiful Now"'s 31)
        return 0  # (no line most drops agree on: 1.1's, as rekordbox counts and the old cues sat)
    sc = [sum(_change(F, a0 + r + 8 * k) for k in range(len(F) // 8 + 1)) for r in (0, 4)]
    return 4 if sc[1] > 1.25 * sc[0] else 0


def _step(F, x, top, full):
    """The bass steps up to full on bar x: its 4 bars within full dB of the song's (3 or more), 4 dB or more over the
    4 before (a drop, not the beat going on from the intro: "Space Laces - Dominate"'s rekordbox Drop on 3)."""
    b, bass = int(np.ceil(x - 1e-6)), F[:, 1]
    if b < 4 or b + 2 > len(F):
        return False
    now = float(np.median(bass[b:b + 4]))
    return now >= top - max(full, 3.0) and (now - float(np.median(bass[b - 4:b])) >= 4 or bass[b - 1] < top - 12)
    # (or out of a gap bar: "Levity - Chill"'s 22)


def _rise(F, x):
    """How much the sound builds at bar x: the loudness and highs (dB), the 8 bars after against the 8 before (their
    medians; 2 bars or more each side), each only where it goes up (a riser coming in; a drop ending is no build-up),
    0 at the song's ends."""
    n, i = len(F), int(round(x))
    a, b = F[max(0, i - 8):i], F[i:min(n, i + 8)]
    if len(a) < 2 or len(b) < 2:
        return 0.0
    return float(sum(max(0.0, np.median(b[:, j]) - np.median(a[:, j])) for j in (0, 2)))


def lead(F, parts, d, lo, base=8):
    """Bars from a Drop on bar d back to where its build-up really starts: 8 or 16 (Michael, Dec 19: "it hsoudl be
    either 8 or 16 bars really jsut depedns on what actauly makes sens for the sogn given teh wave form"). 16 when it
    fits (on lo or after: the run before the drop) and the sound builds there clearly more than 8 bars before the
    drop (a 16-bar riser out of a quiet intro: _rise()), or rekordbox starts a Build-up phrase there (after another
    part), none 8 bars before, and the sound builds there some too (rekordbox's alone: 8, "Whethan"'s 57.1); otherwise base (8, or 16 when your cues put yours there and the
    waveform doesn't say 8)."""
    if d - 16 < lo - 0.01:  # (no room; lo: the run's first bar, 8 bars or more after 1.1 before the first drop)
        return 8
    c16, c8 = _rise(F, d - 16), _rise(F, d - 8)
    names = sorted(((float(x), name) for x, name in parts), key=lambda q: q[0])

    def rb(x):  # (a rekordbox Build-up phrase starts on bar x, after a part that isn't one)
        i = next((i for i, (y, name) in enumerate(names) if abs(y - x) < 0.5 and name == "Build-up"), None)
        return i is not None and (i == 0 or names[i - 1][1] != "Build-up")
    if c16 >= 3 and c16 > c8 + 1.5:
        return 16
    if c8 >= 3 and c8 > c16 + 1.5:
        return 8
    if rb(d - 16) and not rb(d - 8) and c16 >= 1.5 and c16 >= c8:  # (rekordbox's, with the waveform building there)
        return 16
    return 16 if base == 16 else 8


def _new(F, x, way=1):
    """How much new sound comes in right on bar x (dB, the loudness, the bass and the highs added up): the 4 bars from
    it against the 4 before, only as far as bar x itself is up and the bar before still down (so a riser, or a line a
    bar or two beside the change, has none). way -1: how much sound goes there. 30 dB under the song's loudest counts
    as silence. 0 at the song's ends."""
    i, n = int(round(x)), len(F)
    if i < 2 or i + 2 > n:
        return 0.0
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 30) * way
    a = np.maximum(np.median(D[max(0, i - 4):i], 0), D[i - 1])
    b = np.minimum(np.median(D[i:i + 4], 0), D[i])
    return float(np.maximum(b - a, 0).sum())


def _turns(F, x):
    """Whether something clearly happens on bar x: sound comes in or goes there (_new()), or that one bar hits or
    stops against the bar before."""
    i = int(round(x))
    if i < 1 or i >= len(F):
        return False
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 30)
    return max(_new(F, x), _new(F, x, -1), float(np.abs(D[i] - D[i - 1]).sum())) >= TURN


NEW, TURN = 10.0, 12.0  # (dB of new sound, _new(), a build starts with, twice that on a line 4 bars off the song's
# 8-bar lines; and how much happens, _turns(), on the bar 8 or 16 before the drop for the cue to stay there)
NEAR, FAR = 10, 16  # (bars before a drop such a line may be: one a bar off the 8 is that 8, the drop's own count)


def build(F, parts, d, lo, a0, base=8, far=True):
    """(bars from the Drop on bar d back to where its build really starts, sure). Where nothing happens 8 (or 16) bars
    before the drop (_turns()): the line before it, on lo or after, where the most new sound comes in (_new()), counted
    from 1.1 (a0) in 8s, or in 4s where it's plain. Michael, Dec 26, "Crankdat - WORK (CRANKDAT REMIX)": its Drop on
    21.1 had its Build-up on 13.1, where nothing starts; the bass comes in on 9.1: "basic math would tell you that you
    could just put the build up one on 9.1, 8 counts after the 1.1 bars. Cross-referencing with the waveform, you can
    easily tell that it makes sense." Where no line stands out: 8 or 16 bars before it, as lead() says (far: the song
    has a line 16 before), as nearly all his own are. sure: False when another line is nearly as good."""
    was = lead(F, parts, d, lo, base) if far else 8
    if _turns(F, d - was):
        return was, True
    new, k = {}, int(np.ceil((max(lo, d - FAR) - a0 - 0.01) / 4))  # (line: its new sound, 1 is enough there)
    while a0 + 4 * k <= d - NEAR + 0.01:
        new[a0 + 4 * k] = _new(F, a0 + 4 * k) / (NEW if k % 2 == 0 else 2 * NEW)
        k += 1
    x = max(new, key=new.get, default=None)
    if x is None or new[x] < 1:
        return was, x is None or new[x] < 0.75
    return round(float(d - x), 3), not any(y != x and new[y] > 0.75 * new[x] for y in new)


def _cut(F, x, top):
    """The sound is cut on bar x: the bass falls 6 dB or more out of the 2 bars before to well under full, or the
    loudness falls 4 dB (a fake drop, its line holding while the hit comes 1 to 3 bars later); not a build that just
    goes on over the line."""
    i, bass, loud = int(np.ceil(x - 1e-6)), F[:, 1], F[:, 0]
    if i < 2 or i >= len(F):
        return False
    return bool(bass[i] < top - 10 and (bass[i] <= float(np.median(bass[i - 2:i])) - 6 or
                                        loud[i] <= float(np.median(loud[i - 2:i])) - 4))


def _comes(F, i, top, up=4.0, low=3.0, loud=2.0, bar=3.0):
    """How far the bass steps up on bar i (dB: the 4 bars from it against the 2 before) when a drop comes in right
    there: the 4 within low dB of full and that bar within bar, up dB or more over the bars before, the loudness up
    loud or more too; else 0."""
    b, a = F[:, 1], F[:, 0]
    if i < 2 or i + 2 > len(F):
        return 0.0
    now, was = float(np.median(b[i:i + 4])), float(np.median(b[i - 2:i]))
    if now < top - low or b[i] < top - bar or now - was < up or np.median(a[i:i + 4]) - np.median(a[i - 2:i]) < loud:
        return 0.0
    return now - was


def _holds(F, i, top, low=3.0):
    """A drop's line holds on bar i: the bass comes in on it, a bar late or not (_comes(), a little less asked), or
    the sound is cut there (_cut(): a fake drop's line, the hit later)."""
    return _comes(F, i, top, 3.0, low, 0.0, 99.0) > 0 or _cut(F, i, top)


def _moved(F, parts, a0, full, was):
    """{line: the line its drop really starts on} (whole bars from a0) for the drops on lines was that sit where
    nothing comes in (_holds(); a step to 5 dB under full holds too while another drop is right on the same count):
    the clearest bar 1 to 3 bars either side where the bass does come in (_comes()); else the nearest one the song's
    own sound or rekordbox has a drop on, up to 7 bars away (rises(), _step()); one with none stays."""
    on, wave, top = _said(F, parts, a0, full)
    bar = lambda k: int(np.ceil(a0 + k - 1e-6))  # noqa: E731
    sure, to = any(_holds(F, bar(k), top) for k in was), {}
    for k in was:
        i = bar(k)
        if _holds(F, i, top, 5.0 if sure else 3.0):
            continue
        up = {q: _comes(F, q, top) for q in range(i - 4, i + 5)}
        near = max((q for q in range(i - 3, i + 4) if q != i and up[q] >= max(up[q - 1], up[q + 1])),
                   key=up.get, default=i)  # (the bar it comes in on, not one beside it)
        far = [x for b, x in wave + [e for e in on if _step(F, e[0], top, full)]
               if 3 < abs(x - k) < 8 and _comes(F, bar(x), top)]
        x = k + near - i if up[near] else min(far, key=lambda x: abs(x - k), default=k)
        if x != k and 4 <= x < len(F) - 2 - a0:
            to[k] = x
    return to


def _fit(F, a0, lo, hi, last):
    """The 8-bar lines from lo up to hi (bars from a0, hi not in it) when they are no whole number of 8 bars apart:
    the bars left over go into the one block where the sound changes least inside the blocks (so the next part
    starts where the sound really goes). last: the last block may be the long one (no Build-up needs its 8 bars)."""
    n, over = (hi - lo) // 8, (hi - lo) % 8
    if n < 1:
        return [lo]
    best = None
    for p in range(n if last or n == 1 or not over else n - 1):
        at = [lo + 8 * k + (over if k > p else 0) for k in range(n)]
        cost = 0.0
        for a, b in zip(at, at[1:] + [hi]):
            seg = np.maximum(F[max(0, int(np.ceil(a + a0 - 1e-6))):int(np.ceil(b + a0 - 1e-6)), :2], F[:, :2].max(0) - 30)
            cost += float(np.abs(seg - np.median(seg, 0)).sum()) if len(seg) else 0.0
        if best is None or cost < best[0] - 1e-6:
            best = cost, at
    return best[1]


def _first(F, a0, L, rbd):
    """A full block on the song's first line L is its Drop 1, not the beat from the start: 8 bars or more after 1.1,
    or after a short quiet intro ("LEVEL UP - Drop That"'s 8), or where rekordbox starts its Drop, "SETH DAVID -
    KEYGLOCK26"'s 5."""
    return L - a0 >= 8 or _quiet(F, a0, L) or L - a0 >= 2 and any(abs(x - L) < 0.5 for x in rbd)


def _drops(F, bl, a0, rbd):
    """The lines (whole bars from a0) of the blocks a Drop goes on: a full one after one that isn't."""
    return [int(round(b["L"] - a0)) for i, b in enumerate(bl)
            if b["full"] and (not bl[i - 1]["full"] if i else _first(F, a0, b["L"], rbd))]


def starts(F, parts, a0=0.0, full=3.0):
    """The song's lines: the bar each 8-bar block starts on, bars from a0, for blocks(). One count of 8 for the whole
    song (phase()) while each of its Drops is on a real one; a Drop with no rise in the sound at its bar while a clear
    one is near goes there (_moved()), and then each section counts from its own real drop (Dec 25: a song whose
    phrases shift by 2 bars twice had its Drop 1 two bars before the music): the line 8 bars before each drop its
    Build-up's, the bars left over in the block before that where the sound fits (_fit())."""
    n, r = len(F), phase(F, parts, a0, full)
    end = n - 2 - a0
    whole = [r + 8 * k for k in range(max(0, int(np.ceil((end - r) / 8))))]
    outs = [x for x, name in parts if name == "Outro"]
    rbd = [x for k, (x, name) in enumerate(parts) if name in ("Drop", "Chorus") and (k == 0 or parts[k - 1][1] not in ("Drop", "Chorus"))]
    old = blocks(F, a0, whole, full, outs, rbd)
    was = _drops(F, old, a0, rbd)
    to = _moved(F, parts, a0, full, was)
    while to:
        ds = [to.get(d, d) for d in was]
        close = next((k for k in range(1, len(ds)) if ds[k] - ds[k - 1] < 16 and (was[k] in to or was[k - 1] in to)), None)
        if close is not None:  # (no room for a Build-up between them: that one stays where it was)
            to.pop(was[close] if was[close] in to else was[close - 1])
            continue
        at = list(range(ds[0] % 8, ds[0], 8)) if ds[0] < 16 or was[0] not in to else _fit(F, a0, 0, ds[0], False)
        for a, b in zip(ds, ds[1:]):
            at += _fit(F, a0, a, b, False)
        e = _ends(F, a0, old, ds[-1], end, _said(F, parts, a0, full)[2])
        at += _fit(F, a0, ds[-1], e, True) if e > ds[-1] else []  # (its last Drop's own line with no Outro after it:
        at += [e + 8 * k for k in range(int(np.ceil((end - e) / 8)))]  # that line once)
        now = _drops(F, blocks(F, a0, at, full, outs, rbd), a0, rbd)
        lost = next((d for d in to if to[d] not in now), None)
        if lost is None:
            return at
        to.pop(lost)  # (no block starts full there after one that isn't: no drop of its own)
    return whole


def _ends(F, a0, bl, d, end, top):
    """The line the song's Outro goes on after its last drop, on line d: where the whole song's count (bl, its blocks)
    has it, or the one 8 bars or more from d on d's own count where the sound falls 3 dB more out of full; d with no
    room."""
    live = [b for b in bl if not b["dead"]]
    k = len(live) - 1
    while k > 0 and live[k - 1]["full"] == live[k]["full"]:
        k -= 1
    e = int(round((live[-1] if live and live[-1]["full"] else live[k])["L"] - a0)) if live else d

    def fall(x):
        i = int(np.ceil(a0 + x - 1e-6))
        if not 4 <= i < len(F) - 1 or np.median(F[i - 4:i, 1]) < top - 5:
            return -99.0
        return float((np.median(F[i - 4:i, :2], 0) - np.median(F[i:i + 4, :2], 0)).sum())
    own = [x for x in range(d + 8, int(np.ceil(end)), 8) if abs(x - e) < 8]
    best = max(own, key=fall, default=d)
    return best if e - d < 8 or best > d and fall(best) > fall(e) + 3 else e


def blocks(F, a0, r, full=3.0, ends=(), drops=()):
    """The song in 8-bar blocks from the line a0 + r, or on the lines given (r a list: starts(), a block then 8 bars
    or a few more): [{"L": bar it starts (0 = 1.1), "E": the next one's, "full": the bass is in (within
    full dB of the song's own, or a little under it on a clear jump: _jump(), the 8 bars after a jump at that level,
    or rekordbox's Drop on a 4 dB step up to near full), "hit": the bar a late drop really hits (the first bars of the
    block hold back), "dead":
    the fade at the end, or the last few bars (under 8) once the full sound is over, unless rekordbox's Outro starts
    right there (ends: its Outro phrases' bars; "Tipsy"'s on 59.1, 6 bars before the end)}]. A late hit (a fake drop:
    the sub-bass dips, then jumps back 1 to 3 bars in) never moves the lines."""
    n, bass, loud = len(F), F[:, 1], F[:, 0]
    if not np.isfinite(loud.max()) or loud.max() < -60:  # (silent: nothing to call a drop)
        at = [a0 + x for x in r] if isinstance(r, list) else [a0 + r + 8 * k for k in range(max(0, int((n - 2 - a0 - r) // 8) + 1))]
        return [{"L": L, "E": e, "full": False, "hit": None, "dead": False} for L, e in zip(at, at[1:] + [at[-1] + 8 if at else 0])]
    alive = bass[loud > loud.max() - 30]
    top = float(np.percentile(alive, 85)) if len(alive) else float(bass.max())
    ltop = float(np.percentile(loud[loud > loud.max() - 30], 85))
    lit = _lit(F)
    at = [a0 + x for x in r] if isinstance(r, list) else [a0 + r + 8 * k for k in range(n // 8 + 2)]
    out = []
    for L, e in zip(at, at[1:] + [at[-1] + 8 if at else 0]):
        if L >= n - 2:
            break
        i = int(np.ceil(L - 1e-6))
        hit = None
        if bass[i] < top - 10:
            for k in (1, 2, 3):
                if i + k < n and bass[i + k] >= top - full and all(bass[i + j] < top - 10 for j in range(k)):
                    hit = k
                    break
        j = i + (hit or 0)
        lv = float(np.median(bass[j:min(j + 8, n)]))
        tail = n - L < 8 and lv < top - full and not any(abs(e - L) < 0.5 for e in ends)  # (the last few bars after
        # the full sound: no room to mix out there, unless rekordbox's Outro starts on that line)
        w, up = max(full, 3.0), _jump(F, j, top, ltop, full)
        head = float(np.median(bass[j:min(j + 4, n)]))
        two = bass[j:min(j + 8, n)]  # (by its 2-bar peaks too: a bass that pumps every other bar, "Surfaces - Good Day"'s 25)
        ev, od = two[0::2][:len(two[1::2])], two[1::2]
        two = np.maximum(ev, od) if len(od) and np.median(np.abs(ev - od)) >= 2.5 else two  # (only a real pump: a verse
        # a little under full stays one, "Grabbitz - Better Off Before"'s 6)
        head, lv2 = max(head, float(np.median(two[:2]))), max(lv, float(np.median(two)))
        rb = any(abs(x - i) < 0.5 for x in drops) and head >= top - w and head - float(np.median(bass[max(0, j - 4):j] if j else head)) >= 4
        # (rekordbox's Drop phrase starts on this line, the bass steps up 4 dB to near full there: "Throttle - Cities"'s 9)
        low = lv >= top - full or up or lv >= top - w and bool(out) and out[-1].get("up", False) or lv2 >= top - w and rb
        on = low and lit(j)  # (and the whole sound is up there too, not the bass alone: _lit())
        if on and hit is None:
            hit = _lifts(F, i, ltop)
        out.append({"L": L, "E": e, "full": on, "hit": L + hit if hit else None, "dead": lv < top - 35 or tail, "up": bool(up),
                    "bass": bool(low)})  # (the bass alone: flat() asks it. A late hit never moves the lines: a Drop
        # hit cue, not a new line)
    return out


def _lifts(F, i, ltop):
    """Bars into a drop's block where the full drop really lands, 2 to 4, when its first bars are a fake-out: the
    loudness steps up 1 dB or more there and holds at the song's own (within 1 dB, 4 bars), the highs no lower
    (Michael, Dec 20, "Name Drop": "it's gonna fake out ... a go, bam, bam, bam, bam, and then drop": the drop's line
    on 45, its 4 hits, the full drop on 49, a "Drop 1 Hit" there). None when it comes in whole."""
    n, loud, high = len(F), F[:, 0], F[:, 2]
    best, at = 1.0, None
    for k in (2, 3, 4):
        if i + k + 4 > n:
            break
        a, b = float(np.median(loud[i:i + k])), float(np.median(loud[i + k:i + k + 4]))
        if b - a >= best and b >= ltop - 1.0 and float(np.median(high[i + k:i + k + 4])) >= float(np.median(high[i:i + k])) - 0.5:
            best, at = b - a, k
    return at


SWITCH = 1.0  # (dB: the sound changes this much on a long drop's line for its "Drop Hit" there, _switch())


def _switch(F, run):
    """A long drop's switch-up (32 bars or more of full sound with no late hit): the 8-bar line inside it, 16 bars in
    or later and 8 or more before its end, where the sound changes most (loudness, bass and highs, the 4 bars after
    against the 4 before), when that is SWITCH dB or more; None else. It takes a pad only when one is left free, as a
    Drop Hit does (lines()): Michael, Dec 20, "Why are not all 8 filled up?"."""
    if len(run) < 4:
        return None
    n, best, at = len(F), SWITCH, None
    for b in run[2:-1]:
        x = int(b["L"])
        if x < 4 or x + 4 > n:
            continue
        d = float(np.mean(np.abs(np.median(F[x:x + 4, :3], axis=0) - np.median(F[x - 4:x, :3], axis=0))))
        if np.isfinite(d) and d >= best:
            best, at = d, b["L"]
    return at


LIT = (2.5, 4.0)  # (dB: a drop's 8 bars are within this much of the song's loudest, or its highs of their brightest)


def _lit(F):
    """Whether the 8 bars from bar j sound like a drop as a whole, not the bass alone: their loudness within 2.5 dB of
    the song's own (its 85th percentile), or their highs within 4 dB (LIT). The bars before a dubstep drop often carry
    its full bass already, under a thin top and a quieter mix (Michael, Dec 20, "Excision & Wooli - Name Drop": "the
    drop isn't actually until ... 49", not 38: the bass was in from 37, the drop's loudness and highs from 45; on the
    songs you cued, every real drop is within 1 dB loudness and 3.2 dB highs of the song's own, Name Drop's 37 is 3
    and 7 under)."""
    loud, high = F[:, 0], F[:, 2]
    if not len(F) or not np.isfinite(loud.max()):
        return lambda j: True
    m = loud > loud.max() - 30
    ltop, htop = float(np.percentile(loud[m], 85)), float(np.percentile(high[m], 85))
    n = len(F)

    def ok(j, less=0.0):  # (less: dB closer than LIT that both must be)
        j = max(0, min(int(j), n - 1))
        seg = F[j:min(j + 8, n)]
        lo, hi = float(np.median(seg[:, 0])) >= ltop - LIT[0] + less, float(np.median(seg[:, 2])) >= htop - LIT[1] + less
        return (lo and hi) if less else (lo or hi)
    return ok


def _jump(F, j, top, ltop, full):
    """A drop the bass and loudness jump into on bar j, though a little under the song's very fullest (a first drop
    the last one tops: "ARMNHMR - Falling Apart"'s 25, "Seven Lions - First Time"'s 11, 2 to 3 dB under when the
    learnt full is 2): its 8 bars within 3 dB of full (or full's own dB, when more), 4 dB or more over the 8 before,
    the loudness near the song's too."""
    n, bass, loud = len(F), F[:, 1], F[:, 0]
    if j < 4 or j + 2 > n:
        return False
    w = max(full, 3.0)
    lv = float(np.median(bass[j:min(j + 8, n)]))
    return lv >= top - w and lv - float(np.median(bass[max(0, j - 8):j])) >= 4 and \
        float(np.median(loud[j:min(j + 8, n)])) >= ltop - w


def _quiet(F, a0, L):
    """The 2 bars or more from 1.1 (a0) to the first block's line L have no bass yet (12 dB or more under the
    song's full, by their median), or end on a gap out of an intro 3 dB or more under the block ("Chris Lorenzo - In
    This Bih'"'s 7): a short intro, so a full block on L is a drop, not the beat from the start."""
    bass, loud = F[:, 1], F[:, 0]
    i, j = max(0, int(np.ceil(a0 - 1e-6))), int(np.ceil(L - 1e-6))
    if j - i < 2 or not np.isfinite(loud.max()):
        return False
    alive = bass[loud > loud.max() - 30]
    top = float(np.percentile(alive, 85)) if len(alive) else float(bass.max())
    if float(np.median(bass[i:j])) < top - 12:
        return True
    return j < len(F) and bass[j - 1] < top - 20 and float(np.median(bass[i:j - 1])) <= float(np.median(bass[j:j + 8])) - 3


def _named(bl, a0):
    """How many drops the blocks name: a full one after one that isn't, or a first one 8 bars or more after 1.1."""
    return sum(1 for i, b in enumerate(bl) if b["full"] and (not bl[i - 1]["full"] if i else b["L"] - a0 >= 8))


def flat(bl, a0):
    """The bass tells no parts apart: no drop, or one whose full sound runs on for three quarters of a song of 6
    blocks or more (to its outro)."""
    k = _named(bl, a0)
    if k == 0:
        return True
    first = next(i for i, b in enumerate(bl) if b["full"] and (i or b["L"] - a0 >= 8))
    run = next((j for j in range(first, len(bl)) if not bl[j]["full"]), len(bl)) - first
    return k == 1 and len(bl) >= 6 and run >= 0.75 * len(bl)


def relit(F, bl, parts, a0, full=3.0):
    """The drops from another sign when the bass tells no parts apart (flat: it reads the same all through, a song
    mastered loud from its first bar, as ALLEYCVT's "Take It Off"): rekordbox's Drop and Chorus phrases when it has them (a block
    is full when most of its bars lie in one), else the highs and the loudness together (a block within twice full
    dB of the song's own, when the song has 6 dB between its parts at all). Returns the blocks, "full" set again and
    no late hits, or bl as it was when neither tells the parts apart either."""
    n = len(F)
    if not bl:
        return bl
    drops = [(x, parts[i + 1][0] if i + 1 < len(parts) else n) for i, (x, nm) in enumerate(parts) if nm in ("Drop", "Chorus")]
    if drops:
        cover = lambda L: sum(max(0.0, min(L + 8, e) - max(L, x)) for x, e in drops)  # noqa: E731
        out = [{**b, "full": cover(b["L"]) > 4, "hit": None} for b in bl]
        if _named(out, a0) and not flat(out, a0):
            return out
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 40)
    e = D[:, 0] + D[:, 2]
    lv = [float(np.median(e[int(np.ceil(b["L"] - 1e-6)):min(int(np.ceil(b["L"] - 1e-6)) + 8, n)])) for b in bl]
    top, low = float(np.percentile(lv, 85)), float(np.percentile(lv, 15))
    if top - low < 6:
        return bl
    out = [{**b, "full": v >= top - 2 * full, "hit": None} for b, v in zip(bl, lv)]
    return out if _named(out, a0) and not flat(out, a0) else bl


def phrased(song, step=None):
    """The cues on the 8-bar lines counted from the song's real drops (phase(), Dec 19), as Michael cues his songs:
    1.1 Bars on the song's start; each Drop where the bass
    comes in on a line, a late hit kept exactly as "Drop 1 Hit"; every Drop's Build-up on the line where its build
    comes in (build(), Dec 26), the 8 bars before it (up) where none stands out (none before a first drop on 9.1 or
    sooner: 1.1 Bars is there; Michael, Dec 19: "it makes no
    sense to have just a drop queue without a build-up queue before"); between drops a Breakdown first when it's 12
    bars or more; the Outro where the full sound ends for the mix out. Numbered (Drop 1, Build-up 1) when you number
    yours; the eight that matter most (FIRST) when there are more, in time order. [{"s", "label"}]."""
    st = {**STEP, **(step or {})}
    if st.get("up") not in UPS:  # (a learnt "up" is 8 or 16, never another gap)
        st["up"] = 8
    F, at, parts = song["F"], [float(a) for a in song["at"]], song.get("parts") or []
    n = len(F)
    if n < 2 or len(at) < 2:
        return []
    a0 = anchor(parts)
    rbd = [x for k, (x, name) in enumerate(parts) if name in ("Drop", "Chorus") and (k == 0 or parts[k - 1][1] not in ("Drop", "Chorus"))]
    bl = [b for b in blocks(F, a0, starts(F, parts, a0, st["full"]), st["full"],
                            [x for x, name in parts if name == "Outro"], rbd)]
    while bl and bl[-1]["dead"]:
        bl.pop()
    if flat([{**b, "full": b.get("bass", b["full"])} for b in bl], a0):  # (the bass tells no parts apart: rekordbox's phrases or the highs may)
        bl = relit(F, bl, parts, a0, st["full"])
    runs = []
    for b in bl:
        if runs and runs[-1][0] == b["full"]:
            runs[-1][1].append(b)
        else:
            runs.append((b["full"], [b]))
    count = {}

    def up(run):  # (its Drop comes where the run's last block ends: its Build-up on the line before that where the
        d = run[-1]["E"]  # waveform says, inside the run and 8 bars or more after 1.1: 1.1 Bars is there)
        far = any(abs(b["L"] - (d - 16)) < 0.01 for b in run)  # (16 only on a line of the song's: starts())
        x = d - build(F, parts, d, max(run[0]["L"], a0 + 8), a0, st["up"], far)[0]
        heard.append(x)
        return x

    def nm(kind):
        count[kind] = count.get(kind, 0) + 1
        return f"{kind} {count[kind]}" if st["number"] else kind if count[kind] == 1 else f"{kind} {count[kind]}"

    pts, heard = [(a0, "Start")], []
    drops, beat = 0, False
    for k, (full, run) in enumerate(runs):
        last = k == len(runs) - 1
        if full:
            if k == 0 and not _first(F, a0, run[0]["L"], rbd):  # (the beat from the start: an intro, not a drop)
                if last and len(run) >= 2:  # (full all the way: the last 8 bars for the mix out)
                    pts.append((run[-1]["L"], "Outro"))
                elif st["nine"] and len(run) >= 2:  # (the beat's next phrase, 9.1, its Intro; and the Outro where it
                    pts.append((run[1]["L"], "Intro"))  # ends, though no drop follows: "GRiZ - Get Your Freak On"
                    beat = True  # had 1.1 alone, Dec 20)
                continue
            d = nm("Drop")
            pts.append((run[0]["L"], d))
            hit = run[0]["hit"] if run[0]["hit"] is not None else _switch(F, run)
            if hit is not None:
                pts.append((hit, d.split(" ")[0] + f" {count['Drop']} Hit"))
            drops += 1
            if last and len(run) >= 2:
                pts.append((run[-1]["L"], "Outro"))
        elif last:
            if drops or beat:
                pts.append((run[0]["L"], "Outro"))
        elif not drops:
            if len(run) >= 2 or up(run) - max(a0, 0.0) >= 0.75:  # (the drop 9 bars in or more: its Build-up, a few bars
                pts.append((up(run), "Build-up"))  # after 1.1, Dec 20; on 9.1 or sooner, 1.1 Bars is its build-up)
            if st["nine"] and k == 0 and len(run) >= 3 and up(run) != run[1]["L"]:  # (the intro's next phrase, 9.1,
                # when the Build-up is later)
                pts.append((run[1]["L"], "Intro"))
        elif up(run) - run[0]["L"] >= 4:
            pts.append((run[0]["L"], nm("Breakdown")))
            pts.append((up(run), "Build-up"))
        else:  # (8 bars between two drops: the next one's Build-up, Dec 19)
            pts.append((run[0]["L"], "Build-up"))
    pts.sort(key=lambda p: p[0])
    out, ups = [], 0
    for x, label in pts:  # (each Build-up takes the number of the Drop after it)
        if label == "Build-up":
            nxt = next((l for y, l in pts if y > x and l.startswith("Drop") and not l.endswith("Hit")), None)
            ups += 1
            label = ("Build-up " + nxt.split(" ")[1]) if nxt and " " in nxt else ("Build-up" if not st["number"] and ups == 1 else f"Build-up {ups}")
        out.append((x, label))
    out = spaced(lines(out, n), a0 + 0.5, n, heard)  # (Dec 20: never a Build-up 3, 4 or 6 bars before its Drop)
    return [{"s": round(max(_time(at, x), 0.0), 3), "label": label} for x, label in out]


def _time(at, x):
    """Bar x's (from 0, fractions too) seconds on the bars' starts (at)."""
    i = max(0, min(int(np.floor(x)), len(at) - 2))
    return at[i] + (x - i) * (at[i + 1] - at[i])


def sections(song, step=None):
    """The song's lines in seconds (starts()) when they aren't one count of 8 bars from start to end, for ruled();
    [] when they are."""
    st = {**STEP, **(step or {})}
    F, at, parts = song["F"], [float(a) for a in song["at"]], song.get("parts") or []
    if st["grid"] != "phrase" or len(F) < 2 or len(at) < 2:
        return []
    a0 = anchor(parts)
    on = starts(F, parts, a0, st["full"])
    return [round(_time(at, a0 + x), 3) for x in on] if any(b - a != 8 for a, b in zip(on, on[1:])) else []


LINE = 0.25  # (bars: two cues nearer than this are on one line, lines())


def lines(pts, end=None, step=8, cut=True):
    """Michael's hard rule (Dec 17) on [(bar, label)], bars from 1.1 on the song's 8-bar lines (counted from its real
    drops since Dec 19, phase()): never two cues on one
    line (the one that matters more, FIRST, keeps it; the other goes to the next free line, a Build-up the one before,
    the rest the one after, while it stays inside the song, else it goes); then the eight that matter most, in time order, and a Drop hit only on a pad left free (it never pushes
    out a cue on a line)."""
    hits = [p for p in pts if p[1].endswith("Hit")]
    order = sorted((p for p in pts if p not in hits), key=lambda p: (rank(p[1]), p[0]))
    taken, out = [], []
    on = lambda k: any(abs(k - t) < LINE for t in taken)  # noqa: E731 (one line: within a quarter bar, not exactly)
    for x, label in order:
        k = round(x, 3)
        if on(k):
            way = -step if label.startswith("Build-up") else step
            k = round(x + way, 3)
            if on(k) or k < -0.6 or (end is not None and k > end - 2):
                continue
        taken.append(k)
        out.append((k, label))
    out = sorted(out[:PADS] if cut else out)  # (cut=False: none taken off, ruled())
    room = PADS - len(out)
    out += sorted(hits, key=lambda p: (rank(p[1]), p[0]))[:max(room, 0)]
    return sorted(out)


LIFT = 3.0  # (dB: the bass steps up this much more on one line than the other, drop_line())


def lift(bass, L):
    """How far the bass steps up on line L (bars from 1.1): the 4 bars after it less the 4 before, medians; None
    where the curve doesn't reach. bass: bar -> dB or None."""
    if bass is None:
        return None
    after = [v for v in (bass(L + k) for k in range(4)) if v is not None]
    before = [v for v in (bass(L - k) for k in range(1, 5)) if v is not None]
    if len(after) < 2 or len(before) < 2:
        return None
    return float(np.median(after)) - float(np.median(before))


def drop_line(b, off=0, bass=None, heard=(), end=None):
    """The 8-bar line (bars from 1.1, counted from off; off a list: the song's own lines, starts()) a part at bar b belongs on (Dec 17 and 20: every
    cue on the lines; a Drop where the bass really hits off them, a dubstep or fake drop, goes on its line and the
    hit keeps a Drop Hit): its own when it's on one; else the nearer of the two around it, or the other where the
    bass steps up LIFT dB more there (bass: bar -> dB, a Drop's); on a tie the one a fresh look hears a drop nearer (heard: its
    drops' bars), else the later. Never past the song's end (end: its bars) nor before 1.1."""
    if isinstance(off, (list, tuple)):  # (its sections count each from their own drop; past its ends, by 8 on)
        lo = max((k for k in off if k <= b + 0.05), default=None)
        lo = off[0] - 8 * np.ceil((off[0] - b) / 8 - 0.01) if lo is None else lo if lo < off[-1] else lo + 8 * ((b + 0.05 - lo) // 8)
        hi = min((k for k in off if k > lo + 0.05), default=lo + 8)
    else:
        lo = off + 8 * ((b - off) // 8)
        hi = lo + 8
    if abs(b - lo) < 0.05:
        return lo
    if abs(b - hi) < 0.05:
        return hi
    if abs((b - lo) - (hi - b)) < 0.05:
        near = min(heard, key=lambda h: abs(h - b), default=None)
        on = lo if near is not None and abs(near - lo) < abs(near - hi) else hi
    else:
        on = lo if b - lo < hi - b else hi
    other = hi if on == lo else lo
    a, z = lift(bass, on), lift(bass, other)
    if a is not None and z is not None and z - a >= LIFT:
        on = other
    if end is not None and on > end - 2 and on == hi:  # (past the song's end: the line before)
        on = lo
    if on < 0:  # (Dec 20: never a line before 1.1, which can be before the song's start: an Intro at 1.1 on
        on = hi  # songs whose drops sit on the 7th bar's line went 1 bar early, to -1.8 s)
    return on


HIT = (0.9, 4.1)  # (bars between a Drop's line and where the bass really hit that keep a Drop Hit there: 1 to 4,
# either side; 4 is a tie the fresh look or the bass settles, drop_line())


def phase_of(drops, got, first, size):
    """(off, heard, end) for drop_line(), as ruled() counts a song's lines (Dec 19: from its real drops): off, the
    fresh look's own lines (got: points(), which reads the waveform; "lines") when its sections each count from their
    drop (Dec 25), its one line when its drops all sit on one, else 4 when most of
    these drops (bars from 1.1) sit 4 bars on, else 0 (1.1's); heard, the fresh look's drops; end, the song's end;
    all in bars from 1.1."""
    got = got or {}
    heard = [(p["s"] - first) / size for p in got.get("points") or [] if p["label"].split(" ")[0] == "Drop" and
             not p["label"].endswith("Hit")]
    end = (float(got["till"]) - first) / size if got.get("till") else None
    if got.get("lines"):
        return [round((k - first) / size, 2) for k in got["lines"]], heard, end
    fresh = [round(h) % 8 for h in heard if abs(h - round(h)) < 0.1]
    res = [round(b) % 8 for b in drops if abs(b - round(b)) < 0.1]
    off = fresh[0] if fresh and len(set(fresh)) == 1 else \
        4 if res and res.count(4) > res.count(0) and res.count(4) * 2 > len(res) else 0
    return off, heard, end


def curve(got, first, size):
    """The bass of each bar from points()'s "bass" (on rekordbox's clock from "bass0"), as bar (from 1.1) -> dB or
    None; None without it."""
    bass, at = got.get("bass"), got.get("bass0")
    if not bass or at is None or size <= 0:
        return None

    def f(x):
        i = int(round((first + x * size - float(at)) / size))
        v = bass[i] if 0 <= i < len(bass) else None
        return float(v) if isinstance(v, (int, float)) and np.isfinite(v) else None
    return f


UPS = (8, 16)  # (bars a Build-up sits before its Drop where the waveform doesn't say: never 3, 4 or 6; cuelearn.UPS)


def _gap(g):
    """A Build-up g bars before its Drop may be where the waveform has its build start (build()): 8 to FAR bars."""
    return 7.9 < g < FAR + 0.1


def spaced(pts, lo=0.5, end=None, heard=()):
    """Michael's rule (Dec 20, "it makes no sense to do build up 1 3 bars before drop 1") on [(bar, label)]: every
    Build-up sits exactly 8 or 16 bars before the Drop after it (its line, not a Drop hit 1 to 3 bars later), or on
    the bar the waveform has its build start (heard: build()'s bars, Dec 26). One at any other gap moves to 8 bars
    before (16 when it was nearer 16) where that line is free, after the drop before it
    and on lo or later (1.1 Bars is there); else the other of the two; else it goes. A Build-up with no Drop after it
    stays. Returns the list sorted."""
    pts = sorted(pts)
    head = lambda lab: lab.split(" ")[0]  # noqa: E731
    out = list(pts)
    for x, label in pts:
        if head(label) != "Build-up":
            continue
        drops = [y for y, lab in out if head(lab) == "Drop" and not lab.endswith("Hit")]
        d = next((y for y in drops if y > x + 0.01), None)
        if d is None or any(abs(d - x - g) < 0.1 for g in UPS) or _gap(d - x) and any(abs(x - k) < 0.1 for k in heard):
            continue
        before = max((y for y in drops if y < d - 0.01), default=None)
        floor = max(lo, before + 0.5 if before is not None else lo)
        out.remove((x, label))
        for g in sorted(UPS, key=lambda g: abs(d - x - g)):
            k = round(d - g, 3)
            if k >= floor - 1e-6 and (end is None or k <= end) and not any(abs(k - y) < LINE for y, _ in out):
                out.append((k, label))
                break
        out.sort()
    return sorted(out)


def off_lines(points, first, size, exempt=("Start",)):
    """The cues of a song's points (seconds) not on its 8-bar lines counted from first (bar 1.1, seconds; size: a bar)
    or 1 to 7 bars on from them for the whole song (phase()): [label]. A Drop hit, and what's in exempt, may be
    anywhere."""
    if not size:
        return []
    xs = [((p["s"] - first) / size, p["label"]) for p in points
          if not p["label"].endswith("Hit") and p["label"].split(" ")[0] not in exempt]
    best = []
    for r in range(8):
        bad = [lab for x, lab in xs if abs(((x - r + 4) % 8) - 4) > 0.1]
        best = bad if r == 0 or len(bad) < len(best) else best
    return best


def rank(lab):
    """Where a cue comes in FIRST (a first one counts with or without its number; Start, Intro and Outro have none)."""
    one = lab if lab in ("Start", "Intro", "Outro") or any(c.isdigit() for c in lab) else lab + " 1"
    return FIRST.index(one) if one in FIRST else len(FIRST)


def label(F, cuts, sure=None, step=None):
    """A part's name for each stretch between cuts (sure: names already known, None where not)."""
    st = {**STEP, **(step or {})}
    n = len(F)
    spans = [(a, b) for a, b in zip(cuts, cuts[1:] + [n])]
    # each stretch by its median bar (a fill or a gap bar at a phrase's end doesn't count)
    mid = np.array([np.median(F[a:b], 0) for a, b in spans])
    loud, bass, kick = mid[:, 0], mid[:, 1], mid[:, 3]
    top_bass, top_loud = np.percentile(bass, 90), np.percentile(loud, 90)
    is_sure = [bool(sure and sure[i]) for i in range(len(spans))]
    names = []
    for i, (a, b) in enumerate(spans):
        if is_sure[i]:
            names.append(sure[i])
            continue
        full = (bass[i] >= top_bass - st["drop_bass"] and loud[i] >= top_loud - st["drop_loud"]
                and kick[i] <= st["kick_drop"])
        names.append("Drop" if full else "Breakdown")
    # a build-up: the part (16 bars or fewer, rising, or with the low end pulsing) right before a drop that isn't one
    for i in range(len(spans) - 1):
        if names[i] != "Drop" and names[i + 1] == "Drop" and not is_sure[i]:
            a, b = spans[i]
            rise = F[b - 1, 0] - F[a, 0] if b - a > 1 else 0
            if b - a <= 16 or rise > 2 or kick[i] < kick[i + 1] * 0.8 or kick[i] > st["kick_drop"]:
                names[i] = "Build-up"
    # the start, before anything loud, is the Intro; the end, after the last drop, the Outro
    first = next((i for i, x in enumerate(names) if x in ("Drop", "Build-up")), len(names))
    for i in range(first):
        if not is_sure[i]:
            names[i] = "Intro"
    if names and not is_sure[0]:
        names[0] = "Intro"
    if st["intro"] == "entry" and first >= 2 and not any(is_sure[:first]):
        names[0] = "Start"  # bar 1 has its own cue: the Intro is where the beat comes in
    last = max((i for i, x in enumerate(names) if x == "Drop"), default=-1)
    if 0 <= last < len(names) - 1:
        for i in range(last + 1, len(names)):
            if not is_sure[i] and names[i] != "Build-up":
                names[i] = "Outro"
    elif last == len(names) - 1 and len(spans) > 3 and spans[-1][1] - spans[-1][0] >= 16:
        a, b = spans[-1]
        if st["outro"]:  # the song ends on its drop: the Outro is its last phrase of full sound
            full = [j for j in range(a, b) if F[j, 0] >= loud[last] - 3]
            cut = (full[-1] + 1 if full else b) - st["outro"]
            cut = a + int(round((cut - a) / 8)) * 8
        else:
            cut = b - 8 if F[b - 8:b, 0].mean() < loud[last] - 2 else None  # a long last drop that fades
        if cut is not None and a + 8 <= cut < b:
            spans.append((cut, b))
            names.append("Outro")
            cuts = cuts + [cut]
    return names, cuts


def anlz(path):
    """One of rekordbox's analysis files. Raises when it isn't there, can't be read or has lost its end (a file cut
    where a part ends looks whole: cues.anlz_short), never read as a song with no phrases."""
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox.anlz import AnlzFile
    import cues
    with open(path, "rb") as f:
        data = f.read()
    if cues.anlz_short(data):
        raise ValueError("cut short")
    return AnlzFile.parse(cues.uncued(data))


def rb_grid(dat):
    """rekordbox's beat grid from its .DAT: [(seconds on its clock, beat in bar 1-4)]."""
    tag = anlz(dat).get_tag("PQTZ")
    beats_, _, times = tag.get()
    return [(float(t), int(b)) for b, t in zip(beats_, times)]


def pssi_parts(ext, grid):
    """rekordbox's phrases: ([(seconds on rekordbox's clock, name or None)], mood) from its .EXT and its grid."""
    f = anlz(ext)
    if "PSSI" not in f.tag_types:
        return [], 0
    tag = f.get_tag("PSSI").content
    out = []
    for e in tag.entries:
        if 1 <= e.beat <= len(grid):
            out.append((grid[e.beat - 1][0], (HIGH if tag.mood == 1 else MIDLOW).get(e.kind)))
    return sorted(out), int(tag.mood)


def merge(names, starts, number=False):
    """One point where each part starts (the same part twice in a row is one); numbered: Drop, Drop 2... (number:
    Drop 1, Drop 2 where the song has more than one)."""
    out, seen, prev = [], {}, None
    for name, s in zip(names, starts):
        if name == prev:
            continue
        prev = name
        if name not in NAMES:  # (the song's start: the 1.1 Bars cue marks it)
            continue
        seen[name] = seen.get(name, 0) + 1
        if name in ("Intro", "Outro") and seen[name] > 1:
            continue
        out.append({"s": round(float(s), 3), "label": name if seen[name] == 1 else f"{name} {seen[name]}"})
    if number:
        many = {p["label"].split(" ")[0] for p in out if " " in p["label"]}
        for p in out:
            if p["label"] in many:
                p["label"] += " 1"
    return out


def analyse(path, pssi=None, grid=None, check=None, lead=None):
    """What placing the parts needs from a song, worked out once (place() is quick, so settings can be tried on it):
    each bar's sound ("F", from bars(): rekordbox's own downbeats where it has the song's grid, as your cues are on
    them; else the grid the song is shown and written with, grid: dj-tempo.json's, tempo.py; else The Crate's own
    count), where each bar starts on rekordbox's clock ("at"), rekordbox's phrases as [(bar, name or None)]. pssi:
    (ext, dat), rekordbox's analysis files for the song ("unread": they couldn't be read, or aren't there). check: a
    function (barear.bars()'s stay): where the bars the sound itself has are others, those ("gridoff": how far; "rbat":
    the grid's own). lead: the song's start, where it isn't the one its file says (smartedit.start)."""
    rb, parts, unread = None, [], False
    try:
        if pssi and pssi[1]:
            rb = rb_grid(pssi[1]) or None
            parts = pssi_parts(pssi[0], rb)[0] if rb and pssi[0] else []
    except Exception:
        unread = True
    g, W = beats.analyse(path)
    if lead is not None:
        g["lead"] = lead
    late = beats.LATE + g["lead"]
    starts, P = bars(g)
    at = [s + late for s in starts]
    bar = 4 * P
    downs = [t for t, k in rb if k == 1] if rb else []
    if len(downs) > 8:  # rekordbox's downbeats, on its clock: its grid is the one its decks play by
        at = downs
        starts = [t - late for t in downs]
        bar = 4 * (rb[-1][0] - rb[0][0]) / max(len(rb) - 1, 1)  # (its bar too: its tempo can be half the detector's)
    elif grid and grid.get("bpm"):  # the grid the Cue Editor shows and the decks are written with (tempo.py)
        try:
            gd = [t for t, k in beats.times({"bar": 0, "lead": g["lead"], **grid, "secs": g["secs"]}, "rekordbox")
                  if k == 1]
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            gd = []
        if len(gd) > 8:
            at = gd
            starts = [t - beats.LATE - float(grid.get("lead", g["lead"])) for t in gd]  # (as cueedit.grid shows it)
            bar = 240 / float(grid["bpm"])
    keep = [i for i, s in enumerate(starts) if s < g["secs"] - P]
    starts, at = [starts[i] for i in keep], [at[i] for i in keep]
    heard = None
    if check:
        import barear
        heard = barear.bars(path, W, starts, at, parts, lambda old, new: check(g["lead"], old, new))
    if heard:
        F = profile(W, heard["starts"], g["secs"])
        return carried({"F": F, "at": heard["at"], "parts": heard["parts"],
                        "named": bool(heard["parts"]) and all(n for _, n in heard["parts"]),
                        "bar": round(heard["tempo"] or bar, 4), "lead": g["lead"], "rb": len(downs) > 8,
                        "unread": unread, "gridoff": [heard["beats"], heard["ms"]], "rbat": at})
    F = profile(W, starts, g["secs"]) if starts else np.zeros((0, 4))
    marks = []
    for t, name in parts:  # each phrase on the bar it starts in (a fraction of a bar where the grid moved since)
        if at:
            marks.append((barpos(t, at), name))
    return carried({"F": F, "at": at, "parts": marks, "named": bool(parts) and all(n for _, n in parts),
                    "bar": round(bar, 4), "lead": g["lead"], "rb": len(downs) > 8, "unread": unread})


def carried(song):
    """An analysed song with its bars carried back to the start, as smartedit.bar and the Cue Editor count bar 1.1
    (the first downbeat within 20 ms of 0 s or after it): a whole bar before the first one heard gets the first one's
    sound, so the 8-bar lines, the bars learnt from your cues (cuelearn.barno) and the bar numbers in cue names all
    count from the same 1.1. "Rezz - Edge" heard from 2.1 (rekordbox's first phrase from 1.1) had its cues on 2, 10,
    18. Not where rekordbox's first phrase starts half a bar early (anchor(): its grid is off the music)."""
    F, at, parts = song["F"], list(song["at"]), song.get("parts") or []
    if len(at) < 2 or len(F) == 0 or at[1] <= at[0] or anchor(parts):
        return song
    size, k = at[1] - at[0], 0
    while at[0] - (k + 1) * size >= -0.02:
        k += 1
    if not k:
        return song
    return dict(song, F=np.vstack([np.repeat(F[:1], k, axis=0), F]),
                at=[round(at[0] - (k - j) * size, 4) for j in range(k)] + at, parts=[(x + k, nm) for x, nm in parts])


def place(song, step=None):
    """The parts of an analysed song (analyse()), with these settings (STEP's where not given): [{"s", "label"}]."""
    st = {**STEP, **(step or {})}
    if st["grid"] == "phrase":
        return phrased(song, st)
    F, at, parts = song["F"], song["at"], song["parts"]
    if not len(F):
        return []
    cuts, best = boundaries(F, st)
    sure = None
    if parts:  # rekordbox's phrase starts, onto the 4-bar grid where one is near (its phrases count from its grid)
        rb, names = [], []
        for x, name in parts:
            b = int(round(x))
            on = best + 4 * int(round((x - best) / 4))
            if abs(on - x) <= st["snap"]:
                b = on
            b = max(0, min(b, len(F) - 1))
            if rb and b <= rb[-1]:
                continue
            rb.append(b), names.append(name)
        if rb[0] != 0:
            rb, names = [0] + rb, [None] + names
        if st["cuts"] == "both":
            near = lambda c: any(abs(c - r) < st["gap"] for r in rb)
            rb2 = sorted(set(rb) | {c for c in cuts if not near(c)})
            names = [names[rb.index(c)] if c in rb else None for c in rb2]
            rb = rb2
        cuts = rb
        keep = {"all": NAMES, "ends": ("Intro", "Outro"), "none": ()}[st["names"]]
        sure = [n if n in keep else None for n in names]
        if song.get("named") and st["names"] == "all" and st["cuts"] == "rb":
            return merge(names, [at[c] for c in cuts], st["number"])  # rekordbox named every part: as they are
    names, cuts = label(F, cuts, sure, st)
    return merge(names, [at[c] for c in cuts], st["number"])


def on_yours(own):
    """barear.bars()'s stay: two or more of your cues on the grid's bar lines and more than on the ones heard, and the
    grid's it is. An error when your cues can't be read just now (Once.failed): the grid's, too."""
    def stay(lead, old, new):
        try:
            mine = [float(s) for s in own(lead)] if own else []
        except Exception:
            return True
        near = lambda at: sum(np.abs(np.asarray(at) - s).min() < 0.03 for s in mine)  # noqa: E731
        return near(old) >= 2 and near(old) > near(new)
    return stay


def points(path, pssi=None, step=None, grid=None, own=None, mine=False, lead=None):
    """The song's parts in time order, on rekordbox's clock: {"points", "bar": a bar in seconds, "down": the first
    downbeat (bar 1), "lead": rekordbox's clock less ffmpeg's, "from": "rekordbox" (its phrases) or "sound", "early":
    what bar 1 went by (same_one())}. pssi: (ext, dat), rekordbox's analysis files for the song; grid: its settled
    grid (analyse()); own: your cues in it (by_yours()); mine: you set that grid yourself, so its bars are right (else
    "gridoff": [beats, ms] the song's own bars are later than its grid's). The parts start on downbeats. lead: as
    analyse()'s."""
    heard = analyse(path, pssi, grid, None if mine else on_yours(own), lead)
    song = by_yours(heard, own)
    pts = place(song, step)
    if (step or {}).get("start") and len(song["at"]) and not any(abs(p["s"] - song["at"][0]) < song["bar"] / 2
                                                                  or p["label"] == "Start" for p in pts):
        pts.insert(0, {"s": round(max(float(song["at"][0]), 0.0), 3), "label": "Start"})  # "1.1 Bars" (smartedit.name)
    out = {"points": pts, "bar": song["bar"], "lead": song["lead"], "from": "rekordbox" if song["parts"] else "sound"}
    out["early"] = ("" if not anchor(heard.get("parts") or []) or heard.get("rb") is False else
                    "music" if song is heard else "yours")
    if heard.get("gridoff"):
        out["gridoff"] = heard["gridoff"]
    if heard.get("unread"):  # (rekordbox's files of the song: find(); never saved)
        out["unread"] = True
    if len(song["F"]) and len(song["at"]):  # (each bar's bass, for ruled()'s Drop lines: drop_line(); never saved)
        out["bass"], out["bass0"] = [round(float(v), 1) for v in song["F"][:, 1]], round(float(song["at"][0]), 3)
    on = sections(song, step)
    if on:
        out["lines"] = on  # (for ruled() too, never saved)
    if len(song["at"]):
        out["till"] = round(float(song["at"][-1]) + float(song["bar"]), 3)  # (where the last bar ends: ruled())
        d = float(song["at"][0])
        if {**STEP, **(step or {})}["grid"] == "phrase" and len(song["at"]) > 1:  # (1.1 half a bar early: count from it)
            d += anchor(song.get("parts") or []) * (float(song["at"][1]) - d)
            if d < 0:
                d += float(song["at"][1]) - float(song["at"][0])
        out["down"] = round(d, 3)  # (bar numbers count from it: smartedit.bar)
    return out


from smartedit import grids, gridtag, on  # noqa: E402,F401 (the settled grid a song's points go by)


def by(e, path):
    """What points() goes by for a song: its settled grid, and the start that keeps (e: its dj-tempo.json entry)."""
    return {**on(e, path), **smartedit.start(e, path)}


FILE = "smart-cues.json"
CHECKS = 20.0  # seconds past its budget that find() still checks which bar 1 your cues say (same_one())
TRIES = 3  # runs a song cued before smartedit.FIX waits for its file or rekordbox's phrases before it stays as it is


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) and isinstance(got.get("songs"), dict) else {"songs": {}}
    except (OSError, ValueError):
        return {"songs": {}}


def save(dir, data):
    for s in (data.get("songs") or {}).values():  # (points()'s bass curve, its lines and "unread" are for working out only)
        if isinstance(s, dict):
            for k in ("bass", "bass0", "lines", "unread"):
                s.pop(k, None)
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(dir, FILE))


def remap(have, got):
    """A song worked out again whose smart cues The Crate put on the decks: each new point takes the id of the old
    one it replaces (the nearest of the same part, or another part right there), and notes where that was ("was"), so the cue The Crate
    put there moves and is renamed with it (cues.smart_fix); an old one with no new point is taken off ("gone"). A
    cue The Crate put that you then renamed or moved (on a deck or the page) is yours: it never matches, so it
    stays. New points beyond the old ones wait for a Fill on the page. Returns got, with ids and was."""
    import smartedit
    old = smartedit.ids(have)
    mine = smartedit.placed(have)
    old = [p for p in old if p["id"] in mine]
    look = have.get("look") or {}

    def shown(p):  # (the name its cue has: your name for the part where you gave one; the bar is matched either way)
        if p.get("name"):
            return p["name"]
        head, _, rest = p["label"].partition(" ")
        nm = (look.get(head) or {}).get("name") or head
        return f"{nm} {rest}" if rest else nm

    head = lambda p: p["label"].split(" ")[0]
    if "down" not in got:  # (bar numbers as its cues were named)
        got["bar"] = have.get("bar", got["bar"])
    near = 1.5 * float(got.get("bar") or have.get("bar") or 2.0)  # (another part only where the old one was)
    new = {**{k: have[k] for k in ("bars", "look", "barfmt") if k in have}, **got}  # (the names its cues get now)
    hit = lambda p: p["label"].endswith("Hit")  # noqa: E731  (a Drop Hit takes an old pad only once the parts have theirs)
    pairs = sorted(((hit(a), head(a) != head(b) or hit(a) != hit(b), abs(a["s"] - b["s"]), i, j)
                    for i, a in enumerate(got["points"]) for j, b in enumerate(old)
                    if head(a) == head(b) or abs(a["s"] - b["s"]) <= near))
    took, used = {}, set()
    for *_, i, j in pairs:
        if i not in took and j not in used:
            took[i] = j
            used.add(j)
    ids = {p["id"] for p in old} | {p["id"] for p in have.get("points") or [] if "id" in p}
    n = 0
    for i, p in enumerate(got["points"]):
        if i in took:
            b = old[took[i]]
            p["id"] = b["id"]
            if abs(b["s"] - p["s"]) < 0.005:  # (the same place, worked out a hair apart: its cue stays put)
                p["s"] = b["s"]
            was = [list(w) for w in b.get("was") or []]
            if abs(b["s"] - p["s"]) > 0.0005 or shown(b) != p["label"] or \
                    smartedit.shown(have, b, True) != smartedit.shown(new, p, True):
                # (its bar number counted afresh too, shown or not: a deck away while "Show the bar" was on has it)
                was = smartedit.gone_names(have, b)  # (every name its cue may have: bar on or off, earlier looks)
            if was:
                p["was"] = was
            continue
        while str(n) in ids:
            n += 1
        p["id"] = str(n)
        ids.add(p["id"])
    gone = [list(w) for w in have.get("gone") or []]
    for j, b in enumerate(old):
        if j not in used:
            gone += smartedit.gone_names(have, b)
    if gone:
        got["gone"] = gone
    got["put"] = sorted(b["id"] for b in old if b["id"] in {p["id"] for p in got["points"]})
    got["rev"] = have.get("rev", 0) + 1  # (Serato's copies follow an edit)
    got["moved"] = got["rev"]  # (an edit of yours on the page counts past this)
    got["lead"] = have.get("lead", got["lead"])  # (as its cues were put)
    return got


def ruled(have, got, step=None):
    """Michael's rule (Dec 15) on a song's smart cues as they are, for a song a fresh look would hear worse (it
    would lose a drop): each Drop (and its Hit) stays where it is; the Build-up before it moves to the 8 bars
    before it (or where the fresh look has its build start, build(), Dec 19 and 26), and one goes there when it has
    none, all
    numbered in song order (renumber()); the Intro goes on 9.1 when the first drop is 24 bars in or more (1.1 then the Start); a Breakdown
    from got (the fresh look) is added between two drops only where got hears both drops there too (within 2 bars).
    Only the cues The Crate put; no cue is taken off; points an older look left waiting for a Fill
    (never on a deck) go, as in a redo. Returns points for remap(), as points() would
    (new ones wait for a Fill), or None."""
    import smartedit
    st = {**STEP, **(step or {})}
    if st.get("up") not in UPS:
        st["up"] = 8
    size = float(have.get("bar") or 0)
    mine = smartedit.placed(have)
    pts = [{k: v for k, v in p.items() if k in ("s", "label", "name")} for p in smartedit.ids(have) if p["id"] in mine]
    others = [p for p in smartedit.ids(have) if p["id"] not in mine]  # (yours: no Build-up added on one, nor where
    # one of yours leads to that drop)
    if size <= 0 or not pts:
        return None
    first = smartedit.down(have)
    while first - size >= -0.02:
        first -= size
    x = lambda p: (p["s"] - first) / size  # noqa: E731 (0 = 1.1)
    head = lambda p: p["label"].split(" ")[0]  # noqa: E731
    drops = sorted((p for p in pts if head(p) == "Drop" and not p["label"].endswith("Hit")), key=x)
    # Dec 17, the hard rule: every cue on the 8-bar lines; since Dec 19 counted from the song's real drops (phase():
    # the fresh look's, which reads the waveform, when its drops all sit on one line, or its sections' own; else as before: 1.1's, or 4 bars
    # on when most of these drops sit there); a drop off them goes to its line (drop_line(): the nearest, or the one
    # the bass steps up on; Dec 20), and where it really hit stays as its Drop hit when it came 1 to 4 bars either
    # side of that line and a pad is free
    off, heard0, end = phase_of([x(d) for d in drops], got, first, size)  # (the song's lines, its end)
    bass = curve(got, first, size)  # (the waveform's bass: which line a Drop off them belongs on, drop_line())
    hits = []
    for p in pts:
        if p["label"].endswith("Hit") or head(p) == "Start":
            continue
        b = x(p)
        on = drop_line(b, off, bass if head(p) == "Drop" else None, heard0, end)
        if abs(b - on) < 0.05:
            continue
        hit = p["label"] + " Hit" if " " in p["label"] else "Drop 1 Hit"  # (as phrased() names it)
        if head(p) == "Drop" and HIT[0] < abs(b - on) < HIT[1] and not any(q["label"] == hit for q in pts):
            hits.append({"s": p["s"], "label": hit})  # (where the bass really hits, 1 to 4 bars either side of
            # its line: a Drop Hit, on a pad left free only, lines())
        p["s"] = round(first + on * size, 3)
    near = lambda b, but=None: any(abs(x(q) - b) < 1 and q is not but for q in pts)  # noqa: E731
    told, built = {}, []  # (how far the fresh look, which reads the waveform, puts each drop's Build-up: build())
    for p in got.get("points") or []:
        if head(p) == "Drop" and not p["label"].endswith("Hit"):
            bu = max((q for q in got["points"] if head(q) in ("Build-up", "Drop") and not q["label"].endswith("Hit")
                      and q["s"] < p["s"]), key=lambda q: q["s"], default=None)
            if bu is not None and head(bu) == "Build-up" and _gap((p["s"] - bu["s"]) / size):
                told[round((p["s"] - first) / size)] = round((p["s"] - bu["s"]) / size)
    for i, d in enumerate(drops):  # (Dec 19: every Drop has its Build-up before it, where there's room)
        lo = x(drops[i - 1]) if i else -1.0
        gap = next((g for b, g in told.items() if abs(b - x(d)) <= (1 if g in UPS else 0.1)), st["up"])
        if x(d) - gap <= lo + 0.5 or x(d) - gap < 7.5:
            gap = 8  # (no room for more)
        at = x(d) - gap
        built.append(at)
        if at <= lo + 0.5 or at < 0.5:  # (the drop before, or the song's start, is there)
            continue
        ups = [p for p in pts if head(p) == "Build-up" and lo + 0.5 < x(p) < x(d) - 0.5]
        if ups:
            b = max(ups, key=x)
            if near(at, b) and gap == 8 and x(d) - 16 > lo + 0.5 and x(d) - 16 >= 0.5 and not near(x(d) - 16, b):
                gap, at = 16, x(d) - 16  # (8 bars before is taken: 16, still on the lines)
            if not near(at, b):
                b["s"] = round(d["s"] - gap * size, 3)
            continue  # (one still 3, 4 or 6 bars before its Drop: spaced() below moves it, or it goes)
        down = next((q for q in pts if head(q) == "Breakdown" and abs(x(q) - at) < 0.05), None)
        if down is not None:  # (8 bars between two drops: the next one's Build-up)
            down["label"] = "Build-up"
        elif not near(at) and not any(abs(x(q) - at) < 1 or head(q) == "Build-up" and lo + 0.5 < x(q) < x(d) - 0.5
                                      for q in others):  # (new: waits for a free pad, ahead of the others when it's Drop 1's, cues.importance)
            pts.append({"s": round(d["s"] - gap * size, 3), "label": "Build-up"})
    new = []
    if drops and st["nine"] and (any(abs(k - 8) < 0.1 for k in off) if isinstance(off, list) else not off) and x(drops[0]) >= 23.5 and not near(8):
        one = next((p for p in pts if abs(x(p)) < 0.5 and head(p) in ("Intro", "Start")), None)
        if one is not None and head(one) == "Intro":  # (that cue moves to 9.1 and 1.1 is the Start, as points())
            one["s"] = round(first + 8 * size, 3)
            new.append({"s": round(first, 3), "label": "Start"})
        else:
            new.append({"s": round(first + 8 * size, 3), "label": "Intro"})
    heard = [(p["s"] - first) / size for p in got.get("points") or [] if head(p) == "Drop" and
             not p["label"].endswith("Hit")]
    for p in got.get("points") or []:
        b = (p["s"] - first) / size
        lo = [d for d in drops if x(d) < b - 7.5]
        hi = [d for d in drops if x(d) > b + 7.5]
        if head(p) != "Breakdown" or not lo or not hi or near(b) or \
                any(head(q) == "Breakdown" and x(lo[-1]) < x(q) < x(hi[0]) for q in pts + new):
            continue
        if all(any(abs(h - x(d)) <= 2 for h in heard) for d in (lo[-1], hi[0])):
            new.append({"s": round(first + drop_line(b, off, None, heard0, end) * size, 3), "label": "Breakdown"})
    k = sum(1 for q in pts if head(q) == "Breakdown")
    for q in sorted(new, key=lambda q: q["s"]):
        if q["label"] == "Breakdown":
            k += 1
            q["label"] = f"Breakdown {k}" if st["number"] or k > 1 else "Breakdown"
    nine = [q for q in new if q["label"] in ("Start", "Intro")]  # (always: a Fill puts what has no pad on a memory cue)
    new = nine + [q for q in new if q not in nine][:max(PADS - len(pts) - len(nine), 0)]
    every = pts + new + hits
    renumber(every, st["number"])
    kept = spaced(lines([(x(q), q["label"]) for q in every], end, cut=False), 0.5, end, built)  # (Dec 20)
    out = [next(q for q in every if q["label"] == lab and abs(x(q) - b) < 0.01) if any(
        q["label"] == lab and abs(x(q) - b) < 0.01 for q in every) else {"s": round(first + b * size, 3), "label": lab}
        for b, lab in kept]
    for q in out:  # (never before the song's start, as points() puts them: no deck can hold a cue there)
        q["s"] = max(q["s"], 0.0)
    out = {"points": sorted(out, key=lambda q: q["s"]), "bar": have["bar"], "lead": have.get("lead", 0)}
    out.update({k: have[k] for k in ("down", "from", "early") if k in have})
    return out


def renumber(pts, number=False):
    """Michael's numbering, in song order (Dec 19: "it gave me build up 1 after drop 1 that make no sense"): the
    Drops 1, 2, 3...; each Build-up the number of the Drop it leads to (the last one before it; another keeps its
    name); a Drop hit its nearest Drop's; the Breakdowns in turn. A first one has no number unless you number yours
    (number) or that kind's first is numbered already ("Drop 1"). In place."""
    pts = sorted(pts, key=lambda p: p["s"])
    head = lambda p: p["label"].split(" ")[0]  # noqa: E731
    ones = {head(p) for p in pts if p["label"].endswith(" 1") or p["label"].endswith(" 1 Hit")}
    name = lambda kind, k: f"{kind} {k}" if number or k > 1 or kind in ones else kind  # noqa: E731
    drops = [p for p in pts if head(p) == "Drop" and not p["label"].endswith("Hit")]
    for k, d in enumerate(drops, 1):
        d["label"] = name("Drop", k)
    downs = [p for p in pts if head(p) == "Breakdown"]
    for k, d in enumerate(downs, 1):
        d["label"] = name("Breakdown", k)
    for p in pts:  # (a Hit is its nearest Drop's: the one before, or the one just after when the bass hit early)
        if p["label"].endswith("Hit"):
            d = sorted([q for q in drops if q["s"] <= p["s"] + 0.01][-1:] + [q for q in drops if q["s"] > p["s"] + 0.01][:1],
                       key=lambda q: abs(q["s"] - p["s"]))
            if d:
                p["label"] = (d[0]["label"] if " " in d[0]["label"] else "Drop 1") + " Hit"
    ups = [p for p in pts if head(p) == "Build-up"]
    for k, d in enumerate(drops, 1):
        lead = [u for u in ups if u["s"] < d["s"] and (k == 1 or u["s"] > drops[k - 2]["s"])]
        if lead:
            lead[-1]["label"] = name("Build-up", k)


def rerun(have, got, lock=(), step=None, his=()):
    """A cued song worked out again once after VERSION was raised (smartedit.redo_due): as remap(), but only the
    cues The Crate put that are still as it put them follow; lock: the ids of the ones a deck shows you renamed,
    moved or took off (cues.smart_lock), and the ones the page did (smartedit.his()) stay exactly as they are, each
    noted as yours ("you"; "deck" too for a deck's word), and no new point goes within a bar and a half of one, nor of one you took off on the
    page ("cut"). A fresh look that hears fewer drops
    than the cues there now keeps them (ruled()). Returns the song's new points as remap() does, with "fill": the
    new points' ids for the empty pads (only a song with none of yours but one on its start: cues.smart_place), or
    None when nothing of
    The Crate's is left to move. his: your own cues on the decks [(seconds, name, colour)]: no point goes where
    one is, nor one of the same part within 8 bars of it ("1.1Bars" and "1.1 Bars" are one name)."""
    import cuelearn, smartedit
    mine = smartedit.placed(have)
    pts = smartedit.ids(have)
    deck = {p["id"] for p in pts if p["id"] in mine and p["id"] in set(lock) and not smartedit.his(have, p)}
    locked = deck | {p["id"] for p in pts if p["id"] in mine and smartedit.his(have, p)}
    free = mine - locked
    if not free:
        return None
    head = lambda p: p["label"].split(" ")[0]  # noqa: E731
    drops = lambda ps: sum(1 for p in ps if head(p) == "Drop" and not p["label"].endswith("Hit"))  # noqa: E731
    part = {**have, "put": sorted(free)}  # (remap and ruled() take only these; the locked ones keep their ids)
    keep = [dict(p, you=True, **({"deck": True} if p["id"] in deck else {})) for p in pts if p["id"] in locked]
    # (a deck's word, "deck": smartedit.his() takes it as yours from then on; the page's are known by their edit)
    cut = [c[0] for c in have.get("cut") or []]  # (ones you took off on the page: yours too, never put back)
    near = 1.5 * float(have.get("bar") or got.get("bar") or 2.0)
    size = float(have.get("bar") or got.get("bar") or 2.0)
    kind = lambda p: "Hit" if p["label"].endswith("Hit") else head(p)  # noqa: E731
    yours = [(float(t), cuelearn.kinds(n, cuelearn.code(c))) for t, n, c in his] + \
        [(p["s"], {kind(p)}) for p in keep]
    clash = lambda p: any(abs(p["s"] - t) <= smartedit.SAME_S or  # noqa: E731  (one there already, or the same
                          kind(p) in k and abs(p["s"] - t) < 7.75 * size for t, k in yours)  # part within 8 bars)
    clear = lambda g: dict(g, points=[p for p in g.get("points") or [] if all(  # noqa: E731
        abs(p["s"] - k["s"]) > near for k in keep) and all(abs(p["s"] - s) > near for s in cut) and not clash(p)])
    if drops(clear(got)["points"]) < drops([p for p in pts if p["id"] in free]):  # (it would lose a drop: counted
        got = ruled(part, got, step) or got  # without the ones heard where yours are)
    got = clear(got)
    out = remap(part, got)
    new = [p["id"] for p in out["points"] if p["id"] not in {q["id"] for q in pts}]
    was = {str(w[1]).split(" ")[0] for w in have.get("gone") or []}  # (parts taken off before: by you on the page
    # before "cut" was kept, or by an earlier redo; the two can't be told apart: not put back, on any deck, now or
    # when one is plugged in later)
    own = lambda p: head(p) == "Build-up" and any(  # noqa: E731 (a Drop's own Build-up, Dec 19: always, as phrased)
        head(q) == "Drop" and not q["label"].endswith("Hit") and _gap((q["s"] - p["s"]) / size)
        for q in out["points"])
    out["points"] = sorted([p for p in out["points"] if not (p["id"] in new and head(p) in was and not own(p))] +
                           keep, key=lambda p: p["s"])
    out["put"] = sorted(set(out["put"]) | locked)
    start = smartedit.down(have)  # (a cue of yours on the song's start, as "1.1Bars", is no cue of yours for the
    # empty pads (smartedit.none_own()): "Capochino - Tipsy"'s redo left its Drop 2 Hit off with 3 pads free, Dec 19)
    mid = [k for k in keep if k["s"] - start > smartedit.start_tol(have.get("bar")) + 0.05]  # (as none_own() counts one)
    out["fill"] = [] if mid or cut else sorted(p["id"] for p in out["points"] if p["id"] in new)
    return out


KEEP = ("placed", "noroom", "asked", "kept", "gone", "cut", "off", "rev", "srev", "barfmt", "wf", "labeled",
        "touched")  # what stays when a song is worked out again
MOVE = ("done", "look", "looks", "bars", "srev")  # and when the cues The Crate put move with it
LATE = ("redlate", "latewas", "latehist")  # an earlier redo's write still owed to a USB (cues.sync)



def cued(song):
    """True once The Crate has put the song's smart cues on a deck: from then on only you change them (the Cue
    Editor, or redo() when you ask for it), never a sync, a new VERSION, Learn or a Redo of many songs
    (smartedit.on_deck)."""
    return smartedit.on_deck(song)


def by_ear(got):
    """True when points came from the sound for want of rekordbox's phrases, which may be readable next run. Not so
    where the phrases were read and the sound had the last word ("gridoff": rekordbox's grid is off it)."""
    return got.get("from") != "rekordbox" and (not got.get("gridoff") or bool(got.get("unread")))


def phrases_later(got, have, pssi):
    """True when a redo you ask for waits: rekordbox's phrases of the song are there but can't be read just now
    ("unread", taken off got), and its points weren't worked out from the sound before. Files that aren't there
    (rekordbox cleaned them up, or never made them) don't come back by waiting: the sound says it then."""
    unread = got.pop("unread", None)
    if not unread or not all(p and os.path.exists(p) for p in pssi or ("",)):
        return False
    return not have.get("points") or have.get("from", "rekordbox" if have.get("rb") else "sound") == "rekordbox"


def redo(dir, src, rel, pssi=None, data=None, hold=False):
    """Works one song out again now, with the settings learnt, because you asked (the Cue Editor, after "are you
    sure"): the smart cues The Crate put move and are renamed to the new parts (remap; ones you edited on the page
    too), ones with no new part are taken off at the next update; cues you set yourself are never touched. Returns
    the song's new entry (saved), or None when the file or your cues can't be read or it has no parts (a cued song then stays as
    it was). hold: its cues stay and only the rule moves them (ruled()), for a song a fresh look would hear worse."""
    data = data or load(dir)
    have = data["songs"].get(rel) or {}
    path = os.path.join(src, rel)
    try:
        size = os.stat(path).st_size
        try:
            step = learnt(dir, rel)
        except Exception:
            step = {}
        mine = Once(yours_at(dir, rel))
        got = points(path, pssi, step, own=mine, **by(grids(dir).get(rel), path))
    except Exception:
        return None
    if mine.failed or phrases_later(got, have, pssi):  # (your cues, or rekordbox's phrases, can't be read just now)
        return None
    if hold:  # (its drops stay: Michael's rule on the cues as they are, ruled())
        got = ruled(have, got, step) if cued(have) else None
        if got is None:
            return None
        got = remap(have, got)
        if len(got.get("gone") or []) > len(have.get("gone") or []):  # (never: every cue it had is in got)
            return None
        keep = {k: v for k, v in have.items() if k in KEEP + MOVE}
        gs = gridtag(grids(dir).get(rel), path)
        song = {**keep, **got, "v": VERSION, "size": size, "rb": bool(pssi), "gs": gs, "re": VERSION}
        song["rst"] = json.dumps(step, sort_keys=True) if step else ""  # (the style of this redo, smartedit.older)
        if step:  # (no "pst": a Replace works the song out afresh)
            song["st"] = json.dumps(step, sort_keys=True)
        data["songs"][rel] = song
        save(dir, data)
        return song
    if cued(have) and not got["points"]:  # (nothing found: its cues stay as they are, still known as ours)
        return None
    keep = {k: v for k, v in have.items() if k in KEEP}
    if cued(have) and have.get("points"):
        got = remap(have, got)
        keep.update({k: have[k] for k in MOVE if k in have})
    gs = gridtag(grids(dir).get(rel), path)
    song = {**keep, **got, "v": VERSION, "size": size, "rb": bool(pssi), "gs": gs, "pgs": gs, "re": VERSION,
            "pst": json.dumps(step, sort_keys=True) if step else ""}  # (the settings these points were worked out with)
    if step:
        song["st"] = json.dumps(step, sort_keys=True)
    data["songs"][rel] = song
    save(dir, data)
    return song


def fresh(dir, src, rel):
    """The song's parts as the setter works them out now, with the settings learnt and rekordbox's phrases (Replace
    all cues, in the Cue Editor): the ones worked out already when they still are, else worked out now; nothing is
    saved. {"points", "bar", "lead"}. An error when your cues can't be read just now (as redo()'s None)."""
    have = load(dir)["songs"].get(rel) or {}
    try:
        step = learnt(dir, rel)
    except Exception:
        step = {}
    # ("pst", not "st": find() moves "st" on for a song already cued without working its points out again)
    path = os.path.join(src, rel)  # ("pgs": the grid they were worked out on, as "pst" the settings)
    import cuelearn
    mine, got = Once(yours_at(dir, rel)), []

    def pssi():  # (it reads rekordbox's whole library: once at most, and not at all for points that need no check)
        if not got:
            got.append(cuelearn.pssi_of(src, [rel]).get(rel))
        return got[0]
    if have.get("points") and have.get("v") == VERSION and have.get("rb") and \
            have.get("pst") == (json.dumps(step, sort_keys=True) if step else "") and \
            have.get("pgs", "") == gridtag(grids(dir).get(rel), path) and \
            not smartedit.early(have, grids(dir).get(rel), path):
        ok = same_one(have, pssi, mine)
        if ok is None and not mine.failed:  # (the phrases missing, or your cues? only the first keeps the points)
            try:
                mine(have.get("lead"))
            except Exception:
                pass  # (mine.failed)
        if mine.failed:
            raise OSError("your cues can't be read just now")
        if ok or ok is None and not have.get("stale"):  # (known to be from another bar 1: only once they're told to
            # be right again)
            return {k: have[k] for k in ("points", "bar", "lead", "down") if k in have}
    mine.failed = False
    new = points(path, pssi(), step, own=mine, **by(grids(dir).get(rel), path))
    if mine.failed or phrases_later(new, have, pssi()):
        raise OSError("your cues can't be read just now" if mine.failed else "rekordbox's phrases can't be read just now")
    return new


def find(dir, src, rels, pssi, budget=240.0, data=None, before=None, ahead=None, own=None):
    """Works out the parts of the songs not cued yet (or changed since, or worked out with other settings than the
    ones learnt since), for up to budget seconds; the rest next run ("stale" on one whose bar 1 changed). A song whose cues
    are in is never worked out again here, whatever changed (redo() does that, when you ask for it), except once after
    the fix (upgrade()): then, as in redo(), only the cues still as The Crate put them move and are renamed; yours are never touched. pssi:
    {rel: (ext, dat)} where rekordbox has analysed the song. before(data): run on the data just before it is saved
    (cues.smart_clear: the move and what it takes off land together). ahead(rel, song): run on a song cued before
    the fix just before it is worked out again (cues.py reads your cues then). own(rel, song, lead): your cues in the
    song, in seconds (lead: its MP3 lead as just heard, else the one saved), as the decks have them now (a sync: what the page shows is from the last one); without it, as the page
    shows them. Returns the data (saved)."""
    data = data or load(dir)
    songs = data["songs"]
    first = set(data.get("both") or [])  # (the songs the page asks about: worked out first)
    rels, wait = list(rels), None  # (wait: the first song put off; the next run goes on from it)
    at = rels.index(data["next"]) if data.get("next") in rels else 0
    rels = sorted(rels[at:] + rels[:at], key=lambda r: (r not in first, not due(songs.get(r) or {})))
    grid = grids(dir)
    import cuelearn, smartedit
    try:
        of = cuelearn.group_more(dir, src, rels)  # (a song added since the last Learn: its group's style too)
    except Exception:
        of = {}
    cache = {}

    def pick(rel):  # (the song's genre group's settings, else the overall ones: worked out once per group)
        g = of.get(rel)
        if g not in cache:
            try:
                cache[g] = learnt(dir, rel)
            except Exception:  # (a broken settings file: the built-in settings)
                cache[g] = {}
        return cache[g]
    t0, changed = time.time(), False
    for rel in rels:
        step = pick(rel)
        tag = json.dumps(step, sort_keys=True) if step else ""
        path = os.path.join(src, rel)
        try:
            st = os.stat(path)
        except OSError:
            if (songs.get(rel) or {}).get("again") is True:  # (Redo auto cues: its file gone, it's skipped, so the
                songs[rel]["again"] = "gone"  # redo can finish; a later Redo can take it again)
                changed = True
            continue
        have = songs.get(rel) or {}
        if have.get("again") is True and rel in cueedit.waiting(dir):  # (Redo auto cues: an edit of yours still on its
            have["again"] = "mine"  # way to the decks, made before the redo was asked for or since: the song is yours)
            songs[rel] = have
            changed = True
        if smartedit.backfill(have):  # (worked-out points never put on its deck: into its empty pads, once)
            songs[rel] = have
            changed = True
        if cued(have) and have.get("again") is True and not have.get("sure") and not smartedit.REDO_ON_DECK:
            have["again"] = "mine"  # (a Redo auto cues from before Dec 20 still waiting, never said yes to for this
            songs[rel] = have  # song on a deck: it's his, it stays exactly as it is, smartedit.on_deck)
            changed = True
        if not cued(have) and have.get("sure"):  # (a yes for a song on a deck: none now)
            have.pop("sure")
            songs[rel] = have
            changed = True
        rb, gs = bool(pssi.get(rel)), gridtag(grid.get(rel), path)
        same = have.get("v") == VERSION and have.get("st", "") == tag and have.get("gs", "") == gs \
            and not smartedit.relead(have, grid.get(rel), path)
        mine = Once((lambda lead=None, rel=rel, have=have: own(rel, have, lead)) if own is not None else yours_at(dir, rel))
        late, agree = time.time() - t0 > budget, None  # (agree: same_one(), asked once at most; it reads two small
        slow = time.time() - t0 > budget + CHECKS  # files, so also past the budget, for a while: a dry run has none)
        if same and have.get("size") == st.st_size and have.get("rb", rb) == rb and not due(have) and \
                not (have.get("again") is True and not cued(have)):  # (Redo auto cues on a song on no deck: afresh)
            early = have.get("early")
            agree = True if cued(have) or one_bar(have) else None if slow else same_one(have, pssi.get(rel), mine)
            if agree:
                if have.pop("stale", None) is not None:
                    have.pop("tries", None)
                    changed = True
                changed = changed or have.get("early") != early
                continue
            if agree is None and not late and have.get("tries", 0) + 1 < TRIES:  # (not to be told just now: on no
                have.update(stale=True, tries=have.get("tries", 0) + 1)  # deck till it is, or worked out afresh
                songs[rel] = have  # after TRIES runs)
                changed = True
                continue
        if cued(have) and not due(have):  # its cues are in: a new version, settings, grid or analysis changes nothing
            if int(have.get("v") or 0) < FIX:  # (kept as you edited them; a Replace works them out afresh, on the downbeat)
                have.pop("pst", None), have.pop("pgs", None)
            have.update(v=VERSION, size=st.st_size, rb=rb, gs=gs, **({"st": tag} if tag else {}))
            changed = True
            continue
        if late:  # (the rest next run; points your cues may say another bar 1 for, or from before rekordbox analysed
            # the song or its file changed, go on no deck till they're checked, smartedit.waiting)
            wait = wait or (rel if rel not in first and not due(have) else None)
            other = have.get("rb", rb) != rb or have.get("size", st.st_size) != st.st_size
            if not cued(have) and have.get("points") and not have.get("stale") and (other or not one_bar(have)):
                have["stale"] = True
                songs[rel] = have
                changed = True
            continue
        if cued(have):  # (worked out before FIX, or before VERSION was raised: once more, its cues The Crate put
            # and still as it put them follow)
            again = not upgrade(have)  # (smartedit.redo_due)
            lock = ahead(rel, have) if ahead is not None else None
            lock, his = lock if isinstance(lock, tuple) else (lock, ())  # (and your own cues on the decks)
            if have.get("again") is True and lock is None:  # (Redo auto cues: on no deck here any more, it's
                have["again"] = "gone"  # skipped, so the redo can finish; a later Redo can take it again)
                songs[rel] = have
                changed = True
                if not due(have):
                    continue
            if again and lock is None:  # (its cues on the decks couldn't be read: not now)
                continue
            if have.get("again") is True and (lock or have.get("touched") or
                                              any(smartedit.his(have, p) for p in smartedit.ids(have)) or
                                              not smartedit.none_own([float(c[0]) for c in his], have.get("points"),
                                                                     have.get("down"), have.get("bar"))):
                have["again"] = "mine"  # (Redo auto cues, smartedit.redo_ok: a cue of yours on a deck, or one of
                songs[rel] = have  # its own you changed there: the song stays exactly as it is, now and at any
                changed = True  # later Redo)
                if not due(have):
                    continue
            got, phrases = None, have.get("from", "rekordbox" if have.get("rb") else "sound") == "rekordbox"
            mine.failed = False
            if rb or not phrases:  # (cued from rekordbox's phrases: only with them again, not by ear)
                try:
                    got = points(path, pssi.get(rel), step, own=mine, **by(grid.get(rel), path))
                except Exception:  # (a file that couldn't be read just now)
                    got = None
            if got is not None and (mine.failed or phrases and by_ear(got)):
                got = None  # (your cues, or its phrases, unreadable now)
            if got is None and have.get("tries", 0) + 1 < TRIES:  # tried again next run
                have["tries"] = have.get("tries", 0) + 1
                changed = True
                continue
            if again:
                new = rerun(have, got, lock, step, his) if got and got["points"] else None
                if new is None:  # (nothing found, or every cue The Crate put is yours now: it stays exactly as it is)
                    have["re"], have["rst"] = VERSION, tag
                    if have.get("again") is True:
                        have.pop("again")
                    have.pop("tries", None)
                    songs[rel] = have
                    changed = True
                    continue
                song = {**{k: v for k, v in have.items() if k in KEEP + MOVE}, **new}
                song.pop("pst", None), song.pop("pgs", None)  # (kept by yours and the 8-bar rule, not as the setter
                # hears it now: a Replace works it out afresh, fresh())
                for k in LATE:  # (an older redo's late USB write goes with it: this redo starts clean, so its Undo
                    song.pop(k, None)  # puts the song back one version, not two)
                song["redid"] = json.loads(json.dumps({k: v for k, v in have.items() if k not in ("redid", "again") and k not in LATE}))
                # (as it was: the run that takes the move to the decks keeps it, so an Undo of that run puts it back,
                # cues.undo)
                if not song["fill"]:
                    song.pop("fill")
            elif got and got["points"]:
                song = {**{k: v for k, v in have.items() if k in KEEP + MOVE}, **remap(have, got)}
                song["pst"], song["pgs"] = tag, gs
                if song.get("done") and not song.get("cut"):  # (on a deck: the parts it hadn't had go in its empty
                    wait = sorted(p["id"] for p in song["points"] if p["id"] not in set(song.get("put") or []))
                    if wait:  # pads at the next run, as a redo's do, smartedit.backfill)
                        song["fill"] = wait
                if not song.get("put") and song.get("placed"):  # (none of the old ones matched: none on a deck now)
                    song["placed"] = 0
            else:  # (nothing found, or not now after TRIES runs: its cues stay as they were, not new work)
                song = have
                song.pop("pst", None), song.pop("pgs", None)  # (so a Replace or Learn works it out afresh: fresh() won't take these)
                song["old"] = True  # (from before the fix: they stay where they are, no new deck gets them)
                if song.get("again") is True:
                    song.pop("again")
            song.pop("tries", None)
            song["re"], song["rst"] = VERSION, tag  # (once: not again until VERSION is raised, or a new style is learnt)
            song.update(v=VERSION, size=st.st_size, rb=rb, gs=gs, **({"st": tag} if tag else {}))
            songs[rel] = song
            changed = True
            continue
        mine.failed = False
        try:
            got = points(path, pssi.get(rel), step, own=mine, **by(grid.get(rel), path))
        except Exception as e:  # a file that can't be decoded: said once, tried again when it changes
            got = {"points": [], "bar": 0, "lead": 0, "from": "", "error": str(e)[:200]}
        phrased = have.get("points") and have.get("size") == st.st_size and \
            have.get("from", "rekordbox" if have.get("rb") else "sound") == "rekordbox"
        n = have.get("tries", 0) + 1
        if n < TRIES and ((agree is False or phrased) and by_ear(got) or mine.failed and have.get("points")):
            have.update(stale=True, tries=n)  # (rekordbox's phrases, its library, the file or your cues can't be read
            songs[rel] = have  # just now: not by ear, or without yours, instead; again next run)
            changed = True
            continue
        keep = {k: v for k, v in have.items() if k in KEEP}
        songs[rel] = {**keep, **got, "v": VERSION, "size": st.st_size, "rb": rb, "gs": gs, "pgs": gs, "pst": tag,
                      "re": VERSION}  # (worked out now: no redo for this VERSION)
        if (mine.failed or got.get("unread")) and got["points"] and n < TRIES:  # (a new song: kept, on no deck till
            songs[rel].update(stale=True, tries=n)  # yours, and rekordbox's phrases, can be read)
            if got.get("unread"):  # (so it's worked out again, not taken as from them)
                songs[rel]["rb"] = False
        if have.get("again") is True and have.get("points"):  # (Redo auto cues on a song on no deck: as it was,
            songs[rel]["redid"] = json.loads(json.dumps(  # for its Undo, cues.undo)
                {k: v for k, v in have.items() if k not in ("redid", "again", "sure") and k not in LATE}))
        if tag:
            songs[rel]["st"] = tag
        changed = True
    if wait and wait != data.get("next"):
        data["next"], changed = wait, True
    if before is not None and before(data):
        changed = True
    if changed:
        save(dir, data)
    return data


def counts(data):
    """(songs that got smart cues, songs where some had no room)."""
    s = data.get("songs", {}).values()
    return sum(1 for x in s if x.get("placed")), sum(1 for x in s if x.get("noroom"))


if __name__ == "__main__":
    p = points(sys.argv[1], tuple(sys.argv[2:4]) if len(sys.argv) > 3 else None)
    for x in p["points"]:
        print(f"{int(x['s'] // 60)}:{x['s'] % 60:05.2f}  {x['label']}")
