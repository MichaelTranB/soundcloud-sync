"""A song's file swapped for another copy of the same song (a good copy of one that doesn't play through, a better
copy, the artist's original in place of a Soulseek one), with everything he did to it kept.

`replace()` runs while the old file is still there, just before it goes to the Trash:
  - the two files' sound is lined up (ffmpeg, the first 40 s, in the analyser's Python), so a copy that starts a few
    ms earlier or later is known, then put on rekordbox's clock (an MP3's start: mp3clock.py);
  - a note in dj-replaced.tsv (old, new, shift in ms, day): dj.follow() reads it, so every record and every deck
    library's row moves to the new file (playlists, cues, grid, analysis files) instead of getting a new song;
    usb_tidy doesn't, so the USB's old copy goes to the USB's Trash (usb-thrown.tsv) and the new file is copied;
  - his cues go to the new file as a Cue Editor save (cueedit.queue), moved by that shift, so every library and
    Engine DJ's own clock get them right; the beat grid the same (gridedit.put), when the start moved.
The sound is lined up at the start and a third and two thirds in; a lag counts only when it clearly beats every other
(a loop or beat-only intro matches a beat off nearly as well) and the places agree. A copy that can't be lined up
surely waits when the song has cues or a grid: the Library Manager's health card asks once ("Use it anyway", ASK),
and then they stay where they were; with neither it goes ahead. The log says so. Standard library only (dj.py and soulseek.py run on the Mac's own Python); numpy only in
`offset()`, which runs in the analyser's Python.
"""
import json, os, subprocess, sys, time

REPLACED = "dj-replaced.tsv"  # old rel, new rel, shift (ms, rekordbox's clock), day
DAMAGED = "damaged"  # better.tsv's third column: a good copy is looked for because this one doesn't play through
DRIFT = 0.25  # (seconds a file that doesn't play through may lose further on: swap.offset)
RATE = 11025  # what the sound is lined up at: a sample is 0.09 ms
SECS = 40
SEARCH = 3.0  # s: how far apart the two starts may be
WINDOW = 20  # s of sound lined up a third and two thirds into the song
LONGEST = 1200  # s: what is read of a song at most
CLEAR = 1.15  # the best lag must match this much better than any other more than 50 ms away
AGREE = 2.0  # ms: the places in the song must agree within this
NEAR = 1.0  # ms: closer than this is the same start
HERE = os.path.dirname(os.path.abspath(__file__))
PY = next((p for p in map(os.path.expanduser, ("~/.local/share/crate-dj/python/bin/python3",
                                               "~/.local/share/crate-dj/venv/bin/python")) if os.path.exists(p)), "")


def ffmpeg():
    import shutil
    return shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                                                       os.path.expanduser("~/.local/share/crate-mp3/bin/ffmpeg"),
                                                       os.path.expanduser("~/.local/bin/ffmpeg")) if os.path.exists(p)), "")


def pcm(path, tool, secs=LONGEST, rate=RATE):
    import numpy as np
    r = subprocess.run([tool, "-v", "error", "-nostdin", "-i", path, "-t", str(secs), "-ac", "1", "-ar", str(rate),
                        "-f", "s16le", "-"], capture_output=True, timeout=300)
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float64)


def lag(a, b):
    """Seconds b's stretch of sound comes later than a's, or None when it isn't clear: not alike enough (another
    master, silence), or another lag outside the best one's own 50 ms is nearly as good (a loop, a beat-only intro:
    a whole beat or bar off would match as well)."""
    import numpy as np
    if min(len(a), len(b)) < RATE * 5:
        return None
    a, b = a - a.mean(), b - b.mean()
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)  # c[k]: b[i + k] against a[i]
    lim = int(SEARCH * RATE)
    lags = np.concatenate([np.arange(0, lim + 1), np.arange(-lim, 0)])
    vals = np.concatenate([c[:lim + 1], c[n - lim:]])
    i = int(np.argmax(vals))
    k = int(lags[i])
    m = min(len(a), len(b)) - abs(k)
    if m < RATE * 5:
        return None
    sa = a[max(0, -k):max(0, -k) + m]
    sb = b[max(0, k):max(0, k) + m]
    r = float(np.dot(sa, sb) / (np.linalg.norm(sa) * np.linalg.norm(sb) + 1e-9))
    if r < 0.5:
        return None
    away = np.abs(lags - k) > int(0.05 * RATE)
    second = float(vals[away].max()) if away.any() else 0.0
    if second > 0 and vals[i] < CLEAR * second:
        return None
    y0, y1, y2 = (vals[(i - 1) % len(vals)], vals[i], vals[(i + 1) % len(vals)])
    frac = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) else 0.0
    return (k + max(-0.5, min(0.5, frac))) / RATE


def offset(old, new, tool=None, drift=0.0):
    """Seconds the new file's sound comes later than the old one's, both read by ffmpeg (Engine DJ's clock), or None
    when that isn't sure: lined up at the start and a third and two thirds in, every clear answer the same within
    AGREE ms and at least two of them (one, for a song too short for more). A loop or beat-only intro that can't tell
    one beat from the next, a copy that drifts, another master: None. drift (seconds): the old file doesn't play
    through, so the frames it loses move its sound by up to this much further on; it lines up at the start, and the
    start's answer is the one (a grid is laid from there)."""
    tool = tool or ffmpeg()
    return lined(pcm(old, tool), pcm(new, tool), drift) if tool else None


def lined(a, b, drift=0.0):
    """offset(), of two songs' sound already read (pcm)."""
    d = min(len(a), len(b)) / RATE
    spots = [(0.0, SECS)] + [(d * f, WINDOW) for f in (1 / 3, 2 / 3) if d * f + WINDOW <= d]
    got = [lag(a[int(t * RATE):int((t + w) * RATE)], b[int(t * RATE):int((t + w) * RATE)]) for t, w in spots]
    sure = [x for x in got if x is not None]
    if drift and got[0] is not None and len(sure) >= min(2, len(spots)) and max(sure) - min(sure) <= drift:
        return got[0]
    if not sure or len(sure) < min(2, len(spots)) or (max(sure) - min(sure)) * 1000 > AGREE:
        return None
    return sum(sure) / len(sure)


def measure(old, new, drift=0.0):
    """offset(), from the Mac's own Python: in the analyser's (numpy), or here when numpy is here. None: not lined up."""
    try:
        import numpy  # noqa: F401
        return offset(old, new, drift=drift)
    except ImportError:
        pass
    if not PY:
        return None
    try:
        r = subprocess.run([PY, os.path.join(HERE, "swap.py"), "offset", old, new, str(drift)], capture_output=True, text=True,
                           timeout=300)
        got = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else None
        return float(got) if got is not None else None
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        return None


def clock(dir, rel, path):
    """Seconds rekordbox's time runs ahead of ffmpeg's for this file: none for lossless files; an MP3's as
    mp3clock.py measured it, else what ffmpeg cuts from its start that rekordbox doesn't."""
    if os.path.splitext(path)[1].lower() != ".mp3":
        return 0.0
    import mp3clock
    m = mp3clock.load(dir).get(rel)
    if isinstance(m, dict) and "off" in m and not m.get("why"):
        return float(m["off"])
    try:
        head = mp3clock.header(path)
    except OSError:
        head = None
    return head["trim"] / head["rate"] if head else 0.0


def grade(path):
    """(lossless, bit depth, sample rate, kbps) of a file, by macOS's own afinfo; None when it can't be read."""
    import re
    try:
        out = subprocess.run(["afinfo", path], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    import audio
    t = re.search(r"^File type ID:\s*(\S+)", out, re.M)
    if not t or t.group(1) not in {**audio.LOSSLESS, **audio.LOSSY}:
        return None
    fmt = (re.search(r"^Data format:(.*)$", out, re.M) or [None, ""])[1]
    bits = re.search(r"^source bit depth:\s*[IF](\d+)", out, re.M)
    rate = re.search(r"(\d+) Hz", fmt)
    kbps = re.search(r"^bit rate:\s*(\d+)", out, re.M)
    return (t.group(1) in audio.LOSSLESS or " alac " in fmt, int(bits.group(1)) if bits else 0,
            int(rate.group(1)) if rate else 0, round(int(kbps.group(1)) / 1000) if kbps else 0)


def worse(new, old, damaged=False):
    """Why the copy that came in is of lower quality than the song it would replace ("" when it isn't, or when the
    old file can't be read to tell): lossy for lossless, fewer bits or a lower rate, a lower bit rate. damaged: the
    old one doesn't play through, so a lossy copy up to a tenth below its bit rate is no worse (a file that plays
    beats one that breaks off)."""
    a, b = grade(new), grade(old)
    if not a or not b:
        return ""
    if b[0] and not a[0]:
        return "lossy, for a lossless file"
    if a[0] and b[0] and (a[1] and b[1] and a[1] < b[1] or a[2] and b[2] and a[2] < b[2]):
        return f"{a[1]}-bit {a[2] / 1000:g} kHz, for {b[1]}-bit {b[2] / 1000:g} kHz"
    if not a[0] and not b[0] and a[3] and b[3] and a[3] < (b[3] * 0.9 if damaged else b[3] - 8):
        return f"{a[3]} kbps, for {b[3]} kbps"
    return ""


def jload(dir, name):
    try:
        with open(os.path.join(dir, name)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def rows(dir):
    try:
        with open(os.path.join(dir, REPLACED)) as f:
            return [(l.rstrip("\n").split("\t") + ["", "", ""])[:4] for l in f if l.strip()]
    except OSError:
        return []


def cues_of(dir, rel):
    """The song's cues as every library has them now ({key: cue}, rekordbox's clock), his waiting edit in."""
    import cueedit
    t = (jload(dir, "cues-state.json").get("tracks") or {}).get(rel) or {}
    return cueedit.view(dir, rel, t.get("truth") or t.get("alone") or {})


def grid_of(dir, rel):
    """(bpm, a downbeat in ms on rekordbox's clock, base when he set it) of the song's grid, or None. (Every one
    moves with the sound: the decks' rows and The Crate's own count go along to the new file.)"""
    import gridedit
    e = gridedit.load(dir).get(rel)
    if isinstance(e, dict) and e.get("bpm"):
        return e["bpm"], e["ms"], e.get("base")
    g = (jload(dir, "dj-tempo.json").get(rel) or {}).get("grid")
    if not g or not g.get("bpm"):
        return None
    import cueedit
    p = cueedit.grid(g, 0)
    if not p:
        return None
    bpm, ms = gridedit.from_page(p["bpm"], p["t0"], p["b0"])
    return bpm, ms, None


ASK = "swap-ask.json"  # {old rel: {"new": rel, "cues": n, "t": when, "ok": his "Use it anyway"}}


class Unsure(Exception):
    """The two copies couldn't be lined up surely and the song has cues or a grid: the swap waits (asked once)."""


def asks(dir):
    return jload(dir, ASK)


def _save_asks(dir, got):
    with open(os.path.join(dir, ASK + ".tmp"), "w") as f:
        json.dump(got, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(os.path.join(dir, ASK + ".tmp"), os.path.join(dir, ASK))


def ask(dir, old_rel, new_rel, cues):
    got = asks(dir)
    if (got.get(old_rel) or {}).get("new") != new_rel:  # (once per copy: a run tried again doesn't ask anew)
        got[old_rel] = {"new": new_rel, "cues": cues, "t": int(time.time()), "ok": False}
        _save_asks(dir, got)


def pending(dir):
    """The copies waiting for his "Use it anyway" (relative to the music folder): kept out of the library, the USB and
    the conversions meanwhile, so the song isn't there twice and the copy keeps the name his word is about."""
    return {a["new"] for a in asks(dir).values() if isinstance(a, dict) and a.get("new") and not a.get("ok")}


def waits(dir, old_rel, new_rel):
    """This very swap is waiting for his word: nothing to decode or line up again until he says."""
    a = asks(dir).get(old_rel) or {}
    return a.get("new") == new_rel and not a.get("ok")


def allowed(dir, old_rel, new_rel):
    a = asks(dir).get(old_rel) or {}
    return bool(a.get("ok")) and a.get("new") == new_rel


def allow(dir, old_rel):
    """His "Use it anyway": the swap goes ahead with his cues and grid where they were. False: nothing waits."""
    got = asks(dir)
    if old_rel not in got:
        return False
    got[old_rel]["ok"] = True
    _save_asks(dir, got)
    return True


def replace(dir, src, old, new, measure=measure):
    """old (still there) is about to go to the Trash for new: the note that carries every record and deck row over,
    and his cues and grid moved by the difference in start. Returns a few words for the log. Raises Unsure (nothing
    changed, his "Use it anyway" asked for once) when the copies can't be lined up surely and the song has cues or a
    grid that would land off."""
    old_rel, new_rel = os.path.relpath(old, src), os.path.relpath(new, src)
    if old_rel == new_rel:
        return ""
    s = measure(old, new)
    shift = None if s is None else round((s + clock(dir, new_rel, new) - clock(dir, old_rel, old)) * 1000.0, 1)
    cues = cues_of(dir, old_rel)
    if shift is None and (cues or grid_of(dir, old_rel)) and not allowed(dir, old_rel, new_rel):
        ask(dir, old_rel, new_rel, len(cues))  # never his cues moved blindly: the swap waits for his word
        raise Unsure(f"its sound couldn't be lined up surely with {os.path.basename(new)}: waiting for your "
                     "\"Use it anyway\" on the Library Manager page")
    if not any(r[0] == old_rel and r[1] == new_rel for r in rows(dir)):  # (a swap tried again: noted once)
        with open(os.path.join(dir, REPLACED), "a") as f:
            f.write(f"{old_rel}\t{new_rel}\t{'' if shift is None else shift}\t{time.strftime('%Y-%m-%d')}\n")
    move = shift or 0.0
    said = []
    if cues:
        import cueedit  # (always: Engine DJ reads the new file on its own clock, even when rekordbox's is the same)
        want = {k: dict(v, ms=max(0, int(round(v["ms"] + move)))) for k, v in cues.items() if isinstance(v, dict)}
        cueedit.queue(dir, new_rel, cues, want)
        said.append(f"{len(want)} cue{'s' if len(want) != 1 else ''}")
    g = grid_of(dir, old_rel)
    if g and (abs(move) > NEAR or abs(clock(dir, new_rel, new) - clock(dir, old_rel, old)) * 1000 > NEAR):
        import gridedit
        bpm, ms, base = g
        # his own grid moves to the new file, Reset going back to what it came with. The old file's stays until
        # the swap is done (done()): a swap tried again (the Trash said no) finds its grid already there and
        # leaves it, never writing the analysed grid over his
        if new_rel not in gridedit.load(dir):
            b = (base[0], base[1] + move) if base else (bpm, ms + move)
            gridedit.put(dir, new_rel, bpm, ms + move, was=b, why="replaced by another copy")
        said.append("the beat grid")
    how = "kept as they were (you said use it anyway)" if shift is None and allowed(dir, old_rel, new_rel) else \
        "kept as they were (the two copies' sound couldn't be lined up)" if shift is None else \
        "kept (both copies start together)" if abs(shift) <= NEAR else f"moved {shift:+.0f} ms with the sound"
    return (" and ".join(said) + f" {how}") if said else ""


def done(dir, src, old, new):
    """The old file is in the Trash: the swap is finished, and its grid edit (now the new file's, replace()) goes.
    One that wasn't moved (the copies start together) stays for dj.follow to carry over."""
    import gridedit
    old_rel, new_rel = os.path.relpath(old, src), os.path.relpath(new, src)
    got = asks(dir)
    if got.pop(old_rel, None) is not None:
        _save_asks(dir, got)
    with gridedit._lock(dir):
        edits = gridedit.load(dir)
        if old_rel in edits and new_rel in edits and old_rel != new_rel:
            edits.pop(old_rel)
            gridedit.save(dir, edits)


if __name__ == "__main__" and len(sys.argv) in (4, 5) and sys.argv[1] == "offset":
    print(json.dumps(offset(sys.argv[2], sys.argv[3], drift=float(sys.argv[4]) if len(sys.argv) == 5 else 0.0)))
