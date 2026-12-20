"""rekordbox's keyboard shortcuts in the Cue Editor (keys.js, cueeditor.js's keys) and the Shortcuts page, run in node."""
import json, os, re, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
KEYS = open(os.path.join(HERE, "keys.js"), encoding="utf-8").read()
JS = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
PAGE = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()
APP = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()


def run(code, platform="MacIntel", picked=None):
    pre = ("Object.defineProperty(globalThis, 'navigator', { value: { platform: %s }, configurable: true }); globalThis.window = globalThis; const handlers = {};\n"
           "globalThis.localStorage = { getItem: () => %s, setItem() {} };\n"
           "globalThis.addEventListener = (k, f) => { (handlers[k] = handlers[k] || []).push(f); };\n") % (json.dumps(platform), json.dumps(picked))
    r = subprocess.run([NODE, "-e", pre + KEYS + "\n" + code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def slice_(start, end):
    i = JS.index(start)
    return JS[i:JS.index(end, i)]


@unittest.skipUnless(NODE, "needs node")
class Keys(unittest.TestCase):
    def test_no_key_does_two_things(self):
        for platform in ("MacIntel", "Win32"):
            for kit, least in (("P1", 90), ("P2", 60)):
                out = run("""
const K = window.crateKeys, set = %s, seen = new Map(), twice = [];
K[set].forEach(r => [].concat(r.k).forEach(k => k.split('|').forEach(one => {
  const a = K.act(set, r, one); if (!a) return; const id = K.id(K.parse(one)), was = seen.get(id);
  if (was) twice.push([one, was, r.f]); seen.set(id, r.f); })));
const bad = K[set].flatMap(r => [].concat(r.k).flatMap(k => k.split('|'))).filter(k => !K.parse(k).code);
const listed = K[set].filter(r => Array.isArray(r.a)).filter(r => [].concat(r.k).some(k => k.split('|').length !== r.a.length));
console.log(JSON.stringify([twice, bad, seen.size, K.binds(set).size, listed.map(r => r.f)]));
""" % json.dumps(kit), platform)
                self.assertEqual(out[0], [], (platform, kit))
                self.assertEqual(out[1], [], (platform, kit))
                self.assertGreater(out[2], least, (platform, kit))
                self.assertEqual(out[3], out[2])
                self.assertEqual(out[4], [])  # (one action for each key of "a|b")

    def test_rekordbox_s_own_clash_and_the_keys_kept(self):
        out = run("""
const K = window.crateKeys, r = f => K.P1.find(x => x.f === f), b = K.binds('P1').get(K.id(K.parse('Shift+O')));
console.log(JSON.stringify([b, K.act('P1', r('Master tempo'), 'Shift+5'), K.act('P1', r('Master tempo'), 'Shift+O'),
  K.act('P2', K.P2.find(x => x.f === 'Clear hot cue A–E'), 'Cmd+Shift+5'), K.act('P2', K.P2.find(x => x.f === 'Clear hot cue A–E'), 'Cmd+Shift+0'),
  K.P1.find(x => x.f === 'Search the collection').k]));
""")
        self.assertEqual(out, [["mdel", 1], "keylock", None, None, "clear:4", "Ctrl+F"])  # ⇧O: Delete memory cue; ⌘⇧5 the Mac's
        win = run("console.log(JSON.stringify(window.crateKeys.P2.find(x => x.f === 'Search the collection').k))", "Win32")
        self.assertEqual(win, "Opt+F")  # (Alt+F on Windows, as rekordbox)

    def test_every_working_key_has_its_action(self):
        acts = run("""console.log(JSON.stringify([...new Set([...window.crateKeys.P1, ...window.crateKeys.P2].filter(r => r.a)
  .flatMap(r => [].concat(r.a)).map(a => a.split(':')[0]))]))""")
        block = slice_("  const ACT = {", "\n  };\n")
        have = set(re.findall(r"(?:^    |, )(\w+): ", block, re.M))
        self.assertEqual(sorted(set(acts) - have), [])
        self.assertGreaterEqual(len(acts), 38)

    def test_how_many_work(self):
        out = run("""const K = window.crateKeys;
console.log(JSON.stringify(['P1', 'P2'].map(s => [K[s].length, K[s].filter(r => [].concat(r.k).some(k => k.split('|').some(o => K.act(s, r, o)))).length])));""")
        self.assertEqual(out, [[67, 54], [37, 29]])

    def test_michaels_keys(self):
        """⇧→ loads deck 2, Z plays deck 1, A is deck 1's cue, Q its beat sync, H and Y deck 2's cue and sync."""
        body = slice_("  const RB = window.crateKeys", "  const other = D =>")
        out = run("""
const decks = [{ n: 0 }, { n: 1 }]; let active = 0; const calls = [], titles = () => {};
const ACT = new Proxy({}, { get: (t, act) => (D, arg) => calls.push([act, D.n, arg]) });
%s
const press = (code, mod = {}) => rb({ code, shiftKey: !!mod.shift, metaKey: !!mod.cmd, altKey: !!mod.alt, ctrlKey: !!mod.ctrl, preventDefault() {} });
press('ArrowRight', { shift: true }); press('ArrowLeft', { shift: true }); press('KeyZ'); press('KeyA'); press('KeyQ');
press('KeyH'); press('KeyY'); press('KeyY', { shift: true }); press('Digit1'); press('Digit6'); press('Digit4', { alt: true, shift: true });
const none = [press('KeyK', { cmd: true, shift: true }), press('KeyT', { cmd: true })];
console.log(JSON.stringify([calls, none]));
""" % body)
        self.assertEqual(out[0], [["load", 1, None], ["load", 0, None], ["play", 0, None], ["cue", 0, None], ["sync", 0, None],
                                  ["cue", 1, None], ["sync", 1, None], ["master", 1, None], ["hot", 0, 0], ["hot", 1, 0], ["gshift", 0, 1]])
        self.assertEqual(out[1], [False, False])  # not rekordbox's; ⌘T the browser keeps

    def test_performance_2_when_picked(self):
        """Picked on the Shortcuts page: W plays deck 1, S deck 2, Q reverses deck 1, F5 its key lock, ⌥1 a 1/8 beat loop;
        picked back while the Cue Editor is open, Z plays deck 1 again at once."""
        body = slice_("  const RB = window.crateKeys", "  const other = D =>")
        out = run("""
const decks = [{ n: 0 }, { n: 1 }]; let active = 0; const calls = [], titles = () => {};
const ACT = new Proxy({}, { get: (t, act) => (D, arg) => calls.push([act, D.n, arg]) });
%s
const press = (code, mod = {}) => rb({ code, shiftKey: !!mod.shift, metaKey: !!mod.cmd, altKey: !!mod.alt, ctrlKey: !!mod.ctrl, preventDefault() {} });
press('KeyW'); press('KeyS'); press('KeyQ'); press('F5'); press('Digit1', { alt: true }); press('Digit0', { alt: true }); press('Digit5');
press('BracketLeft', { alt: true }); press('KeyR'); press('KeyR', { cmd: true }); press('ArrowDown', { alt: true });
const z = press('KeyZ');
localStorage.getItem = () => 'P1'; handlers.storage.forEach(f => f({ key: 'crate.keys' })); press('KeyZ');
console.log(JSON.stringify([calls, z]));
""" % body, picked="P2")
        self.assertEqual(out[0], [["play", 0, None], ["play", 1, None], ["rev", 0, None], ["keylock", 0, None], ["beats", 0, 0.125],
                                  ["beats", 1, 2], ["hot", 0, 4], ["reloop", 0, None], ["tempo", 0, 0.2], ["reveal", 0, None],
                                  ["bpm", 0, -1], ["play", 0, None]])
        self.assertFalse(out[1])  # (Z: a sampler slot in Performance 2)

    def test_a_key_held_as_the_window_goes_is_let_go(self):
        """⌘Tab away with pitch bend, CUE or slip reverse held: the key-up never comes, so they let go on blur."""
        body = slice_("  // SLIP REVERSE, held", "  // the METRONOME")
        out = run("""
const calls = [], docs = {}, document = { hidden: true, addEventListener: (k, f) => { docs[k] = f; } };
const performance = { now: () => 1000 }, retime = () => {}, drawTrans = () => {}, say = t => calls.push(t);
const rate = D => calls.push(['rate', D.n, D.bend]), cueUp = D => calls.push(['cueUp', D.n]), seek = (D, s) => calls.push(['seek', D.n, s]);
const audio = { paused: false, playbackRate: 1, setReverse: v => { calls.push(['reverse', v]); return true; } };
const decks = [{ n: 0, bend: 1, bendKey: 'KeyE' }, { n: 1, cueKey: 'KeyH', audio, reverse: false }];
const now = () => 30;
%s
slipDown(decks[1], { code: 'KeyJ' });
handlers.blur.forEach(f => f());
docs.keyup({ code: 'KeyJ' });
console.log(JSON.stringify([calls, decks.map(D => [D.bendKey || null, !!D.slip])]));
""" % body)
        self.assertEqual(out[0], [["reverse", True], ["rate", 0, 0], ["cueUp", 1], ["reverse", False], ["seek", 1, 30]])
        self.assertEqual(out[1], [[None, False], [None, False]])

    def test_a_song_dropped_on_either_deck_loads_there(self):
        body = slice_("  const SONG = 'application/x-crate-song';", "  // ---- the tabs")
        out = run("""
const calls = []; let active = 0;
const list = [{ file: 'a.mp3', title: 'A' }, { file: 'b.mp3', title: 'B' }], songs = () => list;
const load = (D, s) => calls.push(['load', D.n, s.file]);
const el = () => { const on = {}, cls = new Set(); return { on, cls, addEventListener: (k, f) => { on[k] = f; }, contains: () => false,
  classList: { toggle: (c, v) => v ? cls.add(c) : cls.delete(c) } }; };
const decks = [0, 1].map(n => { const panel = el(), wv = el(); return { n, panel, wv }; });
%s
decks.forEach(D => dropOn(D.panel, D));
const ev = (types, data) => { const e = { types, prevented: false, dataTransfer: { types, dropEffect: '', getData: k => data[k] || '' },
  preventDefault() { e.prevented = true; } }; return e; };
const song = ev(['application/x-crate-song', 'text/plain'], { 'application/x-crate-song': 'b.mp3' });
decks[1].panel.on.dragover(song); const lit = [...decks[1].panel.cls];
decks[1].panel.on.drop(song); const after = [...decks[1].panel.cls, active];
window.crateDragSong = list[0];
decks[0].panel.on.drop(ev(['application/x-crate-song'], { 'application/x-crate-song': 'a.mp3' }));
const file = ev(['Files'], {}); decks[0].panel.on.dragover(file); decks[0].panel.on.drop(file);
console.log(JSON.stringify([calls, lit, after, active, file.prevented]));
""" % body)
        self.assertEqual(out[0], [["load", 1, "b.mp3"], ["load", 0, "a.mp3"]])
        self.assertEqual(out[1], ["ceDrop"])
        self.assertEqual(out[2], [1])
        self.assertEqual(out[3], 0)
        self.assertFalse(out[4])  # (a file from Finder, or anything else: left to the page)

    def test_typing_in_a_box_swallows_every_key(self):
        body = slice_("  function keys(e) {", "\n  }\n") + "\n  }\n"
        out = run("""
const calls = [], tab = 'cues', active = 0;
const decks = [{ sel: 2, pads: [1, 1, 1] }];
const toggle = () => calls.push('toggle'), jump = () => calls.push('jump'), del = () => calls.push('del'),
      undo = () => calls.push('undo'), drawPads = () => calls.push('draw'), openKeys = () => calls.push('keys'),
      rb = e => { calls.push('rb:' + e.code); return true; };
%s
const box = (tagName, type) => ({ tagName, type, closest(q) { return q.includes('input') ? this : null; } });
const page = { closest() { return null; } };
const press = (target, code, key, mod = {}) => keys({ target, code, key, ...mod, preventDefault() {} });
for (const t of [box('INPUT', 'text'), box('INPUT', 'search'), box('TEXTAREA'), box('DIV')]) {
  press(t, 'KeyZ', 'z'); press(t, 'KeyA', 'a'); press(t, 'KeyQ', 'q'); press(t, 'Digit1', '1');
  press(t, 'ArrowRight', 'ArrowRight', { shiftKey: true }); press(t, 'Slash', '?', { shiftKey: true });
}
const typed = calls.length;
press(page, 'KeyZ', 'z'); press(page, 'Space', ' ');
console.log(JSON.stringify([typed, calls]));
""" % body)
        self.assertEqual(out, [0, ["rb:KeyZ", "toggle"]])

    def test_the_shortcuts_page(self):
        self.assertIn('<script src="/keys.js"></script>\n<script src="/cueeditor.js"></script>', PAGE)
        self.assertIn('"/keys.js"', APP)
        self.assertIn('self.page() == "/keys"', APP)
        html = open(os.path.join(HERE, "keys.html"), encoding="utf-8").read()
        self.assertIn('<script src="/keys.js"></script>', html)
        self.assertIn("Practise", html)
        css = re.sub(r"<script>[\s\S]*</script>", "", html)
        self.assertEqual(re.findall(r"(?<![\d.])(?!1px|2px|999px)\d+px", css), [])  # sized in rem, so browser zoom scales it
        self.assertIn("textContent: 'Shortcuts'", JS)


if __name__ == "__main__":
    unittest.main()
