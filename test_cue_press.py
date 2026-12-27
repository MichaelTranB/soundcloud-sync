"""A press on a cue plays from it, paused or not, as in rekordbox: the Mac's Cue Editor (cueeditor.js) and the phone's
(m.html), both run in node.

Dec 26: "if I press on a cue, it should automatically start playing, even if it's paused". On the Mac a pad only moved
the playhead; on the phone a cue pressed before the song's length was known went to 0:00.
"""
import json, os, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


JS, PHONE = read("cueeditor.js"), read("m.html")


def cut(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def run(code):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


# a player as the browser's: a place set before the sound has loaded is kept, play() waits for it, pause() calls it off
AUDIO = """
// (its src set to '' reads back as the page's own address, and play() then refuses)
const player = (secs, src = 'song') => ({ attr: src, get src() { return this.attr || 'https://crate.test/m'; },
  set src(v) { this.attr = v; }, getAttribute() { return this.attr; }, paused: true, currentTime: 0, duration: secs, plays: 0, refuse: false,
  play() { this.plays++; if (!this.attr) return Promise.reject(Object.assign(new Error(), { name: 'NotSupportedError' }));
    if (this.refuse) return Promise.reject(new Error('NotAllowedError'));
    this.paused = false; return Promise.resolve(); }, pause() { this.paused = true; } });
const at = a => [a.paused ? 'paused' : 'playing', a.currentTime];
"""

MAC = AUDIO + """
const El = (tag, p = {}) => Object.assign({ tag, kids: [], dataset: {}, style: { setProperty() {} },
  classList: { toggle() {}, add() {}, remove() {} }, setAttribute() {}, focus() {}, select() {},
  append(...k) { this.kids.push(...k); }, querySelector() { return null; }, querySelectorAll() { return []; } }, p);
const mk = (tag, p = {}) => El(tag, p), document = { activeElement: null }, LET = 'ABCDEFGH', NEW_CODE = 22;
const tint = () => '#fff', light = () => false, clock = s => String(s), fitName = () => {}, setTimeout = () => {};
const drawTrans = () => {}, drawTools = () => {}, retime = () => {}, release = () => {}, moveTo = () => {};
const barBeat = () => '', slot = p => p.indexOf(null), ask = null, say = (D, t) => { D.said = t; };
const downbeat = (s, n, g) => s + n * 240 / g.bpm;
const slide = (p, i, c) => { p = p.slice(); p.splice(i, 0, c); p.pop(); return p; };
const length = D => D.audio.duration || 0, now = D => D.audio.currentTime, quant = false, snap = s => s;
const fresh = s => ({ s, name: '' });
let changes = 0; const change = (D, f) => { changes++; f(); };
const deck = () => { const D = { song: {}, ready: true, sel: -1, naming: -1, dragging: -1, tools: {}, padBox: El('div'),
  audio: player(200), pads: [{ s: 12, name: 'Intro' }, { s: 64.5, name: 'Drop' }, null, null, null, null, null, null] };
  drawPads(D); return D; };
const box = (D, i) => D.padBox.kids.slice(-8)[i];
const click = (D, i, detail = 1) => box(D, i).onclick({ detail });
""" + cut(JS, "  const BAR_STYLES =", "  const withBar =") + cut(JS, "  function seek(D, s) {", "  // ◀ ▶:") + \
    cut(JS, "  function drawPads(D) {", "  // a cue's name in two lines") + \
    cut(JS, "  function pad(D, i) {", "  const fresh =") + cut(JS, "  const FULL =", "  // Delete: the cues") + \
    cut(JS, "  const cuePoint =", "  // ---- loops: in and out") + \
    "const ACT = {" + cut(JS, "    hot: (D, i) =>", "    clear: (D, i)") + "};\n"


@unittest.skipUnless(NODE, "needs node")
class Mac(unittest.TestCase):
    def mac(self, code):
        return run(MAC + code)

    def test_a_paused_deck_plays_from_the_cue_and_only_that_deck(self):
        out = self.mac("""const D = deck(), other = deck(); click(D, 1);
console.log(JSON.stringify([at(D.audio), D.sel, at(other.audio), changes]));""")
        self.assertEqual(out, [["playing", 64.5], 1, ["paused", 0], 0])

    def test_a_playing_deck_jumps_and_keeps_playing(self):
        out = self.mac("""const D = deck(); D.audio.paused = false; D.audio.currentTime = 90; click(D, 0);
console.log(JSON.stringify([at(D.audio), D.sel, D.audio.plays]));""")
        self.assertEqual(out, [["playing", 12], 0, 0])

    def test_its_key_does_the_same(self):
        out = self.mac("""const D = deck(); ACT.hot(D, 1);
console.log(JSON.stringify([at(D.audio), D.audio.plays, D.sel]));""")
        self.assertEqual(out, [["playing", 64.5], 1, 1])

    def test_an_empty_pad_sets_a_cue_and_stays_paused(self):
        out = self.mac("""const D = deck(); D.audio.currentTime = 30; click(D, 5);
console.log(JSON.stringify([at(D.audio), D.pads[2].s, D.sel]));""")
        self.assertEqual(out, [["paused", 30], 30, 2])

    def test_a_double_click_renames_and_a_paused_deck_stays_paused(self):
        out = self.mac("""
const twice = D => { click(D, 1); D.audio.currentTime += 0.2; click(D, 1, 2); box(D, 1).ondblclick();
  return [at(D.audio), D.naming]; };
const still = deck(), on = deck(); on.audio.paused = false;
console.log(JSON.stringify([twice(still), twice(on)]));""")
        self.assertEqual(out, [[["paused", 64.5], 1], [["playing", 64.5], 1]])

    def test_add_counts_from_the_cue_whose_press_started_the_deck_till_a_pause_or_a_jump(self):
        out = self.mac("""
const run = (n, then = () => {}) => { const D = deck(); D.grid = { bpm: 120 }; click(D, 1); D.audio.currentTime += 3;
  then(D); add(D, n < 0); return D.pads[D.sel].s; };
const again = D => { click(D, 0); D.audio.currentTime += 5; };  // (another cue pressed as it plays on: from that one)
const paused = D => { D.audio.pause(); D.ride = false; }, playing = () => { const D = deck(); D.grid = { bpm: 120 };
  D.audio.paused = false; click(D, 1); D.audio.currentTime += 3; add(D, false); return D.pads[D.sel].s; };
console.log(JSON.stringify([run(-8), run(8), run(8, again), run(8, D => add(D, false)), run(8, paused),
  run(8, D => seek(D, 100)), playing()]));""")
        self.assertEqual(out, [48.5, 80.5, 28, 96.5, 67.5, 100, 67.5])
        self.assertIn("a.onpause = () => { D.ride = false;", JS)  # (his pause, wherever it came from)

    def test_add_with_no_beat_grid_lands_at_the_playhead(self):
        out = self.mac("""const D = deck(); click(D, 1); D.audio.currentTime += 3; add(D, false);
console.log(JSON.stringify([D.pads[D.sel].s, D.sel, changes, D.said]));""")
        self.assertEqual(out[:3], [67.5, 2, 1])
        self.assertNotIn("no beat grid", out[3])

    def test_add_long_after_the_press_lands_at_the_playhead(self):
        out = self.mac("""
const run = then => { const D = deck(); D.grid = { bpm: 120 }; click(D, 1); then(D); add(D, false); return D.pads[D.sel].s; };
const on = s => D => { D.audio.currentTime += s; };
console.log(JSON.stringify([run(on(60)), run(on(10)), run(D => { on(3)(D); add(D, false); on(30)(D); }),
  run(D => { on(60)(D); click(D, 0); on(3)(D); }),  // (pressed as it plays: at the playhead, as ever)
  run(D => { D.looping = true; on(3)(D); })]));""")
        self.assertEqual(out, [124.5, 74.5, 97.5, 15, 67.5])
        self.assertIn("function setLoop(D) {\n    D.ride = false;", JS)  # (a loop brings the playhead back near the press)

    def test_add_counts_from_the_pressed_cue_only_while_it_is_the_one_touched(self):
        out = self.mac("""
const start = () => { const D = deck(); D.grid = { bpm: 120 }; click(D, 0); return D; };
const D = start(); D.audio.currentTime = 100; click(D, 5); D.audio.currentTime = 120; add(D, false);
const E = start(); E.audio.currentTime += 2; click(E, 5); E.audio.currentTime += 2; add(E, false);  // (all within seconds)
const F = start(); F.audio.currentTime += 3; F.sel = 1; add(F, false);  // (B's flag clicked: selected only)
console.log(JSON.stringify([D, E, F].map(d => d.pads[d.sel].s)));""")
        self.assertEqual(out, [120, 16, 15])

    def test_a_rename_while_the_waveform_glides_never_stops_a_playing_deck(self):
        out = self.mac("""const D = deck(); D.resume = true;  // (a swipe pauses it till the glide ends)
click(D, 1); D.resume = false; click(D, 1, 2); box(D, 1).ondblclick();
console.log(JSON.stringify([at(D.audio), D.naming]));""")
        self.assertEqual(out, [["playing", 64.5], 1])

    def test_a_cue_pressed_while_CUE_is_held_plays_on_when_it_is_let_go(self):
        out = self.mac("""const D = deck(); D.mem = []; D.cue = 0; cueDown(D); click(D, 1); cueUp(D);
const on = at(D.audio);
const E = deck(); E.mem = []; E.cue = 0; cueDown(E); cueUp(E); console.log(JSON.stringify([on, at(E.audio)]));""")
        self.assertEqual(out, [["playing", 64.5], ["paused", 0]])

    def test_a_song_still_loading_starts_at_the_cue_and_not_after_a_stop(self):
        out = self.mac("""
const D = deck(); D.audio.duration = NaN; click(D, 1); const first = at(D.audio);
D.audio.pause(); D.audio.duration = 200;  // (stopped, then the sound came)
console.log(JSON.stringify([first, at(D.audio), D.audio.plays]));""")
        self.assertEqual(out, [["playing", 64.5], ["paused", 64.5], 1])


FONE = AUDIO + """
let sets = 0, menus = []; const draw = () => {}, loopShow = () => {}, quant = false, per = g => 60 / g.bpm;
const change = f => { sets++; f(); }, loopCue = () => ({}), menu = o => menus.push(o), addMem = () => {};
const said = [], toast = t => said.push(t), enc = encodeURIComponent, API = '', HOME = 'the Mac', macAway = false;
let sent = true; const soundUp = () => sent; let isOn = true, url = null;
let hold = null; const setTimeout = f => { hold = f; return 1; }, clearTimeout = () => { hold = null; };
const els = {}, $ = id => els[id] = els[id] || { on: {}, addEventListener(k, f) { this.on[k] = f; } };
const A = player(NaN);
let cur = { W: null, grid: null, loop: null, cues: {}, mem: [{ s: 40, ms: 40000 }],
  pads: [{ s: 12, ms: 12000 }, { s: 64.5, ms: 64500 }, null, null, null, null, null, null] };
const secs = () => (cur && cur.W && cur.W.secs) || A.duration || 0;
const isLoop = c => !!c && Number.isInteger(c.end) && c.end > c.ms, looping = () => !!(cur && cur.loop && cur.loop.on);
const fire = (id, k, data) => { const f = $(id).on[k];  // (a page without that handler: nothing happens)
  if (f) f({ target: { closest: () => ({ dataset: data }) }, preventDefault() {} }); };
const tap = (id, data) => { fire(id, 'pointerdown', data); fire(id, 'pointerup', data); };
""" + cut(PHONE, "function seek(t) {", "function jump(n)") + cut(PHONE, "function holdable(", "const sortMem =") + \
    cut(PHONE, "function playCue(c) {", "function loopShow()") + \
    cut(PHONE, "const noSound =", "async function cloudWhy(") + \
    "const open = s => {" + cut(PHONE, "  const up = soundUp(s);", "  $('#state').textContent = hit") + "};\n"


@unittest.skipUnless(NODE, "needs node")
class Phone(unittest.TestCase):
    def phone(self, code):
        return run(FONE + code)

    def test_a_paused_song_plays_from_the_pad_inside_the_touch(self):
        out = self.phone("""A.duration = 200; tap('#pads', { i: 1 });
console.log(JSON.stringify([at(A), A.plays, sets]));""")
        self.assertEqual(out, [["playing", 64.5], 1, 0])

    def test_a_memory_cue_does_the_same_and_a_playing_song_plays_on(self):
        out = self.phone("""A.duration = 200; tap('#mems', { m: 0 }); const first = at(A);
A.currentTime = 90; tap('#mems', { m: 0 }); console.log(JSON.stringify([first, at(A)]));""")
        self.assertEqual(out, [["playing", 40], ["playing", 40]])

    def test_a_song_still_loading_starts_at_the_cue_never_at_the_start(self):
        out = self.phone("""tap('#pads', { i: 1 }); const first = at(A); A.pause(); A.duration = 200;
console.log(JSON.stringify([first, at(A), A.plays]));""")
        self.assertEqual(out, [["playing", 64.5], ["paused", 64.5], 1])

    def test_a_place_past_the_end_stays_inside_the_song(self):
        out = self.phone("""A.duration = 200; seek(500); const end = A.currentTime; seek(-3);
console.log(JSON.stringify([end, A.currentTime]));""")
        self.assertEqual(out, [199.95, 0])

    def test_sound_refused_as_the_finger_lifts_is_asked_for_again_at_the_click(self):
        out = self.phone("""A.duration = 200; A.refuse = true; tap('#pads', { i: 1 }); const lifted = at(A);
A.refuse = false; fire('#pads', 'click', { i: 1 }); const clicked = at(A);
A.pause(); fire('#pads', 'click', { i: 1 });  // (nothing owed any more)
console.log(JSON.stringify([lifted, clicked, at(A)]));""")
        self.assertEqual(out, [["paused", 64.5], ["playing", 64.5], ["paused", 64.5]])

    def test_a_hold_opens_the_menu_and_an_empty_pad_sets_a_cue_both_silent(self):
        out = self.phone("""A.duration = 200; fire('#pads', 'pointerdown', { i: 1 }); hold();
fire('#pads', 'pointerup', { i: 1 }); fire('#pads', 'click', { i: 1 }); const held = [at(A), menus.length];
tap('#pads', { i: 4 }); fire('#pads', 'click', { i: 4 });
console.log(JSON.stringify([held, at(A), sets, !!cur.pads[4]]));""")
        self.assertEqual(out, [[["paused", 0], 1], ["paused", 0], 1, True])

    def test_a_jump_waiting_for_its_song_never_moves_the_next_one(self):
        out = self.phone("""cur.pads[2] = { s: 90, ms: 90000 }; open({ f: 'a' }); tap('#pads', { i: 2 }); const first = at(A);
A.pause(); open({ f: 'b' });  // (a player keeps a place set before its sound came, whatever it is given next)
console.log(JSON.stringify([first, at(A)]));""")
        self.assertEqual(out, [["playing", 90], ["paused", 0]])

    def test_a_pad_or_play_with_no_sound_says_why_once(self):
        out = self.phone("""
const turn = () => new Promise(go => setImmediate(go)), all = [];
const press = async () => { for (const go of [() => tap('#pads', { i: 1 }), () => $('#play').onclick()]) {
  A.paused = true; go(); await turn(); all.push(said.splice(0)); } };
(async () => {
  cur.s = { f: 'a' };
  sent = false; open(cur.s); A.onerror(); await press();  // (online, still only on the Mac)
  sent = true; isOn = false; open(cur.s); A.onerror(); await press();  // (offline, not saved)
  const plays = A.plays, state = $('#state').textContent || '';
  url = 'blob:a'; open(cur.s); await press();  // (offline, saved)
  url = null; isOn = true; open(cur.s); await press();  // (online, still loading)
  isOn = false; A.play = () => Promise.reject(Object.assign(new Error(), { name: 'NotSupportedError' }));
  await press();  // (opened online, the signal lost before its sound came)
  console.log(JSON.stringify([all, plays, state]));
})();""")
        mac, phone = ["Still coming from your Mac. Keep the Mac on."], ["This song isn't saved on your phone."]
        self.assertEqual(out, [[mac, mac, phone, phone, [], [], [], [], phone, phone], 0, ""])


class Words(unittest.TestCase):
    def test_the_tour_says_a_full_pad_plays(self):
        tour = read("tour.js")
        self.assertIn("Full pad: play from it", tour)
        self.assertNotIn("Full pad: jump to it", tour)


if __name__ == "__main__":
    unittest.main()
