"""One song sockseek can't hold the results of ("Out of memory.") never costs another song its search (soulseek.sh,
soulseek.py). Run with

    python3 -m unittest test_search_crash

The real soulseek.sh and soulseek.py run in a temp folder, with a stand-in for sockseek that searches nothing: it
writes the lines sockseek writes and stops the way it does. Soulseek is never asked, the Keychain never read."""
import contextlib, csv, io, json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

import searchname, soulseek

HERE = os.path.dirname(os.path.abspath(__file__))

# What sockseek does with a row (its own help): the artist and title together; with --artist-maybe-wrong the title
# without the artist too; with --desperate the artist and the title each alone. It stops at the first search of
# "crash" (whole searches, "Artist Title" or a word alone), after the line that says which song it is on, or while it
# downloads one of "full" (the disk is). Like the real one it counts only its own searches: at most 34 a window.
SOCKSEEK = r'''#!%s
import csv, json, os, signal, sys, time
B = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(B, "plan.json")))
args = sys.argv[1:]
with open(args[0], newline="") as f:
    rows = [(r["Artist"], r["Title"]) for r in csv.DictReader(f)]
win = float(args[args.index("--searches-renew-time") + 1])
run = {"args": args, "at": time.time(), "given": rows, "labels": [], "searches": [], "times": []}
def note():
    with open(os.path.join(B, "runs.jsonl"), "a") as f:
        f.write(json.dumps(run) + "\n")
signal.signal(signal.SIGTERM, lambda *a: (note(), os._exit(143)))
print("[002] Job List: running: soulseek", flush=True)
for i, (a, t) in enumerate(rows, 3):
    label = f"{a} - {t}" if a else t
    print(f"[{i:03}] SongJob: searching: {label}", flush=True)
    run["labels"].append(label)
    asks = [f"{a} {t}".strip()]
    if a and "--artist-maybe-wrong" in args:
        asks.append(t)
    if a and "--desperate" in args:
        asks += [a, t]
    for ask in asks:
        while len(run["times"]) >= 34 and time.time() - run["times"][-34] < win:
            time.sleep(0.01)
        run["times"].append(time.time())
        run["searches"].append(ask)
        time.sleep(plan.get("slow", 0))
        if ask in plan["crash"]:
            note()
            print("Out of memory.", flush=True)
            sys.exit(134)
    if label in plan.get("full", []):
        note()
        print(f"[{i:03}] SongJob: downloading: {label}: someone\\Music\\song.flac", flush=True)
        print("Unhandled exception. System.IO.IOException: No space left on device", flush=True)
        sys.exit(134)
    if label in plan.get("busy", []):
        print(f"[{i:03}] SongJob: failed [All downloads failed]: {label}", flush=True)
    else:
        print(f"[{i:03}] SongJob: failed [No search results]: {label}", flush=True)
note()
print("[002] Job List: failed [Child jobs failed]: soulseek", flush=True)
''' % sys.executable
SECURITY = '#!/bin/sh\ncase "$*" in *-w*) echo pass ;; *) echo \'    "acct"<blob>="someone"\' ;; esac\n'
REAL = "import os, runpy, sys\nsys.path.insert(0, %r)\nrunpy.run_path(os.path.join(%r, 'soulseek.py'), run_name='__main__')\n" % (HERE, HERE)
DAY = 86400


def link(name):
    return "https://soundcloud.com/x/" + "-".join(name.lower().split())


def spotify(name):
    return "https://open.spotify.com/track/" + re.sub(r"\W", "", name)


class Sync(unittest.TestCase):
    def setUp(self):
        self.d = d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.bin, self.music = os.path.join(d, "bin"), os.path.join(d, "music")
        os.makedirs(self.bin)
        os.makedirs(self.music)
        for f in ("soulseek.sh", "slskshare.py"):
            shutil.copy(os.path.join(HERE, f), d)
        self.put("soulseek.py", REAL)
        self.put("safety.py", "")
        for name, text in (("sockseek", SOCKSEEK), ("security", SECURITY)):
            self.put(os.path.join("bin", name), text)
            os.chmod(os.path.join(self.bin, name), 0o755)

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def read(self, name):
        try:
            with open(os.path.join(self.d, name)) as f:
                return f.read()
        except OSError:
            return ""

    def wanted(self, *names):
        self.put("to-buy.tsv", "".join(f"{n}\t{link(n)}\t\t200\n" for n in names))

    def liked(self, *names, also=()):
        """Liked Songs, after everything else on the list, the way liked.py adds them. also: songs of the list that
        are Liked too. A name's link is its Spotify page."""
        with open(os.path.join(self.d, "to-buy.tsv"), "a") as f:
            f.writelines(f"{n}\t{spotify(n)}\t\t200\n" for n in names)
        self.put("liked.json", json.dumps({"ids": [spotify(n).rsplit("/", 1)[-1] for n in (*names, *also)]}))

    def marked(self, *names, ago=2 * DAY):
        """Songs sockseek ran out of memory on that long ago, not looked for since: each is looked for now."""
        when = int(time.time() - ago)
        self.put("soulseek-missed.tsv", soulseek.SEARCH + "".join(
            f"{link(n)}\t{n}\t0\t{when + i}\t{when + i}\n" for i, n in enumerate(names)))

    def sync(self, crash=(), fast=False, env=None, **plan):
        """One sync's Soulseek step. Returns its sockseek runs, in order."""
        while int(time.time()) <= getattr(self, "ended", 0):  # (times are whole seconds: never two syncs in one)
            time.sleep(0.05)
        self.put("bin/plan.json", json.dumps({"crash": list(crash), **plan}))
        self.put("bin/runs.jsonl", "")
        self.put("soulseek.log", "")
        full = {**os.environ, "SLSK": self.music, "SOCKSEEK": os.path.join(self.bin, "sockseek"), "SLSK_WINDOW": "1",
                "PATH": self.bin + ":" + os.environ["PATH"], "SLSK_FAST": "True" if fast else "False"}
        full.pop("SLSK_ONLY", None)
        full.update(env or {})
        subprocess.run(["zsh", os.path.join(self.d, "soulseek.sh")], env=full, capture_output=True, timeout=90)
        self.ended = int(time.time())
        self.log = self.read("soulseek.log")
        return [json.loads(l) for l in self.read("bin/runs.jsonl").splitlines()]

    def passes(self, runs):
        """The names searched in the lossless pass and in the 320 MP3 one, in order."""
        return [[l for r in runs if ("--min-bitrate" in r["args"]) is mp3 for l in r["labels"]] for mp3 in (False, True)]

    def missed(self):
        return {k: v[1] for k, v in soulseek.load_missed(self.d).items()}


class OneSongTooMany(Sync):
    CRASH = "LEVELTRONICS - Big Girlfriend"
    OTHERS = ["Ann - First Song", "Ben - Later Song", "Cat - Last Song"]

    def setUp(self):
        super().setUp()
        self.wanted(self.OTHERS[0], self.CRASH, *self.OTHERS[1:])

    def test_the_pass_goes_on_with_the_songs_after_it(self):
        runs = self.sync(["LEVELTRONICS Big Girlfriend"])
        lossless, mp3 = self.passes(runs)
        self.assertEqual(lossless, [self.OTHERS[0], self.CRASH, *self.OTHERS[1:]])  # each once, none again
        self.assertEqual(mp3, self.OTHERS)  # (left out for the rest of the run)
        self.assertIn("--desperate", runs[1]["args"])  # the others keep their looser searches

    def test_a_run_that_got_past_it_is_no_problem_and_the_others_are_counted(self):
        self.sync(["LEVELTRONICS Big Girlfriend"])
        self.assertNotIn("PROBLEM", self.log)
        self.assertNotIn("FAILED", self.log)
        self.assertIn("lossless pass: got 0 of 4", self.log)
        self.assertIn("320 MP3 pass: got 0 of 3", self.log)
        # nobody had the others (both passes looked); the one it stopped on was never answered: not "nobody has it"
        self.assertEqual({k: n for k, n in self.missed().items() if n}, {link(n): 1 for n in self.OTHERS})

    def test_the_next_sync_searches_it_only_with_its_artist(self):
        self.sync(["Big Girlfriend"])  # (the title alone is what it can't hold)
        self.wanted(self.CRASH, "Dan - New Song", "Eve - Newer Song")
        runs = self.sync(["Big Girlfriend"])
        for names in self.passes(runs):
            self.assertEqual(names, [self.CRASH, "Dan - New Song", "Eve - Newer Song"])  # (its turn: Turn below)
        self.assertNotIn("Big Girlfriend", [s for r in runs for s in r["searches"]])
        self.assertNotIn("PROBLEM", self.log)
        self.assertEqual(self.missed()[link(self.CRASH)], 1)  # searched by both passes now: nobody had it
        # and it stays so on later syncs: its wait over, still never the title alone
        with mock.patch.object(soulseek.time, "time", return_value=time.time() + 2 * DAY):
            self.assertTrue(soulseek.due(soulseek.load_missed(self.d)[link(self.CRASH)], self.CRASH, soulseek.time.time()))
            soulseek.prepare(self.d, self.music)
            self.put("soulseek-pass.log", "")
            parts = {}
            for how in ("turn", "loose", "short", "late"):
                soulseek.part(self.d, how, os.path.join(self.d, "part.csv"))
                with open(os.path.join(self.d, "part.csv"), newline="") as f:
                    parts[how] = [soulseek.query(r["Artist"], r["Title"]) for r in csv.DictReader(f)]
        self.assertEqual(parts, {"turn": [self.CRASH], "loose": ["Dan - New Song", "Eve - Newer Song"],
                                 "short": [], "late": []})

    def test_crashing_even_then_it_waits_like_a_song_nobody_had(self):
        crash = ["LEVELTRONICS Big Girlfriend"]
        self.sync(crash)
        self.assertEqual(self.missed()[link(self.CRASH)], 0)  # looked for next sync
        self.sync(crash)
        self.assertEqual(self.missed()[link(self.CRASH)], 1)
        self.assertNotIn("PROBLEM", self.log)
        entry = soulseek.load_missed(self.d)[link(self.CRASH)]
        self.assertAlmostEqual(soulseek.next_look(entry) - time.time(), DAY - soulseek.SLACK, delta=60)
        self.assertEqual(self.sync(crash), [])  # (it waits: a third sync has nothing to look for)
        self.assertIn("nothing new to look for", self.log)

    def test_there_but_not_downloaded_it_is_still_remembered(self):
        self.sync(["Big Girlfriend"])
        self.sync(["Big Girlfriend"], busy=[self.CRASH])
        self.assertEqual(self.missed()[link(self.CRASH)], 0)  # searched every sync, as any song that is there
        runs = self.sync(["Big Girlfriend"])
        self.assertEqual(self.passes(runs), [[self.CRASH]] * 2)
        self.assertNotIn("Big Girlfriend", [s for r in runs for s in r["searches"]])

    def test_a_new_name_gets_a_fresh_look(self):
        self.sync(["Big Girlfriend"])
        runs = self.sync(["Big Girlfriend"], busy=[self.CRASH])
        self.assertIn(self.CRASH, [x for r in runs for x in r["labels"]])
        for r in runs:
            self.assertEqual("--desperate" in r["args"], self.CRASH not in r["labels"])
        searchname.save(self.d, link(self.CRASH), "LEVELTRONICS", "Another Girlfriend")
        runs = self.sync()
        self.assertIn("--desperate", next(r for r in runs if "LEVELTRONICS - Another Girlfriend" in r["labels"])["args"])


class Several(Sync):
    def test_more_than_one_is_got_past(self):
        songs = [f"Artist{i} - Song Number {i}" for i in range(8)]
        self.wanted(*songs)
        runs = self.sync([f"Artist{i} Song Number {i}" for i in (1, 2, 5)], fast=True)
        self.assertEqual(self.passes(runs)[1], songs)
        self.assertNotIn("PROBLEM", self.log)

    def test_only_so_many_then_it_says_so(self):
        songs = [f"Artist{i} - Song Number {i}" for i in range(9)]
        self.wanted(*songs)
        runs = self.sync([s.replace(" - ", " ") for s in songs], fast=True)
        self.assertEqual(len(runs), 5)
        self.assertIn("Soulseek PROBLEM", self.log)
        self.assertEqual(len(self.missed()), 5)  # each remembered: the next sync gives one its turn, then the others go
        self.assertEqual(self.passes(self.sync(fast=True))[1], songs[:1] + songs[5:] + songs[1:5])

    def test_never_faster_than_soulseeks_limit(self):
        """Each run counts only its own searches, so the next waits until the last one's are a window old."""
        self.wanted("Ann - First Song", "Ben - Later Song", "Cat - Word")
        runs = self.sync(["Ann First Song"], fast=True, env={"SLSK_WINDOW": "3"})
        self.assertEqual(len(runs), 3)
        for r in runs:
            self.assertIn("--searches-per-time 34 --searches-renew-time 3 --concurrent-searches 2 --concurrent-jobs 1",
                          " ".join(r["args"]))
        for a, b in zip(runs, runs[1:]):
            self.assertGreaterEqual(b["at"] - a["at"], 3)

    def test_never_more_than_34_searches_in_any_window(self):
        """Counted search by search over both passes of two syncs, with a stop in the middle of a full window each
        time: whole seconds are no excuse to start the next run early (220 seconds means 220, not 219.1)."""
        win = 2
        self.wanted("Zed - Marked Song", *[f"Ar{i} - Song Number {i}" for i in range(12)],
                    *[f"Ar{i} - Word{i}" for i in range(40)])
        self.marked("Zed - Marked Song")
        env = {"SLSK_WINDOW": str(win)}
        runs = self.sync(["Song Number 9", "Ar36 Word36"], env=env)
        self.marked("Zed - Marked Song")  # (every other song is searched again too)
        runs += self.sync(["Song Number 5", "Ar2 Word2"], fast=True, env=env)
        self.assertGreaterEqual(len(runs), 12)  # (stops, passes and a second sync)
        times = sorted(t for r in runs for t in r["times"])
        self.assertGreater(len(times), 150)
        most = max(sum(1 for t in times[i:i + 60] if t < a + win) for i, a in enumerate(times))
        if os.environ.get("SHOW"):
            print(f"\nflood: {len(runs)} runs, {len(times)} searches, at most {most} in {win} s")
        self.assertLessEqual(most, 34)

    def test_it_never_goes_on_past_the_passs_time(self):
        """The wait before the next run would end after the pass's time: what's left is the next sync's."""
        self.wanted("Ann - First Song", "Ben - Later Song")
        began = time.time()
        runs = self.sync(["Ann First Song"], fast=True, env={"SLSK_HOURS": "0.003", "SLSK_WINDOW": "20"})
        self.assertLess(time.time() - began, 20)  # (nor waits for nothing)
        self.assertEqual(len(runs), 1)
        self.assertIn("stopped at its time limit", self.log)
        self.assertNotIn("PROBLEM", self.log)
        self.assertNotIn(link("Ben - Later Song"), self.missed())

    def test_a_list_that_cannot_be_made_is_said(self):
        self.wanted("Ann - First Song")
        self.put("soulseek.py", "import sys\nif sys.argv[1] == 'part':\n    raise SystemExit('no room on the disk')\n" + REAL)
        self.assertEqual(self.sync(fast=True), [])
        self.assertIn("320 MP3 pass: FAILED, see soulseek-run.log", self.log)
        self.assertIn("no room on the disk", self.read("soulseek-run.log"))
        self.assertEqual(self.missed(), {})


class Blame(Sync):
    """Only a song sockseek ran out of memory on while searching it is remembered as one, and not for good."""
    SONGS = [f"Artist{i} - Song Number {i}" for i in range(8)]

    def test_a_full_disk_is_no_songs_fault(self):
        self.wanted(*self.SONGS)
        runs = self.sync(fast=True, full=self.SONGS)
        self.assertEqual(len(runs), 5)  # (still only so many stops a pass)
        self.assertIn("No space left on device", self.log)
        self.assertEqual(soulseek.crashes(self.d), {})
        self.assertEqual(self.missed(), {})
        runs = self.sync(fast=True)  # the disk has room again: every song as before, in the list's order
        self.assertEqual([r["labels"] for r in runs], [self.SONGS])
        self.assertIn("--desperate", runs[0]["args"])

    def test_the_pass_goes_on_after_it(self):
        self.wanted(*self.SONGS)
        runs = self.sync(fast=True, full=self.SONGS[2:3])
        self.assertEqual(self.passes(runs)[1], self.SONGS)  # each once, none again
        self.assertNotIn("PROBLEM", self.log)
        self.assertNotIn(link(self.SONGS[2]), self.missed())  # (never answered: looked for next sync)
        self.assertEqual(set(self.missed().values()), {1})

    def test_a_mark_ends(self):
        """What a search brings back changes: after MARK_DAYS the looser searches are tried again."""
        self.wanted(self.SONGS[0])
        for ago, loose in ((soulseek.MARK_DAYS - 1, False), (soulseek.MARK_DAYS + 1, True)):
            self.marked(self.SONGS[0], ago=ago * DAY)
            runs = self.sync(fast=True)
            self.assertEqual([("--desperate" in r["args"], r["labels"]) for r in runs], [(loose, self.SONGS[:1])])
        self.assertEqual(soulseek.crashes(self.d), {})
        self.assertEqual(self.missed(), {link(self.SONGS[0]): 1})


class Turn(Sync):
    """Which songs a pass gets to: the playlist's before the Liked ones, as the list has them, whatever their titles;
    a song sockseek once stopped on has its turn, and never stops the others by it."""
    LIMIT = {"SLSK_HOURS": "0.0025"}  # 6 seconds for the lossless pass, 3 for the other

    def test_playlist_songs_go_before_liked_ones_whatever_their_titles(self):
        mine = ["Ann - First Song", "Ben - Word", "Cat - Last Song"]
        both, own = "Dan - Both", "Eve - Own"  # one-word titles that are Liked too: on the playlist, on a list of yours
        self.wanted(*mine)
        with open(os.path.join(self.d, "to-buy.tsv"), "a") as f:
            f.writelines(f"{n}\t{spotify(n)}\t\t200\n" for n in (both, own))
        self.put(".download-tracks.json", json.dumps({"url": "x", "tracks": [{"name": both, "link": spotify(both)}]}))
        self.put("my-playlists.json", json.dumps({"lists": [
            {"id": "1", "name": "Mine", "items": [{"link": spotify(own), "artist": "Eve", "title": "Own"}]}]}))
        self.liked("Fay - Girlfriend", "Gus - Liked Song", "Hal - Toxic", also=(both, own))
        runs = self.sync(["Girlfriend", "Word", "Both", "Own", "Toxic"])
        for names in self.passes(runs):
            self.assertEqual(sorted(names[:5]), sorted([*mine, both, own]))
            self.assertEqual(sorted(names[5:]), ["Fay - Girlfriend", "Gus - Liked Song", "Hal - Toxic"])
        self.assertNotIn("crashed", self.log)
        self.assertNotIn("stopped on", self.log)

    def test_a_list_that_cant_be_read_stops_nothing(self):
        both = "Dan - Both Songs"
        self.liked("Fay - Liked Song", both)
        tracks = [None, {"name": "No link"}, {"name": both, "link": spotify(both)}]
        self.put(".download-tracks.json", json.dumps({"url": "x", "tracks": tracks}))
        self.assertEqual(soulseek.liked_only(self.d), {spotify("Fay - Liked Song")})
        for f in (".download-tracks.json", "my-playlists.json", "liked.json"):
            self.put(f, "{half a fi")
            soulseek.liked_only(self.d)
        self.assertEqual(soulseek.liked_only(self.d), set())
        self.assertEqual(self.passes(self.sync(fast=True))[1], ["Fay - Liked Song", both])

    def test_only_liked_songs_wait_when_the_time_is_short(self):
        mine = [f"Mine{i} - Two Words{i}" for i in range(6)]
        self.wanted(*mine)
        self.liked(*[f"Liked{i} - Word{i}" for i in range(150)])
        runs = self.sync(env=self.LIMIT, slow=0.1)
        self.assertIn("stopped at its time limit", self.log)
        self.assertLessEqual(set(mine), {n for r in runs for n in r["labels"]})

    def test_a_marked_song_has_its_turn_though_every_pass_runs_out_of_time(self):
        song = "Zed - Playlist Song"
        self.wanted(*[f"Artist{i} - Song Number {i}" for i in range(30)], song)
        self.marked(song)
        runs = self.sync(env=self.LIMIT, slow=0.1)
        self.assertIn("stopped at its time limit", self.log)
        self.assertEqual(runs[0]["labels"], [song])
        self.assertNotIn("--desperate", runs[0]["args"])

    def test_one_at_a_time_the_longest_waiting_first(self):
        """Nine of them, each stopping sockseek again: all others are still searched, with one stop before them."""
        bad, good = [f"Bad{i} - Big Song {i}" for i in range(9)], [f"Good{i} - Song Number {i}" for i in range(3)]
        self.wanted(*bad[::-1], *good)
        self.marked(*bad)
        runs = self.sync([n.replace(" - ", " ") for n in bad])
        lossless, mp3 = self.passes(runs)
        self.assertEqual(lossless[:4], [bad[0], *good])
        self.assertEqual(mp3[1:4], good)
        self.assertNotIn(mp3[0], lossless)  # (one that didn't stop this sync already)

    def test_a_liked_one_has_its_turn_before_the_other_liked_songs(self):
        song = "Zed - Liked Song"
        self.wanted("Ann - First Song", "Ben - Word")
        self.liked("Fay - Girlfriend", "Gus - More Songs", song)
        when = int(time.time()) - 2 * DAY
        self.put("soulseek-missed.tsv", soulseek.SEARCH + f"{spotify(song)}\t{song}\t0\t{when}\t{when}\n")
        for names in self.passes(self.sync()):
            self.assertEqual(names, ["Ann - First Song", "Ben - Word", song, "Fay - Girlfriend", "Gus - More Songs"])


class OneWord(Sync):
    def test_a_title_in_a_script_without_spaces_keeps_its_looser_searches(self):
        for title in ("紅蓮華", "夜に駆ける", "사랑", "Группа"):
            self.assertFalse(soulseek.one_word(title), title)
        for title in ("Girlfriend", "K-POP", "Déjà", "RÜFÜS", "Toxic !", "99", "...", "", None):
            self.assertTrue(soulseek.one_word(title), title)
        self.wanted("LiSA - 紅蓮華", "Ann - Word")
        for r in self.sync():
            self.assertEqual("--desperate" in r["args"], r["labels"] == ["LiSA - 紅蓮華"])

    def test_a_one_word_title_is_never_searched_alone(self):
        self.wanted("LEVELTRONICS - Girlfriend", "Ann - First Song", "Ben - Toxic (Levity Remix)")
        soulseek_now = time.time() - 3 * DAY
        self.put("soulseek-missed.tsv", soulseek.SEARCH + "".join(
            f"{link(n)}\t{n}\t1\t{int(soulseek_now)}\n" for n in ("LEVELTRONICS - Girlfriend", "Ben - Toxic (Levity Remix)")))
        runs = self.sync(["Girlfriend", "Toxic"])
        asked = [s for r in runs for s in r["searches"]]
        self.assertNotIn("Girlfriend", asked)
        self.assertNotIn("Toxic", asked)
        for names in self.passes(runs):
            self.assertEqual(sorted(names), sorted(["LEVELTRONICS - Girlfriend", "Ann - First Song",
                                                    "Ben - Toxic (Levity Remix)", "Levity - Toxic"]))
        self.assertIn("First Song", asked)  # (a title of more words keeps every looser search)
        self.assertNotIn("sockseek crashed", self.log)

    def test_searched_by_a_name_you_gave_it(self):
        """"Search with a different name": every spelling with its artist, none the word alone, waiting in line longer."""
        song = "Label - LEVELTRONICS - Girlfriend"
        self.wanted(song, "Ann - First Song")
        searchname.save(self.d, link(song), "LEVELTRONICS & Friend", "Girlfriend")
        searchname.ask(self.d, link(song))
        self.assertTrue(searchname.take(self.d))
        runs = self.sync(["Girlfriend"], env={"SLSK_ONLY": os.path.join(self.d, searchname.RUNNING)})
        self.assertEqual(len(runs), 2)  # one a pass
        for r in runs:
            self.assertIn("--max-stale-time 300000", " ".join(r["args"]))
            self.assertIn("LEVELTRONICS & Friend - Girlfriend", r["labels"])
            self.assertIn("LEVELTRONICS - Girlfriend", r["labels"])
            self.assertIn("Girlfriend - LEVELTRONICS & Friend", r["labels"])
            self.assertNotIn("Girlfriend", r["searches"])
            self.assertNotIn("Ann - First Song", r["labels"])
        self.assertNotIn("crashed", self.log)


class Said(unittest.TestCase):
    """What the page says of a song the search stopped on, and what counts as "nobody has it"."""
    SONG = "LEVELTRONICS - Big Girlfriend"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.link = link(self.SONG)
        self.put("to-buy.tsv", f"{self.SONG}\t{self.link}\t\t200\n")
        self.put(soulseek.SEARCHED, f"{self.link}\tLEVELTRONICS\tBig Girlfriend\t1\n")
        self.put("soulseek.csv", "Artist,Title,Length\nLEVELTRONICS,Big Girlfriend,200\n")

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def crash(self, how, said="Out of memory.\n", start=0):
        for log in ("soulseek-pass.log", "soulseek-run.log"):
            self.put(log, f"[003] SongJob: searching: {self.SONG}\n" + said)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            name = soulseek.crashed(self.d, how, start)
        self.said = out.getvalue()
        return name

    def test_only_running_out_of_memory_while_searching_marks_a_song(self):
        """Any other stop on it is said, and the pass goes on (it has a name): the song itself stays as it was."""
        down = f"[003] SongJob: downloading: {self.SONG}: someone\\song.flac\n"
        for said in ("Unhandled exception. System.IO.IOException: No space left on device\n", "", down,
                     down + "Out of memory.\n", "Unhandled exception. System.Net.Sockets.SocketException (32)\n"):
            self.assertEqual(self.crash("loose", said), self.SONG, said)
            self.assertEqual(soulseek.load_missed(self.d), {}, said)
            self.assertIn(self.SONG, self.said)
        self.assertEqual(self.crash("loose", "Unhandled exception. System.OutOfMemoryException: x\n   at y\n"), self.SONG)
        self.assertEqual(set(soulseek.crashes(self.d)), {self.link})

    def test_a_stop_as_a_run_starts_is_not_the_last_runs_songs_fault(self):
        first = f"[003] SongJob: searching: {self.SONG}\nUnhandled exception. No space left on device\n"
        self.assertIsNone(self.crash("loose", first.split("\n", 1)[1] + "Out of memory.\n", start=len(first)))
        self.assertEqual(soulseek.load_missed(self.d), {})

    def test_a_song_it_stopped_on_is_not_still_downloading(self):
        """The disk was full and the pass went on: the page never shows two songs going at once."""
        other = "Ann - First Song"
        self.put("to-buy.tsv", f"{self.SONG}\t{self.link}\t\t200\n{other}\t{link(other)}\t\t200\n")
        self.put(soulseek.SEARCHED, f"{self.link}\tLEVELTRONICS\tBig Girlfriend\t1\n{link(other)}\tAnn\tFirst Song\t1\n")
        self.put("soulseek.csv", "Artist,Title,Length\nLEVELTRONICS,Big Girlfriend,200\nAnn,First Song,200\n")
        self.put("soulseek-run.log", "")
        self.put("soulseek-pass.log", f"[003] SongJob: downloading: {self.SONG}: someone\\song.flac\n"
                                      f"Unhandled exception. No space left on device\n[003] SongJob: searching: {other}\n")
        now = soulseek.progress(self.d, True)
        self.assertEqual((now[self.link], now[link(other)]), (("queued", ""), ("searching", "")))

    def test_not_said_to_be_missing_from_soulseek(self):
        self.assertTrue(self.crash("loose"))
        for live in (True, False):  # (nor "searching" for the rest of the pass)
            self.assertEqual(soulseek.progress(self.d, live)[self.link],
                             ("missing", "Not found yet: its search stopped partway. Looks again next sync."))

    def test_stopped_even_with_its_artist_the_day_it_looks_again_is_said(self):
        old = int(time.time()) - DAY  # the sync before this one
        self.put("soulseek-missed.tsv", soulseek.SEARCH + f"{self.link}\t{self.SONG}\t0\t{old}\t{old}\n")
        self.assertTrue(self.crash("exact"))
        self.assertFalse(self.crash("exact"))  # (once a pass: never two days for one look)
        entry = soulseek.load_missed(self.d)[self.link]
        self.assertEqual(entry[1], 1)
        day = time.strftime("%b %-d", time.localtime(soulseek.next_look(entry)))
        self.assertEqual(soulseek.progress(self.d, False)[self.link],
                         ("missing", f"Not found yet: its search stopped partway. Looks again on {day}."))

    def test_the_row_of_a_search_by_name_says_when_it_looks_again(self):
        self.put(searchname.RUNNING, self.link + "\n")
        self.put(searchname.ASKED, json.dumps({self.link: [time.time() - 5, 0]}))
        with mock.patch.object(searchname, "_alive", return_value=True):
            self.assertEqual(searchname.status(self.d)[self.link]["state"], "searching")
            self.crash("loose")
            s = searchname.status(self.d)[self.link]
        self.assertEqual((s["state"], s["again"]), ("missing", "next sync"))
        searchname.ended(self.d)
        os.remove(os.path.join(self.d, searchname.RUNNING))
        s = searchname.status(self.d)[self.link]
        self.assertEqual((s["state"], s["again"]), ("missing", "next sync"))

    def test_a_crash_between_songs_blames_none(self):
        self.put("soulseek-pass.log", f"[003] SongJob: searching: {self.SONG}\n"
                                      f"[003] SongJob: failed [No search results]: {self.SONG}\nOut of memory.\n")
        self.assertFalse(soulseek.crashed(self.d, "loose"))
        self.assertEqual(soulseek.load_missed(self.d), {})

    def test_a_song_with_a_search_that_never_ran_is_not_counted(self):
        """The pass's time ran out between a song's two searches: nobody was asked under its own name."""
        self.put(soulseek.SEARCHED, f"{self.link}\tLEVELTRONICS\tBig Girlfriend\t1\n{self.link}\tLevity\tGirlfriend\t0\n")
        one = "[003] SongJob: failed [No search results]: Levity - Girlfriend\n"
        both = one + f"[004] SongJob: failed [No search results]: {self.SONG}\n"
        self.put("soulseek-lossless.log", one)
        self.put("soulseek-pass.log", both)
        self.put("soulseek-run.log", one + both)
        soulseek.missed(self.d, self.d, "soulseek-lossless.log", "soulseek-pass.log")
        self.assertEqual(soulseek.load_missed(self.d), {})
        self.put("soulseek-lossless.log", both)
        soulseek.missed(self.d, self.d, "soulseek-lossless.log", "soulseek-pass.log")
        self.assertEqual(soulseek.load_missed(self.d)[self.link][1], 1)


if __name__ == "__main__":
    unittest.main()
