"""Fixes from Codex's look at the search fix (#173): names written joined or apart (never
initials), songs found the other way round, misses put down to the name searched, and the other USB's song list (dj.html, friend.py):

    python3 -m unittest test_codex_search2

Temp folders only: VOLUMES points into one, nothing under /Volumes is read or written, and no search runs."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import friend, searchname, soulseek
from test_searchname import index, song, tsv

HERE = os.path.dirname(os.path.abspath(__file__))
ONE = "https://soundcloud.com/a/one"


def setUpModule():  # no song is fetched to be listened to in here (test_streamheard.py)
    p = mock.patch.object(soulseek.streamheard, "of", return_value=None)
    p.start()
    unittest.addModuleCleanup(p.stop)


def page():
    with open(os.path.join(HERE, "dj.html"), encoding="utf-8") as f:
        return f.read()


class Spelled(unittest.TestCase):
    """A name written joined in one place and apart in the other is the same name; every word is still needed."""
    def test_joined_or_apart_is_the_same_name(self):
        self.assertTrue(soulseek.named_on("Daft Punk", ["DaftPunk"]))
        self.assertTrue(soulseek.named_on("DJ Snake", ["Music/DJSnake - Taki Taki.mp3"]))
        self.assertTrue(soulseek.named_on("DJSnake", ["Music/DJ Snake - Taki Taki.mp3"]))
        self.assertTrue(soulseek.titled("Hip Hop", ["HipHop.mp3"]))
        self.assertTrue(soulseek.titled("HipHop", ["Hip Hop.mp3"]))

    def test_initials_are_never_a_name(self):
        """Initials match by chance far more often than they are the artist: never counted."""
        self.assertFalse(soulseek.named_on("Nightmares On Wax", ["Now That's What I Call Music/01 - Track.mp3"]))
        self.assertFalse(soulseek.named_on("mgk", ["Music/Gipsy Kings/Volare.mp3"]))
        self.assertFalse(soulseek.titled("Best Day Ever", ["BDE Bonus.mp3"]))
        self.assertFalse(soulseek.named_on("ABC", ["Shared/Albums/Big Collection/Track.mp3"]))
        self.assertFalse(soulseek.named_on("Swedish House Mafia", ["SHM - Greyhound.mp3"]))
        self.assertFalse(soulseek.named_on("Vindata, J.E.N.N.Y, ZDX",
                                           ["/Ian Asher/Jenny (I Wanna Ruin Our Friendship)/01 Jenny.flac"]))
        self.assertTrue(soulseek.named_on("Vindata, J.E.N.N.Y, ZDX", ["Music/Vindata - Up.flac"]))

    def test_still_every_word(self):
        self.assertFalse(soulseek.named_on("Daft Punk", ["Daft Gang - One.mp3"]))
        self.assertFalse(soulseek.named_on("Lil Nas X", ["Lil Nas", "Montero"]))
        self.assertFalse(soulseek.named_on("Calvin Harris", ["Calvin Klein - Hello.mp3"]))
        self.assertFalse(soulseek.titled("Snake Dance", ["DJ Snake - Taki Taki.mp3"]))
        self.assertTrue(soulseek.named_on("RÜFÜS DU SOL", ["Rufus Du Sol - Innerbloom.flac"]))
        self.assertTrue(soulseek.titled("Señorita", ["Senorita.mp3"]))


class Record(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.slsk = os.path.join(self.d, "music")
        os.mkdir(self.slsk)
        self.thrown = []

    def record(self, tags):
        stand = [mock.patch.object(soulseek, "check_all"), mock.patch.object(soulseek, "strays"),
                 mock.patch.object(soulseek, "suspects", return_value={}),
                 mock.patch.object(soulseek, "inside", return_value=(185.0, *tags)),
                 mock.patch.object(soulseek, "throw_back", lambda *a, **k: self.thrown.append(a[4]) or True),
                 mock.patch.object(soulseek, "judge", return_value="")]
        for s in stand:
            s.start()
        try:
            soulseek.record(self.d, self.slsk)
        finally:
            for s in stand:
                s.stop()
        return {g[0]: os.path.basename(g[2]) for g in soulseek.load_got(self.d)}

    def peer(self, label, remote):
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write(f"[001] SongJob: succeeded: {label}: somepeer\\{remote}\n")

    def test_found_by_its_title_with_the_artist_written_joined(self):
        tsv(self.d, "to-buy.tsv", ["DJ Snake - Taki Taki", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "DJ Snake", "Taki Taki", 1], [ONE, "", "Taki Taki", 0])
        self.peer("Taki Taki", "Music\\DJSnake - Taki Taki.mp3")
        p = song(self.slsk, "Taki Taki.mp3")
        index(self.slsk, (p, "", "Taki Taki"))
        self.assertEqual(self.record(("", "")), {ONE: "Taki Taki.mp3"})
        self.assertEqual(self.thrown, [])

    def test_the_remix_maker_written_joined_is_named_on_it(self):
        tsv(self.d, "to-buy.tsv", ["Britney Spears - Toxic (DJ Snake Remix)", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "Britney Spears", "Toxic (DJ Snake Remix)", 1], [ONE, "DJ Snake", "Toxic", 0])
        self.peer("DJ Snake - Toxic", "Music\\Toxic (DJSnake Remix).mp3")
        p = song(self.slsk, "Toxic.mp3")
        index(self.slsk, (p, "DJ Snake", "Toxic"))
        self.assertEqual(self.record(("", "")), {ONE: "Toxic.mp3"})
        self.assertEqual(self.thrown, [])

    def test_the_remix_maker_must_still_be_on_it(self):
        tsv(self.d, "to-buy.tsv", ["Britney Spears - Toxic (DJ Snake Remix)", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "Britney Spears", "Toxic (DJ Snake Remix)", 1], [ONE, "DJ Snake", "Toxic", 0])
        self.peer("DJ Snake - Toxic", "Music\\Britney Spears - Toxic.mp3")
        p = song(self.slsk, "Toxic.mp3")
        index(self.slsk, (p, "DJ Snake", "Toxic"))
        self.assertEqual(self.record(("", "")), {})
        self.assertEqual(self.thrown, ["DJ Snake isn't named on it"])

    def test_the_other_way_round_with_a_word_shared_by_artist_and_title(self):
        """"DJ Snake - Snake Dance" searched as "Snake Dance - DJ Snake": the shared "snake" doesn't skip the check."""
        tsv(self.d, "to-buy.tsv", ["dj snake - Snake Dance", ONE, "", ""])
        tsv(self.d, soulseek.SEARCHED, [ONE, "DJ Snake", "Snake Dance", 1], [ONE, "Snake Dance", "DJ Snake", 0])
        p = song(self.slsk, "track01.flac")
        index(self.slsk, (p, "Snake Dance", "DJ Snake"))
        self.assertEqual(self.record(("DJ Snake", "Taki Taki")), {})
        self.assertEqual(self.thrown, ["Snake Dance isn't named on it"])
        p = song(self.slsk, "track01.flac")
        self.assertEqual(self.record(("DJ Snake", "Snake Dance")), {ONE: "track01.flac"})


class Missed(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def test_a_miss_is_put_down_to_the_name_searched_not_one_given_since(self):
        tsv(self.d, "to-buy.tsv", ["old - Name", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "Old", "Name", 1])
        with open(os.path.join(self.d, "soulseek-run.log"), "w") as f:
            f.write("[001] SongJob: failed [No search results]: Old - Name\n")
        searchname.save(self.d, ONE, "New", "Name")  # renamed while the run went on
        soulseek.missed(self.d, self.d)
        got = soulseek.load_missed(self.d)
        self.assertEqual(got[ONE][:2], ("Old - Name", 1))
        self.assertTrue(soulseek.due(got[ONE], "New - Name", time.time()))  # (the new name gets its own look now)


class UsbSongs(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir, self.vols = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "Volumes")
        os.makedirs(self.dir)
        for vol in ("Friend", "Other"):
            os.makedirs(os.path.join(self.vols, vol, "House"))
            for i in range(3):
                with open(os.path.join(self.vols, vol, "House", f"Artist {i} - Song {i}.mp3"), "wb") as f:
                    f.write(b"ID3" + b"\0" * 3000)
        for p in (mock.patch.dict(os.environ, {"VOLUMES": self.vols}), mock.patch.object(friend, "SPARE", 0),
                  mock.patch.dict(friend._songs, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_page_says_which_reading_it_is_from(self):
        with mock.patch.object(friend, "volumes", lambda d="": ["Friend"]):
            a = friend.songs(self.dir, "Friend", n=1)
            self.assertEqual(friend.songs(self.dir, "Friend", start=1, n=1)["snap"], a["snap"])
            with open(os.path.join(self.vols, "Friend", "House", "Aaa - First.mp3"), "wb") as f:
                f.write(b"ID3" + b"\0" * 3000)
            friend.songs_on(self.dir, "Friend", fresh=True)
            self.assertNotEqual(friend.songs(self.dir, "Friend", start=1, n=1)["snap"], a["snap"])

    def test_a_look_at_whats_plugged_in_lets_go_of_old_and_gone_usbs(self):
        with mock.patch.object(friend, "volumes", lambda d="": ["Friend", "Other"]):
            friend.scan(self.dir, self.tmp)
        self.assertEqual(len(friend._songs), 2)
        with mock.patch.object(friend, "volumes", lambda d="": ["Friend"]):
            friend.scan(self.dir, self.tmp)
        self.assertEqual([k[1] for k in friend._songs], [os.path.join(self.vols, "Friend")])
        friend._songs[("elsewhere", "x", 0, 0)] = (time.time() - friend.SONGS_KEEP - 1, [])
        with mock.patch.object(friend, "volumes", lambda d="": ["Friend"]):
            friend.scan(self.dir, self.tmp)
        self.assertNotIn(("elsewhere", "x", 0, 0), friend._songs)


@unittest.skipUnless(shutil.which("node"), "needs node")
class UsbSongsPage(unittest.TestCase):
    def run_js(self, body):
        s = page()
        code = s[s.index("async function songsOf("):s.index("async function lookUsbs(")]
        js = r"""
let tunes = null, tunesKey = '', songSess = 0, asked = [], draws = 0, snap = 'a', names = null;
const draw = () => { draws++; };
globalThis.fetch = async url => {
  const q = new URLSearchParams(url.split('?')[1]); asked.push(Object.fromEntries(q));
  const from = +q.get('from'), n = +q.get('n'), all = names || [...Array(300).keys()].map(i => 's' + i);
  const songs = all.slice(from, from + n).map(name => ({ id: name, name, mb: 1 }));
  return { ok: true, json: async () => ({ total: all.length, mb: all.length, songs, snap }) };
};
""" + code + body
        r = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout)

    def test_show_more_after_the_usb_was_read_again_starts_the_list_afresh(self):
        got = self.run_js(r"""
(async () => {
  tunesKey = 'K';
  await lookSongs('A', false, '', 'K', 0);
  names = ['new', ...[...Array(300).keys()].map(i => 's' + i)]; snap = 'b';  // a song came in at the top
  await lookSongs('A', false, '', 'K', 100);
  const ids = tunes.songs.map(t => t.id);
  console.log(JSON.stringify({ n: ids.length, twice: ids.length - new Set(ids).size, s99: ids.includes('s99'),
    first: ids[0], last: asked[asked.length - 1] }));
})();""")
        self.assertEqual(got["n"], 200)
        self.assertEqual((got["twice"], got["s99"], got["first"]), (0, True, "new"))
        self.assertEqual((got["last"]["from"], got["last"]["n"]), ("0", "200"))

    def test_select_all_checks_the_search_as_it_is_now(self):
        s = page()
        body = s[s.index("const key = [u.usb, u.songs, find"):s.index("const one = [...tickedSongs]")]
        self.assertIn("const nowSel = () => [openUsb, songFind.trim().toLowerCase(),", body)
        self.assertIn("allSongs(u.usb, all, find, () => nowSel() === selKey)", body)


if __name__ == "__main__":
    unittest.main()
