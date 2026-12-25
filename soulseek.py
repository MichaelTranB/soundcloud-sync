#!/usr/bin/env python3
"""Soulseek helper for soulseek.sh (sockseek does the searching and downloading).

  soulseek.py prepare DIR SLSK   writes DIR/soulseek.csv (Artist,Title,Length for every track still to get) and
                                 removes a Soulseek copy once the artist's own file has landed in the music folder
  soulseek.py record  DIR SLSK [turn]  updates DIR/soulseek.tsv (SoundCloud link, name, file) from sockseek's index
                                 (turn: only what the turn just over searched)
  soulseek.py turn    DIR SLSK N  writes DIR/soulseek-turn.csv, what the pass's turn N (1 to 3) searches, and prints
                                 how many (turn)
  soulseek.py tally   DIR SLSK   prints how many songs the pass got, and how many it looked for
  soulseek.py ways    DIR SLSK   prints how many other ways to write its songs the pass has still to try (ways_left)
  soulseek.py missed  DIR SLSK LOG...  after both passes: notes each track Soulseek had nothing for (soulseek-missed.tsv)
  soulseek.py banned  DIR SLSK   prints sockseek's options that keep thrown-back files from being taken again

Every file sockseek brings is looked at before it counts (judge): its real length and the song named inside it must
be the playlist's song. A wrong one goes to the Trash and is remembered (soulseek-wrong.tsv); its track is looked
for again, from someone else. The page can throw a file back the same way ("Wrong or bad file").

DIR is the app folder (to-buy.tsv lives there); SLSK is the music folder: Soulseek files sit with every other
song (they had a "From Soulseek" folder of their own once; flatten() moves those across).
Standard library only.

Soulseek's server bans an account for 30 minutes after too many searches, so sockseek allows 34 every 220 s and
searching is what makes a sync slow. Most tracks still to get are bootlegs nobody shares; searching each one again
every sync costs the most and finds the least. So a track Soulseek had nothing at all for (no file in top quality,
both passes) waits before it's searched again: 1 day after the first miss, then 2, 4, and at most 7 days. New
tracks, and tracks that were there but whose sharers were offline, are searched every sync.
"""
import contextlib, csv, fcntl, json, os, re, shutil, subprocess, sys, time, unicodedata

# Bumped when the search itself gets better: every track it missed before is then looked for again at once.
SEARCH = "#search 2 (desperate, artist maybe wrong)\n"
WAIT_DAYS = (1, 2, 4, 7)  # after 1, 2, 3, 4+ misses in a row
SLACK = 3600  # a sync at about the same time the next day still counts as a day later

WRONG = "soulseek-wrong.tsv"  # every file thrown back: link, when, bytes, peer, the peer's file, who, why
AGAIN = ".soulseek-again"  # left by the page when a file is thrown back: Soulseek is asked again right away
FROM = "soulseek-from.tsv"  # where each kept file came from: file, peer, the peer's file
OLD = "From Soulseek"  # the folder inside the music folder that Soulseek files had to themselves, before
MOVED = "soulseek-moved.tsv"  # each file flatten() moved: where it was, where it is now
BETTER = "better.tsv"  # songs you asked a better copy of (friend.py): looked for like the to-get list
THROWN = "thrown-back.json"  # each file you threw back on the page, for its Undo (skipped.py): link, when, bytes, was, trash
USB_THROWN = "usb-thrown.tsv"  # each file you threw back on the page: where it was, its bytes (usb_tidy.py)
CHECKED = "soulseek-checked.json"  # each kept file, looked at once: file -> [bytes, time, why it looks wrong or "",
#   1 once a FLAC was also played through to its end (damaged), 1 once its sound was looked at for a fake (audio.fake)]
DAMAGED = "the file is damaged: parts of it don't play"  # thrown back by itself, never only marked
STRIKES, STRIKE_DAYS = 3, 30  # 3 wrong files in a row for one track: Soulseek has only other songs by that name
# A fake (audio.fake) is thrown back twice for a track; the third copy cut off the same way is kept and only shown
# on the page (a few real masters do stop that low, so he decides). Fakes never count toward the rest above.
FAKE_TRIES = 2
from audio import FAKE  # (how a fake's reason starts)
import ignore  # "Don't get this song": never looked for
import okmark  # songs you marked OK: not doubted again
# Words that don't say which song it is.
FILLER = set("the and with feat featuring free download remix flip edit bootleg vip rework mashup refix original mix "
             "version extended radio prod official audio".split())

AUDIO = (".wav", ".flac", ".aif", ".aiff", ".mp3", ".m4a", ".ogg", ".opus", ".alac", ".aac")
# A title like this is a short excerpt of the track, so its length says nothing about the real file.
CUT = re.compile(r"\b(?:clip|preview|snippet|teaser)\b", re.I)
# Promo text uploaders put in titles; Soulseek files never carry it, so it only hurts the search.
PROMO = re.compile(r"\s*[(\[][^)\]]*\b(?:free|download|dl|out now|premiere|buy|preview|clip|exclusive|support)\b[^)\]]*[)\]]", re.I)
# The kind of edit, not the song: "Slowed + Reverb", "Super Slowed", "Nightcore", "Sped Up". Two different songs in
# the same kind of edit share these words, so they never count toward a file being the playlist's song.
EDITS = set("slowed reverb reverbed sped speed nightcore daycore super ultra chopped screwed bass boosted phonk "
            "tiktok".split())
VERSION = re.compile(r"[(\[][^)\]]*\b(?:remix|flip|edit|bootleg|vip|rework|mashup|refix)\b[^)\]]*[)\]]", re.I)
PREFIX = re.compile(r"^\s*(?:premiere|free download|free dl|out now)\s*[:|\-]\s*", re.I)
NAMES = "soulseek-names.tsv"  # a song's search name you gave it (searchname.py): link, artist, title, when
ALSO = "soulseek-also.tsv"  # the other ways each missed track was searched (also()): link, artist, title, added
# what the last run searched for each track (prepare): link, artist, title, 1 for its own name. What that run brings
# back counts only for the track it was searched for (record), even after a name changed or another run searched it
TURN = "soulseek-turn.csv"  # the searches of the turn going now (turn)
TURN_NO = "soulseek-turn.txt"  # which of a pass's turns that is (1 to 3)
SEARCHED = "soulseek-searched.tsv"
STARTED = "soulseek-started.csv"  # the searches handed to sockseek since the last prepare (soulseek.sh, just before it
# starts), written as TURN is: a file counts only for a search that was really made
BEFORE = "soulseek-before.log"  # what a run that stopped early had in the pass's log, until prepare() has read it
GONE = "soulseek-gone-through.tsv"  # link, when: searched every way by a whole sync, and there but not downloaded (missed)
PARTWAY = "soulseek-partway.tsv"  # link, pass ("lossless" or "mp3"), search name, 1 if somebody had it: the other
# ways of songs a sync didn't come to the end of, already searched (missed()): the next one goes on from there
KIND = r"remix|flip|edit|bootleg|vip|rework|mashup|refix"
CATALOGUE = re.compile(r"\s*[(\[]\s*[A-Za-z]{0,6}\d{2,}[A-Za-z]?\s*[)\]]")  # "(JADŪ282)", "[ABC001]"


def norm(s):
    """Loose key for comparing names across yt-dlp's and sockseek's file-name clean-ups."""
    return re.sub(r"\W+", "", s.lower())


REMASTER = re.compile(r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$", re.I)


def split(name):
    """'Uploader - Title' (to-buy.tsv) -> (artist, title). A title like 'Artist - Track' wins over the uploader,
    which is often a label or a premiere channel."""
    # Written the way people type them: "Artist – Track" (long dash), "Artist- Track", "{Flip}" braces, stray
    # control characters between words. All made plain first, so the search sees "Artist - Track (Flip)".
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", name).replace("{", "(").replace("}", ")")
    name = re.sub(r"\s+", " ", re.sub(r"\s+[\u2013\u2014]\s+|(?<=\w)[-\u2013\u2014]\s+(?=\S)", " - ", name)).strip()
    uploader, _, title = name.partition(" - ")
    if not title:
        return "", PROMO.sub("", uploader).strip()
    title = PREFIX.sub("", PROMO.sub("", title)).strip(" *|")
    if " - " in title:
        artist, _, track = title.partition(" - ")
        # "Feel Good Inc (Hairitage Remix) - Gorillaz": the remix tag marks the track, so the halves are swapped.
        if VERSION.search(artist) and not VERSION.search(track):
            artist, track = track, artist
        return artist.strip(), track.strip()
    return uploader.strip(), title


def load_names(d):
    """link -> (artist, title, when) for songs searched under a name you gave them (searchname.py)."""
    out = {}
    for p in rows_of(d, NAMES, 4):
        try:
            out[p[0]] = (p[1], p[2], float(p[3]))
        except ValueError:
            pass
    return out


def to_get(d):
    """The tracks to look for: the to-get list, then the songs you asked a better copy of on the Library Manager
    page (better.tsv, written by app.py; its rows have the same first six columns, and dj.py takes one off once
    its better copy is in). A song you gave a search name ("Search with a different name") is searched by it."""
    rows, skip, named = [], ignore.Ignored(d), load_names(d)  # "Don't get this song" (ignore.py): never looked for
    import scimport
    held = scimport.held(d)  # (a brought-in playlist's track waiting for "Same song?": not got meanwhile)
    for file in ("to-buy.tsv", BETTER):
        try:
            with open(os.path.join(d, file)) as f:
                for line in f:
                    name, link, _, secs, artist, title = (line.rstrip("\n").split("\t") + [""] * 5)[:6]
                    if name and link and link not in held and not skip.has(link, name):
                        # Spotify and Apple Music rows carry the artist and title apart (playlists.py): taken as
                        # they are, first artist only (the one in file names), without a " - Remastered 2011" tail.
                        at = (artist.split(", ")[0], REMASTER.sub("", title)) if artist and title else split(name)
                        if link in named:
                            at = named[link][:2]
                        rows.append((link, name, *at, "" if CUT.search(name) else secs))
        except OSError:
            pass
    return rows


def load_got(d):
    try:
        with open(os.path.join(d, "soulseek.tsv")) as f:
            return [l.rstrip("\n").split("\t") for l in f if l.count("\t") == 2]
    except OSError:
        return []


def save_got(d, got):
    tmp = os.path.join(d, "soulseek.tsv.tmp")
    with open(tmp, "w") as f:
        f.writelines("\t".join(g) + "\n" for g in got)
    os.replace(tmp, os.path.join(d, "soulseek.tsv"))


def ours(d, slsk):
    """Every file here that came from Soulseek: the recorded ones, and ones sockseek finished that aren't recorded
    (yet, or their track left the playlists)."""
    return {g[2] for g in load_got(d)} | set(finished(slsk).values())


FLATTENED = "soulseek-flattened"  # flatten() has run here: never again


def flatten(d, music):
    """Soulseek files used to sit in "From Soulseek" inside the music folder; now they are with every other song.
    Moves each one across, once, with every note of where it is (a name already taken there stays where it was).
    Returns {old path: new path}; dj.py renames its own notes with it, so nothing is listened to twice."""
    old, done = os.path.join(music, OLD), os.path.join(d, FLATTENED)
    if os.path.exists(done) or not os.path.isdir(old):
        # once only: a folder you make later under that name is yours and stays as you left it
        if not os.path.exists(done):
            open(done, "w").close()
        return {}
    open(done, "w").close()
    moved = {}
    with locked(d):
        for f in sorted(os.listdir(old)):
            p, to = os.path.join(old, f), os.path.join(music, f)
            if f.lower().endswith(AUDIO) and not f.startswith(".") and os.path.isfile(p) and not os.path.lexists(to):
                os.rename(p, to)
                moved[p] = to
        index, rows = os.path.join(old, ".index.sldl"), None
        if not os.path.lexists(os.path.join(music, ".index.sldl")):
            try:  # sockseek's own list goes along; a file that stayed behind is pointed at where it still is
                with open(index, newline="") as f:
                    rows = list(csv.reader(f))
                col = rows[0].index("filepath")
                for r in rows[1:]:
                    if len(r) > col and r[col] and not os.path.isabs(r[col]):
                        if os.path.normpath(os.path.join(old, r[col])) not in moved:
                            r[col] = "./" + os.path.join(OLD, os.path.normpath(r[col]))
                with open(os.path.join(music, ".index.sldl.tmp"), "w", newline="") as f:
                    csv.writer(f, lineterminator="\n").writerows(rows)
                os.replace(os.path.join(music, ".index.sldl.tmp"), os.path.join(music, ".index.sldl"))
                os.remove(index)
            except (OSError, ValueError, IndexError):
                pass
        if moved:
            save_got(d, [[link, name, moved.get(p, p)] for link, name, p in load_got(d)])
            came = {moved.get(p, p): v for p, v in load_from(d).items()}
            if came:
                save_from(d, came)
            seen = load_checked(d)
            if seen:
                dump(d, CHECKED, {moved.get(p, p): v for p, v in seen.items()})
            with open(os.path.join(d, MOVED), "a") as f:  # for the DJ library and the decks, which key by file
                f.writelines(f"{p}\t{to}\n" for p, to in moved.items())
        try:
            left = [f for f in os.listdir(old) if f != ".DS_Store"]
            if not left:
                if os.path.exists(os.path.join(old, ".DS_Store")):
                    os.remove(os.path.join(old, ".DS_Store"))
                os.rmdir(old)  # empty now
        except OSError:
            pass
    if moved:
        print(f"{len(moved)} Soulseek file(s) moved in with the rest of the music (no \"{OLD}\" folder any more)")
    return moved


def follow(d, slsk):
    """A got song whose file moved inside the music folder (the Library Manager notes each move in dj-moved.tsv:
    where it was, where it is, both inside the folder) keeps its record: it isn't fetched again, and Wrong or bad
    file still finds it. Returns how many records followed."""
    try:
        with open(os.path.join(d, "dj-moved.tsv"), errors="replace") as f:
            moves = [p for p in (l.rstrip("\n").split("\t") for l in f) if len(p) == 2 and all(p)]
    except OSError:
        return 0
    base = os.path.realpath(slsk)
    to = {}
    for a, b in moves:
        pa, pb = os.path.join(slsk, a), os.path.join(slsk, b)
        if all(os.path.realpath(p).startswith(base + os.sep) for p in (pa, pb)):
            to[os.path.normpath(pa)] = os.path.normpath(pb)

    def where(p):  # the file's place now, following moves made one after another; None when it's gone
        p, seen = os.path.normpath(p), set()
        while p in to and not os.path.exists(p) and p not in seen:
            seen.add(p)
            p = to[p]
        return p if os.path.isfile(p) else None

    n = 0
    with locked(d):
        got = load_got(d)
        for row in got:
            new = None if os.path.exists(row[2]) else where(row[2])
            if new:
                row[2], n = new, n + 1
        if n:
            came = load_from(d)
            save_got(d, got)
            save_from(d, {(p if os.path.exists(p) else where(p) or p): v for p, v in came.items()})
    return n


def plain(s):
    """As peers type it: no accents, straight quotes."""
    s = unicodedata.normalize("NFKD", s).translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'})
    return "".join(c for c in s if not unicodedata.combining(c))


# How people name a version: "(Levity Remix)", "[DENNETT Edit]", "(Jkyl & Hyde Redo)", "(DENNETT RE-COLOUR)"
MAKES = KIND + r"|redo|re\s*-?\s*colou?r|remake|mashvp|blend"
# Words in a version's brackets that aren't who made it: "(Levity Pre-release Remix)", "(Smoked Out By SativaMane)",
# "TikTok Guitar Remix", "(full remix)"
NOT_WHO = re.compile(r"\b(?:" + MAKES + r"|pre-?release|official|extended|original|radio|club|dj\s*mix|mix|full|"
                     r"smoked out|chopped|screwed|by|tiktok|guitar|piano|acoustic|instrumental|hardstyle|house|"
                     r"techno|trap|dubstep|dnb|jersey|bass|festival|weapon|edm|version)\b", re.I)
# More words for the kind of version, never who made it: "(Tech House Remix)", "(Deep Dub Mix)". Only for telling
# makers apart (same_maker()): maker() still names who made a version as it did
STYLE = re.compile(r"\b(?:tech|deep|afro|progressive|melodic|vocal|dub|dance|remaster(?:ed)?|rmx|mixed|vinyl|"
                   r"live|short|long|intro|outro|clean|dirty|explicit)\b", re.I)
FEAT = r"(?:feat\.?|ft\.?|featuring)"
SYMBOLS = re.compile(r"[^\w\s'&,.()\[\]!?$+-]|_")  # emoji, "✦", "†": never in a peer's file name
PROD = re.compile(r"\s*[(\[]\s*prod\.?(?:uced)?(?:\s+by)?\b[^)\]]*[)\]]|\s+prod\.?(?:uced)?\s+by\s+.*$|^\s*prod\.?\s*", re.I)
NOISE = re.compile(r"\s*[(\[][^)\]]*\b(?:festival weapon|mix cut|unreleased id|id)\b[^)\]]*[)\]]", re.I)


def tidy(s):
    """A name as peers type it: plain letters, no symbols, promo tags, catalogue numbers or "prod. by"."""
    s = SYMBOLS.sub(" ", plain(s or ""))
    s = CATALOGUE.sub(" ", PROD.sub(" ", PROMO.sub(" ", s)))
    return re.sub(r"\s+", " ", s).strip(" -|*")


def feats(title):
    """(the title without its featured artists, [their names]): "You Got Me (Feat. Fortune Favor)" ->
    ("You Got Me", ["Fortune Favor"])."""
    names = []

    def take(m):
        names.extend(n.strip() for n in re.split(r"\s*(?:,|&|\band\b)\s*", m.group(1)) if n.strip())
        return " "

    t = re.sub(r"\s*[(\[]\s*(?:" + FEAT + r"|with)\s+([^)\]]+)[)\]]", take, title, flags=re.I)
    t = re.sub(r"\s+" + FEAT + r"\s+(.+?)(?=\s*[(\[]|\s+-\s+|$)", take, t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -"), names


def maker(title):
    """(who made this version, the song's own title) for "Song (Who Flip)", "Song (Smoked Out By Who)",
    "Song - WHO REMIX" or an unbracketed "Song who flip"; ("", title) for a plain song. With two versions
    ("(Adventure Club Remix) [DENNETT Edit]") the last one is who made this file."""
    t = re.sub(r"\s+", " ", SYMBOLS.sub(" ", PROD.sub(" ", PROMO.sub(" ", plain(title))))).strip()
    found = list(re.finditer(r"\s*[(\[]([^)\]]*\b(?:" + MAKES + r"|by)\b[^)\]]*)[)\]]", t, re.I))
    who = ""
    for m in reversed(found):
        who = re.sub(r"\s+", " ", NOT_WHO.sub(" ", m.group(1))).strip(" -&x")
        if who:
            break
    if found:
        core = t
        for m in reversed(found):
            core = core[:m.start()] + " " + core[m.end():]
    if not who:
        m = re.match(r"^(.*\S)\s+-\s+(.+?)\s+(?:" + MAKES + r")\b.*$", t, re.I) \
            or re.match(r"^(.*\S)\s+([^()\[\]\s]+)\s+(?:" + MAKES + r")$", t, re.I)
        if not m:
            return "", title
        who, core = re.sub(r"\s+", " ", NOT_WHO.sub(" ", m.group(2))).strip(" -"), m.group(1)
    core = re.sub(r"\s*[(\[][^)\]]*\b(?:" + MAKES + r")\b[^)\]]*[)\]]", " ", core, flags=re.I)
    core = re.sub(r"\s+", " ", NOISE.sub(" ", CATALOGUE.sub(" ", feats(core)[0]))).strip(" -")
    return (who, core) if who and core else ("", title)


def also(artist, title):
    """Other ways to search a track that Soulseek had nothing right for, as peers name their files, best first
    (at most 3). Every naming case is put plainly:
      - featured artists out of the title, into the artist: "COSTA, Fortune Favor - You Got Me" and "COSTA - You
        Got Me" for "COSTA - You Got Me (Feat. Fortune Favor)" (sockseek wants the whole title in the file name);
      - whoever made the version first: "Levity - Toxic" for "Britney Spears - Toxic (Levity Pre-release Remix)",
        "SativaMane - HDMI" for "(Smoked Out By SativaMane)", the last maker of "(X Remix) [Y Edit]";
      - plain spelling: accents, curly quotes, emoji and symbols, "prod. by", promo tags ("[FREE DL]"),
        catalogue numbers ("(JADŪ282)"), the artist named twice, and only the first of "A x B" / "A & B" / "A, B".
    A file found any of these ways still has to pass every check, and when the track is a version its maker
    must be named on it (record): the original song of the same length is never taken for the flip."""
    a, t = tidy(artist), tidy(title)
    if a and t.lower().startswith(a.lower() + " - "):  # "COSTA - COSTA - You Got Me"
        t = t[len(a) + 3:].strip()
    first = re.split(r"\s+(?:x|&|and|vs\.?|b2b|" + FEAT + r"|with)\s+|\s*,\s*", a, maxsplit=1, flags=re.I)[0].strip()
    core, with_ = feats(t)
    who, song = maker(title)
    out = []
    if who:
        out.append((tidy(re.split(r"\s+x\s+|\s*,\s*", who, maxsplit=1, flags=re.I)[0]) or tidy(who), tidy(song)))
    if with_:
        out.append((", ".join([first or a] + with_), core))
    out.append((first or a, re.sub(r"\s+", " ", NOISE.sub(" ", core)).strip()))
    seen, alts = {(artist.lower(), title.lower())}, []
    for x, y in out:
        if y and (x.lower(), y.lower()) not in seen:
            seen.add((x.lower(), y.lower()))
            alts.append((x, y))
    return alts[:3]


def alsos(d):
    """The other searches on record (ALSO): (link, artist, title, when it was added)."""
    out = []
    for p in rows_of(d, ALSO, 4) + [r + ["0"] for r in rows_of(d, ALSO, 3)]:
        try:
            out.append((p[0], p[1], p[2], float(p[3])))
        except ValueError:
            pass
    return out


def asked(d):
    """(link, artist, title) for every way a track still to get is searched: the other ways (ALSO) first, so a
    track's own search wins its label wherever two tracks would share one."""
    rows = [(link, artist, title) for link, name, artist, title, _ in to_get(d)]
    known = {r[0] for r in rows}
    own = {(a.lower(), t.lower()) for _, a, t in rows}
    return [r[:3] for r in alsos(d) if r[0] in known and (r[1].lower(), r[2].lower()) not in own] + rows


def searched(d, name=SEARCHED):
    """What the latest run searched (SEARCHED, written by prepare): link -> ([its own search], [the other ways]),
    each (artist, title). None before the first run that kept one (an older install)."""
    if not os.path.exists(os.path.join(d, name)):
        return None
    ran = {}
    for r in rows_of(d, name, 4):
        ran.setdefault(r[0], ([], []))[r[3] != "1"].append((r[1], r[2]))
    return ran


def started(d):
    """(artist, title), as written, of every search handed to sockseek since the last prepare() (STARTED). None before
    one was kept (an older install): not known."""
    try:
        with open(os.path.join(d, STARTED), newline="") as f:
            return {tuple(r[:2]) for r in csv.reader(f) if len(r) > 1}
    except FileNotFoundError:
        return None


def reached(d, turn=False):
    """The searches of started() that sockseek came to, by what it said in the pass's log (turn: of the turn just over,
    TURN, alone): one the time was up for before it began never brought a file, whatever an earlier run left there."""
    made = started(d)
    if turn:
        with open(os.path.join(d, TURN), newline="") as f:
            made = {(r["Artist"], r["Title"]) for r in csv.DictReader(f)}
    if made is None:
        return None
    label = {query(a, t): (a, t) for a, t in made}
    came, over = set(), False
    # (soulseek-now.sh clears the pass's log before prepare() has read it: what was in it is in BEFORE)
    for log in (["soulseek-pass.log"] if turn else [BEFORE, "soulseek-pass.log"]):
        try:
            with open(os.path.join(d, log), errors="replace") as f:
                for line in f:
                    if turn and over:
                        came, over = set(), False  # (another turn's lines begin: only the last one's count)
                    if line.startswith(TURN_OVER):
                        over = True
                    m = JOB.search(line)
                    if not m or "cancel" in (m.group(2) or "").lower():
                        continue  # (stopped, maybe before it began: one that had begun also said "searching")
                    lab = which(label, m.group(3).rstrip("\n"))
                    if lab is not None:
                        came.add(label[lab])
        except OSError:
            pass
    return came


def run_asked(d, name=SEARCHED):
    """(link, artist, title) for every search the latest run made, as that run made it (searched()): a search is
    the track's it was made for, never another track's that once shared the words (ALSO keeps every way ever
    tried, "Hello" for two artists). Before a run kept one: every way a track is searched (asked()). name: the copy
    kept for another pass (pass_asked())."""
    ran = searched(d, name)
    if ran is None:
        return asked(d)
    return [(link, a, t) for link, (mine, alt) in ran.items() for a, t in alt] + \
        [(link, a, t) for link, (mine, alt) in ran.items() for a, t in mine]


ORIG_BAD = "originals-damaged.json"  # {original's path: [size, time, why]}: an artist's file that doesn't play
# through beside a Soulseek copy that doesn't either: both kept, played again only when it changes


def waiting(d, src, copy, original):
    """The original is here but couldn't be lined up surely with the copy's cues: it waits for his "Use it anyway"
    (swap.py), and isn't played or lined up again meanwhile."""
    import swap
    return swap.waits(d, os.path.relpath(copy, src), os.path.relpath(original, src))


def plays(d, original, copy):
    """The artist's file may replace the Soulseek copy: it plays through to the end (health.decode). One that
    doesn't never replaces a copy (a damaged file for a good one, and a loop of swaps): beside a copy that plays it
    goes to the Trash; one that ran out of time is tried again next sync. Said in the sync's log."""
    try:
        st = os.stat(original)
    except OSError:
        return False
    try:
        with open(os.path.join(d, ORIG_BAD)) as f:
            bad = json.load(f)
    except (OSError, ValueError):
        bad = {}
    if not isinstance(bad, dict):
        bad = {}
    if bad.get(original, [None, None])[:2] == [st.st_size, int(st.st_mtime)]:
        return False
    import health
    why = health.decode(original)
    if not why:
        if bad.pop(original, None) is not None:
            _jsave(d, ORIG_BAD, bad)
        return True
    if health.slow(why):
        return False
    other = health.decode(copy)
    if not other and trash(d, original, "damaged, the Soulseek copy kept"):
        # (as the health check does with a copy that won't play beside its twin that does: one song, the good file)
        print(f"the artist's file {os.path.basename(original)} doesn't play through ({why[:120]}): in the Trash, "
              f"the Soulseek copy {os.path.basename(copy)} stays")
        return False
    if not health.slow(other):
        bad[original] = [st.st_size, int(st.st_mtime), why[:200]]
        _jsave(d, ORIG_BAD, bad)
        print(f"the artist's file {os.path.basename(original)} doesn't play through ({why[:120]}): it doesn't replace "
              f"the Soulseek copy {os.path.basename(copy)}")
    return False


def _jsave(d, name, data):
    with open(os.path.join(d, name + ".tmp"), "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    os.replace(os.path.join(d, name + ".tmp"), os.path.join(d, name))


def prepare(d, slsk):
    flatten(d, slsk)  # files from the time Soulseek had a folder of its own join the rest, once
    follow(d, slsk)  # a got song the Library Manager moved (into the Liked Songs folder, say) keeps its record
    record(d, slsk)  # a track sockseek got in a run that stopped early counts before anything is searched again
    # one searched every way last sync and still not downloaded goes after the ones the time was up for, the longest ago
    # first: the same few at the front would otherwise use up every sync's time. Only among its own kind: the playlist's
    # songs stay before the Liked Songs (liked.add), and those before the better copies
    through, liked = gone_through(d), {r[1] for r in rows_of(d, "to-buy.tsv", 7) if r[6] == "liked"}
    rows = sorted(to_get(d), key=lambda r: (r[0].startswith("better:"), r[0] in liked, through.get(r[0], 0)))
    wanted = {link for link, *_ in rows}
    mine = ours(d, slsk)  # Soulseek's own files sit in the same folder: none of them is "the original"
    originals = {norm(os.path.splitext(f)[0]): os.path.join(slsk, f) for f in sorted(os.listdir(slsk))
                 if f.lower().endswith(AUDIO) and os.path.join(slsk, f) not in mine}
    kept = []
    with locked(d):  # the page can throw a file back while a sync runs: one writer of soulseek.tsv at a time
        for link, name, path in load_got(d):
            # Got once, never fetched again: a copy moved or deleted by hand (it's on the USB) stays remembered.
            if os.path.exists(path) and link not in wanted and norm(name) in originals and \
                    not waiting(d, slsk, path, originals[norm(name)]) and plays(d, originals[norm(name)], path):
                # the artist's own file is here now and plays through; it replaces the Soulseek copy, which goes to
                # the Trash. First (while both are here) the records and deck rows are told to follow, his cues and
                # grid lined up
                said = ""
                import swap
                try:
                    said = swap.replace(d, slsk, path, originals[norm(name)])
                except swap.Unsure as e:  # (his cues never moved blindly: the Soulseek copy stays until his word)
                    print(f"the artist's file for {os.path.basename(path)} is here, but {e}")
                    kept.append([link, name, path])
                    continue
                except Exception as e:  # never silent: the copy is still replaced, the log says what wasn't carried
                    said = f"its cues weren't carried over ({e!r})"[:200]
                import usbcopy  # (its bytes noted as The Crate's: the USB's copy of it follows, usb_tidy.proven)
                usbcopy.retire(d, path, os.path.relpath(path, slsk))
                if trash(d, path, "replaced by the original"):
                    swap.done(d, slsk, path, originals[norm(name)])
                    print(f"replaced by the original: {os.path.basename(path)}" + (f"; its {said}" if said else ""))
                    continue
            kept.append([link, name, path])
        save_got(d, kept)
    have = {k[0] for k in kept}
    import searchname
    # "Search now" (searchname.py): this run is for those songs alone, each searched every way at once
    only, named = searchname.only(d), load_names(d)
    miss, now, thrown = load_missed(d), time.time(), strikes(d)
    tried = {r[:3]: r[3] for r in alsos(d)}
    # One search per name as sockseek prints it (query): its log says only that, so "Foo" + "Bar - Song" and "Foo - Bar"
    # + "Song" can't be told apart there, and one that finished would count for both. The words searched are the same.
    said = lambda artist, title: query(artist, title).lower()
    # First which songs are searched now (go), as only their own names are kept for them (own): a song that waits, or
    # wasn't asked for, never takes a way to write it from another song.
    ways, go, own = {}, set(), set()
    for link, name, artist, title, secs in rows:
        if link in have or not title or (only is not None and link not in only):
            continue
        # a track Soulseek had nothing for, or only wrong files, is also searched other ways (also()), at once
        # the first time; "fresh" until the passes of the sync that added them are counted (missed()). One you
        # gave a name is searched every way that name can be written (searchname.ways).
        ways[link] = [] if not (link in miss or link in thrown or (only and link in named)) else \
            searchname.ways(artist, title, searchname.uploader(name), secs)[1:] if link in named \
            else also(artist, title) if secs else []
        if only is not None or not resting(thrown.get(link), now) and due(miss.get(link), query(artist, title), now):
            go.add(link)
            own.add(said(artist, title))
    for link, _, artist, title, _ in rows:
        last = miss[link][2] if link in miss else 0
        fresh = any(said(*w) not in own and ((link, *w) not in tried or tried[(link, *w)] > last)
                    for w in ways.get(link, ()))
        if fresh and link not in go and not resting(thrown.get(link), now):
            go.add(link)
            own.add(said(artist, title))
    seen, out, later, alts, ran = set(), [], 0, [], []
    for link, name, artist, title, secs in rows:
        key = said(artist, title)
        if link not in ways or key in seen:
            continue
        if link not in go:
            later += 1
            continue  # (not in seen: another song whose name prints the same may be due now)
        seen.add(key)
        out.append((artist, title, secs))
        ran.append((link, artist, title, 1))
        for w in ways[link]:
            k = said(*w)
            if k not in own and k not in seen:
                seen.add(k)
                out.append((*w, secs))
                alts.append((link, *w))
                ran.append((link, *w, 0))
    wanted_links = {r[0] for r in rows}
    keep = {k: t for k, t in tried.items() if k[0] in wanted_links}
    for a in alts:
        keep.setdefault(a, now)
    with open(os.path.join(d, ALSO + ".tmp"), "w") as f:
        f.writelines("\t".join([*k, str(int(t))]) + "\n" for k, t in keep.items())
    os.replace(os.path.join(d, ALSO + ".tmp"), os.path.join(d, ALSO))
    with open(os.path.join(d, SEARCHED + ".tmp"), "w") as f:
        f.writelines("\t".join(map(str, r)) + "\n" for r in ran)
    os.replace(os.path.join(d, SEARCHED + ".tmp"), os.path.join(d, SEARCHED))
    if os.path.exists(os.path.join(d, BEFORE)):
        os.remove(os.path.join(d, BEFORE))  # (read above, and nothing in it is about the searches from here on)
    if os.path.exists(os.path.join(d, TURN_NO)):
        os.remove(os.path.join(d, TURN_NO))
    open(os.path.join(d, STARTED), "w").close()  # (none of these yet: soulseek.sh adds each turn's as it starts it)
    with open(os.path.join(d, "soulseek.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Artist", "Title", "Length"])
        w.writerows(out)
    print(f"searching Soulseek for {len(out) - len(alts)} track(s)" + (f", {len(alts)} also another way" if alts else "")
          + (f"; {later} not on Soulseek lately, looked for later" if later else ""))


BATCH = 3  # songs whose other ways are gone through at a time: two rounds of them fit one wait for Soulseek's search
# limit (soulseek.sh WINDOW: 34 searches, five a way); what the time was up for goes on in the next sync (PARTWAY)


def partway(d):
    """(link, pass) -> {search name: somebody had it}: the ways of PARTWAY."""
    out = {}
    for link, kind, name, had in rows_of(d, PARTWAY, 4):
        out.setdefault((link, kind), {})[name] = had == "1"
    return out


def passed_over(d, named):
    """A function (link, search name=None): is it left out of the later turns of the pass going now? A song that
    rests (resting(): it may have come to that in this very pass), and a way an earlier sync already searched in this
    pass (PARTWAY). named: the run is for songs asked for by name ("Search now"): nothing is left out."""
    if named:
        return lambda link, name=None: False
    import searchname
    try:
        with open(os.path.join(d, searchname.PASS)) as f:
            kind = f.read().strip()
    except OSError:
        kind = "mp3"
    before, thrown, now = partway(d), strikes(d), time.time()
    return lambda link, name=None: resting(thrown.get(link), now) or name in before.get((link, kind), ())


def turn(d, slsk, n):
    """A pass's searches (soulseek.csv) go in turns: 1, each track's own search; 2, one other way it can be written,
    only for tracks still to get by then (soulseek.sh asks for this turn again until no way is left), the first BATCH
    songs that have one left: with a long list's all at once, the time was up before any song had all its ways tried,
    none was ever done with (missed()), and every sync did the same again; 3, the own
    searches the first turn didn't come to the end of (its share of the time was up, or sockseek stopped early), with
    the time that is left. All at once, a track already got was searched and fetched again under each other spelling,
    and the looser ones brought other songs (Dec 24: one song four times, three wrong ones). A track's other ways are
    only tried once its own search has finished: a looser file could be taken for one whose own name was never
    searched. A song that brought its last allowed wrong file, and a way an earlier sync got to, are left out
    (passed_over()). Writes this turn's to TURN, in the pass's order; returns how many."""
    import searchname
    head, rows = in_pass(d)
    left = {r[0] for r in to_get(d)} - {g[0] for g in load_got(d)}
    ended = {}
    if n > 1:
        outcomes(d, "soulseek-pass.log", ended)
        over = passed_over(d, searchname.only(d) is not None)
    owed = {link for r, link, way in rows if way == 1 and query(*r[:2]) not in ended}
    tried = started(d) or set()  # (never the same way twice in a pass, however its search went)
    mine, now = [], set()
    for r, link, way in rows:
        if link not in left and isinstance(link, str):
            continue
        if n > 1 and over(link, query(*r[:2]) if way == 2 else None):
            continue
        if n == 2:
            if way != 2 or link in owed or link in now or tuple(r[:2]) in tried:
                continue
            if len(now) == BATCH:
                break
            now.add(link)
        elif way != 1 or (n == 3 and link not in owed):
            continue
        mine.append(r)
    with open(os.path.join(d, TURN + ".tmp"), "w", newline="") as f:
        csv.writer(f).writerows([head, *mine])
    os.replace(os.path.join(d, TURN + ".tmp"), os.path.join(d, TURN))
    with open(os.path.join(d, TURN_NO), "w") as f:
        f.write(f"{n}\n")  # (progress(): no other way is tried any more once the last turn has begun)
    return len(mine)


def in_pass(d):
    """soulseek.csv, the pass's searches: its first line, and [(row, the link it is for, 1: its own search, 2:
    another way to write it)]. A row whose song isn't known (none, as prepare() writes them) is searched as its own."""
    whose = {(a, t): (link, way) for link, ways in (searched(d) or {}).items()
             for way, asks in enumerate(ways, 1) for a, t in asks}
    with open(os.path.join(d, "soulseek.csv"), newline="") as f:
        head, *rows = csv.reader(f)
    return head, [(r, *whose.get(tuple(r[:2]), (tuple(r[:2]), 1))) for r in rows]


def ways_left(d):
    """How many other ways to write its songs the pass going now has still to try: soulseek.sh keeps time for them. One
    an earlier sync searched (passed_over()) needs none: it is left out of the later turns."""
    import searchname
    left = {r[0] for r in to_get(d)} - {g[0] for g in load_got(d)}
    over = passed_over(d, searchname.only(d) is not None)
    return sum(way == 2 and link in left and not over(link, query(*r[:2])) for r, link, way in in_pass(d)[1])


def tally(d, slsk):
    """(songs the pass got, songs it looked for): prepare() leaves out the ones there already."""
    songs = {link for _, link, _ in in_pass(d)[1]}
    return len(songs & {g[0] for g in load_got(d)}), len(songs)


def query(artist, title):
    return f"{artist} - {title}" if artist else title


def load_missed(d):
    """link -> (query, misses in a row, last miss time) for tracks Soulseek had nothing for."""
    out = {}
    try:
        with open(os.path.join(d, "soulseek-missed.tsv")) as f:
            if f.readline() != SEARCH:
                return out  # missed by an older, weaker search: all searched again now
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) == 4 and p[2].isdigit():
                    try:
                        out[p[0]] = (p[1], int(p[2]), float(p[3]))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def next_look(entry):
    """When a missed track is searched again (epoch seconds)."""
    _, n, last = entry
    if n < 1:
        return 0  # (not missed: there, and its other ways still to be tried, see missed())
    return last + WAIT_DAYS[min(n, len(WAIT_DAYS)) - 1] * 86400 - SLACK


def due(entry, q, now):
    # a track searched under other words (its title was read differently since) gets a fresh look
    return not entry or entry[0] != q or entry[1] < 1 or now >= next_look(entry)


def which(labels, said):
    """The search a sockseek line is about: its name, alone or followed by ": " and more. The whole name first, then
    the longest that fits, as one search's name can begin another's ("Artist - Song" and "Artist - Song: Remix")."""
    if said in labels:
        return said
    return max((lab for lab in labels if said.startswith(lab + ": ")), key=len, default=None)


def pass_asked(d, log):
    """The record of what the pass behind this log searched: the lossless pass's own copy (soulseek.sh; the MP3 pass's
    prepare() writes SEARCHED again, where another song may print the same name), else the latest."""
    own = os.path.splitext(log)[0] + ".tsv"
    return own if os.path.exists(os.path.join(d, own)) else SEARCHED


WHOSE = "(searched) "  # soulseek.sh's lines at the head of each pass's part of the logs: the SEARCHED it goes by


def lines_of(d, log):
    """(line, {search name: link}) for each line of DIR/log, by what the pass it is from searched (WHOSE): in the
    other pass, or the same one run again after a crash, a name can be another song's. A log without that is read by
    pass_asked()."""
    label, head = {query(artist, title): link for link, artist, title in run_asked(d, pass_asked(d, log))}, False
    try:
        with open(os.path.join(d, log), errors="replace") as f:
            for line in f:
                p = line[len(WHOSE):].rstrip("\n").split("\t") if line.startswith(WHOSE) else ()
                if len(p) == 4:
                    label = label if head else {}
                    label[query(p[1], p[2])] = p[0]
                head = len(p) == 4
                yield line, label
    except OSError:
        pass


def outcomes(d, log, ended=None):
    """link -> set of (state, reason) for every finished sockseek job in DIR/log (one cancelled, as when the time was
    up, never finished: it says nothing about the track). ended: a dict, given the same for each search's name that
    finished in the log's last part (a pass that crashed and was run again: what it got through then)."""
    out, part = {}, None
    for line, label in lines_of(d, log):
        if label is not part and ended is not None:
            ended.clear()
        part = label
        m = JOB.search(line)
        if not m or m.group(1) not in ("succeeded", "failed") or "cancel" in (m.group(2) or "").lower():
            continue
        lab = which(label, m.group(3).rstrip("\n"))
        if lab is not None:
            how = (m.group(1), (m.group(2) or "").lower())
            out.setdefault(label[lab], set()).add(how)
            if ended is not None:
                ended.setdefault(lab, set()).add(how)
    return out


def gone_through(d):
    """link -> when a whole sync last searched it every way without getting it, though somebody has it (GONE)."""
    return {link: float(at) for link, at in rows_of(d, GONE, 2) if re.fullmatch(r"\d+", at)}


def missed(d, slsk, log, *more):
    """After this sync's passes: a track whose every search came back empty is counted as missed (looked for
    again later, see WAIT_DAYS); one found, or there but not downloaded, is searched again every sync. By the logs
    (one per pass), a track only counts as missed once each of those passes searched it: a pass stopped by the time
    limit leaves the rest as they were, and the next sync searches them first. The other ways it did get to are kept
    (PARTWAY) until all of the song's are done: begun again every sync, a long list's first songs never got to their
    last way, and the songs after them never had a turn."""
    rows = {link: query(artist, title) for link, name, artist, title, _ in to_get(d)}
    old, now = load_missed(d), time.time()
    new, through = {}, {link: at for link, at in gone_through(d).items() if link in rows}
    logs = (log, *more)  # (never none: with no pass to go by, one search would pass for all of them)
    each, ends = [], [{} for _ in logs]
    for log, end in zip(logs, ends):
        each.append(outcomes(d, log, end))
    res = outcomes(d, "soulseek-run.log")  # everything the run said (more than the logs when a pass was run again)
    for o in each:
        for link, said in o.items():
            res.setdefault(link, set()).update(said)
    empty = {("failed", "no search results")}
    ran = searched(d) or {}
    by_pass = [searched(d, pass_asked(d, log)) or {} for log in logs]
    kinds = ["mp3" if log == "soulseek-pass.log" else "lossless" for log in logs]
    part, thrown, got = partway(d), strikes(d), {g[0] for g in load_got(d)}
    for kind, made, end in zip(kinds, by_pass, ends):
        for link, (_, alt) in made.items():  # (each way by what its own latest search brought: searched again by name
            before = part.get((link, kind), {})  # now, what it brought before no longer counts)
            part[link, kind] = {name: bool(end[name] - empty) if name in end else before[name]
                                for name in (query(a, t) for a, t in alt) if name in end or name in before}
    # every other way a song needs, in each pass: one that two songs share goes to the first of them (prepare), so the
    # second may only be given it in the MP3 pass, once the first has its file
    need = {}
    for made in [*by_pass, ran]:
        for link, (_, alt) in made.items():
            need.setdefault(link, set()).update(query(a, t) for a, t in alt)
    for link, q in rows.items():
        mine = ran.get(link, ([], []))[0]
        if mine:  # put down to the name this run searched, not one given since (that one gets its own fresh look: due)
            q = query(*mine[0])
        # (every way it was to be searched: a pass stopped before its second turn (turn) tried only its own; and each
        # pass under this very name: one given on the page between the two was only searched by the second)
        whole = link in res and all(link in o for o in each) and all(
            (not made or q in {query(a, t) for a, t in made.get(link, ([], []))[0]} <= end.keys())
            and need.get(link, set()) <= part.get((link, kind), {}).keys()
            for kind, end, made in zip(kinds, ends, by_pass))
        # (in this sync's passes: somebody had it in lossless says nothing once only MP3s are looked for)
        had = any(any(part.get((link, kind), {}).values()) for kind in kinds)
        if whole or link in got or resting(thrown.get(link), now):  # (done with: the next time, every way again)
            for kind in ("lossless", "mp3"):
                part.pop((link, kind), None)
        if link in res and (res[link] != empty or had):
            if whole:
                through[link] = now
            elif need.get(link):
                new[link] = (q, 0, now)  # its other ways weren't all tried: due at once (next_look), them too (prepare)
            continue  # found, or there but not downloaded: searched again every sync
        if whole:
            n = old[link][1] + 1 if link in old and old[link][0] == q else 1
            new[link] = (q, n, now)
        elif link in old:
            new[link] = old[link]  # not searched by every pass this sync: kept as it was
        elif need.get(link):  # asked for by name, every way at once, and the time was up: the next sync
            new[link] = (q, 0, now)  # goes on with the rest of them (prepare: a song without a miss has no other ways)
    tmp = os.path.join(d, "soulseek-missed.tsv.tmp")
    with open(tmp, "w") as f:
        f.write(SEARCH)
        f.writelines(f"{link}\t{q}\t{n}\t{int(t)}\n" for link, (q, n, t) in new.items())
    os.replace(tmp, os.path.join(d, "soulseek-missed.tsv"))
    with open(os.path.join(d, GONE + ".tmp"), "w") as f:
        f.writelines(f"{link}\t{int(at)}\n" for link, at in through.items())
    os.replace(os.path.join(d, GONE + ".tmp"), os.path.join(d, GONE))
    with open(os.path.join(d, PARTWAY + ".tmp"), "w") as f:
        f.writelines(f"{link}\t{kind}\t{name}\t{int(had)}\n" for (link, kind), ways in part.items() if link in rows
                     for name, had in ways.items())
    os.replace(os.path.join(d, PARTWAY + ".tmp"), os.path.join(d, PARTWAY))


def got_links(d, slsk):
    """SoundCloud links of every track Soulseek has got: recorded ones and, during a run, ones sockseek just
    finished (so the page never shows a track as both downloaded and still to get)."""
    links = {g[0] for g in load_got(d)}
    done, tried = finished(slsk), reached(d)
    return links | {link for link, artist, title in run_asked(d) if (artist.lower(), title.lower()) in done
                    and (tried is None or (artist, title) in tried)}


def finished(slsk):
    """(artist, title) -> file, for each track sockseek finished and whose file is there."""
    index = os.path.join(slsk, ".index.sldl")
    done = {}
    try:
        with open(index, newline="") as f:
            for r in csv.DictReader(f):
                if r.get("state") == "1" and r.get("filepath"):
                    p = r["filepath"]
                    p = p if os.path.isabs(p) else os.path.normpath(os.path.join(slsk, p))
                    if os.path.exists(p):
                        done[(r.get("artist", "").lower(), r.get("title", "").lower())] = p
    except OSError:
        pass
    return done


@contextlib.contextmanager
def locked(d, name=".to-buy.lock"):
    """One writer at a time: the sync and the app's Downloads pickup both take tracks off to-buy.tsv."""
    with open(os.path.join(d, name), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def words(s):
    """The words that tell songs apart: lower case, no accents, 3 letters or more, no filler."""
    s = "".join(c for c in unicodedata.normalize("NFKD", str(s or "")) if not unicodedata.combining(c)).lower()
    return {w for w in re.findall(r"[a-z0-9]{3,}", s)} - FILLER


def spelled(s):
    """KPOP, K-POP and K Pop written alike: a hyphen inside a word goes, a lone letter joins the next word (not
    "a" or "I")."""
    s = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", "", str(s or ""))
    return re.sub(r"\b(?![AaIi]\b)([A-Za-z]) (?=[A-Za-z]{2,}\b)", r"\1", s)


def _toks(s, spell=True):
    """The words of s, accents off ("Señorita" is "senorita", "RÜFÜS" is "rufus"), lower case."""
    s = unicodedata.normalize("NFKD", spelled(s) if spell else str(s or ""))
    return re.findall(r"[a-z0-9]+", "".join(c for c in s if not unicodedata.combining(c)).lower())


def _seen(text):
    """Every word of text as it can be compared: as written and as spelled() joins it, and each two words in a row
    joined ("Hip Hop" -> "hiphop"). text: one string, or several kept apart (an artist tag and a title tag: the
    "X" ending "Lil Nas X" never joins "Montero" into "xmontero")."""
    out = set()
    for piece in [text] if isinstance(text, str) else text:
        for t in (_toks(piece), _toks(piece, False)):
            out |= set(t) | {a + b for a, b in zip(t, t[1:])}
    return out


def _seen_joined(text, most=None):
    """As _seen(), and each run of three words or more written joined ("Swedish House Mafia" ->
    "swedishhousemafia"): for has_all() only, never for what's written inside a file (alike(), judge()), where a
    song's title split across another's words ("Together" in "How To Get Her Back") would pass for it. Only words of
    4 letters or more (or filler) join: "So Me Body" isn't "Somebody", "Kay Tra Nada" isn't "Kaytranada",
    "J.E.N.N.Y" isn't "Jenny". most: no run longer than this many letters (the name looked for), so a long tag
    never makes every run of its words."""
    out = set(_seen(text))
    for piece in [text] if isinstance(text, str) else text:
        for t in (_toks(piece), _toks(piece, False)):
            for i in range(len(t)):
                run = ""
                for j in range(i, len(t)):
                    if not _joins(t[j]):
                        break
                    run += t[j]
                    if most is not None and len(run) > most:
                        break
                    if j - i >= 2:
                        out.add(run)
    return out


def _joins(w):
    """Can w join two others into one word (three words or more written joined)? 4 letters or more, or filler."""
    return len(w) >= 4 or w in FILLER


# "A & B", "A x B", "A feat. B", "A, B": each one an artist of its own (as searchname.SPLIT)
ARTISTS = re.compile(r"\s+(?:&|and|x|vs\.?|b2b|with|feat\.?|ft\.?|featuring)\s+|\s*[,&]\s*", re.I)


def named_on(artist, text):
    """Is the artist named in text (a peer's file and its folders, a file's tags)? Every word of one of its names
    must be there ("A & B": A's or B's), short ones too ("U2", "Lil Nas X"), so another artist sharing only a first
    name ("Calvin Klein" for "Calvin Harris") isn't taken for it. False when the name has no word to look for
    (symbols, another alphabet): nothing says it's theirs."""
    for part in ARTISTS.split(artist or ""):
        need = (set(_toks(part)) - FILLER) or set(_toks(part))
        if need and has_all(part, need, text):
            return True
    return False


def titled(title, text):
    """Is the song's title in text (a peer's file name, a file's title tag)? Every word of its main name (outside
    brackets, edit words aside), short ones too."""
    bare = re.sub(r"[(\[{][^)\]}]*[)\]}]", " ", str(title or ""))
    need = (set(_toks(bare)) - FILLER - EDITS) or set(_toks(bare)) or set(_toks(title))
    return bool(need) and has_all(bare if set(_toks(bare)) else title, need, text)


def has_all(name, need, text):
    """Every word of need (words of name) is in text (as _seen()): as written, or written joined in one and apart in
    the other, either way round ("Daft Punk" / "DaftPunk", "DJ Snake" / "DJSnake", "SwedishHouseMafia" /
    "Swedish House Mafia"; joined in the name, any words: "In The End" / "InTheEnd"). Never initials: "mgk" is in
    "Music/Gipsy Kings" and "BDE" in "BDE Bonus" by chance far more often than it is the artist."""
    t = _toks(name)
    seen = _seen_joined(text, max([len("".join(t))] + [len(w) for w in need]))
    got = need & seen
    for i in range(len(t)):
        for j in range(i + 2, len(t) + 1):
            if all(len(w) >= 2 for w in t[i:j]) and "".join(t[i:j]) in seen:  # (lone letters never join:
                got |= set(t[i:j])  # "J.E.N.N.Y" isn't "Jenny", it is initials by another route)
    return need <= got


def alike(want, said, text):
    """The words of want (from the name said) that text has, one written joined in one and apart in the other
    counting the same: "Hip Hop" / "HipHop", "K-POP" / "KPOP". text: as _seen()."""
    got = _seen(text)
    out = want & got
    s = _toks(said)
    for a, b in zip(s, s[1:]):
        if a + b in got:
            out |= want & {a, b}
    return out


def checked_as(names, link, name):
    """The name a song is checked against: the one you gave it ("Search with a different name"), else the
    playlist's."""
    if link in names:
        a, t = names[link][:2]
        return f"{a} - {t}" if a else t
    return name


def version_words(s):
    """Who made this version: the words inside "(X Remix)", "[Y Flip]" and the like."""
    return set().union(*(words(m.group(0)) for m in VERSION.finditer(str(s or "").replace("{", "(").replace("}", ")")))) \
        if s else set()


def same_maker(a, b):
    """Do the versions named in a and b ("Toxic (DJ Snake Remix)", "Toxic [DJSnake Remix]") have a maker in common:
    a word of one in the other, or words written apart in one and joined in the other. A run of words joined only
    counts with a word of a name in it: "Radio Edit" / "RadioEdit", "Club Mix" / "ClubMix" say nothing about who
    made it, but "DJ Deep" / "DJDeep" does. Two words join whatever their length ("DJ Snake" / "DJSnake"), three or
    more only as has_all() does: "Kay Tra Nada" isn't "Kaytranada". No run is built longer than the other's longest
    word."""
    if version_words(a) & version_words(b):
        return True
    ra, rb = _version_runs(a), _version_runs(b)

    def meet(x, y):
        whole = {w for t in y for w in t} - FILLER - EDITS
        most = max(map(len, whole), default=0)
        for t in x:
            for i in range(len(t)):
                run, joins = t[i], _joins(t[i])
                for k in range(i + 1, len(t)):
                    run, joins = run + t[k], joins and _joins(t[k])
                    if len(run) > most or (k > i + 1 and not joins):
                        break  # (no longer run is in whole, or may join)
                    if (k > i + 1 or min(len(t[i]), len(t[k])) >= 2) and run in whole and who_words(t[i:k + 1]):
                        return True
        return False
    return meet(ra, rb) or meet(rb, ra)


def who_words(run):
    """The words of a run of words that can be someone's name: not filler, an edit ("Slowed") or a kind of version
    ("Club Mix", "Tech House", "Radio Edit", as NOT_WHO and STYLE): 3 letters or more, or a name's own short start
    ("DJ Deep", "MC Dub"); never "Sped Up", "Re Edit", "Lo Fi"."""
    return {w for w in _toks(STYLE.sub(" ", NOT_WHO.sub(" ", " ".join(run))), False)
            if len(w) >= 3 or w in NAME_START} - FILLER - EDITS


NAME_START = {"dj", "mc"}  # short words that start a name, never a kind of version


def _version_runs(s):
    """The words of each "(X Remix)", "[Y Flip]" and the like in s, one list per bracket."""
    return [_toks(m.group(0)) for m in VERSION.finditer(str(s or "").replace("{", "(").replace("}", ")"))]


def inside(path):
    """(seconds, artist, title) of a file: its real length and the names written inside it (macOS's afinfo)."""
    try:
        out = subprocess.run(["afinfo", "-i", path], capture_output=True, encoding="utf-8", errors="replace",
                             timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0, "", ""
    secs = re.search(r"^estimated duration:\s*([\d.]+)", out, re.M)

    def tag(k):
        m = re.search(r'^\s+%s\s*: "(.*)"\s*$' % k, out, re.M)
        return m.group(1).strip() if m else ""
    return float(secs.group(1)) if secs else 0.0, tag("artist"), tag("title")


def mmss(secs):
    return f"{int(secs) // 60}:{int(secs) % 60:02d}"


def damaged(path):
    """A FLAC whose sound doesn't match its own checksum: a frame in it is broken (a transfer that went wrong, or the
    sharer's copy was), so a deck stutters or stops there and no converter can make an AIFF of it. Played through
    with ffmpeg. False: it plays through as it should, or there's no saying for good (another kind of file, a FLAC
    with no checksum). None: no saying this time (no ffmpeg, or it failed): looked at again on a later run."""
    if not path.lower().endswith(".flac"):
        return False
    import hashlib
    import aiff  # (here, not at the top: aiff reads this file)
    try:
        info, ff = aiff.flac_info(path), aiff.ffmpeg()
    except Exception:
        return False
    if info["bits"] not in (16, 24, 32) or not info["md5"].strip("0"):
        return False
    if not ff:
        return None
    import tempfile
    m = hashlib.md5()
    with tempfile.TemporaryFile() as said:
        try:
            p = subprocess.Popen([ff, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-f", f"s{info['bits']}le", "-"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=said)
        except OSError:
            return None
        with p.stdout:
            for chunk in iter(lambda: p.stdout.read(1 << 20), b""):
                m.update(chunk)
        if p.wait():  # ffmpeg itself failed (can't read FLAC, was stopped): no saying yet, the file stays
            return None
        said.seek(0)
        broken = b"decod" in said.read(1 << 16).lower()  # what ffmpeg says about a broken frame ("decode_frame() failed")
    # damaged only when both say so: ffmpeg met a frame it couldn't decode, and the sound isn't what the file's own
    # checksum says
    return broken and m.hexdigest() != info["md5"]


def judge(path, name, secs, remote="", thrown=(), damage=None, sound=True):
    """Is this file the playlist's song? "" when it is, else why not, in plain words. name: "Uploader - Title" as on
    the playlist; secs: the playlist song's length (0 = unknown, or the upload is only a clip); remote: the file's
    name on the peer's computer; thrown: the sizes of files already thrown back for this track.
      - more than 15 s longer or shorter: another song or version, or a download that stopped halfway;
      - 5 to 15 s off: only kept when the song named inside the file is this one;
      - a different song named inside: wrong, whatever the length;
      - "(A Remix)" asked for, "(B Remix)" in the file's name: another version;
      - a FLAC that doesn't play through as its own checksum says: damaged (DAMAGED);
      - a "320" or lossless file made from a lower-quality one (its sound stops at 16-18.5 kHz: audio.fake); not
        with sound=False (two fakes already thrown back for this track: the page asks instead)."""
    try:
        if os.path.getsize(path) in thrown:
            return "the same file that was thrown back before"
    except OSError:
        return ""
    if damage if damage is not None else damaged(path):  # (damage: already looked at by the caller)
        return DAMAGED
    real, artist, title = inside(path)
    asked = name.partition(" - ")[2] or name
    # edit words ("Slowed + Reverb", "Nightcore") never count: another song in the same edit shares them. Half the
    # name's words must be inside the file, and half of its main name too (outside brackets), so another song in the
    # same remix ("(Kryd Hoodtrap Mylancore)") isn't taken for it; brackets that are part of the title
    # ("Sweet Dreams (Are Made of This)") still count in the first check
    # (KPOP, K-POP and K Pop are the same word: spelled)
    want = (words(spelled(asked)) - EDITS) or words(spelled(asked))
    bare = re.sub(r"[(\[{][^)\]}]*[)\]}]", " ", asked)
    main = words(spelled(bare)) - EDITS
    named = None  # nothing written inside: no say
    if want and words(title):
        got = (artist, title)  # (apart: a tag's last letter never joins the next one's first word)
        named = len(alike(want, asked, got)) * 2 >= len(want) and len(alike(main, bare, got)) * 2 >= len(main)
    if secs and real:
        off = abs(real - secs)
        if off > 15 or (off > 5 and not named):
            return f"it is {mmss(real)} long, the playlist's song is {mmss(secs)}"
    if named is False:
        return f"inside it is another song: {artist + ' - ' if artist else ''}{title}"[:160]
    mine = version_words(name)
    for other in (title, os.path.splitext(remote.replace("\\", "/").rsplit("/", 1)[-1])[0]):
        theirs = version_words(other)
        if mine and theirs and not same_maker(name, other):
            return f"another version: {other}"[:160]
    if not sound:
        return ""
    import audio
    return audio.fake(path)


def lengths(d):
    """SoundCloud link -> the song's length in seconds, from the playlist as last read and the to-get list."""
    out = {}
    try:
        with open(os.path.join(d, ".listing"), errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r.get("webpage_url") and r.get("duration"):
                        out[r["webpage_url"]] = float(r["duration"])
                except (ValueError, TypeError, AttributeError):
                    pass
    except OSError:
        pass
    for link, name, artist, title, secs in to_get(d):
        try:
            out[link] = float(secs) if secs else out.get(link, 0)
        except ValueError:
            pass
    # a song got from a Spotify or Apple Music list is off the to-get list, but its length is still its own: kept
    # here once seen (and Spotify's from the songs read for Liked Songs), for a good copy of it later (health.py)
    try:
        with open(os.path.join(d, LENGTHS)) as f:
            kept = json.load(f)
    except (OSError, ValueError):
        kept = {}
    kept = kept if isinstance(kept, dict) else {}
    new = {k: v for k, v in out.items() if v and kept.get(k) != v}
    if new:
        kept.update(new)
        try:
            _jsave(d, LENGTHS, kept)
        except OSError:
            pass
    try:
        with open(os.path.join(d, ".spotify-cache.json")) as f:
            spot = json.load(f)
    except (OSError, ValueError):
        spot = {}
    for k, v in (spot.items() if isinstance(spot, dict) else ()):
        if isinstance(v, dict) and v.get("secs"):
            kept.setdefault("https://open.spotify.com/track/" + k, float(v["secs"]))
    return {**{k: float(v) for k, v in kept.items() if isinstance(v, (int, float)) and v}, **{k: v for k, v in out.items() if v}}


LENGTHS = ".lengths.json"


def length_of(secs, link, name):
    return 0 if CUT.search(name) else secs.get(link, 0)


def sources(d):
    """(artist, title) of a search -> (peer, the peer's file), from sockseek's "succeeded" lines of the last passes:
    per search, not per track, so a file is judged by what its own search found (finished() is keyed the same). A run
    that stopped early has only BEFORE left of its last pass, until prepare() is through with it."""
    label = {query(artist, title): (artist.lower(), title.lower())
             for link, artist, title in asked(d) + [r[:3] for r in rows_of(d, SEARCHED, 4)]}  # (the run's own win)
    out = {}
    for log in (BEFORE, "soulseek-run.log", "soulseek-pass.log"):
        try:
            with open(os.path.join(d, log), errors="replace") as f:
                for line in f:
                    m = JOB.search(line)
                    if not m or m.group(1) != "succeeded":
                        continue
                    rest = m.group(3).rstrip("\n")
                    lab = which(label, rest)
                    if lab is not None and rest != lab:
                        peer, _, file = rest[len(lab) + 2:].partition("\\")
                        out[label[lab]] = (peer.strip(), file.strip())
        except OSError:
            pass
    return out


def rows_of(d, name, n):
    try:
        with open(os.path.join(d, name), errors="replace") as f:
            return [p for p in (l.rstrip("\n").split("\t") for l in f) if len(p) == n]
    except OSError:
        return []


def load_wrong(d):
    """Every file thrown back: [link, when, bytes, peer, the peer's file, who ("you" or "check"), why]."""
    return [w for w in rows_of(d, WRONG, 7) if w[1].isdigit() and w[2].isdigit()]


def strikes(d):
    """link -> (files thrown back for it, when the last one was, who, why)."""
    out = {}
    for link, when, _, _, _, who, why in load_wrong(d):
        if who == "check" and why.startswith(FAKE):  # (a fake says nothing about the song being on Soulseek)
            continue
        out[link] = (out.get(link, (0,))[0] + 1, int(when), who, why)
    return out


def resting(strike, now):
    """True while a track that only brought wrong files waits before Soulseek is asked again. Never after a file
    you threw back yourself: that one is looked for again at once."""
    return bool(strike) and strike[2] != "you" and strike[0] % STRIKES == 0 and now - strike[1] < STRIKE_DAYS * 86400


def load_from(d):
    return {p[0]: (p[1], p[2]) for p in rows_of(d, FROM, 3)}


def save_from(d, came):
    tmp = os.path.join(d, FROM + ".tmp")
    with open(tmp, "w") as f:
        f.writelines("\t".join([p, *v]) + "\n" for p, v in came.items() if os.path.exists(p))
    os.replace(tmp, os.path.join(d, FROM))


def trash(d, path, word="thrown back"):
    """Out of the music folder and into the Trash, never deleted (beside the app when the Trash can't be written).
    A mark of "OK" on it goes (okmark.py). Returns where it went, or "" when it couldn't be moved."""
    name, ext = os.path.splitext(os.path.basename(path))
    real = os.path.realpath(path)
    for folder in (os.path.expanduser("~/.Trash"), os.path.join(d, "Thrown back")):
        try:
            os.makedirs(folder, exist_ok=True)
            now = time.time()  # to the millisecond: a name of its own, so nothing in the Trash is written over
            to = os.path.join(folder, f"{name} ({word} {time.strftime('%Y-%m-%d %H%M%S', time.localtime(now))}"
                                      f".{int(now * 1000) % 1000:03d}){ext}")
            shutil.move(path, to)
            okmark.forget(d, real)
            return to
        except OSError:
            continue
    return ""


def throw_back(d, path, link, who, why, src=None, usb=False):
    """One file out: to the Trash, and remembered so the same file is never taken again. With usb (you threw it
    back on the page, or a file kept before is found wrong), its copy on the USB goes as well, the next time the USB
    is in (usb_tidy.py)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    peer, remote = src or load_from(d).get(path, ("", ""))
    to = trash(d, path)
    if not to:
        return False
    if usb:
        with open(os.path.join(d, USB_THROWN), "a") as f:
            f.write(f"{path}\t{size}\n")
    now = int(time.time())
    with open(os.path.join(d, WRONG), "a") as f:
        f.write("\t".join([link, str(now), str(size), peer, remote, who,
                           re.sub(r"\s+", " ", why).strip()]) + "\n")
    if who == "you":  # (its Undo on the page: where it was and where in the Trash it went)
        dump(d, THROWN, (thrown(d) + [{"link": link, "when": now, "size": size, "was": path, "trash": to}])[-300:])
    return to


def thrown(d):
    """The files you threw back, oldest first, as throw_back noted them (and note_thrown added to)."""
    try:
        with open(os.path.join(d, THROWN)) as f:
            rows = json.load(f)
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def note_thrown(d, to, **more):
    """Adds what else a throw-back changed (its name, the record it took off) to its note, for the Undo."""
    rows = thrown(d)
    for r in rows:
        if r.get("trash") == to:
            r.update(more)
    dump(d, THROWN, rows)


def banned(d):
    """sockseek's options, one a line: peers whose file you threw back are never asked again; peers whose file the
    check threw back come last (their other files may be fine)."""
    wrong = [w for w in load_wrong(d) if w[3] and "," not in w[3] and not w[3].startswith("-")]
    hard = sorted({w[3] for w in wrong if w[5] == "you"})
    soft = sorted({w[3] for w in wrong} - set(hard))
    return (["--banned-users", ",".join(hard)] if hard else []) + (["--pref-banned-users", ",".join(soft)] if soft else [])


def load_checked(d):
    try:
        with open(os.path.join(d, CHECKED)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def dump(d, name, what):
    tmp = os.path.join(d, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(what, f, ensure_ascii=False, indent=0)
    os.replace(tmp, os.path.join(d, name))


def check_all(d, slsk):
    """Looks once at every Soulseek file already kept (the ones from before this check, and any that changed). A file
    that doesn't look like its playlist song is only marked: the page shows it and asks before it's thrown back."""
    seen, secs, came, out = load_checked(d), lengths(d), load_from(d), {}
    names = load_names(d)  # (a song you gave a name: checked against it, as when it came)
    import aiff
    ff = aiff.ffmpeg()
    for link, name, path in load_got(d):
        try:
            st = os.stat(path)
        except OSError:
            continue
        flac = path.lower().endswith(".flac")
        old = seen.get(path)
        if isinstance(old, list) and old[:2] == [st.st_size, int(st.st_mtime)] and \
                (len(old) > 3 and old[3] or not flac or not ff):  # (a FLAC looked at before damage was: once more)
            out[path] = old
            if len(old) < 5:  # kept before the fake check was: its sound looked at once
                import audio
                out[path] = old[:3] + [old[3] if len(old) > 3 else 0, 1]
                out[path][2] = old[2] or audio.fake(path)
        else:
            hurt = damaged(path) if flac and ff else None
            out[path] = [st.st_size, int(st.st_mtime),
                         judge(path, checked_as(names, link, name), length_of(secs, link, name),
                               came.get(path, ("", ""))[1], damage=bool(hurt))]
            out[path] += [int(hurt is not None), 1]  # (played to its end: not again while the file stays the same)
    if out != seen:
        dump(d, CHECKED, out)
    return out


def sounds_wrong(d):
    """file -> why, for the kept files that sound like another song: recognise.py's answer (the audio's fingerprint,
    looked up on AcoustID) names a song with other words than the playlist's. Only when the match is a sure one."""
    try:
        with open(os.path.join(d, "recognised.json")) as f:
            known = {v.get("path"): v for v in json.load(f).values() if isinstance(v, dict) and v.get("names")}
    except (OSError, ValueError, AttributeError):
        return {}
    out, names = {}, load_names(d)
    for link, name, path in load_got(d):
        v = known.get(os.path.realpath(path))
        said = checked_as(names, link, name)
        said = said.partition(" - ")[2] or said
        want = words(spelled(said))
        if not v or not want or v.get("score", 0) < 0.9:
            continue
        if not any(len(alike(want, said, " ".join(n))) * 2 >= len(want) for n in v["names"]):
            artist, title = (list(v["names"][0]) + ["", ""])[:2]
            out[path] = f"it sounds like another song: {artist + ' - ' if artist else ''}{title}"[:160]
    return out


def suspects(d):
    """file -> why, for the kept files that don't look like, or don't sound like, their playlist song. Not the ones
    you marked OK on the page (okmark.py): they are neither shown nor thrown back by themselves."""
    out = sounds_wrong(d)
    out.update({p: v[2] for p, v in load_checked(d).items() if isinstance(v, list) and len(v) >= 3 and v[2]})
    fine = okmark.paths(d)
    return {p: why for p, why in out.items() if os.path.exists(p) and os.path.realpath(p) not in fine}


TRACK = re.compile(rb"https://soundcloud\.com/[\w-]+/[\w-]+")
OTHER = "you marked the file you had wrong or bad"  # a thrown-back file that wasn't Soulseek's (progress says so)


def _wide_links(blob):
    """Links in tags written in two-byte letters (UTF-16). Dropping the zero bytes can glue the next tag's name
    onto a link ('.../songTPE1'), so each one is cut back to what really is written in the file."""
    out, plain = [], TRACK.findall(blob)
    enc = "utf-16-le" if b"\xff\xfe" in blob or b"\xfe\xff" not in blob else "utf-16-be"  # by the text's byte-order mark
    for u in TRACK.findall(blob.replace(b"\0", b"")):
        while len(u) > 30 and u.decode().encode(enc) not in blob:
            u = u[:-1]
        if TRACK.fullmatch(u) and u.decode().encode(enc) in blob and u not in plain:
            out.append(u)
    return out


def links_inside(path):
    """SoundCloud track links written inside a file, the one named most first. The sync writes each artist's own
    file's link into it; a description in there may name other tracks too, so own() checks before it believes one."""
    try:
        with open(path, "rb") as f:
            blob = f.read(1 << 20)
            f.seek(max(os.path.getsize(path) - (1 << 20), len(blob)))
            blob += b"\0" + f.read()
    except OSError:
        return []
    n = {}
    for u in TRACK.findall(blob) + _wide_links(blob):
        n[u.decode()] = n.get(u.decode(), 0) + 1
    return sorted(n, key=lambda u: -n[u])


def own(d, path, ytdlp):
    """The track an artist's own file is: (SoundCloud link, name, the key archive.txt knows it by), or None. The
    file itself names its link; SoundCloud is asked once which track that is (the track's public page, no sign-in),
    and only a track the sync really downloaded, with this file's name, counts."""
    try:
        with open(os.path.join(d, "archive.txt")) as f:
            got = {" ".join(l.split()).lower() for l in f if l.strip()}
    except OSError:
        return None
    stem = norm(os.path.splitext(os.path.basename(path))[0])
    for link in links_inside(path)[:3]:
        try:
            said = subprocess.run([ytdlp, "--skip-download", "--no-playlist", "--ignore-no-formats-error",
                                   "--extractor-args", "soundcloud:formats=none", "--print",
                                   "%(extractor_key)s %(id)s\t%(uploader)s - %(title)s", link],
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=90).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        key, _, name = said.strip().partition("\n")[0].partition("\t")
        if key.lower() in got and norm(name) and (norm(name) in stem or stem in norm(name)):
            return link, re.sub(r"\s+", " ", name).strip(), key.lower()
    return None


def free_links(d, link):
    """The free-download links a track carries (its Free Download button, the links in its description): the ones
    freedl.py would fetch from."""
    out = [p[1] for p in rows_of(d, "buttons.tsv", 3) if p[0] == link and p[1]]
    try:
        with open(os.path.join(d, ".listing"), errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r.get("webpage_url") == link:
                        out += [u.rstrip(".,") for u in re.findall(r"https?://[^\s\"'<>)]+", r.get("description") or "")]
                except (ValueError, AttributeError):
                    pass
    except OSError:
        pass
    return out


def add_lines(d, name, new):
    """Adds the lines a file doesn't hold yet (free-tried.txt, blocked-originals.txt)."""
    try:
        with open(os.path.join(d, name)) as f:
            there = {l.strip() for l in f}
    except OSError:
        there = set()
    new = [x for x in dict.fromkeys(new) if x and x not in there]
    if new:
        with open(os.path.join(d, name), "a") as f:
            f.writelines(x + "\n" for x in new)
    return new


def bad_other(d, path, ytdlp):
    """"Wrong or bad file" for a song that didn't come from Soulseek. To the Trash, never taken again, and its track
    goes back on the to-get list so another copy is looked for:
      a free download (or a file picked up from Downloads): its note in free.tsv goes, and its free link isn't
        fetched from again (free-tried.txt);
      the artist's own file: counted as not got from now on (blocked-originals.txt, as the safety check does it),
        so the sync never downloads that same file again;
      a file The Crate has no note of: only to the Trash.
    Returns (how many went, the tracks back on the list as (link, name, seconds)), or a sentence when it must stay."""
    free = rows_of(d, "free.tsv", 3)
    mine = [r for r in free if r[2] == path]
    track = None
    if not mine and links_inside(path):  # the artist's own file, by the look of it
        track = own(d, path, ytdlp)
        if not track:
            return ("Couldn't check with SoundCloud which song this file is, so it stays where it is. "
                    "Try again when you're online.")
    secs = round(inside(path)[0])  # its real length: this file is the playlist's version
    link, name = (mine[0][0], mine[0][1]) if mine else track[:2] if track else ("", "")
    to = throw_back(d, path, link, "you", OTHER, ("", ""), usb=True)
    if not to:
        return 0, []
    if mine:
        tmp = os.path.join(d, "free.tsv.tmp")
        with open(tmp, "w") as f:
            f.writelines("\t".join(r) + "\n" for r in free if r[2] != path)
        os.replace(tmp, os.path.join(d, "free.tsv"))
        note_thrown(d, to, name=name, free=mine[0], tried=add_lines(d, "free-tried.txt", free_links(d, link)))
    elif track:
        note_thrown(d, to, name=name, blocked=add_lines(d, "blocked-originals.txt", [track[2]]))
    else:
        note_thrown(d, to, name=os.path.splitext(os.path.basename(path))[0])
    return 1, ([(link, name, secs)] if link else [])


def bad(d, slsk, file="", ytdlp="yt-dlp", damaged_only=False):
    """From the page: one song on the Mac is the wrong song or a bad file (file: where it is inside the music
    folder), or, with no file, every Soulseek file the check marked. Each goes to the Trash, is never taken again,
    its track is back on the to-get list, and its copy on the USB goes too (USB_THROWN; usb_tidy.py).
    Returns how many went (or a sentence saying why one must stay)."""
    marked, secs, kept, back = suspects(d), lengths(d), [], []
    if damaged_only:  # (by itself, after a sync: only the damaged ones; the others wait for you on the page)
        marked = {p: why for p, why in marked.items() if why == DAMAGED}
    root = os.path.normpath(slsk)
    want = os.path.normpath(os.path.join(root, file)) if file else ""
    if file and (not want.startswith(root + os.sep) or not want.lower().endswith(AUDIO) or not os.path.isfile(want)):
        return 0  # only a song in the music folder
    with locked(d):
        for link, name, path in load_got(d):
            mine = os.path.normpath(path) == want if file else path in marked
            to = mine and os.path.exists(path) and throw_back(
                d, path, link, "you" if file else "check",
                ("you marked it wrong or bad" + (": " + marked[path] if path in marked else "")) if file
                else marked[path], usb=True)
            if to:
                back.append((link, name))
                if file:
                    note_thrown(d, to, name=name, got=[link, name, path])
            else:
                kept.append([link, name, path])
        if file and not back and os.path.isfile(want):
            if want in finished(slsk).values() or want in finished(os.path.join(slsk, OLD)).values():
                # Soulseek's, though its track has left the playlists: nothing to look for again
                to = throw_back(d, want, "", "you", "you marked it wrong or bad", usb=True)
                if to:
                    note_thrown(d, to, name=os.path.splitext(os.path.basename(want))[0])
                return 1 if to else 0
            went = bad_other(d, want, ytdlp)
            if isinstance(went, str) or not went[1]:
                return went if isinstance(went, str) else went[0]
            for link, name, length in went[1]:
                back.append((link, name))
                secs[link] = secs.get(link) or length
            kept = None  # (soulseek.tsv is as it was)
        if back:
            if kept is not None:
                save_got(d, kept)
            tsv = os.path.join(d, "to-buy.tsv")
            try:
                with open(tsv) as f:
                    lines = f.read().splitlines()
            except OSError:
                lines = []
            there, skip = {l.split("\t")[1] for l in lines if l.count("\t")}, ignore.Ignored(d)
            lines += [f"{name}\t{link}\t\t{round(secs.get(link, 0)) or ''}" for link, name in back
                      if link not in there and not skip.has(link, name)]
            with open(tsv + ".tmp", "w") as f:
                f.write("".join(l + "\n" for l in lines))
            os.replace(tsv + ".tmp", tsv)
    return len(back)


def late_ignored(d, done, got):
    """Files sockseek got for a song marked "Don't get this song" while its search was already on (the song is off
    the to-get list by then, so nothing above took the file): on this run's search list, not kept, and searched for that
    song (SEARCHED: under a name you gave it too), or its artist and title both in an ignored song's name."""
    names = [ignore.fold(r.get("name")) for r in ignore.load(d)]
    names = [n for n in names if n]
    if not names and not ignore.Ignored(d):
        return []
    skip = ignore.Ignored(d)
    for_ = {(r[1].lower(), r[2].lower()): r[0] for r in rows_of(d, SEARCHED, 4)}
    try:
        with open(os.path.join(d, "soulseek.csv"), newline="") as f:
            asked = {(r.get("Artist", "").lower(), r.get("Title", "").lower()) for r in csv.DictReader(f)}
    except OSError:
        return []
    kept = {os.path.realpath(g[2]) for g in got}
    out = []
    for (artist, title), p in done.items():
        a, t = ignore.fold(artist), ignore.fold(title)
        if (artist, title) in asked and t and os.path.realpath(p) not in kept and os.path.exists(p) \
                and (skip.has(for_.get((artist, title), "")) or any(t in n and a in n for n in names)):
            out.append(p)
    return out


def record(d, slsk, turn=False):
    """Adds what sockseek got to soulseek.tsv and takes those tracks off to-buy.tsv (got once, never again). First
    each new file is looked at (judge): one that isn't the playlist's song is thrown back and its track stays on
    the list. Only a search that was made brings anything (reached(); turn: the ones of the turn just over, TURN), never
    a file an earlier run left under a spelling this one has yet to come to."""
    done, tried = finished(slsk), reached(d, turn)
    if tried is not None:
        tried = {(a.lower(), t.lower()) for a, t in tried}
        done = {k: p for k, p in done.items() if k in tried}
    with locked(d):  # with the page's "Wrong or bad file" (bad): one writer at a time
        got = load_got(d)
        have = {g[0] for g in got}
        src, secs, wrong, came = sources(d), lengths(d), load_wrong(d), load_from(d)
        names = load_names(d)
        fine = okmark.paths(d)  # marked OK on the page while this sync was still on it: kept as it is
        # what the run whose files these are searched for each track (SEARCHED): a file counts only for the track
        # it was searched for, by the name it was searched by (the name changed since, or another run searched the
        # same words for another song). Before that file was kept: its own search, then the other ways (ALSO).
        # With that record, a track that run didn't search gets nothing from it, even a file under its own name: Search
        # now for one of two tracks with the same name leaves the other's alone.
        ran = searched(d)
        other = {}
        for r in (alsos(d) if ran is None else ()):
            other.setdefault(r[0], []).append((r[1], r[2]))
        # a file another track already holds (its own search, a free download, a library copy) is never this
        # track's: never judged against this one's length, never trashed as its second copy
        held = {os.path.realpath(g[2]) for g in got} | {os.path.realpath(r[2]) for f in ("free.tsv", "library.tsv")
                                                         for r in rows_of(d, f, 3)}
        for link, name, artist, title, _ in to_get(d):
            if ran is not None and link not in ran:
                continue
            # its own search first, then the other way it was searched (also())
            mine_, alt = (ran or {}).get(link, ([], []))
            if mine_:
                artist, title = mine_[0]
            ways = [(artist, title)] + (alt if ran is not None else other.get(link, []))
            mykey = (artist.lower(), title.lower())
            own = done.get(mykey)
            found, by = [], {}
            for k in [(a.lower(), t.lower()) for a, t in ways]:
                p = done.get(k)
                if p and p not in by and os.path.exists(p) and os.path.realpath(p) not in held:
                    found.append(p)
                    by[p] = k
            if link in have:
                continue
            for p in found:
                if link in have:  # one of its searches already brought a file it kept this run: no double left
                    if trash(d, p, "a second copy"):
                        print(f"not kept, a second copy: {os.path.basename(p)}")
                    continue
                at = src.get(by[p], ("", ""))  # the peer and file of the search that brought this one
                mine = [w for w in wrong if w[0] == link]
                fakes = sum(w[5] == "check" and w[6].startswith(FAKE) for w in mine)
                ok = os.path.realpath(p) in fine
                # a song you gave a name is checked against that name, not the playlist's (the file is named after it)
                said = (f"{artist} - {title}" if artist else title) if link in names else name
                why = "" if ok else judge(
                    p, said, length_of(secs, link, name), at[1], {int(w[2]) for w in mine}, sound=fakes < FAKE_TRIES)
                who = maker(title)[0]
                # found the other way ("Levity - Toxic"): the version's maker must be named in the peer's file or
                # its tags, so the original song of the same length is never taken for the flip
                # (the peer's file name only: Soulseek matches every searched word anywhere in the path, so a
                # folder named after the maker says nothing)
                if not why and not ok and p != own and words(who) and not has_all(who, words(who), [
                        at[1].replace("\\", "/").rsplit("/", 1)[-1], *inside(p)[1:]]):
                    why = f"{who} isn't named on it"
                # found by its title alone: the artist must be named on the peer's file (its folders too: the
                # artist wasn't searched, so they say something) or in its tags, or it's another artist's song.
                # Every word of the artist's name, short ones too ("U2"): one shared first name says nothing.
                if not why and not ok and p != own and not by[p][0] and artist.strip() and not named_on(
                        artist, [at[1].replace("\\", "/"), *inside(p)[1:]]):
                    why = f"{artist} isn't named on it"
                # found by a search whose title wasn't the song's (title and artist the other way round: sockseek may
                # then have asked for the artist's name alone, and with no length to check, any song of theirs would
                # do): the song's own title must be on the peer's file name or in its title tag
                # (a title with no word to read, "童話": nothing to check it by, the other checks only)
                # (the other way round is told by the pair, not by shared words: "DJ Snake - Snake Dance" searched
                # as "Snake Dance - DJ Snake" shares "snake", and "dance" must still be on it)
                flipped = bool(_toks(artist)) and _toks(by[p][1]) == _toks(artist) and _toks(by[p][0]) == _toks(title)
                if not why and not ok and p != own and by[p][1] and _toks(title) and (
                        flipped or not (set(_toks(title)) - FILLER) & set(_toks(by[p][1]))) and not titled(
                        title, [at[1].replace("\\", "/").rsplit("/", 1)[-1], inside(p)[2]]):
                    why = f"{title} isn't named on it"[:160]
                if why and throw_back(d, p, link, "check", why, at, usb=True):  # (harmless if it never reached the USB)
                    print(f"thrown back, not the playlist's song: {os.path.basename(p)} ({why})")
                    continue
                if p != own and link in names:  # found under another spelling of the name you gave it: named it
                    import searchname
                    p = searchname.name_file(p, artist, title)
                got.append([link, name, p])
                have.add(link)
                held.add(os.path.realpath(p))
                came[p] = at
        for p in late_ignored(d, done, got):
            if trash(d, p, "ignored"):
                print(f"not kept, you said don't get it: {os.path.basename(p)}")
        save_got(d, got)
        save_from(d, came)
        path = os.path.join(d, "to-buy.tsv")
        try:
            with open(path) as f:
                rows = [l for l in f if l.split("\t")[1:2] and l.split("\t")[1] not in have]
            with open(path + ".tmp", "w") as f:
                f.writelines(rows)
            os.replace(path + ".tmp", path)
        except OSError:
            pass
    check_all(d, slsk)
    strays(d, slsk)
    if any(why == DAMAGED for why in suspects(d).values()):  # a damaged file already kept: thrown back by itself and
        print(f"thrown back, damaged: {bad(d, slsk, damaged_only=True)} file(s), looked for again")  # looked for anew


def _key(p):
    """A file's name as the Mac's disk compares it: case and accent spelling don't matter."""
    return unicodedata.normalize("NFC", p).casefold()


def from_soulseek(d, slsk):
    """Every file in the music folder that was a Soulseek download, or was made from one (moved in by flatten(),
    converted to AIFF or MP3), as _key()s of their paths inside the music folder."""
    rel = lambda p: _key(os.path.relpath(p, slsk))
    out = {rel(r[0]) for r in rows_of(d, FROM, 3)} | {rel(r[1]) for r in rows_of(d, MOVED, 2)}
    for r in rows_of(d, "dj-converted.tsv", 4):  # (in the order they were made: a FLAC to AIFF, then to MP3)
        if _key(r[0]) in out:
            out.add(_key(r[1]))
    return out


def strays(d, slsk):
    """A Soulseek file left under the name of a track still to get after a file for it was thrown back (its MP3
    copy, say): looked at as a new download is, and a wrong one is thrown back and leaves the USB as well. Only a
    file that came from Soulseek: a purchase, a free download, a friend's song or the artist's own file is never
    judged here. Songs waiting for a better copy (better.tsv) keep the copy they have. Returns how many."""
    try:
        with open(os.path.join(d, BETTER), errors="replace") as f:
            better = {(l.split("\t") + [""])[1] for l in f}
    except OSError:
        better = set()
    try:
        names = os.listdir(slsk)
    except OSError:
        return 0
    n = 0
    with locked(d, ".inbox.lock"), locked(d):  # (the Downloads pickup moves files in before it notes them)
        def ino(p):
            try:
                st = os.stat(p)
                return st.st_dev, st.st_ino
            except OSError:
                return None
        kept = {ino(p) for p in [g[2] for g in load_got(d)] + [r[2] for r in rows_of(d, "free.tsv", 3)]
                + list(okmark.paths(d))} - {None}
        ours, secs, wrong = from_soulseek(d, slsk), lengths(d), load_wrong(d)
        thrown = {w[0] for w in wrong}
        want = {_key(name): (link, name) for link, name, *_ in to_get(d)
                if link in thrown and link not in better and "/" not in name}
        for f in names:
            stem, ext = os.path.splitext(f)
            link, name = want.get(_key(stem), ("", ""))
            p = os.path.join(slsk, f)
            if (not link or ext.lower() not in AUDIO or _key(f) not in ours or not os.path.isfile(p)
                    or ino(p) in kept):
                continue
            why = judge(p, name, length_of(secs, link, name), "", {int(w[2]) for w in wrong if w[0] == link},
                        sound=False)
            if why and throw_back(d, p, link, "check", why, usb=True):
                print(f"thrown back, not the playlist's song: {f} ({why})")
                n += 1
    return n


# sockseek's per-track log lines ("[004] SongJob: failed [No search results]: Artist - Title"), in plain words.
JOB = re.compile(r"SongJob: (searching|downloading|succeeded|failed)(?: \[([^\]]*)\])?: (.*)")
TURN_OVER = "(this turn is over)"  # soulseek.sh's line after each turn's: what sockseek was still on, it left
WHY = {
    "no search results": "Not on Soulseek in top quality (lossless or a real 320 MP3, same length).",
    "all downloads failed": "On Soulseek, but everyone sharing it was offline or busy. The app will try again next sync.",
}


def progress(d, live):
    """SoundCloud link -> (state, why) for each track still to get, from sockseek's logs: "searching" or
    "downloading" while a sync is on it right now, "queued" when this sync will look for it, else "missing" with
    the reason from the last time Soulseek looked. live: a sync is running and its Soulseek step has started."""
    looked = set()  # the searches the pass going now has come to

    def events(log, looked=None):
        last, ended, going = {}, {}, {}  # link -> its latest state; its latest search that ended; the one still going
        for line, label in lines_of(d, log):
            if line.startswith(TURN_OVER):  # (stopped midway: as if that search was never begun)
                for link, lab in going.items():
                    last.pop(link, None)
                    if link in ended:
                        last[link] = ended[link]
                    (looked if looked is not None else set()).discard(lab)
                going = {}
                continue
            m = JOB.search(line)
            if not m or "cancel" in (m.group(2) or "").lower():
                continue
            lab = which(label, m.group(3).rstrip("\n"))
            if lab is None:
                continue
            link = label[lab]
            last[link] = (m.group(1), (m.group(2) or "").lower())
            if m.group(1) in ("succeeded", "failed"):
                ended[link] = last[link]
                going.pop(link, None)
            else:
                going[link] = lab
            if looked is not None:
                looked.add(lab)
        return last
    # soulseek-run.log: every finished pass (of this sync while one runs, else of the last one);
    # soulseek-pass.log: the pass running now (lossless first, then 320 MP3 for what that didn't find).
    done, now = events("soulseek-run.log"), events("soulseek-pass.log", looked) if live else {}
    # queued: searched for in the pass going now; more: in a way still to come (a later turn). None once the passes are
    # over, while the same sync goes on to the cues and the USB.
    queued, more = set(), set()
    if live:
        import searchname
        going = os.path.exists(os.path.join(d, searchname.PASS))
        try:
            with open(os.path.join(d, "soulseek.csv"), newline="") as f:
                want = {(r["Artist"], r["Title"]) for r in csv.DictReader(f)}
            asked = [(link, query(artist, title)) for link, artist, title in run_asked(d)
                     if going and (artist, title) in want]
            over = passed_over(d, bool(searchname._links(d, searchname.RUNNING)))
            own = {query(*r[1:3]) for r in rows_of(d, SEARCHED, 4) if r[3] == "1"}
            try:
                with open(os.path.join(d, TURN_NO)) as f:
                    last = f.read().strip() == "3"  # (its last turn: only songs' own searches are left)
            except OSError:
                last = False
            queued, more = {link for link, _ in asked}, {link for link, q in asked if q not in looked and (
                not over(link) if q in own else not last and not over(link, q))}
        except (OSError, KeyError):
            pass
    miss, t, thrown = load_missed(d), time.time(), strikes(d)
    soon = os.path.exists(os.path.join(d, AGAIN))  # a file was just thrown back: a search starts as soon as it can
    out = {}
    for link, name, artist, title, _ in to_get(d):
        state, reason = (now.get(link) or ("queued", "")) if link in queued else done.get(link, ("", ""))
        if state in ("failed", "succeeded") and link in more:  # (succeeded, and still to get: its file was thrown back)
            state = "queued"
        m = miss.get(link)
        if m and m[0] != query(artist, title):
            m = None
        if live and state in ("searching", "downloading", "queued"):
            out[link] = (state, "")
        elif link in thrown and state in ("", "succeeded"):  # the file Soulseek brought last was thrown back
            n, when, who, said = thrown[link]
            if soon and not resting(thrown[link], t):
                out[link] = ("queued", "")
                continue
            again = ("on " + time.strftime("%b %-d", time.localtime(when + STRIKE_DAYS * 86400))
                     if resting(thrown[link], t) else "next sync")
            what = f"Soulseek's file wasn't this song ({said})" if who != "you" else \
                "you threw back the file you had" if said == OTHER else "you threw back Soulseek's file"
            out[link] = ("missing", f"Not found yet: {what}. Looks for another copy {again}.")
        elif state == "failed" and reason != "no search results":
            out[link] = ("missing", WHY.get(reason, f"Soulseek: {reason}." if reason else "Not found on Soulseek."))
        elif m and m[1] > 0:  # nothing on Soulseek the last time(s) it looked: when it looks again (0: not every
            # way was tried yet, see missed(), so nothing says it isn't there)
            when = next_look(m)
            again = "next sync" if when <= t else "on " + time.strftime("%b %-d", time.localtime(when))
            out[link] = ("missing", f"{WHY['no search results'][:-1]}; looks again {again}.")
        else:  # not looked for yet, not to the end, or only by an older search (SEARCH): looked for next sync
            out[link] = ("missing", "")
    return out

if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] not in ("prepare", "record", "missed", "banned", "turn", "tally", "ways") or (
            len(sys.argv) > 4 and sys.argv[1] not in ("missed", "turn", "record")) or (
            sys.argv[1] == "turn" and sys.argv[4:] not in (["1"], ["2"], ["3"])) or (
            sys.argv[1] == "record" and sys.argv[4:] not in ([], ["turn"])) or (
            sys.argv[1] == "missed" and not sys.argv[4:]):
        sys.exit(__doc__)
    if sys.argv[1] == "banned":
        print("\n".join(banned(sys.argv[2])))
    elif sys.argv[1] == "turn":
        print(turn(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    elif sys.argv[1] == "record":
        record(sys.argv[2], sys.argv[3], bool(sys.argv[4:]))
    elif sys.argv[1] == "tally":
        print(*tally(sys.argv[2], sys.argv[3]))
    elif sys.argv[1] == "ways":
        print(ways_left(sys.argv[2]))
    elif sys.argv[1] == "missed":
        missed(sys.argv[2], sys.argv[3], *sys.argv[4:])
    else:
        prepare(sys.argv[2], sys.argv[3])
