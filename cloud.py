#!/usr/bin/env python3
"""The Crate cloud, the Mac's side: off unless connected. Connecting shows a code to type on the cloud's own page
(signed in there with Apple, Google or an email link); the Mac then keeps a token of its own (cloud-token, mode
600) and never a password. Each run takes the phone's edits made in the cloud through phone.sync (as if the phone
had sent them here), then sends what changed: each song's details, cues, grid, smart cues, waveform and a small
AAC copy (phone.aac). Only changed songs are sent; a song's audio only when its file changed. Standard library only.
"""
import hashlib
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import cuelearn
import phone

CONF = "cloud.json"   # {"on", "url", "email", "bytes", "quota", "seq", "sent": {rel: hash}, "media": {rel: {...}}}
TOKEN = "cloud-token"
def _default_url():
    """The cloud's address: CRATE_CLOUD, else cloud-url.txt beside this file (cloud/deploy.sh writes it), else the
    local test one."""
    if os.environ.get("CRATE_CLOUD"):
        return os.environ["CRATE_CLOUD"]
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cloud-url.txt")) as f:
            got = f.read().strip()
        if got.startswith("https://"):
            return got
    except OSError:
        pass
    return "http://localhost:8787"


URL = _default_url()
# A git install has no cloud-url.txt (it is never in git: the address would be public there). It looks the address up
# once where Michael publishes it after a deploy, beside the app's releases:
#   gh release create cloud ../cloud-url.txt --repo MichaelTranB/soundcloud-sync --title "The Crate cloud" --notes "" --latest=false
# (--latest=false: the app's own release stays the latest, which its updates and installer download from) and keeps it
# in its own folder. (The Mac app has it inside: mac/build-app.sh copies it in.)
RELEASE = "https://github.com/MichaelTranB/soundcloud-sync/releases/download/cloud/cloud-url.txt"
KEPT = "cloud-url.txt"


def _kept(dir):
    try:
        with open(os.path.join(dir, KEPT)) as f:
            got = f.read(300).strip().rstrip("/")
        return got if _published(got) else None
    except OSError:
        return None


def _published(url):
    return bool(re.fullmatch(r"https://[a-z0-9-]+(\.[a-z0-9-]+)+", url or ""))


def _configured():
    """The app's own cloud address (CRATE_CLOUD or the cloud-url.txt it came with), as one form (no trailing slash,
    the host in lower case, a port kept): None when it is the local test one a git install falls back to."""
    if not URL.startswith("https://"):
        return None
    u = urllib.parse.urlsplit(URL.strip())
    if not u.hostname or "@" in u.netloc:
        return None
    return "https://" + u.netloc.lower() + u.path.rstrip("/")


def find(dir, timeout=10):
    """The cloud's address with nothing to paste: the one that came with the app, else the one looked up before, else
    the published one (kept). None when there is none yet or no connection."""
    if URL.startswith("https://"):
        return URL
    if token(dir):  # connected: its address stays the one its token came from (never one looked up since)
        return _base(dir)
    got = _kept(dir)
    if got:
        return got
    try:
        with urllib.request.urlopen(RELEASE, timeout=timeout) as r:  # (no token, no account: a public file)
            got = r.read(300).decode("utf-8", "replace").strip().rstrip("/")
    except Exception:
        return None
    if not _published(got):
        return None
    tmp = os.path.join(dir, KEPT + ".tmp")
    with open(tmp, "w") as f:
        f.write(got + "\n")
    os.replace(tmp, os.path.join(dir, KEPT))
    return got


def _base(dir):
    """The address this Mac's calls go to: the one its token came from. A Mac connected before that address was kept
    with its token (the app's own then, URL) keeps that one, pinned on first use, so an address found later never gets
    its token. Any HTTPS one the app was given is pinned (a port or trailing slash too): a git install's own is the
    local test one (localhost), never pinned."""
    c = load(dir)
    if c.get("url"):
        return c["url"]
    if token(dir) and _configured():
        with change(dir) as c:
            c.setdefault("url", _configured())
            return c["url"]
    return _kept(dir) or URL


def _shown(dir, c):
    """_base without pinning (for the page)."""
    return c.get("url") or (_configured() if token(dir) and _configured() else _kept(dir) or URL)
BATCH = 20
_lock = threading.Lock()   # one run at a time
VERSION = ""                # the app's version (app.py sets it), carried by a shared cue style
_conf = threading.RLock()  # cloud.json: every read-change-write under this (the run, the page and a connect)
SKIP_DAYS = 1              # a song the cloud refused (too large, the plan's song limit) is tried again after this
GONE_MAX, GONE_SHARE = 50, 0.2  # songs taken out of the cloud in one run: at most this many, and this share of them


class CloudError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def _path(dir, name):
    return os.path.join(dir, name)


def load(dir):
    try:
        with open(_path(dir, CONF)) as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def save(dir, c):
    with _conf:
        fd, tmp = tempfile.mkstemp(prefix=".cloud-", dir=dir)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(c, f)
            os.replace(tmp, _path(dir, CONF))
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(tmp)
            raise


@contextlib.contextmanager
def change(dir):
    """cloud.json read, changed in the with-block and written back, with no other thread in between."""
    with _conf:
        c = load(dir)
        yield c
        save(dir, c)


def token(dir):
    try:
        with open(_path(dir, TOKEN)) as f:
            return f.read().strip()
    except OSError:
        return ""


def _keep_token(dir, tok):
    p = _path(dir, TOKEN)
    fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(tok)
    os.replace(p + ".tmp", p)


def _drop_token(dir):
    try:
        os.remove(_path(dir, TOKEN))
    except OSError:
        pass


def _address_ok(url):
    u = urllib.parse.urlparse(url)
    return (u.scheme == "https" and bool(u.hostname)) or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # a redirect is an error: the token never follows one to another address
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def api(dir, method, path, body=None, raw=None, url=None, auth=True, timeout=60):
    """One call to the cloud; its JSON answer, or CloudError with what the cloud said."""
    base = (url or _base(dir)).rstrip("/")
    if not _address_ok(base):
        raise CloudError(400, "That isn't a cloud address.")
    req = urllib.request.Request(base + path, method=method)
    req.add_header("User-Agent", "TheCrate-Mac/1")  # (Cloudflare refuses Python's own, error 1010)
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    if data is not None:
        req.add_header("Content-Length", str(len(data)))
    if auth:
        tok = token(dir)
        if not tok:
            raise CloudError(401, "This Mac isn't connected.")
        req.add_unredirected_header("Authorization", "Bearer " + tok)
    try:
        with _open(req, data=data, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error") or e.reason
        except ValueError:
            msg = e.reason
        raise CloudError(e.code, str(msg))
    except (urllib.error.URLError, OSError) as e:
        raise CloudError(0, "The cloud can't be reached right now.") from e


# ---- connecting --------------------------------------------------------------------------------------------------

def connect_start(dir, url=None, label=None):
    """A code to type on the cloud's page: {code, link}. The Mac then collects its token (connect_wait)."""
    url = (url or load(dir).get("url") or find(dir) or URL).strip()
    u = urllib.parse.urlparse(url)
    url = f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else url.rstrip("/")  # (an invite link pasted whole: its site)
    if not _address_ok(url):
        raise CloudError(400, "That isn't a cloud address.")
    got = api(dir, "POST", "/auth/device", {"label": label or os.uname().nodename[:60]}, url=url, auth=False)
    with change(dir) as c:
        # (the address is kept only with the code: this Mac's token never goes to a new address before its own token does)
        c["pending"] = {"device": got["device_code"], "code": got["user_code"], "until": time.time() + 600, "url": url}
    return {"code": got["user_code"], "link": f"{url}/link"}  # (the code is typed there, never carried in the link)


def waiting(dir):
    """True while a connect's code is still good (app.py picks the wait up again after a restart)."""
    p = load(dir).get("pending") or {}
    return bool(p) and time.time() < p.get("until", 0) and not token(dir)


def connect_wait(dir, every=5):
    """Collects the token once the code is typed in (up to its 10 minutes); True when connected."""
    while True:
        p = load(dir).get("pending") or {}
        if not p or time.time() > p.get("until", 0):
            return False
        try:
            got = api(dir, "POST", "/auth/device/token", {"device_code": p["device"]}, url=p.get("url"), auth=False)
        except CloudError as e:
            if e.status == 400 and str(e) not in ("pending", "slow_down"):  # expired or used
                with change(dir) as c:
                    c.pop("pending", None)
                return False
            got = {"error": str(e)}
        if got.get("token"):
            _land(dir, p.get("url"), got["token"])
            return True
        time.sleep(every * (2 if got.get("error") == "slow_down" else 1))


def _land(dir, url, tok):
    """This Mac's new token kept (a code typed in, a password, an approved account): connected, and the phone's edits
    started over unless it is the same account as before."""
    if url and url != _base(dir):  # another address: the old token never goes there
        _drop_token(dir)
    with change(dir) as c:  # (the token is kept with the address it came from: nothing found later moves it)
        c["url"] = url or _base(dir)
    _keep_token(dir, tok)
    try:
        st = api(dir, "GET", "/api/mac/state")
        who = st.get("email", "")
    except CloudError:
        st, who = {}, None
    with change(dir) as c:
        c.pop("pending", None)
        c.update(on=True, error="")
        if "password" in st:
            c["password"] = bool(st["password"])
        # the same account again keeps where it was in the phone's edits (none taken twice); another starts over
        if who is None or who != c.get("account"):
            if c.get("held"):  # (another account's, or one that can't be told: never put in this one)
                _log(dir, f"cloud: {len(c['held'])} phone edits kept for the account before let go")
            c.update(sent={}, media={}, seq=0, skip={}, held=[])
        if who:
            c["account"] = who


# ---- email and password (the sign-in screen, and Options > Cloud). A password is only ever sent to the cloud, never
# kept, logged or shown.

PW_MIN = 8


def _site(dir, url=None):
    url = (url or load(dir).get("url") or find(dir) or URL).strip()
    u = urllib.parse.urlparse(url)
    url = f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else url.rstrip("/")
    if not _address_ok(url):
        raise CloudError(400, "That isn't a cloud address.")
    return url


def password_signin(dir, email, password, url=None, label=None):
    """Email and password: this Mac connected to that account at once (its own token, no code). CloudError with the
    cloud's words when they don't match (401), it is waiting for the administrator (403) or too many tries (429)."""
    url = _site(dir, url)
    got = api(dir, "POST", "/auth/password", {"email": email, "password": password, "mac": True,
                                              "label": label or os.uname().nodename[:60]}, url=url, auth=False)
    if not got.get("token"):
        raise CloudError(502, "The cloud didn't connect this Mac. Try again.")
    _land(dir, url, got["token"])
    return {"email": got.get("email") or email}


def create_account(dir, name, email, password, url=None):
    """Create account: kept for the administrator's Approve (every address, his own too). The ticket the cloud gives is
    what join_wait collects this Mac's token with; returned, the caller keeps it."""
    url = _site(dir, url)
    got = api(dir, "POST", "/join/ask", {"name": name, "email": email, "password": password, "wait": True}, url=url, auth=False)
    return {"ticket": str(got.get("ticket") or ""), "url": url}


def join_wait(dir, ticket, url=None, label=None):
    """One look: True once the administrator said yes (this Mac then connected), False while waiting; CloudError 403
    when declined."""
    url = _site(dir, url)
    try:
        got = api(dir, "POST", "/join/wait", {"ticket": ticket, "label": label or os.uname().nodename[:60]}, url=url, auth=False)
    except CloudError as e:
        if e.status == 400 and str(e) == "pending":
            return False
        raise
    if not got.get("token"):
        return False
    _land(dir, url, got["token"])
    return True


def set_password(dir, password, current=None):
    """Set the first password for the account this Mac is connected to (the Mac's token is the proof), or change it
    (current: the password it has now)."""
    if not isinstance(password, str) or len(password) < PW_MIN:
        raise CloudError(400, f"Use at least {PW_MIN} characters.")
    body = {"password": password}
    if isinstance(current, str) and current:
        body["current"] = current[:200]
    api(dir, "POST", "/api/mac/password", body)
    with change(dir) as c:
        c["password"] = True
    return {"ok": True}


def admin_reset(dir, id, ask=False):
    """The administrator: a one-time link for that account to set a new password (a day), and whether the cloud emailed
    it to them (with a mail service). Only shown, never kept. ask: from their Forgot password? ask in the bell, so only
    while it's unanswered (409 once a link was sent: never a second one over it)."""
    r = api(dir, "POST", "/api/mac/admin/reset", {"id": id, "ask": True} if ask else {"id": id})
    return {"link": str(r.get("link") or ""), "mailed": r.get("mailed") is True}


def disconnect(dir):
    """This Mac leaves the cloud: its token is ended there and forgotten here. The songs in the cloud stay. Its shared
    cue styles (if it shared them) are taken out first. Its turn and its playlists go with it (cloud/src/sender.js:
    the account's other Macs send theirs again without this one's; a Mac alone leaves the phone its last ones)."""
    if load(dir).get("share_cues") or load(dir).get("unshare_due"):
        try:
            share(dir, False)
        except CloudError as e:  # (still due, under the same install id: the next connected run takes them out)
            _log(dir, f"CLOUD PROBLEM: the shared cue style was not taken out ({e})")
    for path, body in (("/api/mac/sender", {"release": True, "mac": _mac_tag(dir)}), ("/api/mac/signout", {})):  # (the turn first: another Mac
        try:                                                                                  # of the account sends at once)
            api(dir, "POST", path, body, timeout=20)
        except CloudError:
            pass
    _drop_token(dir)
    with change(dir) as c:  # (seq and account stay: connecting this account again takes no edit twice)
        for k in ("on", "pending", "email", "name", "sent", "media", "skip", "wait", "probe", "full", "asks", "asks_seen", "unread", "admin",
                  "style_sent", "shared", "sender", "lists_sent", "lists_got", "lists_at"):
            c.pop(k, None)


def status(dir):
    c = load(dir)
    p = c.get("pending") or {}
    return {"connected": bool(token(dir)), "on": bool(c.get("on")) and bool(token(dir)), "url": _shown(dir, c),
            "email": c.get("email", ""), "name": c.get("name", ""), "bytes": c.get("bytes", 0),
            "quota": c.get("quota", 0), "songs": len(c.get("sent") or {}), "error": c.get("error", ""),
            "note": "" if c.get("audio", True) else OFF,
            "cost": c.get("cost"),  # (this month's estimate against the account's limit: {usd, cap, warn, limited, asked})
            "asks": c.get("asks") or [],  # (the administrator only: who asked for more, each with Give $5 more)
            "unread": int(c.get("unread") or 0), "admin": bool(c.get("admin")),  # (the bell; the panel's menu item)
            "password": c.get("password"),  # (False: the account has none yet, so Set a password; None: not known yet)
            "share": bool(c.get("share_cues")),  # (Options: share my cue style; off unless switched on)
            "last": c.get("last", 0), "busy": _lock.locked(),
            "progress": c.get("progress"),  # ({n, N, sending, at}: "Sending to your phone: 120 of 2,400")
            "sender": c.get("sender") or "",  # (another Mac of this account sends the songs: its name)
            "code": p.get("code") if p and time.time() < p.get("until", 0) else ""}


# ---- a run -------------------------------------------------------------------------------------------------------

SIGNED_OUT = "This Mac was signed out of the cloud. Connect it again."
OFF = "Songs stay on your own Mac and iCloud; their cues, waveforms and playlists are in the cloud."


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _sig(path):
    st = os.stat(path)
    return f"{st.st_size}:{int(st.st_mtime)}"


def _cover(path):
    """The song's cover as a 300 px JPEG (ffmpeg, as for the AAC copy), or None."""
    exe = phone.ffmpeg()
    if not exe:
        return None
    tmp = tempfile.mkdtemp(prefix="crate-c-")
    out = os.path.join(tmp, "c.jpg")
    try:
        subprocess.run([exe, "-nostdin", "-v", "error", "-i", path, "-an", "-frames:v", "1", "-vf",
                        "scale=300:300:force_original_aspect_ratio=increase,crop=300:300", "-q:v", "4", out],
                       capture_output=True, timeout=60)
        with open(out, "rb") as f:
            return f.read() or None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def phone_code(dir):
    """Sign in your phone: a code from the cloud for this Mac's account (10 minutes, once), typed on the phone's sign-in
    page. A Home Screen app keeps its own cookies apart from Safari's, so this Mac is what it asks. {code, url, minutes};
    the code is only ever shown, never logged or kept."""
    r = api(dir, "POST", "/api/mac/code", {})
    if not re.fullmatch(r"[A-Z]{4}-[A-Z]{4}", str(r.get("code") or "")):
        raise CloudError(502, "The cloud didn't send a code. Try again.")
    return {"code": r["code"], "url": str(r.get("url") or ""), "minutes": int(r.get("minutes") or 10)}


def ask(dir):
    """Ask for more: one press keeps the request in the cloud for its administrator (one a day). Its words back."""
    r = api(dir, "POST", "/api/mac/ask", {})
    with change(dir) as c:
        if isinstance(c.get("cost"), dict):
            c["cost"] = {**c["cost"], "asked": True}
    return r.get("text") or ""


def give(dir, id, usd=5):
    """The administrator's Give $5 more: the account's monthly limit raised (as ./deploy.sh extend) and its request
    closed. The new limit back."""
    r = api(dir, "POST", "/api/mac/admin/give", {"id": id, "usd": usd, "ask": True})
    with change(dir) as c:
        c["asks"] = r.get("asks") or []
    return r.get("cap")


# ---- the bell, the administrator's panel ------------------------------------------------------------------------

def inbox(dir):
    """The account's messages: {unread, messages: [{id, at, kind, text, read, from}]} (newest first)."""
    r = api(dir, "GET", "/api/mac/inbox")
    with change(dir) as c:
        c["unread"] = int(r.get("unread") or 0)
    return r


def read(dir, id=None):
    """A message opened (id), or all of them (None): marked read. {ok, unread} back."""
    r = api(dir, "POST", "/api/mac/inbox/read", {"id": int(id)} if id is not None else {"all": True})
    with change(dir) as c:
        c["unread"] = int(r.get("unread") or 0)
    return r


def admin_users(dir):
    """The administrator's panel: {month, styles, users} (403 for anyone else, from the cloud itself)."""
    return api(dir, "GET", "/api/mac/admin/users")


def admin_user(dir, id):
    """What deleting an account takes away: {id, email, songs, files, bytes, edits, confirm, text} (edits: phone edits
    its Mac hasn't taken yet, lost with it; their number typed too to delete)."""
    return api(dir, "GET", "/api/mac/admin/user?id=" + urllib.parse.quote(str(id)))


def admin_act(dir, body):
    """give, limit, pause, resume or delete ({op, id, usd?, confirm?, edits?}); the panel back."""
    r = api(dir, "POST", "/api/mac/admin/act", {k: body[k] for k in ("op", "id", "usd", "confirm", "edits", "ask") if k in body})
    with change(dir) as c:
        c["asks"] = r.get("asks") or []
    return r


def admin_requests(dir):
    """Friends asking to join (the cloud's front page), waiting for the administrator: {requests: [{id, name, email,
    existing?}]} (403 for anyone else)."""
    return api(dir, "GET", "/api/mac/admin/requests")


def admin_request(dir, id, op):
    """approve or decline one of them: {ok, requests} and, let in, {name, existing?, mailed}."""
    return api(dir, "POST", "/api/mac/admin/request", {"id": str(id), "op": str(op)})


def admin_styles(dir):
    """The administrator's export of the shared cue styles, every record on its own. Read only for him to look at:
    nothing here ever sets a cue from it."""
    return api(dir, "GET", "/api/mac/admin/styles")


# ---- the cue style -----------------------------------------------------------------------------------------------
# Learn from my cues' result (cuelearn.py: its settings and how you name cues), kept with the account so it survives a
# reinstall and reaches your other Macs; the newest wins. Never a song's name, path or sound: "last" (with the songs
# it learnt from) and the marks stay on this Mac.

def _plain(v):
    return isinstance(v, bool) or (isinstance(v, (int, float)) and v == v) or (isinstance(v, str) and len(v) <= 40)


def my_style(dir):
    """This Mac's learnt style as it goes to the cloud: {"step": settings Learn may choose, "style": naming}."""
    data = cuelearn.load(dir)
    st = data.get("style") if isinstance(data.get("style"), dict) else {}
    return {"step": cuelearn.step(dir), "style": {k: v for k, v in st.items() if isinstance(k, str) and len(k) <= 40 and _plain(v)}}


def _style_hash(s):
    return _sha(json.dumps(s or {}, sort_keys=True).encode())


def _take_style(dir, got, at):
    """The account's style, newer than this Mac's: written into smart-learn.json with its time (the rest of it
    stays), marked as taken (learnt elsewhere: never shared from here). The hash of what was written back."""
    data = cuelearn.load(dir)
    step = {k: v for k, v in (got.get("step") or {}).items() if k in cuelearn.CHOICES and v in cuelearn.CHOICES[k]}
    st = {k: v for k, v in (got.get("style") or {}).items() if isinstance(k, str) and len(k) <= 40 and _plain(v)}
    for k, v in (("step", step), ("style", st)):
        if v:
            data[k] = v
        else:
            data.pop(k, None)
    data["style_at"], data["style_from"] = int(at), "account"
    cuelearn.save(dir, data)
    return _style_hash({"step": step, "style": st})


def _style_time(dir):
    """When this Mac's style last changed (Learn, Reset or taken from the account: smart-learn.json's style_at), not
    when the file was last written (marking a song writes it too). An older file: its last Learn's time."""
    data = cuelearn.load(dir)
    for t in (data.get("style_at"), (data.get("last") or {}).get("at")):
        if isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0:
            return int(t)
    return 0


def sync_style(dir, at=None):
    """This Mac's style and the account's: a new one here goes up (when it was learnt: smart-learn.json's time), a
    newer one there comes down. A Mac that never learnt sends nothing, so a fresh install takes the saved one.
    at: the account's style time from /api/mac/state (fetched only when newer than this Mac's). True when this Mac's
    style changed. Only what was sent or taken is noted as in step: a Learn or Reset meanwhile is never skipped or
    overwritten (the next run settles it)."""
    c, mine = load(dir), my_style(dir)
    sent, h = c.get("style_sent") or {}, _style_hash(mine)
    sent_at = int(sent.get("at") or 0)
    learnt = bool(mine["step"] or mine["style"])
    if (sent and h != sent.get("hash")) or (not sent and learnt):
        try:
            r = api(dir, "POST", "/api/mac/style", {"style": mine, "at": max(_style_time(dir), sent_at + 1)})
        except CloudError as e:
            if e.status not in (413, 429):
                raise
            _log(dir, f"cloud: the cue style waits ({e})")
            return False
    elif at is not None and int(at or 0) <= sent_at:
        return False
    else:
        r = api(dir, "GET", "/api/mac/style")
    theirs, at, done = r.get("style"), int(r.get("at") or 0), h
    taking = bool(theirs and at > sent_at and _style_hash(theirs) != h and not r.get("kept"))
    if taking or r.get("kept"):
        if _style_hash(my_style(dir)) != h:  # (learnt or reset while this was on its way: the next run sends that)
            return False
        if taking:
            done = _take_style(dir, theirs, at)
    with change(dir) as c:
        c["style_sent"] = {"hash": done, "at": max(at, sent_at)}
    return taking


# genre groups the shared records are kept by (cloud/src/style.js GENRES), from The Crate's genres (genres.py)
GROUPS = (("dnb", r"drum|dnb|d&b|jungle|liquid|neuro"), ("dubstep", r"dubstep|riddim|brostep|tearout"),
          ("trap", r"trap"), ("house", r"house|garage|ukg|disco|funk|nu.?disco"), ("techno", r"techno"),
          ("trance", r"trance|psy"), ("bass", r"bass|midtempo|electro|wave|glitch"),
          ("hiphop", r"hip.?hop|rap|r&b|rnb"), ("latin", r"latin|reggaeton|dembow|baile"),
          ("afro", r"afro|amapiano|gqom"), ("pop", r"pop|rock|indie|k-?pop"))


def genre_group(names):
    """The genre group most of these songs' genres fall in ("other" when none does)."""
    import re
    count = {}
    for n in names:
        for g, pat in GROUPS:
            if re.search(pat, str(n or ""), re.I):
                count[g] = count.get(g, 0) + 1
                break
    return max(count, key=lambda g: (count[g], -[x for x, _ in GROUPS].index(g))) if count else "other"


def _install(dir):
    """This install's own random id (made once, kept in cloud.json): what its shared records are kept under, so it can
    replace or take out its own. Nothing about the account is in it."""
    with change(dir) as c:
        if not c.get("install"):
            c["install"] = os.urandom(16).hex()
        return c["install"]


_sharing = threading.Lock()  # (switching sharing off waits for a share on its way, so it can't land after it)


def share(dir, on, genres=None):
    """Options' "Help improve auto cues: share my cue style (no songs or names)". On: this Mac's style is shared
    (sync_shared does it, now and after each Learn). Off: every record this install shared is taken out."""
    if not on:
        with _sharing:
            with change(dir) as c:  # (off first: a run starting meanwhile shares nothing; due until the cloud says so)
                c["share_cues"], c["unshare_due"] = False, True
                c.pop("shared", None)
            if load(dir).get("install"):
                api(dir, "POST", "/api/mac/style/unshare", {"install": _install(dir)})
            with change(dir) as c:
                c.pop("unshare_due", None)
        return None
    with change(dir) as c:
        c["share_cues"] = True
    return sync_shared(dir, genres)


def sync_shared(dir, genres=None):
    """When sharing is on and the learnt style changed since it was last shared: shared as its own record, under the
    genre group of the songs it learnt from (genres: their genres), with how many songs and the app's version. Only a
    style learnt on this Mac: one taken from the account (learnt on another Mac) has no songs here to say what it is."""
    with _sharing:
        return _sync_shared(dir, genres)


def _sync_shared(dir, genres):
    c = load(dir)
    if not c.get("share_cues"):
        return False
    mine = my_style(dir)
    if not (mine["step"] or mine["style"]):
        return False
    data = cuelearn.load(dir)
    last = data.get("last") or {}
    if data.get("style_from") == "account" or not last.get("from"):
        return False
    group = genre_group(genres or [])
    key = _style_hash([mine, group])
    if c.get("shared") == key:
        return False
    try:
        api(dir, "POST", "/api/mac/style/share", {"install": _install(dir), "genre": group,
                                                  "songs": max(1, int(last.get("songs") or len(last.get("from") or []) or 1)),
                                                  "version": VERSION or "", "style": mine})
    except CloudError as e:
        if e.status not in (413, 429):
            raise
        _log(dir, f"cloud: the shared cue style waits ({e})")
        return False
    with change(dir) as c:
        c["shared"] = key
    return True


def _notify(dir, asks):
    """A macOS notification for each request for more not seen before (the administrator's Mac, on its 10-minute
    check). Shown once each; a notification that can't be shown is logged, never stops the run."""
    seen = list(load(dir).get("asks_seen") or [])
    new = [a for a in asks if isinstance(a, dict) and f"{a.get('id')}:{a.get('day')}" not in seen]
    for a in new:
        line = str(a.get("line") or "Someone asked for more")[:200]
        q = lambda t: '"' + t.replace("\\", "\\\\").replace('"', '\\"') + '"'  # (an AppleScript string)
        try:
            subprocess.run(["osascript", "-e", f"display notification {q(line)} with title {q('The Crate')}"],
                           timeout=10, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            _log(dir, f"CLOUD PROBLEM: a notification could not be shown ({e!r})")
    if new:
        with change(dir) as c:
            c["asks_seen"] = (seen + [f"{a.get('id')}:{a.get('day')}" for a in new])[-200:]
    return len(new)


class _OnItsWay(Exception):
    """A file the cloud is still taking from an earlier try (409): that song waits for a later run, the rest go on."""


def _upload(dir, have, data, kind):
    s = _sha(data)
    if s not in have:
        try:
            api(dir, "PUT", f"/api/mac/blob?sha={s}&kind={kind}", raw=data, timeout=600)
        except CloudError as e:
            if e.status == 409:
                raise _OnItsWay(str(e)) from e
            raise
        have.add(s)
    return s


def run(dir, songs, current, keyed, extra, lists=None, grid=None, sc_add=None, safe=None, came=None, mine=None,
        when=None, at=None):
    """One run when on: the phone's cloud edits in, then what changed out. songs(): the phone's song list
    ({songs, liked}); current/keyed: phone.sync's; extra(rel): {path, shift, grid, smart, wave()} (wave only called
    when the file changed); lists(): the decks' playlists for the phone's filter; grid: phone.sync's (a phone's beat
    grid in); sc_add(url): a SoundCloud playlist the phone asked for, kept to bring in (an error or None); safe: Sync
    history for the phone away from home (_safe); came(): the SoundCloud playlists as they are there (scimport.phone);
    mine(state, call, log): your own playlists both ways (listsync.run).
    True when a song's cues changed here."""
    if not _lock.acquire(blocking=False):
        return False
    try:
        c = load(dir)
        if not c.get("on") or not token(dir):
            return False
        try:
            changed = _run(dir, songs, current, keyed, extra, lists, grid=grid, sc_add=sc_add, safe=safe, came=came, mine=mine,
                           when=when, at=at)
            with change(dir) as c:
                c["last"] = time.time()  # (the run's own end wrote its error, or none)
            return changed
        except CloudError as e:
            with change(dir) as c:
                c["error"] = SIGNED_OUT if e.status == 401 else str(e)
            return False
        except Exception as e:  # never silent: on the page and in cloud.log
            _log(dir, f"CLOUD PROBLEM: the run stopped ({e!r})")
            with change(dir) as c:
                c["error"] = "Something went wrong sending to the cloud. It's in cloud.log."
            return False
    finally:
        _lock.release()


def _gone(dir, server, here, mine):
    """The cloud's songs this Mac sent (mine: its own record, cloud.json's sent and wait) and no longer has, to take
    out of the cloud; none when that's too many at once. A song another Mac of the account sent is never this one's to
    take out, so two Macs never remove each other's songs (nor their cues, phone edits or the phone's offline copies).
    A list that comes back empty or mostly gone (the music drive unmounted, a library half read) would otherwise take
    every song out of the cloud, and every phone would then let its offline copies go. So none go, and it's logged,
    when the list is empty, or more than GONE_MAX songs or GONE_SHARE of the cloud's (beyond two) would go in one run;
    they go once the list has them back, or by hand."""
    gone = [rel for rel in server if rel not in here and rel in mine]
    if gone and (not here or len(gone) > GONE_MAX or (len(gone) > 2 and len(gone) > GONE_SHARE * len(server))):
        _log(dir, f"CLOUD PROBLEM: {len(gone)} of the cloud's {len(server)} songs are missing from this Mac's list "
                  f"({len(here)} songs); none taken out of the cloud (is the music drive there?)")
        return []
    return gone


def _log(dir, line):
    try:
        with open(os.path.join(dir, "cloud.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def order(rows, decks=None):
    """The songs in the order they go up (and the phone saves them): the synced SoundCloud playlist's first (each
    song's pl, in that playlist's own order when a deck has it), then the decks' playlists in their order (one that
    holds the whole library, like All songs, says nothing), then the rest as listed."""
    by, out, seen = {r["f"]: r for r in rows}, [], set()

    def add(f):
        if f in by and f not in seen:
            seen.add(f)
            out.append(by[f])
    named = {d.get("name"): d.get("files") or [] for d in decks or [] if isinstance(d, dict)}
    for name in dict.fromkeys(r.get("pl") for r in rows if r.get("pl")):
        for f in named.get(name, []) if isinstance(name, str) else []:
            if by.get(f, {}).get("pl") == name:
                add(f)
        for r in rows:
            if r.get("pl") == name:
                add(r["f"])
    for files in named.values():
        if len(set(files) & by.keys()) < len(by):
            for f in files:
                add(f)
    for r in rows:
        add(r["f"])
    return out


def chosen(choice, rows, decks):
    """The songs whose sound goes up, as the phone chose ("Which songs on this phone?"): (None, True) for all of them,
    else (a set, sure). Before a choice: none, and not sure. Sure only when every playlist chosen was found (the decks'
    lists read, or the synced playlist by name) and holds a song: only then is a sound taken out of the cloud."""
    if choice is not None and not isinstance(choice, dict):
        return set(), False
    if choice is None:
        return set(), False
    if choice.get("all"):
        return None, True
    names = {n for n in choice.get("lists") or [] if isinstance(n, str)}
    want, found = set(), set()
    for l in decks or []:
        if l.get("name") in names:
            found.add(l["name"])
            want.update(l.get("files") or [])
    for r in rows:
        if r.get("pl") in names:
            found.add(r["pl"])
            want.add(r["f"])
    return want, bool(names) and decks is not None and found == names and bool(want)


def _audible(st, rows, decks, media):
    """The phone's choice, and whose sound goes up: (choice, aud(rel), (want, sure, up)). Not sure (no choice yet, a
    chosen playlist missing or renamed, the decks unread): a song with its sound up keeps it, even sent again for a
    changed file. An older cloud says nothing: all songs."""
    audio = st.get("audio") is not False
    choice = st.get("choice") if "choice" in st else {"all": True}
    want, sure = chosen(choice, rows, decks)
    up = {rel for rel, m in media.items() if m.get("aac")}
    return choice, (lambda rel: audio and (want is None or rel in want or (not sure and rel in up))), (want, sure, up)


def progress(dir, sent, here, sending, media=None):
    """How far this Mac is: n of its N songs in the cloud, kept here (the app's cloud line) and told to the cloud (the
    phone's line: "Your Mac is sending your songs", or, when it hasn't heard from this Mac for a while, to open it).
    A song counts once its sound is up (or it's too big for the cloud): its details alone, sent before it was chosen
    for the phone, don't, or the phone would be told all is up while its sound still waits on this Mac."""
    up = (lambda f: True) if media is None else (lambda f: bool((media.get(f) or {}).get("aac") or (media.get(f) or {}).get("big")))
    p = {"n": sum(1 for f in here if f in sent and up(f)), "N": len(here), "sending": bool(sending), "at": int(time.time())}
    was = load(dir).get("progress") or {}
    if was.get("sending") == p["sending"] and (p["sending"] and p["at"] - int(was.get("at") or 0) < 60
                                                or not p["sending"] and (was.get("n"), was.get("N")) == (p["n"], p["N"])):
        return  # (nothing new, or a send told less than a minute ago: neither written nor told)
    with change(dir) as c:
        if not token(dir):
            return
        c["progress"] = p
    try:
        api(dir, "POST", "/api/mac/progress", {k: p[k] for k in ("n", "N", "sending")}, timeout=20)
    except CloudError as e:
        if e.status == 401:
            raise
        if e.status != 404:  # (404: a cloud from before this; the songs go on all the same)
            _log(dir, f"cloud: how far this Mac is wasn't told to the cloud ({e})")


def _mac_tag(dir):
    """Which Mac this is to the cloud (its turn, its playlists): from this install's own id, so it stays the same when
    it signs in again, and says nothing about the install id itself."""
    return _sha(_install(dir).encode())[:16]


def _label():
    return re.sub(r"\.local$", "", os.uname().nodename)[:60]


def sender(dir, release=False):
    """One Mac sends an account's songs at a time (the account on two Macs: cloud/src/sender.js). "" when this one may
    (its turn now, or a cloud from before turns), else the name of the Mac that is sending."""
    try:
        got = api(dir, "POST", "/api/mac/sender", {"release": True, "mac": _mac_tag(dir)} if release
                  else {"mac": _mac_tag(dir), "label": _label()}, timeout=20)
    except CloudError as e:
        if e.status == 404:
            return ""
        raise
    return "" if got.get("ok") else str(got.get("by") or "Another Mac")[:60]


TURN_EVERY = 300  # seconds: a long send renews its turn this often (the cloud keeps it 30 minutes)


def _sc(dir, add=None):
    """The SoundCloud playlists the phone asked to bring in (the cloud keeps them for this Mac): each kept here
    (scimport.py, add), and how each one is coming along sent back for the phone, only when that changed."""
    import scimport
    try:
        got = api(dir, "GET", "/api/mac/sc")
    except CloudError as e:
        if e.status == 401:
            raise
        if e.status != 404:  # (404: a cloud from before this; nothing to take)
            _log(dir, f"CLOUD PROBLEM: the phone's SoundCloud playlists were not read ({e})")
        return
    add = add or (lambda url: scimport.add(dir, url)[1])
    took = []
    for a in got.get("asks") or []:
        if isinstance(a, dict) and isinstance(a.get("id"), int):
            err = add(str(a.get("url") or ""))
            took.append({"id": a["id"], **({"error": str(err)[:200]} if err else {})})
    imports = scimport.status(dir)[:50]
    sig = _sha(json.dumps(imports, sort_keys=True).encode())
    if not took and load(dir).get("scSig") == sig:
        return
    api(dir, "POST", "/api/mac/sc", {"took": took, "imports": imports})
    with change(dir) as c:
        c["scSig"] = sig


SAFE_EVERY = 900  # seconds: Sync history told again unchanged on every other run, so never 30 minutes old (safe.js:
# after that, "That needs your Mac") while this Mac is on
SAFE_OPS = ("undo", "rest")
SAFE_LATE = 1800  # seconds: an ask pressed longer ago than this is turned down, never run (safe.js LATE: an Undo pressed
# away from home must not run days later, when this Mac wakes)
SAFE_TOO_LATE = "Too late: press it again"
SAFE_STOPPED = "That stopped: press it again"


def _no_paths(s):
    """s with each file path cut to its last part (a dj.py error line can carry one): the cloud never learns where
    files are on this Mac."""
    s = re.sub(r"""(['"])(?:~/|/)[^'"]*?([^/'"]*)\1""", r"\1\2\1", str(s or ""))
    return re.sub(r"(?<![\w:/~.])(?:~/|/)(?:[^\s/'\":]+/)+([^\s/'\":]*)", r"\1", s)


def _safe_view(st):
    """What the phone's Sync history shows of safesync.status (safe_state): each sync, the one stopped partway, the
    syncs after it, and the Undo running or just done (its words without file paths)."""
    u = st.get("undo") if isinstance(st.get("undo"), dict) else None
    if u:
        u = {k: u.get(k) for k in ("at", "running", "said", "redo", "kept", "left")}
        u["said"], u["left"] = _no_paths(u["said"]), [_no_paths(x) for x in (u["left"] or [])]
    return {"rows": [{k: r.get(k) for k in ("id", "at", "libs", "sticks", "size", "undone", "redo", "rest")}
                     for r in (st.get("rows") or [])[:50]],
            "rest": st.get("rest"), "later": [{k: x.get(k) for k in ("id", "at", "n")} for x in (st.get("later") or [])[:50]],
            **({"undo": u} if u else {})}


def _safe_ask(got, me, took):
    """got (an ask from the cloud) when it is one for this Mac not yet taken here, else None."""
    if isinstance(got, dict) and isinstance(got.get("n"), int) and got.get("op") in SAFE_OPS \
            and got.get("mac") in (None, "", me) and not (took and took.get("n") == got["n"]):
        return got
    return None


def _safe_age(got):
    """Seconds since the ask was pressed: the cloud's own count (age), else from when (at)."""
    age = got.get("age")
    return age if isinstance(age, (int, float)) else time.time() - float(got.get("at") or 0)


def _safe(dir, got, safe):
    """Sync history away from home (cloud/src/safe.js): the Undo, Redo or Undo the rest pressed on the phone (one at a
    time, kept by the cloud for this Mac: got, from /api/mac/state's safe) done here, once: older than SAFE_LATE, it is
    turned down (Too late); else taken (claim: refused when it was cancelled meanwhile, then left alone) and noted as
    stopped before it runs, so a report that didn't arrive never runs it twice and one that dies on the way says so;
    then this Mac's history for the phone, with its answer to the last ask (an error, or none: started), sent only when
    it changed or every SAFE_EVERY. An ask meant for another Mac of the account (its history on the phone) is left for
    it. safe: (op(body): an error or None, state())."""
    if not safe:
        return
    op, state = safe
    c, me = load(dir), _mac_tag(dir)
    took = c.get("safeTook") if isinstance(c.get("safeTook"), dict) else None
    a = _safe_ask(got, me, took)
    if a and _safe_age(a) > SAFE_LATE:
        with change(dir) as c:
            c["safeTook"] = took = {"n": a["n"], "error": SAFE_TOO_LATE}
    elif a:
        try:
            ok = (api(dir, "POST", "/api/mac/safe/claim", {"n": a["n"], "mac": me}, timeout=20) or {}).get("ok")
        except CloudError as e:
            if e.status != 404:
                raise
            ok = True  # (404: a cloud from before this: no Cancel there, so none to respect; run as before)
        if ok:
            with change(dir) as c:
                c["safeTook"] = took = {"n": a["n"], "error": SAFE_STOPPED}
            try:
                err = op({"op": a["op"], "id": str(a.get("id") or "")[:80], "redo": a.get("redo") is True})
            except Exception as e:  # (said on the phone, and kept here for the log)
                _log(dir, f"CLOUD PROBLEM: Undo from the phone: {type(e).__name__}: {e}")
                err = SAFE_STOPPED
            took = {"n": a["n"], **({"error": str(err)[:200]} if err else {})}
            with change(dir) as c:
                c["safeTook"] = took
    view = _safe_view(state())
    sig = _sha(json.dumps([view, took], sort_keys=True, default=str).encode())
    c = load(dir)
    if c.get("safeSig") == sig and time.time() - float(c.get("safeAt") or 0) < SAFE_EVERY:
        return
    try:
        api(dir, "POST", "/api/mac/safe", {"state": view, "mac": me, **({"took": took} if took else {})}, timeout=20)
    except CloudError as e:
        if e.status != 404:  # (404: a cloud from before this; the phone shows no Sync history away from home)
            raise
        return
    with change(dir) as c:
        c["safeSig"], c["safeAt"] = sig, time.time()


def safe_peek(dir):
    """The Mac page: the Undo from the phone waiting for this Mac, {n, op, id, redo} (shown with Cancel), or None (none,
    another Mac's, taken already, or too late: the next run turns it down). A CloudError goes to the caller."""
    w = (api(dir, "GET", "/api/mac/safe", timeout=10) or {}).get("wait")
    c = load(dir)
    a = _safe_ask(w, _mac_tag(dir), c.get("safeTook") if isinstance(c.get("safeTook"), dict) else None)
    if not a or a.get("taken") or _safe_age(a) > SAFE_LATE:
        return None
    return {"n": a["n"], "op": a["op"], "id": str(a.get("id") or "")[:80], "redo": a.get("redo") is True}


def safe_cancel(dir, n):
    """The Mac page's Cancel for the ask n: None, or why not (the Mac started it already; the cloud not reached)."""
    try:
        api(dir, "POST", "/api/mac/safe/cancel", {"n": n}, timeout=20)
    except CloudError as e:
        return str(e)
    return None


GC_EVERY = 86400  # (the cloud's tidying, when no run here freed anything: once a day)


def _tidy(dir, freed, held=False):
    """Files no song uses any more leave the cloud. Each tidy reads all of the account's songs and files, so it runs
    only after a run that removed songs or replaced or took out a file (freed), or one still owed from a run that
    couldn't (held: the cloud resting; or refused), else once a day for anything else (Dec 21: every 10-minute run
    tidied, and the cloud's reads ran out for the day). A CloudError goes to the caller, the tidy still owed."""
    c = load(dir)
    if not (freed or c.get("gc_due") or time.time() - float(c.get("gc_at") or 0) >= GC_EVERY):
        return
    done = False
    try:
        if not held:
            api(dir, "POST", "/api/mac/gc", {})
            done = True
    finally:
        with change(dir) as c:
            if token(dir):
                if done:
                    c.update(gc_at=time.time(), gc_due=False)
                elif freed:
                    c["gc_due"] = True


def _tag_names(dir):
    """Your tags' names by id (tags.py), for the phone: {} when there are none or the file won't read."""
    import tags
    try:
        return tags.name_map(tags.load(dir))
    except Exception:
        return {}


LISTS_EVERY = 7 * 86400  # (sent again at least this often, unchanged: the cloud lets a Mac's part go after 60 days quiet)


def _imports(dir, came=None):
    """The SoundCloud playlists' own track lists for the phone (scimport.phone): [] when there are none, None when they
    couldn't be read (the ones sent before stay)."""
    import scimport
    try:
        return came() if came else scimport.phone(dir)
    except Exception as e:
        _log(dir, f"CLOUD PROBLEM: the SoundCloud playlists could not be read for the phone ({e!r})"[:300])
        return None


def _all_lists(dir, st, decks, came=None):
    """The decks' playlists and the SoundCloud ones, for the phone's choice (either can be chosen on it, by name; two
    of one name: the songs of both): None while either couldn't be read."""
    if decks is None or not st.get("imports"):
        return decks
    sc = _imports(dir, came)
    return None if sc is None else decks + [{"name": p["name"], "files": [i for i in p["items"] if isinstance(i, str)]} for p in sc]


def _send_lists(dir, st, decks, came=None):
    """The decks' playlists up (and the SoundCloud ones as they are there, with the songs still on their way, once the
    cloud takes them), when they changed here or in the cloud (another Mac's, or one that left), or a week
    went by: one write then, never one a run. The cloud keeps each Mac's own (cloud/src/library.js putLists): this
    one's replace only its own, never another Mac's, whichever Mac's turn it is to send songs."""
    try:
        names = _tag_names(dir)  # (with them, once: a song row carries only its tags' ids; the cloud keeps them per Mac too)
        sc = _imports(dir, came) if st.get("imports") else []
        h, was = _sha(json.dumps([decks, names, sc] if sc or sc is None else [decks, names] if names else decks, sort_keys=True).encode()), load(dir)
        if h != was.get("lists_sent") or st.get("lists") != was.get("lists_got") \
                or not time.time() - LISTS_EVERY < (was.get("lists_at") or 0) <= time.time():
            got = api(dir, "POST", "/api/mac/lists", {"lists": decks, "hash": h, "mac": _mac_tag(dir),
                                                      **({"tags": names} if names else {}), **({"imports": sc} if sc or sc is None else {})})
            with change(dir) as c2:
                if token(dir):
                    c2["lists_sent"], c2["lists_got"], c2["lists_at"] = h, str(got.get("hash") or h), time.time()
                    st["lists"] = c2["lists_got"]  # (as the cloud has them now: not sent twice in one run)
    except CloudError as e:
        if e.status not in (409, 413, 429, 503):
            raise
        _log(dir, f"cloud: the playlists wait ({e})")
    except Exception as e:
        _log(dir, f"CLOUD PROBLEM: the playlists could not be sent ({e!r})")


def _run(dir, songs, current, keyed, extra, lists=None, grid=None, sc_add=None, safe=None, came=None, mine=None,
         when=None, at=None):
    st = api(dir, "GET", "/api/mac/state")
    with change(dir) as c:
        if not token(dir):  # (Leave pressed while this ran: nothing more is written)
            return False
        c.update(email=st.get("email", ""), name=str(st.get("name") or "")[:40], bytes=st.get("bytes", 0), quota=st.get("quota", 0), cost=st.get("cost"),
                 asks=st.get("asks") or [], unread=int(st.get("unread") or 0), admin=bool(st.get("admin")))
        if "password" in st:  # (no password yet: Options > Cloud and the sign-in screen offer Set a password)
            c["password"] = bool(st["password"])
        if st.get("email"):
            c["account"] = st["email"]
    if st.get("asks"):
        _notify(dir, st["asks"])
    try:  # the SoundCloud playlists asked for on the phone (never holds up the songs)
        _sc(dir, sc_add)
    except CloudError as e:
        if e.status == 401:
            raise
        _log(dir, f"CLOUD PROBLEM: the phone's SoundCloud playlists were not synced ({e})")
    except Exception as e:  # never silent: in cloud.log
        _log(dir, f"CLOUD PROBLEM: the phone's SoundCloud playlists stopped ({e!r})"[:300])
    try:  # Sync history away from home: the phone's Undo in, this Mac's history out (never holds up the songs)
        _safe(dir, st.get("safe"), safe)
    except CloudError as e:
        if e.status == 401:
            raise
        _log(dir, f"CLOUD PROBLEM: Sync history was not sent for the phone ({e})")
    except Exception as e:  # never silent: in cloud.log
        _log(dir, f"CLOUD PROBLEM: Sync history for the phone stopped ({e!r})"[:300])
    if mine and isinstance(st.get("mine"), dict) and st["mine"].get("who"):  # (an older cloud keeps no playlists)
        try:  # your own playlists, both ways (never holds up the songs)
            mine(st["mine"], lambda *a: api(dir, *a), lambda m: _log(dir, m))
        except CloudError as e:
            if e.status == 401:
                raise
            _log(dir, f"CLOUD PROBLEM: your playlists were not synced ({e})")
        except Exception as e:  # never silent: in cloud.log
            _log(dir, f"CLOUD PROBLEM: your playlists stopped ({e!r})"[:300])
    listing = None
    try:  # the cue style both ways (never holds up the songs)
        sync_style(dir, st.get("styleAt", 0))
        if load(dir).get("unshare_due") and not load(dir).get("share_cues"):  # (switched off while offline: now)
            share(dir, False)
        if load(dir).get("share_cues"):
            rels, listing = set((cuelearn.load(dir).get("last") or {}).get("from") or []), songs()
            sync_shared(dir, [g for r in (listing.get("songs") or []) if r.get("f") in rels for g in (r.get("g") or [])[:1]])
    except CloudError as e:
        if e.status == 401:
            raise
        _log(dir, f"CLOUD PROBLEM: the cue style was not synced ({e})")

    # 1. the phone's edits made in the cloud, merged here as phone.sync does for the phone itself. One for a song not
    # on this Mac now (deleted, or not back yet) is kept (held) and tried again each run: never dropped.
    seq, changed = int(load(dir).get("seq") or 0), False
    held = [e for e in load(dir).get("held") or [] if isinstance(e, dict)]
    while True:
        got = api(dir, "GET", f"/api/mac/edits?since={seq}")
        edits = got.get("edits") or []
        if edits or held:
            batch = held + [{k: e.get(k) for k in ("id", "f", "t", "ats", "base", "pads", "mem", "grid", "gbase",
                                                 "gwon", "gwas", "gclear") if k != "gwas" or k in e} for e in edits]
            bad = set()
            try:
                res = phone.sync(dir, batch, current, keyed, grid=grid, when=when, at=at)
                bad = set(res.get("bad") or [])
            except Exception:  # one odd edit never holds up the rest: each on its own, a bad one logged and passed
                res = {"files": [], "conflicts": []}
                for e in batch:
                    try:
                        one = phone.sync(dir, [e], current, keyed, grid=grid, when=when, at=at)
                        res["files"] += one.get("files") or []
                        res["conflicts"] += one.get("conflicts") or []
                        bad |= set(one.get("bad") or [])
                    except Exception as err:
                        _log(dir, f"CLOUD PROBLEM: a phone edit to {e.get('f')!r} could not be read ({err!r}); passed over")
            for x in res.get("conflicts") or []:
                if x.get("ask"):
                    _log(dir, f"cloud: {x['key']} of {x['f']!r} changed here and on the phone, no telling which came "
                              "first: this Mac's stays")
            changed = changed or bool(res.get("files"))
            was = {e["id"] for e in held}
            held = [e for e in batch if e.get("id") in bad]
            for e in held:
                if e["id"] not in was:
                    _log(dir, f"cloud: a phone edit to {e.get('f')!r} is kept until that song is on this Mac again")
            if edits:
                seq = max(e["seq"] for e in edits)
            with change(dir) as c:
                if not token(dir):
                    return changed
                if len(held) > 2000:
                    _log(dir, f"CLOUD PROBLEM: {len(held) - 2000} held phone edits over 2000 let go (oldest first)")
                c["seq"], c["held"] = seq, held[-2000:]
        # reviews: the newer of the two wins (a taken-back review comes as minus its time)
        seen = phone.reviewed(dir)
        for rel, t in (got.get("reviews") or {}).items():
            if not isinstance(t, (int, float)) or not t:
                continue
            if t > 0 and t > (seen.get(rel) or 0):
                phone.review(dir, rel, True, t)
            elif t < 0 and seen.get(rel) and -t > seen[rel]:
                phone.review(dir, rel, False)
        if len(edits) < 500:
            break

    # Another Mac of this account sending its songs (its turn, in the state above: nothing asked or written): this one
    # only takes the phone's edits (above) and says which Mac it is, so two libraries never take turns overwriting
    # each other's songs. The turn is taken (and kept) only once there's a song to send (step 2).
    t = st.get("turn") if isinstance(st.get("turn"), dict) else {}
    other = str(t.get("label") or "Another Mac")[:60] if t.get("by") and t.get("by") != _mac_tag(dir) else ""
    with change(dir) as c:
        if not token(dir):
            return changed
        c["sender"] = other
    if other:  # (its playlists still go: each Mac's own are kept apart in the cloud, so the phone has this one's too)
        decks = None
        if lists:
            try:
                decks = lists()
            except Exception as e:
                _log(dir, f"CLOUD PROBLEM: the playlists could not be read ({e!r})")
        if decks is not None and not st.get("hold"):  # (held: nothing sent, as below)
            _send_lists(dir, st, decks, came)
        return changed
    turned = 0.0

    # The account at its limit, or the cloud resting or full for everyone: nothing is sent until that's over (no
    # uploads, no details: each would only be refused again, every 10 minutes, and counted). What only frees room
    # still goes (songs gone from this Mac, files no song needs: never counted, never refused), so a full cloud can
    # empty out and open again by itself.
    if st.get("hold"):
        listing = listing or songs()
        try:
            had = load(dir)
            gone = _gone(dir, st.get("songs") or {}, {r["f"] for r in (listing.get("songs") or [])},
                         set(had.get("sent") or {}) | set(had.get("wait") or {}))
            if gone:
                api(dir, "POST", "/api/mac/remove", {"files": gone})
                with change(dir) as c:
                    for k in ("sent", "media", "wait"):
                        c[k] = {rel: v for rel, v in (c.get(k) or {}).items() if rel not in gone}
            _tidy(dir, bool(gone))
        except CloudError as e:
            if e.status == 401:
                raise
            _log(dir, f"cloud: freeing room waits ({e})")
        with change(dir) as c:
            if token(dir):
                c["error"] = st["hold"]
        try:  # (a held Mac still checks in, so the phone knows it's on: nothing being sent meanwhile; how far counts
            # the same songs as when it sends: those whose sound goes up)
            decks = None
            if lists:
                try:
                    decks = lists()
                except Exception:
                    pass
            rows, had = listing.get("songs") or [], load(dir)
            _, aud, _ = _audible(st, rows, _all_lists(dir, st, decks, came), had.get("media") or {})
            progress(dir, had.get("sent") or {}, [r["f"] for r in rows if aud(r["f"])], False, had.get("media") or {})
        except CloudError as e:
            if e.status == 401:
                raise
        except Exception as e:
            _log(dir, f"cloud: how far this Mac is wasn't kept ({e!r})")
        return changed

    # 2. what changed here goes up, a few songs at a time: each batch as soon as it's ready (a first run of a whole
    # library takes hours: the phone has songs within minutes, and a run stopped part-way keeps what's already up),
    # the synced playlist's songs first, then the decks' playlists in their order, then the rest
    have, server = set(st.get("blobs") or []), st.get("songs") or {}
    listing = listing or songs()
    rows = listing.get("songs") or []
    decks = None
    if lists:
        try:
            decks = lists()
        except Exception as e:
            _log(dir, f"CLOUD PROBLEM: the playlists could not be read ({e!r})")
    rows = order(rows, decks)
    c = load(dir)
    sent, media, skip = dict(c.get("sent") or {}), dict(c.get("media") or {}), dict(c.get("skip") or {})
    # songs whose details went up while their sound waited for room: not sent again until they change, but one a run
    # tries, to find out if there's room now
    wait, was_full, probes = dict(c.get("wait") or {}), bool(c.get("full")), []
    here = {r["f"] for r in rows}
    gone = _gone(dir, server, here, set(sent) | set(wait))
    freed = bool(gone)  # (files the cloud can let go this run: songs removed, or a song's file replaced or taken out)
    if gone:  # (first: their places count toward the account's songs)
        api(dir, "POST", "/api/mac/remove", {"files": gone})
        for rel in gone:
            sent.pop(rel, None)
            media.pop(rel, None)
            wait.pop(rel, None)
            server.pop(rel, None)
    room = int(st["maxSongs"]) - len(server) if st.get("maxSongs") else None
    audio = st.get("audio") is not False  # (songs off: the sound and covers stay on the Mac, never sent)
    # the sound only for the songs the phone chose (an older cloud says nothing: all); before a choice, details only. A
    # song no longer chosen has its sound taken out of the cloud (never the Mac's file), unless that can't be sure (a
    # playlist not found) or too many would go at once with the choice unchanged (a list half read): logged, kept
    choice, aud, (want, sure, up) = _audible(st, rows, _all_lists(dir, st, decks, came), media)
    missing_said = c.get("missing_said")
    drop = {rel for rel in up if rel in server and rel in here and not (want is None or rel in want)} if audio else set()
    had = sum(1 for rel in up if rel in server)
    if drop and not sure:
        if choice is not None and decks is not None and choice != c.get("missing_said"):  # (said once a choice; unread decks: said above)
            _log(dir, f"CLOUD PROBLEM: a playlist chosen for the phone is missing here; {len(drop)} songs keep their sound in the cloud")
            missing_said = choice
        drop = set()
    elif drop and choice == c.get("choice_was") and (len(drop) > GONE_MAX or len(drop) > 2 and len(drop) > GONE_SHARE * had):
        _log(dir, f"CLOUD PROBLEM: {len(drop)} songs' sound would leave the cloud (too many at once); kept until the playlists say so again")
        drop = set()
    full, rest, waits, probe = False, "", 0, None
    cant = set()  # (songs that can't go now: unreadable, refused this version, waiting for room; not in how far)
    goes = lambda: {rel for rel in here if aud(rel)} - cant  # (how far counts only the songs whose sound goes up)

    def todo():
        """Each song to send, in order, read only when its turn comes; the one waiting song tried this run last."""
        nonlocal room, waits, probe
        for row in rows:
            rel = row["f"]
            try:
                x = extra(rel)
                if not x:
                    cant.add(rel)
                    continue
                mine = current(rel)
                if mine is None:  # (not the same as no cues: sent as none, the phone would lose them)
                    raise ValueError("its cues didn't come through")
                meta = {k: v for k, v in row.items() if k not in ("f", "ok")}
                body = {"f": rel, "meta": meta, "cues": mine, "shift": x.get("shift") or 0,
                        "grid": x.get("grid"), "smart": x.get("smart") or [], "ok": row.get("ok") or 0}
                m = media.get(rel) or {}
                sig = _sig(x["path"])
                if m.get("big") == sig:
                    meta["big"] = 1  # (too big for the cloud: the phone doesn't wait for its sound, as how far counts it)
                h = _sha(json.dumps([body, sig], sort_keys=True).encode())
            except Exception as e:  # one song that can't be read never stops the others
                _log(dir, f"CLOUD PROBLEM: {rel!r} could not be read ({e!r}); passed over")
                cant.add(rel)
                continue
            if sent.get(rel) == h and server.get(rel) == h and not m.get("stale") and not m.get("wave_due") and rel not in drop \
                    and all(v in have for k, v in m.items() if k in ("aac", "wave", "cover")) and (m.get("aac") or m.get("big") == sig or not aud(rel)):
                continue
            k = skip.get(rel) or []
            if len(k) == 2 and k[0] == h and time.time() < k[1]:
                cant.add(rel)
                continue  # refused for this very version a little while ago
            if was_full and wait.get(rel) == h and server.get(rel) == h:
                probes.append((rel, x, body, sig, h))
                cant.add(rel)
                continue
            if rel not in server and room is not None:
                if room <= 0:
                    waits += 1
                    cant.add(rel)
                    continue  # (over the account's songs: not even encoded)
                room -= 1
            yield (rel, x, body, sig, h)
        if waits:
            _log(dir, f"cloud: {waits} songs wait: an account holds {st.get('maxSongs')}")
        if probes:  # (one a run, each in turn after the last one tried: a small one later in the list gets its go too)
            at, last = {r["f"]: i for i, r in enumerate(rows)}, c.get("probe")
            after = [p for p in probes if last in at and at[p[0]] > at[last]]
            probe = (after or probes)[0]
            cant.discard(probe[0])
            yield probe

    def send(items):
        """One batch: its files, then its details. False once this Mac left the cloud meanwhile."""
        nonlocal full, rest, freed
        batch = []
        for rel, x, body, sig, h in items:
            try:
                m, prev = dict(media.get(rel) or {}), media.get(rel) or {}
                a = aud(rel)
                if rel in drop:  # (no longer chosen: its sound leaves the cloud, its details stay)
                    for k in ("aac", "z", "stale"):
                        m.pop(k, None)
                    media[rel], prev = m, {k: v for k, v in prev.items() if k not in ("aac", "z", "stale")}
                if m.get("wave_due") and m.get("sig") == sig and not m.get("stale") and not rest:
                    try:  # (its waveform refused for now last time: tried again on its own, the rest as it was)
                        w = x["wave"]() if callable(x.get("wave")) else None
                        if w is not None:
                            m["wave"] = _upload(dir, have, json.dumps(w).encode(), "wave")
                        m.pop("wave_due")
                    except CloudError as e:
                        if e.status in (429, 503):
                            full, rest = True, str(e)
                        elif e.status != 413:
                            raise
                        elif str(e) == "too large":
                            m.pop("wave_due")
                        else:
                            full = True
                    media[rel] = m
                if m.get("sig") != sig or m.get("stale") or (a and m.get("aac") not in have and m.get("big") != sig):
                    m, wave_due = {"sig": sig}, callable(x.get("wave"))
                    try:
                        w = x["wave"]() if wave_due and not rest else None
                        if w is not None:
                            m["wave"] = _upload(dir, have, json.dumps(w).encode(), "wave")
                        wave_due = wave_due and bool(rest)  # (sent, or none to send; held back by a resting cloud: due)
                        pic = _cover(x["path"]) if audio and not full and not rest else None
                        if pic and len(pic) < 4 << 20:
                            m["cover"] = _upload(dir, have, pic, "cover")
                        if a and not full and not rest and not (prev.get("big") == sig):
                            got = phone.aac(x["path"])
                            if got:
                                tmp, out = got
                                try:
                                    with open(out, "rb") as f:
                                        data = f.read()
                                    m["aac"], m["z"] = _upload(dir, have, data, "aac"), len(data)
                                finally:
                                    shutil.rmtree(tmp, ignore_errors=True)
                    except CloudError as e:
                        if e.status in (429, 503):  # (the cloud resting or full for now: details still go up)
                            full, rest = True, str(e)
                        elif e.status != 413:
                            raise
                        elif str(e) == "too large":
                            wave_due = False
                            m["big"] = sig  # (this one file is over the cloud's size: not tried again until it changes)
                            _log(dir, f"cloud: {rel!r} is too large for the cloud; it goes up without its sound")
                        else:
                            full = True  # (the songs' details still go up: only their audio waits for room)
                    if wave_due and "wave" not in m:
                        m["wave_due"] = True  # (refused for now: tried again next run, even with no sound to send)
                    if a and "aac" not in m and prev.get("aac") in have and not m.get("big"):
                        m.update(aac=prev["aac"], z=prev.get("z"), stale=True)  # (the sound already up stays until there's room for the new)
                    media[rel] = m
                item = {**body, "hash": h, "aac": m.get("aac"), "wave": m.get("wave"), "cover": m.get("cover")}
                if audio and not a and not m.get("aac") and rel not in drop:
                    del item["aac"]  # (held back by the phone's choice, not taken out: the cloud keeps any sound it has)
                if rel in drop or any(prev.get(k) and prev.get(k) != item.get(k, prev[k]) for k in ("aac", "wave", "cover")):
                    freed = True  # (its old file no longer used once this goes up: tidied after this run)
                if m.get("aac") and m.get("z"):  # (the sound copy's size: the phone plans its saving by it)
                    item["meta"] = {**body["meta"], "z": m["z"]}
                try:
                    when = phone.mac_times(dir, rel)  # (when the Mac really changed each slot: the cloud dates them so)
                    item["times"] = {k: when(k) for k in body["cues"] if when(k)}
                    if (x.get("gridT") or 0) > 0:  # (when the grid was set here, so the cloud's newer-wins is right)
                        item["times"]["grid"] = x["gridT"]
                except Exception as e:
                    _log(dir, f"CLOUD PROBLEM: {rel!r}: the Mac's cue times could not be read ({e!r})")
                    item["times"] = {}
                batch.append(item)
            except CloudError:
                raise
            except _OnItsWay as e:  # (not sent this run, nor marked: tried again next run)
                _log(dir, f"cloud: {rel!r} waits: a file of it is still on its way ({e})")
            except Exception as e:
                _log(dir, f"CLOUD PROBLEM: {rel!r} could not be sent ({e!r}); passed over")
        if not batch:
            return True
        res = api(dir, "POST", "/api/mac/songs", {"songs": batch, "ack": load(dir).get("seq", 0),
                                                   "liked": str(listing.get("liked") or "")[:200]})
        bad = {b.get("f"): b.get("error") for b in res.get("bad") or []}
        for s in batch:
            m = media.get(s["f"]) or {}
            if s["f"] in bad:
                skip[s["f"]] = [s["hash"], time.time() + SKIP_DAYS * 86400]
                _log(dir, f"cloud: {s['f']!r} refused ({bad[s['f']]})")
            elif not m.get("stale") and (s.get("aac") or not full or m.get("big") or not aud(s["f"])) and not rest:
                sent[s["f"]] = s["hash"]
                skip.pop(s["f"], None)
                wait.pop(s["f"], None)
            else:
                wait[s["f"]] = s["hash"]  # (its details are up; its sound waits)
        with change(dir) as c2:
            if not token(dir):
                return False
            c2.update(sent=sent, media=media, skip=skip, wait=wait)
        progress(dir, sent, goes(), True, media)
        return True

    def turn():
        """This Mac's turn to send: taken before its first batch, kept every TURN_EVERY while it sends (a run with
        nothing to send asks nothing, so the Mac that is sending keeps it). False once another Mac has it."""
        nonlocal turned
        if time.time() - turned <= TURN_EVERY:
            return True
        other, turned = sender(dir), time.time()
        if other:
            with change(dir) as c2:
                c2["sender"] = other
        return not other

    items, ok = [], False
    try:
        for item in todo():
            if not items and not ok:
                if not turn():
                    return changed
                if decks is not None:  # (first: the phone asks "Which songs?" once the first songs are up, from these)
                    try:
                        _send_lists(dir, st, decks, came)
                    except CloudError as e:
                        if e.status == 401:
                            raise  # (else the songs still go, and step 3 tries them again)
                progress(dir, sent, goes(), True, media)  # (sending: only once there's a song to send)
            ok = True
            items.append(item)
            if len(items) >= BATCH:
                if not turn():  # (a long send keeps its turn; lost meanwhile: it stops)
                    return changed
                if not send(items):
                    return changed
                items = []
        if items and not send(items):
            return changed
    finally:  # (a run that stops part-way never leaves the phone told this Mac is still sending)
        try:
            progress(dir, sent, goes(), False, media)
        except Exception as e:
            _log(dir, f"cloud: how far this Mac is wasn't kept ({e!r})")

    # 3. the decks' playlists (the phone's filter), unless they went before the songs
    if decks is not None and not rest:
        _send_lists(dir, st, decks, came)

    try:
        _tidy(dir, freed, held=bool(rest))
    except CloudError as e:
        if e.status not in (429, 503):
            raise
        _log(dir, f"cloud: tidying waits ({e})")
    progress(dir, sent, goes(), False, media)
    st = api(dir, "GET", "/api/mac/state")
    with change(dir) as c:
        if not token(dir):
            return changed
        if probe:
            c["probe"] = probe[0]
        c["missing_said"] = missing_said
        if sure:  # (the choice this run went by: a later run taking many sounds out needs a new one; an unsure run says nothing)
            c["choice_was"] = choice
        c.update(sent=sent, media=media, wait={k: v for k, v in wait.items() if k in here or k in server}, full=full and not rest,
                 bytes=st.get("bytes", 0), quota=st.get("quota", 0), audio=audio, cost=st.get("cost"), asks=st.get("asks") or [],
                 error=rest or ("Your cloud space is full: songs without room go up without their sound." if full else ""))
    return changed


if __name__ == "__main__":
    print(json.dumps(status(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))), indent=1))
