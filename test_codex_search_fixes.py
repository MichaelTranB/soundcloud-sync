"""Fixes from Codex's look at the custom Soulseek search (#164) and the USB song list and genres (#168):

    python3 -m unittest test_codex_search_fixes

Temp folders only: VOLUMES points into one, nothing under /Volumes is read or written, and no search runs."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import app, friend, genres, searchname, soulseek
from test_searchname import index, song, tsv

HERE = os.path.dirname(os.path.abspath(__file__))


class Searched(unittest.TestCase):
    """A file counts only for the song its run searched it for, as that run searched it (soulseek.record)."""
    ONE, TWO = "https://soundcloud.com/a/hello", "https://soundcloud.com/b/hello"

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.slsk = os.path.join(self.d, "music")
        os.mkdir(self.slsk)
        self.thrown = []

    def record(self, tags, judge=True):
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

    def test_a_song_the_run_did_not_search_gets_nothing_from_it(self):
        """Two songs with the same name; Search now for the second: the first never takes (or throws back) its file."""
        tsv(self.d, "to-buy.tsv", ["Adele - Hello", self.ONE, "", "185"], ["Adele - Hello", self.TWO, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [self.TWO, "Adele", "Hello", 1])
        p = song(self.slsk, "Adele - Hello.flac")
        index(self.slsk, (p, "Adele", "Hello"))
        self.assertEqual(self.record(("Adele", "Hello")), {self.TWO: "Adele - Hello.flac"})
        self.assertEqual(self.thrown, [])

    def test_with_no_record_of_the_run_every_song_still_counts(self):
        tsv(self.d, "to-buy.tsv", ["Adele - Hello", self.ONE, "", "185"])
        p = song(self.slsk, "Adele - Hello.flac")
        index(self.slsk, (p, "Adele", "Hello"))
        self.assertEqual(self.record(("Adele", "Hello")), {self.ONE: "Adele - Hello.flac"})

    def test_a_short_artist_name_must_be_on_a_file_found_by_its_title(self):
        tsv(self.d, "to-buy.tsv", ["u2 - One", self.ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "U2", "One", 1], [self.ONE, "", "One", 0])
        p = song(self.slsk, "One.flac")
        index(self.slsk, (p, "", "One"))
        self.assertEqual(self.record(("Someone", "One")), {})
        self.assertEqual(self.thrown, ["U2 isn't named on it"])
        p = song(self.slsk, "One.flac")
        self.assertEqual(self.record(("U2", "One")), {self.ONE: "One.flac"})

    def test_one_shared_first_name_is_not_the_artist(self):
        tsv(self.d, "to-buy.tsv", ["calvin - Hello", self.ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "Calvin Harris", "Hello", 1], [self.ONE, "", "Hello", 0])
        p = song(self.slsk, "Hello.flac")
        index(self.slsk, (p, "", "Hello"))
        self.assertEqual(self.record(("Calvin Klein", "Hello")), {})
        self.assertEqual(self.thrown, ["Calvin Harris isn't named on it"])

    def test_one_artist_of_a_pair_is_enough(self):
        self.assertTrue(soulseek.named_on("Adele & Sam Smith", ["x/Sam Smith - Hello.flac"]))
        self.assertTrue(soulseek.named_on("Lil Nas X", ["Lil Nas X", "Montero"]))
        self.assertFalse(soulseek.named_on("Lil Nas X", ["Lil Nas", "Montero"]))
        self.assertFalse(soulseek.named_on("★★", ["★★ - One"]))  # (no word to look for: nothing says it's theirs)

    def test_an_artist_with_no_word_to_look_for_is_never_searched_by_title_alone(self):
        self.assertIn(("", "One"), searchname.ways("U2", "One", secs="185"))
        self.assertNotIn(("", "One"), searchname.ways("★★", "One", secs="185"))

    def test_found_the_other_way_round_the_song_title_must_be_on_it(self):
        """Searched as "Hello - Adele", sockseek may ask for Adele alone: another of her songs is thrown back."""
        tsv(self.d, "to-buy.tsv", ["adele - Hello", self.ONE, "", ""])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "Adele", "Hello", 1], [self.ONE, "Hello", "Adele", 0])
        p = song(self.slsk, "track01.flac")
        index(self.slsk, (p, "Hello", "Adele"))
        self.assertEqual(self.record(("Adele", "Someone Like You")), {})
        self.assertEqual(self.thrown, ["Hello isn't named on it"])
        p = song(self.slsk, "track01.flac")
        self.assertEqual(self.record(("Adele", "Hello")), {self.ONE: "track01.flac"})

    def peer(self, label, remote):
        """sockseek's line for what it got: the peer's file the search brought (soulseek.sources)."""
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write(f"[001] SongJob: succeeded: {label}: somepeer\\{remote}\n")

    def test_accents_written_or_not_are_the_same_word(self):
        tsv(self.d, "to-buy.tsv", ["Shawn Mendes - Señorita", self.ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "Shawn Mendes", "Señorita", 1], [self.ONE, "Shawn Mendes", "Senorita", 0])
        self.peer("Shawn Mendes - Senorita", "Music\\Shawn Mendes\\Shawn Mendes - Senorita.mp3")
        p = song(self.slsk, "Shawn Mendes - Senorita.mp3")
        index(self.slsk, (p, "Shawn Mendes", "Senorita"))
        self.assertEqual(self.record(("Shawn Mendes", "Senorita")), {self.ONE: "Shawn Mendes - Senorita.mp3"})
        self.assertEqual(self.thrown, [])
        self.assertTrue(soulseek.named_on("RÜFÜS DU SOL", ["Rufus Du Sol - Innerbloom.flac"]))
        self.assertTrue(soulseek.titled("Señorita", ["Senorita.mp3"]))
        self.assertEqual(soulseek.words("Señorita"), {"senorita"})

    def test_an_accented_artist_found_by_the_title_alone(self):
        tsv(self.d, "to-buy.tsv", ["Rosalía - Despechá", self.ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "Rosalía", "Despechá", 1], [self.ONE, "", "Despechá", 0])
        self.peer("Despechá", "Music\\Rosalia\\Motomami\\05 Despechá.flac")
        p = song(self.slsk, "Despechá.flac")
        index(self.slsk, (p, "", "Despechá"))
        self.assertEqual(self.record(("Rosalia", "Despechá")), {self.ONE: "Despechá.flac"})
        self.assertEqual(self.thrown, [])
        self.assertFalse(soulseek.named_on("Calvin Harris", ["Calvin Klein - Hello.mp3"]))

    def test_a_title_with_no_word_to_read_is_not_thrown_back_for_it(self):
        """"童話" searched the other way round: nothing to check its title by, so the other checks decide."""
        tsv(self.d, "to-buy.tsv", ["Mili - 童話", self.ONE, "", ""])
        tsv(self.d, soulseek.SEARCHED, [self.ONE, "Mili", "童話", 1], [self.ONE, "童話", "Mili", 0])
        p = song(self.slsk, "track01.flac")
        index(self.slsk, (p, "童話", "Mili"))
        self.assertEqual(self.record(("Mili", "童話")), {self.ONE: "track01.flac"})
        self.assertEqual(self.thrown, [])

    def test_an_artist_ending_in_one_letter_is_not_joined_to_the_title(self):
        import audio
        p = song(self.slsk, "x.mp3")
        with mock.patch.object(audio, "fake", return_value=""), mock.patch.object(soulseek, "damaged", return_value=False), \
                mock.patch.object(soulseek, "inside", return_value=(185.0, "Lil Nas X", "Montero")):
            self.assertEqual(soulseek.judge(p, "Lil Nas X - Montero", 185.0), "")
        self.assertIn("montero", soulseek._seen(("Lil Nas X", "Montero")))

    def test_what_a_search_found_is_put_down_to_the_song_that_run_searched(self):
        """Adele's Hello was searched by its title alone before; now Search now runs for Lionel's Hello by its title:
        a miss of "Hello" is Lionel's, never Adele's (her next try isn't put off by a search she wasn't in)."""
        tsv(self.d, "to-buy.tsv", ["adele - Hello", self.ONE, "", "185"], ["lionel - Hello", self.TWO, "", "185"])
        searchname.save(self.d, self.ONE, "Adele", "Hello")
        searchname.save(self.d, self.TWO, "Lionel Richie", "Hello")
        tsv(self.d, soulseek.ALSO, [self.ONE, "", "Hello", int(time.time())], [self.TWO, "", "Hello", int(time.time())])
        tsv(self.d, soulseek.SEARCHED, [self.TWO, "Lionel Richie", "Hello", 1], [self.TWO, "", "Hello", 0])
        with open(os.path.join(self.d, "soulseek-pass.log"), "w") as f:
            f.write("[info] [jobs] [1] SongJob: failed [NoSuitableFileFound]: Hello\n")
        self.assertEqual(set(soulseek.outcomes(self.d, "soulseek-pass.log")), {self.TWO})
        self.assertEqual({k for k, _, _ in soulseek.run_asked(self.d)}, {self.TWO})


class Pass(unittest.TestCase):
    """The pass going now is what soulseek.sh says it is (a Fast run has no lossless pass at all)."""
    LINK, NAME = "https://soundcloud.com/budigod/kpop", "budigod - Eric Reprid - KPOP"

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        tsv(self.d, "to-buy.tsv", [self.NAME, self.LINK, "", "185"])
        searchname.save(self.d, self.LINK, "Eric Reprid", "KPOP")
        searchname.ask(self.d, self.LINK)
        os.replace(os.path.join(self.d, searchname.QUEUE), os.path.join(self.d, searchname.RUNNING))
        with open(os.path.join(self.d, ".running"), "w") as f:
            f.write(str(os.getpid()))

    def mp3(self):
        return searchname.status(self.d)[self.LINK]["mp3"]

    def test_the_page_says_the_pass_the_run_says(self):
        self.assertFalse(self.mp3())
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("mp3\n")
        self.assertTrue(self.mp3())  # (Fast: no lossless log at all)
        with open(os.path.join(self.d, searchname.PASS), "w") as f:
            f.write("lossless\n")
        with open(os.path.join(self.d, "soulseek-lossless.log"), "w") as f:
            f.write("")  # an earlier run's, newer than this request
        self.assertFalse(self.mp3())
        self.assertIn(searchname.PASS, searchname.INPUTS)

    def test_the_run_writes_its_pass_and_takes_it_away_at_the_end(self):
        with open(os.path.join(HERE, "soulseek.sh")) as f:
            sh = f.read()
        self.assertLess(sh.index('echo lossless >"$DIR/.soulseek-pass"'), sh.index("lossless pass: $(pass"))
        self.assertLess(sh.index('echo mp3 >"$DIR/.soulseek-pass"'), sh.index("320 MP3 pass: $(pass"))
        self.assertIn('rm -f "$CONF" "$DIR/.soulseek-pass"', sh)

    def test_the_lossless_passs_searches_are_kept_before_the_next_ones_are_written(self):
        with open(os.path.join(HERE, "soulseek.sh")) as f:
            sh = f.read()
        kept = sh.index('cp "$DIR/soulseek-searched.tsv" "$DIR/soulseek-lossless.tsv"')
        self.assertLess(sh.index("lossless pass: $(pass"), kept)
        self.assertLess(kept, sh.index("\n    prep\n", kept))


class FreeRow(unittest.TestCase):
    def test_a_song_with_a_free_link_stays_on_free_links_while_searched(self):
        free = "https://hypeddit.com/x/free"
        for c in ("queued", "waiting", "searching"):
            self.assertEqual(app.custom_group({"state": c}, "missing", "", False, free), ("missing", ""))
            self.assertEqual(app.custom_group({"state": c}, "missing", "", False, ""), ("queued", ""))


class Ignored(unittest.TestCase):
    def test_the_search_records_are_never_committed(self):
        for f in ("soulseek-searched.tsv", "soulseek-searched.tsv.tmp", "soulseek-also.tsv", ".searchname.lock",
                  "soulseek-asked.json.ab12", "soulseek-names.tsv.ab12", ".soulseek-pass", soulseek.GONE,
                  soulseek.GONE + ".tmp", "soulseek-lossless.tsv", soulseek.BEFORE, soulseek.PARTWAY,
                  soulseek.PARTWAY + ".tmp"):
            r = subprocess.run(["git", "-C", HERE, "check-ignore", "-q", "--no-index", f])
            self.assertEqual(r.returncode, 0, f)


class UsbSongs(unittest.TestCase):
    """The song list of another USB is read once a while, not again on every key typed in its search."""
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir, self.vols = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "Volumes")
        os.makedirs(self.dir)
        self.stick = os.path.join(self.vols, "Friend")
        for i in range(3):
            os.makedirs(os.path.join(self.stick, "House"), exist_ok=True)
            with open(os.path.join(self.stick, "House", f"Artist {i} - Song {i}.mp3"), "wb") as f:
                f.write(b"ID3" + b"\0" * 3000)
        for p in (mock.patch.dict(os.environ, {"VOLUMES": self.vols}), mock.patch.object(friend, "SPARE", 0),
                  mock.patch.dict(friend._songs, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.reads = mock.patch.object(friend, "offer", wraps=friend.offer)
        self.offer = self.reads.start()
        self.addCleanup(self.reads.stop)

    def test_typing_a_search_reads_the_usb_once(self):
        for q in ("a", "ar", "art", "artist 1"):
            friend.songs(self.dir, "Friend", q)
        self.assertEqual(self.offer.call_count, 1)
        self.assertEqual([t["name"] for t in friend.songs(self.dir, "Friend", "song 2")["songs"]], ["Artist 2 - Song 2"])

    def test_it_is_read_again_later_and_at_each_look_at_whats_plugged_in(self):
        friend.songs(self.dir, "Friend")
        with open(os.path.join(self.stick, "House", "New - One.mp3"), "wb") as f:
            f.write(b"ID3" + b"\0" * 3000)
        self.assertEqual(friend.songs(self.dir, "Friend")["total"], 3)  # (kept a short while)
        friend.scan(self.dir, self.tmp)
        self.assertEqual(friend.songs(self.dir, "Friend")["total"], 4)
        with mock.patch.object(friend, "SONGS_KEEP", 0):
            os.remove(os.path.join(self.stick, "House", "New - One.mp3"))
            self.assertEqual(friend.songs(self.dir, "Friend")["total"], 3)

    def test_another_usb_under_the_same_name_is_read_afresh(self):
        friend.songs(self.dir, "Friend")
        shutil.rmtree(self.stick)
        os.makedirs(os.path.join(self.stick, "Trap"))
        with open(os.path.join(self.stick, "Trap", "Other - Thing.mp3"), "wb") as f:
            f.write(b"ID3" + b"\0" * 3000)
        self.assertEqual([t["name"] for t in friend.songs(self.dir, "Friend")["songs"]], ["Other - Thing"])


@unittest.skipUnless(shutil.which("node"), "needs node")
class UsbSongsPage(unittest.TestCase):
    """dj.html's own songsOf, lookSongs and allSongs, run in node with a stand-in for the app."""
    def run_js(self, body):
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        code = page[page.index("async function songsOf("):page.index("async function lookUsbs(")]
        js = r"""
let tunes = null, tunesKey = '', songSess = 0, asked = [], draws = 0;
const draw = () => { draws++; };
const total = 2500;
let hold = null;
globalThis.fetch = async url => {
  const q = new URLSearchParams(url.split('?')[1]); asked.push(Object.fromEntries(q));
  const from = +q.get('from'), n = +q.get('n') || total, songs = [];
  for (let i = from; i < Math.min(total, from + Math.min(n, 1000)); i++) songs.push({ id: 'u' + q.get('usb') + i, name: 's' + i, mb: 1 });
  const r = { total, mb: total, songs, ...(q.get('ids') === '1' ? { ids: [['u' + q.get('usb'), 1, false]] } : {}) };
  if (hold) await hold;
  return { ok: true, json: async () => r };
};
""" + code + body
        r = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout)

    def test_show_more_asks_for_the_next_songs_and_adds_them(self):
        got = self.run_js(r"""
(async () => {
  tunesKey = 'K';
  await lookSongs('A', false, 'x', 'K', 0);
  for (let i = 0; i < 24; i++) await lookSongs('A', false, 'x', 'K', tunes.songs.length);
  console.log(JSON.stringify({ n: tunes.songs.length, last: tunes.songs[tunes.songs.length - 1].name,
    from: asked.map(a => +a.from).slice(0, 3), q: asked[0].q, n100: asked.every(a => a.n === '100') }));
})();""")
        self.assertEqual(got, {"n": 2500, "last": "s2499", "from": [0, 100, 200], "q": "x", "n100": True})

    def test_an_answer_for_another_list_is_dropped(self):
        got = self.run_js(r"""
(async () => {
  tunesKey = 'K';
  await lookSongs('A', false, '', 'K', 0);
  await lookSongs('A', false, '', 'K', 50);  // (the list isn't 50 long: not added)
  tunesKey = 'K2';
  await lookSongs('A', false, '', 'K', 100);  // (searched again meanwhile)
  console.log(JSON.stringify({ n: tunes.songs.length }));
})();""")
        self.assertEqual(got, {"n": 100})

    def test_every_ask_uses_the_search_its_list_was_made_from(self):
        """Typed during the search's pause: Show more and Select all still ask with the words of the list shown."""
        with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
            page = f.read()
        body = page[page.index("const key = [u.usb, u.songs, find"):page.index("const one = [...tickedSongs]")]
        for call in ("lookSongs(u.usb, all, find, key, 0)", "lookSongs(u.usb, all, find, key, page.songs.length)",
                     "allSongs(u.usb, all, find,"):
            self.assertIn(call, body)
        self.assertNotRegex(body, r"(lookSongs|allSongs)\([^)]*songFind")

    def test_select_all_for_a_usb_closed_meanwhile_ticks_nothing(self):
        got = self.run_js(r"""
(async () => {
  let open = 'A';
  let release; hold = new Promise(r => { release = r; });
  const pending = allSongs('A', false, '', () => open === 'A');
  songSess++; open = 'B';  // closed A, opened B while A's answer was on its way
  release();
  const stale = await pending;
  hold = null;
  const fresh = await allSongs('B', false, '', () => open === 'B');
  console.log(JSON.stringify({ stale, fresh: fresh.ids }));
})();""")
        self.assertEqual(got, {"stale": None, "fresh": [["uB", 1, False]]})


class Genres(unittest.TestCase):
    def g(self):
        return {"list": ["Riddim", "Bass House", "Pop", "Hip Hop"], "songs": {}, "also": {}, "was": {}, "words": {}}

    def test_a_word_of_dashes_alone_is_refused_and_never_matches_an_empty_label(self):
        g = self.g()
        for w in ("-", "--", "_", "- , pop"):
            self.assertEqual(genres.set_words(g, "Pop", w), "Each word needs a letter or a number.", w)
        self.assertEqual(g["words"], {})
        t = genres.lookup(g["list"], words={"Pop": ["-"]})  # (an older genres.json)
        self.assertIsNone(genres.match("", t))
        self.assertEqual(genres.decide({"tag_genre": "", "sc_genre": "Bass House"}, g, t), (["Bass House"], "SoundCloud"))

    def test_your_spelling_wins_in_the_title_too(self):
        g = self.g()
        self.assertIsNone(genres.set_words(g, "Riddim", "basshouse"))
        self.assertEqual(genres.decide({"title": "Song (Bass House Remix)"}, g), (["Riddim"], "the title"))
        self.assertEqual(genres.decide({"sc_genre": "Bass House"}, g), (["Riddim"], "SoundCloud"))

    def test_a_label_you_typed_whole_is_yours_before_it_is_split(self):
        g = self.g()
        self.assertIsNone(genres.set_words(g, "Pop", "Hip-Hop/Rap"))
        self.assertEqual(genres.decide({"tag_genre": "Hip-Hop/Rap"}, g), (["Pop"], "the file"))
        self.assertEqual(genres.decide({"tag_genre": "Hip-Hop/Trap"}, g), (["Hip Hop"], "the file"))

    def test_words_are_counted_as_they_are_kept(self):
        g = self.g()
        ten = ",".join(chr(97 + i) * 39 for i in range(10))  # 399 typed, 408 as kept ("a, b")
        self.assertEqual(genres.set_words(g, "Pop", ten), "Up to 20 words, each under 40 letters.")
        nine = ",".join(chr(97 + i) * 39 for i in range(9))
        self.assertIsNone(genres.set_words(g, "Pop", nine))
        self.assertIsNone(genres.rename(g, "Pop", "Pop Music"))


if __name__ == "__main__":
    unittest.main()
