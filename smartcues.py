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

VERSION = 1   # raise it to work every song out again after a change here
NAMES = ("Intro", "Build-up", "Drop", "Breakdown", "Outro")
# rekordbox's phrase kinds in its "high" mood (the one it picks for EDM): 1 Intro, 2 Up, 3 Down, 5 Chorus, 6 Outro.
HIGH = {1: "Intro", 2: "Build-up", 3: "Breakdown", 5: "Drop", 6: "Outro"}
# its "mid" and "low" moods: Intro and Outro are sure, the rest (Verse, Bridge, Chorus) is judged by the sound
MIDLOW = {1: "Intro", 10: "Outro"}
# how big a change starts a new part (dB of bass, loudness, highs), and how near the loudest a drop is (dB)
# (tuned on 31 bass songs against rekordbox's phrases, checked on 31 others)
STEP = {"bass": 4.0, "loud": 4.0, "high": 4.0, "on8": 0.7, "on4": 1.3, "drop_bass": 3.0, "drop_loud": 2.5}
COLORS = {"Intro": "#00e0ff", "Build-up": "#ffa000", "Drop": "#e62828", "Breakdown": "#305aff", "Outro": "#b432ff"}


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


def boundaries(F):
    """The bars where a new part starts: on the 8-bar phrase grid that changes most, every step where the bass,
    the loudness or the highs move a lot (4 bars each side, by their median, so one fill bar doesn't count); on a
    4-bar step only when the change is big."""
    n = len(F)
    if n < 12:
        return [0]
    D = np.maximum(F[:, :3], F[:, :3].max(0) - 40)  # silence counts as 40 dB down, no lower
    nov = np.zeros(n)
    for b in range(1, n - 1):
        w = min(4, b, n - b)
        d = np.abs(np.median(D[b:b + w], 0) - np.median(D[b - w:b], 0))
        nov[b] = max(d[1] / STEP["bass"], d[0] / STEP["loud"], d[2] / STEP["high"])
    best = max(range(8), key=lambda o: nov[o::8].mean() if len(nov[o::8]) else 0)
    out = [0]
    for b in range(1, n):
        if nov[b] >= (STEP["on8"] if (b - best) % 8 == 0 else STEP["on4"] if (b - best) % 4 == 0 else 99):
            if b - out[-1] >= 4:
                out.append(b)
            elif out[-1] and nov[b] > nov[out[-1]]:
                out[-1] = b
    return out


def label(F, cuts, sure=None):
    """A part's name for each stretch between cuts (sure: names already known, None where not)."""
    n = len(F)
    spans = [(a, b) for a, b in zip(cuts, cuts[1:] + [n])]
    mean = [F[a:b].mean(0) for a, b in spans]
    loud = np.array([m[0] for m in mean])
    bass = np.array([m[1] for m in mean])
    kick = np.array([m[3] for m in mean])
    top_bass, top_loud = np.percentile(bass, 90), np.percentile(loud, 90)
    names = []
    for i, (a, b) in enumerate(spans):
        if sure and sure[i]:
            names.append(sure[i])
            continue
        full = bass[i] >= top_bass - STEP["drop_bass"] and loud[i] >= top_loud - STEP["drop_loud"]
        names.append("Drop" if full else "Breakdown")
    # a build-up: the part (8 bars or fewer of rising sound, or simply the one) right before a drop that isn't one
    for i in range(len(spans) - 1):
        if names[i] != "Drop" and names[i + 1] == "Drop" and not (sure and sure[i]):
            a, b = spans[i]
            rise = F[b - 1, 0] - F[a, 0] if b - a > 1 else 0
            if b - a <= 16 or rise > 2 or kick[i] < kick[i + 1] * 0.8:
                names[i] = "Build-up"
    # the start, before anything loud, is the Intro; the end, after the last drop, the Outro
    first = next((i for i, x in enumerate(names) if x in ("Drop", "Build-up")), len(names))
    for i in range(first):
        if not (sure and sure[i]):
            names[i] = "Intro"
    if names and not (sure and sure[0]):
        names[0] = "Intro"
    last = max((i for i, x in enumerate(names) if x == "Drop"), default=-1)
    if 0 <= last < len(names) - 1:
        for i in range(last + 1, len(names)):
            if not (sure and sure[i]) and names[i] != "Build-up":
                names[i] = "Outro"
    elif last == len(names) - 1 and len(spans) > 3 and spans[-1][1] - spans[-1][0] >= 16:
        a, b = spans[-1]
        if F[b - 8:b, 0].mean() < loud[last] - 2:  # a long last drop that fades: its last 8 bars are the outro
            spans.append((b - 8, b))
            names.append("Outro")
            cuts = cuts + [b - 8]
    return names, cuts


def rb_grid(dat):
    """rekordbox's beat grid from its .DAT: [(seconds on its clock, beat in bar 1-4)]."""
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox.anlz import AnlzFile
    tag = AnlzFile.parse_file(dat).get_tag("PQTZ")
    beats_, _, times = tag.get()
    return [(float(t), int(b)) for b, t in zip(beats_, times)]


def pssi_parts(ext, grid):
    """rekordbox's phrases: ([(seconds on rekordbox's clock, name or None)], mood) from its .EXT and its grid."""
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox.anlz import AnlzFile
    f = AnlzFile.parse_file(ext)
    if "PSSI" not in f.tag_types:
        return [], 0
    tag = f.get_tag("PSSI").content
    out = []
    for e in tag.entries:
        if 1 <= e.beat <= len(grid):
            out.append((grid[e.beat - 1][0], (HIGH if tag.mood == 1 else MIDLOW).get(e.kind)))
    return sorted(out), int(tag.mood)


def merge(names, starts):
    """One point where each part starts (the same part twice in a row is one); numbered: Drop, Drop 2..."""
    out, seen, prev = [], {}, None
    for name, s in zip(names, starts):
        if name == prev:
            continue
        prev = name
        seen[name] = seen.get(name, 0) + 1
        if name in ("Intro", "Outro") and seen[name] > 1:
            continue
        out.append({"s": round(float(s), 3), "label": name if seen[name] == 1 else f"{name} {seen[name]}"})
    return out


def points(path, pssi=None):
    """The song's parts in time order, on rekordbox's clock: {"points", "bar": a bar in seconds, "lead": rekordbox's
    clock less ffmpeg's, "from": "rekordbox" (its phrases) or "sound"}. pssi: (ext, dat), rekordbox's analysis
    files for the song. With rekordbox's grid the parts start on its downbeats."""
    rb = None
    if pssi and pssi[1] and os.path.isfile(pssi[1]):
        try:
            rb = rb_grid(pssi[1]) or None
        except Exception:
            rb = None
    parts, mood = [], 0
    if rb and pssi[0] and os.path.isfile(pssi[0]):
        try:
            parts, mood = pssi_parts(pssi[0], rb)
        except Exception:
            parts = []
    if parts and all(n for _, n in parts):  # rekordbox named every part: its own phrases, as they are
        bar = 4 * (rb[-1][0] - rb[0][0]) / max(len(rb) - 1, 1)
        return {"points": merge([n for _, n in parts], [t for t, _ in parts]), "bar": round(bar, 4),
                "lead": beats.lead(path), "from": "rekordbox"}
    g, W = beats.analyse(path)
    late = beats.LATE + g["lead"]
    starts, P = bars(g)
    starts = [s for s in starts if s < g["secs"] - P]
    if not starts:
        return {"points": [], "bar": 4 * P, "lead": g["lead"], "from": "sound"}
    F = profile(W, starts, g["secs"])
    if parts:  # rekordbox's phrase starts, with the names it didn't give worked out from the sound
        cuts, sure, at = [], [], []
        for t, name in parts:
            b = int(np.argmin([abs(s + late - t) for s in starts]))
            if cuts and b <= cuts[-1]:
                continue
            cuts.append(b), sure.append(name), at.append(t)
        if cuts[0] != 0:
            cuts, sure, at = [0] + cuts, [None] + sure, [starts[0] + late] + at
        names, cuts2 = label(F, cuts, sure)
        at += [starts[c] + late for c in cuts2[len(cuts):]]  # an Outro split off a long last drop
        return {"points": merge(names, at), "bar": round(4 * P, 4), "lead": g["lead"], "from": "rekordbox"}
    cuts = boundaries(F)
    names, cuts = label(F, cuts)
    at = [starts[c] + late for c in cuts]
    if rb:  # onto rekordbox's own downbeats, where they're near (its grid is the one its decks play by)
        downs = np.array([t for t, k in rb if k == 1])
        if len(downs):
            at = [float(downs[np.argmin(np.abs(downs - t))]) if np.min(np.abs(downs - t)) < 2 * P else t for t in at]
    return {"points": merge(names, at), "bar": round(4 * P, 4), "lead": g["lead"], "from": "sound"}


FILE = "smart-cues.json"


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) and isinstance(got.get("songs"), dict) else {"songs": {}}
    except (OSError, ValueError):
        return {"songs": {}}


def save(dir, data):
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(dir, FILE))


KEEP = ("placed", "noroom", "asked", "kept", "gone", "off", "rev", "srev")  # what stays when a song is worked out again


def find(dir, src, rels, pssi, budget=240.0, data=None):
    """Works out the parts of the songs not done yet (or changed since), for up to budget seconds; the rest next
    run. pssi: {rel: (ext, dat)} where rekordbox has analysed the song. Returns the data (saved)."""
    data = data or load(dir)
    songs = data["songs"]
    t0, changed = time.time(), False
    for rel in rels:
        path = os.path.join(src, rel)
        try:
            st = os.stat(path)
        except OSError:
            continue
        have = songs.get(rel) or {}
        rb = bool(pssi.get(rel))
        if have.get("v") == VERSION and have.get("size") == st.st_size and have.get("rb", rb) == rb:
            continue
        if have.get("placed") and have.get("v") == VERSION:  # its cues are in: a new tag or analysis changes nothing
            have.update(size=st.st_size, rb=rb)
            changed = True
            continue
        if time.time() - t0 > budget:
            break
        try:
            got = points(path, pssi.get(rel))
        except Exception as e:  # a file that can't be decoded: said once, tried again when it changes
            got = {"points": [], "bar": 0, "lead": 0, "from": "", "error": str(e)[:200]}
        songs[rel] = {**{k: v for k, v in have.items() if k in KEEP}, **got,
                      "v": VERSION, "size": st.st_size, "rb": rb}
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
