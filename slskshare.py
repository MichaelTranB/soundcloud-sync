"""Soulseek, the give-back side: your music folder is shared while The Crate is open, and how Soulseek treats your
account is watched. Standard library only.

Sharing: slskd (github.com/slskd/slskd, installed by soulseek-share.sh: a pinned release, checksum checked) runs as
The Crate's child, only while The Crate is open (Open: its menu-bar app runs, or a page of it is open), and never
before its one-time notice was seen. It shares the music folder's songs that passed the safety check only (links(): no USB, no
other folder, nothing hidden, nothing that isn't an audio file), reading files and never changing them, to 2 people at a time, at most
SPEED KiB/s and DAILY bytes a day (SENT). It stops when The Crate closes or stops: on a normal quit, and within
seconds when it is killed (a small watcher ends it).
Soulseek allows one sign-in per name, so while soulseek.sh searches or a sign-in is checked (sockseek signed in as
the same name) sharing pauses: pause() writes BUSY and waits for slskd to end, and it starts again after.

Never a tight loop, also across restarts of The Crate (the waits are kept in STATE): one start a minute at most; a
failed sign-in waits 2, 4, 8... minutes, up to an hour; a sign-in Soulseek turned down waits until the sign-in
changes; when another program signs in as the same name, 30 minutes.

How Soulseek treats you (ACCOUNT, written after every search by soulseek.sh, and by the sharing side): people who
turned your downloads away ("Banned", "File not shared.": what Soulseek programs send people who share nothing),
and sign-ins the server didn't answer (a blocked account gets no answer at all, see SLSKPROTOCOL.md). No internet,
or Soulseek's server out of reach, is "offline" and never counts as blocked: "noanswer" only when the server could be
reached (reachable()). The page shows one line from it (app.py's soulseekShare)."""
import contextlib, fcntl, hashlib, json, os, re, secrets, signal, socket, stat, subprocess, sys, tempfile, threading, time, unicodedata, urllib.request

def _pinned():
    """soulseek-share.sh's pinned slskd version ("" when it can't be read)."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "soulseek-share.sh")) as f:
            return re.search(r'^SLSKD_VER="?([\w.]+)"?', f.read(), re.M).group(1)
    except (OSError, AttributeError):
        return ""


# The Crate's own copy, in its own folder: never another slskd on this Mac, never ~/.local/bin/slskd.
SLSKD = os.path.expanduser(f"~/.local/share/crate-slskd-{_pinned()}/slskd")
DIGEST = ".slskd.sha256"  # (app folder) that copy's SHA-256, taken by soulseek-share.sh from the checked download
LINKS = "Soulseek share"  # (app folder) what slskd shares: links to the songs the safety check passed (links())
SERVICE = "soundcloud-sync-soulseek"  # the Keychain item soulseek-login.sh and the page's sign-in save
MADE = "soulseek-links.json"  # the links links() made in LINKS ([path, disk, inode] each: only those are ever
# removed) and the folders The Crate moved aside there (only those are ever tidied): _Made
STATE = "soulseek-share.json"  # what sharing is doing (the page reads it through app.py), and its waits
SENT = "soulseek-sent.json"  # what was uploaded today (the daily cap)
ACCOUNT = "soulseek-account.json"  # how Soulseek treated this account lately
BUSY = ".soulseek-busy"  # who is signed in as this name now (soulseek.sh, soulseek-login.sh, app.py's check): claim()
PIDF = ".slskd.pid"  # slskd's process id, so a stop from soulseek.sh or a later start finds it
HOME = ".slskd"  # slskd's own folder (settings, logs, its empty download folders)
SLOTS = 2  # people downloading from you at once
SPEED = 976  # KiB/s for all of them together (1 MB/s): a DJ's internet stays free for everything else
DAILY = 5 * 10**9  # bytes uploaded a day at most; then sharing waits for the next day
TICK = 3.0  # seconds between two turns of the loop
COUNT_EVERY = 30  # seconds between two counts of today's uploads
API_WAIT = 5  # seconds a question to slskd's web API (or reachable()) waits for an answer
STOP_WAIT = 15  # stop(): up to 10 s for slskd to end, then it is killed (and waited for, 5 s at most)
PRUNE_EVERY = 30  # seconds between two looks at the share folder, whether slskd runs or not (and at once when
# the safety check's list changes): a song gone from the music folder loses its link, so its room is freed
GAP = 60  # seconds between two sign-ins, whatever happens
KICKED = 30 * 60  # another program signed in as this name
NO_ANSWER = 2 * 60  # not signed in by then (slskd keeps trying), or slskd itself not answering: stopped, tried later
# The most that can still go out at SPEED after the last count that was under the cap: COUNT_EVERY until the next
# one; slskd's web API then hanging (each question API_WAIT) or the sign-in lost, for NO_ANSWER; the turn that sees
# it (TICK, its question, and reachable()); and the stop. About 3 minutes (183 MB, under 4% of DAILY): sharing stops
# that much before DAILY, so DAILY is never passed. slskd's own daily limit (config()) is a second stop, per person.
WORST = COUNT_EVERY + API_WAIT + NO_ANSWER + TICK + 2 * API_WAIT + STOP_WAIT
MARGIN = SPEED * 1024 * WORST
# Uploads not counted for this long (awake time) and slskd is stopped, whatever else is going on (its API down and up
# again, the sign-in lost, counts failing): the turn that sees it (TICK, and the last one's questions), its own
# question, the stop's last count, and the stop itself still fit in WORST, so charge() never charges less than went out.
UNCOUNTED = WORST - STOP_WAIT - TICK - 5 * API_WAIT


def limit(daily):
    """When sharing stops for the day: the cap, less MARGIN (a tenth of it at most: a test's tiny cap)."""
    return int(daily - min(MARGIN, daily // 10))  # (whole: slskd won't start on "4593.0")
KEEPS_FAILING = 3  # times in a row slskd ended by itself before the page calls it a problem
SERVER = ("vps.slsknet.org", 2271)  # Soulseek's server (slskd's own default)
AUDIO = "mp3|flac|wav|aiff?|m4a|ogg|opus|alac|aac"
# slskd applies these to every folder's and every file's whole path: a hidden one (.sockseek-staging, .index.sldl),
# a half-downloaded one, and macOS's folder icon file. filters() adds the one that leaves out every file that
# isn't an audio file (notes, covers, To Buy.txt, a file with no extension) but keeps every folder ("Mr.Oizo").
FILTERS = [r"[\\/]\.", r"\.incomplete$", "Icon\r$"]
TURNED_AWAY = 3  # people refusing you in one run before the page says so
RUNS = 20  # runs kept in ACCOUNT


def _now():
    return time.time()


def _mono():
    """Time that runs only while the Mac is awake (never set back): how long slskd could have been uploading."""
    return time.monotonic()


def _dump(path, data):
    """Written whole or not at all, readable by this Mac's user only (mkstemp makes it 0600)."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=os.path.basename(path) + ".")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _load(path, default):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, type(default)) else default
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------------------------------------------------------
# How Soulseek treats this account: read from sockseek's log after each run (soulseek.sh) and from slskd.

REJECT = re.compile(r"TransferRejectedException: (?:Transfer rejected: )?(.+?)\s*$")
ATTEMPT = re.compile(r"SongJob: download attempt failed: .*: ([^:\\]+)\\\.\.\\")
# Soulseek.NET's words: "The server rejected login attempt: INVALIDPASS" (or INVALIDUSERNAME, EMPTYPASSWORD).
REFUSED = re.compile(r"rejected login|LoginRejected|INVALIDPASS|INVALIDUSERNAME|EMPTYPASSWORD|invalid ?pass|"
                     r"wrong password", re.I)
NO_REPLY = re.compile(r"login failed: The wait timed out|login.{0,40}timed out", re.I)
# No internet, no name lookup, or Soulseek's server out of reach or full: slskd 0.26.2 says "Failed to reconnect:
# Failed to resolve address" with no internet; .NET's own words for the rest.
OFFLINE = re.compile(r"Connection refused|SVRFULL|SVRPRIVATE|INVALIDVERSION|Failed to connect|Failed to resolve|"
                     r"resolve address|nodename nor servname|No such host|Name or service not known|"
                     r"Network is unreachable|Network is down|No route to host|Host is down|"
                     r"NetworkUnreachable|HostUnreachable|HostNotFound|TryAgain|Temporary failure in name", re.I)
KICK = re.compile(r"Kicked from server|KickedFromServer|Relogged", re.I)
# The server turning every sign-in away for a while (full, private, an old version): the same "rejected login" words,
# but nothing to do with the name or password, so never "refused" (that one is not tried again until it changes).
SERVER_SIDE = re.compile(r"SVRFULL|SVRPRIVATE|INVALIDVERSION", re.I)


def refused(text):
    """A line of text says Soulseek turned this name and password down (not a server-side reason: SERVER_SIDE)."""
    return any(REFUSED.search(line) and not SERVER_SIDE.search(line) for line in text.splitlines())
# Anything that only happens signed in: a file found, a download tried.
SIGNED_IN = re.compile(r"SongJob: (?:succeeded|downloading):|download attempt failed:")



def managed(binary, dir):
    """True for The Crate's own slskd as soulseek-share.sh installed it: a file (not a link) whose SHA-256 is the
    one it took from the checked download (DIGEST). Anything else there is never given the sign-in. Checked at every
    start (under half a second). (Another binary than SLSKD: a test's stand-in.)"""
    if binary != SLSKD:
        return True
    try:
        with open(os.path.join(dir, DIGEST)) as f:
            want = f.read().split()[0]
        st = os.lstat(binary)
        if not stat.S_ISREG(st.st_mode) or not st.st_mode & 0o100:
            return False
        h = hashlib.sha256()
        with open(binary, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except (OSError, IndexError):
        return False
    return h.hexdigest() == want

SEARCH_RAN = re.compile(r"SongJob|search|result", re.I)


def search_ran(text):
    """True when sockseek's output shows a search made (its lines about one), whatever else it says."""
    return bool(SEARCH_RAN.search(text or ""))


def auth_text(text):
    """The log's lines that could be about the sign-in: none about a song, a search, a transfer or a file, whose
    names can say anything ("Wrong Password.mp3" found, or uploaded) and so never read as a refusal or a kick."""
    about = re.compile(r"SongJob|search|download|transfer|upload|result|enqueue|\.(?:" + AUDIO + r")\b", re.I)
    return "\n".join(line for line in text.splitlines() if not about.search(line))


def turned_away(reason):
    """True for the answers a Soulseek program gives someone it won't serve: Nicotine+ says "Banned" (with an
    optional note), SoulseekQt and slskd say "File not shared." (SLSKPROTOCOL.md, "Upload Denied")."""
    r = reason.strip().lower()
    return r.startswith("banned") or r == "file not shared."


def read_run(text):
    """One sockseek run's log: who refused which download and why, and how the sign-in went.
    {"refused": {reason: n}, "turnedAway": people, "login": "ok"|"refused"|"noanswer"|"down"|"kicked"|""}."""
    reasons, away, peer = {}, set(), ""
    for line in text.splitlines():
        m = ATTEMPT.search(line)
        if m:
            peer = m.group(1)
            continue
        m = REJECT.search(line)
        if m and not line.startswith(" ---> "):  # (the same refusal again, inside a later stack trace)
            r = m.group(1)
            reasons[r] = reasons.get(r, 0) + 1
            if turned_away(r) and peer:
                away.add(peer)
    signed_in, auth = bool(SIGNED_IN.search(text)), auth_text(text)
    login = ("refused" if refused(auth) else "kicked" if KICK.search(auth) else "ok" if signed_in
             else "offline" if OFFLINE.search(text) else "noanswer" if NO_REPLY.search(text)
             else "ok" if "Logging in as" in text else "")
    return {"refused": reasons, "turnedAway": len(away), "login": login}


def reachable(server=SERVER, timeout=API_WAIT):
    """True when Soulseek's server can be reached: its name looks up and it takes a connection. A blocked account
    still gets that far (the server just never answers its sign-in); no internet doesn't."""
    try:
        with socket.create_connection(server, timeout=timeout):
            return True
    except OSError:  # (a failed name lookup is one too: socket.gaierror)
        return False


def note(dir, run, source="search"):
    """Adds one run (read_run's answer, or the sharing side's {"login": ...}) to ACCOUNT, newest last."""
    path = os.path.join(dir, ACCOUNT)
    acc = _load(path, {})
    runs = [r for r in acc.get("runs", []) if isinstance(r, dict)][-(RUNS - 1):]
    runs.append({"at": int(_now()), "source": source, **run})
    _dump(path, {"runs": runs})


def record(dir, logs):
    """soulseek.sh, after a run: its logs read and noted. Prints a line for soulseek.log when it matters."""
    text = ""
    for name in logs:
        try:
            with open(os.path.join(dir, name), errors="replace") as f:
                text += f.read() + "\n"
        except OSError:
            pass
    if not text.strip():
        return
    run = read_run(text)
    if run["login"] == "noanswer" and not reachable():
        run["login"] = "offline"  # no internet: never a sign of a blocked account
    note(dir, run)
    if run["turnedAway"]:
        print(f"{run['turnedAway']} people turned your downloads away (they don't serve people who share nothing)")
    if run["login"] in ("refused", "noanswer"):
        print("Soulseek PROBLEM: " + ("it turned down the saved sign-in" if run["login"] == "refused" else
                                      "its server didn't answer the sign-in (the account may be blocked)"))


def account(dir):
    """What the page says about this account: {"turnedAway": people in the last search run (0 when fine),
    "signin": "" | "refused" | "blocked"}. Blocked: the last two sign-ins (searches or sharing) got no answer while
    the server could be reached. Offline ones ("down": the same, noted by an earlier version) never count."""
    runs = [r for r in _load(os.path.join(dir, ACCOUNT), {}).get("runs", []) if isinstance(r, dict)]
    logins = [r.get("login") for r in runs if r.get("login") and r.get("login") not in ("offline", "down")]
    searches = [r for r in runs if r.get("source") == "search"]
    last = logins[-1] if logins else ""
    signin = ("refused" if last == "refused" else
              "blocked" if len(logins) >= 2 and logins[-1] == logins[-2] == "noanswer" else "")
    away = searches[-1].get("turnedAway", 0) if searches else 0
    return {"turnedAway": away if isinstance(away, int) and away >= TURNED_AWAY else 0, "signin": signin}


# ---------------------------------------------------------------------------------------------------------------
# Sharing: slskd while The Crate is open.

def _lit(text):
    """text as a regex that matches only itself, in .NET's and Python's syntax alike (punctuation escaped)."""
    return "".join("\\" + c if c in "\\.^$|?*+()[]{}" else c for c in text)


def filters(music):
    """FILTERS, and one more: a path that isn't one of the music folder's folders and doesn't end in an audio
    extension is left out. slskd applies its filters to folders and files alike and can't tell them apart, so the
    folders are named (found now; one made later stays out until the next start: never shared by mistake)."""
    folders = [music]
    for root, dirs, _ in os.walk(music):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        folders += [os.path.join(root, d) for d in dirs]
    keep = "|".join(_lit(f) for f in folders)
    return FILTERS + [r"(?i)^(?!(?:" + keep + r")$)(?!.*\.(?:" + AUDIO + r")$)"]


def approved(dir, music):
    """The music folder's songs the safety check passed (safety-ok.tsv), as they are now: each a file (never a link,
    nor in a linked folder) whose size and time still match its approval, with an audio name, nothing hidden.
    [(path in the folder, its stat)]."""
    import safety  # (its CLAM: an approval from before a virus scanner was installed counts only while there's none)
    real = os.path.realpath(music)
    out = []
    try:
        with open(os.path.join(dir, "safety-ok.tsv")) as f:
            rows = f.read().splitlines()
    except OSError:
        return out
    for row in rows:
        rel, *rest = row.split("\t")
        try:
            size, mtime = int(rest[0]), int(rest[1])
        except (IndexError, ValueError):
            continue
        if safety.CLAM and rest[2:] != ["1"]:
            continue
        parts = rel.split("/")
        if (not rel or rel.startswith("/") or any(p in ("", ".", "..") or p.startswith(".") for p in parts)
                or not re.search(r"\.(?:" + AUDIO + r")$", rel, re.I)):
            continue
        p = os.path.join(real, rel)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if (stat.S_ISREG(st.st_mode) and (st.st_size, int(st.st_mtime)) == (size, mtime)
                and os.path.realpath(p) == p):
            out.append((rel, st))
    return out


def _own_dir(path, make=False):
    """path is a folder of this Mac's user's own, never a link to one (os.walk would follow a link given as its top:
    a link to a music library there, and turning sharing off would empty that library). make: made when missing."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not make:
            return False
        os.makedirs(path, mode=0o700, exist_ok=True)
        st = os.lstat(path)
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()


def _visible_song(rel):
    """An audio name with nothing hidden in its path: what slskd shares."""
    return bool(re.search(r"\.(?:" + AUDIO + r")$", rel, re.I)) and not any(p.startswith(".") for p in rel.split(os.sep))


def _made_here(p, rel, st, made):
    """An entry of the share folder that links() made: a link (a symbolic one holds nothing of its own), or a song's
    hard link links() noted making under this very name (`made`: MADE), this user's, with an audio name, nothing
    hidden. Only these are ever removed: a song someone put there by hand (its only copy) never is (_foreign(): to
    the Trash)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and _ours_file(p, st, made) and _visible_song(rel)


def _ours_file(p, st, made):
    """A file of the share folder that is The Crate's: noted in MADE under this name, or a second name of an approved
    song's own file (its song is still in the library under its own name, so removing this name loses nothing: as
    after a folder's name changed only in case, which macOS keeps as it was)."""
    return made.has(p, st) or ((st.st_dev, st.st_ino) in made.songs and st.st_nlink > 1)


def _fold(rel, icase=True):
    """A name as the Mac's disk compares it: Unicode form (é as one sign or two) never makes two names, nor case on
    a disk that takes names differing only in case as one (icase: _icase())."""
    rel = unicodedata.normalize("NFC", rel)
    return rel.casefold() if icase else rel


def _icase(path):
    """The disk path is on takes names differing only in case as one (macOS's usual; never a case-sensitive one).
    Unknown (path not there yet): taken as one, as the Mac's own disk does."""
    try:
        return os.pathconf(path, 11) == 0 if sys.platform == "darwin" else False  # (11: _PC_CASE_SENSITIVE)
    except (OSError, ValueError):
        return True


def _foreign(p, rel, st, made):
    """A song in the share folder that links() didn't make (put there by hand, or by someone else): slskd would
    share it, so it goes, but to the Trash (_to_trash()), never removed."""
    return stat.S_ISREG(st.st_mode) and not _ours_file(p, st, made) and _visible_song(rel)


class _Made:
    """MADE: the entries links() made in the share folder (LINKS), each by its path there and its file ([path, disk,
    inode]): a file is only ours under the name The Crate gave it (the same song moved in under another name, or
    put back where a link was, is someone's own), and each of a song's links is ours on its own. Names are compared
    as the disk compares them (_fold()). retired: the folders The Crate moved aside there (RETIRED): only those are
    ever tidied. songs: the approved songs' own files ([disk, inode]), set by links()."""

    def __init__(self, base, entries=(), retired=()):
        self.base = os.path.normpath(base)
        self.icase = _icase(self.base)
        self.entries = {}  # (folded path, disk, inode): the path as on disk
        for r, d, i in entries:
            self.entries[(self.fold(r), d, i)] = r
        self.retired = set(retired)
        self.songs = set()
        self.partial = False  # made again from a look that couldn't see everything: tried again next time
        self.old = None  # the version before's [disk, inode] list it was made from (_seeded()), if any
        self.seen = set()  # (disk, inode) of each entry _clear() looked at this pass (_STUCK kept to those)

    def fold(self, rel):
        return _fold(rel, self.icase)

    def rel(self, p):
        return os.path.relpath(p, self.base)

    def key(self, p, st):
        return (self.fold(self.rel(p)), st.st_dev, st.st_ino)

    def has(self, p, st):
        return self.key(p, st) in self.entries

    def add(self, p, st):
        self.entries[self.key(p, st)] = self.rel(p)

    def discard(self, p, st):
        self.entries.pop(self.key(p, st), None)

    def moved(self, old, new):
        """A folder of the share folder renamed: its entries follow it."""
        a, b = self.rel(old), self.rel(new)
        out = {}
        for (_, d, i), r in self.entries.items():
            if r == a or r.startswith(a + os.sep):
                r = b + r[len(a):]
            out[(self.fold(r), d, i)] = r
        self.entries = out


def _made_path(links_root):
    return os.path.join(os.path.dirname(os.path.normpath(links_root)), MADE)


def _made_load(links_root):
    """MADE as a _Made. None: there is none to trust (none yet: made by an earlier version of The Crate; or one that
    can't be read, is damaged, or is of another disk than the share folder's, as after a move or a restore): then it
    is made again from the folder itself (_seeded()), never taken as "none of ours". One kept by the version
    before (a list of [disk, inode]) is read as the entries of those files found there now."""
    try:
        return _made_read(links_root)
    except Exception as e:  # (any record that can't be read is none: never a stop of sharing for good)
        print(f"slskshare: the share record couldn't be read ({type(e).__name__}): made again", file=sys.stderr)
        return None


def _made_read(links_root):
    try:
        with open(_made_path(links_root)) as f:
            got = json.load(f)
        disk = os.stat(links_root).st_dev
    except (OSError, ValueError, RecursionError):
        return None
    def inodes(xs):
        old = set()
        for x in xs:
            if not (isinstance(x, list) and len(x) == 2 and all(type(v) is int for v in x)) or x[0] != disk:
                return None
            old.add((x[0], x[1]))
        return old
    if isinstance(got, list):
        old = inodes(got)
        return None if old is None else _seeded(links_root, old)  # (only names with one outside)
    if not isinstance(got, dict) or not isinstance(got.get("links"), list) or not isinstance(got.get("retired"), list):
        return None
    made = _Made(links_root)
    for x in got["links"]:
        if not (isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) and all(type(v) is int for v in x[1:])
                and x[1] == disk and x[0] and "\0" not in x[0] and not os.path.isabs(x[0])
                and ".." not in x[0].split(os.sep)):
            return None
        made.entries[(made.fold(os.path.normpath(x[0])), x[1], x[2])] = os.path.normpath(x[0])
    for n in got["retired"]:
        if not (isinstance(n, str) and RETIRED_NAME.fullmatch(n)):
            return None
        made.retired.add(n)
    if got.get("partial") is True:  # (kept from a look that couldn't see everything: looked at again, and what
        old = None                  # The Crate did itself since kept with it)
        if got.get("old") is not None:
            old = inodes(got["old"]) if isinstance(got["old"], list) else None
            if old is None:
                return None
        again = _seeded(links_root, old)
        again.entries.update(made.entries)
        again.retired |= made.retired
        return again
    return made


def _inventory(base):
    """Everything under base but its folders (a link to a folder is the link it is), each (path, stat), how many
    names each file has there ({(disk, inode): n}), and base's own folders ({name: stat}), from one single look.
    None when any of it can't be looked at: how many names a file has there is then unknown, so nothing there is
    ever taken as The Crate's."""
    seen, here, tops, bad = [], {}, {}, []
    for r, dirs, fs in os.walk(base, onerror=bad.append):
        for fn in fs + dirs:
            p = os.path.join(r, fn)
            try:
                st = os.lstat(p)
            except OSError:
                return None
            if stat.S_ISDIR(st.st_mode):
                if fn in fs:
                    return None  # (a folder now where the look saw a file: the look never went in it)
                if r == base:
                    tops[fn] = st
                continue
            seen.append((p, st))
            if stat.S_ISREG(st.st_mode):
                here[(st.st_dev, st.st_ino)] = here.get((st.st_dev, st.st_ino), 0) + 1
    return None if bad else (seen, here, tops)


def _outside(p, st, here):
    """The file at p is still the one the look saw, with a name outside the share folder now too (looked at again
    just before it is taken: a name removed meanwhile is never taken for one still there). None: it couldn't be
    looked at again (unknown: the look is tried again, never taken as "not ours" for good)."""
    try:
        now = os.lstat(p)
    except OSError:
        return None
    return (stat.S_ISREG(now.st_mode) and (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino)
            and min(st.st_nlink, now.st_nlink) > here[(st.st_dev, st.st_ino)])


def _seeded(links_root, old=None):
    """MADE made again from the share folder itself (none kept: an earlier version of The Crate noted nothing; or
    the version before's [disk, inode] list, which ours() checks): every hard link there whose file has a name
    outside the share folder too, and so outside every folder about to be tidied (removing all of its names
    there loses nothing), then the folders moved aside (_adopt()). A song with every name in there is someone's
    only copy: never one of ours. Nothing is taken when any of it can't be looked at (_inventory()), and that
    record is kept only as what The Crate did itself since (partial: _made_save()): the next look tries again."""
    made = _Made(links_root)
    made.old = old
    ours = (lambda st: True) if old is None else (lambda st: (st.st_dev, st.st_ino) in old)
    got = _inventory(links_root)
    if got is None:
        if links_root not in _UNSEEN:  # (tried again every look: said once, and once when it can be looked at)
            _UNSEEN.add(links_root)
            print("slskshare: the share folder couldn't be looked at whole: nothing in it taken as The Crate's",
                  file=sys.stderr)
        made.partial = True
        return made
    if links_root in _UNSEEN:
        _UNSEEN.discard(links_root)
        print("slskshare: the share folder can be looked at whole again", file=sys.stderr)
    seen, here, tops = got
    for p, st in seen:
        if stat.S_ISREG(st.st_mode) and ours(st):
            out = _outside(p, st, here)
            if out is None:
                made.partial = True
            elif out:
                made.add(p, st)
    return _adopt(made, seen, here, tops)


def _adopt(made, seen, here, tops):
    """A record made again (_seeded()) knows of no folder moved aside: each one of that exact name (RETIRED_NAME)
    beside the share that holds nothing but links (each a symbolic link, or a file with a name outside the whole
    share folder too, so removing all of its names there, in every folder tidied, loses nothing) is taken as The
    Crate's, its files with it, and tidied. Any other is left as it is (never shared, never removed: it may hold
    someone's only copy). seen, here, tops: the one look at it all (_inventory()): a folder or file it didn't see
    is never taken."""
    inside = {}
    for q, st in seen:
        inside.setdefault(made.rel(q).split(os.sep)[0], []).append((q, st))
    for n, was in tops.items():
        p = os.path.join(made.base, n)
        try:
            now = os.lstat(p)
        except OSError:
            made.partial = RETIRED_NAME.fullmatch(n) is not None or made.partial  # (tried again next look)
            continue
        if (not RETIRED_NAME.fullmatch(n) or (now.st_dev, now.st_ino) != (was.st_dev, was.st_ino)
                or not _own_dir(p)):
            continue
        files = [(q, st) for q, st in inside.get(n, ()) if not stat.S_ISLNK(st.st_mode)]
        if any(not (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()) for q, st in files):
            continue
        outs = [_outside(q, st, here) for q, st in files]
        if None in outs:
            made.partial = True  # (couldn't be looked at again: tried again next look)
            continue
        if not all(outs):
            continue  # (a song with every name in the share folder: maybe its only copy, never removed)
        made.retired.add(n)
        for q, st in files:
            made.add(q, st)
    return made


def _made(links_root):
    got = _made_load(links_root)
    return got if got is not None else _seeded(links_root)


def _made_save(links_root, made):
    """MADE kept to what is still in the share folder, each entry still that file under that name (an inode used
    again later is never taken for one of ours), and the folders moved aside that are still there. One made again
    from a look that couldn't see everything (partial) keeps only that (what The Crate did itself since), marked
    so that the next look tries again (_made_read())."""
    keep = set()
    for (_, d, i), rel in made.entries.items():
        try:
            st = os.lstat(os.path.join(made.base, rel))
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(st.st_mode) and (st.st_dev, st.st_ino) == (d, i):
            keep.add((rel, d, i))
    retired = {n for n in made.retired if _own_dir(os.path.join(made.base, n))}
    try:
        got = {"links": sorted([r, d, i] for r, d, i in keep), "retired": sorted(retired)}
        if made.partial:
            got["partial"] = True
            if made.old is not None:
                got["old"] = sorted([d, i] for d, i in made.old)
        _dump(_made_path(links_root), got)
    except OSError:
        pass


def _trash_dir():
    return os.path.expanduser("~/.Trash")


def _put_away(p, aside, box, made):
    """A song links() didn't make, out of the share: to the Trash (_to_trash()); when that can't be done (the Trash
    can't be reached: macOS privacy, a full disk), moved into a folder beside the share that is never shared
    (RETIRED, in aside: `box` keeps the one made for this pass), so sharing goes on and it is still never
    removed. One already in such a folder stays there (it isn't shared): the Trash's error is raised. Where it
    went."""
    try:
        return _to_trash(p)
    except OSError as e:
        why = e
    first = os.path.relpath(p, aside).split(os.sep)[0]
    if RETIRED_NAME.fullmatch(first):
        raise why  # (left where it is: _clear() logs it once)
    if not box:
        d = os.path.join(aside, RETIRED + secrets.token_hex(4))
        os.mkdir(d, 0o700)
        made.retired.add(os.path.basename(d))
        box.append(d)
    name, ext = os.path.splitext(os.path.basename(p))
    to = os.path.join(box[0], name + ext)
    while os.path.lexists(to):
        to = os.path.join(box[0], f"{name} ({secrets.token_hex(3)}){ext}")
    try:
        os.rename(p, to)
    except OSError:
        with contextlib.suppress(OSError):
            os.rmdir(box[0])  # (only when empty: never a folder left for every song that can't be moved)
            box.clear()
        raise
    return to


def _to_trash(p):
    """A song found in the share folder that links() didn't make: to the Trash (never removed), under a name of its
    own so nothing there is written over. Where it went."""
    trash = _trash_dir()
    os.makedirs(trash, exist_ok=True)
    name, ext = os.path.splitext(os.path.basename(p))
    now = time.time()
    to = os.path.join(trash, f"{name} (from the Soulseek share {time.strftime('%Y-%m-%d %H%M%S', time.localtime(now))}"
                             f".{int(now * 1000) % 1000:03d}){ext}")
    while os.path.lexists(to):
        to = os.path.join(trash, f"{name} (from the Soulseek share {secrets.token_hex(3)}){ext}")
    # A rename only: never a copy (shutil.move copies when a rename fails, and when the original then can't be
    # removed, a song locked in place would get another copy in the Trash every look). One that can't be renamed
    # (the Trash on another disk, a folder that won't let it go) raises: _put_away() then keeps it beside the share.
    os.rename(p, to)
    return to


RETIRED = "Not shared "  # (+ a random name) a share folder moved aside whole, beside the share: never shared
RETIRED_NAME = re.compile(re.escape(RETIRED) + r"[0-9a-f]{8}")  # (that exact name only: _retire() makes it)


def _exposed(root, keep=lambda rel, st: False):
    """What slskd could still share in root that keep() doesn't keep: a link (to a file or a folder), or a file with
    an audio name, nothing hidden (slskd's filters leave the rest out). A folder that can't be listed, or an entry
    that can't be looked at, is counted too (what it holds is unknown, and slskd may know a song's path in it): only
    one that is gone meanwhile isn't. [path in root]"""
    out = []

    def unseen(e):
        if not isinstance(e, FileNotFoundError):
            out.append(os.path.relpath(e.filename, root) if e.filename else ".")
    for r, dirs, files in os.walk(root, onerror=unseen):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files + dirs:
            if fn.startswith("."):
                continue
            p = os.path.join(r, fn)
            rel = os.path.relpath(p, root)
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                continue
            except OSError:
                out.append(rel)
                continue
            if ((stat.S_ISLNK(st.st_mode) or (not stat.S_ISDIR(st.st_mode)
                                               and re.search(r"\.(?:" + AUDIO + r")$", fn, re.I)))
                    and not keep(rel, st)):
                out.append(rel)
    return out


def _retire(root, made):
    """root moved aside whole (beside it, RETIRED: never shared) and made again empty, when something in it that
    isn't an approved song's link can't be removed (a locked file, someone else's song, a link): slskd shares
    only root, so that thing stops being shared at once, and the approved songs are linked again in the new one.
    Only renamed: nothing in it is changed or removed here. One that can't be moved raises (sharing stops)."""
    to = os.path.join(os.path.dirname(root), RETIRED + secrets.token_hex(4))
    os.rename(root, to)
    made.moved(root, to)
    made.retired.add(os.path.basename(to))
    print(f"slskshare: moved the share folder aside ({os.path.basename(to)}): something in it couldn't be removed",
          file=sys.stderr)
    os.mkdir(root, 0o700)


def _sweep_retired(parent, made, share=None):
    """The folders The Crate moved aside (_retire(), _put_away(): only those MADE names, never one only named like
    them, nor the share itself): what links() made in them removed, each removed once empty (a locked one stays
    until it can go)."""
    for n in sorted(made.retired):
        if not RETIRED_NAME.fullmatch(n):
            continue
        p = os.path.join(parent, n)
        if share is not None and os.path.normpath(p) == os.path.normpath(share):
            continue
        if _own_dir(p):
            _clear(p, made, aside=parent)
            try:
                os.rmdir(p)
            except OSError:
                pass


def _parent(root, rel):
    """The folders of rel made under root one by one, each a real folder of its own (never through a link, which
    would put the link outside the share folder): False when one isn't."""
    p = root
    for part in rel.split(os.sep)[:-1]:
        p = os.path.join(p, part)
        try:
            os.mkdir(p, 0o700)
        except FileExistsError:
            pass
        if not stat.S_ISDIR(os.lstat(p).st_mode):
            return False
    return True


_UNSEEN = set()  # share folders _seeded() couldn't look at whole: logged once, and once when it can
_STUCK = set()  # (disk, inode) of each file _clear() couldn't remove or move: logged once, and once when it goes


def _clear(root, made, keep=lambda rel, st: False, aside=None):
    """Every entry links() made under root removed (_made_here()), but those keep() keeps, and every song it didn't
    make moved to the Trash (_foreign(): never removed); empty folders removed. The walk never follows a link (a
    linked folder is removed as the link it is). One that can't be removed or moved (a locked file) is skipped and
    logged, and the rest go on: one stuck file never stops sharing as a whole. The paths skipped are returned.
    aside: the folder (LINKS) beside the share where a song goes when the Trash can't be reached (_put_away())."""
    stuck, box = [], []
    aside = aside or os.path.dirname(os.path.normpath(root))
    for r, dirs, files in os.walk(root, topdown=False):
        top = os.path.relpath(r, aside).split(os.sep)[0]
        if RETIRED_NAME.fullmatch(top) and top not in made.retired:
            continue  # (a folder only named like one The Crate moved aside: never touched)
        for fn in files + [d for d in dirs if os.path.islink(os.path.join(r, d))]:
            p = os.path.join(r, fn)
            rel = os.path.relpath(p, root)
            try:
                have = os.lstat(p)
            except OSError:
                continue
            key = (have.st_dev, have.st_ino)
            made.seen.add(key)
            if keep(rel, have):
                continue
            said, to = key in _STUCK, None
            try:
                if _made_here(p, rel, have, made) and stat.S_ISREG(have.st_mode) and have.st_nlink <= 1:
                    # a link that is now the song's last copy (its library copy removed for good): to the Trash
                    # whole, never removed; when the Trash can't take it, moved alone into a folder never shared
                    to = _put_away(p, aside, box, made)
                    made.discard(p, have)
                    if box and os.path.dirname(to) == box[0]:
                        with contextlib.suppress(OSError):
                            made.add(to, os.lstat(to))  # (still The Crate's there: said to be a last copy again)
                    why = "was the song's last copy"
                elif _made_here(p, rel, have, made):
                    os.unlink(p)  # only a link The Crate made here: the song stays where it is
                    made.discard(p, have)  # (its inode may be used again: never taken for ours)
                elif _foreign(p, rel, have, made):
                    to = _put_away(p, aside, box, made)  # (never removed: it may be someone's only copy)
                    why = "wasn't put in the share folder by The Crate"
                if to:
                    print(f"slskshare: {rel} {why}: moved to {to}", file=sys.stderr)
                    if box and os.path.dirname(to) == box[0]:
                        _STUCK.add(key)  # (out of the Trash's reach: said once here, tried again every look)
                    else:
                        _STUCK.discard(key)
                elif said and not os.path.lexists(p):
                    _STUCK.discard(key)
                    print(f"slskshare: {rel} is out of the share folder now", file=sys.stderr)
            except FileNotFoundError:
                _STUCK.discard(key)
            except OSError as e:
                stuck.append(rel)
                if not said:  # (tried again every look: logged once)
                    _STUCK.add(key)
                    print(f"slskshare: couldn't remove {rel} from the share folder: {e.strerror or e}",
                          file=sys.stderr)
        for d in dirs:
            if r == aside and RETIRED_NAME.fullmatch(d) and d not in made.retired:
                continue
            try:
                os.rmdir(os.path.join(r, d))  # (only when empty)
            except OSError:
                pass
    return stuck


def links(dir, music, root, make=True):
    """root (The Crate's own folder, LINKS) made to hold a hard link to each approved() song and nothing else: the
    same file, so no room is taken and the song is never changed, and what slskd shares. A song that is no longer
    approved (thrown back, quarantined, changed, gone) loses its link here, so it stops being shared at once, and
    its room is freed when it is thrown away. A song on another disk can't be linked and isn't shared. make=False:
    links only removed, none made (slskd isn't running). The number of songs shared."""
    real_root, real_music = os.path.realpath(root), os.path.realpath(music)
    if (real_root == real_music or real_root.startswith(real_music + os.sep)
            or real_music.startswith(real_root + os.sep)):
        raise ValueError("the share folder must be apart from the music folder")
    if not make and not os.path.lexists(root):  # (nothing to prune: never a scan of the whole library for it)
        return 0
    if not _own_dir(os.path.dirname(root), make) or not _own_dir(root, make):
        raise ValueError("the share folder must be The Crate's own folder, not a link to another")
    want = {rel: st for rel, st in approved(dir, music)}
    links_root = os.path.dirname(root)
    made = _made(links_root)
    folded = {made.fold(rel): st for rel, st in want.items()}

    def keep(rel, have):  # an approved song's own link, still its link (its name as the disk compares it)
        st = folded.get(made.fold(rel))
        return (st is not None and stat.S_ISREG(have.st_mode)
                and (have.st_dev, have.st_ino) == (st.st_dev, st.st_ino))
    made.songs = {(st.st_dev, st.st_ino) for st in want.values()}
    try:
        n = _links(music, root, want, keep, made, make)
        _STUCK.intersection_update(made.seen)  # (a stuck file gone meanwhile is forgotten: said again if it sticks)
    finally:
        _made_save(links_root, made)
    return n


def _links(music, root, want, keep, made, make):
    _sweep_retired(os.path.dirname(root), made, root)
    _clear(root, made, keep, aside=os.path.dirname(root))
    # Anything slskd could still share there that isn't an approved song's own link (one that couldn't be removed):
    # the share folder moved aside whole, so only approved songs are ever shared, and the others go on.
    if _exposed(root, keep):
        _retire(root, made)
    n = 0
    for rel, st in want.items() if make else ():
        dst = os.path.join(root, rel)
        try:
            have = os.lstat(dst)
            if (have.st_dev, have.st_ino) == (st.st_dev, st.st_ino):
                made.add(dst, have)  # (an approved song's own link: ours)
                n += 1
                continue
        except OSError:
            pass
        try:
            if not _parent(root, rel):
                continue
            os.link(os.path.join(os.path.realpath(music), rel), dst, follow_symlinks=False)
            got = os.lstat(dst)
        except OSError:
            continue
        if (got.st_dev, got.st_ino) == (st.st_dev, st.st_ino):
            made.add(dst, got)
            n += 1
        else:  # (replaced in the moment between: never shared unchecked, never removed: not ours)
            _put_away(dst, os.path.dirname(root), [], made)
    return n


def unshare(root):
    """Everything links() made in the share folder removed (sharing turned off): only links, so the songs stay where
    they are and a song thrown away later frees its room. A share folder that is a link, or not this user's, is
    never touched (False)."""
    if not _own_dir(root):
        return False
    made = _made(root)
    try:
        _clear(root, made, aside=root)
        _STUCK.intersection_update(made.seen)
    except OSError:
        pass
    _made_save(root, made)
    return True


def held(dir, dev=None):
    """Bytes on the disk the next look at the share folder frees: none. A link whose song is still in the library
    frees nothing when removed, and one that is a song's last copy goes to the Trash (_clear(): never removed),
    where its room is still taken. Kept for what counts free room (liked.py), so it never counts such room."""
    return 0


def config(music, home, daily=DAILY):
    """slskd's settings (JSON is YAML too). Nothing secret: the sign-in and keys go in its environment."""
    return {
        "headless": True, "remote_configuration": False, "remote_file_management": False,
        "flags": {"no_version_check": True, "no_config_watch": True},
        "directories": {"incomplete": os.path.join(home, "incomplete"), "downloads": os.path.join(home, "downloads")},
        "shares": {"directories": [music], "filters": filters(music), "cache": {"storage_mode": "memory", "retention": 720}},
        # slskd's own daily limit (its MiB, per person: slskd 0.26.2 has no total one) stops anyone taking more
        # than the day's cap even if The Crate's count of uploads hangs.
        "transfers": {"upload": {"slots": SLOTS, "speed_limit": SPEED,
                                 "limits": {"daily": {"megabytes": max(1, int(limit(daily) // 2**20))}}},
                      "download": {"slots": 1}},
        "retention": {"logs": 7},
        "soulseek": {"description": "Shared from The Crate.", "distributed_network": {"disable_children": True}},
    }


def keychain():
    """The saved Soulseek name and password (soulseek.sh reads the same item)."""
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", SERVICE], capture_output=True, text=True,
                           timeout=10)
        m = re.search(r'"acct"<blob>="([^"]*)"', r.stdout)
        if r.returncode or not m:
            return "", ""
        p = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-w"], capture_output=True,
                           text=True, timeout=10)
        user, pw = (m.group(1), p.stdout.rstrip("\n")) if p.returncode == 0 else ("", "")
        return (user, pw) if usable(user, pw) else ("", "")
    except (OSError, subprocess.TimeoutExpired):
        return "", ""


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _is_slskd(pid):
    try:
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                             timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "slskd" in cmd


# What signs in as this name and so writes BUSY: soulseek.sh, soulseek-login.sh, app.py (its sign-in check).
HOLDERS = re.compile(r"(?:^|[/\s])(?:soulseek\.sh|soulseek-login\.sh|app\.py|slskd)(?:\s|$)")


def _ours(pid):
    """pid is one of HOLDERS (or this very process), not another program that got its number after it ended (a
    restart of the Mac): a note it left would keep sharing paused for ever. ps failing is no answer: trusted."""
    if pid == os.getpid():
        return True
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return bool(HOLDERS.search(r.stdout.strip())) if r.returncode in (0, 1) else True


@contextlib.contextmanager
def _busy_lock(dir):
    """Every change to BUSY (a stale note cleared, a note taken, a note given back) happens under one lock shared by
    every process: a stale note is cleared only if it is still the one found stale, never a newer claim."""
    try:
        fd = os.open(os.path.join(dir, BUSY + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:  # (a folder that can't hold it can't hold BUSY either)
        fd = None
    if fd is None:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # (the lock goes with it)


def _read_busy(path):
    """BUSY's text, None when there is none."""
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return None


def busy(dir):
    """soulseek.sh's process id while it searches (it is signed in then), else 0. A note left by one that died
    (or whose number is now another program's) is cleared."""
    path = os.path.join(dir, BUSY)
    try:
        text = _read_busy(path)
        if text is None:
            return 0
        pid = int(text.strip() or 0)
    except (OSError, ValueError):
        return 0
    if pid and _alive(pid) and _ours(pid):
        return pid
    with _busy_lock(dir):
        try:
            if _read_busy(path) == text:  # (still the stale one: one taken meanwhile stays)
                os.remove(path)
        except OSError:
            pass
    return 0


def claim(dir, pid, wait=0):
    """BUSY for `pid` (soulseek.sh, soulseek-login.sh, app.py's sign-in check: each signs in as the same name), unless
    another live one holds it: then this waits up to `wait` seconds for it to end. True once BUSY is `pid`'s. The
    note is written whole before it appears (a link that fails if one is there), so two never both take it."""
    path = os.path.join(dir, BUSY)
    end = _now() + wait
    while True:
        held = busy(dir)
        if held == pid:
            return True
        if not held:
            fd, tmp = tempfile.mkstemp(dir=dir, prefix=BUSY + ".")
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(str(pid))
                with _busy_lock(dir):
                    os.link(tmp, path)
                return True
            except FileExistsError:
                pass  # another took it just now
            finally:
                os.remove(tmp)
        if _now() >= end:
            return False
        time.sleep(0.5)


def unclaim(dir, pid):
    """BUSY removed, only if `pid` holds it (a script never clears another's note)."""
    path = os.path.join(dir, BUSY)
    with _busy_lock(dir):
        try:
            with open(path) as f:
                if int(f.read().strip() or 0) != pid:
                    return
            os.remove(path)
        except (OSError, ValueError):
            pass



SEARCHED = ".soulseek-searched"  # when Soulseek was last searched (soulseek.sh): searches keep WINDOW apart
WINDOW = 220  # Soulseek allows 34 searches every 220 seconds per name


def search_wait(dir):
    """Seconds until Soulseek can be searched again (0: now), as soulseek.sh waits."""
    try:
        with open(os.path.join(dir, SEARCHED)) as f:
            left = int(f.read().strip() or 0) + WINDOW - int(_now())
    except (OSError, ValueError):
        return 0
    return left if 0 < left <= WINDOW else 0


def searched(dir, was=False):
    """SEARCHED now. was: what an earlier last_search() read, put back (a test search that never searched: its
    sign-in failed); None, none was there."""
    path = os.path.join(dir, SEARCHED)
    try:
        if was is None:
            os.remove(path)
            return
        with open(path, "w") as f:
            f.write(was if was is not False else f"{int(_now())}\n")
    except OSError:
        pass


def last_search(dir):
    """SEARCHED's text as it is (None: none), for searched(dir, was)."""
    try:
        with open(os.path.join(dir, SEARCHED)) as f:
            return f.read()
    except OSError:
        return None

def usable(user, pw):
    """A sign-in the settings files can hold as typed: no quote, backslash or line break (sockseek's settings file
    and the Keychain command take it on one line)."""
    return bool(user) and bool(pw) and not any(c in user + pw for c in '"\\\n\r\t')


def pause(dir, pid, wait=30):
    """soulseek.sh and soulseek-login.sh, before they sign in as the same name: BUSY says so (their process id), and
    this waits until slskd has ended (The Crate stops it within seconds; after `wait` seconds it is ended here).
    Sharer.start() writes PIDF before it looks at BUSY, and this writes BUSY before it reads PIDF: whichever comes
    second sees the other, so the two are never signed in at once."""
    if not claim(dir, pid):  # (another holds it: that one stopped sharing already, and this one won't sign in)
        return
    end = _now() + wait
    while True:
        try:
            with open(os.path.join(dir, PIDF)) as f:
                p = int(f.read().strip())
        except (OSError, ValueError):
            return
        if not _alive(p):
            return
        if _now() >= end:
            if _is_slskd(p):
                Sharer._end(p)
                try:  # (its id kept no more: Sharer.taken() knows it didn't end by itself)
                    os.remove(os.path.join(dir, PIDF))
                except OSError:
                    pass
            return
        time.sleep(0.5)


def _ps():
    """Every running program's command line."""
    try:
        return subprocess.run(["ps", "-axww", "-o", "args="], capture_output=True, text=True, timeout=5).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return []


class Open:
    """Whether The Crate is open: its menu-bar app runs (TheCrate.app, without a job: app.py and the syncs run as
    its jobs, launchd keeps app.py running all the time), or one of its pages said so in the last WINDOW seconds
    (alive.js: on opening, every minute, and "gone" as it closes). Quitting the menu-bar app closes The Crate:
    pages already open don't count again until one is opened or reloaded."""
    WINDOW = 10 * 60

    def __init__(self, app=None):
        self.exe = None
        if app:  # (CRATE_APP: the app's own path; none for a copy installed with install.sh)
            try:
                import plistlib
                with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
                    name = plistlib.load(f).get("CFBundleExecutable")
                self.exe = os.path.join(app, "Contents", "MacOS", name) if name else None
            except Exception:  # (a damaged Info.plist: the pages alone say it's open)
                self.exe = None
        self.pages = {}  # page id -> [first said, last said]
        self.quit_at = 0.0
        self.menu_was = False
        self.looked = (0.0, False)
        self.lock = threading.Lock()

    def beat(self, page, gone=False):
        page = str(page)[:64]
        if not page:
            return
        with self.lock:
            now = _now()
            if gone:
                self.pages.pop(page, None)
            else:
                self.pages.setdefault(page, [now, now])[1] = now
            self.pages = {k: v for k, v in self.pages.items() if now - v[1] < self.WINDOW}

    def menu(self):
        """The menu-bar app is running (looked at every 5 seconds at most)."""
        if not self.exe:
            return False
        at, was = self.looked
        if _now() - at < 5:
            return was
        got = any(l == self.exe or l.startswith(self.exe + " -") for l in _ps())
        self.looked = (_now(), got)
        return got

    def __call__(self):
        m = self.menu()
        with self.lock:
            now = _now()
            if self.menu_was and not m:
                self.quit_at = now
            self.menu_was = m
            return m or any(now - last < self.WINDOW and first > self.quit_at
                            for first, last in self.pages.values())


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Sharer:
    """slskd while The Crate is open. want() says if sharing is wanted now (the page's setting, its notice seen, The
    Crate open: app.py); install() gets slskd when it is missing (never while holding the lock: it can take
    minutes). run() is the loop (a daemon thread); stop() ends it all."""

    def __init__(self, dir, music, want, install=lambda: None, binary=None, server=None, tick=TICK, daily=DAILY,
                 on=None):
        self.dir, self.music, self.want, self.install = dir, music, want, install
        self.on = on or want  # sharing turned on (the page's setting): off, the share folder is emptied
        self.binary = binary or SLSKD
        self.server = server  # (address, port) of a test server, else Soulseek's own
        self.tick, self.daily = tick, daily
        self.home = os.path.join(dir, HOME)
        self.proc = self.watcher = None
        self.key = self.port = None
        self.started = 0.0
        self.not_before = 0.0  # no start before this (the backoff)
        self.fails = self.ends = 0  # tries in a row that came to nothing; the last ones that were slskd ending by itself
        self.refused = None  # the sign-in Soulseek turned down (who()): not tried again until it changes
        self.who_now = None
        self.logpos = 0
        self.tail = ""  # slskd's last words since it started (what a sign-in that failed said)
        self.out_since = 0.0  # when it was last seen signed out
        self.held = 0  # app.py's own sign-in check is running: one sign-in per name
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.state = {"state": "off"}
        self.installed_at = 0.0
        self.need_install = False
        self.counted = 0.0  # when today's uploads were last counted
        self.good = 0.0  # _mono() when they were last counted with an answer (or slskd started): charge() counts from it
        self.unknown = 0.0  # since when they couldn't be (0: they could)
        self.api_down = 0.0  # since when slskd itself hasn't answered (0: it has)
        self.share = os.path.join(dir, LINKS, os.path.basename(os.path.normpath(music)) or "Music")
        self.linked = None  # safety-ok.tsv as links() last saw it ("off": the share folder emptied)
        self.pruned = 0.0  # when the share folder was last looked at
        st = _load(os.path.join(dir, STATE), {})
        last = st.get("shared")  # the counts slskd last shared (counts())
        self.shared = last if isinstance(last, list) and len(last) == 2 else None
        # The waits, as an earlier run of The Crate left them (launchd starts it again at once when it ends).
        w = st.get("wait") if isinstance(st.get("wait"), dict) else {}
        num = lambda k: w.get(k) if isinstance(w.get(k), (int, float)) else 0
        self.salt = w.get("salt") if isinstance(w.get("salt"), str) and len(w.get("salt")) == 32 else secrets.token_hex(16)
        self.refused = w.get("refused") if isinstance(w.get("refused"), str) else None
        self.fails, self.ends = int(num("fails")), int(num("ends"))
        self.not_before = max(num("notBefore"), num("started") + GAP) if num("started") <= _now() else _now() + GAP
        self.started = num("started")
        if self.not_before > _now() + 2 * 3600:  # (a clock that went back: never a wait longer than any real one)
            self.not_before = _now() + GAP

    # -- what the page sees
    def _set(self, state, **kw):
        self.state = {"state": state, "at": int(_now()), **kw}
        if "files" in kw:  # (none shared: no counts kept for soulseek.sh to tell the server)
            self.shared = [kw["files"], kw.get("folders", 0)] if kw["files"] else None
        self._save()

    def _save(self):
        st = dict(self.state)
        if self.shared:
            st["shared"] = self.shared
        st["wait"] = {"notBefore": self.not_before, "fails": self.fails, "ends": self.ends, "refused": self.refused,
                      "started": self.started, "salt": self.salt}
        try:
            _dump(os.path.join(self.dir, STATE), st)
        except OSError:
            pass

    def who(self, user, pw):
        """The sign-in, as something kept on disk that gives nothing away (a slow salted hash)."""
        return hashlib.pbkdf2_hmac("sha256", (user + "\0" + pw).encode(), self.salt.encode(), 100_000).hex()

    # -- start and stop
    def clear_stale(self):
        """A slskd an earlier run of The Crate left (it was killed before its watcher ran) is ended: by app.py's
        main() once the port is its own (so never from a test or a second copy that only imported it), even if The
        Crate stays closed, and before each start."""
        try:
            with open(os.path.join(self.dir, PIDF)) as f:
                pid = int(f.read().strip())
        except (OSError, ValueError):
            return
        if _alive(pid) and _is_slskd(pid):
            self._end(pid)
            if self.ends:  # (stopped on purpose, not ending by itself: _failed(); the wait it had stays)
                self.ends = 0
                self._save()
        try:
            os.remove(os.path.join(self.dir, PIDF))
        except OSError:
            pass

    @staticmethod
    def _end(pid, wait=10):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        t = _now() + wait
        while _now() < t and _alive(pid):
            time.sleep(0.2)
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def start(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return True
            if not os.access(self.binary, os.X_OK) or not managed(self.binary, self.dir):
                if _now() - self.installed_at > 3600:  # (soulseek-share.sh: pinned, checksum checked)
                    self.installed_at = _now()
                    self.need_install = True  # run() gets it, outside the lock
                self._set("missing")
                return False
            music = os.path.realpath(self.music)
            if not os.path.isdir(music) or music.startswith("/Volumes/"):  # the music folder on this Mac, never a USB
                self._set("off")
                return False
            user, pw = keychain()
            if not user or not pw:
                self._set("off")
                return False
            who = self.who(user, pw)
            if who == self.refused:
                self._set("refused")
                return False
            self.refused = None
            self.who_now = who
            self.clear_stale()
            os.makedirs(self.home, mode=0o700, exist_ok=True)
            os.chmod(self.home, 0o700)
            conf = os.path.join(self.home, "slskd.yml")
            self._link(music)
            _dump(conf, config(self.share, self.home, self.daily))
            self.key, self.port = secrets.token_hex(24), _free_port()
            env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"),
                   "SLSKD_APP_DIR": self.home, "SLSKD_CONFIG": conf, "SLSKD_HEADLESS": "true",
                   "SLSKD_NO_VERSION_CHECK": "true", "SLSKD_NO_LOGO": "true",
                   "SLSKD_HTTP_IP_ADDRESS": "127.0.0.1", "SLSKD_HTTP_PORT": str(self.port), "SLSKD_NO_HTTPS": "true",
                   "SLSKD_API_KEY": self.key,  # only The Crate knows it; the web page's own sign-in is random too
                   "SLSKD_USERNAME": secrets.token_hex(8), "SLSKD_PASSWORD": secrets.token_hex(24),
                   "SLSKD_JWT_KEY": secrets.token_hex(32),
                   "SLSKD_SLSK_USERNAME": user, "SLSKD_SLSK_PASSWORD": pw}  # (environment: never on a command line)
            if os.environ.get("TMPDIR"):
                env["TMPDIR"] = os.environ["TMPDIR"]
            if self.server:
                env.update(SLSKD_SLSK_ADDRESS=self.server[0], SLSKD_SLSK_PORT=str(self.server[1]),
                           SLSKD_SLSK_LISTEN_PORT=str(_free_port()))
            log = open(os.path.join(self.home, "slskd.out"), "w")
            self.logpos, self.tail, self.out_since = 0, "", _now()
            try:
                self.proc = subprocess.Popen([self.binary], cwd=os.path.dirname(os.path.realpath(self.binary)),
                                             env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            except OSError:
                log.close()
                self._set("missing")
                return False
            log.close()
            self.good = _mono()  # (nothing went out before it started)
            try:  # until it is watched, a slskd whose process id couldn't be kept or whose watcher couldn't start is ended
                self._watch()
            except BaseException:
                self.stop("error")
                raise
            if busy(self.dir):  # soulseek.sh began meanwhile (pause(): it waits for this one to end)
                self.stop("paused")
                return False
            self.started = _now()
            self.not_before = self.started + GAP
            self._set("starting")
            return True

    def _watch(self):
        with open(os.path.join(self.dir, PIDF), "w") as f:
            f.write(str(self.proc.pid))
        # The watcher ends slskd within seconds if The Crate itself is killed (no chance to stop it then).
        self.watcher = subprocess.Popen(
            ["/bin/sh", "-c", 'while kill -0 "$1" 2>/dev/null && kill -0 "$2" 2>/dev/null; do sleep 2; done; '
             'kill -TERM "$2" 2>/dev/null', "crate-share-watch", str(os.getpid()), str(self.proc.pid)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def _link(self, music, make=True):
        """links() for the share, noted so _tidy() does it again when the safety check's list changes."""
        try:
            st = os.stat(os.path.join(self.dir, "safety-ok.tsv"))
            self.linked = (st.st_mtime_ns, st.st_size)
        except OSError:
            self.linked = (0, 0)
        self.pruned = _now()
        return links(self.dir, music, self.share, make)

    def stop(self, state="off", **kw):
        with self.lock:
            if self.running() or self.taken():  # (seen first: a search can end it while its uploads are counted, below)
                self.ends = 0  # (stopped on purpose, not ending by itself: _failed())
            if self.proc:  # its last uploads counted (or charged) before it ends
                try:
                    got = self.count_uploads() if self.proc.poll() is None else None
                except Exception:
                    got = None
                if got is None:
                    self.charge()
            p, self.proc = self.proc, None
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(STOP_WAIT - 5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(5)
            w, self.watcher = self.watcher, None
            if w and w.poll() is None:
                w.terminate()
                try:
                    w.wait(5)
                except subprocess.TimeoutExpired:
                    pass
            try:
                os.remove(os.path.join(self.dir, PIDF))
            except OSError:
                pass
            self._set(state, **kw)

    def running(self):
        return bool(self.proc and self.proc.poll() is None)

    def taken(self):
        """pause() ended it for a search, this loop not having stopped it in time (only stop() and pause() drop PIDF)."""
        return self.proc is not None and not self.running() and not os.path.exists(os.path.join(self.dir, PIDF))

    # -- watching it
    def api(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v0/{path}", headers={"X-API-Key": self.key})
        with urllib.request.urlopen(req, timeout=API_WAIT) as r:
            return json.loads(r.read() or b"null")

    def _new_log(self):
        try:
            with open(os.path.join(self.home, "slskd.out"), errors="replace") as f:
                f.seek(self.logpos)
                text = f.read()
                self.logpos = f.tell()
            return text
        except OSError:
            return ""

    def _uploads_unknown(self):
        """Today's uploads couldn't be counted: sharing pauses after a minute of that, and tries again later. What
        could have gone out meanwhile is charged to today (stop(): charge()), so outages one after another never
        add up past the daily cap unseen."""
        self.unknown = self.unknown or _now()
        if _now() - self.unknown < 60 and not self._overdue():
            return False
        self.unknown = 0.0
        self._backoff(15 * 60)
        self.stop("waiting", until=int(self.not_before))
        return True

    def _overdue(self):
        """Uploads not counted for UNCOUNTED (awake time) since the last count answered: slskd is stopped now, however
        the outages came (one long one, or the API answering now and then in between)."""
        return bool(self.good) and _mono() - self.good >= UNCOUNTED

    def charge(self):
        """slskd's uploads since the last count it answered can't be known: the most that could have gone out at
        SPEED since then, and until it has ended (STOP_WAIT), is added to today's (SENT). Over, never under: the
        daily cap holds whatever slskd did meanwhile. Awake time only (_mono(): a Mac asleep uploads nothing), and
        never more than WORST: slskd is always stopped within WORST of its last count (an outage, a hung API)."""
        if not self.good:
            return
        n = int(SPEED * 1024 * min(max(0.0, _mono() - self.good) + STOP_WAIT, WORST))
        path, day = os.path.join(self.dir, SENT), _day()
        got = _load(path, {})
        today = got.get("today", 0) if got.get("day") == day and isinstance(got.get("today"), int) else 0
        ids = got.get("ids") if isinstance(got.get("ids"), dict) else {}
        try:
            _dump(path, {"day": day, "today": today + n, "ids": ids})
        except OSError:
            pass
        self.good = _mono()

    def _failed(self, ended=False):
        """One more try that came to nothing: the next waits longer. ended: slskd ended by itself."""
        self.fails, self.ends = self.fails + 1, self.ends + 1 if ended else 0
        self._backoff(min(60 * 2 ** self.fails, 3600))

    def _ending(self):
        """What the page says once slskd ended by itself: again and again is a problem, not a short wait."""
        return "error" if self.ends >= KEEPS_FAILING else "waiting"

    def _backoff(self, wait):
        self.not_before = max(self.not_before, _now() + max(wait, GAP))

    def check(self):
        """One look at a running slskd: signed in and sharing, or a refusal (stopped, and waits)."""
        text = self._new_log()
        self.tail = (self.tail + text)[-20000:]
        text = auth_text(text)  # (an upload's file name says nothing about the sign-in)
        if refused(text):
            self.refused, self.ends = self.who_now, 0
            note(self.dir, {"login": "refused"}, "share")
            return self.stop("refused")
        if KICK.search(text):
            note(self.dir, {"login": "kicked"}, "share")
            self.ends = 0  # (Soulseek ended it, not slskd itself: _failed())
            self._backoff(KICKED)
            return self.stop("kicked", until=int(self.not_before))
        try:
            srv = self.api("server")
        except (OSError, ValueError):
            srv = None
        if not isinstance(srv, dict):
            # slskd itself didn't answer (not Soulseek): never counted against the account. A minute or two of
            # that and it is stopped and started again later, like one that ended by itself.
            self.api_down, self.out_since = self.api_down or _now(), 0.0
            if _now() - self.api_down > NO_ANSWER or self._overdue():
                self.api_down = 0.0
                self._failed()
                return self.stop("waiting", until=int(self.not_before))
            return None
        self.api_down = 0.0
        if srv.get("isLoggedIn"):
            self.out_since = 0.0
            self.ends = 0  # (it ran and signed in, whatever stops it from here on: _failed())
            # Counted every COUNT_EVERY, and at every turn once the deadline has come (a count that fails then stops
            # slskd: _uploads_unknown()), never only at the next scheduled count.
            if _now() - self.counted >= COUNT_EVERY or self._overdue():
                self.counted = _now()
                sent = self.count_uploads()
                if sent is None:
                    if self._uploads_unknown():
                        return None
                else:
                    self.unknown = 0.0
                if sent is not None and sent >= limit(self.daily):
                    return self.stop("capped", until=int(_tomorrow()))
            if self.state.get("state") != "sharing" or _now() - self.state.get("at", 0) > 60:
                try:
                    shares = self.api("shares")
                except (OSError, ValueError):
                    shares = None
                local = shares.get("local") if isinstance(shares, dict) else None
                if isinstance(local, list):
                    counts_now = {"files": sum(s.get("files", 0) or 0 for s in local if isinstance(s, dict)),
                                  "folders": sum(s.get("directories", 0) or 0 for s in local if isinstance(s, dict))}
                else:  # (no answer: not known, so the last counts stay, never a share of none)
                    counts_now = {"files": self.shared[0], "folders": self.shared[1]} if self.shared else {}
                if self.state.get("state") != "sharing":
                    self.fails = 0
                    note(self.dir, {"login": "ok"}, "share")
                self._set("sharing", **counts_now)
            return
        # Signed out. slskd tries again by itself (waiting longer each time, up to 5 minutes); not signed in after
        # NO_ANSWER, it is stopped and this waits 2, 4, 8... minutes. A server that never answers the sign-in though
        # it can be reached is what a blocked account sees; no internet, or a server out of reach, is "offline".
        if not self.out_since:
            self.out_since = _now()
            self._set("starting")
        if _now() - self.out_since > NO_ANSWER:
            off = OFFLINE.search(self.tail) or not reachable(self.server or SERVER)
            note(self.dir, {"login": "offline" if off else "noanswer"}, "share")
            self._failed()
            return self.stop("offline" if off else "waiting", until=int(self.not_before))
        if self._overdue():  # (the uploads' deadline, not the sign-in's: nothing noted against the account)
            self._failed()
            return self.stop("waiting", until=int(self.not_before))

    def _tidy(self):
        """The share folder, at every turn whether slskd runs or not: emptied when sharing is turned off (or the
        music folder is gone or on a USB); else, when the safety check's list changed (a song added, thrown back
        or quarantined) and every PRUNE_EVERY, it follows the list and the music folder (a song thrown away loses
        its link, so its room is freed). Links are made only while slskd runs."""
        music = os.path.realpath(self.music)
        if not self.on() or not os.path.isdir(music) or music.startswith("/Volumes/"):
            if self.linked != "off":
                unshare(os.path.join(self.dir, LINKS))
                self.linked = "off"
                if self.shared:  # (soulseek.sh no longer tells the server you share them)
                    self.shared = None
                    self._save()
            return
        try:
            st = os.stat(os.path.join(self.dir, "safety-ok.tsv"))
            now = (st.st_mtime_ns, st.st_size)
        except OSError:
            now = (0, 0)
        if now != self.linked or _now() - self.pruned >= PRUNE_EVERY:
            self._link(music, make=self.running())

    def count_uploads(self):
        """Bytes uploaded today (SENT, kept across restarts), with what slskd says it sent since the last look. Each
        upload counts once, by its id, however often it is listed again (also after midnight). None: slskd didn't
        say (no answer, or not its list), so today's uploads aren't known."""
        path, day = os.path.join(self.dir, SENT), _day()
        got = _load(path, {})
        ids = got.get("ids") if isinstance(got.get("ids"), dict) else {}
        today = got.get("today", 0) if got.get("day") == day and isinstance(got.get("today"), int) else 0
        try:
            users = self.api("transfers/uploads")
        except (OSError, ValueError):
            users = None
        if not isinstance(users, list):
            return None
        for u in users:
            for d in (u.get("directories") or []) if isinstance(u, dict) else []:
                for f in (d.get("files") or []) if isinstance(d, dict) else []:
                    if not isinstance(f, dict) or not isinstance(f.get("id"), str):
                        continue
                    n = f.get("bytesTransferred")
                    n = int(n) if isinstance(n, (int, float)) and n > 0 else 0
                    was = ids.get(f["id"], [0, day])
                    was = was if isinstance(was, list) and len(was) == 2 and isinstance(was[0], int) else [0, day]
                    today += max(0, n - was[0])
                    ids[f["id"]] = [max(n, was[0]), day]
        # ids not listed for 3 days are forgotten (slskd forgot them too)
        old = _day(_now() - 3 * 86400)
        ids = {k: v for k, v in ids.items() if isinstance(v, list) and len(v) == 2 and str(v[1]) >= old}
        try:
            _dump(path, {"day": day, "today": today, "ids": ids})
        except OSError:
            pass
        self.good = _mono()
        return today

    def step(self):
        """One turn of the loop, and the share folder tidied after it (_tidy())."""
        with self.lock:
            try:
                return self._step()
            finally:
                self._tidy()

    def _step(self):
        with self.lock:
            pause = busy(self.dir) or self.held
            if self.taken():
                self.ends = 0  # (stopped on purpose, not ending by itself: _failed())
                self.stop("paused")
                self.not_before = max(self.not_before, _now() + 10)
            if self.want() and not pause and sent_today(self.dir) >= limit(self.daily):
                if self.running():
                    self.stop("capped", until=int(_tomorrow()))
                elif self.state.get("state") != "capped":
                    self._set("capped", until=int(_tomorrow()))
                return
            if not self.want() or pause:
                if self.running():
                    self.stop("paused" if pause else "off")
                    self.not_before = max(self.not_before, _now() + 10)
                elif self.state.get("state") not in ("paused" if pause else "off", "refused"):
                    self._set("paused" if pause else "off")
                return
            if self.running():
                return self.check()
            if self.proc is not None:  # it ended by itself
                self._failed(ended=True)
                return self.stop(self._ending(), until=int(self.not_before))
            if _now() >= self.not_before:
                self.not_before = _now() + GAP  # (whatever start() finds: no sign-in, no slskd, a refused one)
                self.start()
                if self.ends and self.proc is None:  # slskd never ran (no sign-in saved, no music folder): what start()
                    self.ends = 0  # said stays, and the endings before it aren't in a row with the next
                    self._save()
            elif self.ends and self.state.get("state") in ("paused", "off"):
                # a search (or sharing switched off) came while it waited to try again: what it waits for is said again
                self._set(self._ending(), until=int(self.not_before))

    def run(self):
        while not self.done.is_set():
            try:
                self.step()
                if self.need_install:  # (outside the lock: the page's sign-in check waits on it)
                    self.need_install = False
                    self.install()
            except Exception as e:  # never lets the page's thread die; said in the state instead
                # slskd is stopped first: a turn that failed midway (a link that should have gone and couldn't) must
                # never leave it sharing unwatched. The backoff then holds the next start.
                self.ends = 0  # (not slskd ending by itself: _failed())
                self._backoff(300)
                try:
                    self.stop("error", problem=repr(e)[:200])
                except Exception:
                    try:
                        self._set("error", problem=repr(e)[:200])
                    except Exception:
                        pass
            self.done.wait(self.tick)
        self.stop("off")

    def hold(self):
        """app.py's sign-in check (one test search, signed in as the name being saved): sharing stops first."""
        with self.lock:
            self.held += 1
            if self.running():
                self.stop("paused")

    def release(self, changed=False):
        with self.lock:
            self.held = max(0, self.held - 1)
            if changed:  # a new sign-in: tried again at once, whatever happened to the old one
                self.refused, self.fails, self.ends = None, 0, 0
                self.not_before = _now() + 5
            self._save()


def _day(at=None):
    return time.strftime("%Y-%m-%d", time.localtime(_now() if at is None else at))


def _tomorrow():
    t = time.localtime(_now() + 86400)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 1, 0, 0, -1))


def sent_today(dir):
    got = _load(os.path.join(dir, SENT), {})
    n = got.get("today", 0)
    return n if got.get("day") == _day() and isinstance(n, int) else 0


def counts(dir):
    """What soulseek.sh tells the server you share while slskd is paused for its search (the last counts slskd
    had), else nothing: "files folders". Nothing once the share folder holds no song (sharing turned off)."""
    if not _sharing_any(os.path.join(dir, LINKS)):
        return ""
    got = _load(os.path.join(dir, STATE), {}).get("shared")
    f, d = got if isinstance(got, list) and len(got) == 2 else (0, 0)
    return f"{f} {d}" if isinstance(f, int) and isinstance(d, int) and f > 0 else ""


def _sharing_any(root):
    """The share folder holds at least one song (stops at the first)."""
    if not _own_dir(root):
        return False
    for r, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (r == root and RETIRED_NAME.fullmatch(d))]
        if any(not f.startswith(".") and re.search(r"\.(?:" + AUDIO + r")$", f, re.I) for f in files):
            return True
    return False


def status(dir, on):
    """The page's one line about sharing and the account."""
    st = _load(os.path.join(dir, STATE), {})
    return {"on": bool(on), "state": st.get("state", "off") if on else "off", "files": st.get("files", 0),
            **account(dir)}


if __name__ == "__main__":
    # soulseek.sh: `slskshare.py record <dir> <log>...` after a run; `counts <dir>` before one; `pause <dir> <pid>`
    # before it (and soulseek-login.sh) signs in.
    if len(sys.argv) >= 3 and sys.argv[1] == "record":
        record(sys.argv[2], sys.argv[3:])
    elif len(sys.argv) == 3 and sys.argv[1] == "counts":
        print(counts(sys.argv[2]))
    elif len(sys.argv) in (4, 5) and sys.argv[1] == "claim":  # exit 1: another holds it
        sys.exit(0 if claim(sys.argv[2], int(sys.argv[3]), float(sys.argv[4]) if len(sys.argv) == 5 else 0) else 1)
    elif len(sys.argv) == 4 and sys.argv[1] == "unclaim":
        unclaim(sys.argv[2], int(sys.argv[3]))
    elif len(sys.argv) == 3 and sys.argv[1] == "signedin":  # soulseek-login.sh: an earlier refusal no longer counts
        note(sys.argv[2], {"login": "ok"}, "signin")
    elif len(sys.argv) == 4 and sys.argv[1] == "pause":
        pause(sys.argv[2], int(sys.argv[3]))
    else:
        sys.exit("usage: slskshare.py record <dir> <log>... | counts <dir> | claim <dir> <pid> [wait] | unclaim <dir> <pid> | signedin <dir> | pause <dir> <pid>")
