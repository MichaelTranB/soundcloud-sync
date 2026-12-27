"""The phone page's Playlists screen (m.html window.plists) and the song opened from it: every playlist there once,
whatever its name, its songs counted as shown, and only the song asked for last opens."""
import json, os, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")

STUBS = r"""
let songs = [], view = [], idx = -1, cur = null, imports = null, lists = null, acct = 'A', isOn = true, slow = {}, gone = new Set(), kvs = {};
const fixSong = () => {};
const window = globalThis, API = '', AUDIO = 'audio', PACK_WAIT = 1, enc = encodeURIComponent, esc = String, many = String;
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v)), saved = {};
const localStorage = {getItem: k => k in saved ? saved[k] : null, setItem: (k, v) => { saved[k] = v; }};
const list = () => { const s = new Set(); return {s, add: c => s.add(c), remove: c => s.delete(c), contains: c => s.has(c), toggle: (c, on) => on ? s.add(c) : s.delete(c)}; };
const els = {}, marked = [];
const $ = id => (els[id] = els[id] || {textContent: '', innerHTML: '', value: '', dataset: {}, scrollTop: 0, clientHeight: 500, offsetTop: 0, classList: list(), setAttribute() {}, close() {}, addEventListener() {},
  querySelector: q => ({classList: {add: () => marked.push(q)}, offsetTop: 0, offsetHeight: 10, scrollIntoView() {}})});
const document = {body: {classList: list()}}, history = {replaceState() {}}, A = {src: '', pause() {}};
const URL = {createObjectURL: () => 'blob:x', revokeObjectURL() {}}, caches = {open: async () => ({match: async () => null})};
const nap = ms => new Promise(r => setTimeout(r, ms));
let answer = null, took = null, tagNames = {}; const takeLists = d => { took = d; return true; }, fillFilter = () => {};
const api = async p => { if (answer) return answer; const f = decodeURIComponent(p.split('f=')[1]); await nap(slow[f] || 0); if (gone.has(f)) throw new Error('offline'); return {f, cues: {pads: [], mem: []}, wave: null}; };
const kv = async (k, d) => k in kvs ? kvs[k] : d, put = async (s, v, k) => { kvs[k] = v; }, get = async () => null, savePack = async () => {}, editsFor = async () => [];
const no = () => {}, online = no, toast = no, notes = no, loopShow = no, gridFlush = no, drawGridRow = no, drawMixes = no, bandWave = no, storeLine = no, keepCues = no, flush = no, pickDue = no;
const undoKey = (w, f) => w + f, aacUrl = f => f, soundUp = () => true, lookKey = () => 'look';
let choice, me = null; const ownLists = {can: () => false, look: () => [], known: () => true, fresh: no, load: no, over: l => l};  // (yours: cloud/test/phone-lists.test.mjs)
const songRow = (s, i, n) => `<div class="row" data-i="${i}">${n} ${s.t}</div>`;
function render() { if (globalThis.plists && plists.draw()) return; view = songs.slice(); }
"""

SCENARIOS = r"""
(async () => {
  const out = {}, mk = n => ({f: n, t: n.toUpperCase()}), L = (name, ...files) => ({name, files}), way = t => ({t, a: '', url: ''});
  const I = (id, name, ...items) => ({id, name, url: '', items});
  await nap(0); out.reopened = document.body.classList.contains('pls');  // (the screen left open last time, back by itself)
  const shown = () => $('#plRows').innerHTML.replace(/<div class="tags">.*?<\/div>/gs, '').replace(/<[^>]+>/g, '|').split('|').map(x => x.trim()).filter(Boolean);
  const keys = () => [...$('#plRows').innerHTML.matchAll(/data-pl="([^"]*)"/g)].map(m => m[1]);
  const tap = d => $('#plRows').onclick({target: {closest: q => q === '.row' ? {dataset: d} : null}});
  const set = (s, l, i) => { plists.reset(); songs = s.map(mk); lists = l; imports = i; $('#tabLists').onclick(); };
  // every playlist: [its name, its line, what it opens]
  const see = (s, l, i) => {
    set(s, l, i); const all = shown(), k = keys();
    return k.map((key, n) => { tap({pl: key}); const rows = shown().join(' '); $('#plBack').onclick(); return [all[2 * n], all[2 * n + 1], rows]; });
  };
  const abc = ['a', 'b', 'c', 'd', 'e', 'f'];
  out.oneTitle = see(abc, [L('Set', 'a', 'b')], [I('1', 'Set', way('X')), I('2', 'Set', 'a', 'b')]);
  out.usbToo = see(abc, [L('Warmup', 'a', 'b')], [I('1', 'Warmup', way('X'))]);
  set(abc, [L('JL', 'a', 'b'), L('JL (2)', 'c')], [I('1', 'JL', 'c', way('X'))]);
  songs[0].pl = songs[1].pl = 'JL'; render(); out.synced = shown();
  out.otherName = see(abc, [L('Opener', 'a'), L('New set', 'a')], [I('1', 'New set', way('X'), 'a')]);
  out.twoMacs = see(abc, [L('Set', 'a', 'b', 'c')], [I('1', 'Set', 'a', way('B'), way('C')), I('1', 'Set', 'a', 'b', 'c')]);
  out.cutShort = see(abc, [L('JL', 'a', 'b', 'c', 'd')], [I('sync-1', 'JL', way('N'), 'a', 'b')]);
  out.kept = imports[0].items.length;  // (what came from the Mac isn't changed by it)
  out.deleted = see(['a', 'b', 'd', 'e'], [L('Usb', 'a', 'b', 'c', 'd', 'e')], []);

  // the playlist's last song on its way comes in, its entry goes: the one open stays open
  set(abc, [L('JL', 'a', 'b')], [I('sync-1', 'JL', 'a', way('B'))]); songs[0].pl = 'JL'; tap({pl: keys()[0]});
  imports = []; render(); out.stays = [$('#plName').textContent, view.map(s => s.f)];

  // it changes while a song of it is open: back marks that song's row; Next goes on from it
  set(abc, [L('Usb', 'a', 'b', 'c')], []); tap({pl: 'n:Usb'}); await openSong(1);
  lists = [L('Usb', 'd', 'a', 'b', 'c')]; $('#back').onclick(); out.marked = marked.slice(-1);

  // Looks good, with the Songs list on Needs review: a song of a playlist stays open; one opened from Songs moves on
  set(abc, [L('Usb', 'a', 'b', 'c')], []); $('#filter').value = 'review'; tap({pl: 'n:Usb'}); await openSong(0);
  await $('#ok').onclick(); await nap(20); out.ok = [cur.s.f]; $('#tabSongs').onclick(); await openSong(0); cur.s.ok = 0;
  await $('#ok').onclick(); await nap(20); out.ok.push(cur.s.f);

  // three quick Nexts, each one song on, the first one's answer last
  set(abc, [L('Usb', ...abc)], []); tap({pl: 'n:Usb'}); await openSong(0); slow = {b: 40, c: 20};
  for (let n = 0; n < 3; n++) $('#next').onclick(); await nap(80); out.next = [cur.s.f, idx, $('#title').textContent];
  $('#next').onclick(); $('#next').onclick(); await nap(10); $('#next').onclick(); await nap(10); out.end = cur.s.f;  // (never past the last)
  // a slow song left for another playlist, or for Back, never opens
  slow = {a: 40}; $('#back').onclick(); tap({i: '0'}); $('#plBack').onclick(); await nap(60); out.left = [document.body.classList.contains('song'), cur.s.f];
  tap({pl: 'n:Usb'}); await openSong(2); $('#prev').onclick(); $('#prev').onclick(); $('#back').onclick(); await nap(60); out.back = document.body.classList.contains('song');
  // one that can't be had: Next goes on from the song still open
  slow = {}; gone.add('d'); await openSong(2); $('#next').onclick(); await nap(10); gone.clear(); $('#next').onclick(); await nap(10); out.missed = cur.s.f;
  // the Mac couldn't read them this time: the last ones kept here stay, never another account's
  out.unread = [];
  for (const who of ['A', 'B']) {
    kvs = {lists: {who, lists: [], imports: [I('1', 'Set', 'a')]}}; answer = {lists: [], imports: null}; await loadLists();
    out.unread.push([took.imports && took.imports.length, kvs.lists.who]);
  }
  console.log(JSON.stringify(out)); process.exit(0);
})().catch(e => { console.error(e.stack); process.exit(1); });
"""


def cut(html, a, b):
    i = html.index(a)
    return html[i:html.index(b, i)]


@unittest.skipUnless(NODE, "no node")
class PhoneLists(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = cls.html = f.read()
        code = cut(html, "let url = null;", "// ---- time and the grid") + cut(html, "async function loadLists() {", "\n}\n") + "\n}\n" + \
            "localStorage.setItem('crate-pl', '{\"on\":true,\"open\":\"\"}');\n" + cut(html, "window.plists = (", "</script>")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "lists.js")
            with open(path, "w") as f:
                f.write(STUBS + code + SCENARIOS)
            r = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_the_screen_left_open_comes_back_by_itself(self):
        self.assertTrue(self.out["reopened"])

    def test_two_playlists_of_one_title_are_both_there(self):
        self.assertEqual(self.out["oneTitle"], [["Set", "SoundCloud · 0 of 1 songs", "1 X"], ["Set", "SoundCloud · 2 songs", "1 A 2 B"]])

    def test_a_usb_list_named_as_one_still_to_come_is_there_too(self):
        self.assertEqual(self.out["usbToo"], [["Warmup", "SoundCloud · 0 of 1 songs", "1 X"], ["Warmup", "USB · 2 songs", "1 A 2 B"]])

    def test_one_titled_as_the_synced_playlist_never_hides_it(self):
        self.assertEqual(self.out["synced"], ["JL", "SoundCloud · 1 of 2 songs", "JL", "SoundCloud · 2 songs"])

    def test_a_usb_list_of_another_name_with_the_same_songs_is_its_own(self):
        self.assertEqual(self.out["otherName"], [["New set", "SoundCloud · 1 of 2 songs", "1 X 2 A"], ["Opener", "USB · 1 song", "1 A"]])

    def test_the_fuller_of_two_macs_copies_is_shown_once(self):
        self.assertEqual(self.out["twoMacs"], [["Set", "SoundCloud · 3 songs", "1 A 2 B 3 C"]])

    def test_a_song_only_the_decks_list_has_is_not_lost(self):
        self.assertEqual(self.out["cutShort"], [["JL", "SoundCloud · 4 of 5 songs", "1 N 2 A 3 B 4 C 5 D"]])
        self.assertEqual(self.out["kept"], 3)

    def test_a_song_not_here_any_more_is_not_counted(self):
        self.assertEqual(self.out["deleted"], [["Usb", "USB · 4 songs", "1 A 2 B 3 D 4 E"]])

    def test_the_synced_playlist_stays_open_once_all_of_it_is_here(self):
        self.assertEqual(self.out["stays"], ["JL", ["a", "b"]])

    def test_back_marks_the_songs_own_row(self):
        self.assertEqual(self.out["marked"], ['[data-i="2"]'])

    def test_looks_good_in_a_playlist_stays_on_the_song(self):
        self.assertEqual(self.out["ok"], ["a", "b"])  # (and from Songs, on Needs review, it still moves on)

    def test_each_quick_next_is_one_song_on(self):
        self.assertEqual(self.out["next"], ["d", 3, "D"])
        self.assertEqual(self.out["end"], "f")

    def test_a_slow_song_left_behind_never_opens(self):
        self.assertEqual(self.out["left"], [False, "f"])
        self.assertFalse(self.out["back"])

    def test_after_a_song_that_isnt_here_next_goes_on_from_the_open_one(self):
        self.assertEqual(self.out["missed"], "d")

    def test_playlists_the_mac_couldnt_read_this_time_stay(self):
        self.assertEqual(self.out["unread"], [[1, "A"], [None, "A"]])

    def test_a_rows_tags_leave_room_for_the_name(self):
        css = self.html[:self.html.index("</style>")]
        self.assertRegex(css, r"#plRows \.tags \{[^}]*max-width: 9rem")
        self.assertRegex(css, r"#plRows \.tag\.tg \{[^}]*flex: 0 1 auto")


if __name__ == "__main__":
    unittest.main()
