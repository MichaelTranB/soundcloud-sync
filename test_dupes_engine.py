"""The Duplicates list's Engine DJ copies (dupes.py: engine; app.py: dupes_engine_post): a song Engine DJ lists
twice on the USB is one row, The Crate's copy kept; Merge makes it one, backed up first, with an Undo for that one
alone; Keep both hides it; with Engine DJ open nothing is written until it closes; Merge all takes only the safe
ones; a pair that changed since the page showed it is left; a song thrown back as wrong is never listed. Temp folders
only; never a real USB.

    python3 -m unittest test_dupes_engine"""
import os, sqlite3, struct, sys, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dupes, engine  # noqa: E402
import test_engine_copies as tec  # noqa: E402  (its fixture only: its own tests run there)
from test_handmade import ENGINE, Base  # noqa: E402

ELSE = "Someone - Else.mp3"


class Fixture(Base):
    """Two songs on the USB that Engine DJ lists twice: The Crate's rows, and the deck's own copies in "Bass"."""
    q, deck_row, bass, write, at, two = (tec.Copies.q, tec.Copies.deck_row, tec.Copies.bass, tec.Copies.write,
                                         tec.Copies.at, tec.Copies.two)

    def setUp(self):
        super().setUp()
        self.db = engine.db_path(self.usb)
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        con.executescript(ENGINE)
        con.close()
        self.backups = os.path.join(self.dir, "dj-backups")
        self.put("Emrys - CyberStep.mp3", 1)
        self.song = {"rel": "Emrys - CyberStep.mp3", "title": "CyberStep", "artist": "Emrys", "length": 205.0,
                     "genres": ["Dubstep"]}
        self.deck, self.deck2 = self.two()
        self.songs = [self.song, self.other]

    def rows(self, songs=None, usb_items=(), sm=None):
        return [g for g in dupes.groups(self.dir, self.src, songs or self.songs, sm, usb_items=usb_items,
                                        engine=(self.usb, engine.copies_of(self.usb))) if g["where"] in ("engine", "usb")]

    def set_in_engine(self, rel, at, rate=44100.0):
        """Cues set in Engine DJ on The Crate's own row of rel: [(name, seconds)]; rate None: not analysed."""
        import cues
        crate = self.at("../SoundCloud Sync/" + rel)[0][0]
        slots = [[n, x * (rate or 44100.0), b"\xff\xc8\x10\x2e"] for n, x in at]
        slots += [["", -1.0, bytes(4)] for _ in range(8 - len(slots))]
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("UPDATE Track SET isAnalyzed=? WHERE id=?", (1 if rate else 0, crate))
        con.execute("INSERT INTO PerformanceData (trackId, trackData, quickCues) VALUES (?, ?, ?) ON CONFLICT(trackId) "
                    "DO UPDATE SET trackData=excluded.trackData, quickCues=excluded.quickCues",
                    (crate, cues.z(struct.pack(">d", rate) + bytes(16)) if rate else None,
                     cues.quick_build(slots, cues.EMPTY_TAIL)))
        con.close()

    def merge(self, rows, safe_only=False):
        return dupes.engine_merge(self.dir, self.src, self.songs, self.usb,
                                  [[g["keep"], g["gone"], g["seen"]] for g in rows], safe_only=safe_only)


class EngineRows(Fixture):
    def test_each_song_engine_lists_twice_is_one_safe_row_the_crates_copy_kept(self):
        rows = self.rows()
        self.assertEqual([(g["where"], g["keep"], g["gone"], g["lib"], g["safe"], g["chip"]) for g in rows], [
            ("engine", "SoundCloud Sync/Emrys - CyberStep.mp3", "Contents/Emrys/CyberStep/CyberStep.mp3",
             "Emrys - CyberStep.mp3", True, "Twice in Engine DJ"),
            ("engine", "SoundCloud Sync/Someone - Else.mp3", "Contents/Someone/Else/Else.mp3", ELSE, True,
             "Twice in Engine DJ")])
        self.assertEqual([c["lists"] for c in rows[0]["copies"]], [0, 1])  # (the deck's copy is in his "Bass")

    def test_merge_then_undo_that_one_alone(self):
        rows = self.rows()
        self.assertEqual(self.merge(rows), (2, []))
        self.assertEqual(engine.copies_of(self.usb), [])
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", ELSE])  # (his list: The Crate's rows, same spots)
        self.assertEqual(self.rows(), [])
        self.assertEqual(sorted(dupes.engine_merged(self.dir)), sorted(g["gone"] for g in rows))
        self.assertTrue(os.path.isfile(os.path.join(self.usb, rows[0]["gone"])))  # (the deck's file stays)
        self.assertEqual(dupes.engine_unmerge(self.dir, self.usb, rows[1]["gone"]), "")
        self.assertEqual([g["gone"] for g in self.rows()], [rows[1]["gone"]])  # (only that one back)
        self.assertEqual(self.bass(), ["Emrys - CyberStep.mp3", "Else.mp3"])
        self.assertEqual(list(dupes.engine_merged(self.dir)), [rows[0]["gone"]])
        self.assertEqual(dupes.engine_unmerge(self.dir, self.usb, rows[1]["gone"]), "That copy wasn't merged.")
        self.assertEqual(dupes.engine_unmerge(self.dir, self.usb, rows[0]["gone"]), "")
        self.assertEqual(self.bass(), ["CyberStep.mp3", "Else.mp3"])

    def test_two_merges_in_the_same_second_keep_their_own_undo(self):
        rows = self.rows()
        with mock.patch("time.time", lambda: 1_800_000_000.0):
            self.assertEqual(self.merge(rows[:1]), (1, []))
            self.assertEqual(self.merge(self.rows()), (1, []))
        undos = {m["undo"] for m in dupes.engine_merged(self.dir).values()}
        self.assertEqual(len(undos), 2)
        self.assertEqual(dupes.engine_unmerge(self.dir, self.usb, rows[0]["gone"]), "")
        self.assertEqual([g["gone"] for g in self.rows()], [rows[0]["gone"]])

    def test_keep_both_hides_it_and_its_undo_lists_it_again(self):
        gone = self.rows()[0]["gone"]
        dupes.engine_apart(self.dir, gone)
        self.assertEqual([g["gone"] for g in self.rows()], ["Contents/Someone/Else/Else.mp3"])
        self.assertEqual(dupes.engine_unapart(self.dir, gone), "")
        self.assertEqual(len(self.rows()), 2)

    def test_one_changed_since_the_page_showed_it_is_left(self):
        rows = self.rows()
        rows[0]["seen"] = "0" * 12
        self.assertEqual(self.merge(rows[:1]), (0, [("CyberStep.mp3", dupes.CHANGED)]))
        self.assertEqual(len(engine.copies_of(self.usb)), 2)

    def test_cues_he_set_in_engine_on_the_crates_own_row_make_it_his(self):
        for at, rate in (([("Cue 2", 30.0)], 44100.0), ([("Cue 2", 30.0)], None)):  # (analysed or not)
            with self.subTest(rate=rate):
                self.set_in_engine("Emrys - CyberStep.mp3", at, rate)
                self.assertEqual([g["safe"] for g in self.rows()], [False, True])
        rows = self.rows()
        self.assertEqual(self.merge(rows, safe_only=True), (1, [("CyberStep.mp3", "it isn't a safe one any more")]))
        self.assertEqual([g["gone"] for g in self.rows()], ["Contents/Emrys/CyberStep/CyberStep.mp3"])

    def test_one_on_bar_one_alone_or_the_crates_own_cues_in_engine_stay_safe(self):
        self.set_in_engine("Emrys - CyberStep.mp3", [("Cue 1", 0.5), ("Drop 1 (9.1)", 20.0), ("1.1Bars", 0.5)])
        sm = {"songs": {"Emrys - CyberStep.mp3": {"points": [{"s": 0.5}], "down": 0.5, "bar": 1.875}}}
        self.assertEqual([g["safe"] for g in self.rows(sm=sm)], [True, True])

    def test_a_cue_set_in_engine_after_the_page_showed_it_leaves_it(self):
        rows = self.rows()
        self.set_in_engine("Emrys - CyberStep.mp3", [("Drop 1 (9.1)", 20.0)])  # (even one of The Crate's own)
        self.assertEqual(self.merge(rows[:1]), (0, [("CyberStep.mp3", dupes.CHANGED)]))
        self.assertEqual(len(engine.copies_of(self.usb)), 2)

    def test_merge_all_takes_only_the_safe_ones(self):
        rows = self.rows()
        with mock.patch.object(dupes, "spotify", lambda s, fetched: s["rel"] == ELSE):
            self.assertEqual([g["safe"] for g in self.rows()], [True, False])
            self.assertEqual(self.merge(rows, safe_only=True), (1, [("Else.mp3", "it isn't a safe one any more")]))
        self.assertEqual([g["gone"] for g in self.rows()], ["Contents/Someone/Else/Else.mp3"])

    def test_a_song_thrown_back_or_not_in_the_library_is_never_listed(self):
        for name, text in (("usb-thrown.tsv", os.path.join(self.src, ELSE) + "\t2000\n"),
                           ("soulseek-wrong.tsv", "https://x/else\t1\t2000\n"), ("to-buy.tsv", "Else\thttps://x/else\n")):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(text)
        twice = [{"part": "Songs twice on the USB", "where": os.path.join(self.crate, "EDM", ELSE), "fix": "fixable"}]
        self.assertEqual([g["gone"] for g in self.rows(usb_items=twice)], ["Contents/Emrys/CyberStep/CyberStep.mp3"])
        self.assertEqual(self.merge([{"keep": "SoundCloud Sync/" + ELSE, "gone": "Contents/Someone/Else/Else.mp3",
                                      "seen": ""}]), (0, [("Else.mp3", "Engine DJ doesn't list it twice any more")]))
        self.assertEqual(len(engine.copies_of(self.usb)), 2)
        os.replace(os.path.join(self.dir, "to-buy.tsv"), os.path.join(self.dir, "bought.tsv"))
        self.assertEqual([g["gone"] for g in self.rows([self.song])], ["Contents/Emrys/CyberStep/CyberStep.mp3"])


class EngineOnThePage(Fixture):
    """The same through the page's calls (app.py), Engine DJ open or closed."""
    def app(self, open_now):
        import app
        for p in (mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app, "apps_open", side_effect=lambda: set(open_now)),
                  mock.patch.object(app, "usb_plugged", lambda: self.usb), mock.patch.object(app, "dj_run"),
                  mock.patch("dj.library", lambda d, out: list(self.songs)),
                  mock.patch("usbsongs.running", lambda what: "Engine DJ" in open_now),
                  mock.patch.dict(app._engine_seen, {"key": None, "found": []})):
            p.start()
            self.addCleanup(p.stop)
        return app

    def page(self, app):
        return [g for g in app.dupes_now(list(self.songs), {}) if g["where"] == "engine"]

    def test_with_engine_open_a_merge_waits_and_is_done_once_it_closes(self):
        now = {"Engine DJ"}
        app = self.app(now)
        g = self.page(app)[0]
        with open(self.db, "rb") as f:
            was = f.read()
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "merge": True,
                                                        "seen": g["seen"]}))
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), was)  # (nothing written while it's open)
        self.assertEqual(self.page(app)[0]["chip"], "Waits for Engine DJ to close")
        app.dupes_flush()
        self.assertEqual(len(dupes.waiting(self.dir)), 1)
        now.clear()
        app.dupes_flush()
        self.assertEqual(dupes.waiting(self.dir), [])
        self.assertEqual([x["gone"] for x in self.page(app)], ["Contents/Someone/Else/Else.mp3"])
        self.assertEqual(list(dupes.engine_merged(self.dir)), [g["gone"]])

    def test_merge_and_undo_from_the_page(self):
        app = self.app(set())
        g = self.page(app)[0]
        self.assertEqual(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "merge": True,
                                                       "seen": "0" * 12}), dupes.CHANGED)
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "merge": True,
                                                        "seen": g["seen"]}))
        self.assertEqual(len(self.page(app)), 1)
        app.dj_run.assert_not_called()  # (the decks don't follow: Engine's library on the USB was the change)
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "undo": True}))
        self.assertEqual(len(self.page(app)), 2)
        self.assertEqual(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "undo": True}),
                         "That copy wasn't merged.")

    def test_keep_both_from_the_page(self):
        app = self.app(set())
        g = self.page(app)[0]
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "no": True}))
        self.assertEqual(len(self.page(app)), 1)
        self.assertIsNone(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "unno": True}))
        self.assertEqual(len(self.page(app)), 2)

    def test_merge_all_safe_ones_folds_engines_in_the_background(self):
        app = self.app(set())
        rows = self.page(app)
        with mock.patch.object(dupes, "spotify", lambda s, fetched: s["rel"] == ELSE):
            self.assertIsNone(app.dj_post("/api/dj/dupes", {"all": [], "engines": [[g["keep"], g["gone"], g["seen"]]
                                                                                    for g in rows]}))
            for _ in range(200):
                if not app._dupes_job.get("running"):
                    break
                time.sleep(0.05)
        self.assertEqual({k: app._dupes_job[k] for k in ("done", "of", "n")}, {"done": 2, "of": 2, "n": 1})
        self.assertEqual([x["gone"] for x in self.page(app)], ["Contents/Someone/Else/Else.mp3"])

    def test_without_the_usb_nothing_is_done(self):
        app = self.app(set())
        g = self.page(app)[0]
        with mock.patch.object(app, "usb_plugged", lambda: ""):
            self.assertEqual(app.dj_post("/api/dj/dupes", {"engine": [g["keep"], g["gone"]], "merge": True}),
                             "Plug in your USB first.")
        self.assertEqual(len(engine.copies_of(self.usb)), 2)


if __name__ == "__main__":
    unittest.main()
