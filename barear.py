"""Where the beat and the bar really are in a song, by its sound: smartcues.analyse() asks, before it looks for the parts.

The grid a song is played with (rekordbox's, the USB's, The Crate's) can be a beat or two off: its bar line falls on
beat 2, or every beat a little beside the kick. Cues put on those bar lines are off with it. So the parts are looked for
on the bars that are heard, and the cues sit on the sound: when you set the grid right later, they are on its bar lines.
The grid itself is never changed here (yours is yours), and nothing moves unless the signs agree:

  the beats: Beat This, the beat finder dj_analyze.py uses where it is set up (optional). Its steady beats, where few of
  them are on the grid in use and its own even grid fits nearly all of them, and the kicks are on its grid too
  the bar: on which of the four beats a bar starts. By Beat This's downbeats, by where the sound changes from one part to
  the next, and by where the bass lands: two of the three on the same other beat, and beat 1 has next to nothing.

Without Beat This nothing moves: the cues go on the grid's own bars, as before.
"""
import hashlib, os, sys
import numpy as np
import beats

FPS = beats.PER  # the waveform slices a second
HZ = 50.0  # Beat This's own steps a second
_model = []


def _home():
    import dj_analyze
    return os.path.join(os.path.dirname(dj_analyze.BEAT_THIS), "heard")


def listen(path):
    """Beat This on a song: {"t": its beats (seconds, ffmpeg's clock), "b", "d": how sure of a beat and of a bar's first
    beat it is, 0-1, 50 times a second}, or None where it isn't set up. Kept beside its model: 5 seconds a song."""
    import dj_analyze
    if not os.path.isfile(dj_analyze.BEAT_THIS):
        return None
    st = os.stat(path)
    name = os.path.join(_home(), hashlib.sha256(f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}".encode())
                        .hexdigest()[:24] + ".npz")
    try:
        with np.load(name) as z:
            return found(z["b"], z["d"])
    except Exception:
        pass
    if not _model:
        _model.append(None)
        try:
            with open(dj_analyze.BEAT_THIS, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != dj_analyze.BEAT_THIS_SHA:
                    return None
            from beat_this.inference import Audio2Frames
            _model[0] = Audio2Frames(checkpoint_path=dj_analyze.BEAT_THIS, device="cpu")
        except Exception:
            return None
    if not _model[0]:
        return None
    b, d = _model[0](beats.decode(path), beats.RATE)
    b, d = (np.asarray(x.numpy() if hasattr(x, "numpy") else x, dtype="f2") for x in (b, d))
    try:
        os.makedirs(_home(), exist_ok=True)
        tmp = f"{name}.{os.getpid()}.tmp.npz"
        np.savez_compressed(tmp, b=b, d=d)
        os.replace(tmp, name)
    except OSError:
        pass
    return found(b, d)


def found(b, d):
    """listen()'s answer from the model's raw numbers (log odds a step)."""
    b, d = (1 / (1 + np.exp(-np.asarray(x, float))) for x in (b, d))
    j = np.flatnonzero((b[1:-1] > .4) & (b[1:-1] >= b[:-2]) & (b[1:-1] > b[2:])) + 1
    if not len(j):
        return {"t": np.array([]), "b": b, "d": d}
    p, c, n = b[j - 1], b[j], b[j + 1]
    return {"t": (j + .5 * (p - n) / (p - 2 * c + n + 1e-9)) / HZ, "b": b, "d": d}


def line(t):
    """The even grid through heard beats: (seconds a beat, where one falls, the share within 45 ms of it), or None."""
    d = np.diff(t)
    d = d[(d > .25) & (d < 1.2)]
    if len(d) < 30:
        return None
    m = float(np.median(d))
    P = np.linspace(m * .985, m * 1.015, 1201)
    z = np.exp(2j * np.pi * t[None, :] / P[:, None]).mean(1)
    p = float(P[int(np.argmax(np.abs(z)))])
    ph = float(np.angle(z[int(np.argmax(np.abs(z)))]) / (2 * np.pi) * p)
    for _ in range(5):
        n = np.round((t - ph) / p)
        ok = np.abs(t - ph - n * p) < .06
        if ok.sum() < 30:
            return None
        p, ph = (float(x) for x in np.linalg.lstsq(np.vstack([n[ok], np.ones(ok.sum())]).T, t[ok], rcond=None)[0])
    n = np.round((t - ph) / p)
    return p, ph, float((np.abs(t - ph - n * p) < .045).mean())


def quarters(starts):
    """Every beat of bars that start at `starts`: four a bar, the last bar as long as the one before."""
    s = np.asarray(starts, float)
    s = np.append(s, 2 * s[-1] - s[-2])
    return (s[:-1, None] + np.diff(s)[:, None] * np.arange(4) / 4).ravel()


def off(t, q):
    """How far each heard beat is from the nearest of the grid's (seconds, + = heard later), those inside the grid."""
    P = float(np.median(np.diff(q)))
    t = t[(t > q[0] - P / 2) & (t < q[-1] + P / 2)]
    k = np.clip(np.searchsorted(q, t), 1, len(q) - 1)
    a, b = t - q[k - 1], t - q[k]
    return np.where(np.abs(a) < np.abs(b), a, b)


def hits(W, q, c=1):
    """How much of the song's hits (its sudden rises in loudness; c=2: in the bass) are on these beats: 1 = no more than
    anywhere else."""
    x = 10 * np.log10(np.maximum(W[:, c].astype(float), 0) ** 2 + 1e-9)
    d = np.maximum(0, x[3:] - x[:-3])
    d[x[3:] < np.percentile(x, 60) - 6] = 0
    t, P = (np.arange(len(d)) + .5) / FPS, float(np.median(np.diff(q)))
    d = d[(t > q[0] - P / 2) & (t < q[-1] + P / 2)]
    # Such a rise shows 10 to 30 ms after the line it belongs to (41 songs whose grid is surely right, Dec 25).
    return float(d[np.abs(off(t, q) - .018) < HALF].sum() / max(d.sum(), 1e-9) * P / (2 * HALF))


def sound(W, q):
    """Each beat's sound: the slices (beats.slices) from one beat to the next, averaged."""
    c = np.vstack([np.zeros(W.shape[1]), np.cumsum(W.astype(float), 0)])
    i = np.clip(np.round(np.asarray(q) * FPS).astype(int), 0, len(W))
    i = np.append(i, min(len(W), i[-1] + int(np.median(np.diff(i)))))
    return (c[i[1:]] - c[i[:-1]]) / np.maximum(1, i[1:] - i[:-1])[:, None]


def share(v):
    return v / (v.sum() + 1e-9)


def changes(E, top=16):
    """On which beat of the bar the parts change, 4 shares: the biggest changes of one beat against the beat before that
    the 4 and 8 beats round it hold up."""
    X = 10 * np.log10(np.maximum(E[:, 1:], 0) + E[:, 1:].mean(0) * 2e-3 + 1e-12)
    n, c, v = len(X), np.vstack([np.zeros(X.shape[1]), np.cumsum(X, 0)]), np.zeros(4)
    o = np.zeros(n)
    for i in range(8, n - 8):
        s = [np.abs((c[i + L] - c[i]) - (c[i] - c[i - L])).sum() / L for L in (1, 4, 8)]
        o[i] = min(s[0], s[1]) + .5 * s[2]
    at = sorted((i for i in range(8, n - 8) if o[i] == o[max(0, i - 5):i + 6].max()), key=lambda i: -o[i])[:top]
    if at:
        mid = float(np.median(o[8:-8]))
        for i in at:
            v[i % 4] += max(0, o[i] - mid)
    return share(v)


def landings(E, top=8, need=4.0):
    """On which beat of the bar the bass lands, 4 shares, and how many landings: the first full beat at each place the
    song gets fuller and stays so."""
    X = 10 * np.log10(np.maximum(E[:, [1, 2, 4]], 0) + E[:, [1, 2, 4]].mean(0) * 2e-3 + 1e-12)
    X = np.maximum(X, X.max(0) - 30)
    n, c, w, v, k = len(X), np.vstack([np.zeros(3), np.cumsum(X, 0)]), np.array([.4, 1, .2]), np.zeros(4), 0
    up = np.zeros(n)
    for i in range(8, n - 8):
        up[i] = (((c[i + 8] - c[i]) - (c[i] - c[i - 8])) / 8 * w).sum()
    at = [i for i in range(8, n - 8) if up[i] >= need and up[i] == up[max(0, i - 12):i + 13].max()]
    for i in sorted(at, key=lambda i: -up[i])[:top]:
        s = [(min(X[j, 1], X[j + 1, 1]) - max(X[j - 1, 1], X[j - 2, 1])) +
             .4 * (min(X[j, 0], X[j + 1, 0]) - X[j - 1, 0]) for j in range(max(2, i - 4), min(n - 9, i + 5))]
        if s and max(s) >= 3:
            v[(max(2, i - 4) + int(np.argmax(s))) % 4] += min(up[i], 15)
            k += 1
    return share(v), k


def downs(d, q):
    """Where Beat This hears a bar's first beat, 4 shares, and how sure it is at the best of them (0-1)."""
    i = np.round(np.asarray(q) * HZ).astype(int)
    k = np.arange(len(i)) % 4
    ok = (i > 2) & (i < len(d) - 3)
    i, k = i[ok], k[ok]
    if len(i) < 32:
        return np.zeros(4), 0.0
    m = np.max([d[i + j] for j in range(-2, 3)], 0)
    v = np.array([m[k == x].mean() for x in range(4)])
    return share(v), float(v.max())


def steadied(W, starts, heard):
    """(bar starts, True when the tempo is another) on the beats that are heard, where the grid in use is beside them and
    the song's hits say so too; None = it's fine, or there's no telling."""
    t, q = heard["t"] - beats.LATE - BIAS, quarters(starts)
    got = line(t)
    if got is None or len(off(t, q)) < 60:
        return None
    (p, ph, own), P = got, float(np.median(np.diff(q)))
    for k in (2, .5):                       # a song heard at half or twice the grid's tempo: the same beats
        if abs(p * k / P - 1) < NEAR:
            p *= k
    for x in np.array_split(t, 4):          # a song that changes tempo: a grid that's right for a part of it stays
        was, now = off(x, q), x - ph - np.round((x - ph) / p) * p
        if (np.abs(was) < .045).sum() / len(x) > (np.abs(now) < .045).mean() + .25:  # (a wrong grid hits 1 in 5 by chance)
            return None
    n = round((starts[0] - ph) / p)
    b = [float(ph + p * (n + 4 * i)) for i in range(int((starts[-1] - starts[0]) / (4 * p) + 1.5))]
    if b and b[0] < -LEAST:
        b = b[1:]
    if own < .55 or len(b) < 9:
        return None
    Q, other = quarters(b), abs(p / P - 1) >= NEAR
    for c in (1, 2) if other else (1,):     # another tempo: the bass must say so too
        new, old = hits(W, Q, c), hits(W, q, c)
        if new < 1.5 or new < 1.3 * old:
            return None
    return b, other


NEAR = .02    # the same tempo
HALF = .018   # s, half of the window a hit counts in
BIAS = .012   # Beat This hears a beat this long after the grids do
LEAST = .02   # a bar can start this long before the song does


def turned(W, starts, heard, why=None):
    """How many beats later the bars really start than the grid says (0 = where it says; -1 to 2). Moves only on two signs
    that agree: the downbeats Beat This hears, where the song changes, and where its bass lands."""
    q = quarters(starts)
    E = sound(W, q)
    if len(E) < 64:
        return 0
    c, (l, n) = changes(E), landings(E)
    m, sure, k = np.zeros(4), 0.0, 0
    if heard:
        d = off(heard["t"] - beats.LATE - BIAS, q)
        P = float(np.median(np.diff(q)))
        if not len(d) or min((np.abs(d) < .045).mean(), len(d) / (len(q) * 1.0)) < .4:
            return 0                        # it hears other beats than these: no telling
        m, sure = downs(heard["d"], q + beats.LATE)
    both = c + l
    if sure >= .4 and m.max() >= .5:
        k = int(m.argmax())
        if m[(k + 2) % 4] >= .25 and both[(k + 2) % 4] > both[k]:
            k = (k + 2) % 4                 # heard at twice the tempo: every other beat is a "one"
        if not (both[k] > both[0] and max(c[k], l[k]) >= .35 or m[k] >= .9 and both[0] <= .3):
            k = 0
    elif c.argmax() == l.argmax() and min(c.max(), l.max()) >= .6 and n >= 3 and (not heard or m[c.argmax()] >= .15):
        k = int(c.argmax())
    if why is not None:
        why.update(m=m, sure=sure, c=c, l=l, n=n, k=k)
    return {0: 0, 1: 1, 2: 2, 3: -1}[k]


def moved(starts, k):
    """The bars starting k beats later (turned()): each a quarter of its own length a beat; one that would start before
    the song does is left out."""
    s = np.asarray(starts, float)
    if not k or len(s) < 2:
        return list(starts)
    size = np.diff(s)
    size = np.append(size, size[-1]) if k > 0 else np.insert(size, 0, size[0])
    s = s + size * k / 4
    return [float(x) for x in s if x >= -LEAST]


def bars(path, W, starts, at, parts=(), stay=None):
    """The bars a song's parts are looked for on, where the ones of its grid are beside the music: {"starts", "at": the
    same on the decks' clock, "parts": rekordbox's phrases on them [(bar, name)], "tempo": the bar's length where the song
    has another tempo, else None, "beats": beats the bar moved, "ms": and how far its beats did}, or None: they stay.
    parts: [(seconds on the decks' clock, name)]. stay(at, new): True when your own cues say the grid's bars are right."""
    if len(starts) < 9:
        return None
    try:
        heard = listen(path)
    except Exception as e:                  # (the song keeps its grid's bars, as where the model isn't set up)
        print(f"beat check left out: {os.path.basename(path)}: {e}", file=sys.stderr)
        return None
    if not heard or not len(heard["t"]):
        return None
    late, on, other = at[0] - starts[0], list(starts), False
    got = steadied(W, on, heard)
    if got:
        on, other = got
    size = float(np.median(np.diff(on)))
    early = not other and len(parts) > 0 and -0.7 < place(parts[0][0] - late, starts) < -0.3
    k = turned(W, on, heard)
    if early and k == 2:  # (rekordbox's first phrase says it too, and your cues never do: smartcues.by_yours())
        k = 0
    if not k and not got:
        return None
    new = moved(on, k)
    if len(new) < 9 or stay and stay(list(at), [s + late for s in new]):
        return None
    out = []
    if not other:                           # rekordbox's phrases were counted on its own beats: each on the same one here
        q = np.asarray(on)[:, None] + size * np.arange(4) / 4
        q = np.concatenate([on[0] + size * np.arange(-8, 0) / 4, q.ravel()])
        for t, name in parts:
            i = int(np.argmin(np.abs(q - (t - late))))
            t = q[i] if abs(q[i] - (t - late)) <= size / 8 + 1e-6 else t - late
            out.append((round(place(t + k * size / 4, new), 3), name))
        if early and k:                     # half a bar early and a beat off: it starts on this 1.1
            out[0] = (0.0, out[0][1])
        first = [x for x in out if x[0] <= 0]
        if first and not (early and not k):  # (never before the first bar)
            out = [(0.0, first[-1][1])] + [x for x in out if x[0] > 0]
    n = np.round((new[0] - starts[0]) / (size / 4))
    return {"starts": new, "at": [s + late for s in new], "parts": out, "tempo": size if got else None, "beats": k,
            "ms": int(round(1000 * (new[0] - starts[0] - n * size / 4)))}


def place(t, starts):
    """The bar a time is in, from 0, with a fraction (smartcues.barpos())."""
    i = max(0, min(int(np.searchsorted(starts, t + 1e-3)) - 1, len(starts) - 2))
    return i + float((t - starts[i]) / (starts[i + 1] - starts[i]))
