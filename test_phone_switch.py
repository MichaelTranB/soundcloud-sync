"""The phone page when another account signs in (m.html): a song still opening for the one before never comes back on
screen, and the new account's list is drawn only once the saved sounds it no longer has are let go (renewed())."""
import json, os, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")

STUBS = r"""
let log = [], cur = null, songs = [], view = [], idx = -1, url = null, asked = 0, to = -1, lists = [], likedName = '', HOME = '', isOn = true;
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v));
const els = {};
const $ = id => (els[id] = els[id] || {textContent: '', classList: {toggle() {}}, open: false, close() {}});
const document = {body: {classList: {s: new Set(), add(c) { this.s.add(c); }, remove(c) { this.s.delete(c); },
                                     contains(c) { return this.s.has(c); }}}};
const history = {replaceState() {}};
const A = {src: '', pause() {}};
const render = () => log.push('render'), fillFilter = () => {}, sizes = new Map();
const shown = () => document.body.classList.contains('song') ? 0 : render();
let during = null;
const renewed = async () => { log.push('renewed'); if (during) await during(); };
let kvFail = false; const kv = async (k, d) => { if (kvFail) throw new Error('kv'); return d; }; const get = async () => null, savePack = async () => {}, online = () => {}, toast = () => {};
const api = async () => ({cues: {pads: [], mem: []}, wave: null}), editsFor = async () => [], bandWave = () => null;
const AUDIO = 'audio', aacUrl = f => '/a/' + f, enc = encodeURIComponent, API = '', PACK_WAIT = 1, notes = () => {}, draw = () => {};
const drawPads = () => { if (!cur) throw new Error('no song open'); }, loopShow = drawPads, undoKey = (w, f) => 'undo:' + w + ':' + f, gridFlush = () => {}, drawGridRow = () => {};
let match = null;
const caches = {open: async () => ({match: () => { log.push('match'); return match; }})};
const URL = {createObjectURL: () => 'blob:x', revokeObjectURL() {}};
"""

SCENARIOS = r"""
(async () => {
  const out = {};
  // another account signs in while the song's saved sound is still being looked up: it never comes back on screen
  acct = 'A'; view = [{f: 's.mp3', t: 'S'}]; let release; match = new Promise(r => { release = r; });
  const opening = openSong(0);
  for (let i = 0; i < 100 && !log.includes('match'); i++) await null;
  if (!log.includes('match')) throw new Error('never looked for the sound');
  setAcct('B');
  release({blob: async () => 'sound'});
  let err = null; try { await opening; } catch (e) { err = e.message; }
  out.race = {err, cur, song: document.body.classList.contains('song'), src: A.src};
  // the new account's list: drawn only once renewed() has let go of the sounds it doesn't have (none drawn before)
  acct = 'A'; cur = {s: {f: 'x'}, who: 'A'}; document.body.classList.add('song'); log = [];
  await takeSongs({who: 'B', songs: [{f: 'x'}]});
  out.order = {log: log.filter(x => x !== 'match'), cur, acct};
  // a row of the account before tapped while the new one's sounds are renewed: nothing of it opens as the new one's
  acct = 'B'; view = [{f: 'old.mp3', t: 'Old'}]; $('#rows').innerHTML = '<div class="row" data-i="0">Old</div>';
  cur = {s: view[0], who: 'B'}; document.body.classList.add('song'); A.src = '';
  let tapped = null;
  during = async () => { tapped = {rows: $('#rows').innerHTML, view: view.length}; await openSong(0); };
  await takeSongs({who: 'C', songs: [{f: 'new.mp3'}]}); during = null;
  out.tap = {tapped, cur, src: A.src};
  // the phone's own store failing while another account signs in: its list is still drawn (the error still told)
  out.failed = [];
  for (const how of ['kv', 'renewed']) {
    acct = 'C'; cur = null; document.body.classList.remove('song'); log = [];
    kvFail = how === 'kv'; during = how === 'renewed' ? async () => { throw new Error('renewed'); } : null;
    let err = null; try { await takeSongs({who: how, songs: [{f: 'n.mp3'}]}); } catch (e) { err = e.message; }
    kvFail = false; during = null;
    out.failed.push([err, log.includes('render')]);
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
"""


def grab(html, start):
    i = html.index(start)
    return html[i:html.index("\n}\n", i) + 3]


@unittest.skipUnless(NODE, "no node")
class PhoneSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        acct = "".join(ln + "\n" for ln in html.splitlines() if ln.startswith(("let acct = ", "const setAcct = ")))
        code = acct + grab(html, "function closeSong(") + grab(html, "async function openSong(") + \
            grab(html, "async function takeSongs(")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "switch.js")
            with open(path, "w") as f:
                f.write(STUBS + code + SCENARIOS)
            r = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_song_still_opening_for_the_account_before_stays_closed(self):
        self.assertEqual(self.out["race"], {"err": None, "cur": None, "song": False, "src": ""})

    def test_the_new_accounts_list_is_drawn_after_its_sounds_are_renewed(self):
        self.assertEqual(self.out["order"], {"log": ["renewed", "render"], "cur": None, "acct": "B"})

    def test_the_account_befores_rows_cant_be_opened_while_renewing(self):
        self.assertEqual(self.out["tap"], {"tapped": {"rows": "", "view": 0}, "cur": None, "src": ""})

    def test_the_new_accounts_list_is_drawn_even_if_the_phones_store_fails(self):
        self.assertEqual(self.out["failed"], [["kv", True], ["renewed", True]])


if __name__ == "__main__":
    unittest.main()
