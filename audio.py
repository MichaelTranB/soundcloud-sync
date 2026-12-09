"""What a file really is (macOS's own afinfo, no extra tools): used to keep only top-quality audio."""
import re, subprocess

LOSSLESS = {"WAVE": "wav", "AIFF": "aiff", "AIFC": "aiff", "flac": "flac"}  # File type ID -> extension
LOSSY = {"MPG3": "mp3", "m4af": "m4a", "mp4f": "m4a", "adts": "aac"}


def info(path):
    """{'ext', 'lossless', 'kbps', 'secs'} for a real audio file, or None (HTML page, broken file, not audio)."""
    try:
        out = subprocess.run(["afinfo", path], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    ftype = re.search(r"^File type ID:\s*(\S+)", out, re.M)
    if not ftype or ftype.group(1) not in {**LOSSLESS, **LOSSY}:
        return None
    t = ftype.group(1)
    fmt = (re.search(r"^Data format:(.*)$", out, re.M) or [None, ""])[1]
    kbps = re.search(r"^bit rate:\s*(\d+)", out, re.M)
    secs = re.search(r"^estimated duration:\s*([\d.]+)", out, re.M)
    lossless = t in LOSSLESS or " alac " in fmt
    return {"ext": LOSSLESS.get(t) or LOSSY[t], "lossless": lossless,
            "kbps": round(int(kbps.group(1)) / 1000) if kbps else 0, "secs": float(secs.group(1)) if secs else 0}


def top_quality(i):
    """Lossless, or lossy at 320 kbps (afinfo reports 320 kbps as 319.999)."""
    return bool(i) and (i["lossless"] or i["kbps"] >= 318)


# A fake: a low-quality file (a 128 kbps MP3, a SoundCloud stream) saved again as "320" or as lossless. Its header
# says 320 or FLAC, but the sound above its old cut-off is gone for good: a 128 kbps MP3 has nothing above about
# 16-17 kHz, a true 320 made from lossless reaches about 20 kHz. So the sound is measured in 500 Hz bands from
# 11 to 20 kHz (macOS's own afconvert reads the file; the sums are plain Python), and a fake shows a cliff: a fall
# of 14 dB or more within a kilohertz, and only a flat floor of noise above it. A song that is only quiet up there
# falls gently and never has that floor, so it isn't taken for one. A cut-off at 19 kHz or above passes.
EDGES = [11000 + 500 * i for i in range(19)]  # each band's lowest frequency: 11 to 20 kHz
RATE, SIZE, LOOKS = 44100, 4096, 96            # the song's middle, 96 slices of 0.09 s, averaged


def _fft(x):
    """The spectrum of x (its length a power of two), in place: the usual radix-2 sum."""
    import cmath
    n, j = len(x), 0
    for i in range(1, n):  # bit-reversed order
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            x[i], x[j] = x[j], x[i]
    size = 2
    while size <= n:
        half, step = size // 2, cmath.exp(-2j * cmath.pi / size)
        w = [step ** k for k in range(half)]
        for start in range(0, n, size):
            for k in range(half):
                a, b = x[start + k], x[start + k + half] * w[k]
                x[start + k], x[start + k + half] = a + b, a - b
        size *= 2
    return x


def bands(path):
    """The level (dB) of each 500 Hz band from 11 to 20 kHz, over the song's middle. None: it can't be read. Worked
    out in a Python of its own (about a second a song), so the page, which may be checking songs in the background,
    never waits on it."""
    import json, os, sys
    try:
        r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "bands", path], capture_output=True,
                           text=True, timeout=900)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _bands(path):
    import array, math, os, tempfile, wave
    with tempfile.TemporaryDirectory() as t:
        wav = os.path.join(t, "a.wav")
        # macOS's own reader first; some FLACs (ffmpeg's, common on Soulseek) it can't open, so ffmpeg when the
        # Mac has it (Homebrew's, or the one the MP3 switch brought: mp3tools.py). Neither: None, and the file is let
        # through as before.
        import shutil
        ff = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                                                         os.path.expanduser("~/.local/bin/ffmpeg"))
                                              if os.path.exists(p)), None)
        ways = [["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", path, wav]]
        if ff:
            ways.append([ff, "-v", "error", "-nostdin", "-y", "-i", path, "-vn", "-ac", "1", "-ar", str(RATE),
                         "-c:a", "pcm_s16le", "-f", "wav", wav])
        w = None
        for way in ways:
            try:
                subprocess.run(way, capture_output=True, timeout=600, check=True)
                w = wave.open(wav)
                break
            except (OSError, subprocess.SubprocessError, wave.Error, EOFError):
                continue
        if w is None:
            return None
        with w:
            n = w.getnframes()
            if n < SIZE * 4:
                return None
            hann = [0.5 - 0.5 * math.cos(2 * math.pi * i / (SIZE - 1)) for i in range(SIZE)]
            power = [0.0] * (SIZE // 2)
            for k in range(LOOKS):  # evenly through the middle 80% (no quiet intro or fade-out)
                w.setpos(int(n * 0.1 + (n * 0.8 - SIZE) * k / (LOOKS - 1)))
                s = array.array("h", w.readframes(SIZE))
                if len(s) < SIZE:
                    return None
                spec = _fft([complex(v * h) for v, h in zip(s, hann)])
                for i in range(SIZE // 2):
                    power[i] += abs(spec[i]) ** 2
    hz = RATE / SIZE
    out = []
    for lo in EDGES:
        b = power[math.ceil(lo / hz):int((lo + 500) / hz)]
        out.append(10 * math.log10(sum(b) / len(b) / LOOKS + 1e-3))
    return out


def cutoff(levels):
    """Where the sound stops (kHz) when it ends in a cliff, as a lower-quality file's does; 0 when it doesn't. A cliff:
    the bands from there up to 20 kHz sit 14 dB or more under the kilohertz below, they are flat (within 8 dB), and
    most of that fall happens inside one kilohertz (a song that only slopes off falls the same all the way)."""
    if not levels:
        return 0
    top = EDGES.index(19500)  # the 19.5-20 kHz band (a real 320's own lowpass is above it)
    for c in range(EDGES.index(16000), EDGES.index(18500) + 1):
        below, floor = levels[c - 3:c - 1], levels[c:top + 1]
        drop = sum(below) / 2 - sum(floor) / len(floor)
        if drop >= 14 and max(floor) - min(floor) <= 8 and levels[c - 2] - levels[c] >= 0.6 * drop:
            return EDGES[c] / 1000
    return 0


FAKE = "made from a lower-quality file"


def fake(path):
    """Why this file is a fake ("" when it isn't, or can't be told): made from a lower-quality file."""
    cut = cutoff(bands(path))
    return f"{FAKE}: nothing above {cut:g} kHz (a real 320 or lossless file reaches 20)" if cut else ""


if __name__ == "__main__":
    import json, sys
    if sys.argv[1:2] == ["bands"]:
        print(json.dumps(_bands(sys.argv[2])))
    elif sys.argv[1:2] == ["fake"]:  # by hand: python3 audio.py fake FILE...
        for f in sys.argv[2:]:
            print(f, "->", fake(f) or "fine")
