"""How well the smart cue setter reads a song, one detector at a time, scored on the songs you cued yourself.

Each thing the setter listens for is its own detector (DETECTORS): it finds its parts in an analysed song, each with
a confidence from 0 to 1 (how clearly the waveform says so; under UNSURE the song is one to check by hand, never a
guess), and is scored against your own cues of that kind (cuelearn.others(): The Crate's own cues left out). A cue
of yours is a hit when the detector has one on that bar ("exact": within half a bar) or within 1 bar.

    starts   where each Build-up and Drop begins
    lengths  how long each Build-up and Drop runs (bars to the cue after it), on the starts both of you have
    fake     a fake-out drop: the drop's line, then the full drop 2 to 4 bars on (a "Drop Hit")
    switch   a long drop's switch-up 16 bars in or later (none of your cues name one yet: found, not scored)
    vocals, mix   (the vocal before a drop; the mix-in and mix-out points: still to come, same shape)

Read only: your cues, the library and rekordbox are never written.

    python3 cuescore.py DIR SRC [--cache FILE] [--code DIR] [-v]

--code DIR scores another copy of the setter (an older one, for a before and after); -v lists the five it got most
wrong, with its bar and yours, to check by hand.
"""
import importlib
import json
import os
import pickle
import sys

import numpy as np

KINDS = ("Drop", "Build-up")
UNSURE = 0.5  # (a part found with less confidence than this: its song is one to check by hand)
cuelearn = smartcues = None


def use(code=None):
    """The setter to score: this copy's, or the one in folder code."""
    global cuelearn, smartcues
    if code:
        sys.path.insert(0, os.path.abspath(code))
        for m in ("cuelearn", "smartcues", "smartedit"):
            sys.modules.pop(m, None)
    cuelearn, smartcues = importlib.import_module("cuelearn"), importlib.import_module("smartcues")


def songs(dir, src, cache=None):
    """[(rel, analysed song, your cues: cuelearn.truth())] for every song you cued a Drop or Build-up on."""
    if cache and os.path.isfile(cache):
        with open(cache, "rb") as f:
            return pickle.load(f)
    more = {r: c for r, c in cuelearn.others(dir).items() if os.path.isfile(os.path.join(src, r))}
    sel = {r: c for r, c in more.items()
           if any(set(KINDS) & set(cuelearn.kinds(x.get("name"), cuelearn.code(x.get("color")))) for x in c)}
    pssi = cuelearn.pssi_of(src, sorted(sel))
    out, grids = [], smartcues.grids(dir)
    for rel in sorted(sel):
        path = os.path.join(src, rel)
        try:  # (on the grid its cues were set on, as cuelearn.examples)
            song = smartcues.analyse(path, pssi.get(rel), **{k: v for k, v in smartcues.by(grids.get(rel), path).items()
                                                             if k != "mine"})
        except Exception as e:  # (a song that can't be read is left out, and said so)
            print(f"skipped {rel}: {e}", file=sys.stderr)
            continue
        if not len(song["F"]):
            continue
        tru = cuelearn.truth([(c["ms"] / 1000, c.get("name") or "", cuelearn.code(c.get("color"))) for c in sel[rel]],
                             song["at"])
        out.append((rel, song, tru))
    if cache:
        with open(cache, "wb") as f:
            pickle.dump(out, f)
    return out


def placed(song, step=None, pads=False):
    """[(bar from 1.1, label)] the setter puts on the song: every cue it finds (pads=False) or those on the 8 pads."""
    keep = smartcues.PADS
    smartcues.PADS = keep if pads else 999
    try:
        return [(cuelearn.barno(p["s"], song["at"]) - 1, p["label"]) for p in smartcues.place(song, step)]
    finally:
        smartcues.PADS = keep


def head(label):
    return label.split(" ")[0]


def step_db(F, b, w=4):
    """How much the whole sound (loudness and bass) steps up on bar b: the w bars after less the w before, in dB."""
    b = int(round(b))
    if b < 1 or b + 1 > len(F):
        return 0.0
    a, z = F[max(0, b - w):b, :2], F[b:b + w, :2]
    d = float(np.mean(np.median(z, axis=0) - np.median(a, axis=0)))
    return d if np.isfinite(d) else 0.0


def conf_drop(song, b):
    """A drop's confidence, half each: rekordbox's own phrases start a Drop (or Chorus) there (within 1 bar: all, 4:
    half), and the whole sound steps up into it (over 8 bars; 6 dB or more is sure). On your cued songs a drop both
    say is right 3 times in 4; one neither says, under half."""
    rb = [x - 1 for x, n in song.get("parts") or [] if n in ("Drop", "Chorus")]
    near = min((abs(x - b) for x in rb), default=99)
    agree = 1.0 if near <= 1 else 0.5 if near <= 4 else 0.0
    return round(0.5 * agree + 0.5 * float(np.clip(step_db(song["F"], b, 8) / 6.0, 0.0, 1.0)), 2)


def lengths(pts):
    """[(kind, bar, bars to the next cue that isn't its own Drop Hit)] for each Build-up and Drop in pts."""
    pts = sorted((b, k) for b, k in pts)
    out = []
    for i, (b, k) in enumerate(pts):
        if k not in KINDS:
            continue
        nxt = next((y for y, q in pts[i + 1:] if y - b > 0.5 and not (k == "Drop" and q == "Hit")), None)
        if nxt is not None:
            out.append((k, b, nxt - b))
    return out


# --- the detectors: find(song, step) -> [{"kind", "bar", "conf", ...}] (bars from 1.1, 0 = 1.1); truth(your cues)
# --- -> the same kind of list from yours

def find_starts(song, step):
    pts = sorted(placed(song, step))
    out = []
    for b, lab in pts:
        k = head(lab)
        if k not in KINDS or lab.endswith("Hit"):
            continue
        if k == "Drop":
            c = conf_drop(song, b)
        else:  # (a Build-up is as sure as the Drop it leads to)
            d = next((y for y, l in pts if y > b and head(l) == "Drop" and not l.endswith("Hit")), None)
            c = conf_drop(song, d) if d is not None else 0.0
        out.append({"kind": k, "bar": b, "conf": c})
    return out


def truth_starts(tru):
    return [{"kind": k, "bar": t["bar"] - 1} for t in tru for k in KINDS if k in t["kinds"]]


def find_lengths(song, step):
    pts = [(b, "Hit" if l.endswith("Hit") else head(l)) for b, l in placed(song, step)]
    sure = {round(s["bar"], 1): s["conf"] for s in find_starts(song, step)}
    return [{"kind": k, "bar": b, "len": n, "conf": sure.get(round(b, 1), 0.0)} for k, b, n in lengths(pts)]


def truth_lengths(tru):
    pts = [(t["bar"] - 1, k) for t in tru for k in sorted(t["kinds"])]
    return [{"kind": k, "bar": b, "len": n} for k, b, n in lengths(pts)]


def find_fake(song, step):
    """Each drop the setter hears as a fake-out: its line, then the full drop as a Hit 2 to 4 bars on (the bar)."""
    F, pts = song["F"], sorted(placed(song, step))
    out = []
    for i, (b, lab) in enumerate(pts):
        if head(lab) == "Drop" and not lab.endswith("Hit"):
            hit = next((y for y, l in pts[i + 1:] if l.endswith("Hit") and 1.5 < y - b < 4.5), None)
            if hit is not None:  # (as sure as the full drop's own step up over the fake-out's bars)
                c = round(float(np.clip((step_db(F, hit, 2) + 1.0) / 4.0, 0.0, 1.0)), 2)
                out.append({"kind": "Drop", "bar": hit, "line": b, "conf": c})
    return out


def find_switch(song, step):
    """A long drop's switch-up: a Drop Hit 16 bars or more into its drop."""
    F, pts = song["F"], sorted(placed(song, step))
    return [{"kind": "Switch", "bar": b, "conf": round(float(np.clip(abs(step_db(F, b)) / 3.0, 0, 1)), 2)}
            for i, (b, lab) in enumerate(pts) if lab.endswith("Hit") and not any(
                head(l) == "Drop" and not l.endswith("Hit") and 1.5 < b - y < 4.5 for y, l in pts[:i])]


DETECTORS = {
    "starts": {"find": find_starts, "truth": truth_starts},
    "lengths": {"find": find_lengths, "truth": truth_lengths},
    # (a fake-out is scored on your Drop cues: found when our drop's line or its full drop is on yours)
    "fake": {"find": find_fake, "truth": lambda tru: [x for x in truth_starts(tru) if x["kind"] == "Drop"],
             "with": "starts"},
    "switch": {"find": find_switch, "truth": None},
    "vocals": {"find": None, "truth": None},
    "mix": {"find": None, "truth": None},
}


def score(data, name, step=None):
    """{"tot": {kind: [your cues, exact, within 1 bar]}, "miss": [(bars off, kind, ours, yours, rel)] worst first,
    "check": [(rel, kind, bar, confidence)] found unsure} for detector name; tot None where none of your cues are of
    its kind; None for one not built yet. Bars as the deck shows them (1.1 is 1)."""
    det = DETECTORS[name]
    if not det["find"]:
        return None
    tot, miss, check = {}, [], []
    for rel, song, tru in data:
        ours = det["find"](song, step)
        check += [(rel, o["kind"], round(o["bar"] + 1, 1), o["conf"]) for o in ours if o["conf"] < UNSURE]
        if det.get("with"):  # (the plain drops count beside a fake-out's full drop)
            ours = ours + [x for x in DETECTORS[det["with"]]["find"](song, step) if x["kind"] == "Drop"]
        if not det["truth"]:
            continue
        for t in det["truth"](tru):
            got = [o for o in ours if o["kind"] == t["kind"]]
            if "len" in t:  # (a length: on the start both have, within a bar, how far its length is off)
                got = [o for o in got if abs(o["bar"] - t["bar"]) <= 1 + 1e-6]
                if not got:
                    continue
                best = min(got, key=lambda o: abs(o["len"] - t["len"]))["len"]
                d, mine = abs(best - t["len"]), t["len"]
            else:
                best = min(got, key=lambda o: abs(o["bar"] - t["bar"]))["bar"] + 1 if got else None
                d, mine = (abs(best - 1 - t["bar"]) if got else 99), t["bar"] + 1
            v = tot.setdefault(t["kind"], [0, 0, 0])
            v[0] += 1
            v[1] += d <= 0.5 + 1e-6
            v[2] += d <= 1 + 1e-6
            if d > 0.5 + 1e-6:
                miss.append((round(d, 1), t["kind"], None if best is None else round(best, 1), round(mine, 1), rel))
    return {"tot": tot if det["truth"] else None, "miss": sorted(miss, key=lambda m: -m[0]), "check": check}


def line(tot):
    if tot is None:
        return "no cues of yours to score against"
    return "; ".join(f"{k} {v[1]}/{v[0]} exact ({100 * v[1] / max(v[0], 1):.0f}%), "
                     f"{100 * v[2] / max(v[0], 1):.0f}% within 1 bar" for k, v in tot.items())


def report(data, step=None):
    out = {}
    for name in DETECTORS:
        r = score(data, name, step)
        out[name] = {"score": "not built yet"} if r is None else \
            {"score": line(r["tot"]), "to check": len({c[0] for c in r["check"]}), "worst": r["miss"][:5]}
    return out


if __name__ == "__main__":
    argv = sys.argv[1:]
    opt = {k: argv[argv.index(k) + 1] for k in ("--cache", "--code") if k in argv}
    args = [a for a in argv if not a.startswith("-") and a not in opt.values()]
    if len(args) < 2:
        sys.exit(__doc__)
    use(opt.get("--code"))
    data = songs(args[0], args[1], opt.get("--cache"))
    rep = report(data, smartcues.learnt(args[0]))
    if "-v" not in argv:
        for r in rep.values():
            r.pop("worst", None)
    print(json.dumps({"songs": len(data), **rep}, indent=1, default=str))
