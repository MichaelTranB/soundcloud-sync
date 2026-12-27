#!/usr/bin/env python3
"""The same song twice (twins.json): one file, every playlist it was on pointing at it, the other copy in the Trash.

The same song can come in twice: a SoundCloud playlist track and a Spotify Liked Song, or a FLAC and an MP3 of one
release. Two files are the same song when their titles agree once the guests ("feat. X", "with Y") are left out,
they name the same version ("X Remix" in either way of writing it), they share an artist, and their lengths are
within a second. Within 3 seconds, or when the one that would go is the artist's own upload, it is a question on the
song's row ("Same song as ...? Listen to the other · Yes, make one · No, keep both"), asked once.

A pair whose names say different versions ("Instrumental", "Extended Mix"), or whose copy that would go has cues
you set yourself, is a question too.

The file kept is the best one: lossless first, then the higher bitrate, then the artist's own upload, then the one
here longest (likely already cued on the decks). The other goes to the Trash (never deleted), off the USB
(usb-thrown.tsv), and out of rekordbox on this Mac (dj.forget). Its record of where it came from stays, so it is
never fetched again; dj.library() reads twins.json so the kept file sits on both playlists (the SoundCloud one and
Liked Songs). Undo brings the other copy back from the Trash and the pair is never merged again.

Usage: twins.py run DIR SRC          find and merge (dj.py runs it each time)
       twins.py look DIR SRC         what would happen, nothing touched
       twins.py undo DIR SRC REL     the merged-away copy REL comes back
"""
import contextlib, json, os, re, sys, time, unicodedata

import freedl
import soulseek

FILE = "twins.json"  # {"merged": [{keep, gone, link, trash, size, at}], "ask": [{a, b, why}], "no": [[a, b]], "yes": [[a, b]]}
SURE, NEAR = 1.0, 3.0  # seconds apart: the same song for sure, or a question
LOSSLESS = (".flac", ".aiff", ".aif", ".wav")
GUESTS = re.compile(r"\s*[\(\[](?:feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]", re.I)
COPY = re.compile(r" \(download(?: \d+)?\)$")
TAIL = re.compile(r"\s+-\s+(.+)$")  # Spotify's "Song - X Remix"


def load(d):
    try:
        with open(os.path.join(d, FILE)) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    return {k: rec.get(k) if isinstance(rec.get(k), list) else [] for k in ("merged", "ask", "no", "yes")}


def save(d, rec):
    tmp = os.path.join(d, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(rec, f, ensure_ascii=False, indent=0)
    os.replace(tmp, os.path.join(d, FILE))


def pair_of(a, b):
    return sorted([a, b])


def passes(d):
    """{gone rel: the rel that stays}: each copy that went, to the file standing for it now (a kept file merged away
    later itself passes on to the one that stays, as often as that happened). The decks' libraries use it to hand
    a gone copy's playlist places, tags and rating to the copy that stays."""
    merged = load(d)["merged"]
    to = {m["gone"]: m["keep"] for m in merged if m.get("gone") and m.get("keep")}

    def last(rel):
        seen = set()
        while rel in to and rel not in seen:
            seen.add(rel)
            rel = to[rel]
        return rel
    return {g: last(g) for g in to}


def handed(d):
    """{file name of a copy that went: [(its size, the rel of the copy that stays)]}, for a deck library on the USB,
    which matches by file name (the copies keep their names in every USB layout) and size."""
    try:
        merged, to = load(d)["merged"], passes(d)
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    size = {m["gone"]: m.get("size") or 0 for m in merged if m.get("gone")}
    out = {}
    for g, k in to.items():
        if g != k:
            out.setdefault(unicodedata.normalize("NFC", os.path.basename(g)), []).append((size.get(g) or 0, k))
    return out


def stay(h, name, size=0):
    """The rel of the copy that stays, for a row whose file (this name and size) The Crate took off the USB as one of
    the same song twice; None when it isn't one, or when more than one copy could be meant."""
    c = {k for z, k in h.get(unicodedata.normalize("NFC", os.path.basename(name)), ()) if not z or not size or z == size}
    return c.pop() if len(c) == 1 else None


def kept(d):
    """{kept rel: [the links of the copies merged into it]}: what dj.library() adds to the kept song."""
    to = passes(d)
    out = {}
    for m in load(d)["merged"]:
        if m.get("link") and m.get("keep"):
            out.setdefault(to.get(m["keep"], m["keep"]), []).append(m["link"])
    return out


def _bare(s):
    """The title without the artist put in front of it ("Hostage Situation - One Who Lost (Ft. Jason Leech)", as
    SoundCloud uploads often are), so it isn't read as Spotify's "Song - X Remix"."""
    t = str(s.get("title") or "")
    left, dash, right = t.partition(" - ")
    w = soulseek.words(left)
    return right if dash and right.strip() and w and w <= soulseek.words(_artist(s)) else t


def _full(s):
    """The title as freedl reads it, Spotify's "Song - X Remix" as "Song (X Remix)"."""
    return TAIL.sub(r" (\1)", _bare(s)).strip()


def _base(s):
    """The song's title words: the same rule freedl.have uses to count a library copy as got (title_parts:
    guests and brackets left out, whole words, "Run Away" is not "Run")."""
    return freedl.title_parts(_full(s))


def _kind(s):
    """Which version the name says (freedl.version_of: "(Levity Remix)", "Instrumental", "Radio Edit"; credits and
    "Original Mix", "Explicit", "Official Audio" say nothing)."""
    return freedl.version_of(_full(s))


KINDS = set("remix flip edit bootleg vip rework mashup refix radio extended original mix club dub version the".split())


def _who(text):
    """Who made the version a name speaks of: the words inside "(X Remix)", "[Y Flip]", short names too."""
    text = TAIL.sub(r" (\1)", GUESTS.sub("", str(text or "").replace("{", "(").replace("}", ")")))
    out = set()
    for m in soulseek.VERSION.finditer(text):
        out |= set(re.findall(r"[^\W_]+", _plain(m.group(0)))) - KINDS  # (any script: "(ВИА Remix)", "(長谷川 Remix)")
    return out


def _plain(text):
    """Lower case without accents, every script kept."""
    t = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def clean(s):
    """The clean cut, by its title or its file's name ("Gold (Clean).mp3" tagged plain "Gold"): never one with the
    explicit one."""
    stem = os.path.splitext(os.path.basename(s["rel"]))[0]
    return "clean" in _kind(s) | freedl.version_of(TAIL.sub(r" (\1)", stem.partition(" - ")[2] or stem))


def _versions(s):
    stem = os.path.splitext(os.path.basename(s["rel"]))[0]
    return _who(_bare(s)) | _who(stem.partition(" - ")[2] or stem)


def _artist(s):
    return s.get("artist") or os.path.basename(s["rel"]).partition(" - ")[0]


SPLIT = re.compile(r"\s*[,;/&+×]\s*|\s+(?:x|vs\.?|feat\.?|ft\.?|featuring|with|and)\s+", re.I)


def _artists(s):
    """The artists, each whole name apart as its words ("Lil Baby" is not "Lil Durk"; "MK" and "Ö" count; any
    script)."""
    return {tuple(re.findall(r"[^\W_]+", _plain(p))) for p in SPLIT.split(_artist(s))} - {()}


def _shared(a, b):
    """An artist on both: the same whole name, or a name of two words or more inside the other's, word for word
    (Spotify's "Hostage Situation Jason Leech" with no comma holds "Hostage Situation")."""
    def inside(x, y):
        return len(x) >= 2 and any(y[i:i + len(x)] == x for i in range(len(y) - len(x) + 1))
    return any(x == y or inside(x, y) or inside(y, x) for x in _artists(a) for y in _artists(b))


SMART = re.compile(r"^\s*(1\.1\s*bars|start|intro|build-?up|drop|breakdown|outro)\b", re.I)


def cued(d):
    """The songs with a cue you set yourself on any deck (cues-state.json; The Crate's smart cues don't count), or a
    beat grid you set (grid-edits.json)."""
    try:
        with open(os.path.join(d, "cues-state.json")) as f:
            tracks = json.load(f).get("tracks") or {}
    except (OSError, ValueError, AttributeError):
        tracks = {}  # (a grid you set still counts)
    out = set()
    for rel, places in tracks.items():
        for slots in (places.values() if isinstance(places, dict) else ()):
            for c in (slots.values() if isinstance(slots, dict) else ()):
                if isinstance(c, dict) and not SMART.match(str(c.get("name") or "")):
                    out.add(rel)
    try:
        with open(os.path.join(d, "grid-edits.json")) as f:
            out |= set(json.load(f) or {})
    except (OSError, ValueError, TypeError):
        pass
    return out


FACTS = "rekordbox-facts.json"  # written by rekordbox.py each run: what each row in rekordbox on this Mac holds
BANK = "the copy that would go is in a hot cue bank list in rekordbox (both copies stay until you answer)"
GRID = ("the copy that would go has a beat grid of its own in rekordbox (both copies stay until you answer; the copy "
        "that stays keeps its own grid unless you pick the other one)")
TEMPO, PHASE = 0.05, 20.0  # BPM, ms: an analysis is this close to another (rekordbox's beats are kept to the ms)


def facts(d):
    """{"songs": {rel: {"bank": 1, "grid": [bpm, ms on rekordbox's clock] or "vary"}}, "held": {rel: why}}: what
    rekordbox on this Mac held when rekordbox.py last ran (rows with neither aren't listed)."""
    try:
        with open(os.path.join(d, FACTS)) as f:
            out = json.load(f)
        return {"songs": dict(out.get("songs") or {}), "held": dict(out.get("held") or {})}
    except (OSError, ValueError, AttributeError, TypeError):
        return {"songs": {}, "held": {}}


def fresh(d, rel, counts=None):
    """The Crate's own count of the song's beats (dj-analysis.json, beats.py) as [bpm, ms] on rekordbox's clock
    (gridedit.crate turned round); None when there is none. counts: dj-analysis.json, read once for many."""
    import ast
    try:
        if counts is None:
            with open(os.path.join(d, "dj-analysis.json")) as f:
                counts = json.load(f)
        g = (counts.get(rel) or {}).get("grid")
        g = ast.literal_eval(g) if isinstance(g, str) else g
        return [float(g["bpm"]), (float(g["first"]) + 0.031 + float(g.get("lead") or 0)) * 1000]
    except (OSError, ValueError, AttributeError, TypeError, KeyError, SyntaxError):
        return None


def near(a, b, bar=True):
    """Two grids ([bpm, ms]) the same within an analysis' tolerance: the tempo, and the downbeats a whole bar apart
    (bar) or the beats (another analyser's count, which may start its bars elsewhere)."""
    try:
        if abs(float(a[0]) - float(b[0])) > TEMPO:
            return False
        step = (240000.0 if bar else 60000.0) / float(a[0])
        x = (float(a[1]) - float(b[1])) % step
        return min(x, step - x) <= PHASE
    except (TypeError, ValueError, IndexError, ZeroDivisionError):
        return False


def apart(gone, keep, own=None):
    """Why the row of the copy that would go can't leave rekordbox unasked ("" when nothing of yours would be lost):
    it is in a hot cue bank list (its entries hold that file's own cue points), or its beat grid is one rekordbox
    didn't draw by itself: a tempo that changes, or one that is neither the other copy's grid nor, when that copy
    has none, The Crate's own count of the same file (own). gone, keep: facts' rows."""
    gone, keep = gone or {}, keep or {}
    if gone.get("bank"):
        return BANK
    g = gone.get("grid")
    if not g:
        return ""
    if g == "vary":
        return GRID
    k = keep.get("grid")
    if isinstance(k, list):
        return "" if near(g, k) else GRID
    return "" if own and near(g, own, bar=False) else GRID


def held(d, keep, gone, f=None):
    """apart() for two songs of the library, from what rekordbox.py last saw ("" for none)."""
    f = f or facts(d)
    return f["held"].get(gone) or apart(f["songs"].get(gone), f["songs"].get(keep), fresh(d, gone))


def _named(s):
    """The file's name says the same version its tags do (a remix named as the original is the worse of two)."""
    stem = os.path.splitext(os.path.basename(s["rel"]))[0]
    return _who(stem.partition(" - ")[2] or stem) == _who(_bare(s))


def _twice(a, b):
    """One name and one set of tags on both files, but for the "(download)" a second copy gets (freedl.py): the same
    song got twice, whatever its name says. ("Uploader - Artist - Song (X Flip)" reads as Spotify's "Song - X Remix".)"""
    name = lambda s: unicodedata.normalize("NFC", COPY.sub("", os.path.splitext(os.path.basename(s["rel"]))[0])).casefold()
    tags = lambda s: (s.get("artist"), s.get("title"))
    return name(a) == name(b) and tags(a) == tags(b) and all(tags(a))


def grade(s):
    """How good a copy is: lossless first, then bitrate."""
    ext = os.path.splitext(s["rel"])[1].lower()
    return (2, 0) if ext in LOSSLESS else (1 if (s.get("bitrate") or 0) >= 320 else 0, s.get("bitrate") or 0)


def _own(s, fetched):
    """The artist's own upload, or a file The Crate didn't fetch (put in by hand): none of Soulseek's or the free
    downloads'. Not read from SoundCloud's listing, which is empty while a sync runs."""
    return s["rel"] not in fetched


def _same(a, b):
    """"" when not the same song; else "sure" or the reason to ask."""
    if not a.get("length") or not b.get("length") or _base(a) != _base(b) or not _base(a):
        return ""
    if _versions(a) != _versions(b) or not _shared(a, b) or clean(a) != clean(b):  # another remixer, another cut:
        return ""  # another song, never asked
    gap = abs(a["length"] - b["length"])
    if _kind(a) != _kind(b):  # "Song" and "Song (Instrumental)", "(Extended Mix)" and "(Club Mix)", "Radio Edit"
        return "the names say different versions" if gap <= NEAR else ""
    if not (_named(a) and _named(b) or _twice(a, b)):  # its name says another version than its tags: maybe a wrong file, not a twin
        return "one file's name says another version than the song in it" if gap <= NEAR else ""
    if gap <= SURE:
        return "sure"
    return f"{gap:.1f} seconds apart" if gap <= NEAR else ""


def find(d, src, songs, fetched, mine=frozenset()):
    """[(keep, gone, why)]: why is "sure" or a question's reason. Every song in at most one pair at a time. mine:
    the songs with cues you set (cued()): the one that would go having them is a question, never done unasked."""
    groups, f = {}, facts(d)
    for s in songs:
        if s.get("friend") or not s.get("size"):
            continue
        groups.setdefault(_base(s), []).append(s)
    out = []
    for k, group in groups.items():
        if not k or len(group) < 2:
            continue
        own = lambda s: _own(s, fetched)
        sc = lambda s: "soundcloud.com/" in str(fetched.get(s["rel"]) if isinstance(fetched, dict) else "")
        group.sort(key=lambda s: (grade(s), own(s), s["rel"] in mine, sc(s), _named(s), -(s.get("mtime") or 0),
                                  s.get("size") or 0), reverse=True)  # (as good: the one with your cues, then
                                                                     # SoundCloud's, which names it)
        used = set()
        for i, keep in enumerate(group):
            if keep["rel"] in used:
                continue
            for gone in group[i + 1:]:
                if gone["rel"] in used:
                    continue
                why = _same(keep, gone)
                if not why:
                    continue
                if own(gone):
                    if own(keep):
                        continue  # two uploads on SoundCloud: both stay
                    if grade(gone) >= grade(keep):  # (the artist's own file stays first)
                        keep, gone = gone, keep
                    else:
                        why = "the one that would go is the artist's own upload"
                if why == "sure" and gone["rel"] in mine:
                    why = "the one that would go has cues you set"
                if why == "sure":
                    why = held(d, keep["rel"], gone["rel"], f) or why
                used |= {keep["rel"], gone["rel"]}
                out.append((keep, gone, why))
                break
    return out


def link_of(d, src, rel):
    """The link a file was got for (soulseek.tsv, free.tsv), "" for the artist's own upload."""
    root = os.path.realpath(src)
    for row in soulseek.load_got(d) + soulseek.rows_of(d, "free.tsv", 3):
        if os.path.relpath(os.path.realpath(row[2]), root) == rel:
            return row[0]
    return ""


def merge(d, src, keep, gone, say=print, yes=False):
    """The other copy to the Trash and off the USB, its rekordbox row on this Mac queued to go. True when done.
    yes: his answer (its row then goes even holding a grid or bank-list place of his: rekordbox.py, job["sure"])."""
    import dj, extras, friend, genres
    path = os.path.join(src, gone["rel"])
    if not os.path.isfile(path) or not os.path.isfile(os.path.join(src, keep["rel"])):
        return False
    link = link_of(d, src, gone["rel"]) or gone.get("url") or ""
    size = os.path.getsize(path)
    try:  # (its places in the synced playlists you put it in, first: when they can't be handed on, both copies stay)
        places = extras.carry(d, keep["rel"], gone["rel"])
    except (extras.Damaged, extras.Refused) as e:
        say(f"same song twice: {gone['rel']} stays for now. {e}")
        return False
    to = soulseek.trash(d, path, "same song as another file")
    if not to:
        if places:
            with contextlib.suppress(extras.Damaged, extras.Refused):
                extras.uncarry(d, keep["rel"], gone["rel"], places)
        return False
    with open(os.path.join(d, soulseek.USB_THROWN), "a") as f:
        f.write(f"{path}\t{size}\n")
    dj.forget(d, path)
    friend.moved(d, gone["rel"], keep["rel"])  # (a list copied from a friend's USB keeps the song)
    g = genres.load(d)
    a, b = gone.get("key") or "", keep.get("key") or ""
    if a in g["songs"] and b and b not in g["songs"]:  # your genre pick goes with it (kept under both keys: the file
        g["songs"][b] = list(g["songs"][a])          # may now be known by the other copy's link)
        genres.save(d, g)
    took = {**carry(d, keep, gone), **({"extras": places} if places else {})}
    rec = load(d)
    rec["merged"].append({"keep": keep["rel"], "gone": gone["rel"], "link": link, "trash": to, "size": size,
                          "at": int(time.time()), **({"yes": True} if yes else {}), **({"took": took} if took else {})})
    rec["ask"] = [q for q in rec["ask"] if gone["rel"] not in (q["a"], q["b"])]
    save(d, rec)
    say(f"same song twice: kept {keep['rel']}, the other copy ({gone['rel']}) is in the Trash")
    return True


def carry(d, keep, gone):
    """Your tags and My Playlists places of the copy that goes, onto the copy that stays (a list holding both keeps
    one, in the first place); never lost. Returns what Undo puts back: {"tags": {"ids", "added"}, "lists": [[list
    id, index, "in" (it took the place) or "out" (taken out: the other was there)]]}."""
    import tags, myplaylists
    out = {}
    a, b = tags.nfc(gone.get("key") or ""), tags.nfc(keep.get("key") or "")
    if a and b and a != b:
        try:
            with tags._edit(d) as v:
                if v["songs"].get(a):
                    ids, had = v["songs"].pop(a), v["songs"].get(b) or []
                    v["songs"][b] = list(dict.fromkeys(had + ids))
                    out["tags"] = {"ids": ids, "added": [i for i in ids if i not in had], "from": a, "to": b}
        except (tags.Damaged, tags.Refused):
            pass  # (a tags file that won't read is never written over: the page says so)
    g, k = myplaylists.nfc(gone["rel"]), myplaylists.nfc(keep["rel"])
    try:
        with myplaylists._edit(d) as v:
            for p in v["lists"]:
                if p.get("rules") or not any(i.get("rel") == g for i in p["items"]):
                    continue  # (a Smartlist fills itself from its rules)
                there, items = any(i.get("rel") == k for i in p["items"]), []
                for n, i in enumerate(p["items"]):
                    if i.get("rel") != g:
                        items.append(i)
                    elif there:
                        out.setdefault("lists", []).append([p["id"], n, "out"])
                    else:
                        items.append(dict(i, rel=k))
                        out.setdefault("lists", []).append([p["id"], n, "in"])
                        there = True
                p["items"] = items
    except (myplaylists.Damaged, myplaylists.Refused):
        pass
    return out


def uncarry(d, m):
    """carry() undone: the tags and playlist places go back to the copy that came back (the ones you gave the kept
    copy since stay)."""
    took = m.get("took") or {}
    t = took.get("tags") or {}
    if t.get("from") and t.get("to"):
        import tags
        try:
            with tags._edit(d) as v:
                a, b = tags.nfc(t["from"]), tags.nfc(t["to"])
                v["songs"][a] = list(dict.fromkeys((v["songs"].get(a) or []) + list(t.get("ids") or [])))
                left = [i for i in v["songs"].get(b) or [] if i not in (t.get("added") or [])]
                if left:
                    v["songs"][b] = left
                else:
                    v["songs"].pop(b, None)
        except (tags.Damaged, tags.Refused):
            pass
    if took.get("lists"):
        import myplaylists
        g, k = myplaylists.nfc(m["gone"]), myplaylists.nfc(m["keep"])
        try:
            with myplaylists._edit(d) as v:
                for lid, n, how in sorted(took["lists"], key=lambda x: x[1]):
                    p = myplaylists.find(v, lid)
                    if not p or p.get("rules") or any(i.get("rel") == g for i in p["items"]):
                        continue
                    if how == "in":
                        i = next((i for i in p["items"] if i.get("rel") == k), None)
                        if i is not None:
                            i["rel"] = g
                    else:
                        p["items"].insert(min(int(n), len(p["items"])), {"rel": g})
        except (myplaylists.Damaged, myplaylists.Refused):
            pass
    if took.get("extras"):
        import extras
        try:
            extras.uncarry(d, m["keep"], m["gone"], took["extras"])
        except (extras.Damaged, extras.Refused):
            pass


def by_play(d, src, keep, gone, why, mine=frozenset(), plays=None):
    """Never the copy that doesn't play through kept over one that does (health.decode, read from the health check's
    record when it has one). (keep, gone, why); why is "" when neither plays: both stay, and the health check
    looks for a good copy of the song. plays: health.plays or one that remembers (dupes.py)."""
    import health
    plays = plays or (lambda p: health.plays(d, p))
    if plays(os.path.join(src, keep["rel"])) is not False:
        return keep, gone, why
    if plays(os.path.join(src, gone["rel"])) is not True:
        return keep, gone, ""
    if keep["rel"] in mine and why == "sure":
        why = "the copy with your cues doesn't play through"
    return gone, keep, why


def run(d, src, songs, say=print, dry=False):
    """Merges the sure pairs and the ones you said yes to; the rest wait as one question each. Returns merged count."""
    import review
    fetched = review.sources(d, src)
    rec, n = load(d), 0
    no = [pair_of(*p) for p in rec["no"] if len(p) == 2]
    yes = [pair_of(*p) for p in rec["yes"] if len(p) == 2]
    ask = []
    mine = cued(d)
    for keep, gone, why in find(d, src, songs, fetched, mine):
        keep, gone, why = by_play(d, src, keep, gone, why, mine)
        if not why:
            continue
        p = pair_of(keep["rel"], gone["rel"])
        if p in no:
            continue
        if why == "sure" or p in yes:
            if dry:
                say(f"would keep {keep['rel']}, Trash {gone['rel']}")
                n += 1
            elif merge(d, src, keep, gone, say, yes=p in yes):
                n += 1
            continue
        ask.append({"a": keep["rel"], "b": gone["rel"], "why": why})
        if dry:
            say(f"would ask: {keep['rel']} / {gone['rel']} ({why})")
    if not dry:
        rec = load(d)
        rec["ask"] = ask
        rec["yes"] = [p for p in rec["yes"] if p not in [pair_of(m["keep"], m["gone"]) for m in rec["merged"]]]
        save(d, rec)
    return n


def moved(d, was):
    """{where it is: where it was}: a kept or asked-about file that was renamed or converted (dj.follow) is followed."""
    if not was:
        return
    rec = load(d)
    back = {old: new for new, old in was.items()}
    out = json.loads(json.dumps(rec))
    for m in out["merged"]:
        m["keep"] = back.get(m["keep"], m["keep"])
    for q in out["ask"]:
        q["a"], q["b"] = back.get(q["a"], q["a"]), back.get(q["b"], q["b"])
    for k in ("no", "yes"):
        out[k] = [[back.get(x, x) for x in p] for p in out[k]]
    if out != rec:
        save(d, out)


def answer(d, a, b, merge_them):
    """The page's answer to one question: kept apart for good, or merged at the next run."""
    rec, p = load(d), pair_of(a, b)
    rec["ask"] = [q for q in rec["ask"] if pair_of(q["a"], q["b"]) != p]
    rec["yes" if merge_them else "no"].append(p)
    save(d, rec)


def asks(d):
    """{rel: (the other file, why)} for the page: both songs of a question show it."""
    out = {}
    for q in load(d)["ask"]:
        out[q["a"]] = {"other": q["b"], "why": q["why"], "keep": True}
        out[q["b"]] = {"other": q["a"], "why": q["why"], "keep": False}
    return out


def undo(d, src, rel, clear=False):
    """The merged-away copy comes back from the Trash (never over another file); the pair is never merged again.
    A copy whose file was emptied from the Trash can't: nothing is taken off the copy that stayed (its cues, grid,
    tags and playlist places now exist nowhere else) and EMPTIED says so; clear (his click on that) only takes the
    Undo off its menu (the record stays: the copy that stayed keeps its places and the link is never fetched again)."""
    rec = load(d)
    m = next((m for m in reversed(rec["merged"]) if m["gone"] == rel and not m.get("final")), None)
    if not m:
        return "That copy wasn't merged."
    if gone_for_good(m):
        if not clear:
            return EMPTIED
        m["final"] = True
        save(d, rec)
        return ""
    said = back(d, src, m)
    if not said:
        rec = load(d)
        rec["no"].append(pair_of(m["keep"], rel))
        save(d, rec)
    return said


EMPTIED = "The other file was emptied from the Trash, so it can't come back. Everything stays on this copy."


def gone_for_good(m):
    """A merged-away copy whose file is no longer in the Trash."""
    return not os.path.isfile(str(m.get("trash") or ""))


def undoable(d):
    """{kept rel: (the merged-away rel, its file emptied from the Trash)}: the Undo on each kept song's menu."""
    return {m["keep"]: (m["gone"], gone_for_good(m)) for m in load(d)["merged"] if not m.get("final")}


def back(d, src, m):
    """A merged-away copy's file back from the Trash, back in rekordbox's keeping and on the USB; its merge undone:
    its rekordbox row gets back its playlist places, tags, rating and analysis (rekordbox.py's tombs) and its cues
    and grid (dupes.restore). A file no longer in the Trash: nothing is touched."""
    to = os.path.join(src, m["gone"])
    if os.path.exists(to):
        return "A file is already there."
    import dj
    if gone_for_good(m):
        return "It's no longer in the Trash."
    os.makedirs(os.path.dirname(to), exist_ok=True)
    os.rename(m["trash"], to)
    dj.unforget(d, to)
    dj.revive(d, to)
    try:  # its USB copy stays (or comes back at the next copy)
        with open(os.path.join(d, soulseek.USB_THROWN)) as f:
            rows = [l for l in f if l.split("\t")[0] != to]
        with open(os.path.join(d, soulseek.USB_THROWN), "w") as f:
            f.writelines(rows)
    except OSError:
        pass
    uncarry(d, m)
    if m.get("dupes"):  # (the cues and grid Merge put on the kept copy, and those of the copy back: dupes.py)
        import dupes
        dupes.unput(d, m)
        dupes.restore(d, m)
    rec = load(d)
    rec["merged"] = [x for x in rec["merged"] if x != m]
    save(d, rec)
    return ""


def sure(d, src):
    """The copies merged on his Yes: their rekordbox rows go even holding a grid or bank-list place of his."""
    return [os.path.abspath(os.path.join(src, m["gone"])) for m in load(d)["merged"] if m.get("yes")]


def unheld(d, src, say=print):
    """A copy whose rekordbox row turned out to hold something of his (rekordbox.py kept the row: a beat grid of its
    own, a bank-list place) comes back from the Trash and the pair becomes a question. Returns how many."""
    held, n = facts(d)["held"], 0
    for m in [m for m in load(d)["merged"] if m["gone"] in held and not m.get("yes")]:
        said = back(d, src, m)
        if said:
            say(f"TWINS PROBLEM: {m['gone']} has a beat grid or bank-list place of yours in rekordbox but couldn't "
                f"come back from the Trash ({said}); its row in rekordbox stays")
            continue
        rec = load(d)
        rec["ask"] = [q for q in rec["ask"] if pair_of(q["a"], q["b"]) != pair_of(m["keep"], m["gone"])]
        rec["ask"].append({"a": m["keep"], "b": m["gone"], "why": held[m["gone"]]})
        save(d, rec)
        say(f"same song twice: {m['gone']} is back (yours in rekordbox: {held[m['gone']]}); asked on the page")
        n += 1
    return n

if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] in ("run", "look"):
        import dj
        print(run(sys.argv[2], sys.argv[3], dj.library(sys.argv[2], sys.argv[3]), dry=sys.argv[1] == "look"))
    elif len(sys.argv) == 5 and sys.argv[1] == "undo":
        print(undo(*sys.argv[2:]) or "back")
    else:
        sys.exit(__doc__)
