"""The phone's Cue Editor: the beat grid shows on the waveform and the bar you are on is a number, m.html run in node.

Dec 25, Michael: "I don't see any grid lines on the mobile version of cue editor" (they were drawn first, so the
waveform covered them) and "needs to show me what bar I'm on too number wise".
"""
import json, os, re, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
PHONE = open(os.path.join(HERE, "m.html"), encoding="utf-8").read()


def part(start, end):
    a = PHONE.index(start)
    return PHONE[a:PHONE.index(end, a)]


CODE = part("const per = g =>", "// ---- move to bar") + part("function drawBands(", "function size(") + \
    part("const BEATS =", "function draw() {") + part("function draw() {", "\n}\n") + "\n}\n"

# A canvas that writes down what is drawn, in order; the screen is an iPhone's (three real dots to each CSS one)
STUB = """
const devicePixelRatio = 3, LOOP_TINT = 'tint', LETTERS = 'ABCDEFGH', BANDS = [['low', 'wave'], ['mid', 'wave'], ['high', 'wave']];
const face = c => 'cue', A = { currentTime: AT }, texts = {};
const pen = log => ({ fillStyle: '', font: '', textAlign: 'start', ys: [], beginPath() { this.ys = []; }, moveTo(x, y) { this.ys.push(y); }, lineTo(x, y) { this.ys.push(y); }, closePath() {},
  fill() { log.push({ what: 'shape', color: this.fillStyle, top: this.ys.reduce((a, b) => Math.min(a, b)), low: this.ys.reduce((a, b) => Math.max(a, b)) }); },
  fillRect(x, y, w, h) { log.push({ what: 'box', color: this.fillStyle, x, y, w, h }); },
  fillText(s, x, y) { log.push({ what: 'text', color: this.fillStyle, s, x, y, middle: this.textAlign === 'center' }); } });
const logs = { '#wave': [], '#over': [] }, SIZE = { '#wave': [W, 164], '#over': [W, 38] };
const $ = id => ({ id, set textContent(s) { texts[id] = s; } });
const size = el => [pen(logs[el.id]), ...SIZE[el.id]];
const loud = () => new Float32Array(400000).fill(1), lv = { low: loud(), mid: loud(), high: loud() };
const cur = { grid: GRID, loop: null, mem: [], pads: [{ s: 62.448 }], W: { rate: 150, secs: 220, gain: { low: 1, mid: 1, high: 1 }, lv: [lv] } };
"""


def look(at, w=390, grid={"bpm": 100, "t0": 0.048, "b0": 1}):
    """What draw() puts on the screen: the close-up's log, the whole song's, and the texts"""
    js = STUB.replace("AT }", "%s }" % at).replace("[W,", "[%d," % w).replace("GRID,", json.dumps(grid) + ",")
    r = subprocess.run([NODE, "-e", js + CODE + "\ndraw(); console.log(JSON.stringify({ close: logs['#wave'], all: logs['#over'], texts }));"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def rgba(c):
    """(red, green, blue, how solid) of a color however it is written, or None"""
    m = re.match(r"rgba?\(([^)]*)\)$", c)
    if m:
        n = [float(x) for x in re.split(r"[\s,/]+", m.group(1).strip())]
        return (*n[:3], n[3] if len(n) > 3 else 1.0)
    h = c[1:] if re.match(r"#[0-9a-fA-F]{3,8}$", c) else ""
    h = "".join(x * 2 for x in h) if len(h) in (3, 4) else h
    return (*(int(h[i:i + 2], 16) for i in (0, 2, 4)), int(h[6:] or "ff", 16) / 255) if len(h) in (6, 8) else None


def light(c):
    """How solid a white line is (0 for any other color)"""
    v = rgba(c)
    return v[3] if v and min(v[:3]) >= 240 else 0


def dark(c):
    v = rgba(c)
    return v[3] if v and max(v[:3]) <= 40 else 0


@unittest.skipUnless(NODE, "needs node")
class PhoneGrid(unittest.TestCase):
    def lines(self, got):
        return [(i, d) for i, d in enumerate(got["close"]) if d["what"] == "box" and light(d["color"]) and d["y"]]  # (the playhead starts at the top)

    def test_the_lines_are_on_top_of_the_waveform(self):
        got = look(62.448)
        wave = max(i for i, d in enumerate(got["close"]) if d["color"] == "wave")
        lines = self.lines(got)
        self.assertGreaterEqual(len(lines), 16)  # 16 beats across the screen
        self.assertGreater(min(i for i, _ in lines), wave)

    def test_every_beat_has_a_line_you_can_see_and_a_bar_a_stronger_one(self):
        lines = [d for _, d in self.lines(look(62.448))]
        bars, beats = [d for d in lines if d["w"] >= 2], [d for d in lines if d["w"] < 2]
        self.assertTrue(bars and all(light(d["color"]) >= 0.9 for d in bars))
        self.assertTrue(beats and all(light(d["color"]) >= 0.5 and d["w"] >= 1 for d in beats))
        self.assertTrue(all(d["h"] > 120 for d in lines))  # the waveform's full height
        gaps = {round(b["x"] - a["x"]) for a, b in zip(lines, lines[1:])}
        self.assertTrue(gaps <= {23, 24, 25}, gaps)  # a beat: 390 / 16

    def test_every_line_has_a_dark_edge_so_it_shows_on_white_sound(self):
        got = look(62.448)["close"]
        for i, d in self.lines(look(62.448)):
            under = [e for e in got[:i] if e["what"] == "box" and dark(e["color"]) and e["x"] < d["x"] and e["x"] + e["w"] > d["x"] + d["w"]]
            self.assertTrue(under, d)

    def test_a_song_whose_first_beat_is_not_a_bars_first(self):
        beat = 0.6  # the grid's anchor is beat 3 of a bar: the next bar starts two beats after it
        got = look(20, grid={"bpm": 100, "t0": 0.5, "b0": 3})
        bars = [d["x"] for _, d in self.lines(got) if d["w"] == 2]
        names = [d["x"] for d in got["close"] if d["what"] == "text" and d["middle"]]
        want = {round(195 + (0.5 + 2 * beat + n * 4 * beat - 20) * 390 / (16 * beat)) for n in range(40)}
        self.assertTrue(bars and names)
        for x in [b + 1 for b in bars] + names:
            self.assertTrue(any(abs(x - w) <= 1 for w in want), (x, sorted(want)[:12]))

    def test_each_bar_is_numbered_on_its_own_line(self):
        got = look(62.448)  # Drop 1, bar 27
        names = {d["s"]: d for d in got["close"] if d["what"] == "text" and d["middle"]}
        self.assertIn("27.1", names)
        self.assertAlmostEqual(names["27.1"]["x"], 195, delta=1)  # under the playhead
        self.assertIn("28.1", names)
        xs = sorted(d["x"] for d in names.values())
        self.assertTrue(all(b - a >= 36 for a, b in zip(xs, xs[1:])), xs)

    def test_numbers_and_cue_letters_are_off_the_waveform(self):
        got = look(62.448)
        for d in got["close"]:
            if d["what"] == "text":
                self.assertTrue(d["y"] <= 15 or d["y"] - 9 >= 164 - 16, d)  # (above its top, or under its foot)
        for d in got["close"]:
            if d["color"] == "wave":  # the loudest sound there is stays between the two rows
                self.assertTrue(d["top"] >= 15 and d["low"] <= 164 - 16, d)

    def test_the_bar_you_are_on_is_a_number(self):
        for at, bar in ((0.048, "1.1"), (62.448, "27.1"), (63.7, "27.3"), (196.848, "83.1")):
            self.assertEqual(look(at)["texts"]["#barNow"], bar)
        early = look(1, grid={"bpm": 100, "t0": 1.9, "b0": 1})
        self.assertEqual(early["texts"]["#barNow"], "–")  # before bar 1
        self.assertEqual([d["s"] for d in early["close"] if d["what"] == "text" and d["middle"]][0], "1.1")  # (no bar 0 or -1)

    def test_a_song_that_opens_a_hair_before_bar_1_opens_on_bar_1(self):
        for t0 in (0.001, 0.01, 0.015, 0.02):  # (it said "0.4")
            for bpm in (70, 100, 128, 174):
                self.assertEqual(look(0, grid={"bpm": bpm, "t0": t0, "b0": 1})["texts"]["#barNow"], "1.1", (t0, bpm))

    def test_a_song_with_no_grid_draws_without_one(self):
        got = look(10, grid=None)
        self.assertEqual(got["texts"]["#barNow"], "–")
        self.assertEqual(self.lines(got), [])
        self.assertTrue([d for d in got["close"] if d["color"] == "wave"])

    def test_the_whole_song_has_a_line_every_16_bars(self):
        got = look(62.448)
        xs = [d["x"] for d in got["all"] if d["what"] == "box" and light(d["color"]) == 0.3]
        self.assertEqual(len(xs), 6)  # 220 s of 38.4 s each
        late = look(5, grid={"bpm": 100, "t0": 10.5, "b0": 3})  # they start on bar 1, whatever beat the grid's anchor is
        first = min(d["x"] for d in late["all"] if d["what"] == "box" and light(d["color"]) == 0.3)
        self.assertEqual(first, round((10.5 + 1.2) % 2.4 * 390 / 220))
        fast = look(5, w=160, grid={"bpm": 300, "t0": 0, "b0": 1})  # a song with many bars: the lines keep a gap
        xs = [d["x"] for d in fast["all"] if d["what"] == "box" and light(d["color"]) == 0.3]
        self.assertTrue(xs and all(b - a >= 13 for a, b in zip(xs, xs[1:])), xs)

    def test_the_bar_number_is_the_biggest_thing_over_the_waveform(self):
        size = re.search(r"#now b \{[^}]*font-size: ([\d.]+)rem", PHONE)
        self.assertTrue(size and float(size.group(1)) >= 1.5)
        self.assertLess(PHONE.index('id="barNow"'), PHONE.index('id="wave"'))
        self.assertNotRegex(re.search(r'<div id="now">.*', PHONE).group(0), r"hidden|aria-label")  # (read out as its number)
        for rule in re.findall(r"#(?:now|barNow)[^{}]*\{([^}]*)\}", PHONE):
            self.assertNotRegex(rule, r"display:\s*none|visibility:\s*hidden|opacity:\s*0")

    def test_a_small_phone_scrolls_instead_of_squeezing_the_cue_buttons(self):
        """The new row took 25 px: on an iPhone SE the memory cues were 15 px high"""
        self.assertRegex(PHONE, r"#song \{[^}]*overflow-y: auto")
        self.assertRegex(PHONE, r"#song > \* \{ flex-shrink: 0; \}")
        self.assertRegex(PHONE, r'<div id="now">.*id="state".*</div>')  # "On this phone" shares the clock's row


if __name__ == "__main__":
    unittest.main()
