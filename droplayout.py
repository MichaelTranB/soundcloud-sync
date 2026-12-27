"""Fill in from my drops: you set Drop 1 on pad D and Drop 2 on pad H, the other pads are counted back from them on
the song's own beat grid, 8, 16 and 32 bars, each named after its part and its bar ("Buildup (17.1)"):

    A 32 before Drop 1   B Intro       C Buildup   D Drop 1
    E 32 before Drop 2   F Breakdown   G Buildup   H Drop 2

D and H never move. A pad you set yourself stays where it is (its name, bar and colour only); an empty one, or one with
a cue The Crate put there, gets the layout's cue, or none where there's no room (before bar 1, or not after Drop 1).
A half whose drop isn't yours is left as it is. songs() works it out and writes nothing; run() does it through
cues.sync's own way for asked-for changes ("mend"), the one that is allowed on a song of yours (yourwork.py), and its
Undo takes back exactly that. name() is the only place a pad of this layout gets its name. No numpy: the page's own
Python may import this."""
import contextlib, fcntl, json, os, re, shutil, struct, threading, time

import bartag

HALVES = {"D": (("A", 32), ("B", 16), ("C", 8)), "H": (("E", 32), ("F", 16), ("G", 8))}
PARTS = {"A": "Start", "B": "Intro", "C": "Build-up", "D": "Drop", "E": "Start", "F": "Breakdown", "G": "Build-up",
         "H": "Drop"}  # (smartedit's parts: their colours, green for the 32s)
SAID = {"B": "Intro", "C": "Buildup", "D": "Drop 1", "F": "Breakdown", "G": "Buildup", "H": "Drop 2"}
OFF_MS = 3  # a drop this near a beat is on it (rekordbox and a player round differently)
OLD = re.compile(r"(?:Intro|Build-up|Breakdown|Drop|Outro)(?: \d+)?(?: Hit)?|1\.1 Bars")
FILE = "drop-fill.json"  # the button's line on the page: under way, done (with its Undo), undone or why not
OPEN = "Close rekordbox and Engine DJ first."
NOTE = "drops"  # smart-cues.json: {rel: {pad: [ms, name]}}, what this put on, so a drop moved later moves them along


def name(pad, at, gap=None, tpl=None, look=None):
    """The name of a pad in this layout: its part, or how many bars before its drop (A and E: gap), and its bar.beat
    at. look: your own part names win (Options)."""
    if pad in "AE":
        nm = f"{gap:g} before Drop {1 if pad == 'A' else 2}"
    else:
        own = str(((look or {}).get(PARTS[pad]) or {}).get("name") or "").strip()
        nm = SAID[pad] if not own else f"{own} {1 if pad == 'D' else 2}" if pad in "DH" else own
    return bartag.tag(nm, at, tpl)


def color(pad, look=None):
    import smartedit
    return smartedit.color({"label": PARTS[pad]}, look)


def beats_of(dat):
    """The beat grid in a rekordbox analysis file (.DAT), as rekordbox has it now: [(ms, beat of the bar 1-4)], []
    when there's none."""
    try:
        with open(dat, "rb") as f:
            d = f.read()
    except OSError:
        return []
    if d[:4] != b"PMAI" or len(d) < 12:
        return []
    o = struct.unpack(">I", d[4:8])[0]
    while 12 <= o and o + 12 <= len(d):
        four, head, whole = d[o:o + 4], *struct.unpack(">II", d[o + 4:o + 12])
        if four == b"PQTZ" and head >= 24 and o + 24 <= len(d):
            n, at = struct.unpack(">I", d[o + 20:o + 24])[0], o + head
            n = min(n, max(0, (len(d) - at) // 8))
            return [(ms, b) for b, _, ms in struct.iter_unpack(">HHI", d[at:at + 8 * n])]
        if whole < 12:
            break
        o += whole
    return []


class Grid:
    """A song's beats, counted in bars from its first downbeat, as rekordbox does."""

    def __init__(self, beats):
        self.ms = [m for m, _ in beats]
        self.beat = [b for _, b in beats]
        self.one = next((i for i, b in enumerate(self.beat) if b == 1), None)

    def __bool__(self):
        return self.one is not None and len(self.ms) > 4

    def near(self, ms):
        """(the nearest beat's number, how many ms the spot is after it)"""
        i = min(range(len(self.ms)), key=lambda i: abs(self.ms[i] - ms))
        return i, ms - self.ms[i]

    def at(self, i):
        """Its bar.beat"""
        n = i - self.one
        return f"{n // 4 + 1}.{n % 4 + 1}"

    def on_bar(self, ms):
        i, off = self.near(ms)
        return (i - self.one) % 4 == 0 and self.beat[i] == 1 and abs(off) <= OFF_MS


def pick(grids, by=""):
    """The grid to count on, of the ones rekordbox has for the song ({"usb": Grid, "mac": Grid}): the one of the
    library you set the drops in (by: "usb", "mac", "" when it can't be told), else the stick's, else the one there is."""
    have = {k: g for k, g in grids.items() if g}
    return have.get(by) or have.get("usb") or have.get("mac")


def apart(grids):
    """True when the Mac's and the stick's grid don't give the same bars at the same times, anywhere in the song."""
    a, b = grids.get("usb"), grids.get("mac")
    if not a or not b:
        return False
    end = min(a.ms[-1], b.ms[-1])
    for part in (0, .25, .5, .75, 1):
        ms = a.ms[a.near(end * part)[0]]
        if a.at(a.near(ms)[0]) != b.at(b.near(ms)[0]) or abs(b.near(ms)[1]) > OFF_MS:
            return True
    return False


def fresh(pad, nm, ours, tpl):
    """True when a pad's name is none you typed: blank, one The Crate gave (ours), the layout's own for that pad, or
    one of The Crate's names left over from an older spot."""
    base, _ = bartag.split(nm, tpl)
    base = " ".join(base.split())
    mine = r"[\d.]+ before Drop [12]" if pad in "AE" else r"Drop \d+" if pad in "DH" else re.escape(SAID[pad])
    return not base or nm in ours or bool(re.fullmatch(mine, base)) or bool(OLD.fullmatch(base))


def song(truth, crates, grid, ours=(), tpl=None, look=None, drops="DH"):
    """What the layout changes on one song. truth: its cues; crates: the pads whose cue is The Crate's own; ours: the
    names it gave there; drops: which of D and H are known to be a drop you set. Returns {"fix": {key: cue or None}, "why": why it's left alone or "", "notes": [...]}."""
    hot = {k[4:]: v for k, v in truth.items() if k.startswith("hot:") and v}
    his = {p for p in hot if "hot:" + p not in crates}
    out = {"fix": {}, "why": "", "notes": [], "halves": [], "his": sorted(his)}
    mine = [d for d in "DH" if d in his and hot[d].get("end") is None
            and d in drops]
    if not mine:
        return {**out, "why": "no drop of yours on D or H"}
    if not grid:
        return {**out, "why": "no beat grid in rekordbox"}
    if "D" in hot and "H" in hot and hot["D"]["ms"] >= hot["H"]["ms"]:
        return {**out, "why": "Drop 1 isn't before Drop 2"}
    where = {p: grid.near(v["ms"]) for p, v in hot.items()}
    for d in mine:
        base, bar = bartag.split(hot[d].get("name"), tpl)
        if base and not re.search("drop", base, re.I) and not fresh(d, hot[d]["name"], ours, tpl):
            return {**out, "why": f"your own layout ({d} is \"{base}\")"}
    own = [(p, n, d) for d in mine for p, n in HALVES[d] if p in his]
    for d in mine:  # (two or more pads of yours before a drop, more than half of them elsewhere: a layout of your own)
        set_ = [(p, where[d][0] - where[p][0] == 4 * n) for p, n, x in own if x == d]
        off = [p for p, right in set_ if not right]
        if len(set_) > 1 and 2 * len(off) > len(set_):
            return {**out, "why": "your own layout (" + ", ".join(off) + " aren't 32, 16 or 8 bars before)"}

    def put(p, cue):
        cue = {k: v for k, v in cue.items() if v is not None}
        if cue != hot.get(p):
            out["fix"]["hot:" + p] = cue

    def said(p, at, gap=None):
        """Its name: yours when you typed one (the bar added when it has none), else the layout's."""
        nm = hot[p].get("name") or ""
        if re.fullmatch(r"\d+\.\d ?Bars?", nm):  # (its bar is its name)
            return nm
        if fresh(p, nm, ours, tpl):
            return name(p, at, gap, tpl, look)
        return nm if bartag.split(nm, tpl)[1] else bartag.add(nm, at, tpl)
    for d in mine:
        i, off = where[d]
        at = grid.at(i)
        off = 0 if abs(off) <= OFF_MS else off
        if not grid.on_bar(hot[d]["ms"]):
            out["notes"].append(f"{d} at {at}" + (f" {off:+d} ms" if off else "") + ", not on a bar line")
        put(d, {**hot[d], "name": said(d, at), "color": color(d, look)})
        for p, n in HALVES[d]:
            j = i - 4 * n
            if p in his:
                k, _ = where[p]
                gap = (i - k) / 4
                if hot[p].get("end") is not None or gap <= 0:
                    out["notes"].append(f"{p} is yours, " + ("a loop" if gap > 0 else f"after Drop {1 if d == 'D' else 2}")
                                        + ": left as it is")
                    continue
                if gap != n:
                    out["notes"].append(f"{p} is yours, {gap:g} bars before, not {n}")
                put(p, {**hot[p], "name": said(p, grid.at(k), gap), "color": color(p, look)})
                continue
            room = j >= grid.one and not (d == "H" and "D" in hot and grid.ms[j] + off <= hot["D"]["ms"] + OFF_MS)
            if room:
                put(p, {"ms": int(grid.ms[j] + off), "name": name(p, grid.at(j), n, tpl, look), "color": color(p, look)})
            elif p in hot:
                out["fix"]["hot:" + p] = None
        out["halves"].append(d)
    for d in "DH":
        if d not in mine:
            out["notes"].append((f"no Drop {1 if d == 'D' else 2} on {d}" if d not in hot else
                                 f"{d} isn't a drop you set") + f": {'A to C' if d == 'D' else 'E to H'} left as they are")
    return out


def grids(places, rel):
    """The beat grids rekordbox has for a song now: the stick's and this Mac's, read from its analysis files."""
    import cues
    out = {}
    for p in places:
        if p.kind == "usbanlz" and p.have.get(rel):
            out["usb"] = Grid(next((beats_of(f) for f in p.have[rel]["files"] if f.endswith(".DAT")), []))
        elif p.kind == "mac":
            dat = cues.analyses(p).get(rel)
            out["mac"] = Grid(beats_of(dat) if dat else [])
    return out


def yours(rel, here, crates, data, runs):
    """(keys of a song's hot cues that are The Crate's, the ones of D and H you set as a drop). A pad is yours when you
    set it where it is (yourwork.PADS). For what you set before those were kept, the history (runs) tells: a change
    that reached Engine and not rekordbox came from rekordbox, unless both its name and its colour are ones The Crate
    gives. crates: the cues at a spot and under a name The Crate gave the song, on whatever pad."""
    import smartedit, yourwork
    noted, ours, drops = (data.get(yourwork.PADS) or {}).get(rel) or {}, set(), set()
    given = {*smartedit.COLORS.values(), "#28e214", "#ff127b"} | {  # (the start's, a switch-up's, and those you chose)
        v["color"] for v in (data.get("look") or {}).values() if isinstance(v, dict) and v.get("color")}
    for k, v in here.items():
        if not k.startswith("hot:"):
            continue
        p, by = k[4:], ""
        old = bool(v.get("name") and OLD.fullmatch(bartag.split(v["name"])[0]))  # (a name of The Crate's own)
        if abs(noted.get(p, -99) - v["ms"]) <= OFF_MS:
            by = "you"
        else:
            rows = first(runs, rel, k, v["ms"])
            on = {str(c.get("place")).split("@")[0] for c in rows if moved(c, v["ms"])}
            if any(c.get("redo") or c.get("mend") for c in rows) or {"mac", "engine"} <= on:
                by = "crate" if old else ""
            elif "engine" in on and "mac" not in on and (not old or v.get("color") not in given):
                by = "you"  # (The Crate's name on it in a colour The Crate gives none: typed in rekordbox)
        if v.get("end") is None and by != "you" and (k in crates or by == "crate"):
            ours.add(k)
        elif p in "DH" and (by == "you" or "drop" in (v.get("name") or "").lower() and not old):
            drops.add(p)
    return ours, drops


def owned(rel, here, state, data, twins, runs):
    """yours() for a song with the shared cues here, and the names The Crate gave its cues."""
    import cues, smartcues, smartedit
    rec, put = (data.get("songs") or {}).get(rel) or {}, (data.get(NOTE) or {}).get(rel) or {}
    crates = cues.smart_crates(rel, rec, twins, "mac", here, state) if smartcues.cued(rec) or twins else set()
    crates |= {k for k, v in here.items() if k[4:] in put and k[4:] not in "DH" and v.get("end") is None
               and abs(v["ms"] - put[k[4:]][0]) <= smartedit.NEAR_MS and v.get("name") == put[k[4:]][1]}
    names = {n for r in [rec, *twins] if r for n in cues.smart_names(r)} | {v[1] for v in put.values()}
    names |= {g[1] for g in (((state.get("labels") or {}).get(rel) or {}).get("gave") or {}).values()}
    return *yours(rel, here, crates, data, runs), names


def claim(dir, rels):
    """The songs where you set a drop on D or H, by what the last run left: yours before the first step, or that step
    could put The Crate's old cue back on a pad you set before what you change was kept (yourwork.py)."""
    import cues, smartedit
    state, data = cues.load(os.path.join(dir, "cues-state.json"), {}), smartedit.load(dir)
    twins, runs, out = cues.smart_copies(data.get("songs") or {}), cues.load(os.path.join(dir, "cues-history.json"), []), set()
    for rel in rels:
        here = {k: v for k, v in (((state.get("tracks") or {}).get(rel) or {}).get("truth") or {}).items() if v}
        if here and owned(rel, here, state, data, twins(rel), runs)[1]:
            out.add(rel)
    return out


def first(runs, rel, k, ms):
    """The history's rows of the run that put a pad's cue at ms, where it has been since: a library that got it from
    another in a later run says nothing about who set it."""
    out = []
    for run in reversed(runs):
        rows = [c for c in run.get("changes") or () if c.get("rel") == rel and c.get("key") == k and not run.get("undone")]
        if any(moved(c, ms) for c in rows):
            out = rows
        elif any(abs((c.get("new") or {}).get("ms", ms) - ms) > OFF_MS or not c.get("new") for c in rows):
            break
    return out


def source(runs, rel, k, ms):
    """The library you set a pad's cue at ms in, by which ones the history says it was brought to since: "mac" when the
    stick got it from there, else "usb" (rekordbox on the stick, or not to be told)."""
    got = set()
    for run in reversed(runs):
        rows = [c for c in run.get("changes") or () if c.get("rel") == rel and c.get("key") == k and not run.get("undone")]
        got |= {str(c.get("place")).split("@")[0] for c in rows if moved(c, ms)}
        if any(abs((c.get("new") or {}).get("ms", ms) - ms) > OFF_MS or not c.get("new") for c in rows):
            break
    return "mac" if "usbanlz" in got and "mac" not in got else "usb"


def moved(c, ms):
    """True for a change in the history that put its cue at ms, where it wasn't."""
    new, was = c.get("new") or {}, c.get("old") or {}
    return abs(new.get("ms", -99) - ms) <= OFF_MS < abs(was.get("ms", -99) - ms)


def songs(dir, src, usb, rels, state, data, mac_db=None, look=None, skip=(), unsure=(), asked=(),
          taken=(), runs=None):
    """{rel: song()'s answer, with "apart": True when the Mac's grid isn't the stick's}, from the shared
    cues in state and each song's grid as rekordbox has it now. Reads only."""
    import cueedit, cues, smartcues, smartedit
    tpl, pads, out = bartag.chosen(dir), set(cueedit.pending(dir)) - set(taken), {}
    twins = cues.smart_copies(data.get("songs") or {})
    runs = cues.load(os.path.join(dir, "cues-history.json"), []) if runs is None else runs
    places, closers, _ = cues.gather(src, usb, rels, mac_db, lambda: True, [], dir=dir, budget=0)
    try:
        look = look or data.get("look")
        for rel in rels:
            truth = ((state.get("tracks") or {}).get(rel) or {}).get("truth") or {}
            rec = (data.get("songs") or {}).get(rel) or {}
            low = os.path.basename(rel).lower()
            if any(s and s.lower() in low for s in skip):
                out[rel] = {"fix": {}, "why": "left out, as asked", "notes": [], "halves": [], "his": [],
                            "apart": apart(grids(places, rel))}
                continue
            if rel in pads or rel in unsure or rel in asked:
                out[rel] = {"fix": {}, "notes": [], "halves": [], "his": [], "why": "an edit in the Cue Editor is still on its way"
                            if rel in pads else "it can't be told which library is newer" if rel in unsure else
                            "a cue changed in two apps waits for your Go", "apart": apart(grids(places, rel))}
                continue
            here = {k: v for k, v in truth.items() if v}
            crates, set_, ours = owned(rel, here, state, data, twins(rel), runs)
            have = grids(places, rel)
            by = {source(runs, rel, "hot:" + d, here["hot:" + d]["ms"]) for d in "DH" if d in set_}
            grid = pick(have, "mac" if by == {"mac"} else "usb")  # (never the Mac's for a drop set on the stick)
            out[rel] = {**song(here, crates, grid, ours, tpl, look, set_), "apart": apart(have)}
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass
    return out


def lines(got, order):
    """One line per song: what goes on it, or why not."""
    out = []
    for n, rel in enumerate(order, 1):
        g = got.get(rel)
        if g is None:
            continue
        nm = os.path.splitext(os.path.basename(rel))[0]
        said = [f"{k[4:]} {v.get('name') if v else 'off'}" for k, v in sorted(g["fix"].items())]
        out.append(f"{n}. {nm}: " + ("left alone, " + g["why"] if g["why"] else "; ".join(
            ([", ".join(said)] if said else ["nothing to change"]) + g["notes"]))
                   + ("; its grid on the USB isn't the Mac's" if g.get("apart") else ""))
    return out


def count(got):
    done = [g for g in got.values() if not g["why"]]
    return {"songs": len(got), "fill": sum(bool(g["fix"]) for g in done), "same": sum(not g["fix"] for g in done),
            "left": sum(bool(g["why"]) for g in got.values()), "cues": sum(len(g["fix"]) for g in done),
            "apart": sum(bool(g.get("apart")) for g in got.values())}


def asking(guard, found):
    """The songs with a cue that waits for your Go (safesync.Guard), of the conflicts found."""
    return {f["rel"] for f in found if guard is not None and guard.ask and f["sig"] not in guard.ok}


def plan(dir, src, usb, rels, keep=True, bars=True, look=None, mac_db=None, skip=(), guard=None):
    """What run() would do now, {rel: song()'s answer}: the same first step, dry, then songs(). Writes nothing."""
    import cues
    seen = cues.dry(dir, src, usb, rels, mac_db=mac_db, keep=keep, bars=bars, look=look, claim=claim(dir, rels))
    return songs(dir, src, usb, rels, seen["state"], seen["data"], mac_db, look, skip, seen["unsure"], asking(guard, seen["yours"]), seen["taken"],
                 seen["runs"])


def run(dir, src, usb, rels, sync=None, keep=True, bars=True, look=None, mac_db=None, skip=(), is_open=None,
        deck_open=None, backups=None, guard=None):
    """Does it: what you set in rekordbox goes to every library first, as in any update, then the layout's cues. One
    run in the history, taken back whole by its Undo. Returns (one line, True once done, {rel: song()'s answer})."""
    import cuemend, cues, smartcues, smartedit, yourwork
    sync, is_open, deck_open = sync or cues.sync, is_open or cues.running, deck_open or cuemend.engine_open
    if is_open() or deck_open():
        return OPEN, False, {}
    if usb and not os.path.isdir(usb):
        return "Plug in your USB first.", False, {}
    if not keep:
        return "Turn on keeping cues in step in Options first.", False, {}
    at = os.path.join(backups or os.path.join(dir, "dj-backups"), "cue-drops-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(at, exist_ok=True)
    for f in ("cues-state.json", "smart-cues.json", "cues-history.json"):  # (the libraries: sync backs each up)
        if os.path.exists(os.path.join(dir, f)):
            shutil.copy2(os.path.join(dir, f), os.path.join(at, f))
    ask = dict(mac_db=mac_db, rels=rels, is_open=is_open, backups=backups, smart=False, keep=True, bars=bars, look=look)
    failed = lambda got: next((x[:200] for x in got.get("problems") or ()  # noqa: E731
                               if any(w in x for w in cues.FAILS)), "")
    cues.GUARD = guard  # (as any update: a cue changed in two apps waits for your Go)
    try:
        bad = failed(sync(dir, src, usb, **ask, claim=claim(dir, rels)))
    finally:
        cues.GUARD = None  # (what follows writes only the cues asked for)
    if bad:
        return bad, False, {}
    unsure, asked = set(cues.YOURS.unsure), {r for r, _ in guard.held} if guard is not None else set()
    state, data = cues.load(os.path.join(dir, "cues-state.json"), {}), smartedit.load(dir)
    got = songs(dir, src, usb, rels, state, data, mac_db, look, skip, unsure, asked)
    fix = {r: g["fix"] for r, g in got.items() if g["fix"]}
    if fix:
        stamp = "drops " + time.strftime("%Y-%m-%d %H:%M:%S")
        bad = failed(sync(dir, src, usb, **{**ask, "rels": list(fix)}, mend={"run": stamp, "drops": True, "fix": fix}))
        if bad:
            return bad, False, got
        off = astray(src, usb, dir, mac_db, state, got)
        if off:  # (never seen; said rather than trusted)
            return f"A drop you set moved on {len(off)} song{'s' * (len(off) != 1)}: press Undo.", False, got
    data = smartedit.load(dir)
    marks, put, was = data.setdefault("yours", {}), data.setdefault(NOTE, {}), json.dumps(data, sort_keys=True)
    state = cues.load(os.path.join(dir, "cues-state.json"), {})
    for r, g in got.items():
        if g["why"]:
            continue
        marks.setdefault(r, time.time())  # (his from now on: no redo of The Crate's touches it)
        note, pads = put.setdefault(r, {}), data.setdefault(yourwork.PADS, {}).setdefault(r, {})
        truth = ((state.get("tracks") or {}).get(r) or {}).get("truth") or {}
        pads.update({d: truth["hot:" + d]["ms"] for d in g["halves"] if truth.get("hot:" + d)})
        for k, v in g["fix"].items():
            if v is None:
                note.pop(k[4:], None)
            elif truth.get(k) and k[4:] not in g["his"]:
                note[k[4:]] = [truth[k]["ms"], truth[k].get("name") or ""]
    if json.dumps(data, sort_keys=True) != was:
        smartcues.save(dir, data)
    n = len(fix)
    return (f"Cues filled in on {n} song{'s' * (n != 1)}" if n else "Nothing to fill in."), True, got


OWN = 4  # with this many cues of your own a song is yours: nothing to check
GRID_MS = 15  # how far a drop the auto cues found may be off a bar line of rekordbox's grid and still be that bar


def lays(rec, here, crates, own, grid, tpl=None, look=None):
    """A song's cues by the layout from the two drops the auto cues found (dropfind.py): {pad: cue or None} for every
    pad and memory cue that changes, or why not. here: its shared cues; crates: the keys that are The Crate's; own: your
    cues in it anywhere (seconds)."""
    import smartedit
    found, drops = rec.get("found") or {}, {}
    if not found.get("sure"):
        return "not sure of its drops"
    if not smartedit.none_own(own, rec.get("points") or [], rec.get("down"), rec.get("bar")):
        return "cues of yours"
    if not grid:
        return "no beat grid in rekordbox"
    for d in "DH":
        if found.get(d):
            i, off = grid.near(found[d][0] * 1000)
            if abs(off) > GRID_MS or not grid.on_bar(grid.ms[i]):
                return "its drop isn't on a bar line of rekordbox's grid"
            drops["hot:" + d] = {"ms": int(grid.ms[i])}
    got = song(drops, set(), grid, (), tpl, look)
    if got["why"]:
        return got["why"]
    yours_ = {k for k, v in here.items() if v and k not in crates}  # (one cue at most, on the song's start: it stays)
    if yours_ & {"hot:D", "hot:H"} & set(drops):
        return "a cue of yours on the drop's pad"
    want = {**{"hot:" + p: None for p in "ABCDEFGH"}, **{k: None for k in here if k in crates}, **got["fix"]}
    return {k: v for k, v in want.items() if k not in yours_ and (v or here.get(k))}


def to_check(dir, data, order, seen=None):
    """The songs that keep their old cues because the auto cues weren't sure of every drop, in order's order: [{"f",
    "say": the best guess ("Drop 1 around bar 25?"), "s": where to listen}]. One leaves it once its pads were filled
    in, or with 4 cues of yours. A song it couldn't hear has no guess ("Drop 1?"). data: the smart cues; order: the songs' paths; seen: your cues (cues-seen.json)."""
    import smartedit
    out, put = [], data.get(NOTE) or {}
    if smartedit.layout(dir) != "drops":
        return out
    for r in order:
        rec = (data.get("songs") or {}).get(r)
        found = rec.get("found") if isinstance(rec, dict) else None
        if not isinstance(found, dict) or found.get("sure") or rec.get("off") or r in put or \
                len((seen or {}).get(r) or ()) >= OWN:
            continue
        d, h = found.get("D"), found.get("H")
        n, at = (2, h) if d and d[1] else (1, d)  # (the first one it isn't sure of)
        bar = at[2] if at and len(at) > 2 else 0
        out.append({"f": r, "say": f"Drop {n}" + (f" around bar {bar}?" if bar else "?"), "s": (at or d or [0])[0]})
    return out


def laid(rec, cues, places=()):
    """The song's record with the layout's cues ({pad: cue}) as its auto cues, and the one before it for Undo."""
    import smartcues, smartedit
    was = json.loads(json.dumps({k: v for k, v in rec.items() if k not in ("redid", "again", "lay", "found")
                                 and k not in smartcues.LATE}))
    new = json.loads(json.dumps({k: v for k, v in was.items() if k not in ("fill", "filled", "pst", "pgs", "noroom")}))
    n = max([int(p["id"]) for p in smartedit.ids(new) if str(p["id"]).isdigit()] + [-1]) + 1
    mine = smartedit.placed(new)
    new["gone"] = (new.get("gone") or []) + [w for p in new.get("points") or [] if p["id"] in mine
                                             for w in smartedit.gone_names(new, p)]
    new["points"] = [{"s": v["ms"] / 1000, "label": PARTS[k[4:]], "id": str(n + i), "pad": k[4:], "said": v["name"]}
                     for i, (k, v) in enumerate(sorted((k, v) for k, v in cues.items() if v and k.startswith("hot:")))]
    new["put"] = sorted(p["id"] for p in new["points"])
    new["placed"] = len(new["put"])
    new["done"] = sorted(set(new.get("done") or []) | {"truth"})
    new.setdefault("deck_at", int(time.time()))
    new["rev"] = new.get("rev", 0) + 1  # (Serato's copies on the USB are looked at again)
    new["redid"] = was if smartcues.cued(rec) else rec.get("redid") or was
    return new


def lay(dir, src, usb, rels=None, sync=None, keep=True, bars=True, look=None, mac_db=None, is_open=None,
        deck_open=None, backups=None):
    """The layout as auto cues: the songs whose drops the auto cues are sure of (smartcues.find: "lay") get it, in a
    run of their own its Undo takes back whole; a song with cues of yours, or whose grid says another bar, keeps what
    it has. Returns one line, "" for nothing done."""
    import cueedit, cues, smartcues, smartedit
    data = smartedit.load(dir)
    due = [r for r, s in (data.get("songs") or {}).items() if isinstance(s, dict) and s.get("lay") and not s.get("off")
           and (rels is None or r in set(rels))]
    if not due or not keep or cues.FOLLOW or smartedit.layout(dir) != "drops" or (is_open or cues.running)() or \
            (deck_open or _engine)():
        return ""
    state, tpl, pads = cues.load(os.path.join(dir, "cues-state.json"), {}), bartag.chosen(dir), set(cueedit.pending(dir))
    ready = bool(usb) and os.path.isdir(usb)
    twins, more = cues.smart_copies(data["songs"]), cues.serato_reader(dir, usb, due)
    unread, fix, new, no = set(), {}, {}, []
    places, closers, _ = cues.gather(src, usb, due, mac_db, lambda: True, [], dir=dir, budget=0, unread=unread)
    try:
        for r in due:
            rec = data["songs"][r]
            if r in pads or unread or any(r in p.failed for p in places) or smartcues.cued(rec) and not ready or \
                    all(p.cues(r) is None for p in places):  # (not now: cues of yours may be where it can't look)
                continue
            truth = {k: v for k, v in (((state.get("tracks") or {}).get(r) or {}).get("truth") or {}).items() if v}
            own = cues.smart_own(r, rec, places, truth, more(r), twins=twins(r), state=state)
            if r in more.failed:
                continue
            crates = cues.smart_crates(r, rec, twins(r), "mac", truth, state)
            mine = r in (data.get("yours") or {}) or rec.get("touched") or smartcues.cued(rec) and (
                any(smartedit.his(rec, p) for p in smartedit.ids(rec)) or rec.get("cut") or
                cues.smart_lock(r, rec, places, truth, more(r)))  # (one of The Crate's you changed)
            got = "cues of yours" if mine else lays(rec, truth, crates, own, pick(grids(places, r), "usb"), tpl,
                                                    look or data.get("look"))
            if isinstance(got, str):
                no.append((r, got))
                continue
            cues_ = {k: got.get(k, truth.get(k)) for k in {*got, *truth} if k in got or k in crates}
            fix[r], new[r] = got, laid({k: v for k, v in rec.items()}, cues_)
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass
    if no:
        for r, why in no:  # (it keeps its cues; one with none of yours is on the list of songs to check)
            data["songs"][r].pop("lay", None)
            if why == "cues of yours":
                data["songs"][r].pop("found", None)
            else:
                found = data["songs"][r].setdefault("found", {})
                for d in "DH":
                    if found.get(d):
                        found[d][1] = False
                found["sure"] = False
        smartcues.save(dir, data)
    if not fix:
        return ""
    got = (sync or cues.sync)(dir, src, usb, mac_db=mac_db, rels=list(fix), is_open=is_open or cues.running,
                              backups=backups, smart=False, keep=True, bars=bars, look=look,
                              mend={"run": "auto drops " + time.strftime("%Y-%m-%d %H:%M:%S"), "drops": True,
                                    "auto": True, "fix": fix, "songs": new})
    bad = next((x[:200] for x in got.get("problems") or () if any(w in x for w in cues.FAILS)), "")
    n = len(fix)
    return f"PROBLEM: {bad}" if bad else f"cues from the drops on {n} song{'s' * (n != 1)}"


def _engine():
    import cuemend
    return cuemend.engine_open()


def astray(src, usb, dir, mac_db, state, got):
    """The songs just filled where a library, read again, has your D or H anywhere else than you set it (state)."""
    import cues
    out, (places, closers, _) = set(), cues.gather(src, usb, list(got), mac_db, lambda: True, [], dir=dir, budget=0)
    try:
        for rel, g in got.items():
            for k in ("hot:" + d for d in g["halves"] if g["fix"]):
                want = state["tracks"][rel]["truth"][k]
                for p in places:
                    have = p.cues(rel) if p.kind not in cues.OTHER else None
                    to = cues.project(p.kind, k, want, rel) if have is not None else None
                    if to and not cues.near(p.kind, rel, (have.get(k) or {}).get("ms"), to["ms"]):
                        out.add(rel)
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass
    return out


def _runs(dir):
    try:
        with open(os.path.join(dir, "cues-history.json")) as f:
            got = json.load(f)
    except (OSError, ValueError):
        return []
    return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []


def last(dir):
    """The time of the last run of it not undone, "" when there's none."""
    return next((r["time"] for r in reversed(_runs(dir)) if not r.get("undone") and (r.get("mend") or {}).get("drops")), "")


def ask(got):
    """The confirm's list, of plan()'s answer: {"n", "songs": [{"rel", "name", "cues": [{"pad", "name", "color"}],
    "yours": the pads of yours at another distance}], "left": [{"name", "why"}]}, in the order asked."""
    nm = lambda rel: os.path.splitext(os.path.basename(rel))[0]  # noqa: E731
    fill = [{"rel": r, "name": nm(r), "cues": [{"pad": k[4:], "name": (v or {}).get("name") or "", "color": (v or {}).get("color") or ""}
                                                for k, v in sorted(g["fix"].items())],
             "yours": [n.partition(" is yours, ")[0] for n in g["notes"] if " is yours, " in n]}
            for r, g in got.items() if g["fix"]]
    return {"n": len(fill), "songs": fill, "left": [{"name": nm(r), "why": g["why"]} for r, g in got.items() if g["why"]]}


_keep = threading.Lock()


@contextlib.contextmanager
def _noted(dir):
    """The button's file, changed by the page's app and by the run itself: one at a time."""
    path = os.path.join(dir, FILE)
    with _keep, open(os.path.join(dir, ".drop-fill.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _read(path)
        yield data
        with open(path + ".tmp", "w") as f:
            json.dump(data, f)
        os.replace(path + ".tmp", path)


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def doing(dir, pid, n, undo=False):
    with _noted(dir) as data:
        data.update(doing={"pid": pid, "n": n, "undo": undo})


def said(dir, pid=None, **what):
    """What a run of the button came to: done, undone or failed, its line, and "at". pid: only while that run is the
    one under way (one that stopped without a word)."""
    with _noted(dir) as data:
        if pid is None or (data.get("doing") or {}).get("pid") == pid:
            data.pop("doing", None)
            data["said"] = what


def hide(dir, at):
    """The gray X on its line."""
    with _noted(dir) as data:
        if str((data.get("said") or {}).get("at")) == str(at):
            data.pop("said")


def undone(dir, at):
    """What the line after an Undo says: Serato's cues are in the song files on the USB, which the next update puts
    back ("serato": while that is still to come, for a run that wrote there)."""
    run = next((r for r in _runs(dir) if r.get("time") == at and r.get("mend")), {})
    if not run.get("undone"):
        return {"failed": "Nothing could be put back.", "at": at}
    n = len(run["mend"].get("cues") or ())
    return {"undone": f"Undone on {n} song{'s' * (n != 1)}", "at": at, "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "serato": any(str(c.get("place")).startswith("serato@") for c in run.get("changes") or ())}


def status(dir):
    """The page's line: {"doing": n songs, "undo"} while it runs, {"done", "at"} with Undo till another run or its X,
    {"undone", "at", "serato"}, {"failed", "at"}; None when there's nothing to say."""
    data = _read(os.path.join(dir, FILE))
    now, got = data.get("doing") or {}, data.get("said") or {}
    try:
        os.kill(int(now["pid"]), 0)
        return {"doing": now.get("n", 0), "undo": bool(now.get("undo"))}
    except (KeyError, TypeError, ValueError, OSError):
        pass
    if got.get("done"):
        return {"done": got["done"], "at": got["at"]} if got.get("at") and got["at"] == last(dir) else None
    if got.get("undone"):
        wait = got.get("serato") and not any(str(c.get("place")).startswith("serato@") for r in _runs(dir)
                                             if r.get("time", "") > got.get("t", "") for c in r.get("changes") or ())
        return {"undone": got["undone"], "at": got["at"], "serato": bool(wait)}
    return {"failed": got["failed"], "at": got.get("at", "")} if got.get("failed") else None
