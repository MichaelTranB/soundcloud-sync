"""Keeps cue points in step across the places a Crate song lives: Engine DJ on the USB (the Prime 4), rekordbox on
this Mac, and the USB's own rekordbox library (its cue table and its analysis files, where club and friends' CDJs
save the cues you set on them). Hot cues A-H, memory cues and saved loops.

How it decides, per song and per cue slot (hot cue A..H, or a memory cue/loop at a given time):
  - what each place held after the last run is kept in DIR/cues-state.json; a place that now holds something else
    was edited there;
  - one edit: it wins. Edits in several places: the newest wins (the places' own edit times where they keep them);
  - a cue missing in a place is never taken as "deleted": it is simply sent there. Nothing is ever deleted;
  - every value that gets replaced is kept in DIR/cues-history.json, and undo() puts the last run's back.
What can't be carried is listed in plain words: memory cues (not loops) have no place in Engine; Engine has 8 loops;
MP3 and M4A cues are kept between rekordbox and the USB only, never sent to or from Engine, because Engine and
rekordbox start MP3/AAC time at different points (an offset of 0-52 ms that depends on the file's encoder, with no
published rule); beat grids are not carried (each app keeps its own).

Only Crate songs (in The Crate's own folder on the USB, place.py, matched by their place inside it) are read or touched;
every other row and file stays exactly as it is. A place that isn't there (no USB, no Engine library, no rekordbox)
is skipped and catches up next run. rekordbox's files (the Mac's library and the USB's) are written only while
rekordbox is closed; while it is open they are read, and written next run. Before each write the file is copied to
dj-backups/ (the last 20 kept). Engine cues are written only to songs the deck has analysed (it needs the song's
sample rate and would redo cues on an unanalysed song); the rest wait for the Prime 4.

Runs on the private Python (pyrekordbox, for rekordbox's locked libraries). From dj.py: a JSON job on stdin
({"dir", "src", "usb", "rels"?, "undo"?}), one line out."""
import calendar, json, os, shutil, sqlite3, struct, sys, time, unicodedata, uuid, zlib

import layout, place

LETTERS = "ABCDEFGH"
NOT_ENGINE = (".mp3", ".m4a", ".mp4", ".aac")  # their time starts differently in Engine and rekordbox
KIND = {0: 1, 1: 2, 2: 3, 3: 5, 4: 6, 5: 7, 6: 8, 7: 9}  # rekordbox's Kind for hot cue A..H (4 is an active loop)
SLOT = {k: i for i, k in KIND.items()}
# Engine's own pad colours when none was picked (slots 1-2 as seen on a Prime 4, the rest libdjinterop's standard).
ENGINE_DEFAULT = ["#ff2a3e", "#07c5ff", "#b855bf", "#ba2a41", "#86c64b", "#20c67c", "#00a8b1", "#158ee2"]
# rekordbox's hot cue colours by code (Deep Symmetry / beat-link), and the 16 its colour menu offers.
HOT = {1: "305aff", 2: "5073ff", 3: "508cff", 4: "50a0ff", 5: "50b4ff", 6: "50b0f2", 7: "50aee8", 8: "45acdb",
       9: "00e0ff", 10: "19daf0", 11: "32d2e6", 12: "21b4b9", 13: "20aaa0", 14: "1fa392", 15: "19a08c", 16: "14a584",
       17: "14aa7d", 18: "10b176", 19: "30d26e", 20: "37de5a", 21: "3ceb50", 22: "28e214", 23: "7dc13d",
       24: "8cc832", 25: "9bd723", 26: "a5e116", 27: "a5dc0a", 28: "aad208", 29: "b4c805", 30: "b4be04",
       31: "bab404", 32: "c3af04", 33: "e1aa00", 34: "ffa000", 35: "ff9600", 36: "ff8c00", 37: "ff7500",
       38: "e0641b", 39: "e0461e", 40: "e0301e", 41: "e02823", 42: "e62828", 43: "ff376f", 44: "ff2d6f",
       45: "ff127b", 46: "f51e8c", 47: "eb2da0", 48: "e637b4", 49: "de44cf", 50: "de448d", 51: "e630b4",
       52: "e619dc", 53: "e600ff", 54: "dc00ff", 55: "cc00ff", 56: "b432ff", 57: "b93cff", 58: "c542ff",
       59: "aa5aff", 60: "aa72ff", 61: "8272ff", 62: "6473ff"}
HOT = {k: "#" + v for k, v in HOT.items()}
MENU = (49, 56, 60, 62, 1, 5, 9, 14, 18, 22, 26, 30, 32, 38, 42, 45)
# Memory cue colours: rekordbox's Color 0-7 (the analysis files' color_id 1-8).
MEMORY = ["#ffafaf", "#ff0000", "#ffc800", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#800080"]
PLACES = {"mac": "rekordbox", "engine": "the Prime 4", "usbdb": "the USB", "usbanlz": "the USB"}
RANK = {"usbdb": 0, "mac": 1, "engine": 2, "usbanlz": 3}  # who wins a tie in time (a deck's edit is the latest)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def letter(key):
    return LETTERS.index(key[4:]) if key.startswith("hot:") else -1


def clean(v):
    """A cue in its one shared form: {"ms", "end"?, "name"?, "color"?} with empty parts left out."""
    if not v:
        return None
    out = {"ms": int(v["ms"])}
    if v.get("end") is not None and int(v["end"]) > out["ms"]:
        out["end"] = int(v["end"])
    if v.get("name"):
        out["name"] = str(v["name"])
    if v.get("color"):
        out["color"] = str(v["color"]).lower()
    return out


def rgb(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def nearest(color, choices):
    """The choice (a {key: "#rrggbb"}) closest to a colour."""
    r, g, b = rgb(color)
    return min(choices, key=lambda k: sum((x - y) ** 2 for x, y in zip((r, g, b), rgb(choices[k]))))


def code(v):
    """rekordbox's colour code for a hot cue's colour (None for none)."""
    return nearest(v["color"], {k: HOT[k] for k in MENU}) if v.get("color") else None


def when(ms):
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


# ---- what each place can hold --------------------------------------------------------------------------------

def project(place, key, v, rel):
    """The cue as this place would hold it, or None when it can't hold it at all."""
    v = clean(v)
    if v is None:
        return None
    hot = key.startswith("hot:")
    if place == "engine":
        if os.path.splitext(rel)[1].lower() in NOT_ENGINE:
            return None
        if hot:
            v.pop("end", None)
            i = letter(key)
            if v.get("name") == f"Cue {i + 1}":
                v.pop("name")
            if v.get("color") == ENGINE_DEFAULT[i]:
                v.pop("color")
        elif "end" not in v:
            return None
        return v
    if v.get("color"):
        if hot and place != "usbanlz":  # the analysis files keep the exact colour beside the code
            v["color"] = HOT[nearest(v["color"], {k: HOT[k] for k in MENU})]
        elif not hot and place in ("mac", "usbanlz"):
            v["color"] = MEMORY[nearest(v["color"], dict(enumerate(MEMORY)))]
        elif not hot:
            v.pop("color")
    return v


def why_not(place, key, v, rel):
    """Plain words for a cue a place can't hold."""
    if place == "engine" and os.path.splitext(rel)[1].lower() in NOT_ENGINE:
        return ""  # said once per song, not per cue
    return f"{rel}: the memory cue at {when(v['ms'])} has no place on the Prime 4 (Engine keeps hot cues and loops)"


# ---- Engine (the Prime 4's library on the USB) -----------------------------------------------------------------

def unz(blob):
    return zlib.decompress(blob[4:])


def z(data):
    return struct.pack(">I", len(data)) + zlib.compress(data)


def quick_parse(blob):
    """Engine's hot cues blob: [[label, samples, argb bytes], ...] and the main-cue bytes after them."""
    d = unz(blob)
    n, i, out = struct.unpack(">q", d[:8])[0], 8, []
    for _ in range(n):
        size = d[i]
        label = d[i + 1:i + 1 + size].decode("utf-8", "replace")
        i += 1 + size
        out.append([label, struct.unpack(">d", d[i:i + 8])[0], d[i + 8:i + 12]])
        i += 12
    return out, d[i:]


def quick_build(cues, tail):
    d = struct.pack(">q", len(cues))
    for label, pos, color in cues:
        b = label.encode()
        d += bytes([len(b)]) + b + struct.pack(">d", pos) + color
    return z(d + tail)


EMPTY_TAIL = struct.pack(">dBd", -1.0, 0, -1.0)


def loops_parse(blob):
    """Engine's loops blob (not compressed, little-endian): [[label, start, end, start set, end set, argb], ...]."""
    n, i, out = struct.unpack("<q", blob[:8])[0], 8, []
    for _ in range(n):
        size = blob[i]
        label = blob[i + 1:i + 1 + size].decode("utf-8", "replace")
        i += 1 + size
        s, e = struct.unpack("<dd", blob[i:i + 16])
        out.append([label, s, e, blob[i + 16], blob[i + 17], blob[i + 18:i + 22]])
        i += 22
    return out


def loops_build(loops):
    d = struct.pack("<q", len(loops))
    for label, s, e, ss, es, color in loops:
        b = label.encode()
        d += bytes([len(b)]) + b + struct.pack("<ddBB", s, e, ss, es) + color
    return d


def engine_cues(qc, lp, rate):
    """One Engine track's cues in the shared form."""
    out = {}
    if qc:
        for i, (label, pos, color) in enumerate(quick_parse(qc)[0][:8]):
            if pos == -1.0 and color == bytes(4):
                continue
            c = "#" + color[1:].hex() if color[0] else None
            out[f"hot:{LETTERS[i]}"] = clean({"ms": round(pos * 1000 / rate), "name": label, "color": c})
            out[f"hot:{LETTERS[i]}"] = project("engine", f"hot:{LETTERS[i]}", out[f"hot:{LETTERS[i]}"], "")
    if lp:
        for label, s, e, ss, es, color in loops_parse(lp):
            if not (ss and es) or e <= s:
                continue
            ms = round(s * 1000 / rate)
            c = "#" + color[1:].hex() if color[0] else None
            out[f"mem:{ms}"] = clean({"ms": ms, "end": round(e * 1000 / rate), "name": label, "color": c})
    return out


def engine_apply(qc, lp, rate, want):
    """The blobs with the given cues ({key: cue}) put in; the rest byte for byte as it was. Also the keys that had
    no free place (Engine has 8 loops)."""
    cues, tail = quick_parse(qc) if qc else ([["", -1.0, bytes(4)] for _ in range(8)], EMPTY_TAIL)
    loops = loops_parse(lp) if lp else [["", -1.0, -1.0, 0, 0, bytes(4)] for _ in range(8)]
    full = []
    for key, v in sorted(want.items()):
        if v is None:  # taken off: the pad or loop is empty again
            if key.startswith("hot:"):
                cues[letter(key)] = ["", -1.0, bytes(4)]
            else:
                ms = int(key[4:])
                for j, l in enumerate(loops):
                    if l[3] and l[4] and round(l[1] * 1000 / rate) == ms:
                        loops[j] = ["", -1.0, -1.0, 0, 0, bytes(4)]
            continue
        if key.startswith("hot:"):
            i = letter(key)
            color = v.get("color") or ENGINE_DEFAULT[i]
            cues[i] = [v.get("name") or f"Cue {i + 1}", v["ms"] * rate / 1000, b"\xff" + bytes(rgb(color))]
            continue
        at = [j for j, l in enumerate(loops) if l[3] and l[4] and round(l[1] * 1000 / rate) == v["ms"]]
        at = at or [j for j, l in enumerate(loops) if not (l[3] and l[4])]
        if not at:
            full.append(key)
            continue
        color = b"\xff" + bytes(rgb(v["color"])) if v.get("color") else bytes(4)
        loops[at[0]] = [v.get("name") or "", v["ms"] * rate / 1000, v["end"] * rate / 1000, 1, 1, color]
    new_qc = quick_build(cues, tail) if any(k.startswith("hot:") for k in want) else qc
    new_lp = loops_build(loops) if any(k.startswith("mem:") for k in want) else lp
    return new_qc, new_lp, full


def engine_db(usb):
    return os.path.join(usb, "Engine Library", "Database2", "m.db")


def engine_read(usb, rels, mp3=None):
    """{rel: {"id", "rate", "cues", "time"}} for the Crate songs Engine knows; "waiting" ones aren't analysed yet.
    mp3: a {} that gets the MP3/M4A songs the same way (kept apart: their cues are never synced with rekordbox's)."""
    con = sqlite3.connect(f"file:{engine_db(usb)}?mode=ro", uri=True, timeout=20)
    try:
        info = con.execute("SELECT schemaVersionMajor FROM Information").fetchone()
        if not info or info[0] != 3:
            raise RuntimeError(f"Engine library version {info[0] if info else '?'}; this knows version 3")
        music = place.web(usb)
        at = layout.places(place.folder(usb), rels)  # the folder each song sits in on this USB
        want = {nfc(f"../{music}/{at[r]}"): r for r in rels}
        out, waiting = {}, []
        for tid, path, done, edited, td, qc, lp in con.execute(
                "SELECT t.id, t.path, t.isAnalyzed, t.lastEditTime, p.trackData, p.quickCues, p.loops FROM Track t "
                "LEFT JOIN PerformanceData p ON p.trackId = t.id WHERE substr(t.path, 1, ?) = ?", (len(music) + 4, f"../{music}/")):
            rel = want.get(nfc(path))
            apart = rel is not None and os.path.splitext(rel)[1].lower() in NOT_ENGINE
            if rel is None or (apart and mp3 is None):
                continue
            rate = struct.unpack(">d", unz(td)[:8])[0] if done and td else 0
            if not rate:
                if not apart:
                    waiting.append(rel)
                continue
            (mp3 if apart else out)[rel] = {"id": tid, "rate": rate, "qc": qc, "lp": lp, "time": float(edited or 0),
                                         "cues": engine_cues(qc, lp, rate)}
        return out, waiting
    finally:
        con.close()


def engine_write(usb, have, writes, backups):
    """Puts the cues in ({rel: {key: cue}}); returns the keys that had no free place, as (rel, key)."""
    import engine
    db = engine_db(usb)
    saved = engine.backup(db, backups, os.path.basename(usb.rstrip("/")))
    con = sqlite3.connect(db, timeout=20, isolation_level=None)
    full = []
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        try:
            for rel, want in writes.items():
                h = have[rel]
                qc, lp, no_room = engine_apply(h["qc"], h["lp"], h["rate"], want)
                full += [(rel, k) for k in no_room]
                if (qc, lp) != (h["qc"], h["lp"]):
                    con.execute("UPDATE PerformanceData SET quickCues=?, loops=? WHERE trackId=?", (qc, lp, h["id"]))
        except Exception:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        shutil.copy2(saved, db)
        raise RuntimeError("the Engine library didn't pass its check after the change; put back as it was")
    try:  # macOS leaves a "._m.db" note beside a file it wrote on a USB
        os.remove(os.path.join(os.path.dirname(db), "._m.db"))
    except OSError:
        pass
    return full


# ---- rekordbox on this Mac ---------------------------------------------------------------------------------------

def stamp(t=None):
    t = time.time() if t is None else t
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d} +00:00"


def seconds(s):
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")))
    except (ValueError, TypeError):
        return 0.0


def rb_cue(kind, ms, out, comment, color, index):
    """A rekordbox cue row in the shared form: (key, cue), key None for a kind this doesn't know."""
    if kind in SLOT:
        key, c = f"hot:{LETTERS[SLOT[kind]]}", HOT.get(index) if index else None
    elif kind in (0, 4):
        key, c = f"mem:{ms}", MEMORY[color] if color is not None and 0 <= color < 8 else None
    else:
        return None, None
    return key, clean({"ms": ms, "end": out if out and out > 0 else None, "name": comment, "color": c})


def mac_open(mac_db):
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox import MasterDatabase
    mac_db = mac_db or os.environ.get("REKORDBOX_DB")
    return MasterDatabase(path=mac_db) if mac_db else MasterDatabase()


def mac_file(db, mac_db):
    return mac_db or str(db.engine.url.database)


def mac_read(db, src, rels):
    """{rel: {"id", "uuid", "cues", "rows", "times"}} for the Crate songs rekordbox on this Mac knows."""
    from sqlalchemy import text
    q = lambda sql, **p: db.session.execute(text(sql), p).fetchall()
    want = {nfc(os.path.join(src, r)): r for r in rels}
    out = {}
    for cid, folder, cuuid, anlz in q("SELECT ID, FolderPath, UUID, AnalysisDataPath FROM djmdContent WHERE "
                                      "FolderPath LIKE :p AND rb_local_deleted = 0", p=nfc(src).rstrip("/") + "/%"):
        rel = want.get(nfc(folder))
        if rel is not None:
            out[rel] = {"id": cid, "uuid": cuuid, "cues": {}, "rows": {}, "times": {}, "anlz": anlz or ""}
    by_id = {v["id"]: v for v in out.values()}
    for row in q("SELECT ID, ContentID, Kind, InMsec, OutMsec, Comment, Color, ColorTableIndex, updated_at "
                 "FROM djmdCue WHERE rb_local_deleted = 0 ORDER BY updated_at"):
        t = by_id.get(row[1])
        if t is None:
            continue
        key, v = rb_cue(row[2], row[3], row[4], row[5], row[6], row[7])
        if key:  # (two rows on one pad: the newer counts)
            t["cues"][key], t["rows"][key], t["times"][key] = v, row[0], seconds(row[8])
    return out


JSON_ORDER = ("ID", "ContentID", "ContentUUID", "InMsec", "InFrame", "InMpegFrame", "InMpegAbs", "OutMsec",
              "OutFrame", "OutMpegFrame", "OutMpegAbs", "Kind", "Color", "ColorTableIndex", "ActiveLoop", "Comment",
              "BeatLoopSize", "CueMicrosec", "InPointSeekInfo", "OutPointSeekInfo", "UUID", "created_at", "updated_at")
OPTIONAL = {"ColorTableIndex", "ActiveLoop", "Comment", "BeatLoopSize", "CueMicrosec", "InPointSeekInfo",
            "OutPointSeekInfo"}


def iso(s):
    """'2026-11-15 01:32:55.739 +00:00' as rekordbox writes it inside its JSON: '2026-11-15T01:32:55.739+00:00'."""
    return str(s).replace(" +", "+").replace(" ", "T", 1)


def mac_write(db, have, writes):
    """Puts the cues in ({rel: {key: cue}}): djmdCue rows, their copy in contentCue, the song's cue counter."""
    from sqlalchemy import text
    run = lambda sql, **p: db.session.execute(text(sql), p)
    usn = run("SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'").scalar() or 0
    used = {r[0] for r in run("SELECT ID FROM djmdCue")}
    now = stamp()

    def next_usn():
        nonlocal usn
        usn += 1
        return usn
    for rel, want in writes.items():
        h = have[rel]
        for key, v in want.items():
            if v is None:  # taken off (a smart cue you took off on the page)
                if key in h["rows"]:
                    run("DELETE FROM djmdCue WHERE ID = :id", id=h["rows"].pop(key))
                continue
            ms, end = v["ms"], v.get("end")
            hot = key.startswith("hot:")
            cols = {"InMsec": ms, "InFrame": ms * 150 // 1000, "OutMsec": end if end else -1,
                    "OutFrame": end * 150 // 1000 if end else 0, "Comment": v.get("name"),
                    "Color": -1 if hot or not v.get("color") else MEMORY.index(v["color"]),
                    "ColorTableIndex": code(v) if hot else None,
                    "updated_at": now, "rb_local_usn": next_usn()}
            if key in h["rows"]:
                run("UPDATE djmdCue SET " + ", ".join(f"{c} = :{c}" for c in cols) + " WHERE ID = :id",
                    id=h["rows"][key], **cols)
                continue
            new = str(int.from_bytes(os.urandom(4), "big") or 1)
            while new in used:
                new = str(int.from_bytes(os.urandom(4), "big") or 1)
            used.add(new)
            cols.update({"ID": new, "ContentID": h["id"], "InMpegFrame": 0, "InMpegAbs": 0, "OutMpegFrame": 0,
                         "OutMpegAbs": 0, "Kind": KIND[letter(key)] if hot else 0, "ContentUUID": h["uuid"],
                         "UUID": str(uuid.uuid4()), "rb_data_status": 0, "rb_local_data_status": 0,
                         "rb_local_deleted": 0, "rb_local_synced": 0, "created_at": now})
            run(f"INSERT INTO djmdCue ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", **cols)
            h["rows"][key] = new
        # contentCue: rekordbox's own copy of the song's cues as one JSON list
        rows = run("SELECT * FROM djmdCue WHERE ContentID = :c AND rb_local_deleted = 0 ORDER BY created_at, ID",
                   c=h["id"]).mappings().all()
        items = []
        for r in rows:
            d = {}
            for k in JSON_ORDER:
                if k in OPTIONAL and r.get(k) is None:
                    continue
                d[k] = iso(r[k]) if k in ("created_at", "updated_at") else r.get(k)
            items.append(d)
        js = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
        if run("SELECT 1 FROM contentCue WHERE ContentID = :c", c=h["id"]).scalar():
            run("UPDATE contentCue SET Cues = :j, rb_cue_count = :n, rb_local_usn = :u, updated_at = :t "
                "WHERE ContentID = :c", j=js, n=len(items), u=next_usn(), t=now, c=h["id"])
        else:
            run("INSERT INTO contentCue (ID, ContentID, Cues, rb_cue_count, UUID, rb_data_status, "
                "rb_local_data_status, rb_local_deleted, rb_local_synced, rb_local_usn, created_at, updated_at) "
                "VALUES (:i, :c, :j, :n, :uu, 0, 0, 0, 0, :u, :t, :t)",
                i=h["uuid"], c=h["id"], j=js, n=len(items), uu=str(uuid.uuid4()), u=next_usn(), t=now)
        run("UPDATE djmdContent SET CueUpdated = CAST(COALESCE(CAST(CueUpdated AS INTEGER), 0) + 1 AS TEXT), "
            "rb_local_usn = :u, updated_at = :t WHERE ID = :c", u=next_usn(), t=now, c=h["id"])
    run("UPDATE agentRegistry SET int_1 = :u, updated_at = :t WHERE registry_id = 'localUpdateCount'", u=usn, t=now)


# ---- the USB's rekordbox library: its cue table ------------------------------------------------------------------

def usb_db(usb):
    return os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")


def usbdb_read(lib, rels, at=None, music=place.NAME):
    """{rel: {"id", "anlz", "cues", "rows"}} for the Crate songs in the USB's library."""
    from sqlalchemy import text
    q = lambda sql, **p: lib.session.execute(text(sql), p).fetchall()
    want = {"/" + music + "/" + nfc((at or {}).get(r) or r).replace(os.sep, "/"): r for r in rels}
    out = {}
    for cid, path, anlz in q("SELECT content_id, path, analysisDataFilePath FROM content WHERE substr(path, 1, :n) = :p",
                             n=len(music) + 2, p="/" + music + "/"):
        rel = want.get(nfc(path))
        if rel is not None:
            out[rel] = {"id": cid, "anlz": anlz or "", "cues": {}, "rows": {}, "times": {}}
    by_id = {v["id"]: v for v in out.values()}
    for cue_id, cid, kind, index, comment, inu, outu in q(
            "SELECT cue_id, content_id, kind, colorTableIndex, cueComment, inUsec, outUsec FROM cue ORDER BY cue_id"):
        t = by_id.get(cid)
        if t is None or inu is None:
            continue
        ms, end = round(inu / 1000), round(outu / 1000) if outu and outu > 0 else None
        key, v = rb_cue(kind, ms, end, comment, None, index)
        if key:
            t["cues"][key], t["rows"][key] = project("usbdb", key, v, ""), cue_id
    return out


def usbdb_write(lib, have, writes):
    from sqlalchemy import text
    run = lambda sql, **p: lib.session.execute(text(sql), p)
    for rel, want in writes.items():
        h = have[rel]
        for key, v in want.items():
            if v is None:
                if key in h["rows"]:
                    run("DELETE FROM cue WHERE cue_id = :i", i=h["rows"].pop(key))
                continue
            hot, end = key.startswith("hot:"), v.get("end")
            cols = {"kind": KIND[letter(key)] if hot else 0, "colorTableIndex": code(v) if hot else None,
                    "cueComment": v.get("name"), "inUsec": v["ms"] * 1000, "outUsec": end * 1000 if end else -1,
                    "in150FramePerSec": v["ms"] * 150 // 1000, "out150FramePerSec": end * 150 // 1000 if end else None}
            if key in h["rows"]:
                run("UPDATE cue SET " + ", ".join(f"{c} = :{c}" for c in cols) + " WHERE cue_id = :i",
                    i=h["rows"][key], **cols)
            else:
                cols["content_id"] = h["id"]
                names = ", ".join(cols)
                h["rows"][key] = run(f"INSERT INTO cue ({names}) VALUES ({', '.join(':' + c for c in cols)})",
                                     **cols).lastrowid
        run("UPDATE content SET cueUpdateCount = COALESCE(cueUpdateCount, 0) + 1 WHERE content_id = :c", c=h["id"])


# ---- the USB's analysis files (what CDJs read, and where they save cues set on them) ---------------------------

def tags(data):
    """The analysis file's parts: [(name, start, size)]."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    i, out = struct.unpack(">I", data[4:8])[0], []
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        out.append((data[i:i + 4], i, size))
        i += size
    return out


def anlz_cues(data):
    """The cues in one analysis file (DAT or EXT), in the shared form. The newer PCO2 list wins over PCOB."""
    old, new = {}, {}
    for name, i, size in tags(data):
        if name == b"PCOB":
            count = struct.unpack(">H", data[i + 18:i + 20])[0]
            j = i + struct.unpack(">I", data[i + 4:i + 8])[0]
            for _ in range(count):
                e = data[j:j + struct.unpack(">I", data[j + 8:j + 12])[0]]
                hot, kind, ms, loop = struct.unpack(">I", e[12:16])[0], e[28], *struct.unpack(">II", e[32:40])
                key = f"hot:{LETTERS[hot - 1]}" if 1 <= hot <= 8 else f"mem:{ms}" if hot == 0 else None
                if key:
                    old[key] = clean({"ms": ms, "end": loop if kind == 2 and loop != 0xFFFFFFFF else None})
                j += len(e)
        elif name == b"PCO2":
            count = struct.unpack(">H", data[i + 16:i + 18])[0]
            j = i + struct.unpack(">I", data[i + 4:i + 8])[0]
            for _ in range(count):
                e = data[j:j + struct.unpack(">I", data[j + 8:j + 12])[0]]
                hot, kind = struct.unpack(">I", e[12:16])[0], e[16]
                ms, loop = struct.unpack(">II", e[20:28])
                n = struct.unpack(">I", e[40:44])[0]
                name_ = e[44:44 + n].decode("utf-16-be", "replace").rstrip("\0")
                code, r, g, b = e[44 + n:48 + n] if len(e) >= 48 + n else (0, 0, 0, 0)
                if 1 <= hot <= 8:
                    key, c = f"hot:{LETTERS[hot - 1]}", f"#{r:02x}{g:02x}{b:02x}" if code else None
                elif hot == 0:
                    key, c = f"mem:{ms}", MEMORY[e[28] - 1] if 1 <= e[28] <= 8 else None
                else:
                    continue
                new[key] = clean({"ms": ms, "end": loop if kind == 2 and loop != 0xFFFFFFFF else None,
                                  "name": name_, "color": c})
                j += len(e)
    old.update(new)
    return old


def pcob(kind, cues):
    """One PCOB part (kind 1 hot cues, 0 memory) holding the given [(key, cue)] in order."""
    body = b""
    for n, (key, v) in enumerate(cues):
        hot = letter(key) + 1 if kind else 0
        loop = v.get("end")
        body += b"PCPT" + struct.pack(">IIIIIHHBBHII", 28, 56, hot, 4, 0x10000, 0xFFFF if n == 0 else n - 1,
                                      0xFFFF if n == len(cues) - 1 else n + 1, 2 if loop else 1, 0, 1000, v["ms"],
                                      loop if loop else 0xFFFFFFFF) + bytes(16)
    return b"PCOB" + struct.pack(">IIIHHI", 24, 24 + len(body), kind, 0, len(cues), 0xFFFFFFFF) + body


def pco2(kind, cues):
    """One PCO2 part (the newer list, with names and colours), laid out as the Lexar's own files have it."""
    body = b""
    for key, v in cues:
        hot = letter(key) + 1 if kind else 0
        loop = v.get("end")
        name = (v["name"].encode("utf-16-be") + b"\0\0") if v.get("name") else b""
        if kind and v.get("color"):
            color = bytes([nearest(v["color"], HOT), *rgb(v["color"])])
        else:
            color = bytes(4)
        cid = MEMORY.index(v["color"]) + 1 if not kind and v.get("color") in MEMORY else 0
        e = struct.pack(">IBBBBIIB", hot, 2 if loop else 1, 0, 3, 0xE8, v["ms"], loop if loop else 0xFFFFFFFF, cid)
        e += b"\x01" + bytes(6) + struct.pack(">HHI", 0, 0, len(name)) + name + color
        body += b"PCP2" + struct.pack(">II", 16, 12 + len(e)) + e
    return b"PCO2" + struct.pack(">IIIHH", 20, 20 + len(body), kind, len(cues), 0) + body


def anlz_apply(data, cues, ext):
    """The analysis file with its cue lists made from cues ({key: cue}); every other part byte for byte as it was.
    Lists the file lacks are added at its end."""
    hot = sorted((k, v) for k, v in cues.items() if k.startswith("hot:"))
    mem = sorted(((k, v) for k, v in cues.items() if not k.startswith("hot:")), key=lambda kv: kv[1]["ms"])
    made = {(b"PCOB", 1): pcob(1, hot), (b"PCOB", 0): pcob(0, mem)}
    if ext:
        made.update({(b"PCO2", 1): pco2(1, hot), (b"PCO2", 0): pco2(0, mem)})
    out, last = b"", 0
    for name, i, size in tags(data):
        if name in (b"PCOB", b"PCO2"):
            kind = struct.unpack(">I", data[i + 12:i + 16])[0]
            out += data[last:i] + made.pop((name, kind), b"")
            last = i + size
    out += data[last:] + b"".join(made.values())
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def anlz_read(usb, have):
    """{rel: {"files", "cues", "time"}} from each Crate song's analysis files on the USB."""
    out = {}
    for rel, h in have.items():
        dat = usb + h["anlz"] if h["anlz"] else ""
        files = [p for p in (dat, dat[:-3] + "EXT") if dat and os.path.isfile(p)]
        if not files:
            continue
        cues = {}
        for p in files:  # the EXT file's lists, with names and colours, win over the DAT file's
            with open(p, "rb") as f:
                cues.update(anlz_cues(f.read()))
        out[rel] = {"files": files, "time": max(os.path.getmtime(p) for p in files),
                    "cues": {k: project("usbanlz", k, v, rel) for k, v in cues.items()}}
    return out


def anlz_backup(usb, files, backups):
    """The analysis files about to change, copied to dj-backups/cues-anlz-<USB>-<time>/ (the last 20 kept)."""
    label = "cues-anlz-" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in os.path.basename(usb))
    out = os.path.join(backups, f"{label}-{time.strftime('%Y%m%d-%H%M%S')}")
    n = 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(backups, f"{label}-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
    for p in files:
        to = os.path.join(out, os.path.relpath(p, usb))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copy2(p, to)
    mine = sorted(f for f in os.listdir(backups) if f.startswith(label + "-"))
    for old in mine[:-20]:
        shutil.rmtree(os.path.join(backups, old), ignore_errors=True)
    return out


def anlz_write(usb, have, full, backups):
    """Writes each song's whole cue set ({rel: {key: cue}}) into its analysis files."""
    files = [p for rel in full for p in have[rel]["files"]]
    anlz_backup(usb, files, backups)
    for rel, cues in full.items():
        for p in have[rel]["files"]:
            with open(p, "rb") as f:
                data = f.read()
            new = anlz_apply(data, cues, p.endswith(".EXT"))
            if new != data:
                tmp = p + ".crate-tmp"
                with open(tmp, "wb") as f:
                    f.write(new)
                os.replace(tmp, p)
            try:
                os.remove(os.path.join(os.path.dirname(p), "._" + os.path.basename(p)))
            except OSError:
                pass


# ---- smart cues (smartcues.py): Intro, Build-up, Drop, Breakdown, Outro in the hot cue slots still empty ---------

SMART_PLACES = ("mac", "usbdb", "usbanlz")  # rekordbox's: they also take the points with no free pad, as memory cues


def smart_fill(points, have, to_ms, bar_ms, memory, put=None):
    """The smart points a place (or every place, as one) can take: ({key: cue} to add, how many found no free pad).
    have: the cues it holds, as [(key, cue)]. A point within a bar of a hot cue already there is left out (that part
    has its cue); the others go to the empty pads in time order. With no pad left: a memory cue where memory is
    True and no cue is within a bar, else nothing. Nothing that's there is moved, renamed or replaced. put: gets the
    ids of the points that went in."""
    import smartcues
    taken = {k for k, _ in have}
    hot = [v["ms"] for k, v in have if k.startswith("hot:")]
    every = [v["ms"] for _, v in have]
    free = [f"hot:{x}" for x in LETTERS if f"hot:{x}" not in taken]
    add, left = {}, 0
    for p in points:
        ms = to_ms(p["s"])
        if ms < 0 or any(abs(ms - h) < bar_ms for h in hot):
            continue
        cue = {"ms": ms, "name": p.get("name") or p["label"], "color": smartcues.COLORS[p["label"].split(" ")[0]]}
        if free:
            add[free.pop(0)] = cue
            hot.append(ms)
            every.append(ms)
        else:
            left += 1
            if not (memory and f"mem:{ms}" not in taken and not any(abs(ms - h) < bar_ms for h in every)):
                continue
            add[f"mem:{ms}"] = cue
            every.append(ms)
        if put is not None and "id" in p:
            put.append(p["id"])
    return add, left


def smart_clock(place, rel, lead):
    """Seconds on rekordbox's clock to this place's milliseconds. Engine and Serato start an MP3 where ffmpeg does
    (Engine 10 ms later); rekordbox later by the encoder's lead (beats.py)."""
    import beats
    if place in ("engine", "serato") and os.path.splitext(rel)[1].lower() in NOT_ENGINE and lead:
        shift = lead - beats.ENGINE_MP3
        return lambda s: int(round((s - shift) * 1000))
    return lambda s: int(round(s * 1000))


def smart_back(place, rel, lead):
    """This place's milliseconds to seconds on rekordbox's clock (smart_clock the other way)."""
    import beats
    if place in ("engine", "serato") and os.path.splitext(rel)[1].lower() in NOT_ENGINE and lead:
        shift = lead - beats.ENGINE_MP3
        return lambda ms: ms / 1000 + shift
    return lambda ms: ms / 1000


def smart_ours(song, place, rel, cues):
    """Which of a place's cues ({key: cue}) are The Crate's smart cues, still with the name and time it gave them
    (or that you gave them on the page): {key: point id, or None for one you took off}. A cue you renamed or moved on
    a deck is yours. (The USB's DAT files keep no names: a nameless cue there goes by its time alone.)"""
    import smartedit
    mine = smartedit.placed(song)
    pts = [p for p in smartedit.ids(song) if p["id"] in mine]
    if not pts and not song.get("gone"):
        return {}
    to = smart_clock(place, rel, song.get("lead", 0))
    marks = [(to(p["s"]), smartedit.name(p), p["id"]) for p in pts]
    marks += [(to(w[0]), w[1], p["id"]) for p in pts for w in p.get("was") or []]
    marks += [(to(w[0]), w[1], None) for w in song.get("gone") or []]
    out = {}
    for key, v in cues.items():
        if not v:
            continue
        for ms, name, pid in marks:  # (a point before one taken off: they can't both be at one time)
            if abs(v["ms"] - ms) <= smartedit.NEAR_MS and (v.get("name") == name or
                                                           (place == "usbanlz" and not v.get("name"))):
                out[key] = pid
                break
    return out


def smart_want(p, place, key, rel, lead):
    """The cue a smart point makes on this place (key: the pad it's on)."""
    import smartcues, smartedit
    cue = {"ms": smart_clock(place, rel, lead)(p["s"]), "name": smartedit.name(p),
           "color": smartcues.COLORS.get(p["label"].split(" ")[0])}
    return cue if place == "serato" else project(place, key, cue, "")


def smart_fix(song, place, rel, cues):
    """What a place must get so The Crate's smart cues on it are as on the page: {key: cue, or None to take off}."""
    import smartedit
    pts = {p["id"]: p for p in smartedit.ids(song)}
    out, ours = {}, smart_ours(song, place, rel, cues)
    for key, pid in ours.items():
        v, p = cues[key], pts.get(pid)
        if p is None:
            out[key] = None
            continue
        want = smart_want(p, place, key, rel, song.get("lead", 0))
        if want is None or (want["ms"] == v["ms"] and want.get("name") == v.get("name")):
            continue
        if key.startswith("mem:"):  # a memory cue is known by its time: moved, it's another one
            out[key] = None
            key = f"mem:{want['ms']}"
            if cues.get(key) and key not in ours:  # one of yours is there already: it stays
                continue
        out[key] = want
    return out


def smart_edit(rel, song, places, truth, bases, writes, keep, held):
    """Your edits on the page (renamed, moved, taken off) reach every place that has the song. keep: the shared
    cues (truth) change, and merge() takes the change everywhere; a cue taken off is taken off each place here
    (merge never takes one off). Places that can't be written now (rekordbox open): held, for next run."""
    if not song.get("points") and not song.get("gone"):
        return
    if keep:
        for p in places:  # (placed before cues were kept in step: the shared cues get them first)
            have = p.cues(rel) if p.kind in ("mac", "usbdb") else None
            for key in smart_ours(song, p.kind, rel, have or {}):
                if key not in truth:
                    truth[key] = clean(have[key])
        for key, v in smart_fix(song, "mac", rel, truth).items():
            if v is None:
                truth.pop(key, None)
            else:
                truth[key] = clean(v)
    for p in places:
        apart = p.kind == "engine" and rel in getattr(p, "mp3", {})
        cues = p.mp3[rel]["cues"] if apart else p.cues(rel)
        if cues is None:
            continue
        out = smart_fix(song, p.kind, rel, cues)
        if out and not p.writable:  # (kept in step: merge() holds the change too, but the page's edit waits here)
            held.add(rel)
            continue
        if keep and not apart:
            for key in smart_ours(song, p.kind, rel, cues):  # merge() mustn't take the old one for your edit
                bases.setdefault(p.name, {})[key] = cues[key]
            out = {k: v for k, v in out.items() if v is None}
        if out:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(out)


def smart_own(rel, song, places, truth, more=()):
    """Your own cues in the song: seconds on rekordbox's clock, from every library (The Crate's smart ones left
    out). more: (place kind, {key: cue}) from elsewhere (Serato's tags)."""
    lead, out = song.get("lead", 0), []
    every = [("mac", truth)] + [(p.kind, p.mp3[rel]["cues"] if p.kind == "engine" and rel in getattr(p, "mp3", {})
                                 else p.cues(rel)) for p in places] + list(more)
    for kind, cues in every:
        if not cues:
            continue
        ours, back = smart_ours(song, kind, rel, cues), smart_back(kind, rel, lead)
        out += [back(v["ms"]) for k, v in cues.items() if v and k not in ours]
    return out


def smart_seen(rel, song, places, truth):
    """The song's cues for the page's waveform, smart ones left out: [[seconds, name, colour]]."""
    import smartedit
    lead, got = song.get("lead", 0), []
    for kind, cues in [("mac", truth)] + [(p.kind, p.cues(rel)) for p in places]:
        if not cues:
            continue
        ours, back = smart_ours(song, kind, rel, cues), smart_back(kind, rel, lead)
        got += [[round(back(v["ms"]), 3), v.get("name") or "", v.get("color") or ""]
                for k, v in cues.items() if v and k not in ours]
    out = []
    for c in sorted(got):
        if out and c[0] - out[-1][0] <= smartedit.SAME_S:
            out[-1][1], out[-1][2] = out[-1][1] or c[1], out[-1][2] or c[2]
            continue
        out.append(c)
    return out


def smart_find(dir, src, rels, places, budget, data=None):
    """Each song's parts (smart-cues.json), with rekordbox's own phrases where it analysed the song."""
    import smartcues
    mac = next((p for p in places if p.kind == "mac"), None)
    pssi = {}
    if mac is not None:
        share = os.environ.get("REKORDBOX_SHARE") or os.path.join(os.path.dirname(mac.file), "share")
        if not os.path.isdir(share):
            share = os.path.expanduser("~/Library/Pioneer/rekordbox/share")
        for rel, h in mac.have.items():
            if h.get("anlz"):
                dat = share + h["anlz"] if h["anlz"].startswith("/") else os.path.join(share, h["anlz"])
                pssi[rel] = (dat[:-4] + ".EXT", dat)
    return smartcues.find(dir, src, rels, pssi, budget, data)


def smart_place(rel, song, places, truth, writes, marks, keep, more=lambda: ()):
    """Puts one song's smart points where they can go. keep (cues kept in step): into the shared cues (truth), from
    where every place gets them, as one, judged against every place's cues; and to Engine's MP3s, which are kept
    apart, on Engine's clock. Not kept in step: each place on its own. Each place gets them once per song (a cue you
    take out isn't put back). Only a song with no cues of yours anywhere (one where it starts counts as none; more():
    Serato's, read only when needed), unless you asked for it (then only its empty pads, as always). marks gets
    (rel, place name, cues placed, points without a pad)."""
    import smartedit
    done = set(song.get("done") or [])
    pts, bar = smartedit.ids(song), int(song.get("bar", 0) * 1000)
    if not pts or not bar:
        return
    there = [p for p in places if p.cues(rel) is not None]
    apart = [p for p in places if p.kind == "engine" and rel in getattr(p, "mp3", {}) and p.name not in done]
    if keep:
        todo = ("truth" not in done and there) or apart
    else:
        todo = [p for p in places if p.writable and p.name not in done and
                (p.cues(rel) is not None or rel in getattr(p, "mp3", {}))]
    if not todo:
        return
    if not song.get("asked") and not smartedit.none_own(smart_own(rel, song, places, truth, more()), pts):
        song["own"] = True  # yours are there: smart cues stay out of it
        return
    song.pop("own", None)
    if keep:
        if "truth" not in done and there:
            have = list(truth.items()) + [kv for p in there for kv in p.cues(rel).items()]
            put = []
            add, left = smart_fill(pts, have, smart_clock("mac", rel, 0), bar, True, put)
            truth.update({k: clean(v) for k, v in add.items()})
            song["put"] = sorted(smartedit.placed(song) | set(put))  # (in the shared cues now: The Crate's)
            marks.append((rel, "truth", len(add), left, put))
        for p in apart:
            put = []
            add, left = smart_fill(pts, list(p.mp3[rel]["cues"].items()),
                                   smart_clock("engine", rel, song.get("lead", 0)), bar, False, put)
            if add:
                writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
            marks.append((rel, p.name, len(add), left, put))
        return
    for p in todo:
        h = p.cues(rel) if p.cues(rel) is not None else p.mp3[rel]["cues"]
        put = []
        add, left = smart_fill(pts, list(h.items()), smart_clock(p.kind, rel, song.get("lead", 0)), bar,
                               p.kind in SMART_PLACES, put)
        add = {k: project(p.kind, k, v, "") for k, v in add.items()}
        put = [i for i, v in zip(put, add.values()) if v]  # (put and add are in the same order)
        add = {k: v for k, v in add.items() if v}
        if add:
            writes.setdefault(p.name, {}).setdefault(rel, {}).update(add)
        marks.append((rel, p.name, len(add), left, put))


def smart_serato(dir, src, usb, rels, data, marks, problems, mine=lambda rel, more: [], want=None):
    """Serato keeps cues in the song file itself: on a USB Serato has used (its _Serato_/database V2), the USB's copy
    of each song gets the smart points in its empty Serato pads, in place and only in its tag's spare room, so the
    file keeps its size and time (usb_tidy.py never takes it for an older copy). The Mac's file isn't touched. Each
    USB is noted on its own ("serato@<USB>"), so a cue you take out in Serato isn't put back. Only a song with none
    of your own cues (mine(rel, Serato's): the rest, in seconds), unless you asked; your edits on the page reach the
    copies that have them. want: the songs that get smart cues (all with points when None)."""
    if not usb or not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        return
    import layout, place, serato, smartedit
    name = "serato@" + os.path.basename(usb.rstrip("/"))
    folder = place.folder(usb, dir)
    there = layout.places(folder, rels)
    for rel in rels:
        song = data["songs"].get(rel) or {}
        done = name in (song.get("done") or [])
        edit = done and song.get("rev", 0) != (song.get("srev") or {}).get(name, 0)
        if not edit and (done or not song.get("points") or not song.get("bar") or
                         (want is not None and rel not in want)):
            continue
        copy = os.path.join(folder, there.get(rel, rel))
        try:
            if not os.path.isfile(copy):  # not on this USB yet: next time
                continue
            have = serato.cues(copy)
            if have is None:  # a kind of file Serato's cues can't be put in
                continue
            pads = {f"hot:{LETTERS[i]}": v for i, v in have.items() if i < 8}
            st = os.stat(copy)
            if edit:
                fix = {LETTERS.index(k[4:]): v for k, v in smart_fix(song, "serato", rel, pads).items()}
                try:
                    if fix:
                        serato.add_cues(copy, fix, same_size=True, replace=True)
                    song.setdefault("srev", {})[name] = song.get("rev", 0)
                except serato.NoRoom:
                    problems.append(f"Serato's cues on {rel} couldn't be changed: no room in its tag")
                finally:
                    os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))
                continue
            if not song.get("asked") and not smartedit.none_own(mine(rel, [("serato", pads)]), song["points"]):
                song["own"] = True
                continue
            put = []
            add, left = smart_fill(smartedit.ids(song), list(pads.items()),
                                   smart_clock("serato", rel, song.get("lead", 0)), int(song["bar"] * 1000), False, put)
            if add:
                try:
                    serato.add_cues(copy, {LETTERS.index(k[4:]): v for k, v in add.items()}, same_size=True)
                except serato.NoRoom:
                    add, left, put = {}, len(song["points"]), []
                finally:
                    os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))
            marks.append((rel, name, len(add), left, put))
        except Exception as e:
            problems.append(f"Serato's cues couldn't be put in {rel}: {e}"[:300])


def smart_mark(data, marks, done_places, places=(), writes=None):
    """Notes which places got each song's smart points (a place that could be written and had nothing to write for
    the song counts too), and the songs where some found no free pad."""
    import smartedit
    idle = {p.name for p in places if p.writable}
    for rel, name, n, left, *put in marks:
        if name not in done_places and not (name in idle and rel not in (writes or {}).get(name, {})):
            continue
        song = data["songs"].get(rel)
        if song is None:
            continue
        song["put"] = sorted(smartedit.placed(song) | set(put[0] if put else []))
        song["done"] = sorted(set(song.get("done") or []) | {name})
        song["placed"] = song.get("placed", 0) + n
        if left:
            song["noroom"] = True


def smart_held(data, places, writes, done, marks, rels, want=None, edits=()):
    """The songs whose smart cues wait for rekordbox on this Mac (it was open, or hasn't the song yet), or whose
    edits on the page do: dj.py runs again without the USB for them, until a run gets them in. want: the songs that
    get smart cues (all with points when None)."""
    mac = [p for p in places if p.kind == "mac"]
    songs = data["songs"]
    waiting = {r for r in (rels if want is None else want) if (songs.get(r) or {}).get("points")
               and not (songs.get(r) or {}).get("own")
               and not {"mac", "truth"} & set((songs.get(r) or {}).get("done") or [])} | set(edits)
    if not mac:  # rekordbox isn't here or couldn't be read: its songs wait (dj.py only tries again once its library is)
        data["held"] = sorted((set(data.get("held") or []) | waiting) & set(rels))
        return
    if not mac[0].writable or (writes.get(mac[0].name) and mac[0].name not in done):
        waiting |= set(data.get("held") or []) | {m[0] for m in marks if m[2]}
    data["held"] = sorted(waiting & set(rels))


# ---- the state, the history, and the one-line summary ------------------------------------------------------------

def load(path, empty):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


def running():
    from pyrekordbox.masterdb.database import get_rekordbox_pid
    return bool(get_rekordbox_pid())


def crate(src):
    """Every song in the Crate's folder, by its place inside it."""
    out = []
    for d, _, files in os.walk(src):
        out += [os.path.relpath(os.path.join(d, f), src) for f in files if not f.startswith(".")]
    return sorted(nfc(r) for r in out)


class Place:
    """One library: what it holds now, and how to write to it."""
    def __init__(self, name, kind, have, writable, why=""):
        self.name, self.kind, self.have, self.writable, self.why = name, kind, have, writable, why

    def cues(self, rel):
        return self.have[rel]["cues"] if rel in self.have else None

    def time(self, rel, key):
        h = self.have[rel]
        return h.get("times", {}).get(key) or h.get("time") or 0.0


def gather(src, usb, rels, mac_db, is_open, problems):
    """Reads every place that's there; returns ([Place], closers, songs waiting for the Prime 4)."""
    places, closers, waiting = [], [], []
    shut = not is_open()
    label = os.path.basename((usb or "").rstrip("/"))
    try:
        db = mac_open(mac_db)
        closers.append(db.close)
        places.append(Place("mac", "mac", mac_read(db, src, rels), shut))
        places[-1].db, places[-1].file = db, mac_file(db, mac_db)
    except Exception as e:  # no rekordbox on this Mac, or a library this can't read
        if not isinstance(e, (FileNotFoundError, ImportError)) and "not found" not in str(e).lower():
            problems.append(f"rekordbox on this Mac couldn't be read: {e}")
    if usb and os.path.isdir(usb):
        if os.path.isfile(engine_db(usb)):
            try:
                mp3 = {}
                have, waiting = engine_read(usb, rels, mp3)
                places.append(Place("engine@" + label, "engine", have, True))
                places[-1].mp3 = mp3
            except Exception as e:
                problems.append(f"Engine on the USB couldn't be read: {e}")
        if os.path.isfile(usb_db(usb)):
            try:
                import rekordbox_usb
                lib = rekordbox_usb.opened(usb_db(usb))
                closers.append(lib.close)
                have = usbdb_read(lib, rels, layout.places(place.folder(usb), rels), place.web(usb))
                places.append(Place("usbdb@" + label, "usbdb", have, shut))
                places[-1].lib = lib
                places.append(Place("usbanlz@" + label, "usbanlz", anlz_read(usb, have), shut))
            except Exception as e:
                problems.append(f"the USB's rekordbox library couldn't be read: {e}")
    return places, closers, waiting


def merge(rel, places, truth, bases, hist, held=None):
    """One song: works out the newest value of every cue slot and what each place must get. Returns
    ({place name: {key: cue}} to write, {place name: number of slots it brought in})."""
    writes, brought = {}, {}
    there = [p for p in places if p.cues(rel) is not None]
    keys = set(truth) | {k for p in there for k in p.cues(rel)}
    for key in sorted(keys):
        now = truth.get(key)
        edits = []
        for p in there:
            v, base = p.cues(rel).get(key), bases.setdefault(p.name, {}).get(key)
            should = project(p.kind, key, now, rel) if now else None
            if v is not None and v != base and v != should:
                edits.append((p.time(rel, key), RANK[p.kind], p, v, base if base is not None else should))
        if edits:
            new = dict(now or {})
            for _, _, p, v, ref in sorted(edits, key=lambda e: e[:2]):  # oldest first, so the newest has the last say
                ref = ref or {}
                for f in set(v) | set(ref):
                    if v.get(f) != ref.get(f):
                        new[f] = v.get(f)
            new = clean(new)
            if new != now:
                truth[key] = now = new
                winner = sorted(edits, key=lambda e: e[:2])[-1][2]
                brought[winner.name] = brought.get(winner.name, 0) + 1
        for p in there:
            want = project(p.kind, key, now, rel) if now else None
            v = p.cues(rel).get(key)
            if want is None:
                continue
            if v != want and p.writable:
                writes.setdefault(p.name, {})[key] = want
                hist.append({"rel": rel, "key": key, "place": p.name, "old": v, "new": want})
            elif v != want and held is not None:  # rekordbox is open: its side gets this one next run
                held.add((rel, key))
                if v is not None:
                    bases[p.name][key] = v
            elif v is not None:
                bases[p.name][key] = v
    return writes, brought


def apply(places, usb, writes, backups, problems, is_open):
    """Writes each place's changes ({place name: {rel: {key: cue}}}); returns the names whose write went through."""
    done = set()
    for p in places:
        w = writes.get(p.name)
        if not w:
            continue
        if p.kind != "engine" and is_open():  # rekordbox opened since the start: its files wait for next run
            continue
        try:
            if p.kind == "engine":
                for rel, key in engine_write(usb, {**p.have, **getattr(p, "mp3", {})}, w, backups):
                    w[rel].pop(key, None)
                    problems.append(f"{rel}: no free loop on the Prime 4 for the loop at {when(int(key[4:]))}")
            elif p.kind == "mac":
                import rekordbox
                p.db.session.execute(__import__("sqlalchemy").text("PRAGMA wal_checkpoint(TRUNCATE)"))
                rekordbox.backup(p.file, backups)
                try:
                    mac_write(p.db, p.have, w)
                    p.db.session.commit()
                except Exception:
                    p.db.session.rollback()
                    raise
            elif p.kind == "usbdb":
                import rekordbox_usb
                from sqlalchemy import text
                saved = rekordbox_usb.backup(usb_db(usb), backups, os.path.basename(usb.rstrip("/")))
                try:
                    usbdb_write(p.lib, p.have, w)
                    p.lib.session.commit()
                    p.lib.session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                    if p.lib.session.execute(text("PRAGMA integrity_check")).scalar() != "ok":
                        raise RuntimeError("the USB's library didn't pass its check after the change")
                except Exception:
                    p.lib.session.rollback()
                    p.lib.close()
                    rekordbox_usb.restore(saved, usb_db(usb))
                    raise
            elif p.kind == "usbanlz":
                full = {rel: {k: v for k, v in {**p.have[rel]["cues"], **w[rel]}.items() if v is not None} for rel in w}
                anlz_write(usb, p.have, full, backups)
            done.add(p.name)
        except Exception as e:  # that place keeps what it had and is tried again next run
            problems.append(f"{PLACES[p.kind]} couldn't take the cues: {e}"[:300])
    return done


def smart_start(dir, src, rels, places, smart, budget):
    """The smart cues data, with your edits from the page in, and the songs that get smart cues by your choice
    (smart: True for every song, else one of smartedit.MODES) worked out."""
    import smartcues, smartedit
    how = "all" if smart is True else smartedit.mode(smart) if smart else "off"
    data = smartcues.load(dir)
    smartedit.take(dir, data, lambda d: smartcues.save(dir, d))
    if "since" not in data:  # a new install: every song it brings is new; one that had smart cues: from now on
        data["since"] = time.time() if data["songs"] else 0
        smartcues.save(dir, data)
    want = [r for r in rels if smartedit.wanted(data, r, how, os.path.join(src, r))]
    if want:
        data = smart_find(dir, src, want, places, budget, data)
    return data, set(want)


def smart_both(data, rel, song, places, truth):
    """A song that got smart cues and has cues of yours too (asked once, on the page)."""
    import smartedit
    if not song.get("points") or song.get("kept") or song.get("asked") or data.get("bothAsked"):
        return False
    cues = [("mac", truth)] + [(p.kind, p.cues(rel)) for p in places]
    if not any(c and smart_ours(song, k, rel, c) for k, c in cues):
        return False
    return not smartedit.none_own(smart_own(rel, song, places, truth), song["points"])


def serato_reader(dir, usb, rels):
    """Serato's cues in the USB's copy of a song, read only when asked: rel -> [("serato", {key: cue})]."""
    if not usb or not os.path.isfile(os.path.join(usb, "_Serato_", "database V2")):
        return lambda rel: []
    import layout, place, serato
    folder = place.folder(usb, dir)
    there = layout.places(folder, rels)

    def read(rel):
        try:
            have = serato.cues(os.path.join(folder, there.get(rel, rel)))
        except Exception:
            return []
        return [("serato", {f"hot:{LETTERS[i]}": v for i, v in (have or {}).items() if i < 8})]
    return read


def sync(dir, src, usb, mac_db=None, rels=None, is_open=running, backups=None, smart=False, keep=True, budget=240.0):
    """Brings cue points in step across Engine on the USB, rekordbox on this Mac and the USB's rekordbox library.
    smart: smart cues go in the empty pads of the songs your choice names (True: every song; else "off", "new" or
    "all", smartedit.py), and your edits of them on the page reach every place; keep False: only those, nothing
    else is synced. Returns {"line": one short line ("" when nothing moved), "in": {place: n}, "out": {place: n},
    "unmapped": [plain words], "waiting": n songs not analysed on the Prime 4 yet, "problems": [...],
    "smart": (songs with smart cues, songs where some had no free pad)}."""
    import smartcues
    src = nfc(src).rstrip("/")
    usb = (usb or "").rstrip("/")
    backups = backups or os.path.join(dir, "dj-backups")
    rels = [nfc(r) for r in (rels if rels is not None else crate(src))]
    state = load(os.path.join(dir, "cues-state.json"), {"tracks": {}})
    problems = []
    places, closers, waiting = gather(src, usb, rels, mac_db, is_open, problems)
    try:
        writes, brought, hist, unmapped, saved_bases, memory, held = {}, {}, [], [], {}, [], set()
        old_truth, marks, edits = {}, [], set()
        data, want = smart_start(dir, src, rels, places, smart, budget)
        songs = data["songs"]
        serato_of = serato_reader(dir, usb, rels)
        seen, both = {}, []
        if not keep:  # cues not kept in step: smart cues only, each place on its own
            for rel in rels:
                song = songs.get(rel) or {}
                smart_edit(rel, song, places, {}, {}, writes, False, edits)
                if rel in want:
                    smart_place(rel, song, places, {}, writes, marks, False, lambda: serato_of(rel))
                seen[rel] = smart_seen(rel, song, places, {})
                if smart_both(data, rel, song, places, {}):
                    both.append(rel)
            done = apply(places, usb, writes, backups, problems, is_open)
            smart_serato(dir, src, usb, rels, data, marks, problems,
                         lambda rel, more: smart_own(rel, songs.get(rel) or {}, places, {}, more), want)
            done |= {m[1] for m in marks if m[1].startswith("serato@")}
            smart_mark(data, marks, done, places, writes)
            smart_held(data, places, writes, done, marks, rels, want, smart_undone(edits, writes, done))
            smart_end(dir, data, seen, both)
            n = len({m[0] for m in marks if m[2] and m[1] in done})
            return {"line": ", ".join(([f"smart cues on {n} song{'s' * (n != 1)}"] if n else []) + problems[:1]),
                    "in": {}, "out": {}, "unmapped": [], "waiting": len(waiting), "held": 0, "problems": problems,
                    "smart": smartcues.counts(data)}
        for rel in rels:
            t = state["tracks"].setdefault(rel, {"truth": {}})
            truth = t["truth"]
            song = songs.get(rel) or {}
            before = json.loads(json.dumps(truth))
            bases = {p.name: dict(t.get(p.name, {})) for p in places}
            smart_edit(rel, song, places, truth, bases, writes, True, edits)
            if rel in want:
                smart_place(rel, song, places, truth, writes, marks, True, lambda: serato_of(rel))
            w, b = merge(rel, places, truth, bases, hist, held)
            if truth != before:
                old_truth[rel] = before
            for name, n in b.items():
                brought[name] = brought.get(name, 0) + n
            for name, keys in w.items():
                writes.setdefault(name, {}).setdefault(rel, {}).update(keys)
            saved_bases[rel] = bases
            seen[rel] = smart_seen(rel, song, places, truth)
            if smart_both(data, rel, song, places, truth):
                both.append(rel)
            for p in places:
                if p.cues(rel) is None:
                    continue
                for key, v in truth.items():
                    if project(p.kind, key, v, rel) is None and why_not(p.kind, key, v, rel):
                        memory.append(why_not(p.kind, key, v, rel))
        memory = list(dict.fromkeys(memory))
        if len(memory) > 3:  # one line, not one per cue (rekordbox sets memory cues by itself on many songs)
            memory = [f"{len(memory)} memory cues stay on rekordbox's side: the Prime 4 keeps hot cues and loops"]
        unmapped += memory
        skipped_mp3 = [r for r in rels if os.path.splitext(r)[1].lower() in NOT_ENGINE and
                       any(p.kind == "engine" for p in places) and state["tracks"][r]["truth"]]
        if skipped_mp3:
            unmapped.append(f"{len(skipped_mp3)} MP3/M4A song{'s' * (len(skipped_mp3) != 1)}: cues stay between "
                            "rekordbox and the USB, not Engine (the two start MP3 time at different points)")
        done = apply(places, usb, writes, backups, problems, is_open)
        smart_serato(dir, src, usb, rels, data, marks, problems,
                     lambda rel, more: smart_own(rel, songs.get(rel) or {}, places,
                                                 state["tracks"].get(rel, {}).get("truth", {}), more), want)
        done |= {m[1] for m in marks if m[1].startswith("serato@")}
        smart_mark(data, marks, done | {"truth"}, places, writes)
        smart_held(data, places, writes, done, marks, rels, want, smart_undone(edits, writes, done))
        smart_end(dir, data, seen, both)
        # what each place holds now becomes its starting point for next time
        for rel in rels:
            t = state["tracks"][rel]
            for p in places:
                if p.cues(rel) is None:
                    continue
                base = saved_bases[rel][p.name]
                if p.name in done:
                    for k, v in writes.get(p.name, {}).get(rel, {}).items():
                        if v is None:
                            base.pop(k, None)
                        else:
                            base[k] = v
                if base:
                    t[p.name] = base
                else:
                    t.pop(p.name, None)
            if not t["truth"] and len(t) == 1:
                state["tracks"].pop(rel)
        hist = [h for h in hist if h["place"] in done and h["key"] in writes[h["place"]].get(h["rel"], {})]
        sent = {}
        for h in hist:
            sent[h["place"]] = sent.get(h["place"], 0) + 1
        if hist or old_truth:
            runs = load(os.path.join(dir, "cues-history.json"), [])
            runs.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "usb": os.path.basename(usb), "changes": hist,
                         "truth": old_truth})
            save(os.path.join(dir, "cues-history.json"), runs[-50:])
        save(os.path.join(dir, "cues-state.json"), state)
        unmapped = list(dict.fromkeys(unmapped))
        with open(os.path.join(dir, "cues-unmapped.txt"), "w") as f:  # for the page: what couldn't be carried
            f.write("".join(u + "\n" for u in unmapped))
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = len({m[0] for m in marks if m[2] and m[1] in done | {"truth"}})
    said = line(brought, sent, len(waiting), problems, len(held))
    if n:
        said = ", ".join([f"smart cues on {n} song{'s' * (n != 1)}"] + ([said] if said else []))
    return {"line": said, "in": brought, "out": sent, "unmapped": unmapped, "waiting": len(waiting),
            "held": len(held), "problems": problems, "smart": smartcues.counts(data)}


def smart_undone(edits, writes, done):
    """The songs whose edits still wait: a place that couldn't be written (held), or whose write didn't go through."""
    return set(edits) | {rel for name, w in writes.items() if name not in done for rel in w}


def smart_end(dir, data, seen, both):
    """Saves the smart cues data; the songs' own cues for the page (cues-seen.json); the songs that got smart cues
    and have yours too (asked once on the page)."""
    import smartcues
    if not data.get("bothAsked"):
        data["both"] = sorted(both)
    smartcues.save(dir, data)
    if seen:
        old = load(os.path.join(dir, "cues-seen.json"), {})
        old.update(seen)
        save(os.path.join(dir, "cues-seen.json"), {k: v for k, v in old.items() if v})


def line(brought, sent, waiting, problems, held=0):
    """'12 cues brought in from the Prime 4, 3 sent to rekordbox' ("" when nothing moved)."""
    def by(counts):
        out = {}
        for name, n in counts.items():  # the USB's cue table and its analysis files are one place to you
            label = PLACES[name.split("@")[0]]
            out[label] = max(out.get(label, 0), n) if label == "the USB" else out.get(label, 0) + n
        return out
    parts = [f"{n} cue{'s' * (n != 1)} brought in from {k}" for k, n in by(brought).items() if n]
    parts += [f"{n} sent to {k}" for k, n in by(sent).items() if n]
    if waiting and parts:
        parts.append(f"{waiting} waiting for the Prime 4 to analyse them")
    if held and parts:
        parts.append(f"{held} waiting until rekordbox is closed")
    return ", ".join(parts + problems[:1])


def undo(dir, src, usb, mac_db=None, is_open=running, backups=None):
    """Puts back what the last run replaced, in each place (where nothing newer was set there since). Cues that
    were only added stay. Returns one line."""
    runs = load(os.path.join(dir, "cues-history.json"), [])
    last = next((r for r in reversed(runs) if not r.get("undone")), None)
    if not last:
        return "nothing to undo"
    src, usb = nfc(src).rstrip("/"), (usb or "").rstrip("/")
    backups = backups or os.path.join(dir, "dj-backups")
    rels = sorted({c["rel"] for c in last["changes"]} | set(last.get("truth", {})))
    problems = []
    places, closers, _ = gather(src, usb, rels, mac_db, is_open, problems)
    try:
        writes, left = {}, []
        for c in last["changes"]:
            p = next((p for p in places if p.name == c["place"]), None)
            if c["old"] is None:
                continue
            if p is None or not p.writable or p.cues(c["rel"]) is None:
                left.append(c)
                continue
            if p.cues(c["rel"]).get(c["key"]) == c["new"]:
                writes.setdefault(p.name, {}).setdefault(c["rel"], {})[c["key"]] = c["old"]
        done = apply(places, usb, writes, backups, problems, is_open)
        state = load(os.path.join(dir, "cues-state.json"), {"tracks": {}})
        for rel, truth in last.get("truth", {}).items():
            state["tracks"].setdefault(rel, {})["truth"] = truth
        for name in done:
            for rel, keys in writes[name].items():
                state["tracks"].setdefault(rel, {"truth": {}}).setdefault(name, {}).update(keys)
        save(os.path.join(dir, "cues-state.json"), state)
        if not left and len(done) == len(writes):
            last["undone"] = time.strftime("%Y-%m-%d %H:%M:%S")
            save(os.path.join(dir, "cues-history.json"), runs)
    finally:
        for close in closers:
            try:
                close()
            except Exception:
                pass
    n = sum(len(k) for name in done for k in writes[name].values())
    out = f"{n} cue{'s' * (n != 1)} put back as they were" if n or left else "nothing was replaced (new cues stay)"
    if left:
        out += f"; {len(left)} wait until their library can be written (rekordbox closed, the USB in)"
    return ", ".join([out] + problems[:1])


if __name__ == "__main__":
    job = json.load(sys.stdin)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if job.get("undo"):
        print(undo(job["dir"], job["src"], job.get("usb") or ""))
    else:
        got = sync(job["dir"], job["src"], job.get("usb") or "", rels=job.get("rels"), smart=job.get("smart") or False,
                   keep=job.get("keep", True))
        if got["line"]:
            print(got["line"])
        for u in got["unmapped"][:20]:
            print(u, file=sys.stderr)
