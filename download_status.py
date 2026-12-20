"""The playlist's songs, in its order, and how each stands while a sync runs (the main page's "Playlist download
status"). sync.sh saves the list (one flat read of the playlist) before its pass, and writes the song being downloaded
to .dl-progress; /api/state reads only those two small files (and .listing's links, once per change)."""
import json
import os
import re
import sys
from urllib.parse import unquote, urlsplit

MANIFEST = ".download-tracks.json"
PROGRESS_FILE = ".dl-progress"  # sync.sh: the "Downloading item N of M" line, then the song's own progress
PROGRESS = re.compile(r"^CRATE_PROGRESS (\d+) (\d+) (\d+|NA)\s*$")


def save(directory, url, tracks):
    path = os.path.join(directory, MANIFEST)
    with open(path + ".tmp", "w") as stream:
        json.dump({"url": url, "tracks": tracks}, stream)
    os.replace(path + ".tmp", path)


def soundcloud(directory, url, entries):
    tracks = []
    for line in entries:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        track_id = str(entry.get("id") or "")
        link = entry.get("webpage_url") or entry.get("url") or ""
        if track_id.isdigit() and link:
            name = " - ".join(filter(None, (entry.get("uploader"), entry.get("title"))))
            slug = unquote(urlsplit(link).path.rstrip("/").rsplit("/", 1)[-1]).replace("-", " ")
            tracks.append({"id": track_id, "link": link, "name": name or slug or f"SoundCloud track {track_id}"})
    if tracks:
        save(directory, url, tracks)


_links = {}  # .listing's {track id: its SoundCloud page}, kept while the file is unchanged (it can be megabytes)


def listing_links(directory):
    path = os.path.join(directory, ".listing")
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (st.st_mtime_ns, st.st_size)
    if _links.get("key") != key:
        got = {}
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("webpage_url"):
                    got[str(entry.get("id"))] = entry["webpage_url"]
        _links.update(key=key, got=got)
    return _links["got"]


def now(directory, tracks):
    """(the playlist's song being downloaded: {its id: percent, or None when unknown}, the number of the song the
    pass is at) from .dl-progress, which sync.sh rewrites each second."""
    progress, current = {}, 0
    try:
        with open(os.path.join(directory, PROGRESS_FILE), encoding="utf-8", errors="replace") as stream:
            lines = stream.read(4096).splitlines()
    except OSError:
        return progress, current
    for line in lines:
        match = PROGRESS.fullmatch(line)
        item = re.match(r"\[download\] Downloading item (\d+) of (\d+)", line)
        if match:
            track_id, done, total = match.groups()
            if total == "NA":
                progress = {track_id: None}
            elif int(total) > 0 and int(done) < int(total):
                progress = {track_id: 100 * int(done) // int(total)}
        elif item:
            current = int(item[1]) if int(item[2]) == len(tracks) else 0
    return progress, current


def rows(directory, url, have, buy, phase, read, title_by_link):
    """The playlist's songs in its own order, each with how it stands: complete, checking, reading (the one the pass
    is at), downloading (with percent), or the to-get list's state."""
    try:
        manifest = json.loads(read(MANIFEST) or "{}")
    except ValueError:
        return []
    if not isinstance(manifest, dict) or manifest.get("url") != url:
        return []
    tracks = [t for t in manifest.get("tracks") or [] if isinstance(t, dict) and t.get("link")]
    files = {track["link"]: track["file"] for track in have if track["link"]}
    links_by_id = listing_links(directory) if any("id" in track for track in tracks) else {}
    pending = {track["link"]: track for track in buy}
    progress, current = now(directory, tracks) if phase == "soundcloud" else ({}, 0)
    result = []
    for index, track in enumerate(tracks, 1):
        track_id = track.get("id")
        link = links_by_id.get(track_id, track["link"])
        file = files.get(link, "")
        missing = pending.get(link, {})
        state = "complete" if file else "checking" if phase == "soundcloud" else missing.get("state", "missing")
        if state == "checking" and current:
            state = "reading" if index == current else "alternate" if index < current else "checking"
        row = {"name": title_by_link.get(link, (track.get("name") or link,))[0], "state": state,
               "file": file, "why": missing.get("why", "") if state == "missing" else ""}
        if not file and track_id in progress:
            row["state"] = "downloading"
            if progress[track_id] is not None:
                row["percent"] = progress[track_id]
        result.append(row)
    return result


if __name__ == "__main__":
    soundcloud(*sys.argv[1:], sys.stdin)
