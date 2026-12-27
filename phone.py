"""The Crate on the iPhone (/m): the page over Tailscale, songs taken along for offline, and the cue edits made away
from the Mac merged back in. Standard library only (app.py imports it).

Online: `python3 phone.py setup` has Tailscale serve this page over HTTPS to your own tailnet only (never Funnel,
never another address than 127.0.0.1); the name it gets is kept in phone.json and app.py lets that one name in,
only with the Tailscale-User-Login header Tailscale's own proxy adds.

Offline: the phone keeps a small AAC copy of each song it takes (made here with ffmpeg on the fly, never kept on the
Mac), its waveform, grid and cues. Its edits wait on the phone and come back through sync(): per cue slot, a slot only
the phone changed takes the phone's, one only the Mac changed keeps the Mac's, and one both changed keeps the newest
edit (the phone's time against the Mac's last change of that slot: its waiting edit or the cue runs' history). The
other value is never lost: it is in phone-sync.json, the page says so, and one press swaps it back. Undo takes a whole
sync back. Everything then goes on through cueedit.queue like an edit on the Mac's Cue Editor."""
import base64, fcntl, json, os, shutil, subprocess, sys, tempfile, time

import cues, cueedit, gridedit

CONF = "phone.json"            # {"host": the tailnet name, "login": the tailnet user it belongs to}
SYNCS = "phone-sync.json"      # [{"id", "f", "t", "before", "after", "conflicts"}], newest last, KEEP of them
REVIEWED = "phone-reviewed.json"  # {rel: when you pressed "looks good"}
KEEP = 200
TAILSCALE = os.environ.get("TAILSCALE_CLI", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
AAC_KBPS = 128


def _load(dir, name, empty):
    try:
        with open(os.path.join(dir, name)) as f:
            got = json.load(f)
        return got if isinstance(got, type(empty)) else empty
    except (OSError, ValueError):
        return empty


def _save(dir, name, data):
    tmp = os.path.join(dir, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(dir, name))


# ---- who may open the page ---------------------------------------------------------------------------------------

_conf = {"at": None, "host": "", "login": ""}


def conf(dir):
    """{"host": the tailnet name Tailscale serves this page under, "login": its owner} ("" when not set up)."""
    try:
        at = os.stat(os.path.join(dir, CONF)).st_mtime
    except OSError:
        return {"host": "", "login": ""}
    if at != _conf["at"]:
        got = _load(dir, CONF, {})
        _conf.update(at=at, host=str(got.get("host") or "").lower(), login=str(got.get("login") or "").lower())
    return _conf


def host(dir):
    return conf(dir)["host"]


def allowed(dir, headers):
    """A request through Tailscale's own proxy: its tailnet name, and the tailnet user it adds is this Mac's own
    (a device shared into the tailnet by someone else is not let in)."""
    c, h = conf(dir), (headers.get("Host") or "").lower()
    who = (headers.get("Tailscale-User-Login") or "").lower()
    return bool(c["host"] and c["login"]) and h in (c["host"], c["host"] + ":443") and who == c["login"]


def origin_ok(dir, origin):
    name = host(dir)
    return bool(name) and (origin or "").lower() in ("https://" + name, "https://" + name + ":443")


def setup(dir, port=4780):
    """Tailscale serves http://127.0.0.1:<port> at https://<this Mac>.<tailnet>.ts.net, tailnet only, and the name is
    kept. Returns the link, or raises with what's wrong."""
    def ts(*a, wait=30):
        return subprocess.run([TAILSCALE, *a], capture_output=True, text=True, timeout=wait)
    st = json.loads(ts("status", "--json").stdout or "{}")
    if st.get("BackendState") != "Running":
        raise RuntimeError("Tailscale isn't on: open Tailscale on this Mac and sign in.")
    name = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    if not name:
        raise RuntimeError("Tailscale has no name for this Mac yet (MagicDNS off?).")
    me = (st.get("User") or {}).get(str((st.get("Self") or {}).get("UserID")), {}).get("LoginName", "")
    if not me:
        raise RuntimeError("Tailscale didn't say who this Mac belongs to.")
    got = ts("serve", "--bg", "--https=443", f"http://127.0.0.1:{port}", wait=60)
    if got.returncode:
        raise RuntimeError((got.stderr or got.stdout).strip() or "tailscale serve failed")
    _save(dir, CONF, {"host": name, "login": me})
    return f"https://{name}/m"


# ---- the AAC copy -------------------------------------------------------------------------------------------------

def ffmpeg():
    for p in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
              os.path.expanduser("~/.local/share/crate-mp3/ffmpeg")):
        if p and os.access(p, os.X_OK):
            return p
    return ""


def aac(path):
    """A small AAC copy of a song (M4A, AAC_KBPS, 44.1 kHz stereo, no cover) in a temporary folder:
    (the folder, the file); the caller removes the folder. None when ffmpeg isn't there or can't read it."""
    exe = ffmpeg()
    if not exe:
        return None
    tmp = tempfile.mkdtemp(prefix="crate-m-")
    out = os.path.join(tmp, "a.m4a")
    try:
        r = subprocess.run([exe, "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-vn", "-ac", "2",
                            "-ar", "44100", "-c:a", "aac", "-b:a", f"{AAC_KBPS}k", "-movflags", "+faststart",
                            "-map_metadata", "-1", out], capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        r = None
    if not r or r.returncode or not os.path.isfile(out):
        shutil.rmtree(tmp, ignore_errors=True)
        return None
    return tmp, out


# ---- the sound's own version ---------------------------------------------------------------------------------------

SOUND_READ = 1 << 16  # (the first 64 KB of the sound itself)


def _sound_span(f):
    """Where the sound itself lies in an open song file, (start, end): past the tags kept in front of it (MP3's ID3,
    FLAC's metadata, MP4's atoms before mdat, WAV and AIFF chunks before the samples) and before any kept after it
    (an MP3's ID3v1 or APE tag, chunks after the samples). (0, size) when the kind isn't known."""
    import struct
    f.seek(0, 2)
    size = f.tell()
    f.seek(0)
    head = f.read(12)
    if head[:4] in (b"RIFF", b"FORM"):
        big = head[:4] == b"FORM"
        want, at = (b"SSND", 12) if big else (b"data", 12)
        for _ in range(1000):
            f.seek(at)
            b = f.read(8)
            if len(b) < 8:
                return 0, size
            n = struct.unpack(">I" if big else "<I", b[4:])[0]
            if b[:4] == want:
                return at + 8 + (8 if big else 0), min(size, at + 8 + n)
            at += 8 + n + (n & 1)
        return 0, size
    if head[4:8] == b"ftyp":
        at = 0
        for _ in range(1000):
            f.seek(at)
            b = f.read(16)
            if len(b) < 8:
                return 0, size
            n, kind, top = int.from_bytes(b[:4], "big"), b[4:8], 8
            if n == 1 and len(b) == 16:
                n, top = int.from_bytes(b[8:16], "big"), 16
            if kind == b"mdat":
                return at + top, size if n == 0 else min(size, at + n)
            if n < 8:
                return 0, size
            at += n
        return 0, size
    start = 0
    if head[:3] == b"ID3" and len(head) >= 10:
        start = 10 + ((head[6] & 127) << 21 | (head[7] & 127) << 14 | (head[8] & 127) << 7 | (head[9] & 127)) + \
            (10 if head[5] & 16 else 0)
    elif head[:4] == b"fLaC":
        at = 4
        for _ in range(1000):
            f.seek(at)
            b = f.read(4)
            if len(b) < 4:
                return 0, size
            at += 4 + int.from_bytes(b[1:4], "big")
            if b[0] & 128:
                start = at
                break
        else:
            return 0, size
    end = size  # (tags kept after the sound: an ID3v1 block, an APE tag)
    for _ in range(3):
        f.seek(max(0, end - 128))
        if end - start >= 128 and f.read(3) == b"TAG":
            end -= 128
            continue
        f.seek(max(0, end - 32))
        b = f.read(32)
        if end - start >= 32 and b[:8] == b"APETAGEX":
            n = int.from_bytes(b[12:16], "little") + (32 if int.from_bytes(b[20:24], "little") & (1 << 31) else 0)
            if 32 <= n <= end - start:
                end -= n
                continue
        break
    return start, max(start, end)


def sound_id(path):
    """The sound's own version, past its tags, so a tag edit (names, genre, cover, cues kept in the tags) never
    changes it and the phone keeps its saved copy: the first 64 KB of the sound (the form the phone already keeps),
    then, after a dot, the sound's length and 64 KB from its middle and its end, so a song with the same intro (or
    the same seconds of silence) is still told apart. "" when it can't be read, or its sound's place makes no sense
    (a damaged file: no version for now, so the phone keeps what it has and the rest of the list still comes).
    The first part reads its 64 KB on past the sound's end, as it always has: a sound shorter than that (with tags or
    chunks after it) keeps the version the phone already has, so its saved copy never goes."""
    import hashlib
    try:
        with open(path, "rb") as f:
            start, end = _sound_span(f)
            if not 0 <= start <= end:
                return ""
            f.seek(start)
            first = hashlib.sha256(f.read(SOUND_READ)).hexdigest()[:16]
            more = hashlib.sha256(str(end - start).encode())
            for at in (start + (end - start) // 2, end - SOUND_READ):
                at = max(start, at)
                f.seek(at)
                more.update(f.read(min(SOUND_READ, end - at)))
            return first + "." + more.hexdigest()[:8]
    except (OSError, ValueError):
        return ""


# ---- the waveform it keeps ---------------------------------------------------------------------------------------

LITE = 75  # slices a second on the phone: still more than one a screen point at its close-up, half the size to keep


def lite(w, rate=LITE):
    """The Cue Editor's waveform (waveform.bands: FINE slices a second of 4 bytes each) made smaller for the phone,
    which keeps one for every song in its list: each slice the loudest of the ones it covers, per band. Anything
    else, or one already as small, comes back as it was."""
    try:
        k = int(w["rate"]) // rate
        raw = base64.b64decode(w["bands"])
    except (KeyError, TypeError, ValueError):
        return w
    if k < 2 or len(raw) % 4:
        return w
    n = len(raw) // 4
    out = bytearray()
    for i in range(0, n, k):
        chunk = raw[i * 4:min(n, i + k) * 4]
        out += bytes(max(chunk[j::4]) for j in range(4))
    return {**w, "rate": w["rate"] / k, "n": len(out) // 4, "bands": base64.b64encode(bytes(out)).decode()}


# ---- reviewed ----------------------------------------------------------------------------------------------------

def reviewed(dir):
    return _load(dir, REVIEWED, {})


def review(dir, rel, ok=True, t=None):
    with cueedit._lock(dir):
        got = reviewed(dir)
        if ok:
            got[rel] = t or time.time()
        else:
            got.pop(rel, None)
        _save(dir, REVIEWED, got)


# ---- merging the phone's edits -----------------------------------------------------------------------------------

def merge(base, mine, cur, mine_t, theirs_t, sure=None):
    """One song's cues ({key: cue or None}, all in the same clean form) as the phone started from (base), as the
    phone left them (mine) and as the Mac has them now (cur). theirs_t(key): when the Mac last changed that slot (0
    unknown); mine_t the same for the phone, or one time for all of it. Returns (want, conflicts): want the merged
    slots; conflicts [{key, kept, lost, mine}] where both sides changed one slot differently (mine: True when the
    phone's was kept). sure(key): whether theirs_t is the change's own time, not just when it was seen here: with no
    telling which came first the Mac's stays and the conflict is a question ("ask"), as app.pad_onto_newer's."""
    want, out = {}, []
    for k in sorted(set(base) | set(mine) | set(cur)):
        b, m, c = (cues.clean(x.get(k)) for x in (base, mine, cur))
        if m == b or m == c:
            want[k] = c           # the phone didn't change it, or both made the same change
        elif c == b:
            want[k] = m           # only the phone changed it
        else:
            me, t = mine_t(k) if callable(mine_t) else mine_t, theirs_t(k) or 0
            ask = sure is not None and (not t or t >= me and not sure(k))
            win = me >= t and not ask
            want[k] = m if win else c
            out.append({"key": k, "kept": m if win else c, "lost": c if win else m, "mine": win,
                        **({"ask": True} if ask else {})})
    return want, out


def mac_times(dir, rel):
    """theirs_t for merge(): when the Mac last changed each slot of a song (its waiting Cue Editor edit, the cue
    runs' history). 0: not known."""
    seen, was, last = {}, [], 0
    for run in _load(dir, "cues-history.json", []):
        try:
            t = time.mktime(time.strptime(run.get("time", ""), "%Y-%m-%d %H:%M:%S"))
        except (TypeError, ValueError, OverflowError):
            continue
        last = max(last, t)
        for ch in run.get("changes") or []:
            if ch.get("rel") == rel and ch.get("key") and not ch.get("lost"):
                seen[ch["key"]] = max(seen.get(ch["key"], 0), t)
        if isinstance((run.get("truth") or {}).get(rel), dict):
            was.append((t, run["truth"][rel]))
    # a cue changed in rekordbox while no other library was there is written nowhere, so it's in no run's changes: only
    # in the song's cues as they were before each run ("truth"; a slot that run filled is in it already)
    if was:
        was.sort(key=lambda x: x[0])
        have = ((_load(dir, "cues-state.json", {}).get("tracks") or {}).get(rel) or {}).get("truth")
        for (t, a), (t2, b) in zip(was, was[1:] + ([(last, have)] if isinstance(have, dict) else [])):
            for k in set(a) | set(b):
                if cues.clean(a.get(k)) != cues.clean(b.get(k)):
                    seen[k] = max(seen.get(k, 0), t, t2 if not a.get(k) else 0)
    ours = {}  # what a phone last put in each slot: the waiting edit's time is then that phone edit's, not the Mac's
    for x in _load(dir, SYNCS, []):  # (another phone, or this one, on the same account: its edit's own time counts)
        if x.get("f") == rel and isinstance(x.get("after"), dict) and isinstance(x.get("before"), dict):
            for k, v in x["after"].items():
                if cues.clean(v) != cues.clean(x["before"].get(k)):
                    ours[k] = v
                    try:
                        seen[k] = max(seen.get(k, 0), float((x.get("edit_ts") or {}).get(k) or x.get("edit_t") or 0))
                    except (TypeError, ValueError):
                        pass
    e = cueedit.pending(dir).get(rel)
    if e:
        for k in cueedit.changed(e):
            if k in ours and cues.clean((e.get("cues") or {}).get(k)) == cues.clean(ours[k]):
                continue
            seen[k] = max(seen.get(k, 0), float((e.get("times") or {}).get(k) or e.get("t") or 0))
    return lambda k: seen.get(k, 0)


def edit_times(dir, rel):
    """{key: (cue, when)}: what was last put in each slot of a song in a page or on a phone, and when it was made there."""
    out = {}
    for x in _load(dir, SYNCS, []):
        if x.get("f") == rel and isinstance(x.get("after"), dict) and isinstance(x.get("before"), dict):
            for k, v in x["after"].items():
                if cues.clean(v) != cues.clean(x["before"].get(k)):
                    out[k] = (v, float((x.get("edit_ts") or {}).get(k) or x.get("edit_t") or 0))
    e = cueedit.pending(dir).get(rel)
    for k in cueedit.changed(e) if e else ():
        v = (e.get("cues") or {}).get(k)
        if k not in out or cues.clean(v) != cues.clean(out[k][0]):
            out[k] = (v, float((e.get("times") or {}).get(k) or e.get("t") or 0))
    return {k: x for k, x in out.items() if x[1]}


def from_rekordbox(dir, rel, key):
    """Did the last change to this slot that an update took in come from rekordbox on this Mac? (One that came from
    anywhere else was written into rekordbox, place "mac", and its time there is that write's.)"""
    runs = [r for r in _load(dir, "cues-history.json", []) if isinstance(r, dict)]
    after = ((_load(dir, "cues-state.json", {}).get("tracks") or {}).get(rel) or {}).get("truth")
    for r in reversed(runs):
        wrote = [c for c in r.get("changes") or [] if c.get("rel") == rel and c.get("key") == key and not c.get("lost")]
        was = (r.get("truth") or {}).get(rel)
        if wrote or isinstance(was, dict) and isinstance(after, dict) and \
                cues.clean(was.get(key)) != cues.clean(after.get(key)):
            return all(c.get("place") != "mac" for c in wrote)
        after = was if isinstance(was, dict) else after
    return False


def _plock(dir):
    """One sync, undo or swap at a time (two tabs on the phone, a resend while the first is still being merged)."""
    f = open(os.path.join(dir, ".phone.lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def where(dir, rel):
    """A song the Mac renamed or converted meanwhile (dj-moved.tsv, dj-converted.tsv: old, new): its name now."""
    moves = {}
    for name in ("dj-moved.tsv", "dj-converted.tsv"):
        try:
            with open(os.path.join(dir, name), encoding="utf-8", errors="replace") as f:
                for line in f:
                    a = line.rstrip("\n").split("\t")
                    if len(a) >= 2 and a[0] and a[1]:
                        moves[a[0]] = a[1]
        except OSError:
            pass
    for _ in range(10):
        if rel not in moves:
            break
        rel = moves[rel]
    return rel


def _put(dir, rel, cur, want, when=None):
    """Hands the full set of slots to the Mac's waiting edits (cueedit.queue), the way the Cue Editor does."""
    now = {k: cues.clean(v) for k, v in cur.items()}
    full = {**{k: None for k in now}, **{k: cues.clean(v) for k, v in want.items()}}
    if full != {**{k: None for k in full}, **now}:
        cueedit.queue(dir, rel, now, full, when)
        return True
    return False


def page_grid(g):
    """A grid as the phone sends it ({"bpm", "t0", "b0"} on the player's clock), checked; else None."""
    try:
        bpm, t0, b0 = float(g["bpm"]), float(g["t0"]), int(g["b0"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (20 <= bpm <= 400 and 0 <= t0 < 36000 and 1 <= b0 <= 4) or g["b0"] != b0:
        return None
    return {"bpm": round(bpm, 2), "t0": round(t0, 4), "b0": b0}


def same_grid(a, b):
    """Two page grids the same (gridedit.same: tempo to 0.01, downbeats within 2 ms); None is the same only as None."""
    if not a or not b:
        return not a and not b
    return gridedit.same(gridedit.from_page(a["bpm"], a["t0"], a["b0"]), gridedit.from_page(b["bpm"], b["t0"], b["b0"]))


def _grid(rec, e, t, grid, rel):
    """The phone's beat grid merged in, one slot like a cue's: the Mac's grid still the one the phone started from
    (gbase) takes it; both changed: the newer edit wins and the other goes to grid-history.json, a conflict the phone
    can Swap. Returns the conflicts (and notes the grid before and after on rec, for Undo)."""
    if e.get("gclear") is True and grid is not None:  # (a cloud Undo back to no grid: only of the grid it undid)
        cur, _ = grid.now(rel)
        if cur is not None and same_grid(cur, page_grid(e.get("gwas"))):
            grid.clear(rel)
            rec["grid"] = {"before": cur, "after": None}
        elif cur is not None:  # (changed here since: the Mac's grid stays, and goes up as the song's grid)
            return [{"key": "grid", "kept": cur, "lost": None, "mine": False}]
        return []
    mine = page_grid(e.get("grid"))
    if not mine or grid is None:
        return []
    base = page_grid(e.get("gbase"))
    cur, mac_t = grid.now(rel)
    if same_grid(mine, cur):
        return []
    won, kept = e.get("gwon"), bool(base and same_grid(cur, base))
    # Decided in the cloud, which told the phone: the same winner here, so its notice and Swap hold. Not over a grid the
    # cloud hadn't seen (gwas: the one it replaced, None: it had none; not there: an older cloud didn't say), nor one
    # set here nobody knows when: those are decided below.
    if won is False or won is True and (cur is None or kept or mac_t and (
            "gwas" not in e or same_grid(cur, page_grid(e["gwas"])))):
        if won:
            grid.put(rel, mine, "phone", t)
            rec["grid"] = {"before": cur, "after": mine}
        else:
            grid.lost(rel, mine)
        return []
    out = []
    if cur is None or kept:
        win = True
    else:
        win = t >= (mac_t or 0) > 0  # (not set in The Crate: nobody knows when, so it's asked and the Mac's stays)
        out.append({"key": "grid", "kept": mine if win else cur, "lost": cur if win else mine, "mine": win,
                    **({} if mac_t else {"ask": True})})
    if win:
        grid.put(rel, mine, "phone", t)
        rec["grid"] = {"before": cur, "after": mine}
    else:
        grid.lost(rel, mine)
    return out


def sync(dir, edits, current, keyed, now=None, grid=None, when=None, at=None):
    """The phone's waiting edits merged in. edits: [{"id", "f", "t", "base": {"pads","mem"}, "pads", "mem"}].
    current(rel): the Mac's cues now ({key: cue}, clean; None when the song isn't there); keyed(rel, pads, mem): the
    phone's pads as {key: cue} (None when they don't come through). Returns {"done": [ids], "bad": [ids],
    "conflicts": [...], "files": [songs changed], "undo": [ids that changed something], "songs": [songs merged]}. An id already merged is answered as done again and never merged twice
    (a resend after a lost answer). An edit's "grid" (and "gbase", the grid it started from) goes through grid
    (app.PhoneGrid: now(rel) -> (page grid or None, when the Mac's was set), put(rel, g, why, t), lost(rel, g)).
    when(rel, cues) -> f(key) -> (when the Mac last changed that slot, sure or not): app.slot_times, else mac_times.
    at(ats, key, rel): when one slot was changed on the phone, from an edit's "ats" (its slots' own times; else "t")."""
    with _plock(dir):
        return _sync(dir, edits, current, keyed, now, grid, when, at)


def _sync(dir, edits, current, keyed, now, grid=None, when=None, at=None):
    now = now or time.time()
    done, bad, conf, files, undo_ids, songs = [], [], [], [], [], []
    seen = {x.get("id") for x in _load(dir, SYNCS, [])}
    times, fresh = {}, {}  # the Mac's own times per song, taken before this sync's first change to it; fresh: this
    # sync's own changes per slot, dated by their edits (two phones' edits in one batch: the later one still wins)
    for e in edits if isinstance(edits, list) else []:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not 0 < len(e["id"]) <= 64:
            continue
        if e["id"] in seen:
            done.append(e["id"])
            continue
        rel, b = str(e.get("f") or ""), e.get("base") if isinstance(e.get("base"), dict) else {}
        base, mine = keyed(rel, b.get("pads"), b.get("mem")), keyed(rel, e.get("pads"), e.get("mem"))
        cur = current(rel) if base is not None and mine is not None else None
        if cur is None and where(dir, rel) != rel:  # renamed or made an AIFF on the Mac meanwhile
            rel = where(dir, rel)
            base, mine = keyed(rel, b.get("pads"), b.get("mem")), keyed(rel, e.get("pads"), e.get("mem"))
            cur = current(rel) if base is not None and mine is not None else None
        if cur is None:
            bad.append(e["id"])
            continue
        try:
            t = min(float(e.get("t") or now), now)  # (never later than now: a phone clock running ahead)
        except (TypeError, ValueError):
            t = now
        if rel not in times:
            f = when and when(rel, cur)
            times[rel] = f or mac_times(dir, rel)
        got, ats = fresh.setdefault(rel, {}), e.get("ats") if isinstance(e.get("ats"), dict) else {}

        def mine_t(k, ats=ats, rel=rel, t=t):  # (each slot by its own change: several made offline are one edit)
            x = ats.get(k) if k == "grid" else at(ats, k, rel) if at else None
            return min(float(x), now) if isinstance(x, (int, float)) and x > 0 else t
        if when:
            mac = {}  # (each slot looked up once, only where both changed)
            told = lambda k: mac.setdefault(k, (got[k], True) if k in got else times[rel](k))
            want, c = merge(base, mine, cur, mine_t, lambda k: told(k)[0], lambda k: told(k)[1])
        else:
            want, c = merge(base, mine, cur, mine_t, lambda k: max(times[rel](k), got.get(k, 0)))
        put = {k: mine_t(k) for k in set(want) | set(cur) if cues.clean(want.get(k)) != cues.clean(cur.get(k))}
        got.update(put)
        changed = _put(dir, rel, cur, want, lambda k: put.get(k, t))
        for x in c:
            x["f"], x["id"] = rel, e["id"]
        conf += c
        rec = {"id": e["id"], "f": rel, "t": now, "edit_t": t, "conflicts": c}
        if any(x != t for x in put.values()):
            rec["edit_ts"] = put
        gc = _grid(rec, e, mine_t("grid"), grid, rel)
        for x in gc:
            x["f"], x["id"] = rel, e["id"]
        c += gc
        conf += gc
        if changed or "grid" in rec:
            rec.update(before={k: cues.clean(v) for k, v in cur.items()}, after=want)
            undo_ids.append(e["id"])
        if changed:
            files.append(rel)
        songs.append(rel)
        with cueedit._lock(dir):
            log = _load(dir, SYNCS, [])
            log.append(rec)
            _save(dir, SYNCS, log[-KEEP:])
        seen.add(e["id"])
        done.append(e["id"])
    return {"done": done, "bad": bad, "conflicts": conf, "files": sorted(set(files)), "undo": undo_ids,
            "songs": sorted(set(songs))}


def _find(dir, id):
    return next((x for x in reversed(_load(dir, SYNCS, [])) if x.get("id") == id), None)


def undo(dir, id, current, grid=None, kept=None):
    """A whole sync taken back: the slots it changed get what the Mac had before it (its grid too, unless the grid was
    changed here since: then it stays, and "grid" goes in kept). Returns the song, or None."""
    with _plock(dir):
        rec = _find(dir, id)
        return _undo(dir, rec, current, grid, kept) if rec and "before" in rec else None


def _undo(dir, rec, current, grid=None, kept=None):
    before, after = rec["before"], rec["after"]
    back = {k: before.get(k) for k in set(before) | set(after) if cues.clean(after.get(k)) != cues.clean(before.get(k))}
    cur = current(rec["f"])
    if cur is None:
        return None
    _put(dir, rec["f"], cur, {**cur, **back})
    if rec.get("grid") and grid is not None:
        g = page_grid(rec["grid"].get("before"))
        if g:
            grid.put(rec["f"], g, "phone")
        elif same_grid(grid.now(rec["f"])[0], page_grid(rec["grid"].get("after"))):  # (no grid before it: none again)
            grid.clear(rec["f"])
        elif kept is not None:  # (the grid changed here since the phone set it: the Mac's stays)
            kept.append("grid")
    return rec["f"]


def swap(dir, id, key, current, grid=None):
    """One slot that both changed: the value that lost goes in after all (key "grid": the grid). Returns the song,
    or None."""
    with _plock(dir):
        return _swap(dir, _find(dir, id), key, current, grid)


def _swap(dir, rec, key, current, grid=None):
    x = rec and next((c for c in rec.get("conflicts") or [] if c.get("key") == key), None)
    cur = current(rec["f"]) if x else None
    if cur is None:
        return None
    if key == "grid":
        g = page_grid(x["lost"])
        if not g or grid is None:
            return None
        grid.put(rec["f"], g, "phone")
        return rec["f"]
    _put(dir, rec["f"], cur, {**cur, key: x["lost"]})
    return rec["f"]


if __name__ == "__main__":
    if sys.argv[1:2] == ["setup"]:
        try:
            print(setup(os.path.dirname(os.path.abspath(__file__)), int(os.environ.get("CRATE_PORT", 4780))))
        except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as err:
            sys.exit(f"PROBLEM: {err}")
    else:
        sys.exit("usage: phone.py setup")
