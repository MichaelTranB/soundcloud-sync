"""How much room this Mac's own disk really has for a write.

`shutil.disk_usage(p).free` leaves out what macOS calls purgeable (caches, old snapshots, iCloud files it can fetch
again) and gives back by itself when the disk runs short, so a Mac can say it has 1.8 GB while macOS would give 3.4.
Finder and Apple's own installers go by the bigger figure (NSURLVolumeAvailableCapacityForImportantUsageKey), and so do
the checks here that ask "is there room on this Mac for this song, or for a USB's libraries?".

macOS's figure is a promise, not room that is free now. So what is about to be written still has to fit in what is
free, with LEAST to spare: a run of many songs that asks before each one stops there if macOS gives nothing back. Not
for what fills a disk for hours (backup.py's songs, liked.py's floor), nor for a USB or any other disk than the one the
home folder is on: the plain figure there, always.

Tests: test_macroom.py."""
import errno, os, shutil, subprocess, sys, time

JXA = """ObjC.import("Foundation");
function run(argv) {
  var key = "NSURLVolumeAvailableCapacityForImportantUsageKey";
  var d = $.NSURL.fileURLWithPath(argv[0]).resourceValuesForKeysError($([key]), null);
  return d.isNil() ? "" : String(ObjC.unwrap(d.objectForKey(key)));
}"""
LEAST = 512 << 20  # (free right now, after the write)
WAIT = 4  # seconds macOS gets to answer
KEEP, AGAIN = 5, 60  # seconds its answer is good for (a loop asks before every song), and until it's asked after none
_SAID = {}  # {disk: (good until, its figure, how much more that was than what was free then)}


def asked(path):
    """macOS's own figure for the disk path is on, in bytes; 0 when it can't say, or not in time."""
    try:
        r = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", JXA, path], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=WAIT)
        return int(r.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def free(path, need=0):
    """The bytes a write on the disk path is on may use: what is free, or macOS's own figure when that is more.
    need: what is about to be written in one go. When that and LEAST aren't free right now, only what is free counts:
    macOS makes room as a disk fills, but nobody can say it does so in time."""
    now = shutil.disk_usage(path)
    try:
        disk = os.stat(path).st_dev
        if now.free < need + LEAST or disk != os.stat(os.path.expanduser("~")).st_dev:
            return now.free
    except OSError:
        return now.free
    until, said, more = _SAID.get(disk, (0, 0, 0))
    if time.monotonic() >= until:
        said = asked(path)
        more = said - now.free if now.free < said <= now.total else 0  # (over the whole disk: not a figure to go by)
        _SAID[disk] = (time.monotonic() + (KEEP if said > 0 else AGAIN), said, more)
    # (what was written since it was asked counts at once)
    return max(now.free, min(said, now.free + more)) if more else now.free


def full(e):
    """This disk (or the place a file goes) ran out of room part way."""
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)


def into(a, b):
    """Moves a song, or a folder, made on this Mac into its place (b: nothing there yet), whole: on another disk that
    fills up part way, no half of it stays there under its name."""
    try:
        shutil.move(a, b)
    except shutil.Error as e:  # (a folder: every file that didn't go, only in words. What was made here is all still here)
        if f"[Errno {errno.ENOSPC}]" not in str(e) and f"[Errno {errno.EDQUOT}]" not in str(e):
            raise
        shutil.rmtree(b, ignore_errors=True)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), b) from e
    except OSError as e:
        if full(e) and os.path.isfile(a) and os.path.isfile(b):
            os.remove(b)
        raise


def ran_out(e, path, need):
    """The disk path is on ran out of room while a song was made there, whatever e says: the converters only say they
    failed, so less free now than the song needed is the sign."""
    try:
        return full(e) or full(e.__context__) or shutil.disk_usage(path).free < need
    except OSError:
        return False


if __name__ == "__main__":  # what this Mac says: python3 macroom.py [folder]
    p = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~")
    print(f"free now {shutil.disk_usage(p).free / 1e9:.1f} GB, with what macOS gives back {free(p) / 1e9:.1f} GB")
