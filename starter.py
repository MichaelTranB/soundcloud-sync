"""Starter mode: a new install answers three questions, then one Set it up does the rest (index.html's first card,
the Library Manager's starter line).

  1. Your DJ app: the ones this Mac has are found (found()) and the first of them is picked for you.
  2. Your USB: one plugged in, or Later.
  3. Where your music is: a folder (music_default()). Its songs are copied into The Crate's music folder.

Set it up (app.py starter_post): the DJ app becomes Options' Main app (rekordbox, Engine DJ or Serato, and never over
one already picked), the USB is chosen as picking it on the page does, the songs are copied in (copies: the folder
you picked is never changed; a song the music folder already has by name is not copied again, so nothing goes on
the USB twice; one you threw away stays away), the safety check runs on them, then the Library Manager shows its
"What will change" sheet (safesync.py) before anything reaches your DJ app or USB. Undo (app.py starter_undo) takes
that sync back with Sync history's own Undo, moves the songs it copied in to the Trash and puts the choices back.

Who sees it is decided once, the first time the page asks, as the tour does (tour.py): an install that already has
a playlist, songs in the Library Manager, a USB, a DJ app picked or a sync never sees it, and keeps every option.
Its advanced options stay behind More (more) until the user opens it; nothing is taken away.

  starter.json  {"stage": "off" | "ask" | "copying" | "check" | "sending" | "done" | "undoing", "more": bool,
                 "made": what Set it up changed, for Undo; "n": how the copy went; "error": the last problem}
"""
import glob, json, os, shutil, subprocess, threading

import friend, otherdj

FILE = "starter.json"
PROGRESS = ".starter-progress"  # "done<TAB>of<TAB>pid" while songs are copied in (app.py progress(): keep-open line)
STAGES = ("off", "ask", "copying", "check", "sending", "done", "undoing")
APPS = (("rekordbox", "rekordbox"), ("engine", "Engine DJ"), ("serato", "Serato"), ("traktor", "Traktor"),
        ("vdj", "VirtualDJ"))
NAMES = dict(APPS)
# The app itself (in /Applications or ~/Applications), else the library it keeps in the home folder.
BUNDLES = {"rekordbox": ("rekordbox*.app", "rekordbox*/rekordbox*.app"),
           "engine": ("Engine DJ*.app", "Engine DJ*/Engine DJ*.app"),
           "serato": ("Serato DJ*.app", "Serato*/Serato DJ*.app"), **otherdj.APPS}  # (Traktor, VirtualDJ: otherdj.py's)
DATA = {"rekordbox": ("Library/Pioneer/rekordbox",), "engine": ("Music/Engine Library",), "serato": ("Music/_Serato_",),
        "traktor": ("Documents/Native Instruments/Traktor*",),
        "vdj": ("Documents/VirtualDJ", "Library/Application Support/VirtualDJ")}
# Folders that hold an app's own sounds (samples, loops, a library's copies), never your songs.
SKIP = friend.SKIP | {"pioneerdj", "rekordbox", "serato", "traktor", "virtualdj", "native instruments", "garageband",
                      "logic", "audio music apps", "ableton", "samples", "sampler", "thrown back", "dj-backups"}
MIN = 512 * 1024  # smaller than any song: a sample, a jingle or a loop
LOCK = threading.Lock()


def found():
    """The DJ apps this Mac has, in APPS order, looked for where otherdj.py looks (CRATE_APPS stands in for the
    Applications folders; a test that sets none never reads this Mac's own)."""
    dirs = otherdj._apps()
    if not dirs and os.environ.get("CRATE_APPS") is None:
        return []
    home = os.path.expanduser("~")
    have = lambda k: any(glob.glob(os.path.join(d, g)) for d in dirs for g in BUNDLES[k]) or \
        any(glob.glob(os.path.join(home, p)) for p in DATA[k])
    return [k for k, _ in APPS if have(k)]


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) and rec.get("stage") in STAGES else None
    except (OSError, ValueError):
        return None


def save(d, rec):
    tmp = os.path.join(d, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1)
    os.replace(tmp, os.path.join(d, FILE))


def state(d, existing):
    """starter.json, made the first time it's asked: "off" for an install that already works (existing()), else "ask"."""
    with LOCK:
        rec = load(d)
        if rec is None:
            rec = {"stage": "off" if existing() else "ask", "more": False}
            save(d, rec)
        return rec


def update(d, **kw):
    with LOCK:
        rec = load(d) or {"stage": "off", "more": False}
        rec.update(kw)
        save(d, rec)
        return rec


def note(d, **kw):
    """One more thing Set it up changed (made), kept as it goes so Undo can take it back even after a restart."""
    with LOCK:
        rec = load(d) or {}
        rec["made"] = {**(rec.get("made") or {}), **kw}
        save(d, rec)


def on(rec):
    """Starter mode is showing: a new install that hasn't opened More."""
    return bool(rec) and rec.get("stage", "off") != "off" and not rec.get("more")


def each(folder, music):
    """The songs in folder and its folders that the decks take, as full paths: none from the music folder itself (it
    has them already), an app's own folder, a hidden one or a shortcut, and nothing smaller than a song."""
    music, home = os.path.realpath(music), os.path.expanduser("~")
    away = {music} | {os.path.realpath(p) for p in (os.path.join(home, "Library"), os.path.join(home, "Applications"),
                                                     "/Applications", "/Library", "/System", "/Volumes")}
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.lower() not in SKIP
                         and not os.path.islink(os.path.join(root, x))
                         and os.path.realpath(os.path.join(root, x)) not in away)
        for fn in sorted(files):
            p = os.path.join(root, fn)
            if fn.startswith(".") or not fn.lower().endswith(friend.TAKEN) or os.path.islink(p):
                continue
            try:
                if os.path.getsize(p) >= MIN:
                    yield p
            except OSError:
                pass


def has_songs(folder, music):
    return next(each(folder, music), None) is not None


def music_default(music):
    """Where your music most likely is: The Crate's music folder once it has songs, else the Mac's Music folder."""
    home = os.path.expanduser("~/Music")
    if os.path.isdir(music) and has_songs(music, music):
        return music
    return home if os.path.isdir(home) else music


def tell(d, done, of):
    with open(os.path.join(d, PROGRESS + ".tmp"), "w") as f:
        f.write(f"{done}\t{of}\t{os.getpid()}")
    os.replace(os.path.join(d, PROGRESS + ".tmp"), os.path.join(d, PROGRESS))


def bring(d, folder, music):
    """Copies folder's songs into the music folder, flat, as a copy from another USB does (friend.copy): a song the
    music folder already has (the same name, any kind of file) isn't copied again; one you threw away, or said
    never to get, stays away. A clone where the disk allows it (no room taken), else a copy that leaves room on the
    disk. Returns {copied, had, thrown, full, failed}; what it copied is noted as it goes (note(), for Undo)."""
    import ignore
    todo = list(each(folder, music))
    os.makedirs(music, exist_ok=True)
    have = {friend.one(f) for f in os.listdir(music) if not f.startswith(".") and f.lower().endswith(friend.AUDIO)}
    thrown = {(r[0], r[1]) for r in friend.rows(d, friend.THROWN)}
    never = ignore.Ignored(d)
    n = dict(copied=0, had=0, thrown=0, full=0, failed=0, of=len(todo))
    made, dev = [], os.stat(music).st_dev
    try:
        for i, p in enumerate(todo):
            if i % 10 == 0:
                tell(d, i, len(todo))
            name = os.path.basename(p)
            dest = os.path.join(music, name)
            try:
                st = os.stat(p)
            except OSError:
                n["failed"] += 1
                continue
            if friend.one(name) in have or os.path.exists(dest):
                n["had"] += 1
                continue
            if (dest, str(st.st_size)) in thrown or never.has(name=os.path.splitext(name)[0]):
                n["thrown"] += 1
                continue
            part = dest + ".part"  # (the safety check waits for a file still being written: safety.BUSY)
            try:
                cloned = st.st_dev == dev and subprocess.run(["/bin/cp", "-c", p, part], stdin=subprocess.DEVNULL,
                                                             capture_output=True).returncode == 0
                if not cloned:
                    if shutil.disk_usage(music).free < st.st_size + friend.SPARE:
                        n["full"] = len(todo) - i
                        break
                    shutil.copyfile(p, part)
                if os.path.getsize(part) != st.st_size:
                    raise OSError("cut short")
                os.replace(part, dest)
            except OSError:
                try:
                    os.remove(part)
                except OSError:
                    pass
                n["failed"] += 1
                continue
            have.add(friend.one(name))
            made.append(name)
            n["copied"] += 1
            if len(made) % 25 == 0:
                note(d, copied=made)
        note(d, copied=made)
    finally:
        try:
            os.remove(os.path.join(d, PROGRESS))
        except OSError:
            pass
    return n


def take_back(music, names):
    """Undo: the songs Set it up copied in go to the Trash (they can be put back; the folder they came from still has
    them). Returns how many."""
    t, k = os.path.expanduser("~/.Trash"), 0
    os.makedirs(t, exist_ok=True)
    for name in names or ():
        p = os.path.join(music, os.path.basename(name))
        if not os.path.isfile(p):
            continue
        base, ext = os.path.splitext(os.path.basename(p))
        dest, i = os.path.join(t, base + ext), 1
        while os.path.exists(dest):
            dest, i = os.path.join(t, f"{base} {i}{ext}"), i + 1
        try:
            shutil.move(p, dest)
            k += 1
        except OSError:
            pass
    return k
