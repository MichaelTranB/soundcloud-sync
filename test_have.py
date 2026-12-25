"""Songs to get that are already in the music folder as another copy (freedl.have): a Spotify Liked Song counts
as the SoundCloud song of the same name and length, a remix or another length never does.

    python3 -m unittest test_have

Temp folders stand in and the length check (afinfo) is replaced: nothing of yours is read or written."""
import os, tempfile, unittest
from unittest import mock

import freedl, playlists

COSTA = "https://soundcloud.com/user-63968721/costa-you-got-me-feat-fortune"
REMIX = "https://soundcloud.com/someone/heaven-trap-remix"


class Have(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.music = os.path.join(self.d, "music")
        os.makedirs(os.path.join(self.music, "Spotify Liked Songs"))
        os.makedirs(os.path.join(self.music, ".sockseek-staging"))
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"COSTA - COSTA - You Got Me (Feat. Fortune Favor)\t{COSTA}\t\t154\n"
                    f"Someone - Heaven Trap (Other Remix)\t{REMIX}\t\t200\n")
        self.lengths = {}
        self.patch = mock.patch.object(freedl.soulseek, "inside", side_effect=lambda p: self.lengths.get(p, (0.0, "", "")))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def song(self, rel, secs, safe=True):
        p = os.path.join(self.music, rel)
        with open(p, "wb") as f:
            f.write(b"x")
        if safe:  # passed the safety check (safety.py)
            with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:
                f.write(f"{rel}\t1\t1\t1\n")
        self.lengths[p] = secs if isinstance(secs, tuple) else (secs, "", "")
        return p

    def left(self):
        with open(os.path.join(self.d, "to-buy.tsv")) as f:
            return [l.split("\t")[1] for l in f]

    def test_liked_song_counts_as_the_soundcloud_song(self):
        p = self.song("Spotify Liked Songs/COSTA - You Got Me.mp3", 154.4)
        got = freedl.have(self.d, self.music)
        self.assertEqual(got, [(COSTA, "COSTA - COSTA - You Got Me (Feat. Fortune Favor)", p)])
        self.assertEqual(self.left(), [REMIX])
        self.assertIn(COSTA, playlists.got(self.d))

    def test_a_file_with_free_download_in_its_name_is_the_song(self):
        """The to-get title loses "*FREE DOWNLOAD*" before it is compared, so the file's name and tag must too."""
        for n, (tag, inside) in enumerate((("*FREE DOWNLOAD*", ""), ("_ OUT NOW", "Song (Flip) | OUT NOW"),
                                           ("- FREE DL", ""), ("- *FREE DL*", ""), ("FREE DOWNLOAD", ""))):
            with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
                f.write(f"Label - DJ - Song (Flip) {tag.replace('_', '|')}\t{COSTA}{n}\t\t154\n")
            p = self.song(f"DJ - Song (Flip) {tag}.wav", (154.2, "DJ", inside))
            self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p], tag)
            os.rename(p, p + ".gone")

    def test_a_name_that_ends_in_free_dl_is_not_cut(self):
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"DJ - Set Me Free DL\t{COSTA}\t\t154\n")
        self.song("DJ - Set Me.wav", (154.2, "DJ", ""))
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_file_the_safety_check_hasnt_passed_never_counts(self):
        self.song("Spotify Liked Songs/COSTA - You Got Me.mp3", 154.4, safe=False)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_soulseek_file_not_yet_judged_never_counts(self):
        # sockseek just saved it; record() hasn't run its damage and fake-quality checks yet: left for it
        self.song("COSTA - You Got Me.mp3", 154.4)
        with open(os.path.join(self.music, ".index.sldl"), "w") as f:
            f.write("filepath,artist,title,state\nCOSTA - You Got Me.mp3,COSTA,You Got Me,1\n")
        self.assertEqual(freedl.have(self.d, self.music), [])
        with open(os.path.join(self.d, "soulseek.tsv"), "w") as f:  # once record() kept it (for its Spotify link)
            f.write(f"https://open.spotify.com/track/x\tCOSTA - You Got Me\t{os.path.join(self.music, 'COSTA - You Got Me.mp3')}\n")
        self.assertEqual(len(freedl.have(self.d, self.music)), 1)

    def test_counts_only_while_the_file_is_there(self):
        p = self.song("Spotify Liked Songs/COSTA - You Got Me.mp3", 154)
        freedl.have(self.d, self.music)
        os.rename(p, p + ".gone")
        self.assertNotIn(COSTA, playlists.got(self.d))

    def test_another_length_is_another_song(self):
        self.song("Spotify Liked Songs/COSTA - You Got Me.mp3", 190)
        self.assertEqual(freedl.have(self.d, self.music), [])
        self.assertEqual(self.left(), [COSTA, REMIX])

    def test_a_remix_never_stands_for_the_plain_song(self):
        self.song("COSTA - You Got Me (Someone Remix).mp3", 154)
        self.song("COSTA - You Got Me VIP.mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_the_plain_song_never_stands_for_a_remix(self):
        self.song("Someone - Heaven Trap.mp3", 200)
        self.song("Someone - Heaven Trap (Another Remix).mp3", 200)
        self.assertEqual(freedl.have(self.d, self.music), [])
        p = self.song("Someone - Heaven Trap (Other Remix).wav", 201)
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def only(self, name, secs=200):
        with open(os.path.join(self.d, "to-buy.tsv"), "w") as f:
            f.write(f"{name}\t{REMIX}\t\t{secs}\n")

    def test_spotifys_way_of_writing_a_remix_is_that_remix(self):
        """"crystallized (feat. Inéz) - Subtronics Remix" is SoundCloud's "crystallized (Subtronics Remix)"."""
        self.only("John Summit - crystallized (Subtronics Remix)", 215)
        self.song("Spotify Liked Songs/John Summit - crystallized (feat. Inéz).mp3", 215)
        self.song("Spotify Liked Songs/John Summit - crystallized (feat. Inéz) - DENNETT Remix.mp3", 215)
        self.assertEqual(freedl.have(self.d, self.music), [])
        p = self.song("Spotify Liked Songs/John Summit - crystallized (feat. Inéz) - Subtronics Remix.mp3",
                      (215.1, "John Summit, Subtronics, Inéz", "crystallized (feat. Inéz) - Subtronics Remix"))
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_a_spotify_remix_to_get_is_the_soundcloud_file_here(self):
        self.only("John Summit - crystallized (feat. Inéz) - Subtronics Remix", 215)
        self.song("John Summit - crystallized (DENNETT Remix).mp3", 215)
        self.assertEqual(freedl.have(self.d, self.music), [])
        p = self.song("John Summit - crystallized (Subtronics Remix).mp3", 215)
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_a_dashed_version_never_stands_for_the_plain_song(self):
        self.only("COSTA - You Got Me", 154)
        for v in ("Levity Remix", "VIP", "Extended Mix", "Radio Edit", "Dub Mix", "Live Version"):
            self.song(f"Spotify Liked Songs/COSTA - You Got Me - {v}.mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])
        p = self.song("Spotify Liked Songs/COSTA - You Got Me - Original Mix.mp3", 154)
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_an_artist_before_the_dash_is_never_the_song(self):
        self.only("Label - Fisher - Losing It VIP", 200)
        self.song("Label - Fisher - Losing It.mp3", 200)
        self.song("Label - Fisher (Other VIP).mp3", 200)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_remix_after_a_guest_is_never_the_plain_song_nor_another_remix(self):
        """The whole name must be read one way: the guest's "feat." once hid the remix that follows it."""
        for v in ("Skrillex Remix", "Extended Mix"):
            self.only(f"Label - Avicii - Levels feat. Etta - {v}", 200)
            self.song("Avicii - Levels feat. Etta.mp3", (201, "Avicii", "Levels feat. Etta"))
            self.song("Avicii - Levels (feat. Etta).mp3", (201, "Avicii", "Levels (feat. Etta)"))
            self.song("Avicii - Levels feat. Etta - Subtronics Remix.mp3",
                      (207, "Avicii", "Levels feat. Etta - Subtronics Remix"))
            self.assertEqual(freedl.have(self.d, self.music), [])
            self.assertEqual(freedl.asking(self.d), {})  # nor asked about
        p = self.song("Avicii - Levels (feat. Etta) - Extended Mix.mp3", 200)
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_a_remix_credited_after_the_dash_is_never_the_plain_song(self):
        self.song("Avicii - Levels.mp3", (200, "Avicii", "Levels"))
        for v in ("feat. Etta Remix", "with Etta Remix", "Prod. Etta Version", "ft. Etta VIP",
                  " feat. Etta Mix"):  # (two spaces too)
            self.only(f"Avicii - Levels - {v}", 200)
            self.assertEqual(freedl.have(self.d, self.music), [], v)

    def asked(self):
        return [q["file"] for q in freedl.asking(self.d).values()]

    def test_the_same_remixers_remix_of_another_song_is_asked_about_never_taken(self):
        self.only("Avicii - Levels - Skrillex Remix", 200)
        other = self.song("Avicii - Hey Brother - Skrillex Remix.mp3", (201, "Avicii", "Hey Brother - Skrillex Remix"))
        self.song("Avicii - Hey Brother (Skrillex Remix).mp3", (201, "Avicii", "Hey Brother (Skrillex Remix)"))
        self.assertEqual((freedl.have(self.d, self.music), self.asked()), ([], [other]))
        p = self.song("Avicii - Levels (Skrillex Remix).mp3", (201, "Avicii", "Levels (Skrillex Remix)"))
        self.assertEqual(([g[2] for g in freedl.have(self.d, self.music)], self.asked()), ([p], []))

    def test_part_of_the_songs_name_is_another_song(self):
        for name, other in (("Avicii - Stay With Me", "Avicii - Kiss Me"), ("Avicii - Stay", "Avicii - Stay The Night")):
            self.only(f"{name} - Skrillex Remix", 200)
            p = self.song(f"{other} - Skrillex Remix.mp3", (201, "", ""))
            self.assertEqual((freedl.have(self.d, self.music), self.asked()), ([], [p]), name)
            os.remove(p)

    def test_a_no_to_the_other_song_is_never_asked_again_and_a_yes_counts(self):
        self.only("Avicii - Levels - Skrillex Remix", 200)
        p = self.song("Avicii - Hey Brother - Skrillex Remix.mp3", (201, "", ""))
        for tap, got in ((False, []), (True, [p])):
            freedl.have(self.d, self.music)
            self.assertEqual(self.asked(), [p])
            link = next(iter(freedl.asking(self.d)))
            self.assertIsNone(freedl.answer(self.d, link, p, tap))
            self.assertEqual(([g[2] for g in freedl.have(self.d, self.music)], self.asked()), (got, []))
            freedl.save_json(self.d, freedl.ASK, {})

    def test_words_after_the_remix_or_a_with_in_the_title_change_nothing(self):
        for name, other in (("Avicii - Levels - Skrillex Remix (Free Download)", "Avicii - Hey Brother - Skrillex Remix"),
                            ("Avicii - Levels - Extended", "Avicii - Hey Brother - Extended"),
                            ("Avicii - Stay With Me - Extended Mix", "Avicii - Stay - Extended Mix"),
                            ("Avicii - Black & White - Skrillex Remix", "Avicii - Black - Skrillex Remix"),
                            ("Avicii - 24 Hours - Skrillex Remix", "Avicii - 48 Hours - Skrillex Remix")):
            self.only(name, 200)
            p = self.song(other + ".mp3", (201, "", ""))
            self.assertEqual((freedl.have(self.d, self.music), self.asked()), ([], [p]), name)
            os.remove(p)

    def test_the_song_is_taken_however_its_file_is_named(self):
        for name, file in (("Fisher - Losing It VIP", "Fisher, Chris Lake - Losing It VIP"),  # (another artist on it)
                           ("Fisher - Losing It VIP", "02 Fisher - Losing It VIP"),
                           ("Fisher & O'Flynn - Losing It VIP", "O'Flynn & Fisher - Losing It VIP"),
                           ("Label - Fisher - Losing It VIP", "Label - Losing It VIP"),
                           ("Label - Fisher - Losing It VIP", "02 - Fisher, Chris Lake - Losing It VIP"),
                           ("Label - 50 Cent - In Da Club - Skrillex Remix", "50 Cent - In Da Club - Skrillex Remix"),
                           ("Ti\u00ebsto - Tiesto - Adagio VIP", "Ti\u00ebsto - Adagio VIP"),
                           ("Avicii - Levels (Original Mix) - Skrillex Remix", "Avicii - Levels (Skrillex Remix)"),
                           ("Avicii - Don't You Worry - Skrillex Remix", "Avicii - Don\u2019t You Worry - Skrillex Remix")):
            self.only(name, 200)
            p = self.song(file + ".mp3", (201, "", ""))
            self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p], name)
            os.remove(p)

    def test_a_length_a_little_off_is_asked_never_dropped(self):
        self.only("Fisher - Losing It VIP", 200)
        p = self.song("Fisher, Chris Lake - Losing It VIP.mp3", (205, "", ""))
        self.assertEqual((freedl.have(self.d, self.music), self.asked()), ([], [p]))

    def test_nothing_left_to_get_leaves_no_question(self):
        self.only("Avicii - Levels - Skrillex Remix", 200)
        p = self.song("Avicii - Hey Brother - Skrillex Remix.mp3", (201, "", ""))
        freedl.save_json(self.d, freedl.ASK, {"no": [["https://soundcloud.com/x/y", p]]})
        freedl.have(self.d, self.music)
        self.assertEqual(self.asked(), [p])
        open(os.path.join(self.d, "to-buy.tsv"), "w").close()
        self.assertEqual((freedl.have(self.d, self.music), self.asked()), ([], []))
        self.assertEqual(freedl.load_json(self.d, freedl.ASK)["no"], [["https://soundcloud.com/x/y", p]])  # (his No stays)

    def test_a_labels_name_before_the_artist_still_finds_the_song(self):
        self.only("Label - Fisher & Chris Lake - Losing It VIP", 200)
        p = self.song("Fisher - Losing It VIP.mp3", (201, "Fisher", "Losing It VIP"))
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_another_song_inside_never_counts(self):
        # an MP3 copy left under the song's name after its Soulseek file was thrown back: the tags name another song
        self.song("COSTA - You Got Me.mp3", (154, "Beat ft. DJ Professor K", "i said it before and i'll say it again"))
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_size_thrown_back_before_never_counts(self):
        p = self.song("COSTA - You Got Me.mp3", 154)
        with open(os.path.join(self.d, "soulseek-wrong.tsv"), "w") as f:
            f.write(f"{COSTA}\t1794828949\t{os.path.getsize(p)}\t\t\tcheck\tit is 0:00 long\n")
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_the_artist_must_be_named(self):
        self.song("Somebody Else - You Got Me.mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_hidden_folders_are_never_looked_in(self):
        self.song(".sockseek-staging/COSTA - You Got Me.mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_featured_artist_in_the_tags_counts(self):
        p = self.song("You Got Me.mp3", (154.2, "Fortune Favor, COSTA", "You Got Me"))
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])

    def test_another_remixer_is_another_song(self):
        self.song("Someone - Heaven Trap (Third Remix).wav", 200)
        self.assertEqual(freedl.have(self.d, self.music), [])
        self.assertEqual(freedl.asking(self.d), {})

    def test_a_file_naming_another_artist_is_never_asked_about(self):
        self.song("Somebody Else - You Got Me.mp3", 154)
        freedl.have(self.d, self.music)
        self.assertEqual(freedl.asking(self.d), {})

    def test_close_but_not_certain_is_asked_once_and_his_answer_kept(self):
        p = self.song("COSTA - You Got Me.mp3", 160)  # 6 s off: maybe another edit
        self.assertEqual(freedl.have(self.d, self.music), [])
        self.assertEqual(list(freedl.asking(self.d)), [COSTA])
        self.assertIsNone(freedl.answer(self.d, COSTA, p, True))
        self.assertEqual([g[2] for g in freedl.have(self.d, self.music)], [p])
        self.assertEqual(freedl.asking(self.d), {})

    def test_his_no_is_never_asked_again(self):
        p = self.song("You Got Me.mp3", 154)  # no artist on it at all
        freedl.have(self.d, self.music)
        self.assertEqual(list(freedl.asking(self.d)), [COSTA])
        freedl.answer(self.d, COSTA, p, False)
        self.assertEqual(freedl.have(self.d, self.music), [])
        self.assertEqual(freedl.asking(self.d), {})
        self.assertEqual(self.left(), [COSTA, REMIX])

    def test_too_far_off_is_not_even_asked(self):
        self.song("COSTA - You Got Me.mp3", 170)
        freedl.have(self.d, self.music)
        self.assertEqual(freedl.asking(self.d), {})

    def test_a_copy_moved_in_finder_keeps_counting(self):
        p = self.song("Spotify Liked Songs/COSTA - You Got Me.mp3", 154.4)
        freedl.have(self.d, self.music)
        os.makedirs(os.path.join(self.music, "JL"))
        to = os.path.join(self.music, "JL", "You Got Me.mp3")
        os.rename(p, to)  # moved and renamed by hand; dj.py notes it
        with open(os.path.join(self.d, "dj-moved.tsv"), "w") as f:
            f.write("Spotify Liked Songs/COSTA - You Got Me.mp3\tJL/You Got Me.mp3\n")
        freedl.have(self.d, self.music)
        self.assertEqual([r[2] for r in freedl.library(self.d)], [to])
        self.assertEqual(self.left(), [REMIX])

    def test_a_song_turned_into_an_mp3_keeps_its_notes(self):
        def put(name, text):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(text)
        at = lambda rel: os.path.join(self.music, rel)
        for rel in ("In\u00e9z.mp3", "JL/Two.mp3", "Three.wav", "Four.wav"):
            os.makedirs(os.path.dirname(at(rel)), exist_ok=True)
            with open(at(rel), "wb") as f:
                f.write(b"x")
        put("dj-converted.tsv", "In\u00e9z.wav\tIn\u00e9z.mp3\t/kept\t2026-12-25\nTwo.wav\tTwo.mp3\t/kept\t2026-12-25\n"
                                "Three.wav\tThree.mp3\t/kept\t2026-12-24\nThree.mp3\tThree.wav\t/kept\t2026-12-25\n"
                                "Four.wav\tFour.mp3\t/kept\t2026-12-24\nGone.wav\tGone.mp3\t/kept\t2026-12-24\n")
        put("dj-moved.tsv", "Two.mp3\tJL/Two.mp3\n")
        free = [("a", "In\u00e9z.wav", "In\u00e9z.mp3"), ("b", "Two.wav", "JL/Two.mp3"), ("c", "Three.mp3", "Three.wav"),
                ("d", "Four.wav", "Four.wav"), ("e", "Gone.wav", "Gone.wav"), ("f", "Never noted.wav", "Never noted.wav")]
        put("free.tsv", "".join(f"{l}\tn\t{at(rel)}\n" for l, rel, _ in free) + "an odd line\n")
        put("library.tsv", f"g\tn\t{at('Ine' + chr(0x301) + 'z.wav')}\n")  # the same name, its accent stored the other way
        put("to-buy.tsv", "")  # nothing left to get: the notes are still put right
        freedl.have(self.d, self.music)
        with open(os.path.join(self.d, "free.tsv")) as f:
            self.assertEqual(f.read(), "".join(f"{l}\tn\t{at(now)}\n" for l, _, now in free) + "an odd line\n")
        self.assertEqual(freedl.library(self.d), [("g", "n", at("In\u00e9z.mp3"))])

    def test_a_repaired_note_takes_its_song_off_the_list(self):
        # tobuy.py read library.tsv while the note still named the .wav: the song went on the list again
        os.makedirs(os.path.join(self.music, "JL"))
        p = self.song("JL/You Got Me.mp3", 154.4)
        with open(os.path.join(self.d, "library.tsv"), "w") as f:
            f.write(f"{COSTA}\tCOSTA - You Got Me\t{p[:-4]}.wav\n")
        with open(os.path.join(self.d, "dj-converted.tsv"), "w") as f:
            f.write("JL/You Got Me.wav\tJL/You Got Me.mp3\t/kept\t2026-12-25\n")
        self.assertEqual(freedl.have(self.d, self.music), [])  # nothing new: it was got before
        self.assertEqual([r[2] for r in freedl.library(self.d)], [p])
        self.assertEqual(self.left(), [REMIX])

    def test_a_song_noted_while_a_name_is_made_safe_for_a_usb_is_never_lost(self):
        # usbsafe.rename rewrites free.tsv; a download that ends right then adds its row to it
        import threading, usbsafe
        os.utime(self.song("Who?.mp3", 100), (1, 1))  # (a file still being written is left alone)
        with open(os.path.join(self.d, "free.tsv"), "w") as f:
            f.write(f"old\tn\t{os.path.join(self.music, 'Who?.mp3')}\n")
        noted, late = usbsafe.noted, []
        def slow(d, src, done, why):  # the other download tries to write its row in the middle of the rewrite
            late.append(threading.Thread(target=freedl.record, args=(d, [("new", "n", "/new.mp3")])))
            late[0].start()
            late[0].join(0.3)
            self.assertTrue(late[0].is_alive())  # it waits its turn
            noted(d, src, done, why)
        with mock.patch.object(usbsafe, "noted", slow):
            usbsafe.rename(self.d, self.music)
        late[0].join(10)
        with open(os.path.join(self.d, "free.tsv")) as f:
            rows = [l.split("\t")[0] for l in f]
        self.assertEqual(rows, ["old", "new"])

    def test_another_take_of_the_same_song_never_counts(self):
        for take in ("Instrumental", "Acapella", "Live", "Clean"):
            self.song(f"COSTA - You Got Me ({take}).mp3", 154)
        self.song("COSTA - You Got Me Instrumental.mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])
        self.assertEqual(freedl.asking(self.d), {})

    def test_the_same_maker_s_other_version_is_another_song(self):
        self.song("Someone - Heaven Trap (Other VIP).mp3", 200)
        self.song("Someone - Heaven Trap (Other Edit).mp3", 200)
        self.assertEqual(freedl.have(self.d, self.music), [])

    def test_a_longer_title_is_another_song(self):
        self.song("COSTA - You Got Me Up.mp3", 154)
        self.song("COSTA - You Got Me Now (feat. Fortune Favor).mp3", 154)
        self.assertEqual(freedl.have(self.d, self.music), [])


if __name__ == "__main__":
    unittest.main()
