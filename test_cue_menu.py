"""Open in Cue Editor (the Library's ⋯) and the song's ⋯ on each Cue Editor deck, run in node."""
import json, os, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
JS = open(os.path.join(HERE, "cueeditor.js"), encoding="utf-8").read()
PAGE = open(os.path.join(HERE, "dj.html"), encoding="utf-8").read()


def run(code):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "needs node")
class OpenInCueEditor(unittest.TestCase):
    def test_it_sits_right_under_open_in_rekordbox(self):
        menu = PAGE[PAGE.index("function menu(song)"):PAGE.index("function row(song)")]
        rb, ce = menu.index("label: 'Open in rekordbox'"), menu.index("label: 'Open in Cue Editor'")
        self.assertLess(rb, ce)
        self.assertNotIn("label:", menu[rb + 10:ce])  # nothing in between

    def opened(self, loaded, file="new.aiff"):
        i = JS.index("  window.crateCueOpen ="); line = JS[i:JS.index("};", i) + 2]
        return run("""
const window = {}; let active = -1, tab = 'lib'; const shown = [];
const decks = %s.map((s, n) => ({ n, song: s }));
function show(t) { tab = t; } function load(D, s) { D.song = s; }
%s
const n = window.crateCueOpen({ file: '%s' });
console.log(JSON.stringify([n, active, tab, decks.map(d => d.song && d.song.file)]));
""" % (json.dumps(loaded), line, file))

    def test_the_free_deck_takes_it(self):
        self.assertEqual(self.opened([{"file": "a.mp3"}, None]), [1, 1, "cues", ["a.mp3", "new.aiff"]])
        self.assertEqual(self.opened([None, None]), [0, 0, "cues", ["new.aiff", None]])

    def test_already_on_a_deck_that_deck_is_picked_not_a_second_copy(self):
        self.assertEqual(self.opened([None, {"file": "a.mp3"}], "a.mp3"), [1, 1, "cues", [None, "a.mp3"]])

    def test_both_full_deck_1_takes_it(self):
        self.assertEqual(self.opened([{"file": "a.mp3"}, {"file": "b.mp3"}]), [0, 0, "cues", ["new.aiff", "b.mp3"]])


@unittest.skipUnless(NODE, "needs node")
class FromTheMainPage(unittest.TestCase):
    """/dj?cue=<file>#cues (the main page's ⋯ "Open in Cue Editor"): the Cue Editor tab, that song on a deck."""
    def asked(self, search, lists):
        i = JS.index("  let asked = new URLSearchParams"); part = JS[i:JS.index("  window.crateWave =", i)]
        return run("""
const location = { pathname: '/dj', search: %s, hash: '#cues' }; let url = null, tab = 'lib', said = null;
const history = { replaceState: (a, b, u) => { url = u; } };
const window = { crateCueOpen: s => { tab = 'cues'; window.got = s.file; } };
const decks = [{}, {}]; function show(t) { tab = t; } function say(D, m) { said = m; }
let S = { songs: [] };
function songs() { return S.songs; }
%s
const out = [];
for (const l of %s) { S = { songs: l.map(f => ({ file: f })) }; opened(); out.push([tab, window.got || null, url, said]); }
console.log(JSON.stringify(out));
""" % (json.dumps(search), part, json.dumps(lists)))

    def test_waits_for_the_songs_then_opens_that_one_once(self):
        got = self.asked("?cue=Artist%20-%20Song.mp3", [[], ["b.mp3", "Artist - Song.mp3"], ["Artist - Song.mp3"]])
        self.assertEqual(got[0], ["lib", None, None, None])  # (the library not in yet: nothing)
        self.assertEqual(got[1], ["cues", "Artist - Song.mp3", "/dj#cues", None])
        self.assertEqual(got[2], got[1])  # (once only)

    def test_other_query_kept_and_a_song_not_there_is_said(self):
        got = self.asked("?x=1&cue=gone.mp3", [["b.mp3"]])
        self.assertEqual(got[0], ["cues", None, "/dj?x=1#cues", "That song isn't in the library yet."])

    def test_no_cue_asked_nothing_happens(self):
        self.assertEqual(self.asked("", [["b.mp3"]])[0], ["lib", None, None, None])


@unittest.skipUnless(NODE, "needs node")
class DeckMenu(unittest.TestCase):
    def items(self, song, layout="drops"):
        part = PAGE[PAGE.index("const GONE = {"):PAGE.index("async function removeSongs")] + \
            PAGE[PAGE.index("function removeItems(song)"):PAGE.index("function menu(song)")]
        return run("""
let S = { usb: 'Lexar', rbOpen: false, options: { cueLayout: %s } }; const num = n => String(n);
function throwAway() {} function removeSongs() {} function unremove() {} function dropsAsk() {}
const DROPS = 'Fill in from my drops', dropsOn = () => (S.options || {}).cueLayout === 'drops';
%s
console.log(JSON.stringify(deckItems(%s).map(i => [i.label, i.ask || '', i.yes || ''])));
""" % (json.dumps(layout), part, json.dumps(song)))

    def test_the_fill_is_there_with_its_cue_layout_only(self):
        song = {"file": "a.mp3", "title": "Song"}
        self.assertEqual([len(self.items(song, x)) for x in ("drops", "parts", None)], [5, 4, 4])

    def test_the_same_with_the_librarys_confirm_lines(self):
        got = self.items({"file": "a.mp3", "title": "Song"})
        self.assertEqual(got.pop(0)[0], "Fill in from my drops")
        self.assertEqual([g[0] for g in got], ["Wrong or bad file", "Remove from USB", "Remove from Mac", "Delete everywhere"])
        self.assertIn("Throw it back?", got[0][1])
        self.assertEqual(got[1][1], 'Remove "Song" from your USB? It stays on your Mac and in The Crate.')
        self.assertTrue(got[2][1].startswith('Remove "Song" from your Mac and The Crate?'))
        self.assertTrue(got[3][1].startswith('Delete "Song" from your Mac, The Crate and your USB?'))
        self.assertEqual([g[2] for g in got], ["Throw back", "Remove", "Remove", "Delete"])

    def test_the_library_row_uses_the_same_items(self):
        menu = PAGE[PAGE.index("function menu(song)"):PAGE.index("function row(song)")]
        self.assertIn("badItem(song),", menu)
        self.assertIn("...removeItems(song)", menu)
        self.assertIn("songMenu(", JS)  # the shared menu, not a copy
        self.assertNotIn("className: 'songmenu'", JS)  # no menu of its own

    def test_keys_in_the_open_menu_dont_reach_the_deck(self):
        self.assertIn("closest('input, select, textarea, [contenteditable], dialog, .songmenu')", JS)


@unittest.skipUnless(NODE, "needs node")
class LeavesAndComesBack(unittest.TestCase):
    def test_removed_from_mac_empties_the_deck_and_undo_puts_it_back(self):
        part = JS[JS.index("  const onMac = f =>"):JS.index("  function drawTrans(D) {")]
        out = run("""
const songs = () => S.songs; const told = []; const loaded = [];
function songMenu() {} function drawHead() {} function drawPads() {} function drawTools() {} function drawTrans() {} function busy() {}
function say(D, t) { told.push(t); } function load(D, s) { D.song = s; loaded.push(s.file); }
const audio = { paused: false, close() { this.paused = true; } };  // deckAudio (PR 111): close() stops it and lets it go
%s
const A = { file: 'a.mp3', title: 'A' }, B = { file: 'b.mp3', title: 'B' };
const D1 = { n: 0, song: A, audio, pads: [1] }, D2 = { n: 1, song: B, audio: null };
let S = { songs: [A, B] }; [D1, D2].forEach(gone);
const steady = [D1.song.file, D2.song.file];
S = { songs: [{ ...A, only: 'usb' }, B] }; [D1, D2].forEach(gone);  // Remove from Mac: only on the USB now
const after = [D1.song, D1.gone && D1.gone.file, audio.paused, D1.pads.length, D2.song.file];
S = { songs: [] }; [D1, D2].forEach(gone);  // (a state with no songs yet changes nothing)
S = { songs: [A, B] }; [D1, D2].forEach(gone);  // Undo
console.log(JSON.stringify([steady, after, D1.song.file, D1.gone, loaded, told]));
""" % part)
        self.assertEqual(out, [["a.mp3", "b.mp3"], [None, "a.mp3", True, 8, "b.mp3"], "a.mp3", None, ["a.mp3"], ["Back on deck 1."]])

    def test_another_song_loaded_meanwhile_stays(self):
        part = JS[JS.index("  const onMac = f =>"):JS.index("  function drawTrans(D) {")]
        out = run("""
const songs = () => S.songs; const loaded = [];
function songMenu() {} function drawHead() {} function drawPads() {} function drawTools() {} function drawTrans() {} function busy() {} function say() {}
function load(D, s) { D.gone = null; D.song = s; loaded.push(s.file); }
%s
const A = { file: 'a.mp3' }, C = { file: 'c.mp3' };
const D = { n: 0, song: A, audio: null };
let S = { songs: [C] }; gone(D);
load(D, C); loaded.length = 0;
S = { songs: [A, C] }; gone(D);
console.log(JSON.stringify([D.song.file, loaded]));
""" % part)
        self.assertEqual(out, ["c.mp3", []])

    def test_a_file_renamed_or_converted_is_loaded_again_not_dropped(self):
        part = JS[JS.index("  const onMac = f =>"):JS.index("  function drawTrans(D) {")]
        out = run("""
const songs = () => S.songs; const told = []; const loaded = [];
function songMenu() {} function drawHead() {} function drawPads() {} function drawTools() {} function drawTrans() {} function busy() {}
function say(D, t) { told.push(t); } function load(D, s) { D.gone = null; D.song = s; loaded.push(s.file); }
%s
const A = { file: 'a.flac', key: 'https://soundcloud.com/x/a' }, own = { file: 'b.flac', key: 'file:b.flac' };
const D1 = { n: 0, song: A, audio: null }, D2 = { n: 1, song: own, audio: null };
let S = { songs: [{ ...A, file: 'a.aiff' }, { ...own, file: 'b.aiff', key: 'file:b.aiff' }] }; [D1, D2].forEach(gone);
console.log(JSON.stringify([D1.song.file, D2.song, D2.gone.file, loaded, told]));
""" % part)
        self.assertEqual(out, ["a.aiff", None, "b.flac", ["a.aiff"], ["Its file changed (AIFF): loaded again on deck 1."]])

    def test_the_draw_hook_checks_each_deck(self):
        self.assertIn("decks.forEach(gone)", JS)


MAIN = open(os.path.join(HERE, "index.html"), encoding="utf-8").read()


@unittest.skipUnless(NODE, "needs node")
class FromTheMainPage(unittest.TestCase):
    def test_it_sits_right_under_open_in_rekordbox_there_too(self):
        m = MAIN[MAIN.index("songMenu(t.file"):]
        rb, ce = m.index("label: 'Open in rekordbox'"), m.index("label: 'Open in Cue Editor'")
        self.assertNotIn("label:", m[rb + 10:ce])
        self.assertIn("location.href = '/dj?cue=' + encodeURIComponent(t.file) + '#cues'", m)

    def go(self, search, songs):
        i = JS.index("  let asked = new URLSearchParams"); part = JS[i:JS.index("  window.crateWave =", i)]
        return run("""
let url = null; const told = []; const opened_ = [];
const location = { search: %s, pathname: '/dj', hash: '#cues' };
const history = { replaceState(a, b, u) { url = u; } };
const window = { crateCueOpen: s => opened_.push(s.file) };
let S = { songs: [] }; const songs = () => S.songs; const decks = [{ n: 0 }];
function show() {} function say(D, t) { told.push(t); }
%s
opened();  // the songs aren't in yet: it waits
const early = [opened_.length, url];
S = { songs: %s }; opened(); opened();  // in: loaded once
console.log(JSON.stringify([early, opened_, url, told]));
""" % (json.dumps(search), part, json.dumps(songs)))

    def test_the_song_is_loaded_once_the_library_is_in(self):
        self.assertEqual(self.go("?cue=Spotify%20Liked%20Songs%2Fa.mp3", [{"file": "b.mp3"}, {"file": "Spotify Liked Songs/a.mp3"}]),
                         [[0, None], ["Spotify Liked Songs/a.mp3"], "/dj#cues", []])

    def test_a_song_not_in_the_library_says_so(self):
        self.assertEqual(self.go("?cue=gone.mp3", [{"file": "b.mp3"}]), [[0, None], [], "/dj#cues", ["That song isn't in the library yet."]])

    def test_no_ask_nothing_happens(self):
        self.assertEqual(self.go("", [{"file": "b.mp3"}]), [[0, None], [], None, []])

    def test_the_draw_hook_runs_it(self):
        self.assertIn("decks.forEach(gone); opened();", JS)


class WrongSong(unittest.TestCase):
    def test_the_deck_menu_has_the_wrong_song_throw_back(self):
        # "Wrong or bad file" is the wrong-song action: Trash, never taken again, the right copy looked for
        deck = PAGE[PAGE.index("const deckItems = song =>"):].split("\n", 1)[0]
        self.assertIn("song.only === 'usb' ? removeItems(song) :", deck)
        self.assertIn("badItem(song), ...removeItems(song)];", deck)  # (after Add to playlist ▸, mylists.js)
        self.assertIn("/api/soulseek-bad", PAGE[PAGE.index("async function throwAway"):PAGE.index("async function throwAway") + 600])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(NODE, "needs node")
class TypingNeverTouchesPlayback(unittest.TestCase):
    """Typing a cue's name (spaces and all) while the song plays: no pad click, no shortcut, no seek."""

    def test_a_space_in_the_name_box_never_clicks_the_pad(self):
        i = JS.index("  function drawPads(D) {"); body = JS[i:JS.index("  // a cue's name in two lines", i)]
        body = JS[JS.index("  const BAR_STYLES ="):JS.index("  const withBar =")] + body  # (a name's bar, in its style)
        out = run("""
const calls = [];
const El = (tag, p = {}) => Object.assign({ tag, kids: [], dataset: {}, style: { setProperty() {} },
  classList: { toggle() {}, add() {}, remove() {} }, setAttribute() {}, focus() {}, select() {},
  append(...k) { this.kids.push(...k); }, querySelector() { return null; }, querySelectorAll() { return []; } }, p);
const mk = (tag, p = {}) => El(tag, p);
const document = { activeElement: null }, LET = 'ABCDEFGH';
const tint = () => '#fff', light = () => false, clock = s => String(s), fitName = () => {};
const setTimeout = () => {};
function pad(D, i) { calls.push('pad' + i); } function change() { calls.push('change'); }
function moveTo() {} function drawTools() {}
%s
const D = { song: {}, ready: true, sel: 4, naming: 4, dragging: -1, tools: {},
  padBox: El('div'), pads: [null, null, null, null, { s: 12, name: 'Breakdown 1 (35.1)' }, null, null, null] };
drawPads(D);
const b = D.padBox.kids[4], inp = b.kids.find(k => k.className === 'ceName');
let stopped = 0, prevented = 0;
for (const key of ['B', ' ', 'x', ' ', 'Enter']) {
  const e = { key, stopPropagation() { stopped++; }, preventDefault() { prevented++; } };
  inp.onkeyup(e);
  b.onclick();  // what Chromium does after a space or Enter let go inside a button
}
D.naming = -1; b.onclick();  // a plain click on the pad still plays its cue
console.log(JSON.stringify([calls, stopped, prevented]));
""" % body)
        self.assertEqual(out, [["pad4"], 5, 3])

    def test_no_shortcut_while_typing_in_a_box(self):
        i = JS.index("  function keys(e) {"); body = JS[i:JS.index("\n  }\n", i) + 4]
        out = run("""
const calls = [], tab = 'cues', active = 0;
const decks = [{ sel: 2, pads: [1, 1, 1] }];
const toggle = () => calls.push('toggle'), jump = () => calls.push('jump'), del = () => calls.push('del'),
      undo = () => calls.push('undo'), drawPads = () => calls.push('draw');
%s
const box = (tagName, type) => ({ tagName, type, closest(q) { return q.includes('input') ? this : null; } });
const page = { closest() { return null; } };
let prevented = 0;
const press = (target, key, mod = {}) => keys({ target, key, ...mod, preventDefault() { prevented++; } });
for (const t of [box('INPUT', 'text'), box('INPUT', 'search'), box('TEXTAREA'), box('DIV')])
  for (const k of [' ', 'ArrowLeft', 'ArrowRight', 'Enter', 'Backspace', 'Delete', '1', 'a']) press(t, k);
press(box('INPUT', 'text'), 'z', { metaKey: true });
const typed = [calls.length, prevented];
press(page, ' ');
console.log(JSON.stringify([typed, calls]));
""" % body)
        self.assertEqual(out, [[0, 0], ["toggle"]])
