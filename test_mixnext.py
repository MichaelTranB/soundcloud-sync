"""What mixes next (mixnext.js, Lexicon's Ghost Curator), run in node, plus where the pages load it."""
import json, os, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node") or ("/opt/homebrew/bin/node" if os.path.exists("/opt/homebrew/bin/node") else None)
JS = open(os.path.join(HERE, "mixnext.js"), encoding="utf-8").read()


def page(name):
    return open(os.path.join(HERE, name), encoding="utf-8").read()


def mix(seed, songs):
    """crateMix.next(seed, songs) in node: the ids it picks, best first."""
    code = JS + "\nconst m = module.exports; process.stdout.write(JSON.stringify(m.next(%s, %s).map(s => s.file)));" % (
        json.dumps(seed), json.dumps(songs))
    r = subprocess.run([NODE, "-e", "const module = {exports: {}};\n" + code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout)


def song(file, tone, bpm, energy=0):
    return {"file": file, "tone": tone, "bpm": bpm, "energy": energy}


@unittest.skipUnless(NODE, "needs node")
class WhatMixesNext(unittest.TestCase):
    SEED = song("seed", "Am", 124, 5)  # 8A

    def test_key_fits_the_wheel_and_a_clash_never_shows(self):
        got = mix(self.SEED, [song("same", "Am", 124), song("up", "Em", 124), song("down", "Dm", 124),
                              song("relative", "C", 124), song("clash", "F#", 124), song("far", "Bm", 124)])
        self.assertEqual(set(got), {"same", "up", "down", "relative"})
        self.assertEqual(got[0], "same")  # the same key first

    def test_the_wheel_wraps_12_to_1(self):
        got = mix(song("s", "12A", 124), [song("one", "1A", 124), song("eleven", "11A", 124), song("two", "2A", 124)])
        self.assertEqual(set(got), {"one", "eleven"})

    def test_tempo_within_6_percent_half_and_double_time_count(self):
        got = mix(self.SEED, [song("near", "Am", 130), song("half", "Am", 62), song("double", "Am", 248),
                              song("too_fast", "Am", 133), song("no_tempo", "Am", 0)])
        self.assertEqual(set(got), {"near", "half", "double"})  # 133 is 7.3% off; a song with no tempo never

    def test_energy_the_same_or_one_up_comes_first(self):
        got = mix(self.SEED, [song("down2", "Am", 124, 3), song("up1", "Am", 124, 6), song("same", "Am", 124, 5),
                              song("up3", "Am", 124, 8)])
        self.assertEqual(set(got[:2]), {"same", "up1"})
        self.assertEqual(got[-1] in ("down2", "up3"), True)

    def test_close_tempo_beats_far_tempo(self):
        got = mix(self.SEED, [song("far", "Am", 131, 5), song("near", "Am", 124.5, 5)])
        self.assertEqual(got, ["near", "far"])

    def test_the_song_itself_is_never_listed_and_at_most_10(self):
        many = [song("s%d" % i, "Am", 124, 5) for i in range(15)] + [dict(self.SEED)]
        got = mix(self.SEED, many)
        self.assertEqual(len(got), 10)
        self.assertNotIn("seed", got)

    def test_unknown_keys_only_fill_a_short_list(self):
        fits = [song("k%d" % i, "Am", 124) for i in range(3)]
        got = mix(self.SEED, fits + [song("u%d" % i, "", 124) for i in range(10)])
        self.assertEqual(len(got), 8)  # 3 that fit, topped up to 8
        self.assertEqual(got[:3], ["k0", "k1", "k2"])
        full = [song("k%d" % i, "Am", 124) for i in range(9)]
        self.assertEqual(mix(self.SEED, full + [song("u", "", 124)]), ["k%d" % i for i in range(9)])

    def test_a_song_with_no_key_or_tempo_gets_nothing(self):
        self.assertEqual(mix(song("s", "", 0), [song("a", "Am", 124)]), [])

    def test_phone_rows_work_too(self):
        code = JS + """
const m = module.exports;
const seed = {f: 'a', k: 'Am', bpm: 124, e: 5}, rows = [{f: 'b', k: '8A', bpm: 125, e: 6}, {f: 'c', k: 'F#', bpm: 124, e: 5}];
process.stdout.write(JSON.stringify(m.next(seed, rows).map(s => s.f)));"""
        r = subprocess.run([NODE, "-e", "const module = {exports: {}};\n" + code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["b"])

    def test_energy_search_words(self):
        code = JS + """
const w = module.exports.energyWord, t = (q, n) => { const f = w(q); return f ? f(n) : null; };
process.stdout.write(JSON.stringify([t('e7', 7), t('e7', 8), t('E7+', 10), t('e7+', 6), t('e5-7', 6), t('e7-5', 5),
  t('e5-7', 8), t('e1', 10), t('e10', 10), t('e1', 0), t('edm', 5), t('e11', 5)]));"""
        r = subprocess.run([NODE, "-e", "const module = {exports: {}};\n" + code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [True, False, True, False, True, True, False, False, True, False, None, None])


class WherePagesLoadIt(unittest.TestCase):
    def test_both_searches_use_the_energy_words(self):
        self.assertIn("nrg(w)(s.energy)", page("dj.html"))
        self.assertIn("nrg(w)(s.e)", page("m.html"))

    def test_the_phone_page_carries_the_same_copy(self):
        m = page("m.html")
        start = m.index('<script id="mixnext">\n') + len('<script id="mixnext">\n')
        self.assertEqual(m[start:m.index("</script>", start)], JS)

    def test_the_mac_serves_it_and_the_library_manager_loads_it(self):
        self.assertIn('"/mixnext.js"', page("app.py"))
        self.assertIn('<script src="/mixnext.js"></script>', page("dj.html"))

    def test_every_page_offers_it(self):
        self.assertIn("label: 'What mixes next'", page("dj.html"))
        self.assertIn("label: 'What mixes next'", page("cueeditor.js"))
        self.assertIn('<summary>What mixes next</summary>', page("m.html"))

    def test_add_to_playlist_reuses_the_playlist_actions(self):
        self.assertIn("myLists.pick([s.file]", page("dj.html"))
        self.assertIn("myLists.pick([f.file]", page("cueeditor.js"))
        self.assertIn("window.crateAddTo = open;", page("m.html"))


if __name__ == "__main__":
    unittest.main()
