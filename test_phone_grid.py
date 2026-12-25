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
const pen = log => ({ fillStyle: '', font: '', textAlign: 'start', beginPath() {}, moveTo() {}, lineTo() {}, closePath() {},
  fill() { log.push({ what: 'shape', color: this.fillStyle }); },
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


def light(c):
    """How solid a white line is (0 for any other color)"""
    m = re.match(r"rgba\(255,255,255,(\.?\d*\.?\d+)\)$", c)
    return float(m.group(1)) if m else 0


@unittest.skipUnless(NODE, "needs node")
class PhoneGrid(unittest.TestCase):
    def lines(self, got):
        return [(i, d) for i, d in enumerate(got["close"]) if d["what"] == "box" and light(d["color"])]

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

    def test_the_bar_you_are_on_is_a_number(self):
        for at, bar in ((0.048, "1.1"), (62.448, "27.1"), (63.7, "27.3"), (196.848, "83.1")):
            self.assertEqual(look(at)["texts"]["#barNow"], bar)
        self.assertEqual(look(1, grid={"bpm": 100, "t0": 1.9, "b0": 1})["texts"]["#barNow"], "–")  # before bar 1

    def test_a_song_with_no_grid_draws_without_one(self):
        got = look(10, grid=None)
        self.assertEqual(got["texts"]["#barNow"], "–")
        self.assertEqual(self.lines(got), [])
        self.assertTrue([d for d in got["close"] if d["color"] == "wave"])

    def test_the_whole_song_has_a_line_every_16_bars(self):
        got = look(62.448)
        xs = [d["x"] for d in got["all"] if d["what"] == "box" and light(d["color"]) == 0.3]
        self.assertEqual(len(xs), 6)  # 220 s of 38.4 s each

    def test_the_bar_number_is_the_biggest_thing_over_the_waveform(self):
        size = re.search(r"#now b \{[^}]*font-size: ([\d.]+)rem", PHONE)
        self.assertTrue(size and float(size.group(1)) >= 1.5)
        self.assertLess(PHONE.index('id="barNow"'), PHONE.index('id="wave"'))


if __name__ == "__main__":
    unittest.main()
