"""Every deck library's row shows the song's own name (dj.py, each run, before the libraries are written).

A row used to follow a name only when it still showed one the song had been called on the page (naming.follows):
a name that changed any other way (a Soulseek file swapped for the right one, a file's tags put right, a row written
from an older file's tags: "Promo" as the artist) stayed wrong on the decks for good. Now each library's rows are read
first (shown.py for rekordbox on this Mac and the USB's rekordbox library, engine.names_there for Engine DJ), and a
row follows the song's name unless you typed that name there yourself:

  - it shows the song's name: nothing to do
  - it shows what it showed after The Crate's last run, or nothing, a name the song went by, or a placeholder
    artist ("Promo": the whole row was written from a file): it follows
  - it shows something else: you typed it (in rekordbox or Engine DJ), so it stays, and stays yours until you
    type the song's own name there again. A row The Crate has no record of yet (the first run) is treated the same
    way: a name it can't tell apart from one you typed is kept

names-shown.json keeps what each library showed after the last run ("seen") and the names you typed ("hand").
What a row showed before its first follow is kept in names-sweep.json, and each library was backed up before it
was written (dj-backups/). The older USB library (export.pdb) and Serato follow:
export.pdb copies the USB's rekordbox library's names (rekordbox_pdb.py), Serato reads the USB copy's own tags.

Standard library only (dj.py's Python). Libraries: "rekordbox" (this Mac), "rekordbox-usb@<stick>" (its rekordbox
library), "engine@<stick>" (its Engine DJ library): per stick by usbcopy.ident(), as the other hand-edit records
(ledger.py, dj.seen), so a stick renamed in Finder keeps its record and one formatted again starts with none."""
import json, os, re, subprocess, time, unicodedata

FILE, SWEEP = "names-shown.json", "names-sweep.json"
FIELDS = ("artist", "title")


def nfc(s):
    return unicodedata.normalize("NFC", str(s or "")).strip()


def load(d):
    try:
        with open(os.path.join(d, FILE), encoding="utf-8") as f:
            r = json.load(f)
        return {"seen": r.get("seen") or {}, "hand": r.get("hand") or {}, "at": r.get("at") or {}}
    except (OSError, ValueError):
        return {"seen": {}, "hand": {}, "at": {}}


def save(d, rec, name=FILE):
    with open(os.path.join(d, name + ".tmp"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(os.path.join(d, name + ".tmp"), os.path.join(d, name))


def moves(d, src):
    """Each file a song was before ({was: is}, both inside the music folder): dj.py's moves, conversions (aiff.py) and
    Soulseek's From Soulseek/ moves."""
    out, root = {}, os.path.join(src, "")
    for name in ("dj-moved.tsv", "dj-converted.tsv", "soulseek-moved.tsv"):
        try:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\n").split("\t")
                    if len(p) < 2:
                        continue
                    a, b = (x[len(root):] if x.startswith(root) else x for x in p[:2])
                    if not os.path.isabs(a) and not os.path.isabs(b):
                        out.setdefault(a, b)
        except OSError:
            pass
    return out


def run(py, args, job):
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run([py, os.path.join(here, "shown.py"), *args], input=json.dumps(job), capture_output=True,
                       text=True, timeout=300)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
    return json.loads(r.stdout or "null")


def key(kind, stick, d):
    """A deck library's record on this stick: "engine@id:..." (usbcopy.ident of The Crate's folder there)."""
    import place, usbcopy
    try:
        who = usbcopy.ident(place.folder(stick, d))
    except Exception:  # (never stops the run: by the stick's name then)
        who = ""
    return f"{kind}@{who or os.path.basename(stick)}"


def read(d, src, songs, deck, stick, py):
    """({library: {rel: [artist, title]}}, [rekordbox rows on this Mac that are only leftovers: shown.left]). A
    library that isn't there (or can't be read) is left out: nothing about it changes."""
    import engine
    shown, left = {}, []
    if py and os.path.exists(py):
        mac = run(py, [], {"src": src, "rels": [s["rel"] for s in songs], "moves": moves(d, src)})
        if mac is not None:
            shown["rekordbox"], left = mac["names"], mac["left"]
        if stick:
            usb = run(py, ["--usb"], {"usb": stick, "songs": deck})
            if usb is not None:
                shown[key("rekordbox-usb", stick, d)] = usb
    if stick:
        e = engine.names_there(stick, deck)
        if e is not None:
            shown[key("engine", stick, d)] = e
    return shown, left


def plan(d, songs, shown):
    """What each library does with each song's name: {library: {rel: {"follow": {field: shown}, "hand": [field]}}}.
    Notes the names you typed (names-shown.json "hand") and, the first time, what every row showed before."""
    rec, by, out, first = load(d), {s["rel"]: s for s in songs}, {}, {}
    for lib, rows in shown.items():
        seen, hand = rec["seen"].get(lib), rec["hand"].setdefault(lib, {})
        when = rec["at"].setdefault(lib, {})  # (when The Crate first saw each name you typed: the newest wins, carry)
        for rel, now in rows.items():
            s = by.get(rel)
            if s is None:
                continue
            went = s.get("named") or {}
            placeholder = nobody(nfc(now[0]))  # (an artist "Promo" was written from a file, never typed: that field)
            filed = files(rel)
            for i, field in enumerate(FIELDS):
                want, there = nfc(s.get(field)), nfc(now[i])
                mine = hand.setdefault(rel, {})
                if not want or there == want:
                    if field in mine:  # the song's own name again: no longer yours alone
                        mine.pop(field)
                    continue
                last = (seen or {}).get(rel)
                went_ = {nfc(x) for x in went.get(field) or []}
                typed = bool(there) and last is not None and there != nfc(last[i]) and there not in went_ and \
                    not (placeholder and field == "artist")  # (changed there since The Crate last wrote it: you)
                if fold(there) in filed[i] and field not in mine and not typed:  # (the file's own name, as The Crate first
                    # brought it in: its own, never typed. One you typed before stays yours, whatever it is)
                    out.setdefault(lib, {}).setdefault(rel, {"follow": {}, "hand": [], "was": list(now)})["follow"][field] = now[i]
                    continue
                if field in mine and nfc(mine[field]) == there:
                    out.setdefault(lib, {}).setdefault(rel, {"follow": {}, "hand": [], "was": list(now)})["hand"].append(field)
                    continue
                # The Crate's own: empty, a name the file went by (names.json), what it last wrote there (per stick),
                # or a placeholder artist. Anything else, a trimmed artist or a cut "(Original Mix)" too, is his.
                if not typed and (not there or there in went_ or (last is not None and there == nfc(last[i])) or
                                  (placeholder and field == "artist")):
                    out.setdefault(lib, {}).setdefault(rel, {"follow": {}, "hand": [], "was": list(now)})["follow"][field] = now[i]
                    if last is None:
                        first.setdefault(lib, {})[rel] = now
                else:  # typed in that library (or there before The Crate kept a record, so maybe typed): it stays
                    mine[field] = now[i]
                    when.setdefault(rel, {})[field] = time.time() if last is not None else 0  # (0: when unknown)
                    out.setdefault(lib, {}).setdefault(rel, {"follow": {}, "hand": [], "was": list(now)})["hand"].append(field)
            if rel in hand and not hand[rel]:
                hand.pop(rel)
    for lib, rows in rec["at"].items():  # (times of names no longer yours: gone with them)
        for rel in list(rows):
            rows[rel] = {f: t for f, t in rows[rel].items() if f in (rec["hand"].get(lib) or {}).get(rel, {})}
            if not rows[rel]:
                rows.pop(rel)
    carry(rec["hand"], shown, out, rec["at"])
    rec["hand"] = {k: v for k, v in rec["hand"].items() if v}
    rec["at"] = {k: v for k, v in rec["at"].items() if v}
    save(d, rec)
    if first:
        try:
            with open(os.path.join(d, SWEEP), encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
        for lib, rows in first.items():
            old.setdefault(lib, {}).update({r: v for r, v in rows.items() if r not in old.get(lib, {})})
        save(d, old, SWEEP)
    return out


def fold(s):
    """A name as compared with the file's: NFKC ("？" is "?"), spaces and case aside."""
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).split()).casefold()


def files(rel):
    """({artists}, {titles}) The Crate gives a row from the file's own name alone ("Mac Miller - Snooze": "Mac
    Miller" and "Snooze", or the whole name as the title): never a name you typed. A name of three parts ("CHOU -
    Good Things - Illenium") splits on its uploader: a row crediting them is kept (the song's details lost them)."""
    stem = os.path.splitext(os.path.basename(rel))[0]
    a, sep, t = stem.partition(" - ")
    if " - " in t:
        return set(), {fold(stem)}
    return ({fold(a)} if sep else set()), ({fold(t), fold(stem)} if sep else {fold(stem)})


ORDER = ("rekordbox", "rekordbox-usb", "engine")  # (a name you typed in two libraries: the first one's)


def carry(hand, shown, out, at=None):
    """A name you typed in one library is the song's name in every other one too (Michael, Dec 20: "everything
    needs to be synced properly across all platforms"): each other library's row takes it ("to"), unless you typed
    another one there (that one stays yours). Typed differently in two: the newest one (at: when each was first
    seen); its time unknown or the same, the main app's (ORDER). Its copy there follows a new one you type."""
    rank = lambda lib: next((i for i, k in enumerate(ORDER) if lib == k or lib.startswith(k + "@")), len(ORDER))  # noqa: E731
    at = at or {}
    names = {}  # {(rel, field): [(lib, name)]}
    for lib, rows in hand.items():
        for rel, typed in (rows or {}).items():
            for field, name in typed.items():
                if nfc(name).strip():  # (an empty artist or title is never carried anywhere)
                    names.setdefault((rel, field), []).append(lib)
    for (rel, field), libs in names.items():
        when = [((at.get(lib) or {}).get(rel) or {}).get(field) or 0 for lib in libs]
        newest = max(when)
        if all(when) and when.count(newest) == 1:
            lib = libs[when.index(newest)]
        else:
            lib = min(libs, key=rank)
        name, i = hand[lib][rel][field], FIELDS.index(field)
        for other, rows in shown.items():
            if other == lib or rel not in rows or field in ((hand.get(other) or {}).get(rel) or {}):
                continue  # (one typed there too: that one is yours there, never lost)
            t = out.setdefault(other, {}).setdefault(rel, {"follow": {}, "hand": [], "was": list(rows[rel])})
            if field in t["hand"]:
                t["hand"].remove(field)
            t.setdefault("to", {})[field] = name
            if nfc(rows[rel][i]) != nfc(name):
                t["follow"][field] = rows[rel][i]
            else:
                t["follow"].pop(field, None)


def nobody(name):
    """A placeholder artist ("Promo", "Unknown Artist"): never one you typed."""
    try:
        from review import NOBODY
    except Exception:
        return False
    return bool(NOBODY.match(name))


def moved(d, was):
    """{where it is: where it was}: what each library showed, and the names you typed, follow a renamed or converted
    file (dj.follow), so a typed name stays yours after a FLAC becomes an AIFF."""
    if not was:
        return
    rec = load(d)
    changed = False
    for part in ("seen", "hand", "at"):
        for rows in rec[part].values():
            for new, old in was.items():
                if isinstance(rows, dict) and old in rows and new not in rows:
                    rows[new] = rows.pop(old)
                    changed = True
    if changed:
        save(d, rec)


def ahead(songs, todo):
    """The songs as one library's writer gets them: a row to follow has the name it shows among the song's former
    names (naming.follows then renames it), a name you typed there is never among them, and "hand" lists your
    fields (engine.py's not-yet-analysed rows, which take the song's name every run otherwise, skip those)."""
    if not todo:
        return songs
    out = []
    for s in songs:
        t = todo.get(s["rel"])
        if not t:
            out.append(s)
            continue
        named = {f: list(v) for f, v in (s.get("named") or {}).items()}
        for f, v in t["follow"].items():
            named.setdefault(f, []).append(v)
        to = {f: v for f, v in (t.get("to") or {}).items() if f in FIELDS}  # (a name you typed in another library)
        for f in t["hand"]:  # (the name you typed there is never taken for one the song went by)
            typed = nfc((t.get("was") or ["", ""])[FIELDS.index(f)])
            named[f] = [x for x in named.get(f) or [] if nfc(x) != typed]
        out.append({**s, **to, "named": named, **({"hand": sorted(t["hand"])} if t["hand"] else {})})
    return out


def remember(d, shown):
    """What each library shows after this run: next run, a row showing something else was typed there."""
    rec = load(d)
    for lib, rows in shown.items():
        rec["seen"][lib] = rows
    save(d, rec)


def count(songs, shown):
    """{library: rows showing another name than the song's own (yours included)}: for the log and the page."""
    by = {s["rel"]: s for s in songs}
    return {lib: sum(1 for rel, now in rows.items() if rel in by and any(
        nfc(by[rel].get(f)) and nfc(now[i]) != nfc(by[rel].get(f)) for i, f in enumerate(FIELDS)))
        for lib, rows in shown.items()}
