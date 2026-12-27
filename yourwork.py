"""What you changed yourself in rekordbox (or on a deck, in Engine DJ) always wins over what The Crate does by itself.

find() looks, before anything automatic in a run (cues.smart_start), at what each song held when the last run was done
and what rekordbox and Engine hold now. A song with a cue you set, moved, renamed, coloured or took out there, or whose
beat grid you moved in rekordbox, is yours as a whole from then on (smart-cues.json, "yours"): no redo, new part, name,
colour, order or repair of The Crate's touches it again, and a redo that waited for it is dropped. Only "Add auto cues"
or a redo you ask for that very song hands it back. take() puts such a song's cues as rekordbox has them into the shared
cues, so every other place gets them, and a cue you took out comes out everywhere. refuse() is the last look before
anything is written: a write that would change what you did since the last run is left out and said.

A cue missing in a library is one you took out only when it was there after the last run and the library changed since,
in the same row. In a library that never had it (a new song, a stick set up again) it's put in as before. When it can't
be told, rekordbox's song stays exactly as it is and is named in the log.

safe_copy() is the whole of rekordbox's library, copied once before a run writes it; without a good copy (hold()) the
run writes nothing there. stamp() tells whether the library changed since it was read. Standard library only."""
import json, os, shutil, time, zlib

HOLD = "CRATE_RB_HOLD"  # (set for a run whose safety copy couldn't be made: rekordbox counts as open, nothing goes in)
GRIDS = "grids-yours.json"  # {rel: when a grid moved in rekordbox was seen} (gridedit.carry, taken by find)
COPIES, KEEP = "rekordbox-start", 20
RB = ("mac", "usbdb", "usbanlz")  # (rekordbox's: this Mac's library, and the USB's own, its database and its files)
OWN_MS = 60  # (a cue of yours is still that one where a library or a deck keeps it a little apart)
START = (40, 60)  # (ms: an MP3's start, by which a player moves every cue it saves again: cues.resaved)
WAITING = ("fill", "redid", "redkeys", "redtruth", "redhist", "rednames", "redserato", "redsince", "redsticks", "sure")


def hold():
    return bool(os.environ.get(HOLD))


def stamp(db_file, *more):
    """How a rekordbox library (its waiting changes with it) and any files of its songs are now: another answer later
    means it was changed meanwhile."""
    out = []
    for f in (db_file, str(db_file) + "-wal", *more):
        try:
            s = os.stat(f)
            out.append((s.st_mtime_ns, s.st_size) if s.st_size else None)
        except OSError:
            out.append(None)
    return out


class Since:
    """Asked just before a write: was rekordbox open at any moment since the library was read (made right before
    that), or did the library change since, or is there no safety copy? Then the write waits for the next run, which
    reads afresh: what was read is older than what you did."""

    def __init__(self, is_open, db_file):
        self.is_open, self.file, self.was = is_open, db_file, stamp(db_file)
        self.open = bool(hold() or is_open())

    def __call__(self, changed=True):
        """changed=False: once the run's own change is on its way in, only whether rekordbox was open."""
        self.open = bool(self.open or self.is_open() or changed and stamp(self.file) != self.was)
        return self.open


def changed_at(db_file):
    return max((s[0] / 1e9 for s in stamp(db_file) if s), default=0.0)


def _load(path):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def side(name):
    """Which of rekordbox's libraries a place is part of: "mac", "usb" (its database and its files are one) or ""."""
    return "mac" if name == "mac" else "usb" if name.startswith(("usbdb@", "usbanlz@")) else ""


def group(name):
    """The library a place is part of: rekordbox's (side), else the place itself. One library never clashes with
    itself."""
    return side(name) or name


def grid_moved(dir, rels, where="mac", when=None):
    """These songs' beat grids were moved in rekordbox (gridedit.py; where: side()): the whole song is yours, at the
    next cue run."""
    if rels:
        path = os.path.join(dir, GRIDS)
        _save(path, {**_load(path), **{r: [when or time.time(), where] for r in rels}})


def safe_copies(dir, stick, is_open):
    """The whole of rekordbox's libraries (this Mac's, and the USB's own) copied before a run writes them. "" when
    each is safe; else why nothing may be written there in this run (dj.once sets HOLD for it and its programs)."""
    if is_open():  # (what this run reads would be older than what you do meanwhile: the run after it closes writes)
        return "open"
    mac = os.environ.get("REKORDBOX_DB") or os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")
    usb = os.path.join(stick, "PIONEER", "rekordbox", "exportLibrary.db") if stick else ""
    for file, what in ((mac, COPIES), (usb, COPIES + "-usb")):
        try:
            if file and os.path.isfile(file):
                safe_copy(file, os.path.join(dir, "dj-backups"), what)
        except Exception as e:
            return f"the safety copy of rekordbox's library couldn't be made ({e}), so nothing was written to rekordbox"
    return ""


def safe_copy(db_file, folder, what=COPIES):
    """rekordbox's whole library (master.db, -wal, -shm) into folder/rekordbox-start/<time>/, checked byte for byte;
    the last KEEP stay. The copy's folder, or the newest one's when nothing changed since. Raises when it can't be
    made whole."""
    import rekordbox
    home = os.path.join(folder, what)
    os.makedirs(home, exist_ok=True)
    now, note = [list(s) if s else None for s in stamp(db_file)], os.path.join(home, "last.json")
    last = _load(note)
    if last.get("stamp") == now and os.path.isfile(os.path.join(home, str(last.get("at")), os.path.basename(db_file))):
        return os.path.join(home, last["at"])
    at, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while os.path.exists(os.path.join(home, at)):
        n += 1
        at = f"{at[:15]}-{n}"
    out = os.path.join(home, at)
    os.makedirs(out)
    for f in (db_file, db_file + "-wal", db_file + "-shm"):
        if f == db_file or os.path.isfile(f):
            to = os.path.join(out, os.path.basename(f))
            shutil.copy2(f, to)
            if rekordbox.sha(f) != rekordbox.sha(to):
                raise RuntimeError("the copy didn't come out whole")
    if [list(s) if s else None for s in stamp(db_file)] != now:
        raise RuntimeError("the library changed while it was copied")
    _save(note, {"at": at, "stamp": now})
    for old in sorted(d for d in os.listdir(home) if os.path.isdir(os.path.join(home, d)))[:-KEEP]:
        shutil.rmtree(os.path.join(home, old), ignore_errors=True)
    return out


class Yours:
    """One run's look: edits {rel: {place: {key: when}}} (set or changed), gone {rel: {key: (when, place)}} (took out),
    grid {rel: [when, side]} (moved in rekordbox), won {rel: side} (which of rekordbox's libraries has the song as you
    left it last: its cues are the shared ones, but for a cue you changed elsewhere), both {rel: (won, other)} (changed in
    both), agreed {rel: keys} (changed in two places, settled: clash), unsure (can't be told: rekordbox's song is left alone),
    his (every song that is yours, from this run or before), dropped (a waiting redo let go), refused (writes left
    out)."""

    def __init__(self):
        self.edits, self.gone, self.grid, self.won, self.both, self.unsure = {}, {}, {}, {}, {}, set()
        self.his, self.new, self.dropped, self.refused = set(), set(), set(), []
        self.agreed, self.sent = {}, {}
        self.left = set()  # songs no record tells anything of (unnoted): yours from now on
        self.held = {}  # {rel: {place: {key: cue}}}: your edits as they were read, before anything is written
        self.saved = {}  # {rel: {place: keys}}: what only a player's own save changed (_players_save), no edit of yours
        self.took = {}  # {rel: {key: (place, when, cue)}}: the song's other cues, taken as you left them there (take)

    def settle(self, rel):
        """Which of rekordbox's two libraries you changed the song in last."""
        at = {}
        for name, keys in (self.edits.get(rel) or {}).items():
            at[side(name)] = max([at.get(side(name), 0), *keys.values()])
        for when, name in (self.gone.get(rel) or {}).values():
            at[side(name)] = max(at.get(side(name), 0), when)
        if rel in self.grid:
            at.setdefault(self.grid[rel][1], self.grid[rel][0] if len(at) == 0 else 0)
        at.pop("", None)
        if at:
            self.won[rel] = max(at, key=lambda k: (at[k], k == "mac"))
            if len(at) > 1:
                self.both[rel] = (self.won[rel], next(k for k in at if k != self.won[rel]))


def _mem_near(key, cues):
    """The keys in cues that are this one: itself, or a memory cue at the same time (a library's own rounding)."""
    import cues as c
    if not key.startswith("mem:"):
        return [key] if cues.get(key) else []
    ms = int(key[4:])
    return [k for k, v in cues.items() if v and k.startswith("mem:") and abs(int(k[4:]) - ms) <= c.SAME_MS]


def _marks(state):
    """A short sign of what the state says each library held (state "by"): one that doesn't fit was written by an older
    version of The Crate, which didn't know which songs are yours."""
    by = {}
    for rel, t in sorted((state.get("tracks") or {}).items()):
        for name, v in (t or {}).items():
            if name != "truth" and v:
                line = json.dumps([rel, v, t.get("truth")], sort_keys=True).encode()
                by[name] = zlib.crc32(line, by.get(name, 0))
    return by


def keep_state(dir, state, sure=(), was=None):
    """Saves cues-state.json, signed (_marks) for the places it's known of: those looked at just now (sure), and those
    whose sign fitted before (was: signed())."""
    import cues
    by = _marks(state)
    state["by"] = {n: v for n, v in by.items() if n in sure or n in (was if was is not None else signed(state))}
    cues.save(os.path.join(dir, "cues-state.json"), state)


def records(dir):
    """cues-state.json. Damaged, or gone while The Crate has cued songs before: "lost" says so (the libraries looked at
    since, unnoted()), kept till each of them was."""
    import cues
    path = os.path.join(dir, "cues-state.json")
    state = cues.load(path, None)
    if isinstance(state, dict) and isinstance(state.get("tracks"), dict):
        return state
    lost = os.path.exists(path) or bool(cues.load(os.path.join(dir, "cues-history.json"), []))
    return {"tracks": {}, **({"lost": []} if lost else {})}


def unnoted(dir, state, places, rels, data, keep=True):
    """No usable record of what the libraries held (records): nothing tells which of two differing cues is the newer, or
    whether a missing one was taken out. So each library stays as it is wherever they differ: such a cue gets no shared
    one, what each holds is what it was last in step with, and the song is yours (state "left", for find()): no
    step of The Crate's own touches it. A cue you change afterwards goes everywhere as ever. A library with no cue at
    all is a new one and gets them. Returns how many songs differ. Without the smart cues' notes too, every song here
    may have cues you took out: none gets any by itself."""
    import bartag
    import cues
    import smartcues
    main = [p for p in places if p.kind in RB + ("engine",) and not (cues.FOLLOW and p.kind != "mac")]
    songs = data.get("songs") or {}
    noted = bool(data.get("yours")) or any(smartcues.cued(s) for s in songs.values() if isinstance(s, dict))
    left = set()
    if data.get("lost"):  # (smart-cues.json was damaged: which songs are yours was in it)
        left |= {r for r in rels if r in state["tracks"] or r in (state.get("met") or ())}
    if "lost" not in state and not state["tracks"] and not os.path.exists(os.path.join(dir, "cues-state.json")):
        tpl = bartag.chosen(dir)  # (cues shared for the first time, unless an edit of yours was noted before, or The
        # Crate's own names are in a library while its notes are gone too)
        if data.get("hands") or not songs and any(v and bartag.strip(v.get("name") or "", tpl) != (v.get("name") or "")
                                                  for p in main for r in rels for v in (p.cues(r) or {}).values()):
            state["lost"] = []
    if "lost" not in state:
        state["left"] = sorted(left)
        return 0
    if not noted and not state["lost"]:
        left |= set(rels)
    new = [p for p in main if p.name not in state["lost"] and any(any((p.cues(r) or {}).values()) for r in rels)]
    differ = {}  # {rel: keys}
    for rel in rels if new else ():
        have = [(p, {k: cues.clean(v) for k, v in p.cues(rel).items() if v}) for p in main
                if p.cues(rel) is not None and rel not in p.failed and (p in new or p.name in state["lost"])]
        if not any(h for _, h in have):
            continue
        t = state["tracks"].get(rel) or {}
        truth = dict(t.get("truth") or {})
        for key in {k for _, h in have for k in h}:
            if any(_mem_near(key, {k: 1}) for k in truth if k != key):
                continue  # (the same memory cue, at another library's rounding)
            ref = next(h[key] for _, h in have if h.get(key))
            if all(_alike(p, key, rel, h, ref) for p, h in have):
                truth[key] = truth.get(key) or ref
            else:
                truth.pop(key, None)
                differ.setdefault(rel, set()).add(key)
        if keep:
            state["tracks"][rel] = {**t, "truth": truth, **{p.name: h for p, h in have if h and p in new}}
    if keep:
        by = _marks(state)
        state["by"] = {**(state.get("by") or {}), **{p.name: by[p.name] for p in new if p.name in by}}
        state["lost"] = sorted({*state["lost"], *(p.name for p in new)})
        for rel, keys in differ.items():  # (rekordbox's isn't the shared one either when you change another cue: take)
            state.setdefault("loose", {}).setdefault(rel, {}).update(dict.fromkeys(sorted(keys), time.time()))
    state["left"] = sorted(left | set(differ))
    return len(differ)


def _alike(p, key, rel, have, ref):
    """True when a library holds this cue as another one does (ref), as far as it can: a stick's file with no names in
    it goes by the time alone."""
    import cues
    v = next((have[k] for k in _mem_near(key, have)), None)
    want = cues.project(p.kind, key, ref, rel)
    if not v or not want:
        return not v and not want
    return cues.same(p.kind, key, rel, v, want) or p.kind == "usbanlz" and not any(
        c.get("name") or c.get("color") for c in have.values()) and all(
            cues.near(p.kind, rel, v.get(f), want.get(f)) for f in ("ms", "end"))


def signed(state):
    """The places whose record in the state is this version's own."""
    had = state.get("by") or {}
    return {n for n, v in _marks(state).items() if had.get(n) == v}


def _fresh(state, places):
    """The places the state says nothing of yet: all it will say of them is this version's own."""
    return {p.name for p in places} - {n for t in (state.get("tracks") or {}).values() for n, v in (t or {}).items() if v}


def recall(dir, state, places, rels, sent, known=lambda rel, kind, have: {}):
    """What you changed before this version looked: an older one took a cue of yours in as if it were its own, so the
    state alone no longer tells. A cue that isn't what The Crate itself last wrote in that library (cues-history.json)
    is yours; one on the stick it never wrote, when rekordbox's other libraries have it otherwise. Where the shared cues
    lost it, the state gets what The Crate wrote, so find() sees your change. Returns {rel: {key: (cue, when,
    place)}}. Only its bar number, or its colour as a deck shows it, tells nothing; nor does what a stopped run may
    have put in (sent: cues.sending)."""
    import bartag
    import cues
    tpl = bartag.chosen(dir)
    fits, out = signed(state), {}
    old = [p for p in places if p.kind in RB + ("engine",) and p.name not in fits and not (cues.FOLLOW and p.kind != "mac")
           and any((t or {}).get(p.name) for t in (state.get("tracks") or {}).values())]
    if not old:
        return out
    last, ever = {}, {}
    for run in cues.load(os.path.join(dir, "cues-history.json"), []):
        for h in run.get("changes") or []:
            if not h.get("lost"):
                last[h["place"], h["rel"], h["key"]] = h["old" if run.get("undone") else "new"]
                if h["new"]:
                    ever.setdefault((h["rel"], h["key"]), []).append(h["new"])
    for p in old:
        bare = {}
        for rel in rels:
            have, t = p.cues(rel), (state["tracks"].get(rel) or {})
            if not have or rel in p.failed or not t.get(p.name) or rel in ((state.get("held") or {}).get(p.name) or {}):
                continue
            nameless = p.kind == "usbanlz" and not any(v.get("name") or v.get("color") for v in have.values() if v)

            def alike(key, a, b):
                return bool(a) == bool(b) and (not a or cues.same(p.kind, key, rel, a, b) or nameless and all(
                    cues.near(p.kind, rel, a.get(f), b.get(f)) for f in ("ms", "end")))

            def as_ours(key, v, was):
                if not v or not was:
                    return alike(key, v, was)
                a, b = ({**c, "name": bartag.strip(c.get("name"), tpl)} for c in (v, was))
                return any(alike(key, a, {**b, "color": c}) for c in
                           [b.get("color"), *(d for d, full in cues.DECK.items() if full == b.get("color"))])
            truth, put = t.get("truth") or {}, (sent.get(p.name) or {}).get(rel) or {}
            auto = {k for k, pid in known(rel, p.kind, have).items() if pid is not None}  # (The Crate's own, not taken off)
            for key, v in have.items():
                if not v or not alike(key, v, t[p.name].get(key)):
                    continue  # (changed since the last run: find)
                was = last.get((p.name, rel, key))
                if was is None:
                    libs = [t[n] for n in t if n != p.name and side(n) and t[n] and
                            (n == "mac" or n.partition("@")[2] == p.name.partition("@")[2])]
                    if (p.name, rel, key) in last or p.kind != "usbanlz" or not libs or any(alike(
                            key, v, cues.project(p.kind, key, b[key], rel) if b.get(key) else None) for b in libs):
                        continue
                    was = libs[0].get(key)
                now = cues.project(p.kind, key, truth[key], rel) if truth.get(key) else None
                if key in auto and alike(key, v, now) or any(as_ours(key, v, o) for o in (was, *put.get(key, ()))) or \
                        was and _players_save(p, rel, {key}, have, {**t[p.name], key: was}, truth):
                    continue
                at = p.time(rel, key)
                out.setdefault(rel, {})[key] = (v, at, p.name)
                # (what yours replaced is back, or another cue of The Crate's own, or none as it once had one there: "gone")
                put_back = now and alike(key, was, now) or key in known(rel, p.kind, {key: now or v})
                if alike(key, v, now) or not put_back and any(alike(key, v, e) for e in ever.get((rel, key), ())):
                    continue  # (the shared cues have it, or had it and you changed it since: The Crate's own is no change)
                if (p.name, rel, key) not in last and any(q.kind == "mac" and q.cues(rel) is not None and
                                                          q.time(rel, key) >= at for q in places):
                    continue  # (later on the Mac: only not on the stick yet)
                bare.setdefault(rel, {})[key] = was
        for rel, keys in bare.items():
            state["tracks"][rel][p.name] = {k: v for k, v in {**state["tracks"][rel][p.name], **keys}.items() if v}
    return out


def find(dir, state, places, rels, data, truth, sent, twins=lambda rel: ()):
    """What you did since the last run (Yours); the songs are marked in data (smart-cues.json, saved by the caller).
    truth(rel): the shared cues; sent: what a stopped run may have put in (cues.sending)."""
    import cues
    me, songs = Yours(), data.setdefault("songs", {})
    me.sent, me.fits = sent, signed(state) | _fresh(state, places)
    before = recall(dir, state, places, rels, sent, lambda rel, kind, have: cues.smart_known(
        rel, songs.get(rel) or {}, twins(rel), kind, have))
    try:
        last = os.path.getmtime(os.path.join(dir, "cues-state.json"))
    except OSError:
        last = float("inf")  # (a first run: nothing to compare with)
    wiped = cues.smart_wiped(rels, places, state)
    seen = cues.read_before({"tracks": {}, **state, "read": [n for k in ("read", "readAt", "apart") for n in state.get(k) or ()]})
    main = [p for p in places if p.kind in RB + ("engine",) and not (cues.FOLLOW and p.kind != "mac")]
    files = next((p for p in places if p.kind == "usbanlz"), None)
    for rel in rels:
        t = (state.get("tracks") or {}).get(rel) or {}
        if rel not in (state.get("rows") or {}) and t.get("mac") and t.get("alone") and t["alone"] != t["mac"]:
            continue  # (an older version's state, cues not kept in step then: what they held isn't noted, smart_touched)
        waits = (state.get("clash") or {}).get(rel) or {}
        for p in main:
            have = p.cues(rel)
            if have is None or rel in p.failed:
                continue
            since = (state.get("readAt") or {}).get(p.name) or last
            shared, base = truth(rel) or {}, {k: v for k, v in cues.smart_base(state, rel, p.name).items() if v}
            put = (sent.get(p.name) or {}).get(rel) or {}
            hit = cues._set_now(rel, [p], state, shared, sent)
            if p.kind == "usbanlz" and hit and not any(v.get("name") or v.get("color") for v in have.values() if v):
                hit = {k for k in hit if not base.get(k) or any(  # (a file that holds no names: none was taken off)
                    not cues.near(p.kind, rel, have[k].get(f), base[k].get(f)) for f in ("ms", "end"))}
            saved = _players_save(p, rel, hit, have, base, shared)
            if saved:
                me.saved.setdefault(rel, {})[p.name] = saved
                hit -= saved
            empty = p.kind != "mac" and seen(p, rel)  # (read by the last run, and no cue then: any now is yours)
            if not base and (p.kind == "mac" or empty):  # (this Mac's, never in step: yours if set since)
                fresh = {k for k, v in have.items() if v and (empty or p.time(rel, k) > since)
                         and not cues.same(p.kind, k, rel, v,
                                           cues.project(p.kind, k, shared[k], rel) if shared.get(k) else None)
                         and not any(o and cues.same(p.kind, k, rel, v, o) for o in put.get(k, ()))}
                hit |= fresh - (set(cues.smart_known(rel, songs.get(rel) or {}, twins(rel), p.kind, have))
                                if fresh else set())
            if hit:
                me.edits.setdefault(rel, {})[p.name] = {k: p.time(rel, k) for k in hit}
            if p.name in wiped:
                continue
            held = ((state.get("held") or {}).get(p.name) or {}).get(rel)
            row, was = cues.row_of(p, rel, places), ((state.get("rows") or {}).get(rel) or {}).get(p.name)
            if was is not None and was != row or was is None and (p.have[rel].get("created") or 0) > since:
                continue  # (another row than then: it never had the cue)
            old = {k for k, v in (t.get(p.name) or {}).items() if v} - set(base) if held is not None and p.kind in RB \
                else set()  # (gone from rekordbox when an earlier run read it, and never taken in: a version before
            # this one, or rekordbox was open then. A cue that never got there isn't in what it was in step with)
            for key in sorted(set(base) | old):
                if _mem_near(key, have) or None in put.get(key, ()) or \
                        not (_mem_near(key, shared) or (held or {}).get(key)):  # (a cue the shared ones let go before)
                    continue
                if (waits.get(key) or {}).get(p.name, [0, 0])[1] is None:  # (known: _still_waiting has when)
                    continue
                at = _took_out(me, p, rel, key, since, state, files, seen=key in old)
                if at and at >= (me.gone.get(rel, {}).get(key) or (0,))[0]:
                    me.gone.setdefault(rel, {})[key] = (at, p.name)
    if not cues.FOLLOW:
        known = set(rels)
        me.grid = {r: w for r, w in _load(os.path.join(dir, GRIDS)).items() if r in known and isinstance(w, list)}
    marks = data.setdefault("yours", {})
    me.left = {r for r in (state or {}).pop("left", ()) if r not in marks}  # (unnoted)
    data.pop("lost", None)
    for rel in me.left:
        marks[rel] = time.time()
    me.new = (set(me.edits) | set(me.gone) | set(me.grid) | set(before)) - me.unsure
    for rel in me.new:
        marks[rel] = time.time()
        me.settle(rel)
    _hand(me, before, places, data)
    _still_waiting(me, state, main, rels)
    here = {p.name: p for p in places}
    me.held = {rel: {n: {k: dict(here[n].cues(rel)[k]) for k in keys if here[n].cues(rel).get(k)} for n, keys in e.items()}
               for rel, e in me.edits.items()}
    me.his = {r for r in rels if r in marks} | me.unsure
    _own(me, before, places, songs)
    for rel in me.his:
        song = songs.get(rel)
        if not isinstance(song, dict):
            continue
        song["touched"] = 1
        if any(song.get(k) for k in WAITING) or song.get("again") is True:
            me.dropped.add(rel)
            if song.get("again") is True:
                song["again"] = "mine"  # (what the page says of it: left as you have it)
            for k in WAITING:
                song.pop(k, None)
    return me


def _own(me, before, places, songs):
    """Notes on a song's smart cue record which cues you set yourself (song "mine": {key: [ms, when]}): one of these is
    never The Crate's, even at a spot and with a name it once used (cues.smart_fix)."""
    here = {p.name: p for p in places}
    both = {"mac", "usbanlz"} <= {p.kind for p in places}
    for rel in me.his if both else ():  # (gone everywhere since: no longer noted)
        note, have = (songs.get(rel) or {}).get("mine"), [p.cues(rel) or {} for p in places]
        for key in [k for k in note or () if not any(_mem_near(k, h) for h in have)]:
            note.pop(key)
    for rel in set(me.edits) | set(before):
        song = songs.get(rel)
        if not isinstance(song, dict):
            continue
        note = song.setdefault("mine", {})
        for key, (v, at, _) in (before.get(rel) or {}).items():
            note[key] = [v["ms"], at]
        for name, keys in (me.edits.get(rel) or {}).items():
            for key, at in keys.items():
                v = here[name].cues(rel).get(key)
                if v and at >= (note.get(key) or (0, 0))[1]:
                    note[key] = [v["ms"], at]


def _hand(me, before, places, data):
    """Notes where in rekordbox you changed each song's cues last (data "hands": {rel: [when, side, [ms of the cues
    you set there]]}): the grid you had in front of you there is the song's (gridedit.hand)."""
    here, hands = {p.name: p for p in places}, data.setdefault("hands", {})
    for rel in me.new:
        at = [(when, side(n), key, (here[n].cues(rel) or {}).get(key)) for n, keys in (me.edits.get(rel) or {}).items()
              for key, when in keys.items()]
        at += [(when, side(n), key, None) for key, (when, n) in (me.gone.get(rel) or {}).items()]
        at += [(when, side(n), key, v) for key, (v, when, n) in (before.get(rel) or {}).items()]
        at = [a for a in at if a[1]]
        if not at:
            continue
        when, where = max(a[:2] for a in at)
        ms = {a[3]["ms"] for a in at if a[1] == where and a[3]}
        was = hands.get(rel) or [0, "", []]
        if was[1] == where:  # (those of before that are still there)
            now = [v["ms"] for p in places if side(p.name) == where for v in (p.cues(rel) or {}).values() if v]
            ms |= {m for m in was[2] if any(abs(m - n) <= OWN_MS for n in now)}
        hands[rel] = [when, where, sorted(ms)]


def hands(dir, src, usb, label, rels, is_open, master=None):
    """_hand's notes as the next cue run will make them, read before it (the grids go first): the libraries are only
    looked at, and nothing is kept. label: the USB's own in the cue state."""
    import cues, smartcues
    was, cues.LABEL = cues.LABEL, label or ""
    try:
        state = records(dir)
        places, closers, _ = cues.gather(src, usb, rels, master, is_open, [], dir=dir, budget=0)
        try:
            cues.resaved(dir, places, state["tracks"], starts=state.get("starts"))
            data = smartcues.load(dir)
            unnoted(dir, state, places, rels, data)
            find(dir, state, places, rels, data, lambda r: (state["tracks"].get(r) or {}).get("truth") or {},
                 cues.sending(dir), cues.smart_copies(data["songs"]))
            return data["hands"]
        finally:
            for c in closers:
                c()
    finally:
        cues.LABEL = was


def is_own(song, place, key, rel, v):
    """True for a cue you set yourself (_own), unless you took The Crate's off at that spot on the page since."""
    import cues
    note = song.get("mine") or {}
    for k in _mem_near(key, dict.fromkeys(note, True)):
        ms, at = note[k]
        want = cues.project(place, key, {"ms": ms}, rel) if place != "serato" else {"ms": ms}
        if want and abs(v["ms"] - want["ms"]) <= OWN_MS and not any(
                t > at and abs(s * 1000 - ms) <= OWN_MS for s, t in song.get("cutat") or ()):
            return True
    return False


def _still_waiting(me, state, places, rels):
    """The cues of a clash() still waiting for your Go: each place's edit as it was seen first, with its time then (a
    later save of the song's file is no newer edit of this cue), as long as the place still has it so."""
    import cues
    for rel in set(state.get("clash") or ()) & set(rels):
        for key, sides in state["clash"][rel].items():
            for p in places:
                if p.name not in sides or p.cues(rel) is None:
                    continue
                (at, was), v = sides[p.name], p.cues(rel).get(key)
                if was is None and not _mem_near(key, p.cues(rel)):
                    if at >= (me.gone.get(rel, {}).get(key) or (0,))[0]:  # (the later of two places)
                        me.gone.setdefault(rel, {})[key] = (at, p.name)
                elif was is not None and v is not None and cues.same(p.kind, key, rel, v, was):
                    me.edits.setdefault(rel, {}).setdefault(p.name, {})[key] = at
                    p.have[rel].setdefault("times", {})[key] = at


def clash(me, rel, places, truth, bases, state, page):
    """A cue you changed in two libraries since the last run, each differently (or took out in one): it waits for your
    Go (safesync.Guard), as any cue two apps changed, and nothing of it is written or taken in meanwhile. Only that cue:
    the song's others go on. With a yes, or without asking, the newest wins. page: {key: when} of your edits on the
    page: a newer one there settles it. Returns the keys that wait (state "clash": each side as first seen)."""
    import cues
    edits, gone = me.edits.get(rel) or {}, me.gone.get(rel) or {}
    was, note, wait = (state.get("clash") or {}).get(rel) or {}, {}, set()
    here = {p.name: p for p in places if p.cues(rel) is not None and p.kind not in cues.OTHER}
    for p in here.values():  # (as the run before left it)
        getattr(p, "skip", {}).pop(rel, None)
    asks = cues.GUARD is not None and cues.GUARD.ask
    for key in sorted({k for e in edits.values() for k in e} | set(gone) | set(was)) if rel not in me.unsure else ():
        for p in here.values():  # (what a stopped run of The Crate's put in is no edit of yours)
            v = p.cues(rel).get(key)
            if v and key not in (edits.get(p.name) or {}) and any(
                    o and cues.same(p.kind, key, rel, v, o)
                    for o in ((me.sent.get(p.name) or {}).get(rel) or {}).get(key, ())):
                bases.setdefault(p.name, {})[key] = v
        sides = [(e[key], cues.RANK[here[n].kind], n, here[n].cues(rel)[key]) for n, e in edits.items()
                 if key in e and n in here and here[n].cues(rel).get(key)]
        if key in gone:
            sides.append((gone[key][0], -1, gone[key][1], None))
        libs = {}  # (each library's newest: rekordbox's files on the stick are ahead of its database there)
        for s in sorted(sides, key=lambda s: s[:2]):
            libs[group(s[2])] = s
        away = {n: s for n, s in (was.get(key) or {}).items() if n not in here}
        if not sides or page.get(key, float("-inf")) >= max(s[0] for s in sides):
            if away and asks and key not in page:
                note[key] = was[key]
                wait.add(key)
            continue
        win = max(sides, key=lambda s: s[:2])
        new = None if win[3] is None else cues.newest(rel, key, truth.get(key), [
            e for e in cues.edits_of(rel, key, here.values(), truth.get(key), bases)
            if e[2].name != gone.get(key, (0, ""))[1]])
        lost = [(n, v) for g, (_, _, n, v) in sorted(libs.items()) if g != group(win[2]) and (
            v is None or new is None or cues.lost_edit(here[n].kind, key, v, bases.get(n, {}).get(key) or (
                cues.project(here[n].kind, key, truth[key], rel) if truth.get(key) else None), new, rel))]
        if away and asks or lost and cues.GUARD is not None and not cues.GUARD.check(rel, key, (win[2], win[3]), lost):
            wait.add(key)
            note[key] = {**away, **{n: [at, v] for at, _, n, v in sides}}
            continue
        if win[3] is None:  # (taken out last: it comes out everywhere, take)
            for e in edits.values():
                e.pop(key, None)
        else:
            gone.pop(key, None)
        me.agreed.setdefault(rel, set()).add(key)
    for key in wait:
        gone.pop(key, None)
        if cues.GUARD is not None:
            cues.GUARD.held.add((cues.nfc(rel), key))
    for p in places if wait else ():
        old = getattr(p, "skip", {})
        p.skip = {**old, rel: wait | set(old.get(rel) or ())}
    if note:
        state.setdefault("clash", {})[rel] = note
    elif was:
        state["clash"].pop(rel)
        if not state["clash"]:
            state.pop("clash")
    return wait


def on_way(state, rel, keys, held):
    """Notes which of your own edits from elsewhere (keys) still wait to go into rekordbox (held: it's open), so a
    change you make there to another cue never takes them for The Crate's (take)."""
    left = sorted(k for k in set(keys) | set((state.get("way") or {}).get(rel) or ()) if (rel, k) in held)
    if left:
        state.setdefault("way", {})[rel] = left
    elif rel in (state.get("way") or {}):
        state["way"].pop(rel)
        if not state["way"]:
            state.pop("way")


def record(me):
    """What you did yourself, for this run's history: {rel: {key: {place: [when, the cue, or None: you took it out]}}}.
    Undo takes back what The Crate did with it, never the cue itself (standing)."""
    out = {}
    for rel, e in me.edits.items():
        for n, keys in e.items():
            for k, at in keys.items():
                if k in me.held[rel][n]:
                    out.setdefault(rel, {}).setdefault(k, {})[n] = [at, me.held[rel][n][k]]
    for rel, g in me.gone.items():
        for k, (at, n) in g.items():
            out.setdefault(rel, {}).setdefault(k, {})[n] = [at, None]
    for rel, t in me.took.items():
        for k, (n, at, v) in t.items():
            out.setdefault(rel, {}).setdefault(k, {}).setdefault(n, [at, v])
    return out


def undone(last, places, state):
    """record() of the run Undo takes back. One of a version that didn't keep it: a cue the shared ones have since that
    run, in a library that run didn't write it to, is one you set there."""
    import cues
    if last.get("chain") or isinstance(last.get("yours"), dict):
        return last.get("yours") or {}
    out, wrote = {}, {(c["place"], c["rel"], c["key"]) for c in last.get("changes") or [] if not c.get("lost")}
    for rel, was in (last.get("truth") or {}).items():
        now = {} if rel in (last.get("redone") or {}) else ((state.get("tracks") or {}).get(rel) or {}).get("truth") or {}
        for key, v in now.items():
            for p in places if v != was.get(key) else ():
                have = (p.cues(rel) or {}).get(key)
                if p.kind in RB + ("engine",) and have and (p.name, rel, key) not in wrote and \
                        cues.same(p.kind, key, rel, have, cues.project(p.kind, key, v, rel)):
                    out.setdefault(rel, {}).setdefault(key, {})[p.name] = [p.time(rel, key), have]
    return out


def last_word(did, rel, key):
    """The library where you changed a cue last in the run Undo takes back (undone): (place, when, cue), or None."""
    at = [(t, n, v) for n, (t, v) in ((did.get(rel) or {}).get(key) or {}).items()]
    if not at:
        return None
    t, n, v = max(at, key=lambda a: a[:2])
    return n, t, v


def standing(did, places, state, writes, done, given, *bases):
    """After Undo: a cue you set that is still where you set it stays your edit, and one you took out there stays out, so
    the next run takes it everywhere again instead of putting an older cue over it. bases: what each library held,
    {place: {rel: cues}}, beside the state's own; given: (rel, key) that went back to your edit on the page. Returns the
    songs."""
    import cues
    here, out = {p.name: p for p in places}, set()
    for rel in did:
        for key in did[rel]:
            name, at, was = last_word(did, rel, key)
            p, t = here.get(name), (state.get("tracks") or {}).get(rel) or {}
            if p is None or p.cues(rel) is None or (rel, key) in given:
                continue
            put = (writes.get(name) or {}).get(rel) or {} if name in done else {}
            now = put[key] if key in put else p.cues(rel).get(key)
            truth = (t.get("truth") or {}).get(key)
            if was is None and not now:
                if truth:
                    t["truth"].pop(key)
                    out.add(rel)
                if any((q.cues(rel) or {}).get(key) for q in places):
                    state.setdefault("off", {}).setdefault(rel, {})[key] = at
                    out.add(rel)
            elif was and now and cues.same(p.kind, key, rel, now, was):
                old = cues.project(p.kind, key, truth, rel) if truth else None
                if old and cues.same(p.kind, key, rel, now, old):
                    continue
                for b in (state["tracks"].setdefault(rel, {"truth": {}}).setdefault(name, {}),
                          *(b.setdefault(name, {}).setdefault(rel, {}) for b in bases)):
                    b.update({key: old}) if old else b.pop(key, None)
                out.add(rel)
    return out


def _players_save(p, rel, hit, have, base, shared):
    """Those of the changed cues (hit) that only a player's own save of the stick changed: the colour it gives by itself
    (cues.undeck), or all of the song's cues later or earlier by the file's start. Nor is it a pick of yours when a
    library that held no colour has the part's own one now, and the others hold another."""
    import cuemend
    import cues
    if not hit or p.kind not in ("usbdb", "engine"):
        return set()
    moved = {k: have[k]["ms"] - v["ms"] for k, v in base.items() if have.get(k)}
    by = max(moved.values(), key=abs, default=0)
    edge = cues.first(rel) + 1 if p.kind == "engine" else -1  # (no cue goes earlier than the song's start there)
    if len(moved) < 2 or not START[0] <= abs(by) <= START[1] or any(
            abs(m - by) > 1 and not (by < 0 and have[k]["ms"] <= edge) for k, m in moved.items()):
        by = 0
    out = set()
    for k in hit:
        v, was = have[k], base.get(k)
        if not was or (v.get("name") or "") != (was.get("name") or "") or not cues.near(
                p.kind, rel, v["ms"] - by, was["ms"]) and not (by < 0 and v["ms"] <= edge) or (v.get("end") or was.get("end")) and not cues.near(
                p.kind, rel, v["end"] - by if v.get("end") else None, was.get("end")):
            continue
        had, now, other = was.get("color"), v.get("color"), (shared.get(k) or {}).get("color")
        if now and cues.undeck(k, now) is None or cues.undeck(k, now) == cues.undeck(k, had) or cues.code(v) == cues.code(was) or \
                p.kind == "usbdb" and now in cuemend._forms(k, {"color": had}) or \
                not had and other and now and cues.code(v) == cues.code({"color": cues.part_color(v, {})}):
            out.add(k)
    return out


def _took_out(me, p, rel, key, since, state, files, seen=False):
    """When you took a cue out of a library that had it after the last run; 0 when that isn't so. A song it can't be
    told of is noted (me.unsure). seen: it was gone already when the last run read it, so the library may be older."""
    if p.kind == "engine":  # (no deck ever changed its cues: The Crate's own row)
        return p.have[rel].get("time") or 0
    if p.kind == "mac":
        count, noted = getattr(p, "count", None), state.get("rbCount")
        if not seen and count is not None and noted is not None and count <= noted:
            me.unsure.add(rel)  # (rekordbox changed nothing since, yet it's gone: an older library?)
            return 0
        at = p.have[rel].get("changed") or 0
        return at if at > since else getattr(p, "touched", 0) or time.time()
    touched = getattr(p, "touched", None)
    if p.kind == "usbdb" and files is not None and files.cues(rel) is not None:
        if _mem_near(key, files.cues(rel)) and not seen and (touched is None or touched > since):
            me.unsure.add(rel)  # (rekordbox writes a stick's files at once, its database later: they disagree)
        return 0
    seen = seen or p.name not in (state.get("readAt") or {})  # (a state from before runs noted when they read it)
    if touched is not None and touched <= since and not seen:
        me.unsure.add(rel)
        return 0
    return p.have[rel].get("time") or touched or time.time()


def take(me, rel, places, truth, bases, writes, hist, held, state, song, twins, page, serato=(), wait=()):
    """A song you changed: what you took out comes out everywhere, and (changed in rekordbox) its cues as they are
    there become the shared ones, but for a cue you changed in another place, which goes by its own time. page:
    {key: when} of the Cue Editor's waiting edits, which stay slot by slot (the newest wins, cues.pad_apply). serato:
    pads just taken from there. wait: cues that wait for your Go (clash)."""
    import cues
    for p in places if rel in me.his else ():
        for key in (me.saved.get(rel) or {}).get(p.name, ()):
            bases.setdefault(p.name, {})[key] = p.cues(rel)[key]
    offs = {k: v for k, v in ((state.get("off") or {}).get(rel) or {}).items()}
    for key, (at, _) in (me.gone.get(rel) or {}).items():
        offs[key] = at
    for key, at in list(offs.items()):
        if key in page and page[key] >= at or key in serato or key in wait:
            offs.pop(key)
            continue
        fresh = key in (me.gone.get(rel) or {})
        if not fresh and (truth.get(key) or any(key in e for e in (me.edits.get(rel) or {}).values())):
            offs.pop(key)  # (there again since: left)
            continue
        _off(rel, key, places, truth, bases, writes, hist, held)
    left = {k: at for k, at in offs.items() if k in (me.gone.get(rel) or {}) or _still(rel, k, places, state)}
    if left:
        state.setdefault("off", {})[rel] = left
    elif rel in (state.get("off") or {}):
        state["off"].pop(rel)
        if not state["off"]:
            state.pop("off")
    won = me.won.get(rel)
    if not won or rel in me.unsure:
        return
    edits = me.edits.get(rel) or {}
    there = [p for p in places if side(p.name) and p.cues(rel) is not None]
    way = set((state.get("way") or {}).get(rel) or ())
    ours = set(cues.smart_known(rel, song, twins, "mac", truth)) - way
    have = sorted((p for p in there if side(p.name) == won), key=lambda p: (p.kind == "usbdb", p.name))
    if not have:
        return
    src = max(have, key=lambda p: (len(edits.get(p.name) or {}), p.kind != "usbdb"))
    have, base = src.cues(rel), bases.setdefault(src.name, {})
    gave = (((state.get("labels") or {}).get(rel) or {}).get("gave")) or {}
    loose = {k for k in (state.get("loose") or {}).get(rel) or () if not truth.get(k)}
    for key in sorted(set(truth) | set(have)):
        if key in loose or key in page or key in serato or key in wait or key in (me.gone.get(rel) or {}) or \
                any(key in e for e in edits.values()):
            continue  # (what you changed yourself: merge() takes the newest, here and from a deck)
        v, now = have.get(key), truth.get(key)
        if not v:
            if now and key in ours and not any(_mem_near(key, p.cues(rel)) for p in there):
                _off(rel, key, places, truth, bases, writes, hist, held)  # (an auto cue rekordbox never got)
            continue
        want = cues.project(src.kind, key, now, rel) if now else None
        kept = {"name": now["name"]} if now and key in gave and now.get("name") and not v.get("name") and \
            now["name"] == gave[key][1] and cues.near(src.kind, rel, v["ms"], want["ms"]) else {}
        # (a name The Crate gave a cue without one: it only waits to go in)
        if {**v, **kept} == want or not (key in ours or key in gave and key not in way or not now):
            continue  # (else your own edit from another place, still on its way to rekordbox)
        for q in places:  # (what the others hold of it from us is no edit of theirs)
            w = (q.cues(rel) or {}).get(key)
            if w is not None and now and w == cues.project(q.kind, key, now, rel):
                bases.setdefault(q.name, {})[key] = w
        truth[key] = cues.clean({**{f: x for f, x in (now or {}).items() if f not in (want or {})}, **v, **kept})
        base[key] = v
        me.took.setdefault(rel, {})[key] = (src.name, src.time(rel, key), dict(v))


def _still(rel, key, places, state):
    """A cue you took out is still somewhere: in a place here, or in one that isn't in now (the USB)."""
    import cues
    here = {p.name: p for p in places if p.cues(rel) is not None}
    if any(_mem_near(key, p.cues(rel)) for p in here.values()):
        return True
    return any(key in (v or {}) for n, v in (state["tracks"].get(rel) or {}).items() if n not in ("truth", "alone")
               and not n.startswith("serato@") and n not in cues.OTHER and n not in here)


def _off(rel, key, places, truth, bases, writes, hist, held):
    """One cue out of the shared cues and of every place that has it (cues.merge never takes one out)."""
    for k in _mem_near(key, truth):
        truth.pop(k)
    for p in places:
        have = p.cues(rel)
        if have is None:
            continue
        base = bases.setdefault(p.name, {})
        keys = _mem_near(key, have)
        if not keys:
            base.pop(key, None)
        for k in keys:
            base[k] = have[k]
            if p.writable:
                writes.setdefault(p.name, {}).setdefault(rel, {})[k] = None
                hist.append({"rel": rel, "key": k, "place": p.name, "old": have[k], "new": None})
            else:
                held.add((rel, k))


def refuse(me, places, writes, force, fixed, problems, named=None):
    """The last look before anything is written: a cue you set, changed or took out in rekordbox or Engine since the
    last run is never changed there, unless what wins is newer and yours too (the Cue Editor's: force; another
    library's), or you pressed Put them back (fixed). A song it can't be told of is left as it is in rekordbox.
    named: {rel: pads} The Crate named this run (cuename.py): the name alone may go on your cue that has none."""
    import cues
    over = set()
    for p in places:
        for rel, w in list((writes.get(p.name) or {}).items()):
            if p.kind not in RB + ("engine",) or rel in fixed:
                continue
            edits, gone = me.edits.get(rel) or {}, me.gone.get(rel) or {}
            for key, new in list(w.items()):
                if not (p.kind in RB and rel in me.unsure):
                    v = (p.cues(rel) or {}).get(key)
                    mine = key in (edits.get(p.name) or {}) or (gone.get(key) or (0, ""))[1] == p.name
                    if not mine or key in force.get(rel, ()) or v == new or \
                            v and new and cues.same(p.kind, key, rel, v, new) or \
                            v and new and not v.get("name") and key in ((named or {}).get(rel) or ()) and \
                            {**new, "name": None} == {**v, "name": None} or \
                            any(key in e for n, e in edits.items() if n != p.name) or \
                            key in gone and gone[key][1] != p.name:
                        continue
                    over.add(rel)
                w.pop(key)
                me.refused.append((rel, key, p.name))
            if not w:
                writes[p.name].pop(rel)
        if p.name in writes and not writes[p.name]:
            writes.pop(p.name)
    if me.unsure:
        n = len(me.unsure)
        problems.append(f"{n} song{'s' * (n != 1)} with a cue missing in rekordbox that nobody took out there: left "
                        "exactly as rekordbox has " + ("them" if n != 1 else "it"))
    if over:
        n = len(over)
        problems.append(f"{n} song{'s' * (n != 1)} kept as you left {'them' if n != 1 else 'it'}: a change over your "
                        "own cues was refused")


def said(me):
    """One line for dj.log about this run ("" when you changed nothing since the last)."""
    if not me.new and not me.dropped and not me.refused:
        return ""
    s = lambda n: f"{n} song{'s' * (n != 1)}"  # noqa: E731
    out = [f"{s(len(me.new))} you changed kept as you left {'them' if len(me.new) != 1 else 'it'}"] if me.new else []
    out += [f"changed in rekordbox on this Mac and on the USB, each cue's own change kept: "
            f"{', '.join(sorted(me.both))}"] if me.both else []
    out += [f"a waiting auto cue step dropped on {s(len(me.dropped))}"] if me.dropped else []
    out += [f"refused over your work: {', '.join(sorted({f'{r} {k}' for r, k, _ in me.refused})[:5])}"] if me.refused else []
    return "; ".join(out)


def looked(me, places, full):
    """The places every song's cues were looked at in just now (keep_state)."""
    return {p.name for p in places if full and not getattr(p, "failed", None)} | me.fits


def note(dir, me, state, places, done):
    """When rekordbox's libraries were read (or last written by this run), for the next find(); the grids it knew
    are taken."""
    for p in places:
        if p.kind not in RB:
            continue
        state.setdefault("readAt", {})[p.name] = time.time() if p.name in done else getattr(p, "at", None) or time.time()
        count = getattr(p, "count", None)
        if p.name in done and getattr(p, "db", None) is not None:
            count = counter(p.db)
        if p.kind == "mac" and count is not None:
            state["rbCount"] = count
    path = os.path.join(dir, GRIDS)
    had = _load(path)
    if any(had.get(r) == w for r, w in me.grid.items()):
        _save(path, {r: w for r, w in had.items() if me.grid.get(r) != w})


def counter(db):
    """rekordbox's own count of the changes to its library (it goes up with every one)."""
    from sqlalchemy import text
    try:
        got = db.session.execute(text("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'")).scalar()
        return None if got is None else int(got)
    except Exception:
        return None
