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
that was a re-save of a cue the USB already had, which goes back to the USB's. A song with no re-saved, older or mixed
cue is left as it is, and so is a cue moved on a deck beside them (yours). Untouched songs (no cues of yours, a lone 1.1 aside)
also get The Crate's own cues back in song order and their waiting parts in empty pads (smartcues refill).

mend(): with rekordbox and Engine DJ closed and the USB in, through cues.sync (each library backed up first, one run
in the history: the page's Undo puts all of it back, the songs' smart cue notes too). Standard library only."""
import hashlib, json, os, shutil, subprocess, threading, time

import cues

FILE = "cue-mend.json"   # {"hidden": [run times]: the gray X, "doing": {"pid", "n"}, "done": {"run", "at", "line", "n"},
#                          "failed": {"run", "line"}, "undone": {"at", "line"}, "left": {run: [songs left out]}}
DECKS = "usbanlz@", "usbdb@", "engine@"
CHANGED = "The list changed. Look it over again, then press Put them back."
_memo, _side = {}, threading.Lock()


def _load(path, empty):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def _clock(dir):
    """Each MP3's measured start (mp3clock.py), in ms: a deck saves its cues again later by just that."""
    out = {}
    for rel, v in (_load(os.path.join(dir, "mp3-clock.json"), {}) or {}).items():
        if isinstance(v, dict) and isinstance(v.get("off"), (int, float)) and not v.get("why"):
            out[cues.nfc(rel)] = int(round(v["off"] * 1000))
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


def _code(c):
    return cues.nearest(c, {k: cues.HOT[k] for k in cues.MENU})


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
        return _code(a) == _code(b) if key.startswith("hot:") else \
            cues.nearest(a, dict(enumerate(cues.MEMORY))) == cues.nearest(b, dict(enumerate(cues.MEMORY)))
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
    if was.get("name") and not now.get("name") and _stale(rel, key, "color", now, (), clock):
        return "old", was  # (a nameless copy in a deck's colour over a named cue: a deck keeps a name it moves)
    return "moved", was  # (a new spot or name, a fine-tune on a deck in its own colour too: yours)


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


def _run_plan(runs, i, state, songs, pend, clock, smart, older, set_on):
    """plan() of one run: [song]. set_on: {rel: time} each song's cues were last set on the Mac or the page before."""
    run = runs[i]
    later = {(c["rel"], c["key"]) for r in runs[i + 1:] if not r.get("undone") for c in r.get("changes") or ()}
    later_songs = {rel for r in runs[i + 1:] if not r.get("undone")
                   for rel in set(r.get("redone") or {}) | set((r.get("mend") or {}).get("cues") or {})
                   | set((r.get("mend") or {}).get("notes") or {})}
    truth0, redone = run.get("truth") or {}, set(run.get("redone") or {})
    by = {}
    for c in run.get("changes") or ():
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
        for key, cs in sorted(by[rel].items(), key=lambda kv: (cues.letter(kv[0]) < 0, kv[0])):
            if (rel, key) in later:
                continue
            cur, was = now.get(key), truth0[rel].get(key)
            pre = next((c["old"] for p in ("usbanlz@", "usbdb@") for c in cs if c["place"].startswith(p)), None)
            kind, to = judge(rel, key, cur, was, older.get((rel, key), ()), pre, clock, shift)
            lost = [c for c in cs if c.get("lost") and c["place"] == "page"]
            if lost:  # (your Cue Editor edit, beaten that run: it wins)
                kind, to, yours, beaten = kind or "yours", cues.clean(lost[-1]["old"]), run.get("time"), True
            if kind == "moved" and not lost:  # (a move made on a deck, a fine-tune too: yours, as it is)
                kept.append({"key": key, "kind": "kept", "back": _show(key, cur), "what": "stays as you set it",
                             **({"color": cur["color"]} if cur.get("color") else {})})
                continue
            if kind is None or to == cur:
                continue  # (an add: as it is)
            kinds.add(kind)
            fix[key] = cues.clean(to)
            if kind in ("old", "mixed") and not yours:
                yours = set_on.get(rel) or run.get("time")
            back.append({"key": key, "kind": kind, "back": _show(key, to),
                         "what": _what("yours" if lost else kind, cur, to),
                         **({"color": to["color"]} if to and to.get("color") else {})})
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
        wait = _waiting(song) if free and smart else []
        order = free and (bool(wait) or _order(rel, song, target))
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
    for f in ("cues-history.json", "cues-state.json", "smart-cues.json", FILE, "mp3-clock.json", "cue-edits.json"):
        try:
            s = os.stat(os.path.join(dir, f))
            out.append((f, s.st_mtime_ns, s.st_size))
        except OSError:
            out.append((f, 0, 0))
    return tuple(out)


def plan(dir, smart=True, fresh=False):
    """The run to heal, or None: {"run": its time, "date": "Dec 21", "usb", "n": songs, "songs": [{"rel", "name",
    "fix": {key: cue or None}, "back": [{"key", "kind", "back": the cue in words, "what": what changes, "color"?}],
    "fill": [ids], "order", "yours": date or ""}]}.
    The newest run with the most such songs, not undone, not hidden; read only (kept till a file it reads changes)."""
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
    songs, pend, clock = _songs(dir), _pending(dir), _clock(dir)
    best, older, set_on = None, {}, {}
    for i, run in enumerate(runs):
        if isinstance(run, dict) and not run.get("undone") and not run.get("alone") and not run.get("chain") \
                and not run.get("mend") and run.get("time") not in hidden \
                and any(c.get("place", "").startswith(DECKS) for c in run.get("changes") or ()):
            got = _run_plan(runs, i, state, songs, pend, clock, smart, older, set_on)
            got = [x for x in got or () if x["rel"] not in set(left.get(run["time"]) or ())]  # (ones he left out)
            if got and (best is None or len(got) >= best["n"]):
                best = {"run": run["time"], "date": _day(run["time"]), "usb": run.get("usb", ""), "n": len(got),
                        "songs": got}
        for c in (run.get("changes") or ()) if isinstance(run, dict) else ():  # (each cue's earlier copies)
            for v in (c.get("old"), c.get("new")):
                if v:
                    older.setdefault((c["rel"], c["key"]), []).append(v)
            if c.get("place") in ("mac", "page") and not c.get("lost"):
                set_on[c["rel"]] = run.get("time")
    _memo.update(key=key, plan=best)
    return best


def digest(p):
    """The list the confirm showed, as one short code: Put them back goes only while the plan is still that list."""
    rows = sorted([x["rel"], x["fix"], x["fill"], bool(x["order"])] for x in (p or {}).get("songs") or ())
    return hashlib.sha1(json.dumps([(p or {}).get("run"), rows], sort_keys=True, default=str).encode()).hexdigest()[:16]


def note(dir, **kv):
    path = os.path.join(dir, FILE)
    data = _load(path, {}) or {}
    data = data if isinstance(data, dict) else {}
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
         backups=None, sync=None, h=None, skip=()):
    """Put them back: the plan's songs as it says, through cues.sync (sync: cues.py's own, run as the main program),
    only with rekordbox and Engine DJ closed and the USB in (both its libraries are in the fix). h: the list the
    confirm showed (digest()), refused when the plan is no longer that; skip: the songs he unticked there, left as
    they are and not offered again for that run. Returns (one line, done)."""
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
    skip = set(skip or ()) & {x["rel"] for x in p["songs"]}
    if skip:
        data = _load(os.path.join(dir, FILE), {}) or {}
        left = data.get("left") if isinstance(data, dict) and isinstance(data.get("left"), dict) else {}
        left[p["run"]] = sorted(set(left.get(p["run"]) or ()) | skip)
        note(dir, left=dict(list(left.items())[-20:]))
        p = {**p, "songs": [x for x in p["songs"] if x["rel"] not in skip]}
        p["n"] = len(p["songs"])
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
    said = f"Cues put back on {p['n']} song{'s' * (p['n'] != 1)}"
    note(dir, done={"run": p["run"], "at": mine["time"], "line": said, "n": p["n"]}, undone=None)
    return said, True
