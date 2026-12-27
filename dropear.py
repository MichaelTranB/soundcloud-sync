"""What the music does after a spot, held against the song's Drop 1 (droplayout.py): another drop, where the song winds
down (its outro), or not clear. Only what's sure is said, by the loudness and the bass of whole bars: a drop comes in
from something quieter and is as loud as Drop 1; an outro is quieter than Drop 1 and never gets back to it. first():
the same for a song where no drop is known yet, held against its loudest bars."""
import numpy as np

import beats

LEVEL = (2.5, 3.0)  # dB (loudness, bass) under Drop 1: no further is as loud as it
RISE = (2.0, 3.0)   # dB over the 4 bars before it: either one, for a drop that comes in
DOWN = (4.0, 4.0)   # dB under Drop 1: both, for the song that winds down
BARS, LEAST = 8, 6  # the bars looked at after a spot, and how many there have to be
TOP = 16            # a song's loudest bars, where no drop is known yet


def levels(W, late, grid, i, n):
    """[loudness, bass] in dB of n bars (4 beats each) from beat i of a rekordbox grid ([ms]), those the song has."""
    out = []
    for b in range(i, i + 4 * n, 4):
        if b < 0 or b + 4 >= len(grid):
            continue
        s = W[max(0, int((grid[b] / 1000 - late) * beats.PER)):max(0, int((grid[b + 4] / 1000 - late) * beats.PER))]
        if len(s) >= beats.PER / 2:
            out.append([20 * np.log10(float(np.sqrt(np.mean(s[:, j] ** 2))) + 1e-6) for j in (1, 2)])
    return np.array(out).reshape(-1, 2)


def comes_in(W, late, grid, spot, now, sharp):
    """True when what's at the spot (its level now) comes in from something quieter: the 4 bars before it, and with
    sharp each of the last two (not so on a pad a bar or two into a drop)."""
    before = levels(W, late, grid, spot - 16, 4)
    return len(before) > 0 and bool((now - np.median(before, 0) >= RISE).any() and (
        not sharp or (now - before[-2:] >= RISE).any(1).all()))


def judge(W, late, grid, drop, spot, sharp=False):
    """"drop", "outro" or "" (not clear) for the spot. W: beats.slices(); late: seconds rekordbox's clock is ahead of
    them; grid: every beat [ms]; drop and spot: Drop 1's beat and the spot's (their number in grid).
    sharp: for a spot nobody said is a part of the song: a drop only where it comes in (comes_in)."""
    ref, now = levels(W, late, grid, drop, BARS), levels(W, late, grid, spot, BARS)
    if len(ref) < LEAST or len(now) < LEAST:
        return ""
    ref = np.median(ref, 0)
    low = np.median(now, 0) - ref
    if (low >= -np.array(LEVEL)).all():
        return "drop" if comes_in(W, late, grid, spot, low + ref, sharp) else ""
    if (low > -np.array(DOWN)).any():
        return ""
    rest = levels(W, late, grid, spot, len(grid) // 4) - ref
    up = (rest >= -np.array(LEVEL)).all(1)
    back = any(up[k:k + 4].all() for k in range(len(up) - 3))
    return "" if back else "outro"


def first(W, late, grid, one, spot):
    """"drop" when the song's first drop comes in at the spot, else "". one: its first downbeat (their number in grid)."""
    bars, now = levels(W, late, grid, one, len(grid) // 4), levels(W, late, grid, spot, BARS)
    if len(bars) < 2 * TOP or len(now) < LEAST:
        return ""
    ref, now = np.median(np.sort(bars, 0)[-TOP:], 0), np.median(now, 0)
    loud = (bars[:(spot - one) // 4] >= ref - LEVEL).all(1)
    if (now < ref - LEVEL).any() or not comes_in(W, late, grid, spot, now, True) or \
            any(loud[k:k + 4].all() for k in range(len(loud) - 3)):
        return ""
    return "drop"


def hear(path, grid, drop, spots, sharp=False, lead=None, one=0):
    """{spot: judge()'s answer} for one song file, first()'s when drop is None; one that can't be read is not clear."""
    try:
        W = beats.slices(beats.decode(path))
    except (OSError, ValueError):
        return {s: "" for s in spots}
    late = beats.LATE + (beats.lead(path) if lead is None else lead)
    return {s: first(W, late, grid, one, s) if drop is None else judge(W, late, grid, drop, s, sharp) for s in spots}
