"""Cues a deck import changed by mistake, and putting them back (the Library page's "The <date> deck import moved
cues on N songs", its one button Put them back).

Before PR 263, a run that read the USB took a deck's save of the same cues (a few ms later on an MP3, the deck's own
colour, rounding) for edits of yours and brought it into every library: Dec 21, 16:20, 1,140 of Michael's songs. It
also mixed one library's time with another's name (You Got Me's F), took a stale copy of a cue over a newer one, and
beat edits made in the Cue Editor the same run. cues.py no longer does any of it; this heals what a run before did,
for any library: worked out from that run's history (cues-history.json: each cue before and after it) against the
shared cues now.

plan(): read only, for the alert and its confirm. Per song of the newest such run (hidden ones left out): each cue
that run changed and nothing changed since, as it was before (a deck's re-save, an older copy, a mix of two) or as you
set it in the Cue Editor that run (it lost); a cue the run only added stays (the deck really had it), but for an add
that was a re-save of a cue the USB already had, which goes back to the USB's. Where only the run's own record shows
the mix (mixed(): both of the USB's libraries held that time under another name just before it), that cue goes back
and the song gets nothing else. A song with no re-saved, older or mixed cue is left as it is. Untouched songs (no cues
of yours, a lone 1.1 aside) also get The Crate's own cues back in song order and their waiting parts in empty pads
(smartcues refill).
Apart from that list, unticked, they go only when he ticks them:
- "Moved together by the deck": songs a deck's save moved every cue on by one sample count with the grid as it was
  (a Prime 4, Dec 21 04:45), back to the last library The Crate wrote or backed up before that save (engine.backup's
  copies, the iCloud backups), field by field, never a cue set since. Once that copy is pruned (engine.backup keeps
  20), the run's own record of the song shows the same save; and each save worked out once is kept in cue-mend.json,
  so no pruning drops it again.
- "Set by you on a deck": a song with a cue moved on a deck by hand (a new spot or name, a fine-tune: not one move of
  them all), its other cues too: what he set there is his (You Got Me's A, B, F and G, set on a Prime 4 on Dec 21).
  A mix that run's own record proves is no such cue.

mend(): with rekordbox and Engine DJ closed and the USB in, through cues.sync (each library backed up first, one run
in the history: the page's Undo puts all of it back, the songs' smart cue notes too). Standard library only."""
import contextlib, fcntl, functools, hashlib, json, os, shutil, subprocess, threading, time

import cues

FILE = "cue-mend.json"   # {"hidden": [run times]: the gray X, "doing": {"pid", "n"}, "done": {"run", "at", "line", "n"},
#                          "failed": {"run", "line"}, "undone": {"at", "line"}, "left": {run: [songs left out]},
#                          "deck_left": {run: [songs whose deck-moved cues he left out]},
#                          "deck_proof": {run: {song: a deck's save of it, as _deck_plan worked it out}}}
DECKS = "usbanlz@", "usbdb@", "engine@"
CHANGED = "The list changed. Look it over again, then press Put them back."
DB = "Engine Library/Database2/m.db"
SHIFT_MAX = 80  # ms: a deck that reads a song again can move every cue on it by its decoder's start (a Prime 4, Dec 21:
#                 1,187 samples, 27 ms), never by a beat; a hand moving all of a song's cues alike moves them more
_memo, _side, _libs, _keep = {}, threading.Lock(), {}, threading.Lock()


def _load(path, empty):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def _offs(dir):
    """Each MP3's measured start (mp3clock.py), in seconds, as cues.CLOCK holds it."""
    out = {}
    for rel, v in (_load(os.path.join(dir, "mp3-clock.json"), {}) or {}).items():
        if isinstance(v, dict) and isinstance(v.get("off"), (int, float)) and not v.get("why"):
            out[cues.nfc(rel)] = float(v["off"])
    return out


def _near(rel, a, b, clock, shift=None):
    """a is b as a deck saved it again: its rounding, or later by just that MP3's start (a deck plays it from there,
    never earlier), and by as much as the song's other cues that run moved (shift). Any other move is a hand's."""
    if a is None or b is None:
        return a is None and b is None
    d = a - b
    if abs(d) <= cues.SAME_MS:
        return True
    return rel in clock and abs(d - clock[rel]) <= cues.SAME_MS and (shift is None or abs(d - shift) <= cues.SAME_MS)


def shift_of(rel, pairs, clock):
    """How much a deck's save moved this song's cues that run: the middle one of the moves that match its MP3's start
    (pairs: [(now, before)] of the same cue), None when none does."""
    if rel not in clock:
        return None
    ds = sorted(n["ms"] - b["ms"] for n, b in pairs if n and b and (n.get("name") or "") == (b.get("name") or "")
                and abs(n["ms"] - b["ms"] - clock[rel]) <= cues.SAME_MS)
    return ds[len(ds) // 2] if ds else None


@functools.lru_cache(4096)  # (the same few colours, asked tens of thousands of times for one look at the page)
def _code(c):
    return cues.nearest(c, {k: cues.HOT[k] for k in cues.MENU})


@functools.lru_cache(4096)
def _memory(c):
    return cues.nearest(c, dict(enumerate(cues.MEMORY)))


def _forms(key, v):
    """The colours a deck's save of cue v can come back as: its own, its rekordbox code's, the deck's for that code
    (DECK), and for none the pad's default on the decks."""
    hot, c = key.startswith("hot:"), v.get("color")
    out = {c}
    if c:
        if hot:
            out.add(cues.HOT[_code(c)])
        for d, m in cues.DECK.items():
            if m == c or hot and _code(m) == _code(c):
                out |= {d, cues.HOT[_code(d)]}
    elif hot:
        i = cues.letter(key)
        for d in (cues.DECK_DEFAULT[i], cues.ENGINE_DEFAULT[i]):
            out |= {d, cues.HOT[_code(d)]}
    return out


def resaved(rel, key, v, ref, clock, shift=None):
    """True when v is ref as a deck saved it again: the same name, the same spot (its rounding, an MP3's start, the
    way the song's other cues moved: _near), a colour a deck gives it."""
    if not v or not ref or (v.get("name") or "") != (ref.get("name") or ""):
        return False
    if not _near(rel, v["ms"], ref["ms"], clock, shift) or (v.get("end") and ref.get("end")
                                                             and not _near(rel, v["end"], ref["end"], clock, shift)):
        return False
    a, b = v.get("color"), ref.get("color")
    if a in _forms(key, ref) or b in _forms(key, v):
        return True
    if a and b:
        return _code(a) == _code(b) if key.startswith("hot:") else _memory(a) == _memory(b)
    return False


def judge(rel, key, now, was, older, pre, clock, shift=None):
    """What a run did to one cue: "shift" (a deck's re-save of it, or of the USB's own when the run only added it),
    "old" (an older copy of it), "mixed" (one library's time or name with another's: every part that changed is
    one an earlier copy had, or a deck's nameless copy), "moved" (a new spot or name, however small: yours, kept), or
    None (an add, or no change). shift: shift_of() the song. Returns (kind, the cue it goes back to)."""
    if now == was or now is None:
        return None, None
    if was is None:  # (the run added it: the deck had it, but for a copy of the USB's own a few ms off)
        if pre is not None and pre != now and resaved(rel, key, now, pre, clock, shift):
            return "shift", pre
        return None, None
    if resaved(rel, key, now, was, clock, shift):
        return "shift", was
    if any(resaved(rel, key, now, o, clock, shift) for o in older):
        return "old", was
    changed = [f for f in ("ms", "end", "name", "color") if not _same(rel, f, now, was, clock, shift)]
    if not changed:
        return None, None  # (every part as it was: nothing to put back)
    if all(_stale(rel, key, f, now, older, clock, shift) for f in changed):
        return "mixed", was  # (each part that changed is one a library had before: its time with another's name)
    if was.get("name") and not now.get("name") and _stale(rel, key, "color", now, (), clock) \
            and _stale(rel, key, "ms", now, older, clock, shift):
        return "old", was  # (a nameless copy in a deck's colour, at a spot the cue had, over a named cue: a deck
        #                    keeps a name it moves; one at a new spot is a cue set there by hand, You Got Me's B)
    return "moved", was  # (a new spot or name, a fine-tune on a deck in its own colour too: yours)


def _timed(v):
    """v is a cue with its time (a record cut short or edited by hand may hold anything)."""
    return isinstance(v, dict) and isinstance(v.get("ms"), (int, float))


def mixed(rel, key, was, cs, clock):
    """The cue a run made of two (cs: its changes to it), as it left it, or None: an older copy's time under this Mac's
    name ("Build-up 1 (31.1)" at bar 34). Proved by that run's own record alone: just before it this Mac held the cue
    as it was, name and time, and both of the USB's libraries, Engine and rekordbox (no one hand sets both), held it
    at the new time under one other name. That time under the cue's own name anywhere, or under none, is a move."""
    name = lambda v: v.get("name") or ""  # noqa: E731
    at = lambda a, b: _near(rel, a["ms"], b["ms"], clock) or _near(rel, b["ms"], a["ms"], clock)  # noqa: E731
    held = [c for c in cs if isinstance(c.get("place"), str) and _timed(c.get("old")) and _timed(c.get("new"))]
    mac = next((c for c in held if c["place"] == "mac"), None)
    if not _timed(was) or not mac or not name(was):
        return None
    old, new = mac["old"], mac["new"]
    if not name(old) == name(new) == name(was) or abs(old["ms"] - was["ms"]) > cues.SAME_MS or at(new, was):
        return None
    there = [c for c in held if c["place"].startswith(DECKS) and at(c["old"], new)]
    if len({c["place"].startswith("engine@") for c in there}) < 2 or len({name(c["old"]) for c in there}) != 1 \
            or name(there[0]["old"]) in ("", name(was)):
        return None
    parts = [old] + [c["old"] for c in there]  # (its loop's end and its colour one of theirs too: none set there)
    if not any(_near(rel, new.get("end"), v.get("end"), clock) for v in parts) \
            or not any(new.get("color") in _forms(key, v) for v in parts):
        return None
    return new


def _as_left(key, left, now):
    """The cue is still exactly as that run left it, but for a deck's form of its colour (no run says which it was)."""
    return bool(now) and all((now.get(f) or None) == (left.get(f) or None) for f in ("ms", "end", "name")) \
        and (now.get("color") in _forms(key, left) or left.get("color") in _forms(key, now))

def _same(rel, f, a, b, clock, shift=None):
    return _near(rel, a.get(f), b.get(f), clock, shift) if f in ("ms", "end") else (a.get(f) or None) == (b.get(f) or None)


def _stale(rel, key, f, now, older, clock, shift=None):
    """True when part f of now is one an earlier copy of the cue had, or (a colour) one a deck gives it."""
    if any(_same(rel, f, now, o, clock, shift) for o in older):
        return True
    return f == "color" and key.startswith("hot:") and bool(now.get("color")) and (
        now["color"] in cues.DECK or now["color"] in cues.DECK_DEFAULT + cues.ENGINE_DEFAULT)


def _day(stamp):
    try:
        t = time.strptime(stamp[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return ""
    return f"{time.strftime('%b', t)} {t.tm_mday}"


def _show(key, v):
    """One cue in plain words for the confirm: "A 0:33.2 Drop 1 (21.1)"."""
    pad = key[4:] if key.startswith("hot:") else "Memory"
    if v is None:
        return f"{pad} empty"
    return " ".join(x for x in (pad, cues.when(v["ms"]), v.get("name") or "") if x)


def _what(kind, cur, to):
    """What going back changes, in a few words: "51 ms earlier, no colour", "as you set it", "taken off"."""
    if to is None:
        return "taken off"
    if kind != "shift":
        return "as you set it"
    out, d = [], (cur or {}).get("ms", to["ms"]) - to["ms"]
    if d:
        out.append(f"{abs(d)} ms {'earlier' if d > 0 else 'later'}")
    if (cur or {}).get("color") != to.get("color"):
        out.append("its colour" if to.get("color") else "no colour")
    return ", ".join(out) or "as it was"


def _songs(dir):
    try:
        import smartedit
        return smartedit.load(dir).get("songs") or {}
    except Exception:
        return {}


def _pending(dir):
    try:
        import cueedit
        return set(cueedit.pending(dir) or {})
    except Exception:
        return set()


def _untouched(rel, song, truth):
    """No cues of yours in the song (a lone one on 1.1 aside), judged on its shared cues."""
    import smartedit
    try:
        return smartedit.none_own(cues.smart_own(rel, song, [], truth), smartedit.ids(song), song.get("down"),
                                  song.get("bar"))
    except Exception:
        return False


def _waiting(song):
    """The song's worked-out parts that never went on a pad, when a run took its fill off (Bones, Dec 21: its own
    cues re-saved a few ms off looked like his, so Build-up 2 to Drop 2 never went in)."""
    import smartedit
    if not song.get("wf") or song.get("fill") or song.get("filled") or "put" not in song or not song.get("bar"):
        return []
    put = set(song["put"])
    return sorted(p["id"] for p in smartedit.ids(song) if p["id"] not in put and not smartedit.his(song, p))


def _order(rel, song, truth):
    try:
        return bool(cues.smart_order(song, "mac", rel, truth, lift=True))
    except Exception:
        return False


def _toned(run, c):
    """Whether a change of that run is only The Crate giving the cue its part's colour (cues.tint)."""
    old, new = c.get("old"), c.get("new")
    return c["key"] in ((run.get("tinted") or {}).get(c["rel"]) or {}) and bool(old and new) and \
        {**old, "color": None} == {**new, "color": None}


def _later(runs, i):
    """What the runs after run i changed: its (song, cue)s, the songs worked out again or put back since, and the cues
    whose colour alone The Crate changed since, to their part's (cues.tint): {(song, cue): [colour before, after]}."""
    later, tints = set(), {}
    for r in runs[i + 1:]:
        if r.get("undone"):
            continue
        for rel, ks in (r.get("tinted") or {}).items():
            for k, (_, c) in ks.items():
                was = ((r.get("truth") or {}).get(rel) or {}).get(k) or {}
                tints[rel, k] = [tints.get((rel, k), [was.get("color")])[0], c]
        later |= {(c["rel"], c["key"]) for c in r.get("changes") or () if not _toned(r, c)}
    later_songs = {rel for r in runs[i + 1:] if not r.get("undone")
                   for rel in set(r.get("redone") or {}) | set((r.get("mend") or {}).get("cues") or {})
                   | set((r.get("mend") or {}).get("notes") or {})}
    return later, later_songs, tints


def _copies(dir, name):
    """The USB's Engine libraries The Crate itself kept, newest first: [(as of, path)]. Its copy before each write of
    its own (engine.backup: dj-backups/<USB>-m-<time>.db) and each plug-in backup (backup.py: on this Mac or in iCloud
    Drive; one in your own cloud isn't read from here, nor one with changes still in its -wal)."""
    import backup
    if not name:
        return []
    out, seen = [], set()
    folder = os.path.join(dir, "dj-backups")
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    for f in names:
        if f.startswith(name + "-m-") and f.endswith(".db"):
            try:
                t = time.mktime(time.strptime(f[len(name) + 3:][:15], "%Y%m%d-%H%M%S"))
            except ValueError:
                continue
            out.append((t, os.path.join(folder, f)))
    for snap in backup.snaps(dir, name):
        if snap.get("place") == "own" or snap.get("ok") is False:
            continue
        files = backup.files_of(dir, name, snap["id"])
        row, wal = files.get(DB), files.get(DB + "-wal")
        if not isinstance(row, list) or len(row) < 2 or (isinstance(wal, list) and wal and wal[0]):
            continue
        same = (row[3] if len(row) > 3 else "", row[0], row[1])  # (a library that didn't change: once, its newest)
        if same not in seen:
            seen.add(same)
            out.append((snap["when"], backup.spot(dir, name, snap["id"], DB, row)))
    return sorted(out, reverse=True)


def _lib(path):
    """One kept Engine library, read only: (its uuid, {path: (track id, rate, quickCues, beatData)}), None when it
    can't be read (one in iCloud Drive is brought onto this Mac first)."""
    import backup, sqlite3, struct, urllib.parse
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_size, st.st_mtime_ns)
    if key in _libs:
        return _libs[key]
    if not backup.local(path) and not backup.fetch(path):
        return None
    got = None
    try:
        con = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro&immutable=1", uri=True)
        try:
            uuid = (con.execute("SELECT uuid FROM Information").fetchone() or [""])[0]
            rows = {}
            for tid, p, td, qc, bd in con.execute(
                    "SELECT t.id, t.path, p.trackData, p.quickCues, p.beatData FROM Track t "
                    "JOIN PerformanceData p ON p.trackId = t.id"):
                try:
                    rate = struct.unpack(">d", cues.unz(td)[:8])[0] if td else 0.0
                except Exception:
                    rate = 0.0
                if p and rate and qc:
                    rows[cues.nfc(p)] = (tid, rate, qc, bd)
            got = (uuid, rows)
        finally:
            con.close()
    except Exception:
        got = None
    if len(_libs) > 40:
        _libs.clear()
    _libs[key] = got
    return got


def _track(rows, rel):
    """The one track of a kept library that is this song (by its place on the USB), None for none or two."""
    tail = "/" + cues.nfc(rel)
    hit = [v for p, v in rows.items() if p.endswith(tail)]
    return hit[0] if len(hit) == 1 else None


def _pads(qc):
    try:
        return {i: (label, pos) for i, (label, pos, color) in enumerate(cues.quick_parse(qc)[0][:8])
                if not (pos == -1.0 and color == bytes(4))}
    except Exception:
        return None


def _by_copies(rel, was, off, libs, at):
    """A deck's own save that moved every cue on the song by one sample count, its grid untouched (a Prime 4's, Dec 21
    04:45: every hot cue 1,187 samples earlier, A before the song's start), taken in by the run at time at (was: the
    song's cues before it), as the Engine libraries The Crate itself kept show it (libs: _copies()): the last one before
    that save must hold just was. Returns (the save, gone): the save {"was": {key: ms before}, "left": {key: ms as it
    left it}, "n": cues it moved, "save": [the copies before and after it, the move in samples], "rate"}, None when it
    wasn't that save (a fine-tune of a cue or two, a grid moved, a cue taken off, another library); gone: no copy kept
    holds the song as it was just before it (none from before it, or the one before it from before The Crate last set
    the song: Dec 22, Levity's Paper Planes, its copy from Dec 15 before its cues were named), and nothing showed it
    wasn't one: the run's own record says (_by_history)."""
    first, after, before = int(round(off * 1000)), None, None
    for t, path in libs:
        if t > at:
            continue
        lib = _lib(path)
        row = _track(lib[1], rel) if lib else None
        if row is None:
            continue
        if after is None:
            after = (lib[0], row, path)
        elif (lib[0], row[0]) != (after[0], after[1][0]):
            return None, False  # (another library, or the song under another id: not one to compare)
        elif row[2] != after[1][2]:
            before = (row, path)
            break
    if not before:
        return None, True
    (before, was_at), rate = before, after[1][1]
    a, b = _pads(after[1][2]), _pads(before[2])
    ms = lambda pos, r=rate: max(cues.eng_ms(pos, r, off), first)  # (as The Crate reads it: never before the start)
    name = lambda i, label: "" if label == f"Cue {i + 1}" else label or ""  # (a pad with none: Engine's "Cue 2")
    keys = {i: f"hot:{cues.LETTERS[i]}" for i in b or ()}
    if not b or any(not was.get(k) or name(i, b[i][0]) != name(i, was[k].get("name"))
                    or abs(ms(b[i][1], before[1]) - was[k]["ms"]) > 1 for i, k in keys.items()):
        return None, True  # (that copy isn't the song as the run found it, named or timed otherwise: its record says)
    if not a or len(b) < 2 or set(b) - set(a) or before[1] != rate or before[3] != after[1][3]:
        return None, False  # (a cue the save took off, the song read at another rate, its grid moved: not a plain move)
    ds = [a[i][1] - b[i][1] for i in b]
    d = sorted(ds)[len(ds) // 2]
    if any(a[i][0] != b[i][0] for i in b) or any(abs(x - d) > 1 for x in ds) \
            or not cues.SAME_MS < abs(d) / rate * 1000 <= SHIFT_MAX or abs(d / rate * 1000 - first) <= cues.SAME_MS:
        return None, False  # (nor one later by just the MP3's start: a re-save, the run's own plan puts it back)
    return {"was": {k: was[k]["ms"] for k in keys.values()}, "left": {k: ms(a[i][1]) for i, k in keys.items()},
            "n": len(b), "save": [was_at, after[2], d], "rate": rate}, False


def _nearest(libs, rel, at):
    """The song in the kept Engine library nearest in time to at, None when none holds it."""
    for t, path in sorted(libs, key=lambda x: abs(x[0] - at)):
        lib = _lib(path)
        row = _track(lib[1], rel) if lib else None
        if row is not None:
            return row
    return None


def _by_history(rel, was, cs, off, row, stamp):
    """The same save, from the run's own record of the song when The Crate no longer keeps an Engine library from
    before it (engine.backup keeps its newest 20; Dec 22: John Summit's DON'T BELIEVE IT, 27 ms early with nothing to
    put it back): every cue the song had (was, but for one the run only added) moved by one count of ms in each library
    the run wrote (cs: its changes by cue), none set in the Cue Editor or read from Engine's own, a cue it put before
    the song's start at the start; not later by just the MP3's start (a re-save: plan()'s own); row: the song in the
    kept library nearest the run, its grid still as the deck analysed it (engine.analysed). Returns the save as
    _by_copies() does, None when the record doesn't show just that."""
    import engine
    if row is None or not row[1] or not engine.grid_as_analysed(row[3]):
        return None
    first = int(round(off * 1000))
    adds = {k for k, c in cs.items() if c and all(x.get("old") is None for x in c)}
    base = sorted(k for k, v in was.items() if k.startswith("hot:") and v and k not in adds)
    if len(base) < 2:
        return None
    left = {}
    for k in base:
        c = cs.get(k) or []
        if any(x.get("place") == "page" or str(x.get("place")).startswith("engine@") or not x.get("old")
               or not x.get("new") or (x["old"].get("name") or "") != (x["new"].get("name") or "")
               or abs(x["old"]["ms"] - was[k]["ms"]) > 1 for x in c):
            return None
        news = [x["new"]["ms"] for x in c]
        if news and max(news) - min(news) > 1:
            return None
        left[k] = news[0] if news else None
    ds = sorted(left[k] - was[k]["ms"] for k in base if left[k] is not None and left[k] != first)
    if not ds:
        return None
    d = ds[len(ds) // 2]
    if any(abs(x - d) > 1 for x in ds) or not cues.SAME_MS < abs(d) <= SHIFT_MAX or abs(d - first) <= cues.SAME_MS:
        return None
    for k in base:
        if left[k] is None or left[k] == first:  # (a cue it put before the song's start: at the start)
            if not (d < 0 and was[k]["ms"] + d <= first + 1):
                return None
            left[k] = first
    rate = float(row[1])
    return {"was": {k: was[k]["ms"] for k in base}, "left": left, "n": len(base),
            "save": ["run", stamp or "", d * rate / 1000], "rate": rate}


def _proof_ok(pr):
    """A save as cue-mend.json keeps it, whole (a hand-edited file aside)."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    try:
        return isinstance(pr, dict) and all(isinstance(pr.get(f), dict) and pr[f] for f in ("was", "left")) \
            and set(pr["left"]) == set(pr["was"]) and all(isinstance(k, str) and k.startswith("hot:") and num(v)
                                                          for f in ("was", "left") for k, v in pr[f].items()) \
            and num(pr.get("n")) and num(pr.get("rate")) and pr["rate"] > 0 \
            and isinstance(pr.get("save"), list) and len(pr["save"]) == 3 and num(pr["save"][2])
    except Exception:
        return False


def _alike(p, q):
    """Two songs' saves are the same one: the same two copies and move, or (from a run's own record) the same move."""
    if p["save"][0] != "run" and q["save"][0] != "run":
        return p["save"][:2] == q["save"][:2] and abs(p["save"][2] - q["save"][2]) <= 1
    return abs(p["save"][2] / p["rate"] - q["save"][2] / q["rate"]) * 1000 <= 1.5


def _on_beat(far, cur, to):
    """The cue to go back to, but where cur is now when that is on a beat of the song's grid and to is on none: only
    its colour or name goes back (cur itself when nothing else changed). far: cues.from_beat(), None for no grid."""
    if far and cur and to and abs(cur["ms"] - to["ms"]) > cues.SAME_MS \
            and far(cur["ms"]) <= cues.ON_BEAT < far(to["ms"]):
        return cues.clean({**to, "ms": cur["ms"], "end": cur.get("end")})
    return to


def _fix_of(rel, pr, now, later=(), far=None):
    """What going back to before that save changes now: {key: the cue with its time as it was}, only the time, only a
    cue still as the save left it (one set since stays, and so does one on the beat now: _on_beat())."""
    fix = {}
    for k, w in pr["was"].items():
        cur, at = now.get(k), pr["left"].get(k)
        if cur and at is not None and (rel, k) not in later and abs(at - cur["ms"]) <= 1 and cur["ms"] != w:
            to = cues.clean({**cur, "ms": int(w)})
            if _on_beat(far, cur, to) is to:
                fix[k] = to
    return fix


def _deck_plan(dir, runs, i, state, songs, pend, offs, plan, out=(), kept=None, grids=None):
    """The songs of run i a deck's own save moved together (_by_copies, else _by_history): ([song], each cue with the
    time it goes back to; {song: its save, to keep}). plan: run i's own plan ({rel: song}): a cue it puts back stays its
    own, so a song of it is here only for the cues it keeps as they are. out: songs he left out of it. kept: the saves
    cue-mend.json holds for the run, worked out before (they stay proved once their copies and record are pruned). A
    save moving no more than two cues on a song must have moved another song by just as much: a fine-tune of a song's
    only two cues alike is his."""
    run = runs[i]
    later, later_songs, _ = _later(runs, i)
    truth0, redone, by = run.get("truth") or {}, set(run.get("redone") or {}), {}
    for c in run.get("changes") or ():
        by.setdefault(c["rel"], {}).setdefault(c["key"], []).append(c)
    kept = {rel: pr for rel, pr in (kept or {}).items() if _proof_ok(pr)}
    libs, found, at = None, {}, _when(run.get("time"))
    for rel in sorted((set(by) & set(truth0) | set(kept)) - set(out)):
        song = songs.get(rel) if isinstance(songs.get(rel), dict) else {}
        if rel in redone or rel in pend or rel in later_songs or "redid" in song:
            continue
        if rel in kept:
            found[rel] = (kept[rel], True)
            continue
        now, was, first = (state.get(rel) or {}).get("truth") or {}, truth0[rel], int(round(offs.get(rel, 0.0) * 1000))
        moved = [k for k in by[rel] if k.startswith("hot:") and was.get(k) and now.get(k) and (rel, k) not in later
                 and now[k]["ms"] != was[k]["ms"] and not any(c["place"].startswith("engine@") for c in by[rel][k])]
        # (a cue set since isn't the save's: the copies say whether it moved with the rest; it stays as it is)
        ds = sorted(d for k in moved if now[k]["ms"] != first and abs(d := now[k]["ms"] - was[k]["ms"]) > cues.SAME_MS)
        if len(moved) < 2 or not ds or ds[-1] - ds[0] > 2 or abs(ds[0]) > SHIFT_MAX + 1:
            continue  # (the run didn't bring in one move of them all from the Engine library: no copies read; the
            #           copies say which cues that save moved, a cue it added, at about where The Crate had it, stays)
        if libs is None:
            libs = _copies(dir, run.get("usb") or "")
        got, gone = _by_copies(rel, was, offs.get(rel, 0.0), libs, at)
        if gone:  # (the copy from before it pruned: the run's own record, the grid from the copy nearest the run)
            got = _by_history(rel, was, by[rel], offs.get(rel, 0.0), _nearest(libs, rel, at), run.get("time"))
        if got:
            found[rel] = (got, False)
    res, keep = [], {}
    for rel, (got, sure) in sorted(found.items()):
        if not sure and got["n"] < 3 and sum(1 for g, _ in found.values() if _alike(g, got)) < 2:
            continue
        keep[rel] = {**got, "sure": True}
        now = (state.get(rel) or {}).get("truth") or {}
        fix = {k: v for k, v in _fix_of(rel, got, now, later, cues.from_beat(rel, grids=grids or {})).items()
               if k not in ((plan.get(rel) or {}).get("fix") or {})}
        if not fix:
            continue
        back = [{"key": k, "kind": "deck", "back": _show(k, v), "what": _what("shift", now.get(k), v),
                 **({"color": v["color"]} if v.get("color") else {})}
                for k, v in sorted(fix.items(), key=lambda kv: kv[0])]
        res.append({"rel": rel, "name": os.path.splitext(os.path.basename(rel))[0], "fix": fix, "back": back,
                    "fill": [], "order": False, "yours": ""})
    return res, keep


def _when(stamp):
    try:
        return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError):
        return 0


def _run_plan(runs, i, state, songs, pend, clock, smart, older, set_on, grids=None):
    """plan() of one run: [song]. set_on: {rel: time} each song's cues were last set on the Mac or the page before."""
    run = runs[i]
    later, later_songs, tints = _later(runs, i)
    truth0, redone = run.get("truth") or {}, set(run.get("redone") or {})
    by = {}
    for c in run.get("changes") or ():
        if not _toned(run, c):
            by.setdefault(c["rel"], {}).setdefault(c["key"], []).append(c)
    out = []
    for rel in sorted(set(by) & set(truth0)):
        song = songs.get(rel) if isinstance(songs.get(rel), dict) else {}
        if rel in redone or rel in pend or rel in later_songs or "redid" in song:
            continue  # (a redo's own Undo, a Cue Editor save on its way, a song worked out again since: as it is)
        now = (state.get(rel) or {}).get("truth") or {}
        fix, kinds, back, yours, beaten, kept = {}, set(), [], False, False, []
        keys = [k for k in by[rel] if (rel, k) not in later]
        shift = shift_of(rel, [(now.get(k), truth0[rel].get(k)) for k in keys], clock)
        far = cues.from_beat(rel, grids=grids or {})
        for key, cs in sorted(by[rel].items(), key=lambda kv: (cues.letter(kv[0]) < 0, kv[0])):
            cur, was = now.get(key), truth0[rel].get(key)
            pre = next((c["old"] for p in ("usbanlz@", "usbdb@") for c in cs if c["place"].startswith(p)), None)
            tone = tints.get((rel, key))
            tone = tone if tone and cur and cur.get("color") == tone[1] else None  # (judged as the run left it, and the
            as_was = cues.clean({**cur, "color": tone[0]}) if tone else cur  # part's colour it has since stays)
            if (rel, key) in later:
                continue
            kind, to = judge(rel, key, as_was, was, older.get((rel, key), ()), pre, clock, shift)
            lost = [c for c in cs if c.get("lost") and c["place"] == "page"]
            mix = mixed(rel, key, was, cs, clock) if kind == "moved" and not lost else None
            mix = bool(mix) and _as_left(key, mix, as_was)  # (one changed since, however little, is yours)
            kind = "mixed" if mix else kind
            if tone and to and to.get("name") == cur.get("name") and cues.undeck(key, to.get("color")) in (None, tone[1]):
                to = {**to, "color": tone[1]}
            if lost:  # (your Cue Editor edit, beaten that run: it wins)
                kind, to, yours, beaten = kind or "yours", cues.clean(lost[-1]["old"]), run.get("time"), True
            if kind == "moved" and not lost:  # (a move made on a deck, a fine-tune too: yours, as it is)
                kept.append({"key": key, "kind": "kept", "back": _show(key, cur), "what": "stays as you set it",
                             **({"color": cur["color"]} if cur.get("color") else {})})
                continue
            if kind is None or to == cur:
                continue  # (an add: as it is)
            kinds.add(kind)
            full, to = to, to if mix else _on_beat(far, cur, to)  # (a mix's name says another bar than it is on)
            if to == cur:  # (on the beat now, and nothing else of it changed)
                continue
            fix[key] = cues.clean(to)
            if kind in ("old", "mixed") and not yours:
                yours = set_on.get(rel) or run.get("time")
            back.append({"key": key, "kind": kind, "back": _show(key, to),
                         "what": _what("shift" if to is not full else "yours" if lost else kind, cur, to),
                         **({"mix": True} if mix else {}), **({"color": to["color"]} if to and to.get("color") else {})})
        if not kinds & {"shift", "old", "mixed"}:
            continue  # (nothing a deck's save changed: a move there is yours)
        target = {k: v for k, v in {**now, **fix}.items() if v}
        for key in [k for k in fix if fix[k] and any(  # (a moved cue put back onto another one: it stays)
                k2 != k and v2 and fix[k]["ms"] == v2["ms"] and fix[k].get("name") == v2.get("name")
                for k2, v2 in target.items())]:
            fix.pop(key)
            target[key] = now[key]
            back = [b for b in back if b["key"] != key]
        if not fix:
            continue
        free = not kept and (_untouched(rel, song, target) if song else False)  # (a cue moved on a deck: his song)
        only = any(b.get("mix") for b in back)  # (a mix the run's record proves: that cue goes back, nothing more is
        wait = _waiting(song) if free and smart and not only else []  # added to the song or changes pads)
        order = free and not only and (bool(wait) or _order(rel, song, target))
        if kept:
            yours = yours or run.get("time")
        if free and not beaten:
            yours = False  # (no cues of yours in it: The Crate's own go back, not "as you set them")
            for b in back:
                b["what"] = "as it was" if b["what"] == "as you set it" else b["what"]
        back += kept  # (and the ones you moved there, kept as they are)
        out.append({"rel": rel, "name": os.path.splitext(os.path.basename(rel))[0], "fix": fix, "back": back,
                    "fill": wait, "order": bool(order),
                    "yours": _day(yours) if yours else ""})
    return out


def _stamp(dir):
    out = []
    for f in ("cues-history.json", "cues-state.json", "smart-cues.json", FILE, "mp3-clock.json", "cue-edits.json",
              "dj-tempo.json"):
        try:
            s = os.stat(os.path.join(dir, f))
            out.append((f, s.st_mtime_ns, s.st_size))
        except OSError:
            out.append((f, 0, 0))
    return tuple(out)


def plan(dir, smart=True, fresh=False):
    """The run to heal, or None: {"run": its time, "date": "Dec 21", "usb", "n": songs, "songs": [{"rel", "name",
    "fix": {key: cue or None}, "back": [{"key", "kind", "back": the cue in words, "what": what changes, "color"?}],
    "fill": [ids], "order", "yours": date or ""}], "deck": [song]: the ones a deck's own save moved together, which
    the run took in (_deck_plan), "his": [song]: the ones with a cue he moved on a deck by hand (a "kept" one), with
    any of their cues that save moved; both in the confirm unticked: they go only when he ticks them}. A cue on a beat
    of its song's grid now is never moved off it (_on_beat()).
    The newest run with the most such songs, not undone, not hidden (or, its record pruned from the history, the saves
    cue-mend.json keeps for it). Read only, but for those saves, kept once worked out (memoised till a file it reads
    changes)."""
    import smartedit
    smart = smart is True or bool(smart) and smartedit.mode(smart) != "off"
    key = (dir, smart, _stamp(dir))
    if not fresh and _memo.get("key") == key:
        return _memo["plan"]
    runs = _load(os.path.join(dir, "cues-history.json"), [])
    runs = runs if isinstance(runs, list) else []
    state = (_load(os.path.join(dir, "cues-state.json"), {}) or {}).get("tracks") or {}
    mine = _load(os.path.join(dir, FILE), {}) or {}
    mine = mine if isinstance(mine, dict) else {}
    hidden, left = set(mine.get("hidden") or ()), mine.get("left") if isinstance(mine.get("left"), dict) else {}
    deck_left = mine.get("deck_left") if isinstance(mine.get("deck_left"), dict) else {}
    proofs = mine.get("deck_proof") if isinstance(mine.get("deck_proof"), dict) else {}
    songs, pend, offs, grids = _songs(dir), _pending(dir), _offs(dir), smartedit.grids(dir, own=True)
    clock = {rel: int(round(off * 1000)) for rel, off in offs.items()}  # (in ms: a deck saves a cue later by just that)
    best, older, set_on, keep = None, {}, {}, {}
    had = lambda t: proofs.get(t) if isinstance(proofs.get(t), dict) else {}  # noqa: E731

    def pick(run, got, deck, hide):
        nonlocal best
        mine = {(x["rel"], k) for x in deck for k in x["fix"]}
        got = [{**x, "back": [b for b in x["back"] if (x["rel"], b["key"]) not in mine]} for x in got]
        # (a cue a deck's save moved is shown once, in its own group; never his, left out of it or not)
        deck = [x for x in deck if x["rel"] not in hide]
        rels, dk = {x["rel"] for x in deck}, {x["rel"]: x for x in deck}
        his = {x["rel"] for x in got if any(b["kind"] == "kept" for b in x["back"])}  # (a cue he set on a deck)

        def his_row(x):  # (only the cues a deck's own save moved, and proven mixes, go back: no older copy, no Cue
            #              Editor edit, none off)
            d = dk.get(x["rel"]) or {"fix": {}, "back": []}
            moved = {b["key"] for b in x["back"] if b["kind"] == "shift" or b.get("mix")}
            fix = {**{k: v for k, v in x["fix"].items() if k in moved and v}, **d["fix"]}
            back = [b for b in x["back"] if b["key"] in fix or b["kind"] == "kept"] + d["back"]
            return {**x, "fix": fix, "back": back, "fill": [], "order": False}
        his_rows = [r for r in (his_row(x) for x in got if x["rel"] in his) if r["fix"]]
        got, deck = [x for x in got if x["rel"] not in his], [x for x in deck if x["rel"] not in his]
        n = len({x["rel"] for x in got + deck + his_rows})
        if n and (best is None or n >= best["n"]):
            best = {"run": run["time"], "date": _day(run["time"]), "usb": run.get("usb", ""),
                    "n": n, "songs": got, "deck": deck, "his": his_rows}

    times = {r.get("time") for r in runs if isinstance(r, dict)}
    for t in sorted(t for t in proofs if isinstance(t, str) and isinstance(proofs[t], dict)):
        if t in times or t in hidden:  # (a run whose record is gone, in its place: every run since counts as
            continue                   #  later; only a cue still as that save left it goes back)
        run, at = {"time": t, "usb": "", "changes": [], "truth": {}}, sum(
            1 for r in runs if isinstance(r, dict) and str(r.get("time") or "") < t)
        deck, keep[t] = _deck_plan(dir, runs[:at] + [run] + runs[at:], at, state, songs, pend, offs, {},
                                   set(left.get(t) or ()), proofs[t], grids)
        pick(run, [], deck, set(deck_left.get(t) or ()))
    for i, run in enumerate(runs):
        if isinstance(run, dict) and not run.get("undone") and not run.get("alone") and not run.get("chain") \
                and not run.get("mend") and run.get("time") not in hidden \
                and any(c.get("place", "").startswith(DECKS) for c in run.get("changes") or ()):
            out = set(left.get(run["time"]) or ())  # (ones he left out)
            got = [x for x in _run_plan(runs, i, state, songs, pend, clock, smart, older, set_on, grids) or ()
                   if x["rel"] not in out]
            deck, keep[run["time"]] = _deck_plan(dir, runs, i, state, songs, pend, offs, {x["rel"]: x for x in got},
                                                 out, had(run["time"]), grids)
            pick(run, got, deck, set(deck_left.get(run["time"]) or ()))
        for c in (run.get("changes") or ()) if isinstance(run, dict) else ():  # (each cue's earlier copies)
            for v in (c.get("old"), c.get("new")):
                if v:
                    older.setdefault((c["rel"], c["key"]), []).append(v)
            if c.get("place") in ("mac", "page") and not c.get("lost"):
                set_on[c["rel"]] = run.get("time")
    if any(had(t).get(rel) != pr for t, v in keep.items() for rel, pr in v.items()):
        _keep_proofs(dir, {t: v for t, v in keep.items() if v})
        key = (dir, smart, _stamp(dir))
    _memo.update(key=key, plan=best)
    return best


def _keep_proofs(dir, new):
    """Each deck save plan() worked out, into cue-mend.json, for the 20 newest runs: the proof stays once the Engine
    copy from before it and the run's own record are pruned. Best effort: a disk that refuses it costs only that."""
    try:
        with _lock(dir):
            path = os.path.join(dir, FILE)
            data = _mine(path)
            if data is None:
                return  # (a cue-mend.json that won't read: left as it is, never written over from here)
            had = data.get("deck_proof") if isinstance(data.get("deck_proof"), dict) else {}
            got = {t: dict(v) for t, v in had.items() if isinstance(v, dict)}
            for t, v in new.items():
                got[t] = {**got.get(t, {}), **v}
            got = dict(sorted(got.items())[-20:])
            if got != had:
                data["deck_proof"] = got
                cues.save(path, data)
    except OSError:
        pass


def digest(p):
    """The list the confirm showed, as one short code: Put them back goes only while the plan is still that list."""
    rows = sorted([x["rel"], x["fix"], x["fill"], bool(x["order"])] for x in (p or {}).get("songs") or ())
    deck = sorted([x["rel"], x["fix"]] for x in (p or {}).get("deck") or ())
    his = sorted([x["rel"], x["fix"]] for x in (p or {}).get("his") or ())
    return hashlib.sha1(json.dumps([(p or {}).get("run"), rows] + ([deck] if deck else []) + ([["his", his]] if his else []),
                                   sort_keys=True, default=str).encode()).hexdigest()[:16]


@contextlib.contextmanager
def _lock(dir):
    """cue-mend.json is changed by the app, dj.py and plan(): one at a time."""
    with _keep, open(os.path.join(dir, ".cue-mend.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _mine(path):
    """cue-mend.json as a dict ({} when there is none yet), None when it is there but won't read as one."""
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def note(dir, **kv):
    with _lock(dir):
        path = os.path.join(dir, FILE)
        data = _mine(path)
        if data is None:  # (one that won't read: kept aside as cue-mend.json.bad, not lost under this)
            aside, n = path + ".bad", 1
            while os.path.lexists(aside):  # (never over one kept aside before)
                n += 1
                aside = f"{path}.bad{n}"
            os.replace(path, aside)
            data = {}
        for k, v in kv.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
        cues.save(path, data)


def hide(dir, run):
    """The alert's gray X (on its first line, or on the done line: run is then the Put them back's own time)."""
    data = _load(os.path.join(dir, FILE), {}) or {}
    note(dir, hidden=sorted(set(data.get("hidden") or ()) | {str(run)})[-50:])


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def soon(dir, smart=True):
    """plan() for the page's status every few seconds: the last one worked out, and a fresh one worked out on the
    side once a file it reads changed (a whole library takes a second or two). An error there is raised here."""
    import smartedit
    flag = smart is True or bool(smart) and smartedit.mode(smart) != "off"
    if _memo.get("err"):
        raise _memo.pop("err")
    if _memo.get("key") == (dir, flag, _stamp(dir)):
        return _memo["plan"]
    if _side.acquire(blocking=False):
        def work():
            try:
                plan(dir, smart)
            except Exception as e:
                _memo["err"] = e
            finally:
                _side.release()
        threading.Thread(target=work, daemon=True).start()
    return _memo["plan"] if (_memo.get("key") or (None,))[0] == dir else None


def status(dir, smart=True):
    """The Library page's alert: {"doing": n} while it puts them back, {"done": line, "at", "n"} after (till hidden or
    undone), else {"run", "date", "n", "failed"?} while a run is there to heal; None when there's nothing to say."""
    data = _load(os.path.join(dir, FILE), {}) or {}
    data = data if isinstance(data, dict) else {}
    if (data.get("doing") or {}).get("pid") and _alive(data["doing"]["pid"]):
        return {"doing": data["doing"].get("n", 0)}
    hidden, done = set(data.get("hidden") or ()), data.get("done") or {}
    if done.get("at") and done["at"] not in hidden:
        runs = _load(os.path.join(dir, "cues-history.json"), [])
        if any(isinstance(r, dict) and r.get("time") == done["at"] and r.get("mend") and not r.get("undone")
               for r in runs or ()):
            return {"done": done.get("line", ""), "at": done["at"], "n": done.get("n", 0)}
    back = data.get("undone") or {}  # (its Undo's own line: what went back, what was set since and stays)
    if back.get("at") and back["at"] not in hidden:
        return {"undone": back.get("line", ""), "at": back["at"]}
    p = soon(dir, smart)
    if not p:
        return None
    failed = data.get("failed") or {}
    return {"run": p["run"], "date": p["date"], "n": p["n"],
            **({"failed": failed.get("line", "")} if failed.get("run") == p["run"] else {})}


def engine_open():
    try:
        return subprocess.run(["/usr/bin/pgrep", "-x", "Engine DJ"], capture_output=True).returncode == 0
    except OSError:
        return False


def mend(dir, src, usb, smart=False, keep=True, bars=True, look=None, is_open=None, deck_open=None, mac_db=None,
         backups=None, sync=None, h=None, skip=(), take=()):
    """Put them back: the plan's songs as it says, through cues.sync (sync: cues.py's own, run as the main program),
    only with rekordbox and Engine DJ closed and the USB in (both its libraries are in the fix). h: the list the
    confirm showed (digest()), refused when the plan is no longer that; skip: the songs he unticked there, left as
    they are and not offered again for that run; take: the ones of the unticked groups he ticked (a deck moved them
    together, or he set a cue on them on a deck; the rest are left out the same way). Returns (one line, done)."""
    is_open = is_open or cues.running
    deck_open = deck_open or engine_open
    if is_open() or deck_open():
        return "Close rekordbox and Engine DJ first.", False
    if not usb or not os.path.isdir(usb):
        return "Plug in your USB first.", False
    if not keep:
        return "Cues aren't kept in step in Options, so there's nothing to put back.", False
    p = plan(dir, smart, fresh=True)
    if not p:
        return "Nothing to put back.", False
    if h is not None and digest(p) != h:
        return CHANGED, False
    deck, his, take = p.get("deck") or [], p.get("his") or [], set(take or ())
    skip = set(skip or ()) & {x["rel"] for x in p["songs"]}
    songs = {x["rel"]: x for x in p["songs"] if x["rel"] not in skip}
    songs.update({x["rel"]: x for x in his if x["rel"] in take})  # (one he set on a deck: only ticked)
    for x in deck:  # (a song in both: its own cues and the ones a deck moved, in one)
        if x["rel"] in take:
            y = songs.get(x["rel"])
            songs[x["rel"]] = {**y, "fix": {**y["fix"], **x["fix"]}, "back": y["back"] + x["back"]} if y else x
    p = {**p, "songs": list(songs.values()), "deck": [], "his": [], "n": len(songs)}
    data = _load(os.path.join(dir, FILE), {}) or {}
    data = data if isinstance(data, dict) else {}
    for name, rels in (("left", skip | {x["rel"] for x in his if x["rel"] not in take}),
                       ("deck_left", {x["rel"] for x in deck if x["rel"] not in take})):
        if rels:  # (not offered again for that run; a song's own row stays apart from the cues a deck moved)
            left = data.get(name) if isinstance(data.get(name), dict) else {}
            left[p["run"]] = sorted(set(left.get(p["run"]) or ()) | rels)
            note(dir, **{name: dict(list(left.items())[-20:])})
    if not p["n"]:
        return "Nothing to put back.", False
    note(dir, doing={"pid": os.getpid(), "n": p["n"]}, failed=None)
    said, ok = "Putting the cues back stopped", False
    try:
        said, ok = _mend(dir, src, usb, p, smart, bars, look, is_open, mac_db, backups, sync)
    except Exception as e:
        said, ok = f"Putting the cues back stopped ({e!r})"[:200], False
        raise
    finally:
        note(dir, doing=None, **({} if ok else {"failed": {"run": p["run"], "line": said}}))
    return said, ok


def _mend(dir, src, usb, p, smart, bars, look, is_open, mac_db, backups, sync):
    at = os.path.join(backups or os.path.join(dir, "dj-backups"), "cue-mend-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(at, exist_ok=True)
    for f in ("cues-state.json", "smart-cues.json", "cues-history.json"):  # (the libraries: sync backs each up)
        if os.path.exists(os.path.join(dir, f)):
            shutil.copy2(os.path.join(dir, f), os.path.join(at, f))
    job = {"run": p["run"], "fix": {s["rel"]: s["fix"] for s in p["songs"]},
           "fill": {s["rel"]: s["fill"] for s in p["songs"] if s["fill"]},
           "mix": {s["rel"]: [b["key"] for b in s["back"] if b.get("mix")] for s in p["songs"]},
           "order": [s["rel"] for s in p["songs"] if s["order"]]}
    got = (sync or cues.sync)(dir, src, usb, mac_db=mac_db, rels=[s["rel"] for s in p["songs"]], is_open=is_open,
                    backups=backups, smart=smart, keep=True, bars=bars, look=look, mend=job)
    bad = [x for x in got.get("problems") or () if any(w in x for w in cues.FAILS)]
    if bad:
        return bad[0][:200], False
    runs = _load(os.path.join(dir, "cues-history.json"), [])
    mine = next((r for r in reversed(runs or []) if isinstance(r, dict) and (r.get("mend") or {}).get("run") == p["run"]),
                None)
    if not mine:  # (nothing needed writing after all)
        return "Nothing to put back.", False
    took = (mine.get("mend") or {}).get("cues") or {}  # (a mix you changed since its last sync stays: not counted)
    n = sum(s["rel"] in took or not set(s["fix"]) <= set(job["mix"][s["rel"]]) for s in p["songs"])
    if not n:
        return "Nothing to put back.", False
    said = f"Cues put back on {n} song{'s' * (n != 1)}"
    note(dir, done={"run": p["run"], "at": mine["time"], "line": said, "n": n}, undone=None)
    return said, True
