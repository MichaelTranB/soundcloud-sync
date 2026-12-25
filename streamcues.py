"""Cues, loops and beat grids set on Engine DJ decks (a Prime 4, an SC6000) while streaming a SoundCloud song,
brought over to the same song in your library as your own: the next run takes them to rekordbox, Engine DJ and
Serato, like a cue set in the Cue Editor.

Engine OS keeps what you set on a streamed song in the library of the drive picked as the source while playing (a
USB or SD card, or the deck's own drive: a Prime 4 shows it to a computer in computer mode), as a Track row
(uri streaming://SoundCloud/Track/<id>) and its PerformanceData. Those libraries are only read here, never written;
so is Engine DJ's own library on this Mac.

A streamed song is yours only when the file got for its SoundCloud link is (scimport.matcher, the rule SoundCloud
playlists brought in go by: never a guess by name), its length the deck's within SURE_SECS; up to ASK_SECS apart it
asks "Same song?" first. Its cues are moved onto your file's clock by lining up a copy of the stream with your file
(swap.measure); when that isn't sure, it asks before bringing them in at your file's own start.

Your own cues and grid are never replaced without asking: a pad holding another cue of yours, and a grid of yours
that isn't the deck's, are held back and asked about per song (Replace / Keep mine); the rest goes in at once. A
cue The Crate put (a smart cue) or one brought from the decks before isn't yours to keep: the deck's newer one
takes its pad. The answer is kept per song, until the decks change it again."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import threading
import time
import urllib.parse

FILE = "stream-cues.json"  # {"links", "same", "done", "held", "lined", "last"}: see each below
COPIES = "stream-copies"  # (a stream's copy while it's lined up with your file; gone once measured)
DESKTOP = os.path.expanduser("~/Music/Engine Library")  # Engine DJ's own library on this Mac
URI = "streaming://SoundCloud/Track/"
SURE_SECS = 3.0  # the deck's length and your file's this close: the same song (freedl.have's rule)
ASK_SECS = 10.0  # up to this apart: "Same song?"; further: another version, never brought in
NEAR_MS = 5  # a deck's cue this close to yours: the same cue
FORMAT = "hls_aac_160k/hls_aac_96k/http_aac_160k/hls_mp3_128/http_mp3_128/bestaudio"  # (what the decks stream)
LOOK_AGAIN = 86400  # a SoundCloud id that couldn't be looked up is tried again after a day
FINDER_SECS = 120  # how long the matcher is kept between looks (the files it reads are checked too)

_lock = threading.RLock()
_seen = {}  # {m.db path: ((mtime, size, its -wal's or -journal's), {id: row})}: a library is read again only when it changes
_finder = {}  # {"key", "t", "find", "urls"}
_lengths = {}  # {(path, mtime, size): seconds}
_run = {}  # the bring running now: {"i", "n"}
_looking = []  # (a lookup thread running)


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(dir, data):
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(dir, FILE))


def _edit(dir, fn):
    """Changes the record under the lock: fn(data) changes it in place."""
    with _lock:
        data = load(dir)
        out = fn(data)
        _save(dir, data)
        return out


def libraries():
    """Every Engine DJ library to read: [(where, m.db path)], each plugged-in drive's (VOLUMES: tests' stand-in for
    /Volumes) and Engine DJ's on this Mac."""
    root = os.environ.get("VOLUMES") or "/Volumes"
    out = []
    try:
        vols = sorted(os.listdir(root))
    except OSError:
        vols = []
    for v in vols:
        p = os.path.join(root, v, "Engine Library", "Database2", "m.db")
        if not v.startswith(".") and os.path.isfile(p):
            out.append((v, p))
    p = os.path.join(DESKTOP, "Database2", "m.db")
    if os.path.isfile(p):
        out.append(("Engine DJ", p))
    return out


def _rate(blob):
    import cues
    try:
        r = struct.unpack(">d", cues.unz(blob)[:8])[0]
        return r if 8000 <= r <= 400000 else 0
    except Exception:  # (a blob cut short or not compressed: no rate)
        return 0


def parse(td, bd, qc, lp):
    """One streamed track's PerformanceData as {"cues": {key: cue} on the deck's clock (ms), "grid": [bpm, a downbeat
    in seconds] when it was moved on a deck, "fp"}, or None when nothing was set on it."""
    import cues, engine
    rate = _rate(td) or _rate(bd)
    if not rate:
        return None
    try:
        got = cues.engine_cues(qc, lp, rate, "")
    except Exception:  # (a cue blob it can't read: none of its cues, the grid still)
        got = {}
    grid = None
    if bd and engine.moved(bd):
        g = engine.beat_read(bd)
        if g and 20 <= g[0] <= 400:
            grid = [round(g[0], 4), round(g[1], 6)]
    if not got and not grid:
        return None
    fp = hashlib.sha1(json.dumps([got, grid], sort_keys=True).encode()).hexdigest()[:16]
    return {"cues": got, "grid": grid, "fp": fp}


def read(path):
    """The SoundCloud songs streamed with something set on them in one Engine DJ library: {id: row}, row = parse()'s
    with "title", "artist", "secs" (the deck's length) and "t" (its last edit). Read only; {} when it can't be read."""
    import sqlite3, tempfile
    try:
        st = os.stat(path)
    except OSError:
        return {}
    def beside(end):  # (a -wal with changes still in it, or a -journal left by a write cut off: Engine keeps 0-byte ones)
        try:
            w = os.stat(path + end)
            return (end, w.st_mtime_ns, w.st_size) if w.st_size else None
        except OSError:
            return None
    extra = beside("-wal") or beside("-journal")
    key = (st.st_mtime_ns, st.st_size, extra)
    with _lock:
        hit = _seen.get(path)
        if hit and hit[0] == key:
            return hit[1]
    sql = ("SELECT t.uri, t.title, t.artist, t.length, t.lastEditTime, p.trackData, p.beatData, p.quickCues, p.loops "
           "FROM Track t JOIN PerformanceData p ON p.trackId = t.id WHERE t.uri LIKE ?")

    def query(at, how):
        con = sqlite3.connect("file:" + urllib.parse.quote(at) + how, uri=True, timeout=5)
        try:
            return con.execute(sql, (URI + "%",)).fetchall()
        finally:
            con.close()
    try:
        if extra:  # (read from a copy with it, which SQLite finishes or rolls back there: in place it'd write beside it)
            with tempfile.TemporaryDirectory(prefix="crate-deck-") as tmp:
                at = os.path.join(tmp, "m.db")
                shutil.copyfile(path, at)
                shutil.copyfile(path + extra[0], at + extra[0])
                rows = query(at, "")
        else:  # (all in the file: read as unchanging, so nothing is made beside it, not even in WAL mode)
            rows = query(path, "?mode=ro&immutable=1")
    except (sqlite3.Error, OSError):
        return hit[1] if hit else {}  # (being written, or not an Engine library: read again next look)
    out = {}
    for uri, title, artist, secs, t, td, bd, qc, lp in rows:
        sid = uri[len(URI):].split("?")[0].strip("/")
        row = parse(td, bd, qc, lp) if sid.isdigit() else None
        if not row:
            continue
        row.update(title=title or "", artist=artist or "", secs=float(secs or 0), t=float(t or 0))
        if sid not in out or row["t"] >= out[sid]["t"]:
            out[sid] = row
    with _lock:
        _seen[path] = (key, out)
    return out


def scan():
    """Every streamed SoundCloud song with cues or a moved grid in any Engine DJ library found: {id: row}, the newest
    edit where two libraries have the same song."""
    out = {}
    for where, path in libraries():
        for sid, row in read(path).items():
            if sid not in out or row["t"] > out[sid]["t"]:
                out[sid] = dict(row, drive=where)
    return out


def _tool():
    return next((p for p in (shutil.which("yt-dlp"), os.path.expanduser("~/.local/bin/yt-dlp"), "/opt/homebrew/bin/yt-dlp",
                             "/usr/local/bin/yt-dlp") if p and os.access(p, os.X_OK)), "")


def _auth(dir):
    """His browser's SoundCloud sign-in, as the sync uses it (health.soundcloud_again)."""
    def read(name):
        try:
            with open(os.path.join(dir, name)) as f:
                return f.read()
        except OSError:
            return ""
    browser = (read("browser.txt") if os.path.exists(os.path.join(dir, "browser.txt")) else "chrome").strip()
    if not browser or browser == "none":
        return []
    saved, _, folder = read("profile.txt").strip().partition(":")
    return ["--cookies-from-browser", f"{browser}:{folder}" if folder and saved == browser else browser]


def look_up(dir, ids):
    """Each SoundCloud id's own link, from SoundCloud (yt-dlp, no download), kept in the record ("links": {id:
    {"url", "title", "uploader", "t"}}): for a song streamed that isn't on your playlists' list."""
    import scimport
    tool = _tool()
    for sid in ids:
        got = {"t": time.time()}
        if tool:
            try:
                r = subprocess.run([tool, *_auth(dir), "--simulate", "--no-playlist", "--no-warnings", "--print",
                                    "%(webpage_url)s\t%(uploader)s\t%(title)s", "https://api.soundcloud.com/tracks/" + sid],
                                   capture_output=True, text=True, timeout=120)
                url, up, title = (r.stdout.strip().splitlines()[-1].split("\t") + ["", ""])[:3]
                url = scimport.clean_url(url)
                if url:
                    got.update(url=url, uploader=up, title=title)
            except (OSError, subprocess.SubprocessError, IndexError, ValueError):
                pass
        _edit(dir, lambda d: d.setdefault("links", {}).__setitem__(sid, got))


def _look_later(dir, ids):
    """look_up() in the background, one at a time (the page's look mustn't wait for SoundCloud)."""
    with _lock:
        if _looking or not ids:
            return
        _looking.append(1)

    def go():
        try:
            look_up(dir, ids)
        finally:
            with _lock:
                _looking.clear()
                _finder.clear()
    threading.Thread(target=go, daemon=True).start()


def _find(dir, src):
    """scimport.matcher, kept a while (and made again when a file it reads changes), with each id's link from the
    SoundCloud playlists as last read: (find, {id: {"url", "title", "uploader"}})."""
    import dj, scimport
    key = []
    for name in ("safety-ok.tsv", "library.tsv", "soulseek.tsv", "free.tsv", ".listing", "archive.txt", FILE):
        try:
            st = os.stat(os.path.join(dir, name))
            key.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((name,))
    key = (os.path.realpath(src), tuple(key))
    with _lock:
        if _finder.get("key") == key and time.time() - _finder["t"] < FINDER_SECS:
            return _finder["find"], _finder["urls"]
    urls = {}
    for r in dj.listing(dir):
        if r.get("id") and r.get("url"):
            urls.setdefault(str(r["id"]), {"url": r["url"], "title": r.get("title") or "", "uploader": r.get("uploader") or ""})
    find = scimport.matcher(dir, src)
    with _lock:
        _finder.update(key=key, t=time.time(), find=find, urls=urls)
    return find, urls


def _secs(path):
    """The file's length (afinfo), kept while the file is the same; None when it can't be read."""
    import health
    try:
        st = os.stat(path)
    except OSError:
        return None
    k = (path, st.st_mtime_ns, st.st_size)
    if k not in _lengths:
        _lengths[k] = health.secs(path)
    return _lengths[k]


def plan(dir, src, rows=None, data=None, look=True):
    """Where each streamed song with something set on it stands: [{"id", "rel", "row", "state"}], state one of
    "ready" (to bring in), "same" (asks "Same song?"), "held" (some of yours asked about), "unsure" (couldn't be
    lined up: asks to bring in anyway), "done". A song not in your library (or another version of it) isn't listed;
    one whose link isn't known yet is looked up in the background (look)."""
    rows = scan() if rows is None else rows
    data = load(dir) if data is None else data
    if not rows:
        return []
    find, urls = _find(dir, src)
    links, out, unknown = data.get("links") or {}, [], []
    for sid in sorted(rows):
        row = rows[sid]
        meta = urls.get(sid) or links.get(sid) or {}
        if not meta.get("url"):
            if not meta or time.time() - float(meta.get("t") or 0) > LOOK_AGAIN:
                unknown.append(sid)
            continue
        rel = find(meta["url"], sid, meta if meta.get("title") and meta.get("uploader") else None)
        if not rel:
            continue
        p = {"id": sid, "rel": rel, "row": row, "url": meta["url"]}
        held, done = (data.get("held") or {}).get(sid), (data.get("done") or {}).get(sid)
        lined, same = (data.get("lined") or {}).get(sid), (data.get("same") or {}).get(sid)
        seen = lambda r: r and r.get("rel") == rel and (r.get("fp") == row["fp"] or (
            0 < row["t"] < float(r.get("at") or 0) and row.get("drive") != r.get("from")))
        if seen(held):  # (this deck edit, or an older copy of it in another library; the same library's: always news)
            p["state"] = "held"
        elif seen(done):
            p["state"] = "done"
        elif same and same.get("rel") == rel and not same.get("yes"):
            continue  # (you said it isn't the same song)
        else:
            if not (same and same.get("rel") == rel):
                mine = _secs(os.path.join(src, rel))
                apart = abs(mine - row["secs"]) if mine and row["secs"] else None
                if apart is not None and apart > ASK_SECS:
                    continue  # (another version of it)
                if apart is None or apart > SURE_SECS:
                    p["state"] = "same"
                    out.append(p)
                    continue
            p["state"] = "unsure" if lined and lined.get("rel") == rel and lined.get("fp") == row["fp"] else "ready"
        out.append(p)
    if look and unknown:
        _look_later(dir, unknown)
    return out


def offer(dir, src):
    """What the page shows (app.dj_state "deckCues"), None when there's nothing: {"n": songs to bring in, "same":
    [{"id", "title", "file"}], "held": [{"id", "title", "pads", "grid"}], "unsure": n, "run": {"i", "n"} or None,
    "last": {"n", "t"} or None, "stopped": the last bring-in stopped partway (its button: Try again)}."""
    with _lock:
        run = dict(_run) or None
    data = load(dir)
    last = data.get("last") if isinstance(data.get("last"), dict) and not data["last"].get("hide") else None
    got = plan(dir, src, data=data)  # (a library it can't read: app.deck_cues logs it once, and the page goes on)
    def title(p):
        r = p["row"]
        return (r["artist"] + " - " + r["title"]).strip(" -") or os.path.splitext(os.path.basename(p["rel"]))[0]
    held = data.get("held") or {}
    out = {"n": sum(p["state"] == "ready" for p in got), "unsure": sum(p["state"] == "unsure" for p in got),
           "same": [{"id": p["id"], "title": title(p), "file": os.path.splitext(os.path.basename(p["rel"]))[0]}
                    for p in got if p["state"] == "same"],
           "held": [{"id": p["id"], "title": title(p), "pads": [k.split(":")[1] for k in held[p["id"]].get("pads") or []],
                     "grid": bool(held[p["id"]].get("grid"))} for p in got if p["state"] == "held"],
           "run": run, "last": last, "stopped": bool(data.get("stopped")) and not run}
    return out if run or last or out["n"] or out["unsure"] or out["same"] or out["held"] else None


def fetch(dir, sid, into, signed=True, secs=600):
    """A copy of the stream the decks played (yt-dlp, his browser's sign-in), its path, or "". sid: the track's
    number, or its link. signed=False: without the sign-in, for a track anyone can play (streamheard.py)."""
    tool = _tool()
    if not tool:
        return ""
    import swap
    os.makedirs(into, exist_ok=True)
    ff = swap.ffmpeg()
    try:
        r = subprocess.run([tool, *(_auth(dir) if signed else []), "-f", FORMAT, "--no-playlist", "--no-overwrites", "--no-warnings",
                            *(["--ffmpeg-location", ff] if ff else []), "-o", os.path.join(into, "%(id)s.%(ext)s"),
                            "--print", "after_move:filepath", "--",
                            sid if "://" in sid else "https://api.soundcloud.com/tracks/" + sid],
                           capture_output=True, text=True, timeout=secs)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    got = [l.strip() for l in r.stdout.splitlines() if l.strip()]
    return got[-1] if got and os.path.isfile(got[-1]) else ""


def line_up(dir, sid, path, get=None, measure=None):
    """Seconds your file's sound comes later than the stream's (swap.measure), or None when that isn't sure (or the
    stream couldn't be got)."""
    import swap
    copy = (get or fetch)(dir, sid, os.path.join(dir, COPIES))
    if not copy:
        return None
    try:
        return (measure or swap.measure)(copy, path)
    finally:
        try:
            os.remove(copy)
        except OSError:
            pass


def _near(a, b):
    if not a or not b or abs(a["ms"] - b["ms"]) > NEAR_MS:
        return False
    return (a.get("end") is None) == (b.get("end") is None) and (a.get("end") is None or abs(a["end"] - b["end"]) <= NEAR_MS)


def moved(deck, d):
    """The deck's cues on your file's clock (d: ms its sound comes later than the stream's, rekordbox's clock)."""
    import cues
    out = {}
    for k, v in deck.items():
        c = dict(v, ms=max(0, int(round(v["ms"] + d))))
        if v.get("end") is not None:
            c["end"] = int(round(v["end"] + d))
        c = cues.clean(c)
        out[f"mem:{c['ms']}" if k.startswith("mem:") else k] = c
    return out


def take(dir, sid, rel, row, d, follow=None):
    """One streamed song's cues and grid onto your file as your own edit (d: as moved()): the Cue Editor's
    (cueedit.queue) and a grid as a deck's move is taken (gridedit.put "adopted"), so the next run takes them
    everywhere and Undo puts the old ones back. A pad holding another cue of yours, and a grid of yours that isn't the
    deck's, are held back to ask ("held": what it asks about, for your Replace). follow(rel, entry): after a new grid (the
    app's smart_follow). Returns True when the deck's cues and grid are now on your file (something new went in, or
    all of it was there already); False when all that's new was held back to ask."""
    import cueedit, cues, gridedit, smartedit, swap
    data = load(dir)
    before = (data.get("done") or {}).get(sid) or {}
    if before.get("rel") != rel:
        before = {}
    last = before.get("cues") or {}  # (brought from the decks before: still the deck's, not yours to keep)
    deck = moved(row["cues"], d)
    base = swap.cues_of(dir, rel)
    song = smartedit.load(dir)["songs"].get(rel)
    ours = set(cues.smart_ours(song, "mac", rel, base)) if song else set()
    want, held = dict(base), []
    for k, c in sorted(deck.items()):
        have = base.get(k)
        if k.startswith("mem:"):  # a loop: beside yours, unless it's there already
            if not have and not any(_near(v, c) for kk, v in base.items() if kk.startswith("mem:")):
                want[k] = c
        elif not have:
            want[k] = c
        elif _near(have, c):
            continue
        elif k in ours or _near(have, last.get(k)):
            want[k] = c
        else:
            held.append(k)
    grid, gheld, e = before.get("grid"), False, None
    if row.get("grid"):
        g = gridedit.norm(row["grid"][0], row["grid"][1] * 1000 + d)
        now = swap.grid_of(dir, rel)
        mine = gridedit.load(dir).get(rel)
        mine = (mine["bpm"], mine["ms"]) if isinstance(mine, dict) and mine.get("bpm") else None
        if now and gridedit.same(g, now[:2]):
            grid = list(g)
        elif mine and not (grid and gridedit.same(mine, grid)):
            gheld = True
        else:
            e = gridedit.put(dir, rel, g[0], g[1], was=tuple(now[:2]) if now else None, why="adopted")
            grid = list(g)
            if follow:
                follow(rel, e)
    clean = lambda v: {k: cues.clean(x) for k, x in v.items() if x}
    new = clean(want) != clean(base)
    if new:
        cueedit.queue(dir, rel, base, want)

    at = max(row["t"], float(before.get("at") or 0))  # (the deck's edit time: an older copy of it isn't brought in)
    src = row.get("drive") if row["t"] >= float(before.get("at") or 0) else before.get("from")

    def keep(data):
        if held or gheld:
            data.setdefault("held", {})[sid] = {"fp": row["fp"], "rel": rel, "at": at, "from": src, "pads": held, "grid": gheld,
                                                "cues": {k: deck[k] for k in held}, "g": list(g) if gheld else None}
        else:
            (data.get("held") or {}).pop(sid, None)
        data.setdefault("done", {})[sid] = {"fp": row["fp"], "rel": rel, "at": at, "from": src, "t": time.time(), "grid": grid,
                                           "cues": dict(last, **{k: c for k, c in deck.items() if want.get(k) == c})}
        (data.get("lined") or {}).pop(sid, None)
    _edit(dir, keep)
    return bool(new or e is not None or not (held or gheld))


def _replace(dir, sid, rel, h, follow=None):
    """Your Replace: exactly the pads (and grid) it asked about, with the deck's cues it showed you (h: the "held"
    record), never another pad or grid you changed since. Undo puts yours back, as for any edit."""
    import cueedit, cues, gridedit, swap
    base = swap.cues_of(dir, rel)
    put = {k: c for k, c in (h.get("cues") or {}).items() if k in (h.get("pads") or [])}
    want = dict(base, **put)
    clean = lambda v: {k: cues.clean(x) for k, x in v.items() if x}
    if clean(want) != clean(base):
        cueedit.queue(dir, rel, base, want)
    g = h.get("g") if h.get("grid") else None
    if g:
        now = swap.grid_of(dir, rel)
        if not (now and gridedit.same(tuple(g), now[:2])):
            e = gridedit.put(dir, rel, g[0], g[1], was=tuple(now[:2]) if now else None, why="adopted")
            if follow:
                follow(rel, e)

    def keep(data):
        (data.get("held") or {}).pop(sid, None)
        done = data.setdefault("done", {}).setdefault(sid, {"fp": h.get("fp"), "rel": rel, "at": h.get("at", 0),
                                                                         "from": h.get("from")})
        done.setdefault("cues", {}).update(put)
        if g:
            done["grid"] = list(g)
    _edit(dir, keep)


def bring(dir, src, anyway=False, get=None, measure=None, follow=None):
    """Brings in the cues and grids of every song offered ("ready"; anyway: the ones that couldn't be lined up, at
    your file's own start). One at a time, in the app's background; the page shows how far it is (offer "run").
    Returns how many songs it brought in (the done line's count; a song all held back to ask isn't one), or None when
    one is already running."""
    import swap
    with _lock:
        if _run:
            return None
        _run.update(i=0, n=0)
    try:
        _edit(dir, lambda d: d.pop("stopped", None))
        rows = scan()
        todo = [p for p in plan(dir, src, rows, look=False) if p["state"] == ("unsure" if anyway else "ready")]
        with _lock:
            _run.update(n=len(todo))
        brought = 0
        for i, p in enumerate(todo):
            with _lock:
                _run["i"] = i
            path = os.path.join(src, p["rel"])
            s = 0.0 if anyway else line_up(dir, p["id"], path, get, measure)
            if s is None:
                _edit(dir, lambda d, p=p: d.setdefault("lined", {}).__setitem__(
                    p["id"], {"rel": p["rel"], "fp": p["row"]["fp"], "t": time.time()}))
                continue
            d = (s + swap.clock(dir, p["rel"], path)) * 1000
            brought += bool(take(dir, p["id"], p["rel"], p["row"], d, follow))
        if brought:
            _edit(dir, lambda d: d.__setitem__("last", {"n": brought, "t": time.time()}))
        elif todo:
            _edit(dir, lambda d: d.pop("last", None))  # (an old done line mustn't read as this one's)
        return brought
    finally:
        with _lock:
            _run.clear()


def stopped(dir):
    """A bring-in that stopped partway (app.deck_cues_post logs why): the card says so, with Try again."""
    _edit(dir, lambda d: d.__setitem__("stopped", time.time()))


def answer(dir, src, sid, same=None, replace=None, hide=False, follow=None):
    """Your answer on the page: same (True/False: "Same song?"), replace (True: Replace, False: Keep mine), hide (the
    done line's X). Returns what to say when the question is gone, else None. A Replace goes in at once."""
    if hide:
        _edit(dir, lambda d: d.get("last") and d["last"].__setitem__("hide", True))
        return None
    p = next((p for p in plan(dir, src, look=False) if p["id"] == sid), None)
    if same is not None:
        if not p or p["state"] != "same":
            return "That question has already been answered."
        _edit(dir, lambda d: d.setdefault("same", {}).__setitem__(sid, {"rel": p["rel"], "yes": bool(same)}))
        return None
    if replace is not None:
        if not p or p["state"] != "held":
            return "That question has already been answered."
        h = load(dir)["held"][sid]
        if replace:
            _replace(dir, sid, p["rel"], h, follow)
        else:
            _edit(dir, lambda d: d["held"].pop(sid, None))
        return None
    return "Nothing to do."


def running():
    with _lock:
        return bool(_run)
