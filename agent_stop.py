#!/usr/bin/env python3
"""Claude's "keep going" check for a Have-Claude-download-them run (app.py starts Claude with it as a Stop hook).

Each time Claude goes to stop, it counts the free links still on The Crate's list. While some are left, Claude is
sent back to the list once with a reminder: songs waiting on a sign-in are skipped and come back later, so one
login doesn't end a long run. The second stop in a row always goes through, so Claude can still finish, or ask a
question it truly needs answered. A background run (the page's one click) is told never to ask, only to mark what
needs the person on the list page."""
import json, os, re, sys

try:
    if json.load(sys.stdin).get("stop_hook_active"):
        sys.exit(0)  # already sent back once this turn: let it stop
except ValueError:
    pass
HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, ".agent-run.json")) as f:
        run = json.load(f)
    job, bg = run.get("job"), run.get("bg")
except (OSError, ValueError, AttributeError):
    job, bg = "", False
if job == "scpl":  # songs from a USB into SoundCloud playlists
    sys.path.insert(0, HERE)
    import scplaylists
    left = scplaylists.counts(HERE)["left"]
    if left:
        print(json.dumps({"decision": "block", "reason":
            f"The Crate still lists {left} song(s) to add to SoundCloud playlists. Carry on with the next one. If "
            "something waits on me (a sign-in, a check), leave its tab open and tell me in one line. If you're "
            "asking me something you can't go on without, or every song left waits on me, stop now with your short "
            "list."}))
    sys.exit(0)
try:
    with open(os.path.join(HERE, "to-buy.tsv")) as f:
        left = sum(1 for l in f if len(p := l.rstrip("\n").split("\t")) > 2 and re.match(r"https?://\S+$", p[2]))
except OSError:
    sys.exit(0)
if left and bg:  # in the background, from the page's button: nobody reads the chat, so nothing is asked there
    print(json.dumps({"decision": "block", "reason":
        f"The Crate still lists {left} free song(s). If any is one you can still get, carry on with it. Nobody is "
        "reading this chat, so don't ask me anything here: a song waiting on me (a sign-in, a code, a check) is "
        "marked \"Needs me\" on the list page with what to do, its tab left open; check back on those now and "
        "then. Once every song left is done, skipped or waiting on me, stop with your short list."}))
elif left:
    print(json.dumps({"decision": "block", "reason":
        f"The Crate still lists {left} free song(s). If any is one you can still get, carry on with it. Songs "
        "waiting on me (a sign-in, a code, a check): leave their tabs open, tell me in one line, and check back on "
        "them now and then. If you're asking me something you can't go on without, or every song left is done, "
        "skipped or waiting on me, stop now with your short list."}))
