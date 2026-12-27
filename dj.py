"""The DJ library: every track in the music folder with its tempo, key and genres, written into the libraries the
decks read, with no clicks.

    dj.py <app folder> <music folder>            analyse new tracks, then update every library that is there
    dj.py <app folder> <music folder> --wait     the same, and not back before it's done (usb.sh, before an eject)
    dj.py <app folder> <music folder> --list     print the library as JSON (what the page shows)

Libraries, each only when it exists on this Mac or the plugged-in USB:
  - Engine DJ on the USB (Denon Prime, SC, Mixstream...): engine.py
  - rekordbox on this Mac (Pioneer DDJ controllers, and its own USB export for CDJs): rekordbox.py
A genre you change in one of those libraries comes back as your pick on the page (adopt, below).
Standard library only. Tempo and key need the private Python dj-setup.sh sets up (dj_analyze.py); without it tracks
still reach the decks, which then analyse them on load."""
import fcntl, glob, hashlib, json, os, re, subprocess, sys, time, unicodedata

import cueedit, decklock, dj_analyze, friend, genres, keeplists, layout, liked, naming, okmark, recognise, removed, \
    rownames, smartedit, tempo, twins, usb_ask, usb_tidy, usbcopy, waiting
import autodecks, bartag, energy, engineseen, otherdj, safesync, starter, usbroles, yourwork
import place as fold  # (place() here marks where each song sits; fold is The Crate's folder on a USB)

AUDIO = (".wav", ".flac", ".aif", ".aiff", ".mp3", ".m4a", ".ogg", ".opus")
# The private Python with Essentia, Mutagen and pyrekordbox (dj-setup.sh); the second is where the first build kept it.
PY = next((p for p in map(os.path.expanduser, ("~/.local/share/crate-dj/python/bin/python3",
                                               "~/.local/share/crate-dj/venv/bin/python")) if os.path.exists(p)),
          os.path.expanduser("~/.local/share/crate-dj/python/bin/python3"))
CACHE = "dj-analysis.json"
SOUNDCLOUD = "My SoundCloud playlists"  # every SoundCloud playlist of yours in one
EDM_ALL, REST_ALL = "EDM (all)", "Other (all)"  # every EDM song in one, and every song that is none of it
WRITTEN = "dj-written.json"  # the genre each deck library showed for each track after The Crate last wrote it
OPTS = "dj-settings.json"  # the page's Options: what runs by itself here, each one yours to switch
DEFAULTS = {"cues": True,        # cue points kept in step between the decks' libraries (cues.py)
            "smartCues": "new",  # Intro, Build-up, Drop... in the empty pads of: "off", "new" songs, "all" (smartedit.py)
            "smartBars": True,   # ...named with the bar they start on ("Drop (17.1)")
            "cueNames": True,    # a hot cue you set on a deck without a name gets one ("Drop (17.1)", cuename.py)
            "cueNamesAll": False,  # ...the ones that had none before that came along too
            "smartAsked": False,  # the smart cues choice was shown once (dj.html asks at the first visit)
            "likedApart": True,  # Spotify Liked Songs stay out of the genre playlists until you give one a genre
            "fast": False,       # Soulseek: Best (lossless first, then a real 320 MP3) or Fast (320 MP3s only)
            "gates": True,       # free downloads: Claude follows, likes and reposts by clicking, without asking (app.py)
            "comment": True,     # ...and when a gate won't open without a comment, posts commentText (else skips it)
            "commentAsked": False,  # the comment choice was shown once (index.html asks at the first run)
            "share": True,       # Soulseek: your music folder shared while The Crate is open (slskshare.py)
            "shareSeen": False,  # ...and its "Keep The Crate open" notice was shown once (index.html)
            "askAdds": True,     # Send to decks shows "What will change" first, for songs added (safesync.py)...
            "askCues": True,     # ...for cues changed (and a cue of yours another app would replace waits for Go)
            "askLists": True,    # ...and for playlists changed; each one off: "Don't ask again"
            "traktor": True,     # Traktor's collection kept in step, once it's installed on this Mac (otherdj.py)
            "vdj": True}         # ...and VirtualDJ's database
TEXTS = {"commentText": "\U0001f525"}  # options that are a line of text (one line, at most 140 characters)
BAR_STYLES = (*bartag.STYLES, "custom")  # "Bar number in cue names": (25.1), / 25.1, - 25.1, 25.1, your own
CHOICES = {"helper": ("claude", "codex"),  # Claude or Codex does the clicking (index.html); "" until picked
           "cueLayout": ("parts", "drops")}  # auto cues: each part in song order (also until picked), or counted
#                                              back from the two drops (droplayout.py)
MAIN_APPS = ("rekordbox", "engine", "serato")  # "Main app": the DJ app whose beat grids every other app plays
#                                                (gridedit.carry); until picked, the one this Mac has (main_app)


def main_app(saved=None):
    """The main app picked, else the one this Mac has: rekordbox, else Engine DJ, else Serato (rekordbox with none:
    a USB rekordbox made is the one most decks read)."""
    if saved in MAIN_APPS:
        return saved
    home = os.path.expanduser("~")
    have = lambda *ps: any(glob.glob(os.path.join(home, p) if not p.startswith("/") else p) for p in ps)
    if have("Library/Pioneer/rekordbox", "/Applications/rekordbox*"):
        return "rekordbox"
    if have("/Applications/Engine DJ*", "Music/Engine Library"):
        return "engine"
    if have("/Applications/Serato*", "Music/_Serato_"):
        return "serato"
    return "rekordbox"


def options(dir):
    try:
        with open(os.path.join(dir, OPTS)) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    return {**{k: got[k] if isinstance(got.get(k), bool) else v for k, v in DEFAULTS.items()},
            "smartCues": smartedit.mode(got.get("smartCues")),
            **({"smartAsked": True} if "smartCues" in got and "smartAsked" not in got else {}),  # chose before it asked
            "smartLook": smartedit.look(got.get("smartLook")) or {},
            "barStyle": got.get("barStyle") if got.get("barStyle") in BAR_STYLES else "paren",  # (bartag.py)
            "barCustom": bartag.custom(got.get("barCustom")) or "",
            **{k: got[k] if isinstance(got.get(k), str) and got[k].strip() else v for k, v in TEXTS.items()},
            **{k: got[k] if got.get(k) in v else "" for k, v in CHOICES.items()},
            "cueKeep": sorted({x for x in got["cueKeep"] if isinstance(x, str)}) if isinstance(got.get("cueKeep"), list) else [],
            "mainApp": main_app(got.get("mainApp"))}


def _saved(dir):
    try:
        with open(os.path.join(dir, OPTS)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def set_options(dir, body):
    """Saves the switches the page sent. Returns an error to show, or None."""
    new = options(dir)
    for k, v in body.items():
        if k in TEXTS and isinstance(v, str):
            v = " ".join(v.split())
            if not v or len(v) > 140:
                return "Write a short line (up to 140 characters)."
        elif k == "smartCues":
            if v not in smartedit.MODES:
                return "That isn't one of the options."
            if v == "new" and new[k] != "new":  # new songs: from now on
                smartedit.queue(dir, {"op": "since"})
        elif k in CHOICES:
            if v not in CHOICES[k]:
                return "That isn't one of the options."
        elif k == "cueKeep":  # one playlist, on or off: {"list": its name on the decks, "on"} (kept_songs)
            if not isinstance(v, dict) or not isinstance(v.get("list"), str) or not isinstance(v.get("on"), bool):
                return "That isn't one of the options."
            v = sorted(set(new[k]) - {list_id(dir, v["list"])} | ({list_id(dir, v["list"])} if v["on"] else set()))
        elif k == "mainApp":
            if v not in MAIN_APPS:
                return "That isn't one of the options."
        elif k == "smartLook":
            v = smartedit.look(v)
            if v is None:
                return "That isn't one of the options."
        elif k == "barStyle":  # (only bars named from now on take it: cues already named stay, bartag.py)
            if v not in BAR_STYLES or (v == "custom" and not bartag.custom(body.get("barCustom", new["barCustom"]))):
                return "That isn't one of the options."
        elif k == "barCustom":
            v = bartag.custom(v)
            if v is None:
                return "Put {bar} where the bar goes, like [{bar}]."
        elif k not in DEFAULTS or not isinstance(v, bool):
            return "That isn't one of the options."
        new[k] = v
    if "mainApp" not in body and _saved(dir).get("mainApp") not in MAIN_APPS:
        new.pop("mainApp", None)  # (not picked yet: it goes on following the apps this Mac has)
    with open(os.path.join(dir, OPTS + ".tmp"), "w") as f:
        json.dump(new, f, indent=1)
    os.replace(os.path.join(dir, OPTS + ".tmp"), os.path.join(dir, OPTS))
    return None


SAID = []  # every line this run logged, a repeat too (once() reads its own for how the USB's part went)
# What a pass's own lines say didn't go through, in plain words for Set it up's line (the first one counts). The
# lines only telling you something (ANALYSER, TEMPO, ENERGY, SYNC HISTORY, LEARN, TAG...) are not on it
MISSED = (("DJ tools aren't on this Mac", "The DJ tools aren't on this Mac"),  # (its Try again sets them up first)
          ("REKORDBOX USB PROBLEM", "rekordbox on your USB couldn't be updated"),
          ("ENGINE PROBLEM", "Engine DJ couldn't be updated"), ("SERATO PROBLEM", "Serato couldn't be updated"),
          ("REKORDBOX PROBLEM", "rekordbox couldn't be updated"), ("USB PROBLEM", "Your USB couldn't be updated"),
          *((n.upper() + " PROBLEM", n + " couldn't be updated") for n in otherdj.NAMES.values()),
          *((t + " PROBLEM", "Your decks didn't get everything")
            for t in ("CUES", "GRID", "LIST", "NAMES", "COPY", "TWINS", "DECKS")))


def missed(lines):
    """(why, open): the first thing these lines say didn't go through ("" when all did), and the DJ apps that were
    open, so their library waits for them to close."""
    import engine
    why, apps = "", set()
    for line in lines:
        if not why:
            why = next((w for tag, w in MISSED if tag in line), "") or \
                ("Your USB couldn't be updated" if autodecks.SAID_BAD.search(line) else "")
        if "rekordbox is open" in line:
            apps.add("rekordbox")
        if engine.OPEN in line:
            apps.add("Engine DJ")
        apps.update(n for n in otherdj.NAMES.values() if f"{n} is open" in line)
    return why, sorted(apps)


def outcome(got, lines):
    """How one pass to Main went: what its lines say (missed()) first, else what once() skipped (got)."""
    why, apps = missed(lines)
    got = got if isinstance(got, dict) else {}
    return {"why": why or got.get("why") or "", "fix": "" if why else got.get("fix") or "", "open": apps}


def log(dir, text):
    """One line in dj.log (the page shows the last ones). The same line twice in a row is written once."""
    SAID.append(text)
    p = os.path.join(dir, "dj.log")
    last = (read(dir, "dj.log").splitlines() or [""])[-1]
    if last[18:] == text:
        return
    with open(p, "a") as f:
        f.write(time.strftime("%F %R") + "  " + text + "\n")


def read(dir, name):
    try:
        return open(os.path.join(dir, name), encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def flat(s):
    """Letters and digits only, so yt-dlp's stand-ins for : / ? in file names don't matter."""
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", str(s or "")).lower())


def tracks(dir, src):
    """The current, safety-checked tracks (safety-ok.tsv), relative to the music folder."""
    import swap
    out, held = [], swap.pending(dir)  # (a copy waiting for his "Use it anyway" isn't a song of its own yet)
    for line in read(dir, "safety-ok.tsv").splitlines():
        rel = line.split("\t")[0]
        if rel.lower().endswith(AUDIO) and rel not in held and os.path.isfile(os.path.join(src, rel)):
            out.append(rel)
    return out


def moved(dir, src):
    """A song's file that moved or was renamed inside the music folder (into the Liked Songs folder, into one you
    made, or given another name in Finder) is still the same song. Each move is noted once (dj-moved.tsv: where it
    was, where it is): a file that was listened to is gone, and the only file of that name now sits somewhere else
    in there; or, renamed, the one new file of its kind with its very size whose time matches (its date, else its
    length within a second)."""
    try:
        cache = json.load(open(os.path.join(dir, CACHE)))
    except (OSError, ValueError):
        return
    gone = {}
    for k in cache if isinstance(cache, dict) else ():
        if not os.path.lexists(os.path.join(src, k)):
            gone.setdefault(layout.cf(os.path.basename(k)), []).append(k)
    if not gone:
        return
    at, new = {}, {}
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), src)
            if layout.cf(f) in gone:
                at.setdefault(layout.cf(f), []).append(rel)
            elif f.lower().endswith(AUDIO) and not f.startswith(".") and rel not in cache:
                try:
                    st = os.stat(os.path.join(src, rel))
                except OSError:
                    continue
                new.setdefault(st.st_size, []).append((rel, st.st_mtime))
    rows = [(old[0], at[n][0]) for n, old in gone.items()
            if len(old) == 1 and len(at.get(n, [])) == 1 and at[n][0] not in cache]
    # renamed: matched by size, then by its date or its length; only where exactly one file can be it
    done = {a for a, _ in rows}
    left = [k for ks in gone.values() for k in ks if k not in done and isinstance(cache.get(k), dict)]
    by = {}
    for k in left:
        e = cache[k]
        ext = os.path.splitext(k)[1].lower()
        for rel, mtime in new.get(e.get("size"), []):
            if os.path.splitext(rel)[1].lower() != ext:
                continue
            same = e.get("mtime") is not None and abs(float(e["mtime"]) - mtime) < 1
            if not same and e.get("length"):
                import audio
                i = audio.info(os.path.join(src, rel))
                same = bool(i and i["secs"] and abs(i["secs"] - float(e["length"])) < 1)
            if same:
                by.setdefault(k, []).append(rel)
    taken = {}
    for k, rels in by.items():
        for rel in rels:
            taken[rel] = taken.get(rel, 0) + 1
    rows += [(k, rels[0]) for k, rels in by.items() if len(rels) == 1 and taken[rels[0]] == 1]
    if rows:
        with open(os.path.join(dir, usb_tidy.MOVES), "a") as f:
            f.writelines(f"{a}\t{b}\n" for a, b in rows)


def follow(dir, src):
    """A file that moved is followed: Soulseek files once sat in a folder of their own and soulseek.py moved them in
    with the rest (soulseek-moved.tsv); a FLAC became an AIFF (dj-converted.tsv); a song moved into another folder
    in the music folder (moved(), above). The notes kept per file here go along, so no track is listened to again and
    the decks' libraries are pointed at the new place instead of getting every track twice. Returns
    {where it is: where it was}."""
    was = {}
    for line in read(dir, "soulseek-moved.tsv").splitlines():
        old, _, new = line.partition("\t")
        if old and new:
            was[os.path.relpath(new, src)] = os.path.relpath(old, src)
    import swap  # a song's file swapped for a good copy (swap.py): the same song, its records and deck rows follow
    swaps = [(old, new) for old, new, *_ in swap.rows(dir) if old and new]
    swapped = {new: old for old, new in swaps
               if os.path.isfile(os.path.join(src, new)) and not os.path.lexists(os.path.join(src, old))}
    was.update(swapped)
    moved(dir, src)
    went = {}
    for old, new in usb_tidy.rows(dir, usb_tidy.MOVES):
        if os.path.isfile(os.path.join(src, new)) and not os.path.lexists(os.path.join(src, old)):
            went[new] = old
    was.update(went)
    turned = {}  # a FLAC that is now an AIFF (aiff.py), or back again: the same song under another name
    for line in read(dir, "dj-converted.tsv").splitlines():
        old, new = (line.split("\t") + [""])[:2]
        if old and new:
            turned[new] = old
    was.update({new: old for new, old in turned.items()
                if os.path.isfile(os.path.join(src, new)) and not os.path.lexists(os.path.join(src, old))})
    usbcopy.follow(dir, src)  # (what each USB got of it, and a copy he took off one, go along too)
    if not was:
        return was
    # a song can be converted and renamed between two looks here (Song?.flac -> Song?.aiff -> Song？.aiff): followed
    # back along every step to the name its notes are kept under
    # A copy swapped in and then converted (a damaged MP3 -> the good FLAC -> its AIFF, before any deck run saw the
    # FLAC) goes back past the swap too: the playlists, deck rows and tempo are still under the MP3's name, and the
    # cues and grid the swap moved over under the FLAC's (`also`, taken first: they are the newer).
    known = set()
    for name in (CACHE, WRITTEN):
        try:
            got = json.load(open(os.path.join(dir, name)))
        except (OSError, ValueError):
            continue
        if isinstance(got, dict):
            known |= set(got) if name == CACHE else {k for v in got.values() if isinstance(v, dict) for k in v}
    also = []
    if known:
        step = dict(turned)
        step.update({b: a for a, b in usb_tidy.rows(dir, usb_tidy.MOVES)})  # {a name: the one before it}
        for old, new in swaps:
            step.setdefault(new, old)
        through = {new for _, new in swaps}
        for new, old in was.items():
            seen, at, path = {new}, old, []
            while at not in known and at in step and step[at] not in seen and not os.path.lexists(os.path.join(src, at)):
                seen.add(at)
                path.append(at)
                at = step[at]
            if at in known and (at == old or not os.path.lexists(os.path.join(src, at))):
                # (never onto a song still here: a swap whose old file the Trash said no to isn't finished)
                was[new] = at
                if at != old:
                    also += [(new, p) for p in path]
                    if through & set(path):
                        swapped[new] = at

    def rename(name, inner=False):
        try:
            got = json.load(open(os.path.join(dir, name)))
        except (OSError, ValueError):
            return
        if not isinstance(got, dict):
            return
        changed = False
        for part in ([v for v in got.values() if isinstance(v, dict)] if inner else [got]):
            for new, old in [(n, o) for n, o in also if n in was] + list(was.items()):
                if old in part and new not in part:
                    part[new] = part.pop(old)
                    if isinstance(part[new], dict) and "path" in part[new]:  # (recognised.json keeps the full path too)
                        part[new]["path"] = os.path.realpath(os.path.join(src, new))
                    changed = True
        if changed:
            with open(os.path.join(dir, name + ".tmp"), "w") as f:
                json.dump(got, f, ensure_ascii=False, indent=0, sort_keys=True)
            os.replace(os.path.join(dir, name + ".tmp"), os.path.join(dir, name))
    def relist(name, keys, as_is=lambda r: r):  # the lists of songs aiff.py and details.py keep: a moved song is
        try:                                    # still one they have seen, so it isn't converted or filled in anew
            got = json.load(open(os.path.join(dir, name)))
        except (OSError, ValueError):
            return
        changed = False
        for k in keys:
            l = got.get(k) if isinstance(got, dict) else None
            for new, old in went.items() if isinstance(l, list) else ():
                if as_is(old) in l and as_is(new) not in l:
                    l[l.index(as_is(old))] = as_is(new)
                    changed = True
        if changed:
            with open(os.path.join(dir, name + ".tmp"), "w") as f:
                json.dump(got, f, ensure_ascii=False, indent=0)
            os.replace(os.path.join(dir, name + ".tmp"), os.path.join(dir, name))
    relist("aiff.json", ("before", "skip"))
    relist("mp3.json", ("kept",))  # a song you brought back to lossless stays so where it moved (mp3.py)
    relist("details.json", ("seen",), lambda r: os.path.splitext(r)[0])
    rename(CACHE)
    rename(tempo.NOTE)
    rename("grid-edits.json")  # (a beat grid you set, gridedit.py)
    import gridedit  # (an old row's grid kept for Use it: with its song, never left on the old name)
    gridedit.follow_older(dir, {old: new for new, old in [(n, o) for n, o in also if n in was] + list(was.items())},
                          set(swapped))
    rename(recognise.FILE)
    rename(WRITTEN, inner=True)
    rename(keeplists.FILE)  # (the row and lists each song had: keeplists.py)
    import cueedit  # (a cue edit still waiting goes along: the one a swap moved over, above all)
    cueedit.follow(dir, also + list(was.items()))
    every = was
    was = {n: o for n, o in every.items() if n not in swapped}  # (not to a copy that replaced it: a new file)
    with okmark.held(dir):
        rename(okmark.FILE)  # a song you marked OK stays OK where it moved (its "path" follows too)
    was = every
    # a name that was fixed stays fixed, with its undo (naming.py)
    naming.moved(dir, {new: old for new, old in was.items() if not os.path.lexists(os.path.join(src, old))})
    twins.moved(dir, {new: old for new, old in was.items() if not os.path.lexists(os.path.join(src, old))})
    rownames.moved(dir, was)  # (what each library showed, and names you typed there)
    return was


def listing(dir):
    """What SoundCloud says about each playlist track: [{url, title, uploader, genre, tags, playlist, index}]."""
    rows = []
    for line in read(dir, ".listing").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        rows.append({"url": r.get("webpage_url") or r.get("original_url") or "", "id": str(r.get("id") or ""),
                     "title": r.get("title") or "",
                     "uploader": r.get("uploader") or "", "genre": r.get("genre") or "", "tags": r.get("tags") or [],
                     "playlist": r.get("playlist_title") or r.get("playlist") or "",
                     "index": r.get("playlist_index") or len(rows) + 1})
    return rows


def liked_songs(dir, src):
    """The Spotify Liked Songs here (liked.py), by Soulseek's record of which link each file was got for:
    {rel: its place among your likes, the newest first}."""
    spot = {f"https://open.spotify.com/track/{i}": n for n, i in enumerate(liked.ids(dir))}
    out = {}
    for p in got_rows(dir, src) if spot else ():
        if len(p) >= 3 and p[0] in spot:
            out[os.path.relpath(os.path.realpath(p[2]), os.path.realpath(src))] = spot[p[0]]
    return out


def got_rows(dir, src):
    """Which link each file was got for: Soulseek's record, a free download's, a library copy that counts as the
    track (library.tsv, freedl.have), and each link whose copy was merged into another file of the same song
    (twins.py): that file stands for both. The first record of a file wins."""
    rows = [l.split("\t") for log in ("soulseek.tsv", "free.tsv", "library.tsv") for l in read(dir, log).splitlines()]
    return rows + [[link, "", os.path.join(src, keep)] for keep, links in twins.kept(dir).items() for link in links]


def pair(dir, src, rels, rows):
    """Which playlist track each file is: {rel: row}. Files got for a track by their record (link, name, file):
    Soulseek's (soulseek.tsv), a free download's (free.tsv) and a copy already in the library that counts as the
    track (library.tsv, freedl.have); the artist's own files by their name ("uploader - title"); then a title that
    only one file carries."""
    by_url = {r["url"]: r for r in rows}
    out = {}
    for p in got_rows(dir, src):
        if len(p) >= 3 and p[0] in by_url:
            out.setdefault(os.path.relpath(os.path.realpath(p[2]), os.path.realpath(src)), by_url[p[0]])
    names = {}
    for r in rows:
        names.setdefault(flat(r["uploader"] + " - " + r["title"]), r)
    left = []
    for rel in rels:
        if rel in out:
            continue
        r = names.get(flat(os.path.splitext(os.path.basename(rel))[0]))
        if r:
            out[rel] = r
        else:
            left.append(rel)
    used = {r["url"] for r in out.values()}
    for r in rows:
        t = flat(r["title"])
        if r["url"] in used or len(t) < 8:
            continue
        hits = [rel for rel in left if t in flat(os.path.basename(rel))]
        if len(hits) == 1:
            out[hits[0]] = r
            left.remove(hits[0])
    return {rel: r for rel, r in out.items() if rel in set(rels)}


def split_name(name):
    """'Artist - Title' from a file name, for files with nothing written inside."""
    a, sep, t = name.partition(" - ")
    return (a.strip(), t.strip()) if sep else ("", name.strip())


def library(dir, src):
    """Every track, ready for the decks and the page."""
    rels = tracks(dir, src)
    was = follow(dir, src)
    try:
        cache = json.load(open(os.path.join(dir, CACHE)))
    except (OSError, ValueError):
        cache = {}
    rows = listing(dir)
    note, mine = energy.load(dir), energy.picks(dir)  # each song's energy (energy.py), yours first
    fav, home, apart = liked_songs(dir, src), liked.folder(dir), options(dir)["likedApart"]
    counts = {os.path.relpath(os.path.realpath(p[2]), os.path.realpath(src))  # a library copy that counts as a
              for p in (l.split("\t") for l in read(dir, "library.tsv").splitlines()) if len(p) >= 3}  # track
    both = twins.kept(dir)  # (a file that is a Liked Song and a playlist track: the same song came in twice)
    can = [r for r in rels if r not in fav or r in counts or r in both]  # (a Liked Song is no playlist's track,
    # unless freedl.have found it is one, or it is a twin kept for both: then it is paired by that record)
    pairs = pair(dir, src, can, rows)
    # A file that lost its row this run (a listing cut short) keeps its last one while its link is still in the
    # playlist, so it never leaves its playlist on the decks for that (keeplists.py)
    keeplists.restore(dir, can, pairs, was)
    known = recognise.load(dir)  # what each track sounds like, when recognise.py has asked
    g = genres.load(dir)
    table = genres.table_of(g)
    named = naming.was(dir)  # the names a song went by before its name was fixed (naming.py)
    settled = tempo.load(dir)  # the tempo each song is shown and written with (tempo.py)
    tapped = tempo.taps(dir)  # your x2, /2 and Keep on the "check tempo" list
    came, lists_of = friend.load(dir), {}  # what was copied in from another USB (friend.py)
    for n, l in came_lists(dir).items():  # (and the SoundCloud playlists brought in, scimport.py)
        for r in l.get("rels", []):
            lists_of.setdefault(r, []).append(n)
    out = []
    for rel in rels:
        a, row = cache.get(rel, {}), pairs.get(rel)
        name = os.path.splitext(os.path.basename(rel))[0]
        artist, title = split_name(name)
        song = {"rel": rel, "key": row["url"] if row else "file:" + name,
                "title": a.get("title") or (row or {}).get("title") or title or name,
                "artist": a.get("artist") or artist or (row or {}).get("uploader") or "",
                "album": a.get("album", ""), "year": a.get("year", ""), "label": a.get("label", ""),
                "remixer": a.get("remixer", ""), "comment": a.get("comment", ""),
                "length": a.get("length", 0), "bitrate": a.get("bitrate", 0), "rate": a.get("rate", 0),
                "own_bpm": a.get("bpm", 0), "bpm2": a.get("bpm2", 0), "musical_key": a.get("key", ""),
                "tag_genre": a.get("genre", ""), "sc_genre": (row or {}).get("genre", ""),
                "mb_genres": (known.get(rel) or {}).get("genres") or [],
                "sounds_like": " - ".join(x for x in ((known.get(rel) or {}).get("names") or [["", ""]])[0] if x),
                "sc_tags": (row or {}).get("tags", []), "url": (row or {}).get("url", ""),
                "playlist": (row or {}).get("playlist", ""), "index": (row or {}).get("index", 0),
                "tagged": bool(a.get("title")), "named": named.get(rel) or {},
                "was": was.get(rel, "")}  # where this file sat before it was moved: the decks' libraries follow
        f = came["songs"].get(rel) or {}  # from another USB: its name, the playlists it was in there, and what that
        song.update(friend=f.get("from", ""), lists=lists_of.get(rel, []), anlz=f.get("anlz", ""),  # USB's rekordbox
                    friend_bpm=f.get("bpm", 0), friend_key=f.get("key", ""), cues=f.get("cues") or [])  # knew of it
        try:
            st = os.stat(os.path.join(src, rel))
            song["size"], song["mtime"] = st.st_size, int(st.st_mtime)
        except OSError:
            song["size"], song["mtime"] = 0, 0
        # The Crate's own analysis (beat grid, waveforms: dj_analyze.py), which goes onto the USB with the song
        gid = a.get("grid_id", "") if isinstance(a.get("grid"), dict) and a["grid"].get("v") == dj_analyze.GRID_VERSION else ""
        song.update(own_grid=a["grid"] if gid else None, grid_dir=os.path.join(dir, dj_analyze.GRIDS, gid) if gid else "",
                    bpm3=a.get("bpm3", 0))
        dat = os.path.join(song["grid_dir"], "ANLZ0000.DAT") if gid else ""
        song["grid_anlz"] = dat if dat and os.path.isfile(dat) else ""
        # rekordbox's or a deck's analysis, else The Crate's: the beat grid tempo.py settled on
        song["genres"], song["from"] = genres.decide(song, g, table)
        f, song["octave"] = tempo.octave(song, tapped, g.get("was"))  # double or half, by your tap or the main genre
        song["own_grid"], song["tap"] = tempo.fold(song["own_grid"], f), f
        song["bpm"], song["bpm_from"] = tempo.said(settled, song)
        if song["bpm_from"] == "grid" and song["own_grid"]:  # (a tap just now: shown at once, before tempo.py runs)
            song["bpm"] = float(song["own_grid"]["bpm"])
        song["grid"] = tempo.plays(settled, song)  # (rekordbox's grid, where it's the one)
        song["check"] = tempo.check(song)
        song["heard"] = genres.heard(song)
        if rel in fav or (home and rel.startswith(home + os.sep)):  # one of your Spotify Liked Songs
            song["liked"] = fav.get(rel, len(fav))
            if apart and not row and not (song["from"] == "your pick" and song["genres"]):  # not filed yet: on its own list
                song.update(apart=True, guess=song["genres"], genres=[], **{"from": ""})  # only, till you pick
        song["energy"], song["energy_yours"] = energy.rating(note, mine, rel, song.get("comment"), song.get("was"))
        song["energy_tag"] = energy.tag(song["energy"])  # (for the decks' Comment field: energy.comment)
        out.append(song)
    guesses = genres.by_artist(out)
    for song in out:  # no label places it: what its makers' other songs are (genres.by_artist)
        guess = guesses.get(song["rel"])
        if not guess:
            continue
        if song.get("apart"):
            song["guess"] = [guess]
            continue
        song["genres"], song["from"] = [guess], genres.ARTIST
        f, song["octave"] = tempo.octave(song, tapped, g.get("was"))
        song["own_grid"], song["tap"] = tempo.fold(song["own_grid"], f / (song["tap"] or 1)), f
        song["bpm"], song["bpm_from"] = tempo.said(settled, song)
        if song["bpm_from"] == "grid" and song["own_grid"]:
            song["bpm"] = float(song["own_grid"]["bpm"])
        song["grid"] = tempo.plays(settled, song)
        song["check"] = tempo.check(song)
    out.sort(key=lambda s: (s["artist"].lower(), s["title"].lower()))
    return out


def came_lists(dir):
    """The playlists the decks get besides yours: the ones copied in from another USB (friend.py), then the
    SoundCloud playlists brought in (scimport.py), each under SoundCloud's own title (" (SoundCloud)" after it when
    a list from another USB already has that name). {name: {"rels": [...]}}"""
    out = dict(friend.load(dir)["lists"])
    try:
        import scimport
        for name, l in scimport.lists(dir).items():
            out[name + " (SoundCloud)" if name in out else name] = l
    except Exception as e:  # never silent: the page shows the last lines of dj.log
        log(dir, f"LIST PROBLEM: the SoundCloud playlists brought in couldn't be read ({e!r})"[:300])
    return out


def list_id(dir, name, came=None):
    """What a playlist is kept under in the options, the same after a rename: yours (myplaylists.py) by its id, one
    from SoundCloud by its link (never the link itself: a private one opens it), any other by its name."""
    import myplaylists
    if name.startswith(myplaylists.MINE_PREFIX):
        own = name[len(myplaylists.MINE_PREFIX):]
        return next(("mine " + str(p["id"]) for p in myplaylists.load(dir)["lists"] if p.get("name") == own), name)
    url = ((came_lists(dir) if came is None else came).get(name) or {}).get("url")
    return "came " + hashlib.sha1(url.encode()).hexdigest()[:16] if url else name


def kept_songs(dir, src, songs=None):
    """The songs of the playlists set to "Keep its cues as they are" (cueKeep): no redo and no drop layout goes on one
    that has cues."""
    import myplaylists
    want = set(options(dir)["cueKeep"])
    if not want:
        return set()
    songs, came = library(dir, src) if songs is None else songs, came_lists(dir)
    lists = playlists(songs, genres.load(dir), came, layout.load(dir)["other"], liked.folder(dir))
    return {s["rel"] for n, items in lists if list_id(dir, n, came) in want for s in items} | \
        {r for i, _, rels in myplaylists.deck(dir, songs, remember=False, all=True) if f"mine {i}" in want for r in rels}


def spelt_as(songs, mine):
    """Your playlists [(id, name, [rels])] with each path as the library spells it: the store keeps one form (NFC),
    and each deck finds a song by the library's own path, so a name in the other form (NFD) would drop out."""
    spelt = {unicodedata.normalize("NFC", s["rel"]): s["rel"] for s in songs}
    return [(i, n, [spelt.get(unicodedata.normalize("NFC", r), r) for r in rels]) for i, n, rels in mine]


def playlists(songs, g, came=None, other=None, liked_name=""):
    """The playlists the decks get, in order: [(name, [songs])]. All inside one "The Crate" folder there.
    came: the playlists copied in from another USB (friend.py's record): {name: {"rels": [...]}}.
    other: the genres that aren't EDM (layout.py's, unless you changed them).
    liked_name: what the list of your Spotify Liked Songs is called (their folder's name). One you haven't given a
    genre ("apart") is on that list and "All songs" only."""
    free = [s for s in songs if not s.get("apart")]
    lists = [("All songs", songs), ("Newest 50", sorted(free, key=lambda s: -s["mtime"])[:50])]
    mine = list(dict.fromkeys(s["playlist"] for s in songs if s["playlist"]))
    if len(mine) > 1:  # every SoundCloud playlist of yours in one, playlist after playlist
        spot = {n: i for i, n in enumerate(mine)}
        lists.append((SOUNDCLOUD, sorted((s for s in songs if s["playlist"]),
                                         key=lambda s: (spot[s["playlist"]], s["index"]))))
    for name in mine:
        lists.append((name, sorted((s for s in songs if s["playlist"] == name), key=lambda s: s["index"])))
    fav = sorted((s for s in songs if "liked" in s), key=lambda s: (s["liked"], -s["mtime"]))
    if fav:  # as on Spotify: the newest like first
        lists.append((liked_name or liked.DEFAULTS["folder"], fav))
    by = {s["rel"]: s for s in songs}
    for name, l in (came or {}).items():  # in the order they had on the other USB
        items = [by[r] for r in l.get("rels", []) if r in by]
        if items:
            lists.append((name, items))
    cfg = {"other": layout.OTHER if other is None else other}
    for name, items in ((EDM_ALL, [s for s in songs if layout.edm(s["genres"], cfg)]),  # then genre by genre
                        (REST_ALL, [s for s in songs if s["genres"] and not layout.edm(s["genres"], cfg)])):
        if items:
            lists.append((name, items))
    order = {n: i for i, n in enumerate(g["list"])}
    used = sorted({x for s in songs for x in s["genres"]}, key=lambda n: (order.get(n, 999), n.lower()))
    for name in used:
        lists.append((name, [s for s in songs if name in s["genres"]]))
    none = [s for s in free if not s["genres"]]
    if none:
        lists.append((genres.NONE, none))
    seen, out = set(), []
    for name, items in lists:  # two lists can't share a name on the decks
        n = name
        while n.lower() in seen:
            n += " (genre)" if name in used else " (2)"
        seen.add(n.lower())
        out.append((n, items))
    return out


def analyse(dir, src, volumes=None):
    """Tempo and key for tracks not listened to yet. Skipped, with one line in the log, when the private Python
    isn't there."""
    if not os.path.exists(PY):
        log(dir, "no tempo/key yet: the analyser isn't set up on this Mac (dj-setup.sh; the decks analyse on load meanwhile)")
        return
    follow(dir, src)  # a moved file keeps the tempo and key it already has
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run([PY, os.path.join(here, "dj_analyze.py"), src, os.path.join(dir, CACHE), *([volumes] if volumes else [])],
                       input="\n".join(tracks(dir, src)) + "\n", capture_output=True, text=True)
    done = [l for l in r.stdout.splitlines() if re.match(r"\d+/\d+ ", l)]
    if done:
        log(dir, f"listened to {len(done)} new track{'s' if len(done) != 1 else ''} (tempo and key)")
    again = [l for l in r.stdout.splitlines() if re.match(r"again \d+/\d+ ", l)]
    if again:
        log(dir, f"counted the tempo a second time on {len(again)} track{'s' if len(again) != 1 else ''}")
    grid = [l for l in r.stdout.splitlines() if re.match(r"grid \d+/\d+ ", l)]
    if grid:
        log(dir, f"drew the beat grid and waveforms of {len(grid)} track{'s' if len(grid) != 1 else ''} (ready for the USB)")
    unsure = sum(1 for l in r.stdout.splitlines() if re.match(r"(grid )?\d+/\d+  \S+  \S+  -  ", l))
    if unsure:
        log(dir, f"ANALYSER PROBLEM: no beat grid for {unsure} track{'s' if unsure != 1 else ''} (the decks analyse "
                 f"{'them' if unsure != 1 else 'it'} on load)")
    if r.returncode:
        log(dir, "ANALYSER PROBLEM: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])


def grids(dir, src, songs, stick, usb, follow=False):
    """The beat grids you set in the Cue Editor (gridedit.py, through the private Python), written into rekordbox on
    this Mac, the USB's rekordbox library, Engine DJ and Serato; a grid moved since in one of them is the newest
    edit and goes everywhere. With the USB in, every other song's grid is the main app's in every app there
    (Options: Main app; gridedit.carry). Quietly nothing when there's nothing to do, or no private Python."""
    if not os.path.exists(PY) or (not stick and not os.path.exists(os.path.join(dir, "grid-edits.json"))):
        return
    at = label(dir, stick, follow, base="grids") if stick else ""  # (its baselines under its lasting name)
    if stick and at is None:  # (its grid notes couldn't be moved to its lasting name yet: its grids wait, the Mac's go)
        log(dir, f'GRID PROBLEM on "{usb}": the notes of its beat grids couldn\'t be moved to its lasting name yet, so '
                 "the USB's grids wait for the next run")
        stick = ""
    job = {"dir": dir, "src": src, "usb": stick, "songs": songs, **({"follow": True} if follow else {}),
           **({"label": at, "main": options(dir)["mainApp"]} if stick else {})}
    where = f'on "{usb}"' if stick else "on this Mac"
    try:
        r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gridedit.py")],
                           input=json.dumps(job), capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, f"GRID PROBLEM {where}: took over 15 minutes and was stopped")
        return
    if r.returncode:
        log(dir, f"GRID PROBLEM {where}: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
    for line in r.stdout.strip().splitlines():
        log(dir, line.replace("PROBLEM:", f"GRID PROBLEM {where}:")[:300])


def grid_check(dir, src, songs, stick, usb, follow=False):
    """After the USB was written: which songs' beat grids aren't the same in every app on it (gridedit.check, read
    only), for the page's one-line chip; its button sends to the decks again, which matches them."""
    if not os.path.exists(PY) or not stick:
        return
    at = label(dir, stick, follow, base="grids")
    if at is None:
        return
    job = {"dir": dir, "src": src, "usb": stick, "songs": songs, "check": True, "label": at,
           "main": options(dir)["mainApp"]}
    try:
        r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gridedit.py")],
                           input=json.dumps(job), capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        log(dir, f'GRID PROBLEM on "{usb}": the check of its beat grids took over 10 minutes and was stopped')
        return
    except Exception as e:  # (a check only: the run goes on, and says so)
        log(dir, f'GRID PROBLEM on "{usb}": the check of its beat grids couldn\'t run: {e!r}'[:300])
        return
    if r.returncode:
        log(dir, f'GRID PROBLEM on "{usb}": ' + (r.stderr.strip().splitlines() or ["the check stopped"])[-1][:300])
    for line in r.stdout.strip().splitlines():
        log(dir, line[:300])


def settle(dir, src, songs, stick, follow=False):
    """Each song's tempo, from the best source there is (tempo.py, through the private Python: rekordbox's library
    needs pyrekordbox), put onto the songs here. Without the private Python nothing has counted a tempo at all."""
    if not os.path.exists(PY):
        return
    if follow:  # (a USB you keep up to date only follows: the tempos Main's run settled go on it, never its own)
        return said_tempos(dir, songs)
    job = {"dir": dir, "src": src, "usb": stick, "songs": songs}
    try:
        r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tempo.py")],
                           input=json.dumps(job), capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, "TEMPO PROBLEM: took over 15 minutes and was stopped; the tempos are as they were")
        return
    if r.returncode:
        log(dir, "TEMPO PROBLEM: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
    elif r.stdout.strip():
        log(dir, r.stdout.strip().splitlines()[-1])
    said_tempos(dir, songs)


def said_tempos(dir, songs):
    note = tempo.load(dir)
    for s in songs:
        s["bpm"], s["bpm_from"] = tempo.said(note, s)
        s["grid"] = tempo.plays(note, s)
        s["check"] = tempo.check(s)


def run(dir, src, volumes="/Volumes", wait=False):
    """One at a time. A run asked for while another is going is not lost: it leaves a note (.dj-again) and the one
    in flight goes round once more when it's done, so an edit made mid-run still reaches the decks. With wait, this
    one stays until that is done (the USB must not be ejected under a library being written). No wait is forever
    (decklock.WAIT): one that runs out says so in dj.log, returns False and hands its run on (decklock.hand_off):
    whatever held the libraries (a USB backup, a health step) starts it as it lets go, unless a deck run went round
    for its note meanwhile."""
    again = os.path.join(dir, ".dj-again")
    open(again, "w").close()
    path = os.path.join(dir, ".dj.lock")
    try:
        lock = decklock.acquire(path, exclusive=True, wait=0)
    except decklock.Busy:
        with open(path, "a") as probe:
            if not wait and not reading(probe):
                return None
        try:
            lock = decklock.acquire(path, exclusive=True, what="A deck run")
        except decklock.Busy:
            decklock.hand_off(dir, src, volumes)
            try:  # (it may have been let go just before the note was there: then nobody else would see it)
                lock = decklock.acquire(path, exclusive=True, wait=0)
            except decklock.Busy:
                return False
    mark = None
    try:
        said = starter.waits(dir, os.environ.get(usbroles.PRESS, ""))  # (Set it up: until Go on What will change)
        if said:
            log(dir, said)
            if os.path.exists(again):
                os.remove(again)
            return None
        if safesync.paused(dir):  # (after an Undo: the automatic syncs wait for your press, a day at most)
            if not os.environ.get(usbroles.PRESS):
                log(dir, "sync waits after your Undo: Send to decks syncs again")
                if os.path.exists(again):
                    os.remove(again)
                return None
            safesync.resume(dir)
        try:  # (every sync's restore point: Sync history's Undo)
            mark = safesync.begin(dir, volumes)
        except Exception as e:
            log(dir, f"SYNC HISTORY PROBLEM: {e!r}"[:300])
        first, began, last = True, 0.0, None  # (last: how the latest pass to Main went; None: none went)
        while os.path.exists(again):
            if not first:  # (Set it up may hold the syncs since the last pass: each pass asks again)
                said = starter.waits(dir, os.environ.get(usbroles.PRESS, ""))
                if said:
                    log(dir, said)
                    os.remove(again)
                    break
            os.remove(again)
            began = time.time()
            n = len(SAID)  # (what this pass to Main says: Set it up's line, below)
            if first and os.environ.get("CRATE_USB"):  # usb.sh's run for its one stick
                got = once(dir, src, volumes)
                if os.environ.get("CRATE_USB_KEEP") != "1":
                    last = outcome(got, SAID[n:])
            else:  # the whole update: a run asked for meanwhile (the note) may be anyone's, so it always goes to all
                # (never under the stick usb.sh started on: each one is pinned by its own id, in once(), so Main
                # and every kept stick get the edit, not only the one this run began for)
                with usbroles.pin("", ""):
                    got = once(dir, src, volumes, usb=usbroles.main_name(dir, volumes), keep=False)
                    last = outcome(got, SAID[n:])
                    for name, _ in usbroles.kept(dir, volumes):  # then each USB you keep up to date that's plugged in
                        once(dir, src, volumes, usb=name, keep=True)
            first = False
        else:  # (all the way round: Set it up's send is done even when nothing needed changing, and only when
            try:  # nothing was left out: no problem said, no USB skipped, no DJ app open)
                if last is not None:  # (a run only for a USB you keep up to date: not Set it up's send)
                    starter.ran(dir, began, last["why"], last["open"], last["fix"])
            except OSError as e:
                log(dir, f"SET IT UP PROBLEM: {e!r}"[:300])
        try:  # what waits for rekordbox to close: one notice, and "USB ready" once it's all there (waiting.py)
            usb = usbroles.main_name(dir, volumes)
            waiting.told(dir, rb_open(), plugged=bool(usb and os.path.isdir(os.path.join(volumes, usb))))
        except Exception as e:
            log(dir, f"REKORDBOX notice PROBLEM: {e!r}"[:300])
    finally:
        try:
            safesync.end(dir, mark, volumes)
        except Exception as e:
            log(dir, f"SYNC HISTORY PROBLEM: {e!r}"[:300])
        decklock.release(lock)
    return None


def rb_open():
    try:  # (only pgrep's 1 says it isn't running: any other answer can't tell, so as if open)
        return subprocess.run(["/usr/bin/pgrep", "-x", "rekordbox"], capture_output=True).returncode != 1
    except OSError:
        return True


def reading(lock):
    """The lock is held only by a USB backup reading the libraries (backup.py holds it shared), not by another run:
    no run is going that would pick up .dj-again, so this one waits for the backup instead of leaving."""
    try:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return False
    fcntl.flock(lock, fcntl.LOCK_UN)
    return True


def busy(dir):
    """True while a run is going (the page says so)."""
    if decklock.holding(os.path.join(dir, ".dj.lock")) == "ex":  # (this very process's run)
        return True
    try:
        with open(os.path.join(dir, ".dj.lock"), "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return not reading(lock)
        return False
    except OSError as e:
        return isinstance(e, BlockingIOError)


def convert(dir, src):
    """FLACs that arrived since last time become AIFFs (aiff.py): the same sound, in a file every deck plays. Not while
    a sync is still getting songs, except as that sync's own last step."""
    try:
        pid = int(read(dir, ".running").strip() or 0)
        os.kill(pid, 0) if pid else None
    except (ValueError, ProcessLookupError):
        pid = 0
    except OSError:
        pass
    if (pid and not os.environ.get("CRATE_FINAL") and os.getppid() != pid) or not os.path.exists(PY):
        return
    here = os.path.dirname(os.path.abspath(__file__))
    for job, name in (("aiff.py", "AIFF"), ("mp3.py", "MP3"), ("details.py", "DETAILS"), ("naming.py", "NAMES"),
                      ("credit.py", "NAMES")):
        # then MP3s (when switched on: mp3.py), then their missing cover and details, then a name that looks off
        # (naming.py: written when sure), and last the maker's credit in the artist (credit.py: a new MP3 made from
        # a WAV's own notes gets it too)
        r = subprocess.run([PY, os.path.join(here, job), "auto", dir, src], capture_output=True, text=True)
        if r.returncode:
            log(dir, f"{name} PROBLEM: {(r.stderr.strip().splitlines() or ['it stopped'])[-1]}"[:300])


HELD = ".usb-held"  # how many songs wait to move on the USB until rekordbox closes (told once per change)


def place(dir, songs, stick, usb="", file=False, rb=None):
    """Marks each song with where it sits on the USB ("at"), for the decks' libraries there. file: first every song
    is filed into the folder the chosen layout gives it (layout.py: one folder, or by genre), inside The Crate's own
    folder only. Not while rekordbox is open (rb: whether it is; asked when None): it keeps the USB's library open
    and can't follow a song that moves, so the move waits until it closes."""
    if not stick:
        return
    dest = fold.folder(stick)
    try:
        if file:
            cfg = layout.load(dir)
            held = [] if (rb_open() if rb is None else rb) else None
            moved, stuck, twice, at = layout.arrange(dest, songs, cfg, d=dir, held=held)
            said = layout.say(moved, stuck, twice, cfg["mode"] == "flat")
            if said:
                log(dir, f'USB "{usb}": {said}')
            n, told = len(held or ()), read(dir, HELD).strip()
            if str(n) != (told or "0"):  # once per change, not every run
                if n:
                    log(dir, f'USB "{usb}": {n} song{"s wait" if n != 1 else " waits"} to move into {"their" if n != 1 else "its"} '
                             f"folder until rekordbox is closed (rekordbox can't follow a song that moves while it's open)")
                with open(os.path.join(dir, HELD), "w") as f:
                    f.write(str(n))
            said = layout.all_songs(dest, at, cfg, ok=usb_ask.allows(dir, stick, "one"), usb=stick)[2]  # "All songs"
            if said:
                log(dir, f'USB "{usb}": {said}')
        else:
            at = layout.places(dest, [s["rel"] for s in songs])
    except Exception as e:  # never silent: the page shows the last lines of dj.log
        log(dir, f'USB PROBLEM on "{usb}": {e}')
        return
    for s in songs:
        s["at"] = at.get(s["rel"], s["rel"])
        if not os.path.isfile(os.path.join(dest, s["at"])):  # renamed or moved by hand: where the record found it
            s["at"] = usbcopy.where(dir, dest, s["rel"]) or s["at"]


def engine_due(dir, uid):
    """Your press reached this USB (uid) while Engine DJ was open, and it's closed now: this run writes it, as your
    press (autodecks.hold). While Engine DJ is still open, it waits as before."""
    if not uid or uid not in autodecks.held(dir):
        return False
    import usbsongs
    return not usbsongs.running("engine")


def once(dir, src, volumes, usb=None, keep=None):
    """One deck update: the Mac's DJ apps, and the USB this run is for: your main USB (usbroles.py, known by its id,
    never its name), or usb: a USB you keep up to date (keep: it only follows, it is never where an edit comes
    from, so an older stick can never bring an old cue or genre back)."""
    keep = os.environ.get("CRATE_USB_KEEP") == "1" if keep is None else keep
    usb = usbroles.target(dir, volumes) if usb is None else usb
    stick = os.path.join(volumes, usb) if usb and os.path.isdir(os.path.join(volumes, usb)) else ""
    uid = usbroles.which(dir, stick, volumes)[0] if stick else ""
    sent = os.environ.get(usbroles.PIN, "")  # (the stick usb.sh started on: this run is for it alone)
    if sent and stick and uid != sent:
        log(dir, f'USB "{usb}" changed since this run started (another stick under its name): left alone')
        stick = ""
    uid, lost = sent or uid, bool(usb) and not stick
    # Every check in this run, and in each program it starts, is for this very stick (usbroles.pin): one swapped in
    # under its name while the songs were converted or analysed is left alone
    why = yourwork.safe_copies(dir, stick, rb_open)  # before anything is written: all of rekordbox's library, copied
    if why:
        os.environ[yourwork.HOLD] = "1"
        if why != "open":
            log(dir, f"REKORDBOX PROBLEM: {why}")
    try:
        with usbroles.pin(uid, ("keep" if keep else "main") if uid else ""):
            got = _once(dir, src, volumes, usb, keep, stick)
    finally:
        os.environ.pop(yourwork.HOLD, None)
    if got is not None and lost and not got["why"]:
        got.update(why="Plug your USB back in", fix="")
    return got


def _once(dir, src, volumes, usb, keep, stick):
    """Returns what Main's pass left out (None for a USB you keep up to date): {"why": in plain words, "fix": "ok"
    when its OK is what it waits for}. A problem a writer said is in its lines (dj.outcome reads them)."""
    out = {"why": "", "fix": ""}

    def skip(why, fix=""):
        if not out["why"]:
            out.update(why=why, fix=fix)
    # Main's run is for Main itself (by its id): a USB you keep up to date that's under Main's last name is not it
    if stick and not usbroles.guard(dir, stick, "The deck update", volumes, role="keep" if keep else "main"):
        stick = ""
        skip("Plug your USB back in")
    me = os.environ.get(usbroles.PIN, "")  # (this stick's id: once() pins it)
    if stick and not usbroles.may_sync(dir, stick, volumes) and not engine_due(dir, me):  # (Auto sync off for it:
        stick = ""  # only your press writes it; the Mac's own libraries still go, and its changes wait for that press,
        # as if it were out. One your press reached while Engine DJ was open goes at the first run once it's closed)
        skip("Your USB wasn't updated")
    gen, start = None if keep else autodecks.gen(dir), len(SAID)  # (the changes this run carries: autodecks.py)
    if stick and not usb_ask.ready(dir, stick):  # it has things on it already: nothing there changes before your OK
        if "waiting for your OK" not in (read(dir, "dj.log").splitlines() or [""])[-1]:
            log(dir, f'USB "{usb}" already has things on it: waiting for your OK on the page')
        stick = ""
        skip("Your USB needs your OK", "ok")
    if keep and not stick:
        return
    ready = bool(stick)  # (the USB part is going ahead: Main in, its OK given)
    if stick:  # (before anything here writes the USB's Engine library: when a deck last changed each song's cues)
        try:
            engineseen.note(dir, stick)
        except Exception as e:
            log(dir, f'USB PROBLEM on "{usb}": its Engine library couldn\'t be read ({e})')
    if not keep:
        waiting.begin(dir, usb if stick else "")  # (what waits for rekordbox to close is this stick's, from this run)
    if stick:  # The Crate's folder goes where you chose on the page (place.py); the decks' rows follow it below
        try:
            said = fold.move(stick)
            if said:
                log(dir, f'USB "{usb}": {said}')
        except OSError as e:
            log(dir, f'USB PROBLEM on "{usb}": The Crate\'s folder couldn\'t be moved ({e})')
    follow(dir, src)  # a song whose file moved on the Mac is noted first: the USB moves its copy too
    if stick:  # first, so it's right away: a song you threw back leaves the USB too (usb.sh does this as well)
        try:
            said = usb_tidy.say(*usb_tidy.tidy(dir, src, fold.folder(stick)))
            if said:
                log(dir, f'USB "{usb}": {said}')
        except Exception as e:  # never silent: the page shows the last lines of dj.log
            log(dir, f'USB PROBLEM on "{usb}": {e}')
    for step in (better, friend.prune):
        try:
            step(dir, src)
        except Exception as e:  # never silent: the page shows the last lines of dj.log
            log(dir, f"COPY PROBLEM: {e!r}"[:300])
    def gone():  # after a long step (converting, analysing): still that very stick? Else the USB is left alone
        return bool(stick) and not usbroles.guard(dir, stick, "The deck update", volumes, role="keep" if keep else "main")
    convert(dir, src)
    analyse(dir, src, volumes)
    fetched_names(dir, src)  # a file fetched from elsewhere takes the playlist's name inside it, not its own tags
    songs = library(dir, src)
    try:  # the same song come in twice (SoundCloud and Spotify, say): one file, on both lists (twins.py)
        if twins.run(dir, src, songs, say=lambda m: log(dir, m)):
            songs = library(dir, src)
    except Exception as e:  # never silent: the page shows the last lines of dj.log
        log(dir, f"TWINS PROBLEM: {e!r}"[:300])
    if gone():
        if keep:
            return
        stick = ""
        skip("Plug your USB back in")
    place(dir, songs, stick)  # where each sits on the USB now: its library there is read by that
    grids(dir, src, songs, stick, usb, follow=keep)  # a beat grid you set in the Cue Editor: into every library first
    settle(dir, src, songs, stick, follow=keep)  # whose tempo each song goes by: rekordbox's, a deck's, or an agreed count
    if gone():  # (before its genres are read, and before anything on it is filed)
        if keep:
            return
        stick = ""
        skip("Plug your USB back in")
    there = seen(dir, src, songs, stick) if not keep else {}
    if gone():  # (seen() reads for minutes: still that very stick before its genres count and anything on it is filed)
        if keep:
            return
        stick, there = "", {k: v for k, v in there.items() if "@" not in k}
        skip("Plug your USB back in")
    if not keep and adopt(dir, songs, there):  # a genre you changed on the decks' side is now your pick
        songs = library(dir, src)
    # What the USB's decks get: not the songs you took off it (Remove from USB), and still the ones you took off
    # the Mac only (Remove from Mac), as long as their file is on it (removed.py)
    removed.follow(dir, src)
    have = {unicodedata.normalize("NFC", s["rel"]) for s in songs}  # a kept song whose file is back (Put Back): once
    off, kept = removed.off_usb(dir), [s for s in removed.kept(dir) if unicodedata.normalize("NFC", s["rel"]) not in have] if stick else []
    place(dir, songs + kept, stick, usb, file=True)  # then each into its folder (a song whose genre changed moves)
    kept = [s for s in kept if os.path.isfile(os.path.join(fold.folder(stick), s.get("at") or s["rel"]))] if stick else []
    try:  # which file each track of a SoundCloud playlist brought in is (scimport.py), before the lists are made
        import scimport
        scimport.settle(dir, src, songs)
    except Exception as e:
        log(dir, f"LIST PROBLEM: the SoundCloud playlists brought in couldn't be matched ({e!r})"[:300])
    try:  # your own playlists (myplaylists.py): songs that came in take their places; their own deck folder
        import myplaylists
        myplaylists.fill(dir, src, songs)
        mine = spelt_as(songs + kept, myplaylists.deck(dir, songs))  # (a Smartlist: filled from its rules)
    except Exception as e:  # (None: each deck's folder of them is left exactly as it is, never emptied)
        mine = None
        log(dir, f"LIST PROBLEM: your playlists couldn't be read ({e!r})"[:300])
    lists = playlists(songs, genres.load(dir), came_lists(dir), layout.load(dir)["other"], liked.folder(dir))
    deck = [s for s in songs if unicodedata.normalize("NFC", s["rel"]) not in off] + kept
    deck_lists = playlists(deck, genres.load(dir), came_lists(dir), layout.load(dir)["other"],
                           liked.folder(dir)) if off or kept else lists
    on_deck = {unicodedata.normalize("NFC", s["rel"]) for s in deck}
    deck_mine = None if mine is None else [(i, n, [r for r in rels if unicodedata.normalize("NFC", r) in on_deck])
                                           for i, n, rels in mine]
    try:  # a SoundCloud list never loses songs it still has in one run (a listing cut short): held, said loudly
        lists, (deck_lists,) = keeplists.hold(dir, src, songs, lists, [(deck_lists, deck)], SOUNDCLOUD,
                                              rows=listing(dir), say=lambda m: log(dir, m))
    except Exception as e:  # never silent: the page shows the last lines of dj.log
        log(dir, f"LIST PROBLEM: the check that keeps playlists from shrinking stopped ({e!r})"[:300])
    # Every library's rows follow each song's name, unless you typed the name there yourself (rownames.py)
    shown, left = names_seen(dir, src, songs, deck, stick)
    try:
        todo = rownames.plan(dir, songs, shown)
    except Exception as e:  # never silent; the rows then follow only names fixed on the page, as before
        todo = {}
        log(dir, f"NAMES PROBLEM: {e!r}"[:300])
    lib = lambda kind: todo.get(rownames.key(kind, stick, dir)) if stick else None  # (per stick, usbcopy.ident)
    wrote = held = False
    if stick:
        import engine
        said = None
        try:
            said = engine.write(stick, rownames.ahead(deck, lib("engine")), deck_lists, os.path.join(dir, "dj-backups"),
                                deck_mine)
            if said:
                wrote = True
                log(dir, f'Engine DJ on "{usb}": {said}')
        except Exception as e:  # never silent: the page shows the last lines of dj.log
            wrote = True
            log(dir, f'ENGINE PROBLEM on "{usb}": {e}')
        # Engine DJ open on this Mac, on a USB only your press writes: that press is kept for it until a run writes
        # its Engine library (autodecks.hold: no retry loop, the run when Engine DJ closes), and Main's changes wait
        held = said == engine.OPEN and bool(me) and not usbroles.may_sync(dir, stick, volumes, press="")
        if me:
            try:
                autodecks.hold(dir, me, on=held)
            except OSError as e:
                log(dir, f"DECKS PROBLEM: {e!r}"[:300])
    if stick:  # Serato's crates on the USB: small files of its own, beside the songs
        import serato
        try:
            said = serato.write(stick, deck, deck_lists, dir, src, deck_mine)
            if said:
                log(dir, f'Serato on "{usb}": {said}')
        except Exception as e:
            log(dir, f'SERATO PROBLEM on "{usb}": {e}')
    wrote = rekordbox(dir, src, rownames.ahead(songs, todo.get("rekordbox")), lists, left, mine) or wrote
    for kind in otherdj.active(dir) if not keep else ():  # Traktor, VirtualDJ on this Mac: installed, switched on
        try:  # (songs, playlists, a grid, BPM or key where it has none; backed up, never while it's open)
            said = otherdj.write_library(kind, otherdj.library(kind), dir, src, songs, lists, mine,
                                         os.path.join(dir, "dj-backups"))
            up = otherdj.NAMES[kind].upper() + " PROBLEM"
            if said or any(up in l for l in read(dir, "dj.log").splitlines()[-6:]):  # (one that stood: put right)
                log(dir, f"{otherdj.NAMES[kind]}: {said or 'up to date'}")
        except Exception as e:  # never silent: the page shows the last lines of dj.log
            log(dir, f"{otherdj.NAMES[kind].upper()} PROBLEM: {e}"[:300])
    if stick:  # after the Mac's library: a track rekordbox knows takes its beat grid and waveform along
        rekordbox_usb(dir, src, rownames.ahead(deck, lib("rekordbox-usb")), deck_lists, stick, usb, deck_mine)
        grid_check(dir, src, songs, stick, usb, follow=keep)  # every app on the USB on the same beat (the page's chip)
    o = options(dir)  # (each yours to switch off on the page)
    if (stick and (o["cues"] or o["smartCues"] != "off")) or (o["cues"] and not keep and otherdj.active(dir)) or \
            smart_due(dir, src, songs, o["smartCues"], o["smartBars"], o["smartLook"], bool(stick)):
        if stick and o["smartCues"] != "off":  # (before smart cues are worked out again once: your cues taught first)
            relearn(dir, src, songs)
        cues(dir, src, stick, usb, [s["rel"] for s in songs], smart=o["smartCues"], keep=o["cues"],
             bars=o["smartBars"], look=o["smartLook"], follow=keep)  # last: every
        # library has its songs by now. Without the USB, only while smart cues have songs or edits to do
    # read again after any write (the USB's rekordbox library is written whenever the stick is in), so a genre The
    # Crate wrote is never taken for one you typed there
    if not keep:
        remember(dir, seen(dir, src, songs, stick) if wrote or stick else there)
        try:  # (the playlists the decks have now: the next "What will change" counts from them)
            safesync.lists_sent(dir, deck_lists if stick else lists, deck_mine if stick else mine)
        except Exception as e:
            log(dir, f"SYNC HISTORY PROBLEM: {e!r}"[:300])
    if shown:  # what each library shows now: a row showing something else next time was typed there
        after = names_seen(dir, src, songs, deck, stick)[0]
        rownames.remember(dir, after)
        sent = sum(1 for v in todo.values() for t in v.values() if t["follow"])
        still = {k: n for k, n in rownames.count(songs, after).items() if n}
        if sent or still:
            log(dir, f"Names: {sent} rows asked to show the song's own name; still another name (yours, or "
                     f"waiting for rekordbox to close): {still or 'none'}")
    # How the USB's part went: Main's changes count as done only once Main itself took them all, with no writer
    # saying a problem (autodecks.py); a USB you keep up to date only says a problem
    # (and Main is still here, the same stick, still yours to change: else what it was due stays waiting)
    ready = ready and not keep and not held and usbroles.allowed(dir, stick, volumes, "main") and \
        usb_ask.ready(dir, stick)
    try:
        autodecks.result(dir, gen, ok=ready, why=autodecks.problems("\n".join(SAID[start:])),
                         who=os.environ.get(usbroles.PIN, "") if keep else "")
    except OSError as e:
        log(dir, f"DECKS PROBLEM: {e!r}"[:300])
    here = os.path.dirname(os.path.abspath(__file__))
    if not keep and os.path.exists(PY) and os.path.realpath(dir) == os.path.realpath(here) and \
            not os.environ.get("CRATE_NO_HEALTH"):
        # the health check (health.py), on its own: it plays every new song through to the end. (Only for the app's
        # own folder: never a test's scratch one. Not for usb.sh's run: it checks right after, before any eject.
        # Main's run alone: a kept stick's would check without Main and put its own report over Main's)
        subprocess.Popen([PY, os.path.join(here, "health.py"), dir, src],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=open(os.path.join(dir, "dj.log"), "a"))
        rate_energy(dir, src)  # (energy.py: new songs rated)
    if recognise.key(dir) and os.path.exists(PY):  # on its own: it asks the internet, and comes back here when it learns something
        subprocess.Popen([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "recognise.py"), dir, src],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=open(os.path.join(dir, "dj.log"), "a"))
    return None if keep else out


def rate_energy(dir, src):
    """New songs get their energy rating (energy.py, on its own); a problem starting it is logged, and never stops
    the rest of the run."""
    try:
        return energy.start(dir, src, tracks(dir, src), PY, os.path.join(dir, "dj.log"))
    except Exception as e:
        log(dir, f"ENERGY PROBLEM: {e!r}"[:300])
        return False


def fresh(day, days=30):
    """A better copy that was thrown back is looked for again this long (day: when it was thrown back)."""
    try:
        return time.time() - time.mktime(time.strptime(day, "%Y-%m-%d")) < days * 86400
    except ValueError:
        return False


def better(dir, src):
    """A better copy you asked for on the page (friend.BETTER) has come in from Soulseek: only now does the file it
    replaces go to the Trash (and off the USB, the next time it's in), and its playlists and your genre pick pass
    to the new one. Until then you keep the old file to play."""
    if not friend.wanted(dir):
        return
    import soulseek, swap
    with soulseek.locked(dir):  # with the page's "Find a better copy" and the Soulseek search: one writer at a time
        got = {g[0]: g[2] for g in soulseek.load_got(dir)}
        left, g, changed = [], genres.load(dir), False
        for row in friend.wanted(dir):
            name, link, old = row[0], row[1], row[6]
            new, was = got.get(link, ""), os.path.join(src, old) if old else ""
            if not new or not os.path.isfile(new):
                # still looked for: the file is there to be replaced, or the better copy that came was thrown back
                # (row[7]). A file you threw away meanwhile is looked for no more.
                if os.path.isfile(was) or fresh(row[7]):
                    left.append(row)
                continue
            kept = ""
            if os.path.isfile(was) and swap.waits(dir, old, os.path.relpath(new, src)):
                left.append(row)  # (waiting for his "Use it anyway": nothing played or lined up again meanwhile)
                continue
            if row[2] == swap.DAMAGED and os.path.isfile(was) and not os.path.samefile(was, new):
                import health  # a good copy for one that doesn't play through must play through itself
                why = health.decode(new)
                if health.slow(why):  # (ran out of time: not thrown back, looked at again next run)
                    left.append(row)
                    continue
                low = "" if why else swap.worse(new, was, damaged=True)  # never a lower quality than the song it replaces
                if low:
                    soulseek.throw_back(dir, new, link, "The Crate", f"lower quality than the song it would replace ({low})")
                    soulseek.save_got(dir, [g for g in soulseek.load_got(dir) if g[0] != link])
                    log(dir, f"the copy of {name} that came in is of lower quality ({low}): thrown back, another is "
                             "looked for")
                    left.append(row)
                    continue
                if why:
                    soulseek.throw_back(dir, new, link, "The Crate", f"{soulseek.DAMAGED} ({why})"[:200])
                    soulseek.save_got(dir, [g for g in soulseek.load_got(dir) if g[0] != link])
                    log(dir, f"the copy of {name} that came in doesn't play through either: thrown back, "
                             "another is looked for")
                    left.append(row)
                    continue
            if os.path.isfile(was) and not os.path.samefile(was, new):
                size = os.path.getsize(was)
                try:  # (first, while the old file is here to line the two up: his cues and grid go along)
                    kept = swap.replace(dir, src, was, new, **({"measure": lambda o, n: swap.measure(o, n, swap.DRIFT)}
                                                               if row[2] == swap.DAMAGED else {}))
                except swap.Unsure as e:  # (his cues never moved blindly: kept waiting for his word)
                    log(dir, f"a copy of {name} came in, but {e}")
                    left.append(row)
                    continue
                except Exception as e:  # never silent; the swap goes on, its records and deck rows following
                    log(dir, f"COPY PROBLEM: {name}'s cues couldn't be carried over ({e!r})"[:300])
                usbcopy.retire(dir, was, old)  # (its bytes noted as The Crate's: the USB's copy of it follows)
                if not soulseek.trash(dir, was):
                    left.append(row)  # (couldn't be moved: tried again next time, his grid still kept)
                    continue
                swap.done(dir, src, was, new)
                with open(os.path.join(dir, soulseek.USB_THROWN), "a") as f:
                    f.write(f"{was}\t{size}\n")
            now = os.path.relpath(new, src)
            friend.moved(dir, old, now)
            a, b = ("file:" + os.path.splitext(os.path.basename(x))[0] for x in (old, now))
            if a in g["songs"] and b not in g["songs"]:
                g["songs"][b] = g["songs"].pop(a)
                changed = True
            try:  # and its tags (tags.py)
                import tags
                tags.follow(dir, {a: b})
            except Exception as e:
                log(dir, f"TAG PROBLEM: {name}'s tags couldn't follow it ({e!r})"[:300])
            log(dir, f"a {'good' if row[2] == swap.DAMAGED else 'better'} copy of {name} came in"
                     f"{'' if '(good copy' in os.path.basename(new) else ' from Soulseek'} "
                     f"({os.path.splitext(now)[1][1:].upper()}); the one it replaces is in the Trash" +
                     (f"; its {kept}" if kept else ""))
        if changed:
            genres.save(dir, g)
        friend.save_wanted(dir, left)


FORGET = "rekordbox-forget.txt"  # songs thrown out on the page, to leave rekordbox on the Mac once it is closed


def forget(dir, path):
    """Queues a song he threw out (Delete, "Don't get this song") to leave rekordbox's library on this Mac. rekordbox.py
    takes its row out at the next write with rekordbox closed, only while the file is still gone."""
    with open(os.path.join(dir, FORGET), "a") as f:
        f.write(os.path.abspath(path) + "\n")


def unforget(dir, path):
    """Undo: a song back on the Mac stays in rekordbox there (only while its row hasn't gone yet)."""
    p, left = os.path.abspath(path), [l for l in forgotten(dir) if l != os.path.abspath(path)]
    if len(left) != len(forgotten(dir)):
        with open(os.path.join(dir, FORGET) + ".tmp", "w") as f:
            f.writelines(l + "\n" for l in left)
        os.replace(os.path.join(dir, FORGET) + ".tmp", os.path.join(dir, FORGET))
    return p


REVIVE = "rekordbox-revive.txt"  # merged-away copies brought back by Undo (twins.back): their new row in rekordbox on
# this Mac gets back what the old one held (rekordbox.py's tombs)


def revive(dir, path):
    with open(os.path.join(dir, REVIVE), "a") as f:
        f.write(os.path.abspath(path) + "\n")


def reviving(dir):
    """The copies to bring back whose old row went (rekordbox.py wrote its tomb); one whose row never went, or that
    is back already (its tomb taken), is let go."""
    try:
        with open(os.path.join(dir, REVIVE)) as f:
            want = list(dict.fromkeys(l for l in f.read().splitlines() if l.strip()))
    except OSError:
        return []
    try:
        with open(os.path.join(dir, "rekordbox-tombs.json")) as f:
            tombs = json.load(f)
    except (OSError, ValueError):
        tombs = {}
    nfc = lambda p: unicodedata.normalize("NFC", p)
    left = [l for l in want if isinstance(tombs, dict) and nfc(l) in tombs]
    if left != want:
        with open(os.path.join(dir, REVIVE) + ".tmp", "w") as f:
            f.writelines(l + "\n" for l in left)
        os.replace(os.path.join(dir, REVIVE) + ".tmp", os.path.join(dir, REVIVE))
    return left


def forgotten(dir):
    try:
        with open(os.path.join(dir, FORGET)) as f:
            return [l for l in f.read().splitlines() if l.strip()]
    except OSError:
        return []


DEAD = "rekordbox-dead.json"  # rows in rekordbox on this Mac whose file is nowhere (rekordbox.py): the page's Clear
RECORDS = ("soulseek-moved.tsv", "dj-moved.tsv", "dj-converted.tsv", "dj-replaced.tsv")


def renamed(dir, src):
    """Every move, rename and conversion on record, {where it was: where it went} as full paths: Soulseek's folder
    flattened, a move or rename in Finder or by the page, a FLAC made AIFF or MP3, a damaged file swapped for a good
    copy. rekordbox.py follows an old row along them to its song."""
    out = {}
    for name in RECORDS:
        for line in read(dir, name).splitlines():
            old, new = (line.split("\t") + [""])[:2]
            if old and new and old != new:
                out[os.path.join(src, old)] = os.path.join(src, new)  # (a full path stays as it is)
    return out


def moves(dir, src=None):
    """renamed() inside the music folder src, {rel: rel} (NFC): a record written with full paths (Soulseek's
    folder flattened) made relative to src, one outside it left out. With no src: the records as written."""
    import unicodedata
    n = lambda p: unicodedata.normalize("NFC", p)
    root = n(os.path.join(src, "")) if src else ""
    out = {}
    for a, b in renamed(dir, "").items():
        a, b = n(a), n(b)
        if root:
            a = a[len(root):] if a.startswith(root) else a if not os.path.isabs(a) else ""
            b = b[len(root):] if b.startswith(root) else b if not os.path.isabs(b) else ""
        if a and b:
            out[a] = b
    return out


def steps(dir, src):
    """What each step in renamed() was, {where it was: [how, shift, where the old file went]}: "moved" (the same
    file), "converted" (another kind of file made from it; its old file went to the Trash or iCloud: where, as
    written), "replaced" (a copy swapped in for a damaged one: the shift swap.py measured, ms on rekordbox's clock, or
    None when it couldn't be measured). rekordbox.py moves an old row's cues by them (lag())."""
    how = {"soulseek-moved.tsv": "moved", "dj-moved.tsv": "moved", "dj-converted.tsv": "converted",
           "dj-replaced.tsv": "replaced"}
    out = {}
    for name in RECORDS:
        for line in read(dir, name).splitlines():
            r = (line.split("\t") + ["", ""])
            old, new = r[0], r[1]
            if not (old and new and old != new):
                continue
            shift, went = None, ""
            if how[name] == "replaced":
                try:
                    shift = float(r[2]) if r[2].strip() else None
                except ValueError:
                    shift = None
            elif how[name] == "converted":
                went = r[2] if os.path.isabs(r[2]) else ""
            out[os.path.join(src, old)] = [how[name], shift, went]
    return out


def coming(dir):
    """Files thrown back on the page ("Wrong or bad file") whose song is on the to-get list again: their old
    rekordbox rows wait for it rather than being listed for Clear. Full paths (usb-thrown.tsv: path, bytes;
    soulseek-wrong.tsv: link, when, bytes, ...; to-buy.tsv: name, link, ...)."""
    want = {(l.split("\t") + [""])[1] for l in read(dir, "to-buy.tsv").splitlines()}
    sizes = {r[2] for r in (l.split("\t") for l in read(dir, "soulseek-wrong.tsv").splitlines())
             if len(r) > 2 and r[0] in want and r[2]}
    return sorted({r[0] for r in (l.split("\t") for l in read(dir, "usb-thrown.tsv").splitlines())
                   if len(r) > 1 and r[0] and r[1] in sizes})


def dead_rows(dir):
    """rekordbox-dead.json as rekordbox.py last wrote it: [{"path", "title", "artist"}]."""
    try:
        with open(os.path.join(dir, DEAD)) as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("path")] if isinstance(rows, list) else []


def dead(dir):
    """rekordbox's rows with no file anywhere, less those already queued to go."""
    queued = set(forgotten(dir))
    return [r for r in dead_rows(dir) if r["path"] not in queued and not os.path.exists(r["path"])]


def cleared(dir):
    """How many of the rows with no file Clear has queued and rekordbox.py hasn't taken out yet."""
    queued = set(forgotten(dir))
    return sum(1 for r in dead_rows(dir) if r["path"] in queued)


def clear_dead(dir, undo=False):
    """The page's Clear: every row with no file anywhere goes on the forget list (rekordbox.py takes them out once
    rekordbox is closed, backed up first). Undo, before that: off the list again. Returns how many."""
    if undo:
        queued = set(forgotten(dir))
        back = [r["path"] for r in dead_rows(dir) if r["path"] in queued]
        for p in back:
            unforget(dir, p)
        return len(back)
    rows = dead(dir)
    for r in rows:
        forget(dir, r["path"])
    return len(rows)


def rekordbox(dir, src, songs, lists, leftover=(), mine=()):
    """rekordbox on this Mac, through the private Python (rekordbox.py needs pyrekordbox). Quietly nothing when
    either isn't there, except with rekordbox your main app: then no private Python is a problem the run says (it
    didn't go through). True when it did, or tried, anything. left: rows that are only leftovers of a file that
    became another, the new one's row holding all they hold (shown.left): taken out too."""
    if not os.path.exists(PY):
        if _saved(dir).get("mainApp") == "rekordbox":
            log(dir, "REKORDBOX PROBLEM: The Crate's DJ tools aren't on this Mac, so rekordbox wasn't updated")
        return False
    here = os.path.dirname(os.path.abspath(__file__))
    asked = forgotten(dir)
    # the same song twice (twins.py): the copy that went hands its playlist places (yours too), tags, rating and
    # colour to the copy that stays; it waits on the list until that copy is in this run (then has a row to take them)
    import twins
    sent, hand, wait = {s["rel"] for s in songs}, {}, set()
    for g, k in twins.passes(dir).items():
        gp, kp = os.path.abspath(os.path.join(src, g)), os.path.abspath(os.path.join(src, k))
        if gp in asked and os.path.isfile(kp):
            if k in sent:
                hand[gp] = kp
            else:
                wait.add(gp)
    asked = [a for a in asked if a not in wait]
    twinned = set(hand)
    for l in leftover:  # (shown.left: [old path, new path]; the new row takes its places too)
        if isinstance(l, (list, tuple)):
            hand.setdefault(l[0], l[1])
    leftover = [l[0] if isinstance(l, (list, tuple)) else l for l in leftover]
    job = {"src": src, "backups": os.path.join(dir, "dj-backups"), "songs": songs, "forget": asked + list(leftover),
           "handover": hand, "renamed": renamed(dir, src), "steps": steps(dir, src), "dead": os.path.join(dir, DEAD), "coming": coming(dir),
           "lists": [[n, [s["rel"] for s in items]] for n, items in lists],
           "mine": None if mine is None else [[i, n, list(rels)] for i, n, rels in mine],
           "dir": dir, "facts": os.path.join(dir, twins.FACTS), "sure": twins.sure(dir, src),
           "twins": [g for g in hand if g in twinned], "revive": reviving(dir)}
    try:
        r = subprocess.run([PY, os.path.join(here, "rekordbox.py")], input=json.dumps(job), capture_output=True,
                           text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, "REKORDBOX PROBLEM: took over 15 minutes and was stopped; its library is as it was")
        return True
    if r.returncode:
        log(dir, "REKORDBOX PROBLEM: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
    elif r.stdout.strip():
        log(dir, "rekordbox: " + r.stdout.strip().splitlines()[-1])
    if asked and not r.returncode and "rekordbox is open" not in r.stdout:
        # done (or nothing left to take out): off the queue, keeping any queued while it ran
        left = [l for l in forgotten(dir) if l not in set(asked)]
        with open(os.path.join(dir, FORGET) + ".tmp", "w") as f:
            f.write("".join(l + "\n" for l in left))
        os.replace(os.path.join(dir, FORGET) + ".tmp", os.path.join(dir, FORGET))
        try:  # a copy of a song twice whose row held a grid or bank-list place of his: back, and asked
            twins.unheld(dir, src, say=lambda m: log(dir, m))
        except Exception as e:
            log(dir, f"TWINS PROBLEM: {e!r}"[:300])
    return bool(r.returncode or r.stdout.strip())


def fetched_names(dir, src):
    """A song fetched from elsewhere (Soulseek, a free download) takes the playlist's name inside its file (review.py
    auto): the decks' rows then follow it (rownames.py)."""
    if not os.path.exists(PY):
        return
    try:
        r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "review.py"), "auto", dir,
                            src], capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, "NAMES PROBLEM: putting fetched songs' names right took over 15 minutes and was stopped")
        return
    if r.returncode:
        log(dir, "NAMES PROBLEM: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
        return
    try:
        n = json.loads(r.stdout.strip().splitlines()[-1])["tidied"]
    except (ValueError, IndexError, KeyError):
        return
    if n:
        log(dir, f"Names: {n} songs fetched from elsewhere now carry the playlist's name inside the file")


def names_seen(dir, src, songs, deck, stick):
    """({library: {rel: [artist, title]}}, leftover rekordbox rows): rownames.read, never raising."""
    try:
        return rownames.read(dir, src, songs, deck, stick, PY)
    except Exception as e:
        log(dir, f"NAMES PROBLEM: the libraries' names couldn't be read ({e!r})"[:300])
        return {}, []


def rekordbox_usb(dir, src, songs, lists, stick, usb, mine=()):
    """The USB's own rekordbox library (rekordbox_usb.py, through the private Python): what rekordbox shows under
    the USB itself and the newest club decks read. Quietly nothing when the private Python isn't there."""
    if not os.path.exists(PY):
        return
    here = os.path.dirname(os.path.abspath(__file__))
    job = {"usb": stick, "src": src, "dir": dir, "backups": os.path.join(dir, "dj-backups"), "songs": songs,
           "lists": [[n, [s["rel"] for s in items]] for n, items in lists],
           "mine": None if mine is None else [[i, n, list(rels)] for i, n, rels in mine]}
    try:
        r = subprocess.run([PY, os.path.join(here, "rekordbox_usb.py")], input=json.dumps(job), capture_output=True,
                           text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, f'REKORDBOX USB PROBLEM on "{usb}": took over 15 minutes and was stopped')
        return
    if r.returncode:
        log(dir, f'REKORDBOX USB PROBLEM on "{usb}": ' + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
    elif r.stdout.strip():
        said = f'rekordbox on "{usb}": ' + r.stdout.strip().splitlines()[-1]
        last = [l for l in read(dir, "dj.log").splitlines()[-40:] if 'rekordbox on "' in l or "REKORDBOX USB" in l]
        if not (last and last[-1].endswith(said)):  # (a USB that is left alone says so once, not at every run)
            log(dir, said)


def smart_due(dir, src, songs, how="all", bars=None, look=None, usb=False):
    """Smart cues have something to do without the USB: your edits on the page, songs your choice (how) names not
    worked out yet, or ones waiting for rekordbox on this Mac (it was open last time, couldn't be read, or wasn't
    installed yet: only once its library is there). smart-cues.json, from cues.py."""
    if smartedit.pending(dir) or cueedit.pending(dir):  # (cueedit: the Cue Editor tab's)
        return True
    data = smartedit.load(dir)
    if bars is not None and data.get("songs") and bool(data.get("bars", False)) != bool(bars):  # names to redo
        return True
    if look is not None and data.get("songs") and data.get("look", {}) != look:  # a phrase renamed or recoloured
        return True
    lib = os.environ.get("REKORDBOX_DB") or os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")
    if data.get("held") and os.path.isfile(lib):
        return True
    if usb and any(smartedit.due(data["songs"].get(s["rel"]) or {}) and os.path.isfile(os.path.join(src, s["rel"]))
                   for s in songs):  # (cued before the downbeat fix, with the USB in: cues.smart_start; a song whose
        # file is gone waits for it)
        return True
    grid = smartedit.grids(dir)  # (worked out on a grid since moved, or before the downbeat fix, not on a deck yet)
    todo = [s for s in songs if "v" not in (data["songs"].get(s["rel"]) or {}) or smartedit.waiting(
        data["songs"][s["rel"]], grid.get(s["rel"]), os.path.join(src, s["rel"]))]  # not worked out yet
    if any((data["songs"].get(s["rel"]) or {}).get("asked") for s in todo):  # asked for on the page, whatever the choice
        return True
    if how == "off":
        return False
    if "since" not in data:  # not run yet
        return bool(songs)
    return any(smartedit.wanted(data, s["rel"], how, os.path.join(src, s["rel"]))
               for s in todo)


LEARN_TRIES = 3  # (relearn: runs that may try a Learn that failed, per VERSION)


def relearn(dir, src, songs):
    """Once per smartedit.VERSION, before the songs whose smart cues are still as The Crate put them are worked out
    again (smartedit.redo_due): Learn runs on its own (cuelearn.py: the songs you marked, and every song with cues
    you set yourself), so they get your style. Quietly nothing when the private Python isn't there; a Learn that
    fails is said in dj.log, isn't noted as done ("for": only cuelearn.run notes it, when it learnt), and is tried
    again at the next runs while a redo is still due, TRIES times at most; the redo goes on with the settings there
    are."""
    import cuelearn
    got = cuelearn.load(dir)
    if not os.path.exists(PY) or got.get("for") == smartedit.VERSION or \
            (got.get("failed") or {}).get(str(smartedit.VERSION), 0) >= LEARN_TRIES:
        return
    data = smartedit.load(dir)
    if not any(smartedit.redo_due(data["songs"].get(s["rel"]) or {}) for s in songs):
        return
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        r = subprocess.run([PY, os.path.join(here, "cuelearn.py"), "learn", dir, src], capture_output=True,
                           text=True, timeout=900)
    except subprocess.TimeoutExpired:
        r = None
    got = cuelearn.load(dir)
    if r is None or r.returncode or got.get("for") != smartedit.VERSION:  # (not learnt, or its style not: counted,
        # so it isn't tried at every run for ever)
        got.pop("for", None)
        failed = got.setdefault("failed", {})
        failed[str(smartedit.VERSION)] = failed.get(str(smartedit.VERSION), 0) + 1
        cuelearn.save(dir, got)
        log(dir, "LEARN PROBLEM: " + ("took over 15 minutes and was stopped" if r is None else
                                      (r.stderr.strip().splitlines() or ["its style wasn't learnt"])[-1][:300])
            + "; smart cues go by the settings there are")
        return
    try:
        log(dir, "Learnt from your cues: " + json.loads(r.stdout)["line"][:300])
    except (ValueError, KeyError, TypeError):
        pass


def label(dir, stick, follow=False, base=False):
    """What a USB's deck baselines (cues, grids, genres) are kept under: a kept stick's its id alone, Main's its lasting
    tag (usbroles.tag): the same stick under "Lexar 1" one day is still it. "" without a stick. base: for the grid
    baselines ("grids": None while they can't be told apart, so the USB's grids wait) or the genre baselines
    ("genres": {library: name}), which stay under the old name they were kept by while they couldn't be moved to the
    tag yet."""
    if not stick:
        return ""
    uid = usbroles.info(stick, os.path.dirname(stick))["id"]
    if follow:
        return uid or os.path.basename(stick.rstrip("/"))
    t = usbroles.tag(dir, uid)
    at = rebase(dir, uid, os.path.basename(stick.rstrip("/")), t) if t else \
        dict.fromkeys(("grids",) + WRITTEN_KINDS, os.path.basename(stick.rstrip("/")))
    return at["grids"] if base == "grids" else {k: at[k] for k in WRITTEN_KINDS} if base == "genres" else \
        t or os.path.basename(stick.rstrip("/"))


WRITTEN_KINDS = ("rekordbox-usb", "engine")  # (a USB's genre baselines in dj-written.json)
GRID_KINDS = ("usb", "engine", "serato")  # (and its grid baselines in grid-edits.json)


def rebase(dir, uid, mount, tag):
    """Once for each Main: its grid and genre baselines from before they were kept under its lasting tag (they were
    under the name it was mounted by, "usb@DJ" for a "Lexar" renamed DJ) move to the tag, so the first run after
    never takes them for none and writes over a grid or genre set on the decks since. One already under the tag is
    kept as it is; a stick whose tag is its name has nothing to move. Both files move together or not at all.
    Returns where its baselines are now: {"grids": name, "rekordbox-usb": name, "engine": name}, all the tag; while
    they couldn't be moved (a file unreadable or not saved, the lock not taken), each genre library's own (the tag
    where it has one already, else the old name it is under), and the grids' one name, or None when they are under
    more than one or can't be read or noted (the lock): the USB's grids then wait, never written over unseen."""
    with usbroles.locked(dir):
        rec = usbroles.load(dir)
        s = rec["sticks"].get(uid)
        moved = dict.fromkeys(("grids",) + WRITTEN_KINDS, tag)
        if not isinstance(s, dict) or s.get("rebased") or rec.get("bad"):
            return moved
        # (never a name another stick's baselines are kept under: its tag, and its name too until its own were moved
        # to that tag (a "Lexar" last mounted as DJ may still have them under "DJ"). A second "Lexar" made Main,
        # tagged "Lexar#<id>", never takes the first Lexar's. A name two sticks not yet moved both had is neither's
        # until one of them is gone: each keeps it reserved, never marked moved)
        theirs, pending = set(), set()
        for k, t in rec["sticks"].items():
            if k != uid and isinstance(t, dict):
                theirs.add(str(t.get("tag") or ""))
                if not t.get("rebased"):
                    pending.add(str(t.get("name") or ""))
        theirs |= pending
        theirs.discard("")
        olds = [n for n in dict.fromkeys((mount, str(s.get("name") or ""))) if n and n != tag]
        names = [n for n in olds if n not in theirs]
        if names:
            import gridedit

            def move(store, kinds):  # (the first old name with any: never another stick's under the tag)
                for n in names:
                    if any(k + "@" + n in store for k in kinds):
                        for k in kinds:
                            if k + "@" + n in store and k + "@" + tag not in store:
                                store[k + "@" + tag] = store.pop(k + "@" + n)
                        return True
                return False

            def under(store, kind):  # (one library's baseline name in one record: the tag's, else the old one's)
                return next((n for n in [tag] + names if kind + "@" + n in store), None)

            def read(path):  # (None: not there, nothing to move; False: there but unreadable now, tried next run)
                try:
                    with open(path) as f:
                        got = json.load(f)
                except FileNotFoundError:
                    return None
                except (OSError, ValueError):
                    return False
                return got if isinstance(got, dict) else False

            def done(edits):
                return [e["done"] for e in (edits or {}).values() if isinstance(e, dict) and isinstance(e.get("done"), dict)]

            def unmoved(locked=True):  # (each file as it is now: read only)
                e, w = read(os.path.join(dir, gridedit.EDITS)), read(os.path.join(dir, WRITTEN))
                at = {k: names[0] if w is False else under(w or {}, k) or tag for k in WRITTEN_KINDS}
                got = {under(d, k) for d in ([] if e is False else done(e)) for k in GRID_KINDS} - {None}
                at["grids"] = None if e is False or not locked or len(got) > 1 else (got or {tag}).pop()
                return at
            try:
                lock = gridedit._lock(dir)
            except OSError:
                return unmoved(locked=False)  # (not marked done: moved on a later run)
            with lock:
                edits, was = read(os.path.join(dir, gridedit.EDITS)), read(os.path.join(dir, WRITTEN))
                dones = done(edits)
                if edits is False or was is False:
                    return unmoved()
                old = json.loads(json.dumps(edits))
                hit = [move(d, ("usb", "engine", "serato")) for d in dones]
                saved = False
                try:
                    if any(hit):
                        gridedit.save(dir, edits)
                        saved = True
                    if was and move(was, ("rekordbox-usb", "engine")):
                        with open(os.path.join(dir, WRITTEN + ".tmp"), "w") as f:
                            json.dump(was, f, ensure_ascii=False, indent=0, sort_keys=True)
                        os.replace(os.path.join(dir, WRITTEN + ".tmp"), os.path.join(dir, WRITTEN))
                except OSError:  # (a write that failed: the grids go back, not marked done, moved on the next run)
                    try:
                        if saved:
                            gridedit.save(dir, old)
                    except OSError:
                        pass  # (the grids stay under the tag: read as they are)
                    return unmoved()
        if not any(n in pending for n in olds):  # (a name kept reserved for another stick: not settled yet)
            s["rebased"] = True
            usbroles.save(dir, rec)
        return moved


def cue_job(dir, src, stick, rels=None, undo=False, smart=False, keep=True, bars=True, look=None, follow=False,
            only=None, since=None, mend=False, at=None):
    """cues.py's job: the same one for a sync (cues) and for its dry run (plan's "What will change"); an Undo (at:
    that run's, by its time) or Put them back (mend) as well. other: Traktor, VirtualDJ (installed, switched on),
    never on a kept stick's run."""
    other = [] if follow and stick else otherdj.active(dir)
    o = options(dir)
    return {"dir": dir, "src": src, "usb": stick, "ask": o["askCues"], **({"other": other} if other else {}),
            **({"undo": True, **({"only": only, "since": since} if only is not None else {}), **({"at": at} if at else {})}
               if undo else {"mend": True, "smart": smart, "keep": keep, "bars": bars, "look": look or {},
                             **(mend if isinstance(mend, dict) else {})}
               if mend else {"rels": rels, "smart": smart, "keep": keep, "bars": bars, "look": look or {},
                             "names": o["cueNames"] and ("all" if o["cueNamesAll"] else True),
                             **({"kept": sorted(kept_songs(dir, src))} if smart and o["cueKeep"] else {})}),
            # (a kept stick's cue state is under its id alone, Main's under its lasting tag: the same stick under
            # "Lexar 1" one day is still it)
            **({"follow": True, "label": label(dir, stick, True)} if follow and stick else
               {"label": label(dir, stick)} if stick else {})}


def cues(dir, src, stick, usb, rels=None, undo=False, smart=False, keep=True, bars=True, look=None, follow=False, only=None,
         since=None, mend=False, at=None):  # (mend: True, or {"h", "skip", "take"} from its confirm)
    """Cue points in step (cues.py, through the private Python): hot cues, memory cues and loops set on the Prime 4,
    in rekordbox on this Mac or on a club's decks reach the other two. Nothing is ever deleted; undo puts the last
    run's replaced ones back (at: that run's, by its time). mend: the page's Put them back (cuemend.py), its line
    returned when it couldn't. Quietly nothing when the private Python isn't there."""
    if not os.path.exists(PY):
        return "The DJ tools aren't set up on this Mac yet." if undo or mend else None
    job = cue_job(dir, src, stick, rels, undo, smart, keep, bars, look, follow, only, since, mend, at)
    where = f'on "{usb}"' if stick else "on this Mac"
    try:
        r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "cues.py")],
                           input=json.dumps(job), capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        log(dir, f'CUES PROBLEM {where}: took over 15 minutes and was stopped')
        return "That took too long."
    if r.returncode:
        log(dir, f'CUES PROBLEM {where}: ' + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
        return "The cues couldn't be read. Nothing was changed."
    out = r.stdout.strip().splitlines()
    bad = [l for l in out if l.startswith("PROBLEM:")]
    for p in bad:  # (a library that couldn't take them: never "done")
        log(dir, f"CUES PROBLEM {where}: " + p[8:].strip()[:300])
    for l in (l for l in out if l.startswith("NOTE:")):
        log(dir, "cue check: " + l[5:].strip()[:300])
    for l in (l for l in out if l.startswith("YOURS:")):
        log(dir, "your work: " + l[6:].strip()[:1000])
    out = [l for l in out if not l.startswith(("PROBLEM:", "NOTE:", "YOURS:"))]
    if out:
        log(dir, ("cues put back: " if undo or mend else "cues: ") + out[-1][:300])
    return bad[-1][8:].strip()[:200] if mend and bad else None


def cues_back(dir, src, volumes, only=None, since=None, at=None, mend=False):
    """The page's Undo for cues: the last run's replaced cues go back (only: Undo of Redo auto cues, those songs'
    redo alone, from the runs since that Redo, cues.undo; at: that run's, the Undo of Put them back). mend: Put them
    back itself (cuemend.py), on Main only, with the cue options. Waits for a run in flight to finish first."""
    usb = usbroles.main_name(dir, volumes)
    stick = os.path.join(volumes, usb) if usb and os.path.isdir(os.path.join(volumes, usb)) else ""
    uid = usbroles.which(dir, stick, volumes)[0] if stick else ""
    with usbroles.pin(uid, "main" if uid else ""):  # (Main alone, by its id: a kept stick under its name never)
        if stick and not (usbroles.guard(dir, stick, "Putting the cues back", volumes, role="main")
                          and usb_ask.ready(dir, stick)):
            stick = ""
        try:
            with decklock.held(os.path.join(dir, ".dj.lock"), exclusive=True, what="Putting the cues back"):
                if stick and not usbroles.allowed(dir, stick, volumes, "main"):  # (still that one, after the wait)
                    stick = ""
                if mend:
                    if not stick:
                        return "Plug in your USB first."
                    o = options(dir)
                    return cues(dir, src, stick, usb, smart=o["smartCues"], keep=o["cues"], bars=o["smartBars"],
                                look=o["smartLook"], mend=mend)
                return cues(dir, src, stick, usb, undo=True, only=only, since=since, at=at)
        except decklock.Busy as e:
            return f"Putting the cues back couldn't start: {e.why}"


def drop_layout(dir, src, volumes, do, rels, skip=(), at="", only=(), outro=(), since=0, more=(), up=(), held=False):
    """Fill in from my drops (droplayout.py) for these songs, on Main and this Mac: do "plan" or "readback" (read only, no lock),
    "go" or "undo" (its last run, or the one at that time, whole). {"line": what it did or why it couldn't, "ok", "songs": {rel: what goes on
    it, or why not}}. only: songs that get no more than bar numbers, from now on; outro: songs that end on pad E; up: songs with other pads set, filled in around them; since: more's
    songs whose cues changed on the USB after that time are made the same everywhere too. Waits for a run in flight to finish first;
    held: the program that started this one holds the deck lock already (one that turns out to be free is taken all the same)."""
    import droplayout
    no = lambda said: {"line": said, "ok": False, "songs": {}}  # noqa: E731
    if not os.path.exists(PY):
        return no("The DJ tools aren't set up on this Mac yet.")
    usb = usbroles.main_name(dir, volumes)
    stick = os.path.join(volumes, usb) if usb and os.path.isdir(os.path.join(volumes, usb)) else ""
    if usb and not stick:
        return no("Plug in your USB first.")
    if do == "undo":
        at = at or droplayout.last(dir)
        said = cues_back(dir, src, volumes, at=at) if at else "Nothing to undo."
        return {"line": said or "Undone.", "ok": not said, "songs": {}}
    uid = usbroles.which(dir, stick, volumes)[0] if stick else ""
    with usbroles.pin(uid, "main" if uid else ""):  # (Main alone, by its id)
        def job():
            if stick and not (usbroles.guard(dir, stick, "Filling in cues", volumes, role="main")
                              and usb_ask.ready(dir, stick)):
                return no("Plug in your USB first.")
            o, was = options(dir), droplayout.last(dir)
            ask = {**cue_job(dir, src, stick, keep=o["cues"], bars=o["smartBars"], look=o["smartLook"]),
                   "drops": {"do": do, "rels": list(rels), "skip": list(skip), "only": list(only),
                             "outro": list(outro), "since": since, "more": list(more), "up": list(up)}}
            try:
                r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "cues.py")],
                                   input=json.dumps(ask), capture_output=True, text=True, timeout=1800)
                got = json.loads(r.stdout.strip().splitlines()[-1])
            except subprocess.TimeoutExpired:
                got = no("That took too long.")
            except (ValueError, IndexError):
                log(dir, "CUES PROBLEM: " + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
                got = no("It stopped before its end: some songs may have their cues already. Undo puts them all back."
                         if do == "go" and droplayout.last(dir) != was else "The cues couldn't be read. Nothing was changed.")
            if do == "go" and got["line"] != droplayout.OPEN:  # (that one is no problem with the cues: the line says it)
                log(dir, ("cues: " if got["ok"] else "CUES PROBLEM: ") + got["line"][:300])
            return got
        if do in ("plan", "readback"):
            return job()
        try:
            if held and busy(dir):
                return job()
            with decklock.held(os.path.join(dir, ".dj.lock"), exclusive=True, what="Filling in cues"):
                return job()
        except decklock.Busy as e:
            return no(f"Filling in cues couldn't start: {e.why}")


def drop_fill(dir, src, volumes, job):
    """The button's run (on stdin {"do": "go" or "undo", "rels", "at"}): drop_layout(), and what it came to kept for
    the page (droplayout.said)."""
    import droplayout
    got = drop_layout(dir, src, volumes, job["do"], job.get("rels") or (), at=job.get("at") or "")
    if not got["ok"]:
        droplayout.said(dir, failed=got["line"], at=str(time.time()))
    elif job["do"] == "undo":
        droplayout.said(dir, **droplayout.undone(dir, job.get("at") or ""))
    elif any(g["fix"] for g in got["songs"].values()):
        droplayout.said(dir, done=got["line"], at=droplayout.last(dir))
    else:
        droplayout.said(dir, failed=got["line"], at=str(time.time()))


def drop_layout_said(dir, src, volumes, do, name, skip=(), bars=(), these=None, outro=(), since="", up=(), held=False):
    """The command: drop_layout() for one playlist by its name, one line per song, then the counts. bars: the file names
    of songs in it that only get bar numbers; outro: of those that end on pad E; up: of those with other pads set, filled in around them; these: a text file with the file names of
    the only songs it's for; since: "2026-01-31 18:00", every song of the library changed on the USB after that comes too."""
    import droplayout, unicodedata
    songs = library(dir, src)
    lists = dict(playlists(songs, genres.load(dir), came_lists(dir), layout.load(dir)["other"], liked.folder(dir)))
    if do != "undo" and name not in lists:
        return f'No playlist is called "{name}".'
    order = [s["rel"] for s in lists.get(name) or []]
    n, gone = lambda f: unicodedata.normalize("NFC", os.path.basename(f)).lower(), set()  # noqa: E731
    if these is not None and do != "undo":
        try:
            with open(these, encoding="utf-8") as f:
                want = [x.strip() for x in f if x.strip()]
        except (OSError, ValueError):
            return "That file can't be read."
        if not want:
            return "No song is in that file."
        stem = lambda f: os.path.splitext(n(f))[0]  # noqa: E731
        found = {w: [r for r in order if n(r) == n(w)] or  # (or another file of it: taken out, then put in again)
                 [r for r in order if stem(r) == stem(w)] for w in want}
        if bad := next((w for w, r in found.items() if len(r) > 1), None):
            return f'More than one song in that playlist is called "{bad}".'
        for w in [w for w, r in found.items() if not r]:  # (you took it out since)
            print(f"Not in that playlist, left out: {w}")
            gone.add(n(w))
        rest = [r for r in order if [r] not in found.values()]
        order = list(dict.fromkeys(r[0] for r in found.values() if r))
        if not order:
            return "No song of that file is in that playlist."
        if rest:  # (put in since that file was made, say)
            print(f"{len(rest)} song{'s' * (len(rest) != 1)} in that playlist {'isn' if len(rest) == 1 else 'aren'}'t in that "
                  f"file: {', '.join(os.path.basename(r) for r in rest)}")
    only, ends, full = ({b: [r for r in order if n(r) == n(b)] for b in x} for x in (bars, outro, up))
    if none := next((b for b, r in [*only.items(), *ends.items(), *full.items()] if not r and n(b) not in gone), None):
        return f'No song in that playlist is called "{none}".'
    try:
        after = time.mktime(time.strptime(since, "%Y-%m-%d %H:%M")) if since else 0
    except ValueError:
        return f'"{since}" is no time: write it as 2026-01-31 18:00.'
    got = drop_layout(dir, src, volumes, do, order, skip, only=[r for one in only.values() for r in one],
                      outro=[r for one in ends.values() for r in one], since=after,
                      more=[s["rel"] for s in songs] if after else (), up=[r for one in full.values() for r in one], held=held)
    if do == "readback" and got["ok"]:
        print("\n".join(droplayout.readback_lines(got["songs"], order)))
    elif got["songs"]:
        for one in droplayout.lines(got["songs"], order):
            print(one)
        print(droplayout.told(got["songs"]) if got["ok"] else got["line"])
    elif got["ok"]:
        print(got["line"])
    return None if got["ok"] else got["line"]


def seen(dir, src, songs, stick):
    """The genre each deck library shows for each track right now: {"rekordbox": {rel: genre}, "rekordbox-usb@<USB>":
    {...}, "engine@<USB>": {...}}. A USB's libraries are kept by the stick's lasting tag (label(): its first name, kept
    when macOS mounts it as "Lexar 1"), so a stick last synced months ago is never compared with what another showed.
    A library that isn't there is left out. Reads only. A library that can't be read is left out too: the write
    that follows says what's wrong with it."""
    out = {}
    usb = label(dir, stick, base="genres") if stick else {}  # (once: both USB libraries from one look)
    uid = usbroles.info(stick, os.path.dirname(stick))["id"] if stick else ""
    if os.path.exists(PY):
        here = os.path.dirname(os.path.abspath(__file__))
        try:
            r = subprocess.run([PY, os.path.join(here, "rekordbox.py"), "--genres"], capture_output=True, text=True,
                               input=json.dumps({"src": src, "rels": [s["rel"] for s in songs]}), timeout=300)
            got = json.loads(r.stdout) if not r.returncode else None
        except (subprocess.TimeoutExpired, ValueError):
            got = None
        if isinstance(got, dict):
            out["rekordbox"] = got
    if stick and os.path.exists(PY):  # rekordbox on the USB (read only, safe while rekordbox is open)
        try:
            r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "rekordbox_usb.py"),
                                "--genres"], capture_output=True, text=True, timeout=300, input=json.dumps(
                {"usb": stick, "songs": [{"rel": s["rel"], "at": s.get("at")} for s in songs]}))
            got = json.loads(r.stdout) if not r.returncode else None
        except (subprocess.TimeoutExpired, ValueError):
            got = None
        if isinstance(got, dict):
            out["rekordbox-usb@" + usb["rekordbox-usb"]] = got
    if stick:
        import engine
        try:
            got = engine.genres_there(stick, songs)
        except Exception:
            got = None
        if got is not None:
            out["engine@" + usb["engine"]] = got
    if stick and (not uid or usbroles.info(stick, os.path.dirname(stick))["id"] != uid):
        out = {k: v for k, v in out.items() if "@" not in k}  # (another stick put in at its place meanwhile: none of it)
    return out


def remember(dir, there):
    """Keeps what each library shows now, so the next run can tell a genre you changed there from one The Crate
    wrote. A library that isn't there this time keeps what was remembered."""
    try:
        was = json.load(open(os.path.join(dir, WRITTEN)))
    except (OSError, ValueError):
        was = {}
    now = {**(was if isinstance(was, dict) else {}), **there}
    for k in there:  # (what one stick showed, from before each stick was kept apart, goes once it has its own)
        if "@" in k:
            now.pop(k.split("@")[0], None)
    if now != was:
        with open(os.path.join(dir, WRITTEN + ".tmp"), "w") as f:
            json.dump(now, f, ensure_ascii=False, indent=0, sort_keys=True)
        os.replace(os.path.join(dir, WRITTEN + ".tmp"), os.path.join(dir, WRITTEN))


def adopt(dir, songs, there):
    """A genre you changed in rekordbox (on the Mac or the USB) or in Engine DJ becomes your pick on the page, so the page,
    the other library and the genre playlists follow it instead of The Crate writing its own genre back over
    yours. Only a track whose genre is different from what The Crate last saw there counts; a genre you emptied
    doesn't, and neither does the file's own label showing up (the deck software read the file again, you didn't
    type it). The words you gave a genre never turn what you typed into another genre: "Bass House" typed on a deck
    stays Bass House even when Bassline has the word "bass house". Returns how many picks changed."""
    try:
        was = json.load(open(os.path.join(dir, WRITTEN)))
    except (OSError, ValueError):
        return 0
    named = genres.table_of(genres.load(dir), words=False)  # (never your words: what you typed on a deck wins)
    match = lambda x: genres.match(x, named)  # a genre you typed is that genre; a name not on your list joins it
    picks, said = {}, []
    names = {"rekordbox": "rekordbox", "rekordbox-usb": "rekordbox on the USB", "engine": "Engine DJ"}
    was = was if isinstance(was, dict) else {}
    for where in sorted(there, key=lambda k: list(names).index(k.split("@")[0]) if k.split("@")[0] in names else 9):
        kind = where.split("@")[0]
        if kind not in names:
            continue
        name, now = names[kind], there.get(where) or {}
        # a USB library: what this stick showed last time; before sticks were kept apart, the one record there was
        old = was.get(where) or (was.get(kind) if "@" in where and not any(k.startswith(kind + "@") for k in was)
                                  else None) or {}
        for s in songs:
            new = str(now.get(s["rel"]) or "").strip()[:60]
            if s["rel"] not in old or not new or s["key"] in picks or genres.norm(new) == genres.norm(old[s["rel"]]):
                continue
            if genres.norm(new) == genres.norm(s.get("tag_genre")):
                continue
            parts = [match(p) for p in re.split(r"[;/,|]", new)]
            mine = [match(new)] if match(new) else [p for p in parts if p][:3] or [new]
            if s["genres"][:1] == mine[:1]:
                continue  # it already says what the page says, written another way
            picks[s["key"]] = list(dict.fromkeys(mine))
            said.append(f'{" - ".join(x for x in (s["artist"], s["title"]) if x)} is now {mine[0]} (changed in {name})')
    if not picks:
        return 0
    g = genres.load(dir)  # read again right before saving: the page may have saved a pick meanwhile
    for key, names in picks.items():
        for n in names:  # a new one joins your list
            if genres.norm(n) not in {genres.norm(x) for x in g["list"]}:
                g["list"].append(n)
        by = {genres.norm(x): x for x in g["list"]}
        g["songs"][key] = [by[genres.norm(n)] for n in names]
    genres.save(dir, g)
    log(dir, "your genre: " + "; ".join(said[:3]) + (f" and {len(said) - 3} more" if len(said) > 3 else ""))
    return len(picks)


def plan(dir, src, volumes):
    """What Send to decks would change now, writing to no library (safesync's "What will change"): songs added to
    the decks, cues changed, playlists changed, and each cue of yours another app's newer edit would replace."""
    nfc = lambda r: unicodedata.normalize("NFC", r)  # noqa: E731
    name = usbroles.main_name(dir, volumes)
    stick = os.path.join(volumes, name) if name and os.path.isdir(os.path.join(volumes, name)) else ""
    songs = library(dir, src)
    off = removed.off_usb(dir) if stick else set()
    deck = [s for s in songs if nfc(s["rel"]) not in off]
    try:
        was = json.load(open(os.path.join(dir, WRITTEN)))
    except (OSError, ValueError):
        was = {}
    was = was if isinstance(was, dict) else {}
    adds = set()
    if "rekordbox" in was:  # (rekordbox on this Mac)
        have = {nfc(r) for r in was["rekordbox"]}
        adds |= {nfc(s["rel"]) for s in songs if nfc(s["rel"]) not in have}
    lab = ""
    if stick:
        uid = usbroles.info(stick, volumes)["id"]
        lab = usbroles.tag(dir, uid) or os.path.basename(stick)
        keys = [f"{k}@{n}" for k in WRITTEN_KINDS for n in {lab, os.path.basename(stick)} if f"{k}@{n}" in was]
        have = {nfc(r) for k in keys for r in was[k]}
        adds |= {nfc(s["rel"]) for s in deck if nfc(s["rel"]) not in have}
    try:
        import myplaylists
        mine = spelt_as(songs, myplaylists.deck(dir, songs, remember=False))
    except Exception:
        mine = None
    lists = playlists(deck, genres.load(dir), came_lists(dir), layout.load(dir)["other"], liked.folder(dir))
    other_lists = 0
    for kind in otherdj.active(dir):  # (Traktor, VirtualDJ on this Mac: what their run would add, dry)
        try:
            got = otherdj.write_library(kind, otherdj.library(kind), dir, src, songs, playlists(
                songs, genres.load(dir), came_lists(dir), layout.load(dir)["other"], liked.folder(dir)) if off else lists,
                mine, os.path.join(dir, "dj-backups"), dry=True)
            adds |= {nfc(r) for r in got["adds"]}
            other_lists += got["lists"]
        except Exception:
            pass
    on = {nfc(s["rel"]) for s in deck}
    mine = None if mine is None else [(i, n, [r for r in rels if nfc(r) in on]) for i, n, rels in mine]
    out = {"adds": len(adds), "lists": safesync.lists_changed(dir, lists, mine) + other_lists, "cues": 0,
           "cueSongs": 0, "yours": [], "usb": name if stick else ""}
    o = options(dir)  # the cue runs the sync would make (once(): Main, then each kept USB plugged in), each dry
    runs = [(stick, False)] if stick and (o["cues"] or o["smartCues"] != "off") else []
    if not runs and o["cues"] and otherdj.active(dir):  # (Traktor's, VirtualDJ's cues, with no USB in)
        runs = [(stick, False)]
    if not runs and smart_due(dir, src, songs, o["smartCues"], o["smartBars"], o["smartLook"], bool(stick)):
        runs = [(stick, False)]
    try:
        runs += [(p, True) for n, p in usbroles.kept(dir, volumes) if p != stick and (o["cues"] or o["smartCues"] != "off")]
    except Exception:
        pass
    for at, follow in runs if os.path.exists(PY) else ():
        job = {**cue_job(dir, src, at, [s["rel"] for s in songs], smart=o["smartCues"], keep=o["cues"],
                         bars=o["smartBars"], look=o["smartLook"], follow=follow), "preview": True}
        try:
            r = subprocess.run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "cues.py")],
                               input=json.dumps(job), capture_output=True, text=True, timeout=300)
            got = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except (subprocess.TimeoutExpired, ValueError, IndexError):
            got = {}
        out.update(cues=out["cues"] + got.get("cues", 0), cueSongs=out["cueSongs"] + got.get("songs", 0),
                   yours=(out["yours"] + (got.get("yours") or []))[:200])
    for y in out["yours"]:  # (each with the song's name as the page shows it)
        y["song"] = os.path.splitext(os.path.basename(y["rel"]))[0]
    return out


def undo_sync(d, job, vol):
    """Sync history's Undo, or its Redo (job: {"id", "redo"}), and its end for the page: done, what it left as
    the sync made it (never "Sync undone." then), or what stopped it."""
    try:
        said, kept = (safesync.redo if job.get("redo") else safesync.undo)(d, str(job.get("id") or ""), vol)
    except Exception as e:  # (never a page left saying it's running)
        said, kept = f"{'Redo' if job.get('redo') else 'Undo'} stopped: {e}"[:200], 0
    left = [] if said or job.get("redo") else safesync.left(d, str(job.get("id") or ""))
    log(d, f"SYNC UNDO PROBLEM: {said}" if said else ("sync redone" if job.get("redo") else "sync undone")
        + (f", {kept} change{'s' * (kept != 1)} made since kept" if kept else "")
        + (f", except: {'; '.join(left)}" if left else ""))
    safesync.undo_said(d, said, redo=bool(job.get("redo")), kept=kept, left=left)


if __name__ == "__main__":
    d, s = sys.argv[1], sys.argv[2]
    if "--list" in sys.argv:
        json.dump(library(d, s), sys.stdout, ensure_ascii=False)
    elif "--cues-back" in sys.argv:
        sys.exit(cues_back(d, s, os.environ.get("VOLUMES") or "/Volumes"))
    elif "--plan" in sys.argv:  # (Send to decks' "What will change": saved for the page, sync-safe.json)
        safesync.plan_put(d, plan(d, s, os.environ.get("VOLUMES") or "/Volumes"))
    elif "--undo-sync" in sys.argv:  # (on stdin, {"id", "redo"}: Sync history's Undo, or its Redo)
        undo_sync(d, json.load(sys.stdin), os.environ.get("VOLUMES") or "/Volumes")
    elif "--cue-mend" in sys.argv:  # (the Library page's Put them back, cuemend.py; on stdin {"h", "skip", "take"}:
        # the list its confirm showed, the songs unticked there, the ones a deck moved together ticked)
        job = {} if sys.stdin.isatty() else json.loads(sys.stdin.read() or "{}")
        sys.exit(cues_back(d, s, os.environ.get("VOLUMES") or "/Volumes",
                           mend={k: job[k] for k in ("h", "skip", "take") if k in job} or True))
    elif "--cue-mend-undo" in sys.argv:  # (on stdin, {"at"}: its Undo, that run alone)
        sys.exit(cues_back(d, s, os.environ.get("VOLUMES") or "/Volumes", at=str(json.load(sys.stdin)["at"])))
    elif "--drop-layout" in sys.argv:  # (Fill in from my drops: plan, go, undo or readback (every library
        # against the USB's own files, after a go), then the playlist; --skip: part
        # of a song's file name to leave out; --bars-only: a song's file name, it only gets its bar numbers, also on
        # any later run; both as often as needed; --only: a text file with the file names of the only songs it's for, one
        # on a line: nothing is written to the playlist's others; --outro-on-e: a song's
        # file name, its E is its outro; --fill-up: a song's file name, its own pads stay and the layout goes around them; --changed-since: the songs changed on the USB after it go to every library as they are;
        # --held: go, started by a program that holds the deck lock)
        a = sys.argv[sys.argv.index("--drop-layout") + 1:]
        if not a or a[0] not in ("plan", "go", "undo", "readback") or (a[0] != "undo" and len(a) < 2):
            sys.exit('dj.py <folder> <songs> --drop-layout plan|go|undo|readback "<playlist>" [--skip "<file name>"] '
                     '[--bars-only "<file name>"] [--outro-on-e "<file name>"] [--fill-up "<file name>"] [--only "<text file>"] [--changed-since "<2026-01-31 18:00>"] [--held]')
        flag = lambda f: [a[i + 1] for i, x in enumerate(a[:-1]) if x == f]  # noqa: E731
        if a[-1] in ("--skip", "--bars-only", "--only", "--outro-on-e", "--fill-up", "--changed-since"):  # (never a wider run than asked for)
            sys.exit(f"{a[-1]} needs a value.")
        sys.exit(drop_layout_said(d, s, os.environ.get("VOLUMES") or "/Volumes", a[0], a[1] if len(a) > 1 else "",
                                  flag("--skip"), flag("--bars-only"), *(flag("--only")[-1:] or [None]), flag("--outro-on-e"),
                                  (flag("--changed-since")[-1:] or [""])[0], flag("--fill-up"), "--held" in a[2:]))
    elif "--drop-fill" in sys.argv:  # (the page's Fill in from my drops, or its Undo)
        drop_fill(d, s, os.environ.get("VOLUMES") or "/Volumes", json.load(sys.stdin))
    elif "--cues-back-only" in sys.argv:  # (on stdin, {"files", "since"}: Undo of Redo auto cues)
        job = json.load(sys.stdin)
        sys.exit(cues_back(d, s, os.environ.get("VOLUMES") or "/Volumes", only=job["files"], since=job.get("since")))
    else:
        # (75: it waited its whole time for another run and gave up: usb.sh then doesn't eject under that run)
        sys.exit(75 if run(d, s, os.environ.get("VOLUMES") or "/Volumes", "--wait" in sys.argv) is False else 0)
