"""One Crate, however many screens: two tabs, the Mac page and the phone, the same press twice.

Presses: every press that writes (Copy Now, Send to decks, a cue save, a playlist change, Redo...) runs one at a time
for its kind. The same press from a second screen while the first still runs joins it: it gets the first one's
answer, never a second run. (app.py's do_POST, through post().)

Edits: a song's cues, its beat grid and your playlists each carry a number that goes up with every change, from any
screen (the Cue Editor, the phone, the cloud). A save says the number it was made on; one made on an older number is
turned away (409, "Changed on another screen."), so an older tab never writes over newer edits. The page keeps what
was typed and puts it back on the fresh copy (cueeditor.js reload). A cue save isn't turned away: it goes onto the
newer copy (app.pad_onto_newer), the pads you changed yours, the rest the newer ones.
"""
import contextlib, fcntl, hashlib, io, json, os, threading

VERSIONS = ".edit-versions.json"
_rlock = threading.RLock()  # (this process; the file lock below is for the other ones: a sync, the phone's merge)
_depth = [0]


@contextlib.contextmanager
def edits(dir, on=True):
    """Held around a check and its save, and around every bump: one at a time, in this process and the others.
    Re-entered on the same thread freely (a save inside the check bumps)."""
    if not on:
        yield
        return
    with _rlock:
        if _depth[0]:
            _depth[0] += 1
            try:
                yield
            finally:
                _depth[0] -= 1
            return
        try:
            f = open(os.path.join(dir, ".edit-versions.lock"), "a")
            fcntl.flock(f, fcntl.LOCK_EX)
        except OSError:
            f = None  # (no folder to lock in: this process's lock still holds)
        _depth[0] = 1
        try:
            yield
        finally:
            _depth[0] = 0
            if f:
                f.close()  # (the lock goes with it)


def _read(dir):
    try:
        with open(os.path.join(dir, VERSIONS)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def version(dir, key):
    """The number this edit is at now (0: never changed since versions began)."""
    v = _read(dir).get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def bump(dir, key):
    """One more change to it, from anywhere. Never raises: a version that can't be written only means no check."""
    try:
        with edits(dir):
            data = _read(dir)
            cur = data.get(key)
            data[key] = (cur if isinstance(cur, int) and not isinstance(cur, bool) else 0) + 1
            tmp = os.path.join(dir, VERSIONS + ".tmp")
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, os.path.join(dir, VERSIONS))
            return data[key]
    except OSError:
        return 0


def fresh(dir, key, v):
    """Whether a save made on number v may go in: v is the number now. A page from before versions sends none:
    it goes in, as it always did."""
    if v is None:
        return True
    try:
        return int(v) == version(dir, key)
    except (TypeError, ValueError):
        return False


STALE = "Changed on another screen."


def stale(dir, key):
    """The 409 answer for a save made on an older number."""
    return {"error": STALE, "stale": True, "v": version(dir, key)}


# ---- presses ----------------------------------------------------------------------------------------------------
# Not presses: a page saying it's open, an upload, the cloud's own calls (each has its own), a count before a confirm.
SKIP = ("/api/alive", "/api/file-convert", "/api/file-convert/show", "/api/cloud/call", "/api/dj/redo-count",
        "/api/whatsnew", "/api/tour")
# Kinds that are one thing whatever the path: Copy Now and Send to decks both start the copy to the USB.
KIND = {"/api/copy": "usb", "/api/dj/run": "usb"}
JOIN_WAIT = 600  # seconds a second press waits for the first one's answer; then it runs on its own, in turn
_guard = threading.Lock()
_kinds, _flying = {}, {}


def _kind_lock(kind):
    with _guard:
        return _kinds.setdefault(kind, threading.Lock())


def pressed(path):
    """Whether this POST is a press that writes (single-flight)."""
    path = path.split("?")[0]
    return path.startswith("/api/") and path not in SKIP or path in ("/m/api/my-playlists", "/m/api/tags")


def post(handler, run, cap=4_000_000):
    """handler.do_POST through here: a press runs one at a time for its kind; the same press (path and body) while one
    runs gets that one's answer. run(): the real do_POST, reading the body as before."""
    path = handler.path.split("?")[0]
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if not pressed(path) or not 0 <= n <= cap:
        return run()
    raw = handler.rfile.read(n) if n else b""
    # (only the same page's own press joins: a request from another site or host never gets this one's answer)
    key = (path, handler.headers.get("Origin", ""), handler.headers.get("Host", ""), hashlib.sha1(raw).hexdigest())
    with _guard:
        flight = _flying.get(key)
        lead = flight is None
        if lead:
            flight = _flying[key] = {"done": threading.Event(), "said": None}
    if not lead and flight["done"].wait(JOIN_WAIT) and flight["said"]:
        return handler.send(*flight["said"])  # (the first press's own answer: its state, its progress)
    real, send, own = handler.rfile, handler.send, "send" in vars(handler)

    def said(code, body, *more):
        if lead and not more:
            flight["said"] = (code, body)
        return send(code, body, *more)

    handler.rfile, handler.send = io.BytesIO(raw), said
    turn = _kind_lock(KIND.get(path, path))
    held = turn.acquire(timeout=JOIN_WAIT)  # (one stuck press, a folder picker left open, never blocks the rest for good)
    try:
        return run()
    finally:
        if held:
            turn.release()
        handler.rfile = real
        if own:
            handler.send = send
        else:
            del handler.send  # (the class's own again, for the next request on this connection)
        if lead:
            with _guard:
                _flying.pop(key, None)
            flight["done"].set()
