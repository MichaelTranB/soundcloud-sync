"""The deck runs' lock (.dj.lock) never deadlocks and is never waited on forever (decklock.py). The USB run that hung
for 24 hours (Dec 16-17): health.py held .dj.lock shared for its "same song twice" step and usb_dedupe.merge, inside
it, asked for it exclusive on a second open of the file, so it waited on its own process forever, and every deck
run waiting for the lock queued behind it. Temp folders only; never the real app folder or a USB.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_decklock"""
import fcntl, json, os, shutil, subprocess, sys, tempfile, textwrap, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

try:
    import rekordbox_usb, engine  # noqa: F401  (usb_dedupe.merge's own imports: the analyser's Python)
    import pyrekordbox  # noqa: F401
    HAVE_RB = True
except ImportError:
    HAVE_RB = False

# A health check (its own process): the deck runs' lock held shared for one write step, a deck run's exclusive wait
# queued behind it (the writer process), then the step itself makes a USB song twice one (usb_dedupe.merge), which
# takes the same lock exclusive. Prints what merge said. Uses only what was there before the fix.
HEALTH = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, {here!r})
    import health, usb_dedupe
    usb_dedupe.open_now = lambda: "nothing to write in this test"  # (merge stops right after it has the lock)
    dir, usb = sys.argv[1], sys.argv[2]
    with health.held(dir):
        open(os.path.join(dir, "step"), "w").close()
        end = time.time() + 10
        while not os.path.exists(os.path.join(dir, "waiting")) and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.5)  # (the writer is in its flock by now)
        with health.held(dir):  # (a step inside a step: never waits on itself)
            pass
        print(usb_dedupe.merge(dir, usb, [], lambda *a: "")["why"], flush=True)
""")
# A deck run as it waited before (dj.py: exclusive, blocking): it must get the lock once the check lets go.
WRITER = textwrap.dedent("""
    import fcntl, os, sys
    dir = sys.argv[1]
    with open(os.path.join(dir, ".dj.lock"), "a") as f:
        open(os.path.join(dir, "waiting"), "w").close()
        fcntl.flock(f, fcntl.LOCK_EX)
        print("deck run got the lock", flush=True)
""")


def other(path, mode):
    """Another holder (a second open file: flock counts it apart, as another process): True when it gets mode now."""
    f = open(path, "a")
    try:
        fcntl.flock(f, mode | fcntl.LOCK_NB)
        return True
    except OSError:
        return False
    finally:
        f.close()


class Base(unittest.TestCase):
    def setUp(self):
        import decklock
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.dir = os.path.join(self.t, "app")
        os.makedirs(self.dir)
        self.lock = os.path.join(self.dir, ".dj.lock")
        open(self.lock, "a").close()
        p = mock.patch.object(decklock, "WAIT", 0.4)  # (a stuck holder gives up in under a second here)
        p.start()
        self.addCleanup(p.stop)

    def stuck(self, mode=fcntl.LOCK_EX):
        """A process stuck holding the lock (it never lets go during the test)."""
        f = open(self.lock, "a")
        fcntl.flock(f, mode)
        self.addCleanup(f.close)
        return f

    def said(self):
        try:
            with open(os.path.join(self.dir, "dj.log")) as f:
                return f.read()
        except OSError:
            return ""


@unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
class TheHang(unittest.TestCase):  # (nothing of the fix used here: it fails, by a timeout, on the code before it)
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.dir = os.path.join(self.t, "app")
        os.makedirs(self.dir)

    def test_the_health_check_never_waits_on_itself_with_a_deck_run_queued(self):
        usb = os.path.join(self.t, "Volumes", "Stick")
        os.makedirs(usb)
        env = dict(os.environ, CRATE_LOCK_WAIT="60")
        check = subprocess.Popen([sys.executable, "-c", HEALTH.format(here=HERE), self.dir, usb], cwd=HERE, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        end = time.time() + 30
        while not os.path.exists(os.path.join(self.dir, "step")) and check.poll() is None and time.time() < end:
            time.sleep(0.05)
        writer = subprocess.Popen([sys.executable, "-c", WRITER, self.dir], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        try:
            out, err = check.communicate(timeout=20)
            got, _ = writer.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("deadlock: the health check waited on its own hold of .dj.lock, the deck run behind it")
        finally:
            for p in (check, writer):
                if p.poll() is None:
                    p.kill()
                    p.wait()
        self.assertEqual(check.returncode, 0, err)
        self.assertEqual(out.strip(), "nothing to write in this test")  # (merge ran: it had the lock, no give-up)
        self.assertEqual(got.strip(), "deck run got the lock")


class Again(Base):
    def test_shared_inside_shared_and_inside_exclusive_is_the_same_hold(self):
        import decklock
        with decklock.held(self.lock):
            with decklock.held(self.lock):
                self.assertEqual(decklock.holding(self.lock), "sh")
            self.assertFalse(other(self.lock, fcntl.LOCK_EX))  # (the outer hold stays when the inner one ends)
        self.assertEqual(decklock.holding(self.lock), "")
        with decklock.held(self.lock, exclusive=True):
            with decklock.held(self.lock):
                self.assertEqual(decklock.holding(self.lock), "ex")
            self.assertFalse(other(self.lock, fcntl.LOCK_SH))
        self.assertTrue(other(self.lock, fcntl.LOCK_EX))

    def test_exclusive_inside_shared_raises_the_same_file_and_lowers_it_back(self):
        import decklock
        with decklock.held(self.lock):
            with decklock.held(self.lock, exclusive=True, wait=1):
                self.assertEqual(decklock.holding(self.lock), "ex")
                self.assertFalse(other(self.lock, fcntl.LOCK_SH))
            self.assertEqual(decklock.holding(self.lock), "sh")
            self.assertTrue(other(self.lock, fcntl.LOCK_SH))  # (shared again: a backup may read)
            self.assertFalse(other(self.lock, fcntl.LOCK_EX))
        self.assertTrue(other(self.lock, fcntl.LOCK_EX))

    def test_a_raise_that_cant_be_had_gives_up_and_keeps_the_shared_hold(self):
        import decklock
        reader = open(self.lock, "a")  # (a backup reading: shared)
        fcntl.flock(reader, fcntl.LOCK_SH)
        with decklock.held(self.lock):
            with self.assertRaises(decklock.Busy):
                with decklock.held(self.lock, exclusive=True, wait=0.3, what="A test step"):
                    self.fail("ran without the lock")
            reader.close()
            self.assertEqual(decklock.holding(self.lock), "sh")
            self.assertFalse(other(self.lock, fcntl.LOCK_EX))  # (still held shared by this process)
        self.assertIn("A test step couldn't start: another run held the library for 0.3 seconds; it tries again "
                      "next run", self.said())

    def test_the_health_step_inside_its_own_hold_is_never_left_out(self):
        import health
        busy = []
        with health.held(self.dir, busy=busy) as ok:
            with health.held(self.dir, exclusive=True, busy=busy) as inner:
                self.assertTrue(ok and inner)
        self.assertEqual(busy, [])


class NeverForever(Base):
    def test_a_stuck_run_never_hangs_a_deck_run(self):
        import dj
        self.stuck()
        start = time.time()
        with mock.patch.object(dj, "once", lambda *a: self.fail("wrote without the lock")):
            self.assertIs(dj.run(self.dir, self.t, self.t, wait=True), False)
        self.assertLess(time.time() - start, 5)
        self.assertIn("A deck run couldn't start: another run held the library for 0.4 seconds; it tries again next "
                      "run", self.said())
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".dj-again")))  # (the next run does it)

    def test_a_run_going_still_leaves_at_once_without_wait(self):
        import dj
        self.stuck()
        start = time.time()
        self.assertIsNone(dj.run(self.dir, self.t, self.t))
        self.assertLess(time.time() - start, 0.3)
        self.assertEqual(self.said(), "")

    def test_a_health_step_gives_up_once_and_the_check_goes_on(self):
        import health
        self.stuck()
        busy = []
        with health.held(self.dir, busy=busy) as ok:
            self.assertFalse(ok)
        start = time.time()
        with health.held(self.dir, exclusive=True, busy=busy) as ok:  # (no second wait, no second line)
            self.assertFalse(ok)
        self.assertLess(time.time() - start, 0.2)
        self.assertEqual(self.said().count("The health check's fixes couldn't start: another run held the library"),
                         1)

    @unittest.skipUnless(HAVE_RB, "needs the analyser's Python (pyrekordbox)")
    def test_the_usb_merge_gives_up_plainly(self):
        import usb_dedupe
        self.stuck(fcntl.LOCK_SH)  # (a backup reading the libraries)
        usb = os.path.join(self.t, "Stick")
        os.makedirs(usb)
        got = usb_dedupe.merge(self.dir, usb, [], lambda *a: "")
        self.assertEqual(got["done"], [])
        self.assertIn("another run held the library", got["why"])
        self.assertIn("Making a song twice on the USB one couldn't start", self.said())

    def test_a_backup_gives_up_and_says_why(self):
        import backup
        self.stuck()
        usb = os.path.join(self.t, "Stick")
        os.makedirs(usb)
        fail = []
        self.assertIsNone(backup.run(self.dir, usb, self.t, fail=fail))
        self.assertIn("another run held the library", fail[0])
        self.assertIn("A USB backup couldn't start", self.said())

    def test_cues_back_gives_up_and_says_why(self):
        import dj
        self.stuck()
        self.assertIn("another run held the library", dj.cues_back(self.dir, self.t, self.t))


class Threads(Base):
    def test_another_thread_never_shares_this_threads_hold(self):
        import decklock, threading
        got = []
        with decklock.held(self.lock):  # (a step reading here)
            def writer():
                try:
                    decklock.acquire(self.lock, exclusive=True, wait=0)
                    got.append("wrote under a read hold")
                except decklock.Busy:
                    got.append("waited")
            t = threading.Thread(target=writer)
            t.start()
            t.join()
        self.assertEqual(got, ["waited"])
        self.assertTrue(other(self.lock, fcntl.LOCK_EX))


class Fair(Base):
    """A writer waiting for the lock exclusive is let in before new readers (decklock.py, fair): the owner's cue Undo
    gave up after 5 minutes while a backup, a USB tidy and health steps kept .dj.lock shared in turns (Dec 20)."""

    def note(self, pid, at=None, tid=0):
        with open(self.lock + ".want", "w") as f:
            json.dump({"pid": pid, "tid": tid, "id": "x", "at": time.time() if at is None else at}, f)

    def test_readers_that_overlap_never_keep_a_writer_out(self):
        import decklock, threading
        stop, errors = threading.Event(), []

        def reader(offset):  # (each holds it shared for 0.3 s, then asks again at once: always one holding)
            time.sleep(offset)
            while not stop.is_set():
                try:
                    with decklock.held(self.lock, wait=5):
                        time.sleep(0.3)
                except decklock.Busy as e:
                    errors.append(e.why)
        readers = [threading.Thread(target=reader, args=(i * 0.15,), daemon=True) for i in range(2)]
        for t in readers:
            t.start()
        time.sleep(0.5)
        self.assertFalse(other(self.lock, fcntl.LOCK_EX))  # (the readers keep it between them)
        start = time.time()
        try:
            with decklock.held(self.lock, exclusive=True, wait=4, what="Putting the cues back"):
                self.assertEqual(decklock.holding(self.lock), "ex")
                self.assertFalse(other(self.lock, fcntl.LOCK_SH))
        finally:
            stop.set()
            for t in readers:
                t.join(10)
        self.assertLess(time.time() - start, 2)
        self.assertFalse(os.path.exists(self.lock + ".want"))  # (taken back once it got in)
        self.assertEqual(errors, [])  # (the readers only waited for it, within their own wait)
        self.assertEqual(self.said(), "")

    def test_a_reader_waits_while_a_writer_waits_and_never_forever(self):
        import decklock
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        self.note(sleeper.pid)
        with self.assertRaises(decklock.Busy):
            decklock.acquire(self.lock, wait=0)
        start = time.time()
        with self.assertRaises(decklock.Busy):
            decklock.acquire(self.lock, wait=0.3)
        self.assertLess(time.time() - start, 2)
        self.assertEqual(decklock.holding(self.lock), "")

    def test_a_note_of_a_process_gone_or_too_old_counts_for_nothing(self):
        import decklock
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        for pid, at in ((gone.pid, None), (os.getpid(), time.time() - decklock.STALE - 1), ("junk", None)):
            self.note(pid, at, tid=1)
            with decklock.held(self.lock, wait=0):
                self.assertEqual(decklock.holding(self.lock), "sh")
        with open(self.lock + ".want", "w") as f:
            f.write("not json")
        with decklock.held(self.lock, wait=0):
            pass

    def test_a_waiting_writer_renews_its_note_so_an_orphan_soon_counts_for_nothing(self):
        import decklock
        reader = self.stuck(fcntl.LOCK_SH)
        seen = []
        real = decklock._want

        def spy(want, me):
            real(want, me)
            m = decklock._note(want)
            if m:
                seen.append(m["at"])
        with mock.patch.object(decklock, "BEAT", 0.3), mock.patch.object(decklock, "_want", spy):
            with self.assertRaises(decklock.Busy):
                decklock.acquire(self.lock, exclusive=True, wait=1.2)
        self.assertGreater(len(set(seen)), 1)  # (written afresh while it waited: a pid since reused never holds it)
        self.assertFalse(os.path.exists(self.lock + ".want"))
        self.note(os.getpid(), time.time() - decklock.STALE - 1, tid=1)  # (a live process's note not renewed)
        self.assertFalse(decklock._ahead(self.lock + ".want"))

    def test_a_writer_that_gives_up_takes_its_note_back_and_never_anothers(self):
        import decklock
        reader = self.stuck(fcntl.LOCK_SH)
        with self.assertRaises(decklock.Busy):
            decklock.acquire(self.lock, exclusive=True, wait=0.5)
        self.assertFalse(os.path.exists(self.lock + ".want"))
        reader.close()
        me = {"pid": os.getpid(), "tid": 1, "id": "mine"}
        decklock._want(self.lock + ".want", me)
        decklock._drop(self.lock + ".want", dict(me, id="someone else"))
        self.assertTrue(os.path.exists(self.lock + ".want"))  # (another writer's note is never taken)
        decklock._drop(self.lock + ".want", me)
        self.assertFalse(os.path.exists(self.lock + ".want"))

    def test_a_raise_of_this_threads_own_hold_still_gets_in(self):
        import decklock, threading
        reader = open(self.lock, "a")  # (a backup reading: shared, lets go in a moment)
        fcntl.flock(reader, fcntl.LOCK_SH)
        threading.Timer(0.5, reader.close).start()
        late = []
        with decklock.held(self.lock):
            def newcomer():  # (a new reader while the raise waits: it lets the raise in first)
                time.sleep(0.25)
                try:
                    decklock.release(decklock.acquire(self.lock, wait=0))
                    late.append("read ahead of the writer")
                except decklock.Busy:
                    late.append("waited")
            t = threading.Thread(target=newcomer)
            t.start()
            with decklock.held(self.lock, exclusive=True, wait=3):
                self.assertEqual(decklock.holding(self.lock), "ex")
                with decklock.held(self.lock):  # (shared asked under exclusive: the same hold)
                    self.assertEqual(decklock.holding(self.lock), "ex")
            t.join(5)
            self.assertFalse(os.path.exists(self.lock + ".want"))
            self.assertEqual(decklock.holding(self.lock), "sh")
            self.note(os.getpid(), tid=1)  # (another writer waits now: a step inside a step still never waits)
            with decklock.held(self.lock, wait=0):
                self.assertEqual(decklock.holding(self.lock), "sh")
        self.assertEqual(late, ["waited"])
        self.assertTrue(other(self.lock, fcntl.LOCK_EX))


class HandedOn(Base):
    """A deck run that gave up while a USB backup (or a health step) held the libraries is started when that one
    lets go, and only when no deck run went round for its note meanwhile (it used to sit in .dj-again for nobody)."""

    def hold_in_thread(self, exclusive=False):
        import decklock, threading
        took, let_go, done = threading.Event(), threading.Event(), threading.Event()

        def holder():
            token = decklock.acquire(self.lock, exclusive=exclusive)
            took.set()
            let_go.wait(10)
            if exclusive:  # (a deck run: it goes round for the note)
                if os.path.exists(os.path.join(self.dir, ".dj-again")):
                    os.remove(os.path.join(self.dir, ".dj-again"))
            decklock.release(token)
            done.set()
        threading.Thread(target=holder, daemon=True).start()
        took.wait(10)
        return let_go, done

    def test_a_backup_letting_go_starts_the_deck_run_that_gave_up(self):
        import decklock, dj
        let_go, done = self.hold_in_thread()  # (a backup: shared)
        with mock.patch.object(decklock, "start") as start, \
                mock.patch.object(dj, "once", lambda *a: self.fail("wrote under the backup")):
            self.assertIs(dj.run(self.dir, "/music", "/Vols", wait=True), False)
            self.assertTrue(os.path.exists(os.path.join(self.dir, ".dj-handoff")))
            start.assert_not_called()
            let_go.set()
            done.wait(10)
        start.assert_called_once_with(os.path.realpath(self.dir), "/music", "/Vols", "")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".dj-handoff")))

    def test_a_pressed_run_handed_on_is_still_your_press(self):
        import decklock, dj
        let_go, done = self.hold_in_thread()
        with mock.patch.object(decklock, "start") as start, mock.patch.object(dj, "once", lambda *a: None), \
                mock.patch.dict(os.environ, {"CRATE_PRESS": "STICK-A"}):
            self.assertIs(dj.run(self.dir, "/music", "/Vols", wait=True), False)
            with mock.patch.dict(os.environ, {"CRATE_PRESS": "-"}):  # (a second one, its stick unread: A stays)
                decklock.hand_off(os.path.realpath(self.dir), "/music", "/Vols")
            os.environ.pop("CRATE_PRESS")
            let_go.set()  # (the holder: no press of its own)
            done.wait(10)
        start.assert_called_once_with(os.path.realpath(self.dir), "/music", "/Vols", "STICK-A")
        self.assertEqual(decklock.press("STICK-A", "1"), "1")  # (one for every USB beats one for one)
        self.assertEqual(decklock.press("", ""), "")

    def test_the_start_carries_the_press(self):
        import decklock
        with mock.patch("subprocess.Popen") as popen, mock.patch.dict(os.environ, {"CRATE_PRESS": "STICK-A"}):
            decklock.start(self.dir, "/music", "/Vols", "1")
            self.assertEqual(popen.call_args[1]["env"]["CRATE_PRESS"], "1")
            decklock.start(self.dir, "/music", "/Vols", "")
            self.assertEqual(popen.call_args[1]["env"]["CRATE_PRESS"], "STICK-A")  # (the holder's own, as before)
        os.environ.pop("CRATE_PRESS", None)
        with mock.patch("subprocess.Popen") as popen:
            decklock.start(self.dir, "/music", "/Vols")
            self.assertNotIn("CRATE_PRESS", popen.call_args[1]["env"])

    def test_a_deck_run_that_went_round_for_it_needs_no_second(self):
        import decklock, dj
        let_go, done = self.hold_in_thread(exclusive=True)
        with mock.patch.object(decklock, "start") as start, mock.patch.object(dj, "once", lambda *a: None):
            self.assertIs(dj.run(self.dir, "/music", "/Vols", wait=True), False)
            let_go.set()
            done.wait(10)
        start.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".dj-handoff")))

    def test_one_that_got_the_lock_after_all_runs_and_leaves_no_note(self):
        import decklock, dj
        ran = []
        with mock.patch.object(decklock, "start") as start, mock.patch.object(dj, "once", lambda *a, **k: ran.append(1)), \
                mock.patch.object(decklock, "_take", side_effect=[False, False, True]):
            self.assertIsNone(dj.run(self.dir, "/music", "/Vols", wait=True))
        self.assertEqual(ran, [1])
        start.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".dj-handoff")))

    def test_the_start_is_a_deck_run_of_its_own(self):
        import decklock
        with mock.patch("subprocess.Popen") as popen:
            decklock.start(self.dir, "/music", "/Vols")
        cmd, kw = popen.call_args[0][0], popen.call_args[1]
        self.assertEqual(cmd[1:], [os.path.join(HERE, "dj.py"), self.dir, "/music"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(kw["env"]["VOLUMES"], "/Vols")


class PlugInBackup(Base):
    """At plug-in the backup comes first: one that couldn't start stops the whole copy (exit 75) before anything on
    the USB is changed, so the gig's cues and history are always kept before the libraries are written."""

    def setUp(self):
        super().setUp()
        import backup
        self.usb = os.path.join(self.t, "Stick")
        os.makedirs(self.usb)
        with open(os.path.join(self.dir, backup.SET), "w") as f:
            f.write('{"place": "mac"}')  # (never iCloud Drive from a test)

    def test_the_backup_exits_75_when_the_libraries_stay_held(self):
        self.stuck()
        env = dict(os.environ, CRATE_LOCK_WAIT="0.3")
        r = subprocess.run([sys.executable, os.path.join(HERE, "backup.py"), "run", self.dir, self.usb, self.t],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 75, r.stderr)
        self.assertIn("A USB backup couldn't start", self.said())
        self.assertEqual(os.listdir(self.usb), [])

    def test_without_a_fail_list_busy_is_raised(self):
        import backup, decklock
        self.stuck()
        with self.assertRaises(decklock.Busy):
            backup.run(self.dir, self.usb, self.t)

    def test_an_open_that_fails_lets_go_of_the_backup_lock(self):
        import backup, decklock
        real = decklock.held

        def held(path, *a, **kw):
            if path.endswith(".dj.lock"):
                raise PermissionError("no")
            return real(path, *a, **kw)
        with mock.patch.object(decklock, "held", held), self.assertRaises(PermissionError):
            backup.run(self.dir, self.usb, self.t)
        self.assertTrue(other(os.path.join(self.dir, ".backup.lock"), fcntl.LOCK_EX))

    def test_usb_sh_stops_before_it_changes_anything(self):
        # (usb.sh itself isn't run from a test: it could reach a real drive. Its order is read instead.)
        with open(os.path.join(HERE, "usb.sh")) as f:
            sh = f.read()
        at = sh.index('backup.py" run')
        stop = sh.index("exit 75 ;;", at)
        for later in ('"$DIR/usb_ask.py" check', '"$DIR/place.py" move', '"$DIR/usb_tidy.py"', "rsync -a --ignore",
                      '"$DIR/dj.py" "$DIR" "$SRC" --wait 2>>"$DIR/dj.log"; DJ=$?'):
            self.assertLess(stop, sh.index(later), later)
        # (the one deck run before it: Main's Syncs when plugged in off, the Mac's libraries alone, then it stops)
        gate = sh.index('"$DIR/usbroles.py" auto "$DIR" "$DEST" || {')
        off = sh[gate:sh.index("\n}\n", gate)]
        self.assertEqual(sh[:at].count('"$DIR/dj.py"'), 1)
        self.assertIn('"$DIR/dj.py"', off)
        self.assertTrue(off.rstrip().endswith("exit 0"))
        branch = sh[at:stop]
        self.assertIn("75)", branch)
        self.assertIn("keep it plugged in", branch)
        held = sh[sh.index('if [ -n "$HELD" ]; then'):]
        held = held[:held.index("\n  fi\n")]
        self.assertIn("keep it plugged in", held)
        self.assertNotIn("Glass", held)
        self.assertIn('[ "$DJ" = 75 ]', sh)
        # (the whole wait is an hour at most: each backup's own wait cut to what is left of it, the deadline passed on)
        self.assertIn('CRATE_LOCK_WAIT=$LOCKWAIT CRATE_LOCK_UNTIL=$UNTIL python3 "$DIR/backup.py" run', sh)
        self.assertIn('[ "$(date +%s)" -ge "$UNTIL" ]', branch)
        self.assertIn("CRATE_USB_UNTIL=$UNTIL", branch)
        # (one deadline for both locks the backup waits for, none started once it is over, no retry past it)
        self.assertIn('CRATE_LOCK_UNTIL=$UNTIL python3 "$DIR/backup.py" run', sh)
        self.assertLess(sh.index('if [ "$LEFT" -lt 1 ]; then'), at)
        self.assertIn('[ "${RETRY%.*}" -gt "$LEFT" ] && RETRY=$LEFT', branch)

    def test_one_deadline_for_every_wait(self):
        held = self.stuck()
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import decklock, os; t = time.time()\n"
                "assert 'CRATE_LOCK_UNTIL' not in os.environ\n"
                "try:\n  decklock.acquire(sys.argv[2], True)\nexcept decklock.Busy:\n  print(round(time.time() - t))")
        env = dict(os.environ, CRATE_LOCK_WAIT="30", CRATE_LOCK_UNTIL=str(time.time() + 1))
        r = subprocess.run([sys.executable, "-c", code, HERE, self.lock], env=env, capture_output=True, text=True,
                           timeout=20)
        self.assertEqual(r.stdout.strip(), "1", r.stderr)  # (cut to the deadline, not its own 30 s)
        held.close()


if __name__ == "__main__":
    unittest.main()
