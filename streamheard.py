"""Is a Soulseek file the song its playlist track is, by its sound? The track's own stream is fetched from SoundCloud
(yt-dlp, as the decks play it), and five-second pieces of it are looked for in the file. The names on a file say what
somebody typed; a remix's original, or another song under the same title, only shows in the sound.

  score(upload, file)  the share of the pieces the file holds, 0 to 1; None when it can't be told (too short, silence)
  of(dir, link, file)  the same, of a SoundCloud link: its stream is fetched first and is gone after

Measured on 110 Soulseek files kept for SoundCloud songs (Dec 25): four wrong songs at 0.0, one unclear at 0.44, the
rest at 0.67 and up. A copy at another speed (a pitched upload, a pool version at another tempo) doesn't match
either, so a low score alone never says "another song" of a file whose own name says it's this one (soulseek.py).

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


def score(upload, file, tool=None):
    import numpy as np
    import swap
    tool = tool or swap.ffmpeg()
    if not tool:
        return None
    a, b = swap.pcm(upload, tool, 3600, RATE), swap.pcm(file, tool, 3600, RATE)
    n = PIECE * RATE
    if len(a) < n or len(b) < n:
        return None
    size = 1 << int(np.ceil(np.log2(len(b) + n)))
    B = np.fft.rfft(b, size)
    sums = np.concatenate([[0.0], np.cumsum(b * b)])
    loud = sums[n:] - sums[:-n]  # each stretch of the file's own energy
    last = len(a) / RATE - PIECE
    step = max(EVERY, last / MOST)
    got = []
    for i in range(int(last // step) + 1):
        x = a[int(i * step * RATE):][:n]
        x = x - x.mean()
        e = float(np.dot(x, x))
        if len(x) < n or e < n * 100.0:  # (silence, or near it: says nothing)
            continue
        c = np.fft.irfft(B * np.conj(np.fft.rfft(x, size)), size)[:len(loud)]
        # (upside down counts as well: some copies are)
        got.append(float((np.abs(c) / np.sqrt(np.maximum(loud, n * 100.0) * e)).max()))
    return sum(g >= ALIKE for g in got) / len(got) if len(got) >= 2 else None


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
    if "soundcloud.com/" not in link:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="same-", dir=dir) as into:
            # (anyone can play most tracks; the sign-in is for a private one)
            copy = get(dir, link, into) if get else (streamcues.fetch(dir, link, into, signed=False)
                                                     or streamcues.fetch(dir, link, into))
            return measure(copy, file) if copy else None
    except (OSError, subprocess.SubprocessError):
        return None


if __name__ == "__main__":
    if sys.argv[1:2] == ["score"] and len(sys.argv) == 4:
        print(json.dumps(score(sys.argv[2], sys.argv[3])))
    else:
        sys.exit(__doc__)
