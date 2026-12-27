"""Update decks by itself. Every change the decks carry (a cue, a beat grid, smart cues, a genre, a playlist) is
noted here; the page then runs the deck update about a minute after the last one, so a burst of edits is one run.
With your main USB plugged in it all goes on right then. Without it the Mac's DJ apps still update, and the USB
part waits: noted as pending until your main USB is next plugged in (usb.sh runs the update after its backup). Each
of dj.py's runs for Main says how it went (result()): its changes count as done only when Main itself took them all.
One run at a time is dj.py's own lock (.dj.lock, .dj-again).

decks-pending.json: {"gen": changes ever made, "acked": the last one Main has, "n": gen - acked (waiting), "last":
when the last one came, "running": {"at"}, "fails": {target: {"at", "why"}}
(target: "main", a kept stick's id, or "run" for a run that stopped short; each cleared by that target's own good
run), "fail": the latest of them (shown), "done": when the USB last got everything, "mac": the last change the
Mac's own libraries had, "rb":
rekordbox was open on the last run, "engine": {id: when} each USB whose Syncs when plugged in is off that your
press reached while Engine DJ was open on this Mac (hold())}. Each run acks only the changes made before it started
(gen then), so one made during a run, or by another run going at once, stays waiting.
CLI: `autodecks.py run DIR OUT` (one update, then what it left), `mark DIR KIND`."""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

FILE = "decks-pending.json"
QUIET = 60  # seconds after the last change before the update runs
# dj.log lines that mean the USB's part didn't go through (each writer says so there; dj.py never stops for one)
BAD = ("USB PROBLEM", "ENGINE PROBLEM", "SERATO PROBLEM", "REKORDBOX USB PROBLEM", "CUES PROBLEM", "GRID PROBLEM")
# a writer's own word inside a line about the USB (usb_tidy.say, layout.say: 'USB "Lexar": ...; PROBLEM: 2 files
# couldn't be moved'): a file that couldn't be moved, written or given room is a failure too
SAID_BAD = re.compile(r'USB "[^"]*": (?:.*?; )?PROBLEM: ((?:[^;]*?)(?:couldn\'t|no room)[^;]*)')
# What each of those says on the page when the line's own words are a program's error (tech), never a person's
PLAIN = (("REKORDBOX USB PROBLEM", "rekordbox on your USB couldn't be updated"),
         ("ENGINE PROBLEM", "Engine DJ couldn't be updated"), ("SERATO PROBLEM", "Serato couldn't be updated"),
         ("USB PROBLEM", "Your USB couldn't be updated"))
SOME = "Your decks didn't get everything"  # (any other)
TECH = re.compile(r"\w(?:Error|Exception|Interrupt|Iteration)\b|\bTraceback\b|\[Errno|\.py\b|\bobject has no attribute\b"
                  r"|\bduring iteration\b|\b[a-z_]\w*\.[A-Z]\w+[:(]|^[A-Z]\w+\(.*\)$|^'[^']*'$")
WHERE = re.compile(r" \(\w+\.py:\d+\)$")  # (where it stopped, dj.stopped: for the log)
HERE = os.path.dirname(os.path.abspath(__file__))


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            rec = json.load(f)
        if isinstance(rec, dict):
            return rec
    except (OSError, ValueError):
        pass
    return {}


def change(dir, fn):
    """Read, change and write the record under a lock (the page and a run may both write it)."""
    path = os.path.join(dir, FILE)
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        rec = load(dir)
        fn(rec)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(rec, f)
        os.replace(tmp, path)
        return rec


def _gen(rec):
    return int(rec.get("gen", rec.get("n") or 0) or 0)  # (a record from before gen: its waiting ones)


def _acked(rec):
    return int(rec.get("acked", _gen(rec) - int(rec.get("n") or 0)) or 0)


def gen(dir):
    """The changes made so far (a run that starts now carries these)."""
    return _gen(load(dir))


def mark(dir, kind="edit", now=None):
    """A change the decks carry has been made."""
    def fn(rec):
        g, a = _gen(rec) + 1, _acked(rec)
        rec.update(gen=g, acked=a, n=g - a)
        rec["last"] = now or time.time()
        kinds = rec.setdefault("kinds", {})
        kinds[kind] = kinds.get(kind, 0) + 1
    return change(dir, fn)


def due(dir, now=None, quiet=QUIET):
    """True once a minute has gone by since the last change (the update can run)."""
    rec = load(dir)
    return bool(rec.get("n")) and (now or time.time()) - float(rec.get("last") or 0) >= quiet


def done(dir, upto):
    """The main USB has every change made up to the run's start (upto: gen() then; changes made during the run stay
    pending for the next one, and two runs at once never take the same ones off twice)."""
    def fn(rec):
        g = _gen(rec)
        a = min(max(_acked(rec), int(upto)), g)
        rec.update(gen=g, acked=a, n=g - a)
        if not rec["n"]:
            rec.pop("kinds", None)
        rec["done"] = time.time()
        failed(rec, "main")
        failed(rec, "run")
    return change(dir, fn)


def failed(rec, who, why=None):
    """Sets (why) or clears (None) one target's failure in rec; the one shown is the latest still standing."""
    fails = rec.get("fails")
    if not isinstance(fails, dict):  # (a record from before: its failure was Main's)
        fails = {"main": rec["fail"]} if isinstance(rec.get("fail"), dict) else {}
    if why is None:
        fails.pop(who, None)
    else:
        fails[who] = {"at": time.time(), "why": why[:300]}
    rec["fails"] = fails
    if fails:
        rec["fail"] = max(fails.values(), key=lambda f: f.get("at") or 0)
    else:
        rec.pop("fail", None)


def result(dir, upto, ok, why="", who=""):
    """A deck run's word on the USB's part (dj.once): a problem a writer said is shown; else, when it was Main's run
    and Main itself took it (plugged in, its OK given), the changes made before it started are done. upto: gen() at
    its start (None: a USB you keep up to date, which never acks Main's). who: that kept stick's id: its failure is
    its own, shown until its own good run (a good run of Main's never clears it, nor the other way round)."""
    if upto is not None:  # (the Mac's own libraries took these, whatever the USB did: mac_due)
        change(dir, lambda rec: rec.update(mac=max(int(rec.get("mac") or 0), int(upto))))
    who = "main" if upto is not None else (who or "keep")
    if why:
        return change(dir, lambda rec: failed(rec, who, why))
    if ok and upto is not None:
        return done(dir, upto)
    if upto is None:
        return change(dir, lambda rec: (failed(rec, who), failed(rec, "run")))
    return load(dir)


def hold(dir, uid, on=True):
    """Your press reached a USB whose Syncs when plugged in is off (uid) while Engine DJ was open on this Mac, so its
    Engine library was left alone: the press is kept for it (dj.py: the first run once Engine DJ is closed writes it,
    as your press; app.rekordbox_closes starts one when it closes) and Main's changes stay waiting. on=False: a run
    wrote it (or said why not), the press is spent."""
    if not on and uid not in held(dir):
        return load(dir)  # (nothing held: no write at every run)

    def fn(rec):
        h = rec.get("engine") if isinstance(rec.get("engine"), dict) else {}
        if on:
            h[uid] = time.time()
        else:
            h.pop(uid, None)
        if h:
            rec["engine"] = h
        else:
            rec.pop("engine", None)
    return change(dir, fn)


def held(dir):
    """{id: when} of the USBs a press is kept for until Engine DJ closes (hold())."""
    h = load(dir).get("engine")
    return h if isinstance(h, dict) else {}


def _main_held(dir, h):
    """Main is one of the USBs held (by its id: usbroles)."""
    try:
        import usbroles
        sticks = usbroles.load(dir)["sticks"]
        return any(isinstance(sticks.get(i), dict) and sticks[i].get("role") == "main" for i in h)
    except Exception:
        return False


def mac_due(dir):
    """A change the Mac's own DJ libraries haven't had yet (the page restarted in the minute before its run): the
    update runs at start-up even without your main USB. A record from before this: its waiting ones, Main or not."""
    rec = load(dir)
    return _gen(rec) > int(rec.get("mac", _acked(rec)) or 0)


def plain(why, line=""):
    """why as the page may say it: a program's error is only for dj.log, so its line's plain sentence instead. What
    The Crate itself stopped with (RuntimeError: a sentence) is said as it is."""
    why = WHERE.sub("", why).removeprefix("RuntimeError: ")
    return next((w for tag, w in PLAIN if tag in line), SOME) if TECH.search(why) else why


def problems(text):
    """The first line that says the USB's part didn't go through, in plain words ("" when none)."""
    for line in text.splitlines():
        for b in BAD:
            if b in line:
                why = line.split(b, 1)[1].lstrip(" :")
                return plain((why.split(": ", 1)[-1] if why.startswith("on ") else why).strip(), line)
        m = SAID_BAD.search(line)
        if m:
            return plain(m.group(1).strip(), "USB PROBLEM")
    return ""


def finish(dir, rc, new_log, rb_open):
    """What a run left besides dj.py's own word (result): it isn't running any more, and a run that stopped short
    is one failure to show. Nothing is acked here: only dj.py knows whether Main itself took the changes."""
    why = "" if rc in (0, 75, None) else (problems(new_log) or "the update stopped before it finished")
    # (75: it waited its whole time for another run: that run carries these changes)

    def fn(rec):
        rec.pop("running", None)
        rec["rb"] = bool(rb_open)
        if why:
            failed(rec, "run", why)
    return change(dir, fn)


def run(dir, out, py=None):
    """One deck update (dj.py), then the record says how it went."""
    change(dir, lambda r: r.update(running={"at": time.time()}))
    logf = os.path.join(dir, "dj.log")
    start = os.path.getsize(logf) if os.path.isfile(logf) else 0
    rc = None
    try:
        rc = subprocess.run([py or sys.executable, os.path.join(HERE, "dj.py"), dir, out],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode
    finally:
        try:
            with open(logf, errors="replace") as f:
                f.seek(start)
                new = f.read()
        except OSError:
            new = ""
        finish(dir, rc if rc is not None else 1, new, rb())
    return rc


def rb():
    try:
        return subprocess.run(["/usr/bin/pgrep", "-x", "rekordbox"], capture_output=True).returncode == 0
    except OSError:
        return False


def standing(dir, rec):
    """The latest failure that can still be put right: Main's, the run's, and each USB you still keep up to date. A
    kept stick forgotten, switched off or made Main since never has its own good run again: its old failure is
    let go (Main's own is "main")."""
    fails = rec.get("fails")
    if not isinstance(fails, dict):
        return rec.get("fail") if isinstance(rec.get("fail"), dict) else None
    try:
        import usbroles
        roles = usbroles.load(dir)
        if roles.get("bad"):
            raise ValueError("bad")
        keep = {i for i, t in roles["sticks"].items() if isinstance(t, dict) and t.get("role") == "keep"}
    except Exception:  # (the roles can't be read: every failure stays shown, never one hidden)
        return rec.get("fail") if isinstance(rec.get("fail"), dict) else None
    left = [f for who, f in fails.items() if isinstance(f, dict) and (who in ("main", "run", "keep") or who in keep)]
    return max(left, key=lambda f: f.get("at") or 0) if left else None


def status(dir, main_in, main="", new_songs=0, auto=True):
    """The page's one status chip beside Send to decks, and the alert when an update failed: {"say", "busy", "fail",
    "tip"} (tip: the chip's hover, when there is more to it). auto: Main's Syncs when plugged in (off: what waits,
    waits for your press, never "in a moment")."""
    rec = load(dir)
    n = int(rec.get("n") or 0)
    if rec.get("running") and time.time() - float(rec["running"].get("at") or 0) < 3600:
        return {"say": "Sending\u2026", "busy": True, "fail": "", "tip": ""}
    fail = plain((standing(dir, rec) or {}).get("why", ""))  # (a record from before may hold a program's error)
    if fail:
        whole = fail == SOME or fail in dict(PLAIN).values()
        return {"say": "", "busy": False, "fail": ("" if whole else "Couldn't update your decks: ") + fail.rstrip(".") + ".",
                "tip": ""}
    # new_songs: songs not copied to Main yet (a count, or True when only that some are waiting): they wait for it
    # even with no edit waiting (a sync while Main is out marks none)
    songs = ("new songs" if new_songs is True else f"{new_songs} new song{'s' if new_songs != 1 else ''}") if new_songs else ""
    if n and main_in and _main_held(dir, held(dir)):  # (your press for Main, kept until Engine DJ closes: hold())
        return {"say": f"{n} change{'s wait' if n != 1 else ' waits'} for Engine DJ to close", "busy": False,
                "fail": "", "tip": "They go on when you close it"}
    if (n or songs) and not auto:  # (plugged in or not: plugging it in doesn't send them, your press does)
        what = " and ".join(w for w in (f"{n} change{'s' if n != 1 else ''}" if n else "", songs) if w)
        one = what in ("1 change", "1 new song")
        return {"say": f"{what[:1].upper() + what[1:]} wait{'s' if one else ''} for Send to decks", "busy": False,
                "fail": "", "tip": "Syncs when plugged in is off for " + (main or "your USB")}
    if (n or songs) and not main_in:
        what = " and ".join(w for w in (f"{n} change{'s' if n != 1 else ''}" if n else "", songs) if w)
        one = what in ("1 change", "1 new song")  # (one thing waits; "new songs", or two of them, wait)
        return {"say": f"{what[:1].upper() + what[1:]} wait{'s' if one else ''} for {main or 'your USB'}", "busy": False,
                "fail": "", "tip": "They go on the next time you plug it in"}
    if n:
        return {"say": "Sending in a moment", "busy": False, "fail": "", "tip": ""}
    if rec.get("rb"):
        return {"say": "Up to date", "busy": False, "fail": "", "tip": "rekordbox catches up when you close it"}
    return {"say": "Up to date", "busy": False, "fail": "", "tip": ""}


if __name__ == "__main__":
    cmd, d = sys.argv[1], sys.argv[2]
    if cmd == "run":
        rc = run(d, sys.argv[3])
        sys.exit(0 if rc in (0, 75) else 1)
    elif cmd == "mark":
        mark(d, sys.argv[3] if len(sys.argv) > 3 else "edit")
