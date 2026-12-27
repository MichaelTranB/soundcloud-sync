"""rekordbox, opened with a USB in while its two libraries there didn't list the same, keeps both: a second copy of one
of The Crate's playlists, "Pop (1)". It never goes by itself. Where it holds exactly the songs its list holds, the
Decks page says so in one line with one button, Remove the extra copy: the next deck run takes that copy off the USB
(rekordbox_usb.one, ledger.plan), the list itself stays, and Undo brings the copy back as it was. A copy with other
songs in it, and any list of your own, is never asked about nor touched.

dj-list-copies.json, per stick (usbcopy.ident()): {"now": [copies that may go], "drop": [Remove was pressed],
"gone": {copy: [song paths]} (for Undo), "back": {copy: [song paths]} (Undo was pressed), "kept": [the X was pressed]}.
Standard library only: the app runs on the Mac's own Python."""
import contextlib
import fcntl
import json
import os
import tempfile

from ledger import copy_of

FILE, LOCK = "dj-list-copies.json", ".list-copies.lock"


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    return got if isinstance(got, dict) else {}


@contextlib.contextmanager
def changing(d, stick):
    """This stick's part, to change: written back whole, the page and a deck run never over each other."""
    with open(os.path.join(d, LOCK), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load(d)
        was, e = json.dumps(data, sort_keys=True), dict(data.get(stick) or {})
        yield e
        e = {k: v for k, v in e.items() if v}
        data.pop(stick, None)
        if e:
            data[stick] = e
        if json.dumps(data, sort_keys=True) != was:
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".list-copies-", suffix=".json")
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(d, FILE))


def asked(d, stick):
    """What you pressed that the next deck run does: {"drop": [copies to take off], "back": {copy: [song paths]}}."""
    e = load(d).get(stick) or {}
    return {"drop": list(e.get("drop") or []), "back": dict(e.get("back") or {})}


def settle(d, stick, rec, lists, gone, did):
    """After a deck run: which copies are there now that may go; gone: {copy: [song paths]} it took off; did: what it
    read of asked(). rec: the library's record (ledger.py); lists: [(name, [keys])] as they stand now."""
    now, made = {n: set(ks) for n, ks in lists}, set(rec.get("made", []))
    may = [n for n in now if n not in made and copy_of(n) in made and now.get(copy_of(n)) == now[n]]
    with changing(d, stick) as e:
        want, back = set(e.get("drop") or []), dict(e.get("back") or {})
        e["now"] = may
        e["gone"] = {n: ps for n, ps in {**(e.get("gone") or {}), **gone}.items() if n not in now}
        for n in gone:
            if n not in want:  # (Undo was pressed while that run went on: it comes back with the next)
                back[n] = e["gone"].pop(n)
        e["back"] = {n: ps for n, ps in back.items() if n not in now and (n in gone or n not in did["back"])}
        # (one that was not taken off: its songs differ now, or it left by itself. Nothing is left to do for it)
        e["drop"] = sorted(n for n in want if n not in did["drop"])
        e["kept"] = [n for n in e.get("kept") or [] if n in now or n in e["back"]]


def view(d, stick):
    """The page's line: {"names": [lists with an extra copy], "copies": n} to remove, {"doing": n} once pressed,
    {"undo": n} once done; None with nothing to say."""
    e = load(d).get(stick) or {}
    may = [n for n in e.get("now") or [] if n not in (e.get("kept") or []) and n not in (e.get("drop") or [])]
    if may:
        return {"names": sorted({copy_of(n) for n in may}), "copies": len(may)}
    if e.get("drop"):
        return {"doing": len(e["drop"])}
    return {"undo": len(e["gone"]), "names": sorted({copy_of(n) for n in e["gone"]})} if e.get("gone") else None


def press(d, stick, how):
    """Remove the extra copy ("remove"), its Undo ("undo"), the gray X ("hide"). True when a deck run has to follow."""
    with changing(d, stick) as e:
        may = [n for n in e.get("now") or [] if n not in (e.get("kept") or [])]
        if how == "remove":
            e["drop"] = sorted(set(e.get("drop") or []) | set(may))
            return bool(may)
        if how == "undo":  # (not taken off yet: just not any more; and not asked about again)
            e["kept"] = sorted(set(e.get("kept") or []) | set(e.get("drop") or []) | set(e.get("gone") or {}))
            e["drop"] = []
            e["back"], e["gone"] = {**(e.get("back") or {}), **(e.get("gone") or {})}, {}
            return bool(e["back"])
        if how == "hide":
            if may:
                e["kept"] = sorted(set(e.get("kept") or []) | set(may))
            else:
                e["gone"] = {}
    return False
