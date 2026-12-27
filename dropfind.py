"""Where a song's two main drops are, for the drop layout (droplayout.py): the first Drop the auto cues have
(smartcues.phrased()), and the first one after a real breakdown (never a switch-up inside the first). It is sure only
when two more things say the same bar: the sound steps up to the song's fullest there and stays, and rekordbox starts
a phrase there. Else that drop is "not sure": it is listed, never set."""
import numpy as np

import smartcues

FULL = (2.2, 3.5)  # dB under the song's fullest 8 bars that still is a drop: loudness, bass
STEP = 4.0         # dB it steps up by (loudness and half the bass, 4 bars before against 4 after)
NEAR = 1.0         # dB more another bar within 4 may step up by where rekordbox starts a phrase on this one alone
REST = 6           # bars that aren't full between the first drop's part and the second main drop
PHRASE = 0.6       # bars a phrase may start from it (rekordbox's phrases can sit half a bar off a grid moved since)


def _level(F, i, n, c):
    got = F[max(0, i):max(0, i + n), c]
    return float(np.median(got)) if len(got) else -90.0


def steps(F):
    """(how much each bar steps up, is it the start of a full part, is the bar itself full)."""
    n = len(F)
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 30)  # (silence: 30 dB down, no lower)
    eight = np.array([[_level(D, i, 8, c) for c in (0, 1)] for i in range(n)])
    top = eight[:max(1, n - 7)].max(0)
    up = np.zeros(n)
    for i in range(4, n - 4):
        d = D[i:i + 4].mean(0) - D[i - 4:i].mean(0)
        up[i] = d[0] + d[1] / 2
    part = (eight[:, 0] >= top[0] - FULL[0]) & (eight[:, 1] >= top[1] - FULL[1])
    bar = (D[:, 0] >= top[0] - FULL[0] - 1) & (D[:, 1] >= top[1] - FULL[1] - 1)
    return up, part, bar


def _why(b, F, up, part, bar, starts, end):
    """What speaks against a drop on bar b ("" for nothing). end: the bar the next drop's own part starts."""
    n, on = len(F), lambda j: any(abs(x - j) <= PHRASE for x in starts)
    if not 4 <= b < n - 7:
        return "too near the song's start or end"
    if not starts:
        return "no phrases"
    if not on(b):
        return "phrases say another bar"
    near = [j for j in range(max(4, b - 4), min(n - 7, b + 5)) if j != b and part[j]]
    if not part[b] or up[b] < STEP:
        return "the sound doesn't drop there"
    if any(up[j] > up[b] + (0 if on(j) else NEAR) for j in near):
        return "the sound drops on another bar"
    for j in range(b + 5, min(end, n - 7)):  # (a fuller one before the breakdown: which of them is the drop?)
        if part[j] and up[j] >= STEP and F[j:j + 8, 0].mean() > F[b:b + 8, 0].mean() + 1:
            return "a bigger drop follows"
    return ""


def find(song, step=None):
    """{"D": .., "H": ..} for an analysed song (smartcues.analyse()): each {"bar": from 0, "sure": bool, "why"}, or
    None where the song has no such drop."""
    F, at, out = song["F"], song["at"], {"D": None, "H": None}
    if len(F) < 16:
        return out
    up, part, bar = steps(F)
    drops = [round(smartcues.barpos(p["s"], at)) for p in smartcues.phrased(song, {**smartcues.STEP, **(step or {})})
             if p["label"].startswith("Drop") and "Hit" not in p["label"]]
    if not drops:
        return out
    second = next((b for b in drops[1:] if sum(not bar[i] for i in range(drops[0] + 8, b)) >= REST), None)
    starts = [x for x, _ in song.get("parts") or []]
    for pad, b, end in (("D", drops[0], second or len(F)), ("H", second, len(F))):
        if b is not None:
            rest = next((i for i in range(b + 8, end) if not bar[i:i + 4].any()), end)
            why = _why(b, F, up, part, bar, starts, rest)
            out[pad] = {"bar": b, "sure": not why, "why": why}
    if second is None:  # (one drop only? where the sound is at its fullest again after a breakdown, it isn't sure)
        more = [i for i in range(drops[0] + 8, len(F) - 7) if part[i]
                and sum(not bar[j] for j in range(drops[0] + 8, i)) >= REST]
        if more:
            b = next((i for i in more if up[i] >= STEP), more[0])
            out["H"] = {"bar": b, "sure": False, "why": "the sound has another drop"}
    return out


def sure(got):
    """Is it sure of every drop the song has: both, or the only one? (Anything less changes nothing on the song.)"""
    return bool(got["D"] and got["D"]["sure"] and (not got["H"] or got["H"]["sure"]))


def note(song, step=None, off=False):
    """What the song's record keeps of it, for droplayout.lay() and the list of songs to check: {"D": [seconds, sure],
    "H": .., "sure": both or the only one}. off: its grid can't be trusted (or rekordbox's files couldn't be read)."""
    got = find(song, step)
    return {**{p: [round(float(song["at"][g["bar"]]), 3), bool(g["sure"] and not off)] for p, g in got.items() if g},
            "sure": sure(got) and not off}
