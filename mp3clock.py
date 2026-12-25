"""Where an MP3's time 0 is, in Engine DJ and in rekordbox, so a cue set on one lands on the same sound on the other.

Engine DJ plays an MP3 as ffmpeg does (its decoder is ffmpeg's libavcodec; benched on 129 of the songs: the same
sample count to within one sample): the encoder's silent start, as the file's LAME tag gives it, is cut off.
rekordbox mostly doesn't cut it, and on a few songs it cuts it anyway, so its start can't be read from the file's
header alone. So each song is measured: ffmpeg's reading of its first minute is lined up against rekordbox's own
detail waveform of it (PWV3, 150 slices a second, in the song's .EXT analysis file on this Mac), one sample at a
time. The answer is only taken when it lands within 1 ms of a start an MP3 decoder can really have (none cut, the
tag's delay cut, or either plus whole MP3 frames: 1152 samples, 576 below 32 kHz); it is then that exact value.
A song that can't be measured (no rekordbox analysis, no ffmpeg, an unclear match) keeps its cues apart from
Engine, and the page names it.

    mp3clock.py FILE.mp3 ANLZ.EXT     prints what it measured

Results in mp3-clock.json, per song: {"size", "mtime", "ext" (the analysis file's mtime), "d" (samples: rekordbox's
time = Engine's + d / rate), "rate", "off" (seconds), "res" (how far the measurement was from d, samples), "r"
(how well the two lined up, 0-1)}, plus "why" when it couldn't be used."""
import json, os, shutil, struct, subprocess, sys, time

TOL = 44           # samples (1 ms at 44.1 kHz): how far the measurement may be from a real start
MIN_R = 0.6        # how well the two waveforms must line up
SECONDS = 60       # how much of the song is lined up
LO, HI = -1500, 6000
FILE = "mp3-clock.json"
KINDS = (".mp3",)  # M4A/AAC: Engine's clock for them isn't benched yet, so they stay apart (named on the page)


class Missing(Exception):
    """A tool this Mac lacks for now (ffmpeg, numpy): the song is measured once it's there, nothing kept."""


def ffmpeg():
    try:
        import mp3tools
        found = mp3tools.find("ffmpeg")
    except Exception:
        found = ""
    return found or shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
                                                    if os.path.exists(p)), "")


BR = {1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
      2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]}
SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def header(path):
    """The first MP3 frame: {"rate", "spf" (samples a frame), "trim" (samples ffmpeg cuts from the start)}."""
    with open(path, "rb") as f:
        d = f.read(1 << 20)
        i = 0
        if d[:3] == b"ID3":
            i = 10 + ((d[6] & 127) << 21 | (d[7] & 127) << 14 | (d[8] & 127) << 7 | (d[9] & 127)) + (10 if d[5] & 16 else 0)
            if i + 4096 > len(d):  # (a big cover in the tag)
                f.seek(i)
                d, i = f.read(1 << 16), 0
    while i + 4 <= len(d):
        h = d[i:i + 4]
        if h[0] != 0xFF or (h[1] & 0xE0) != 0xE0:
            i += 1
            continue
        ver, lay, bri, sri, pad = (h[1] >> 3) & 3, (h[1] >> 1) & 3, h[2] >> 4, (h[2] >> 2) & 3, (h[2] >> 1) & 1
        if ver == 1 or lay != 1 or bri in (0, 15) or sri == 3:
            i += 1
            continue
        rate, spf = SR[ver][sri], 1152 if ver == 3 else 576
        size = (144 if ver == 3 else 72) * BR[1 if ver == 3 else 2][bri] * 1000 // rate + pad
        j = i + size
        if not (j + 2 <= len(d) and d[j] == 0xFF and d[j + 1] & 0xE0 == 0xE0):
            i += 1
            continue  # (a false sync)
        mono = (h[3] >> 6) == 3
        x = i + 4 + ((17 if mono else 32) if ver == 3 else (9 if mono else 17))
        trim, enc, frames = 0, "", 0
        if d[x:x + 4] in (b"Xing", b"Info"):
            fl, y = struct.unpack(">I", d[x + 4:x + 8])[0], x + 8
            if fl & 1:
                frames = struct.unpack(">I", d[y:y + 4])[0]
            y += 4 * bool(fl & 1) + 4 * bool(fl & 2) + 100 * bool(fl & 4) + 4 * bool(fl & 8)
            if d[y:y + 4] in (b"LAME", b"Lavf", b"Lavc"):  # (as ffmpeg's mp3 reader: only these, case and all)
                dp = d[y + 21:y + 24]
                trim, enc = ((dp[0] << 4) | (dp[1] >> 4)) + 529, d[y:y + 4].decode()
        return {"rate": rate, "spf": spf, "trim": trim, "enc": enc, "frames": frames}
    return None


def starts(head):
    """Every start an MP3 decoder can have, against ffmpeg's: none cut or the tag's delay cut, plus whole frames."""
    out = {k * head["spf"] for k in range(5)}
    if head["trim"]:
        out |= {head["trim"] + k * head["spf"] for k in range(5)}
    return sorted(out)


def expected(head):
    """The start the file's own header says rekordbox has, against ffmpeg's (d, samples), as benched on 1,157 of
    1,169 measured songs: a LAME encoder's delay and its tag frame (rekordbox plays both, ffmpeg cuts both), an ffmpeg
    encoder's delay (Lavf, Lavc), none without a tag. A measurement more than 2 ms from it is measured again on
    another stretch of the song, and only taken when both agree (rekordbox cuts a few songs its own way)."""
    if not head["trim"]:
        return 0
    return head["trim"] + (head["spf"] if head.get("enc") == "LAME" else 0)


def agrees(head, d):
    return abs(d - expected(head)) <= 0.002 * head["rate"]


AGAIN = 60  # (seconds into the song: where the second stretch starts)
MISSING = "rekordbox's analysis of it is missing"
STALE = "rekordbox analysed another copy of this song ({} long; this file is {}): analyse it again in rekordbox"


def pwv3(ext):
    """rekordbox's detail waveform heights (0-31), 150 a second."""
    import numpy as np
    with open(ext, "rb") as f:
        d = f.read()
    i = struct.unpack(">I", d[4:8])[0]
    while i + 12 <= len(d):
        tag = d[i:i + 4]
        hl, tl = struct.unpack(">II", d[i + 4:i + 12])
        if tag == b"PWV3":
            n = struct.unpack(">I", d[i + 16:i + 20])[0]
            return (np.frombuffer(d[i + hl:i + hl + n], np.uint8) & 31).astype(np.float64)
        if tl <= 0:
            break
        i += tl
    return None


def mins(s):
    return f"{int(s // 60)}:{int(s % 60):02d}"


def measure(path, ext, head=None, at=0):
    """(d, res, r): rekordbox's time = Engine's + d samples; res: how far the measurement was from d. at: where the
    stretch lined up starts (seconds into the song)."""
    import numpy as np
    head = head or header(path)
    if not head:
        raise ValueError("no MP3 sound found in the file")
    h = pwv3(ext) if ext and os.path.isfile(ext) else None
    if h is None or not len(h):
        raise ValueError(MISSING)
    ff = ffmpeg()
    if not ff:
        raise Missing("ffmpeg isn't on this Mac")
    rate = head["rate"]
    if head.get("frames"):  # (a file changed since rekordbox analysed it: its waveform is of other sound)
        have, its = len(h) / 150, head["frames"] * head["spf"] / rate
        if abs(have - its) > 2:
            raise ValueError(STALE.format(mins(have), mins(its)))
    p = subprocess.run([ff, "-v", "error", "-nostdin", "-i", path, "-t", str(at + SECONDS + 1), "-vn", "-ac", "1",
                        "-ar", str(rate), "-f", "f32le", "-"], capture_output=True, timeout=120)
    a = np.abs(np.frombuffer(p.stdout, np.float32).astype(np.float64))[at * rate:]
    h = h[at * 150:]
    if len(a) < rate * 5 or len(h) < 150 * 5:
        raise ValueError("ffmpeg couldn't read it")
    w = rate / 150
    n = min(len(h), int((len(a) + LO) / w) - 1, SECONDS * 150)
    h = h[:n] - h[:n].mean()
    c2 = np.concatenate([[0.0], np.cumsum(a * a)])
    base = np.round(np.arange(n) * w).astype(np.int64)
    span = int(round(w))

    def corr(d):
        st = base - d
        ok = (st >= 0) & (st + span <= len(a))
        e = np.zeros(n)
        e[ok] = np.sqrt((c2[st[ok] + span] - c2[st[ok]]) / span)
        e -= e.mean()
        return float(h @ e / (np.linalg.norm(h) * np.linalg.norm(e) + 1e-12))
    rough = {d: corr(d) for d in range(LO, HI + 1, 16)}
    k = max(rough, key=rough.get)
    fine = {d: corr(d) for d in range(k - 24, k + 25)}
    got = max(fine, key=fine.get)
    d = min(starts(head), key=lambda s: abs(s - got))
    return d, got - d, fine[got]


DISPUTED = "its start couldn't be confirmed (the file's header and a second measurement disagree)"
SETTLED = "its start couldn't be confirmed on any stretch"  # (then: the start its header says)
STRETCHES = (AGAIN, 2 * AGAIN)  # (seconds in: where each further stretch starts)
MORE = (AGAIN // 2, AGAIN + AGAIN // 2, 3 * AGAIN // 2 + AGAIN, 3 * AGAIN)  # (Match them: more stretches)


def confirm(path, ext, head, d, more=False):
    """A start the file's header doesn't say: measured again on other stretches; a start is taken only when two
    readings agree (two stretches, or a stretch and the header). None agree: DISPUTED, or after Match them's further
    stretches, SETTLED, and clocks() takes the start the header says."""
    seen = [d]
    for at in STRETCHES + (MORE if more else ()):
        try:
            d2, res, r = measure(path, ext, head, at)
        except ValueError:
            continue
        if abs(res) > TOL or r < MIN_R:
            continue
        if d2 in seen or agrees(head, d2):
            return {"two": 1, "d": d2, "off": d2 / head["rate"]}
        seen.append(d2)
    return {"why": SETTLED if more else DISPUTED}


def load(dir):
    try:
        with open(os.path.join(dir, FILE)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(dir, data):
    tmp = os.path.join(dir, FILE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(dir, FILE))


NOT_YET = "not analysed in rekordbox on this Mac yet"
V = 5  # (how it's measured: a song that couldn't be, under an older way, is measured again once)


def in_rekordbox(why):
    """A song only analysing it in rekordbox can time: its analysis missing, not made yet, or of another copy."""
    return isinstance(why, str) and (why in (NOT_YET, MISSING) or why.startswith(STALE.split(" (")[0]))


def audio(path):
    """The sound's own fingerprint: the first 256 KB after the ID3 tag (where the start is decided), so a tag edit
    (names, genre, cover, smart cues in Serato's tag) never sends a song back to be timed."""
    import hashlib
    with open(path, "rb") as f:
        d = f.read(10)
        i = 0
        if d[:3] == b"ID3" and len(d) == 10:
            i = 10 + ((d[6] & 127) << 21 | (d[7] & 127) << 14 | (d[8] & 127) << 7 | (d[9] & 127)) + (10 if d[5] & 16 else 0)
        f.seek(i)
        return hashlib.sha256(f.read(1 << 18)).hexdigest()[:24]


def stamp(path, ext):
    st = os.stat(path)
    return {"size": st.st_size, "mtime": int(st.st_mtime),
            "ext": int(os.stat(ext).st_mtime) if ext and os.path.isfile(ext) else 0}


def clocks(dir, src, songs, budget=120.0, more=False):
    """({rel: seconds to add to Engine's time to get rekordbox's}, {rel: why it couldn't be}) for songs: {rel:
    rekordbox's .EXT for it on this Mac, or ""}. Kept in mp3-clock.json, by the sound itself (audio()): measured again
    when rekordbox analyses it again, while the last one still counts until then (also when rekordbox's library
    can't be read this run, or the time runs out); a song never measured and not reached within budget is in
    neither result, measured next run. more (Match them): a disputed start is measured on more stretches."""
    data, out, why, end, changed = load(dir), {}, {}, time.time() + budget, False
    for rel in sorted(songs):
        path = os.path.join(src, rel)
        if os.path.splitext(rel)[1].lower() not in KINDS:
            why[rel] = "Engine DJ's start for this kind of file isn't checked yet"
            continue
        ext = songs[rel]
        try:
            now = stamp(path, ext)
            old = data.get(rel)
            same = bool(old) and old.get("size") == now["size"] and old.get("mtime") == now["mtime"]
            if old and (not same or "audio" not in old):
                now["audio"] = audio(path)
                same = old.get("audio", now["audio"] if same else None) == now["audio"]
                if same and any(old.get(k) != now[k] for k in ("size", "mtime", "audio")):
                    old = data[rel] = dict(old, size=now["size"], mtime=now["mtime"], audio=now["audio"])
                    changed = True
        except OSError:
            continue
        kept = old if same and "off" in old and not old.get("why") else None  # (still this sound's start)
        again = False
        if kept and not kept.get("hdr") and not kept.get("two") and not kept.get("said"):  # (checked once against the file's header)
            try:
                hd = header(path)
            except OSError:
                continue
            if hd and hd["rate"] == kept.get("rate") and agrees(hd, kept["d"]):
                kept["hdr"], changed = 1, True
            else:
                again = True
        if not same or again or (ext and (old.get("ext") != now["ext"] or old.get("why") == NOT_YET
                                          or (old.get("why") or old.get("said")) and old.get("v", 1) < V
                                          or more and old.get("why") == DISPUTED)
                                  or not ext and old.get("why") == NOT_YET and old.get("v", 1) < V):
            if not ext:
                if not kept:  # (rekordbox hasn't analysed it: the start its header says, until it has)
                    try:
                        now.setdefault("audio", audio(path))
                        head = header(path)
                    except OSError:
                        continue
                    d = expected(head) if head else 0
                    old = dict(now, d=d, rate=head["rate"], off=d / head["rate"], said=1, was=NOT_YET, v=V) if head \
                        else dict(now, why=NOT_YET, v=V)
                    data[rel], changed = old, True
            elif time.time() > end:
                if not kept:
                    continue
            else:
                head = None
                try:
                    now.setdefault("audio", audio(path))
                    head = header(path)
                    d, res, r = measure(path, ext, head)
                    old = dict(now, d=d, rate=head["rate"], off=d / head["rate"], res=res, r=round(r, 4), v=V)
                    if abs(res) > TOL or r < MIN_R:
                        old["why"] = "its start couldn't be matched exactly with rekordbox's"
                    elif agrees(head, d):
                        old["hdr"] = 1
                    else:
                        old.update(confirm(path, ext, head, d, more))
                except (Missing, ImportError, OSError, subprocess.SubprocessError):  # (not this run: kept as it was)
                    if not kept:
                        continue
                    old = kept
                except Exception as e:  # (an odd file: it stays apart, said by name)
                    old = dict(now, why=str(e) or type(e).__name__, v=V)
                if old.get("why") and not in_rekordbox(old["why"]) and old["why"] != DISPUTED and head:
                    # (not measurable, though rekordbox analysed it: the start its header says, right on 1,157 of
                    # 1,169 measured tagged songs and 79 of 79 untagged ones, which start at 0)
                    d = expected(head)
                    old = dict(old, d=d, rate=head["rate"], off=d / head["rate"], said=1, was=old.pop("why"))
                if old is not kept:
                    data[rel], changed = old, True
        if old.get("why"):
            why[rel] = old["why"]
        else:
            out[rel] = old["off"]
    if changed:
        save(dir, data)
    return out, why


if __name__ == "__main__":
    hd = header(sys.argv[1])
    d, res, r = measure(sys.argv[1], sys.argv[2], hd)
    print(json.dumps({"head": hd, "d": d, "ms": round(d * 1000 / hd["rate"], 3), "res": res, "r": round(r, 4)}))
