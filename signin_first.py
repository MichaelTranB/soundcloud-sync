"""Sign in first: a Mac with no account on The Crate cloud opens on one sign-in screen (signin.html) instead of the app,
so everyone with The Crate has an account their Mac is connected to (a git install from before accounts too, on its
next open after the update).

Sign in: the Mac asks the cloud for a connect code (cloud.connect_start), tells the cloud this address would like in
(its /join/ask: kept for the administrator only when it can't sign in already) and opens the cloud's page in the
browser, the code and the address filled in there. Signed in on that browser already (or once the email link is
opened), connecting is one tap. A new address waits for Michael's yes: the screen says so, the code is renewed while it
waits (KEEP_HOURS), and "Use offline for now" always opens the app (for LATER_DAYS), so the app is never locked.

State in signin-first.json: {"email", "asked" (time), "later" (time "Use offline for now" was pressed), "error"}.
"""
import json
import os
import pwd
import subprocess
import threading
import time
import urllib.parse

import cloud

STATE = "signin-first.json"
LATER_DAYS = 7       # "Use offline for now": the app opens without the screen for this long, then it shows again
KEEP_HOURS = 24      # waiting for Michael: the Mac keeps a code good this long after Sign in (one every 10 minutes)
RENEW_GAP = 300      # seconds: never two new codes closer than this (the cloud allows 20 an hour from one address)
EMAIL_MAX = 254

_lock = threading.Lock()
_keeping = [False]


def _path(dir):
    return os.path.join(dir, STATE)


def load(dir):
    try:
        with open(_path(dir)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(dir, s):
    tmp = _path(dir) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, _path(dir))


def _change(dir, **kv):
    with _lock:
        s = load(dir)
        s.update(kv)
        _save(dir, s)
        return s


def has_account(dir):
    """Connected now, or connected to an account before (Leave keeps which one): never the screen."""
    return bool(cloud.token(dir)) or bool(cloud.load(dir).get("account"))


def needed(dir, now=None):
    """True when the app's pages show the sign-in screen instead (CRATE_NO_GATE: the tests that open the app's pages)."""
    if os.environ.get("CRATE_NO_GATE") or has_account(dir):
        return False
    later = load(dir).get("later") or 0
    return not (later and (now or time.time()) - later < LATER_DAYS * 86400)


def state(dir):
    """GET /api/signin-first: {gate, step: start | waiting | done, email, code, error}."""
    s, st = load(dir), cloud.status(dir)
    done = has_account(dir)
    waiting = not done and bool(s.get("asked")) and time.time() - s["asked"] < KEEP_HOURS * 3600
    return {"gate": needed(dir), "step": "done" if done else "waiting" if waiting else "start",
            "email": s.get("email", ""), "code": st.get("code", "") if waiting else "", "error": s.get("error", "")}


def _name(email):
    """The name sent with the request to join: the Mac account's full name, else the address before the @."""
    try:
        full = (pwd.getpwuid(os.getuid()).pw_gecos or "").split(",")[0].strip()
    except (KeyError, OSError):
        full = ""
    return (full or email.split("@")[0])[:40]


def _open(url):
    subprocess.Popen(["open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def page_link(base, code, email):
    """The cloud's connect page with this Mac's code; the address rides in the #fragment, which never leaves the
    browser (the cloud's sign-in page fills its email box from it)."""
    q = "?code=" + urllib.parse.quote(code) if code else ""
    return f"{base}/link{q}" + ("#email=" + urllib.parse.quote(email) if email else "")


def valid_email(email):
    return 3 <= len(email) <= EMAIL_MAX and email.count("@") == 1 and "." in email.split("@")[1] and " " not in email


def start(dir, email, opener=_open, on_connected=None):
    """Sign in: a code, the request to join, the browser opened at the cloud's page. None, or what went wrong."""
    email = (email or "").strip().lower()
    if not valid_email(email):
        return "Type your email address."
    url = cloud.find(dir)
    if not url:
        _change(dir, error="The Crate can't reach its cloud right now. Check the internet, or use it offline for now.")
        return load(dir)["error"]
    try:
        got = cloud.connect_start(dir, url)
    except cloud.CloudError as e:
        msg = "The Crate can't reach its cloud right now. Check the internet, or use it offline for now." if e.status == 0 else str(e)
        _change(dir, error=msg)
        return msg
    _change(dir, email=email, asked=time.time(), later=0, error="", renewed=time.time())
    try:  # (best effort: an address that can sign in already keeps nothing there, a new one waits for Michael)
        cloud.api(dir, "POST", "/join/ask", {"name": _name(email), "email": email}, url=url, auth=False, timeout=15)
    except cloud.CloudError:
        pass
    opener(page_link(got["link"].rsplit("/link", 1)[0], got["code"], email))
    keep(dir, on_connected)
    return None


def reopen(dir, opener=_open, on_connected=None):
    """Open sign-in page again: the same code while it's good, else a new one."""
    s = load(dir)
    if not s.get("email"):
        return "Type your email address."
    st = cloud.status(dir)
    if not st.get("code"):
        return start(dir, s["email"], opener, on_connected)
    url = (cloud.load(dir).get("pending") or {}).get("url") or cloud.find(dir) or ""
    opener(page_link(url.rstrip("/"), st["code"], s["email"]))
    return None


def later(dir):
    """Use offline for now: the app opens; the screen comes back after LATER_DAYS (the code is still kept good meanwhile,
    so Michael's yes still connects this Mac)."""
    _change(dir, later=time.time())


def keeping(dir):
    """True when a Sign in is still waiting (after a restart, the wait goes on)."""
    s = load(dir)
    return not has_account(dir) and bool(s.get("asked")) and time.time() - s["asked"] < KEEP_HOURS * 3600


def keep(dir, on_connected=None, sleep=time.sleep):
    """In the background: waits for the code to be used and makes a new one when it runs out, until connected or
    KEEP_HOURS after Sign in. One at a time."""
    with _lock:
        if _keeping[0]:
            return
        _keeping[0] = True

    def run():
        try:
            while keeping(dir):
                if not cloud.waiting(dir):
                    s = load(dir)
                    if time.time() - (s.get("renewed") or 0) < RENEW_GAP:
                        sleep(RENEW_GAP)
                        continue
                    try:
                        _change(dir, renewed=time.time())
                        cloud.connect_start(dir, cloud.find(dir))
                    except cloud.CloudError:
                        sleep(60)
                        continue
                if cloud.connect_wait(dir):
                    _change(dir, error="")
                    if on_connected:
                        on_connected()
                    return
        finally:
            _keeping[0] = False

    threading.Thread(target=run, daemon=True).start()
