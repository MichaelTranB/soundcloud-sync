"""Do a cue's name, place and colour agree? Checked at the end of each cue sync (cues.sync), over every song's
shared cues: a cue named after a part (smartedit.part_color) says the bar it sits on (as the song's cues count,
smartedit.bar, or as its grid does), and has its part's colour or one you picked. The Crate's own are put right by the
sync itself (smart_fix, cues.tint), so any left are its problem; yours are only counted, never touched.
Kept in cue-check.json: {"at", "crate"|"yours": {"songs", "bar", "color"}, "off": {rel: {key: "bar"|"color"|both}}}."""
import copy, os, time

import bartag, cuename, cues, smartedit

FILE = "cue-check.json"


def bar_off(cue, song, where, tpl=None):
    """True when the cue's name ends in a bar that isn't the one it sits on, by neither count (where: cuename.counter
    of the song's grid, or None)."""
    said = bartag.split(cue.get("name") or "", tpl)[1]
    s = cue["ms"] / 1000
    real = [b for b in (smartedit.bar(song, s), "%d.%d" % where(s) if where else "") if b]
    return bool(said and real) and said not in real


def song_off(rel, truth, song, grid, state, look=None, looks=(), tpl=None):
    """{key: (whose, "bar", "color" or "bar color")} for a song's shared cues that don't agree."""
    ours = cues.tint_free(rel, song, truth)
    part = {k for k, v in truth.items() if v and k.startswith("hot:")
            and cues.part_color(v, song, look, looks, tpl)}
    if not part:
        return {}
    where = cuename.counter(grid, grid.get("lead") or 0.0) if grid else None
    note = {"tint": {rel: copy.deepcopy(n)}} if (n := (state.get("tint") or {}).get(rel)) else {}
    pale = cues.tint(rel, song, dict(truth), truth, note, look, looks, tpl)  # (what it would still colour)
    out = {}
    for k in part:
        what = " ".join(w for w, off in (("bar", bar_off(truth[k], song, where, tpl)), ("color", k in pale)) if off)
        if what:
            out[k] = ("crate" if k in ours else "yours", what)
    return out


def check(dir, state, data, grids, tpl=None):
    """What cue-check.json holds (its "off" as song_off() gives it), from the sync's state (cues-state.json) and its
    smart cues (smart-cues.json)."""
    got = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "off": {},
           **{w: {"songs": 0, "bar": 0, "color": 0} for w in ("crate", "yours")}}
    for rel, t in state["tracks"].items():
        song = data["songs"].get(rel) or {}
        off = song_off(rel, t.get("truth") or {}, song, smartedit.on(grids.get(rel)).get("grid"), state,
                       data.get("look"), data.get("looks") or (), tpl)
        for who in {w for w, _ in off.values()}:
            got[who]["songs"] += 1
        for who, what in off.values():
            for w in what.split():
                got[who][w] += 1
        if off:
            got["off"][rel] = off
    return got


def run(dir, state, data, tpl=None, rels=()):
    """Checks and keeps it. Returns (the line for The Crate's own in this run's songs (rels), the log's one for yours
    when their count changed), "" for nothing to say."""
    path = os.path.join(dir, FILE)
    was, got = cues.load(path, {}), check(dir, state, data, smartedit.grids(dir, own=True), tpl)
    n = len({r for r in got["off"] if r in rels and any(w == "crate" for w, _ in got["off"][r].values())})
    got["off"] = {r: {k: what for k, (_, what) in sorted(off.items())} for r, off in got["off"].items()}
    cues.save(path, got)
    y, said = got["yours"], ""
    if y != was.get("yours") and (y["songs"] or was.get("yours")):
        said = (f"{y['bar']} of your cues say another bar than the one they're on, {y['color']} have another color "
                f"than their part's ({y['songs']} songs)")
    return f"The Crate's cues on {n} song{'s' * (n != 1)} don't match their name: put right on the next run" if n else "", said
