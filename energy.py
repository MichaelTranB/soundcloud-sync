"""Energy: how hard each song hits, 1 to 10, the way Lexicon and Mixed In Key rate it. Worked out on this Mac from
the sound itself (how loud the body of the song sits, how busy it is, how bright, and how much of it is at full
tilt), calibrated on a real library so most songs land around 5 to 7 and only the hardest reach 9 or 10.

    energy.py            the job (its JSON on stdin: {"dir", "src", "rels"}), started on its own by dj.py

Your own rating always wins: one you picked on the page (dj-energy-mine.json), or an "Energy N" already in the
song's own comment (Mixed In Key's, or yours). The decks get it as "Energy N" in their Comment field, as Lexicon
writes it, only where that field is empty or still holds exactly what The Crate wrote there last, in that very
library (WROTE): a comment you typed in a deck, or one you cleared, is never written over, and an "Energy N" you
typed becomes your rating. With that library's note lost, a comment that is one of The Crate's own anywhere (own())
may be its or yours, so it is left alone (row()); one that holds exactly its rating now is its own again (heal()).
A row whose bare "Energy N" The Crate didn't write as far as it can tell (Look: no mark for the row, a cloned USB's,
one you gave back) may be yours, typed before The Crate was installed, or The Crate's own from before its note was
lost: it is never taken as yours nor written over unasked. The page asks about each (asked()): Keep mine, song by
song or for all once you confirm, makes it your rating for good (keep_old(); Undo: undo_keep()); Use The Crate's,
the same way, writes The Crate's rating over it at that library's next run (use_old()), each comment it replaces
kept, so Undo puts them all back (undo_old()).
The job waits while a DJ app is open (never a beat lost mid-set), and runs in the background otherwise (taskpolicy -b,
two songs at a time at most). Standard library only, but measure() needs the private Python (numpy)."""
import fcntl, json, os, re, sys, time

NOTE = "dj-energy.json"  # {rel: {"size", "mtime", "v", "f": the measures, "e": 1..10 (0: couldn't be read)}}
MINE = "dj-energy-mine.json"  # {rel: 1..10}: your own picks
TYPED = "dj-energy-typed.json"  # {"from": {rel: [each deck comment a pick of yours was taken from (adopt, keep_old)]},
#   "drop": {rel: [such comments you went back to The Crate's rating from (pick 0)]},
#   "undo": what the last Keep mine changed, for its Undo (undo_keep): {"rows": [[library, rel, comment, was]],
#           "n": {rel: the pick it made}, "new": {rel: [comments it added to "from"]}, "drop": {rel: [taken from "drop"]}}}
WROTE = "dj-energy-wrote.json"  # {library: {rel: the comment The Crate last wrote on that song's row there}}
OLD = "dj-energy-old.json"  # {"stuck": {library: {rel: a bare "Energy N" there it can't tell from yours (Look)}},
#   "fix": {library: {rel: one of those you said to replace with The Crate's rating (use_old)}},
#   "gave": {library: {rel: each comment of yours that replaced (use_old): what Undo puts back (undo_old)}},
#   "back": {library: {rel: one Undo puts back (written where The Crate's own went over it; asked about again)}},
#   "was": {library: {rel: a stuck row's song's place before it moved (asked(): what Use The Crate's writes)}}}
KINDS = ("stuck", "fix", "gave", "back", "was")
PROGRESS = ".energy-progress"  # "done<TAB>of<TAB>pid<TAB>the DJ app it waits for" while the job runs (status())
LOCK = ".energy.lock"
V = 1  # the measure's version: a new one re-rates every song
CAP = 900  # seconds of a song read at most (a two-hour mix rates on its first quarter hour)
SAVE_EVERY = 25
DJ_APPS = ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite")  # (the job waits while one is open)
WAIT = 20  # seconds between looks while one is open
TASKPOLICY = "/usr/sbin/taskpolicy"  # macOS: -b runs the job, ffmpeg and its workers in the background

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


def _strs(v):
    """A list of comments (one alone, as an older TYPED kept it, is a list of one)."""
    return [c for c in ([v] if isinstance(v, str) else v if isinstance(v, list) else []) if c and isinstance(c, str)]


def _lists(d):
    return {r: v for r, v in ((r, _strs(v)) for r, v in d.items()) if v} if isinstance(d, dict) else {}


def _typed(dir):
    t = _read(dir, TYPED)
    out = {"from": _lists(t.get("from")), "drop": _lists(t.get("drop"))}
    u = t.get("undo") if isinstance(t.get("undo"), dict) else {}
    rows = [list(x) for x in (u.get("rows") if isinstance(u.get("rows"), list) else [])
            if isinstance(x, list) and len(x) == 4 and all(isinstance(y, str) for y in x)]
    if rows:
        n = u.get("n") if isinstance(u.get("n"), dict) else {}
        out["undo"] = {"rows": rows, "n": {r: v for r, v in n.items() if isinstance(v, int) and 1 <= v <= 10},
                       "new": _lists(u.get("new")), "drop": _lists(u.get("drop"))}
    return out


def pick(dir, rel, n):
    """Your rating for one song (1 to 10), or 0 to go back to The Crate's. One taken from a comment you typed in a
    deck (adopt) is then never taken from that very comment again: The Crate's rating sticks (TYPED "drop")."""
    p = os.path.join(dir, MINE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        mine = _read(dir, MINE)
        if n:
            mine[rel] = int(n)
        else:
            mine.pop(rel, None)
            t = _typed(dir)
            cs = t["from"].pop(rel, [])
            for c in cs:  # (each one it was taken from, in any library)
                if c not in t["drop"].setdefault(rel, []):
                    t["drop"][rel].append(c)
            if cs:
                _write(dir, TYPED, t)
        _write(dir, MINE, mine)


def adopt(dir, found):
    """Ratings you typed into a deck ({rel: 1..10, or (1..10, the comment it was read from)}): kept as your picks,
    where you hadn't picked one here, and never from a comment you went back to The Crate's rating from (pick 0)."""
    if not found:
        return 0
    p = os.path.join(dir, MINE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        mine, t, new, said = _read(dir, MINE), _typed(dir), {}, False
        for r, v in found.items():
            n, c = v if isinstance(v, (tuple, list)) else (v, "")
            if r in mine or not 1 <= int(n) <= 10 or (c and c in t["drop"].get(r, ())):
                continue
            new[r] = int(n)
            if c and c not in t["from"].get(r, []):
                t["from"].setdefault(r, []).append(c)
                said = True
        if new:
            mine.update(new)
            _write(dir, MINE, mine)
            if said:
                _write(dir, TYPED, t)
    return len(new)


TAG = re.compile(r"\benergy\s*[:=-]?\s*(10|[1-9])\b", re.I)
BARE = re.compile(r"Energy (10|[1-9])")  # (a whole comment exactly as The Crate writes it: tag())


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


def marks(dir, lib, *old):
    """What The Crate last wrote on each row of one deck library: {rel: {comment, ...}}, the one kept after its commit
    and one about to be written by a run that stopped just before or after it (PENDING: the row holds either).
    `old`: the names that library was kept under before (a USB's, before The Crate's note was in its folder), read
    when it has none under `lib` yet (as ledger.find)."""
    all_, out = _read(dir, WROTE), {}

    def add(v):
        for rel, c in (v.items() if isinstance(v, dict) else ()):
            if c and isinstance(c, str):
                out.setdefault(rel, set()).add(c)
    for k in (lib,) + old:
        if k and isinstance(all_.get(k), dict):
            add(all_[k])
            break
    for k in (lib,) + old:
        if k:
            add(all_.get(PENDING + k))
    return out


PENDING = "~"  # (WROTE["~" + library]: written just before that library's commit, settled by mark() just after)


def mark(dir, lib, wrote, *old):
    """Kept once the deck library holds it (after its commit, never before; pending(), just before it, keeps the
    same under PENDING + lib, so a run that stops in between still knows those comments as The Crate's). What a run
    that stopped left pending is kept too (the row may hold it: still The Crate's), this run's own written over it.
    `old`: as marks(): what was kept under one of those moves over to `lib`."""
    p = os.path.join(dir, WROTE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        all_ = _read(dir, WROTE)
        was = json.dumps(all_, sort_keys=True)
        for k in old:
            if k and k != lib and isinstance(all_.get(k), dict):
                v = all_.pop(k)
                if not isinstance(all_.get(lib), dict):
                    all_[lib] = v
        left = {}
        for k in (lib,) + old:
            v = all_.pop(PENDING + k, None) if k else None
            if isinstance(v, dict):
                left.update({r: c for r, c in v.items() if c and isinstance(c, str)})
        left.update(_not_back(dir, lib, wrote))
        if left:
            if not isinstance(all_.get(lib), dict):
                all_[lib] = {}
            all_[lib].update(left)
        if json.dumps(all_, sort_keys=True) != was:
            _write(dir, WROTE, all_)


def pending(dir, lib, wrote):
    """What is about to be written in a deck library, kept just before its commit (mark() settles it after), beside
    what a run that stopped left pending there (never dropped before it is settled). Returns what was pending there
    before, for unpend()."""
    wrote = _not_back(dir, lib, wrote)
    if not wrote:
        return {}
    p = os.path.join(dir, WROTE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        all_ = _read(dir, WROTE)
        was = all_.get(PENDING + lib)
        before = dict(was) if isinstance(was, dict) else {}
        all_[PENDING + lib] = {**before, **wrote}
        _write(dir, WROTE, all_)
    return before


def _not_back(dir, lib, wrote):
    """What a run wrote, less the comments of yours Undo put back there (OLD "back"): never marked as The Crate's,
    so they stay yours (asked about, never followed by its next rating)."""
    back = _olds(dir)["back"].get(lib) or {} if wrote else {}
    return {r: c for r, c in (wrote or {}).items() if back.get(r) != c}


def unpend(dir, lib, wrote, before, held=()):
    """A commit that didn't happen, or a library put back as it was: what pending() kept of this run's is taken back
    (what a run before had left pending kept as it was), so a row it never wrote isn't read as one it did (an empty
    one as cleared by you, a later write marked with what never went in). `before`: what pending() returned (None:
    it never ran). `held`: rows that hold what was written all the same (pyrekordbox commits, then writes its
    playlist file, which can fail): theirs stays pending."""
    if before is None or not wrote:
        return
    p = os.path.join(dir, WROTE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        all_ = _read(dir, WROTE)
        v = all_.get(PENDING + lib)
        if not isinstance(v, dict):
            return
        for r, c in wrote.items():
            if r in held or v.get(r) != c:
                continue
            if r in before:
                v[r] = before[r]
            else:
                del v[r]
        if v:
            all_[PENDING + lib] = v
        else:
            all_.pop(PENDING + lib, None)
        _write(dir, WROTE, all_)


def heal(dir, lib, held, *old):
    """Rows holding exactly The Crate's rating now where this library's mark for them was lost: kept as written there
    (the row holds it already: nothing to commit), so they follow its next rating instead of staying put. `old`: as
    marks() (a library with none under `lib` yet starts from the one it had under a name before)."""
    if not held:
        return
    p = os.path.join(dir, WROTE)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        all_ = _read(dir, WROTE)
        if not isinstance(all_.get(lib), dict):
            all_[lib] = dict(next((all_[k] for k in old if k and isinstance(all_.get(k), dict)), {}))
        all_[lib].update(held)
        _write(dir, WROTE, all_)


def own(dir):
    """Every comment that is The Crate's own on each song: {rel: {"Energy N", ...}}, its rating now and the ones it
    had before (NOTE), and what it wrote in any library (WROTE, one about to be written among them). A song rated
    (or tried) has its entry, even an empty one. (Read only where a library's own note is lost: row().)"""
    out = {}
    for rel, n in load(dir).items():
        if isinstance(n, dict):
            out[rel] = {tag(e) for e in [n.get("e")] + list(n.get("past") or ()) if isinstance(e, int) and 1 <= e <= 10}
    for lib in _read(dir, WROTE).values():
        for rel, c in (lib.items() if isinstance(lib, dict) else ()):
            if c and isinstance(c, str):
                out.setdefault(rel, set()).add(c)
    return out


def row(s, cur, said, ours, **how):
    """One deck row's energy: (its new comment, or None to leave it; the rating you typed there, 1..10, or 0).
    s: the song (its "rel", "was", "comment", "energy_tag", "energy_yours"); cur: the row's comment now; said: what
    The Crate last wrote in this library (marks()); ours: own(); how: judge()'s.
    While this library keeps its mark for the row, only that mark (or the song's rating now) is The Crate's there: it
    follows the rating. Any other comment is yours, an "Energy N" in it your rating ("Energy 7" typed back over The
    Crate's 6, even where it once rated the song 7 or another library still holds its 7), and an empty one you cleared.
    With the mark lost (a new Mac, a damaged note, a USB it hasn't seen), a comment that is one of The Crate's own
    anywhere (ours) may be its or yours: it is left alone, and never taken as yours. So is any bare "Energy N" there
    (one typed before The Crate was installed, or its own from before): asked about, never taken. Your own words
    around one ("8A - Energy 6") are yours. A song whose own file has a comment keeps it in the decks, and one The
    Crate hasn't rated yet waits (it can't tell)."""
    return judge(s, cur, said, ours, **how)[:2]


def judge(s, cur, said, ours, usb=False, drop=None, fix=None, back=None, kept=None):
    """row(), with how the row stands: (its new comment or None, the rating you typed there or 0, "" / "heal" (it
    holds The Crate's rating now, its mark lost: heal()) / "stuck" (a bare "Energy N" it can't tell from yours,
    left and asked about: OLD) / "fix" (one of those you said to replace with The Crate's: written) / "back" (one of
    yours Undo puts back over The Crate's own: written)).
    usb: a USB's library (a cloned stick has the same one: its mark may be the other stick's, so a bare one of The
    Crate's own, past or present, is never taken as yours there); drop: TYPED "drop"; fix, back: OLD's for this
    library; kept: TYPED "from" (one you said Keep mine to is yours: never asked about again).
    A bare "Energy N" on a row this library holds no mark for is never taken as yours: it may be one you typed before
    The Crate was installed, or The Crate's own from before its note was lost, even where The Crate rated the song
    something else since (an old USB's "Energy 4", the song rated 6 then 7 since). So it is asked about ("stuck")."""
    cur, want, yours = cur or "", s.get("energy_tag") or "", bool(s.get("energy_yours"))
    rels = [r for r in (s.get("rel"), s.get("was")) if r]
    last = set().union(*(said.get(r, ()) for r in rels))
    now = {want} if want and not yours else set()
    pool = set().union(*(ours.get(r, ()) for r in rels)) | now
    known = bool(last or pool) or any(r in ours for r in rels)
    bare = bool(BARE.fullmatch(cur))
    given = any(cur in (drop or {}).get(r, ()) for r in rels)  # (you went back to The Crate's rating from it)
    if last:
        to = comment(cur, want, cur) if cur in last | now else None  # (its own brought up to date; yours kept)
        his = cur not in last | now
        cant = his and bare and (given or (usb and cur in pool))
    else:
        to = comment(cur, want, None)  # (an empty one gets it; any other stays)
        his = cur not in pool and known  # (one of its own: can't tell)
        cant = bare  # (no mark: can't tell, whatever it rated the song before or since)
    mine = bool(cur) and any(cur in _strs((kept or {}).get(r)) for r in rels)  # (Keep mine: yours, never asked again)
    cant = cant and not mine
    put = next((back[r] for r in rels if (back or {}).get(r)), "")  # (one of yours Undo puts back)
    asked = bool(put) and cur == put and not mine  # (put back: asked about again, never taken as yours unasked)
    fixing = bool(want) and cur != want and any((fix or {}).get(r) == cur for r in rels)  # (Use The Crate's)
    typed = tagged(cur) if his and not cant and not given and not yours and not asked and not fixing else 0
    state = ""
    if s.get("comment"):
        to = None  # (the song's own comment is the song's)
    elif put and cur != put and not fixing and (cur in last or cur == want):
        to, state = put, "back"  # (The Crate's own went over it: yours goes back)
    elif fixing:
        to, state = want, "fix"
    elif (cant or asked) and want and cur != want:
        to, state = None, "stuck"
    elif not last and not yours and want and cur == want:
        state = "heal"
    return to, typed, state


def _olds(dir):
    o, out = _read(dir, OLD), {}
    for k in KINDS:
        v = o.get(k) if isinstance(o.get(k), dict) else {}
        out[k] = {lib: {r: c for r, c in rows.items() if c and isinstance(c, str)} for lib, rows in v.items()
                  if isinstance(rows, dict)}
    return out


def _old_change(dir, change):
    p = os.path.join(dir, OLD)
    with open(p + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        o = _olds(dir)
        was = json.dumps(o, sort_keys=True)
        out = change(o)
        o["was"] = {lib: {r: w for r, w in rows.items() if r in (o["stuck"].get(lib) or {})}
                    for lib, rows in o["was"].items()}  # (only for a row still asked about)
        for k in KINDS:  # (a library with none left goes)
            o[k] = {lib: rows for lib, rows in o[k].items() if rows}
        if json.dumps(o, sort_keys=True) != was:
            _write(dir, OLD, o)
    return out


def old(dir):
    """How many songs have an "Energy N" in a deck that The Crate can't tell from yours (Look): the page's line."""
    return len({r for rows in _olds(dir)["stuck"].values() for r in rows})


def listed(dir):
    """The rows the page asks about: [[rel, the "Energy N" in the deck], ...], one for each comment (a song can hold
    another in each library)."""
    return [list(p) for p in sorted({(r, c) for rows in _olds(dir)["stuck"].values() for r, c in rows.items()})]


def asked(dir):
    """The page's energy line: how many songs (n), each row it asks about ([rel, the deck's comment, the song's
    rating now: exactly what Use The Crate's writes, as the decks get it (a moved song's from its place before
    too: OLD "was"), what Keep mine leaves as its rating (your pick where you made one, else the comment's)]), and
    how many songs Use The Crate's replaced (gave: its Undo)."""
    o = _olds(dir)
    rows = sorted({(r, c) for v in o["stuck"].values() for r, c in v.items()})
    out = []
    if rows:
        note, mine = load(dir), picks(dir)
        moved = {r: w for v in o["was"].values() for r, w in v.items()}
        said = {r: (v.get("comment") or "") for r, v in _read(dir, CACHE).items() if isinstance(v, dict)}
        for r, c in rows:
            out.append([r, c, rating(note, mine, r, said.get(r, ""), moved.get(r, ""))[0], mine.get(r) or tagged(c)])
    return {"n": len({r for r, _ in rows}), "rows": out, "gave": len({r for v in o["gave"].values() for r in v})}


def _take(o, pairs, every):
    """The [rel, comment] pairs the page sent that it still asks about; none when one is gone (or, every: when
    the list isn't exactly the one the page showed)."""
    try:
        want = {(r, c) for r, c in pairs if isinstance(r, str) and isinstance(c, str)}
    except (TypeError, ValueError):
        return set()
    have = {(r, c) for rows in o["stuck"].values() for r, c in rows.items()}
    return want if want and want <= have and (not every or want == have) else set()


def keep_old(dir, pairs, every=False):
    """Keep mine: each [rel, comment] the page asks about stays in the decks as your own rating, as one you typed
    there (adopt: your pick here stays where you made one; a song with two, the first), never asked about or
    written over again (TYPED "from"): your other decks then get it in place of The Crate's. every: the whole list,
    only as the page showed it (its confirm). What it changed is kept for one Undo (undo_keep). Returns how many,
    0 when the list changed since (nothing done)."""
    def change(o):
        got = _take(o, pairs, every)
        if not got:
            return 0
        undo = {"rows": [], "n": {}, "new": {}, "drop": {}}
        with open(os.path.join(dir, MINE) + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            mine, t = _read(dir, MINE), _typed(dir)
            for r, c in sorted(got):
                if r not in mine and tagged(c):
                    mine[r] = undo["n"][r] = tagged(c)
                if c not in t["from"].setdefault(r, []):
                    t["from"][r].append(c)
                    undo["new"].setdefault(r, []).append(c)
                if c in t["drop"].get(r, ()):
                    t["drop"][r] = [x for x in t["drop"][r] if x != c]
                    undo["drop"].setdefault(r, []).append(c)
            t["drop"] = {r: v for r, v in t["drop"].items() if v}
            for lib, rows in o["stuck"].items():
                for r, c in list(rows.items()):
                    if (r, c) in got:
                        undo["rows"].append([lib, r, c, (o["was"].get(lib) or {}).get(r, "")])
                        del rows[r]
            t["undo"] = undo  # (only the last Keep mine has an Undo)
            _write(dir, TYPED, t)
            _write(dir, MINE, mine)
        return len(got)
    return _old_change(dir, change)


def undo_keep(dir, pairs):
    """Undo for the last Keep mine (pairs: the very [rel, comment]s it kept): each is asked about again, the rating
    it made goes (a pick you made since stays), and The Crate's goes back in your other decks at their next run.
    Returns how many songs, 0 when there is none to undo or it was for another list."""
    try:
        want = {(r, c) for r, c in pairs if isinstance(r, str) and isinstance(c, str)}
    except (TypeError, ValueError):
        return 0

    def change(o):
        with open(os.path.join(dir, MINE) + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            mine, t = _read(dir, MINE), _typed(dir)
            u = t.get("undo")
            if not u or not want or want != {(r, c) for _, r, c, _ in u["rows"]}:
                return 0
            for lib, r, c, w in u["rows"]:
                o["stuck"].setdefault(lib, {})[r] = c
                if w:
                    o["was"].setdefault(lib, {})[r] = w
            for r, n in u["n"].items():
                if mine.get(r) == n:
                    del mine[r]
            for r, cs in u["new"].items():
                t["from"][r] = [c for c in t["from"].get(r, []) if c not in cs]
            for r, cs in u["drop"].items():
                t["drop"][r] = t["drop"].get(r, []) + [c for c in cs if c not in t["drop"].get(r, [])]
            t["from"] = {r: v for r, v in t["from"].items() if v}
            del t["undo"]
            _write(dir, TYPED, t)
            _write(dir, MINE, mine)
            return len({r for _, r, _, _ in u["rows"]})
    return _old_change(dir, change)


def use_old(dir, pairs, every=False):
    """Use The Crate's: each [rel, comment] the page asks about gets the song's rating now (yours where you picked
    one) at its library's next run, only while the row still holds that very comment; each one replaced is kept
    (gave) for Undo. every: the whole list, only as the page showed it (its confirm). Returns how many, 0 when the
    list changed since (nothing done)."""
    def change(o):
        got = _take(o, pairs, every)
        for lib, rows in o["stuck"].items():
            for r, c in list(rows.items()):
                if (r, c) in got:
                    del rows[r]
                    o["fix"].setdefault(lib, {})[r] = c
                    o["gave"].setdefault(lib, {})[r] = c
                    (o["back"].get(lib) or {}).pop(r, None)  # (Undo undone: The Crate's after all)
        return len(got)
    return _old_change(dir, change)


def undo_old(dir, pairs=None):
    """Undo: each comment Use The Crate's replaced (pairs: only those [rel, comment]s, else every one) goes back at
    its library's next run (one not written over yet simply stays), and is asked about again. Returns how many
    songs, 0 with none to put back."""
    def change(o):
        only = None if pairs is None else {tuple(p) for p in pairs if isinstance(p, (list, tuple)) and len(p) == 2}
        got = set()
        for lib, rows in o["gave"].items():
            for r, c in list(rows.items()):
                if only is not None and (r, c) not in only:
                    continue
                got.add(r)
                del rows[r]
                if (o["fix"].get(lib) or {}).get(r) == c:
                    del o["fix"][lib][r]
                o["back"].setdefault(lib, {})[r] = c
                o["stuck"].setdefault(lib, {})[r] = c
        return len(got)
    return _old_change(dir, change)


def hide_old(dir):
    """The X on the done line: what Use The Crate's replaced is forgotten (no Undo after)."""
    def change(o):
        o["gave"] = {}
    _old_change(dir, change)


class Look:
    """One deck library's energy, row by row (each writer: one Look, row() for each row it reads, keep() once they
    are all read, before its commit): the ratings you typed there kept as yours (adopt), the rows that hold its
    rating now with their mark lost marked as its own (heal), and the bare "Energy N"s it can't tell from yours
    noted for the page to ask about (asked()), those you said Use The Crate's to written over and those Undo puts
    back written back. `old`: the names the library was kept under before (marks()); usb: judge()'s."""

    def __init__(self, dir, lib, *old, usb=False):
        self.dir, self.lib, self.usb = dir, lib, usb
        self.old = tuple(k for k in old if k and k != lib)
        self.said, self.ours, o = marks(dir, lib, *old), own(dir), _olds(dir)
        self.fix, self.back = {}, {}
        for k in reversed((lib,) + self.old):  # (this name's own over what it had under the ones before)
            self.fix.update(o["fix"].get(k) or {})
            self.back.update(o["back"].get(k) or {})
        t = _typed(dir)
        self.drop, self.kept = t["drop"], t["from"]
        self.typed, self.held, self.stuck, self.fixing, self.backing, self.seen = {}, {}, {}, {}, {}, set()
        self.moved = {}  # (a stuck row's song's place before it moved: asked())

    def row(self, s, cur):
        """The row's new comment, or None to leave it (judge())."""
        to, n, state = judge(s, cur, self.said, self.ours, self.usb, self.drop, self.fix, self.back, self.kept)
        rel, cur = s.get("rel"), cur or ""
        self.seen.add(rel)
        if n:
            self.typed[rel] = (n, cur)
        if state == "back":  # (yours goes back: asked about again, as it was)
            self.backing[rel] = self.stuck[rel] = to
        elif state:
            {"heal": self.held, "stuck": self.stuck, "fix": self.fixing}[state][rel] = cur
        if state in ("back", "stuck") and s.get("was"):
            self.moved[rel] = s["was"]
        return to

    def keep(self):
        adopt(self.dir, self.typed)
        heal(self.dir, self.lib, self.held, *self.old)

        def change(o):
            back, gave = {}, {}
            for k in reversed((self.lib,) + self.old):
                back.update(o["back"].get(k) or {})
                gave.update(o["gave"].get(k) or {})
            for k in self.old:  # (moved over to this name)
                for kind in KINDS:
                    o[kind].pop(k, None)
            fix = {r: c for r, c in (o["fix"].get(self.lib) or {}).items()
                   if r in self.fixing or self.fix.get(r) != c}  # (one the row no longer holds goes; asked since: kept)
            fix.update(self.fixing)  # (kept until the row no longer holds it: a write that fails tries again)
            # (one Undo puts back stays while it goes back or the row holds it, still asked about; a row you changed
            # since, or one you said Keep mine to, lets it go; one asked since, or not read this time, stays)
            back = {r: c for r, c in back.items() if self.back.get(r) != c or r not in self.seen
                    or self.backing.get(r) == c or self.stuck.get(r) == c}
            kept = _typed(self.dir)["from"]  # (Keep mine pressed while this run read: asked about no more)
            stuck = {r: c for r, c in self.stuck.items() if fix.get(r) != c and c not in kept.get(r, ())}
            moved = {r: self.moved[r] for r in stuck if r in self.moved}
            for k, v in (("fix", fix), ("stuck", stuck), ("back", back), ("gave", gave), ("was", moved)):
                o[k][self.lib] = v
        _old_change(self.dir, change)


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


def _keep(note, rel, rec):
    """A song's new rating in the note, the ones it had before kept beside it ("past": a deck comment holding one of
    them is still The Crate's, own())."""
    old = note.get(rel) or {}
    past = {e for e in [old.get("e")] + list(old.get("past") or ()) if isinstance(e, int) and 1 <= e <= 10}
    past.discard(rec.get("e"))
    if past:
        rec["past"] = sorted(past)
    note[rel] = rec


def _progress(dir, done, of, held=""):
    p = os.path.join(dir, PROGRESS)
    with open(p + ".tmp", "w") as f:
        f.write(f"{done}\t{of}\t{os.getpid()}\t{held}")
    os.replace(p + ".tmp", p)


def status(dir):
    """While the job runs: [done, of, the DJ app it waits for ("" while it rates)], else None."""
    try:
        with open(os.path.join(dir, PROGRESS)) as f:
            done, of, pid, *held = f.read().split("\t")
        os.kill(int(pid), 0)
        return [int(done), int(of), (held or [""])[0].strip()]
    except (ValueError, OSError):
        return None


def dj_open():
    """The DJ app open now ("rekordbox", "Engine DJ", ...), "" with none. One that can't be looked for counts as
    open: the job waits rather than take the Mac from a set."""
    import subprocess
    try:
        r = subprocess.run(["/usr/bin/pgrep", "-lx", "|".join(DJ_APPS)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "a DJ app"
    if r.returncode == 1:
        return ""
    got = (r.stdout.split("\n")[0].split(" ", 1) + [""])[1].strip() if r.returncode == 0 else ""
    return got if got in DJ_APPS else "a DJ app"


def workers():
    return max(1, min(2, (os.cpu_count() or 2) // 2))


def run(job):
    """Rates every song that needs it, two at a time at most and gently (the Mac stays quick), saving as it goes.
    While a DJ app is open it waits between songs (its progress saved, the page saying so) and goes on where it
    left off once it closes."""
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
        note, done, moved, of, k = load(dir), 0, 0, len(want), workers()
        _progress(dir, 0, of)
        from multiprocessing import Pool
        with Pool(k) as pool:
            left, going = list(want), []
            while left or going:
                held = dj_open() if left else ""
                while left and not held and len(going) < k:
                    going.append(pool.apply_async(_one, ((src, left.pop(0)),)))
                if going:
                    rel, rec = going.pop(0).get()
                    done += 1
                    if rec:
                        moved += (note.get(rel) or {}).get("e") != rec["e"]
                        _keep(note, rel, rec)
                    if done % SAVE_EVERY == 0:
                        _write(dir, NOTE, note)
                        _progress(dir, done, of)
                    continue
                _write(dir, NOTE, note)  # a DJ app is open: what is rated so far kept, and it waits for it to close
                while held:
                    _progress(dir, done, of, held)
                    time.sleep(WAIT)
                    held = dj_open()
                _progress(dir, done, of)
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
    """The job, on its own (detached, in the background), when some song needs rating, it isn't already running and
    no DJ app is open (the next look after it closes starts it). True if started."""
    import subprocess
    if not rels or not os.path.exists(py) or busy(dir) or dj_open() or not todo(dir, src, rels):
        return False
    err = open(log, "a") if log else subprocess.DEVNULL
    lead = [TASKPOLICY, "-b"] if os.path.exists(TASKPOLICY) else []
    try:
        p = subprocess.Popen(lead + [py, os.path.abspath(__file__)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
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
