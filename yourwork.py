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
import json, os, shutil, time

HOLD = "CRATE_RB_HOLD"  # (set for a run whose safety copy couldn't be made: rekordbox counts as open, nothing goes in)
GRIDS = "grids-yours.json"  # {rel: when a grid moved in rekordbox was seen} (gridedit.carry, taken by find)
PADS = "pads"  # smart-cues.json: {rel: {pad: ms}}, the hot cues you set in a library yourself, kept from then on
COPIES, KEEP = "rekordbox-start", 20
RB = ("mac", "usbdb", "usbanlz")  # (rekordbox's: this Mac's library, and the USB's own, its database and its files)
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
    left it last), both {rel: (won, lost)} (changed in both), unsure (can't be told: rekordbox's song is left alone),
    his (every song that is yours, from this run or before), dropped (a waiting redo let go), refused (writes left
    out)."""

    def __init__(self):
        self.edits, self.gone, self.grid, self.won, self.both, self.unsure = {}, {}, {}, {}, {}, set()
        self.his, self.new, self.dropped, self.refused = set(), set(), set(), []
        self.saved = {}  # {rel: {place: keys}}: what only a player's own save changed (_players_save), no edit of yours

    def settle(self, rel):
        """Which of rekordbox's two libraries you changed the song in last: that one has the whole song."""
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


def older(me, rel, edit):
    """The pads of a waiting Cue Editor edit you made before you changed the song in rekordbox: there you had the whole
    song in front of you, so it stays as you left it there. (A grid moved there says nothing of a cue.)"""
    import cueedit
    at = [t for n, keys in (me.edits.get(rel) or {}).items() if side(n) for t in keys.values()] + \
         [t for t, n in (me.gone.get(rel) or {}).values() if side(n)]
    if not at or rel in me.unsure:
        return set()
    return {k for k in cueedit.changed(edit) if (edit.get("times") or {}).get(k, edit.get("t", 0)) < max(at)}


def _mem_near(key, cues):
    """The keys in cues that are this one: itself, or a memory cue at the same time (a library's own rounding)."""
    import cues as c
    if not key.startswith("mem:"):
        return [key] if cues.get(key) else []
    ms = int(key[4:])
    return [k for k, v in cues.items() if v and k.startswith("mem:") and abs(int(k[4:]) - ms) <= c.SAME_MS]


def find(dir, state, places, rels, data, truth, sent, twins=lambda rel: ()):
    """What you did since the last run (Yours); the songs are marked in data (smart-cues.json, saved by the caller).
    truth(rel): the shared cues; sent: what a stopped run may have put in (cues.sending)."""
    import cues
    me, songs = Yours(), data.setdefault("songs", {})
    try:
        last = os.path.getmtime(os.path.join(dir, "cues-state.json"))
    except OSError:
        last = float("inf")  # (a first run: nothing to compare with)
    wiped = cues.smart_wiped(rels, places, state)
    main = [p for p in places if p.kind in RB + ("engine",) and not (cues.FOLLOW and p.kind != "mac")]
    files = next((p for p in places if p.kind == "usbanlz"), None)
    for rel in rels:
        t = (state.get("tracks") or {}).get(rel) or {}
        if rel not in (state.get("rows") or {}) and t.get("mac") and t.get("alone") and t["alone"] != t["mac"]:
            continue  # (an older version's state, cues not kept in step then: what they held isn't noted, smart_touched)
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
            if p.kind == "mac" and not base:  # (never in step: yours if set since)
                fresh = {k for k, v in have.items() if v and p.time(rel, k) > since
                         and not cues.same(p.kind, k, rel, v,
                                           cues.project(p.kind, k, shared[k], rel) if shared.get(k) else None)
                         and not any(o and cues.same(p.kind, k, rel, v, o) for o in put.get(k, ()))}
                hit |= fresh - (set(cues.smart_known(rel, songs.get(rel) or {}, twins(rel), "mac", have))
                                if fresh else set())
            if hit:
                me.edits.setdefault(rel, {})[p.name] = {k: p.time(rel, k) for k in hit}
                pads = {k[4:]: have[k]["ms"] for k in hit if k.startswith("hot:") and have.get(k)}
                if pads and rel not in me.unsure:  # (which pads, and where: droplayout.py counts from the drops you set)
                    data.setdefault(PADS, {}).setdefault(rel, {}).update(pads)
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
                at = _took_out(me, p, rel, key, since, state, files, seen=key in old)
                if at and at >= (me.gone.get(rel, {}).get(key) or (0,))[0]:
                    me.gone.setdefault(rel, {})[key] = (at, p.name)
    for rel, gone in list(me.gone.items()):  # (set again somewhere later: that one stays)
        for key, (at, name) in list(gone.items()):
            if any(key in cues._set_now(rel, [q], state, truth(rel) or {}, sent) and q.time(rel, key) > at
                   for q in places if q.name != name and q.cues(rel) is not None):
                gone.pop(key)
        if not gone:
            me.gone.pop(rel)
    if not cues.FOLLOW:
        known = set(rels)
        me.grid = {r: w for r, w in _load(os.path.join(dir, GRIDS)).items() if r in known and isinstance(w, list)}
    marks = data.setdefault("yours", {})
    me.new = (set(me.edits) | set(me.gone) | set(me.grid)) - me.unsure
    for rel in me.new:
        marks[rel] = time.time()
        me.settle(rel)
        if rel in me.both and rel in me.gone:  # (a cue out of the one you changed first, still in the last: it stays)
            last = [q for q in places if side(q.name) == me.won[rel] and q.cues(rel)]
            me.gone[rel] = {k: g for k, g in me.gone[rel].items() if side(g[1]) != me.both[rel][1]
                            or not any(_mem_near(k, q.cues(rel)) for q in last)}
    me.his = {r for r in rels if r in marks} | me.unsure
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


def take(me, rel, places, truth, bases, writes, hist, held, state, song, twins, page, serato=(), late=()):
    """A song you changed: what you took out comes out everywhere, and (changed in rekordbox) its cues as they are
    there become the shared ones, whole. page: {key: when} of the Cue Editor's waiting edits, which stay slot by slot
    (the newest wins, cues.pad_apply). serato: pads just taken from there. late: pads of an edit older than what you did
    in rekordbox (older): as they are there."""
    import cues
    for p in places if rel in me.his else ():
        for key in (me.saved.get(rel) or {}).get(p.name, ()):
            bases.setdefault(p.name, {})[key] = p.cues(rel)[key]
    offs = {k: v for k, v in ((state.get("off") or {}).get(rel) or {}).items()}
    for key, (at, _) in (me.gone.get(rel) or {}).items():
        offs[key] = at
    for key, at in list(offs.items()):
        if key in page and page[key] >= at or key in serato:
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
    ours = set(cues.smart_known(rel, song, twins, "mac", truth))
    for p in there:  # (changed in both of rekordbox's libraries: the one you changed last has the whole song)
        for key in edits.get(p.name) or {} if side(p.name) != won else ():
            bases.setdefault(p.name, {})[key] = p.cues(rel)[key]
            if key not in page and not truth.get(key) and not any(
                    _mem_near(key, q.cues(rel)) for q in there if side(q.name) == won):
                _off(rel, key, places, truth, bases, writes, hist, held)
    have = sorted((p for p in there if side(p.name) == won), key=lambda p: (p.kind == "usbdb", p.name))
    if not have:
        return
    src = max(have, key=lambda p: (len(edits.get(p.name) or {}), p.kind != "usbdb"))
    have, base = src.cues(rel), bases.setdefault(src.name, {})
    gave = (((state.get("labels") or {}).get(rel) or {}).get("gave")) or {}
    for key in sorted(set(truth) | set(have)):
        if key in page or key in serato or key in (me.gone.get(rel) or {}) or \
                any(key in e for n, e in edits.items() if side(n) in ("", won)):
            continue  # (what you changed yourself: merge() takes the newest, here and from a deck)
        v, now = have.get(key), truth.get(key)
        if not v:
            if now and (key in ours or key in late) and not any(_mem_near(key, p.cues(rel)) for p in there):
                _off(rel, key, places, truth, bases, writes, hist, held)  # (an auto cue rekordbox never got)
            continue
        want = cues.project(src.kind, key, now, rel) if now else None
        if v == want or not (key in ours or key in gave or key in late or not now):
            continue  # (else your own edit from another place, still on its way to rekordbox)
        for q in places:  # (what the others hold of it from us is no edit of theirs)
            w = (q.cues(rel) or {}).get(key)
            if w is not None and now and w == cues.project(q.kind, key, now, rel):
                bases.setdefault(q.name, {})[key] = w
        truth[key] = cues.clean({**{f: x for f, x in (now or {}).items() if f not in (want or {})}, **v})
        base[key] = v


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


def refuse(me, places, writes, force, fixed, problems):
    """The last look before anything is written: a cue you set, changed or took out in rekordbox or Engine since the
    last run is never changed there, unless what wins is newer and yours too (the Cue Editor's: force; another
    library's), or you pressed Put them back (fixed). A song it can't be told of is left as it is in rekordbox."""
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
                    lost = side(p.name) == (me.both.get(rel) or ("", None))[1]
                    if not mine or lost or key in force.get(rel, ()) or v == new or \
                            v and new and cues.same(p.kind, key, rel, v, new) or \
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
    out += [f"changed in rekordbox on this Mac and on the USB, the last change kept: "
            f"{', '.join(f'{r} ({w})' for r, (w, _) in sorted(me.both.items()))}"] if me.both else []
    out += [f"a waiting auto cue step dropped on {s(len(me.dropped))}"] if me.dropped else []
    out += [f"refused over your work: {', '.join(sorted({f'{r} {k}' for r, k, _ in me.refused})[:5])}"] if me.refused else []
    return "; ".join(out)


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
