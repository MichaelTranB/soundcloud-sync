"""Every SoundCloud song credits whoever made it, its title as the file has it (credit.py, scnames.py). Run with
the private Python (it has mutagen):

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_credit

Made-up WAVs in temp folders stand in for songs: nothing of yours is read or written."""
import json, os, struct, tempfile, time, unittest, wave
from unittest import mock

import aiff, credit, details, naming, scnames

SC = "https://soundcloud.com/user-1/slow-down-costa-flip"
TAZU = "https://soundcloud.com/whoistazu/a-ap-rocky-stole-ya-flow-tazu"
SPOT = "https://open.spotify.com/track/2FycFFuNMVVYIiIqeldXF5"


def song(path, info=None, tags=None):
    """A second of silence; info: RIFF INFO notes (as a DAW writes them), tags: ID3 (artist, title)."""
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(b"\0" * 44100 * 4)
    if info:
        body = b"INFO" + b"".join(k + struct.pack("<I", len(v) + 1) + v + b"\0" + (b"\0" if (len(v) + 1) & 1 else b"")
                                  for k, v in ((k, v.encode()) for k, v in info.items()))
        with open(path, "r+b") as f:
            f.seek(0, 2)
            f.write(b"LIST" + struct.pack("<I", len(body)) + body)
            size = f.tell() - 8
            f.seek(4)
            f.write(struct.pack("<I", size))
    if tags:
        naming._set(path, {"artist": tags[0], "title": tags[1]})


def tags(path):
    now = naming._tags(details._open(path))[1]
    return now.get("artist") or "", now.get("title") or ""


class Credit(unittest.TestCase):
    def setUp(self):
        self.d, self.src = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(os.path.join(self.src, "Spotify Liked Songs"))
        self.costa = "COSTA - Selena Gomez - Slow Down (COSTA FLIP).wav"  # the artist's own file, its WAV's own notes
        song(os.path.join(self.src, self.costa), info={b"INAM": "slow down 6 (Master)", b"IART": "Selena Gomez"})
        self.tazu = "A$AP Rocky - STOLE YA FLOW (Tazu Remix).wav"  # from Soulseek, credited the catalogue's way
        song(os.path.join(self.src, self.tazu), tags=("Tazu; A$ap Rocky", "Stole Ya Flow (Tazu Remix)"))
        self.spot = "Spotify Liked Songs/Madnap - Slow Down.wav"
        song(os.path.join(self.src, self.spot), tags=("Madnap feat. Pauline Herr", "Slow Down"))
        self.free = "Seth David - KEYGLOCK26.wav"
        song(os.path.join(self.src, self.free), tags=("SETH DAVID", "KEYGLOCK26 [FREE DOWNLOAD]"))
        self.label = "House Call Records - Dr. Fresch & Capochino - Frostbite.wav"  # a label's re-post: no maker
        song(os.path.join(self.src, self.label), tags=("Dr. Fresch & Capochino", "Frostbite"))
        rels = [self.costa, self.tazu, self.spot, self.free, self.label]
        self.write("safety-ok.tsv", "".join(r + "\n" for r in rels))
        self.write("soulseek.tsv", f"{TAZU}\tTazu - STOLE YA FLOW\t{os.path.join(self.src, self.tazu)}\n"
                                   f"{SPOT}\tMadnap - Slow Down\t{os.path.join(self.src, self.spot)}\n")
        self.write("free.tsv", f"https://soundcloud.com/sethdavidmusic/seth-david-keyglock26-free\tSeth David - "
                               f"KEYGLOCK26\t{os.path.join(self.src, self.free)}\n")
        self.write(".spotify-cache.json", json.dumps({"2FycFFuNMVVYIiIqeldXF5": {
            "artist": "Madnap, Pauline Herr", "title": "Slow Down", "secs": 1}}))
        # the playlist's details list only the tracks still to get; an original already here came the time before
        self.write(".listing", json.dumps({"id": "2", "webpage_url": TAZU, "uploader": "Tazu", "artist": "A$AP Rocky",
                                           "title": "A$AP Rocky - STOLE YA FLOW (Tazu Remix)", "duration": 1}) + "\n")
        self.write(".sc-more", "".join(json.dumps(r) + "\n" for r in (
            {"id": "1", "webpage_url": SC, "uploader": "COSTA", "artist": "Selena Gomez",
             "title": "Selena Gomez - Slow Down (COSTA FLIP)", "duration": 1},
            {"id": "3", "webpage_url": "https://soundcloud.com/sethdavidmusic/seth-david-keyglock26-free",
             "uploader": "Seth David", "title": "SETH DAVID - KEYGLOCK26 [FREE DOWNLOAD]", "duration": 1},
            {"id": "4", "webpage_url": "https://soundcloud.com/housecall/frostbite", "uploader": "House Call Records",
             "title": "Dr. Fresch & Capochino - Frostbite", "duration": 1})))
        self.asked = []  # (no catalogue is asked in a test: which way round a split name goes is said here)
        self.way = None
        self.quiet = [mock.patch.object(details, "_after", lambda *a: None),
                      mock.patch.object(details, "tell", lambda *a: None),
                      mock.patch.object(credit, "ask", lambda a, t: self.asked.append((a, t)) or self.way)]
        for p in self.quiet:
            p.start()

    def tearDown(self):
        for p in self.quiet:
            p.stop()

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.d, name)) as f:
            return f.read()

    def test_the_maker_is_credited_and_the_title_stays(self):
        self.assertEqual(credit.auto(self.d, self.src), 1)
        self.assertEqual(tags(os.path.join(self.src, self.costa)), ("Selena Gomez, COSTA", "slow down 6 (Master)"))
        # already credited, not SoundCloud's, or a label's re-post: as they were
        self.assertEqual(tags(os.path.join(self.src, self.tazu)), ("Tazu; A$ap Rocky", "Stole Ya Flow (Tazu Remix)"))
        self.assertEqual(tags(os.path.join(self.src, self.spot)), ("Madnap feat. Pauline Herr", "Slow Down"))
        self.assertEqual(tags(os.path.join(self.src, self.free)), ("SETH DAVID", "KEYGLOCK26 [FREE DOWNLOAD]"))
        self.assertEqual(tags(os.path.join(self.src, self.label)), ("Dr. Fresch & Capochino", "Frostbite"))
        self.assertTrue(os.path.isfile(os.path.join(self.src, self.costa)))  # its file name stays
        # the undo is kept, and the decks' rows that showed the old name follow (naming.py "was")
        self.assertEqual(naming.load(self.d)["fixed"][self.costa]["artist"][1], "Selena Gomez, COSTA")
        self.assertIn("Selena Gomez", naming.load(self.d)["was"][self.costa]["artist"])
        # a second run finds nothing, and the Library Manager never suggests dropping it
        self.assertEqual(credit.auto(self.d, self.src), 0)
        s = naming._songs(self.d, self.src)[self.costa]
        self.assertIsNone(naming.look({**s, "artist": "Selena Gomez, COSTA", "title": "slow down 6 (Master)",
                                       "tagged": True}, False, naming.load(self.d)))

    def test_a_name_you_picked_is_never_credited_over_nor_tried_again(self):
        song = naming._songs(self.d, self.src)[self.costa]
        self.assertTrue(naming.apply(self.d, self.src, song, {"artist": "Selena Gomez", "title": "Slow Down (my pick)"},
                                     " (your pick)", yours=True))
        self.assertNotIn(self.costa, [m["file"] for m in credit.missing(self.d, self.src)])  # (off its list)
        for _ in range(2):
            self.assertEqual(credit.auto(self.d, self.src), 0)
            self.assertEqual(tags(os.path.join(self.src, self.costa)), ("Selena Gomez", "Slow Down (my pick)"))
        self.assertTrue(naming.load(self.d)["fixed"][self.costa]["yours"])

    def test_its_mp3_keeps_the_credit(self):
        credit.auto(self.d, self.src)
        from mutagen import id3
        t, wav = id3.ID3(), os.path.join(self.src, self.costa)
        aiff.fill(t, wav, aiff.wav_info(wav, True))  # what mp3.py copies into the MP3
        self.assertEqual((str(t["TPE1"]), str(t["TIT2"])), ("Selena Gomez, COSTA", "slow down 6 (Master)"))

    def test_a_conversion_without_the_credit_gets_it(self):
        mp3 = "COSTA - Selena Gomez - Slow Down (COSTA FLIP) (1).wav"  # (a converted copy, its source's own notes)
        song(os.path.join(self.src, mp3), info={b"INAM": "slow down 6 (Master)", b"IART": "Selena Gomez"})
        with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:
            f.write(mp3 + "\n")
        self.write(".sc-more", self.read(".sc-more") + json.dumps({
            "id": "5", "webpage_url": SC + "-2", "uploader": "COSTA", "duration": 1,
            "title": "Selena Gomez - Slow Down (COSTA FLIP) (1)"}) + "\n")
        self.assertEqual(credit.auto(self.d, self.src), 2)
        self.assertEqual(tags(os.path.join(self.src, mp3)), ("Selena Gomez, COSTA", "slow down 6 (Master)"))

    def test_no_later_name_drops_it(self):
        credit.auto(self.d, self.src)
        s = naming._songs(self.d, self.src)[self.costa]
        naming.apply(self.d, self.src, s, {"artist": "Selena Gomez", "title": "Slow Down"})  # a lookup, a tidy
        self.assertEqual(tags(os.path.join(self.src, self.costa)), ("Selena Gomez, COSTA", "Slow Down"))

    def test_undo_stays(self):
        credit.auto(self.d, self.src)
        naming.undo(self.d, self.src, self.costa)  # (its own RIFF notes show again)
        self.assertEqual(credit.inside(self.src, self.costa, {}), ("Selena Gomez", "slow down 6 (Master)"))
        self.assertEqual(credit.auto(self.d, self.src), 0)

    def test_undo_then_a_later_name_leaves_it_off(self):
        credit.auto(self.d, self.src)
        naming.undo(self.d, self.src, self.costa)
        s = naming._songs(self.d, self.src)[self.costa]
        naming.apply(self.d, self.src, {**s, "artist": "Selena Gomez", "title": "slow down 6 (Master)"},
                     {"artist": "Selena Gomez", "title": "Slow Down"})
        self.assertEqual(tags(os.path.join(self.src, self.costa)), ("Selena Gomez", "Slow Down"))

    def test_the_record_follows_a_new_file_name(self):
        credit.auto(self.d, self.src)
        new = self.costa[:-4] + ".aiff"
        naming.moved(self.d, self.costa, new)
        self.assertIn(new, credit.load(self.d)["songs"])
        self.assertNotIn(self.costa, credit.load(self.d)["songs"])

    def test_a_failed_write_leaves_no_record(self):
        with mock.patch.object(naming, "_set", side_effect=OSError("busy")):
            self.assertEqual(credit.auto(self.d, self.src), 0)
        self.assertEqual(credit.load(self.d)["songs"], {})
        self.assertEqual(credit.auto(self.d, self.src), 1)  # tried again next time

    def test_a_pick_made_meanwhile_stays(self):
        real = naming.apply
        def picked(d, src, song, way, how="", seen=None):  # you picked a name on the page while the list was made
            naming.fine(d, song["rel"], "Selena Gomez", "slow down 6 (Master)")
            return real(d, src, song, way, how, seen)
        with mock.patch.object(naming, "apply", picked):
            self.assertEqual(credit.auto(self.d, self.src), 0)

    def test_a_name_split_the_wrong_way_round_is_left_to_naming(self):
        snooze = "Seth David - SNOOZE - SZA (SETH DAVID FLIP).wav"
        song(os.path.join(self.src, snooze), tags=("SNOOZE", "SZA (SETH DAVID FLIP)"))
        with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:
            f.write(snooze + "\n")
        self.write(".sc-more", self.read(".sc-more") + json.dumps({
            "id": "6", "webpage_url": "https://soundcloud.com/sethdavidmusic/snooze-sza-flip", "uploader": "Seth David",
            "title": "SNOOZE - SZA (SETH DAVID FLIP)", "duration": 1}) + "\n")
        self.way = 1  # the catalogue knows it as SZA's SNOOZE
        self.assertEqual(credit.auto(self.d, self.src), 1)  # (COSTA only)
        self.assertEqual(tags(os.path.join(self.src, snooze)), ("SNOOZE", "SZA (SETH DAVID FLIP)"))
        self.assertEqual(credit.auto(self.d, self.src), 0)
        self.assertEqual(self.asked, [("SNOOZE", "SZA")])  # asked once, remembered

    def test_who_counts(self):
        self.assertEqual(credit.maker({"uploader": "COSTA", "title": "Selena Gomez - Slow Down (COSTA FLIP)"}), "COSTA")
        self.assertEqual(credit.maker({"uploader": "Capochino", "title": "Tipsy"}), "Capochino")
        self.assertEqual(credit.maker({"uploader": "MARY DROPPINZ \u2614\ufe0f", "title": "Cornflakes (MARY DROPPINZ Flip)"}),
                         "MARY DROPPINZ")
        self.assertEqual(credit.maker({"uploader": "House Call Records", "title": "Dr. Fresch - Frostbite"}), "")
        self.assertEqual(credit.maker({"uploader": "FreeSlatt", "title": "Texas Love - Young Thug"}), "")
        # someone else named another way: an en dash, "Name: ...", someone's ID
        self.assertEqual(credit.maker({"uploader": "Chan", "title": "Artist \u2013 Song"}), "")
        self.assertEqual(credit.maker({"uploader": "Johnnykham", "title": "ILLENIUM: Live at Red Rocks"}), "")
        self.assertEqual(credit.maker({"uploader": "PUGZ", "title": "mamacita (GRiZ Unreleased ID)"}), "")
        self.assertEqual(credit.maker({"uploader": "Ali", "title": "Alison - Song"}), "")
        self.assertEqual(credit.maker({"uploader": "KAI WACHI", "title":
                                       "JUSTIN TIMBERLAKE - SUMMER LOVE (KAI WACHIS CLUB SLOP REMIX)"}), "KAI WACHI")
        self.assertTrue(credit.has("C\u00d8STA", "COSTA"))
        self.assertTrue(credit.has("Tazu; A$ap Rocky", "Tazu"))
        self.assertEqual(credit.joined("Tazu; A$ap Rocky", "X"), "Tazu; A$ap Rocky; X")
        self.assertEqual(credit.joined("", "COSTA"), "COSTA")
        # title and artist the wrong way round: naming.py's to put right
        self.assertTrue(credit.swapped("Light Up", "Eptic, Lyny (Original Mix)", {"title": "EPTIC X LYNY - LIGHT UP"},
                                       "EPTIC"))
        self.assertFalse(credit.swapped("Selena Gomez", "slow down 6 (Master)",
                                        {"title": "Selena Gomez - Slow Down (COSTA FLIP)"}, "COSTA"))

    def test_the_missing_names_are_asked_once(self):
        self.write(".playlist", f"1 {SC}\n9 https://api-v2.soundcloud.com/tracks/9\n")
        os.remove(os.path.join(self.d, ".sc-more"))
        ask = scnames.missing(self.d, scnames.update(self.d))
        self.assertIn(SC, ask)
        self.assertIn("https://api-v2.soundcloud.com/tracks/9", ask)
        self.assertIn("https://soundcloud.com/sethdavidmusic/seth-david-keyglock26-free", ask)
        self.assertNotIn(TAZU, ask)  # (the playlist's details had it)
        # a track SoundCloud no longer shows is asked again only after a week
        with open(os.path.join(self.d, scnames.ASKED), "w") as f:
            json.dump({SC: time.time(), "https://api-v2.soundcloud.com/tracks/9": time.time() - 8 * 86400}, f)
        ask = scnames.missing(self.d, scnames.update(self.d))
        self.assertNotIn(SC, ask)
        self.assertIn("https://api-v2.soundcloud.com/tracks/9", ask)


if __name__ == "__main__":
    unittest.main()
