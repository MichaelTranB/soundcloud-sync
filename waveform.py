#!/usr/bin/env python3
"""A song's waveform, for the Library Manager's player: how loud it is from start to end.

    python3 waveform.py FILE          # prints it

Drawn so you can see what is wrong with a file before it reaches a deck: a start or an end that is cut off, a
silent stretch, or a song that is far too quiet. macOS's own converter
(afconvert) reads the file; nothing is written to it. Each waveform is worked out once and kept in .waves in The
Crate's folder (small: a few KB a song). Standard library only.

The Cue Editor's close-up (fine) is drawn as rekordbox's "3Band" waveform: the lows, mids and highs of each slice
apart. macOS's converter does the splitting: a copy at 400 samples a second holds only what is under 200 Hz (the
kick and the bass), one at 5,000 only what is under 2,500 Hz; the mids are the second's loudness less the first's,
the highs the whole song's less the second's."""
import array, base64, hashlib, json, operator, os, subprocess, sys, tempfile, threading, wave

try:
    import audioop  # quicker sums (macOS's Python 3.9 has it; gone in Python 3.13)
except ImportError:
    audioop = None

N = 600       # how many slices of the song the page draws
FINE = 150    # slices a second for the Cue Editor's close-up, which scrolls: about one a screen point, zoomed in
RATE = 8000   # plenty for loudness, and quick
KEEP = ".waves"
SPLIT = ((22050, 0), (5000, 2500), (400, 200))  # (the copy's samples a second, the band edge it keeps under)


def name(path, fine=False):
    """The kept waveform's file name: another file (or the same one changed) gets another."""
    st = os.stat(path)
    return hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest() + ("-bands" if fine else "") + ".json"


def read(path, rate, out, best=True):
    """The file as mono 16-bit samples at rate, kept at out. afconvert's best converter ("bats") cuts off what is
    above rate / 2 cleanly and at full level (its default one loses most of the bass going down to 400)."""
    r = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEI16@{rate}", "-c", "1"] +
                       (["--src-complexity", "bats"] if best else []) + [path, out], capture_output=True, timeout=120)
    if r.returncode or not os.path.isfile(out):
        return None
    with wave.open(out, "rb") as w:
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        a.byteswap()
    return a


def sums(a, rate, n):
    """Each of n slices (FINE a second) of samples a: (sum of squares, loudest point)."""
    sq, top = [0.0] * n, [0] * n
    for k in range(n):
        part = a[k * rate // FINE:(k + 1) * rate // FINE]
        if not part:
            continue
        if audioop:
            b = part.tobytes()
            sq[k] = float(audioop.rms(b, 2)) ** 2 * len(part)
            top[k] = audioop.max(b, 2)
        else:
            sq[k] = float(sum(map(operator.mul, part, part)))
            top[k] = max(max(part), -min(part))
    return sq, top


def loud(sq, rate, half):
    """The mean square around each slice: half slices either side (the same stretch of time whatever the copy's
    rate, counted in its own samples)."""
    n, out = len(sq), []
    run = [0.0]
    for v in sq:
        run.append(run[-1] + v)
    for k in range(n):
        a, b = max(0, k - half), min(n, k + half + 1)
        out.append((run[b] - run[a]) / max(1, b * rate // FINE - a * rate // FINE))
    return out


def level(ms):
    """A mean square as 0 to 255, on a square-root scale so quiet highs still show (the page squares it back)."""
    return min(255, round(255 * min(1.0, (2 * max(0.0, ms)) ** .5 / 32768) ** .5))


def bands(path):
    """{"secs", "rate": FINE, "n", "bands": base64 of n slices of 4 bytes: low, mid, high, loudest point}, all 0 to
    255 on level()'s scale. None when macOS can't read the file."""
    tmp = tempfile.mkdtemp(prefix="crate-wave-")
    got = [os.path.join(tmp, f"w{i}.wav") for i in range(len(SPLIT))]
    try:
        full = read(path, SPLIT[0][0], got[0], best=False)  # (halving the rate: the quick converter is enough)
        if not full:
            return None
        # each narrower copy made from the one before (quick: plain samples, and fewer each time)
        mids = read(got[0], SPLIT[1][0], got[1])
        lows = mids and read(got[1], SPLIT[2][0], got[2])
    except (OSError, EOFError, wave.Error, subprocess.SubprocessError):
        return None
    finally:
        for f in got + [tmp]:
            try:
                os.remove(f) if f != tmp else os.rmdir(f)
            except OSError:
                pass
    if mids is None or lows is None:
        return None
    rf, rm, rl = (r for r, _ in SPLIT)
    n = max(1, len(full) * FINE // rf)
    sf, top = sums(full, rf, n)
    sm, sl = sums(mids, rm, n)[0], sums(lows, rl, n)[0]
    # the same span for all three, so one less the other is fair (a little more taken off: the bass copy's few
    # samples a second make its count rougher); the bass's own look wider (it moves slower)
    f1, m1, m2, l2, l3 = loud(sf, rf, 1), loud(sm, rm, 1), loud(sm, rm, 2), loud(sl, rl, 2), loud(sl, rl, 3)
    out = bytearray()
    for k in range(n):
        out += bytes((level(l3[k]), level(m2[k] - 1.15 * l2[k]), level(f1[k] - 1.05 * m1[k]),
                      min(255, round(255 * (top[k] / 32768) ** .5))))
    return {"secs": round(len(full) / rf, 2), "rate": FINE, "n": n, "bands": base64.b64encode(bytes(out)).decode()}


def work(path, n=N):
    """{"secs", "top": the loudest point of each slice, "avg": its average loudness (both 0 to 255)}. None when
    macOS can't read that kind of file."""
    tmp = tempfile.mkdtemp(prefix="crate-wave-")
    out = os.path.join(tmp, "w.wav")
    try:
        r = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", path, out],
                           capture_output=True, timeout=120)
        if r.returncode or not os.path.isfile(out):
            return None
        with wave.open(out, "rb") as w:
            a = array.array("h")
            a.frombytes(w.readframes(w.getnframes()))
        if sys.byteorder == "big":
            a.byteswap()
    except (OSError, EOFError, wave.Error, subprocess.SubprocessError):
        return None
    finally:
        for f in (out, tmp):
            try:
                os.remove(f) if f == out else os.rmdir(f)
            except OSError:
                pass
    if not a:
        return None
    step = max(1, len(a) // n)
    top, avg = [], []
    for i in range(0, step * n, step):
        part = a[i:i + step]
        if not part:
            break
        hi = max(max(part), -min(part))
        thin = part[::4]  # every fourth point is enough for an average
        top.append(min(255, hi * 255 // 32767))
        avg.append(min(255, int((sum(x * x for x in thin) / len(thin)) ** .5 * 255 / 32767)))
    return {"secs": round(len(a) / RATE, 1), "top": top, "avg": avg}


_works, _guard = {}, threading.Lock()  # (a song asked for twice is worked out once: the second finds it kept)


def get(dir, path, fine=False):
    """The song's waveform, from the kept one when the file hasn't changed since. fine: bands(), FINE slices a
    second, for the Cue Editor."""
    try:
        kept = os.path.join(dir, KEEP, name(path, fine))
    except OSError:
        return None
    got = _kept(kept)
    if got:
        return got
    with _guard:
        turn = _works.setdefault(kept, threading.Lock())
    try:
        with turn:
            return _kept(kept) or _make(kept, path, fine)
    finally:
        _works.pop(kept, None)


def _kept(kept):
    try:
        with open(kept) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _make(kept, path, fine):
    got = bands(path) if fine else work(path)
    if got:
        try:
            os.makedirs(os.path.dirname(kept), exist_ok=True)
            with open(kept + ".tmp", "w") as f:
                json.dump(got, f, separators=(",", ":"))
            os.replace(kept + ".tmp", kept)
        except OSError:
            pass  # not kept: worked out again next time
    return got


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    got = work(sys.argv[1])
    print(json.dumps(got) if got else "macOS can't read that kind of file")
