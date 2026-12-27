"""Traktor and VirtualDJ on this Mac: their libraries kept in step with The Crate, where that is safe.

- Only an app that is installed here is ever read or written, each one yours to switch off (dj-settings.json:
  "traktor", "vdj"); one that isn't installed shows nowhere.
- Songs, playlists, beat grids, BPM and key go one way, The Crate into the app, and only where the app has none:
  a song it has keeps its tags, grid, BPM and key; a list you made there, and a song you took out of one of The
  Crate's lists, stay as you left them (ledger.py).
- Cues go both ways through cues.py (hot cues A-H, memory cues, loops), on rekordbox's clock: an MP3's cue sits
  in Traktor and VirtualDJ where it sits in Serato and Engine DJ (shift()). A cue set or moved in the app comes in
  through cues.py's Guard: the first read of a song after this was added takes nothing in, a cue that differs
  waits for your Go on "What will change".
- Nothing is written while the app is open; its library is backed up first (dj-backups/traktor-<time>/,
  virtualdj-<time>/, the last 20 kept) and written whole and atomically (a temporary file, fsync, os.replace).
  safesync.py keeps a restore point and record-level Undo for every write (diff(), revert()).

Traktor: collection.nml (CUE_V2 START in ms from the file's start; TYPE 0 cue, 5 loop, 4 grid; HOTCUE -1 a memory
cue). VirtualDJ: database.xml (Poi Pos in seconds, Num 1-8 the hot cues; Scan Bpm in seconds per beat) and its
playlists in MyLists/*.vdjfolder. Standard library only (Python 3.9): dj.py and safesync.py run on the Mac's own.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from xml.parsers import expat

KINDS = ("traktor", "vdj")
NAMES = {"traktor": "Traktor", "vdj": "VirtualDJ"}
PREFIX = {"traktor": "traktor", "vdj": "virtualdj"}  # their backups in dj-backups/
FOLDER = "The Crate"  # the lists The Crate makes there sit in a folder of this name
LETTERS = "ABCDEFGH"
NOT_ENGINE = (".mp3", ".m4a", ".mp4", ".aac")  # (cues.py's: these start later in rekordbox, by the encoder's lead)
ENGINE_MP3 = 0.010  # (beats.py's: where Engine DJ and Serato start an MP3; Traktor and VirtualDJ are taken the same)
SAME_MS = 6  # (cues.py's: two memory cues this close are one)
KEEP = 20  # backups kept per app
OPTS = "dj-settings.json"
APPS = {"traktor": ("Traktor*.app", "Native Instruments/Traktor*.app", "Native Instruments/Traktor*/Traktor*.app"),
        "vdj": ("VirtualDJ*.app", "VirtualDJ*/VirtualDJ*.app")}
PROC = {"traktor": re.compile(r"(?i)traktor(?: pro)?(?: \d+)?"),
        "vdj": re.compile(r"(?i)virtualdj(?: ?\d+| home| pro(?: infinity)?)?")}
KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]  # a key's root, by semitone
TRAKTOR_NO_NAME = "n.n."
VDJ_DEFAULT_NAME = re.compile(r"(?i)(?:hot ?)?cue ?\d*")


# ---- which apps are here -----------------------------------------------------------------------------------

def _home():
    return os.path.expanduser("~")


def _apps():
    """The folders apps are installed in. Tests name theirs (CRATE_APPS); a test that doesn't sees none, so a
    test run never finds the Mac's own apps (nor reads or writes their libraries)."""
    env = os.environ.get("CRATE_APPS")
    if env is not None:
        return [p for p in env.split(os.pathsep) if p]
    if "unittest" in sys.modules:
        return []
    return ["/Applications", os.path.join(_home(), "Applications")]


def installed(kind):
    return any(glob.glob(os.path.join(d, pat)) for d in _apps() for pat in APPS[kind])


def mylists(lib):
    """VirtualDJ's playlists folder, beside its database."""
    return os.path.join(os.path.dirname(lib), "MyLists")


def library(kind):
    """The library file the app uses on this Mac (the newest, when several versions are), or ""."""
    home = _home()
    if kind == "traktor":
        found = glob.glob(os.path.join(home, "Documents", "Native Instruments", "Traktor*", "collection.nml"))
    else:
        found = [os.path.join(home, "Library", "Application Support", "VirtualDJ", "database.xml"),
                 os.path.join(home, "Documents", "VirtualDJ", "database.xml")]
    found = [f for f in found if os.path.isfile(f)]
    return max(found, key=lambda f: (os.path.getmtime(f), f)) if found else ""


def on(dir, kind):
    """Your switch for this app on the page (on until you switch it off)."""
    try:
        with open(os.path.join(dir, OPTS)) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    return not (isinstance(got, dict) and got.get(kind) is False)


def active(dir):
    """The apps to keep in step this run: installed, switched on, and with a library here."""
    return [k for k in KINDS if installed(k) and on(dir, k) and library(k)]


def status(dir):
    """The page's rows: one per installed app (none shows for an app that isn't here)."""
    here = [k for k in KINDS if installed(k)]
    names = (_ps() or []) if here else []
    return [{"kind": k, "name": NAMES[k], "on": on(dir, k), "found": bool(library(k)),
             "open": any(PROC[k].fullmatch(n) for n in names)} for k in here]


def _ps():
    """The names of the programs running (their file names), or None when that can't be read."""
    try:
        out = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [os.path.basename(line.strip()) for line in out.splitlines() if line.strip()]


def open_in(names):
    """The apps among these program names (safesync.apps_open's list)."""
    return [NAMES[k] for k in KINDS if any(PROC[k].fullmatch(n) for n in names)]


def open_now():
    return open_in(_ps() or [])


def running(kind, unsure=True):
    """The app open on this Mac (unsure: what to say when that can't be told; open, so nothing is written)."""
    names = _ps()
    if names is None:
        return unsure
    return any(PROC[kind].fullmatch(n) for n in names)


# ---- clock, files, backups ---------------------------------------------------------------------------------

def shift(rel, lead):
    """Seconds the app's clock runs ahead of rekordbox's on this song: an MP3 (or M4A) starts where Engine DJ and
    Serato start it (cues.py smart_clock), rekordbox later by the encoder's lead; any other file starts the same."""
    return (lead - ENGINE_MP3) if lead and os.path.splitext(rel)[1].lower() in NOT_ENGINE else 0.0


def to_app(ms, sh):
    return ms - sh * 1000


def to_rb(app_ms, sh):
    return int(round(app_ms + sh * 1000))


def spot(had, ms, sh):
    """Where ms goes in the app, in its own ms: what is there already (had, None for nothing) when it reads as that
    very ms (a name put on a cue never moves it), else ms's own."""
    try:
        return float(had) if to_rb(float(had), sh) == ms else to_app(ms, sh)
    except (TypeError, ValueError, OverflowError):
        return to_app(ms, sh)


def _put(path, data):
    """Writes a file whole: a temporary file beside it, synced to disk, then put in its place in one step."""
    tmp = path + ".crate-tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        shutil.copymode(path, tmp)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        fd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _stat(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size


def backup(kind, lib, backups):
    """A copy of the app's library (and VirtualDJ's playlists) in dj-backups/, before anything is written."""
    os.makedirs(backups, exist_ok=True)
    label, stamp = PREFIX[kind], time.strftime("%Y%m%d-%H%M%S")
    out, n = os.path.join(backups, f"{label}-{stamp}"), 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(backups, f"{label}-{stamp}-{n}")
    os.makedirs(out)
    shutil.copy2(lib, os.path.join(out, os.path.basename(lib)))
    lists = mylists(lib) if kind == "vdj" else ""
    if lists and os.path.isdir(lists):
        shutil.copytree(lists, os.path.join(out, "lists"), symlinks=True)
    with open(os.path.join(out, ".from"), "w") as f:
        json.dump({"path": lib, **({"lists": lists} if lists else {})}, f)
    for old in _copies(backups, kind)[:-KEEP]:
        shutil.rmtree(os.path.join(backups, old), ignore_errors=True)
    return out


def _copies(backups, kind):
    """This app's backups in dj-backups/, the oldest first."""
    got = []
    for f in os.listdir(backups) if os.path.isdir(backups) else ():
        m = re.fullmatch(re.escape(PREFIX[kind]) + r"-(\d{8}-\d{6})(?:-(\d+))?", f)
        if m:
            got.append(((m.group(1), int(m.group(2) or 1)), f))
    return [f for _, f in sorted(got)]


PROLOG = re.compile(r"\ufeff?(?:\s|<\?.*?\?>|<!--.*?-->)*", re.S)  # (before the root: BOM, declaration, comments)
XML_SPACE = " \t\r\n"
START_TAG = re.compile(r"""<[^\s/>]+(?:\s+[^\s=/>]+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*/?>""")


def _no_dtd(raw):
    """The file's bytes, refused when it declares a DOCTYPE or an entity: no library of Traktor's or VirtualDJ's
    has one, and the Mac's own Python (expat 2.2.8) would expand one built to blow up (billion laughs)."""
    if re.search(rb"<!(?:DOCTYPE|ENTITY)", raw.replace(b"\0", b"")):
        raise ValueError("the library file declares a DOCTYPE or entity, so it isn't read")
    return raw


def _epilog(text, start, root, raw):
    """What follows the root element, kept exactly: whitespace, comments and processing instructions. They're taken
    off the end one at a time, so a long run of them is read once (a regex search from the front tried again at
    every spot: 200k spaces held a sync for minutes)."""
    tag = START_TAG.match(text, start)
    if tag and tag.group(0).endswith("/>"):  # (<NML/>: the root is just its start tag)
        return text[tag.end():]
    name = root.tag.rpartition("}")[2]
    i, sure = len(text), not name.endswith("-")  # (an end tag like </a--> reads as a comment's end)
    while sure and i > start:
        if text[i - 1] in XML_SPACE:
            i -= 1
        elif text.endswith("-->", start, i) and text.rfind("<!--", start, i - 3) >= 0:  # (a comment can't hold "--")
            i = text.rfind("<!--", start, i - 3)
        elif text.endswith("?>", start, i) and text.rfind("<?", start, i - 2) >= 0:
            i = text.rfind("<?", start, i - 2)
            sure = text.rfind("?>", start, i) >= text.rfind("<?", start, i) + 2  # (no "<?" left open before it)
        else:
            break
    shut = re.compile(r"</(?:[^\s<>/:]+:)?%s\s*>" % re.escape(name))
    k = text.rfind("</", start, i)
    if sure and k >= 0 and shut.fullmatch(text, k, i):
        return text[i:]
    try:  # (a processing instruction holding "<?": the parser says where the root's end tag is)
        p, at = expat.ParserCreate(), [0]
        p.EndElementHandler = lambda _: at.__setitem__(0, p.CurrentByteIndex)
        p.Parse(raw, True)
        end = shut.match(text, len(raw[:at[0]].decode("utf-8", "replace")))
    except expat.ExpatError:
        end = None
    return text[end.end():] if end else text[i:]


def _parse(path):
    """(the XML tree, (what the file has before and after its root, kept exactly: a BOM, the declaration,
    comments, line ends), whether its lines end in CRLF)."""
    with open(path, "rb") as f:
        raw = _no_dtd(f.read())
    tree = ET.ElementTree(ET.fromstring(raw))
    text = raw.decode("utf-8", "replace")
    head = PROLOG.match(text).group(0)
    return tree, (head, _epilog(text, len(head), tree.getroot(), raw)), "\r\n" in text[:4096]


def _bytes(kind, tree, decl, crlf):
    body = ET.tostring(tree.getroot(), encoding="unicode", short_empty_elements=(kind != "traktor"))
    text = decl[0] + body + decl[1]
    if crlf:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return text.encode("utf-8")


def _norm(p):
    return unicodedata.normalize("NFC", os.path.normpath(p)).casefold()


def _index(src, rels):
    """{a song's file, as compared: rel} (the music folder as given and as it really is)."""
    out = {}
    for root in {src, os.path.realpath(src)}:
        for rel in rels:
            out[_norm(os.path.join(root, rel))] = rel
    return out


def _sig(els):
    return hashlib.sha1(json.dumps([sorted(e.attrib.items()) for e in els]).encode()).hexdigest()


# ---- Traktor's collection.nml ------------------------------------------------------------------------------

def _volumes():
    return os.environ.get("VOLUMES") or "/Volumes"


def _tpaths(loc, volumes):
    """Where a Traktor entry's file may be: its DIR on the Mac's own disk, or on the volume it names."""
    p = (loc.get("DIR") or "").replace("/:", "/") + (loc.get("FILE") or "")
    out = [p]
    if loc.get("VOLUME"):
        out.append(os.path.join(volumes, loc.get("VOLUME")) + p)
    return out


def _tkey(loc):
    return (loc.get("VOLUME") or "") + (loc.get("DIR") or "") + (loc.get("FILE") or "")


def _tloc(path, volumes, boot):
    """(VOLUME, DIR, FILE) for a file, as Traktor writes them."""
    root = volumes.rstrip("/") + "/"
    if path.startswith(root):
        vol, _, rest = path[len(root):].partition("/")
        rest = "/" + rest
    else:
        vol, rest = boot, path
    d, f = os.path.split(rest)
    return vol, "".join("/:" + x for x in d.split("/") if x) + "/:", f


def _tentries(tree, src, rels, volumes):
    """{rel: ENTRY} for the songs Traktor's collection has, and every ENTRY by its key."""
    want, out, keys = _index(src, rels), {}, {}
    coll = tree.getroot().find("COLLECTION")
    for e in coll.findall("ENTRY") if coll is not None else ():
        loc = e.find("LOCATION")
        if loc is None:
            continue
        keys[_tkey(loc)] = e
        for p in _tpaths(loc, volumes):
            rel = want.get(_norm(p))
            if rel is not None and rel not in out:
                out[rel] = e
                break
    return out, keys


def _tcues(e, sh):
    """(cues.py's {key: cue}, the pads Traktor holds something else on) for one entry."""
    cues, reserved = {}, []
    for c in e.findall("CUE_V2"):
        try:
            kind, start = int(c.get("TYPE", "0")), float(c.get("START", "0"))
            length, hot = float(c.get("LEN", "0") or 0), int(c.get("HOTCUE", "-1"))
        except ValueError:
            continue
        key = f"hot:{LETTERS[hot]}" if 0 <= hot < 8 else None
        if kind in (0, 5):
            v = {"ms": to_rb(start, sh)}
            if kind == 5 and length > 0:
                v["end"] = to_rb(start + length, sh)
            name = c.get("NAME") or ""
            if name and name != TRAKTOR_NO_NAME:
                v["name"] = name
            cues[key or f"mem:{v['ms']}"] = v
        elif key and not (kind == 4 and c.get("NAME") == "AutoGrid"):  # (Traktor's own grid marker on pad 1: free)
            reserved.append(key)
    return cues, reserved


def _ttime(e, fallback):
    try:
        y, m, d = (int(x) for x in e.get("MODIFIED_DATE", "").split("/"))
        return time.mktime((y, m, d, 0, 0, 0, 0, 0, -1)) + int(e.get("MODIFIED_TIME", "0"))
    except (ValueError, OverflowError):
        return fallback


def _tset(e, key, v, sh):
    """One cue slot of an entry set (v) or taken off (None)."""
    cues = e.findall("CUE_V2")
    if key.startswith("hot:"):
        hot = LETTERS.index(key[4:])
        here = [c for c in cues if c.get("HOTCUE") == str(hot)]
        if any(c.get("TYPE") not in ("0", "4", "5") or c.get("TYPE") == "4" and c.get("NAME") != "AutoGrid"
               for c in here):  # (a pad Traktor holds something else on: never his to lose)
            return
        for c in here:
            if c.get("TYPE") == "4":  # (Traktor's AutoGrid on the pad: kept, off the pad)
                c.set("HOTCUE", "-1")
        here = [c for c in here if c.get("TYPE") in ("0", "5")]
    else:
        hot, ms = -1, int(key[4:])
        here = [c for c in cues if c.get("HOTCUE", "-1") == "-1" and c.get("TYPE") in ("0", "5")
                and abs(to_rb(float(c.get("START", "0") or 0), sh) - ms) <= SAME_MS]
    if v is None:
        for c in here:
            e.remove(c)
        return
    c = here[0] if here else ET.SubElement(e, "CUE_V2")
    start, end = spot(c.get("START"), v["ms"], sh), v.get("end")
    try:
        was_end = float(c.get("START")) + float(c.get("LEN"))
    except (TypeError, ValueError):
        was_end = None
    attrs = {"NAME": v.get("name") or TRAKTOR_NO_NAME, "DISPL_ORDER": c.get("DISPL_ORDER", "0"),
             "TYPE": "5" if end else "0", "START": "%.6f" % start,
             "LEN": "%.6f" % (spot(was_end, end, sh) - start if end else 0), "REPEATS": c.get("REPEATS", "-1"),
             "HOTCUE": str(hot)}
    c.attrib.update(attrs)  # (what Traktor keeps on it that The Crate doesn't know, a COLOR, stays as it was)


# ---- VirtualDJ's database.xml ------------------------------------------------------------------------------

def _vsongs(tree, src, rels):
    want, out, keys = _index(src, rels), {}, {}
    for s in tree.getroot().findall("Song"):
        p = s.get("FilePath") or ""
        keys[p] = s
        rel = want.get(_norm(p)) if p else None
        if rel is not None and rel not in out:
            out[rel] = s
    return out, keys


def _vnum(p):
    try:
        n = int(p.get("Num", ""))
    except ValueError:
        return None
    return n if 1 <= n <= 8 else None


def _vcues(s, sh):
    cues, reserved = {}, []
    for p in s.findall("Poi"):
        n = _vnum(p)
        if n is None:
            continue
        key = f"hot:{LETTERS[n - 1]}"
        if (p.get("Type") or "cue") != "cue":  # (a saved loop, an action: VirtualDJ's own, that pad left alone)
            reserved.append(key)
            continue
        try:
            v = {"ms": to_rb(float(p.get("Pos", "0")) * 1000, sh)}
        except ValueError:
            continue
        name = p.get("Name") or ""
        if name and not VDJ_DEFAULT_NAME.fullmatch(name):
            v["name"] = name
        try:
            if p.get("Color"):
                v["color"] = "#%06x" % (int(p.get("Color")) & 0xFFFFFF)
        except ValueError:
            pass
        cues[key] = v
    return cues, reserved


def _vset(s, key, v, sh):
    if not key.startswith("hot:"):
        return
    n = LETTERS.index(key[4:]) + 1
    if any(_vnum(p) == n and (p.get("Type") or "cue") != "cue" for p in s.findall("Poi")):
        return  # (a pad VirtualDJ holds a loop or an action on)
    here = [p for p in s.findall("Poi") if _vnum(p) == n and (p.get("Type") or "cue") == "cue"]
    if v is None:
        for p in here:
            s.remove(p)
        return
    p = here[0] if here else ET.SubElement(s, "Poi")
    try:
        had = float(p.get("Pos")) * 1000
    except (TypeError, ValueError):
        had = None
    keep = {k: x for k, x in p.attrib.items() if k not in ("Pos", "Num", "Type", "Name", "Color")}
    p.attrib.clear()
    if v.get("name"):
        p.set("Name", v["name"])
    p.set("Pos", "%.6f" % (spot(had, v["ms"], sh) / 1000))
    p.set("Num", str(n))
    if v.get("color"):
        p.set("Color", str(0xFF000000 | int(v["color"].lstrip("#")[:6], 16)))
    p.set("Type", "cue")
    p.attrib.update(keep)


# ---- cues (read and written by cues.py) --------------------------------------------------------------------

def read_cues(kind, lib, src, rels, lead_fn):
    """{rel: {"cues": {key: cue on rekordbox's clock}, "time", "reserved": [pads the app holds something else on],
    "id", "sig"}} for the songs the app's library has."""
    tree = _parse(lib)[0]
    when = os.path.getmtime(lib)
    out = {}
    if kind == "traktor":
        found = _tentries(tree, src, rels, _volumes())[0]
        for rel, e in found.items():
            cues, reserved = _tcues(e, shift(rel, lead_fn(rel)))
            out[rel] = {"cues": cues, "time": _ttime(e, when), "reserved": reserved,
                        "id": _tkey(e.find("LOCATION")), "sig": _sig(e.findall("CUE_V2"))}
    else:
        found = _vsongs(tree, src, rels)[0]
        for rel, s in found.items():
            cues, reserved = _vcues(s, shift(rel, lead_fn(rel)))
            out[rel] = {"cues": cues, "time": when, "reserved": reserved, "id": s.get("FilePath"),
                        "sig": _sig(s.findall("Poi"))}
    return out


def write_cues(kind, lib, w, backups, lead_fn, have):
    """Puts cues.py's writes ({rel: {key: cue, or None to take it off}}) in the app's library, backed up first.
    A song whose cues changed there since they were read is left for the next run: returns those songs."""
    if running(kind):
        raise RuntimeError(f"{NAMES[kind]} is open")
    at = _stat(lib)
    tree, decl, crlf = _parse(lib)
    if kind == "traktor":
        by = _tentries(tree, "/", [], _volumes())[1]
    else:
        by = _vsongs(tree, "/", [])[1]
    skipped, changed = [], False
    for rel, keys in w.items():
        h = have.get(rel) or {}
        el = by.get(h.get("id"))
        if el is None or _sig(el.findall("CUE_V2" if kind == "traktor" else "Poi")) != h.get("sig"):
            skipped.append(rel)
            continue
        sh = shift(rel, lead_fn(rel))
        for key, v in sorted(keys.items()):
            (_tset if kind == "traktor" else _vset)(el, key, v, sh)
            changed = True
    if changed:
        backup(kind, lib, backups)
        data = _bytes(kind, tree, decl, crlf)
        if _stat(lib) != at or running(kind):
            raise RuntimeError(f"{NAMES[kind]}'s library changed while saving; nothing was written")
        _put(lib, data)
    return skipped


# ---- songs, playlists, grids, BPM and key (The Crate into the app) ------------------------------------------

def _camelot(k):
    """(root semitone, minor) for a key, or None."""
    try:
        import myplaylists
        c = myplaylists.wheel(k)
    except Exception:
        c = ""
    m = re.fullmatch(r"(\d{1,2})([AB])", c or "")
    if not m:
        return None
    n, minor = int(m.group(1)), m.group(2) == "A"
    return ((9 if minor else 0) + 7 * (n - 8)) % 12, minor


def _downbeat(song, rel):
    """(BPM, the first downbeat in the app's ms) of The Crate's beat grid for a song, or None."""
    g = song.get("grid") or song.get("own_grid")
    if not isinstance(g, dict) or not g.get("bpm") or not g.get("secs") or "first" not in g:
        return None
    try:
        import beats
        t = next((t for t, k in beats.times({"bar": 0, "lead": 0, **g}, "rekordbox") if k == 1), None)
    except Exception:
        return None
    if t is None:
        return None
    return float(g["bpm"]), to_app(t * 1000, shift(rel, g.get("lead") or 0))


def _tfill(e, song, rel, made):
    """Traktor: TEMPO, key and a grid marker where the entry has none (never on a locked one)."""
    if e.get("LOCK") == "1":
        return False
    did = False
    grid = _downbeat(song, rel)
    tempo = e.find("TEMPO")
    had = tempo.get("BPM") if tempo is not None else None
    if grid and tempo is None:
        tempo = ET.SubElement(e, "TEMPO", {"BPM": "%.6f" % grid[0], "BPM_QUALITY": "100.000000"})
        did = True
    key = _camelot(song.get("musical_key"))
    if key and e.find("MUSICAL_KEY") is None:
        ET.SubElement(e, "MUSICAL_KEY", {"VALUE": str(key[0] + 12 * key[1])})
        did = True
    try:
        same = had is None or abs(float(had) - grid[0]) < 0.01 if grid else False
    except ValueError:
        same = False
    if grid and same and not any(c.get("TYPE") == "4" for c in e.findall("CUE_V2")):
        ET.SubElement(e, "CUE_V2", {"NAME": "Beat Marker", "DISPL_ORDER": "0", "TYPE": "4", "START": "%.6f" % grid[1],
                                    "LEN": "0.000000", "REPEATS": "-1", "HOTCUE": "-1"})
        did = True
    return did and not made


def _vfill(s, song, rel, made):
    """VirtualDJ: BPM, key and the beat grid's first beat where the song has none."""
    did = False
    grid = _downbeat(song, rel)
    scan = s.find("Scan")
    had = scan.get("Bpm") if scan is not None else None
    if scan is None and (grid or song.get("musical_key")):
        scan = ET.SubElement(s, "Scan")
    if grid and scan is not None and not had:
        scan.set("Bpm", "%.6f" % (60 / grid[0]))
        did = True
    key = _camelot(song.get("musical_key"))
    if key and scan is not None and not scan.get("Key"):
        scan.set("Key", KEYS[key[0]] + ("m" if key[1] else ""))
        did = True
    try:
        same = not had or abs(60 / float(had) - grid[0]) < 0.01 if grid else False
    except (ValueError, ZeroDivisionError):
        same = False
    if grid and same and not any(p.get("Type") == "beatgrid" for p in s.findall("Poi")):
        ET.SubElement(s, "Poi", {"Pos": "%.6f" % (grid[1] / 1000), "Type": "beatgrid"})
        did = True
    return did and not made


def _tnew(coll, song, path, volumes, boot, ids):
    vol, d, f = _tloc(path, volumes, boot)
    now = time.localtime()
    e = ET.SubElement(coll, "ENTRY", {"MODIFIED_DATE": time.strftime("%Y/%m/%d", now),
                                      "MODIFIED_TIME": str(now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec),
                                      "TITLE": song.get("title") or os.path.splitext(f)[0],
                                      "ARTIST": song.get("artist") or ""})
    ET.SubElement(e, "LOCATION", {"DIR": d, "FILE": f, "VOLUME": vol, **({"VOLUMEID": ids[vol]} if ids.get(vol) else {})})
    if song.get("album"):
        ET.SubElement(e, "ALBUM", {"TITLE": song["album"]})
    info = {"IMPORT_DATE": time.strftime("%Y/%m/%d", now)}
    if song.get("bitrate"):
        info["BITRATE"] = str(int(song["bitrate"]) * 1000)
    if song.get("length"):
        info["PLAYTIME"] = str(int(round(float(song["length"]))))
        info["PLAYTIME_FLOAT"] = "%.6f" % float(song["length"])
    if song.get("size"):
        info["FILESIZE"] = str(int(song["size"]) // 1024)
    ET.SubElement(e, "INFO", info)
    return e


def _vnew(root, song, path):
    s = ET.SubElement(root, "Song", {"FilePath": path, "FileSize": str(int(song.get("size") or 0))})
    tags = {"Author": song.get("artist") or "", "Title": song.get("title") or os.path.splitext(os.path.basename(path))[0]}
    if song.get("album"):
        tags["Album"] = song["album"]
    ET.SubElement(s, "Tags", tags)
    info = {}
    if song.get("length"):
        info["SongLength"] = "%.6f" % float(song["length"])
    if song.get("bitrate"):
        info["Bitrate"] = str(int(song["bitrate"]))
    ET.SubElement(s, "Infos", info)
    return s


def _safe(name):
    return re.sub(r'[\\/:*?"<>|%\x00-\x1f]', "-", name).strip() or "-"


def _tlists(root):
    """Traktor's playlist tree: ($ROOT node or None, {path: PLAYLIST node}, {path: FOLDER node})."""
    pl = root.find("PLAYLISTS")
    top = pl.find("NODE") if pl is not None else None
    lists, folders = {}, {}

    def walk(node, path):
        sub = node.find("SUBNODES")
        for n in sub.findall("NODE") if sub is not None else ():
            p = path + "/" + (n.get("NAME") or "")
            if n.get("TYPE") == "FOLDER":
                folders[p] = n
                walk(n, p)
            elif n.get("TYPE") == "PLAYLIST":
                lists[p] = n
    if top is not None:
        walk(top, "")
    return top, lists, folders


def _tlist_keys(node):
    pl = node.find("PLAYLIST")
    return [k.get("KEY") for k in pl.iter("PRIMARYKEY")] if pl is not None else []


def _tsubnodes(node):
    sub = node.find("SUBNODES")
    if sub is None:
        sub = ET.SubElement(node, "SUBNODES", {"COUNT": "0"})
    return sub


def _tcount(node):
    sub = node.find("SUBNODES")
    if sub is not None:
        sub.set("COUNT", str(len(sub.findall("NODE"))))


def _tfolder(top, path):
    """The folder at this path in Traktor's playlist tree, made where it isn't there."""
    node = top
    for part in [p for p in path.split("/") if p]:
        sub = _tsubnodes(node)
        nxt = next((n for n in sub.findall("NODE") if n.get("TYPE") == "FOLDER" and n.get("NAME") == part), None)
        if nxt is None:
            nxt = ET.SubElement(sub, "NODE", {"TYPE": "FOLDER", "NAME": part})
            ET.SubElement(nxt, "SUBNODES", {"COUNT": "0"})
            _tcount(node)
        node = nxt
    return node


def _tput_list(top, folder, name, keys):
    parent = _tfolder(top, folder)
    sub = _tsubnodes(parent)
    node = next((n for n in sub.findall("NODE") if n.get("TYPE") == "PLAYLIST" and n.get("NAME") == name), None)
    if node is None:
        node = ET.SubElement(sub, "NODE", {"TYPE": "PLAYLIST", "NAME": name})
        _tcount(parent)
    pl = node.find("PLAYLIST")
    if pl is None:
        pl = ET.SubElement(node, "PLAYLIST", {"ENTRIES": "0", "TYPE": "LIST", "UUID": uuid.uuid4().hex})
    for x in list(pl):
        pl.remove(x)
    for k in keys:
        ET.SubElement(ET.SubElement(pl, "ENTRY"), "PRIMARYKEY", {"TYPE": "TRACK", "KEY": k})
    pl.set("ENTRIES", str(len(keys)))


def _tdrop_list(top, folder, name):
    parent = _tfolder(top, folder)
    sub = _tsubnodes(parent)
    for n in sub.findall("NODE"):
        if n.get("TYPE") == "PLAYLIST" and n.get("NAME") == name:
            sub.remove(n)
    _tcount(parent)


def _vread_list(path):
    try:
        with open(path, "rb") as f:
            root = ET.fromstring(_no_dtd(f.read()))
    except (OSError, ValueError, ET.ParseError):
        return None
    return [s.get("path") or "" for s in root.findall("song")]


def _vlist_bytes(items):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<VirtualFolder>"]
    for i, (path, song) in enumerate(items):
        e = ET.Element("song", {"path": path, "size": str(int(song.get("size") or 0)), "artist": song.get("artist") or "",
                                "title": song.get("title") or "", "idx": str(i)})
        lines.append(" " + ET.tostring(e, encoding="unicode"))
    lines.append("</VirtualFolder>")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def write_library(kind, lib, dir, src, songs, lists, mine, backups, dry=False, folders=()):
    """The Crate's songs and playlists into the app's library, and each song's beat grid, BPM and key where it
    has none. Your own playlists (`mine`) go in "My playlists", or in a folder of yours beside it (`folders`,
    myplaylists.folders; ledger.put_mine). Returns a short line of what it did ("" when it was in step), or with
    dry: {"adds": songs it would add, "lists": lists it would change}, writing nothing."""
    import ledger
    if not dry and running(kind):
        return f"{NAMES[kind]} is open: its library is brought up to date once it closes"
    src = unicodedata.normalize("NFC", src).rstrip("/")
    by_rel = {unicodedata.normalize("NFC", s["rel"]): s for s in songs}
    rels = list(by_rel)
    path_of = lambda rel: os.path.join(src, rel)  # noqa: E731
    at = _stat(lib)
    tree, decl, crlf = _parse(lib)
    root, volumes = tree.getroot(), _volumes()
    key_name = f"{PREFIX[kind]}:{lib}"
    rec = ledger.one(dir, key_name)
    seen = set(rec.get("songs", []))
    first = "songs" not in rec
    if kind == "traktor":
        coll = root.find("COLLECTION")
        if coll is None:
            coll = ET.SubElement(root, "COLLECTION", {"ENTRIES": "0"})
        found, by_key = _tentries(tree, src, rels, volumes)
        boot, ids = "Macintosh HD", {}
        for e in coll.findall("ENTRY"):
            loc = e.find("LOCATION")
            if loc is None:
                continue
            if loc.get("VOLUMEID") and loc.get("VOLUME") not in ids:
                ids[loc.get("VOLUME")] = loc.get("VOLUMEID")
            if loc.get("VOLUME") and os.path.exists(_tpaths(loc, volumes)[0]):
                boot = loc.get("VOLUME")
        key_of = {rel: _tkey(e.find("LOCATION")) for rel, e in found.items()}
    else:
        found, by_key = _vsongs(tree, src, rels)
        key_of = {rel: s.get("FilePath") for rel, s in found.items()}
    # a song new to The Crate goes in; one it put there before that you took out stays out (first run: every one
    # it doesn't have, as no record says otherwise)
    adds = [r for r in rels if r not in found and (first or r not in seen) and os.path.isfile(path_of(r))]
    filled = 0
    if not dry:
        for rel in adds:
            if kind == "traktor":
                found[rel] = _tnew(coll, by_rel[rel], path_of(rel), volumes, boot, ids)
                key_of[rel] = _tkey(found[rel].find("LOCATION"))
            else:
                found[rel] = _vnew(root, by_rel[rel], path_of(rel))
                key_of[rel] = path_of(rel)
        for rel, el in found.items():
            if (_tfill if kind == "traktor" else _vfill)(el, by_rel[rel], rel, rel in adds):
                filled += 1
        if kind == "traktor":
            coll.set("ENTRIES", str(len(coll.findall("ENTRY"))))
    there = set(found) | (set(adds) if dry else set())
    rel_of = {k: r for r, k in key_of.items()}
    to_key = lambda k: rel_of.get(k) or ("path:" + k)  # noqa: E731
    want = []
    for name, items in lists:
        rs = [unicodedata.normalize("NFC", s["rel"] if isinstance(s, dict) else s) for s in items]
        want.append((_safe(name), [r for r in dict.fromkeys(rs) if r in there]))
    # the lists there now: The Crate's folder, and your own playlists' folders (only those it made, ledger.put_mine)
    own = rec.setdefault("mine", {}) if mine or ("mine" in rec and mine is not None) else {}
    if kind == "traktor":
        top, tl, tf = _tlists(root)
        if top is None:
            pl = root.find("PLAYLISTS")
            pl = pl if pl is not None else ET.SubElement(root, "PLAYLISTS")
            top = ET.SubElement(pl, "NODE", {"TYPE": "FOLDER", "NAME": "$ROOT"})
            ET.SubElement(top, "SUBNODES", {"COUNT": "0"})
            tl, tf = {}, {}
        tops = {p.strip("/"): p.strip("/") for p in list(tl) + list(tf) if p.count("/") == 1}
        current = [(p.split("/")[-1], [to_key(k) for k in _tlist_keys(n)]) for p, n in tl.items()
                   if p.startswith("/" + FOLDER + "/") and p.count("/") == 2]
    else:
        ldir = mylists(lib)
        names = sorted(os.listdir(ldir)) if os.path.isdir(ldir) else []
        tops = {n[:-len(".vdjfolder")] if n.endswith(".vdjfolder") else n: n for n in names}
        tops = {k: k for k in tops}
        cdir = os.path.join(ldir, FOLDER)
        current = []
        for f in sorted(os.listdir(cdir)) if os.path.isdir(cdir) else []:
            got = _vread_list(os.path.join(cdir, f)) if f.endswith(".vdjfolder") else None
            if got is not None:
                current.append((f[:-len(".vdjfolder")], [to_key(p) for p in got]))
    lseen = set(rec.get("seen", [])) if "seen" in rec else {k for _, ks in current for k in ks}
    fresh = {r for _, rs in want for r in rs if r not in lseen}
    lists_now, delete = ledger.plan(rec, current, want, fresh, ())
    rec["seen"] = sorted(lseen | {r for _, rs in want for r in rs})
    out_key = lambda k: k[5:] if k.startswith("path:") else key_of[k]  # noqa: E731
    now_of = dict(current)
    lchanged = [n for n, ks in lists_now if now_of.get(n) != ks] + list(delete)
    own_now, acts = {}, []  # ({a folder: its lists as they will be}, [what is done once the library is backed up])

    def own_lists(t):
        if t not in own_now and kind == "traktor":
            own_now[t] = [(p.split("/")[-1], [to_key(k) for k in _tlist_keys(n)]) for p, n in tl.items()
                          if p.startswith("/" + t + "/") and p.count("/") == 2] if "/" + t in tf else None
        elif t not in own_now:
            d = os.path.join(ldir, t)
            own_now[t] = [(f[:-len(".vdjfolder")], [to_key(p) for p in _vread_list(os.path.join(d, f)) or []])
                          for f in sorted(os.listdir(d)) if f.endswith(".vdjfolder")] if os.path.isdir(d) else None
        return own_now[t]

    def own_act(what, *a):
        acts.append((what, a))
        lchanged.append(a[0])

    def own_made(name):
        tops[name], own_now[name] = name, []
        return name

    def own_name(t, name):
        own_lists(t)
        tops.pop(t)
        tops[name], own_now[name] = name, own_now.pop(t)
        own_act("folder", t, name)
        return name

    def own_gone(t):  # (a folder in it, or a list of another kind, is yours: it stays)
        if kind == "traktor":
            if any(n.get("TYPE") != "PLAYLIST" for n in _tsubnodes(_tfolder(top, t)).findall("NODE")):
                return False
        elif os.path.isdir(os.path.join(ldir, t)) and any(
                not f.endswith(".vdjfolder") and f != ".DS_Store" for f in os.listdir(os.path.join(ldir, t))):
            return False
        own_act("gone", t)

    def own_fill(t, final, gone, renames):
        for a, b in renames:
            own_act("rename", t, a, b)
        for n in gone:
            own_act("delete", t, n)
        was = {dict(renames).get(n, n): ks for n, ks in own_lists(t)}
        for n, ks in final:
            if was.get(n) != ks:
                own_act("put", t, n, ks)
        own_now[t] = final
    if mine is not None:
        nfc = lambda r: unicodedata.normalize("NFC", r)  # noqa: E731
        ledger.put_mine(own, [(i, _safe(n), [nfc(r) for r in rs if nfc(r) in there]) for i, n, rs in mine],
                        [(i, _safe(n).strip(" .") or "-", ids) for i, n, ids in folders or ()], lambda: tops, own_lists,
                        own_made, own_name, own_gone, own_fill)
    if dry:
        return {"adds": set(adds), "lists": len(lchanged)}
    if not adds and not filled and not lchanged:
        rec["songs"] = sorted(seen | set(rels))
        ledger.keep(dir, key_name, rec)
        return ""
    backup(kind, lib, backups)
    if kind == "traktor":
        for n in delete:
            _tdrop_list(top, FOLDER, n)
        for n, ks in lists_now:
            if now_of.get(n) != ks:
                _tput_list(top, FOLDER, n, [out_key(k) for k in ks])
        lists_in = lambda t: _tsubnodes(_tfolder(top, t)).findall("NODE")  # noqa: E731
        for what, (t, *a) in acts:
            if what == "folder":
                _tfolder(top, t).set("NAME", a[0])
            elif what == "gone":
                _tsubnodes(top).remove(_tfolder(top, t))
            elif what == "rename":
                for n in lists_in(t):
                    if n.get("TYPE") == "PLAYLIST" and n.get("NAME") == a[0]:
                        n.set("NAME", a[1])
            elif what == "delete":
                _tdrop_list(top, t, a[0])
            else:
                _tput_list(top, t, a[0], [out_key(k) for k in a[1]])
        _tcount(top)
        data = _bytes(kind, tree, decl, crlf)
        if _stat(lib) != at or running(kind):
            raise RuntimeError("Traktor's collection changed while saving; nothing was written")
        _put(lib, data)
    else:
        data = _bytes(kind, tree, decl, crlf)
        if adds or filled:
            if _stat(lib) != at or running(kind):
                raise RuntimeError("VirtualDJ's database changed while saving; nothing was written")
            _put(lib, data)
        ldir = mylists(lib)
        item = lambda k: (out_key(k), by_rel.get(k) or {})  # noqa: E731
        file = lambda t, n: os.path.join(ldir, t, n + ".vdjfolder")  # noqa: E731

        def gone(t, n):  # (kept with this run's backup, each by its own name there)
            if os.path.isfile(file(t, n)):
                to, k = os.path.join(backups, os.path.basename(_latest(backups, kind)), "gone-" + n), 2
                while os.path.exists(to + (f" ({k})" if k > 2 else "") + ".vdjfolder"):
                    k += 1
                os.replace(file(t, n), to + (f" ({k})" if k > 2 else "") + ".vdjfolder")

        def fill(t, n, ks):
            os.makedirs(os.path.join(ldir, t), exist_ok=True)
            if not os.path.exists(file(t, n)):
                open(file(t, n), "ab").close()
            _put(file(t, n), _vlist_bytes([item(k) for k in ks]))
        for n in delete:
            gone(FOLDER, n)
        for n, ks in lists_now:
            if now_of.get(n) != ks:
                fill(FOLDER, n, ks)
        for what, (t, *a) in acts:
            if what == "folder":
                if os.path.isdir(os.path.join(ldir, t)):
                    os.rename(os.path.join(ldir, t), os.path.join(ldir, a[0]))
            elif what == "gone":
                left = os.listdir(os.path.join(ldir, t)) if os.path.isdir(os.path.join(ldir, t)) else None
                if left == [".DS_Store"]:
                    os.remove(os.path.join(ldir, t, left.pop()))
                if left == []:
                    os.rmdir(os.path.join(ldir, t))
            elif what == "rename":
                if os.path.isfile(file(t, a[0])) and not os.path.exists(file(t, a[1])):
                    os.replace(file(t, a[0]), file(t, a[1]))
            elif what == "delete":
                gone(t, a[0])
            else:
                fill(t, *a)
    rec["songs"] = sorted(seen | set(rels))
    ledger.keep(dir, key_name, rec)
    said = []
    if adds:
        said.append(f"{len(adds)} song{'s' * (len(adds) != 1)} added")
    if filled:
        said.append(f"beat grid, BPM or key on {filled} song{'s' * (filled != 1)}")
    if lchanged:
        said.append(f"{len(lchanged)} playlist{'s' * (len(lchanged) != 1)} changed")
    return ", ".join(said)


def _latest(backups, kind):
    mine = _copies(backups, kind)
    return os.path.join(backups, mine[-1]) if mine else backups


# ---- Sync history: what a run changed, and its Undo (safesync.py) -------------------------------------------

def _tsnap(e):
    if e is None:
        return None
    pick = lambda tag: dict(e.find(tag).attrib) if e.find(tag) is not None else None  # noqa: E731
    cues = {_tkey_of(c): _snapc(c) for c in e.findall("CUE_V2")}
    return {"tempo": pick("TEMPO"), "key": pick("MUSICAL_KEY"), "cues": cues}


def _snapc(c):
    """One cue as Sync history keeps it: its attributes, and what's inside it ("~": Traktor's GRID of a grid marker)."""
    d = dict(sorted(c.attrib.items()))
    kids = "".join(ET.tostring(k, encoding="unicode") for k in c)
    if kids:
        d["~"] = kids
    return d


def _vsnap(s):
    if s is None:
        return None
    pois = {}
    for p in s.findall("Poi"):
        k = f"n{p.get('Num')}" if p.get("Num") else f"t{p.get('Type')}:{p.get('Pos')}"
        pois[k] = _snapc(p)
    scan = s.find("Scan")
    return {"scan": dict(scan.attrib) if scan is not None else None, "cues": pois}


def _tlist_snap(tree):
    top, tl, tf = _tlists(tree.getroot())
    return {p: _tlist_keys(n) for p, n in tl.items()}, set(tf)


def diff(kind, before, after):
    """What a run changed in the app's library, record by record: [{"id", "b": before, "a": after}].
    kind: "nml" (Traktor's collection), "vdjdb" (VirtualDJ's database), "vdjlists" (its MyLists folder)."""
    items = []
    if kind == "vdjlists":
        def files(d):
            out = {}
            for r, _, fs in os.walk(d) if os.path.isdir(d) else ():
                for f in fs:
                    if f.endswith(".vdjfolder"):
                        p = os.path.join(r, f)
                        with open(p, "rb") as fh:
                            out[os.path.relpath(p, d)] = fh.read().decode("utf-8", "replace")
            return out
        b, a = files(before), files(after)
        for k in sorted(set(b) | set(a)):
            if b.get(k) != a.get(k):
                items.append({"id": "list:" + k, "b": b.get(k), "a": a.get(k)})
        dirs = lambda d: {os.path.relpath(r, d) for r, _, _ in os.walk(d)} - {"."} if os.path.isdir(d) else set()  # noqa: E731
        for k in sorted(dirs(after) - dirs(before)):
            items.append({"id": "dir:" + k, "b": None, "a": True})
        return items
    tb, ta = _parse(before)[0], _parse(after)[0]
    if kind == "nml":
        eb = {k: v for k, v in _tentries(tb, "/", [], _volumes())[1].items()}
        ea = {k: v for k, v in _tentries(ta, "/", [], _volumes())[1].items()}
        for k in sorted(set(eb) | set(ea)):
            sb, sa = _tsnap(eb.get(k)), _tsnap(ea.get(k))
            if sb != sa:
                if sb is None:
                    sa["xml"] = ET.tostring(ea[k], encoding="unicode")
                items.append({"id": "entry:" + k, "b": sb, "a": sa})
        lb, fb = _tlist_snap(tb)
        la, fa = _tlist_snap(ta)
        for p in sorted(set(lb) | set(la)):
            if lb.get(p) != la.get(p):
                items.append({"id": "node:" + p, "b": lb.get(p), "a": la.get(p)})
        for p in sorted(fa - fb):
            items.append({"id": "dir:" + p, "b": None, "a": True})
        return items
    sb_, sa_ = _vsongs(tb, "/", [])[1], _vsongs(ta, "/", [])[1]
    for k in sorted(set(sb_) | set(sa_)):
        sb, sa = _vsnap(sb_.get(k)), _vsnap(sa_.get(k))
        if sb != sa:
            if sb is None:
                sa["xml"] = ET.tostring(sa_[k], encoding="unicode")
            items.append({"id": "song:" + k, "b": sb, "a": sa})
    return items


def _parts_back(el, cur, b, a, child, key_of):
    """Puts back each part of one record (its cues, its tempo or scan, its key) still as the run left it; returns
    whether any part was changed since (kept)."""
    kept = False
    for part in [p for p in b if p not in ("cues", "xml")]:
        if b.get(part) == a.get(part) or cur.get(part) == b.get(part):  # (one the run didn't change: as it is)
            continue
        if cur.get(part) != a.get(part):
            kept = True
            continue
        tag = {"tempo": "TEMPO", "key": "MUSICAL_KEY", "scan": "Scan"}[part]
        x = el.find(tag)
        if b.get(part) is None:
            if x is not None:
                el.remove(x)
        else:
            if x is None:
                x = ET.SubElement(el, tag)
            x.attrib.clear()
            x.attrib.update(b[part])
    cb, ca, cc = b.get("cues") or {}, a.get("cues") or {}, cur.get("cues") or {}
    for k in sorted(set(cb) | set(ca)):
        if cb.get(k) == ca.get(k) or cc.get(k) == cb.get(k):
            continue
        if cc.get(k) != ca.get(k):
            kept = True
            continue
        here = next((x for x in el.findall(child) if key_of(x) == k), None)
        if cb.get(k) is None:
            if here is not None:
                el.remove(here)
        else:
            if here is None:
                here = ET.SubElement(el, child)
            here.attrib.clear()
            here.attrib.update({f: x for f, x in cb[k].items() if f != "~"})
            for kid in list(here):
                here.remove(kid)
            for kid in ET.fromstring("<x>" + cb[k].get("~", "") + "</x>") if cb[k].get("~") else ():
                here.append(kid)
    return kept


def _tkey_of(c):
    """A Traktor cue's slot as Sync history keeps it: its pad, else its kind and start (a grid marker by its start
    alone: one moved off a pad is the same marker)."""
    h = c.get("HOTCUE", "-1")
    if c.get("TYPE") == "4":
        return f"g:{c.get('START')}"
    return f"h{h}" if h != "-1" else f"m{c.get('TYPE')}:{c.get('START')}"


def _vkey_of(p):
    return f"n{p.get('Num')}" if p.get("Num") else f"t{p.get('Type')}:{p.get('Pos')}"


def revert(kind, path, items, backups):
    """Undo of one part: each record put back as it was, where it is still as the run left it (one changed since
    stays, counted as kept). Backed up first; never while the app is open. Returns (done items, kept)."""
    app = "traktor" if kind == "nml" else "vdj"
    if running(app):
        raise RuntimeError(f"{NAMES[app]} is open")
    done, kept = [], 0
    if kind == "vdjlists":
        lib = os.path.join(os.path.dirname(path), "database.xml")
        if os.path.isfile(lib):
            backup(app, lib, backups)
        for it in sorted(items, key=lambda i: (i["id"].startswith("dir:"), -i["id"].count("/"))):
            k = it["id"].split(":", 1)[1]
            f = os.path.join(path, k)
            if it["id"].startswith("dir:"):
                try:
                    os.rmdir(f)
                    done.append({"id": it["id"], "b": True, "a": None})
                except OSError:
                    pass
                continue
            try:
                with open(f, "rb") as fh:
                    cur = fh.read().decode("utf-8", "replace")
            except OSError:
                cur = None
            if cur != it["a"]:
                kept += cur != it["b"]
                continue
            if it["b"] is None:
                os.replace(f, os.path.join(_latest(backups, app), "undone-" + os.path.basename(f)))
            else:
                os.makedirs(os.path.dirname(f), exist_ok=True)
                if not os.path.exists(f):
                    open(f, "ab").close()
                _put(f, it["b"].encode("utf-8"))
            done.append({"id": it["id"], "b": cur, "a": it["b"]})
        return done, kept
    backup(app, path, backups)
    at = _stat(path)
    tree, decl, crlf = _parse(path)
    root = tree.getroot()
    if kind == "nml":
        coll = root.find("COLLECTION")
        by = _tentries(tree, "/", [], _volumes())[1]
        top = _tlists(root)[0]
        for it in [i for i in items if i["id"].startswith("entry:")]:
            k = it["id"][6:]
            el = by.get(k)
            cur = _tsnap(el)
            if it["b"] is None:  # (a song the run added: it goes only while exactly as it left it)
                if el is not None and cur["cues"] == (it["a"] or {}).get("cues"):
                    coll.remove(el)
                    done.append({"id": it["id"], "b": dict(cur, xml=ET.tostring(el, encoding="unicode")), "a": None})
                elif el is not None:
                    kept += 1
                continue
            if el is None:
                if it["a"] is None and it["b"].get("xml"):
                    coll.append(ET.fromstring(it["b"]["xml"]))
                    done.append({"id": it["id"], "b": None, "a": it["b"]})
                else:
                    kept += 1
                continue
            if _parts_back(el, cur, it["b"], it["a"] or {}, "CUE_V2", _tkey_of):
                kept += 1
            pads = {}
            for c in el.findall("CUE_V2"):
                if c.get("HOTCUE", "-1") != "-1":
                    pads.setdefault(c.get("HOTCUE"), []).append(c)
            for cs in pads.values():  # (a grid marker going back to a pad your own cue holds now: kept off it)
                for c in cs if len(cs) > 1 else ():
                    if c.get("TYPE") == "4":
                        c.set("HOTCUE", "-1")
            if _tsnap(el) != cur:
                done.append({"id": it["id"], "b": cur, "a": _tsnap(el)})
        if coll is not None:
            coll.set("ENTRIES", str(len(coll.findall("ENTRY"))))
        lists = _tlists(root)[1]
        for it in [i for i in items if i["id"].startswith("node:")]:
            p = it["id"][5:]
            folder, name = p.rsplit("/", 1)
            cur = _tlist_keys(lists[p]) if p in lists else None
            if cur != it["a"]:
                kept += cur != it["b"]
                continue
            if it["b"] is None:
                _tdrop_list(top, folder, name)
            else:
                _tput_list(top, folder, name, it["b"])
            done.append({"id": it["id"], "b": cur, "a": it["b"]})
        folders = _tlists(root)[2]
        for it in sorted([i for i in items if i["id"].startswith("dir:")], key=lambda i: -i["id"].count("/")):
            p = it["id"][4:]
            node = folders.get(p)
            sub = node.find("SUBNODES") if node is not None else None
            if node is not None and (sub is None or not sub.findall("NODE")):
                parent = _tfolder(top, p.rsplit("/", 1)[0])
                _tsubnodes(parent).remove(node)
                _tcount(parent)
                done.append({"id": it["id"], "b": True, "a": None})
    else:
        by = _vsongs(tree, "/", [])[1]
        for it in items:
            k = it["id"][5:]
            el = by.get(k)
            cur = _vsnap(el)
            if it["b"] is None:
                if el is not None and cur["cues"] == (it["a"] or {}).get("cues"):
                    root.remove(el)
                    done.append({"id": it["id"], "b": dict(cur, xml=ET.tostring(el, encoding="unicode")), "a": None})
                elif el is not None:
                    kept += 1
                continue
            if el is None:
                if it["a"] is None and it["b"].get("xml"):
                    root.append(ET.fromstring(it["b"]["xml"]))
                    done.append({"id": it["id"], "b": None, "a": it["b"]})
                else:
                    kept += 1
                continue
            if _parts_back(el, cur, it["b"], it["a"] or {}, "Poi", _vkey_of):
                kept += 1
            if _vsnap(el) != cur:
                done.append({"id": it["id"], "b": cur, "a": _vsnap(el)})
    if done:
        data = _bytes("traktor" if kind == "nml" else "vdj", tree, decl, crlf)
        if _stat(path) != at or running(app):
            raise RuntimeError(f"{NAMES[app]}'s library changed while undoing; nothing was written")
        _put(path, data)
    return done, kept
