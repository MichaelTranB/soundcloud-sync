"""Fill in from my drops: you set Drop 1 on pad D and Drop 2 on pad H, the other pads are counted back from them on
the song's own beat grid, 8, 16 and 32 bars, each named after its part and its bar ("Buildup (17.1)"):

    A 32 before Drop 1   B Intro       C Buildup   D Drop 1
    E 32 before Drop 2   F Breakdown   G Buildup   H Drop 2

It is for the songs whose only hot cues are your drops: D and H, or D alone (then A to C; E to H stay empty). H is
Drop 2. Only on a short song (SHORT) where the music surely winds down there (dropear.py), or where you named it so, is
it "Outro (67.1)", purple, with E to G empty. Not sure is Drop 2: it never asks.

A song with any other hot cue is one you mapped yourself: no pad on it is put, moved, coloured or taken off, and no word
of a name changed: a name of yours without a bar number gets it at its end (barred()), and a pad with no name gets one from
where it is (unnamed()): D is Drop 1 and H Drop 2, the others are the part of
their letter, with the bar they are really on; with your drops on other pads, the part they are by the bars they count back. One that fits nowhere (an intro after the last drop) stays blank and
is on the list. A song you chose as one that ends on pad E (outro) keeps its D and E, named "Drop 1" and "Outro", and gets a Buildup
on C, nothing else. A song you chose "only the bar number" for (bars_only) goes no further than that, now or on a later run: there a
pad with no name gets the number alone. A song with a name and a bar on every pad isn't touched at all.

Asked to (since), every song whose cues changed on the USB after that time is made the same everywhere too: what is on the
USB goes to all of them as it is, and no older cue of another library comes in (carried()). readback() then reads them
all again and says what differs.

What counts is what's on a song in rekordbox on the USB now (kinds()), or on this Mac without one: a pad you cleared
there is cleared in every library. D and H never move; a pad stays empty where there's no room (before bar 1, or not
after Drop 1). plan() works it out and writes nothing; run() does it through cues.sync's own way for asked-for changes
("mend"), the one that is allowed on a song of yours (yourwork.py), and its Undo puts each library back exactly as it was
before, where they differed too (put_back()). name() is the
only place a pad of this layout gets its name. No numpy at the top: the page's own Python may import this."""
import contextlib, fcntl, json, os, re, shutil, struct, threading, time

import bartag

HALVES = {"D": (("A", 32), ("B", 16), ("C", 8)), "H": (("E", 32), ("F", 16), ("G", 8))}
PARTS = {"A": "Start", "B": "Intro", "C": "Build-up", "D": "Drop", "E": "Start", "F": "Breakdown", "G": "Build-up",
         "H": "Drop", "O": "Outro"}  # (smartedit's parts: their colours, green for the 32s; O: H on a short song)
SAID = {"B": "Intro", "C": "Buildup", "D": "Drop 1", "F": "Breakdown", "G": "Buildup", "H": "Drop 2", "O": "Outro"}
NAMED_MS = 60  # a cue an update named is still that one this near (a player moves every cue of an MP3 a little)
OFF_MS = 3  # a drop this near a beat is on it (rekordbox and a player round differently)
OLD = re.compile(r"(?:Intro|Build-up|Breakdown|Drop|Outro)(?: \d+)?(?: Hit)?|1\.1 Bars")
FILE = "drop-fill.json"  # the button's line on the page: under way, done (with its Undo), undone or why not
OPEN = "Close rekordbox and Engine DJ first."
FULL, NONE = "has its own full cues", "no hot cues on it"  # (left alone, and nothing to tell of)
SKIP = "left out, as asked"
BAR = re.compile(r"\d+\.\d")  # (a name with a bar number in it, however you write it)
NOT_A_DROP = re.compile(r"before|after|build|pre[ -]?drop|fake|hit|no drop", re.I)
SHORT = 96  # (bars: a song no longer than this can end on H)
APART = 16  # (bars: a pad this far on from a drop, or further, can be the next one)


def name(pad, at, gap=None, tpl=None, look=None, n=0):
    """The name of a pad in this layout ("O": the outro on H): its part, or how many bars before its drop (A and E: gap),
    and its bar.beat at. look: your own part names win (Options). n: which drop it is or is before, where not the pad's."""
    n = n or (1 if pad in "ABCD" else 2)
    if pad in "AE":
        nm = f"{gap:g} before Drop {n}"
    else:
        own = str(((look or {}).get(PARTS[pad]) or {}).get("name") or "").strip()
        nm = f"{own or 'Drop'} {n}" if pad in "DH" else own or SAID[pad]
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

    def short(self):
        """True for a song that can end where another has its second drop."""
        return (len(self.ms) - self.one) // 4 <= SHORT

    def on_bar(self, ms):
        i, off = self.near(ms)
        return (i - self.one) % 4 == 0 and self.beat[i] == 1 and abs(off) <= OFF_MS


def pick(grids, by="usb"):
    """The grid to count on, of the ones rekordbox has for the song ({"usb": Grid, "mac": Grid}): the one of the
    library its cues were read in (by: "usb", "mac"), else the stick's, else the one there is."""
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
    mine = r"[\d.]+ before Drop \d+" if pad in "AE" else r"Drop \d+" if pad in "DH" else re.escape(SAID[pad])
    return not base or nm in ours or bool(re.fullmatch(mine, base)) or bool(OLD.fullmatch(base))


def said_so(nm, ours, tpl=None):
    """What a name on H says it is, "drop" or "outro", when it's your word: not blank, not one The Crate gave (ours)."""
    base = "" if nm in ours else bartag.split(nm, tpl)[0]
    return "drop" if is_drop(base) else "outro" if re.search("outro", base, re.I) else ""


def is_drop(nm):
    """True when a name says the drop starts there."""
    return bool(re.search("drop", nm or "", re.I)) and not NOT_A_DROP.search(nm)


def song(drops, had, grid, ours=(), tpl=None, look=None, end="drop"):
    """What the layout puts on one song. drops: your drops, {"hot:D": cue, "hot:H": cue} (H can be missing); had: its
    hot cues in the libraries now, the ones to go too; ours: the names The Crate gave it; end: what H is, "drop" or
    "outro". Returns {"fix": {key: cue or None}, "why": why it can't be filled in or "", "notes": [...],
    "look": [what to look at on it yourself]}."""
    out = {"fix": {}, "why": "", "notes": [], "look": []}
    no = lambda why: {**out, "why": why}  # noqa: E731
    if "hot:D" not in drops:
        return no("no Drop 1 on D")
    for d in "DH":
        cue = drops.get("hot:" + d) or {}
        base = bartag.split(cue.get("name"), tpl)[0]
        if cue.get("end") is not None:
            return no(f"{d} is a loop")
        if base and not re.search("drop", base, re.I) and not fresh(d, cue["name"], ours, tpl) and \
                not (d == "H" and end == "outro"):
            return no(f'{d} is "{base}", not a drop')
    if not grid:
        return no("no beat grid in rekordbox")
    if "hot:H" in drops and drops["hot:D"]["ms"] >= drops["hot:H"]["ms"]:
        return no("Drop 1 isn't before Drop 2")

    def said(p, at):
        """A drop's name: yours when you typed one (the bar added when it has none), else the layout's."""
        nm = drops["hot:" + p].get("name") or ""
        if re.fullmatch(r"\d+\.\d ?Bars?", nm):  # (its bar is its name)
            return nm
        if fresh(p, nm, ours, tpl):
            return name("O" if p == "H" and end == "outro" else p, at, None, tpl, look)
        return nm if bartag.split(nm, tpl)[1] else bartag.add(nm, at, tpl)
    want = {}
    for d in "DH":
        if "hot:" + d not in drops:
            continue
        ms = drops["hot:" + d]["ms"]
        i, off = grid.near(ms)
        off = 0 if abs(off) <= OFF_MS else off
        if not grid.on_bar(ms):
            out["notes"].append(f"{d} at {grid.at(i)}" + (f" {off:+d} ms" if off else "") + ", not on a bar line")
        want["hot:" + d] = {"ms": ms, "name": said(d, grid.at(i)),
                            "color": color("O" if d == "H" and end == "outro" else d, look)}
        for p, n in HALVES[d] if d == "D" or end == "drop" else ():
            j = i - 4 * n
            if j >= grid.one and not (d == "H" and j <= grid.near(drops["hot:D"]["ms"])[0]):
                want["hot:" + p] = {"ms": int(grid.ms[j] + off), "name": name(p, grid.at(j), n, tpl, look),
                                    "color": color(p, look)}
    for k in sorted({*want, *(k for k in had if k.startswith("hot:") and had[k])}):
        if want.get(k) != had.get(k):
            out["fix"][k] = want.get(k)
    return out


def outro_on_e(now, grid, ours=(), tpl=None, look=None):
    """song()'s answer for a short song that ends on E: your D and E stay where they are and get their names (D
    its colour too), and C the buildup, where there's room and nothing on it. A song with any other pad set isn't one."""
    out = {"fix": {}, "why": "", "notes": [], "look": []}
    if not {"hot:D", "hot:E"} <= set(now):
        return {**out, "why": "not a drop on D and an outro on E"}
    if more := ", ".join(k[4:] for k in sorted(set(now) - {"hot:C", "hot:D", "hot:E"})):
        return {**out, "why": f"{more} is set too"}
    if not grid:
        return {**out, "why": "no beat grid in rekordbox"}
    want = {}
    for k, part in (("hot:C", "C"), ("hot:D", "D"), ("hot:E", "O")):
        if k not in now:
            continue
        nm, at = now[k].get("name") or "", grid.at(grid.near(now[k]["ms"])[0])
        nm = name(part, at, None, tpl, look) if fresh(part, nm, ours, tpl) else nm if BAR.search(nm) else bartag.tag(nm, at, tpl)
        want[k] = {**now[k], "name": nm, **({"color": color("D", look)} if part == "D" else {})}
    i, off = grid.near(now["hot:D"]["ms"])
    if "hot:C" not in now and i - 32 >= grid.one:
        want["hot:C"] = {"ms": int(grid.ms[i - 32] + (0 if abs(off) <= OFF_MS else off)),
                         "name": name("C", grid.at(i - 32), 8, tpl, look), "color": color("C", look)}
    return {**out, "fix": {k: v for k, v in want.items() if v != now.get(k)}}


def filled_up(now, grid, ours=(), tpl=None, look=None):
    """song()'s answer for a song with more than its drops set where the rest may be filled in all the same: every pad it
    has stays as it is, only H gets Drop 2's name and colour, and the layout's pads go where there's none yet."""
    hot = {k: v for k, v in now.items() if k.startswith("hot:")}
    if not {"hot:D", "hot:H"} <= set(hot):
        return {"fix": {}, "why": "not a drop on D and on H", "notes": [], "look": []}
    got = song({k: hot[k] for k in ("hot:D", "hot:H")}, hot, grid, ours, tpl, look)
    fix = {k: v for k, v in got["fix"].items() if v and (k == "hot:H" or k not in hot)}
    his = bartag.split((hot.get("hot:C") or {}).get("name"), tpl)[0].strip()
    if "hot:G" in fix and re.sub(r"[\W_]", "", his).lower() == SAID["G"].lower():  # (spelled as you spelled it on C)
        fix["hot:G"] = {**fix["hot:G"], "name": bartag.add(his, bartag.split(fix["hot:G"]["name"], tpl)[1], tpl)}
    return {**got, "fix": fix}


def unnamed(hot, grid, hear, tpl=None, look=None):
    """The names of a song's hot cues that have none, from where they are: ({key: name}, [the pads that fit nowhere]).
    hot: {key: cue}, all of them; hear(drop, [beats]): dropear.hear() on its file. The drops are the ones a pad names; no
    other one named, D is Drop 1 and H after it Drop 2 (the outro where a short song surely winds down there). After the
    last of them H, and a pad where the music surely drops again, is the next one, where it winds down the outro. A song
    where none is Drop 1, nor on D: the pad where its first drop comes in, or one another counts back from. Any other pad
    is the part of its letter when the next drop is on D or H (A and E, and a part that drop has already: the whole bars
    before it), else the part 8, 16 or 32 bars before it (within a beat is on the spot), or the song's first beat."""
    import smartedit
    beat = (grid.ms[-1] - grid.ms[0]) / (len(grid.ms) - 1) if grid else 0
    at = {k: grid.near(v["ms"])[0] for k, v in hot.items()} if grid else {}
    order = sorted(at, key=lambda k: hot[k]["ms"])
    blank = [k for k in order if not (hot[k].get("name") or "").strip()]
    open_ = [k for k in blank if hot[k].get("end") is None]
    drops, names, n = {}, {}, 0  # (drops: {the beat it's on: which one it is})
    for k in order:
        base = bartag.split(hot[k].get("name"), tpl)[0]
        if is_drop(base):
            m = re.search(r"drop\D{0,2}(\d+)", base, re.I)
            n = int(m.group(1)) if m else n + 1
            drops[at[k]] = n
    d, h = "hot:D", "hot:H"
    if d in open_ and not any(i <= at[d] or n == 1 and i != at.get(h) for i, n in drops.items()):
        drops = {at[d]: 1, **{i: max(n, 2) for i, n in drops.items()}}
    if h in open_ and set(drops) == {at.get(d)} and at[h] > at[d]:
        if grid.short() and hear(at[d], [at[h]]).get(at[h]) == "outro":
            names[h] = name("O", grid.at(at[h]), None, tpl, look)
        else:
            drops[at[h]] = drops[at[d]] + 1

    def back(k, i):
        """How many bars before the drop on beat i the pad is: 0, 8, 16, 32, or None"""
        return next((g for g in (0, 8, 16, 32)
                     if i - 4 * g >= 0 and abs(hot[k]["ms"] - grid.ms[i - 4 * g]) <= beat), None)
    if not drops and len(open_) > 1:
        heard = hear(None, [at[k] for k in open_])
        got = [k for k in open_ if heard.get(at[k]) == "drop" and any(back(o, at[k]) for o in open_)]
        if len(got) == 1:
            drops[at[got[0]]] = 1
    elif drops and drops[min(drops)] == 2:  # (Drop 1 is a blank one before it: heard, or another counts back from it)
        early = [k for k in open_ if at[k] < min(drops) and k not in names]
        heard = hear(None, [at[k] for k in early]) if early else {}
        got = [k for k in early if heard.get(at[k]) == "drop"] or [k for k in early if any(back(o, at[k]) for o in early)]
        if len(got) == 1:
            drops[at[got[0]]] = 1
    if drops:
        end = max(drops)
        late = [k for k in open_ if at[k] > end + 1 and k not in names]
        heard = hear(min(drops), [at[k] for k in late]) if late else {}
        got = [k for k in late if at[k] - end >= 4 * APART
               and (heard.get(at[k]) == "drop" or k == h and heard.get(at[k]) != "outro")]
        if all(at[b] - at[a] >= 4 * APART for a, b in zip(got, got[1:])):
            for k in got:
                drops[at[k]] = max(drops.values()) + 1
        names.update({k: name("O", grid.at(at[k]), None, tpl, look) for k in late if heard.get(at[k]) == "outro"})
    ahead = lambda k: next((i for i in sorted(drops) if i >= at[k] - 1), None)
    said = {(bartag.split(v.get("name"), tpl)[0], ahead(k)) for k, v in hot.items() if k in at and v.get("name")}
    for k in open_:
        i = ahead(k)
        letter = i is not None and at[k] not in drops and i in (at.get(d), at.get(h)) and k not in (d, h)
        g = None if i is None or k in names or letter else back(k, i)
        if g is not None:
            pad = {0: "D", 8: "C", 16: "B" if drops[i] == 1 else "F", 32: "A"}[g]
            names[k] = name(pad, grid.at(at[k]), g, tpl, look, drops[i])
        elif k not in names and not letter and grid.ms[0] - beat <= hot[k]["ms"] <= grid.ms[grid.one] + beat:
            names[k] = smartedit.START
        elif k not in names and i is not None:
            pad = {"B": "BF", "F": "BF", "C": "CG", "G": "CG"}.get(k[4:], "AE")[any(o < at[k] for o in drops)]
            gap = max(1, round((i - at[k]) / 4))
            names[k] = name(pad, grid.at(at[k]), gap, tpl, look, drops[i])
            if (bartag.split(names[k], tpl)[0], i) in said:  # (a part once before a drop)
                names[k] = name("A", grid.at(at[k]), gap, tpl, look, drops[i])
        elif k not in names and k[4:] in "FG" and len(drops) == 1:  # (on the way to a second drop no pad has)
            names[k] = name(k[4:], grid.at(at[k]), None, tpl, look)
        said.add((bartag.split(names.get(k), tpl)[0], i))
    return names, [k for k in blank if k not in names]


def barred(hot, grid, tpl=None):
    """Your names on a song's hot cues with their bar number on: {key: name}, for those that have none; a pad without
    a name gets the number alone. A loop without a name is no part of the song."""
    out = {}
    for k, v in hot.items() if grid else ():
        nm = (v.get("name") or "").strip()
        if not BAR.search(nm) and (nm or v.get("end") is None):
            at = grid.at(grid.near(v["ms"])[0])
            out[k] = bartag.tag(v["name"].rstrip(), at, tpl) if nm else at
    return out


def bars_only(dir, src):
    """The songs you chose "only the bar number" for, by the names they have now."""
    import dj
    kept = _read(os.path.join(dir, FILE)).get("barsOnly") or {}
    went, out = dj.moves(dir, src) if kept else {}, set()
    for rel in kept:
        seen = set()
        while rel in went and rel not in seen:
            seen.add(rel)
            rel = went[rel]
        out.add(rel)
    return out


def keep_bars(dir, rels):
    """That choice for these songs, from now on: no fill goes further on them. They're yours, so no update or redo of The
    Crate's does either (yourwork.py)."""
    import smartcues, smartedit
    with _noted(dir) as data:
        for r in rels:
            data.setdefault("barsOnly", {}).setdefault(r, time.time())
    data = smartedit.load(dir)
    for r in rels:
        data.setdefault("yours", {}).setdefault(r, time.time())
    smartcues.save(dir, data)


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


def kinds(places, rels, edits=()):
    """What each song is by its hot cues in rekordbox on the USB, read from its own files now (this Mac's when it isn't
    there): {rel: ("drops", {key: cue}, "usb" or "mac")} when only D and H are set, ("full", ...) with any other,
    ("none", ...) with no hot cue, ("unread", ...). edits: the Cue Editor's not in a library yet ({rel: edit}), on top."""
    import cueedit
    out, look = {}, [(p, by) for kind, by in (("usbanlz", "usb"), ("mac", "mac")) for p in places if p.kind == kind]
    for rel in rels:
        p, by = next(((p, by) for p, by in look if rel in p.failed or p.cues(rel) is not None), (None, "usb"))
        if p and rel in p.failed:
            out[rel] = "unread", {}, by
            continue
        hot = dict(p.cues(rel)) if p else {}
        hot.update(cueedit.changed(edits[rel]) if rel in edits else {})
        hot = {k: v for k, v in hot.items() if v and k.startswith("hot:")}
        out[rel] = "none" if not hot else "drops" if set(hot) <= {"hot:D", "hot:H"} else "full", hot, by
    return out


@contextlib.contextmanager
def libraries(dir, src, usb, rels, mac_db):
    """The libraries as they are now, read only."""
    import cues
    places, closers, _ = cues.gather(src, usb, rels, mac_db, lambda: True, [], dir=dir, budget=0)
    try:
        yield places
    finally:
        for c in closers:
            try:
                c()
            except Exception:
                pass


def hear(path, grid, drop, spots, sharp=False):
    """dropear.hear() on a song's file (Grid): what the music does at these beats, against Drop 1's (None: not known)."""
    import dropear
    return dropear.hear(path, grid.ms, drop, spots, sharp, one=grid.one)


def left_out(rel, skip):
    low = os.path.basename(rel).lower()
    return any(s and s.lower() in low for s in skip)


def sort(dir, src, usb, rels, mac_db=None, skip=(), look=None, only=(), bars=True, outro=(), up=()):
    """(the songs with something to do: {rel: (kind, their hot cues, "usb" or "mac", unnamed()'s names)}, the kind
    "drops" for only your drops (no names), "names" for one of yours with a pad to name or a name without its bar
    (bars: that option), "bars" for one kept to bar numbers (only: such a song this time too, besides bars_only()'s), "outro" for one that ends on E, "up" for one filled_up(); {rel: song()'s answer} for the others). Before anything else, and all that follows is for the first ones alone: nothing happens to the others."""
    import cueedit, cues, smartedit
    due, rest, tpl, own = {}, {}, bartag.chosen(dir), look or smartedit.load(dir).get("look")
    given = cues.load(os.path.join(dir, "cues-state.json"), {}).get("labels") or {}
    only = {*only, *bars_only(dir, src)}
    with libraries(dir, src, usb, rels, mac_db) as places:
        for rel, (kind, hot, by) in kinds(places, rels, cueedit.pending(dir)).items():
            why = {"full": FULL, "none": NONE, "unread": "its cues can't be read"}.get(kind, "")
            see, names = [], {}
            if kind != "none" and left_out(rel, skip):
                why = SKIP
            if rel in outro and why in ("", FULL):
                due[rel] = "outro", hot, by, {}, []
                continue
            if rel in up and why in ("", FULL):
                due[rel] = "up", hot, by, {}, []
                continue
            if rel in only and why in ("", FULL):  # (as they are on the USB: the name you gave last)
                bare = nameless(hot, (given.get(rel) or {}).get("gave") or {})
                grid = pick(grids(places, rel), by)
                names = {k: v for k, v in barred(bare, grid, tpl).items() if v != hot[k].get("name")}
                if names:
                    due[rel] = "bars", hot, by, names, []
                else:
                    rest[rel] = {"fix": {}, "why": FULL if grid else "no beat grid", "notes": [], "look": [],
                                 "apart": False}
                continue
            bare = nameless(hot, (given.get(rel) or {}).get("gave") or {}) if why == FULL else {}
            typed = {k: v for k, v in bare.items() if bars and (v.get("name") or "").strip() and not BAR.search(v["name"])}
            if typed or any(not (v.get("name") or "").strip() for v in bare.values()):
                grid = pick(grids(places, rel), by)
                names, blank = unnamed(bare, grid, lambda drop, at: hear(
                    os.path.join(src, rel), grid, drop, at, True), tpl, own)
                part = lambda nm: bartag.split(nm, tpl)[0]
                names = {k: v for k, v in names.items() if v != hot[k].get("name") and not (  # (said already, with a bar)
                    part(v) == part(hot[k].get("name")) != (hot[k].get("name") or ""))}
                see = ["no name fits " + k[4:] + (f" at {grid.at(grid.near(hot[k]['ms'])[0])}" if grid else "")
                       for k in blank if not (hot[k].get("name") or "").strip()] + ["no beat grid"] * bool(typed and not grid)
                names.update(barred(typed, grid, tpl))
            if names or not why:
                due[rel] = "names" if names else kind, hot, by, names, see
            else:
                rest[rel] = {"fix": {}, "why": why, "notes": [], "look": see, "apart": False}
    return due, rest


def nameless(hot, gave):
    """A song's hot cues, those an update named for you (cuename.py: {pad: [ms, name]}) without that name again."""
    return {k: {**v, "name": ""} if k in gave and v.get("name") == gave[k][1] and abs(v["ms"] - gave[k][0]) < NAMED_MS
            else v for k, v in hot.items()}


def gave(rel, state, data, twins):
    """The names The Crate gave a song's cues, on whatever pad."""
    import cues
    names = {n for r in [(data.get("songs") or {}).get(rel), *twins] if r for n in cues.smart_names(r)}
    return names | {g[1] for g in (((state.get("labels") or {}).get(rel) or {}).get("gave") or {}).values()}


def carried(dir, src, usb, rels, since, mac_db=None, skip=()):
    """The songs whose cues in the USB's own files are newer than since (seconds): {rel: (their hot cues there, {library:
    (its kind, its hot cues)} of the others that have the song, where
    Engine starts it: cues.CLOCK)}. Not one with an edit in the Cue Editor on its way, nor one
    with no hot cue on the USB (it is told apart by None: cleared on purpose, or never set, can't be known)."""
    import cueedit, cues
    out, busy = {}, cueedit.pending(dir)
    hot = lambda cues_: {k: v for k, v in (cues_ or {}).items() if v and k.startswith("hot:")}  # noqa: E731
    with libraries(dir, src, usb, rels, mac_db) as places:
        stick = next((p for p in places if p.kind == "usbanlz"), None)
        for rel in rels if stick else ():
            if (stick.have.get(rel) or {}).get("time", 0) < since or rel in stick.failed or rel in busy or left_out(rel, skip):
                continue
            now = hot(stick.cues(rel))
            others = {p.name: (p.kind, hot(p.cues(rel))) for p in places if p.cues(rel) is not None}
            if now or any(h for _, h in others.values()):
                out[rel] = now or None, others, cues.CLOCK.get(rel)
    return out


def differs(kind, rel, want, have):
    """The pads where a library doesn't hold these cues as it would keep them: {key: what's other}"""
    import cues
    out = {}
    for k in {*want, *have}:
        v, h = cues.project(kind, k, want[k], rel) if want.get(k) else None, have.get(k)
        if not v or not h:
            if v or h:
                out[k] = "missing" if v else "extra"
            continue
        no = [w for w, bad in (("time", not cues.near(kind, rel, h.get("ms"), v["ms"])),
                               ("name", (h.get("name") or "") != (v.get("name") or "")),
                               ("color", cues.code(h) != cues.code(v)),
                               ("loop", (h.get("end") is None) != (v.get("end") is None))) if bad]
        if no:
            out[k] = " and ".join(no)
    return out


def bring(got, carry, state):
    """songs()'s answers for those of carried(), each with every hot cue of the song in "fix", so that all libraries end
    up the same, where one isn't yet; "own": what was to be put on it anyway."""
    import cues
    for rel, (now, others, start) in carry.items():
        if start is not None:  # (the libraries read since were for other songs: Engine's clock of this one is gone)
            cues.CLOCK[rel] = start
        g = got.get(rel) or {"fix": {}, "why": FULL, "notes": [], "look": [], "apart": False, "named": True}
        if now is None:
            got[rel] = {**g, "look": [*g["look"], "no hot cues on the USB, but in another library: left as they are"]}
            continue
        want = {**now, **g["fix"]}
        want = {k: v for k, v in want.items() if v}
        truth = {k: v for k, v in (((state.get("tracks") or {}).get(rel) or {}).get("truth") or {}).items() if v and k.startswith("hot:")}
        off = {n: differs(kind, rel, want, have) for n, (kind, have) in {**others, "": ("usbanlz", truth)}.items()}
        if any(off.values()):
            keys = {*want, *truth, *(k for _, have in others.values() for k in have)}
            got[rel] = {**g, "own": g["fix"], "fix": {k: want.get(k) for k in sorted(keys)},
                        "to": sorted({kind for n, (kind, _) in others.items() if off[n] and kind != "usbanlz"})}
        else:
            got[rel] = {**g, "own": g["fix"], "to": []}
    return got


def own(g):
    """What goes on a song itself, without what is only brought to the other libraries."""
    return g["own"] if "own" in g else g["fix"]


def songs(dir, src, usb, due, state, data, mac_db=None, look=None, asked=(), taken=(), me=None, bars=True, carry=()):
    """{rel: song()'s answer, with "apart": True when the Mac's grid isn't the stick's, "named": True when only names go
    on it} for the songs of sort() with something to do, from those, the shared cues after the first step (state) and
    each song's grid as rekordbox has it now. me: whose edits that step saw (yourwork.find). carry: the songs that step
    left out, where the USB's cues alone count (carried()). Reads only."""
    import cueedit, cues
    tpl, pads, out = bartag.chosen(dir), set(cueedit.pending(dir)) - set(taken), {}
    twins, look = cues.smart_copies(data.get("songs") or {}), look or data.get("look")
    with libraries(dir, src, usb, list(due), mac_db) as places:
        for rel, (what, hot, by, names, eye) in due.items():
            have = grids(places, rel)
            truth = {k: v for k, v in (((state.get("tracks") or {}).get(rel) or {}).get("truth") or {}).items() if v}
            kind, now, why, ours = "usbanlz" if by == "usb" else "mac", {}, "", gave(rel, state, data, twins(rel))
            for k, cue in hot.items():
                one = truth.get(k)
                same = one and cues.near(kind, rel, (cues.project(kind, k, one, rel) or {}).get("ms"), cue["ms"])
                if rel in carry:
                    same = same and not differs(kind, rel, {k: one}, {k: cue})
                elif not same and me and any(k in e for n, e in (me.edits.get(rel) or {}).items() if not n.startswith(kind)):
                    why = f"you moved {k[4:]} in another app too"
                now[k] = one if same and (one.get("end") is None) == (cue.get("end") is None) else cue
            if rel in pads or rel in asked:
                why = "an edit in the Cue Editor is still on its way" if rel in pads else \
                    "a cue changed in two apps waits for your Go"
            if why:
                got = {"fix": {}, "why": why, "notes": [], "look": []}
            elif what == "outro":
                got = outro_on_e(now, pick(have, by), ours, tpl, look)
            elif what == "up":
                got = filled_up(now, pick(have, by), ours, tpl, look)
            elif what == "bars":
                got = {"fix": {k: {**now[k], "name": nm} for k, nm in names.items()}, "why": "", "notes": [], "look": []}
            elif what == "names":  # (a name you typed in another app since stays, with its bar)
                fix = {k: nm if fresh("D", now[k].get("name"), ours, tpl) else
                       bartag.tag(now[k]["name"].rstrip(), bartag.split(nm, tpl)[1], tpl)
                       if bars and bartag.split(nm, tpl)[1] and not BAR.search(now[k]["name"]) else now[k]["name"]
                       for k, nm in names.items()}
                got = {"fix": {k: {**now[k], "name": nm} for k, nm in fix.items() if nm != now[k].get("name")}, "why": "",
                       "notes": [], "look": eye}
            else:
                grid = pick(have, by)
                got = song(now, now if rel in carry else truth, grid, ours, tpl, look, end_of(os.path.join(src, rel), now, grid, ours, tpl))
            out[rel] = {**got, "apart": apart(have), "named": what in ("names", "bars")}
    return out


def end_of(path, drops, grid, ours=(), tpl=None):
    """What H is on a song with only D and H: "drop", or "outro". Your own word on it, unless its bar is another one's;
    else the outro only where a short song surely winds down (dropear.py)."""
    d, h = drops.get("hot:D"), drops.get("hot:H")
    if not d or not h or not grid:
        return "drop"
    i, bar = grid.near(h["ms"])[0], bartag.split(h.get("name"), tpl)[1]
    word = said_so(h.get("name") or "", ours, tpl) if not bar or bar == grid.at(i) else ""
    if not word and grid.short() and hear(path, grid, grid.near(d["ms"])[0], [i]).get(i) == "outro":
        word = "outro"
    return word or "drop"


def to_see(g):
    """What to look at on a song yourself: why it can't be filled in, or a pad no name fits."""
    return ([g["why"]] if g["why"] not in ("", FULL, NONE, SKIP) else []) + list(g.get("look") or ())


def lines(got, order):
    """One line for each song something goes on, or that needs your look. The others are a count (count())."""
    out = []
    for n, rel in enumerate(order, 1):
        g = got.get(rel)
        if g is None or not own(g) and not to_see(g):
            continue
        nm = os.path.splitext(os.path.basename(rel))[0]
        said = ", ".join(f"{k[4:]} {v.get('name') or 'as it is' if v else 'off'}" for k, v in sorted(own(g).items()))
        see = "look: " + ", ".join(to_see(g)) if to_see(g) else ""
        out.append(f"{n}. {nm}: " + "; ".join(x for x in (
            ("names only: " if g.get("named") else "") + said if said else "", see, *g["notes"],
            "its grid on the USB isn't the Mac's" if g.get("apart") else "") if x))
    return out


def count(got):
    """The songs filled in (fill, cues), those that got missing names (named, pads), those to look at (look: some of the
    first ones too) and those left alone."""
    fix = [g for g in got.values() if own(g)]
    named = [g for g in fix if g.get("named")]
    pads = sum(len(own(g)) for g in named)
    return {"songs": len(got), "fill": len(fix) - len(named), "cues": sum(len(own(g)) for g in fix) - pads,
            "same": sum("own" in g and bool(g["fix"]) for g in got.values()),
            "named": len(named), "pads": pads, "look": sum(bool(to_see(g)) for g in got.values()),
            "left": sum(not own(g) and not to_see(g) for g in got.values())}


def told(got):
    """count() as one line."""
    n = count(got)
    return (f"{n['fill']} filled, {n['named']} got missing names ({n['pads']} pad{'s' * (n['pads'] != 1)}), "
            f"{n['left']} left alone, {n['look']} to look at" + f", {n['same']} made the same everywhere" * bool(n["same"]))


def asking(guard, found):
    """The songs with a cue that waits for your Go (safesync.Guard), of the conflicts found."""
    return {f["rel"] for f in found if guard is not None and guard.ask and f["sig"] not in guard.ok}


def claimed(due):
    """The songs of sort() that are yours, whole: those with only your drops, and those that only get bar numbers."""
    return {r for r, d in due.items() if d[0] in ("drops", "bars", "outro", "up")}


def plan(dir, src, usb, rels, keep=True, bars=True, look=None, mac_db=None, skip=(), guard=None,
         only=(), outro=(), since=0, more=(), up=()):
    """What run() would do now, {rel: song()'s answer}: the same first step, dry, then songs(). Writes nothing."""
    import cues, smartedit
    due, got = sort(dir, src, usb, rels, mac_db, skip, look, only, bars, outro, up)
    rels = list(dict.fromkeys([*rels, *(more if since else ())]))
    carry = carried(dir, src, usb, rels, since, mac_db, skip) if since else {}
    first, then = [{r: d for r, d in due.items() if (r in carry) is c} for c in (False, True)]
    if first:
        seen = cues.dry(dir, src, usb, list(first), mac_db=mac_db, keep=keep, bars=bars, look=look, claim=claimed(first))
        got.update(songs(dir, src, usb, first, seen["state"], seen["data"], mac_db, look, asking(guard, seen["yours"]),
                         seen["taken"], cues.YOURS, bars))
    state = cues.load(os.path.join(dir, "cues-state.json"), {})
    if then:
        got.update(songs(dir, src, usb, then, state, smartedit.load(dir), mac_db, look, bars=bars, carry=carry))
    bring(got, carry, state)
    return {r: got[r] for r in rels if r in got}


def run(dir, src, usb, rels, sync=None, keep=True, bars=True, look=None, mac_db=None, skip=(), is_open=None,
        deck_open=None, backups=None, guard=None, only=(), outro=(), since=0, more=(), up=()):
    """Does it, on the songs of sort() with something to do: those go to every library first, as in any update, then the
    layout's cues and the missing names. since: the songs of carried() (more: the ones to look through besides rels) skip that
    first step, their cues on the USB go everywhere with the second. One run in the history, taken back whole by its Undo. Returns (one line, True
    once done, {rel: song()'s answer})."""
    import cuemend, cues, smartcues, smartedit
    sync, is_open, deck_open = sync or cues.sync, is_open or cues.running, deck_open or cuemend.engine_open
    if is_open() or deck_open():
        return OPEN, False, {}
    if usb and not os.path.isdir(usb):
        return "Plug in your USB first.", False, {}
    if not keep:
        return "Turn on keeping cues in step in Options first.", False, {}
    if only:
        keep_bars(dir, only)
    due, rest = sort(dir, src, usb, rels, mac_db, skip, look, only, bars, outro, up)
    rels = list(dict.fromkeys([*rels, *(more if since else ())]))
    carry = carried(dir, src, usb, rels, since, mac_db, skip) if since else {}
    first, then = [{r: d for r, d in due.items() if (r in carry) is c} for c in (False, True)]
    if not first:
        state = cues.load(os.path.join(dir, "cues-state.json"), {})
        got = {**rest, **(songs(dir, src, usb, then, state, smartedit.load(dir), mac_db, look, bars=bars, carry=carry)
                          if then else {})}
        bring(got, carry, state)
        if not any(g["fix"] for g in got.values()):
            return "Nothing to fill in.", True, {r: got[r] for r in rels if r in got}
    at = os.path.join(backups or os.path.join(dir, "dj-backups"), "cue-drops-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(at, exist_ok=True)
    for f in ("cues-state.json", "smart-cues.json", "cues-history.json"):  # (the libraries: sync backs each up)
        if os.path.exists(os.path.join(dir, f)):
            shutil.copy2(os.path.join(dir, f), os.path.join(at, f))
    ask = dict(mac_db=mac_db, rels=list(first), is_open=is_open, backups=backups, smart=False, keep=True, bars=bars, look=look)
    every = list(dict.fromkeys([*due, *carry]))
    was, runs = held_now(dir, src, usb, every, mac_db), _runs(dir)
    failed = lambda got: next((x[:200] for x in got.get("problems") or ()  # noqa: E731
                               if any(w in x for w in cues.FAILS)), "")
    cues.GUARD = guard  # (as any update: a cue changed in two apps waits for your Go)
    try:
        bad = failed(sync(dir, src, usb, **ask, claim=claimed(first))) if first else ""
    finally:
        cues.GUARD = None  # (what follows writes only the cues asked for)
    if bad:
        return bad, False, {}
    me, asked = cues.YOURS if first else None, {r for r, _ in guard.held} if guard is not None and first else set()
    state, data = cues.load(os.path.join(dir, "cues-state.json"), {}), smartedit.load(dir)
    got = {**rest, **(songs(dir, src, usb, first, state, data, mac_db, look, asked, me=me, bars=bars) if first else {}),
           **(songs(dir, src, usb, then, state, data, mac_db, look, bars=bars, carry=carry) if then else {})}
    bring(got, carry, state)
    got = {r: got[r] for r in rels if r in got}
    fix = {r: g["fix"] for r, g in got.items() if g["fix"]}
    if fix:
        stamp = "drops " + time.strftime("%Y-%m-%d %H:%M:%S")
        given = {r for r in fix if r in carry}
        bad = failed(sync(dir, src, usb, **{**ask, "rels": list(fix)}, claim=given,
                          mend={"run": stamp, "drops": True, "fix": fix, "given": given}))
        keep_before(dir, usb, stamp, was, held_now(dir, src, usb, every, mac_db), state, after(runs, _runs(dir))[:-1])
        if bad:
            return bad, False, got
        off = astray(src, usb, dir, mac_db, state, fix, {r for r in fix if got[r].get("named") and r not in carry})
        if off:  # (never seen; said rather than trusted)
            return f"The cues on {len(off)} song{'s' * (len(off) != 1)} didn't come out right: press Undo.", False, got
        data = smartedit.load(dir)
        for r in (r for r in fix if r in carry or not got[r].get("named")):  # (yours from now on: no redo of The Crate's touches it)
            data.setdefault("yours", {}).setdefault(r, time.time())
            data.setdefault(NOTE, {})[r] = stamp
        smartcues.save(dir, data)
    return done(got), True, got


NOTE = "drops"  # smart-cues.json's songs filled in from your drops: {rel: its run}, none to check (to_check)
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
    got = song(drops, {}, grid, (), tpl, look)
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
    back = {(r.get("mend") or {}).get("run") for r in _runs(dir) if r.get("undone")} if put else ()
    for r in order:
        rec = (data.get("songs") or {}).get(r)
        found = rec.get("found") if isinstance(rec, dict) else None
        if not isinstance(found, dict) or found.get("sure") or rec.get("off") or r in put and put[r] not in back or \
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
        deck_open=None, backups=None, kept=()):
    """The layout as auto cues: the songs whose drops the auto cues are sure of (smartcues.find: "lay") get it, in a
    run of their own its Undo takes back whole; a song with cues of yours, or whose grid says another bar, keeps what
    it has, as does one of kept (dj.kept_songs) with any cue on a pad and one you chose "only the bar number" for
    (bars_only()). Returns one line, "" for nothing done."""
    import cueedit, cuemend, cues, smartcues, smartedit
    data = smartedit.load(dir)
    due = [r for r, s in (data.get("songs") or {}).items() if isinstance(s, dict) and s.get("lay") and not s.get("off")
           and (rels is None or r in set(rels))]
    due = sorted(set(due) - bars_only(dir, src)) if due else due
    if not due or not keep or cues.FOLLOW or smartedit.layout(dir) != "drops" or (is_open or cues.running)() or \
            (deck_open or cuemend.engine_open)():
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
            mine = r in kept and any(k.startswith("hot:") for k in truth) or r in (data.get("yours") or {}) or rec.get("touched") or smartcues.cued(rec) and (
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


def on(p, rel):
    """A library's cues of a song, None when it hasn't got it (Engine's kept apart: those)."""
    have = p.cues(rel)
    return have if have is not None else (getattr(p, "mp3", {}).get(rel) or {}).get("cues")


def held_now(dir, src, usb, rels, mac_db=None):
    """{"cues": {place: {rel: its cues}}, "kinds": {place: its kind}, "serato": {rel: {pad: cue}}, "state":
    cues-state.json}: what every library holds of these songs, and Serato's tags in the USB's copies of them."""
    import cues
    with libraries(dir, src, usb, list(rels), mac_db) as places:
        return {"cues": {p.name: {r: json.loads(json.dumps(on(p, r))) for r in rels if on(p, r) is not None} for p in places},
                "kinds": {p.name: p.kind for p in places}, "serato": tags(dir, usb, rels), "state": cues.load(os.path.join(dir, "cues-state.json"), {})}


def tags(dir, usb, rels):
    """{rel: {pad: cue}} in Serato's tags in a USB's songs, of one Serato has used (cues.pad_serato keeps no history)."""
    if not usb or not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        return {}
    import layout, place, serato
    folder, out = place.folder(usb, dir), {}
    there = layout.places(folder, sorted(rels))
    for rel in rels:
        try:
            out[rel] = {i: v for i, v in (serato.cues(os.path.join(folder, there.get(rel, rel))) or {}).items() if i < 8}
        except Exception:  # (not on it, or not one Serato's cues can be in: nothing was put there)
            pass
    return out


def after(old, now):
    """The history's runs after the old ones (it keeps only the newest, so counting them won't do)."""
    i = next((i for i in range(len(now), 0, -1) if old and now[i - 1] == old[-1]), 0)
    return now[i:]


def changed(a, b):
    """{key: [in a, in b]} of two dicts, where they differ (None: not there)."""
    a, b = a or {}, b or {}
    return {k: [a.get(k), b.get(k)] for k in sorted({*a, *b}) if a.get(k) != b.get(k)}


def notes_of(state, rel):
    """What cues-state.json has of a song beside its cues, {(part, place or ""): it}. Not its rows and starts: those
    are the libraries' own, as they are now."""
    out = {}
    for part, v in state.items():
        if part in ("tracks", "rows", "starts") or not isinstance(v, dict):
            continue
        if rel in v:
            out[part, ""] = v[rel]
        out.update({(part, k): x[rel] for k, x in v.items() if k != rel and isinstance(x, dict) and rel in x})
    return out


def start_of(kind, rel, key, v, base, now):
    """A cue's starting point in a library for the update after an Undo, which writes them all, so which was the newest
    is no longer known: as it was before (base) for what won then (now: the shared cue it came to), else the cue there
    itself (v), so that no older one comes in as an edit."""
    import cues
    now = cues.project(kind, key, now, rel) if now else None
    if v == base or not v and not now:
        return base
    if not v or not now or not cues.near(kind, rel, v.get("ms"), now.get("ms")):
        return v
    if not base:
        return base
    won = lambda f: cues.near(kind, rel, v.get(f), now.get(f)) if f in ("ms", "end") else v.get(f) == now.get(f)  # noqa: E731
    got = {f: (base if won(f) else v).get(f) for f in {*v, *base}}
    return {f: x for f, x in got.items() if x is not None}


def keep_before(dir, usb, stamp, was, now, mid, first):
    """Keeps with the run in the history what each library held before the whole of it, wherever it holds something
    else now, for its Undo (put_back()). was, now: held_now() before and after; mid: the state between its two halves;
    first: the first half's own runs (what each app changed since the last update, brought to all)."""
    import cues
    path = os.path.join(dir, "cues-history.json")
    runs = cues.load(path, [])
    run = next((r for r in reversed(runs) if (r.get("mend") or {}).get("run") == stamp), None)
    if run is None:
        return
    a, b = was["state"].get("tracks") or {}, now["state"].get("tracks") or {}
    out = {"cues": {}, "base": {}, "truth": {}, "notes": [], "serato": [], "first": [r["time"] for r in first]}
    songs_ = {r for v in was["cues"].values() for r in v}
    for rel in sorted(songs_):
        t, u, m = a.get(rel) or {}, b.get(rel) or {}, ((mid.get("tracks") or {}).get(rel) or {}).get("truth") or {}
        out["truth"][rel] = changed(t.get("truth"), u.get("truth"))
        for name, kind in was["kinds"].items():
            if rel not in was["cues"][name] or rel not in now["cues"].get(name, {}):
                continue
            had = was["cues"][name][rel]
            diff = changed(had, now["cues"][name][rel])
            if diff:
                out["cues"].setdefault(name, {})[rel] = diff
            old, new = t.get(name) or {}, u.get(name) or {}
            moved = any(((s["state"].get("starts") or {}).get(name) or {}).get(rel) != (
                (was["state"].get("starts") or {}).get(name) or {}).get(rel) for s in (was, now))  # (on another clock now)
            start = {k: had.get(k) if moved else start_of(kind, rel, k, had.get(k), old.get(k), m.get(k)) for k in {*had, *old, *new}}
            diff = changed({k: v for k, v in start.items() if v}, new)
            if diff:
                out["base"].setdefault(name, {})[rel] = diff
        if rel in was["serato"] and rel in now["serato"]:
            out["serato"] += [{"rel": rel, "key": "hot:" + cues.LETTERS[i], "place": cues.serato_name(usb), "old": x, "new": y}
                              for i, (x, y) in changed(was["serato"][rel], now["serato"][rel]).items()]
        for name in {n for n in {*t, *u} if n.startswith("serato@")}:
            diff = changed(t.get(name), u.get(name))
            if diff:
                out["base"].setdefault(name, {})[rel] = diff
        old, new = notes_of(was["state"], rel), notes_of(now["state"], rel)
        out["notes"] += [[*k, rel, old.get(k), new.get(k)] for k in sorted({*old, *new}) if old.get(k) != new.get(k)]
    run["mend"]["was"] = out
    cues.save(path, runs)


def put_back(cues, dir, src, usb, last, mac_db=None, is_open=None, backups=None):
    """The Undo of a run of it (cues.undo_run's answer): each library gets back exactly the cues it held before, its own
    where they weren't the same in all, where it still holds what the run left there; what you set since stays, and the
    song is named. What The Crate remembers of the songs is as before too, so the next update does what it would have
    done then. cues: that module as it runs (its USB's label is set there)."""
    mend, problems, left, kept, mine, writes, pads = last["mend"], [], [], set(), set(), {}, {}
    was, here = mend["was"], cues.serato_name(usb)
    rels = sorted({*was["truth"], *(c["rel"] for c in last["changes"])})
    places, closers, _ = cues.gather(src, usb, rels, mac_db, is_open or cues.running, problems, dir=dir, budget=0)
    try:
        same, by = cues.but_tint(dir), {p.name: p for p in places}
        for name, songs_ in was["cues"].items():
            for rel, keys in songs_.items():
                p = by.get(name)
                have = on(p, rel) if p is not None else None
                for key, (old, new) in keys.items():
                    if have is None:
                        left.append((name, rel))
                    elif have.get(key) == old:
                        continue
                    elif not same(have.get(key), new, rel, key):
                        mine.add((name, rel, key))
                        kept.add(rel)
                    elif not p.writable:
                        left.append((name, rel))
                    else:
                        writes.setdefault(name, {}).setdefault(rel, {})[key] = old
        noted = cues.sending_note(dir, writes, here, {c["rel"] for c in was["serato"] if c["place"] == here})
        done = cues.apply(places, usb, writes, backups or os.path.join(dir, "dj-backups"), problems, is_open or cues.running)
        left += [(name, rel) for name in writes if name not in done for rel in writes[name]]
        wait, there = [], tags(dir, usb, rels)  # (one that is as it was by an earlier try of this Undo: done)
        ours = cues.serato_undo(dir, usb, was["serato"], wait, pads)
        left += [(c["place"], c["rel"]) for c in wait]
        for c in was["serato"]:
            i = cues.LETTERS.index(c["key"][4:])
            if c not in wait and str(i) not in pads.get(c["rel"], {}) and there.get(c["rel"], {}).get(i) != c["old"]:
                mine.add((c["place"], c["rel"], str(i)))
                kept.add(c["rel"])
        state = cues.load(os.path.join(dir, "cues-state.json"), {"tracks": {}})
        for rel, keys in was["truth"].items():
            t = state["tracks"].setdefault(rel, {})
            truth = t.setdefault("truth", {})
            for key, (old, new) in keys.items():
                if truth.get(key) != old and not same(truth.get(key), new, rel, key):
                    kept.add(rel)
                elif old is None:
                    truth.pop(key, None)
                else:
                    truth[key] = old
            for name in was["base"]:
                if (name, rel) in left:  # (it waits: it still holds what the run left)
                    continue
                base = t.setdefault(name, {})
                for key, (old, _) in was["base"][name].get(rel, {}).items():
                    if (name, rel, key) in mine:
                        continue
                    if old is None:
                        base.pop(key, None)
                    else:
                        base[key] = old
                if not base:
                    t.pop(name)
            if not truth and len(t) == 1:
                state["tracks"].pop(rel)
        for part, name, rel, old, new in was["notes"]:
            at = state.setdefault(part, {})
            at = at.setdefault(name, {}) if name else at
            if rel in kept or (name, rel) in left or at.get(rel) != new:
                continue
            if old is None:
                at.pop(rel, None)
            else:
                at[rel] = old
        cues.save(os.path.join(dir, "cues-state.json"), state)
        cues.sending_done(dir, places, rels, writes, done, here, was=noted)
        if not left:
            cues.mend_notes_back(dir, mend, kept)
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = sum(len(k) for name in done for k in writes[name].values()) + ours
    return ", ".join([cues.put_back_line(n, len(left), kept)] + problems[:1]), not left


def done(got):
    """The page's line once it's done."""
    n = count(got)
    songs_ = lambda k: f"{k} song{'s' * (k != 1)}"  # noqa: E731
    out = [f"{what} on {songs_(n[k])}" for k, what in (("fill", "cues filled in"), ("named", "missing names"), ("same", "the USB's cues in every library")) if n[k]]
    out = ", ".join(out)
    return out[:1].upper() + out[1:] or "Nothing to fill in."


def astray(src, usb, dir, mac_db, state, fix, named=()):
    """The songs just done where a library, read again, has any other hot cues than asked for, elsewhere or under
    another name: an old one left beside them too. state: the shared cues before; fix: what was asked for; named: the
    songs that only got names (their other pads were never asked for, so aren't judged)."""
    import cues
    out = set()
    with libraries(dir, src, usb, list(fix), mac_db) as places:
        for rel, new in fix.items():
            want = new if rel in named else {**((state["tracks"].get(rel) or {}).get("truth") or {}), **new}
            for p in places:
                have = p.cues(rel) if p.kind not in cues.OTHER else None
                if have is None:
                    continue
                to = {k: cues.project(p.kind, k, v, rel) for k, v in want.items() if v and k.startswith("hot:")}
                to = {k: v for k, v in to.items() if v}
                on = {k for k, v in have.items() if v and k.startswith("hot:")}
                if (not on >= set(to) if rel in named else on != set(to)) or any(
                        not cues.near(p.kind, rel, have[k].get("ms"), v["ms"]) or
                        k in new and (have[k].get("name") or "") != (v.get("name") or "") for k, v in to.items()):
                    out.add(rel)
    return out


def readback(dir, src, usb, rels, since=0, more=(), mac_db=None):
    """The USB's cues and grids of these songs, as its own files have them, against every library: {rel: {"off": [what
    differs, in words], "pads": how many hot cues it has}}, more's songs too where those files are newer than since. The files are what
    rekordbox and a player show; the rows of export.pdb hold no cues, so there it's which files a song points at. Reads only."""
    import cues, engine, layout, place, rekordbox_pdb
    out, rels = {}, list(dict.fromkeys(rels))
    with libraries(dir, src, usb, list(dict.fromkeys([*rels, *more])), mac_db) as places:
        stick = next((p for p in places if p.kind == "usbanlz"), None)
        if stick is None:
            return {}
        rels += [r for r in more if r not in rels and (stick.have.get(r) or {}).get("time", 0) >= since > 0]
        rows, points = next((p.have for p in places if p.kind == "usbdb"), {}), {}
        there = layout.places(place.folder(usb, dir), rels) if usb else {}
        pdb = os.path.join(usb, "PIONEER", "rekordbox", "export.pdb")
        if usb and os.path.isfile(pdb):
            with open(pdb, "rb") as f:
                points = rekordbox_pdb.analysis(f.read())
        beats = engine.grids(usb) if usb and os.path.isfile(cues.engine_db(usb)) else {}
        for rel in rels:
            if stick.cues(rel) is None:
                out[rel] = {"off": ["its files on the USB can't be read" if rel in stick.failed else "not on the USB"], "pads": 0}
                continue
            want, off = {k: v for k, v in stick.cues(rel).items() if v and k.startswith("hot:")}, []
            for p in places:
                app = {"mac": "rekordbox on this Mac", "usbdb": "exportLibrary.db", "engine": "Engine"}.get(p.kind)
                have = on(p, rel) if app else None
                if have is None:
                    off += [f"{app}: hasn't got it"] if app in ("Engine", "exportLibrary.db") else []
                    continue
                have = {k: v for k, v in have.items() if v and k.startswith("hot:")}
                off += [f"{app}: {k[4:]} {no}" for k, no in sorted(differs(p.kind, rel, want, have).items())]
            have = grids(places, rel)
            if apart(have):
                off.append("rekordbox on this Mac: grid")
            row = f"/{place.web(usb)}/{cues.nfc(there[rel])}" if rel in there else ""
            if points and points.get(row) != (rows.get(rel) or {}).get("anlz"):
                off.append("export.pdb: " + ("another song file" if row in points else "hasn't got it"))
            g, e = have.get("usb"), beats.get(row)
            if g and e and not same_beats(g, e, cues.first(rel) if rel in cues.CLOCK else None if cues.apart(rel) else 0):
                off.append("Engine: grid")
            elif g and row in beats and not e:
                off.append("Engine: grid not read")
            out[rel] = {"off": off, "pads": len(want)}
    return out


def same_beats(grid, engine, late=0):
    """True when Engine's grid (tempo, seconds of a downbeat) has the same bars as rekordbox's from its first to its
    last, a hundredth of a second apart at most, or an MP3's own start (late, ms; None: not measured, so any usual one)."""
    tempo, down = engine
    bar = 240 / tempo * 1000
    for i in (grid.one, len(grid.ms) // 2, len(grid.ms) - 1):
        i -= (i - grid.one) % 4
        d = (grid.ms[i] - down * 1000 + bar / 2) % bar - bar / 2
        if abs(d) > 12 and not (-12 <= d <= 62 if late is None else abs(d - late) <= 12):
            return False
    return True


def readback_lines(got, order):
    """One line for each song where a library isn't the same as the USB's files, then the counts."""
    nm = lambda r: os.path.splitext(os.path.basename(r))[0]  # noqa: E731
    out = [f"{n}. {nm(r)}: " + ", ".join(got[r]["off"]) for n, r in enumerate([*order, *(r for r in got if r not in set(order))], 1)
           if r in got and got[r]["off"]]
    bad = len(out)
    return [*out, f"{len(got)} songs read back, {len(got) - bad} the same everywhere, {bad} not"]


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
    """The confirm's list, of plan()'s answer, in the order asked: {"n", "songs": [{"rel", "name", "cues": [{"pad",
    "name", "color"}]}], "look": [{"name", "why"}] the ones to look at yourself, "full": how many have cues of
    their own with nothing missing, and count()'s fill, named, left}."""
    nm = lambda rel: os.path.splitext(os.path.basename(rel))[0]  # noqa: E731
    pad = lambda k, v: {"pad": k[4:], "name": v.get("name") or "", "color": v.get("color") or ""}  # noqa: E731
    fill = [{"rel": r, "name": nm(r), "cues": [pad(k, v or {}) for k, v in sorted(g["fix"].items())]}
            for r, g in got.items() if g["fix"]]
    n = count(got)
    return {"n": len(fill), "songs": fill, "fill": n["fill"], "named": n["named"], "left": n["left"],
            "full": sum(g["why"] == FULL and not to_see(g) for g in got.values()),
            "look": [{"name": nm(r), "why": ", ".join(to_see(g))} for r, g in got.items() if to_see(g)]}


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
    """What the line after an Undo says. "serato": the next update puts Serato's back (a run from before put_back(), which
    does it itself)."""
    run = next((r for r in _runs(dir) if r.get("time") == at and r.get("mend")), {})
    if not run.get("undone"):
        return {"failed": "Nothing could be put back.", "at": at}
    n = len(run["mend"].get("cues") or ())
    return {"undone": f"Undone on {n} song{'s' * (n != 1)}", "at": at, "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "serato": "was" not in run["mend"] and any(str(c.get("place")).startswith("serato@") for c in run.get("changes") or ())}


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
