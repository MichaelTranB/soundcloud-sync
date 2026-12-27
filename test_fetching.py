"""Songs being fetched sit on top of Left to find (app.fetching, freedl.kept, fetching.js).

    python3 -m unittest test_fetching

Temp folders only: never the real Downloads or music folder. The page's planner runs in node."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import app

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
A, B, C = "https://soundcloud.com/a/one", "https://soundcloud.com/b/two", "https://soundcloud.com/c/three"


class Server(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(app, "DIR", self.dir)
        p.start(), self.addCleanup(p.stop)
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            for name, link in (("A - One", A), ("B - Two", B), ("C - Three", C)):
                f.write("%s\t%s\thttps://hypeddit.com/x\n" % (name, link))

    def claims(self, c):
        app.freedl.save_json(self.dir, app.freedl.CLAIMS, c)

    def test_states_newest_first(self):
        now = time.time()
        self.claims({A: now - 100, B: now - 10, C: now - 2 * 3600})
        app.freedl.save_json(self.dir, app.freedl.WHY, {A: {"at": now - 50, "text": "Too short"}})
        got = app.fetching()
        self.assertEqual(list(got), [B, A, C])  # newest click first
        self.assertEqual([got[k]["state"] for k in (A, B, C)], ["fail", "wait", "out"])
        self.assertAlmostEqual(got[B]["age"], 10, delta=2)

    def test_an_older_failure_doesnt_count_against_a_new_click(self):
        now = time.time()
        self.claims({A: now - 5})
        app.freedl.save_json(self.dir, app.freedl.WHY, {A: {"at": now - 60, "text": "Too short"}})
        self.assertEqual(app.fetching()[A]["state"], "wait")

    def test_only_songs_still_to_get_and_only_a_day(self):
        now = time.time()
        self.claims({A: now - 2 * 86400, "https://soundcloud.com/gone": now - 5, B: "junk"})
        self.assertEqual(app.fetching(), {})

    def test_a_new_click_goes_last_and_old_clicks_outlive_pickup(self):
        now = time.time()
        self.claims({A: now - 3 * 3600, B: now - 60})
        app.freedl.claim(self.dir, A)
        c = app.freedl.load_json(self.dir, app.freedl.CLAIMS)
        self.assertEqual(list(c), [B, A])
        self.assertIn(A, app.freedl.claims(self.dir))  # fresh again for pickup
        self.claims({A: now - 3 * 3600, B: now - 60})
        self.assertNotIn(A, app.freedl.claims(self.dir))  # past CLAIM_MINS: can't pick up a file
        self.assertIn(A, app.freedl.kept(self.dir))       # but the page can still say it timed out

    def test_a_dash_before_the_version_still_has_a_title(self):
        # "KAROL G - BbY WOW - (BIG FLORIDA REMIX)" (Dec 26): the version was read as the title, the title came out
        # empty, and the song's download was never looked at.
        for name, key in (("BIG FLORIDA - KAROL G - BbY WOW - (BIG FLORIDA REMIX)", "bbywow"),
                          ("A - Song Name - [Free] (VIP)", "songname"), ("Label - Artist - Song (Extended Mix)", "song"),
                          ("Artist - Song", "song")):
            self.assertEqual(app.freedl.song_key(name)[0], key)
        dl = os.path.join(self.dir, "Downloads")
        os.mkdir(dl)
        f = os.path.join(dl, "KAROL G BBY WOW - BIG FLORIDA REMIX.wav")
        open(f, "wb").write(b"x" * 100)
        os.utime(f, (time.time() - 30, time.time() - 30))
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as t:
            t.write("BIG FLORIDA - KAROL G - BbY WOW - (BIG FLORIDA REMIX)\t%s\thttps://hypeddit.com/x\t141\n" % A)
        looked = []
        with mock.patch.object(app.freedl, "best_audio", lambda *a: (looked.append(a), (None, None))[1]):
            app.freedl.inbox_(self.dir, self.dir, dl, 30)
        self.assertEqual(len(looked), 1)

    def test_only_the_pickup_window_takes_a_file(self):
        # A click kept a day for the page (kept) never lets an unnamed file in Downloads count as the song after
        # CLAIM_MINS: inbox_ looks only at claims().
        dl = os.path.join(self.dir, "Downloads")
        os.mkdir(dl)
        f = os.path.join(dl, "zzqx.mp3")
        open(f, "wb").write(b"x" * 100)
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as t:
            t.write("A - One\t%s\thttps://hypeddit.com/x\t200\n" % A)
        looked = []
        with mock.patch.object(app.freedl, "best_audio", lambda *a: (looked.append(a), (None, None))[1]):
            now = time.time()
            os.utime(f, (now - 30, now - 30))
            self.claims({A: now - 2 * 3600})
            app.freedl.inbox_(self.dir, self.dir, dl, 30)
            self.assertEqual(looked, [])               # two hours on: not looked at for this song
            self.claims({A: now - 60})
            app.freedl.inbox_(self.dir, self.dir, dl, 30)
            self.assertEqual(len(looked), 1)           # a minute on: it is


@unittest.skipUnless(NODE, "needs node")
class Planner(unittest.TestCase):
    """crateFetch.plan, run in node with made-up page states."""
    def run_js(self, body):
        code = "const f = require(%s);\n%s" % (json.dumps(os.path.join(HERE, "fetching.js")), body)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_steps(self):
        out = self.run_js("""
const buy = [{name: 'A - One', link: 'a', free: 'x'}, {name: 'B - Two', link: 'b', free: 'x'},
             {name: 'C - Three', link: 'c', state: 'downloading'}, {name: 'D - Four', link: 'd'}];
const memo = {}, now = 1e9, r = {};
const kinds = rows => rows.map(x => x.link + ':' + x.kind);
// the server says: a clicked 100 s ago, b 10 s ago; c is downloading from Soulseek
r.first = kinds(f.plan({buy, fetch: {a: {age: 100, state: 'wait'}, b: {age: 10, state: 'wait'}}}, memo, now, true));
// d just clicked: on top before the server knows
f.clicked(memo, 'd', 'D - Four', now + 500);
r.clicked = kinds(f.plan({buy, fetch: {a: {age: 101, state: 'wait'}, b: {age: 11, state: 'wait'}}}, memo, now + 1000, true));
// the server's 1 s rounding never reorders rows
r.steady = kinds(f.plan({buy, fetch: {a: {age: 100, state: 'wait'}, b: {age: 12, state: 'wait'}, d: {age: 1, state: 'wait'}}}, memo, now + 2000, true));
// a came in: gone from buy, on the Mac. b failed. c done downloading, no word: back in its list. d: Claude is on it.
const buy2 = buy.filter(t => t.link !== 'a').map(t => t.link === 'c' ? {...t, state: ''} : t);
const have = [{name: 'A - One', link: 'a'}];
r.done = kinds(f.plan({buy: buy2, have, fetch: {b: {age: 20, state: 'fail'}}, helperRun: {on: 'd', who: 'claude'}}, memo, now + 10000, true));
r.cGone = !('c' in memo);
// Done stays 30 s once seen, then leaves; the failure stays
r.still = kinds(f.plan({buy: buy2, have, fetch: {b: {age: 49, state: 'fail'}}}, memo, now + 39000, true));
r.after = kinds(f.plan({buy: buy2, have, fetch: {b: {age: 51, state: 'fail'}}}, memo, now + 41000, true));
// not seen (page in the background): Done waits for him
const m2 = {z: {name: 'Z', at: 1, kind: 'wait'}};
r.unseen = kinds(f.plan({buy: [], have: [{name: 'Z'}]}, m2, now + 1e6, false));
r.seenLater = kinds(f.plan({buy: [], have: [{name: 'Z'}]}, m2, now + 2e6, true));
// skipped (Don't get this song): gone from buy and not on the Mac, so no Done
const m3 = {y: {name: 'Y', at: 1, kind: 'wait'}};
r.skipped = kinds(f.plan({buy: [], have: []}, m3, now, true));
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["first"], ["c:live", "b:wait", "a:wait"])
        self.assertEqual(out["clicked"], ["d:wait", "c:live", "b:wait", "a:wait"])
        self.assertEqual(out["steady"], out["clicked"])
        self.assertEqual(out["done"], ["d:work", "b:fail", "a:done"])
        self.assertTrue(out["cGone"])
        self.assertEqual(out["still"], ["b:fail", "a:done"])
        self.assertEqual(out["after"], ["b:fail"])
        self.assertEqual(out["unseen"], ["z:done"])
        self.assertEqual(out["seenLater"], ["z:done"])
        self.assertEqual(out["skipped"], [])


class FreeLinksStay(unittest.TestCase):
    """A sync's re-read of SoundCloud keeps the Free Download button links already found (tobuy.py), so the page
    never shows "No free links" for a moment while it checks."""
    def test_rewrite_keeps_button_links(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "buttons.tsv"), "w") as f:
            f.write("%s\thttps://hypeddit.com/a\t%d\n%s\t\t%d\n" % (A, time.time(), B, time.time()))
        listing = "".join(json.dumps(t) + "\n" for t in (
            {"id": 1, "uploader": "A", "title": "One", "webpage_url": A, "duration": 200},
            {"id": 2, "uploader": "B", "title": "Two", "webpage_url": B, "duration": 180},
            {"id": 3, "uploader": "C", "title": "Three", "webpage_url": C, "duration": 190,
             "description": "free dl https://www.dropbox.com/s/x/three.wav?dl=0"}))
        out = os.path.join(d, "to-buy.tsv")
        r = subprocess.run(["python3", os.path.join(HERE, "tobuy.py"), os.path.join(d, "archive.txt"), out],
                           input=listing, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        rows = {p[1]: p[2] for p in (l.split("\t") for l in open(out).read().splitlines())}
        self.assertEqual(rows[A], "https://hypeddit.com/a")   # the button link, there from the start
        self.assertEqual(rows[B], "")                         # looked, none: still none
        self.assertIn("dropbox.com", rows[C])                 # the description's own link wins
        self.assertFalse(os.path.exists(out + ".tmp"))


@unittest.skipUnless(NODE, "needs node")
class PageNotes(unittest.TestCase):
    run_js = Planner.run_js

    def test_what_wins(self):
        out = self.run_js("""
const kinds = rows => rows.map(x => x.link + ':' + x.kind);
const buy = [{name: 'A - One', link: 'a', free: 'x'}], memo = {}, now = 1e9, r = {};
// Timed out an hour ago; he presses Try again: the click shows at once, not the old "Timed out"
r.before = kinds(f.plan({buy, fetch: {a: {age: 3600, state: 'out'}}}, memo, now, true));
f.clicked(memo, 'a', 'A - One', now + 100);
r.retry = kinds(f.plan({buy, fetch: {a: {age: 3600, state: 'out'}}}, memo, now + 200, true));
// the server's new claim arrives: its word again
r.server = kinds(f.plan({buy, fetch: {a: {age: 1, state: 'wait'}}}, memo, now + 1500, true));
// an old failed try while Soulseek is downloading it now: the download shows
const dl = [{name: 'B - Two', link: 'b', state: 'downloading'}];
r.live = kinds(f.plan({buy: dl, fetch: {b: {age: 7200, state: 'out'}}}, {}, now, true));
r.liveFail = kinds(f.plan({buy: dl, fetch: {b: {age: 600, state: 'fail'}}}, {}, now, true));
// a fresh wait in Downloads still says waiting while Soulseek also looks
r.liveWait = kinds(f.plan({buy: dl, fetch: {b: {age: 60, state: 'wait'}}}, {}, now, true));
console.log(JSON.stringify(r));""")
        self.assertEqual(out["before"], ["a:out"])
        self.assertEqual(out["retry"], ["a:wait"])
        self.assertEqual(out["server"], ["a:wait"])
        self.assertEqual(out["live"], ["b:live"])
        self.assertEqual(out["liveFail"], ["b:live"])
        self.assertEqual(out["liveWait"], ["b:wait"])

    def test_free_links_kept_while_a_sync_checks(self):
        out = self.run_js("""
const seen = {};
f.keepFree([{link: 'a', free: 'x', needs: 'gate'}, {link: 'b'}], seen, false);
const during = f.keepFree([{link: 'a'}, {link: 'b'}], seen, true);
const after = f.keepFree([{link: 'a'}, {link: 'b'}], seen, false);
const later = f.keepFree([{link: 'a'}], seen, true);
console.log(JSON.stringify({during, after, later}));""")
        self.assertEqual(out["during"][0], {"link": "a", "free": "x", "needs": "gate"})
        self.assertEqual(out["during"][1], {"link": "b"})
        self.assertEqual(out["after"][0], {"link": "a"})     # nothing runs: the server's word is final
        self.assertEqual(out["later"][0], {"link": "a"})     # and forgotten after that

    def test_new_songs_notice(self):
        out = self.run_js("""
const names = ['A - One', 'B - Two', 'C - Three', 'D - Four', 'E - Five', 'F - Six', 'G - Seven', 'Untitled'];
const shut = f.gotNote(names, '', false), open = f.gotNote(names, '', true);
const one = f.gotNote(['DJ X - Song - Extended Mix'], '', false);
const six = f.gotNote(names.slice(0, 6), '', false);
const hidden = f.gotNote(names.slice().reverse(), shut.key, false);
const newer = f.gotNote([...names, 'H - Eight'], shut.key, false);
console.log(JSON.stringify({shut, open, one, six, hidden, newer: !!newer, none: f.gotNote([], '', false)}));""")
        self.assertEqual(out["shut"]["head"], "8 new songs")
        self.assertEqual(len(out["shut"]["rows"]), 5)
        self.assertEqual(out["shut"]["more"], 3)
        self.assertEqual(out["shut"]["rows"][0], {"artist": "A", "title": "One"})
        self.assertEqual((len(out["open"]["rows"]), out["open"]["more"]), (8, 0))
        self.assertEqual(out["open"]["rows"][7], {"artist": "", "title": "Untitled"})
        self.assertEqual(out["one"]["head"], "New song")
        self.assertEqual(out["one"]["rows"][0], {"artist": "DJ X", "title": "Song - Extended Mix"})
        self.assertEqual((len(out["six"]["rows"]), out["six"]["more"]), (6, 0))  # never "+1 more"
        self.assertIsNone(out["hidden"])           # dismissed: same songs in any order stay away
        self.assertTrue(out["newer"])              # a new song brings it back
        self.assertIsNone(out["none"])

    def test_page_wires_them(self):
        page = open(os.path.join(HERE, "index.html")).read()
        self.assertIn("crateFetch.keepFree(s.buy, freeSeen, s.running)", page)
        self.assertIn("crateFetch.gotNote(", page)
        self.assertIn("crateGotHide", page)
        self.assertNotIn("On top of On your Mac for now", page)
        self.assertIn("s.running ? '' : 'No free links among the tracks still to get.'", page)


if __name__ == "__main__":
    unittest.main()
