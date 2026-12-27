#!/usr/bin/env python3
"""A folder of playlists made from a file, through the running app (the same presses as on the Library page).

    folderlists.py plan "Show" lists.json     what it would make: nothing is changed
    folderlists.py go "Show" lists.json       makes the folder and its playlists; again with another file: made as it is
    folderlists.py undo "Show"                takes away what go made

lists.json: {"Playlist": ["Folder/song.mp3", ...] or [{"rel": "Folder/song.mp3"}, ...], ...}, playlists and songs in
their order. What it made is noted in folder-lists.json by id: a playlist or folder of yours is never taken over, even
with the same name, and a playlist you changed since is left as you made it."""
import json, os, sys, unicodedata, urllib.error, urllib.request

DIR = os.path.dirname(os.path.abspath(__file__))
MUSIC = os.path.expanduser("~/Music/SoundCloud Sync")
NOTES = "folder-lists.json"


class Stop(Exception):
    """Nothing (more) was done, and why."""


def nfc(s):
    return unicodedata.normalize("NFC", s)


def ask(body=None):
    """The app's answer to one press on your playlists (None: as they are now)."""
    at = f"127.0.0.1:{int(os.environ.get('CRATE_PORT', 4780))}"
    r = urllib.request.Request(f"http://{at}/api/my-playlists", json.dumps(body).encode() if body else None,
                               {"Content-Type": "application/json", "Origin": f"http://{at}"} if body else {})
    try:
        with urllib.request.urlopen(r, timeout=300) as a:
            return json.load(a)
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e).get("error")
        except ValueError:
            why = ""
        raise Stop(why or f"The Crate said no ({e.code}).")
    except OSError:
        raise Stop("The Crate isn't open.")


def wanted(path):
    """[(name, [songs])] as the file has them."""
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        got = [(n.strip(), list(dict.fromkeys(nfc(s if isinstance(s, str) else s["rel"]) for s in songs)))
               for n, songs in v.items()]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise Stop(f"{path} can't be used: {e!r}"[:300])
    if not got or not all(n for n, _ in got) or len({n.lower() for n, _ in got}) < len(got):
        raise Stop("Each playlist needs a name of its own.")
    return got


def notes(dir):
    try:
        with open(os.path.join(dir, NOTES), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # (never written over: it says which playlists are its own)
        raise Stop(f"{NOTES} can't be read: {e!r}"[:300])


def note(dir, all):
    at = os.path.join(dir, NOTES)
    with open(at + ".tmp", "w", encoding="utf-8") as f:
        json.dump(all, f, ensure_ascii=False, indent=1)
    os.replace(at + ".tmp", at)


def songs(p):
    return [i["key"] for i in p["items"]]


def made(got, id):
    """The songs a playlist has now, from the app's answer to a press."""
    return next((songs(p) for p in got["lists"] if p["id"] == id), [])


def look(folder, want, mine, now, library):
    """What go would do: {make, fill, same, yours, gone: [names], missing: {name: [songs not in the library]}}."""
    at, known = {p["id"]: p for p in now["lists"]}, mine.get("lists", {})
    out = {"make": [], "fill": [], "same": [], "yours": [], "gone": [], "missing": {}}
    for name, rels in want:
        away = [r for r in rels if r not in library]
        if away:
            out["missing"][name] = away
        p = at.get((known.get(name) or {}).get("id"))
        if not p:
            if any(q["name"].lower() == name.lower() for q in now["lists"]):
                raise Stop(f'You already have a playlist called "{name}". Rename one of them first.')
            out["make"].append(name)
        elif songs(p) == [r for r in rels if r in library]:
            out["same"].append(name)
        else:
            out["fill" if songs(p) == known[name]["songs"] else "yours"].append(name)
    names = {n for n, _ in want}
    for name, was in known.items():
        if name not in names and was["id"] in at:
            out["gone" if songs(at[was["id"]]) == was["songs"] else "yours"].append(name)
    if mine.get("folder") not in {f["id"] for f in now["folders"]}:
        if any(f["name"].lower() == folder.lower() for f in now["folders"]):
            raise Stop(f'You already have a folder called "{folder}". Rename one of them first.')
    return out


def go(folder, want, library, dir=DIR, ask=ask):
    """The folder and its playlists made as the file has them: what was done (look)."""
    all, now = notes(dir), lists(ask)
    mine = all.setdefault(folder, {"lists": {}})
    todo = look(folder, want, mine, now, library)
    if todo["missing"]:
        raise Stop("Not in your library: " + ", ".join(r for m in todo["missing"].values() for r in m)[:1500])
    for name in todo["gone"]:
        ask({"op": "delete", "id": mine["lists"][name]["id"]})
        del mine["lists"][name]
        note(dir, all)
    for name, rels in reversed(want):  # (a new playlist goes on top: the last one first)
        if name in todo["make"]:
            got = ask({"op": "create", "name": name, "keys": rels})
            mine["lists"][name] = {"id": got["made"], "songs": made(got, got["made"])}
            note(dir, all)
        elif name in todo["fill"]:
            id = mine["lists"][name]["id"]
            ask({"op": "remove", "id": id, "keys": mine["lists"][name]["songs"]})
            mine["lists"][name]["songs"] = []
            note(dir, all)
            mine["lists"][name]["songs"] = made(ask({"op": "add", "id": id, "keys": rels}), id)
            note(dir, all)
    now = lists(ask)
    ids = [mine["lists"][n]["id"] for n, _ in want]
    if mine.get("folder") not in {f["id"] for f in now["folders"]}:
        mine["folder"] = ask({"op": "folder", "name": folder, "ids": ids})["folder"]
        note(dir, all)
    else:
        for p in now["lists"]:
            if p["id"] in ids and p["name"] in todo["make"]:
                ask({"op": "putIn", "id": p["id"], "folder": mine["folder"]})
    now = lists(ask)
    if [p["id"] for p in now["lists"] if p["id"] in ids] != ids:
        ask({"op": "order", "ids": ids, "v": now["v"]})
    short = [name for name, rels in want if name not in todo["yours"] and mine["lists"][name]["songs"] != rels]
    if short:
        raise Stop("The Crate didn't take every song of: " + ", ".join(short))
    return todo


def undo(folder, dir=DIR, ask=ask):
    """What go made taken away again: ([playlists deleted], [those you changed since, left as they are])."""
    all, now = notes(dir), lists(ask)
    mine = all.get(folder)
    if not mine:
        raise Stop(f'"{folder}" was not made by this.')
    at, gone, kept = {p["id"]: p for p in now["lists"]}, [], []
    place = {id: n for n, id in enumerate(at)}
    for name, was in sorted(mine["lists"].items(), key=lambda x: place.get(x[1]["id"], -1)):
        p = at.get(was["id"])
        if p and songs(p) != was["songs"]:
            kept.append(p["name"])
        elif p:
            ask({"op": "delete", "id": p["id"]})
            gone.append(p["name"])
        del mine["lists"][name]
        note(dir, all)
    if mine.get("folder") in {f["id"] for f in now["folders"]}:
        ask({"op": "folderGone", "id": mine["folder"]})
    del all[folder]
    note(dir, all)
    return gone, kept


def lists(ask):
    now = ask()
    if now.get("problem"):
        raise Stop(now["problem"])
    if "folders" not in now:
        raise Stop("This version of The Crate has no folders yet: update it first.")
    return now


def said(todo, want):
    n = {name: len(rels) for name, rels in want}
    for what, how in (("make", "new"), ("fill", "songs changed"), ("same", "already there"),
                      ("yours", "you changed it: left as it is"), ("gone", "not in the file any more: deleted")):
        for name in todo[what]:
            print(f"  {name}: {f'{n[name]} songs, ' if name in n else ''}{how}")
    for name, away in todo["missing"].items():
        print(f"  {name}: {len(away)} not in your library: {', '.join(away)[:600]}")


def main(args):
    if len(args) == 2 and args[0] == "undo":
        gone, kept = undo(args[1])
        print(f"Deleted: {', '.join(gone) or 'nothing'}.")
        if kept:
            print(f"Kept, you changed them: {', '.join(kept)}.")
        return 0
    if len(args) != 3 or args[0] not in ("plan", "go"):
        print(__doc__)
        return 2
    import dj
    library, want = {nfc(r) for r in dj.tracks(DIR, MUSIC)}, wanted(args[2])
    print(args[1])
    if args[0] == "plan":
        said(look(args[1], want, notes(DIR).get(args[1], {}), lists(ask), library), want)
        print("Nothing was changed.")
        return 0
    said(go(args[1], want, library), want)
    print("Done. It goes on to your USB and your DJ apps with the next deck update (rekordbox closed).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Stop as e:
        sys.exit(f"Stopped: {e}")
