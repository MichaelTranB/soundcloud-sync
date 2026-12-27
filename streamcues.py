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

All of it by itself, in the background (bring(): app.deck_cues_go), with nothing to press. Where you have another cue
on the pad (or another grid), the newest edit wins: Engine keeps one time for a song's last edit, The Crate knows
when yours was made (cuetimes.py, grid-edits.json); the one that lost goes to the history. Only what can't be told
that way is asked about, by the song's name (Replace / Keep mine). A cue The Crate put (a smart cue) or one brought
from the decks before isn't yours to keep: the deck's newer one takes its pad. Nothing is brought in twice, and a
song with an edit of yours still waiting to go to your decks is left until it's gone."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import threading
import time
import urllib.parse

import oneflight

# {"links": {id: its link}, "same": {id: your answer}, "done": {id: what was brought in, and the pads as they were on
# the deck then}, "held": {id: what it asks about}, "lined": {id: how far apart the two sounds are, or the tries that
# failed}, "last": the done line and what its Undo needs, "stopped": the songs whose bring-in failed}
FILE = "stream-cues.json"
COPIES = "stream-copies"  # (a stream's copy while it's lined up with your file; gone once measured)
DESKTOP = os.path.expanduser("~/Music/Engine Library")  # Engine DJ's own library on this Mac
URI = "streaming://SoundCloud/Track/"
SURE_SECS = 3.0  # the deck's length and your file's this close: the same song (freedl.have's rule)
ASK_SECS = 10.0  # up to this apart: "Same song?"; further: another version, never brought in
NEAR_MS = 5  # a deck's cue this close to yours: the same cue
FORMAT = "hls_aac_160k/hls_aac_96k/http_aac_160k/hls_mp3_128/http_mp3_128/bestaudio"  # (what the decks stream)
LOOK_AGAIN = 86400  # a SoundCloud id that couldn't be looked up is tried again after a day
AGAIN = 3600  # a stream that couldn't be got (offline, say) is tried again after an hour, and
TRIES = 3  # ... asked about once it failed this often (then tried once a day)
AHEAD = 300  # seconds a deck's clock may be ahead; an edit later than that has no usable time
FROM = ("safety-ok.tsv", "library.tsv", "soulseek.tsv", "free.tsv", ".listing", "archive.txt")  # what _find goes by
FINDER_SECS = 120  # how long the matcher is kept between looks (the files it reads are checked too)

_lock = threading.RLock()
_seen = {}  # {m.db path: ((mtime, size, its -wal's or -journal's), {id: row})}: a library is read again only when it changes
_finder = {}  # {"key", "t", "find", "urls"}
_lengths = {}  # {(path, mtime, size): seconds}
_run = {}  # the bring running now: {"title": the song it's at}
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
                r = subprocess.run([tool, *_auth(dir), "--simulate", "--ignore-no-formats-error", "--no-playlist",
                                    "--no-warnings", "--print",  # (a protected track has a link too)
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
    for name in (*FROM, FILE):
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


def _still(note, row):
    """Which of a streamed song's pads are as they were when it was last brought in (note: that record's "deck")."""
    near = lambda a, v: a and abs(a[0] - v["ms"]) <= 1 and (a[1] is None) == (v.get("end") is None) and (
        a[1] is None or abs(a[1] - v["end"]) <= 1)
    return {k for k, v in row["cues"].items() if near(note.get(k), v)}


def _handled(rec, rel, row, note=None):
    """This deck edit was taken in already, as rec (a "done" or "held" record) has it: the same cues and grid; an
    older copy of them in another library; or the same edit read a little differently by a newer version of The
    Crate (note: the pads as they were on the deck then, where that's kept)."""
    if not rec or rec.get("rel") != rel:
        return False
    at, t = float(rec.get("at") or 0), row["t"]
    if rec.get("fp") == row["fp"]:
        return True
    if not 0 < t <= at:
        return False
    if row.get("drive") != rec.get("from"):
        return t < at
    return t == at and (note is None or (set(note) == set(row["cues"]) == _still(note, row)))


def plan(dir, src, rows=None, data=None, look=True):
    """Where each streamed song with something set on it stands: [{"id", "rel", "row", "state", "lined"}], state one of
    "ready" (to bring in), "same" (asks "Same song?"), "held" (a pad or grid whose newest edit it can't tell),
    "unsure" (couldn't be lined up: asks to bring in anyway), "wait" (its stream couldn't be got: tried again in a
    while), "done". A song not in your library (or another version of it) isn't listed; one whose link isn't known
    yet is looked up in the background (look)."""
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
        note = (done or {}).get("deck")
        if _handled(held, rel, row, note):
            p["state"] = "held"
        elif _handled(done, rel, row, note):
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
            fits = lined and lined.get("rel") == rel and ("s" in lined or lined.get("fp") == row["fp"])
            p["lined"] = lined if fits else {}
            p["state"] = _lined(p["lined"])
        out.append(p)
    if look and unknown:
        _look_later(dir, unknown)
    return out


def _lined(l):
    """A song's state by its "lined" record: its stream measured already ("s") or your Bring in anyway: ready."""
    if not l or "s" in l or l.get("anyway"):
        return "ready"
    if not l.get("no"):
        return "unsure"  # (measured, and not sure)
    again = time.time() - float(l.get("t") or 0) > (AGAIN if l["no"] < TRIES else LOOK_AGAIN)
    return "ready" if again else "wait" if l["no"] < TRIES else "unsure"


def name(p):
    """A streamed song's name for the page: "Artist - Title", as the deck has it."""
    artist, title = p["row"]["artist"].strip(), p["row"]["title"].strip()
    if not title:
        return os.path.splitext(os.path.basename(p["rel"]))[0]
    return title if artist.lower() in title.lower() else artist + " - " + title


def page(dir, src):
    """(What the page shows, whether a song is ready to be brought in now). What it shows (app.dj_state "deckCues"),
    None when there's nothing: {"run": the song being brought in or None, "last": {"songs": [their names]} or None
    (its Undo: undo()), "same": [{"id", "title", "file"}], "held": [{"id", "title", "pads", "grid"}], "unsure":
    [{"id", "title"}], "stopped": [the songs whose bring-in failed]}. Always by name, never a count alone."""
    import cueedit
    with _lock:
        run = _run.get("title") or None
    data = load(dir)
    last = data.get("last") if isinstance(data.get("last"), dict) and not data["last"].get("hide") else None
    last = {"songs": [s["title"] for s in last["songs"]]} if last and last.get("songs") else None
    got = plan(dir, src, data=data)  # (a library it can't read: app.deck_cues logs it once, and the page goes on)
    held, stop = data.get("held") or {}, data.get("stopped")
    of = lambda state: [p for p in got if p["state"] == state]
    out = {"run": run, "last": last,
           "same": [{"id": p["id"], "title": name(p), "file": os.path.splitext(os.path.basename(p["rel"]))[0]}
                    for p in of("same")],
           "held": [{"id": p["id"], "title": name(p), "grid": bool(held[p["id"]].get("grid")),
                     "pads": [k.split(":")[1] for k in held[p["id"]].get("pads") or []]} for p in of("held")],
           "unsure": [{"id": p["id"], "title": name(p)} for p in of("unsure")],
           "stopped": (stop.get("songs") or []) if isinstance(stop, dict) and not run else []}
    ready = of("ready")
    if ready:
        wait = cueedit.waiting(dir)
        ready = [p for p in ready if p["rel"] not in wait]
    return (out if any(out.values()) else None), bool(ready)


def offer(dir, src):
    """What the page shows: page()'s."""
    return page(dir, src)[0]


def stamp(dir):
    """Changes when there may be something new to bring in or settle: a deck's library, the songs it's matched with,
    your own edits and runs, an answer of yours. (app.deck_cues_go looks again then, and every 10 minutes.)"""
    def of(p):
        try:
            st = os.stat(p)
            return p, st.st_mtime_ns, st.st_size
        except OSError:
            return (p,)
    libs = [p + end for _, p in libraries() for end in ("", "-wal", "-journal")]
    return tuple(map(of, libs + [os.path.join(dir, n) for n in (
        *FROM, FILE, "cue-edits.json", "cues-history.json", "grid-edits.json")]))


def fetch(dir, sid, into, signed=True, secs=600):
    """A copy of the stream the decks played (yt-dlp, his browser's sign-in), its path, "" when it couldn't be got
    (offline, say), None when it never can: SoundCloud keeps some labels' tracks protected. sid: the track's number,
    or its link. signed=False: without the sign-in, for a track anyone can play (streamheard.py)."""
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
    if got and os.path.isfile(got[-1]):
        return got[-1]
    return None if "DRM protected" in str(r.stderr) else ""


def line_up(dir, sid, path, get=None, measure=None):
    """Seconds your file's sound comes later than the stream's (swap.measure), None when that isn't sure or can't be
    told (a protected stream), False when the stream couldn't be got (offline, say)."""
    import swap
    copy = (get or fetch)(dir, sid, os.path.join(dir, COPIES))
    if not copy:
        return None if copy is None else False
    try:
        return (measure or swap.measure)(copy, path)
    finally:
        try:
            os.remove(copy)
        except OSError:
            pass


def _as_came(same, k, have, new):
    """The pad still holds the deck's cue as it came in (same: cuetimes.looks); one you moved, named or coloured since
    is yours."""
    return _near(have, new) and same(k, have, new.get("name"), new.get("color"))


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


def newest(t, since, until):
    """Whose edit is newer: "deck" (made at t), "mac" (yours, made between since and until), or None when that can't
    be told (in between, or the deck's clock isn't set)."""
    if not 0 < t <= time.time() + AHEAD:
        return None
    return "deck" if t > until else "mac" if t < since else None


def _grid_when(dir, rel, e):
    """(from, to): when your grid (e: its grid-edits.json entry) was set. One a run took over from a deck or an app
    has the run's time: set some time before it."""
    import gridedit
    t = float(e.get("t") or 0)
    rows = [r for r in gridedit.history(dir) if r.get("rel") == rel]
    late = rows and rows[-1].get("why") == "adopted" and abs(float(rows[-1].get("t") or 0) - t) < 2
    return (0.0, t) if late or not t else (t, t)


class _Song:
    """One of your songs while a deck's edit is weighed against it (inside oneflight.edits): what it has now, what of
    the deck's goes in, and what lost."""
    def __init__(self, dir, rel, t, last):
        import cues, cuetimes, gridedit, smartedit, swap
        self.dir, self.rel, self.t, self.last = dir, rel, t, last
        self.base = swap.cues_of(dir, rel)
        song = smartedit.load(dir)["songs"].get(rel)
        self.ours = set(cues.smart_ours(song, "mac", rel, self.base)) if song else set()
        self.when, self.off, self.same = cuetimes.when(dir, rel), cuetimes.off(dir, rel), cuetimes.looks(dir, rel)
        self.want, self.lost, self.ask, self.pads = dict(self.base), [], {}, {}
        self.at = {}  # {pad: when the cue that goes in there was set on the deck}
        now, e = swap.grid_of(dir, rel), gridedit.load(dir).get(rel)
        self.now, self.e = tuple(now[:2]) if now else None, e if isinstance(e, dict) and e.get("bpm") else None
        self.grid, self.put = "", None  # ("in", "mine", "ask" or "" when it's the same; the entry put in)

    def pad(self, k, c):
        """The deck's cue on a pad: goes in, or stays out for a newer one of yours, or is asked about."""
        have = self.base.get(k)
        gone = 0 < self.t < self.off(k, c["ms"])  # (you took that cue off since)
        if k.startswith("mem:"):  # a loop: beside yours, unless it's there already
            if not have and not gone and not any(_near(v, c) for kk, v in self.base.items() if kk.startswith("mem:")):
                self.goes(k, c)
        elif not have:
            if not gone:
                self.goes(k, c)
        elif k in self.ours or _as_came(self.same, k, have, self.last.get(k)):
            if not _near(have, c):
                self.goes(k, c)
        else:
            self.weigh(k, c)

    def weigh(self, k, c, t=None):
        """(t: when the deck's was set, for one asked about before: never the time of a later edit of the song.)"""
        have, t = self.base[k], self.t if t is None else t
        if _near(have, c):
            return
        who = newest(t, *self.when(k, have))
        if who == "deck":
            self.goes(k, c, t)
        elif who == "mac":
            self.lost.append({"rel": self.rel, "key": k, "place": "page", "old": c, "new": have, "lost": True})
        else:
            self.ask[k] = c

    def goes(self, k, c, t=None):
        self.want[k] = c
        self.pads[k] = [self.base.get(k), c]
        self.at[k] = self.t if t is None else t

    def grids(self, g, brought, t=None):
        """The deck's grid g: the same way (brought: the one that came from the decks before, still theirs)."""
        import gridedit
        mine, t = (self.e["bpm"], self.e["ms"]) if self.e else None, self.t if t is None else t
        if self.now and gridedit.same(g, self.now):
            return
        who = "deck" if not mine or (brought and mine == tuple(brought)) else newest(
            t, *_grid_when(self.dir, self.rel, self.e))
        self.grid = {"deck": "in", "mac": "mine"}.get(who, "ask")
        if who == "deck":
            self.put_grid(g, t)
        elif who == "mac":
            gridedit.lost(self.dir, self.rel, g[0], g[1], why="deck-lost")

    def put_grid(self, g, t=None):
        import gridedit
        t = self.t if t is None else t
        self.put = gridedit.put(self.dir, self.rel, g[0], g[1], was=self.now, why="adopted", t=t or None)

    def went(self):
        """What went in, for its Undo: {"pads": {pad: [what it had, the deck's]}, "grid": the same}; {}: nothing."""
        grid = {"grid": [self.now and list(self.now), [self.put["bpm"], self.put["ms"]]]} if self.put else {}
        return {"pads": self.pads, **grid} if self.pads or grid else {}

    def save(self):
        """What goes in, as your own edit made when the deck's was (a cue you set in rekordbox after it still wins, at
        the run that finds it); what lost, into the cue history."""
        import cueedit, cues
        clean = lambda v: {k: cues.clean(x) for k, x in v.items() if x}
        if clean(self.want) != clean(self.base):
            for t in sorted(set(self.at.values())):  # (each with its own time)
                cueedit.queue(self.dir, self.rel, self.base, when=t or None,
                              want=dict(self.base, **{k: self.want[k] for k, at in self.at.items() if at == t}))
        else:
            self.pads = {}
        if self.lost:
            _keep_lost(self.dir, self.lost)


def _keep_lost(dir, rows):
    """A deck's cues that lost to newer ones of yours, kept in the cue history (cues-history.json) as a run keeps an
    edit that lost: before the last run, so the page's Undo takes that run back first, never your newer cue. (The
    caller holds .dj.lock: no run is writing it.)"""
    import cues
    path = os.path.join(dir, "cues-history.json")
    runs = cues.load(path, [])
    at = next((i for i in range(len(runs) - 1, -1, -1) if not runs[i].get("undone")), len(runs))
    runs.insert(at, {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "usb": "", "changes": rows, "truth": {}, "deck": True})
    cues.save(path, runs[-50:])


def take(dir, sid, rel, row, d, follow=None):
    """One streamed song's cues and grid onto your file as your own edit (d: as moved()): the Cue Editor's
    (cueedit.queue) and a grid as a deck's move is taken (gridedit.put "adopted"), so the next run takes them
    everywhere and Undo puts the old ones back. Only what changed on the deck since it was last brought in; where
    you have another cue of yours on the pad (or another grid), the newest of the two (newest()) stays and the other
    goes to the history, and one that can't be told is kept to ask ("held"). follow(rel, entry): after a new grid
    (the app's smart_follow). Returns what went in (_Song.went), or None when an edit of yours still waits to go to
    your decks: later then."""
    import cueedit, gridedit
    with oneflight.edits(dir):
        if rel in cueedit.waiting(dir):
            return None
        data = load(dir)
        of = lambda part: r if (r := (data.get(part) or {}).get(sid) or {}).get("rel") == rel else {}
        before, asked = of("done"), of("held")
        t = row["t"] if 0 < row["t"] <= time.time() + AHEAD else 0.0
        song = _Song(dir, rel, t, before.get("cues") or {})
        note, deck, kept = before.get("deck"), {}, {}
        still = _still(note, row) if isinstance(note, dict) else set()
        for raw, v in sorted(row["cues"].items()):
            (k, c), = moved({raw: v}, d).items()
            deck[k] = c
            ask = (asked.get("cues") or {}).get(k)
            if raw in still or (note is None and (_near(c, song.last.get(k)) or _near(c, ask))):
                if ask:
                    kept[k] = ask  # (asked about already, and still is)
            else:
                song.pad(k, c)
        g, grid, gask = None, before.get("grid"), None
        if row.get("grid"):
            g = gridedit.norm(row["grid"][0], row["grid"][1] * 1000 + d)
            old = asked.get("g") if asked.get("grid") else None
            was = before.get("gd")
            if (was and was == list(row["grid"])) or (note is None and (
                    (grid and gridedit.same(g, tuple(grid))) or (old and gridedit.same(g, tuple(old))))):
                gask = old
            else:
                song.grids(g, grid)
                gask = list(g) if song.grid == "ask" else None
                if song.grid in ("", "in"):
                    grid = list(g)
        song.save()
        ask = dict(kept, **song.ask)
        at = max(row["t"], float(before.get("at") or 0))  # (the deck's edit time: an older copy of it isn't brought in)
        src = row.get("drive") if row["t"] >= float(before.get("at") or 0) else before.get("from")

        # (when each one asked about was set: one asked before keeps its own time, whatever else changed on the deck)
        times = {k: t if k in song.ask else float((asked.get("times") or {}).get(k) or 0) for k in ask}
        gt = t if song.grid == "ask" else float(asked.get("gt") or 0)

        def keep(data):
            if ask or gask:
                data.setdefault("held", {})[sid] = {
                    "fp": row["fp"], "rel": rel, "at": at, "from": src, "pads": sorted(ask), "grid": bool(gask),
                    "cues": ask, "times": times, "g": gask, "gt": gt if gask else 0.0}
            else:
                (data.get("held") or {}).pop(sid, None)
            data.setdefault("done", {})[sid] = {
                "fp": row["fp"], "rel": rel, "at": at, "from": src, "t": time.time(), "grid": grid,
                "cues": dict(song.last, **{k: c for k, c in deck.items() if song.want.get(k) == c}),
                "deck": {k: [v["ms"], v.get("end")] for k, v in row["cues"].items()}, "gd": row.get("grid")}
            if "s" not in ((data.get("lined") or {}).get(sid) or {"s": 0}):  # (measured: the next edit needs no stream)
                data["lined"].pop(sid)
        _edit(dir, keep)
    if song.put and follow:
        follow(rel, song.put)
    return song.went()


def settle(dir, got, follow=None):
    """The questions still open (plan()'s "held") that have an answer by now: you changed that pad since, or its time
    is known. Nothing to press for them. Returns the names of the songs the deck's went in for (on the done line)."""
    import cueedit
    went = []
    for p in got:
        if p["state"] != "held":
            continue
        with oneflight.edits(dir):
            h = (load(dir).get("held") or {}).get(p["id"])
            if not h or p["rel"] in cueedit.waiting(dir):
                continue
            song = _Song(dir, p["rel"], 0.0, {})
            for k, c in (h.get("cues") or {}).items():
                if k in (h.get("pads") or []) and song.base.get(k) and k not in song.ours:
                    # (else: yours is gone since, or an auto cue went there: that's the newer one)
                    song.weigh(k, c, float((h.get("times") or {}).get(k) or 0))
            g = h.get("g") if h.get("grid") else None
            if g:
                gt = float(h.get("gt") or 0)
                song.grids(tuple(g), None, gt) if song.e else song.put_grid(g, gt)
            ask = song.ask != {k: c for k, c in (h.get("cues") or {}).items() if k in (h.get("pads") or [])}
            if not ask and not (g and song.grid != "ask"):
                continue
            song.save()
            _answered(dir, p["id"], h, {k: v[1] for k, v in song.pads.items()}, g if song.put else None,
                      sorted(song.ask), song.grid == "ask")
            if song.went():
                went.append(name(p))
                _brought(dir, dict(song.went(), id=p["id"], rel=p["rel"], title=name(p)))
        if song.put and follow:
            follow(p["rel"], song.put)
    return went


def _answered(dir, sid, h, put, g=None, pads=(), grid=False):
    """A question settled (h: its "held" record): the deck's cues and grid that went in are its own from now on; what
    is still asked about (pads, grid) stays."""
    def keep(data):
        done = data.setdefault("done", {}).setdefault(
            sid, {"fp": h.get("fp"), "rel": h.get("rel"), "at": h.get("at", 0), "from": h.get("from")})
        done.setdefault("cues", {}).update(put)
        if g:
            done["grid"] = list(g)
        now = (data.get("held") or {}).pop(sid, None)
        if now and (pads or grid):
            only = lambda part: {k: v for k, v in (now.get(part) or {}).items() if k in pads}
            data["held"][sid] = dict(now, pads=list(pads), grid=bool(grid), cues=only("cues"), times=only("times"),
                                     g=now.get("g") if grid else None)
    _edit(dir, keep)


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
    _answered(dir, sid, h, put, g)


def _one(dir, src, p, get=None, measure=None, follow=None, wait=None):
    """One song brought in: lined up with your file (kept, so a stop in the middle never gets the stream again), then
    taken in while no run writes the libraries: decklock.Busy when one does, or a sync (wait(), as bring()) or
    another copy of the file came while it was lined up. take()'s answer."""
    import decklock, swap
    path = os.path.join(src, p["rel"])
    st = os.stat(path)
    file, l, s = [st.st_mtime_ns, st.st_size], p["lined"], None

    def note(**kv):
        _edit(dir, lambda d: d.setdefault("lined", {}).__setitem__(
            p["id"], {"rel": p["rel"], "fp": p["row"]["fp"], "t": time.time(), **kv}))
    if l.get("anyway"):
        s = 0.0
    elif "s" in l and l.get("file") == file:
        s = l["s"]
    else:
        s = line_up(dir, p["id"], path, get, measure)
        if s is None or s is False:
            note(**({"no": int(l.get("no") or 0) + 1} if s is False else {}))
            return {}
        note(s=s, file=file)
    d = (s + swap.clock(dir, p["rel"], path)) * 1000
    with oneflight.edits(dir), decklock.held(os.path.join(dir, ".dj.lock"), wait=0):
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if not st or [st.st_mtime_ns, st.st_size] != file or (wait and wait()):
            raise decklock.Busy("a sync is running")
        return take(dir, p["id"], p["rel"], p["row"], d, follow)


def bring(dir, src, get=None, measure=None, follow=None, wait=None):
    """Brings in the cues and grids of every song that's ready, with nothing to press (app.deck_cues_go, in the
    background), one at a time and only while no run writes your decks' libraries (wait(): True while one does, or a
    sync): it stops there, and the next look goes on. A song with an edit of yours still waiting to go to your decks
    is left until it's gone; so is one that failed, the others still go in. The page shows which song it's at (page()
    "run"). Returns {"songs": the ones something went in for, "left": True when it had to stop, "error": the
    first song's error or None}, None when one is running already."""
    import cueedit, cuetimes, decklock
    with _lock:
        if _run:
            return None
        _run["title"] = ""
    went, left, bad = [], False, []
    try:
        shutil.rmtree(os.path.join(dir, COPIES), ignore_errors=True)  # (a copy left by one that was stopped)
        rows = scan()
        if rows and not (wait and wait()):
            cuetimes.catch_up(dir)
            try:
                with oneflight.edits(dir), decklock.held(os.path.join(dir, ".dj.lock"), wait=0):
                    asked = plan(dir, src, rows)
                    if wait and wait():  # (one that started meanwhile)
                        raise decklock.Busy("a sync is running")
                    went += settle(dir, asked, follow)
            except decklock.Busy:
                return {"songs": [], "left": True, "error": None}
        for p in plan(dir, src, rows, look=False) if rows else []:
            if p["state"] != "ready" or p["rel"] in cueedit.waiting(dir):
                continue
            if wait and wait():
                left = True
                break
            with _lock:
                _run["title"] = name(p)
            try:
                got = _one(dir, src, p, get, measure, follow, wait)
            except decklock.Busy:
                left = True
                break
            except Exception as e:  # (this song's: the next ones still go in)
                bad.append((e, name(p)))
                continue
            if got:
                went += [name(p)] if name(p) not in went else []
                _brought(dir, dict(got, id=p["id"], rel=p["rel"], title=name(p)))
        if bad:
            _edit(dir, lambda d: d.__setitem__("stopped", {"t": time.time(), "songs": [n for _, n in bad]}))
        elif load(dir).get("stopped") and not left:
            _edit(dir, lambda d: d.pop("stopped", None))
        return {"songs": went, "left": left, "error": bad[0][0] if bad else None}
    finally:
        with _lock:
            _run.clear()


def _brought(dir, song):
    """Onto the done line ("last"), with what it needs for its Undo; one still showing goes on (for a day)."""
    import cuetimes
    same = cuetimes.looks(dir, song["rel"])

    def add(data):
        last = data.get("last")
        if not isinstance(last, dict) or last.get("hide") or time.time() - float(last.get("t") or 0) > LOOK_AGAIN:
            last = {}
        songs = [s for s in last.get("songs") or [] if s["id"] != song["id"]]
        was = next((s for s in last.get("songs") or [] if s["id"] == song["id"] and s["rel"] == song["rel"]), None)
        if was:  # (its Undo goes back to before the first of them, or to yours from in between)
            for k, (old, new) in was["pads"].items():
                had, now = song["pads"].get(k) or (new, new)
                song["pads"][k] = [old if _as_came(same, k, had, new) else had, now]
            first, then = was.get("grid"), song.get("grid")
            if isinstance(first, list) and (not then or then[0] == first[1]):
                song["grid"] = [first[0], (then or first)[1]]
        data["last"] = {"t": time.time(), "songs": songs + [song]}
    _edit(dir, add)


def undo(dir, follow=None):
    """The done line's Undo: each song's cues and grid as before, on the pads that still hold the deck's as it came
    (one you moved, named or coloured since stays, and so does a grid). The deck's aren't brought in again until they
    change there. True when something went back."""
    import cueedit, cuetimes, gridedit, swap
    did = False
    for s in (load(dir).get("last") or {}).get("songs") or []:
        with oneflight.edits(dir):
            base = swap.cues_of(dir, s["rel"])
            want, same = dict(base), cuetimes.looks(dir, s["rel"])
            for k, (old, new) in s["pads"].items():
                if _as_came(same, k, base.get(k), new):
                    want.pop(k)
                    if old:
                        want[k] = old
            if want != base:
                cueedit.queue(dir, s["rel"], base, want)
                did = True
            e = gridedit.back(dir, s["rel"], *s["grid"]) if isinstance(s.get("grid"), list) else None
            did = did or e is not None
        if e is not None and follow:
            follow(s["rel"], e)
    _edit(dir, lambda d: d.pop("last", None))
    return did


def answer(dir, src, sid, same=None, replace=None, follow=None):
    """Your answer on the page: same (True/False: "Same song?"), replace (True: Replace, False: Keep mine). Returns what
    to say when the question is gone, else None. A Replace goes in at once."""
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


def anyway(dir, src):
    """Your Bring in anyway: the songs that couldn't be lined up come in at your file's own start (the next bring())."""
    for p in plan(dir, src, look=False):
        if p["state"] == "unsure":
            _edit(dir, lambda d, p=p: d["lined"][p["id"]].__setitem__("anyway", True))


def hide(dir):
    """The done line's gray X."""
    _edit(dir, lambda d: d.get("last") and d["last"].__setitem__("hide", True))


def running():
    with _lock:
        return bool(_run)
