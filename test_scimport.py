"""SoundCloud to USB (scimport.py): a SoundCloud playlist becomes a playlist of its own, named as on SoundCloud and in
its order. A song already here is reused (never got twice), an unsure one waits for "Same song?", a re-read adds
and drops songs without touching a file, and the phone's asks come in through the cloud.

    python3 -m unittest test_scimport

Temp folders only: no USB, no /Volumes, no deck library, and the length check (afinfo) is replaced."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cloud, dj, freedl, scimport  # noqa: E402

SET = "https://soundcloud.com/dj-someone/sets/late-night"
A = "https://soundcloud.com/artist-a/first-song"
B = "https://soundcloud.com/artist-b/second-song"
C = "https://soundcloud.com/artist-c/third-song"
D = "https://soundcloud.com/artist-d/fourth-song"


def entry(url, id):
    return {"_type": "url", "url": url, "id": id}


def meta(url, id, uploader, title, secs):
    return {"id": id, "webpage_url": url, "title": title, "uploader": uploader, "duration": secs, "description": ""}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.music = os.path.join(self.d, "music")
        os.makedirs(os.path.join(self.music, "Spotify Liked Songs"))
        self.write("playlist.txt", "https://soundcloud.com/me/sets/jl\n")
        self.lengths = {}
        p = mock.patch.object(freedl.soulseek, "inside", side_effect=lambda f: self.lengths.get(f, (0.0, "", "")))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def text(self, name):
        try:
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def song(self, rel, secs):
        p = os.path.join(self.music, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x")
        with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:
            f.write(f"{rel}\t1\t1\t1\n")
        self.lengths[p] = (secs, "", "")
        return p

    def dumped(self, item, title, entries, metas=()):
        """The playlist's JSON as yt-dlp dumps it, and the details of its tracks (.import-more)."""
        self.write(f".import-{item['id']}.json", json.dumps({"_type": "playlist", "title": title, "entries": entries}))
        self.write(".import-more", "".join(json.dumps(m) + "\n" for m in metas))

    def to_buy(self):
        """tobuy.py, as sync.sh runs it on the tracks read, then scimport's step onto to-buy.tsv."""
        subprocess.run([sys.executable, os.path.join(HERE, "tobuy.py"), os.path.join(self.d, ".archive-have"),
                        os.path.join(self.d, ".import-buy.tsv")], input=self.text(".import-listing"), text=True,
                       check=True, cwd=self.d)
        return scimport.tobuy(self.d)


class Links(Base):
    def test_only_playlists(self):
        self.assertEqual(scimport.add(self.d, "https://open.spotify.com/playlist/x")[1], "Paste a SoundCloud playlist link.")
        self.assertEqual(scimport.add(self.d, A)[1], "That link is one song, not a playlist.")
        self.assertEqual(scimport.add(self.d, "https://m.soundcloud.com/me/sets/jl/?si=1")[1],
                         "That's the playlist you already sync.")
        item, err = scimport.add(self.d, "https://www.soundcloud.com/dj-someone/sets/late-night?si=abc#x")
        self.assertIsNone(err)
        self.assertEqual(item["url"], SET)
        again, _ = scimport.add(self.d, SET + "/")
        self.assertEqual(again["id"], item["id"])
        self.assertEqual(len(scimport.load(self.d)["imports"]), 1)
        self.assertTrue(scimport.remove(self.d, item["id"]))
        self.assertEqual(scimport.urls(self.d), [])


    def test_a_playlist_soundcloud_wont_show_says_so(self):
        item, _ = scimport.add(self.d, SET)
        scimport.read(self.d)  # (not read yet at this sync: still reading)
        self.assertEqual(scimport.status(self.d)[0]["state"], "reading")
        self.write(f".import-{item['id']}.json", "")  # (private, deleted or a wrong link: yt-dlp wrote nothing)
        scimport.read(self.d)
        st = scimport.status(self.d)[0]
        self.assertEqual(st["state"], "error")
        self.assertIn("didn't show", st["error"])

    def test_a_short_link_is_the_same_playlist(self):
        def read_as(item, real):
            self.write(f".import-{item['id']}.json", json.dumps({"_type": "playlist", "title": "Late Night",
                                                                 "webpage_url": real, "entries": [entry(A, "1")]}))
        short, _ = scimport.add(self.d, "https://on.soundcloud.com/AbC12")
        read_as(short, SET + "?si=x")
        scimport.read(self.d)
        self.assertEqual([i["url"] for i in scimport.load(self.d)["imports"]], [SET])
        self.assertEqual(scimport.add(self.d, SET)[0]["id"], short["id"])  # (the full link now: the same one)
        again, _ = scimport.add(self.d, "https://on.soundcloud.com/Zz9")  # (another short link to it: kept once)
        read_as(again, SET)
        scimport.read(self.d)
        self.assertEqual([i["id"] for i in scimport.load(self.d)["imports"]], [short["id"]])
        mine, _ = scimport.add(self.d, "https://on.soundcloud.com/Me1")  # (a short link to the one that syncs)
        read_as(mine, "https://soundcloud.com/me/sets/jl")
        scimport.read(self.d)
        st = {p["id"]: p for p in scimport.status(self.d)}[mine["id"]]
        self.assertEqual((st["state"], st["error"], st["N"]), ("error", "That's the playlist you already sync.", 0))


class Bring(Base):
    def setUp(self):
        super().setUp()
        self.item, _ = scimport.add(self.d, SET)
        # A was got for the synced playlist (Soulseek), B is the same song as a file already here under another
        # link, C is close but not certain (another length), D is nowhere yet.
        self.a = self.song("Artist A - First Song.aiff", 200)
        with open(os.path.join(self.d, "soulseek.tsv"), "w") as f:
            f.write(f"{A}\tArtist A - First Song\t{self.a}\n")
        self.b = self.song("Spotify Liked Songs/Artist B - Second Song.mp3", 181)
        self.c = self.song("Spotify Liked Songs/Artist C - Third Song.mp3", 236)
        title = "Late Night 🌙 / B2B"
        self.dumped(self.item, title, [entry(D, "4"), entry(B, "2"), entry(A, "1"), entry(C, "3"), entry(B, "2")],
                    [meta(B, "2", "Artist B", "Second Song", 180), meta(C, "3", "Artist C", "Third Song", 230),
                     meta(D, "4", "Artist D", "Fourth Song", 300)])
        self.title = title

    def sync(self):
        scimport.read(self.d)
        self.to_buy()
        freedl.have(self.d, self.music)
        scimport.settle(self.d, self.music, [])

    def test_reuses_what_is_here_and_gets_only_the_rest(self):
        before = sorted(os.listdir(self.music))
        self.sync()
        buy = self.text("to-buy.tsv")
        self.assertNotIn(A, buy)  # got already: never a second copy
        self.assertNotIn(B, buy)  # the same song here under another name: reused (library.tsv)
        self.assertIn(B, self.text("library.tsv"))
        self.assertIn(D, buy)  # nowhere: the one to get
        self.assertEqual(sorted(os.listdir(self.music)), before)
        # C is close, not certain: asked, and held from every download meanwhile
        self.assertIn(C, scimport.asking(self.d))
        self.assertEqual(scimport.held(self.d), {C})
        st = scimport.status(self.d)[0]
        self.assertEqual((st["n"], st["N"], st["coming"], st["unsure"], st["missing"], st["state"]), (2, 4, 1, 1, 0, "working"))

    def test_title_and_order_as_on_soundcloud(self):
        self.sync()
        lists = scimport.lists(self.d)
        self.assertEqual(list(lists), [self.title])  # emoji and "/" kept: each deck's export makes its own safe name
        self.assertEqual(lists[self.title]["rels"], ["Spotify Liked Songs/Artist B - Second Song.mp3", "Artist A - First Song.aiff"])

    def test_no_row_twice(self):
        scimport.read(self.d)
        self.write("to-buy.tsv", f"Artist D - Fourth Song\thttps://soundcloud.com/other/fourth-song\t\t300\n")
        self.to_buy()
        self.to_buy()
        buy = self.text("to-buy.tsv").splitlines()
        self.assertEqual(len([l for l in buy if l.lower().startswith("artist d - fourth song")]), 1)
        self.assertEqual(len(buy), len(set(l.split("\t")[1] for l in buy)))

    def test_reread_adds_and_drops_but_never_deletes(self):
        self.sync()
        files = sorted(os.listdir(self.music))
        # A left the SoundCloud playlist; E is new and its original is here by its exact name
        e_url = "https://soundcloud.com/artist-e/fifth-song"
        self.song("Artist E - Fifth Song.mp3", 190)
        self.write("archive.txt", "soundcloud 5\n")
        self.dumped(self.item, self.title, [entry(B, "2"), entry(e_url, "5")], [meta(e_url, "5", "Artist E", "Fifth Song", 190)])
        self.sync()
        rels = scimport.lists(self.d)[self.title]["rels"]
        self.assertEqual(rels, ["Spotify Liked Songs/Artist B - Second Song.mp3", "Artist E - Fifth Song.mp3"])
        self.assertTrue(os.path.isfile(self.a))  # off the playlist, still on the Mac
        self.assertEqual(sorted(os.listdir(self.music)), sorted(files + ["Artist E - Fifth Song.mp3"]))

    def test_a_failed_read_keeps_the_list(self):
        self.sync()
        self.write(f".import-{self.item['id']}.json", "")
        self.write(f".import-{self.item['id']}.json", "not json")
        scimport.read(self.d)
        item = scimport.load(self.d)["imports"][0]
        self.assertEqual(len(item["tracks"]), 4)
        self.assertTrue(item["error"])
        self.assertIn(self.title, scimport.lists(self.d))

    def test_no_guess_by_part_of_a_name(self):
        # its original's id is in the archive but two files carry the name: neither is taken
        self.write("archive.txt", "soundcloud 4\n")
        self.song("Artist D - Fourth Song.mp3", 300)
        self.song("Other/Artist D - Fourth Song.mp3", 300)
        scimport.read(self.d)
        scimport.settle(self.d, self.music, [])
        d = [t for t in scimport.load(self.d)["imports"][0]["tracks"] if t["url"] == D][0]
        self.assertEqual(d["rel"], "")


class BareLinks(Base):
    """SoundCloud lists some of a playlist's tracks by their id alone (an API link, no page link)."""
    API = "https://api-v2.soundcloud.com/tracks/5"
    E = "https://soundcloud.com/artist-e/fifth-song"

    def setUp(self):
        super().setUp()
        self.item, _ = scimport.add(self.d, SET)
        self.song("Artist E - Fifth Song.mp3", 190)
        self.write("archive.txt", "soundcloud 5\n")

    def rels(self):
        scimport.settle(self.d, self.music, [])
        return [t["rel"] for t in scimport.load(self.d)["imports"][0]["tracks"]]

    def test_one_got_already_is_known_by_the_names_kept(self):
        self.write("sc-names.json", json.dumps({self.E: {"id": "5", "title": "Fifth Song", "uploader": "Artist E", "secs": 190}}))
        self.dumped(self.item, "Late Night", [entry(self.API, "5")])
        ask, buy = scimport.read(self.d)
        self.assertEqual((ask, buy), ([], []))  # nothing to ask, nothing got a second time
        self.assertEqual(self.rels(), ["Artist E - Fifth Song.mp3"])
        self.assertEqual(scimport.status(self.d)[0]["state"], "done")

    def test_one_never_named_is_asked_about_then_matched(self):
        self.dumped(self.item, "Late Night", [entry(self.API, "5")])
        ask, buy = scimport.read(self.d)
        self.assertEqual((ask, buy), ([self.API], []))
        self.write(".import-more", json.dumps(meta(self.E, "5", "Artist E", "Fifth Song", 190)) + "\n")
        ask, buy = scimport.read(self.d)  # (sync.sh reads again with the answers)
        self.assertEqual((ask, buy), ([], []))
        self.assertEqual(self.rels(), ["Artist E - Fifth Song.mp3"])

    def test_one_soundcloud_wont_show_is_asked_once_a_day(self):
        self.dumped(self.item, "Late Night", [entry(self.API, "5")])
        self.assertEqual(scimport.read(self.d, now=900000)[0], [self.API])
        self.assertEqual(scimport.read(self.d, now=901000)[0], [])
        self.assertEqual(scimport.read(self.d, now=900000 + scimport.ASK_AGAIN)[0], [self.API])

    def test_the_same_track_both_ways_is_one(self):
        self.write("sc-names.json", json.dumps({self.E: {"id": "5", "title": "Fifth Song", "uploader": "Artist E", "secs": 190}}))
        self.dumped(self.item, "Late Night", [entry(self.API, "5"), entry(self.E, "5")])
        scimport.read(self.d)
        self.assertEqual(self.rels(), ["Artist E - Fifth Song.mp3"])

    OLD = "https://soundcloud.com/artist-e/fifth-song-old-link"

    def test_an_old_link_kept_never_stands_in_for_a_song_still_to_get(self):
        """The artist changed the track's link: the names kept still have the old one (they're never forgotten)."""
        self.write("archive.txt", "")
        self.write("sc-names.json", json.dumps({self.OLD: {"id": "5", "title": "Fifth Song", "uploader": "Artist E", "secs": 190}}))
        self.dumped(self.item, "Late Night", [entry(self.E, "5")])
        self.assertEqual(scimport.read(self.d)[0], [self.E])  # its own link, as SoundCloud lists it now
        self.dumped(self.item, "Late Night", [entry(self.API, "5")])
        self.assertEqual(scimport.read(self.d)[0], [self.API])  # by its id: SoundCloud says which link is right

    def test_of_two_links_kept_the_got_one_is_used(self):
        self.write("soulseek.tsv", f"{self.E}\tArtist E - Fifth Song\t{os.path.join(self.music, 'Artist E - Fifth Song.mp3')}\n")
        rec = {"id": "5", "title": "Fifth Song", "uploader": "Artist E", "secs": 190}
        for names in ({self.OLD: rec, self.E: rec}, {self.E: rec, self.OLD: rec}):
            self.write("sc-names.json", json.dumps(names))
            self.dumped(self.item, "Late Night", [entry(self.API, "5")])
            self.assertEqual(scimport.read(self.d), ([], []))
            self.assertEqual([t["url"] for t in scimport.load(self.d)["imports"][0]["tracks"]], [self.E])

    def test_a_damaged_names_file_only_means_asking(self):
        for text in ("", "{", "[1]", '{"x": 1}', '{"x": {"id": null}}'):
            self.write("sc-names.json", text)
            self.dumped(self.item, "Late Night", [entry(self.API, "5")])
            self.assertEqual(scimport.read(self.d, now=900000)[0] or [self.API], [self.API], text)
            self.assertEqual(len(scimport.load(self.d)["imports"][0]["tracks"]), 1, text)

    def test_it_keeps_its_place_in_the_set(self):
        self.song("Artist A - First Song.mp3", 200)
        self.song("Artist B - Second Song.mp3", 210)
        self.write("archive.txt", "soundcloud 1\nsoundcloud 5\nsoundcloud 2\n")
        self.write("sc-names.json", json.dumps({
            A: {"id": "1", "title": "First Song", "uploader": "Artist A", "secs": 200},
            self.E: {"id": "5", "title": "Fifth Song", "uploader": "Artist E", "secs": 190},
            B: {"id": "2", "title": "Second Song", "uploader": "Artist B", "secs": 210}}))
        self.dumped(self.item, "Late Night", [entry(B, "2"), entry(self.API, "5"), entry(A, "1")])
        scimport.read(self.d)
        self.assertEqual(self.rels(), ["Artist B - Second Song.mp3", "Artist E - Fifth Song.mp3", "Artist A - First Song.mp3"])

    def test_one_soundcloud_wont_show_never_holds_up_a_new_song(self):
        """sync.sh's own lines: yt-dlp ends with an error over the refused one; the new song's details still count."""
        with open(os.path.join(HERE, "sync.sh"), encoding="utf-8") as f:
            sh = f.read()
        step = sh[sh.index('  : >"$DIR/.import-more"'):sh.index('  python3 "$DIR/tobuy.py" "$DIR/.archive-have" "$DIR/.import-buy.tsv"')]
        self.dumped(self.item, "Late Night", [entry(self.API, "5"), entry(D, "4")])
        self.write("answer", json.dumps(meta(D, "4", "Artist D", "Fourth Song", 180)) + "\n")
        os.makedirs(os.path.join(self.d, "bin"))
        for name, body in (("yt-dlp", f'cat "{self.d}/answer" >> "{self.d}/.import-more"\nexit 1\n'),
                           ("python3", f'shift\nexec "{sys.executable}" "{HERE}/scimport.py" "$@"\n')):
            self.write(f"bin/{name}", "#!/bin/sh\n" + body)
            os.chmod(os.path.join(self.d, "bin", name), 0o755)
        r = subprocess.run(["/bin/zsh", "-c", "AUTH=()\n" + step], capture_output=True, text=True, timeout=60,
                           env={"DIR": self.d, "PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin", "HOME": self.d})
        self.assertEqual(r.stderr, "")
        self.assertIn(D, self.text(".import-listing"), self.text("last-run.log"))


class Lists(Base):
    def test_name_clash_with_a_copied_list(self):
        item, _ = scimport.add(self.d, SET)
        self.song("Artist A - First Song.aiff", 200)
        self.write("soulseek.tsv", f"{A}\tArtist A - First Song\t{os.path.join(self.music, 'Artist A - First Song.aiff')}\n")
        self.dumped(item, "Warmup", [entry(A, "1")])
        scimport.read(self.d)
        scimport.settle(self.d, self.music, [])
        with mock.patch.object(dj.friend, "load", return_value={"lists": {"Warmup": {"from": "usb", "rels": []}}, "songs": {}}):
            got = dj.came_lists(self.d)
        self.assertEqual(set(got), {"Warmup", "Warmup (SoundCloud)"})
        self.assertEqual(got["Warmup (SoundCloud)"]["rels"], ["Artist A - First Song.aiff"])


class OnThePhone(Base):
    """The playlists as they are on SoundCloud, for the phone's Playlists screen."""

    def setUp(self):
        super().setUp()
        self.item, _ = scimport.add(self.d, SET)
        self.song("Artist A - First Song.aiff", 200)
        self.write("soulseek.tsv", f"{A}\tArtist A - First Song\t{os.path.join(self.music, 'Artist A - First Song.aiff')}\n")
        self.dumped(self.item, "Warmup", [entry(B, "2"), entry(A, "1"), entry(C, "3")],
                    [meta(B, "2", "Artist B", "Second Song", 100)])
        scimport.read(self.d)
        scimport.settle(self.d, self.music, [])

    def test_each_song_in_its_place_with_the_ones_on_their_way(self):
        got = scimport.phone(self.d)
        self.assertEqual([(p["id"], p["name"], p["url"]) for p in got], [(self.item["id"], "Warmup", "")])
        b, a, c = got[0]["items"]
        self.assertEqual((b["t"], b["a"], b["url"]), ("Second Song", "Artist B", B))
        self.assertEqual(a, "Artist A - First Song.aiff")
        self.assertTrue(c["t"])  # (never asked about yet: named by its page link)

    def test_a_song_never_to_get_is_not_on_it(self):
        import ignore
        ignore.add(self.d, B, "Artist B - Second Song")
        self.assertEqual(len(scimport.phone(self.d)[0]["items"]), 2)

    def test_the_name_is_the_decks_own(self):
        with mock.patch.object(dj.friend, "load", return_value={"lists": {"Warmup": {"from": "usb", "rels": []}}, "songs": {}}):
            self.assertEqual(scimport.phone(self.d)[0]["name"], "Warmup (SoundCloud)")

    def test_the_synced_playlist_only_while_songs_are_on_their_way(self):
        rows = [{"url": A, "title": "First Song", "uploader": "Artist A", "playlist": "JL", "index": 2, "id": "1", "genre": "", "tags": []},
                {"url": B, "title": "Second Song", "uploader": "Artist B", "playlist": "JL", "index": 1, "id": "2", "genre": "", "tags": []}]
        songs = [{"key": A, "rel": "Artist A - First Song.aiff"}]
        with mock.patch.object(dj, "listing", return_value=rows):
            got = scimport.phone(self.d, songs)
            self.assertEqual((got[0]["name"], got[0]["items"][1]), ("JL", "Artist A - First Song.aiff"))
            self.assertEqual(got[0]["items"][0]["t"], "Second Song")
            both = scimport.phone(self.d, songs + [{"key": B, "rel": "b.aiff"}])
        self.assertEqual([p["name"] for p in both], ["Warmup"])  # (all here: the decks' own list has it)

    def test_the_synced_playlist_whole_when_this_runs_listing_is_cut_short(self):
        D, row = "https://soundcloud.com/artist-d/fourth", {"uploader": "x", "playlist": "JL", "id": "", "genre": "", "tags": []}
        rows = [{**row, "url": C, "title": "Third", "index": 1}, {**row, "url": A, "title": "First Song", "index": 2}]
        songs = [{"key": k, "rel": r, "playlist": "JL", "index": i} for k, r, i in ((A, "a.aiff", 2), (B, "b.aiff", 3), (D, "d.aiff", 4))]
        with mock.patch.object(dj, "listing", return_value=rows):
            got = scimport.phone(self.d, songs)[0]
        self.assertEqual((got["name"], got["items"][0]["t"], got["items"][1:]), ("JL", "Third", ["a.aiff", "b.aiff", "d.aiff"]))
        self.assertEqual(len(rows), 2)

    def test_two_tracks_that_are_one_file_keep_a_place_each(self):
        v = scimport.load(self.d)
        v["imports"][0]["tracks"] = [{"url": A, "rel": "a.aiff"}, {"url": B, "rel": "a.aiff"}, {"url": A, "rel": "a.aiff"}, {"url": C, "rel": "c.aiff"}]
        with mock.patch.object(scimport, "load", return_value=v):
            self.assertEqual(scimport.phone(self.d)[0]["items"], ["a.aiff", "a.aiff", "c.aiff"])

    def test_nothing_that_opens_a_private_one_leaves_the_mac(self):
        for link, sent in (("https://soundcloud.com/a/song/s-Ab1", "https://soundcloud.com/a/song"),
                           ("https://soundcloud.com/a/song?in=x&secret_token=s-Ab1", "https://soundcloud.com/a/song?in=x"),
                           ("https://soundcloud.com/a/s-rack", "https://soundcloud.com/a/s-rack")):
            self.assertEqual(scimport._said(link, {}, {})["url"], sent)
        v = scimport.load(self.d)
        v["imports"][0]["url"] = SET + "/s-Ab1"
        with mock.patch.object(scimport, "load", return_value=v):
            self.assertNotIn("s-Ab1", json.dumps(scimport.phone(self.d)))

    def test_ones_that_cant_be_read_this_time_stay_as_they_were_sent(self):
        sent, kept, st, decks = [], {}, {"lists": None, "imports": True}, [{"name": "All songs", "files": []}]

        def api(dir, method, path, body=None, **kw):
            sent.append(body)
            return {"ok": True, "hash": body["hash"]}

        with mock.patch.object(cloud, "api", side_effect=api), mock.patch.object(cloud, "change") as ch, mock.patch.object(cloud, "_log"), \
                mock.patch.object(cloud, "load", side_effect=lambda d: dict(kept)), mock.patch.object(cloud, "token", return_value="t"):
            ch.return_value.__enter__.return_value = kept
            for fails in (False, True, True, False):  # (told once, then the good ones again)
                with mock.patch.object(scimport, "phone", side_effect=OSError("disk") if fails else None, return_value=[{"id": "1"}]):
                    cloud._send_lists(self.d, st, decks)
        self.assertEqual([b.get("imports", "gone") for b in sent], [[{"id": "1"}], None, [{"id": "1"}]])

    def test_sent_only_to_a_cloud_that_takes_them_and_once(self):
        for st, there in (({"lists": None}, False), ({"lists": None, "imports": True}, True)):
            sent, kept = [], {}

            def api(dir, method, path, body=None, **kw):
                sent.append(body)
                return {"ok": True, "hash": body["hash"]}

            with mock.patch.object(cloud, "api", side_effect=api), mock.patch.object(cloud, "change") as ch, \
                    mock.patch.object(cloud, "load", side_effect=lambda d: dict(kept)), mock.patch.object(cloud, "token", return_value="t"):
                ch.return_value.__enter__.return_value = kept
                cloud._send_lists(self.d, st, [{"name": "All songs", "files": []}])
                cloud._send_lists(self.d, {**st, "lists": sent[0]["hash"]}, [{"name": "All songs", "files": []}])
            self.assertEqual(len(sent), 1)
            self.assertEqual("imports" in sent[0], there)


class Phone(Base):
    """The phone's asks, kept in the cloud for this Mac, come in and how each is going goes back."""

    def test_asks_in_and_status_out(self):
        sent = []

        def api(dir, method, path, body=None, **kw):
            if method == "GET":
                return {"asks": [{"id": 7, "url": SET}, {"id": 8, "url": A}]}
            sent.append(body)
            return {"ok": True}

        with mock.patch.object(cloud, "api", side_effect=api), mock.patch.object(cloud, "change") as ch:
            ch.return_value.__enter__.return_value = {}
            cloud._sc(self.d)
        self.assertEqual(scimport.urls(self.d)[0][1], SET)
        took = {t["id"]: t.get("error") for t in sent[0]["took"]}
        self.assertEqual(took, {7: None, 8: "That link is one song, not a playlist."})
        self.assertEqual(sent[0]["imports"][0]["state"], "reading")

    def test_an_old_cloud_is_fine(self):
        with mock.patch.object(cloud, "api", side_effect=cloud.CloudError(404, "not found")):
            cloud._sc(self.d)  # (nothing raised: a cloud from before this feature)
        with mock.patch.object(cloud, "api", side_effect=cloud.CloudError(401, "signed out")):
            with self.assertRaises(cloud.CloudError):
                cloud._sc(self.d)


if __name__ == "__main__":
    unittest.main()
