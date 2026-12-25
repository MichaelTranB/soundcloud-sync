"""The same recording twice on a USB (two files with the very same sound, as a rekordbox export can leave: "1405 -
Song.mp3" and "1665 - Song.mp3", or two downloads whose tags alone differ): one file stays, every deck library on the
USB points at it, the other goes to the USB's Trash. Any USB, any user: only what is on the stick is read.

  which    the copy that holds everything the others do stays (cues in rekordbox or Serato, a beat grid; Engine DJ's
           pass over), then the one the most libraries list, the one in more playlists, the shorter path. Two copies
           with different cues, grids, ratings or colours, or with cues that can't be read (Serato's in a FLAC or an
           M4A): nothing is touched, they are listed;
  follows  rekordbox's newer library (exportLibrary.db), the older one (export.pdb), Engine DJ (m.db) and Serato
           (its crates and database V2): every playlist place, tag, play and history the other copy had passes to
           the one that stays, in the same spot (fold(): never twice in one list), then its row goes. Every library
           is copied aside first and read back before any is kept; anything not as expected puts every one back and
           both files stay;
  when     only when the person says so (the Duplicates list's one Merge: usb_twins.py), while rekordbox, Engine DJ
           and Serato are closed, under the decks' lock. Asked again just before anything is written: with one of
           them open by then, or a library changed since it was read, nothing is. Each file is looked at again just
           before it moves: one that changed meanwhile stays, with its rows and places put back, and on another
           stick nothing moves;
  undo     each merge keeps its own (usb-dedupe-saved/undo-*.json), whole before the first library is written and
           each file's place in the Trash noted before it moves: undo() puts every file, row, place, cue and beat
           grid back as it was, also after a merge cut short, while the USB's Trash isn't emptied.

Run from usb_twins.py in the analyser's Python."""
import base64, contextlib, json, os, shutil, sqlite3, struct, subprocess, sys, time, unicodedata, urllib.parse, zlib

import decklock
import rekordbox_pdb as pdb

SAVED = "usb-dedupe-saved"
PLAYS = 12  # export.pdb's table of what was played: (track, history list, place)
APPS = ("Engine DJ", "Serato DJ Pro", "Serato DJ Lite")  # (their process names; rekordbox: rekordbox_usb.running)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def low(path):
    """A song's place from the top of the USB, as one key in every library (a stick doesn't tell capitals apart)."""
    return "/" + nfc(path).casefold().lstrip("/")


def open_now():
    """Why no library may be written now ("" when it may)."""
    import rekordbox_usb
    if rekordbox_usb.running():
        return "rekordbox is open"
    return next((f"{a} is open" for a in APPS
                 if subprocess.run(["pgrep", "-x", a], capture_output=True).returncode == 0), "")


class Refused(RuntimeError):
    """Nothing was written: a DJ app was opened, or a library changed, since it was read."""


class Halfway(RuntimeError):
    """Cut short while the libraries were being written, and not every one could be put back (the USB was pulled)."""


PARTWAY = "it stopped partway: with the USB in, press Undo"
OUT = "the USB was taken out"


def files(usb):
    return (os.path.join(usb, "PIONEER", "rekordbox", "exportLibrary.db"),
            os.path.join(usb, "PIONEER", "rekordbox", "export.pdb"),
            os.path.join(usb, "Engine Library", "Database2", "m.db"), os.path.join(usb, "_Serato_"))


# ---- one list's order ----

def places(order, moves):
    """A list with each extra's place given to the copy that stays, never twice: [(where the entry was, its song)].
    moves: [(extra, keeper)], one after the other, the same in every library."""
    out, there = list(enumerate(order)), set(order)
    for e, k in moves:
        if e in there:
            out = [(i, k if x == e else x) for i, x in out if x != e or k not in there]
            there = there - {e} | {k}
    return out


def fold(order, moves):
    return [x for _, x in places(order, moves)]


def unfold(now, before, moves, back):
    """A list with the extras in `back` in their old places again (before: the list before the merge), whatever else
    was changed in it since."""
    if now == fold(before, moves):
        return fold(before, [m for m in moves if m[0] not in back])
    out, step, took = list(now), list(before), {}
    for e, k in moves:
        if e in step:
            took[e] = k not in step
            step = fold(step, [(e, k)])
    for e, k in reversed(moves):
        if e not in back or e in out or e not in took:
            continue
        if took[e] and k in out:
            out[out.index(k)] = e
            continue
        i = before.index(e)
        for n in range(1, len(before)):  # (beside the song that was nearest to it and is still there)
            if i - n >= 0 and before[i - n] in out:
                out.insert(out.index(before[i - n]) + 1, e)
                break
            if i + n < len(before) and before[i + n] in out:
                out.insert(out.index(before[i + n]), e)
                break
        else:
            out.append(e)
    return out


# ---- what a copy holds ----

def anlz_read(usb, anlz):
    """(the cues in a song's analysis files, its beat grid as rekordbox keeps it, whether one of them is there but
    can't be read: nobody can tell what it holds)."""
    import cues
    import rekordbox_usb
    out, grid, bad = set(), b"", False
    for part in ("DAT", "EXT"):
        try:
            with open(usb + anlz[:-3] + part, "rb") as f:
                data = f.read()
            if data[:4] != b"PMAI":
                raise ValueError("not an analysis file")
            grid = grid or rekordbox_usb.part(data, b"PQTZ")
            got = cues.anlz_cues(data)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, struct.error, IndexError, KeyError):
            bad = True
            continue
        out |= {(k, repr(v)) for k, v in got.items()} if isinstance(got, dict) else {(k, "") for k in got}
    return out, grid, bad


def serato_own(path):
    """What a person set in Serato in the song file itself: (its cues, loops and flips, and its grid, whether any of
    them are its own); UNSURE for a file nobody here can tell it of."""
    import serato
    try:
        got = serato.saved(path)
        with open(path, "rb") as f:
            head = f.read(8)
        if got is None or not got and (head[:4] in (b"fLaC", b"OggS") or head[4:] == b"ftyp"):  # (or one named .mp3)
            unsure = head[:3] == b"ID3" or not serato_free(path)
        else:
            unsure = serato.MARKERS not in got and "Serato Markers_" in got
        if unsure:
            return UNSURE, True  # (its cues in a form serato.py doesn't read)
        got = got or {}
        own = [(n, bytes(d)) for n, d in got.get(serato.MARKERS) or () if n in ("CUE", "LOOP", "FLIP")]
        grid = got.get(serato.GRID) or b""
        return (repr((sorted(own), grid)) if own or grid[2:6] not in (b"", bytes(4)) else ""), bool(own)
    except Exception:  # (tags that can't be read hold something nobody can tell)
        return UNSURE, True


def serato_free(path):
    """Is there surely nothing of Serato's in this file? (FLAC, M4A and Ogg keep it in tags of their own, which
    serato.py doesn't read; a kind not known here may hold it anywhere.)"""
    import mutagen
    from mutagen import flac, mp4, oggflac, oggopus, oggvorbis
    f = mutagen.File(path)
    return isinstance(f, (flac.FLAC, mp4.MP4, oggvorbis.OggVorbis, oggopus.OggOpus, oggflac.OggFLAC)) and \
        not any("serato" in str(k).lower() for k in (f.tags or {}).keys())


def serato_colour(path):
    """The colour given to the song in Serato ("" for none: white)."""
    import serato
    try:
        got = [bytes(d)[1:4].hex() for n, d in (serato.saved(path) or {}).get(serato.MARKERS) or () if n == "COLOR"]
    except Exception:  # (serato_own() says so)
        return ""
    return got[0] if got and got[0] != "ffffff" else ""


UNSURE = "unreadable"
UNREAD = "its cues couldn't be read"


def choose(info):
    """(the copy that stays, "") or (None, why): it has to hold everything the others do, or be able to take it
    (Engine DJ's cues and grid pass over: the very same sound), and no two may hold different ones."""
    if any(i.get("unread") for i in info.values()):
        return None, UNREAD
    for what in ("cues", "serato", "engine", "grid", "beat"):
        if len({i[what] for i in info.values() if i[what]}) > 1:
            return None, "the copies hold different " + ("beat grids" if what in ("grid", "beat") else "cues")
    full = [p for p, i in info.items() if all(i[w] or not any(o[w] for o in info.values())
                                              for w in ("cues", "serato", "grid"))]
    deck = any(all(i[w] or not any(o[w] for o in info.values()) for w in ("engine", "beat")) for i in info.values())
    if not full or not deck:
        return None, "each copy holds something the other doesn't"
    return sorted(full, key=lambda p: (-info[p]["in"], -info[p]["lists"], len(p), p))[0], ""


# ---- the four libraries ----

class Library:
    """One deck library on the USB: rows {key: {"id", ...}} and lists {its id, as text: [key, ...]}, read by read().
    fold() and unfold() write what is asked without keeping it; keep() keeps it, back() puts everything back. first:
    version() just before it was read."""
    why, tried, dirty, saved, first = "", False, False, None, None

    def changed(self, aside=False):
        """Someone else wrote it since it was read. aside: its copy was made since (which may touch a file's time)."""
        now = self.version()
        return now[0] != self.first[0] if aside else now != self.first

    def expect(self, rows, lists):
        """Reads the library back: these songs and these lists, and nothing else."""
        self.read()
        now = {i: o for i, o in self.lists.items() if o}
        if set(self.rows) != set(rows) or now != {i: o for i, o in lists.items() if o}:
            raise RuntimeError(f"{self.name} didn't read back as expected")

    def marked(self, key):
        """{"ratings", "colours": what a person gave this song here}, only those given."""
        r = self.rows.get(key)
        return {w: v for w, v in zip(("ratings", "colours"), self.gave(r)) if v} if r else {}

    def gave(self, row):
        return ()

    def touched(self, moves):
        """The lists holding a copy that goes: {id: its order now}."""
        gone = {e for e, _ in moves}
        return {i: list(o) for i, o in self.lists.items() if gone & set(o)}

    def part(self, moves, was):
        return {"rows": [], "lists": was, "names": {i: self.names.get(i, "") for i in was}, "moves": moves,
                "keepers": {k: {"id": self.rows[k]["id"], "title": self.rows[k].get("title", "")} for _, k in moves}}

    def now_of(self, part):
        """{a keeper's key at the merge: its key now} (The Crate may have renamed its file since)."""
        by = {(r["id"], r.get("title", "")): k for k, r in self.rows.items()}
        return {k: k if k in self.rows else by.get((i["id"], i["title"]), k) for k, i in part["keepers"].items()}

    def wanted(self, part, back, now_of):
        """{list: its order with the extras back in it}, of the lists that are still there."""
        moves = [(e, now_of.get(k, k)) for e, k in part["moves"]]
        out = {}
        for i, before in part["lists"].items():
            now, before = self.lists.get(i, []), [now_of.get(k, k) for k in before]
            if i in self.names and (nfc(self.names[i]) == nfc(part["names"].get(i)) or
                                    2 * len(set(now) & set(before)) > len(before)):  # (never another list's id)
                out[i] = unfold(now, before, moves, back)
        return out


class Rekordbox(Library):
    name = "rekordbox"
    TABLES = ("content", "cue", "djay_content", "myTag_content", "history_content")

    def __init__(self, dir, usb, path, look=False):
        import rekordbox_usb as rbu
        from sqlalchemy import text
        self.path, self.rbu, self.db = path, rbu, rbu.opened(path)
        self.run = lambda sql, **kw: self.db.session.execute(text(sql), kw)
        try:
            self.first = self.version()
            self.has = {t for (t,) in self.run("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
            self.read()
        except BaseException:
            self.close()
            raise

    def version(self):  # (sqlite's own count of what others wrote, and the file, were another put in its place)
        return self.run("PRAGMA data_version").scalar(), seen(self.path)

    def read(self):
        self.rows, self.twice, at = {}, set(), {}
        for c, p, a, t, n in self.run("SELECT content_id, path, analysisDataFilePath, title, analysisDataUpdateCount "
                                      "FROM content").fetchall():
            k = low(p) if p else f"#{c}"
            if k in self.rows:
                self.twice.add(k)
                k = f"#{c}"
            self.rows[k], at[c] = {"id": c, "anlz": a or "", "title": t or "", "edits": n or 0}, k
        self.names = {str(i): n or "" for i, n in self.run("SELECT playlist_id, name FROM playlist").fetchall()}
        self.lists = {}
        for i, c in self.run("SELECT playlist_id, content_id FROM playlist_content ORDER BY playlist_id, sequenceNo, "
                             "rowid").fetchall():
            self.lists.setdefault(str(i), []).append(at.get(c, f"#{c}"))

    def cues(self, c):
        out = {("cue", repr(sorted((k, v) for k, v in dict(r._mapping).items() if k not in (
            "cue_id", "content_id", "created_at", "updated_at", "rb_local_usn", "usn"))))
            for r in self.run("SELECT * FROM cue WHERE content_id = :c", c=c).fetchall()}
        if "hotCueBankList_cue" in self.has:  # (one kept in a hot cue bank: the bank names it by its number)
            out |= {("bank", i) for (i,) in self.run("SELECT cue_id FROM hotCueBankList_cue WHERE cue_id IN (SELECT "
                                                     "cue_id FROM cue WHERE content_id = :c)", c=c).fetchall()}
        return out

    def aside(self, saved, name, stamp):
        self.saved = self.rbu.backup(self.path, saved, name)

    def dump(self, table, where, c):
        import engine
        return [{k: engine._cell(v) for k, v in dict(r._mapping).items()}
                for r in self.run(f"SELECT * FROM {table} WHERE {where}", c=c).fetchall()] if table in self.has else []

    def put(self, table, row):
        import engine
        self.run(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join(':' + c for c in row)})",
                 **{c: engine._uncell(v) for c, v in row.items()})

    def gave(self, row):
        return self.marks(row["id"])

    def marks(self, c):
        return list(self.run("SELECT rating, color_id FROM content WHERE content_id = :c", c=c).fetchone())

    def write(self, lists):
        for i, order in lists.items():
            self.run("DELETE FROM playlist_content WHERE playlist_id = :p", p=int(i))
            for n, k in enumerate(order, 1):
                self.run("INSERT INTO playlist_content (playlist_id, content_id, sequenceNo) VALUES (:p, :c, :n)",
                         p=int(i), c=self.rows[k]["id"] if k in self.rows else int(k[1:]), n=n)

    def fold(self, moves, alike=()):
        moves = [(e, k) for e, k in moves if e in self.rows]
        was, rows, lists, run = self.touched(moves), dict(self.rows), dict(self.lists), self.run
        out = self.part(moves, was)
        for i in out["keepers"].values():
            i["was"] = self.marks(i["id"])
        for e, k in moves:
            c, to = self.rows[e]["id"], self.rows[k]["id"]
            row = {"key": e, "keeper": k, "id": c, "tables": {t: self.dump(t, "content_id = :c", c) for t in self.TABLES}}
            row["tables"]["recommendedLike"] = self.dump("recommendedLike", "content_id_1 = :c OR content_id_2 = :c", c)
            if "myTag_content" in self.has:
                row["tags"] = [t for (t,) in run(
                    "SELECT myTag_id FROM myTag_content WHERE content_id = :e AND myTag_id NOT IN "
                    "(SELECT myTag_id FROM myTag_content WHERE content_id = :k)", e=c, k=to).fetchall()]
                for t in row["tags"]:
                    run("INSERT INTO myTag_content (myTag_id, content_id) VALUES (:t, :k)", t=t, k=to)
            if "history_content" in self.has:  # (what was played stays played: the same place, the copy that stays)
                run("UPDATE history_content SET content_id = :k WHERE content_id = :e", k=to, e=c)
            for col in ("rating", "color_id"):
                run(f"UPDATE content SET {col} = (SELECT {col} FROM content WHERE content_id = :e) WHERE content_id = "
                    f":k AND coalesce({col}, 0) = 0", k=to, e=c)
            for t in self.TABLES:
                t in self.has and run(f"DELETE FROM {t} WHERE content_id = :e", e=c)
            if "recommendedLike" in self.has:
                run("DELETE FROM recommendedLike WHERE content_id_1 = :e OR content_id_2 = :e", e=c)
            out["rows"].append(row)
        self.write({i: fold(o, moves) for i, o in was.items()})
        for i in out["keepers"].values():
            i["now"] = self.marks(i["id"])
        self.dirty = bool(moves)
        self.expect(set(rows) - {e for e, _ in moves}, {i: fold(o, moves) if i in was else o for i, o in lists.items()})
        return out

    def unfold(self, part, back, given):
        now_of, run = self.now_of(part), self.run
        want, rows = self.wanted(part, back, now_of), dict(self.rows)
        for r in reversed(part["rows"]):
            if r["key"] not in back or r["key"] in rows:
                continue
            c = given(r["key"], r["id"])
            keeper = rows.get(now_of[r["keeper"]], {}).get("id")
            for t, all_ in r["tables"].items():
                for x in all_ if t in self.has else ():
                    if t == "history_content":
                        run("UPDATE history_content SET content_id = :c WHERE history_id = :h AND sequenceNo IS :n AND "
                            "content_id = :k", c=c, h=x["history_id"], n=x["sequenceNo"], k=keeper)
                        continue
                    if t == "recommendedLike":
                        x = {a: c if a in ("content_id_1", "content_id_2") and v == r["id"] else v for a, v in x.items()}
                        if not all(i == c or any(o["id"] == i for o in rows.values())
                                   for i in (x["content_id_1"], x["content_id_2"])):
                            continue
                    else:
                        x = dict(x, content_id=c)
                    if t == "cue" and run("SELECT 1 FROM cue WHERE cue_id = :i", i=x["cue_id"]).fetchone():
                        x = {a: v for a, v in x.items() if a != "cue_id"}  # (its number was given out since)
                    self.put(t, x)
            for t in r.get("tags", ()):
                run("DELETE FROM myTag_content WHERE myTag_id = :t AND content_id = :k", t=t, k=keeper)
            rows[r["key"]] = self.rows[r["key"]] = {"id": c}
        for k, i in part["keepers"].items():
            c = rows.get(now_of[k], {}).get("id")
            if c is not None and self.marks(c) == i["now"] and all(e in back for e, o in part["moves"] if o == k):
                run("UPDATE content SET rating = :r, color_id = :o WHERE content_id = :c", r=i["was"][0], o=i["was"][1],
                    c=c)
        lists = {**self.lists, **want}
        self.write({i: o for i, o in want.items() if o != self.lists.get(i, [])})
        self.dirty = True
        self.expect(rows, lists)

    def keep(self):
        self.db.session.commit()

    def back(self):
        if self.db:
            self.db.session.rollback()
        self.close()
        if self.tried:
            self.rbu.restore(self.saved, self.path)

    def close(self):
        if self.db:
            self.db.close()
            self.db = None


class Older(Library):
    name = "export.pdb"

    def __init__(self, dir, usb, path, look=False):
        self.path = path
        self.first = self.version()
        self.data = self.first[0]
        self.read()

    def version(self):
        with open(self.path, "rb") as f:
            return (f.read(),)

    def read(self):
        p = pdb.Pdb(self.data)
        self.rows, self.twice, at = {}, set(), {}
        for _, _, at_, t, path in pdb.tracks(p):
            k = low(path) if path else f"#{t}"
            if k in self.rows:
                self.twice.add(k)
                k = f"#{t}"
            text = lambda n: nfc(pdb.read(p.d, at_ + p.u16(at_ + 0x5E + 2 * n))[0])
            edits = text(3)  # (a number as text; None where rekordbox left it out)
            self.rows[k] = {"id": t, "title": text(17), "anlz": text(14), "edits": int(edits) if edits.isdigit() else None,
                            "marks": (p.d[at_ + 0x59], p.d[at_ + 0x58])}
            at[t] = k
        self.names = {str(i): r["name"] for i, r in pdb.tree(p).items() if not r["folder"]}
        self.lists = {str(i): [at.get(r[1], f"#{r[1]}") for r in sorted(rows)] for i, rows in pdb.entries(p).items()}

    def gave(self, row):
        return row["marks"]

    def aside(self, saved, name, stamp):
        self.saved = os.path.join(saved, f"export-{name}-{stamp}.pdb")
        shutil.copy2(self.path, self.saved)

    def write(self, p, lists):
        there = pdb.entries(p)
        for i, order in lists.items():
            old = sorted(there.get(int(i), []))
            for n, k in enumerate(order, 1):
                row = struct.pack("<3I", n, self.rows[k]["id"] if k in self.rows else int(k[1:]), int(i))
                if n > len(old):
                    p.add(pdb.ENTRIES, lambda shift, row=row: row)
                elif row != struct.pack("<3I", *old[n - 1][:2], int(i)):
                    p.rewrite(*old[n - 1][2:], row)
            for _, _, pg, r, _ in old[len(order):]:
                p.drop(pg, r)

    def marks(self, p, ids, to=None):
        """{one of these tracks: [its colour, its rating]}; to: these put there instead."""
        out = {}
        for pg, i, at, t, _ in list(pdb.tracks(p)):
            if t in ids:
                out[t] = list(p.d[at + 0x58:at + 0x5A])
                if to and t in to:
                    p.rewrite(pg, i, at, bytes(p.d[at:at + 0x58]) + bytes(to[t]))
        return out

    def played(self, p):
        for pg, i, at in p.rows(PLAYS) if PLAYS in p.tables else ():
            yield (pg, i, at, *struct.unpack_from("<3I", p.d, at))

    def fold(self, moves, alike=()):
        moves = [(e, k) for e, k in moves if e in self.rows]
        was, rows, lists = self.touched(moves), dict(self.rows), dict(self.lists)
        out, p = self.part(moves, was), pdb.Pdb(self.data)
        to = {self.rows[e]["id"]: (e, k, self.rows[k]["id"]) for e, k in moves}
        plays = {}
        for pg, i, at, t, h, n in list(self.played(p)):
            if t in to:
                plays.setdefault(t, []).append([h, n])
                p.rewrite(pg, i, at, struct.pack("<3I", to[t][2], h, n))
        self.write(p, {i: fold(o, moves) for i, o in was.items()})
        marks = self.marks(p, {i for e, k, i in to.values()} | set(to))
        for i in out["keepers"].values():
            i["was"] = marks[i["id"]]
        for e, k in moves:  # (its rating and colour, where the one that stays has none)
            c = self.rows[k]["id"]
            marks[c] = [a or b for a, b in zip(marks[c], marks[self.rows[e]["id"]])]
        for i in out["keepers"].values():
            i["now"] = marks[i["id"]]
        self.marks(p, set(marks), {i["id"]: i["now"] for i in out["keepers"].values() if i["now"] != i["was"]})
        for pg, i, at, t, _ in list(pdb.tracks(p)):
            if t in to:
                out["rows"].append({"key": to[t][0], "keeper": to[t][1], "id": t, "plays": plays.get(t, []),
                                    "anlz": self.rows[to[t][0]]["anlz"],
                                    "row": base64.b64encode(bytes(p.d[at:at + p.size(pg, at)])).decode()})
                p.drop(pg, i)
        self.data, self.dirty = p.done(), bool(moves)
        self.expect(set(rows) - {e for e, _ in moves}, {i: fold(o, moves) if i in was else o for i, o in lists.items()})
        return out

    def unfold(self, part, back, given):
        now_of, p = self.now_of(part), pdb.Pdb(self.data)
        want, rows = self.wanted(part, back, now_of), dict(self.rows)
        for r in part["rows"]:
            if r["key"] not in back or r["key"] in rows:
                continue
            raw, t = bytearray(base64.b64decode(r["row"])), given(r["key"], r["id"])
            struct.pack_into("<I", raw, 0x48, t)
            p.add(pdb.TRACKS, lambda shift, raw=raw: bytes(raw[:2]) + struct.pack("<H", shift) + bytes(raw[4:]))
            keeper = rows.get(now_of[r["keeper"]], {}).get("id")
            for pg, i, at, was, h, n in list(self.played(p)):
                if was == keeper and [h, n] in r["plays"]:
                    p.rewrite(pg, i, at, struct.pack("<3I", t, h, n))
            rows[r["key"]] = self.rows[r["key"]] = {"id": t}
        own = {rows[now_of[k]]["id"]: i for k, i in part["keepers"].items() if now_of[k] in rows and
               all(e in back for e, o in part["moves"] if o == k)}
        now = self.marks(p, own)
        self.marks(p, own, {t: i["was"] for t, i in own.items() if now[t] == i["now"] != i["was"]})
        lists = {**self.lists, **want}
        self.write(p, {i: o for i, o in want.items() if o != self.lists.get(i, [])})
        self.data, self.dirty = p.done(), True
        self.expect(rows, lists)

    def keep(self):
        put(self.path, self.data)

    def back(self):
        if self.tried:
            shutil.copy2(self.saved, self.path)

    def close(self):
        pass


class EngineDJ(Library):
    name = "Engine DJ"
    WITH = ("isAnalyzed", "bpm", "bpmAnalyzed", "key")  # (Track's own part of a beat grid)

    def __init__(self, dir, usb, path, look=False):
        self.dir, self.usb, self.path = dir, usb, path
        self.rows, self.lists, self.names, self.twice, self.broken = {}, {}, {}, set(), set()
        self.con = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro" if look else path, uri=look, timeout=20,
                                   isolation_level=None)
        try:
            self.con.execute("PRAGMA foreign_keys=ON")
            self.first = self.version()
            info = self.con.execute("SELECT uuid, schemaVersionMajor FROM Information").fetchone()
            if not info or info[1] != 3:
                self.why = f"this Engine library is version {info[1] if info else '?'}; The Crate knows version 3"
                return
            self.uuid = info[0]
            self.read()
        except BaseException:
            self.close()
            raise

    def version(self):
        return self.con.execute("PRAGMA data_version").fetchone()[0], seen(self.path)

    def read(self):
        import engine
        self.rows, at, was = {}, {}, self.broken
        for i, p, t in self.con.execute("SELECT id, path, title FROM Track"):
            k = low(p[3:]) if (p or "").startswith("../") and not p.startswith("../../") else f"#{i}"
            if k in self.rows:
                self.twice.add(k)
                k = f"#{i}"
            self.rows[k], at[i] = {"id": i, "title": t or ""}, k
        self.names = {str(i): t or "" for i, t in self.con.execute("SELECT id, title FROM Playlist")}
        rows, self.lists, self.broken = {}, {}, set()
        for e, i, t, u, n in self.con.execute("SELECT id, listId, trackId, databaseUuid, nextEntityId FROM PlaylistEntity"):
            rows.setdefault(str(i), {})[e] = (n, at.get(t, f"#{t}") if u == self.uuid else f"@{u}:{t}")
        for i, r in rows.items():
            order = engine.chain([(e, n) for e, (n, _) in r.items()])
            self.lists[i] = [r[e][1] for e in order]
            if i in was or [r[e][0] for e in order] != order[1:] + [0]:
                self.broken.add(i)  # (a list whose order was broken before: its songs are what is checked)

    def expect(self, rows, lists):
        self.read()
        same = lambda ls: {i: sorted(o) if i in self.broken else o for i, o in ls.items() if o}
        if set(self.rows) != set(rows) or same(self.lists) != same(lists):
            raise RuntimeError(f"{self.name} didn't read back as expected")

    def gave(self, row):
        return self.con.execute("SELECT rating FROM Track WHERE id = ?", (row["id"],)).fetchone()

    def own(self, i):
        """(the cues and loops someone set on this row, its beat grid) as Engine DJ keeps them; "" for none."""
        import cues, engine
        got = self.con.execute("SELECT quickCues, loops, beatData FROM PerformanceData WHERE trackId = ?", (i,)).fetchone()
        if not got:
            return "", ""
        qc, lp, beat = got

        def plain(b):
            try:
                return cues.unz(b)
            except (zlib.error, TypeError):
                return bytes(b or b"")
        moved = b""
        try:  # (a main cue moved by hand has no pad of its own: Engine marks it behind them)
            tail = cues.quick_parse(qc)[1] if qc else b""
            moved = tail[8:9] if len(tail) == len(cues.EMPTY_TAIL) and tail[8:9] != b"\0" else b""
        except Exception:
            pass
        some = moved or not engine.bare(qc, lp, None)
        return repr((plain(qc), bytes(lp or b""))) if some else "", repr(plain(beat)) if beat else ""

    def aside(self, saved, name, stamp):
        import engine
        self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # (its journal folded in: the one file is all of it)
        self.saved = engine.backup(self.path, saved, name)

    def begin(self):
        import engineseen
        engineseen.note(self.dir, self.usb)  # (the deck's own edits up to now: what follows is The Crate's)
        self.loose = len(self.con.execute("PRAGMA foreign_key_check").fetchall())
        self.con.execute("BEGIN IMMEDIATE")

    def fold(self, moves, alike=()):
        import engine, engineseen
        moves = [(e, k) for e, k in moves if e in self.rows]
        was, rows, lists, self.seen = self.touched(moves), dict(self.rows), dict(self.lists), {}
        out = {**self.part(moves, was), "uuid": self.uuid}
        if not moves:
            return out
        self.begin()
        seen = engineseen.times(self.dir, self.uuid)
        for e, k in moves:
            i, to = self.rows[e]["id"], self.rows[k]["id"]
            more = e in alike and [bool(x) for x in self.own(i)] > [bool(x) for x in self.own(to)]
            r = engine._fold(self.con, self.uuid, i, to)
            out["rows"].append({"key": e, "keeper": k, **r, "seen": seen.get(i)})
            if more and r["perf"]:  # (the very same sound: its cues and grid are right for the copy that stays)
                out["rows"][-1]["had"] = self.cells(to, r) | {"seen": seen.get(to)}
                self.give(to, r)
                self.seen[to] = seen.get(i)
        self.dirty = True
        self.expect(set(rows) - {e for e, _ in moves}, {i: fold(o, moves) if i in was else o for i, o in lists.items()})
        return out

    def cells(self, i, like):
        """A row's cues, grid and what goes with them, in the shape engine._fold() keeps (like: one of those)."""
        import engine
        cell = lambda q, cols: next(({c: engine._cell(v) for c, v in zip(cols, r)} for r in self.con.execute(
            f"SELECT {', '.join(cols)} FROM {q} = ?", (i,))), None)
        return {"perf": cell("PerformanceData WHERE trackId", list(like["perf"])),
                "track": cell("Track WHERE id", [c for c in self.WITH if c in like["track"]])}

    def give(self, i, r):
        """Those of r, on the row i."""
        import engine
        cols = {c: engine._uncell(v) for c, v in (r["perf"] or {}).items() if c != "trackId"}
        if cols:
            self.con.execute(f"INSERT INTO PerformanceData (trackId, {', '.join(cols)}) VALUES (?{', ?' * len(cols)}) "
                             f"ON CONFLICT(trackId) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in cols)}",
                             (i, *cols.values()))
        else:
            self.con.execute("DELETE FROM PerformanceData WHERE trackId = ?", (i,))
        have = [c for c in self.WITH if c in r["track"]]
        self.con.execute(f"UPDATE Track SET {', '.join(c + '=?' for c in have)} WHERE id=?",
                         (*[engine._uncell(r["track"][c]) for c in have], i))

    def order(self, i, want):
        """A list's own entries put in this order."""
        at = {r["id"]: k for k, r in self.rows.items()}
        ents = {at.get(t, f"#{t}") if u == self.uuid else f"@{u}:{t}": e for e, t, u in self.con.execute(
            "SELECT id, trackId, databaseUuid FROM PlaylistEntity WHERE listId = ?", (int(i),))}
        if set(ents) == set(want) and len(ents) == len(want):
            for k, n in zip(want, want[1:] + [None]):
                self.con.execute("UPDATE PlaylistEntity SET nextEntityId = ? WHERE id = ?", (ents.get(n, 0), ents[k]))

    def unfold(self, part, back, given):
        import engine
        self.seen = {}
        if part.get("uuid") != self.uuid:  # (another library was made on the stick since)
            return
        now_of = self.now_of(part)
        want, rows, lists = self.wanted(part, back, now_of), dict(self.rows), dict(self.lists)
        self.begin()
        for r in reversed(part["rows"]):
            if r["key"] in back:
                there = r["key"] in rows
                i = engine._put_back(self.con, self.uuid, dict(
                    r, crate=rows.get(now_of[r["keeper"]], {}).get("id", -1),
                    places=[p for p in r["places"] if str(p["list"]) in want]),
                                     onto=rows[r["key"]]["id"] if there else None)
                rows[r["key"]] = {"id": i}
                if not there:
                    self.seen[i] = r.get("seen")
                    to, held = rows.get(now_of[r["keeper"]], {}).get("id"), ("beatData", "quickCues", "loops")
                    now = to and r.get("had") and self.cells(to, r)["perf"]
                    if now and all(now.get(c) == r["perf"].get(c) for c in held):  # (his own since the merge stay)
                        self.give(to, r["had"])
                        self.seen[to] = r["had"].get("seen")
        self.read()
        for i, o in want.items():
            if self.lists.get(i, []) != o and i not in self.broken:
                self.order(i, o)
        self.dirty = True
        self.expect(rows, {**lists, **want})

    def keep(self):
        import engineseen
        if len(self.con.execute("PRAGMA foreign_key_check").fetchall()) > self.loose:
            raise sqlite3.DatabaseError("the change to Engine DJ's library didn't add up")
        self.con.execute("COMMIT")
        if self.con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("Engine DJ's library didn't pass its check")
        if self.seen:  # (The Crate's own write: never taken for a cue he just set on the deck)
            engineseen.ours(self.dir, self.usb, list(self.seen), at={i: t for i, t in self.seen.items() if t is not None})

    def back(self):
        import engine
        if self.con and self.con.in_transaction:
            self.con.execute("ROLLBACK")
        self.close()
        if self.tried:
            engine.restore(self.saved, self.path)  # (the sqlite way: a -wal beside it is never deleted or read over)

    def close(self):
        if self.con:
            self.con.close()
            self.con = None


def serato_split(data, where):
    """A crate's or database V2's bytes as [(name, body, the song's key or None)]."""
    import serato
    out = []
    for name, body in serato.fields(data):
        got = [v.decode("utf-16-be", "replace") for k, v in serato.fields(body) if k == where] if name == "otrk" else []
        out.append((name, body, low(got[0]) if got else None))
    if b"".join(serato.field(n, b) for n, b, _ in out) != data:
        raise RuntimeError("a Serato file couldn't be read whole")
    return out


def serato_merge(data, moves, where, names):
    """A crate or database V2 with each extra's place given to the copy that stays (names: {key: its path})."""
    import serato
    got = serato_split(data, where)
    held = [(i, k) for i, (_, _, k) in enumerate(got) if k is not None]
    now = {held[n][0]: k for n, k in places([k for _, k in held], moves)}
    out = b""
    for i, (name, body, k) in enumerate(got):
        if k is not None and i not in now:
            continue
        if k is not None and now[i] != k:
            body = b"".join(serato.field(a, serato.text(names[now[i]]) if a == where else v)
                            for a, v in serato.fields(body))
        out += serato.field(name, body)
    return out


class Serato(Library):
    name = "Serato"
    rows, twice = {}, set()  # (a crate names its songs by their place: there is no row to give up)

    def __init__(self, dir, usb, path, look=False):
        self.path, self.new = path, {}
        self.first = self.version()
        self.data = self.first[0]
        self.read()

    def version(self):
        def stop(e):  # (a folder that can't be read, or a USB taken out, is never "no crates")
            raise e
        out = {}
        for r, _, fs in os.walk(self.path, onerror=stop):
            for f in fs:
                if (f.endswith(".crate") or f == "database V2") and not f.startswith("._"):
                    with open(os.path.join(r, f), "rb") as h:
                        out[os.path.relpath(os.path.join(r, f), self.path)] = h.read()
        return (out,)

    def where(self, i):
        return "pfil" if os.path.basename(i) == "database V2" else "ptrk"

    def read(self):
        self.lists = {i: [k for _, _, k in serato_split(self.new.get(i, d), self.where(i)) if k is not None]
                      for i, d in self.data.items()}
        self.names = {i: i for i in self.data}

    def aside(self, saved, name, stamp):
        self.saved = os.path.join(saved, f"serato-{name}-{stamp}")
        for i, d in self.data.items():
            os.makedirs(os.path.dirname(os.path.join(self.saved, i)), exist_ok=True)
            with open(os.path.join(self.saved, i), "wb") as f:
                f.write(d)

    def part(self, moves, was):
        return {"rows": [], "lists": was, "names": {i: i for i in was}, "moves": moves,
                "keepers": {}, "kept": {}}

    def fold(self, moves, alike=()):
        was, lists = self.touched(moves), dict(self.lists)
        out, gone = self.part(moves, was), {e for e, _ in moves}
        for i in was:
            self.new[i] = serato_merge(self.data[i], moves, self.where(i), self.paths)
            out["kept"][i] = {k: base64.b64encode(b).decode() for _, b, k in serato_split(self.data[i], self.where(i))
                              if k in gone}
        self.dirty = bool(was)
        self.expect((), {i: fold(o, moves) if i in was else o for i, o in lists.items()})
        return out

    def unfold(self, part, back, given):
        import serato
        want, lists = self.wanted(part, back, {}), dict(self.lists)
        for i, order in want.items():
            if i not in self.data or order == self.lists[i]:
                continue
            got = serato_split(self.data[i], self.where(i))
            have = {k: b for _, b, k in got if k is not None}
            have.update({k: base64.b64decode(b) for k, b in part["kept"].get(i, {}).items() if k not in have})
            first = next((n for n, g in enumerate(got) if g[2] is not None), len(got))
            songs = [("otrk", have[k], k) for k in order]
            rest = got[:first] + songs + [g for g in got[first:] if g[2] is None]
            self.new[i] = b"".join(serato.field(n, b) for n, b, _ in rest)
            lists[i] = order
        self.dirty = True
        self.expect((), lists)

    def keep(self):
        for i, d in self.new.items():
            put(os.path.join(self.path, i), d)

    def back(self):
        for i in self.new if self.tried else ():
            shutil.copy2(os.path.join(self.saved, i), os.path.join(self.path, i))

    def close(self):
        pass


def put(path, data):
    """A library's file written whole beside the old one, then in its place. One that can't be (the USB is full) leaves
    nothing beside it."""
    tmp = path + ".crate-tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


class Decks:
    """Every deck library on one USB, read together and written as one: all of them, or none. look: only read."""

    def __init__(self, dir, usb, look=False):
        self.dir, self.usb, self.all, self.why = dir, usb, [], ""
        for kind, path in zip((Rekordbox, Older, EngineDJ, Serato), files(usb)):
            if os.path.exists(path):
                try:
                    self.all.append(kind(dir, usb, path, look))
                    self.why = self.why or self.all[-1].why
                except Exception as e:  # (one that can't be read whole: nothing is written in any)
                    self.why = self.why or f"{kind.name}'s library couldn't be read ({e or type(e).__name__})"

    def __getitem__(self, name):
        return next((l for l in self.all if l.name == name), None)

    def held(self, key):
        """In how many libraries a song has its row, and the most playlists it is in in one of them."""
        return (sum(key in l.rows for l in self.all),
                max((sum(key in o for o in l.lists.values()) for l in self.all if l.name != "Serato"), default=0))

    def unfit(self, e, k):
        """Why the song e can't pass to k in every library ("" when it can)."""
        shown = {"rekordbox": "rekordbox (newest decks)", "export.pdb": "rekordbox (older decks)"}
        said = lambda ls, what: f"{' and '.join(shown.get(l, l) for l in ls)} list{'s' if len(ls) == 1 else ''} {what}" \
            if ls else ""
        return said([l.name for l in self.all if e in l.rows and k not in l.rows], "only this copy") or \
            said([l.name for l in self.all if {e, k} & l.twice], "it twice")

    def still(self, aside=False):
        """Raises Refused unless every library may be written now, and is as it was read."""
        why = open_now() or next((f"{'rekordbox' if l.name == 'export.pdb' else l.name}'s library changed meanwhile: "
                                  "try again" for l in self.all if l.changed(aside)), "")
        if why:
            raise Refused(why)

    def write(self, change, kept=None):
        """change(library) for each one, kept only once every one reads back right (kept(what they returned), if
        given, just before); else each is as it was, or put back from its copy (Halfway: one couldn't be)."""
        self.still()
        saved, name = os.path.join(self.dir, SAVED), os.path.basename(self.usb.rstrip("/"))
        os.makedirs(saved, exist_ok=True)
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
        while any(stamp in f for f in os.listdir(saved)):  # (two in one second: never over an earlier copy)
            stamp, n = time.strftime("%Y%m%d-%H%M%S") + f"-{n + 1}", n + 1
        for l in self.all:
            l.aside(saved, name, stamp)
        try:
            parts = {l.name: change(l) for l in self.all}
            if kept:
                kept(parts)
            self.still(aside=True)
            for l in self.all:
                if l.dirty:
                    l.tried = True
                    l.keep()
        except BaseException:
            bad = []
            for l in self.all:
                try:
                    l.back()
                except Exception as e:  # (the others are put back all the same)
                    if l.tried:  # (else it was never kept: it is as it was)
                        bad.append(f"{l.name} ({e})")
            if bad:
                raise Halfway(f"couldn't be put back: {', '.join(bad)}; the copies are in {saved}")
            raise
        return parts

    def close(self):
        for l in self.all:
            l.close()


# ---- making them one ----

@contextlib.contextmanager
def held(dir, what, out):
    """The decks' lock, with no DJ app open; False (out["why"] says why) when it can't be now."""
    lock = None
    try:  # (re-entrant: under health.py's own hold of it this never waits on itself; decklock.py)
        lock = decklock.acquire(os.path.join(dir, ".dj.lock"), exclusive=True, what=what)
        out["why"] = open_now()
    except decklock.Busy as e:
        out["why"] = e.why
    try:
        yield not out["why"]
    finally:
        if lock is not None:
            decklock.release(lock)


def look(decks, path):
    """What this copy holds, and where it is listed (choose())."""
    k, usb = low(path[len(decks.usb):]), decks.usb
    rb, old, eng = decks["rekordbox"], decks["export.pdb"], decks["Engine DJ"]
    row = rb.rows.get(k) if rb else None
    anlz = (row or old and old.rows.get(k) or {}).get("anlz")  # (an older stick has the older library alone)
    cues, grid, unread = anlz_read(usb, anlz) if anlz else (set(), b"", False)
    beat = eng.own(eng.rows[k]["id"]) if eng and k in eng.rows else ("", "")
    n, lists = decks.held(k)
    own = serato_own(path)[0]
    return {"cues": frozenset(cues | (rb.cues(row["id"]) if row else set())), "grid": grid, "engine": beat[0],
            "beat": beat[1], "serato": own, "in": n, "lists": lists, "unread": unread or own == UNSURE}


def clash(decks, extra, keeper, have):
    """Why both have to stay: a rating or colour given to each, and not the same ("" when none is: an empty one is
    filled in). Asked last, of a pair that may go otherwise. have: what each copy that stays has by then, with what
    the others that go to it gave it."""
    e, k = (low(p[len(decks.usb):]) for p in (extra, keeper))
    now = have.get(k) or {l.name: l.marked(k) for l in decks.all}
    more = {l.name: l.marked(e) for l in decks.all}
    for name, all_ in more.items():
        for what, v in all_.items():
            if now[name].get(what, v) != v:
                return f"the copies have different {what}"
    if serato_colour(extra) not in ("", serato_colour(keeper)):  # (kept in the file itself: never written into another)
        return "the copies have different colours"
    have[k] = {name: {**more[name], **now[name]} for name in now}
    return ""


def copies(decks, group):
    """Of files with the very same sound: ([(the one that goes, the one that stays)], [(one that can't, why)])."""
    key = lambda p: low(p[len(decks.usb):])
    stay, why = choose({p: look(decks, p) for p in group}) if len({key(p) for p in group}) == len(group) else \
        (None, "they are one file")
    if stay is None:
        return [], [(p, why) for p in group[1:]]
    said = {p: decks.unfit(key(p), key(stay)) for p in group if p != stay}
    return [(p, stay) for p, why in said.items() if not why], [(p, why) for p, why in said.items() if why]


def seen(p):
    """What a file is known by from one moment to the next, as finely as the USB keeps it."""
    try:
        s = os.stat(p)
        return s.st_size, s.st_mtime_ns
    except OSError:
        return None


def merge(dir, usb, pairs, check, alike=(), who=None, begun=None):
    """pairs: [(extra, keeper)] (absolute paths) a person asked to make one; check(decks, extra, keeper): why this one
    may not be, "" when it may, asked just before anything is written; alike: the extras that are the very same sound
    as their keeper (read once more right before each goes); who: the stick they are on (usbsongs.ident());
    begun(its Undo): called just before the first library is written. Returns {"done": [(extra, keeper)], "unsure":
    [(file, why)], "why": "", "undo": its Undo's name}: why says why nothing was written at all, or (with an undo)
    that it stopped partway. It raises only when every library is as it was."""
    import place
    import usb_tidy
    import usbsongs
    out, who = {"done": [], "unsure": [], "why": "", "undo": ""}, who or usbsongs.ident(usb)
    other = lambda: pulled(usb, who)
    with held(dir, "Making a song twice on the USB one", out) as ok:
        if not ok or not pairs:
            return out
        decks, key = Decks(dir, usb), lambda p: low(p[len(usb):])
        try:
            out["why"] = decks.why
            go, was, have, stays = [], {}, {}, {key(k) for _, k in pairs}
            for e, k in pairs if not decks.why else ():
                was[e] = seen(e), seen(k)
                why = check(decks, e, k) or decks.unfit(key(e), key(k)) or \
                    ("another copy points at it" if key(e) in stays or key(e) in {key(x) for x, _ in go} else "") or \
                    clash(decks, e, k, have)
                if why:
                    out["unsure"].append((e, why))
                else:
                    go.append((e, k))
            same = lambda e, k: None not in was[e] and was[e] == (seen(e), seen(k))
            out["unsure"] += [(e, CHANGED) for e, k in go if not same(e, k)]
            go = [(e, k) for e, k in go if same(e, k)]
            if other():
                out.update(unsure=[], why="this is another USB now")
                return out
            if not go:
                return out
            moves, twins = [(key(e), key(k)) for e, k in go], {key(e) for e in alike}
            if decks["Serato"]:
                decks["Serato"].paths = {key(k): nfc(k[len(usb):]).lstrip("/") for _, k in go}
            keep = Undo.fresh(dir, usb, go)

            def kept(parts):
                keep.start(parts)
                if begun:
                    begun(keep)
            try:
                decks.write(lambda l: l.fold(moves, twins), kept)
            except Halfway as x:  # (some libraries point at the copy that stays, some don't: both files are there)
                print(x, file=sys.stderr)
                out.update(unsure=[], why=PARTWAY, undo=keep.name)
                return out
            except Refused as x:
                keep.drop()
                out.update(unsure=[], why=str(x))
                return out
            except BaseException:
                keep.drop()
                raise
            out["undo"], stay, home = keep.name, {}, place.folder(usb, dir)
            try:
                for e, k in go:  # only now: the libraries point at the copy that stays
                    if other():  # (nothing more is touched: what is left is put back with Undo)
                        stay.update({x: OUT for x, _ in go if x not in dict(out["done"])})
                        break
                    fit = same(e, k) and (key(e) not in twins or same_sound(e, k))
                    to = fit and usb_tidy.trash(*((home, e, dir) if e.startswith(home + "/") else
                                                (os.path.join(usb, "PIONEER"), e)), at=lambda to, e=e: keep.going(e, to))
                    if to:
                        out["done"].append((e, k))
                        keep.trashed(e[len(usb):], to[len(usb):])
                    else:
                        stay[e] = "it couldn't be moved" if fit else CHANGED
            except Exception as x:  # (every library is right: the rest of the files, or their rows, are left to Undo)
                print(f"{type(x).__name__}: {x}", file=sys.stderr)
                out["why"] = PARTWAY
                return out
            finally:
                with contextlib.suppress(OSError):  # (what going() wrote down holds the same)
                    keep.save()
            out["unsure"] += list(stay.items())
            if stay and not other():  # (their rows and places back, as if they had never been in it)
                decks.close()
                try:
                    decks = Decks(dir, usb)
                    if decks.why:
                        raise RuntimeError(decks.why)
                    put_back(decks, keep.d["parts"], {key(e) for e in stay})
                except Exception:  # (the Undo keeps them all: it brings these back too)
                    out["unsure"] = [(e, w + ("; press Undo to put its places back" if e in stay else ""))
                                     for e, w in out["unsure"]]
                else:
                    keep.without({key(e) for e in stay})
                    out["undo"] = keep.name if out["done"] else ""
            return out
        finally:
            decks.close()


CHANGED = "it changed since the last check"


def same_sound(a, b):
    import samesound
    try:
        return samesound.prints(a)[0] == samesound.prints(b)[0]
    except (OSError, ValueError):
        return False


# ---- Undo ----

class Undo:
    """What a merge took away, kept until it is put back or the USB's Trash is emptied:
    {"usb", "label", "when", "pairs": [{"extra", "keeper", "trash"}] (places on the USB; "back": its Undo was begun),
    "parts": {library: ...}}. Beside it while the files move, a line for each place in the Trash (going()): a merge cut
    short left those."""

    def __init__(self, dir, name):
        self.path, self.name, self.d = os.path.join(dir, SAVED, name), name, {}

    @classmethod
    def fresh(cls, dir, usb, go):
        import usbsongs
        n, name = 1, f"undo-{time.strftime('%Y%m%d-%H%M%S')}.json"
        while os.path.exists(os.path.join(dir, SAVED, name)):
            name, n = f"undo-{time.strftime('%Y%m%d-%H%M%S')}-{n + 1}.json", n + 1
        me = cls(dir, name)
        me.usb, me.d = usb, {"usb": usbsongs.ident(usb), "label": os.path.basename(usb.rstrip("/")), "when": time.time(),
                             "pairs": [{"extra": e[len(usb):], "keeper": k[len(usb):], "trash": ""} for e, k in go]}
        return me

    @classmethod
    def load(cls, dir, name):
        me = cls(dir, os.path.basename(name))
        try:
            with open(me.path) as f:
                me.d = json.load(f)
        except (OSError, ValueError):
            pass
        if not isinstance(me.d, dict) or not me.d.get("pairs"):
            return None
        with contextlib.suppress(OSError), open(me.path + ".going") as f:
            for line in f:
                with contextlib.suppress(ValueError):  # (the last one may be cut short: its file never moved)
                    e, to = json.loads(line)
                    me.trashed(e, to)
        return me

    def start(self, parts):
        self.d["parts"] = parts
        self.save()

    def save(self):
        with open(self.path + ".tmp", "w") as f:
            f.write(json.dumps(self.d))
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.path + ".tmp", self.path)
        self.gone(".going")

    def drop(self):
        self.gone("")
        self.gone(".going")

    def gone(self, end):
        if os.path.exists(self.path + end):
            os.remove(self.path + end)

    def without(self, keys):
        """These were put back already: no longer in it."""
        self.d["pairs"] = [p for p in self.d["pairs"] if low(p["extra"]) not in keys]
        for part in filter(None, self.d["parts"].values()):
            part["moves"] = [m for m in part["moves"] if m[0] not in keys]
            part["rows"] = [r for r in part["rows"] if r["key"] not in keys]
        self.save() if self.d["pairs"] else self.drop()

    def begun(self, pairs, on=True):
        """These are about to be put back (on False: they weren't after all)."""
        for p in pairs:
            p.pop("back", None)
            p.update({"back": True} if on else {})
        self.save()

    def going(self, extra, to):
        """This file is about to move there."""
        with open(self.path + ".going", "a") as f:
            f.write(json.dumps([extra[len(self.usb):], to[len(self.usb):]]) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def trashed(self, extra, to):
        for p in self.d["pairs"]:
            if p["extra"] == extra:
                p["trash"] = to


def there(usb, pairs):
    """One of these files is still there: in the Trash, or in its own place (never moved, or an Undo cut short had
    put it back)."""
    return any(os.path.isfile(usb + x) for p in pairs for x in (p["trash"], p["extra"]) if x)


def half(p):
    """This one may be listed by some libraries and not by others, or by none: its file never went to the Trash, or
    was on its way back. Only its Undo knows its row and its places."""
    return not p["trash"] or bool(p.get("back"))


def cut(usb, p):
    """Its merge (or that one's Undo) stopped partway: its file is still, or again, in its own place."""
    return half(p) and os.path.isfile(usb + p["extra"]) and not (p["trash"] and os.path.isfile(usb + p["trash"]))


def needed(usb, pairs):
    """This Undo is kept: a file of it is there, or one that was moved elsewhere has its places here alone."""
    return there(usb, pairs) or any(half(p) for p in pairs)


def pulled(usb, who):
    """Is the stick known as who (usbsongs.ident()) out by now, or another one in its place? (One without The Crate's
    folder is known by its name alone, in or out.)"""
    import usbsongs
    return usbsongs.ident(usb) != who or not os.path.isdir(usb)


def standing(dir, usb, clear=False):
    """The Undos of this USB that are still needed(), newest first. clear: the others (the USB's Trash was emptied) are
    no longer kept."""
    import usbsongs
    try:
        names = [f for f in os.listdir(os.path.join(dir, SAVED)) if f.startswith("undo-") and f.endswith(".json")]
    except OSError:
        return []
    out = []
    for u in (Undo.load(dir, n) for n in names):
        if u and u.d.get("usb") == usbsongs.ident(usb):
            if needed(usb, u.d["pairs"]):
                out.append(u)
            elif clear and not pulled(usb, u.d["usb"]):  # (still in: they are gone, not out of reach)
                u.drop()
    return sorted(out, key=lambda u: -u.d["when"])


def analysis_kept(dir, usb, clear=False):
    """The analysis files (without their ending) a standing Undo still needs: never cleared as nobody's."""
    rows = lambda u, name: (u.d["parts"].get(name) or {}).get("rows", ())  # (an older stick has export.pdb alone)
    return {nfc(usb + a[:-4]).casefold() for u in standing(dir, usb, clear) for a in
            [c.get("analysisDataFilePath") for r in rows(u, "rekordbox") for c in r["tables"]["content"]] +
            [r["anlz"] for r in rows(u, "export.pdb")] if a}


def put_back(decks, parts, keys):
    """The rows and places these extras had, in every library again (parts: an Undo's)."""
    used, got = {0: {""}}, {}
    for l in decks.all:
        for q, r in l.rows.items() if l.name in ("rekordbox", "export.pdb") else ():
            used.setdefault(r["id"], set()).add(q)

    def given(key, was):  # (rekordbox's two libraries give a song the same number: one may still have its row)
        if key not in got:
            got[key] = was if used.get(was, {key}) == {key} else max(used) + 1
            used.setdefault(got[key], set()).add(key)
        return got[key]
    if keys:
        decks.write(lambda l: parts.get(l.name) and l.unfold(parts[l.name], keys, given))


def undo(dir, usb, name):
    """Puts back what a merge made one: each file from the USB's Trash, its row, its playlist places. Returns {"back":
    [file], "gone": [file] (no longer in the Trash), "why"}, and "away": [file] when one that never went there isn't in
    its place either. Its Undo is kept for those, and unless every other one is back or gone."""
    import place
    import usb_tidy
    import usbcopy
    import usbsongs
    out = {"back": [], "gone": [], "why": ""}
    with held(dir, "Putting the older copies back", out) as ok:
        if not ok:
            return out
        u = Undo.load(dir, name)
        if not u or u.d.get("usb") != usbsongs.ident(usb):
            out["why"] = "that merge was on another USB" if u else "its Undo is no longer kept"
            return out
        moved, back, away, new, decks = [], [], [], [], None
        out_ = lambda: pulled(usb, u.d["usb"])

        def still():
            if out_():
                raise RuntimeError(OUT)

        def move(a, b):
            os.makedirs(os.path.dirname(b), exist_ok=True)
            usb_tidy.rename(a, b)
            if os.path.isfile(usb_tidy.shadow(a)):
                usb_tidy.rename(usb_tidy.shadow(a), usb_tidy.shadow(b))
        try:
            decks = Decks(dir, usb)
            if decks.why:
                raise RuntimeError(decks.why)
            for p in u.d["pairs"]:
                if os.path.lexists(usb + p["extra"]) or p["trash"] and os.path.isfile(usb + p["trash"]):
                    back.append(p)
                    continue
                still()  # (nothing is there with the USB out: that isn't gone)
                away.append(p) if half(p) else out["gone"].append(usb + p["extra"])
            new = [p for p in back if not p.get("back")]
            u.begun(new)  # (before anything moves: cut short from here on, only this Undo knows their places)
            for at, bin_ in ((usb + p["extra"], usb + p["trash"]) for p in back):
                if not os.path.lexists(at):
                    moved.append((bin_, at))
                    move(bin_, at)
            still()
            put_back(decks, u.d["parts"], {low(p["extra"]) for p in back})
        except Halfway as e:  # (some libraries list them again: the files stay, and its Undo with them)
            print(e, file=sys.stderr)
            out.update(back=[], gone=[], why=PARTWAY + " again")
            return out
        except BaseException as e:
            out.update(back=[], gone=[], why=OUT if out_() else str(e) or type(e).__name__)
            try:
                for a, b in reversed(moved):
                    if os.path.lexists(b) or out_():
                        move(b, a)
            except OSError:
                out["why"] = PARTWAY + " again"
            else:
                with contextlib.suppress(OSError):
                    new and u.begun(new, False)
            if not isinstance(e, Exception):
                raise
            return out
        finally:
            decks and decks.close()
        out["back"], home = [usb + p["extra"] for p in back], place.folder(usb, dir)
        try:
            for p in out["back"]:
                if p.startswith(home + "/"):
                    usbcopy.back(dir, home, p)
            still()
        except (OSError, RuntimeError) as e:  # (its Undo stays: pressed again it finds each one back, and ends)
            print(e, file=sys.stderr)
            out.update(back=[], gone=[], why=PARTWAY + " again")
            return out
        u.without({low(p["extra"]) for p in u.d["pairs"] if p not in away})  # (back, or its file is gone for good)
        return out | ({"away": [usb + p["extra"] for p in away]} if away else {})
