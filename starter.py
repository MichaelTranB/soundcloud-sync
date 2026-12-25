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
import glob, hashlib, json, os, shutil, stat, subprocess, sys, threading, time

import friend, macroom, otherdj

FILE = "starter.json"
RAN = ".starter-ran"  # when a deck run last went round while Set it up sent its songs (ran())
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
DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)  # (an iCloud song not on this Mac: reading it downloads it)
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
    tmp = os.path.join(d, f"{FILE}.{os.getpid()}.{threading.get_ident()}.tmp")  # (each writer its own: never one's half)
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


def held(d):
    """Set it up holds the syncs (dj.py run, usb.sh, and the presses that write to your decks or USB): "busy" while
    its songs come in or go back, "sheet" from then until Go on What will change (or Keep the songs, or Undo), else
    "". Each held stage shows its card with the button that ends it (app.starter_view). Never makes the file."""
    return hold_of(load(d))


def hold_of(rec):
    """held() for a record already read (one read: a stage that moves on meanwhile can't give a mixed answer)."""
    rec = rec or {}
    st = rec.get("stage")
    if st in ("copying", "undoing"):
        return "busy"
    return "sheet" if st == "check" or st == "ask" and (rec.get("made") or {}).get("copied") else ""  # (ask: one that stopped)


def waits(d, press=""):
    """The log line of a sync Set it up holds (held()), or "" when it goes. Every run waits, your press too: only Go
    on What will change sends its songs (it moves the stage on to sending first)."""
    rec, h = load(d) or {}, held(d)
    if h == "busy":
        return "sync waits while Set it up " + ("takes its songs back" if rec.get("stage") == "undoing"
                                                else "brings in your songs")
    if h:
        return "sync waits for Set it up: " + ("press Go on What will change" if rec.get("stage") == "check"
                                               else "press Try again, Keep the songs or Undo")
    return ""


def ran(d, at, why="", apps=(), fix=""):
    """A deck run went all the way round (dj.run) while Set it up sends: at, when its last pass began. why: the first
    thing that didn't go through, in plain words ("Engine DJ couldn't be updated", "Plug your USB back in"); apps:
    the DJ apps that were open, so their library waits until they close; fix: "ok" when the USB waits for your OK.
    Clean (no why, nothing open): sent, even with nothing in Sync history (nothing needed changing: no USB, no
    library yet; app.starter_view). Its own file, so a run never writes over starter.json."""
    if (load(d) or {}).get("stage") != "sending":
        return
    rec, apps = last_run(d), sorted(set(apps or ()))
    if why or apps:
        rec.update(bad=at, why=why, open=apps, fix=fix)
    else:
        rec["ok"] = at
    tmp = os.path.join(d, f"{RAN}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w") as f:
        json.dump(rec, f)
    os.replace(tmp, os.path.join(d, RAN))


def last_run(d):
    """What the last deck runs said: {"ok": when one went through, "bad": when one didn't, "why", "open", "fix"}."""
    try:
        with open(os.path.join(d, RAN)) as f:
            text = f.read().strip()
    except OSError:
        return {}
    try:
        got = json.loads(text or "{}")
    except ValueError:
        return {}
    if isinstance(got, (int, float)):  # (one from before: when a run went through)
        return {"ok": float(got)}
    return got if isinstance(got, dict) else {}


def ran_at(d):
    """When a deck run last went through while Set it up sent (0.0: none)."""
    try:
        return float(last_run(d).get("ok") or 0)
    except (TypeError, ValueError):
        return 0.0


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


def same(a, b):
    """Two files with the very same song in them (size, then content)."""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        sums = []
        for p in (a, b):
            h = hashlib.sha1()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            sums.append(h.digest())
        return sums[0] == sums[1]
    except OSError:
        return False


def cloud(st):
    """Only in iCloud (not downloaded): left there, never downloaded by the copy."""
    return bool(getattr(st, "st_flags", 0) & DATALESS)


def bring(d, folder, music, kept=()):
    """Copies folder's songs into the music folder, flat, as a copy from another USB does (friend.copy): a song the
    music folder already has (the same name with the same song in it, or another kind of file of it) isn't copied
    again; one with the same name and another song in it ("01 Intro.mp3" of two albums) comes in under its folder's
    name too. One you threw away, or said never to get, stays away; one only in iCloud stays there (counted). A
    clone where the disk allows it, else a copy; either leaves room on the disk. kept: what an earlier Set it up
    that stopped partway copied in (still Undo's). Returns {copied, had, thrown, cloud, full, failed, of}; what it
    copied is noted as it goes (note(), for Undo)."""
    import ignore
    todo = list(each(folder, music))
    os.makedirs(music, exist_ok=True)
    have = {friend.one(f): f for f in sorted(os.listdir(music))
            if not f.startswith(".") and f.lower().endswith(friend.AUDIO)}
    thrown = {(r[0], r[1]) for r in friend.rows(d, friend.THROWN)}
    never = ignore.Ignored(d)
    n = dict(copied=0, had=0, thrown=0, cloud=0, full=0, failed=0, of=len(todo))
    made, dev = list(kept or ()), os.stat(music).st_dev
    ours = set(made)  # (an earlier Set it up's: still copied in, by this one)
    try:
        for i, p in enumerate(todo):
            if i % 10 == 0:
                tell(d, i, len(todo))
            name = os.path.basename(p)
            try:
                st = os.stat(p)
            except OSError:
                n["failed"] += 1
                continue
            if cloud(st):
                n["cloud"] += 1
                continue
            stem, ext = os.path.splitext(name)
            k, there = 1, have.get(friend.one(name))
            while there and k < 50:  # (the same name: the same song, another kind of file of it, or another song)
                if os.path.splitext(there)[1].lower() != ext.lower() or same(p, os.path.join(music, there)):
                    break
                k += 1
                name = f"{stem} ({os.path.basename(os.path.dirname(p))}){ext}" if k == 2 else \
                    f"{stem} ({os.path.basename(os.path.dirname(p))} {k - 1}){ext}"
                there = have.get(friend.one(name))
            if there:
                n["copied" if there in ours else "had"] += 1
                continue
            dest = os.path.join(music, name)
            if os.path.exists(dest):
                n["had"] += 1
                continue
            if (dest, str(st.st_size)) in thrown or never.has(name=stem):
                n["thrown"] += 1
                continue
            part = dest + ".part"  # (the safety check waits for a file still being written: safety.BUSY)
            try:
                here = st.st_dev == dev
                free = macroom.free(music, 0 if here else st.st_size)  # (asked again before every song)
                if free < (0 if here else st.st_size) + friend.SPARE:  # (a clone takes no room: until it's changed)
                    n["full"] = len(todo) - i
                    break
                cloned = here and subprocess.run(["/bin/cp", "-c", p, part], stdin=subprocess.DEVNULL,
                                                 capture_output=True).returncode == 0
                if not cloned:
                    if macroom.free(music, st.st_size) < st.st_size + friend.SPARE:
                        n["full"] = len(todo) - i
                        break
                    shutil.copyfile(p, part)
                if os.path.getsize(part) != st.st_size:
                    raise OSError("cut short")
                os.replace(part, dest)
            except OSError as e:
                try:
                    os.remove(part)
                except OSError:
                    pass
                if macroom.full(e):  # (it filled up all the same: nothing wrong with the song)
                    n["full"] = len(todo) - i
                    break
                n["failed"] += 1
                continue
            have[friend.one(name)] = name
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


if __name__ == "__main__":  # usb.sh: python3 starter.py held DIR (exit 3: this plug-in run waits for Set it up); ok DIR
    if sys.argv[1:2] == ["ok"]:  # (usb.sh stopped for your OK on Main: Set it up's send didn't get to it)
        ran(sys.argv[2], time.time(), "Your USB needs your OK", fix="ok")
        sys.exit(0)
    if sys.argv[1:2] == ["held"]:
        said = waits(sys.argv[2], os.environ.get("CRATE_PRESS", ""))  # (usbroles.PRESS)
        if said:
            print(said)
        sys.exit(3 if said else 0)
