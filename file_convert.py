"""Convert local audio uploads and publish finished files in Downloads."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

import mp3tools

FORMATS = {
    "mp3": ("MP3 · 320 kbps", "mp3", ["-c:a", "libmp3lame", "-b:a", "320k"]),
    "wav": ("WAV · 24-bit PCM", "wav", ["-c:a", "pcm_s24le"]),
    "aiff": ("AIFF · 24-bit PCM", "aiff", ["-c:a", "pcm_s24be"]),
    "flac": ("FLAC · Lossless", "flac", ["-c:a", "flac"]),
    "aac": ("AAC / M4A · 256 kbps", "m4a", ["-c:a", "aac", "-b:a", "256k"]),
    "alac": ("ALAC / M4A · Lossless", "m4a", ["-c:a", "alac"]),
    "opus": ("Opus · 192 kbps", "opus", ["-c:a", "libopus", "-b:a", "192k"]),
    "ogg": ("Ogg Vorbis", "ogg", ["-c:a", "libvorbis", "-q:a", "6"]),
}
MAX_UPLOAD = 2 * 1024 ** 3
INPUTS = "aac,ac3,acm,aiff,alaw,amr,ape,au,caf,dsf,dts,eac3,flac,gsm,m4v,matroska,mlp,mov,mp3,mpc,mpc8,mpeg,mpegts,ogg,rm,shorten,sox,spdif,tak,truehd,tta,voc,w64,wav,wv,asf"
BATCH_NAME = re.compile(r"The Crate Converted \d{4}-\d{2}-\d{2} [0-9a-f]{12}")
DOWNLOADS = Path.home() / "Downloads"
_slots = threading.BoundedSemaphore(2)


class Problem(ValueError):
    pass


def encoder():
    """The ffmpeg The Crate already uses (mp3tools: Homebrew's, else its own pinned build); "" while there is none."""
    return mp3tools.find("ffmpeg")


_encoders = {}


def encoders(ffmpeg):
    """The audio encoders this ffmpeg was built with (Homebrew's has no libvorbis), read once per build."""
    try:
        key = (ffmpeg, os.stat(ffmpeg).st_mtime_ns)
    except OSError:
        return set()
    if key not in _encoders:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return set()
        _encoders[key] = {m.group(1) for m in re.finditer(r"^ A\S* +(\S+)", out, re.M)}
    return _encoders[key]


def formats():
    """{format: label} this Mac can make: only what its ffmpeg encodes (every one while it is still being fetched)."""
    ffmpeg = encoder()
    have = encoders(ffmpeg) if ffmpeg else None
    return {key: spec[0] for key, spec in FORMATS.items() if have is None or spec[2][1] in have}


def get_encoder():
    """No ffmpeg yet: fetch The Crate's own in the background (as the MP3 setting does), never on this request."""
    if not mp3tools.busy():
        threading.Thread(target=mp3tools.setup, daemon=True).start()


def batch_folder(identifier):
    if not BATCH_NAME.fullmatch(identifier):
        raise Problem("Invalid conversion folder.")
    return DOWNLOADS / identifier


def output_name(filename, single):
    # Limit UTF-8 bytes so names remain within macOS filesystem limits even for multibyte titles.
    clean = re.sub(r"[\\/\x00-\x1f\x7f:]", "_", filename).strip(". ")
    stem = Path(clean).stem.strip(". ").encode()[:170].decode(errors="ignore") or "Track"
    return stem + (" (converted)" if single else "")


def is_single(name):
    return bool(re.fullmatch(r".+ \(converted\)(?: \([0-9]+\))?", Path(name).stem, re.DOTALL))


def convert(stream, length, filename, format_key, batch=""):
    if format_key not in FORMATS or not 0 < length <= MAX_UPLOAD or not filename:
        raise Problem("Choose a format and a file up to 2 GiB.")
    folder = batch_folder(batch) if batch else DOWNLOADS
    if not _slots.acquire(blocking=False):
        raise Problem("The converter is busy. Try this track again shortly.")
    try:
        ffmpeg = encoder()
        if not ffmpeg:
            get_encoder()
            raise Problem("Getting the converter ready. Try again in a minute.")
        label, suffix, options = FORMATS[format_key]
        if options[1] not in encoders(ffmpeg):
            raise Problem(f"This Mac's converter can't make {label} files. Choose another format.")
        DOWNLOADS.mkdir(exist_ok=True)
        name = output_name(filename, not batch)
        with tempfile.TemporaryDirectory(prefix=".crate-convert-", dir=DOWNLOADS) as work:
            source, output = Path(work) / "upload", Path(work) / f"output.{suffix}"
            with source.open("wb") as upload:
                remaining = length
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise Problem("The upload ended early. Select the file and try again.")
                    upload.write(chunk)
                    remaining -= len(chunk)
            command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
                       "-format_whitelist", INPUTS, "-i", str(source), "-map", "0:a:0", "-vn",
                       "-map_metadata", "0", *options, str(output)]
            try:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=3600)
            except subprocess.TimeoutExpired:
                raise Problem("This conversion took too long.") from None
            if result.returncode or not output.is_file() or not output.stat().st_size:
                raise Problem("This file could not be decoded or converted. Check that it contains readable audio.")
            folder.mkdir(mode=0o700, exist_ok=True)
            if batch and (folder.is_symlink() or folder.resolve().parent != DOWNLOADS.resolve()):
                raise Problem("The conversion folder is unavailable.")
            for number in range(1, 1001):
                label = name if number == 1 else f"{name} ({number})"
                target = folder / f"{label}.{suffix}"
                try:
                    os.link(output, target)
                    return {"file": target.name, "folder": batch}
                except FileExistsError:
                    continue
            raise Problem("Too many files have the same name.")
    finally:
        _slots.release()


def reveal(folder, file):
    root = DOWNLOADS.resolve()
    if folder:
        path = batch_folder(folder)
        if path.is_symlink() or not path.is_dir() or path.resolve().parent != root:
            raise Problem("That conversion folder is no longer in Downloads.")
        command = ["/usr/bin/open", str(path)]
    else:
        if not file or Path(file).name != file or not is_single(file):
            raise Problem("Invalid converted filename.")
        path = DOWNLOADS / file
        if path.is_symlink() or not path.is_file():
            raise Problem("That converted file is no longer in Downloads.")
        command = ["/usr/bin/open", "-R", str(path)]
    if subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise Problem("Finder could not open the output location.")
