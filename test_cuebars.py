"""Auto cues on the bar they're named for (cuebars.py): "Drop 1 (17.1)" on bar 17 of the grid the Cue Editor shows.
  1. a song just worked out, or on no deck yet when its grid moves: on the bars of the grid shown
  2. a grid moved in the editor or on the phone: the cues stay, their numbers follow on every library
  3. the command (plan, go, undo): a cue half a bar early, or all off by the same bit, goes onto its line; bars heard
     off the grid, or another tempo, keep the cue on the music and get the number the grid has there; a wrong count of
     bar 1 only gets the number. However the grid came: the Prime 4, rekordbox, the editor, the phone
  4. never a song with anything of yours: a cue set, moved, renamed, deleted or recoloured, an edit on its way, a cue or
     grid changed in rekordbox since the frozen copy, a library that can't be read; an edit saved mid-run wins
  5. undo takes back exactly what it did, where still as it left it, after a run that was cut short too; the next
     sync changes nothing more
  6. cues go to another beat only where the sound agrees: never on rekordbox's phrases alone, never half a beat to
     fit a grid, never where the USB has another beat grid than the one shown
Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_cuebars

Libraries are in memory (test_smartcues.Fake) and temp folders: nothing of yours is read or written."""
import contextlib, copy, io, json, os, re, struct, tempfile, time, unittest
from unittest import mock

import cuebars, cuemend, cues, gridedit, smartcues, smartedit
from test_smartcues import Fake, fake_apply

MAC, DECK, ENGINE = "mac", "usbdb@LEXAR", "engine@LEXAR"
BAR = 2.0  # (120 BPM)
PARTS = [("Intro", 1), ("Build-up", 9), ("Drop", 17), ("Breakdown", 33), ("Build-up", 41), ("Drop", 49), ("Outro", 65)]


def step(*at):
    """How much louder the bass gets around a Drop: nothing but where (beats, dB) says."""
    return {**dict.fromkeys((-4, -2, 0, 2, 4), 0.0), **{d: float(db) for d, db in at}}


class Frozen:
    """The frozen copy, in memory: rekordbox's cues and your grids as they were."""
    def __init__(self, t):
        self.cues = json.loads(json.dumps({r: h["cues"] for r, h in t.mac.have.items()}))
        self.edits = gridedit.load(t.dir)

    def same(self, rel, now, dat, edit):
        return self.cues.get(rel) == (now or {}).get("cues") and self.edits.get(rel) == edit


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.src, self.usb = os.path.join(self.dir, "lib"), os.path.join(self.dir, "LEXAR")
        os.makedirs(self.src)
        os.makedirs(self.usb)
        self.rels = ["one.aiff", "two.aiff", "three.aiff", "four.aiff"]
        for r in self.rels:
            open(os.path.join(self.src, r), "wb").close()
        self.places = [Fake(n, k, {r: {} for r in self.rels}) for n, k in
                       ((MAC, "mac"), (DECK, "usbdb"), (ENGINE, "engine"))]
        self.mac, self.deck, self.eng = self.places
        self.mac.file = os.path.join(self.dir, "master.db")
        self.open, self.starts = False, {}  # (starts: {song: when rekordbox's phrases start in it})
        self.low, self.stick = {}, {}  # ({song: the bass at its Drops, as cuebars.bass says it: with the phrases
        # unless the test says}, {song: the grids the USB has itself, None: Engine's can't be read})
        for p in (mock.patch.object(cues, "apply", fake_apply),
                  mock.patch.object(cues, "gather", lambda *a, **k: (  # (a dry run writes on nothing real)
                      copy.deepcopy(self.places) if cues.DRY else list(self.places), [], [])),
                  mock.patch.object(cues, "smart_find", lambda dir, src, rels, places, budget, data=None, **k: data),
                  mock.patch.object(cues, "crate", lambda src: list(self.rels)),
                  mock.patch.object(cuebars, "_stick", lambda *a: contextlib.nullcontext(self.usb)),
                  mock.patch("usbroles.allowed", lambda *a, **k: True),
                  mock.patch.object(cues, "analyses", lambda mac: {r: r for r in self.rels}),
                  mock.patch.object(cuebars, "phrases", lambda dat: self.starts.get(dat, [])),
                  mock.patch.object(cuebars, "bass", self.bass),
                  mock.patch.object(cuebars, "on_usb", lambda *a: self.stick),
                  mock.patch.object(cuebars, "Frozen", lambda *a: self.frozen)):
            p.start()
            self.addCleanup(p.stop)
        cuemend._memo.clear()

    def tearDown(self):
        cuemend._memo.clear()
        self.tmp.cleanup()

    def path(self, f):
        return os.path.join(self.dir, f)

    def bass(self, path, song, beat):
        rel, out = os.path.basename(path), {}
        for i, p in enumerate(song["points"]):
            if p["label"].startswith("Drop"):
                at = [d for d in (-2, 0, 2) if any(abs(p["s"] + d * beat - t) < 0.01 for t in self.starts.get(rel, ()))]
                out[i] = step(*((d, 24) for d in at))
        return self.low.get(rel, out)

    def load(self, f):
        with open(self.path(f)) as g:
            return json.load(g)

    def grid(self, rel, down, bpm=120.0, how=None):
        """The song's grid: its settled one (how None), or one that came in from how ("you", "engine@LEXAR"...)."""
        if how:
            return gridedit.put(self.dir, rel, bpm, down * 1000, was=(120.0, 500.0), why=how)
        got = cuebars._load(self.path("dj-tempo.json"), {})
        got[rel] = {"grid": gridedit.crate({"bpm": bpm, "ms": down * 1000})}
        with open(self.path("dj-tempo.json"), "w") as f:
            json.dump(got, f)

    def song(self, down=0.5, by=0.0, bar=BAR, **extra):
        """A song worked out with its bar 1 at down, its cues by seconds off those bars."""
        return {"points": [{"s": round(down + (n - 1) * bar + by, 3), "label": w} for w, n in PARTS], "bar": bar,
                "down": down, "lead": 0, "v": smartcues.VERSION, **extra}

    def tagged(self, rel, song):
        """As worked out on the grid the song has settled now."""
        return {**song, "gs": smartedit.gridtag(self.load("dj-tempo.json")[rel], os.path.join(self.src, rel))}

    def place(self, songs, grids=None):
        """Those songs' cues put on every library by an ordinary sync, as The Crate did before (no last check). A song
        counted from rekordbox's first phrase has the others two beats after its cues, unless the test says."""
        for r, s in songs.items():
            self.grid(r, *(grids or {}).get(r, (0.5,)))
            if s.get("early") == "music":
                self.starts[r] = [p["s"] + BAR / 2 for p in s["points"]]
        data = smartcues.load(self.dir)
        data["songs"].update({r: self.tagged(r, s) for r, s in songs.items()})
        smartcues.save(self.dir, data)
        with mock.patch.object(cuebars, "onto", lambda rel, song, *a: song):
            self.sync(smart="all")
        self.frozen = Frozen(self)

    def sync(self, smart=False, **k):
        return cues.sync(self.dir, self.src, self.usb, rels=list(self.rels), smart=smart, keep=True, bars=True,
                         is_open=lambda: False, **k)

    def run_it(self, go=False, listed=(), rest=True):
        return cuebars.run(self.dir, self.src, "", list(listed), rest, go, is_open=lambda: self.open,
                           deck_open=lambda: False)

    def go(self, **k):
        got, at, bad = self.run_it(go=True, **k)
        self.assertEqual(bad, [])
        return got, at

    def undo(self, at=None):
        return cuebars.undo(self.dir, self.src, at, is_open=lambda: self.open, deck_open=lambda: False)

    def set(self, rel, name, ms, key=None):
        """A cue of yours, on every library."""
        for p in self.places:
            k = key or next(k for k in ("hot:H", "hot:G") if not p.cues(rel).get(k))
            p.have[rel]["cues"][k] = {**(p.have[rel]["cues"].get(k) or {}), "ms": ms, "name": name}

    def held(self, place, rel):
        """{the number a cue's name says: where it is, in seconds} in a library."""
        return {re.search(r"([\d.]+)", v["name"]).group(1) if v["name"][0].isdigit() else
                re.search(r"\(([\d.]+)\)", v["name"]).group(1): round(v["ms"] / 1000, 2)
                for v in place.cues(rel).values() if v}

    def right(self, rel, down, bar=BAR, bpm=None):
        """Every bar-named cue sits on its bar of this grid, in every library."""
        for p in self.places:
            got = self.held(p, rel)
            self.assertGreaterEqual(len(got), 5, p.name)
            for n, at in got.items():
                b, k = (int(x) for x in n.split("."))
                self.assertAlmostEqual(at, down + (b - 1) * bar + (k - 1) * bar / 4, delta=0.02, msg=f"{p.name} {n}")

    def record(self, rel):
        return smartedit.load(self.dir)["songs"][rel]

    def all(self):
        return json.loads(json.dumps([{r: h["cues"] for r, h in p.have.items()} for p in self.places]))


class New(Base):
    """1: worked out against the grid shown."""

    def test_a_song_on_no_deck_yet_lands_on_the_grid_it_has_now(self):
        self.grid("one.aiff", 0.5)
        self.grid("one.aiff", 1.5, how="engine@LEXAR")  # (moved after its parts were found, 2 beats later)
        self.grid("two.aiff", 0.5)
        data = smartcues.load(self.dir)
        data["songs"].update({"one.aiff": self.tagged("one.aiff", self.song(early="music")),
                              "two.aiff": self.tagged("two.aiff", self.song())})
        smartcues.save(self.dir, data)
        self.starts["one.aiff"] = [p["s"] + BAR / 2 for p in data["songs"]["one.aiff"]["points"]]
        self.sync(smart="all")
        self.right("one.aiff", 1.5)
        self.assertEqual(self.record("one.aiff")["points"][2]["s"], 33.5)
        self.right("two.aiff", 0.5)

    def test_half_a_bar_off_when_just_worked_out_gets_the_number_there(self):
        self.grid("one.aiff", 1.5)  # (counted from where your own cues sit, half a bar off the grid's lines)
        song = self.song(early="music")
        new = cuebars.onto("one.aiff", song, self.load("dj-tempo.json"), {})
        self.assertEqual([p["s"] for p in new["points"]], [p["s"] for p in song["points"]])
        self.assertEqual(smartedit.bar(new, new["points"][2]["s"]), "16.3")

    def test_worked_out_with_bars_of_its_own_counts_from_the_grid(self):
        song = self.song(down=1.0, gridoff=[1, 0])  # (the bars were heard a beat after the grid's)
        new = cuebars.onto("one.aiff", song, {"one.aiff": {"grid": gridedit.crate({"bpm": 120, "ms": 500})}}, {})
        self.assertEqual([p["s"] for p in new["points"]], [p["s"] for p in song["points"]])
        self.assertEqual((new["down"], new["bar"], new["heard"]), (0.5, 2.0, [1.0, 2.0]))
        self.assertEqual(smartedit.bar(new, new["points"][2]["s"]), "17.2")
        self.assertIs(cuebars.onto("one.aiff", new, {"one.aiff": {"grid": gridedit.crate(
            {"bpm": 120, "ms": 500})}}, {}), new)  # (again: nothing to do)

    def test_every_way_a_song_is_worked_out(self):
        self.grid("one.aiff", 0.5)
        want = [(p["s"], p["label"]) for p in self.song(down=1.0)["points"]]
        with mock.patch.object(smartcues, "points", lambda *a, **k: self.song(down=1.0, gridoff=[1, 0])):
            data = smartcues.find(self.dir, self.src, ["one.aiff"], {})
            for how, got in (("found", data["songs"]["one.aiff"]),
                             ("looked at afresh", smartcues.fresh(self.dir, self.src, "one.aiff"))):
                self.assertEqual((got["down"], got["heard"]), (0.5, [1.0, BAR]), how)
                self.assertEqual([(p["s"], p["label"]) for p in got["points"]], want, how)

    def test_a_redo_keeps_to_the_bars_it_heard(self):
        song = {**self.song(down=1.0), "down": 0.5, "heard": [1.0, BAR]}  # (the grid's: a beat before)
        song = {**song, "put": [p["id"] for p in smartedit.ids(song)]}
        out = smartcues.ruled(song, {"points": [], "till": 150.0})
        self.assertEqual([p["s"] for p in out["points"]], [p["s"] for p in song["points"]])
        self.assertEqual((out["heard"], out["down"]), ([1.0, BAR], 0.5))

    def test_the_grid_is_the_one_the_editor_shows(self):
        import app
        for rel, lead in (("one.aiff", 0), ("m.mp3", 0.048)):
            for down in (0.5, 1.93, 0.06, 7.31):
                for how in (None, "you"):
                    self.grid(rel, down, how=None)
                    if how:
                        self.grid(rel, down + 0.25, how=how)
                    g = cuebars.shown(rel, {"lead": lead}, self.load("dj-tempo.json"), gridedit.load(self.dir))
                    with mock.patch.object(app, "DIR", self.dir):
                        page = app.song_grid(rel, lead)[0]
                    at = page["t0"] + (1 - page["b0"]) % 4 * 60 / page["bpm"] + lead  # (its first downbeat)
                    self.assertAlmostEqual(g["down"], at % 2.0, delta=0.002)
                    self.assertAlmostEqual(g["bar"], 240 / page["bpm"], places=5)
                    self.assertFalse(g["edge"])
                gridedit.save(self.dir, {})


class Follow(Base):
    """2: the editor's and the phone's grid."""

    def follow(self, why):
        import app
        self.place({"one.aiff": self.song()})
        with mock.patch.object(app, "DIR", self.dir), mock.patch.object(app, "OUT", self.src):
            app.grid_apply("one.aiff", 120.0, 1.0, 1, why=why)  # (its bar 1 a beat later)
        before = self.held(self.mac, "one.aiff")
        self.assertIn("17.1", before)
        self.sync()
        for p in self.places:
            got = self.held(p, "one.aiff")
            self.assertEqual(sorted(got.values()), sorted(before.values()), p.name)  # (the music hasn't moved)
            self.assertIn("16.4", got, p.name)
        song = self.record("one.aiff")
        self.assertFalse(song.get("touched"))
        self.assertFalse(any(smartedit.his(song, p) for p in smartedit.ids(song)))
        now = self.all()
        self.sync()
        self.assertEqual(self.all(), now)

    def test_a_grid_moved_in_the_editor(self):
        self.follow("you")

    def test_a_grid_moved_on_the_phone(self):
        self.follow("phone")


class Command(Base):
    """3: what the command puts right."""

    def test_the_cues_go_onto_their_line_wherever_the_grid_was_moved(self):
        for how in ("engine@LEXAR", "mac", "you", "phone", None):  # (None: rekordbox's own grid, read again)
            with self.subTest(how):
                self.setUp()
                self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song()})
                self.grid("one.aiff", 1.5, how=how)  # (half a bar later)
                self.frozen = Frozen(self)
                got, _ = self.run_it()[:2]
                self.assertEqual((got.fits, got.fine), ({"one.aiff": "early"}, 1))
                got, at = self.go()
                self.assertTrue(at)
                self.right("one.aiff", 1.5)
                self.right("two.aiff", 0.5)
                self.assertEqual(self.run_it()[0].fits, {})  # (nothing left to do)

    def early(self, starts):
        """A song whose cues sit half a bar off the lines of the grid shown, with rekordbox's phrases at starts (how
        many beats from each cue)."""
        self.tearDown()  # (each on libraries of its own)
        self.setUp()
        song = self.song(early="music")
        song["points"][0]["label"] = "Start"
        self.place({"one.aiff": song}, {"one.aiff": (1.5,)})
        self.starts["one.aiff"] = [p["s"] + b * BAR / 4 for p, b in
                                   zip(self.record("one.aiff")["points"], starts) if b is not None]

    def test_half_a_bar_off_goes_where_the_music_is(self):
        for beats, words in ((2, "later"), (-2, "earlier")):
            with self.subTest(words):
                self.early((0, None, beats, beats, 1, beats, None))
                was = self.all()
                by = {v["ms"]: v["ms"] + (1000 if v["ms"] == 500 else beats * 500)  # (its start: onto bar 1 always)
                      for v in self.mac.cues("one.aiff").values() if v}
                got, at = self.go(listed=["one.aiff"], rest=False)
                self.assertEqual((got.fits, got.moved), ({"one.aiff": "early"}, {"one.aiff": beats}))
                self.right("one.aiff", 1.5)  # (each on the bar its name says)
                for p, a in zip(self.places, was):
                    self.assertEqual({k: v["ms"] for k, v in p.cues("one.aiff").items()},
                                     {k: by[v["ms"]] for k, v in a["one.aiff"].items()}, p.name)
                self.assertEqual(self.run_it()[0].fits, {})
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    cuebars._tell(got, ["one.aiff"])
                self.assertIn(f"early, 2 beats {words}: 1 (set list 1)", out.getvalue())
                self.undo()
                self.assertEqual(self.all(), was)

    def test_half_a_bar_off_stays_where_the_music_doesnt_say(self):
        for what, starts in (("both ways", (0, 2, -2, 2, 2, 2, 2)), ("one is right", (0, 2, 0, 2, 2, 2, 2)),
                             ("nothing near", (0, 1, 1, 1, None, None, None)), ("the start alone", (2, *[None] * 6)),
                             ("no phrases", (None,) * 7)):
            with self.subTest(what):
                self.early(starts)
                was = self.all()
                for go in (False, True):
                    got = self.run_it(go=go)[0]
                    self.assertEqual((got.fits, got.kept), ({}, {"one.aiff": "mixed"}))
                self.assertEqual(self.all(), was)

    def test_all_off_by_the_same_bit(self):
        self.place({"one.aiff": self.song()}, {"one.aiff": (0.6,)})  # (a fifth of a beat)
        self.assertEqual(self.go()[0].fits, {"one.aiff": "offset"})
        self.right("one.aiff", 0.6)

    def test_only_the_number_is_wrong(self):
        self.place({"one.aiff": self.song(down=0.5 + 4 * BAR, by=0)}, {"one.aiff": (0.5,)})
        data = smartedit.load(self.dir)
        before = sorted(self.held(self.mac, "one.aiff").values())
        self.assertEqual(smartedit.first(data["songs"]["one.aiff"]), 0.5)  # (down is walked back: nothing off yet)
        self.assertEqual(self.run_it()[0].fits, {})
        self.place({"two.aiff": self.song(down=0.5)}, {"two.aiff": (0.5,)})
        song = {**self.record("two.aiff"), "down": 1.0}
        grid = {"bar": BAR, "down": 0.5, "edge": False}
        song["points"] = [{**p, "s": p["s"] + 0.5} for p in song["points"]]
        self.assertEqual(cuebars.fit({**song, "gridoff": [1, 0]}, grid)[0], "heard")
        self.assertEqual(cuebars.fit(song, grid)[0], "mixed")  # (a whole beat: as likely the grid that's off)
        self.assertEqual(cuebars.fit(song, grid, far=True)[0], "offset")
        self.assertEqual(sorted(self.held(self.mac, "one.aiff").values()), before)

    def test_a_number_counted_from_another_first_bar(self):
        self.place({"one.aiff": self.song()}, {"one.aiff": (0.5,)})
        data = smartedit.load(self.dir)
        # the song's count starts two bars in (an old analysis); the grid's own bar 1 is at 0.5
        song = data["songs"]["one.aiff"]
        with mock.patch.object(smartedit, "first", lambda s: 4.5 if s.get("down") == 4.5 else 0.5):
            why, new, move = cuebars.fit({**song, "down": 4.5, "points": song["points"][1:]},
                                         {"bar": BAR, "down": 0.5, "edge": False})
        self.assertEqual((why, move, new["down"]), ("number", 0, 0.5))
        self.assertEqual([p["s"] for p in new["points"]], [p["s"] for p in song["points"][1:]])

    def test_bars_heard_off_the_grid_stay_on_the_music(self):
        self.place({"one.aiff": self.song(down=1.0, gridoff=[1, 0])}, {"one.aiff": (0.5,)})
        before = sorted(self.held(self.deck, "one.aiff").values())
        got, _ = self.go()
        self.assertEqual(got.fits, {"one.aiff": "heard"})
        self.assertIn("1 beat later", got.odd["one.aiff"])
        self.right("one.aiff", 0.5)
        self.assertEqual(sorted(self.held(self.deck, "one.aiff").values()), before)
        self.assertEqual(self.run_it()[0].fits, {})

    def test_another_tempo_keeps_the_place(self):
        self.place({"one.aiff": self.song()}, {"one.aiff": (0.5, 121.0)})
        before = sorted(self.held(self.deck, "one.aiff").values())
        got, _ = self.go()
        self.assertEqual(got.fits, {"one.aiff": "tempo"})
        self.assertEqual(got.odd["one.aiff"], "another tempo: the grid says 121.00 BPM, the music was heard at 120.00")
        self.assertEqual(sorted(self.held(self.deck, "one.aiff").values()), before)
        size = 240 / 121.0
        for p in self.places:
            for n, at in self.held(p, "one.aiff").items():
                b, k = (int(x) for x in n.split("."))
                self.assertLess(abs(at - 0.5 - (b - 1) * size - (k - 1) * size / 4), size / 8 + 0.02, (p.name, n))

    def test_set_list_first_then_the_rest(self):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(early="music")},
                   {"one.aiff": (1.5,), "two.aiff": (1.5,)})
        got, first = self.go(listed=["two.aiff"], rest=False)
        self.assertEqual(list(got.fits), ["two.aiff"])
        two = self.held(self.mac, "two.aiff")
        time.sleep(1.1)  # (a run is known by its second)
        got, rest = self.go(listed=["two.aiff"], rest=True)
        self.assertEqual(list(got.fits), ["one.aiff"])
        runs = self.load("cues-history.json")
        for r, t in zip([r for r in runs if r.get("mend")], ("2026-01-01 10:00:00", "2026-01-01 11:00:00")):
            r["time"] = t  # (two in one second here)
        cues.save(self.path("cues-history.json"), runs)
        self.undo("2026-01-01 11:00:00")
        self.assertEqual(self.held(self.mac, "two.aiff"), two)
        self.assertAlmostEqual(self.held(self.mac, "one.aiff")["17.1"], 32.5, delta=0.01)

    def test_the_set_list_is_the_import_added_last(self):
        with open(self.path("sc-imports.json"), "w") as f:
            json.dump({"imports": [{"added": 10, "tracks": [{"rel": "one.aiff"}]},
                                   {"added": 30, "tracks": [{"rel": "two.aiff"}, {}]},
                                   {"added": 20, "tracks": []}]}, f)
        self.assertEqual(cuebars.set_list(self.dir), ["two.aiff", ""])
        os.remove(self.path("sc-imports.json"))
        self.assertEqual(cuebars.set_list(self.dir), [])

    def test_a_redo_waiting_on_another_song_can_still_be_undone(self):
        """two.aiff was worked out again with rekordbox open; a run that leaves it out comes before the sync that puts
        the new cues in rekordbox. Undo then still brings back what the redo replaced."""
        only = lambda: cues.sync(self.dir, self.src, self.usb, rels=["one.aiff"], smart=False,  # noqa: E731
                                 keep=True, bars=True, is_open=lambda: False)
        for name, between in (("the repair", self.go), ("a sync of part of the library", only)):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song()}, {"one.aiff": (1.5,)})
                was, data = self.all(), smartedit.load(self.dir)
                two = data["songs"]["two.aiff"]
                redid = copy.deepcopy(two)
                smartedit.ids(two)
                two["redid"] = redid
                for p in two["points"][2:4]:
                    p["was"] = smartedit.gone_names(two, p)
                    p["s"] = round(p["s"] + 8.0, 3)
                two["rev"] = two["moved"] = int(two.get("rev") or 0) + 1
                smartcues.save(self.dir, data)
                self.mac.writable = False
                self.sync()
                self.mac.writable = True
                self.frozen = Frozen(self)
                between()
                self.assertIn("redid", self.record("two.aiff"))
                self.sync()
                self.assertNotIn("redid", self.record("two.aiff"))
                self.assertNotEqual([a["two.aiff"] for a in self.all()], [a["two.aiff"] for a in was])
                cues.undo(self.dir, self.src, self.usb, is_open=lambda: False, only=["two.aiff"])
                for p, a in zip(self.places, was):
                    self.assertEqual(p.cues("two.aiff"), a["two.aiff"], p.name)

    def test_a_copy_is_kept_first_and_a_plan_writes_nothing(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        files = lambda: {f: open(self.path(f), "rb").read() for f in os.listdir(self.dir)  # noqa: E731
                         if f.endswith(".json")}
        was, held = files(), self.all()
        self.assertEqual(self.run_it()[0].fits, {"one.aiff": "early"})
        self.assertEqual((files(), self.all()), (was, held))
        self.go()
        kept = [d for d in os.listdir(self.path("dj-backups")) if d.startswith("cue-bars-")]
        self.assertEqual(len(kept), 1)
        for f in ("cues-state.json", "smart-cues.json"):
            with open(os.path.join(self.path("dj-backups"), kept[0], f), "rb") as g:
                self.assertEqual(g.read(), was[f], f)

    def test_undo_takes_all_of_it_back(self):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(down=1.0, gridoff=[1, 0])},
                   {"one.aiff": (1.5,), "two.aiff": (0.5,)})
        was, songs = self.all(), {r: self.record(r) for r in ("one.aiff", "two.aiff")}
        _, at = self.go()
        self.assertNotEqual(self.all(), was)
        self.undo(at)
        self.assertEqual(self.all(), was)
        for r, s in songs.items():
            now = self.record(r)
            self.assertEqual([(p["s"], p["label"]) for p in now["points"]], [(p["s"], p["label"]) for p in s["points"]])
            self.assertEqual((now["down"], now["bar"], now.get("touched")), (s["down"], s["bar"], s.get("touched")))
        self.sync()
        self.assertEqual(self.all(), was)
        self.assertEqual(self.undo(), "Nothing to undo.")

    def test_its_own_writes_are_never_taken_for_yours(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        _, at = self.go()
        self.sync(smart="all")
        self.assertFalse(self.load("smart-cues.json").get("yours"))
        self.undo(at)
        self.sync(smart="all")
        self.assertFalse(self.load("smart-cues.json").get("yours"))

    def test_undo_leaves_what_you_set_since(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        _, at = self.go()
        key = next(k for k, v in self.mac.cues("one.aiff").items() if v["name"].startswith("Drop"))
        for p in self.places:
            p.have["one.aiff"]["cues"][key] = {**p.have["one.aiff"]["cues"][key], "ms": 40000, "name": "mine"}
        self.undo(at)
        self.assertEqual({p.cues("one.aiff")[key]["ms"] for p in self.places}, {40000})

    def test_put_them_back_offers_nothing_after_it(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        self.go()
        got = cuemend.plan(self.dir, smart=False)
        self.assertFalse(got and got.get("n"), got)

    def test_the_next_syncs_change_nothing_and_it_is_still_the_crates(self):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(down=1.0, gridoff=[1, 0])},
                   {"one.aiff": (1.5,), "two.aiff": (0.5,)})
        self.go()
        now = self.all()
        for smart in (False, "all"):
            self.sync(smart=smart)
            self.assertEqual(self.all(), now)
        for r in ("one.aiff", "two.aiff"):
            song = self.record(r)
            self.assertFalse(song.get("touched"))
            self.assertFalse(any(smartedit.his(song, p) for p in smartedit.ids(song)))

    def test_not_with_an_app_open(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        was, self.open = self.all(), True
        self.assertEqual(self.run_it()[0].fits, {"one.aiff": "early"})  # (a plan may)
        with self.assertRaisesRegex(ValueError, "Close rekordbox"):
            self.run_it(go=True)
        self.assertEqual(self.all(), was)

    def test_the_words(self):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(down=1.0, gridoff=[1, 0])},
                   {"one.aiff": (1.5,), "two.aiff": (0.5,)})
        self.set("two.aiff", "mine", 9000)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cuebars._tell(self.run_it(listed=["two.aiff", "one.aiff"], rest=False)[0], ["two.aiff", "one.aiff"])
        self.assertIn("To put right: 1. Left as they are: 1.", out.getvalue())
        self.assertIn("early, 2 beats later: 1 (set list 2)", out.getvalue())
        self.assertIn("1. two: bars were heard starting 1 beat later", out.getvalue())


class Yours(Base):
    """4: a song with anything of yours is left whole, in every library."""

    def left(self, why, change, seen=False):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(early="music")},
                   {"one.aiff": (1.5,), "two.aiff": (1.5,)})
        change()
        if seen:
            self.sync()
            self.frozen = Frozen(self)
        was = json.loads(json.dumps([p.cues("one.aiff") for p in self.places]))
        for go in (False, True):
            got = self.run_it(go=go)[0]
            self.assertIn(got.kept.get("one.aiff"), {why, "yours"}, go)  # (or the song is marked yours by then)
            self.assertEqual(list(got.fits), ["two.aiff"], go)
        self.assertEqual([p.cues("one.aiff") for p in self.places], was)
        self.right("two.aiff", 1.5)

    def drop(self):
        return next(k for k, v in self.mac.cues("one.aiff").items() if v["name"].startswith("Drop"))

    def test_a_cue_you_set(self):
        self.left("own", lambda: self.set("one.aiff", "vocal", 9100), seen=True)

    def test_a_cue_you_moved(self):
        self.left("yours", lambda: self.set("one.aiff", self.mac.cues("one.aiff")[self.drop()]["name"], 33700,
                                            self.drop()), seen=True)

    def test_a_cue_you_renamed(self):
        self.left("yours", lambda: self.set("one.aiff", "big one", 32500, self.drop()), seen=True)

    def test_a_cue_you_deleted(self):
        def gone():
            k = self.drop()
            for p in self.places:
                p.have["one.aiff"]["cues"].pop(k)
        self.left("yours", gone, seen=True)

    def test_on_one_library_alone_and_not_synced_yet(self):  # (rekordbox on the USB, or a deck)
        for what in ("took one out", "took all out", "moved one", "set one"):
            for i in range(len(self.places)):
                self.setUp()
                name, have = self.places[i].name, lambda: self.places[i].have["one.aiff"]["cues"]
                self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
                k = self.drop()
                if what == "took all out":
                    have().clear()
                elif what == "took one out":
                    have().pop(k)
                else:
                    have()[k if what == "moved one" else "hot:H"] = {**have()[k], "ms": 33700, "name": "Drop (17.1)"}
                was = json.loads(json.dumps([p.cues("one.aiff") for p in self.places]))
                for go in (False, True):
                    self.assertEqual(self.run_it(go=go)[0].fits, {}, (what, name, go))
                self.assertEqual([p.cues("one.aiff") for p in self.places], was, (what, name))

    def test_a_song_marked_yours_as_a_whole(self):  # (changed in rekordbox: yourwork.py's mark)
        def mark():
            data = smartedit.load(self.dir)
            data["yours"] = {"one.aiff": 1}
            smartcues.save(self.dir, data)
        self.left("yours", mark)

    def test_a_touched_song(self):
        def touch():
            data = smartedit.load(self.dir)
            data["songs"]["one.aiff"]["touched"] = True
            smartcues.save(self.dir, data)
        self.left("yours", touch)

    def test_changed_in_rekordbox_since_the_frozen_copy(self):
        def there():  # (a colour only: not even a move)
            k = self.drop()
            self.frozen.cues["one.aiff"][k] = {**self.frozen.cues["one.aiff"][k], "color": "#123456"}
        self.left("rekordbox", there)

    def test_a_grid_moved_since_the_frozen_copy(self):
        self.left("rekordbox", lambda: self.grid("one.aiff", 1.5, how="mac"))

    def test_an_edit_on_its_way(self):
        import cueedit
        def edit():
            now = {k: v for k, v in self.mac.cues("one.aiff").items() if v}
            k = self.drop()
            cueedit.queue(self.dir, "one.aiff", now, {**now, k: {**now[k], "ms": 33000}})
        self.left("waiting", edit)

    def test_a_library_that_cant_be_read(self):
        self.left("away", lambda: setattr(self.deck, "failed", ("one.aiff",)))

    def test_an_edit_saved_in_the_middle_wins(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        real, at = cues.preview, self.drop()

        def then(*a, **k):
            out = real(*a, **k)
            if k.get("mend"):  # (after the dry pass, before the write)
                self.set("one.aiff", "mine", 33700, at)
            return out
        with mock.patch.object(cues, "preview", then):
            got = self.run_it(go=True)[0]
        self.assertEqual(got.fits, {})
        self.assertEqual({p.cues("one.aiff")[at]["ms"] for p in self.places}, {33700})
        self.assertEqual(len({v["ms"] for v in self.mac.cues("one.aiff").values()} & {500, 16500}), 2)  # (none moved)


class Sound(Base):
    """6: what the sound and the USB's own grid say (the review of Dec 26: songs of the set list and the rest)."""

    def left(self, why="mixed"):
        was = self.all()
        for go in (False, True):
            got, at, _ = self.run_it(go=go)
            self.assertEqual((got.fits, got.kept, at), ({}, {"one.aiff": why}, None))
        self.assertEqual(self.all(), was)
        return got

    def test_half_a_beat_off_the_grid_is_never_moved(self):
        """Set list 72, 73, 87, 89, 108: the bars were heard 206 to 235 ms off the Mac's grid, the bass comes in on
        today's cue at every Drop, and the USB's own grid has the cues on its lines."""
        for ms in (206, 235, 500):  # (105: a whole beat)
            for stick in (None, [(120.0, 500.0)]):
                with self.subTest((ms, stick)):
                    self.tearDown()
                    self.setUp()
                    self.place({"one.aiff": self.song()}, {"one.aiff": (0.5 + ms / 1000,)})
                    self.low["one.aiff"] = {2: step((0, 24)), 5: step((0, 24))}
                    if stick:
                        self.stick = {"one.aiff": stick}
                    got = self.left("grids" if stick else "mixed")
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        cuebars._tell(got, ["one.aiff"])
                    self.assertEqual(f"  1. one: {ms} ms earlier on the USB" in out.getvalue(), bool(stick))

    def test_the_phrases_alone_are_not_enough(self):
        yes, no, here = step((2, 24)), step(), step((0, 24))
        for what, low in (("on the drop today, 2 of 2 or 3 of 3 (Shelter, A.W.E, DAMAGER)", {2: here, 5: here}),
                          ("one of them on it today", {2: yes, 5: here}),
                          ("no bass comes in anywhere near (set list 20)", {2: no, 5: no}),
                          ("it comes in both here and there (46, 85)", {2: step((0, 10), (2, 8)), 5: yes}),
                          ("it comes in four beats on at one (46)", {2: yes, 5: step((4, 32), (2, 6))}),
                          ("it comes in the other way at one", {2: yes, 5: step((-2, 24))}),
                          ("the sound can't be read", {})):
            with self.subTest(what):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
                self.low["one.aiff"] = low
                self.left()

    def test_one_cue_is_not_enough(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        at = [p["s"] for p in self.record("one.aiff")["points"]]
        self.starts["one.aiff"] = [at[2] + BAR / 2]  # (the first Drop: a phrase and the bass, the same cue)
        self.left()
        self.starts["one.aiff"] = [at[1] + BAR / 2]  # (a phrase at the Build-up, the bass at a Drop: two)
        self.low["one.aiff"] = {2: step((2, 24)), 5: step()}
        self.assertEqual(self.run_it()[0].fits, {"one.aiff": "early"})

    def test_one_phrase_and_the_bass_at_two_drops(self):  # (54)
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        self.starts["one.aiff"] = [self.record("one.aiff")["points"][2]["s"] + BAR / 2]
        self.low["one.aiff"] = {2: step((2, 34)), 5: step((2, 34))}
        self.assertEqual(self.go()[0].moved, {"one.aiff": 2})
        self.right("one.aiff", 1.5)

    def test_the_way_the_bass_and_the_phrases_say(self):
        for beats, was, now in ((2, 0.5, 1.5), (-2, 1.5, 0.5)):  # (32, 51; 65: it swells a bit before that too)
            with self.subTest(beats):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(down=was, early="music")}, {"one.aiff": (now,)})
                pts = self.record("one.aiff")["points"]
                self.starts["one.aiff"] = [p["s"] + beats * BAR / 4 for p in pts[1:]]
                self.low["one.aiff"] = {2: step((beats, 20)), 5: step((beats, 29), (beats - 2, 9))}
                self.assertEqual(self.go()[0].moved, {"one.aiff": beats})
                self.right("one.aiff", now)

    def test_a_song_on_no_deck_yet_only_moves_where_the_sound_agrees(self):
        """The same rule as a song's cues go on a deck the first time (cues.smart_start)."""
        for low, at in (({2: step((0, 24)), 5: step((0, 24))}, 32.5), ({2: step((2, 24)), 5: step((2, 24))}, 33.5)):
            with self.subTest(at):
                self.tearDown()
                self.setUp()
                self.grid("one.aiff", 0.5)
                self.grid("one.aiff", 1.5, how="engine@LEXAR")
                data = smartcues.load(self.dir)
                data["songs"]["one.aiff"] = self.tagged("one.aiff", self.song(early="music"))
                smartcues.save(self.dir, data)
                self.starts["one.aiff"] = [p["s"] + BAR / 2 for p in data["songs"]["one.aiff"]["points"]]
                self.low["one.aiff"] = low
                self.sync(smart="all")
                song = self.record("one.aiff")
                self.assertEqual(song["points"][2]["s"], at)
                self.assertEqual(smartedit.bar(song, at), "17.1" if at == 33.5 else "16.3")

    def test_a_new_song_goes_onto_a_grid_you_set_but_not_half_a_beat_onto_rekordboxs(self):
        for how, at in (("engine@LEXAR", 32.75), (None, 32.5)):
            with self.subTest(how):
                self.tearDown()
                self.setUp()
                self.grid("one.aiff", 0.5)
                self.grid("one.aiff", 0.75, how=how)
                song = cuebars.onto("one.aiff", self.song(), self.load("dj-tempo.json"), gridedit.load(self.dir))
                self.assertEqual(song["points"][2]["s"], at)
                self.assertEqual((song["down"], bool(song.get("heard"))), (0.75, how is None))

    def test_another_grid_on_the_usb(self):
        """A grid changed on the USB alone, in rekordbox or on a deck, before the frozen copy or since."""
        for what, there, says in (("moved", [(120.0, 500.0)], "1000 ms earlier on the USB"),
                                  ("another tempo", [(121.0, 1500.0)], "121.00 BPM on the USB, 120.00 here"),
                                  ("a tempo that changes", [None], "its tempo changes along the song on the USB"),
                                  ("on a deck", [(120.0, 1500.0), (120.0, 1530.0)], "30 ms later on the USB")):
            with self.subTest(what):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song()}, {"one.aiff": (1.5,)})
                self.stick = {"one.aiff": there, "two.aiff": [(120.0, 501.0)]}
                got = self.left("grids")
                self.assertEqual((got.grids, got.fine), ({"one.aiff": says}, 1))

    def test_a_right_song_with_another_grid_on_the_usb_is_listed(self):
        self.place({"one.aiff": self.song()})
        self.stick = {"one.aiff": [(120.0, 740.0)]}
        got = self.run_it()[0]
        self.assertEqual((got.fits, got.kept, got.fine, list(got.grids)), ({}, {}, 1, ["one.aiff"]))

    def test_engines_grids_that_cant_be_read(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        self.stick = None
        self.left("away")

    def test_a_grid_changed_on_the_usb_in_the_middle_wins(self):
        self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(early="music")},
                   {"one.aiff": (1.5,), "two.aiff": (1.5,)})
        real, was = cues.preview, self.all()

        def then(*a, **k):
            out = real(*a, **k)
            if k.get("mend"):  # (after the dry pass, before the write)
                self.stick = {"one.aiff": [(120.0, 1250.0)]}
            return out
        with mock.patch.object(cues, "preview", then):
            got = self.run_it(go=True)[0]
        self.assertEqual((list(got.fits), got.kept), (["two.aiff"], {"one.aiff": "grids"}))
        self.assertEqual([a["one.aiff"] for a in self.all()], [a["one.aiff"] for a in was])
        self.right("two.aiff", 1.5)


class Killed(BaseException):
    pass


class Cut(Base):
    """5: a run stopped halfway (the Mac off, the app quit) is undone like a whole one."""

    def cut(self, name, when):
        """go, stopped in cues.<name>: before it does anything, after the first library, or once it's done."""
        real = getattr(cues, name)

        def stop(*a, **k):
            if cues.DRY:  # (the look before it)
                return real(*a, **k)
            if when == "one library":
                real(a[0], a[1], {n: w for n, w in list(a[2].items())[:1]}, *a[3:], **k)
            elif when == "after":
                real(*a, **k)
            raise Killed
        with mock.patch.object(cues, name, stop), self.assertRaises(Killed):
            self.run_it(go=True)

    def test_stopped_anywhere_undo_takes_it_back(self):
        for name, when in (("apply", "before"), ("apply", "one library"), ("apply", "after"), ("smart_end", "before"),
                           ("smart_end", "after")):
            with self.subTest((name, when)):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(early="music"), "two.aiff": self.song(down=1.0, gridoff=[1, 0])},
                           {"one.aiff": (1.5,), "two.aiff": (0.5,)})
                was, songs = self.all(), {r: self.record(r) for r in ("one.aiff", "two.aiff")}
                self.cut(name, when)
                self.assertEqual(self.all() == was, (name, when) == ("apply", "before"))
                self.assertNotEqual(self.undo(), "Nothing to undo.")
                self.assertEqual(self.all(), was)
                for r, s in songs.items():
                    now = self.record(r)
                    self.assertEqual([(p["s"], p["label"]) for p in now["points"]],
                                     [(p["s"], p["label"]) for p in s["points"]])
                    self.assertEqual((now["down"], now["bar"], now.get("touched")),
                                     (s["down"], s["bar"], s.get("touched")))
                self.sync(smart="all")
                self.assertEqual(self.all(), was)
                self.assertFalse(self.load("smart-cues.json").get("yours"))
                self.assertEqual(self.undo(), "Nothing to undo.")

    def test_a_cue_you_set_after_it_stopped_stays(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        self.cut("apply", "after")
        key = next(k for k, v in self.mac.cues("one.aiff").items() if v["name"].startswith("Drop"))
        for p in self.places:
            p.have["one.aiff"]["cues"][key] = {**p.have["one.aiff"]["cues"][key], "ms": 40000, "name": "mine"}
        self.undo()
        self.assertEqual({p.cues("one.aiff")[key]["ms"] for p in self.places}, {40000})

    def test_undo_after_the_next_sync_too(self):
        """(The next sync comes before anyone presses Undo: every cue still goes back where it was.)"""
        for name, when in (("apply", "one library"), ("apply", "after"), ("smart_end", "after")):
            with self.subTest((name, when)):
                self.tearDown()
                self.setUp()
                self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
                was = self.all()
                self.cut(name, when)
                self.sync(smart="all")
                self.undo()
                self.assertEqual(self.all(), was)

    def test_a_whole_run_is_on_file_once(self):
        self.place({"one.aiff": self.song(early="music")}, {"one.aiff": (1.5,)})
        _, at = self.go()
        runs = [r for r in self.load("cues-history.json") if r.get("mend")]
        self.assertEqual([(r["time"], "cut" in r) for r in runs], [(at, False)])


class Usb(unittest.TestCase):
    """The beat grids the USB has itself: rekordbox's analysis files there, Engine DJ's own where moved on a deck."""

    def test_read(self):
        import anlz
        with tempfile.TemporaryDirectory() as d:
            def dat(name, body):
                with open(os.path.join(d, name), "wb") as f:
                    f.write(b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes(16) + body)
                return os.path.join(d, name)
            grid = {"bpm": 140.0, "first": 0.05, "bar": 0, "secs": 9, "lead": 0}
            files = {"a.mp3": [dat("a.DAT", anlz.pqtz(grid)), "gone.EXT"],
                     "none.mp3": [dat("n.DAT", b"")], "gone.mp3": [os.path.join(d, "no.DAT")], "new.mp3": []}
            usb = Fake("usbanlz@LEXAR", "usbanlz", {r: {} for r in files})
            for r, f in files.items():
                usb.have[r]["files"] = f
            eng = mock.Mock(moved={"a.mp3", "e.mp3"}, have={"a.mp3": (140.0, 261.0, 5), "e.mp3": (120.0, 10.0, 5)})
            places, rels = [usb, Fake("engine@LEXAR", "engine", {})], [*files, "e.mp3"]
            with mock.patch.object(gridedit, "engine_place", lambda job, songs, bad, clock: eng):
                got = cuebars.on_usb(places, d, d, rels, {})
            self.assertAlmostEqual(got["a.mp3"][0][0], 140.0)
            self.assertAlmostEqual(got["a.mp3"][0][1], 81.0, delta=1)
            self.assertEqual(got["a.mp3"][1:], [(140.0, 261.0)])
            self.assertEqual((got["none.mp3"], got["gone.mp3"], got["e.mp3"]), ([None], [None], [(120.0, 10.0)]))
            self.assertNotIn("new.mp3", got)

            def broken(job, songs, bad, clock):
                bad.append("PROBLEM")
            with mock.patch.object(gridedit, "engine_place", broken):
                self.assertIsNone(cuebars.on_usb(places, d, d, rels, {}))
            self.assertEqual(list(cuebars.on_usb(places[:1], d, "", ["new.mp3"], {})), [])


class Bass(unittest.TestCase):
    """The bass heard in a real file: a kick and bass that come in two beats after the Drop's cue."""

    def test_heard(self):
        import wave
        import numpy as np
        with tempfile.TemporaryDirectory() as d:
            f, sr = os.path.join(d, "x.wav"), 22050
            t = np.arange(sr * 20) / sr
            x = 0.05 * np.sin(2 * np.pi * 1500 * t) + 0.6 * np.sin(2 * np.pi * 55 * t) * (t >= 9.0)
            with wave.open(f, "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
                w.writeframes((x * 32000).astype("<i2").tobytes())
            song = {"points": [{"s": 4.0, "label": "Intro"}, {"s": 8.0, "label": "Drop"}], "lead": 0}
            got = cuebars.bass(f, song, 0.5)
            self.assertEqual(list(got), [1])
            self.assertEqual(max(got[1], key=got[1].get), 2)
            self.assertGreater(got[1][2] - max(v for d, v in got[1].items() if d != 2), 12)
            self.assertEqual(cuebars.bass(os.path.join(d, "no.wav"), song, 0.5), {})
            self.assertEqual(cuebars.bass(f, {"points": song["points"][:1], "lead": 0}, 0.5), {})


class Phrases(unittest.TestCase):
    def test_a_song_rekordbox_hasnt_looked_at(self):
        self.assertEqual(cuebars.phrases(""), [])
        self.assertEqual(cuebars.phrases("/no/such/ANLZ0000.DAT"), [])


class Copy(unittest.TestCase):
    """The frozen copy: rekordbox's cues, its beat grid (.DAT) and your grids, each compared."""

    def test_same(self):
        with tempfile.TemporaryDirectory() as d:
            def dat(at, beats, more=b""):
                os.makedirs(os.path.dirname(at), exist_ok=True)
                tag = b"PQTZ" + struct.pack(">II", 24, 12 + len(beats)) + beats
                with open(at, "wb") as f:
                    f.write(b"PMAI" + struct.pack(">II", 28, 0) + bytes(16) + more + tag)
                return at
            f = cuebars.Frozen.__new__(cuebars.Frozen)
            f.at, f.edits = d, {"e.mp3": {"bpm": 120, "ms": 1}}
            cue = {"hot:A": {"ms": 1, "name": "x"}}
            f.songs = {r: {"cues": cue, "anlz": "/PIONEER/a.DAT"} for r in ("a.mp3", "e.mp3")}
            dat(os.path.join(d, "share", "PIONEER", "a.DAT"), b"12345678")
            now = {"cues": cue, "anlz": "/PIONEER/a.DAT"}
            same = dat(os.path.join(d, "n", "same.DAT"), b"12345678", b"PPTH" + struct.pack(">II", 12, 16) + b"path")
            other = dat(os.path.join(d, "n", "other.DAT"), b"12345679")
            self.assertTrue(f.same("a.mp3", now, same, None))  # (another part of the file: not the grid)
            self.assertFalse(f.same("a.mp3", now, other, None))
            self.assertFalse(f.same("a.mp3", now, None, None))
            self.assertFalse(f.same("a.mp3", {**now, "cues": {}}, same, None))
            self.assertFalse(f.same("a.mp3", now, same, {"bpm": 120, "ms": 9}))
            self.assertTrue(f.same("e.mp3", now, same, {"bpm": 120, "ms": 1}))
            self.assertFalse(f.same("e.mp3", now, same, None))
            self.assertFalse(f.same("new.mp3", now, same, None))
            self.assertFalse(f.same("a.mp3", None, None, None))

    def test_a_copy_without_its_parts_is_refused(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(ValueError, "master.db"):
            cuebars.Frozen(d, d, [])


if __name__ == "__main__":
    unittest.main()
