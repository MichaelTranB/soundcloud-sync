"""Energy: how hard each song hits, 1 to 10, the way Lexicon and Mixed In Key rate it. Worked out on this Mac from
the sound itself (how loud the body of the song sits, how busy it is, how bright, and how much of it is at full
tilt), calibrated on a real library so most songs land around 5 to 7 and only the hardest reach 9 or 10.

    energy.py            the job (its JSON on stdin: {"dir", "src", "rels"}), started on its own by dj.py

Your own rating always wins: one you picked on the page (dj-energy-mine.json), or an "Energy N" already in the
song's own comment (Mixed In Key's, or yours). The decks get it as "Energy N" in their Comment field, as Lexicon
writes it, only where that field is empty or still holds exactly what The Crate wrote there last (WROTE): a comment
you typed in a deck, or one you cleared, is never written over. Standard library only, but measure() needs the
private Python (numpy)."""
import fcntl, json, os, re, sys, time

NOTE = "dj-energy.json"  # {rel: {"size", "mtime", "v", "f": the measures, "e": 1..10 (0: couldn't be read)}}
MINE = "dj-energy-mine.json"  # {rel: 1..10}: your own picks
WROTE = "dj-energy-wrote.json"  # {library: {rel: the comment The Crate last wrote on that song's row there}}
PROGRESS = ".energy-progress"  # "done<TAB>of<TAB>pid" while the job runs (app.progress)
LOCK = ".energy.lock"
V = 1  # the measure's version: a new one re-rates every song
CAP = 900  # seconds of a song read at most (a two-hour mix rates on its first quarter hour)
SAVE_EVERY = 25

# Calibrated on 240 songs of a real library (seeded random pick): the mean and spread of each measure, and how much
# each counts. raw = sum(w * z), z clipped to +-3; energy = 6 + raw / STEP, rounded, 1 to 10.
MU = {"loud": -4.13, "flux": 0.430, "bright": -14.96, "full": 0.627}
SD = {"loud": 2.20, "flux": 0.046, "bright": 2.93, "full": 0.154}
W = {"loud": .35, "flux": .25, "bright": .2, "full": .2}
STEP = 0.22


def level(f):
    """The 1-to-10 rating of a song's measures."""
    raw = sum(W[k] * max(-3.0, min(3.0, (float(f[k]) - MU[k]) / SD[k])) for k in W)
    return max(1, min(10, int(round(6 + raw / STEP))))


def measure(path):
    """A song's measures, from its sound (mono, 22.05 kHz, its first CAP seconds)."""
    import subprocess
    import numpy as np
    import beats
    y = None
    ff = beats.ffmpeg()
    if ff:
        r = subprocess.run([ff, "-v", "error", "-nostdin", "-t", str(CAP), "-i", path, "-vn", "-ac", "1",
                            "-ar", str(beats.RATE), "-f", "f32le", "-"], capture_output=True)
        y = np.frombuffer(r.stdout, np.float32)
    if y is None or not len(y):
        y = beats.decode(path)[:CAP * beats.RATE]
    y = y[:len(y) // 2 * 2].reshape(-1, 2).mean(1).astype(np.float32)  # (44.1 kHz pairs averaged: 22.05 kHz)
    sr, N, hop = beats.RATE // 2, 2048, 1024
    nf = (len(y) - N) // hop
    bl = int(round(sr / hop))  # frames in one second
    if nf < bl * 4:
        raise ValueError("too short to rate")
    f = np.fft.rfftfreq(N, 1 / sr)
    hi = f >= 4000
    win = np.hanning(N).astype(np.float32)
    tot, top, flux, rms, prev = np.empty(nf), np.empty(nf), np.empty(nf), np.empty(nf), None
    for a in range(0, nf, 512):
        idx = np.arange(a, min(nf, a + 512))
        fr = np.stack([y[i * hop:i * hop + N] for i in idx])
        rms[idx] = np.sqrt((fr ** 2).mean(1) + 1e-12)
        m = np.abs(np.fft.rfft(fr * win, axis=1))
        p = m ** 2
        top[idx], tot[idx] = p[:, hi].sum(1), p.sum(1)
        lm = np.log1p(100 * m)
        d = np.diff(np.vstack([lm[:1] if prev is None else prev[None], lm]), axis=0)
        flux[idx] = np.maximum(d, 0).mean(1)
        prev = lm[-1]
    nb = nf // bl
    L = 20 * np.log10(np.sqrt((rms[:nb * bl] ** 2).reshape(nb, bl).mean(1)) + 1e-9)  # loudness of each second
    ref = np.percentile(L, 90)
    body_b = L >= ref - 8  # the body of the song: its quiet intro, breaks and tail left out
    body = np.concatenate([np.repeat(body_b, bl), np.zeros(nf - nb * bl, bool)])
    return {"loud": round(float(ref), 3), "full": round(float((L >= ref - 4).mean()), 4),
            "flux": round(float(flux[body].mean()), 4),
            "bright": round(float(10 * np.log10(top[body].sum() / (tot[body].sum() + 1e-12) + 1e-12)), 3),
            "secs": round(len(y) / sr, 1)}


def _read(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(dir, name, v):
    p = os.path.join(dir, name)
    with open(p + ".tmp", "w") as f:
        json.dump(v, f, separators=(",", ":"))
    os.replace(p + ".tmp", p)


def load(dir):
    return _read(dir, NOTE)


def picks(dir):
    """Your own ratings: {rel: 1..10}."""
    return {k: int(v) for k, v in _read(dir, MINE).items() if isinstance(v, int) and 1 <= v <= 10}


def pick(dir, rel, n):
    """Your rating for one song (1 to 10), or 0 to go back to The Crate's."""
    p = os.path.join(dir, MINE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        mine = _read(dir, MINE)
        if n:
            mine[rel] = int(n)
        else:
            mine.pop(rel, None)
        _write(dir, MINE, mine)


def adopt(dir, found):
    """Ratings you typed into a deck ({rel: 1..10}): kept as your picks, where you hadn't picked one here."""
    if not found:
        return 0
    p = os.path.join(dir, MINE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        mine = _read(dir, MINE)
        new = {r: n for r, n in found.items() if r not in mine and 1 <= int(n) <= 10}
        if new:
            mine.update(new)
            _write(dir, MINE, mine)
    return len(new)


TAG = re.compile(r"\benergy\s*[:=-]?\s*(10|[1-9])\b", re.I)


def tagged(comment):
    """The "Energy N" in a comment (Mixed In Key writes "8A - Energy 6"), else 0."""
    m = TAG.search(comment or "")
    return int(m.group(1)) if m else 0


def rating(note, mine, rel, comment="", was=""):
    """A song's rating and whether it is yours: (1..10, True) or (n, False), (0, False) while not rated yet."""
    for r in (rel, was):
        if r and r in mine:
            return mine[r], True
    t = tagged(comment)
    if t:
        return t, True
    for r in (rel, was):
        e = (note.get(r) or {}).get("e") if r else 0
        if e:
            return int(e), False
    return 0, False


def tag(n):
    return f"Energy {int(n)}" if n else ""


def comment(cur, want, last):
    """The comment a deck row gets, or None to leave it: "Energy N" goes in only where the row's comment is empty
    and The Crate never wrote there (last None), or still holds exactly what The Crate wrote last. A comment you
    typed in the deck, or one you cleared after The Crate wrote it, stays."""
    cur = cur or ""
    if not want or cur == want:
        return None
    if last is None:
        return want if not cur else None
    return want if cur == last else None


def marks(dir, lib):
    """What The Crate last wrote on each row of one deck library: {rel: comment}."""
    v = _read(dir, WROTE).get(lib)
    return v if isinstance(v, dict) else {}


def mark(dir, lib, wrote):
    """Kept once the deck library holds it (after its commit, never before)."""
    if not wrote:
        return
    p = os.path.join(dir, WROTE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        all_ = _read(dir, WROTE)
        all_.setdefault(lib, {}).update(wrote)
        _write(dir, WROTE, all_)


def stale(note, rel, st):
    n = note.get(rel)
    return not n or n.get("v") != V or n.get("size") != st.st_size or n.get("mtime") != int(st.st_mtime)


def todo(dir, src, rels):
    """The songs to rate: new, changed since, or rated by an older measure. (One that couldn't be read waits
    until its file changes.)"""
    note, out = load(dir), []
    for rel in rels:
        try:
            st = os.stat(os.path.join(src, rel))
        except OSError:
            continue
        if stale(note, rel, st):
            out.append(rel)
    return out


def _one(args):
    src, rel = args
    p = os.path.join(src, rel)
    try:
        st = os.stat(p)
        f = measure(p)
        return rel, {"size": st.st_size, "mtime": int(st.st_mtime), "v": V, "f": f, "e": level(f)}
    except Exception as e:  # (a file that won't decode: noted, not retried until it changes)
        try:
            st = os.stat(p)
            return rel, {"size": st.st_size, "mtime": int(st.st_mtime), "v": V, "e": 0, "err": str(e)[:120]}
        except OSError:
            return rel, None


def _progress(dir, done, of):
    p = os.path.join(dir, PROGRESS)
    with open(p + ".tmp", "w") as f:
        f.write(f"{done}\t{of}\t{os.getpid()}")
    os.replace(p + ".tmp", p)


def run(job):
    """Rates every song that needs it, a few at a time and gently (the Mac stays quick), saving as it goes."""
    dir, src, rels = job["dir"], job["src"], list(job.get("rels") or ())
    lock = open(os.path.join(dir, LOCK), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # (one already runs)
    try:
        try:
            os.nice(10)
        except OSError:
            pass
        want = todo(dir, src, rels)
        if not want:
            return 0
        note, done, moved = load(dir), 0, 0
        _progress(dir, 0, len(want))
        from multiprocessing import Pool
        with Pool(max(1, min(3, (os.cpu_count() or 2) // 2))) as pool:
            for rel, rec in pool.imap_unordered(_one, [(src, r) for r in want]):
                done += 1
                if rec:
                    moved += (note.get(rel) or {}).get("e") != rec["e"]
                    note[rel] = rec
                if done % SAVE_EVERY == 0:
                    _write(dir, NOTE, note)
                    _progress(dir, done, len(want))
        if os.path.isdir(src):  # songs gone from the music folder leave the note too
            note = {r: v for r, v in note.items() if os.path.exists(os.path.join(src, r))}
        _write(dir, NOTE, note)
        if moved:  # the decks get the new ratings at their next update (your USB's next plug-in), never mid-set
            try:
                import autodecks
                autodecks.mark(dir, "energy")
            except Exception as e:
                print(f"{time.strftime('%F %R')}  DECKS PROBLEM: new energy ratings weren't noted ({e!r})"[:300], file=sys.stderr)
        return done
    finally:
        try:
            os.remove(os.path.join(dir, PROGRESS))
        except OSError:
            pass
        lock.close()


def busy(dir):
    """True while the job runs."""
    try:
        with open(os.path.join(dir, LOCK), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError:
        return True


def start(dir, src, rels, py, log=None):
    """The job, on its own (detached), when some song needs rating and it isn't already running. True if started."""
    import subprocess
    if not rels or not os.path.exists(py) or busy(dir) or not todo(dir, src, rels):
        return False
    err = open(log, "a") if log else subprocess.DEVNULL
    try:
        p = subprocess.Popen([py, os.path.abspath(__file__)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=err, start_new_session=True, cwd=os.path.dirname(os.path.abspath(__file__)))
        p.stdin.write(json.dumps({"dir": dir, "src": src, "rels": list(rels)}).encode())
        p.stdin.close()
    finally:
        if log:
            err.close()
    return True


_view = {}
CACHE = "dj-analysis.json"  # dj_analyze.py's note of each song (its own comment among it)


def view(dir):
    """Every rated song's rating: {rel: [1..10, 1 if yours else 0]}, read again only when a note changed."""
    stamp = []
    for n in (NOTE, MINE, CACHE):
        try:
            stamp.append(os.stat(os.path.join(dir, n)).st_mtime_ns)
        except OSError:
            stamp.append(0)
    key = (dir, tuple(stamp))
    if _view.get("key") != key:
        note, mine, out = load(dir), picks(dir), {}
        said = {r: (v.get("comment") or "") for r, v in _read(dir, CACHE).items() if isinstance(v, dict)}
        for rel in set(note) | set(mine) | {r for r, c in said.items() if tagged(c)}:
            n, yours = rating(note, mine, rel, said.get(rel, ""))
            if n:
                out[rel] = [n, 1 if yours else 0]
        _view.update(key=key, out=out)
    return _view["out"]


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    n = run(json.load(sys.stdin))
    if n:
        print(f"{time.strftime('%F %R')}  Energy: {n} song{'s' if n != 1 else ''} rated", file=sys.stderr)
