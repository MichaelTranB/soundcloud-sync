"""The lock files The Crate's runs share (.dj.lock above all: the deck runs' lock), taken one way everywhere.

  again    a process that already holds a lock file and asks for it again (a step inside a step) gets the hold it
           has, never a second open of the file: flock counts each open file apart, even in one process, so a second
           open asking for it exclusive waits on the first one forever. That is what stuck a USB run for 24 hours
           (Dec 16-17): health.py held .dj.lock shared for a write step and usb_dedupe.merge, inside that step, asked
           for it exclusive on a second open; every deck run then queued behind it. Shared asked under exclusive:
           held as it is. Exclusive asked under shared: the same open file is raised to exclusive (only when it can
           be, so the shared hold is never let go meanwhile) and lowered back when that inner step ends.
  bounded  no wait is forever: it tries every fifth of a second for WAIT seconds (5 minutes; CRATE_LOCK_WAIT, in
           seconds, sets it), then the step gives up (Busy) with one plain line in dj.log, and the run goes on.
           CRATE_LOCK_UNTIL (a clock time, in seconds) is one deadline for every wait of the process (usb.sh: a backup
           waits for two locks, and the whole of it is bounded): no wait goes past it. Read once and taken out of the
           environment, so a run this one starts has its own.
  fair     a run waiting for a lock exclusive (the owner's cue Undo, a deck run) is let in before new readers: while it
           waits it leaves <lock>.want (its pid, its id and the time) beside the lock, and a step asking for it
           shared afresh (not one that holds it already on this thread) waits while that note is live, within its
           own bounded wait, so readers that overlap one another never keep a writer out for good (Dec 20: backup.py,
           usb_tidy.py, recognise.py and health steps kept .dj.lock shared in turns; Undo gave up after 5 minutes).
           The writer takes its note back however its wait ends, and only while it is still its own; it writes the
           note afresh every few seconds while it waits, so a note whose process is gone, or not renewed for 30
           seconds (a writer killed outright, its pid since reused, a note it failed to take back), counts for nothing. A raise of this thread's own shared hold leaves a
           note too and never waits on it: only new shared takers do.

  handoff  a deck run that gave up on its wait leaves .dj-handoff (what it was asked to run) beside .dj-again; whoever
           lets go of .dj.lock last starts that run then (follow()), so an edit made while a USB backup or a health
           step held the libraries still reaches the decks, and never a second time when a deck run went round for it.

Per thread: a hold is this thread's own (a step inside a step, on the same thread, gets it again); another thread of
the same process opens the file apart and waits on it like another process, so no thread ever writes under a hold
another thread took for reading. Nothing here is shared between threads but the guarded table of who holds what."""
import contextlib, errno, fcntl, json, os, subprocess, sys, threading, time

WAIT = float(os.environ.get("CRATE_LOCK_WAIT") or 300)
try:
    UNTIL = float(os.environ.pop("CRATE_LOCK_UNTIL", "") or 0)
except ValueError:
    UNTIL = 0.0
TRY = 0.2
LIBRARY = "another run held the library"
HANDOFF, AGAIN = ".dj-handoff", ".dj-again"
WANT, STALE, BEAT = ".want", 30, 3  # a waiting writer's note beside the lock (<lock>.want): renewed every BEAT
# seconds while it waits, live for STALE seconds after its last renewal at most
_held = threading.local()  # .mine, this thread's: real path: {"file": the open file, "ex": held exclusive, "depth": holds open}


def _mine():
    if not hasattr(_held, "mine"):
        _held.mine = {}
    return _held.mine


class Busy(Exception):
    """The lock stayed taken for the whole wait: this step gives up. why: what dj.log was told."""

    def __init__(self, why):
        super().__init__(why)
        self.why = why


def log(dir, text):
    try:
        with open(os.path.join(dir, "dj.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def _take(f, mode, wait, want=""):
    """flock without blocking, again and again until it's had or the wait is over. True when had. want: the writers'
    note beside the lock. Exclusive: leaves it while it waits (after a first try that failed) and takes it back
    however the wait ends. Shared: tries only while no other thread's note is live."""
    end = time.monotonic() + max(0.0, wait)
    writer, me = bool(mode & fcntl.LOCK_EX), None
    try:
        while True:
            if writer or not (want and _ahead(want)):
                try:
                    fcntl.flock(f, mode | fcntl.LOCK_NB)
                    return True
                except OSError as e:
                    if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EINTR):
                        raise
            left = end - time.monotonic()
            if left <= 0:
                return False
            if writer and want:
                me = me or {"pid": os.getpid(), "tid": threading.get_ident(), "id": os.urandom(8).hex()}
                _want(want, me)  # (again on every try: a note another writer took back with it is left anew)
            time.sleep(min(TRY, left))
    finally:
        if me:
            _drop(want, me)


def _note(want):
    """The writer's note at want ({"pid", "tid", "id", "at"}), or None."""
    try:
        with open(want) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


def _live(m):
    """The note's writer is still waiting: its process is there and the note was renewed under STALE seconds ago."""
    try:
        pid, age = int(m["pid"]), time.time() - float(m["at"])
    except (KeyError, TypeError, ValueError):
        return False
    if not -STALE < age < STALE or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _ahead(want):
    """A writer of another thread (or process) waits for this lock: a new shared hold lets it in first."""
    m = _note(want)
    return bool(m and _live(m) and (m.get("pid"), m.get("tid")) != (os.getpid(), threading.get_ident()))


def _want(want, me):
    """Leaves this writer's note, unless another writer's live one is there already; its own is renewed every BEAT
    seconds (a note not renewed for STALE seconds counts for nothing)."""
    m = _note(want)
    if m and _live(m) and (m.get("id") != me["id"] or 0 <= time.time() - float(m["at"]) < BEAT):
        return
    tmp = f"{want}.{me['pid']}.{me['tid']}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(dict(me, at=time.time()), f)
        os.replace(tmp, want)
    except OSError:
        pass  # (a folder it can't write: the wait goes on as before, without the note)


def _drop(want, me):
    """Takes this writer's note back, only while it is still its own."""
    m = _note(want)
    if m and m.get("id") == me["id"]:
        try:
            os.unlink(want)
        except OSError:
            pass


def _gave_up(path, wait, what, by):
    span = f"{round(wait / 60)} minutes" if wait >= 90 else f"{wait:g} seconds"
    why = f"{by} for {span}; it tries again next run"
    if what:
        log(os.path.dirname(os.path.abspath(path)), f"{what} couldn't start: {why}")
    return Busy(why)


def acquire(path, exclusive=False, wait=None, what="", by=LIBRARY):
    """Takes the lock file at path (shared, or exclusive). Returns what release() lets go of. Raises Busy when it
    stayed taken for `wait` seconds (WAIT if None; 0: one try), after logging "<what> couldn't start: ..." to dj.log
    beside the lock (nothing logged when what is empty)."""
    key = os.path.realpath(path)
    wait = WAIT if wait is None else wait
    if UNTIL:
        wait = max(0.0, min(wait, UNTIL - time.time()))  # (one deadline for every wait: CRATE_LOCK_UNTIL)
    mine = _mine()
    have = mine.get(key)
    if have and (have["ex"] or not exclusive):
        have["depth"] += 1
        return key, False
    if have:  # held shared here, asked for exclusive: the same open file is raised
        if not _take(have["file"], fcntl.LOCK_EX, wait, key + WANT):
            raise _gave_up(path, wait, what, by)
        have["ex"] = True
        have["depth"] += 1
        return key, True
    f = open(path, "a")
    try:
        if not _take(f, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH, wait, key + WANT):
            raise _gave_up(path, wait, what, by)
    except BaseException:
        f.close()
        raise
    mine[key] = {"file": f, "ex": exclusive, "depth": 1}
    return key, False


def release(token):
    key, raised = token
    mine = _mine()
    have = mine.get(key)
    if not have:
        return
    have["depth"] -= 1
    if have["depth"] <= 0:
        del mine[key]
        try:
            fcntl.flock(have["file"], fcntl.LOCK_UN)
        finally:
            have["file"].close()
        if os.path.basename(key) == ".dj.lock":
            follow(os.path.dirname(key))
    elif raised:  # back to the shared hold the outer step had (lowering never waits)
        try:
            fcntl.flock(have["file"], fcntl.LOCK_SH | fcntl.LOCK_NB)
            have["ex"] = False
        except OSError:
            pass


PRESS = "CRATE_PRESS"  # (usbroles.PRESS: "1" your press for every USB, one USB's id for it alone, "-" none readable)


def press(*got):
    """Presses put together: one for every USB ("1") beats one for one USB; an id that couldn't be read ("-") never
    replaces one that could. "" when none."""
    got = [str(g) for g in got if g]
    return "1" if "1" in got else next((g for g in got if g != "-"), got[0] if got else "")


def hand_off(dir, src, volumes):
    """A deck run that gave up on its wait: the run it was asked for is left to whoever lets go of .dj.lock last.
    Your press goes with it (CRATE_PRESS, put together with one handed off before): the run that starts later is
    still yours, so it reaches a USB whose Syncs when plugged in is off."""
    note = os.path.join(dir, HANDOFF)
    try:
        with open(note) as f:
            was = json.load(f).get("press", "")
    except (OSError, ValueError, AttributeError):
        was = ""
    tmp = os.path.join(dir, f"{HANDOFF}.{os.getpid()}.tmp")
    with open(tmp, "w") as f:
        json.dump({"src": src, "volumes": volumes, "press": press(os.environ.get(PRESS), was)}, f)
    os.replace(tmp, note)


def follow(dir):
    """Just after .dj.lock was let go: a deck run handed off while it was held starts now, in the background (once:
    the first to take the note runs it). Only while its .dj-again still waits: a deck run that went round since
    did it already."""
    note, mine = os.path.join(dir, HANDOFF), os.path.join(dir, f"{HANDOFF}.{os.getpid()}.{threading.get_ident()}")
    try:
        os.rename(note, mine)  # (the one rename that works takes it: never two runs for one note)
    except OSError:
        return
    try:
        with open(mine) as f:
            job = json.load(f)
        os.remove(mine)
        if os.path.exists(os.path.join(dir, AGAIN)):
            start(dir, str(job["src"]), str(job.get("volumes") or "/Volumes"), str(job.get("press") or ""))
    except (OSError, ValueError, KeyError, TypeError) as e:
        log(dir, f"A deck run handed on couldn't start ({e!r}); the next run does it"[:300])


def start(dir, src, volumes, pressed=""):
    """A deck run of its own, apart from this process (it outlives it). pressed: the press it was handed off with,
    put together with this process's own."""
    env = dict(os.environ, VOLUMES=volumes)
    env.pop(PRESS, None)
    if press(os.environ.get(PRESS), pressed):
        env[PRESS] = press(os.environ.get(PRESS), pressed)
    with open(os.path.join(dir, "dj.log"), "a") as err:
        subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.py"), dir, src],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                         start_new_session=True)


def holding(path):
    """"ex", "sh" or "" for this thread's hold on the lock file at path."""
    have = _mine().get(os.path.realpath(path))
    return "" if not have else "ex" if have["ex"] else "sh"


@contextlib.contextmanager
def held(path, exclusive=False, wait=None, what="", by=LIBRARY):
    """acquire() for a with block: raises Busy at its start when the lock stayed taken."""
    token = acquire(path, exclusive, wait, what, by)
    try:
        yield
    finally:
        release(token)


@contextlib.contextmanager
def step(path, exclusive=False, wait=None, what="", by=LIBRARY):
    """For one step that may simply be left out: yields True with the lock held, False (and holds nothing) when it
    stayed taken for the whole wait."""
    try:
        token = acquire(path, exclusive, wait, what, by)
    except Busy:
        yield False
        return
    try:
        yield True
    finally:
        release(token)
