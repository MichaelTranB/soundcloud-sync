"""The Cue Editor's waveform as rekordbox's 3Band: each band's level from the song (waveform.bands), and the page's
drawing and movement (cueeditor.js), run in node on made-up data."""
import array, base64, json, math, os, shutil, subprocess, tempfile, unittest, wave

import waveform

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
AFCONVERT = shutil.which("afconvert")


def tone(path, hz, secs=2, rate=44100):
    """A plain sine at hz, as a 16-bit mono WAV."""
    a = array.array("h", (int(16000 * math.sin(2 * math.pi * hz * i / rate)) for i in range(rate * secs)))
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(a.tobytes())


@unittest.skipUnless(AFCONVERT, "needs macOS afconvert")
class Bands(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def middle(self, hz):
        p = os.path.join(self.dir, "%d.wav" % hz)
        tone(p, hz)
        got = waveform.bands(p)
        raw = base64.b64decode(got["bands"])
        m = len(raw) // 8 * 4  # a slice in the middle, away from the ends
        return got, [raw[m + k] for k in range(4)]  # low, mid, high, peak

    def test_a_bass_note_is_all_low(self):
        _, (low, mid, high, peak) = self.middle(60)
        self.assertGreater(low, 150)
        self.assertLess(max(mid, high), 20)

    def test_a_voice_note_is_all_mid(self):
        _, (low, mid, high, peak) = self.middle(1000)
        self.assertGreater(mid, 150)
        self.assertLess(low, 10)
        self.assertLess(high, 30)

    def test_a_hi_hat_note_is_all_high(self):
        _, (low, mid, high, peak) = self.middle(6000)
        self.assertGreater(high, 150)
        self.assertLess(max(low, mid), 10)

    def test_150_slices_a_second_4_bytes_each(self):
        got, _ = self.middle(500)
        self.assertEqual(got["rate"], 150)
        self.assertAlmostEqual(got["secs"], 2, delta=0.05)
        self.assertEqual(len(base64.b64decode(got["bands"])), 4 * got["n"])
        self.assertAlmostEqual(got["n"], 300, delta=3)

    def test_kept_once_under_its_own_name(self):
        p = os.path.join(self.dir, "a.wav")
        tone(p, 120)
        first = waveform.get(self.dir, p, True)
        kept = os.path.join(self.dir, waveform.KEEP, waveform.name(p, True))
        self.assertTrue(kept.endswith("-bands.json") and os.path.exists(kept))
        self.assertNotEqual(waveform.name(p, True), waveform.name(p))  # the player's own waveform stays apart
        with open(kept, "w") as f:  # the kept one is read back, not made again
            json.dump(dict(first, n=1), f)
        self.assertEqual(waveform.get(self.dir, p, True)["n"], 1)


def page(start, end, code):
    """Run code in node after cueeditor.js's part from start up to end."""
    js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
    r = subprocess.run([NODE, "-e", js[js.index(start):js.index(end)] + "\n" + code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    return json.loads(r.stdout)


def wave_of(rows, rate=150):
    """A /wave?fine=1 answer from [low, mid, high, peak] rows (0-255)."""
    return {"secs": len(rows) / rate, "rate": rate, "n": len(rows),
            "bands": base64.b64encode(bytes(v for r in rows for v in r)).decode()}


BANDS = ("  const BANDS", "  function size(cv)")


@unittest.skipUnless(NODE, "needs node")
class Drawing(unittest.TestCase):
    def test_zoomed_out_views_keep_each_slices_loudest(self):
        rows = [[0, 0, 0, 0]] * 1000
        rows[500] = [255, 0, 0, 255]  # one kick
        got = page(*BANDS, "const W = bandWave(%s); console.log(JSON.stringify(W.lv.map(l => [l.low.length, Math.max(...l.low)])));"
                   % json.dumps(wave_of(rows)))
        self.assertEqual(got[0], [1000, 1])
        self.assertTrue(all(peak == 1 for _, peak in got))  # never averaged away
        self.assertLessEqual(got[-1][0], 64)

    def test_bass_is_drawn_tallest_then_mids_then_highs(self):
        rows = [[200, 200, 200, 255]] * 600  # every band as loud
        got = page(*BANDS, "const W = bandWave(%s); console.log(JSON.stringify([W.gain.low, W.gain.mid, W.gain.high]));"
                   % json.dumps(wave_of(rows)))
        self.assertGreater(got[0], got[1])
        self.assertGreater(got[1], got[2])

    def test_a_song_with_no_bass_shows_none(self):
        rows = [[3, 200, 120, 255]] * 600
        got = page(*BANDS, "const W = bandWave(%s); console.log(JSON.stringify(W.gain.low * (3 / 255) ** 2));"
                   % json.dumps(wave_of(rows)))
        self.assertLess(got, 0.01)

    def test_one_filled_shape_a_band_with_slices_at_least_a_pixel(self):
        rows = [[120, 80, 40, 200]] * 1500  # 10 s
        code = """const W = bandWave(%s); const calls = []; let pts = 0;
const x = { set fillStyle(c) { calls.push(c); }, beginPath() {}, moveTo() {}, lineTo() { pts++; }, closePath() {}, fill() {} };
drawBands(x, W, 0, 10, 0, 20, 50, 40);  // 10 s on 200 px: a slice of 1/150 s would be 0.13 px
console.log(JSON.stringify([calls, pts]));""" % json.dumps(wave_of(rows))
        colors, pts = page(*BANDS, code)
        self.assertEqual(len(colors), 3)
        self.assertLessEqual(pts, 3 * 2 * 210)  # about one point a pixel, each way, per band (not 1500)


GRID = ("  const per = g", "  // \"Bar number in cue names\"")
GRIDFN = ("  // The beat grid as rekordbox draws it", "  function drawClose(D)")
DRAWGRID = """const said = []; const x = { font: '', textBaseline: '', fillStyle: '', fillRect() {},
  measureText: s => ({ width: s.length * 6 }), fillText(s, X) { said.push([s, X]); } };"""


@unittest.skipUnless(NODE, "needs node")
class BeatNames(unittest.TestCase):
    def names(self, pps, t=60, w=800):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        code = js[js.index(GRID[0]):js.index(GRID[1])] + js[js.index(GRIDFN[0]):js.index(GRIDFN[1])] + DRAWGRID + """
const g = { t0: 0.5, bpm: 120, b0: 1 };  // bar 1 starts at 0.5 s; a beat is 0.5 s
drawGrid(x, g, %s, %s, %s, 16, 90, 2);
console.log(JSON.stringify({ said, cue: barBeat(36 * 2 + 0.5, g), at: %s / 2 + (36 * 2 + 0.5 - %s) * %s }));""" % (t, w / 2, pps, w, t, pps)
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-400:]
        return json.loads(r.stdout)

    def test_close_up_every_beat_is_named_bar_dot_beat(self):
        got = self.names(80, t=74)
        names = [n for n, _ in got["said"]]
        self.assertIn("37.1", names)
        self.assertIn("37.2", names)
        self.assertIn("37.4", names)
        self.assertEqual(got["cue"], "37.1")  # a cue named "(37.1)" ...
        X = dict((n, X) for n, X in got["said"])["37.1"]
        self.assertAlmostEqual(X, got["at"], delta=4)  # ... sits on the 37.1 name

    def test_further_out_only_bars_then_every_4th(self):
        names = [n for n, _ in self.names(25)["said"]]  # a beat is 12.5 px: bars only
        self.assertTrue(names and all(n.endswith(".1") for n in names))
        far = [n for n, _ in self.names(4)["said"]]  # a bar is 8 px
        self.assertTrue(far and all((int(n.split(".")[0]) - 1) % 4 == 0 for n in far))

    def test_names_never_run_together(self):
        for pps in (2, 4, 8, 15, 25, 40, 60, 80, 200):
            xs = sorted(X for _, X in self.names(pps)["said"])
            self.assertTrue(all(b - a >= 30 for a, b in zip(xs, xs[1:])), pps)


MOVE = ("  // Moving through the song by hand", "  // On the close-up: drag a cue's flag")
STUBS = """let looped = 0; const loop = () => { looped++; }, drawTrans = () => {}, length = D => 300;
const retime = D => { D.vt = null; }, at = D => D.scrub != null ? D.scrub : D.audio.currentTime;
"""


@unittest.skipUnless(NODE, "needs node")
class Moving(unittest.TestCase):
    def test_let_go_moving_it_glides_slows_and_stops(self):
        code = STUBS + """const played = [];
const D = { audio: { currentTime: 10, paused: false, pause() { this.paused = true; }, play() { this.paused = false; played.push(this.currentTime); return Promise.resolve(); } } };
hold(D); scrubTo(D, 12);
D.glide = { v: 4, pps: 50, ms: 0 };  // let go at 4 s of song a second
const speeds = []; let ms = 0, last = D.scrub;
while (glide(D, ms += 16)) { speeds.push(D.scrub - last); last = D.scrub; }
console.log(JSON.stringify({ moved: D.audio.currentTime - 12, playing: !D.audio.paused, played, scrub: D.scrub, speeds: [speeds[1], speeds[speeds.length - 1]], frames: speeds.length }));"""
        got = page(*MOVE, code)
        self.assertAlmostEqual(got["moved"], 4 * 0.32, delta=0.15)  # about speed × FRICTION
        self.assertGreater(got["speeds"][0], got["speeds"][1])  # slowing down
        self.assertIsNone(got["scrub"])
        self.assertTrue(got["playing"])  # it was playing, so it plays on from where it stopped
        self.assertEqual(len(got["played"]), 1)
        self.assertLess(got["frames"], 120)  # stops within 2 s

    def test_paused_stays_paused_and_never_past_the_end(self):
        code = STUBS + """const D = { audio: { currentTime: 299, paused: true, pause() {}, play() { throw 'no'; } } };
hold(D); D.glide = { v: 30, pps: 50, ms: 0 }; let ms = 0; while (glide(D, ms += 16)) {}
console.log(JSON.stringify([D.audio.currentTime, D.audio.paused]));"""
        self.assertEqual(page(*MOVE, code), [299.95, True])  # just before the end: reaching it would end the song (and close the player)

    def test_playing_the_drawn_time_runs_smoothly_between_the_players_steps(self):
        """The player's clock moves in steps; the drawn time moves on every frame and stays close to it."""
        code = """const now = D => D.audio.currentTime;
%s
const D = { audio: { currentTime: 0, paused: false, playbackRate: 1 } }; const drawn = [];
for (let f = 0; f < 120; f++) { const ms = f * 1000 / 60; D.audio.currentTime = Math.floor(ms / 100) * 0.1; advance(D, ms); drawn.push(at(D)); }
const steps = drawn.slice(7).map((t, i) => t - drawn[i + 6]);  // (it waits on the spot until the player's clock first moves)
console.log(JSON.stringify([Math.min(...steps), Math.max(...steps), drawn[119], Math.max(...drawn.slice(0, 6))]));"""
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  function at(D)"):js.index("  function drawClose")]
        r = subprocess.run([NODE, "-e", code % part], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        low, high, end, waiting = json.loads(r.stdout)
        self.assertEqual(waiting, 0)  # still where play was pressed until the player moves (no running ahead)
        self.assertGreater(low, 0)  # then never stands still or goes back
        self.assertLess(high, 0.05)  # never jumps a 0.1 s step at once
        self.assertAlmostEqual(end, 119 / 60, delta=0.2)

    def test_playing_flung_to_the_end_stays_there_paused(self):
        """Playing from the very end would start the song again: it stops there instead."""
        code = STUBS + """const D = { audio: { currentTime: 290, paused: false, pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } } };
hold(D); D.glide = { v: 60, pps: 50, ms: 0 }; let ms = 0; while (glide(D, ms += 16)) {}
console.log(JSON.stringify([D.audio.currentTime, D.audio.paused]));"""
        self.assertEqual(page(*MOVE, code), [299.95, True])  # just before the end: reaching it would end the song (and close the player)

    def test_a_tap_without_moving_leaves_the_song_where_it_is(self):
        code = STUBS + """const D = { audio: { currentTime: 10, paused: false, pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } } };
hold(D); D.audio.currentTime = 10.4; release(D, true);
console.log(JSON.stringify([D.audio.currentTime, D.audio.paused, D.scrub]));"""
        self.assertEqual(page(*MOVE, code), [10.4, False, None])

    def test_a_tap_that_stops_a_glide_keeps_the_place_it_glided_to(self):
        code = STUBS + """const D = { audio: { currentTime: 10, paused: false, pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } } };
hold(D); scrubTo(D, 40); hold(D); release(D, true);  // flung to 40 s, then a tap stops it there
console.log(JSON.stringify([D.audio.currentTime, D.audio.paused]));"""
        self.assertEqual(page(*MOVE, code), [40, False])


@unittest.skipUnless(NODE, "needs node")
class Frames(unittest.TestCase):
    """The Cue Editor draws once a frame, however the frame got asked for."""

    def test_a_glide_asks_for_one_frame_at_a_time(self):
        # a glide moves the song from inside a frame, and moving the song asks for a frame (loop()): that must not
        # start a second chain of frames (it doubled every frame: 1024 draws a frame after a flick, and the lag)
        code = """let raf = 0, tab = 'cues', drawn = 0; const q = [];
const requestAnimationFrame = f => { q.push(f); return q.length; }, cancelAnimationFrame = id => { q[id - 1] = null; }, setTimeout = () => 0, clearTimeout = () => {}; let idle = 0;
const D = { audio: null, dirty: false }, decks = [D], drawClose = () => drawn++, drawOver = () => {}, drawTrans = () => {}, live = () => {}, advance = () => {};
let left = 20; const glide = () => { loop(); return --left > 0; };
loop(); const per = [];
for (let i = 0; i < 25; i++) { const now = q.splice(0).filter(Boolean); per.push(now.length); now.forEach(f => f(i * 16)); }
console.log(JSON.stringify([Math.max(...per), drawn]));"""
        self.assertEqual(page("  function loop() {", "  // ---- keys", code), [1, 19])  # one frame each time; the glide ends on the 20th


JUMP = ("  const per = g", "  // the letter a new cue at s takes")


@unittest.skipUnless(NODE, "needs node")
class Jumps(unittest.TestCase):
    """Beat jump and the bar jumps land on the bar the waveform names: 37.1 and 8 bars on is 45.1."""

    def run_js(self, code):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        head = js[js.index("  const JUMPS"):js.index("  const ZOOM")]
        r = subprocess.run([NODE, "-e", head + js[js.index(JUMP[0]):js.index(JUMP[1])] + "\n" + code], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-400:]
        return json.loads(r.stdout)

    GRIDS = "[{ t0: 0.21, bpm: 138, b0: 1 }, { t0: 0, bpm: 128, b0: 1 }, { t0: 1.37, bpm: 174, b0: 3 }, { t0: 0.086, bpm: 123.97, b0: 2 }]"

    def test_eight_bars_on_from_37_1_is_45_1_at_any_tempo_and_first_beat(self):
        got = self.run_js("""const out = [];
for (const g of %s) { const s = barAt(37, g);
  out.push([barBeat(beatsOn(s, 32, g, true), g), barBeat(beatsOn(s + 0.03, 32, g, true), g),  // (a playhead read a little late)
    barBeat(barsAway(s, 8, g), g), barBeat(barsAway(s, -8, g), g), barBeat(beatsOn(s, -32, g, true), g),
    barBeat(beatsOn(s, 1, g, true), g), barBeat(beatsOn(barAt(37, g) + per(g) * 2, 16, g, true), g)]); }
console.log(JSON.stringify(out));""" % self.GRIDS)
        for row in got:
            self.assertEqual(row, ["45.1", "45.1", "45.1", "29.1", "29.1", "37.2", "41.3"])

    def test_many_jumps_never_drift(self):
        got = self.run_js("""const out = [];
for (const g of %s) { let s = barAt(37, g); for (let i = 0; i < 50; i++) s = beatsOn(s, 4, g, true);
  let u = s; for (let i = 0; i < 50; i++) u = barsAway(u, -1, g); out.push([barBeat(s, g), barBeat(u, g)]); }
console.log(JSON.stringify(out));""" % self.GRIDS)
        self.assertEqual(got, [["87.1", "37.1"]] * 4)

    def test_quantize_off_keeps_the_exact_place_in_the_bar(self):
        got = self.run_js("""const g = { t0: 0.21, bpm: 138, b0: 1 }, s = barAt(37, g) + 0.1;
console.log(JSON.stringify(Math.round((beatsOn(s, 32, g, false) - s) * 1e6) / 1e6));""")
        self.assertEqual(got, round(32 * 60 / 138, 6))

    def test_playing_a_jump_keeps_the_music_in_time_and_stopped_it_lands_on_the_beat(self):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  // ◀ ▶: the length picked"):js.index("  function goBar(D)")]
        got = self.run_js("""let quant = true, at = []; const say = () => {}, seek = (D, s) => at.push(Math.round(s * 1000) / 1000);
""" + part + """
const g = { t0: 0.21, bpm: 138, b0: 1 }, p = per(g), s = barAt(37, g) + p * 0.4;  // playing, 0.4 of a beat past 37.1
const D = { audio: { paused: false }, grid: g, jump: 32, scrub: null }; const now = () => s;
jump(D, 1); hop(D, 8); hop(D, -16); D.audio.paused = true; jump(D, 1); hop(D, 8);
console.log(JSON.stringify(at.map(t => [barBeat(t, g), Math.round(((t - g.t0) / p % 1) * 100) / 100])));""")
        self.assertEqual(got, [["45.1", 0.4], ["45.1", 0.4], ["21.1", 0.4], ["45.1", 0], ["45.1", 0]])

    def test_the_length_says_beats_or_bars(self):
        got = self.run_js("console.log(JSON.stringify(JUMPS.map(jumpName)));")
        self.assertEqual(got, ["1 beat", "2 beats", "1 bar", "2 bars", "4 bars", "8 bars", "16 bars", "32 bars"])


@unittest.skipUnless(NODE, "needs node")
class Seamless(unittest.TestCase):
    """The Cue Editor plays the decoded song through Web Audio: a jump plays from there at once, with a 5 ms crossfade,
    never by seeking the <audio> element (which stops to buffer: the stutter)."""

    def run_js(self, code):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  let AC = null;"):js.index("  // ---- time and the beat grid")]
        stubs = """const log = [];
class Ctx { constructor() { this.currentTime = 0; this.state = 'running'; this.outputLatency = 0; this.baseLatency = 0; this.destination = {}; }
  createGain() { const g = { ramps: [], gain: { value: 1, cancelScheduledValues() {}, setValueAtTime(v, t) { g.ramps.push(['set', v, t]); },
    linearRampToValueAtTime(v, t) { g.ramps.push(['ramp', v, t]); } }, connect() {}, disconnect() {} }; return g; }
  createBufferSource() { const s = { connect(g) { s.g = g; }, disconnect() {}, start(t, at) { log.push(['start', t, at]); s.started = at; },
    stop(t) { log.push(['stop', t]); s.stopAt = t; } }; sources.push(s); return s; }
  createBuffer(ch, n, sr) { const d = new Float32Array(n); return { length: n, sampleRate: sr, getChannelData: () => d }; }
  decodeAudioData() { const d = Float32Array.from({ length: 30000 }, (x, i) => i);
    return Promise.resolve({ duration: 300, sampleRate: 100, numberOfChannels: 1, getChannelData: () => d }); } resume() { return Promise.resolve(); } }
const sources = [];
const window = { AudioContext: Ctx };
let els = [];
class Audio { constructor(src) { this.src = src; this.paused = true; this.duration = 300; this._t = 0; this.seeks = 0; els.push(this); }
  get currentTime() { return this._t; } set currentTime(v) { this._t = v; this.seeks++; }
  play() { this.paused = false; return Promise.resolve(); } pause() { this.paused = true; } removeAttribute() {} load() {} }
const fetch = () => Promise.resolve({ ok: true, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) });
const tick = () => new Promise(r => setImmediate(r));
"""
        r = subprocess.run([NODE, "-e", stubs + part + "\n(async () => {\n" + code + "\n})();"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-600:]
        return json.loads(r.stdout)

    def test_reverse_plays_backwards_and_master_tempo_keeps_the_key(self):
        got = self.run_js("""const a = deckAudio('/play?f=x'), el = els[0];
const early = a.setReverse(true);
el.onloadedmetadata(); await tick(); await tick();
a.play(); a.currentTime = 60; AC.currentTime = 1;
const rev = a.setReverse(true), chunk = sources[sources.length - 1].buffer;
AC.currentTime = 3; const at58 = a.currentTime;
a.setReverse(false); a.setLock(true); a.playbackRate = 1.06; const ke = els[1];
ke._t = 70; const at70 = a.currentTime;
a.playbackRate = 1; const back = sources.length, heard = !ke.paused;
console.log(JSON.stringify({ early, rev, n: chunk.length, first: chunk.getChannelData(0)[0], at58, kePitch: ke.preservesPitch,
  keRate: ke.playbackRate, at70, heard, bufAgain: back > 3 }));""")
        self.assertFalse(got["early"])            # not decoded yet: says so (the deck says "still loading")
        self.assertTrue(got["rev"])
        self.assertEqual(got["n"], 2000)          # 20 s back from 61 s (a second heard), reversed
        self.assertEqual(got["first"], 6099)      # (the sample just before 61 s first)
        self.assertAlmostEqual(got["at58"], 59)   # 2 s later: 2 s earlier in the song
        self.assertTrue(got["kePitch"])           # tempo moved with Master tempo on: the key stays
        self.assertAlmostEqual(got["keRate"], 1.06)
        self.assertEqual(got["at70"], 70)         # (its time read from the one playing)
        self.assertFalse(got["heard"])            # back at ±0: the decoded song again, seamless
        self.assertTrue(got["bufAgain"])

    def test_a_jump_while_playing_crossfades_at_once(self):
        got = self.run_js("""const a = deckAudio('/play?f=x'), el = els[0], ev = [];
a.onplay = () => ev.push('play'); a.onpause = () => ev.push('pause');
el.onloadedmetadata(); await tick(); await tick();
a.play(); AC.currentTime = 2; const at2 = a.currentTime;
a.currentTime = 60; const s0 = sources[0], s1 = sources[1];
AC.currentTime = 3; const at61 = a.currentTime;
a.pause(); AC.currentTime = 9; const still = a.currentTime;
console.log(JSON.stringify({ decoded: a.decoded(), at2, at61, still, paused: a.paused, ev, elSeeks: el.seeks, elPlayed: !el.paused,
  start1: s1.started, oldStop: s0.stopAt, oldFade: s0.g.ramps.slice(-1)[0], newFade: s1.g.ramps.slice(0, 2), pauseFade: s1.g.ramps.slice(2) }));""")
        self.assertTrue(got["decoded"])
        self.assertEqual(got["at2"], 2)
        self.assertEqual(got["start1"], 60)            # plays from 60 at once
        self.assertEqual(got["oldFade"], ["ramp", 0, 2.005])  # the sound before fades out over 5 ms
        self.assertEqual(got["newFade"], [["set", 0, 2], ["ramp", 1, 2.005]])  # and the new one in
        self.assertEqual(got["pauseFade"], [["set", 1, 3], ["ramp", 0, 3.003]])  # pause: out over 3 ms, no click
        self.assertAlmostEqual(got["oldStop"], 2.007)
        self.assertEqual(got["at61"], 61)
        self.assertEqual(got["still"], 61)             # paused: stays where it was heard
        self.assertTrue(got["paused"])
        self.assertEqual(got["ev"], ["play", "pause"])
        self.assertEqual(got["elSeeks"], 0)            # the <audio> element is never seeked
        self.assertFalse(got["elPlayed"])

    def test_until_decoded_the_audio_element_plays_and_hands_over_at_the_next_jump(self):
        got = self.run_js("""let done; const slow = new Promise(r => done = r); Ctx.prototype.decodeAudioData = () => slow;
const a = deckAudio('/play?f=x'), el = els[0];
el.onloadedmetadata(); a.play(); el._t = 5; const before = [a.decoded(), !el.paused, a.currentTime];
done({ duration: 300 }); await tick(); await tick();
const playingOn = [a.decoded(), !el.paused];  // (still the element: it hands over at a jump, never mid-sound)
a.currentTime = 40; const after = [a.decoded(), el.paused, sources.length && sources[0].started, a.paused];
console.log(JSON.stringify({ before, playingOn, after }));""")
        self.assertEqual(got["before"], [False, True, 5])
        self.assertEqual(got["playingOn"], [False, True])
        self.assertEqual(got["after"], [True, True, 40, False])

    def test_the_end_pauses_and_says_ended_and_play_there_starts_again(self):
        got = self.run_js("""const a = deckAudio('/play?f=x'), el = els[0], ev = [];
a.onpause = () => ev.push('pause'); a.onended = () => ev.push('ended');
el.onloadedmetadata(); await tick(); await tick();
a.currentTime = 299; a.play(); sources[0].onended(); const end = [a.paused, a.currentTime];
a.play(); console.log(JSON.stringify({ end, ev, again: sources[1].started }));""")
        self.assertEqual(got["end"], [True, 300])
        self.assertEqual(got["ev"], ["pause", "ended"])
        self.assertEqual(got["again"], 0)

    def test_a_mix_too_long_to_hold_stays_on_the_audio_element(self):
        got = self.run_js("""const a = deckAudio('/play?f=x'), el = els[0]; el.duration = 3600;
el.onloadedmetadata(); await tick(); await tick(); a.currentTime = 100;
console.log(JSON.stringify([a.decoded(), el.seeks, typeof AC]));""")
        self.assertEqual(got, [False, 1, "object"])


@unittest.skipUnless(NODE, "needs node")
class Playhead(unittest.TestCase):
    """The time drawn only moves forward while playing: after play, a pad, a jump or letting go of the waveform it
    waits until the sound has started, then runs on (it used to run ahead and be pulled back: the waveform's stutter)."""

    def frames(self, code):
        js = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
        part = js[js.index("  function at(D)"):js.index("  // The beat grid as rekordbox draws it")]
        stubs = "const now = D => D.scrub != null ? D.scrub : D.audio.t;\n"
        r = subprocess.run([NODE, "-e", stubs + part + "\n" + code], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-400:]
        return json.loads(r.stdout)

    # a player that starts sounding `late` ms after play and whose clock moves in `step` ms steps (Safari's <audio>)
    RUN = """function run(D, from, late, step, n) { const xs = []; D.audio.paused = false;
  for (let f = 0; f < n; f++) { const ms = 1000 + f * 16.7, heard = Math.max(0, ms - 1000 - late);
    D.audio.t = from + Math.floor(heard / step) * step / 1000; advance(D, ms); xs.push(at(D)); } return xs; }
const back = xs => xs.some((x, i) => i && x < xs[i - 1] - 1e-9);
"""

    def test_play_never_steps_back_and_keeps_up(self):
        got = self.frames(self.RUN + """const out = [];
for (const [late, step] of [[0, 3], [40, 3], [120, 3], [60, 50], [250, 250], [30, 100]]) {
  const D = { audio: { paused: true, t: 37, playbackRate: 1 }, scrub: null }; advance(D, 990);
  const xs = run(D, 37, late, step, 31);  // ~500 ms
  out.push([back(xs), xs[0], Math.round((xs[30] - (37 + Math.max(0, 500 - late) / 1000)) * 1000)]); }
console.log(JSON.stringify(out));""")
        for nope, first, off in got:
            self.assertFalse(nope)                 # never a step back
            self.assertEqual(first, 37)            # starts where it was
            self.assertLess(abs(off), 260)         # and stays with the sound (within the player's own step)

    def test_a_jump_while_playing_goes_there_then_only_forward(self):
        got = self.frames(self.RUN + """const D = { audio: { paused: true, t: 60, playbackRate: 1 }, scrub: null }; advance(D, 990);
run(D, 60, 0, 3, 20); retime(D);              // playing; a beat jump back 8 bars
const xs = run(D, 45, 30, 3, 31); console.log(JSON.stringify([xs[0], back(xs)]));""")
        self.assertEqual(got, [45, False])

    def test_a_stalled_player_is_waited_for_not_jumped_back_to(self):
        got = self.frames("""const D = { audio: { paused: false, t: 10, playbackRate: 1 }, scrub: null }; const xs = [];
for (let f = 0; f < 60; f++) { const ms = f * 16.7; D.audio.t = 10 + Math.min(ms, 300) / 1000 + Math.max(0, ms - 700) / 1000;
  advance(D, ms); xs.push(at(D)); }
console.log(JSON.stringify([xs.some((x, i) => i && x < xs[i - 1] - 1e-9), Math.round((xs[59] - D.audio.t) * 1000)]));""")
        self.assertFalse(got[0])
        self.assertLess(abs(got[1]), 130)


@unittest.skipUnless(NODE, "needs node")
class Player(unittest.TestCase):
    """The Library's player: its waveform moves past a still playhead in the middle (dj.html)."""

    def run_player(self, code):
        html = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
        head = html[html.index("const PPS = "):html.index("const P = {")]
        head += html[html.index("const P = {"):html.index("\n", html.index("const P = {"))]
        part = html[html.index("// The waveform moves past a still playhead"):html.index("// How the songs sit inside The Crate's folder")]
        stubs = """let frames = []; const requestAnimationFrame = f => { frames.push(f); return frames.length; };
const audio = { currentTime: 0, duration: 300, paused: false, playbackRate: 1, played: 0,
  pause() { this.paused = true; }, play() { this.paused = false; this.played++; return Promise.resolve(); } };
const marksBox = { children: [] }, canvas = { hidden: false, clientWidth: 900 };
const $ = id => ({ pAudio: audio, pMarks: marksBox, pWave: canvas })[id];
let playing = 'a.mp3', wave = { secs: 300, top: [] }, pickCue = '';
const drawMarks = () => {}, performance = { now: () => 0 };
const calls = []; const ctx = { fillRect() {}, set fillStyle(v) {} };
const window = { crateWave: { size: () => [ctx, 900, 72, 2], drawBands: (...a) => calls.push(a), per: g => 60 / g.bpm, firstDown: g => g.t0 } };
const crateWave = window.crateWave;
const run = n => { for (let i = 0; i < n && frames.length; i++) { const f = frames.shift(); f(i * 1000 / 60); } };
"""
        r = subprocess.run([NODE, "-e", stubs + head + "\n" + part + "\n" + code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_the_song_is_drawn_around_the_playhead_in_the_middle(self):
        got = self.run_player("""P.bands = { secs: 300 }; audio.currentTime = 100; audio.paused = true; drawWave(); run(1);
const c = calls[0]; console.log(JSON.stringify({ a: c[2], b: c[3], x0: c[4], pps: c[5], frames: frames.length }));""")
        self.assertAlmostEqual(got["a"], 100 - 450 / 90)
        self.assertAlmostEqual(got["b"], 100 + 450 / 90)
        self.assertAlmostEqual(got["x0"] + 100 * got["pps"], 450)  # the playing moment sits in the middle
        self.assertEqual(got["frames"], 0)  # paused: one frame, then the loop rests

    def test_playing_it_keeps_moving_every_frame(self):
        got = self.run_player("""P.bands = { secs: 300 }; audio.currentTime = 50; drawWave();
for (let f = 1; f <= 30; f++) { audio.currentTime = 50 + Math.floor(f * 1000 / 60 / 100) * 0.1; frames.shift()(f * 1000 / 60); }
const ts = calls.map(c => c[2] + 5); console.log(JSON.stringify([ts.length, Math.min(...ts.slice(1).map((t, i) => t - ts[i])), frames.length]));""")
        self.assertEqual(got[0], 30)
        self.assertGreater(got[1], 0)  # moves on, never back, between the player's steps
        self.assertEqual(got[2], 1)  # and asks for the next frame

    def test_cues_ride_along_and_hide_off_the_edge(self):
        got = self.run_player("""const mk = s => ({ _s: s, style: {} }); marksBox.children = [mk(101), mk(99), mk(200)];
pPlace(900, 100); console.log(JSON.stringify(marksBox.children.map(m => [m.style.transform || '', m.style.visibility])));""")
        self.assertEqual(got[0], ["translateX(540.00px)", ""])  # a second ahead: 90 px right of the middle
        self.assertEqual(got[1], ["translateX(360.00px)", ""])
        self.assertEqual(got[2][1], "hidden")

    def test_flung_it_glides_slows_and_plays_on(self):
        got = self.run_player("""audio.currentTime = 100; pHold(); pScrubTo(102); P.glide = { v: 4, ms: 0 };
let ms = 0, n = 0; while (pGlide(ms += 16)) n++;
console.log(JSON.stringify([audio.currentTime - 102, audio.paused, P.scrub, n]));""")
        self.assertAlmostEqual(got[0], 4 * 0.32, delta=0.15)
        self.assertFalse(got[1])
        self.assertIsNone(got[2])
        self.assertLess(got[3], 120)

    def test_a_tap_leaves_it_playing_where_it_was(self):
        got = self.run_player("""audio.currentTime = 30; pHold(); audio.currentTime = 30.2; pRelease(true);
console.log(JSON.stringify([audio.currentTime, audio.paused]));""")
        self.assertEqual(got, [30.2, False])

    def test_slow_frames_glide_as_far_as_smooth_ones(self):
        """A page in the background gets a frame a second: the glide still lands where it would have, at once."""
        got = self.run_player("""const go = step => { audio.currentTime = 100; audio.paused = false; pHold(); P.glide = { v: 10, ms: 0 };
  let ms = 0, n = 0; while (pGlide(ms += step)) n++; return [audio.currentTime, n]; };
console.log(JSON.stringify([go(16), go(1000)]));""")
        (smooth, _), (slow, frames) = got
        self.assertAlmostEqual(slow, smooth, delta=0.05)
        self.assertLessEqual(frames, 2)

    def test_never_past_the_end_and_stays_paused_there(self):
        got = self.run_player("""audio.currentTime = 290; pHold(); P.glide = { v: 80, ms: 0 }; let ms = 0; while (pGlide(ms += 16)) {}
console.log(JSON.stringify([audio.currentTime, audio.paused]));""")
        self.assertEqual(got, [299.95, True])  # just before the end: reaching it would end the song (and close the player)


if __name__ == "__main__":
    unittest.main()
