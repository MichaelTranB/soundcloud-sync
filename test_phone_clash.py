"""The phone page's side of a clash (m.html): an edit is dated by the server's clock, not a phone clock set wrong, each
one later than the one before on that phone; an edit for a song gone where it was sent is kept on the phone (never
dropped) and sent again once the song is back."""
import json, os, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")

STUBS = r"""
let store = {kv: {}, edits: []}, sent = [], answer = null, serverAhead = 0, signedIn = '';
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v));
const kv = async (k, d) => k in store.kv ? clone(store.kv[k]) : d;
const put = async (s, v, k) => { store.kv[k] = clone(v); };
const get = async () => null;
async function editTx(fn) {
  const s = {put: e => { const i = store.edits.findIndex(x => x.n === e.n); if (i < 0) { e.n = store.edits.length + 1; store.edits.push(e); } else store.edits[i] = e; },
             delete: n => { store.edits = store.edits.filter(x => x.n !== n); }};
  return fn(s, store.edits.map(clone));
}
const API = '', location = {}, HOME = 'the Mac';
const fetch = async (u, o) => {
  const body = o && o.body ? JSON.parse(o.body) : null;
  if (body) sent.push(body);
  const date = new Date(Date.now() + serverAhead).toUTCString();
  // (the cloud: the account signed in now takes no edits made for another, as library.js sync)
  if (signedIn && body && typeof body.who === 'string' && body.who && body.who !== signedIn)
    return {ok: false, status: 409, headers: {get: h => h === 'Date' ? date : null},
            json: async () => ({error: 'Signed in to another account.', account: signedIn})};
  return {ok: true, status: 200, headers: {get: h => h === 'Date' ? date : null}, json: async () => answer(body)};
};
let songs = [], listAt = 0, cur = null, view = [];
const $ = (() => { const els = {}; return id => els[id] = els[id] || {innerHTML: ''}; })();
const notes = () => {}, toast = () => {}, online = () => {}, takePacks = () => {};
let listed = 0, relist = null, listTry = 0, rid = (() => { let i = 0; return () => 'r' + ++i; })();
const freshList = async () => { listed++; if (relist) { songs = relist; listAt = Date.now() + 1;
  if (signedIn) typeof setAcct === 'function' ? setAcct(signedIn) : acct = signedIn; } };
let closed = 0; const closeSong = () => { closed++; cur = null; };
const drawPads = () => {}, draw = () => {}, persist = () => {}, refreshNet = () => {}, full = () => false, taken = {}, undoPush = () => {};
let flushes = 0; const flush = async () => { flushes++; };
"""

SCENARIOS = r"""
(async () => {
  const out = {};
  // a phone clock a day behind: the server's Date header puts its edits right
  serverAhead = 86400 * 1000;
  answer = () => ({});
  await api('/m/api/songs');
  const t1 = stamp([]);
  out.skew = {t: t1, now: Date.now() / 1000, kept: store.kv.skew};
  // each edit later than the last on this phone, whatever the clock says
  out.counter = stamp([{t: t1 + 500}]) > t1 + 500;
  // a phone clock within 2 s of the server's is left as it is
  serverAhead = 500; await api('/m/api/songs'); out.close = skew;

  // an edit for a song gone is held on the phone, never dropped, and sent again once the song is back
  serverAhead = 0;
  store.edits = [{n: 1, id: 'e1', f: 'gone.mp3', t: 1, sent: false, base: {}, pads: [], mem: []},
                 {n: 2, id: 'e2', f: 'here.mp3', t: 2, sent: false, base: {}, pads: [], mem: []}];
  songs = [{f: 'gone.mp3'}, {f: 'here.mp3'}];
  answer = b => ({done: ['e2'], bad: ['e1'], conflicts: [], undo: [], packs: {}});
  await send();
  out.held = store.edits.map(e => ({id: e.id, held: !!e.held, sent: e.sent}));
  songs = [{f: 'here.mp3'}];  // the song's gone from the list: not sent again
  sent = []; await send(); out.whileGone = sent.length;
  songs = [{f: 'gone.mp3'}, {f: 'here.mp3'}]; listAt = Date.now() + 1;  // back on a fresh list: sent again
  answer = b => ({done: ['e1'], bad: [], conflicts: [], undo: [], packs: {}});
  sent = []; await send(); out.back = {sent: sent.map(b => b.edits.map(e => e.id)), left: store.edits.length};
  // the page left open: the list is asked for again (freshList: every 5 minutes at most), the edit goes once the
  // song is back, and its notice goes with it
  store.edits = []; store.kv = {}; listed = 0; relist = null; listAt = Date.now() - 1000; songs = [{f: 'gone.mp3'}];
  store.edits = [{n: 1, id: 'e3', f: 'gone.mp3', t: 3, sent: false, base: {}, pads: [], mem: []}];
  answer = b => ({done: [], bad: ['e3'], conflicts: [], undo: [], packs: {}});
  await send();
  out.noticed = (store.kv.notices || []).filter(n => n.bad).length;
  relist = [{f: 'gone.mp3'}, {f: 'here.mp3'}];
  answer = b => ({done: ['e3'], bad: [], conflicts: [], undo: [], packs: {}});
  sent = []; await send();
  out.relisted = {asked: listed > 0, sent: sent.map(b => b.edits.map(e => e.id)), left: store.edits.length,
                  notices: (store.kv.notices || []).length};
  // signed in to another account on this phone: an edit made for the first waits for it, never sent to this one
  store.edits = [{n: 1, id: 'a1', f: 'here.mp3', t: 4, sent: false, base: {}, pads: [], mem: [], who: 'A'},
                 {n: 2, id: 'b1', f: 'here.mp3', t: 5, sent: false, base: {}, pads: [], mem: [], who: 'B'}];
  songs = [{f: 'here.mp3'}]; acct = 'B'; listAt = Date.now() + 1;
  answer = b => ({done: b.edits.map(e => e.id), bad: [], conflicts: [], undo: [], packs: {}});
  sent = []; await send(); const asB = {sent: sent.map(b => b.edits.map(e => e.id)), left: store.edits.map(e => e.id)};
  acct = 'A'; sent = []; await send();
  out.accounts = {asB, asA: {sent: sent.map(b => b.edits.map(e => e.id)), left: store.edits.length}};
  // one made before any account was known (who empty) belongs to none: sent wherever the phone is now
  store.edits = [{n: 1, id: 'u1', f: 'here.mp3', t: 6, sent: false, base: {}, pads: [], mem: [], who: ''}];
  acct = 'A'; sent = []; await send(); out.unowned = {sent: sent.map(b => b.edits.map(e => e.id)), left: store.edits.length};
  // another account signed in since the list came (another tab): A's edit is taken by none, and waits for A; the
  // list is asked for again, and the one made before any account was known goes to the account here now
  store.edits = [{n: 1, id: 'x1', f: 'here.mp3', t: 7, sent: false, base: {}, pads: [], mem: [], who: 'A'},
                 {n: 2, id: 'x0', f: 'here.mp3', t: 8, sent: false, base: {}, pads: [], mem: [], who: ''}];
  acct = 'A'; signedIn = 'B'; relist = [{f: 'here.mp3'}]; listAt = Date.now() + 1;
  sent = []; await send();
  out.switched = {sent: sent.map(b => [b.who, b.edits.map(e => e.id)]), left: store.edits.map(e => e.id), acct};
  signedIn = ''; relist = null;
  // another account signed in while A's song is open: its editor closes, and a tap already on its way from it makes
  // no edit for B (A's cues never cross to B, the one just refused included)
  store.edits = [{n: 1, id: 'y1', f: 'here.mp3', t: 10, sent: false, base: {}, pads: [{k: 'A'}], mem: [], who: 'A'}];
  acct = 'A'; signedIn = 'B'; relist = [{f: 'here.mp3'}]; listAt = Date.now() + 1; closed = 0;
  const editorA = () => ({s: {f: 'here.mp3'}, who: 'A', pads: [{k: 'A'}], mem: [], cues: {pads: [], mem: []}});
  cur = editorA(); sent = []; await send();
  const shut = {closed, cur};
  cur = editorA(); await change(() => { cur.pads = [{k: 'A2'}]; });
  out.crossed = {...shut, toB: sent.filter(b => b.who === 'B').length, edits: store.edits.map(e => [e.id, e.who, e.pads])};
  signedIn = ''; relist = null;
  // changed again while one made before any account was known still waits: this account's now, never another's
  store.edits = [{n: 1, id: 'u2', f: 'here.mp3', t: 9, sent: false, base: {}, pads: [], mem: [], who: ''}];
  acct = 'A'; cur = {s: {f: 'here.mp3'}, who: 'A', pads: [], mem: [], cues: {pads: [], mem: []}};
  await change(() => { cur.pads = [{k: 1}]; });
  out.merged = store.edits.map(e => ({who: e.who, k: e.k}));
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
"""


@unittest.skipUnless(NODE, "no node")
class PhoneClash(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("// An edit's time is the server's clock")
        clock = html[i:html.index("const PACK_WAIT", i)]
        j = html.index("async function send(")
        send = html[j:html.index("async function takePacks", j)]
        acct = "".join(ln + "\n" for ln in html.splitlines() if ln.startswith(("let acct = ", "const mine = ", "const setAcct = ")))
        k = html.index("async function change(fn)")
        change = html[k:html.index("// flush(): true", k)]
        change = html[html.index("// ---- part names"):html.index("// ---- pads and memory cues")] + change  # (partsFix)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "clash.js")
            with open(path, "w") as f:
                f.write(STUBS + acct + clock + send + change + SCENARIOS)
            r = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_an_edit_is_dated_by_the_servers_clock(self):
        s = self.out["skew"]
        self.assertAlmostEqual(s["t"] - s["now"], 86400, delta=5)
        self.assertAlmostEqual(s["kept"] / 1000, 86400, delta=5)  # (kept for when there's no signal)
        self.assertEqual(self.out["close"], 0)

    def test_each_edit_is_later_than_the_last_on_this_phone(self):
        self.assertTrue(self.out["counter"])

    def test_an_edit_for_a_song_gone_is_held_never_dropped(self):
        self.assertEqual(self.out["held"], [{"id": "e1", "held": True, "sent": False}])
        self.assertEqual(self.out["whileGone"], 0)
        self.assertEqual(self.out["back"], {"sent": [["e1"]], "left": 0})

    def test_a_page_left_open_sends_a_held_edit_once_its_song_is_back(self):
        self.assertEqual(self.out["noticed"], 1)
        self.assertEqual(self.out["relisted"], {"asked": True, "sent": [["e3"]], "left": 0, "notices": 0})

    def test_an_edit_waits_for_the_account_that_made_it(self):
        self.assertEqual(self.out["accounts"], {"asB": {"sent": [["b1"]], "left": ["a1"]},
                                                "asA": {"sent": [["a1"]], "left": 0}})
        self.assertEqual(self.out["unowned"], {"sent": [["u1"]], "left": 0})

    def test_another_account_signed_in_since_takes_none_of_its_edits(self):
        self.assertEqual(self.out["switched"], {"sent": [["A", ["x1", "x0"]], ["B", ["x0"]]], "left": ["x1"], "acct": "B"})

    def test_an_open_song_never_carries_cues_to_another_account(self):
        self.assertEqual(self.out["crossed"], {"closed": 1, "cur": None, "toB": 0,
                                               "edits": [["y1", "A", [{"k": "A"}]]]})

    def test_an_unowned_edit_changed_again_is_this_accounts(self):
        self.assertEqual(self.out["merged"], [{"who": "A", "k": 2}])


class KeepOpen(unittest.TestCase):
    """Closing or reloading the phone page mid-save: the browser asks first (beforeunload), and only then."""
    def test_the_browser_asks_before_closing_only_while_saving(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("const keepBusy = ")
        part = html[i:html.index("document.addEventListener('click'", i)]
        part += next(ln for ln in html.splitlines() if ln.startswith("addEventListener('beforeunload'"))
        js = r"""
const on = {}, addEventListener = (ev, fn) => { on[ev] = fn; }, many = n => String(n), keeping = false;
let updating = false;
const el = {hidden: true, classList: {toggle() {}}, textContent: '', lastElementChild: {}};
const $ = () => el, document = {querySelectorAll: () => [el]}, storeLine = () => {};
const asks = () => { let n = 0; on.beforeunload({preventDefault() { n++; }}); return n; };
""" + part + r"""
const out = [asks()];
keepOpen('edits', true); out.push(asks());
keepOpen('songs', [2, 9]); keepOpen('edits', false); out.push(asks(), el.lastElementChild.textContent);
updating = true; out.push(asks()); updating = false;  // (the page loading its own newer one: no question)
keepOpen('songs', null); out.push(asks());
console.log(JSON.stringify(out));"""
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        self.assertEqual(json.loads(r.stdout), [0, 1, 1, "Saving songs · 2 of 9 · keep this open", 0, 0])

if __name__ == "__main__":
    unittest.main()
