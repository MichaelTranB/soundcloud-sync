#!/usr/bin/env python3
"""Every SoundCloud song credits whoever made it: when it's the uploader's own flip, remix or song, their name is in
its artist. The title stays just as the file has it ("slow down 6 (Master)", as COSTA named the file he gave away);
only the maker is added to the artist, joined the way that artist already joins names ("Selena Gomez" becomes
"Selena Gomez, COSTA"; "Tazu; A$ap Rocky" already names Tazu, so it stays).

    python3 credit.py list DIR SRC   the songs missing their maker (JSON; nothing is changed)
    python3 credit.py auto DIR SRC   adds the maker to each (every deck run, after conversions; and in the sync)

The maker is the uploader when the SoundCloud title names them ("Selena Gomez - Slow Down (COSTA FLIP)" by COSTA)
or names no one else ("Tipsy" by Capochino); a label or channel re-posting someone's song ("Dr. Fresch - Frostbite"
by House Call Records) is no maker. The change goes through naming.apply (its undo in names.json, the decks' rows
follow), and naming.apply keeps the maker in every later name (keep()), so no lookup or tidy drops the credit.

Record in DIR: credit.json {"songs": {rel: {"who": the maker, "sig": "artist<TAB>title" as written}}, "looked":
{rel: {"sig", "swap"}}}: a song whose name was changed since (Undo, another app) keeps that name, and keep() holds
the maker only while the name is the one written here. "looked": a name split from "A - B (maker's flip)" where only
a catalogue can say which half is the artist ("SNOOZE - SZA" is SZA's SNOOZE), asked once (Apple Music, as
naming.py asks); the wrong way round is naming.py's to put right, not credited here. Runs with the private Python."""
import json, os, re, sys, unicodedata

import details, naming, review, scnames

FILE = "credit.json"
NOT_A_NAME = review.LABEL | {"official", "dj"}


def load(d):
    try:
        with open(os.path.join(d, FILE), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    return {k: rec[k] if isinstance(rec.get(k), dict) else {} for k in ("songs", "looked")}


def save(d, rec):
    tmp = os.path.join(d, FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(d, FILE))


LOOK = str.maketrans({"Ø": "O", "ø": "o", "Æ": "AE", "æ": "ae", "Œ": "OE", "œ": "oe", "Ł": "L", "ł": "l",
                      "Đ": "D", "đ": "d", "ß": "ss", "Þ": "Th", "þ": "th", "$": "s"})


def words(s):
    """The words of a name, with letters NFKD can't split made plain ("CØSTA" is COSTA, "A$AP" is ASAP)."""
    return review.tokens(str(s or "").translate(LOOK)) - NOT_A_NAME


def plain(s):
    return details.flat(str(s or "").translate(LOOK))


def shown(up):
    """The uploader's name as an artist: without the emoji and symbols around it ("MARY DROPPINZ ☔️")."""
    s = "".join(c for c in up if (not unicodedata.category(c).startswith(("S", "C")) or c in "$&+") and c not in "\ufe0e\ufe0f\u200d")
    return re.sub(r"\s+", " ", s).strip(" -|·") or up


def maker(r):
    """Who made this upload, by SoundCloud's own record ({"uploader", "title"}): "" when it isn't the uploader."""
    up = shown(review.text(r.get("uploader")))
    title = naming.clean(str(r.get("title") or ""))
    mine = words(up)
    if not mine:
        return ""
    named = mine <= words(title) or inword(up, title)
    # names no one else: no "Artist - Song" (any dash), no "ILLENIUM: Live at...", no "(GRiZ Unreleased ID)"
    other = naming.SEP.search(title) or re.match(r"[^:()\[\]]{2,40}:\s", title) or OTHERS.search(title)
    if named or not (other or review.tokens(up) & review.LABEL):
        return up
    return ""


OTHERS = re.compile(r"[\(\[][^\)\]]*\b(?:unreleased|id)\b[^\)\]]*[\)\]]", re.I)


def inword(who, s):
    """who as whole words of s ("Ali" is not in "Alison"; "KAI WACHIS CLUB SLOP" is KAI WACHI's)."""
    w = plain(who)
    return bool(w) and re.search(r"(?:^| )" + re.escape(w) + r"(?:s)?(?: |$)", plain(s)) is not None


def swapped(artist, title, r, who):
    """The file's title and artist are the wrong way round (a song name as its artist: "SNOOZE" by "SZA (SETH DAVID
    FLIP)"): naming.py's to put right, not a missing credit."""
    sc = naming.clean(str(r.get("title") or ""))
    lead, rest = (naming.SEP.split(sc, 1) + [""])[:2]
    sep = bool(rest)
    if plain(title).startswith(plain(who)):
        return True
    a = words(artist)
    return bool(sep and a and a <= words(rest) and not a & words(lead))


def has(artist, who):
    """The artist already names the maker ("Tazu; A$ap Rocky" names Tazu)."""
    return words(who) <= words(artist) or inword(who, artist)


def joined(artist, who):
    """The artist with the maker added, the way it already joins names."""
    if not artist.strip():
        return who
    sep = next((s for s in ("; ", " / ") if s in artist), ", ")
    return f"{artist.rstrip()}{sep}{who}"


def keep(d, rel, way, src):
    """naming.apply's guard: a song credited here keeps its maker in any name written later, while its name is still
    the one written here (after an Undo, or a name typed in another app, the maker isn't put back)."""
    r = load(d)["songs"].get(rel) or {}
    if r.get("who") and r.get("sig") == naming.sig(*inside(src, rel, {})) and not has(way.get("artist") or "", r["who"]):
        return {**way, "artist": joined(way.get("artist") or "", r["who"])}
    return way


def wrote(d, rel, way):
    """naming.apply wrote a new name: a credited song's record follows it (inside naming.locked)."""
    rec = load(d)
    r = rec["songs"].get(rel)
    if r and has(way.get("artist") or "", r.get("who") or ""):
        r["sig"] = naming.sig(way.get("artist") or "", way.get("title") or "")
        save(d, rec)


def moved(d, pairs):
    """{new: old}: the song's file name changed (FLAC to AIFF, another folder): its record follows (naming.moved)."""
    with naming.locked(d):
        rec, hit = load(d), False
        for new, old in pairs.items():
            for k in rec:
                if old in rec[k]:
                    rec[k][new], hit = rec[k].pop(old), True
        if hit:
            save(d, rec)


def ask(artist, title):
    """Which way round a catalogue knows the song: 0 the file's own, 1 the other way, None it can't say."""
    return naming.confirm([{"artist": artist, "title": title}, {"artist": title, "title": artist}])


def turned(d, rel, artist, title, r):
    """The name was split from "A - B" where A may be the song and B its artist: a catalogue settles it, once."""
    lead, rest = (naming.SEP.split(naming.clean(str(r.get("title") or "")), 1) + [""])[:2]
    if not (rest and plain(lead) == plain(artist) and plain(rest) == plain(title)):
        return False
    here, looked = naming.sig(artist, title), load(d)["looked"]
    if (looked.get(rel) or {}).get("sig") != here:
        swap = ask(artist, naming.BRACKETS.sub("", title).strip()) == 1
        with naming.locked(d):
            rec = load(d)
            rec["looked"][rel] = {"sig": here, "swap": swap}
            save(d, rec)
        return swap
    return bool(looked[rel].get("swap"))


def inside(src, rel, s):
    """(artist, title) the file holds: its tags, else a WAV's own RIFF notes (what the decks and its MP3 show)."""
    artist, title = review.has(src, rel, s)
    if not (artist or title) and rel.lower().endswith((".wav", ".wave")):
        try:
            import aiff
            notes = aiff.wav_info(os.path.join(src, rel), True)["info"]
            artist, title = review.text(notes.get(b"IART")), review.text(notes.get(b"INAM"))
        except Exception:
            pass
    return artist, title


def missing(d, src, lib=None, look=False):
    """[{"file", "artist", "title", "who", "link"}]: every song from SoundCloud whose artist lacks its maker."""
    import dj
    lib = lib if lib is not None else naming._songs(d, src)
    known = scnames.update(d)
    by_name, twice = {}, set()  # the artist's own files are named "uploader - title" by yt-dlp: only an exact,
    for link, r in known.items():  # one-only match counts (two non-Latin titles flatten alike: neither is trusted)
        if len(dj.flat(r.get("title"))) < 3:
            continue
        k = dj.flat(f"{r.get('uploader')} - {r.get('title')}")
        if k in by_name and by_name[k] != link:
            twice.add(k)
        by_name[k] = link
    for k in twice:
        by_name.pop(k)
    where, rec, names, out = review.sources(d, src), load(d), naming.load(d), []
    for rel, s in lib.items():
        link = (where.get(rel) or ("",))[0]
        if link not in known:
            link = by_name.get(dj.flat(os.path.splitext(os.path.basename(rel))[0]), "")  # (never a guess by title)
        if link not in known:
            continue
        who = maker(known[link])
        if not who:
            continue
        artist, title = inside(src, rel, s)
        if not title or has(artist, who) or swapped(artist, title, known[link], who):
            continue  # (no title inside: the decks show its file name, "COSTA - ...", which credits the maker)
        if rel in rec["songs"]:
            continue  # credited before, and its name was changed since (Undo, another app): that name stays
        if ((names.get("fixed") or {}).get(rel) or {}).get("yours"):
            continue  # a name you picked: it stays as you picked it, never credited over (naming.apply, Dec 22)
        if naming.look({**s, "artist": artist, "title": title}, False, names):
            continue  # a name naming.py would put right first (the artist inside the title, swapped): credited after
        if look and turned(d, rel, artist, title, known[link]):
            continue  # SoundCloud's "SNOOZE - SZA (flip)" split the wrong way round: naming.py's, not a credit
        out.append({"file": rel, "artist": artist, "title": title, "who": who, "link": link,
                    "seen": naming._mark(names, rel)})
    return sorted(out, key=lambda x: x["file"].lower())


def auto(d, src):
    """Adds the maker to every song missing one. Returns how many changed."""
    lib, n = naming._songs(d, src), 0
    for m in missing(d, src, lib, look=True):
        rel = m["file"]
        way = {"artist": joined(m["artist"], m["who"]), "title": m["title"]}
        try:  # seen: a pick or Undo you made on the page since the list was made stays
            if not naming.apply(d, src, {**lib[rel], "artist": m["artist"], "title": m["title"]}, way,
                                f" (credits {m['who']}, who made it)", seen=m["seen"]):
                continue
        except Exception as e:
            print(f"{rel}: its artist couldn't be written ({e}), so it's left as it is", file=sys.stderr)
            continue
        with naming.locked(d):  # (only once written: a failed write leaves no record that would hold the song)
            rec = load(d)
            rec["songs"][rel] = {"who": m["who"], "sig": naming.sig(way["artist"], way["title"])}
            save(d, rec)
        naming.fine(d, rel, way["artist"], way["title"])  # the Library Manager doesn't suggest dropping it
        n += 1
    return n


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 3 and a[0] in ("list", "auto"):
        a[2] = os.path.realpath(a[2])
        if a[0] == "list":
            print(json.dumps(missing(a[1], a[2]), ensure_ascii=False))
        else:
            n = auto(a[1], a[2])
            if n:
                details._safe(a[1], a[2])
            print(json.dumps({"credited": n}))
    else:
        sys.exit(__doc__)
