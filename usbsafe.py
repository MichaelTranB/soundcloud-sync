#!/usr/bin/env python3
"""Keeps The Crate's songs readable on every deck, laptop and phone app that opens the USB.

    python3 usbsafe.py names DIR SRC     # a song whose name has a sign a USB can't hold gets a look-alike sign
    python3 usbsafe.py clean CRATE       # takes off the "._" files macOS leaves beside each file on the USB

Most USBs are FAT32 or exFAT, which can't hold \\ : * ? " < > | in a name. A Mac copies such a song anyway under a
hidden stand-in sign, and other devices then show a broken name or can't open it (djay on an iPhone calls the folder
"not a valid directory"). So the song is renamed on the Mac first, each of those signs swapped for its look-alike
(":" becomes "：", "?" becomes "？"), the way Windows shows them too. The rename is noted in dj-moved.tsv like any
other move, so every note about the song, its copy on the USB and its rows in the decks' libraries follow it
(dj.follow, usb_tidy) and nothing is copied or listened to twice.

macOS also writes a 4 KB "._name" file beside every file it puts on a USB that isn't Mac-formatted. Decks and phone
apps list them as broken tracks. clean() takes them off inside The Crate's own folder, and the one for that folder
itself at the top of the USB, after every copy. Only real "._" files (their first bytes say so) are taken; nothing
else is touched. Standard library only."""
import fcntl, os, sys, time

import usb_tidy

SIGNS = usb_tidy.SIGNS  # \\ : * ? " < > | and their look-alikes
DECKS = ("_Serato_", "Engine Library", "PIONEER")  # at the top of the USB: Serato's, Engine DJ's and rekordbox's
DOUBLE = b"\x00\x05\x16\x07"  # how every "._" file macOS writes begins (AppleDouble)


def safe(name):
    """The name with every sign a USB can't hold swapped for its look-alike."""
    return name.translate(usb_tidy.LOOK)


FRESH = 120  # seconds: a song written this recently may still be downloading or being converted, so it waits


def names(dir, src):
    """Renames each song in the music folder whose file name has such a sign. Returns [(old, new), ...]. Never while
    a conversion (.aiff.lock) or a deck run (.dj.lock) is at work, so no song is renamed under either: the next run
    does it."""
    locks = []
    try:
        for n in (".aiff.lock", ".dj.lock"):
            locks.append(open(os.path.join(dir, n), "a"))
            fcntl.flock(locks[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("a conversion or deck run is at work: names a USB can't hold are fixed on the next run", file=sys.stderr)
        return []
    try:
        return rename(dir, src)
    finally:
        for l in locks:
            l.close()


def rename(dir, src):
    done, now = [], time.time()
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.startswith(".") or not f.lower().endswith(usb_tidy.AUDIO) or safe(f) == f:
                continue
            a, b = os.path.join(root, f), os.path.join(root, safe(f))
            try:
                if now - os.path.getmtime(a) < FRESH:
                    continue
            except OSError:
                continue
            if os.path.lexists(b):  # another song has that name already: this one becomes "name (2)", "(3)", ...
                stem, ext = os.path.splitext(safe(f))
                b = next((c for c in (os.path.join(root, f"{stem} ({i}){ext}") for i in range(2, 10))
                          if not os.path.lexists(c)), "")
                if not b:
                    print(f'"{f}" has a sign a USB can\'t hold, and "{safe(f)}" is taken', file=sys.stderr)
                    continue
            try:
                os.rename(a, b)
            except OSError as e:
                print(f'"{f}" couldn\'t be renamed ({e.strerror})', file=sys.stderr)
                continue
            done.append((os.path.relpath(a, src), os.path.relpath(b, src)))
    if done:
        import soulseek
        with soulseek.locked(dir):  # (free.tsv and soulseek.tsv are rewritten: a song noted meanwhile is never lost)
            noted(dir, src, done, "a USB can't hold some signs in a name")
    return done


def noted(dir, src, done, why):
    """These songs were renamed inside the music folder ([(old, new), ...], names inside it): every note about each
    follows it (dj-moved.tsv, so its copy on the USB and its rows in the decks' libraries follow too; the safety
    check's pass; Soulseek's, friend's and the decks' notes; a genre picked by hand), and usb.log says why."""
    with open(os.path.join(dir, usb_tidy.MOVES), "a") as fh:
        fh.writelines(f"{a}\t{b}\n" for a, b in done)
    passed(dir, done)
    try:  # the Soulseek, friend and wanted notes follow too (aiff.follow)
        import aiff
        for a, b in done:
            aiff.follow(dir, src, a, b)
    except Exception as e:  # never silent
        print(f"the notes for a renamed song couldn't all follow it ({e})", file=sys.stderr)
    try:  # a genre picked by hand for a song with no link is kept under its file name: it follows too
        import genres
        g, changed = genres.load(dir), False
        for a, b in done:
            a, b = ("file:" + os.path.splitext(os.path.basename(x))[0] for x in (a, b))
            if a in g["songs"] and b not in g["songs"]:
                g["songs"][b] = g["songs"].pop(a)
                changed = True
        if changed:
            genres.save(dir, g)
    except Exception as e:  # never silent
        print(f"the genres picked for a renamed song couldn't follow it ({e})", file=sys.stderr)
    stamp = time.strftime("%F %R")
    with open(os.path.join(dir, "usb.log"), "a") as fh:
        fh.writelines(f'{stamp}  renamed "{a}" to "{b}" ({why})\n' for a, b in done)


def passed(dir, done):
    """The safety check already passed the file under its old name: the same file keeps that (safety-ok.tsv)."""
    path = os.path.join(dir, "safety-ok.tsv")
    with open(os.path.join(dir, ".safety.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as fh:
                lines = fh.read().splitlines()
        except OSError:
            return
        to = dict(done)
        out = []
        for line in lines:
            p, tab, rest = line.partition("\t")
            out.append(to.get(p, p) + tab + rest)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            fh.writelines(l + "\n" for l in out)
        os.replace(tmp, path)


def junk(p):
    """A "._" file macOS wrote (not a song someone named that way)."""
    try:
        if not os.path.isfile(p) or os.path.islink(p) or os.path.getsize(p) > 1 << 20:
            return False
        with open(p, "rb") as fh:
            return fh.read(4) == DOUBLE
    except OSError:
        return False


def clean(crate):
    """Takes off the "._" files inside The Crate's folder, and the ones for that folder and the decks' folders beside
    it. Returns how many."""
    crate = os.path.abspath(crate)
    found = [os.path.join(os.path.dirname(crate), "._" + os.path.basename(crate))]
    top = crate  # the top of the USB: the twins of the decks' own folders The Crate writes in, too
    while not os.path.ismount(top) and os.path.dirname(top) != top:
        top = os.path.dirname(top)
    found += [os.path.join(top, "._" + n) for n in DECKS]
    for root, dirs, files in os.walk(crate):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        found += [os.path.join(root, f) for f in files if f.startswith("._")]
    off = 0
    for p in found:
        if junk(p):
            try:
                os.remove(p)
                off += 1
            except OSError:
                pass
    return off


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "names":
        names(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == "clean":
        clean(sys.argv[2])
    else:
        sys.exit(__doc__)
