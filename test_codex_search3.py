"""Fixes from Codex's look at #176: a remix's maker written joined in the file's name is the same version (judge()),
names written joined match either way round however many words, the USB song list keeps its length past 1,000
songs when the USB is read again (dj.html), and the last USB taken out lets go of its songs (friend.py):

    python3 -m unittest test_codex_search3

Temp folders only: VOLUMES points into one, nothing under /Volumes is read or written, and no search runs."""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import audio, friend, soulseek
import test_codex_search2 as t2
from test_codex_search2 import ONE, page
from test_searchname import index, song, tsv


def setUpModule():  # no song is fetched to be listened to in here (test_streamheard.py)
    p = mock.patch.object(soulseek.streamheard, "of", return_value=None)
    p.start()
    unittest.addModuleCleanup(p.stop)


class Joined(unittest.TestCase):
    """Written joined in one and apart in the other, whichever side and however many words; never initials."""
    def test_either_way_round(self):
        self.assertTrue(soulseek.named_on("Swedish House Mafia", ["SwedishHouseMafia - One.mp3"]))
        self.assertTrue(soulseek.named_on("SwedishHouseMafia", ["Music/Swedish House Mafia - One.mp3"]))
        self.assertTrue(soulseek.titled("In The End", ["InTheEnd.mp3"]))
        self.assertTrue(soulseek.titled("Heart Beat Song", ["HeartBeatSong.mp3"]))
        self.assertTrue(soulseek.titled("HeartBeatSong", ["Heart Beat Song.mp3"]))

    def test_never_split_across_other_words(self):
        """A run of words in the file joined only when each has 4 letters or more: the word "Together" isn't in
        "How To Get Her Back", nor "Somebody" in "So Me Body"."""
        self.assertFalse(soulseek.titled("Together", ["I Want To Get Her Back.mp3"]))
        self.assertFalse(soulseek.titled("Together", ["Artist - To Get Her.mp3"]))
        self.assertFalse(soulseek.titled("Somebody", ["So Me Body.mp3"]))
        self.assertFalse(soulseek.titled("Notoriety", ["No To Riety.mp3"]))
        self.assertFalse(soulseek.titled("Indecent", ["In De Cent.mp3"]))
        self.assertFalse(soulseek.named_on("Madeon", ["Ma De On - x.mp3"]))
        self.assertFalse(soulseek.named_on("Odesza", ["Music/Od Es Za/x.mp3"]))
        self.assertFalse(soulseek.named_on("Kaytranada", ["Kay Tra Nada - x.mp3"]))

    def test_whats_written_inside_never_joins_three_words(self):
        """judge(): a file tagged "Some Band - How To Get Her Back" is another song than "Artist - Together"."""
        d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        p = song(d, "x.mp3")
        with mock.patch.object(soulseek, "inside", return_value=(190.0, "Some Band", "How To Get Her Back")), \
                mock.patch.object(soulseek, "damaged", return_value=False):
            self.assertTrue(soulseek.judge(p, "Artist - Together", 185, "Music\\Some Band - How To Get Her Back.mp3",
                                           sound=False).startswith("inside it is another song"))
        self.assertFalse(soulseek.alike({"kaytranada"}, "Kaytranada", ["Kay Tra Nada", "Glowed Up"]))

    def test_still_never_initials_and_every_word(self):
        self.assertFalse(soulseek.named_on("Jenny", ["J.E.N.N.Y - Up.mp3"]))
        self.assertFalse(soulseek.named_on("SwedishHouseMafia", ["SHM - One.mp3"]))
        self.assertFalse(soulseek.named_on("SwedishHouseMafia", ["Swedish House - One.mp3"]))
        self.assertFalse(soulseek.titled("InTheEnd", ["In The Dark.mp3"]))


class Version(unittest.TestCase):
    """judge(), not stood in for: "(DJ Snake Remix)" and "(DJSnake Remix)" are one version."""
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.p = song(self.d, "Toxic.mp3")
        for p in (mock.patch.object(soulseek, "inside", return_value=(185.0, "", "")),
                  mock.patch.object(soulseek, "damaged", return_value=False)):
            p.start()
            self.addCleanup(p.stop)

    def judge(self, name, remote):
        return soulseek.judge(self.p, name, 185, remote, sound=False)

    def test_the_maker_written_joined_is_the_same_version(self):
        self.assertEqual(self.judge("Britney Spears - Toxic (DJ Snake Remix)", "Music\\Toxic (DJSnake Remix).mp3"), "")
        self.assertEqual(self.judge("Britney Spears - Toxic (DJSnake Remix)", "Music\\Toxic (DJ Snake Remix).mp3"), "")
        self.assertEqual(self.judge("Avicii - Levels (Swedish House Mafia Remix)",
                                    "Music\\Levels (SwedishHouseMafia Remix).mp3"), "")

    def test_another_maker_is_still_another_version(self):
        self.assertTrue(self.judge("Britney Spears - Toxic (Kryd Remix)", "Music\\Toxic (DJSnake Remix).mp3")
                        .startswith("another version"))
        self.assertTrue(self.judge("Britney Spears - Toxic (DJ Snake Remix)", "Music\\Toxic (DJ Mustard Remix).mp3")
                        .startswith("another version"))
        # (edit words joined say nothing about who made it)
        self.assertTrue(self.judge("Song - Toxic (Kryd RadioEdit Remix)", "Music\\Toxic (Other Radio Edit).mp3")
                        .startswith("another version"))


class RecordJudged(unittest.TestCase):
    """record() with the real judge(): the found-the-other-way download with the maker written joined is kept."""
    setUp, peer = t2.Record.setUp, t2.Record.peer

    def record(self, tags):
        stand = [mock.patch.object(soulseek, "check_all"), mock.patch.object(soulseek, "strays"),
                 mock.patch.object(soulseek, "suspects", return_value={}),
                 mock.patch.object(soulseek, "inside", return_value=(185.0, *tags)),
                 mock.patch.object(soulseek, "damaged", return_value=False),
                 mock.patch.object(audio, "fake", return_value=""),
                 mock.patch.object(soulseek, "throw_back", lambda *a, **k: self.thrown.append(a[4]) or True)]
        for s in stand:
            s.start()
        try:
            soulseek.record(self.d, self.slsk)
        finally:
            for s in stand:
                s.stop()
        return {g[0]: os.path.basename(g[2]) for g in soulseek.load_got(self.d)}

    def test_the_remix_maker_written_joined_is_kept(self):
        tsv(self.d, "to-buy.tsv", ["Britney Spears - Toxic (DJ Snake Remix)", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "Britney Spears", "Toxic (DJ Snake Remix)", 1], [ONE, "DJ Snake", "Toxic", 0])
        self.peer("DJ Snake - Toxic", "Music\\Toxic (DJSnake Remix).mp3")
        p = song(self.slsk, "Toxic.mp3")
        index(self.slsk, (p, "DJ Snake", "Toxic"))
        self.assertEqual(self.record(("", "")), {ONE: "Toxic.mp3"})
        self.assertEqual(self.thrown, [])

    def test_another_makers_remix_is_still_thrown_back(self):
        tsv(self.d, "to-buy.tsv", ["Britney Spears - Toxic (DJ Snake Remix)", ONE, "", "185"])
        tsv(self.d, soulseek.SEARCHED, [ONE, "Britney Spears", "Toxic (DJ Snake Remix)", 1], [ONE, "DJ Snake", "Toxic", 0])
        self.peer("DJ Snake - Toxic", "Music\\Toxic (Kryd Remix).mp3")
        p = song(self.slsk, "Toxic.mp3")
        index(self.slsk, (p, "DJ Snake", "Toxic"))
        self.assertEqual(self.record(("", "")), {})
        self.assertEqual(self.thrown, ["another version: Toxic (Kryd Remix)"])


class LastUsbOut(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir, self.vols = os.path.join(self.tmp, "app"), os.path.join(self.tmp, "Volumes")
        os.makedirs(self.dir)
        os.makedirs(os.path.join(self.vols, "Friend", "House"))
        with open(os.path.join(self.vols, "Friend", "House", "Artist - Song.mp3"), "wb") as f:
            f.write(b"ID3" + b"\0" * 3000)
        for p in (mock.patch.dict(os.environ, {"VOLUMES": self.vols}), mock.patch.object(friend, "SPARE", 0),
                  mock.patch.dict(friend._songs, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_the_last_usb_taken_out_lets_go_of_its_songs(self):
        with mock.patch.object(friend, "volumes", lambda d="": ["Friend"]):
            friend.scan(self.dir, self.tmp)
        self.assertEqual(len(friend._songs), 1)
        with mock.patch.object(friend, "volumes", lambda d="": []):
            friend.scan(self.dir, self.tmp)
        self.assertEqual(friend._songs, {})

    def test_old_lists_go_with_no_usb_plugged_in(self):
        friend._songs[("elsewhere", "x", 0, 0)] = (time.time() - friend.SONGS_KEEP - 1, [])
        with mock.patch.object(friend, "volumes", lambda d="": []):
            friend.scan(self.dir, self.tmp)
        self.assertEqual(friend._songs, {})


@unittest.skipUnless(shutil.which("node"), "needs node")
class LongUsbList(unittest.TestCase):
    """2,000 songs shown, the USB read again, "Show 100 more": 2,100 shown, none twice, none skipped."""
    def test_show_more_past_1000_keeps_every_song_shown(self):
        s = page()
        code = s[s.index("async function songsOf("):s.index("async function lookUsbs(")]
        js = r"""
let tunes = null, tunesKey = '', songSess = 0, asked = [], snap = 'a', names = [...Array(3000).keys()].map(i => 's' + i);
const draw = () => {};
globalThis.fetch = async url => {
  const q = new URLSearchParams(url.split('?')[1]); asked.push(Object.fromEntries(q));
  const from = +q.get('from'), n = Math.min(+q.get('n'), 1000);  // (friend.songs gives 1,000 at most)
  const songs = names.slice(from, from + n).map(name => ({ id: name, name, mb: 1 }));
  return { ok: true, json: async () => ({ total: names.length, mb: names.length, songs, snap }) };
};
""" + code + r"""
(async () => {
  tunesKey = 'K';
  for (let from = 0; from < 2000; from += 100) await lookSongs('A', false, '', 'K', from);
  const before = tunes.songs.length;
  names = ['new', ...names]; snap = 'b';  // a song came in at the top
  await lookSongs('A', false, '', 'K', 2000);
  const ids = tunes.songs.map(t => t.id);
  console.log(JSON.stringify({ before, n: ids.length, twice: ids.length - new Set(ids).size, first: ids[0],
    s2098: ids.includes('s2098'), snap: tunes.snap }));
})();"""
        r = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        got = json.loads(r.stdout)
        self.assertEqual(got["before"], 2000)
        self.assertEqual((got["n"], got["twice"], got["first"], got["s2098"], got["snap"]), (2100, 0, "new", True, "b"))


if __name__ == "__main__":
    unittest.main()
