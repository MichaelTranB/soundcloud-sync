#!/usr/bin/env python3
"""The tools the "320 MP3s on this Mac and USB" switch needs (mp3.py), brought by The Crate itself: no Homebrew, no
password, no command to type, nothing outside your home folder. Homebrew's own copies are used when the Mac has them.

  ffmpeg   reads each song and plays each MP3 back to check it: Martin Riedl's static FFmpeg build (ffmpeg and
           ffprobe, one file each, nothing else needed; macOS 12 or later, Apple chip or Intel). Taken only when its
           sha256 is the one pinned here AND macOS confirms his Apple-issued Developer ID signature (team KU3N25YGLU);
           then it must start and name itself. Linked into ~/.local/bin too, where aiff.py, beats.py and the analyser
           already look for one.
  lame     writes the MP3: LAME itself, so the MP3 carries LAME's own gapless note (the one Pioneer gear reads; see
           mp3.py). Homebrew's own build of it, the very file Homebrew installs (its "bottle", pinned by sha256, as is
           the mpg123 library it needs), its library paths pointed at each other and signed for this Mac only, as
           Homebrew does when it installs; then it must start and name itself. Homebrew builds it for the Apple chip
           on macOS 15 and later. Elsewhere (Intel, an older macOS, or a LAME that won't start here: .no-lame) the MP3
           is written by the same LAME library inside ffmpeg, at the same 320 kbps CBR and best quality; only the
           encoder's name in the MP3's header differs, and beats.py already reads both.

Into ~/.local/share/crate-mp3. Safe to run again: nothing to do once it's there. A failed step installs nothing,
logs "MP3 PROBLEM" in dj.log (shown on the page) and is tried again at the next sync or switch-on.

  mp3tools.py setup DIR    gets what's missing (DIR: The Crate's folder, for dj.log); exit 1 when it couldn't
  mp3tools.py show         what would be used

Standard library only (the Mac's own Python runs it from install.sh and sync.sh)."""
import fcntl, hashlib, os, platform, shutil, struct, subprocess, sys, tarfile, tempfile, time, zipfile

HOME = os.environ.get("CRATE_MP3_HOME") or os.path.expanduser("~/.local/share/crate-mp3")  # (overridable for tests)
LINKS = os.environ.get("CRATE_MP3_LINKS") or os.path.expanduser("~/.local/bin")
BREW = ("/opt/homebrew/bin", "/usr/local/bin")

# FFmpeg 9.1, ffmpeg.martin-riedl.de (release builds; the sha256 is the one his server publishes beside each zip).
RIEDL = "https://ffmpeg.martin-riedl.de/download/macos"
TEAM = "KU3N25YGLU"  # Developer ID Application: Martin Riedl
FF = {"arm64": ("arm64/1795207104_9.1", {
          "ffmpeg": "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
          "ffprobe": "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd"}),
      "x86_64": ("amd64/1795212433_9.1", {
          "ffmpeg": "35b3d82cccc2c1d644d49d15f5e57eb913a08ef68f798042c90eecec62c51f1e",
          "ffprobe": "41ca7b7cba7992e33f1da3f1bf54db8ec103a4d387b1bfac3162062e8b1074ad"})}
# LAME 4.1 and mpg123 1.34.1, Homebrew's bottles for arm64_sequoia (macOS 15, and later: formulae.brew.sh/api).
GHCR = "https://ghcr.io/v2/homebrew/core"
LAME = {"arm64": (15, [
    ("lame", "e8734fa6582fcb12a485d7dcbdaded755d8b010d3b4b304b7ad5c3c54ad4952e",
     {"lame/4.1/bin/lame": "lame", "lame/4.1/lib/libmp3lame.0.dylib": "libmp3lame.0.dylib"}),
    ("mpg123", "1321f639d916fffc2475b9f08eaf8b40676032677c23e284e691de6a7fc3fd17",
     {"mpg123/1.34.1/lib/libmpg123.0.dylib": "libmpg123.0.dylib"})])}
SAYS = {"ffmpeg": b"ffmpeg version", "ffprobe": b"ffprobe version", "lame": b"LAME"}


def arch():
    """The Mac's own chip (also when this Python runs under Rosetta)."""
    r = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
    return "arm64" if r.stdout.strip() == "1" or platform.machine() == "arm64" else "x86_64"


def macos():
    r = subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True)
    try:
        return int(r.stdout.strip().split(".")[0])
    except ValueError:
        return 0


def want(name):
    """The pins of what The Crate brings for name, for its .version note."""
    if name == "lame":
        return "lame " + " ".join(sha for _, sha, _ in LAME.get(arch(), (0, []))[1])
    return f"{name} {FF[arch()][1][name]}"


def ours(name):
    """The Crate's own copy of name, when it is there and of the version pinned here; else ""."""
    p = os.path.join(HOME, "bin", name)
    try:
        with open(os.path.join(HOME, "bin", "." + name)) as f:
            ok = f.read().strip() == want(name)
    except OSError:
        ok = False
    return p if ok and os.access(p, os.X_OK) else ""


def find(name):
    """name on this Mac ("" when there is none): Homebrew's, else one on the PATH, else The Crate's own."""
    for d in BREW:
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    p = shutil.which(name)
    if p and os.path.realpath(p) != os.path.realpath(os.path.join(HOME, "bin", name)):
        return p
    return ours(name)


def lame_here():
    """Can The Crate bring LAME itself to this Mac (else the LAME inside ffmpeg writes the MP3s)?"""
    if os.path.exists(os.path.join(HOME, ".no-lame")):
        return False
    need = LAME.get(arch())
    return bool(need) and macos() >= need[0]


def ready():
    """Everything mp3.py needs is here."""
    return bool(find("ffmpeg") and find("ffprobe") and (find("lame") or not lame_here()))


def busy():
    """True while a setup is fetching (for the page)."""
    try:
        with open(os.path.join(HOME, ".getting")) as f:
            os.kill(int(f.read().strip()), 0)
        return True
    except (OSError, ValueError):
        return False


def log(dir, text):
    print(text)
    if dir:
        with open(os.path.join(dir, "dj.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %R')}  {text}\n")


# ---- the steps (fetch, signed and sign are what the tests stand in for)

def fetch(url, to, headers=()):
    """url into the file at to (macOS's own curl and its own certificates). Raises OSError when it didn't come."""
    cmd = ["curl", "-fsSL", "--retry", "2", "--connect-timeout", "30", "-o", to]
    for h in headers:
        cmd += ["-H", h]
    r = subprocess.run(cmd + [url], capture_output=True, text=True)
    if r.returncode or not os.path.isfile(to):
        raise OSError(f"the download didn't come through ({(r.stderr.strip() or 'curl ' + str(r.returncode))[:120]})")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def signed(path):
    """macOS confirms the file carries Martin Riedl's Developer ID signature, unchanged."""
    r = subprocess.run(["codesign", "--verify", "--strict", "-R",
                        f'=anchor apple generic and certificate leaf[subject.OU] = "{TEAM}"', path], capture_output=True)
    return r.returncode == 0


def sign(path):
    """Signed for this Mac only (ad hoc), as Homebrew does after it points a program at its libraries."""
    r = subprocess.run(["codesign", "--force", "--sign", "-", path], capture_output=True, text=True)
    if r.returncode:
        raise OSError(f"it couldn't be signed for this Mac ({r.stderr.strip()[:120]})")


def starts(path, name):
    """It runs here and names itself."""
    try:
        r = subprocess.run([path, "-version" if name != "lame" else "--version"], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and SAYS[name] in r.stdout[:400]


LOADS = (0xC, 0xD, 0x18 | 0x80000000, 0x1F | 0x80000000)  # LC_LOAD_DYLIB, LC_ID_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB


def relink(path):
    """Points a Homebrew bottle's file at the libraries beside it: each library path that names Homebrew's folders
    (@@HOMEBREW_PREFIX@@/..., @@HOMEBREW_CELLAR@@/...) becomes @loader_path/<its file name>, written in place in its
    own load command (always room: the new path is shorter). Only a 64-bit Mac program or library (one chip)."""
    with open(path, "rb") as f:
        d = bytearray(f.read())
    if len(d) < 32 or struct.unpack_from("<I", d, 0)[0] != 0xFEEDFACF:
        raise OSError(f"{os.path.basename(path)} isn't a Mac program of one chip")
    n, o, done = struct.unpack_from("<I", d, 16)[0], 32, 0
    for _ in range(n):
        cmd, size = struct.unpack_from("<2I", d, o)
        if size < 8 or o + size > len(d):
            raise OSError(f"{os.path.basename(path)} has a damaged header")
        if cmd in LOADS:
            at = struct.unpack_from("<I", d, o + 8)[0]
            old = bytes(d[o + at:o + size]).split(b"\0")[0]
            if old.startswith(b"@@HOMEBREW_"):
                new = b"@loader_path/" + old.rsplit(b"/", 1)[-1]
                if len(new) >= size - at:
                    raise OSError(f"{os.path.basename(path)}: no room for {new.decode()}")
                d[o + at:o + size] = new + b"\0" * (size - at - len(new))
                done += 1
        o += size
    with open(path, "wb") as f:
        f.write(d)
    return done


# ---- getting them

def get_ffmpeg(tmp, name):
    """name (ffmpeg or ffprobe) from Martin Riedl's build into tmp: checked, started. Returns its path."""
    where, sums = FF[arch()]
    z = os.path.join(tmp, name + ".zip")
    fetch(f"{RIEDL}/{where}/{name}.zip", z)
    if sha256(z) != sums[name]:
        raise OSError(f"the {name} download is not the one expected (sha256): nothing was installed")
    out = os.path.join(tmp, name)
    with zipfile.ZipFile(z) as zf:
        if name not in zf.namelist():
            raise OSError(f"the {name} download doesn't hold {name}: nothing was installed")
        with zf.open(name) as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.chmod(out, 0o755)
    if not signed(out):
        raise OSError(f"{name} doesn't carry its maker's signature (Martin Riedl, {TEAM}): nothing was installed")
    if not starts(out, name):
        raise OSError(f"{name} was fetched but won't start on this Mac")
    return out


def get_lame(tmp):
    """LAME and its libraries from Homebrew's bottles into tmp/lame/: checked, pointed at each other, signed for this
    Mac. Returns the folder. Raises OSError (download, fingerprint) or RuntimeError (it won't start here)."""
    out = os.path.join(tmp, "lame")
    os.makedirs(out)
    for formula, sha, files in LAME[arch()][1]:
        t = os.path.join(tmp, formula + ".tar.gz")
        fetch(f"{GHCR}/{formula}/blobs/sha256:{sha}", t, ["Authorization: Bearer QQ=="])  # (ghcr's anonymous token)
        if sha256(t) != sha:
            raise OSError(f"the {formula} download is not the one expected (sha256): nothing was installed")
        with tarfile.open(t) as tf:
            for member, to in files.items():
                m = tf.getmember(member)
                if not m.isfile():
                    raise OSError(f"the {formula} download isn't as expected: nothing was installed")
                with tf.extractfile(m) as src, open(os.path.join(out, to), "wb") as dst:
                    shutil.copyfileobj(src, dst)
    for f in sorted(os.listdir(out)):
        p = os.path.join(out, f)
        os.chmod(p, 0o755)
        relink(p)
        sign(p)
    if not starts(os.path.join(out, "lame"), "lame"):
        raise RuntimeError("LAME was fetched but won't start on this Mac")
    return out


def put(src, name):
    """src into its place as The Crate's own name (whole, or not at all) and noted with its pins."""
    bin = os.path.join(HOME, "bin")
    os.makedirs(bin, exist_ok=True)
    os.replace(src, os.path.join(bin, name))
    with open(os.path.join(bin, "." + name), "w") as f:
        f.write(want(name) + "\n")


def link(name):
    """~/.local/bin/name -> The Crate's own copy, unless something else already has that name there."""
    at, to = os.path.join(LINKS, name), os.path.join(HOME, "bin", name)
    if os.path.lexists(at) and not (os.path.islink(at) and os.readlink(at) == to):
        return
    os.makedirs(LINKS, exist_ok=True)
    if not os.path.lexists(at):
        os.symlink(to, at)


def setup(dir=None):
    """Gets whatever is missing. True when everything mp3.py needs is here; a failure is logged (MP3 PROBLEM)."""
    if ready():
        return True
    os.makedirs(HOME, exist_ok=True)
    with open(os.path.join(HOME, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one at a time; the next finds it done
        if ready():
            return True
        with open(os.path.join(HOME, ".getting"), "w") as f:
            f.write(str(os.getpid()))
        try:
            return _setup(dir)
        finally:
            try:
                os.remove(os.path.join(HOME, ".getting"))
            except OSError:
                pass


def _setup(dir):
    if arch() not in FF or macos() < 12:
        log(dir, "MP3 PROBLEM: this Mac is older than macOS 12, which the MP3 tools need; your songs stay as they are.")
        return False
    need = [n for n in ("ffmpeg", "ffprobe") if not find(n)]
    lame = lame_here() and not find("lame")
    log(dir, "MP3: getting the tools that make MP3s (" + " and ".join(["ffmpeg"] * bool(need) + ["LAME"] * lame) +
        ", a one-time download of about " + str(30 * len(need) + 2 * lame) + " MB)...")
    ok = True
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        for name in need:
            try:
                put(get_ffmpeg(tmp, name), name)
                link(name)
            except OSError as e:
                ok = False
                log(dir, f"MP3 PROBLEM: couldn't get {name}: {e}. The next sync tries again.")
        if lame:
            try:
                got = get_lame(tmp)
                os.makedirs(os.path.join(HOME, "bin"), exist_ok=True)  # (also when ffmpeg was already here)
                for f in sorted(os.listdir(got)):
                    if f != "lame":
                        os.replace(os.path.join(got, f), os.path.join(HOME, "bin", f))
                put(os.path.join(got, "lame"), "lame")
            except OSError as e:
                ok = False
                log(dir, f"MP3 PROBLEM: couldn't get LAME: {e}. The next sync tries again.")
            except RuntimeError as e:  # lasting: ffmpeg's own LAME writes the MP3s from now on
                with open(os.path.join(HOME, ".no-lame"), "w") as f:
                    f.write(f"{e}\n")
                log(dir, f"MP3 PROBLEM: {e}; MP3s are written by the LAME inside ffmpeg instead (same 320 kbps).")
    if ok and ready():
        log(dir, "MP3: the tools that make MP3s are ready.")
    return ready()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "show":
        for n in ("ffmpeg", "ffprobe", "lame"):
            print(f"{n}: {find(n) or ('not here' if n != 'lame' or lame_here() else 'the LAME inside ffmpeg')}")
    elif len(sys.argv) == 3 and sys.argv[1] == "setup":
        sys.exit(0 if setup(sys.argv[2]) else 1)
    else:
        sys.exit(__doc__)
