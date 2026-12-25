#!/usr/bin/env python3
"""The songs that are on the USB twice, found here and made one only when the person says so: one row in the
Duplicates list (and the health check's banner), one Merge that asks first, one Undo.

  find    two kinds. The Crate's songs that are there a second time as an older copy outside its folder (a rekordbox
          export from before, under another name or bitrate), and the person's own that are there twice with the very
          same sound (samesound.py; how "copy": usb_dedupe.copies() says which one stays; how "spare": The Crate's
          own second copy, which no library lists). An older copy is the same
          recording by the very same sound (how "same"), or by all of these (how "sound"): the names say the same
          song, version and remixer (twins.py), the lengths are within GAP, and every quarter second of the two, lined
          up, is the same wave (proof()), with no word muted or added (word()). A mashup, a VIP or another cut fails that;
  leave   an older copy that holds something The Crate's can't take over stays, and is listed with why (why_not()):
          cues, loops, a beat grid set by hand or with another tempo, better sound. So do two of the person's own
          with different cues or grids, and any two with different ratings or colours or with cues that can't be read;
  merge   only the pairs that were on the page when it was confirmed (sure()), each looked at again: the same stick,
          neither file changed, the sound of the two read again and still the same. usb_dedupe.merge(): every
          playlist place passes to the copy that stays in every deck library, the other file goes to the USB's Trash;
  undo    usb_dedupe.undo: every file, row, playlist place, cue and beat grid as it was, while that Trash isn't
          emptied. While a merge that was cut short (the USB pulled, The Crate killed) waits for it, none of that
          merge's songs is offered or merged again: only its Undo still knows their places (partway()).

usb-twins.json, per stick: {"pairs": [{"extra", "keeper", "how", "name", "of"}], "left": [{"extra", "name", "why"}],
"undos": [{"name", "at", "pairs"}], "kept": [copies he put back with Undo: no longer brought up, only still
offered], "no": [those he wants to keep both of: not offered], "last": [those of the last "Keep both"],
"proofs": {...}, "todo": how many are still to listen to}. Runs in the analyser's Python:

  usb_twins.py merge|undo DIR USB      merge reads what was confirmed from its input ({"usb", "sure"}: view()); each
                                       line it prints is JSON: {"done", "of"} on the way, {"n", "left", "why"} last"""
import contextlib, fcntl, hashlib, json, os, struct, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

FILE = "usb-twins.json"
GAP = 0.15  # seconds two encodes of one recording may differ in length (an encoder pads the end)
SAME = 0.9  # how alike every quarter second has to be (1: the same wave; a mashup's or a VIP's worst is near 0)
FIRST = "the last merge stopped partway: press Undo first"
AWAY = "it was moved: put it back, then press Undo"
QUIET = 0.1  # (a quarter second under this much of the song's level is too soft to tell)
VOICE = (200, 2500)  # Hz: where a word is heard
LOUD, SOFT, ALONE = -11, -20, 12  # dB under the song: a word for sure, none for sure; and between, how far it stands out
BUDGET = 600  # seconds of listening in one health check; the next one goes on from there
LOSSLESS = (".flac", ".wav", ".aif", ".aiff")


# ---- what is kept ----

def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def record(dir, usb):
    import usbsongs
    return load(dir).get(usbsongs.ident(usb)) or {}


def change(dir, usb, do, who=None):
    """do(this stick's record), kept whole (a check and a merge may both be at it). who: the stick, when it may be
    out by now."""
    import usbsongs
    path = os.path.join(dir, FILE)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = load(dir)
        rec = d.setdefault(who or usbsongs.ident(usb), {})
        do(rec)
        usbsongs.jsave(path, d)
    return rec


def view(dir, usb):
    """What the page shows of it: {"n": how many can be merged, "new": of those, never put back by Undo, "names",
    "extras", "left": [[name, why]], "cut": [[name, extra]] whose merge stopped partway (only Undo is for those),
    "undo": how many the last merge can still put back, "bytes": the room the ones that go take, "usb" and "sure": this
    stick and those pairs, as merge() wants them back}; None with nothing to show."""
    import usbsongs
    rec = record(dir, usb)
    cut, stop = partway(dir, rec, usb)
    pairs, left, last = offered(rec, usb, stop), offered(rec, usb, stop, "left"), undoable(dir, rec, usb)
    if not (pairs or left or last):
        return None
    return {"n": len(pairs), "new": len(new(rec, pairs)), "names": [p["name"] for p in pairs],
            "extras": [p["extra"] for p in pairs], "left": [[p["name"], p["why"]] for p in left],
            "cut": [[p["name"], p["extra"]] for p in cut], "undo": len(last["pairs"]) if last else 0,
            "bytes": sum(max(0, p["of"][2]) for p in pairs), "usb": usbsongs.ident(usb), "sure": [sure(p) for p in pairs]}


def sure(p):
    """One pair as it was shown and confirmed: the file that goes, the one that stays, and what both were then."""
    return hashlib.sha1(json.dumps([p["extra"], p["keeper"], p["of"]]).encode()).hexdigest()[:12]


def offered(rec, usb, stop=(), kind="pairs"):
    """The pairs the row has (kind "left": those it only lists), without the ones a merge cut short holds (stop)."""
    no = set(rec.get("no") or [])
    return [p for p in rec.get(kind) or [] if p["extra"] not in no and os.path.isfile(usb + p["extra"]) and not waits(p, stop)]


def waits(p, stop):
    import usb_dedupe as ud
    return bool(stop) and any(ud.low(p[k]) in stop for k in ("extra", "keeper") if k in p)


def new(rec, pairs):
    """Of these, the ones never put back by Undo."""
    return {p["extra"] for p in pairs} - set(rec.get("kept") or [])


def keep_both(dir, usb, on=True):
    """× on the row: none of these is offered again (on False: the last press of it undone)."""
    import health

    def do(rec):
        no, stop = set(rec.get("no") or []), partway(dir, rec, usb)[1]
        row = {p["extra"] for k in ("pairs", "left") for p in offered(rec, usb, stop, k)} if on else ()
        if row:  # (a second click finds nothing: the first is still the one to undo)
            rec["last"] = sorted(row)
        rec["no"] = sorted(no | row if on else no - set(rec.get("last") or []))
    change(dir, usb, do)
    if on:
        health.settled(dir, "twins")


def merges(dir, rec):
    """The merges that have an Undo, newest first, each pair with what that knows of it: where its file went."""
    import usb_dedupe as ud
    for u in reversed(rec.get("undos") or []):
        own = ud.Undo.load(dir, u["name"])
        at = {p["extra"]: p for p in own.d["pairs"]} if own else {}
        pairs = [p | at[p["extra"]] for p in u["pairs"] if p["extra"] in at]
        if pairs:
            yield u | {"pairs": pairs}


def partway(dir, rec, usb):
    """The merges cut short that Undo hasn't put back yet: ([the pairs left halfway], {every song of those merges})."""
    import usb_dedupe as ud
    cut = [(u, [p for p in u["pairs"] if ud.cut(usb, p)]) for u in merges(dir, rec)]
    held = [p for u, ps in cut if ps for p in u["pairs"]]
    return [p for _, ps in cut for p in ps], {ud.low(p[k]) for p in held for k in ("extra", "keeper")}


def undoable(dir, rec, usb):
    """The merge that Undo puts back now: one cut short before any other, else the last."""
    import usb_dedupe as ud
    can = [u for u in merges(dir, rec) if ud.there(usb, u["pairs"])]
    return next((u for u in can if any(ud.cut(usb, p) for p in u["pairs"])), can[0] if can else None)


# ---- the same recording? ----

def agree(a, b):
    """The names say one song in one version ({"rel", "title", "artist"} each)."""
    import twins as t
    return bool(t._base(a)) and t._base(a) == t._base(b) and t._kind(a) == t._kind(b) and t.clean(a) == t.clean(b) \
        and (t._versions(a) == t._versions(b) or t._who(t._bare(a)) == t._who(t._bare(b)))


def named(path):
    import dj_analyze
    t = dj_analyze.tags(path)
    return [t.get("title") or "", t.get("artist") or "", t.get("length") or 0]


def proof(a, b):
    """How alike the least alike quarter second of two songs is, once lined up (swap.pcm's sound; an encoder starts a
    song a little later): 1 is the same wave, 0 when they don't line up or differ in length."""
    import numpy as np
    import swap
    late = swap.lined(a, b) if len(a) and abs(len(a) - len(b)) <= GAP * swap.RATE else None
    if late is None:
        return 0.0
    k, w = int(round(late * swap.RATE)), swap.RATE // 4
    a, b = a[max(0, -k):], b[max(0, k):]
    if word(a, b, late * swap.RATE - k):
        return 0.0
    level, n = float(np.sqrt((a ** 2).mean())), min(len(a), len(b)) // w
    a, b = (x[:n * w].reshape(n, w) for x in (a, b))
    a, b = (x - x.mean(1, keepdims=True) for x in (a, b))
    ea, eb = np.sqrt((a ** 2).mean(1)), np.sqrt((b ** 2).mean(1))
    loud = np.maximum(ea, eb) > level * QUIET
    r = ((a * b).mean(1) / (ea * eb + 1e-9))[loud]
    return round(max(0.0, float(r.min())), 3) if len(r) else 0.0


def word(a, b, late):
    """Does one of two lined-up songs have a word (or a gap for one) the other hasn't? What is left of the voice's
    range once the other's is taken off it, a quarter second at a time: loud by itself, or standing out from the rest
    of the song (what two encoders leave is much alike all along). late: the part of a sample b still starts later."""
    import numpy as np
    import swap
    n, w, h = min(len(a), len(b)), swap.RATE // 4, swap.RATE // 16
    size = 1 << int(np.ceil(np.log2(n + 64)))
    f = np.fft.rfftfreq(size) * swap.RATE
    band = 1 / (1 + np.exp((VOICE[0] - f) / 15)) / (1 + np.exp((f - VOICE[1]) / 60))

    def voice(x, late):
        return np.fft.irfft(np.fft.rfft(x[:n], size) * band * np.exp(-2j * np.pi * f / swap.RATE * late), size)[:n]

    def mean(z):
        c, i = np.concatenate([[0], np.cumsum(z)]), np.arange(0, n - w, h)
        return (c[i + w] - c[i]) / w
    x, y = voice(a, late), voice(b, 0)
    xx, yy, xy = mean(x * x), mean(y * y), np.maximum(mean(x * y), 0)
    left = 10 * np.log10(np.maximum(1e-12, np.maximum(*((p - xy ** 2 / (q + 1e-9)) / (p.mean() + 1e-9)
                                                        for p, q in ((xx, yy), (yy, xx))))))
    return bool(left.max() > LOUD or left.max() > SOFT and left.max() - np.percentile(left, 80) > ALONE)


def listen(extra, keeper, tool):
    """[how sure the two are one recording, whether the older one sounds better]."""
    import dj_analyze
    import swap
    x, y = dj_analyze.tags(extra), dj_analyze.tags(keeper)
    n, m = x.get("length") or 0, y.get("length") or 0
    if not n or not m or abs(n - m) > GAP or max(n, m) > swap.LONGEST:
        return [0.0, False]
    whole = lambda p: p.lower().endswith(LOSSLESS)
    better = not whole(keeper) and (whole(extra) or (x.get("bitrate") or 0) >= (y.get("bitrate") or 0) + 64)
    return [proof(swap.pcm(extra, tool), swap.pcm(keeper, tool)), better]


# ---- may this older copy go? ----

def tempos(a, b):
    """Why one beat grid can't stand for the other: (tempo, downbeat) each, None for one that changes."""
    if not a:
        return "its tempo changes along the song"
    return "" if b and any(abs(a[0] / b[0] / m - 1) < 0.003 for m in (0.5, 1, 2)) else "its beat grid has another tempo"


def why_not(decks, extra, keeper):
    """What the older copy holds that The Crate's can't take over ("" when it may go). Asked when it is found and
    again as it is merged."""
    import engine
    import gridedit
    import place
    import usb_dedupe as ud
    e, k = (ud.low(p[len(decks.usb):]) for p in (extra, keeper))
    why = decks.unfit(e, k)
    if why:
        return why
    x, y = ud.look(decks, extra), ud.look(decks, keeper)
    if x["unread"] or y["unread"]:
        return ud.UNREAD
    if x["cues"] or x["engine"] or ud.serato_own(extra)[1]:
        return "it has cues of its own"
    if x["serato"]:
        return "it has a beat grid of its own in Serato"
    if (x["grid"] and not y["grid"]) or (x["beat"] and not y["beat"]):
        return "only it has a beat grid"
    if x["grid"]:
        why = tempos(*(gridedit.pqtz_of(b"PMAI" + struct.pack(">I", 8) + i["grid"]) for i in (x, y)))
        if why:
            return why
    rb, eng = decks["rekordbox"] or decks["export.pdb"], decks["Engine DJ"]
    if rb and e in rb.rows:  # (rekordbox counts each change to a song's analysis: more than his others have)
        if not hasattr(decks, "usual"):
            ours = ud.low(place.folder(decks.usb, decks.dir)[len(decks.usb):]) + "/"
            n = Counter(r["edits"] for q, r in rb.rows.items() if not q.startswith(ours) and r["edits"] is not None)
            decks.usual = n.most_common(1)[0][0] if n else None
        n = rb.rows[e]["edits"]
        if decks.usual is not None and (x["grid"] if n is None else n > decks.usual):  # (None: export.pdb can leave it out)
            return "its beat grid was changed in rekordbox" if n else "its beat grid may have been changed in rekordbox"
    if x["beat"]:
        grids = [eng.con.execute("SELECT beatData FROM PerformanceData WHERE trackId = ?", (eng.rows[q]["id"],))
                 .fetchone()[0] for q in (e, k)]
        return "its beat grid was changed in Engine DJ" if engine.moved(grids[0]) else tempos(*map(engine.beat_read, grids))
    return ""


# ---- finding them ----

def find(dir, usb, crate, songs, listed, same, tool, stop=lambda: False, workers=3, tags=None, budget=BUDGET,
         own=(), spare=()):
    """songs: every song file on the USB; listed(path): a deck library names it; same: [[files with the very same
    sound]]; own: those of them outside The Crate's folder (crate: "" without one), the one to name first; spare:
    [(The Crate's own second copy that no library lists, the one that stays)]; tool: ffmpeg ("" without: only the very same sound is found); stop(): the USB was taken out; tags(path):
    [title, artist, length] of one no library has details of. Keeps and returns this stick's record."""
    import selfcheck
    import twins
    import usb_dedupe as ud
    import usbcopy
    import usbsongs
    who = usbsongs.ident(usb)
    rel = lambda p: p[len(usb):]
    inside = lambda p: bool(crate) and p.startswith(crate + "/")
    songs = [p for p in songs if listed(p)]
    ours, there = [p for p in songs if inside(p)], set(songs)
    found = {}  # {the older copy: (how sure, The Crate's, whether the older one is better, how)}
    for g in same:
        mine = sorted(p for p in g if p in there and inside(p))
        found.update({p: (2.0, mine[0], False, "same") for p in g if mine and p in there and not inside(p)})

    was = dict(record(dir, usb).get("proofs") or {})
    proofs, todo = {}, []
    if tool:
        rows = usbsongs.rb_rows(usb) or usbsongs.engine_rows(usb)

        def song(p):
            r = rows.get(usbsongs.nfc(rel(p)).lstrip("/"))
            if not r:
                r = dict(zip(("title", "artist", "secs"), (tags or named)(p) or ("", "", 0)))
            return {"rel": os.path.basename(p), "title": r["title"] or "", "artist": r["artist"] or "",
                    "secs": r["secs"] or 0}
        info = {p: song(p) for p in songs if p not in found}
        by = {}
        for p, s in info.items():
            if not inside(p):
                by.setdefault(twins._base(s), []).append(p)
        for k in ours if by else ():
            for e in by.get(twins._base(info[k]), ()):
                gap = abs(info[k]["secs"] - info[e]["secs"]) if info[k]["secs"] and info[e]["secs"] else 0
                if gap <= 2 and agree(info[k], info[e]):
                    key, now = rel(k) + "\n" + rel(e), [*usbcopy.stat(k), *usbcopy.stat(e)]
                    if (was.get(key) or [None])[0] == now:
                        proofs[key] = was[key]
                    else:
                        todo.append((e, k, key, now))

    def heard(job):
        e, k, key, now = job
        try:
            return key, [now, *listen(e, k, tool)]
        except (OSError, ValueError, RuntimeError):  # (one that can't be read isn't the same: nothing is offered)
            return key, None if stop() else [now, 0.0, False]
    end = time.time() + budget
    with ThreadPoolExecutor(workers) as pool:
        while todo and time.time() < end and not stop():
            some, todo = todo[:24], todo[24:]
            proofs.update({key: got for key, got in pool.map(heard, some) if got})
            change(dir, usb, lambda rec: rec.update(proofs=proofs), who)
    if stop():
        return {}
    for key, (_, sure, better) in proofs.items():
        k, e = (usb + p for p in key.split("\n"))
        if sure >= SAME and (e not in found or (sure, k) > found[e][:2] and found[e][3] != "same"):
            found[e] = (sure, k, better, "sound")

    def pair(e, k, how):
        return {"extra": rel(e), "keeper": rel(k), "how": how, "name": selfcheck.song_name(k),
                "of": [*usbcopy.stat(k), *usbcopy.stat(e)]}
    pairs, left, have, decks = [], [], {}, ud.Decks(dir, usb, look=True)

    def offer(e, k, how):
        why = ud.clash(decks, e, k, have)
        if why:
            left.append({"extra": rel(e), "name": selfcheck.song_name(k), "why": why})
        else:
            pairs.append(pair(e, k, how))
        return not why
    try:
        if decks.why:  # (a library that can't be read whole: nothing new is offered on this stick now)
            return {}
        for e, (_, k, better, how) in sorted(found.items()):
            name = selfcheck.song_name(k)
            why = "it has better sound" if better else why_not(decks, e, k)
            if why:
                left.append({"extra": rel(e), "name": name, "why": why})
            else:
                offer(e, k, how)
        goes = {usb + p["extra"]: usb + p["keeper"] for p in pairs}
        for g in own:  # (what is left of the person's own, twice with the very same sound)
            g = [p for p in g if p not in goes]
            two, no = ud.copies(decks, g) if len(g) > 1 else ((), ())
            two = [(e, k) for e, k in two if offer(e, k, "copy")]
            goes.update(two)
            left = [l for l in left if usb + l["extra"] not in goes]
            left += [{"extra": rel(p), "name": selfcheck.song_name(p), "why": w} for p, w in no
                     if rel(p) not in {l["extra"] for l in left}]
        for e, k in spare:
            while k in goes:
                k = goes[k]
            if e not in goes and e != k:
                offer(e, k, "spare")
    finally:
        decks.close()

    def keep(rec):
        there = lambda extra: os.path.isfile(usb + extra)  # (one merged while this was listening is gone)
        undos = [u for u in rec.get("undos") or [] if any(ud.needed(usb, m["pairs"]) for m in merges(dir, {"undos": [u]}))]
        new = dict(label=os.path.basename(usb.rstrip("/")), at=int(time.time()), proofs=proofs, todo=len(todo), left=left,
                   pairs=[p for p in pairs if there(p["extra"])],
                   **{k: [e for e in rec.get(k) or [] if there(e)] for k in ("kept", "no")})
        if not ud.pulled(usb, who):  # (taken out by now: nothing on it is there, and nothing of it is gone)
            rec.update(new, undos=undos)
    return change(dir, usb, keep, who)


# ---- the button, and its Undo ----

def may(dir, usb, what):
    import usb_ask
    import usbroles
    vol = os.path.dirname(usb.rstrip("/"))
    return usbroles.guard(dir, usb, what, vol, role="main") and usb_ask.ready(dir, usb)


def merge(dir, usb, shown, step=lambda done, of: None):
    """The pairs that were confirmed made one (shown: {"usb", "sure"} of the view() that was on the page; a pair found
    since, or that isn't what it was then, waits for the next time it is asked; so does one that a merge cut short
    still holds): {"n": how many, "left": [[name, why]], "why": why nothing was done}."""
    import health
    import samesound
    import usb_dedupe as ud
    import usbcopy
    import usbsongs
    nothing = lambda why: {"n": 0, "left": [], "why": why}
    who = usbsongs.ident(usb)
    if who != shown.get("usb"):
        return nothing("this is another USB now")
    if not may(dir, usb, "Merging songs"):
        return nothing("this isn't your main USB")
    yes = set(shown.get("sure") or ())
    rec = record(dir, usb)
    cut, stop = partway(dir, rec, usb)
    pairs = {usb + p["extra"]: p for p in offered(rec, usb, stop) if sure(p) in yes}
    held = {p["extra"]: p["name"] for p in [*cut, *offered(rec, usb)] if sure(p) in yes and waits(p, stop)}
    if not pairs:
        return nothing(FIRST if held else "the list changed: look at it again")
    heard, n = {}, iter(range(1, len(pairs) + 1))

    def sound(p):
        if p not in heard:
            heard[p] = samesound.prints(p)[0]
        return heard[p]

    def check(decks, e, k):
        step(next(n), len(pairs))
        how = pairs[e]["how"]
        try:
            if pairs[e]["of"] != [*usbcopy.stat(k), *usbcopy.stat(e)] or how != "sound" and sound(e) != sound(k):
                return ud.CHANGED
        except (OSError, ValueError):
            return "it couldn't be read"
        if how == "spare":
            return ud.CHANGED if decks.held(ud.low(e[len(usb):]))[0] else ""
        if how != "copy":
            return why_not(decks, e, k)
        # (all that go to this one, together: two of them may have been given different cues since)
        two, no = ud.copies(decks, [k, *(x for x, p in pairs.items() if p["how"] == "copy" and usb + p["keeper"] == k)])
        return "" if (e, k) in two else dict(no).get(e, ud.CHANGED)
    began = []

    def begun(undo):  # (before anything is written: a merge cut short has its Undo on the page)
        began.append(undo.name)
        change(dir, usb, lambda rec: rec.setdefault("undos", []).append({"name": undo.name, "at": int(time.time()),
               "pairs": [pairs[usb + p["extra"]] for p in undo.d["pairs"]]}), who)
    try:
        got = ud.merge(dir, usb, [(e, usb + p["keeper"]) for e, p in pairs.items()], check,
                       {e for e, p in pairs.items() if p["how"] != "sound"}, who, begun)
    except Exception as x:
        print(f"{type(x).__name__}: {x}", file=sys.stderr)
        got = {"done": [], "unsure": [], "undo": "", "why": f"every library was put back as it was ({type(x).__name__})"}
    done, left = {e for e, _ in got["done"]}, dict(got["unsure"])
    if done or left or began:
        u = ud.Undo.load(dir, got["undo"]) if got["undo"] else None
        bins = {usb + p["extra"]: p["trash"] for p in u.d["pairs"]} if u else {}

        def settle(rec):
            rec["undos"] = [u for u in rec.get("undos") or [] if u["name"] not in began]
            rec["pairs"] = [p for p in rec.get("pairs") or [] if usb + p["extra"] not in done | set(left)]
            rec["left"] = (rec.get("left") or []) + [
                {"extra": pairs[e]["extra"], "name": pairs[e]["name"], "why": w} for e, w in left.items()]
            if got["undo"]:
                rec.setdefault("undos", []).append({"name": got["undo"], "at": int(time.time()), "pairs": [
                    pairs[e] | {"trash": bins[e]} for e in sorted(bins)]})
        change(dir, usb, settle, who)
        if done or left or got["undo"]:
            health.settled(dir, "twins")
    return {"n": len(done), "left": [[pairs[e]["name"], w] for e, w in left.items()] + [[name, FIRST] for name in held.values()],
            "why": got["why"]}


def undo(dir, usb):
    """The last merge put back: {"n": how many songs, "gone": how many the Trash no longer has, "why"}, and "left":
    [[name, why]] when one has to be put in its place first."""
    import usb_dedupe as ud
    if not may(dir, usb, "Undo"):
        return {"n": 0, "gone": 0, "why": "this isn't your main USB"}
    rec = record(dir, usb)
    u = undoable(dir, rec, usb)
    if not u:
        moved = any(ud.needed(usb, m["pairs"]) for m in merges(dir, rec))
        return {"n": 0, "gone": 0, "why": AWAY if moved else "the USB's Trash was emptied"}
    got = ud.undo(dir, usb, u["name"])
    away = {p[len(usb):] for p in got.get("away") or ()}
    if not got["why"]:
        back = {p[len(usb):] for p in got["back"]}

        def settle(rec):
            rec["undos"] = [x if x["name"] != u["name"] else x | {"pairs": [p for p in x["pairs"] if p["extra"] in away]}
                            for x in rec.get("undos") or [] if x["name"] != u["name"] or away]
            rec["pairs"] = [p for p in rec.get("pairs") or [] if p["extra"] not in back] + [
                {a: b for a, b in p.items() if a not in ("trash", "back")} for p in u["pairs"] if p["extra"] in back]
            rec["left"] = [p for p in rec.get("left") or [] if p["extra"] not in back]
            rec["kept"] = sorted({*(rec.get("kept") or []), *back})
        change(dir, usb, settle)
    return {"n": len(got["back"]), "gone": len(got["gone"]), "why": got["why"]} | (
        {"left": [[p["name"], AWAY] for p in u["pairs"] if p["extra"] in away]} if away else {})


if __name__ == "__main__":
    how, dir_, usb_ = sys.argv[1:4]
    tell = lambda d: print(json.dumps(d, ensure_ascii=False), flush=True)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            on = lambda done, of: print(json.dumps({"done": done, "of": of}), file=sys.__stdout__, flush=True)
            said = merge(dir_, usb_, json.load(sys.stdin), on) if how == "merge" else undo(dir_, usb_)
        tell(said)
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        tell({"n": 0, "left": [], "why": f"it stopped partway ({type(e).__name__})"})
        sys.exit(1)
