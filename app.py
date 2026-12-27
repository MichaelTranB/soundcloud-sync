#!/usr/bin/env python3
"""The Crate: a small local page for the SoundCloud sync. Standard library only.

Listens on 127.0.0.1 only. Every write checks the Host and Origin headers, so another website open
in the browser cannot press the buttons.
"""
import contextlib, fcntl, glob, json, os, plistlib, re, shlex, shutil, signal, subprocess, sys, tempfile, threading, time, unicodedata, urllib.parse
import audio, freedl, ignore, links, playlists, safety, skipped, soulseek, tour, whatsnew
import aiff, club, covers, decklock, details, dj, friend, otherdj, genres, keeplists, layout, liked, mp3, okmark, recognise, scplaylists, usb_ask, waveform
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import autodecks, backup, cloud, cuelearn, cueedit, edition, energy, gridedit, mp3tools, naming, owncloud, phone, place, removed, smartedit, tempo, twins, usbedit, usbroles, waiting
import slskshare
import scimport
import streamcues
import listsync, myplaylists
import tags
import oneflight
import searchname
import download_status, file_convert
import ejectall
import safesync
import starter
import signin_first

DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.expanduser("~/Music/SoundCloud Sync")
EDITION = edition.load(DIR)  # the Mac app (updates through the app); a paid edition, later: no downloads
FDA_NAME = "The Crate" if EDITION["app"] else "Crate Helper"  # what Full Disk Access is turned on for
SLSK = OUT  # soulseek.sh's downloads land in the music folder, with everything else
PORT = int(os.environ.get("CRATE_PORT", 4780))  # another port only for trying a copy side by side
HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
AUDIO = (".wav", ".flac", ".aif", ".aiff", ".mp3", ".m4a", ".ogg", ".opus")
PLAYLIST_RE = re.compile(r"^https://(on\.|m\.|www\.)?soundcloud\.com/\S+$")


def is_playlist(url):
    """A SoundCloud, Spotify or Apple Music playlist link."""
    return bool(PLAYLIST_RE.match(url) or playlists.service(url))
PROFILE_RE = re.compile(r"^(?:https?://(?:www\.|m\.)?soundcloud\.com/)?([A-Za-z0-9_-]{1,60})/?$")
# "none" lists public playlists only; the others borrow the SoundCloud session of that browser.
BROWSERS = ("chrome", "safari", "brave", "firefox", "edge", "none")
YTDLP = next((p for p in (shutil.which("yt-dlp"), os.path.expanduser("~/.local/bin/yt-dlp"), "/opt/homebrew/bin/yt-dlp",
                          "/usr/local/bin/yt-dlp") if p and os.access(p, os.X_OK)), os.path.expanduser("~/.local/bin/yt-dlp"))  # (where ytdlp.sh puts it)
_slsk = {"at": 0.0, "ok": False, "user": ""}
_lists = threading.Lock()  # one change to saved.json / playlist.txt at a time (the server is threaded)
_agent_start = threading.Lock()  # one assistant start at a time (/api/agent)


def agent_app(who):
    """Claude Code (its claude command) or the Codex app, when this Mac has one: the Free links button hands it the
    list. The Crate works the same without them."""
    if who == "claude":
        places = (shutil.which("claude"), "~/.local/bin/claude", "~/.claude/local/claude", "/opt/homebrew/bin/claude",
                  "/usr/local/bin/claude")
        return next((p for p in map(lambda x: x and os.path.expanduser(x), places) if p and os.access(p, os.X_OK)), "")
    if who == "codex":  # the Codex app, or the ChatGPT app for Mac, which is now the same app (it includes Codex)
        import plistlib
        for p in ("/Applications/Codex.app", "~/Applications/Codex.app", "/Applications/ChatGPT.app",
                  "~/Applications/ChatGPT.app"):
            p = os.path.expanduser(p)
            try:
                with open(os.path.join(p, "Contents/Info.plist"), "rb") as f:
                    if plistlib.load(f).get("CFBundleIdentifier") == "com.openai.codex":
                        return p
            except (OSError, ValueError):
                pass
    return ""


CHROME = "Google Chrome"
EXT = {"claude": "fcoeoabgfenejglbffodgkkbkcdhcgfn", "codex": "hehggadaopoacecdllhhajmbjkdcmajg"}  # their Chrome add-ons


def chrome_app():
    return next((p for p in (f"/Applications/{CHROME}.app", os.path.expanduser(f"~/Applications/{CHROME}.app"))
                 if os.path.isdir(p)), "")


def open_chrome(page="/free"):
    """Opens Chrome on The Crate's list (free links, or songs for SoundCloud playlists) before the assistant starts,
    so its Chrome add-on is already connected when it looks (a just-started Chrome takes a few seconds). True when
    Chrome had to be started."""
    cold = subprocess.run(["pgrep", "-xq", CHROME]).returncode != 0
    subprocess.run(["open", "-a", CHROME, f"http://localhost:{PORT}{page}"], check=False)
    return cold


def agent_uses():
    """Which assistant this person already uses, from what's on the Mac (an app or command is there; nothing in it is
    read): picks the one the Claude/Codex guide opens on when neither is set up yet."""
    there = lambda *ps: any(os.path.exists(os.path.expanduser(p)) for p in ps)
    return {"claude": bool(agent_app("claude")) or there("/Applications/Claude.app", "~/Applications/Claude.app"),
            "codex": bool(agent_app("codex")) or bool(shutil.which("codex")) or there(
                "/Applications/ChatGPT.app", "~/Applications/ChatGPT.app", "/opt/homebrew/bin/codex",
                "/usr/local/bin/codex", "~/.local/bin/codex")}


def in_chrome(who):
    """That assistant's Chrome add-on is in one of this Mac's Chrome profiles (its folder is there; nothing in it is
    read)."""
    import glob
    return bool(glob.glob(os.path.expanduser(f"~/Library/Application Support/Google/Chrome/*/Extensions/{EXT[who]}")))


def in_terminal(name, script):
    """Runs a short script in a Terminal window the friend can watch and answer in."""
    run = os.path.join(DIR, name)
    with open(run, "w") as f:
        f.write("#!/bin/zsh\n" + script)
    os.chmod(run, 0o700)
    subprocess.Popen(["open", "-a", "Terminal", run])



# Claude on its own, with no window: the free links list run in the background. Only its Chrome tools, no shell or
# files (--tools ""), no questions (dontAsk), none of this Mac's other settings or servers; its log is agent-run.log.
CLAUDE_BG = ["-p", "--chrome", "--strict-mcp-config", "--setting-sources", "local", "--tools", "",
             "--permission-mode", "dontAsk", "--allowedTools", "mcp__claude-in-chrome", "--permission-prompts", "none",
             "--no-session-persistence", "--output-format", "stream-json", "--verbose",
             "--name", "The Crate: free downloads"]
_OPTIONAL = {"--permission-prompts": 2, "--no-session-persistence": 1, "--name": 2}  # left out if this claude lacks one


def claude_bg_args(app, settings, task):
    """The command line for a background run, for the claude on this Mac."""
    try:
        have = subprocess.run([app, "--help"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        have = ""
    out, i = [], 0
    while i < len(CLAUDE_BG):
        a = CLAUDE_BG[i]
        n = _OPTIONAL.get(a, 0)
        if n and a not in have:
            i += n
            continue
        out.append(a)
        i += 1
    return [app] + out + ["--settings", settings, task]


def claude_signed_in(app, strict=False):
    """Whether this Mac's claude is signed in (it says so as JSON). Unreadable counts as yes unless strict, so a
    start isn't refused over an older claude that answers differently: the run's own log then says why."""
    try:
        r = subprocess.run([app, "auth", "status"], capture_output=True, text=True, timeout=20)
        return json.loads(r.stdout or "{}").get("loggedIn", not strict) is True
    except (OSError, subprocess.SubprocessError, ValueError):
        return not strict


_auth = {"at": 0.0, "ok": False}


def claude_ready():
    """claude_signed_in for the page, asked at most once a minute: the first time at once (start-up, behind the
    loading screen), then in the background, so the page's answer never waits on claude (a second or so)."""
    if time.time() - _auth["at"] > 60:
        def ask():
            app = agent_app("claude")
            _auth.update(at=time.time(), ok=bool(app) and claude_signed_in(app, strict=True))
        if not _auth["at"]:
            ask()
        elif not _auth.get("busy"):
            _auth.update(busy=True, at=time.time() - 50)  # (a refresh that fails is tried again 10 s on)

            def run():
                try:
                    ask()
                finally:
                    _auth["busy"] = False
            threading.Thread(target=run, daemon=True).start()
    return _auth["ok"]


def low(args):
    """A job of The Crate's own (a sync, a copy, the decks' update): at a lower CPU priority, so the page and its
    player stay quick while it runs. (Plain nice: taskpolicy -b would slow the disk too, and a copy with it.)"""
    return ["/usr/bin/nice", "-n", "10", *args]


def in_background(args, wait=0):
    """Starts the run in its own session (an app update never stops it), from Downloads, its output to
    agent-run.log. Returns its pid."""
    log = open(os.path.join(DIR, "agent-run.log"), "w")
    try:
        p = subprocess.Popen(["/bin/sh", "-c", f'sleep {int(wait)}; exec "$0" "$@"'] + args,
                             cwd=os.path.expanduser("~/Downloads"), stdin=subprocess.DEVNULL, stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=True)
    finally:
        log.close()
    return p.pid


def agent_ours(pid):
    """Whether pid is still the background run The Crate started (not a recycled number)."""
    try:
        pid = int(pid)
        os.kill(pid, 0)
    except (TypeError, ValueError, OSError):
        return False
    r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
    return "agent-settings.json" in r.stdout


def agent_end():
    """How the last background run ended, from its log: {'error': bool, 'text': its report}, or None."""
    try:
        with open(os.path.join(DIR, "agent-run.log"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for l in reversed(lines):
        try:
            j = json.loads(l)
        except ValueError:
            continue
        if isinstance(j, dict) and j.get("type") == "result":
            text = str(j.get("result") or "")
            err = bool(j.get("is_error")) or j.get("subtype", "success") != "success"
            return {"error": err, "text": (text or str(j.get("subtype", "")))[:4000]}
    tail = [l for l in lines if l.strip() and not l.startswith("{")]
    if tail:
        return {"error": True, "text": tail[-1][:300]}
    # it ended (killed, Mac asleep...) before its report: an interrupted run, never "done"
    return {"error": True, "text": "it ended before saying how it went"} if any(l.strip() for l in lines) else None


# What Claude or Codex is asked to do: the friend's own assistant, in their own signed-in Chrome. With the Options
# switch "gates" on (dj.py, the default) it follows, likes and reposts by clicking only and never asks; off, it asks
# them once what it may do in their name. It never pays or types a password, and only fetches audio.
AGENT_BRIEF = """{lead}Please get the free downloads waiting in my music app, The Crate, using my Chrome (I'm signed in there).

Open this page in Chrome (The Crate has just opened it there): {page}
It lists {n} songs whose artists give them away free, usually behind a gate (Hypeddit, ToneDen, Laylo...) that asks
for a follow, like, repost, comment or email first. The Crate picks up each file that lands in my Downloads folder.

{gates}

Then for each song on that page, top to bottom:
1. Click its Free Download link ON THAT PAGE: the click tells The Crate which song is coming, so no renaming is
   needed. (Don't type the link's address yourself.)
2. Do the gate steps {allowed} and download the best quality offered: WAV, FLAC or AIFF over MP3; MP3 only at
   320 kbps. When a gate step opens a new tab (SoundCloud, Spotify...), do that one click there, close that tab at
   once, go back to the gate page and carry on with its next step or its Download button.
3. Once the file has started downloading, close every tab that song opened (the gate page, SoundCloud, the
   download page): keep only the list page open, so a long list doesn't fill Chrome and slow the Mac. Then go back
   to the list page and wait a few seconds before the next song, so none of my accounts looks like a bot.
If a song isn't free after all (it costs money, it's for paying Patreon members only, or the link is dead), or you
skip it, don't buy anything: under that song on the list page open "Can't get it free?", pick what it is, write
the price or the reason in a few words (like "$1.50 or more on Bandcamp", "$5/month Patreon tier" or "needs a
comment"), and press Save. The Crate shows that beside the song (paid, members-only and dead links leave the list).
Reload the list page whenever you like: songs that have arrived drop off it. If a song you downloaded stays on the
list with a "Use this file" button, The Crate turned the file away (usually its length differs from SoundCloud's):
if it's the song you downloaded for that row, click the button. At the end, close every tab you opened.

{needs}

Never: pay or enter card details, type a password or a sign-in code (that's mine to do, as above), solve a "prove
you're human" check, download or open an app or installer (.dmg, .pkg, .exe, .app), or join a paid membership (skip
a Patreon post that's members only). Don't touch anything else in The Crate. If you can't reach my Chrome yet, it
may still be starting: wait 15 seconds and try again, up to 4 times, before you {cant}. Use my own Google Chrome,
not a built-in browser.

At the end, {end} in a short list what you got, and what you skipped and why.
"""

GATES_ON = """Gate steps: you may follow, like and repost in my name (on SoundCloud, Spotify, Instagram...).
Don't ask me first. Try those clicks first: most gates open with them alone. {comment}
Never sign up with an email or phone number, or connect an account. Skip a song whose gate can't be passed that
way (it wants an email...): mark it "Skipped" on the list page as below, with the reason in a few words ("needs
an email")."""
COMMENT_ON = """Only when a gate still won't open without a comment, post exactly this comment and nothing else: {text}
Never type anything else into a gate."""
COMMENT_OFF = """Never write a comment or type anything into a gate: a gate that wants a comment is one to skip
("needs a comment")."""

GATES_ASK = """Before you start, ask me ONCE which gate steps you may do in my name, so you don't have to ask again for each:
following or liking on SoundCloud (or Spotify, Instagram...), reposting, a comment (and what text), signing up with
my email (which one), connecting an account. Skip any song that needs something I didn't allow."""

NEEDS_PAGE = """Nobody is watching this chat, so never stop to ask me anything: keep going until every song is done,
skipped or waiting on me. If a song needs me (a sign-in, a code sent to my phone, a "prove you're human" check, or
a screen asking to connect or authorize an account that isn't connected yet), don't do that part: leave its tab
open, and under that song on the list page open "Can't get it free?", pick "Needs me", write what to do and where
in a few words (like "Sign in to Hypeddit in Chrome"), and press Save: The Crate shows me that line. Carry on with
the next song. Every few songs, look at those tabs again: once I've done my part, finish that song. When only those
are left, keep checking them now and then for up to 30 minutes, then end."""

NEEDS_TELL = """Keep going until every song is done or skipped: don't stop in the middle to wait for me. If a song needs me (a
sign-in, a code sent to my phone, a "prove you're human" check), leave its tab open, tell me in one line which tab
and what to do there, and carry on with the next song. Every few songs, look at those tabs again: once I've done my
part, finish that song. When only those are left, keep checking them now and then for up to 30 minutes before you
give me your final list."""


def free_rows(every=False):
    """The songs still to get that have the artist's own free link: (name, track link, free link). Not the ones
    found paid, for paying members only or gone (links.py), unless every."""
    ls = links.load(DIR)
    return [p[:3] for p in (l.split("\t") for l in read("to-buy.tsv").splitlines())
            if len(p) > 2 and re.match(r"https?://\S+$", p[2]) and (every or links.status(ls, p[1], p[2])["kind"] not in links.NOT_FREE)]


_checking = threading.Lock()


def check_links():
    """Reads what each free link needs (price, gone...) in the background, once a day per link."""
    if _checking.acquire(blocking=False):
        def run():
            try:
                links.refresh(DIR, [(t, f) for _, t, f in free_rows(every=True)])
            except Exception as e:
                print("link check:", e, file=sys.stderr)
            finally:
                _checking.release()
        threading.Thread(target=run, daemon=True).start()


def helper_name():
    try:
        return (json.loads(read(".agent-run.json") or "{}") or {}).get("who") or "helper"
    except ValueError:
        return "helper"


def helper_run():
    """While Claude or Codex works through the free links: who, how many it started with, how many are done, and the
    song it's on (its last click on its list page, in the last 10 minutes). A background run also says whether it's
    still going (live), the songs waiting on the person (need) and, once over, how it ended (end, for 30 minutes).
    None when it isn't working."""
    try:
        run = json.loads(read(".agent-run.json") or "null") or {}
        cur = json.loads(read(".agent-current.json") or "null") or {}
    except ValueError:
        return None
    now = time.time()
    if not run or run.get("job") == "scpl":
        return None
    bg = bool(run.get("bg"))
    if not bg and now - run.get("at", 0) > 3 * 3600:  # a background run counts while its process lives, however long
        return None
    if bg:
        live = not run.get("stopped") and agent_ours(run.get("pid"))
        try:
            ended = max(os.path.getmtime(os.path.join(DIR, "agent-run.log")), run.get("stopped", 0))
        except OSError:
            ended = run.get("stopped", 0)
        if not live and now - ended > 30 * 60:
            return None
    else:
        live = run.get("who") == "claude" and subprocess.run(["pgrep", "-fq", "agent-settings.json"]).returncode == 0
        if not (live or now - max(run.get("at", 0), cur.get("at", 0)) < 15 * 60):
            return None
    left = {p[1] for p in (l.split("\t") for l in read("to-buy.tsv").splitlines()) if len(p) > 1}
    left -= soulseek.got_links(DIR, SLSK)
    out = {"who": run.get("who", ""), "n": run.get("n", 0), "done": sum(t not in left for t in run.get("links", [])),
           "on": cur.get("link", "") if live and now - cur.get("at", 0) < 10 * 60 else ""}
    if bg:
        ls, mine = links.load(DIR), set(run.get("links", []))
        out.update(bg=True, live=live, stopped=bool(run.get("stopped")), end=None if live else agent_end(),
                   need=[{"name": name, "note": st["note"]} for name, t, f in free_rows()
                         if t in mine and (st := links.status(ls, t, f))["kind"] == "you"])
    return out


def agent_task(who="claude", gates=None, alone=False):
    """The brief and how many songs it lists. gates: follow, like and repost by clicking without asking (the Options
    switch when None). alone: Claude running in the background with no one to answer it (only with gates on), so
    whatever needs the person goes on the list page instead of into the chat."""
    n = len(free_rows())
    o = dj.options(DIR)
    gates = o["gates"] if gates is None else gates
    alone = alone and gates
    said = " ".join(o["commentText"].split())[:140]  # the Options line: one line, the page's own limit
    return AGENT_BRIEF.format(
        lead="@Chrome " if who == "codex" else "", page=f"http://localhost:{PORT}/free", n=n,
        gates=GATES_ON.format(comment=COMMENT_ON.format(text=json.dumps(said, ensure_ascii=False)) if o["comment"]
                              else COMMENT_OFF) if gates else GATES_ASK, allowed="(follow, like, repost)" if gates else "I allowed",
        needs=NEEDS_PAGE if alone else NEEDS_TELL, cant="stop" if alone else "tell me and stop",
        end="write" if alone else "tell me"), n


def free_page():
    """The list Claude or Codex works from: each song's Free Download link and nothing else of The Crate. A click
    here tells The Crate which song is coming (as in the app), so the downloaded file needs no renaming."""
    from html import escape
    rows = free_rows()
    why = {k: v for k, v in freedl.load_json(DIR, freedl.WHY).items()
           if isinstance(v, dict) and v.get("file") and os.path.exists(v["file"])}
    form = lambda t: (f'<details><summary>Can\'t get it free?</summary><form data-needs="{escape(t)}">'
                      '<select name="kind"><option value="paid">Paid</option><option value="members">Paying members only'
                      '</option><option value="gone">Link gone</option><option value="skipped">Skipped</option>'
                      '<option value="you">Needs me</option></select>'
                      '<input name="note" maxlength="140" placeholder="The price, or why (e.g. $5/month Patreon tier)">'
                      '<button>Save</button></form></details>')
    items = "".join(f'<li><span>{escape(n)}</span> <a href="{escape(f)}" target="_blank" rel="noopener" '
                    f'data-link="{escape(t)}">Free Download</a>'
                    + (f'<br><small>{escape(why[t]["text"])}</small> <button data-take="{escape(t)}">Use this file'
                       '</button>' if t in why else "") + form(t) + '</li>' for n, t, f in rows)
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Crate: free downloads</title>
<style>body{{font:16px/1.5 -apple-system,system-ui,sans-serif;background:#0c0c12;color:#f0eef8;max-width:760px;margin:32px auto;padding:0 16px}}
p{{color:#a4a2b6}} li{{margin:10px 0}} a{{color:#ff6b7d;font-weight:600;margin-left:8px}}
small{{color:#f0a868}} summary{{color:#a4a2b6;font-size:14px;cursor:pointer}}
form{{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0}} select,input{{font:inherit;font-size:14px;padding:3px 8px;border-radius:8px;border:1px solid #3a3a48;background:#16161e;color:#f0eef8}} input{{flex:1;min-width:220px}}
button{{font:inherit;font-size:14px;margin-left:8px;padding:2px 10px;border-radius:8px;border:1px solid #ff6b7d;background:none;color:#ff6b7d;cursor:pointer}}</style>
<h1>Free downloads: {len(rows)} left</h1>
<p>Click each song's Free Download link here, one at a time: the click tells The Crate which song is coming.
Songs that have arrived drop off this list when the page is reloaded.</p>
<ol>{items}</ol>
<script>const post = (u, b) => fetch(u, {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify(b) }});
for (const a of document.querySelectorAll('a[data-link]')) a.addEventListener('click', () => post('/api/watch', {{ link: a.dataset.link, from: 'helper' }}));
for (const f of document.querySelectorAll('form[data-needs]')) f.addEventListener('submit', async e => {{
  e.preventDefault(); const r = await post('/api/needs', {{ link: f.dataset.needs, kind: f.kind.value, note: f.note.value, from: 'helper' }});
  if (r.ok) location.reload(); else alert((await r.json()).error); }});
for (const b of document.querySelectorAll('button[data-take]')) b.addEventListener('click', async () => {{
  b.disabled = true; const r = await post('/api/take', {{ link: b.dataset.take }});
  if (r.ok) location.reload(); else {{ b.disabled = false; alert((await r.json()).error); }} }});</script>
"""


def read(name, default=""):
    try:
        with open(os.path.join(DIR, name)) as f:
            return f.read().strip()
    except OSError:
        return default


def tour_facts():
    """What tour.py needs to tell a new install from a working one: a playlist is set up, the DJ library was used."""
    return bool(saved()), any(os.path.exists(os.path.join(DIR, n)) for n in ("dj-analysis.json", "dj-written.json"))


def tour_state():
    return tour.state(DIR, *tour_facts())


# Starter mode (starter.py): a new install's three questions and its one Set it up button

_starter = {"t": None, "lock": threading.RLock()}  # the Set it up running now (one at a time: its start holds lock)


def starter_old():
    """This install already works (it never sees Starter mode): a playlist, the Library Manager used, a USB or a DJ
    app picked, a sync made, or songs in the music folder."""
    return any(tour_facts()) or bool(read("usb.txt")) or dj._saved(DIR).get("mainApp") in dj.MAIN_APPS \
        or os.path.exists(os.path.join(DIR, safesync.HISTORY)) or starter.has_songs(OUT, OUT)


def starter_rec():
    return starter.state(DIR, starter_old)


def starter_alive():
    return bool(_starter["t"] and _starter["t"].is_alive())


def starter_busy():
    """Something still writes to the decks or the USB (the sync Set it up started, from its press to its last copy).
    After its DJ tools set up, their send counts from its start until it shows (at most STARTER_GRACE)."""
    shows = keep_work()[0] or usb_copy() or _dj["timer"] or ejectall.busy(DIR)
    if shows:
        _tools["sent"] = 0.0
    return bool(shows or _tools["t"] and _tools["t"].is_alive()  # (the DJ tools its Try again sets up first)
                or time.time() - _tools.get("sent", 0.0) < STARTER_GRACE)


def starter_rows(rec):
    """The syncs since Set it up began, oldest first, not undone: its own, and any after it."""
    at = float(rec.get("startAt") or 0) - 2
    return [r for r in safesync.history(DIR) if not r.get("undone") and float(r.get("at") or 0) >= at]


def starter_own(made, rows):
    """The ids of Set it up's own syncs: those its send made (a Try again's too), noted once it was done; before
    that, every one since it began (the hold lets no other sync run)."""
    ids = made.get("syncs") or ([made["sync"]] if made.get("sync") else None)
    return set(ids) if ids is not None else {r["id"] for r in rows}


STARTER_GRACE = 60  # (s: a DJ app it had to leave alone just closed: the run that follows it sends its part)


def starter_sent(rec):
    """Sending, its sync over: (rec, wait). Done once a deck run went through after Go (starter.ran: no problem
    said, no USB skipped, no DJ app left alone), or Sync history has it or there was nothing to send when no run
    said either. A run that didn't go through brings back the sheet's step with the plain problem (Try again sends
    again; the USB's OK, Go ahead), and so does Set it up's USB still waiting for your OK. While a DJ app it had to
    leave alone is open, it says so (wait), and the run when that app closes sends its part."""
    sent, now, made = float(rec.get("sentAt") or 0), time.time(), rec.get("made") or {}
    if starter_asking(rec):  # (its USB has things on it: usb.sh stopped for your OK before it copied a song)
        return starter.update(DIR, stage="check", error="Your USB needs your OK", fix="ok"), []
    last, rows = starter.last_run(DIR), starter_rows(rec)
    ok, bad = float(last.get("ok") or 0), float(last.get("bad") or 0)
    if ok < bad and sent <= bad:  # (the latest run since Go said what didn't go through)
        left = set(last.get("open") or ())
        wait = sorted((apps_left() | left) & apps_open())
        if wait:
            return rec, wait
        why = last.get("why") or ""
        if left:  # (an app that was open: closed now, the run when it closes comes within the grace)
            shut = float(rec.get("shutAt") or 0)
            if shut < bad:
                rec, shut = starter.update(DIR, shutAt=now), now
            if now - shut < STARTER_GRACE:
                return rec, []
            why = why or f"{' and '.join(sorted(left))} didn't get the songs"
        return starter.update(DIR, stage="check", error=why, fix=last.get("fix") or ""), []
    if ok < sent:  # (no run said how it went: an older one's, or one that never came round)
        wait = sorted(apps_left() & apps_open())
        if wait:
            return rec, wait
        if not rows and made.get("copied"):
            return starter.update(DIR, stage="check", error="Your decks didn't get the songs", fix=""), []
    if rows:
        starter.note(DIR, sync=rows[0]["id"], syncs=[r["id"] for r in rows])
    return starter.update(DIR, stage="done", doneAt=now, error="", fix=""), []


def starter_usb(rec):
    """Set it up's own USB when it's plugged in (usb_asking's shape: id, name, state), or None: Main, the one it
    picked, by its id; with no Main known by its id yet, the page's own question when it's about that USB (its name).
    Never another stick's, even one of the same name while Main is known and out."""
    try:
        main = usbroles.main_in(DIR)
        if main:
            return {"id": usbroles.which(DIR, main)[0], "name": os.path.basename(main), "state": usb_ask.state(DIR, main)}
        if usbroles.main_id(usbroles.load(DIR)):  # (Main known by its id, not plugged in)
            return None
    except (OSError, ValueError):
        return None
    ask, names = usb_asking(), {(rec.get("made") or {}).get("usb"), read("usb.txt")} - {"", None}
    return ask if ask and ask.get("name") in names else None


def starter_asking(rec):
    """The OK Set it up's own USB waits for (starter_usb), or None: when it has things on it and isn't allowed yet
    (usb_ask "ask", or "no" after Not now)."""
    own = starter_usb(rec)
    return own if own and own.get("state") in ("ask", "no") else None


def starter_ok_for(rec, uid):
    """True when this Go ahead (a stick's id; none: the one the page asks about) answers the OK Set it up's own send
    waits for: at check with fix ok, for its own USB only. Another stick's yes stays held, so it sends nothing."""
    if rec.get("stage") != "check" or rec.get("fix") != "ok":
        return False
    own = starter_asking(rec)
    return bool(own and own.get("id")) and (uid or asked()[0] or (usb_asking() or {}).get("id")) == own["id"]


def starter_view():
    """GET /api/starter: where Set it up is, and while asking, the answers to pick from (each picked for you).
    Sending ends when its sync has (starter_sent): done, or back to the sheet's step with what didn't go through.
    A stage whose work stopped (the app restarted, or it failed) shows the button that ends it: Try again
    (copying: ask, what it copied kept) or Finish undo (undoing: stuck)."""
    rec = starter_rec()
    stage, wait = rec.get("stage"), []
    if stage == "copying" and not starter_alive():  # (what it copied stays Undo's: made.copied)
        rec = starter.update(DIR, stage="ask", step="", error="Setting up stopped partway")
        stage = "ask"
    if stage == "sending" and time.time() - float(rec.get("sentAt") or 0) > 3 and not starter_busy():
        rec, wait = starter_sent(rec)
        stage = rec["stage"]
    out = {k: rec.get(k) for k in ("stage", "more", "hide", "error", "n", "step")}
    out["held"] = starter.held(DIR)  # (its card shows, with the button that ends it, even after More)
    if stage == "undoing" and not starter_alive():
        out.update(stuck=True, error=rec.get("error") or "Undo stopped partway")
    out["undone"] = stage == "ask" and time.time() - float(rec.get("undoneAt") or 0) < 60  # (Undo's done line)
    if wait:
        out["wait"] = wait
    if stage == "copying":
        out["progress"] = progress(starter.PROGRESS)
    if stage in ("copying", "sending"):
        out["keep"] = keep_now()  # (the Library Manager has no line of its own for it)
    made = rec.get("made") or {}
    rows = starter_rows(rec) if stage == "done" else []
    out["undo"] = stage == "done" and bool(made) and not rec.get("kept") and \
        all(r["id"] in starter_own(made, rows) for r in rows)
    if stage == "check" and rec.get("fix") == "ok":  # (its own USB waits for its OK: Go ahead answers it here)
        own = starter_usb(rec)  # (never another stick's question: its Go ahead would send that one)
        if own and own.get("state") in ("ask", "no"):  # (no: Not now was said before, so it's Allow)
            out.update(fix="ok", okId=own.get("id"), okLabel="Go ahead" if own["state"] == "ask" else "Allow")
        else:
            out["error"] = "Your USB wasn't updated" if own else "Plug your USB back in"
    if stage == "check" and out.get("error") in (TOOLS_SAY, TOOLS_FAILED):  # (its button sets them up, then sends)
        out["goLabel"] = DOES["tools"]
    if stage in ("ask", "copying", "check"):
        found = starter.found()
        pick = rec.get("app") or (found[0] if found else dj.main_app(dj._saved(DIR)))
        music = rec.get("music") or starter.music_default(OUT)
        out.update(apps=[{"id": k, "name": n, "found": k in found} for k, n in starter.APPS], app=pick,
                   usbs=volumes(), usb=read("usb.txt"), music=music, musicName=music.replace(os.path.expanduser("~"), "~", 1))
    return out


def starter_restarted():
    """The app starting: Set it up's songs coming in when it stopped now ask Try again (its card, before any page
    opens), so no sync waits on a copy that isn't running. An install without Set it up gets no starter.json."""
    try:
        if (starter.load(DIR) or {}).get("stage") == "copying":
            starter.update(DIR, stage="ask", step="", error="Setting up stopped partway")
    except OSError as e:
        dj.log(DIR, f"STARTER PROBLEM: {e!r}"[:300])


STARTER_HOLDS = ("/api/copy", "/api/eject-all", "/api/usb", "/api/usb/ok", "/api/my-playlists",
                 "/api/tags")  # (and every /api/dj/ and /m/api/ press but these, so a new one waits too:)
STARTER_FREE = ("/api/dj/sync-plan", "/api/dj/sync-answer", "/api/dj/sync-cancel", "/api/dj/rekordbox-later",
                "/api/dj/show", "/api/dj/cloud", "/api/dj/owncloud", "/api/dj/recognise", "/api/dj/redo-count",
                "/m/api/review", "/m/api/sc", "/m/api/sc/clear")  # (What will change; nothing for the decks or USB)
NOT_DECKS = frozenset(("gates", "comment", "commentText", "commentAsked", "helper", "share", "shareSeen", "mainApp",
                       *safesync.ASK.values()))  # (Options that never reach the decks: the free run's, the sheet's asks)


def starter_go_no():
    """Why Go on What will change waits for Set it up, or "": it goes at check (its own songs), and with no hold."""
    held, stage = starter.held(DIR), (starter.load(DIR) or {}).get("stage")
    if held == "busy":
        return "Your songs are still coming in" if stage == "copying" else \
            "Undo is still running" if starter_alive() else "Press Finish undo"
    if held and stage != "check":  # (one that stopped partway: Try again, Keep the songs or Undo)
        return "Finish Set it up first"
    return ""


def starter_holds(path, body):
    """A press that writes to your decks or USB (or only waits for the next sync) while Set it up holds the syncs:
    refused in plain words, with the stage so the page's one button opens it (the sheet at check, else the card).
    Every /api/dj/ and /m/api/ press is, but STARTER_FREE's. Go on What will change passes (starter_go_no), and the
    USB's Go ahead when Set it up's own send waits for it. None when it may go: always for an install with no
    starter.json (load never makes one)."""
    body = body if isinstance(body, dict) else {}
    go = path == "/api/dj/sync-answer" and body.get("go") or path == "/m/api/safe" and body.get("op") == "go"
    if go:  # (the sheet's Go, the phone's too: safe_answer)
        no = starter_go_no()
        no = no and "Finish Set it up on your Mac first" if path.startswith("/m/api/") else no
        return no and {"error": no, "starter": (starter.load(DIR) or {}).get("stage")} or None
    nothing = (path in ("/api/usb/ok", "/api/dj/usb-ok") and not body.get("yes")  # (Not now: nothing written)
               or path == "/api/dj/options" and set(body) <= NOT_DECKS  # (options that never reach the decks)
               or path == "/m/api/safe" and body.get("op") == "cancel")
    if nothing or path in STARTER_FREE or path not in STARTER_HOLDS and not path.startswith(("/api/dj/", "/m/api/")):
        return None
    if not starter.held(DIR):
        return None
    rec = starter.load(DIR) or {}
    if path in ("/api/usb/ok", "/api/dj/usb-ok") and starter_ok_for(rec, body.get("id")):
        return None  # (its own send waited for its own USB's OK: usb_answer sends it on)
    phone = path.startswith("/m/api/")
    return {"error": "Finish Set it up on your Mac first" if phone else "Finish Set it up first",
            "starter": rec.get("stage")}


def pick_folder(start):
    """The Mac's own folder picker, opened at start: the folder chosen, or "" when closed (and never in a test)."""
    if "unittest" in sys.modules:
        return ""
    script = ('POSIX path of (choose folder with prompt "Where is your music?" default location (POSIX file %s))'
              % json.dumps(start if os.path.isdir(start) else os.path.expanduser("~/Music")))
    try:
        r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip().rstrip("/") if r.returncode == 0 else ""


def starter_post(body):
    """POST /api/starter: {more}, {pick}, {go: {app, usb, music}}, {undo}, {keep}, {close}. Returns (code, reply).
    While Set it up holds the syncs, More and the X never lift the hold by themselves (never on a timer either):
    the page asks first, Keep the songs ({keep}: they go to your decks and USB with the next sync) or Undo."""
    rec = starter_rec()
    stage, h = rec.get("stage"), starter.held(DIR)
    more = {"more": True} if body.get("more") else {}
    if body.get("keep"):  # (Set it up ends here: its card goes, the extras stay behind More, syncs go as usual)
        with _starter["lock"]:  # (Keep or Undo, one wins: the other is told where it is now)
            rec = starter_rec()  # (read again under the lock: an Undo that went first shows here)
            h = starter.hold_of(rec)
            if rec.get("stage") == "undoing" or not h and rec.get("undoneAt") and not rec.get("made"):
                return 409, {**starter_view(), "error": "Undo is running" if rec.get("stage") == "undoing" else
                             "It's undone already"}
            if h != "sheet":
                return 400, {"error": "Wait for it to finish" if h else "Nothing to keep"}
            starter.update(DIR, stage="done", hide=True, kept=True, error="", step="", fix="", doneAt=time.time(),
                           **more)
        return 200, starter_view()
    if body.get("undo"):
        code, reply = starter_undo(rec)
        if code == 200 and more:
            starter.update(DIR, more=True)
            reply = starter_view()
        return code, reply
    if "more" in body:
        if body["more"] and h:  # (the card would go with its songs still held: Keep the songs or Undo first)
            return 409, {"error": "Finish Set it up first", "starter": stage}
        return 200, starter.update(DIR, more=bool(body["more"]))
    if body.get("close"):
        if h == "busy" or stage == "sending":
            stuck = stage == "undoing" and not starter_alive()
            return 400, {"error": "Press Finish undo" if stuck else "Wait for it to finish"}
        if h:  # (check, or one that stopped partway: its songs wait for your answer)
            return 409, {"error": "Keep the songs or Undo", "starter": stage}
        if stage == "ask":  # (not now: every option shows, as for an install that already works)
            starter.update(DIR, stage="off", more=True)
        else:  # (set up: the card goes, the extras stay behind More)
            starter.update(DIR, hide=True)
        return 200, starter_view()
    if body.get("pick"):
        got = pick_folder(str(body.get("from") or "") or starter.music_default(OUT))
        if got and os.path.isdir(got):
            starter.update(DIR, music=got)
        return 200, starter_view()
    go = body.get("go")
    if not isinstance(go, dict):
        return 400, {"error": "bad request"}
    app, usb, music = str(go.get("app") or ""), str(go.get("usb") or ""), os.path.expanduser(str(go.get("music") or ""))
    if app not in starter.NAMES:
        return 400, {"error": "Pick your DJ app"}
    if usb and usb not in volumes():
        return 400, {"error": "That USB isn't plugged in any more"}
    if not os.path.isabs(music) or not os.path.isdir(music):
        return 400, {"error": "That music folder isn't there"}
    vol = os.path.realpath(os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)) if usb else ""
    if vol and (os.path.realpath(music) + os.sep).startswith(vol + os.sep):
        return 400, {"error": "Pick a music folder that isn't on that USB"}
    if not starter.has_songs(music, OUT):  # (stops at its first song)
        return 400, {"error": "No songs in that folder"}
    with _starter["lock"]:  # (a second Set it up, another tab's, meanwhile: told this one is on)
        rec = starter_rec()
        if rec.get("stage") != "ask" or starter_alive():
            busy = rec.get("stage") not in ("done", "off")
            return 409, {**({"stage": rec.get("stage")} if busy else {}),
                         "error": "Already setting up" if busy else "It's already set up"}
        old = rec.get("made") or {}  # (one that stopped partway: what it did stays Undo's, where unchanged since)
        was, usb_was = dj._saved(DIR).get("mainApp"), read("usb.txt")
        made = {"app": app, "appWas": was, "usb": usb, "usbWas": usb_was, "copied": list(old.get("copied") or [])}
        if old.get("appSet") and was == old.get("app"):
            made.update(appWas=old.get("appWas"), appSet=True)
        if old.get("usbSet") and usb_was == old.get("usb"):
            made.update(usbWas=old.get("usbWas"), usbSet=True, usb=usb or old.get("usb"))
        starter.update(DIR, stage="copying", step="copy", error="", app=app, music=music, made=made, n=None, hide=False,
                       undoneAt=None, startAt=old and float(rec.get("startAt") or 0) or time.time())
        _starter["t"] = threading.Thread(target=starter_copy, args=(app, usb, music), daemon=True)
        _starter["t"].start()
    return 200, starter_view()


def choose_usb(name, start=True):
    """The USB picked (the USB field, Set it up): your main one, known by the stick itself from now on (usbroles.py);
    "" for none. start: its copy starts now."""
    with open(os.path.join(DIR, "usb.txt"), "w") as f:
        f.write(name + "\n")
    try:
        usbroles.set_role(DIR, os.path.join(os.environ.get("VOLUMES") or "/Volumes", name), "main") if name \
            else usbroles.no_main(DIR)
    except (OSError, ValueError) as e:
        dj.log(DIR, f"USB PROBLEM: couldn't note your main USB ({e!r})"[:300])
    usb_roles(fresh=True)
    if name and start:
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True)


def starter_app_back():
    """The Main app Set it up picked taken out of Options again."""
    opts = dj._saved(DIR)
    opts.pop("mainApp", None)
    with open(os.path.join(DIR, dj.OPTS + ".tmp"), "w") as f:
        json.dump(opts, f, indent=1)
    os.replace(os.path.join(DIR, dj.OPTS + ".tmp"), os.path.join(DIR, dj.OPTS))


def starter_copy(app, usb, music):
    """Set it up, in the background: the folder looked through, the DJ app made Options' Main app (never over one you
    picked) and the USB chosen (its copy waits), the songs copied in, then the safety check on them; then the
    Library Manager's "What will change" sheet (stage check) before anything reaches your decks or USB. What a Set it
    up that stopped partway copied in stays Undo's (made.copied)."""
    try:
        made = (starter.load(DIR) or {}).get("made") or {}
        saved = dj._saved(DIR).get("mainApp")
        if app in dj.MAIN_APPS and (saved not in dj.MAIN_APPS or made.get("appSet")):
            err = dj.set_options(DIR, {"mainApp": app}) if saved != app else ""
            if err:
                starter.update(DIR, stage="ask", step="", error=err)
                return
            starter.note(DIR, appSet=True)
        elif made.get("appSet"):  # (picked again as an app that isn't a Main app choice: Options as before)
            starter_app_back()
            starter.note(DIR, appSet=False)
        if usb and usb != read("usb.txt"):
            choose_usb(usb, start=False)  # (its copy waits for the sync: the songs aren't in yet)
            starter.note(DIR, usbSet=True)
        n = starter.bring(DIR, music, OUT, kept=made.get("copied"))
        starter.update(DIR, step="safe", n=n)
        if n["copied"]:
            with open(os.path.join(DIR, "safety.log"), "a") as err:
                subprocess.run([sys.executable, os.path.join(DIR, "safety.py"), "check", DIR, OUT],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, timeout=7200)
        full = n.get("full") and f"Your Mac is full: {n['full']:,} songs didn't fit" or ""
        starter.update(DIR, stage="check", step="", error=full)
    except Exception as e:  # (said on the page, and in dj.log)
        dj.log(DIR, f"STARTER PROBLEM: setting up stopped ({e!r})"[:300])
        starter.update(DIR, stage="ask", step="", error="Setting up stopped partway")


def starter_undo(rec):
    """Undo: the first sync taken back (Sync history's own Undo: it refuses while a DJ app is open), then the songs
    it copied in go to the Trash, and the DJ app and USB go back to what they were, where you haven't changed them
    since. From done, or before anything was sent (check, or one that stopped partway). Finish undo: one that
    stopped partway (the app restarted, or it failed) goes on from where it got to; each step can run twice. Never
    while a sync after it is still in Sync history (it may have put those songs on your decks or USB too), or one
    runs. The songs already on the USB stay there (a USB is never erased)."""
    newer = "Newer syncs came after it: undo them in Sync history"
    with _starter["lock"]:  # (one at a time: a second press, another tab's, meanwhile is told; Keep too)
        rec = starter_rec()  # (as it is now: Keep may have just won)
        made, stage = rec.get("made") or {}, rec.get("stage")
        if starter_alive():
            return 409, {"error": "Undo is still running" if stage == "undoing" else "Wait for it to finish"}
        if stage == "done" and rec.get("kept"):  # (Keep the songs won: they stay)
            return 409, {**starter_view(), "error": "You kept the songs"}
        if not made or stage not in ("done", "check", "undoing") and not (stage == "ask" and made.get("copied")):
            return 400, {"error": "Nothing to undo"}
        rows = starter_rows(rec)
        own = starter_own(made, rows)
        if any(r["id"] not in own for r in rows):
            return 400, {"error": newer}
        if starter_busy():
            return 400, {"error": "Wait for the sync to finish"}
        if rows:  # (its syncs not undone yet, the newest first: Finish undo asks Sync history again)
            err = safe_undo({"id": rows[-1]["id"]})
            if err:
                if stage == "undoing":
                    starter.update(DIR, error=err)
                return 400, {"error": err}
        starter.note(DIR, syncs=sorted(own))  # (what is its own stays so after a restart: Finish undo)
        starter.update(DIR, stage="undoing", error="")

        def back():
            try:
                tried, undid = {rows[-1]["id"]} if rows else set(), bool(rows)
                while True:  # (a Try again's sync too: each of its own, the newest first)
                    t = _safe["undo"]
                    if undid and t:
                        t.join()
                    said = (safesync.load(DIR).get("undoing") or {}).get("said") if undid else ""
                    left = starter_rows(rec)
                    if said or any(r["id"] not in own for r in left):  # (it stopped, or a sync ran meanwhile:
                        starter.update(DIR, stage="done", error=said or newer)  # your songs stay)
                        return
                    if not left:
                        break
                    if left[-1]["id"] in tried:
                        raise RuntimeError("a sync stayed after its undo")
                    tried.add(left[-1]["id"])
                    err = safe_undo({"id": left[-1]["id"]})
                    if err:
                        starter.update(DIR, error=err)
                        return
                    undid = True
                starter.take_back(OUT, made.get("copied"))  # (a song already gone is skipped)
                if made.get("appSet") and dj._saved(DIR).get("mainApp") == made.get("app"):
                    starter_app_back()
                if made.get("usbSet") and read("usb.txt") == made.get("usb"):
                    choose_usb(made.get("usbWas") or "", start=False)
                starter.update(DIR, stage="ask", made=None, n=None, error="", undoneAt=time.time(), startAt=None,
                               kept=None)
            except Exception as e:  # (it stays held: Finish undo on the card goes on from here)
                dj.log(DIR, f"STARTER PROBLEM: undo stopped ({e!r})"[:300])
                starter.update(DIR, error="Undo stopped partway")
        _starter["t"] = threading.Thread(target=back, daemon=True)
        _starter["t"].start()
    return 200, starter_view()


def volumes():
    try:
        return sorted(v for v in os.listdir("/Volumes") if v not in ("Macintosh HD", "Recovery") and not v.startswith("."))
    except OSError:
        return []


BROWSER_APPS = {"com.google.chrome": "chrome", "com.apple.safari": "safari", "com.brave.browser": "brave",
                "com.microsoft.edgemac": "edge", "org.mozilla.firefox": "firefox"}


def default_browser():
    """The Mac's own default web browser (System Settings > Desktop & Dock), when it's one the sync can borrow a
    sign-in from; Safari when none was ever picked. A copy set up before this (it has a playlist) stays on Chrome."""
    if read("playlist.txt"):
        return "chrome"
    try:
        with open(os.path.expanduser(
                "~/Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"), "rb") as f:
            handlers = plistlib.load(f).get("LSHandlers", [])
    except (OSError, ValueError, plistlib.InvalidFileException):
        handlers = []
    for h in handlers:
        if h.get("LSHandlerURLScheme") in ("https", "http"):
            return BROWSER_APPS.get(str(h.get("LSHandlerRoleAll", "")).lower(), "safari")
    return "safari"


def browser():
    """The browser whose SoundCloud sign-in the sync borrows: the Mac's default until one is picked on the page;
    "none" = no sign-in. The first guess is saved, since sync.sh reads the same file."""
    b = read("browser.txt", None)
    if b is None:
        b = default_browser()
        try:
            with open(os.path.join(DIR, "browser.txt"), "w") as f:
                f.write(b + "\n")
        except OSError:
            pass
    return b or "none"


# Where each browser keeps its sign-ins. macOS lets the sync read them only after Crate Helper gets Full Disk Access.
COOKIE_DIRS = {
    "chrome": "~/Library/Application Support/Google/Chrome",
    "safari": "~/Library/Containers/com.apple.Safari/Data/Library/Cookies",
    "brave": "~/Library/Application Support/BraveSoftware/Brave-Browser",
    "edge": "~/Library/Application Support/Microsoft Edge",
    "firefox": "~/Library/Application Support/Firefox",
}


def sign_in_status(b):
    """ok: the sync can read that browser's sign-in. blocked: macOS needs Full Disk Access for Crate Helper.
    missing: that browser isn't on this Mac. off: no sign-in chosen."""
    if b not in COOKIE_DIRS:
        return "off"
    d = os.path.expanduser(COOKIE_DIRS[b])
    if b == "safari" and os.path.exists(os.path.expanduser("~/Library/Cookies/Cookies.binarycookies")):
        d = os.path.expanduser("~/Library/Cookies")  # where yt-dlp looks first (sync.sh does the same)
    try:
        os.listdir(d)
        return "ok"
    except PermissionError:
        return "blocked"
    except OSError:
        return "missing"


SLSK_SERVICE = "soundcloud-sync-soulseek"  # the Keychain item soulseek.sh reads
SOCKSEEK = os.path.expanduser("~/.local/bin/sockseek")


_downloaders = threading.Lock()  # (one at a time: tools())


def tools(which=("ytdlp.sh", "sockseek.sh")):
    """The downloaders, if this Mac has none yet: yt-dlp for SoundCloud, sockseek for Soulseek (each pinned and
    checksum checked, into ~/.local; a no-op once there). The Mac app has no installer, so its page runs this when it
    starts, and the Soulseek sign-in or SoundCloud connect runs it again if one is still missing. CRATE_NO_TOOLS
    (tests) leaves them off."""
    if os.environ.get("CRATE_NO_TOOLS"):
        return
    with _downloaders, open(os.path.join(DIR, "update.log"), "a") as log:
        for t in which:
            try:
                subprocess.run(["/bin/zsh", os.path.join(DIR, t)], stdout=log, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, timeout=600)
            except (OSError, subprocess.TimeoutExpired) as e:
                log.write(f"{time.strftime('%F %R')}  {t} PROBLEM: {e!r}\n")


_slsk_try = {"at": 0.0}  # the last sign-in check (its own: _login further down is SoundCloud's)


def soulseek_login(user, pw):
    """Checks a Soulseek name and password with one test search, then saves them in the Keychain.
    Soulseek makes the account the first time a new name signs in. '' when saved, else the reason in plain words.
    One try every 20 seconds at most (a server asked again and again turns you away), and sharing pauses for it:
    Soulseek allows one sign-in per name at a time."""
    if time.time() - _slsk_try["at"] < 20:
        return "Wait a few seconds, then try again."
    if not user or not pw:
        return "Type a Soulseek name and a password."
    if len(user) > 30 or len(pw) > 64 or not slskshare.usable(user, pw):
        return "Use a name up to 30 characters and a password up to 64, without quotes or backslashes."
    if not os.access(SOCKSEEK, os.X_OK):
        tools(("sockseek.sh",))  # a fresh Mac: get it now (about 30 MB), then go on
    if not os.access(SOCKSEEK, os.X_OK):
        return "The Soulseek downloader couldn't be installed yet. Check the internet, then try again."
    # One sign-in per name: never while soulseek.sh (a sync's search) or soulseek-login.sh is signed in. BUSY is this
    # check's own meanwhile, so neither starts during it.
    if not _slsk_one.acquire(blocking=False):  # (another tab's check: the note below is this process's for both)
        return "Soulseek is already checking a sign-in. Try again once it's done."
    try:
        return _soulseek_login(user, pw)
    finally:
        _slsk_one.release()


_slsk_one = threading.Lock()


def _soulseek_login(user, pw):
    if not slskshare.claim(DIR, os.getpid()):
        return "Soulseek is searching right now. Try again once it's done."
    wait = slskshare.search_wait(DIR)
    if wait:
        slskshare.unclaim(DIR, os.getpid())
        return f"Soulseek needs a short break between searches. Try again in {max(1, round(wait / 60))} min."
    _slsk_try["at"] = time.time()
    SHARE.hold()
    saved = False
    try:
        problem = _slsk_check(user, pw)
        if problem:
            return problem
        while subprocess.run(["security", "delete-generic-password", "-s", SLSK_SERVICE],
                             capture_output=True).returncode == 0:
            pass
        # `security -i` reads the command from stdin, so the password never shows in a process list.
        r = subprocess.run(["security", "-i"], input=f'add-generic-password -U -s {SLSK_SERVICE} -a "{user}" '
                           f'-T /usr/bin/security -w "{pw}"\n', capture_output=True, text=True)
        if r.returncode or r.stderr.strip():
            return "The Mac's Keychain wouldn't save it. Try again."
        _slsk["at"] = 0.0
        slskshare.note(DIR, {"login": "ok"}, "signin")  # a sign-in Soulseek took: an earlier refusal no longer counts
        saved = True
        return ""
    finally:
        slskshare.unclaim(DIR, os.getpid())
        SHARE.release(changed=saved)


def _slsk_check(user, pw):
    """The test search. The sign-in goes to sockseek in a settings file only this Mac's user can read (removed
    after), never on its command line, where any program could see it."""
    fd, conf = tempfile.mkstemp(prefix=".slsk-check-", suffix=".conf", dir=DIR)  # (made readable by this user only)
    # The searches' spacing counts from the test search itself: noted as it starts (should this stop midway), again
    # once it ends (signing in can take a minute), and put back as it was when it never searched (sign-in failed).
    was = slskshare.last_search(DIR)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(f"username = {user}\npassword = {pw}\n")
        slskshare.searched(DIR)
        r = subprocess.run([SOCKSEEK, "Daft Punk - Around the World", "-s", "--print", "results", "--config", conf,
                            "--no-progress"], capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
        out = r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        slskshare.searched(DIR)
        return "Soulseek didn't answer in time. Check the internet and try again."
    finally:
        try:
            os.remove(conf)
        except OSError:
            pass
    ran = slskshare.search_ran(out)  # (a search made: its spacing stays, whatever the sign-in lines say)
    out = slskshare.auth_text(out)  # (the results' file names can say anything)
    server = slskshare.SERVER_SIDE.search(out)  # (the server turning sign-ins away for now: not the password)
    login_failed = re.search(r"login failed", out, re.I)
    if any(re.search(r"invalid ?pass|rejected login|logged out|unauthor", line, re.I)
           and not slskshare.SERVER_SIDE.search(line) for line in out.splitlines()):
        slskshare.searched(DIR) if ran else slskshare.searched(DIR, was)  # (put back unless a search was made)
        return "Soulseek said no: that name is taken with a different password. Try another name."
    offline = slskshare.OFFLINE.search(out)  # (no internet, the server out of reach: never signed in)
    if (server or login_failed or offline) and not ran:
        slskshare.searched(DIR, was)  # (the sign-in itself failed: no search made)
    else:
        slskshare.searched(DIR)  # (one search, just now: the next sync's waits its turn after it)
    if server or offline or login_failed:
        if server:
            return "Soulseek's server isn't taking sign-ins right now. Try again later."
        if offline or not slskshare.reachable():
            return "Couldn't reach Soulseek. Check the internet, then try again."
        # no answer to the sign-in, the server reachable: a blocked name
        return "Soulseek didn't answer that sign-in. Try again in a minute, or try another name."
    if re.search(r"error|exception", out, re.I):
        return "Couldn't reach Soulseek right now. Try again in a minute."
    return ""


def share_on():
    """Sharing your music on Soulseek: on unless turned off (Options, "share"), and only in an edition with
    Soulseek."""
    return bool(EDITION["downloads"]) and dj.options(DIR).get("share", True)


# Whether The Crate is open: its menu-bar app runs, or a page said so lately (POST /api/alive, from alive.js).
# app.py itself runs all the time (launchd), so it never counts on its own.
OPEN = slskshare.Open(os.environ.get("CRATE_APP"))


def share_now():
    """Share right now: turned on, its one-time notice seen (friends who got sharing in an update see it before
    anything is shared), and The Crate open."""
    return share_on() and bool(dj.options(DIR).get("shareSeen")) and OPEN()


# slskd while The Crate is open (slskshare.py); started in main(). soulseek-share.sh gets it when it's missing.
SHARE = slskshare.Sharer(DIR, SLSK, share_now, install=lambda: tools(("soulseek-share.sh",)), on=share_on)


def sync_phase():
    """'' when no sync runs, else what it's doing: reading SoundCloud first, then Soulseek (its log is newer than
    the sync's flag)."""
    if not sync_running():
        return ""
    try:
        started = os.path.getmtime(os.path.join(DIR, ".running"))
        return "soulseek" if os.path.getmtime(os.path.join(DIR, "soulseek-pass.log")) >= started else "soundcloud"
    except OSError:
        return "soundcloud"


SYNC_PLIST = os.path.expanduser("~/Library/LaunchAgents/com.thecrate.sync.plist")
_sched = {"applied": ""}  # the auto-sync time last confirmed in the daily job's schedule


def sync_time():
    """The daily auto-sync time, "HH:MM" (24-hour), picked on the page; 03:10 until then."""
    t = read("sync-time.txt")
    return t if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) else "03:10"


def apply_sync_time():
    """Puts the picked time into the daily sync job (launchd) and reloads it. Reloading would stop a sync that job
    started, so while one runs this waits: state() calls it again on the next refresh. Only this copy's own job."""
    t = sync_time()
    if _sched["applied"] == t:
        return
    try:
        with open(SYNC_PLIST, "rb") as f:
            pl = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return
    if DIR.rstrip("/") + "/" not in json.dumps(pl.get("ProgramArguments", [])):
        return
    h, m = (int(x) for x in t.split(":"))
    job = f"gui/{os.getuid()}"
    if pl.get("StartCalendarInterval") != {"Hour": h, "Minute": m}:
        if sync_running():
            return
        pl["StartCalendarInterval"] = {"Hour": h, "Minute": m}
        with open(SYNC_PLIST, "wb") as f:
            plistlib.dump(pl, f)
        subprocess.run(["launchctl", "bootout", job + "/com.thecrate.sync"], capture_output=True)
    if load_job("com.thecrate.sync", SYNC_PLIST):
        _sched["applied"] = t


def load_job(label, plist):
    """Loads a launchd job if it isn't loaded. Loading right after unloading often fails at first ("Bootstrap
    failed: 5"), so it's tried a few times; True once the job is loaded."""
    job = f"gui/{os.getuid()}"
    for _ in range(3):
        if subprocess.run(["launchctl", "print", f"{job}/{label}"], capture_output=True).returncode == 0:
            return True
        subprocess.run(["launchctl", "bootstrap", job, plist], capture_output=True)
        time.sleep(1)
    print(f"couldn't load {label}; trying again soon", file=sys.stderr)
    return False


def reload_jobs():
    """install.sh (an update) leaves a job that was busy for later, as reloading it would stop the sync or copy it
    runs (.reload-<job>): reloaded here, with its new settings, once it's finished."""
    for label, busy in (("com.thecrate.sync", sync_running), ("com.thecrate.usb", usb_copy)):
        flag = os.path.join(DIR, ".reload-" + label)
        if not os.path.exists(flag) or busy():
            continue
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        if load_job(label, os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")):
            os.remove(flag)


_upd = {"at": 0.0, "behind": 0, "busy": False}
def version():
    """This copy's version, so the page reloads itself after an update: the app's build id (an app copy has no git,
    and on a Mac without Apple's developer tools running git would only ask to install them), else the commit."""
    if EDITION["app"]:
        try:
            with open(os.path.join(DIR, ".build-id")) as f:
                return f.read().strip()
        except OSError:
            return ""
    return subprocess.run(["git", "-C", DIR, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()


VERSION = version()
cloud.VERSION = VERSION  # (carried by a shared cue style)


# Where the newest version comes from: The Crate's own GitHub, whatever this copy was cloned from (the tests: their own)
UPSTREAM = lambda: os.environ.get("CRATE_UPSTREAM") or "https://github.com/MichaelTranB/soundcloud-sync.git"


def update_check():
    """How many of the newest version's steps (MichaelTranB's main, even for a copy cloned from a fork) this copy
    lacks, looked up at most once an hour while the page is open (in the background: the page never waits on it).
    A copy's own commits don't count: Update shows only when there's something new to take. 0 when not on main."""
    if EDITION["app"] or _upd["busy"] or time.time() - _upd["at"] < 3600:  # (the app: Sparkle looks)
        return
    _upd.update(busy=True, at=time.time())

    def look():
        g = lambda *a: subprocess.run(["git", "-C", DIR, *a], capture_output=True, text=True, timeout=60)
        try:
            if g("symbolic-ref", "-q", "--short", "HEAD").stdout.strip() == "main" and \
                    g("fetch", "-q", UPSTREAM(), "+main:refs/crate/upstream").returncode == 0:  # (as update.sh)
                _upd["behind"] = int(g("rev-list", "--count", "HEAD..refs/crate/upstream").stdout.strip() or 0)
            else:
                _upd["behind"] = 0
        except (OSError, ValueError, subprocess.TimeoutExpired):
            _upd["at"] -= 3000  # no internet: tried again in 10 minutes
        finally:
            _upd["busy"] = False
    threading.Thread(target=look, daemon=True).start()


def updating():
    """True while update.sh runs (Update on the page). A good update restarts the page, so this ends with it."""
    p = _upd.get("proc")
    return bool(p) and p.poll() is None


def update_said():
    """Why the update asked for on this page didn't happen (update.log's last line), else ""."""
    last = (read("update.log").splitlines() or [""])[-1]
    return last.split("  ", 1)[-1] if _upd.get("proc") and not updating() and "Couldn't update" in last else ""


def usb_copy():
    """The copy to the USB running now (usb.sh writes .usb-copy): its stage ("checking" the files first, then
    "copying"), the tracks copied so far and how many it's copying, and for a USB you keep up to date its name (usb)
    with kept: True (still a copy running: Send to decks and a rebuild wait for it). None when no copy runs."""
    try:
        pid, stage, total, *who = read(".usb-copy").split(None, 4)
        os.kill(int(pid), 0)
        total = int(total)
    except (ValueError, OSError):
        return None
    done = sum(1 for l in read(".usb-progress").splitlines() if l and not l.endswith("/"))
    kept = {"usb": who[1].strip(), "kept": True} if len(who) > 1 and who[0] == "keep" else {}
    return {"stage": stage, "done": min(done, total), "total": total, **kept}


def usb_result(lines):
    """How the last copy ended (usb.log), for the page: when, whether it worked, and what to say."""
    for i in range(len(lines) - 1, max(len(lines) - 30, -1), -1):
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d)  (copied to \"(.*)\" \((\d+) new(?:, (\d+) on it)?(, sync still running)?\)"
                     r"|COPY FAILED to \"(.*?)\"(?:: (.*))?)$", lines[i])
        if m:
            at = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M"))
            if m.group(3) is not None:
                n, usb, total, mid = int(m.group(4)), m.group(3), m.group(5), bool(m.group(6))
                # (that very USB's eject: a USB you keep up to date says its own, "USB "<name>" (kept up to date): ejected")
                ejected = any(re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d  ejected \"(.*)\"", l) and l.endswith(f'ejected "{usb}"')
                              for l in lines[i + 1:])
                tracks = lambda k: f"{k} new track{'s' if k != 1 else ''}"
                if mid:  # a sync is still getting tracks: the page copies the next ones over by itself
                    text = (f"{tracks(n)} copied so far" if n else "Up to date so far") + (f" ({total} on {usb})" if total else "") + \
                        ". Still syncing: new tracks go on as they arrive" + \
                        (", then it's ejected. Keep it plugged in." if os.path.exists(os.path.join(DIR, "usb-eject.txt")) else ".")
                else:
                    text = (f"Done: {tracks(n)} copied" + (f"; {usb} has all {total}." if total else f" to {usb}.") if n else
                            f"Done: {usb} has all {total} tracks." if total else f"{usb} already has every track.") + \
                        (" Ejected: safe to unplug." if ejected else "")
                return {"at": at, "ok": True, "mid": mid, "text": text}
            return {"at": at, "ok": False, "text": f"Couldn't copy to {m.group(7)}: " + (m.group(8) or "something went wrong. Try Copy Now again.")}
    return None


def sync_running():
    """True while sync.sh runs: .running holds its process number (a flag left by a killed sync doesn't count)."""
    try:
        with open(os.path.join(DIR, ".running")) as f:
            os.kill(int(f.read().strip()), 0)
        return True
    except PermissionError:
        return True  # the process exists
    except (OSError, ValueError):
        return False


AGAIN = os.path.join(DIR, soulseek.AGAIN)
ONLY = os.path.join(DIR, searchname.QUEUE)  # "Search with a different name": songs searched alone, first
_again = {"on": False, "lock": threading.Lock()}


def search_again(new=True):
    """A file was just thrown back: Soulseek is asked for another copy right away (soulseek-now.sh), not at the next
    sync. The note (.soulseek-again) is the queue: while a sync or an earlier search is still going, it waits, and
    the search starts the moment that one is done, so files can be thrown back one after another."""
    if not EDITION["downloads"]:
        return  # a paid edition has no Soulseek (its scripts aren't in it)
    if new:
        if not soulseek_ready():
            return  # no Soulseek sign-in yet: the first sync after it looks
        open(AGAIN, "w").close()
    with _again["lock"]:
        if _again["on"]:
            return
        _again["on"] = True

    def go():
        tries = 0
        try:
            while os.path.exists(AGAIN) or os.path.exists(ONLY):
                if not sync_running():
                    if tries == 3:  # never a loop that starts it for ever: the next sync looks instead
                        for f in (AGAIN, ONLY):
                            if os.path.exists(f):
                                os.remove(f)
                        with open(os.path.join(DIR, "soulseek.log"), "a") as f:
                            f.write(time.strftime("%F %R") + "  Soulseek PROBLEM: the search for another copy "
                                    "couldn't start; the next sync looks for it\n")
                        break
                    tries += 1
                    subprocess.Popen(low([os.path.join(DIR, "soulseek-now.sh")]), start_new_session=True,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    tries = 0  # it started (or a sync is on): the note left now is a newer one
                time.sleep(4)
        except OSError:
            pass
        finally:
            _again["on"] = False
    threading.Thread(target=go, daemon=True).start()


def search_name(body):
    """Keeps the name you typed for a song still to get (searchname.save: every later pass searches by it) and searches
    Soulseek for it now, alone and every way the name can be written, once a running sync or search is done.
    Returns an error line, "" when the name is kept but there is no Soulseek sign-in yet, or None."""
    link = str(body.get("link", ""))
    if not EDITION["downloads"]:
        return "This edition doesn't search Soulseek."
    if not any(l.split("\t")[1:2] == [link] for l in read("to-buy.tsv").splitlines()):
        return "That song isn't on the list any more."
    err = searchname.save(DIR, link, body.get("artist", ""), body.get("title", ""))
    if err:
        return err
    if not soulseek_ready():  # kept: searched by it once you're signed in (the reply says so, it isn't an error)
        return ""
    searchname.ask(DIR, link)
    search_again(new=False)
    return None


_named = {"v": (None, None)}  # (what it was read for, what was read): one value, so threads never mix two


def _custom():
    """(searchname.status, link -> the name each song still to get is searched by) for state(); read again only when
    one of the files they come from changed (searchname.INPUTS), or a half minute on (a result's hour ends)."""
    key = [int(time.time() // 30)]
    for f in searchname.INPUTS:
        try:
            st = os.stat(os.path.join(DIR, f))
            key.append((st.st_mtime_ns, st.st_size))
        except OSError:
            key.append(None)
    seen, got = _named["v"]
    if seen != key:
        named = soulseek.load_names(DIR)
        names = {r[0]: (named[r[0]][:2] if r[0] in named else (soulseek.tidy(r[2]), soulseek.tidy(r[3])))
                 for r in soulseek.to_get(DIR)}
        got = (searchname.status(DIR), names)
        _named["v"] = (key, got)
    return got


def custom_group(c, st, why, before, free=""):
    """(state, why) of a song's row after "Search with a different name" (c: its searchname.status): it stays on the
    tab it was pressed on while its search runs, its pill saying how it goes. One with a free download link stays on
    Free links (its Free Download button with it); one never looked for before stays on Waiting (never on Getting
    now); one looked for before, or whose search is over, is on Not found."""
    if re.match(r"https?://", free or ""):
        return "missing", why
    if c.get("state") in ("queued", "waiting", "searching") and not before and not why:
        return "queued", ""
    return "missing", why or "Not found yet."


def soulseek_ready():
    """True once a Soulseek sign-in is saved (reads only the item's name, never the password). Never in the app for
    sale, even with a sign-in left from a git install: it has no Soulseek."""
    if not EDITION["downloads"]:
        return False
    if time.time() - _slsk["at"] > 60:
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", "soundcloud-sync-soulseek"],
                               capture_output=True, text=True, timeout=10)
            _slsk["ok"] = r.returncode == 0
            m = re.search(r'"acct"<blob>="([^"]*)"', r.stdout)  # the saved name; the password is never read
            _slsk["user"] = m.group(1) if m and r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            _slsk["ok"], _slsk["user"] = False, ""
        _slsk["at"] = time.time()
    return _slsk["ok"]


def saved():
    """Playlists he added or picked, newest first: [{'title', 'url'}]. Before the first save, the playlist
    already syncing (set up before this list existed) shows as the one entry."""
    raw = read("saved.json")
    if not raw:
        cur = read("playlist.txt")
        return [{"title": cur.rstrip("/").split("/")[-1].replace("-", " "), "url": cur}] if is_playlist(cur) else []
    try:
        return [p for p in json.loads(raw) if is_playlist(str(p.get("url", "")))]
    except (ValueError, AttributeError):
        return []


def save_list(lists):
    tmp = os.path.join(DIR, "saved.json.tmp")
    with open(tmp, "w") as f:
        json.dump(lists, f, indent=1)
    os.replace(tmp, os.path.join(DIR, "saved.json"))


def remember(url, title):
    """Adds (or moves to the front) a playlist in the saved list and makes it the one that syncs."""
    with _lists:
        _remember(url, title)


def _remember(url, title):
    save_list([{"title": title, "url": url}] + [p for p in saved() if p["url"] != url])
    with open(os.path.join(DIR, "playlist.txt"), "w") as f:
        f.write(url + "\n")


def title_of(url):
    """The playlist's name from SoundCloud (no sign-in needed for a public playlist or a private Share link),
    Spotify or Apple Music (public playlists)."""
    if playlists.service(url):
        try:
            p = playlists.read(url)
        except Exception:  # their page changed or didn't answer: the plain message below says so
            return None
        return p["title"][:120] if p["tracks"] else None
    try:
        r = subprocess.run([YTDLP, "--flat-playlist", "--dump-single-json", "--no-warnings", url],
                           capture_output=True, text=True, timeout=120)
        d = json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        d = {}
    if not d:
        return None
    return (d.get("title") or url.rstrip("/").split("/")[-1])[:120]


def account():
    try:
        return json.loads(read("account.json") or "{}")
    except ValueError:
        return {}


def connect(profile, browser):
    """Lists the profile's playlists, signed in through the chosen browser. Returns an error or None."""
    if not os.access(YTDLP, os.X_OK):
        tools(("ytdlp.sh",))  # a fresh Mac with the app: get the downloader first
    cmd = [YTDLP, "--flat-playlist", "--dump-single-json", f"https://soundcloud.com/{profile}/sets"]
    if browser != "none":
        cmd[1:1] = ["--cookies-from-browser", cookie_arg(browser)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return "SoundCloud took too long to answer. Try again."
    try:
        entries = json.loads(r.stdout).get("entries") or []
    except ValueError:
        err = [l for l in r.stderr.splitlines() if l.startswith("ERROR")]
        if re.search(r"cookies database|operation not permitted|permission denied", r.stderr, re.I):
            return (f"macOS doesn't let The Crate read your browser's sign-in yet: turn on {FDA_NAME} in System "
                    "Settings > Privacy & Security > Full Disk Access. Or paste your playlist link above instead.")
        return (err[-1][7:] if err else "Could not read that profile.")[:300]
    lists = [{"title": e.get("title") or e["url"].rstrip("/").split("/")[-1], "url": e["url"]}
             for e in entries if PLAYLIST_RE.match(str(e.get("url", "")))]
    lists.append({"title": "Liked tracks", "url": f"https://soundcloud.com/{profile}/likes"})
    with open(os.path.join(DIR, "account.json"), "w") as f:
        json.dump({"profile": profile, "browser": browser, "playlists": lists}, f)
    set_browser(browser)
    return None


def set_browser(b):
    # sync.sh reads this one line to know which browser's sign-in to borrow (empty: none).
    if b == browser():
        return
    with open(os.path.join(DIR, "browser.txt"), "w") as f:
        f.write("" if b == "none" else b + "\n")
    try:  # a new browser: its signed-in profile is found again
        os.remove(os.path.join(DIR, "profile.txt"))
    except OSError:
        pass
    _login.update(at=0.0, state="", profile="")


def login_seen(text):
    """What a yt-dlp run says about the SoundCloud sign-in: ok, invalid, none (no SoundCloud sign-in in that
    browser), or '' (no browser sign-in was used). yt-dlp only says "Verifying login token" when the browser
    holds a SoundCloud sign-in. One track's original refused (401) while signed in is that track, not the sign-in."""
    t = text.lower()
    if "authorization token is invalid" in t:
        return "invalid"
    if "verifying login token" in t:
        return "ok"
    return "none" if re.search(r"extracted \d+ cookies from", t) else ""


# The page's own re-check (sign_in_check): at = when it last finished, started = when it last started (for_ask: that
# one answers the page), asked = when the page last asked for one (Sign in pressed, or the page back in front),
# soon = check closely until then, again = a sync to run once the sign-in is confirmed after a sync that read none
# (resynced: when one last ran, so a sync that logs a stray "invalid" can't start one after another).
_login = {"at": 0.0, "started": 0.0, "for_ask": False, "state": "", "profile": "", "busy": False, "soon": 0.0,
          "asked": 0.0, "again": False, "resynced": 0.0}
_login_lock = threading.Lock()  # one check at a time: the page's polls and its Sign in come on separate threads
LOGIN_FILE = os.path.join(DIR, ".signin-check.json")  # kept on disk, so a restart doesn't forget a fresh sign-in
try:
    with open(LOGIN_FILE) as f:
        _saved = json.load(f)
    if _saved.get("browser") == browser():
        _login.update(at=float(_saved["at"]), state=str(_saved["state"]), profile=str(_saved.get("profile", "")))
except (OSError, ValueError, KeyError, TypeError, NameError):
    pass


def save_login(b):
    try:
        with open(LOGIN_FILE, "w") as f:
            json.dump({"browser": b, "at": _login["at"], "state": _login["state"], "profile": _login["profile"]}, f)
    except OSError as e:
        print(f"couldn't save the sign-in check: {e!r}", file=sys.stderr)


def has_cookies(folder):
    """A browser profile folder with a cookie store (newer Chrome keeps it in Network/)."""
    return os.path.exists(os.path.join(folder, "Cookies")) or os.path.exists(os.path.join(folder, "Network", "Cookies"))


def cookie_arg(b):
    """yt-dlp's --cookies-from-browser value: the browser, plus the profile that holds the SoundCloud sign-in
    once one was found (profile.txt); without it yt-dlp reads the most recently used profile."""
    saved, _, p = read("profile.txt").strip().partition(":")  # "browser:folder"
    ok = b in ("chrome", "brave", "edge") and saved == b and p and has_cookies(
        os.path.join(os.path.expanduser(COOKIE_DIRS[b]), p))
    return f"{b}:{p}" if ok else b


def ask_soundcloud(arg, url, extra=()):
    """(state, profile folder) from one track looked up with that sign-in; state '' when SoundCloud didn't answer."""
    try:
        r = subprocess.run([YTDLP, "-v", "--cookies-from-browser", arg, "--simulate", "--no-playlist",
                            "--ignore-no-formats-error", "--extractor-args", "soundcloud:formats=none", *extra, url],
                           capture_output=True, text=True, errors="replace", timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return "", ""
    out = r.stdout + r.stderr
    m = re.search(r'Extracting cookies from: "([^"]+)"', out)
    state = login_seen(out)
    answered = state == "ok" or "downloading info json" in out.lower()
    folder = os.path.dirname(m.group(1)) if m else ""
    if os.path.basename(folder) == "Network":  # newer Chrome: <profile>/Network/Cookies
        folder = os.path.dirname(folder)
    return (state if answered else ""), folder


def sign_in_check(b):
    """Asks SoundCloud about one playlist track with the browser's sign-in, so the page notices a fresh sign-in
    without waiting for the next sync. When that profile has no SoundCloud sign-in, tries the browser's other
    profiles and keeps the first one that is signed in (profile.txt), so the sync uses it too."""
    try:
        # One track from the last sync's list; before the first sync, the first track of the playlist itself.
        first = read(".playlist").split("\n")[0].split(" ")
        url, extra = (first[1], ()) if len(first) > 1 and "soundcloud.com/" in first[1] else (read("playlist.txt").strip(), ("--playlist-items", "1"))
        if "soundcloud.com/" not in url:
            return
        arg = cookie_arg(b)
        state, folder = ask_soundcloud(arg, url, extra)
        if state == "ok" and folder and arg == b and b in ("chrome", "brave", "edge") and browser() == b:
            # Signed in on the profile used most recently right now: keep that one, since yt-dlp otherwise
            # reads whichever profile was used last, and by the next sync that can be one with no sign-in.
            with open(os.path.join(DIR, "profile.txt"), "w") as f:
                f.write(f"{b}:{os.path.basename(folder)}\n")
        if state in ("none", "invalid") and b in ("chrome", "brave", "edge"):
            root = os.path.expanduser(COOKIE_DIRS[b])
            others = [d for d in sorted(os.listdir(root)) if (d == "Default" or d.startswith("Profile "))
                      and os.path.join(root, d) != folder and has_cookies(os.path.join(root, d))]
            for d in others[:8]:
                if browser() != b:
                    return  # he switched browsers meanwhile: this answer is for the old one
                s2, f2 = ask_soundcloud(f"{b}:{d}", url, extra)
                if s2 == "ok":
                    with open(os.path.join(DIR, "profile.txt"), "w") as f:
                        f.write(f"{b}:{d}\n")
                    state, folder = s2, f2
                    break
        if state and browser() == b:
            if (state == "ok" and login_seen(read("last-run.log") + read("signin.log")) in ("none", "invalid")
                    and time.time() - _login["resynced"] > 3600):
                _login["again"] = True  # that sync couldn't get originals: one more once it's done (resync)
            _login.update(state=state, profile=profile_name(b, folder) if folder else "")
    except Exception as e:  # logged, and the next check still runs
        print(f"sign-in check failed: {e!r}", file=sys.stderr)
    finally:
        _login.update(at=time.time(), busy=False)
        save_login(b)


def profile_name(b, folder):
    """The name the browser shows for that profile folder, when it has more than one profile; else ''."""
    try:
        with open(os.path.join(os.path.dirname(folder), "Local State")) as f:
            cache = json.load(f)["profile"]["info_cache"]
        return cache[os.path.basename(folder)]["name"] if len(cache) > 1 else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def signin_read():
    """When the last sync read the browser's sign-in: sync.sh empties signin.log right then, while last-run.log keeps
    changing all through the sync (so its time would make a stale sync look newer than a fresh check)."""
    for f in ("signin.log", "last-run.log"):
        try:
            return os.path.getmtime(os.path.join(DIR, f))
        except OSError:
            pass
    return 0.0


def login_state(log=None):
    """The SoundCloud sign-in as last seen: the page's own re-check when it ran after the last sync read the sign-in,
    else what that sync's log says (login_seen)."""
    if log is None:
        log = (read("last-run.log") + read("signin.log")).lower()
    return _login["state"] if _login["at"] > signin_read() and _login["state"] else login_seen(log)


def login_checking():
    """A check the page asked for is on its way (Sign in pressed, or the page back in front): the page says
    "Checking…" until a check started after the ask answers (one already running when he came back may predate his
    sign-in). Never for the background checks, which would hide a real "Not signed in" and its button. Two minutes at
    most, so a check that couldn't start never hangs there."""
    if time.time() - _login["asked"] >= 120:
        return False
    return _login["asked"] > _login["started"] or (_login["busy"] and _login["for_ask"])


def sc_status(svc=None):
    """The one SoundCloud sign-in status both the banner and the sign-in chip show: ok, none, invalid, checking,
    or '' (nothing known, or not needed: a Spotify or Apple Music playlist, no browser, or a browser we can't read)."""
    svc = playlists.service(read("playlist.txt")) if svc is None else svc
    if svc or sign_in_status(browser()) != "ok":
        return ""
    state = login_state()
    return "checking" if state != "ok" and login_checking() else state


def ask_signin():
    """Sign in was pressed, or the page is back in front: check now, then closely for 5 minutes."""
    if not read("playlist.txt"):
        return
    _login.update(soon=time.time() + 300, asked=time.time())
    watch_login(playlists.service(read("playlist.txt")))


def watch_login(svc):
    """While the SoundCloud sign-in isn't confirmed, asks SoundCloud again in the background: every 2 minutes, every
    15 seconds for 5 minutes after Sign in or coming back to the page, and at once when the page asks (ask_signin),
    so a fresh sign-in ticks within seconds instead of after the next sync. While the sync itself is asking
    SoundCloud, only in those 5 minutes: every 30 seconds, or 10 when the page asks (SoundCloud turns away a Mac that
    asks too fast)."""
    b = browser()
    resync(svc)
    if svc or not read("playlist.txt") or _login["busy"] or sign_in_status(b) != "ok" or login_state() == "ok":
        return
    with _login_lock:
        if _login["busy"]:
            return
        # An ask not yet answered by a check started after it: due once the last check STARTED 10 seconds ago (so a
        # check from before he signed in is followed at once, and switching windows doesn't flood SoundCloud).
        now, asked = time.time(), _login["asked"] > _login["started"]
        since = now - (_login["started"] if asked else max(_login["at"], _login["started"]))
        if sync_phase() == "soundcloud":
            due = now < _login["soon"] and since > (10 if asked else 30)
        else:
            due = since > (10 if asked else 15 if now < _login["soon"] else 120)
        if not due:
            return
        _login.update(busy=True, started=now, for_ask=asked)
    threading.Thread(target=sign_in_check, args=(b,), daemon=True).start()


def resync(svc=""):
    """The sign-in was confirmed after a sync that ran without it: one more sync, as soon as none is running, so the
    originals come now instead of tonight. Not when the newest sync already read the sign-in, not for a Spotify or
    Apple Music playlist, and at most once an hour."""
    if not _login["again"] or sync_running():
        return
    _login["again"] = False
    if (svc or login_seen(read("last-run.log") + read("signin.log")) == "ok" or not read("playlist.txt")
            or time.time() - _login["resynced"] < 3600):
        return
    _login["resynced"] = time.time()
    try:
        subprocess.Popen(low([os.path.join(DIR, "sync.sh")]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        print(f"couldn't start the sync after signing in: {e!r}", file=sys.stderr)


def start_sync():
    """A sync now, unless one is running (then what was just asked for is read at the next one)."""
    if sync_running() or not read("playlist.txt"):
        return False
    try:  # its own session: restarting the page (an update) never stops a sync halfway
        subprocess.Popen(low([os.path.join(DIR, "sync.sh")]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as e:
        print(f"couldn't start a sync: {e!r}", file=sys.stderr)
        return False


def sc_import(url):
    """A SoundCloud playlist to bring onto the USB as its own (scimport.py), read at a sync started now: (error)."""
    if not EDITION["downloads"]:
        return "This version of The Crate doesn't read SoundCloud."
    if not read("playlist.txt"):
        return "Add your playlist link first."
    item, err = scimport.add(DIR, url)
    if err:
        return err
    if not item.get("checked"):
        start_sync()
    return None


_mine_busy = set()  # your playlists being read from their link now (one thread each)


def my_import(url):
    """A playlist of yours made from a SoundCloud, Spotify or Apple Music playlist link (myplaylists.py): made now,
    its songs put in, in its order, on its own; the ones you don't have go onto the list to get. (it, error)."""
    url = str(url or "").strip()
    if myplaylists.from_link(url) == "soundcloud" and not playlists.service(url):
        if not EDITION["downloads"]:
            return None, "This version of The Crate doesn't read SoundCloud."
        if not read("playlist.txt"):
            return None, "Add your playlist link first."
    p, err = myplaylists.start(DIR, url)
    if err:
        return None, err
    if p["id"] not in _mine_busy:
        _mine_busy.add(p["id"])
        threading.Thread(target=my_bring, args=(p["id"],), daemon=True).start()
    return p, None


def my_bring(id):
    try:
        got = myplaylists.bring(DIR, OUT, id, dj.library(DIR, OUT))
    except Exception as e:  # (bring keeps its own errors on the playlist: this is the unexpected kind)
        got = None
        dj.log(DIR, f"LIST PROBLEM: a playlist link couldn't be read ({e!r})"[:300])
    finally:
        _mine_busy.discard(id)
    dj_change("list", 2)
    if got and (got.get("coming") or got.get("state") == "reading") and not start_sync() and not sync_running():
        try:  # (no sync can start: the songs already here as another copy are matched now)
            subprocess.Popen([sys.executable, os.path.join(DIR, "freedl.py"), "have", DIR, OUT], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def my_lists_do(body):
    """One change to your own playlists, from the Library Manager, the Cue Editor or the phone: (answer, error).
    Every change goes on to the decks' libraries, noted as waiting for your main USB (dj_change). A playlists file
    that can't be read is never written over: the change is refused, saying where its copy was kept."""
    try:  # (a Smartlist's rules never saved between a genre's check and its save: _genres_post)
        with oneflight.edits(DIR, on=isinstance(body, dict) and body.get("op") in ("smart", "rules")):
            return _my_lists_do(body)
    except (myplaylists.Damaged, myplaylists.Refused) as e:  # (with the one button that does the fix, if any)
        return ({"fix": e.fix} if getattr(e, "fix", "") else None), str(e)


def _my_lists_do(body):
    if not isinstance(body, dict):
        return None, "bad request"
    op, id = str(body.get("op", "")), str(body.get("id", ""))
    raw = body.get("keys") if isinstance(body.get("keys"), list) else []
    keys = [k for k in raw if isinstance(k, str) and k][:myplaylists.MAX_SONGS]
    if op in ("create", "add"):
        have = {unicodedata.normalize("NFC", s["rel"]) for s in dj.library(DIR, OUT)}
        keys = [k for k in keys if unicodedata.normalize("NFC", k) in have]
    if op == "create":
        got, err = myplaylists.create(DIR, str(body.get("name", "")), keys)
        if err:
            return None, err
        out = {"made": got["id"], "name": got["name"]}
    elif op == "rename":
        name = myplaylists.rename(DIR, id, str(body.get("name", "")))
        if name is None:
            return None, "Type a name." if not myplaylists.clean_name(body.get("name")) else "That playlist is gone."
        out = {"name": name}
    elif op == "delete":  # (the library only when a Smartlist could go by the playlist: one songs came from)
        smart, untangle = any(p.get("rules") for p in myplaylists.load(DIR)["lists"]), body.get("untangle") is True
        lib = library_kept() if smart else None
        with oneflight.edits(DIR, on=untangle):  # (out of other Smartlists' rules too: with a new version at once)
            if not myplaylists.delete(DIR, id, lib, untangle=untangle):
                return None, "That playlist is gone."
            untangle and oneflight.bump(DIR, "lists")
        out = {}
    elif op == "order":
        ids = body.get("ids") if isinstance(body.get("ids"), list) else []
        myplaylists.order(DIR, [i for i in ids if isinstance(i, str)])
        out = {}
    elif op == "usb":  # on the USB and the decks, or in The Crate only
        if myplaylists.usb(DIR, id, body.get("on") is not False) is None:
            return None, "That playlist is gone."
        out = {}
    elif op in ("add", "remove", "move"):
        if myplaylists.is_smart(DIR, id):
            return None, "A smartlist fills itself from its rules."
        n = getattr(myplaylists, op)(DIR, id, keys)
        if n is None:
            return None, "That playlist is gone."
        out = {"n": n}
    elif op == "smart":  # a Smartlist: a playlist that fills itself from its rules (myplaylists.clean_rules)
        got, err = myplaylists.smart_create(DIR, str(body.get("name", "")), body.get("rules"))
        if err:
            return None, err
        out = {"made": got["id"], "name": got["name"]}
    elif op == "rules":
        err = myplaylists.smart_set(DIR, id, body.get("rules"))
        if err:
            return None, err
        out = {}
    elif op == "preview":  # (nothing saved: how many songs the rules pick, as they are typed)
        n, err = myplaylists.preview(DIR, body.get("rules"), library_kept(), me=id or None)
        return (None, err) if err else ({"n": n}, None)
    elif op == "import":
        got, err = my_import(body.get("url"))
        if err:
            return None, err
        return {"made": got["id"], "v": oneflight.version(DIR, "lists"), "lists": my_lists_view()}, None
    else:
        return None, "bad request"
    oneflight.bump(DIR, "lists")  # (a tab that still shows the lists from before can't reorder or rename over it)
    if op == "usb" or (myplaylists.find(myplaylists.load(DIR), id) or {}).get("usb") is not False:  # (off the USB: nothing for it)
        dj_change("list", 2)
    return {**out, "v": oneflight.version(DIR, "lists"), "lists": my_lists_view()}, None  # (the version first)


def phone_lists_do(body):
    """The phone's changes to your playlists, at home (listsync.apply): as the cloud answers it (cloud/src/mylists.js).
    Damaged or an OSError when the playlists can't be read or saved."""
    ops = body.get("ops")
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        return None, "bad request"
    before = myplaylists.on_usb(DIR)
    try:
        with oneflight.edits(DIR):
            done, no, changed = listsync.apply(DIR, ops[:200], library_kept, str(body.get("phone") or "")[:40])
    except (myplaylists.Damaged, OSError) as e:
        lists_changed(getattr(e, "changed", False), before)  # (those made before it)
        raise
    lists_changed(changed, before)
    return {**listsync.look(DIR, library_kept), "done": done, "no": no}, None


def lists_unread(e):
    """The phone's answer when your playlists can't be read or saved here: a 503, so it keeps the playlists and the
    changes it has and asks again."""
    ours = isinstance(e, (myplaylists.Damaged, myplaylists.Refused))
    return 503, {"error": str(e) if ours else "Your playlists can't be read or saved on your Mac right now. Try again."}


def lists_changed(changed, before):
    """After your playlists changed from the phone: the open pages know, and the decks when one on the USB did."""
    if changed:
        oneflight.bump(DIR, "lists")
        if myplaylists.on_usb(DIR) != before:
            dj_change("list", 2)


def lists_sync(state, call, log):
    """Your own playlists both ways with the cloud (listsync.run)."""
    before = myplaylists.on_usb(DIR)
    lists_changed(listsync.run(DIR, OUT, state, call, library_kept, log), before)


_kept_lib = {"mark": None, "at": 0.0, "lib": None, "lock": threading.Lock()}
# The files in the Crate's folder that dj.library reads (test_tags checks this against what it opens): only these
# say the library changed, never the lock files, logs and notes the app writes all the time.
LIBRARY_READS = (".listing", ".playlist", "dj-analysis.json", "dj-converted.tsv", "dj-energy-mine.json", "dj-energy.json",
                 "dj-friends.json", "dj-moved.tsv",
                 "dj-replaced.tsv", "dj-sc-rows.json", "dj-settings.json", "dj-tempo-taps.json", "dj-tempo.json",
                 "free.tsv", "genres.json", "library.tsv", "liked-settings.json", "liked.json", "names.json",
                 "recognised.json", "safety-ok.tsv", "sc-imports.json", "soulseek-moved.tsv", "soulseek.tsv",
                 "swap-ask.json", "twins.json", "usb-copied.json")


def library_kept(fresh=False):
    """dj.library, read again only when something it reads changed: one of its files in the Crate's folder
    (LIBRARY_READS) or a folder in the music folder; at most a minute old either way (a song deleted deep in
    Finder), and read now when `fresh`. The Smartlists' counts on every poll and keystroke, and a tag put, use it."""
    def mark():
        out = [DIR, OUT, dj.library]
        for n in LIBRARY_READS:
            try:
                st = os.stat(os.path.join(DIR, n))
                out.append((n, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((n, None))
        try:
            with os.scandir(OUT) as it:
                out += [(e.name, e.stat(follow_symlinks=False).st_mtime_ns) for e in it
                        if e.is_dir(follow_symlinks=False)]
            out.append(os.stat(OUT).st_mtime_ns)  # (a song added or gone at the top)
        except OSError:
            out.append(None)
        return out
    k = _kept_lib
    with k["lock"]:
        now = mark()
        if fresh or k["lib"] is None or k["mark"] != now or time.time() - k["at"] > 60:
            k["lib"] = dj.library(DIR, OUT)
            k["mark"], k["at"] = mark(), time.time()  # (after: what the read itself wrote is no change)
        return list(k["lib"])


def my_lists_view():
    """Your playlists for the pages (myplaylists.view): a Smartlist's songs worked out from the library, which is
    only read when there is one."""
    smart = any(p.get("rules") for p in myplaylists.load(DIR)["lists"])
    return myplaylists.view(DIR, library_kept() if smart else None)


def tags_do(body):
    """One change to your tags (tags.py), from the Library Manager, the Cue Editor or the phone: (answer, error).
    A song not in the library is never tagged; a tags file that can't be read is never written over. When a
    Smartlist goes by tags, the change goes on to the decks too."""
    if not isinstance(body, dict):
        return None, "bad request"
    op, nfc = str(body.get("op", "")), lambda x: unicodedata.normalize("NFC", x)
    asked = {f: {nfc(x) for x in body[f] if isinstance(x, str)} for f in ("keys", "files") if isinstance(body.get(f), list)}
    lib = library_kept() if asked else []
    if asked.get("keys", set()) - {nfc(s["key"]) for s in lib} or asked.get("files", set()) - {nfc(s["rel"]) for s in lib}:
        lib = library_kept(fresh=True)  # (a song just added: read once more before it is refused)
    here = {nfc(s["key"]) for s in lib}
    if isinstance(body.get("files"), list):  # (the pages tick songs by their file: tags go by the song's key)
        by = {nfc(s["rel"]): s["key"] for s in lib}
        body = {**body, "keys": [by[nfc(f)] for f in body["files"][:tags.MAX_KEYS] if isinstance(f, str) and nfc(f) in by]}
    gone = op in ("tag-delete", "group-delete")  # (out of the Smartlists' rules too: myplaylists.drop_tags)
    with oneflight.edits(DIR, on=gone):  # (with a new lists version: a rules editor opened before can't save them back)
        got, err = tags.do(DIR, body, here)
        if gone and not err:
            oneflight.bump(DIR, "lists")
    if err:
        return None, err
    if op != "count" and myplaylists.uses_tags(DIR):
        dj_change("list", 15)
    return {**got, "tags": tags.view(DIR)}, None


def problem():
    """One plain line when the last sync could not sign in or reach SoundCloud; empty when fine."""
    if not EDITION["downloads"]:  # a paid edition reads no playlist and signs in nowhere
        return ""
    svc = playlists.service(read("playlist.txt"))
    if svc:  # a Spotify or Apple Music playlist: no SoundCloud sign-in involved
        if "couldn't read the playlist page" in read("last-run.log").lower():
            return (f"The last sync couldn't read this {'Spotify' if svc == 'spotify' else 'Apple Music'} playlist. "
                    "Make it public in the app (Share > Copy link to playlist), then sync again.")
        return ""
    log = (read("last-run.log") + read("signin.log")).lower()
    b = browser()
    name = {"chrome": "Chrome", "safari": "Safari", "brave": "Brave", "edge": "Edge", "firefox": "Firefox"}.get(b, "")
    if name and ("operation not permitted" in log or "permission denied" in log or sign_in_status(b) == "blocked"):
        return f"Originals need Full Disk Access turned on for {FDA_NAME}."
    state = sc_status(svc)
    if name and state == "checking":
        return "Checking your SoundCloud sign-in…"
    if name and state in ("none", "invalid"):
        where = f"{name} (profile \"{_login['profile']}\")" if _login["profile"] else name
        first = ("SoundCloud sign-in ran out in {w}" if state == "invalid"
                 else "Not signed in to SoundCloud in {w}").format(w=where)
        return f"{first}, so originals can't download."
    if "unable to download" in log and "getaddrinfo" in log or "network is unreachable" in log:
        return "The last sync couldn't reach SoundCloud (no internet). It tries again tonight, or now."
    return ""


# path -> (mtime, kbps or 0 for lossless, length in seconds): afinfo runs once per file, and the answers are kept
# on disk (QFILE) so the page's first load after the app restarts doesn't read all 1000+ songs again (~60 s).
QFILE = os.path.join(DIR, ".quality-cache.json")
_qlock = threading.Lock()
_qdirty = [False]


def _qload():
    try:
        with open(QFILE) as f:
            return {k: tuple(v) for k, v in json.load(f).items() if isinstance(v, list) and len(v) == 3}
    except (OSError, ValueError, AttributeError):
        return {}


_quality = _qload()


def _afinfo(p):
    m = os.path.getmtime(p)
    if _quality.get(p, (None,))[0] != m:
        i = audio.info(p)
        _quality[p] = (m, i["kbps"] if i and not i["lossless"] else 0, round(i["secs"]) if i else 0)
        _qdirty[0] = True
    return _quality[p]


def _qfill(paths):
    """Reads the songs not yet known, several at once (afinfo is a process each), before the page's list is made."""
    todo = []
    for p in paths:
        try:
            if _quality.get(p, (None,))[0] != os.path.getmtime(p):
                todo.append(p)
        except OSError:
            pass
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda p: _afinfo(p) if os.path.exists(p) else None, todo))


def song_folders():
    """(folder, its name in the music folder) for every folder the page lists songs from."""
    # (The folder Soulseek files had to themselves is still listed until the next sync moves them in with the rest.)
    folders = [(OUT, ""), (os.path.join(OUT, soulseek.OLD), soulseek.OLD)]
    # Liked Songs' own folder, and any folder they went to before the user renamed it
    for sub in sorted({os.path.relpath(os.path.dirname(g[2]), OUT) for g in soulseek.load_got(DIR)} | {liked.folder(DIR)}):
        if sub and sub not in (".", soulseek.OLD) and not sub.startswith(".."):
            folders.append((os.path.join(OUT, sub), sub))
    return folders


def folder_songs(folders):
    return [os.path.join(folder, f) for folder, _ in folders if os.path.isdir(folder)
            for f in os.listdir(folder) if f.lower().endswith(AUDIO)]


def _qsave():
    """Keeps the answers for the next start: only songs still there, written whole then swapped in."""
    if not _qdirty[0]:
        return
    with _qlock:
        _qdirty[0] = False
        keep = {k: v for k, v in list(_quality.items()) if os.path.exists(k)}
        tmp = "%s.%d.tmp" % (QFILE, threading.get_ident())
        try:
            with open(tmp, "w") as f:
                json.dump(keep, f)
            os.replace(tmp, QFILE)
        except OSError:
            _qdirty[0] = True


def lossy_kbps(p):
    """Bitrate of a lossy file (0 when lossless or unreadable), so the page can flag anything under 320."""
    return _afinfo(p)[1]


_names = [None, {}, {}]  # .listing's mtime, then "uploader - title" (folded) -> link, and link -> (name, seconds)


def song_of():
    """Which playlist song each file is, so the page can show the playlist's name beside the file's: Soulseek and
    free-link files by their record (soulseek.tsv, free.tsv), the artist's own uploads by their name."""
    try:
        m = os.path.getmtime(os.path.join(DIR, ".listing"))
    except OSError:
        m = 0
    if _names[0] != m:
        by_name, by_link = {}, {}
        for line in read(".listing").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("webpage_url"):
                name = f"{r.get('uploader')} - {r.get('title')}"
                by_name[soulseek.norm(name)] = r["webpage_url"]
                by_link[r["webpage_url"]] = (name, round(r.get("duration") or 0))
        _names[:] = [m, by_name, by_link]
    by_path = {}
    for name in (freedl.LIBRARY, "soulseek.tsv", "free.tsv"):  # a file's own record wins over a library match
        for link, title, p in soulseek.rows_of(DIR, name, 3):
            by_path[p] = (link, title)
    return _names[1], _names[2], by_path


# The page's answer (state) asks each plugged-in volume for its id: usbroles.info, a diskutil run of about 0.25 s,
# several times per answer (Main, the kept ones, the USB list). Those answers can only change when what's mounted
# changes, so inside state() they're reused while /Volumes stays the same: a watcher looks every second, and any
# volume out, in or renamed there starts them afresh. Everywhere else (a copy, a role change) info is asked fresh.
_vols = {"key": None, "gen": 0, "at": 0.0, "seen": {}, "on": False}
_vlock = threading.Lock()
_quick = threading.local()
_fresh_info = usbroles.info


def _vol_key(base="/Volumes"):
    out = []
    for v in sorted(os.listdir(base)):
        try:
            st = os.stat(os.path.join(base, v))
            out.append((v, st.st_dev, st.st_ino))
        except OSError:
            out.append((v, None, None))
    return tuple(out)


def _vol_tick():
    """One look at /Volumes: a change there forgets every id kept."""
    try:
        k = _vol_key()
    except OSError:
        k = None
    with _vlock:
        if k != _vols["key"]:
            _vols.update(key=k, gen=_vols["gen"] + 1, seen={})
        _vols["at"] = time.time()


def _vol_watch():
    with _vlock:
        if _vols["on"]:
            return
        _vols["on"] = True

    def run():
        while True:
            _vol_tick()
            time.sleep(1)
    threading.Thread(target=run, daemon=True).start()


def _info(path, vol=None):
    """usbroles.info, kept for state() while the volumes stay the same (above)."""
    r = usbroles.root(path, vol)
    if not getattr(_quick, "on", False) or not r.startswith("/Volumes/") or os.environ.get("CRATE_UUIDS"):
        return _fresh_info(path, vol)
    try:
        dev = os.stat(r).st_dev
    except OSError:
        return _fresh_info(path, vol)
    with _vlock:
        gen, live = _vols["gen"], time.time() - _vols["at"] < 3  # (a watcher that stopped looking: never kept)
        got = _vols["seen"].get(r)
    if live and got and got[0] == gen and got[1] == dev:
        return dict(got[2])
    i = _fresh_info(path, vol)
    if live and i.get("id"):
        with _vlock:
            if _vols["gen"] == gen:
                _vols["seen"][r] = (gen, dev, dict(i))
    return i


usbroles.info = _info

_sus = {"key": None, "out": {}}


def _suspects(folders):
    """soulseek.suspects, worked out again only when what it reads changed (its files, the song folders): about a
    quarter of a second each time otherwise. A file gone since is never listed."""
    key = [soulseek.suspects, DIR]
    for n in ("recognised.json", "soulseek.tsv", soulseek.NAMES, soulseek.CHECKED, soulseek.HEARD, okmark.FILE):
        try:
            st = os.stat(os.path.join(DIR, n))
            key.append((st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            key.append(None)
    for folder, _ in folders:
        try:
            key.append(os.stat(folder).st_mtime_ns)
        except OSError:
            key.append(None)
    if key != _sus["key"]:
        _sus.update(key=key, out=soulseek.suspects(DIR))
    return {p: why for p, why in _sus["out"].items() if os.path.exists(p)}


def state():
    """The main page's answer (/api/state). The volumes' ids are reused inside it while nothing is plugged in or out
    (_info), so it comes back in well under half a second."""
    _vol_watch()
    _quick.on = True
    try:
        return _state()
    finally:
        _quick.on = False


def _state():
    rb_open = rb_running()
    update_check()
    apply_sync_time()  # a time picked while a sync ran goes in once it's done
    acct = account()
    have, ev = [], energy.view(DIR)  # (each song's energy, energy.py: its chip on the row)
    free = {l.split("\t")[2] for l in read("free.tsv").splitlines() if l.count("\t") == 2}
    folders = song_folders()
    wrong = _suspects(folders)  # Soulseek files that don't look like their playlist song, and why
    oks = okmark.rels(DIR)  # songs you marked OK: no warning on them
    slsk = soulseek.ours(DIR, SLSK)
    by_name, by_link, by_path = song_of()
    came, spot = soulseek.load_from(DIR), {}
    _qfill(folder_songs(folders))
    for folder, old in folders:
        if os.path.isdir(folder):
            for f in os.listdir(folder):
                if f.lower().endswith(AUDIO):
                    p = os.path.join(folder, f)
                    name, ext = os.path.splitext(f)
                    try:
                        mb = round(os.path.getsize(p) / 1e6, 1)
                        _, kbps, secs = _afinfo(p)
                    except OSError:  # thrown back this instant
                        continue
                    # The song it should be: its playlist name, link and length, to set beside the file's own.
                    link, title = by_path.get(p) or (by_name.get(soulseek.norm(name)), None)
                    want = by_link.get(link, (None, 0))[1]
                    if link and "open.spotify.com/track/" in link:
                        spot = spot or liked._load(DIR, ".spotify-cache.json", {})
                        want = round((spot.get(link.rsplit("/", 1)[1]) or {}).get("secs") or 0)
                    peer = (came.get(p) or ("", ""))[1]
                    have.append({"name": name, "kind": ext[1:].upper(), "mb": mb, "kbps": kbps,
                                 "src": "Soulseek" if old == soulseek.OLD or p in slsk else "Free download" if p in free else "",
                                 "file": os.path.join(old, f), "wrong": wrong.get(p, ""), "ok": os.path.join(old, f) in oks,
                                 "song": title or by_link.get(link, (None,))[0] or "", "link": link or "",
                                 "secs": secs, "want": want, "came": re.split(r"[\\/]", peer)[-1] if peer else "",
                                 "liked": bool(old) and old != soulseek.OLD, "e": ev.get(os.path.join(old, f))})
    have.sort(key=lambda t: t["name"].lower())
    _qsave()
    got = soulseek.got_links(DIR, SLSK)  # on the Mac from Soulseek, even mid-run: not still to get
    # What a running sync is doing: reading SoundCloud first, then Soulseek (its log is newer than the sync's flag).
    phase = sync_phase()
    running = bool(phase)
    imports = scimport.status(DIR)  # (the Mac page and the keep-open line both read it)
    copy = usb_copy()  # (the same: one read)
    prog = soulseek.progress(DIR, phase == "soulseek")
    buy, ls = [], links.load(DIR)
    # "Search with a different name": the name each song is searched by (the form starts from it), and how a search
    # asked for that way goes (its row shows it, and stays where it is meanwhile)
    custom, names = _custom()
    before = set(soulseek.load_missed(DIR)) | set(soulseek.strikes(DIR)) if custom else set()
    for line in read("to-buy.tsv").splitlines():
        name, link, free = (line.split("\t") + ["", ""])[:3]
        if name and link not in got:
            st, why = prog.get(link, ("missing", ""))
            if link in custom:
                st, why = custom_group(custom[link], st, why, link in before, free)
            artist, title = names.get(link) or searchname.guess(name)
            buy.append({"name": name, "link": link, "free": free, "state": st, "why": why, "artist": artist, "title": title,
                        **({"needs": links.status(ls, link, free)} if re.match(r"https?://", free) else {})})
    if any("needs" in t for t in buy):
        check_links()
    try:
        unread = int(read("unread.txt") or 0)
    except ValueError:
        unread = 0
    roles = usb_roles()  # (your main USB by its id: usb.txt follows the name it's plugged in under)
    usb = read("usb.txt")
    history = read("history.log").splitlines()
    slsklog = read("soulseek.log").splitlines()
    slskacc = ({**slskshare.status(DIR, share_on()), "seen": dj.options(DIR)["shareSeen"]} if EDITION["downloads"]
               else {"signin": "", "on": False})
    usblog = read("usb.log").splitlines()
    safelog = read("safety.log").splitlines()
    qdir = os.path.join(DIR, "Quarantine")
    svc = playlists.service(read("playlist.txt"))
    try:  # Spotify's page shows its first 100 songs, Apple's its first 300
        info = json.loads(read(".service") or "{}")
        info = info if svc and info.get("service") == svc else {}
    except ValueError:
        info = {}
    capped = bool(info.get("capped"))
    pasted = len(playlists.pasted(DIR, read("playlist.txt").strip())) if svc == "spotify" else 0
    try:  # how far a long playlist read has got, while a sync runs
        reading = json.loads(read(".reading.json") or "null") if sync_running() else None
    except ValueError:
        reading = None
    watch_login(svc)
    return {
        "rekordboxSoon": _rb["file"],  # a song waiting for the decks' update to open in rekordbox
        "liked": liked.status(DIR), "likedOpts": liked.settings(DIR),
        "playlist": read("playlist.txt"), "service": svc, "capped": capped, "pasted": pasted,
        "missing": info.get("missing", 0), "reading": reading, "usb": usb, "unread": unread, "volumes": volumes(), "rbOpen": rb_open,
        "rbWait": waiting.view(DIR, rb_open),
        "usbPlugged": bool(usb_plugged()),  # (your main USB by its id: never another stick under its name)
        "usbLabel": next((x["label"] for x in roles["sticks"] if x["role"] == "main"), usb),  # Lexar · Main
        "usbEject": os.path.exists(os.path.join(DIR, "usb-eject.txt")),  # off unless ticked
        "usbAsk": usb_asking(),
        "usbCopy": copy, "usbResult": usb_result(usblog),
        # new tracks passed the safety check since the last copy: they go on the next time it's plugged in
        "usbBehind": bool(usb) and newer("safety-ok.tsv", ".usb-done"),
        "running": running, "phase": phase, "syncTime": sync_time(),
        "ejectAll": (eject := ejectall.status(DIR)),  # Eject all USBs: how it's going, and how it went for a while
        "keepOpen": keep_now(phase, copy, imports, eject),  # (the line up top)
        "version": VERSION, "update": _upd["behind"], "updating": updating(),
        "updateSaid": update_said(),
        "signIn": sign_in_status(browser()),
        "profile": acct.get("profile", ""), "browser": browser(),
        "playlists": acct.get("playlists", []), "saved": saved(), "problem": problem(),
        "have": have, "buy": buy, "custom": custom, "sameSong": same_song(), "scImports": imports, "watching": watching(), "fetch": fetching(), "skipped": skipped.listing(DIR, OUT), "helperRun": helper_run(), "scpl": scplaylists.counts(DIR),
        "agents": [w for w in ("claude", "codex") if agent_app(w)], "claudeInChrome": in_chrome("claude"),
        "claudeSignedIn": claude_ready(), "agentGates": dj.options(DIR)["gates"], "agent": dj.options(DIR)["helper"],
        "agentComment": {k: v for k, v in dj.options(DIR).items() if k.startswith("comment")}, "codexInChrome": in_chrome("codex"), "chrome": bool(chrome_app()), "agentUses": agent_uses(),
        "downloadTracks": download_status.rows(DIR, read("playlist.txt").strip(), have, buy, phase, read, by_link),
        "inboxWhy": {k: v.get("text", "") for k, v in freedl.load_json(DIR, freedl.WHY).items() if isinstance(v, dict)},
        "inboxFile": {k: os.path.basename(v["file"]) for k, v in freedl.load_json(DIR, freedl.WHY).items()
                      if isinstance(v, dict) and v.get("file") and os.path.exists(v["file"])},
        "justGot": [k for k, t in sorted(((k, t) for k, t in freedl.load_json(DIR, freedl.JUST).items()
                                          if isinstance(t, (int, float)) and time.time() - t < freedl.JUST_SECS),
                                         key=lambda x: -x[1])],
        # files from Downloads not kept in the last half hour (too short, too low, stopped by the safety check)
        "notKept": [{"link": k, "text": v.get("text", ""), "file": bool(v.get("file") and os.path.exists(v["file"]))}
                    for k, v in freedl.load_json(DIR, freedl.WHY).items()
                    if isinstance(v, dict) and time.time() - v.get("at", 0) < freedl.JUST_SECS],
        "soulseekReady": soulseek_ready(), "soulseekUser": _slsk["user"],
        # the last run's sign-in was turned down (soulseek.sh logs "Soulseek PROBLEM" with the reason)
        "edition": EDITION,
        "soulseekBad": slskacc["signin"] == "refused", "soulseekBlocked": slskacc["signin"] == "blocked",
        "soulseekShare": slskacc,
        "lastSoulseek": slsklog[-1] if slsklog else "",
        "lastRun": history[-1] if history else "", "lastUsb": usblog[-1] if usblog else "",
        # for the Get started list: the SoundCloud sign-in as last seen, the helper's switch, the virus scanner
        "scLogin": sc_status(svc), "scChecking": _login["busy"], "helper": os.path.exists(HELPER), "fdaName": FDA_NAME,
        "virusBusy": bool(_virus["proc"]) and _virus["proc"].poll() is None,
        "virusFailed": _virus["failed"],
        "safety": {"virusScan": bool(safety.clam()), "last": safelog[-1] if safelog else "",
                   "blocked": len(os.listdir(qdir)) if os.path.isdir(qdir) else 0},
    }


# What Full Disk Access is turned on for: Crate Helper in a git install; in the Mac app, the app itself (its jobs
# run as its children, so macOS counts them as The Crate's). The launcher says where the app is (CRATE_APP).
HELPER = (os.environ.get("CRATE_APP") or "/Applications/The Crate.app") if EDITION["app"] else \
    os.path.join(DIR, "Crate Helper.app")
APPS = {"chrome": "Google Chrome", "safari": "Safari", "brave": "Brave Browser", "edge": "Microsoft Edge",
        "firefox": "Firefox"}
_virus = {"proc": None, "failed": ""}  # the virus scanner install the Get started list started (clamav.sh)


def open_for_setup(what):
    """The Get started list's buttons: open the one place on this Mac each step needs. '' when done, else why not."""
    if what == "fda":  # the Full Disk Access list, and Crate Helper in Finder to drag into it
        subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"])
        if os.path.exists(HELPER):
            subprocess.run(["open", "-R", HELPER])
    elif what == "soundcloud":  # SoundCloud's sign-in page in the browser the sync reads
        _login.update(soon=time.time() + 300, asked=time.time())  # then check at once, and closely (watch_login)
        app = APPS.get(browser())
        if not app or subprocess.run(["open", "-a", app, "https://soundcloud.com/signin"]).returncode:
            subprocess.run(["open", "https://soundcloud.com/signin"])
    elif what == "virus":
        if not (_virus["proc"] and _virus["proc"].poll() is None):
            _virus["failed"] = ""
            with open(os.path.join(DIR, "clamav.log"), "a") as log:
                _virus["proc"] = p = subprocess.Popen(["/bin/zsh", os.path.join(DIR, "clamav.sh")], stdout=log,
                                                      stderr=subprocess.STDOUT, start_new_session=True)

            def done():
                if p.wait():
                    lines = [l for l in read("clamav.log").splitlines() if l.strip()]
                    _virus["failed"] = lines[-1] if lines else "The virus scanner didn't install."
            threading.Thread(target=done, daemon=True).start()
    else:
        return "not found"
    return ""


_eject_lock = threading.Lock()  # (/api/eject-all: one check-and-start at a time)
_dj = {"timer": None}  # the wait after a genre edit before the decks' libraries are written (several edits, one write)


def dj_change(kind, wait=0):
    """A change the decks carry (a cue, a grid, smart cues, a genre, a playlist): noted as waiting for your main USB,
    and the decks updated a minute after the last one, so a burst of edits is one run (autodecks.QUIET). Your USB
    plugged in: it goes on then; else at its next plug-in."""
    try:
        autodecks.mark(DIR, kind)
    except OSError as e:
        dj.log(DIR, f"DECKS PROBLEM: a change wasn't noted ({e!r})"[:300])
    dj_run(max(wait, autodecks.QUIET))


def pressed(uid=""):
    """The environment for a run that is your press: it writes a USB whose Syncs when plugged in is off too
    (usbroles.may_sync). Send to decks and Copy Now: every USB of yours; uid: that one USB alone (a yes or a fix for
    it). Any other run leaves that USB alone."""
    return dict(os.environ, **{usbroles.PRESS: uid or "1"})


def main_press():
    """Main's id, for a press for Main alone ("-" when it can't be read: then no off USB goes on)."""
    try:
        at = usb_plugged()
        return (usbroles.which(DIR, at)[0] if at else "") or "-"
    except (OSError, ValueError):
        return "-"


def together(*got):
    """Presses put together (dj_run's, one waiting for rekordbox to quit): True (every USB) beats one USB's id; an id
    that couldn't be read ("-") never replaces one that could. False when none."""
    got = [x for x in got if x]
    return True if True in got else next((x for x in got if x != "-"), got[0] if got else False)


def quit_then(press):
    """A fix that needs rekordbox to quit first: rekordbox_closes runs the decks with this press once it has closed."""
    _dj["after_quit"] = together(_dj.get("after_quit"), press)


def redo_later():
    """After a run: a Redo auto cues that left a song alone because it's open in the Cue Editor goes on later."""
    songs = jload(smartedit.FILE).get("songs") or {}
    if _dj.get("redo") or not any(x.get("again") is True and cueedit.is_open(DIR, r)
                                  for r, x in songs.items() if isinstance(x, dict)):
        return

    def go():
        _dj["redo"] = None
        _dj["timer"] or dj_run(0)
    _dj["redo"] = threading.Timer(cueedit.OPEN_SECS + 5, go)
    _dj["redo"].daemon = True
    _dj["redo"].start()


def dj_run(wait=0, press=False):
    """Brings the decks' libraries in step (dj.py, through autodecks.py, which notes how it went), now or after a
    quiet moment. On its own, so a page restart never stops it halfway. press: True for Send to decks (every USB of
    yours), or one USB's id for a press for it alone (a fix for Main's problem: main_press()). A run waiting already
    takes it on: your press is never lost to a later edit's quiet minute (one for every USB wins over one for one)."""
    press = together(press, _dj.get("press") if _dj["timer"] else False)
    _dj["press"] = press

    def go():
        _dj["timer"], _dj["press"] = None, False
        try:
            p = subprocess.Popen(low([sys.executable, os.path.join(DIR, "autodecks.py"), "run", DIR, OUT]),
                                 start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env=pressed(press if isinstance(press, str) else "") if press else None)
        except OSError:
            return decks_due(None)
        decks_due(p.pid)
        threading.Thread(target=lambda: (p.wait(), decks_due(None, p.pid), redo_later()), daemon=True).start()
    if _dj["timer"]:
        _dj["timer"].cancel()
    decks_due(os.getpid())
    _dj["timer"] = threading.Timer(wait, go)
    _dj["timer"].daemon = True
    _dj["timer"].start()


_tools = {"t": None, "sent": 0.0}  # the DJ tools being set up from the page (dj_tools), one at a time; sent: when
# Set it up's send after them began (starter_send), till it shows
_tools_lock = threading.RLock()  # (its check and start as one: two presses at once start one setup)
TOOLS_SAY = "The DJ tools aren't on this Mac"
TOOLS_FAILED = "The DJ tools didn't set up"  # (the SETUP line's words: its button sets them up again)


def tools_setting_up():
    """True while another dj-setup.sh holds its lock (a sync's, the installer's): it left the setup to that one.
    Younger than an hour, as dj-setup.sh itself counts it."""
    lock = os.path.join(os.environ.get("CRATE_DJ_HOME") or os.path.expanduser("~/.local/share/crate-dj"), ".setting-up")
    try:
        return os.path.isdir(lock) and time.time() - os.path.getmtime(lock) < 3600
    except OSError:
        return False


def dj_tools(after, failed=None):
    """The DJ tools set up in the background by the route install.sh and every sync take (dj-setup.sh: does nothing
    when they're there; one at a time by its own lock, so a setup already under way is waited for), its lines in
    dj.log as a sync's are, then after() once they're really there: the run they were missing for. Not there: the
    SETUP line (its button sets them up again) and failed(). False when a setup from here is already under way."""
    with _tools_lock:
        if _tools["t"] and _tools["t"].is_alive():
            return False

        def go():
            try:
                subprocess.Popen(["/bin/zsh", "-c", 'zsh "$1/dj-setup.sh" 2>&1 | sed "s/^/$(date "+%F %R")  /" >>"$1/dj.log"',
                                  "dj-setup", DIR], start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).wait(timeout=3600)
            except (OSError, subprocess.TimeoutExpired) as e:
                dj.log(DIR, f"DJ SETUP PROBLEM: it stopped ({e!r})"[:300])
            while tools_setting_up():
                time.sleep(1)
            if os.path.exists(dj.PY):
                return after()
            dj.log(DIR, "DJ SETUP PROBLEM: the DJ tools still aren't on this Mac")
            if failed:
                failed()
        _tools["t"] = threading.Thread(target=go, daemon=True)
        _tools["t"].start()
    return True


def starter_send():
    """Set it up's send once its DJ tools are there (dj_tools' after): judged from now, not from its press minutes
    ago, and busy until it shows (starter_busy: usb.sh's first steps). Nothing when Set it up moved on meanwhile."""
    if (starter.load(DIR) or {}).get("stage") != "sending":
        return
    _tools["sent"] = time.time()
    starter.update(DIR, sentAt=time.time())
    sync_fix_usb()


def starter_no_tools():
    """Set it up's DJ tools didn't set up: back to the sheet's step with that line and its button (no send)."""
    if (starter.load(DIR) or {}).get("stage") == "sending":
        starter.update(DIR, stage="check", error=TOOLS_FAILED, fix="")


def decks_due(pid, was=None):
    """Eject all USBs waits for a decks' update on its way (ejectall.busy()): PID, this app while the quiet minute
    runs, then the run itself until it ends; None: none. WAS: cleared only while it still names that run."""
    p = os.path.join(DIR, ejectall.DUE)
    try:
        if pid:
            with open(p, "w") as f:
                f.write(f"{pid}\n")
        elif was is None or ejectall._first(p) == str(was):
            os.remove(p)
    except OSError:
        pass


DECK_APPS = ("rekordbox", "Engine DJ", "Serato DJ Pro", "Serato DJ Lite")  # (their process names)


def apps_open():
    """The DJ apps open right now (pgrep, by process name)."""
    out = set()
    for a in DECK_APPS:
        try:
            if subprocess.run(["/usr/bin/pgrep", "-x", a], capture_output=True).returncode == 0:
                out.add(a)
        except OSError:
            pass
    try:  # Traktor, VirtualDJ: the ones The Crate keeps in step (otherdj.py)
        mine = {otherdj.NAMES[k] for k in otherdj.active(DIR)}
        out |= {n for n in otherdj.open_now() if n in mine} if mine else set()
    except Exception:
        pass
    return out


def apps_left():
    """The DJ apps the last sync had to leave alone because they were open (dj.log's latest line for each), and Engine
    DJ while a press waits for it to close (autodecks.hold): each is written once it's closed (rekordbox_closes)."""
    log = dj.read(DIR, "dj.log").splitlines()[-40:]
    waits = lambda *words: "rekordbox is open" in ([l for l in log if any(w in l for w in words)] or [""])[-1]
    out = ({"rekordbox"} if waits("rekordbox: ", "REKORDBOX PROBLEM") or waits('rekordbox on "', "REKORDBOX USB PROBLEM")
           else set()) | ({"Engine DJ"} if autodecks.held(DIR) else set())
    try:  # (Traktor or VirtualDJ left alone last run because it was open)
        out |= {n for n in (otherdj.NAMES[k] for k in otherdj.active(DIR))
                if f"{n} is open" in ([l for l in log if n in l] or [""])[-1]}
    except Exception:
        pass
    return out


def rekordbox_closes():
    """rekordbox's library can only be written while rekordbox is closed (rekordbox.py), and a genre you change
    in rekordbox is read back at the next run. So when rekordbox closes, the decks' libraries are brought in step
    right then, with no button; the same when Engine DJ or Serato closes (an edit made there reaches the others).
    Also at start, when the last run had to leave rekordbox alone and it's closed now, or a press waits for Engine DJ
    to close (autodecks.hold: that run writes it). While rekordbox is open with the USB in, its analysis files are
    kept whole every minute (usb_mend)."""
    was = apps_open() | apps_left()
    seen = {}
    while True:
        now = apps_open()
        try:  # a Cue Editor edit of a USB song that waited for an app to close (usbedit.py)
            usbedit.flush(DIR, bool(was - now))
        except Exception as e:
            dj.log(DIR, f"USB CUES PROBLEM: kept edits not written ({e!r})"[:300])
        try:  # a Merge of the same song twice that waited for rekordbox or Engine DJ to close (dupes.wait)
            dupes_flush()
        except Exception as e:
            dj.log(DIR, f"DUPES PROBLEM: waiting merges not done ({e!r})"[:300])
        if was - now:  # (with a fix's press that waited for rekordbox to quit, once)
            press, _dj["after_quit"] = _dj.get("after_quit") or False, False
            dj_run(5, press=press)
        elif "rekordbox" in now:
            try:
                waiting.still(DIR)  # (Restart pressed but it didn't quit: not opened again later by itself)
                usb_mend(seen)
            except Exception as e:  # never stop this watch
                dj.log(DIR, f"REKORDBOX USB PROBLEM: the minute's check stopped ({e!r})"[:300])
        was = now
        time.sleep(30)


def usb_mend(seen):
    """While rekordbox is open and the USB plugged in: once a minute after its library on the USB last changed (a
    cue set or moved there), the analysis files rekordbox 7.3 may have left broken are made whole
    (rekordbox_usb.py mend), so a song never shows blank on a deck. Only analysis files; the library waits."""
    usb = read("usb.txt")
    stick = usb_plugged()  # (your main USB by its id: another stick under its name is never mended)
    if not (stick and os.path.exists(dj.PY) and usb_ask.ready(DIR, stick) and usbroles.may_sync(DIR, stick)):
        return  # (Auto sync off: left as it is until your press)
    lib = os.path.join(stick, "PIONEER", "rekordbox", "exportLibrary.db")
    stamp = max([os.path.getmtime(f) for f in (lib, lib + "-wal") if os.path.isfile(f)] or [0])
    if not stamp or seen.get(stick) == stamp or time.time() - stamp < 60:
        return
    try:  # shared, as a backup holds it: a dj.py run starting now waits for this (dj.reading); one going: skip
        lock = decklock.acquire(os.path.join(DIR, ".dj.lock"), wait=0)  # (re-entrant, never waited on: decklock.py)
    except decklock.Busy:
        return
    try:
        job = {"usb": stick, "dir": DIR, "backups": os.path.join(DIR, "dj-backups")}
        try:
            r = subprocess.run([dj.PY, os.path.join(DIR, "rekordbox_usb.py"), "mend"], input=json.dumps(job),
                               capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            dj.log(DIR, f'ANALYSIS PROBLEM on "{usb}": the mend took over 10 minutes and was stopped')
            return
    finally:
        decklock.release(lock)
    if r.returncode:
        dj.log(DIR, f'ANALYSIS PROBLEM on "{usb}": ' + (r.stderr.strip().splitlines() or ["stopped"])[-1][:300])
        return
    try:
        got = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        got = {}
    if not got.get("later"):  # (a song changed too lately is looked at again next minute)
        seen[stick] = stamp
    if got.get("said"):  # (its own words: never taken for a full run's rekordbox line, dj_problem and rekordbox_closes)
        dj.log(DIR, f'rekordbox analysis on "{usb}": ' + got["said"])


def dj_problem(lines):
    """The newest PROBLEM line that still stands: one the same deck's later run didn't put right."""
    fine = {"ENGINE": "Engine DJ on", "REKORDBOX": "rekordbox: ", "REKORDBOX USB": 'rekordbox on "',
            "SERATO": "Serato on", "TRAKTOR": "Traktor: ", "VIRTUALDJ": "VirtualDJ: ", "ANALYSER": "listened to", "RECOGNISE": "song recognition",
            "COPY": "USB copy from", "BACKUP": "backup: ", "USB MP3": "USB MP3: ", "HEALTH": "health check: ", "ANALYSIS": 'rekordbox analysis on "',
            "SETUP": "analyser is ready"}
    health = ""  # (the health check's line is said only when no deck's own problem stands: it never hides one)
    ours = []  # (backup_name_now, asked once and only for a damaged-USB line)
    for i in range(len(lines) - 1, -1, -1):
        if "PROBLEM" in lines[i]:
            m = re.search(r"((?:REKORDBOX |USB )?[A-Z0-9]+) PROBLEM", lines[i])
            after = fine.get(m.group(1)) if m else None
            if m and m.group(1) == "BACKUP" and "looks damaged" in lines[i]:
                ours = ours or [backup_name_now()]
                if not damaged_stick(lines[i]) or damaged_stick(lines[i]) != ours[0]:
                    continue  # (about another stick, not plugged in now: never shown, and never hides an older one)
            if not (after and any(after in l and "PROBLEM" not in l for l in lines[i + 1:])):
                if m and m.group(1) == "HEALTH":
                    health = health or lines[i]
                    continue
                return lines[i]
    return health


def usb_mine():
    """[(id, path)] of your main USB and each one you keep up to date that is plugged in, Main first (by id)."""
    try:
        main = usbroles.main_in(DIR)
        out = [(usbroles.which(DIR, main)[0], main)] if main else []
        return out + [(usbroles.which(DIR, p)[0], p) for _, p in usbroles.kept(DIR)]
    except (OSError, ValueError):
        return []


def asked():
    """(id, path, state) of the stick the page asks about: the first of yours never asked yet, else the first you
    said Not now to, else Main (or the first plugged in). ("", "", "") with none."""
    sticks = [(i, at, usb_ask.state(DIR, at)) for i, at in usb_mine()]
    return min(sticks, key=lambda x: ("ask", "no").index(x[2]) if x[2] in ("ask", "no") else 2) if sticks else ("", "", "")


def usb_asking():
    """Where your USBs stand with "ask before changing a USB that has things on it" (usb_ask.py): None when none is
    plugged in; else the first one waiting for your Go ahead (Main or a kept one), or Main's own state, and for the
    question itself what would change, in numbers."""
    uid, at, s = asked()
    if not at:
        return None
    usb = os.path.basename(at)
    return (usb_ask.what(DIR, OUT, at) if s == "ask" else {"name": usb, "state": s, "content": usb_ask.content(at),
                                                         "how": usb_ask.how(DIR, at)}) | {"id": uid}


def usb_answer(yes, uid=None):
    """Your answer to "this USB has things on it: may The Crate add to it?" for the stick the page showed (uid; Main
    when none). A yes starts the copy. Returns an error line, or None."""
    uid, at = (uid, next((p for i, p in usb_mine() if i == uid), None)) if uid else asked()[:2]  # (no id: an older page's)
    if not at or not os.path.isdir(at):
        return "That drive isn't plugged in."
    on = bool(yes) and starter_ok_for(starter.load(DIR) or {}, uid)  # (before the answer: then it's allowed)
    try:
        usb_ask.answer(DIR, at, bool(yes))
    except OSError:
        return "Couldn't write on that drive. Is it locked or full?"
    if yes:  # (your yes: a press for that USB alone, so it goes on even with Syncs when plugged in off)
        if on:  # (Set it up's send waited for its own USB's OK: it goes on. Another stick's leaves it waiting)
            starter.update(DIR, stage="sending", sentAt=time.time(), error="", fix="", shutAt=0)
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True,
                         env=pressed(usbroles.which(DIR, at)[0] or "-"))
    return None


_fix = {}  # the song list's jobs started from the page (aiff.py, details.py): one of each kind at a time


def fix_start(kind, how, feed):
    """Starts one of the song list's jobs on its own (a page restart never stops it): aiff.py or details.py with the
    private Python, the ticked songs on its stdin. False while the last one of its kind is still at work."""
    if (_fix.get(kind) and _fix[kind].poll() is None) or progress("." + kind + "-progress"):
        return False
    with open(os.path.join(DIR, "dj.log"), "a") as log:
        _fix[kind] = p = subprocess.Popen(low([dj.PY, os.path.join(DIR, kind + ".py"), how, DIR, OUT]),
                                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                                          start_new_session=True)
    threading.Thread(target=lambda: p.communicate(feed.encode()), daemon=True).start()
    return True


_review = {"proc": None}  # Check new downloads: a "Tidy all" at work on its own


def review_rel(v):
    """A song's name inside the music folder, as the page sends it (never a way out of it)."""
    return v if isinstance(v, str) and v and not v.startswith("/") and ".." not in v.split("/") else ""


def review_list():
    """Check new downloads (review.py): the files that may be another song than the playlist's, and the names to tidy
    to the playlist's own."""
    p = _review["proc"]
    busy = bool(p and p.poll() is None)
    if not os.path.exists(dj.PY):
        return {"wrong": [], "tidy": [], "done": [], "busy": busy}
    try:
        r = subprocess.run([dj.PY, os.path.join(DIR, "review.py"), "list", DIR, OUT],
                           capture_output=True, text=True, timeout=120)
        got = json.loads(r.stdout) if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError):
        got = None
    if not isinstance(got, dict):
        return {"wrong": [], "tidy": [], "done": [], "busy": busy, "error": "The new downloads couldn't be checked "
                "just now. The next sync tries again."}
    return {**got, "busy": busy}


def review_post(body):
    """Check new downloads' buttons: Tidy (the ticked songs, or "all") takes the playlist's name, on its own; It's the
    right song (keep), Keep this name (asis) and Undo answer at once. None when done, else what to say."""
    if not os.path.exists(dj.PY):
        return "The DJ tools aren't set up on this Mac yet."
    tool = os.path.join(DIR, "review.py")
    if "tidy" in body:
        t = body["tidy"]
        rels = [] if t == "all" else [r for r in map(review_rel, t if isinstance(t, list) else []) if r]
        if t != "all" and not rels:
            return "Pick the songs first."
        p = _review["proc"]
        if p and p.poll() is None:
            return "Still tidying the last ones. Try again when it's done."
        with open(os.path.join(DIR, "dj.log"), "a") as log:
            _review["proc"] = p = subprocess.Popen([dj.PY, tool, "tidy", DIR, OUT, *rels[:500]], stdin=subprocess.DEVNULL,
                                                   stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
        threading.Thread(target=lambda: (p.wait(), follow()), daemon=True).start()
        return None
    how = next((k for k in ("keep", "asis", "undo") if k in body), "")
    rel = review_rel(body.get(how))
    if not rel:
        return "That song isn't in your library any more."
    try:
        r = subprocess.run([dj.PY, tool, how, DIR, OUT, rel], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return "That took too long. Try again in a moment."
    if r.returncode:
        return (r.stderr.strip().splitlines() or ["That song isn't in your library any more."])[-1][:200]
    return follow() if how == "undo" else None


def progress(name):
    """A job's own note while it runs ("done<TAB>of<TAB>its pid": aiff.py, details.py): [done, of], else None."""
    try:
        done, of, pid = read(name).split("\t")
        os.kill(int(pid), 0)
        return [int(done), int(of)]
    except (ValueError, OSError):
        return None


def on_usb(at, plugged):
    """The names in The Crate's folder on the chosen USB, however the drive spells them (None: not plugged in)."""
    try:
        return set(layout.where(place.folder(at))) if plugged else None  # (in any of its folders)
    except OSError:
        return set()


def fix_song(rel, lacks, det, back, left, on):
    """What the song list's filters go by, for one song: only what is so, to keep the page's load small."""
    d, out = det.get(rel) or {}, {}
    if lacks.get(rel):
        out["lacks"] = lacks[rel]
    if d.get("ask"):
        out["ask"] = [{k: c.get(k) for k in ("title", "artist", "album", "year", "genre", "cover", "source") if c.get(k)}
                      for c in d["ask"][:3]]
    elif d.get("looked") and lacks.get(rel):
        out["none"] = True  # looked up, nothing sure enough to offer
    if d.get("undoable"):
        out["filled"] = sorted({f["field"] for f in d["filled"]})
    if rel in back:
        out["back"] = True
    if rel in left:
        out["left"] = left[rel]
    if on is not None:
        out["usb"] = unicodedata.normalize("NFC", rel).casefold() in on if os.sep not in rel else \
            os.path.isfile(os.path.join(place.folder(os.path.join(os.environ.get("VOLUMES") or "/Volumes", read("usb.txt"))), rel))
    return out


def health_state():
    """The last health check (health.py): its counts and what is still broken, for the card on /dj."""
    try:
        with open(os.path.join(DIR, "health.json")) as f:
            h = json.load(f)
    except (OSError, ValueError):
        return None
    left = [i for i in h.get("items") or [] if i.get("fix") != "fixed"]
    n = h.get("left", len(left) + (h.get("more") or 0))
    import health
    import rebuild
    return {k: h.get(k) for k in ("at", "usb", "readOnly", "counts", "parts", "gig", "songs", "fixedSongs", "damaged",
                                  "prompt")} | \
        {"items": left[:30], "more": max(0, n - min(len(left), 30)), "labels": labels_now(health.ACTS),
         "rebuild": rebuild.state(DIR) or None, "rebuilding": rebuilding(),
         "cut": os.path.exists(os.path.join(DIR, usb_ask.REBUILD_HOLD, usb_ask.REBUILD_GOING))}  # (a rebuild cut short)


def labels_now(acts):
    """The health card's button words, saying so when a press will ask rekordbox to quit (health_fix)."""
    if not any(i in acts for i in ("clear", "mac", "quit")) or not rb_running():
        return acts
    return acts | {"clear": "Quit rekordbox and take them out", "mac": "Quit rekordbox and put the Mac's copy there"}


def health_fix(body):
    """Puts right every problem the last health check listed (or the one at body["where"]), each the one way it can be
    (health.ACTS): rows of songs gone for good leave rekordbox on this Mac (dj.forget: backed up, only while the file
    is still nowhere), a good copy is looked for (as Get a good copy), a waiting copy is used (as Use it anyway), a
    fetched copy that won't play goes to the Trash and is looked for anew (as Wrong or bad file), the Mac's good copy
    replaces a USB copy of his (health.agree: done by the next check), a damaged USB library gets its last good backup
    (backup.py restore: what is on the USB backed up first), rekordbox opens for its own Restore library. What only a
    closed rekordbox can take waits for it, and it is asked to quit as Cmd+Q would; else the deck run, and the health
    check after it, starts now. Each item then says it is on its way, so the banner goes at once."""
    import health, swap
    try:
        with open(os.path.join(DIR, "health.json")) as f:
            h = json.load(f)
    except (OSError, ValueError):
        return "Nothing to put right."
    where = body.get("where")
    items = [i for i in h.get("items") or [] if i.get("fix") != "fixed" and i.get("act") not in (None, "", "wait")
             and i.get("act") != "goahead" and (not where or i.get("where") == where)
             and (where or i.get("act") not in ("rebuild", "newusb")) and i.get("act") != "twins"]  # (by their own button)
    # (the USB's Go ahead has its own card; "shop", a song with no good copy anywhere, is the page's Bandcamp search,
    # opened by the page itself as the button is pressed: here it is only marked done, so the banner goes)
    if not items:
        return "Nothing to put right any more."
    if all(i["act"] == "shop" for i in items):
        for i in items:
            i["fix"], i["act"] = "yours", "wait"
            i["do"] = "Its search on Bandcamp opened: a copy you buy there comes in from Downloads by itself."
        h["acts"] = health.acts([i for i in h.get("items") or [] if i.get("fix") != "fixed" and i.get("act")
                                 and i["act"] != "wait"])
        health.write(os.path.join(DIR, "health.json"), h)
        return None
    items = [i for i in items if i["act"] != "shop"]
    quit, search, said = False, False, []
    for i in items:
        a, w = i["act"], i["where"]
        if a == "clear":
            if not os.path.exists(w):
                dj.forget(DIR, w)
            quit = True
        elif a == "get":
            p = song_path(i.get("file", ""))
            if not p or not soulseek_ready():
                said.append("Sign in to Soulseek on The Crate's main page first: that's where good copies come from."
                            if p else "")
                continue
            if not health.want_good(DIR, OUT, p):
                continue
            search = True
        elif a == "swap":
            if not swap.allow(DIR, i.get("swap", "")):
                continue
            search = True
        elif a == "bad":
            went = soulseek.bad(DIR, SLSK, i.get("file", ""), YTDLP)
            if not went or isinstance(went, str):
                said.append(went or "")
                continue
            better_back(i.get("file", ""))
            search = True
        elif a == "mac":
            health.agree(DIR, w)
            quit = True
        elif a == "repair":
            err = repair_usb(w, h.get("usb") or "")
            if err:
                said.append(err)
                continue
        elif a in ("rbrestore", "rbopen"):
            rb = rekordbox_app()
            if not rb:
                said.append("rekordbox isn't on this Mac.")
                continue
            subprocess.Popen(["/usr/bin/open", "-a", rb], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        elif a == "quit":
            quit = True
        elif a == "rebuild":  # (its check only: the erase waits for the confirm button)
            err = rebuild_start()
            if err:
                said.append(err)
                continue
            i["fix"], i["act"], i["do"] = "fixable", "wait", "Checking the USB first: nothing on it is changed yet."
            i["own"] = True  # (its own run, rebuild.py: no deck run for it)
            continue
        elif a == "newusb":  # (the page opens New USB itself: everything onto a new stick)
            said.append("Plug in the new USB, then press New USB under Backup & repair.")
            continue
        i["fix"], i["act"] = "fixable", "wait"
        i["do"] = "On its way: rekordbox is asked to quit, then The Crate puts it right." if a in (
            "quit", "clear", "mac") and rb_running() else i.get("do") or "On its way." if a in (
            "rbrestore", "rbopen") else "On its way."
    done = [i for i in items if i.get("act") == "wait"]
    alone = [i.pop("own", False) for i in done]
    if not done:
        return next((x for x in said if x), "That can't be put right from here.")
    h["acts"] = health.acts([i for i in h.get("items") or [] if i.get("fix") != "fixed" and i.get("act")
                             and i["act"] != "wait"])
    health.write(os.path.join(DIR, "health.json"), h)
    if all(alone):
        return None
    if quit and rb_running():  # (rekordbox_closes runs the decks and the check once it has closed)
        quit_then(main_press())  # (your press: it reaches Main even with its Syncs when plugged in off)
        dj_post("/api/dj/rekordbox-quit", {})  # (as the Quit rekordbox banner: rekordbox_closes runs the rest)
    else:
        dj_run(0, press=main_press())  # (your press: it reaches Main even with its Syncs when plugged in off)
    if search:
        search_again()
    return None


def repair_usb(where="", checked=None, name=None):
    """Put back the last good backup of the chosen USB's libraries (backup.py restore, what is there now backed up
    first), only onto that very stick: plugged in, the one the health check looked at (checked) and, for a health
    item, holding the library that failed (where). The backups are the ones kept for this stick (backup.named(): its
    own name or the one it had before), never another USB's of the same name. NAME: the damaged-USB alert's stick
    (damaged_stick()): refused unless it is your main USB plugged in now, by the stick itself (backup_name_now())."""
    usb = read("usb.txt").strip()
    at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb) if usb else ""
    if not at or not os.path.isdir(at):
        return "Plug the USB in first: its libraries are put back only onto it."
    if name is not None and (not name or name != backup_name_now()):
        return "That was about another USB: plug that one in, and nothing on this one is changed."
    if (checked is not None and checked != usb) or (where and not os.path.realpath(where).startswith(
            os.path.realpath(at) + os.sep)):
        return "That was found on another USB: plug that one in and check again."
    got = backup.status(DIR, at)
    mine = name or got["mine"]
    # (the same backup the page's own button puts back: the one kept for this repair when it was first seen damaged
    # (backup.py's "repair": a later backup that looked sound may hold libraries the copy made anew, without your cues),
    # else the newest good one with a library or songs in it, else the newest good one)
    st = next((st for st in got["sticks"] if st["name"] == mine), None) or {}
    oks = [x for x in st.get("snaps") or () if x.get("ok")]
    pin = (st.get("repair") or {}).get("day") if isinstance(st.get("repair"), dict) else None
    snap = next((x for x in oks if pin and x["id"] == pin), None) or \
        next((x for x in oks if x.get("libs") or x.get("songs")), None) or (oks[0] if oks else None)
    return dj_post("/api/dj/backup", {"restore": {"name": mine, "day": snap["id"]}}) if snap else \
        "There is no good backup of this USB on this Mac to put back."


DAMAGED = re.compile(r'BACKUP PROBLEM: "(.+?)" looks damaged')


def damaged_stick(line):
    """The USB a "looks damaged" line from backup.py is about: the name its backups are kept under, else ""."""
    m = DAMAGED.search(line or "")
    return m.group(1) if m else ""


def backup_name_now():
    """The name the backups of your main USB, plugged in now, are kept under (backup.named(): known by the stick
    itself), else "". A damaged-USB alert shows, and its button works, only for that stick."""
    at = usb_plugged()
    try:
        if not at:
            return ""
        name = backup.named(DIR, at)
        # (a stick with no id of The Crate's on it yet goes by its name, and a name is no proof: one another stick's
        # backups are kept under (by that stick's id) may be that other one's alert. Nothing is offered then)
        if not usb_ask.mark(at) and any(backup.key(v) == backup.key(name) for v in backup.names(DIR)["ids"].values()):
            return ""
        return name
    except (OSError, ValueError):
        return ""


def rb_dead():
    """Rows in rekordbox on this Mac whose song is gone for good (rekordbox.py's list, dj.dead()): the first 30 by
    name, how many in all, and how many the page's Clear has queued to go (Undo takes them back until then)."""
    rows, queued = dj.dead(DIR), dj.cleared(DIR)
    if not rows and not queued:
        return None
    return {"rows": [{"title": r.get("title") or os.path.splitext(os.path.basename(r["path"]))[0],
                      "artist": r.get("artist") or ""} for r in rows[:30]], "n": len(rows), "queued": queued}


def grid_check(at, plugged):
    """The self-check of the beat grids on the USB (gridedit.check, after each run): how many songs aren't on the
    same beat in every app on the USB plugged in now (at), and how many were moved by hand in two apps."""
    c = gridedit._read(DIR, gridedit.CHECK)
    here = plugged and bool(at) and str(c.get("usb") or "").rstrip("/") == at.rstrip("/")
    return {"differ": len(c.get("differ") or []) if here else 0, "both": len(c.get("both") or []),
            "analyse": len(c.get("analyse") or []) if here else 0}


def dupes_now(lib, sm):
    """The Duplicates list (dupes.py): the Mac's pairs, then the USB's own from the last health check."""
    import dupes
    try:
        with open(os.path.join(DIR, "health.json")) as f:
            usb = json.load(f).get("items") or []
    except (OSError, ValueError, AttributeError):
        usb = []
    try:
        two, eng = twins_now(), engine_copies()
        if two and eng:  # (Engine DJ's copy that row makes one in every library: not listed a second time)
            its = {*two["extras"], *(x for _, x in two["cut"])}
            eng = (eng[0], [c for c in eng[1] if "/" + c["deck_file"] not in its])
        return dupes.groups(DIR, OUT, lib, sm, usb if isinstance(usb, list) else [], engine=eng) + (
            [{"id": "twins", "where": "twins"} |
             {k: two[k] for k in ("n", "names", "extras", "left", "cut", "undo", "bytes", "usb", "sure")}] if two else [])
    except Exception as e:  # (one list never takes the page down: the log says why)
        log_line(f"DUPES PROBLEM: {type(e).__name__}: {e}")
        return []


_twins_seen = {"key": None, "got": None}


def twins_now():
    """The songs your main USB has twice (usb_twins.view, from the last USB check), read again once that changed; None without the USB."""
    import usb_twins
    usb = usb_plugged()
    try:
        key = (usb, os.stat(os.path.join(DIR, usb_twins.FILE)).st_mtime_ns, int(time.time() // 60)) if usb else None
    except OSError:
        key = None
    if _twins_seen["key"] != key:
        _twins_seen.update(key=key, got=usb_twins.view(DIR, usb) if key else None)
    return _twins_seen["got"]


def twins_post(how, shown=None):
    """The Duplicates list's row for those: Merge and its Undo ("merge", "undo") in the background, in the analyser's
    Python (usb_twins.py holds the decks' libraries itself), the progress on the page (dupesJob); × Keep both ("no")
    and its Undo ("unno") at once. shown: the row as the page had it when Merge was confirmed ({"usb", "sure"}):
    nothing else is touched."""
    import usb_twins
    usb, there = usb_plugged(), decks_open(DECK_APPS)
    if how not in ("merge", "undo", "no", "unno"):
        return "Nothing to do."
    if not usb:
        return "Plug in your USB first."
    if how in ("no", "unno"):
        return usb_twins.keep_both(DIR, usb, how == "no")
    shown = {"usb": str((shown or {}).get("usb") or ""), "sure": [str(x) for x in (shown or {}).get("sure") or ()]}
    if how == "merge" and not (shown["usb"] and shown["sure"]):
        return "The list changed. Look at it again."
    if there:
        return f"Quit {there} first, then press it again."
    if not os.path.exists(dj.PY):
        return "The DJ tools aren't set up on this Mac yet."
    if dj.busy(DIR) or _dupes_job.get("running"):
        return BUSY
    with open(os.path.join(DIR, "dj.log"), "a") as log:
        p = subprocess.Popen([dj.PY, os.path.join(DIR, "usb_twins.py"), how, DIR, usb], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
    try:
        with p.stdin:
            json.dump(shown, p.stdin)
    except OSError:  # (it stopped at once: said below)
        pass
    _dupes_job.clear()
    _dupes_job.update(running=True, done=0, of=0, n=0, left="", back=how == "undo")

    def follow_it():
        got = {}
        for line in p.stdout:
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if "done" in got:
                _dupes_job.update(done=got["done"], of=got["of"])
        p.wait()
        why = got.get("why", "it stopped partway") if "n" in got else "it stopped partway"
        left = [f"{a} ({w})" for a, w in got.get("left") or []]
        if why:
            log_line(f"DUPES PROBLEM: songs twice on the USB: {why}"[:300])
        _dupes_job.update(running=False, n=got.get("n", 0), gone=got.get("gone", 0), at=time.time(), why=why,
                          left="; ".join(left[:4]) + ("…" if len(left) > 4 else ""))
    threading.Thread(target=follow_it, daemon=True).start()
    return None


_engine_seen = {"key": None, "found": []}


def engine_copies():
    """(your main USB, the songs its Engine library lists twice: engine.copies_of), read again only once that library
    changed, and never while a run writes it; None without the USB or its library."""
    import engine
    usb = usb_plugged()
    db = engine.db_path(usb) if usb else ""
    try:
        key = (usb, *[(st.st_mtime_ns, st.st_size) for st in map(os.stat, [db] + [db + "-wal"] * os.path.exists(db + "-wal"))])
    except OSError:
        return None
    if _engine_seen["key"] != key and not dj.busy(DIR):
        try:
            _engine_seen.update(key=key, found=engine.copies_of(usb))
        except Exception as e:  # (read again next time: the log says why)
            log_line(f"DUPES PROBLEM: Engine DJ's library not read ({type(e).__name__}: {e})"[:300])
            return None
    return (usb, _engine_seen["found"]) if (_engine_seen["key"] or ("",))[0] == usb else None


_dupes_job = {}  # Merge all safe ones: {"running", "done", "of", "n", "left"} (dupes_merging)
BUSY = "The Crate is updating your songs: try again once it's done."


def decks_open(which=("rekordbox", "Engine DJ")):
    """rekordbox or Engine DJ, when open: a merge waits for it to close (dupes.wait). which: ask about these."""
    return next((a for a in which if a in apps_open()), "")


def dupes_locked(work, follow=True):
    """work() with the decks' libraries held (.dj.lock, as a run does), the decks following when it changed
    something (follow): its answer, or BUSY when a run has them."""
    try:
        lock = decklock.acquire(os.path.join(DIR, ".dj.lock"), exclusive=True, wait=0, what="Merging duplicates")
    except decklock.Busy:
        return BUSY
    try:
        said = work()
    finally:
        decklock.release(lock)
    if not said and follow:
        dj_run()  # (the decks follow)
    return said


def dupes_merging(work, pairs):
    """Merge all safe ones in the background, the decks' libraries held: work(step) -> (merged, left), its progress
    on the page (dupesJob). "" once started, else why not."""
    got, said = threading.Event(), []

    def go():
        try:
            lock = decklock.acquire(os.path.join(DIR, ".dj.lock"), exclusive=True, wait=0, what="Merging duplicates")
        except decklock.Busy:
            said.append(BUSY)
            got.set()
            return
        _dupes_job.clear()
        _dupes_job.update(running=True, done=0, of=pairs, n=0, left="")
        got.set()
        n = 0
        try:
            n, left = work(lambda i, of: _dupes_job.update(done=i, of=of))
            _dupes_job.update(running=False, n=n, at=time.time(), left="; ".join(f"{a} ({why})" for a, why in left[:4])
                              + ("…" if len(left) > 4 else ""))
        except Exception as e:  # (never silent: the log and the page say it stopped)
            log_line(f"DUPES PROBLEM: merging stopped: {type(e).__name__}: {e}"[:300])
            _dupes_job.update(running=False, at=time.time(), left=f"stopped ({type(e).__name__})")
        finally:
            decklock.release(lock)
        if n:
            dj_run()  # (the decks follow)
    threading.Thread(target=go, daemon=True).start()
    got.wait(5)
    return said[0] if said else ""


def dupes_flush():
    """The merges and Undos asked for while rekordbox or Engine DJ was open, now they're closed (rekordbox_closes)."""
    import dupes
    if not dupes.waiting(DIR) or decks_open() or dj.busy(DIR):
        return
    lib = dj.library(DIR, OUT)
    dupes_locked(lambda: "" if dupes.flush(DIR, OUT, lib, say=log_line, open_now=decks_open,
                                           engine_do=lambda w: dupes_engine_do(w, lib))[0] else "none")


def dupes_engine_do(w, lib):
    """One of Engine DJ's copies that waited for it to close (dupes.flush): merged, or put back, now, on the USB it
    was asked on ("" once done, else why); None while that USB isn't in (it waits on)."""
    import dupes
    usb = usb_plugged()
    if not usb or os.path.basename(usb.rstrip("/")) != (w.get("engine") or {}).get("label"):
        return None
    if w.get("undo"):
        return dupes.engine_unmerge(DIR, usb, w["gone"])
    n, left = dupes.engine_merge(DIR, OUT, lib, usb, [[w["keep"], w["gone"], w.get("seen")]], smartedit.view(DIR))
    return "" if n else (left[0][1] if left else dupes.CHANGED)


def dupes_engine_post(body):
    """Engine DJ's copies in the Duplicates list (dupes.py: engine), {"engine": [The Crate's file, Engine DJ's]}
    with merge (and seen), no, unno or undo. Only on your main USB; while Engine DJ is open a merge or Undo waits for
    it to close (dupes.wait), nothing written."""
    import dupes
    e = body.get("engine")
    two = [str(x) for x in e][:2] if isinstance(e, list) and len(e) >= 2 and e[1] else None
    if not two:
        return "Nothing to do."
    if body.get("no"):  # × Keep both
        dupes.engine_apart(DIR, two[1])
        return None
    if body.get("unno"):
        return dupes.engine_unapart(DIR, two[1]) or None
    usb = usb_plugged()
    if not usb:
        return "Plug in your USB first."
    if dj.busy(DIR):
        return BUSY
    label, there = os.path.basename(usb.rstrip("/")), "Engine DJ" in apps_open()
    if body.get("undo"):
        m = dupes.engine_merged(DIR).get(two[1])
        if not m:
            return "That copy wasn't merged."
        if there:
            dupes.wait(DIR, m["keep"], two[1], "Engine DJ", undo=True, engine={"lib": m["lib"], "label": m["label"]})
            return None
        return dupes_locked(lambda: dupes.engine_unmerge(DIR, usb, two[1]), follow=False) or None
    if body.get("merge"):
        lib = dj.library(DIR, OUT)
        g = next((g for g in dupes_now(lib, smartedit.view(DIR)) if g["where"] == "engine" and g["gone"] == two[1]),
                 None)
        if g is None or g["keep"] != two[0]:
            return "Engine DJ doesn't list those two twice any more."
        if body.get("seen") and str(body["seen"]) != g["seen"]:
            return dupes.CHANGED
        if there:
            dupes.wait(DIR, g["keep"], g["gone"], "Engine DJ", seen=g["seen"],
                       engine={"deck": g["deck"], "crate": g["crate"], "lib": g["lib"], "label": label})
            return None
        def work():
            n, left = dupes.engine_merge(DIR, OUT, lib, usb, [[g["keep"], g["gone"], g["seen"]]], smartedit.view(DIR))
            return "" if n else (left[0][1] if left else dupes.CHANGED)
        return dupes_locked(work, follow=False) or None
    return "Nothing to do."


_energy = {"at": 0.0}


def energy_soon(lib):
    """Songs not rated yet get their energy (energy.py, on its own), when no run has started it in the last ten
    minutes and no DJ app is open: the first look after an update too. Only for the app's own folder, never a
    test's scratch one."""
    here = os.path.dirname(os.path.abspath(__file__))
    if time.time() - _energy["at"] < 600 or os.path.realpath(DIR) != os.path.realpath(here) or \
            os.environ.get("CRATE_NO_HEALTH"):
        return
    _energy["at"] = time.time()
    try:
        if energy.dj_open():  # (never while you DJ: looked at again in a minute, so it starts soon after you close it)
            _energy["at"] -= 540
            return
        energy.start(DIR, OUT, [s["rel"] for s in lib], dj.PY, os.path.join(DIR, "dj.log"))
    except Exception as e:
        dj.log(DIR, f"ENERGY PROBLEM: {e!r}"[:300])


def dj_state():
    """Everything the DJ library page shows: each track with its tempo, key and genres, the genre list, and where
    the decks' libraries stand."""
    rb_open = rb_running()
    g = genres.load(DIR)
    lib = dj.library(DIR, OUT)
    looked = {r[6] for r in friend.wanted(DIR)}  # songs a better copy is being looked for
    oks = okmark.rels(DIR)  # songs you marked OK: not called below gig quality
    redo_at = redo_key()  # (before the files it's about are read: a change made since is counted at the next look)
    sm = smartedit.view(DIR)  # smart cues, with your edits not yet run already in
    smart = {r for r, x in sm["songs"].items() if isinstance(x, dict) and x.get("points") and smartedit.placed(x)}
    songs = [{"key": s["key"], "title": s["title"], "artist": s["artist"], "bpm": s["bpm"], "tone": s["musical_key"],
              "bpmFrom": tempo.SOURCES.get(s["bpm_from"], ""),
              "check": round(float(s.get("bpm3") or s.get("own_bpm") or 0), 1) if s.get("check") else 0,
              "genres": s["genres"], "from": s["from"], "heard": s["heard"], "playlist": s["playlist"],
              "sounds": s["sounds_like"], "file": s["rel"], "kbps": kbps_of(s), "low": low_song(s) and s["rel"] not in oks, "ok": s["rel"] in oks,
              "smart": s["rel"] in smart, "lists": s["lists"], "friend": s["friend"], "better": s["rel"] in looked,
              "kind": os.path.splitext(s["rel"])[1][1:].upper(),
              "liked": "liked" in s, "apart": bool(s.get("apart")), "guess": s.get("guess") or [],
              "energy": s.get("energy") or 0, "energyMine": bool(s.get("energy_yours"))} for s in lib]
    energy_soon(lib)
    log = read("dj.log").splitlines()
    roles = usb_roles()  # (your main USB by its id: usb.txt follows the name it's plugged in under)
    usb = read("usb.txt")
    main = usb_plugged()  # your main USB by its id: another stick under its name is not it
    at, plugged = main or os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb), bool(main)
    rec, lacks, det, back, on = aiff.load(DIR), details.have(DIR), details.status(DIR), aiff.undoable(DIR), on_usb(at, plugged)
    lossy = mp3.undoable(DIR)  # now a 320 MP3, its lossless original kept in iCloud (mp3.py)
    turn = to_convert(rec)
    for s in songs:
        s.update(fix_song(s["file"], lacks, det, back, rec["skip"], on))
        if turn(s["file"]):
            s["convert"] = True  # still to become what "Lossless songs become" says
        if s["file"] in lossy:
            s["mp3back"] = True
        if club.deep(os.path.join(OUT, s["file"])):
            s["deep"] = True  # 32-bit: no club deck plays it; its row offers a 24-bit copy
    import dupes
    pairs, back = twins.asks(DIR), twins.undoable(DIR)
    later = {w["keep"]: w.get("for") or "rekordbox" for w in dupes.waiting(DIR) if w.get("undo") and not w.get("engine")}
    for s in songs:  # the same song twice: a question on both rows, or the Undo of one made earlier (twins.py)
        if s["file"] in pairs:
            s["twin"] = pairs[s["file"]]
        if s["file"] in back:
            s["merged"], emptied = back[s["file"]]
            if emptied:
                s["emptied"] = True  # (its file was emptied from the Trash: Undo can't bring it back)
            if s["file"] in later:
                s["unmerge"] = later[s["file"]]  # (Undo pressed while a deck was open: done once it closes)
    usb_in = usb_plugged()
    if usb_in:  # one of Engine DJ's copies folded into this song on the USB in now: its Undo (dupes.engine_merged)
        import engine as _eng
        label, kept = os.path.basename(usb_in.rstrip("/")), set(_eng._merged(DIR))
        folded = {m["lib"]: (g, m) for g, m in dupes.engine_merged(DIR, kept).items() if m["label"] == label}
        elater = {w["gone"]: w for w in dupes.waiting(DIR) if w.get("undo") and w.get("engine")}
        for s in songs:
            if s["file"] in folded:
                g, m = folded[s["file"]]
                s["enmerged"] = [m["keep"], g]
                if g in elater:
                    s["unmerge"], s["unwait"] = "Engine DJ", [m["keep"], g]
    kept = [r for r in gridedit.history(DIR) if r.get("why") == "older"]
    olds = {k.get("rel") for k in kept}
    for s in songs:  # an old rekordbox row's beat grid, kept when the row was folded into the song (its ⋯ menu)
        r = gridedit.older(DIR, s["file"], kept) if s["file"] in olds else None
        if r:
            s["older"] = {"from": os.path.basename(r.get("from") or ""), "use": bool(r.get("bpm"))}
    off = naming.status(DIR, OUT, lib)  # a title and artist that look mixed up, or that The Crate put right
    for s in songs:
        if s["file"] in off:
            s["name"] = off[s["file"]]
    # Remove from USB / Remove from Mac (removed.py): a song kept on one side only says which, and a song now only on
    # the USB is still listed (its menu: Undo, or Delete everywhere)
    away = removed.off_usb(DIR)
    for s in songs:
        if unicodedata.normalize("NFC", s["file"]) in away:
            s["only"] = "mac"
    for k in removed.kept(DIR):
        if on is not None and not (unicodedata.normalize("NFC", k["rel"]).casefold() in on if os.sep not in k["rel"]
                                   else os.path.isfile(os.path.join(place.folder(at), k.get("at") or k["rel"]))):
            continue  # the USB is in and hasn't got it (never copied, or gone since): it's nowhere, so not listed
        songs.append({"key": k.get("key", ""), "title": k.get("title", ""), "artist": k.get("artist", ""),
                      "bpm": k.get("bpm"), "tone": k.get("musical_key", ""), "genres": k.get("genres") or [],
                      "file": k["rel"], "kind": os.path.splitext(k["rel"])[1][1:].upper(), "lists": [], "only": "usb"})
    gone = {}
    for r in removed.load(DIR):  # one Undo per press, newest first
        b = gone.setdefault(r["id"], {"id": r["id"], "where": r["where"], "n": 0, "name": r.get("name", ""), "when": r.get("when", "")})
        b["n"] += 1
    last = lambda *words: last_line(log, *words)
    out = {"songs": songs, "list": g["list"], "words": g.get("words", {}), "waiting": bool(_dj["timer"]), "busy": dj.busy(DIR),
           "tags": tags.view(DIR),  # your tags (tags.py): the tag bar, each song's chips
           "dupes": dupes_now(lib, sm),  # the same song twice, as one list (dupes.py): the Duplicates pill
           "dupesJob": dict(_dupes_job) if _dupes_job.get("running") or time.time() - _dupes_job.get("at", 0) < 600
           else None,  # Merge all safe ones: while it runs, and what it did for a while after
            "rekordboxSoon": _rb["file"],
            "analyser": os.path.exists(dj.PY), "usb": usb, "usbIn": plugged, "usbAsk": usb_asking(),
            "sticks": roles["sticks"], "newUsb": [dict(x, line=usbroles.new_line(x, roles["main"])) for x in roles["new"]],
            "decks": autodecks.status(DIR, plugged, next((x["label"] for x in roles["sticks"] if x["role"] == "main" and x["clash"]), usb),
                                      new_songs=bool(usb) and newer("safety-ok.tsv", ".usb-done"),  # (as usbBehind)
                                      auto=next((x.get("auto", True) for x in roles["sticks"] if x["role"] == "main"), True)),
            "fix": {"auto": rec["auto"], "autoDetails": details.load(DIR)["auto"],
                    "aiff": progress(".aiff-progress"), "details": progress(".details-progress"),
                    "energy": energy.status(DIR),
                    "mp3": mp3.load(DIR)["on"], "to": lossless_to(rec), "mp3Busy": progress(".mp3-progress") or (mp3tools.busy() and [0, 0]) or None,
                    "mp3Tools": mp3tools.busy(),  # the first time: ffmpeg and LAME being fetched
                    "lastMp3": next((l for l in reversed(log[-40:]) if ("MP3: " in l or "MP3 PROBLEM" in l) and "USB MP3" not in l), ""),
                    "usbMp3": progress(".usb-mp3-progress"), "lastUsbMp3": last("USB MP3: ", "USB MP3 PROBLEM"),
                    "naming": progress(".naming-progress"), "lastNames": last("names: ", "NAMES PROBLEM"),
                    "lastAiff": last("AIFF: ", "AIFF PROBLEM"), "lastDetails": last("details: ", "DETAILS PROBLEM"),
                    "lastCues": last("cues: ", "cues put back: ", "CUES PROBLEM"),
                    "cuesNote": read("cues-unmapped.txt").splitlines()[:6], "smart": smart_counts(sm), "redo": redo_state(sm, {s["rel"] for s in lib}),
                    "older": redo_older(sm, {s["rel"] for s in lib}, redo_at),
                    "smartBoth": 0 if sm.get("bothAsked") else len([r for r in sm.get("both") or [] if r in smart])},
            "layout": layout.load(DIR), "oneCopy": one_copy(at, plugged),
            "place": place.status(at if plugged else "", DIR), "rbApp": bool(rekordbox_app()), "rbOpen": rb_open,
            "rbWait": waiting.view(DIR, rb_open),
            "options": dj.options(DIR), "learn": learn_state(), "cloud": cloud.status(DIR),
            "grids": grid_check(at, plugged), "energyOld": energy.asked(DIR),
            "removed": sorted(gone.values(), key=lambda b: b["id"], reverse=True)[:30],
            "ignored": [{"id": ignore.ident(r), "name": r.get("name") or r.get("link"), "link": r.get("link", ""),
                         "when": r.get("when", "")} for r in reversed(ignore.load(DIR))], "likedName": liked.folder(DIR) or liked.DEFAULTS["folder"],
            "recognise": bool(recognise.key(DIR)), "club": club.check([s["rel"] for s in lib], at, plugged, usb, club.kept(DIR, usb), OUT),
            "lastRecognise": last("song recognition", "RECOGNISE PROBLEM"),
            "engine": plugged and os.path.isfile(os.path.join(at, "Engine Library", "Database2", "m.db")),
            "rekordbox": os.path.isfile(os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")),
            "lastEngine": last("Engine DJ on") or last("ENGINE PROBLEM"),
            "lastRekordbox": last("rekordbox: ") or last("REKORDBOX PROBLEM"),
            "lastRekordboxUsb": last('rekordbox on "', "REKORDBOX USB PROBLEM"),
            "lastSerato": last("Serato on", "SERATO PROBLEM"),
            "otherDj": [dict(a, last=last(a["name"] + ": ", a["name"].upper() + " PROBLEM")) for a in otherdj.status(DIR)],
            # another USB with songs on it: the page asks what's on each (/api/dj/usbs) only when this list changes
            "backup": {**backup.status(DIR, at if usb else ""), "last": last("backup: ", "BACKUP PROBLEM")},
            "health": health_state(), "rbDead": rb_dead(), "usbCopy": usb_copy(),
            "others": friend.plugged_in(DIR), "copy": friend.progress(DIR), "lastFriend": last("USB copy from", "COPY PROBLEM"),
            "deckCues": deck_cues(), "cueMend": cue_mend(),
            "problem": dj_problem(log[-6:])}
    out["safe"] = safe_state(out["options"], True)  # Send to decks' "What will change", Sync history (safesync.py)
    out["plain"] = plains(out)  # every PROBLEM line above, as the page says it
    if out["problem"] and not out["plain"].get(out["problem"]):  # (the health check's, once nothing is left to press)
        out["problem"] = ""
    out["pressed"] = bool(out["problem"]) and read(".problem-pressed") == out["problem"]  # its button pressed: under way
    return out


# The page's last answer, kept: "of": the press it was worked out after ("press" counts them), "at" and "took": when,
# and how long it took, "soon": a cue or grid was saved since (its count may be old, the rest isn't), "built": how many.
_dj_kept = {"out": None, "dir": None, "of": 0, "press": 0, "at": 0.0, "took": 0.0, "soon": False, "built": 0,
            "busy": False, "err": None}
_dj_turn = threading.Condition()
DJ_WAIT, DJ_OLD = 1.0, 60.0  # seconds a page waits for a new answer while a good one is kept; how old that one may be


def dj_pressed():
    """Something was pressed: no answer worked out before now is shown again."""
    with _dj_turn:
        _dj_kept["press"] += 1


def dj_answer():
    """dj_state() for the page, one at a time however many ask. The one kept is given when it's from a moment ago, or
    when a new one isn't ready within DJ_WAIT (this Mac is busy: the next look gets it). After a press, always one
    worked out since."""
    k = _dj_kept

    def work(press, dir):
        t0, out, err = time.monotonic(), None, None
        try:
            out = dj_state()
        except Exception as e:
            err = e
        with _dj_turn:
            if err is None:
                k.update(out=out, dir=dir, of=press, at=time.monotonic(), took=time.monotonic() - t0)
            k.update(busy=False, built=k["built"] + 1, err=err)
            _dj_turn.notify_all()
    with _dj_turn:
        need, asked, first = k["press"], time.monotonic(), k["built"]
        fits = lambda: k["out"] is not None and k["dir"] == DIR and k["of"] >= need
        good = fits() and asked - k["at"] < DJ_OLD
        if good and not k["soon"] and k["took"] > .2 and asked - k["at"] < 3 * k["took"]:
            return k["out"]
        while True:
            if k["built"] > first and k["err"]:
                raise k["err"]
            if k["built"] > first and fits():
                return k["out"]
            if not k["busy"]:
                k.update(busy=True, soon=False, err=None)
                threading.Thread(target=work, args=(k["press"], DIR), daemon=True).start()
            if not _dj_turn.wait(max(0, asked + DJ_WAIT - time.monotonic()) if good else None) and good:
                return k["out"]


def last_line(log, *words):
    """The newest of the last 40 log lines holding any of these words: a deck's or job's own last line, never the
    health check's, which names decks too ("Serato on the USB lists a song that isn't there")."""
    return next((l for l in reversed(log[-40:]) if any(w in l for w in words) and "HEALTH PROBLEM" not in l), "")


def plains(out):
    """{log line: {say, go}} for every PROBLEM line the Library page shows (the banner, a deck's row, a job's last
    word), so the page never echoes a log line's own text: its time, paths and brackets."""
    lines = [v for v in [*out.values(), *out.get("fix", {}).values(), (out.get("backup") or {}).get("last")]
             if isinstance(v, str) and "PROBLEM" in v]
    said = {l: plain(l) for l in lines}
    return {l: p for l, p in said.items() if p}


# What each kind of PROBLEM line says on the page, in plain words, and the card a click opens there (dj.html).
# Its button: what one press does (problem_fix), never "go and look": "again" runs that step again (rekordbox, when
# it is open, is asked to quit first: its libraries are written only while it is closed), "usb" copies to the USB
# again, "copy" the last copy from another USB, "backup" backs up now, "repair" puts back the last good backup,
# "signin" opens your own cloud's sign-in page, "fix" puts right what the health check found (health_fix), "tools"
# sets up the DJ tools (dj-setup.sh) and then runs the decks again (dj_tools).
SAYS = {"HEALTH": ("", "health", "fix"), "ENGINE": ("Engine DJ on your USB wasn't brought up to date", "decks", "again"),
        "REKORDBOX USB": ("rekordbox on your USB wasn't brought up to date", "decks", "again"),
        "REKORDBOX": ("rekordbox on this Mac wasn't brought up to date", "decks", "again"),
        "SERATO": ("Serato on your USB wasn't brought up to date", "decks", "again"),
        "TRAKTOR": ("Traktor wasn't brought up to date", "decks", "again"),
        "VIRTUALDJ": ("VirtualDJ wasn't brought up to date", "decks", "again"),
        "ANALYSER": ("Tempo and key stopped partway", "decks", "again"),
        "TEMPO": ("Tempo stopped partway", "decks", "again"),
        "ANALYSIS": ("Some waveforms on your USB couldn't be mended", "decks", "again"),
        "CUES": ("Some cues didn't reach every deck", "decks", "again"),
        "GRID": ("A beat grid didn't reach every deck", "decks", "again"),
        "LEARN": ("Learning your smart cues stopped", "decks", "again"),
        "RECOGNISE": ("Recognising songs by their sound stopped", "decks", "again"),
        "COPY": ("Copying from the other USB stopped", "other", "copy"),
        "BACKUP": ("Your USB wasn't backed up", "backup", "backup"),
        "AIFF": ("A song didn't become an AIFF", "songs", "again"), "MP3": ("A song didn't become a 320 MP3", "songs", "again"),
        "DETAILS": ("Cover and details stopped", "songs", "again"), "NAMES": ("Fixing names stopped", "songs", "again"),
        "TWINS": ("Joining the same song twice stopped", "songs", "again"),
        "USB": ("Your USB wasn't brought up to date", "decks", "usb"),
        "USB MP3": ("Songs on your USB didn't all become 320 MP3s", "songs", "again"),
        "USB CUES": ("Some cue edits didn't reach your USB", "decks", "again"),
        "SETUP": ("The DJ tools didn't set up", "decks", "tools")}  # (dj-setup.sh's "DJ SETUP PROBLEM")
DOES = {"again": "Try again", "usb": "Copy to the USB again", "copy": "Copy again", "backup": "Back up again",
        "repair": "Put back the last good backup", "signin": "Sign in again", "fix": "Put it right",
        "tools": "Set up the DJ tools"}
SONG = re.compile(r"([^/\n]+?)\.(?:mp3|flac|aiff?|wav|m4a|aac|alac|ogg|opus)\b", re.I)
# the same in an error's quotes, with its folders or without (dj.stopped leaves the file's name only)
QUOTED = re.compile(r"""(?<![^\s(\[])(['"])(?:(?:(?!\1).)*/)?((?:(?!\1)[^/])+)\.(?:mp3|flac|aiff?|wav|m4a|aac|alac|ogg|opus)\1""", re.I)


def plain(line):
    """A PROBLEM line from dj.log as the page says it: {say: one short plain sentence, a song by its name, never a
    path, a time or the log's brackets; go: the card it belongs to; do: what its one button does (SAYS, DOES);
    label: the button's words}. None for the health check's when nothing is left to press."""
    m = re.search(r"((?:REKORDBOX |USB )?[A-Z0-9]+) PROBLEM:?\s*(.*)", line or "")
    kind, rest = (m.group(1), m.group(2)) if m else ("", line or "")
    quoted, song = QUOTED.search(rest), SONG.search(rest)
    name = quoted.group(2).strip() if quoted else song.group(1).strip() if song else ""
    if kind == "HEALTH":
        return health_plain()
    say, go, do = SAYS.get(kind, ("Something stopped partway", "decks", "again"))
    stick = ""
    if kind == "BACKUP" and "looks damaged" in rest:
        stick = damaged_stick(line)
        if not stick or stick != backup_name_now():  # (about a stick that isn't plugged in now: no alert, no button)
            return None
        say, do = "Your USB's DJ library looks damaged", "repair"
    elif kind == "BACKUP" and "own cloud" in rest and ("sign" in rest.lower() or "token" in rest.lower()):
        say, do = "Your own cloud needs you to sign in again", "signin"
    elif kind == "BACKUP" and "no room" in rest:
        say = "This Mac had no room for the USB's backup"
    elif kind == "REKORDBOX" and "DJ tools aren't on this Mac" in rest:  # (Try again can't bring them: set up)
        say, do = TOOLS_SAY, "tools"
    quits = do == "again" and kind.startswith("REKORDBOX") and rb_running()  # (problem_fix asks it to quit first)
    return {"say": say + (f": \u201c{name}\u201d" if name and kind != "BACKUP" else ""), "go": go, "do": do,
            "label": "Quit rekordbox and try again" if quits else DOES[do]} | ({"stick": stick} if stick else {})


# What a health problem is, in a few words: by the part of the check that found it.
HEALTH_SAYS = {"Songs on this Mac": ("song on this Mac doesn't play through", "songs on this Mac don't play through"),
               "Songs on the USB": ("song on your USB doesn't play through", "songs on your USB don't play through"),
               "Songs twice on the USB": ("song is on your USB twice", "songs are on your USB twice"),
               "Library rows": ("row in your DJ libraries points to a song that moved or is gone",
                                "rows in your DJ libraries point to songs that moved or are gone"),
               "Analysis files": ("waveform or beat grid on your USB is broken",
                                  "waveforms or beat grids on your USB are broken"),
               "Stray analysis files": ("leftover waveform file on your USB belongs to no song",
                                        "leftover waveform files on your USB belong to no song"),
               "Playlists": ("playlist isn't the same in every DJ library on your USB",
                             "playlists aren't the same in every DJ library on your USB"),
               "Deck libraries": ("DJ library is damaged", "DJ libraries are damaged")}


def health_plain():
    """The health check's banner (health.json): what is wrong in plain words, the song by name when there is one,
    and its one button (health_fix). None when nothing is left to press (a fix under way, a note only, or only the
    USB's Go ahead, which has its own card at the top, or Rebuild this USB and Use a new USB, each with its own
    button)."""
    try:
        with open(os.path.join(DIR, "health.json")) as f:
            h = json.load(f)
    except (OSError, ValueError):
        return None
    press = [i for i in h.get("items") or [] if i.get("fix") != "fixed" and i.get("act")
             and i["act"] not in ("wait", "goahead", "rebuild", "newusb", "twins")]  # (those: only by their own button)
    if not press:  # (songs twice on your USB: after all else, and only while it's in; the page asks first)
        import health
        two = twins_now() if any(i.get("act") == "twins" for i in h.get("items") or []) else None
        return {"say": f"{two['new']:,} {HEALTH_SAYS['Songs twice on the USB'][two['new'] > 1]}", "go": "health",
                "do": "fix", "label": health.ACTS["twins"], "twins": True} if two and two["new"] else None
    by = {}
    for i in press:
        by.setdefault(i.get("part", ""), []).append(i)
    part, items = max(by.items(), key=lambda kv: len(kv[1]))
    one, many = HEALTH_SAYS.get(part, ("problem needs putting right", "problems need putting right"))
    first = items[0]
    nm = first.get("name") or os.path.splitext(os.path.basename(first.get("file") or first.get("where") or ""))[0]
    song = part.startswith("Songs") and nm
    say = (f"{len(items):,} {many}" + (f", like \u201c{nm}\u201d" if song else "") if len(items) > 1 else
           f"A {one}" if not song else "")
    if song and len(items) == 1:
        say = f"\u201c{nm}\u201d " + {"Songs on this Mac": "doesn't play through on this Mac",
                                        "Songs on the USB": "doesn't play through on your USB",
                                        "Songs twice on the USB": "is on your USB twice"}.get(part, one)
    other = len(press) - len(items)
    if other:
        say += f", and {other:,} more {'thing' if other == 1 else 'things'} to put right"
    acts = {i["act"] for i in press}
    label = ("Find it to buy" if acts == {"shop"} else
             "Quit rekordbox and put it right" if "quit" in acts or (acts & {"clear", "mac"} and rb_running())
             else "Put back the last good backup" if acts == {"repair"} else
             "Open rekordbox to restore its library" if acts == {"rbrestore"} else "Put it right")
    out = {"say": say, "go": "health", "do": "fix", "label": label}
    if acts == {"shop"}:  # (no copy anywhere that plays: the song's lossless search, in a new tab)
        out["shop"] = "https://bandcamp.com/search?q=" + urllib.parse.quote(nm)
    return out


def problem_fix(body):
    """The banner's one button (and a deck row's): does what the problem line's plain words say it does (plain()
    "do"), for a PROBLEM line still in the log. Remembered (.problem-pressed) so the banner says it is under way
    until the run's own next line replaces it."""
    line = str(body.get("line", ""))
    if "PROBLEM" not in line or line not in plains(dj_state()):  # (only a line the page shows now)
        return "That problem isn't in the log any more."
    p = plain(line)
    if not p:
        return "Nothing to put right any more."
    do, err = p["do"], None
    if do == "fix":
        err = health_fix({})
    elif do == "again":
        if p["label"].startswith("Quit rekordbox"):  # (rekordbox_closes runs the decks once it has closed)
            if rb_running():  # (your press, for Main alone: never one left waiting for a later close)
                quit_then(main_press())
            dj_post("/api/dj/rekordbox-quit", {})
        else:
            dj_run(0, press=main_press())  # (your press, for Main alone)
    elif do == "tools":  # (then the decks again, your press for Main alone)
        press = main_press()
        dj_tools(lambda: dj_run(0, press=press))
    elif do == "usb":  # (a press for Main alone)
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=True, env=pressed(main_press()))
    elif do == "copy":
        try:
            with open(os.path.join(DIR, ".copy-last.json")) as f:
                last = json.load(f)
        except (OSError, ValueError):
            return "Pick the playlists to copy again on the other USB's card."
        err = dj_post("/api/dj/copy", last)
    elif do == "backup":
        err = dj_post("/api/dj/backup", {"now": True})
    elif do == "repair":  # (only onto the very stick the line is about: repair_usb refuses any other)
        err = repair_usb(name=p.get("stick") or "")
    elif do == "signin":
        kind = owncloud.kind(DIR)
        err = dj_post("/api/dj/owncloud", {"connect": kind}) if kind in owncloud.KINDS else \
            "Pick your own cloud on the backup card first."
    if err:
        return err
    with open(os.path.join(DIR, ".problem-pressed"), "w") as f:
        f.write(line)
    return None


def smart_counts(data):
    """Smart cues (smart-cues.json, cues.py): [songs that got them, songs where some found no free pad]."""
    songs = [s for s in data["songs"].values() if isinstance(s, dict)]
    return [sum(1 for s in songs if s.get("placed") and s.get("points")), sum(1 for s in songs if s.get("noroom"))]


def song_cues(rel):
    """One song's cues for the player's waveform: yours (cues-seen.json, from cues.py) and The Crate's smart ones,
    in seconds on the player's clock (an MP3 or M4A starts later in rekordbox, by its encoder's lead)."""
    song = smartedit.view(DIR)["songs"].get(rel) or {}
    lk = song.get("look")
    try:
        with open(os.path.join(DIR, "cues-seen.json")) as f:
            own = json.load(f).get(rel) or []
    except (OSError, ValueError, AttributeError):
        own = []
    shift = song.get("lead", 0) if os.path.splitext(rel)[1].lower() in (".mp3", ".m4a") else 0
    pts = [{"id": p["id"], "s": round(p["s"] - shift, 3), "label": p.get("label", ""), "name": smartedit.shown(song, p),
            "color": smartedit.color(p, lk) if p.get("label") else "#9aa0a6"}
           for p in smartedit.ids(song) if p["id"] in smartedit.placed(song)]
    return {"own": [{"s": round(c[0] - shift, 3), "name": c[1], "color": c[2]} for c in own if isinstance(c, list)],
            "smart": pts, "bar": song.get("bar") or 0, "shift": shift}


_learning = threading.Lock()  # one Learn at a time
_learn_more = threading.Event()  # songs marked while it learnt: one more Learn after
_learn_at = 0.0  # when the last song was marked to learn from (learn_go)


def log_line(text):
    """A line in The Crate's log (dj.log), as the runs write them."""
    try:
        with open(os.path.join(DIR, "dj.log"), "a") as f:
            f.write(time.strftime("%F %R") + "  " + text + "\n")
    except OSError:
        pass


def learn_state():
    """Settings, Smart cues: the songs marked to learn from, whether it's learning now and how far it has got
    (progress: {step, done, total}, cuelearn.how_far), and how the last Learn went."""
    got, busy = cuelearn.load(DIR), _learning.locked()
    return {"songs": cuelearn.marked(DIR), "busy": busy, "line": (got.get("last") or {}).get("line", ""),
            "learnt": bool(got.get("step") or got.get("style")), "from": (got.get("last") or {}).get("from") or [],
            "progress": cuelearn.how_far(DIR) if busy else None}


def learn_go(more=False, quiet=0):
    """Learns from the marked songs, in the background on The Crate's own python (cuelearn.py: reads rekordbox's
    library, never writes it); new songs get what it learnt at the next update, run by itself right after. False if
    it's learning already, unless more: then one more Learn follows this one, so songs marked during it count too.
    quiet: waits until no song was marked for that long, so a few quick presses make one Learn (the Cue Editor's)."""
    global _learn_at
    _learn_at = time.time()
    if not _learning.acquire(blocking=False):
        if more:
            _learn_more.set()
        return more

    cuelearn.progress(DIR, "Starting", 0, 0)  # (not the last Learn's numbers)

    def once():
        try:
            r = subprocess.run([dj.PY, "cuelearn.py", "learn", DIR, OUT], capture_output=True, text=True,
                               timeout=1800, cwd=os.path.dirname(os.path.abspath(__file__)))
            line = json.loads(r.stdout.strip().splitlines()[-1])["line"]
            log_line(f"smart cues learnt: {line}")
        except Exception as e:  # (any: the next press and the update must still follow)
            try:
                got = cuelearn.load(DIR)
                got["last"] = {**(got.get("last") or {}), "line": "Couldn't learn this time. Try again.", "at": int(time.time())}
                cuelearn.save(DIR, got)
            except Exception:
                pass
            log_line(f"SMART CUES LEARN PROBLEM: {type(e).__name__} {(getattr(e, 'stderr', '') or '')[-300:]}")

    def go():
        try:
            while True:
                while time.time() - _learn_at < quiet:
                    time.sleep(0.5)
                _learn_more.clear()
                once()
                if not _learn_more.is_set():
                    break
                cuelearn.progress(DIR, "Starting", 0, 0)
        finally:
            _learning.release()
        if _learn_more.is_set() and learn_go(True, quiet):  # (marked as this one let go)
            return
        dj_run(0)
        if cloud.status(DIR)["on"]:
            _cloud_now.set()  # (what it learnt goes to the account, and shared if that's on)
    threading.Thread(target=go, daemon=True).start()
    return True


def smart_for(rel):
    """The smart cues a song gets on pads A-H (Replace all cues, in the Cue Editor), named and coloured as they'd be
    placed, in seconds on the player's clock: as the setter works them out now, with what it learnt from your cued
    songs (smartcues.fresh, on The Crate's own python; nothing is saved). {"cues": [{s, name, color}]} or {"error": ...}."""
    song = dict(smartedit.view(DIR)["songs"].get(rel) or {})
    if not song_path(rel):
        return {"error": "The Crate couldn't find this song."}
    code = "import json, sys, smartcues; print(json.dumps(smartcues.fresh(*sys.argv[1:4])))"  # (with what it learnt)
    try:
        r = subprocess.run([dj.PY, "-c", code, DIR, OUT, rel], capture_output=True, text=True, timeout=300,
                           cwd=os.path.dirname(os.path.abspath(__file__)))
        song.update(json.loads(r.stdout.strip().splitlines()[-1]))
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return {"error": "The Crate couldn't work out this song's parts."}
    if not song.get("points"):
        return {"error": "The Crate couldn't find this song's parts."}
    o = dj.options(DIR)
    song["bars"], song["look"] = o["smartBars"], o["smartLook"]
    song["barfmt"] = dj.bartag.template(o["barStyle"], o["barCustom"])  # (named now: the bar's style picked now)
    shift = song.get("lead", 0) if os.path.splitext(rel)[1].lower() in (".mp3", ".m4a") else 0
    pts = sorted(song["points"], key=lambda p: p["s"])[:8]
    out = []
    for p in pts:
        code = cueedit.code(smartedit.color(p, song.get("look")))
        out.append({"s": round(p["s"] - shift, 4), "name": smartedit.shown(song, p), "code": code,
                    "color": cueedit.color(code)})
    return {"cues": out}


def jload(name):
    """One of The Crate's JSON files ({} when it isn't there or can't be read)."""
    try:
        with open(os.path.join(DIR, name)) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def rb_running():
    try:
        return subprocess.run(["/usr/bin/pgrep", "-x", "rekordbox"], capture_output=True).returncode == 0
    except OSError:
        return False


def pad_shift(rel):
    """How much later rekordbox starts this song than the page's player (an MP3 or M4A: its encoder's lead)."""
    if os.path.splitext(rel)[1].lower() not in (".mp3", ".m4a"):
        return 0
    lead = (smartedit.view(DIR)["songs"].get(rel) or {}).get("lead")
    if lead is None:
        lead = ((jload("dj-tempo.json").get(rel) or {}).get("grid") or {}).get("lead") or 0
    return lead


def pad_cues(rel):
    """The Cue Editor tab: one song's hot cues A-H (and memory cues) as every library shares them (cues-state.json,
    cues.py), with your edit not yet run already in; times in seconds on the player's clock, and its beat grid."""
    state = jload("cues-state.json")
    track = (state.get("tracks") or {}).get(rel) or {}
    # cues kept in step: the cues every library shares; not: rekordbox's own (cues.alone_seen)
    truth = cueedit.view(DIR, rel, track.get("truth") if dj.options(DIR)["cues"] else track.get("alone"))
    shift = pad_shift(rel)
    show = lambda c: c and {**c, "s": round(c["ms"] / 1000 - shift, 4), "code": cueedit.code(c.get("color")),
                            "color": cueedit.color(cueedit.code(c.get("color"))) or c.get("color")}
    gr, edited = song_grid(rel, shift)
    notes = []
    if rb_running():
        notes.append("rekordbox is open: it gets these once you close it.")
    kind = os.path.splitext(rel)[1].lower()  # (an MP3 whose start in Engine DJ couldn't be timed exactly: mp3clock.py)
    clock = jload("mp3-clock.json") if kind == ".mp3" else {}  # (there once The Crate keeps cues on an Engine USB)
    why = ("Engine DJ's start for this kind of file isn't checked yet" if kind in (".m4a", ".mp4", ".aac") else
           clock[rel].get("why") if rel in clock else "its start is still being timed (the next sync or two)"
           if clock else None)
    if why:
        notes.append(f"Its cues stay off Engine DJ: {why}.")
    sm = smartedit.view(DIR)["songs"].get(rel) or {}
    sc = song_cues(rel)
    smart = [(m["s"], smartedit.forms(sm, m["s"] + sc["shift"], m["name"])) for m in sc["smart"]]
    pads = [show(c) for c in cueedit.pads_of(truth)]  # cues The Crate set: marked on their pads
    for c in pads:
        if c and c.get("end") is None and any(abs(c["s"] - s) < 0.01 and c.get("name") in n for s, n in smart):
            c["smart"] = True
    return {"pads": pads,
            "mem": sorted((show(c) for k, c in truth.items() if k.startswith("mem:") and c), key=lambda c: c["ms"]),
            "grid": gr, "gridEdited": edited, "gridUndo": gridedit.can_undo(DIR, rel),
            "shift": shift, "notes": notes,
            "waiting": rel in cueedit.pending(DIR), "known": rel in (state.get("tracks") or {})}


def song_grid(rel, shift):
    """(A song's beat grid on the player's clock, as cueedit.grid gives it, or None; True when it's one you set):
    your grid (gridedit.py) the moment you set it, else the settled one (dj-tempo.json)."""
    e = gridedit.load(DIR).get(rel)
    if isinstance(e, dict) and e.get("bpm"):  # (put back as it came, by Reset: not yours any more)
        return gridedit.page(e, shift), not gridedit.same(e.get("base"), (e["bpm"], e["ms"]))
    g = (jload("dj-tempo.json").get(rel) or {}).get("grid")
    return (cueedit.grid(g, shift) if g else None), False


def grid_save(body):
    """The Cue Editor's GRID: your beat grid for a song (tempo, its first beat and that beat's place in the bar, on
    the player's clock), or Undo / Reset; kept in grid-edits.json until the next run writes it into every library
    (gridedit.py). The grid it had before your first change is kept for Reset."""
    rel = str(body.get("file", ""))
    if not song_path(rel):
        return "That song isn't in your music folder."
    if body.get("undo") or body.get("reset"):
        e = gridedit.undo(DIR, rel) if body.get("undo") else gridedit.reset(DIR, rel)
        if e is None:
            return "There's nothing to undo." if body.get("undo") else "This song's grid is the one it came with."
        smart_follow(rel, e if e else None)
        dj_change("grid", 8)
        return None
    was = settled_grid(rel)
    if body.get("older"):  # (the grid of an old rekordbox row folded into this song: gridedit.keep_older)
        if gridedit.use_older(DIR, rel, was) is None:
            return "There's no older beat grid for this song."
        dj_change("grid", 8)  # (noted as waiting for your main USB, like any grid edit)
        return None
    try:
        bpm, t0, b0 = float(body["bpm"]), float(body["t0"]), int(body.get("b0") or 1)
        if not (20 <= bpm <= 400 and 0 <= t0 < 36000 and 1 <= b0 <= 4):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return "That grid didn't come through. Load the song again."
    try:
        grid_apply(rel, bpm, t0, b0, t=made_at(body))
    except ValueError as e:
        return str(e)
    dj_change("grid", 8)  # (each change waits again: a few nudges in a row go out in one run)
    return None


def grid_t(rel):
    """When the song's grid was last set, here or taken from a library (0: never)."""
    e = gridedit.load(DIR).get(rel)
    return e.get("t") or 0 if isinstance(e, dict) else 0


def settled_grid(rel):
    """The grid the song has in its libraries now (dj-tempo.json), as (bpm, ms on rekordbox's clock), or None."""
    g = (jload("dj-tempo.json").get(rel) or {}).get("grid")
    p = cueedit.grid(g, 0) if g and g.get("bpm") else None
    return gridedit.from_page(p["bpm"], p["t0"], p["b0"]) if p else None


def grid_apply(rel, bpm, t0, b0, why="you", t=None):
    """A grid on the player's clock kept as yours (gridedit.put; the next run writes it everywhere), and the bars the
    song's smart cue names count follow it (smartedit "grid"), so a renamed "Drop (17.1)" is still The Crate's."""
    bpm, ms = gridedit.from_page(bpm, t0, b0, pad_shift(rel))
    e = gridedit.put(DIR, rel, bpm, ms, was=settled_grid(rel), why=why, t=t)
    smart_follow(rel, e)
    return e


_deck_said = set()


def deck_cues():
    """Cues and grids you set on your decks while streaming SoundCloud, ready to come over to the same songs here
    (streamcues.py): the Library page's "Streamed on your decks" card, None when there's nothing."""
    try:
        return streamcues.offer(DIR, OUT)
    except Exception as e:  # (never the whole page: the log says so, once each, since the page asks every few seconds)
        if repr(e) not in _deck_said:
            _deck_said.add(repr(e))
            dj.log(DIR, f"DECK CUES: couldn't read the songs you streamed on your decks ({e!r})"[:300])
        return None


def cue_mend():
    """The Library page's "The <date> deck import moved cues on N songs" (cuemend.py), None when there's nothing."""
    try:
        import cuemend
        return cuemend.status(DIR, dj.options(DIR)["smartCues"])
    except Exception as e:  # (never the whole page: logged once each, as the page asks every few seconds)
        if repr(e) not in _deck_said:
            _deck_said.add(repr(e))
            dj.log(DIR, f"CUE MEND: couldn't work out the cues to put back ({e!r})"[:300])
        return None


def cue_mend_post(body):
    """Put them back (go: the run its confirm showed), its Undo (undo: the Put them back's own time), the gray X
    (hide). Put them back runs on its own; the alert shows how far, then the done line with Undo."""
    import cuemend
    if body.get("hide"):
        cuemend.hide(DIR, str(body["hide"]))
        return None
    if body.get("undo"):
        if {"rekordbox", "Engine DJ"} & apps_open():
            return "Close rekordbox and Engine DJ first, then press Undo again."
        try:
            r = subprocess.run([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--cue-mend-undo"],
                               input=json.dumps({"at": str(body["undo"])}), capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired:
            return "That took too long. Try again in a moment."
        return (r.stderr.strip().splitlines() or [""])[-1][:200] or None
    if not body.get("go"):
        return "Nothing to do."
    if {"rekordbox", "Engine DJ"} & apps_open():
        return "Close rekordbox and Engine DJ first, then press Put them back again."
    now = cuemend.status(DIR, dj.options(DIR)["smartCues"]) or {}
    if now.get("doing"):
        return None  # (under way: the alert shows how far)
    if now.get("run") != body["go"] or cuemend.digest(cuemend.plan(DIR, dj.options(DIR)["smartCues"])) != body.get("h"):
        return cuemend.CHANGED  # (the list he looked over is no longer what would go: the page opens the new one)
    skip = [str(r) for r in body.get("skip") or () if isinstance(r, str)]
    take = [str(r) for r in body.get("take") or () if isinstance(r, str)]  # (the ones a deck moved together he ticked)
    p = subprocess.Popen(low([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--cue-mend"]),
                         stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:  # (the same list again in the run itself, and the songs he left out)
        p.stdin.write(json.dumps({"h": body.get("h"), "skip": skip, "take": take}))
        p.stdin.close()
    except OSError:
        pass
    cuemend.note(DIR, doing={"pid": p.pid, "n": now.get("n", 0)}, failed=None)  # (under way at once, a run in flight
    # finishing first: cues.py notes its own as it starts)

    def wait():
        why = (p.communicate()[1] or "").strip().splitlines()
        if p.returncode and (cuemend.status(DIR, dj.options(DIR)["smartCues"]) or {}).get("run") == body["go"]:
            cuemend.note(DIR, failed={"run": body["go"], "line": (why or ["That didn't work."])[-1][:200]})
    threading.Thread(target=wait, daemon=True).start()
    return None


def deck_cues_post(body):
    """The card's buttons: Bring in (anyway: the songs that couldn't be lined up), Same song? Yes/No, Replace or
    Keep mine, and the gray X on the done line. What comes in waits for the decks' next run, like a Cue Editor save."""
    if "bring" in body:
        if streamcues.running():
            return None  # (it's under way: the card shows how far)

        def go():
            try:
                if streamcues.bring(DIR, OUT, anyway=body.get("bring") == "anyway", follow=smart_follow):
                    dj_change("cue", 8)
            except Exception as e:  # (no banner: the card says it stopped, with Try again)
                dj.log(DIR, f"DECK CUES: bringing in your decks' cues stopped ({e!r})"[:300])
                streamcues.stopped(DIR)
        threading.Thread(target=go, daemon=True).start()
        for _ in range(20):  # (the card shows it at once)
            if streamcues.running():
                break
            time.sleep(0.01)
        return None
    sid = str(body.get("id", ""))
    if body.get("hide"):
        return streamcues.answer(DIR, OUT, "", hide=True)
    if not re.fullmatch(r"\d{1,20}", sid):
        return "That song isn't on your decks any more."
    if "same" in body:
        said = streamcues.answer(DIR, OUT, sid, same=body["same"] is True)
        return said
    if "replace" in body:
        said = streamcues.answer(DIR, OUT, sid, replace=body["replace"] is True, follow=smart_follow)
        if not said and body["replace"] is True:
            dj_change("cue", 8)
        return said
    return "bad request"


def smart_follow(rel, e):
    """The bars a song's smart cue names count, on its grid now (e: its grid-edits.json entry; None: the settled one)."""
    g = (e["bpm"], e["ms"]) if e and e.get("bpm") else settled_grid(rel)
    if g and (smartedit.load(DIR)["songs"].get(rel) or {}).get("points"):
        smartedit.queue(DIR, {"op": "grid", "f": rel, "bpm": g[0], "ms": g[1]})


class PhoneGrid:
    """phone.sync's grid: the Mac's now (on the player's clock, and when it was set) and a phone's put in."""
    @staticmethod
    def now(rel):
        e = gridedit.load(DIR).get(rel)
        g, _ = song_grid(rel, pad_shift(rel))
        return g, float(e.get("t") or 0) if isinstance(e, dict) and e.get("bpm") else 0.0

    @staticmethod
    def put(rel, g, why, t=None):
        grid_apply(rel, g["bpm"], g["t0"], g["b0"], why, t)
        dj_change("grid", 8)

    @staticmethod
    def lost(rel, g):
        gridedit.lost(DIR, rel, *gridedit.from_page(g["bpm"], g["t0"], g["b0"], pad_shift(rel)))

    @staticmethod
    def clear(rel):
        """Back to no grid of yours (a phone's Undo where the song had none): each library's own counts again."""
        e = gridedit.reset(DIR, rel)
        smart_follow(rel, e or None)
        dj_change("grid", 8)


def pad_keyed(rel, pads, mem):
    """A song's pads (8, A-H) and memory cues as the page sends them, as {key: cue} on rekordbox's clock (None when
    they don't come through). A cue that kept its time comes as rekordbox's ms, else as seconds on the player's clock."""
    shift = pad_shift(rel)

    def cue(c):
        if not isinstance(c, dict):
            return None
        ms = c.get("ms") if isinstance(c.get("ms"), int) else int(round((float(c.get("s", 0)) + shift) * 1000))
        out = {"ms": max(0, ms), "name": str(c.get("name") or "")[:60],
               "color": cueedit.color(c.get("code")) or cueedit.color(cueedit.code(c.get("color"))) or "#28e214"}
        if isinstance(c.get("end"), int) and c["end"] > out["ms"]:  # a loop keeps its end (moved with it on the page)
            out["end"] = c["end"]
        return out

    if not isinstance(pads, list) or len(pads) != 8:
        return None
    try:
        return cueedit.keys_of([cue(c) for c in pads], [cue(c) for c in (mem if isinstance(mem, list) else [])])
    except (TypeError, ValueError):
        return None


def pad_current(rel):
    """phone.sync's current(): the song's cues as the Cue Editor has them now, in the same form as the phone's."""
    if not song_path(rel):
        return None
    got = pad_cues(rel)
    return pad_keyed(rel, got["pads"], got["mem"])


def pad_onto_newer(body):
    """A cue save made on an older version (another screen saved since): the slots you changed go onto the newer
    copy, the rest stay the newer one's (a 3-way merge). Where both changed the same slot, yours wins: it's what you
    did in the page in front of you. Only an edit kept in the browser a while (made_at) gives way to a change made
    after it, in rekordbox too, slot by slot: a change elsewhere to pad C never holds back your older one to pad B.
    None, so it's turned away and the page asks: the cues can't be read, a slot changed and nothing says for sure
    whether that was before or after yours, or both moved pads along and a cue would drop out (pads_clash)."""
    rel = str(body.get("file", ""))
    cur = pad_cues(rel) if song_path(rel) else None
    now = cur and pad_keyed(rel, cur["pads"], cur["mem"])
    base, want = pad_keyed(rel, body.get("base"), body.get("baseMem")), pad_keyed(rel, body.get("pads"), body.get("mem"))
    if not now or base is None or want is None:
        return None
    clean = cueedit.cues.clean
    mine = {k for k in set(base) | set(want) if clean(want.get(k)) != clean(base.get(k))}
    moved = {k: made for k in mine if clean(now.get(k)) not in (clean(base.get(k)), clean(want.get(k)))
             and (made := made_at(body, k))}
    if moved:
        when = slot_times(rel, now)
        for k, made in moved.items():
            t, sure = when(k)
            if not t or t >= made and not sure:
                return None
            if t > made:
                mine.discard(k)
    hot = lambda c: [cueedit.cues.clean(c.get("hot:" + x)) for x in cueedit.LETTERS]
    if pads_clash(hot(base), hot(want), hot(now), hot({**now, **{k: want.get(k) for k in mine}})):
        return None
    shift = pad_shift(rel)
    key = lambda c: "mem:%d" % max(0, c["ms"] if isinstance(c.get("ms"), int) else
                                     int(round((float(c.get("s", 0)) + shift) * 1000)))
    sent = [c for c in body.get("mem") or [] if isinstance(c, dict)]
    return {**body, "base": cur["pads"], "baseMem": cur["mem"],
            "pads": [p if "hot:" + x in mine else c for x, p, c in zip(cueedit.LETTERS, body["pads"], cur["pads"])],
            "mem": [c for c in cur["mem"] if key(c) not in mine] + [c for c in sent if key(c) in mine]}


def pads_clash(base, mine, theirs, got):
    """Whether pads merged slot by slot (got) drop or double a cue nobody took out: both screens moved cues along to
    other pads (cueeditor.js padsClash is the same check)."""
    ids = lambda pads: [c["ms"] for c in pads if c]
    b, m, t, g = map(ids, (base, mine, theirs, got))
    return any(g.count(x) > max(m.count(x), t.count(x)) or x in m and x in t and x not in g for x in {*g, *t}) or \
        any(c and c["ms"] not in b and c["ms"] not in g and n and n["ms"] in b for c, n in zip(theirs, got))


def slot_times(rel, now):
    """f(key) -> (when that slot of a song was last changed, whether that's sure). now: its cues as they are. Sure: an
    edit made in a page or on a phone, or rekordbox's own time for the cue, where the change came from there. Else the
    time of the update that took it in (phone.mac_times), which may be long after the change was made (a USB's files
    only say when the whole file changed). 0: nothing says."""
    mine, taken, rb = phone.edit_times(DIR, rel), phone.mac_times(DIR, rel), None

    def when(k):
        nonlocal rb
        if k in mine and cueedit.cues.clean(mine[k][0]) == cueedit.cues.clean(now.get(k)):
            return mine[k][1], True
        if phone.from_rekordbox(DIR, rel, k):
            rb = rekordbox_times(rel) if rb is None else rb
            cue, t = rb.get(k) or (None, 0)
            if cue and t and cueedit.cues.same("mac", k, rel, cue, cueedit.cues.project("mac", k, now.get(k), rel)):
                return t, True
        return taken(k), False
    return when


def rekordbox_times(rel):
    """{key: [cue, when it was last changed]} for a song's cues in rekordbox on this Mac (cues.mac_read, only read, on
    The Crate's own python); {} when there's no telling."""
    code = ("import json, sys, cues; h = cues.mac_read(cues.mac_open(None), *sys.argv[1:2], sys.argv[2:]);"
            "print(json.dumps({k: [v, x['times'].get(k)] for x in h.values() for k, v in x['cues'].items()}))")
    try:
        r = subprocess.run([dj.PY, "-c", code, OUT, rel], capture_output=True, text=True, timeout=10,
                           cwd=os.path.dirname(os.path.abspath(__file__)))
        got = json.loads(r.stdout.strip().splitlines()[-1])
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return {}


def made_at(body, key=None):
    """When a save was really made ("at"; one slot of it: its own time in "ats"), for one the page kept and sent later
    (it says "again", or it's over a minute old); None for one made now."""
    at, ats = body.get("at"), body.get("ats")
    if key and isinstance(ats, dict):
        if key.startswith("hot:"):
            at = slot_at(ats, key) or at
        else:  # (a page open since before each memory cue had its own: one for them all)
            at = slot_at(ats, key, str(body.get("file", ""))) or ats.get("mem") or at
    return made(body, at)


def slot_at(ats, key, rel=""):
    """The time in a page's or phone's "ats" of one slot of a song, or None. A memory cue is named there by its place on
    the player's clock, so it's found within a rounding of it."""
    if not key.startswith("mem:"):
        return ats.get(key)
    ms = int(key[4:]) - pad_shift(rel) * 1000
    near = [(abs(float(k[4:]) - ms), t) for k, t in ats.items() if re.fullmatch(r"mem:-?\d+", k)]
    return next((t for d, t in sorted(near, key=lambda x: x[0]) if d <= 2), None)


def made(body, at):
    ok = isinstance(at, (int, float)) and not isinstance(at, bool)
    return float(at) if ok and 0 < at < time.time() - (0 if body.get("again") else 60) else None


def pad_keyed_rel(rel, pads, mem):
    return pad_keyed(rel, pads, mem) if song_path(rel) else None


_sound_ids = {}  # {rel: (size, mtime, phone.sound_id)}: read again only once the file changes


def sound_v(s):
    """A song's sound version for the phone (phone.sound_id), read once a file change."""
    if not s.get("size"):
        return ""
    key = (s["size"], s["mtime"])
    got = _sound_ids.get(s["rel"])
    if not got or got[:2] != key:
        got = (*key, phone.sound_id(os.path.join(OUT, s["rel"])))
        if got[2]:  # (a file that couldn't be read is read again next time, not kept as having no version)
            _sound_ids[s["rel"]] = got
    return got[2]


def phone_songs():
    """The iPhone page's song list: only what its rows, filters and review need."""
    sm = smartedit.view(DIR)
    smart = {r for r, x in sm["songs"].items() if isinstance(x, dict) and x.get("points") and smartedit.placed(x)}
    seen = phone.reviewed(DIR)
    tv = tags.load(DIR)  # (a song's tags: "ti" their ids, only when it has some. Their names come once, with the
    # playlists (/api/dj/playlists "tags"), so a renamed tag rewrites no song in the cloud)
    tg = lambda s: {"ti": ids} if (ids := tv["songs"].get(unicodedata.normalize("NFC", s.get("key") or ""))) else {}
    return {"songs": [{"f": s["rel"], "t": s["title"], "a": s["artist"], "bpm": s["bpm"], "k": s["musical_key"],
                       "g": s["genres"], "pl": s["playlist"], "lists": s["lists"], "liked": "liked" in s,
                       "smart": s["rel"] in smart, "ok": seen.get(s["rel"], 0), **tg(s),
                       # (its energy, and whether it's your pick: only once rated, so a song not rated yet sends the
                       # very row it did before, and the cloud isn't sent every song again for it)
                       **({"e": s["energy"]} if s.get("energy") else {}), **({"em": 1} if s.get("energy_yours") else {}),
                       # (the sound's version: a song replaced at the same path lets the phone's saved sound go; a
                       # tag edit doesn't. v stays its first part, the form every page reads; v2 the whole, read only
                       # by a page that knows it)
                       **({"v": v.split(".")[0], "v2": v} if (v := sound_v(s)) else {})}
                      for s in dj.library(DIR, OUT)],
            "liked": liked.folder(DIR) or liked.DEFAULTS["folder"]}


def pad_save(body):
    """The Cue Editor's save: the pads as they were (base) and as you left them, kept until the next run takes them
    to every library (cueedit.queue, cues.py). Times come as rekordbox's ms when a cue kept its time, else as
    seconds on the player's clock; with quantize on, a cue you set or moved lands on the nearest beat."""
    rel = str(body.get("file", ""))
    if not song_path(rel):
        return "That song isn't in your music folder."
    shift = pad_shift(rel)
    keys = lambda pads, mem: pad_keyed(rel, pads, mem)

    base, want = keys(body.get("base"), body.get("baseMem")), keys(body.get("pads"), body.get("mem"))
    if base is None or want is None:
        return "Those cues didn't come through. Load the song again."
    if body.get("quantize"):
        g = song_grid(rel, shift)[0]
        if g:
            sent = [c for c in (body.get("pads") or []) + (body.get("mem") if isinstance(body.get("mem"), list) else [])
                    if isinstance(c, dict)]
            kept = {c["ms"] for c in sent if isinstance(c.get("ms"), int) and not isinstance(c.get("ms"), bool)}
            want = cueedit.quantize(base, want, g, shift, kept)
    cueedit.queue(DIR, rel, base, want, lambda k: made_at(body, k))
    dj_change("cue", 8)  # (each save waits again: a few edits in a row go out in one run)
    return None


def smart_do(body):
    """The page's edits of smart cues (smartedit.py): kept until the next run takes them to every library."""
    op = body.get("op")
    if op not in ("rename", "move", "delete", "remove", "add", "removeall", "keep", "takeoff"):
        return "That isn't something smart cues can do."
    if op in ("keep", "takeoff"):  # the one-time question: songs with your cues that got smart cues too
        sm = smartedit.view(DIR)
        files = [r for r in sm.get("both") or [] if (sm["songs"].get(r) or {}).get("points")]
        smartedit.queue(DIR, {"op": op, "files": files})
    elif op == "removeall":
        smartedit.queue(DIR, {"op": op})
    elif op in ("remove", "add"):
        files = [f for f in (body.get("files") if isinstance(body.get("files"), list) else [body.get("file")])
                 if isinstance(f, str) and song_path(f)]
        if not files:
            return "That file isn't on your Mac any more."
        smartedit.queue(DIR, {"op": op, "files": files})
    else:
        f, i = str(body.get("file") or ""), str(body.get("id") or "")
        song = smartedit.view(DIR)["songs"].get(f) or {}
        if not any(p["id"] == i for p in smartedit.ids(song)):
            return "That smart cue isn't there any more."
        o = {"op": op, "f": f, "id": i}
        if op == "rename":
            name = " ".join(str(body.get("name") or "").split())[:40]
            if not name:
                return "Type a name."
            o["name"] = name
        if op == "move":
            try:
                o["s"] = max(0.0, float(body.get("s")) + (song_cues(f)["shift"]))
            except (TypeError, ValueError):
                return "Drag it along the waveform."
        smartedit.queue(DIR, o)
    dj_change("smart", 3)
    return None


REDO = "cue-redo.json"  # the last Redo auto cues: {"t", "files": the songs it marked, "skipped", "undone"}


def redo_songs(body):
    """Redo auto cues' songs: every song ("all"), the ticked ones ("files"), a playlist's ("list": its name, as the
    decks have it) or the untouched ones whose auto cues come from older rules ("older"). None: no such choice."""
    have = [s["rel"] for s in dj.library(DIR, OUT)]
    scope, ok = body.get("scope"), set(have)
    if scope == "all":
        return have
    if scope == "older":
        return redo_untouched(smartedit.view(DIR), have)
    if scope == "files" and isinstance(body.get("files"), list):
        return [r for r in dict.fromkeys(body["files"]) if isinstance(r, str) and r in ok]
    if scope == "list" and isinstance(body.get("list"), str):
        lst = next((x for x in deck_lists() if x["name"] == body["list"]), None)
        return None if lst is None else [r for r in dict.fromkeys(lst["files"]) if r in ok]
    return None


def redo_count(body):
    """Redo auto cues' confirm (Dec 20): {"n": songs not used yet, worked out again unless unticked, "yours": songs
    with auto cues on a deck, only when Yours is ticked, "kept": songs with cues of his, never in it, "skipped": yours
    and kept, with each group's files} (smartedit.redo_groups, on the smart cues with the edits not run yet), or None."""
    rels = redo_songs(body)
    if rels is None:
        return None
    todo, yours, kept = smartedit.redo_groups(smartedit.view(DIR), rels, jload("cues-seen.json"),
                                              waiting=cueedit.waiting(DIR))
    return {"n": len(todo), "yours": len(yours), "kept": len(kept), "skipped": len(yours) + len(kept),
            "files": todo, "yours_files": yours, "kept_files": kept}


def redo_do(body):
    """Redo auto cues: the songs ticked in its confirm are worked out again with today's rules (and the style
    learnt), through the same once-only redo as a new smartcues.VERSION (smartedit "redo"), at the next update with
    your USB in: now when it's plugged in. Not used yet goes unless "unused" is false; a song whose auto cues are on a
    deck is his (smartedit.on_deck): only with "yours" true, said by the request itself; one with cues of his never."""
    got = redo_count(body)
    if got is None:
        return "Pick the songs first."
    files = got["files"] if body.get("unused", True) is not False else []
    yours = got["yours_files"] if body.get("yours") is True else []
    if not files and not yours:
        return redo_none(got["skipped"]) if not got["n"] else "No songs ticked."
    smartedit.queue(DIR, {"op": "redo", "files": files, "yours": yours})
    rec = {"t": time.time(), "files": files + yours, "skipped": got["skipped"] - len(yours) + (got["n"] - len(files))}
    with open(os.path.join(DIR, REDO + ".tmp"), "w") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(os.path.join(DIR, REDO + ".tmp"), os.path.join(DIR, REDO))
    try:
        autodecks.mark(DIR, "smart")
    except OSError as e:
        dj.log(DIR, f"DECKS PROBLEM: a change wasn't noted ({e!r})"[:300])
    dj_run(0)  # (the button is the yes: no quiet minute to wait for; the USB away, its next plug-in)
    return None


def redo_none(skipped):
    """What Redo auto cues says when it would change no song (dj.html redoCues says the same)."""
    if not skipped:
        return "No songs with auto cues there."
    return "No songs to change: " + ("it's yours." if skipped == 1 else f"all {skipped:,} are yours.")


def redo_undo():
    """Undo of the last Redo auto cues, those songs alone: the ones not worked out again yet stay as they are; the
    ones that were go back to the auto cues they had (cues.undo, only, from the runs since this Redo: an older
    redo of the same song stays), yours never touched. A song it left as it is (a cue of yours) isn't asked."""
    import cues  # (run_since: stdlib alone)
    rec = jload(REDO)
    if not rec.get("files") or rec.get("undone"):
        return "Nothing to undo."
    since = rec.get("t") or 0
    sm = smartedit.view(DIR)["songs"]
    skip = {r for r in rec["files"] if isinstance(r, str) and (sm.get(r) or {}).get("again") in ("mine", "gone")}
    files = [r for r in rec["files"] if isinstance(r, str) and r not in skip]

    def runs():
        try:
            with open(os.path.join(DIR, "cues-history.json")) as f:
                got = json.load(f)
        except (OSError, ValueError):
            got = []
        return [run for run in got if isinstance(run, dict) and not run.get("undone") and cues.run_since(run, since)]
    # (Dec 20: and every other song a run since the Redo worked out again, a raised VERSION's too: the Undo puts back
    # all the auto cues that went on since, never only the ticked songs, or his cues on the rest stayed replaced)
    files += sorted({r for run in runs() for r in run.get("redone") or {}} - set(files) - skip)
    smartedit.queue(DIR, {"op": "unredo", "files": files, "rst": cuelearn.tags(DIR, files)})

    def history():
        return [run for run in runs() if set(run.get("redone") or {}) & set(files)]
    said = None
    # (a song still waiting may be in a run going now: cues_back waits for it, then puts back what it redid)
    if history() or any((sm.get(r) or {}).get("again") is True for r in files):
        try:
            r = subprocess.run([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--cues-back-only"],
                               input=json.dumps({"files": files, "since": since}), capture_output=True, text=True,
                               timeout=600)
        except subprocess.TimeoutExpired:
            return "That took too long. Try again in a moment."
        said = (r.stderr.strip().splitlines() or [""])[-1][:200] or None
        if said is None and history():  # (not every deck could take it: the one line says which wait)
            said = "Some cues couldn't go back yet. Plug in your USB and close rekordbox, then press Undo again."
    if said is None:
        rec["undone"] = time.time()
        with open(os.path.join(DIR, REDO + ".tmp"), "w") as f:
            json.dump(rec, f, ensure_ascii=False)
        os.replace(os.path.join(DIR, REDO + ".tmp"), os.path.join(DIR, REDO))
    return said


_older = {}  # redo_older's last answer, by the files it came from


def redo_untouched(sm, rels):
    """The songs of rels "Redo untouched songs" takes (smartedit.untouched, the style learnt for each now)."""
    return smartedit.untouched(sm, rels, jload("cues-seen.json"), cuelearn.tags(DIR, rels), cueedit.waiting(DIR))


def redo_key():
    """What redo_older's answer comes from, as its files are now: taken before they are read."""
    def at(name):
        try:
            st = os.stat(os.path.join(DIR, name))
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size
    return (DIR, smartedit.VERSION) + tuple(at(f) for f in (
        smartedit.FILE, smartedit.EDITS, "cues-seen.json", cueedit.EDITS, cuelearn.FILE, cuelearn.STYLE, cuelearn.CLOUD))


def redo_older(sm, have, key):
    """How many songs "Redo untouched songs" would take now, for its button (the page asks often: counted once per
    change of its files, key: redo_key())."""
    key = (key, frozenset(have))
    if _older.get("key") != key:
        n = len(redo_untouched(sm, sorted(have)))
        _older.update(key=key, n=n)
    return _older["n"]


def redo_state(sm, have=None):
    """The last Redo auto cues for the page, kept until the next one: songs marked, still to go, done (worked out
    again), left as they are (a cue of yours seen on a deck as it ran: "mine"; its file or deck copy gone: "gone",
    with any no longer in the library, have), and whether it was undone."""
    rec = jload(REDO)
    files = [r for r in rec.get("files") or [] if isinstance(r, str)]
    if not files:
        return None
    again = [(sm["songs"].get(r) or {}).get("again") if have is None or r in have else "gone" for r in files]
    left, mine, gone = again.count(True), again.count("mine"), again.count("gone")
    return {"t": rec.get("t", 0), "n": len(files), "left": left, "mine": mine, "gone": gone,
            "done": len(files) - left - mine - gone, "skipped": rec.get("skipped", 0) + mine + gone,
            "undone": bool(rec.get("undone"))}


def one_copy(at, plugged):
    """For "Keep one copy of each song": how many of The Crate's copies in "All songs" on the plugged-in USB have a
    twin of the same size in their own folder, and the space they take (None when there are none, or it's on)."""
    cfg = layout.load(DIR)
    if not plugged or not cfg["all"] or cfg["mode"] == "flat" or (cfg["one"] and usb_ask.allows(DIR, at, "one")):
        return None
    home = os.path.join(place.folder(at), layout.ALL)
    try:
        key = (at, os.stat(home).st_mtime, os.stat(place.folder(at)).st_mtime)
    except OSError:
        return None
    hit = ONE_COPY.get("v")
    if hit and hit[0] == key and time.monotonic() - hit[1] < 300:  # (the page asks every few seconds: walk the USB at most every 5 min)
        return hit[2]
    try:
        off, left, freed = layout.doubles(place.folder(at), dry="quick")
    except OSError:
        return None
    out = {"copies": off, "bytes": freed, "left": left} if off else None
    ONE_COPY["v"] = (key, time.monotonic(), out)
    return out


ONE_COPY = {}


def layout_plan(mode):
    """Before a USB layout is picked (layout.py): how many songs each folder would hold, and how many would move on
    the USB that is plugged in. Nothing is touched."""
    cfg = layout.load(DIR)
    cfg["mode"] = mode if mode in layout.MODES else cfg["mode"]
    usb = read("usb.txt").strip()
    at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)
    ready = bool(usb) and os.path.isdir(at) and usb_ask.ready(DIR, at)
    return layout.plan(place.folder(at) if ready else "", dj.library(DIR, OUT), cfg)


def rekordbox_app():
    """rekordbox on this Mac ("" when it isn't installed): the newest one, where its installer puts it."""
    one = os.environ.get("REKORDBOX_APP")  # for tests
    found = [one] if one else sorted(glob.glob("/Applications/rekordbox*/rekordbox.app"), reverse=True) + ["/Applications/rekordbox.app"]
    return next((p for p in found if os.path.isdir(p)), "")


_rb = {"file": "", "on": False, "lock": threading.Lock()}  # the song (music-folder name) waiting to open in rekordbox


def song_now(rel):
    """Where a song is now: converted to AIFF meanwhile (aiff.py), its new file ("" when it's gone)."""
    p = song_path(rel)
    if p:
        return p
    try:
        return next((song_path(new) for new, (old, _) in aiff.history(DIR).items() if old == rel), "")
    except Exception as e:  # never silent
        print(f'rekordbox: where "{rel}" went couldn\'t be read ({e})', file=sys.stderr)
        return ""


def rekordbox_open(rb, rel, p):
    """The song opens in rekordbox, now, or as soon as the decks' run is done (rekordbox's own library is written only
    while rekordbox is closed). Clicking another song meanwhile opens that one instead, even if the run has just
    finished. After 15 minutes it's dropped and the log says so; so is a song the run converted, which opens as its
    AIFF. True: it's waiting."""
    def launch(path):
        subprocess.Popen(["open", "-a", rb, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    with _rb["lock"]:  # (one lock, so the waiter's song and a newer click never both open, in either order)
        if _rb["on"]:
            _rb["file"] = rel
            return True
        if not dj.busy(DIR):
            launch(p)
            return False
        _rb["file"], _rb["on"] = rel, True

    def go():
        end = time.time() + 900
        while dj.busy(DIR) and time.time() < end:
            time.sleep(2)
        with _rb["lock"]:
            song, _rb["file"], _rb["on"] = _rb["file"], "", False
            path = song_now(song)
            if path and not dj.busy(DIR):
                launch(path)
                return
        print(f'rekordbox: "{song}" wasn\'t opened: ' + ("the decks were still being updated after 15 minutes"
              if path else "it isn't in your music folder any more"), file=sys.stderr)
    threading.Thread(target=go, daemon=True).start()
    return True


def kbps_of(s):
    """A song's bitrate as the page shows it: lossy kinds only (0 for the rest, and when it can't be read)."""
    if not s["rel"].lower().endswith((".mp3", ".m4a", ".aac", ".mp4", ".ogg", ".opus")):
        return 0
    try:
        return round(s["bitrate"]) or lossy_kbps(os.path.join(OUT, s["rel"]))
    except (OSError, TypeError, ValueError):
        return 0


def low_song(s):
    """Below gig quality (friend.low: an MP3 under 320, an AAC under 256)."""
    return friend.low(os.path.splitext(s["rel"])[1].lower(), kbps_of(s))


TYPES = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff",
         ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg"}


def same_song():
    """Library copies close to a song still to get but not certain (freedl.have): one "Same song?" tap each."""
    out = []
    for link, q in freedl.asking(DIR).items():
        rel = os.path.relpath(q.get("file", ""), OUT)
        if song_path(rel):
            out.append({"link": link, "name": q.get("name", ""), "file": rel,
                        "secs": q.get("secs", 0), "fileSecs": q.get("fileSecs", 0)})
    return out


def song_path(rel):
    """Where a song of the music folder is ("" for anything that isn't one: the page only ever plays or shows those)."""
    root = os.path.normpath(OUT)
    p = os.path.normpath(os.path.join(root, str(rel)))
    ok = rel and p.startswith(root + os.sep) and os.path.splitext(p)[1].lower() in TYPES and os.path.isfile(p)
    return p if ok else ""


def better_back(file, gone=False):
    """After "Wrong or bad file" on the page (soulseek.bad). A better copy that was itself thrown back goes on being
    looked for, for a month: its row moves from the to-get list back to better.tsv (the to-get list is SoundCloud's,
    rewritten at each sync), with the day. And a song you threw away (gone: Delete, Don't get this song) while a better
    copy was being looked for is looked for no more."""
    with soulseek.locked(DIR):
        tsv = os.path.join(DIR, "to-buy.tsv")
        try:
            with open(tsv) as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []
        ours = lambda l: l.split("\t")[1:2] and l.split("\t")[1].startswith("better:")
        back = [l.split("\t") for l in lines if ours(l)]
        rows = was = friend.wanted(DIR)
        if back:
            with open(tsv + ".tmp", "w") as f:
                f.writelines(l + "\n" for l in lines if not ours(l))
            os.replace(tsv + ".tmp", tsv)
            for p in back:
                old = next((r for r in rows if r[1] == p[1]), None)
                rows = [r for r in rows if r[1] != p[1]] + [[p[0], p[1], "", p[3] if len(p) > 3 else "",
                                                             old[4] if old else "", old[5] if old else "",
                                                             old[6] if old else file, time.strftime("%F")]]
        if file and (gone or not back):  # gone: deleted or ignored, so no better copy of it is wanted at all
            rows = [r for r in rows if r[6] != file]
        if rows != was:
            friend.save_wanted(DIR, rows)


def link_of(file, p):
    """The playlist link a file on the Mac is (for "Don't get this song"): its Soulseek or free-link record, else the
    playlist song of its name, else a SoundCloud link written inside it that is a playlist song. "" when none is."""
    by_name, by_link, by_path = song_of()
    if p in by_path:
        return by_path[p][0]
    stem = os.path.splitext(os.path.basename(file))[0]
    if soulseek.norm(stem) in by_name:
        return by_name[soulseek.norm(stem)]
    return next((u for u in soulseek.links_inside(p) if u in by_link), "")


def song_do(body):
    """The ⋯ menu beside a song (both pages). "ok": the song is fine as it is, so no check doubts it again (okmark.py);
    "unok" takes that back; "delete": to the Trash (never rm), and its USB copy goes too (usb-thrown.tsv), but unlike
    "Wrong or bad file" it isn't looked for again and nobody is banned. "ignore" ("Don't get this song") is a delete
    that also puts its link on the never-get list (ignore.py), so no sync, Soulseek search or free link brings it back.
    Both take it out of rekordbox on this Mac too, once rekordbox is closed (dj.forget). Returns an error line, or
    None when done."""
    do, file = str(body.get("do", "")), str(body.get("file", ""))
    if do == "ignore" and not file:  # a song still to get, by its link: off the to-get list and never back
        return None if ignore.add(DIR, str(body.get("link", "")), str(body.get("name", ""))) else "That isn't a song's link."
    if do == "unok":
        okmark.unmark(DIR, file)
        return None
    p = song_path(file)
    if not p:
        return "That file isn't on your Mac any more."
    if do == "ok":
        return None if okmark.mark(DIR, OUT, file) else "That file isn't on your Mac any more."
    if do in removed.WHERE:  # Remove from USB, Remove from Mac, Delete everywhere
        return remove_songs({"where": do, "files": [file]})[0]
    if do not in ("delete", "ignore"):
        return "Which action?"
    link = link_of(file, p) if do == "ignore" else ""
    with soulseek.locked(DIR):
        try:
            size = os.path.getsize(p)
        except OSError:
            return "That file isn't on your Mac any more."
        to = soulseek.trash(DIR, p, "deleted")
        if not to:
            return "That file couldn't be moved to the Trash."
        with open(os.path.join(DIR, soulseek.USB_THROWN), "a") as f:
            f.write(f"{p}\t{size}\n")
        dj.forget(DIR, p)
    said = None
    if do == "ignore" and not ignore.add(DIR, link, os.path.splitext(os.path.basename(file))[0], file, to):
        said = "Moved to the Trash, but it couldn't go on the never-get list (no link and no name to know it by)."
    better_back(file, gone=True)  # a better copy being looked for: looked for no more
    dj_change("playlist", 0)  # the decks' playlists follow, and its copy on the USB goes (now, or when the USB is next in)
    return said


def unskip(ident):
    """Undo of "Don't get this song" ("ig:<id>", or a bare id from Options on /dj) or of "Wrong or bad file"
    ("tb:<when>:<bytes>"), from the toast, the main page's Skipped tab and Options (skipped.py). The file comes back
    from the Trash when it's there and the song is still to get; else the song is back on the to-get list and looked
    for at once. Error line or None."""
    ident = str(ident or "")
    if ident.startswith("tb:"):
        err, how = skipped.unthrow(DIR, OUT, ident)
    else:
        k = ident[3:] if ident.startswith("ig:") else ident
        back = [r for r in removed.load(DIR) if r["where"] != "usb"
                and (ignore.key(r.get("link", "")) or "name:" + ignore.fold(r.get("name", ""))) == k]
        for r in back:  # a Remove from Mac or Delete everywhere: its own Undo brings the file back
            said = unremove("rel:" + r["rel"])
            if said:  # not back: the song stays skipped, and its Undo stays
                return said
        err, how, p = skipped.unignore(DIR, OUT, k)
        if back:
            err = None  # unremove took it off the never-get list already
        if p:
            dj.unforget(DIR, p)
    if err:
        return err
    if how == "back":
        dj_change("playlist", 0)  # into the decks' playlists again, and onto the USB at its next copy
    elif how == "again":
        search_again()
    return None


def remove_songs(body):
    """Remove from USB, Remove from Mac and Delete everywhere, for one song or the ticked ones (removed.py). "usb":
    off the USB (its copy to the USB's Trash), kept on the Mac. "mac": its file to the Trash and never got again, kept
    on the USB and its decks. "all": both, and out of rekordbox on this Mac once it is closed. Returns (an error
    line or None, what happened: {"id": the Undo's id, "n": how many})."""
    where, files = str(body.get("where", "")), body.get("files")
    if where not in removed.WHERE:
        return "Which one?", {}
    files = [f for f in (files if isinstance(files, list) else []) if isinstance(f, str) and f][:5000]
    if not files:
        return "Tick a song first.", {}
    lib = {s["rel"]: s for s in dj.library(DIR, OUT)} if where == "mac" else {}
    only = {unicodedata.normalize("NFC", r["rel"]): r for r in removed.usb_only(DIR)}
    offusb = removed.off_usb(DIR)  # already taken off the USB: Remove from Mac now leaves it nowhere, so it's "all"
    bid, now, rows, gone = removed.batch(), time.strftime("%F %R"), [], []
    with soulseek.locked(DIR):
        for rel in dict.fromkeys(files):
            was = only.get(unicodedata.normalize("NFC", rel))
            if was:  # only on the USB now: off the Mac already, so only taking it off the USB means anything
                if where != "mac":
                    with open(os.path.join(DIR, soulseek.USB_THROWN), "a") as f:
                        f.write(f"{os.path.join(OUT, was['rel'])}\t{was.get('size', 0)}\n")
                    rows.append({**was, "id": bid, "where": "all", "when": now})
                continue
            p = song_path(rel)
            if not p:
                continue
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            how = "all" if where == "mac" and unicodedata.normalize("NFC", os.path.relpath(p, OUT)) in offusb else where
            row = {"id": bid, "rel": os.path.relpath(p, OUT), "where": how, "size": size, "when": now,
                   "name": os.path.splitext(os.path.basename(p))[0]}
            if where != "usb":
                row["link"] = link_of(rel, p)
                if how == "mac" and rel in lib:  # what its decks on the USB keep showing
                    row["song"] = json.loads(json.dumps({k: v for k, v in lib[rel].items() if k not in ("at", "was")}, default=str))
                to = soulseek.trash(DIR, p, "removed" if how == "mac" else "deleted")
                if not to:
                    continue
                row["trash"] = to
                if how == "all":
                    with open(os.path.join(DIR, soulseek.USB_THROWN), "a") as f:
                        f.write(f"{p}\t{size}\n")
                dj.forget(DIR, p)
                gone.append(row["rel"])
            rows.append(row)
        removed.add(DIR, rows)
    for r in rows:
        if r["where"] != "usb" and (r.get("link") or r.get("name")):  # (outside the to-get list's lock: ignore takes it too)
            ignore.add(DIR, r.get("link", ""), r.get("name", ""), r["rel"])
    for rel in gone:
        better_back(rel, gone=True)  # a better copy being looked for: looked for no more
    if not rows:
        return "Those songs aren't on your Mac any more.", {}
    dj_change("playlist", 0)  # the decks' lists follow, and the USB's copies go (now, or when the USB is next in)
    return None, {"id": bid, "n": len(rows)}


def unremove(ident):
    """Undo of a Remove or Delete everywhere: the whole press (its id), or one song ("rel:" + its place). Files come
    back from the Trash, the song may be got again, and the USB gets its copy back now when it is plugged in (else at
    the next copy). Error line or None."""
    rows = removed.take(DIR, str(ident or ""))
    if not rows:
        return "That's already undone."
    back = {os.path.join(OUT, r["rel"]) for r in rows if r["where"] == "all"}
    if back:  # its USB copy is no longer to go (if it went already, the next copy puts it back)
        with soulseek.locked(DIR):
            t = os.path.join(DIR, soulseek.USB_THROWN)
            try:
                with open(t, errors="replace") as f:
                    lines = f.readlines()
                keep = [l for l in lines if l.split("\t", 1)[0] not in back]
                if keep != lines:
                    with open(t + ".tmp", "w") as f:
                        f.writelines(keep)
                    os.replace(t + ".tmp", t)
            except OSError:
                pass
    stuck = []
    for r in rows:
        if r["where"] == "usb":
            continue
        to = os.path.join(OUT, r["rel"])
        t = r.get("trash", "")
        if t and os.path.isfile(t):
            if os.path.lexists(to) or not os.path.realpath(to).startswith(os.path.realpath(OUT) + os.sep):
                stuck.append(r)  # another file has that name now: never overwritten
                continue
            try:
                os.makedirs(os.path.dirname(to), exist_ok=True)
                shutil.move(t, to)
            except OSError:
                stuck.append(r)
                continue
        elif not os.path.isfile(to):
            stuck.append(r)
            continue
        ignore.remove(DIR, ignore.key(r.get("link", "")) or "name:" + ignore.fold(r.get("name", "")))
        dj.unforget(DIR, to)
    if stuck:
        removed.add(DIR, stuck)  # still where they were: the Undo stays on the page
    usb = read("usb.txt")
    try:
        if not (any(r["where"] != "mac" for r in rows) and usb
                and os.path.isdir(os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb))):
            raise OSError
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=pressed(main_press()))  # back on Main now (your press);
        # usb.sh updates the decks after its copy
    except OSError:
        dj_run(0)
    if stuck:
        return (f"{len(stuck)} couldn't come back: no longer in the Trash, or another file has that name now. "
                "The Undo stays here.")
    return None


def genre_name(raw):
    """A genre name as typed, tidied; "" when it can't be one."""
    name = " ".join(str(raw or "").split())[:40]
    return name if name and name.isprintable() and name != genres.NONE else ""


def follow():
    """A song's file changed (details added or taken out again): the decks' lists follow, and the USB's copy when it
    is plugged in."""
    usb = read("usb.txt")
    if usb and os.path.isdir(os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)):
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    else:
        dj_run(5)
    return None


def fix_post(path, body):
    """The song list's buttons: the ticked songs become AIFFs (or one goes back), get their missing cover and details
    looked up (or one put back, or your pick of the candidates written), or go onto the USB. Ticking and pressing is
    the yes. Each runs on its own and the decks' lists follow when it is done."""
    lib = dj.library(DIR, OUT)
    have = {s["rel"] for s in lib}
    names = lambda v: [r for r in (v if isinstance(v, list) else [v]) if isinstance(r, str) and r in have]
    if path == "/api/dj/usb-ok":  # the same answer as on the main page, from this page
        return usb_answer(body.get("yes"), body.get("id"))
    if path == "/api/dj/cues":  # Undo: the cues the last run replaced go back (dj.py waits for a run in flight)
        try:
            r = subprocess.run([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--cues-back"],
                               capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return "That took too long. Try again in a moment."
        return (r.stderr.strip().splitlines() or [""])[-1][:200] or None
    if path == "/api/dj/put":
        usb = read("usb.txt")
        if not usb or not os.path.isdir(os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)):
            return f"Plug in {usb or 'your USB'} first."
        subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=pressed(main_press()))  # (Put back: Main alone)
        return None
    if not os.path.exists(dj.PY):
        return "The DJ tools aren't set up on this Mac yet."
    kind = path.rsplit("/", 1)[1]
    if kind == "aiff" and "auto" in body:
        rec = aiff.load(DIR)
        rec["auto"] = bool(body["auto"])
        aiff.save(DIR, rec)
        return None
    if kind == "mp3" and ("on" in body or "to" in body):  # your songs as 320 MP3s, the lossless originals in iCloud (mp3.py)
        rec = mp3.load(DIR)
        if "to" in body:  # Options, "Lossless songs become": MP3 320, AAC 256 (M4A), AIFF (aiff.py) or left as they are
            if body["to"] not in (*mp3.TO, "aiff", "keep"):
                return "Pick one of the formats shown."
            was, rec["on"] = (rec["on"], rec["to"]), body["to"] in mp3.TO
            rec["to"] = body["to"] if rec["on"] else rec["to"]
            a = aiff.load(DIR)
            a["auto"] = body["to"] == "aiff"
            aiff.save(DIR, a)
            go = rec["on"] and was != (True, rec["to"])
        else:
            rec["on"] = go = bool(body["on"])
        mp3.save(DIR, rec)
        if go:
            fix_start("mp3", "pick", json.dumps(mp3.waiting(DIR, OUT)))  # the ones already here, now
        return None
    if kind == "details" and "auto" in body:
        details.save(DIR, {**details.load(DIR), "auto": bool(body["auto"])})
        return None
    if kind == "details" and "pick" in body:  # your pick among the candidates of a song that needs a look
        rel, n = names(body["pick"]), body.get("n")
        if not rel or not isinstance(n, int):
            return "That song isn't in your library any more."
        r = subprocess.run([dj.PY, os.path.join(DIR, "details.py"), "pick", DIR, OUT, rel[0], str(n)],
                           capture_output=True, text=True, timeout=90)
        if r.returncode:
            return "Couldn't write that one: " + (r.stderr.strip().splitlines() or ["no reason given"])[-1][:160]
        return follow()
    if kind == "naming":  # naming.py: a title and artist that are mixed up, put right
        how = next((k for k in ("fix", "set", "undo", "fine") if k in body), "")
        if not how:  # the ticked songs, or every song whose name looks off, in one go
            rels = [] if body.get("all") is True else names(body.get("files"))
            if not rels and body.get("all") is not True:
                return "Tick the songs first."
            if not fix_start("naming", "fix", "\n".join(rels)):
                return "Still working on the last ones. Try again when it's done."
            return None
        rel = names(body[how])
        if not rel or (how == "set" and not isinstance(body.get("n"), int)):
            return "That song isn't in your library any more."
        if how == "fine":  # your word that the name is right: not asked about again
            s = next(s for s in lib if s["rel"] == rel[0])
            naming.fine(DIR, rel[0], s["artist"], s["title"])
            return None
        cmd = {"fix": ["one", DIR, OUT, rel[0]], "set": ["set", DIR, OUT, rel[0], str(body.get("n"))],
               "undo": ["undo", DIR, OUT, rel[0]]}[how]
        try:
            r = subprocess.run([dj.PY, os.path.join(DIR, "naming.py"), *cmd], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "That took too long. Try again in a moment."
        if r.returncode:
            return "Couldn't fix that one: " + (r.stderr.strip().splitlines() or ["no reason given"])[-1][:160]
        return None if how == "fix" and '"fixed"' not in r.stdout else follow()
    back = "undo" in body
    rels = names(body.get("undo") if back else body.get("files"))
    if not rels:
        return "Tick the songs first."
    if kind == "details" and back:
        try:
            subprocess.run([dj.PY, os.path.join(DIR, "details.py"), "undo", DIR, OUT, *rels[:200]],
                           capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            return "That took too long. Try fewer songs at once."
        return follow()
    how = ("undo" if back else "deep" if body.get("deep") is True else "pick") if kind == "aiff" else \
        ("undo" if back else "pick") if kind == "mp3" else "fill"
    if not fix_start(kind, how, json.dumps(rels) if kind in ("aiff", "mp3") else "\n".join(rels)):
        return "Still working on the last ones. Try again when it's done."
    return None


def to_convert(rec):
    """Is this song still to become what "Lossless songs become" says? (rel -> bool; rec: aiff.load()). Opens no file:
    the page asks every few seconds. A song the converter left as it is for good (its "skip": another file by that
    name, say) has its own question elsewhere, and a friend's songs stay as they came."""
    m = mp3.load(DIR)
    if m["on"]:
        no = set(m["kept"]) | set(m["skip"]) | set(friend.load(DIR)["songs"])
        return lambda rel: rel.lower().endswith(mp3.KINDS) and rel not in no
    if rec["auto"]:
        no = set(rec["skip"])
        return lambda rel: rel.lower().endswith(".flac") and rel not in no
    return lambda rel: False


def lossless_to(rec):
    """What your lossless songs become (Options, "Lossless songs become"): "mp3" or "m4a" (mp3.py), "aiff" (new FLACs,
    aiff.py) or "keep". rec: aiff.load()."""
    m = mp3.load(DIR)
    return m["to"] if m["on"] else "aiff" if rec["auto"] else "keep"


def paste_goes_to(url, text):
    """Where a song list pasted in the one box goes: "liked" (his Liked Songs: no Spotify playlist is chosen),
    "playlist" (plainly the chosen Spotify playlist: the whole of what Spotify shows for it, and little else) or
    "ask" (anything else: he picks, so neither list is ever replaced by a guess)."""
    if playlists.service(url) != "spotify":
        return "liked"
    got = set(playlists.SONG.findall(text))
    try:
        shown = [t["link"].rpartition("/")[2] for t in playlists.spotify(url)["tracks"]]
    except Exception:
        return "ask"  # Spotify didn't answer
    if shown and len(shown) < playlists.SPOTIFY_CAP and all(i in got for i in shown) and len(got) <= len(shown) + 10:
        return "playlist"
    return "ask"


OTHER_GENRE = "Other"  # where a deleted genre's songs can go (dj.html): a genre of that name, filed as not EDM


def edit_key(path, body):
    """The edit a Cue Editor save carries a version for (oneflight.py): a song's cues, or its beat grid as you set it
    (an Undo or Reset is a step on what's there now, never stale). None for the rest, a song only on the USB, and a
    page from before versions (it sends no "v")."""
    f = body.get("file")
    if "v" not in body or not isinstance(f, str) or not f or usbedit.mine(f):
        return None
    if path == "/api/dj/padcues":
        return "cue:" + f
    if path == "/api/dj/grid" and not any(body.get(k) for k in ("undo", "reset", "older")):
        return "grid:" + f
    return None


def dj_post(path, body):
    """The DJ library page's buttons. Returns an error line, or None when done."""
    if path == "/api/dj/recognise":  # the AcoustID key for recognising songs by their sound; "" switches it off
        key, file = "".join(str(body.get("key", "")).split()), os.path.join(DIR, recognise.KEY_FILE)
        if key and not re.fullmatch(r"[A-Za-z0-9]{6,40}", key):
            return "That doesn't look like an AcoustID key: it's the short code under \"API key\" on your application's page."
        if key:
            with open(os.open(file + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(key + "\n")
            os.replace(file + ".tmp", file)
        elif os.path.exists(file):
            os.remove(file)
        dj_run(0)
        return None
    if path == "/api/dj/copy":  # songs from another USB into your library (friend.py), on its own: it can take a while
        usb, ids = str(body.get("usb", "")), body.get("lists")
        if usb not in friend.volumes():
            return "That USB isn't plugged in any more."
        if isinstance(ids, list) and len(ids) > 10000:
            return "Up to 10,000 songs at a time: tick a playlist or folder for more."
        if not isinstance(ids, list) or not ids or not all(
                isinstance(i, str) and re.fullmatch(r"rb:(all|\d+)|tree:Contents|dir:[^\x00-\x1f]{1,400}|song:[0-9a-f]{10}", i)
                for i in ids):
            return "Tick what to copy first."
        if friend.progress(DIR):
            return "A copy from another USB is still running."
        with open(os.path.join(DIR, ".copy-last.json"), "w") as f:  # (Copy again, if it stops: never copied twice)
            json.dump({"usb": usb, "lists": ids}, f)
        p = subprocess.Popen([sys.executable, os.path.join(DIR, "friend.py"), "copy", DIR, OUT, usb],
                             start_new_session=True, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        with open(os.path.join(DIR, friend.PROGRESS), "w") as f:  # shown at once; the copy keeps it up from here
            json.dump({"pid": p.pid, "usb": usb, "done": 0, "total": 0}, f)
        p.stdin.write(json.dumps(ids).encode())
        p.stdin.close()
        threading.Thread(target=p.wait, daemon=True).start()
        return None
    if path in ("/api/dj/aiff", "/api/dj/mp3", "/api/dj/details", "/api/dj/naming", "/api/dj/put", "/api/dj/usb-ok", "/api/dj/cues"):
        return fix_post(path, body)
    if path == "/api/dj/deckcues":  # cues and grids from your decks' streamed songs (streamcues.py)
        return deck_cues_post(body)
    if path == "/api/dj/cue-mend":  # cues a deck import moved by mistake: Put them back, its Undo, the X (cuemend.py)
        return cue_mend_post(body)
    if path == "/api/dj/dupes":  # the Duplicates list (dupes.py): Merge one, Merge all safe ones, Keep both
        import dupes
        pair = lambda v: [str(x) for x in v][:3] if isinstance(v, list) and len(v) >= 2 else None
        if body.get("twins"):  # the songs twice on your USB (usb_twins.py): Merge, Undo
            return twins_post(body["twins"], body.get("shown") if isinstance(body.get("shown"), dict) else None)
        if body.get("engine"):  # one of Engine DJ's copies on your USB
            return dupes_engine_post(body)
        if body.get("no"):  # × Keep both
            if not pair(body["no"]):
                return "Nothing to do."
            dupes.apart(DIR, *pair(body["no"])[:2])
            return None
        if body.get("unno"):  # its Undo
            return dupes.unapart(DIR, *pair(body["unno"])[:2], str(body.get("why") or "")) or None \
                if pair(body["unno"]) else "Nothing to do."
        if body.get("unwait"):  # × on a merge waiting for rekordbox to close: it's let go, nothing done
            if pair(body["unwait"]):
                dupes.unwait(DIR, *pair(body["unwait"])[:2])
            return None
        if dj.busy(DIR):
            return BUSY
        lib, app = dj.library(DIR, OUT), decks_open()
        seen = str(body.get("seen") or "") or None
        if pair(body.get("merge")):
            k, o = pair(body["merge"])[:2]
            if app:  # (nothing goes to the Trash, no cue or grid changes, while it's open)
                g = dupes.find(DIR, OUT, lib, k, o)
                if g is None or g["keep"] != k or (seen and seen != g["seen"]):
                    return dupes.CHANGED if g else "Those two aren't listed as the same song any more."
                dupes.wait(DIR, k, o, app, bool(body.get("grid")), seen)
                return None
            return dupes_locked(lambda: dupes.merge(DIR, OUT, lib, k, o, say=log_line, grid=bool(body.get("grid")),
                                                    seen=seen)) or None
        if isinstance(body.get("all"), list) or isinstance(body.get("engines"), list):
            pairs = [p for p in map(pair, body.get("all") or []) if p]
            ens, usb, sm = [p for p in map(pair, body.get("engines") or []) if p], usb_plugged(), smartedit.view(DIR)
            if ens and not usb:
                return "Plug in your USB first."
            if ens and "Engine DJ" in apps_open():  # (Engine DJ's copies wait for it to close)
                now = {g["gone"]: g for g in dupes_now(lib, sm) if g["where"] == "engine" and g["safe"]}
                for k, o, *was in ens:
                    if o in now and now[o]["keep"] == k and (was or [now[o]["seen"]])[0] == now[o]["seen"]:
                        g = now[o]
                        dupes.wait(DIR, k, o, "Engine DJ", seen=g["seen"], engine={
                            "deck": g["deck"], "crate": g["crate"], "lib": g["lib"],
                            "label": os.path.basename(usb.rstrip("/"))})
                ens = []
            if pairs and app:
                now = {(g["keep"], g["gone"]): g for g in dupes.groups(DIR, OUT, lib, sm)
                       if g["where"] == "mac" and g["safe"]}
                for k, o, *was in pairs:
                    if (k, o) in now and (was or [now[(k, o)]["seen"]])[0] == now[(k, o)]["seen"]:
                        dupes.wait(DIR, k, o, app, False, now[(k, o)]["seen"])
                pairs = []
            if not pairs and not ens:
                return None

            def work(step):  # (Engine DJ's in one go, one backup, then the Mac's one by one)
                n, left = dupes.engine_merge(DIR, OUT, lib, usb, ens, sm, safe_only=True) if ens else (0, [])
                if ens:
                    step(len(ens), len(ens) + len(pairs))
                if pairs:
                    m, more = dupes.merge_all(DIR, OUT, lib, pairs, sm, say=log_line,
                                              step=lambda i, of: step(len(ens) + i, len(ens) + of))
                    n, left = n + m, left + more
                return n, left
            return dupes_merging(work, len(ens) + len(pairs)) or None
        return "Nothing to do."
    if path == "/api/dj/twins":  # the same song twice (twins.py): make one, keep both, or Undo one made
        a, b = str(body.get("a", "")), str(body.get("b", ""))
        if body.get("undo"):  # (as a merge: the decks' libraries held, and while a deck is open it waits)
            rel = str(body["undo"])
            m = next((m for m in reversed(twins.load(DIR)["merged"]) if m["gone"] == rel and not m.get("final")), None)
            if m is None:
                return "That copy wasn't merged."
            if twins.gone_for_good(m):  # its file was emptied from the Trash: nothing comes off the copy that stayed
                return (twins.undo(DIR, OUT, rel, clear=True) or None) if body.get("clear") else twins.EMPTIED
            if dj.busy(DIR):
                return BUSY
            import dupes
            app = decks_open()
            if app:
                dupes.wait(DIR, m["keep"], rel, app, undo=True)
                return None
            return dupes_locked(lambda: twins.undo(DIR, OUT, rel)) or None
        elif a and b and any(q["a"] in (a, b) and q["b"] in (a, b) for q in twins.load(DIR)["ask"]):
            q = next(q for q in twins.load(DIR)["ask"] if q["a"] in (a, b) and q["b"] in (a, b))
            if body.get("one"):  # made one now, your cues and grid moved over (dupes.py)
                if dj.busy(DIR):
                    return BUSY
                import dupes
                lib = dj.library(DIR, OUT)
                g = dupes.find(DIR, OUT, lib, q["a"], q["b"])
                if g is None:
                    return "Those two aren't listed as the same song any more."
                if decks_open():  # (waits for it to close: dupes.wait)
                    dupes.wait(DIR, g["keep"], g["gone"], decks_open(), False, g["seen"])
                    return None
                return dupes_locked(lambda: dupes.merge(DIR, OUT, lib, g["keep"], g["gone"], say=log_line,
                                                        seen=g["seen"])) or None
            else:
                twins.answer(DIR, a, b, False)
                said = None
        else:
            return "That question has already been answered."
        if not said:
            dj_run()  # (kept both: the decks follow)
        return said
    if path == "/api/dj/backup":  # the USB's backups, on this Mac or in iCloud Drive (backup.py), each on its own
        usb, kept = read("usb.txt").strip(), backup.status(DIR)["sticks"]
        at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)
        if "songs" in body:  # songs that are only on the USB are kept too, or not
            backup.save(DIR, body["songs"] is True)
            return None
        if "place" in body:  # where the backups are kept: off, this Mac, your iCloud Drive or your own cloud (both
            if body["place"] not in backup.PLACES:  # spare this Mac's room)
                return "Not a place a backup can go."
            if body["place"] == "icloud" and not backup.cloud():
                return ("iCloud Drive can't be opened on this Mac. Turn it on in System Settings (or allow The Crate, "
                        "if your Mac asks), then choose it again.")
            if body["place"] == "own" and not owncloud.kind(DIR):
                return "Sign in to your own cloud first (OneDrive, Dropbox or pCloud, just below)."
            backup.save(DIR, place=body["place"])
            if body["place"] == "off" or not usb or not os.path.isdir(at) or backup.progress(DIR):
                return None  # the next backup goes there
            body = {"now": True}  # with the USB plugged in, the first backup there starts right away
        if "fine" in body:  # "It's fine": the USB once seen damaged is no longer offered a repair
            if any(s["name"] == body["fine"] for s in kept):
                backup.fine(DIR, body["fine"])
            return None
        main = usb_plugged()  # your main USB, by its id: never another stick under its name (usbroles.py)
        if not main:
            if "restore" in body and usb and os.path.isdir(at):
                return f'This is a different USB from your main "{usb}". Choose Use as main for it first.'
            return "Plug in your USB first."
        at = main
        if backup.progress(DIR):
            return "A backup is already at work."
        job = ["run", DIR, at, OUT, "now"]
        if "restore" in body:  # your press on "Put it back" is the yes; what is on the USB now is backed up first
            r = body["restore"] if isinstance(body["restore"], dict) else {}
            if not any(s["name"] == r.get("name") and any(x["id"] == r.get("day") and x["ok"] for x in s["snaps"]) for s in kept):
                return "That backup is not on this Mac any more."
            uid = usbroles.which(DIR, at)[0]
            # (the page's own press names the stick it showed, by its id: another chosen as main since, in another
            # tab, is never written. repair_usb, here on this Mac, checks its stick itself)
            if "target" in body and (not uid or body["target"] != uid):
                return "Your main USB changed since this page showed it: look again, and nothing on it was changed."
            job = ["restore", DIR, at, OUT, r["name"], r["day"], uid]  # (that very stick)
        elif not body.get("now"):
            return "Not something a backup can do."
        with open(os.path.join(DIR, "dj.log"), "a") as log:
            p = subprocess.Popen([sys.executable, os.path.join(DIR, "backup.py")] + job, start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=log)
        threading.Thread(target=p.wait, daemon=True).start()
        return None
    if path == "/api/dj/owncloud":  # your own cloud (owncloud.py, rclone): its own sign-in page opens in your browser
        k = body.get("connect")
        if k is not None:
            if k not in owncloud.KINDS:
                return "Not a cloud The Crate can use."
            if owncloud.connecting(DIR):
                return "A sign-in is already open in your browser: finish it there (or close it), then try again."
            with open(os.path.join(DIR, "dj.log"), "a") as log:
                p = subprocess.Popen([sys.executable, os.path.join(DIR, "owncloud.py"), "connect", DIR, k],
                                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=log)
            threading.Thread(target=p.wait, daemon=True).start()
            return None
        if body.get("disconnect") is True:  # The Crate lets go of it; the backups there stay
            if backup.alive(DIR) or backup.progress(DIR) is not None:  # (a backup, its songs, or a repair)
                return "A backup is at work: try again once it is done."
            owncloud.disconnect(DIR)
            if backup.load(DIR)["place"] == "own":
                backup.save(DIR, place="mac")
            return None
        return "Not something your own cloud can do."
    if path == "/api/dj/layout":  # how the songs sit inside The Crate's folder on the USB (layout.py: one folder, or
        mode, other = body.get("mode"), body.get("other")  # by genre), and which genres aren't EDM. The run files them.
        every = body.get("all")  # "All songs" beside them, or not (turned on from here: a list, one copy of each song)
        if (mode is not None and mode not in layout.MODES) or (other is not None and not isinstance(other, list)) or \
                (every is not None and not isinstance(every, bool)):
            return "That isn't one of the folder layouts."
        layout.save(DIR, mode, other, every, True if every is True else None)
        dj_run(0)
        return None
    if path == "/api/dj/onecopy":  # "All songs" as one copy of each song (layout.onecopy). yes: your Go ahead for the
        usb = read("usb.txt").strip()  # plugged-in stick, so its doubles come off; no: the copies are made again
        at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)
        if body.get("yes") is True:
            if not usb or not os.path.isdir(at):
                return "That drive isn't plugged in."
            try:
                if not usb_ask.allow(DIR, at, "one"):
                    return "Say Go ahead for this USB first."
            except OSError:
                return "Couldn't note your answer. Try again."
            layout.save(DIR, one=True)
            ONE_COPY.clear()
        elif body.get("yes") is False:
            layout.save(DIR, one=False)
        else:
            return "Yes or no?"
        dj_run(0)
        return None
    if path == "/api/dj/place":  # where The Crate's folder sits on a USB, and its name (place.py). The run moves
        usb, inside, name = read("usb.txt").strip(), body.get("in") or "", body.get("name") or ""  # that one folder.
        at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", usb)
        if not isinstance(inside, str) or not isinstance(name, str):
            return "That isn't a folder's name."
        try:
            new = place.rel(place.check(inside, name))
            if usb and os.path.isdir(at) and place.taken(at, new):  # a folder of yours is never taken for The Crate's
                return f'"{usb}" already has a "{new.replace(os.sep, "/")}" of yours with things in it. Pick another name.'
            place.save(DIR, inside, name, at if usb else "")
        except ValueError as e:
            return str(e)
        dj_run(0)
        return None
    if path == "/api/dj/learn":  # smart cues learn from songs you cued (cuelearn.py): mark, unmark, learn, reset
        op = body.get("op")
        if op in ("mark", "unmark"):
            rel = body.get("f")
            if not isinstance(rel, str) or not song_path(rel):
                return "not found"
            cuelearn.mark(DIR, rel, op == "mark")
            return None
        if op == "teach":  # the Cue Editor's Learn: marks the song and learns, quick presses in one Learn
            rel = body.get("f")
            if not isinstance(rel, str) or not song_path(rel):
                return "not found"
            cuelearn.mark(DIR, rel, True)
            learn_go(True, quiet=3)
            return None
        if op == "learn":
            if not cuelearn.marked(DIR):
                return "Mark songs you cued the way you want first."
            return None if learn_go() else "It's learning already."
        if op == "reset":
            if _learning.locked():
                return "It's learning now. Try again when it's done."
            cuelearn.reset(DIR)
            dj_run(0)
            return None
        return "bad request"
    if path == "/api/dj/cloud":  # The Crate cloud (cloud.py): connect this Mac with a code, on/off, send now, leave
        return cloud_post(body)
    if path == "/api/dj/sync-plan":  # Send to decks pressed: what it will change, for the sheet
        safe_plan()
        return None
    if path == "/api/dj/sync-answer":  # the sheet's Go, its "Don't ask again", the chip's Review
        return safe_answer(body)
    if path == "/api/dj/sync-undo":  # Sync history: Undo, or Redo
        return safe_undo(body)
    if path == "/api/dj/sync-cancel":  # the Undo from the phone waiting in the cloud: Cancel
        return safe_cancel(body)
    if path == "/api/dj/options":  # the page's Options (dj.py's): cue points kept in step, Liked Songs kept apart
        err = dj.set_options(DIR, body)
        if not err and set(body) - NOT_DECKS:  # (not the decks'; "helper" is the free run's; the sheet's asks)
            dj_run(0)
        return err  # (Main app only sets it: its grids go to the other apps at Match them, gridedit.CHECK "match")
    if path == "/api/dj/grid-match":  # Match them: the main app's beat grid into every other app, at the next run
        gridedit.check_put(DIR, match=True)
        dj_run(0)
        return None
    if path == "/api/dj/grid-both":  # the songs moved in two apps: Undo (the app that lost gets its own grid back,
        c = gridedit._read(DIR, gridedit.CHECK)  # and keeps it; the other app's stays) or X (as is)
        if body.get("undo"):
            for b in c.get("both") or []:
                rel = str(b.get("rel") or "")
                if rel:
                    gridedit.keep_lost(DIR, rel, b.get("lost"))
        gridedit.check_put(DIR, both=[])
        if body.get("undo"):
            dj_change("grid", 8)
        return None
    if path == "/api/dj/dead-clear":  # Clear: rekordbox's rows whose song is gone for good leave it once it's closed
        n = dj.clear_dead(DIR, undo=bool(body.get("undo")))
        if not n:
            return "Nothing to clear." if not body.get("undo") else "They've already left rekordbox."
        if not body.get("undo"):
            dj_run(0)
        return None
    if path == "/api/dj/rekordbox-later":  # the banner's Later: hidden until more songs wait (waiting.py)
        waiting.later(DIR)
        return None
    if path == "/api/dj/rekordbox-quit":  # the banner's Quit rekordbox: asked to quit as Cmd+Q would (it saves first);
        if rb_running():  # when it has closed, rekordbox_closes() finishes the USB at once
            if body.get("again"):  # (Restart rekordbox: opened again once that run is done, waiting.told)
                waiting.again(DIR)
            subprocess.Popen(["/usr/bin/osascript", "-e", 'tell application id "com.pioneerdj.rekordboxdj" to quit'],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        return None
    if path == "/api/dj/grid-analyse":  # the MP3s whose start in Engine DJ needs rekordbox's analysis: all opened in
        rb = rekordbox_app()  # rekordbox, to analyse there; measured at the next sync once it has
        if not rb:
            return "rekordbox isn't on this Mac."
        files = [p for p in (song_path(str(r)) for r in gridedit._read(DIR, gridedit.CHECK).get("analyse") or []) if p]
        if not files:
            return "Those songs aren't on your Mac any more."
        if dj.busy(DIR):
            return "The USB is being written: try again once it's done."
        subprocess.Popen(["open", "-a", rb, *files], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return None
    if path == "/api/dj/rekordbox":  # the song handed to rekordbox, which comes to the front. Not while the decks'
        p, rb = song_path(body.get("file", "")), rekordbox_app()  # libraries are written: rekordbox's needs it closed.
        if not p:
            return "That file isn't on your Mac any more."
        if not rb:
            return "rekordbox isn't on this Mac."
        rekordbox_open(rb, str(body.get("file", "")), p)  # (a run can take minutes: the song waits for it)
        return None
    if path == "/api/dj/energy":  # your energy rating for one song (1 to 10), or 0 for The Crate's again: the
        f, n = str(body.get("file", "")), body.get("n")  # decks get it as "Energy N" at the next run (energy.py)
        if not song_path(f):
            return "That file isn't on your Mac any more."
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 10:
            return "Pick 1 to 10."
        energy.pick(DIR, f, n)
        dj_change("energy", 15)
        return None
    if path == "/api/dj/energy-old":
        # an "Energy N" in the decks The Crate didn't write (energy.py): keep / use [[file, that comment], ...] is
        # Keep mine / Use The Crate's (all: the whole list, only as the page showed it); undo puts back what Use The
        # Crate's replaced (true: every one, or those pairs); unkeep [[file, comment], ...] is Keep mine's Undo (the
        # very list the last Keep mine kept); hide is the X on that line
        def pairs(v):
            return isinstance(v, list) and bool(v) and all(
                isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p) for p in v)
        if "unkeep" in body:
            if not pairs(body["unkeep"]) or not energy.undo_keep(DIR, body["unkeep"]):
                return "Nothing to put back."
            dj_change("energy", 0)  # (The Crate's back in the other decks at their next run)
            return None
        if "undo" in body:
            u = body["undo"]
            if not (u is True or pairs(u)) or not energy.undo_old(DIR, None if u is True else u):
                return "Nothing to put back."
            dj_change("energy", 0)
            return None
        if body.get("hide") is True:
            energy.hide_old(DIR)
            return None
        keep, every = "keep" in body, body.get("all") is True
        got = body.get("keep" if keep else "use")
        if not pairs(got) or not (energy.keep_old if keep else energy.use_old)(DIR, got, every):
            return "That list changed: look again."
        dj_change("energy", 15 if keep else 0)  # (at each library's next run, as any rating)
        return None
    if path == "/api/dj/song":  # the ⋯ menu on the Library Manager page: Mark OK, its Undo, Delete, Don't get
        return song_do(body)
    if path == "/api/dj/remove":  # the ⋯ menu's and the ticked songs' Remove from USB / Remove from Mac / Delete everywhere
        return remove_songs(body)[0]
    if path == "/api/dj/unremove":  # Undo of Remove from USB / Remove from Mac / Delete everywhere
        return unremove(body.get("id"))
    if path == "/api/dj/unignore":  # Options, Deleted songs: Restore (the main page's Skipped tab does the same)
        return unskip(body.get("id"))
    if path == "/api/dj/smart":  # smart cues: added to ticked songs, renamed, moved, taken off (smartedit.py)
        return smart_do(body)
    if path == "/api/dj/redo":  # Redo auto cues: all songs, the ticked ones or a playlist's
        return redo_do(body)
    if path == "/api/dj/redo-undo":  # its Undo
        return redo_undo()
    if path == "/api/dj/grid":  # the Cue Editor's GRID: your beat grid for a song, Undo, Reset (gridedit.py)
        return usbedit.grid(DIR, body) if usbedit.mine(body.get("file")) else grid_save(body)
    if path == "/api/dj/padcues":  # the Cue Editor tab: a song's hot cues as you left them (cueedit.py)
        return usbedit.save(DIR, body) if usbedit.mine(body.get("file")) else pad_save(body)
    if path == "/api/dj/show":  # a song's file in Finder (for a kind of file the browser can't play)
        p = song_path(body.get("file", ""))
        if not p:
            return "That file isn't on your Mac any more."
        subprocess.Popen(["open", "-R", p], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return None
    if path == "/api/dj/health-fix":  # the health banner's one button, and each problem's own on the Health card
        return health_fix(body)
    if path == "/api/dj/usb-role":  # Use as main, Also keep up to date, Ignore; in Options a role changed or Forget
        return usb_role(body)
    if path == "/api/dj/usb-auto":  # Auto sync: one USB's Syncs when plugged in, by its id (picking only sets it)
        return usb_auto(body)
    if path == "/api/dj/rebuild":  # Rebuild this USB: its check, then (go) the confirm button's erase and put back
        return rebuild_start(bool(body.get("go")), str(body.get("usb") or ""), body.get("songs"),
                             str(body.get("token") or ""), str(body.get("mode") or ""))
    if path == "/api/dj/problem-fix":  # the banner's one button, for any PROBLEM line (plain() says what it does)
        return problem_fix(body)
    if path == "/api/dj/health-get":  # "Get a good copy" on a song of his the health check found doesn't play through
        rel, p = str(body.get("file", "")), song_path(body.get("file", ""))
        if not p:
            return "That file isn't on your Mac any more."
        try:
            with open(os.path.join(DIR, "health.json")) as f:
                h = json.load(f)
        except (OSError, ValueError):
            h = {}
        items = [i for i in h.get("items") or [] if i.get("fix") == "ask" and i.get("file") == rel]
        if not items:
            return "The health check doesn't list that song as not playing through."
        if not soulseek_ready():
            return "Sign in to Soulseek on The Crate's main page first: that's where good copies come from."
        import health
        if not health.want_good(DIR, OUT, p):
            return "The Crate doesn't know this song's real length, so it won't guess a copy."
        for i in items:  # (the card says so at once; the next health check says the same)
            i["fix"], i["do"] = "fixable", ""
        health.write(os.path.join(DIR, "health.json"), h)
        search_again()
        return None
    if path == "/api/dj/swap-ok":  # "Use it anyway": a new copy that couldn't be lined up surely replaces the song,
        import swap                 # his cues and grid where they were (swap.py)
        rel = str(body.get("file", ""))
        if not swap.allow(DIR, rel):
            return "Nothing is waiting to replace that song any more."
        try:
            with open(os.path.join(DIR, "health.json")) as f:
                h = json.load(f)
            for i in h.get("items") or []:
                if i.get("swap") == rel:
                    i["fix"], i["do"] = "fixable", ""
            import health
            health.write(os.path.join(DIR, "health.json"), h)
        except (OSError, ValueError):
            pass
        search_again() if soulseek_ready() else dj_run()  # (both places that swap: soulseek.prepare, dj.better)
        return None
    if path == "/api/dj/better":  # a song below gig quality: Soulseek is asked for a better copy, and the file you
        key = str(body.get("key", ""))  # have stays to play until one lands (dj.better swaps them); off: stop looking
        s = next((s for s in dj.library(DIR, OUT) if s["key"] == key), None)
        if not s:
            return "That track isn't on your Mac any more."
        rel, off = s["rel"], bool(body.get("off"))
        if not off:
            if not key.startswith("file:") or not low_song(s):
                return "That song is fine as it is."
            if not soulseek_ready():
                return "Sign in to Soulseek on The Crate's main page first: that's where better copies come from."
        with soulseek.locked(DIR):
            if off and any(g[0] == "better:" + rel and os.path.isfile(g[2]) for g in soulseek.load_got(DIR)):
                return "A better copy just came in: it takes this one's place in a moment."
            rows = [r for r in friend.wanted(DIR) if r[6] != rel]
            if not off:
                rows.append(better_row(s))
            friend.save_wanted(DIR, rows)
        stopped = [r for r in read(BETTER_OFF).splitlines() if r and r != rel] + ([rel] if off else [])
        with open(os.path.join(DIR, BETTER_OFF), "w") as f:  # stopped by you: never looked for again by itself
            f.writelines(r + "\n" for r in stopped)
        if not off:
            search_again()
        return None
    if path == "/api/dj/tempo":  # x2, /2 or Keep on the "check tempo" list (tempo.py): the grid follows on every deck
        key, by = str(body.get("key", "")), body.get("by")
        s = next((x for x in dj.library(DIR, OUT) if x["key"] == key), None)
        if not s:
            return "That track isn't on your Mac any more."
        if by not in (0.5, 1, 2):
            return "Tap x2, /2 or Keep."
        f = s.get("tap", 1) * by
        if f not in (0.5, 1, 2):
            return "That's as far as it goes. Tap the other way, or Keep."
        tempo.tap(DIR, key, f)
        dj_run(0)
        return None
    with oneflight.edits(DIR, on=path == "/api/dj/list"):  # (from its check to its save: a Smartlist's rules saved
        return _genres_post(path, body)                     # meanwhile never names a genre gone: myplaylists._live)


def _genres_post(path, body):
    g, undo = genres.load(DIR), None
    if path == "/api/dj/genres" and isinstance(body.get("keys"), list):  # ticked songs: add a genre, or move to it
        how = "add" if body.get("add") else "move" if body.get("move") else ""
        name = genre_name(body.get("add") or body.get("move"))
        if not how or not name:
            return "Pick a genre."
        now = {s["key"]: s["genres"] for s in dj.library(DIR, OUT)}
        keys = list(dict.fromkeys(k for k in map(str, body["keys"]) if k in now))
        if not keys:
            return "Those songs aren't on your Mac any more."
        if not genres.find(g, name) and len(g["list"]) >= 60:
            return "That's a lot of genres: take one off first."
        err = genres.bulk(g, now, keys, name, how)
        if err:
            return err
    elif path == "/api/dj/genres":  # your pick for one track: its genres, the first the main one; null = automatic again
        key, picked = str(body.get("key", "")), body.get("genres")
        if key not in {s["key"] for s in dj.library(DIR, OUT)}:
            return "That track isn't on your Mac any more."
        if picked is None:
            g["songs"].pop(key, None)
        else:
            if not isinstance(picked, list) or len(picked) > 8:
                return "Up to 8 genres a track."
            names = list(dict.fromkeys(n for n in map(genre_name, picked) if n))
            for n in names:  # a new one joins your list
                if genres.norm(n) not in {genres.norm(x) for x in g["list"]}:
                    g["list"].append(n)
            table = {genres.norm(x): x for x in g["list"]}
            g["songs"][key] = [table[genres.norm(n)] for n in names]
    elif path == "/api/dj/list" and body.get("rename"):  # a new name everywhere; an existing name merges the two
        old, new = str(body.get("rename")), genre_name(body.get("to"))
        if not new:
            return "Type a genre name."
        was = genres.find(g, old)
        merge = any(genres.norm(x) == genres.norm(new) and x != was for x in g["list"])
        err = myplaylists.goes_by_genre(DIR, [was, new] if merge else []) or genres.rename(g, old, new)
        if err:  # (a merge a Smartlist goes by is refused: what it picks would change; a rename goes into its rules)
            return err
        renamed = None if merge or not was else (was, genres.find(g, new))
        cfg = layout.load(DIR)  # not EDM before, not EDM now (a merge goes by the genre it joins)
        rest = [x for x in cfg["other"] if x.casefold() != was.casefold()]
        other = None
        if len(rest) < len(cfg["other"]):
            other = rest if merge else [*rest, genres.find(g, new)]
        elif not merge and genres.norm(new) == genres.norm(OTHER_GENRE):  # deleted into "Other": not EDM
            other = [*cfg["other"], genres.find(g, new)]
        if other is not None:
            layout.save(DIR, other=other)
        back = None
        if renamed and renamed[1]:  # the Smartlists' rules before the genres: one that can't be saved, no rename
            try:  # (a new lists version too: a rules editor opened before never saves "House" back)
                with oneflight.edits(DIR):
                    back = myplaylists.genre_renamed(DIR, *renamed)
                    oneflight.bump(DIR, "lists")
            except (myplaylists.Damaged, myplaylists.Refused) as e:
                if other is not None:  # (nothing changed: EDM or not as before too)
                    with contextlib.suppress(Exception):
                        layout.save(DIR, other=cfg["other"])
                return str(e)

        def undo():  # (the genres couldn't be saved: the rules and EDM or not as they were)
            with contextlib.suppress(Exception), oneflight.edits(DIR):
                back and (back(), oneflight.bump(DIR, "lists"))
            with contextlib.suppress(Exception):
                other is not None and layout.save(DIR, other=cfg["other"])
    elif path == "/api/dj/list" and "words" in body and not body.get("add"):  # the words that mean a genre
        err = genres.set_words(g, str(body.get("genre") or ""), body.get("words"))
        if err:
            return err
    elif path == "/api/dj/list":  # your genre list: add one, or take one off (and off every track you gave it to)
        name = genre_name(body.get("add") or body.get("remove"))
        if not name:
            return "Type a genre name."
        same = [x for x in g["list"] if genres.norm(x) == genres.norm(name)]
        if body.get("add"):
            if same:
                return f"{same[0]} is already on your list."
            if len(g["list"]) >= 60:
                return "That's a lot of genres: take one off first."
            g["list"].append(name)
            err = genres.set_words(g, name, body.get("words") or "")
            if err:
                return err
        else:
            err = myplaylists.goes_by_genre(DIR, [name])  # (a Smartlist going by it would pick other songs)
            if err:
                return err
            genres.remove(g, name)
            cfg = layout.load(DIR)  # a later genre of the same name starts as EDM again
            rest = [x for x in cfg["other"] if x.casefold() != name.casefold()]
            if len(rest) < len(cfg["other"]):
                layout.save(DIR, other=rest)
    elif path != "/api/dj/run":
        return "not found"
    if path == "/api/dj/run":  # Send to decks
        sync_fix_usb()
        return None
    try:
        genres.save(DIR, g)
    except Exception:  # (the Smartlists' rules back: "is not House" with House renamed would pick every song)
        if undo:
            undo()
        raise
    dj_change("genre", 15)
    return None


# Start-up: the port opens first and answers at once; the pages show the loading screen (alive.js) until the
# first round of their own answers has been worked out (get_ready), at most READY_MAX seconds.
BOOT = "%d-%d" % (os.getpid(), time.time() * 1000)  # this run: an open page that sees another one reloads itself
READY_MAX = 20
_ready = threading.Event()
_doing = [""]  # what get_ready is on now, in the loading screen's words (/api/ready, shown once it takes a while)
LOADING = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Crate</title><link rel="icon" type="image/svg+xml" href="/icon.svg"><meta name="color-scheme" content="dark light">
<style>html, body { margin: 0; background: #0c0c12; } @media (prefers-color-scheme: light) { html, body { background: #f6f5f9; } }</style>
</head><body><script>%s</script><script>crateWait()</script></body></html>"""


def loading_page():
    """The loading screen, whole in one answer (its script inlined), so the service worker can keep it for when
    The Crate isn't running at all."""
    with open(os.path.join(DIR, "alive.js"), encoding="utf-8") as f:
        return (LOADING % f.read().replace("</script", "<\\/script")).encode()


def service_worker():
    """crate-sw.js with the loading screen's fingerprint in it, so a changed screen replaces the one kept."""
    import hashlib
    with open(os.path.join(DIR, "crate-sw.js"), encoding="utf-8") as f:
        return f.read().replace("__V__", hashlib.sha1(loading_page()).hexdigest()[:12]).encode()


def phone_page():
    """m.html with its own fingerprint in it (sw.js counted in), and that fingerprint: the page asks /m/version.json
    whether a newer one is out (its "a newer page" part). cloud/build.mjs makes the same two."""
    import hashlib
    got = []
    for name in ("m.html", "sw.js"):
        with open(os.path.join(DIR, name), "rb") as f:
            got.append(f.read())
    v = hashlib.sha256(b"".join(got)).hexdigest()[:16]
    return got[0].replace(b"__PAGE__", v.encode(), 1), v


def no_dl(html):
    """Marks each page's <html> for its edition (edition.py). A paid edition (downloads off; not built today) gets
    class "no-dl", so nothing on it offers SoundCloud or Soulseek: its parts carry class dl-only, and the scripts
    read the same mark. The Mac app gets "is-app" (its own words where a git install's differ: Full Disk Access for
    The Crate itself, removing it from Applications). The friends' app is "is-app" alone: everything shows."""
    cls = [c for c, on in (("no-dl", not EDITION["downloads"]), ("is-app", EDITION["app"])) if on]
    if not cls:
        return html
    return html.replace(b'<html lang="en">', b'<html lang="en" class="%s">' % " ".join(cls).encode(), 1)


def booted(html):
    """A page says which run of The Crate served it, so alive.js notices a restart even before its first request."""
    html = no_dl(html)
    return html.replace(b'<script src="/alive.js"></script>',
                        b'<script>window.crateBoot = "%s";</script><script src="/alive.js"></script>' % BOOT.encode(), 1)


def get_ready():
    """What used to run before the port opened, then one round of both pages' answers (state, dj_state), so the
    caches behind them (song lengths, the club check, the decks' rows) are warm before the loading screen goes.
    A step that fails is logged and never keeps the pages waiting; nor does a slow one, past READY_MAX."""
    timer = threading.Timer(READY_MAX, _ready.set)
    timer.daemon = True
    timer.start()
    try:
        steps = []  # the two quick starters first (each only sets off a timer or a process), then the slow reads
        if os.path.exists(dj.PY) and not os.path.exists(os.path.join(DIR, tempo.NOTE)):
            steps.append(("Preparing your decks…", lambda: dj_run(5)))  # the tempos never settled here (tempo.py)
        if os.path.exists(AGAIN) or os.path.exists(ONLY):  # a search asked for just before the page restarted still runs
            steps.append(("Reading your library…", lambda: search_again(new=False)))
        steps += [("Reading your library…", lambda: (_qfill(folder_songs(song_folders())), _qsave())),
                  ("Reading your library…", state), ("Preparing your decks…", dj_state)]
        for doing, step in steps:
            _doing[0] = doing
            try:
                step()
            except Exception as e:
                print(f"start-up step failed: {e!r}", file=sys.stderr)
    finally:
        timer.cancel()
        _doing[0] = ""
        _ready.set()


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)  # the port is open from here: pages get the loading screen
    SHARE.clear_stale()  # (the port is ours: this is The Crate, so a slskd its earlier run left is ended now)
    starter_restarted()
    threading.Thread(target=watch_downloads, daemon=True).start()
    threading.Thread(target=rekordbox_closes, daemon=True).start()
    try:  # changes that waited for your main USB, and it's plugged in now, or the Mac's own libraries never had: now
        if autodecks.load(DIR).get("n") and usbroles.main_in(DIR) or autodecks.mac_due(DIR):
            dj_run(5)
    except Exception as e:
        dj.log(DIR, f"DECKS PROBLEM: the waiting changes weren't looked at ({e!r})"[:300])
    threading.Thread(target=cloud_loop, daemon=True).start()  # (does nothing until a Mac is connected)
    if signin_first.keeping(DIR):  # (a Sign in on the sign-in screen, still waiting: its code is kept good)
        signin_first.keep(DIR, _cloud_now.set)
    elif cloud.waiting(DIR):  # (a Connect started before a restart: its code is still good, so its wait goes on)
        threading.Thread(target=lambda: cloud.connect_wait(DIR) and _cloud_now.set(), daemon=True).start()
    # Soulseek files kept before the right-song check existed are looked at once (the page marks the odd ones).
    threading.Thread(target=soulseek.check_all, args=(DIR, SLSK), daemon=True).start()
    threading.Thread(target=get_ready, daemon=True).start()
    if EDITION["app"] and EDITION["downloads"] and not os.environ.get("CRATE_NO_TOOLS"):
        threading.Thread(target=tools, daemon=True).start()  # a fresh Mac with the app: no installer ran
    if EDITION["downloads"] and not os.environ.get("CRATE_NO_TOOLS"):
        threading.Thread(target=SHARE.run, daemon=True).start()  # your music shared while The Crate is open
    server.serve_forever()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("X-Crate-Boot", BOOT)  # (alive.js: a new run means The Crate restarted)
        super().end_headers()

    def page(self):
        """The path without its query: a page asked with one (/dj?cue=<file>#cues, the main page's "Open in Cue
        Editor") is still that page."""
        return self.path.split("?", 1)[0]

    def starting(self):
        """While The Crate gets ready, its pages are the loading screen, which reloads itself when it's done. The
        screen itself, its service worker and whether it's ready are always answered."""
        if self.path == "/api/ready":
            return self.send(200, {"ready": _ready.is_set(), "boot": BOOT, **({"doing": _doing[0]} if _doing[0] else {})})
        if self.path == "/loading" or (self.page() in ("/", "/dj") and not _ready.is_set()):
            return self.send(200, loading_page(), "text/html; charset=utf-8")
        if self.path == "/alive.js":
            with open(os.path.join(DIR, "alive.js"), "rb") as f:
                return self.send(200, f.read(), "text/javascript; charset=utf-8")
        if self.path == "/crate-sw.js":
            return self.send(200, service_worker(), "text/javascript; charset=utf-8")
        return False

    def send(self, code, body, kind="application/json"):
        if getattr(self, "command", "") == "POST" and oneflight.pressed(self.path) and \
                not self.path.startswith("/api/dj/"):
            dj_pressed()  # (before its answer is out: the page's next look is worked out after it)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # (the decks' playlists and the songs' covers are read only: the phone's list shows them as the Cue Editor's box)
    PHONE_PATHS = ("/play", "/icon.svg", "/icon.png", "/apple-touch-icon.png", "/favicon.ico", "/api/dj/playlists", "/art")

    def host_ok(self):
        """This Mac (localhost), every page; your iPhone through Tailscale's own proxy (phone.py: the one tailnet name
        and its owner), only the phone page and what it uses."""
        if self.headers.get("Host") in HOSTS:
            return True
        path = self.path.split("?")[0]
        return (path == "/m" or path.startswith("/m/") or path in self.PHONE_PATHS) and phone.allowed(DIR, self.headers)

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, {"error": "wrong host"})
        if self.path == "/m" or self.path.startswith("/m/"):  # The Crate on the iPhone (phone.py)
            return self.phone_get()
        if self.starting() is not False:
            return
        if self.page() in ("/", "/dj") and signin_first.needed(DIR):  # no account yet: the sign-in screen first
            with open(os.path.join(DIR, "signin.html"), "rb") as f:
                return self.send(200, no_dl(f.read()), "text/html; charset=utf-8")
        if self.path == "/api/signin-first":
            return self.send(200, signin_first.state(DIR))
        if self.page() == "/":
            with open(os.path.join(DIR, "index.html"), "rb") as f:
                return self.send(200, booted(f.read()), "text/html; charset=utf-8")
        if self.path in ("/file-convert", "/file-convert.js"):
            html = self.path == "/file-convert"
            with open(os.path.join(DIR, "file-convert.html" if html else "file-convert.js"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8" if html else "text/javascript; charset=utf-8")
        if self.path == "/api/file-convert/formats":
            return self.send(200, {"formats": file_convert.formats()})
        if self.path in ("/icon.svg", "/icon.png", "/apple-touch-icon.png", "/favicon.ico"):
            svg = self.path == "/icon.svg"  # (the home screen icon: the logo on solid red, iOS rounds it itself)
            name = "icon.svg" if svg else "apple-touch-icon.png" if self.path == "/apple-touch-icon.png" else "icon.png"
            with open(os.path.join(DIR, name), "rb") as f:
                return self.send(200, f.read(), "image/svg+xml" if svg else "image/png")
        if self.path == "/api/state":
            return self.send(200, state())
        if self.path == "/api/busy":  # the menu-bar app's Quit: the work that keeps going after it ("": none)
            say = keep_now()
            return self.send(200, {"busy": "" if say == KEEP_DONE else say.split(" · ")[0]})
        if self.path == "/api/search-name":  # how each "Search with a different name" goes (searchname.status)
            return self.send(200, searchname.status(DIR))
        if self.path == "/api/tour":  # who has seen the guided tour (tour.py)
            return self.send(200, tour_state())
        if self.path == "/api/starter":  # Starter mode: a new install's three questions (starter.py)
            return self.send(200, starter_view())
        if self.path == "/api/whatsnew":  # "The Crate updated" and what's new, once per version (whatsnew.py)
            return self.send(200, whatsnew.state(DIR, DIR, VERSION))
        if self.path in ("/review.js", "/songmenu.js", "/cueeditor.js", "/cueplaylist.js", "/rbwait.js", "/fetching.js", "/keys.js", "/mylists.js", "/tags.js", "/smartlists.js", "/mixnext.js"):  # Check new downloads; the ⋯ menu beside
            # each song (both pages); the Library Manager's Cue Editor tab
            with open(os.path.join(DIR, self.path[1:]), "rb") as fh:
                return self.send(200, fh.read(), "text/javascript; charset=utf-8")
        if self.page() == "/keys":  # the Shortcuts page: rekordbox's keys, and which work in the Cue Editor (keys.js)
            with open(os.path.join(DIR, "keys.html"), "rb") as fh:
                return self.send(200, no_dl(fh.read()), "text/html; charset=utf-8")
        if self.path in ("/tour.js", "/faq") or self.path.startswith("/faq?"):  # the tour, and the searchable FAQ page
            f = "tour.js" if self.path == "/tour.js" else "faq.html"
            with open(os.path.join(DIR, f), "rb") as fh:
                return self.send(200, fh.read() if f == "tour.js" else no_dl(fh.read()),
                                 "text/javascript; charset=utf-8" if f == "tour.js" else "text/html; charset=utf-8")
        if self.page() == "/dj":  # the DJ library page: genres, tempo, key, and the decks' libraries
            with open(os.path.join(DIR, "dj.html"), "rb") as f:
                return self.send(200, booted(f.read()), "text/html; charset=utf-8")
        if self.path == "/api/dj":
            return self.send(200, dj_answer())
        if self.path.split("?")[0] == "/api/dj/open":  # the Cue Editor's songs still in use (cueedit.is_open)
            for f in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("f") or []:
                song_path(f) and cueedit.opened(DIR, f)
            return self.send(200, {})
        if self.path == "/api/review":  # Check new downloads: maybe the wrong file, and names to tidy
            return self.send(200, review_list())
        if self.path == "/api/dj/usbs":  # what each other plugged-in USB offers to copy (its songs as counts)
            return self.send(200, friend.scan(DIR, OUT))
        if self.path.split("?")[0] == "/api/dj/usbs/songs":  # one page of its songs: the ones the page shows
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            try:
                start, n = int(q.get("from") or 0), int(q.get("n") or friend.SONGS_PAGE)
            except ValueError:
                start, n = 0, friend.SONGS_PAGE
            return self.send(200, friend.songs(DIR, q.get("usb", ""), q.get("q", "")[:200], q.get("outside") == "1",
                                               start, n, q.get("ids") == "1"))
        if self.path.split("?")[0] == "/api/dj/layout":  # what a USB layout would do, before it is picked
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self.send(200, layout_plan((q.get("mode") or [""])[0]))
        if self.path.split("?")[0] == "/play":
            return self.play()
        if self.path.split("?")[0] == "/wave":  # a song's waveform, for the player (this page only, as /play)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            f = (q.get("f") or [""])[0]
            p = usbedit.path(DIR, f) if usbedit.mine(f) else song_path(f)
            got = p and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none") and waveform.get(DIR, p, (q.get("fine") or [""])[0] == "1")
            return self.send(200, got) if got else self.send(404, {"error": "no waveform"})
        if self.path.split("?")[0] == "/art":  # a song's cover, small, for the Cue Editor's playlist rows (as /wave)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            p = song_path((q.get("f") or [""])[0])
            got = p and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none") and covers.thumb(DIR, p)
            if not got:
                return self.send(404, {"error": "no cover"})
            with open(got, "rb") as f:
                b = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "private, max-age=600")
            self.end_headers()
            return self.wfile.write(b)
        if self.path == "/api/dj/playlists":  # the Cue Editor's playlist box (and the phone's): the decks' playlists, in order
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):  # another site's page
                return self.send(403, {"error": "wrong origin"})
            names = tags.name_map(tags.load(DIR))  # (your tags' names by id, as the cloud keeps them: only when some)
            return self.send(200, {"lists": deck_lists(), **({"tags": names} if names else {}), "imports": cloud._imports(DIR, sc_came)})
        if self.path == "/api/my-playlists":  # your own playlists (myplaylists.py): the Library Manager, the Cue Editor
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self.send(403, {"error": "wrong origin"})
            v = oneflight.version(DIR, "lists")  # (before the lists: never older lists with a newer version)
            return self.send(200, {"lists": my_lists_view(), "busy": sorted(_mine_busy), "problem": myplaylists.problem(DIR),
                                   "v": v})
        if self.path == "/api/tags":  # your tags (tags.py): the Library Manager, the Cue Editor
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self.send(403, {"error": "wrong origin"})
            return self.send(200, {"tags": tags.view(DIR)})
        if self.path == "/api/dj/usbsongs":  # the Cue Editor's picker: the USB's songs The Crate didn't download
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self.send(403, {"error": "wrong origin"})
            return self.send(200, usbedit.songs(DIR))
        if self.path.split("?")[0] == "/api/dj/padcues":  # the Cue Editor tab: a song's hot cues and beat grid
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            rel = (q.get("f") or [""])[0]
            if usbedit.mine(rel):  # a song on the USB The Crate didn't download (usbedit.py)
                got = usbedit.cues(DIR, rel)
                return self.send(200, got) if got else self.send(404, {"error": "not found"})
            if not song_path(rel):
                return self.send(404, {"error": "not found"})
            cueedit.opened(DIR, rel)
            v = oneflight.version(DIR, "cue:" + rel)  # (before the cues: never older cues with a newer version)
            return self.send(200, dict(pad_cues(rel), v=v, gv=oneflight.version(DIR, "grid:" + rel)))
        if self.path.split("?")[0] == "/api/dj/grid":  # the Cue Editor's GRID: a song's beat grid as it stands now
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            rel = (q.get("f") or [""])[0]
            if usbedit.mine(rel):
                got = usbedit.grid_now(DIR, rel)
                return self.send(200, got) if got else self.send(404, {"error": "not found"})
            if not song_path(rel):
                return self.send(404, {"error": "not found"})
            gr, edited = song_grid(rel, pad_shift(rel))
            return self.send(200, {"grid": gr, "gridEdited": edited, "gridUndo": gridedit.can_undo(DIR, rel),
                                   "gv": oneflight.version(DIR, "grid:" + rel)})
        if self.path.split("?")[0] == "/api/dj/smartfor":  # the Cue Editor's Replace: the song's smart cues, A-H
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            rel = (q.get("f") or [""])[0]
            return self.send(200, smart_for(rel)) if song_path(rel) else self.send(404, {"error": "not found"})
        if self.path == "/api/dj/cue-mend":  # Put them back's confirm: each song and what it gets back (cuemend.py)
            import cuemend
            p = cuemend.plan(DIR, dj.options(DIR)["smartCues"])
            row = lambda x: {k: x[k] for k in ("rel", "name", "back", "fill", "order", "yours")}
            return self.send(200, {"run": p["run"], "date": p["date"], "n": p["n"], "hash": cuemend.digest(p),
                                   "songs": [row(x) for x in p["songs"]], "deck": [row(x) for x in p.get("deck") or ()],
                                   "his": [row(x) for x in p.get("his") or ()]}
                             if p else {"n": 0, "songs": [], "deck": [], "his": []})
        if self.path.split("?")[0] == "/api/dj/songcues":  # a song's cues, on the player's waveform
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            rel = (q.get("f") or [""])[0]
            return self.send(200, song_cues(rel)) if song_path(rel) else self.send(404, {"error": "not found"})
        if self.path.split("?")[0] == "/to-soundcloud":  # the songs for SoundCloud playlists, for Claude, Codex or you
            return self.send(200, scplaylists.page(DIR).encode(), "text/html; charset=utf-8")
        if self.path == "/api/scpl":  # what each plugged-in USB offers for SoundCloud playlists, and the Options
            return self.send(200, {"usbs": scplaylists.sources(DIR), "settings": scplaylists.settings(DIR),
                                   "run": scplaylists.counts(DIR)})
        if self.path.split("?")[0] == "/free":  # the list Claude or Codex works from
            return self.send(200, free_page().encode(), "text/html; charset=utf-8")
        self.send(404, {"error": "not found"})

    def play(self):
        """A song of the music folder, for the page's player: this page only, and in parts (Range), so a long WAV
        starts at once and can be skipped through."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        f = (q.get("f") or [""])[0]
        p = usbedit.path(DIR, f) if usbedit.mine(f) else song_path(f)  # (or a USB song in the Cue Editor)
        if not p or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return self.send(404, {"error": "not found"})
        size = os.path.getsize(p)
        start, end, part = 0, size - 1, False
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m.group(1) or m.group(2)):
            part = True
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
        self.send_response(206 if part else 200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(p)[1].lower(), "audio/mp4"))
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if part:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except OSError:  # the player moved on (skipped, another song): nothing to do
            pass

    def phone_get(self):
        """The iPhone page and what it takes along offline: the page, its service worker and manifest, the song list,
        a song's pack (cues, grid, waveforms) and a small AAC copy made now and never kept on the Mac."""
        path, q = self.path.split("?")[0], urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        rel = (q.get("f") or [""])[0]
        if path == "/m":
            self.send_response(302)
            self.send_header("Location", "/m/")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        files = {"/m/": ("m.html", "text/html; charset=utf-8"), "/m/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
                 "/m/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json")}
        if path == "/m/":
            return self.send(200, phone_page()[0], files[path][1])
        if path == "/m/version.json":  # (nothing private: which page this is, asked now and then by an open one)
            return self.send(200, {"v": phone_page()[1]})
        if path in files:
            with open(os.path.join(DIR, files[path][0]), "rb") as f:
                return self.send(200, f.read(), files[path][1])
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):  # another site's page
            return self.send(403, {"error": "wrong origin"})
        if path == "/m/api/songs":
            return self.send(200, phone_songs())
        if path == "/m/api/my-playlists":  # your own playlists, at home (the Mac page's answer)
            return self.send(200, {"lists": my_lists_view(), "busy": sorted(_mine_busy), "problem": myplaylists.problem(DIR)})
        if path == "/m/api/lists":  # the same as the cloud gives them (mylists.js): what the Playlists screen reads
            try:
                got = listsync.look(DIR, library_kept)
            except (myplaylists.Damaged, OSError) as e:
                return self.send(*lists_unread(e))
            return self.send(200, {"v": got["v"], "who": "", "same": True} if q.get("v") == [got["v"]] else got)
        if path == "/m/api/tags":  # your tags, at home
            return self.send(200, {"tags": tags.view(DIR)})
        if path == "/m/api/sc":  # the SoundCloud playlists brought in (the cloud's answer has the same shape)
            return self.send(200, {"asks": [], "imports": scimport.status(DIR)})
        if path == "/m/api/safe":  # the cues of yours waiting, an Undo's pause, at home (the Mac page's)
            return self.send(200, safe_state(dj.options(DIR), True))
        if path == "/m/api/pack":
            p = song_path(rel)
            if not p:
                return self.send(404, {"error": "not found"})
            wave = None if q.get("wave") == ["0"] else phone.lite(waveform.get(DIR, p, True))  # (0: cues only)
            return self.send(200, {"f": rel, "cues": pad_cues(rel), "wave": wave,
                                   "look": dj.options(DIR)["smartLook"]})  # (your part names and colours)
        if path == "/m/aac":
            p = song_path(rel)
            got = p and phone.aac(p)
            if not got:
                return self.send(404, {"error": "no copy"})
            tmp, out = got
            try:
                self.send_response(200)
                self.send_header("Content-Type", "audio/mp4")
                self.send_header("Content-Length", str(os.path.getsize(out)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with open(out, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 262144)
            except OSError:  # the phone stopped taking it
                pass
            finally:
                shutil.rmtree(tmp, ignore_errors=True)  # (a copy made for the phone, never kept here)
            return None
        return self.send(404, {"error": "not found"})

    def phone_post(self, body):
        """The phone's cue edits merged in (phone.sync), a sync taken back or one slot swapped, and "looks good"."""
        if not isinstance(body, dict):
            return self.send(400, {"error": "bad request"})
        if self.path == "/m/api/review":
            rel = str(body.get("f", ""))
            if not song_path(rel):
                return self.send(404, {"error": "not found"})
            phone.review(DIR, rel, bool(body.get("ok", True)))
            return self.send(200, {"ok": True})
        if self.path == "/m/api/sc":  # "Add a SoundCloud playlist" from the phone, at home
            err = sc_import(str(body.get("url", "")))
            if err:
                return self.send(400, {"error": err})
            return self.send(200, {"ok": True, "asks": [], "imports": scimport.status(DIR)})
        if self.path == "/m/api/my-playlists":  # make, rename, delete, add to or take from your playlists, at home
            got, err = my_lists_do(body)
            return self.send(400, {**(got or {}), "error": err}) if err else self.send(200, got)
        if self.path == "/m/api/lists":  # the Playlists screen's changes, at home
            try:
                got, err = phone_lists_do(body)
            except (myplaylists.Damaged, OSError) as e:
                return self.send(*lists_unread(e))
            return self.send(400, {"error": err}) if err else self.send(200, got)
        if self.path == "/m/api/tags":  # tag songs, or make, rename or delete a tag, at home
            got, err = tags_do(body)
            return self.send(400, {**(got or {}), "error": err}) if err else self.send(200, got)
        if self.path == "/m/api/safe":  # Go (cues of yours waiting, syncs paused after an Undo), Undo, Redo, at home
            err = safe_op(body)
            return self.send(400, {"error": err}) if err else self.send(200, safe_state(dj.options(DIR), True))
        if self.path == "/m/api/sc/clear":  # (at home there are no cloud asks to clear)
            return self.send(200, {"ok": True, "asks": [], "imports": scimport.status(DIR)})
        if self.path == "/m/api/sync":
            got = phone.sync(DIR, body.get("edits"), pad_current, pad_keyed_rel, grid=PhoneGrid,
                             when=slot_times, at=slot_at)
        elif self.path in ("/m/api/undo", "/m/api/swap"):
            id, kept = str(body.get("id", "")), []
            rel = phone.undo(DIR, id, pad_current, PhoneGrid, kept) if self.path == "/m/api/undo" else \
                phone.swap(DIR, id, str(body.get("key", "")), pad_current, PhoneGrid)
            if not rel:
                return self.send(400, {"error": "That can't be taken back any more."})
            got = {"files": [rel], "songs": [rel], "kept": kept}
        else:
            return self.send(404, {"error": "not found"})
        if got["files"]:
            dj_change("cue", 8)  # on to every library, as a save in the Cue Editor
        return self.send(200, {**got, "packs": {r: pad_cues(r) for r in got["songs"] if song_path(r)}})

    def liked(self, text):
        """Saves pasted Liked Songs and starts reading them (details, then EDM or not) in the background."""
        n = liked.paste(DIR, text)
        if not n:
            return self.send(400, {"error": "No Spotify song links in that. In Liked Songs, click the newest song, "
                                            "Shift-click the oldest you want, press ⌘C and paste here."})
        with open(os.path.join(DIR, "liked.log"), "a") as log:
            subprocess.Popen([sys.executable, os.path.join(DIR, "liked.py"), "read", DIR], stdout=log, stderr=log,
                             start_new_session=True)
        return self.send(200, {**state(), "likedPasted": n})

    def do_POST(self):  # every press, one at a time for its kind; the same one twice joins (oneflight.py)
        return oneflight.post(self, self._post)

    def _post(self):
        origin = self.headers.get("Origin", "")
        if not self.host_ok() or (urllib.parse.urlparse(origin).netloc not in HOSTS and not phone.origin_ok(DIR, origin)):
            return self.send(403, {"error": "wrong origin"})
        if self.path == "/api/file-convert":
            if urllib.parse.urlparse(origin).netloc not in HOSTS:
                return self.send(403, {"error": "wrong origin"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                filename = urllib.parse.unquote(self.headers.get("X-Crate-Filename", ""))
                format_key = self.headers.get("X-Crate-Format", "")
                batch = self.headers.get("X-Crate-Folder", "")
                self.connection.settimeout(60)
                with working("convert"):
                    got = file_convert.convert(self.rfile, length, filename, format_key, batch)
                return self.send(200, got)
            except ValueError as e:
                message = str(e) if isinstance(e, file_convert.Problem) else "Invalid file upload."
                return self.send(400, {"error": message})
            except TimeoutError:
                return self.send(408, {"error": "The upload timed out. Try this file again."})
            except OSError:
                return self.send(500, {"error": "The Crate could not write to Downloads. Check free space and macOS file access."})
        try:
            # a pasted song list is ~55 bytes a song; the playlists and folders ticked to copy from another USB; a
            # song's cues as they were and as you left them (Cue Editor: memory cues can be many)
            cap = 600_000 if self.path in ("/api/spotify-songs", "/api/liked", "/api/dj/aiff", "/api/dj/mp3", "/api/dj/details", "/api/dj/naming", "/api/review",
                                 "/api/dj/redo", "/api/dj/redo-count") else \
                200_000 if self.path in ("/api/dj/copy", "/api/dj/layout", "/api/scpl/start", "/api/dj/padcues",
                                         "/api/my-playlists", "/m/api/my-playlists", "/api/tags", "/m/api/tags",
                                         "/api/dj/genres") else \
                2_000_000 if self.path in ("/m/api/sync", "/m/api/lists") else 4096
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), cap)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "bad request"})
        if self.path == "/api/file-convert/show":
            if urllib.parse.urlparse(origin).netloc not in HOSTS:
                return self.send(403, {"error": "wrong origin"})
            try:
                if not isinstance(body, dict):
                    raise file_convert.Problem("Invalid output location.")
                file_convert.reveal(str(body.get("folder", "")), str(body.get("file", "")))
            except (file_convert.Problem, OSError) as e:
                return self.send(400, {"error": str(e) if isinstance(e, file_convert.Problem) else "Could not open Finder."})
            return self.send(200, {})
        no = starter_holds(self.path, body)  # (Set it up holds the syncs: only Go on What will change sends)
        if no:
            return self.send(409, no)
        if self.path.startswith("/m/api/"):  # The Crate on the iPhone (phone.py)
            return self.phone_post(body)
        if self.path == "/api/my-playlists":  # your own playlists (my_lists_do)
            if urllib.parse.urlparse(origin).netloc not in HOSTS:
                return self.send(403, {"error": "wrong origin"})
            whole = isinstance(body, dict) and body.get("op") in ("order", "move", "rename", "rules")  # (made on what that tab saw)
            with oneflight.edits(DIR, on=whole):
                if whole and not oneflight.fresh(DIR, "lists", body.get("v")):
                    return self.send(409, oneflight.stale(DIR, "lists"))
                got, err = my_lists_do(body)
            return self.send(400, {"error": err}) if err else self.send(200, {"v": oneflight.version(DIR, "lists"), **got})
        if self.path == "/api/tags":  # your tags (tags_do)
            if urllib.parse.urlparse(origin).netloc not in HOSTS:
                return self.send(403, {"error": "wrong origin"})
            got, err = tags_do(body)
            return self.send(400, {"error": err}) if err else self.send(200, got)
        if self.path == "/api/alive":  # a page is open (alive.js: on opening, every minute, and as it closes)
            if not isinstance(body, dict) or not isinstance(body.get("page"), str) or not body["page"]:
                return self.send(400, {"error": "bad request"})
            OPEN.beat(body["page"], gone=bool(body.get("gone")))
            return self.send(200, {})
        if self.path == "/api/whatsnew":  # the update notice was seen: never again for this version
            if isinstance(body, dict) and body.get("version") == VERSION:
                whatsnew.mark(DIR, DIR, VERSION)
            return self.send(200, {"ok": True})
        if self.path == "/api/starter":  # Set it up, More, Undo, the folder picker, the X (starter.py)
            if not isinstance(body, dict):
                return self.send(400, {"error": "bad request"})
            return self.send(*starter_post(body))
        if self.path == "/api/tour":  # the tour on one page was finished or skipped
            if not isinstance(body, dict) or not tour.mark(DIR, str(body.get("page", "")), *tour_facts()):
                return self.send(400, {"error": "bad request"})
            return self.send(200, tour_state())
        if self.path == "/api/review":
            if not isinstance(body, dict):
                return self.send(400, {"error": "bad request"})
            bad = review_post(body)
            return self.send(400, {"error": bad}) if bad else self.send(200, review_list())
        if self.path == "/api/dj/show":
            bad = dj_post(self.path, body if isinstance(body, dict) else {})
            return self.send(400, {"error": bad}) if bad else self.send(200, {})
        if self.path == "/api/cloud/call":
            return self.send(*cloud_call(body))
        if self.path == "/api/signin-first":  # the sign-in screen: Sign in, Open sign-in page, Use offline for now
            bad = signin_first_post(body if isinstance(body, dict) else {})
            return self.send(400, {"error": bad}) if bad else self.send(200, signin_first.state(DIR))
        if self.path == "/api/dj/redo-count":  # Redo auto cues' confirm: how many songs, how many left as they are
            got = redo_count(body) if isinstance(body, dict) else None
            return self.send(200, {k: got[k] for k in ("n", "yours", "kept", "skipped", "files", "yours_files",
                                                       "kept_files")}) if got else self.send(400, {"error": "bad request"})
        if self.path.startswith("/api/dj/"):
            if not isinstance(body, dict):
                return self.send(400, {"error": "bad request"})
            key, merged = edit_key(self.path, body), None
            sent = str(body.get("id") or "")[:60] if key and key.startswith("cue:") else ""
            # (slim: the page asks for the save's own answer alone, no whole page worked out)
            slim = bool(body.get("slim")) and self.path in ("/api/dj/padcues", "/api/dj/grid")
            with oneflight.edits(DIR, on=bool(key)):  # (an older tab's save never writes over a newer one)
                if sent and sent in cueedit.landed(DIR, body["file"]):  # (sent again: it went in, its answer got lost)
                    cur = pad_cues(body["file"])
                    return self.send(200, {"v": oneflight.version(DIR, key),
                                           "merged": {"pads": cur["pads"], "mem": cur["mem"]}})
                ats = body["ats"] if isinstance(body.get("ats"), dict) else {}
                late = made_at(body) or any(made(body, t) for t in ats.values())
                if key and key.startswith("grid:") and late and late < grid_t(body["file"]):  # (changed since)
                    return self.send(409, oneflight.stale(DIR, key))
                # (cues: yours onto the newer copy. One kept a while too, whatever its version: a change made in
                # rekordbox or on a deck since doesn't raise it, and the newest change of each pad wins)
                if key and (not oneflight.fresh(DIR, key, body.get("v")) or late and key.startswith("cue:")):
                    if not (key.startswith("cue:") and (body := pad_onto_newer(body))):
                        return self.send(409, oneflight.stale(DIR, key))
                    merged = {"pads": body["pads"], "mem": body["mem"]}  # (the page takes the other screen's slots in)
                bad = dj_post(self.path, body)
                v = oneflight.version(DIR, key) if key and not bad else None
                if key and not bad:  # (noted before the next one in line, which may be this very save sent again)
                    cueedit.opened(DIR, body["file"], sent)
            if bad:
                return self.send(404 if bad == "not found" else 400, {"error": bad})
            more = dict(v=v, **({"merged": merged} if merged else {})) if key else {}
            if slim:
                _dj_kept["soon"] = True
                return self.send(200, more)
            dj_pressed()
            return self.send(200, dict(dj_answer(), **more))
        if self.path == "/api/playlist":
            url = str(body.get("url", "")).strip()
            if not is_playlist(url):
                return self.send(400, {"error": "That doesn't look like a SoundCloud, Apple Music or Spotify playlist link."})
            url = url.split("?")[0].rstrip("/")
            title = title_of(url)
            svc = {"spotify": "Spotify", "apple": "Apple Music"}.get(playlists.service(url))
            if not title and svc:
                return self.send(400, {"error": f"{svc} didn't open that playlist. Make sure it's public "
                                                "(Share > Copy link to playlist), then paste it again."})
            if not title:
                return self.send(400, {"error": "SoundCloud didn't open that link. For a private playlist, use its "
                                                "Share link (it ends in /s-…)."})
            remember(url, title)
        elif self.path == "/api/spotify-songs":
            url, text = read("playlist.txt"), str(body.get("text", ""))
            to = body.get("to") if body.get("to") in ("liked", "playlist") else paste_goes_to(url, text)
            if to == "playlist" and playlists.service(url) != "spotify":
                to = "liked"
            if to == "ask":
                return self.send(409, {"ask": True, "playlist": title_of(url) or "this playlist",
                                       "error": "Are these your Liked Songs, or all the songs in the playlist?"})
            if to == "liked":
                return self.liked(text)
            n = playlists.paste(DIR, url, text)
            if not n:
                return self.send(400, {"error": "No Spotify song links in that. In Spotify, click one song, press "
                                                "⌘A then ⌘C, and paste here."})
            if not sync_running():  # read them now, not at the next timed sync
                subprocess.Popen(low([os.path.join(DIR, "sync.sh")]), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                time.sleep(0.4)
        elif self.path == "/api/liked":
            return self.liked(str(body.get("text", "")))
        elif self.path == "/api/liked/forget":
            liked.forget(DIR)
        elif self.path == "/api/liked/settings":
            err = liked.set_settings(DIR, body)
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/connect":
            m = PROFILE_RE.match(str(body.get("profile", "")).strip())
            browser = str(body.get("browser", ""))
            if not m or browser not in BROWSERS:
                return self.send(400, {"error": "Type your SoundCloud profile name, like soundcloud.com/yourname."})
            err = connect(m.group(1), browser)
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/soulseek":
            if not EDITION["downloads"]:
                return self.send(400, {"error": "This version of The Crate doesn't use Soulseek."})
            err = soulseek_login(str(body.get("user", "")).strip(), str(body.get("pass", "")))
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/browser":
            b = str(body.get("browser", ""))
            if b not in BROWSERS:
                return self.send(400, {"error": "Pick a browser."})
            set_browser(b)
        elif self.path == "/api/pick":
            url = str(body.get("url", ""))
            known = {p["url"]: p["title"] for p in account().get("playlists", []) + saved()}
            if url not in known:
                return self.send(400, {"error": "Pick one of your playlists."})
            remember(url, known[url])
        elif self.path == "/api/sc-import":  # a SoundCloud playlist onto the USB as its own
            err = sc_import(str(body.get("url", "")))
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/sc-import/forget":  # only the playlist goes: its songs stay
            if scimport.remove(DIR, str(body.get("id", ""))):
                dj_change("list", 2)
        elif self.path == "/api/forget":
            url = str(body.get("url", ""))
            with _lists:
                save_list([p for p in saved() if p["url"] != url])
                if read("playlist.txt") == url:
                    os.remove(os.path.join(DIR, "playlist.txt"))
        elif self.path == "/api/usb":
            name = str(body.get("name", ""))
            if name and name not in volumes():
                return self.send(400, {"error": "That drive isn't plugged in."})
            choose_usb(name)
        elif self.path == "/api/usb/ok":  # your answer to "this USB has things on it: may The Crate add to it?"
            bad = usb_answer(body.get("yes"), body.get("id"))
            if bad:
                return self.send(400, {"error": bad})
        elif self.path == "/api/eject-all":  # the USB field's Eject all USBs (and its Try again): ejectall.py
            with _eject_lock:  # (two presses at once start one: ejectall.start() also holds .eject-all.lock)
                if not ejectall.running(DIR):
                    found, kept = ejectall.look()  # (kept: Time Machine couldn't be checked, so they stay in)
                    if not found and not kept:
                        return self.send(400, {"error": "No USB plugged in."})
                    pick = body.get("rekordbox")  # (the answer to "rekordbox is open. Quit it and eject?": quit or skip)
                    held = ejectall.rb_holds(found) if ejectall.rb_open() else []
                    if held and pick not in ("quit", "skip"):
                        return self.send(200, {**state(), "ejectAsk": {"held": held, "all": len(held) == len(found)}})
                    settle = bool(_dj["timer"])  # (an edit's decks' update is on its way: it goes now, the eject after)
                    if settle:
                        dj_run(0)
                    if ejectall.start(DIR, found, quit_rb=bool(held) and pick == "quit", settle=settle,
                                      kept=kept) is None:
                        return self.send(409, {"error": "Eject all USBs is already going."})
        elif self.path == "/api/eject":
            flag = os.path.join(DIR, "usb-eject.txt")
            if body.get("on"):
                open(flag, "w").close()
            elif os.path.exists(flag):
                os.remove(flag)
        elif self.path == "/api/agent":  # the Free links list, handed to Claude or Codex on this Mac
            who = str(body.get("who", ""))
            if who == "install-claude":  # Anthropic's own installer, in a window they watch
                in_terminal("claude-install.command", "curl -fsSL https://claude.ai/install.sh | bash && echo && "
                            "echo 'Claude is installed. Go back to The Crate and press Next.'\n")
                return self.send(200, state())
            if who == "login-claude" and agent_app("claude"):  # its own sign-in page, from a window they watch
                in_terminal("claude-login.command", f"exec {shlex.quote(agent_app('claude'))} auth login\n")
                _auth["at"] = 0.0
                return self.send(200, state())
            with _agent_start:  # one start at a time: two at once would both pass the check below
                h = helper_run()  # a background run going: nothing may take its place (its Stop would be lost)
                if h and h.get("bg") and h.get("live"):
                    return self.send(409, {"error": "Claude is already getting them." if body.get("job") != "scpl"
                                           else "Claude is getting the free downloads. Stop it first, or wait."})
                app = agent_app(who)
                if not app:
                    return self.send(400, {"error": "That assistant isn't on this Mac."})
                if not chrome_app():
                    return self.send(400, {"error": "Get Google Chrome first: both assistants work in it."})
                job = "scpl" if body.get("job") == "scpl" else "free"
                if job == "scpl":  # USB songs into private SoundCloud playlists
                    task, n = scplaylists.brief(DIR, who, f"http://localhost:{PORT}/to-soundcloud")
                    if not n:
                        return self.send(400, {"error": "No songs left to add: pick a USB's folders first."})
                # With the "follow, like and repost for me" switch on, Claude needs nobody to answer it: it runs on its
                # own in the background, and whatever needs the person shows on the page.
                bg = who == "claude" and job == "free" and dj.options(DIR).get("gates", True)
                if bg:
                    if not claude_signed_in(app):
                        return self.send(400, {"error": "Sign in to Claude once first: open Terminal, type claude, and "
                                                        "follow its steps. Then press the button again."})
                if job == "free":
                    task, n = agent_task(who, alone=bg)
                    if not n:
                        return self.send(400, {"error": "No free links to get right now."})
                run = {"who": who, "job": job, "at": time.time(), "n": n,
                       "links": [t for _, t, _ in free_rows()] if job == "free" else []}
                with open(os.path.join(DIR, ".agent-run.json"), "w") as f:  # the page shows its progress
                    json.dump(run, f)
                page = "/to-soundcloud" if job == "scpl" else "/free"
                if bg:
                    # A check that runs each time Claude goes to stop: while free links are left, it's sent back to the
                    # list once (agent_stop.py), so nothing it meets mid-list ends the run early.
                    hook = f"{shlex.quote(sys.executable)} {shlex.quote(os.path.join(DIR, 'agent_stop.py'))}"
                    settings = os.path.join(DIR, "agent-settings.json")
                    with open(settings, "w") as f:
                        json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": hook}]}]}}, f)
                    run.update(bg=True, pid=in_background(claude_bg_args(app, settings, task), 12 if open_chrome(page) else 2))
                    with open(os.path.join(DIR, ".agent-run.json"), "w") as f:
                        json.dump(run, f)
                    msg = (f"Claude is getting your {n} free links in Chrome. It follows, likes and reposts for you, "
                           "closes each tab when it's done, and lists here anything only you can do.")
                elif who == "claude":
                    # A Terminal window the friend watches and answers in: Claude with its Chrome connection, started
                    # in Downloads (where it renames the files), with the list as its first message.
                    brief = os.path.join(DIR, "agent-task.md")
                    with open(brief, "w") as f:
                        f.write(task)
                    wait = "echo 'Waiting a moment for Chrome to start...'; sleep 12\n" if open_chrome(page) else ""
                    # A check that runs each time Claude goes to stop: while free links are left, it's sent back to
                    # the list once (agent_stop.py), so a sign-in or a question mid-list doesn't end the run.
                    hook = f"{shlex.quote(sys.executable)} {shlex.quote(os.path.join(DIR, 'agent_stop.py'))}"
                    with open(os.path.join(DIR, "agent-settings.json"), "w") as f:
                        json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": hook}]}]}}, f)
                    in_terminal("agent-run.command", f"cd {shlex.quote(os.path.expanduser('~/Downloads'))} || exit 1\n"
                                f"{wait}exec {shlex.quote(app)} --chrome --settings "
                                f"{shlex.quote(os.path.join(DIR, 'agent-settings.json'))} \"$(cat {shlex.quote(brief)})\"\n")
                    msg = (f"Claude is opening in Terminal with your {n} songs for SoundCloud. It works in Chrome and "
                           "marks each one on the list as it goes." if job == "scpl" else
                           f"Claude is opening in Terminal with your {n} free links. It asks you once what it may do "
                           "(follow, repost...), then works in Chrome. Files come in here by themselves.")
                else:
                    subprocess.run(["pbcopy"], input=task.encode(), check=False)
                    open_chrome(page)
                    subprocess.Popen(["open", app])
                    msg = (f"Codex is opening, and the request for your {n} " + ("songs for SoundCloud" if job == "scpl"
                           else "free links") + " is copied: in a new Codex chat type @Chrome, pick it, then paste (⌘V).")
                return self.send(200, dict(state(), agentMsg=msg))
        elif self.path == "/api/agent/stop":  # Stop on the page: ends the background run (its whole session)
            try:
                run = json.loads(read(".agent-run.json") or "null") or {}
            except ValueError:
                run = {}
            if run.get("bg") and agent_ours(run.get("pid")):
                try:
                    os.killpg(int(run["pid"]), signal.SIGTERM)
                except OSError:
                    pass
            if run:
                run["stopped"] = time.time()
                with open(os.path.join(DIR, ".agent-run.json"), "w") as f:
                    json.dump(run, f)
            return self.send(200, state())
        elif self.path == "/api/synctime":
            t = str(body.get("time", ""))
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                return self.send(400, {"error": "Pick a time."})
            with open(os.path.join(DIR, "sync-time.txt"), "w") as f:
                f.write(t + "\n")
            apply_sync_time()
        elif self.path == "/api/sync":
            if not read("playlist.txt") and EDITION["downloads"]:
                return self.send(400, {"error": "Add your playlist link first."})
            # its own session: restarting the page (an update) never stops a sync or a copy halfway
            subprocess.Popen(low([os.path.join(DIR, "sync.sh")]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            time.sleep(0.4)
        elif self.path == "/api/update":  # Update: the newest version (update.sh), on its own as it restarts the page
            if EDITION["app"]:  # the app's own Check for Updates (Sparkle) does it
                subprocess.run(["open", "thecrate://update"], capture_output=True)
                return self.send(200, {"ok": True})
            if sync_running() or usb_copy() or dj.busy(DIR):
                return self.send(409, {"error": "Busy right now. Update again once it's done."})
            if not updating():
                _upd["proc"] = subprocess.Popen(["/bin/zsh", os.path.join(DIR, "update.sh")], start_new_session=True,
                                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                _upd["at"] = 0.0  # looked up again once it's done
        elif self.path == "/api/open":
            if open_for_setup(str(body.get("what", ""))):
                return self.send(404, {"error": "not found"})
        elif self.path == "/api/signin":  # the sign-in link was used, or the page is back in front
            ask_signin()
        elif self.path == "/api/same-song":  # "Same song?" Yes: the Mac's copy counts as got; No: never asked again
            p = song_path(body.get("file", ""))
            err = "That song isn't on this Mac." if not p else freedl.answer(DIR, str(body.get("link", "")), p, bool(body.get("yes")))
            if err:
                return self.send(400, {"error": err})
            if body.get("yes"):
                freedl.have(DIR, OUT)
        elif self.path == "/api/take":  # "Use this file": the file turned away for its length is this song
            got = freedl.take(DIR, OUT, str(body.get("link", "")))
            if isinstance(got, str):
                return self.send(400, {"error": got})
            picked_up(got)
        elif self.path == "/api/soulseek-bad":  # "Wrong or bad file": to the Trash, never taken again, looked for anew
            file = str(body.get("file", ""))
            if not file and not body.get("all"):
                return self.send(400, {"error": "Which file?"})
            went = soulseek.bad(DIR, SLSK, file, YTDLP)
            if not went or isinstance(went, str):
                return self.send(400, {"error": went or "That file couldn't be moved to the Trash."})
            better_back(file)  # (a better copy asked for on the Library Manager page keeps its own list)
            dj_change("playlist", 0)  # the decks' playlists follow, and its copy on the USB goes too (now, or when the USB is next in)
            search_again()  # and Soulseek is asked for another copy now, not at the next sync
        elif self.path == "/api/unskip":  # Undo of "Don't get this song" or "Wrong or bad file" (skipped.py)
            err = unskip(body.get("id"))
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/song":  # the ⋯ menu on the main page: Mark OK, its Undo, Delete
            err = song_do(body)
            if err:
                return self.send(400, {"error": err})
        elif self.path == "/api/search-name":  # the ⋯ menu's "Search with a different name": kept, then searched now
            err = search_name(body)
            if err:
                return self.send(400, {"error": err})
            if err == "":
                return self.send(200, {"note": "Saved. Sign in to Soulseek to search."})
        elif self.path == "/api/watch":
            link = str(body.get("link", ""))
            if link:
                if not any(l.split("\t")[1:2] == [link] for l in read("to-buy.tsv").splitlines()):
                    return self.send(400, {"error": "That track isn't on the list."})
                freedl.claim(DIR, link)
                if body.get("from") == "helper":  # Claude or Codex, on its list page: the song it's on now
                    with open(os.path.join(DIR, ".agent-current.json"), "w") as f:
                        json.dump({"link": link, "at": time.time()}, f)
            _watch.set()
        elif self.path == "/api/unwatch":  # the gray X on a song waiting for its download
            freedl.unclaim(DIR, str(body.get("link", "")))
        elif self.path in ("/api/scpl/settings", "/api/scpl/start", "/api/scpl/mark", "/api/scpl/made",
                           "/api/scpl/forget"):  # USB songs into private SoundCloud playlists
            try:
                if self.path == "/api/scpl/settings":
                    scplaylists.set_settings(DIR, body)
                elif self.path == "/api/scpl/start":
                    scplaylists.start(DIR, str(body.get("usb", "")), [str(i) for i in body.get("ids") or []][:400])
                elif self.path == "/api/scpl/mark":
                    scplaylists.mark(DIR, str(body.get("k", "")), str(body.get("status", "")), str(body.get("url", "")),
                                     str(body.get("note", "")), helper_name() if body.get("from") == "helper" else "you")
                elif self.path == "/api/scpl/made":
                    scplaylists.made(DIR, str(body.get("name", "")), str(body.get("url", "")))
                else:
                    scplaylists.forget(DIR)
            except ValueError as e:
                return self.send(400, {"error": str(e)})
        elif self.path == "/api/needs":  # what a free link needs: paid, members only, gone, skipped (or cleared)
            link, kind = str(body.get("link", "")), str(body.get("kind", ""))
            row = next((p for p in (l.split("\t") for l in read("to-buy.tsv").splitlines()) if p[1:2] == [link]), None)
            if not row or len(row) < 3 or not re.match(r"https?://", row[2]):
                return self.send(400, {"error": "That song has no free link on the list."})
            if kind and kind not in links.KINDS:
                return self.send(400, {"error": "Pick what it needs."})
            links.mark(DIR, link, row[2], kind, str(body.get("note", "")),
                       helper_name() if body.get("from") == "helper" else "you")
        elif self.path == "/api/copy":
            usb = read("usb.txt")
            if not usb or not os.path.isdir(f"/Volumes/{usb}"):
                return self.send(400, {"error": f"Plug in {usb or 'your USB'} first."})
            if not usb_copy():  # one already running: the page just shows it
                subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 start_new_session=True, env=pressed())
                for _ in range(10):  # until it says it has started, so the page shows it straight away
                    time.sleep(0.1)
                    if usb_copy():
                        break
        else:
            return self.send(404, {"error": "not found"})
        self.send(200, state())


_watch = threading.Event()  # set by a Free Download click or the page coming back into view: look now


def watching():
    """The still-to-get tracks whose Free Download was clicked in the last few minutes."""
    return list(freedl.claims(DIR))


def fetching():
    """The songs still to get whose Free Download was clicked in the last day, newest click first, for the top of
    Left to find: {link: {"age": seconds since the click, "state": ...}}. "wait" while Downloads is watched for it
    (freedl.CLAIM_MINS), "fail" when a file came in for it after the click and wasn't kept (why: inboxWhy), "out"
    when nothing came in time. A song taken in leaves to-buy.tsv, and so this list (the page shows it Done)."""
    now, why = time.time(), freedl.load_json(DIR, freedl.WHY)
    todo = {p[1] for p in (l.split("\t") for l in read("to-buy.tsv").splitlines()) if len(p) > 1}
    got = {}
    for k, t in sorted(freedl.kept(DIR).items(), key=lambda x: -x[1]):
        if k not in todo:
            continue
        w = why.get(k)
        state = ("fail" if isinstance(w, dict) and w.get("at", 0) >= t
                 else "wait" if now - t < freedl.CLAIM_MINS * 60 else "out")
        got[k] = {"age": max(0, round(now - t)), "state": state}
    return got


def newer(a, b):
    """True when file a changed after file b (or b doesn't exist yet)."""
    try:
        return os.path.getmtime(os.path.join(DIR, a)) > os.path.getmtime(os.path.join(DIR, b))
    except FileNotFoundError:
        return os.path.exists(os.path.join(DIR, a))


def usb_renamed():
    """The USB you chose, plugged in under a new name (renamed in Finder): The Crate follows it there, known by the
    id it left on it (usb_ask.py), and carries on copying to it and backing it up as before."""
    usb = read("usb.txt").strip()
    root = os.environ.get("VOLUMES") or "/Volumes"
    if not usb or os.path.isdir(os.path.join(root, usb)):
        return
    new = usb_ask.follow(DIR, usb, root)
    if not new:
        return
    with open(os.path.join(DIR, "usb.txt"), "w") as f:
        f.write(new + "\n")
    with open(os.path.join(DIR, "usb.log"), "a") as f:
        f.write(f'{time.strftime("%F %R")}  USB "{usb}" is called "{new}" now: The Crate follows it\n')
    subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def usb_again(mount):
    """The sync's last copy waiting for Main at MOUNT (usb.sh's .usb-again: the id and mount it was asked for). One
    left for another stick, or for Main at another mount, is moot: never that one's eject."""
    uid, _, at = read(".usb-again").partition("\t")
    try:
        main = usbroles.main_id(usbroles.migrate(DIR))
    except (OSError, ValueError):
        main = ""
    return bool(uid) and uid == main and bool(mount) and os.path.abspath(at) == os.path.abspath(mount)


def usb_follow():
    """While a sync runs and the USB is plugged in, tracks that passed the safety check since the last copy go on it
    as they arrive (usb.sh doesn't eject mid-sync; the sync's own last copy does, or this once the sync is over)."""
    usb = read("usb.txt")
    again = os.path.join(DIR, ".usb-again")
    if usb_copy():
        return
    main = usb_plugged()  # (your main one, by its id)
    if main and not usbroles.may_sync(DIR, main):  # (Auto sync off: it waits for Send to decks, never retried)
        with contextlib.suppress(OSError):  # (so does the sync's last copy that waited: kept, it would hold Eject
            os.remove(again)                 # all, backups and MP3 copies for as long as the USB is in)
        return
    mount = usb and os.path.isdir(f"/Volumes/{usb}") and main
    if not mount:
        with contextlib.suppress(OSError):  # (Main went: the copy that waited is moot, and a left one would keep
            os.remove(again)                 # the next plug-in's copy from ejecting)
        return
    if os.path.exists(again) and not usb_again(mount):  # (left for another stick or mount: moot)
        with contextlib.suppress(OSError):
            os.remove(again)
    if sync_running():
        if not newer("safety-ok.tsv", ".usb-done"):
            return
        env = None
    elif (waited := os.path.exists(again)) or (usb_result(read("usb.log").splitlines()) or {}).get("mid"):
        # the sync ended without its last copy (stopped, an older sync.sh, or asked while the USB's copy or full check
        # still ran: usb.sh's .usb-again): it runs now. CRATE_AGAIN: the one that waited, so it ejects (when ticked)
        # even with nothing new left to copy (the copy it waited for took them)
        with contextlib.suppress(OSError):
            os.remove(again)
        env = {**os.environ, "CRATE_FINAL": "1", **({"CRATE_AGAIN": "1"} if waited else {})}
    else:
        return
    subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


WEEK = 7 * 86400


_roles = {"at": 0.0, "page": None}


def usb_roles(fresh=False):
    """Your USBs for the page (usbroles.page: Main, the ones you keep up to date, a new one plugged in), asked again
    at most every 15 s (each stick is asked for its id). usb.txt follows the name Main is plugged in under."""
    if fresh or _roles["page"] is None or time.time() - _roles["at"] > 15:
        try:
            usbroles.main_name(DIR)
            _roles["page"] = usbroles.page(DIR)
        except Exception as e:  # never stops the page
            dj.log(DIR, f"USB PROBLEM: your USBs couldn't be listed ({e!r})"[:300])
            _roles["page"] = _roles["page"] or {"sticks": [], "new": [], "main": read("usb.txt").strip()}
        _roles["at"] = time.time()
    return _roles["page"]


def usb_role(body):
    """Your press on a USB: Use as main, Also keep up to date, Ignore (on the new-USB line), or in Options a role
    changed or Forget. A USB you keep up to date gets its copy and decks right away. Returns an error line or None."""
    role = str(body.get("role") or "")
    page = usb_roles(fresh=True)
    x = next((s for s in page["sticks"] if s["id"] == body.get("id")), None)
    if not x:
        return "That USB isn't known any more."
    at = os.path.join(os.environ.get("VOLUMES") or "/Volumes", x["name"])
    if role == "forget":
        if x["role"] == "main":
            return "Choose another USB as your main one first."
        usbroles.set_by_id(DIR, x["id"], None)
    elif role not in usbroles.ROLES:
        return "Not something a USB can be."
    elif x["role"] == "main" and role != "main":  # (Main changes only by making another USB Main, plugged in or not)
        return "Choose another USB as your main one first."
    elif x["in"]:
        if usb_copy() or rebuilding():
            return "Wait for the copy to finish first."
        try:  # (only its role: a stick with things on it still waits for your Go ahead, asked on the page)
            usbroles.set_role(DIR, at, role, uid=x["id"])
        except (OSError, ValueError) as e:
            return f"Couldn't use that USB ({e})."
        if role != "off":
            subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif not usbroles.set_by_id(DIR, x["id"], role):
        return "Choose another USB as your main one first." if x["role"] == "main" else "That USB isn't known any more."
    usb_roles(fresh=True)
    return None


def usb_auto(body):
    """Auto sync: Syncs when plugged in for one USB, by its id, plugged in or not. Picking it only sets it: nothing
    runs now (Send to decks does). Only Main and kept USBs have it. Returns an error line or None."""
    if not usbroles.set_auto(DIR, str(body.get("id") or ""), bool(body.get("on"))):
        return "Use it as main or keep it up to date first."
    usb_roles(fresh=True)
    return None


def usb_plugged():
    """Your main USB's folder when it is plugged in (known by the stick itself, not its name), else ""."""
    try:
        return usbroles.main_in(DIR)
    except (OSError, ValueError):
        return ""


def rebuilding():
    """The rebuild of a USB going on now (rebuild.py go: its pid in .rebuilding)."""
    try:
        os.kill(int(read(".rebuilding").strip()), 0)
        return True
    except (ValueError, OSError):
        return False


def usb_weekly(now=None):
    """The USB check without a plug-in: once its last full check (health.json) is a week old while it stays plugged
    in, the plug-in copy and check (usb.sh) runs by itself; tried at most once a day. Once the USB is out, its
    plug-in mark goes (.usb-in: the next one counts as a new plug-in, selfcheck.wear). True when usb.sh started."""
    now = now or time.time()
    import selfcheck
    if not usb_plugged():
        with contextlib.suppress(OSError):
            os.remove(os.path.join(DIR, selfcheck.PLUG))
        return False
    if usb_copy() or rebuilding():
        return False
    try:  # (this USB's own last full check: a check of the Mac, another stick or after an edit doesn't count. By the
        # stick's id: another USB with its name never counts for it; a file from before ids were kept, by its name)
        with open(os.path.join(DIR, "health.json")) as f:
            h = json.load(f)
        by_id = h.get("fullById") if isinstance(h.get("fullById"), dict) else {}
        uid = usbroles.which(DIR, usb_plugged())[0]  # (a stick not by id yet, from before ids were kept: its name,
        named = (h.get("full") or {}).get(os.path.basename(usb_plugged()))  # unless that check was another stick's)
        last = int((by_id[uid] if uid in by_id else named if named not in by_id.values() else 0) or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        last = 0
    tried = os.path.getmtime(os.path.join(DIR, ".usb-weekly")) if os.path.exists(os.path.join(DIR, ".usb-weekly")) \
        else 0
    if now - last < WEEK or now - tried < 86400:
        return False
    with open(os.path.join(DIR, ".usb-weekly"), "w") as f:
        f.write(str(int(now)))
    subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def sync_fix_usb():
    """Send to decks: with your main USB or one you keep up to date plugged in, the plug-in run now (usb.sh: the copy,
    the decks' libraries in step, then the full check and its repairs, for each of them, Syncs when plugged in off
    too); without Main, or while a sync runs, the decks' libraries as well (dj.py, and its check)."""
    main = usb_plugged()
    if (main or usb_mine()) and not rebuilding():
        if usb_copy():  # (a copy running now, one nobody pressed may have left an off USB alone: yours runs after it)
            usb_after_copy()
        else:
            subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True, env=pressed(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if main and not sync_running():
            return
    # (songs still coming in: usb.sh only copies then, so the decks are brought in step here, your waiting cues too)
    dj_run(0, press=True)


# Safe sync (safesync.py): Send to decks' "What will change" sheet, the cues of yours waiting, Sync history's Undo
_safe = {"plan": None, "undo": None}
_safe_lock = threading.RLock()  # (single-flight: a double tap, or the Mac page, the phone and the cloud at once)
SAFE_BUSY = "An Undo is already running"


def safe_plan():
    """What Send to decks would change now (dj.py --plan: written to no library), worked out in the background for
    the sheet; one at a time."""
    t = _safe["plan"]
    if t and t.is_alive():
        return

    def go():
        try:
            subprocess.run([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--plan"], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=420)
        except (OSError, subprocess.TimeoutExpired) as e:
            dj.log(DIR, f"SYNC PLAN PROBLEM: {e!r}"[:300])
    _safe["plan"] = threading.Thread(target=go, daemon=True)
    _safe["plan"].start()


def safe_answer(body):
    """The sheet's Go (or the chip's Review then Go): the kinds you said "Don't ask again" for stop asking, the
    cues of yours it listed go ahead (the newer edit wins), and the sync runs as your press. Never while Set it up
    brings its songs in or takes them back, or after one stopped partway (starter.held)."""
    no = body.get("go") and starter_go_no()
    if no:
        return no
    never = [k for k in body.get("never") or [] if k in safesync.ASK]
    if never:
        err = dj.set_options(DIR, {safesync.ASK[k]: False for k in never})
        if err:
            return err
    sigs = [x for x in body.get("sigs") or [] if isinstance(x, str)][:2000]
    if sigs:
        safesync.approve(DIR, sigs)
    if body.get("go"):
        safesync.resume(DIR)
        with _tools_lock:  # (a second Go meanwhile finds its DJ tools setting up: their send follows them)
            rec = starter.load(DIR) or {}
            if rec.get("stage") == "check":  # (Set it up's first sync: its done line follows it)
                starter.update(DIR, stage="sending", sentAt=time.time(), error="", fix="", shutAt=0)
                if rec.get("error") in (TOOLS_SAY, TOOLS_FAILED):  # (its Set up the DJ tools: they set up first)
                    dj_tools(starter_send, starter_no_tools)
                    return None
            elif rec.get("stage") == "sending" and _tools["t"] and _tools["t"].is_alive():
                return None
        sync_fix_usb()
    return None


def safe_undo(body):
    """Sync history's Undo (or Redo): every library back as it was before that sync, in the background (dj.py
    --undo-sync); the page shows it running, then done or what stopped it. One at a time: the check and the start
    hold one lock, so a second press meanwhile gets "already running" and never rewrites the running one's line.
    Its end goes up to the cloud soon after (the phone away from home sees it)."""
    if not _safe_lock.acquire(blocking=False):
        return SAFE_BUSY
    try:
        return _safe_undo(body)
    finally:
        _safe_lock.release()


def _safe_undo(body):
    t = _safe["undo"]
    if t and t.is_alive():
        return SAFE_BUSY
    sid = str(body.get("id") or "")
    if not any(r["id"] == sid for r in safesync.history(DIR)):
        return "That sync can't be undone any more"
    open_ = safesync.apps_open()
    if open_:
        return f"Close {' and '.join(open_)} first"
    redo = bool(body.get("redo"))
    safesync.undo_said(DIR, "", running=True, redo=redo)
    stop = "Redo stopped: " if redo else "Undo stopped: "

    def go():
        try:
            r = subprocess.run([sys.executable, os.path.join(DIR, "dj.py"), DIR, OUT, "--undo-sync"],
                               input=json.dumps({"id": sid, "redo": redo}), capture_output=True,
                               text=True, timeout=900)
            if r.returncode:
                safesync.undo_said(DIR, stop + ((r.stderr.strip().splitlines() or ["it failed"])[-1])[:160], redo=redo)
        except (OSError, subprocess.TimeoutExpired) as e:
            safesync.undo_said(DIR, f"{stop}{e}"[:200], redo=redo)
        _cloud_now.set()  # (the end, and the cues it put back, to the cloud now: not in up to 10 minutes)
    _safe["undo"] = threading.Thread(target=go, daemon=True)
    _safe["undo"].start()
    return None


def safe_op(body):
    """The phone's: Go (the cues of yours waiting, or the syncs paused after an Undo), Sync history's Undo or Redo,
    or Undo the rest (only for the sync it was pressed on); from the cloud too (cloud.py's _safe: pressed on the phone
    away from home). One at a time. Cancel (the one from the phone waiting in the cloud) needs no turn."""
    if body.get("op") == "cancel":
        return safe_cancel(body)
    if not _safe_lock.acquire(blocking=False):
        return SAFE_BUSY if body.get("op") != "go" else "Already on it"
    try:
        return _safe_op(body)
    finally:
        _safe_lock.release()


def _safe_op(body):
    op = body.get("op")
    if op == "go":
        return safe_answer({"sigs": body.get("sigs"), "go": True})
    if op == "undo":
        return safe_undo({"id": body.get("id"), "redo": bool(body.get("redo"))})
    if op == "rest":  # (an Undo that stopped partway: on from where it stopped, only for the one it was pressed on)
        rest = safesync.status(DIR).get("rest")
        return safe_undo({"id": rest}) if rest and str(body.get("id") or "") == rest else "Nothing left to undo"
    return "bad request"


def safe_cancel(body):
    """Cancel for the Undo from the phone waiting in the cloud (the Mac page's, or the phone's at home): never run,
    unless this Mac started it already. Outside the lock: a call to the cloud never holds up a press here."""
    if not isinstance(body.get("n"), int) or isinstance(body.get("n"), bool):
        return "bad request"
    err = cloud.safe_cancel(DIR, body["n"])
    if not err:
        _safe_peek.update(wait=None, at=time.time(), gen=_safe_peek["gen"] + 1)
    return err


_safe_peek = {"at": 0.0, "wait": None, "t": None, "gen": 0}  # (gen: a Cancel since the look began, so it's not shown again)
SAFE_PEEK_EVERY = 60  # seconds


def safe_wait():
    """The Undo from the phone waiting in the cloud for this Mac (cloud.safe_peek), as last seen, for the Mac page
    with Cancel: looked up again in the background at most every minute while the cloud is on; gone once this Mac
    has taken it (cloud.py notes it before it runs it)."""
    p = _safe_peek
    c = cloud.load(DIR)
    if not (c.get("on") and cloud.token(DIR)):
        p["wait"] = None
        return None
    if time.time() - p["at"] >= SAFE_PEEK_EVERY and not (p["t"] and p["t"].is_alive()):
        p["at"] = time.time()

        def go(gen=p["gen"]):
            try:
                w = cloud.safe_peek(DIR)
            except cloud.CloudError:
                return  # (the cloud not reached: the last one seen stays till it is)
            if p["gen"] == gen:
                p["wait"] = w
        p["t"] = threading.Thread(target=go, daemon=True)
        p["t"].start()
    w, took = p["wait"], c.get("safeTook") if isinstance(c.get("safeTook"), dict) else {}
    return w if w and took.get("n") != w["n"] else None


def safe_state(options, peek=False):
    """safesync.status for the Mac page and the phone at home: with planning, a stopped Undo said as stopped, and
    (peek) the Undo from the phone waiting in the cloud (wait), which the cloud's own report never carries."""
    out = safesync.status(DIR, options)
    if peek:
        out["wait"] = safe_wait()
    out["planning"] = bool(_safe["plan"] and _safe["plan"].is_alive())
    if out.get("undo") and out["undo"].get("running") and not (_safe["undo"] and _safe["undo"].is_alive()) \
            and time.time() - out["undo"].get("at", 0) > 900:
        out["undo"] = {**out["undo"], "running": False, "said": ("Redo" if out["undo"].get("redo") else "Undo") + " stopped: try again"}
    return out


_after = {"t": None}


def usb_after_copy(most=6 * 3600):
    """Send to decks pressed while a copy to a USB runs (.usb-copy): the plug-in run as your press once it is done
    (one waits at a time; a rebuild started meanwhile goes first)."""
    if _after["t"] and _after["t"].is_alive():
        return

    def wait():
        end = time.time() + most
        while usb_copy() and time.time() < end:
            time.sleep(2)
        if not usb_copy() and not rebuilding():
            subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True, env=pressed(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _after["t"] = threading.Thread(target=wait, daemon=True)
    _after["t"].start()


def rebuild_cut():
    """A rebuild cut short after its erase: the stick has a new volume id the roles don't know yet, so it is found
    where the rebuild left it (rebuild.resume proves it is that very disk before anything goes back). Else ""."""
    import rebuild
    try:
        cut = rebuild.going(DIR)
    except rebuild.Refused:
        return ""
    vol = os.environ.get("VOLUMES") or "/Volumes"
    names = [*(cut or {}).get("mounts", []), (cut or {}).get("shown") or "", read("usb.txt").strip()] if cut else []
    return next((os.path.join(vol, n) for n in names if n and os.path.isdir(os.path.join(vol, n))), "")


def rebuild_start(go=False, name="", songs=None, token="", mode=""):
    """Rebuild this USB (rebuild.py): first only its check, which makes everything safe and changes nothing on the
    USB; then, on the one confirm button naming that very USB, its songs, the plan it was shown for (token: each
    check's own) and what it does (mode: "erase", or "resume": only puts back), the erase and the putting back.
    Never by itself. Returns an error line, or None."""
    import rebuild
    at = usb_plugged() or rebuild_cut()
    if not at:
        return "Plug the USB in first."
    if rebuilding():
        return None
    st = rebuild.state(DIR)
    if st.get("stage") == "starting":  # (a second press of the confirm: the first one is already on its way)
        return None
    if usb_copy():
        return "A copy to the USB is still going: try again once it's done."
    if go and (st.get("stage") != "ready" or st.get("usb") != os.path.basename(at) or name != st.get("usb")
               or songs != st.get("songs") or not token or token != st.get("token")
               or mode != ("resume" if st.get("resume") else "erase")):
        return "Check the USB again first: it isn't the one that was made safe."
    if not go and st.get("stage") == "securing" and time.time() - (st.get("at") or 0) < 3600:
        return None
    if go:  # (the ready state is used up before the start: a double press never starts two)
        rebuild.say(DIR, **{k: v for k, v in st.items() if k != "at"} | {"stage": "starting"})
    subprocess.Popen([sys.executable, os.path.join(DIR, "rebuild.py"), "go" if go else "check", DIR, at, OUT]
                     + ([token] if go else []),
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    return None


BETTER_OFF = "better-off.txt"  # songs you stopped the better-copy search for (the page's "Stop looking")
BETTER_EVERY = 600
_better = {"at": 0.0}


def better_row(s):
    """The still-to-get row that asks Soulseek for a better copy of a song of yours below gig quality (dj.better
    swaps it in once it lands)."""
    rel = s["rel"]
    name = " - ".join(x for x in (s["artist"], s["title"]) if x) or os.path.splitext(rel)[0]
    return [name, "better:" + rel, "", round(s.get("length") or 0) or "", s["artist"], s["title"], rel, ""]


def better_all(now=None):
    """Every song below gig quality gets a better copy looked for by itself (as its own "Find a better copy"), unless
    you marked it OK or stopped that search. Every 10 minutes at most, and only once Soulseek is signed in. Returns
    how many were added."""
    now = time.time() if now is None else now
    if now - _better["at"] < BETTER_EVERY or not EDITION["downloads"] or not soulseek_ready():
        return 0
    _better["at"] = now
    oks, stopped = okmark.rels(DIR), set(read(BETTER_OFF).splitlines())
    lows = [s for s in dj.library(DIR, OUT) if s["key"].startswith("file:") and low_song(s) and s["rel"] not in oks
            and s["rel"] not in stopped and not s.get("friend")]
    if not lows:
        return 0
    with soulseek.locked(DIR):
        rows = friend.wanted(DIR)
        have = {r[6] for r in rows}
        new = [better_row(s) for s in lows if s["rel"] not in have]
        if new:
            friend.save_wanted(DIR, rows + new)
    if new:
        dj.log(DIR, f"better copies: looking for {len(new)} song{'s' if len(new) != 1 else ''} below gig quality")
        search_again()
    return len(new)


def watch_downloads():
    """Still-to-get tracks bought or unlocked by hand land in Downloads; take them (freedl.inbox), then copy
    anything new to the USB when it's plugged in. Every minute, or every 3 s for 45 min after a Free Download
    click. Not while a sync reads SoundCloud (it rewrites the list then); its Soulseek step is fine."""
    while True:
        _watch.wait(3 if freedl.claims(DIR) else 30 if sync_running() else 60)
        _watch.clear()
        reload_jobs()
        try:
            usb_renamed()
        except Exception as e:  # never stop this watch; the error goes to usb.log
            with open(os.path.join(DIR, "usb.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  USB rename check FAILED: {e!r}\n")
        usb_follow()
        try:  # (what a USB rebuild he never confirmed held on this Mac: to the Trash once stale)
            import rebuild
            for p in rebuild.tidy(DIR):
                with open(os.path.join(DIR, "usb.log"), "a") as f:
                    f.write(f"{time.strftime('%F %R')}  USB rebuild: what a check held, never used, is in the Trash"
                            f" ({os.path.basename(p)})\n")
        except Exception as e:  # never stop this watch; the error goes to usb.log
            with open(os.path.join(DIR, "usb.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  USB rebuild tidy FAILED: {e!r}\n")
        try:
            usb_weekly()
        except Exception as e:  # never stop this watch; the error goes to usb.log
            with open(os.path.join(DIR, "usb.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  USB weekly check FAILED: {e!r}\n")
        if sync_phase() == "soundcloud":
            continue
        try:
            got = freedl.inbox(DIR, OUT)
        except Exception as e:  # never stop the page; the error goes to free.log
            got = []
            with open(os.path.join(DIR, "free.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  Downloads pickup FAILED: {e!r}\n")
        if got:
            picked_up(got)
        try:  # a song to get already in the music folder as another copy (moved by hand, a Liked Song): got
            freedl.have(DIR, OUT)
        except Exception as e:
            with open(os.path.join(DIR, "free.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  library check FAILED: {e!r}\n")
        try:  # a song below gig quality: a better copy looked for by itself
            better_all()
        except Exception as e:
            dj.log(DIR, f"BETTER PROBLEM: {e!r}"[:300])


def deck_lists():
    """The decks' playlists in their order, each with its songs' paths (the Cue Editor's box, the phone's filter)."""
    g, lib = genres.load(DIR), dj.library(DIR, OUT)
    lists = dj.playlists(lib, g, dj.came_lists(DIR), layout.load(DIR)["other"], liked.folder(DIR))
    try:  # the same lists the decks were given: one held by keeplists.py is shown as held (only a look)
        lists = keeplists.hold(DIR, OUT, lib, lists, [], dj.SOUNDCLOUD, rows=dj.listing(DIR), save_it=False)[0]
    except Exception:
        pass  # (the decks' run says it loudly in dj.log; the page shows the lists as made)
    out = [{"name": n, "files": [s["rel"] for s in items]} for n, items in lists]
    try:  # then your own (myplaylists.py), as the decks have them: in their own folder, so a name never clashes
        out += [{"name": f"{myplaylists.MINE_PREFIX}{n}", "label": n, "mine": i, "files": rels}
                for i, n, rels in myplaylists.deck(DIR, lib, remember=False, all=True)]  # (one off the USB too)
    except Exception:
        pass
    return out


def sc_came():
    """The SoundCloud playlists as they are there, for the phone: each song in its place, the ones on their way too."""
    return scimport.phone(DIR, dj.library(DIR, OUT))


def cloud_extra(rel):
    """What cloud.run sends of a song beside its cues: its file, clock shift, grid, smart cues and waveform."""
    p = song_path(rel)
    if not p:
        return None
    sc, shift = song_cues(rel), pad_shift(rel)
    gr, _ = song_grid(rel, shift)
    e = gridedit.load(DIR).get(rel)  # (when the grid was set here: the cloud dates the grid by it, as a cue's slot)
    return {"path": p, "shift": shift, "grid": gr, "gridT": float(e.get("t") or 0) if isinstance(e, dict) and e.get("bpm") else 0.0,
            "smart": sc["smart"],
            "wave": lambda: phone.lite(waveform.get(DIR, p, True))}  # (the phone's half-detail one, as over Tailscale)


_cloud_now = threading.Event()


def cloud_once():
    if cloud.run(DIR, phone_songs, pad_current, pad_keyed_rel, cloud_extra, deck_lists, grid=PhoneGrid, sc_add=sc_import,
                 safe=(safe_op, lambda: safe_state(dj.options(DIR))), came=sc_came, mine=lists_sync,
                 when=slot_times, at=slot_at):  # (Sync history for the phone away from home)
        dj_change("cue", 8)  # the phone's edits, on to every library as a save in the Cue Editor


CLOUD_FIRST = 30  # seconds after start: the first send (the page and the USB come first)


def cloud_awake(c, connected):
    """True while this Mac still has songs' sound to send to the cloud (saved progress n < N), so it stays awake until
    they're up (a sleeping Mac left the phone with songs it couldn't play); never when the cloud is off, signed out
    (401), out of space or stopped by any other problem (read-only, resting at the limit)."""
    p = c.get("progress") or {}
    if not (c.get("on") and connected) or c.get("full") or c.get("error") or c.get("sender"):
        return False  # (sender: another Mac of the account sends them)
    return int(p.get("n") or 0) < int(p.get("N") or 0)


KEEP = " · keep your Mac on, lid open"  # (caffeinate -i keeps it awake, but closing the lid still puts it to sleep)
KEEP_DONE = "✓ All done · you can close the lid"


def keep_open(phase, copy, c, connected, imports=(), eject=None, usb="", work=()):
    """The main page's one line while work that needs this Mac on is running, else "": a copy to a USB, a job writing
    to the USB (usb: keep_work), Eject all USBs waiting for one of them (ejectall.status), songs' sound still going up
    for the phone (cloud_awake: what keeps the Mac awake too), a sync getting songs, then the other long jobs (work:
    keep_work), then songs' energy being rated (energy.status). app.py runs on its own (launchd), so closing the page
    or the menu-bar app stops none of it; the Mac sleeping (the lid closed) or turning off does."""
    p = c.get("progress") or {}
    ejecting = bool(eject) and eject.get("phase") not in (None, "done")
    if copy:
        say = "Copying songs to your USB" + (f" · {copy['done']:,} of {copy['total']:,}" if copy.get("total") else "") + \
            (", then ejecting your USBs" if ejecting else "")
    elif usb:
        say = usb + (", then ejecting your USBs" if ejecting else "")  # (Eject all USBs waits for it)
    elif ejecting:
        say = "Ejecting your USBs" if eject["phase"] == "ejecting" else "Waiting to eject your USBs"
    elif cloud_awake(c, connected):
        say = f"Sending songs to your phone · {int(p.get('n') or 0):,} of {int(p['N']):,}"
    elif phase and (busy := [i for i in imports if i.get("state") == "reading" or i.get("state") == "working" and i.get("coming")]):
        # a SoundCloud playlist being brought in (scimport.status): its track list read, then its songs got, at a sync
        i = next((i for i in busy if i["state"] == "reading"), busy[0])
        name = i.get("title") or "your SoundCloud playlist"
        say = (f"Reading {name}" if i["state"] == "reading"
               else f"Getting songs for {name} · {int(i.get('n') or 0):,} of {int(i.get('N') or 0):,}")
    elif phase:
        say = "Getting songs from Soulseek" if phase == "soulseek" else "Getting new songs"
    elif work:
        say = work[0]
    elif e := energy.status(DIR):  # songs' energy being rated (energy.py): the first time, a few minutes
        say = (f"Energy: paused while {e[2]} is open · {e[0]:,} of {e[1]:,}" if e[2]
               else f"Rating your songs' energy · {e[0]:,} of {e[1]:,}")
    else:
        return ""
    return say + KEEP


_working = {"convert": 0}  # request-long jobs going now (files being converted), for the keep-open line
_work_lock = threading.Lock()


@contextlib.contextmanager
def working(what):
    with _work_lock:
        _working[what] += 1
    try:
        yield
    finally:
        with _work_lock:
            _working[what] -= 1


def keep_work():
    """The long jobs other than a copy, the cloud and a sync that need this Mac on, as the keep-open line words them,
    with how far each has got: (usb, work). usb: one writing to the USB or the decks; work: the rest, most first."""
    def far(name, words):
        got = progress(name)
        return words + (f" · {got[0]:,} of {got[1]:,}" if got and got[1] else "") if got else ""
    run = (autodecks.load(DIR).get("running") or {})
    decks = dj.busy(DIR) or bool(run) and time.time() - float(run.get("at") or 0) < 3600
    bk = backup.progress(DIR) or {}
    usb = "Rebuilding your USB" if rebuilding() else "Sending to your decks" if decks else (
        ("Putting your backup back" if bk["what"] == "restore" else "Backing up your USB")
        + (f" · {bk['done']:,} of {bk['of']:,}" if bk["of"] else "")) if bk else far(
        ".usb-mp3-progress", "Making MP3s for your USB")
    learn, work = learn_state(), []
    if _starter["t"] and _starter["t"].is_alive():  # (Set it up: the songs coming in, then their check)
        work.append("Checking your songs" if (starter.load(DIR) or {}).get("step") == "safe"
                    else far(starter.PROGRESS, "Bringing in your songs") or "Bringing in your songs")
    if _tools["t"] and _tools["t"].is_alive():
        work.append("Setting up the DJ tools")
    if learn["busy"]:
        g = learn.get("progress") or {}
        work.append("Learning your cues" + (f" · {g['done']:,} of {g['total']:,}" if g.get("total") else ""))
    work += [w for w in (far(".aiff-progress", "Making AIFFs"), far(".details-progress", "Filling in song details"),
                         far(".mp3-progress", "Making MP3s"), far(".naming-progress", "Fixing song names")) if w]
    if _working["convert"]:
        work.append("Converting your files")
    return usb, work


def keep_now(phase=None, copy=None, imports=None, eject=None):
    """The keep-open line now (keep_open with every job), then KEEP_DONE for a minute once the work it showed is over."""
    phase = sync_phase() if phase is None else phase
    usb, work = keep_work()
    say = keep_open(phase, usb_copy() if copy is None else copy, cloud.load(DIR), bool(cloud.token(DIR)),
                    scimport.status(DIR) if imports is None else imports,
                    ejectall.status(DIR) if eject is None else eject, usb=usb, work=work)
    now = time.time()
    if say:
        _kept.update(was=say, at=now)
        return say
    return KEEP_DONE if _kept["was"] and now - _kept["at"] < 60 else ""


_kept = {"was": "", "at": 0.0}  # the last keep-open line shown, and when (its done state after)


_awake = None  # (the one caffeinate this app started: `-w` ends it with the app too)


def cloud_keep_awake(starting=False):
    """starting: a run is about to begin (one can last hours), so awake whenever the cloud is on and connected;
    after it, only while cloud_awake says sound is still to send."""
    global _awake
    try:
        c, connected = cloud.load(DIR), bool(cloud.token(DIR))
        want = bool(c.get("on") and connected) if starting else cloud_awake(c, connected)
    except Exception:
        want = False
    on = _awake is not None and _awake.poll() is None
    if want and not on and os.path.exists("/usr/bin/caffeinate"):
        _awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif on and not want:
        _awake.terminate()
        try:
            _awake.wait(5)  # (no zombie left)
        except subprocess.TimeoutExpired:
            pass
        _awake = None


def cloud_loop():
    """The Crate cloud, when on: the phone's edits in and what changed out, half a minute after the app opens (so the
    library goes up while The Crate is open, nothing to press), then every 10 minutes or on "Send now"."""
    wait = CLOUD_FIRST
    try:
        cloud.find(DIR)  # (a git install: the cloud's address, published beside the releases, so nothing to paste)
    except Exception:
        pass
    while True:
        _cloud_now.wait(wait)
        wait = 600
        _cloud_now.clear()
        cloud_keep_awake(starting=True)
        try:
            cloud_once()
        except Exception as e:  # never stop the page; the error goes to cloud.log and the Options line
            with open(os.path.join(DIR, "cloud.log"), "a") as f:
                f.write(f"{time.strftime('%F %R')}  CLOUD PROBLEM: {e!r}\n")
        cloud_keep_awake()


def cloud_post(body):
    op = body.get("op")
    try:
        if op == "connect":
            cloud.connect_start(DIR, body.get("url") or None)
            threading.Thread(target=lambda: cloud.connect_wait(DIR) and _cloud_now.set(), daemon=True).start()
        elif op in ("on", "off"):
            with cloud.change(DIR) as c:
                c["on"] = op == "on"
            if op == "on":
                _cloud_now.set()
            else:
                cloud_keep_awake()
        elif op == "now":
            _cloud_now.set()
        elif op == "leave":
            cloud.disconnect(DIR)
            cloud_keep_awake()
        elif op == "ask":  # (Ask for more: kept in the cloud for its administrator)
            cloud.ask(DIR)
        elif op == "give":  # (the administrator's Give $5 more)
            cloud.give(DIR, str(body.get("id") or ""))
        elif op == "share":  # Options: share my cue style (off unless switched on; off takes out what was shared)
            on = body.get("on") is True
            if on:
                with cloud.change(DIR) as c:
                    c["share_cues"] = True
                _cloud_now.set()  # (shared on the run, with its songs' genre group)
            else:
                cloud.share(DIR, False)
        else:
            return "bad request"
    except cloud.CloudError as e:
        return str(e)
    return None


def signin_first_post(body):
    """The sign-in screen (signin_first.py): {op: signin, email, password} | {op: create, name, email, password} |
    {op: setpw, password} | {op: pwlater} | {op: back} | {op: start, email} (Sign in with your browser: the code; email optional) | {op: open} |
    {op: forgot} (the cloud's Forgot password? page, in the browser) | {op: later}. None, or what went wrong. A password is passed on to the cloud only, never kept or logged."""
    op = body.get("op")
    s = lambda k, n: str(body.get(k) or "")[:n]
    if op == "signin":
        return signin_first.signin(DIR, s("email", signin_first.EMAIL_MAX), s("password", signin_first.PW_MAX + 1),
                                   on_connected=_cloud_now.set)
    if op == "create":
        return signin_first.create(DIR, s("name", 80), s("email", signin_first.EMAIL_MAX),
                                   s("password", signin_first.PW_MAX + 1), on_connected=_cloud_now.set)
    if op == "setpw":
        return signin_first.set_password(DIR, s("password", signin_first.PW_MAX + 1))
    if op == "pwlater":
        signin_first.password_later(DIR)
        return None
    if op == "back":
        signin_first.back(DIR)
        return None
    if op == "start":
        return signin_first.start(DIR, s("email", signin_first.EMAIL_MAX), on_connected=_cloud_now.set)
    if op == "open":
        return signin_first.reopen(DIR)
    if op == "forgot":
        return signin_first.forgot(DIR)
    if op == "later":
        signin_first.later(DIR)
        return None
    return "bad request"


CLOUD_CALLS = {  # the bell and the administrator's panel on the Mac's page, through this Mac's cloud token
    "inbox": lambda b: cloud.inbox(DIR),
    "read": lambda b: cloud.read(DIR, b.get("id") if b.get("id") is not None else None),
    "users": lambda b: cloud.admin_users(DIR),
    "user": lambda b: cloud.admin_user(DIR, str(b.get("id") or "")),
    "act": lambda b: cloud.admin_act(DIR, b),
    "styles": lambda b: cloud.admin_styles(DIR),
    "joins": lambda b: cloud.admin_requests(DIR),  # the panel: friends asking to join, and Approve / Decline
    "join": lambda b: cloud.admin_request(DIR, str(b.get("id") or ""), str(b.get("op") or "")),
    "phone": lambda b: cloud.phone_code(DIR),  # Sign in your phone: a code shown on the page, never logged
    "password": lambda b: cloud.set_password(DIR, str(b.get("password") or "")[:200], str(b.get("current") or "")[:200]),  # Options > Cloud: never logged
    "reset": lambda b: cloud.admin_reset(DIR, str(b.get("id") or ""), ask=b.get("ask") is True),  # the panel: a one-time link to set a new one
}


def cloud_call(body):
    """POST /api/cloud/call {call, ...}: (status, the cloud's answer). The cloud itself says who may (the panel: its
    administrator only, 403 for anyone else)."""
    f = CLOUD_CALLS.get(body.get("call")) if isinstance(body, dict) else None
    if not f:
        return 400, {"error": "bad request"}
    if not cloud.token(DIR):
        return 401, {"error": "Connect this Mac to the cloud first."}
    try:
        return 200, f(body)
    except (TypeError, ValueError):
        return 400, {"error": "bad request"}
    except cloud.CloudError as e:
        return (e.status or 503), {"error": str(e)}


def picked_up(got):
    """Songs just taken from Downloads (marked new on the page by freedl.record): logged, and copied to the USB if
    it's plugged in."""
    with open(os.path.join(DIR, "free.log"), "a") as f:
        f.writelines(f"{time.strftime('%F %R')}  from Downloads: {os.path.basename(g[2])}\n" for g in got)
    subprocess.Popen(low([os.path.join(DIR, "usb.sh")]), start_new_session=True,  # a page restart never stops it
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
