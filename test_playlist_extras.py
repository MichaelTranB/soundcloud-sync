"""Songs you put into a synced SoundCloud playlist yourself stay in it (extras.py), on every run and every deck.

Temp folders only, with a made-up user's library (test_list_guard.Base)."""
import json, os, shutil, subprocess, unittest
from unittest import mock

import dj, extras, keeplists, twins
from test_list_guard import Base as Lists, PL, PL2, row, url, wav

NODE = shutil.which("node")
HERE = os.path.dirname(os.path.abspath(__file__))
MINE, MINE2 = "Vela Koss - Paper Moon (VIP).wav", "Ürsa - Low Tide.wav"


class Base(Lists):
    def setUp(self):
        super().setUp()
        for rel in (MINE, MINE2):
            self.song(rel)

    def song(self, rel):
        wav(os.path.join(self.src, rel))
        with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:
            f.write(rel + "\n")

    def two(self):  # 1-15 in one playlist, 16-20 in another
        self.listing(range(1, 16), two=range(16, 21))


class Stays(Base):
    def test_it_stays_at_the_end_run_after_run(self):
        self.assertEqual(self.run_once()[PL], self.rels)
        self.assertEqual(extras.add(self.d, PL, [MINE, MINE2, MINE]), 2)
        for _ in range(3):
            self.assertEqual(self.run_once()[PL], self.rels + [MINE, MINE2])
            self.assertEqual(self.deck[PL], self.rels[:-1] + [MINE, MINE2])  # (the USB's lists too)
        self.assertEqual(self.said, [])
        self.assertNotIn(dj.SOUNDCLOUD, self.run_once())  # (one playlist: no list of all of them)

    def test_the_genre_lists_and_all_songs_stay_as_they_were(self):
        before = self.run_once()
        extras.add(self.d, PL, [MINE])
        after = self.run_once()
        self.assertEqual({n: l for n, l in after.items() if n != PL}, {n: l for n, l in before.items() if n != PL})

    def test_a_shorter_listing_leaves_it_in(self):
        extras.add(self.d, PL, [MINE])
        self.run_once()
        self.playlist(range(5, 21))
        self.listing(range(5, 21))
        self.assertEqual(self.run_once()[PL], self.rels[4:] + [MINE])

    def test_it_never_holds_a_list_or_counts_as_lost(self):
        self.playlist(range(1, 4)), self.listing(range(1, 4))
        extras.add(self.d, PL, [MINE, MINE2])
        self.run_once()
        self.assertEqual([r for r, m in keeplists.songs(keeplists.load(self.d)).items() if m["in"]], self.rels[:3])
        extras.remove(self.d, PL, [MINE, MINE2])  # (2 of 5 songs: a held list if they had counted)
        self.assertEqual(self.run_once()[PL], self.rels[:3])
        self.assertEqual(self.said, [])

    def test_a_held_list_keeps_it_too(self):
        extras.add(self.d, PL, [MINE])
        self.run_once()
        self.listing(range(1, 13)), self.put(".playlist", "")
        self.assertEqual(self.run_once()[PL], self.rels + [MINE])
        self.listing([])  # (the list not made at all this run)
        self.assertEqual(self.run_once()[PL], self.rels + [MINE])

    def test_no_double_when_soundcloud_lists_it_later(self):
        extras.add(self.d, PL, [self.rels[2], MINE])
        self.playlist([1, 2, *range(4, 21)]), self.listing([1, 2, *range(4, 21)])
        self.assertEqual(self.run_once()[PL], [r for r in self.rels if r != self.rels[2]] + [self.rels[2], MINE])
        self.playlist(range(1, 21)), self.listing(range(1, 21))
        self.assertEqual(self.run_once()[PL], self.rels + [MINE])  # (SoundCloud's place)

    def test_two_playlists(self):
        self.two()
        extras.add(self.d, PL2, [MINE, self.rels[0]])
        extras.add(self.d, PL, [MINE])
        got = self.run_once()
        self.assertEqual(got[PL], self.rels[:15] + [MINE])
        self.assertEqual(got[PL2], self.rels[15:] + [MINE, self.rels[0]])  # (one from the other playlist as well)
        self.assertEqual(got[dj.SOUNDCLOUD], self.rels + [MINE])  # (each once)
        self.assertEqual(self.run_once(), got)
        self.assertEqual(self.said, [])

    def test_a_playlist_brought_in_by_its_link(self):
        with open(os.path.join(self.d, "sc-imports.json"), "w") as f:
            json.dump({"imports": [{"id": "1", "url": "https://soundcloud.com/x/sets/y", "title": "Rooftop",
                                    "tracks": [{"url": url(1), "rel": self.rels[0]}]}]}, f)
        extras.add(self.d, "Rooftop", [MINE])
        songs = dj.library(self.d, self.src)
        lists = dict(dj.playlists(songs, dj.genres.load(self.d), dj.came_lists(self.d)))
        self.assertEqual([s["rel"] for s in lists["Rooftop"]], [self.rels[0], MINE])


class Files(Base):
    def test_a_moved_file_keeps_its_place(self):
        extras.add(self.d, PL, [MINE, MINE2])
        self.put(dj.CACHE, json.dumps({r: {} for r in (MINE, MINE2)}))  # (songs listened to: a move is seen from there)
        self.run_once()
        os.makedirs(os.path.join(self.src, "Crates"))
        new = "Crates/" + MINE
        os.rename(os.path.join(self.src, MINE), os.path.join(self.src, new))
        with open(os.path.join(self.d, "safety-ok.tsv"), "a") as f:  # (the safety check's next look)
            f.write(new + "\n")
        self.assertEqual(self.run_once()[PL], self.rels + [new, MINE2])
        self.assertEqual(extras.load(self.d), {PL: [extras.nfc(new), extras.nfc(MINE2)]})

    def test_follow_never_leaves_a_double(self):
        extras.add(self.d, PL, ["a.wav", "b.wav", "c.wav"])
        extras.follow(self.d, [("b.wav", "a.wav")])
        self.assertEqual(extras.load(self.d), {PL: ["b.wav", "c.wav"]})

    def test_a_file_gone_is_skipped_and_back_when_it_is(self):
        extras.add(self.d, PL, [MINE])
        self.run_once()
        away = os.path.join(self.home, "away.wav")
        os.rename(os.path.join(self.src, MINE), away)
        self.assertEqual(self.run_once()[PL], self.rels)
        self.assertEqual(self.run_once()[PL], self.rels)
        os.rename(away, os.path.join(self.src, MINE))
        self.assertEqual(self.run_once()[PL], self.rels + [MINE])

    def test_a_name_spelt_the_other_way_is_the_same_song(self):
        import unicodedata
        rel = unicodedata.normalize("NFD", "Ásta - Hús.wav")
        self.song(rel)
        extras.add(self.d, PL, [rel])
        self.assertEqual(len(self.run_once()[PL]), self.N + 1)

    def test_a_merged_duplicate_hands_its_place_on_and_undo_puts_it_back(self):
        extras.add(self.d, PL, [MINE, "x.wav"])
        extras.add(self.d, PL2, [MINE, MINE2])
        before = extras.load(self.d)
        took = twins.carry(self.d, {"rel": MINE2, "key": "k"}, {"rel": MINE, "key": "g"})
        self.assertEqual(extras.load(self.d), {PL: [extras.nfc(MINE2), "x.wav"], PL2: [extras.nfc(MINE2)]})
        twins.uncarry(self.d, {"keep": MINE2, "gone": MINE, "took": json.loads(json.dumps(took))})
        self.assertEqual(extras.load(self.d), before)

    def test_a_file_that_wont_read_is_never_written_over(self):
        self.put(extras.FILE, "{oops")
        with self.assertRaises(extras.Damaged):
            extras.add(self.d, PL, [MINE])
        self.assertEqual(self.run_once()[PL], self.rels)
        self.assertTrue(extras.problem(self.d))
        with open(os.path.join(self.d, extras.FILE)) as f:
            self.assertEqual(f.read(), "{oops")


class Asked(Base):
    """The one call the pages make: POST /api/my-playlists {"op": "add", "id": "sc:<playlist>", "keys": [rel]}."""

    def setUp(self):
        super().setUp()
        import app
        self.app, self.changed = app, []
        for p in (mock.patch.object(app, "DIR", self.d), mock.patch.object(app, "OUT", self.src),
                  mock.patch.object(app, "dj_change", lambda *a: self.changed.append(a))):
            p.start()
            self.addCleanup(p.stop)

    def do(self, op, name, *keys):
        return self.app.my_lists_do({"op": op, "id": "sc:" + name, "keys": list(keys)})

    def view(self):
        return {p["name"]: (p["n"], p["extras"]) for p in self.app.synced_view()}

    def test_add_and_remove(self):
        self.two()
        self.assertEqual(self.view(), {PL: (15, []), PL2: (5, [])})
        got, err = self.do("add", PL, MINE, self.rels[0], "nope.wav")
        self.assertEqual((err, got["n"]), (None, 1))  # (never one SoundCloud lists there, nor one not here)
        self.assertEqual([(p["id"], p["n"], p["extras"]) for p in got["synced"]], [("sc:" + PL, 16, [MINE]), ("sc:" + PL2, 5, [])])
        self.assertEqual(self.do("add", PL, MINE)[0]["n"], 0)
        self.assertEqual({l["name"]: l["files"] for l in self.app.deck_lists()}[PL], self.rels[:15] + [MINE])
        self.assertEqual(self.do("remove", PL, self.rels[0])[0]["n"], 0)  # (a synced song isn't taken out here)
        self.assertEqual(self.do("remove", PL, MINE)[0]["n"], 1)
        self.assertEqual(self.view()[PL], (15, []))
        self.assertEqual(len(self.changed), 2)  # (each change goes on to the decks)

    def test_only_synced_playlists_and_only_these_two(self):
        self.assertEqual(self.do("add", "House", MINE)[1], "That playlist is gone.")
        for op in ("rename", "delete", "move", "usb"):
            self.assertEqual(self.do(op, PL, MINE)[1], "bad request")
        self.assertEqual(extras.load(self.d), {})

    def test_one_that_soundcloud_lists_now_isnt_taken_out_here(self):
        self.do("add", PL, MINE)
        extras.add(self.d, PL, [self.rels[3]])
        self.assertEqual(self.view()[PL], (21, [MINE]))

    def test_the_phone_and_the_mac_get_them(self):
        got = {}
        h = self.app.Handler.__new__(self.app.Handler)
        h.path, h.headers = "/m/api/my-playlists", {"Host": f"localhost:{self.app.PORT}"}
        h.send = lambda code, reply, kind="": got.update(code=code, reply=reply)
        h.phone_get()
        self.assertEqual((got["code"], [p["name"] for p in got["reply"]["synced"]]), (200, [PL]))
        h.phone_post({"op": "add", "id": "sc:" + PL, "keys": [MINE]})
        self.assertEqual((got["code"], got["reply"]["n"]), (200, 1))


@unittest.skipUnless(NODE, "needs node")
class Menu(unittest.TestCase):
    def test_the_mac_menu(self):
        with open(os.path.join(HERE, "mylists.js"), encoding="utf-8") as f:
            js = f.read()
        r = subprocess.run([NODE, "-e", """
const window = globalThis, sent = [], said = []; globalThis.dispatchEvent = () => {}; globalThis.CustomEvent = function () {};
let extras = [];
globalThis.fetch = async (u, o) => { if (o) { const b = JSON.parse(o.body); sent.push(b); extras = b.op === 'add' ? b.keys : []; }
  return { ok: true, json: async () => ({ n: 1, lists: [{ id: 'p1', name: 'Warm up', n: 3 }], synced: [{ id: 'sc:Late', name: 'Late', n: 5, extras }] }) }; };
%s
(async () => {
  const out = [], look = async f => { const m = await myLists.pick(f, t => said.push(t)); out.push(m.map(x => x === '-' ? '-' : x.label)); return m; };
  await (await look(['a.mp3']))[1].run();
  await (await look(['a.mp3']))[1].run();
  extras = ['a.mp3']; await myLists.get(true); await look(['b.mp3']); await look(['a.mp3', 'b.mp3']);
  console.log(JSON.stringify([out, sent, said]));
})();""" % js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        out, sent, said = json.loads(r.stdout)
        plain = ["Warm up", "Late", "-", "New playlist…"]
        self.assertEqual(out, [plain, ["Warm up", "Remove from Late", "-", "New playlist…"], plain, plain])
        self.assertEqual(sent, [{"op": o, "id": "sc:Late", "keys": ["a.mp3"]} for o in ("add", "remove")])
        self.assertEqual(said, ["Added to Late.", "Removed from Late."])

    def test_the_phones_sheet(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("  let adding = '';")
        part = html[i:html.index("  const drawFind = ", i)]
        self.assertIn("window.crateAddTo", part)
        r = subprocess.run([NODE, "-e", """
const window = globalThis, els = {}, out = [], sent = [], said = []; let own = [{ id: 'm1', name: 'Mine', items: [] }], home = 'the Mac', down = false;
const $ = s => els[s] ||= { showModal() { this.up = true; }, close() { this.up = false; } }, esc = x => x, count = () => '', inIt = () => false, no = r => r.no, flip = async () => ({});
const line1 = (attr, t, a, is) => t + '|' + a + '|' + is + ';', toast = t => said.push(t), ask = o => out.push(o), loadLists = () => out.push('lists again');
const ownLists = { can: () => true, look: () => own }, lists = [{ name: 'Late', files: ['x.mp3', 'a.mp3'] }, { name: 'Early', files: ['b.mp3', 'y.mp3'] }];
let got = { Late: ['a.mp3'], Early: [] };
const api = async (u, b) => { if (down) throw new Error('off'); if (b) { sent.push(b); const n = b.id.slice(3); got[n] = b.op === 'add' ? [...got[n], ...b.keys] : got[n].filter(k => !b.keys.includes(k)); }
  return { synced: Object.keys(got).map(n => ({ id: 'sc:' + n, name: n, n: 2 + got[n].length, extras: got[n] })) }; };
Object.defineProperty(globalThis, 'HOME', { get: () => home });
%s
const tap = id => $('#plToRows').onclick({ target: { closest: s => s === '[data-sc]' ? { dataset: { sc: id } } : null } });
(async () => {
  const rows = () => out.push($('#plToRows').innerHTML);
  await addTo('a.mp3'); rows(); await tap('sc:Late'); rows(); await tap('sc:Early'); rows();
  await addTo('b.mp3'); rows();
  down = true; await tap('sc:Late'); await addTo('a.mp3'); rows();
  down = false; own = []; home = 'the cloud'; await addTo('a.mp3');
  console.log(JSON.stringify([out, sent, said]));
})();""" % part], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-900:])
        out, sent, said = json.loads(r.stdout)
        self.assertEqual(out, [
            "Mine||false;Late|3 songs|true;Early|2 songs|false;", "lists again",
            "Mine||false;Late|2 songs|false;Early|2 songs|false;", "lists again",
            "Mine||false;Late|2 songs|false;Early|3 songs|true;",
            "Mine||false;Late|2 songs|false;",  # (SoundCloud lists b.mp3 in Early itself: not offered)
            "Mine||false;", {"items": ["a.mp3"]}])
        self.assertEqual([(b["op"], b["id"]) for b in sent], [("remove", "sc:Late"), ("add", "sc:Early")])
        self.assertEqual(said, ["Your Mac can't be reached. Try again."])


if __name__ == "__main__":
    unittest.main()
