"""Sign in first: a Mac with no account on The Crate cloud opens on one sign-in screen (signin.html) instead of the app,
so everyone with The Crate has an account their Mac is connected to (a git install from before accounts too, on its
next open after the update).

Sign in: email and password, sent to the cloud, which gives this Mac its own token at once (cloud.password_signin):
connected, no code, no browser. Create account: name, email and password; the cloud keeps it for Michael's Approve
(every address, his own too) and gives a ticket this Mac waits with (cloud.join_wait, up to WAIT_DAYS), so his yes
connects it by itself. "Use offline for now" always opens the app (for LATER_DAYS), so the app is never locked.
A connected Mac whose account has no password yet (made before passwords) is asked once for one: "Set a password"
(cloud.set_password), or "Not now" (for LATER_DAYS); it is also in Options > Cloud.
Sign in with your browser (the browser that downloaded The Crate is signed in already): a code, the cloud's page opened
with it, one Connect this Mac click there (start, reopen). The email is optional for it.

Passwords are only ever sent to the cloud: never kept, logged or shown here.
State in signin-first.json: {"email", "name", "asked" (time Create account was sent), "ticket", "url", "later" (time
"Use offline for now" was pressed), "pw_later", "error"}.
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
KEEP_HOURS = 24      # Sign in with your browser: a code kept good this long after asking (one every 10 minutes)
WAIT_DAYS = 14       # Create account: the Mac looks for Michael's yes this long (every POLL seconds)
POLL = 20
RENEW_GAP = 300      # seconds: never two new codes closer than this (the cloud allows 20 an hour from one address)
EMAIL_MAX = 254
PW_MAX = 200
NAME_MAX = 40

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


def _recent(t, now, days):
    return bool(t) and (now or time.time()) - t < days * 86400


def needs_password(dir, now=None):
    """Connected, and the cloud said this account has no password yet (not "Not now" lately)."""
    return bool(cloud.token(dir)) and cloud.load(dir).get("password") is False and \
        not _recent(load(dir).get("pw_later"), now, LATER_DAYS)


def needed(dir, now=None):
    """True when the app's pages show the sign-in screen instead (CRATE_NO_GATE: the tests that open the app's pages)."""
    if os.environ.get("CRATE_NO_GATE"):
        return False
    if has_account(dir):
        return needs_password(dir, now)
    return not _recent(load(dir).get("later"), now, LATER_DAYS)


def _waiting(s, now=None):
    return bool(s.get("ticket")) and _recent(s.get("asked"), now, WAIT_DAYS)


def state(dir):
    """GET /api/signin-first: {gate, step: start | waiting | password | done, email, code, error}. waiting: Create
    account sent, Michael's yes not come yet; password: connected, the account has none yet."""
    s, st = load(dir), cloud.status(dir)
    done = has_account(dir)
    code = not done and not _waiting(s) and bool(s.get("coded")) and time.time() - s["coded"] < KEEP_HOURS * 3600
    step = ("password" if needs_password(dir) else "done") if done else "waiting" if _waiting(s) else "start"
    return {"gate": needed(dir), "step": step, "email": s.get("email", "") or st.get("email", ""),
            "code": st.get("code", "") if code else "", "error": s.get("error", "")}


AWAY = "The Crate can't reach its cloud right now. Check the internet, or use it offline for now."


def _say(e):
    return AWAY if e.status == 0 else str(e)


def _clean(email):
    return (email or "").strip().lower()[:EMAIL_MAX]


def signin(dir, email, password, on_connected=None):
    """Sign in: email and password; this Mac connected to that account in the same step. None, or what went wrong."""
    email = _clean(email)
    if not valid_email(email):
        return "Type your email address."
    if not isinstance(password, str) or not password:
        return "Type your password."
    try:
        cloud.password_signin(dir, email, password[:PW_MAX])
    except cloud.CloudError as e:
        if e.status == 403:  # (asked to join, Michael hasn't said yes yet)
            return "Michael hasn't let you in yet."
        return _say(e)
    _change(dir, email=email, error="", ticket="", asked=0, later=0)
    if on_connected:
        on_connected()
    return None


def create(dir, name, email, password, on_connected=None):
    """Create account: kept for Michael's yes; this Mac waits for it with the cloud's ticket (keep). An address with an
    account already and this same password is simply signed in. None, or what went wrong."""
    email, name = _clean(email), (name or "").strip()[:NAME_MAX] or _name(_clean(email))
    if not valid_email(email):
        return "Type your email address."
    if not isinstance(password, str) or len(password) < cloud.PW_MIN:
        return f"Use at least {cloud.PW_MIN} characters for the password."
    if len(password) > PW_MAX:
        return "That password is too long."
    try:
        cloud.password_signin(dir, email, password)
        _change(dir, email=email, error="", ticket="", asked=0, later=0)
        if on_connected:
            on_connected()
        return None
    except cloud.CloudError as e:
        if e.status == 0:
            return AWAY
    try:
        got = cloud.create_account(dir, name, email, password)
    except cloud.CloudError as e:
        return _say(e)
    if not got.get("ticket"):
        return "The cloud didn't answer. Try again."
    _change(dir, email=email, name=name, asked=time.time(), ticket=got["ticket"], url=got["url"], later=0, error="")
    keep(dir, on_connected)
    return None


def set_password(dir, password):
    """Set a password (a connected Mac whose account has none). None, or what went wrong."""
    if not isinstance(password, str) or len(password) < cloud.PW_MIN:
        return f"Use at least {cloud.PW_MIN} characters."
    if len(password) > PW_MAX:
        return "That password is too long."
    try:
        cloud.set_password(dir, password)
    except cloud.CloudError as e:
        return _say(e)
    return None


def password_later(dir):
    _change(dir, pw_later=time.time())


def back(dir):
    """Waiting, Back: the sign-in form again (the request stays with Michael)."""
    _change(dir, ticket="", asked=0, error="")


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
    """Sign in with your browser: a code and the browser opened at the cloud's page. The email is optional (it only
    fills the page's email box when the browser isn't signed in); one typed must be an address. None, or what went
    wrong."""
    email = (email or "").strip().lower()
    if email and not valid_email(email):
        return "Type your email address."
    email = email or load(dir).get("email", "")
    url = cloud.find(dir)
    if not url:
        _change(dir, error=AWAY)
        return AWAY
    try:
        got = cloud.connect_start(dir, url)
    except cloud.CloudError as e:
        msg = _say(e)
        _change(dir, error=msg)
        return msg
    _change(dir, email=email, coded=time.time(), later=0, error="", renewed=time.time())
    # (no request to join from here: one needs a password, so a new address uses Create account on the page)
    opener(page_link(got["link"].rsplit("/link", 1)[0], got["code"], email))
    keep(dir, on_connected)
    return None


def reopen(dir, opener=_open, on_connected=None):
    """Open sign-in page again: the same code while it's good, else a new one."""
    email, st = load(dir).get("email", ""), cloud.status(dir)
    if not st.get("code"):
        return start(dir, email, opener, on_connected)
    url = (cloud.load(dir).get("pending") or {}).get("url") or cloud.find(dir) or ""
    opener(page_link(url.rstrip("/"), st["code"], email))
    return None


def forgot(dir, opener=_open):
    """Forgot password?: the cloud's page that asks Michael for a new sign-in link, in the browser. None, or what went wrong."""
    url = cloud.find(dir)
    if not url:
        _change(dir, error=AWAY)
        return AWAY
    opener(url.rstrip("/") + "/forgot")
    return None


def later(dir):
    """Use offline for now: the app opens; the screen comes back after LATER_DAYS (the code is still kept good meanwhile,
    so Michael's yes still connects this Mac)."""
    _change(dir, later=time.time())


def keeping(dir):
    """True while Create account waits for Michael, or a code from Sign in with your browser is kept good (after a
    restart, the wait goes on)."""
    s = load(dir)
    if has_account(dir):
        return False
    return _waiting(s) or (bool(s.get("coded")) and time.time() - s["coded"] < KEEP_HOURS * 3600)


def _wait_yes(dir, sleep):
    """Create account: looks every POLL seconds until Michael's yes connects this Mac (True), or he said no (False)."""
    while keeping(dir) and _waiting(load(dir)):
        s = load(dir)
        try:
            if cloud.join_wait(dir, s["ticket"], s.get("url")):
                _change(dir, ticket="", asked=0, error="")
                return True
        except cloud.CloudError as e:
            if e.status == 403:
                _change(dir, ticket="", asked=0, error="Michael didn't let this account in.")
                return False
            if e.status == 400:  # (no such ticket any more: start again)
                _change(dir, ticket="", asked=0, error="That request ran out. Create the account again.")
                return False
        sleep(POLL)
    return False


def keep(dir, on_connected=None, sleep=time.sleep):
    """In the background: Create account's wait for Michael's yes; or Sign in with your browser's code, a new one when
    it runs out, until connected or KEEP_HOURS later. One at a time."""
    with _lock:
        if _keeping[0]:
            return
        _keeping[0] = True

    def run():
        try:
            if _waiting(load(dir)):
                if _wait_yes(dir, sleep) and on_connected:
                    on_connected()
                return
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
