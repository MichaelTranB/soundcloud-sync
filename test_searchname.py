"""Search with a different name (searchname.py): the name guessed for the form, the names tried, the name kept for
later passes, and what the song's row shows while its search runs (status)."""
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import searchname
import soulseek

HERE = os.path.dirname(os.path.abspath(__file__))
LINK = "https://soundcloud.com/budigod/kpop"
NAME = "budigod - Eric Reprid - KPOP"


def tsv(d, name, *rows):
    with open(os.path.join(d, name), "w") as f:
        f.writelines("\t".join(map(str, r)) + "\n" for r in rows)


class Guess(unittest.TestCase):
    def test_the_uploader_is_dropped_when_the_title_names_the_artist(self):
        self.assertEqual(searchname.guess(NAME), ("Eric Reprid", "KPOP"))
        self.assertEqual(searchname.uploader(NAME), "budigod")

    def test_artist_dash_title(self):
        self.assertEqual(searchname.guess("Eric Reprid - KPOP"), ("Eric Reprid", "KPOP"))
        self.assertEqual(searchname.guess("Some Label – Eric Reprid – KPOP [FREE DL]"), ("Eric Reprid", "KPOP"))
        self.assertEqual(searchname.guess("KPOP"), ("", "KPOP"))
        self.assertEqual(searchname.uploader("KPOP"), "")


class Ways(unittest.TestCase):
    def test_every_kind_of_name_best_first(self):
        w = searchname.ways("Eric Reprid & Jo x Amy feat. Dee", "K-POP (feat. Dee)", "budigod", "185")
        self.assertEqual(w[0], ("Eric Reprid & Jo x Amy feat. Dee", "K-POP (feat. Dee)"))  # artist + title
        self.assertEqual(w[1], ("K-POP (feat. Dee)", "Eric Reprid & Jo x Amy feat. Dee"))  # title + artist
        self.assertEqual(w[2], ("", "K-POP (feat. Dee)"))  # the title alone: its length is known
        self.assertLessEqual(len(w), searchname.MAX)

    def test_spellings_splits_plain_and_uploader(self):
        w = searchname.ways("Eric Reprid & Jo", "KPOP", "budigod", "185")
        for x in [("Eric Reprid & Jo", "K-POP"), ("Eric Reprid & Jo", "K Pop"), ("Eric Reprid", "KPOP"), ("Jo", "KPOP"),
                  ("budigod", "KPOP")]:
            self.assertIn(x, w)
        self.assertIn(("Beyonce", "Deja Vu"), searchname.ways("Beyoncé", "Déjà Vu!"))
        self.assertIn(("A", "K POP"), searchname.ways("A", "K-POP"))
        self.assertIn(("A", "KPOP"), searchname.ways("A", "K-POP"))
        self.assertIn(("A", "KPop"), searchname.ways("A", "K Pop"))
        self.assertIn(("A", "Song"), searchname.ways("A", "Song (feat. B)", "", "200"))

    def test_the_title_alone_only_with_a_length(self):
        self.assertNotIn(("", "KPOP"), searchname.ways("Eric Reprid", "KPOP", "budigod", ""))

    def test_looser_names_only_with_a_length(self):
        """Without the song's length there is nothing to catch another song a looser search brings: only the name
        and the ways it is written."""
        w = searchname.ways("Eric Reprid & Jo", "KPOP (feat. Dee)", "budigod", "")
        self.assertEqual(w, [("Eric Reprid & Jo", "KPOP (feat. Dee)"), ("KPOP (feat. Dee)", "Eric Reprid & Jo"),
                             ("Eric Reprid & Jo", "KPOP feat Dee"), ("Eric Reprid & Jo", "K-POP (feat. Dee)"),
                             ("Eric Reprid & Jo", "K Pop (feat. Dee)")])
        for loose in (("", "KPOP (feat. Dee)"), ("Eric Reprid", "KPOP (feat. Dee)"), ("Jo", "KPOP (feat. Dee)"),
                      ("Eric Reprid & Jo", "KPOP"), ("budigod", "KPOP (feat. Dee)")):
            self.assertNotIn(loose, w)
            self.assertIn(loose, searchname.ways("Eric Reprid & Jo", "KPOP (feat. Dee)", "budigod", "185"))
        w = searchname.ways("Eric Reprid", "KPOP", "Eric Reprid", "185")
        self.assertEqual(len({(a.lower(), t.lower()) for a, t in w}), len(w))  # never the same name twice
        self.assertEqual(sum(a == "Eric Reprid" and t == "KPOP" for a, t in w), 1)


class Kept(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.slsk = os.path.join(self.d, "music")
        os.mkdir(self.slsk)
        tsv(self.d, "to-buy.tsv", [NAME, LINK, "", "185"])

    def rows(self):
        with open(os.path.join(self.d, "soulseek.csv"), newline="") as f:
            return [(r["Artist"], r["Title"]) for r in csv.DictReader(f)]

    def test_a_saved_name_is_used_by_every_later_pass(self):
        self.assertEqual(searchname.save(self.d, LINK, "Eric\tReprid", " "), "Type the song's name.")
        self.assertIsNone(searchname.save(self.d, LINK, "Eric Reprid", "K-POP"))
        self.assertEqual([r[2:4] for r in soulseek.to_get(self.d)], [("Eric Reprid", "K-POP")])
        soulseek.prepare(self.d, self.slsk)  # a later sync: the saved name is the song's own search
        self.assertEqual(self.rows()[0], ("Eric Reprid", "K-POP"))
        # missed under it: the next sync searches it again by the same name first, then the other ways it can be written
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{LINK}\t{soulseek.query('Eric Reprid', 'K-POP')}\t1\t{int(time.time()) - 3 * 86400}\n")
        soulseek.prepare(self.d, self.slsk)
        self.assertEqual(self.rows()[0], ("Eric Reprid", "K-POP"))
        self.assertIn(("Eric Reprid", "KPOP"), self.rows())
        # and the to-get list and file names are untouched: only the search changed
        with open(os.path.join(self.d, "to-buy.tsv")) as f:
            self.assertIn(NAME, f.read())

    def test_search_now_searches_that_song_alone_every_way(self):
        tsv(self.d, "to-buy.tsv", [NAME, LINK, "", "185"], ["Other - Song", "https://soundcloud.com/o/s", "", "200"])
        searchname.save(self.d, LINK, "Eric Reprid", "KPOP")
        searchname.ask(self.d, LINK)
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, searchname.RUNNING))
        with mock.patch.dict(os.environ, {"SLSK_ONLY": os.path.join(self.d, searchname.RUNNING)}):
            soulseek.prepare(self.d, self.slsk)
        self.assertEqual(self.rows(), searchname.ways("Eric Reprid", "KPOP", "budigod", "185"))
        # every way is on record for the song (soulseek-also.tsv): what sockseek brings back counts for it
        self.assertEqual({(r[1], r[2]) for r in soulseek.alsos(self.d) if r[0] == LINK},
                         set(self.rows()[1:]))

    def test_found_by_another_way_it_is_kept_under_the_saved_name(self):
        searchname.save(self.d, LINK, "Eric Reprid", "KPOP")
        p = os.path.join(self.slsk, "KPOP - Eric Reprid.flac")  # found by title + artist: sockseek names it that way
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(self.slsk, ".index.sldl"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["filepath", "artist", "title", "state"])
            w.writerow([p, "KPOP", "Eric Reprid", "1"])
        tsv(self.d, soulseek.ALSO, [LINK, "KPOP", "Eric Reprid", int(time.time())])
        with mock.patch.object(soulseek, "judge", return_value=""), mock.patch.object(soulseek, "check_all"), \
                mock.patch.object(soulseek, "strays"), mock.patch.object(soulseek, "suspects", return_value={}), \
                mock.patch.object(soulseek, "inside", return_value=(185.0, "Eric Reprid", "KPOP")):
            soulseek.record(self.d, self.slsk)
        self.assertEqual([os.path.basename(g[2]) for g in soulseek.load_got(self.d)], ["Eric Reprid - KPOP.flac"])
        self.assertTrue(os.path.exists(os.path.join(self.slsk, "Eric Reprid - KPOP.flac")))

    def test_the_file_is_checked_against_the_name_you_typed(self):
        """The real judge (only the tags it reads, and the sound check, are stand-ins): the playlist calls the song
        something else entirely, so by the playlist's name the file would be another song; by the typed one it is
        the song."""
        link, odd = "https://soundcloud.com/budigod/thing", "budigod - korean pop thing"
        tsv(self.d, "to-buy.tsv", [odd, link, "", "185"])
        searchname.save(self.d, link, "Eric Reprid", "KPOP")
        p = os.path.join(self.slsk, "Eric Reprid - KPOP.mp3")
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(self.slsk, ".index.sldl"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["filepath", "artist", "title", "state"])
            w.writerow([p, "Eric Reprid", "KPOP", "1"])
        thrown = []
        import audio
        with mock.patch.object(soulseek, "inside", return_value=(185.0, "Eric Reprid", "KPOP")), \
                mock.patch.object(audio, "fake", return_value=""):
            self.assertTrue(soulseek.judge(p, odd, 185.0).startswith("inside it is another song"))  # (the playlist's)
            self.assertEqual(soulseek.judge(p, "Eric Reprid - KPOP", 185.0), "")
            with mock.patch.object(soulseek, "check_all"), mock.patch.object(soulseek, "strays"), \
                    mock.patch.object(soulseek, "suspects", return_value={}), \
                    mock.patch.object(soulseek, "throw_back", lambda *a, **k: thrown.append(a[4]) or True):
                soulseek.record(self.d, self.slsk)
        self.assertEqual(thrown, [])
        self.assertEqual([g[0] for g in soulseek.load_got(self.d)], [link])

    def test_renaming_never_overwrites_a_file(self):
        p = os.path.join(self.slsk, "KPOP - Eric Reprid.flac")
        with open(p, "w") as f:
            f.write("found")
        to = os.path.join(self.slsk, "Eric Reprid - KPOP.flac")
        with open(to, "w") as f:
            f.write("yours")
        self.assertEqual(searchname.name_file(p, "Eric Reprid", "KPOP"), p)
        with open(to) as f:
            self.assertEqual(f.read(), "yours")
        with open(p) as f:
            self.assertEqual(f.read(), "found")
        # (made just as the rename happens: the link that makes the new name fails, nothing is replaced)
        os.replace(to, to + ".x")
        real = os.link
        def late(a, b):
            with open(b, "w") as f:
                f.write("came just now")
            return real(a, b)
        with mock.patch.object(searchname.os, "link", late):
            self.assertEqual(searchname.name_file(p, "Eric Reprid", "KPOP"), p)
        with open(to) as f:
            self.assertEqual(f.read(), "came just now")
        self.assertTrue(os.path.exists(p))

    def test_kept_files_are_written_whole(self):
        searchname.save(self.d, LINK, "Eric Reprid", "KPOP")
        searchname.ask(self.d, LINK)
        self.assertEqual([n for n in os.listdir(self.d) if n.endswith(".tmp") or n.startswith(
            (soulseek.NAMES + ".", searchname.ASKED + "."))], [])
        with mock.patch.object(searchname.json, "dumps", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                searchname.ask(self.d, LINK)
        self.assertEqual(set(searchname._asked(self.d)), {LINK})  # the one before is still whole
        self.assertEqual([n for n in os.listdir(self.d) if n.startswith(searchname.ASKED + ".")], [])

    def test_a_file_found_another_way_takes_the_saved_name(self):
        p = os.path.join(self.slsk, "KPOP - Eric Reprid.flac")
        open(p, "w").close()
        to = searchname.name_file(p, "Eric Reprid", "KPOP")
        self.assertEqual(os.path.basename(to), "Eric Reprid - KPOP.flac")
        self.assertTrue(os.path.exists(to))
        q = os.path.join(self.slsk, "KPOP.flac")
        open(q, "w").close()
        self.assertEqual(searchname.name_file(q, "Eric Reprid", "KPOP"), q)  # that name's taken: left as it is


def index(slsk, *rows):
    """sockseek's index of what it got: (file, artist, title) each."""
    with open(os.path.join(slsk, ".index.sldl"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["filepath", "artist", "title", "state"])
        w.writerows([p, a, t, "1"] for p, a, t in rows)


def song(slsk, name):
    p = os.path.join(slsk, name)
    with open(p, "wb") as f:
        f.write(b"x" * 100)
    return p


class RightSong(unittest.TestCase):
    """What a search brings back is checked as the song it was searched for, by the name it was searched by."""
    ADELE, LIONEL = "https://soundcloud.com/adele/hello", "https://soundcloud.com/lionel/hello"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.slsk = os.path.join(self.d, "music")
        os.mkdir(self.slsk)
        self.thrown = []

    def record(self, tags, judge=True):
        """The run searched everything prepare() put on its list (soulseek.sh notes it), and is over."""
        try:
            with open(os.path.join(self.d, "soulseek.csv"), newline="") as f:
                rows = list(csv.reader(f))[1:]
            with open(os.path.join(self.d, soulseek.STARTED), "w", newline="") as f:
                csv.writer(f).writerows(rows)
            with open(os.path.join(self.d, "soulseek-pass.log"), "a") as f:  # (and sockseek came to each)
                f.writelines(f"[001] SongJob: searching: {soulseek.query(*r[:2])}\n" for r in rows)
        except FileNotFoundError:
            pass  # (no run in this test)
        stand = [mock.patch.object(soulseek, "check_all"), mock.patch.object(soulseek, "strays"),
                 mock.patch.object(soulseek, "suspects", return_value={}),
                 mock.patch.object(soulseek, "inside", return_value=(185.0, *tags)),
                 mock.patch.object(soulseek, "throw_back", lambda *a, **k: self.thrown.append(a[4]) or True)]
        if judge:
            stand.append(mock.patch.object(soulseek, "judge", return_value=""))
        for s in stand:
            s.start()
        try:
            soulseek.record(self.d, self.slsk)
        finally:
            for s in stand:
                s.stop()
        return {g[0]: os.path.basename(g[2]) for g in soulseek.load_got(self.d)}

    def test_the_same_word_written_joined_hyphenated_or_spaced_is_the_same_song(self):
        import audio
        p = song(self.slsk, "x.mp3")
        with mock.patch.object(audio, "fake", return_value=""):
            for name, tags in [("Eric Reprid - KPOP", ("Eric Reprid", "K-POP")), ("Eric Reprid - K-POP", ("Eric Reprid", "KPOP")),
                               ("Eric Reprid - KPOP", ("Eric Reprid", "K Pop")), ("DJ - Hip Hop Song", ("DJ", "HipHop Song")),
                               ("DJ - HipHop Song", ("DJ", "Hip-Hop Song"))]:
                with mock.patch.object(soulseek, "inside", return_value=(185.0, *tags)):
                    self.assertEqual(soulseek.judge(p, name, 185.0), "", (name, tags))
            # and another song is still another song
            with mock.patch.object(soulseek, "inside", return_value=(185.0, "Eric Reprid", "JPOP")):
                self.assertTrue(soulseek.judge(p, "Eric Reprid - KPOP", 185.0).startswith("inside it is another song"))

    def test_found_by_its_title_alone_the_artist_must_be_named_on_it(self):
        tsv(self.d, "to-buy.tsv", ["adele - Hello", self.ADELE, "", "185"])
        searchname.save(self.d, self.ADELE, "Adele", "Hello")
        tsv(self.d, soulseek.SEARCHED, [self.ADELE, "Adele", "Hello", 1], [self.ADELE, "", "Hello", 0])
        p = song(self.slsk, "Hello.flac")
        index(self.slsk, (p, "", "Hello"))
        self.assertEqual(self.record(("Someone Else", "Hello")), {})
        self.assertEqual(self.thrown, ["Adele isn't named on it"])
        p = song(self.slsk, "Hello.flac")
        self.assertEqual(self.record(("Adele", "Hello")), {self.ADELE: "Adele - Hello.flac"})

    def test_a_file_counts_only_for_the_song_its_run_searched_it_for(self):
        """Adele's Hello was searched by its title alone in an earlier sync; now Search now runs for Lionel Richie's
        Hello alone, by its title too. What it brings is Lionel's, never Adele's (first on the list)."""
        tsv(self.d, "to-buy.tsv", ["adele - Hello", self.ADELE, "", "185"], ["lionel - Hello", self.LIONEL, "", "185"])
        searchname.save(self.d, self.ADELE, "Adele", "Hello")
        searchname.save(self.d, self.LIONEL, "Lionel Richie", "Hello")
        tsv(self.d, soulseek.ALSO, [self.ADELE, "", "Hello", int(time.time())])
        searchname.ask(self.d, self.LIONEL)
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, searchname.RUNNING))
        with mock.patch.dict(os.environ, {"SLSK_ONLY": os.path.join(self.d, searchname.RUNNING)}):
            soulseek.prepare(self.d, self.slsk)
        self.assertIn(self.LIONEL, {r[0] for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)})
        self.assertNotIn(self.ADELE, {r[0] for r in soulseek.rows_of(self.d, soulseek.SEARCHED, 4)})
        p = song(self.slsk, "Hello.flac")
        index(self.slsk, (p, "", "Hello"))
        self.assertEqual(self.record(("Lionel Richie", "Hello")), {self.LIONEL: "Lionel Richie - Hello.flac"})
        self.assertEqual(self.thrown, [])

    def test_a_name_changed_while_its_search_runs_keeps_what_that_search_brings(self):
        tsv(self.d, "to-buy.tsv", [NAME, LINK, "", "185"])
        soulseek.prepare(self.d, self.slsk)  # searched as the playlist names it
        searchname.save(self.d, LINK, "Eric Reprid", "K-POP")  # renamed meanwhile, from the page
        p = song(self.slsk, "Eric Reprid - KPOP.flac")
        index(self.slsk, (p, "Eric Reprid", "KPOP"))
        self.assertEqual(self.record(("Eric Reprid", "KPOP")), {LINK: "Eric Reprid - KPOP.flac"})
        with open(os.path.join(self.d, "to-buy.tsv")) as f:
            self.assertNotIn(LINK, f.read())  # got: off the to-get list

    def test_later_checks_use_the_name_you_gave_it_too(self):
        """check_all (the look at every kept file) and sounds_wrong (what AcoustID heard), unmocked."""
        import audio
        link, odd = "https://soundcloud.com/budigod/thing", "budigod - korean pop thing"
        searchname.save(self.d, link, "Eric Reprid", "KPOP")
        p = song(self.slsk, "Eric Reprid - KPOP.mp3")
        tsv(self.d, "soulseek.tsv", [link, odd, p])
        with mock.patch.object(soulseek, "inside", return_value=(185.0, "Eric Reprid", "KPOP")), \
                mock.patch.object(audio, "fake", return_value=""):
            self.assertEqual(soulseek.check_all(self.d, self.slsk)[p][2], "")
        with open(os.path.join(self.d, "recognised.json"), "w") as f:
            json.dump({"x": {"path": os.path.realpath(p), "names": [["Eric Reprid", "K-POP"]], "score": 0.95}}, f)
        self.assertEqual(soulseek.sounds_wrong(self.d), {})

    def test_a_song_you_said_not_to_get_mid_search_is_not_kept_by_its_given_name(self):
        import ignore
        link, odd = "https://soundcloud.com/budigod/thing", "budigod - korean pop thing"
        tsv(self.d, "to-buy.tsv", [odd, link, "", "185"])
        searchname.save(self.d, link, "Eric Reprid", "KPOP")
        soulseek.prepare(self.d, self.slsk)
        ignore.add(self.d, link=link, name=odd)  # "Don't get this song", while it's searched
        p = song(self.slsk, "Eric Reprid - KPOP.mp3")
        self.assertEqual(soulseek.late_ignored(self.d, {("eric reprid", "kpop"): p}, []), [p])


class OneAtATime(unittest.TestCase):
    """The saved names and the Search now record are read, changed and written by one at a time (the page's
    requests, soulseek-now.sh's ended): never one change written over another made meanwhile."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        tsv(self.d, "to-buy.tsv", [NAME, LINK, "", "185"])

    def held(self):
        import fcntl
        with open(os.path.join(self.d, searchname.LOCK), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
            return False

    def test_names_and_asks_are_changed_one_at_a_time(self):
        seen = []
        real_names, real_asked = soulseek.load_names, searchname._asked
        with mock.patch.object(soulseek, "load_names", lambda d: seen.append(self.held()) or real_names(d)):
            searchname.save(self.d, LINK, "Eric Reprid", "KPOP")
        with mock.patch.object(searchname, "_asked", lambda d: seen.append(self.held()) or real_asked(d)):
            searchname.ask(self.d, LINK)
            os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, searchname.RUNNING))
            searchname.ended(self.d)
        self.assertEqual(seen, [True, True, True])


class Rows(unittest.TestCase):
    """The song's row on the page while its search runs and after."""
    def test_a_song_stays_on_its_tab_while_its_search_runs(self):
        import app
        for c in ("queued", "waiting", "searching"):
            # never looked for before: on Waiting, even while its search runs (never on Getting now), its pill on it
            self.assertEqual(app.custom_group({"state": c}, "searching", "", False), ("queued", ""))
            self.assertEqual(app.custom_group({"state": c}, "missing", "", False), ("queued", ""))
            # looked for before: on Not found meanwhile
            self.assertEqual(app.custom_group({"state": c}, "searching", "", True), ("missing", "Not found yet."))
        # its search over: on Not found, with why
        self.assertEqual(app.custom_group({"state": "missing"}, "missing", "", False), ("missing", "Not found yet."))
        self.assertEqual(app.custom_group({"state": "queued"}, "missing", "No match", False), ("missing", "No match"))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_rows_buttons_stay_beside_the_search_pill(self):
        """index.html's own missRow and waitRow, run in node: "Use this file" and "Not right?" stay with the pill."""
        page = open(os.path.join(HERE, "index.html"), encoding="utf-8").read()
        code = page[page.index("  const BY = { claude:"):page.index("  const byTurn = ")]
        js = r"""
function el(tag, props, ...kids) { return Object.assign({ tag, kids }, props || {}); }
const texts = n => !n ? [] : typeof n === 'string' ? [n] : [n.textContent || '', ...(n.kids || []).flatMap(texts)];
const buttons = n => !n || typeof n === 'string' ? [] : [...(n.tag === 'button' ? [texts(n).join('')] : []), ...(n.kids || []).flatMap(buttons)];
const nameEl = t => el('span', {}, t.name), shopLinks = () => [], getMenu = () => [], call = () => Promise.resolve();
const why = () => ['', 'Checked', '', 'claude'], searchPill = link => el('span', { className: 'why' }, 'Waiting to search…');
const s = { inboxFile: { L: 'x.mp3' }, soulseekReady: true };
""" + code + r"""
const t = { link: 'L', name: 'A - B', state: 'queued' };
console.log(JSON.stringify({ miss: buttons(missRow(t)), missText: texts(missRow(t)).join(''), wait: texts(waitRow(t)).join('') }));
"""
        r = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        got = json.loads(r.stdout)
        self.assertEqual(got["miss"], ["Not right?", "Use this file"])
        self.assertIn("Waiting to search…", got["missText"])
        self.assertIn("Waiting to search…", got["wait"])
        self.assertNotIn("Next up", got["wait"])


class Status(unittest.TestCase):
    """What the row shows after Search now, read by the page (/api/state "custom", /api/search-name)."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        tsv(self.d, "to-buy.tsv", [NAME, LINK, "", "185"])
        searchname.save(self.d, LINK, "Eric Reprid", "KPOP")
        searchname.ask(self.d, LINK)

    def run_now(self, searched=()):
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, searchname.RUNNING))
        with open(os.path.join(self.d, ".running"), "w") as f:
            f.write(str(os.getpid()))
        w = searchname.ways("Eric Reprid", "KPOP", "budigod", "185")
        with open(os.path.join(self.d, "soulseek.csv"), "w", newline="") as f:
            c = csv.writer(f)
            c.writerow(["Artist", "Title", "Length"])
            c.writerows([(a, t, 185) for a, t in w])
        tsv(self.d, soulseek.ALSO, *[(LINK, a, t, int(time.time())) for a, t in w[1:]])
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.writelines(f"[info] [jobs] [{i}] SongJob: searching: {soulseek.query(*w[i])}\n" for i in searched)
        return len(w)

    def test_queued(self):
        self.assertEqual(searchname.status(self.d), {LINK: {"state": "queued", "name": NAME}})

    def test_searching_n_of_m(self):
        m = self.run_now(searched=(0, 1, 2, 2))
        self.assertEqual(searchname.status(self.d)[LINK], {"state": "searching", "n": 3, "m": m, "mp3": False, "name": NAME})

    def test_waiting_for_the_soulseek_limit(self):
        self.run_now()
        with open(os.path.join(self.d, searchname.WAITING), "w") as f:
            f.write(str(int(time.time()) + 100))
        self.assertEqual(searchname.status(self.d)[LINK], {"state": "waiting", "name": NAME})

    def test_found(self):
        tsv(self.d, "soulseek.tsv", [LINK, NAME, "/x/Eric Reprid - KPOP.flac"])
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, "q.old"))
        self.assertEqual(searchname.status(self.d)[LINK], {"state": "found", "file": "Eric Reprid - KPOP.flac", "name": NAME})

    def test_not_found_tries_again(self):
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, "q.old"))
        now = time.time()
        with open(os.path.join(self.d, "soulseek-missed.tsv"), "w") as f:
            f.write(soulseek.SEARCH + f"{LINK}\t{soulseek.query('Eric Reprid', 'KPOP')}\t1\t{int(now)}\n")
        again = time.strftime("%b %-d", time.localtime(soulseek.next_look((None, 1, int(now)))))
        self.assertEqual(searchname.status(self.d, now)[LINK], {"state": "missing", "again": again, "name": NAME})
        os.replace(os.path.join(self.d, "soulseek-missed.tsv"), os.path.join(self.d, "m.old"))
        self.assertEqual(searchname.status(self.d, now)[LINK], {"state": "missing", "again": "next sync", "name": NAME})
        # an hour on, the row is back to how it always looks
        self.assertEqual(searchname.status(self.d, now + searchname.KEEP + 5), {})

    def test_after_three_wrong_files_it_says_when_it_really_tries_again(self):
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, "q.old"))
        now = time.time()
        tsv(self.d, soulseek.WRONG, *[(LINK, int(now) - 60 + i, 100 + i, "peer", "f.mp3", "check", "another song")
                                      for i in range(3)])
        again = time.strftime("%b %-d", time.localtime(int(now) - 58 + soulseek.STRIKE_DAYS * 86400))
        self.assertEqual(searchname.status(self.d, now)[LINK], {"state": "missing", "again": again, "name": NAME})

    def test_the_result_shows_for_an_hour_from_when_its_run_ended(self):
        """Queued behind a long sync, its run ends hours after the press: the result still shows an hour from then."""
        pressed = time.time() - 5 * 3600
        with open(os.path.join(self.d, searchname.ASKED), "w") as f:
            json.dump({LINK: [pressed, 0]}, f)
        self.run_now()
        searchname.ended(self.d)  # (soulseek-now.sh, as the run ends)
        os.remove(os.path.join(self.d, searchname.RUNNING))
        os.remove(os.path.join(self.d, ".running"))
        os.replace(os.path.join(self.d, "soulseek.csv"), os.path.join(self.d, "csv.old"))
        now = time.time()
        self.assertEqual(searchname.status(self.d, now)[LINK]["state"], "missing")
        self.assertEqual(searchname.status(self.d, now + searchname.KEEP - 60)[LINK]["state"], "missing")
        self.assertEqual(searchname.status(self.d, now + searchname.KEEP + 60), {})
        # pressed again: shown while it waits however long, then an hour from its own run's end
        searchname.ask(self.d, LINK)
        self.assertEqual(searchname.status(self.d, now + 3 * 3600)[LINK]["state"], "queued")

    def test_a_run_that_stops_early_ends_its_songs_too(self):
        with open(os.path.join(HERE, "soulseek-now.sh")) as f:
            self.assertEqual(f.read().count('searchname.py" ended "$DIR"'), 2)  # as it ends, and in its trap (stopped)
        self.run_now()
        r = subprocess.run([sys.executable, os.path.join(HERE, "searchname.py"), "ended", self.d],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        pressed, done = searchname._asked(self.d)[LINK]
        self.assertGreaterEqual(done, pressed)


class Page(unittest.TestCase):
    """The ⋯ menu's Search now (POST /api/search-name) and the row reading how it goes (GET), on the real server."""
    def test_search_now_then_its_status(self):
        import app
        from test_startup import Server
        d = tempfile.mkdtemp()
        tsv(d, "to-buy.tsv", [NAME, LINK, "", "185"])
        started = []
        with Server() as s, mock.patch.object(app, "DIR", d), mock.patch.object(app, "soulseek_ready", lambda: True), \
                mock.patch.object(app, "search_again", lambda new=True: started.append(new)), \
                mock.patch.dict(app.EDITION, {"downloads": True}), \
                mock.patch.object(app, "state", lambda: {}):  # (the whole page's state reads the music folders)
            s.go.set()
            self.assertTrue(app._ready.wait(5))
            self.assertEqual(s.post("/api/search-name", {"link": "https://soundcloud.com/x/not-on-the-list",
                                                         "artist": "A", "title": "B"}), 400)
            self.assertEqual(s.post("/api/search-name", {"link": LINK, "artist": "Eric Reprid", "title": ""}), 400)
            self.assertEqual(s.post("/api/search-name", {"link": LINK, "artist": "Eric Reprid", "title": "KPOP"}), 200)
            self.assertEqual(soulseek.load_names(d)[LINK][:2], ("Eric Reprid", "KPOP"))
            self.assertEqual(started, [False])
            st, kind, _, body = s.get("/api/search-name")
            self.assertEqual((st, json.loads(body)), (200, {LINK: {"state": "queued", "name": NAME}}))
            with mock.patch.dict(app.EDITION, {"downloads": False}):  # the edition for sale has no Soulseek
                self.assertEqual(s.post("/api/search-name", {"link": LINK, "artist": "A", "title": "B"}), 400)
            # not signed in to Soulseek yet: the name is kept (no error), searched once you are
            os.remove(os.path.join(d, searchname.QUEUE))
            with mock.patch.object(app, "soulseek_ready", lambda: False):
                self.assertEqual(s.post("/api/search-name", {"link": LINK, "artist": "Eric Reprid", "title": "K-POP"}), 200)
                self.assertEqual(app.search_name({"link": LINK, "artist": "Eric Reprid", "title": "K-POP"}), "")
            self.assertEqual(soulseek.load_names(d)[LINK][:2], ("Eric Reprid", "K-POP"))
            self.assertFalse(os.path.exists(os.path.join(d, searchname.QUEUE)))
            self.assertEqual(started, [False])

    def test_the_page_reads_names_again_only_when_they_change(self):
        import app
        d = tempfile.mkdtemp()
        tsv(d, "to-buy.tsv", [NAME, LINK, "", "185"])
        with mock.patch.object(app, "DIR", d), mock.patch.dict(app._named, v=(None, None)), \
                mock.patch.object(soulseek, "to_get", wraps=soulseek.to_get) as reads:
            first = app._custom()
            self.assertEqual(first, ({}, {LINK: ("Eric Reprid", "KPOP")}))
            once = reads.call_count
            app._custom()
            app._custom()
            self.assertEqual(reads.call_count, once)  # nothing changed: nothing read again
            searchname.save(d, LINK, "Eric Reprid", "K-POP")
            self.assertEqual(app._custom()[1], {LINK: ("Eric Reprid", "K-POP")})
            self.assertGreater(reads.call_count, once)


class EmptyQueue(unittest.TestCase):
    """A Search now request whose write failed (a full disk) leaves an empty queue: soulseek-now.sh removes it, and
    with nothing else asked it searches nothing (the page would otherwise start a search of every song, again and
    again, while the empty file stays)."""

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())  # (as soulseek-now.sh sees its own folder)
        self.addCleanup(shutil.rmtree, self.home)
        self.d = os.path.join(self.home, "crate")
        os.makedirs(self.d)
        os.makedirs(os.path.join(self.home, "Music", "SoundCloud Sync"))
        os.makedirs(os.path.join(self.home, ".local", "bin"))
        os.symlink(sys.executable, os.path.join(self.home, ".local", "bin", "python3"))
        shutil.copy(os.path.join(HERE, "soulseek-now.sh"), self.d)
        with open(os.path.join(self.d, "searchname.py"), "w") as f:  # the real one, run from here
            f.write(f"import runpy, sys\nsys.path[0] = {HERE!r}\n"
                    f"runpy.run_path({os.path.join(HERE, 'searchname.py')!r}, run_name='__main__')\n")
        with open(os.path.join(self.d, "soulseek.sh"), "w") as f:  # what the search was for
            f.write('#!/bin/sh\necho "${SLSK_ONLY:-every song}" >>"$(dirname "$0")/searched"\n')
        with open(os.path.join(self.d, "usb.sh"), "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        for n in ("safety.py", "dj.py"):
            open(os.path.join(self.d, n), "w").close()
        for n in ("soulseek-now.sh", "soulseek.sh", "usb.sh"):
            os.chmod(os.path.join(self.d, n), 0o755)

    def run_now(self):
        subprocess.run(["/bin/zsh", os.path.join(self.d, "soulseek-now.sh")], env={"HOME": self.home, "PATH": "/usr/bin:/bin"},
                       capture_output=True, timeout=60, check=True)
        try:
            with open(os.path.join(self.d, "searched")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def test_a_stopped_runs_log_is_kept_until_it_is_read(self):
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.write("[001] SongJob: succeeded: Someone - Plain Song\n")
        open(os.path.join(self.d, ".soulseek-again"), "w").close()
        self.assertEqual(len(self.run_now()), 1)
        with open(os.path.join(self.d, soulseek.BEFORE)) as f:
            self.assertIn("Someone - Plain Song", f.read())
        self.assertEqual(os.path.getsize(os.path.join(self.d, "soulseek-pass.log")), 0)

    def test_an_empty_queue_is_removed_and_searches_nothing(self):
        open(os.path.join(self.d, searchname.QUEUE), "w").close()
        self.assertEqual(self.run_now(), [])
        self.assertFalse(os.path.exists(os.path.join(self.d, searchname.QUEUE)))
        self.assertFalse(searchname.take(self.d))  # (nothing left to take)

    def test_an_empty_queue_with_a_thrown_back_file_searches_for_that(self):
        open(os.path.join(self.d, searchname.QUEUE), "w").close()
        open(os.path.join(self.d, soulseek.AGAIN), "w").close()
        self.assertEqual(self.run_now(), ["every song"])
        self.assertFalse(os.path.exists(os.path.join(self.d, searchname.QUEUE)))

    def test_a_queue_is_searched_alone(self):
        with open(os.path.join(self.d, searchname.QUEUE), "w") as f:
            f.write(LINK + "\n")
        self.assertEqual(self.run_now(), [os.path.join(self.d, searchname.RUNNING)])
        for n in (searchname.QUEUE, searchname.RUNNING):
            self.assertFalse(os.path.exists(os.path.join(self.d, n)))


if __name__ == "__main__":
    unittest.main()
