"""Dec 20 (Michael, after a Redo auto cues for all songs moved the cues of 585 songs he plays: "You overwrote the
queues that I had set ... Make sure this never happens again"): a song whose cues are on a deck is his
(smartedit.on_deck). No Redo of many songs, no new VERSION or FIX, no Learn and no sync moves, renames, recolours or
takes off one of its cues; only his own edits, one song's redo he confirms and Undo do."""
import json, os, re, time, unittest
from unittest import mock
import app, cueedit, dj, smartcues, smartedit
import test_redo_auto


class OnDeck(test_redo_auto.Songs):
    """test_redo_auto.Songs' songs, with app.py's Redo set up as test_redo_auto.Scopes does."""
    count, tearDown = test_redo_auto.Scopes.count, test_redo_auto.Scopes.tearDown

    def setUp(self):
        super().setUp()
        smartedit.REDO_ON_DECK = False  # (as in the app: the tests of the old redo turn it on)
        lists = [{"name": "Dubstep", "files": ["pure.mp3", "his.mp3"]}]
        self.patches = [mock.patch.object(app, "DIR", self.dir),
                        mock.patch.object(app.dj, "library", return_value=[{"rel": r} for r in self.rels]),
                        mock.patch.object(app, "deck_lists", return_value=lists),
                        mock.patch.object(app, "dj_run"), mock.patch.object(app.autodecks, "mark")]
        for p in self.patches:
            p.start()

    def test_the_app_ships_with_it_off(self):
        """The file itself says so (every other test sets it): on, a raised VERSION alone would redo your decks' songs."""
        with open(smartedit.__file__) as f:
            self.assertEqual(re.findall(r"^REDO_ON_DECK = (\w+)", f.read(), re.M), ["False"])

    def age(self, days=2):
        """The songs' cues on the decks for days now: used (smartedit.unused), as every song's was on Dec 20."""
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song["deck_at"] = int(time.time() - days * 86400)
        smartcues.save(self.dir, data)

    def song(self, rel):
        return json.dumps(smartcues.load(self.dir)["songs"][rel], sort_keys=True)

    def test_a_redo_of_all_songs_changes_no_song_on_a_deck(self):
        mac, usb = self.placed()  # (every song: The Crate's cues alone, on rekordbox and the USB)
        self.age()
        before, songs = self.decks([mac, usb]), {r: self.song(r) for r in self.rels}
        self.assertEqual(self.count({"scope": "all"}), ([], 0, len(self.rels)))
        self.assertEqual(self.count({"scope": "list", "list": "Dubstep"})[1], 0)
        self.assertEqual(app.redo_count({"scope": "all"})["yours_files"], self.rels)
        self.assertEqual(app.redo_do({"scope": "all"}), "No songs to change: all 5 are yours.")
        app.dj_run.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.dir, app.REDO)))
        smartedit.queue(self.dir, {"op": "redo", "files": list(self.rels)})  # (asked for some other way, even so)
        self.assertFalse(any("again" in s for s in smartedit.view(self.dir)["songs"].values()))
        self.sync([mac, usb])
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)
        self.assertEqual({r: self.song(r) for r in self.rels}, songs)
        for p in (mac, usb):
            self.assertNotIn("Build-up (9.1)", self.by_name(p, "pure.mp3"))  # (today's rules never put in)

    def test_a_song_open_in_the_cue_editor_waits_for_the_next_run(self):
        mac, usb = self.placed()
        self.age()
        before = self.decks([mac, usb])
        app.redo_do({"scope": "files", "files": ["pure.mp3"], "yours": True})
        cueedit.opened(self.dir, "pure.mp3")
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)  # (open: not a cue of it changes under you)
        self.assertIs(smartcues.load(self.dir)["songs"]["pure.mp3"].get("again"), True)  # (still asked for)
        with mock.patch.object(cueedit, "OPEN_SECS", 0):  # (minutes later)
            self.sync([mac, usb])
        self.assertIn("Build-up (9.1)", self.by_name(mac, "pure.mp3"))

    def test_yours_only_when_the_request_itself_says_so(self):
        mac, usb = self.placed()
        self.age()
        before = self.decks([mac, usb])
        for body in ({"scope": "all"}, {"scope": "files", "files": ["pure.mp3"]}, {"scope": "all", "yours": "yes"},
                     {"scope": "all", "yours": 1}):
            app.redo_do(body)
        app.dj_run.assert_not_called()
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)
        self.assertIsNone(app.redo_do({"scope": "files", "files": ["pure.mp3"], "yours": True}))  # (Yours ticked)
        app.dj_run.assert_called_once()
        marked = smartedit.view(self.dir)["songs"]
        self.assertEqual((marked["pure.mp3"].get("again"), marked["pure.mp3"].get("sure")), (True, True))
        self.assertNotIn("again", marked["mix.mp3"])
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertIn("Build-up (9.1)", self.by_name(p, "pure.mp3"))
        self.assertEqual(self.decks([mac, usb])[mac.name]["mix.mp3"], before[mac.name]["mix.mp3"])

    def test_cues_not_used_yet_are_ticked(self):
        mac, usb = self.placed()  # (put on the decks just now, none changed)
        got = app.redo_count({"scope": "all"})
        self.assertEqual((got["n"], got["yours"], got["kept"]), (len(self.rels), 0, 0))
        self.assertEqual(app.redo_do({"scope": "all", "unused": False}), "No songs ticked.")
        app.dj_run.assert_not_called()
        self.assertIsNone(app.redo_do({"scope": "all"}))
        self.sync([mac, usb])
        for p in (mac, usb):
            self.assertIn("Build-up (9.1)", self.by_name(p, "pure.mp3"))
        self.age(days=1.5)
        self.assertEqual(app.redo_count({"scope": "all"})["n"], 0)  # (redone: changed, so his now, smartedit.edited)

    def test_a_redo_marked_before_the_fix_is_never_run(self):
        mac, usb = self.placed()
        before = self.decks([mac, usb])
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song["again"] = True  # (as last night's Redo left them, its runs not done yet)
        smartcues.save(self.dir, data)
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)
        songs = smartcues.load(self.dir)["songs"]
        self.assertEqual({s.get("again") for s in songs.values()}, {"mine"})
        self.assertFalse(any(smartedit.due(s) for s in songs.values()))

    def test_undo_of_a_redo_run_before_the_fix_still_puts_every_song_back(self):
        """Dec 20: last night's Redo ran under the old rules; its Undo runs after this fix, a sync in between."""
        mac, usb = self.placed()
        self.age()
        before = self.decks([mac, usb])
        smartedit.REDO_ON_DECK = True  # (the old rules, as last night)
        self.assertIsNone(app.redo_do({"scope": "all"}))
        self.sync([mac, usb])
        redone = self.decks([mac, usb])
        self.assertNotEqual(redone, before)
        smartedit.REDO_ON_DECK = False  # (this fix in, then one more sync before Undo is pressed)
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), redone)
        self.undo = test_redo_auto.Scopes.undo.__get__(self)
        self.assertIsNone(self.undo())
        self.assertEqual(sorted(self.ran[0]["files"]), sorted(json.load(open(os.path.join(self.dir, app.REDO)))["files"]))
        self.assertEqual(self.decks([mac, usb]), before)
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)  # (undone sticks)

    def test_undo_puts_back_the_songs_a_raised_version_redid_too(self):
        """Dec 20: a Redo of some songs; the next runs (VERSION raised at 00:48) worked other songs out again too.
        Undo of the Redo puts back every song's cues as they were before it, not just the ticked ones'."""
        mac, usb = self.placed()
        self.age()
        before = self.decks([mac, usb])
        smartedit.REDO_ON_DECK = True  # (the old rules, as last night)
        picked = sorted(self.rels)[:1]
        self.assertIsNone(app.redo_do({"scope": "files", "files": picked}))
        self.sync([mac, usb])
        data = smartcues.load(self.dir)
        for rel, song in data["songs"].items():
            if rel not in picked:
                song["re"] = smartedit.VERSION - 1  # (worked out before the raise)
        smartcues.save(self.dir, data)
        self.sync([mac, usb])
        self.assertNotEqual({r: d for r, d in self.decks([mac, usb]).items()}, before)
        smartedit.REDO_ON_DECK = False
        self.undo = test_redo_auto.Scopes.undo.__get__(self)
        self.assertIsNone(self.undo())
        self.assertGreater(set(self.ran[0]["files"]), set(picked))
        self.assertEqual(self.decks([mac, usb]), before)
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)  # (undone sticks)

    def test_a_new_version_or_fix_reworks_no_song_on_a_deck(self):
        mac, usb = self.placed()
        before = self.decks([mac, usb])
        data = smartcues.load(self.dir)
        for song in data["songs"].values():
            song["re"], song["v"] = smartedit.VERSION - 1, smartedit.FIX - 1  # (worked out before both)
        smartcues.save(self.dir, data)
        songs = smartcues.load(self.dir)["songs"]
        self.assertFalse(any(smartedit.redo_due(s) or smartedit.upgrade(s) or smartedit.due(s)
                             for s in songs.values()))
        with mock.patch.object(dj.subprocess, "run") as run, mock.patch.object(dj.os.path, "exists",
                                                                               return_value=True):
            dj.relearn(self.dir, self.src, [{"rel": r} for r in self.rels])  # (Learn: not run for a redo)
        run.assert_not_called()
        self.sync([mac, usb])
        self.assertEqual(self.decks([mac, usb]), before)

    def test_the_levity_song_is_his(self):
        """"Levity - Let's Get It Started": its 8 cues placed by The Crate and on the Prime 4 and the USB."""
        song = {"points": [{"id": str(i), "s": 10.0 * i, "label": "Drop"} for i in range(8)], "bar": 2.0, "down": 0.0,
                "done": ["engine@Lexar", "truth"], "placed": 17, "put": ["1", "2", "4", "5", "6", "7"], "re": 6,
                "v": smartedit.VERSION}
        self.assertTrue(smartedit.on_deck(song) and smartcues.cued(song))
        self.assertFalse(smartedit.redo_ok(song) or smartedit.redo_due(song) or smartedit.upgrade(song))
        self.assertFalse(smartedit.redo_due(dict(song, again=True)) or smartedit.redo_due(dict(song, re=1)))
        self.assertTrue(smartedit.redo_ok(song, True) and smartedit.redo_due(dict(song, again=True, sure=True)))
        groups = smartedit.redo_groups({"songs": {"levity.mp3": song}}, ["levity.mp3"], {})
        self.assertEqual(groups, ([], ["levity.mp3"], []))
        self.assertEqual(smartedit.redo_pick({"songs": {"levity.mp3": song}}, ["levity.mp3"], {}),
                         ([], ["levity.mp3"]))
        self.assertFalse(smartedit.unused(dict(song, deck_at=time.time() - 3600, moved=4)))  # (redone before)
        self.assertTrue(smartedit.unused({k: v for k, v in song.items() if k != "moved"} | {"deck_at": time.time()}))

    def test_the_confirm_is_never_one_press(self):
        html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dj.html"), encoding="utf-8").read()
        js = html[html.index("function redoAsk(c, older)"):html.index("async function redoUndo()")]
        self.assertIn("'This overwrites their cues in rekordbox, on your USB and on the Prime 4.'", js)
        self.assertIn("group('Not used yet', c.files || [], true, false)", js)
        self.assertIn("group('Yours', older ? [] : c.yours_files || [], false, true)", js)
        self.assertIn("ok.textContent = 'Replace cues on ' + songsWord(n); ok.disabled = !n;", js)
        self.assertIn("no.focus()", js)
        self.assertIn("if (e.key === 'Enter' && document.activeElement !== no) e.preventDefault()", js)
        self.assertIn("dlg.oncancel = e => { e.preventDefault(); close(null); }", js)
        self.assertIn("yours: got.yours", js)
        self.assertIn("toast('Replacing cues on ' + songsWord(got.n) + '.', false, { click: redoUndo })", js)
        self.assertEqual(app.redo_none(1), "No songs to change: it's yours.")
        self.assertEqual(app.redo_none(1200), "No songs to change: all 1,200 are yours.")
        self.assertEqual(app.redo_none(0), "No songs with auto cues there.")

if __name__ == "__main__":
    unittest.main()
