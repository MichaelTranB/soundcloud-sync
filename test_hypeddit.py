"""Hypeddit free downloads: the link is spotted, the gate opens in your browser, the file files itself from Downloads.

    python3 -m unittest test_hypeddit

Temp folders only: never the real Downloads, music folder or /Volumes. No network: a Hypeddit page is never read."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

import app
import freedl
import hypeddit
import links

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
SONG = "https://soundcloud.com/dj/song"
GATE = "https://hypeddit.com/dj/song"
WAV = {"ext": "wav", "lossless": True, "kbps": 1411, "secs": 200.0}


class Links(unittest.TestCase):
    def test_found_in_a_description_however_written(self):
        text = ("FREE DL: hypeddit.com/dj/song. Also https://www.hypeddit.com/link/abc123, and again "
                "HTTPS://hypeddit.com/DJ/Song/ - mail me at dj@hypeddit.com, follow soundcloud.com/dj")
        self.assertEqual(hypeddit.find(text), ["https://hypeddit.com/dj/song", "https://www.hypeddit.com/link/abc123"])
        self.assertEqual(hypeddit.find(""), [])
        self.assertEqual(hypeddit.find(None), [])

    def test_the_sync_lists_a_gate_written_without_https(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "archive.txt"), "w").close()
            line = json.dumps({"id": 1, "uploader": "DJ", "title": "Song", "webpage_url": SONG, "duration": 200,
                               "description": "FREE DL hypeddit.com/dj/song!"})
            subprocess.run([sys.executable, os.path.join(HERE, "tobuy.py"), os.path.join(d, "archive.txt"),
                            os.path.join(d, "to-buy.tsv")], input=line + "\n", text=True, check=True, cwd=d)
            self.assertEqual(open(os.path.join(d, "to-buy.tsv")).read(), f"DJ - Song\t{SONG}\t{GATE}\t200\n")

    def test_only_hypeddit_gates(self):
        self.assertTrue(hypeddit.is_link("https://hypeddit.com/dj/song"))
        self.assertTrue(hypeddit.is_link("hypeddit.co/x"))
        self.assertFalse(hypeddit.is_link("https://hypeddit.com/"))           # the home page is no gate
        self.assertFalse(hypeddit.is_link("https://nothypeddit.com/dj/song"))
        self.assertFalse(hypeddit.is_link("https://soundcloud.com/dj/song"))
        self.assertEqual(hypeddit.key("http://www.Hypeddit.com/DJ/Song/?ref=sc#x"), "hypeddit.com/dj/song")
        self.assertEqual(hypeddit.key("https://dropbox.com/s/x"), "")

    def test_the_crate_never_reads_a_hypeddit_page(self):
        with mock.patch.object(links.urllib.request, "urlopen", side_effect=AssertionError("read a Hypeddit page")):
            self.assertIsNone(links.check(GATE))
        self.assertEqual(links.status({}, SONG, GATE)["kind"], "gate")  # its note comes from the address alone
        self.assertIsNone(freedl.direct("https://hypeddit.com/dj/song.mp3"))  # never fetched as a "direct" file


class Pickup(unittest.TestCase):
    """After Get free download (a claim), the file that lands in Downloads is filed like any other download."""
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.dl, self.out = os.path.join(self.dir, "Downloads"), os.path.join(self.dir, "Music")
        os.mkdir(self.dl), os.mkdir(self.out)
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            f.write(f"DJ - Song\t{SONG}\t{GATE}\t200\n")
        for p in (mock.patch.object(freedl, "best_audio", lambda tmp, name, secs=None: (tmp, dict(WAV))),
                  mock.patch.object(freedl.safety, "vet", lambda d, path: ""),
                  mock.patch.object(freedl.safety, "check", lambda d, out: None),
                  mock.patch.object(app, "DIR", self.dir)):
            p.start(), self.addCleanup(p.stop)

    def landed(self, name, ago=30):
        p = os.path.join(self.dl, name)
        with open(p, "wb") as f:
            f.write(b"RIFF" + b"x" * 100)
        os.utime(p, (time.time() - ago, time.time() - ago))
        return p

    def click(self, ago=60):
        freedl.save_json(self.dir, freedl.CLAIMS, {SONG: time.time() - ago})

    def todo(self):
        return open(os.path.join(self.dir, "to-buy.tsv")).read()

    def test_a_file_with_any_name_after_the_click_is_filed(self):
        self.click()
        src = self.landed("hypeddit_8f3a1.wav")
        got = freedl.inbox_(self.dir, self.out, self.dl, 30)
        self.assertEqual([(g[0], g[1]) for g in got], [(SONG, "DJ - Song")])
        self.assertTrue(os.path.isfile(os.path.join(self.out, "DJ - Song.wav")))
        self.assertFalse(os.path.exists(src))                                   # moved out of Downloads
        self.assertEqual(self.todo(), "")                                       # off the to-get list
        self.assertIn(SONG, open(os.path.join(self.dir, "free.tsv")).read())    # recorded like any download
        self.assertEqual(freedl.claims(self.dir), {})                           # no longer waiting
        self.assertEqual(app.fetching(), {})                                    # the page shows it Done

    def test_a_named_file_is_filed_without_a_click(self):
        self.landed("DJ - Song.wav")
        self.assertEqual(len(freedl.inbox_(self.dir, self.out, self.dl, 30)), 1)

    def test_free_download_words_in_the_title_do_not_hide_the_file(self):
        """"Song (Flip) *FREE DOWNLOAD*" on SoundCloud: the file never carries those words."""
        for tag in ("*FREE DOWNLOAD*", "- FREE DL", "| Free Download!", "FREE DOWNLOAD", "* OUT NOW *"):
            with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
                f.write(f"Label - DJ - Song (Flip) {tag}\t{SONG}\t{GATE}\t200\n")
            self.landed("DJ - Song (Flip).wav")
            got = freedl.inbox_(self.dir, self.out, self.dl, 30)
            self.assertEqual([g[0] for g in got], [SONG], tag)
            self.assertFalse(os.listdir(self.dl), tag)

    def test_another_song_by_the_same_artist_is_still_left_alone(self):
        with open(os.path.join(self.dir, "to-buy.tsv"), "w") as f:
            f.write(f"DJ - Song *FREE DOWNLOAD*\t{SONG}\t{GATE}\t200\n")
        self.landed("DJ - Other Free Download.wav")
        self.assertEqual(freedl.inbox_(self.dir, self.out, self.dl, 30), [])

    def test_a_song_really_called_that_keeps_its_name(self):
        for name, title in (("A - Free Download", "Free Download"), ("DJ - Get It Out Now", "Get It Out Now"),
                            ("DJ - Free", "Free"), ("Free Download", "Free Download"),
                            ("DJ - Song *FREE DL* (Flip)", "Song (Flip)"),
                            ("DJ - Set Me Free DL", "Set Me Free DL"), ("DJ - Song - *FREE DL*", "Song")):
            self.assertEqual(freedl.split(name)[1], title, name)

    def test_a_file_that_was_already_there_is_not_the_download(self):
        self.click(ago=60)
        self.landed("old_thing.wav", ago=600)                                   # came in before the click
        self.assertEqual(freedl.inbox_(self.dir, self.out, self.dl, 30), [])
        self.assertIn(SONG, self.todo())

    def test_the_wait_times_out(self):
        self.click(ago=(freedl.CLAIM_MINS + 1) * 60)
        self.landed("hypeddit_8f3a1.wav")
        self.assertEqual(freedl.inbox_(self.dir, self.out, self.dl, 30), [])
        self.assertEqual(app.fetching()[SONG]["state"], "out")                  # "Timed out" with Try again

    def test_waiting_then_cancel(self):
        self.click(ago=5)
        self.assertEqual(app.fetching()[SONG]["state"], "wait")                 # "Waiting for the download"
        freedl.unclaim(self.dir, SONG)
        freedl.unclaim(self.dir, SONG)                                          # twice is fine
        self.assertEqual(app.fetching(), {})
        self.landed("hypeddit_8f3a1.wav")
        self.assertEqual(freedl.inbox_(self.dir, self.out, self.dl, 30), [])    # an unnamed file no longer counts
        self.assertIn(SONG, self.todo())

    def test_a_download_still_in_safari_is_not_taken(self):
        self.click()
        os.mkdir(os.path.join(self.dl, "hypeddit_8f3a1.wav.download"))
        part = self.landed(os.path.join("hypeddit_8f3a1.wav.download", "hypeddit_8f3a1.wav"))  # stalled, half there
        self.assertEqual(freedl.inbox_(self.dir, self.out, self.dl, 30), [])
        self.assertTrue(os.path.isfile(part))
        self.assertIn(SONG, self.todo())
        os.mkdir(os.path.join(self.dl, "in a folder"))
        self.landed(os.path.join("in a folder", "DJ - Song.wav"))
        self.assertEqual(len(freedl.inbox_(self.dir, self.out, self.dl, 30)), 1)  # one folder in still counts

    def test_never_over_a_song_already_there(self):
        for n in ("DJ - Song.wav", "DJ - Song (download).wav"):
            with open(os.path.join(self.out, n), "w") as f:
                f.write("mine")
        self.click()
        self.landed("hypeddit_8f3a1.wav")
        got = freedl.inbox_(self.dir, self.out, self.dl, 30)
        self.assertEqual(os.path.basename(got[0][2]), "DJ - Song (download 2).wav")
        for n in ("DJ - Song.wav", "DJ - Song (download).wav"):
            self.assertEqual(open(os.path.join(self.out, n)).read(), "mine")


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    """fetching.js's gate match (the one box) and the gray X, run in node."""
    def run_js(self, body):
        code = "const f = require(%s);\n%s" % (json.dumps(os.path.join(HERE, "fetching.js")), body)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_a_pasted_gate_finds_its_song(self):
        out = self.run_js("""
const buy = [{name: 'A', link: 'a', free: 'https://hypeddit.com/DJ/Song/'}, {name: 'B', link: 'b', free: ''},
             {name: 'C', link: 'c', free: 'https://www.dropbox.com/s/x?dl=0'}];
const at = u => (f.gateFor(buy, u) || {}).link || null;
console.log(JSON.stringify({
  bare: at('hypeddit.com/dj/song'), query: at('http://www.hypeddit.com/dj/song?ref=sc'), other: at('https://hypeddit.com/dj/other'),
  home: at('https://hypeddit.com/'), blank: at(''), drop: at('dropbox.com/s/x'), nobuy: f.gateFor(null, 'hypeddit.com/dj/song'),
  isH: [f.isHypeddit('hypeddit.com/x'), f.isHypeddit('https://www.hypeddit.co/x'), f.isHypeddit('https://soundcloud.com/x/sets/y')]}));
""")
        self.assertEqual(out["bare"], "a")
        self.assertEqual(out["query"], "a")
        self.assertIsNone(out["other"])
        self.assertIsNone(out["home"])
        self.assertIsNone(out["blank"])
        self.assertEqual(out["drop"], "c")
        self.assertIsNone(out["nobuy"])
        self.assertEqual(out["isH"], [True, True, False])

    def test_the_gray_x_takes_it_off_the_top(self):
        out = self.run_js("""
const buy = [{name: 'A', link: 'a', free: 'https://hypeddit.com/x'}], memo = {}, now = 1e9;
f.clicked(memo, 'a', 'A', now);
const before = f.plan({buy, fetch: {}}, memo, now + 1000, true).map(x => x.kind);
f.cancel(memo, 'a', now + 1500);
const after = f.plan({buy, fetch: {}}, memo, now + 2000, true).map(x => x.kind);
f.cancel(memo, 'a', now + 2500);
// a reply sent before the X still says waiting (its claim made at the click): it stays off
const stale = f.plan({buy, fetch: {a: {age: 3, state: 'wait'}}}, memo, now + 3000, true).map(x => x.kind);
const gone = f.plan({buy, fetch: {}}, memo, now + 4000, true).map(x => x.kind);
const left = Object.keys(memo).length;
f.clicked(memo, 'a', 'A', now + 9000);   // tapped again: back on top
const again = f.plan({buy, fetch: {a: {age: 0, state: 'wait'}}}, memo, now + 9500, true).map(x => x.kind);
console.log(JSON.stringify({before, after, stale, gone, left, again}));
""")
        self.assertEqual(out, {"before": ["wait"], "after": [], "stale": [], "gone": [], "left": 0, "again": ["wait"]})


if __name__ == "__main__":
    unittest.main()
