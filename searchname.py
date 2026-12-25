"""A song Soulseek hasn't found yet, searched under a name you give it (the ⋯ menu's "Search with a different name").

The name is kept (soulseek.NAMES: link, artist, title, when) and every later pass searches it in place of the guess
from the playlist's name (soulseek.to_get). Nothing on the Mac is renamed: a file found for it is named after it.
"Search now" runs Soulseek for those songs alone (soulseek-now.sh with QUEUE), trying the name's other spellings
too (ways()), within the same search limits, quality rules and file checks as every pass. status() is what the
song's row shows while that runs and after."""
import json
import os
import re
import sys
import tempfile
import time
import unicodedata

import soulseek

QUEUE = ".soulseek-only"  # links asked for now, waiting for their run (soulseek-now.sh moves it to RUNNING)
RUNNING = ".soulseek-only.now"  # the links the run going now is for
WAITING = ".soulseek-waiting"  # when the run's next search may start (Soulseek's search limit, soulseek.sh)
ASKED = "soulseek-asked.json"  # link -> [when Search now was pressed, when its run ended (0: not yet)]
LOCK = ".searchname.lock"  # one change at a time to NAMES and ASKED (the page's requests, soulseek-now.sh's ended)
KEEP = 3600  # a result shows on the song's row for an hour after its run ended
# Names tried per song. Each is searched in both passes (lossless, then 320 MP3), so up to twice that many
# searches; sockseek spaces them out under Soulseek's limit (34 every 220 s), so more names only take longer.
MAX = 10
# What to_get() and status() read: state() in app.py reads them again only when one of these changed.
PASS = ".soulseek-pass"  # the pass going now: "lossless" or "mp3" (soulseek.sh writes it, removes it at the end)
INPUTS = ("to-buy.tsv", soulseek.BETTER, "ignored.json", soulseek.NAMES, ASKED, QUEUE, RUNNING, WAITING, ".running",
          "soulseek.tsv", "soulseek.csv", soulseek.ALSO, soulseek.SEARCHED, PASS, "soulseek-pass.log",
          "soulseek-missed.tsv")
SPLIT = re.compile(r"\s+(?:&|and|x|vs\.?|b2b|with|feat\.?|ft\.?|featuring)\s+|\s*[,&]\s*", re.I)


def guess(name):
    """(artist, song) for the form, from the playlist's name for it: the SoundCloud uploader is dropped when the title
    names the artist ("budigod - Eric Reprid - KPOP" -> ("Eric Reprid", "KPOP")); promo tags go."""
    artist, title = soulseek.split(name)
    return soulseek.tidy(artist), soulseek.tidy(title)


def uploader(name):
    """The SoundCloud uploader in "Uploader - Artist - Title" ("" when the name has no " - ")."""
    up, _, rest = re.sub(r"\s+[–—]\s+", " - ", name or "").partition(" - ")
    return up.strip() if rest else ""


def _plain(s):
    """No accents, no punctuation: "Beyoncé - Déjà Vu!" -> "Beyonce - Deja Vu"."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&]|_", " ", s)).strip()


def spellings(s):
    """The same word written joined, hyphenated or spaced: KPOP / K-POP / K Pop, Hip-Hop / HipHop / Hip Hop."""
    out = []
    for m in re.finditer(r"\b([A-Za-z]+)-([A-Za-z]+)\b", s):  # K-POP -> KPOP, K POP
        out += [s[:m.start()] + m.group(1) + m.group(2) + s[m.end():], s[:m.start()] + m.group(1) + " " + m.group(2) + s[m.end():]]
    for m in re.finditer(r"\b([A-Za-z]) ([A-Za-z]{2,})\b", s):  # K Pop -> KPop, K-Pop
        out += [s[:m.start()] + m.group(1) + m.group(2) + s[m.end():], s[:m.start()] + m.group(1) + "-" + m.group(2) + s[m.end():]]
    for m in re.finditer(r"(?<![\w-])([A-Z])([A-Z]{2,5})(?![\w-])", s):  # KPOP -> K-POP, K Pop (not the POP of K-POP)
        out += [s[:m.start()] + m.group(1) + "-" + m.group(2) + s[m.end():],
                s[:m.start()] + m.group(1) + " " + m.group(2).capitalize() + s[m.end():]]
    return out


def ways(artist, title, up="", secs=""):
    """Every name a song is searched under, best first (at most MAX): artist + title, title + artist, no accents or
    punctuation, and joined / hyphenated / spaced spellings. With its length known only (the length check is what
    keeps a looser search from taking another song), also the title alone (two words or more), each artist of
    "A & B", "A x B", "A feat. B", the title without its featured artists, and the SoundCloud uploader as the artist."""
    a, t = re.sub(r"\s+", " ", artist or "").strip(), re.sub(r"\s+", " ", title or "").strip()
    out = [(a, t)]
    if a:
        out.append((t, a))
    # the title alone: only with its length known, and never for an artist with no word to look for (nothing could
    # say a file found that way is theirs), nor for a title of one word: it brings back more than sockseek can hold
    alone = bool(secs and a and soulseek.named_on(a, a) and not soulseek.one_word(t))
    if alone:
        out.append(("", t))
    out.append((_plain(a), _plain(t)))
    out += [(a, x) for x in spellings(t)] + [(x, t) for x in spellings(a)]
    if secs:
        parts = [p.strip() for p in SPLIT.split(a) if p.strip()]
        if len(parts) > 1:
            out += [(p, t) for p in parts]
        core, feat = soulseek.feats(t)
        if feat:
            out.append((a, core))
        if up and up.lower() != a.lower():
            out.append((up, t))
    seen, keep = set(), []
    for x, y in out:
        k = (x.lower(), y.lower())
        if y and k not in seen and (x or not a or alone):  # (an artist that is all symbols has no plain spelling)
            seen.add(k)
            keep.append((x, y))
    return keep[:MAX]


def save(d, link, artist, title):
    """Keeps the name for this song (soulseek.NAMES); every later pass searches it. Returns an error line or None."""
    artist, title = (re.sub(r"[\t\r\n]+", " ", str(x or "")).strip()[:200] for x in (artist, title))
    if not title:
        return "Type the song's name."
    with soulseek.locked(d, LOCK):  # (read, changed and written whole: never over another change made meanwhile)
        names = soulseek.load_names(d)
        names[link] = (artist, title, time.time())
        _write(os.path.join(d, soulseek.NAMES), "".join(f"{k}\t{a}\t{t}\t{int(w)}\n" for k, (a, t, w) in names.items()))
    return None


def _write(path, text):
    """Written whole or not at all: a temp file of its own beside it (mkstemp), then moved over it."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=os.path.basename(path) + ".")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _links(d, file):
    try:
        with open(os.path.join(d, file)) as f:
            return [l.strip() for l in f if l.strip()]
    except OSError:
        return []


def _asked(d):
    """link -> (when Search now was pressed, when its run ended or 0)."""
    try:
        with open(os.path.join(d, ASKED)) as f:
            got = json.load(f)
        return {str(k): (float(v[0]), float(v[1])) for k, v in got.items()}
    except (OSError, ValueError, AttributeError, TypeError, IndexError, KeyError):
        return {}


def _keep(d, asked):
    _write(os.path.join(d, ASKED), json.dumps({k: list(v) for k, v in asked.items()}))


def ask(d, link):
    """Search now: the song joins the queue for its own run (soulseek-now.sh), and its row shows how it goes."""
    with soulseek.locked(d, LOCK):
        if link not in _links(d, QUEUE):
            with open(os.path.join(d, QUEUE), "a") as f:
                f.write(link + "\n")
        asked = {k: v for k, v in _asked(d).items() if max(v) > time.time() - 86400}
        asked[link] = (time.time(), 0.0)
        _keep(d, asked)


def take(d):
    """soulseek-now.sh, as its run starts: the queue becomes the run's (RUNNING), True. An empty queue (a request
    whose write failed, a full disk) is removed instead, False: left, the page would start a run for it again and
    again, each searching every song."""
    with soulseek.locked(d, LOCK):  # (never while the page adds to it)
        q = os.path.join(d, QUEUE)
        try:
            if os.path.getsize(q):
                os.replace(q, os.path.join(d, RUNNING))
                return True
            os.remove(q)
        except OSError:
            pass
        return False


def ended(d):
    """soulseek-now.sh, as its run ends (or stops): the songs it was for show their result for KEEP from now."""
    with soulseek.locked(d, LOCK):
        run, asked = _links(d, RUNNING), _asked(d)
        now = time.time()
        if any(link in asked for link in run):
            _keep(d, {k: (v[0], now) if k in run else v for k, v in asked.items()})


def only(d):
    """The links the run going now is for (soulseek-now.sh sets SLSK_ONLY to RUNNING's path), or None: every song."""
    path = os.environ.get("SLSK_ONLY")
    return set(_links(os.path.dirname(path), os.path.basename(path))) if path else None


def _alive(d):
    try:
        with open(os.path.join(d, ".running")) as f:
            os.kill(int(f.read().strip()), 0)
        return True
    except (OSError, ValueError):
        return False


def _searched(d, log, labels):
    """The labels sockseek has started searching in DIR/log."""
    out = set()
    try:
        with open(os.path.join(d, log), errors="replace") as f:
            for line in f:
                m = soulseek.JOB.search(line)
                if m and m.group(1) == "searching":
                    rest = m.group(3).rstrip("\n")
                    out |= {lab for lab in labels if rest == lab or rest.startswith(lab + ": ")}
    except OSError:
        pass
    return out


def status(d, now=None):
    """link -> what its row shows after Search now: {"state": "queued"} (its run hasn't started: a sync or another
    search is still going), {"state": "waiting"} (Soulseek's search limit), {"state": "searching", "n", "m", "mp3"}
    (n of its m names searched in this pass; mp3: the 320 MP3 pass, after the lossless one),
    {"state": "found", "file"}, {"state": "missing", "again": "Dec 19" | "next sync"}; each with the song's "name". Only songs asked within the
    last hour, or still queued or running."""
    now = now or time.time()
    asked, queued = _asked(d), set(_links(d, QUEUE))
    running = set(_links(d, RUNNING)) if _alive(d) else set()
    got = {g[0]: g[2] for g in soulseek.load_got(d)}
    rows, names, thrown = {}, {g[0]: g[1] for g in soulseek.load_got(d)}, soulseek.strikes(d)
    for link, name, artist, title, _ in soulseek.to_get(d):
        rows[link], names[link] = (artist, title), name
    out, stop = {}, soulseek.stopped(d)
    for link, (pressed, done) in asked.items():
        # shown for KEEP after its run ended (until then: while queued or running, however long that takes)
        when = done if done >= pressed else pressed
        if link in got and link not in running:
            if when > now - KEEP or link in queued:
                out[link] = {"state": "found", "file": os.path.basename(got[link])}
        # (sockseek stopped on it in this run: it isn't searched any more, though the run goes on)
        elif link in running and not (link in stop and stop[link][2] and stop[link][1] >= int(pressed)):
            try:
                with open(os.path.join(d, WAITING)) as f:
                    wait = float(f.read().strip() or 0)
            except (OSError, ValueError):
                wait = 0
            if wait > now:
                out[link] = {"state": "waiting"}
                continue
            mine = [(a, t) for k, a, t in soulseek.run_asked(d) if k == link]
            try:
                import csv
                with open(os.path.join(d, "soulseek.csv"), newline="") as f:
                    want = {(r["Artist"], r["Title"]) for r in csv.DictReader(f)}
            except (OSError, KeyError):
                want = set()
            labels = {soulseek.query(a, t) for a, t in mine if (a, t) in want}
            pass_log = os.path.join(d, "soulseek-pass.log")
            try:  # the pass going now, as soulseek.sh says it (a Fast run has no lossless pass at all)
                with open(os.path.join(d, PASS)) as f:
                    mp3 = f.read().strip() == "mp3"
            except OSError:
                mp3 = False
            n = len(_searched(d, "soulseek-pass.log", labels)) if os.path.exists(pass_log) else 0
            out[link] = {"state": "searching", "n": n, "m": len(labels), "mp3": mp3}
        elif link in queued:
            out[link] = {"state": "queued"}
        elif (when > now - KEEP or link in running) and link in rows:
            m = soulseek.load_missed(d).get(link)
            nxt = soulseek.next_look(m) if m and m[0] == soulseek.query(*rows[link]) else 0
            if soulseek.resting(thrown.get(link), now):  # only wrong files, 3 in a row: a rest first (prepare)
                nxt = max(nxt, thrown[link][1] + soulseek.STRIKE_DAYS * 86400)
            out[link] = {"state": "missing",
                         "again": time.strftime("%b %-d", time.localtime(nxt)) if nxt > now else "next sync"}
    for link in out:  # (a found song is off the to-get list: its row on the page is drawn from this)
        out[link]["name"] = names.get(link, "")
    return out


def name_file(p, artist, title):
    """A file found under another of the name's spellings ("KPOP - Eric Reprid") takes the name itself ("Eric Reprid
    - KPOP"); left as it is when that name is taken. Returns its path. Never over another file: a second name is
    made first (a link, which fails if the name is there, even one that appeared just now), then the old one goes."""
    base = re.sub(r"[/:\x00-\x1f]+", " ", f"{artist} - {title}" if artist else title).strip(" .")
    to = os.path.join(os.path.dirname(p), base + os.path.splitext(p)[1])
    if not base or os.path.basename(p) == os.path.basename(to):
        return p
    try:
        os.link(p, to)
    except OSError:  # (taken, or a disk without links: left as it is)
        return p
    try:
        os.remove(p)
        return to
    except OSError:
        os.remove(to)  # (the second name only: the file keeps its first)
        return p


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "ended":
        ended(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "take":
        sys.exit(0 if take(sys.argv[2]) else 1)
    else:
        sys.exit("usage: searchname.py ended|take <dir>")
