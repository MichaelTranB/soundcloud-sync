"""Is a Soulseek file the song its playlist track is, by its sound? The track's own stream is fetched from SoundCloud
(yt-dlp, as the decks play it), and five-second pieces of it are looked for in the file. The names on a file say what
somebody typed; a remix's original, or another song under the same title, only shows in the sound.

  score(upload, file)  the share of the pieces the file holds, 0 to 1; None when it can't be told (too short, silence)
  any_speed(a, b)      the same at another speed: asked when next to nothing of it is found as it is
  of(dir, link, file)  the same, of a SoundCloud link: its stream is fetched first and is gone after

Measured on 110 Soulseek files kept for SoundCloud songs (Dec 25): four wrong songs at 0.0, one unclear at 0.44, the
rest at 0.67 and up. That compares the sound wave itself, which a copy a thousandth faster no longer matches (a
pitched upload, a pool version at another tempo), so before a file is called another song its picture is compared at
every speed 6% either way: how loud each pitch is, twenty times a second. 40 songs made 0.2 to 4.5% faster or slower,
with their pitch and without: every piece found; 250 pairs of different songs: one piece in eight at the most.

Needs numpy: the Mac's own Python runs this file with the analyser's (swap.PY). Nothing is sent anywhere.
Usage: streamheard.py score UPLOAD FILE
"""
import json, os, subprocess, sys, tempfile

RATE = 8000
PIECE = 5  # seconds
EVERY = 10  # a piece starts every 10 s ...
MOST = 24  # ... and further apart in a long one, so it's never more than this many
ALIKE = 0.6  # a piece this much like the file's sound is in it
OTHER = 0.25  # fewer of the pieces than this: it isn't the same sound
FETCH = 120  # seconds a song may take to come: a slow connection never holds a sync up for long
LONGEST = 900  # seconds of each that are compared: an hour's mix would take 3 GB of memory
FAINT = 100.0  # quieter than this (of 32,768, squared) is silence, or its two sides cancel each other out
WIN, HOP, BANDS = 1024, 400, 36  # the picture: this many samples, every 50 ms, in this many bands of pitch
STRETCH, LOOKS = 20, 8  # seconds of the picture looked for at each speed, and how many of them
SEEN = 0.7  # a stretch of the picture at least this like the file's is in it (songs of one style reach 0.65 at times)


def score(upload, file, tool=None):
    import numpy as np
    import swap
    tool = tool or swap.ffmpeg()
    if not tool:
        return None
    a, b = swap.pcm(upload, tool, LONGEST, RATE), swap.pcm(file, tool, LONGEST, RATE)
    n = PIECE * RATE
    if len(a) < n or len(b) < n:
        return None
    size = 1 << int(np.ceil(np.log2(len(b) + n)))
    B = np.fft.rfft(b, size)
    sums = np.concatenate([[0.0], np.cumsum(b * b)])
    loud = sums[n:] - sums[:-n]  # each stretch of the file's own energy
    if np.median(loud) < n * FAINT:
        return None
    last = len(a) / RATE - PIECE
    step = max(EVERY, last / MOST)
    got = []
    for i in range(int(last // step) + 1):
        x = a[int(i * step * RATE):][:n]
        x = x - x.mean()
        e = float(np.dot(x, x))
        if len(x) < n or e < n * FAINT:  # (silence, or near it: says nothing)
            continue
        c = np.fft.irfft(B * np.conj(np.fft.rfft(x, size)), size)[:len(loud)]
        # (upside down counts as well: some copies are)
        got.append(float((np.abs(c) / np.sqrt(np.maximum(loud, n * FAINT) * e)).max()))
    if len(got) < 2:
        return None
    part = sum(g >= ALIKE for g in got) / len(got)
    return part if part >= OTHER else max(part, any_speed(a, b))


def picture(x):
    """How loud each band of pitch is, every 50 ms (bands by moments)."""
    import numpy as np
    edges = np.geomspace(60, 3600, BANDS + 1) * WIN / RATE
    k = np.arange(WIN // 2 + 1)
    share = np.clip(np.minimum(k + .5, edges[1:, None]) - np.maximum(k - .5, edges[:-1, None]), 0, None)
    frames = np.lib.stride_tricks.sliding_window_view(x, WIN)[::HOP]
    return np.log((np.abs(np.fft.rfft(frames * np.hanning(WIN), axis=1)) ** 2) @ share.T + 1e3).T


def any_speed(a, b):
    """The share of a's stretches found in b at the one speed that finds the most of them, 6% slower to 6% faster.
    0 when either is shorter than a stretch."""
    import numpy as np
    n = STRETCH * RATE // HOP
    if min(len(a), len(b)) < WIN + (n + 5) * HOP:
        return 0.0
    A, B = picture(a), picture(b)
    B = B - B.mean(1, keepdims=True)
    size = 1 << int(np.ceil(np.log2(B.shape[1] + n * 1.1)))
    F = np.fft.rfft(B, size, axis=1)
    sums = np.concatenate([np.zeros((BANDS, 1)), np.cumsum(B, 1)], 1)
    squares = np.concatenate([[0.0], np.cumsum((B * B).sum(0))])
    starts = np.unique(np.linspace(0, A.shape[1] - n - 1, LOOKS + 2)[1:-1].astype(int))
    best = 0.0
    for speed in np.arange(0.94, 1.0601, 0.005):
        m = int(n / speed)
        if m > B.shape[1]:
            continue
        at = np.arange(m) * speed
        i = np.minimum(at.astype(int), n - 1)
        off, found = at - i, 0
        for s in starts:
            x = A[:, s:s + n + 1]
            x = x[:, i] * (1 - off) + x[:, i + 1] * off
            x = x - x.mean(1, keepdims=True)
            c = np.fft.irfft((F * np.conj(np.fft.rfft(x, size, axis=1))).sum(0), size)[:B.shape[1] - m + 1]
            mean = sums[:, m:] - sums[:, :-m]
            loud = squares[m:] - squares[:-m] - (mean * mean).sum(0) / m
            found += float((c / np.sqrt(np.maximum(loud, 1e-3) * max(float((x * x).sum()), 1e-3))).max()) >= SEEN
        best = max(best, found / len(starts))
    return best


def ready():
    """What the measuring needs is here (ffmpeg, numpy), so a song isn't fetched for nothing."""
    import importlib.util
    import swap
    return bool(swap.ffmpeg() and (swap.PY or importlib.util.find_spec("numpy")))


def measure(upload, file):
    """score(), from the Mac's own Python: in the analyser's (numpy), or here when numpy is here."""
    import swap
    try:
        import numpy  # noqa: F401
        return score(upload, file)
    except ImportError:
        pass
    if not swap.PY:
        return None
    try:
        r = subprocess.run([swap.PY, os.path.abspath(__file__), "score", upload, file], capture_output=True, text=True,
                           timeout=300)
        got = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else None
        return float(got) if got is not None else None
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        return None


def of(dir, link, file, get=None):
    """How much of a SoundCloud track's sound this file holds (score()), or None when it can't be told: the track is
    gone or private, no internet, no tools."""
    import streamcues
    if "soundcloud.com/" not in link or not ready():
        return None
    try:
        # (the Mac's own folder for passing files: it clears what a run stopped midway left there)
        with tempfile.TemporaryDirectory(prefix="crate-same-") as into:
            # (anyone can play most tracks; the sign-in is for a private one)
            copy = get(dir, link, into) if get else (streamcues.fetch(dir, link, into, signed=False, secs=FETCH)
                                                     or streamcues.fetch(dir, link, into, secs=FETCH))
            return measure(copy, file) if copy else None
    except (OSError, subprocess.SubprocessError):
        return None


if __name__ == "__main__":
    if sys.argv[1:2] == ["score"] and len(sys.argv) == 4:
        print(json.dumps(score(sys.argv[2], sys.argv[3])))
    else:
        sys.exit(__doc__)
