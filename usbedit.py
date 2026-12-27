"""The Cue Editor's songs on the USB that The Crate didn't download ("usb:" + their place on the stick): the list,
one song's cues and grid in the page's form, and a Save. app.py calls this; the reading and writing is usbsongs.py,
run in the analyser's Python (pyrekordbox, mutagen). Standard library only.

Only the chosen USB (usb.txt), only real audio files outside its libraries (usbsongs.key_ok); a song here is never
moved, renamed or deleted, only its cues and grid change, and only on a Save from the Cue Editor."""
import json, os, subprocess, threading, time

import cueedit, dj, gridedit, usbsongs, yourwork

PRE = "usb:"
_lock = threading.Lock()
_busy = {"index": False}


def mine(f):
    return isinstance(f, str) and f.startswith(PRE)


def stick(dir):
    """Your main USB's folder while it is plugged in (known by its id, never its name: usbroles.py), else ""."""
    import usbroles
    try:
        return usbroles.main_in(dir)  # (VOLUMES: another folder for tests, as app.py)
    except (OSError, ValueError):
        return ""


def path(dir, f):
    """The song's file for a "usb:" key on the chosen USB ("" for anything else)."""
    usb = stick(dir)
    return (usbsongs.key_ok(usb, f[len(PRE):]) or "") if usb and mine(f) else ""


def run(dir, cmd, job, timeout=120):
    """usbsongs.py in the analyser's Python: its answer, or {"ok": False, "error": ...}. A save or flush is never
    stopped halfway (a library half-written): past the timeout it is left to finish on its own."""
    if not os.path.exists(dj.PY):
        return {"ok": False, "error": "The DJ tools aren't set up yet (the next sync sets them up)."}
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        p = subprocess.Popen([dj.PY, os.path.join(here, "usbsongs.py"), cmd], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=here, text=True)
    except OSError as e:
        return {"ok": False, "error": f"The USB's libraries couldn't be read ({e})."}
    try:
        out, _ = p.communicate(json.dumps(job), timeout=timeout)
    except subprocess.TimeoutExpired:
        if cmd in ("save", "flush"):
            threading.Thread(target=p.communicate, daemon=True).start()  # (finishes; its answer isn't needed)
            return {"ok": False, "error": "The USB is still being written. Load the song again in a minute."}
        p.kill()
        p.communicate()
        return {"ok": False, "error": "The USB took too long to answer."}
    try:
        return json.loads((out.strip().splitlines() or ["{}"])[-1])
    except ValueError as e:
        return {"ok": False, "error": f"The USB's libraries couldn't be read ({e})."}


def job(dir, **more):
    return dict({"usb": stick(dir), "dir": dir, "backups": os.path.join(dir, "dj-backups")}, **more)


def songs(dir):
    """The USB's songs for the Cue Editor's picker: what was last read at once, read again in the background when
    it is older than usbsongs.FRESH (the page asks again while "busy")."""
    usb = stick(dir)
    if not usb:
        return {"songs": [], "usb": ""}
    try:
        with open(os.path.join(dir, usbsongs.CACHE)) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    fresh = got.get("usb") == usb and time.time() - got.get("at", 0) < usbsongs.FRESH
    if not fresh:
        with _lock:
            go = not _busy["index"]
            _busy["index"] = True
        if go:
            def work():
                try:
                    run(dir, "index", job(dir), timeout=600)
                finally:
                    _busy["index"] = False
            threading.Thread(target=work, daemon=True).start()
    rows = got.get("songs") or [] if got.get("usb") == usb else []
    return {"songs": rows, "usb": os.path.basename(usb), "busy": _busy["index"], "problems": got.get("problems") or []}


def show(c, shift):
    return c and {**c, "s": round(c["ms"] / 1000 - shift, 4), "code": cueedit.code(c.get("color")),
                  "color": cueedit.color(cueedit.code(c.get("color"))) or c.get("color")}


def cues(dir, f):
    """One USB song as the Cue Editor's GET /api/dj/padcues gives a Mac song (None when it isn't there)."""
    if not path(dir, f):
        return None
    loaded = time.time()  # (before the read: a place changed while it's read counts as changed since)
    got = run(dir, "song", job(dir, key=f[len(PRE):]))
    if "cues" not in got:
        return {"pads": [None] * 8, "mem": [], "grid": None, "gridEdited": False, "gridUndo": False, "shift": 0,
                "notes": [got.get("error") or "This song's cues couldn't be read."], "waiting": False, "known": False,
                "usb": True, "places": []}
    shift = got.get("lead") or 0
    truth = got["cues"]
    g = got.get("grid")
    notes = list(got.get("notes") or [])
    if got.get("rekordboxOpen") and {"usbdb", "usbanlz", "mac"} & set(got.get("places") or []):
        notes.insert(0, "rekordbox is open: it gets your changes once you close it.")
    return {"pads": [show(c, shift) for c in cueedit.pads_of(truth)],
            "mem": sorted((show(c, shift) for k, c in truth.items() if k.startswith("mem:") and c), key=lambda c: c["ms"]),
            "grid": gridedit.page({"bpm": g[0], "ms": g[1]}, shift) if g else None, "gridEdited": False,
            "gridUndo": False, "shift": shift, "notes": notes, "waiting": bool(got.get("waiting")), "known": True,
            "usb": True, "places": got.get("places") or [], "differ": got.get("differ") or [], "loaded": loaded}


def keyed(pads, mem, shift):
    """The page's 8 pads and memory cues as {key: cue} on rekordbox's clock (as app.pad_keyed; None when they don't
    come through)."""
    def cue(c):
        if not isinstance(c, dict):
            return None
        ms = c.get("ms") if isinstance(c.get("ms"), int) and not isinstance(c.get("ms"), bool) \
            else int(round((float(c.get("s", 0)) + shift) * 1000))
        out = {"ms": max(0, ms), "name": str(c.get("name") or "")[:60],
               "color": cueedit.color(c.get("code")) or cueedit.color(cueedit.code(c.get("color"))) or "#28e214"}
        if isinstance(c.get("end"), int) and c["end"] > out["ms"]:
            out["end"] = c["end"]
        return out

    if not isinstance(pads, list) or len(pads) != 8:
        return None
    try:
        return cueedit.keys_of([cue(c) for c in pads], [cue(c) for c in (mem if isinstance(mem, list) else [])])
    except (TypeError, ValueError):
        return None


def said(got):
    """A save's answer as app.py's handlers give it: None when saved (or kept for a place that waits), else why."""
    if got.get("ok"):
        return None
    return got.get("error") or "Not saved."


def save(dir, body):
    """The Cue Editor's Save of a USB song's cues: written into every library on the stick that has it (and rekordbox
    on this Mac), each backed up first; a place that can't take it now keeps it until it can."""
    f = str(body.get("file", ""))
    if not path(dir, f):
        return "That song isn't on the USB any more."
    now = run(dir, "song", job(dir, key=f[len(PRE):]))
    if "cues" not in now or "lead" not in now:  # (its start couldn't be read: every cue would land off)
        return now.get("error") or "This song couldn't be read just now. Load it again."
    shift = now["lead"]
    base, want = keyed(body.get("base"), body.get("baseMem"), shift), keyed(body.get("pads"), body.get("mem"), shift)
    if base is None or want is None:
        return "Those cues didn't come through. Load the song again."
    if body.get("quantize") and now.get("grid"):
        g = gridedit.page({"bpm": now["grid"][0], "ms": now["grid"][1]}, shift)
        sent = [c for c in (body.get("pads") or []) + (body.get("mem") if isinstance(body.get("mem"), list) else [])
                if isinstance(c, dict)]
        kept = {c["ms"] for c in sent if isinstance(c.get("ms"), int) and not isinstance(c.get("ms"), bool)}
        want = cueedit.quantize(base, want, g, shift, kept)
    try:
        loaded = float(body.get("loaded") or 0)
    except (TypeError, ValueError):
        loaded = 0.0
    return said(run(dir, "save", job(dir, key=f[len(PRE):], base=base, want=want, loaded=loaded), timeout=600))


def grid(dir, body):
    """The Cue Editor's GRID on a USB song: written as its cues are. Undo and Reset are the Mac songs' (gridedit.py
    keeps their history); here the grid you had is in the libraries' backups."""
    f = str(body.get("file", ""))
    if not path(dir, f):
        return "That song isn't on the USB any more."
    if body.get("undo") or body.get("reset"):
        return "Undo and Reset work on your Mac's songs; on a USB song, set the grid again."
    try:
        bpm, t0, b0 = float(body["bpm"]), float(body["t0"]), int(body.get("b0") or 1)
        if not (20 <= bpm <= 400 and 0 <= t0 < 36000 and 1 <= b0 <= 4):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return "That grid didn't come through. Load the song again."
    now = run(dir, "song", job(dir, key=f[len(PRE):]))
    if "cues" not in now or "lead" not in now:
        return now.get("error") or "This song couldn't be read just now. Load it again."
    try:
        g = gridedit.from_page(bpm, t0, b0, now["lead"])
    except ValueError as e:
        return str(e)
    return said(run(dir, "save", job(dir, key=f[len(PRE):], grid=list(g)), timeout=600))


def grid_now(dir, f):
    got = cues(dir, f)
    return got and {"grid": got["grid"], "gridEdited": False, "gridUndo": False}


def waiting(dir):
    """Edits kept for a place that couldn't take them (usb-edits.json)."""
    try:
        with open(os.path.join(dir, usbsongs.EDITS)) as f:
            return bool(json.load(f))
    except (OSError, ValueError):
        return False


_last = {"flush": 0.0}


def flush(dir, now=False):
    """The kept edits, into the places that can take them now: at once when an app closed (now), else every two
    minutes while some wait (app.rekordbox_closes)."""
    if not stick(dir) or not waiting(dir) or (not now and time.time() - _last["flush"] < 120):
        return None
    if dj.busy(dir):  # (a deck update is going: it reads what you did in rekordbox first; these go in after it)
        return None
    if not dj.rb_open():  # (first a copy of the whole library, as every deck update makes)
        why = yourwork.safe_copies(dir, stick(dir), dj.rb_open)
        if why and why != "open":
            dj.log(dir, f"USB CUES PROBLEM: kept edits not written yet: {why}"[:300])
            _last["flush"] = time.time()
        if why:
            return None
    _last["flush"] = time.time()
    got = run(dir, "flush", job(dir), timeout=600)
    if got.get("error"):
        dj.log(dir, f"USB CUES PROBLEM: kept edits not written ({got['error']})"[:300])
    for key, bad in (got.get("problems") or {}).items():
        why = "; ".join(("" if p == "*" else usbsongs.WORDS.get(p, p) + ": ") + str(r) for p, r in bad.items())
        dj.log(dir, f'USB CUES PROBLEM: "{os.path.basename(key)}": {why}'[:300])
    return got
