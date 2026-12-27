"""Learn from your own cues: songs you marked as cued the way you want them teach the smart cue setter where your
parts start and what you call them.

Each marked song's cues (read from rekordbox on this Mac, never written) are matched to the parts smartcues.py
finds, on rekordbox's bars: a cue at the bar where it puts a part of the same kind is a hit. "Learn" tries the
setter's settings (smartcues.STEP) one at a time, keeps each change that gets more of your cues right without
adding cues you didn't set, and keeps the result only when it beats the settings it started from. It also learns
how you name cues: "Drop 1" for the first drop, the bar after the name ("Drop 1 (37.1)"), a "1.1 Bars" cue on the
first downbeat.

Settings learnt here are this Mac's own (smart-learn.json); Reset puts back the built-in ones. The marks, the
settings and the last result need only the standard library (the page's server reads them); learning itself runs
on The Crate's own python: `python3 cuelearn.py learn <The Crate's folder> <music folder>`."""
import bisect, json, math, os, re, sys, time

FILE = "smart-learn.json"
PROGRESS = "smart-learn-progress.json"  # how far a Learn has got, for the page: {"step", "done", "total"}
PARTS = {"Intro", "Build-up", "Drop", "Breakdown", "Outro"}  # (smartcues.NAMES)
# rekordbox's colour codes Michael gives each part (a cue named only by its bar goes by its colour)
BYCOLOR = {38: "Build-up", 32: "Build-up", 42: "Drop", 1: "Breakdown", 56: "Outro", 9: "Intro", 5: "Intro",
           22: "Start"}
PATTERNS = (("Intro", r"intro"), ("Build-up", r"build[\s-]*up"), ("Drop", r"drop"), ("Breakdown", r"break\s*down"),
            ("Outro", r"outro"), ("Other", r"verse|bridge|chorus|hook"))
# the settings Learn tries, each value in turn (today's first)
CHOICES = {
    "names": ["all", "ends", "none"], "cuts": ["rb", "both"], "snap": [0.0, 1.0],
    "on8": [0.7, 0.5, 1.0], "on4": [1.3, 99.0], "on16": [0.7, 0.4], "gap": [4, 8],
    "kick_drop": [99.0, 3.0, 4.0], "drop_bass": [3.0, 4.5], "drop_loud": [2.5, 4.0],
    "intro": ["first", "entry"], "outro": [0, 8], "grid": ["phrase"], "full": [3.0, 2.0, 4.5],
}


def kinds(name, color=None):
    """The parts a cue of yours may mark, from its name (or its colour when the name is only a bar): a set of
    "Intro", "Build-up", "Drop", "Breakdown", "Outro"; {"Start"} for the 1.1 Bars cue, {"Hit"} for a late hit,
    {"Other"} for anything else (a verse, a vocal)."""
    n = (name or "").lower()
    if re.search(r"1\.1\s*bars", n):
        return {"Start"}
    if re.search(r"\bhit\b|fake", n):
        return {"Hit"}
    out = {k for k, pat in PATTERNS if re.search(pat, n)}
    if not out and re.fullmatch(r"\s*\(?\d+\.\d\)?\s*", n) and color in BYCOLOR:
        out.add(BYCOLOR[color])
    return out or {"Other"}


def barno(t, at):
    """Where a time (rekordbox's clock) is in the song's bars, counting from 1 (bar 9 halfway: 9.5)."""
    at = [float(x) for x in at]
    if len(at) < 2:
        return 1.0
    i = max(0, min(bisect.bisect_right(at, t + 1e-3) - 1, len(at) - 2))
    return i + 1 + (t - at[i]) / (at[i + 1] - at[i])


def truth(cues, at):
    """Your cues [(seconds on rekordbox's clock, name, colour code)] as [{"bar", "kinds", "name"}]."""
    return [{"bar": barno(s, at), "kinds": kinds(nm, col), "name": nm or ""} for s, nm, col in cues]


def score(pred, tru, tol=0.5):
    """pred: [(bar, part)]. Each of your part cues is a hit (a point within half a bar, of that part), wrong (a
    point there, another part) or missed; an extra is a point at a bar where you put no cue."""
    want = [t for t in tru if t["kinds"] & PARTS]
    hit = wrong = miss = 0
    used = set()
    for t in want:
        near = [(abs(b - t["bar"]), i) for i, (b, _) in enumerate(pred) if abs(b - t["bar"]) <= tol and i not in used]
        if not near:
            miss += 1
            continue
        i = min(near)[1]
        used.add(i)
        if pred[i][1] in t["kinds"]:
            hit += 1
        else:
            wrong += 1
    other = [t["bar"] for t in tru if not t["kinds"] & PARTS]  # (a point on your start, hit or verse cue is fine)
    extra = sum(1 for i, (b, _) in enumerate(pred) if i not in used and not any(abs(b - o) <= tol for o in other))
    return {"hit": hit, "wrong": wrong, "miss": miss, "extra": extra, "n": len(want)}


def total(examples, step):
    """The counts over all examples [(analysed song, truth)] with these settings."""
    import smartcues
    tot = {"hit": 0, "wrong": 0, "miss": 0, "extra": 0, "n": 0}
    for song, tru in examples:
        pred = [(barno(p["s"], song["at"]), p["label"].split(" ")[0]) for p in smartcues.place(song, step)]
        for k, v in score(pred, tru).items():
            tot[k] += v
    return tot


def merit(t):
    """One number to better: your cues got right, less half a point for each cue you didn't set."""
    return t["hit"] - 0.5 * t["extra"] - 0.25 * t["wrong"]


ROUNDS = 4  # (fit: rounds at most)


def fit(examples, start=None, tick=None):
    """Settings that get more of your cues right: each setting in turn, each of its values, kept when it's better
    (ties: the one nearer the built-in settings), until a round changes nothing. Returns (step, counts).
    tick(done, total): each setting tried, out of the most it could try (the rest skipped when it settles early)."""
    import smartcues
    step = {k: smartcues.STEP[k] for k in CHOICES}
    step.update({k: v for k, v in (start or {}).items() if k in CHOICES})
    near = lambda s: -sum(s[k] != smartcues.STEP[k] for k in CHOICES)
    best = (merit(total(examples, step)), near(step))
    per = sum(len(vals) - (step[k] in vals) for k, vals in CHOICES.items())
    most, done = ROUNDS * per, 0
    for _ in range(ROUNDS):
        moved = False
        for k, vals in CHOICES.items():
            for v in vals:
                if v == step[k]:
                    continue
                trial = {**step, k: v}
                sc = (merit(total(examples, trial)), near(trial))
                if sc > best:
                    best, step, moved = sc, trial, True
                done += 1
                if tick:
                    tick(min(done, most), most)
        if not moved:
            break
    if tick:
        tick(most, most)
    return step, total(examples, step)


def held_out(examples, start=None):
    """How well learning does on songs it didn't learn from: each song in turn left out, the settings learnt from
    the rest, scored on it. Returns (counts learnt, counts with the starting settings), both over the left-out songs."""
    import smartcues
    got = {"hit": 0, "wrong": 0, "miss": 0, "extra": 0, "n": 0}
    was = dict(got)
    for i in range(len(examples)):
        step, _ = fit(examples[:i] + examples[i + 1:], start)
        for k, v in total([examples[i]], step).items():
            got[k] += v
        for k, v in total([examples[i]], {**smartcues.STEP, **(start or {})}).items():
            was[k] += v
    return got, was


def style(names):
    """How you name your cues, from their names: {"number": "Drop 1" for a first drop, "bars": the bar after the
    name ("Drop 1 (37.1)"), "start": a "1.1 Bars" cue on the first downbeat, "nine": an Intro on 9.1}. None where
    your cues don't say."""
    parts = [n for n in names if n and kinds(n) & PARTS]
    out = {"number": None, "bars": None, "start": None, "nine": None}
    if any(kinds(n) == {"Intro"} and re.search(r"\(?\s*9\.1\s*\)?\s*$", n) for n in parts):
        out["nine"] = True
    if parts:
        numbered = [n for n in parts if re.search(r"(intro|up|drop|down|outro)\s*1\b", n, re.I)]
        out["number"] = len(numbered) * 2 >= sum(1 for n in parts if re.search(r"drop|build", n, re.I)) > 0 or None
        out["bars"] = sum(1 for n in parts if re.search(r"\d+\.\d\)?\s*$", n)) * 2 > len(parts)
    if names:
        out["start"] = any(kinds(n) == {"Start"} for n in names if n)
    return out


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save(dir, data):
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(dir, FILE))


def step(dir):
    """This Mac's learnt settings for the smart cue setter ({} for the built-in ones)."""
    got = load(dir).get("step") or {}
    return {k: v for k, v in got.items() if k in CHOICES and v in CHOICES[k]}


def tag(st):
    """A short mark of the settings a song's parts were worked out with (a song worked out with others is redone)."""
    return json.dumps({k: st[k] for k in sorted(st)}, sort_keys=True) if st else ""


def learn(dir, examples, names, rels=(), split=None, habit="", count=None):
    """Learns from your songs: examples [(analysed song, truth)], names: all their cue names. Saves the settings
    (when they beat the ones in use) and the naming style; returns the line for the page (kept as last). split:
    (songs you marked, other songs with your cues), for the line; habit: habits(), said too. count: the songs
    once each, for the cues counted in the line (examples has a marked song WEIGHT times)."""
    import smartcues
    now = {**smartcues.STEP, **step(dir)}
    before = total(examples, now)
    new, after = fit(examples, step(dir), lambda done, most: progress(dir, "Trying settings", done, most))
    kept = merit(after) > merit(before)
    if count is not None:  # (said as they are: each song once)
        before, after = total(count, now), total(count, {**smartcues.STEP, **new})
    n = before["n"]
    if not n:
        line = "No part cues (Intro, Build-up, Drop, Breakdown, Outro) on the marked songs yet"
    elif not kept:
        line = f"Already as good as it gets on these songs: {before['hit']} of {n} of your cues right"
    else:
        line = (f"Learnt from {len(count if count is not None else examples)} songs: {before['hit']} → {after['hit']} of your {n} cues right. "
                "Songs not cued yet get your style")
    if split and n:
        line = (f"From {split[0]} song{'s' * (split[0] != 1)} you marked and {split[1]} more with your cues"
                f"{': ' + habit if habit else ''}. " + line.split(": ", 1)[-1] if kept else
                f"From {split[0]} song{'s' * (split[0] != 1)} you marked and {split[1]} more with your cues"
                f"{': ' + habit if habit else ''}. " + line)
    data = load(dir)  # (read again: songs marked or unmarked while it learnt stay so)
    if kept:
        data["step"] = {k: v for k, v in new.items() if v != smartcues.STEP[k]}
    data["style"] = {k: v for k, v in style(names).items() if v is not None}
    data["style_at"] = int(time.time())  # (when the style itself last changed: the cloud's newest-wins goes by it)
    data.pop("style_from", None)  # (learnt here, from these songs: cloud.sync_shared may share it)
    data["last"] = {"before": before, "after": after if kept else before, "songs": len(set(rels)) or len(examples),
                    "at": int(time.time()), "line": line, "from": list(rels) if n else []}  # (from: the songs it learnt from)
    if split:
        data["last"].update(marked=split[0], more=split[1], habits=habit)
    save(dir, data)
    return line


def progress(dir, what, done, most):
    """Notes how far a Learn has got (smart-learn-progress.json): the page shows "Reading your songs: 2 of 5"."""
    try:
        tmp = os.path.join(dir, PROGRESS + ".tmp")
        with open(tmp, "w") as f:
            json.dump({"step": what, "done": int(done), "total": int(most)}, f)
        os.replace(tmp, os.path.join(dir, PROGRESS))
    except OSError:  # (only the page's progress bar: never stops a Learn)
        pass


def how_far(dir):
    """How far the Learn running now has got: {"step", "done", "total"}, or None."""
    try:
        with open(os.path.join(dir, PROGRESS)) as f:
            got = json.load(f)
        return {"step": str(got["step"]), "done": int(got["done"]), "total": int(got["total"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def marked(dir):
    """The songs you marked as cued the way you want ("Learn from this song")."""
    return [r for r in load(dir).get("songs") or [] if isinstance(r, str)]


def mark(dir, rel, on=True):
    """Marks a song to learn from (on), or takes the mark off: "Don't learn from this song", so it stays out of
    Learn's other songs too (never) until it's marked again."""
    data = load(dir)
    got = [r for r in data.get("songs") or [] if isinstance(r, str) and r != rel]
    data["songs"] = sorted(got + [rel]) if on else got
    never = [r for r in data.get("never") or [] if isinstance(r, str) and r != rel]
    data["never"] = never if on else sorted(never + [rel])
    if not data["never"]:
        data.pop("never")
    save(dir, data)


def never(dir):
    """The songs you said not to learn from (mark(rel, False))."""
    return [r for r in load(dir).get("never") or [] if isinstance(r, str)]


def code(color):
    """rekordbox's colour code for a cue's colour ("#e62828" or "e62828": 42), None if it isn't one of its own."""
    import cues
    c = "#" + str(color or "").lstrip("#").lower()
    return next((k for k, v in cues.HOT.items() if v == c), None)


def examples(src, rels, pssi, mine, tick=None, used=None, grids=None):
    """The marked songs, analysed, with your cues: [(song, truth)], and all your cue names. pssi: {rel: (ext,
    dat)}, rekordbox's analysis files; mine(rel): your cues in the song, [{"ms" on rekordbox's clock, "name",
    "color"}] (The Crate's smart cues left out). A song that can't be read is left out. tick(done, total): each
    song read. grids: each song's grid (smartedit.grids()), the one your cues were set on."""
    import smartcues
    out, names = [], []
    for n, rel in enumerate(rels):
        if tick:
            tick(n, len(rels))
        have = [c for c in mine(rel) or [] if c and "ms" in c]
        if not have:
            continue
        try:
            path = os.path.join(src, rel)
            grid = {k: v for k, v in smartcues.by((grids or {}).get(rel), path).items() if k != "mine"}
            song = smartcues.by_yours(smartcues.analyse(path, pssi.get(rel), **grid),
                                      lambda lead: [c["ms"] / 1000 for c in have])
        except Exception:
            continue
        if not len(song["F"]):
            continue
        if used is not None:
            used.append(rel)
        tru = truth([(c["ms"] / 1000, c.get("name") or "", code(c.get("color"))) for c in have], song["at"])
        for t, c in zip(tru, have):  # (where you keep each kind, and its colour: shape())
            t["pad"], t["color"] = c.get("pad"), c.get("color")
        out.append((song, tru))
        names += [c.get("name") or "" for c in have]
    return out, names


def reset(dir):
    """Back to the built-in settings and names (the marked songs stay marked); style.json too, as an empty style
    newer than the account's copy, so that one can't bring the old style back."""
    data = load(dir)
    data.pop("step", None), data.pop("style", None), data.pop("last", None), data.pop("style_from", None)
    data["style_at"] = int(time.time())  # (a reset is a change too: it reaches the account and the other Macs)
    save(dir, data)
    save_style(dir, {})


def pssi_of(src, rels):
    """{rel: (ext, dat)}: rekordbox's analysis files for these songs on this Mac, read from its library (never
    written); {} without rekordbox."""
    import cues
    try:
        db = cues.mac_open(None)
    except Exception:
        return {}
    try:
        have = cues.mac_read(db, src, rels)
        share = os.environ.get("REKORDBOX_SHARE") or os.path.join(os.path.dirname(cues.mac_file(db, None)), "share")
        if not os.path.isdir(share):
            share = os.path.expanduser("~/Library/Pioneer/rekordbox/share")
        out = {}
        for rel, h in have.items():
            if h.get("anlz"):
                dat = share + h["anlz"] if h["anlz"].startswith("/") else os.path.join(share, h["anlz"])
                out[rel] = (dat[:-4] + ".EXT", dat)
        return out
    except Exception:
        return {}
    finally:
        try:
            db.close()
        except Exception:
            pass


def yours(dir, rel, strict=False):
    """Your cues in a song as the Cue Editor shows them: the ones every deck shares (cues-state.json, cues.py), or
    rekordbox's own when cues aren't kept in step, with an edit of yours not carried yet already in; hot and memory
    cues, less the smart cues The Crate put there that are still as it put them (under an earlier name or at an
    earlier time too, cues.smart_ours), in this file or in another copy of the song (the same name, another format:
    the decks share their cues, others()), whether this file has smart cues worked out or not. strict: an error when
    the shared cues are there but can't be read, not none."""
    import cueedit, cues, dj, smartedit
    state = {}
    try:
        with open(os.path.join(dir, "cues-state.json")) as f:
            state = json.load(f)
        track = (state.get("tracks") or {}).get(rel) or {}
    except (OSError, ValueError, AttributeError) as e:
        if strict and not isinstance(e, FileNotFoundError):  # (no file: nothing was ever kept)
            raise
        state, track = {}, {}
    shown = cueedit.view(dir, rel, track.get("truth") if dj.options(dir)["cues"] else track.get("alone"))
    songs = smartedit.view(dir)["songs"]
    song = songs.get(rel) or {}
    timed = {k: c for k, c in shown.items() if isinstance(c, dict) and isinstance(c.get("ms"), (int, float))}
    crates = cues.smart_crates(rel, song, cues.smart_copies(songs)(rel), "mac", timed, state)
    ours = [(p["s"], smartedit.forms(song, p["s"], smartedit.shown(song, p)))
            for p in smartedit.ids(song) if p["id"] in smartedit.placed(song)]
    out = []
    for k, c in timed.items():
        if k in crates or c.get("end") is None and any(  # (a loop is yours: The Crate puts none)
                abs(c["ms"] / 1000 - s) < 0.01 and c.get("name") in names for s, names in ours):
            continue
        out.append(unnamed(state, rel, dict(c, pad=k)))
    return out


def unnamed(state, rel, cue):
    """A cue of yours ({..., "pad"}) without the name The Crate gave it (cuename.py): the spot is yours, the part is
    its own guess, never something to learn from."""
    gave = (((state.get("labels") or {}).get(rel) or {}).get("gave") or {}).get(cue["pad"])
    return {k: v for k, v in cue.items() if k != "name"} if gave and gave[1] == cue.get("name") else cue


WEIGHT = 3  # a song you marked counts as this many of the others with cues of yours


def others(dir, skip=()):
    """Every other song with cues you set yourself that mark a part (Intro, Build-up, Drop, Breakdown, Outro, by
    name or colour): {rel: [your cues]}, from the cues every deck shares (cues-state.json; rekordbox's own when cues
    aren't kept in step). A cue The Crate put (smartedit.placed, as it put it or as you set it on the page) is left
    out, in the song or in another copy of it (the same name, another format: the decks share their cues)."""
    import cues, dj, smartedit
    try:
        with open(os.path.join(dir, "cues-state.json")) as f:
            state = json.load(f)
            tracks = state.get("tracks") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    songs = smartedit.load(dir).get("songs") or {}
    side = "truth" if dj.options(dir)["cues"] else "alone"
    twins, out = cues.smart_copies(songs), {}
    for rel, t in tracks.items():
        have = (t or {}).get(side) or {}
        if rel in skip or not isinstance(have, dict) or not have:
            continue
        have = {k: c for k, c in have.items() if isinstance(c, dict) and isinstance(c.get("ms"), (int, float))}
        song = songs.get(rel) if isinstance(songs.get(rel), dict) else {}
        crate = cues.smart_crates(rel, song, twins(rel), "mac", have, state)
        mine = [unnamed(state, rel, dict(c, pad=k)) for k, c in have.items() if k not in crate]
        if any(kinds(c.get("name"), code(c.get("color"))) & PARTS for c in mine):
            out[rel] = mine
    return out


UPS = (8, 16)  # (the only gaps a Build-up may have before its Drop, in bars: Michael, Dec 20, "it makes no sense to do
# build up 1 3 bars before drop 1": counted on the 8-bar lines, never 3, 4 or 6)


def up_gap(bars):
    """A Build-up's gap to its Drop (bars) as one the learner may learn: 8 or 16 (within 0.15 of the line), else None
    (an old cue 3, 4 or 6 bars before its Drop is never learnt, nor applied)."""
    try:
        g = int(round(float(bars)))
    except (TypeError, ValueError):
        return None
    return g if g in UPS and abs(float(bars) - g) < 0.15 else None


def drop_gap(up, drop):
    """A Build-up's gap to its Drop (bars, 1 = 1.1), counted to the Drop's 8-bar line (Michael, Dec 20: a Drop where
    the bass really hits off the lines, a fake drop's hit 1 to 3 bars either side, still belongs on the line the
    Build-up's phrase leads to: his Build-up on 33.1 and Drop on 39.1 is 8 bars, to 41.1): 8 or 16, else None
    (up_gap)."""
    try:
        up, drop = float(up), float(drop)
    except (TypeError, ValueError):
        return None
    g = up_gap(drop - up)
    if g:
        return g
    r = (drop - up) % 8
    for line in (drop - r, drop + 8 - r):  # (the lines of the Build-up's own phrase either side of the Drop)
        if 0.9 < abs(drop - line) < 3.1:
            g = up_gap(line - up)
            if g:
                return g
    return None


def habits(examples):
    """What your cues do, in a few words: where your Intro cue sits and how far before its Drop a Build-up starts
    (the most common, each counted once per song), e.g. "Intro 9.1, Build-up 8 bars before its Drop"."""
    import collections
    intro, ups = collections.Counter(), collections.Counter()
    for _, tru in examples:
        mine = sorted(tru, key=lambda t: t["bar"])
        b = next((t["bar"] for t in mine if "Intro" in t["kinds"]), None)
        if b is not None:
            intro[round(b)] += 1
        for i, t in enumerate(mine):
            if "Drop" in t["kinds"]:
                up = [u for u in mine[:i] if "Build-up" in u["kinds"]]
                g = drop_gap(up[-1]["bar"], t["bar"]) if up else None
                if g:
                    ups[g] += 1
    out = []
    if intro:
        out.append(f"Intro {intro.most_common(1)[0][0]}.1")
    if ups:
        out.append(f"Build-up {ups.most_common(1)[0][0]} bars before its Drop")
    return ", ".join(out)


ORDER = ("Start", "Intro", "Build-up", "Drop", "Hit", "Breakdown", "Outro")  # (the only names a style carries)


def shape(examples):
    """Your cueing habits in bars and part names only (no song, no file, no sound): how many songs keep every cue 8
    (or 16) bars apart on the lines from 1.1 ("lines", "eight" of "songs"), the names in the order you use them, the
    bar each part's first cue sits on most often, Build-up to Drop, the Intro's bar and the bars the Outro leaves,
    whether you mark where a fake drop really hits ("hit": songs), and the pad and colour each part goes on."""
    import collections
    head = lambda t: next((k for k in ORDER if k in t["kinds"]), None)  # noqa: E731
    eight = sixteen = four = hit = cues = on8 = 0
    seqs, at, up, intro, outro, pads, colors = (collections.Counter(), {}, collections.Counter(), collections.Counter(),
                                                collections.Counter(), {}, {})
    for song, tru in examples:
        mine = sorted((t for t in tru if head(t)), key=lambda t: t["bar"])
        if not mine:
            continue
        lined = [t["bar"] - 1 for t in mine if head(t) not in ("Hit", "Start")]
        gaps = [b - a for a, b in zip(lined, lined[1:])]
        cues += len(lined)
        on8 += sum(abs(((x + 4) % 8) - 4) < 0.15 for x in lined)  # (on bar 1, 9, 17...: 1+8k)
        on = lambda r: lined and all(abs(((x - r + 4) % 8) - 4) < 0.15 for x in lined)  # noqa: E731
        if len(lined) >= 2 and on(0):
            eight += 1
            sixteen += all(abs(g - 16 * round(g / 16)) < 0.15 for g in gaps)
        elif len(lined) >= 2 and on(4):
            four += 1
        drops = [t["bar"] for t in mine if head(t) == "Drop"]
        if any(head(t) == "Hit" for t in mine) or any(0.9 < t["bar"] - d < 3.1 and head(t) == "Drop" and
                                                       abs((t["bar"] - 1) % 8) > 0.15 for t in mine for d in drops):
            hit += 1
        seqs[tuple(dict.fromkeys(head(t) for t in mine))] += 1
        for k in set(map(head, mine)):
            at.setdefault(k, collections.Counter())[round(next(t["bar"] for t in mine if head(t) == k))] += 1
        for i, t in enumerate(mine):
            if head(t) == "Drop":
                ups = [u["bar"] for u in mine[:i] if head(u) == "Build-up"]
                g = drop_gap(ups[-1], t["bar"]) if ups else None
                if g:
                    up[g] += 1
            if head(t) == "Intro":
                intro[round(t["bar"])] += 1
            if head(t) == "Outro" and song.get("F") is not None and len(song["F"]):
                outro[int(round(len(song["F"]) + 1 - t["bar"]))] += 1
            if t.get("pad") and str(t["pad"]).startswith("hot:"):
                pads.setdefault(head(t), collections.Counter())[str(t["pad"])[4:]] += 1
            if isinstance(t.get("color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", t["color"]):
                colors.setdefault(head(t), collections.Counter())[t["color"].lower()] += 1
    n = sum(seqs.values())
    top = lambda c: c.most_common(1)[0][0] if c else None  # noqa: E731
    return {"songs": n, "eight": eight, "sixteen": sixteen, "four": four, "cues": cues, "on8": on8,
            "lines": 8 if n and (eight + four) * 2 > n else None, "hit": hit,
            "names": list(top(seqs) or ()), "at": {k: top(c) for k, c in at.items()},
            "build_to_drop": top(up), "intro": top(intro), "outro_left": top(outro),
            "pads": {k: top(c) for k, c in pads.items()}, "colors": {k: top(c) for k, c in colors.items()}}


def said(sh):
    """A shape() in a few words, for the page and the report."""
    if not sh or not sh.get("songs"):
        return ""
    n = sh["songs"]
    out = [(f"{sh['on8']} of your {sh['cues']} cues sit on 8-bar lines (bar 1, 9, 17...); " if sh.get("cues") else "")
           + f"cues every 8 bars: {'yes' if sh.get('lines') == 8 else 'no'}, every cue on them in {sh['eight'] + sh['four']}"
           f" of {n} songs" + (f" ({sh['four']} 4 bars on)" if sh.get("four") else "")]
    if sh.get("sixteen"):
        out.append(f"every 16 in {sh['sixteen']}")
    if sh.get("intro"):
        out.append(f"Intro {sh['intro']}.1")
    if up_gap(sh.get("build_to_drop")):  # (a style learnt before Dec 20 may hold 3, 4 or 6: never said)
        out.append(f"Build-up {sh['build_to_drop']} bars before its Drop")
    if sh.get("outro_left"):
        out.append(f"Outro {sh['outro_left']} bars from the end")
    out.append(f"marks the real hit of a fake drop in {sh.get('hit', 0)} of {n}")
    return ", ".join(out)


# ---- genre groups: a style for each, one overall for a group with too few songs of yours ------------------------
GROUPS = {"bass": ("Dubstep", "Riddim", "Midtempo", "Future Bass", "Trap", "Drum & Bass"),
          "house": ("House", "Bass House", "UK Garage", "Techno", "Trance", "Electro", "Funk & Disco"),
          "hiphop": ("Hip Hop", "R&B")}  # (anything else, or no genre: "open", open format)
MIN_GROUP = 5  # cued songs a group needs for a style of its own


def group(genre):
    """The genre group a song's main genre is in: "bass", "house", "hiphop" or "open"."""
    g = (genre or "").strip().lower()
    return next((k for k, v in GROUPS.items() if any(g == x.lower() for x in v)), "open")


# words in a genre, tag, playlist or folder name that say a group ("bass house" is house: checked first); "open":
# a genre that isn't club music. "Electro", "Dance", "Electronic" say nothing ("Electro/Dubstep" is a bass song)
WORDS = (("house", ("bass house", "house", "techno", "garage", "trance", "disco", "nu disco", "hardstyle")),
         ("bass", ("dubstep", "riddim", "brostep", "tearout", "deathstep", "midtempo", "future bass", "melodic bass",
                   "bass music", "color bass", "trap", "drum & bass", "drum and bass", "dnb", "d&b", "jungle",
                   "bass")),
         ("hiphop", ("hip hop", "hip-hop", "hiphop", "rap", "r&b", "rnb", "drill")),
         ("open", ("pop", "rock", "country", "latin", "reggaeton", "indie", "jazz", "soul", "classical", "bollywood",
                   "k-pop", "afrobeat", "reggae", "folk", "acoustic", "alternative", "metal", "punk", "soundtrack")))


def said_group(text):
    """The group a genre, tag or name says, else None."""
    t = " " + re.sub(r"[^a-z0-9&+-]+", " ", (text or "").lower()) + " "
    for g, words in WORDS:
        if any(f" {w} " in t for w in words):
            return g
    return None


def song_group(s):
    """A song's genre group by what it says and how it sounds, or None when that's unclear: its main genre (or the
    one guessed for a Liked Song not filed yet) counts 3, each other genre and tag 1, its playlist or folder 2; with
    none of those, half-time 138-152 BPM (69-76) is a bass song. A tie is unclear."""
    import collections
    votes = collections.Counter()
    main = ((s.get("genres") or []) + (s.get("guess") or []) + [""])[0]
    for text, w in [(main, 3)] + [(x, 1) for x in [*(s.get("genres") or [])[1:], *re.split(r"[/;,]", s.get("tag_genre") or ""),
                                                    s.get("sc_genre") or "", *(s.get("sc_tags") or []),
                                                    *(s.get("mb_genres") or [])]] + \
                   [(x, 2) for x in [s.get("playlist") or "", *(s.get("lists") or []), *os.path.dirname(s.get("rel") or "").split(os.sep)]]:
        g = said_group(text)
        if g:
            votes[g] += w
    if not votes:
        bpm = float(s.get("bpm") or 0)
        if 138 <= bpm <= 152 or 69 <= bpm <= 76:
            votes["bass"] += 1
    top = votes.most_common(2)
    return top[0][0] if top and (len(top) < 2 or top[0][1] > top[1][1]) else None


def groups_of(dir, src):
    """{rel: genre group} for every song in the library (song_group); a song whose group is unclear goes in the
    library's own main group (most of a DJ's songs are one sound: never one genre assumed for every library), "open"
    when no song says. {} when the library can't be read."""
    import collections
    try:
        import dj
        lib = dj.library(dir, src)
    except Exception:
        return {}
    said = {s["rel"]: song_group(s) for s in lib}
    main = collections.Counter(g for g in said.values() if g).most_common(1)
    return {r: g or (main[0][0] if main else "open") for r, g in said.items()}


# ---- style.json: the style learnt, small and portable (version, bars and part names only) --------------------------
STYLE = "style.json"
CLOUD = "style-cloud.json"  # (where the account's copy is put when it comes down: the newer one wins)
STYLE_VERSION = 1
_FLAGS = ("number", "bars", "start", "nine")
_NUMS = ("songs", "eight", "sixteen", "four", "cues", "on8", "lines", "hit", "build_to_drop", "intro", "outro_left")
_HEX = re.compile(r"#[0-9a-f]{6}")


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _part(d):
    """One style ({"step", "flags", "shape", "songs"}) with only its known keys, each a number, a flag, one of the
    settings' own choices, a part name (ORDER), a pad letter or a colour: nothing else can get in."""
    d = d if isinstance(d, dict) else {}
    st, fl, sh = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ("step", "flags", "shape"))
    per = lambda m, ok: {k: v for k, v in (m if isinstance(m, dict) else {}).items() if k in ORDER and ok(v)}  # noqa: E731
    shape = {k: _num(sh.get(k)) for k in _NUMS}
    shape.update(names=[n for n in (sh.get("names") if isinstance(sh.get("names"), list) else []) if n in ORDER][:len(ORDER)],
                 at=per(sh.get("at"), lambda v: _num(v) is not None),
                 pads=per(sh.get("pads"), lambda v: v in tuple("ABCDEFGH")),
                 colors=per(sh.get("colors"), lambda v: isinstance(v, str) and bool(_HEX.fullmatch(v))))
    return {"step": {k: v for k, v in st.items() if k in CHOICES and not isinstance(v, bool) and
                     isinstance(v, (int, float, str)) and v in CHOICES[k]},
            "flags": {k: v for k, v in fl.items() if k in _FLAGS and isinstance(v, bool)},
            "shape": shape, "songs": _num(d.get("songs"))}


def clean(sty):
    """style.json's style, allow-listed: the overall style and each genre group's (_part), and the songs counted in
    each group; no other key, and no text but the settings' choices and part names (a song, path or email can't)."""
    sty = sty if isinstance(sty, dict) else {}
    named = (*GROUPS, "open")
    groups, counts = (sty.get(k) if isinstance(sty.get(k), dict) else {} for k in ("groups", "counts"))
    return {"all": _part(sty.get("all")), "groups": {g: _part(v) for g, v in groups.items() if g in named},
            "counts": {g: _num(v) for g, v in counts.items() if g in named and _num(v) is not None}}


def save_style(dir, sty, at=None):
    """Writes style.json: {"version", "updated" (seconds), "style": {"all": {...}, "groups": {group: {...}}}}."""
    doc = {"version": STYLE_VERSION, "updated": int(at if at is not None else time.time()), "style": clean(sty)}
    tmp = os.path.join(dir, STYLE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(dir, STYLE))
    return doc


def _style_ok(doc):
    return isinstance(doc, dict) and isinstance(doc.get("style"), dict) and \
        isinstance(doc.get("version"), int) and 0 < doc["version"] <= STYLE_VERSION and \
        isinstance(doc.get("updated"), (int, float))


def load_style(dir, cloud=None):
    """The style in use: style.json, or the account's copy (cloud: its document, or style-cloud.json the cloud
    worker leaves) when that one is newer, which then becomes this Mac's style.json too. None when there is none."""
    docs = []
    for name in (STYLE, CLOUD):
        try:
            with open(os.path.join(dir, name)) as f:
                docs.append((name, json.load(f)))
        except (OSError, ValueError):
            pass
    if cloud is not None:
        docs.append(("cloud", cloud))
    docs = [(w, d) for w, d in docs if _style_ok(d)]
    if not docs:
        return None
    where, best = max(docs, key=lambda wd: (wd[1]["updated"], wd[0] == STYLE))
    if where != STYLE:
        best = save_style(dir, best["style"], best["updated"])
    return {**best, "style": clean(best["style"])}  # (only what a style holds, whoever wrote the file)


def summary(dir):
    """The style with nothing of you in it, to pool with other DJs' (the cloud worker sends it): the version, when,
    and for all songs and each genre group the songs counted and the habits in bars and part names."""
    doc = load_style(dir)
    if not doc:
        return None
    sty = clean(doc["style"])
    return {"version": doc["version"], "updated": doc["updated"], "all": sty["all"], "groups": sty["groups"]}


def grouped(dir, data=None):
    """{rel: its genre group} from smart-learn.json (data: read already), {} for one that can't be read as that."""
    of = (load(dir) if data is None else data).get("group_of")
    return {r: g for r, g in of.items() if g is None or isinstance(g, str)} if isinstance(of, dict) else {}


def styled(dir, rel=None):
    """(step, flags) for a song: its genre group's when that group had enough songs of yours, else the overall
    style; from style.json, else smart-learn.json as before it. The account's style taken since style.json was
    last written (cloud._take_style: smart-learn.json, newer) wins: the newest style is the one in use."""
    doc = load_style(dir)
    data = load(dir)
    at = data.get("style_at")
    if doc and data.get("style_from") == "account" and isinstance(at, (int, float)) and not isinstance(at, bool) \
            and at > doc["updated"]:
        doc = None
    if doc:
        sty = doc["style"]
        g = grouped(dir, data).get(rel) if rel else None
        pick = (sty.get("groups") or {}).get(g) or sty.get("all") or {}
        st = {k: v for k, v in (pick.get("step") or {}).items() if k in CHOICES and v in CHOICES[k]}
        flags = dict(pick.get("flags") or {})
        up = (pick.get("shape") or {}).get("build_to_drop")  # (your Build-up, this many bars before its Drop: 8 or
        if up_gap(up):  # 16, on the 8-bar lines, smartcues "up"; Michael, Dec 19: "a 8 coutn bar right before
            flags["up"] = int(up)  # the 1st drop as a ceu and have that as my actaul built up one")
        return st, flags
    return step(dir), dict(data.get("style") or {})


def learnt(dir, rel=None):
    """The settings and cue names learnt from songs you cued (Settings → Smart cues; style.json, the
    song's genre group's when that group had songs enough): smartcues.STEP's where nothing was learnt."""
    st, style = styled(dir, rel)
    st = dict(st)
    if style.get("number"):
        st["number"] = True
    if style.get("start"):  # a "1.1 Bars" cue on the first downbeat, as you put one
        st["start"] = True
    if style.get("nine"):  # an Intro on 9.1 (on by default too: STEP)
        st["nine"] = True
    if style.get("up") == 16:  # (your Build-ups 16 bars before their Drops; 8, STEP's, adds nothing to the tag)
        st["up"] = 16
    return st


def tags(dir, rels):
    """{rel: the mark of the settings learnt for it now}, as smartcues.find() writes it ("pst", "rst"): what
    smartedit.older() compares a song's own with. Worked out once per genre group. (Here, not in smartcues.py: the page
    asks for it, and the app's own Python has no numpy.)"""
    of, got = grouped(dir), {}
    for rel in rels:
        g = of.get(rel)
        if g not in got:
            try:
                step = learnt(dir, rel)
            except Exception:  # (a broken settings file: the built-in settings, as find())
                step = {}
            got[g] = json.dumps(step, sort_keys=True) if step else ""
    return {rel: got[of.get(rel)] for rel in rels}


def group_more(dir, src, rels):
    """smart-learn.json's "group_of", with the songs added since the last Learn put in their genre group too (read
    once, when one is missing: groups_of), so a new song gets its group's style. Returns {rel: group}."""
    of = grouped(dir)
    missing = [r for r in rels if r not in of]
    if not missing or not ((load_style(dir) or {}).get("style") or {}).get("groups"):
        return of
    more = groups_of(dir, src)
    if not more:
        return of
    data = load(dir)  # (afresh: a mark or a Learn made while the library was read stays)
    of = grouped(dir, data)
    of.update({r: more.get(r) for r in missing if r not in of})  # (None: not in the library; the overall style)
    data["group_of"] = of
    save(dir, data)
    return of


def restyle(dir, src, marked_ex, more_ex):
    """After a Learn: the style for all songs and for each genre group with MIN_GROUP songs of yours or more (its
    settings fitted on its own songs, starting from the overall ones), written to style.json; which group each
    song is in kept in smart-learn.json ("group_of", this Mac's own), with the songs counted in each."""
    import collections
    of = groups_of(dir, src)
    data = load(dir)
    every = [(ex, r, WEIGHT) for ex, r in marked_ex] + [(ex, r, 1) for ex, r in more_ex]
    flags = lambda exs: {k: v for k, v in style([t["name"] for _, tru in exs for t in tru]).items() if v is not None}  # noqa: E731
    base = {k: v for k, v in (data.get("step") or {}).items()}
    sty = {"all": {"step": base, "flags": dict(data.get("style") or {}), "shape": shape([ex for ex, _, _ in every]),
                   "songs": len(every)}, "groups": {}}
    count = collections.Counter(of.get(r, "open") for _, r, _ in every)
    for g, n in count.items():
        mine = [ex for ex, r, _ in every if of.get(r, "open") == g]
        sty["counts"] = dict(count)
        if n < MIN_GROUP:
            continue
        weighted = [ex for ex, r, w in every if of.get(r, "open") == g for _ in range(w)]
        import smartcues
        now = {**smartcues.STEP, **base}
        new, after = fit(weighted, base)
        st = {k: v for k, v in new.items() if v != smartcues.STEP.get(k)} if merit(after) > merit(total(weighted, now)) else base
        sty["groups"][g] = {"step": st, "flags": {**sty["all"]["flags"], **flags(mine)}, "shape": shape(mine), "songs": n}
    sty["counts"] = dict(count)
    data = load(dir)
    data["group_of"] = of
    data.setdefault("last", {})["shape"] = said(sty["all"]["shape"])
    data["last"]["groups"] = dict(count)
    save(dir, data)
    save_style(dir, sty)
    return sty


def run(dir, src):
    """Learn: the songs you marked, and every other song with cues you set yourself (others(); a marked song counts
    WEIGHT times), read and analysed, teach the setter (learn). Returns the line for the page."""
    import smartedit
    rels = [r for r in marked(dir) if os.path.isfile(os.path.join(src, r))]
    more = {r: c for r, c in others(dir, set(marked(dir)) | set(never(dir))).items()
            if os.path.isfile(os.path.join(src, r))}
    every = rels + sorted(more)
    if not every:
        line = "Mark songs you cued the way you want first (Cue Editor: Learn on a song)"
    else:
        progress(dir, "Reading your songs", 0, len(every))
        took, also = [], []
        pssi, grids = pssi_of(src, every), smartedit.grids(dir)
        got, names = examples(src, rels, pssi, lambda rel: yours(dir, rel),
                              lambda done, most: progress(dir, "Reading your songs", done, len(every)), took,
                              grids)
        got2, names2 = examples(src, sorted(more), pssi, lambda rel: more[rel],
                                lambda done, most: progress(dir, "Reading your songs", len(rels) + done, len(every)),
                                also, grids)
        progress(dir, "Reading your songs", len(every), len(every))
        if not got and not got2:
            line = "None of the songs has cues of yours to learn from yet"
        else:
            line = learn(dir, got * WEIGHT + got2, names + names2, took + also, (len(took), len(also)),
                         habits(got + got2), got + got2)
            try:
                restyle(dir, src, list(zip(got, took)), list(zip(got2, also)))
            except Exception as e:  # (the settings are learnt all the same; the page says why the style isn't)
                data = load(dir)
                data.setdefault("last", {})["style_error"] = f"{type(e).__name__}: {e}"[:200]
                save(dir, data)
                print(f"STYLE PROBLEM: {e}", file=sys.stderr)
                return line  # (not noted as learnt for this VERSION: dj.relearn tries again)
            data = load(dir)
            data["for"] = smartedit.VERSION  # (dj.relearn: once per VERSION, only once it learnt)
            save(dir, data)
            return line
    data = load(dir)
    data["last"] = {**(data.get("last") or {}), "line": line, "at": int(time.time())}
    data["for"] = smartedit.VERSION  # (nothing to learn from: not a failure, not tried again for this VERSION)
    save(dir, data)
    return line


if __name__ == "__main__" and sys.argv[1:2] == ["learn"]:
    print(json.dumps({"line": run(sys.argv[2], sys.argv[3])}))
