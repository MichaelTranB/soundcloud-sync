"""Listens to each track once and writes what a DJ deck wants to know: tempo (BPM), musical key, length, and the tags
already inside the file. Run by dj.py with the private Python that has Essentia and Mutagen (see install.sh); the
rest of The Crate stays standard-library only and works without it (tracks then reach the decks unanalysed).

    dj_analyze.py <music folder> <cache.json> [relative paths, one per line, on stdin]

Only files that changed since the last run (size or time) are analysed again. The tempo is counted twice, by two
different counters ("bpm" and "bpm2"): tempo.py shows The Crate's own count only where they agree.

Each song also gets a full analysis as a deck makes one (beats.py: tempo, beat grid, bars, waveforms), right after
it's downloaded, whether or not the USB is in: "grid" in the cache, and its rekordbox and Engine DJ files in
dj-grids/<grid_id>/ beside the cache (anlz.py). The USB's libraries are given them when the song is copied there, so
rekordbox and the decks show it analysed. Where Beat This is set up (optional), it counts the tempo a third time
("bpm3"), and a song where it says otherwise goes on the page's "check tempo" list."""
import json, os, re, shutil, sys, time, uuid
from multiprocessing import Pool

VERSION = 2  # raise it to listen to everything again after a change to how tempo or key is found
GRID_VERSION = 1  # raise it to draw every beat grid and waveform again (beats.py, anlz.py)
FINE = 1  # a grid drawn since beats.tempo goes by the whole song ("fine" in a song's note: coarse())
GRIDS = "dj-grids"
WAS = "was"  # in a song's folder there: its rekordbox files from before its grid was drawn again (keep())
FLAT = {"Db": "C#", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb"}


def tags(path):
    """Title, artist, album, genre, year, comment, label and the audio facts, whatever the file type."""
    import mutagen
    out = {}
    try:
        f = mutagen.File(path, easy=False)
    except Exception:
        f = None
    if f is None:
        return out
    info = f.info
    out["length"] = round(getattr(info, "length", 0) or 0, 2)
    out["bitrate"] = int((getattr(info, "bitrate", 0) or 0) / 1000)
    out["rate"] = int(getattr(info, "sample_rate", 0) or 0)
    t = f.tags or {}

    def first(*names):
        for n in names:
            try:
                v = t.get(n)
            except (ValueError, KeyError):  # a tag name this file type doesn't allow
                continue
            if v is None:
                continue
            if isinstance(v, list):
                v = v[0] if v else ""
            v = getattr(v, "text", v)
            if isinstance(v, list):
                v = v[0] if v else ""
            v = str(v).strip()
            if v:
                return v
        return ""
    out["title"] = first("TIT2", "title", "TITLE", "\xa9nam")
    out["artist"] = first("TPE1", "artist", "ARTIST", "\xa9ART")
    out["album"] = first("TALB", "album", "ALBUM", "\xa9alb")
    out["genre"] = first("TCON", "genre", "GENRE", "\xa9gen")
    out["year"] = first("TDRC", "TYER", "date", "DATE", "year", "\xa9day")[:4]
    out["label"] = first("TPUB", "organization", "label", "LABEL")
    out["remixer"] = first("TPE4", "remixer", "REMIXER")
    out["comment"] = next((str(v.text[0]) for k, v in t.items() if str(k).startswith("COMM") and v.text), "") \
        if hasattr(t, "items") and any(str(k).startswith("COMM") for k in t.keys()) else first("comment", "COMMENT", "description")
    return {k: v for k, v in out.items() if v not in ("", 0)}


def sharpen(audio, bpm, sr=44100, hop=256, n=1024):
    """The first estimate is within a beat or two a minute. This finds the exact tempo near it: the one whose beat
    spacing lines up best with where the track's hits really fall, over 64 beats. Produced music sits on a whole
    number, so a whole number wins unless something else fits clearly better."""
    import numpy as np
    frames = np.lib.stride_tricks.sliding_window_view(audio, n)[::hop]
    mag = np.abs(np.fft.rfft(frames * np.hanning(n), axis=1))
    env = np.maximum(np.diff(np.log1p(100 * mag), axis=0), 0).sum(axis=1)
    env = env - env.mean()
    size = len(env)
    f = np.fft.rfft(env, 2 * size)
    acf = np.fft.irfft(f * np.conj(f))[:size]
    acf = acf / (acf[0] or 1)
    fps = sr / hop

    def score(t):
        x = np.arange(1, 65) * (60 / t * fps)
        x = x[x < size - 2]
        i = x.astype(int)
        return float(np.mean(acf[i] * (1 - (x - i)) + acf[i + 1] * (x - i))) if len(x) else 0.0
    fine = np.arange(bpm - 4, bpm + 4.001, 0.02)
    scores = [score(t) for t in fine]
    best, top = float(fine[int(np.argmax(scores))]), max(scores)
    whole_score, whole = max((score(t), t) for t in range(int(bpm - 4), int(bpm + 5)))
    return float(whole) if whole_score >= 0.9 * top else round(best, 2)


def load(path):
    """The audio as one channel at 44.1 kHz."""
    import essentia
    essentia.log.warningActive = False
    essentia.log.infoActive = False
    import essentia.standard as es
    audio = es.MonoLoader(filename=path, sampleRate=44100)()
    if not len(audio):  # a file Essentia's reader can't open (32-bit FLAC): ffmpeg or macOS reads it for us
        import shutil, subprocess, tempfile
        ff = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                                                         os.path.expanduser("~/.local/bin/ffmpeg")) if os.path.exists(p)), "")
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "a.wav")
            cmd = [ff, "-v", "error", "-y", "-i", path, "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", wav] if ff else \
                ["afconvert", "-f", "WAVE", "-d", "LEI16@44100", "-c", "1", path, wav]
            if subprocess.run(cmd, capture_output=True).returncode:
                raise ValueError("this Mac can't read the audio in this file")
            audio = es.MonoLoader(filename=wav, sampleRate=44100)()
    return audio


def second(audio):
    """The tempo once more, by a counter that works another way (Percival's): 0 when it finds none."""
    import essentia.standard as es
    try:
        return round(float(es.PercivalBpmEstimator()(audio)), 2)
    except Exception:
        return 0


def listen(path):
    """Tempo and key from the audio itself."""
    import essentia.standard as es
    audio = load(path)
    again = second(audio)
    bpm, beats, conf, _, _ = es.RhythmExtractor2013(method="multifeature")(audio)
    key, scale, strength = es.KeyExtractor(profileType="edma")(audio)
    bpm = float(bpm)
    # DJs count bass music at full speed: 70 is 140, 87 is 174. Outside 78 to 180, fold it in.
    while 0 < bpm < 78:
        bpm *= 2
    while bpm > 180:
        bpm /= 2
    try:
        bpm = sharpen(audio, bpm)
    except Exception:
        pass
    if bpm < 40:
        raise ValueError("no steady beat found")
    return {"bpm": round(bpm, 2), "bpm2": again, "bpm_sure": round(float(conf), 2), "key": FLAT.get(key, key) + ("m" if scale == "minor" else ""),
            "key_sure": round(float(strength), 2), "first_beat": round(float(beats[0]), 3) if len(beats) else 0.0}


BEAT_THIS = os.path.join(os.path.expanduser("~/.local/share/crate-dj"), "beat_this", "small0.ckpt")
BEAT_THIS_SHA = "6074be2c4d490c5f6101fcc374a1ec72ae93456e23bb6019783b849f5dc7d47b"  # Beat This's small0 model (JKU)
_beat_this = []


def third(path):
    """The tempo by Beat This (a neural network, where it's set up: optional, dj-beatthis-requirements.txt and its
    small0 model in The Crate's folder), in [90, 180): 0 where it isn't set up or finds no steady beat."""
    if not _beat_this:
        _beat_this.append(None)
        try:
            import hashlib
            with open(BEAT_THIS, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != BEAT_THIS_SHA:
                    return 0
            from beat_this.inference import Audio2Beats
            _beat_this[0] = Audio2Beats(checkpoint_path=BEAT_THIS, device="cpu", dbn=False)
        except Exception:
            return 0
    if not _beat_this[0]:
        return 0
    import numpy as np
    import beats
    beats_, _ = _beat_this[0](beats.decode(path), beats.RATE)
    d = np.diff(np.asarray(beats_))
    d = d[(d > 0.2) & (d < 1.5)]
    if len(d) < 8:
        return 0
    m = float(np.median(d))
    d = d[np.abs(d - m) < 0.1 * m]  # its beats sit on a 20 ms grid: the mean of the steady gaps, not the median
    bpm = 60 / float(d.mean())
    while bpm < 90:
        bpm *= 2
    while bpm >= 180:
        bpm /= 2
    return round(bpm, 2)


def draw(path, rate, home, gid, near=False):
    """The song's beat grid and waveforms (beats.py), and its rekordbox and Engine DJ files written into
    home/<gid>/ (anlz.py). Returns the cache's part: {"grid", "grid_id"} (and "bpm3" where Beat This is set up).
    near: its start as it was read before, or the start it has, in seconds (settled())."""
    import anlz, beats
    g, W = beats.analyse(path, rate)
    if near is not False:
        g["lead"] = beats.lead(path, far=False) if near is True else near
    dat, ext = anlz.files(g, W, path, path)
    folder = os.path.join(home, gid)
    os.makedirs(folder, exist_ok=True)
    files = [(os.path.join(folder, name), data) for name, data in
             zip(anlz.NAMES + (anlz.ENGINE,), (dat, ext, anlz.engine_overview(W, g["samples"])))]
    for at, data in files:  # (each written first, then all put in place: a full disk leaves the ones there whole)
        with open(at + ".tmp", "wb") as f:
            f.write(data)
    for at, _ in files:
        os.replace(at + ".tmp", at)
    out = {"grid": {**g, "v": GRID_VERSION}, "grid_id": gid, "fine": FINE}
    try:
        b3 = third(path)
        if b3:
            out["bpm3"] = b3
    except Exception as e:
        out["bpm3_error"] = (str(e) or type(e).__name__)[:200]
    return out


def gridded(c):
    return isinstance(c.get("grid"), dict) and c["grid"].get("v") == GRID_VERSION and bool(c.get("grid_id"))


def early(path, c):
    """Was this song's grid drawn without its MP3's start? (One with a big cover, before beats.lead read past it.)"""
    import beats
    return gridded(c) and not c["grid"].get("lead") and beats.lead(path) > 0


def coarse(c, note):
    """Is this song's grid The Crate's own, between two tempos, and from before beats.tempo went by the whole song (it
    leaned to a side: 147 drawn as 146.84)? note: the song's in dj-tempo.json; one that goes by rekordbox's grid, a
    deck's, the main app's (a "grid" of its own there) or yours stays as it is."""
    return gridded(c) and c.get("fine") != FINE and isinstance(note, dict) and note.get("from") == "grid" and not note.get("grid") \
        and (c["grid"].get("bpm") or 0) * 2 % 1 != 0


def holds(cache):
    """The songs whose start is kept as it is because the notes of their cues were lost ("held", settled())."""
    return {r for r, c in cache.items() if isinstance(c, dict) and c.get("held")}


def holding(dir, cache, src, rels):
    """The songs of rels held so: by their own note, or the one of a name they had before (dj.moves) or of a copy that
    went for them (twins.passes), still in the cache on the first run after that. For good, Redo auto cues or not: a
    new start under cues that stay as they are (yours, or The Crate's on a deck) would move them."""
    import cues, dj, twins
    had, was = {cues.nfc(r) for r in holds(cache)}, {}
    if not had:
        return set()
    try:
        for to in (dj.moves(dir, src), twins.passes(dir)):
            for old, new in to.items():
                was.setdefault(cues.nfc(new), []).append(cues.nfc(old))
    except Exception as e:  # (a note that can't be read: each song goes by its own hold)
        print(f"holds: {e!r}"[:300], file=sys.stderr)
    out = set()
    for rel in rels:
        names = [cues.nfc(rel)]
        for name in names:  # (it grows: each name it had, and the ones before)
            names += [n for n in was.get(name, ()) if n not in names]
        if had & set(names):
            out.add(rel)
    return out


def settled(jobs, cache, dir, volumes):
    """The jobs, with the start of a song another app has left as it is (cues.held_elsewhere): it isn't drawn again for
    it, and one drawn again for another reason (or new) gets the start as it was read before; for its tempo (coarse()),
    the very start it has, and it's asked about only where that would change. One held because the
    notes of its cues are lost is noted in the cache ("held"), and stays so on later runs (holding())."""
    import beats
    full = {j[1]: beats.lead(os.path.join(j[0], j[1])) for j in jobs}
    has = {j[1]: j[2]["grid"].get("lead") or 0.0 for j in jobs if j[5] == "tempo"}
    ask = [j[1] for j in jobs if (has[j[1]] != full[j[1]] if j[1] in has else
                                  j[5] or full[j[1]] != beats.lead(os.path.join(j[0], j[1]), far=False))]
    if not ask:
        return jobs
    import cues
    lost, out = holding(dir, cache, jobs[0][0], ask), []
    held, rest = set(lost), [r for r in ask if r not in lost]
    if rest:
        held |= cues.held_elsewhere(dir, rest, jobs[0][0], volumes, lost)
    for rel in lost:
        cache[rel] = {**(cache.get(rel) or {}), "held": True}
    kept = cues.load(os.path.join(dir, "dj-tempo.json"), {}) if held else {}
    for root, rel, had, home, gid, redo, near in jobs:
        if rel in held and rel in has:
            near = has[rel]
        elif rel in held:
            if redo and ("bpm" not in had or "bpm2" in had):  # (nothing else to do for it)
                continue
            was, e = cache.get(rel) or {}, kept.get(rel) or {}  # (e: the grid it had, where the cache was lost)
            lead = (was.get("grid") or e.get("grid") or e.get("own") or {}).get("lead") or 0
            redo, near = False, not was.get("far") and lead != full[rel]
        out.append((root, rel, had, home, gid, redo, near))
    return out


def mark(path, was, now):
    """Notes the start of a song whose big cover hid it ("far": seconds; was: the song's note before), so its cues in
    Serato, Traktor and VirtualDJ go by it from the first run on (cues.starts). No other song has it. One whose file
    has none any more (made lossless again) keeps it as "left": its old rekordbox row's times went by it
    (rekordbox.lag). A hold (settled()) stays with the song, unless its file is one whose start was never hidden."""
    import beats
    grid = now.get("grid") or {}
    now.pop("held", None)
    if was.get("held") and not grid.get("lead"):
        now["held"] = was["held"]
    lead = grid.get("lead") if grid else was.get("far")
    now.pop("far", None)
    if lead and (was.get("far") or not (was.get("grid") or {}).get("lead") and beats.lead(path, far=False) != lead):
        now["far"] = lead
    elif was.get("far") or was.get("left"):
        now["left"] = was.get("far") or was.get("left")
    return now


def keep(folder):
    """A song's rekordbox files as they are, copied into the folder's WAS before its grid is drawn again: a USB's copy
    of them that has had cues set on it since is still known as The Crate's by these (rekordbox_usb.ours())."""
    import anlz
    was = os.path.join(folder, WAS)
    if os.path.isfile(os.path.join(was, anlz.NAMES[0])) or not os.path.isfile(os.path.join(folder, anlz.NAMES[0])):
        return
    os.makedirs(was, exist_ok=True)
    for name in reversed(anlz.NAMES):  # (the .DAT last: where it is there, all are)
        if os.path.isfile(os.path.join(folder, name)):
            shutil.copyfile(os.path.join(folder, name), os.path.join(was, name + ".tmp"))
            os.replace(os.path.join(was, name + ".tmp"), os.path.join(was, name))


def one(job):
    root, rel, had, home, gid, redo, near = job  # (redo: its grid is there, and is drawn again: early(), or "tempo": coarse(); near: draw())
    path = os.path.join(root, rel)
    gid = gid or uuid.uuid4().hex[:16]
    if had:  # listened to before: only what's missing is added (the second count, the beat grid)
        out = dict(had)
        if "bpm" in had and "bpm2" not in had:
            try:
                out["bpm2"] = second(load(path))
            except Exception:
                out["bpm2"] = 0
        if redo or not gridded(had):
            out.pop("grid_error", None), out.pop("grid_at", None)
            try:  # (a grid that can't be drawn again stays the one it has)
                if redo:
                    keep(os.path.join(home, gid))
                out.update(draw(path, had.get("rate", 0), home, gid, near))
            except Exception as e:
                out["grid_error"] = (str(e) or type(e).__name__)[:200]
                out["grid_at"] = int(time.time())
        return rel, out
    st = os.stat(path)
    out = {"size": st.st_size, "mtime": int(st.st_mtime), "v": VERSION}
    try:
        out.update(tags(path))
    except Exception as e:
        out["tag_error"] = (str(e) or type(e).__name__)[:200]
    try:
        out.update(listen(path))
    except Exception as e:
        out["listen_error"] = (str(e) or type(e).__name__)[:200]
        try:  # the key is still worth having when the tempo isn't found
            import essentia.standard as es
            key, scale, strength = es.KeyExtractor(profileType="edma")(es.MonoLoader(filename=path, sampleRate=44100)())
            out.update({"key": FLAT.get(key, key) + ("m" if scale == "minor" else ""), "key_sure": round(float(strength), 2)})
        except Exception:
            pass
    try:
        keep(os.path.join(home, gid))  # (a changed file keeps its grid's folder: main())
        out.update(draw(path, out.get("rate", 0), home, gid, near))
    except Exception as e:
        out["grid_error"] = (str(e) or type(e).__name__)[:200]
        out["grid_at"] = int(time.time())
    return rel, out


def throw(home, gid):
    """A song's grid folder, once the song has left: to the Trash (beside the cache where there's none)."""
    if not re.fullmatch(r"[0-9a-f]{8,32}", gid or ""):
        return
    at = os.path.join(home, gid)
    if not os.path.isdir(at):
        return
    for folder in ((os.path.expanduser("~/.Trash"),) if sys.platform == "darwin" else ()) + (os.path.join(home, ".thrown"),):
        try:
            os.makedirs(folder, exist_ok=True)
            shutil.move(at, os.path.join(folder, f"dj-grid {gid} ({time.strftime('%Y-%m-%d %H%M%S')})"))
            return
        except OSError:
            continue


def main():
    root, cache_path = sys.argv[1], sys.argv[2]
    rels = [l.rstrip("\n") for l in sys.stdin if l.strip()]
    try:
        cache = json.load(open(cache_path))
    except Exception:
        cache = {}
    home = os.path.join(os.path.dirname(os.path.abspath(cache_path)), GRIDS)
    try:
        with open(os.path.join(os.path.dirname(home), "dj-tempo.json")) as f:
            tempos = dict(json.load(f))
    except (OSError, ValueError, TypeError):
        tempos = {}
    import gridedit
    for theirs in (gridedit.load, gridedit.carried):  # (set by hand or carried, maybe since the tempo was last settled)
        for rel in theirs(os.path.dirname(home)):
            tempos.pop(rel, None)
    jobs = []
    for rel in rels:
        try:
            st = os.stat(os.path.join(root, rel))
        except OSError:
            continue
        c = cache.get(rel)
        rest = bool(c) and "grid_error" in c and time.time() - c.get("grid_at", 0) < 86400  # (tried again a day on)
        if c and c.get("size") == st.st_size and c.get("mtime") == int(st.st_mtime) and ("bpm" in c or "listen_error" in c) and "tag_error" not in c and c.get("v") == VERSION:
            redo = not rest and ("tempo" if coarse(c, tempos.get(rel)) else early(os.path.join(root, rel), c))
            if ("bpm" not in c or "bpm2" in c) and (gridded(c) and not redo or rest):
                continue
            jobs.append((root, rel, c, home, c.get("grid_id", ""), redo, False))
            continue
        jobs.append((root, rel, None, home, (c or {}).get("grid_id", ""), False, False))  # (a changed file keeps its grid folder)
    before = holds(cache)
    jobs = settled(jobs, cache, os.path.dirname(os.path.abspath(cache_path)), sys.argv[3] if len(sys.argv) > 3 else None)
    if holds(cache) != before:  # (at once: after this run the cues have notes again, even if it is cut short here)
        save(cache, cache_path)
    # those only added to: "again" where the second count is added, "grid" where only the beat grid is
    only = {j[1]: "again" if "bpm" in j[2] and "bpm2" not in j[2] else "grid" for j in jobs if j[2]}
    done = 0
    with Pool(min(6, os.cpu_count() or 2)) as pool:
        for rel, out in pool.imap_unordered(one, jobs):
            cache[rel] = mark(os.path.join(root, rel), cache.get(rel) or {}, out)
            done += 1
            print(f"{only[rel] + ' ' if rel in only else ''}{done}/{len(jobs)}  {out.get('bpm', '?')}  {out.get('key', '?')}  "
                  f"{(out.get('grid') or {}).get('bpm', '-')}  {rel}", flush=True)
            if done % 10 == 0:
                save(cache, cache_path)
    for rel in list(cache) if rels and os.path.isdir(root) else []:  # a track no longer in the folder leaves the
        if rel not in rels:                                           # cache, and its grid folder the Mac
            gid = cache.pop(rel).get("grid_id", "")
            if gid and not any(c.get("grid_id") == gid for c in cache.values()):
                throw(home, gid)
    save(cache, cache_path)


def save(cache, path):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


if __name__ == "__main__":
    main()
