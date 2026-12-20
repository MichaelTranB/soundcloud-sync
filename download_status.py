"""Playlist membership and live transfer status for the dashboard."""
import json
import os
import re
import sys
from urllib.parse import unquote, urlsplit

MANIFEST = ".download-tracks.json"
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


def rows(directory, url, have, buy, phase, read, title_by_link):
    try:
        manifest = json.loads(read(MANIFEST) or "{}")
    except ValueError:
        return []
    if manifest.get("url") != url:
        return []
    tracks = manifest["tracks"]
    files = {track["link"]: track["file"] for track in have if track["link"]}
    links_by_id = {}
    if any("id" in track for track in tracks):
        for line in read(".listing").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("webpage_url"):
                links_by_id[str(entry.get("id"))] = entry["webpage_url"]
    pending = {track["link"]: track for track in buy}
    progress = {}
    current = 0
    if phase == "soundcloud":
        log = os.path.join(directory, "last-run.log")
        try:
            if os.path.getmtime(log) >= os.path.getmtime(os.path.join(directory, ".running")):
                with open(log, "rb") as stream:
                    stream.seek(max(0, os.fstat(stream.fileno()).st_size - 65536))
                    for line in stream.read().decode(errors="replace").splitlines():
                        match = PROGRESS.fullmatch(line)
                        if match:
                            track_id, done, total = match.groups()
                            if total == "NA":
                                progress = {track_id: None}
                            elif int(total) > 0 and int(done) < int(total):
                                progress = {track_id: 100 * int(done) // int(total)}
                            else:
                                progress.clear()
                        elif line.startswith("[download] Downloading item "):
                            item = re.match(r"\[download\] Downloading item (\d+) of (\d+)", line)
                            current = int(item[1]) if item and int(item[2]) == len(tracks) else 0
                            progress.clear()
                        elif line.startswith("ERROR:"):
                            progress.clear()
        except OSError:
            pass
    result = []
    for index, track in enumerate(tracks, 1):
        link, track_id = track["link"], track.get("id")
        link = links_by_id.get(track_id, link)
        file = files.get(link, "")
        missing = pending.get(link, {})
        state = "complete" if file else "checking" if phase == "soundcloud" else missing.get("state", "missing")
        if state == "checking" and current:
            state = "reading" if index == current else "alternate" if index < current else "checking"
        row = {"name": title_by_link.get(link, (track["name"],))[0], "state": state,
               "file": file, "why": missing.get("why", "") if state == "missing" else ""}
        if not file and track_id in progress:
            row["state"] = "downloading"
            if progress[track_id] is not None:
                row["percent"] = progress[track_id]
        result.append(row)
    return result


if __name__ == "__main__":
    soundcloud(*sys.argv[1:], sys.stdin)
