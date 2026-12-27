#!/usr/bin/env python3
"""Writes The Crate's songs into the USB's own rekordbox libraries, so they show from the USB itself: the newer one
(PIONEER/rekordbox/exportLibrary.db, what rekordbox shows under Devices and the newest club decks read) and the older
one beside it (export.pdb, what the CDJ-3000, CDJ-2000NXS2, XDJ-RX3 and earlier read), kept in step with each other. The songs stay
where usb.sh put them, in The Crate's folder on the USB ("SoundCloud Sync", or where you chose: place.py): nothing is copied or moved.

  rekordbox_usb.py < job     job, as JSON: {"usb": where the USB is mounted, "src": the music folder on the Mac,
                             "dir": the app folder, "backups": where the copy from before goes,
                             "songs": [...], "lists": [[name, [song, ...]], ...]}  (as dj.py makes them)

Run by dj.py with the private Python (pyrekordbox). It prints one line saying what it did, or nothing when the
library was already in step.

  Only The Crate's own rows are ever touched: tracks under The Crate's folder (/SoundCloud Sync/, or where place.py says) and the "The Crate" playlist folder.
    Everything else in the library (songs and playlists rekordbox exported, anyone's) stays exactly as it is.
  A USB that has no rekordbox library at all gets a fresh one. One that only has the older kind (export.pdb, made
    by an old rekordbox) is left alone: a new library beside it would hide that export on the newest decks.
  Never while rekordbox is open (it keeps the USB's library open itself); it catches up when rekordbox closes.
  The library is copied to dj-backups before any change, and put back if it fails its check afterwards.
  Where rekordbox on this Mac has the track, its row is linked to it and rekordbox's own analysis (beat grid,
    waveform, tempo, key) and cover go onto the USB with it; a track rekordbox analyses later is filled in on a
    later run. Without rekordbox, the tempo and key The Crate worked out are used and the deck draws the rest.
  A beat grid you fix in rekordbox on this Mac later follows onto the USB (newer(), carry()), but only where the
    USB's copy is still the one The Crate put there (dj-rekordbox-copied.json): a grid a deck moved or re-analysed
    stays. The USB's cue lists stay as they are (cues set on a deck); its files are copied to dj-backups first.
  The older library (export.pdb) is brought in step with the newer one after every change (rekordbox_pdb.py): The
    Crate's tracks and its playlist folder, row for row, nothing else touched, a copy kept first, and the two
    compared afterwards (rekordbox 7.2 warns of a "library inconsistency" when they differ). Only one rekordbox made
    itself is written; a USB without one is left as it is.
  Analysis files sit where rekordbox itself would put them (spot()): the CDJ-3000 looks there without asking."""
import copy, glob, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, time, unicodedata, zlib

import dj_analyze, energy, layout, ledger, listcopies, naming, place, tempo, usbcopy

FOLDER, RECORD = "The Crate", "dj-rekordbox-usb.json"
MARKS = "dj-rekordbox-anlz.json"  # fingerprints of the analysis files The Crate put on USBs (ours())
KINDS = {".mp3": 1, ".mp4": 3, ".m4a": 4, ".flac": 5, ".wav": 11, ".aiff": 12, ".aif": 12}  # rekordbox's own codes
PARTS = ("DAT", "EXT", "2EX")  # the files of one track's analysis
# A fresh library, as rekordbox 7 lays one out (its tables, and the lists a deck's browse menu is built from).
SCHEMA = (
    "CREATE TABLE content(content_id integer primary key, title varchar, titleForSearch varchar, subtitle "
    "varchar, bpmx100 integer, length integer, trackNo integer, discNo integer, artist_id_artist integer, "
    "artist_id_remixer integer, artist_id_originalArtist integer, artist_id_composer integer, "
    "artist_id_lyricist integer, album_id integer, genre_id integer, label_id integer, key_id integer, "
    "color_id integer, image_id integer, djComment varchar, rating integer, releaseYear integer, releaseDate "
    "varchar, dateCreated varchar, dateAdded varchar, path varchar, fileName varchar, fileSize integer, "
    "fileType integer, bitrate integer, bitDepth integer, samplingRate integer, isrc varchar, djPlayCount "
    "integer, isHotCueAutoLoadOn integer, isKuvoDeliverStatusOn integer, kuvoDeliveryComment varchar, "
    "masterDbId integer, masterContentId integer, analysisDataFilePath varchar, analysedBits integer, "
    "contentLink integer, hasModified integer, cueUpdateCount integer, analysisDataUpdateCount integer, "
    "informationUpdateCount integer)",
    "CREATE TABLE genre(genre_id integer primary key, name varchar)",
    "CREATE TABLE artist(artist_id integer primary key, name varchar, nameForSearch varchar)",
    "CREATE TABLE album(album_id integer primary key, name varchar, artist_id integer, image_id integer, "
    "isComplation integer, nameForSearch varchar)",
    "CREATE TABLE label(label_id integer primary key, name varchar)",
    "CREATE TABLE key(key_id integer primary key, name varchar)",
    "CREATE TABLE color(color_id integer primary key, name varchar)",
    "CREATE TABLE playlist(playlist_id integer primary key, sequenceNo integer, name varchar, image_id "
    "integer, attribute integer, playlist_id_parent integer)",
    "CREATE TABLE playlist_content(playlist_id integer, content_id integer, sequenceNo integer)",
    "CREATE TABLE hotCueBankList(hotCueBankList_id integer primary key, sequenceNo integer, name varchar, "
    "image_id integer, attribute integer, hotCueBankList_id_parent integer)",
    "CREATE TABLE hotCueBankList_cue(hotCueBankList_id integer, cue_id integer, sequenceNo integer)",
    "CREATE TABLE history(history_id integer primary key, sequenceNo integer, name varchar, attribute "
    "integer, history_id_parent integer)",
    "CREATE TABLE history_content(history_id integer, content_id integer, sequenceNo integer)",
    "CREATE TABLE image(image_id integer primary key, path varchar)",
    "CREATE TABLE cue(cue_id integer primary key, content_id integer, kind integer, colorTableIndex integer, "
    "cueComment varchar, isActiveLoop integer, beatLoopNumerator integer, beatLoopDenominator integer, inUsec"
    " integer, outUsec integer, in150FramePerSec integer, out150FramePerSec integer, inMpegFrameNumber "
    "integer, outMpegFrameNumber integer, inMpegAbs integer, outMpegAbs integer, inDecodingStartFramePosition"
    " integer, outDecodingStartFramePosition integer, inFileOffsetInBlock integer, OutFileOffsetInBlock "
    "integer, inNumberOfSampleInBlock integer, outNumberOfSampleInBlock integer)",
    "CREATE TABLE menuItem(menuItem_id integer primary key, kind integer, name varchar)",
    "CREATE TABLE category(category_id integer primary key, menuItem_id integer, sequenceNo integer, "
    "isVisible integer)",
    "CREATE TABLE sort(sort_id integer primary key, menuItem_id integer, sequenceNo integer, isVisible "
    "integer, isSelectedAsSubColumn integer)",
    "CREATE TABLE property(deviceName varchar, dbVersion varchar, numberOfContents integer, createdDate "
    "varchar, backGroundColorType integer, myTagMasterDBID integer)",
    "CREATE TABLE recommendedLike(content_id_1 integer, content_id_2 integer, rating integer, createdDate "
    "integer)",
    "CREATE TABLE myTag(myTag_id integer primary key, sequenceNo integer, name varchar, attribute integer, "
    "myTag_id_parent integer)",
    "CREATE TABLE myTag_content(myTag_id integer, content_id integer)",
    "CREATE INDEX index_playlist_content_playlist_id on playlist_content(playlist_id)",
    "CREATE INDEX index_myTag_content_myTag_id on myTag_content(myTag_id)",
    "CREATE INDEX index_myTag_content_content_id on myTag_content(content_id)",
    "CREATE INDEX index_hotCueBankList_cue_hotCueBankList_id on hotCueBankList_cue(hotCueBankList_id)",
)
COLORS = ["Pink", "Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple"]
MENU = [  # (id, kind, name)
    [1, 128, "GENRE"], [2, 129, "ARTIST"], [3, 130, "ALBUM"], [4, 131, "TRACK"], [5, 133, "BPM"], [6, 134,
    "RATING"], [7, 135, "YEAR"], [8, 136, "REMIXER"], [9, 137, "LABEL"], [10, 138, "ORIGINAL ARTIST"], [11,
    139, "KEY"], [12, 141, "CUE"], [13, 142, "COLOR"], [14, 146, "TIME"], [15, 147, "BITRATE"], [16, 148,
    "FILE NAME"], [17, 132, "PLAYLIST"], [18, 152, "HOT CUE BANK"], [19, 149, "HISTORY"], [20, 145,
    "SEARCH"], [21, 150, "COMMENTS"], [22, 140, "DATE ADDED"], [23, 151, "DJ PLAY COUNT"], [24, 144,
    "FOLDER"], [25, 161, "DEFAULT"], [26, 162, "ALPHABET"], [27, 170, "MATCHING"]
]
CATEGORY = [
    [1, 1, 0, 0], [2, 2, 1, 1], [3, 3, 2, 1], [4, 4, 3, 1], [5, 17, 5, 1], [6, 5, 0, 0], [7, 6, 0, 0], [8,
    7, 0, 0], [9, 8, 0, 0], [10, 9, 0, 0], [11, 10, 0, 0], [12, 11, 4, 1], [15, 13, 0, 0], [17, 24, 9, 1],
    [18, 20, 7, 1], [19, 14, 0, 0], [20, 15, 0, 0], [21, 16, 0, 0], [22, 19, 6, 1], [23, 18, 0, 0], [26, 27,
    8, 1], [27, 22, 10, 1]
]
SORT = [
    [0, 25, 1, 1, 0], [1, 26, 2, 1, 0], [2, 2, 3, 1, 0], [3, 3, 4, 1, 0], [4, 5, 5, 1, 0], [5, 6, 6, 1, 0],
    [6, 1, 0, 0, 0], [7, 21, 0, 0, 0], [8, 14, 0, 0, 0], [9, 8, 0, 0, 0], [10, 9, 0, 0, 0], [11, 10, 0, 0,
    0], [12, 11, 7, 1, 0], [13, 15, 0, 0, 0], [15, 13, 0, 0, 0], [16, 23, 0, 0, 0], [17, 22, 0, 0, 0]
]
OPEN = "rekordbox is open, so the USB's library was left alone; it catches up when you close it"
OLDER = ("this USB only has the older kind of rekordbox library, so it was left alone: export to it once from "
         "rekordbox 7, and The Crate keeps it up from then on")
COLUMNS = ("title titleForSearch subtitle bpmx100 length trackNo discNo artist_id_artist artist_id_remixer "
           "artist_id_originalArtist artist_id_composer artist_id_lyricist album_id genre_id label_id key_id color_id "
           "image_id djComment rating releaseYear releaseDate dateCreated dateAdded path fileName fileSize fileType "
           "bitrate bitDepth samplingRate isrc djPlayCount isHotCueAutoLoadOn isKuvoDeliverStatusOn "
           "kuvoDeliveryComment masterDbId masterContentId analysisDataFilePath analysedBits contentLink hasModified "
           "cueUpdateCount analysisDataUpdateCount informationUpdateCount").split()


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def device(rel, music=place.NAME):
    """A song's place as the USB's library names it."""
    return "/" + music + "/" + nfc(rel).replace(os.sep, "/")


def num(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def running():
    from pyrekordbox.masterdb.database import get_rekordbox_pid
    return bool(get_rekordbox_pid())


def opened(db_file):
    import logging
    logging.disable(logging.WARNING)
    from pyrekordbox.onelibrary import OneLibrary
    lib = OneLibrary(db_file)
    shut = lib.close

    def close():
        """pyrekordbox closes only the session: its engine keeps the sqlite connection open until Python's garbage
        collector gets to it, and that late close can fold the -wal into the library at any moment, even after a
        failed write's backup has been put back. So the connection is shut here and now."""
        try:
            if lib.session is not None:
                shut()
        finally:
            lib.engine.dispose()
    lib.close = close
    return lib


def mac(job, master=None):
    """What rekordbox on this Mac holds for each song ({song: {...}}): its ids there, its tempo and key, and where
    its analysis and cover are. {} when there's no rekordbox on this Mac. Reads only. The tempo is the one in its
    beat grid (what plays when the song is loaded), 0 until rekordbox has analysed the song: never the number in
    its list, which for a song The Crate added is only what The Crate once wrote there."""
    try:
        import logging
        logging.disable(logging.WARNING)
        from pyrekordbox import MasterDatabase
        db = MasterDatabase(path=master) if master else MasterDatabase()
    except Exception:  # no rekordbox here, or a library this can't read: the USB is written without it
        return {}
    try:
        file = master or str(db.engine.url.database)
        share = os.environ.get("REKORDBOX_SHARE") or os.path.join(os.path.dirname(file), "share")
        src, have, named = nfc(job["src"]).rstrip("/") + "/", {}, {}
        for c in db.get_content().all():
            if c.FolderPath:
                have[nfc(c.FolderPath)] = c
                if nfc(c.FolderPath).startswith(src):
                    named.setdefault(os.path.basename(nfc(c.FolderPath)), []).append(c)
        out = {}
        for s in job["songs"]:
            same = named.get(os.path.basename(nfc(s["rel"])), [])  # (a row still at the file's place from before)
            c = have.get(src + nfc(s["rel"])) or (have.get(src + nfc(s["was"])) if s.get("was") else None) or \
                (same[0] if len(same) == 1 else None)
            if c is None:
                continue
            anlz, img = share + (c.AnalysisDataPath or ""), share + (c.ImagePath or "")
            anlz = anlz if c.AnalysisDataPath and os.path.isfile(anlz) else ""
            key = getattr(c, "Key", None)
            out[s["rel"]] = {
                "db": num(c.MasterDBID), "id": num(c.MasterSongID) or num(c.ID), "link": num(c.ContentLink),
                "bpm": tempo.grid(anlz) if anlz else 0, "key": (key.ScaleName or "") if key is not None else "",
                "length": num(c.Length),
                "bitrate": num(c.BitRate), "depth": num(c.BitDepth), "rate": num(c.SampleRate),
                "anlz": anlz,
                "art": img if c.ImagePath and all(os.path.isfile(img[:-4] + x) for x in ("_s.jpg", "_m.jpg")) else "",
                "created": str(c.DateCreated or "")[:10], "added": str(c.StockDate or "")[:10]}
        return out
    except Exception:
        return {}
    finally:
        db.close()


BLANK = {"db": 0, "id": 0, "link": 0, "bpm": 0, "key": "", "length": 0, "bitrate": 0, "depth": 0, "rate": 0,
         "anlz": "", "art": "", "created": "", "added": ""}  # a song rekordbox on this Mac doesn't know


def cued(dat):
    """Does this analysis hold cue points (hot cues, memory cues, loops)? (Read by The Crate's own reader, which
    knows every cue form rekordbox 7 writes.)"""
    import cues
    for part in ("DAT", "EXT"):
        try:
            with open(dat[:-3] + part, "rb") as f:
                if cues.anlz_cues(f.read()):
                    return True
        except (OSError, ValueError, struct.error, IndexError, KeyError):
            pass
    return False


def carried(job, known):
    """A song copied in from another USB brought that USB's analysis along (friend.py): its beat grid, waveform and
    cue points. It is used where rekordbox on this Mac has none for the song, or has one without cue points while
    the one that came along holds some. Cue points you set yourself on this Mac always win."""
    for s in job["songs"]:
        a = s.get("anlz") or ""
        if not a or not os.path.isfile(a):
            continue
        k = known.get(s["rel"])
        if k and k.get("anlz") and (cued(k["anlz"]) or not cued(a)):
            continue
        k = known.setdefault(s["rel"], dict(BLANK))
        k["anlz"] = a
        k["bpm"] = tempo.grid(a) or k["bpm"] or int(s.get("friend_bpm") or 0)  # (the grid that goes along)
        k["key"] = k["key"] or s.get("friend_key") or ""
    return known


def crate(job, known):
    """The Crate's own analysis of a song (dj_analyze.py: beat grid, waveforms, key) where neither rekordbox on this
    Mac nor another USB has one for it, so the song is analysed on the USB too, without rekordbox."""
    for s in job["songs"]:
        a, g = s.get("grid_anlz") or "", s.get("own_grid") or {}
        if not a or not os.path.isfile(a) or not g.get("bpm") or (known.get(s["rel"]) or {}).get("anlz"):
            continue
        k = known.setdefault(s["rel"], dict(BLANK))
        k.update(anlz=a, ours=True, grid=g, bpm=int(round(float(g["bpm"]) * 100)), key=k["key"] or s.get("musical_key") or "")
    return known


def mark(data, part):
    """A fingerprint of an analysis file as The Crate wrote it onto a USB, its beat grid aside."""
    return hashlib.sha1(swap(data, b"PQTZ") if part == "DAT" else data).hexdigest()


GRID = "grid:"  # (a beat grid The Crate wrote, per track: grid_mark)


def grid_mark(usb, anlz, data):
    """A fingerprint of the beat grid in an analysis file The Crate wrote onto a USB (anlz: the track's first file
    there), for that track: only the last one written counts (keep_grid)."""
    return grid_key(usb, anlz) + hashlib.sha1(part(data, b"PQTZ")).hexdigest()


def grid_key(usb, anlz):
    return f"{GRID}{os.path.basename(usb.rstrip('/'))}{anlz}|"


def grid_noted(usb, anlz, data, made):
    """Is the beat grid in the USB's analysis file (data) the one The Crate noted writing for that track (grid_mark)?
    None when it noted none for it (written before it kept such notes)."""
    m = grid_mark(usb, anlz, data)
    if m in made:
        return True
    k = m.rsplit("|", 1)[0] + "|"
    return False if any(x.startswith(k) for x in made if x.startswith(GRID)) else None


def grid_kept(usb, anlz, data, mine, made):
    """Is the beat grid there still the one The Crate put there? Its note (grid_noted); with none, the grid of its
    analysis on the Mac (mine)."""
    said = grid_noted(usb, anlz, data, made)
    if said is not None:
        return said
    with open(mine[:-3] + "DAT", "rb") as f:
        return part(data, b"PQTZ") == part(f.read(), b"PQTZ")


def keep_grid(made, m):
    made.difference_update([x for x in made if x.startswith(m.rsplit("|", 1)[0] + "|")])
    made.add(m)


def marks(job):
    """The fingerprints of every analysis file The Crate has put on a USB (kept on the Mac)."""
    try:
        with open(os.path.join(job["dir"], MARKS)) as f:
            return set(json.load(f))
    except (KeyError, TypeError, OSError, ValueError):
        return set()


def keep_marks(job, made, was):
    if job.get("dir") and made != was:
        file = os.path.join(job["dir"], MARKS)
        with open(file + ".tmp", "w") as f:
            json.dump(sorted(made), f)
        os.replace(file + ".tmp", file)


def part(data, four):
    """An analysis file's part named four, b"" when it has none."""
    i = struct.unpack(">I", data[4:8])[0]
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        if data[i:i + 4] == four:
            return data[i:i + size]
        i += size
    return b""


def ours(usb, anlz, mine, path, grid=None, made=()):
    """Is a USB row's analysis The Crate's own, every file of it as The Crate put it there (made: their
    fingerprints), or as mine (The Crate's analysis of this song on the Mac) would be? Its beat grid aside where it
    is one The Crate wrote there (counted at double or half since, tempo.fold: grid_mark); with grid, also with that
    beat grid in it. Its cue lists aside too (smart cues, a cue set on a deck: kept when rekordbox's analysis goes
    in, cues_set). Any other change since (a grid moved in rekordbox on the USB, rekordbox's own analysis) and it isn't
    ours: left as it is. Mine is also what The Crate had there before it drew the song's grid again (dj_analyze.keep)."""
    was = os.path.join(os.path.dirname(mine), dj_analyze.WAS, os.path.basename(mine))
    return any(_ours(usb, anlz, m, path, grid, made) for m in (mine, was) if m == mine or os.path.isfile(was))


def _ours(usb, anlz, mine, path, grid, made):
    import anlz as A
    try:
        for p in PARTS:
            if not os.path.isfile(usb + anlz[:-3] + p):
                if p == "DAT":
                    return False
                continue
            with open(usb + anlz[:-3] + p, "rb") as f:
                have = f.read()
            if mark(have, p) not in made:
                with open(mine[:-3] + p, "rb") as f:
                    if cueless(have, p) != cueless(repath(f.read(), path), p):
                        return False
            if p == "DAT" and not grid_kept(usb, anlz, have, mine, made):
                return False  # (its beat grid isn't one The Crate put there: moved in rekordbox, on the USB)
            if p == "DAT" and grid and part(have, b"PQTZ") != A.pqtz(grid):
                return False
        return True
    except (OSError, ValueError, struct.error):
        return False


def cueless(data, p):
    """An analysis file without its cue lists (and, a DAT, its beat grid): what a cue written since leaves alone."""
    head, ps = parts(data)
    out = joined(head, [(n, x) for n, x in ps if n not in CUES])
    return swap(out, b"PQTZ") if p == "DAT" else out


def cues_set(usb, anlz, mine):
    """Have cues been set in a song's analysis on the USB (anlz) since The Crate put it there: its cue lists unlike
    those of mine (The Crate's analysis of the song on the Mac)?"""
    for p in PARTS:
        try:
            with open(usb + anlz[:-3] + p, "rb") as f, open(mine[:-3] + p, "rb") as g:
                if [x for n, x in parts(f.read())[1] if n in CUES] != [x for n, x in parts(g.read())[1] if n in CUES]:
                    return True
        except (OSError, ValueError, struct.error):
            pass
    return False


def swap(data, four, part=b""):
    """An analysis file's bytes with its part named four replaced by part (or, with none, taken out)."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    i = struct.unpack(">I", data[4:8])[0]
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        if data[i:i + 4] == four:
            out = data[:i] + part + data[i + size:]
            return out[:8] + struct.pack(">I", len(out)) + out[12:]
        i += size
    return data


CUES = (b"PCOB", b"PCO2", b"PCPT", b"PCP2")  # an analysis file's cue lists (hot cues, memory cues, loops: cues.py
# keeps them in step), and a cue rekordbox left outside its list
COPIED = "dj-rekordbox-copied.json"  # rekordbox's analyses as The Crate copied them onto USBs (newer())


def parts(data):
    """An analysis file as (its header, [(name, bytes) for each part])."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    head, out = struct.unpack(">I", data[4:8])[0], []
    i = head
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        out.append((data[i:i + 4], data[i:i + size]))
        i += size
    return data[:head], out


def joined(head, ps):
    out = head + b"".join(p for _, p in ps)
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def bare(data):
    """An analysis file without its cue lists or its track's place: the analysis itself (beat grid, waveforms,
    phrases), the same on the Mac and on any USB it was copied to, whatever cues were set since."""
    head, ps = parts(data)
    return joined(head, [(n, p) for n, p in ps if n not in CUES and n != b"PPTH"])


def usb_cues(data, p, old, alone=False):
    """data (part p of rekordbox's analysis from the Mac) with the cues of the USB's copy (old: its first file, in
    full): that file's own lists, and a file the USB's copy lacks made from the cues its other files hold, so no
    list from the Mac's side wins over them (cues.anlz_read). alone: the song will have no .EXT (cues.anlz_apply)."""
    import cues
    if os.path.isfile(old[:-3] + p):
        with open(old[:-3] + p, "rb") as f:
            there = f.read()
        if p not in ("DAT", "EXT") or cues.anlz_ok(there):
            return with_cues(data, there)
    if p not in ("DAT", "EXT"):
        return data
    have = {}  # (a broken file's lists aren't copied as they are: made afresh from the cues it holds, cues.anlz_ok)
    for q in ("DAT", "EXT"):
        if os.path.isfile(old[:-3] + q):
            with open(old[:-3] + q, "rb") as f:
                have.update(cues.anlz_cues(f.read()))
    return cues.anlz_apply(data, have, p == "EXT", alone)


def with_cues(new, old):
    """new (rekordbox's newer analysis) with old's cue lists in place of its own: the cues on the USB stay."""
    head, ps = parts(new)
    keep = [p for n, p in parts(old)[1] if n in CUES]
    at = next((i for i, (n, _) in enumerate(ps) if n in CUES), len(ps))
    ps = [(n, p) for n, p in ps if n not in CUES]
    at = min(at, len(ps))
    return joined(head, ps[:at] + [(b"", p) for p in keep] + ps[at:])


def print_files(dat, seen=None):
    """One fingerprint of a track's analysis files (all of them, cues and place aside), None when there are none or
    one can't be read. seen: {file: [sizes and times, fingerprint]}, so unchanged files aren't read again."""
    stat = []
    for p in PARTS:
        try:
            st = os.stat(dat[:-3] + p)
            stat.append([p, st.st_size, st.st_mtime_ns])
        except OSError:
            pass
    if not stat or stat[0][0] != "DAT":
        return None
    if seen is not None and (seen.get(dat) or [None])[0] == stat:
        return seen[dat][1]
    h = hashlib.sha1()
    try:
        for p, _, _ in stat:
            with open(dat[:-3] + p, "rb") as f:
                h.update(p.encode() + bare(f.read()))
    except (OSError, ValueError, struct.error):
        return None
    if seen is not None:
        seen[dat] = [stat, h.hexdigest()]
    return h.hexdigest()


def copies(job):
    """({a USB track's analysis file: the fingerprint of rekordbox's analysis as The Crate last copied it there},
    {file: [stat, fingerprint]}). Only the last copy counts: a deck that puts an older grid back has changed it."""
    try:
        with open(os.path.join(job["dir"], COPIED)) as f:
            d = json.load(f)
        made = d.get("copied") or {}
        return (dict(made) if isinstance(made, dict) else {}), dict(d.get("seen") or {})
    except (KeyError, TypeError, OSError, ValueError, AttributeError):
        return {}, {}


def keep_copies(job, made, seen, was):
    seen = {f: v for f, v in seen.items() if os.path.isfile(f) or not os.path.isdir(os.path.dirname(f))}
    if job.get("dir") and [made, seen] != was:
        file = os.path.join(job["dir"], COPIED)
        with open(file + ".tmp", "w") as f:
            json.dump({"copied": made, "seen": seen}, f)
        os.replace(file + ".tmp", file)


def newer(usb, songs, own, at, known, made, seen):
    """The songs whose analysis rekordbox on this Mac has changed (a beat grid you fixed) since The Crate copied it
    onto this USB, where the USB's copy is still what The Crate put there (cues aside): no deck has re-analysed it or
    moved its grid. A copy that matches the Mac is noted as The Crate's (made), so a later fix on the Mac follows."""
    out = []
    for s in songs:
        o, k = own.get(at[s["rel"]]), known.get(s["rel"]) or {}
        if not o or not o["anlz"].startswith("/PIONEER/USBANLZ/") or not k.get("anlz") or k.get("ours"):
            continue
        there, mine = print_files(usb + o["anlz"], seen), print_files(k["anlz"], seen)
        if not there or not mine:
            continue
        if there == mine:
            made[usb + o["anlz"]] = there
        elif made.get(usb + o["anlz"]) == there and all(os.path.isfile(k["anlz"][:-3] + p) for p in PARTS
                                   if os.path.isfile(usb + o["anlz"][:-3] + p)):
            out.append(s)
    return out


def place_of(dat):
    """The track's place written in its analysis file (PPTH), as the USB's library names it; "" when unreadable."""
    try:
        with open(dat, "rb") as f:
            d = f.read(4096)
        i = struct.unpack(">I", d[4:8])[0]
        while i + 16 <= len(d):
            head, size = struct.unpack(">II", d[i + 4:i + 12])
            if d[i:i + 4] == b"PPTH":
                n = struct.unpack(">I", d[i + 12:i + 16])[0]
                return nfc(d[i + head:i + head + n].decode("utf-16-be").rstrip("\0"))
            if size < 12:
                break
            i += size
    except (OSError, ValueError, struct.error, UnicodeDecodeError):
        pass
    return ""


def edited(job, mac):
    """The songs whose analysis on the USB rekordbox itself changed there (a beat grid you moved in rekordbox, the
    USB under Devices): {song: its analysis file there}. Not one The Crate put there (its own, its beat grid as it
    wrote it; or rekordbox's as last copied from this Mac, dj-rekordbox-copied.json), nor one older than this Mac's
    (mac: rekordbox's here, its own later fix follows onto the USB: newer()). Engine DJ goes by these (tempo.settle).
    Reads only, and not the USB's library (rekordbox may have it open): each track's place is in its own file."""
    usb = (job.get("usb") or "").rstrip("/")
    root = usb + "/PIONEER/USBANLZ"
    if not usb or not os.path.isdir(root):
        return {}
    music = place.web(usb)
    want = {device(s.get("at") or s["rel"], music): s["rel"] for s in job["songs"]}
    own = {s["rel"]: s.get("grid_anlz") for s in job["songs"]}
    made, seen = copies(job)
    mk, out = marks(job), {}
    for dat in sorted(glob.glob(root + "/*/*/ANLZ*.DAT")):  # (a folder shared by songs: ANLZ0001.DAT and on, free())
        rel = want.get(place_of(dat))
        if not rel or rel in out:
            continue
        m = (mac.get(rel) or {}).get("anlz") or ""
        try:
            if m and os.path.getmtime(dat) <= os.path.getmtime(m):
                continue
            with open(dat, "rb") as f:
                d = f.read()
            said = grid_noted(usb, dat[len(usb):], d, mk)
            if mark(d, "DAT") in mk and (said or (said is None and not own.get(rel))):
                continue  # (The Crate's own analysis, as it wrote it; from before grid notes, its grid checked below)
            if own.get(rel) and ours(usb, dat[len(usb):], own[rel], place_of(dat), made=mk):
                continue  # (and with cues written since: smart cues, a cue set on a deck)
        except (OSError, ValueError, struct.error):
            continue
        there = print_files(dat, seen)
        if there and there != made.get(dat) and there != (print_files(m, seen) if m else None):
            out[rel] = dat
    return out


def carry(usb, anlz, dat, path):
    """rekordbox's newer analysis (dat, on the Mac) onto the USB's copy of a track's (anlz), keeping the cue lists
    the USB's copy holds. Each file is written beside its place first and put in place once all are. Returns the
    files that weren't there before (taken off again if the library change fails: put_back)."""
    new, added = [], []
    try:
        for p in PARTS:
            if not os.path.isfile(dat[:-3] + p):
                continue
            to = usb + anlz[:-3] + p
            with open(dat[:-3] + p, "rb") as f:
                data = repath(f.read(), path)
            if not os.path.isfile(to):
                added.append(to)
            data = usb_cues(data, p, usb + anlz, not os.path.isfile(dat[:-3] + "EXT")
                            and not os.path.isfile(usb + anlz[:-3] + "EXT"))
            new.append((to + ".new", to))
            with open(new[-1][0], "wb") as f:
                f.write(data)
        for tmp, final in new:
            os.replace(tmp, final)
        return added
    except Exception:
        clear([t for t, _ in new if os.path.isfile(t)])
        raise


SETTLE = 60  # (seconds: while rekordbox is open, an analysis file it changed since then is left for the next run)


def mend_now(job, is_open=running):
    """Only the mend (mend()), for the page's minute-by-minute watch while rekordbox is open and the USB plugged in:
    a cue changed in rekordbox on the USB never leaves that song blank on a deck. The library is only read."""
    from sqlalchemy import text
    usb = job["usb"].rstrip("/")
    db_file = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    if not os.path.isfile(db_file):
        return ""
    lib = opened(db_file)
    try:
        run = lambda sql, **p: lib.session.execute(text(sql), p)
        pre = tuple("/" + m + "/" for m in [place.web(usb)] + place.others(usb))
        own = {nfc(p): {"anlz": a or ""} for p, a in run("SELECT path, analysisDataFilePath FROM content")
               if p and nfc(p).startswith(pre)}
        return mend(job, run, own, is_open)
    finally:
        lib.close()


def genres_there(job):
    """The genre rekordbox on the USB shows for each Crate song now: {rel: genre}, read only (dj.seen, so a genre
    typed there becomes his pick, as one typed on the Mac or in Engine DJ does). None without that library."""
    from sqlalchemy import text
    usb = job["usb"].rstrip("/")
    db_file = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    if not os.path.isfile(db_file):
        return None
    lib = opened(db_file)
    try:
        music = place.web(usb)
        have = {nfc(p): g or "" for p, g in lib.session.execute(text(
            "SELECT c.path, g.name FROM content c LEFT JOIN genre g ON g.genre_id = c.genre_id")) if p}
        out = {}
        for s in job["songs"]:
            at = device(s.get("at") or s["rel"], music)
            if at in have:
                out[s["rel"]] = have[at]
        return out
    finally:
        lib.close()


def from_older(app, usb, created, lists, path):
    """What he changed in The Crate's lists in the USB's older library alone (export.pdb: an older rekordbox, a
    deck) since The Crate last left both the same, taken over into the newer one: a list's order, songs in or out, a
    list new there or deleted there. (`lists` with that in it, the older library's lists as read here), or (`lists`,
    None) when there is nothing to take over or it can't all be (a song the newer library hasn't): older() then
    says so and leaves that file as it is. lists: [(name, [content ids])] in the newer one; path: {content id: its
    path}."""
    import rekordbox_pdb
    left = ledger.one(app, ledger.find(app, f"pdb@{usbcopy.ident(place.folder(usb))}@{created}",
                                       f"pdb@{os.path.basename(usb)}@{created}")).get("lists")
    try:
        with open(os.path.join(usb, "PIONEER", "rekordbox", "export.pdb"), "rb") as f:
            there = rekordbox_pdb.lists(f.read(), FOLDER) if left else None
    except (OSError, rekordbox_pdb.Bad):
        there = None
    if not there or [[n, ps] for n, ps in there] == left:
        return lists, None
    full = {rekordbox_pdb.clip(n): n for n, _ in lists}
    was = {n: [nfc(p) for p in ps] for n, ps in left}
    now = {n: [nfc(p) for p in ps] for n, ps in there}
    here = {rekordbox_pdb.clip(n): [path.get(i, "") for i in ids] for n, ids in lists}
    row = {p: i for i, p in path.items()}
    if len(now) != len(there) or len(here) != len(lists) or any(
            p not in row for n, ps in now.items() for p in set(ps) - set(was.get(n, []))):
        return lists, None
    out = {}
    for n, ps in here.items():
        if n in now:
            out[n] = ledger.carry(was[n], now[n], ps) if n in was else ledger.carry(ps, now[n], ps)
        elif n not in was or ps != was[n]:  # (deleted there: gone here too, but never one changed here since)
            out[n] = ps
    out.update({n: ps for n, ps in now.items() if n not in here and n not in was})
    names = ledger.carry(list(was), list(now), list(here))
    names = [n for n in names if n in out] + [n for n in out if n not in names]
    return [(full.get(n, n), [row[p] for p in out[n] if p in row]) for n in names], [[n, list(ps)] for n, ps in there]


def orders_there(job):
    """The order of each playlist of The Crate's folder in the USB's library now (listorder.read), read only. None
    without that library."""
    from sqlalchemy import text
    import listorder
    usb = job["usb"].rstrip("/")
    db_file = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    if not os.path.isfile(db_file):
        return None
    lib = opened(db_file)
    try:
        run = lambda sql, **p: lib.session.execute(text(sql), p).fetchall()
        music, folder = place.web(usb), place.folder(usb)
        path = {str(i): nfc(p) for i, p in run("SELECT content_id, path FROM content") if p}
        have = {p: i for i, p in path.items()}
        rel_of = {have[at]: s["rel"] for s in job["songs"] for at in [device(s.get("at") or s["rel"], music)]
                  if at in have}
        created = (run("SELECT createdDate FROM property") or [[""]])[0][0] or ""
        rec = ledger.one(job["dir"], ledger.find(job["dir"], f"rbusb@{usbcopy.ident(folder)}@{created}",
                                                 f"rbusb@{os.path.basename(usb)}@{created}"))
        top = run("SELECT playlist_id FROM playlist WHERE name = :n AND attribute = 1 AND playlist_id_parent = 0",
                  n=FOLDER)
        current = [(nfc(n), [str(r[0]) for r in run("SELECT content_id FROM playlist_content WHERE playlist_id = :p "
                                                    "ORDER BY sequenceNo", p=i)])
                   for i, n in run("SELECT playlist_id, name FROM playlist WHERE playlist_id_parent = :t "
                                   "ORDER BY sequenceNo", t=top[0][0])] if top else []
        when = max(os.path.getmtime(f) for f in (db_file, db_file + "-wal") if os.path.isfile(f))
        # (a list he changed in the older library beside it alone: read as it will stand in both)
        both, took = from_older(job["dir"], usb, created, current, path)
        old = os.path.getmtime(os.path.join(os.path.dirname(db_file), "export.pdb")) if took else 0
        had = dict(current)  # (neither keeps a time per list: the file's)
        return listorder.read(rec, both, rel_of, {n: when if had.get(n) == ks else old for n, ks in both})
    finally:
        lib.close()


def waits(job, n, part="usb"):
    """How many songs wait on this USB's library for rekordbox to close (waiting.py: the notice and the page's banner)."""
    if job.get("dir"):
        import waiting
        waiting.put(job["dir"], part, n)


def mend(job, run, own, is_open=running):
    """The Crate's songs whose analysis files on the USB are broken (cues.anlz_ok: rekordbox 7.3 leaves a .DAT so
    when a cue is changed on a song on the USB, and then shows it with no waveform and no cues) made whole, cues
    kept, backed up first. Also while rekordbox is open: it holds only the library files open on the USB (lsof:
    exportLibrary.db, export.pdb, exportSyncCore.db), never an analysis file, which it reads when a song is shown
    and rewrites whole when a cue changes; each mended file is written beside its place and swapped in, so it reads
    the old file or the new, and while it's open a file changed in the last minute is left for the next run (it may
    still be writing it). Songs outside The Crate's folder are only counted. Files found whole are remembered by
    size and time (dj-anlz-ok2.json; whole and not blank), so a run reads only what changed. What was said, "" when all were whole."""
    import cues
    usb = job["usb"].rstrip("/")
    keep = os.path.join(job.get("dir") or job["backups"], "dj-anlz-ok2.json")  # (before: dj-anlz-ok.json, files
    # with memory cues laid out the old way remembered as whole, cues.anlz_old; dj-anlz-whole.json, blank files too)
    for gone in ("dj-anlz-ok.json", "dj-anlz-whole.json"):  # (the old lists: never read again)
        try:
            os.remove(os.path.join(os.path.dirname(keep), gone))
        except OSError:
            pass
    try:
        with open(keep) as f:
            whole = json.load(f)
    except (OSError, ValueError):
        whole = {}
    was, said = json.dumps(whole, sort_keys=True), []
    mine = sorted({o["anlz"] for o in own.values() if o["anlz"]})
    later = job.setdefault("later", [])  # (songs left for the next run: changed too lately to be sure of)
    aged = set()  # (songs whose file was broken long before this mend: rekordbox may show them so: waiting.swapped)
    n, failed = cues.anlz_mend(usb, mine, job["backups"], whole, SETTLE if is_open() else 0, later, aged)
    if n:
        said.append(f"{n} song{'s’' if n != 1 else '’s'} analysis mended (waveform and cues show again)")
    # songs outside The Crate's folder: only a file rekordbox left broken is touched, mended the same way (every part
    # but the cue lists kept byte for byte, the cues it holds kept); one that can't be is copied from rekordbox on
    # this Mac once it's closed (from_mac), the USB's cues put on it
    song = {a: p for p, a in run("SELECT path, analysisDataFilePath FROM content") if a and p}
    song.update({o["anlz"]: p for p, o in own.items() if o["anlz"]})  # (a file he moved by hand: its row's new place)
    theirs = sorted(set(song) - set(mine))
    m, bad = cues.anlz_mend(usb, theirs, job["backups"], whole, SETTLE if is_open() else 0, later, aged)
    if bad and not is_open():
        k, bad = from_mac(usb, bad, song, job["backups"], whole, job.get("mac_db"))
        m += k
    if m:
        said.append(f"{m} song{'s’' if m != 1 else '’s'} analysis outside The Crate's folder mended (waveform and "
                    f"cues show again)")
    if aged and is_open():  # (rekordbox keeps showing what it read before until it's restarted: waiting.swapped; a
        # file it broke itself a minute ago it shows right, so that one isn't counted)
        try:
            import waiting
            waiting.swapped(job.get("dir"), len(aged))
        except Exception:  # (only the notice and the banner: never stops the mend)
            pass
    # any song on the USB whose analysis is missing a part, or has one that is blank (no waveform drawn) or still
    # broken, where rekordbox on this Mac has a good analysis of the same file: the Mac's put in, the USB's cues on it
    shut = not is_open()
    if shut:
        held = {f[len(usb):-3] + "DAT" for f in bad}  # (said above already)
        lack = {a: p for a, p in cues.anlz_lacking(usb, sorted(song), whole).items() if a not in held}
        k, _ = from_mac(usb, lack, song, job["backups"], whole, job.get("mac_db"))
        if k:
            said.append(f"{k} song{'s’' if k != 1 else '’s'} missing or blank analysis put in from rekordbox on this "
                        f"Mac (waveform and cues show)")
        failed = [f for f in failed if broken_of(usb, {f[len(usb):-3] + "DAT": {f[-3:]}})]  # (put right just now:
        # not said as broken)
    if failed:  # (The Crate's own the mend couldn't make whole: from the Mac once rekordbox is closed, as below)
        said.append(f"{len(failed)} analysis file{'s' * (len(failed) != 1)} on the USB broken: put right from "
                    f"rekordbox on this Mac once it's closed" if not shut else
                    f"PROBLEM: {len(failed)} analysis file{'s' * (len(failed) != 1)} on the USB broken and not "
                    f"mended ({os.path.relpath(failed[0], usb)}): the deck analyses that song itself")
    if bad:
        said.append(f"{len(bad)} analysis file{'s' * (len(bad) != 1)} outside The Crate's folder broken"
                    + (": put right from rekordbox on this Mac once it's closed" if is_open() else
                       f" and not on this Mac to copy ({os.path.relpath(bad[0], usb)}): the deck analyses that song "
                       f"itself"))
    if json.dumps(whole, sort_keys=True) != was:
        with open(keep + ".tmp", "w") as f:
            json.dump(whole, f)
        os.replace(keep + ".tmp", keep)
    return "; ".join(said)


HOT_EXT = {"hot:" + k for k in "DEFGH"}  # (rekordbox 7 keeps hot cues D to H in the .EXT alone)


def from_mac(usb, want, song, backups, whole=None, mac_db=None):
    """A USB song's analysis parts that are missing, broken or blank (want: {first file: {"DAT", "EXT", "2EX"}}, a
    list of broken files also taken) replaced by the same song's analysis in rekordbox on this Mac (same file name
    and size; its own files whole and not blank), its place set to the USB's song (repath) and the cues the USB's
    files hold put on (a cue set there wins and is never lost), backed up first, each written beside its place,
    swapped in and read back. Only while rekordbox's library on this Mac isn't being written (rekordbox closed), or
    for one song asked for by hand. Returns (songs put right, [files still broken])."""
    import cues
    if not isinstance(want, dict):
        parts = {}
        for f in want:
            parts.setdefault(f[len(usb):-3] + "DAT", set()).add(f[-3:])
        want = parts
    if not want:
        return 0, []
    try:
        db = cues.mac_open(mac_db)
    except Exception:
        return 0, broken_of(usb, want)
    try:
        from sqlalchemy import text
        share = os.path.join(os.path.dirname(cues.mac_file(db, mac_db)), "share")
        rows = {}
        for path, a in db.session.execute(text("SELECT FolderPath, AnalysisDataPath FROM djmdContent "
                                               "WHERE rb_local_deleted = 0")):
            if path and a and path.startswith("/"):
                rows.setdefault(nfc(os.path.basename(path)).casefold(), []).append((path, share + a))
    except Exception:  # (the Mac's library unreadable now: left as it is, tried again next run)
        return 0, broken_of(usb, want)
    finally:
        db.session.close()
    n, left = 0, []
    for a in sorted(want):
        parts = {usb + a[:-3] + x: x for x in sorted(want[a])}
        bad = broken_of(usb, {a: want[a]})
        try:
            size = os.path.getsize(usb + song[a])
            mac = [m for p, m in rows.get(nfc(os.path.basename(song[a])).casefold(), [])
                   if os.path.isfile(p) and os.path.getsize(p) == size]
        except (OSError, KeyError):
            mac = []
        here = {}
        for x in ("DAT", "EXT"):
            try:
                with open(usb + a[:-3] + x, "rb") as fh:
                    here[x] = fh.read()
            except OSError:
                pass
        # The USB's cues as the mend reads them: every file's, a broken .EXT's too (a whole .DAT holds only hot cues
        # A to C); failing that, its whole files' alone; none readable: the Mac's own cues stand.
        have = None
        for keep in (bool, cues.anlz_whole):
            got = {"." + x: d for x, d in here.items() if keep(d)}
            try:
                have = cues.anlz_merged(got) if got else None
                break
            except Exception:
                pass
        cut = "EXT" in here and cues.anlz_cut(here["EXT"])
        new = {}
        for src in mac:
            new = {}
            use = have
            if have is not None and cut:  # (the USB's .EXT cut off: hot cues D to H it held may be past the cut, so
                try:                      # the Mac's for the slots the USB lost stay; A to C and memory are the USB's)
                    theirs = {}
                    for x in ("DAT", "EXT"):
                        with open(src[:-3] + x, "rb") as fh:
                            theirs["." + x] = fh.read()
                    use = dict({k: c for k, c in cues.anlz_merged(theirs).items() if k in HOT_EXT}, **have)
                except Exception:
                    use = have
            for f, x in parts.items():
                try:
                    with open(src[:-3] + x, "rb") as fh:
                        d = fh.read()
                    if not cues.anlz_ok(d) or cues.anlz_blank(d, x):
                        break
                    d = repath(d, song[a])
                    if x == "EXT" and "DAT" not in want[a] and part(d, b"PQT2"):
                        d = swap(d, b"PQT2")  # (the USB's .DAT and its grid stay: no second grid that disagrees)
                    if have is not None and x != "2EX":
                        d = cues.anlz_apply(d, use, x == "EXT", "EXT" not in parts.values()
                                            and not os.path.isfile(usb + a[:-3] + "EXT"))
                except Exception:
                    break
                if not cues.anlz_ok(d) or cues.anlz_blank(d, x):
                    break
                new[f] = d
            if len(new) == len(parts):
                break
        if len(new) == len(parts) and have is not None:  # (every cue the USB held still there, read back)
            after = {"." + x: d for x, d in here.items()}
            after.update({"." + parts[f]: d for f, d in new.items() if parts[f] != "2EX"})
            try:
                back = cues.anlz_merged(after)
                if any(k not in back or back[k].get("ms") != c.get("ms") for k, c in have.items()):
                    new = {}
            except Exception:
                new = {}
        if len(new) != len(parts):
            left += bad
            continue
        old = [f for f in new if os.path.isfile(f)]
        saved, added = "", []
        try:
            if old:
                saved = cues.anlz_backup(usb, old, backups, "mac")
            for f, d in new.items():
                if f not in old:
                    added.append(f)
                os.makedirs(os.path.dirname(f), exist_ok=True)
                with open(f + ".crate-tmp", "wb") as fh:
                    fh.write(d)
                os.replace(f + ".crate-tmp", f)
                with open(f, "rb") as fh:  # (read back: what is there is what was meant)
                    if fh.read() != d:
                        raise OSError(f)
        except OSError:  # (the USB full or pulled out: the song's files as they were, all three or none)
            for f in new:
                try:
                    os.remove(f + ".crate-tmp")
                except OSError:
                    pass
            try:
                put_back(usb, saved, added)
            except OSError:
                pass
            left += bad
            continue
        if whole is not None:
            for f in new:
                st = os.stat(f)
                whole[f] = [st.st_size, st.st_mtime_ns]
        n += 1
    return n, left


def broken_of(usb, want):
    """The files of want ({first: {parts}}) that are there and not whole: what is said as broken when not put right."""
    import cues
    out = []
    for a, parts in want.items():
        for x in sorted(parts):
            f = usb + a[:-3] + x
            try:
                with open(f, "rb") as fh:
                    if not cues.anlz_ok(fh.read()):
                        out.append(f)
            except OSError:
                pass
    return out


def put_back(usb, saved, added=()):
    """The analysis files copied aside before a change (cues.anlz_backup), back where they were; added (files the
    change made that weren't there before) taken off."""
    clear(list(added))
    for d, _, files in os.walk(saved) if saved else ():
        for f in files:
            shutil.copy2(os.path.join(d, f), os.path.join(usb, os.path.relpath(os.path.join(d, f), saved)))


def regrid(data, grid):
    """The Crate's analysis file with the beat grid the song goes by now (tempo.fold: your tap, or its genre)."""
    import anlz
    return swap(data, b"PQTZ", anlz.pqtz(grid))


def fresh(db_file, name, master_id):
    """A new, empty library on a USB that has none, laid out as rekordbox 7 makes one."""
    from sqlalchemy import text
    os.makedirs(os.path.dirname(db_file), exist_ok=True)
    open(db_file, "xb").close()
    try:
        lib = opened(db_file)
        try:
            run = lambda sql, rows=None: lib.session.execute(text(sql), rows or {})
            run("PRAGMA journal_mode=WAL")
            for sql in SCHEMA:
                run(sql)
            run("INSERT INTO color VALUES (:i, :n)", [{"i": i, "n": n} for i, n in enumerate(COLORS, 1)])
            run("INSERT INTO menuItem VALUES (:i, :k, :n)",
                [{"i": i, "k": k, "n": "￺" + n + "￻"} for i, k, n in MENU])
            run("INSERT INTO category VALUES (:a, :b, :c, :d)", [dict(zip("abcd", r)) for r in CATEGORY])
            run("INSERT INTO sort VALUES (:a, :b, :c, :d, :e)", [dict(zip("abcde", r)) for r in SORT])
            run("INSERT INTO property VALUES (:n, '1000', 0, :d, 0, :m)",
                {"n": name, "d": time.strftime("%Y-%m-%d"), "m": master_id})
            lib.session.commit()
        finally:
            lib.close()
    except Exception:
        for x in ("", "-wal", "-shm"):  # nothing half-made is left behind
            if os.path.isfile(db_file + x):
                os.remove(db_file + x)
        raise


def backup(db_file, folder, name):
    """The USB's library as it is now, copied to the Mac (the last 20 kept). Where the copy is."""
    os.makedirs(folder, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    out = os.path.join(folder, f"rekordbox-usb-{safe}-{stamp}.db")
    while os.path.exists(out):
        n += 1
        out = os.path.join(folder, f"rekordbox-usb-{safe}-{stamp}-{n}.db")
    for x in ("", "-wal", "-shm"):
        if os.path.isfile(db_file + x):
            shutil.copy2(db_file + x, out + x)
    if not os.path.isfile(out):  # (nothing has been changed yet: the write stops here)
        raise RuntimeError("the USB's rekordbox library couldn't be copied to the Mac first, so it wasn't changed")
    pruned(folder, out, f"rekordbox-usb-{safe}", ".db", ("", "-wal", "-shm"))
    return out


def pruned(folder, out, stem, ext, parts=("",)):
    """This stick's copies beyond the last 20 removed, oldest first by when each copy was made; `out`, the copy
    just made, never. copy2 keeps the library's own time, so a stick whose library last changed long ago would
    have its fresh copy counted oldest: each copy is stamped with the time it was made instead."""
    now = time.time()
    for x in parts:
        if os.path.isfile(out + x):
            os.utime(out + x, (now, now))
    like = re.compile(re.escape(stem) + r"-\d{8}-\d{6}(-\d+)?" + re.escape(ext) + "$")
    mine = sorted((f for f in os.listdir(folder) if like.match(f) and os.path.join(folder, f) != out),
                  key=lambda f: os.path.getmtime(os.path.join(folder, f)))
    for old in mine[:-19]:
        for x in parts:
            try:
                os.remove(os.path.join(folder, old + x))
            except OSError:
                pass


def restore(saved, db_file):
    """The USB's library put back from the copy `backup` made. Without that copy nothing is touched: the library
    is never removed for want of a backup."""
    if not saved or not os.path.isfile(saved):
        raise RuntimeError(f"the copy of the USB's rekordbox library ({saved or 'none'}) is missing, so the library "
                           "on the USB was left as it is")
    for x in ("", "-wal", "-shm"):
        if os.path.isfile(saved + x):
            shutil.copy2(saved + x, db_file + x)
        elif os.path.isfile(db_file + x):
            os.remove(db_file + x)


def repath(data, path):
    """One analysis file's bytes with its track's place changed, and everything else byte for byte as it was: the
    beat grid, the waveforms, the cue points. (Done by hand: pyrekordbox can't write back a file that holds cue
    points.) The place sits in the file's PPTH part, as UTF-16 with a closing zero."""
    if data[:4] != b"PMAI":
        raise ValueError("not an analysis file")
    i = struct.unpack(">I", data[4:8])[0]
    while i + 12 <= len(data):
        size = struct.unpack(">I", data[i + 8:i + 12])[0]
        if size < 12:
            break
        if data[i:i + 4] == b"PPTH":
            p = path.encode("utf-16-be") + b"\0\0"
            out = data[:i] + b"PPTH" + struct.pack(">III", 16, 16 + len(p), len(p)) + p + data[i + size:]
            return out[:8] + struct.pack(">I", len(out)) + out[12:]
        i += size
    raise ValueError("an analysis file with no track in it")


def spot(path):
    """The folder rekordbox keeps a track's analysis in on a USB, worked out from the track's place there. The
    CDJ-3000 works it out the same way and looks there without asking the library. (Checked against the 2,813 rows
    of a library rekordbox 7 exported: all of them.)"""
    h, raw = 0, path.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        c = raw[i] | raw[i + 1] << 8
        h = (((h * 0x5BC9 + c) & 0xFFFFFFFF) * 0x93B5 + c) & 0xFFFFFFFF
    h %= 200003
    p = sum((h >> bit & 1) << n for n, bit in enumerate((0, 2, 6, 7, 9, 13, 16)))
    return f"/PIONEER/USBANLZ/P{p:03X}/{h:08X}"


def free(usb, path):
    """The first analysis name not taken in that folder (two tracks can land in one: rekordbox numbers them)."""
    base, n = spot(path), 0
    while any(os.path.exists(f"{usb}{base}/ANLZ{n:04d}.{part}") for part in PARTS):
        n += 1
    return f"{base}/ANLZ{n:04d}.DAT"


def clear(files):
    """Files of The Crate's taken off the USB, and a folder with them once nothing else is in it."""
    for f in files:
        try:
            os.remove(f)
        except OSError:
            pass
    for d in {os.path.dirname(f) for f in files}:
        try:
            os.rmdir(d)
        except OSError:
            pass


def analysis(usb, dat, path, grid=None, to=None, made=None, cues=None):
    """rekordbox's analysis of one track (beat grid, waveform, cues), copied from the Mac onto the USB and addressed
    to the track's place there. Where its first file is, as the library names it; "" when it couldn't be made.
    grid: The Crate's beat grid for its own analysis, put in as the song goes by it now (regrid). to: the files to
    write over (the song's own, in rekordbox's folder for it), else the first free name there. Each file is written
    whole beside its place first, and only put in place once all are: a failure leaves what was there. made: the
    fingerprints of The Crate's own files, added to. cues: the song's analysis already on the USB, whose cue lists
    go in (with_cues)."""
    rel, new = to or free(usb, path), []
    try:
        os.makedirs(os.path.dirname(usb + rel), exist_ok=True)
        for p in PARTS:
            if os.path.isfile(dat[:-3] + p):
                with open(dat[:-3] + p, "rb") as f:
                    data = repath(f.read(), path)
                if grid and p == "DAT":
                    data = regrid(data, grid)
                if cues:
                    data = usb_cues(data, p, usb + cues, not os.path.isfile(dat[:-3] + "EXT")
                                    and not os.path.isfile(usb + rel[:-3] + "EXT"))
                new.append((usb + rel[:-3] + p + ".new", usb + rel[:-3] + p, mark(data, p)))
                with open(new[-1][0], "wb") as f:
                    f.write(data)
                if p == "DAT":
                    new.append((None, None, grid_mark(usb, rel, data)))
        if not new:
            raise ValueError("no analysis there")
        for tmp, final, m in new:
            if tmp:
                os.replace(tmp, final)
            if grid and made is not None:
                keep_grid(made, m) if m.startswith(GRID) else made.add(m)
        return rel
    except Exception:  # an analysis file this can't read: the track goes on without, and the deck draws its own
        clear([t for t, _, _ in new if t] + ([] if to else [f for _, f, _ in new if f and os.path.isfile(f)]))
        return ""


def resited(usb, anlz, path):
    """A track's analysis on the USB copied to the folder rekordbox would keep it in (spot()). Where it is now and
    the files made; ("", []) when it couldn't be done. The old files go once the library is safely written."""
    to, made = free(usb, path), []
    try:
        os.makedirs(os.path.dirname(usb + to), exist_ok=True)
        for part in PARTS:
            if os.path.isfile(usb + anlz[:-3] + part):
                made.append(usb + to[:-3] + part)
                shutil.copyfile(usb + anlz[:-3] + part, made[-1])
        return to, made
    except OSError:
        clear(made)
        return "", []


def readdress(usb, dat, path, made=None):
    """A track that moved on the USB: its analysis files there are told the new place. made: The Crate's marks,
    where a file that was its own stays its own."""
    for part in PARTS:
        p = usb + dat[:-3] + part
        try:
            with open(p, "rb") as f:
                was = f.read()
            data = repath(was, path)
            with open(p, "wb") as f:
                f.write(data)
            if made is not None and mark(was, part) in made:
                made.add(mark(data, part))
        except (OSError, ValueError, struct.error):
            pass


def resited_marks(usb, anlz, to, made, copied):
    """The Crate's notes for a track's analysis copied from anlz to to on the USB (resited): its beat grid there,
    and rekordbox's analysis as copied from this Mac, go along."""
    was, now = grid_key(usb, anlz), grid_key(usb, to)
    made.update([now + x[len(was):] for x in made if x.startswith(was)])  # (even one a deck has moved since)
    if usb + anlz in copied:
        copied[usb + to] = copied[usb + anlz]


def pictures(src, s, known, tmp):
    """A track's cover in the two sizes the decks show (80 and 240 across), as (small file, medium file): the ones
    rekordbox on this Mac made, else made here from the picture the file carries. None when it has no cover."""
    a = known.get("art")
    if a:
        return a[:-4] + "_s.jpg", a[:-4] + "_m.jpg"
    from rekordbox import art
    data = art(os.path.join(src, s["rel"]))
    if not data:
        return None
    raw = os.path.join(tmp, f"in{len(os.listdir(tmp))}" + (".png" if data[:4] == b"\x89PNG" else ".jpg"))
    with open(raw, "wb") as f:
        f.write(data)
    out = raw + "_s.jpg", raw + "_m.jpg"
    for file, n in zip(out, ("80", "240")):
        r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-z", n, n, raw, "--out", file], capture_output=True)
        if r.returncode or not os.path.isfile(file) or not os.path.getsize(file):
            return None
    return out


def note(job, name, rels, analysed):
    """What the USB's library holds now, kept on the Mac for the club check (club.py can't open the library)."""
    file = os.path.join(job.get("dir") or "", RECORD)
    if not job.get("dir"):
        return
    now = {"usb": name, "rels": sorted(rels), "analysed": analysed}
    try:
        with open(file) as f:
            was = json.load(f)
        was.pop("at", None)
    except (OSError, ValueError, AttributeError):
        was = None
    if was != now:
        with open(file + ".tmp", "w") as f:
            json.dump({**now, "at": int(time.time())}, f)
        os.replace(file + ".tmp", file)


def gone_said(m):
    """A PROBLEM line naming songs whose file left the USB without The Crate (kept in the library), or ""."""
    if not m:
        return ""
    return (f"; PROBLEM: {len(m)} song{'' if len(m) == 1 else 's'} gone from the USB without The Crate (kept in the "
            "library and its playlists; put the file back, or delete the row in rekordbox): "
            + ", ".join(m[:5]) + (" ..." if len(m) > 5 else ""))


def _folded(*a, **k):
    """Sync history notes a merge's or a forget's own (safesync.folded): the sync's Undo leaves it as it is."""
    try:
        import safesync
    except ImportError:
        return
    safesync.folded(*a, **k)


def one(job, master=None, is_open=running):
    """The newer library (exportLibrary.db): what was said, "" when it was in step already."""
    from sqlalchemy import text
    usb, src = job["usb"].rstrip("/"), job["src"]
    name, folder, music = os.path.basename(usb), place.folder(usb), place.web(usb)
    db_file = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    songs = [s for s in job["songs"] if os.path.splitext(s["rel"])[1].lower() in KINDS]
    skipped = len(job["songs"]) - len(songs)
    on = lambda s: os.path.join(folder, s.get("at") or s["rel"])  # ("at": the folder it sits in here, layout.py)
    coming = {s["rel"] for s in songs}  # library songs, on the USB or still to come
    songs = [s for s in songs if os.path.isfile(on(s))]
    at = {s["rel"]: device(s.get("at") or s["rel"], music) for s in songs}
    known = None
    made = False
    mk = marks(job)
    mk0 = set(mk)
    cp, seen = copies(job)
    cp0 = json.loads(json.dumps([cp, seen]))
    if not os.path.isfile(db_file):
        if os.path.isfile(os.path.join(os.path.dirname(db_file), "export.pdb")):
            return OLDER
        if not songs:
            return ""
        if is_open():
            waits(job, len(songs))
            return OPEN
        known = crate(job, carried(job, mac(job, master)))
        fresh(db_file, name, max([k["db"] for k in known.values()] or [0]))
        made = True
    if known is None:
        known = crate(job, carried(job, mac(job, master)))
    lib = opened(db_file)
    run = lambda sql, **p: lib.session.execute(text(sql), p)

    def members(pid):
        return [r[0] for r in run("SELECT content_id FROM playlist_content WHERE playlist_id = :p ORDER BY sequenceNo", p=pid)]
    tmp = tempfile.mkdtemp(prefix="crate-covers-")
    try:
        cue_cols = [r[1] for r in run("PRAGMA table_info(cue)")]
        # Only The Crate's own rows: the tracks in its folder on the USB (and at a place that folder had before:
        # such a row follows its file below).
        pre = tuple("/" + m + "/" for m in [music] + place.others(usb))
        own = {nfc(p): {"id": i, "genre": g or "", "anlz": a or "", "image": im or 0, "title": t or "", "artist": ar or "",
                        "bpm": b or 0, "size": z or 0, "comment": cm or ""}
               for i, p, g, a, im, t, ar, b, z, cm in run(
            "SELECT c.content_id, c.path, g.name, c.analysisDataFilePath, c.image_id, c.title, ar.name, c.bpmx100, "
            "c.fileSize, c.djComment FROM content c "
            "LEFT JOIN genre g ON g.genre_id = c.genre_id LEFT JOIN artist ar ON ar.artist_id = c.artist_id_artist")
               if p and nfc(p).startswith(pre)}
        # A file that moved inside the folder (dj.py's "was") is the same track at a new place: its row follows.
        moved = []
        by, there = layout.rows(own, pre), lambda p: os.path.isfile(usb + p)
        # (the same place under the old folder first; a match by file name alone is for a move inside the folder)
        same = layout.same(by, own, songs, lambda s: [
            device(n, m) for n in (s.get("at") or s["rel"], s.get("was")) if n for m in place.others(usb)], there)
        for s in songs:
            old = device(s["was"], music) if s.get("was") else ""
            if at[s["rel"]] not in own and old not in own:  # filed into another folder on the USB (layout.py)
                old = same.get(s["rel"]) or layout.old(by, s, at[s["rel"]], there)
            if old not in own and at[s["rel"]] not in own:  # moved or renamed by hand: the one lost row of its size
                live = set(at.values())
                lost = [p for p, o in own.items() if p.startswith(pre) and p not in live and not there(p)
                        and o["size"] == os.path.getsize(on(s))]
                old = lost[0] if len(lost) == 1 else old
            if old in own and at[s["rel"]] not in own:
                own[at[s["rel"]]] = own.pop(old)
                moved.append((at[s["rel"]], s))
        # What needs doing, worked out before anything is touched.
        new = [s for s in songs if at[s["rel"]] not in own]
        mine = set(at.values())
        gone = [p for p in own if p not in mine and not os.path.isfile(usb + p)] if os.path.isdir(folder) else []
        # A row whose file The Crate itself took off the USB (a song you threw back) goes. One whose file left some
        # other way (moved, renamed or deleted by hand) is looked for by its size and name and follows it; one not
        # found keeps its row and its playlists, said once in the log. (job["dir"]: the app's records)
        app = job.get("dir") or os.path.dirname(os.path.abspath(job["backups"]))
        inside, found, taken, followed, missing, hold = "/" + music + "/", None, set(), [], [], set()
        import twins
        handed = twins.handed(app)
        for p in list(gone):
            rel = p[len(inside):] if p.startswith(inside) else ""
            if rel and usbcopy.took(app, folder, rel):
                keep = twins.stay(handed, rel, own[p]["size"])
                if keep in coming and keep not in at:  # one of the same song twice whose kept copy isn't here
                    gone.remove(p)  # yet: its row waits for it, so nothing you gave it is lost
                    hold.add(own[p]["id"])
                continue
            gone.remove(p)
            if rel:
                if found is None:
                    found = usbcopy.files(folder)
                    taken = {q[len(inside):] for q in own if q.startswith(inside)}
                to = usbcopy.find(found, own[p]["size"], os.path.basename(rel), taken)
                if to:
                    q = nfc(inside + to)
                    own[q] = own.pop(p)
                    taken.add(to)
                    followed.append(q)
                    hold.add(own[q]["id"])  # (its lists stay as they are until the song is seen there again)
                    continue
            hold.add(own[p]["id"])
            missing.append(rel or p)
        created = run("SELECT createdDate FROM property").scalar() or ""
        # this stick's library (usbcopy.ident(): a stick renamed in Finder is the same stick; the name it had
        # before, by the stick's name, is read once and moved over)
        key = f"rbusb@{usbcopy.ident(folder)}@{created}"
        under = ledger.find(app, key, f"rbusb@{name}@{created}")
        born = usbcopy.born(folder)  # (the names its energy marks were kept under before: energy.marks)
        was_keys = [f"rbusb@{k}@{created}" for k in (f"born:{born!r}" if born is not None else "",
                                                       usbcopy.volume(folder), name) if k]
        rec = ledger.one(app, under)
        # energy (energy.py): "Energy N" in a row's Comment, as Lexicon writes it, only where it is empty or still
        # exactly what The Crate wrote there last, and the song's own file has no comment; one you typed stays (an
        # "Energy N" of yours becomes your rating)
        looked, recomment, wrote, pend = energy.Look(app, key, *was_keys, usb=True), [], {}, None
        for s in songs:
            o = own.get(at[s["rel"]])
            if o is None:
                continue
            cur = o.get("comment") or ""
            want = looked.row(s, cur)
            if want is not None:  # (never where the song's own file has a comment: energy.row)
                recomment.append((s, cur, want))
        looked.keep()
        new_missing = sorted(set(missing) - set(rec.get("missing", [])))
        rec["missing"] = sorted(missing)
        # Analysis The Crate filed where rekordbox wouldn't have (its track moved, or from before it knew where a
        # CDJ-3000 looks) goes to the track's own folder.
        resite = [p for p, o in own.items() if p not in gone and o["anlz"].startswith("/PIONEER/USBANLZ/")
                  and not o["anlz"].startswith(spot(p) + "/") and os.path.isfile(usb + o["anlz"])]
        regenre = [s for s in songs if at[s["rel"]] in own and s.get("genres") and own[at[s["rel"]]]["genre"] != s["genres"][0]]
        # (a row whose analysis file has gone from the USB shows as not analysed: it is filled in again too)
        fill = [s for s in songs if at[s["rel"]] in own and known.get(s["rel"], {}).get("anlz")
                and not (own[at[s["rel"]]]["anlz"] and os.path.isfile(usb + own[at[s["rel"]]]["anlz"]))]
        # The Crate's analysis on the USB, where rekordbox (on this Mac, or another USB's) has one now: rekordbox's
        # goes in its place, so what you see in rekordbox and on the decks is rekordbox's own.
        better = [s for s in songs if at[s["rel"]] in own and own[at[s["rel"]]]["anlz"] and s.get("grid_anlz")
                  and known.get(s["rel"], {}).get("anlz") and not known[s["rel"]].get("ours")
                  and ours(usb, own[at[s["rel"]]]["anlz"], s["grid_anlz"], at[s["rel"]], made=mk)]
        fill += better
        # The Crate's analysis on the USB with a beat grid it no longer goes by (you tapped x2 or /2, or its genre
        # changed): the new grid goes in
        fill += [s for s in songs if s not in fill and at[s["rel"]] in own and own[at[s["rel"]]]["anlz"]
                 and known.get(s["rel"], {}).get("ours") and known[s["rel"]].get("grid")
                 and ours(usb, own[at[s["rel"]]]["anlz"], s["grid_anlz"], at[s["rel"]], made=mk)
                 and not ours(usb, own[at[s["rel"]]]["anlz"], s["grid_anlz"], at[s["rel"]], known[s["rel"]]["grid"], mk)]
        # A beat grid you fixed in rekordbox on this Mac since The Crate copied the song's analysis here, where the
        # USB's copy is still The Crate's (no deck re-analysed it or moved its grid): the new one goes in, cues kept.
        fixed = [s for s in newer(usb, songs, own, at, known, cp, seen) if s not in fill]
        # The tempo a row shows is the one in its own beat grid on this USB (what a deck plays it at), else the
        # one settled for the song (tempo.py), else none: a row left showing an old guess is put right.
        retempo = []
        for s in songs:
            o = own.get(at[s["rel"]])
            if o and s not in fill and s not in fixed:
                b = (tempo.grid(usb + o["anlz"]) if o["anlz"] else 0) or int(round(float(s.get("bpm") or 0) * 100))
                if b != o["bpm"]:
                    retempo.append((o["id"], b))
        # a name fixed on the page (naming.py): the row follows only where it still shows the old one
        rename = [(s, f) for s in songs for o in [own.get(at[s["rel"]])] if o
                  for f in [naming.follows(s, o["title"], o["artist"])] if f]
        covers = {}
        for s in songs:  # a picture that can't be read drops out here, so it never counts as something to do
            if at[s["rel"]] not in own or not own[at[s["rel"]]]["image"]:
                got = pictures(src, s, known.get(s["rel"], {}), tmp)
                if got:
                    covers[s["rel"]] = got
        wanted = [(nfc(n), [r for r in rels if r in at]) for n, rels in job["lists"]]
        wanted = [(n, r) for n, r in wanted if r]
        top = run("SELECT playlist_id FROM playlist WHERE name = :n AND attribute = 1 AND playlist_id_parent = 0",
                  n=FOLDER).scalar()
        kids = [tuple(r) for r in run("SELECT playlist_id, name FROM playlist WHERE playlist_id_parent = :t "
                                      "ORDER BY sequenceNo", t=top)] if top else []
        listed = lambda: [(nfc(n), members(pid)) for pid, n in kids]
        path_of = {i: nfc(p) for i, p in run("SELECT content_id, path FROM content") if p}
        real = listed()
        # (a list he changed in the older library beside it alone counts as changed here: both then get it)
        current, job["older_lists"] = from_older(app, usb, created, real, path_of) if top else (real, None)
        asked = listcopies.asked(app, usbcopy.ident(folder))  # (a deck's extra copy of a list: Remove, Undo)
        back = {n: [i for p in ps for i in [own.get(p, {}).get("id")] if i] for n, ps in asked["back"].items()}
        ids = lambda w: [(n, [own[at[r]]["id"] for r in rels if at[r] in own]) for n, rels in w]
        # (the order he gave a list in any library: listorder.py)
        orders = lambda: dict(ids([(nfc(n), [r for r in rels if r in at])
                                   for n, rels in (job.get("order") or {}).items()]))
        # (whether the lists need anything, before the songs new to the library have their rows)
        lists_due = bool(new) or (top is None and "lists" not in rec and bool(wanted)) or (top is not None and (
            lambda plan: plan[1] or [(n, [str(k) for k in ks]) for n, ks in real] != plan[0])(
            ledger.plan(copy.deepcopy(rec), current, ids(wanted), (), hold, (), None, orders(), asked["drop"], back)))
        # your own playlists (myplaylists.py): their own folder, "My playlists", the same as in The Crate
        # (None: your playlists couldn't be read this time, so their folder is left exactly as it is)
        skip_mine = job.get("mine") is None
        mine = [(i, nfc(n), [r for r in rels if r in at]) for i, n, rels in job.get("mine") or []]
        own_ids = lambda: [(i, n, [own[at[r]]["id"] for r in rels if at[r] in own]) for i, n, rels in mine]
        # (only the folder The Crate made: one of yours called "My playlists" is never touched)
        own_top = lambda r: ledger.mine_folder(r, {i: n for i, n in run(
            "SELECT playlist_id, name FROM playlist WHERE playlist_id_parent = 0")})
        own_kids = lambda t: [tuple(r) for r in run("SELECT playlist_id, name FROM playlist WHERE playlist_id_parent "
                                                    "= :t ORDER BY sequenceNo", t=t)] if t else []
        look = copy.deepcopy(rec.get("mine") or {}) if not skip_mine else {}
        mt = own_top(look)[0]
        if mt is None:
            lists_due = lists_due or ledger.makes(mine)
        else:
            cur = [(nfc(n), [str(k) for k in members(pid)]) for pid, n in own_kids(mt)]
            fin, dl, rn = ledger.mine(look, cur, own_ids(), hold)
            lists_due = lists_due or bool(dl or rn) or fin != cur
        old_covers = [r for r in covers if at[r] in own]
        mended = mend(job, run, own, is_open)
        if not (made or new or moved or gone or followed or resite or regenre or fill or fixed or old_covers
                or lists_due or rename or retempo or recomment):
            ledger.keep(app, key, rec, under)  # (what is missing, and the first look's record)
            if top is not None:
                listcopies.settle(app, usbcopy.ident(folder), rec, real, {}, asked)
            keep_copies(job, cp, seen, cp0)
            note(job, name, [s["rel"] for s in songs], sum(bool(own[at[s["rel"]]]["anlz"]) for s in songs))
            waits(job, 0)
            return "; ".join(x for x in (mended, gone_said(new_missing).lstrip("; ")) if x)
        if is_open():  # (the analysis files were mended above; the library itself waits)
            keep_copies(job, cp, seen, cp0)
            ids = {o["id"]: s["rel"] for s in songs for o in [own.get(at[s["rel"]])] if o}
            waits(job, len({s["rel"] for s in new + fill + fixed + regenre + [s for _, s in moved]
                            + [s for s, _ in rename] + [s for s, _, _ in recomment]}
                           | set(old_covers) | {ids[i] for i, _ in retempo if i in ids}) or int(lists_due) or 1)
            return "; ".join([OPEN] + ([mended] if mended else []))
        lib.close()
        saved = "" if made else backup(db_file, job["backups"], name)
        lib = opened(db_file)

        def named(table, name, **more):
            name = nfc(name)
            if not name:
                return 0
            col = table + "_id"
            got = run(f'SELECT {col} FROM "{table}" WHERE name = :n', n=name).scalar()
            if got is not None:
                return got
            cols = ["name", *more]
            return run(f'INSERT INTO "{table}" ({", ".join(cols)}) VALUES ({", ".join(":" + c for c in cols)})',
                       name=name, **more).lastrowid
        images = {"next": (run("SELECT max(image_id) FROM image").scalar() or 0) + 1}

        def image(rel):
            small, medium = covers[rel]
            n = images["next"]
            where = lambda n: f"/PIONEER/Artwork/{(n - 1) // 20 + 1:05d}/b{n}.jpg"
            while os.path.exists(usb + where(n)):
                n += 1
            images["next"] = n + 1
            os.makedirs(os.path.dirname(usb + where(n)), exist_ok=True)
            shutil.copyfile(small, usb + where(n))
            shutil.copyfile(medium, usb + where(n)[:-4] + "_m.jpg")
            run("INSERT INTO image (image_id, path) VALUES (:i, :p)", i=n, p=where(n))
            return n
        junk, gone_rows = [], []  # files of rows that go, taken off the USB once the library is safely written
        went = []  # (the analysis files and covers of songs that went: copied first, so an Undo has them)
        copied, sited = [], 0  # analysis copied to its own folder; taken back if the library isn't written
        grids, added = "", []  # where the analysis files a fixed beat grid goes into were copied first (put back on a failure)
        try:
            for p in followed:  # moved or renamed by hand: the row follows its file
                run("UPDATE content SET path = :p, fileName = :f WHERE content_id = :i", p=p, f=os.path.basename(p),
                    i=own[p]["id"])
            for p, s in moved:  # (or another kind of file with the same sound: a FLAC that is now an AIFF, aiff.py)
                run("UPDATE content SET path = :p, fileName = :f, fileType = :t, fileSize = :n, "
                    "bitrate = CASE WHEN :b > 0 THEN :b ELSE bitrate END WHERE content_id = :i", p=p,
                    f=os.path.basename(p), t=KINDS[os.path.splitext(p)[1].lower()], b=int(s.get("bitrate") or 0),
                    n=os.path.getsize(on(s)), i=own[p]["id"])
                if own[p]["anlz"]:
                    readdress(usb, own[p]["anlz"], p, mk)
            for p in resite:
                o = own[p]
                to, files = resited(usb, o["anlz"], p)
                if to:
                    resited_marks(usb, o["anlz"], to, mk, cp)
                    junk += [usb + o["anlz"][:-3] + part for part in PARTS]
                    copied += files
                    sited += 1
                    run("UPDATE content SET analysisDataFilePath = :a WHERE content_id = :i", a=to, i=o["id"])
                    o["anlz"] = to
            for s in new:
                k, p, file = known.get(s["rel"], {}), at[s["rel"]], on(s)
                year = str(s.get("year") or "")
                day = time.strftime("%Y-%m-%d", time.localtime(s.get("mtime") or None))
                anlz = analysis(usb, k["anlz"], p, k.get("ours") and k.get("grid"), made=mk) if k.get("anlz") else ""
                row = dict.fromkeys(COLUMNS, 0)
                row.update(
                    title=nfc(s.get("title")) or os.path.splitext(os.path.basename(p))[0], titleForSearch="",
                    subtitle="", bpmx100=k.get("bpm") or int(round(float(s.get("bpm") or 0) * 100)),
                    length=k.get("length") or int(round(s.get("length") or 0)),
                    artist_id_artist=named("artist", s.get("artist"), nameForSearch=""),
                    artist_id_remixer=named("artist", s.get("remixer"), nameForSearch=""),
                    album_id=named("album", s.get("album"), artist_id=0, image_id=0, isComplation=0, nameForSearch=""),
                    genre_id=named("genre", (s.get("genres") or [""])[0]), label_id=named("label", s.get("label")),
                    key_id=named("key", k.get("key") or s.get("musical_key")),
                    image_id=image(s["rel"]) if s["rel"] in covers else 0,
                    djComment=nfc(s.get("comment") or s.get("energy_tag") or ""),
                    releaseYear=int(year) if year.isdigit() else 0, releaseDate="",
                    dateCreated=k.get("created") or day, dateAdded=k.get("added") or time.strftime("%Y-%m-%d"),
                    path=p, fileName=os.path.basename(p), fileSize=os.path.getsize(file),
                    fileType=KINDS[os.path.splitext(p)[1].lower()],
                    bitrate=k.get("bitrate") or int(s.get("bitrate") or 0), bitDepth=k.get("depth") or 16,
                    samplingRate=k.get("rate") or int(s.get("rate") or 0), isrc="", isHotCueAutoLoadOn=1,
                    kuvoDeliveryComment="", masterDbId=k.get("db", 0), masterContentId=k.get("id", 0),
                    analysisDataFilePath=anlz, analysedBits=41 if anlz else 0, contentLink=k.get("link", 0))
                i = run(f'INSERT INTO content ({", ".join(COLUMNS)}) VALUES ({", ".join(":" + c for c in COLUMNS)})',
                        **row).lastrowid
                own[p] = {"id": i, "genre": (s.get("genres") or [""])[0], "anlz": anlz, "image": row["image_id"]}
                if not s.get("comment") and s.get("energy_tag"):
                    wrote[s["rel"]] = s["energy_tag"]
                for c in s.get("cues") or []:  # the cue rows it had on the USB it was copied from (friend.py)
                    cols = [x for x in c if x in cue_cols and x not in ("cue_id", "content_id")]
                    if cols:
                        run(f'INSERT INTO cue (content_id, {", ".join(cols)}) VALUES (:content_id, '
                            f'{", ".join(":" + x for x in cols)})', content_id=i, **{x: c[x] for x in cols})
            for s in regenre:
                run("UPDATE content SET genre_id = :g WHERE content_id = :i", g=named("genre", s["genres"][0]),
                    i=own[at[s["rel"]]]["id"])
            for s, f in rename:
                if "title" in f:
                    run("UPDATE content SET title = :t WHERE content_id = :i", t=nfc(f["title"]), i=own[at[s["rel"]]]["id"])
                if "artist" in f:
                    run("UPDATE content SET artist_id_artist = :a WHERE content_id = :i",
                        a=named("artist", f["artist"], nameForSearch=""), i=own[at[s["rel"]]]["id"])
            for s, read, want in recomment:  # (only while it still holds what was read above)
                if at[s["rel"]] in own and run("UPDATE content SET djComment = :c WHERE content_id = :i AND "
                                               "COALESCE(djComment, '') = :read", c=nfc(want), i=own[at[s["rel"]]]["id"],
                                               read=read).rowcount:
                    wrote[s["rel"]] = want
            for s in fill:  # analysed since (by rekordbox on this Mac, or The Crate)
                k, o = known[s["rel"]], own[at[s["rel"]]]
                was = o["anlz"]
                over = was if was.startswith(spot(at[s["rel"]]) + "/") and os.path.isfile(usb + was) else None
                keep = was if was and s.get("grid_anlz") and cues_set(usb, was, s["grid_anlz"]) else None
                o["anlz"] = analysis(usb, k["anlz"], at[s["rel"]], k.get("ours") and k.get("grid"), over, mk, keep) or was
                if was and o["anlz"] != was and was.startswith("/PIONEER/USBANLZ/") and was.count("/") == 5:
                    junk += [usb + was[:-3] + part for part in PARTS]  # (The Crate's, that rekordbox's replaces)
                if o["anlz"]:
                    run("UPDATE content SET analysisDataFilePath = :a, analysedBits = 41, bpmx100 = :b, key_id = :k, "
                        "masterDbId = :d, masterContentId = :m, contentLink = :l WHERE content_id = :i", a=o["anlz"],
                        b=k["bpm"] or int(round(float(s.get("bpm") or 0) * 100)),
                        k=named("key", k["key"] or s.get("musical_key")), d=k["db"], m=k["id"], l=k["link"], i=o["id"])
            if fixed:
                import cues
                grids = cues.anlz_backup(usb, [usb + own[at[s["rel"]]]["anlz"][:-3] + p for s in fixed for p in PARTS
                                               if os.path.isfile(usb + own[at[s["rel"]]]["anlz"][:-3] + p)],
                                         job["backups"], "grids")
            for s in fixed:  # (the cue lists on the USB's copy stay: cues set on a deck, or sent there by cues.py)
                k, o = known[s["rel"]], own[at[s["rel"]]]
                added += carry(usb, o["anlz"], k["anlz"], at[s["rel"]])
                b = tempo.grid(usb + o["anlz"]) or k["bpm"]
                if b:
                    run("UPDATE content SET bpmx100 = :b WHERE content_id = :i", b=b, i=o["id"])
            for s in new + fill + fixed:  # rekordbox's analysis as copied here: a later fix on the Mac follows it
                k, o = known.get(s["rel"]) or {}, own.get(at[s["rel"]]) or {}
                if k.get("anlz") and not k.get("ours") and o.get("anlz"):
                    there = print_files(usb + o["anlz"], seen)
                    if there and there == print_files(k["anlz"], seen):
                        cp[usb + o["anlz"]] = there
            for i, b in retempo:
                run("UPDATE content SET bpmx100 = :b WHERE content_id = :i", b=b, i=i)
            for rel in old_covers:
                run("UPDATE content SET image_id = :m WHERE content_id = :i", m=image(rel), i=own[at[rel]]["id"])
            passed = {}
            for p in gone:  # The Crate took its file off the USB (a song you threw back): its row goes too
                o = own.pop(p)
                gone_rows.append(o)
                keep = twins.stay(handed, p[len(inside):] if p.startswith(inside) else p, o.get("size") or 0)
                k = own[at[keep]]["id"] if keep in at and at[keep] in own else None
                n_junk, cover = len(junk), []
                if k and k != o["id"]:  # one of the same song twice: what you gave it passes to the copy that stays
                    passed[o["id"]] = k
                    run("UPDATE playlist_content SET content_id = :k WHERE content_id = :i AND playlist_id NOT IN "
                        "(SELECT playlist_id FROM playlist_content WHERE content_id = :k)", k=k, i=o["id"])
                    run("UPDATE myTag_content SET content_id = :k WHERE content_id = :i AND myTag_id NOT IN "
                        "(SELECT myTag_id FROM myTag_content WHERE content_id = :k)", k=k, i=o["id"])
                    run("UPDATE content SET rating = (SELECT rating FROM content WHERE content_id = :i) WHERE "
                        "content_id = :k AND coalesce(rating, 0) = 0", k=k, i=o["id"])
                    run("UPDATE content SET color_id = (SELECT color_id FROM content WHERE content_id = :i) WHERE "
                        "content_id = :k AND coalesce(color_id, 0) = 0", k=k, i=o["id"])
                for table in ("playlist_content", "myTag_content", "history_content", "cue", "content"):
                    run(f"DELETE FROM {table} WHERE content_id = :i", i=o["id"])
                run("DELETE FROM recommendedLike WHERE content_id_1 = :i OR content_id_2 = :i", i=o["id"])
                if o["anlz"].startswith("/PIONEER/USBANLZ/") and o["anlz"].count("/") == 5:
                    junk += [usb + o["anlz"][:-3] + part for part in PARTS]
                if o["image"] and not run("SELECT count(*) FROM content WHERE image_id = :m", m=o["image"]).scalar():
                    pic = run("SELECT path FROM image WHERE image_id = :m", m=o["image"]).scalar() or ""
                    run("DELETE FROM image WHERE image_id = :m", m=o["image"])
                    cover = [("image", o["image"])]
                    if pic.startswith("/PIONEER/Artwork/"):
                        junk += [usb + pic, usb + pic[:-4] + "_m.jpg"]
                if k and k != o["id"]:  # (a merge: it stays merged after an Undo)
                    _folded("usb", usb, gone=o["id"], live=k, files=junk[n_junk:], rows=cover)
                else:  # (only taken out: an Undo puts it back, its own cover too, while its file is there)
                    _folded("usb", usb, gone=o["id"], drop=usb + p, files=junk[n_junk:], rows=cover)
                went += junk[n_junk:]
            def lay(top, final, kid):  # each list in its place, only the differences written
                for seq, (n, keys) in enumerate(final):
                    keys, pid = [int(k) for k in keys], kid.get(n)
                    if pid is None:
                        pid = kid[n] = run("INSERT INTO playlist (sequenceNo, name, image_id, attribute, "
                                           "playlist_id_parent) VALUES (:s, :n, 0, 0, :t)", s=seq, n=n, t=top).lastrowid
                    else:
                        run("UPDATE playlist SET sequenceNo = :s WHERE playlist_id = :p AND sequenceNo IS NOT :s",
                            s=seq, p=pid)
                    was = members(pid)
                    if was == keys:
                        continue
                    for c in set(was) - set(keys):
                        run("DELETE FROM playlist_content WHERE playlist_id = :p AND content_id = :c", p=pid, c=c)
                    for j, c in enumerate(keys, 1):
                        if c in was:
                            run("UPDATE playlist_content SET sequenceNo = :s WHERE playlist_id = :p AND content_id = :c",
                                s=j, p=pid, c=c)
                        else:
                            run("INSERT INTO playlist_content (playlist_id, content_id, sequenceNo) VALUES (:p, :c, :s)",
                                p=pid, c=c, s=j)
            # The Crate's folder of playlists: made once (not again if you deleted it), then each list in it kept in
            # step with what you did there (ledger.py): your additions, removals, order and deleted lists stay.
            if top is None and wanted and "lists" not in rec:
                seq = run("SELECT coalesce(max(sequenceNo), -1) + 1 FROM playlist WHERE playlist_id_parent = 0").scalar()
                top = run("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                          "VALUES (:s, :n, 0, 1, 0)", s=seq, n=FOLDER).lastrowid
            lists_now = 0
            if top is not None:
                fresh_ids = {own[at[s["rel"]]]["id"] for s in new}
                forget = {own0["id"] for own0 in gone_rows}
                if passed:  # (the lists as they are now: a copy that stays holds the places just handed to it)
                    current = from_older(app, usb, created, listed(), path_of)[0]
                final, delete = ledger.plan(rec, current, ids(wanted), fresh_ids, hold, forget, passed, orders(),
                                            asked["drop"], back)
                kid = {nfc(n): pid for pid, n in kids}
                there_now = {n for n, _ in final}
                for n in [n for n in kid if n not in there_now]:  # a list The Crate made that holds nothing of yours
                    # any more, a deck's extra copy you pressed Remove on, one you deleted in the older library
                    run("DELETE FROM playlist_content WHERE playlist_id = :p", p=kid[n])
                    run("DELETE FROM playlist WHERE playlist_id = :p", p=kid.pop(n))
                lay(top, final, kid)
                lists_now, final0 = len(final), final
            own_rec = rec.setdefault("mine", {}) if not skip_mine else {}
            mt, mt_name = own_top(own_rec)
            if mt is None and ledger.makes(mine):
                seq = run("SELECT coalesce(max(sequenceNo), -1) + 1 FROM playlist WHERE playlist_id_parent = 0").scalar()
                mt = run("INSERT INTO playlist (sequenceNo, name, image_id, attribute, playlist_id_parent) "
                         "VALUES (:s, :n, 0, 1, 0)", s=seq, n=mt_name).lastrowid
                ledger.mine_made(own_rec, mt, mt_name)
            if mt is not None:  # your own playlists: renamed, deleted, in order, as in The Crate
                mk_ = own_kids(mt)
                final, delete, renames = ledger.mine(own_rec,
                                                     [(nfc(n), [str(k) for k in members(pid)]) for pid, n in mk_],
                                                     own_ids(), hold)
                kid = {nfc(n): pid for pid, n in mk_}
                for old, n in renames:
                    run("UPDATE playlist SET name = :n WHERE playlist_id = :p", n=n, p=kid[old])
                    kid[n] = kid.pop(old)
                for n in delete:
                    run("DELETE FROM playlist_content WHERE playlist_id = :p", p=kid[n])
                    run("DELETE FROM playlist WHERE playlist_id = :p", p=kid.pop(n))
                lay(mt, final, kid)
            run("UPDATE property SET numberOfContents = (SELECT count(*) FROM content)")
            pend = energy.pending(app, key, wrote)  # (just before: a run stopped after the commit still knows them as its own)
            lib.session.commit()
        except Exception:
            lib.session.rollback()
            clear(copied)
            put_back(usb, grids, added)
            keep_marks(job, mk, mk0)  # (files written over in place stay, and stay The Crate's)
            energy.unpend(app, key, wrote, pend)  # (not written: taken back)
            raise
        keep_marks(job, mk, mk0)
        run("PRAGMA wal_checkpoint(TRUNCATE)")
        if run("PRAGMA integrity_check").scalar() != "ok":
            lib.close()
            clear(copied)
            put_back(usb, grids, added)
            if saved:
                restore(saved, db_file)
                energy.unpend(app, key, wrote, pend)  # (put back as it was: none of them is there)
            raise RuntimeError("the USB's rekordbox library didn't pass its check after the change, so it was put "
                               "back as it was" if saved else "the new rekordbox library on the USB didn't pass its check")
        ledger.keep(app, key, rec, under)  # what The Crate put where, once it is in the library (never before)
        if top is not None:
            listcopies.settle(app, usbcopy.ident(folder), rec, final0, {n: [path_of[i] for i in ks if i in path_of]
                              for n, ks in real if n in asked["drop"] and n not in dict(final0)}, asked)
        energy.mark(app, key, wrote, *was_keys)
        went = [f for f in went if os.path.isfile(f)]
        if went:
            import cues
            cues.anlz_backup(usb, went, job["backups"], "gone")
        clear(junk)
        keep_copies(job, cp, seen, cp0)
        there = [s["rel"] for s in songs if at[s["rel"]] in own]
        analysed = sum(bool(own[at[r]]["anlz"]) for r in there)
        note(job, name, there, analysed)
        s = lambda n: "" if n == 1 else "s"
        said = f"{len(there)} track{s(len(there))} in the USB's own library ({len(new)} new), {lists_now} " \
               f"playlist{s(lists_now)} in \"{FOLDER}\""
        if analysed:
            said += f"; {analysed} analysed (beat grid, waveform, key)"
        if better:
            said += f"; {len(better)} given rekordbox's own analysis"
        if fixed:
            said += f"; beat grid updated on {len(fixed)} song{s(len(fixed))}"
        if moved:
            said += f"; {len(moved)} followed to where their file{'s are' if len(moved) != 1 else ' is'} now"
        if sited:
            said += f"; {sited} analys{'e' if sited != 1 else 'i'}s filed where the CDJ-3000 looks"
        if retempo:
            said += f"; {len(retempo)} tempo{s(len(retempo))} put right"
        if gone:
            said += f"; {len(gone)} taken out (no longer on the USB)"
        if followed:
            said += f"; {len(followed)} followed to where you moved or renamed them"
        if wrote:
            said += f"; {len(wrote)} energy rating{s(len(wrote))} written"
        said += gone_said(new_missing)
        if skipped:
            said += f"; {skipped} left out (a file type rekordbox doesn't play)"
        if mended:
            said += "; " + mended
        waits(job, 0)
        return said
    finally:
        lib.close()
        shutil.rmtree(tmp, ignore_errors=True)


def mirror(run, roots, own=None):
    """The Crate's part of the newer library, as rekordbox_pdb.sync() takes it: its tracks, the names they point
    at, and its playlist folder. Ids are the same in both libraries (rekordbox writes them that way itself)."""
    cols = ("content_id contentLink samplingRate artist_id_composer fileSize masterContentId masterDbId image_id "
            "key_id artist_id_originalArtist label_id artist_id_remixer bitrate trackNo bpmx100 genre_id album_id "
            "artist_id_artist discNo releaseYear bitDepth length analysedBits color_id rating fileType isrc "
            "informationUpdateCount analysisDataUpdateCount isHotCueAutoLoadOn dateAdded analysisDataFilePath "
            "djComment title fileName path").split()
    keys = ("id link rate composer size masterId masterDb image key original label remixer bitrate trackNo bpm "
            "genre album artist disc year depth length bits color rating kind isrc info anlzCount auto added anlz "
            "comment title fileName path").split()
    tracks = []
    for r in run(f"SELECT {', '.join(cols)} FROM content ORDER BY content_id"):
        t = dict(zip(keys, r))
        if not (t["path"] and nfc(t["path"]).startswith(roots)):
            continue
        t["info"], t["anlzCount"] = str(t["info"] or 0), str(t["anlzCount"] or 0)
        t["kuvo"], t["anlzDate"] = True, t["added"] if t["anlz"] else ""  # (as rekordbox's own rows have them)
        tracks.append(t)
    want = {"roots": list(roots), "folder": FOLDER, "tracks": tracks, "top": None, "lists": []}
    used = lambda *ks: {t[k] for t in tracks for k in ks if t[k]}
    for key, table, ids, more in (("artists", "artist", used("artist", "remixer", "original", "composer"), ""),
                                  ("albums", "album", used("album"), ", artist_id"), ("keys", "key", used("key"), ""),
                                  ("genres", "genre", used("genre"), ""), ("labels", "label", used("label"), ""),
                                  ("artwork", "image", used("image"), "")):
        name = "path" if table == "image" else "name"
        want[key] = {r[0]: {"name": r[1] or "", **({"artist": r[2] or 0} if more else {})}
                     for r in run(f'SELECT {table}_id, {name}{more} FROM "{table}"') if r[0] in ids}
    mine = {t["id"] for t in tracks}
    # (your own playlists' folder too: `own`, the id of the one The Crate made, never one of yours by its name)
    at = run("SELECT name FROM playlist WHERE playlist_id = :i AND attribute = 1 AND playlist_id_parent = 0",
             i=own).first() if own is not None else None
    want["more"] = [{"folder": at[0] or "", "id": own, "top": None, "lists": []}] if at else []
    for g in [want] + want["more"]:
        top = run("SELECT playlist_id, sequenceNo FROM playlist WHERE name = :n AND attribute = 1 AND "
                  "playlist_id_parent = 0 ORDER BY playlist_id", n=g["folder"]).first() if g is want else (
            run("SELECT playlist_id, sequenceNo FROM playlist WHERE playlist_id = :i", i=g["id"]).first())
        if top:
            g["top"] = {"id": top[0], "seq": top[1] or 0}
            for pid, name in [tuple(r) for r in run("SELECT playlist_id, name FROM playlist WHERE playlist_id_parent "
                                                    "= :t AND attribute = 0 ORDER BY sequenceNo, playlist_id", t=top[0])]:
                g["lists"].append((pid, name or "", [r[0] for r in run(
                    "SELECT content_id FROM playlist_content WHERE playlist_id = :p ORDER BY sequenceNo", p=pid)
                    if r[0] in mine]))
    return want


def keep(file, folder, name):
    """The older library as it is now, copied to the Mac (the last 20 kept). Where the copy is."""
    os.makedirs(folder, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    out = os.path.join(folder, f"rekordbox-usb-{safe}-{stamp}.pdb")
    while os.path.exists(out):
        n += 1
        out = os.path.join(folder, f"rekordbox-usb-{safe}-{stamp}-{n}.pdb")
    shutil.copy2(file, out)
    pruned(folder, out, f"rekordbox-usb-{safe}", ".pdb")
    return out


def own_folder(job, created):
    """The id of the folder The Crate made on this stick for your own playlists (one()'s record), or None."""
    usb = job["usb"].rstrip("/")
    app = os.path.dirname(os.path.abspath(job["backups"]))
    rec = ledger.one(app, ledger.find(app, f"rbusb@{usbcopy.ident(place.folder(usb))}@{created}",
                                      f"rbusb@{os.path.basename(usb)}@{created}"))
    return ((rec.get("mine") or {}).get("folder") or {}).get("id")


def crate_lists(job):
    """The Crate's part of the USB's newer library as the older one would take it: (want, its lists, the library's
    made date), or None when the USB hasn't both libraries."""
    import rekordbox_pdb
    from sqlalchemy import text
    usb = job["usb"].rstrip("/")
    db_file = os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db")
    if not (os.path.isfile(os.path.join(os.path.dirname(db_file), "export.pdb")) and os.path.isfile(db_file)):
        return None
    lib = opened(db_file)
    try:
        run = lambda sql, **p: lib.session.execute(text(sql), p)
        roots = tuple("/" + m + "/" for m in [place.web(usb)] + place.others(usb))
        created = run("SELECT createdDate FROM property").scalar()
        created = created if isinstance(created, str) else ""
        want = rekordbox_pdb.fitted(mirror(run, roots, own_folder(job, created)))
    finally:
        lib.close()
    path = {t["id"]: nfc(t["path"]) for t in want["tracks"]}
    lists = [(nfc(n), [path[i] for i in ids]) for _, n, ids in want["lists"]] if want["top"] and want["lists"] else None
    g = (want.get("more") or [{}])[0]
    want["mine_lists"] = [(nfc(n), [path[i] for i in ids]) for _, n, ids in g["lists"]] if g.get("top") else None
    return want, lists, created


def older(job, is_open=running, before=None):
    """The older library beside it (export.pdb, what the CDJ-3000, CDJ-2000NXS2, XDJ-RX3 and earlier read, and what
    rekordbox 7 checks the newer one against): The Crate's part of the newer library is mirrored into it, row for
    row (rekordbox_pdb.py), and the two are then compared. Only a library rekordbox made itself is written; a USB
    without one is left as it is. What was said, "" when the two were in step already. `before`: crate_lists()'s lists
    before this run wrote the newer library (an older library that lists the same is no hand change of its own)."""
    import rekordbox_pdb
    usb = job["usb"].rstrip("/")
    file = os.path.join(usb, "PIONEER", "rekordbox", "export.pdb")
    got = crate_lists(job)
    if got is None:
        return ""
    want, lists, created = got

    def agree(data):  # what a player would list from the older library, against the newer one
        g = (want.get("more") or [None])[0]
        if rekordbox_pdb.lists(data, FOLDER) != lists or (
                g and rekordbox_pdb.lists(data, g["folder"], g["id"]) != want["mine_lists"]):
            raise rekordbox_pdb.Bad("the two rekordbox libraries on the USB would not list the same playlists")
    # What The Crate's folder in the older library listed when The Crate last left it (ledger.py's file): a
    # difference now that the newer library doesn't share was made by hand there (an older rekordbox, a deck), and
    # is never written over. (The first time, with no record, the file is the one The Crate itself kept in step.)
    app = os.path.dirname(os.path.abspath(job["backups"]))
    # (this stick's library: another stick of the same name has its own; renamed in Finder, it is the same stick:
    # usbcopy.ident(); the name it had before, by the stick's name, is read once and moved over)
    key = f"pdb@{usbcopy.ident(place.folder(usb))}@{created}"
    under = ledger.find(app, key, f"pdb@{os.path.basename(usb)}@{created}")
    shape = lambda ls: [[n, list(ps)] for n, ps in ls] if ls is not None else None
    try:
        with open(file, "rb") as f:
            now = f.read()
        was, left = rekordbox_pdb.lists(now, FOLDER), ledger.one(app, under)
        # A difference from the record that the newer library shares (now, or before this run wrote it: rekordbox's
        # own export, or his edit made in both) is in step, not a hand change of the older one alone.
        if "lists" in left and shape(was) not in (left["lists"], shape(lists), shape(before), job.get("older_lists")
                                                  or left["lists"]):  # (older_lists: his change there, taken over)
            raise RuntimeError("the older rekordbox library on the USB (export.pdb) has playlist changes made "
                               "outside The Crate (an older rekordbox or a deck); they are kept, so it was left as "
                               "it was. Export the USB from rekordbox once to bring the two libraries together")
        new, did = rekordbox_pdb.sync(now, want)
        if new is None:
            agree(now)
            waits(job, 0, "pdb")
            ledger.keep(app, key, {"lists": shape(was)}, under)
            return ""
        if is_open():
            waits(job, sum(did.get(k, 0) for k in ("new", "changed", "gone")) or 1, "pdb")
            return OPEN
        rekordbox_pdb.update(file, want, lambda f: keep(f, job["backups"], os.path.basename(usb)), agree)
        waits(job, 0, "pdb")
        ledger.keep(app, key, {"lists": shape(lists)}, under)
    except rekordbox_pdb.Bad as e:
        raise RuntimeError(f"the older rekordbox library on the USB (export.pdb) was left as it was: {e}")
    s = lambda n: "" if n == 1 else "s"
    said = [f"{did[k]} {word}" for k, word in (("new", "new"), ("changed", "updated"), ("gone", "taken out")) if did[k]]
    n = len(want["tracks"])
    return (f"the older library (CDJ-3000 and earlier) now matches: {n} track{s(n)}"
            + (f" ({', '.join(said)})" if said else "") + f", {len(want['lists'])} playlist{s(len(want['lists']))}")


def usable(job):
    """(the job without the rows that say no file, what to say about those): one bad row never stops the rest."""
    bad = [s for s in job["songs"] if not (isinstance(s, dict) and isinstance(s.get("rel"), str) and s["rel"])]
    if not bad:
        return job, ""
    names = [next((" ".join(str(s[k]).split()) for k in ("title", "key") if s.get(k)), "no name") if isinstance(s, dict) else "no name"
             for s in bad]
    return ({**job, "songs": [s for s in job["songs"] if s not in bad]},
            f"PROBLEM: {len(bad)} song{'s were' if len(bad) != 1 else ' was'} left out, with no file to play: " + ", ".join(names[:5])
            + (f" and {len(names) - 5} more" if len(names) > 5 else ""))


def write(job, master=None, is_open=running):
    """Both of the USB's rekordbox libraries: the newer one first, then the older one brought in step with it."""
    import usbroles  # only your main USB or one you keep up to date (by its id, never its name)
    if job.get("usb") and not usbroles.guard(job.get("dir") or os.path.dirname(os.path.abspath(__file__)), job["usb"],
                                             "The rekordbox export"):
        return ""
    job, left = usable(job)
    return "\n".join(x for x in (both(job, master, is_open), left) if x)  # (left: dj.py logs it as a PROBLEM)


def both(job, master, is_open):
    try:
        got = crate_lists(job)
    except Exception:  # (an unreadable newer library is one()'s to say)
        got = None
    said = one(job, master, is_open)
    if said.startswith(OPEN) or said == OLDER:
        return said
    more = older(job, is_open, got[1] if got else None)
    if more == OPEN:
        return said or OPEN
    return "; ".join(x for x in (said, more) if x)


if __name__ == "__main__":
    if sys.argv[1:] == ["mend"]:  # (app.usb_mend: what was said, and how many songs were left for the next run)
        job = json.load(sys.stdin)
        import usbroles  # (only your main USB, by its id: checked here too, just before anything on it changes)
        here = job.get("dir") or os.path.dirname(os.path.abspath(__file__))
        said = mend_now(job) if usbroles.guard(here, job.get("usb") or "", "The analysis mend", role="main") else ""
        print(json.dumps({"said": said, "later": len(job.get("later") or [])}))
    elif sys.argv[1:] == ["--orders"]:
        json.dump(orders_there(json.load(sys.stdin)), sys.stdout, ensure_ascii=False)
    elif sys.argv[1:] == ["--genres"]:
        json.dump(genres_there(json.load(sys.stdin)), sys.stdout, ensure_ascii=False)
    else:
        print(write(json.load(sys.stdin), os.environ.get("REKORDBOX_DB") or None))
